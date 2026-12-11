# Harsh progress

**Author:** Harsh Chaudhari (B24CM1027)
**Role:** M2: catalogue, retrieval, quotes, stock read model, Parquet compaction and query benchmarks
**Brief:** [05_HARSH_CHAUDHARI.md](../specs/05_HARSH_CHAUDHARI.md)
**Status date:** 11 December 2026
**Branch:** merged to `main` in PRs #3, #4, #8 and #10; later work is on `harsh` until merged

Results: [experiments.md](experiments.md). What teammates need: [handoff.md](handoff.md). How the
relevance labels were made: [relevance_labels.md](relevance_labels.md).

`Real` means checked against real PostgreSQL, the real source file or the real publisher.

## 11 December: search quality and SSD re-measurement

Local branch `harsh/search-eval`, not pushed:

- **Fix:** `vector_exact` no longer reports `exhausted` before every eligible listing is returned
  (`edb9d67`, with a test that failed before the fix).
- **Refreshed relevance pool:** 945 rows at `25ba082`, `hybrid_ann` pooled, every earlier row kept;
  per-query rankings saved. [relevance_labels.md](relevance_labels.md)
- **LLM-judged labels, checked against ESCI human labels (κ = 0.60** on 332 test pairs over 61
  queries). Two more judges on every row: Gemini 3.6 Flash (ESCI κ 0.63) and Gemma 4 31B (0.57);
  κ 0.93 to 0.98 between any two label sets on the pool. [llm_judge.md](llm_judge.md)
- **Paired tests** ([experiments.md](experiments.md) §8b): only `lexical` over `filter_only` is
  significant. Hybrid vs lexical and HNSW vs exact cannot be separated on these 36 queries; 23 of
  them score 1.0 in all three modes. Every other label set gives the same significance calls.
- **20 harder queries** (§8c), committed before any search: hybrid − lexical +0.16 to +0.19 under
  the three judges; Holm p 0.057 under the primary labels, 0.025 and 0.009 under Gemini and Gemma.
- **SSD re-measurement at the current code** (§§2b, 6a): O2's p50 gain holds; HNSW is still not
  adopted, but its p99 is now better than exact's.
- **Checks:** 91 passed, 0 skipped (at `8ec3db8`), in `test_judge`, `test_significance`, `test_ann_summary`,
  `test_stress`, `test_relevance_live`, `test_search_live` and `test_vector_search_live`, against
  PostgreSQL 18.6 on the SSD with `CATALOG_TEST_DATABASE_URL` set. Later judge-only changes: 26 passed
  in `test_judge`, `test_significance` and `test_ann_summary` at `ca89ad4`; the live tests were not
  rerun because those changes do not touch search.

`configs/evaluation.yaml` is unchanged (`label_sha256` stays unset), so none of this is an official
evaluation result.

## 16 November: load, stress and failure tests

[LOAD_AND_STRESS_TEST.md](LOAD_AND_STRESS_TEST.md) records a load and stress test of the running
prototype at `2d467c6`, owner-run on one laptop (not the §8 W-PIPE protocol):

- Checkout: about 2.2 to 2.7 purchases/s at most, no failed purchase at any of 1, 4, 16 and 32
  concurrent shoppers. Catalogue search p50 106 ms at one client, about 8 searches/s at most.
- Correctness after the load: 818 orders, stock on 288 products and 416 Gold rows reconcile
  exactly. Retry storm, double click and 25/50/100 buyers of one product: all correct.
- Failure and recovery: 8 of 8 scenarios passed, 97 of 97 checks.
- Limits found: PostgreSQL (0.5 CPU) saturated in every phase; the store search box loses
  throughput under concurrency; events wait about 47 s in the outbox under sustained load; the
  conversation container ran out of memory (128 MiB) once. Reported to the owners, not changed.

## 12 November: prototype deliverables

