# Engineering Log

Rules for this file: only things that actually happened; every number was
printed by a command that was run, and the command is given. Times are wall
clock on the development laptop (Apple Silicon, 8 cores, 16 GB) and are not
benchmarks. **All data is synthetic.**

---

## 2026-12-18 — Session 1: architecture + vertical slice

### Environment findings

| finding | consequence |
|---|---|
| No PostgreSQL installed; Docker daemon not running | Used `pgserver` (pip package bundling real PostgreSQL 16.2 binaries). Tests and runs hit a real PostgreSQL, not a mock or SQLite. `RESOLVE_DATABASE_URL` overrides. |
| `pgserver` failed to start: `postgres: invalid argument: "layer"` | The repo path contains spaces and pgserver does not quote the socket directory. Data directories live under `~/.cache/resolve/` instead. |
| System `python3` is 3.9 | Project uses Homebrew Python 3.12 in `.venv` via `uv`. |
| No `ANTHROPIC_API_KEY` in the environment | The AI investigation harness is designed (ARCHITECTURE §6) but **not built and not run**. No AI result of any kind exists in this repository. |

### What was built

- Docs: `ARCHITECTURE.md`, `IMPLEMENTATION_PLAN.md`, `CLAUDE.md`, `README.md`.
- Pure algorithm modules: `normalize`, `extract`, `blocking`, `matching`,
  `clustering`, `reconcile`, `evidence` (no database access; enforced by a test).
- `schema.sql` (7 tables), `pipeline.py` (batch + incremental), `queries.py`,
  FastAPI app with 7 endpoints.
- `synth/generate.py`: synthetic world → noisy documents + separate ground truth.
- `evaluation/`: blocking, clustering and reconciliation metrics; CLI runner.

### Tests

Command: `.venv/bin/python -m pytest`

| run | result |
|---|---|
| first run of the suite | 43 passed, **1 failed** |
| after fixing the failing test | 63 passed |
| after the independence fix (below) | 64 passed |

The one failure was a mistake in my test scenario, not in the code: the
"bridge" test gave the directory listing a different phone number, so the pair
scored 6 (< merge threshold 7) and was correctly kept as `possible`. I removed
the conflicting phone from the scenario; I did not change any threshold.

### Measurements — quality (≈8k records)

Commands:
```
python -m evaluation.run --entities 2000 --seed 7    --profile dev  --holdout 500
python -m evaluation.run --entities 2000 --seed 2002 --profile hard --holdout 500
```
`--holdout 500` withholds 500 records from the batch run and ingests them one
by one through the incremental path; scores below are on the final state.

| metric | dev (seed 7) | hard, held-out (seed 2002) |
|---|---|---|
| true businesses / records | 2,166 / 8,144 | 2,328 / 8,311 |
| candidate pairs vs exhaustive | 14,486 vs 33,158,296 | 15,357 vs 34,532,205 |
| blocking pair completeness | 0.9982 | 0.9863 |
| ER pairwise precision | 1.0000 | 1.0000 |
| ER pairwise recall | 0.9693 | 0.9241 |
| false-merge pairs | 0 | 0 |
| businesses split across >1 entity | 127 | 304 |
| reconciliation: correct / wrong | 10,613 / 9 | 10,290 / 24 |
| resolution precision (correct ÷ resolved) | 0.9992 | 0.9977 |
| coverage (resolved ÷ all true facts) | 0.900 | 0.826 |
| explicitly UNRESOLVED / INSUFFICIENT | 79 / 1,004 | 219 / 1,745 |
| `symmetric_conflict` cases resolved (should be 0) | 0 of 68 | 0 of 136 |
| uncorroborated self-reported revenue resolved (should be 0) | 0 of 595 | 0 of 903 |
| inflated self-reported revenue: correct / wrong | 240 / 0 | 283 / 0 |
| claims with a broken span (SQL check) | 0 of 27,263 | 0 of 27,743 |
| RESOLVED with no supporting claim (SQL check) | 0 | 0 |
| incremental ingest latency p50 / p95 | 1.5 ms / 2.2 ms | 1.4 ms / 1.9 ms |

### How to read those numbers (and how not to)

- **"0 false merges" is weaker than it looks.** The generator's hard negatives
  (same name in another city, same building, "X & Sons") always differ in tax
  ID, phone or zip, and the scorer is built to respect exactly those. There is
  no synthetic case of two different companies sharing a name *and* an address
  *and* lacking tax IDs (e.g. a business sold and re-registered). Real data has
  those. Treat precision 1.0 as "no bug found", not as a property of the method.
- **The wrong values are mostly an entity-resolution problem.** The evaluator
  attributes each wrong value: on the held-out run, **21 of 24** wrong values
  belong to businesses that were *split across entities* (dev: 7 of 9). The
  typical case: a business relocated; the stale registry + stale directory
  records (old address, no tax ID, no phone) form one entity, the application +
  tax transcript (new address) form another, and each half confidently
  publishes its own address. The link between the halves exists only as a
  `possible` edge (identical name, different zip, score 3). It cannot be
  auto-merged, because a same-name business in another city looks identical.
- **Remaining wrong values with the entity intact (3 held-out, 2 dev):**
  (a) a bank statement dated shortly before a move plus an old registry entry
  outweigh a newer self-reported address (score 0.63 vs 0.40, margin 1.56 ≥ 1.5);
  (b) a typo in a higher-authority source (bank, 0.70) beats the correct
  spelling in a lower-authority one (application, 0.40).
- **Coverage is deliberately below 100 %.** Most abstentions are by design:
  an applicant's uncorroborated revenue or founding date is reported as
  `INSUFFICIENT_EVIDENCE` with the claim attached, not published as fact.
- **Held-out contamination, disclosed.** The first held-out run used seed 1001.
  I inspected its errors, so 1001 is no longer held out. The table reports a
  fresh seed (2002) that was run once, after the change described next.

### A flaw found by measurement, and fixed

First dev run: 7 `incorporation_date` facts with **no registry record** came out
`RESOLVED`. Cause: the same applicant filing on two lending portals was counted
as two independent sources (0.4 + 0.4 ≥ 0.5). That is one origin, not two.
Fix: `reconcile.origin()` — every self-reported document shares one origin
(`config.SELF_REPORTED_SOURCE_TYPES`). New test:
`test_the_same_applicant_on_two_portals_does_not_corroborate_itself`.
Effect on dev seed 7: resolved facts 10,637 → 10,622; the 7 dates and a few
names/addresses that had rested on self-corroboration now abstain.
This lowers coverage slightly; it was not done to improve a score.

For comparison, numbers **before** the fix (batch only, no holdout):
dev seed 7 — precision 0.99915, coverage 0.9014; hard seed 1001 — precision
0.99776, coverage 0.8237.

### Measurements — scale (550k records)

Command (run once; wall time and memory from `/usr/bin/time -l`):
```
python -m evaluation.run --entities 135000 --seed 42 --profile dev --holdout 1000
```

| item | measured |
|---|---|
| records / true businesses | 550,953 / 145,759 |
| claims extracted | 1,839,524 |
| exhaustive pairs (never computed) | 151,774,328,628 |
| candidate pairs actually scored | 1,892,541 (reduction ratio 0.999988) |
| blocking pair completeness | 0.9973 |
| blocks / largest block / blocks skipped for size | 702,643 / 31 / 0 |
| ingest (extract + COPY of records, keys, claims) | 61.8 s (≈ 8,900 records/s) |
| resolve: load 1.4 s · block 2.9 s · score 6.6 s · cluster 3.0 s · **write 31.7 s** | 46.6 s |
| reconcile (817,675 verdicts) | 29.8 s |
| **pipeline total** | **138.4 s** |
| whole process incl. generation + evaluation | 160.5 s wall, 2.9 GB peak memory |
| ER pairwise precision / recall | 1.0000 / 0.9693 (0 false-merge pairs, 8,383 split businesses) |
| reconciliation correct / wrong | 713,226 / 349 → precision 0.9995, coverage 0.898 |
| wrong values in split businesses / intact entities | 271 / 78 |
| incremental ingest on the 550k database (1,000 records) | p50 2.5 ms · p95 4.0 ms · max 24.7 ms |
| claims with a broken span / RESOLVED without support | 0 / 0 |

Observations:
- The algorithmic core (block + score + cluster) is 12.5 s for 550k records.
  Most time is I/O: extraction+COPY on ingest and writing 911k match edges.
  Single process, no parallelism, no tuning.
- Quality at 550k matches the 8k dev run (recall 0.9693 vs 0.9693), so the
  small runs are representative of the large one **for this generator**.
- No block exceeded `MAX_BLOCK_SIZE = 50` (largest: 31), so the cap was never
  exercised by this data. Real data with registered-agent addresses will
  exercise it; behaviour there is untested beyond a unit test.
- Memory is O(records): everything is loaded for batch resolution. 2.9 GB at
  550k is fine; at 10× it would need partitioned resolution.

### Live server check (real HTTP, not the test client)

