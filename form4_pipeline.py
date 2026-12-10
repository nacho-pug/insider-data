"""Insider buying data for QuantConnect, built from the SEC's free Form 4 data.

What it does
  1. Downloads the SEC's quarterly "Insider Transactions Data Sets" (Forms 3, 4, 5; 2006 onward).
  2. Keeps only open-market purchases (transaction code P) reported on Form 4, and drops
     purchases flagged as pre-planned 10b5-1 trades (routine buying carries little signal).
  3. Dates every row by when the market could have known it: the SEC filing date, plus one
     day, so a backtest never acts on a filing before it was public.
  4. Writes three files that a QuantConnect algorithm can read from GitHub:
       data/insider_purchases.csv.gz  one row per purchase, gzip-compressed (the plain file
                                   is about 133 MB, over GitHub's 100 MB limit per file)
       data/insider_clusters.csv   one row per stock per day when 2+ different insiders
                                   have bought in the trailing 30 days (the "cluster" signal)
       data/insider_large_buys.csv one row per filing where a single insider bought
                                   $1 million or more (the "large single buy" signal)

Where it runs
  On GitHub Actions (free), not on your computer and not in Claude's workspace, because the
  SEC website must be reachable. The SEC requires every automated request to identify who
  is asking: set the SEC_USER_AGENT secret to "Your Name your@email.com".

Limits (honest)
  - The SEC posts these data sets once a quarter, so the newest filings can be up to a
    quarter late here. Good for backtests. Live trading needs a daily feed (built with the
    runner) or QuantConnect's free Quiver insider dataset as a cross-check.
  - It checks the file layout and stops with a clear error if the SEC has changed it, and it
    stops if any quarter other than the newest is missing, so a hole never reaches a backtest.
  - First live run (Dec 9, 2026): 81 quarters, 2006Q1 to 2026Q1, read correctly. The SEC had
    moved 2026Q2 and later to a new folder (datastandardsinnovation); both folders are tried.

Usage
  python form4_pipeline.py --start 2006Q1 --end 2026Q3 --user-agent "Name email"
  python form4_pipeline.py --local-zip path/to/2024q1_form345.zip   (offline test)
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import os
import sys
import time
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta

# The SEC keeps older quarters in "structureddata" and, from 2026Q2, newer ones in
# "datastandardsinnovation" (seen on its download page Dec 9, 2026). Both are tried in order.
BASE_URLS = [
    "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{y}q{q}_form345.zip",
    "https://www.sec.gov/files/datastandardsinnovation/data/insider-transactions-data-sets/{y}q{q}_form345.zip",
]
MAX_FILE_MB = 95  # GitHub refuses any file over 100 MB
REQUIRED = {
    "SUBMISSION.tsv": ["ACCESSION_NUMBER", "FILING_DATE", "DOCUMENT_TYPE", "ISSUERCIK", "ISSUERTRADINGSYMBOL"],
    "REPORTINGOWNER.tsv": ["ACCESSION_NUMBER", "RPTOWNERCIK", "RPTOWNER_RELATIONSHIP"],
    "NONDERIV_TRANS.tsv": ["ACCESSION_NUMBER", "TRANS_DATE", "TRANS_CODE", "TRANS_SHARES",
                           "TRANS_PRICEPERSHARE", "TRANS_ACQUIRED_DISP_CD"],
}
CLUSTER_WINDOW_DAYS = 30
MIN_CLUSTER_INSIDERS = 2
LARGE_BUY_DOLLARS = 1_000_000  # one insider's own purchases in one filing, at or above this
SEC_PAUSE_SECONDS = 0.2  # SEC asks for no more than 10 requests per second


def parse_date(text: str) -> date | None:
    text = (text or "").strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def to_float(text: str) -> float:
    try:
        return float((text or "").replace(",", ""))
    except ValueError:
        return 0.0


def quarters(start: str, end: str):
    y, q = int(start[:4]), int(start[-1])
    ey, eq = int(end[:4]), int(end[-1])
    while (y, q) <= (ey, eq):
        yield y, q
        q += 1
        if q == 5:
            y, q = y + 1, 1


def download(y: int, q: int, user_agent: str) -> bytes | None:
    for template in BASE_URLS:
        url = template.format(y=y, q=q)
        request = urllib.request.Request(url, headers={"User-Agent": user_agent})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except Exception as error:  # try the next address
            print(f"  {url}: {error}", file=sys.stderr)
        finally:
            time.sleep(SEC_PAUSE_SECONDS)
    return None


def read_table(archive: zipfile.ZipFile, name: str) -> list[dict]:
    match = [n for n in archive.namelist() if n.upper().endswith(name.upper())]
    if not match:
        raise SystemExit(f"Layout changed: {name} not found in {archive.namelist()}")
    with archive.open(match[0]) as handle:
        reader = csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8", errors="replace"), delimiter="\t")
        missing = [c for c in REQUIRED[name] if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"Layout changed: {name} is missing columns {missing}")
        return list(reader)


def purchases_from_zip(blob: bytes) -> list[dict]:
    archive = zipfile.ZipFile(io.BytesIO(blob))
    submissions = {r["ACCESSION_NUMBER"]: r for r in read_table(archive, "SUBMISSION.tsv")}
    owners = defaultdict(list)
    for r in read_table(archive, "REPORTINGOWNER.tsv"):
        owners[r["ACCESSION_NUMBER"]].append(r)

    rows = []
    for t in read_table(archive, "NONDERIV_TRANS.tsv"):
        if t.get("TRANS_CODE", "").strip().upper() != "P":
            continue
        if t.get("TRANS_ACQUIRED_DISP_CD", "").strip().upper() != "A":
            continue
        sub = submissions.get(t["ACCESSION_NUMBER"])
        if not sub or sub.get("DOCUMENT_TYPE", "").strip() != "4":
            continue
        if str(sub.get("AFF10B5ONE", "")).strip().lower() in {"1", "true", "y", "yes"}:
            continue  # pre-planned purchase
        ticker = (sub.get("ISSUERTRADINGSYMBOL") or "").strip().upper()
        filed = parse_date(sub.get("FILING_DATE", ""))
        traded = parse_date(t.get("TRANS_DATE", ""))
        shares, price = to_float(t.get("TRANS_SHARES")), to_float(t.get("TRANS_PRICEPERSHARE"))
        if not ticker or ticker in {"NONE", "N/A"} or not filed or shares <= 0 or price <= 0:
            continue
        for owner in owners.get(t["ACCESSION_NUMBER"], [{}]):
            rows.append({
                "available_date": (filed + timedelta(days=1)).isoformat(),
                "filing_date": filed.isoformat(),
                "trade_date": traded.isoformat() if traded else "",
                "ticker": ticker,
                "issuer_cik": sub.get("ISSUERCIK", "").strip(),
                "insider_cik": owner.get("RPTOWNERCIK", "").strip(),
                "relationship": owner.get("RPTOWNER_RELATIONSHIP", "").strip(),
                "shares": round(shares, 2),
                "price": round(price, 4),
                "value": round(shares * price, 2),
                "accession": t["ACCESSION_NUMBER"],
            })
    return rows


def build_clusters(purchases: list[dict]) -> list[dict]:
    """For each stock and each day a new purchase becomes public, count distinct insiders
    whose purchases became public in the trailing window. Uses only information available
    on that day."""
    by_ticker = defaultdict(list)
    for p in purchases:
        by_ticker[p["ticker"]].append(p)
    out = []
    for ticker, items in by_ticker.items():
        items.sort(key=lambda r: r["available_date"])
        days = sorted({r["available_date"] for r in items})
        for day in days:
            day_d = date.fromisoformat(day)
            window = [r for r in items
                      if day_d - timedelta(days=CLUSTER_WINDOW_DAYS) < date.fromisoformat(r["available_date"]) <= day_d]
            insiders = {r["insider_cik"] for r in window if r["insider_cik"]}
            if len(insiders) >= MIN_CLUSTER_INSIDERS:
                out.append({
                    "date": day,
                    "ticker": ticker,
                    "insiders_30d": len(insiders),
                    "value_30d": round(sum(r["value"] for r in window), 2),
                    "officers_30d": len({r["insider_cik"] for r in window
                                         if "officer" in r["relationship"].lower()}),
                })
    out.sort(key=lambda r: (r["date"], r["ticker"]))
    return out


def build_large_buys(purchases: list[dict]) -> list[dict]:
    """One row per filing where a single insider bought at least LARGE_BUY_DOLLARS.
    Research in 2026 found the cluster signal is mostly priced in before the filing is
    public, while large single-insider discretionary buys kept more of their edge."""
    totals = defaultdict(lambda: {"value": 0.0, "shares": 0.0})
    meta = {}
    for p in purchases:
        key = (p["accession"], p["insider_cik"])
        totals[key]["value"] += p["value"]
        totals[key]["shares"] += p["shares"]
        meta[key] = p
    out = []
    for key, total in totals.items():
        if total["value"] >= LARGE_BUY_DOLLARS:
            p = meta[key]
            out.append({
                "date": p["available_date"],
                "ticker": p["ticker"],
                "insider_cik": p["insider_cik"],
                "relationship": p["relationship"],
                "value": round(total["value"], 2),
                "shares": round(total["shares"], 2),
                "accession": p["accession"],
            })
    out.sort(key=lambda r: (r["date"], r["ticker"]))
    return out


def write_csv(path: str, rows: list[dict]) -> None:
    """Writes plain CSV, or gzip-compressed CSV when the path ends in .gz. The gzip header
    carries no timestamp or file name, so unchanged data gives byte-identical files and git
    records no change."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as raw:
        if path.endswith(".gz"):
            binary = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9)
        else:
            binary = raw
        with io.TextIOWrapper(binary, encoding="utf-8", newline="") as handle:
            if rows:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
        if binary is not raw:
            binary.close()
    size_mb = os.path.getsize(path) / 1_000_000
    if size_mb > MAX_FILE_MB:
        raise SystemExit(f"{path} is {size_mb:.1f} MB, over the {MAX_FILE_MB} MB safety limit "
                         "(GitHub refuses files over 100 MB). Nothing was saved.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--start", default="2006Q1")
    parser.add_argument("--end", default=None, help="last quarter, e.g. 2026Q3 (default: last full quarter)")
    parser.add_argument("--user-agent", default=os.environ.get("SEC_USER_AGENT", ""))
    parser.add_argument("--local-zip", action="append", default=[], help="read these zips instead of downloading")
    parser.add_argument("--out-dir", default="data")
    args = parser.parse_args()

    purchases: list[dict] = []
    if args.local_zip:
        for path in args.local_zip:
            with open(path, "rb") as handle:
                purchases += purchases_from_zip(handle.read())
    else:
        if not args.user_agent or "@" not in args.user_agent:
            raise SystemExit("Set SEC_USER_AGENT to 'Your Name your@email.com' (the SEC requires it).")
        if args.end is None:
            today = date.today()
            q = (today.month - 1) // 3  # last complete quarter
            args.end = f"{today.year - 1}Q4" if q == 0 else f"{today.year}Q{q}"
        wanted = list(quarters(args.start, args.end))
        missing = []
        for y, q in wanted:
            print(f"{y}Q{q} ...", file=sys.stderr)
            blob = download(y, q, args.user_agent)
            if blob is None:
                print(f"  {y}Q{q}: not available", file=sys.stderr)
                missing.append((y, q))
                continue
            found = purchases_from_zip(blob)
            print(f"  {len(found)} open-market purchases", file=sys.stderr)
            purchases += found
        # The newest quarter may simply not be posted yet; any older gap is an error.
        holes = [f"{y}Q{q}" for y, q in missing if (y, q) != wanted[-1]]
        if holes:
            raise SystemExit(f"Missing SEC quarters {holes}: the SEC may have moved its files. "
                             "Nothing was saved, so no backtest uses data with a hole.")
        if missing:
            print(f"Note: {wanted[-1][0]}Q{wanted[-1][1]} is not posted yet; it is picked up "
                  "on a later Monday.", file=sys.stderr)

    purchases.sort(key=lambda r: (r["available_date"], r["ticker"]))
    clusters = build_clusters(purchases)
    large = build_large_buys(purchases)
    write_csv(os.path.join(args.out_dir, "insider_purchases.csv.gz"), purchases)
    write_csv(os.path.join(args.out_dir, "insider_clusters.csv"), clusters)
    write_csv(os.path.join(args.out_dir, "insider_large_buys.csv"), large)
    print(f"Wrote {len(purchases)} purchases, {len(clusters)} cluster rows and "
          f"{len(large)} large single-insider buys to {args.out_dir}/", file=sys.stderr)


if __name__ == "__main__":
    main()
