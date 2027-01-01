"""foiadue  Which districts need a FOIA request for records the site is missing.

Every district missing these records is listed (EVERYONE = True, Kyle, Dec 2026); districts whose websites the
site cannot read come first. The daily task drafts at most 10 requests a day from this list.

When a district's website refuses the site's reader (or can't be reached), the records that change every year
have to come by Freedom of Information Act request instead. This job lists, for each such district, what is due:

  cba        a union contract on file has expired (or none is on file at all), and no newer one is posted
  supt       the superintendent's contract on file has ended (or none is on file)
  steps      no teacher step-and-lane counts for the current school year (asked for once a year, from October)
  insurance  no health-insurance rates for the current school year (once a year, from October)

It never asks twice too soon: data/foia_log.csv records every request drafted (by hand or by the daily email
task), and a district isn't listed again for the same item within 11 months (30 days after a contract expires).
That keeps well under the Illinois "recurrent requester" limits (5 ILCS 140/2(g)).

PRIVATE: the request log and the due list are Kyle's alone and are never published. This job is not part of the
site's scheduled runs; the daily FOIA task writes the log locally from Kyle's Gmail, runs this job in its own
checkout, and never commits data/foia_log.csv or data/foia_due.json (both are in .gitignore).
"""
import csv, datetime as dt, json

from common import DATA, load, log, save, today

BLOCKED = ("refused", "403", "not readable", "unreachable", "ssl", "eof occurred", "boarddocs")
GAP_DAYS = {"cba": 30, "supt": 180, "steps": 335, "insurance": 335, "salary": 335}

def _csv(name):
    p = DATA / name
    if not p.exists(): return []
    with p.open(encoding="utf-8") as f:
        return [r for r in csv.DictReader(l for l in f if not l.startswith("#"))]

EVERYONE = True

def update_foia_due(meta, dry=False, everyone=None):
    everyone = EVERYONE if everyone is None else everyone
    now = dt.date.today()
    sy = now.year if now.month >= 7 else now.year - 1          # school year that began this July
    con = load("contracts.json", {"d": {}}).get("d", {})
    board = load("board.json", {"d": {}}).get("d", {})
    dist = load("districts.json", {}); dist = dist.get("d", dist)
    foia = {r["district"]: r["email"] for r in _csv("foia_manual.csv") if r.get("district") and "@" in (r.get("email") or "")}
    steps = {}
    for r in _csv("staff_counts.csv"):
        try: steps[r["district"]] = max(steps.get(r["district"], 0), int(r["year"]))
        except (ValueError, KeyError): pass
    ins = {}
    for r in _csv("insurance_rates.csv"):
        try: ins[r["district"]] = max(ins.get(r["district"], 0), int(r["year"]))
        except (ValueError, KeyError): pass
    supt = {}
    for r in _csv("superintendents.csv"):
        try: supt[r["district"]] = max(supt.get(r["district"], 0), int(r["end"] or 0))
        except (ValueError, KeyError): pass
    last = {}
    for r in _csv("foia_log.csv"):
        for it in (r.get("items") or "").split(";"):
            it = "cba" if it.strip() == "mou" else it   # a request for MOUs/side letters (contract found online) counts as a contracts request
            k = (r["district"], it.strip())
            last[k] = max(last.get(k, ""), r.get("date", ""))

    due = []
    for g in dist:
        c = con.get(g, {})
        werr = (c.get("err") or "").lower(); berr = ((board.get(g) or {}).get("err") or "").lower()
        blocked = any(x in werr for x in BLOCKED) or any(x in berr for x in BLOCKED)
        if not blocked and not everyone: continue
        items, why = [], []
        docs = [d for d in c.get("docs", []) if d.get("k", "cba") == "cba"]
        if not docs:
            items.append("cba"); why.append("no union contract on file")
        else:
            newest = {}
            for d in docs:
                y = (d.get("y") or [None, None])[1]
                if y: newest[d.get("unit") or "?"] = max(newest.get(d.get("unit") or "?", 0), y)
            gone = [u for u, y in newest.items() if dt.date(y, 6, 30) < now]
            if gone: items.append("cba"); why.append("expired contract on file: " + ", ".join(sorted(gone)))
        if supt.get(g, 0) and dt.date(supt[g], 6, 30) < now:
            items.append("supt"); why.append("superintendent contract on file has ended")
        elif not supt.get(g):
            items.append("supt"); why.append("no superintendent contract on file")
        if now.month >= 10 or now.month < 7:
            if steps.get(g, 0) < sy: items.append("steps"); why.append(f"no {sy}-{str(sy+1)[2:]} step-and-lane counts")
            if ins.get(g, 0) < sy: items.append("insurance"); why.append(f"no {sy}-{str(sy+1)[2:]} insurance rates")
        # don't repeat a request too soon
        keep = []
        for it in items:
            prev = last.get((g, it)) or last.get((g, "all"))
            if prev and (now - dt.date.fromisoformat(prev)).days < GAP_DAYS[it]: continue
            keep.append(it)
        if keep:
            due.append({"g": g, "name": dist[g]["n"], "email": foia.get(g) or c.get("foia") or "",
                        "items": keep, "why": "; ".join(w for w in why), "site": c.get("w", ""), "blocked": blocked})
    due.sort(key=lambda x: (not x["email"], not x["blocked"], x["name"]))
    if not dry:
        save("foia_due.json", {"made": today(), "school_year": sy, "due": due}, pretty=True)
    meta["foiadue"] = today()
    return [f"FOIA: {len(due)} districts have records due ({sum(1 for x in due if x['email'])} with a FOIA address on file)"]
