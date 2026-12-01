# Benchmark code for "When a Scan Is Not Enough: Materialized Cubes in ClickHouse"

Run order on a ClickHouse 26.12.1.1324 single node (8 vCPU, 15 GiB RAM). Every `results_*` file is the output the post quotes.

| Script | What it does | Result file |
|---|---|---|
| `01_schema_and_load.sql` | creates `cube.events`, 80M synthetic rows (unseeded `rand`) | |
| `02_cardinality.sql` | cell counts for candidate grains | `results_cardinality.txt` |
| `03_state_sizes.sh` | serialized size of aggregate states vs rows | `results_state_sizes.tsv` |
| `04_rollup_and_projection.sql`, `04b_backfill.sql`, `04c_projection.sql` | MV rollup `r_day`, its backfill, aggregate projection `p_day` | |
| `bench.py` (+ `queries.py`) | Q1-Q5, raw vs MV vs projection | `results_latency.json/.txt` |
| `bench2.py` | one measure at a time on the fine rollup | `results_by_measure.json/.txt` |
| `05_rollup_hll_variant.sql` | HLL12 and counters-only rollups | |
| `06_coarse_rollup.sql`, `bench3.py` | (tenant, day) rollup, distinct-count variants, accuracy | `results_coarse.json/.txt` |
| `bench_concurrent.py` | `clickhouse-benchmark`, 1/8/32 clients | `results_concurrency.json/.txt` |
| `bench_ingest.py` | insert cost of MV/projection | `results_ingest.json/.txt` |
| `07_traps.sql`, `10_more_traps.sql`, `10b_more_traps.sql`, `12_repair_partition.sql` | correctness traps and repair | `results_traps.txt`, `results_more_traps.txt`, `results_repair.txt` |
| `08_cube_syntax_cache_refresh.sql`, `08b.sql`, `13_live_grouping_sets_mv.sql` | GROUPING SETS, stored cube | `results_cube_syntax*.txt`, `results_live_grouping_sets.txt` |
| `09_query_cache_and_refresh.sql` | query cache staleness, refreshable MV | `results_cache_refresh.txt` |
| `11_repeat_users_variant.sql`, `bench4.py` | second dataset where users repeat | `results_repeat.json/.txt` |

The benchmark scripts expect the server on `127.0.0.1:8123` / `9000` and the binary at `/workspace/ch-bench/clickhouse` (edit `CH` / `URL` if different). The server was started with a 6 GB memory cap and `system.query_log` enabled.
