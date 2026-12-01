-- A coarser grain: one row per (tenant, day). About 1,100 raw events per cell on average.
CREATE TABLE cube.r_tenant_day
(
    tenant_id   UInt16,
    day         Date,
    events      SimpleAggregateFunction(sum, UInt64),
    bytes       SimpleAggregateFunction(sum, UInt64),
    users_uniq  AggregateFunction(uniq, UInt64),
    users_comb  AggregateFunction(uniqCombined(12), UInt64),
    users_hll   AggregateFunction(uniqHLL12, UInt64),
    latency     AggregateFunction(quantileTDigest(0.95), Float32)
)
ENGINE = AggregatingMergeTree
PARTITION BY toYYYYMM(day)
ORDER BY (tenant_id, day);

INSERT INTO cube.r_tenant_day
SELECT tenant_id, toDate(ts) AS day, count(), sum(bytes),
       uniqState(user_id), uniqCombinedState(12)(user_id), uniqHLL12State(user_id), quantileTDigestState(0.95)(latency_ms)
FROM cube.events GROUP BY tenant_id, day;
