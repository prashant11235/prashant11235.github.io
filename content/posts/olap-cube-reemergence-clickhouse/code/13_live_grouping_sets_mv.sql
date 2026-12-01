-- Does an MV with GROUPING SETS work on live inserts? (small table)
DROP TABLE IF EXISTS trap.g_mv SYNC; DROP TABLE IF EXISTS trap.g_t SYNC; DROP TABLE IF EXISTS trap.g_src SYNC;
CREATE TABLE trap.g_src (ts DateTime, tenant UInt8, country LowCardinality(String), device LowCardinality(String), user UInt32) ENGINE = MergeTree ORDER BY ts;
CREATE TABLE trap.g_t (tenant UInt8, day Date, country LowCardinality(String), device LowCardinality(String), mask UInt8,
  events SimpleAggregateFunction(sum, UInt64), users AggregateFunction(uniqCombined(12), UInt32))
ENGINE = AggregatingMergeTree ORDER BY (tenant, mask, day, country, device);
CREATE MATERIALIZED VIEW trap.g_mv TO trap.g_t AS
SELECT tenant, toDate(ts) AS day, country, device, grouping(country) + 2 * grouping(device) AS mask, count() AS events, uniqCombinedState(12)(user) AS users
FROM trap.g_src
GROUP BY GROUPING SETS ((tenant, day, country, device), (tenant, day, country), (tenant, day, device), (tenant, day));
INSERT INTO trap.g_src SELECT toDateTime('2026-12-01 00:00:00') + number * 60, 1, ['US','IN'][1 + number % 2], ['ios','android','tv'][1 + number % 3], number % 100 FROM numbers(600);
SELECT mask, count() AS stored_rows, sum(events) AS events FROM trap.g_t GROUP BY mask ORDER BY mask FORMAT PrettyCompactMonoBlock;
