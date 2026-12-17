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


# Topics a union leader would search for. A decision is tagged when its opening pages match.
TOPICS = [
    ("bargain", "Duty to bargain / unilateral change", r"refus\w* to bargain|unilateral(ly)? (change|implement)|duty to bargain|5/14\(a\)\(5\)|\(a\)\(5\)|status quo"),
    ("impact", "Impact (effects) bargaining", r"impact bargaining|effects bargaining|bargain (over|about) the (impact|effects)"),
    ("retal", "Retaliation for union activity", r"retaliat|anti-?union animus|protected (concerted )?activity|5/14\(a\)\(3\)|\(a\)\(3\)"),
    ("discipline", "Discipline and dismissal", r"disciplin|dismissal|discharg|suspended without pay|remediation|reprimand|non-?renew"),
    ("weingarten", "Union representation in meetings (Weingarten)", r"weingarten|union representative (at|during|in) (the |an )?(investigatory )?meeting|right to (union )?representation"),
    ("info", "Requests for information", r"request(s|ed)? for information|information request|refus\w* to (provide|furnish) (the )?information"),
    ("dfr", "Duty of fair representation", r"fair representation|5/14\(b\)\(1\)|\(b\)\(1\)"),
    ("arb", "Arbitration awards and refusing to comply", r"arbitrat|refus\w* to comply with (an|the) (arbitration )?award|5/14\(a\)\(8\)"),
    ("unit", "Bargaining units, petitions and card check", r"representation petition|majority interest|unit clarification|decertif|bargaining unit (should|includes|excludes)|accretion"),
    ("strike", "Strikes, impasse and final offers", r"\bstrike\b|impasse|final offer|most recent offer"),
    ("subcontract", "Subcontracting and layoffs", r"subcontract|outsourc|layoff|reduction in force|\brif\b|honorabl[ey] dismiss"),
    ("dues", "Dues, fair share and membership", r"\bdues\b|fair share|janus|membership card|revoke"),
    ("speech", "Union access, email and speech", r"bulletin board|union access|access to (the )?(employees|members|facilities|building)|free speech|first amendment|union (e-?mail|literature|buttons?|meetings? on)"),
    ("pay", "Pay, insurance and benefits", r"salary schedule|wage increase|health insurance|stipend|step (increase|movement)|longevity"),
    ("workload", "Workload, schedules and class size", r"class size|workload|caseload|schedul|school day|work ?day|prep(aration)? (time|period)"),
]
def _topics(text):
    t = text.lower()
    return [k for k, _, rx in TOPICS if re.search(rx, t)]

def _caption(text):
    t = re.sub(r"\s+", " ", text.replace(")", " ").replace("(", " "))
    t = re.sub(r"STATE OF ILLINOIS|ILLINOIS EDUCATIONAL LABOR RELATIONS BOARD|EDUCATIONAL LABOR RELATIONS BOARD|BEFORE THE", " ", t, flags=re.I)
    t = re.sub(r"Case Nos?\.?\s*(\d{4}\s*[-–]\s*[A-Z]{2}\s*[-–]\s*\d{1,4}\s*[-–]\s*[A-Z]\s*)+", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.")
    a = re.search(r"^(.{3,160}?),?\s+(Complainant|Charging Party|Petitioner)\b", t)
    b = re.search(r"\band\s+(.{3,160}?),?\s+(Respondents?|Intervenor)\b", t)
    if a and b: return f"{a.group(1).strip(' ,')} v. {b.group(1).strip(' ,')}"[:220]
    return (a.group(1) if a else t[:140]).strip(" ,")

def _snippet(text):
    t = re.sub(r"\s+", " ", text)
    for rx in (r"(?:charge|complaint|petition)[^.]{0,80}?alleg\w* that ([^.]{20,320}\.)", r"alleg\w* that ([^.]{20,320}\.)", r"(The (?:issue|question) (?:is|presented)[^.]{10,300}\.)"):
        m = re.search(rx, t, re.I)
        if m: return m.group(1)[:320]
    return ""

def update_ielrb(meta, dry=False, college=False, max_new=400):
    D = load("districts.json", {})
    idx = build_index(D, college)
    S = load("ielrb.json", {"seen": {}, "d": {}})
    if S.get("v") != 2: S = {"seen": {}, "d": {}, "v": 2}      # first version matched citations, not parties
    seen = S.setdefault("seen", {})
    new = 0
    if S.get("xv") != 2: S["x"] = {}; S["xv"] = 2      # topic rules changed: read decisions again
    X = S.setdefault("x", {})       # every decision: [date, what, case, caption, topics, district, summary]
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
            if not head and kind_page != "posting":
                head = _pdf_head(href, 3); time.sleep(0.5)
            if kind_page != "posting":
                X[href] = [date or (str(cy) if cy else ""), what, case or "", _caption(head[:3000]) if head else label[:160], _topics(head[:12000]), g or "", _snippet(head[:12000])]
            new += 1
            if g:
                S["d"].setdefault(g, []).append([date or (str(cy) if cy else (fy.group(1) if fy else "")), what, case or "", href])
    back = 0                                   # tag decisions read before topics were kept
    for href, g in list(seen.items()):
        if href in X or back >= max_new or "public-posting" in href: continue
        head = _pdf_head(href, 3); time.sleep(0.5); back += 1
        if not head: X[href] = ["", "", "", href.rsplit("/", 1)[-1], [], g or "", ""]; continue
        case, code, cy = _case(href.rsplit("/", 1)[-1]); case = case or _case(head[:1500])[0]
        MON = ["January","February","March","April","May","June","July","August","September","October","November","December"]
        ds = [f"{y}-{MON.index(mo) + 1:02d}-{int(dd):02d}" for mo, dd, y in re.findall(r"(%s) (\d{1,2}), (\d{4})" % "|".join(MON), head) if int(y) <= time.localtime().tm_year]
        what = "Arbitration award" if "arbitration" in href else KIND.get(code or "", "Board decision")
        X[href] = [max(ds) if ds else (str(cy) if cy else ""), what, case or "", _caption(head[:3000]), _topics(head[:12000]), g or "", _snippet(head[:12000])]
    new += back
    for g in S["d"]:
        S["d"][g] = sorted({tuple(x) for x in S["d"][g]}, key=lambda x: x[0], reverse=True)
        S["d"][g] = [list(x) for x in S["d"][g]]
    S["topics"] = [[k, lab] for k, lab, _ in TOPICS]
    if not dry and new:
        save("ielrb.json", S)
    n = sum(len(v) for v in S["d"].values())
    return [f"IELRB: read {new} new documents; {n} matched to {len(S['d'])} districts"] if new else []
