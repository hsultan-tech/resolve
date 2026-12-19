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
12. **No AI component exists yet.** Nothing in this repository was produced by a model at runtime.

### Next (in plan order)

1. Harder negatives in the generator (same name + same address + no tax ID;
   successor entities; shared phone) so precision is actually stress-tested.
2. Investigation harness for `UNRESOLVED` items **and `possible` edges** — the
   measurements say the second is where the value is (split relocations).
   Free-text notes must be added to the generator first, otherwise there is
   nothing for a model to find that rules cannot.
3. React + TypeScript investigation UI over the existing API.
4. Stable entity IDs across batch runs; connection pool.
