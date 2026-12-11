"""Builds a free history of US company earnings-release dates from SEC filings.

Companies must file a Form 8-K with Item 2.02 ("Results of Operations and Financial Condition")
when they release earnings, almost always within minutes of the press release. The SEC's nightly
bulk file of company filing histories (submissions.zip) lists every 8-K with its items and the
time the SEC accepted it. This script:

  1. Downloads https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip
     (about 1.5 GB; the SEC asks every automated user to identify itself, so it needs
     SEC_USER_AGENT: your name and email).
  2. Keeps every 8-K whose items include 2.02, from 2006 on.
  3. Writes data/earnings_dates.csv, one row per release:
       cik          the SEC company number (no leading zeros); QuantConnect has it for every
                    stock, so ticker changes do not matter
       date         the day the SEC accepted the filing (Eastern time)
       time         the acceptance time, HH:MM Eastern (the SEC's file gives UTC; converted)
       timing       before_open (before 9:30), during (9:30 to 15:59) or after_close (16:00 on)
       regular      1 if the company's previous earnings filing was 60 to 120 days earlier
                    (a normal quarterly cadence, so the date was most likely announced ahead);
                    0 otherwise (first one seen, or an off-cycle filing such as a pre-announcement)

Limits, stated plainly:
  - The filing time is the SEC's acceptance time, a few minutes after most press releases.
    A release at 4:01pm with a filing at 4:20pm is still after_close, so timing holds.
  - A backtest that buys "3 days before earnings" uses this file as if the date were known in
    advance. That is true for scheduled releases (companies announce dates weeks ahead), not for
    surprise filings, so a backtest should use regular = 1 only.

Usage:
  python earnings_dates.py --user-agent "Name email"          # full run
  python earnings_dates.py --local-zip sample.zip             # offline test
"""

import argparse
import csv
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")

BULK_URL = "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip"
FIRST_YEAR = 2006
MAX_FILE_MB = 95
MEMBER = re.compile(r"^CIK(\d{10})(?:-submissions-\d+)?\.json$")


def download(url: str, user_agent: str, dest: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept-Encoding": "identity"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as out:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        return
                    out.write(chunk)
        except Exception as exc:  # network hiccup: retry twice
            print(f"  download attempt {attempt + 1} failed: {exc}", file=sys.stderr)
            time.sleep(20)
    raise SystemExit(f"Could not download {url}. Nothing was saved.")


def releases_from_block(block: dict) -> list[tuple[str, str]]:
    """Returns (date, HH:MM) for each 8-K with Item 2.02 in one block of filing arrays."""
    forms = block.get("form") or []
    items = block.get("items") or []
    accepted = block.get("acceptanceDateTime") or []
    filed = block.get("filingDate") or []
    out = []
    for i, form in enumerate(forms):
        if form != "8-K" or i >= len(items) or "2.02" not in (items[i] or ""):
            continue
        stamp = accepted[i] if i < len(accepted) else ""
        # Acceptance times are UTC (checked Dec 10, 2026: releases cluster at 20:00-21:00 and
        # 11:00-13:00 UTC, which is 4-5pm and 7-8am Eastern). Converted to Eastern, which also
        # moves an evening filing (after 8pm Eastern = after midnight UTC) back to its own day.
        m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", stamp or "")
        if m:
            local = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc).astimezone(EASTERN)
            day, hhmm = local.date().isoformat(), local.strftime("%H:%M")
        elif i < len(filed) and filed[i]:
            day, hhmm = filed[i], ""
        else:
            continue
        if int(day[:4]) >= FIRST_YEAR:
            out.append((day, hhmm))
    return out


def timing_of(hhmm: str) -> str:
    if not hhmm:
        return "unknown"
    if hhmm < "09:30":
        return "before_open"
    if hhmm >= "16:00":
        return "after_close"
    return "during"


def build(zip_path: str) -> list[dict]:
    by_cik: dict[str, set] = {}
    with zipfile.ZipFile(zip_path) as archive:
        names = [n for n in archive.namelist() if MEMBER.match(n)]
        print(f"{len(names)} company files in the SEC bulk file", file=sys.stderr)
        for k, name in enumerate(names):
            cik = str(int(MEMBER.match(name).group(1)))
            try:
                doc = json.loads(archive.read(name))
            except (ValueError, KeyError):
                continue
            block = doc.get("filings", {}).get("recent", doc) if isinstance(doc, dict) else {}
            found = releases_from_block(block)
            if found:
                by_cik.setdefault(cik, set()).update(found)
            if k and k % 100000 == 0:
                print(f"  read {k} files", file=sys.stderr)

    rows = []
    for cik, found in by_cik.items():
        # one release per day per company (an amended same-day filing would double count)
        per_day: dict[str, str] = {}
        for day, hhmm in found:
            if day not in per_day or (hhmm and hhmm < per_day[day]):
                per_day[day] = hhmm
        prev = None
        for day in sorted(per_day):
            d = date.fromisoformat(day)
            regular = 1 if prev is not None and 60 <= (d - prev).days <= 120 else 0
            rows.append({"cik": cik, "date": day, "time": per_day[day],
                         "timing": timing_of(per_day[day]), "regular": regular})
            prev = d
    rows.sort(key=lambda r: (r["date"], int(r["cik"])))
    return rows


def write_csv(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["cik", "date", "time", "timing", "regular"])
        writer.writeheader()
        writer.writerows(rows)
    size_mb = os.path.getsize(path) / 1_000_000
    if size_mb > MAX_FILE_MB:
        raise SystemExit(f"{path} is {size_mb:.1f} MB, over the {MAX_FILE_MB} MB safety limit. Nothing was saved.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-agent", default=os.environ.get("SEC_USER_AGENT", ""))
    parser.add_argument("--local-zip", default="")
    parser.add_argument("--out", default="data/earnings_dates.csv")
    args = parser.parse_args()

    if args.local_zip:
        zip_path = args.local_zip
    else:
        if "@" not in args.user_agent:
            raise SystemExit("SEC_USER_AGENT is missing: the SEC requires a name and email.")
        zip_path = os.path.join(tempfile.mkdtemp(), "submissions.zip")
        print("Downloading the SEC bulk file ...", file=sys.stderr)
        download(BULK_URL, args.user_agent, zip_path)
        print(f"  {os.path.getsize(zip_path) / 1e9:.2f} GB", file=sys.stderr)

    rows = build(zip_path)
    if not args.local_zip and len(rows) < 100000:
        raise SystemExit(f"Only {len(rows)} earnings filings found; the SEC file may have changed. Nothing was saved.")

    counts: dict[str, int] = {}
    hours: dict[str, int] = {}
    for r in rows:
        counts[r["timing"]] = counts.get(r["timing"], 0) + 1
        if r["time"]:
            hours[r["time"][:2]] = hours.get(r["time"][:2], 0) + 1
    print(f"Wrote {len(rows)} earnings filings for {len({r['cik'] for r in rows})} companies, "
          f"{rows[0]['date'] if rows else '-'} to {rows[-1]['date'] if rows else '-'}", file=sys.stderr)
    print("By timing: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())), file=sys.stderr)
    print("By hour of acceptance: " + ", ".join(f"{h}:00 {n}" for h, n in sorted(hours.items())), file=sys.stderr)
    print(f"Regular quarterly cadence: {sum(r['regular'] for r in rows)}", file=sys.stderr)
    write_csv(args.out, rows)


if __name__ == "__main__":
    main()
