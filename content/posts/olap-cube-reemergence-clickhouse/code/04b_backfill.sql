INSERT INTO cube.r_day
SELECT tenant_id, toDate(ts) AS day, country, device,
       count(), sum(bytes), uniqState(user_id), quantileTDigestState(0.95)(latency_ms)
FROM cube.events
GROUP BY tenant_id, day, country, device;
