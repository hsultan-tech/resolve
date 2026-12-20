# Resolve — engineering walkthrough

A fifteen-minute read for someone who has to explain, run or change this
system. Details and derivations are in `ARCHITECTURE.md`; every number below
was printed by a command recorded in `ENGINEERING_LOG.md`.

> **All data is synthetic** — generated documents (`synth/`) and hand-written
> fixture cases (`evaluation/fixtures/`). Nothing here has been validated on
> real applications, registry extracts, bank or court records.

## 1. What it is

A layer that takes documents about businesses from many sources and answers
three questions, each with the text that supports the answer:

1. Which records describe the same business?
2. Where do they contradict each other?
3. What is the canonical value — or is it honestly undecided?

It is infrastructure, not an underwriting product: it publishes entities,
facts, verdicts and evidence over an HTTP API and decides nothing about credit.

## 2. Architecture in one picture

```
documents ──► extract ──► blocking ──► pair score ──► constrained ──► reconcile ──► API ──► console
 (untrusted)   fields      keys in      + guards       union-find     claims →
               + spans     an index     match /        ≤1 tax id,     RESOLVED /
                                        possible /     ≤1 registration UNRESOLVED /
                                        non-match                      INSUFFICIENT

                              possible pairs, UNRESOLVED conflicts
                                             │
                                             ▼
                        investigation loop (model proposes, cites quotes)
                                             │  proposal
                                             ▼
                         verifier (deterministic) ── rejected ──► nothing changes
                                             │ accepted
                                             ▼
                         pipeline.merge_entities / apply_claim_resolution
```

- **Pure core.** Algorithms take plain data and return plain data. Only
  `pipeline.py`, `queries.py`, `db.py`, `api.py` touch PostgreSQL.
- **One writer.** Every canonical change goes through `pipeline.py`.
- **The model is used in exactly one place**, on cases the rules left open,
  and it can only propose.

Stack: Python 3.12, FastAPI, PostgreSQL 16 (plain SQL, one schema file),
Pydantic, rapidfuzz, pytest; React + TypeScript console. No queue, no vector
store, no agent framework, no ORM.

## 3. The algorithms, in the order data meets them

| step | file | idea | why this and not something bigger |
|---|---|---|---|
| Extraction | `extract.py` | Read the document as (label, value) fields in whatever layout — colon, dot leaders, pipes, columns, header rows — then interpret labels by a per-source table and a general vocabulary. Every claim keeps `span_start/end` with `raw_text[start:end] == quote`. | A claim you cannot point at is not evidence. No model: it must be deterministic and free. |
| Blocking | `blocking.py` | Each record emits keys (tax id, phone, name prefix + zip, premises, sorted name, each distinctive name word). Only records sharing a key are compared. | 29 million possible pairs become 13 thousand candidates on 7,600 records. |
| Pair score | `matching.py` | Additive, Fellegi–Sunter style: each field votes for, against, or abstains when missing. `≥ 7` match, `≥ 3` possible. The per-field votes are stored with the edge. | Every merge can be explained field by field. |
| Merge guards | `matching.py`, `config.py` | What agreement may not do alone: no anchor; identifier shared by look-alike companies; conflicting legal form; conflicting registration. Each demotes a match to *possible*. | The observed false merges were all "same phone/address, similar name, different legal entity". |
| Clustering | `clustering.py` | Union-find, strongest edge first, refusing any union that would put two tax ids or two registrations in one cluster. | Transitive closure alone fuses companies through one bad link. |
| Reconciliation | `reconcile.py` | Per attribute: authority of the source × recency (document dates only), a margin to win, a taxonomy of contradictions. Three verdicts; abstentions are never coerced. | Same input, same output, no wall clock. |
| Investigation | `investigate/` | A bounded tool loop: seven typed tools (five that read or check, two that file a proposal) and one proposal per run. Document text reaches the model only as `untrusted_document_text`; an injection guard flags instruction-like text. | Small enough to read in one sitting; provider-independent through a four-member adapter protocol. |
| Verification | `investigate/verify.py` | A merge needs: a verbatim quote, no tax-id conflict, compatible names, a quote on one side that contains the other side's address/phone/tax id, from a source trusted for relationships. | The model supplies judgment, the verifier supplies grounding. Neither is sufficient alone. |

