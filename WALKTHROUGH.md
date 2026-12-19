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
| Investigation | `investigate/` | A bounded tool loop: seven typed read tools, one proposal. Document text reaches the model only as `untrusted_document_text`; an injection guard flags instruction-like text. | Small enough to read in one sitting; provider-independent through a four-member adapter protocol. |
| Verification | `investigate/verify.py` | A merge needs: a verbatim quote, no tax-id conflict, compatible names, a quote on one side that contains the other side's address/phone/tax id, from a source trusted for relationships. | The model supplies judgment, the verifier supplies grounding. Neither is sufficient alone. |

## 4. Traditional reconciliation vs. selective AI investigation — measured

One real-model evaluation exists. It ran on the engine at commit `d1e10ba`
(before session 4), on the first fixture set's held-out test split: 20
hand-written cases, 97 records, `claude-opus-5-5`, prompt v1.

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
  set the deterministic engine reaches recall 0.293 and even a perfect
  proposer through the verifier reaches 0.509. No model has been run there.

Current engine, scripted arms only (no model called):

| set | deterministic: precision / recall / false-merge pairs | scripted oracle ceiling (NOT AI): recall |
|---|---|---|
| dev2 (development, 10 cases) | 1.000 / 0.443 / 0 | 0.671 |
| first set, dev split (16) | 1.000 / 0.627 / 0 | 0.925 |
| first set, test split (20) | 0.969 / 0.544 / **2** | 0.763 |
| second set, held out (16) | 1.000 / 0.293 / 0 | 0.509 |
| generated, 2,000 businesses | 1.000 / 0.966 / 0 | — |

## 5. Failure modes we know, and what happens

| failure | what the system does | status |
|---|---|---|
| Two legal entities share phone, address and most of a name | Guards demote the merge to *possible*; clustering refuses two tax ids / two registrations | Fixed on dev2 and the second set. **One such merge remains on the first set's test split — undiagnosed, because diagnosing it means reading held-out answers.** |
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
  in an authoritative source. That caps what any model can add (0.509 on the
  second set) and is why no false merge has ever come from an investigation.
- **Regex and vocabulary instead of a model for extraction.** Free, fast,
  deterministic, explainable — and brittle against new layouts. A model-based
  extractor would generalise better and would need the same span check.
- **Synchronous background tasks instead of a job queue.** Fine for a
  console and a demo; a run dies with the process (and is then closed).
- **Estimated cost, list prices.** An upper bound; cache discounts ignored.
- **One database budget, not per user.** There are no users yet.

## 7. Infrastructure and cost

| | measured |
|---|---|
| Deterministic pipeline | ~7,600 records resolved in 0.47 s; 550,000 records ingested at ≈ 8,900 records/s (session 1) |
| Incremental ingest | p50 3.1 ms, p95 4.3 ms per record (was 1.9 / 2.4 ms before the merge guards) |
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
3. One undiagnosed false merge on the first set's test split (current engine).
4. The second set has been measured three times in aggregate and one guard
   was added between measurements; it is no longer a clean hold-out for merge
   guards. Its case files are still unread.
5. No model has run on the current engine, on the second set, or on prompt v2.
6. Budgets, model selection and cache accounting are tested with stand-ins only.
7. No authentication, no multi-tenancy, no job queue, no migrations tool.
8. US-style names, addresses, phones and tax ids only.

## 9. The demonstration

```bash
.venv/bin/python -m demo.load                               # wipes the serving DB, loads the scenario
.venv/bin/python -m demo.serve --adapter rule-based         # rehearsal: SCRIPTED stand-in, no model, no cost
cd frontend && npm run dev                                  # http://localhost:5173/#/demo
```

1. **Act 1 — an honest gap.** One business, two record sets (old address with
   a tax id; new address without). Investigate: the run abstains — a matching
   name is not enough — and the trace shows every tool call.
2. **Act 2 — new evidence.** Ingest a registry change-of-office filing through
   `POST /records`. Only the entity it joins is recomputed; the question
   re-opens because its fingerprint changed.
3. **Act 3 — resolution with a trail.** Investigate again: the filing's line
   naming the old address is cited, five verifier checks pass, the entities
   merge. Open the entity: 7 records, address is a temporal update, formerly
   insufficient facts are resolved; "Show in source" highlights the quote.

For a recording with a real model: `demo.serve --adapter live` in a terminal
that has credentials (two investigations, a few cents). Verified so far only
with the rule-based stand-in, which the console labels "SCRIPTED — not AI".

## 10. Where to change things

| to change | edit |
|---|---|
| a threshold, weight, limit, price, budget | `resolve/config.py` |
| what a label means | `classify_label` and `LABELS` in `resolve/extract.py` |
| a new layout | `fields()` in `resolve/extract.py`, plus a test in `tests/test_normalize_extract.py` |
| a merge guard | `score_pair` in `resolve/matching.py`, plus a test in `tests/test_matching_clustering.py` |
| a verifier check | `resolve/investigate/verify.py` (validate on dev sets first) |
| the instructions to the model | add a version to `harness.SYSTEM_PROMPTS`; never edit one |
| another model provider | implement `ModelAdapter` in `resolve/investigate/types.py` |
