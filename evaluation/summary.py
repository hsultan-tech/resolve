"""Collect the measured results into one small file for the console.

    python -m evaluation.summary        # writes frontend/public/measured.json

Reads the saved reports in evaluation/results/ and keeps AGGREGATES ONLY: no
case ids, no document text, no per-case truth. Every row says which file it
came from and whether the arm was a real model or a SCRIPTED stand-in. Nothing
is computed here that the reports do not already contain; re-run it after a
new evaluation.

Two different things are kept apart in the output:
  sets                 evaluations: scored against a truth file (benchmarks)
  live_demonstrations  a real model on the hand-written demo scenario: there is
                       no truth file, nothing is scored, and no quality figure
                       follows from it
"""
from __future__ import annotations

import json
import time
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
OUT = Path(__file__).parent.parent / "frontend" / "public" / "measured.json"

# Every saved comparison belongs to ONE engine version. The tag is the part of
# the file name before "_scripted.json"; a number is never shown without it.
ENGINES = [
    {"tag": "", "engine": "session 3 engine (commit d1e10ba)",
     "note": "the engine the one live model run used"},
    {"tag": "s4a", "engine": "session 4, intermediate (never committed)",
     "note": "after structured extraction, before the one-registration guard"},
    {"tag": "s4b", "engine": "session 4 engine (commit 890132b)",
     "note": "structured extraction and four merge guards"},
    {"tag": "s5", "engine": "session 5 engine (commit d5fe2a9)",
     "note": "extraction no longer reads a table row about another company as the "
             "document's own; changed after reading a case of the first set's test split"},
]
CURRENT = ENGINES[-1]

# The sets shown, in order.
SETS = [
    {"fixture_set": "hard", "split": "test",
     "title": "First fixture set, test split - no longer held out",
     "note": "History of this split: held out until session 3; in session 3 its live traces were "
             "read to diagnose abstentions; in session 5 one of its cases was opened and read "
             "to diagnose a false merge, and the extractor was changed because of it. Numbers "
             "from the session 5 engine on this split are therefore DEVELOPMENT results, not a "
             "held-out measurement. The model was run once, on the session 3 engine; compare it "
             "with that engine's baseline only. The false merge (2 record pairs) existed only "
             "on the session 4 engine: see the engine history below."},
    {"fixture_set": "hard2", "split": "all",
     "title": "Second fixture set, written later by a different author session",
     "note": "Its case files have never been opened by the engineer. It has been measured in "
             "aggregate four times, and the engine changed between measurements each time, so it "
             "is not a clean hold-out: (1) session 3 engine; (2) after the extraction changes; "
             "(3) after the one-registration guard, which was added because measurement 2 showed "
             "false merges; (4) session 5 engine, after an extraction fix that was developed on "
             "the FIRST set only. Measurement 4 is the nearest thing to an unseen test of that "
             "fix that exists here."},
]
# The one live run was started before reports were saved automatically; its
# traces were copied out by a read-only observer and scored afterwards.
RESCUED_LIVE = {"fixture_set": "hard", "split": "test",
                "file": "live_test_2026-12-19_0215_rescued.json",
                "captured": "26 of 27 investigations (the single value-conflict case is missing)",
                # Typed by the user from their terminal for the whole arm; not recomputable here.
                "cost_reported_in_users_terminal_usd": 1.9528}

# Live demonstrations: the user ran demo/acts.py against a demo server with a
# real model. `file` is what the runner saved (outcomes and costs); `detail` is
# a later read-only capture of what the server had stored (GET requests only).
# `acts` names each investigation by its place in demo/acts.py.
DEMONSTRATIONS = [
    {"file": "demo_live_2026-12-19_1524.json",
     "detail": "demo_live_2026-12-19_1524_detail.json",
     "title": "Live demonstration: three acts and a counter-example",
     "engine": CURRENT["engine"],
     "engine_basis": "The saved files do not record a commit. The server was started at 15:23:53 "
                     "on 2026-12-19 from the working tree; d5fe2a9 was committed at 04:22 that day "
                     "and resolve/, demo/ and integration/ had no uncommitted change.",
     "command": "python -m demo.acts --base-url http://127.0.0.1:8790 --confirm-live --out ...   "
                "(run by the user against: demo.serve --pgdata ~/.cache/resolve/pgdata-demo "
                "--adapter live --port 8790, budget $1.00)",
     "acts": {1: "Act 1 - the open identity question, before the new filing",
              2: "Act 3 - the same question, after the new filing was stored (act 2)",
              3: "Counter-example - a look-alike listing in another town",
              4: "Counter-example - two tax transcripts that disagree"},
     "what_it_is_not": "Not a benchmark. One hand-written scenario, written by the same author as "
                       "the engine, whose intended outcomes were known in advance; no truth file, "
                       "nothing scored. It gives no recall, precision or false-merge figure and "
                       "must not be added to or compared with the evaluation rows. One run: no "
                       "variance is known.",
     "what_it_shows": "The pieces work end to end with a real model, once: ingestion over HTTP, a "
                      "model that abstains when no document decides, a proposal that the "
                      "deterministic verifier checked before anything was merged, and spending "
                      "recorded under a per-database budget."},
]


