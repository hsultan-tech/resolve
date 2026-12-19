"""Load synthetic data into the SERVING database (the one `resolve.serve` uses).

    python -m synth.load --entities 500 --seed 7 --profile dev

WIPES the serving database first. All loaded data is fictional.
"""
from __future__ import annotations

import argparse
import json

from resolve import db, pipeline
from resolve.models import RecordIn

from .generate import generate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--entities", type=int, default=500)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--profile", default="dev", choices=["dev", "hard"])
    args = parser.parse_args()

    dataset = generate(args.entities, args.seed, args.profile)
    with db.connect() as conn:
        db.apply_schema(conn)
        db.reset(conn)
        stats = pipeline.run_batch(conn, [RecordIn(**r) for r in dataset.records])
    print(json.dumps({"dataset": dataset.summary, "pipeline": stats}, indent=2))


if __name__ == "__main__":
    main()
