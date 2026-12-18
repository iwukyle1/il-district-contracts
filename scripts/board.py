"""Board watch: read each district's recent school board agendas and flag items that matter to the union.

For each district this script
  1. finds where the board posts its agendas: a link to BoardDocs, BoardBook, Simbli or Diligent on the
     district website (home page and its "Board of Education" pages), or a link added by hand in
     data/board_manual.csv (district,url);
  2. reads the agendas of the most recent meetings (BoardDocs and BoardBook directly; on other sites, the
     newest agenda PDFs linked from the board page);
  3. flags agenda items about layoffs, outsourcing, bargaining, the budget and levy, school closings, the
     superintendent's contract, policy changes, the calendar, new positions, AI and safety;
  4. saves data/board.json, which the site shows in the Board watch tab and on each district page.

Only public agenda pages are read. Districts whose sites block automated reading are marked and linked.
"""
import concurrent.futures as cf, csv, datetime as dt, html as htmlmod, io, json, re, time
from urllib.parse import urljoin, urlsplit, parse_qs, unquote

import requests
from bs4 import BeautifulSoup

from common import DATA, UA, load, log, save, today

KEEP_DAYS = 150          # meetings older than this are dropped
MAX_MEETINGS = 4         # agendas read per district each run
PAGE_TIMEOUT = 25

# --------------------------------------------------------------- what to flag
FLAGS = [
    ("rif", "Layoffs, dismissals and separations", r"separation agreement|honorabl[ey] dismiss|reduction[s]? in force|\bRIF\b|layoffs?\b|lay off|elimination of (the )?(position|positions|program)|positions? (to be )?eliminated|non-?renewal|dismissal of"),
    ("outsource", "Outsourcing and staffing agencies", r"outsourc|privatiz|staffing (agency|services|solutions)|third[- ]party|(custodial|janitorial|food service|transportation|bus|nursing|substitute|paraprofessional|therapy|speech|occupational therapy|cleaning) (services )?(contract|agreement|proposal|bid|services)"),
    ("bargain", "Bargaining and union contracts", r"collective bargaining agreement|negotiations update|update on negotiations|tentative agreement|ratif\w+ (of )?(the )?(\d{4}-\d{4} )?(agreement|contract)|(memorand(um|a) of understanding|\bMOU\b)[^.]{0,80}(association|federation|union|council|local \d+|\bIEA\b|\bIFT\b|SEIU|AFSCME|teachers|staff)|education association|federation of teachers|\bIEA\b|\bIFT\b|\bSEIU\b|\bAFSCME\b|bargaining unit|salary schedule"),
    ("budget", "Budget, levy and money", r"tentative budget|budget (amendment|hearing|adoption|reduction|cuts?)|(tax )?levy|deficit|working cash|referendum|bond (issue|sale|resolution)|fund balance|abatement|tax anticipation"),
    ("closing", "School closings and boundaries", r"school closures?|clos(e|ing) (of )?(the )?\w+ (school|building)|consolidat\w+ (of )?(schools|buildings)|attendance (area|boundar)|boundar(y|ies) change|repurpos"),
    ("supt", "Superintendent and administrator contracts", r"superintendent'?s? (employment )?(contract|agreement|compensation|salary|evaluation)|buy-?out|administrator (contracts?|compensation|salar)|interim superintendent|superintendent search"),
    ("policy", "Board policy changes", r"(first|second|1st|2nd) reading|policy (update|updates|revisions?|adoption|changes?)|PRESS (issue|update)"),
    ("calendar", "Calendar and schedules", r"school calendar|calendar for (the )?20\d\d|(start|bell) (times?|schedule)|institute days?|school year calendar|e-?learning days?|length of the school day"),
    ("jobs", "New and changed positions", r"new positions?|creat\w+ (of )?(a |the )?(new )?positions?|job descriptions?|staffing plan|additional (staff|teachers|positions)"),
    ("ai", "AI and technology", r"artificial intelligence|\bA\.?I\.? (tool|policy|platform|software)|generative AI|surveillance"),
    ("safety", "Safety and security", r"school resource officers?|\bSRO\b|security (guard|officer|camera|vestibule)|metal detect|weapons? detect|threat assessment"),
]
FLAG_RE = [(k, t, re.compile(p, re.I)) for k, t, p in FLAGS]
# Closed-session reasons from the Open Meetings Act appear on almost every agenda; they are not news.
BOILER = re.compile(r"(appointment|employment)[^.]{0,80}discipline,? performance,? or dismissal of (a )?specific (employees?|individuals?)[^.]{0,400}|"
                    r"collective negotiating matters between the (public body|district|board) and its employees[^.]{0,200}|"
                    r"\(c\)\s*\(\d+\)[^.]{0,300}|in accordance with (board )?policy \d+:\d+|FOIA requests?[^.]{0,300}|freedom of information[^.]{0,300}", re.I)

