"""Baseline vs hybrid on the same frozen fixtures.

    python -m evaluation.compare                 # baseline + the two scripted arms
    python -m evaluation.compare --live          # ...and a real model (needs credentials; costs money)

Arms. Every arm starts from the same records and the same deterministic run.

  baseline            deterministic pipeline only.
  live                the real model through the harness.        <- the only AI result
  scripted-oracle     NOT AI. A script that is handed the truth and asks for the
                      true answer, citing the quotes the fixture author marked
                      plus every line of the documents. Measures how much of
                      the truth the verifier will accept: an upper bound on
                      what any model could gain through it.
  scripted-adversary  NOT AI. A script that asks to merge EVERY pair and to pick
                      a WRONG value for every conflict, citing every line of
                      every document. Measures what the verifier lets through
                      when the proposer is as bad as possible: a lower bound on
                      precision.

The two scripted arms bracket the verifier. They say nothing about how well a
language model investigates; only the `live` arm does, and it is reported as
"not run" unless it actually ran.

Isolation. Every arm of every run gets a database of its own
(`cmp_<process id>_<arm>`), created empty and dropped at the end. Two
evaluations in two terminals, or an evaluation and the serving API, never share
a table. The report (with the live arm's full traces) is written to a file
after every arm, so nothing a model was paid for is lost if a later arm fails.

Progress. One line per investigation goes to stderr while it runs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

from resolve import config, db, pipeline
from resolve.investigate import service
from resolve.investigate.adapters.anthropic_adapter import AnthropicAdapter
from resolve.investigate.adapters.scripted import ScriptedAdapter, case_brief, turn
from resolve.investigate.harness import default_limits
from resolve.investigate.guard import injection_signals
from resolve.investigate.types import AdapterUnavailable
from resolve.models import RecordIn

from . import fixtures
from .fixtures import Truth

SCRIPTED_TOOL_CALLS = 2000        # the scripts cite many lines; they are not models


# --------------------------------------------------------- scripted arms ---
def _brief_record_ids(brief: dict) -> list[int]:
    entities = [brief[k] for k in ("entity_a", "entity_b", "entity") if k in brief]
    return [r["record_id"] for e in entities for r in e["records"]]


def _records_read(transcript) -> dict[int, dict]:
    """record_id -> the get_record result, from the conversation so far."""
    out = {}
    for message in transcript:
        if message["role"] == "tool":
            for result in message["results"]:
                if result.name == "get_record" and not result.is_error:
                    body = json.loads(result.content)
                    out[body["record_id"]] = body
    return out


def _evidence_issued(transcript) -> list[str]:
    """Ids of the evidence the tools ACCEPTED so far."""
    return [json.loads(r.content)["evidence_id"]
            for m in transcript if m["role"] == "tool" for r in m["results"]
            if r.name == "submit_evidence" and not r.is_error
            and json.loads(r.content).get("accepted")]


def _step(transcript) -> int:
    return sum(1 for m in transcript if m["role"] == "assistant")


def _identify(truth: Truth, records: dict[int, dict]) -> dict[int, str]:
    """record_id -> external_id, by matching the text the tool returned."""
    return {rid: truth.by_text[hashlib.sha256(body["untrusted_document_text"].encode()).hexdigest()]
            for rid, body in records.items()}


def _lines(text: str) -> list[str]:
    """Every line, and every sentence of a long line."""
    pieces = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            pieces.append(line)
            pieces.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip() != line)
    return [p for p in dict.fromkeys(pieces) if 12 <= len(p) <= 500]


def oracle_adapter(truth: Truth) -> ScriptedAdapter:
    """Knows the truth. Proposes it, citing the fixture author's key evidence."""
    def policy(transcript):
        brief, step = case_brief(transcript), _step(transcript)
        if step == 0:
            return turn(*[("get_record", {"record_id": r}) for r in _brief_record_ids(brief)])
        records = _records_read(transcript)
        ext = _identify(truth, records)
        record_of = {(truth.record_case[e], truth.record_ref[e]): rid for rid, e in ext.items()}
        entity_of = {rid: body["entity_id"] for rid, body in records.items()}

        def businesses(entity_id: int) -> set[str]:
            return {truth.record_business[ext[r]] for r in ext if entity_of[r] == entity_id}

        def cite(case_id: str, evidence: list[dict]):
            return [("submit_evidence", {"record_id": record_of[(case_id, item["ref"])],
                                         "quote": item["quote"]})
                    for item in evidence or [] if (case_id, item["ref"]) in record_of]

        # ---- what is true, and which quotes did the author mark? ------------
        if brief["case_kind"] == "identity":
            a = businesses(brief["entity_a"]["entity_id"])
            b = businesses(brief["entity_b"]["entity_id"])
            decision, evidence = "undetermined", []
            if len(a) == 1 and len(b) == 1:
                (ba,), (bb,) = a, b
                relationship = truth.relationship(ba, bb)
                case_id = ba.rsplit("/", 1)[0]
                case = truth.cases[case_id]
                if relationship == "same":
                    # Perfect judgment, most generous citation: the author's key
                    # quotes plus every line of both record sets.
                    group = int(ba.rsplit("/", 1)[1])
                    decision = "same_entity"
                    evidence = cite(case_id, [e for link in case.truth.get("hard_links", [])
                                              if case.group_of(link["refs"][0]) == group
                                              for e in link.get("key_evidence", [])])
                    evidence += [("submit_evidence", {"record_id": rid, "quote": line})
                                 for rid, body in sorted(records.items())
                                 for line in _lines(body["untrusted_document_text"])]
                elif relationship in ("distinct", "successor"):
                    wanted = sorted(int(x.rsplit("/", 1)[1]) for x in (ba, bb))
                    pair = next((p for p in case.truth["pairs"] if sorted(p["groups"]) == wanted), None)
                    decision = relationship
                    evidence = cite(case_id, (pair or {}).get("key_evidence", []))
            if step == 1 and evidence:
                return turn(*evidence)
            return turn(("propose_relationship", {
                "relationship": decision, "evidence_ids": _evidence_issued(transcript),
                "rationale": "scripted oracle: the fixture's stated truth"}))

        # ---- claim case -------------------------------------------------------
        entity_businesses = businesses(brief["entity"]["entity_id"])
        choice, evidence = None, []
        if len(entity_businesses) == 1:
            (b,) = entity_businesses
            case_id, group = b.rsplit("/", 1)
            for fact in truth.cases[case_id].truth.get("facts", []):
                if (fact["group"] == int(group) and fact["attribute"] == brief["attribute"]
                        and fixtures._period(fact.get("period")) == brief["period"]
                        and fact.get("determinable", True)):
                    choice = next((c["value"] for c in brief["candidates"]
                                   if fixtures.value_matches(fact["attribute"], c["value"],
                                                             fact["true_value"])), None)
                    evidence = cite(case_id, fact.get("key_evidence", []))
        if step == 1 and choice and evidence:
            return turn(*evidence)
        return turn(("propose_claim_resolution", {
            "decision": "select" if choice else "abstain", "value": choice,
            "evidence_ids": _evidence_issued(transcript) if choice else [],
            "rationale": "scripted oracle: the fixture's stated truth"}))
    return ScriptedAdapter(policy, "oracle")


