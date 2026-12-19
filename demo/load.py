"""Load act 1 of the demonstration into the SERVING database (wipes it).

    python -m demo.load

Synthetic, hand-written documents; see demo/scenario.py. Evaluation databases
are never touched.
"""
from __future__ import annotations

from resolve import db, pipeline
from resolve.models import RecordIn

from . import scenario


def load(conn) -> dict:
    db.reset(conn)
    pipeline.run_batch(conn, [RecordIn(**r) for r in scenario.ACT_1 + scenario.BACKGROUND])
    entities = conn.execute(
        "SELECT DISTINCT er.entity_id FROM entity_records er JOIN source_records s "
        "ON s.id = er.record_id WHERE s.external_id LIKE 'demo-old-%%' "
        "OR s.external_id LIKE 'demo-new-%%' ORDER BY 1").fetchall()
    return {"records": len(scenario.ACT_1) + len(scenario.BACKGROUND),
            "story_entities": [e for (e,) in entities]}


def main() -> None:
    with db.connect(db.database_url()) as conn:
        db.apply_schema(conn)
        result = load(conn)
    print(f"Loaded {result['records']} synthetic documents. {scenario.BUSINESS} is held as "
          f"{len(result['story_entities'])} entities: {result['story_entities']}.")
    print("Next:\n"
          "  python -m demo.serve --adapter rule-based   # rehearsal: SCRIPTED stand-in, no model, no cost\n"
          "  python -m demo.serve --adapter live         # recording: a real model (needs credentials, costs cents)\n"
          "  cd frontend && RESOLVE_API=http://127.0.0.1:8000 npm run dev   # then open http://localhost:5173/#/demo")


if __name__ == "__main__":
    main()
