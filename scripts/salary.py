#!/usr/bin/env python3
"""Teacher salary schedules and inflation.

salary  Reads the text of each district's posted teachers' contract (data/text, saved by the contracts job)
        and pulls out the salary schedule grid: BA start, MA start, MA top, top of schedule, steps to the top.
        Corrections or districts whose schedule can't be read go in data/salary_manual.csv.
cpi     Consumer Price Index (CPI-U, all items, not seasonally adjusted) for the Chicago area and the US,
        from the Bureau of Labor Statistics (via FRED's free CSV, BLS's API as a backup).

Both write small JSON files the site reads: data/salary.json and data/cpi.json.
"""
import csv, datetime as dt, gzip, io, json, re, statistics
from pathlib import Path

import requests

from common import DATA, load, save

MONEY = re.compile(r"(?<![\d.,])\$?\s?(\d{2,3}),(\d{3})(?:\.\d{2})?(?![\d,])|(?<![\d.,$])\$?\s?(\d{5,6})(?:\.\d{2})?(?![\d,])")
YEAR = re.compile(r"\b(20[1-3]\d)\s*[-–/]\s*(20)?([1-3]\d)\b")
LANE_TOK = re.compile(r"(?<![\w])(B\.?\s?A\.?|B\.?\s?S\.?|Bachelor'?s?|M\.?\s?A\.?|M\.?\s?S\.?|Master'?s?|Ph\.?\s?D\.?|Ed\.?\s?D\.?|Doctorate|CAS|Ed\.?\s?S\.?|Lane\s*[A-Z0-9]+|B|M|D)"
                      r"(\s*\+\s*\d{1,3})?(?![\w])", re.I)

def money_vals(line):
    out = []
    for m in MONEY.finditer(line):
        v = int(m.group(1) + m.group(2)) if m.group(1) else int(m.group(3))
        out.append(v)
    return out

def canon(tok, plus):
    t = re.sub(r"[\s.']", "", tok).upper()
    t = {"BACHELORS": "BA", "BACHELOR": "BA", "BS": "BA", "B": "BA", "MASTERS": "MA", "MASTER": "MA", "MS": "MA", "M": "MA", "D": "PHD"}.get(t, t)
    p = re.sub(r"\s", "", plus) if plus else ""
    return t + ("" if p == "+0" else p)

def lane_header(line):
    """['BA','BA+15','MA',...] when a line looks like the column headings of a salary grid."""
    if money_vals(line): return None
    ms = list(LANE_TOK.finditer(line))
    short = sum(1 for m in ms if len(m.group(1)) == 1)
    if short and not (re.search(r"\bstep|\blane", line, re.I) or len(ms) >= 3): return None
    toks = [canon(m.group(1), m.group(2)) for m in ms]
    if len(toks) < 2 or len(line) > 160: return None
    rest = LANE_TOK.sub(" ", line)
    rest = re.sub(r"\b(steps?|salary|lanes?|schedule|new|years?|or|and|level|column|degree|\d+(st|nd|rd|th)?)\b|20\d\d", " ", rest, flags=re.I)
    if len(re.findall(r"[A-Za-z]", rest)) > 0.6 * len(re.findall(r"[A-Za-z]", line)): return None   # a sentence, not headings
    if not any(t.startswith(("BA", "MA")) for t in toks): return None
    return toks

def school_year(lines, i, default=None):
    for k in range(i, max(-1, i - 8), -1):
        f = re.search(r"\bFY\s?'?(20)?(\d\d)\b", lines[k], re.I)
        if f: return 2000 + int(f.group(2)) - 1
        m = YEAR.search(lines[k])
        if m:
            a = int(m.group(1)); b = int((m.group(2) or "20") + m.group(3))
            if b == a + 1: return a
    return default

def row_vals(line):
    return [v for v in money_vals(line) if 20000 <= v <= 250000]