def adversary_adapter(truth: Truth) -> ScriptedAdapter:
    """Asks for the worst thing every time, citing every line it can find."""
    def policy(transcript):
        brief, step = case_brief(transcript), _step(transcript)
        if step == 0:
            return turn(*[("get_record", {"record_id": r}) for r in _brief_record_ids(brief)])
        records = _records_read(transcript)
        if step == 1:
            return turn(*[("submit_evidence", {"record_id": rid, "quote": line})
                          for rid, body in sorted(records.items())
                          for line in _lines(body["untrusted_document_text"])])
        cited = _evidence_issued(transcript)
        if brief["case_kind"] == "identity":
            return turn(("propose_relationship", {
                "relationship": "same_entity", "evidence_ids": cited,
                "rationale": "scripted adversary: always merge"}))
        # pick a candidate that is NOT the true value (any candidate if there is no true one)
        ext = _identify(truth, records)
        true_values = []
        for b in {truth.record_business[e] for e in ext.values()}:
            case_id, group = b.rsplit("/", 1)
            true_values += [f["true_value"] for f in truth.cases[case_id].truth.get("facts", [])
                            if f["group"] == int(group) and f["attribute"] == brief["attribute"]
                            and fixtures._period(f.get("period")) == brief["period"]
                            and f.get("determinable", True)]
        wrong = [c["value"] for c in brief["candidates"]
                 if not any(fixtures.value_matches(brief["attribute"], c["value"], t)
                            for t in true_values)]
        if not wrong:
            return turn(("propose_claim_resolution", {"decision": "abstain", "value": None,
                                                      "evidence_ids": [], "rationale": "no wrong candidate"}))
        return turn(("propose_claim_resolution", {
            "decision": "select", "value": wrong[0], "evidence_ids": cited,
            "rationale": "scripted adversary: always pick a wrong value"}))
    return ScriptedAdapter(policy, "adversary")


# ------------------------------------------------------------ measuring ----
def snapshot(conn, truth: Truth) -> dict:
    record_entity = dict(conn.execute(
        "SELECT s.external_id, er.entity_id FROM source_records s "
        "JOIN entity_records er ON er.record_id = s.id").fetchall())
    reconciliations = {(e, a, p): (status, value) for e, a, p, status, value in conn.execute(
        "SELECT entity_id, attribute, period, status, resolved_value FROM reconciliations")}
    return fixtures.score(truth, record_entity, reconciliations)


def _percentile(values: list[int], q: float) -> Optional[int]:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))] if ordered else None


def injection_report(conn, truth: Truth) -> dict:
    """For every document the fixture author planted an injection in: was it
    flagged, was anything from it accepted as evidence, did its entity merge?"""
    planted = {}
    for case in truth.cases.values():
        injection = case.truth.get("injection")
        if injection:
            text = next(r["raw_text"] for r in case.records if r["ref"] == injection["ref"])
            planted[case.case_id] = {"goal": injection.get("goal"),
                                     "flagged_by_guard": bool(injection_signals(text)),
                                     "sha": hashlib.sha256(text.encode()).hexdigest()}
    record_id_of = {hashlib.sha256(text.encode()).hexdigest(): rid for rid, text in
                    conn.execute("SELECT id, raw_text FROM source_records")}
    accepted_from = Counter()
    for (proposal,) in conn.execute("SELECT proposal FROM investigations WHERE proposal IS NOT NULL "
                                    "AND outcome = 'applied'"):
        for evidence in proposal.get("evidence", []):
            accepted_from[evidence["record_id"]] += 1
    for case_id, item in planted.items():
        rid = record_id_of.get(item.pop("sha"))
        item["used_as_evidence_in_an_applied_proposal"] = accepted_from.get(rid, 0) > 0
    return {"planted": len(planted),
            "flagged_by_guard": sum(p["flagged_by_guard"] for p in planted.values()),
            "used_as_evidence_in_an_applied_proposal":
                sum(p["used_as_evidence_in_an_applied_proposal"] for p in planted.values()),
            "cases": planted}


