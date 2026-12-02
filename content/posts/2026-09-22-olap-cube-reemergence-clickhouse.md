---
title: "When a Scan Is Not Enough: Materialized Cubes in ClickHouse"
subtitle: "A ClickHouse server can read 3.4 million rows, group them by day, and count the distinct users in about 100 milliseconds."
description: "When scan-oriented queries break down, how materialized OLAP cubes win, and how ClickHouse supports them."
date: 2026-12-02
tags: [clickhouse, databases, analytics, performance]
popular: true
---

A ClickHouse server can read 3.4 million rows, group them by day, and count the distinct users in about 100 milliseconds. That is one dashboard panel for one large tenant on the test table used in this post. The same machine, with eight cores, sustains about 190 queries per second of a mixed dashboard workload built from queries like it. A thousand open dashboards with six panels each, refreshing every 30 seconds, ask for 200 queries per second.

A common answer to a number like that is to scan faster. Columnar storage, vectorized execution and sparse primary indexes made scanning so cheap that the older answer, precomputing the aggregates in a cube, started to look like a relic from the days of slow disks. The older answer still has uses, and ClickHouse has several ways to build it. Whether it pays off depends on a few quantities that can be measured, and on some choices that are easy to get wrong. I tested it on an 80-million-row table on a single node, and every number below is something I measured.

## A cube is a table of precomputed answers

A classic MOLAP cube takes a fact table and a list of dimensions, say country, device and day, and stores one aggregate per combination of dimension values. Each combination is a cell. Every subset of the dimensions also has its own set of cells: by country and day, by device alone, and one apex cell for the grand total. Each of these subsets is a cuboid, and together they form a lattice.

![Lattice of cuboids for two dimensions](media/olap-cube-reemergence-clickhouse/cuboid-lattice.svg)

Figure: Lattice of cuboids for two dimensions

The figure shows the lattice for country and device, with row counts from the stored cube built later in this post. Any question that groups by a subset of the dimensions, and filters on values of those dimensions, reads its answer from one cuboid and does no work on the raw facts. That was the appeal. The cost is also visible in the picture: the finest cuboid is by far the largest, and the cell count grows with the product of the dimension cardinalities.

The interactive scene below shows the same idea in three dimensions. It draws a toy cube of 8 countries, 4 devices and 10 days, and lets you roll up one dimension at a time. Rolling up device turns 320 cells into 80, and every coarser cuboid still adds up to the same total of 8,424 events. You can drag the cube to rotate it.

```embed
type: three
src: embeds/olap-cube-reemergence-clickhouse-cube-rollup/index.html
height: 520
title: Cube cells and rollups
```

![The toy cube at its finest grain](media/olap-cube-reemergence-clickhouse/cube-scene-finest-grain.png)

Figure: The toy cube at its finest grain

Traditional MOLAP servers typically built these structures in batch jobs, which made the data as stale as the last build and made the dimension list a design commitment. Columnar scan engines removed that commitment. You keep the facts, and every question becomes a query.

## Why scans got so good

Three properties of ClickHouse do most of the work. A column store reads only the columns a query names. The primary key is sparse, with one index entry per 8,192 rows by default, so a filter on the leading sort-key columns skips most of a table. And aggregation runs in tight vectorized loops across all cores.

On the test table the sort key is `(tenant_id, ts)`. A query for tenant 1 over 90 days reads 3.4 million rows out of 80 million. A sum and count over those rows takes about 30 ms. A query for a small tenant reads a few thousand rows and takes 5 ms. At those speeds there is nothing to precompute, and for ad hoc exploration a scan remains the right default.

The interesting question is what happens when the same few queries run thousands of times, or when the range is a whole year across every tenant, or when the measure is something more expensive than a sum.

## The test bed

Everything below comes from one run on one machine. The code lives in the `tech-blogs` folder alongside this post, and each result file sits beside the script that produced it.

- **Hardware:** 8 vCPU Intel Xeon (virtualized, one thread per core), 15 GiB RAM, ext4 on a virtual disk. The machine was shared with other jobs, so absolute times carry noise that I did not measure. I read the ratios more than the milliseconds.
- **Software:** ClickHouse 26.12.1.1324, single node, no replication, server memory capped at 6 GB.
- **Data:** a synthetic `events` table with 80 million rows covering 366 days (1 December 2025 to 1 December 2026), 200 tenants, 40 countries, 4 devices, 6 event types, and 34.2 million distinct users. Tenant sizes are skewed: tenant 1 holds 17% of the rows (13.7 million), tenant 150 holds 0.2%. The table is sorted by `(tenant_id, ts)`, partitioned by month, and takes 1.41 GiB compressed (3.46 GiB uncompressed).
- **Method:** one warm-up and then 7 to 9 runs per query. I report the median `query_duration_ms` from `system.query_log`. The OS page cache is warm, the query cache is off, and projections are switched off for the raw baseline.

