"""Generate synthetic data, run the full batch pipeline, and measure it.

    python -m evaluation.run --entities 2000 --seed 7 --profile dev

Everything printed is computed in this process from this run. The evaluation
uses its own database (default: an embedded PostgreSQL under
~/.cache/resolve/pgdata-eval) and WIPES it first.
"""
from __future__ import annotations

import argparse
import json
import time

from resolve import config, db, pipeline
from resolve.blocking import blocking_keys, candidate_pairs
from resolve.extract import Mention
from resolve.models import RecordIn
from synth.generate import generate

from .metrics import blocking_metrics, pairwise_metrics, reconciliation_metrics


def _percentile(sorted_values: list[float], q: float) -> float:
    return sorted_values[min(len(sorted_values) - 1, int(q * len(sorted_values)))]


def evaluate(conn, dataset, holdout: int = 0) -> dict:
    """Run the pipeline on a dataset and score it against the dataset's truth.

    With holdout > 0, the last `holdout` records are withheld from the batch
    run and then ingested one at a time through the incremental path, so the
    final scores cover both paths and incremental latency is measured.
    """
    db.reset(conn)
    records = [RecordIn(**r) for r in dataset.records]
    batch, late = (records[:-holdout], records[-holdout:]) if holdout else (records, [])
    run_stats = pipeline.run_batch(conn, batch)

    incremental = None
    if late:
        latencies, outcomes = [], {"joined": 0, "founded": 0, "bridged": 0}
        for record in late:
            t = time.perf_counter()
            result = pipeline.ingest_incremental(conn, record)
            latencies.append((time.perf_counter() - t) * 1000)
            outcomes["founded" if result["entity_created"] else "joined"] += 1
            outcomes["bridged"] += len(result["merged_entity_ids"])
        latencies.sort()
        incremental = {"records": len(late), "outcomes": outcomes,
                       "latency_ms": {"p50": round(_percentile(latencies, 0.50), 2),
                                      "p95": round(_percentile(latencies, 0.95), 2),
                                      "max": round(latencies[-1], 2)}}

    rows = conn.execute(
        "SELECT s.id, s.source_system, s.external_id, er.entity_id, s.name_norm, s.tax_id, "
        "       s.phone, s.street_num, s.zip "
        "FROM source_records s JOIN entity_records er ON er.record_id = s.id").fetchall()
    truth_by_id = {r[0]: dataset.record_truth[f"{r[1]}|{r[2]}"] for r in rows}
    entity_by_id = {r[0]: r[3] for r in rows}
    record_entity = {f"{r[1]}|{r[2]}": r[3] for r in rows}

    pairs, _ = candidate_pairs(
        ((r[0], blocking_keys(Mention(name_norm=r[4], tax_id=r[5], phone=r[6],
                                      street_num=r[7], zip=r[8]))) for r in rows),
        config.MAX_BLOCK_SIZE)

    published = {(e, a, p): (status, value) for e, a, p, status, value in conn.execute(
        "SELECT entity_id, attribute, period, status, resolved_value FROM reconciliations")}

    # Evidence invariants, checked on the stored data rather than assumed.
    resolved_without_support = conn.execute(
        "SELECT count(*) FROM reconciliations "
        "WHERE status = 'RESOLVED' AND cardinality(supporting_claim_ids) = 0").fetchone()[0]
    broken_spans = conn.execute(
        "SELECT count(*) FROM claims c JOIN source_records s ON s.id = c.record_id "
        "WHERE substr(s.raw_text, c.span_start + 1, c.span_end - c.span_start) <> c.quote"
    ).fetchone()[0]

    return {
        "dataset": dataset.summary,
        "pipeline": run_stats,
        "blocking": blocking_metrics(pairs, truth_by_id),
        "entity_resolution": pairwise_metrics(entity_by_id, truth_by_id),
        "reconciliation": reconciliation_metrics(dataset.facts, record_entity,
                                                 dataset.record_truth, published),
        "incremental": incremental,
        "evidence": {"claims": conn.execute("SELECT count(*) FROM claims").fetchone()[0],
                     "claims_with_broken_span": broken_spans,
                     "resolved_without_supporting_claim": resolved_without_support},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--entities", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--profile", default="dev", choices=["dev", "hard"])
    parser.add_argument("--holdout", type=int, default=0,
                        help="withhold this many records and ingest them incrementally")
    parser.add_argument("--pgdata", default="~/.cache/resolve/pgdata-eval")
    parser.add_argument("--url", help="use this PostgreSQL instead (it will be wiped)")
    parser.add_argument("--out", help="also write the JSON report to this file")
    args = parser.parse_args()

    t = time.perf_counter()
    dataset = generate(args.entities, args.seed, args.profile)
    generate_seconds = round(time.perf_counter() - t, 3)

    url = args.url or db.start_embedded(args.pgdata)
    with db.connect(url) as conn:
        db.apply_schema(conn)
        report = evaluate(conn, dataset, args.holdout)
    report["generate_seconds"] = generate_seconds

    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
