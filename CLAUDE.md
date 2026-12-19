# Resolve — working notes for Claude and for humans

Resolve is an entity-resolution and evidence-reconciliation layer for fragmented
business records. Read `WALKTHROUGH.md` (15 minutes), then `ARCHITECTURE.md`; it explains every algorithm.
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
.venv/bin/python -m evaluation.compare --fixtures dev2 --split all   # the second DEVELOPMENT set (may be read)
.venv/bin/python -m evaluation.summary          # saved reports -> frontend/public/measured.json (aggregates only)
.venv/bin/python -m demo.load                   # the three-act demonstration into the serving DB (wipes it)
.venv/bin/python -m demo.load --pgdata ~/.cache/resolve/pgdata-demo   # ...or into its own PostgreSQL (use this for recordings)
.venv/bin/python -m demo.serve --adapter rule-based   # API for rehearsal: SCRIPTED stand-in, no model, no cost
.venv/bin/python -m demo.serve --adapter live   # API for recording: a real model; needs credentials, costs cents
.venv/bin/python -m demo.serve --pgdata ~/.cache/resolve/pgdata-demo --adapter rule-based --port 8790   # isolated rehearsal
.venv/bin/python -m demo.acts --base-url http://127.0.0.1:8790   # the acts from a terminal over HTTP; --confirm-live for a real model
.venv/bin/python -m integration.onboarding_service --base-url http://127.0.0.1:8790   # an external client; --investigate may cost money on a live server
cd frontend && npm install && npm run dev       # UI on :5173, forwards /api to RESOLVE_API (default http://127.0.0.1:8000)
cd frontend && npm run build                    # type-check (strict) and bundle
.venv/bin/python -m synth.load --entities 500   # put synthetic data into the serving DB (wipes it)
.venv/bin/python -m resolve.serve               # API on :8000 with an embedded PostgreSQL; docs at /docs
```

PostgreSQL: set `RESOLVE_DATABASE_URL` to use your own server. If unset, an
embedded PostgreSQL 16 (`pgserver`) is started under `~/.cache/resolve/`
(the data directory must not contain spaces — this repo's path does).

Databases never shared: the serving API uses `~/.cache/resolve/pgdata`; the
demo, when given `--pgdata`, its own directory (`pgdata-demo`);
`evaluation.run` uses `pgdata-eval` (one database: never run two at once); every `evaluation.compare` arm creates and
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
| `evaluation/fixtures/hard/cases/` | first hand-written set **with truth — never read these from `resolve/`**. Both splits are development material now (the test split was retired in session 5) | no |
| `evaluation/fixtures.py`, `compare.py` | fixture loader/scorer; baseline vs hybrid | reads results |
| `evaluation/fixtures/hard2/cases/` | second held-out set by a later author; **held out as a whole** (`--fixtures hard2 --split all`) | no |
| `evaluation/fixtures/dev2/cases/` | second **development** set (10 cases, varied layouts): read it, tune on it | no |
| `evaluation/summary.py` | saved reports → `frontend/public/measured.json`; aggregates and provenance only; `ENGINES` maps each report to its engine version; `DEMONSTRATIONS` lists live demo runs, kept apart from the evaluation sets | no |
| `demo/` | hand-written demo scenario (a reconciliation and a counter-example that must stay open), loader, server, terminal runner (`acts.py`), and a rule-based SCRIPTED stand-in; not an evaluation; `resolve/` must not import it | writes the serving DB, or its own with `--pgdata` (wipes it) |
| `video/` | records and assembles the product video from the running app; output in `out/` (not in Git); see `video/README.md` | HTTP only |
| `integration/` | an external system's view: a standard-library HTTP client and an example consumer service. **Imports nothing from `resolve/`** | HTTP only |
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
    model result. If you change the engine after reading an evaluation's
    results, say so in the log, with what was read.
12. **Prompts are versioned, never edited.** Add a new entry to
    `harness.SYSTEM_PROMPTS`; a measurement names its version. **Nothing is a
    clean hold-out any more.** The `hard` test split was read twice (traces in
    session 3; a case file in session 5, followed by an extractor change): it
    is development material, and its numbers must not be called held-out.
    `hard2` is the only set whose case files are unread — **do not read them** —
    and it has been measured four times in aggregate. A new claim of
    generalisation needs a new set.
13. **The UI shows what the API returned.** No mock data; an abstention is
    never shown as a value; document text is rendered as text, never as HTML;
    a scripted run always carries its "SCRIPTED — not AI" label.
14. **Guards demote, they never merge.** A merge guard in `matching.py` may
    turn a match into `possible`; nothing but the score may create a match,
    and nothing but `verify.py` may accept an investigated merge. Never loosen
    the verifier to gain recall. Every guard has a regression test built from
    invented documents.
15. **No paid call without the user.** Tests and development use scripted or
    stand-in adapters. Live runs are started by the user, under
    `config.INVESTIGATION_BUDGET_USD`. Keys stay in the server's environment:
    never in Git, never in `frontend/`.
16. **A number names its engine.** The live result (recall 0.544 → 0.684)
    was measured on commit `d1e10ba`. Do not put it next to a baseline from a
    later engine. Saved reports carry an engine tag in their file name
    (`_scripted` = `d1e10ba`, `_s4b` = `890132b`, `_s5` = `d5fe2a9`);
    a new engine gets a new tag and a new entry in `summary.ENGINES`. hard2 has
    been measured four times in aggregate; a fifth look after an engine change
    must be disclosed the same way. **A live demonstration is not an
    evaluation.** `demo_live_*.json` (four investigations on `d5fe2a9`, one
    hand-written scenario, nothing scored) lives under `live_demonstrations`
    in the summary: never quote it as recall or precision, never put it in a
    benchmark table, and never call it a model evaluation of the current engine.
    The same holds for `demo_video_*.json` (two investigations, the product video).
17. **Stored documents are immutable; one writer at a time.** The same
    `(source_system, external_id)` with other text is refused (409), because
    evidence spans point into the stored text. Every function that changes
    canonical data takes `pipeline._one_writer` first.

## Conventions

- Plain SQL, no ORM. Schema is one file: `resolve/schema.sql`.
- Pydantic models for anything that crosses the API boundary; dataclasses inside.
- Tests name the behaviour (`test_different_tax_ids_never_merge`), not the function.
- Prefer a 20-line function a student can trace over a clever 5-line one.
- When adding an attribute: add its spec in `config.py`, a label in
  `extract.py`, a normalizer if needed, and a reconciliation test.
- When a document layout is not read: add it to `fields()` in `extract.py`
  with a test in `tests/test_normalize_extract.py` that also shows what must
  NOT be taken. Develop on `dev2` / the `hard` dev split.

## AI usage

The model is used in exactly one place: `resolve/investigate/`, on cases the
rules could not decide (`possible` entity pairs, `UNRESOLVED` source conflicts),
through a manual tool loop on the Anthropic Messages API (`claude-opus-5-5`),
with the system prompt version named by `config.INVESTIGATION_PROMPT`.
It proposes; `investigate/verify.py` decides; rejected proposals change
nothing. Limits: per run (turns, tool calls, tokens, timeout), per database
(`INVESTIGATION_BUDGET_USD`, 409 when used up), at once
(`INVESTIGATION_MAX_CONCURRENT`, 429). Model: `RESOLVE_INVESTIGATION_MODEL`
or `model` per request, from `config.MODEL_PRICES_PER_MTOK` only. Without credentials the feature reports itself unavailable — never
simulate a result. To add another provider, implement the four-member
`ModelAdapter` protocol in `investigate/types.py`.