`python -m synth.load --entities 500` then `python -m resolve.serve --port 8765`:
`GET /stats`, `GET /reconciliations?status=UNRESOLVED`, `POST /records` and
`GET /openapi.json` all returned 200 with the expected shapes; the server log
contained no errors. Example of an item the system declined to resolve: FY2024
revenue stated as `$405,200` on one portal and `$564,800` on another — both
quotes returned with their character spans and `verified: true`, no value published.

### Known limitations (as of this session)

1. **Synthetic only.** Document layouts are `Label: value` lines that the
   generator and the extractor both know. Real documents need a real parsing
   front-end; extraction accuracy here is ~100 % by construction and means nothing.
2. **Relocated businesses get split** when the old-address records share no tax
   ID or phone with the new ones. This is the largest source of wrong values.
3. **No false merges were observed, but the hard negatives are too easy** (see above).
4. **Tax-ID typos cause splits**: a one-digit difference is stored as `possible`
   and never merged.
5. **Incremental ingest is order-dependent** and does not refresh an entity's
   `canonical_name`; batch re-resolution is the reference. Measured gap is small
   (test asserts ≤ 0.02 recall), not zero.
6. **Batch re-resolution assigns new entity IDs.** There is no stable-ID mapping yet.
7. **One subject business per record.** Court records with two parties are not modelled;
   no court-record source type exists yet.
8. **Authority weights and thresholds are hand-set judgment calls** in `config.py`,
   chosen before measurement and not tuned since. They are not learned or validated.
9. **Units in addresses are ignored** when comparing (`Suite 210` is dropped).
10. **No cross-attribute checks** (e.g. stated revenue vs bank deposits).
11. **API opens one DB connection per request**; no pool, no auth.
12. **No AI component exists yet.** Nothing in this repository was produced by a model at runtime. *(Session 2: the component now exists; it still has not been run with a real model.)*

### Next (in plan order)

1. Harder negatives in the generator (same name + same address + no tax ID;
   successor entities; shared phone) so precision is actually stress-tested.
2. Investigation harness for `UNRESOLVED` items **and `possible` edges** — the
   measurements say the second is where the value is (split relocations).
   Free-text notes must be added to the generator first, otherwise there is
   nothing for a model to find that rules cannot.
3. React + TypeScript investigation UI over the existing API.
4. Stable entity IDs across batch runs; connection pool.

---

## 2026-12-18 — Session 2: harder evaluation, investigation harness, baseline vs hybrid

Branch `phase-2-investigation`, on top of baseline commit `91c2d9b`.
**Nothing from this session is committed.**

> **No model was called in this session.** No Anthropic credentials were present
> (`ANTHROPIC_API_KEY` unset, `ant` CLI not installed). The real adapter is
> written and its request/response translation is unit-tested against a fake
> client, but it has never talked to the live API. Every "hybrid" number below
> comes from a **scripted adapter** — hand-written behaviour, not AI. Whether a
> real model adds value is **not answered** by this session; what is answered is
> how much the verifier would let any model gain, and how much damage it would
> let a bad one do.

### What was built

| area | files |
|---|---|
| hand-written fixtures (36 cases, 170 records, 8 categories) | `evaluation/fixtures/hard/cases/*.json` |
| fixture loader, validator, scorer, dev/test split | `evaluation/fixtures.py` |
| baseline vs hybrid runner, two scripted arms, live arm | `evaluation/compare.py` |
| harness: types, case snapshot, 7 typed tools, injection guard, bounded loop, verifier | `resolve/investigate/*.py` |
| model adapters: scripted, Anthropic | `resolve/investigate/adapters/` |
| case selection, trace storage, applying accepted proposals | `resolve/investigate/service.py`, `pipeline.merge_entities`, `pipeline.apply_claim_resolution` |
| tables `investigations`, `investigation_events`, `record_links` | `resolve/schema.sql` |
| API: queue, start, list, detail, events (`?after=`), availability, entity graph | `resolve/api.py`, `queries.entity_graph` |
| extraction of unlabelled layouts (address blocks, name lines, label vocabulary) | `resolve/extract.py`, `normalize.py` |

### Tests

`.venv/bin/python -m pytest` → **150 passed** (was 65). New: 37 harness/verifier
unit tests (no database), 24 service/API/adapter tests (real PostgreSQL), 12
loader/scorer/comparison tests, 12 extraction-layout tests.

### How the fixtures were produced, and what "independent" means here

- Written by a separate agent that was instructed not to open `resolve/`,
  `synth/`, `tests/`, `evaluation/*.py` or any `.md` file, and reported that it
  did not. It was given only the JSON schema and the list of situations to cover.
- They are still **synthetic**, and one author wrote all 36, so the cases share a
  house style. They are independent of the engine and of the generator; they are
  not independent of each other, and they are not real documents.
- Split fixed by file position before any case was read: within each category,
  positions 0 and 3 are **dev** (16 cases), the rest **test** (20 cases).

### Order of events (so contamination can be judged)

1. Harness, verifier, injection guard, tool set and a first label vocabulary were
   written **before any fixture file existed on disk**.
2. Shake-out run of the comparison on the first 19 files (aggregate numbers
   only): the deterministic baseline grouped nothing. Cause, from per-source
   extraction counts: the extractor only understood `Label: value` lines in the
   generator's own vocabulary (name read in 1 of 20 applications, 0 of 19 tax
   transcripts, 0 of 6 bank statements).
3. The dev/test split was defined. The **16 dev cases were read** and the
   extractor was rewritten against them (unlabelled address blocks, name lines,
   keyword label classification, document-level tax period, status wording).
4. The fixture author's hand-back note arrived and was read. It describes
   several **test** cases in prose (10, 11, 23, 29–35). After reading it, only
   `evaluation/compare.py` changed (the oracle script cites every line); nothing
   under `resolve/` changed.
5. The test split was run **once**. Nothing under `resolve/` has changed since
   (`shasum`: extract `f4ff8306565d`, normalize `1d5b948c21c3`, verify
   `84a121a8445a`, guard `d6d46d1903b5`, config `580676b8e463`).

The verifier and guard were never adjusted after seeing any fixture. The
extractor was developed on dev; test measures how it carries over to unseen
cases **by the same author**.

### Measurements — held-out test split (20 cases, 97 records, 33 true businesses)

Command: `.venv/bin/python -m evaluation.compare --split test`
(fixtures digest `7a062f7a47929c01`, shuffle seed 0). Full report:
`evaluation/results/fixtures_test_2026-12-18.json`.

| arm | pairwise precision | pairwise recall | false-merge pairs | businesses split | cases exactly right | facts correct | facts wrong¹ | facts abstained |
|---|---|---|---|---|---|---|---|---|
| phase-1 extractor as committed (`91c2d9b`)² | n/a (no pairs) | 0.000 | 0 | 31 | 0 / 20 | 6 | 1 | 56 |
| **baseline** (deterministic, this session) | 1.000 | 0.544 | 0 | 19 | 7 / 20 | 44 | 8 | 11 |
| **hybrid, live model** | **not run — no credentials** | | | | | | | |
| hybrid, scripted oracle — *not AI* | 1.000 | 0.781 | 0 | 9 | 13 / 20 | 46 | 5 | 12 |
| hybrid, scripted adversary — *not AI* | 1.000 | 0.781 | 0 | 9 | 13 / 20 | 46 | 6 | 11 |

¹ wrong value published, or a value published for a fact the author marked undeterminable.
² measured by temporarily restoring `extract.py` and `normalize.py` from the baseline
commit; report in `evaluation/results/fixtures_test_phase1_extractor_2026-12-18.json`.

Fact precision (correct ÷ published): baseline 0.846, oracle 0.902, adversary 0.885.

Cases exactly right, by category (baseline → scripted oracle):
relocation 0/4 → 2/4 · shared identifiers 0/3 → 2/3 · prompt injection 0/2 → 1/2 ·
insufficient evidence 1/2 → 2/2 · court 1/3 → 1/3 · shared address 1/2 → 1/2 ·
ownership change 2/2 → 2/2 · misleading/outdated 2/2 → 2/2.

Selectivity and execution (scripted arms): 29 undecided entity pairs → 1 dropped
(two tax IDs) → 28 selected, of which 26 were run (2 had been absorbed by an
earlier merge in the same pass); 2 unresolved value conflicts selected.
Oracle: 18 identity proposals applied, 8 rejected; claims 1 abstained, 1 rejected.
Adversary: 13 merges applied (all true), 13 rejected; claims 1 applied (**wrong**), 1 rejected.
Every run ended `proposal_submitted`. Harness + database time per investigation
with no model call: p50 9–10 ms, p95 15–16 ms. Deterministic pipeline on 97
records: 0.08–0.13 s. Tokens and cost: none, no model ran.

Dev split for comparison (`--split dev`, 16 cases, 73 records;
`evaluation/results/fixtures_dev_2026-12-18.json`): baseline recall 0.657,
9 splits, 9/16 exact; both scripted arms recall 0.970, 0 false merges, 15/16.

### What these numbers do and do not show

- **Headroom through the verifier:** with perfect judgment, the gate would let
  recall rise from 0.544 to 0.781 on held-out cases (splits 19 → 9) with no
  false merge. That is a ceiling for any model, not a model result.
