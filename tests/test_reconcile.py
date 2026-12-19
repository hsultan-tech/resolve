import random
from datetime import date

from resolve.reconcile import ClaimView, ContradictionType, Status, reconcile

_next_id = iter(range(1, 10_000))


def claim(value, source_type, as_of="2025-05-01", system=None, number=None, quote=None):
    return ClaimView(id=next(_next_id), value_norm=value, value_num=number,
                     as_of=date.fromisoformat(as_of), source_type=source_type,
                     source_system=system or source_type, quote=quote or value)


def money(amount, source_type, **kw):
    return claim(f"{amount:.2f}", source_type, number=float(amount), **kw)


# ------------------------------------------------------------ agreement ----
def test_no_claims_is_insufficient_evidence():
    verdict = reconcile("address", [])
    assert verdict.status is Status.INSUFFICIENT_EVIDENCE and verdict.resolved_value is None


def test_sources_that_agree_resolve_and_all_are_cited():
    claims = [claim("2011-03-15", "registry", quote="03/15/2011"),
              claim("2011-03-15", "application", quote="2011-03-15")]
    verdict = reconcile("incorporation_date", claims)
    assert verdict.status is Status.RESOLVED
    assert verdict.resolved_value == "2011-03-15"
    assert verdict.contradiction_type is ContradictionType.FORMAT_VARIANT
    assert verdict.supporting_ids == sorted(c.id for c in claims)
    assert verdict.conflicting_ids == []


def test_numbers_within_tolerance_are_rounding_not_conflict():
    claims = [money(1_214_300, "tax_transcript"), money(1_210_000, "application", quote="$1.21M")]
    verdict = reconcile("annual_revenue", claims)
    assert verdict.status is Status.RESOLVED
    assert verdict.contradiction_type is ContradictionType.ROUNDING
    assert verdict.resolved_value == "1214300.00"        # the authoritative source's figure


def test_single_self_reported_claim_is_not_enough():
    verdict = reconcile("annual_revenue", [money(2_000_000, "application")])
    assert verdict.status is Status.INSUFFICIENT_EVIDENCE
    assert verdict.resolved_value is None
    assert len(verdict.supporting_ids) == 1              # the claim is still shown


def test_the_same_applicant_on_two_portals_does_not_corroborate_itself():
    claims = [claim("2013-03-15", "application", system="loan_portal_a"),
              claim("2013-03-15", "application", system="loan_portal_b")]
    verdict = reconcile("incorporation_date", claims)
    assert verdict.status is Status.INSUFFICIENT_EVIDENCE


def test_single_authoritative_claim_is_enough():
    verdict = reconcile("business_status", [claim("active", "registry")])
    assert verdict.status is Status.RESOLVED and verdict.rule == "unanimous"


# --------------------------------------------------------- disagreement ----
def test_inflated_self_report_loses_to_tax_transcript_and_is_preserved():
    stated = money(1_900_000, "application")
    filed = money(1_200_000, "tax_transcript")
    verdict = reconcile("annual_revenue", [stated, filed])
    assert verdict.status is Status.RESOLVED
    assert verdict.contradiction_type is ContradictionType.SOURCE_CONFLICT
    assert verdict.resolved_value == "1200000.00"
    assert verdict.supporting_ids == [filed.id]
    assert verdict.conflicting_ids == [stated.id]        # dissent is kept, not dropped


def test_two_equally_weak_sources_that_disagree_stay_unresolved():
    claims = [money(1_000_000, "application", system="loan_portal_a"),
              money(1_600_000, "application", system="loan_portal_b")]
    verdict = reconcile("annual_revenue", claims)
    assert verdict.status is Status.UNRESOLVED
    assert verdict.resolved_value is None
    assert verdict.conflicting_ids == sorted(c.id for c in claims)
    assert len(verdict.candidates) == 2


