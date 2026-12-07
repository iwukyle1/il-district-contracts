"""Report Card and Evidence-Based Funding figures for every Illinois school district.

  * ISBE Report Card Public Data Set (one new file a year, usually late October/November):
    pupil-to-staff ratios, staff counts, per-pupil spending, salaries, retention, demographics.
  * ISBE Evidence-Based Funding Full Calculation (one new file a year): percent of adequacy, tier, gap.

Both are checked on every run; a file is only downloaded when ISBE posts a newer year.
"""
import io, re, zipfile
import xml.etree.ElementTree as ET

import requests
from common import DATA, UA, get, load, log, num, save, today

ISBE_RC_PAGE = "https://www.isbe.net/pages/illinois-state-report-card-data.aspx"
ISBE_EBF_PAGE = "https://www.isbe.net/Pages/ebfdistribution.aspx"
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

# key, exact column name in the "General" sheet (these were confirmed against the 2026 file) ...
EXACT = [
    ("pte", "Pupil Teacher Ratio - Elementary"),
    ("pth", "Pupil Teacher Ratio - High School"),
    ("pad", "Pupil Admin Ratio"),
    ("pco", "Pupil School Counselor Ratio"),
    ("pnu", "Pupil School Nurse Ratio"),
    ("pps", "Pupil School Psychologist Ratio"),
    ("psw", "Pupil School Social Worker Ratio"),
    ("tfte", "Total Teacher FTE"),
    ("cofte", "School Counselor FTE"),
    ("nufte", "School Nurse FTE"),
    ("psfte", "School Psychologist FTE"),
    ("swfte", "School Social Worker FTE"),
    ("enr", "# Student Enrollment"),
    ("salt", "Teacher Avg Salary"),
    ("sala", "Admin Avg Salary"),
    ("ret", "Teacher Retention Rate"),
    ("cls", "Avg Class Size - All Grades"),
    ("pcs", "Pupil Certified Staff Ratio"),
    ("li", "% Student Enrollment - Low Income"),
    ("el", "% Student Enrollment - EL"),
    ("iep", "% Student Enrollment - IEP"),
    ("nov", "% Novice Teachers"),
    ("oof", "% Out-of-Field Teachers"),
    ("prov", "% Teachers with Short-Term or Provisional License"),
]
# ... and fields found by pattern, because ISBE words these differently from year to year.
# (key, pattern that must match, pattern that must not match). The first matching column wins;
# what was matched is written to data/meta.json so it can be checked.
FUZZY = [
    ("oepp", r"total per.?pupil expenditures? - subtotal|operat\w*.*(expen|spend)\w*.*per (pupil|student)|oepp", r"federal|state ?(and|&|/) ?local|school|site|tuition"),
    ("iepp", r"instruction\w*.*(expen|spend)\w*.*per (pupil|student)", r"federal|state (and|&) local|school|site"),
    ("tabs", r"teacher.*(chronic|absen)", r"student"),
    ("adfte", r"(total )?administrator.*fte|admin.*fte", r"ratio"),
    # ability to pay (Finance sheet)
    ("eav", r"^\$ eav per pupil$", None),
    ("taxr", r"total school tax rate", None),
    ("lptp", r"^% local property taxes$", None),
    ("ebfp", r"^% evidence.based funding$", None),
    ("fedp", r"^% federal funding$", None),
    ("adminp", r"^% general admin", None),
    ("instp", r"^% instruction$", None),
]
LABELS = dict(EXACT)

def _sheets(z):
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    out = []
    for s in wb.iter("{%s}sheet" % NS):
        t = rels.get(s.get(RID), "")
        out.append((s.get("name"), "xl/" + t.lstrip("/").replace("xl/", "", 1)))
    return out

def _shared(z):
    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        for _, el in ET.iterparse(z.open("xl/sharedStrings.xml")):
            if el.tag.endswith("}si"):
                ss.append("".join(t.text or "" for t in el.iter("{%s}t" % NS))); el.clear()
    return ss

