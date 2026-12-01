"""The dashboard queries, written three ways: raw scan, incremental MV rollup, aggregate projection."""

def raw(tenant, since, extra="", group="toDate(ts)", select_group="toDate(ts) AS g", until=None):
    return f"""SELECT {select_group}, count() AS events, sum(bytes) AS bytes, uniq(user_id) AS users,
       quantileTDigest(0.95)(latency_ms) AS p95
FROM cube.events
WHERE {('tenant_id = %d AND ' % tenant) if tenant else ''}toDate(ts) >= '{since}' {extra}
GROUP BY g ORDER BY {'events DESC LIMIT 10' if group!='toDate(ts)' else 'g'} FORMAT TSV"""

def mv(tenant, since, extra="", group="day", select_group="day AS g"):
    return f"""SELECT {select_group}, sum(events) AS events, sum(bytes) AS bytes, uniqMerge(users) AS users,
       quantileTDigestMerge(0.95)(latency) AS p95
FROM cube.r_day
WHERE {('tenant_id = %d AND ' % tenant) if tenant else ''}day >= '{since}' {extra}
GROUP BY g ORDER BY {'events DESC LIMIT 10' if group!='day' else 'g'} FORMAT TSV"""

# name -> (description, kwargs)
CASES = {
 "Q1 big tenant, 90 days, daily series":      dict(tenant=1,   since="2026-09-02"),
 "Q2 big tenant, 365 days, top countries":    dict(tenant=1,   since="2025-12-01", group="country", select_group="country AS g"),
 "Q3 all tenants, 365 days, by device":       dict(tenant=None, since="2025-12-01", group="device", select_group="device AS g"),
 "Q4 small tenant, 30 days, daily series":    dict(tenant=150, since="2026-11-01"),
 "Q5 big tenant, 30 days, iOS only, daily":   dict(tenant=1,   since="2026-11-01", extra="AND device = 'ios'"),
}

def triple(c):
    kw = dict(CASES[c])
    r = raw(**kw)
    m = mv(**{k: v for k, v in kw.items()})
    # projection variant: same SQL as raw; the optimiser rewrites it. Needs 'country'/'device' as plain columns.
    return r, m
