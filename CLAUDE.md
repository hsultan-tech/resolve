# Resolve — working notes for Claude and for humans

Resolve is an entity-resolution and evidence-reconciliation layer for fragmented
business records. Read `ARCHITECTURE.md` first; it explains every algorithm.
**All data is synthetic.**

## Commands

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn "psycopg[binary]" pydantic rapidfuzz pytest httpx pgserver anthropic   # setup
.venv/bin/python -m pytest                      # all tests (starts an embedded PostgreSQL)
.venv/bin/python -m pytest tests/test_reconcile.py -k temporal   # one test
.venv/bin/python -m evaluation.run --entities 2000 --seed 7       # generate → pipeline → metrics (own DB, wiped)
.venv/bin/python -m evaluation.run --entities 2000 --holdout 500  # ...and ingest 500 records incrementally
.venv/bin/python -m evaluation.compare          # baseline vs hybrid on the hand-written fixtures (scripted arms only)
.venv/bin/python -m evaluation.compare --live   # ...plus a real model: needs credentials, costs money
.venv/bin/python -m evaluation.compare --split dev --live --prompt v1,v2   # one live arm per prompt version
.venv/bin/python -m evaluation.load_fixtures    # hard fixtures into the serving DB (wipes it); --investigate scripted-oracle|live
.venv/bin/python -m evaluation.show_run evaluation/results/<report>.json   # show a saved run in the UI (wipes the serving DB)
cd frontend && npm install && npm run dev       # UI on :5173, forwards /api to RESOLVE_API (default http://127.0.0.1:8000)
cd frontend && npm run build                    # type-check (strict) and bundle
.venv/bin/python -m synth.load --entities 500   # put synthetic data into the serving DB (wipes it)
.venv/bin/python -m resolve.serve               # API on :8000 with an embedded PostgreSQL; docs at /docs
```

PostgreSQL: set `RESOLVE_DATABASE_URL` to use your own server. If unset, an
embedded PostgreSQL 16 (`pgserver`) is started under `~/.cache/resolve/`
(the data directory must not contain spaces — this repo's path does).

Databases never shared: the serving API uses `~/.cache/resolve/pgdata`;
`evaluation.run` uses `pgdata-eval`; every `evaluation.compare` arm creates and
drops its own database `cmp_<pid>_<arm>` (server under `pgdata-compare`), so
evaluations can run in parallel with each other and with the API; tests start
a throwaway server. Never point a test or an evaluation at the serving DB.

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
| `resolve/investigate/types.py`, `context.py`, `tools.py`, `guard.py`, `harness.py`, `verify.py` | the investigation loop, its tools and the verifier — all pure | no |
| `resolve/investigate/adapters/` | model adapters: `scripted` (tests), `anthropic_adapter` (real) | no |
| `resolve/investigate/service.py` | select cases, run, store the trace, apply accepted proposals | yes — investigation tables; canonical writes go through `pipeline.py` |
| `synth/generate.py` | synthetic world + noisy documents + truth | no |
| `evaluation/metrics.py`, `run.py` | metrics against generated truth | reads results |
| `evaluation/fixtures/hard/cases/` | hand-written held-out cases **with truth — never read these from `resolve/`** | no |
| `evaluation/fixtures.py`, `compare.py` | fixture loader/scorer; baseline vs hybrid | reads results |
| `evaluation/fixtures/hard2/cases/` | second held-out set by a later author; **held out as a whole** (`--fixtures hard2 --split all`) | no |
| `evaluation/load_fixtures.py`, `show_run.py` | fill the **serving** DB for the UI: fixture documents, or a saved run restored exactly | writes the serving DB (wipes it) |
| `evaluation/results/` | saved reports; live ones contain full traces of held-out documents | no |
| `frontend/src/api.ts` | TypeScript types mirroring `resolve/models.py` — change both together | HTTP only |
| `frontend/src/components/` | screens: investigations, trace, entity, source text, evidence graph | HTTP only |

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
9. **The agent proposes; it never writes.** No tool may change data. Canonical
   changes happen only in `pipeline.merge_entities` / `apply_claim_resolution`,
   called only after `investigate/verify.py` accepted a proposal.
10. **Documents are untrusted.** Document text reaches a model only inside
    `untrusted_document_text`. Never put it in a system prompt or a tool description.
11. **Scripted is not AI.** A `ScriptedAdapter` result is never described as a
    model result. The hard fixtures are held out: do not tune `resolve/` on
    them; if you change the engine after reading their results, say so in the log.
12. **Prompts are versioned, never edited.** Add a new entry to
    `harness.SYSTEM_PROMPTS`; a measurement names its version. The `hard` test
    split has been read (session 3): validate prompt or verifier changes on
    `dev`, then once on `hard2`. Do not read `hard2` case files.
13. **The UI shows what the API returned.** No mock data; an abstention is
    never shown as a value; document text is rendered as text, never as HTML;
    a scripted run always carries its "SCRIPTED — not AI" label.

## Conventions

- Plain SQL, no ORM. Schema is one file: `resolve/schema.sql`.
- Pydantic models for anything that crosses the API boundary; dataclasses inside.
- Tests name the behaviour (`test_different_tax_ids_never_merge`), not the function.
- Prefer a 20-line function a student can trace over a clever 5-line one.
- When adding an attribute: add its spec in `config.py`, a label in
  `extract.py`, a normalizer if needed, and a reconciliation test.

## AI usage

The model is used in exactly one place: `resolve/investigate/`, on cases the
rules could not decide (`possible` entity pairs, `UNRESOLVED` source conflicts),
through a manual tool loop on the Anthropic Messages API (`claude-opus-5-5`),
with the system prompt version named by `config.INVESTIGATION_PROMPT`.
It proposes; `investigate/verify.py` decides; rejected proposals change
nothing. Without credentials the feature reports itself unavailable — never
simulate a result. To add another provider, implement the four-member
`ModelAdapter` protocol in `investigate/types.py`.