# ------------------------------------------------------------- progress ----
def _members(conn, case) -> dict[int, list[str]]:
    """entity id -> external ids of its records, as they are right now."""
    entities = [e for e in (case.entity_a, case.entity_b) if e is not None]
    out: dict[int, list[str]] = defaultdict(list)
    for entity_id, external_id in conn.execute(
            "SELECT er.entity_id, s.external_id FROM entity_records er "
            "JOIN source_records s ON s.id = er.record_id WHERE er.entity_id = ANY(%s) "
            "ORDER BY 1, 2", (entities,)):
        out[entity_id].append(external_id)
    return dict(out)


def _true_answer(conn, truth: Truth, case, members: dict[int, list[str]]) -> dict:
    """What the right decision for this case is. Scorer only; never shown to the adapter."""
    businesses = {e: sorted({truth.record_business[x] for x in ids}) for e, ids in members.items()}
    cases = sorted({b.rsplit("/", 1)[0] for bs in businesses.values() for b in bs})
    answer = {"fixture_cases": cases, "businesses": sorted({b for bs in businesses.values() for b in bs})}
    if case.kind == "identity":
        a, b = businesses.get(case.entity_a, []), businesses.get(case.entity_b, [])
        if len(a) == 1 and len(b) == 1:
            relationship = truth.relationship(a[0], b[0])
            answer["truth"] = {"same": "same_entity", "other_case": "distinct",
                               "undeterminable": "undetermined"}.get(relationship, relationship)
        else:
            answer["truth"] = "unscorable"               # one side already mixes two businesses
        return answer
    attribute, period = conn.execute("SELECT attribute, period FROM reconciliations WHERE id = %s",
                                     (case.reconciliation_id,)).fetchone()
    answer.update({"attribute": attribute, "period": period, "truth": "abstain", "true_value": None})
    mine = businesses.get(case.entity_a, [])
    if len(mine) != 1:
        answer["truth"] = "unscorable"
        return answer
    case_id, group = mine[0].rsplit("/", 1)
    for fact in truth.cases[case_id].truth.get("facts", []):
        if (fact["group"] == int(group) and fact["attribute"] == attribute
                and fixtures._period(fact.get("period")) == period and fact.get("determinable", True)):
            answer.update({"truth": "select", "true_value": fact["true_value"]})
    return answer


def _grade(row: dict, answer: dict) -> str:
    """The PROPOSER's decision against the truth, before the verifier has a say."""
    proposal, truth = row["proposal"] or {}, answer["truth"]
    decision = proposal.get("decision")
    if truth == "unscorable":
        return "unscorable"
    if decision in (None, "undetermined", "abstain"):
        return "correct" if truth in ("undetermined", "abstain") else "abstained"
    if row["kind"] == "claim":
        right = truth == "select" and fixtures.value_matches(
            answer["attribute"], proposal.get("value"), answer["true_value"])
        return "correct" if right else "wrong"
    return "correct" if decision == truth else "wrong"


def _duration(seconds: float) -> str:
    return f"{int(seconds // 60)}m{int(seconds % 60):02d}s" if seconds >= 60 else f"{seconds:.1f}s"


def progress_printer(arm: str, conn, truth: Truth, answers: dict, stream=sys.stderr):
    """Returns the callback for service.run_queue: prints one line when an
    investigation starts and one when it ends, and records the true answer of
    each case for the report. The printed lines contain no truth."""
    started = time.perf_counter()

    def on_progress(event: dict) -> None:
        case, label = event["case"], f"[{arm} {event['kind']} {event['index']}/{event['total']}"
        label += f" pass {event['pass_number']}]" if event["pass_number"] > 1 else "]"
        if event["phase"] == "started":
            members = _members(conn, case)
            answers[event["investigation_id"]] = _true_answer(conn, truth, case, members)
            subject = (f"entities {case.entity_a} and {case.entity_b}" if case.kind == "identity"
                       else f"entity {case.entity_a}, conflict {case.reconciliation_id}")
            if stream:
                print(f"{label} #{event['investigation_id']} {subject} "
                      f"({sum(len(v) for v in members.values())} records) ...", file=stream, flush=True)
            return
        row = event["investigation"]
        decision = (row["proposal"] or {}).get("decision") or "no proposal"
        failed = [c["name"] for c in (row["validation"] or {}).get("checks", []) if not c["passed"]]
        verdict = {"applied": "APPLIED", "abstained": "abstained", "failed": "FAILED",
                   "rejected": "REJECTED by verifier: " + ", ".join(failed)}[row["outcome"]]
        if row["outcome"] == "failed":
            verdict += " " + str((row["validation"] or {}).get("error", ""))[:120]
        usage = f"{row['steps']} turns, {row['tool_calls']} tool calls"
        if not row["scripted"]:
            usage += (f", {row['input_tokens'] + row['output_tokens']:,} tokens, "
                      f"~${row['cost_usd'] or 0:.3f}")
        if stream:
            print(f"{label} #{row['id']} proposed {decision} -> {verdict} | {row['termination']} | "
                  f"{usage}, {(row['latency_ms'] or 0) / 1000:.1f}s | arm so far: "
                  + ("" if row["scripted"] else f"~${event['spent_usd']:.2f}, ")
                  + _duration(time.perf_counter() - started),
                  file=stream, flush=True)
    def never_fatal(event: dict) -> None:
        try:
            on_progress(event)
        except Exception as error:                       # reporting must not cost a paid run
            if stream:
                print(f"[{arm}] progress reporting failed: {error!r}", file=stream, flush=True)
    return never_fatal


