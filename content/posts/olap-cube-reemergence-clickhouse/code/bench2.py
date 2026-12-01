#!/usr/bin/env python3
"""Which measure makes the rollup pay off? Same two queries, one aggregate at a time. Writes results_by_measure.json"""
import json, statistics
from bench import run, logstats

def T(tenant_clause, since): return tenant_clause, since

SCOPES = {
  "Q1-shape: tenant 1, 90 days, per day":  ("tenant_id = 1 AND", "2026-09-02", "toDate(ts)", "day"),
  "Q3-shape: all tenants, 365 days, per device": ("", "2025-12-01", "device", "device"),
}
# measure -> list of (variant label, table kind, select-expression)
MEASURES = {
 "count + sum(bytes)": [
   ("raw events",            "raw", "count(), sum(bytes)"),
   ("r_day (Simple agg)",    "r_day", "sum(events), sum(bytes)"),
   ("r_day_counters (SummingMT, counters only)", "r_day_counters", "sum(events), sum(bytes)")],
 "uniq(user_id)": [
   ("raw uniq",              "raw", "uniq(user_id)"),
   ("raw uniqHLL12",         "raw", "uniqHLL12(user_id)"),
   ("r_day uniqMerge",       "r_day", "uniqMerge(users)"),
   ("r_day_hll uniqHLL12Merge", "r_day_hll", "uniqHLL12Merge(users)")],
 "quantileTDigest(0.95)(latency)": [
   ("raw",                   "raw", "quantileTDigest(0.95)(latency_ms)"),
   ("r_day merge",           "r_day", "quantileTDigestMerge(0.95)(latency)")],
}

def sql(kind, expr, clause, since, rawgrp, rollgrp):
    if kind == "raw":
        return (f"SELECT {rawgrp} AS g, {expr} FROM cube.events WHERE {clause} toDate(ts) >= '{since}' "
                f"GROUP BY g ORDER BY g FORMAT Null")
    return (f"SELECT {'day' if rollgrp=='day' else rollgrp} AS g, {expr} FROM cube.{kind} WHERE {clause} day >= '{since}' "
            f"GROUP BY g ORDER BY g FORMAT Null")

out = {}
N = 7
for scope, (clause, since, rawgrp, rollgrp) in SCOPES.items():
    out[scope] = {}
    for measure, variants in MEASURES.items():
        for label, kind, expr in variants:
            q = sql(kind, expr, clause, since, rawgrp, rollgrp)
            st = {"optimize_use_projections": 0, "use_query_cache": 0}
            run(q, st)
            qids = [run(q, st)[2] for _ in range(N)]
            s = logstats(qids)
            out[scope][f"{measure} | {label}"] = s
            print(f"{scope} | {measure} | {label}: {s['server_median_ms']:.0f} ms, rows {s['read_rows']}, {s['read_mb']} MB, mem {s['peak_mem_mb']} MB", flush=True)
json.dump(out, open("results_by_measure.json", "w"), indent=1)