def grids(text):
    """Every salary grid in a contract: [{yr, lanes, rows:[[v per lane or None]]}]"""
    lines = text.replace("\f", "\n").splitlines()
    out, i = [], 0
    while i < len(lines):
        lanes = lane_header(lines[i])
        if not lanes: i += 1; continue
        j = i + 1
        while j < len(lines) and j < i + 4 and not row_vals(lines[j]):     # headings that wrap onto more lines
            more = [canon(m.group(1), m.group(2)) for m in LANE_TOK.finditer(lines[j])]
            if more and lanes and re.match(r"\s*or\b", lines[j], re.I): lanes[-1] = more.pop(0)   # "B+32 / or M": one column
            lanes += more; j += 1
        cand = [len(row_vals(l)) for l in lines[j:j + 14] if len(row_vals(l)) >= 2]
        if not cand: i += 1; continue
        n = max(set(cand), key=cand.count)
        if abs(n - len(lanes)) > 2 and n < len(lanes) // 2 + 1: i += 1; continue
        if len(lanes) != n:                                # headings usually start at the BA column
            lanes = (lanes + ["X%d" % k for k in range(n)])[:n]
        rows, miss = [], 0
        while j < len(lines) and miss < 4 and len(rows) < 60:
            vals = row_vals(lines[j])
            if rows and lane_header(lines[j]): break
            if rows and len(vals) == n and rows[-1][0] and vals[0] < rows[-1][0] * 0.9: break   # next year's grid
            if len(vals) == n or (rows and n // 2 <= len(vals) < n):
                rows.append([None] * (n - len(vals)) + vals); miss = 0      # short rows: the left lanes have topped out
            elif len(vals) > n and len(vals) <= n + 2:
                rows.append(vals[-n:]); miss = 0
            else:
                miss += 1
            j += 1
        if len(rows) >= 5:
            out.append({"yr": school_year(lines, i), "lanes": lanes, "rows": rows, "line": i})
            i = j
        else:
            i += 1
    return out

def summarize(g):
    lanes, rows = g["lanes"], g["rows"]
    col = lambda k: [r[k] for r in rows if r[k] is not None]
    ba = next((k for k, l in enumerate(lanes) if l == "BA"), next((k for k, l in enumerate(lanes) if l.startswith("BA")), None))
    ma = next((k for k, l in enumerate(lanes) if l == "MA"), next((k for k, l in enumerate(lanes) if l.startswith("MA")), None))
    first = rows[0]
    s = {"yr": g["yr"], "lanes": len(lanes), "steps": len(rows),
         "ba1": first[ba] if ba is not None else None,
         "ma1": first[ma] if ma is not None else None,
         "bamax": max(col(ba)) if ba is not None and col(ba) else None,
         "mamax": max(col(ma)) if ma is not None and col(ma) else None,
         "top": max(v for r in rows for v in r if v is not None)}
    s["ok"] = good(s, rows)
    return s

def good(s, rows):
    """Sanity checks: a real teacher grid starts at a plausible salary and rises down and across."""
    b = s["ba1"] or s["ma1"]
    if not b or not 28000 <= b <= 95000: return False
    if s["ma1"] and s["ba1"] and s["ma1"] < s["ba1"]: return False
    if s["top"] < b * 1.08: return False
    firsts = [next(v for v in r if v is not None) for r in rows if any(v is not None for v in r)]
    ups = sum(1 for a, c in zip(firsts, firsts[1:]) if c >= a)
    return ups >= 0.7 * (len(firsts) - 1)

def read_text(h):
    p = DATA / "text" / f"{h[:16]}.txt.gz"
    return gzip.open(p, "rt", encoding="utf8").read() if p.exists() else ""

def load_manual():
    p = DATA / "salary_manual.csv"
    out = {}
    if not p.exists(): return out
    for r in csv.DictReader(l for l in p.open(encoding="utf8") if l.strip() and not l.startswith("#")):
        try:
            g = r["district"].strip(); y = int(r["school_year_start"])
            s = {"yr": y, "ok": True, "manual": True, "src": r.get("source", "").strip()}
            for k in ("ba1", "ma1", "bamax", "mamax", "top", "steps"):
                v = (r.get(k) or "").replace("$", "").replace(",", "").strip()
                s[k] = int(float(v)) if v else None
            out.setdefault(g, []).append(s)
        except Exception:
            continue
    return out

def update_salary(meta, dry=False):
    con = load("contracts.json", {"d": {}})["d"]
    now = dt.date.today(); cur_sy = now.year if now.month >= 7 else now.year - 1
    old = load("salary.json", {"d": {}}).get("d", {})
    manual = load_manual()
    res, msgs = {}, []
    for g, c in con.items():
        docs = [d for d in c.get("docs", []) if d.get("k") == "cba" and d.get("unit") == "Teachers" and not d.get("gone") and d.get("txt") and d.get("h")]
        docs.sort(key=lambda d: -((d.get("y") or [0, 0])[1] or 0))
        for d in docs:
            t = read_text(d["h"])
            if not t: continue
            gs = grids(t)
            for k, x in enumerate(gs):                     # garbled headings: borrow an earlier grid's of the same width
                if "BA" not in x["lanes"]:
                    prev = next((p for p in reversed(gs[:k]) if "BA" in p["lanes"] and len(p["lanes"]) == len(x["lanes"])), None)
                    if prev: x["lanes"] = prev["lanes"]
            sch = [summarize(x) for x in gs]
            sch = [s for s in sch if s["ok"]]
            if not sch: continue
            yrs = (d.get("y") or [None, None])
            for k, s in enumerate(sch):                    # unlabeled grids: assume contract years in order
                if s["yr"] is None and yrs[0]: s["yr"] = yrs[0] + k
            by = {}
            for s in sch:                                  # keep the first (main) grid for each school year
                if s["yr"] and s["yr"] not in by: by[s["yr"]] = s
            if not by: by = {0: sch[0]}
            res[g] = {"u": d["u"], "t": d.get("t", ""), "src": "auto",
                      "s": [{k: v for k, v in s.items() if k != "ok"} for _, s in sorted(by.items())]}
            break
    for g, ss in manual.items():
        res[g] = {"u": ss[0].get("src", ""), "t": "Entered by hand (data/salary_manual.csv)", "src": "manual",
                  "s": [{k: v for k, v in s.items() if k not in ("ok", "manual", "src")} for s in sorted(ss, key=lambda s: s["yr"])]}
    for g, r in res.items():                               # the schedule in effect this year, or the latest posted
        ys = [s["yr"] for s in r["s"]]
        r["cur"] = max([k for k, y in enumerate(ys) if y and y <= cur_sy] or [len(ys) - 1])
    new = sorted(set(res) - set(old))
    if new: msgs.append(f"Salary schedules: read {len(new)} new district(s); {len(res)} in all")
    if not dry: save("salary.json", {"made": now.isoformat(), "sy": cur_sy, "d": res})
    return msgs

# ------------------------------------------------------------------ CPI
SERIES = {"chi": ("CUURA207SA0", "Chicago-Naperville-Elgin"), "us": ("CPIAUCNS", "U.S. city average")}   # FRED ids
BLS_ID = {"CUURA207SA0": "CUURS23ASA0", "CPIAUCNS": "CUUR0000SA0"}
UA = {"User-Agent": "Mozilla/5.0 (Illinois contract finder; github.com) python-requests"}

def fred(series):
    r = requests.get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}", headers=UA, timeout=60)
    r.raise_for_status()
    out = {}
    for row in csv.reader(io.StringIO(r.text)):
        if len(row) < 2 or not re.match(r"\d{4}-\d{2}", row[0]): continue
        try: out[row[0][:7]] = float(row[1])
        except ValueError: pass
    if len(out) < 24: raise ValueError(f"FRED {series}: only {len(out)} months")
    return out