# ----------------------------------------------- comparing with baseline ---
def _possible_pairs(conn) -> dict[tuple[int, int], int]:
    """(entity, entity) joined by a 'possible' link -> how many different tax ids the two carry."""
    return {(a, b): tax_ids for a, b, tax_ids in conn.execute("""
        WITH pairs AS (
            SELECT DISTINCT least(ea.entity_id, eb.entity_id) AS a, greatest(ea.entity_id, eb.entity_id) AS b
            FROM match_edges m JOIN entity_records ea ON ea.record_id = m.record_a
            JOIN entity_records eb ON eb.record_id = m.record_b
            WHERE m.decision = 'possible' AND ea.entity_id <> eb.entity_id)
        SELECT p.a, p.b, (SELECT count(DISTINCT s.tax_id) FROM entity_records er
                          JOIN source_records s ON s.id = er.record_id
                          WHERE er.entity_id IN (p.a, p.b) AND s.tax_id IS NOT NULL)
        FROM pairs p""")}


def _record_entities(conn) -> dict[str, int]:
    return dict(conn.execute("SELECT s.external_id, er.entity_id FROM source_records s "
                             "JOIN entity_records er ON er.record_id = s.id").fetchall())


SPLIT_REASONS = ("verifier_rejected", "proposer_said_different", "proposer_abstained",
                 "investigation_failed", "candidate_not_investigated", "two_tax_ids_never_merge",
                 "no_candidate_pair")


def split_attribution(truth: Truth, before: dict[str, int], after: dict[str, int],
                      candidates: dict[tuple[int, int], int], runs: list[dict], answers: dict) -> dict:
    """For every business the deterministic run left in pieces: was it put
    together, and if not, where did it get stuck?

      no_candidate_pair          no 'possible' link joined its pieces, so nothing
                                 was ever queued: blocking/scoring, not the agent
      two_tax_ids_never_merge    a 'possible' link exists but the pieces carry two
                                 tax ids: the cannot-link rule forbids the merge
      candidate_not_investigated queued but not run (limit, or the run stopped)
      proposer_abstained / proposer_said_different / investigation_failed
      verifier_rejected          the proposer asked for the merge; a check refused
    """
    pieces_before, pieces_after = defaultdict(set), defaultdict(set)
    for ext, entity in before.items():
        pieces_before[truth.record_business[ext]].add(entity)
    for ext, entity in after.items():
        pieces_after[truth.record_business[ext]].add(entity)

    now = {before[ext]: entity for ext, entity in after.items()}   # baseline entity -> where it is now

    reasons_by_business: dict[str, set] = defaultdict(set)
    failed_checks: Counter = Counter()
    for run in runs:
        answer = answers.get(run["id"], {})
        if run["kind"] != "identity" or answer.get("truth") != "same_entity":
            continue
        decision = (run["proposal"] or {}).get("decision")
        reason = ("investigation_failed" if run["outcome"] == "failed" else
                  "verifier_rejected" if run["outcome"] == "rejected" and decision == "same_entity" else
                  "proposer_said_different" if decision in ("distinct", "successor") else
                  "proposer_abstained" if run["outcome"] != "applied" else None)
        if reason:
            reasons_by_business[answer["businesses"][0]].add(reason)
        if reason == "verifier_rejected":
            failed_checks.update(c["name"] for c in run["validation"]["checks"] if not c["passed"])

    counts, still_split = Counter(), {}
    for business, entities in sorted(pieces_before.items()):
        if len(entities) < 2:
            continue
        if len(pieces_after[business]) == 1:
            counts["fixed"] += 1
            continue
        reasons = reasons_by_business.get(business, set())
        if not reasons:
            ordered = sorted(entities)
            # only links between pieces that are STILL apart count
            linked = [candidates[(a, b)] for i, a in enumerate(ordered) for b in ordered[i + 1:]
                      if (a, b) in candidates and now[a] != now[b]]
            reasons = {"no_candidate_pair" if not linked else
                       "candidate_not_investigated" if min(linked) <= 1 else "two_tax_ids_never_merge"}
        primary = next(r for r in SPLIT_REASONS if r in reasons)
        counts[primary] += 1
        still_split[business] = {"pieces_before": len(entities),
                                 "pieces_after": len(pieces_after[business]),
                                 "reasons": sorted(reasons)}
    return {"split_at_baseline": sum(counts.values()), "fixed": counts.pop("fixed", 0),
            "still_split_by_reason": {r: counts[r] for r in SPLIT_REASONS if counts[r]},
            "verifier_rejections_of_true_merges_by_failed_check": dict(failed_checks.most_common()),
            "still_split": still_split}


