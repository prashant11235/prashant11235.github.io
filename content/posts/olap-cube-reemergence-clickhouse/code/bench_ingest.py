#!/usr/bin/env python3
"""Insert cost: 10M rows (a time-ordered 1/8 sample of cube.events) into a table with no rollup, with an MV, and with a projection."""
import subprocess, time, json, statistics
CH = "/workspace/ch-bench/clickhouse"
def sh(sql):
    p = subprocess.run([CH, "client", "--multiquery", "-q", sql], capture_output=True, text=True)
    if p.returncode: raise SystemExit(p.stderr)
    return p.stdout.strip()

BASE = """CREATE TABLE cube.ing_{n} (ts DateTime, tenant_id UInt16, country LowCardinality(String), device LowCardinality(String),
 event_type LowCardinality(String), user_id UInt64, status UInt16, bytes UInt32, latency_ms Float32, path String)
 ENGINE = MergeTree PARTITION BY toYYYYMM(ts) ORDER BY (tenant_id, ts);"""   # explicit DDL: CREATE ... AS would copy the projection
MV_TARGET = """CREATE TABLE cube.ing_{n}_t (tenant_id UInt16, day Date, country LowCardinality(String), device LowCardinality(String),
 events SimpleAggregateFunction(sum, UInt64), bytes SimpleAggregateFunction(sum, UInt64),
 users AggregateFunction({u}, UInt64), latency AggregateFunction(quantileTDigest(0.95), Float32))
 ENGINE = AggregatingMergeTree PARTITION BY toYYYYMM(day) ORDER BY (tenant_id, day, country, device);
CREATE MATERIALIZED VIEW cube.ing_{n}_mv TO cube.ing_{n}_t AS
 SELECT tenant_id, toDate(ts) AS day, country, device, count() AS events, sum(bytes) AS bytes,
        {u}State(user_id) AS users, quantileTDigestState(0.95)(latency_ms) AS latency
 FROM cube.ing_{n} GROUP BY tenant_id, day, country, device;"""
MV_COARSE = """CREATE TABLE cube.ing_{n}_t (tenant_id UInt16, day Date,
 events SimpleAggregateFunction(sum, UInt64), bytes SimpleAggregateFunction(sum, UInt64),
 users AggregateFunction(uniqCombined(12), UInt64), latency AggregateFunction(quantileTDigest(0.95), Float32))
 ENGINE = AggregatingMergeTree PARTITION BY toYYYYMM(day) ORDER BY (tenant_id, day);
CREATE MATERIALIZED VIEW cube.ing_{n}_mv TO cube.ing_{n}_t AS
 SELECT tenant_id, toDate(ts) AS day, count() AS events, sum(bytes) AS bytes,
        uniqCombinedState(12)(user_id) AS users, quantileTDigestState(0.95)(latency_ms) AS latency
 FROM cube.ing_{n} GROUP BY tenant_id, day;"""
PROJ = """ALTER TABLE cube.ing_{n} ADD PROJECTION p_day (SELECT tenant_id, toDate(ts) AS day, country, device,
 count(), sum(bytes), uniq(user_id), quantileTDigest(0.95)(latency_ms) GROUP BY tenant_id, day, country, device);"""

SETUPS = {
 "no rollup":                         lambda n: BASE.format(n=n),
 "MV, grain (tenant,day,country,device), uniq":        lambda n: BASE.format(n=n) + MV_TARGET.format(n=n, u="uniq"),
 "MV, grain (tenant,day), uniqCombined(12)":           lambda n: BASE.format(n=n) + MV_COARSE.format(n=n),
 "projection, grain (tenant,day,country,device)":      lambda n: BASE.format(n=n) + PROJ.format(n=n),
}
SRC = "SELECT * FROM cube.events WHERE cityHash64(user_id, ts) % 8 = 0 ORDER BY ts"
res = {}
for label, mk in SETUPS.items():
    times = []
    for rep in range(3):
        n = "x"
        sh("DROP TABLE IF EXISTS cube.ing_x_mv; DROP TABLE IF EXISTS cube.ing_x_t; DROP TABLE IF EXISTS cube.ing_x SYNC")
        sh(mk(n))
        t = time.perf_counter()
        sh(f"INSERT INTO cube.ing_{n} {SRC}")
        times.append(time.perf_counter() - t)
    rows = sh("SELECT count() FROM cube.ing_x")
    res[label] = dict(rows=int(rows), seconds=[round(x, 1) for x in times], median_s=round(statistics.median(times), 1))
    print(label, res[label], flush=True)
sh("DROP TABLE IF EXISTS cube.ing_x_mv; DROP TABLE IF EXISTS cube.ing_x_t; DROP TABLE IF EXISTS cube.ing_x SYNC")
json.dump(res, open("results_ingest.json", "w"), indent=1)