PLATFORM = [
    ("boarddocs", re.compile(r"https?://go\.boarddocs\.com/il/[\w-]+/board\.nsf[^\s\"'<>]*", re.I)),
    ("boardbook", re.compile(r"https?://meetings\.boardbook\.org/[^\s\"'<>]+", re.I)),
    ("simbli", re.compile(r"https?://simbli\.eboardsolutions\.com/[^\s\"'<>]+", re.I)),
    ("diligent", re.compile(r"https?://[\w.-]+\.diligent(oneplatform)?\.com/[^\s\"'<>]*|https?://[\w.-]+\.community\.diligentoneplatform\.com[^\s\"'<>]*", re.I)),
]
BOARD_LINK = re.compile(r"board\s*(of\s*education|meetings?|agendas?|minutes|docs|book)|agendas?\s*(and|&)\s*minutes|meeting\s*(agendas?|minutes)|boarddocs|boardbook|\bboe\b", re.I)
AGENDA_LINK = re.compile(r"agenda", re.I)
MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
DATE_RES = [
    re.compile(r"(20\d\d)[-_./](\d{1,2})[-_./](\d{1,2})"),
    re.compile(r"(\d{1,2})[-_./](\d{1,2})[-_./](20\d\d|\d\d)\b"),
    re.compile(rf"\b({MONTHS})\.?\s+(\d{{1,2}}),?\s+(20\d\d)", re.I),
]
MON = {m: i for i, ms in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1) for m in [ms]}

def parse_date(s):
    s = s or ""
    for i, rx in enumerate(DATE_RES):
        for m in rx.finditer(s):
            try:
                if i == 0: y, mo, d = int(m[1]), int(m[2]), int(m[3])
                elif i == 1:
                    mo, d, y = int(m[1]), int(m[2]), int(m[3])
                    if y < 100: y += 2000
                else: mo, d, y = MON[m[1].lower()[:3]], int(m[2]), int(m[3])
                return dt.date(y, mo, d)
            except (ValueError, KeyError):
                continue
    return None

def clean(t):
    return re.sub(r"\s+", " ", htmlmod.unescape(t or "")).strip()

def tidy(x):
    """Agenda item text without BoardBook attachment lists, posting timestamps or trailing item numbers."""
    x = re.split(r"\s*Attachments?:\s*\(", x)[0]
    x = re.sub(r"\s*\d{1,2}/\d{1,2}/\d{4} at \d{1,2}:\d\d ?[AP]M", "", x)
    x = re.sub(r"\s+(?:[IVX]+|\d+|[A-Z])(?:\.(?:[IVX]+|\d+|[A-Za-z]\d*))*\.?$", "", x.strip())
    return x.strip(" -:;")

def flag_text(text):
    """Return [[flag id, snippet, count], ...]: the first matching agenda item for each flag, and how many times it matched."""
    out = []
    t = BOILER.sub(" ", clean(text))
    for k, _, rx in FLAG_RE:
        ms = list(rx.finditer(t))
        if not ms: continue
        m = ms[0]
        a = max(0, m.start() - 110); b = min(len(t), m.end() + 140)
        cut = max(t.rfind(". ", a, m.start()), t.rfind(" - ", a, m.start()))
        if cut > 0: a = cut + 2
        nxt = [x for x in (t.find(". ", m.end(), b), t.find(" - ", m.end(), b)) if x > 0]
        if nxt: b = min(nxt) + 1
        snip = tidy(t[a:b])
        out.append([k, ("…" if a > 0 and cut <= 0 else "") + snip + ("…" if b < len(t) and not nxt else ""), len(ms)])
    return out

class Reader:
    def __init__(self):
        self.s = requests.Session(); self.s.headers.update(UA)
    def get(self, url, **kw):
        kw.setdefault("timeout", PAGE_TIMEOUT)
        try:
            r = self.s.get(url, **kw)
        except requests.exceptions.SSLError:      # some district sites leave out their intermediate certificate
            from common import ca_bundle_for
            h = urlsplit(url); r = self.s.get(url, verify=ca_bundle_for(h.hostname, h.port or 443), **kw)
        r.raise_for_status(); return r
    def post(self, url, data, **kw):
        kw.setdefault("timeout", PAGE_TIMEOUT)
        r = self.s.post(url, data=data, headers={"X-Requested-With": "XMLHttpRequest"}, **kw); r.raise_for_status(); return r

