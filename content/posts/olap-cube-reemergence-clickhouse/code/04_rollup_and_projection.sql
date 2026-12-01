-- (a) Incremental materialized view: target table + MV. The 80M existing rows are backfilled separately (04b).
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
SELECT
    tenant_id,
    toDate(ts) AS day,
    country,
    device,
    count()                                AS events,
    sum(bytes)                             AS bytes,
    uniqState(user_id)                     AS users,
    quantileTDigestState(0.95)(latency_ms) AS latency
FROM cube.events
GROUP BY tenant_id, day, country, device;