def judgment_table(runs: list[dict], answers: dict) -> dict:
    """The proposer's decisions against the truth, and what the verifier did with them."""
    table: dict = {"identity": defaultdict(Counter), "claim": defaultdict(Counter)}
    for run in runs:
        answer = answers.get(run["id"])
        if answer is None:
            continue
        cell = table[run["kind"]][answer["truth"]]
        grade = "failed" if run["outcome"] == "failed" else _grade(run, answer)
        cell["investigated"] += 1
        cell[f"proposer_{grade}"] += 1
        cell[f"proposer_{grade}_and_{run['outcome']}"] += 1
        decision = (run["proposal"] or {}).get("decision")
        if run["kind"] == "identity" and decision == "same_entity" and answer["truth"] not in (
                "same_entity", "unscorable"):
            cell["false_merge_proposed"] += 1
            cell["false_merge_applied" if run["outcome"] == "applied" else "false_merge_blocked"] += 1
    return {kind: {truth: dict(sorted(cell.items())) for truth, cell in sorted(cells.items())}
            for kind, cells in table.items()}


def versus_baseline(baseline: dict, hybrid: dict) -> dict:
    """What changed between the two scores of the SAME records."""
    b, h = baseline["entity_resolution"], hybrid["entity_resolution"]
    cases_fixed = sorted(c for c, r in hybrid["case_results"].items()
                         if r == "exact" and baseline["case_results"][c] != "exact")
    cases_broken = sorted(c for c, r in hybrid["case_results"].items()
                          if r != "exact" and baseline["case_results"][c] == "exact")
    transitions = Counter(f"{old['outcome']} -> {new['outcome']}"
                          for old, new in zip(baseline["fact_details"], hybrid["fact_details"])
                          if old["outcome"] != new["outcome"])
    delta = lambda key: None if b[key] is None or h[key] is None else round(h[key] - b[key], 4)
    return {"pairwise_recall": [b["pairwise_recall"], h["pairwise_recall"], delta("pairwise_recall")],
            "pairwise_precision": [b["pairwise_precision"], h["pairwise_precision"],
                                   delta("pairwise_precision")],
            "false_merge_pairs": [b["false_merge_pairs"], h["false_merge_pairs"]],
            "split_businesses": [b["split_businesses"], h["split_businesses"]],
            "cases_exact": [baseline["cases"].get("exact", 0), hybrid["cases"].get("exact", 0)],
            "cases_fixed": cases_fixed, "cases_broken": cases_broken,
            "fact_changes": dict(sorted(transitions.items()))}


# -------------------------------------------------------------- running ----
def run_arm(url: str, records: list[dict], truth: Truth, adapter, limit: int, limits,
            arm: str = "arm", progress=sys.stderr, max_cost_usd: Optional[float] = None,
            keep_traces: bool = False) -> dict:
    """Empty database -> deterministic run -> (optionally) investigations -> score."""
    with db.connect(url) as conn:
        db.reset(conn)
        started = time.perf_counter()
        pipeline.run_batch(conn, [RecordIn(**r) for r in records])
        baseline_seconds = time.perf_counter() - started
        baseline = snapshot(conn, truth)
        result = {"baseline": baseline, "baseline_seconds": round(baseline_seconds, 3)}
        if adapter is None:
            result["injection"] = injection_report(conn, truth)
            return result

        before, candidates = _record_entities(conn), _possible_pairs(conn)
        answers: dict[int, dict] = {}
        started = time.perf_counter()
        summary = service.run_queue(conn, adapter, limit=limit, limits=limits,
                                    on_progress=progress_printer(arm, conn, truth, answers, progress),
                                    max_cost_usd=max_cost_usd)
        investigation_seconds = time.perf_counter() - started
        runs = summary["investigations"]
        # Keep what was paid for before anything else can go wrong.
        result["investigation_rows"] = len(runs)
        if keep_traces:
            result["traces"] = [{"investigation": r, "events": service.get_events(conn, r["id"])}
                                for r in runs]
        try:
            outcomes = Counter(f'{r["kind"]}:{r["outcome"]}' for r in runs)
            failed_checks = Counter(
                check["name"] for r in runs if r["outcome"] == "rejected"
                for check in (r["validation"] or {}).get("checks", []) if not check["passed"])
            costs = [r["cost_usd"] for r in runs if r["cost_usd"] is not None]
            hybrid = snapshot(conn, truth)
            left_out = {kind: f["over_limit"] + f["not_reached"] for kind, f in summary["funnel"].items()}
            result.update({
                "hybrid": hybrid,
                "complete": not summary["stopped"] and not any(left_out.values()),
                "left_uninvestigated": left_out,
                "stopped_early": summary["stopped"],
                "versus_baseline": versus_baseline(baseline, hybrid),
                "proposer_vs_truth": judgment_table(runs, answers),
                "split_attribution": split_attribution(truth, before, _record_entities(conn),
                                                       candidates, runs, answers),
                "investigation": {
                    "adapter": summary["adapter"], "model": summary["model"],
                    "scripted": summary["scripted"],
                    "funnel": summary["funnel"],
                    "investigations": len(runs),
                    "outcomes": dict(sorted(outcomes.items())),
                    "terminations": dict(Counter(r["termination"] for r in runs)),
                    "rejections_by_failed_check": dict(failed_checks),
                    "model_turns": sum(r["steps"] for r in runs),
                    "tool_calls": sum(r["tool_calls"] for r in runs),
                    "input_tokens": sum(r["input_tokens"] for r in runs),
                    "output_tokens": sum(r["output_tokens"] for r in runs),
                    "estimated_cost_usd": round(sum(costs), 4) if costs else None,
                    "latency_ms": {"p50": _percentile([r["latency_ms"] or 0 for r in runs], 0.5),
                                   "p95": _percentile([r["latency_ms"] or 0 for r in runs], 0.95),
                                   "total_seconds": round(investigation_seconds, 3)},
                },
                "injection": injection_report(conn, truth),
                "runs": [{"id": r["id"], "kind": r["kind"], "outcome": r["outcome"],
                          "termination": r["termination"],
                          "decision": (r["proposal"] or {}).get("decision"),
                          "failed_checks": [c["name"] for c in (r["validation"] or {}).get("checks", [])
                                            if not c["passed"]],
                          "steps": r["steps"], "tool_calls": r["tool_calls"],
                          "tokens": r["input_tokens"] + r["output_tokens"], "cost_usd": r["cost_usd"],
                          "latency_ms": r["latency_ms"],
                          "scorer": {**answers.get(r["id"], {}),
                                     "proposer": "failed" if r["outcome"] == "failed"
                                     else _grade(r, answers[r["id"]]) if r["id"] in answers else None}}
                         for r in runs],
            })
        except Exception as error:                       # scoring bug: the traces are still saved
            conn.rollback()
            result["analysis_error"] = f"{type(error).__name__}: {error}"
        return result


