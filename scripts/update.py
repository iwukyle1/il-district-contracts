#!/usr/bin/env python3
"""Refresh everything the Contract Finder shows. Run by .github/workflows/update.yml.

Jobs (each runs on its own; if one fails the others still run and the site keeps the last good data):
  reportcard  ratios, per-pupil spending, salaries ... from a new ISBE Report Card Public Data Set
  ebf         Evidence-Based Funding adequacy from a new ISBE EBF Full Calculation
  finance     ISBE School District Financial Profile scores (reserves, deficit spending, cash on hand)
  history     a few Report Card figures for each past year ISBE still offers (for trends)
  websites    each district's website address (ISBE directory, NCES; corrections in data/websites.csv)
  contracts   crawl every district website for posted bargaining agreements; note new/changed ones

Usage:  python scripts/update.py [--only reportcard,ebf,finance,history,websites,contracts] [--districts 1704020,1733270]
                                 [--force] [--dry-run]
"""
import argparse, datetime as dt, sys, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load, log, save
import contracts, finance, reportcard

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="reportcard,ebf,finance,history,websites,contracts")
    ap.add_argument("--districts", default="", help="comma-separated NCES ids; only crawl these")
    ap.add_argument("--force", action="store_true", help="re-read the Report Card file even if it isn't new")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--workers", type=int, default=12)
    a = ap.parse_args()
    meta = load("meta.json", {})
    meta["errors"] = []
    changes = meta.get("changes", [])
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    ids = {x.strip() for x in a.districts.split(",") if x.strip()} or None
    jobs = [
        ("reportcard", lambda: reportcard.update_report_card(meta, a.dry_run, force=a.force)),
        ("ebf", lambda: reportcard.update_ebf(meta, a.dry_run)),
        ("finance", lambda: finance.update_finance(meta, a.dry_run)),
        ("history", lambda: reportcard.update_history(meta, a.dry_run)),
        ("websites", lambda: contracts.update_websites(meta, a.dry_run)),
        ("contracts", lambda: contracts.update_contracts(meta, a.dry_run, only=ids, workers=a.workers)),
    ]
    for name, fn in jobs:
        if name not in only: continue
        log(f"== {name}")
        try:
            for line in fn() or []:
                log("  " + line)
                changes.insert(0, f"{dt.date.today()} {line}")
        except Exception as e:
            traceback.print_exc()
            meta["errors"].append(f"{name}: {e}")
    meta["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["changes"] = changes[:80]
    if not a.dry_run:
        save("meta.json", meta, pretty=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
