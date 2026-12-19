# Resolve frontend

A React + TypeScript view of the Resolve API. It shows what the engine and the
investigation harness **actually did**: every number, verdict, quote and trace
step on screen comes from an API call. There is no mock data in this app.
**All data in the system is synthetic.**

## Setup

```bash
# from the repository root, once
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn "psycopg[binary]" pydantic rapidfuzz pytest httpx pgserver anthropic
cd frontend && npm install          # Node 18+
```

No PostgreSQL to install: the API starts an embedded one under `~/.cache/resolve/`.

## Run the demonstration

Two processes: the API, and this dev server (which forwards `/api/*` to the API,
so the API needs no CORS setup). The demo uses its own database (`pgdata-demo`),
so nothing else is touched. Run each command from the repository root.

**Rehearsal: a SCRIPTED stand-in, no model, no cost**

```bash
.venv/bin/python -m demo.load  --pgdata ~/.cache/resolve/pgdata-demo                                    # wipes and loads the scenario
.venv/bin/python -m demo.serve --pgdata ~/.cache/resolve/pgdata-demo --adapter rule-based --port 8790   # terminal 1
cd frontend && RESOLVE_API=http://127.0.0.1:8790 npm run dev -- --port 5190                             # terminal 2
# open http://localhost:5190/
```

**Live: a real model, costs cents per run**

```bash
export ANTHROPIC_API_KEY=...                      # in the API's shell only (or `ant auth login`); never in frontend/
export RESOLVE_INVESTIGATION_BUDGET_USD=1.00      # optional: spending limit for this database (default 5.00)
.venv/bin/python -m demo.load  --pgdata ~/.cache/resolve/pgdata-demo
.venv/bin/python -m demo.serve --pgdata ~/.cache/resolve/pgdata-demo --adapter live --port 8790
cd frontend && RESOLVE_API=http://127.0.0.1:8790 npm run dev -- --port 5190
# open http://localhost:5190/
```

In live mode the top bar reads "Live model · <model id>", each proposal is attributed to that
model, and "Investigate" asks for a second click ("Confirm: call <model id> (costs money)").
In rehearsal the same places read "SCRIPTED — not AI". The browser never holds a key: it only
asks the API whether a model is configured. One full demonstration is two paid runs.

To start over, stop the API, run `demo.load` again and restart it.

## Run against any other API

```bash
.venv/bin/python -m resolve.serve --port 8000   # serving database: ~/.cache/resolve/pgdata
cd frontend && npm run dev                      # http://localhost:5173
RESOLVE_API=http://127.0.0.1:8770 npm run dev   # if the API is on another port
```

`npm run build` type-checks (`tsc`, strict) and writes a production bundle to
`dist/`; `npm run preview` serves that bundle with the same `/api` forwarding.

If the serving database is empty, put data in it first (either command wipes it):

```bash
.venv/bin/python -m synth.load --entities 500                              # generated documents
.venv/bin/python -m evaluation.load_fixtures --investigate scripted-oracle  # hand-written cases + SCRIPTED traces
```

The serving database is separate from the ones `evaluation.compare` and
`evaluation.run` use (`pgdata-compare`, `pgdata-eval`), so the UI can stay open
while an evaluation runs.

## Checks

```bash
.venv/bin/python -m pytest          # backend suite, from the repository root (starts a throwaway PostgreSQL)
cd frontend && npm run build        # strict type-check and production bundle
```

## Screens