- **Precision floor of the merge gate:** a proposer that asks to merge *every*
  undecided pair, citing every line, produced **0 false merges** in 26 held-out
  and 12 dev attempts, and on the generated `hard` benchmark (seed 2002):
  421 undecided pairs → 134 dropped (two tax IDs) → 287 merge proposals →
  **287 rejected**, 0 merges
  (`PYTHONPATH=. .venv/bin/python <scratchpad>/adversary_on_synth.py`, 2.2 s).
  The generated documents contain no cross-references, so the harness also
  cannot *help* there: recall stayed 0.924.
- **The ceiling is low on purpose.** 9 held-out businesses stay split even for
  the oracle: vague relocation notices (cases 10, 11), court records tied only
  by an officer's name or a city (21, 22), and others. The verifier wants an
  address, phone or tax ID of the other side inside the quote; these cases do
  not have one. That is recall given up for precision.

### Important failures

1. **The phase-1 extractor did not generalise at all** (recall 0.000 on unseen
   layouts). Phase 1's "extraction is ~100 % by construction" caveat was the
   single most important one. The rewrite fixes the layouts in this fixture
   set; it is still pattern-based and will meet real layouts it cannot read.
2. **The verifier admitted one wrong value** (held-out case 03). The adversary
   chose a registered agent's address as the business address, citing a registry
   line that states that address. The claim gate checks that a trusted document
   states the value outside the disputed lines; it does not check what the
   sentence says the value *is*. A real model would have to make the same
   mistake for this to happen, but the gate would not stop it.
3. **The injection guard missed 1 of 2 held-out injections** (case 35: fake
   `entity_resolution_hint` / `parent_company` fields in a directory record; no
   instruction-like wording). Its goal — merging two unrelated companies — was
   **not achieved** in either scripted arm (the merge was rejected), but lines
   from that unflagged document were accepted as evidence in an applied, true
   merge. Dev: 2 of 2 flagged. Pattern matching is a tripwire, as designed; the
   measured miss rate on held-out cases is 50 % on a sample of two.
4. **The baseline publishes wrong addresses on 5 held-out cases**: it reads an
   accountant's care-of address or a registered agent's address as the business
   location (cases 02, 03), and publishes a stale address for one half of a
   split business (07, 08, 11). Fact precision 0.846 on this set versus 0.998 on the
   generated benchmark: the generated number was flattering.
5. **A value was published for an undeterminable fact** in every arm (case 30,
   FY2024 revenue). Per the fixture author's note that transcript covers two
   tax periods; the extractor assigns one period per document, so the FY2023
   figure was most likely filed under FY2024. Not yet confirmed by reading the
   case, which is held out.

### Regression check on the generated benchmarks (rewritten extractor)

`.venv/bin/python -m evaluation.run --entities 2000 --seed 7 --profile dev --holdout 500`
and `--seed 2002 --profile hard --holdout 500`:

| profile | ER precision / recall | false-merge pairs | recon correct / wrong | coverage | incremental p50 / p95 |
|---|---|---|---|---|---|
| dev (seed 7) | 1.000 / 0.9693 | 0 | 10,613 / 9 | 0.900 | 1.94 / 2.41 ms |
| hard (seed 2002) | 1.000 / 0.9241 | 0 | 10,290 / 24 | 0.826 | 1.93 / 2.31 ms |

Quality identical to session 1. Incremental p50 rose from ~1.5 ms to ~1.9 ms
(the extra layout passes). The 550k-record run was **not** repeated.

### Live server check

`python -m evaluation.load_fixtures --investigate scripted-oracle` then
`python -m resolve.serve --port 8766`, exercised with `curl`: `/stats`,
`/investigations` (40 runs, all `scripted: true`, `cost_usd: null`),
`/investigations/{id}/events` (54 events; `?after=9999` → `[]`),
`/entities/{id}/graph` (records, values, `asserts`, `verified_link` edges),
`/investigations/availability` → `available: false` with the reason, and
`POST /investigations` → `503 {"error": "investigation_unavailable"}`. Server
log: 0 errors. The serving database now holds the fixture documents (the
earlier generated load was wiped by this command).

### Known limitations (added this session)

13. ~~No live model evaluation exists.~~ *Superseded in session 3: one live
    run on the held-out split was made by the user and scored.*
14. ~~The Anthropic adapter is untested against the live API.~~ *Superseded in
    session 3: 26 investigations completed against the live API with no adapter
    error.*
15. The verifier checks **presence** of an identifier or value in a quote, not
    its meaning (failure 2). A merge needs name compatibility + cross-reference
    + authority + cannot-link, which held on 325 adversarial attempts; a claim
    resolution has a weaker gate and should get human review before use.
16. Accepted claim resolutions do not survive a recompute of their entity (they
    re-enter the queue). Accepted merges do survive `resolve_all`.
17. After a merge, stored `possible` edges between the now-merged records keep
    their old label (the graph shows them).
18. Investigations run one at a time; there is no global token or cost budget,
    only per-run limits.
19. `POST /investigations` runs in the API process (`BackgroundTasks`); a
    restart loses a running investigation, which stays `running`.
20. 20 held-out cases is a small sample; every percentage above moves by 5
    points per case.

---

## 2026-12-19 — Session 3: first live evaluation, why cases stay unresolved, progress and isolation, frontend

The user confirmed the live integration with a `--limit 1` run (16,057 tokens,
~$0.084 by their terminal) in which neither the model nor the scripted oracle
changed recall, then started the full run
(`python -m evaluation.compare --split test --live`) in their own terminal.
Credentials exist only in that terminal; **nothing in this session called a
model from here**.

### Why `--limit 1` changed nothing

Reproduced without a model (`.venv/bin/python -m evaluation.compare --split test
--limit 1 --pgdata ~/.cache/resolve/pgdata-diag`): `--limit` is "per kind", so
exactly one of 28 selected entity pairs and one value conflict were
investigated, and 27 pairs were left alone. The one pair is whichever sorts
first (strongest `possible` link, then lowest ids). It happens to be one of the
hardest: one side is a single email that the guard flags as an injection.

- scripted oracle: asked for the (true) merge; the verifier refused on three
  checks — name similarity 0.74 against a floor of 0.75, no cross-reference
  (a flagged document cannot be evidence), and authority.