def _rows(z, path, ss):
    """Stream a worksheet as dicts {column letter: value}; the sheets are huge, so never load one whole."""
    for _, el in ET.iterparse(z.open(path)):
        if not el.tag.endswith("}row"): continue
        vals = {}
        for c in el.findall("{%s}c" % NS):
            t, v = c.get("t"), c.find("{%s}v" % NS)
            if t == "s" and v is not None: x = ss[int(v.text)]
            elif t == "inlineStr": x = "".join(q.text or "" for q in c.iter("{%s}t" % NS))
            else: x = v.text if v is not None else None
            vals[re.match(r"[A-Z]+", c.get("r")).group(0)] = x
        el.clear()
        yield vals

def pick_columns(headers):
    """headers: {name: column letter} -> ({key: column letter}, {key: header name}, [keys not found])."""
    cols, names, missing = {}, {}, []
    for k, h in EXACT:
        if h in headers: cols[k] = headers[h]; names[k] = h
        else: missing.append(k)
    for k, pat, bad in FUZZY:
        hits = [h for h in headers if re.search(pat, h.lower()) and not (bad and re.search(bad, h.lower()))]
        if hits:
            h = min(hits, key=len)            # the plainest wording, e.g. not "... - Grade 3"
            cols[k] = headers[h]; names[k] = h
        else:
            missing.append(k)
    return cols, names, missing

def read_report_card(xlsx_bytes):
    """-> (rows by RCDTS, state row or None, {key: header}, [missing keys], [all General headers])"""
    z = zipfile.ZipFile(io.BytesIO(xlsx_bytes))
    ss = _shared(z)
    sheets = _sheets(z)
    general = next((p for n, p in sheets if n == "General"), None)
    if not general: raise RuntimeError("Report Card workbook: no 'General' sheet")
    rows, state, hdr, cols, names, missing = {}, None, None, None, None, None
    for vals in _rows(z, general, ss):
        if hdr is None:
            hdr = {(h or "").strip(): k for k, h in vals.items() if h}
            if "RCDTS" not in hdr: raise RuntimeError("Report Card workbook: column 'RCDTS' not found")
            # older files call the row-type column "Type" or "School Type"; if none, tell rows apart by RCDTS
            lcol = next((hdr[h] for h in hdr if h.lower() in ("level", "type", "school type", "entity type", "level type")), None)
            cols, names, missing = pick_columns(hdr)
            cname = next((h for h in hdr if h.lower() in ("district", "district name")), None)
            county = next((h for h in hdr if h.lower() == "county"), None)
            continue
        lvl = (vals.get(lcol) or "").strip() if lcol else ""
        if lvl.lower() in ("dist", "district"): lvl = "District"
        elif lvl.lower() in ("st", "state", "statewide"): lvl = "State"
        if not lcol or lvl not in ("State", "District"):
            rcx = re.sub(r"[^0-9A-Z]", "", (vals.get(hdr["RCDTS"]) or "").upper())
            if not lcol and not rcx: lvl = "State"
            elif not lcol and len(rcx) >= 15 and rcx[-4:] == "0000": lvl = "District"
        rec = {k: num(vals.get(c)) for k, c in cols.items()}
        if lvl == "State":
            state = rec
        elif lvl == "District":
            rc = re.sub(r"[^0-9A-Z]", "", (vals.get(hdr["RCDTS"]) or "").upper())[:13]
            rec["_name"] = (vals.get(hdr[cname]) if cname else "") or ""
            rec["_county"] = (vals.get(hdr[county]) if county else "") or ""
            rows[rc] = rec
    # Spending per pupil is on another sheet in recent files: look for what is still missing on the others.
    allh = sorted(hdr or {})
    want = {k for k, _, _ in FUZZY if k in missing}
    for sname, spath in sheets:
        if spath == general or not want: continue
        it = _rows(z, spath, ss)
        h = next(it, None) or {}
        sh = {(v or "").strip(): k for k, v in h.items() if v}
        allh += [f"[{sname}] {x}" for x in sorted(sh)]
        if "RCDTS" not in sh: continue
        c2, n2, _ = pick_columns(sh)
        c2 = {k: c for k, c in c2.items() if k in want}
        if not c2: continue
        lv = sh.get("Level") or sh.get("Type")
        for vals in it:
            kind = (vals.get(lv) or "").strip() if lv else ""
            rc = re.sub(r"[^0-9A-Z]", "", (vals.get(sh["RCDTS"]) or "").upper())[:13]
            target = state if kind == "State" else rows.get(rc)
            if target is None: continue
            for k, c in c2.items():
                if target.get(k) is None: target[k] = num(vals.get(c))
        for k in c2:
            names[k] = f"{n2[k]} (sheet: {sname})"; want.discard(k); missing.remove(k)
    return rows, state, names, missing, allh