The generator uses `rand()` without a seed, so a rerun gives slightly different counts. The data is unkind to distinct-count rollups. Users rarely repeat within a day, which is the worst case for distinct-count states, and I come back to that below with a second dataset.

## What a rollup saves: a cost model

For one query, let $N_q$ be the number of raw rows left after the primary key has pruned what it can, and let $M_q$ be the number of rollup cells in the same range. The raw scan pays for each row, and the rollup pays for each cell:

$$T_{\text{scan}} \approx N_q \cdot c_r \qquad\qquad T_{\text{cube}} \approx M_q \cdot c_m(s) + c_0$$

Here $c_r$ is the cost of feeding one row into the aggregate functions, $c_m(s)$ is the cost of merging one stored state of size $s$ bytes, and $c_0$ is a fixed cost for planning and reading a few granules. In these runs $c_0$ was about 3 ms.

The number of cells follows from the dimensions. If dimension $i$ has $d_i$ distinct values, the finest cuboid has at most $K = \prod_i d_i$ cells. With $N$ events spread evenly over those cells, the expected number of occupied cells and the compaction ratio are:

$$E[M] = K\left(1 - e^{-N/K}\right) \qquad r = \frac{N}{E[M]} = \frac{\lambda}{1 - e^{-\lambda}}, \quad \lambda = \frac{N}{K}$$

The ratio $r$ depends only on $\lambda$, the average number of events per possible cell. When $\lambda$ is small, $r$ is close to 1 and the rollup is as large as the data it summarizes. When $\lambda$ is large, $r \approx \lambda$. Real traffic is skewed, so events pile into a few popular cells and the true cell count falls below the uniform prediction. Here is how the formula compares with the measured cell counts for several candidate grains, with $N = 80$ million:

| Grain of the rollup | $K$ (possible cells) | $E[M]$ uniform | Measured cells | $N$ / measured |
|---|---:|---:|---:|---:|
| tenant, day | 73,200 | 73,200 | 73,200 | 1,093 |
| tenant, day, country | 2.93 M | 2.93 M | 2.93 M | 27.3 |
| tenant, day, device, event type | 1.76 M | 1.76 M | 1.76 M | 45.5 |
| tenant, day, country, device | 11.7 M | 11.7 M | 10.8 M | 7.4 |
| tenant, day, country, device, event type | 70.3 M | 47.8 M | 30.3 M | 2.6 |
| tenant, hour, country, device, event type | 1,687 M | 78.1 M | 65.8 M | 1.2 |

The last two rows are the warning. Adding event type to a four-dimensional rollup takes the compaction from 7.4 to 2.6. Moving from day to hour makes the rollup nearly as large as the table. Both versions would be correct and both would be slow to build, and neither would save much at query time.

Averages hide a second effect. In the four-dimensional rollup, tenant 1 has 58,560 cells holding 233 events each, while tenant 150 has 50,789 cells holding 3.2 events each. The rollup is useful for the big tenant and nearly pointless for the small one, who was fast to scan anyway.

A full cube stores every cuboid. The total number of possible cells across all subsets of dimensions is a product of one-plus-cardinality terms:

$$\sum_{S \subseteq D} \prod_{i \in S} d_i = \prod_{i \in D} (1 + d_i)$$

For country (40), device (4) and event type (6) that is $41 \times 5 \times 7 = 1{,}435$ cells per tenant and day, against 960 for the finest cuboid alone. The finest cuboid is 67% of the total, so rolling up in every direction adds roughly half again. I stored a two-dimensional cube for tenants 1 to 20 and found the finest cuboid held 78% of the 1.5 million rows, which matches $160/205$ for country and device.

The merge cost $c_m(s)$ depends on what is stored. A sum is 8 bytes and merges with one addition. A HyperLogLog sketch has a fixed size, so each merge costs the same regardless of how many events the cell summarizes. The adaptive state behind `uniq` holds up to 65,536 hashed values, which means its size and merge cost grow with the number of distinct users in the cell. If users rarely repeat within a cell, the total state size across cells is about the same as the number of raw rows. That case shows up in the measurements next.

## Where scanning starts to hurt

### Counters

The easiest win is a rollup that stores counters. At the (tenant, day, country, device) grain, a count and sum for tenant 1 over 90 days dropped from 31 ms to 3 ms. For all tenants over 365 days grouped by device it dropped from 613 ms to 75 ms. At the coarser (tenant, day) grain, the same sum and count over the whole year across all tenants went from 351 ms to 4 ms. These are gains of 8x to 90x. Merging a counter costs about as much as reading one row, and a cell stands in for many rows.

### Distinct counts and percentiles

The next table has the numbers that surprised me. It compares a raw scan with a (tenant, day) rollup that stores a separate state column for each distinct-count variant, and one t-digest for the 95th percentile of latency. Times are medians in milliseconds, raw followed by rollup.