def _report(fixture_set: str, split: str, tag: str) -> Path | None:
    """The saved scripted comparison of one set by one engine version."""
    suffix = f"_{tag}_scripted.json" if tag else "_scripted.json"
    files = sorted(p for p in RESULTS.glob(f"compare_{fixture_set}_{split}_*{suffix}")
                   if tag or p.name.count("_") == 4)      # untagged: compare_<set>_<split>_<date>_scripted
    return files[-1] if files else None


def _history(fixture_set: str, split: str) -> list[dict]:
    """The deterministic baseline and the scripted ceiling, engine by engine."""
    rows = []
    for engine in ENGINES:
        path = _report(fixture_set, split, engine["tag"])
        if path is None:
            continue
        arms = json.loads(path.read_text())["arms"]
        baseline = _score(next(iter(arms.values()))["baseline"])
        oracle = arms.get("scripted-oracle", {})
        rows.append({"engine": engine["engine"], "what_changed": engine["note"],
                     "file": f"evaluation/results/{path.name}",
                     **{k: baseline[k] for k in ("precision", "recall", "false_merge_pairs",
                                                 "cases_exact", "cases_total", "facts_correct",
                                                 "facts_wrong", "facts_abstained")},
                     "scripted_oracle_recall": (_score(oracle["hybrid"])["recall"]
                                                if "hybrid" in oracle else None),
                     "scripted_oracle_false_merge_pairs": (
                         _score(oracle["hybrid"])["false_merge_pairs"] if "hybrid" in oracle else None)})
    return rows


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


def _demonstration(spec: dict) -> dict | None:
    """One live demonstration as counts: no document text, no rationale."""
    path = RESULTS / spec["file"]
    if not path.exists():
        return None
    record = json.loads(path.read_text())
    detail_path = RESULTS / spec["detail"]
    detail = json.loads(detail_path.read_text()) if detail_path.exists() else {}
    stored = {inv["id"]: inv for inv in detail.get("investigations", [])}

    runs = []
    for step in record["steps"]:
        if "investigation_id" not in step:
            continue
        inv = stored.get(step["investigation_id"], {})
        validation = inv.get("validation") or {}
        row = {"act": spec["acts"].get(step["investigation_id"], "?"),
               "investigation_id": step["investigation_id"], "question": step["case"]["kind"],
               "outcome": step["outcome"], "termination": step["termination"],
               "model": step["model"], "scripted": step["scripted"],
               "estimated_cost_usd": step["estimated_cost_usd"],
               "model_turns": inv.get("steps"), "tool_calls": inv.get("tool_calls"),
               "latency_ms": inv.get("latency_ms"),
               "quotes_cited": (len((inv.get("proposal") or {}).get("evidence", []))
                                if inv else None),
               "verifier": None, "applied": validation.get("applied")}
        if validation.get("action", "none") != "none":       # a change was proposed and checked
            checks = validation["checks"]
            row["verifier"] = {"accepted": validation["accepted"], "basis": validation["basis"],
                               "checks_passed": sum(1 for c in checks if c["passed"]),
                               "checks_total": len(checks),
                               "checks": [c["name"] for c in checks]}
        runs.append(row)

    outcomes: dict[str, int] = {}
    for row in runs:
        outcomes[row["outcome"]] = outcomes.get(row["outcome"], 0) + 1
    unchanged = [s["counterexample_unchanged"] for s in record["steps"]
                 if "counterexample_unchanged" in s]
    merged = next((r["applied"] for r in runs if r["applied"]), None)
    after = {"counterexample_unchanged": unchanged[0] if unchanged else None,
             "merge": merged}
    if detail:
        after.update({"documents_in_merged_entity": len(detail["entity_1"]["records"]),
                      "entities": detail["stats"]["entities"],
                      "facts_still_unresolved": detail["stats"]["reconciliations_by_status"]
                      .get("UNRESOLVED", 0),
                      "questions_left_in_queue": len(detail["queue"]["cases"])})
    return {"kind": "demonstration", "is_benchmark": False, "title": spec["title"],
            "what_it_is_not": spec["what_it_is_not"], "what_it_shows": spec["what_it_shows"],
            "engine": spec["engine"], "engine_basis": spec["engine_basis"],
            "model": record["model"], "adapter": record["adapter"], "scripted": record["scripted"],
            "prompt_version": (detail.get("availability") or {}).get("prompt_version"),
            "synthetic_data": record["synthetic_data"],
            "run_on": (min(inv["started_at"] for inv in stored.values())[:10] if stored
                       else time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime))),
            "command": spec["command"],
            "file": f"evaluation/results/{spec['file']}",
            "detail_file": f"evaluation/results/{spec['detail']}" if detail else None,
            "detail_captured": ("afterwards, by GET requests to the same server; no model call"
                                if detail else None),
            "budget": record["usage"]["budget"], "totals": record["usage"]["totals"],
            "outcomes": outcomes, "runs": runs, "after": after}


