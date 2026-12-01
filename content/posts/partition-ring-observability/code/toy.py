"""Toy ring used in the worked example. Token space is shrunk from 2^32 to 0..99.
Series hash follows mimirpb.ShardByAllLabels: HashAdd32 (multiply, then xor) over
tenant, then each label name and value."""
import bisect

P = 16777619
def add(h, s):
    for b in s.encode():
        h = (h * P) & 0xFFFFFFFF
        h ^= b
    return h

def series_hash(tenant, labels):
    h = 2166136261
    h = add(h, tenant)
    for k, v in labels:
        h = add(h, k); h = add(h, v)
    return h

def scale(h): return h * 100 // 2**32

TOKENS = {  # illustrative tokens, 3 per partition (the real ring uses 512)
    0: [10, 45, 80],
    1: [22, 58, 91],
    2: [5, 37, 66],
    3: [30, 72, 96],
    4: [15, 50, 85],
}

def build(states):
    pts = sorted((t, p) for p, st in states.items() for t in TOKENS[p])
    return pts

def lookup(pts, states, tok):
    toks = [t for t, _ in pts]
    i = bisect.bisect_right(toks, tok) % len(pts)
    for c in range(len(pts)):
        t, p = pts[(i + c) % len(pts)]
        if states[p] == "ACTIVE":
            return p, t
    raise RuntimeError

if __name__ == "__main__":
    series = [f'pod="api-{i}"' for i in range(8)]
    base = {p: "ACTIVE" for p in range(4)}
    plus = dict(base); plus[4] = "ACTIVE"
    dead = dict(plus); dead[2] = "INACTIVE"
    print("series | hash | token | before(4) | +P4 | +P4,P2 inactive")
    for i in range(8):
        h = series_hash("acme", [("__name__", "http_requests_total"), ("pod", f"api-{i}")])
        tk = scale(h)
        a = lookup(build(base), base, tk)
        b = lookup(build(plus), plus, tk)
        c = lookup(build(dead), dead, tk)
        print(f"api-{i}", hex(h), tk, a, b, c)
    # ownership of 0..99 space
    for name, st in [("base", base), ("plus", plus), ("dead", dead)]:
        pts = build(st)
        own = {p: 0 for p in st}
        for tk in range(100):
            own[lookup(pts, st, tk)[0]] += 1
        print(name, own)