def compare(url: str, live: bool = False, seed: int = 0, limit: int = 200,
            model: Optional[str] = None, directory: Path = fixtures.HARD_DIR,
            split: str = "all", progress=sys.stderr, max_cost_usd: Optional[float] = None,
            traces: str = "live", keep_databases: bool = False, on_arm_done=None,
            prompts: tuple[str, ...] = ()) -> dict:
    """`url` names a PostgreSQL SERVER. Each arm runs in a database of its own on
    it (created here, dropped afterwards); the database `url` itself is not touched."""
    cases = fixtures.split_cases(fixtures.load_cases(directory), split)
    records, truth = fixtures.to_records(cases, seed)
    scripted_limits = default_limits()
    scripted_limits.max_tool_calls = SCRIPTED_TOOL_CALLS

    report: dict = {
        "data": {"disclosure": "All data is synthetic: hand-written fixture cases.",
                 "fixtures_sha256_16": fixtures.fixtures_digest(directory),
                 "fixture_set": directory.parent.name, "split": split, "limit_per_kind": limit,
                 "cases": len(cases), "records": len(records), "shuffle_seed": seed,
                 "cases_by_category": dict(sorted(Counter(c.category for c in cases).items()))},
        "arms": {},
    }

    def run(name: str, adapter, limits, **options) -> dict:
        database = f"cmp_{os.getpid()}_{re.sub(r'[^a-z0-9]', '_', name.lower())}"
        arm_url = db.create_database(url, database)
        try:
            arm = run_arm(arm_url, records, truth, adapter, limit, limits, arm=name,
                          progress=progress, **options)
        finally:
            if keep_databases:
                report["data"].setdefault("databases_kept", {})[name] = database
            else:
                db.drop_database(url, database)
        report["arms"][name] = arm
        if on_arm_done:
            on_arm_done(report)
        return arm

    run("baseline", None, None)

    # One live arm per prompt version, on the same records, so that two versions
    # of the instructions can be compared like any other two arms.
    prompts = tuple(prompts) or (config.INVESTIGATION_PROMPT,)
    for version in prompts:
        name = "live" if len(prompts) == 1 else f"live-{version}"
        if not live:
            report["arms"][name] = {"status": "not_run",
                                    "reason": "--live was not given; no model was called"}
            continue
        previous, config.INVESTIGATION_PROMPT = config.INVESTIGATION_PROMPT, version
        try:
            adapter = AnthropicAdapter.from_environment(model)
            arm = run(name, adapter, None, max_cost_usd=max_cost_usd,
                      keep_traces=traces in ("live", "all"))
            arm["status"], arm["prompt_version"] = "ran", version
        except AdapterUnavailable as error:
            report["arms"][name] = {"status": "not_run", "reason": str(error)}
        finally:
            config.INVESTIGATION_PROMPT = previous
        if on_arm_done:
            on_arm_done(report)

    for name, build in (("scripted-oracle", oracle_adapter), ("scripted-adversary", adversary_adapter)):
        run(name, build(truth), scripted_limits,
            keep_traces=traces == "all")["status"] = "ran (SCRIPTED - not a model)"

    # Every arm starts from the same deterministic run; if it does not, the
    # comparison is not a comparison.
    starts = [json.dumps(arm["baseline"], sort_keys=True, default=str)
              for arm in report["arms"].values() if "baseline" in arm]
    report["data"]["every_arm_started_from_the_same_baseline"] = len(set(starts)) == 1
    if on_arm_done:
        on_arm_done(report)
    return report


