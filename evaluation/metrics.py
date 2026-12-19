"""Metrics: compare what Resolve produced with the generator's ground truth.

Pure functions over plain dicts. Nothing here imports the pipeline's decision
logic: the evaluator only asks "is the published value the TRUE value?".
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Hashable, Optional


def _pairs(n: int) -> int:
    return n * (n - 1) // 2


def _ratio(numerator: float, denominator: float) -> Optional[float]:
    return round(numerator / denominator, 6) if denominator else None


# ------------------------------------------------------ entity resolution --
def pairwise_metrics(predicted: dict[Hashable, Hashable], truth: dict[Hashable, Hashable]) -> dict:
    """Pairwise precision/recall of a clustering.

    predicted: record -> predicted entity      truth: record -> true business

    A 'pair' is two records placed in the same cluster. Counting pairs through
    cluster sizes avoids enumerating them.
    """
    cells = Counter((predicted[r], truth[r]) for r in predicted)
    predicted_sizes = Counter(predicted.values())
    truth_sizes = Counter(truth[r] for r in predicted)

    true_positive = sum(_pairs(n) for n in cells.values())
    predicted_pairs = sum(_pairs(n) for n in predicted_sizes.values())
    true_pairs = sum(_pairs(n) for n in truth_sizes.values())

    truths_per_cluster = Counter(cluster for cluster, _t in cells)
    clusters_per_truth = Counter(t for _cluster, t in cells)
    precision = _ratio(true_positive, predicted_pairs)
    recall = _ratio(true_positive, true_pairs)
    f1 = (_ratio(2 * precision * recall, precision + recall)
          if precision is not None and recall is not None else None)
    return {
        "records": len(predicted),
        "true_businesses": len(truth_sizes),
        "predicted_entities": len(predicted_sizes),
        "pairwise_precision": precision,
        "pairwise_recall": recall,
        "pairwise_f1": f1,
        "false_merge_pairs": predicted_pairs - true_positive,   # the costly error
        "missed_pairs": true_pairs - true_positive,
        "impure_entities": sum(1 for n in truths_per_cluster.values() if n > 1),
        "split_businesses": sum(1 for n in clusters_per_truth.values() if n > 1),
    }


def blocking_metrics(candidate_pairs: set[tuple[int, int]], truth: dict[int, Hashable]) -> dict:
    """Did blocking keep the true pairs (completeness) while discarding most
    of the N*(N-1)/2 possible comparisons (reduction)?"""
    n = len(truth)
    true_pairs = sum(_pairs(size) for size in Counter(truth.values()).values())
    kept_true = sum(1 for a, b in candidate_pairs if truth[a] == truth[b])
    return {
        "exhaustive_pairs": _pairs(n),
        "candidate_pairs": len(candidate_pairs),
        "reduction_ratio": _ratio(_pairs(n) - len(candidate_pairs), _pairs(n)),
        "true_pairs": true_pairs,
        "true_pairs_kept": kept_true,
        "pair_completeness": _ratio(kept_true, true_pairs),
    }


# --------------------------------------------------------- reconciliation --
MONEY_TOLERANCE = 0.05


def value_matches(attribute: str, resolved_value: str, true_value) -> bool:
    """Is the published value the true one? Written independently of Resolve's
    normalizers: compares against the generator's structured truth."""
    if attribute in ("annual_revenue", "annual_deposits"):
        return abs(float(resolved_value) - true_value) <= MONEY_TOLERANCE * true_value
    if attribute == "address":
        return (resolved_value.startswith(true_value["street_num"] + " ")
                and resolved_value.endswith(" " + true_value["zip"]))
    return resolved_value == true_value        # dates (ISO), status, name


def reconciliation_metrics(
    facts: list[dict],
    record_entity: dict[str, int],             # record key -> predicted entity
    record_truth: dict[str, int],              # record key -> true business
    reconciliations: dict[tuple[int, str, str], tuple[str, Optional[str]]],
) -> dict:
    """Score every true fact against the reconciliation Resolve published.

    Each true business is judged on its 'home' entity: the predicted entity
    holding most of its records. Outcomes per fact:
      correct     RESOLVED with the true value
      wrong       RESOLVED with a different value   <- the harmful one
      unresolved  explicitly left UNRESOLVED
      insufficient explicitly INSUFFICIENT_EVIDENCE
      missing     the home entity has no claim about it (e.g. evidence sits in a split-off record)
    """
    entities_of: dict[int, Counter] = defaultdict(Counter)
    for key, truth_id in record_truth.items():
        entities_of[truth_id][record_entity[key]] += 1
    home = {t: min(c, key=lambda e: (-c[e], e)) for t, c in entities_of.items()}

    def tally() -> dict:
        return {"correct": 0, "wrong": 0, "unresolved": 0, "insufficient": 0, "missing": 0}

    overall = tally()
    by_scenario: dict[str, dict] = defaultdict(tally)
    wrong_examples: list[dict] = []
    wrong_by_cause = {"business_split_across_entities": 0, "entity_intact": 0}
    for fact in facts:
        key = (home[fact["truth_id"]], fact["attribute"], fact["period"])
        published = reconciliations.get(key)
        if published is None:
            outcome = "missing"
        elif published[0] == "RESOLVED":
            ok = value_matches(fact["attribute"], published[1], fact["true_value"])
            outcome = "correct" if ok else "wrong"
            if not ok:
                # Was the reconciler working from only part of the evidence?
                split = len(entities_of[fact["truth_id"]]) > 1
                wrong_by_cause["business_split_across_entities" if split else "entity_intact"] += 1
            if not ok and len(wrong_examples) < 25:
                wrong_examples.append({"entity_id": key[0], "attribute": key[1],
                                       "scenario": fact["scenario"],
                                       "published": published[1], "true": fact["true_value"]})
        elif published[0] == "UNRESOLVED":
            outcome = "unresolved"
        else:
            outcome = "insufficient"
        overall[outcome] += 1
        by_scenario[f'{fact["attribute"]}:{fact["scenario"]}'][outcome] += 1

    def summarize(t: dict) -> dict:
        resolved = t["correct"] + t["wrong"]
        total = sum(t.values())
        return {**t, "total": total,
                "resolution_precision": _ratio(t["correct"], resolved),
                "coverage": _ratio(resolved, total)}

    return {"overall": summarize(overall),
            "by_scenario": {k: summarize(v) for k, v in sorted(by_scenario.items())},
            "wrong_by_cause": wrong_by_cause,
            "wrong_examples": wrong_examples}
