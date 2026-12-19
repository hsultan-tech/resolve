"""Reconciliation: given every claim about one attribute of one entity, decide
the canonical value — or explicitly decline to.

One pure function, `reconcile`, and four steps:

  1. GROUP   claims that say the same thing (same normalized value, or numbers
             within the attribute's tolerance).
  2. SCORE   each group: sum over independent source systems of
             authority x recency.
  3. DECIDE  resolved if the best group has enough support and clearly beats
             the runner-up; otherwise unresolved / insufficient evidence.
  4. LABEL   the kind of disagreement that was found.

No database, no clock, no randomness: the same claims always give the same verdict.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Optional

from . import config
from .config import AttrKind, AttributeSpec


class Status(str, Enum):
    RESOLVED = "RESOLVED"
    UNRESOLVED = "UNRESOLVED"                        # evidence conflicts, no clear winner
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"  # nothing conflicts, but too little support


class ContradictionType(str, Enum):
    NONE = "NONE"
    FORMAT_VARIANT = "FORMAT_VARIANT"
    ROUNDING = "ROUNDING"
    TEMPORAL_UPDATE = "TEMPORAL_UPDATE"
    SOURCE_CONFLICT = "SOURCE_CONFLICT"
    SUSPECTED_ENTITY_MISMATCH = "SUSPECTED_ENTITY_MISMATCH"


@dataclass(frozen=True, slots=True)
class ClaimView:
    """The parts of a claim that reconciliation needs."""
    id: int
    value_norm: str
    value_num: Optional[float]
    as_of: date
    source_type: str
    source_system: str
    quote: str


@dataclass(slots=True)
class Candidate:
    """One competing value and the evidence behind it."""
    value: str
    score: float
    claim_ids: list[int]


@dataclass(slots=True)
class Verdict:
    status: Status
    contradiction_type: ContradictionType
    resolved_value: Optional[str]
    rule: str
    rationale: str
    supporting_ids: list[int] = field(default_factory=list)
    conflicting_ids: list[int] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)


# ------------------------------------------------------------- step 1 ------
def group_claims(spec: AttributeSpec, claims: list[ClaimView]) -> list[list[ClaimView]]:
    """Split claims into groups that assert the same value."""
    if spec.numeric_tolerance > 0 and all(c.value_num is not None for c in claims):
        ordered = sorted(claims, key=lambda c: (c.value_num, c.id))
        groups: list[list[ClaimView]] = []
        anchor = 0.0
        for claim in ordered:
            # a group is anchored at its smallest value; no drifting chains
            if groups and claim.value_num <= anchor * (1 + spec.numeric_tolerance):
                groups[-1].append(claim)
            else:
                groups.append([claim])
                anchor = claim.value_num
        return groups

    by_value: dict[str, list[ClaimView]] = {}
    for claim in sorted(claims, key=lambda c: c.id):
        by_value.setdefault(claim.value_norm, []).append(claim)
    return list(by_value.values())


# ------------------------------------------------------------- step 2 ------
def claim_weight(attribute: str, spec: AttributeSpec, claim: ClaimView, newest: date) -> float:
    weight = config.authority(claim.source_type, attribute)
    if spec.kind is AttrKind.MUTABLE:
        age_days = (newest - claim.as_of).days
        weight *= 0.5 ** (age_days / config.RECENCY_HALF_LIFE_DAYS)
    return weight


def origin(claim: ClaimView) -> str:
    """Who is ultimately behind a claim. Claims with the same origin are not
    independent evidence. Self-reported documents all originate from the
    business itself, whichever system delivered them."""
    if claim.source_type in config.SELF_REPORTED_SOURCE_TYPES:
        return "self_reported"
    return claim.source_system


def group_score(attribute: str, spec: AttributeSpec, group: list[ClaimView], newest: date) -> float:
    """Each origin counts once (its strongest claim), so copies of one document
    or repeated self-reports cannot outvote an independent source."""
    best_per_origin: dict[str, float] = {}
    for claim in group:
        weight = claim_weight(attribute, spec, claim, newest)
        if weight > best_per_origin.get(origin(claim), 0.0):
            best_per_origin[origin(claim)] = weight
    return sum(best_per_origin.values())


def representative(attribute: str, group: list[ClaimView]) -> ClaimView:
    """The claim whose wording we report for a group: most authoritative, then newest."""
    return max(group, key=lambda c: (config.authority(c.source_type, attribute), c.as_of, -c.id))


def _max_authority(attribute: str, group: list[ClaimView]) -> float:
    return max(config.authority(c.source_type, attribute) for c in group)


# -------------------------------------------------------- steps 3 and 4 ----
def reconcile(attribute: str, claims: list[ClaimView]) -> Verdict:
    spec = config.ATTRIBUTES[attribute]
    if not claims:
        return Verdict(Status.INSUFFICIENT_EVIDENCE, ContradictionType.NONE, None,
                       "no_claims", "No source makes a claim about this attribute.")

    newest = max(c.as_of for c in claims)
    groups = group_claims(spec, claims)
    scored = [(group_score(attribute, spec, g, newest), g) for g in groups]
    # total order: score, then authority, then recency, then lowest claim id
    scored.sort(key=lambda sg: (-sg[0], -_max_authority(attribute, sg[1]),
                                -max(c.as_of for c in sg[1]).toordinal(),
                                min(c.id for c in sg[1])))
    candidates = [Candidate(representative(attribute, g).value_norm, round(s, 4),
                            sorted(c.id for c in g)) for s, g in scored]
    best_score, best = scored[0]
    best_ids = sorted(c.id for c in best)

    # ---- everyone agrees ---------------------------------------------------
    if len(scored) == 1:
        if len({c.value_norm for c in best}) > 1:
            kind = ContradictionType.ROUNDING
        elif len({c.quote for c in best}) > 1:
            kind = ContradictionType.FORMAT_VARIANT
        else:
            kind = ContradictionType.NONE
        if best_score >= config.MIN_SUPPORT:
            return Verdict(Status.RESOLVED, kind, candidates[0].value, "unanimous",
                           f"All {len(best)} claim(s) agree; independent support "
                           f"{best_score:.2f} >= {config.MIN_SUPPORT}.",
                           best_ids, [], candidates)
        return Verdict(Status.INSUFFICIENT_EVIDENCE, kind, None, "insufficient_support",
                       f"Claims agree but independent support {best_score:.2f} is below "
                       f"{config.MIN_SUPPORT}: uncorroborated low-authority source.",
                       best_ids, [], candidates)

    # ---- sources disagree --------------------------------------------------
    runner_score, runner = scored[1]
    other_ids = sorted(c.id for _s, g in scored[1:] for c in g)
    all_ids = sorted(c.id for c in claims)

    if (spec.kind is AttrKind.IMMUTABLE
            and _max_authority(attribute, best) >= config.AUTHORITATIVE
            and _max_authority(attribute, runner) >= config.AUTHORITATIVE):
        return Verdict(Status.UNRESOLVED, ContradictionType.SUSPECTED_ENTITY_MISMATCH, None,
                       "authoritative_sources_disagree",
                       "Two authoritative sources give different values for a fact that "
                       "cannot change. The records may describe different businesses.",
                       [], all_ids, candidates)

    clear_winner = (best_score >= config.MIN_SUPPORT
                    and best_score >= config.RESOLUTION_MARGIN * runner_score)
    if not clear_winner:
        return Verdict(Status.UNRESOLVED, ContradictionType.SOURCE_CONFLICT, None,
                       "no_clear_winner",
                       f"Best-supported value scores {best_score:.2f}, runner-up "
                       f"{runner_score:.2f}; need >= {config.MIN_SUPPORT} and a "
                       f"{config.RESOLUTION_MARGIN}x margin.",
                       [], all_ids, candidates)

    oldest_winning = min(c.as_of for c in best)
    newest_losing = max(c.as_of for _s, g in scored[1:] for c in g)
    if spec.kind is AttrKind.MUTABLE and oldest_winning > newest_losing:
        kind = ContradictionType.TEMPORAL_UPDATE
        why = "every supporting claim is newer than every dissenting claim (value changed over time)"
    else:
        kind = ContradictionType.SOURCE_CONFLICT
        why = "sources disagree; the winner has stronger independent, authoritative support"
    return Verdict(Status.RESOLVED, kind, candidates[0].value, "weighted_evidence",
                   f"Score {best_score:.2f} vs {runner_score:.2f} "
                   f"(margin {config.RESOLUTION_MARGIN}x met): {why}.",
                   best_ids, other_ids, candidates)
