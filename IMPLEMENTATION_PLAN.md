# Resolve — Six-Hour Implementation Plan

> **Kept as history.** The timeline below is the original plan, and its status
> marks were not updated after the second session. Later sections record how the
> plan changed. For the current state read `README.md` and `WALKTHROUGH.md`.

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
| 1:30–2:15 | B + C | ✅ Generator and evaluation CLI. ✅ 36 hand-written hard fixtures (free text, court records, injections) with a dev/test split and `evaluation/compare.py` | metrics JSON produced by a command |
| 2:15–3:00 | A | ✅ Scale run to 550k records measured (pulled forward). ⬜ index review with `EXPLAIN`, trigram index for name search | measured table in the log |
| 3:00–3:45 | D | ✅ Investigation harness, 7 typed tools, verifier gate, injection guard, scripted + Anthropic adapters, API events. ⬜ **real-model run: not done, no credentials** | hallucinated-quote test rejects ✅; obeyed-injection test rejects ✅ |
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

## State after phase 2, and what is next

Done and measured: see `ENGINEERING_LOG.md`, session 2. The open question the
phase was meant to answer — does a real model add value over the deterministic
baseline — is **still open**: no credentials were available. What is known:
the verifier would allow recall 0.544 → 0.781 on held-out cases with zero false
merges, and admits at most what the adversary arm shows.

**Update, session 3 (2026-12-19).** The question is answered for one run on one
small held-out sample: the live model raised recall 0.544 → 0.684 with zero
false merges and no wrong decision in 26 investigations (~$1.90), and abstained
on 14 truly-same pairs because prompt v1 demands more than the verifier does.
Items 1, 3 (in progress) and 5 below are done; the order is now:

a. **Validate prompt v2 without touching the old test split.** On dev first
   (`evaluation.compare --split dev --live --prompt v1,v2`), then once on the
   new held-out set (`--fixtures hard2 --split all --live --prompt v1,v2`).
   Adopt v2 only if it adds recall with zero false merges on hard2.
b. Repeat the live arm (3 runs) to get a spread; one run has no error bar.
c. Item 2 (claim gate), then item 4 (extraction), each measured on hard2 or newer.
d. Candidate generation: 1 of 19 split businesses never reached the queue.

**Update after the first measurement on hard2** (scripted arms only): baseline
recall 0.284, one deterministic false merge, and an oracle ceiling of 0.379.
11 of 23 split businesses there have no candidate pair. So the order changes:
the biggest loss is now extraction and candidate generation on unseen document
styles, ahead of the prompt. Run (a) as planned because it is cheap, but expect
a small effect on hard2. Then commission a third fixture set with its own dev
portion, diagnose extraction and blocking on that dev portion only, and
re-measure on hard2 once. The false merge needs a root cause before any recall work.

Original list:

1. **Run the live arm** (`evaluation.compare --split test --live`); record
   precision, recall, false merges, abstentions, latency, tokens and estimated
   cost next to the scripted brackets. Expect it to land between baseline and
   oracle; anything outside that range is a bug.
2. **Tighten the claim gate** (the one wrong value admitted): require the cited
   source to be at least as authoritative for the attribute as the best source
   behind the rejected candidates, and route accepted claim resolutions to human
   review. Re-measure on new fixtures, not these.
3. **New held-out fixtures by a different author** before any further engine
   change; the current test split has now been looked at in aggregate.
4. Extraction: registered-agent and care-of addresses are still read as business
   addresses when they carry a business-address label.
5. React UI over `/investigations/*` and `/entities/{id}/graph`.

## State after session 4 (final delivery), and what is next

Done: structured extraction, broader candidate retrieval, four merge guards
with regression tests, budgets / accounting / concurrency / model choice,
console and demonstration, `WALKTHROUGH.md`. Measured results and the
unfavourable ones are in `ENGINEERING_LOG.md` §35.

Next, in this order:

1. ~~**The false merge on the first set's test split.**~~ Done in session 5 by
   retiring that split to development: the cause was an extraction error (a
   table about another company read as the document's own); fixed with
   regression tests on invented documents. See `ENGINEERING_LOG.md` §39–§41.
2. **Spend the live budget (≤ $5, user-run, user-approved)** — see the
   proposal at the end of the session-4 report: the demonstration with a real
   model; the current engine on the second set; prompt v1 vs v2 on dev.
3. **A fresh hold-out.** No clean one remains: the first test split is
   development material and hard2 has been measured four times. The next
   claim of generalisation needs a set nobody has read or measured.
4. Positive use of registry file numbers (an equal number as evidence, and as
   a blocking key), validated on development cases.
5. A model-based extractor behind the same span check, compared with the
   deterministic one on dev2.


## State after session 5

Done: the false merge (root cause, fix, regression tests, contamination
record); `integration/` (HTTP client and example consumer, tested over a real
socket); ingestion refuses a changed document and serialises writers; the demo
shows a reconciliation and a counter-example that stays open, runs on its own
database, and can be driven from a terminal; integration section in
`WALKTHROUGH.md`.

Next, in this order:

1. ~~Run the demonstration with a real model.~~ **Done by the user on
   2026-12-19** (four investigations, $0.35 of a $1 budget, engine `d5fe2a9`):
   one verified merge, three abstentions. A demonstration, not a benchmark
   (`ENGINEERING_LOG.md` §46–47). Repeated through the console for the product
   video (two investigations, $0.18; §48).
2. A fresh hold-out set by an independent author, then one live run of the
   current engine on it.
3. What an integrator will ask for first: authentication, a change feed,
   document versioning and retraction (`WALKTHROUGH.md` §10).
4. Tables that precede the document's own name, and tables without a name
   column (`ENGINEERING_LOG.md` §45, item 38).
