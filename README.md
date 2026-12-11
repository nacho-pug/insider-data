# Insider buying data (SEC Form 4) for QuantConnect

Builds a dated record of every open-market insider purchase since 2006 from the SEC's free
data, and a daily "cluster" signal (2+ different insiders buying the same stock within 30 days).
Runs free on GitHub; QuantConnect reads the result straight from GitHub.

## Status

Set up Dec 9, 2026: secret `SEC_USER_AGENT` saved, Claude maintains the code. The workflow runs
every Monday, when started by hand (Actions tab > Insider buying data > Run workflow), and by
itself whenever `form4_pipeline.py` or the workflow file changes. Each run also writes
`data/last_run.txt`, which keeps GitHub from switching the schedule off (it does that to public
repositories after 60 days without activity).

First run (Dec 9, 2026): all 81 quarters from 2006Q1 to 2026Q1 read correctly (1,187,379
purchases, 136,310 cluster rows, 64,486 large single-insider buys), but GitHub refused the save
because the plain purchases file was 133 MB (limit 100 MB), and 2026Q2 and 2026Q3 were not found
because the SEC had moved them to a new folder. Fixed: the purchases file is now gzip-compressed,
both SEC folders are tried, and a missing older quarter stops the run instead of leaving a hole.

## What the files contain

`data/insider_purchases.csv.gz`: one row per purchase, gzip-compressed (open it with any
unzip tool; the plain file is over GitHub's 100 MB limit).
`available_date` is the SEC filing date plus one day: the first day a backtest may act on it.

`data/insider_clusters.csv`: one row per stock per day when 2+ different insiders have bought
in the trailing 30 days, with how many insiders, how many are officers, and the dollar total.

`data/insider_large_buys.csv`: one row per filing where a single insider bought $1 million or
more. Added Dec 5, 2026: a 2026 study found the cluster signal is mostly priced in before the
filing is public, while large single-insider buys kept more of their edge. The backtest tests both.

## Known limits

- The SEC posts these files quarterly, so the newest purchases can lag by up to a quarter.
  Fine for backtests. Live trading uses a daily feed added with the runner, cross-checked
  against QuantConnect's free Quiver insider dataset.
- Form 4 amendments (4/A) and pre-planned 10b5-1 purchases are left out on purpose.
- If the SEC changes the file layout, the run stops and names the missing table or column.
  If an older quarter cannot be found, the run stops and saves nothing.
- The large-buy file counts every reporting owner, including 10% owners such as funds. The
  Insiders backtest decides which relationships to use.

## Earnings dates (added Dec 10, 2026)

`data/earnings_dates.csv`: one row per earnings release since 2006, built from SEC 8-K filings
with Item 2.02 by `earnings_dates.py` (workflow "Earnings dates", every Tuesday). Columns: cik,
date, time (Eastern), timing (before_open, during, after_close), regular (1 when the previous
release was 60 to 120 days earlier, so the date was most likely announced ahead). QuantConnect's
own earnings calendar is a paid add-on; this one is free. See the top of `earnings_dates.py`
for its limits.
