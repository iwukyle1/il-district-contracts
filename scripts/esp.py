"""Support staff hourly pay found in posted contracts (paraprofessionals, secretaries, custodians, drivers, food service).

Reads the text already saved in data/text/. On each contract, finds the pages that hold an hourly wage table
(several dollar figures between $10 and $75 near the words hour/hourly/rate/wage), takes the page with the most
such figures as the wage table, and keeps its lowest and highest rate with the page number.
Writes data/esp.json: {"made": date, "d": {district: [[unit, start, end, low, high, page, url, n_rates], ...]}}
No network use.
"""
import datetime as dt, gzip, re, statistics, json
from common import DATA, load, save

ESP = {"Support staff", "Custodial & maintenance", "Secretarial & clerical", "Paraprofessionals", "Transportation", "Food service"}
MONEY = re.compile(r"\$\s?(\d{1,2}\.\d{2})\b|(?<![\d.$])(\d{2}\.\d{2})(?![\d%])")
HOURLY = re.compile(r"hourly|per hour|/\s?hr\b|/\s?hour|hour rate|rate per hour", re.I)
NOT = re.compile(r"stipend|substitut|extra[- ]duty|overtime|mileage|per mile|tuition|per diem|longevity|chaperon|driver.?s education|summer school|homebound|curriculum work|class coverage", re.I)

def _text(h):
    p = DATA / "text" / f"{h[:16]}.txt.gz"
    if not p.exists(): return ""
    try: return gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
    except Exception: return ""

def rates(t):
    best = None
    for i, pg in enumerate(t.split("\f")):
        if not HOURLY.search(pg): continue
        ms = MONEY.findall(pg)
        if sum(1 for a, b in ms if a) < 4 and not re.search(r"hourly (rate|wage)|rate per hour|per hour", pg, re.I): continue
        if sum(1 for a, b in ms if a) < 4 and len(ms) < 8: continue
        vals = [float(a or b) for a, b in ms]
        vals = [v for v in vals if 10 <= v <= 75]
        if len(vals) < 4: continue
        if len(NOT.findall(pg)) >= 2 or (NOT.search(pg) and len(vals) < 12): continue
        if len(set(vals)) < 3: continue
        if not best or len(vals) > best[2]: best = (i + 1, vals, len(vals))
    if not best: return None
    p, vals, n = best
    vals.sort()
    # drop outliers that are far from the rest (a stipend or a typo on the same page)
    med = statistics.median(vals)
    vals = [v for v in vals if med / 2.2 <= v <= med * 2.2]
    if len(set(vals)) < 3: return None
    return round(vals[0], 2), round(vals[-1], 2), (p if t.count("\f") else None), n

def update_esp(meta=None, dry=False):
    C = load("contracts.json", {"d": {}})["d"]
    out = {}
    for g, v in C.items():
        docs = [d for d in v.get("docs", []) if d.get("k") == "cba" and d.get("txt") and not d.get("gone") and d.get("unit") in ESP]
        docs.sort(key=lambda d: -((d.get("y") or [0, 0])[1] or 0))
        done = {}                                   # per unit: newest contract with a readable wage table, plus any other table that year
        for d in docs:
            unit, y = d.get("unit"), d.get("y") or [None, None]
            if unit in done and done[unit] != y[1]: continue
            t = _text(d.get("h") or "")
            r = rates(t) if t else None
            if not r: continue
            done[unit] = y[1]
            out.setdefault(g, []).append([unit, y[0], y[1], r[0], r[1], r[2], d["u"], r[3]])
    if not dry:
        save("esp.json", {"made": dt.date.today().isoformat(), "d": out})
    return [f"Support staff pay: hourly rates for {len(out)} districts"]
