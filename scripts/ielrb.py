"""Illinois Educational Labor Relations Board (IELRB) records for each district.

The IELRB posts its Board decisions (unfair labor practice charges, representation and unit cases),
arbitration awards, and the "most recent offers" that parties must post publicly before a strike.
The web pages list decisions only by case number, so each PDF's first page is read once to find which
employer it concerns. Results are kept in data/ielrb.json; PDFs already read are never fetched again.

This file is shared by the K-12 and community college sites; matching uses each site's districts.json.
"""
import io, re, time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from common import UA, get, load, log, save

BASE = "https://elrb.illinois.gov"
PAGES = ([f"{BASE}/decisions/{y}.html" for y in range(2020, 2031)] +
         [f"{BASE}/decisions/other-years.html", f"{BASE}/public-posting-offers.html"] +
         [f"{BASE}/public-posting-offers/{y}-public-posting-offers.html" for y in range(2020, 2031)] +
         [f"{BASE}/arbitration-mediation/arbitration-awards.html"])

KIND = {"CA": "Unfair labor practice charge against the employer", "CB": "Unfair labor practice charge against the union",
        "RC": "Union representation petition", "RS": "Representation petition", "RD": "Decertification petition",
        "UC": "Unit clarification", "RM": "Employer representation petition", "IM": "Impasse / most recent offers",
        "UM": "Majority interest (card check) petition", "ED": "Expedited decision", "MD": "Mediation",
        "AB": "Arbitration", "DR": "Declaratory ruling"}

GENERIC = set("""school district dist dist. community consolidated unit high elementary township twp public schools
school's of the and no no. number cusd ccsd chsd sd esd usd c.u.s.d. c.c.s.d. county college colleges board education
trustees city area joint agreement special cooperative special-education""".split())

def _words(s):
    return re.findall(r"[a-z][a-z'\-]+", s.lower())

def build_index(districts, college=False):
    idx = []
    for g, v in districts.items():
        n = v.get("n") or ""
        nums = re.findall(r"\b(\d{1,3}[a-z]?)\b", n.lower())
        if college and g.isdigit(): nums = [g] + nums
        sig = [w for w in _words(n) if w not in GENERIC and len(w) > 2]
        if not sig and not nums: continue
        if college:                                   # match colleges by their full names only
            names = {n.lower()} | {c.lower() for c in v.get("cn", [])}
            names |= {x.replace(" community college", " college") for x in names}
            sig = sorted(names)
        idx.append((g, n, sig, nums))
    if not college and "1709930" in districts:      # Chicago: cases name the Board or the CTU, not "District 299"
        idx.append(("1709930", "board of education of the city of chicago", ["chicago"], ["299"]))
    return idx

def match(text, idx, college=False):
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    best, score = None, 0
    for g, n, sig, nums in idx:
        if not sig:                                   # e.g. "Community Unit School District 300"
            if n.lower() in t: best, score = (g, 99) if 99 > score else (best, score)
            continue
        if n == "board of education of the city of chicago":
            if re.search(r"board of education of the city of chicago|chicago teachers union|chicago public schools", t):
                if 50 > score: best, score = g, 50
            continue
        hit_num = any(re.search(rf"(?<![\d\-]){re.escape(x)}(?![\d\-])", t) for x in nums) if nums else False
        hits = sum(1 for w in sig if re.search(rf"\b{re.escape(w)}\b", t))
        if college:
            ok = any(x in t for x in sig) or bool(re.search(rf"community college district (no\.? ?)?#?{re.escape(g)}\b", t))
            hits = 1 if ok else 0
        else:
            ok = hit_num and sig and hits >= max(1, min(2, len(sig)))
            if ok and not re.search(r"district|dist\.|cusd|ccsd|chsd|\bsd\b|\bschools?\b|#", t): ok = False
        if not ok: continue
        s = hits * 10 + (5 if hit_num else 0) + len(n) / 100
        if s > score: best, score = g, s
    return best

