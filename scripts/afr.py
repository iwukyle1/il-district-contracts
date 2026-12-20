"""afr  Each district's audited Annual Financial Report (ISBE Form 50-35), found on the district's own website.

The weekly contracts job finds and saves the text of every Annual Financial Report (AFR) and audit a district posts
(kind "afr"). This job reads the figures that matter at the bargaining table from the standard ISBE AFR pages:

  Financial Profile Information (page 3)   tax rates, EAV, results of operations, fund balance, debt, PTELL
  Estimated Financial Profile (page 4)     reserves ratio, spending ratio, days of cash, cash on hand, score
  Revenues / expenditures (pages 7-8, 16)  Education Fund money by source; Education Fund salaries, benefits, budget
  PCTC-OEPP (pages 37-39)                  operating expense per pupil, per capita tuition charge, attendance

Audits in another layout (an ACFR, or a scanned AFR) are linked but their figures aren't read.

data/afr.json: {"made": date, "d": {district id: {"u", "t", "on", "fy", "ok", ...figures, "h": {fy: summary}}}}
"""
import datetime as dt, re

from common import load, save
from salary import read_text

NUM = r"\(?-?\$?\s?\d{1,3}(?:,\d{3})*(?:\.\d+)?\)?"

def num(s):
    if s is None: return None
    s = s.strip()
    neg = s.startswith("(") or s.startswith("-")
    s = re.sub(r"[^\d.]", "", s)
    if not s or s == ".": return None
    v = float(s)
    return -v if neg else v

def nums(line):
    return [num(m) for m in re.findall(NUM, line)]

def first(rx, t, flags=0):
    m = re.search(rx, t, flags)
    return m

def fiscal_year(t):
    for rx in (r"SD/JA\s?(\d\d)\b", r"STATEMENT OF POSITION AS OF JUNE 30,\s*(20\d\d)", r"COMPUTATIONS \(20\d\d - (20\d\d)\)", r"year ended\s+June 30,?\s*(20\d\d)",
               r"June 30,\s*(20\d\d)"):
        m = re.search(rx, t[:60000], re.I)
        if m:
            y = int(m.group(1))
            return 2000 + y if y < 100 else y
    return None

def parse(t):
    """-> dict of figures read from an ISBE-format AFR (empty if the text isn't one)."""
    out = {}
    if not re.search(r"ESTIMATED FINANCIAL PROFILE|FINANCIAL PROFILE INFORMATION|Results of Operations", t[:200000], re.I):
        return out
    out["fy"] = fiscal_year(t)
    # ---- page 3: Financial Profile Information
    m = first(r"Tax Year\s*(20\d\d)\s*Equalized Assessed Valuation \(EAV\):?\s*(" + NUM + ")", t)
    if m: out["ty"], out["eav"] = int(m.group(1)), num(m.group(2))
    m = first(r"Rate\(s\):\s*([\d.]+)\s*\+\s*([\d.]+)\s*\+\s*([\d.]+)\s*=\s*([\d.]+)\s*([\d.]+)?", t)
    if m:
        r = [round(float(x) * 100, 4) if x else None for x in m.groups()]     # .0150 -> $1.50 per $100 of EAV
        out["rate"] = {"ed": r[0], "om": r[1], "tr": r[2], "tot": r[3], "wc": r[4]}
    m = first(r"Results of Operations.{0,200}?Fund Balance\s*\n\s*(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + ")", t, re.S)
    if m:
        rev, exp, net, fb = (num(x) for x in m.groups())
        if rev and exp and abs(rev - exp - net) <= max(5, abs(net) * .001 + 5):
            out.update(rev=rev, exp=exp, net=net, fb=fb)
    out["ptell"] = bool(re.search(r"(?m)^\s*X\s*21\.\s*Check this box if the district is subject to the Property Tax Extension", t, re.I))
    m = first(r"Long-Term Debt \(Principal only\).{0,80}?Outstanding:[.…\s]*511\s+(" + NUM + ")", t, re.S)
    if m: out["ltd"] = num(m.group(1))
    m = first(r"6\.9% for elementary and high school districts\.\s*(" + NUM + r")\s*$", t, re.M)
    if m: out["ltdmax"] = num(m.group(1))
    # ---- page 4: Estimated Financial Profile Summary
    m = first(r"Total Sum of Fund Balance[^\n]*?(" + NUM + r")\s+(\d?\.\d+)\s+Weight", t)
    if m: out["fbr"] = float(m.group(2))
    m = first(r"Total Sum of Direct Expenditures[^\n]*?Funds 10, 20 & 40\s+(" + NUM + r")\s+(\d?\.\d+)", t)
    if m: out["err"] = float(m.group(2))
    m = first(r"Funds 10, 20,? 40 & 70\s+(" + NUM + r")\s+([\d.]+)\s+Weight", t)
    if m: out["cash"], out["dcoh"] = num(m.group(1)), float(m.group(2))
    m = first(r"Total Profile Score:\s*([\d.]+)", t)
    if m: out["score"] = float(m.group(1))
    m = first(r"Estimated (20\d\d) Financial Profile Designation:\s*([A-Z ]+)", t)
    if m: out["desig"], out["sy"] = m.group(2).strip().title(), int(m.group(1))
    # ---- pages 7-8: Education Fund (the first column) by source
    for k, rx in (("loc", r"(?m)^LOCAL SOURCES 1000\s+(" + NUM + ")"), ("st", r"(?m)^STATE SOURCES 3000\s+(" + NUM + ")"),
                  ("fed", r"(?m)^FEDERAL SOURCES 4000\s+(" + NUM + ")"),
                  ("edrev", r"(?m)^Total Direct Receipts/Revenues\s+(" + NUM + ")"),
                  ("edexp", r"(?m)^Total Direct Disbursements/Expenditures\s+(" + NUM + ")")):
        m = first(rx, t)
        if m: out[k] = num(m.group(1))
    # ---- page 16: Education Fund spending by object, and its budget
    m = first(r"Total Direct Disbursements/Expenditures \(without Student Activity Funds\s*\n?\s*1999\)\s*([^\n]+)", t)
    if m:
        v = nums(m.group(1))
        if len(v) >= 9 and v[8] and abs(sum(x or 0 for x in v[:8]) - v[8]) <= 10:
            out.update(sal=v[0], ben=v[1], ps=v[2], edexp2=v[8])
            if len(v) >= 10 and v[9]: out["edbud"] = v[9]
    # ---- page 5: fund balance in every fund (reserved + unreserved), including money parked outside the Education Fund
    FUNDS = ("ed", "om", "ds", "tr", "imrf", "cp", "wc", "tort", "fps")
    bal = None
    for lab in (r"Reserved Fund Balance District with Student Activity Funds 714", r"Reserved Fund Balance 714"):
        mr = first(r"(?m)^" + lab + r"\s+([^\n]+)", t)
        mu = first(r"(?m)^" + lab.replace("Reserved", "Unreserved").replace("714", "730") + r"\s+([^\n]+)", t)
        if mr and mu:
            r_, u_ = nums(mr.group(1)), nums(mu.group(1))
            if len(r_) == 9 and len(u_) == 9:
                bal = [(x or 0) + (y or 0) for x, y in zip(r_, u_)]; break
    if bal: out["fbf"] = dict(zip(FUNDS, bal))
    # ---- large payments to outside vendors (the AFR's itemized list, by account code fund.function.object)
    ven = {}
    for m in re.finditer(r"(?m)^([A-Za-z&/,.' -]{3,80}?)\s+(\d{2})[.-](\d{4})[.-](\d{3})\s+(.+?)\s+(" + NUM + r")(?:\s+" + NUM + r"){0,2}\s*$", t):
        name, amt = m.group(5).strip(" .,"), num(m.group(6))
        if not amt or amt < 25000 or not re.search(r"[A-Za-z]", name) or name.lower() == "company name": continue
        k = (name.upper(), m.group(4))
        if k not in ven: ven[k] = [name, m.group(2) + "." + m.group(3) + "." + m.group(4), m.group(1).strip(), 0]
        ven[k][3] += amt
    if ven: out["ven"] = sorted(ven.values(), key=lambda x: -x[3])[:40]
    # ---- pages 37-39: per pupil
    m = first(r"Estimated OEPP[^\n]*?\$\s*(" + NUM + ")", t)
    if m: out["oepp"] = num(m.group(1))
    m = first(r"Total Estimated PCTC[^\n]*?\$\s*(" + NUM + ")", t)
    if m: out["pctc"] = num(m.group(1))
    m = first(r"9 Month ADA from Average Daily Attendance[^\n]*?(\d{1,3}(?:,\d{3})*\.\d+)", t)
    if m: out["ada"] = num(m.group(1))
    found = [k for k in ("rev", "fb", "score", "edrev", "sal", "oepp") if out.get(k) is not None]
    out["ok"] = len(found) >= 2
    return {k: v for k, v in out.items() if v is not None}

