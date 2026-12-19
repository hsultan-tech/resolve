"""Put a SAVED evaluation run back into the serving database, so the frontend
shows exactly what happened in it: every investigation, its stored trace, and
the entities as that run left them.

    python -m evaluation.show_run evaluation/results/<report>.json            # the live arm
    python -m evaluation.show_run <report>.json --arm scripted-oracle

Nothing is re-run and no model is called. The fixture records of the report are
ingested again (same files, same seed, so the same ids), then each stored
investigation is inserted as it was and its ACCEPTED outcome is applied again
through the same pipeline functions the service uses. At the end the grouping
is scored and must equal the one in the report; if it does not, the restore is
refused. This wipes the serving database (never an evaluation database).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from resolve import db, pipeline
from resolve.investigate import service
from resolve.investigate.types import Case
from resolve.models import RecordIn

from . import compare, fixtures

_ROW = ("id, kind, subject, subject_key, fingerprint, adapter, model, scripted, status, termination, "
        "outcome, proposal, validation, steps, tool_calls, input_tokens, output_tokens, cost_usd, "
        "latency_ms, started_at, finished_at")


def _anchor(conn, entity_id: int) -> int:
    return conn.execute("SELECT min(record_id) FROM entity_records WHERE entity_id = %s",
                        (entity_id,)).fetchone()[0]


def _apply_again(conn, row: dict) -> None:
    """Repeat what service._apply did for an accepted proposal."""
    validation, subject = row["validation"] or {}, row["subject"]
    applied = validation.get("applied") or {}
    action = applied.get("action")
    if action == "resolve_claim":
        pipeline.apply_claim_resolution(conn, subject["reconciliation_id"], applied["value"],
                                        row["id"], (row["proposal"] or {}).get("rationale", ""))
    elif action in ("merge", "link_distinct", "link_successor"):
        a, b = subject["entity_a"], subject["entity_b"]
        first, second = sorted((_anchor(conn, a), _anchor(conn, b)))
        relationship = {"merge": "same_entity", "link_successor": "successor",
                        "link_distinct": "distinct"}[action]
        conn.execute(
            "INSERT INTO record_links (record_a, record_b, relationship, basis, investigation_id) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (record_a, record_b) DO UPDATE SET "
            "relationship = EXCLUDED.relationship, basis = EXCLUDED.basis, "
            "investigation_id = EXCLUDED.investigation_id",
            (first, second, relationship, validation.get("basis") or "third_party", row["id"]))
        if action == "merge":
            kept = pipeline.merge_entities(conn, a, b)
            pipeline.reconcile_entities(conn, [kept])
    conn.commit()


def restore(conn, report: dict, arm_name: str = "live", directory: Path | None = None) -> dict:
    data, arm = report["data"], report["arms"][arm_name]
    if not arm.get("traces"):
        raise SystemExit(f"arm {arm_name!r} has no stored traces in this report "
                         "(run evaluation.compare with --traces all for scripted arms)")
    directory = directory or (
        Path(__file__).parent / "fixtures" / data.get("fixture_set", "hard") / "cases")
    if fixtures.fixtures_digest(directory) != data["fixtures_sha256_16"]:
        raise SystemExit("the fixture files have changed since this report was written")
    records, truth = fixtures.to_records(
        fixtures.split_cases(fixtures.load_cases(directory), data["split"]), data["shuffle_seed"])

    db.reset(conn)
    pipeline.run_batch(conn, [RecordIn(**r) for r in records])
    for trace in sorted(arm["traces"], key=lambda t: t["investigation"]["id"]):
        row = trace["investigation"]
        if row["status"] != "completed":
            continue
        case = Case(row["kind"], row["subject"].get("entity_a"), row["subject"].get("entity_b"),
                    row["subject"].get("reconciliation_id"))
        key, fingerprint = service._subject_key_and_fingerprint(conn, case)
        values = {**row, "subject_key": key, "fingerprint": fingerprint}
        for column in ("subject", "proposal", "validation"):
            values[column] = json.dumps(values[column]) if values[column] is not None else None
        columns = [c.strip() for c in _ROW.split(",")]
        conn.execute(f"INSERT INTO investigations ({_ROW}) VALUES ({', '.join(['%s'] * len(columns))})",
                     [values.get(c) for c in columns])
        for event in trace["events"]:
            conn.execute("INSERT INTO investigation_events (investigation_id, seq, type, payload, at) "
                         "VALUES (%s, %s, %s, %s, coalesce(%s, now()))",
                         (row["id"], event["seq"], event["type"], json.dumps(event["payload"]),
                          event.get("at")))
        _apply_again(conn, row)
    conn.execute("SELECT setval(pg_get_serial_sequence('investigations', 'id'), "
                 "(SELECT max(id) FROM investigations))")
    conn.commit()

    restored = compare.snapshot(conn, truth)["entity_resolution"]
    if "hybrid" in arm and restored != arm["hybrid"]["entity_resolution"]:
        db.reset(conn)
        raise SystemExit("restored grouping differs from the report; nothing was kept")
    return {"records": len(records),
            "investigations": conn.execute("SELECT count(*) FROM investigations").fetchone()[0],
            "events": conn.execute("SELECT count(*) FROM investigation_events").fetchone()[0],
            "entities": conn.execute("SELECT count(*) FROM entities").fetchone()[0],
            "adapter": arm["traces"][0]["investigation"]["adapter"],
            "model": arm["traces"][0]["investigation"]["model"],
            "scripted": arm["traces"][0]["investigation"]["scripted"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("report", help="a report written by evaluation.compare")
    parser.add_argument("--arm", default="live")
    args = parser.parse_args()
    report = json.loads(Path(args.report).read_text())
    with db.connect(db.database_url()) as conn:
        db.apply_schema(conn)
        summary = restore(conn, report, args.arm)
    kind = "SCRIPTED (not a model)" if summary["scripted"] else f"model {summary['model']}"
    print(f"serving database now shows arm {args.arm!r} of {args.report}: {summary['records']} records, "
          f"{summary['entities']} entities, {summary['investigations']} investigations by {kind}, "
          f"{summary['events']} trace events. Grouping matches the report.")


if __name__ == "__main__":
    main()
