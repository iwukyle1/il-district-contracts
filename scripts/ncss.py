"""ncss  Support staff (noncertified) pay and benefits from ISBE's Noncertified Staff Salary Study.

Districts report each year, for every support staff job (classroom aides, health aides, secretaries, custodians,
bus drivers, cooks...): how many work full and part time, the lowest starting rate, the top rate and years to reach
it, the health insurance premium and the share the district pays, and whether a union contract covers them.
Districts with 1,000 or more students must report (105 ILCS 5/2-3.103).

Source: ISBE ad hoc report "Noncertified Staff Salary Study Annual Report"
  https://www.isbe.net/Pages/Data-Analysis-Reports.aspx -> "Search by School Year and/or District Name"
The report is a four-step ASP.NET form; this replays it and asks for the CSV output, for the last three school years,
and keeps each district's newest report.

Writes data/ncss.json: {"made", "src", "d": {NCES id: {"y": school year (2027 = 2026-27), "u": union affiliation,
  "h": [employee health $/yr, % district-paid, dependent health $/yr, % district-paid],
  "r": [[job, full-time, part-time, start, start basis, top, top basis, years to top], ...]}}}
"""
import csv, io, re, time

import requests
from bs4 import BeautifulSoup

from common import UA, load, log, save, today

REPORTS = "https://www.isbe.net/Pages/Data-Analysis-Reports.aspx"
ENTRY = "https://apps.isbe.net/aarp/AdHocEntry.aspx?ReportName=ReportNCSSGetDataAll&DbIdentifier=Teachsal-prod"
P = "ctl00$ContentPlaceHolder1$"
JOBS = [  # ISBE position -> short label, in the order shown on the site
    ("Classroom/Library Aides", "Classroom & library aides"), ("Health Care Aides", "Health care aides"),
    ("Other Aides", "Other aides"), ("Secretaries", "Secretaries"), ("Head/Executive Secretaries", "Head secretaries"),
    ("Clerical Staff", "Clerical staff"), ("Custodians", "Custodians"), ("Maintenance Workers", "Maintenance"),
    ("Grounds Staff", "Grounds"), ("Engineers", "Engineers"), ("School Bus Drivers", "Bus drivers"),
    ("Other School District Transportation", "Other transportation"), ("Transportation Mechanics", "Mechanics"),
    ("Cook", "Cooks"), ("Other Food Service Staff", "Other food service"), ("Food Service Driver", "Food service drivers"),
    ("Technology Support", "Technology support"), ("Safety/Security Staff", "Security"),
    ("Other Noncertified Support Staff", "Other support staff")]

def _form(html):
    soup = BeautifulSoup(html, "html.parser")
    f = soup.find("form")
    data = {i["name"]: i.get("value", "") for i in f.find_all("input") if i.get("name") and i.get("type") == "hidden"}
    return soup, data

def _csv_for_year(year):
    s = requests.Session(); s.headers.update(UA)
    r = s.get(ENTRY, headers={"Referer": REPORTS}, timeout=60)
    soup, data = _form(r.text)
    url = r.url
    years = [o.get("value") or o.get_text(strip=True) for o in soup.select(f'select[name="{P}SchYr"] option')]
    if year is None: return [y for y in years if y and y.isdigit()]
    data[P + "SchYr"] = str(year); data[P + "NextView1"] = "Next >>"
    for step, extra in ((2, {}), (3, {}), (4, {P + "rlstOutputFormats": "ExcelCSV.asp"})):
        r = s.post(url, data=data, timeout=120); url = r.url
        soup, data = _form(r.text)
        data.update(extra); data[P + f"NextView{step}"] = "Process Request >>" if step == 4 else "Next >>"
    r = s.post(url, data=data, timeout=300)
    if not r.text.startswith('"School Year"'): raise RuntimeError(f"ISBE returned no CSV for {year} ({r.text[:80]!r})")
    return r.text

def _num(x):
    try: return float(str(x).replace(",", "").strip("'"))
    except ValueError: return None

def update_ncss(meta, dry=False):
    dist = load("districts.json", {}); dist = dist.get("d", dist)
    by_rc = {v["rc"][:11].upper(): g for g, v in dist.items() if v.get("rc")}
    years = sorted(_csv_for_year(None), reverse=True)[:3]
    if not years: raise RuntimeError("no school years offered on ISBE's noncertified staff report")
    out = {}
    for y in years:
        text = _csv_for_year(y); time.sleep(2)
        n = 0
        for row in csv.DictReader(io.StringIO(text)):
            rc = re.sub(r"[^0-9A-Za-z]", "", row.get("RCDT", "")).upper()[:11]
            g = by_rc.get(rc)
            if not g or (g in out and out[g]["y"] > int(y)): continue
            pos = row.get("Position") or ""
            lab = next((l for k, l in JOBS if pos.startswith(k)), None)
            if not lab: continue
            rec = out.setdefault(g, {"y": int(y), "u": row.get("Employee Affiliation") or "", "h": [
                _num(row.get("Employee Health")), _num(row.get("Prcnt Emplyr Paid- Health")),
                _num(row.get("Dependent Health")), _num(row.get("Percent Emplyr Paid- Dep Health"))], "r": []})
            if rec["y"] != int(y): continue
            lo, hi = _num(row.get("Lowest Beginning Salary")), _num(row.get("Maximum Salary"))
            if not lo and not hi: continue
            rec["r"].append([lab, int(_num(row.get("Full Time")) or 0), int(_num(row.get("PartTime")) or 0),
                             lo, row.get("Pay Rate-Lowest") or "", hi, row.get("Pay Rate- Max") or "",
                             _num(row.get("Years to Maximum Salary"))])
            n += 1
        log(f"  {y}: {n} job rows")
    for v in out.values(): v["r"].sort(key=lambda r: [l for _, l in JOBS].index(r[0]))
    out = {g: v for g, v in out.items() if v["r"]}
    if not out: raise RuntimeError("no support staff pay rows matched to districts")
    if not dry: save("ncss.json", {"made": today(), "src": REPORTS, "d": out})
    return [f"Support staff pay (ISBE study): {len(out)} districts, years {', '.join(years)}"]
