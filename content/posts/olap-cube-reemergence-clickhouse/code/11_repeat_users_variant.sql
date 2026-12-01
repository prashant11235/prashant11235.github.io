-- Variant dataset: 20M events, but users repeat heavily (about 26 events per user per day for tenant 1,
-- so most users appear several times inside one day). Used to see how uniq state size depends on repetition.
DROP TABLE IF EXISTS cube.events_rep SYNC;
CREATE TABLE cube.events_rep (ts DateTime, tenant_id UInt16, user_id UInt64, latency_ms Float32)
ENGINE = MergeTree PARTITION BY toYYYYMM(ts) ORDER BY (tenant_id, ts);

INSERT INTO cube.events_rep
WITH toUInt16(floor(pow(rand32() / 4294967296, 3) * 200) + 1) AS t
SELECT toDateTime('2025-12-01 00:00:00') + intDiv(rand32(1), 136), t,
       toUInt64(t) * 100000000 + (rand64(4) % toUInt64(50 + 300 / pow(t, 0.7))),
       toFloat32(exp(randNormal(3.5, 0.9)))
FROM numbers(20000000);

DROP TABLE IF EXISTS cube.r_rep_tenant_day SYNC;
CREATE TABLE cube.r_rep_tenant_day (tenant_id UInt16, day Date, events SimpleAggregateFunction(sum, UInt64),
  users_uniq AggregateFunction(uniq, UInt64), users_comb AggregateFunction(uniqCombined(12), UInt64))
ENGINE = AggregatingMergeTree PARTITION BY toYYYYMM(day) ORDER BY (tenant_id, day);
INSERT INTO cube.r_rep_tenant_day
SELECT tenant_id, toDate(ts), count(), uniqState(user_id), uniqCombinedState(12)(user_id) FROM cube.events_rep GROUP BY tenant_id, toDate(ts);
