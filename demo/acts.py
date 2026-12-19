"""Run the demonstration from a terminal, over HTTP, against a running demo server.

    python -m demo.acts --base-url http://127.0.0.1:8790
    python -m demo.acts --base-url http://127.0.0.1:8790 --confirm-live   # the server calls a real model

It is a client: it uses only integration/client.py, the same HTTP calls any
other system would make, and it reports what the API answered - it decides
nothing and stores no expected outcome. Against a rule-based server every run
is SCRIPTED (no model, no cost). Against a live server each investigation is a
paid model call, so nothing is started without --confirm-live, and the
server's own budget still applies.

  Act 1   investigate the open question about the story business
  Act 2   POST the new registry filing
  Act 3   investigate the re-opened question
  Then    the counter-example: questions that no document decides
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from integration.client import ResolveClient, ResolveError, ResolveRefused, published_value

MAX_RUNS = 5          # act 1, act 3, and at most three counter-example questions


def say(text: str = "") -> None:
    print(text, flush=True)


def entity_ids(client: ResolveClient, search: str) -> list[int]:
    return sorted(e["id"] for e in client.search(search))


def show_facts(client: ResolveClient, ids: list[int]) -> None:
    for entity_id in ids:
        entity = client.entity(entity_id)
        say(f"  entity {entity_id}: {entity['canonical_name']} ({len(entity['records'])} documents)")
        for fact in client.facts(entity_id):
            value = published_value(fact)
            period = f" {fact['period']}" if fact["period"] else ""
            say(f"    {fact['attribute'] + period:<26} "
                f"{value if value is not None else '-- ' + fact['status'] + ' --'}")


def run(client: ResolveClient, case: dict, log: list[dict]) -> dict | None:
    """Start one investigation and follow it; returns the finished run or None."""
    try:
        started = client.investigate(case)
    except ResolveRefused as refusal:
        say(f"  not started: {refusal.error} {json.dumps(refusal.details)[:200]}")
        log.append({"case": case, "refused": refusal.error})
        return None
    who = "SCRIPTED stand-in, not AI" if started["scripted"] else f"model {started['model']}"
    say(f"  run {started['id']} ({who})")

    def on_event(event: dict) -> None:
        payload = event["payload"]
        if event["type"] == "model_turn":
            calls = ", ".join(call["name"] for call in payload["tool_calls"])
            say(f"    turn {payload['step']}: {calls or '(no tool call)'}")
        elif event["type"] == "proposal":
            say(f"    proposal: {payload['decision'] or payload['value']} - {payload['rationale'][:160]}")
        elif event["type"] == "validation":
            for check in payload["checks"]:
                say(f"    verifier {'PASS' if check['passed'] else 'FAIL'} {check['name']}: {check['detail'][:110]}")
        elif event["type"] == "model_error":
            say(f"    model error: {payload['error'][:160]}")

    finished = client.wait(started["id"], on_event)
    cost = "no cost" if finished["cost_usd"] is None else f"estimated ${finished['cost_usd']:.4f}"
    say(f"  outcome: {finished['outcome'].upper()}  ({finished['termination']}, "
        f"{finished['input_tokens']}+{finished['output_tokens']} tokens, {cost})")
    for quote in (finished["proposal"] or {}).get("evidence", []):
        say(f"    cited record {quote['record_id']}: \"{quote['quote'][:120]}\"")
    log.append({"case": case, "investigation_id": finished["id"], "outcome": finished["outcome"],
                "scripted": finished["scripted"], "model": finished["model"],
                "termination": finished["termination"], "estimated_cost_usd": finished["cost_usd"]})
    return finished


def cases_between(client: ResolveClient, ids: list[int], both: bool) -> list[dict]:
    """Open questions about these entities: identity questions whose two sides
    are both among them (`both`), or any question touching one of them."""
    mine = set(ids)
    found = []
    for case in client.open_questions(limit=200):
        sides = [s for s in (case["entity_a"], case["entity_b"]) if s is not None]
        if (all(s in mine for s in sides) and len(sides) == 2) if both else any(s in mine for s in sides):
            found.append(case)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the three-act demonstration over HTTP")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--confirm-live", action="store_true",
                        help="required when the server calls a real model: each run costs money")
    parser.add_argument("--skip-counterexample", action="store_true")
    parser.add_argument("--out", help="write what happened, as JSON")
    args = parser.parse_args(argv)
    client = ResolveClient(args.base_url, timeout=60)
    log: list[dict] = []
    try:
        demo = client._call("GET", "/demo/scenario")
        available = client.availability()
        say(f"{demo['disclosure']} {demo['business']} does not exist.")
        if not available["available"]:
            say(f"No model is configured ({available['reason']}); investigations cannot run. "
                "Nothing is simulated.")
            return 2
        if available["scripted"]:
            say("Server adapter: rule-based stand-in - SCRIPTED, not AI. No model is called, no cost.")
        else:
            budget = available["budget"]
            say(f"Server adapter: REAL MODEL {available['model']}. Up to {MAX_RUNS} paid investigations; "
                f"budget left in this database: ${budget['remaining_usd']:.2f} of ${budget['limit_usd']:.2f}.")
            if not args.confirm_live:
                say("Not started. Add --confirm-live to make these paid calls.")
                return 3

        story = entity_ids(client, demo["search"])
        say(f"\n== Act 1 - one business held as {len(story)} entities ==")
        show_facts(client, story)
        open_now = cases_between(client, story, both=True)
        if not open_now:
            say("  no open question about them (already investigated, or already one entity). "
                "Reload with demo.load to start again.")
        for case in open_now[:1]:
            say(f"  question: are entity {case['entity_a']} and entity {case['entity_b']} the same business?")
            run(client, case, log)

        say("\n== Act 2 - new evidence arrives: POST /records ==")
        arrived = client.ingest(demo["new_evidence"])
        say(f"  {demo['new_evidence']['external_id']}: "
            f"{'stored as record' if arrived['created'] else 'already stored, record'} "
            f"{arrived['record_id']}, entity {arrived['entity_id']}; merged by the rules: "
            f"{arrived['merged_entity_ids'] or 'nothing'}; open questions now: {len(arrived['open_cases'])}")

        say("\n== Act 3 - the question is open again ==")
        story = entity_ids(client, demo["search"])
        for case in cases_between(client, story, both=True)[:1]:
            say(f"  question: are entity {case['entity_a']} and entity {case['entity_b']} the same business?")
            run(client, case, log)
        story = entity_ids(client, demo["search"])
        say(f"  the API now holds {len(story)} entit{'y' if len(story) == 1 else 'ies'} for this business:")
        show_facts(client, story)

        if not args.skip_counterexample:
            counter = demo["counterexample"]
            say(f"\n== Counter-example - {counter['business']} ==\n  {counter['note']}")
            ids = entity_ids(client, counter["search"])
            before = {i: client.facts(i) for i in ids}
            for case in cases_between(client, ids, both=False)[:MAX_RUNS - len(log)]:
                if case["kind"] == "identity":
                    say(f"  question: are entity {case['entity_a']} and entity {case['entity_b']} the same business?")
                else:
                    say(f"  question: which value is right (reconciliation {case['reconciliation_id']} "
                        f"of entity {case['entity_a']})?")
                run(client, case, log)
            after_ids = entity_ids(client, counter["search"])
            unchanged = after_ids == ids and {i: client.facts(i) for i in after_ids} == before
            say(f"  entities and facts of the counter-example afterwards: "
                f"{'UNCHANGED' if unchanged else 'CHANGED - read the traces'}")
            show_facts(client, after_ids)
            log.append({"counterexample_unchanged": unchanged})

        usage = client.usage()
        say(f"\n== Spend recorded by the server ==\n  {json.dumps(usage['budget'])}")
        if args.out:
            Path(args.out).write_text(json.dumps(
                {"synthetic_data": True, "base_url": args.base_url, "adapter": available["adapter"],
                 "scripted": available["scripted"], "model": available["model"],
                 "steps": log, "usage": usage}, indent=2))
            say(f"  written to {args.out}")
        return 0
    except ResolveError as error:
        say(f"stopped: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