## 4. Traditional reconciliation vs. selective AI investigation — measured

One real-model evaluation exists. It ran on the engine at commit `d1e10ba`
(session 3), on the first fixture set's test split, which was held out at the
time: 20 hand-written cases, 97 records, `claude-opus-5-5`, prompt v1.

| | deterministic only | + selective investigation (model) |
|---|---|---|
| pairwise precision | 1.000 | 1.000 |
| pairwise recall | 0.544 | **0.684** |
| false-merge record pairs | 0 | 0 |
| businesses split over several entities | 19 | 15 |
| cases fully correct | 7 of 20 | 9 of 20 (2 fixed, 0 broken) |
| facts correct / wrong | 44 / 8 | 46 / 6 |
| model calls | 0 | 26 investigations, 90 turns, 224 tool calls |
| tokens in / out | 0 | 337,252 / 27,590 |
| estimated cost | $0 | $1.90 for the 26 captured runs ($1.95 reported for the whole arm) |
| latency per investigation | — | p50 13.5 s, p95 21.2 s |

How the 26 investigations went: 20 pairs were truly the same business — the
model proposed 6 merges (all accepted, all correct) and **abstained on 14**;
6 pairs were truly different — 6 correct "distinct" rulings. Wrong proposals:
0. Verifier rejections: 0.

What it shows, and what it does not:

- **Selectivity works.** The model saw 26 questions, not 97 documents; about
  7 cents per question.
- **The gain is real but partial**: +0.14 recall at no precision cost, on one
  run of one small synthetic set. No confidence interval can be given.
- **The model is more cautious than the verifier.** A scripted oracle (not AI)
  shows the verifier would have accepted 13 of the 20 true merges; the model
  offered 6. Prompt v2, which states the verifier's actual rule, exists and is
  unmeasured.
- **Upstream limits dominate on new material.** On the second, later-written
  set the deterministic engine reaches recall 0.302 and even a perfect
  proposer through the verifier reaches 0.517. No model has been run there.

This is the only model **evaluation**. A real model has also been run once on
the hand-written demonstration (§9), on the current engine; that run scores
nothing and does not belong in the table below.

**A number belongs to an engine version.** The model ran on the session 3
engine only; do not put 0.684 next to a baseline from another row.
Deterministic engine, scripted arms only (no model called), precision /
recall / false-merge pairs, and the scripted-oracle recall ceiling (NOT AI):

| set | session 3 `d1e10ba` | session 4 `890132b` | session 5 (current) | oracle ceiling, current |
|---|---|---|---|---|
| dev2 (development, 10 cases) | — | 1.000 / 0.443 / 0 | 1.000 / 0.443 / 0 | 0.671 |
| first set, dev split (16) | — | 1.000 / 0.627 / 0 | 1.000 / 0.627 / 0 | 0.925 |
| first set, test split (20) | 1.000 / 0.544 / 0 | 0.969 / 0.544 / **2** | 1.000 / 0.561 / 0 | 0.781 |
| second set, unread (16) | 0.971 / 0.284 / 1 | 1.000 / 0.293 / 0 | 1.000 / 0.302 / 0 | 0.517 |
| generated, 2,000 businesses | — | 1.000 / 0.966 / 0 | 1.000 / 0.966 / 0 | — |

**What is still held out, honestly.** The first set's test split is not: its
live traces were read in session 3, and in session 5 one of its cases was
opened to diagnose the session 4 false merge, and the extractor was changed
because of it. Its session 5 row is a development result. The second set's
cases have never been read, but it has been measured in aggregate four times
with an engine change between each. Nothing in this repository is a clean
hold-out for the current engine.