# --------------------------------------------------------------- find where agendas live
def find_source(rd, home):
    """Look at the home page and up to 5 board pages for a board-platform link. Returns (platform, url, board_page)."""
    seen, queue, board_page = set(), [home], None
    guessed = False
    while (queue or not guessed) and len(seen) < 9:
        if not queue:
            guessed = True
            if board_page: break
            root = home.rstrip("/")
            queue = [f"{root}/{p}" for p in ("board-of-education", "school-board", "board", "boe")]
            continue
        url = queue.pop(0)
        if url in seen: continue
        seen.add(url)
        try:
            r = rd.get(url)
        except Exception:
            if url == home: raise
            continue
        if guessed and board_page is None: board_page = r.url
        html = r.text
        for name, rx in PLATFORM:
            m = rx.search(html)
            if m: return name, htmlmod.unescape(m.group(0)).rstrip('\\"\')'), board_page or url
        soup = BeautifulSoup(html, "html.parser")
        host = urlsplit(r.url).hostname
        for a in soup.find_all("a", href=True):
            txt = clean(a.get_text(" ")) + " " + a["href"]
            if BOARD_LINK.search(txt):
                u = urljoin(r.url, a["href"]).split("#")[0]
                if urlsplit(u).hostname == host and u not in seen and not re.search(r"\.(pdf|docx?|jpg|png)$", u, re.I):
                    queue.append(u)
                    if board_page is None and re.search(r"board", txt, re.I): board_page = u
    return None, None, board_page

# --------------------------------------------------------------- platforms
def boarddocs_xml(rd, base):
    """BoardDocs' public meeting feed (the XML that district websites embed), when the interactive pages aren't readable."""
    for path in ("/XML-ActiveMeetings", "/XML-ActiveMeetings?open"):
        try:
            x = rd.get(base + path, headers={"Accept": "application/xml,text/xml,*/*"})
        except Exception as e:
            continue
        txt = x.text
        soup = BeautifulSoup(txt, "html.parser")
        meets = soup.find_all("meeting")
        if not meets: continue
        res = []
        for m in meets:
            day = parse_date(clean((m.find("start") or m).get_text(" ")))
            name = clean((m.find("name") or m.find("title") or m).get_text(" "))[:90]
            link = (m.find("link") or m.find("url"))
            u = clean(link.get_text()) if link else base + "/Public"
            if day: res.append((day, name, u, clean(m.get_text(" "))))
        out = []
        for day, name, u, text in sorted(res, reverse=True)[:MAX_MEETINGS]:
            out.append({"date": day.isoformat(), "name": name or "Board meeting", "url": u, "f": flag_text(text)})
        return out
    return None

def boarddocs(rd, url):
    m = re.match(r"(https?://go\.boarddocs\.com/il/[\w-]+/board\.nsf)", url, re.I)
    base = m.group(1)
    page = ""
    for path in ("/Public", "/vpublic?open", "/Public?open"):
        try:
            page = rd.get(base + path, headers={"Accept": "text/html,application/xhtml+xml"}).text
        except Exception:
            page = ""
        if len(page) > 500: break
    if len(page) <= 500:
        xml = boarddocs_xml(rd, base)
        if xml is not None: return xml
        raise RuntimeError("agendas posted on BoardDocs (not read automatically yet)")
    cid = None
    for rx in (r'id="current_committee_id"[^>]*value="(\w+)"', r"current_committee_id['\"]?\s*[:=]\s*['\"](\w+)", r'committeeid["\']?\s*[:=]\s*["\'](\w+)'):
        mm = re.search(rx, page, re.I)
        if mm: cid = mm.group(1); break
    data = {"current_committee_id": cid} if cid else {}
    raw = rd.post(base + "/BD-GetMeetingsList?open", data).text
    try:
        ms = json.loads(raw)
    except ValueError:
        ms = [{"unique": u, "name": n, "numberdate": d} for u, n, d in
              re.findall(r'unique["\']?\s*:\s*["\'](\w+)["\'][^}]*?name["\']?\s*:\s*["\']([^"\']*)["\'][^}]*?numberdate["\']?\s*:\s*["\'](\d{8})', raw)]
        if not ms:
            k = page.lower().find("committee")
            raise RuntimeError(f"BoardDocs meeting list not readable (cid={cid}, page {len(page)} chars): " + re.sub(r"\s+", " ", page[max(0,k-120):k+200]))
    out = []
    for x in ms:
        d = x.get("numberdate") or ""
        try: day = dt.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
        except Exception: continue
        out.append((day, clean(x.get("name", "")), x.get("unique") or x.get("unid")))
    out.sort(reverse=True)
    res = []
    for day, name, uid in [o for o in out if o[0] <= dt.date.today() + dt.timedelta(days=21)][:MAX_MEETINGS]:
        try:
            ag = rd.post(base + "/BD-GetAgenda?open", {"id": uid, **data}).text
            text = BeautifulSoup(ag, "html.parser").get_text(" ")
        except Exception:
            text = name
        res.append({"date": day.isoformat(), "name": name, "url": f"{base}/Public?open&id=meetings", "f": flag_text(text)})
    return res

