# Metro Indexes daily update

`metro.html` carries all index data inline (`window.MI_DATA`). The GitHub Actions workflow
`.github/workflows/metro-daily.yml` runs `update.py` after each US market close (5:30 pm New York
time in winter, 6:30 pm in summer, with a retry three hours later). It fetches closes from Yahoo
Finance, recomputes every index since its last rebalance, rewrites only the data inside
`metro.html`, and commits to `main`. Vercel republishes the site on that commit.

If a price is missing or a move looks implausible, the run fails, nothing is committed and the page
keeps the previous close. GitHub emails a failure notice.

## Quarterly reselection

Rebalances happen at the close of the last trading day of each quarter. The new constituents are
not computed by the workflow. Add `rebalances/<YYYY-MM-DD>.json`:

```json
{"date": "2026-12-31",
 "metros": {"chicago": [{"t": "ABBV", "name": "AbbVie", "hq": "North Chicago IL", "cap": 516.8}, ...20 rows],
            "...": []}}
```

`t` is the Yahoo ticker, `cap` the market cap at selection in $bn. The next run switches each listed
metro to its new list at that close, retroactively if the file is added after the date. Metros not
listed keep their constituents.

Run by hand: `python metro-indexes/update.py metro.html`