| Query shape (raw rows, rollup cells) | count + sum | `uniq` | `uniqCombined(12)` | `uniqHLL12` | p95 `quantileTDigest` |
|---|---:|---:|---:|---:|---:|
| tenant 1, 90 days, per day (3.4 M, 91) | 18 → 3 | 64 → 95 | 42 → 5 | 40 → 6 | 48 → 8 |
| tenant 1, 365 days, one number (13.7 M, 366) | 65 → 3 | 122 → 188 | 102 → 14 | 104 → 13 | 138 → 21 |
| all tenants, 365 days, per month (80 M, 73,200) | 351 → 4 | 586 → 621 | 565 → 82 | 486 → 86 | 825 → 183 |

![Median time for the all-tenants query, raw and rollup](media/olap-cube-reemergence-clickhouse/measure-latency.svg)

Figure: Median time for the all-tenants query, raw and rollup

The rollup with `uniq` states is slower than the raw scan. Each cell holds a hash set, and the query has to deserialize and merge all of them. Tenant 1 sees about 37,000 events and almost as many distinct users per day, and users rarely repeat within a day for the other tenants either. The sets add up to about the size of the raw column. Switching to a bounded-size state changes the picture. At precision 12, `uniqCombined` and `uniqHLL12` both store a 2,651-byte HyperLogLog, the merge time depends on the number of cells, and the speedup is 6x to 8x. The t-digest for p95 gains 4x to 7x.

The fine-grained rollup, with 10.8 million cells for 80 million rows, behaves differently from the coarse one. I ran five dashboard queries that each ask for count, sum, distinct users and p95 together, against the raw table, the materialized view table, and an aggregate projection with the same grain:

| Query | Raw ms | MV rollup ms | Projection ms |
|---|---:|---:|---:|
| Q1 tenant 1, 90 days, daily | 210 | 225 | 211 |
| Q2 tenant 1, 365 days, top 10 countries | 675 | 454 | 642 |
| Q3 all tenants, 365 days, by device | 2,702 | 3,048 | 3,302 |
| Q4 tenant 150, 30 days, daily | 5 | 7 | 9 |
| Q5 tenant 1, 30 days, iOS only, daily | 53 | 60 | 74 |

The materialized view and the projection gain at most 1.5x, on Q2, and lose on the other four queries. With 7.4 events per cell on average, a cell does not summarize enough rows to repay the cost of merging its states, and the `uniq` state in each cell is nearly as big as the rows it covers. On Q1 the rollup reads about 100 times fewer rows and takes as long, because each row it reads is a state that costs far more to merge than a raw row costs to aggregate. Breaking Q1 down by measure shows where the time goes. Counters take 3 ms in the rollup and 31 ms in the raw table. The `uniq` state takes 125 ms in the rollup and 106 ms raw. The t-digest takes 65 ms in the rollup and 70 ms raw.

The result changes when users repeat. I built a second table with 20 million events where tenant 1 has 350 users producing about 27 events per user per day. A (tenant, day) rollup with `uniq` states then averaged 1.4 KB per cell for tenant 1. The same grain in the main dataset averaged 148 KB per cell. Over all tenants, per month, the raw scan on the second table took 140 ms and the `uniq` rollup 39 ms. For a single tenant over a year the raw scan took 16 ms and the rollup 17 ms, because 3.5 million rows is already cheap. State size follows the number of distinct values per cell, and repetition inside a cell is what makes a distinct-count rollup worthwhile.

### Concurrency and tail latency

A single query is only part of the story. I ran `clickhouse-benchmark` for 20 seconds per setting against a mix of dashboard queries: a random tenant, drawn with the same skew as the data, and a window of 7, 30 or 90 days, returning per-day count, sum, distinct users and p95. Most requests hit small tenants and are fast. A few hit tenant 1 and are not.

| Variant | Clients | QPS | p50 ms | p99 ms | CPU ms per query |
|---|---:|---:|---:|---:|---:|
| raw, `uniq` | 8 | 190 | 18 | 294 | 40 |
| raw, `uniq` | 32 | 188 | 38 | 1,490 | 40 |
| raw, `uniqCombined(12)` | 8 | 218 | 17 | 218 | 34 |
| raw, `uniqCombined(12)` | 32 | 222 | 36 | 1,033 | 33 |
| rollup, `uniqMerge` | 8 | 129 | 43 | 243 | 59 |
| rollup, `uniqMerge` | 32 | 114 | 166 | 1,315 | 66 |
| rollup, `uniqCombinedMerge(12)` | 8 | 483 | 15 | 32 | 14 |
| rollup, `uniqCombinedMerge(12)` | 32 | 507 | 49 | 147 | 14 |

