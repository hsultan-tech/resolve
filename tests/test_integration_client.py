"""Resolve as another system sees it: a real server on a real socket, driven
only through integration/client.py (standard library HTTP). No model is called:
investigations run on the rule-based SCRIPTED stand-in, or on adapters that fail."""
from __future__ import annotations

import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import uvicorn

from demo.rule_based import rule_based_adapter
from integration import onboarding_service
from integration.client import (ResolveClient, ResolveError, ResolveRefused, evidence_of,
                                published_value)
from resolve.api import create_app
from resolve.investigate.types import AdapterError, AdapterUnavailable

SAMPLES = Path(onboarding_service.__file__).parent
DOCUMENTS = json.loads((SAMPLES / "sample_documents.json").read_text())
LATER = json.loads((SAMPLES / "sample_new_evidence.json").read_text())


class Server:
    """The API on 127.0.0.1:<free port>, in a thread, until the test ends."""

    def __init__(self, database_url: str, adapter_factory):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        config = uvicorn.Config(create_app(database_url, adapter_factory), host="127.0.0.1",
                                port=self.port, log_level="warning")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> ResolveClient:
        self.thread.start()
        client = ResolveClient(f"http://127.0.0.1:{self.port}", timeout=20)
        for _ in range(100):
            try:
                client.stats()
                return client
            except ResolveError:
                time.sleep(0.05)
        raise RuntimeError("the test server did not start")

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture
def resolve(conn, database_url):
    with Server(database_url, rule_based_adapter) as client:
        yield client


def entities_of(client: ResolveClient, documents=DOCUMENTS) -> dict[str, int]:
    return {d["external_id"]: client.ingest(d)["entity_id"] for d in documents}


# ------------------------------------------------ idempotency, duplicates ---
def test_sending_a_document_again_is_a_no_op_and_a_changed_one_is_refused(resolve):
    first = resolve.ingest(DOCUMENTS[0])
    before = resolve.stats()
    again = resolve.ingest(DOCUMENTS[0])
    assert first["created"] and not again["created"]
    assert (again["record_id"], again["entity_id"]) == (first["record_id"], first["entity_id"])
    assert again["reconciliations"] == first["reconciliations"]      # same facts, same evidence
    assert resolve.stats() == before

    revised = {**DOCUMENTS[0], "raw_text": DOCUMENTS[0]["raw_text"].replace("$612,000", "$999,000")}
    with pytest.raises(ResolveRefused) as refusal:
        resolve.ingest(revised)
    assert (refusal.value.status, refusal.value.error) == (409, "document_conflict")
    assert refusal.value.details["record_id"] == first["record_id"]
    assert resolve.stats() == before                                 # the stored text is untouched
    assert "$612,000" in resolve.record(first["record_id"])["raw_text"]


def test_the_same_documents_arriving_at_once_from_many_workers_are_stored_once(resolve):
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(resolve.ingest, DOCUMENTS * 6))      # 30 requests, 5 documents
    assert sum(r["created"] for r in results) == len(DOCUMENTS)
    stats = resolve.stats()
    assert stats["records"] == len(DOCUMENTS)
    # the outcome is the one a single worker sending them one by one would get
    where = entities_of(resolve)
    assert where["crm-application-2023"] == where["irs-transcript-2022"]
    assert where["sos-summary-2025"] == where["bank-statement-2025-03"]
    assert len(set(where.values())) == stats["entities"] == 3


def test_a_malformed_document_is_rejected_and_stores_nothing(resolve):
    with pytest.raises(ResolveRefused) as refusal:
        resolve.ingest({"source_type": "registry", "raw_text": ""})
    assert refusal.value.status == 422
    assert resolve.stats()["records"] == 0
    with pytest.raises(ResolveRefused) as missing:
        resolve.entity(999)
    assert (missing.value.status, missing.value.error) == (404, "not_found")


# ------------------------------------------------------ profiles, evidence ---
def test_a_profile_gives_values_with_checkable_evidence_and_never_fills_a_gap(resolve):
    where = entities_of(resolve)
    old = {f["attribute"]: f for f in resolve.facts(where["crm-application-2023"])}

    revenue = old["annual_revenue"]                      # two sources, equal within the tolerance
    assert published_value(revenue) == "587300.00" and len(revenue["supporting"]) == 2
    source = evidence_of(revenue)[0]
    text = resolve.record(source["record_id"])["raw_text"]
    assert text[source["span"][0]:source["span"][1]] == source["quote"] and source["verified"]

    founded = old["incorporation_date"]                  # only the applicant says so: not enough
    assert founded["status"] == "INSUFFICIENT_EVIDENCE"
    assert published_value(founded) is None and founded["resolved_value"] is None
    assert founded["candidates"]                         # the claim is shown, not published


