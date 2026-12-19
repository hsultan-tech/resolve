"""The deterministic gate. No model output changes the database unless it
passes every check here. Pure functions over the case snapshot.

For a MERGE (same_entity) all of these must hold:
  evidence          at least one accepted quote is cited (verbatim, in scope,
                    not from a document flagged for instruction-like text)
  cannot_link       the two record sets do not carry two different tax ids
  names_compatible  their names are at least broadly similar
  cross_reference   a cited quote, taken from a record on one side, contains a
                    STRONG identifier (address, phone or tax id) that belongs
                    to the other side and not to its own side
  evidence_authority that quote comes from a source type trusted enough to
                    speak about relationships (a web listing is not)

The model supplies judgment ("this sentence says they moved from there").
The verifier supplies grounding ("that sentence exists, and the address in it
really is the other record set's address"). Neither is sufficient alone.
"""
from __future__ import annotations

import re

from .. import config
from ..matching import name_similarity
from ..normalize import normalize_name, parse_date, parse_money
from .context import CaseContext, mentions, squash
from .types import Check, Evidence, Proposal, Validation

STRONG_IDENTIFIERS = ("address", "phone", "tax_id")


def _cited(proposal: Proposal, evidence: dict[str, Evidence]) -> tuple[list[Evidence], Check]:
    unknown = [e for e in proposal.evidence_ids if e not in evidence]
    cited = [evidence[e] for e in proposal.evidence_ids if e in evidence]
    rejected = [e.id for e in cited if not e.accepted]
    good = [e for e in cited if e.accepted]
    if unknown:
        return good, Check("evidence", False, f"unknown evidence ids: {unknown}")
    if rejected:
        return good, Check("evidence", False, f"cites evidence that failed validation: {rejected}")
    if not good:
        return good, Check("evidence", False, "no accepted evidence cited")
    return good, Check("evidence", True, f"{len(good)} accepted quote(s) cited")


def _basis(ctx: CaseContext, deciding: list[Evidence]) -> str:
    types = {ctx.records[e.record_id].source_type for e in deciding}
    return "self_reported" if types <= config.SELF_REPORTED_SOURCE_TYPES else "third_party"


# ------------------------------------------------------------ identity ----
def verify_relationship(ctx: CaseContext, proposal: Proposal,
                        evidence: dict[str, Evidence]) -> Validation:
    a, b = ctx.subject_entities
    if proposal.decision == "undetermined":
        return Validation(False, "none", [Check("abstained", True, "agent abstained; nothing to apply")])

    cited, evidence_check = _cited(proposal, evidence)
    checks = [evidence_check]

    # Which cited quotes tie one side to the other?
    strong: list[Evidence] = []
    weak: list[Evidence] = []
    details: list[str] = []
    for item in cited:
        own = ctx.records[item.record_id].entity_id
        if own not in (a, b):
            continue                                  # a neighbour's record proves nothing here
        other = b if own == a else a
        found = mentions(item.quote, ctx.identity(other), ctx.identity(own))
        if any(k in found for k in STRONG_IDENTIFIERS):
            strong.append(item)
            details.append(f"{item.id} names the other side's {sorted(found)}")
        elif found:
            weak.append(item)
            details.append(f"{item.id} names the other side's name only")

    if proposal.decision == "distinct":
        accepted = evidence_check.passed
        return Validation(accepted, "link_distinct" if accepted else "none", checks,
                          _basis(ctx, cited) if cited else "")

    if proposal.decision == "successor":
        linked = strong + weak
        checks.append(Check("cross_reference", bool(linked),
                            "; ".join(details) or "no cited quote from one side mentions the other"))
        accepted = all(c.passed for c in checks)
        return Validation(accepted, "link_successor" if accepted else "none", checks,
                          _basis(ctx, linked) if linked else "")

    # ---- same_entity: the only decision that merges records ---------------
    ia, ib = ctx.identity(a), ctx.identity(b)
    tax_ids = ia.tax_ids | ib.tax_ids
    checks.append(Check("cannot_link", len(tax_ids) <= 1,
                        "at most one tax id across both sides" if len(tax_ids) <= 1
                        else f"two different tax ids: {sorted(tax_ids)}"))

    best = max((name_similarity(x, y) for x in ia.names for y in ib.names), default=0.0)
    checks.append(Check("names_compatible", best >= config.MERGE_MIN_NAME_SIMILARITY,
                        f"best name similarity {best:.2f} (need {config.MERGE_MIN_NAME_SIMILARITY})"))

    checks.append(Check("cross_reference", bool(strong),
                        "; ".join(details) or "no cited quote contains an address, phone or tax id "
                                              "of the other side"))

    trusted = [e for e in strong
               if config.RELATIONSHIP_EVIDENCE_AUTHORITY.get(
                   ctx.records[e.record_id].source_type, 0.0) >= config.RELATIONSHIP_EVIDENCE_MIN]
    checks.append(Check("evidence_authority", bool(trusted),
                        "cross-reference comes from a source trusted for relationships" if trusted
                        else "cross-reference comes only from low-authority sources"))

    accepted = all(c.passed for c in checks)
    return Validation(accepted, "merge" if accepted else "none", checks,
                      _basis(ctx, trusted) if trusted else "")


