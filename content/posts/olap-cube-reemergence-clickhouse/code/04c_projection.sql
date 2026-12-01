-- (b) Aggregate projection on the base table, same grain.
ALTER TABLE cube.events ADD PROJECTION p_day
(
    SELECT tenant_id, toDate(ts) AS day, country, device,
           count(), sum(bytes), uniq(user_id), quantileTDigest(0.95)(latency_ms)
    GROUP BY tenant_id, day, country, device
);
ALTER TABLE cube.events MATERIALIZE PROJECTION p_day SETTINGS mutations_sync = 2;
