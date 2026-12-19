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

    [case], _ = service.select_identity_cases(conn)
    assert {case.entity_a, case.entity_b} == {old, new}
    first = service.investigate(conn, case, rule_based_adapter())
    assert first["scripted"] is True and first["cost_usd"] is None
    assert (first["proposal"]["decision"], first["outcome"]) == ("undetermined", "abstained")
    assert conn.execute("SELECT count(*) FROM record_links").fetchone()[0] == 0
    assert service.select_identity_cases(conn)[0] == []        # not asked again without new evidence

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
