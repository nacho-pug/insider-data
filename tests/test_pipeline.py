"""Offline test: builds a fake SEC quarterly zip and checks the filters and the cluster logic."""
import csv
import gzip
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def tsv(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0].keys()), delimiter="\t")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def make_zip(path):
    subs = [
        # two different insiders buy ACME a week apart -> cluster
        {"ACCESSION_NUMBER": "A1", "FILING_DATE": "03-JAN-2024", "DOCUMENT_TYPE": "4", "ISSUERCIK": "1", "ISSUERTRADINGSYMBOL": "acme", "AFF10B5ONE": "0"},
        {"ACCESSION_NUMBER": "A2", "FILING_DATE": "10-JAN-2024", "DOCUMENT_TYPE": "4", "ISSUERCIK": "1", "ISSUERTRADINGSYMBOL": "ACME", "AFF10B5ONE": "0"},
        # planned 10b5-1 purchase -> dropped
        {"ACCESSION_NUMBER": "B1", "FILING_DATE": "05-JAN-2024", "DOCUMENT_TYPE": "4", "ISSUERCIK": "2", "ISSUERTRADINGSYMBOL": "BETA", "AFF10B5ONE": "1"},
        # a sale -> dropped
        {"ACCESSION_NUMBER": "C1", "FILING_DATE": "05-JAN-2024", "DOCUMENT_TYPE": "4", "ISSUERCIK": "3", "ISSUERTRADINGSYMBOL": "GAMA", "AFF10B5ONE": "0"},
        # amendment -> dropped
        {"ACCESSION_NUMBER": "D1", "FILING_DATE": "06-JAN-2024", "DOCUMENT_TYPE": "4/A", "ISSUERCIK": "1", "ISSUERTRADINGSYMBOL": "ACME", "AFF10B5ONE": "0"},
        # one director buys $1.5M of BIGB -> large single buy
        {"ACCESSION_NUMBER": "F1", "FILING_DATE": "12-JAN-2024", "DOCUMENT_TYPE": "4", "ISSUERCIK": "5", "ISSUERTRADINGSYMBOL": "BIGB", "AFF10B5ONE": "0"},
        # same insider buys DELT twice -> one insider, no cluster
        {"ACCESSION_NUMBER": "E1", "FILING_DATE": "02-JAN-2024", "DOCUMENT_TYPE": "4", "ISSUERCIK": "4", "ISSUERTRADINGSYMBOL": "DELT", "AFF10B5ONE": "0"},
        {"ACCESSION_NUMBER": "E2", "FILING_DATE": "09-JAN-2024", "DOCUMENT_TYPE": "4", "ISSUERCIK": "4", "ISSUERTRADINGSYMBOL": "DELT", "AFF10B5ONE": "0"},
    ]
    owners = [
        {"ACCESSION_NUMBER": "A1", "RPTOWNERCIK": "100", "RPTOWNER_RELATIONSHIP": "Director"},
        {"ACCESSION_NUMBER": "A2", "RPTOWNERCIK": "200", "RPTOWNER_RELATIONSHIP": "Officer"},
        {"ACCESSION_NUMBER": "B1", "RPTOWNERCIK": "300", "RPTOWNER_RELATIONSHIP": "Officer"},
        {"ACCESSION_NUMBER": "C1", "RPTOWNERCIK": "400", "RPTOWNER_RELATIONSHIP": "Officer"},
        {"ACCESSION_NUMBER": "D1", "RPTOWNERCIK": "500", "RPTOWNER_RELATIONSHIP": "Officer"},
        {"ACCESSION_NUMBER": "E1", "RPTOWNERCIK": "600", "RPTOWNER_RELATIONSHIP": "Director"},
        {"ACCESSION_NUMBER": "E2", "RPTOWNERCIK": "600", "RPTOWNER_RELATIONSHIP": "Director"},
        {"ACCESSION_NUMBER": "F1", "RPTOWNERCIK": "700", "RPTOWNER_RELATIONSHIP": "Director"},
    ]
    trans = [
        {"ACCESSION_NUMBER": "A1", "TRANS_DATE": "02-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "1,000", "TRANS_PRICEPERSHARE": "10.00", "TRANS_ACQUIRED_DISP_CD": "A"},
        {"ACCESSION_NUMBER": "A2", "TRANS_DATE": "08-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "500", "TRANS_PRICEPERSHARE": "11.00", "TRANS_ACQUIRED_DISP_CD": "A"},
        {"ACCESSION_NUMBER": "B1", "TRANS_DATE": "04-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "100", "TRANS_PRICEPERSHARE": "5", "TRANS_ACQUIRED_DISP_CD": "A"},
        {"ACCESSION_NUMBER": "C1", "TRANS_DATE": "04-JAN-2024", "TRANS_CODE": "S", "TRANS_SHARES": "100", "TRANS_PRICEPERSHARE": "5", "TRANS_ACQUIRED_DISP_CD": "D"},
        {"ACCESSION_NUMBER": "D1", "TRANS_DATE": "05-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "100", "TRANS_PRICEPERSHARE": "10", "TRANS_ACQUIRED_DISP_CD": "A"},
        {"ACCESSION_NUMBER": "E1", "TRANS_DATE": "01-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "100", "TRANS_PRICEPERSHARE": "7", "TRANS_ACQUIRED_DISP_CD": "A"},
        {"ACCESSION_NUMBER": "E2", "TRANS_DATE": "08-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "100", "TRANS_PRICEPERSHARE": "7", "TRANS_ACQUIRED_DISP_CD": "A"},
        # two lines in one filing that together reach $1.5M
        {"ACCESSION_NUMBER": "F1", "TRANS_DATE": "10-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "50,000", "TRANS_PRICEPERSHARE": "20", "TRANS_ACQUIRED_DISP_CD": "A"},
        {"ACCESSION_NUMBER": "F1", "TRANS_DATE": "11-JAN-2024", "TRANS_CODE": "P", "TRANS_SHARES": "25,000", "TRANS_PRICEPERSHARE": "20", "TRANS_ACQUIRED_DISP_CD": "A"},
    ]
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("SUBMISSION.tsv", tsv(subs))
        z.writestr("REPORTINGOWNER.tsv", tsv(owners))
        z.writestr("NONDERIV_TRANS.tsv", tsv(trans))


def read(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", newline="") as handle:
        return list(csv.DictReader(handle))


def digest(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def test_pipeline():
    with tempfile.TemporaryDirectory() as tmp:
        zpath = os.path.join(tmp, "2024q1_form345.zip")
        make_zip(zpath)
        out = os.path.join(tmp, "out")
        run = [sys.executable, "-I", os.path.join(ROOT, "form4_pipeline.py"), "--local-zip", zpath]
        subprocess.run(run + ["--out-dir", out], check=True)
        subprocess.run(run + ["--out-dir", out + "2"], check=True)
        for name in ("insider_purchases.csv.gz", "insider_clusters.csv", "insider_large_buys.csv"):
            # same data -> byte-identical files, so a rerun with no new SEC data commits nothing
            assert digest(os.path.join(out, name)) == digest(os.path.join(out + "2", name)), name
        assert not os.path.exists(os.path.join(out, "insider_purchases.csv"))
        purchases = read(os.path.join(out, "insider_purchases.csv.gz"))
        clusters = read(os.path.join(out, "insider_clusters.csv"))
        large = read(os.path.join(out, "insider_large_buys.csv"))

    tickers = sorted({p["ticker"] for p in purchases})
    assert tickers == ["ACME", "BIGB", "DELT"], tickers             # BETA (planned), GAMA (sale), 4/A dropped
    assert len(large) == 1 and large[0]["ticker"] == "BIGB", large  # only BIGB reaches $1M
    assert float(large[0]["value"]) == 1500000.0 and large[0]["date"] == "2024-01-13"
    acme = [p for p in purchases if p["ticker"] == "ACME"]
    assert [p["available_date"] for p in acme] == ["2024-01-04", "2024-01-11"]  # filing date + 1 day
    assert float(acme[0]["value"]) == 10000.0                      # 1,000 shares x $10 parsed
    assert len(clusters) == 1, clusters                            # only ACME has 2 different insiders
    assert clusters[0]["ticker"] == "ACME" and clusters[0]["date"] == "2024-01-11"
    assert clusters[0]["insiders_30d"] == "2" and clusters[0]["officers_30d"] == "1"
    print("all checks passed")


if __name__ == "__main__":
    test_pipeline()
