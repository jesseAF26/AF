"""Daily update for the Metro Indexes page (metro.html).

Reads the data inlined in metro.html (window.MI_DATA), fetches daily closes from Yahoo Finance for
each index's current constituents and for SPY/RSP, recomputes every index level since its last
rebalance, and writes the new data back into metro.html. Nothing else in the page is touched.

Method (same as the backtest): equal weight at the quarter-end rebalance close, fixed shares in
between, price return. Level on day d = L_reb / N * sum_i(p_i(d) / p_i(reb)). Using price ratios
from one fetch keeps the result correct across stock splits.

Quarterly reselection: a file metro-indexes/rebalances/<YYYY-MM-DD>.json lists the new constituents
for each metro. Once that date has closed, the script switches to the new list at that close,
retroactively if the file arrives late.

All or nothing: if any price is missing or a daily move looks implausible, nothing is written and
the script exits with an error, so the page keeps the previous day's numbers.

Usage: python metro-indexes/update.py [path/to/metro.html]
"""
import datetime as dt, glob, json, os, re, sys, time, urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "metro.html")
REBAL_DIR = os.environ.get("MI_REBAL_DIR", os.path.join(ROOT, "metro-indexes", "rebalances"))
ET = ZoneInfo("America/New_York")
UA = "Mozilla/5.0"  # Yahoo answers 429 to fuller browser strings and to library defaults
MAX_DAILY_MOVE = 0.25  # an index moving more than 25% in a day is treated as a data error

BLOB = re.compile(r"(<script>window\.MI_DATA=)(.*?)(;</script>)", re.S)


def fail(msg):
    print("ERROR:", msg, file=sys.stderr)
    sys.exit(1)


def yahoo(sym, start, tries=4):
    """Daily closes {date: close} from start to now; drops today's bar until the close is final."""
    p1 = int(dt.datetime.combine(start, dt.time(), dt.timezone.utc).timestamp())
    p2 = int(time.time()) + 86400
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
           f"?period1={p1}&period2={p2}&interval=1d&includePrePost=false")
    err = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            j = json.load(urllib.request.urlopen(req, timeout=30))
            r = j["chart"]["result"][0]
            off = r["meta"].get("gmtoffset", -18000)
            out = {}
            for t, c in zip(r.get("timestamp") or [], r["indicators"]["quote"][0].get("close") or []):
                if c is not None:
                    out[dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date()] = c
            now = dt.datetime.now(ET)
            if now.time() < dt.time(16, 20):
                out.pop(now.date(), None)  # session not closed yet
            if not out:
                raise ValueError("no closes")
            return out
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(3 * (k + 1) ** 2)
    raise RuntimeError(f"{sym}: {err}")


def px_on(series, day):
    """Last close on or before day (constituent halted or delisted: hold last price)."""
    ks = [d for d in series if d <= day]
    return series[max(ks)] if ks else None


