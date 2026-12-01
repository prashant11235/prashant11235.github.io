-- How many rows would each candidate rollup have? Measured on cube.events.
SELECT 'raw events' AS rollup, count() AS rows FROM cube.events
UNION ALL SELECT 'tenant, day',                          uniqExact(tuple(tenant_id, toDate(ts))) FROM cube.events
UNION ALL SELECT 'tenant, day, country',                 uniqExact(tuple(tenant_id, toDate(ts), country)) FROM cube.events
UNION ALL SELECT 'tenant, day, device, event_type',      uniqExact(tuple(tenant_id, toDate(ts), device, event_type)) FROM cube.events
UNION ALL SELECT 'tenant, day, country, device, event_type', uniqExact(tuple(tenant_id, toDate(ts), country, device, event_type)) FROM cube.events
UNION ALL SELECT 'tenant, hour, country, device, event_type', uniqExact(tuple(tenant_id, toStartOfHour(ts), country, device, event_type)) FROM cube.events
UNION ALL SELECT 'tenant, day, path (high cardinality)', uniqExact(tuple(tenant_id, toDate(ts), path)) FROM cube.events
UNION ALL SELECT 'tenant, day, user_id (very high)',     uniqExact(tuple(tenant_id, toDate(ts), user_id)) FROM cube.events
FORMAT PrettyCompactMonoBlock;