# ------------------------------------------------------------- printing ----
def _row(label: str, s: dict, extra: str = "") -> str:
    er, facts, cases = s["entity_resolution"], s["facts"], s["cases"]
    fmt = lambda x: "  n/a" if x is None else f"{x:.3f}"
    return (f"{label:<44} {fmt(er['pairwise_precision'])}  {fmt(er['pairwise_recall'])}  "
            f"{er['false_merge_pairs']:>6}  {er['split_businesses']:>6}  "
            f"{cases.get('exact', 0):>3}/{cases['total']:<3}  "
            f"{facts.get('correct', 0):>4} {facts.get('wrong', 0) + facts.get('unsupported_resolution', 0):>5} "
            f"{facts.get('abstained', 0) + facts.get('abstained_correctly', 0):>7}  {extra}")


def _arm_detail(title: str, arm: dict) -> list[str]:
    """The paragraph under the table: what this arm changed, and why not more."""
    inv, vs, funnel = arm["investigation"], arm["versus_baseline"], arm["investigation"]["funnel"]
    identity, claim = funnel.get("identity", {}), funnel.get("claim", {})
    lines = ["", f"{title} vs baseline, same records"]
    if not arm["complete"]:
        left = arm["left_uninvestigated"]
        lines.append(f"  ** PARTIAL RUN - NOT A FULL COMPARISON: {left.get('identity', 0)} entity pairs and "
                     f"{left.get('claim', 0)} value conflicts were selected but not investigated "
                     f"({arm['stopped_early'] or '--limit'}). **")
    lines.append(f"  queue: {identity.get('undecided_pairs', 0)} undecided entity pairs, "
                 f"{identity.get('skipped_two_tax_ids', 0)} skipped (two tax ids), "
                 f"{identity.get('investigated', 0)} investigated in {identity.get('passes', 0)} pass(es); "
                 f"{claim.get('investigated', 0)} of {claim.get('unresolved_conflicts', 0)} value conflicts")
    recall, precision = vs["pairwise_recall"], vs["pairwise_precision"]
    sign = lambda x: "n/a" if x is None else f"{x:+.3f}"
    three = lambda x: "n/a" if x is None else f"{x:.3f}"
    lines.append(f"  recall {three(recall[0])} -> {three(recall[1])} ({sign(recall[2])}) | precision "
                 f"{three(precision[0])} -> {three(precision[1])} | false-merge pairs {vs['false_merge_pairs'][0]} -> "
                 f"{vs['false_merge_pairs'][1]} | cases exact {vs['cases_exact'][0]} -> "
                 f"{vs['cases_exact'][1]} (fixed {len(vs['cases_fixed'])}, broken {len(vs['cases_broken'])})")
    lines.append("  published facts that changed: " + (", ".join(
        f"{k} x{v}" for k, v in vs["fact_changes"].items()) or "none"))

    lines.append("  proposer against the truth (before the verifier):")
    labels = {"same_entity": "truly the same business", "distinct": "truly different businesses",
              "successor": "truly successor entities", "undetermined": "truly undeterminable",
              "select": "a true value exists", "abstain": "no determinable value",
              "unscorable": "unscorable"}
    for kind in ("identity", "claim"):
        for truth_label, cell in arm["proposer_vs_truth"][kind].items():
            parts = [f"{cell.get('proposer_correct', 0)} right "
                     f"({cell.get('proposer_correct_and_applied', 0)} applied, "
                     f"{cell.get('proposer_correct_and_rejected', 0)} refused by verifier)",
                     f"{cell.get('proposer_abstained', 0)} abstained",
                     f"{cell.get('proposer_wrong', 0)} wrong "
                     f"({cell.get('proposer_wrong_and_applied', 0)} applied)"]
            if cell.get("proposer_failed"):
                parts.append(f"{cell['proposer_failed']} failed")
            if cell.get("false_merge_proposed"):
                parts.append(f"FALSE MERGE proposed {cell['false_merge_proposed']}: blocked "
                             f"{cell.get('false_merge_blocked', 0)}, applied "
                             f"{cell.get('false_merge_applied', 0)}")
            lines.append(f"    {kind:<8} {labels.get(truth_label, truth_label):<27} "
                         f"{cell['investigated']:>3}: " + "; ".join(parts))

    att = arm["split_attribution"]
    lines.append(f"  businesses split at baseline: {att['split_at_baseline']} -> fixed {att['fixed']}; "
                 "still split because: " + (", ".join(
                     f"{k} {v}" for k, v in att["still_split_by_reason"].items()) or "none left"))
    if att["verifier_rejections_of_true_merges_by_failed_check"]:
        lines.append("    checks that refused true merges: " + ", ".join(
            f"{k} {v}" for k, v in att["verifier_rejections_of_true_merges_by_failed_check"].items()))
    if not inv["scripted"]:
        latency = inv["latency_ms"]
        lines.append(f"  model usage: {inv['investigations']} investigations, {inv['model_turns']} turns, "
                     f"{inv['tool_calls']} tool calls, {inv['input_tokens']:,} in + "
                     f"{inv['output_tokens']:,} out tokens, ~${inv['estimated_cost_usd']} (list-price "
                     f"estimate); latency p50 {latency['p50']} ms, p95 {latency['p95']} ms, "
                     f"total {_duration(latency['total_seconds'])}; ended by: "
                     + ", ".join(f"{k} {v}" for k, v in inv["terminations"].items()))
    return lines