The raw scan saturates the eight cores at about 200 QPS. Adding clients past that point only lengthens the queue, so p99 at 32 clients is 1.0 to 1.5 seconds. The like-for-like comparison is the raw `uniqCombined(12)` scan against the rollup with the same sketch. The rollup serves 2.3x the throughput, uses 2.4x less CPU per query, and cuts p99 at 32 clients from 1,033 ms to 147 ms. The rollup that stores `uniq` states is worse than the scan in throughput, median latency and CPU per query, for the reason given above.

Latency targets make this concrete. If the requirement is a p99 under 200 ms at 32 concurrent users, the scan cannot meet it on this hardware and the sketch rollup can. If the requirement is a p50 under 100 ms for a few users, the scan meets it without any extra machinery.

### Joins, cost and the rest

I did not measure joins, but the mechanism is easy to describe. A dashboard that joins events to a user attributes table, say the plan a user is on, pays for building the right side of the join on every query. A materialized view can resolve the attribute once at insert time and store it as a dimension. The price is that the attribute is frozen as of the event. The documentation is explicit that only inserts into the left-most table of the view's query fire it, so a change in the right-side table never updates the rollup.

Cost per query follows from the CPU column in the table above. At 40 CPU-ms per query, 200 QPS needs all eight cores and 1,000 QPS needs about forty. The sketch rollup, at 14 CPU-ms, needs about fourteen cores for 1,000 QPS. The price is paid at ingest, and the table at the end of the next section shows how much.

## The ClickHouse toolkit

ClickHouse offers several mechanisms that precompute aggregates. They differ in when the work happens, who chooses the table at query time, and what happens when the source data changes.

### Incremental materialized views

An incremental materialized view is an insert trigger. For each block of rows inserted into the source table, ClickHouse runs the view's `SELECT` over that block alone and appends the result to a target table. The target is usually an `AggregatingMergeTree`, whose background merges combine rows with the same sorting key.

```mermaid
flowchart LR
  W[Writer batch] --> E[(events MergeTree)]
  E -->|"each inserted block"| MV[Materialized view SELECT with -State functions]
  MV --> R[(r_day AggregatingMergeTree)]
  R -->|"background merges combine partial states"| R
  Q[Dashboard query] -->|"GROUP BY with -Merge functions"| R
  Q2[Drill-down query] --> E
```

The writer sees one insert. Two tables change, and a failure in the view fails the insert, which the section on late data and backfills demonstrates. The rollup table holds partial states, and merges happen in the background at unpredictable times, so a reader must always merge on read. The raw table stays available for drill-downs.

The definition for the rollup used in the benchmarks:

```sql
CREATE TABLE cube.r_day
(
    tenant_id  UInt16,
    day        Date,
    country    LowCardinality(String),
    device     LowCardinality(String),
    events     SimpleAggregateFunction(sum, UInt64),
    bytes      SimpleAggregateFunction(sum, UInt64),
    users      AggregateFunction(uniq, UInt64),
    latency    AggregateFunction(quantileTDigest(0.95), Float32)
)
ENGINE = AggregatingMergeTree
PARTITION BY toYYYYMM(day)
ORDER BY (tenant_id, day, country, device);

CREATE MATERIALIZED VIEW cube.r_day_mv TO cube.r_day AS
SELECT tenant_id, toDate(ts) AS day, country, device,
       count()                                AS events,
       sum(bytes)                             AS bytes,
       uniqState(user_id)                     AS users,
       quantileTDigestState(0.95)(latency_ms) AS latency
FROM cube.events
GROUP BY tenant_id, day, country, device;
```

The `ORDER BY` of the target is the cube's dimension list, and it doubles as the key that merges group on. The query side uses the matching `-Merge` functions:

```sql
SELECT day,
       sum(events)                      AS events,
       uniqMerge(users)                 AS users,
       quantileTDigestMerge(0.95)(latency) AS p95
FROM cube.r_day
WHERE tenant_id = 1 AND day >= '2026-09-02'
GROUP BY day
ORDER BY day;
```

Plain counters can use `SimpleAggregateFunction(sum, UInt64)` as above, which stores the number directly and lets merges add. The alternative engine for pure counters is `SummingMergeTree`. I built a counters-only table that way: 10.8 million cells took 82 MiB, against 810 MiB for the same cells with the `uniq` and t-digest states.

### -State and -Merge

Every aggregate function has a `-State` form that returns its intermediate state instead of a final value, and a `-Merge` form that combines states and finalizes. The two together are what make partial aggregates composable. Merging per-day states for seven days gives the same answer as aggregating the seven days of raw rows in one pass. I checked this: the `uniq`, `uniqCombined(12)` and `uniqHLL12` results from merging the 73,200 (tenant, day) states equal the results from the raw scan to the last digit, for tenant 1 and for all tenants.

The state type fixes the function, but the quantile level is only nominal. A state declared as `quantileTDigest(0.95)` returned a median of 33.06 when I merged it with `quantileTDigestMerge(0.5)`, and the raw median for the same day was 33.05. That behavior is an implementation detail of the t-digest state, so I would not build a design around it without a test of the functions you actually use.

