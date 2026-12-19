"""Collect the measured results into one small file for the console.

    python -m evaluation.summary        # writes frontend/public/measured.json

Reads the saved reports in evaluation/results/ and keeps AGGREGATES ONLY: no
case ids, no document text, no per-case truth. Every row says which file it
came from and whether the arm was a real model or a SCRIPTED stand-in. Nothing
is computed here that the reports do not already contain; re-run it after a
new evaluation.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
OUT = Path(__file__).parent.parent / "frontend" / "public" / "measured.json"

# The sets shown, in order. `split` is the part of the set that is held out.
SETS = [
    {"fixture_set": "hard", "split": "test",
     "title": "First fixture set, held-out test split",
     "note": "Extraction was developed on this author's dev split. Its live traces were later "
             "read to diagnose abstentions, so it is no longer unseen. The model was run once, on "
             "the engine at commit d1e10ba; compare it with that engine's baseline only. The "
             "current engine reads more document layouts and has stricter merge guards; on this "
             "split it wrongly merges one pair of businesses (2 record pairs), which the earlier "
             "engine did not. That regression is open and was not diagnosed from held-out answers."},
    {"fixture_set": "hard2", "split": "all",
     "title": "Second fixture set, written later by a different author session",
     "note": "Never opened by the engineer. Measured in aggregate only, three times: before "
             "session 4 (precision 0.971, recall 0.284, 1 false-merge pair), after the extraction "
             "changes (0.895 / 0.293 / 4 pairs, one wrongly merged pair of businesses) and after "
             "the one-registration constraint (the rows below). The last change was made after "
             "seeing the second aggregate, so this set is no longer a clean hold-out for the "
             "merge guards."},
]
# The one live run was started before reports were saved automatically; its
# traces were copied out by a read-only observer and scored afterwards.
RESCUED_LIVE = {"fixture_set": "hard", "split": "test",
                "file": "live_test_2026-12-19_0215_rescued.json",
                "captured": "26 of 27 investigations (the single value-conflict case is missing)",
                # Typed by the user from their terminal for the whole arm; not recomputable here.
                "cost_reported_in_users_terminal_usd": 1.9528}


def _newest(pattern: str) -> Path | None:
    files = sorted(RESULTS.glob(pattern), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def _score(score: dict) -> dict:
    er, facts, cases = score["entity_resolution"], score["facts"], score["cases"]
    return {"precision": er["pairwise_precision"], "recall": er["pairwise_recall"],
            "false_merge_pairs": er["false_merge_pairs"], "split_businesses": er["split_businesses"],
            "cases_exact": cases.get("exact", 0), "cases_total": cases["total"],
            "facts_correct": facts.get("correct", 0),
            "facts_wrong": facts.get("wrong", 0) + facts.get("unsupported_resolution", 0),
            "facts_abstained": facts.get("abstained", 0) + facts.get("abstained_correctly", 0),
            "fact_precision": facts.get("precision")}


def _arm_row(name: str, arm: dict, provenance: dict) -> dict:
    """One arm of a report as a flat, truth-free row."""
    row: dict = {"arm": name, "provenance": provenance}
    if "investigation" not in arm:                       # the deterministic baseline
        return {**row, "kind": "deterministic", "label": "Deterministic reconciliation only",
                **_score(arm["baseline"])}
    inv = arm["investigation"]
    attribution = arm.get("split_attribution", {})
    row.update({
        "kind": "scripted" if inv["scripted"] else "model",
        "label": ({"scripted:oracle": "Scripted oracle - NOT AI (upper bound through the verifier)",
                   "scripted:adversary": "Scripted adversary - NOT AI (worst-case proposer)"}
                  .get(inv["adapter"], inv["adapter"]) if inv["scripted"]
                  else f"Selective investigation by {inv['model']}"),
        "model": inv["model"], "prompt_version": arm.get("prompt_version"),
        **_score(arm["hybrid"]),
        "complete": arm.get("complete"),
        "investigations": inv["investigations"], "outcomes": inv.get("outcomes", {}),
        "model_turns": inv.get("model_turns"), "tool_calls": inv.get("tool_calls"),
        "input_tokens": inv.get("input_tokens"), "output_tokens": inv.get("output_tokens"),
        "estimated_cost_usd": inv.get("estimated_cost_usd"),
        "latency_ms_p50": (inv.get("latency_ms") or {}).get("p50"),
        "latency_ms_p95": (inv.get("latency_ms") or {}).get("p95"),
        "rejections_by_failed_check": inv.get("rejections_by_failed_check", {}),
        "proposer_vs_truth": arm.get("proposer_vs_truth", {}),
        "split_attribution": {k: attribution.get(k) for k in (
            "split_at_baseline", "fixed", "still_split_by_reason",
            "verifier_rejections_of_true_merges_by_failed_check")},
        "versus_baseline": {k: v for k, v in arm.get("versus_baseline", {}).items()
                            if k in ("pairwise_recall", "pairwise_precision", "false_merge_pairs",
                                     "split_businesses", "cases_exact", "fact_changes")},
    })
    if "injection" in arm:
        row["injection"] = {k: v for k, v in arm["injection"].items() if k != "cases"}
    return row


def _provenance(path: Path, report: dict, command: str, extra: dict | None = None) -> dict:
    return {"file": f"evaluation/results/{path.name}",
            "measured_on": time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime)),
            "command": command, "fixtures_digest": report["data"]["fixtures_sha256_16"], **(extra or {})}


def build() -> dict:
    sets = []
    for spec in SETS:
        rows: list[dict] = []
        data: dict = {}
        path = _newest(f"compare_{spec['fixture_set']}_{spec['split']}_*.json")
        live_seen = False
        if path:
            report = json.loads(path.read_text())
            data = report["data"]
            command = (f"python -m evaluation.compare --fixtures {spec['fixture_set']} "
                       f"--split {spec['split']}")
            for name, arm in report["arms"].items():
                if arm.get("status") == "not_run" or "analysis_error" in arm:
                    continue
                live = name.startswith("live")
                live_seen |= live
                rows.append(_arm_row(name, arm, _provenance(
                    path, report, command + (" --live" if live else ""))))
        if (RESCUED_LIVE["fixture_set"], RESCUED_LIVE["split"]) == (spec["fixture_set"], spec["split"]):
            rescued = RESULTS / RESCUED_LIVE["file"]
            if rescued.exists():
                report = json.loads(rescued.read_text())
                arm = report["arms"]["live"]
                row = _arm_row("live", {**arm, "prompt_version": "v1"}, _provenance(
                    rescued, report,
                    "python -m evaluation.compare --split test --live   (run by the user; "
                    "scored afterwards from a read-only capture)",
                    {"captured": RESCUED_LIVE["captured"],
                     "cost_reported_in_users_terminal_usd":
                         RESCUED_LIVE["cost_reported_in_users_terminal_usd"]}))
                # The model ran on an earlier engine. Its own baseline is shown next to
                # it, so the two engine versions are never compared with each other.
                then = " - engine at the live run (commit d1e10ba)"
                row["label"] += then
                for current in rows:
                    current["label"] += " - current engine"
                before = _arm_row("baseline-at-live-run", {"baseline": arm["baseline"]},
                                  row["provenance"])
                before["label"] += then
                rows.extend([before, row])
                live_seen = True
        if not live_seen:
            rows.append({"arm": "live", "kind": "not_run",
                         "label": "Selective investigation by a model",
                         "reason": "No model has been run on this set."})
        order = {"deterministic": 0, "model": 1, "not_run": 2, "scripted": 3}
        rows.sort(key=lambda r: ("current engine" in r["label"], order[r["kind"]]))
        sets.append({**spec, "cases": data.get("cases"), "records": data.get("records"), "rows": rows})

    return {"generated_at": time.strftime("%Y-%m-%d %H:%M"),
            "disclosure": "All data is synthetic: hand-written fixture cases. Nothing here was "
                          "measured on real applications, bank documents or court records.",
            "how_to_read": [
                "Each arm starts from the same records and the same deterministic run.",
                "Only a row marked as a model run is an AI result. Scripted rows bracket the "
                "verifier and say nothing about model quality.",
                "Costs are list-price estimates, not invoices.",
            ],
            "sets": sets}


def main() -> None:
    summary = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=1) + "\n")
    for part in summary["sets"]:
        print(part["title"])
        for row in part["rows"]:
            if row["kind"] == "not_run":
                print(f"   {row['label']:<62} not run")
            else:
                print(f"   {row['label']:<62} P {row['precision']:.3f}  R {row['recall']:.3f}  "
                      f"false merges {row['false_merge_pairs']}  [{row['provenance']['file']}]")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
