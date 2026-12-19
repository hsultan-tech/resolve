# Resolve — working notes for Claude and for humans

Resolve is an entity-resolution and evidence-reconciliation layer for fragmented
business records. Read `ARCHITECTURE.md` first; it explains every algorithm.
**All data is synthetic.**

## Commands

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn "psycopg[binary]" pydantic rapidfuzz pytest httpx pgserver   # setup
.venv/bin/python -m pytest                      # all tests (starts an embedded PostgreSQL)
.venv/bin/python -m pytest tests/test_reconcile.py -k temporal   # one test
.venv/bin/python -m evaluation.run --entities 2000 --seed 7       # generate → pipeline → metrics (own DB, wiped)
.venv/bin/python -m evaluation.run --entities 2000 --holdout 500  # ...and ingest 500 records incrementally
.venv/bin/python -m synth.load --entities 500   # put synthetic data into the serving DB (wipes it)
.venv/bin/python -m resolve.serve               # API on :8000 with an embedded PostgreSQL; docs at /docs
```

PostgreSQL: set `RESOLVE_DATABASE_URL` to use your own server. If unset, an
embedded PostgreSQL 16 (`pgserver`) is started under `~/.cache/resolve/`
(the data directory must not contain spaces — this repo's path does).

## Layout

| path | role | touches DB? |
|---|---|---|
| `resolve/config.py` | every threshold, weight and authority value | no |
| `resolve/normalize.py` | names, addresses, phones, tax IDs, money, dates | no |
| `resolve/extract.py` | `raw_text` → identity fields + claims with spans | no |
| `resolve/blocking.py` | blocking keys, candidate pairs | no |
| `resolve/matching.py` | pair score with per-field breakdown | no |
| `resolve/clustering.py` | union-find with cannot-link | no |
| `resolve/reconcile.py` | claims → verdict | no |
| `resolve/evidence.py` | span / value / hash verification | no |
| `resolve/pipeline.py` | batch + incremental orchestration | **yes — all writes** |
| `resolve/queries.py` | builds API responses, re-verifies evidence on read | yes — reads only |
| `resolve/db.py` | connection, schema, embedded server | yes |
| `resolve/api.py`, `models.py` | FastAPI app and response contracts | via pipeline/queries |
| `synth/generate.py` | synthetic world + noisy documents + truth | no |
| `evaluation/` | metrics against truth | reads results |

## Rules that must not be broken

1. **Pure core.** Only `pipeline.py`, `queries.py`, `db.py` and `api.py` may
   import `psycopg` (a test enforces this). Algorithms take plain data and
   return plain data.
2. **No claim without a span.** Every claim carries `span_start`, `span_end`,
   `quote` with `raw_text[start:end] == quote`.
3. **No truth in the pipeline.** Nothing under `resolve/` may import from
   `synth/` or `evaluation/`, or read a truth file (a test enforces this).
   Thresholds are tuned on the `dev` profile only; `hard` is held out. If you
   change a rule after looking at `hard` results, re-measure on a new seed and
   say so in the log.
4. **No wall clock in decisions.** Reconciliation uses document dates only, so
   identical input gives identical output.
5. **Deterministic tie-breaks.** Any `max`/`sort` that picks a winner must have
   a total order (end with an id).
6. **Measured, not claimed.** Numbers go into `ENGINEERING_LOG.md` only when
   they were printed by a command that was actually run; include the command.
7. **Abstain explicitly.** Never coerce `UNRESOLVED` / `INSUFFICIENT_EVIDENCE`
   into a value, and never drop conflicting claims from a response.
8. **Tunables live in `config.py`.** No magic numbers in algorithm modules.

## Conventions

- Plain SQL, no ORM. Schema is one file: `resolve/schema.sql`.
- Pydantic models for anything that crosses the API boundary; dataclasses inside.
- Tests name the behaviour (`test_different_tax_ids_never_merge`), not the function.
- Prefer a 20-line function a student can trace over a clever 5-line one.
- When adding an attribute: add its spec in `config.py`, a label in
  `extract.py`, a normalizer if needed, and a reconciliation test.

## AI usage

The model is used in exactly one place: `resolve/investigate/` (phase 3), on
`UNRESOLVED` items only, through a manual tool loop on the Anthropic Messages
API (`claude-opus-5-5`). It proposes; `evidence.py` verifies; rejected verdicts
leave the item unresolved. Without credentials the feature reports itself
unavailable — never simulate a result.
