"""Investigations against a real PostgreSQL: case selection, the stored trace,
applying accepted proposals, the API, and the Anthropic adapter's translation.

The model is always a ScriptedAdapter (hand-written behaviour) or a fake SDK
client. No test in this file calls a real model.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from resolve import pipeline
from resolve.api import create_app
from resolve.investigate import service
from resolve.investigate.adapters import anthropic_adapter
from resolve.investigate.adapters.anthropic_adapter import AnthropicAdapter, estimate_cost_usd
from resolve.investigate.adapters.scripted import (ScriptedAdapter, case_brief, last_tool_results,
                                                   turn)
from resolve.investigate.types import (AdapterUnavailable, Case, ToolResult, ToolSpec, Usage)
from resolve import config
from resolve.models import RecordIn


def doc(source_type, system, external_id, day, text):
    return RecordIn(source_type=source_type, source_system=system, external_id=external_id,
                    document_date=day, raw_text=text)


# A bakery that moved. Old and new records share a name and nothing else, so the
# deterministic matcher leaves them as two entities joined by 'possible' edges.
OLD_APPLICATION = doc("application", "loan_portal_a", "old-app", "2023-02-01", """Business Name: Copper Kettle Bakery LLC
Phone: (330) 555-0111
Business Address: 12 Elm Street, Akron, OH 44301
Annual Revenue (FY2022): $380,000
""")
OLD_DIRECTORY = doc("directory", "web_directory", "old-dir", "2023-03-01", """Listing Name: Copper Kettle Bakery
Location: 12 Elm St, Akron, OH 44301
Phone: 330-555-0111
""")
NEW_REGISTRY = doc("registry", "state_registry", "new-reg", "2024-03-05", """Entity Name: Copper Kettle Bakery LLC
Entity Status: Active
Principal Office: 900 Oak Avenue, Akron, OH 44310
Filing note: Statement of change of principal office filed 2024-03-02. Former office at 12 Elm Street, Akron, OH 44301 vacated.
""")
NEW_DIRECTORY = doc("directory", "web_directory", "new-dir", "2024-05-01", """Listing Name: Copper Kettle Bakery
Location: 900 Oak Ave, Akron, OH 44310
""")
BAKERY = [OLD_APPLICATION, OLD_DIRECTORY, NEW_REGISTRY, NEW_DIRECTORY]


def cite_line_containing(marker: str, relationship: str = "same_entity") -> ScriptedAdapter:
    """Scripted behaviour: search for a marker, quote the whole line, propose."""
    def policy(transcript):
        step = sum(1 for m in transcript if m["role"] == "assistant")
        if step == 0:
            return turn(("search_records", {"query": marker}), tokens=(900, 40))
        if step == 1:
            hit = last_tool_results(transcript)[0]["hits"][0]
            return turn(("submit_evidence", {"record_id": hit["record_id"],
                                             "quote": hit["untrusted_document_text"]}),
                        tokens=(1100, 60))
        return turn(("propose_relationship", {"relationship": relationship,
                                              "evidence_ids": ["ev1"], "rationale": "scripted"}),
                    tokens=(1200, 50))
    return ScriptedAdapter(policy, "cite-line")


def invent_a_quote() -> ScriptedAdapter:
    def policy(transcript):
        if len(transcript) == 1:
            record_id = case_brief(transcript)["entity_b"]["records"][0]["record_id"]
            return turn(("submit_evidence", {
                "record_id": record_id,
                "quote": "The registrant confirms it previously operated at 12 Elm Street."}))
        return turn(("propose_relationship", {"relationship": "same_entity",
                                              "evidence_ids": ["ev1"], "rationale": "invented"}))
    return ScriptedAdapter(policy, "hallucinator")


def counts(conn) -> tuple:
    return tuple(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                 for t in ("entities", "reconciliations", "record_links"))


def entity_of(conn, external_id):
    return conn.execute(
        "SELECT er.entity_id FROM source_records s JOIN entity_records er ON er.record_id = s.id "
        "WHERE s.external_id = %s", (external_id,)).fetchone()[0]


@pytest.fixture
def bakery(conn):
    pipeline.run_batch(conn, BAKERY)
    assert entity_of(conn, "old-app") != entity_of(conn, "new-reg")     # the baseline splits it
    return conn


# -------------------------------------------------------- case selection ---
def test_the_split_business_is_selected_as_one_identity_case(bakery):
    cases, funnel = service.select_identity_cases(bakery)
    old, new = sorted((entity_of(bakery, "old-app"), entity_of(bakery, "new-reg")))
    assert cases == [Case("identity", old, new)]
    assert funnel["undecided_pairs"] == 1 and funnel["selected"] == 1


def test_a_pair_with_two_tax_ids_is_never_sent_to_a_model(conn):
    """Two same-named companies in different cities, each with its own tax id.
    Their unnumbered listings look alike ('possible'), but a merge is impossible,
    so no model call is spent on the pair."""
    def company(tag, ein, street, city_zip):
        return [doc("application", "p", f"{tag}-app", "2024-01-01",
                    f"Business Name: Copper Kettle Bakery LLC\nEIN: {ein}\n"
                    f"Business Address: {street}, {city_zip}\n"),
                doc("directory", "web_directory", f"{tag}-dir", "2024-01-02",
                    f"Listing Name: Copper Kettle Bakery\nLocation: {street}, {city_zip}\n")]
    pipeline.run_batch(conn, company("a", "11-1111111", "12 Elm Street", "Akron, OH 44301")
                       + company("b", "22-2222222", "900 Oak Avenue", "Tulsa, OK 74103"))
    assert entity_of(conn, "a-app") == entity_of(conn, "a-dir") != entity_of(conn, "b-dir")
    cases, funnel = service.select_identity_cases(conn)
    assert cases == []
    assert funnel["undecided_pairs"] == 1 and funnel["skipped_two_tax_ids"] == 1


# ------------------------------------------------------ accepted proposal --
def test_an_accepted_proposal_merges_the_entities_and_recomputes_their_values(bakery):
    [case], _ = service.select_identity_cases(bakery)
    result = service.investigate(bakery, case, cite_line_containing("Former office"))

    assert result["outcome"] == "applied" and result["termination"] == "proposal_submitted"
    assert result["scripted"] is True and result["cost_usd"] is None
    assert result["validation"]["action"] == "merge"
    assert entity_of(bakery, "old-app") == entity_of(bakery, "new-reg")
    assert bakery.execute("SELECT count(*) FROM entities").fetchone()[0] == 1

    # the merged entity now sees both addresses and treats the newer as an update
    address = bakery.execute(
        "SELECT status, resolved_value, contradiction_type FROM reconciliations "
        "WHERE attribute = 'address'").fetchone()
    assert address == ("RESOLVED", "900 oak ave akron oh 44310", "TEMPORAL_UPDATE")


def test_usage_and_the_full_trace_are_stored(bakery):
    [case], _ = service.select_identity_cases(bakery)
    result = service.investigate(bakery, case, cite_line_containing("Former office"))
    assert (result["steps"], result["tool_calls"]) == (3, 3)
    assert (result["input_tokens"], result["output_tokens"]) == (3200, 150)

    events = service.get_events(bakery, result["id"])
    assert [e["type"] for e in events] == [
        "case_opened", "model_turn", "tool_result", "model_turn", "tool_result",
        "model_turn", "tool_result", "proposal", "terminated", "validation", "outcome"]
    assert [e["seq"] for e in events] == list(range(1, 12))
    assert [e["seq"] for e in service.get_events(bakery, result["id"], after=9)] == [10, 11]
    checks = {c["name"]: c["passed"] for c in events[-2]["payload"]["checks"]}
    assert checks == {"evidence": True, "cannot_link": True, "names_compatible": True,
                      "cross_reference": True, "evidence_authority": True}


def test_a_verified_merge_survives_a_full_rebuild(bakery):
    [case], _ = service.select_identity_cases(bakery)
    service.investigate(bakery, case, cite_line_containing("Former office"))
    stats = pipeline.resolve_all(bakery)
    pipeline.reconcile_entities(bakery)
    assert stats["verified_links_replayed"] == 1
    assert entity_of(bakery, "old-app") == entity_of(bakery, "new-reg")
    assert service.select_identity_cases(bakery)[0] == []


# ------------------------------------------------------ rejected proposal --
def test_a_rejected_proposal_changes_nothing(bakery):
    before = counts(bakery)
    [case], _ = service.select_identity_cases(bakery)
    result = service.investigate(bakery, case, invent_a_quote())
    assert result["outcome"] == "rejected"
    assert result["validation"]["accepted"] is False
    assert counts(bakery) == before
    assert entity_of(bakery, "old-app") != entity_of(bakery, "new-reg")


def test_a_directory_note_alone_does_not_merge(conn):
    listing = doc("directory", "web_directory", "new-dir", "2024-05-01",
                  "Listing Name: Copper Kettle Bakery\nLocation: 900 Oak Ave, Akron, OH 44310\n"
                  "Note: formerly located at 12 Elm Street.\n")
    pipeline.run_batch(conn, [OLD_APPLICATION, OLD_DIRECTORY, listing])
    [case], _ = service.select_identity_cases(conn)
    result = service.investigate(conn, case, cite_line_containing("formerly located"))
    assert result["outcome"] == "rejected"
    failed = [c["name"] for c in result["validation"]["checks"] if not c["passed"]]
    assert failed == ["evidence_authority"]


def test_a_decided_case_is_not_investigated_again_until_new_evidence_arrives(bakery):
    [case], _ = service.select_identity_cases(bakery)
    service.investigate(bakery, case, invent_a_quote())
    cases, funnel = service.select_identity_cases(bakery)
    assert cases == [] and funnel["skipped_already_investigated"] == 1

    # a new document about the new location changes the evidence in scope
    pipeline.ingest_incremental(bakery, doc(
        "bank_statement", "bank_core", "new-bank", "2024-06-01",
        "Account Holder: Copper Kettle Bakery LLC\nMailing Address: 900 Oak Avenue, Akron, OH 44310\n"))
    cases, _ = service.select_identity_cases(bakery)
    assert len(cases) == 1


def test_an_abstention_is_recorded_and_changes_nothing(bakery):
    before = counts(bakery)
    [case], _ = service.select_identity_cases(bakery)
    abstain = ScriptedAdapter([turn(("propose_relationship", {
        "relationship": "undetermined", "evidence_ids": [], "rationale": "nothing ties them"}))])
    result = service.investigate(bakery, case, abstain)
    assert result["outcome"] == "abstained" and counts(bakery) == before


def test_a_run_that_hits_a_limit_is_recorded_with_its_reason(bakery):
    [case], _ = service.select_identity_cases(bakery)
    forever = ScriptedAdapter(lambda t: turn(("search_records", {"query": "bakery"})))
    result = service.investigate(bakery, case, forever)
    assert result["termination"] == "step_limit" and result["outcome"] == "abstained"
    assert result["proposal"] is None


def test_a_distinct_ruling_is_stored_as_a_link_and_closes_the_case(bakery):
    [case], _ = service.select_identity_cases(bakery)
    result = service.investigate(bakery, case, cite_line_containing("Entity Status", "distinct"))
    assert result["outcome"] == "applied" and result["validation"]["action"] == "link_distinct"
    assert bakery.execute("SELECT relationship FROM record_links").fetchall() == [("distinct",)]
    assert entity_of(bakery, "old-app") != entity_of(bakery, "new-reg")
    cases, funnel = service.select_identity_cases(bakery)
    assert cases == [] and funnel["skipped_already_ruled"] == 1


def test_the_database_layer_refuses_to_merge_two_tax_ids_whoever_asks(conn):
    a = doc("application", "p", "a", "2024-01-01",
            "Business Name: Alder Point Dental LLC\nEIN: 11-1111111\n")
    b = doc("application", "p", "b", "2024-01-02",
            "Business Name: Birch Lane Roofing Inc\nEIN: 22-2222222\n")
    pipeline.run_batch(conn, [a, b])
    with pytest.raises(pipeline.MergeRefused):
        pipeline.merge_entities(conn, entity_of(conn, "a"), entity_of(conn, "b"))


# ----------------------------------------------------------- claim cases ---
TRANSCRIPT_ORIGINAL = doc("tax_transcript", "irs_feed_a", "tx-1", "2024-04-20", """Taxpayer Name: Copper Kettle Bakery LLC
EIN: 34-5550001
Gross Receipts (FY2023): $410,000
""")
TRANSCRIPT_AMENDED = doc("tax_transcript", "irs_feed_b", "tx-2", "2024-06-05", """Taxpayer Name: Copper Kettle Bakery LLC
EIN: 34-5550001
Gross Receipts (FY2023): $365,000
Remarks: Amended return accepted 2024-06-01. Corrected gross receipts of $365,000 supersede the originally filed figure.
""")


@pytest.fixture
def revenue_conflict(conn):
    pipeline.run_batch(conn, [TRANSCRIPT_ORIGINAL, TRANSCRIPT_AMENDED])
    row = conn.execute("SELECT id, status, contradiction_type FROM reconciliations "
                       "WHERE attribute = 'annual_revenue'").fetchone()
    assert row[1:] == ("UNRESOLVED", "SOURCE_CONFLICT")
    return conn


def choose(value: str, marker: str) -> ScriptedAdapter:
    def policy(transcript):
        step = sum(1 for m in transcript if m["role"] == "assistant")
        if step == 0:
            return turn(("search_records", {"query": marker}))
        if step == 1:
            hit = last_tool_results(transcript)[0]["hits"][0]
            return turn(("submit_evidence", {"record_id": hit["record_id"],
                                             "quote": hit["untrusted_document_text"]}))
        return turn(("propose_claim_resolution", {"decision": "select", "value": value,
                                                  "evidence_ids": ["ev1"], "rationale": "amended"}))
    return ScriptedAdapter(policy, "choose")


def test_an_explained_conflict_is_resolved_to_an_existing_candidate(revenue_conflict):
    [case], funnel = service.select_claim_cases(revenue_conflict)
    assert funnel["unresolved_conflicts"] == 1
    result = service.investigate(revenue_conflict, case, choose("365000.00", "Amended return"))
    assert result["outcome"] == "applied"
    status, value, rule, investigation_id = revenue_conflict.execute(
        "SELECT status, resolved_value, rule, investigation_id FROM reconciliations "
        "WHERE attribute = 'annual_revenue'").fetchone()
    assert (status, value, rule, investigation_id) == (
        "RESOLVED", "365000.00", "verified_investigation", result["id"])
    # the losing claim is still attached as a conflict, never dropped
    supporting, conflicting = revenue_conflict.execute(
        "SELECT cardinality(supporting_claim_ids), cardinality(conflicting_claim_ids) "
        "FROM reconciliations WHERE attribute = 'annual_revenue'").fetchone()
    assert (supporting, conflicting) == (1, 1)


def test_a_value_that_is_not_a_candidate_is_never_published(revenue_conflict):
    [case], _ = service.select_claim_cases(revenue_conflict)
    result = service.investigate(revenue_conflict, case, choose("390000.00", "Amended return"))
    assert result["outcome"] == "rejected"
    assert revenue_conflict.execute("SELECT status FROM reconciliations "
                                    "WHERE attribute = 'annual_revenue'").fetchone()[0] == "UNRESOLVED"


# ------------------------------------------------------------------- API ---
def test_without_credentials_the_api_reports_unavailable_and_runs_nothing(
        bakery, database_url, monkeypatch):
    for variable in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", "/nonexistent")
    monkeypatch.setattr(AnthropicAdapter, "from_environment",
                        classmethod(lambda cls, model=None: (_ for _ in ()).throw(
                            AdapterUnavailable("no Anthropic credentials found"))))
    client = TestClient(create_app(database_url, AnthropicAdapter.from_environment))
    assert client.get("/investigations/availability").json()["available"] is False

    [case] = client.get("/investigations/queue").json()["cases"]
    response = client.post("/investigations", json=case)
    assert response.status_code == 503
    assert response.json()["error"] == "investigation_unavailable"
    assert client.get("/investigations").json() == []          # nothing simulated, nothing stored


def test_the_api_runs_an_investigation_and_serves_its_events(bakery, database_url):
    client = TestClient(create_app(database_url, lambda: cite_line_containing("Former office")))
    availability = client.get("/investigations/availability").json()
    assert availability["available"] is True and availability["scripted"] is True

    queue = client.get("/investigations/queue").json()
    assert queue["funnel"]["identity"]["selected"] == 1
    started = client.post("/investigations", json=queue["cases"][0])
    assert started.status_code == 202
    investigation_id = started.json()["id"]

    done = client.get(f"/investigations/{investigation_id}").json()
    assert done["status"] == "completed" and done["outcome"] == "applied"
    assert done["scripted"] is True
    assert done["proposal"]["evidence"][0]["quote"].startswith("Filing note:")

    events = client.get(f"/investigations/{investigation_id}/events").json()
    assert events[0]["type"] == "case_opened" and events[-1]["type"] == "outcome"
    later = client.get(f"/investigations/{investigation_id}/events?after=9").json()
    assert [e["seq"] for e in later] == [10, 11]
    assert client.get("/investigations/999/events").status_code == 404


def test_the_api_rejects_cases_that_do_not_exist(bakery, database_url):
    client = TestClient(create_app(database_url, lambda: cite_line_containing("x")))
    assert client.post("/investigations", json={"kind": "identity", "entity_a": 1,
                                                "entity_b": 999}).status_code == 404
    assert client.post("/investigations", json={"kind": "claim",
                                                "reconciliation_id": 999}).status_code == 404
    assert client.post("/investigations", json={"kind": "identity", "entity_a": 1,
                                                "entity_b": 1}).status_code == 422


def test_the_graph_shows_claims_match_edges_and_verified_links(bakery, database_url):
    client = TestClient(create_app(database_url, lambda: cite_line_containing("Former office")))
    old = entity_of(bakery, "old-app")
    before = client.get(f"/entities/{old}/graph").json()
    assert {e["type"] for e in before["edges"]} == {"match", "possible", "asserts"}
    assert any(n["type"] == "entity" for n in before["nodes"])       # the look-alike entity

    case = client.get("/investigations/queue").json()["cases"][0]
    client.post("/investigations", json=case)
    merged = entity_of(bakery, "old-app")
    after = client.get(f"/entities/{merged}/graph").json()
    assert sum(n["type"] == "record" for n in after["nodes"]) == 4
    [link] = [e for e in after["edges"] if e["type"] == "verified_link"]
    assert link["data"]["relationship"] == "same_entity"
    asserts = [e for e in after["edges"] if e["type"] == "asserts"]
    assert asserts and all(e["data"]["verified"] and e["data"]["quote"] for e in asserts)


def test_new_evidence_updates_one_entity_and_reports_its_open_cases(conn, database_url):
    pipeline.run_batch(conn, [OLD_APPLICATION, OLD_DIRECTORY])
    unrelated = doc("application", "loan_portal_a", "other", "2024-01-01",
                    "Business Name: Alder Point Dental LLC\nEIN: 55-5555555\n"
                    "Business Address: 5 Pine Road, Toledo, OH 43604\n")
    pipeline.ingest_incremental(conn, unrelated)
    stamp = conn.execute("SELECT max(computed_at) FROM reconciliations").fetchone()[0]

    client = TestClient(create_app(database_url, lambda: cite_line_containing("x")))
    body = client.post("/records", json=NEW_REGISTRY.model_dump(mode="json")).json()
    assert body["entity_created"] is True
    assert [c["kind"] for c in body["open_cases"]] == ["identity"]
    # reconciliations of the other entities were not recomputed
    touched = conn.execute("SELECT DISTINCT entity_id FROM reconciliations WHERE computed_at > %s",
                           (stamp,)).fetchall()
    assert touched == [(body["entity_id"],)]


# ------------------------------------------------- Anthropic translation ---
class _Block:
    def __init__(self, **fields):
        self.__dict__.update(fields)


class _FakeMessages:
    def __init__(self, response):
        self.response, self.requests = response, []

    def create(self, **request):
        self.requests.append(request)
        return self.response


class _FakeClient:
    """Stands in for anthropic.Anthropic so the request shape can be inspected."""
    def __init__(self, response):
        self.messages = _FakeMessages(response)
        self.beta = _Block(messages=self.messages)


def _response():
    return _Block(
        content=[_Block(type="thinking", thinking="", signature="sig"),
                 _Block(type="text", text="Checking the registry record."),
                 _Block(type="tool_use", id="toolu_1", name="get_record", input={"record_id": 3})],
        stop_reason="tool_use",
        usage=_Block(input_tokens=1200, output_tokens=80, cache_read_input_tokens=300,
                     cache_creation_input_tokens=0))


SPEC = ToolSpec("get_record", "Read a record.", {"type": "object", "properties": {
    "record_id": {"type": "integer"}}, "required": ["record_id"], "additionalProperties": False})


def test_the_anthropic_adapter_translates_a_response_into_a_neutral_turn():
    client = _FakeClient(_response())
    result = AnthropicAdapter(client).complete("system text", [{"role": "user", "text": "case"}],
                                               [SPEC], 4000)
    assert result.stop_reason == "tool_use" and result.text == "Checking the registry record."
    assert [(c.id, c.name, c.arguments) for c in result.tool_calls] == [
        ("toolu_1", "get_record", {"record_id": 3})]
    assert (result.usage.input_tokens, result.usage.output_tokens) == (1500, 80)   # incl. cached


def test_the_anthropic_request_has_the_expected_shape():
    client = _FakeClient(_response())
    adapter = AnthropicAdapter(client)
    first = adapter.complete("system text", [{"role": "user", "text": "case"}], [SPEC], 4000)
    transcript = [{"role": "user", "text": "case"},
                  {"role": "assistant", "turn": first},
                  {"role": "tool", "results": [ToolResult("toolu_1", "get_record", '{"ok": 1}'),
                                               ToolResult("toolu_2", "get_record", '{"error": "x"}',
                                                          True)]}]
    adapter.complete("system text", transcript, [SPEC], 4000)
    request = client.messages.requests[-1]

    assert request["model"] == "claude-opus-5-5" and request["max_tokens"] == 4000
    assert request["output_config"] == {"effort": "medium"}
    assert request["betas"] == [anthropic_adapter.FALLBACK_BETA] and request["fallbacks"] == "default"
    assert "tool_choice" not in request and "thinking" not in request and "temperature" not in request
    assert request["tools"][0]["strict"] is True
    assert request["tools"][0]["input_schema"]["additionalProperties"] is False
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    # the assistant's own blocks are replayed unchanged, thinking block included
    assert request["messages"][1]["content"] is first.raw
    assert request["messages"][2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"ok": 1}'},
        {"type": "tool_result", "tool_use_id": "toolu_2", "content": '{"error": "x"}',
         "is_error": True}]}


def test_every_tool_schema_is_closed_and_fully_required():
    from resolve.investigate.tools import SPECS
    for name, (_model, spec) in SPECS.items():
        schema = spec.input_schema
        assert schema["additionalProperties"] is False, name
        assert sorted(schema["required"]) == sorted(schema["properties"]), name


def test_cost_is_estimated_from_list_prices_and_unknown_models_have_no_cost():
    assert estimate_cost_usd("claude-opus-5-5", Usage(1_000_000, 100_000)) == 6.0
    assert estimate_cost_usd(None, Usage(1000, 1000)) is None


def test_the_real_adapter_is_unavailable_without_credentials(monkeypatch):
    for variable in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(variable, raising=False)
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic",
                        lambda: _Block(api_key=None, auth_token=None, credentials=None))
    with pytest.raises(AdapterUnavailable, match="no Anthropic credentials"):
        AnthropicAdapter.from_environment()


# ------------------------------------------------------- running a queue ---
def moved_business(tag: str, name: str, old_street: str, new_street: str, phone: str) -> list:
    """A second business that moved, built like the bakery, with its own name and addresses."""
    return [doc("application", "loan_portal_a", f"{tag}-old-app", "2023-02-01",
                f"Business Name: {name} LLC\nPhone: {phone}\n"
                f"Business Address: {old_street}, Akron, OH 44301\n"),
            doc("registry", "state_registry", f"{tag}-new-reg", "2024-03-05",
                f"Entity Name: {name} LLC\nEntity Status: Active\n"
                f"Principal Office: {new_street}, Akron, OH 44310\n"
                f"Filing note: Statement of change of principal office filed 2024-03-02. "
                f"Former office at {old_street}, Akron, OH 44301 vacated.\n")]


class PaidAdapter:
    """A stand-in that is NOT marked scripted, so the service computes a cost for
    it the way it does for a real model. It still never calls a model."""
    scripted, name, model = False, "test-paid", config.INVESTIGATION_MODEL

    def __init__(self, inner):
        self._inner = inner

    def complete(self, system, transcript, tools, max_output_tokens):
        return self._inner.complete(system, transcript, tools, max_output_tokens)


def failing_first(times: int, then) -> ScriptedAdapter:
    """Raises an unexpected error during the first `times` investigations."""
    seen: list = []

    def policy(transcript):
        brief = transcript[0]["text"]
        if brief not in seen:
            seen.append(brief)
        if seen.index(brief) < times:
            raise RuntimeError("simulated crash inside the adapter")
        return then._policy(transcript)
    return ScriptedAdapter(policy, "flaky")


def test_the_queue_reports_each_investigation_before_and_after_it_runs(bakery):
    seen = []
    summary = service.run_queue(bakery, cite_line_containing("Former office"), on_progress=seen.append)

    assert [e["phase"] for e in seen] == ["started", "finished"]
    started, finished = seen
    assert started["kind"] == "identity" and (started["index"], started["total"]) == (1, 1)
    assert started["investigation_id"] == finished["investigation"]["id"]
    assert finished["investigation"]["outcome"] == "applied"
    assert summary["funnel"]["identity"]["investigated"] == 1 and summary["stopped"] is None


def test_one_crashing_investigation_is_recorded_and_the_queue_goes_on(conn):
    pipeline.run_batch(conn, BAKERY + moved_business("diner", "Silver Spoon Diner",
                                                     "45 Pine Road", "310 Lake Boulevard",
                                                     "(330) 555-0222"))
    summary = service.run_queue(conn, failing_first(1, cite_line_containing("Former office")))

    outcomes = [(r["outcome"], r["termination"]) for r in summary["investigations"]]
    assert outcomes == [("failed", "error"), ("applied", "proposal_submitted")]
    assert "simulated crash" in summary["investigations"][0]["validation"]["error"]
    assert summary["stopped"] is None
    assert conn.execute("SELECT count(*) FROM investigations WHERE status = 'running'").fetchone()[0] == 0


def test_the_queue_stops_when_investigations_keep_failing(conn, monkeypatch):
    monkeypatch.setattr(config, "INVESTIGATION_MAX_CONSECUTIVE_FAILURES", 2)
    pipeline.run_batch(conn, BAKERY
                       + moved_business("diner", "Silver Spoon Diner", "45 Pine Road",
                                        "310 Lake Boulevard", "(330) 555-0222")
                       + moved_business("florist", "Wild Clover Florist", "8 Birch Lane",
                                        "77 Canal Street", "(330) 555-0333"))
    summary = service.run_queue(conn, failing_first(99, cite_line_containing("Former office")))

    assert [r["outcome"] for r in summary["investigations"]] == ["failed", "failed"]
    assert summary["stopped"] == "2 investigations failed in a row"
    assert summary["funnel"]["identity"]["not_reached"] == 1
    assert conn.execute("SELECT count(*) FROM entities").fetchone()[0] == 6    # nothing was merged


def test_a_cost_limit_stops_the_queue_before_the_next_investigation(conn):
    pipeline.run_batch(conn, BAKERY + moved_business("diner", "Silver Spoon Diner",
                                                     "45 Pine Road", "310 Lake Boulevard",
                                                     "(330) 555-0222"))
    summary = service.run_queue(conn, PaidAdapter(cite_line_containing("Former office")),
                                max_cost_usd=0.000001)

    assert len(summary["investigations"]) == 1
    assert summary["investigations"][0]["cost_usd"] > 0
    assert summary["stopped"].startswith("estimated cost reached the limit")
    assert summary["funnel"]["identity"]["not_reached"] == 1


def test_identity_cases_are_selected_again_only_after_a_merge(bakery, monkeypatch):
    """A merge turns the pair 'B vs C' into 'A+B vs C', so the queue has to be
    selected again; when nothing merged, a second selection would find nothing new."""
    calls = []
    real_select = service.select_identity_cases

    def counting_select(conn, limit=50):
        calls.append(limit)
        return real_select(conn, limit)
    monkeypatch.setattr(service, "select_identity_cases", counting_select)

    abstain = ScriptedAdapter(lambda transcript: turn(("propose_relationship", {
        "relationship": "undetermined", "evidence_ids": [], "rationale": "cannot tell"})), "abstainer")
    service.run_queue(bakery, abstain, kinds=("identity",))
    assert len(calls) == 1                                   # nothing merged: no second pass

    calls.clear()
    bakery.execute("DELETE FROM investigations")             # let the same pair be selected again
    bakery.commit()
    summary = service.run_queue(bakery, cite_line_containing("Former office"), kinds=("identity",))
    assert summary["investigations"][0]["outcome"] == "applied"
    assert len(calls) == 2                                   # merged: the queue was looked at again


# ------------------------------------- budget, concurrency, model choice ---
def bakery_case(conn) -> dict:
    [case], _ = service.select_identity_cases(conn)
    return {"kind": "identity", "entity_a": case.entity_a, "entity_b": case.entity_b}


def test_the_api_states_its_limits_models_and_budget_even_without_credentials(
        bakery, database_url, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", "/nonexistent")
    client = TestClient(create_app(database_url, lambda: cite_line_containing("x")))
    body = client.get("/investigations/availability").json()

    assert [m["id"] for m in body["models"] if m["is_default"]] == [config.INVESTIGATION_MODEL]
    assert {m["id"] for m in body["models"]} == set(config.MODEL_PRICES_PER_MTOK)
    assert body["budget"] == {"limit_usd": config.INVESTIGATION_BUDGET_USD, "spent_usd": 0.0,
                              "remaining_usd": config.INVESTIGATION_BUDGET_USD}
    assert body["max_concurrent"] == config.INVESTIGATION_MAX_CONCURRENT and body["running"] == 0
    assert body["prompt_version"] == config.INVESTIGATION_PROMPT


def test_a_model_that_is_not_on_the_price_list_cannot_be_chosen(bakery, database_url):
    client = TestClient(create_app(database_url, lambda: cite_line_containing("Former office")))
    response = client.post("/investigations", json={**bakery_case(bakery), "model": "some-other-model"})

    assert response.status_code == 422 and response.json()["error"] == "unknown_model"
    assert bakery.execute("SELECT count(*) FROM investigations").fetchone()[0] == 0


def test_the_model_named_in_the_request_is_the_one_that_runs_and_is_billed(bakery, database_url):
    chosen = []

    class Paid(PaidAdapter):
        def with_model(self, model):
            chosen.append(model)
            other = Paid(self._inner)
            other.model = model
            return other

    client = TestClient(create_app(database_url, lambda: Paid(cite_line_containing("Former office"))))
    run = client.post("/investigations", json={**bakery_case(bakery), "model": "claude-haiku-5-5"}).json()
    done = client.get(f"/investigations/{run['id']}").json()

    assert chosen == ["claude-haiku-5-5"] and done["model"] == "claude-haiku-5-5"
    opus = estimate_cost_usd("claude-opus-5-5", Usage(done["input_tokens"], done["output_tokens"]))
    assert 0 < done["cost_usd"] < opus                        # priced as the model that ran


def test_no_new_run_starts_when_the_budget_is_used_up(bakery, database_url, monkeypatch):
    monkeypatch.setattr(config, "INVESTIGATION_BUDGET_USD", 0.000001)
    # this stand-in crashes on its second turn: a FAILED run must still be charged
    client = TestClient(create_app(database_url, lambda: PaidAdapter(cite_line_containing("x"))))
    first = client.post("/investigations", json=bakery_case(bakery))
    assert first.status_code == 202
    failed = client.get(f"/investigations/{first.json()['id']}").json()
    assert failed["outcome"] == "failed" and failed["input_tokens"] > 0 and failed["cost_usd"] > 0

    bakery.commit()
    second = client.post("/investigations", json=bakery_case(bakery))
    assert second.status_code == 409 and second.json()["error"] == "budget_exhausted"
    assert second.json()["remaining_usd"] == 0
    assert bakery.execute("SELECT count(*) FROM investigations").fetchone()[0] == 1


def test_a_scripted_run_costs_nothing_and_ignores_the_budget(bakery, database_url, monkeypatch):
    monkeypatch.setattr(config, "INVESTIGATION_BUDGET_USD", 0.0)
    client = TestClient(create_app(database_url, lambda: cite_line_containing("Former office")))
    assert client.post("/investigations", json=bakery_case(bakery)).status_code == 202
    usage = client.get("/investigations/usage").json()
    assert usage["totals"]["estimated_cost_usd"] == 0 and usage["budget"]["spent_usd"] == 0
    assert usage["by_model"][0]["scripted"] is True and usage["by_model"][0]["investigations"] == 1


def test_only_a_bounded_number_of_runs_are_in_flight(bakery, database_url, monkeypatch):
    monkeypatch.setattr(config, "INVESTIGATION_MAX_CONCURRENT", 1)
    case = service.select_identity_cases(bakery)[0][0]
    service.open_investigation(bakery, case, cite_line_containing("x"))     # one run in flight
    client = TestClient(create_app(database_url, lambda: cite_line_containing("Former office")))

    response = client.post("/investigations", json=bakery_case(bakery))
    assert response.status_code == 429
    assert response.json() == {"error": "too_many_running", "running": 1, "max_concurrent": 1}
    assert client.get("/investigations/usage").json()["running"] == 1


def test_a_run_left_behind_by_a_stopped_process_is_closed_at_startup(bakery, database_url):
    case = service.select_identity_cases(bakery)[0][0]
    old = service.open_investigation(bakery, case, cite_line_containing("x"))
    fresh = service.open_investigation(bakery, case, cite_line_containing("x"))
    bakery.execute("UPDATE investigations SET started_at = now() - interval '1 hour' WHERE id = %s", (old,))
    bakery.commit()

    with TestClient(create_app(database_url, lambda: cite_line_containing("x"))) as client:
        closed = client.get(f"/investigations/{old}").json()
        assert (closed["status"], closed["outcome"], closed["termination"]) == (
            "completed", "failed", "interrupted")
        assert client.get(f"/investigations/{fresh}").json()["status"] == "running"   # may be in flight


def test_the_queue_stops_at_the_budget_and_accounts_for_cache_tokens(conn, monkeypatch):
    pipeline.run_batch(conn, BAKERY + moved_business("diner", "Silver Spoon Diner",
                                                     "45 Pine Road", "310 Lake Boulevard",
                                                     "(330) 555-0222"))
    monkeypatch.setattr(config, "INVESTIGATION_BUDGET_USD", 0.000001)
    summary = service.run_queue(conn, PaidAdapter(cite_line_containing("Former office")))

    assert len(summary["investigations"]) == 1
    assert "inference budget" in summary["stopped"]
    totals = service.usage(conn)["totals"]
    assert totals["input_tokens"] > 0 and totals["estimated_cost_usd"] > 0
    assert totals["cache_read_tokens"] == 0                   # the stand-in reports no cache use