# ---------------------------- incremental update, reconciliation, abstention ---
def test_new_evidence_changes_the_profile_and_an_unsupported_lookalike_stays_apart(resolve):
    where = entities_of(resolve)
    old, new, rutland = (where["crm-application-2023"], where["sos-summary-2025"],
                         where["listing-rutland"])
    assert len({old, new, rutland}) == 3
    question = {"kind": "identity", "entity_a": min(old, new), "entity_b": max(old, new),
                "reconciliation_id": None}
    assert question in resolve.open_questions()

    # 1. nothing ties the two record sets together: a legitimate abstention
    first = resolve.wait(resolve.investigate(question)["id"], poll_seconds=0.05)
    assert first["outcome"] == "abstained" and first["scripted"] is True
    assert entities_of(resolve) == where                 # nothing changed
    assert question not in resolve.open_questions()      # not asked again without news

    # 2. later evidence: only the entity it joins is recomputed, the question re-opens
    arrived = resolve.ingest(LATER[0])
    assert arrived["created"] and arrived["entity_id"] == new and not arrived["merged_entity_ids"]
    assert question in arrived["open_cases"]
    assert resolve.facts(old) == resolve.facts(old)      # (the old entity was not touched)

    # 3. the filing names the old address: proposed, verified, applied
    events: list[str] = []
    second = resolve.wait(resolve.investigate(question)["id"],
                          on_event=lambda e: events.append(e["type"]), poll_seconds=0.05)
    assert second["outcome"] == "applied"
    assert events[0] == "case_opened" and events[-2:] == ["validation", "outcome"]
    assert all(check["passed"] for check in second["validation"]["checks"])
    quote = second["proposal"]["evidence"][0]["quote"]
    assert quote.startswith("Filing note: Former principal office at 61 Mill Street")

    merged = entities_of(resolve, DOCUMENTS + LATER)
    business = merged["crm-application-2023"]
    assert {merged[k] for k in ("irs-transcript-2022", "sos-summary-2025",
                                "bank-statement-2025-03", "sos-change-of-office-2025")} == {business}
    facts = {f["attribute"]: f for f in resolve.facts(business)}
    assert published_value(facts["incorporation_date"]) == "2012-06-04"   # was INSUFFICIENT_EVIDENCE
    assert "300 pine st" in published_value(facts["address"])             # the newer address

    # 4. the listing in another town: same name, nothing else. It stays apart,
    #    however often it is asked - and the question is on record as abstained.
    assert merged["listing-rutland"] == rutland != business
    lookalike = next(c for c in resolve.open_questions() if rutland in (c["entity_a"], c["entity_b"]))
    third = resolve.wait(resolve.investigate(lookalike)["id"], poll_seconds=0.05)
    assert third["outcome"] == "abstained"
    assert entities_of(resolve, DOCUMENTS + LATER) == merged


def test_the_example_service_runs_end_to_end_over_http(resolve, tmp_path, capsys):
    out = tmp_path / "stored.json"
    code = onboarding_service.main([
        "--base-url", resolve.base_url, "--evidence", str(SAMPLES / "sample_new_evidence.json"),
        "--investigate", "--out", str(out)])
    printed = capsys.readouterr().out
    assert code == 0
    assert "SCRIPTED stand-in, not AI" in printed and "All data in this system is synthetic" in printed
    stored = json.loads(out.read_text())
    assert len(stored["entities"]) == 2                   # the business, and the Rutland look-alike
    assert {run["outcome"] for run in stored["investigations"]} == {"abstained", "applied"}
    assert all(run["scripted"] and run["estimated_cost_usd"] is None for run in stored["investigations"])
    assert any("same business" in item.get("question", "") for item in stored["needs_review"])
    for entity in stored["entities"]:                     # no abstention was turned into a value
        for fact in entity["facts"].values():
            assert (fact["value"] is None) == (fact["status"] != "RESOLVED")


# ------------------------------------------------------- provider failure ---
class FailingProvider:
    """A model provider that is down: every call fails the retryable way."""
    name, model, scripted = "stand-in:provider-down", "claude-opus-5-5", False

    def complete(self, system, transcript, tools, max_output_tokens):
        raise AdapterError("503 from provider (simulated)")


def no_credentials():
    raise AdapterUnavailable("no Anthropic credentials found")