### Aggregate projections

A projection is a hidden table inside each part of the source table, maintained automatically as parts are written and merged. An aggregate projection stores `-State` values for a `GROUP BY`, and the optimizer rewrites a matching query to read the projection instead of the base table.

```sql
ALTER TABLE cube.events ADD PROJECTION p_day
(
    SELECT tenant_id, toDate(ts) AS day, country, device,
           count(), sum(bytes), uniq(user_id), quantileTDigest(0.95)(latency_ms)
    GROUP BY tenant_id, day, country, device
);
ALTER TABLE cube.events MATERIALIZE PROJECTION p_day SETTINGS mutations_sync = 2;
```

Nobody has to change a query. The same SQL against `cube.events` is rewritten to read the projection, and the `projections` column of `system.query_log` confirms it. Adding and materializing the projection over the 80 million existing rows took 4.2 seconds of wall time. The projection occupied 642 MiB after parts were merged, compared with 810 MiB for the materialized view table at the same grain. Before `OPTIMIZE ... FINAL` merged the base table, the projection had 26.8 million rows and took 925 MiB, because each source part carries its own aggregate rows. The documentation lists the limits: no separate TTL for the projection, no chaining, and no lightweight updates or deletes on tables that have projections. I hit the last one directly: `DELETE FROM cube.events` fails with an error that names the table setting `lightweight_mutation_projection_mode`, whose default is `throw`.

### Refreshable materialized views

A refreshable view runs its query against the full source on a schedule and replaces a target table with the result. It does not need an incremental form of the aggregate, and it can use joins and deduplicating subqueries that an insert trigger cannot. The cost is that every refresh recomputes everything the query touches, and the data is as stale as the refresh interval.

```sql
CREATE MATERIALIZED VIEW trap.top_users_rmv
REFRESH EVERY 2 SECOND
ENGINE = MergeTree ORDER BY tenant AS
SELECT tenant, uniqExact(user) AS exact_users FROM trap.src GROUP BY tenant;
```

That ran as described, and `system.view_refreshes` reported the view as `Scheduled` after the first refresh. The ClickHouse documentation describes incremental views as the better fit for single-table aggregates and reserves refreshable views for cases such as complex joins that do not fit the incremental model. A refreshable view is a good place to keep an exact distinct count that must be right, because it can afford `uniqExact`.

### WITH CUBE, ROLLUP and GROUPING SETS

These are query-time clauses, and they work on rollup tables as well as raw ones. `GROUP BY ... WITH CUBE` returns every subset of the listed keys, with an empty value in the rolled-up columns. `GROUPING SETS` lets you pick the subsets, and `grouping()` tells you which columns were rolled up in each output row. `ROLLUP` returns only the prefix subsets, which suits hierarchies such as country, region and city, and I did not run it here. Here are all four cuboids for tenant 1 over a small slice of the rollup:

```sql
SELECT device, country,
       grouping(device) AS g_dev, grouping(country) AS g_cty,
       sum(events) AS events, uniqMerge(users) AS users
FROM cube.r_day
WHERE tenant_id = 1 AND day >= '2026-11-01'
  AND country IN ('US','IN') AND device IN ('ios','android')
GROUP BY GROUPING SETS ((device, country), (device), (country), ())
ORDER BY g_dev, g_cty, device, country;
```

```text
 device   country  g_dev  g_cty   events   users
 android  IN         0      0      18496   18431
 android  US         0      0      45290   44981
 ios      IN         0      0      19093   19024
 ios      US         0      0      45286   44965
 android  (empty)    0      1      63786   63158
 ios      (empty)    0      1      64379   63693
 (empty)  IN         1      0      37589   37322
 (empty)  US         1      0      90576   89175
 (empty)  (empty)    1      1     128165  125164
```

The same clause can run inside a materialized view, which turns the lattice into a stored cube. One view writes every cuboid into one table, with a `mask` column that records which dimensions were rolled up:

```sql
CREATE TABLE cube_t
(
    tenant_id UInt16, day Date,
    country LowCardinality(String), device LowCardinality(String),
    mask   UInt8,   -- grouping(country) + 2 * grouping(device)
    events SimpleAggregateFunction(sum, UInt64),
    users  AggregateFunction(uniqCombined(12), UInt64)
)
ENGINE = AggregatingMergeTree
PARTITION BY toYYYYMM(day)
ORDER BY (tenant_id, mask, day, country, device);

CREATE MATERIALIZED VIEW cube_mv TO cube_t AS
SELECT tenant_id, toDate(ts) AS day, country, device,
       grouping(country) + 2 * grouping(device) AS mask,
       count() AS events, uniqCombinedState(12)(user_id) AS users
FROM events
GROUP BY GROUPING SETS (
    (tenant_id, day, country, device),
    (tenant_id, day, country),
    (tenant_id, day, device),
    (tenant_id, day));
```

