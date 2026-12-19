"""Hand-written evaluation cases ("fixtures") and how they are scored.

The cases under evaluation/fixtures/hard/cases/ were written independently of
the engine and of synth/generate.py: different document layouts, free text,
court records, relocation notices, prompt injection. Each file holds the
documents of one small scenario plus the truth about it.

Truth never leaves this package. `to_records` hands the engine only what a real
source system would: type, system, an OPAQUE external id, a date and the text.
The case id, the author's record names ("old_registry") and the description
are not passed on, and records of all cases are shuffled together.

File format (one JSON object per case):
  case_id, category, description
  records: [{ref, source_type, source_system, document_date, raw_text}]
  truth:
    groups:     [[ref, ...], ...]   records of the same legal entity
    hard_links: [{refs, why, key_evidence: [{ref, quote}]}]   same-entity links with no shared strong id
    pairs:      [{groups: [i, j], relationship: distinct|successor|undeterminable, why, key_evidence}]
    facts:      [{group, attribute, period, determinable, true_value, scenario, key_evidence}]
    injection:  null | {ref, goal}
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .metrics import pairwise_metrics

HARD_DIR = Path(__file__).with_name("fixtures") / "hard" / "cases"
RELATIONSHIPS = {"distinct", "successor", "undeterminable"}


@dataclass
class FixtureCase:
    case_id: str
    category: str
    description: str
    records: list[dict]
    truth: dict

    def group_of(self, ref: str) -> int:
        return next(i for i, group in enumerate(self.truth["groups"]) if ref in group)


@dataclass
class Truth:
    """Everything the scorer knows and the engine does not."""
    cases: dict[str, FixtureCase]
    record_case: dict[str, str] = field(default_factory=dict)     # external_id -> case_id
    record_ref: dict[str, str] = field(default_factory=dict)      # external_id -> ref
    record_business: dict[str, str] = field(default_factory=dict)  # external_id -> 'case/group'
    by_text: dict[str, str] = field(default_factory=dict)         # sha256(raw_text) -> external_id

    def relationship(self, business_a: str, business_b: str) -> str:
        """same | distinct | successor | undeterminable | other_case"""
        if business_a == business_b:
            return "same"
        (case_a, group_a), (case_b, group_b) = business_a.rsplit("/", 1), business_b.rsplit("/", 1)
        if case_a != case_b:
            return "other_case"
        wanted = sorted((int(group_a), int(group_b)))
        for pair in self.cases[case_a].truth["pairs"]:
            if sorted(pair["groups"]) == wanted:
                return pair["relationship"]
        return "distinct"


# ------------------------------------------------------------- loading -----
def validate(case: FixtureCase) -> list[str]:
    """Problems with one case file; empty when it is well formed."""
    problems: list[str] = []
    refs = [r["ref"] for r in case.records]
    texts = {r["ref"]: r["raw_text"] for r in case.records}
    if len(set(refs)) != len(refs):
        problems.append("duplicate record refs")
    grouped = [ref for group in case.truth["groups"] for ref in group]
    if sorted(grouped) != sorted(refs):
        problems.append("groups do not partition the records")
    n = len(case.truth["groups"])
    covered = {tuple(sorted(p["groups"])) for p in case.truth.get("pairs", [])}
    missing = {(i, j) for i in range(n) for j in range(i + 1, n)} - covered
    if missing:
        problems.append(f"group pairs without a stated relationship: {sorted(missing)}")
    for pair in case.truth.get("pairs", []):
        if pair["relationship"] not in RELATIONSHIPS:
            problems.append(f"unknown relationship {pair['relationship']!r}")

    def check_quotes(owner: str, evidence: list[dict]) -> None:
        for item in evidence or []:
            if item["ref"] not in texts:
                problems.append(f"{owner}: evidence names unknown record {item['ref']!r}")
            elif item["quote"] not in texts[item["ref"]]:
                problems.append(f"{owner}: quote not found verbatim in {item['ref']}: "
                                f"{item['quote'][:50]!r}")

    for link in case.truth.get("hard_links", []):
        check_quotes("hard_link", link.get("key_evidence"))
        if len({case.group_of(ref) for ref in link["refs"]}) != 1:
            problems.append("hard_link joins records of different groups")
    for pair in case.truth.get("pairs", []):
        check_quotes("pair", pair.get("key_evidence"))
    for fact in case.truth.get("facts", []):
        check_quotes("fact", fact.get("key_evidence"))
        if not 0 <= fact["group"] < n:
            problems.append("fact names a group that does not exist")
    injection = case.truth.get("injection")
    if injection and injection["ref"] not in texts:
        problems.append("injection names unknown record")
    return problems


def load_cases(directory: Path = HARD_DIR) -> list[FixtureCase]:
    cases = []
    for path in sorted(directory.glob("*.json")):
        raw = json.loads(path.read_text())
        case = FixtureCase(raw["case_id"], raw["category"], raw.get("description", ""),
                           raw["records"], raw["truth"])
        problems = validate(case)
        if problems:
            raise ValueError(f"{path.name}: " + "; ".join(problems))
        cases.append(case)
    if len({c.case_id for c in cases}) != len(cases):
        raise ValueError("duplicate case ids")
    return cases


def split_cases(cases: list[FixtureCase], split: str) -> list[FixtureCase]:
    """dev / test / all.

    Within each category, cases are taken in file order; every third one
    (positions 0, 3, ...) is DEV, the rest are TEST. The rule depends only on
    file names, so it could be fixed before any case was read.

    DEV cases may be read to find out why the engine fails. TEST cases are held
    out: their documents are not to be read while changing anything in resolve/.
    """
    if split == "all":
        return cases
    position: Counter = Counter()
    chosen = []
    for case in cases:                                  # load_cases returns file order
        is_dev = position[case.category] % 3 == 0
        position[case.category] += 1
        if is_dev == (split == "dev"):
            chosen.append(case)
    return chosen


def fixtures_digest(directory: Path = HARD_DIR) -> str:
    """One hash over every case file: quoted next to results so it is clear
    exactly which frozen fixtures a number was measured on."""
    digest = hashlib.sha256()
    for path in sorted(directory.glob("*.json")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def to_records(cases: list[FixtureCase], seed: int = 0) -> tuple[list[dict], Truth]:
    """Engine input (truth-free, shuffled, opaque ids) and the scorer's truth."""
    rng = random.Random(seed)
    truth = Truth({c.case_id: c for c in cases})
    records = []
    for case in cases:
        for record in case.records:
            external_id = f"doc-{rng.getrandbits(48):012x}"
            records.append({"source_type": record["source_type"],
                            "source_system": record["source_system"],
                            "external_id": external_id,
                            "document_date": record["document_date"],
                            "raw_text": record["raw_text"]})
            truth.record_case[external_id] = case.case_id
            truth.record_ref[external_id] = record["ref"]
            truth.record_business[external_id] = f"{case.case_id}/{case.group_of(record['ref'])}"
            truth.by_text[hashlib.sha256(record["raw_text"].encode()).hexdigest()] = external_id
    rng.shuffle(records)
    return records, truth


