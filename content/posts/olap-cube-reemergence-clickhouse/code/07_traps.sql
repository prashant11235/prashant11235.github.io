DROP DATABASE IF EXISTS trap SYNC;
CREATE DATABASE trap;

-- ===== Trap 1: a materialized view only sees inserts made after it exists =====
CREATE TABLE trap.src (ts DateTime, tenant UInt8, user UInt32, bytes UInt32) ENGINE = MergeTree ORDER BY (tenant, ts);
INSERT INTO trap.src SELECT toDateTime('2026-11-01 00:00:00') + number * 600, number % 3, number % 50, 100 FROM numbers(1000);
CREATE TABLE trap.daily (tenant UInt8, day Date, events SimpleAggregateFunction(sum, UInt64), bytes SimpleAggregateFunction(sum, UInt64), users AggregateFunction(uniq, UInt32))
ENGINE = AggregatingMergeTree ORDER BY (tenant, day);
CREATE MATERIALIZED VIEW trap.daily_mv TO trap.daily AS
SELECT tenant, toDate(ts) AS day, count() AS events, sum(bytes) AS bytes, uniqState(user) AS users FROM trap.src GROUP BY tenant, day;

SELECT 'T1 rollup rows right after CREATE MATERIALIZED VIEW (source has 1000 rows):' AS note, sum(events) AS rollup_events FROM trap.daily;

-- ===== Trap 2: backfill without a cutoff double counts what the view already caught =====
INSERT INTO trap.src SELECT toDateTime('2026-11-20 00:00:00') + number * 600, number % 3, number % 50, 100 FROM numbers(200); -- live traffic, caught by the view
SELECT 'T2a live rows seen by view:' AS note, sum(events) AS rollup_events FROM trap.daily;
-- naive backfill of the whole table
INSERT INTO trap.daily SELECT tenant, toDate(ts), count(), sum(bytes), uniqState(user) FROM trap.src GROUP BY tenant, toDate(ts);
SELECT 'T2b after naive backfill (truth is 1200):' AS note, sum(events) AS rollup_events FROM trap.daily;

-- the correct cutover: truncate, then backfill only rows older than the first row the view saw
TRUNCATE TABLE trap.daily;
INSERT INTO trap.src SELECT toDateTime('2026-11-25 00:00:00') + number * 600, number % 3, number % 50, 100 FROM numbers(100); -- view is attached, but target was truncated, so it re-sees only these 100
-- cutoff = time of the first insert the (fresh) rollup saw. Rows before it come from the backfill.
SELECT 'T2c rollup before backfill:' AS note, sum(events) AS rollup_events FROM trap.daily;
INSERT INTO trap.daily SELECT tenant, toDate(ts), count(), sum(bytes), uniqState(user) FROM trap.src WHERE ts < '2026-11-25 00:00:00' GROUP BY tenant, toDate(ts);
SELECT 'T2d after cutoff backfill (truth is 1300):' AS note, sum(events) AS rollup_events FROM trap.daily;

-- ===== Trap 3: late data lands as extra partial rows; unmerged parts are partial rows =====
INSERT INTO trap.src VALUES ('2026-11-02 23:00:00', 0, 900, 10);
INSERT INTO trap.src VALUES ('2026-11-02 23:30:00', 0, 901, 10);
INSERT INTO trap.src VALUES ('2026-11-02 23:59:00', 0, 902, 10);
SELECT 'T3 parts / rows in the rollup before OPTIMIZE:' AS note, count() AS parts, sum(rows) AS stored_rows FROM system.parts WHERE database = 'trap' AND table = 'daily' AND active;
SELECT 'T3 stored rows for tenant 0 on 2026-11-02 (no GROUP BY):' AS note, events AS events_in_row FROM trap.daily WHERE tenant = 0 AND day = '2026-11-02';
SELECT 'T3 correct answer (GROUP BY + merge):' AS note, sum(events) AS events, uniqMerge(users) AS users FROM trap.daily WHERE tenant = 0 AND day = '2026-11-02';

-- ===== Trap 4: non-additive measures cannot be re-aggregated from finished numbers =====
SELECT 'T4 sum of daily distinct users vs distinct users over the week (tenant 0, Nov 1-7):' AS note,
       sum(d) AS sum_of_daily_uniq, (SELECT uniqMerge(users) FROM trap.daily WHERE tenant = 0 AND day BETWEEN '2026-11-01' AND '2026-11-07') AS true_uniq
FROM (SELECT uniqMerge(users) AS d FROM trap.daily WHERE tenant = 0 AND day BETWEEN '2026-11-01' AND '2026-11-07' GROUP BY day);

-- ===== Trap 5: updates and deletes in the source never reach the rollup =====
SELECT 'T5 before delete: source rows / rollup events (tenant 1):' AS note,
  (SELECT count() FROM trap.src WHERE tenant = 1) AS src_rows, (SELECT sum(events) FROM trap.daily WHERE tenant = 1) AS rollup_events;
DELETE FROM trap.src WHERE tenant = 1;
SELECT 'T5 after DELETE FROM src: source rows / rollup events (tenant 1):' AS note,
  (SELECT count() FROM trap.src WHERE tenant = 1) AS src_rows, (SELECT sum(events) FROM trap.daily WHERE tenant = 1) AS rollup_events;

-- ===== Trap 6: a ReplacingMergeTree source is deduplicated at merge time, the view is not =====
CREATE TABLE trap.orders (id UInt32, status String, amount UInt32, v UInt32) ENGINE = ReplacingMergeTree(v) ORDER BY id;
CREATE TABLE trap.orders_total (n SimpleAggregateFunction(sum, UInt64), amount SimpleAggregateFunction(sum, UInt64)) ENGINE = AggregatingMergeTree ORDER BY tuple();
CREATE MATERIALIZED VIEW trap.orders_total_mv TO trap.orders_total AS SELECT count() AS n, sum(amount) AS amount FROM trap.orders;
INSERT INTO trap.orders VALUES (1, 'created', 100, 1), (2, 'created', 50, 1);
INSERT INTO trap.orders VALUES (1, 'paid', 100, 2);
OPTIMIZE TABLE trap.orders FINAL;
SELECT 'T6 orders table after merge (rows, amount):' AS note, count() AS n, sum(amount) AS amount FROM trap.orders;
SELECT 'T6 rollup of the same table (n, amount):' AS note, sum(n) AS n, sum(amount) AS amount FROM trap.orders_total;
