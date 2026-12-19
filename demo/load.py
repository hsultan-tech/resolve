"""Load act 1 of the demonstration into a database (wipes it).

    python -m demo.load                                        # the SERVING database
    python -m demo.load --pgdata ~/.cache/resolve/pgdata-demo  # its own PostgreSQL: nothing else is touched

Synthetic, hand-written documents; see demo/scenario.py. Evaluation databases
are never touched.
"""
from __future__ import annotations

import argparse
import os

from resolve import db, pipeline
from resolve.models import RecordIn

from . import scenario


def load(conn) -> dict:
    db.reset(conn)
    documents = scenario.ACT_1 + scenario.BACKGROUND + scenario.COUNTEREXAMPLE
    pipeline.run_batch(conn, [RecordIn(**r) for r in documents])
    entities = conn.execute(
        "SELECT DISTINCT er.entity_id FROM entity_records er JOIN source_records s "
        "ON s.id = er.record_id WHERE s.external_id LIKE 'demo-old-%%' "
        "OR s.external_id LIKE 'demo-new-%%' ORDER BY 1").fetchall()
    return {"records": len(documents),
            "story_entities": [e for (e,) in entities]}


def use_pgdata(pgdata: str | None) -> None:
    """Point this process at its own embedded PostgreSQL (a data directory
    without spaces). Without it the serving database is used."""
    if pgdata:
        os.environ.pop("RESOLVE_DATABASE_URL", None)
        os.environ["RESOLVE_PGDATA"] = pgdata


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the demonstration (wipes the database)")
    parser.add_argument("--pgdata", help="data directory of a separate embedded PostgreSQL, "
                                         "e.g. ~/.cache/resolve/pgdata-demo (no spaces)")
    args = parser.parse_args()
    use_pgdata(args.pgdata)
    with db.connect(db.database_url()) as conn:
        db.apply_schema(conn)
        result = load(conn)
    where = args.pgdata or os.environ.get("RESOLVE_DATABASE_URL") and "RESOLVE_DATABASE_URL" \
        or "the serving database (~/.cache/resolve/pgdata)"
    print(f"Loaded {result['records']} synthetic documents into {where}. {scenario.BUSINESS} is "
          f"held as {len(result['story_entities'])} entities: {result['story_entities']}.")
    flag = f" --pgdata {args.pgdata}" if args.pgdata else ""
    print("Next:\n"
          f"  python -m demo.serve{flag} --adapter rule-based   # rehearsal: SCRIPTED stand-in, no model, no cost\n"
          f"  python -m demo.serve{flag} --adapter live         # recording: a real model (needs credentials, costs cents)\n"
          "  python -m demo.acts --base-url http://127.0.0.1:8000   # the acts from a terminal, over HTTP\n"
          "  cd frontend && RESOLVE_API=http://127.0.0.1:8000 npm run dev   # or in the console: http://localhost:5173/#/demo")


if __name__ == "__main__":
    main()