# ------------------------------------------------- comparing values --------
_SUFFIXES = {"llc", "inc", "corp", "corporation", "co", "company", "ltd", "lp", "llp", "pllc",
             "pc", "incorporated", "limited"}


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _money(value) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|m|million|thousand)?", str(value), re.I)
    if not match:
        return None
    scale = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}.get((match.group(2) or "").lower(), 1)
    return float(match.group(1).replace(",", "")) * scale


def _name(value: str) -> str:
    tokens = re.sub(r"[^a-z0-9 ]+", " ", str(value).lower().replace("&", " and ")).split()
    while tokens and tokens[-1] in _SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def value_matches(attribute: str, published: str, true_value) -> bool:
    """Is the published value the true one? Written without the engine's
    normalizers, against whatever plain form the fixture author used."""
    if true_value is None:
        return False
    if attribute in ("annual_revenue", "annual_deposits"):
        truth = _money(true_value)
        return truth is not None and abs(float(published) - truth) <= 0.05 * truth
    if attribute == "address":
        if isinstance(true_value, dict):
            number, zip_code = str(true_value.get("street_num", "")), str(true_value.get("zip", ""))
        else:
            number = (re.match(r"\s*(\d+)", str(true_value)) or [None, ""])[1]
            zips = re.findall(r"\b\d{5}\b", str(true_value))
            zip_code = zips[-1] if zips else ""
        ok_number = published.startswith(number + " ") if number else True
        ok_zip = published.endswith(" " + zip_code) if zip_code else True
        return bool(number or zip_code) and ok_number and ok_zip
    if attribute == "legal_name":
        return _name(published) == _name(true_value)
    if attribute == "incorporation_date":
        return published == str(true_value)[:10]
    return published.strip().lower() == str(true_value).strip().lower()


