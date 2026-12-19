"""An example of another system consuming Resolve: a client's onboarding service.

It holds documents about one applicant business and wants a canonical profile
it can store - with evidence for every value, and an honest list of what is
still undecided. It talks to Resolve over HTTP only (integration/client.py).

    python -m integration.onboarding_service --base-url http://127.0.0.1:8000
    python -m integration.onboarding_service --evidence integration/sample_new_evidence.json
    python -m integration.onboarding_service --investigate      # may call a model: costs money on a live server

The bundled documents are SYNTHETIC (an invented Vermont awning maker). Use
--documents to send your own JSON list of
{source_type, source_system, external_id, document_date, raw_text}.

What it shows:
  * retry-safe ingestion (every document is sent twice; the second is a no-op)
  * reading a profile without ever turning an abstention into a value
  * asking for an investigation and surviving every way that can be refused
  * new evidence arriving later, and the profile changing because of it
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .client import (ABSTENTIONS, RETRY_LATER, ResolveClient, ResolveError, ResolveRefused,
                     evidence_of, published_value)

HERE = Path(__file__).parent


def say(text: str = "") -> None:
    print(text, flush=True)


def sync_documents(client: ResolveClient, documents: list[dict]) -> dict:
    """Send every document, then send every document AGAIN - as a service does
    after a timeout or a restart. Returns the entities our documents ended up in
    and the questions Resolve reports as open about them."""
    stored, entity_of, open_cases, conflicts = 0, {}, [], []
    for attempt in (1, 2):
        for document in documents:
            key = f"{document['source_system']}/{document['external_id']}"
            try:
                result = client.ingest(document)
            except ResolveRefused as refusal:
                if refusal.error != "document_conflict":
                    raise
                conflicts.append(key)        # our copy differs from the stored one: do not retry
                continue
            stored += result["created"]
            entity_of[key] = result["entity_id"]
            if attempt == 2:
                assert not result["created"], f"{key} was stored twice"
                open_cases = result["open_cases"] or open_cases
            if result["merged_entity_ids"]:
                say(f"  {key}: entities {result['merged_entity_ids']} were merged into "
                    f"{result['entity_id']} by the rules")
    # entity ids can change when entities merge: ask again where each document lives now
    entities = sorted({client.ingest(d)["entity_id"] for d in documents
                       if f"{d['source_system']}/{d['external_id']}" not in conflicts})
    return {"stored": stored, "sent": len(documents), "entities": entities,
            "conflicts": conflicts}


def profile(client: ResolveClient, entity_ids: list[int]) -> list[dict]:
    """The canonical profile as this service would store it."""
    result = []
    for entity_id in entity_ids:
        entity = client.entity(entity_id)
        facts = {}
        for fact in client.facts(entity_id):
            name = fact["attribute"] + (f" {fact['period']}" if fact["period"] else "")
            facts[name] = {"status": fact["status"], "value": published_value(fact),
                           "why": fact["rule"], "evidence": evidence_of(fact),
                           "conflicting_claims": len(fact["conflicting"])}
        result.append({"entity_id": entity_id, "name": entity["canonical_name"],
                       "records": [r["id"] for r in entity["records"]], "facts": facts})
    return result


def show(entities: list[dict]) -> None:
    for entity in entities:
        say(f"  entity {entity['entity_id']}: {entity['name']}  "
            f"({len(entity['records'])} documents)")
        for name, fact in sorted(entity["facts"].items()):
            if fact["value"] is not None:
                source = fact["evidence"][0] if fact["evidence"] else None
                where = (f"record {source['record_id']} chars {source['span'][0]}-{source['span'][1]}"
                         f"{'' if source['verified'] else ' NOT VERIFIED'}") if source else "no evidence"
                say(f"    {name:<24} {fact['value']:<44} [{where}]")
            else:
                say(f"    {name:<24} -- no value: {fact['status']} --  -> manual review")


def questions_about(client: ResolveClient, entity_ids: list[int]) -> list[dict]:
    mine = set(entity_ids)
    return [case for case in client.open_questions(limit=200)
            if case["entity_a"] in mine or case.get("entity_b") in mine]


def describe(case: dict) -> str:
    if case["kind"] == "identity":
        return f"are entity {case['entity_a']} and entity {case['entity_b']} the same business?"
    return f"which value is right for reconciliation {case['reconciliation_id']}?"


def investigate(client: ResolveClient, case: dict, model: str | None) -> dict | None:
    """Ask for one investigation and follow it. Returns the finished run, or
    None when the server declined - which is never an error for this service."""
    for attempt in range(5):
        try:
            run = client.investigate(case, model)
            break
        except ResolveRefused as refusal:
            if refusal.error in RETRY_LATER and attempt < 4:
                time.sleep(2 * (attempt + 1))            # the server is busy: wait and ask again
                continue
            say(f"    declined: {refusal.error} "
                f"{json.dumps({k: v for k, v in refusal.details.items() if k != 'error'})}")
            return None
    label = "SCRIPTED stand-in, not AI" if run["scripted"] else f"model {run['model']}"
    say(f"    run {run['id']} started ({label})")

    def on_event(event: dict) -> None:
        payload = event["payload"]
        if event["type"] == "model_turn":
            calls = ", ".join(c["name"] for c in payload.get("tool_calls", []))
            say(f"      turn {payload.get('step', '')}: {calls or 'no tool call'}")
        elif event["type"] == "proposal":
            say(f"      proposal: {payload.get('decision') or payload.get('value')}")
        elif event["type"] == "validation":
            for check in payload.get("checks", []):
                say(f"      verifier {'PASS' if check['passed'] else 'FAIL'} {check['name']}")
        elif event["type"] == "model_error":
            say(f"      model error (attempt {payload.get('attempt')}): {payload.get('error')}")

    run = client.wait(run["id"], on_event)
    cost = "no cost" if run["cost_usd"] is None else f"~${run['cost_usd']:.4f}"
    say(f"    run {run['id']} finished: outcome {run['outcome']} "
        f"({run['termination']}; {run['input_tokens']}+{run['output_tokens']} tokens; {cost})")
    return run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--documents", default=str(HERE / "sample_documents.json"))
    parser.add_argument("--evidence", help="documents that arrive later (JSON list)")
    parser.add_argument("--investigate", action="store_true",
                        help="ask Resolve to investigate open questions (a live server calls a model)")
    parser.add_argument("--max-investigations", type=int, default=3,
                        help="at most this many investigation requests per round")
    parser.add_argument("--model", help="one of the models the server offers")
    parser.add_argument("--out", help="write what this service would store, as JSON")
    args = parser.parse_args(argv)

    client = ResolveClient(args.base_url)
    documents = json.loads(Path(args.documents).read_text())
    later = json.loads(Path(args.evidence).read_text()) if args.evidence else []
    runs: list[dict] = []
    try:
        stats = client.stats()
        say(f"Resolve at {args.base_url}: {stats['records']} records, {stats['entities']} entities. "
            f"{stats['data_disclosure']}")
        available = client.availability()
        if available["available"]:
            say(f"investigations: {available['adapter']}"
                f"{' (SCRIPTED stand-in, not AI)' if available['scripted'] else ' model ' + str(available['model'])}"
                f"; budget ${available['budget']['remaining_usd']:.2f} of "
                f"${available['budget']['limit_usd']:.2f} left")
        else:
            say(f"investigations: unavailable ({available['reason']}) - profiles still work")

        rounds = [("our documents", documents)] + ([("later evidence", later)] if later else [])
        all_documents: list[dict] = []
        for title, batch in rounds:
            all_documents += batch
            say(f"\n== sending {title}: {len(batch)} document(s), each one twice ==")
            synced = sync_documents(client, batch)
            say(f"  stored {synced['stored']} new, {2 * synced['sent'] - synced['stored']} "
                f"repeat(s) answered as already stored")
            for key in synced["conflicts"]:
                say(f"  {key}: REFUSED - the id is stored with different text")
            entities = sorted({client.ingest(d)["entity_id"] for d in all_documents})
            say(f"\n== profile: our documents are held as {len(entities)} entit"
                f"{'y' if len(entities) == 1 else 'ies'} ==")
            show(profile(client, entities))

            open_cases = questions_about(client, entities)
            say(f"\n== open questions about them: {len(open_cases)} ==")
            for case in open_cases:
                say(f"  {describe(case)}")
            if args.investigate and open_cases:
                for case in open_cases[:args.max_investigations]:
                    say(f"  investigating: {describe(case)}")
                    try:
                        run = investigate(client, case, args.model)
                    except ResolveRefused as refusal:      # e.g. the entity merged meanwhile
                        say(f"    skipped: {refusal.error}")
                        continue
                    if run:
                        runs.append(run)
                entities = sorted({client.ingest(d)["entity_id"] for d in all_documents})
                say(f"\n== profile after investigation: {len(entities)} entit"
                    f"{'y' if len(entities) == 1 else 'ies'} ==")
                show(profile(client, entities))
            elif open_cases:
                say("  (not investigated: run with --investigate to ask Resolve to)")

        entities = sorted({client.ingest(d)["entity_id"] for d in all_documents})
        final = profile(client, entities)
        still_open = questions_about(client, entities)
        record = {
            "synthetic_data": True,
            "entities": final,
            "needs_review": (
                [{"entity_id": e["entity_id"], "fact": name, "status": fact["status"]}
                 for e in final for name, fact in sorted(e["facts"].items())
                 if fact["status"] in ABSTENTIONS]
                + [{"question": describe(case)} for case in still_open]),
            "investigations": [{"id": r["id"], "outcome": r["outcome"], "scripted": r["scripted"],
                                "model": r["model"], "estimated_cost_usd": r["cost_usd"]}
                               for r in runs],
        }
        say(f"\n== what this service stores ==\n  {len(final)} entit"
            f"{'y' if len(final) == 1 else 'ies'}, "
            f"{sum(f['value'] is not None for e in final for f in e['facts'].values())} published "
            f"value(s) with evidence, {len(record['needs_review'])} item(s) for manual review")
        if args.out:
            Path(args.out).write_text(json.dumps(record, indent=2))
            say(f"  written to {args.out}")
        return 0
    except ResolveError as error:
        say(f"Resolve is not usable right now: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
