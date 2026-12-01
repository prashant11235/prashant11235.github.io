from toy import *
S = [
 ("http_requests_total", [("job","api"),("pod","api-0")]),
 ("http_requests_total", [("job","api"),("pod","api-1")]),
 ("http_requests_total", [("job","web"),("pod","web-0")]),
 ("node_cpu_seconds_total", [("cpu","0"),("instance","10.0.1.4")]),
 ("node_cpu_seconds_total", [("cpu","1"),("instance","10.0.1.4")]),
 ("node_memory_bytes", [("instance","10.0.1.4")]),
 ("node_memory_bytes", [("instance","10.0.1.7")]),
 ("queue_depth", [("queue","billing")]),
 ("queue_depth", [("queue","email")]),
 ("go_goroutines", [("job","api"),("pod","api-0")]),
 ("go_goroutines", [("job","web"),("pod","web-0")]),
 ("up", [("job","api"),("instance","10.0.2.9")]),
]
base = {p: "ACTIVE" for p in range(4)}
plus = dict(base); plus[4] = "ACTIVE"
dead = dict(plus); dead[2] = "INACTIVE"
for name, labels in S:
    ls = sorted([("__name__", name)] + labels)
    h = series_hash("acme", ls)
    tk = scale(h)
    a = lookup(build(base), base, tk); b = lookup(build(plus), plus, tk); c = lookup(build(dead), dead, tk)
    lab = ",".join(f'{k}="{v}"' for k, v in ls if k != "__name__")
    print(f'{name}{{{lab}}}\t{h:#010x}\t{tk}\t{a[0]}\t{b[0]}\t{c[0]}')