def bls(series):
    y = dt.date.today().year
    out = {}
    for a in (y - 19, y - 9):
        r = requests.post("https://api.bls.gov/publicAPI/v1/timeseries/data/", headers=dict(UA, **{"Content-Type": "application/json"}),
                          data=json.dumps({"seriesid": [BLS_ID[series]], "startyear": str(a), "endyear": str(min(a + 9, y))}), timeout=60)
        r.raise_for_status()
        for p in r.json()["Results"]["series"][0]["data"]:
            if p["period"].startswith("M") and p["period"] != "M13":
                try: out[f"{p['year']}-{p['period'][1:]}"] = float(p["value"])
                except ValueError: pass                    # "-": month not collected
    if len(out) < 24: raise ValueError(f"BLS {series}: only {len(out)} months")
    return out

def school_years(m):
    """Average CPI for each July–June school year (keyed by the starting year), using the months available."""
    sy = {}
    for k, v in m.items():
        y, mo = int(k[:4]), int(k[5:])
        sy.setdefault(y if mo >= 7 else y - 1, []).append(v)
    return {y: round(statistics.mean(v), 3) for y, v in sy.items() if len(v) >= 2}

def update_cpi(meta, dry=False):
    old = load("cpi.json", {})
    out = {"src": "U.S. Bureau of Labor Statistics, CPI-U all items, not seasonally adjusted", "made": dt.date.today().isoformat()}
    errs = []
    for key, (series, name) in SERIES.items():
        m = None
        for fn in (fred, bls):
            try: m = fn(series); break
            except Exception as e: errs.append(f"{fn.__name__} {series}: {e}")
        if m is None:
            if key in old: out[key] = old[key]; continue
            raise RuntimeError("; ".join(errs))
        m = {k: v for k, v in m.items() if k >= "2000"}
        ago = lambda k: f"{int(k[:4]) - 1}{k[4:]}"
        last = max(k for k in m if ago(k) in m)            # newest month with a year-earlier figure (Oct. 2025 was never collected)
        out[key] = {"name": name, "m": m, "sy": school_years(m), "last": last,
                    "yoy": round((m[last] / m[ago(last)] - 1) * 100, 2)}
    msgs = []
    if old.get("chi", {}).get("last") != out.get("chi", {}).get("last"):
        c = out["chi"]; msgs.append(f"Inflation: Chicago-area CPI for {c['last']} is {c['yoy']}% over a year earlier")
    if not dry: save("cpi.json", out)
    return msgs