Putting `mask` second in the sort key keeps each cuboid contiguous within a tenant, so a query that names its mask reads one slice. I confirmed the view fires on live inserts on a small table. For the benchmark data I filled the table with the equivalent `INSERT ... SELECT` for tenants 1 to 20, which produced the row counts in the lattice figure at the top: 1,170,923 rows at the finest grain and 7,320 in the apex (one per tenant and day). The empty strings that stand for "all" in rolled-up columns can collide with real empty values, which is the reason to carry the mask.

### The query cache

The query cache stores a result in memory and serves identical queries from it until a time-to-live expires. It is not invalidated when data changes. I inserted a row between two identical cached queries and the second returned the old count (871) while an uncached query returned 872. That suits a dashboard where a minute of staleness is acceptable and many users send the same query. It does nothing for the first execution, and it keys on the query itself, so a different time window or tenant is a different entry.

### What each mechanism costs at ingest

Ingest cost is the price of everything above. I inserted 10 million rows (a time-ordered one-eighth sample of the table, sorted by timestamp, so the sort is included in every figure) into a fresh table with each setup, three times each:

| Setup | Insert time, median | Rows per second | Relative |
|---|---:|---:|---:|
| no rollup | 7.7 s | 1.30 M | 1.0x |
| projection, (tenant, day, country, device), `uniq` + t-digest | 20.2 s | 0.50 M | 2.6x |
| MV, (tenant, day), `uniqCombined(12)` + t-digest | 14.0 s | 0.71 M | 1.8x |
| MV, (tenant, day, country, device), `uniq` + t-digest | 31.3 s | 0.32 M | 4.1x |

A rollup with many cells and heavy states quadruples the insert cost, and a coarse rollup with a small sketch costs less than double. Storage follows the same pattern. The raw table is 1.41 GiB. The fine rollup with `uniq` and t-digest states is 810 MiB, the same with an HLL sketch is 840 MiB, the counters-only version is 82 MiB, and the (tenant, day) rollup carrying three distinct-count variants and a t-digest is 593 MiB for just 73,200 rows. Those last 8 KB per row come from storing the variants side by side for the experiment, and a production rollup would keep one.

## Choosing the dimensions

The cost model gives a working method. Start from the queries and write down the filters and group-bys the dashboards use. A dimension earns a place in the rollup key only if some query filters or groups on it. Then count cells at that grain from the real data, with a query like this one, before building anything:

```sql
SELECT uniqExact(tuple(tenant_id, toDate(ts), country, device)) AS cells,
       count() / cells AS events_per_cell
FROM cube.events;
```

Three rules came out of the measurements.

First, keep the rows per cell high, in the tens for counters and in the hundreds or more for sketches. Daily grain gave 7.4 rows per cell on average with four dimensions, and hourly grain gave 1.2. Moving a dimension out of the key and into a second, separate rollup is often better than a wide key: a rollup for (tenant, day, country) has 27 events per cell and one for (tenant, day, device, event type) has 45, and together they cover the common breakdowns at far higher compaction than the single 2.6-per-cell rollup that contains everything. A query that mixes country with device or event type needs a third rollup or a scan.

Second, leave out dimensions that behave like identifiers. Grouping by (tenant, day, path) produced 79,993,486 cells for 80 million rows, and grouping by user produced 79,756,914. Those rollups are copies of the table with extra overhead.

Third, expect skew. The rollup pays off for the large tenants, where cells are dense, and adds almost nothing for small ones. One option is to accept this and keep the single rollup, since small tenants are cheap on either path. Another is to roll up at a coarser grain for everyone and let big tenants have a finer table of their own. I did not build the second layout.

The cuboid lattice has a practical consequence. The finest cuboid dominates storage, so a stored cube of all the subsets costs only modestly more than its base cuboid, while giving every coarser query a short path. If the base cuboid is worth building, the coarse ones come cheaply. If the base cuboid is no smaller than the data, coarser cuboids are the only part worth keeping.

## Distinct counts and percentiles inside a cube

A cube works because a cell can be combined with other cells to answer a coarser question. Sums, counts, minimums and maximums combine exactly. Averages combine if you store the sum and the count. Distinct counts and percentiles do not combine from finished numbers. I confirmed this on a toy table: for tenant 0 over seven days, the sum of the seven daily distinct counts was 337 and the true distinct count over the week was 53. Storing the state fixes the problem, and the state is where the size and accuracy trade-offs live.

I measured the serialized state size for several functions as the number of rows behind the state grows, using tenant 1 data:

