# Resolve

An intelligence-integrity layer for fragmented business data. Given documents
from many sources, Resolve decides **which records describe the same business**,
**where they contradict each other**, and **what the canonical value is — with
the exact text that supports it — or that it cannot tell**.

> **All data is synthetic.** Every number in this repository was measured on
> machine-generated documents (`synth/generate.py`). Nothing here has been
> validated on real applications, bank documents or court records.

## Try it

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn "psycopg[binary]" pydantic rapidfuzz pytest httpx pgserver

.venv/bin/python -m pytest                          # tests, against a real PostgreSQL
.venv/bin/python -m evaluation.run --entities 2000  # generate data, run the pipeline, print measured metrics
.venv/bin/python -m synth.load --entities 500       # load synthetic data into the serving database
.venv/bin/python -m resolve.serve                   # API at http://127.0.0.1:8000  (interactive docs: /docs)
```

No PostgreSQL install is needed: an embedded PostgreSQL 16 starts automatically.
To use your own, set `RESOLVE_DATABASE_URL`.

Then:

```bash
curl -s localhost:8000/stats
curl -s 'localhost:8000/reconciliations?status=UNRESOLVED&limit=3'   # open contradictions
curl -s localhost:8000/entities/1/reconciliations                    # verdicts + evidence for one business
```

## Where to read

| if you want to understand… | read |
|---|---|
| the whole design and its weaknesses | `ARCHITECTURE.md` |
| what was built, measured, and what failed | `ENGINEERING_LOG.md` |
| what comes next | `IMPLEMENTATION_PLAN.md` |
| how records are matched | `resolve/blocking.py` → `matching.py` → `clustering.py` |
| how contradictions are decided | `resolve/reconcile.py` (one function, four steps) |
| how evidence is checked | `resolve/evidence.py` |
| every tunable number | `resolve/config.py` |

## Status

Working: ingestion, claim extraction with text spans, entity resolution, deterministic
reconciliation with abstention, evidence verification, incremental updates, HTTP API,
synthetic ground truth, evaluation.

Not built yet: AI investigation harness, React investigation UI. See the plan.
