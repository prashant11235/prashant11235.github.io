-- ===== Query cache: a repeat is served from memory, and new data does not invalidate it before the TTL =====
SYSTEM CLEAR QUERY CACHE;
SELECT count() AS events_in_src FROM trap.src SETTINGS use_query_cache = 1, query_cache_ttl = 60;   -- run 1: miss, stored
INSERT INTO trap.src VALUES ('2026-12-01 10:00:00', 2, 1, 1);
SELECT count() AS events_in_src FROM trap.src SETTINGS use_query_cache = 1, query_cache_ttl = 60;   -- run 2: same text, hit
SELECT count() AS events_in_src FROM trap.src;                                                       -- no cache
SELECT count() AS cache_entries FROM system.query_cache;

-- ===== Refreshable materialized view: full recompute on a schedule =====
DROP TABLE IF EXISTS trap.top_users_rmv;
CREATE MATERIALIZED VIEW trap.top_users_rmv REFRESH EVERY 2 SECOND ENGINE = MergeTree ORDER BY tenant AS
SELECT tenant, uniqExact(user) AS exact_users, now() AS refreshed_at FROM trap.src GROUP BY tenant;
SELECT sleep(3);
SELECT 'refreshable view contents' AS q, tenant, exact_users FROM trap.top_users_rmv ORDER BY tenant;
SELECT view, status, last_success_time IS NOT NULL AS ok, exception FROM system.view_refreshes WHERE database = 'trap';
DROP VIEW trap.top_users_rmv;