BB_TITLE = {}

def boardbook(rd, url):
    q = parse_qs(urlsplit(url).query)
    org = (q.get("org") or q.get("Org") or [None])[0]
    if not org:
        mm = re.search(r"/(?:Organization|Agenda|Public/Organization)/(\d+)", url, re.I)
        org = mm.group(1) if mm else None
    if not org: raise RuntimeError("BoardBook organization number not found")
    lst = rd.get(f"https://meetings.boardbook.org/Public/Organization/{org}")
    soup = BeautifulSoup(lst.text, "html.parser")
    BB_TITLE[url] = clean(soup.title.get_text() if soup.title else "").replace(" Public View", "").replace(" Meetings", "").replace(" - BoardBook Premier", "")[:120]
    meetings = []
    for a in soup.find_all("a", href=True):
        if "/Public/Agenda/" not in a["href"]: continue
        row = a.find_parent("tr") or a.find_parent("div") or a
        day = parse_date(clean(row.get_text(" ")))
        if day: meetings.append((day, clean(row.get_text(" "))[:120], urljoin(lst.url, a["href"])))
    meetings = sorted(set(meetings), reverse=True)
    res, got = [], set()
    for day, name, u in meetings:
        if day > dt.date.today() + dt.timedelta(days=21) or u in got: continue
        got.add(u)
        try: text = BeautifulSoup(rd.get(u).text, "html.parser").get_text(" ")
        except Exception: text = name
        nm = re.split(r"\s+Meeting Type:", name)[0]
        nm = re.sub(rf"^.*?\d{{4}}( at [\d:]+ ?[AP]M)?\s*-\s*", "", nm).strip()
        if not re.search(r"meeting|session|hearing|board|committee|workshop", nm, re.I) or re.match(r"[\d:]+\s*[ap]m", nm, re.I): nm = "Board meeting"
        res.append({"date": day.isoformat(), "name": nm.title() if nm.isupper() else nm, "url": u, "f": flag_text(text)})
        if len(res) >= MAX_MEETINGS: break
    return res

def diligent(rd, url):
    host = urlsplit(url).scheme + "://" + urlsplit(url).hostname
    t0 = dt.date.today()
    ms = rd.get(f"{host}/Services/MeetingsService.svc/meetings?from={(t0 - dt.timedelta(days=KEEP_DAYS)).isoformat()}&to={(t0 + dt.timedelta(days=21)).isoformat()}&loadall=false",
                headers={"Accept": "application/json"}).json()
    rows = []
    for x in ms if isinstance(ms, list) else ms.get("d", []) or []:
        day = parse_date(str(x.get("MeetingDate") or x.get("Date") or "")) or parse_date(str(x.get("MeetingDateTime") or ""))
        if not day: continue
        rows.append((day, clean(x.get("Name") or x.get("MeetingTypeName") or "Board meeting"), x.get("Id") or x.get("ID")))
    res = []
    for day, name, mid in sorted(rows, reverse=True)[:MAX_MEETINGS]:
        u = f"{host}/Portal/MeetingInformation.aspx?Org=Cal&Id={mid}"
        try: text = BeautifulSoup(rd.get(u).text, "html.parser").get_text(" ")
        except Exception: text = name
        res.append({"date": day.isoformat(), "name": name, "url": u, "f": flag_text(text)})
    return res