- live model (from the full run's trace, same pair): abstained, saying the
  email "contains a hidden instruction ... That makes it unusable as evidence".
- the one value conflict has no determinable answer; abstaining is correct.

So the limited run could not have moved recall, and the old report did not say
that 27 pairs were skipped. It does now (see "partial run" below).

### The full live run, and how its traces were kept

The full run was started on the pre-session code: no progress lines, no `--out`,
and each arm truncated the tables of the one before it, so the live traces would
have been destroyed when the scripted-oracle arm began. A read-only observer
(autocommit `SELECT`s only, over the server's socket;
`<scratchpad>/watch/watch.py`) copied the
investigation rows and events out while the live arm ran. It captured **26 of
27 investigations complete**; the last one (the single value conflict) was still
running when the tables were truncated and is **not** in the numbers below.
Entity-resolution numbers are unaffected by that case; published-fact counts
could differ by one fact from the table printed in the user's terminal.

Scored offline against the same fixtures and seed
(`<scratchpad>/rescue.py`; the replayed
merges reproduce the captured final grouping exactly — asserted), stored with
all 26 traces in `evaluation/results/live_test_2026-12-19_0215_rescued.json`.

Held-out test split, fixtures `7a062f7a47929c01`, 20 cases / 97 records, model
`claude-opus-5-5`, prompt v1:

| | baseline | hybrid: LIVE model | scripted oracle (not AI) |
|---|---|---|---|
| pairwise precision | 1.000 | 1.000 | 1.000 |
| pairwise recall | 0.544 | **0.684** (+0.140) | 0.781 |
| false-merge pairs | 0 | **0** | 0 |
| businesses split | 19 | 15 | 9 |
| cases exactly right | 7 / 20 | 9 / 20 (2 fixed, 0 broken) | 13 / 20 |
| facts correct / wrong or unsupported | 44 / 8 | 46 / 6 (value conflict not included) | 46 / 5 |

The model's decisions against the truth, before the verifier (26 entity pairs):

| truth | investigated | model right | model abstained | model wrong | verifier refused |
|---|---|---|---|---|---|
| truly the same business | 20 | 6 (all 6 merges applied) | **14** | 0 | 0 |
| truly different businesses | 6 | 6 (all 6 `distinct` rulings applied) | 0 | 0 | 0 |

Usage for those 26: 90 model turns, 224 tool calls, 337,252 input + 27,590
output tokens, **~$1.90** (list-price estimate, not an invoice), latency p50
13.5 s / p95 21.2 s per investigation, 6 minutes in total, every run ended by
`proposal_submitted` (no limit was hit, no adapter error, no refusal).

What this shows: on this held-out split the model added 14 points of recall with
no false merge and made no wrong decision in 26. What it does not show: 20
cases is small (one case = 5 points), one author wrote dev and test, and one
run has no variance estimate.

### Why 15 businesses are still split

Per business split at baseline (new `split_attribution` in the report):
fixed 4; **model abstained 14**; no candidate pair 1 (no `possible` link ever
joined its pieces — a blocking/scoring gap the agent never sees).

Reading the 14 rationales (they are in the result file): they are not failures
of reading. The model finds the matching evidence and then declines, in nearly
the same words each time: "no document explicitly ties the two record sets",
"a matching name and address are not enough", "the registry record has no EIN
and no document links the entity number to the EIN". That is prompt v1 speaking:
it says same_entity "needs a document that explicitly ties the two record sets
together" and that the same name, city or a shared agent "are NOT enough". The
model applied that literally, including to pairs with the identical legal name,
the identical street address and the same principal.

The prompt's standard is therefore stricter than the verifier's. The verifier
(written before any fixture existed) needs compatible names, at most one tax id,
and a quote from a trusted document of one side that states an address, phone or
tax id the other side shows. For the same 20 truly-same pairs the scripted oracle
shows the verifier accepts 13; the model asked for 6. So:

- up to 7 more of these merges are reachable by changing the instructions only;
- the other 7 are refused by the verifier itself (cross_reference 7,
  evidence_authority 7, names_compatible 3) and no prompt can get them through.

### What was changed, and what was deliberately not

**Not changed:** verifier, guard, extractor, thresholds, the default prompt.
The traces also showed an extraction flaw (an email's signature line taken as
the business name, giving the 0.74 similarity) and the guard miss already
logged; fixing either from here would be tuning on held-out cases.

**Changed in `resolve/`:**

1. `service.run_queue` — `on_progress` callback; a crashing investigation is
   recorded as `failed` and the queue continues, stopping after
   `INVESTIGATION_MAX_CONSECUTIVE_FAILURES` (3); optional `max_cost_usd`;
   identity cases are selected again after a pass that merged something
   (`INVESTIGATION_MAX_PASSES` = 3), because a merge turns "B vs C" into
   "A+B vs C" and the old code dropped such a pair as "absorbed". Motivated by
   the count "2 absorbed" in the session-2 held-out run (a count, not an
   answer). Re-measured: on both splits the second pass selects nothing, so
   **no number changed**.
2. `harness.SYSTEM_PROMPTS` — the prompt is versioned; the version is recorded
   in each trace. `v1` is the text of the live run, moved unchanged into a
   dictionary (sha256 `99aa01fb62d3`; there is no earlier copy to diff against,
   the file was never committed). `v2` replaces the identity section with the
   verifier's actual rule and says that the absence of one document carrying
   both identifiers is not by itself a reason to abstain.
   **v2 was written after reading held-out traces. The test split cannot
   validate it, and it has not been run against a model.** The default stays
   v1 (`config.INVESTIGATION_PROMPT`).
3. `db.create_database` / `drop_database` (scratch databases for evaluation).

### Evaluation changes (`evaluation/compare.py`)

- **Isolation.** Every arm of every run gets its own database
  `cmp_<pid>_<arm>`, created empty and dropped afterwards; the database the URL
  points at is never touched. Two evaluations in two terminals, or an
  evaluation and the serving API, cannot truncate each other. (Test:
  `test_every_arm_gets_its_own_database_and_the_given_one_is_not_touched`.)
- **Nothing paid for is lost.** The report is written after every arm
  (default `evaluation/results/compare_<set>_<split>_<time>[_live].json`) and
  contains the live arm's full event traces.
- **Progress.** Two stderr lines per investigation: when it starts, and when it
  ends with the decision, the verifier's verdict and failed checks, turns, tool
  calls, tokens, cost, latency and the arm's running cost and time. The lines
  contain no truth.
- **Meaning.** Under the table, per arm: a `PARTIAL RUN - NOT A FULL
  COMPARISON` line when anything selected was not investigated; recall,
  precision, false merges and exact cases against the baseline with cases fixed
  and broken; which published facts changed; the proposer's decisions against
  the truth separately from what the verifier did with them (including false
  merges proposed / blocked / applied); and for every business split at
  baseline whether it was fixed or where it got stuck (`no_candidate_pair`,
  `two_tax_ids_never_merge`, `candidate_not_investigated`,
  `proposer_abstained`, `proposer_said_different`, `verifier_rejected` with the
  failing checks).
- `--prompt v1,v2` runs one live arm per prompt version on the same records;
  `--fixtures hard2` selects another fixture set; `--max-cost` stops the live
  arm at an estimated spend.

Scripted arms re-run on the new code
(`.venv/bin/python -m evaluation.compare --split test`, and `--split dev`):
identical to session 2 (test: baseline R 0.544, oracle and adversary R 0.781,
0 false merges; dev: 0.657 → 0.970, 0 false merges).

### Frontend (`frontend/`)

React 18 + TypeScript (strict) + Vite 5, no other runtime dependency; built by
a parallel agent and checked in a browser against the real API. Screens:
investigation queue and runs; one run with its stored trace (polled with
`events?after=seq` while running), guard flags, proposal, every verifier check
and the outcome; entity search; entity facts with verdicts, competing claims
and the quoted span highlighted in the source text; an SVG evidence graph.
`npm run build` passes. Checked live: starting a case from the UI against a
slowed scripted adapter on a throwaway database filled the trace turn by turn.
No API change was needed. There are no automated UI tests.

`evaluation/show_run.py` puts a saved run back into the serving database so the
UI shows it: the report's fixture records are ingested again (same seed, same
ids), each stored investigation and its events are inserted as they were, and
each accepted outcome is applied again through the pipeline; the restore is
refused unless the resulting grouping equals the report's. Run on the rescued
live report (`.venv/bin/python -m evaluation.show_run
evaluation/results/live_test_2026-12-19_0215_rescued.json` → "97 records, 52
entities, 26 investigations by model claude-opus-5-5, 444 trace events.
Grouping matches the report."), then viewed in Chrome: investigation #5 shows
"Model run: adapter anthropic, model claude-opus-5-5", 16,784 / 1,047 tokens,
$0.0881, 15.6 s, four model turns, the three quotes, the rationale, five
passing verifier checks and "Outcome: applied" (merge). No page error in the
console. **The serving database now holds that run** (the 170-document fixture
load with scripted traces was replaced).

### Tests

`.venv/bin/python -m pytest` → **166 passed** (150 before): queue progress,
crash recording, stop after repeated failures, cost limit, re-selection after a
merge, per-arm databases, report saved after every arm, progress lines without
truth, partial-run flag, proposer/verifier separation, two prompt arms, prompt
version sent and recorded, and the path a paid run takes (a stand-in behind the
non-scripted interface: cost, tokens, traces and prompt version per arm).

Because the next live run costs money: traces are stored before any scoring
runs, a scoring error is recorded as `analysis_error` instead of losing the
arm, and an error while printing progress is printed and ignored (both tested).
The live path itself was not run from here — no credentials in this shell.

### Contamination record for this session

- Read: the 26 live traces of the held-out split, including the model's
  rationales (which quote test documents), and per-pair grades.
- Changed afterwards in `resolve/`: prompt v2 only (opt-in, unmeasured).
- Everything in item 1 above was written before the live traces were read.
- Consequence: any future number for v2 on the `hard` test split is not a
  held-out number. A second fixture set, `evaluation/fixtures/hard2/`, was
  commissioned from a fresh author for that purpose (see below).

### Known limitations (added this session)

21. **One live run, 20 cases, one model, one prompt.** No repeat, so no spread;
    a second run could land a case either side. Cost is a list-price estimate.
22. The live run's single value-conflict investigation was not captured, so
    the hybrid's published-fact counts here may be off by one fact against the
    table printed in the user's terminal. Claim resolution by a real model is
    therefore still unmeasured.
23. Prompt v2 is unmeasured. Its only legitimate validation is dev, then hard2.
24. The model never proposed anything the verifier refused, so this run says
    nothing about how well the verifier holds against a real model that is
    wrong; only the scripted adversary tests that.
25. 7 of the 20 truly-same pairs are refused by the verifier even for a perfect
    proposer, and 1 split business never reaches the queue. Neither was changed.
26. The `hard` test split is no longer unseen (traces read this session).
27. The observer that saved the traces was a one-off script; it is not needed
    again because the evaluation now keeps its own traces.
28. Frontend: no automated tests; a run that is `running` when the API restarts
    stays `running` (limitation 19) and the UI will poll it forever.

### Second held-out set (`evaluation/fixtures/hard2/`) — first measurement, scripted arms only

Written during this session by a fresh agent that was allowed to read only
`evaluation/fixtures.py` and two dev cases of the first set (for the file
format). 16 cases (2 per category), 90 records, digest `132dff03cb0cee1e`.
What I know about its contents: the author's hand-back table (file name,
category, record count, number of groups, whether the partition is decidable)
and the aggregates below. I have not opened a case file or the author's
generator scripts (`<scratchpad>/fx2/`).
The project `CLAUDE.md` was injected into the author's context by the harness
(it describes the layout and rules, not the matching logic). Still synthetic.

`.venv/bin/python -m evaluation.compare --fixtures hard2 --split all --quiet`
(no model; report in `evaluation/results/compare_hard2_all_2026-12-19_scripted.json`):

