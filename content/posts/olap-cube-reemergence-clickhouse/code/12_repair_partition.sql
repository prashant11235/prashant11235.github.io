-- Repairing a drifted rollup: compare per-month counts, drop the bad partition, rebuild it from the source.
DROP TABLE IF EXISTS trap.p_src SYNC; DROP TABLE IF EXISTS trap.p_mv SYNC; DROP TABLE IF EXISTS trap.p_roll SYNC;
CREATE TABLE trap.p_src (ts DateTime, tenant UInt8, user UInt32) ENGINE = MergeTree PARTITION BY toYYYYMM(ts) ORDER BY (tenant, ts);
CREATE TABLE trap.p_roll (tenant UInt8, day Date, events SimpleAggregateFunction(sum, UInt64), users AggregateFunction(uniq, UInt32))
ENGINE = AggregatingMergeTree PARTITION BY toYYYYMM(day) ORDER BY (tenant, day);
CREATE MATERIALIZED VIEW trap.p_mv TO trap.p_roll AS SELECT tenant, toDate(ts) AS day, count() AS events, uniqState(user) AS users FROM trap.p_src GROUP BY tenant, day;
INSERT INTO trap.p_src SELECT toDateTime('2026-10-01 00:00:00') + number * 3000, number % 3, number % 40 FROM numbers(2000);
-- simulate the mistake: a naive backfill of October on top of what the view already caught
INSERT INTO trap.p_roll SELECT tenant, toDate(ts), count(), uniqState(user) FROM trap.p_src WHERE toYYYYMM(ts) = 202610 GROUP BY tenant, toDate(ts);

SELECT 'drift check' AS step, month, r.rollup_events, s.source_events
FROM (SELECT toYYYYMM(day) AS month, sum(events) AS rollup_events FROM trap.p_roll GROUP BY month) AS r
JOIN (SELECT toYYYYMM(ts) AS month, count() AS source_events FROM trap.p_src GROUP BY month) AS s USING (month)
ORDER BY month FORMAT PrettyCompactMonoBlock;

ALTER TABLE trap.p_roll DROP PARTITION 202610;
INSERT INTO trap.p_roll SELECT tenant, toDate(ts), count(), uniqState(user) FROM trap.p_src WHERE toYYYYMM(ts) = 202610 GROUP BY tenant, toDate(ts);

SELECT 'after rebuild' AS step, month, r.rollup_events, s.source_events
FROM (SELECT toYYYYMM(day) AS month, sum(events) AS rollup_events FROM trap.p_roll GROUP BY month) AS r
JOIN (SELECT toYYYYMM(ts) AS month, count() AS source_events FROM trap.p_src GROUP BY month) AS s USING (month)
ORDER BY month FORMAT PrettyCompactMonoBlock;