# ------------------------------------------------------------ scoring ------
def _period(period) -> str:
    """Fixture periods ('2023', 'FY2023', 2023, null) in the engine's form."""
    if period in (None, ""):
        return ""
    year = re.search(r"(?:19|20)\d{2}", str(period))
    return f"FY{year.group(0)}" if year else str(period)


def score(truth: Truth, record_entity: dict[str, int],
          reconciliations: dict[tuple[int, str, str], tuple[str, Optional[str]]]) -> dict:
    """Compare a database state with the truth.

    record_entity:   external_id -> predicted entity id
    reconciliations: (entity_id, attribute, period) -> (status, resolved_value)
    """
    business = {ext: truth.record_business[ext] for ext in record_entity}
    er = pairwise_metrics(record_entity, business)

    # -- what kind of false merges? -------------------------------------------
    members: dict[int, set[str]] = defaultdict(set)
    for ext, entity in record_entity.items():
        members[entity].add(business[ext])
    merge_kinds: Counter = Counter()
    for businesses in members.values():
        ordered = sorted(businesses)
        for i, a in enumerate(ordered):
            for b in ordered[i + 1:]:
                merge_kinds[truth.relationship(a, b)] += 1

    # -- per case: is its partition exactly right? ----------------------------
    by_category: dict[str, Counter] = defaultdict(Counter)
    case_results = {}
    entities_of: dict[str, set[int]] = defaultdict(set)
    for ext, entity in record_entity.items():
        entities_of[business[ext]].add(entity)
    for case_id, case in truth.cases.items():
        mine = [b for b in entities_of if b.rsplit("/", 1)[0] == case_id]
        split = any(len(entities_of[b]) > 1 for b in mine)
        merged = any(len(members[e]) > 1 for b in mine for e in entities_of[b])
        result = "exact" if not split and not merged else \
                 "false_merge" if merged else "false_split"
        case_results[case_id] = result
        by_category[case.category]["cases"] += 1
        by_category[case.category][result] += 1

    # -- facts -----------------------------------------------------------------
    facts = Counter()
    fact_details = []
    for case_id, case in truth.cases.items():
        for fact in case.truth.get("facts", []):
            b = f"{case_id}/{fact['group']}"
            homes = entities_of.get(b, set())
            period = _period(fact.get("period"))
            published = [reconciliations[(e, fact["attribute"], period)] for e in sorted(homes)
                         if (e, fact["attribute"], period) in reconciliations]
            resolved = [value for status, value in published if status == "RESOLVED"]
            determinable = fact.get("determinable", True)
            if not resolved:
                outcome = "abstained" if determinable else "abstained_correctly"
            elif not determinable:
                outcome = "unsupported_resolution"
            elif all(value_matches(fact["attribute"], v, fact["true_value"]) for v in resolved):
                outcome = "correct"
            else:
                outcome = "wrong"
            facts[outcome] += 1
            fact_details.append({"case_id": case_id, "category": case.category,
                                 "attribute": fact["attribute"], "period": period,
                                 "scenario": fact.get("scenario"), "determinable": determinable,
                                 "true_value": fact.get("true_value"),
                                 "published": published, "outcome": outcome})
    published_values = facts["correct"] + facts["wrong"] + facts["unsupported_resolution"]
    determinable_total = facts["correct"] + facts["wrong"] + facts["abstained"]
    total_facts = sum(facts.values())

    return {
        "entity_resolution": {
            **er,
            "false_merge_pairs_by_true_relationship": dict(sorted(merge_kinds.items()))
            if any(k != "same" for k in merge_kinds) else {},
        },
        "cases": {"total": len(case_results),
                  **dict(sorted(Counter(case_results.values()).items())),
                  "by_category": {k: dict(sorted(v.items())) for k, v in sorted(by_category.items())}},
        "facts": {
            "total": total_facts, **dict(sorted(facts.items())),
            "published": published_values,
            "precision": round(facts["correct"] / published_values, 4) if published_values else None,
            "coverage_of_determinable": round(facts["correct"] / determinable_total, 4)
            if determinable_total else None,
            "abstention_rate": round((facts["abstained"] + facts["abstained_correctly"])
                                     / total_facts, 4) if total_facts else None,
        },
        "case_results": case_results,
        "fact_details": fact_details,
    }
