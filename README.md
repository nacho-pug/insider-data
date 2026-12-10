# Insider buying data (SEC Form 4) for QuantConnect

Builds a dated record of every open-market insider purchase since 2006 from the SEC's free
data, and a daily "cluster" signal (2+ different insiders buying the same stock within 30 days).
Runs free on GitHub; QuantConnect reads the result straight from GitHub.

## One-time setup (about 15 minutes)

1. On GitHub, create a new **public** repository named `insider-data`. Public is fine: this is
   public SEC data and the repo holds no passwords or strategy code.
2. Upload everything in this folder, keeping the folders: `form4_pipeline.py`, `README.md`,
   `tests/test_pipeline.py`, `.github/workflows/insider-data.yml`.
3. In the repo: Settings > Secrets and variables > Actions > New repository secret.
   Name: `SEC_USER_AGENT`. Value: your name and email, for example `Reid Smith reid@example.com`.
   The SEC requires automated downloads to say who is asking.
4. Actions tab > "Insider buying data" > Run workflow. The first run downloads about 80
   quarterly files and may take 10 to 30 minutes.
5. When it finishes, the files appear in the repo's `data` folder. Open `data/insider_large_buys.csv`,
   click Raw, and send Claude that link.

After that it refreshes itself every Monday. Each run also writes `data/last_run.txt`, which keeps
GitHub from switching the schedule off (it does that to public repositories after 60 days without activity).

## What the files contain

`data/insider_purchases.csv`: one row per purchase.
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
- Tested offline on a sample; the first real run on GitHub is the live check. If the SEC has
  changed the file layout, the run stops and names the missing table or column.
