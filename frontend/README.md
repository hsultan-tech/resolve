# Resolve frontend

A React + TypeScript view of the Resolve API. It shows what the engine and the
investigation harness **actually did**: every number, verdict, quote and trace
step on screen comes from an API call. There is no mock data in this app.
**All data in the system is synthetic.**

## Run it

Two processes: the API, and this dev server (which forwards `/api/*` to the API,
so the API needs no CORS setup).

```bash
# 1. the API (from the repository root) — embedded PostgreSQL under ~/.cache/resolve/pgdata
.venv/bin/python -m resolve.serve --port 8000

# 2. this app (Node 18+)
cd frontend
npm install
npm run dev                                    # http://localhost:5173
RESOLVE_API=http://127.0.0.1:8770 npm run dev  # if the API is on another port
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

## Screens

| route | what it shows | API calls |
|---|---|---|
| `#/investigations` | whether a model is configured; the open queue with its selection funnel; every stored run | `GET /investigations/availability`, `/investigations/queue`, `/investigations`; `POST /investigations` |
| `#/investigations/:id` | one run: adapter, model, tokens, cost, latency, and the stored event trace (model turns, tool calls with arguments and results, guard flags, the proposal, each verifier check, the outcome) | `GET /investigations/{id}`, `/investigations/{id}/events?after=seq` |
| `#/entities` | search and list | `GET /entities?q=` |
| `#/entities/:id` | facts with their verdict, candidate values, supporting and conflicting claims, the quoted span highlighted in the source document, the evidence graph | `GET /entities/{id}`, `/entities/{id}/reconciliations`, `/entities/{id}/graph`, `/records/{id}` |

## Rules this UI keeps

1. **Scripted is not AI.** A run with `scripted: true` carries a
   "SCRIPTED — not AI" label everywhere it appears. It is never called a model result.
2. **Abstentions stay abstentions.** `UNRESOLVED` and `INSUFFICIENT_EVIDENCE`
   are shown as such with "no value published". The UI never promotes a candidate.
3. **Documents are untrusted.** Document text is rendered as plain text nodes
   (`SourceText.tsx`, and the `untrusted_document_text` box in the trace). There
   is no `dangerouslySetInnerHTML` anywhere.
4. **Nothing is simulated.** Without model credentials the API answers
   `503 investigation_unavailable`; the UI shows the reason and disables the
   start button.

## Where things are

| file | role |
|---|---|
| `src/api.ts` | every type (mirrors `resolve/models.py`) and every fetch |
| `src/hooks.ts` | `useLoad` (fetch + state), `useHashRoute` (router), `useTrace` (live polling) |
| `src/names.ts` | entity id → name labels |
| `src/App.tsx` | shell, navigation, routes, the synthetic-data footer |
| `src/components/InvestigationsPage.tsx` | queue, funnel, runs table, start button |
| `src/components/InvestigationDetail.tsx` | run header, metrics, cited evidence |
| `src/components/Trace.tsx` | the event timeline; groups each model turn with its tool results |
| `src/components/EntitiesPage.tsx`, `EntityDetail.tsx` | list; facts, claims, source pane |
| `src/components/SourceText.tsx` | a document with one span highlighted |
| `src/components/EvidenceGraph.tsx` | the evidence graph in plain SVG (three fixed columns) |
| `src/components/ui.tsx` | badges, sections, formatters |
| `src/styles.css` | all styling (system fonts, no external assets) |

### How live traces work

The server commits each event as it happens. `useTrace` asks for the run, then
for `events?after=<last seq seen>`, and repeats every second while the run's
status is `running`. Events are appended in order and never rewritten.

### To add a new event type

Add a `case` in `SingleBlock` in `Trace.tsx`. An unknown type is still shown, as
raw JSON, so nothing the harness stores is ever hidden.

## Known limits

- Entity names in labels come from one page of `GET /entities` (500). With more
  entities, labels fall back to "entity N".
- The runs table shows the newest 200 runs; there is no pagination yet.
- The graph layout is three fixed columns; an entity with dozens of records
  gets a tall drawing, not a clever one.
- No automated UI tests. `npm run build` type-checks; behaviour was checked by
  hand against a running API.
