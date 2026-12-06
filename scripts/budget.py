#!/usr/bin/env python3
"""Budgeted vs. actual results, from ISBE's two "Results of Operations (Operational Funds)" reports.

  Budgets-Deficit-Spending.pdf  - what each district's adopted budget projected (Education, O&M, Transportation,
                                  Working Cash funds), for districts that budgeted a deficit
  AFR-Deficit-Spending.pdf      - what actually happened that year, from the audited Annual Financial Report

ISBE replaces each PDF once a year, so past years come from copies kept by the Internet Archive's Wayback Machine,
and every new version ISBE posts is kept here from now on. Writes data/budget.json:
  {"b": {fy: {district: [edu, om, transp, wc, total]}}, "a": {fy: {...}}, "deficit_only": {"b": [...], "a": [...]}}
"""
import io, re

from common import get, load, log, save

PDFS = {"b": "https://www.isbe.net/Documents/Budgets-Deficit-Spending.pdf",
        "a": "https://www.isbe.net/Documents/AFR-Deficit-Spending.pdf"}
CDX = "https://web.archive.org/cdx/search/cdx?url={u}&output=json&filter=statuscode:200&collapse=digest"
NUM = r"\(?-?[\d,]+\)?"

def money(s):
    neg = s.startswith("(") or s.startswith("-")
    v = int(re.sub(r"[^\d]", "", s) or 0)
    return -v if neg else v

def parse(pdf_bytes):
    """-> (fiscal year, kind 'b'|'a', {rcdt: [edu, om, transp, wc, total]})"""
    from pypdf import PdfReader
    text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
    m = re.search(r"FY\s?(\d\d)\s+(Budget|AFR)", text, re.I)
    if m:
        fy, kind = 2000 + int(m.group(1)), "b" if m.group(2).lower() == "budget" else "a"
    else:
        m = re.search(r"(20\d\d)\s+(Budget Data|Annual Financial Report)", text, re.I)
        if not m: raise RuntimeError("Results of Operations report: no year found")
        fy, kind = int(m.group(1)), "b" if "budget" in m.group(2).lower() else "a"
    rows = {}
    flat = re.sub(r"\s+", " ", text)
    ids = list(re.finditer(r"(?<!\d)(\d{11})(?!\d)", flat))
    for i, m in enumerate(ids):                            # a row runs from one district code to the next
        seg = flat[m.end(): ids[i + 1].start() if i + 1 < len(ids) else len(flat)]
        toks = seg.split()
        nums = []
        while toks and re.fullmatch(NUM, toks[-1]) and len(nums) < 5:
            nums.insert(0, toks.pop())
        if len(nums) < 5:                                  # page footer/header text after the row: drop words and retry
            toks2 = seg.split()
            # find 5 consecutive numbers whose first four add up to the fifth
            for k in range(len(toks2) - 4):
                cand = toks2[k:k + 5]
                if all(re.fullmatch(NUM, c) for c in cand):
                    v = [money(c) for c in cand]
                    if abs(sum(v[:4]) - v[4]) <= 5: rows[m.group(1)] = v; break
            continue
        vals = [money(x) for x in nums]
        if abs(sum(vals[:4]) - vals[4]) > 5: continue      # the four funds must add up to the total
        rows[m.group(1)] = vals
    if len(rows) < 100: raise RuntimeError(f"Results of Operations FY{fy}: only {len(rows)} districts read")
    return fy, kind, rows

def wayback(url):
    """Every distinct archived copy of a PDF: [(timestamp, bytes)]."""
    try:
        r = get(CDX.format(u=url.replace("https://", "")), timeout=90)
        snaps = r.json()[1:]
    except Exception as e:
        log(f"  Wayback list for {url}: {e}"); return []
    out = []
    for s in snaps:
        ts = s[1]
        try:
            b = get(f"https://web.archive.org/web/{ts}id_/{url}", timeout=180).content
            if b[:4] == b"%PDF": out.append((ts, b))
        except Exception as e:
            log(f"  Wayback {ts}: {e}")
    return out

def update_budget(meta, dry=False):
    old = load("budget.json", {"b": {}, "a": {}, "deficit_only": {"b": [], "a": []}, "seen": {}})
    xw = load("crosswalk.json", {})
    data = {"b": dict(old.get("b", {})), "a": dict(old.get("a", {}))}
    seen = dict(old.get("seen", {}))
    copies, hist = [], {k: old.get("hist_" + k, False) for k in PDFS}
    for k, url in PDFS.items():
        try:
            copies.append((url, get(url, timeout=180).content))
        except Exception as e:
            log(f"  {url}: {e}")
        if not hist[k]:                                # first run: past years from the Wayback Machine
            past = wayback(url)
            copies += [(url, b) for _, b in past]
            hist[k] = bool(past)
    msgs, added = [], []
    for url, b in copies:
        if b[:4] != b"%PDF": continue
        try:
            fy, kind, rows = parse(b)
        except Exception as e:
            log(f"  {url}: {e}"); continue
        d = {}
        for rcdt, vals in rows.items():
            g = xw.get(rcdt + "00") or xw.get(rcdt[:11] + "00")
            if g: d[g] = vals
        key = str(fy)
        if key not in data[kind] or len(d) > len(data[kind][key]):
            if key not in data[kind]: added.append(f"{'budget' if kind == 'b' else 'actual (AFR)'} FY{fy}")
            data[kind][key] = d
    if not data["b"] and not data["a"]:
        raise RuntimeError("could not read ISBE's Results of Operations reports")
    # A report that lists only deficits: every total in it is negative.
    dfo = {k: sorted(fy for fy, d in data[k].items() if d and all(v[4] < 0 for v in d.values())) for k in data}
    if added: msgs.append("Budget vs. actual: added " + ", ".join(sorted(added)))
    if not dry:
        save("budget.json", {"b": data["b"], "a": data["a"], "deficit_only": dfo,
                             "hist_b": hist["b"], "hist_a": hist["a"], "src": PDFS})
    return msgs
