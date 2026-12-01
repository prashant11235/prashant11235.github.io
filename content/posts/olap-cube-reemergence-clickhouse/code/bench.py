#!/usr/bin/env python3
"""Single-query latency: raw scan vs MV rollup vs aggregate projection.
Server-side numbers come from system.query_log (query_duration_ms, read_rows, read_bytes); data is warm in the OS page cache.
Usage: bench.py  -> writes results_latency.json
"""
import urllib.request, urllib.parse, time, statistics, json, uuid
from queries import CASES, triple

URL = "http://127.0.0.1:8123/"

def run(sql, settings=None):
    qid = str(uuid.uuid4())
    qs = {"query_id": qid}
    qs.update(settings or {})
    req = urllib.request.Request(URL + "?" + urllib.parse.urlencode(qs), data=sql.encode())
    t = time.perf_counter()
    with urllib.request.urlopen(req) as r:
        body = r.read().decode()
    return (time.perf_counter() - t) * 1000, body, qid

def ch(sql):
    req = urllib.request.Request(URL, data=sql.encode())
    return urllib.request.urlopen(req).read().decode()

def logstats(qids):
    ch("SYSTEM FLUSH LOGS")
    ids = ",".join("'%s'" % q for q in qids)
    rows = ch(f"SELECT query_duration_ms, read_rows, read_bytes, memory_usage, length(projections) FROM system.query_log "
              f"WHERE type='QueryFinish' AND query_id IN ({ids}) FORMAT TSV").strip().split("\n")
    d = [list(map(float, r.split("\t"))) for r in rows]
    return dict(server_median_ms=statistics.median(x[0] for x in d), read_rows=int(d[0][1]),
                read_mb=round(d[0][2] / 1e6, 1), peak_mem_mb=round(max(x[3] for x in d) / 1e6, 1), used_projection=bool(d[0][4]))

def main():
  N = 9
  out = {}
  for name in CASES:
      r_sql, m_sql = triple(name)
      variants = {
          "raw scan":   (r_sql, {"optimize_use_projections": 0, "use_query_cache": 0}),
          "MV rollup":  (m_sql, {"optimize_use_projections": 0, "use_query_cache": 0}),
          "projection": (r_sql, {"optimize_use_projections": 1, "use_query_cache": 0}),
      }
      out[name] = {}
      bodies = {}
      for v, (sql, st) in variants.items():
          run(sql, st)  # warm-up
          walls, qids = [], []
          for _ in range(N):
              w, body, qid = run(sql, st)
              walls.append(w); qids.append(qid)
          bodies[v] = body
          s = logstats(qids)
          s["wall_median_ms"] = round(statistics.median(walls), 1)
          out[name][v] = s
      rows = lambda b: [l.split("\t") for l in b.strip().split("\n")]
      base = rows(bodies["raw scan"])
      for v in ("MV rollup", "projection"):
          other, worst = rows(bodies[v]), 0.0
          for a, b in zip(base, other):
              for i in range(1, len(a)):
                  x, y = float(a[i]), float(b[i])
                  if x: worst = max(worst, abs(x - y) / abs(x))
          out[name][v]["max_rel_diff_vs_raw"] = round(worst, 5)
      print(name); [print("  ", k, v) for k, v in out[name].items()]
  json.dump(out, open("results_latency.json", "w"), indent=1)


if __name__ == '__main__':
    main()