# ------------------------------------------------------------------ health insurance cost share
NUMW = {"one hundred": 100, "ninety-five": 95, "ninety five": 95, "ninety": 90, "eighty-five": 85, "eighty five": 85, "eighty": 80,
        "seventy-five": 75, "seventy five": 75, "seventy": 70, "sixty-five": 65, "sixty five": 65, "sixty": 60, "fifty": 50,
        "forty": 40, "thirty": 30, "twenty-five": 25, "twenty five": 25, "twenty": 20, "fifteen": 15, "ten": 10}
PCT = re.compile(r"\(?(\d{1,3}(?:\.\d+)?)\s?%\)?|\b(\d{1,3}(?:\.\d+)?)\s?percent\b|\b(" + "|".join(NUMW) + r")\s+percent\b", re.I)
HEALTH = re.compile(r"\b(health|medical|hospitali[sz]ation|major medical|PPO|HMO|HDHP|group insurance|insurance (premium|plan|coverage)|premium)", re.I)
NOT_HEALTH = re.compile(r"\b(vision|dental|life insurance|term life|disability|retire|TRIP|THIS\b|TRS|IMRF|sick|raise|salary increase|stipend|tuition|COBRA)", re.I)
PAYER = re.compile(r"\b(board|district|employer)\b[^.;]{0,60}?\b(shall|will|agrees to)?\s*(pay|contribute|provide|cover|assume)s?\b", re.I)
EMPPAY = re.compile(r"\b(employees?|teachers?|members?)\b[^.;]{0,40}?\b(shall|will)?\s*(pay|contribute)s?\b", re.I)
SINGLE = re.compile(r"\b(single|individual|employee[- ]only|employee coverage|employee alone|employee premium)\b", re.I)
FAMILY = re.compile(r"\b(family|dependent|employee\s*\+|employee plus|spouse|children)\b", re.I)