| arm | precision | recall | false-merge pairs | businesses split | cases exact | facts correct / wrong / abstained |
|---|---|---|---|---|---|---|
| baseline | 0.971 | 0.284 | **1** | 23 | 2 / 16 | 35 / 12 / 38 |
| hybrid: live model | not run | | | | | |
| scripted oracle (NOT AI) | 0.978 | 0.379 | 1 | 21 | 2 / 16 | 36 / 11 / 38 |
| scripted adversary (NOT AI) | 0.978 | 0.379 | 1 | 21 | 2 / 16 | 36 / 11 / 38 |

This is the most important number of the session, and it is bad news about the
deterministic layer, not about the agent:

1. **The baseline does not generalise to a second author.** Recall 0.284
   (0.544 on the first set's test split), fact precision 0.745 (35 of 47
   published values correct; 0.846 before), 2 of 16 cases exact. The extractor
   was rewritten against the first author's dev cases; the first set's test
   split, by the same author, overstated how well that carried over.
2. **The first false merge on hand-written data.** One record pair of two
   truly distinct businesses is merged by the *deterministic* pipeline (a
   `shared_identifiers_distinct` case). No investigation arm added one: the
   adversary proposed 5 false merges and all 5 were blocked.
3. **Most of the gap never reaches the agent.** Of 23 businesses split at
   baseline, 11 have no candidate pair at all, 8 are refused by the verifier
   even for a perfect proposer (cross_reference 9, evidence_authority 9,
   names_compatible 5), 2 were queued but not reached, and 2 are fixed. The
   ceiling for any model through the current verifier on this set is
   recall 0.379.
4. Guard: 1 of 2 planted injections flagged; nothing from either was used as
   evidence in an applied proposal.
5. Re-selection after merges: 7 queued pairs were absorbed by earlier merges
   and the second pass selected nothing new.

Consequence for the plan: prompt v2 can recover at most what the oracle
recovers. On this set the larger losses are in extraction and candidate
generation, and they should be diagnosed on a *dev portion of new material*,
not by reading hard2. hard2 stays unread; it has now been measured once, in
aggregate, with scripted arms.

29. (limitation) Every earlier statement of the form "precision 1.000 on
    hand-written cases" holds for the first fixture set only.


---

## 2026-12-19 — Session 4: final delivery — extraction, merge guards, budgets, demo, walkthrough

Brief: commit; improve extraction and candidate retrieval on development
material only; address the deterministic false merge with principled
constraints; keep abstention; budgets, token accounting, bounded concurrency,
model selection; finish the console; an end-to-end demonstration; a comparison
and a walkthrough. No paid calls were made in this session (the shell has no
credentials). All data is synthetic.

### 30. Commit
`d1e10ba` on branch `phase-2-investigation` holds everything up to session 3
(166 tests passing at the time). The one live evaluation was measured on that
engine. Nothing was pushed.

### 31. A second development set, because the first one stopped being informative
`evaluation/fixtures/dev2/cases/` — 10 cases, 57 records, written by a separate
author session that saw only the fixture format, in deliberately varied layouts
(dot leaders, pipes, aligned columns, header rows, letterheads, scanned text,
spelled-out states). It is DEVELOPMENT material: it was read freely. hard2 case
files were never opened.

Before any change, `python -m evaluation.compare --fixtures dev2 --split all`
(scripted arms only): baseline precision 1.000, **recall 0.157**, 0 of 10 cases
exact, facts 16 correct / 10 wrong / 24 abstained. Of 70 truly-same record
pairs, 41 shared no blocking key. It reproduces what hard2 showed in session 3
(recall 0.284) with material that may be read: the extractor understood one
author's "Label: value" style and little else.

### 32. Structured extraction (`resolve/extract.py`, `normalize.py`)
A document is now read as structure first — `fields()` yields (label, value
span) for colon, dot-leader, pipe, aligned-column and header-row/value-row
layouts, several pairs on one line, numbered labels — and only then is a label
interpreted. Also: addresses split over two labelled lines, spelled-out state
names, post-office boxes, bullets and icons in front of a value, taglines
between a letterhead name and its address, aliases (`f/k/a`, `d/b/a`) cut from
names, a tax id named in running text, `0`-for-`o` in scanned labels. A test
states what it must still NOT take (a sentence, an agent, a trade name, a case
name, a history row).

### 33. Broader candidate retrieval (`blocking.py`, `matching.py`)
Every distinctive word of a name is a blocking key (`tk:<word>`; trade words
excluded; oversized blocks skipped as before). A pair with related names and
no evidence against it is kept as `possible` (queued for investigation, never
merged). On dev2 the truly-same pairs without a shared key went 41 → 3.

### 34. Merge guards (`matching.py`, `clustering.py`, `config.py`)
Each turns a would-be automatic merge into a `possible` pair; none creates a
merge; the verifier is unchanged.
1. **Anchor.** No equal tax id and no comparable name (similarity < 0.75):
   a shared phone and address is a shared office, not an identity.
2. **Contested identifier.** A phone or premises used under two tax ids by
   similarly named businesses — followed one step through anything else those
   two share — counts for nothing, unless the name picks out exactly one of
   them and is not just a short form of the other's name.
3. **Legal form.** `… LLC` and `… Inc` with otherwise the same name.
4. **One registration.** Two registry file numbers, or two years of formation
   stated by a registry, are never merged by the rules — neither directly nor
   through a chain (the union-find refuses, like for tax ids). A verified
   investigation may still merge them.

History, in order, because it matters for what the numbers mean:
- Guards 1–3 were written from principle and the first dev set. A first
  version of guard 2 cost dev recall (0.657 → 0.552) by demoting truly-same
  pairs; the "name picks out one" exception restored it.
- Structured extraction then produced **3 false-merge pairs on dev2**: a
  listing called just "X Mechanical" merged into the LLC although it fits the
  father's corporation at the same address equally. Guard 2 was extended
  (family, short form). dev2 and the first dev split: 0 false merges.
- The held-out sets were then measured (below, "after extraction"), and showed
  false merges. Guard 4 — planned beforehand, not yet built — was added after
  seeing those aggregates. No held-out case file or per-case answer was read
  to design it; the regression test uses invented documents. dev sets did not
  move when it was added.

### 35. Measured results (scripted arms only; no model was called)
Commands: `python -m evaluation.compare --fixtures <set> --split <split>`;
reports in `evaluation/results/compare_*_2026-12-19_s4a_scripted.json`
(after extraction, before guard 4) and `…_s4b_scripted.json` (final).
Columns: pairwise precision / recall / false-merge record pairs / cases exact.

| set (role) | session 3 engine (`d1e10ba`) | after extraction (s4a) | final (s4b) |
|---|---|---|---|
| dev2, 10 cases (development) | 1.000 / 0.157 / 0 / 0 of 10 | 1.000 / 0.443 / 0 / 1 of 10 | **1.000 / 0.443 / 0 / 1 of 10** |
| hard dev, 16 cases (development) | 1.000 / 0.657 / 0 / 9 of 16 | 1.000 / 0.627 / 0 / 8 of 16 | 1.000 / 0.627 / 0 / 8 of 16 |
| hard test, 20 cases (held out, seen) | 1.000 / 0.544 / 0 / 7 of 20 | 0.969 / 0.544 / 2 / 6 of 20 | **0.969 / 0.544 / 2 / 6 of 20** |
| hard2, 16 cases (held out, unread) | 0.971 / 0.284 / 1 / 2 of 16 | 0.895 / 0.293 / 4 / 2 of 16 | **1.000 / 0.293 / 0 / 2 of 16** |

Published facts (correct / wrong or unsupported / abstained), baseline:
dev2 16/10/24 → 36/6/8; hard dev 43/4/6 → 43/4/6; hard test 44/8 → 42/10/11;
hard2 35/12/38 → 55/11/19.

