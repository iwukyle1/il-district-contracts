#!/usr/bin/env python3
"""Administrator pay and superintendent contracts, read from documents districts post on their own websites.

  - The EIS "Administrator and Teacher Salary and Benefits Report" each district must post every year
    (105 ILCS 5/10-20.47): base salary, bonuses, annuities, retirement enhancements and other benefits for every
    administrator and teacher. Read for: the superintendent's pay and extras, how many administrators there are and
    what they cost, and the average teacher's base salary - and how each changed from one year's report to the next.
  - Superintendent / administrator employment contracts: salary, term, raises, and perks named in the contract.

Both kinds of document are found by the weekly contract check (kinds "pay" and "admin"). Writes data/admin.json.
"""
import datetime as dt, re

from common import load, save, DATA
from salary import read_text

ROW = re.compile(r"\$([\d,]+\.\d\d)\s+(\d+)\s+(\d+)\s+\$([\d,]+\.\d\d)\s+\$([\d,]+\.\d\d)\s+\$([\d,]+\.\d\d)\s+\$([\d,]+\.\d\d)\s*"
                 r"([A-Z][A-Z'`.\- ]+,[A-Z'`.\- ]*?)\s+(\d{3})-([^\n]+?)\s+(\d\.\d\d)\s*$", re.M)
OLD = re.compile(r"^([A-Z][A-Z'`.\- ]+?)\s+(TEACHER|ADMINISTRATOR)\s+\$([\d,]+\.\d\d)\s+(\d\.\d\d)\s*$", re.M)
YEAR = re.compile(r"Salary and Benefits Report\s*-\s*School Year\s*(20\d\d)", re.I)
f = lambda s: float(s.replace(",", ""))

def read_eis(text, title=""):
    """-> {'sy': school year (spring), 'sup': {...}, 'na', 'ab', 'nt', 'tb'} or None"""
    m = YEAR.search(text) or re.search(r"\bFY\s?'?(20\d\d)\b", title)
    rows = [(f(r[0]), f(r[3]) + f(r[4]) + f(r[5]) + f(r[6]), r[7].strip(), int(r[8]), r[9].strip(), float(r[10]), f(r[3]), f(r[4]), f(r[5]), f(r[6]))
            for r in ROW.findall(text)]
    if len(rows) < 10: return None
    sy = int(m.group(1)) if m else None
    admins = [r for r in rows if 100 <= r[3] < 200]
    teach = [r for r in rows if 200 <= r[3] < 300 and r[5] >= 0.5]
    sups = [r for r in rows if r[3] == 100 and r[5] >= 0.5]
    out = {"sy": sy, "na": len(admins), "ab": round(sum(r[0] for r in admins)), "ax": round(sum(r[1] for r in admins)),
           "nt": len(teach), "tb": round(sum(r[0] / r[5] for r in teach) / len(teach)) if teach else None}
    if sups:
        s = max(sups, key=lambda r: r[0])
        out["sup"] = {"n": s[2].title(), "base": round(s[0]), "bonus": round(s[6]), "ann": round(s[7]),
                      "ret": round(s[8]), "oth": round(s[9]), "tot": round(s[0] + s[1])}
    return out

MONEY = r"\$\s?([\d]{2,3},\d{3}(?:\.\d\d)?)"
def read_contract(text):
    """Key terms of a superintendent/administrator employment contract."""
    flat = re.sub(r"\s+", " ", text)
    out = {}
    m = re.search(r"(annual|base|beginning|initial)\s+(base\s+)?salary[^.$]{0,120}?" + MONEY, flat, re.I) or \
        re.search(r"salary of " + MONEY, flat, re.I)
    if m: out["sal"] = int(float(m.group(m.lastindex).replace(",", "")))
    m = re.search(r"(July|August)\s+1,\s+(20\d\d)[^.]{0,80}?(through|to|until|and ending)\s+(June|July)\s+30,\s+(20\d\d)", flat, re.I)
    if m: out["term"] = [int(m.group(2)), int(m.group(5))]
    pc = [float(x) for x in re.findall(r"(\d(?:\.\d+)?)\s?%\s+(?:increase|raise|annual increase)|increase[^.]{0,60}?(\d(?:\.\d+)?)\s?(?:%|percent)", flat, re.I) for x in x if x]
    pc = [p for p in pc if 0 < p <= 10]
    if pc: out["raise"] = max(set(pc), key=pc.count)
    perks = []
    for name, rx in [("TRS paid by board", r"(board|district)[^.]{0,80}(pay|contribut)[^.]{0,80}\b(TRS|Teachers'? Retirement System)\b"),
                     ("annuity", r"\bannuit|403\s?\(?b\)?"), ("car or mileage allowance", r"automobile|vehicle allowance|car allowance|mileage"),
                     ("phone allowance", r"(cell|mobile)\s*phone"), ("performance bonus", r"bonus|incentive pay|performance (pay|stipend)"),
                     ("retirement 'bump' (up to 6%)", r"(6|six)\s?%[^.]{0,80}(retire|TRS)|retirement (incentive|enhancement)"),
                     ("sick/vacation day buyback", r"(buy|cash|pay)\s*(-|\s)?(back|out)[^.]{0,60}(vacation|sick)"),
                     ("life/disability insurance", r"life insurance|disability insurance"), ("professional dues/memberships", r"dues|membership")]:
        if re.search(rx, flat, re.I): perks.append(name)
    if perks: out["perks"] = perks
    return out