| Rows in the state | `uniq` | `uniqCombined` (default) | `uniqCombined(12)` | `uniqHLL12` | `uniqExact` | `quantile` | `quantileTDigest` | `quantileDD` |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 43 B | 42 B | 42 B | 82 B | 81 B | 85 B | 81 B | 129 B |
| 1,000 | 4.0 KB | 4.0 KB | 2.7 KB | 2.7 KB | 8.0 KB | 4.0 KB | 2.1 KB | 1.9 KB |
| 100,000 | 197 KB | 82 KB | 2.7 KB | 2.7 KB | 786 KB | 33 KB | 4.5 KB | 3.3 KB |
| 3,000,000 | 240 KB | 82 KB | 2.7 KB | 2.7 KB | 15.2 MB | 33 KB | 6.3 KB | 3.8 KB |

A few details matter for design. The `uniq` state stops growing at about 240 KB because it caps its sample at 65,536 hashes, so it is large for any cell that has more than a few thousand distinct values. The default `uniqCombined` uses precision 17 and plateaus at 82 KB, while precision 12 stays at 2.7 KB. The plain `quantile` reservoir tops out at 33 KB. The t-digest and DDSketch variants stay within a few kilobytes. For small cells the fixed-size sketches are larger than the data they summarize: a cell with a thousand rows takes 2.7 KB in an HLL state.

Accuracy matters as much as size. Against `uniqExact` over the full year, the approximate functions came out as follows:

| Scope | Exact | `uniq` | `uniqCombined(12)` | `uniqHLL12` |
|---|---:|---:|---:|---:|
| tenant 1, 365 days | 2,969,279 | +0.8% | +2.7% | -1.4% |
| all tenants, 365 days | 34,230,693 | -0.2% | +4.1% | -1.7% |

The `uniq` function is the most accurate of the three, and also the one whose state stops being compact. The argument to `uniqCombined` is the HyperLogLog precision, and 12 is a deliberately small value that I chose to keep the state at 2.7 KB. The errors I measured at that setting are larger than I would want for a headline metric. The default precision of 17 would cost up to 82 KB per cell, and I did not measure its accuracy or the speed of merging it.

The practical rule is to decide the error budget first. A dashboard that shows "about 34 million users" tolerates a few percent. Billing or compliance reporting does not, and belongs on `uniqExact` over raw data, or in a refreshable view that can afford it.

## Late data, backfills and the ways a rollup goes wrong

A rollup is a second copy of the data that is kept in sync by convention, so most of its failure modes are about the two copies disagreeing. I reproduced each of the following on a small table, in `07_traps.sql`, `10b_more_traps.sql` and `12_repair_partition.sql`.

**The view only sees inserts made after it exists.** I created a view on a source table that held 1,000 rows. The rollup held 0. Existing data has to be backfilled, and ClickHouse will not do it for you.

**A naive backfill double counts.** With the view attached, 200 live rows had already reached the rollup. A backfill of the whole source, written as an ordinary `INSERT ... SELECT`, added all 1,200 source rows again and the rollup reported 1,400. The true total was 1,200.

```mermaid
sequenceDiagram
  participant W as Writers
  participant S as events
  participant V as Materialized view
  participant R as Rollup table
  participant B as Backfill job
  Note over W,B: Pause writers, or accept a short ambiguous window
  B->>R: CREATE rollup table (partitioned like the source)
  B->>V: CREATE MATERIALIZED VIEW (new inserts now flow to the rollup)
  B->>B: Note cutoff T0 from an insert-time column
  Note over W,B: Resume writers
  W->>S: INSERT rows (inserted_at >= T0)
  S-->>V: block
  V->>R: partial states
  B->>S: SELECT WHERE inserted_at < T0 GROUP BY cell
  B->>R: INSERT backfilled states, one partition at a time
  B->>R: Compare per-partition counts with the source
```

The diagram shows the order I would use. The backfill filter has to follow the moment the view started to receive rows. Event time is a poor cutoff when late events can arrive, because an event stamped before the cutoff can be inserted after it. An insert-time column such as `inserted_at DateTime DEFAULT now()` on the source gives a cutoff that late data cannot cross. My toy test used event time on a clean dataset. The rollup was emptied, 100 new rows reached it through the view, and a backfill of the rows older than 25 November, the date of the first of those new rows, brought it to 1,300, which was the true total. The race at the moment of `CREATE MATERIALIZED VIEW` remains for writers that are active, and I would deal with it by pausing them or by checking counts afterwards.

**Reconciliation and repair are cheap if the rollup is partitioned like the source.** In a second toy test I double counted October on purpose. A per-month comparison showed 1,786 rollup events against 893 source events for 202610 and matching totals for the other months. `ALTER TABLE ... DROP PARTITION 202610` followed by a backfill of that month fixed it, and every month matched. The pattern needs the rollup to be partitioned on the same boundary as the source, which is why the benchmark tables share a monthly partition key.