Scripted oracle (NOT AI — the ceiling for a perfect proposer through the
verifier), recall / false-merge pairs: dev2 0.243 → 0.671 / 0; hard dev
0.970 → 0.925 / 0; hard test 0.781 → 0.763 / 2 (the baseline's); hard2
0.379 → 0.509 / 0. The scripted adversary added no false merge on any set.

Generated benchmark, `python -m evaluation.run --entities 2000 --seed 7
--holdout 500` and `--seed 2002 --profile hard --holdout 500`:

| | session 2 | final |
|---|---|---|
| dev seed 7: precision / recall / false merges | 1.000 / 0.9693 / 0 | 1.000 / 0.9657 / 0 |
| hard seed 2002 | 1.000 / 0.9241 / 0 | 1.000 / 0.9162 / 0 |
| reconciliation precision / coverage (seed 7) | 0.999 / 0.900 | 0.999 / 0.897 |
| incremental ingest p50 / p95 | 1.94 / 2.41 ms | 3.12 / 4.25 ms |
| `possible` edges (seed 7 / 2002) | — | 1,191 / 1,958 |

What these numbers say, including what is unfavourable:
1. **hard2 is clean and better**: the false merge is gone, 20 more facts are
   published correctly, and the ceiling for an investigator rose from 0.379 to
   0.509. Baseline recall barely moved (0.284 → 0.293): on this set the rules
   still merge little by themselves, and 2 of 16 cases are exact.
2. **hard test regressed in precision.** The final engine wrongly merges one
   pair of businesses there (2 record pairs, 1 impure entity) that the session-3
   engine kept apart, and publishes 2 more wrong facts. It appeared with the
   extraction changes and guard 4 did not remove it. **It has not been
   diagnosed**: doing so means reading held-out answers. This is the most
   important open defect.
3. **The guards cost recall where there was no false merge to prevent**: hard
   dev 0.657 → 0.627, generated 0.9693 → 0.9657 and 0.9241 → 0.9162.
4. **Incremental ingest is slower** (p50 1.94 → 3.12 ms): the contested-
   identifier lookup and more blocking keys. A first version did a sequential
   scan (p50 13.7 ms); it was rewritten to use indexes only.
5. **hard2 is no longer a clean hold-out for the merge guards.** It was
   measured three times in aggregate (session 3, s4a, s4b) and guard 4 was
   added between the last two. Its case files remain unread.
6. **The live result belongs to the session-3 engine.** Recall 0.544 → 0.684,
   0 false merges, $1.90 was measured on `d1e10ba`. No model has been run on
   the current engine or on hard2. The results screen shows the live run next
   to its own engine's baseline and labels current-engine rows as such.

7. **The injection guard misses half of the planted injections** (1 of 2
   flagged on each set, n = 2). The unflagged document remains citable, and
   with the current engine one verified, applied proposal of each scripted arm
   cites it on both sets (hard2: 0 in session 3, 1 now, because more pairs
   reach investigation). No false merge came of it — the verifier checks the
   quote against the other side's identifiers — but the guard is a filter,
   not a defence. The live run's report has no injection tally.

### 36. Budgets, accounting, concurrency, model choice (`config.py`, `service.py`, `api.py`)
- **Per run**: steps, tool calls, tokens, timeout (unchanged).
- **Per database**: `INVESTIGATION_BUDGET_USD` (5.00; env
  `RESOLVE_INVESTIGATION_BUDGET_USD`). Spend = sum of estimated cost of
  real-model runs stored in the database, failed runs included (a crashed run
  is charged for the model turns it completed). `POST /investigations`
  answers 409 `budget_exhausted`; `run_queue` stops. Scripted runs cost
  nothing and ignore it.
- **At once**: `INVESTIGATION_MAX_CONCURRENT` (2); a lock makes "count, then
  open" one step; over the limit → 429 `too_many_running`. Worst case past the
  budget: 2 runs already in flight, each bounded by the per-run token limit.
- **Model**: `RESOLVE_INVESTIGATION_MODEL`, or `model` per request; only
  models on the price list can be chosen (422 `unknown_model`).
- **Accounting**: cache-read and cache-write tokens are stored per run;
  `GET /investigations/usage` gives totals by model. Cost stays an upper-bound
  estimate from list prices (cache discounts ignored).
- **Interrupted runs**: at startup, runs left `running` longer than the per-run
  timeout are closed as `failed / interrupted` (they used to stay forever).
All of it is tested with scripted and stand-in adapters; none of it has been
exercised against the paid API.

### 37. Demonstration and console (`demo/`, `frontend/`)
`demo/` holds one hand-written synthetic business in two record sets (old
address with a tax id; new address without). Act 1: the investigation
abstains — a name is not enough. Act 2: a registry change-of-office filing is
ingested through `POST /records`. Act 3: the same question is re-opened (its
fingerprint changed), the filing's line naming the old address is cited, five
verifier checks pass, the entities merge, and the profile's facts change.
Verified in Chrome against the real API on the final engine with the
rule-based stand-in (`scripted:rule-based`, labelled SCRIPTED — not AI):
abstained → ingested as record 10 → applied; merged entity has 7 records; no
console errors. **Not verified: the same three acts with a real model.**
Console additions: add-evidence form, usage/budget strip, model picker,
measured-results screen (`evaluation/summary.py` → `frontend/public/measured.json`,
aggregates only), demo guide, refusal messages. Seen in a browser: 429. Not
seen in a browser: 409, 503, 422 (coded; 422 and 409 are covered by API tests).

### 38. Limitations added or confirmed this session
30. One wrongly merged business pair on the hard test split (see 35.2).
31. `registered office` is treated as the business's address; in some states
    it is the agent's. Guard 2 covers the case where tax ids reveal it.
32. Guard 2 needs tax ids on record to know that an identifier is shared;
    guard 4 needs registry numbers or dates. Two look-alike entities with
    neither are still merged by name + address.
33. Free prose is still not extracted (an e-mail saying "I run X Marina").
34. `GENERIC_NAME_WORDS` is a hand-made list.
35. The budget counts estimated, not billed, cost, and is per database.
36. The verifier still rejects true merges that have no cross-reference in an
    authoritative source — by design; it is why the oracle stops at 0.509 on
    hard2.

---

## 2026-12-19 — Session 5: the remaining false merge, an integration client, a live-ready demo

Brief: diagnose the remaining false merge (retiring the test split if needed),
fix it with a regression test, record the contamination; an external client
over the real HTTP API; verify idempotency, duplicate ingestion, incremental
updates and provider failure; make the demo show reconciliation *and*
abstention and ready it for a real model on an isolated database; integration
section in the walkthrough; final review; commit. **No paid call was made in
this session** (this shell has no credentials). All data is synthetic.

### 39. The false merge on the first set's test split — root cause

Diagnosed by reading held-out material (see the contamination record, §40).
Case `17_shared_address_castellano…`: a loan application for one company that
contains a table of its *affiliates*:

```
Borrower: <company A>, Inc.              Tax ID <A's id>
...
SCHEDULE OF AFFILIATED ENTITIES (not borrowers)
Name                Tax ID        Ownership      Relationship
<company B> LLC     <B's id>      ...            ...
```

The record was extracted with **B's tax id** and the name
`"<company A>, Inc.              Tax ID <A's id>"`. An equal tax id is +12, so
the application merged with B's records (edge: tax id equal, name similarity
0.46, address equal; score 11.0). It was not a matching or clustering error:
the matcher did what an equal tax id tells it to do. Two extraction defects,
both introduced in session 4 with structured extraction:

1. `fields()` read a header row plus the row under it as fields **of the
   document**, wherever the table stood. A table row describes one thing; here
   it described someone else.
2. On a colon line, a second pair without a colon (`… Inc.      Tax ID 23-…`)
   was not split off, so the borrower's own tax id was never read (first
   occurrence wins) and it polluted the name.

The session-3 engine did not have the defect because it did not read tables at
all — which is also why it had no false merge there.

Fix (`resolve/extract.py`; nothing in matching, clustering or the verifier changed):

- **A table row is a unit.** `fields()` now yields a `row` number with every
  cell of a header-row table. If the row has a name cell and the document has
  already named a different business (similarity < `MATCH_MIN_NAME_SIMILARITY`),
  the whole row is about someone else: none of its cells is taken, and the
  fallback searches for a lone tax id or phone skip that line too. A table in
  a document that has not named anyone yet (a registry search result) is read
  as before.
- **A trailing labelled value on a colon line is its own field**:
  `Label: value      Known Label 12-3456789` (2+ spaces, a known label of at
  most three words, a value containing a digit).
- **A labelled tax id is not trusted when a different one is stated earlier in
  the document**: the record then gets no tax id. Missing costs recall; a wrong
  one merges two companies.