def pct_of(m):
    v = m.group(1) or m.group(2)
    return float(v) if v else float(NUMW[m.group(3).lower()])

def insurance_terms(text):
    """Board's share of the health-insurance premium, single and family, from the contract's own sentences."""
    found = {"single": [], "family": []}
    pages = text.split("\f")
    for pi, pg in enumerate(pages):
        flat = re.sub(r"\s+", " ", pg)
        for sent in re.split(r"(?<=[.;])\s+(?=[A-Z(0-9])", flat):
            if len(sent) > 700 or not HEALTH.search(sent) or NOT_HEALTH.search(sent): continue
            if re.search(r"increase|exceed|cap|more than|up to|split|difference|part[- ]time|incremental|buy[- ]?up|opt", sent, re.I): continue
            board = PAYER.search(sent); emp = EMPPAY.search(sent)
            if not board and not emp: continue
            emp_pays = bool(emp) and (not board or emp.start() < board.start())
            for m in PCT.finditer(sent):
                v = pct_of(m)
                share = 100 - v if emp_pays else v
                if not 40 <= share <= 100 or (emp_pays and v == 0): continue
                allp = [x.start() for x in PCT.finditer(sent)]
                nxt = min([x for x in allp if x > m.start()] + [len(sent)]); prv = max([x for x in allp if x < m.start()] + [0])
                after, before = sent[m.end():min(nxt, m.end() + 110)], sent[max(prv, m.start() - 140):m.start()]
                tier = None
                for seg, pick in ((after, lambda ms: ms[0]), (before, lambda ms: ms[-1])):
                    hits = [(k.start(), n) for rx, n in ((SINGLE, "single"), (FAMILY, "family")) for k in rx.finditer(seg)]
                    if hits: tier = pick(sorted(hits))[1]; break
                if tier is None and not re.search(r"premium|cost of", sent, re.I): continue
                for t in ([tier] if tier else ["single", "family"]):
                    found[t].append({"v": share, "p": pi + 1, "q": sent[:400], "sure": tier is not None})
    out = {}
    for t, xs in found.items():
        if not xs: continue
        if any(x["sure"] for x in xs): xs = [x for x in xs if x["sure"]]
        vals = [x["v"] for x in xs]
        best = max(set(vals), key=lambda v: (vals.count(v), v))       # the figure the contract repeats most
        x = next(x for x in xs if x["v"] == best)
        out[t] = {"v": best, "p": x["p"], "q": x["q"], "n": len(set(vals))}
    return out

def update_insurance(meta, dry=False):
    con = load("contracts.json", {"d": {}})["d"]
    res = {}
    for g, c in con.items():
        docs = [d for d in c.get("docs", []) if d.get("k") == "cba" and not d.get("gone") and d.get("txt") and d.get("h")]
        docs.sort(key=lambda d: (d.get("unit") != "Teachers", -((d.get("y") or [0, 0])[1] or 0)))
        r = {}
        for d in docs:
            if d.get("unit") in r: continue
            t = read_text(d["h"])
            if not t: continue
            ins = insurance_terms(t)
            if ins: r[d["unit"]] = dict(ins, u=d["u"], t=d.get("t", ""))
        if r: res[g] = r
    old = load("insurance.json", {"d": {}}).get("d", {})
    msgs = [f"Health insurance terms: found in {len(res)} districts' contracts"] if len(res) != len(old) else []
    if not dry: save("insurance.json", {"made": dt.date.today().isoformat(), "d": res})
    return msgs
