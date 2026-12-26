# BRIXX daily update

`brixx.html` is the public page for the five BRIXX indexes (Retail, Residential, Office, Hospitality,
Composite). Its data sits inline in the page (`window.BXA`). After each US market close the workflow
`.github/workflows/brixx-daily.yml` runs `brixx/update.py`, which:

1. fetches closes from Yahoo Finance for every member and candidate,
2. carries each index forward from `brixx/state.json` (holdings in dollars plus static cash),
3. on the Wednesday before the third Friday, selects new weights (members re-chosen in Mar/Jun/Sep/Dec,
   reweighted in other months) and applies them at the third-Friday close; the Composite is
   re-weighted by each sector's summed enterprise value at the same close,
4. appends the new closes to the page and saves the state, then commits both to `main`.

If any price is missing or any index moves more than 25% in a day, nothing is written and the run fails,
so the page keeps the previous day's numbers. The run can be started by hand from the Actions tab.

## What needs a person (via pull request)

- **`brixx/fundamentals.json` after each earnings season** (mid-Feb, mid-May, mid-Aug, mid-Nov):
  latest balance sheets (shares, liabilities, minority, redeemable NCI, preferred, cash), unit counts
  (sq ft, apartment units / sites, hotel keys) and the resulting tilt. These come from SEC filings and are
  built offline with the backtest code. Until refreshed, the updater uses the most recent quarter it has.
- **New candidates** (IPOs, renamed tickers) and removals for deals: edit the ticker lists in the same file.
- **NCREIF comparison series**: the quarterly NCREIF points in the page are added by hand when NCREIF publishes.
- **The property-value figures** in the page text are as of the latest reconstitution and are refreshed with
  the fundamentals.

Verified: replaying 30 Sep - 24 Dec 2026 (two monthly reweights and the December reconstitution) reproduces
the backtest engine's levels for all five indexes to the cent.
