#!/usr/bin/env python3
"""Throughput under concurrency with clickhouse-benchmark. Each run: 20 s, random tenant (skewed like the data) and a 7/30/90-day window."""
import random, subprocess, json, re, sys, datetime
CH = "/workspace/ch-bench/clickhouse"
random.seed(7)
END = datetime.date(2026, 12, 1)

def pick():
    t = int((random.random() ** 3) * 200) + 1
    w = random.choice([7, 30, 90])
    return t, (END - datetime.timedelta(days=w)).isoformat()

def raw(t, s, f="uniq"):
    return (f"SELECT toDate(ts) AS d, count(), sum(bytes), {f}(user_id), quantileTDigest(0.95)(latency_ms) "
            f"FROM cube.events WHERE tenant_id = {t} AND toDate(ts) >= '{s}' GROUP BY d ORDER BY d FORMAT Null")
def raw_comb(t, s):
    return raw(t, s, "uniqCombined(12)")
def roll(t, s):
    return (f"SELECT day, sum(events), sum(bytes), uniqCombinedMerge(12)(users_comb), quantileTDigestMerge(0.95)(latency) "
            f"FROM cube.r_tenant_day WHERE tenant_id = {t} AND day >= '{s}' GROUP BY day ORDER BY day FORMAT Null")
def roll_hllfine(t, s):
    return (f"SELECT day, sum(events), sum(bytes), uniqMerge(users_uniq), quantileTDigestMerge(0.95)(latency) "
            f"FROM cube.r_tenant_day WHERE tenant_id = {t} AND day >= '{s}' GROUP BY day ORDER BY day FORMAT Null")

VARIANTS = {"raw, uniq": raw, "raw, uniqCombined(12)": raw_comb,
            "rollup (tenant, day), uniqMerge": roll_hllfine, "rollup (tenant, day), uniqCombinedMerge(12)": roll}
res = {}
def sh(sql):
    return subprocess.run([CH, "client", "-q", sql], capture_output=True, text=True).stdout.strip()

for name, f in VARIANTS.items():
    qs = [f(*pick()) for _ in range(400)]
    open("/tmp/qs.sql", "w").write("\n".join(qs) + "\n")
    for c in (1, 8, 32):
        tag = f"{name}|c={c}"
        p = subprocess.run([CH, "benchmark", "-c", str(c), "-t", "20", "-d", "0", "--randomize",
                            f"--log_comment={tag}", "--use_query_cache=0", "--optimize_use_projections=0"],
                           stdin=open("/tmp/qs.sql"), capture_output=True, text=True)
        txt = p.stderr + p.stdout
        qps = float(re.search(r"QPS: ([\d.]+)", txt).group(1))
        pct = {k: float(v) * 1000 for k, v in re.findall(r"^(50|95|99)%\s+([\d.]+) sec", txt, re.M)}
        sh("SYSTEM FLUSH LOGS")
        cpu = sh(f"SELECT round(avg(ProfileEvents['UserTimeMicroseconds'] + ProfileEvents['SystemTimeMicroseconds'])/1000, 1), "
                 f"round(avg(read_rows)), count() FROM system.query_log WHERE type='QueryFinish' AND log_comment = '{tag}'").split("\t")
        res[tag] = dict(qps=qps, p50_ms=pct.get("50"), p95_ms=pct.get("95"), p99_ms=pct.get("99"),
                        cpu_ms_per_query=float(cpu[0]), avg_read_rows=int(float(cpu[1])), n=int(cpu[2]))
        print(tag, res[tag], flush=True)
json.dump(res, open("results_concurrency.json", "w"), indent=1)
