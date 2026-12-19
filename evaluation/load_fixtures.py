"""Put the hand-written fixture documents into the SERVING database (wipes it),
so the API and the frontend have realistic hard cases to show.

    python -m evaluation.load_fixtures                        # documents only: the queue stays open,
                                                              #   so cases can be started from the UI
    python -m evaluation.load_fixtures --investigate scripted-oracle
    python -m evaluation.load_fixtures --split dev --investigate live   # a real model: needs credentials, costs money

Only truth-free records are loaded (see fixtures.to_records). A scripted run is
stored with scripted = TRUE and is not a model result. This command never
touches the databases `evaluation.compare` uses.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from resolve import config, db, pipeline
from resolve.investigate import service
from resolve.investigate.adapters.anthropic_adapter import AnthropicAdapter
from resolve.investigate.types import AdapterUnavailable
from resolve.investigate.harness import default_limits
from resolve.models import RecordIn

from . import compare, fixtures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fixtures", default="hard", help="fixture set under evaluation/fixtures/")
    parser.add_argument("--split", default="all", choices=["dev", "test", "all"])
    parser.add_argument("--investigate", choices=["scripted-oracle", "scripted-adversary", "live"])
    parser.add_argument("--prompt", default=config.INVESTIGATION_PROMPT,
                        help="system prompt version for --investigate live")
    parser.add_argument("--max-cost", type=float, help="stop a live queue at this estimated cost (USD)")
    args = parser.parse_args()

    directory = Path(__file__).parent / "fixtures" / args.fixtures / "cases"
    records, truth = fixtures.to_records(
        fixtures.split_cases(fixtures.load_cases(directory), args.split))
    adapter = None
    if args.investigate == "live":                       # check before wiping anything
        try:
            adapter = AnthropicAdapter.from_environment()
        except AdapterUnavailable as error:
            raise SystemExit(f"no model was called and nothing was changed: {error}")
    url = db.database_url()
    with db.connect(url) as conn:
        db.apply_schema(conn)
        db.reset(conn)
        pipeline.run_batch(conn, [RecordIn(**r) for r in records])
        entities = conn.execute("SELECT count(*) FROM entities").fetchone()[0]
        print(f"loaded {len(records)} records -> {entities} entities")
        if adapter is not None:
            config.INVESTIGATION_PROMPT = args.prompt
            summary = service.run_queue(conn, adapter, max_cost_usd=args.max_cost,
                                        on_progress=compare.progress_printer("live", conn, truth, {}))
            cost = sum(r["cost_usd"] or 0 for r in summary["investigations"])
            print(f"{len(summary['investigations'])} investigations by {adapter.model} stored "
                  f"(prompt {args.prompt}, ~${cost:.2f})"
                  + (f"; stopped early: {summary['stopped']}" if summary["stopped"] else ""))
        elif args.investigate:
            build = {"scripted-oracle": compare.oracle_adapter,
                     "scripted-adversary": compare.adversary_adapter}[args.investigate]
            limits = default_limits()
            limits.max_tool_calls = compare.SCRIPTED_TOOL_CALLS
            summary = service.run_queue(conn, build(truth), limits=limits)
            print(f"{len(summary['investigations'])} SCRIPTED investigations stored (not a model)")


if __name__ == "__main__":
    main()
