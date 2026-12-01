INSERT INTO trap.cube_t
SELECT tenant_id, toDate(ts) AS day, country, device, grouping(country) + 2 * grouping(device) AS mask, count(), uniqCombinedState(12)(user_id)
FROM cube.events WHERE tenant_id <= 20
GROUP BY GROUPING SETS ((tenant_id, day, country, device), (tenant_id, day, country), (tenant_id, day, device), (tenant_id, day));
SELECT mask, count() AS stored_rows FROM trap.cube_t GROUP BY mask ORDER BY mask FORMAT PrettyCompactMonoBlock;
-- read a rolled-up cell: distinct users per day for tenant 1, all countries, all devices (mask 3)
SELECT day, sum(events) AS events, uniqCombinedMerge(12)(users) AS users FROM trap.cube_t WHERE tenant_id = 1 AND mask = 3 AND day >= '2026-11-25' GROUP BY day ORDER BY day FORMAT PrettyCompactMonoBlock;