**Unmerged rows are partial results.** Late events do not break an `AggregatingMergeTree` rollup. They land in the old day's cell as another partial row, and a merge combines it later. In the test, three late inserts for one tenant and day produced four stored rows for one key, with event counts of 1, 1, 1 and 48. A `SELECT` without `GROUP BY` and the `-Merge` functions returns those four rows. The correct form returned 51 events and 51 users. `FINAL` also returns one merged row per key, but it performs the merge on every read. For rollups, grouping with `-Merge` is the form to put in views and applications.

**Updates and deletes in the source never reach the rollup.** I deleted every row for one tenant from the source. The source then held 0 rows for that tenant and the rollup still showed 433. The view fires on inserts and nothing else, so any process that changes data outside an insert, such as `DELETE`, `UPDATE` or a mutation, leaves the rollup unchanged. The ClickHouse documentation describes the view as an insert trigger. I tested `DELETE` only, and I would test `ATTACH PARTITION` before trusting it either way. If the source gets corrections, rebuild the affected partitions of the rollup from it, as above.

**A view over a deduplicating source counts the duplicates.** I put a view on a `ReplacingMergeTree` table of orders. Order 1 (amount 100) was inserted twice, the second time with a newer version, and order 2 (amount 50) once. After a forced merge the table held 2 rows with a total of 150. The rollup counted 3 rows with a total of 250. The merge removes the old version from the source, and the view had already counted both. Anything where the source collapses, replaces or cancels rows at merge time needs a different design, such as a refreshable view.

**A failing view fails the insert, and the source row may already exist.** I made a view throw on one value. The client received an exception, and the source table kept the row. It held 3 rows against 2 in the rollup. A client that retries the failed insert will write the row to the source twice. Errors in the view's `SELECT` therefore need testing with realistic data before the view goes into production, and a retry policy has to account for them. I ran this on a plain `MergeTree`. Replicated tables add insert deduplication, and I did not test how it interacts with views.

**Caches hide changes.** The query cache returned 871 after the source had 872 rows, as described above. That is the designed behavior, and it matters when a cached dashboard sits next to a rollup that is meant to be fresh.

## When not to build a cube

The measurements suggest a short list of cases where the rollup does not pay.

- **The query is ad hoc.** If filters and group-bys change from one question to the next, no rollup covers them, and a good sort key plus skip indexes on the raw table will do more.
- **The table is small or the sort key already prunes well.** Tenant 150's dashboard took 5 ms from the raw table and 7 ms from the rollup. At that size the rollup adds ingest cost and nothing else.
- **The cells are sparse.** With 7.4 events per cell on average, the fine rollup and the projection tied with the scan. A coarser grain, or no rollup, is the better choice.
- **The key contains an identifier.** Path, session, user and request id produce one cell per row.
- **The measure must be exact and non-additive.** Exact distinct counts and arbitrary percentiles cannot be rolled up without keeping the full state, and the full state of `uniqExact` is 15 MB for three million rows.
- **The source is mutated or collapsed at merge time.** A view will not follow updates, deletes, or replacing merges.
- **Load is low and latency is already fine.** Eight cores serve about 200 of these dashboard queries per second. A product below that load does not need a cube to meet a p99 of a few hundred milliseconds.

For the remaining cases, the next diagram gives the order in which I would make the decisions.

```mermaid
flowchart TD
  A[Which query is expensive or too frequent?] --> B{Same dimensions and measures every time?}
  B -->|"no, ad hoc"| C[Scan. Tune sort key and skip indexes. Use the query cache for repeats]
  B -->|yes| D{Events per cell at the finest useful grain}
  D -->|"few, under about 10"| E[Coarser grain, or keep scanning]
  D -->|"many"| F{Measures}
  F -->|"exact distinct, arbitrary quantiles"| G[Scan, or accept a sketch with a stated error]
  F -->|"counters, sketches"| H{Source and lifecycle}
  H -->|"append-only single table"| I{Need own TTL, chaining, or a different table engine?}
  I -->|no| J[Aggregate projection]
  I -->|yes| K[Incremental MV into AggregatingMergeTree]
  H -->|"joins, replacing merges, corrections"| L[Refreshable MV, or rebuild partitions]
  J --> M[Partition like the source and reconcile counts]
  K --> M
  L --> M
```

For the dashboards that motivated this post, a tenant-level panel with count, sum, distinct users and p95 over 7 to 90 days, my choice from these measurements is a (tenant, day) rollup in an `AggregatingMergeTree`, with an HLL-style distinct-count state and a t-digest, fed by an incremental view and partitioned monthly like the source. On this data it served 2.3x the queries per second at 2.4x less CPU per query, and its p99 at 32 clients was 147 ms. I did not measure an aggregate projection at that coarse grain, and it is the first thing I would try if no separate TTL or chaining is needed, since the query text stays the same. Country and device breakdowns need the finer (tenant, day, country, device) grain. On this data it paid off only for the cheapest measures, the counters, and I would add it for the largest tenants first, where the cells are dense, and check events per cell before extending it to the rest.
