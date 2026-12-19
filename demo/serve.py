"""Serve the API for the demonstration.

    python -m demo.serve --adapter rule-based   # rehearsal and browser tests: no model is called
    python -m demo.serve --adapter live         # the recording: a real model through the normal path

`rule-based` is a SCRIPTED stand-in (demo/rule_based.py). Every run it makes is
stored with scripted = TRUE and shown as "SCRIPTED - not AI". `live` is exactly
`python -m resolve.serve` plus one read-only route that hands the console the
act-2 document, and it refuses to start without credentials rather than
pretending.
"""
from __future__ import annotations

import argparse

import uvicorn

from resolve import db
from resolve.api import create_app
from resolve.investigate.adapters.anthropic_adapter import AnthropicAdapter
from resolve.investigate.types import AdapterUnavailable

from . import scenario
from .rule_based import rule_based_adapter


def build_app(database_url: str, adapter: str):
    factory = rule_based_adapter if adapter == "rule-based" else AnthropicAdapter.from_environment
    app = create_app(database_url, adapter_factory=factory)

    @app.get("/demo/scenario")
    def demo_scenario() -> dict:
        """What the demo guide needs to know. Inputs only: no outcome is stored here."""
        return {"disclosure": "Synthetic, hand-written demonstration documents. "
                              "Not part of any evaluation.",
                "business": scenario.BUSINESS,
                "search": "Harborview",
                "old_address": scenario.OLD_ADDRESS, "new_address": scenario.NEW_ADDRESS,
                "new_evidence": scenario.CHANGE_OF_OFFICE,
                "adapter": adapter}
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the Resolve API for the demonstration")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--adapter", choices=["live", "rule-based"], default="rule-based")
    args = parser.parse_args()

    if args.adapter == "live":
        try:
            AnthropicAdapter.from_environment()
        except AdapterUnavailable as error:
            raise SystemExit(f"not starting: {error}. Nothing is simulated; use "
                             "--adapter rule-based for a rehearsal without a model.")
    else:
        print("adapter: rule-based stand-in - SCRIPTED, not AI. No model will be called.")
    url = db.database_url()
    with db.connect(url) as conn:
        db.apply_schema(conn)
    uvicorn.run(build_app(url, args.adapter), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