def update_admin(meta, dry=False):
    con = load("contracts.json", {"d": {}})["d"]
    res = {}
    for g, c in con.items():
        r = {}
        for d in c.get("docs", []):
            if d.get("gone") or not d.get("txt") or not d.get("h"): continue
            if d.get("k") == "pay":
                e = read_eis(read_text(d["h"]), d.get("t", ""))
                if e and e.get("sy"):
                    if e["sy"] not in r.get("y", {}) or e["nt"] > r["y"][e["sy"]]["nt"]:
                        r.setdefault("y", {})[e["sy"]] = dict(e, u=d["u"])
            elif d.get("k") == "admin":
                t = read_text(d["h"])
                kt = read_contract(t)
                if kt:
                    sup = bool(re.search(r"superintendent", d.get("t", "") + t[:1500], re.I)) and not re.search(r"\b(assistant|associate|deputy)\s+superintendent", t[:600], re.I)
                    r.setdefault("c", []).append(dict(kt, u=d["u"], t=d.get("t", "")[:120], sup=sup))
        if r:
            if "y" in r: r["y"] = {str(k): v for k, v in sorted(r["y"].items())}
            if "c" in r: r["c"].sort(key=lambda x: (not x["sup"], -(x.get("term") or [0, 0])[1]))
            res[g] = r
    old = load("admin.json", {"d": {}}).get("d", {})
    msgs = []
    if len(res) != len(old): msgs.append(f"Administrator pay: read reports or contracts for {len(res)} districts")
    if not dry: save("admin.json", {"made": dt.date.today().isoformat(), "d": res})
    return msgs

# ------------------------------------------------------------------ legal fees, from the Annual Statement of Affairs
# Each district must publish an Annual Statement of Affairs (105 ILCS 5/10-17) that lists what it paid each vendor
# above a threshold. Payments to law firms are picked out here (bargaining, grievances and arbitration are usually
# handled by a handful of education law firms).
LAW_FIRMS = ("robbins,? schwartz|franczek|hodges,? loizzi|engler,? callaway|klein,? thorpe|whitt law|hauser,? izzo|"
             "scariano|ottosen|tressler|petrarca,? gleason|kriha,? boucek|brady,? connolly|laner,? muchin|miller,? tracy|"
             "guin,? mundorf|querrey|chuhak|ancel,? glink|hinshaw|sraga,? hauser|thrush law|ice miller|clark,? baird|"
             "fisher,? phillips|jackson,? lewis|littler mendelson|seyfarth|ogletree|freeborn|mickey,? wilson|tueth,? keeney|"
             "giffin,? winning|brown,? hay|hart,? southworth|del galdo|odelson,? sterk|kavanagh,? scully")
LAW = re.compile(rf"\b({LAW_FIRMS}|chapman,? (and|&) cutler|kohn,? (and|&)|ice,? miller)\b|\b(law (offices?|firm|group)|\blaw\b,? (llc|ltd|p\.?c)|attorneys?(-|\s)at(-|\s)law|attorneys\b|legal services)", re.I)
NOT_LAW = re.compile(r"sikich|baker tilly|wipfli|lauterbach|eide bailly|clifton|crowe|\brsm\b|plante|miller cooper|forvis|bkd|kemper|gorenz|cpa|accounting|audit|consult", re.I)
AMT = re.compile(r"\$?\s?(?<![\d,])(?<!\d\.)(\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{4,7}\.\d\d|\d{4,7})(?![\d,])(?:\.(?!\d))?\$?")