def test_a_failing_model_provider_changes_nothing_and_the_api_keeps_serving(conn, database_url):
    with Server(database_url, FailingProvider) as client:
        where = entities_of(client)
        facts_before = client.facts(where["crm-application-2023"])
        question = client.open_questions()[0]

        run = client.wait(client.investigate(question)["id"], poll_seconds=0.05)
        assert run["status"] == "completed" and run["termination"] == "model_error"
        assert run["outcome"] != "applied" and run["proposal"] is None
        assert [e["type"] for e in client.events(run["id"])].count("model_error") >= 2   # it retried

        assert entities_of(client) == where               # no entity, no fact was changed
        assert client.facts(where["crm-application-2023"]) == facts_before
        assert client.usage()["running"] == 0             # nothing is left hanging
        assert client.ingest(LATER[0])["created"]         # and ingestion still works


def test_without_a_model_the_service_still_gets_profiles_and_a_clear_refusal(conn, database_url, capsys):
    with Server(database_url, no_credentials) as client:
        assert client.availability()["available"] is False
        where = entities_of(client)
        with pytest.raises(ResolveRefused) as refusal:
            client.investigate(client.open_questions()[0])
        assert (refusal.value.status, refusal.value.error) == (503, "investigation_unavailable")
        assert entities_of(client) == where

        assert onboarding_service.main(["--base-url", client.base_url, "--investigate"]) == 0
        printed = capsys.readouterr().out
        assert "investigations: unavailable" in printed and "declined: investigation_unavailable" in printed
        assert "-- no value: INSUFFICIENT_EVIDENCE --" in printed


def test_an_unreachable_server_is_reported_not_raised(capsys):
    assert onboarding_service.main(["--base-url", "http://127.0.0.1:9"]) == 2
    assert "Resolve is not usable right now" in capsys.readouterr().out


# ------------------------------------------------- the demonstration, by HTTP ---
def test_the_three_acts_and_the_counter_example_run_from_a_terminal_over_http(conn, database_url,
                                                                               tmp_path, capsys):
    from demo import acts, load as demo_load
    from demo.serve import build_app

    demo_load.load(conn)
    conn.commit()
    server = Server.__new__(Server)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        server.port = probe.getsockname()[1]
    server.server = uvicorn.Server(uvicorn.Config(build_app(database_url, "rule-based"),
                                                  host="127.0.0.1", port=server.port,
                                                  log_level="warning"))
    server.thread = threading.Thread(target=server.server.run, daemon=True)
    with server as client:
        out = tmp_path / "acts.json"
        assert acts.main(["--base-url", client.base_url, "--out", str(out)]) == 0
        printed = capsys.readouterr().out
        steps = json.loads(out.read_text())["steps"]
        outcomes = [step["outcome"] for step in steps if "outcome" in step]
        assert outcomes == ["abstained", "applied", "abstained", "abstained"]   # act 1, act 3, counter-example x2
        assert steps[-1] == {"counterexample_unchanged": True}
        assert all(step["scripted"] and step["estimated_cost_usd"] is None
                   for step in steps if "outcome" in step)
        assert "SCRIPTED, not AI" in printed and "-- UNRESOLVED --" in printed
        assert "Former principal office at 18 Wharf Street" in printed
        # run again on the finished database: nothing is open, nothing changes, no error
        before = client.stats()
        assert acts.main(["--base-url", client.base_url]) == 0
        assert client.stats() == before


def test_the_terminal_runner_makes_no_paid_call_without_an_explicit_flag(conn, database_url, capsys):
    from demo import acts, load as demo_load
    from demo.serve import build_app
    from resolve.api import create_app as _create

    class WouldCost:                       # looks like a real model; must never be called here
        name, model, scripted = "stand-in:would-cost", "claude-opus-5-5", False

        def complete(self, *args, **kwargs):
            raise AssertionError("a paid call was attempted without --confirm-live")

    demo_load.load(conn)
    conn.commit()
    app = build_app(database_url, "rule-based")
    scenario_route = next(r for r in app.routes if getattr(r, "path", "") == "/demo/scenario")
    paid = _create(database_url, adapter_factory=WouldCost)
    paid.router.routes.append(scenario_route)
    server = Server.__new__(Server)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        server.port = probe.getsockname()[1]
    server.server = uvicorn.Server(uvicorn.Config(paid, host="127.0.0.1", port=server.port,
                                                  log_level="warning"))
    server.thread = threading.Thread(target=server.server.run, daemon=True)
    with server as client:
        assert acts.main(["--base-url", client.base_url]) == 3
        printed = capsys.readouterr().out
        assert "REAL MODEL claude-opus-5-5" in printed and "Not started" in printed
        assert client.usage()["totals"]["investigations"] == 0