| Deliverable | Where | Checked by |
|---|---|---|
| Data-information sheet | [DATA_SHEET.md](DATA_SHEET.md) | Committed manifests; prototype import; exact SKU-list comparison of catalogue, Inventory and projection (19,920 each, identical) |
| Optimization comparison, I0 row inserts vs I1 COPY | [IMPORT_COMPARISON.md](IMPORT_COMPARISON.md) | Fresh owner run at clean `348ec34` on the SSD: staging 3.74 → 1.13 s, total 11.81 → 9.26 s, identical digests in all 6 runs. Owner-run, not the shared-runner evaluation |
| Three demonstration searches | [DEMO_SEARCHES.md](DEMO_SEARCHES.md) | Real client on the prototype after projection readiness |
| Evidence bundle for Vichitr | `artifacts/prototype-evidence-20261112.tar.gz` (git-ignored) | Manifests, profile, import and seed results, query plans, commands, provider-review receipt, rehearsal |

Deferred, as agreed: human relevance labelling, ANN/vector expansion, more optimization variants and
new compaction experiments. The rule-generated relevance labels stay diagnostic.

## Task status

M4 follow-up, 8 November (on `vichitr` until merged): the real-broker T-09 file
now has four passing cases, including actual rebalance and process death before
offset commit. The catalogue API/stock worker/new shared outbox relay also passed
an isolated real HTTP/SQL/Kafka Compose smoke. The missing-outbox HTTP fixture was
already corrected on 4 November. The evidence-path assumption in the PostgreSQL
test's provider is now corrected; this does not claim a new full-suite pass.
See [Vichitr's progress](../vichitr/progress.md) for raw evidence and limitations.

| Task | Deliverable | Status | Checked by |
|---|---|---|---|
| H01 | Real CSV ingestion, normalization, staging and promotion, hashed manifests | Real; pinned manifests in `data/catalog/flipkart-v1-3a401f32ca99379f8298ce42/` | `test_real_source.py`, `test_import_live.py`, full CLI run below, [handoff evidence](handoff.md#manifests-and-projection-evidence) |
| H02 | Authoritative prices, idempotent quotes, internal lookup, price update | Real PostgreSQL and Aditya's real outbox; M4's new `catalog-relay` Compose binding passed isolated Kafka delivery on 8 November | `test_quotes_live.py`, `test_price_live.py`, `test_outbox_live.py`; M4 Compose evidence |
| H03 | Exact retrieval with hard filters; five search modes; 50 frozen queries | Real PostgreSQL and Aditya's real outbox | `test_search_live.py`, `test_vector_search_live.py`, `test_outbox_live.py`, 0 violations in every experiment |
| H04 | Stock consumer, read model, projection wait, freshness receipts, seed audit for the runner | Real PostgreSQL with records through the real codec. M4 verified the normal path and all four broker fault cases | `test_projection_live.py`, `test_projection_kafka_live.py`; [Vichitr's run](../vichitr/progress.md) |
| H05 | I0/I1, B0/O2/P1, exact/HNSW | Owner runs done, with import and search repeated on the SSD; runner bindings and the independent W-SEARCH audit ready; **official runner NOT_RUN** | [experiments.md](experiments.md) §§1–6, `test_runtime_live.py`, [9 November checks](handoff.md#checks-on-9-november) |
| H06 | Compaction candidates, Q1–Q6 through the real publisher, warm and cold series, compaction fault boundary, frozen W-ANALYTICS layouts | Owner run done on a synthetic fixture; layout freeze and audit ready; **frozen snapshot from Vichitr and official runner NOT_RUN** | `tests/analytics/`, [experiments.md](experiments.md) §7 |

## Evaluation items I own

| Item | Status | Evidence |
|---|---|---|
| D-01 profile | Real | `catalog profile`: 20,000 rows, full-file accounting |
| D-02 normalization | Real | `catalog verify`: 19 of 19 assertions passed; 19,920 active, 78 inactive, 2 superseded |
| D-03 import twice, interrupt, resume | Real | `test_import_live.py`, including process death at named boundaries |
| D-04 W-IMPORT I0/I1 | Owner run; official NOT_RUN | Identical digests, [experiments.md](experiments.md) §2 |
| T-04 layouts | Owner run on a synthetic fixture | Identical query results across layouts |
| T-06 retrieval | Owner run; official NOT_RUN | Plans, recall by stratum, 0 hard-filter violations |
| T-09 projection | Normal path: 19,920 SKUs projected on 6 November. Ordering/duplicate/conflict, actual rebalance and crash-before-offset cases passed on M4's broker on 8 November | [Vichitr's progress](../vichitr/progress.md); command in [handoff.md](handoff.md#vichitr) |

## Full CLI run on the real file

`catalog profile`, `catalog import --load-mode copy` and `catalog verify` all exited 0:

| Fact | Value |
|---|---|
| Source SHA-256 | `56f8f699c9e847356666c2eab3c3ab1244340f6a98ad08e39ea2199ebe993ad1` |
| Dictionary SHA-256 | `a7d381e90986b23f801eca537a689f2d3e056fa0b58040ecb7c182e2be2f9943` |
| Dataset revision | `flipkart-v1-3a401f32ca99379f8298ce42` |
| Canonical digest | `d87f57e638ee1ab75743338516c4cfc1a2acfcc68d8f5493f828e7cfeb9e2bba` |
| Normalized manifest hash | `0d214b4f88f928c9530f7f5838323c08fe2abfa5fc530c07020207c716a9e35b` |

## Tests

Full suite on 9 November, on `main` after PRs #12 and #13 plus this work, with real PostgreSQL for the
catalogue and analytics tests: **1,894 passed, 352 skipped, 0 failed**. The skips are tests that need
a Kafka broker, Docker or services unavailable on this machine, including my T-09 broker test, which
Vichitr ran on his broker on 8 November.

## NOT_RUN, and why

| Item | Why | What it needs |
|---|---|---|
| Official W-IMPORT, W-SEARCH, W-ANALYTICS through the P9 runner, frozen limits | My bindings are in `pipelines/catalog/runtime.py` ([handoff](handoff.md#runner-bindings)); the execution machine, enforced resources, other owners' bindings and all-owner reviews are still missing | The final Linux machine and the team's reviews |
| Catalogue events reaching Kafka | Closed by M4's isolated Compose smoke on 8 November | Adopt the `catalog-relay` service from `vichitr` |
| T-09 edge cases on a real broker | Closed by M4's four-case broker pass on 8 November | Preserve the raw fault evidence |
| `infra/compose.catalog.yaml` running | Closed for isolated synthetic API/worker/relay startup and round trip on M4's Docker stack | Whole-business/performance acceptance remains separate |
| Human-judged relevance | The labels are rule-derived, and Jaineel decided on 8 November that their scores are diagnostic only ([relevance_labels.md](relevance_labels.md)) | A hand-reviewed label file |
| HNSW and hybrid search at 10× | The clone fixture has no vectors | Clone vectors too |

## What changed the plan

1. **The statistics bug.** Measurements showed a 60 ms-per-statement penalty for the first minute after
   every load. The cause was a missing `ANALYZE` in the real pipeline as well as the harness. It is
   fixed in `deb084d`, and every catalogue experiment was rerun. See
   [experiments.md](experiments.md) §1.
2. **The embedding dependencies stay out of `uv.lock`.** `configs/evaluation.yaml` pins that lock's
   hash, and core experiments must not carry them, so they sit in a separate hashed requirements file.
3. **A stress ladder was added.** The specification's stress protocol covers W-PIPE only, which left no
   evidence for session reuse under concurrency.
4. **Early runs were on a RAM filesystem.** I repeated import and search on the SSD. Conclusions held,
   except that P1's price-update gain drops from 10× to about 3.4×. See
   [experiments.md](experiments.md) §2a.
5. **The merged service broke Jaineel's workflow.** Reviewing it against the real service showed 33 of
   50 queries rejected over `candidate_count`. CI and my tests had not caught this. It is fixed, and a
   live test now covers it.
