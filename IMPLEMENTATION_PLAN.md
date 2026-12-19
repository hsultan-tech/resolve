# Resolve — Six-Hour Implementation Plan

Status legend: ✅ done · 🔜 next · ⬜ not started. Actual outcomes and measurements
are recorded in `ENGINEERING_LOG.md`, not here.

## Dependency graph

```
            ┌────────────────────────── A. Core pipeline ──────────────────────────┐
schema ─► normalize ─► extract ─► blocking ─► matching ─► clustering ─► reconcile ─► API
                          │                                                │          │
B. Generator + truth ─────┴──────────► C. Evaluation harness ◄─────────────┘          │
                                                                                      ▼
                         D. Investigation harness (needs reconcile + evidence) ─► E. React UI
```

- **A** blocks everything.
- **B** only needs the document templates that `extract` parses, so it runs in
  parallel with A once templates are agreed.
- **C** needs A + B.
- **D** needs `reconcile` + `evidence`; independent of C and E.
- **E** needs the API contract (`models.py`) frozen; independent of C and D.

## Timeline

| time | workstream | deliverable | exit test |
|---|---|---|---|
| 0:00–0:15 | — | ✅ Architecture review, three docs | docs exist |
| 0:15–1:30 | A + B | ✅ **Vertical slice**: ingest → match → reconcile → API with evidence, on a small synthetic set | `pytest` green against real PostgreSQL (65 tests) |
| 1:30–2:15 | B + C | 🔜 Generator and evaluation CLI exist (✅, pulled forward). Still to do: harder negatives, free-text notes, court records | metrics JSON produced by a command |
| 2:15–3:00 | A | ✅ Scale run to 550k records measured (pulled forward). ⬜ index review with `EXPLAIN`, trigram index for name search | measured table in the log |
| 3:00–3:45 | D | ⬜ Investigation harness, tools, verifier gate, fake-LLM tests, real-LLM run if credentials exist | hallucinated-quote test rejects |
| 3:45–5:00 | E | ⬜ React + TypeScript investigation UI: queue, entity view, evidence spans highlighted in raw text | UI drives the live API |
| 5:00–5:30 | A + C | ⬜ Threshold tuning on dev seed, report on held-out seed | both result sets logged |
| 5:30–6:00 | all | ⬜ Hardening, README, demo walkthrough, known-limitations list | full test suite green |

## Parallel workstreams (if more than one person/agent is available)

| stream | owner works in | can start at | must not touch |
|---|---|---|---|
| A. Core pipeline | `resolve/` | 0:15 | `synth/`, `web/` |
| B. Generator + truth | `synth/` | 0:15 | `resolve/` (reads templates only) |
| C. Evaluation | `evaluation/` | after slice | `resolve/` internals |
| D. Investigation | `resolve/investigate/` | after slice | `reconcile.py` rules |
| E. UI | `web/` | after `models.py` freezes | backend |

## Vertical-slice scope (what "smallest end-to-end" means here)

Included: five document types, six attributes, five blocking keys, pair scoring,
constrained clustering, the full reconciliation rule set, span + value + hash
verification, batch and incremental ingest, API with evidence, a generator with
ground truth, and an evaluation function.

Deferred: the AI harness (designed in ARCHITECTURE §6), the UI, court-record claims, cross-attribute checks (stated revenue vs bank
deposits), stable entity IDs across batch re-runs.

## Cut order if time runs short

1. UI polish (keep the queue + evidence view).
2. Real-LLM measurement (keep the harness + fake-client tests; report "not run").
3. Threshold tuning (report untuned numbers, say so).

Never cut: tests, the evidence verifier, the measured-not-claimed rule.

## Re-prioritisation after the first measurements

The measurements changed the plan in one way: most wrong values come from
businesses **split across entities** (a relocation with no shared identifier),
not from the reconciliation rules. So the investigation harness should target
`possible` match edges first and `UNRESOLVED` value conflicts second, and the
generator must gain free-text clues ("formerly located at…") before any AI
measurement is meaningful.
