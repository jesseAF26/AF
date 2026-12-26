"""Daily update for the BRIXX indexes page (brixx.html).

Carries the four sector indexes (Retail, Residential, Office, Hospitality) and the Composite forward
from the last processed close to the latest close, and applies the monthly reweights and quarterly
reconstitutions on schedule. Same rules as the backtest engine:

* Index value = sum of holdings + static cash (cash earns nothing). Price return.
* Selection on the Wednesday before the third Friday of each month (the trading day on or before it);
  new weights take effect at the third-Friday close. Quarterly (Mar/Jun/Sep/Dec) the members are
  re-chosen: up to 15 eligible REITs by largest enterprise value, minimum EV $1B. Other months the
  current members are reweighted.
* Weight w_i = (MC_i/EV_i)/N, tilted by Adj_i (quarterly change in EV per unit):
  ((Adj_i/N)*W + w_i)/(1 + mean Adj). The rest of the index is static cash.
* EV = market cap (balance-sheet shares x close) + liabilities + minority + redeemable NCI + preferred - cash.
* Composite: the four sectors weighted by summed member EV, reset at each sector rebalance.

Balance-sheet facts, unit counts and the tilt are read from brixx/fundamentals.json, which is refreshed
after each earnings season (see brixx/README.md). Holdings are kept in brixx/state.json as dollar
values and moved with daily price ratios from one Yahoo fetch, so stock splits do not break them.

All or nothing: on a missing price, a failed fetch or an implausible move, nothing is written.
Usage: python brixx/update.py [path/to/brixx.html]
"""
import datetime as dt, json, os, re, sys, time, urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "brixx.html")
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get("BRIXX_STATE", os.path.join(HERE, "state.json"))
FUND = os.environ.get("BRIXX_FUND", os.path.join(HERE, "fundamentals.json"))
ET = ZoneInfo("America/New_York")
UA = "Mozilla/5.0"  # Yahoo answers 429 to fuller browser strings and to library defaults
N_MAX, MIN_EV, MAX_DAILY_MOVE = 15, 1e9, 0.25
SECTORS = ["retail", "residential", "office", "hotel"]
BLOB = re.compile(r"(<script>window\.BXA=)(.*?)(;</script>)", re.S)


def fail(msg):
    print("ERROR:", msg, file=sys.stderr)
    sys.exit(1)


def yahoo(sym, start, tries=4):
    """({date: split-adjusted close}, [(date, split factor)]) from start; drops today's bar until final."""
    p1 = int(dt.datetime.combine(start, dt.time(), dt.timezone.utc).timestamp())
    p2 = int(time.time()) + 86400
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
           f"?period1={p1}&period2={p2}&interval=1d&includePrePost=false&events=split")
    err = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            r = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
            off = r["meta"].get("gmtoffset", -18000)
            day = lambda t: dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date().isoformat()
            out = {day(t): c for t, c in zip(r.get("timestamp") or [], r["indicators"]["quote"][0].get("close") or []) if c is not None}
            now = dt.datetime.now(ET)
            if now.time() < dt.time(16, 20):
                out.pop(now.date().isoformat(), None)  # session not closed yet
            splits = [(day(s["date"]), s["numerator"] / s["denominator"]) for s in (r.get("events") or {}).get("splits", {}).values()]
            return out, splits
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(3 * (k + 1) ** 2)
    raise RuntimeError(f"{sym}: {err}")


def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mo = (h + l - 7 * m + 114) // 31
    return dt.date(y, mo, (h + l - 7 * m + 114) % 31 + 1)


def closed(d):
    """NYSE holidays that can fall between the 13th and 21st (the only ones that can hit a schedule day)."""
    j = dt.date(d.year, 6, 19)
    jo = j - dt.timedelta(1) if j.weekday() == 5 else j + dt.timedelta(1) if j.weekday() == 6 else j
    return d.weekday() >= 5 or d == easter(d.year) - dt.timedelta(2) or (d.year >= 2022 and d == jo)


def onbefore(d):
    while closed(d):
        d -= dt.timedelta(1)
    return d


def schedule(year, month):
    d = dt.date(year, month, 15)
    f = d + dt.timedelta((4 - d.weekday()) % 7)  # third Friday
    return onbefore(f - dt.timedelta(2)).isoformat(), onbefore(f).isoformat(), month in (3, 6, 9, 12)


def latest(rows, d, n=1):
    r = sorted([b for b in rows if b[1] <= d], key=lambda b: b[0])
    return r[-n:]


