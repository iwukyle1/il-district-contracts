"""ISBE School District Financial Profile: how healthy each district's finances are ("ability to pay").

ISBE scores every district each spring from its audited Annual Financial Report on five indicators
(Section 1A-8 of the School Code) and publishes the scores in a PDF report:

  Fund balance to revenue (35%)     4 = reserves of 25%+ of a year's revenue, 3 = 10-25%, 2 = 0-10%, 1 = negative
  Expenditure to revenue (35%)      4 = spends no more than it takes in, 3 = up to $1.10 per $1, 2 = up to $1.20, 1 = more
  Days cash on hand (10%)           4 = 180+ days, 3 = 90-179, 2 = 30-89, 1 = under 30
  Short-term borrowing left (10%)   4 = 75%+ of the legal limit unused, 3 = 50-75%, 2 = 25-50%, 1 = under 25%
  Long-term debt margin left (10%)  same bands as short-term borrowing

  Total 3.54-4.00 Financial Recognition · 3.08-3.53 Review · 2.62-3.07 Early Warning · 1.00-2.61 Watch

data/finance.json: {"y": profile year, "fy": AFR fiscal year, "src": url,
                    "d": {district id: [fbrr, err, dcoh, stb, ltd (each 1-4), total score]}}
"""
import io, re

from common import get, load, log, save, today

PAGE = "https://www.isbe.net/pages/school-district-financial-profile.aspx"
PDF = "https://www.isbe.net/Documents/School-District-Financial-Profile-Report.pdf"
WEIGHTS = [.35, .35, .10, .10, .10]
ROW = re.compile(r"(20\d\d)\s+(\d?\.\d+|\d)\s+(\d?\.\d+|\d)\s+(\d?\.\d+|\d)\s+(\d?\.\d+|\d)\s+(\d?\.\d+|\d)\s+"
                 r"(\d{1,3})%\s+([1-4])\s+(\d(?:\.\d+)?)")
ABBR = [(r"\bcommunity unit school district\b", "cusd"), (r"\bcommunity consolidated school district\b", "ccsd"),
        (r"\bcommunity high school district\b", "chsd"), (r"\btownship high school district\b", "thsd"),
        (r"\bconsolidated high school district\b", "chsd"), (r"\bhigh school district\b", "hsd"),
        (r"\belementary school district\b", "esd"), (r"\bconsolidated school district\b", "csd"),
        (r"\bunit school district\b", "usd"), (r"\bschool district\b", "sd"), (r"\bcommunity\b", "c"),
        (r"\btownship\b", "twp"), (r"\bdistrict\b", "d")]

def designation(score):
    return ("Recognition" if score >= 3.54 else "Review" if score >= 3.08 else
            "Early Warning" if score >= 2.62 else "Watch")

def _norm(s):
    s = s.lower().replace("&", " and ")
    for pat, rep in ABBR: s = re.sub(pat, rep, s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()

def _num(name):
    m = re.findall(r"\d+(?:-\d+)?", name)
    return m[-1] if m else ""

def parse(text, counties):
    """-> {(county, name): [fy, five indicator scores (weighted), pct adequacy, tier, total]} for the newest FY."""
    text = re.sub(r"\s+", " ", text)
    cnames = sorted(counties, key=len, reverse=True)
    out, start = {}, 0
    for m in ROW.finditer(text):
        before = text[start:m.start()].strip()
        start = m.end()
        before = re.sub(r"^(Recognition|Review|Early Warning|Watch)\s+", "", before)
        before = re.sub(r".*County District Name FY FBRR ERR DCOH STB LTD Percent of Adequacy Tier Total Score Designation\s*", "", before)
        cty = next((c for c in cnames if before.lower().startswith(c.lower() + " ")), None)
        if not cty:
            pos = [((" " + before.lower() + " ").find(" " + c.lower() + " "), -len(c), c) for c in cnames]
            pos = [p for p in pos if p[0] >= 0]
            if not pos: continue
            i, _, cty = min(pos)                       # first county name after any page heading
            before = before[i:]
        name = before[len(cty):].strip()
        fy = int(m.group(1))
        vals = [float(m.group(i)) for i in range(2, 7)]
        key = (cty.lower(), name)
        if key not in out or fy > out[key][0]:
            out[key] = [fy] + vals + [int(m.group(7)), int(m.group(8)), float(m.group(9))]
    return out

def match(rows, dist):
    """Match ISBE's short names ("Abingdon-Avon CUSD 276") to our districts by county + district number + words."""
    by = {}
    for g, v in dist.items():
        by.setdefault((v.get("c", "").lower(), _num(v["n"])), []).append(g)
    res, miss = {}, []
    for (cty, name), r in rows.items():
        cands = by.get((cty, _num(name)), [])
        if len(cands) > 1:
            nn = set(_norm(name).split())
            cands = sorted(cands, key=lambda g: -len(nn & set(_norm(dist[g]["n"]).split())))[:1]
        if cands: res[cands[0]] = r
        else: miss.append(name)
    return res, miss

def keep_history(year, d):
    """ISBE posts only the newest Financial Profile, so keep each year's total score as it comes out:
    data/finance_hist.json {"d": {district id: {year: total score}}}. Builds a multi-year trend over time."""
    h = load("finance_hist.json", {"d": {}})
    for g, r in d.items(): h["d"].setdefault(g, {})[str(year)] = r[5]
    save("finance_hist.json", h)

def update_finance(meta, dry=False, pdf_bytes=None):
    from pypdf import PdfReader
    old = load("finance.json", {})
    if pdf_bytes is None:
        html = get(PAGE).text
        m = re.search(r"Profile\s+(20\d\d)", re.sub(r"<[^>]+>", " ", html))
        year = int(m.group(1)) if m else None
        if year and old.get("y") == year and old.get("d"):
            if not load("finance_hist.json", {}).get("d"): keep_history(year, old["d"])
            return []
        pdf_bytes = get(PDF, timeout=180).content
    else:
        year = None
    reader = PdfReader(io.BytesIO(pdf_bytes))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    if not year:
        m = re.search(r"(20\d\d) Financial Profile Scores", text)
        year = int(m.group(1)) if m else None
    dist = load("districts.json", {})
    rows = parse(text, {v.get("c", "") for v in dist.values() if v.get("c")})
    if len(rows) < 700: raise RuntimeError(f"Financial Profile: only {len(rows)} district rows read from the PDF")
    res, miss = match(rows, dist)
    fy = max(r[0] for r in rows.values())
    d = {}
    for g, r in res.items():
        ind = [round(r[1 + i] / w) for i, w in enumerate(WEIGHTS)]       # weighted score -> 1-4 rating
        d[g] = ind + [r[8]]
    if not dry:
        save("finance.json", {"y": year, "fy": fy, "src": PDF, "d": d, "checked": today()})
        keep_history(year, d)
    meta["finance_year"] = year
    out = [f"Financial Profile {year} (FY{str(fy)[2:]} audits): {len(d)} districts"]
    if miss: out.append(f"Financial Profile: {len(miss)} names not matched to a district, e.g. " + "; ".join(miss[:6]))
    return out