SUMMARY = ("rev", "exp", "net", "fb", "fbr", "dcoh", "score", "edrev", "edexp", "edbud", "sal", "ben", "ps", "oepp", "eav", "rate", "fbf")

def update_afr(meta, dry=False):
    con = load("contracts.json", {"d": {}})["d"]
    res, n_ok = {}, 0
    for g, c in con.items():
        docs = [d for d in c.get("docs", []) if d.get("k") == "afr"]
        if not docs: continue
        parsed = []
        for d in docs:
            t = read_text(d["h"]) if d.get("txt") and d.get("h") else ""
            p = parse(t) if t else {}
            fy = p.get("fy") or (fiscal_year(t) if t else None) or (d.get("y") or [None, None])[1]
            acfr = bool(t and re.search(r"COMPREHENSIVE FINANCIAL REPORT", t[:20000], re.I))
            parsed.append((d, p, fy, acfr))
        # newest year first; within a year an ISBE-format AFR beats an ACFR or audit; posted beats no-longer-linked
        parsed.sort(key=lambda x: (-(x[2] or 0), not x[1].get("ok"), x[3], bool(x[0].get("gone"))))
        d, p, fy, acfr = parsed[0]
        kind = "Annual Financial Report" if p.get("ok") else "Annual Comprehensive Financial Report" if acfr else "Audit / financial report"
        rec = {"u": d["u"], "t": f"FY {fy} {kind}" if fy else kind, "on": d.get("on", ""), "fy": fy}
        if p.get("ok"):
            rec.update({k: v for k, v in p.items() if k not in ("fy", "ok")}); rec["ok"] = True; n_ok += 1
        hist = {}
        for dd, pp, yy, _ in parsed:
            if yy and pp.get("ok") and str(yy) not in hist:
                hist[str(yy)] = dict({k: pp[k] for k in SUMMARY if k in pp}, u=dd["u"])
        if hist: rec["h"] = dict(sorted(hist.items())[-6:])
        links = []
        for dd, pp, yy, ac in parsed:
            if dd.get("gone") or dd["u"] == rec["u"]: continue
            links.append({"u": dd["u"], "fy": yy, "k": "AFR" if pp.get("ok") else "ACFR" if ac else "Audit"})
        if links: rec["more"] = links[:8]
        res[g] = rec
    if not dry: save("afr.json", {"made": dt.date.today().isoformat(), "d": res})
    meta["afr_found"] = len(res)
    return [f"Annual Financial Reports: {len(res)} districts post one; figures read from {n_ok}"]
