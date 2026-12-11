"""Offline test: a tiny stand-in for the SEC bulk file, run through earnings_dates.py."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_earnings_dates():
    main = {"cik": "320193", "filings": {"recent": {
        "form": ["8-K", "10-Q", "8-K", "8-K", "8-K", "8-K"],
        "items": ["2.02,9.01", "", "5.02", "2.02", "2.02", "2.02,7.01"],
        # UTC, as in the SEC file: 20:30 UTC in May = 16:30 Eastern (daylight time)
        "acceptanceDateTime": ["2024-05-02T20:30:12.000Z", "2024-05-03T10:00:00.000Z",
                               "2024-06-01T16:00:00.000Z", "2024-08-01T20:31:02.000Z",
                               "2024-08-01T21:05:00.000Z", "2024-09-10T11:15:00.000Z"],
        "filingDate": ["2024-05-02", "2024-05-03", "2024-06-01", "2024-08-01", "2024-08-01", "2024-09-10"],
    }}}
    older = {"form": ["8-K", "8-K"], "items": ["2.02", "2.02"],
             # 2024-02-02 01:10 UTC is 2024-02-01 20:10 Eastern (standard time): same evening
             "acceptanceDateTime": ["2005-02-01T13:00:00.000Z", "2024-02-02T01:10:00.000Z"],
             "filingDate": ["2005-02-01", "2024-02-01"]}
    with tempfile.TemporaryDirectory() as tmp:
        zpath = os.path.join(tmp, "submissions.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("CIK0000320193.json", json.dumps(main))
            z.writestr("CIK0000320193-submissions-001.json", json.dumps(older))
            z.writestr("CIK0000000001.json", "not json")
        out = os.path.join(tmp, "earnings_dates.csv")
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "earnings_dates.py"),
                        "--local-zip", zpath, "--out", out], check=True)
        with open(out) as handle:
            rows = list(csv.DictReader(handle))
    assert [r["date"] for r in rows] == ["2024-02-01", "2024-05-02", "2024-08-01", "2024-09-10"]
    assert all(r["cik"] == "320193" for r in rows)
    assert [r["timing"] for r in rows] == ["after_close", "after_close", "after_close", "before_open"]
    assert rows[2]["time"] == "16:31"            # earliest same-day filing kept
    assert [r["regular"] for r in rows] == ["0", "1", "1", "0"]   # 91 days, 91 days, then 40 days
