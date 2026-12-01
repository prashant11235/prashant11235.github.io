-- ===== a failing view fails the insert, but is the source row still written? =====
CREATE TABLE trap.s2 (id UInt32, v UInt32) ENGINE = MergeTree ORDER BY id;
CREATE TABLE trap.s2_t (id UInt32, c UInt64) ENGINE = SummingMergeTree ORDER BY id;
CREATE MATERIALIZED VIEW trap.s2_mv TO trap.s2_t AS SELECT id, count() AS c FROM trap.s2 WHERE throwIf(v = 777, 'boom') = 0 GROUP BY id;
INSERT INTO trap.s2 VALUES (1, 1), (2, 2);
INSERT INTO trap.s2 VALUES (3, 777);
SELECT 'source rows' AS t, count() FROM trap.s2 UNION ALL SELECT 'rollup rows', sum(c) FROM trap.s2_t;
