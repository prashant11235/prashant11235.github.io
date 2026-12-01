#!/usr/bin/env python3
"""Coarse rollup (tenant, day): where does the cube pay off? Writes results_coarse.json"""
import json
from bench import run, logstats, ch

SCOPES = {
 "S1 tenant 1, 90 days, per day":     ("tenant_id = 1 AND", "2026-09-02", "toDate(ts)", "day"),
 "S2 tenant 1, 365 days, one number": ("tenant_id = 1 AND", "2025-12-01", "1", "1"),
 "S3 all tenants, 365 days, per month": ("", "2025-12-01", "toStartOfMonth(ts)", "toStartOfMonth(day)"),
}
M = [  # label, kind, expr
 ("count+sum",               "raw", "count(), sum(bytes)"),
 ("count+sum",               "r_tenant_day", "sum(events), sum(bytes)"),
 ("uniq",                    "raw", "uniq(user_id)"),
 ("uniq",                    "r_tenant_day", "uniqMerge(users_uniq)"),
 ("uniqCombined(12)",        "raw", "uniqCombined(12)(user_id)"),
 ("uniqCombined(12)",        "r_tenant_day", "uniqCombinedMerge(12)(users_comb)"),
 ("uniqHLL12",               "raw", "uniqHLL12(user_id)"),
 ("uniqHLL12",               "r_tenant_day", "uniqHLL12Merge(users_hll)"),
 ("p95 tdigest",             "raw", "quantileTDigest(0.95)(latency_ms)"),
 ("p95 tdigest",             "r_tenant_day", "quantileTDigestMerge(0.95)(latency)"),
]
out = {}
for scope, (clause, since, rg, cg) in SCOPES.items():
    for label, kind, expr in M:
        if kind == "raw":
            q = f"SELECT {rg} AS g, {expr} FROM cube.events WHERE {clause} toDate(ts) >= '{since}' GROUP BY g ORDER BY g FORMAT Null"
        else:
            q = f"SELECT {cg} AS g, {expr} FROM cube.{kind} WHERE {clause} day >= '{since}' GROUP BY g ORDER BY g FORMAT Null"
        st = {"optimize_use_projections": 0, "use_query_cache": 0}
        run(q, st)
        s = logstats([run(q, st)[2] for _ in range(7)])
        out[f"{scope} | {label} | {kind}"] = s
        print(f"{scope} | {label:18s} | {kind:13s}: {s['server_median_ms']:7.0f} ms  rows {s['read_rows']:>9}  {s['read_mb']:>8} MB  mem {s['peak_mem_mb']} MB", flush=True)
# accuracy on the yearly number for tenant 1 and the whole population
acc = {}
for scope, tcl in (("tenant 1, 365 days", "tenant_id = 1"), ("all tenants, 365 days", "1")):
    r = ch(f"""SELECT uniqExact(user_id), uniq(user_id), uniqCombined(12)(user_id), uniqHLL12(user_id) FROM cube.events WHERE {tcl} FORMAT TSV""").split()
    t = "tenant_id = 1 AND" if tcl != "1" else ""
    m = ch(f"SELECT uniqMerge(users_uniq), uniqCombinedMerge(12)(users_comb), uniqHLL12Merge(users_hll) FROM cube.r_tenant_day WHERE {t} 1 FORMAT TSV").split()
    acc[scope] = dict(exact=int(r[0]), uniq_raw=int(r[1]), comb_raw=int(r[2]), hll_raw=int(r[3]),
                      uniq_merged=int(m[0]), comb_merged=int(m[1]), hll_merged=int(m[2]))
print(json.dumps(acc, indent=1))
json.dump({"timings": out, "accuracy": acc}, open("results_coarse.json", "w"), indent=1)
