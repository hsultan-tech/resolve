"""Tests of the generator, the metrics, and the rules that keep the evaluation honest."""
from __future__ import annotations

import re
from pathlib import Path

from evaluation.metrics import blocking_metrics, pairwise_metrics, value_matches
from evaluation.run import evaluate
from synth.generate import RECORD_FIELDS, generate

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------- metrics -----
def test_pairwise_metrics_on_a_hand_checked_example():
    truth = {1: "A", 2: "A", 3: "A", 4: "B", 5: "B"}
    predicted = {1: "x", 2: "x", 3: "y", 4: "y", 5: "y"}     # split A, merged 3 into B
    m = pairwise_metrics(predicted, truth)
    # predicted pairs: (1,2) (3,4) (3,5) (4,5) = 4 ; true pairs: 3 + 1 = 4 ; correct: (1,2) (4,5)
    assert m["pairwise_precision"] == 0.5 and m["pairwise_recall"] == 0.5
    assert m["false_merge_pairs"] == 2 and m["missed_pairs"] == 2
    assert m["impure_entities"] == 1 and m["split_businesses"] == 1


def test_blocking_metrics_on_a_hand_checked_example():
    truth = {1: "A", 2: "A", 3: "A", 4: "B"}
    m = blocking_metrics({(1, 2), (3, 4)}, truth)
    assert m["exhaustive_pairs"] == 6 and m["true_pairs"] == 3
    assert m["true_pairs_kept"] == 1
    assert m["pair_completeness"] == round(1 / 3, 6)


def test_value_matching_is_independent_of_resolve_normalizers():
    assert value_matches("annual_revenue", "1210000.00", 1_214_300.0)
    assert not value_matches("annual_revenue", "1900000.00", 1_214_300.0)
    assert value_matches("address", "4821 maple st dayton oh 45402",
                         {"street_num": "4821", "zip": "45402"})
    assert not value_matches("address", "48 maple st dayton oh 45402",
                             {"street_num": "4821", "zip": "45402"})


# ----------------------------------------------------- leakage guards ------
def test_generated_records_contain_no_ground_truth_fields():
    dataset = generate(100, seed=1)
    for record in dataset.records:
        assert set(record) == RECORD_FIELDS


def test_external_ids_and_order_do_not_encode_the_true_business():
    dataset = generate(200, seed=1)
    truth_ids = [dataset.record_truth[f'{r["source_system"]}|{r["external_id"]}']
                 for r in dataset.records]
    assert truth_ids != sorted(truth_ids)                          # shuffled
    for record in dataset.records:
        assert re.fullmatch(r"[0-9a-f]{12}", record["external_id"])  # random hex, no counter


def test_generator_is_reproducible():
    assert generate(50, seed=9).records == generate(50, seed=9).records
    assert generate(50, seed=9).records != generate(50, seed=10).records


def test_pipeline_code_never_imports_the_generator_or_the_evaluator():
    for path in (ROOT / "resolve").rglob("*.py"):
        source = path.read_text()
        assert not re.search(r"^\s*(from|import)\s+(synth|evaluation)\b", source, re.M), path


def test_only_the_io_modules_touch_the_database():
    allowed = {"db.py", "pipeline.py", "queries.py", "api.py"}
    for path in (ROOT / "resolve").rglob("*.py"):
        if path.name not in allowed:
            assert "psycopg" not in path.read_text(), path


def test_truth_stores_true_values_not_expected_verdicts():
    dataset = generate(50, seed=1)
    for fact in dataset.facts:
        assert set(fact) == {"truth_id", "attribute", "period", "true_value", "scenario"}


# ------------------------------------------------ end-to-end on synthetic --
def test_full_run_on_synthetic_data_upholds_the_invariants(conn):
    report = evaluate(conn, generate(300, seed=11, profile="dev"))

    # Invariants: true by construction, verified on stored data.
    assert report["evidence"]["claims_with_broken_span"] == 0
    assert report["evidence"]["resolved_without_supporting_claim"] == 0
    assert report["pipeline"]["resolution"]["candidate_pairs"] < report["blocking"]["exhaustive_pairs"] / 20
    one_tax_id = conn.execute(
        "SELECT coalesce(max(n), 0) FROM (SELECT count(DISTINCT s.tax_id) AS n "
        "FROM entity_records er JOIN source_records s ON s.id = er.record_id "
        "GROUP BY er.entity_id) t").fetchone()[0]
    assert one_tax_id <= 1

    # Regression floors, set just BELOW what was measured on this seed on 2026-12-18
    # (ER precision 1.0, recall 0.959; reconciliation precision 0.9987, coverage 0.885).
    # They catch breakage; they are not targets and say nothing about real data.
    er = report["entity_resolution"]
    assert er["pairwise_precision"] >= 0.99
    assert er["pairwise_recall"] >= 0.93
    overall = report["reconciliation"]["overall"]
    assert overall["resolution_precision"] >= 0.99
    assert overall["coverage"] >= 0.85


def test_incremental_ingest_agrees_closely_with_batch(conn):
    dataset = generate(300, seed=11, profile="dev")
    batch_only = evaluate(conn, dataset)["entity_resolution"]
    mixed = evaluate(conn, dataset, holdout=200)
    assert mixed["incremental"]["records"] == 200
    assert mixed["entity_resolution"]["false_merge_pairs"] == 0
    # arrival order may cost a little recall; it must not cost much
    assert mixed["entity_resolution"]["pairwise_recall"] >= batch_only["pairwise_recall"] - 0.02
    assert mixed["evidence"]["claims_with_broken_span"] == 0
