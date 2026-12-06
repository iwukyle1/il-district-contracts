"""Report Card and Evidence-Based Funding figures for every Illinois school district.

  * ISBE Report Card Public Data Set (one new file a year, usually late October/November):
    pupil-to-staff ratios, staff counts, per-pupil spending, salaries, retention, demographics.
  * ISBE Evidence-Based Funding Full Calculation (one new file a year): percent of adequacy, tier, gap.

Both are checked on every run; a file is only downloaded when ISBE posts a newer year.
"""
import io, re, zipfile
import xml.etree.ElementTree as ET

from common import DATA, get, load, log, num, save, today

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
]
# ... and fields found by pattern, because ISBE words these differently from year to year.
# (key, pattern that must match, pattern that must not match). The first matching column wins;
# what was matched is written to data/meta.json so it can be checked.
FUZZY = [
    ("oepp", r"operat\w*.*(expen|spend)\w*.*per (pupil|student)|oepp", r"federal|state (and|&) local|school|site|tuition"),
    ("iepp", r"instruction\w*.*(expen|spend)\w*.*per (pupil|student)", r"federal|state (and|&) local|school|site"),
    ("tabs", r"teacher.*(chronic|absen)", r"student"),
    ("adfte", r"(total )?administrator.*fte|admin.*fte", r"ratio"),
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
            for need in ("RCDTS", "Level"):
                if need not in hdr: raise RuntimeError(f"Report Card workbook: column '{need}' not found")
            cols, names, missing = pick_columns(hdr)
            cname = next((h for h in hdr if h.lower() in ("district", "district name")), None)
            county = next((h for h in hdr if h.lower() == "county"), None)
            continue
        lvl = (vals.get(hdr["Level"]) or "").strip()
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
        if not force and year <= old.get("y", 0) and old.get("full") == 2: return []
        log(f"  downloading {year} Report Card Public Data Set ...")
        xlsx_bytes = get(links[year], timeout=600).content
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
        save("reportcard.json", {"y": year, "full": 2, "k": keys, "d": d, "state": st, "checked": today()})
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
"""Report Card and Evidence-Based Funding figures for every Illinois school district.

  * ISBE Report Card Public Data Set (one new file a year, usually late October/November):
    pupil-to-staff ratios, staff counts, per-pupil spending, salaries, retention, demographics.
  * ISBE Evidence-Based Funding Full Calculation (one new file a year): percent of adequacy, tier, gap.

Both are checked on every run; a file is only downloaded when ISBE posts a newer year.
"""
import io, re, zipfile
import xml.etree.ElementTree as ET

from common import DATA, get, load, log, num, save, today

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
]
# ... and fields found by pattern, because ISBE words these differently from year to year.
# (key, pattern that must match, pattern that must not match). The first matching column wins;
# what was matched is written to data/meta.json so it can be checked.
FUZZY = [
    ("oepp", r"operat\w*.*(expen|spend)\w*.*per (pupil|student)|oepp", r"federal|state (and|&) local|school|site|tuition"),
    ("iepp", r"instruction\w*.*(expen|spend)\w*.*per (pupil|student)", r"federal|state (and|&) local|school|site"),
    ("tabs", r"teacher.*(chronic|absen)", r"student"),
    ("adfte", r"(total )?administrator.*fte|admin.*fte", r"ratio"),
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
            for need in ("RCDTS", "Level"):
                if need not in hdr: raise RuntimeError(f"Report Card workbook: column '{need}' not found")
            cols, names, missing = pick_columns(hdr)
            cname = next((h for h in hdr if h.lower() in ("district", "district name")), None)
            county = next((h for h in hdr if h.lower() == "county"), None)
            continue
        lvl = (vals.get(hdr["Level"]) or "").strip()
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
        if not force and year <= old.get("y", 0) and old.get("full") == 2: return []
        log(f"  downloading {year} Report Card Public Data Set ...")
        xlsx_bytes = get(links[year], timeout=600).content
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
        save("reportcard.json", {"y": year, "full": 2, "k": keys, "d": d, "state": st, "checked": today()})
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
"""Report Card and Evidence-Based Funding figures for every Illinois school district.

  * ISBE Report Card Public Data Set (one new file a year, usually late October/November):
    pupil-to-staff ratios, staff counts, per-pupil spending, salaries, retention, demographics.
  * ISBE Evidence-Based Funding Full Calculation (one new file a year): percent of adequacy, tier, gap.

Both are checked on every run; a file is only downloaded when ISBE posts a newer year.
"""
import io, re, zipfile
import xml.etree.ElementTree as ET

from common import DATA, get, load, log, num, save, today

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
]
# ... and fields found by pattern, because ISBE words these differently from year to year.
# (key, pattern that must match, pattern that must not match). The first matching column wins;
# what was matched is written to data/meta.json so it can be checked.
FUZZY = [
    ("oepp", r"operat\w*.*(expen|spend)\w*.*per (pupil|student)|oepp", r"federal|state (and|&) local|school|site|tuition"),
    ("iepp", r"instruction\w*.*(expen|spend)\w*.*per (pupil|student)", r"federal|state (and|&) local|school|site"),
    ("salt", r"(avg|average).*teacher.*salary|teacher.*salary.*(avg|average)", r"admin|principal|beginning|starting"),
    ("sala", r"(avg|average).*admin\w*.*salary|admin\w*.*salary.*(avg|average)", r"teacher|principal"),
    ("ret", r"teacher retention", r"principal"),
    ("tabs", r"teacher.*(chronic|absen)", r"student"),
    ("pcs", r"pupil.*certified staff.*ratio|student.*certified staff.*ratio", r""),
    ("adfte", r"(total )?administrator.*fte|admin.*fte", r"ratio"),
    ("cls", r"(avg|average) class size.*(all|high school|hs)", r""),
    ("li", r"low[ -]income", r"count|#|number"),
    ("el", r"english learner|\bel\b", r"count|#|number|exit|proficien|growth"),
    ("iep", r"\biep\b|disabilit", r"count|#|number|proficien|growth|discipline|suspen"),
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
            for need in ("RCDTS", "Level"):
                if need not in hdr: raise RuntimeError(f"Report Card workbook: column '{need}' not found")
            cols, names, missing = pick_columns(hdr)
            cname = next((h for h in hdr if h.lower() in ("district", "district name")), None)
            county = next((h for h in hdr if h.lower() == "county"), None)
            continue
        lvl = (vals.get(hdr["Level"]) or "").strip()
        rec = {k: num(vals.get(c)) for k, c in cols.items()}
        if lvl == "State":
            state = rec
        elif lvl == "District":
            rc = re.sub(r"[^0-9A-Z]", "", (vals.get(hdr["RCDTS"]) or "").upper())[:13]
            rec["_name"] = (vals.get(hdr[cname]) if cname else "") or ""
            rec["_county"] = (vals.get(hdr[county]) if county else "") or ""
            rows[rc] = rec
    return rows, state, names, missing, sorted(hdr or {})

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
        if not force and year <= old.get("y", 0) and old.get("full"): return []
        log(f"  downloading {year} Report Card Public Data Set ...")
        xlsx_bytes = get(links[year], timeout=600).content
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
        save("reportcard.json", {"y": year, "full": True, "k": keys, "d": d, "state": st, "checked": today()})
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