def main():
    html = open(PAGE, encoding="utf-8").read()
    m = BLOB.search(html)
    if not m:
        fail("MI_DATA blob not found in page")
    data = json.loads(m.group(2))
    bench = data["data/bench.json"]
    metros = {k[5:-5]: v for k, v in data.items() if k != "data/bench.json"}
    for k, v in metros.items():
        if [r[0] for r in v["levels"]] != [r[0] for r in bench]:
            fail(f"{k}: levels not aligned with benchmark dates")

    rebal_files = []
    for f in sorted(glob.glob(os.path.join(REBAL_DIR, "*.json"))):
        rb = json.load(open(f))
        rebal_files.append(rb)

    start = min(dt.date.fromisoformat(v["rebalance"]) for v in metros.values()) - dt.timedelta(days=10)
    spy, rsp = yahoo("SPY", start), yahoo("RSP", start)
    cal = sorted(d for d in spy if d >= start)
    last = cal[-1]
    if last.isoformat() < bench[-1][0]:
        fail(f"Yahoo calendar ends {last}, before page data {bench[-1][0]}")

    tickers = {r["t"] for v in metros.values() for r in v["rows"]}
    for rb in rebal_files:
        if dt.date.fromisoformat(rb["date"]) <= last:
            tickers |= {c["t"] for cs in rb["metros"].values() for c in cs}
    px, bad = {}, []
    for t in sorted(tickers):
        try:
            px[t] = yahoo(t, start)
        except Exception as e:  # noqa: BLE001
            bad.append(str(e))
        time.sleep(0.3)
    if bad:
        fail("price fetch failed: " + "; ".join(bad))

    new = {}
    for name, D in metros.items():
        lv = dict((d, v) for d, v in D["levels"])
        # segments: (start_day, constituents rows) for the current set and any due reselections
        reb = dt.date.fromisoformat(D["rebalance"])
        segs = [(reb, D["rows"])]
        changes, names = list(D["changes"]), dict(D["names"])
        for rb in rebal_files:
            rd = dt.date.fromisoformat(rb["date"])
            if rd <= segs[-1][0] or rd > last or name not in rb["metros"]:
                continue
            rd = max(d for d in cal if d <= rd)  # last trading day on or before the stated date
            rows = [{"t": c["t"], "name": c["name"], "hq": c.get("hq", ""), "cap": c.get("cap", 0)} for c in rb["metros"][name]]
            old, nw = {r["t"] for r in segs[-1][1]}, {r["t"] for r in rows}
            if old != nw:
                changes.insert(0, [rd.isoformat(), sorted(nw - old), sorted(old - nw)])
            for r in rows:
                names[r["t"]] = r["name"]
            segs.append((rd, rows))
        # recompute levels from the first segment start onward
        L = lv[segs[0][0].isoformat()] if segs[0][0].isoformat() in lv else fail(f"{name}: no level on rebalance day {segs[0][0]}")
        days = [d for d in cal if d > segs[0][0]]
        for i, (sd, rows) in enumerate(segs):
            ed = segs[i + 1][0] if i + 1 < len(segs) else last
            base = {r["t"]: px_on(px[r["t"]], sd) for r in rows}
            if any(v is None for v in base.values()):
                fail(f"{name}: missing price on rebalance day {sd}")
            n = len(rows)
            for d in [x for x in days if sd < x <= ed]:
                lv[d.isoformat()] = L / n * sum(px_on(px[t], d) / base[t] for t in base)
            L = lv[ed.isoformat()] if ed > sd else L
        reb_day, rows = segs[-1]
        L_reb = lv[reb_day.isoformat()]
        new[name] = (lv, rows, reb_day, L_reb, changes, names)

    # assemble on the benchmark calendar: stored history up to the earliest recompute, Yahoo after
    keep = [r for r in bench if dt.date.fromisoformat(r[0]) <= start]
    tail = [d for d in cal if d > dt.date.fromisoformat(keep[-1][0])]
    bench2 = keep + [[d.isoformat(), round(px_on(spy, d), 3), round(px_on(rsp, d), 3)] for d in tail]
    dates = [r[0] for r in bench2]
    prev = dt.date.fromisoformat(dates[-2])
    for name, (lv, rows, reb_day, L_reb, changes, names) in new.items():
        D = metros[name]
        levels = [[d, round(lv[d], 2)] for d in dates]
        for a, b in zip(levels[-30:], levels[-29:]):
            if abs(b[1] / a[1] - 1) > MAX_DAILY_MOVE:
                fail(f"{name}: implausible move {a} -> {b}")
        Ll = levels[-1][1]
        out_rows = []
        for r in rows:
            s = px[r["t"]]
            p0, p, pp = px_on(s, reb_day), px_on(s, last), px_on(s, prev)
            units = L_reb / len(rows) / p0
            out_rows.append({"t": r["t"], "name": r["name"], "hq": r["hq"], "px": round(p, 2),
                             "chg": round((p / pp - 1) * 100, 2), "since": round((p / p0 - 1) * 100, 2),
                             "w": round(units * p / Ll * 100, 2), "pts": round(units * (p - pp), 2), "cap": r["cap"]})
        out_rows.sort(key=lambda r: -r["w"])
        D.update(levels=levels, rows=out_rows, rebalance=reb_day.isoformat(), changes=changes, names=names)
        print(f"{name:14s} {Ll:10.2f}  {(Ll / levels[-2][1] - 1) * 100:+.2f}%  rebalance {reb_day}")
    data["data/bench.json"] = bench2

    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html2 = html[:m.start(2)] + blob + html[m.end(2):]
    if html2 != html:
        open(PAGE, "w", encoding="utf-8").write(html2)
    print("as of", last, "changed" if html2 != html else "unchanged")


if __name__ == "__main__":
    main()
