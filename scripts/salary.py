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
                      r"(\s*\+\s*\d{1,3}|(?<=[AS])\d{1,3})?(?![\w])", re.I)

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
    line = re.sub(r"\b8([AS]\d*)\b", r"B\1", line)                       # OCR reads B as 8
    line = re.sub(r"\b(B[AS]\d*)\s*/\s*(M[AS]\d*)\b", r"\2", line)          # "BS36/MS": one column, the master's lane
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

def grids(text, ocr=False):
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
            lastfirst = [r[0] for r in rows[-3:] if r[0]]
            prevfirst = min(lastfirst) if ocr and lastfirst else (rows[-1][0] if rows else None)
            if rows and len(vals) == n and prevfirst and vals[0] < prevfirst * 0.9: break   # next year's grid
            if len(vals) == n or (rows and n // 2 <= len(vals) < n):
                rows.append([None] * (n - len(vals)) + vals); miss = 0      # short rows: the left lanes have topped out
            elif len(vals) > n and len(vals) <= n + 2:
                rows.append(vals[-n:]); miss = 0
            else:
                miss += 1
            j += 1
        if len(rows) >= 5:
            out.append({"yr": school_year(lines, i), "lanes": lanes, "rows": rows, "line": i, "ocr": ocr})
            i = j
        else:
            i += 1
    return out

SWAP = {"8": "53", "5": "86", "3": "8", "6": "58", "0": "8", "9": "8", "1": "7", "7": "1"}

def repair(rows):
    """Fix OCR digit slips (5 read as 8 and the like): a value that breaks the rise down its column is
    replaced by the one-digit change that fits between its neighbours, or dropped."""
    n = len(rows[0]) if rows else 0
    for k in range(n):
        col = [r[k] for r in rows]
        for i, v in enumerate(col):
            if v is None: continue
            p = next((col[j] for j in range(i - 1, -1, -1) if col[j] is not None), None)
            q = next((col[j] for j in range(i + 1, len(col)) if col[j] is not None), None)
            if p is None or q is None or p > q or p <= v <= q: continue
            s, fixed = str(v), None
            for d, c in enumerate(s):
                for alt in SWAP.get(c, ""):
                    w = int(s[:d] + alt + s[d + 1:])
                    if p <= w <= q: fixed = w; break
                if fixed: break
            rows[i][k] = col[i] = fixed
    return rows

def summarize(g):
    lanes, rows = g["lanes"], g["rows"]
    if g.get("ocr"): rows = repair(rows)
    cut = None if not g.get("ocr") else next((k for k in range(2, len(lanes)) if lanes[k] == "BA" and any(l.startswith("MA") for l in lanes[1:k])), None)
    if cut:                                            # a second table beside the first (e.g. "salary plus TRS")
        lanes, rows = lanes[:cut], [r[:cut] for r in rows]
    elif g.get("ocr") and len(lanes) >= 4 and len(lanes) % 2 == 0 and all(lanes[i] == lanes[i + 1] for i in range(0, len(lanes), 2)):
        pairs = [(r[i], r[i + 1]) for r in rows for i in range(0, len(lanes), 2) if r[i] and r[i + 1]]
        if pairs and all(1.03 <= b / a <= 1.15 for a, b in pairs[:20]):   # each lane followed by its TRS-grossed-up copy
            lanes, rows = lanes[::2], [r[::2] for r in rows]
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
    if not s["ok"] and len(rows) >= 10 and not g.get("alt"):   # salary rows alternating with "with TRS" rows
        pr = [(a[0], b[0]) for a, b in zip(rows[::2], rows[1::2]) if a[0] and b[0]]
        if pr and sum(1 for a, b in pr if 1.03 <= b / a <= 1.15) >= 0.8 * len(pr):
            t = summarize({**g, "lanes": lanes, "rows": rows[::2], "alt": True})
            if t["ok"]: return t
    return s

def good(s, rows):
    """Sanity checks: a real teacher grid starts at a plausible salary and rises down and across."""
    b = s["ba1"] or s["ma1"]
    if not b or not 28000 <= b <= 95000: return False
    if s["ma1"] and s["ba1"] and s["ma1"] < s["ba1"]: return False
    if s["top"] < b * 1.08: return False
    if len(rows) < 10: return False                    # a fragment, or a table of something else
    firsts = [next(v for v in r if v is not None) for r in rows if any(v is not None for v in r)]
    ups = sum(1 for a, c in zip(firsts, firsts[1:]) if c >= a)
    return ups >= 0.7 * (len(firsts) - 1)

def read_text(h):
    """The PDF's text, then any OCR of its picture pages (scripts/ocr.py)."""
    p = DATA / "text" / f"{h[:16]}.txt.gz"
    o = DATA / "text" / f"{h[:16]}.ocr.txt.gz"
    t = gzip.open(p, "rt", encoding="utf8").read() if p.exists() else ""
    if o.exists(): t += "\n\f[OCR]\n" + gzip.open(o, "rt", encoding="utf8").read()
    return t

def load_manual():
    p = DATA / "salary_manual.csv"
    out = {}
    if not p.exists(): return out
    for r in csv.DictReader(l for l in p.open(encoding="utf8") if l.strip() and not l.startswith("#")):
        try:
            g = r["district"].strip()
            if (r.get("ba1") or "").strip().lower() == "none":   # no full schedule in the contract (e.g. new-hire chart only)
                out[g] = None; continue
            y = int(r["school_year_start"])
            s = {"yr": y, "ok": True, "manual": True, "src": r.get("source", "").strip()}
            for k in ("ba1", "ma1", "bamax", "mamax", "top", "steps"):
                v = (r.get(k) or "").replace("$", "").replace(",", "").strip()
                s[k] = int(float(v)) if v else None
            if out.get(g, []) is not None: out.setdefault(g, []).append(s)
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
        docs = [d for d in c.get("docs", []) if d.get("k") == "cba" and d.get("unit") == "Teachers" and not d.get("gone") and d.get("h")
                and (d.get("txt") or (DATA / "text" / f"{d['h'][:16]}.ocr.txt.gz").exists())]
        docs.sort(key=lambda d: -((d.get("y") or [0, 0])[1] or 0))
        for d in docs:
            t = read_text(d["h"])
            if not t: continue
            k_ = t.find("\f[OCR]\n")
            gs = grids(t) if k_ < 0 else grids(t[:k_]) + grids(t[k_:], ocr=True)
            dup = lambda L: len(L) - len(set(L)) + sum(1 for l in L if l.startswith("X"))
            for x in gs:                                   # OCR-garbled headings: borrow the cleanest of the same width
                if x.get("ocr") and dup(x["lanes"]):
                    best = min((p for p in gs if p.get("ocr") and len(p["lanes"]) == len(x["lanes"])), key=lambda p: dup(p["lanes"]))
                    if dup(best["lanes"]) < dup(x["lanes"]) and best["lanes"][0] == x["lanes"][0]: x["lanes"] = list(best["lanes"])
            for k, x in enumerate(gs):                     # garbled headings: borrow an earlier grid's of the same width
                if "BA" not in x["lanes"]:
                    prev = next((p for p in reversed(gs[:k]) if "BA" in p["lanes"] and len(p["lanes"]) == len(x["lanes"])), None)
                    if prev: x["lanes"] = prev["lanes"]
            sch = [summarize(x) for x in gs]
            for x, s_ in zip(gs, sch):                     # read from a picture: flag it, and ask for a fuller grid
                if x.get("ocr"):
                    s_["ocr"] = True
                    if s_["steps"] < 10: s_["ok"] = False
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
        if ss is None: res.pop(g, None); continue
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

# ------------------------------------------------------------------ health insurance plan details (for comparing districts)
INS_MONEY = r"\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{2})?)"
PER = r"(?:\s*(?:per|a|each|/)\s*(month|monthly|mo\.?|year|annually|annual|yr|pay ?period|paycheck|payroll period|week))?"
PLAN_RX = re.compile(r"\b(PPO|HMO|HDHP|EPO|POS|high[- ]deductible|health savings account|HSA|HRA|Blue ?Advantage|Blue ?Choice|BlueCare|Blue Precision|HMO Illinois|consumer[- ]driven|self[- ]insured|cooperative|co-?op)\b", re.I)
PLAN_NAME = {"high-deductible": "HDHP", "high deductible": "HDHP", "health savings account": "HSA", "consumer-driven": "HDHP", "consumer driven": "HDHP",
             "blueadvantage": "Blue Advantage HMO", "blue advantage": "Blue Advantage HMO", "bluechoice": "Blue Choice PPO", "blue choice": "Blue Choice PPO",
             "bluecare": "BlueCare", "blue precision": "Blue Precision HMO", "hmo illinois": "HMO Illinois", "co-op": "Insurance cooperative",
             "coop": "Insurance cooperative", "cooperative": "Insurance cooperative", "self-insured": "Self-insured", "self insured": "Self-insured"}
DETAIL = [   # key, label, sentence must match, sentence must not match, how to read the value
    ("cap", "Board pays up to (dollar cap)", r"(board|district|employer)[^.;]{0,80}(up to|maximum|not (to )?exceed|cap(ped)?|contribut\w* (of )?\$|pay \$)", r"deductible|\blife\b|\bdental\b|\bvision\b|in lieu|opt|retire|disability|flexible|\bHSA\b|\bHRA\b|reimburs|declin|waive|\bFSA\b|not (to )?participate|elects? not", "money"),
    ("emp", "Employee pays", r"(employee|teacher|member)s?[^.;]{0,60}(pay|contribut|cost)\w*[^.;]{0,60}(premium|coverage|insurance)|(employee|teacher)'?s? (cost|share|contribution)", r"deductible|\blife\b|\bdental\b|\bvision\b|in lieu|retire|dues|co-?pay|computing|device|flexible|medicare|\bHSA\b|\bHRA\b", "money"),
    ("ded", "Deductible", r"(?<!high-)(?<!high )deductible", r"\blife\b|\bdental\b|\bvision\b|reimburs", "money"),
    ("hsa", "Board deposit to HSA / HRA", r"\b(HSA|HRA|health savings|reimbursement account)\b", r"waive|in lieu|declin|opt[- ]?out", "money"),
    ("opt", "Paid if you decline coverage (opt-out)", r"in lieu of (health|medical|the|group|insurance|coverage)|opt[- ]?out|waive[sd]? (the )?(health|medical|insurance|coverage)|decline[sd]? (the )?(district'?s? )?(health |medical |insurance )?coverage|choose not to (enroll|participate)|elects? not to (participate|enroll)|does not (participate|enroll)", r"retire|sick", "money"),
    ("incr", "Limit on premium increases", r"(premium|insurance|rate)s?[^.;]{0,60}increase[^.;]{0,80}(\d+(\.\d+)?\s?%|percent)|increase[^.;]{0,60}(premium|insurance)[^.;]{0,60}(\d+(\.\d+)?\s?%|percent)", r"salary|wage|step", "pct"),
    ("dental", "Dental", r"\bdental\b", r"\blife\b|retire", "share"),
    ("vision", "Vision", r"\bvision\b", r"\blife\b|retire", "share"),
    ("life", "Life insurance", r"\blife insurance\b|\bterm life\b", r"retire", "life"),
    ("retiree", "Insurance after retirement", r"(retire(e|es|ment|d|s)?|retiring)\b[^.;]{0,80}(health|medical|insurance|premium|TRIP|TCHP)|(health|medical|insurance|TRIP|TCHP)[^.;]{0,80}\b(retire(e|es|d|s)?|retiring)\b", r"disability|remit|deduct|pick[- ]?up|creditable|IMRF|Teacher Retirement System \(TRS\) and", "retiree"),
]
DETAIL_RX = [(k, lab, re.compile(a, re.I), re.compile(b, re.I) if b else None, how) for k, lab, a, b, how in DETAIL]
ANCHOR = {"ded": r"(?<!high-)(?<!high )deductible", "hsa": r"\b(HSA|HRA|health savings|reimbursement account)\b", "life": r"life", "dental": r"\bdental\b",
          "vision": r"\bvision\b", "opt": r"in lieu|opt[- ]?out|waive|decline|choose not|not to participate|not to enroll", "emp": r"employee|teacher|member"}

def _val(sent, how):
    if how == "money" or how == "life":
        ms = [(m.group(1), (m.group(2) or "").lower()) for m in re.finditer(INS_MONEY + PER, sent, re.I)]
        ms = [(a, p) for a, p in ms if 5 <= float(a.replace(",", "")) <= (2000000 if how == "life" else 60000)]
        if ms:
            a, p = ms[0]; p = {"monthly": "month", "mo": "month", "mo.": "month", "annually": "year", "annual": "year", "yr": "year",
                                 "paycheck": "pay period", "payroll period": "pay period", "payperiod": "pay period"}.get(p.replace(" ", "") if p == "pay period" else p, p)
            return f"${a}{' a ' + p if p else ''}"
        if how == "life":
            m = re.search(r"(\d{1,3}(?:,\d{3})+|\d+)\s*(?:times|x)\s*(?:the employee'?s?\s*)?(?:annual\s*)?salary|(one|two|three|1|2|3)\s+times", sent, re.I)
            if m: return m.group(0)
    if how == "share" and re.search(r"\bnot\b[^.;]{0,30}(covered|paid|provided)|optional|at (their|the employee'?s?|own) (own )?(cost|expense)|employee'?s? expense|(salary|payroll|paycheck) deduction|\bdeduct(ed|s)?\b", sent, re.I):
        return "Employee pays (see page)"
    if how == "retiree" and re.search(r"retirees? (will|shall|must) pay|at (their|the retiree'?s?|own) (own )?(cost|expense)|may (continue|remain)|COBRA", sent, re.I):
        return "May stay on the plan at own cost"
    if how in ("pct", "share", "retiree"):
        m = PCT.search(sent)
        if m: v = pct_of(m); return f"{v:g}%"
        if re.search(r"\b(fully paid|full cost|full premium|entire (cost|premium)|at no cost|100%|pay(s)? the (full|total))\b", sent, re.I): return "100%"
        if how == "share" and re.search(r"\b(board|district)\b[^.;]{0,60}\b(pay|provide|contribut)", sent, re.I):
            mm = re.search(INS_MONEY + PER, sent, re.I)
            if mm: return f"${mm.group(1)}{' a ' + mm.group(2) if mm.group(2) else ''}"
            return "Board pays (see page)"
        if how == "share" and re.search(r"employee[^.;]{0,40}(pay|cost)", sent, re.I): return "Employee pays (see page)"
        if how == "retiree":
            if re.search(r"\b(board|district)\b[^.;]{0,80}\b(pay|contribut|reimburs)", sent, re.I): return "Board helps pay (see page)"
            if re.search(r"may (continue|remain)|at (their|the retiree'?s?) own (cost|expense)|COBRA", sent, re.I): return "May stay on the plan at own cost"
    return None

def _share_table(flat):
    """Year-by-year share tables: "HMO 23-24 24-25 25-26 26-27 District % 95 93 90 88 Teacher % 5 7 10 12"."""
    today = dt.date.today(); sy = today.year if today.month >= 7 else today.year - 1
    want = f"{sy % 100:02d}-{(sy + 1) % 100:02d}"
    res = []
    for m in re.finditer(r"\b(HMO|PPO|BCO|HSA|HDHP|POS|EPO|[A-Z][A-Za-z]+ PPO|PPO \d+)\s+((?:(?:20)?\d\d\s?[-/–]\s?(?:20)?\d\d\s+){2,8})(?:Board|District|Employer)\s*%?\s+((?:\d{1,3}(?:\.\d+)?%?\s+){2,8})", flat):
        yrs = re.findall(r"(?:20)?(\d\d)\s?[-/–]\s?(?:20)?(\d\d)", m.group(2)); vals = re.findall(r"\d{1,3}(?:\.\d+)?", m.group(3))
        yrs = [f"{a}-{b}" for a, b in yrs]
        if len(vals) < len(yrs) or not yrs: continue
        i = yrs.index(want) if want in yrs else (len(yrs) - 1 if want > yrs[-1] else 0)
        v = float(vals[i])
        if 40 <= v <= 100: res.append((m.group(1), v, yrs[i]))
    if not res: return None
    return {"v": ", ".join(f"{n} {v:g}%" for n, v, y in res) + f" ({res[0][2].replace('-', '–')})", "best": max(v for n, v, y in res),
            "q": " ".join(f"{n}: board {v:g}% in {y}" for n, v, y in res)}

def insurance_details(text):
    """Plan types and other health-benefit terms, each with the page and the contract's own sentence."""
    plans, out = {}, {}
    for pi, pg in enumerate(text.split("\f")):
        flat = re.sub(r"\s+", " ", pg)
        if not re.search(r"insurance|health|medical|dental|vision|premium|deductible|HSA|HRA", flat, re.I): continue
        tab = _share_table(flat)
        if tab and "byplan" not in out: out["byplan"] = dict(tab, p=pi + 1)
        sents = [x for x in re.split(r"(?<=[.;])\s+(?=[A-Za-z(0-9])|\s(?=[a-z]\)\s+[A-Z])", flat) if x]
        for si, sent in enumerate(sents):
            if len(sent) > 700: continue
            if HEALTH.search(sent) or re.search(r"insurance|dental|vision|deductible", sent, re.I):
                for m in PLAN_RX.finditer(sent):
                    n = m.group(1); key = n.lower().replace("  ", " ")
                    nm = PLAN_NAME.get(key, PLAN_NAME.get(key.replace(" ", ""), n.upper() if len(n) <= 4 else n.title()))
                    plans.setdefault(nm, pi + 1)
            for k, lab, rx, nrx, how in DETAIL_RX:
                if k in out or not rx.search(sent) or (nrx and nrx.search(sent)): continue
                if k == "incr" and not re.search(r"\bcap|limit|exceed|lesser of|maximum|not more than|no more than", sent, re.I): continue
                if k in ("cap", "emp", "ded", "incr") and not (HEALTH.search(sent) or re.search(r"insurance|premium", sent, re.I)): continue
                if k in ("dental", "vision", "life") and not re.search(r"insurance|coverage|plan|premium|benefit", sent, re.I): continue
                win = sent
                if k in ANCHOR:
                    am = re.search(ANCHOR[k], sent, re.I)
                    if am: win = sent[max(0, am.start() - 90):am.end() + 150]
                v = _val(win, how)
                if not v and k in ("life", "ded", "hsa", "opt") and si + 1 < len(sents) and len(sents[si + 1]) < 300:
                    v = _val(sents[si + 1], how)          # "Life insurance shall be carried ... The face amount shall be $100,000."
                if v and how in ("money", "life") and not v.startswith("$") and "times" not in v: v = None
                if v and k == "life" and v.startswith("$") and float(re.sub(r"[^\d.]", "", v.split(" a ")[0]) or 0) < 5000: v = None
                if v: out[k] = {"v": v, "p": pi + 1, "q": sent[:400]}
    if plans: out["plans"] = {"v": sorted(plans, key=lambda n: plans[n]), "p": min(plans.values())}
    return out

def update_insurance(meta, dry=False):
    con = load("contracts.json", {"d": {}})["d"]
    res = {}
    for g, c in con.items():
        docs = [d for d in c.get("docs", []) if d.get("k") == "cba" and not d.get("gone") and d.get("h")
                and (d.get("txt") or (DATA / "text" / f"{d['h'][:16]}.ocr.txt.gz").exists())]
        docs.sort(key=lambda d: (d.get("unit") != "Teachers", -((d.get("y") or [0, 0])[1] or 0)))
        r = {}
        for d in docs:
            if d.get("unit") in r: continue
            t = read_text(d["h"])
            if not t: continue
            ins, x = insurance_terms(t), insurance_details(t)
            bp = x.get("byplan")
            if bp and not ins:          # only a year-by-year table states the shares: use the plan the board pays most of
                ins = {k: {"v": bp["best"], "p": bp["p"], "q": bp["q"], "n": 1, "tab": 1} for k in ("single", "family")}
            if ins or len(x) >= 2: r[d["unit"]] = dict(ins, x=x, u=d["u"], t=d.get("t", ""), y=d.get("y"))
        if r: res[g] = r
    old = load("insurance.json", {"d": {}}).get("d", {})
    msgs = [f"Health insurance terms: found in {len(res)} districts' contracts"] if len(res) != len(old) else []
    if not dry: save("insurance.json", {"made": dt.date.today().isoformat(), "d": res})
    return msgs
