"""Regression test for the recorded demonstration (demo/).

The three acts run against a real PostgreSQL with the rule-based stand-in
(SCRIPTED, not a model). If this passes, the documents still behave as the
demo guide says; it says nothing about what a real model would do.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from demo import load as demo_load, scenario
from demo.rule_based import rule_based_adapter
from demo.serve import build_app
from resolve.investigate import service
from resolve.models import RecordIn
from resolve import pipeline


def facts(conn, entity_id: int) -> dict:
    return {attribute: (status, value) for attribute, status, value in conn.execute(
        "SELECT attribute, status, resolved_value FROM reconciliations WHERE entity_id = %s",
        (entity_id,))}


def test_new_evidence_turns_an_abstention_into_a_verified_merge(conn):
    # ---- act 1: one business, two entities, an open fact, an honest abstention
    old, new = demo_load.load(conn)["story_entities"]
    assert facts(conn, old)["incorporation_date"] == ("INSUFFICIENT_EVIDENCE", None)
    assert facts(conn, old)["address"][1].startswith("18 wharf")
    assert "business_status" not in facts(conn, old)

    [case] = [c for c in service.select_identity_cases(conn)[0]
              if {c.entity_a, c.entity_b} == {old, new}]
    first = service.investigate(conn, case, rule_based_adapter())
    assert first["scripted"] is True and first["cost_usd"] is None
    assert (first["proposal"]["decision"], first["outcome"]) == ("undetermined", "abstained")
    assert conn.execute("SELECT count(*) FROM record_links").fetchone()[0] == 0
    assert case not in service.select_identity_cases(conn)[0]  # not asked again without new evidence

    # ---- act 2: the filing arrives; only its entity is touched; the case re-opens
    result = pipeline.ingest_incremental(conn, RecordIn(**scenario.CHANGE_OF_OFFICE))
    assert result["entity_id"] == new and result["merged_entity_ids"] == []
    assert facts(conn, old)["incorporation_date"][0] == "INSUFFICIENT_EVIDENCE"   # untouched
    [reopened] = service.cases_for_entity(conn, new)
    assert reopened == case

    # ---- act 3: the filing's line is cited; the verifier accepts; the profile changes
    second = service.investigate(conn, reopened, rule_based_adapter())
    assert second["outcome"] == "applied" and second["validation"]["action"] == "merge"
    assert all(check["passed"] for check in second["validation"]["checks"])
    [quote] = second["proposal"]["evidence"]
    assert "18 Wharf Street" in quote["quote"]
    raw = conn.execute("SELECT raw_text FROM source_records WHERE id = %s",
                       (quote["record_id"],)).fetchone()[0]
    assert quote["quote"] in raw and raw == scenario.CHANGE_OF_OFFICE["raw_text"]

    merged = second["validation"]["applied"]["kept_entity_id"]
    profile = facts(conn, merged)
    assert profile["incorporation_date"] == ("RESOLVED", "2016-03-22")
    assert profile["business_status"] == ("RESOLVED", "active")
    assert profile["address"][0] == "RESOLVED" and profile["address"][1].startswith("240 ocean")
    assert conn.execute("SELECT count(*) FROM entity_records WHERE entity_id = %s",
                        (merged,)).fetchone()[0] == 7


def test_the_demo_server_labels_the_stand_in_and_serves_the_new_document(conn, database_url):
    demo_load.load(conn)
    conn.commit()
    client = TestClient(build_app(database_url, "rule-based"))
    availability = client.get("/investigations/availability").json()
    assert availability["available"] is True and availability["scripted"] is True
    served = client.get("/demo/scenario").json()
    assert served["new_evidence"] == scenario.CHANGE_OF_OFFICE
    assert "Synthetic" in served["disclosure"]


def test_the_counter_example_stays_open_however_often_it_is_asked(conn):
    """The other half of the demonstration: questions no document decides. A
    look-alike listing in another town, and two tax transcripts that disagree."""
    demo_load.load(conn)
    sailmaker, listing = [conn.execute(
        "SELECT er.entity_id FROM entity_records er JOIN source_records s ON s.id = er.record_id "
        "WHERE s.external_id = %s", (external_id,)).fetchone()[0]
        for external_id in ("demo-bg-1", "demo-lookalike-listing")]
    assert sailmaker != listing
    assert facts(conn, sailmaker)["annual_revenue"] == ("UNRESOLVED", None)
    before = conn.execute("SELECT entity_id, attribute, status, resolved_value FROM reconciliations "
                          "ORDER BY 1, 2").fetchall()

    [same_business] = [c for c in service.select_identity_cases(conn)[0]
                       if {c.entity_a, c.entity_b} == {sailmaker, listing}]
    [which_value], _ = service.select_claim_cases(conn)
    for case in (same_business, which_value):
        run = service.investigate(conn, case, rule_based_adapter())
        assert run["outcome"] == "abstained" and run["scripted"] is True

    assert conn.execute("SELECT entity_id, attribute, status, resolved_value FROM reconciliations "
                        "ORDER BY 1, 2").fetchall() == before
    assert conn.execute("SELECT count(*) FROM record_links").fetchone()[0] == 0
    # both conflicting figures are still shown; neither was published
    shown = conn.execute(
        "SELECT c.value_norm FROM claims c JOIN entity_records er ON er.record_id = c.record_id "
        "JOIN source_records s ON s.id = c.record_id WHERE er.entity_id = %s "
        "AND c.attribute = 'annual_revenue' AND s.source_type = 'tax_transcript' ORDER BY 1",
        (sailmaker,)).fetchall()
    assert [value for (value,) in shown] == ["1034000.00", "1196400.00"]


def test_the_summary_keeps_a_live_demonstration_apart_from_the_evaluations():
    """A real model on the demo scenario is a demonstration: it must be labelled
    as one, carry no quality score, name its engine, and never appear as a row
    of an evaluation set."""
    from evaluation import summary

    built = summary.build()
    demos = built["live_demonstrations"]
    assert demos, "the saved live demonstration is listed"
    for demo in demos:
        assert demo["kind"] == "demonstration" and demo["is_benchmark"] is False
        assert demo["scripted"] is False and demo["model"] and demo["synthetic_data"] is True
        assert "commit" in demo["engine"] and demo["engine_basis"] and demo["what_it_is_not"]
        assert not {"precision", "recall", "false_merge_pairs"} & set(demo)
        runs = demo["runs"]
        assert len(runs) == demo["totals"]["investigations"]
        assert round(sum(r["estimated_cost_usd"] for r in runs), 6) == \
            demo["totals"]["estimated_cost_usd"] <= demo["budget"]["limit_usd"]
        assert sum(demo["outcomes"].values()) == len(runs)
        for run in runs:                       # nothing merged without the verifier's yes
            if run["applied"]:
                verifier = run["verifier"]
                assert verifier["accepted"] and verifier["checks_passed"] == verifier["checks_total"]
            assert not {"precision", "recall"} & set(run)
    demo_files = {d["file"] for d in demos} | {d["detail_file"] for d in demos}
    for fixture_set in built["sets"]:
        for row in fixture_set["rows"]:
            assert row.get("provenance", {}).get("file") not in demo_files
