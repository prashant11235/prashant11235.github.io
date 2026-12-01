-- ===== WITH CUBE / ROLLUP / GROUPING SETS on the rollup table =====
SELECT 'WITH CUBE' AS q;
SELECT device, country, sum(events) AS events
FROM cube.r_day WHERE tenant_id = 150 AND day >= '2026-11-01' AND country IN ('US','IN') AND device IN ('ios','android')
GROUP BY device, country WITH CUBE ORDER BY device, country FORMAT PrettyCompactMonoBlock;

SELECT 'GROUPING SETS with grouping() marker' AS q;
SELECT device, country, grouping(device) AS g_dev, grouping(country) AS g_cty, sum(events) AS events, uniqMerge(users) AS users
FROM cube.r_day WHERE tenant_id = 1 AND day >= '2026-11-01' AND country IN ('US','IN') AND device IN ('ios','android')
GROUP BY GROUPING SETS ((device, country), (device), (country), ())
ORDER BY g_dev, g_cty, device, country FORMAT PrettyCompactMonoBlock;

-- ===== A stored cube: one MV that writes every grouping set into one AggregatingMergeTree =====
CREATE DATABASE IF NOT EXISTS trap;
DROP TABLE IF EXISTS trap.cube_mv; DROP TABLE IF EXISTS trap.cube_t;
CREATE TABLE trap.cube_t
(
    tenant_id UInt16, day Date,
    country LowCardinality(String), device LowCardinality(String),
    mask UInt8,                         -- grouping(country) + 2 * grouping(device): which dimensions are rolled up
    events SimpleAggregateFunction(sum, UInt64),
    users  AggregateFunction(uniqCombined(12), UInt64)
)
ENGINE = AggregatingMergeTree PARTITION BY toYYYYMM(day) ORDER BY (tenant_id, mask, day, country, device);

CREATE MATERIALIZED VIEW trap.cube_mv TO trap.cube_t AS
SELECT tenant_id, toDate(ts) AS day, country, device,
       grouping(country) + 2 * grouping(device) AS mask,
       count() AS events, uniqCombinedState(12)(user_id) AS users
FROM cube.events
GROUP BY GROUPING SETS ((tenant_id, day, country, device), (tenant_id, day, country), (tenant_id, day, device), (tenant_id, day));

-- the stored cube is filled by 08b.sql, so detach the live view from cube.events afterwards
DROP VIEW trap.cube_mv;
