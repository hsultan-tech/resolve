# Resolve

An intelligence-integrity layer for fragmented business data. Given documents
from many sources, Resolve decides **which records describe the same business**,
**where they contradict each other**, and **what the canonical value is — with
the exact text that supports it — or that it cannot tell**.

> **All data is synthetic.** Every number in this repository was measured on
> machine-generated documents (`synth/generate.py`) or hand-written fixture
> cases (`evaluation/fixtures/hard/`). Nothing here has been validated on real
> applications, bank documents or court records.
>
> **One live model evaluation exists** (2026-12-19, `claude-opus-5-5`, 20
> hand-written cases that were held out at the time): recall 0.544 → 0.684 with no false merge, at an
> estimated $1.90. It is one run on a small synthetic sample; see
> `ENGINEERING_LOG.md`, session 3, for what it does and does not show. Every
> other "hybrid" number comes from scripted stand-ins and is labelled as such.
>
> That run was measured on the engine at commit `d1e10ba`. The engine has
> changed since (sessions 4 and 5) and **no model evaluation has been run on the current one**.
>
> **One live demonstration exists on the current engine** (commit `d5fe2a9`,
> 2026-12-19, `claude-opus-5-5`, run by the user): four investigations on the
> hand-written demo scenario — one merge accepted by the verifier on 5 of 5
> checks, three abstentions — at an estimated $0.35. It is a demonstration,
> not a benchmark: the scenario's intended outcomes were known in advance and
> nothing is scored. See `WALKTHROUGH.md` §9 and `ENGINEERING_LOG.md` §46–47.
>
> **On a second, later-written fixture set the deterministic engine is much
> weaker**: recall 0.302, precision 1.000, 2 of 16 cases exact (scripted arms
> only, no model run).
>
> **No clean hold-out remains.** The session 4 engine wrongly merged one pair
> of businesses on the first set's test split. To find the cause, a case of
> that split was read and the extractor was changed (session 5): the merge is
> gone (precision 1.000, recall 0.561) and that split is development material
> from now on. The second set's cases are unread but it has been measured four
> times. See `WALKTHROUGH.md` §4–§8 and `ENGINEERING_LOG.md` §39–§41.

## Try it

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn "psycopg[binary]" pydantic rapidfuzz pytest httpx pgserver anthropic

.venv/bin/python -m pytest                          # tests, against a real PostgreSQL
.venv/bin/python -m evaluation.run --entities 2000  # generate data, run the pipeline, print measured metrics
.venv/bin/python -m evaluation.compare              # baseline vs hybrid on the hand-written fixtures (scripted arms; no model)
.venv/bin/python -m synth.load --entities 500       # load synthetic data into the serving database
.venv/bin/python -m evaluation.load_fixtures --investigate scripted-oracle   # ...or the hard fixtures, with scripted traces to look at
.venv/bin/python -m resolve.serve                   # API at http://127.0.0.1:8000  (interactive docs: /docs)
cd frontend && npm install && npm run dev           # UI at http://localhost:5173 (forwards /api to the API)

# the demonstration: new evidence changes an unresolved profile
.venv/bin/python -m demo.load                       # wipes the serving database, loads the scenario
.venv/bin/python -m demo.serve --adapter rule-based # SCRIPTED stand-in: no model, no cost  (--adapter live: a real model)
cd frontend && npm run dev                          # http://localhost:5173/#/demo
```

No PostgreSQL install is needed: an embedded PostgreSQL 16 starts automatically.
To use your own, set `RESOLVE_DATABASE_URL`.

Then:

```bash
curl -s localhost:8000/stats
curl -s 'localhost:8000/reconciliations?status=UNRESOLVED&limit=3'   # open contradictions
curl -s localhost:8000/entities/1/reconciliations                    # verdicts + evidence for one business
```

Investigations (the only AI feature) need Anthropic credentials. On your own
machine: `ant auth login` (browser sign-in to the Claude Console; install the
CLI with `brew install anthropics/tap/ant`), or set `ANTHROPIC_API_KEY`. Then:

```bash
.venv/bin/python -m evaluation.compare --split test --live   # calls the model: costs money
.venv/bin/python -m evaluation.compare --split dev --live --prompt v1,v2   # two prompt versions, one live arm each
.venv/bin/python -m evaluation.load_fixtures                 # documents only: then start cases from the UI
.venv/bin/python -m evaluation.show_run evaluation/results/<report>.json   # browse a saved run in the UI
curl -s localhost:8000/investigations/availability
curl -s localhost:8000/investigations/queue
curl -s -X POST localhost:8000/investigations -H 'content-type: application/json' \
     -d '{"kind": "identity", "entity_a": 1, "entity_b": 2}'
curl -s 'localhost:8000/investigations/1/events?after=0'      # poll to follow the run
curl -s localhost:8000/entities/1/graph                       # records, values, evidence edges
```

Without credentials these endpoints answer `available: false` /
`503 investigation_unavailable`; nothing is simulated.

## Where to read

| if you want to understand… | read |
|---|---|
| the system in fifteen minutes: design, measured comparison, failure modes, costs, limits | `WALKTHROUGH.md` |
| the whole design and its weaknesses | `ARCHITECTURE.md` |
| what was built, measured, and what failed | `ENGINEERING_LOG.md` |
| what comes next | `IMPLEMENTATION_PLAN.md` |
| how records are matched | `resolve/blocking.py` → `matching.py` → `clustering.py` |
| how contradictions are decided | `resolve/reconcile.py` (one function, four steps) |
| how evidence is checked | `resolve/evidence.py` |
| how the agent loop works | `resolve/investigate/harness.py` (one loop), `tools.py` |
| why an agent's proposal is accepted or refused | `resolve/investigate/verify.py` |
| how baseline and hybrid are compared | `evaluation/compare.py`, `evaluation/fixtures.py` |
| every tunable number | `resolve/config.py` |

## Status

Working and tested: ingestion, claim extraction with text spans (labelled and
unlabelled layouts), entity resolution, deterministic reconciliation with
abstention, evidence verification, incremental updates, selective investigation
harness with a deterministic verifier, investigation trace and evidence-graph
API, generated and hand-written ground truth, baseline-vs-hybrid evaluation.

Also working: a React console (`frontend/`: investigations and traces, entity
profiles with highlighted source text, evidence graph, add-evidence form,
usage and budget strip, measured-results screen, demo guide); inference
budgets, token accounting, bounded concurrency and per-request model choice;
a demonstration with a reconciliation and a counter-example that stays open
(`demo/`), runnable on its own database from the console or a terminal; an
external integration client over the HTTP API (`integration/`, see
`WALKTHROUGH.md` §10); idempotent ingestion that refuses a changed document
and serialises writers; one live model evaluation (on the session-3 engine).

Not done: any model run on the current engine, on the second set, or on
prompt v2; a second live run for variance; the demonstration with a real
model; a fresh hold-out set; authentication; automated UI tests.

Every `evaluation.compare` run uses databases of its own and prints one line
per investigation, so it can run in a second terminal while the API and UI stay up.
See `ENGINEERING_LOG.md` for measured results and failures.