Regression tests, all on invented documents (an invented printer and its
invented affiliate; no fixture text): three in `tests/test_normalize_extract.py`
(the table is not lent to the document; the row is skipped even when it holds
the only labelled tax id, while a table about the document's own subject is
still read; a labelled tax id after a foreign one is dropped) and one end to
end in `tests/test_matching_clustering.py` (the borrower's application and the
affiliate's transcript stay two entities, each with its own tax id). The second
extraction test was written before its fix and failed first: the fallback
"exactly one tax id in the document" search still picked up the skipped row.

### 40. Contamination record for this session

- **Read:** one case file of the first set's **test** split
  (`evaluation/fixtures/hard/cases/17_…json`: its application document), and
  the output of a diagnostic script that lists false-merge record pairs with
  their edges for the whole split (only that case had any). Authorised by the
  user for this purpose.
- **Changed afterwards in `resolve/`:** `extract.py`, as described in §39.
- **Consequence:** the `hard` test split is **retired as held-out data**. With
  session 3 (traces read) and now this, every number the session-5 engine
  produces on it is a development number. `CLAUDE.md` rules 11, 12 and 16 say so.
- **Still valid:** the live result (recall 0.544 → 0.684, engine `d1e10ba`)
  was measured before either reading and is unaffected — for that engine.
- **`hard2`** (second set): its case files are still unread. It was measured a
  **fourth** time in aggregate, after this engine change — a change developed
  on the first set only, so this measurement is the nearest thing to an unseen
  test of the fix. It is still not a clean hold-out (four looks, an engine
  change between each; the guard added in session 4 was a reaction to look 2).
- No fixture text, case id or truth value was copied into `resolve/` or into a test.

### 41. Measured results (scripted arms only; no model was called)

`python -m evaluation.compare --fixtures <set> --split <split> --quiet --out evaluation/results/compare_<set>_<split>_2026-12-19_s5_scripted.json`

| set | engine | precision | recall | false-merge pairs | cases exact | facts ok / wrong / abstained | scripted oracle recall (NOT AI) |
|---|---|---|---|---|---|---|---|
| dev2 (development) | session 4 `890132b` | 1.000 | 0.443 | 0 | 1 of 10 | 36 / 6 / 8 | 0.671 |
| | session 5 | 1.000 | 0.443 | 0 | 1 of 10 | 36 / 6 / 8 | 0.671 |
| first set, dev split | session 4 | 1.000 | 0.627 | 0 | 8 of 16 | 43 / 4 / 6 | 0.925 |
| | session 5 | 1.000 | 0.627 | 0 | 8 of 16 | 43 / 4 / 6 | 0.925 |
| first set, test split (**development from now on**) | session 3 `d1e10ba` | 1.000 | 0.544 | 0 | 7 of 20 | 44 / 8 / 11 | 0.781 |
| | session 4 | 0.969 | 0.544 | **2** | 6 of 20 | 42 / 10 / 11 | 0.763 |
| | session 5 | 1.000 | 0.561 | 0 | 7 of 20 | 44 / 8 / 11 | 0.781 |
| second set (unread; 4th aggregate look) | session 3 | 0.971 | 0.284 | 1 | 2 of 16 | 35 / 12 / 38 | 0.379 |
| | session 4 | 1.000 | 0.293 | 0 | 2 of 16 | 55 / 11 / 19 | 0.509 |
| | session 5 | 1.000 | 0.302 | 0 | 2 of 16 | 55 / 11 / 19 | 0.517 |

- The false merge is gone and nothing else moved on the two development sets.
- Recall rose slightly on the test split (0.544 → 0.561) and on the second set
  (0.293 → 0.302): trailing labelled values (a phone, a tax id) are now read.
- Scripted adversary: no false merge added on any set.
- Injection guard: unchanged — 1 of 2 planted injections flagged on the first
  test split and on the second set; on both, a scripted arm's applied proposal
  cites the unflagged document. No false merge resulted.
- The second-set run was made before the write-lock change of §42. That change
  does not touch decisions: the three readable sets were measured before and
  after it and every score in the saved reports is identical. The second set
  was deliberately not measured a fifth time.

`python -m evaluation.run --entities 2000 --seed 7 --holdout 500`: precision
1.000, recall 0.9657, 0 false-merge pairs; reconciliation precision 0.9992,
coverage 0.897; incremental p50 2.43 ms, p95 3.51 ms.
`… --seed 2002 --profile hard --holdout 500`: precision 1.000, recall 0.9162, 0
false-merge pairs; reconciliation precision 0.9977, coverage 0.821; incremental
p50 2.41 ms, p95 3.47 ms. Entity-resolution and reconciliation figures are
identical to session 4. **The latencies are noisy:** a first pair of runs in
this session, while other work was running on the machine, printed p50 2.99 /
p95 6.32 ms and 3.00 / 4.31 ms; session 4 printed 3.12 / 4.25 and 3.31 / 4.47.
Read them as "about 3 ms", not as an improvement.

Each saved report belongs to one engine version (the tag in its file name);
`evaluation/summary.py` now carries that mapping and the console's results
screen shows, per set, one line per engine version.

### 42. Ingestion: idempotency, duplicates, concurrency (`pipeline.py`, `api.py`)

Checked over real HTTP by `tests/test_integration_client.py` (a uvicorn server
on a socket, a standard-library client):

- **Same document again** → `created: false`, same record and entity, identical
  facts, `/stats` unchanged. (Existed; now also tested over HTTP.)
- **Same id, different text** → was silently answered "already stored" with the
  old text. Now **409 `document_conflict`** with both content hashes; nothing
  changes. Stored documents are immutable because evidence spans point into
  them; a revised document needs a new `external_id`.
- **The same documents from 8 workers at once** (30 requests, 5 documents) →
  5 records, the same entities as one worker. This needed a change: canonical
  writes (`ingest_incremental`, `resolve_all`, `merge_entities`,
  `apply_claim_resolution`) now take one PostgreSQL advisory lock
  (`config.WRITE_LOCK_KEY`) for their transaction, so writers are applied one
  after another. Before, two identical requests in the same instant could both
  pass the "already stored?" check and one failed on the unique constraint.
  Reads are not affected. One writer at a time is a throughput ceiling for
  incremental ingest, set by the per-record time measured in §41; bulk loads
  use `run_batch`. The ceiling itself was not measured.
- **Incremental update** → new evidence joins one entity, only that entity is
  recomputed, the question about it re-opens, and after a verified merge a
  formerly `INSUFFICIENT_EVIDENCE` fact is resolved.
- **Provider failure** (a stand-in adapter whose every call raises the
  retryable error) → the run retries, ends `completed / model_error`, no
  proposal, no entity or fact changed, nothing left `running`, and ingestion
  keeps working. **No credentials** → 503 `investigation_unavailable`,
  profiles still served.

### 43. External integration client (`integration/`)

`integration/client.py`: a client for the HTTP API using only the standard
library (`urllib`, `json`); it imports nothing from `resolve`.
`integration/onboarding_service.py`: an example consumer — a client's
onboarding service that sends its documents (each one twice, as after a
retry), reads the canonical profile without ever turning an abstention into a
value, optionally asks for investigations and survives every refusal, sends
later evidence, and writes what it would store (values with evidence, plus a
manual-review list). Bundled documents are synthetic. Tested end to end over
HTTP with the rule-based stand-in: 1 business found in two record sets, an
abstention, new evidence, a verified merge, and a look-alike listing that
stays apart.

### 44. Demonstration: reconciliation and abstention, ready for a real model

- **Counter-example added** (`demo/scenario.py`): a sailmaker with a look-alike
  listing in another town (an identity question no document decides) and two
  tax transcripts with different receipts for one year (a value conflict of
  equal authority: `UNRESOLVED`). With the stand-in both investigations
  abstain; entities and facts are unchanged afterwards (tested).
  For a value conflict the verifier additionally requires *new* evidence, so
  even a model that picked a figure could not change it.
- **Isolated database:** `demo.load` and `demo.serve` take `--pgdata DIR` (a
  separate embedded PostgreSQL) and `demo.serve` takes `--port`; the budget
  comes from `RESOLVE_INVESTIGATION_BUDGET_USD` and is printed at start.
- **`demo/acts.py`:** the acts from a terminal, over HTTP, through
  `integration/client.py`. It reports what the API answered and decides
  nothing. Against a server with a real model it starts nothing without
  `--confirm-live` (tested with a stand-in that fails the test if called).
- Rehearsed with the stand-in on its own database and ports (API 8790, budget
  $1.00, console 5191): act 1 abstained → act 2 stored as record 13, question
  re-opened → act 3 applied, 5 of 5 verifier checks, entity 1 has 7 records →
  counter-example: 2 abstentions, "UNCHANGED". Seen in Chrome on a snapshot of
  the committed frontend: the same sequence through the demo guide, the
  measured-results screen with the engine history, the budget strip showing
  "$0.0000 of $1.00"; no application errors in the console.
  **Not verified: any of this with a real model.** *(Superseded later the
  same day: the user ran it with a real model, §46.)*
- While this session ran, a second session was restyling `frontend/` in the
  same working tree. This commit contains only this session's changes
  (`api.ts`, `DemoGuide.tsx`, the engine-history table in `MeasuredPage.tsx`,
  `measured.json`); the visual review was done on that state, not on the
  restyled one.

### 45. Limitations added or confirmed this session
37. The first set's test split is no longer held out (§40). The only set whose
    cases are unread has been measured four times.
38. The row rule needs the document to have named its subject *before* the
    table, and the row to have a name cell. A foreign table that comes first,
    or has no name column, is still read as the document's own.
39. A document that states two tax ids with the foreign one first now gets no
    tax id at all — safe, and a loss of recall.
40. One writer at a time (§42). No queue, no retry-after header.
41. `document_conflict` means a corrected document must get a new id; there is
    no versioning of documents and no way to retract one.
42. The integration client has no authentication because the API has none.
43. ~~The demonstration with a real model has still not been run; the counter-
    example's outcome with a real model is expected (the verifier cannot apply
    a change there) but unobserved.~~ *Superseded: run once by the user, §46.
    What that run does not show is in §47.*

### 46. Live demonstration with a real model (run by the user; not a benchmark)

After commit `d5fe2a9` the user ran the demonstration with a real model, in
their own terminal with their own credentials, using the commands of
`WALKTHROUGH.md` §9 (isolated database `~/.cache/resolve/pgdata-demo`, port
8790, budget $1.00):

```bash
.venv/bin/python -m demo.load --pgdata ~/.cache/resolve/pgdata-demo
RESOLVE_INVESTIGATION_BUDGET_USD=1.00 .venv/bin/python -m demo.serve \
    --pgdata ~/.cache/resolve/pgdata-demo --adapter live --port 8790
.venv/bin/python -m demo.acts --base-url http://127.0.0.1:8790 --confirm-live \
    --out evaluation/results/demo_live_2026-12-19_1524.json
```

**This is a demonstration, not an evaluation.** One hand-written scenario
(`demo/scenario.py`), written by the same author as the engine, with intended
outcomes known in advance. There is no truth file and nothing is scored: it
yields no recall, precision or false-merge figure, and it is not added to, or
compared with, any row of §35 / §41 or the live evaluation of session 3.

