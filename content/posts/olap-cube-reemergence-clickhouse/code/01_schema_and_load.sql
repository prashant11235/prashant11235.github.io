-- Synthetic product-analytics events. 80M rows over 365 days, 200 tenants with a skewed
-- size distribution (tenant 1 holds roughly 17% of all rows).
DROP DATABASE IF EXISTS cube SYNC;
CREATE DATABASE cube;

CREATE TABLE cube.events
(
    ts          DateTime,
    tenant_id   UInt16,
    country     LowCardinality(String),
    device      LowCardinality(String),
    event_type  LowCardinality(String),
    user_id     UInt64,
    status      UInt16,
    bytes       UInt32,
    latency_ms  Float32,
    path        String            -- carried only to give rows realistic bulk; no query reads it
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (tenant_id, ts);

INSERT INTO cube.events
WITH
    toUInt16(floor(pow(rand32() / 4294967296, 3) * 200) + 1) AS t
SELECT
    toDateTime('2025-12-01 00:00:00') + intDiv(rand32(1), 136) AS ts,        -- spread over ~365 days
    t AS tenant_id,
    ['US','IN','GB','DE','FR','BR','JP','CA','AU','NL','ES','IT','MX','SE','PL','KR','SG','ID','TR','ZA',
     'AR','CH','NO','DK','FI','IE','PT','AT','BE','CZ','NZ','TH','VN','PH','MY','AE','SA','EG','NG','KE'][1 + toUInt8(floor(pow(rand32(8) / 4294967296, 2) * 40))] AS country,
    ['desktop','ios','android','tv'][1 + intDiv(rand32(2), 1073741824)] AS device,
    ['pageview','click','search','purchase','signup','error'][1 + toUInt8(least(5, floor(pow(rand32(3) / 4294967296, 2) * 6)))] AS event_type,
    toUInt64(t) * 100000000 + (rand64(4) % toUInt64(500 + 3000000 / pow(t, 0.7))) AS user_id,
    [200,200,200,200,200,200,200,200,301,404,500][1 + rand32(5) % 11] AS status,
    toUInt32(exp(randNormal(8, 1.5))) AS bytes,
    toFloat32(exp(randNormal(3.5, 0.9))) AS latency_ms,
    concat('/p/', hex(rand32(6) % 50000), '/', hex(rand32(7) % 997)) AS path
FROM numbers(80000000);