def _demonstration_line(demo: dict) -> str:
    """One sentence for the reader of the tables, built from the saved run."""
    outcomes = ", ".join(f"{n} {name}" for name, n in sorted(demo["outcomes"].items()))
    return (f"Not in any table here: a live demonstration, not an evaluation. {demo['model']} was "
            f"run once on the hand-written demo scenario ({demo['run_on']}, {demo['engine']}): "
            f"{demo['totals']['investigations']} investigations, {outcomes}, estimated "
            f"${demo['totals']['estimated_cost_usd']:.2f}. The scenario has no truth file and its "
            f"intended outcomes were known in advance, so this scores nothing "
            f"({demo['file']}; ENGINEERING_LOG.md, section 46).")


def _provenance(path: Path, report: dict, command: str, extra: dict | None = None) -> dict:
    return {"file": f"evaluation/results/{path.name}",
            "measured_on": time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime)),
            "command": command, "fixtures_digest": report["data"]["fixtures_sha256_16"], **(extra or {})}


def build() -> dict:
    sets = []
    for spec in SETS:
        rows: list[dict] = []
        data: dict = {}
        path = _report(spec["fixture_set"], spec["split"], CURRENT["tag"])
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
                then = f" - {ENGINES[0]['engine']}"
                row["label"] += then
                before = _arm_row("baseline-at-live-run", {"baseline": arm["baseline"]},
                                  row["provenance"])
                before["label"] += then
                rows.extend([before, row])
                live_seen = True
        for current in rows:
            if not current["label"].endswith(ENGINES[0]["engine"]):
                current["label"] += f" - {CURRENT['engine']}"
        if not live_seen:
            rows.append({"arm": "live", "kind": "not_run",
                         "label": "Selective investigation by a model",
                         "reason": "No model has been run on this set."})
        elif not any(r["kind"] == "model" and CURRENT["engine"] in r["label"] for r in rows):
            rows.append({"arm": "live-current", "kind": "not_run",
                         "label": f"Selective investigation by a model - {CURRENT['engine']}",
                         "reason": "No model evaluation of this set has been run on this "
                                   "engine version. A live demonstration ran on it "
                                   "(ENGINEERING_LOG.md, section 46), but that scores nothing."})
        order = {"deterministic": 0, "model": 1, "not_run": 2, "scripted": 3}
        rows.sort(key=lambda r: (CURRENT["engine"] in r["label"], order[r["kind"]]))
        sets.append({**spec, "cases": data.get("cases"), "records": data.get("records"), "rows": rows,
                     "engine_history": _history(spec["fixture_set"], spec["split"])})

    demonstrations = [d for d in map(_demonstration, DEMONSTRATIONS) if d]
    return {"generated_at": time.strftime("%Y-%m-%d %H:%M"),
            "disclosure": "All data is synthetic: hand-written fixture cases. Nothing here was "
                          "measured on real applications, bank documents or court records.",
            "how_to_read": [
                "Each arm starts from the same records and the same deterministic run.",
                "Only a row marked as a model run is an AI result. Scripted rows bracket the "
                "verifier and say nothing about model quality.",
                "Costs are list-price estimates, not invoices.",
                "A number belongs to the engine version named in its row. The one model "
                "evaluation used the session 3 engine and is shown only with that engine's own "
                "baseline.",
                *[_demonstration_line(d) for d in demonstrations],
            ],
            "sets": sets,
            "live_demonstrations": demonstrations}


def main() -> None:
    summary = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=1) + "\n")
    for part in summary["sets"]:
        print(part["title"])
        for row in part["rows"]:
            if row["kind"] == "not_run":
                print(f"   {row['label']:<100} not run")
            else:
                print(f"   {row['label']:<100} P {row['precision']:.3f}  R {row['recall']:.3f}  "
                      f"false merges {row['false_merge_pairs']}  [{row['provenance']['file']}]")
        print("   deterministic baseline, engine by engine:")
        for past in part["engine_history"]:
            print(f"      {past['engine']:<52} P {past['precision']:.3f}  R {past['recall']:.3f}  "
                  f"false merges {past['false_merge_pairs']}  [{past['file']}]")
    for demo in summary["live_demonstrations"]:
        print(f"{demo['title']} - NOT a benchmark - {demo['engine']}, {demo['model']}, "
              f"prompt {demo['prompt_version']}  [{demo['file']}]")
        for run in demo["runs"]:
            verifier = run["verifier"]
            checked = (f"  verifier {verifier['checks_passed']} of {verifier['checks_total']}"
                       if verifier else "")
            print(f"   {run['act']:<68} {run['outcome']:<10} ${run['estimated_cost_usd']:.4f}{checked}")
        print(f"   total ${demo['totals']['estimated_cost_usd']:.6f} of "
              f"${demo['budget']['limit_usd']:.2f}; {demo['totals']['investigations']} investigations")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