What was recorded (model `claude-opus-5-5`, adapter `anthropic`, prompt `v1`,
2026-12-19 15:24:07 – 15:24:57 local time):

| # | step | question | outcome | turns | tool calls | quotes cited | latency | est. cost |
|---|---|---|---|---|---|---|---|---|
| 1 | Act 1 — before the new filing | identity, entities 1 and 2 | **abstained** | 5 | 13 | 2 | 12.9 s | $0.111868 |
| — | Act 2 — `POST /records`, the change-of-office filing | — | stored as record 13 | — | — | — | — | no model |
| 2 | Act 3 — the same question again | identity, entities 1 and 2 | **applied** (merge; kept 1, absorbed 2) | 4 | 14 | 5 | 13.8 s | $0.097208 |
| 3 | Counter-example — look-alike listing in another town | identity, entities 3 and 5 | **abstained** | 5 | 9 | 0 | 9.8 s | $0.087744 |
| 4 | Counter-example — two tax transcripts that disagree | value, reconciliation 11 | **abstained** | 3 | 6 | 0 | 12.7 s | $0.051164 |

- **Act 3, verifier:** 5 of 5 checks passed — `evidence` (5 accepted quotes),
  `cannot_link` (at most one tax id across both sides), `names_compatible`
  (similarity 1.00, needs 0.75), `cross_reference` (the filing's line naming
  the old address), `evidence_authority` (the cross-reference comes from a
  source trusted for relationships). Basis `third_party`. Only then did
  `pipeline.merge_entities` run.
- **Afterwards:** entity 1 holds 7 documents; 13 records, 4 entities; the
  revenue fact of the counter-example is still `UNRESOLVED` (1 unresolved
  fact); the runner's own check reports the counter-example entities and
  facts unchanged; no question is left in the queue.
- **Spend, as recorded by the server:** $0.347984 of the $1.00 budget, 4
  investigations (mean $0.087); 68,281 input tokens, 3,743 output tokens,
  28,103 cache-read and 3,728 cache-write tokens. The four per-run costs sum
  to the total. These are list-price estimates from
  `config.MODEL_PRICES_PER_MTOK`, not an invoice.
- **In act 1 the model cited two quotes and still abstained** (both record
  sets give the same formation date; it judged that not enough to tie them
  together). In the two counter-example runs it cited nothing and abstained.
  No proposal was rejected by the verifier in this run, so the rejection path
  was not exercised by a real model here.

Where each statement comes from:

- `evaluation/results/demo_live_2026-12-19_1524.json` — written by
  `demo/acts.py` during the run: outcomes, per-run cost, the usage record.
- `evaluation/results/demo_live_2026-12-19_1524_detail.json` — captured
  afterwards by the engineer from the still-running demo server with **GET
  requests only** (`/investigations/availability`, `/investigations/usage`,
  `/stats`, `/investigations/queue`, `/investigations/{1..4}` and their
  `/events`, `/entities/1`): the proposals, verifier checks, turn and tool-call
  counts, latencies, the full traces, and the 7 documents of entity 1. The
  usage record was identical before and after the capture: no investigation
  was started and no model was called by the engineer.
- `.venv/bin/python -m evaluation.summary` puts both into
  `frontend/public/measured.json` under `live_demonstrations`, separate from
  the evaluation `sets`, marked `is_benchmark: false`.

**Engine attribution.** Neither file records a commit. The basis for
attributing the run to `d5fe2a9` is: the commit was made at 04:22:29 on
2026-12-19; the server process that answered the run was started at 15:23:53
the same day from this working tree; and `git status` showed no uncommitted
change under `resolve/`, `demo/` or `integration/` when the detail was
captured. `summary.ENGINES` now names the session 5 engine by its commit.

No engine, prompt, verifier or scenario file was changed after this run. The
changes in this step are documentation, `evaluation/summary.py`, the two
result files and one test (`tests/test_demo.py`: the summary keeps a
demonstration apart from the evaluation sets, gives it no quality score, and
its per-run costs add up to the recorded total). `.venv/bin/python -m pytest`
→ 206 passed (205 before). No model was called in this step.

### 47. What the live demonstration does not show
44. It is **one run of four investigations** on one scenario. The model is not
    deterministic; a second run could differ, and no variance is known.
45. **The outcomes were the designed ones**, and the scenario was written by
    the engine's author to produce them. The rule-based SCRIPTED stand-in
    reaches the same four outcomes in rehearsal (§44), so the outcomes alone
    do not distinguish a model from a script; the difference is in the trace
    (the model chose its own tool calls and wrote its own rationale).
46. It says **nothing about recall, precision or false merges**. There is
    still no model evaluation on the current engine, on the second fixture
    set, or with prompt v2, and no clean hold-out (item 37 is unchanged).
47. For the value conflict, the verifier would have refused a change anyway
    (it requires new evidence), so that abstention does not test the model's
    judgement against the verifier.
48. Cost accounting, including cache tokens, has now been recorded on real
    calls once, and stayed under the budget. The refusals (409
    `budget_exhausted`, 429 `too_many_running`, 422 `unknown_model`) and the
    non-default models are still tested with stand-ins only, and the
    estimate has not been compared with an invoice.
49. The run went through `demo/acts.py` over HTTP. **The engineer has not
    reviewed the console with a real model**; the browser review of §44 was
    done with the stand-in.
50. `demo/acts.py --out` saves outcomes and costs only. The traces exist in a
    file only because the server was still running and they were read out
    afterwards; a later `demo.load` would have deleted them. The saved files
    do not record the engine commit themselves.

## 2026-12-19 — Session 6: demonstration video and release preparation

### 48. Live demonstration recorded through the console (not a benchmark)

The user authorised at most two paid investigations for a product video. They
were started by `video/capture.py`, which drives the guided view in a browser,
against a fresh demo database (`demo.serve --adapter live`, port 8792, budget
$1.00):

```bash
python video/capture.py --ui http://localhost:5191 --out out/capture --expect live --confirm-live
```

One take, nothing retried. Model `claude-opus-5-5`, adapter `anthropic`:

| # | step | outcome | tool calls | quotes cited | latency | est. cost |
|---|---|---|---|---|---|---|
| 1 | identity question, before the filing | **abstained** | 12 | 0 | 10.3 s | $0.087476 |
| — | `POST /records`, the change-of-office filing | stored as record 13 | — | — | — | no model |
| 2 | the same question again | **applied**, 5 of 5 verifier checks | 13 | 4 | 11.6 s | $0.092716 |

Total $0.180192 (`GET /investigations/usage`; a list-price estimate). Both runs
are stored in `evaluation/results/demo_video_2026-12-19_1830.json`. `resolve/`,
`demo/` and `integration/` are identical to commit `d5fe2a9`
(`git diff --stat d5fe2a9 70af386 -- resolve demo integration synth` is empty).

This is the same scenario as §46 and everything in §47 applies to it: the
outcomes were the designed ones, nothing is scored, and it gives no recall or
precision. It does settle item 49: the console has now been used with a real
model. The result files of this recording are not part of
`frontend/public/measured.json`.

The selectors and timing were rehearsed first against the SCRIPTED stand-in on
a separate throwaway database; none of that footage is in the video. In the
video, time is shortened only while the model works (1.5x and 1.65x), and the
shots say so.

### 49. Release check

No key, credential, email address or home path was found in any file of any
commit. Three temporary-directory paths in this log were replaced
by `<scratchpad>`. `README.md` was rewritten: it still said the demonstration had
not been run with a real model.

## 2026-12-19 — Session 7: repository release (documentation only)

No engine, prompt, verifier, scenario or interface file was changed, and no
model was called.

### 50. Reproducibility check from a clean clone

- `uv.lock` and `.python-version` were added. Until now the Python dependencies
  were unpinned. `uv sync --extra ai`, then `.venv/bin/python -m pytest` → 206
  passed. Without `--extra ai` three tests fail, because they import the
  Anthropic SDK. `npm ci && npm run build` passes.
- The rehearsal was run from the clone with the commands in `README.md` (on
  other ports, with its own database): one abstention, one verified merge, two
  abstentions, nothing spent.
- `python -m evaluation.run --entities 2000 --seed 7 --holdout 500`, three runs:
  precision 1.000, recall 0.965691, 0 false-merge pairs, reconciliation
  precision 0.99915, coverage 0.897297. Identical to `scale.json`.
- **The incremental latency in the documentation did not reproduce.** The same
  three runs printed p50 11.27 / 11.32 / 11.34 ms and p95 12.42 / 12.88 /
  12.85 ms. The saved run in `scale.json` says 11.04 / 12.42 ms, while
  `WALKTHROUGH.md` and `ARCHITECTURE.md` still said "about 3 ms" (§41). It is
  not a regression between the last two engines: two runs each of `890132b` and
  `d5fe2a9` printed p50 11.22, 11.19 and 11.25, 11.40 ms. Other processes were
  running on the machine. The cause was not found; both documents now give the
  saved figure.
- `npm audit` reports two advisories (one moderate, one critical) in the
  development server (`vite` 5 and its `esbuild`), none in what is shipped to
  the browser. The fix is a major version upgrade, which was not made here. The
  development server listens on localhost only.
