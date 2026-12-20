# Resolve

**Evidence-backed business identity and data reconciliation.**

Underwriting a small business means reading documents that disagree. The
application gives one address, the state registry another, and a directory still
lists the old phone number. Two tax transcripts show different revenue for the
same year. Before anyone can assess risk, someone has to decide whether these
records describe one company or two, and which value to believe.

Mistakes are expensive in both directions. A wrong merge puts one company's judgments and
revenue in another company's file. A missed match hides history.

Resolve answers three questions, and shows the source text behind each answer:

1. Which records describe the same business?
2. Where do the sources contradict each other, and why?
3. What is the right value, or is the evidence not enough to say?

When the evidence is not enough, it says so and changes nothing.

![The guided investigation workspace: seven documents from five source types consolidated into one business profile, with the registry passage that connected them](frontend/screenshots/guided-live-model-verified.jpg)

*The guided workspace, showing the stored result of a live model run on
synthetic documents. The quoted filing is what allowed the two identities to
be joined.*

> **Status: a prototype, tested on synthetic data only.** It has never seen a
> real application, bank document or court record, and it is not production-ready.

## Demonstration

<!-- VIDEO LINK: replace the next line with [Watch the demonstration](https://...) -->
**Video: link to be added.**

A bicycle shop appears as two identities, at an old address and a new one.

1. The model investigates, finds nothing that ties the two together, and
   abstains. Nothing is merged.
2. A registry filing arrives that names the old address beside the new one.
3. The model investigates again, quotes the filing and proposes a match. Five
   deterministic checks pass, and the identities become one profile.

You can run the same sequence locally at no cost: see [Run it](#run-it).

## How it works

1. **Ingest and extract.** Each document is stored unchanged. Rules read its
   fields into claims, and every claim keeps the exact text span it came from.
2. **Retrieve and match.** Shared keys (tax ID, phone, premises, name words)
   select candidate pairs. A scored comparison and a set of merge guards then
   decide: match, no match, or *possible*.
3. **Reconcile.** Competing values are weighed by source authority and document
   date. Each fact ends as `RESOLVED`, `UNRESOLVED` or `INSUFFICIENT_EVIDENCE`.
4. **Investigate what is left.** Only *possible* pairs and unresolved source
   conflicts reach a model. It reads the case through typed tools, quotes
   passages and files one proposal. It has no tool that changes data.
5. **Verify.** Deterministic code checks the proposal against the stored
   documents. If any check fails, nothing changes.
6. **Publish.** The profile carries its values, history, open questions and
   sources. Quotes are checked against the stored text again on every read.

```mermaid
flowchart TD
    D["Source documents<br/>applications, registries, bank statements, tax transcripts, directories"]
    E["<b>Rules</b>: extract claims with exact text spans"]
    M["<b>Rules</b>: retrieve candidates, score pairs, apply merge guards"]
    R["<b>Rules</b>: cluster records and reconcile facts"]
    I["<b>Model</b>: investigate one case in a bounded tool loop<br/>reads and proposes, cannot write"]
    V{"<b>Rules</b>: verify<br/>the proposal"}
    P["Business profiles<br/>values, history, open questions, sources"]
    N["No change<br/>the question stays open"]

    D --> E --> M --> R
    R -- "decided by rules" --> P
    R -- "only possible pairs and<br/>unresolved source conflicts" --> I
    I -- "proposal with<br/>verbatim quotes" --> V
    I -- "abstains" --> N
    V -- "any check fails" --> N
    V -- "all checks pass: apply,<br/>recompute the entity" --> P

    classDef data fill:#f6f8fa,stroke:#8c959f,color:#1f2328
    classDef rules fill:#dff3ea,stroke:#2f8f6b,color:#10291f
    classDef model fill:#fdebc8,stroke:#c98a1b,color:#3a2705
    class D,P,N data
    class E,M,R,V rules
    class I model
```

Green steps are deterministic. The orange step is the only one that uses a model.

Each investigation is limited in turns, tool calls, tokens and time, and each
database has a spending limit. The stack is Python 3.12, FastAPI, PostgreSQL 16
(plain SQL), React and TypeScript, with the Anthropic API for investigations.

## Measured results

All figures come from synthetic data: cases written by hand, or documents made
by a generator. *Recall* is the share of true record pairs that were joined.
*Precision* is the share of joined pairs that were right. A result belongs to
the engine version it was measured on, so the first two tables must not be
compared with each other.

### Historical: the one model evaluation

Engine `d1e10ba`, 20 hand-written cases, held out at the time. One run of
`claude-opus-5-5`.

| | recall | precision | published facts wrong | cases fully correct |
|---|---|---|---|---|
| rules only | 0.544 | 1.000 | 8 of 52 | 7 of 20 |
| rules + model | 0.684 | 1.000 | 6 of 52 | 9 of 20 |

- The saved capture holds 26 of the 27 investigations; the one value-conflict
  case is missing.
- The model abstained on 14 of the 20 pairs that truly matched.
- Estimated cost at list prices: $1.90 for the captured runs, $1.95 reported
  for the whole run.
- It is a single run, so there is no estimate of variance.

### Current engine: rules only

Engine `d5fe2a9`. No model evaluation has been run on this version.

| data | recall | precision | published facts wrong |
|---|---|---|---|
| first set, 20 cases (the same as above) | 0.561 | 1.000 | 8 of 52 |
| first set, 16 development cases | 0.627 | 1.000 | 4 of 47 |
| second development set, 10 cases | 0.443 | 1.000 | 6 of 42 |
| later, harder set, 16 cases | 0.302 | 1.000 | 11 of 66 |
| 8,144 generated records | 0.966 | 1.000 | 9 of 10,589 |

- **None of these is a clean held-out result.** The 20 cases were retired after
  one was read to fix a wrong merge. The harder set has never been read, but it
  has been measured four times, with engine changes in between.
- The generator and the matcher share an author, so the last row is an upper
  bound. The hand-written sets are the better guide.
- Precision is 1.000 because the engine prefers to leave records apart. Low
  recall is the price. Earlier versions did make wrong merges; the
  [engineering log](ENGINEERING_LOG.md) records the causes and fixes.

### Live demonstrations: not benchmarks

On the current engine, `claude-opus-5-5` has run the demonstration twice: four
investigations from a terminal (estimated $0.35), two of them on a
counter-example that should stay open, and two for a video recording ($0.18).
Two ended in a verified merge and four in an abstention. The documents were
written with those outcomes in mind. These runs show that the path works end to
end and say nothing about accuracy.

The reports behind these numbers are in
[`evaluation/results/`](evaluation/results) and
[`frontend/public/scale.json`](frontend/public/scale.json).

## Run it

You need [uv](https://docs.astral.sh/uv/) and Node 18 or newer. An embedded
PostgreSQL starts by itself. Run every command from the repository root.

```bash
uv sync --extra ai                      # Python 3.12 and locked dependencies
.venv/bin/python -m pytest              # 206 tests, no model calls
(cd frontend && npm ci && npm run build)
```

**Rehearsal mode: no API key, no cost.** A scripted stand-in takes the model's
place, and every screen labels it as scripted and not AI.

```bash
# terminal 1: load the scenario into its own database, then start the API
.venv/bin/python -m demo.load  --pgdata ~/.cache/resolve/pgdata-demo
.venv/bin/python -m demo.serve --pgdata ~/.cache/resolve/pgdata-demo --adapter rule-based --port 8790

# terminal 2: the interface, at http://localhost:5190
cd frontend && RESOLVE_API=http://127.0.0.1:8790 npm run dev -- --port 5190
```

`demo.load` wipes the database it is given, so run it again to start over.

**Live mode: optional, about $0.10 per investigation.** Set
`ANTHROPIC_API_KEY` in terminal 1 only, or sign in with `ant auth login`. Load
the scenario again, then start the API with a spending limit:

```bash
RESOLVE_INVESTIGATION_BUDGET_USD=1.00 .venv/bin/python -m demo.serve \
    --pgdata ~/.cache/resolve/pgdata-demo --adapter live --port 8790
```

Without credentials the live server refuses to start. The interface asks for
confirmation before each paid run. All settings are listed in
[`.env.example`](.env.example).

## Limitations

- **No real data.** Unfamiliar document layouts are the largest known source of
  missed matches. Real documents will add more.
- **Published values can be wrong.** On the hand-written sets, between 9% and
  17% of published facts were. On generated data, most wrong values came from a
  business still split in two, where each half published its own address.
- **The model's contribution is barely measured:** one run, on an earlier engine.
- **Prompt injection is reduced, not eliminated.** The pattern check caught one
  of two planted attempts in each of two test sets. The verifier is the real
  safeguard.
- **Missing for production:** authentication, tenants, document correction and
  deletion, change notifications, a job queue and automated interface tests.

## Toward production

Resolve is designed to sit between document intake and the underwriting
decision. It makes no credit decisions. An [example client](integration) shows
the HTTP contract. A sensible order of work:

1. **Shadow mode.** Run it on past applications beside the current process,
   change nothing, and have underwriters label a sample of its matches and
   values.
2. **Measure again.** Build a fresh held-out set from those labels, then fix
   extraction first, because that is where most recall is lost.
3. **Add the missing foundations:** authentication, tenant isolation, document
   versions, change notifications and durable background jobs.
4. **Start with review.** Send open questions and proposed merges to an
   underwriter. Automate only what the labelled results support.

## Read further

| document | what it covers |
|---|---|
| [WALKTHROUGH.md](WALKTHROUGH.md) | the system in fifteen minutes, including the integration contract |
| [ARCHITECTURE.md](ARCHITECTURE.md) | the full design, its failure modes and the rejected alternatives |
| [ENGINEERING_LOG.md](ENGINEERING_LOG.md) | what was built, measured and got wrong, in order |
| [frontend/README.md](frontend/README.md) | the interface and its rules |

To read the code, start with [`matching.py`](resolve/matching.py),
[`reconcile.py`](resolve/reconcile.py) and
[`verify.py`](resolve/investigate/verify.py).
