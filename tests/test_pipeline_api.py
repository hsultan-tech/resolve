"""End-to-end tests against a real PostgreSQL: ingest -> match -> reconcile -> API."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from resolve import pipeline
from resolve.api import create_app
from resolve.models import RecordIn


def doc(source_type, system, external_id, day, text):
    return RecordIn(source_type=source_type, source_system=system, external_id=external_id,
                    document_date=day, raw_text=text)


HARBOR_APPLICATION = doc("application", "loan_portal_a", "app-1", "2025-05-02", """SMALL BUSINESS LOAN APPLICATION
Business Name: Harbor Ridge Plumbing LLC
EIN: 12-3456789
Phone: (937) 555-0134
Business Address: 4821 Maple Street, Suite 210, Dayton, OH 45402
Annual Revenue (FY2024): $1,900,000
Date Established: 2013-03-15
""")
HARBOR_REGISTRY = doc("registry", "state_registry", "reg-1", "2025-04-10", """SECRETARY OF STATE - BUSINESS ENTITY RECORD
Entity Name: HARBOR RIDGE PLUMBING, L.L.C.
Entity Status: Active
Formation Date: 03/15/2011
Principal Office: 4821 MAPLE ST STE 210 DAYTON OH 45402
""")
HARBOR_DIRECTORY = doc("directory", "web_directory", "dir-1", "2025-05-20", """BUSINESS DIRECTORY LISTING
Listing Name: Harbor Ridge Plumbng
Location: 4821 Maple St, Dayton, OH 45402
Phone: 937-555-0134
""")
# Same name, different company: other city, other tax id.
TWIN_APPLICATION = doc("application", "loan_portal_a", "app-2", "2025-05-03", """SMALL BUSINESS LOAN APPLICATION
Business Name: Harbor Ridge Plumbing LLC
EIN: 98-7654321
Phone: (918) 555-0177
Business Address: 77 Oak Avenue, Tulsa, OK 74103
Annual Revenue (FY2024): $400,000
Date Established: 2019-01-07
""")
# Different company in the same building.
COTENANT_APPLICATION = doc("application", "loan_portal_a", "app-3", "2025-05-04", """SMALL BUSINESS LOAN APPLICATION
Business Name: Zenith Vale Analytics Inc
EIN: 55-1112222
Business Address: 4821 Maple Street, Suite 300, Dayton, OH 45402
Annual Revenue (FY2024): $750,000
Date Established: 2020-09-01
""")
# Arrives later: the tax transcript that contradicts the application's revenue.
HARBOR_TRANSCRIPT = doc("tax_transcript", "irs_transcripts", "tx-1", "2025-04-20", """TAX RETURN TRANSCRIPT
Taxpayer Name: HARBOR RIDGE PLUMBING LLC
EIN: 12-3456789
Address: 4821 Maple Street, Dayton, OH 45402
Gross Receipts (2024): $1,200,000
""")

BATCH = [HARBOR_APPLICATION, HARBOR_REGISTRY, HARBOR_DIRECTORY, TWIN_APPLICATION,
         COTENANT_APPLICATION]


@pytest.fixture
def client(conn, database_url):
    pipeline.run_batch(conn, BATCH)
    return TestClient(create_app(database_url))


def entity_of(conn, external_id):
    return conn.execute(
        "SELECT er.entity_id FROM source_records s JOIN entity_records er ON er.record_id = s.id "
        "WHERE s.external_id = %s", (external_id,)).fetchone()[0]


def by_attribute(reconciliations):
    return {r["attribute"]: r for r in reconciliations}


def test_records_of_one_business_are_grouped_and_lookalikes_are_not(conn, client):
    harbor = entity_of(conn, "app-1")
    assert entity_of(conn, "reg-1") == harbor            # no tax id: matched on name + address
    assert entity_of(conn, "dir-1") == harbor            # typo in name: matched on phone + address
    assert entity_of(conn, "app-2") != harbor            # same name, different tax id
    assert entity_of(conn, "app-3") != harbor            # same address, different name
    assert client.get("/stats").json()["entities"] == 3


def test_entity_endpoint_explains_why_records_were_linked(conn, client):
    body = client.get(f"/entities/{entity_of(conn, 'app-1')}").json()
    assert body["canonical_name"] == "HARBOR RIDGE PLUMBING, L.L.C."   # registry wording
    assert len(body["records"]) == 3
    matches = [e for e in body["match_edges"] if e["decision"] == "match"]
    assert matches and all("weights" in e["features"] for e in matches)


def test_reconciliations_carry_verified_evidence(conn, client):
    recs = by_attribute(client.get(f"/entities/{entity_of(conn, 'app-1')}/reconciliations").json())

    # Registry (authoritative) vs application (self-reported) on an immutable fact.
    founded = recs["incorporation_date"]
    assert founded["status"] == "RESOLVED" and founded["resolved_value"] == "2011-03-15"
    assert founded["contradiction_type"] == "SOURCE_CONFLICT"
    assert [e["quote"] for e in founded["supporting"]] == ["03/15/2011"]
    assert [e["quote"] for e in founded["conflicting"]] == ["2013-03-15"]

    # Three sources, three spellings of one address.
    address = recs["address"]
    assert address["status"] == "RESOLVED" and address["contradiction_type"] == "FORMAT_VARIANT"
    assert len(address["supporting"]) == 3

    # Only the applicant states revenue: abstain, but show the claim.
    revenue = recs["annual_revenue"]
    assert revenue["status"] == "INSUFFICIENT_EVIDENCE" and revenue["resolved_value"] is None
    assert revenue["supporting"][0]["quote"] == "$1,900,000"

    # Every piece of evidence in every verdict checks out against its source text.
    for rec in recs.values():
        for evidence in rec["supporting"] + rec["conflicting"]:
            assert evidence["verified"], evidence
            source = client.get(f"/records/{evidence['record_id']}").json()["raw_text"]
            assert source[evidence["span_start"]:evidence["span_end"]] == evidence["quote"]


def test_new_evidence_updates_only_the_affected_entity(conn, client):
    harbor = entity_of(conn, "app-1")
    twin_before = client.get(f"/entities/{entity_of(conn, 'app-2')}/reconciliations").json()

    response = client.post("/records", json=HARBOR_TRANSCRIPT.model_dump(mode="json"))
    assert response.status_code == 200
    body = response.json()
    assert body["created"] and body["entity_id"] == harbor and not body["entity_created"]

    revenue = by_attribute(body["reconciliations"])["annual_revenue"]
    assert revenue["status"] == "RESOLVED" and revenue["resolved_value"] == "1200000.00"
    assert revenue["contradiction_type"] == "SOURCE_CONFLICT"
    assert revenue["conflicting"][0]["quote"] == "$1,900,000"      # the inflated figure stays visible

    twin_after = client.get(f"/entities/{entity_of(conn, 'app-2')}/reconciliations").json()
    assert twin_after == twin_before


def test_posting_the_same_document_twice_changes_nothing(conn, client):
    first = client.post("/records", json=HARBOR_TRANSCRIPT.model_dump(mode="json")).json()
    before = client.get("/stats").json()
    second = client.post("/records", json=HARBOR_TRANSCRIPT.model_dump(mode="json")).json()
    assert first["created"] and not second["created"]
    assert second["record_id"] == first["record_id"]
    assert client.get("/stats").json() == before


def test_unknown_business_founds_a_new_entity(conn, client):
    new = doc("directory", "web_directory", "dir-9", "2025-06-01",
              "BUSINESS DIRECTORY LISTING\nListing Name: Onyx Quay Coffee\n"
              "Location: 10 Dock Rd, Erie, PA 16501\n")
    body = client.post("/records", json=new.model_dump(mode="json")).json()
    assert body["entity_created"] and body["merged_entity_ids"] == []
    assert client.get("/stats").json()["entities"] == 4


def test_a_record_that_connects_two_entities_merges_them(conn, database_url):
    # Bank record (phone, old address) and directory listing (new address, misspelled
    # name, no phone) are not enough alike to merge on their own...
    bank = doc("bank_statement", "core_banking", "bank-1", "2025-01-20",
               "BUSINESS ACCOUNT ANNUAL SUMMARY\nAccount Holder: CEDAR MESA FREIGHT\n"
               "Mailing Address: 12 Elm St, Akron, OH 44301\nPhone: 330-555-0101\n"
               "Total Deposits (FY2024): $500,000.00\n")
    directory = doc("directory", "web_directory", "dir-2", "2025-05-01",
                    "BUSINESS DIRECTORY LISTING\nListing Name: Cedar Mesa Frieght\n"
                    "Location: 900 Oak Ave, Akron, OH 44310\n")
    pipeline.run_batch(conn, [bank, directory])
    assert entity_of(conn, "bank-1") != entity_of(conn, "dir-2")

    # ...until an application arrives carrying the bank's phone and the directory's address.
    bridge = doc("application", "loan_portal_a", "app-7", "2025-05-10",
                 "SMALL BUSINESS LOAN APPLICATION\nBusiness Name: Cedar Mesa Freight LLC\n"
                 "Phone: 330.555.0101\nBusiness Address: 900 Oak Avenue, Akron, OH 44310\n")
    body = TestClient(create_app(database_url)).post(
        "/records", json=bridge.model_dump(mode="json")).json()
    assert len(body["merged_entity_ids"]) == 1
    assert entity_of(conn, "bank-1") == entity_of(conn, "dir-2") == body["entity_id"]


def test_incremental_ingest_refuses_to_bridge_different_tax_ids(conn, client):
    # Carries the twin's name and Harbor's phone + address, but the TWIN's tax id.
    confusing = doc("application", "loan_portal_b", "app-8", "2025-06-01",
                    "SMALL BUSINESS LOAN APPLICATION\nBusiness Name: Harbor Ridge Plumbing LLC\n"
                    "EIN: 98-7654321\nPhone: (937) 555-0134\n"
                    "Business Address: 4821 Maple Street, Dayton, OH 45402\n")
    body = client.post("/records", json=confusing.model_dump(mode="json")).json()
    assert body["merged_entity_ids"] == []
    assert body["entity_id"] == entity_of(conn, "app-2")          # joins the entity with its tax id
    assert entity_of(conn, "app-1") != entity_of(conn, "app-2")   # the two companies stay apart
    tax_ids_per_entity = conn.execute(
        "SELECT max(n) FROM (SELECT count(DISTINCT s.tax_id) AS n FROM entity_records er "
        "JOIN source_records s ON s.id = er.record_id GROUP BY er.entity_id) t").fetchone()[0]
    assert tax_ids_per_entity <= 1


def test_tampered_source_text_is_reported_as_unverified(conn, client):
    harbor = entity_of(conn, "app-1")
    conn.execute("UPDATE source_records SET raw_text = replace(raw_text, '03/15/2011', '03/15/1999') "
                 "WHERE external_id = 'reg-1'")
    conn.commit()
    founded = by_attribute(client.get(f"/entities/{harbor}/reconciliations").json())["incorporation_date"]
    assert founded["supporting"][0]["verified"] is False
    assert founded["supporting"][0]["checks"] == {"span": False, "value": True, "hash": False}


def test_unresolved_queue_and_404s(conn, client):
    assert client.get("/entities/999999").status_code == 404
    assert client.get("/records/999999").status_code == 404
    queue = client.get("/reconciliations", params={"status": "INSUFFICIENT_EVIDENCE"}).json()
    assert queue and all(r["status"] == "INSUFFICIENT_EVIDENCE" and r["resolved_value"] is None
                         for r in queue)


def test_database_refuses_a_claim_without_evidence(conn, client):
    import psycopg
    record_id = conn.execute("SELECT id FROM source_records LIMIT 1").fetchone()[0]
    with pytest.raises(psycopg.errors.NotNullViolation):
        conn.execute("INSERT INTO claims (record_id, attribute, value_norm, as_of) "
                     "VALUES (%s, 'address', 'x', '2025-01-01')", (record_id,))
    conn.rollback()
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE reconciliations SET resolved_value = 'made up' "
                     "WHERE status <> 'RESOLVED'")
    conn.rollback()