| route | what it shows | API calls |
|---|---|---|
| `#/story` (default, also `#/demo`) | the guided investigation, for someone who has never heard of entity resolution: one canvas that changes as the case does. Two identity clusters and an unresolved link; an investigation whose stored steps light up the documents it read; an abstention that keeps both identities; a new filing that arrives and can be read with its passage marked; a proposal, the verifier's checks, and the two clusters consolidating into one verified profile with a before and after. It has its own full-screen shell | the same calls as the console below |
| `#/workspace` | the engineering console: one case on one screen. Left, the execution timeline of the selected run. Centre, the entity and evidence graph, and under it proposal → deterministic verifier → canonical record. Right, the inspector (source document with marked spans, entity facts, pair scores, verified link). With `demo.serve` it carries the three-step scenario and the counter-example; with any other API it works on the queued cases | `GET /demo/scenario` (optional), `/entities?q=`, `/entities/{id}`, `/entities/{id}/reconciliations`, `/entities/{id}/graph`, `/records/{id}`, `/investigations/*`; `POST /investigations`, `POST /records` |
| `#/investigations` | whether a model is configured; the open queue with its selection funnel; every stored run | `GET /investigations/availability`, `/investigations/queue`, `/investigations`; `POST /investigations` |
| `#/investigations/:id` | one run: adapter, model, tokens, cost, latency, and the stored event trace (model turns, tool calls with arguments and results, guard flags, the proposal, each verifier check, the outcome) | `GET /investigations/{id}`, `/investigations/{id}/events?after=seq` |
| `#/entities` | search and list | `GET /entities?q=` |
| `#/entities/:id` | facts with their verdict, candidate values, supporting and conflicting claims, the quoted span highlighted in the source document, the evidence graph | `GET /entities/{id}`, `/entities/{id}/reconciliations`, `/entities/{id}/graph`, `/records/{id}` |
| `#/evidence` | add one document and see exactly what the incremental ingest changed | `POST /records` |
| `#/measured` | evaluation: deterministic vs live hybrid on one engine, the current engine with its scripted bounds, engine history, provenance, and one scale run on generated data | static `public/measured.json` (written by `python -m evaluation.summary`) and `public/scale.json` (see below) |

### The demonstration in three steps

The guided view (`#/story`) and the console (`#/workspace`) show the same stored state; use either.
"Engineering console" in the guided view's rail and "Guided view" in the console's top bar switch between them.

1. **Run investigation**: two entities, one name, nothing ties them. The run abstains; nothing changes.
2. **Ingest filing**: `POST /records` with the document from `GET /demo/scenario`. The node joins its entity.
3. **Run investigation again**: the filing is quoted, the verifier's checks pass, the pipeline merges, and
   the graph is redrawn from the new API state (the two plates glide into one).

**Pacing in the guided view.** The scripted stand-in finishes a run in a few milliseconds, and a real
model in seconds. The guided view shows a run's stored events one at a time at reading speed
(`dwell()` in `storyModel.ts`), in their stored order, and re-reads the entities from the API only after the
last one. It never shows an outcome before that outcome's event, and it says so under the findings
("its stored steps were shown here at reading speed"). A run that was already finished when the page was
opened is shown complete, without pacing. With `prefers-reduced-motion` nothing is paced or animated.