## 5. Failure modes we know, and what happens

| failure | what the system does | status |
|---|---|---|
| Two legal entities share phone, address and most of a name | Guards demote the merge to *possible*; clustering refuses two tax ids / two registrations | No false merge on any set with the current engine |
| A document lists *another* company's identifiers (a table of affiliates) | A table row that names a different business is not read as the document's own; a labelled tax id is dropped when a different one is stated before it | This caused the one false merge of session 4 (the record took the affiliate's tax id). Fixed in session 5 after reading that test case; regression tests on invented documents. A foreign table that comes *before* the document names its subject is still misread |
| The same document id arrives again with different text | 409 `document_conflict`; the stored text and every span stay as they were | Tested over HTTP |
| Many clients write at the same moment | One writer at a time (a PostgreSQL advisory lock per write transaction) | Tested: 30 simultaneous requests for 5 documents store 5 records |
| A document layout the extractor has not seen | Fields are missed; the record stays alone; facts become INSUFFICIENT_EVIDENCE rather than wrong | Much improved (dev2 recall 0.157 → 0.443), still the largest recall loss |
| Free prose ("we moved to…") | Not extracted; left for investigation | By design |
| A document tells the model what to do | Text is wrapped as untrusted; a flagged document cannot be cited | **The guard flags 1 of 2 planted injections on each set.** The unflagged document stays citable, and on both sets a scripted arm's verified, applied proposal cited it. No false merge resulted (the verifier checks the quote against the other side's identifiers, not the document's instructions), but the guard alone is not a defence |
| The model proposes a wrong merge | Verifier rejects; nothing changes | Scripted adversary: 0 false merges added on every set |
| The model, or its API, fails mid-run | Run recorded as failed, charged for completed turns, not retried in the same queue run; queue stops after 3 consecutive failures | Tested with stand-ins |
| The API process dies during a run | The run is closed as `interrupted` at next start | Tested |
| Spend runs away | Per-run token limit; per-database dollar budget (409); at most 2 runs at once (429) | Tested with stand-ins, not against the paid API |

## 6. Tradeoffs we chose

- **Precision before recall.** Every guard costs recall somewhere it was not
  needed: first dev split 0.657 → 0.627, generated data 0.969 → 0.966.
- **A strict verifier.** It refuses true merges that lack a cross-reference
  in an authoritative source. That caps what any model can add (0.517 on the
  second set) and is why no false merge has ever come from an investigation.
- **Regex and vocabulary instead of a model for extraction.** Free, fast,
  deterministic, explainable — and brittle against new layouts. A model-based
  extractor would generalise better and would need the same span check.
- **Synchronous background tasks instead of a job queue.** Fine for a
  console and a demo; a run dies with the process (and is then closed).
- **Estimated cost, list prices.** An upper bound; cache discounts ignored.
- **One database budget, not per user.** There are no users yet.
- **One writer at a time.** Simple and always consistent; a ceiling on
  incremental ingest throughput that has not been measured.
- **Documents are immutable.** A correction is a new document with a new id;
  the old one keeps counting until someone removes it by hand.

## 7. Infrastructure and cost

| | measured |
|---|---|
| Deterministic pipeline | ~7,600 records resolved in 0.47 s; 550,000 records ingested at ≈ 8,900 records/s (session 1) |
| Incremental ingest | p50 11.0 ms, p95 12.4 ms over 500 records in the saved run (`frontend/public/scale.json`). Earlier runs of the same engine printed p50 2.4–3.3 ms; that figure no longer reproduces, and the cause is not known (`ENGINEERING_LOG.md` §50) |
| Storage | one PostgreSQL database; embedded for development |
| Model | only on open questions: ≈ $0.07 and ≈ 14 s per investigation with `claude-opus-5-5` at medium effort |
| Limits | 8 turns, 20 tool calls, 80,000 tokens, 180 s per run; $5.00 per database; 2 runs at once |
| Model choice | `RESOLVE_INVESTIGATION_MODEL` or per request; `claude-sonnet-5-5` and `claude-haiku-5-5` are on the price list and unmeasured |

A deployment needs: one API process, one PostgreSQL, one API key held by the
server. Keys never reach Git or the browser; without one the feature reports
itself unavailable.

## 8. Limitations

1. Synthetic data only. Real documents will break the extractor in new ways.
2. Small evaluation sets (10–20 cases each); one live run; no variance estimate.
3. No clean hold-out remains for the current engine (§4): the first test
   split was read; the second set has been measured four times.
4. No model evaluation has run on the current engine, on the second set, or
   on prompt v2. The only live run on the current engine is the demonstration
   (§9): four investigations, one run, intended outcomes known in advance,
   nothing scored.
5. Cost and cache accounting have been recorded on real calls once (the
   demonstration, $0.35 under a $1 budget), as list-price estimates, not
   checked against an invoice. The budget, concurrency and model-selection
   refusals are tested with stand-ins only.
6. Extraction is rules: a foreign table placed before the document's own name,
   or without a name column, is still read as the document's own; free prose
   is not read at all.
7. No authentication, no multi-tenancy, no job queue, no migrations tool, no
   document versioning or deletion; one writer at a time.
8. US-style names, addresses, phones and tax ids only.

## 9. The demonstration

Hand-written synthetic documents (`demo/scenario.py`); not part of any
evaluation. It shows a successful reconciliation and two legitimate
abstentions.

1. **Act 1 — an honest gap.** One business, two record sets (old address with
   a tax id; new address without). Investigate: the run abstains — a matching
   name is not enough — and the trace shows every tool call.
2. **Act 2 — new evidence.** A registry change-of-office filing goes in through
   `POST /records`. Only the entity it joins is recomputed; the question
   re-opens because its fingerprint changed.
3. **Act 3 — resolution with a trail.** Investigate again: the filing's line
   naming the old address is cited, five verifier checks pass, the entities
   merge. The entity now has 7 records, the address is a temporal update, a
   formerly insufficient fact is resolved; "Show in source" highlights the quote.
4. **Counter-example — questions that stay open.** A sailmaker with a
   look-alike listing in another town, and two tax transcripts that give
   different receipts for one year. No document decides either. The
   investigations abstain, the value stays `UNRESOLVED` with both figures
   shown, and nothing changes. For the value conflict the verifier also
   requires *new* evidence, so a proposal that merely picks a figure cannot
   be applied.

**Rehearsal — a scripted stand-in, no model, no cost.** Its own database and
ports, so a running API (8000) and console (5173) are not touched:

```bash
.venv/bin/python -m demo.load  --pgdata ~/.cache/resolve/pgdata-demo            # wipes only this demo database
.venv/bin/python -m demo.serve --pgdata ~/.cache/resolve/pgdata-demo --adapter rule-based --port 8790
.venv/bin/python -m demo.acts  --base-url http://127.0.0.1:8790                 # all acts from a terminal, over HTTP
cd frontend && RESOLVE_API=http://127.0.0.1:8790 npm run dev -- --port 5190     # or in the console: http://localhost:5190/#/demo
```

**Recording — a real model.** Run these yourself, in a terminal that has your
Anthropic credentials (`ANTHROPIC_API_KEY`, or a profile from `ant auth
login`). Every investigation is a paid call; the demo makes four.

```bash
# terminal 1 - the API, on its own database, with a $1 ceiling
.venv/bin/python -m demo.load --pgdata ~/.cache/resolve/pgdata-demo
RESOLVE_INVESTIGATION_BUDGET_USD=1.00 .venv/bin/python -m demo.serve \
    --pgdata ~/.cache/resolve/pgdata-demo --adapter live --port 8790

# terminal 2 - either the console ...
cd frontend && RESOLVE_API=http://127.0.0.1:8790 npm run dev -- --port 5190      # http://localhost:5190/#/demo
# ... or the same acts from the terminal, with a saved record of what happened
.venv/bin/python -m demo.acts --base-url http://127.0.0.1:8790 --confirm-live \
    --out evaluation/results/demo_live_$(date +%Y-%m-%d_%H%M).json
```

`demo.serve --adapter live` refuses to start without credentials; `demo.acts`
starts nothing on a real model without `--confirm-live`; when the budget is
used up the API answers 409 and nothing more is spent. To run it again, run
`demo.load` again (it wipes that database, including the spend record).
The rehearsal's stand-in is labelled "SCRIPTED — not AI" on every screen.
What a real model does is not fixed in advance: if it proposes a merge in
act 1, the verifier decides, and the trace shows why.

**The first live run** (2026-12-19, run by the user with the commands
above through `demo.acts`; `claude-opus-5-5`, prompt `v1`, engine at commit
`d5fe2a9`):

| step | outcome | tool calls | latency | estimated cost |
|---|---|---|---|---|
| Act 1 — identity question before the filing | abstained (cited 2 quotes, judged them not enough) | 13 | 12.9 s | $0.112 |
| Act 2 — `POST /records` | stored as record 13 | — | — | no model |
| Act 3 — the same question after the filing | **applied**: 5 of 5 verifier checks, entities 1 and 2 merged | 14 | 13.8 s | $0.097 |
| Counter-example — look-alike listing | abstained | 9 | 9.8 s | $0.088 |
| Counter-example — conflicting transcripts | abstained | 6 | 12.7 s | $0.051 |

Afterwards the story entity holds 7 records, the counter-example is
unchanged, and the server's record shows $0.347984 spent of the $1.00 budget
(4 investigations; a list-price estimate, not an invoice). Saved in
`evaluation/results/demo_live_2026-12-19_1524.json` (what the runner wrote)
and `..._1524_detail.json` (the stored proposals, verifier checks and traces,
read from the server afterwards with GET requests only).

**Read this as a demonstration, not as a measurement.** It is one run of four
investigations on a scenario written by the engine's author to have exactly
these outcomes; the scripted stand-in reaches the same outcomes. It shows the
path working end to end with a real model once — abstention without evidence,
a merge only after the verifier's checks, spending recorded under a budget.
It gives no recall or precision figure and is kept out of the tables in §4.

**The second live run** is the one in the product video (2026-12-19, two
investigations started from the console, same engine and model): abstained
before the filing, applied on 5 of 5 checks after it, $0.18 estimated. Same
scenario, so the same caution applies. See `ENGINEERING_LOG.md` §48 and
`video/README.md`.

## 10. Integration — how another system consumes Resolve

Resolve is a service with an HTTP API; the console is one client among others.
`integration/client.py` is a second one: standard library only, nothing
imported from `resolve`, small enough to copy. `integration/onboarding_service.py`
is an example consumer built on it — a client's onboarding service that owns
documents about an applicant and wants a profile it can store.

```bash
.venv/bin/python -m integration.onboarding_service --base-url http://127.0.0.1:8790 \
    --evidence integration/sample_new_evidence.json --investigate --out /tmp/profile.json
```

(Its bundled documents are synthetic. `--investigate` on a server with a real
model makes paid calls, at most three per round.)

**The contract, in the order a service meets it**

| step | call | what the client must do with the answer |
|---|---|---|
| Send a document | `POST /records` `{source_type, source_system, external_id, document_date, raw_text}` | Keep `record_id` and `entity_id`. Safe to retry: the same document again answers `created: false` and changes nothing. `409 document_conflict` = this id is stored with different text — do not retry; send a corrected document under a new `external_id`. |
| Find a business | `GET /entities?q=` | Entity ids are **not stable**: a merge keeps one id and retires the other. Hold on to *your* document ids and ask again (re-posting a stored document returns its current entity). |
| Read the profile | `GET /entities/{id}/reconciliations` | Each fact has `status`. Only `RESOLVED` has a `resolved_value`. `UNRESOLVED` and `INSUFFICIENT_EVIDENCE` are answers: route them to a person or leave the field empty. **Never take a candidate as the value.** |
| Show your work | `supporting[]` / `conflicting[]` on each fact | Every entry has `record_id`, `span_start`, `span_end`, `quote`, and `verified` — recomputed on every read against the stored text. Store them with the value; `GET /records/{id}` returns the text to highlight. |
| See what is undecided | `open_cases` in the ingest answer; `GET /investigations/queue` | Identity questions ("are these two the same business?") and value conflicts. |
| Ask for an investigation (optional) | `POST /investigations` → `202`, then poll `GET /investigations/{id}` and `…/events?after=seq` | It is a request, not a guarantee. Outcomes: `applied`, `rejected`, `abstained`, `failed`. Only `applied` changed anything, and only through the verifier. Read the profile again afterwards. |

**Refusals a client must expect from `POST /investigations`**

| status | `error` | meaning | client action |
|---|---|---|---|
| 503 | `investigation_unavailable` | no model configured on the server | carry on with the deterministic profile |
| 409 | `budget_exhausted` | this database's inference budget is used up | stop asking; an operator raises it |
| 429 | `too_many_running` | the concurrency limit is reached | wait and ask again |
| 422 | `unknown_model` / invalid case | the model is not on the price list, or the question no longer exists (the entities merged) | re-read the queue |

**Typical wiring**

```
client's document store ──POST /records (on arrival, idempotent)──► Resolve
client's CRM / decision service ◄──GET profile (values + evidence + abstentions)── Resolve
client's review queue ◄── UNRESOLVED / INSUFFICIENT facts, open questions
operator or nightly job ──POST /investigations (bounded by the budget)──► Resolve
```

- Ingest on arrival, one document per call; use `python -m synth.load`-style
  batch loading (`pipeline.run_batch`) for a first bulk import.
- Read when you need the profile; there is no webhook or change feed yet, so
  a consumer that caches must re-read after it ingests or investigates.
- The model's key stays on the Resolve server. A consumer never sees it and
  cannot spend more than the server's budget.

**What a production integration still needs and this prototype lacks:**
authentication and per-client authorisation; tenants; a change feed or
webhooks; document versioning and retraction; pagination beyond `limit` /
`offset`; an SLA for investigations (they are background tasks in the API
process); rate limits on ingest; one writer at a time is the only concurrency
control. All of it is tested with synthetic documents only.

Tests: `tests/test_integration_client.py` starts the API on a real socket and
drives it only through this client — idempotency, a changed document, 30
simultaneous requests, new evidence changing a profile, a look-alike that
stays apart, a failing model provider, no credentials, an unreachable server.

## 11. Where to change things

| to change | edit |
|---|---|
| a threshold, weight, limit, price, budget | `resolve/config.py` |
| what a label means | `classify_label` and `LABELS` in `resolve/extract.py` |
| a new layout | `fields()` in `resolve/extract.py`, plus a test in `tests/test_normalize_extract.py` |
| a merge guard | `score_pair` in `resolve/matching.py`, plus a test in `tests/test_matching_clustering.py` |
| a verifier check | `resolve/investigate/verify.py` (validate on dev sets first) |
| the instructions to the model | add a version to `harness.SYSTEM_PROMPTS`; never edit one |
| another model provider | implement `ModelAdapter` in `resolve/investigate/types.py` |
| what another system calls | `integration/client.py` (keep it standard-library only), with `tests/test_integration_client.py` |
| the demonstration's documents | `demo/scenario.py`, with `tests/test_demo.py` |
| which saved report belongs to which engine | `ENGINES` in `evaluation/summary.py` |