def read_asa(text, title=""):
    """-> {'fy': year, 'tot': total paid to law firms, 'firms': {name: amount}} or None"""
    m = re.search(r"(fiscal year|year)\s+end(ed|ing)\s+June\s+30,?\s+(20\d\d)", text, re.I) or \
        re.search(r"\bFY\s?'?(20\d\d|\d\d)\b", title) or re.search(r"(20\d\d)", title)
    fy = None
    if m:
        y = m.group(m.lastindex); fy = int(y) if len(y) == 4 else 2000 + int(y)
    firms = {}
    for line in text.splitlines():
        if len(line) > 400 or not LAW.search(line): continue
        start = 0                                       # a line can hold two or three "VENDOR amount" pairs
        for a in AMT.finditer(line):
            name = re.sub(r"\s+", " ", line[start:a.start()]).strip(" .:$-;|")
            start = a.end()
            v = float(a.group(1).replace(",", ""))
            if v < 1000 or not name or not LAW.search(name) or NOT_LAW.search(name) or re.search(r"title|guarant|insurance", name, re.I): continue
            if re.match(r"^[A-Z'\-]+,\s+[A-Z]+(\s+[A-Z]\.?)?(\s|$)", name) and not re.search(r"\b(llp|ltd|p\.?c\.?|llc|law)\b", name, re.I):
                continue                                   # "LAST, FIRST" - an employee, not a firm
            name = name[-70:].strip()
            firms[name] = firms.get(name, 0) + v
    if not firms: return None
    return {"fy": fy, "tot": round(sum(firms.values())), "firms": {k: round(v) for k, v in sorted(firms.items(), key=lambda x: -x[1])[:8]}}

def update_legal(meta, dry=False):
    con = load("contracts.json", {"d": {}})["d"]
    res = {}
    for g, c in con.items():
        for d in c.get("docs", []):
            if d.get("k") != "asa" or d.get("gone") or not d.get("txt") or not d.get("h"): continue
            a = read_asa(read_text(d["h"]), d.get("t", ""))
            if a and a.get("fy"):
                res.setdefault(g, {})[str(a["fy"])] = dict(a, u=d["u"])
    old = load("legal.json", {"d": {}}).get("d", {})
    msgs = [f"Legal fees: read Annual Statements of Affairs for {len(res)} districts"] if len(res) != len(old) else []
    if not dry: save("legal.json", {"made": dt.date.today().isoformat(), "d": res})
    return msgs

# ------------------------------------------------------------------ which union each contract belongs to
AFF = [("IEA", r"\bIEA\b|\bNEA\b|Illinois Education Association|National Education Association"),
       ("IFT", r"\bIFT\b|\bAFT\b|Illinois Federation of Teachers|American Federation of Teachers"),
       ("SEIU", r"\bSEIU\b|\bS\.E\.I\.U\b|Service Employees International"),
       ("AFSCME", r"\bAFSCME\b|American Federation of State,? County"),
       ("Teamsters", r"\bTeamsters?\b"),
       ("IUOE", r"\bIUOE\b|Operating Engineers"),
       ("Laborers", r"\bLaborers'? International|\bLIUNA\b")]

def affiliation(text, name="", title=""):
    """-> (affiliation, guessed?) e.g. ('IEA', False)"""
    head = re.sub(r"\s+", " ", f"{name} {title} {text[:20000]}")
    score = {a: len(re.findall(rx, head, re.I if a not in ("IEA", "IFT") else 0)) for a, rx in AFF}
    score["IEA"] += 2 * len(re.findall(r"IEA[-/ ]NEA", head))
    score["IFT"] += 2 * len(re.findall(r"IFT[-/ ]AFT|AFT[-/ ]IFT", head))
    best = max(score, key=score.get)
    if score[best] > 0: return best, False
    n = f"{name} {title}"
    if re.search(r"Education Association|Educational Support Professionals|\bESP\b", n, re.I): return "IEA", True
    if re.search(r"Federation of Teachers|Council of Teachers|Federation\b", n, re.I): return "IFT", True
    return "", False

def affil_manual():
    """data/affil_manual.csv: district,employee group (or part of the contract's link),union - entered by hand, wins."""
    out = {}
    p = DATA / "affil_manual.csv"
    if p.exists():
        for line in p.read_text(encoding="utf8").splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 3 and parts[0].isdigit() and parts[2]: out.setdefault(parts[0], []).append((parts[1].lower(), parts[2]))
    return out

def update_affil(meta, dry=False):
    data = load("contracts.json", {"d": {}})
    man = affil_manual()
    n = 0
    for g, c in data["d"].items():
        for d in c.get("docs", []):
            if d.get("k") != "cba": continue
            hit = [a for key, a in man.get(g, []) if key and (key == (d.get("unit") or "").lower() or key in (d.get("u") or "").lower())]
            if hit:
                d["aff"] = hit[0]; d.pop("affq", None); n += 1
                continue
            t = read_text(d["h"]) if d.get("txt") and d.get("h") else ""
            a, guess = affiliation(t, d.get("un", ""), d.get("t", ""))
            if a: d["aff"] = a; n += 1
            else: d.pop("aff", None)
            if guess: d["affq"] = True
            else: d.pop("affq", None)
    if not dry: save("contracts.json", data)
    return []
