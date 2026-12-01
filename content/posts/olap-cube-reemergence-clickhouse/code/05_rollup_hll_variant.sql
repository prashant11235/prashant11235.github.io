-- Same rollup, but the distinct-count state is a fixed-size HyperLogLog (uniqHLL12) instead of uniq's adaptive hash set.
CREATE TABLE cube.r_day_hll
(
    tenant_id  UInt16,
    day        Date,
    country    LowCardinality(String),
    device     LowCardinality(String),
    events     SimpleAggregateFunction(sum, UInt64),
    bytes      SimpleAggregateFunction(sum, UInt64),
    users      AggregateFunction(uniqHLL12, UInt64),
    latency    AggregateFunction(quantileTDigest(0.95), Float32)
)
ENGINE = AggregatingMergeTree
PARTITION BY toYYYYMM(day)
ORDER BY (tenant_id, day, country, device);

INSERT INTO cube.r_day_hll
SELECT tenant_id, toDate(ts) AS day, country, device,
       count(), sum(bytes), uniqHLL12State(user_id), quantileTDigestState(0.95)(latency_ms)
FROM cube.events
GROUP BY tenant_id, day, country, device;

-- same table but without any distinct/quantile state: counters only
CREATE TABLE cube.r_day_counters
(
    tenant_id  UInt16,
    day        Date,
    country    LowCardinality(String),
    device     LowCardinality(String),
    events     UInt64,
    bytes      UInt64
)
ENGINE = SummingMergeTree
PARTITION BY toYYYYMM(day)
ORDER BY (tenant_id, day, country, device);

INSERT INTO cube.r_day_counters
SELECT tenant_id, toDate(ts), country, device, count(), sum(bytes) FROM cube.events GROUP BY ALL;