Which step is current is derived from stored state on every load (queue, runs, each run's `case_opened`
scope, whether the filing's `external_id` is in the database). Reload the page at any point and it resumes.
A run that fails, is declined by the verifier, ends without a proposal, or stops reporting is shown as
exactly that, with a link to its trace; nothing is changed and nothing is presented as a result.

### `public/scale.json`

The candidate-reduction and throughput section of the evaluation page reads this file. It is the JSON
report of one real run, wrapped with its command, time and engine:

```bash
.venv/bin/python -m evaluation.run --entities 2000 --seed 7 --holdout 500 --out /tmp/scale_report.json
# then wrap it: {"command": "...", "measured_at": "...", "engine": "commit <sha>", "report": <that file>}
```

If the file is missing the page says so and shows no number.

## Rules this UI keeps

1. **Scripted is not AI.** A run with `scripted: true` carries a
   "SCRIPTED — not AI" label everywhere it appears. It is never called a model result.
2. **Abstentions stay abstentions.** `UNRESOLVED` and `INSUFFICIENT_EVIDENCE`
   are shown as such with "no value". The UI never promotes a candidate.
3. **Documents are untrusted.** Document text is rendered as plain text nodes
   (`SourceText.tsx`, the inspector's document sheet, and the
   `untrusted_document_text` box in the timeline). There
   is no `dangerouslySetInnerHTML` anywhere.
4. **Nothing is simulated.** Without model credentials the API answers
   `503 investigation_unavailable`; the UI shows the reason and disables the
   start button.
5. **The graph is drawn from API state only.** `SceneGraph.tsx` animates
   positions and opacity between two responses of the API; it never draws a
   merge, a link or a marker the API did not return.
6. **A number names its engine.** The evaluation page never puts the live
   model row next to a baseline from another engine version.
7. **Plain words are derived, not written in.** Every sentence, label and chip
   of the guided view comes from a stored value (`storyModel.ts` names the
   source of each): "Match / Differs / Unavailable" from the stored pair
   scores or the run's `compare_identifiers` result, "what changed" from the
   merged entity's facts, the highlighted passage from the stored citation
   offsets. A text match found by the page itself is labelled as a text match.
8. **A demonstration is not an evaluation.** `live_demonstrations` from
   `measured.json` is rendered in its own section, labelled, with usage and
   cost only: no recall, no precision, never inside a benchmark table.

## Where things are

| file | role |
|---|---|
| `src/api.ts` | every type (mirrors `resolve/models.py`) and every fetch |
| `src/hooks.ts` | `useLoad` (fetch + state), `useHashRoute` (router), `useTrace` (live polling) |
| `src/names.ts` | entity id → name labels |
| `src/App.tsx` | shell, navigation, routes, the synthetic-data footer |
| `src/components/InvestigationsPage.tsx` | queue, funnel, runs table, start button |
| `src/components/Story.tsx`, `story.css` | the guided investigation: phase derived from stored state, paced reveal of a run's events, panels (signals, findings, document, before and after), actions |
| `src/components/StoryCanvas.tsx` | its canvas: identity clusters, drawn threads, the unresolved link, tweened consolidation |
| `src/components/storyModel.ts` | pure derivations for it: events → understandable steps, scores → signals, facts → labels, literal cross-mentions |
| `src/components/LiveDemonstration.tsx` | the recorded live demonstration on the evaluation page |
| `src/components/Workspace.tsx`, `workspace.css` | the engineering console: case focus, scenario steps derived from stored state, actions, layout |
| `src/components/SceneGraph.tsx` | the entity and evidence graph: layout from data, tweened positions, source-type glyphs |
| `src/components/Inspector.tsx` | document with marked spans and claims, entity facts, pair scores, verified link |
| `src/components/Verification.tsx` | proposal → verifier checks → canonical record; `CheckList` |
| `src/components/Timeline.tsx` | the event timeline; groups each model turn with its tool results, real time offsets |
| `src/components/InvestigationDetail.tsx` | one run on its own page: metrics, verification, full timeline, cited evidence |
| `src/components/MeasuredPage.tsx`, `measured.css` | the evaluation page |
| `src/components/AddEvidence.tsx` | the ingest form and its result |
| `src/components/EntitiesPage.tsx`, `EntityDetail.tsx` | list; facts, claims, source pane |
| `src/components/SourceText.tsx` | a document with one span highlighted |
| `src/components/EvidenceGraph.tsx` | the per-entity evidence graph with value nodes, plain SVG (three fixed columns) |
| `src/components/ui.tsx` | badges, sections, formatters |
| `src/styles.css` | the design system: tokens, shell, tables, chips, the document sheet, the timeline (system fonts, no external assets) |
| `src/components/start.ts` | turns a refused start (503, 429, 409 budget, 422) into a sentence built from the API's answer |
| `screenshots/` | the guided view in each state (SCRIPTED rehearsal), the same end state as stored by a live-model run, the console and the evaluation page |

### How live traces work

The server commits each event as it happens. `useTrace` asks for the run, then
for `events?after=<last seq seen>`, and repeats every second while the run's
status is `running`. Events are appended in order and never rewritten.

### To add a new event type

Add a `case` in `SingleRow` in `Timeline.tsx`. An unknown type is still shown, as
raw JSON, so nothing the harness stores is ever hidden.

## Known limits

- Entity names in labels come from one page of `GET /entities` (500). With more
  entities, labels fall back to "entity N".
- The runs table shows the newest 200 runs; there is no pagination yet.
- Both graphs use fixed column layouts; an entity with dozens of records
  gets a tall drawing, not a clever one. The workspace graph puts the first
  rule-match cluster on the left and every other cluster on the right.
- The workspace was designed for 1280 px and wider; below 980 px the three
  panels stack.
- The guided view with a live model was checked two ways, neither of which made a new model call: the
  stored runs of the recorded live demonstration rendered from a live server, and those runs' stored
  events fed back through the page's polling path at their recorded speed. That check found and fixed
  one labelling fault the scripted stand-in cannot produce (a quote that names nothing of the other
  identity was called a connecting passage). A fresh live run in this exact build has not been watched.
- A verifier rejection cannot be produced with the rule-based stand-in; that state was checked with
  altered responses in the browser only.
- The guided view is a desktop layout (checked at 1440×900 and 1280×720). It
  follows the demo scenario when `/demo/scenario` exists, otherwise the first
  open identity question; value-conflict cases are console-only.
- No automated UI tests. `npm run build` type-checks; behaviour was checked by
  hand against a running API.
