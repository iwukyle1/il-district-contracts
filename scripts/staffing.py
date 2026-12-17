#!/usr/bin/env python3
"""Unfilled positions: ISBE's annual Unfilled Positions Public Data Set (counted each Oct. 1).

Writes data/unfilled.json: for each district, unfilled teacher, paraprofessional, administrator and
school-support positions (FTE), and the teacher vacancy rate when ISBE gives one.
ISBE's column names change from year to year, so columns are matched by pattern and what was matched is
written to data/meta.json ("unfilled_columns") so it can be checked.
"""
import datetime as dt, re, zipfile, io
from collections import defaultdict

from common import load, log, num, save
from reportcard import _rows, _shared, _sheets, download_xlsx

URL = "https://www.isbe.net/Documents/Unfilled-Positions-{y}-Data-Set.xlsx"
URL2 = "https://www.isbe.net/_layouts/Download.aspx?SourceUrl=/Documents/Unfilled-Positions-{y}-Data-Set.xlsx"
CATS = [("t", r"teach"), ("p", r"para"), ("a", r"admin|principal|superintend"), ("s", r"support|counsel|nurse|psycholog|social work|speech")]

SPED = re.compile(r"special ed|sped|\bLBS|learning behavior|cross.?categor|self.?contained|deaf|blind|visually impaired|hearing impaired|early childhood special|ECSE|severe|emotional disab", re.I)

def cat_of(s):
    s = (s or "").lower()
    if re.search(r"total|all", s) and not re.search(r"teach|para|admin|support", s): return None
    for k, rx in CATS:
        if re.search(rx, s): return k
    return None

def read(xlsx):
    z = zipfile.ZipFile(io.BytesIO(xlsx))
    ss = _shared(z)
    best = None
    for sname, path in _sheets(z):
        it = _rows(z, path, ss)
        hdr = None
        for k in range(12):                                  # the header row may sit under a title
            vals = next(it, None)
            if vals is None: break
            hs = {re.sub(r"\s+", " ", str(v or "")).strip(): c for c, v in vals.items() if v}
            if any(re.search(r"rcdts?|rcdt|region.?county", h, re.I) for h in hs): hdr = hs; break
        if not hdr: continue
        idc = next(c for h, c in hdr.items() if re.search(r"rcdts?|rcdt|region.?county", h, re.I))
        catc = next((c for h, c in hdr.items() if re.search(r"categor|position (type|group)|^position$|staff (type|group)", h, re.I)), None)
        fte = next((c for h, c in hdr.items() if re.search(r"unfilled.*(fte|positions?|count|total)|^unfilled$|(fte|number).*unfilled", h, re.I)), None)
        rate = next((c for h, c in hdr.items() if re.search(r"vacancy ?rate", h, re.I) and re.search(r"teach", h, re.I)), None) \
            or next((c for h, c in hdr.items() if re.search(r"vacancy rate", h, re.I)), None)
        filled = next((c for h, c in hdr.items() if re.search(r"(?<!un)filled.*fte", h, re.I)), None)
        posc = next((c for h, c in hdr.items() if re.search(r"position ?code ?desc|position ?desc|position ?title", h, re.I)), None)
        locc = [c for h, c in hdr.items() if re.search(r"working ?loc", h, re.I)]   # "All Schools and Entities" rows are district subtotals
        wide = {k: c for h, c in hdr.items() if re.search(r"unfilled|vacan", h, re.I) and not re.search(r"rate", h, re.I)
                for k in [cat_of(h)] if k}
        d = defaultdict(lambda: {"t": 0.0, "p": 0.0, "a": 0.0, "s": 0.0})
        n = 0
        for vals in it:
            if any(re.match(r"\s*all schools", str(vals.get(c) or ""), re.I) for c in locc): continue   # skip subtotals (counted twice otherwise)
            rc = re.sub(r"[^0-9A-Z]", "", str(vals.get(idc) or "").upper())
            if rc.isdigit() and len(rc) == 14: rc = "0" + rc     # stored as a number: the leading zero was lost
            if len(rc) < 11: continue
            rc = (rc + "00")[:13] if len(rc) < 13 else rc[:13]
            if catc and fte:                                 # long format: one row per position type
                k = cat_of(str(vals.get(catc) or ""))
                v = num(vals.get(fte))
                if k and v: d[rc][k] += v; n += 1
                if k == "t" and v and posc and SPED.search(str(vals.get(posc) or "")): d[rc]["sp"] = round(d[rc].get("sp", 0.0) + v, 2)   # special education teachers
                f = num(vals.get(filled)) if filled else None
                if k and f: d[rc]["f" + k] = d[rc].get("f" + k, 0.0) + f
            elif wide:
                for k, c in wide.items():
                    v = num(vals.get(c))
                    if v: d[rc][k] += v; n += 1
                if not wide and fte:
                    v = num(vals.get(fte));
                    if v: d[rc]["t"] += v; n += 1
            if rate:
                r = num(vals.get(rate))
                if r is not None: d[rc]["r"] = r if r > 1 else round(r * 100, 2)
        for v in d.values():                                 # teacher vacancy rate: unfilled / (unfilled + filled)
            ft = v.pop("ft", 0.0)
            for k in ("fp", "fa", "fs"): v.pop(k, None)
            if "r" not in v and ft + v["t"] > 0: v["r"] = round(100 * v["t"] / (ft + v["t"]), 1)
        if n and (best is None or n > best[0]):
            best = (n, dict(d), {"sheet": sname, "id": idc, "category": catc, "fte": fte, "rate": rate, "wide": wide, "position": posc,
                                 "headers": list(hdr)})
    if not best: raise RuntimeError("Unfilled Positions workbook: no sheet with district ids and unfilled counts")
    return best[1], best[2]

def update_unfilled(meta, dry=False):
    old = load("unfilled.json", {})
    y0 = dt.date.today().year + 1
    for y in range(y0, y0 - 4, -1):
        if y < old.get("y", 0): break
        if y == old.get("y") and old.get("d") and old.get("v") == 5: return []   # v4 added special education ("sp"); v5 drops the double-counted subtotal rows
        b = None
        for u in (URL, URL2):
            try: b = download_xlsx(u.format(y=y), tries=2, wait=20); break
            except Exception as e: log(f"  unfilled {y}: {e}")
        if b is None: continue
        rows, cols = read(b)
        xw = load("crosswalk.json", {})
        d = {}
        for rc, v in rows.items():
            g = xw.get(rc) or xw.get(rc[:11] + "26") or rc
            d[g] = {k: (round(x, 1) if isinstance(x, float) else x) for k, x in v.items()}
        if len(d) < 300: raise RuntimeError(f"Unfilled Positions {y}: only {len(d)} districts read; keeping the old data")
        meta["unfilled_columns"] = cols
        meta["unfilled_columns"]["filled"] = bool(any("r" in v for v in rows.values()))
        if not dry: save("unfilled.json", {"v": 5, "y": y, "sy": f"{y-1}-{str(y)[2:]}", "src": URL.format(y=y), "d": d})
        return [f"Unfilled positions updated to ISBE's {y} data set ({len(d)} districts)"]
    log("  Unfilled Positions: no data set could be downloaded yet (ISBE busy?); will retry tomorrow")
    return []
