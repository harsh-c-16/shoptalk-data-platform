# M2 experiments: baseline versus optimized

Owner: Harsh Chaudhari (B24CM1027). Measured 2 November 2026.

Every result here is an **owner run on one host**, not the frozen P9 profile: 16 cores, 15 GB RAM,
no resource limits, PostgreSQL 18 with default settings (`shared_buffers=128MB`), closed-loop
clients and no outbox write, because Aditya's library is not available yet. Use these numbers to
compare variants on this machine, not as absolute service capacity. The official runs through
Jaineel's runner are still NOT_RUN.

**Storage.** Sections 1–6, apart from the rechecks 2a, 2b and 6a, ran with PostgreSQL's data directory on a RAM filesystem (`tmpfs`), which I
noticed only after the first write-up, so those runs carry no real disk cost. I repeated import and
search on the SSD in section 2a. Every conclusion held, but price updates gain far less from P1 on
real storage. W-ANALYTICS stores its Parquet files on the SSD. On 11 December I re-measured search and
HNSW on the SSD with the full protocol at the current code (sections 2b and 6a); the decisions held.

Evidence commit is `deb084d` for sections 1–6. Sections 2a and 7 ran at `c4ce74d`, the hash in their
`summary.json`, a local commit since squashed into the one that added this paragraph with the same
code. After `deb084d`,
`candidate_count` changed meaning (see [handoff.md](handoff.md#review-of-your-workflow-against-the-real-service));
that field plays no part in any result here, and hits and ranking did not change. Sections 2b and 6a
ran at `cdf16cf`. The search run started at `b597b5b`; the two commits made while it ran changed only
the LLM judge and label files. Section 8b's rankings come from `25ba082` and 8c's from `bb8497a`; their
tests ran at `ca89ad4`. Raw results stay in
the ignored `artifacts/experiments/` directory, and the commands at the end regenerate them.
Expectations below come from the design stage. A trial run had already shown rough import and index
numbers, so they were not blind predictions.

## Decisions

| Change | Decision | Main evidence | Cost |
|---|---|---|---|
| Statistics when a load becomes ready | **Keep** (bug fix) | First-minute search 133 → 29 ms | About 0.9 s per import, 33 ms on stock |
| I1, COPY into staging | **Adopt** | Staging 3.07 → 0.99 s, same digest | None measured |
| O2, category and price B-tree | **Adopt, for typical latency only** | Lexical p50 42.7 → 13.5 ms in RAM; 34.3 → 14.9 ms on the SSD at the current code (2b); p95 about unchanged | 0.48 MB, 0.8 s build |
| P1, reused sessions | **Owner-run finding only.** It is outside the frozen matrix, and Jaineel's runner requires reuse off for W-SEARCH, so C-BEST gets O2 alone | Capacity 111 → 370 searches/s with O2 | Idle sessions held open |
| F-COMPACT | **Adopt** | Q1 1,023 → 10 ms warm, 1,853 → 19 ms cold; 11,146 → 91 files; same results | 29 s per run |
| F-PARTITION, date and type partitions | **Keep existing layout**; a trade-off | Cold Q5 23% faster, cold Q1 and Q6 slower; warm about level | None measured |
| HNSW (R-ANN) | **Do not adopt** at this size | Full-search p50 level, p95 worse, recall 0.906 in RAM; on the SSD (6a) p95 8% worse, recall 0.886, but p99 better | 37 MB, 1.75 s build |

## 1. A bug found by the measurements: no statistics after a load

**What the numbers showed.** A query with 4 eligible products took 125 ms in the benchmark but
0.2 ms in its saved plan. Every statement lost about 60 ms for the first minute after a load, in
every variant.

**Cause.** Neither `catalog import` nor stock seeding ran `ANALYZE`, so statistics appeared only when
autovacuum ran about 55 seconds later. The planner expected 34 rows in `stock_projection` when there
were 19,920, and drove a nested loop from stock:

| Same query (U05, filter statement) | Execution | Buffers hit |
|---|---|---|
| Before `ANALYZE stock_projection` | 68.6 ms | 80,199 |
| After | 12.9 ms | 4,937 |

Full `filter_only` search over four test queries, timed as a timeline after a fresh load:

| Seconds after load | Before the fix, p50 | With `ANALYZE` straight after the load, p50 |
|---|---|---|
| 0–20 | 133 ms | 29 ms |
| 40–50 | 133 ms | 29 ms |
| After autovacuum | 29 ms | 29 ms |

**Fix (`deb084d`).** Import promotion now analyzes `products` in the same transaction. `projection wait`
analyzes `stock_projection` when it reports ready, and the experiment harness does the same when
seeding. Promotion went from about 1.4 s to 2.3 s, so an I1 import went from 7.9 s to 8.9 s; analyzing
stock took 33 ms.

**How much of the earlier results it had distorted:**

| Result | Before the fix | After the fix |
|---|---|---|
| `filter_only` B0 p95 | 119.6 ms | 40.6 ms |
| `filter_only` O2 p50 | 16.6 ms | 11.7 ms |
| `filter_only` 10× B0 p99 | 1,694 ms | 257 ms |
| Hybrid exact, full search p95 | 229.8 ms | 95.1 ms |
| Hybrid ANN, full search p50 | 80.4 ms | 64.8 ms |
| Queries that looked slower with O2 (1×, `filter_only`) | 3 | 0 |

Earlier evidence is kept in `artifacts/experiments-before-analyze-fix/`, with the diagnostic scripts.

## 2. W-IMPORT: I0 row inserts versus I1 COPY

**Expectation:** COPY cuts staging time; the total improves less because staging is one stage of many.

Three paired runs on the real 20,000-row file; medians:

| Metric | I0 | I1 |
|---|---|---|
| Staging | 3.07 s | 0.99 s |
| Raw file to ready (range) | 10.76 s (10.31–11.37) | 8.92 s (8.50–8.93) |
| Canonical rows per staging second | 6,504 | 20,117 |
| Raw rows per total second | 1,859 | 2,242 |
| WAL | 126.9 MB | 127.0 MB |
| Client peak memory | 637 MiB | 632 MiB |
| Client CPU | 7.4 s | 6.6 s |

Both produced the logical digest `d87f57e6…` with 19,998 canonical and 19,920 active rows.

**Conclusion.** Adopt I1: staging is 3.1× faster and the total 17% lower, with no measured cost.
Stages in one I1 run were parsing and normalizing 2.71 s, promotion 2.32 s, Parquet artifacts 1.50 s
and staging 0.99 s, so staging is no longer the bottleneck. Any further gain has to come from parsing.
Restart behaviour is covered by `tests/catalog/test_import_live.py`, not by these timings.

## 2a. Recheck on the SSD

Same commands with PostgreSQL's data directory on the host's NVMe SSD, `fsync` on. Import used 3 paired
runs; search used 10 executions per query instead of 30, with 3 repetitions.

| Import | RAM, I0 | RAM, I1 | SSD, I0 | SSD, I1 |
|---|---|---|---|---|
| Staging | 3.07 s | 0.99 s | 3.85 s | 1.17 s |
| Raw file to ready | 10.76 s | 8.92 s | 12.52 s | 9.76 s |

| All queries, ms | RAM: B0 / O2 / P1 / O2+P1 | SSD: B0 / O2 / P1 / O2+P1 |
|---|---|---|
| `filter_only` p50 | 31.2 / 11.7 / 20.9 / 4.7 | 31.8 / 12.1 / 21.7 / 4.7 |
| `filter_only` p95 | 40.6 / 40.8 / 28.6 / 26.4 | 42.0 / 41.3 / 29.5 / 27.5 |
| `lexical` p50 | 42.7 / 13.5 / 32.0 / 4.9 | 44.3 / 13.4 / 33.2 / 5.2 |
| `lexical` p95 | 54.9 / 54.8 / 42.9 / 41.6 | 55.6 / 56.8 / 43.5 / 42.3 |

| Price update p50, by repetition | B0 | O2 | P1 | O2+P1 |
|---|---|---|---|---|
| RAM | 5.01–5.04 ms | 5.02–5.07 ms | 0.49–0.53 ms | 0.50–0.69 ms |
| SSD | 5.79–6.77 ms | 5.79–5.88 ms | 1.72–1.78 ms | 1.71–1.77 ms |

**Conclusion.** Search is read-only and cached, so it barely changes, with 0 violations, 0 result
differences and 35 of 50 queries more than 10% faster under O2 in each mode, as before. Import gets
slower but keeps the same ranking, and I1's advantage grows slightly: 22% against 17% in total. **Price
updates are the real correction:** P1 is about 3.4× faster on the SSD against 10× in RAM, because each
commit now waits for a real disk flush. Quote the SSD figure. O2's update cost does not show on the SSD.

## 2b. Re-measurement on the SSD at the current code (11 December)

Sections 2a and 3 ran before teammates changed the search path, and 2a used 10 executions instead of
30. I reran W-SEARCH with the full protocol (30 executions per query, 3 repetitions) at `cdf16cf`.

**Storage:** PostgreSQL 18.6 with its data directory on the host's NVMe SSD (ext4), `fsync` on,
default settings except `max_wal_size = 256MB` instead of 1 GB. The disk had about 1.5 GB free when the
run started, and that setting changes checkpoints during loads, not reads. `--out` was on tmpfs.

What changed in the code since sections 2a and 3:

- `628abeb` (Vichitr, 13 November): lexical ranking now selects the eligible rows in a materialized
  CTE before text matching.
- Ranking now applies the product-type restriction from `product_types.py` in every mode, and hits
  carry `image_urls`.
- `156bcc9` (mine): `EXPLAIN` now runs the service's own ranking statement, restriction included, so
  the index-use counts describe what the service actually runs.

So this measures the current code on the SSD. It is not a storage-only comparison; 2a remains that.

| All queries, client ms, B0 / O2 / P1 / O2+P1 | Section 3: RAM, `deb084d` | 2a: SSD, 10 executions | Now: SSD, `cdf16cf` |
|---|---|---|---|
| `filter_only` p50 | 31.2 / 11.7 / 20.9 / 4.7 | 31.8 / 12.1 / 21.7 / 4.7 | 32.7 / 12.5 / 22.0 / 5.6 |
| `filter_only` p95 | 40.6 / 40.8 / 28.6 / 26.4 | 42.0 / 41.3 / 29.5 / 27.5 | 47.4 / 43.1 / 30.6 / 31.3 |
| `filter_only` p99 | 54.2 / 56.3 / 43.1 / 44.8 | 58.4 / 58.3 / 46.1 / 47.2 | 67.6 / 65.2 / 55.6 / 60.6 |
| `lexical` p50 | 42.7 / 13.5 / 32.0 / 4.9 | 44.3 / 13.4 / 33.2 / 5.2 | 34.3 / 14.9 / 23.0 / 7.0 |
| `lexical` p95 | 54.9 / 54.8 / 42.9 / 41.6 | 55.6 / 56.8 / 43.5 / 42.3 | 48.4 / 47.9 / 36.6 / 43.9 |
| `lexical` p99 | 56.0 / 56.3 / 43.7 / 50.4 | 58.9 / 59.1 / 45.8 / 52.7 | 75.1 / 70.2 / 59.1 / 64.8 |

Each figure is the median of the 3 repetitions; `summary.json` has the minimum and maximum. Price
update p50 by repetition: B0 7.02–7.26 ms, O2 7.16–7.45 ms, P1 1.72–1.77 ms, O2+P1 1.76–1.81 ms.
0 hard-filter violations and 0 result differences between variants. Under O2, 35 of 50 queries use the
index in each mode.

**Conclusion: O2's typical-latency gain holds on the SSD at the current code**: p50 is 2.6× lower for
`filter_only` (32.7 → 12.5 ms) and 2.3× lower for `lexical` (34.3 → 14.9 ms). p95 still barely moves
(47.4 → 43.1 and 48.4 → 47.9 ms). Two differences from before are not explained by storage:

- `lexical` B0 p50 is 8.4 ms lower than in section 3, while `filter_only` is level. The lexical rewrite
  in `628abeb` is the likely cause; I did not test it separately.
- p99 is 9 to 19 ms higher than in section 3 in every mode and variant. I did not isolate why. Each
  p99 rests on the slowest 15 of 1,500 searches per repetition.

P1 and O2+P1 price updates are within 0.05 ms of 2a. B0 and O2 updates are about 1 ms slower than in 2a (7.0–7.5 against
5.8–6.8 ms).

## 3. W-SEARCH: B0, O2 and P1 on the real catalogue

**Expectation:** O2 helps queries with a category filter and not those without one. P1 removes a
fixed cost per request.

50 fixed queries, 3 warm-ups and 30 executions per query, 3 paired repetitions, client time in ms.
Every run had **0 hard-filter violations and 0 result differences between variants**.

| Mode | Metric | B0 | O2 | P1 | O2+P1 |
|---|---|---|---|---|---|
| `filter_only` | p50 | 31.2 | 11.7 | 20.9 | **4.7** |
| | p95 | 40.6 | 40.8 | 28.6 | **26.4** |
| | p99 | 54.2 | 56.3 | 43.1 | 44.8 |
| `lexical` | p50 | 42.7 | 13.5 | 32.0 | **4.9** |
| | p95 | 54.9 | 54.8 | 42.9 | **41.6** |
| | p99 | 56.0 | 56.3 | 43.7 | 50.4 |

Lexical p50 by query group:

| Group | B0 | O2 | P1 | O2+P1 |
|---|---|---|---|---|
| Broad | 47.4 | 15.0 | 37.1 | 10.1 |
| Selective | 41.4 | 11.3 | 31.1 | 3.8 |
| Few results | 41.7 | 41.3 | 31.4 | 5.0 |
| Zero results | 40.8 | 13.3 | 30.6 | 2.4 |

Costs:

| Cost | B0 | O2 | P1 | O2+P1 |
|---|---|---|---|---|
| Index size | – | 483 KB (table 61.8 MB) | – | 483 KB |
| Index build | – | 0.80 s | – | 0.80 s |
| Price update p50, by repetition | 5.01–5.04 ms | 5.02–5.07 ms | 0.49–0.53 ms | 0.50–0.69 ms |

**O2.** p50 improves 2.7× for `filter_only` and 3.2× for `lexical`, and 35 of 50 queries are more than
10% faster in each mode, with none slower. **p95 and p99 do not improve.** The plans explain why: 10
`filter_only` and 15 `lexical` queries do not use the index. Some have no category filter (B16, B17,
B19, B20); others cover so much of the table that a scan is the sensible plan (B01, B02, B18 in
`lexical`). An update cost is not visible next to the 5 ms connection cost. With P1 it appears as up
to about 0.2 ms in two of three repetitions, so it is small rather than zero.

**P1.** Saves about 10 ms per search, because each transaction no longer opens a connection. Price
updates are 10× faster in RAM but about 3.4× on the SSD (section 2a).

**O2+P1 is much better than the two added together, and the reason is not obvious.** On reused
sessions psycopg prepares a repeated statement, and PostgreSQL can then switch to a cached generic
plan. A separate check, run on O2 while the test suite was also running, so only the comparison
within each query is meaningful:

| Lexical p50, ms | U01 | U02 | U03 | Z02 | S01 | B01 |
|---|---|---|---|---|---|---|
| New session per transaction | 50.5 | 48.9 | 50.7 | 50.4 | 50.5 | 64.7 |
| Reused, prepared statements off | 37.1 | 36.3 | 36.9 | 36.1 | 36.7 | 50.2 |
| Reused, prepared statements on (default) | 9.6 | 8.8 | 9.7 | 5.5 | 6.4 | 58.9 |

So the plan PostgreSQL picks from the actual values is often worse than the generic plan that uses
O2. Two consequences:

- This gain depends on psycopg's default `prepare_threshold` and on PostgreSQL's `plan_cache_mode`.
  It is not a property of the index alone.
- A generic plan can also lose: B01 is about 17% slower with it. That fits lexical p99 rising from
  43.7 ms under P1 to 50.4 ms under O2+P1.

The planner's costing may be the underlying issue. Lowering `random_page_cost` for SSD storage might
get the same plan without prepared statements, but **that has not been tested**.

**The secondary target of full-search p95 below 200 ms** is met by every variant here, on this
unconstrained host and without the outbox write.

## 4. Synthetic 10× catalogue

**Expectation:** the index pays off more as the table grows.

The catalogue is cloned 10 times, so this is labelled synthetic and selectivity is unchanged. 10
executions per query, 3 repetitions, 0 violations, 0 result differences.

| Mode | Metric | B0 | O2 |
|---|---|---|---|
| `filter_only` | p50 | 107.0 | 67.5 |
| | p95 | 163.8 | **221.8** |
| | p99 | 256.6 | 264.3 |
| `lexical` | p50 | 163.2 | 78.3 |
| | p95 | 262.2 | 266.8 |
| | p99 | 274.0 | 278.0 |

Index 1.8 MB on a 618 MB table, 1.53 s to build. Price update p50 is 4.96–5.08 ms for B0 and
5.02–5.10 ms for O2.

**Conclusion: the expectation was wrong on this data.** The p50 gain shrinks (lexical 3.2× → 2.1×,
`filter_only` 2.7× → 1.6×), `filter_only` p95 gets 35% worse, and three cases are real regressions:
S02 goes 133 → 223 ms in `filter_only` and 137 → 219 ms in `lexical`, and S10 goes 147 → 169 ms in
`lexical`. S02 matches 32,640 rows, so the index is a poor choice there. 32 of 50 queries are still
more than 10% faster in each mode. The 200 ms target is not met at this size for `lexical` under
either variant, or for `filter_only` under O2.

## 5. Stress: concurrent clients

**Expectation:** P1 keeps its benefit under contention, and B0 saturates first.

The specification's stress protocol covers W-PIPE, not catalogue search, so this is an additional
owner check. Threads share one `Database`, as handler threads do in one service process. The cap is
4 connections as in the frozen profile, on an alternating `filter_only` and `lexical` workload, 30 s
per level, 3 repetitions. Medians, with rejections summed across repetitions:

| Clients | Variant | Searches/s | p50 ms | p95 ms | p99 ms | Rejected (503) | Violations |
|---|---|---|---|---|---|---|---|
| 1 | B0 | 25.4 | 39.1 | 56.1 | 59.1 | 0 | 0 |
| 1 | O2+P1 | 91.8 | 6.2 | 43.3 | 53.3 | 0 | 0 |
| 8 | B0 | 111.3 | 57.9 | 174.2 | 249.5 | 0 | 0 |
| 8 | O2+P1 | 363.3 | 15.6 | 62.3 | 92.5 | 0 | 0 |
| 32 | B0 | 111.1 | 261.7 | 1,012.2 | 1,533.5 | **39** | 0 |
| 32 | O2+P1 | 370.1 | 62.2 | 300.2 | 486.8 | 0 | 0 |

**Conclusion.** O2+P1 handles 3.3× the load at saturation. At the W-SEARCH concurrency cap of 32, B0
queues past the 2 s wait for a connection and rejects requests, while O2+P1 rejects none. Results stay
correct under load in both. Limits: this is a closed loop with no HTTP layer, the client shares
Python's GIL with the work it measures, and the host has 16 cores where the frozen profile gives the
catalogue 0.5. Treat 3.3× as the comparison, and do not read 370/s as capacity.

## 6. T-06: exact versus HNSW

**Expectation:** HNSW is much faster for some loss of recall.

Same frozen vectors (`all-MiniLM-L6-v2`, 19,998 rows, 183 s to encode), same filters and same query
vectors, raw HNSW with no exact fallback, `m=16`, `ef_construction=64`, `iterative_scan=strict_order`.
Recall@5 is against the exact eligible top 5. 0 hard-filter violations throughout; 46 of 46 queries
used the index.

Vector branch only, database time:

| Group | Exact p50 / p95 | ef=40 p50 / p95, recall | ef=100 p50 / p95, recall | ef=200 p50 / p95, recall |
|---|---|---|---|---|
| All | 19.4 / 32.2 | 2.8 / 56.1, 0.852 | 3.2 / 55.1, 0.906 | 3.8 / 54.8, 0.913 |
| Broad | 21.1 / 58.9 | 2.3 / 3.3, 0.930 | 2.7 / 3.7, 0.947 | 3.2 / 4.6, 0.947 |
| Selective | 18.7 / 25.2 | 3.0 / 36.3, 0.800 | 3.2 / 35.0, 0.871 | 3.8 / 34.5, 0.875 |
| Few | 17.3 / 19.6 | 55.9 / 60.9, 0.733 | 54.8 / 59.1, 0.867 | 54.6 / 60.4, 0.911 |
| Zero | 16.7 / 18.0 | 53.2 / 55.9, – | 52.7 / 55.3, – | 52.1 / 54.5, – |

Underfilled queries, meaning fewer results than exist: 4.9%, 2.4% and 1.6% overall; 33%, 20% and 13%
for the few-results group.

Full search including query encoding, at the service default `ef=100`:

| Metric | R-EXACT | R-ANN |
|---|---|---|
| Client p50 | 66.3 | 64.8 |
| Client p95 | 95.1 | 110.3 |
| Client p99 | 130.6 | 116.7 |
| Rank p50 / p95 | 42.3 / 68.3 | 38.6 / 84.7 |
| Query encoding p50 | 2.3 | 2.3 |

Hybrid top-5 overlap with exact: 0.945. HNSW index: 36.9 MB against a 61.8 MB table, 1.75 s to build.

**Conclusion: the expectation holds for the branch but not for the service.** The branch is 6× faster
at p50, but few-results and zero-results queries are 3× *slower*, at about 53 ms against 17 ms, because
a filtered scan keeps walking the graph looking for matches. In full search the lexical branch and the
filter still run, so p50 is level and p95 is 16% worse, while recall drops and 60% more storage is
used. **Keep exact retrieval at this catalogue size.** If R-ANN runs officially, use `ef_search=100`;
`ef=200` adds only 0.007 recall. This does not rule out HNSW on a much larger catalogue: the 10×
fixture has no vectors, so that was not measured.

## 6a. Re-measurement on the SSD at the current code (11 December)

Same storage and commit as section 2b: `cdf16cf`, data directory on the NVMe SSD,
`max_wal_size = 256MB`. The frozen vectors are byte-identical to section 6 (output hash
`fd698508…`). Since section 6, Jaineel's `5e0db74` (14 November) runs the encoder on one thread, so
encoding took 655.7 s against 182.9 s and query encoding p50 is 2.7 ms against 2.3 ms. The
product-type restriction described in 2b applies here too.

Vector branch only, database time:

| Group | Exact p50 / p95 | ef=40 p50 / p95, recall | ef=100 p50 / p95, recall | ef=200 p50 / p95, recall |
|---|---|---|---|---|
| All | 19.9 / 36.6 | 3.2 / 58.4, 0.859 | 3.8 / 60.5, 0.886 | 4.3 / 58.1, 0.921 |
| Broad | 22.1 / 62.1 | 2.9 / 4.0, 0.912 | 3.4 / 4.9, 0.912 | 3.8 / 6.0, 0.947 |
| Selective | 19.0 / 25.1 | 3.1 / 36.8, 0.796 | 3.6 / 35.6, 0.863 | 4.2 / 35.0, 0.882 |
| Few | 17.7 / 19.7 | 56.3 / 63.9, 0.867 | 56.5 / 64.1, 0.867 | 55.8 / 63.8, 0.956 |
| Zero | 17.2 / 19.2 | 54.8 / 66.4, – | 55.5 / 65.6, – | 53.7 / 64.9, – |

Underfilled queries: 3.3%, 2.4% and 0.8% overall; 20%, 20% and 6.7% for the few-results group.
0 hard-filter violations; 46 of 46 queries used the index in every repetition.

Full search including query encoding, at `ef=100`. Pooled over 3 repetitions, with the range of the
per-repetition values:

| Metric | R-EXACT | R-ANN |
|---|---|---|
| Client p50 | 68.2 (65.9–69.7) | 66.0 (65.6–66.4) |
| Client p95 | 102.5 (95.5–104.5) | 110.6 (107.6–112.4) |
| Client p99 | 181.0 (167.8–186.5) | 117.7 (115.2–121.8) |
| Rank p50 / p95 | 30.8 / 61.2 | 25.4 / 70.3 |
| Query encoding p50 | 2.7 | 2.7 |

Hybrid top-5 overlap with exact: 0.921. HNSW index: 36.9 MB, 1.87 to 2.01 s to build.

**Conclusion: the decision holds on the SSD.** p50 is level, and HNSW's p95 is 8% worse, with
per-repetition ranges that do not overlap. Recall@5 at `ef=100` is 0.886 against 0.906 in section 6.
Each repetition builds a new graph and the filters changed, so the two recall figures are not strictly
comparable. **One result reverses:** exact search's p99 is now 181 ms against 118 ms for HNSW, where
section 6 had 131 against 117. I did not isolate why. Keep exact retrieval at this catalogue size; if
p99 becomes the target, measure again.

## 7. W-ANALYTICS: F-COMPACT and F-PARTITION

**Expectation:** compaction helps queries that touch many Silver files. Partitioning helps only
queries with a date or type filter.

**Synthetic fixture:** seed 42, 300 publications, 60,218 events, built through the real Bronze, Silver,
Gold and publisher code, with the Parquet files on the SSD. Warm series: 3 warm-ups and 30 executions per
query, 3 repetitions. Cold series, in its own file: each execution evicts every file in the layout from
the page cache and opens a new DuckDB connection, 5 executions per query, 3 repetitions. Eviction is
checked by the bytes actually fetched from storage. All three layouts returned **identical results for
every query in both series**. The candidate was published through Vichitr's `publish_candidate` as
generation 301.

| Layout | Files | Bytes | Median file |
|---|---|---|---|
| Small files | 11,146 | 314.2 MB | 28.2 KB |
| Compacted, partitioned | 91 | 21.2 MB | 86.3 KB |
| Compacted, unpartitioned | 7 | 15.2 MB | 6.6 KB |

| Query | Files opened (small / compacted / unpartitioned) | Warm p50 ms (small / compacted / unpartitioned) | Cold p50 ms (small / compacted / unpartitioned) |
|---|---|---|---|
| Q1 | 11,090 / 49 / 1 | 1,023.0 / 9.9 / 7.9 | 1,852.6 / 19.0 / 11.9 |
| Q2 | 7 / 7 / 1 | 2.9 / 1.7 / 1.3 | 2.8 / 2.4 / 1.5 |
| Q3 | 7 / 7 / 1 | 3.8 / 2.2 / 1.7 | 3.1 / 2.7 / 2.6 |
| Q4 | 7 / 7 / 1 | 4.0 / 2.1 / 1.9 | 3.6 / 3.2 / 2.8 |
| Q5 | 1,585 / 7 / 1 | 201.6 / 8.3 / 9.4 | 292.0 / 12.7 / 16.4 |
| Q6 | 11,090 / 49 / 1 | 1,116.3 / 46.3 / 46.6 | 1,939.9 / 64.2 / 52.3 |

**F-COMPACT.** Adopt: Q1 is 103× faster warm and 98× cold, and Q6 24× warm and 30× cold, with 93% less
storage, in 29 s of compaction for Silver. Q2–Q4 read the same 7 files and the same bytes in the
small-file and compacted layouts, so their 1–2 ms warm difference does not come from those files and is
**not claimed as a gain**. Cold, that gap nearly closes.

**F-PARTITION.** It is a trade-off, and the cold series is what shows it. Q5 filters by date, and cold it
is 23% faster with partitions because it fetches 1.40 MB from storage against 4.10 MB. Warm, the two are
about level at 8.3 and 9.4 ms. Q1 and Q6 go the other way: they scan everything, so opening 49 files
instead of 1 makes them slower cold (19.0 against 11.9 ms, 64.2 against 52.3 ms). Partitioning helps
date-filtered queries and costs full scans, so the existing layout stays and neither is declared better.

**Limit.** The 32 MiB target file size was never reached, because this fixture holds only 21 MB. This
tests small-file overhead, not behaviour at the target size.

## 8. Search quality (NDCG@5)

### 8a. Original pool, rule labels (2 November)

The labels are **rule-derived, not manual**, and Jaineel decided these scores are **diagnostic only**.
Read [relevance_labels.md](relevance_labels.md) before quoting them.

| Mode | Dev (23) | Dev without same-label queries (21) | Held-out (13) | Held-out without same-label queries (10) |
|---|---|---|---|---|
| `filter_only` | 0.237 | 0.165 | 0.342 | 0.145 |
| `lexical` | 0.924 | 0.917 | 0.754 | 0.680 |
| `hybrid_exact` | 0.913 | 0.904 | 0.811 | 0.755 |
| `hybrid_ann` | 0.848 | 0.834 | 0.852 | 0.807 |

`filter_only` has no relevance ordering, so it shows what an arbitrary order scores. `lexical` and
`hybrid_exact` clearly beat it. **No ranking between `lexical`, `hybrid_exact` and `hybrid_ann` is
claimed:** they swap places between dev and held-out, with only 10 to 23 queries in each column, and
7 of `hybrid_ann`'s 192 results are unjudged and count as 0.

### 8b. Refreshed pool, LLM-judged labels and paired tests (11 December)

**Labels:** LLM-judged labels, checked against ESCI human labels (κ = 0.60); see
[llm_judge.md](llm_judge.md). The rule labels and two more LLM judges, Gemini 3.6 Flash (κ = 0.63)
and Gemma 4 31B (κ = 0.57), are rerun as sensitivity checks. Like 8a, these scores are not an
official evaluation result.

**Expectation:** hybrid beats lexical, because embeddings match meaning and not only words.

Rankings come from one run at `25ba082` on the 945-row refreshed pool. Every query is paired across
modes, and the 36 queries with at least one relevant result are pooled, dev and held-out together.
`vector_exact` was not pooled: 45 of its 182 top-5 results are unjudged and count as 0, so its score
is a lower bound.

| Mode, mean NDCG@5 | Claude labels (36 queries) | Rule labels (36) | Gemini labels (37) | Gemma labels (37) |
|---|---|---|---|---|
| `filter_only` | 0.311 | 0.307 | 0.355 | 0.335 |
| `lexical` | 0.873 | 0.868 | 0.849 | 0.829 |
| `vector_exact` | 0.657 | 0.669 | 0.653 | 0.637 |
| `hybrid_exact` | 0.881 | 0.880 | 0.865 | 0.826 |
| `hybrid_ann` | 0.858 | 0.863 | 0.850 | 0.808 |

Gemini and Gemma find a relevant result for S01, which Claude and the rules do not, so they score
37 queries.

Three contrasts were fixed (`846b549`) before the LLM-judged labels existed, though after the
rule-label scores in 8a were known. Paired bootstrap 95% interval
(10,000 resamples), sign-flip permutation test (exact when 16 or fewer differences are non-zero,
otherwise 100,000 random flips), Holm correction across the three. Claude labels:

| Contrast | Mean difference | 95% interval | Better / worse / tied | p | Holm p | Smallest detectable difference | Queries for a 0.05 difference |
|---|---|---|---|---|---|---|---|
| `hybrid_exact` − `lexical` | +0.007 | −0.035 to +0.050 | 5 / 5 / 26 | 0.74 | 1.00 | 0.060 | 52 |
| `hybrid_ann` − `hybrid_exact` | −0.023 | −0.091 to +0.025 | 1 / 4 / 31 | 0.56 | 1.00 | 0.086 | 106 |
| `lexical` − `filter_only` | **+0.563** | +0.424 to +0.694 | 27 / 0 / 9 | 0.00001, the smallest possible with 100,000 flips | **0.00003** | 0.194 | – |

The smallest detectable difference is for 80% power at α = 0.05 with this spread of differences;
the last column is the number of queries needed to detect 0.05. Both are planning figures, not the
power of these tests.

**Sensitivity: no significance call changes.** Under the rule labels and both other judges,
`lexical` over `filter_only` is significant (Holm p 0.00003 each) and the other two contrasts are
not. One sign changes: under Gemma's labels `hybrid_exact` − `lexical` is −0.003 (interval −0.056 to
+0.047) instead of +0.007, still nowhere near significant.

**Conclusion: the expectation is not shown on these queries.** Only `lexical` over `filter_only` is
significant. `hybrid_exact` and `lexical` tie on 26 of 36 queries, and 23 of 36 queries score 1.0 under
`lexical`, `hybrid_exact` and `hybrid_ann` alike, so the set is too easy to separate them. Detecting a
0.05 difference between hybrid and lexical would take about 52 queries of this spread; detecting one
between HNSW and exact, about 106.

**Error analysis.**

- **By query group:** every mode scores 1.0 on the 5 few-result queries. Selective queries (12) are
  near the ceiling: `lexical` 1.000, `hybrid_exact` 0.975, `hybrid_ann` 0.967. Only the 19 broad
  queries leave room: 0.760, 0.789 and 0.751.
- **B11 ("laptop skin", computers, 572 eligible) is the whole HNSW gap.** `hybrid_exact` scores 1.0
  with five laptop skins; `hybrid_ann` scores 0.0 with three laptop batteries and two USB lights. The
  HNSW branch's top 100 shares nothing with the exact branch's top 100, and 14 listings with the
  lexical branch's. Without B11, `hybrid_ann` − `hybrid_exact` is +0.005 instead of −0.023. This is
  one query, so it does not measure how often HNSW misses like this. Over all queries, recall@5 was
  0.906 in section 6 and 0.886 in section 6a.

### 8c. 20 harder queries (11 December)

The main set ties at the ceiling, so I added 20 queries written to need meaning rather than words: 5
paraphrases ("scent for men"), 5 use cases ("stop my phone screen from cracking"), 5 typos ("laptop
bagg") and 5 Hinglish ("chandi ki angoothi"). They are in `contracts/data/catalog/queries_extra.json`,
committed (`fcffa7c`) before any search ran on them, with no filters, all in one split. They were pooled
(509 rows) and judged by the same three LLM judges. The rules have no key for these queries, so
there are no rule labels. X17 has no relevant result, so 19 are scored. Claude labels:

| Mode, mean NDCG@5 | All (19) | Paraphrase (5) | Use case (5) | Typo (5) | Hinglish (4) |
|---|---|---|---|---|---|
| `filter_only` | 0.024 | 0.000 | 0.089 | 0.000 | 0.000 |
| `lexical` | 0.439 | 0.429 | 0.598 | 0.385 | 0.321 |
| `vector_exact` | 0.350 | 0.563 | 0.141 | 0.345 | 0.352 |
| `hybrid_exact` | **0.603** | 0.670 | 0.601 | 0.455 | 0.704 |
| `hybrid_ann` | 0.601 | 0.639 | 0.611 | 0.469 | 0.704 |

`vector_exact` has 42 unjudged results out of 100 here, so its score is again a lower bound.

`hybrid_exact` − `lexical` under each judge (19 queries each):

| Labels | `lexical` | `hybrid_exact` | Mean difference | 95% interval | Better / worse / tied | p | Holm p |
|---|---|---|---|---|---|---|---|
| Claude (primary) | 0.439 | 0.603 | +0.163 | +0.034 to +0.300 | 11 / 4 / 4 | 0.028 | 0.057 |
| Gemini 3.6 Flash | 0.475 | 0.635 | +0.160 | +0.053 to +0.275 | 11 / 3 / 5 | 0.013 | **0.025** |
| Gemma 4 31B | 0.509 | 0.696 | +0.187 | +0.074 to +0.312 | 12 / 2 / 5 | 0.005 | **0.009** |

Under every judge, `lexical` − `filter_only` is significant (Holm p 0.0004 or lower), and
`hybrid_ann` − `hybrid_exact` is within ±0.006 and not significant.

**Conclusion: hybrid beats lexical on these queries by 0.16 to 0.19, but significance depends on the
judge.** After Holm correction the gain is significant under Gemini's and Gemma's labels and just
misses under the primary labels (0.057). The gap compares with 0.007 on the main set. It is largest
for Hinglish and paraphrases under every judge. The primary judge also wrote these queries, so it
knew what each one meant; the other two did not. Still, 19 queries are few, and the primary result,
fixed in advance, is not significant. HNSW and exact remain level.

## Reproducing

```bash
export CATALOG_DATABASE_URL=postgresql://...  ANALYTICS_DATABASE_URL=postgresql://...
export EMBEDDING_MODEL_DIR=artifacts/models/all-MiniLM-L6-v2
python -m pipelines.catalog.experiments import --out artifacts/experiments/w-import
python -m pipelines.catalog.experiments search --out artifacts/experiments/w-search
python -m pipelines.catalog.experiments stress --out artifacts/experiments/w-search-stress
python -m pipelines.catalog.experiments search --out artifacts/experiments/w-search-10x \
    --scale 10 --variants B0,O2 --executions 10
python -m pipelines.catalog.ann_experiment --out artifacts/experiments/w-ann
python -m analytics.queries.experiment --out artifacts/experiments/w-analytics --cold
```

Run these with PostgreSQL and `--out` on real storage. Eviction does nothing on a RAM filesystem.
Sections 2b and 6a ran the `search` and `ann_experiment` commands above as written, with PostgreSQL on
the SSD; their `--out` held only result files, on tmpfs. Sections 8b and 8c:

```bash
python -m pipelines.catalog.relevance score --namespace NS --labels contracts/data/catalog/rule_labels.csv \
    --modes filter_only,lexical,vector_exact,hybrid_exact,hybrid_ann --out ndcg_rules_pool_v2.json
python -m pipelines.catalog.significance compare --run ndcg_rules_pool_v2.json \
    --labels contracts/data/catalog/llm_labels_claude-opus-5-5.csv \
    contracts/data/catalog/llm_labels_gemini-3.6-flash.csv \
    contracts/data/catalog/llm_labels_gemma-4-31b-it.csv contracts/data/catalog/rule_labels.csv \
    --out significance_main.json
python -m pipelines.catalog.relevance score --namespace NS \
    --labels contracts/data/catalog/llm_labels_extra_claude-opus-5-5.csv \
    --queries contracts/data/catalog/queries_extra.json \
    --modes filter_only,lexical,vector_exact,hybrid_exact,hybrid_ann --out ndcg_extra_claude.json
python -m pipelines.catalog.significance compare --run ndcg_extra_claude.json \
    --labels contracts/data/catalog/llm_labels_extra_claude-opus-5-5.csv \
    contracts/data/catalog/llm_labels_extra_gemini-3.6-flash.csv \
    contracts/data/catalog/llm_labels_extra_gemma-4-31b-it.csv \
    --queries contracts/data/catalog/queries_extra.json --out significance_extra.json
python -m pipelines.catalog.significance branches --namespace NS --query B11 --out b11.json
```

Each `summary.json` records the commit and whether the tree was clean. `query_results.parquet` holds
the raw timings and returned SKUs, and `plans/` holds `EXPLAIN (ANALYZE, BUFFERS)` per query.
