#!/usr/bin/env python3
"""Repeat-heavy users: tenant 1, per-day distinct users, raw vs (tenant, day) rollup. Writes results_repeat.json"""
import json
from bench import run, logstats
Q = {
 "raw uniq, 90 days per day":      "SELECT toDate(ts) g, uniq(user_id) FROM cube.events_rep WHERE tenant_id = 1 AND toDate(ts) >= '2026-09-02' GROUP BY g ORDER BY g FORMAT Null",
 "rollup uniqMerge, 90 days per day": "SELECT day g, uniqMerge(users_uniq) FROM cube.r_rep_tenant_day WHERE tenant_id = 1 AND day >= '2026-09-02' GROUP BY g ORDER BY g FORMAT Null",
 "raw uniq, 365 days one number":  "SELECT uniq(user_id) FROM cube.events_rep WHERE tenant_id = 1 FORMAT Null",
 "rollup uniqMerge, 365 days one number": "SELECT uniqMerge(users_uniq) FROM cube.r_rep_tenant_day WHERE tenant_id = 1 FORMAT Null",
 "raw uniq, all tenants 365 days, per month": "SELECT toStartOfMonth(ts) g, uniq(user_id) FROM cube.events_rep GROUP BY g ORDER BY g FORMAT Null",
 "rollup uniqMerge, all tenants 365 days, per month": "SELECT toStartOfMonth(day) g, uniqMerge(users_uniq) FROM cube.r_rep_tenant_day GROUP BY g ORDER BY g FORMAT Null",
 "rollup uniqCombinedMerge(12), all tenants, per month": "SELECT toStartOfMonth(day) g, uniqCombinedMerge(12)(users_comb) FROM cube.r_rep_tenant_day GROUP BY g ORDER BY g FORMAT Null",
}
out = {}
st = {"optimize_use_projections": 0, "use_query_cache": 0}
for k, q in Q.items():
    run(q, st); s = logstats([run(q, st)[2] for _ in range(7)]); out[k] = s
    print(f"{k}: {s['server_median_ms']:.0f} ms rows {s['read_rows']} {s['read_mb']} MB mem {s['peak_mem_mb']} MB", flush=True)
json.dump(out, open("results_repeat.json", "w"), indent=1)