# --------------------------------------------------------------- claims ----
_MONEY_TOKEN = re.compile(r"\$\s?[0-9][0-9,]*(?:\.[0-9]+)?\s?(?:k|m|mm|million|thousand)?\b", re.I)
_DATE_TOKEN = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|[A-Z][a-z]+ \d{1,2}, \d{4})\b")


def value_mentioned(attribute: str, value: str, quote: str) -> bool:
    """Does the quote actually contain the candidate value?"""
    value_type = config.ATTRIBUTES[attribute].value_type
    if value_type == "money":
        target = float(value)
        tolerance = config.ATTRIBUTES[attribute].numeric_tolerance
        amounts = (parse_money(m.group(0)) for m in _MONEY_TOKEN.finditer(quote))
        return any(x is not None and abs(x - target) <= tolerance * target for x in amounts)
    if value_type == "date":
        dates = (parse_date(m.group(0)) for m in _DATE_TOKEN.finditer(quote))
        return any(d is not None and d.isoformat() == value for d in dates)
    if value_type == "address":
        tokens = value.split()                     # '900 oak ave akron oh 44310'
        return len(tokens) >= 2 and f" {tokens[0]} {tokens[1]} " in f" {squash(quote)} "
    if value_type == "name":
        return f" {value} " in f" {normalize_name(quote)} "
    return re.search(rf"\b{re.escape(value)}\b", quote.lower()) is not None   # status words


def verify_claim_resolution(ctx: CaseContext, proposal: Proposal,
                            evidence: dict[str, Evidence]) -> Validation:
    if proposal.decision == "abstain":
        return Validation(False, "none", [Check("abstained", True, "agent abstained; nothing to apply")])

    recon = ctx.reconciliation(ctx.case.reconciliation_id)
    checks = [Check("still_unresolved", recon is not None and recon.status == "UNRESOLVED",
                    "reconciliation is open" if recon and recon.status == "UNRESOLVED"
                    else "reconciliation is missing or no longer unresolved")]
    if not checks[0].passed:
        return Validation(False, "none", checks)

    candidates = [c["value"] for c in recon.candidates]
    checks.append(Check("existing_candidate", proposal.value in candidates,
                        "value is one of the existing candidates" if proposal.value in candidates
                        else f"value {proposal.value!r} is not among the candidates {candidates}"))

    cited, evidence_check = _cited(proposal, evidence)
    cited = [e for e in cited if ctx.records[e.record_id].entity_id == recon.entity_id]
    checks.append(evidence_check)

    # The evidence must mention the chosen value AND be something other than the
    # disputed claim lines themselves (otherwise it merely restates the conflict).
    claim_spans = [(c.record_id, c.span_start, c.span_end) for c in ctx.claims
                   if c.entity_id == recon.entity_id and c.attribute == recon.attribute
                   and c.period == recon.period]

    def is_new(item: Evidence) -> bool:
        start, end = item.span_start, item.span_start + len(item.quote)
        return not any(rid == item.record_id and start < span_end and span_start < end
                       for rid, span_start, span_end in claim_spans)

    supporting = [e for e in cited if proposal.value in candidates
                  and value_mentioned(recon.attribute, proposal.value, e.quote)]
    checks.append(Check("value_mentioned", bool(supporting),
                        "a cited quote states the chosen value" if supporting
                        else "no cited quote states the chosen value"))
    fresh = [e for e in supporting if is_new(e)]
    checks.append(Check("new_evidence", bool(fresh),
                        "evidence lies outside the disputed claim lines" if fresh
                        else "evidence only restates a disputed claim"))
    trusted = [e for e in fresh
               if config.authority(ctx.records[e.record_id].source_type, recon.attribute)
               >= config.CLAIM_EVIDENCE_MIN]
    checks.append(Check("evidence_authority", bool(trusted),
                        "evidence source is trusted enough for this attribute" if trusted
                        else "evidence comes only from low-authority sources"))

    accepted = all(c.passed for c in checks)
    return Validation(accepted, "resolve_claim" if accepted else "none", checks,
                      _basis(ctx, trusted) if trusted else "")


def verify(ctx: CaseContext, proposal: Proposal, evidence: dict[str, Evidence]) -> Validation:
    if ctx.case.kind == "identity" and proposal.kind == "relationship":
        return verify_relationship(ctx, proposal, evidence)
    if ctx.case.kind == "claim" and proposal.kind == "claim_resolution":
        return verify_claim_resolution(ctx, proposal, evidence)
    return Validation(False, "none", [Check("proposal_kind", False,
                                            f"{proposal.kind} proposal in a {ctx.case.kind} case")])