def download_xlsx(url, tries=3, wait=90):
    """ISBE sometimes answers with a web page or an empty body instead of the file (busy or
    rate-limited): read it in pieces, uncompressed, and wait and retry."""
    import time
    browser = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/131.0 Safari/537.36", "Accept": "*/*", "Referer": ISBE_RC_PAGE,
               "Accept-Encoding": "identity"}
    for i in range(tries):
        r = get(url, timeout=600, stream=True, headers=browser)
        try:
            b = b"".join(r.iter_content(1 << 20))
        except Exception as e:                    # connection dropped part way
            b = b""; log(f"  {url}: download interrupted ({e})")
        want = r.headers.get("content-length")
        if b[:2] == b"PK" and (not want or len(b) >= int(want)): return b
        log(f"  {url} did not return a spreadsheet (try {i + 1}: HTTP {r.status_code}, "
            f"{r.headers.get('content-type', '')}, {len(b)} of {want or '?'} bytes: {b[:120]!r}); waiting ...")
        if i + 1 < tries: time.sleep(wait * (i + 1))
    raise RuntimeError(f"{url} did not return a spreadsheet after {tries} tries")

def rc_links(html):
    out = {}
    for m in re.finditer(r'/Documents/((\d{2,4})-(?:RC|Report-Card)-Pub(?:lic)?-Data-Set\.xlsx)', html, re.I):
        y = int(m.group(2)); y = y + 2000 if y < 100 else y
        out[y] = "https://www.isbe.net/Documents/" + m.group(1)
    return out

def update_report_card(meta, dry=False, xlsx_bytes=None, year=None, force=False):
    if xlsx_bytes is None:
        links = rc_links(get(ISBE_RC_PAGE).text)
        if not links: raise RuntimeError("no Report Card Public Data Set link on ISBE's Report Card data page")
        year = max(links)
        old = load("reportcard.json", {})
        if not force and year <= old.get("y", 0) and old.get("full") == 4: return []
        log(f"  downloading {year} Report Card Public Data Set ...")
        if year <= old.get("y", 0):                # same year, re-read only to add new fields: retry tomorrow if ISBE is busy
            try: xlsx_bytes = download_xlsx(links[year], tries=1)
            except Exception as e:
                log(f"  Report Card: re-reading {year} for the staffing fields didn't work yet ({e}); will retry tomorrow"); return []
        else:
            xlsx_bytes = download_xlsx(links[year])
    rows, state, names, missing, headers = read_report_card(xlsx_bytes)
    xw = load("crosswalk.json", {})
    dist = load("districts.json", {})
    keys = [k for k, _ in EXACT] + [k for k, _, _ in FUZZY]
    d, new = {}, []
    for rc, rec in rows.items():
        g = xw.get(rc) or rc                      # districts not in the crosswalk are keyed by their RCDTS
        d[g] = [rec.get(k) for k in keys]
        if g not in dist:
            dist[g] = {"rc": rc, "n": str(rec["_name"]).strip(), "c": str(rec["_county"]).strip().title(),
                       "t": "", "g": "", "e": rec.get("enr")}
            new.append(dist[g]["n"])
        else:
            dist[g]["e"] = rec.get("enr")
    if len(d) < 800: raise RuntimeError(f"Report Card workbook: only {len(d)} district rows; keeping the old data")
    st = [state.get(k) if state else None for k in keys]
    if not dry:
        save("reportcard.json", {"y": year, "full": 4, "k": keys, "d": d, "state": st, "checked": today()})
        save("districts.json", dist)
        (DATA / "rc_columns.txt").write_text("\n".join(headers), encoding="utf-8")
    meta["rc_year"] = year
    meta["rc_columns"] = names
    out = [f"Report Card figures updated to {year} ({len(d)} districts)"]
    if missing:
        out.append("Report Card: no column found for " + ", ".join(missing) +
                   " (see data/rc_columns.txt for every column name in ISBE's file)")
    if new: out.append(f"Report Card: {len(new)} new districts added: " + "; ".join(new[:8]))
    return out

# ----------------------------------------------------------------- EBF
def update_ebf(meta, dry=False, xlsx_bytes=None, fy=None):
    if xlsx_bytes is None:
        html = get(ISBE_EBF_PAGE).text
        found = sorted({int(x) for x in re.findall(r"/Documents/FY(\d\d)-EBF-Full-Calc\.xlsx", html)})
        if not found: raise RuntimeError("no 'FYxx-EBF-Full-Calc.xlsx' link on ISBE's EBF page")
        fy = 2000 + found[-1]
        if fy <= load("ebf.json", {}).get("fy", 0): return []
        xlsx_bytes = get(f"https://www.isbe.net/Documents/FY{found[-1]}-EBF-Full-Calc.xlsx", timeout=300).content
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
    rows = wb["Base Calc"].iter_rows(values_only=True)
    hdr = None
    for r in rows:
        if r and any(isinstance(c, str) and c.strip() == "Adequacy Funding Gap" for c in r):
            hdr = [str(c).strip() if c else "" for c in r]; break
    if not hdr: raise RuntimeError("EBF workbook: header row with 'Adequacy Funding Gap' not found")
    def col(pat):
        for i, h in enumerate(hdr):
            if re.fullmatch(pat, h): return i
        raise RuntimeError(f"EBF workbook: column /{pat}/ not found")
    C = dict(org=col(r"Organization Type"), ase=col(r"Total ASE"), tgt=col(r"Final Adequacy Target.*"),
             res=col(r"Final Resources"), pct=col(r"Final Percent of Adequacy"), gap=col(r"Adequacy Funding Gap"),
             tier=col(r"Tier Assignment"), new=col(r"Calculated New FY ?\d+ Funding.*"))
    xw = load("crosswalk.json", {})
    f = lambda v: float(v) if v not in (None, "") else 0.0
    d = {}
    for r in rows:
        if not r or not r[0] or r[C["org"]] not in ("Unit", "Elementary", "High School"): continue
        rc = str(r[0]).strip().upper()
        g = xw.get(rc) or rc
        d[g] = [round(f(r[C["ase"]]), 2), round(f(r[C["tgt"]])), round(f(r[C["res"]])), round(f(r[C["pct"]]), 4),
                round(f(r[C["gap"]])), int(f(r[C["tier"]])), round(f(r[C["new"]]))]
    if len(d) < 800: raise RuntimeError(f"EBF workbook: only {len(d)} districts; keeping the old data")
    if not dry:
        save("ebf.json", {"fy": fy, "k": ["ase", "target", "resources", "pct", "gap", "tier", "new"], "d": d})
    meta["ebf_fy"] = fy
    return [f"Evidence-Based Funding updated to FY {fy} ({len(d)} districts)"]


# ----------------------------------------------------------------- history (trends)
HIST_KEYS = ["enr", "tfte", "salt", "sala", "pad", "pte", "pth", "oepp", "iepp", "ret", "li", "eav", "taxr"]

def update_history(meta, dry=False, years_back=6):
    """Keep a few figures for every year ISBE still offers, so the site can show trends
    (enrollment vs. teachers, salaries, spending). Each past year is downloaded once."""
    hist = load("rc_history.json", {"k": HIST_KEYS, "y": {}})
    links = rc_links(get(ISBE_RC_PAGE).text)
    if not links: raise RuntimeError("no Report Card Public Data Set links on ISBE's page")
    xw = load("crosswalk.json", {})
    want = [y for y in sorted(links)[-years_back:] if str(y) not in hist["y"]]
    cur = load("reportcard.json", {})
    out = []
    for y in want:
        if y == cur.get("y") and all(k in cur.get("k", []) for k in HIST_KEYS):
            idx = [cur["k"].index(k) for k in HIST_KEYS]
            hist["y"][str(y)] = {g: [r[i] for i in idx] for g, r in cur["d"].items()}
        else:
            log(f"  history: downloading {y} Report Card file ...")
            try:
                rows, _, _, _, _ = read_report_card(download_xlsx(links[y], tries=2, wait=30))
            except Exception as e:                       # one odd old file should not stop the other years
                out.append(f"Trends: {y} Report Card file not read yet, will retry tomorrow ({str(e)[:150]})"); continue
            if len(rows) < 500:
                out.append(f"Trends: skipped {y} Report Card file (only {len(rows)} districts read)"); continue
            hist["y"][str(y)] = {xw.get(rc) or rc: [rec.get(k) for k in HIST_KEYS] for rc, rec in rows.items()}
        out.append(f"Trends: added {y} Report Card figures ({len(hist['y'][str(y)])} districts)")
        if not dry: save("rc_history.json", hist)          # save after each year: a later failure keeps the rest
    hist["k"] = HIST_KEYS
    if not dry: save("rc_history.json", hist)
    meta["history_years"] = sorted(hist["y"])
    return out


# ----------------------------------------------------------------- EBF history (new state money each year)
def _ebf_parse(xlsx_bytes):
    """Read one EBF Full Calculation workbook (any year). Column names have changed over the years,
    so each column is looked up by a loose pattern; only percent of adequacy is required."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
    xw = load("crosswalk.json", {})
    f = lambda v: float(v) if isinstance(v, (int, float)) else num(v)
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        top = []                                     # header cells can be spread over several rows
        for i, r in enumerate(rows):
            if r and r[0] and len(re.sub(r"[^0-9]", "", str(r[0]))) >= 11 and str(r[0]).strip()[:2].isdigit():
                first = r; break
            top.append(r or ())
            if i > 60: first = None; break
        else:
            first = None
        if not first: continue
        w = max(len(r) for r in top + [first])
        hdr = [" ".join(str(r[c]).strip() for r in top if c < len(r) and isinstance(r[c], str) and r[c].strip())
               for c in range(w)]
        hdr = [re.sub(r"\s+", " ", h) for h in hdr]
        if not any(re.search(r"percent of adequacy", h, re.I) for h in hdr): continue
        import itertools
        rows = itertools.chain([first], rows)
        def col(*pats):
            for p in pats:
                for i, h in enumerate(hdr):
                    if h and re.search(p, h, re.I): return i
            return None
        C = dict(pct=col(r"final percent of adequacy", r"percent of adequacy"),
                 tier=col(r"tier assignment", r"^tier$", r"\btier\b"),
                 new=col(r"calculated new fy ?\d+ funding", r"new fy ?\d+ (tier )?funding", r"total new .*funding", r"new funding"),
                 gap=col(r"adequacy funding gap", r"funding gap"),
                 tgt=col(r"final adequacy target", r"adequacy target"),
                 org=col(r"organization type", r"district type"))
        d = {}
        for r in rows:
            if not r or not r[0]: continue
            raw = str(r[0]).strip().upper()
            rc = re.sub(r"[^0-9A-Za-z]", "", raw)
            if len(rc) < 11 or not rc[:2].isdigit(): continue
            if C["org"] is not None and str(r[C["org"]] or "").strip() not in ("Unit", "Elementary", "High School"): continue
            pct = f(r[C["pct"]]) if C["pct"] is not None else None
            if pct is None: continue
            if pct > 5: pct = pct / 100            # some years store 72.4 instead of 0.724
            g = xw.get(raw) or xw.get(rc) or xw.get(rc[:11] + "00") or rc
            v = lambda k: (f(r[C[k]]) if C[k] is not None and C[k] < len(r) else None)
            t = v("tier")
            d[g] = [round(pct, 4), int(t) if t else None,
                    round(v("new")) if v("new") is not None else None,
                    round(v("gap")) if v("gap") is not None else None,
                    round(v("tgt")) if v("tgt") is not None else None]
        pv = sorted(x[0] for x in d.values())
        if len(d) > 700 and 0.2 < pv[len(pv) // 2] < 2:
            return d, hdr
        log(f"  EBF sheet {ws.title}: {len(d)} rows, header {hdr[:12]} - not usable")
    raise RuntimeError("no sheet with a 'Percent of Adequacy' column and district rows")

def update_ebf_hist(meta, dry=False):
    """Percent of adequacy, tier and new state money for every EBF year since FY 2018 (downloaded once each)."""
    H = load("ebf_hist.json", {"k": ["pct", "tier", "new", "gap", "target"], "y": {}, "src": {}})
    if H.get("v") != 3: H = {"k": H["k"], "y": {}, "src": {}, "hdr": {}, "v": 3}     # earlier versions misread columns
    html = ""
    try: html = get(ISBE_EBF_PAGE).text
    except Exception as e: log(f"  EBF page: {e}")
    links = {}
    for m in re.finditer(r'href="([^"]+\.xlsx?)"', html, re.I):
        u = m.group(1)
        fy = re.search(r"FY[ _-]?(?:20)?(\d\d)", u, re.I)
        if fy and re.search(r"calc", u, re.I) and re.search(r"ebf", u, re.I) and not re.search(r"pre|prelim|est", u, re.I):
            links.setdefault(2000 + int(fy.group(1)), []).append(u if u.startswith("http") else "https://www.isbe.net" + (u if u.startswith("/") else "/" + u))
    cur = load("ebf.json", {}).get("fy") or dt_year()
    out = []
    for fy in range(2018, cur + 1):
        if str(fy) in H["y"]: continue
        yy = fy % 100
        cands = links.get(fy, []) + [f"https://www.isbe.net/Documents/FY{yy}-EBF-Full-Calc.xlsx",
                                     f"https://www.isbe.net/Documents/FY{yy}-EBF-Full-Calculation.xlsx",
                                     f"https://www.isbe.net/Documents/FY{fy}-EBF-Full-Calc.xlsx",
                                     f"https://www.isbe.net/Documents/FY-{fy}-EBF-Full-Calc.xlsx"]
        for u in dict.fromkeys(cands):
            try:
                r = requests.get(u, headers=UA, timeout=300)
                if r.status_code != 200 or r.content[:2] != b"PK": continue
                d, hdr = _ebf_parse(r.content)
                H["y"][str(fy)] = d; H["src"][str(fy)] = u; H["hdr"][str(fy)] = [h for h in hdr if h]
                out.append(f"EBF history: FY {fy} added ({len(d)} districts)")
                break
            except Exception as e:
                log(f"  EBF FY{fy} {u}: {e}")
        else:
            log(f"  EBF FY{fy}: no full-calculation workbook found")
    H["links"] = {str(k): v for k, v in links.items()}
    if not dry:
        save("ebf_hist.json", H)
    return out

def dt_year():
    import datetime
    return datetime.date.today().year