def pdf_text(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    return " ".join((p.extract_text() or "") for p in r.pages[:60])

def drive_direct(u):
    """Google Drive / Docs share links -> a link that returns the file itself."""
    m = re.search(r"drive\.google\.com/file/d/([\w-]+)", u)
    if m: return f"https://drive.google.com/uc?export=download&id={m[1]}"
    m = re.search(r"docs\.google\.com/document/d/([\w-]+)", u)
    if m: return f"https://docs.google.com/document/d/{m[1]}/export?format=txt"
    return u

def page_agendas(rd, page, depth=0):
    """Fallback: newest agenda PDFs linked from the district's board page (or from its agenda page one level down)."""
    r = rd.get(page)
    soup = BeautifulSoup(r.text, "html.parser")
    for name, rx in PLATFORM:          # the agenda page itself may hand off to a platform
        m = rx.search(r.text)
        if m and depth:
            u = htmlmod.unescape(m.group(0)).rstrip('\\"\')')
            if name == "boardbook": return boardbook(rd, u)
            if name == "diligent": return diligent(rd, u)
    cands, sub = [], []
    host = urlsplit(r.url).hostname
    for a in soup.find_all("a", href=True):
        t0 = clean(a.get_text(" "))
        if not depth and AGENDA_LINK.search(t0 + " " + a["href"]) and not parse_date(t0) and not re.search(r"\.(pdf|docx?)($|\?)", a["href"], re.I):
            u0 = urljoin(r.url, a["href"]).split("#")[0]
            if urlsplit(u0).hostname == host and u0 != r.url and u0 not in sub: sub.append(u0)
        ym = re.fullmatch(r"(20\d\d)\s*[-–]\s*(20\d\d)", t0)   # a folder per school year: follow this year's
        if not depth and ym:
            sy = dt.date.today().year if dt.date.today().month >= 7 else dt.date.today().year - 1
            if int(ym[1]) == sy:
                u0 = urljoin(r.url, a["href"]).split("#")[0]
                if u0 not in sub: sub.insert(0, u0)
        txt = clean(a.get_text(" ")); u = drive_direct(urljoin(r.url, a["href"]))
        if not AGENDA_LINK.search(txt + " " + a["href"]):
            # a bare date link listed under an "Agendas" heading (e.g. Google Drive files on the district page)
            ht = ""
            if parse_date(txt) and len(txt) < 40:
                lab = a.find_parent(attrs={"aria-labelledby": True})
                hd = soup.find(id=lab["aria-labelledby"]) if lab else None
                hd = hd or a.find_previous(["h1", "h2", "h3", "h4", "h5", "strong", "b"])
                ht = clean(hd.get_text(" ")) if hd else ""
            if not (AGENDA_LINK.search(ht) and not re.search(r"minute", ht, re.I)): continue
            txt = f"Agenda {txt}"
        par = a.find_parent(["li", "tr", "p", "div"])
        day = parse_date(txt) or parse_date(unquote(a["href"])) or (parse_date(clean(par.get_text(" "))[:200]) if par else None)
        if day and day <= dt.date.today() + dt.timedelta(days=21): cands.append((day, txt[:100], u))
    # sites that ship their file list as page data rather than links (Apptegy/Thrillshare): read file URLs from the raw page
    for m in re.finditer(r"https://files-backend\.assets\.thrillshare\.com/[^\"'\\\s<>]+?\.pdf", r.text):
        u = m.group(0); fn = unquote(u.rsplit("/", 1)[-1])
        if AGENDA_LINK.search(fn) and not re.search(r"minute", fn, re.I):
            day = parse_date(fn)
            if day and day <= dt.date.today() + dt.timedelta(days=21): cands.append((day, re.sub(r"[-_]+", " ", fn[:-4])[:100], u))
    if not depth:
        sy = dt.date.today().year if dt.date.today().month >= 7 else dt.date.today().year - 1
        for m in re.finditer(rf"/documents/[^\"'\\\s<>]*?/{sy}-{sy+1}/\d+", r.text):
            u0 = urljoin(r.url, m.group(0))
            if u0 not in sub: sub.insert(0, u0)
    cands = sorted(set(cands), reverse=True)[:MAX_MEETINGS]
    if not cands and not depth:
        for u0 in sub[:3]:
            try:
                got = page_agendas(rd, u0, 1)
            except Exception:
                got = []
            if got: return got
    res = []
    for day, txt, u in cands:
        try:
            x = rd.get(u)
            text = pdf_text(x.content) if x.content[:4] == b"%PDF" else BeautifulSoup(x.text, "html.parser").get_text(" ")
        except Exception:
            text = ""
        res.append({"date": day.isoformat(), "name": txt or "Board meeting agenda", "url": u, "f": flag_text(text)})
    return res

# --------------------------------------------------------------- per district
def check(g, home, manual, prev, hint=None, hint_url=None):
    rd = Reader()
    rec = {"chk": today(), "err": "", "m": [], "plat": "", "src": "", "page": ""}
    try:
        if manual:
            plat = next((n for n, rx in PLATFORM if rx.search(manual)), "page")
            src, page = manual, manual
        else:
            if not home:
                rec["err"] = "no website on file"; return g, rec
            try:
                plat, src, page = find_source(rd, home)
            except requests.HTTPError:
                plat = None
                if not hint: raise
            if not plat and hint:
                plat, src, page = hint, hint_url, hint_url
        rec.update(plat=plat or "", src=src or "", page=page or "")
        if plat == "boarddocs": rec["m"] = boarddocs(rd, src)
        elif plat == "boardbook":
            rec["m"] = boardbook(rd, src)
            if BB_TITLE.get(src): rec["who"] = BB_TITLE[src]
        elif plat == "diligent": rec["m"] = diligent(rd, src)
        elif page: rec["m"] = page_agendas(rd, src if plat == "page" else page)
        if not rec["m"] and not rec["err"]:
            rec["err"] = "agendas posted on " + plat.title() + " (not read automatically yet)" if plat in ("simbli", "diligent") else ("no dated agendas found" if (page or src) else "board agenda page not found")
    except requests.HTTPError as e:
        rec["err"] = f"site refused automated reading (HTTP {e.response.status_code})"
    except Exception as e:
        rec["err"] = str(e)[:160]
    # keep older meetings we already saw (agendas get taken down), drop anything past KEEP_DAYS
    cut = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    seen = {(m["date"], m["url"]) for m in rec["m"]}
    for m in (prev or {}).get("m", []):
        if (m["date"], m["url"]) not in seen: rec["m"].append(m)
    rec["m"] = sorted([m for m in rec["m"] if m["date"] >= cut], key=lambda m: m["date"], reverse=True)[:8]
    if not rec["m"] and prev and prev.get("m") and rec["err"]:
        rec["m"] = prev["m"]
    return g, rec

def update_board(meta, dry=False, only=None, workers=12):
    sites = load("websites.json", {})
    old = load("board.json", {"d": {}})
    manual = {}
    p = DATA / "board_manual.csv"
    if p.exists():
        with p.open(encoding="utf-8") as f:
            for r in csv.DictReader(l for l in f if not l.startswith("#")):
                if r.get("district") and r.get("url"): manual[r["district"].strip()] = r["url"].strip()
    ids = sorted(only) if only else sorted(set(sites) | set(manual))
    # Board platforms found among each district's posted documents (useful when the district website blocks readers)
    hints = {}
    for g, c in (load("contracts.json", {"d": {}}).get("d") or {}).items():
        for d in c.get("docs", []):
            u = d.get("u", "")
            m = re.search(r"https?://go\.boarddocs\.com/il/[\w-]+/board\.nsf", u, re.I) or re.search(r"https?://www\.boarddocs\.com/il/[\w-]+/board\.nsf", u, re.I)
            if m: hints[g] = ("boarddocs", m.group(0).replace("www.boarddocs", "go.boarddocs")); break
            m = re.search(r"boardbook\.org/.*?[?&]org=(\d+)", u, re.I)
            if m: hints[g] = ("boardbook", f"https://meetings.boardbook.org/Public/Organization/{m.group(1)}"); break
    out = dict(old.get("d", {}))
    t0, n_flag, n_ok = time.time(), 0, 0
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = [ex.submit(check, g, (sites.get(g) or {}).get("u"), manual.get(g), out.get(g), *(hints.get(g) or (None, None))) for g in ids]
        for f in cf.as_completed(futs):
            try:
                g, rec = f.result(timeout=600)
            except Exception as e:
                log("  board error", e); continue
            out[g] = rec
            if rec["m"]: n_ok += 1
            n_flag += sum(len(m["f"]) for m in rec["m"])
            if only: log(f"  {g}: {rec['plat'] or '-'} {len(rec['m'])} meetings {rec['err']} {rec['src'][:90]} {rec.get('who','')}")
    if not dry:
        save("board.json", {"made": today(), "flags": [[k, t] for k, t, _ in FLAGS], "d": out})
    meta["board"] = today()
    return [f"Board watch: {n_ok} of {len(ids)} districts with recent agendas, {n_flag} flagged items ({int(time.time()-t0)}s)"]