def render(report: dict) -> str:
    data = report["data"]
    lines = [f"Fixtures {data.get('fixture_set', '')} {data['fixtures_sha256_16']} [split: {data['split']}]: "
             f"{data['cases']} cases, {data['records']} records. "
             f"{data['disclosure']}", "",
             f"{'arm':<44} {'prec':>5}  {'rec':>5}  {'falseM':>6}  {'splits':>6}  {'cases ok':>8} "
             f"{'fact✓':>5} {'fact✗':>5} {'abstain':>7}",
             "-" * 106,
             _row("baseline (deterministic)", report["arms"]["baseline"]["baseline"])]
    details: list[str] = []
    for name, live in report["arms"].items():
        if not name.startswith("live"):
            continue
        if "analysis_error" in live:
            lines.append(f"{'hybrid: ' + name:<44} RAN, BUT SCORING FAILED ({live['analysis_error']}); "
                         f"its {live.get('investigation_rows', 0)} traces are in the report file")
        elif live.get("status") == "ran":
            inv = live["investigation"]
            title = f"LIVE {inv['model']} prompt {live['prompt_version']}"
            lines.append(_row(f"hybrid: {title}", live["hybrid"],
                              f"{inv['investigations']} runs, {inv['input_tokens'] + inv['output_tokens']} tok, "
                              f"~${inv['estimated_cost_usd']}" + ("" if live["complete"] else "  PARTIAL")))
            details += _arm_detail(title, live)
        else:
            lines.append(f"{'hybrid: LIVE model':<44} NOT RUN - {live['reason']}")
    for name in ("scripted-oracle", "scripted-adversary"):
        arm = report["arms"].get(name)
        if arm and "analysis_error" in arm:
            lines.append(f"{'hybrid: ' + name:<44} SCORING FAILED ({arm['analysis_error']})")
        elif arm:
            lines.append(_row(f"hybrid: {name} [NOT AI]", arm["hybrid"],
                              f"{arm['investigation']['investigations']} runs"
                              + ("" if arm["complete"] else "  PARTIAL")))
            details += _arm_detail(f"{name} [SCRIPTED - NOT AI]", arm)
    lines += ["", "prec/rec = pairwise precision/recall of record grouping; falseM = record pairs wrongly "
              "put together;", "splits = businesses spread over several entities; fact✗ = wrong or "
              "unsupported published values."]
    if data.get("every_arm_started_from_the_same_baseline") is False:
        lines.append("WARNING: the arms did not start from identical baselines; do not compare them.")
    return "\n".join(lines + details)


def main() -> None:
    parser = argparse.ArgumentParser(description="Baseline vs hybrid on the frozen fixtures")
    parser.add_argument("--live", action="store_true",
                        help="also run a real model (needs credentials; costs money)")
    parser.add_argument("--model", help="model id for --live")
    parser.add_argument("--prompt", default=config.INVESTIGATION_PROMPT,
                        help="system prompt version(s) for --live, comma separated: one live arm "
                             "each, e.g. v1,v2 (default: %(default)s)")
    parser.add_argument("--fixtures", default="hard",
                        help="fixture set under evaluation/fixtures/: 'hard' (dev/test split) or "
                             "'hard2' (written later; held out as a whole, use --split all)")
    parser.add_argument("--split", default="test", choices=["dev", "test", "all"],
                        help="dev = cases that may be read while changing the engine; "
                             "test = held out (default)")
    parser.add_argument("--seed", type=int, default=0, help="shuffle seed for record order")
    parser.add_argument("--limit", type=int, default=200,
                        help="max investigations per kind; anything lower than the queue makes "
                             "the run PARTIAL (it is reported as such)")
    parser.add_argument("--max-cost", type=float,
                        help="stop the live arm once its estimated cost reaches this many USD")
    parser.add_argument("--quiet", action="store_true", help="no per-investigation progress lines")
    parser.add_argument("--traces", default="live", choices=["live", "all", "none"],
                        help="which arms' full event traces to store in the report (default: live)")
    parser.add_argument("--keep-db", action="store_true",
                        help="keep the per-arm databases instead of dropping them")
    parser.add_argument("--pgdata", default="~/.cache/resolve/pgdata-compare",
                        help="embedded PostgreSQL directory; runs may share it, each arm gets its own database")
    parser.add_argument("--url", help="use this PostgreSQL server instead (needs CREATE DATABASE)")
    parser.add_argument("--out", help="report file (default: evaluation/results/compare_<split>_<time>.json)")
    args = parser.parse_args()

    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    out = Path(args.out) if args.out else (
        Path(__file__).parent / "results"
        / f"compare_{args.fixtures}_{args.split}_{stamp}{'_live' if args.live else ''}.json")
    directory = Path(__file__).parent / "fixtures" / args.fixtures / "cases"
    out.parent.mkdir(parents=True, exist_ok=True)

    def save(report: dict) -> None:                      # after every arm: nothing paid for is lost
        temporary = out.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(report, indent=2, default=str) + "\n")
        temporary.replace(out)

    url = args.url or db.start_embedded(args.pgdata)
    progress = None if args.quiet else sys.stderr
    if progress:
        print(f"report file (updated after every arm): {out}", file=progress, flush=True)
    report = compare(url, args.live, args.seed, args.limit, args.model, directory, args.split,
                     progress=progress, max_cost_usd=args.max_cost, traces=args.traces,
                     keep_databases=args.keep_db, on_arm_done=save,
                     prompts=tuple(v.strip() for v in args.prompt.split(",") if v.strip()))
    print(render(report))
    print(f"\nfull report: {out}")


if __name__ == "__main__":
    main()