def _pdf_head(url, pages=2):
    from pypdf import PdfReader
    r = requests.get(url, headers=UA, timeout=120)
    if r.status_code != 200 or not r.content[:5].startswith(b"%PDF"): return ""
    try:
        rd = PdfReader(io.BytesIO(r.content))
        return " ".join((rd.pages[i].extract_text() or "") for i in range(min(pages, len(rd.pages))))
    except Exception:
        return ""

def _case(s):
    m = re.search(r"\b((?:19|20)?\d{2})-([A-Z]{2})-(\d{1,4})(?:-([A-Z]))?", s.upper())
    if not m: return None, None, None
    y = int(m.group(1)); y = y + (2000 if y < 70 else 1900) if y < 100 else y
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" + (f"-{m.group(4)}" if m.group(4) else ""), m.group(2), y

def update_ielrb(meta, dry=False, college=False, max_new=400):
    D = load("districts.json", {})
    idx = build_index(D, college)
    S = load("ielrb.json", {"seen": {}, "d": {}})
    if S.get("v") != 2: S = {"seen": {}, "d": {}, "v": 2}      # first version matched citations, not parties
    seen = S.setdefault("seen", {})
    new = 0
    for page in PAGES:
        try:
            r = requests.get(page, headers=UA, timeout=60)
            if r.status_code != 200: continue
        except requests.RequestException as e:
            log(f"  IELRB {page}: {e}"); continue
        soup = BeautifulSoup(r.text, "html.parser")
        main = soup.find("main") or soup
        kind_page = "posting" if "public-posting" in page else "award" if "arbitration" in page else "decision"
        fy = re.search(r"/(\d{4})(?:-public-posting-offers)?\.html", page)
        for a in main.find_all("a", href=True):
            href = urljoin(page, a["href"])
            if not href.lower().endswith(".pdf") or "/documents/" not in href: continue
            if href in seen: continue
            if new >= max_new: break
            label = a.get_text(" ", strip=True)
            ctx = a.find_parent(["li", "p", "td", "tr", "div"])
            ctx = ctx.get_text(" ", strip=True) if ctx else label
            g = match(ctx, idx, college) if kind_page == "posting" else None
            head = ""
            if not g:
                head = _pdf_head(href); time.sleep(0.5)
                g = match(head[:1500], idx, college)     # the caption names the parties; later pages cite other cases
            case, code, cy = _case(label + " " + href.rsplit("/", 1)[-1].replace("-", "-")) if True else (None,)*3
            if not case: case, code, cy = _case(head[:1500])
            date = None
            dm = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", ctx)
            if dm:
                yy = int(dm.group(3)); yy += 2000 if yy < 100 else 0
                date = f"{yy}-{int(dm.group(1)):02d}-{int(dm.group(2)):02d}"
            elif head:                                # latest date in the text that isn't older than the case
                MON = ["January","February","March","April","May","June","July","August","September","October","November","December"]
                ds = [f"{y}-{MON.index(mo) + 1:02d}-{int(dd):02d}" for mo, dd, y in
                      re.findall(r"(%s) (\d{1,2}), (\d{4})" % "|".join(MON), head)
                      if (not cy or int(y) >= cy - 1) and int(y) <= time.localtime().tm_year]
                date = max(ds) if ds else None
            what = {"posting": "Most recent offers posted before a possible strike", "award": "Arbitration award"}.get(kind_page) \
                   or KIND.get(code or "", "Board decision")
            if kind_page == "posting" and re.search(r"union", label, re.I): what += " (union offer)"
            if kind_page == "posting" and re.search(r"employer|board|district", label, re.I): what += " (employer offer)"
            seen[href] = g or 0
            new += 1
            if g:
                S["d"].setdefault(g, []).append([date or (str(cy) if cy else (fy.group(1) if fy else "")), what, case or "", href])
    for g in S["d"]:
        S["d"][g] = sorted({tuple(x) for x in S["d"][g]}, key=lambda x: x[0], reverse=True)
        S["d"][g] = [list(x) for x in S["d"][g]]
    if not dry and new:
        save("ielrb.json", S)
    n = sum(len(v) for v in S["d"].values())
    return [f"IELRB: read {new} new documents; {n} matched to {len(S['d'])} districts"] if new else []
