# Resolve

**Evidence-backed business intelligence.** Resolve takes documents about
businesses from many sources and answers three questions:

1. Which records describe the same business?
2. Where do the sources contradict each other?
3. What is the right value, with the exact text that supports it, or is it undecided?

When the evidence is not enough, Resolve says so and changes nothing.

![One business, verified: the guided view after a live investigation](frontend/screenshots/guided-live-model-verified.jpg)

> **This is a prototype, and all data is synthetic.** Every number here was
> measured on machine-generated documents (`synth/`) or hand-written cases
> (`evaluation/fixtures/`). Nothing has been validated on real applications,
> bank documents or court records.

## The demonstration

A bicycle shop has six records under one name and two addresses. Nothing
connects them, so Resolve keeps two identities.

1. A live model investigates, finds no link, and abstains. Nothing is merged.
2. A registry filing arrives that names the old address beside the new one.
3. The model investigates again, quotes the filing, and proposes a match.
4. Fixed rules, with no model involved, check the proposal. All five pass, and
   the two identities become one profile with its history and sources.

There is a 92-second silent video of this (`resolve-demo.mp4`). It is delivered
separately and is not stored in Git. `video/` holds the scripts that recorded
and assembled it from the running application.

## How it works

```
documents ─► extract ─► match records ─► reconcile facts ─► API ─► console
             fields      same business?   RESOLVED / UNRESOLVED /
             + exact     yes / no /       INSUFFICIENT_EVIDENCE
             text spans  possible
                             │ only what the rules could not decide
                             ▼
                    investigation: a model reads the records,
                    quotes passages and PROPOSES
                             │
                             ▼
                    verifier: deterministic rules DECIDE ─► apply, or change nothing
```

- **The rules do most of the work.** Matching and reconciliation are
  deterministic: the same input gives the same output.
- **The model is used in one place**, on cases the rules left open. It can read
  and propose. It has no tool that changes data.
- **Every published value points to its source text**, and the quote is checked
  against the stored document each time it is read.
- **Spending is capped** per database, and the interface asks for a second click
  before a paid run.

The stack is Python 3.12, FastAPI and PostgreSQL 16 (plain SQL), with React and
TypeScript for the interface. The model is called through the Anthropic API.

## Set up

You need [uv](https://docs.astral.sh/uv/), Node 18 or newer, and nothing else:
an embedded PostgreSQL starts by itself. To use your own server, set
`RESOLVE_DATABASE_URL`.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn "psycopg[binary]" pydantic rapidfuzz pytest httpx pgserver anthropic
.venv/bin/python -m pytest              # 206 tests, against a real PostgreSQL
cd frontend && npm install && npm run build
```

## Run the demonstration

**Rehearsal: no model, no cost.** A scripted stand-in takes the model's place
and is labelled "SCRIPTED — not AI" on every screen. From the repository root:

```bash
.venv/bin/python -m demo.load  --pgdata ~/.cache/resolve/pgdata-demo     # wipes only this demo database
.venv/bin/python -m demo.serve --pgdata ~/.cache/resolve/pgdata-demo --adapter rule-based --port 8790
# in a second terminal
cd frontend && RESOLVE_API=http://127.0.0.1:8790 npm run dev -- --port 5190   # open http://localhost:5190/
```

**Live: a real model, about $0.10 per investigation.** Sign in with
`ant auth login` or set `ANTHROPIC_API_KEY` in the API's terminal only, then
start the API with a spending limit:

```bash
.venv/bin/python -m demo.load --pgdata ~/.cache/resolve/pgdata-demo
RESOLVE_INVESTIGATION_BUDGET_USD=1.00 .venv/bin/python -m demo.serve \
    --pgdata ~/.cache/resolve/pgdata-demo --adapter live --port 8790
```

Without credentials the live server refuses to start. Nothing is simulated.

**Other things to run**

```bash
.venv/bin/python -m synth.load --entities 500       # synthetic data into the serving database (wipes it)
.venv/bin/python -m resolve.serve                   # API on :8000, interactive docs at /docs
.venv/bin/python -m evaluation.run --entities 2000  # generate data, run the pipeline, print metrics
.venv/bin/python -m evaluation.compare              # rules vs rules + investigation (scripted, no model)
```

## What has been measured

A number belongs to the engine version it was measured on. Do not compare rows
from different engines. *Recall* is the share of true record pairs that were
found; *precision* is the share of merged pairs that were right.

| what ran | engine | data | recall | precision |
|---|---|---|---|---|
| rules only | `d1e10ba` (earlier) | 20 hand-written cases | 0.544 | 1.000 |
| **rules + live model** (`claude-opus-5-5`, one run, about $1.90) | `d1e10ba` (earlier) | the same 20 cases | **0.684** | 1.000 |
| rules only | `d5fe2a9` (current) | the same 20 cases, now development material | 0.561 | 1.000 |
| rules only | `d5fe2a9` (current) | 16 harder cases, written later | 0.302 | 1.000 |
| rules only | `d5fe2a9` (current) | 8,144 generated records | 0.966 | 1.000 |

The engine in `resolve/` has not changed since `d5fe2a9`; later commits are
interface, documentation and video work.

Two live demonstrations have also run on the current engine, on 2026-12-19:
four investigations from a terminal (about $0.35), and the two in the video
(about $0.18). They show the path working with a real model. They are not
benchmarks: the scenario was written with its outcomes in mind, and nothing is
scored.

## Known limitations

- **No real data.** See the note at the top.
- **The current engine has no model benchmark.** The one model evaluation is a
  single run on an earlier engine, so its variance is unknown.
- **No clean test set remains.** Cases from the first set were read to fix a
  wrong merge. The second set is unread, but has been measured four times.
- **Recall drops sharply on harder cases** (0.302 above). Resolve leaves
  records apart rather than merge them wrongly, and unusual layouts are missed.
- **Wrong merges have happened.** Earlier engines made a few on the hand-written
  cases; the causes and fixes are in `ENGINEERING_LOG.md` §34 and §39. The
  current engine made none on the data above, which does not prove it never will.
- **Not production-ready.** There is no authentication, no change feed, no
  document retraction and no automated interface test. Documents reach the
  model as untrusted text, but prompt injection is reduced, not eliminated.

## Where to read

| to understand | read |
|---|---|
| the system in fifteen minutes | `WALKTHROUGH.md` |
| the full design and its weaknesses | `ARCHITECTURE.md` |
| what was built, measured and what failed | `ENGINEERING_LOG.md` |
| how another system uses the API | `WALKTHROUGH.md` §10, `integration/` |
| how records are matched | `resolve/blocking.py` → `matching.py` → `clustering.py` |
| how contradictions are decided | `resolve/reconcile.py` |
| the investigation loop, and what may be accepted | `resolve/investigate/harness.py`, `verify.py` |
| every tunable number | `resolve/config.py` |
| the interface | `frontend/README.md` |
| how the video was made | `video/README.md` |