def main():
    html = open(PAGE, encoding="utf-8").read()
    m = BLOB.search(html)
    if not m:
        fail("BXA blob not found in page")
    page = {x["k"]: x for x in json.loads(m.group(2))}
    st = json.load(open(STATE))
    fund = json.load(open(FUND))["sectors"]
    asof = st["asof"]
    for k in SECTORS + ["composite"]:
        if page[k]["levels"][-1][0] != asof:
            fail(f"{k}: page ends {page[k]['levels'][-1][0]}, state is {asof}")

    start = dt.date.fromisoformat(asof) - dt.timedelta(days=45)
    tickers = sorted({t for k in SECTORS for t in fund[k]["tickers"]} | {t for k in SECTORS for t in st["sectors"][k]["v"]})
    cal_px, _ = yahoo("SPG", start)
    px, spl, bad = {}, {}, []
    for t in tickers:
        try:
            px[t], spl[t] = yahoo(t, start)
        except Exception as e:  # noqa: BLE001
            if t in {x for k in SECTORS for x in st["sectors"][k]["v"]}:
                bad.append(str(e))
        time.sleep(0.3)
    if bad:
        fail("price fetch failed for a current member: " + "; ".join(bad))
    days = sorted(d for d in cal_px if d > asof)
    if not days:
        print("No new closes since", asof)
        return

    def p(t, d):
        s = px.get(t) or {}
        ks = [x for x in s if x <= d]
        return s[max(ks)] if ks else None

    def raw(t, d):
        f = 1.0
        for sd, r in spl.get(t, []):
            if sd > d:
                f *= r
        return p(t, d) * f

    def ev(k, t, d):
        b = latest(fund[k]["tickers"][t]["bs"], d)
        if not b or p(t, d) is None:
            return None, None
        mc = b[0][2] * raw(t, d)
        return mc, mc + b[0][3]

    def weights(k, members, d):
        N = len(members)
        w, adj, evs = {}, {}, {}
        for t in members:
            mc, e = ev(k, t, d)
            w[t] = (mc / e) / N
            evs[t] = e
            a = [x for x in fund[k]["tickers"][t]["adj"] if x[0] <= d]
            adj[t] = (a[-1][1] if a else None) or 0.0
        W, avg = sum(w.values()), sum(adj.values()) / N
        return {t: ((adj[t] / N) * W + w[t]) / (1 + avg) for t in members}, sum(evs.values())

    def eligible(k, d):
        out = []
        for t, r in fund[k]["tickers"].items():
            if d not in (px.get(t) or {}) or (r.get("elig_from") and d < r["elig_from"]):
                continue
            mc, e = ev(k, t, d)
            if e and e >= MIN_EV:
                out.append((e, t))
        return [t for e, t in sorted(out, reverse=True)][:N_MAX]

    prev = asof
    for d in days:
        sel, eff, recon = schedule(int(d[:4]), int(d[5:7]))
        lv = {}
        Lprev = {k: st['sectors'][k]['level'] for k in SECTORS}
        for k in SECTORS:
            s = st["sectors"][k]
            for t in list(s["v"]):
                a, b = p(t, prev), p(t, d)
                if b is None or a is None:
                    fail(f"{k} {t}: no price for {d}")
                s["v"][t] *= b / a
            L = sum(s["v"].values()) + s["cash"]
            if abs(L / s["level"] - 1) > MAX_DAILY_MOVE:
                fail(f"{k}: move {L / s['level'] - 1:+.1%} on {d}")
            s["level"] = lv[k] = L
            if d == sel:
                members = eligible(k, d) if recon else [t for t in s["v"] if d in (px.get(t) or {}) and latest(fund[k]["tickers"].get(t, {"bs": []})["bs"], d)]
                w, evsum = weights(k, members, d)
                s["pending"] = dict(sel=d, eff=eff, w=w, ev=evsum, psel={t: p(t, d) for t in members}, kind="recon" if recon else "reweight")
                print(f"{d} {k}: {s['pending']['kind']} selected, {len(members)} members, effective {eff}")
        c = st["composite"]
        for k in SECTORS:
            c["c"][k] *= lv[k] / Lprev[k]
        # apply rebalances at the effective close
        pend = {k: st["sectors"][k].get("pending") for k in SECTORS}
        for k in SECTORS:
            s, pe = st["sectors"][k], pend[k]
            if pe and d == pe["eff"]:
                L = s["level"]
                rel = {t: pe["w"][t] * p(t, d) / pe["psel"][t] for t in pe["w"]}
                cf = 1 - sum(pe["w"].values())
                V = sum(rel.values()) + cf
                s["v"] = {t: L * r / V for t, r in rel.items()}
                s["cash"] = L * cf / V
                s.pop("pending")
                print(f"{d} {k}: {pe['kind']} applied")
        C = sum(c["c"].values())
        if all(pend[k] and d == pend[k]["eff"] for k in SECTORS):
            tot = sum(pend[k]["ev"] for k in SECTORS)
            c["c"] = {k: C * pend[k]["ev"] / tot for k in SECTORS}
            c["weights"] = {k: pend[k]["ev"] / tot for k in SECTORS}
            print(f"{d} composite: reweighted", {k: round(v, 4) for k, v in c["weights"].items()})
        c["level"] = C
        for k in SECTORS:
            page[k]["levels"].append([d, round(lv[k], 2), None])
        page["composite"]["levels"].append([d, round(C, 2), None])
        prev = d
    st["asof"] = prev
    blob = json.dumps(list(page.values()), separators=(",", ":"))
    open(PAGE, "w", encoding="utf-8").write(html[:m.start(2)] + blob + html[m.end(2):])
    json.dump(st, open(STATE, "w"), indent=1)
    print("Updated to", prev, {k: round(v["level"], 2) for k, v in st["sectors"].items()}, "composite", round(st["composite"]["level"], 2))


if __name__ == "__main__":
    main()