def test_relocation_is_a_temporal_update_not_a_conflict():
    old = claim("12 elm st dayton oh 45402", "registry", as_of="2021-06-01")
    new = [claim("900 oak ave dayton oh 45410", "application", as_of="2025-05-01"),
           claim("900 oak ave dayton oh 45410", "tax_transcript", as_of="2025-04-01")]
    verdict = reconcile("address", [old, *new])
    assert verdict.status is Status.RESOLVED
    assert verdict.contradiction_type is ContradictionType.TEMPORAL_UPDATE
    assert verdict.resolved_value == "900 oak ave dayton oh 45410"
    assert verdict.conflicting_ids == [old.id]


def test_recent_authoritative_source_is_not_overridden_by_a_newer_self_report():
    registry = claim("12 elm st dayton oh 45402", "registry", as_of="2025-03-01")
    applicant = claim("900 oak ave dayton oh 45410", "application", as_of="2025-05-01")
    verdict = reconcile("address", [registry, applicant])
    assert verdict.resolved_value != "900 oak ave dayton oh 45410"


def test_stale_listing_against_a_lone_self_report_is_unresolved():
    applicant = claim("900 oak ave dayton oh 45410", "application", as_of="2025-05-01")
    directory = claim("12 elm st dayton oh 45402", "directory", as_of="2025-05-20")
    verdict = reconcile("address", [applicant, directory])
    assert verdict.status is Status.UNRESOLVED


def test_copies_from_one_source_system_do_not_outvote_an_independent_source():
    copies = [money(1_900_000, "application", system="loan_portal_a") for _ in range(6)]
    filed = money(1_200_000, "tax_transcript")
    verdict = reconcile("annual_revenue", [*copies, filed])
    assert verdict.resolved_value == "1200000.00"


def test_authoritative_sources_disagreeing_on_an_immutable_fact_flags_the_merge():
    claims = [claim("2011-03-15", "registry", system="registry_oh"),
              claim("1998-07-01", "registry", system="registry_ok")]
    verdict = reconcile("incorporation_date", claims)
    assert verdict.status is Status.UNRESOLVED
    assert verdict.contradiction_type is ContradictionType.SUSPECTED_ENTITY_MISMATCH


def test_registry_beats_application_on_incorporation_date():
    verdict = reconcile("incorporation_date",
                        [claim("2011-03-15", "registry"), claim("2013-03-15", "application")])
    assert verdict.status is Status.RESOLVED and verdict.resolved_value == "2011-03-15"
    assert verdict.contradiction_type is ContradictionType.SOURCE_CONFLICT


# ---------------------------------------------------------- determinism ----
def test_verdict_does_not_depend_on_claim_order():
    claims = [claim("a st 1", "application", as_of="2025-05-01"),
              claim("b st 2", "directory", as_of="2025-05-02"),
              claim("a st 1", "bank_statement", as_of="2025-01-10"),
              claim("c st 3", "registry", as_of="2022-01-10"),
              claim("b st 2", "tax_transcript", as_of="2025-04-10")]
    expected = reconcile("address", claims)
    rng = random.Random(0)
    for _ in range(10):
        rng.shuffle(claims)
        assert reconcile("address", claims) == expected


def test_a_value_is_published_only_when_resolved():
    rng = random.Random(5)
    sources = ["application", "directory", "registry", "tax_transcript", "bank_statement"]
    for _ in range(300):
        claims = [claim(rng.choice(["x", "y", "z"]), rng.choice(sources),
                        as_of=f"202{rng.randrange(2, 6)}-0{rng.randrange(1, 10)}-15")
                  for _ in range(rng.randrange(1, 6))]
        verdict = reconcile("address", claims)
        assert (verdict.status is Status.RESOLVED) == (verdict.resolved_value is not None)
        if verdict.status is Status.RESOLVED:
            assert verdict.supporting_ids              # never resolved without evidence
        cited = set(verdict.supporting_ids) | set(verdict.conflicting_ids)
        assert cited == {c.id for c in claims}          # no claim silently dropped
