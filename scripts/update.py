#!/usr/bin/env python3
"""Refresh everything the Contract Finder shows. Run by .github/workflows/update.yml.

Jobs (each runs on its own; if one fails the others still run and the site keeps the last good data):
  reportcard  ratios, per-pupil spending, salaries ... from a new ISBE Report Card Public Data Set
  ebf         Evidence-Based Funding adequacy from a new ISBE EBF Full Calculation
  finance     ISBE School District Financial Profile scores (reserves, deficit spending, cash on hand)
  history     a few Report Card figures for each past year ISBE still offers (for trends)
  websites    each district's website address (ISBE directory, NCES; corrections in data/websites.csv)
  contracts   crawl every district website for posted bargaining agreements; note new/changed ones
  salary      read the salary schedule grid (BA start, MA start, top) out of each posted teachers' contract
  cpi         Chicago-area and U.S. inflation (Consumer Price Index) from the Bureau of Labor Statistics
  insurance   the board's share of health-insurance premiums (single and family), read from each posted contract
  unfilled    unfilled teacher, paraprofessional, administrator and support positions (ISBE, each Oct. 1)
  budget      budgeted vs. actual results of operations (ISBE budget and Annual Financial Report summaries)
  admin       superintendent and administrator pay (posted salary & benefits reports) and contract terms
  legal       payments to law firms, from each district's posted Annual Statement of Affairs
  affil       which union (IEA, IFT, SEIU, ...) each posted contract belongs to
  foia        look harder for each district's FOIA officer email and online request form
  afr         figures from each district's posted audited Annual Financial Report (fund balance, salaries, budget)
  ebfhist     Evidence-Based Funding for every year since FY 2018 (percent of adequacy, tier, new state money)
  ielrb       IELRB decisions, arbitration awards and posted final offers that name each district
  news        news headlines about each district's misuse of money in the last 5 years
  clauses     contract language library: how each district's contract words class size, prep time, leave ...
  ideas       ideas to bargain for: what each district's contract is missing, with model language from others
  lawwatch    watch the official text of state rules the site summarizes (special education caseloads); flag changes

Usage:  python scripts/update.py [--only reportcard,ebf,finance,history,websites,contracts,salary,cpi,insurance,unfilled,budget,admin,legal,affil,afr,foia,ebfhist,ielrb,news,clauses,ideas] [--districts 1704020,1733270]
                                 [--force] [--dry-run]
"""
import argparse, datetime as dt, sys, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load, log, save
import lawwatch, admin, afr, ocr, fullocr, board, grievance, candidates, budget, conferences, dnews, ncss, referenda, foiadue, slim, clauses, contracts, esp, finance, foiafind, ideas, ielrb, know, news, reportcard, salary, staffing

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="reportcard,ebf,finance,history,websites,contracts,salary,cpi,insurance,unfilled,budget,admin,legal,affil,afr")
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
        ("foia", lambda: foiafind.update_foia(meta, a.dry_run, only=ids, workers=a.workers)),
        ("ocr", lambda: ocr.update_ocr(meta, a.dry_run, only=ids)),
        ("fullocr", lambda: fullocr.update_fullocr(meta, a.dry_run, only=ids)),
        ("salary", lambda: salary.update_salary(meta, a.dry_run)),
        ("cpi", lambda: salary.update_cpi(meta, a.dry_run)),
        ("insurance", lambda: salary.update_insurance(meta, a.dry_run)),
        ("unfilled", lambda: staffing.update_unfilled(meta, a.dry_run)),
        ("budget", lambda: budget.update_budget(meta, a.dry_run)),
        ("admin", lambda: admin.update_admin(meta, a.dry_run)),
        ("legal", lambda: admin.update_legal(meta, a.dry_run)),
        ("affil", lambda: admin.update_affil(meta, a.dry_run)),
        ("afr", lambda: afr.update_afr(meta, a.dry_run)),
        ("ebfhist", lambda: reportcard.update_ebf_hist(meta, a.dry_run)),
        ("ielrb", lambda: ielrb.update_ielrb(meta, a.dry_run)),
        ("news", lambda: news.update_news(meta, a.dry_run)),
        ("clauses", lambda: clauses.update_clauses(meta, a.dry_run) + grievance.update_grievance(meta, a.dry_run) + ideas.update_ideas(meta, a.dry_run) + know.update_know() + esp.update_esp()),   # ideas rebuild with the library
        ("ideas", lambda: ideas.update_ideas(meta, a.dry_run)),
        ("lawwatch", lambda: lawwatch.update_lawwatch(meta, a.dry_run)),
        ("board", lambda: board.update_board(meta, a.dry_run, only=ids, workers=a.workers)),
        ("dnews", lambda: dnews.update_dnews(meta, a.dry_run, only=ids)),
        ("conf", lambda: conferences.update_conferences(meta, a.dry_run)),
        ("candidates", lambda: candidates.update_candidates(meta, a.dry_run)),
        ("referenda", lambda: referenda.update_referenda(meta, a.dry_run)),
        ("ncss", lambda: ncss.update_ncss(meta, a.dry_run)),
        ("foiadue", lambda: foiadue.update_foia_due(meta, a.dry_run)),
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
    if not a.dry_run:   # always keep the page's slim copy of contracts.json in step
        try: slim.update_slim(meta)
        except Exception as e: meta["errors"].append(f"slim: {e}")
    meta["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["changes"] = changes[:80]
    if not a.dry_run:
        save("meta.json", meta, pretty=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
