"""Find each district's posted collective bargaining agreements and notice when one changes.

Illinois law (105 ILCS 5/10-20.44) requires every school district with a website to post any contract the
board enters into with an exclusive bargaining representative. Districts post them in many different
places, so for each district this script:

  1. starts at the district's home page (data/websites.json, corrected by data/websites.csv),
  2. follows the links most likely to lead to contracts ("Collective Bargaining", "Human Resources",
     "Transparency", "Required Postings", "Board of Education", ...) for up to MAX_PAGES pages,
  3. collects links to documents that look like union contracts (they may be hosted elsewhere, e.g.
     BoardBook, Google Drive, AppliTrack),
  4. downloads each one (only when it changed: the server is asked "has this changed since ..." first),
     confirms from its text that it is a bargaining agreement, reads its years and union, and saves its
     text so the site can search contract language,
  5. records anything new, changed or removed in data/changes.json and data/feed.xml.

Links added by hand in data/contracts_manual.csv are always included and checked the same way.
"""
import concurrent.futures as cf, csv, json, gzip, hashlib, html as htmlmod, io, re, threading, time
import urllib.robotparser as robotparser
from urllib.parse import parse_qs, unquote, urldefrag, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from common import DATA, UA, get, load, log, save, today

MAX_PAGES = 40            # pages read per district website
MAX_DEPTH = 4
MAX_DOC_BYTES = 60_000_000
PAGE_TIMEOUT = 25
KEEP_REMOVED_DAYS = 120   # a contract no longer linked stays listed (marked) this long

# --------------------------------------------------------------- link patterns
SP = r"[\s_\-+%20.]*"
CBA_STRONG = re.compile(
    rf"collective{SP}bargaining|bargaining{SP}agreement|\bcba\b|negotiated{SP}agreement|master{SP}(agreement|contract)|"
    rf"union{SP}(contract|agreement)|professional{SP}(negotiations?{SP})?agreement|negotiations{SP}agreement|"
    rf"labor{SP}(contract|agreement)|bargaining{SP}unit", re.I)
CONTRACT = re.compile(r"contract|agreement|\bmou\b|memorandum of understanding", re.I)
UNIT = re.compile(
    rf"teacher|education{SP}association|\bea\b|federation|\b(aft|ift|iea|nea|seiu|afscme)\b|teamsters|local{SP}#?\d+|"
    rf"council|support{SP}staff|\besp\b|para{SP}?pro|paraeducator|custodia|maintenance|secretar|clerical|"
    rf"transportation{SP}(employees|staff)|bus{SP}drivers?|food{SP}service{SP}(employees|staff|workers)|classified|"
    rf"certified|certificated|licensed|non{SP}?certified|educational{SP}support|faculty|association", re.I)
PAY = re.compile(r"salar(y|ies)[\s_\-+%20.]*(and|&|amp)[\s_\-+%20.]*benefits?|compensation[\s_\-+%20.]*report|"
                 r"\b(imrf|trs)\b.{0,40}(report|compensation|salar)|employee[\s_\-+%20.]*compensation|"
                 r"administrator[\s_\-+%20.]*(and|&)[\s_\-+%20.]*teacher[\s_\-+%20.]*salary|public[\s_\-+%20.]*act[\s_\-+%20.]*(97-0?609|101-0?504)", re.I)
ASA = re.compile(r"statement[\s_\-+%20.]*of[\s_\-+%20.]*affairs|\basa\b[\s_\-+%20.]*(fy|20\d\d)|\b(fy[\s_\-]?\d{2,4}|20\d\d)[\s_\-+%20.]*asa\b", re.I)
AFR = re.compile(r"annual[\s_\-+%20.]*financial[\s_\-+%20.]*report|\bafr\b|\b50[\s_\-]?35\b|comprehensive[\s_\-+%20.]*annual[\s_\-+%20.]*financial|annual[\s_\-+%20.]*comprehensive[\s_\-+%20.]*financial|\bacfr\b|"
                 r"\b(financial|annual|fy[\s_\-]?\d{2,4}|20\d\d)[\s_\-+%20.]*audit(ed)?\b(?![\s_\-+%20.]*committee)|\baudit(ed)?[\s_\-+%20.]*(report|financial[\s_\-+%20.]*statements?|fy|20\d\d)", re.I)
ADMIN = re.compile(r"superintendent|administrator'?s?\b|principal|performance[\s_-]*based[\s_-]*contract", re.I)
EXCLUDE = re.compile(
    rf"\bbid\b|\brfp\b|request{SP}for{SP}(proposal|qualification)|\blease\b|intergovernmental|\biga\b|data{SP}privacy|"
    rf"student{SP}data|soppa|acceptable{SP}use|dual{SP}credit|affiliation{SP}agreement|construction|purchase|"
    rf"catering|food{SP}service{SP}management|insurance{SP}policy|transportation{SP}(service{SP})?contract|"
    rf"bus{SP}(service|transportation){SP}contract|joint{SP}agreement|cooperative{SP}agreement|vendor|"
    rf"contracts?{SP}(over|in{SP}excess|exceeding|list)|listing{SP}of{SP}contracts|\$25|25,?000|\bfoia\b|"
    rf"athletic|coaching{SP}agreement{SP}form|facility{SP}use|rental|lunch|menu|calendar|handbook|"
    rf"technology{SP}(use|agreement)|device{SP}agreement|chromebook|volunteer|tuition|enrollment|registration", re.I)
NAV_STRONG = re.compile(
    rf"bargain|negotiat|contract|agreement|union|labor|transparen|required{SP}(web{SP})?postings?|public{SP}postings?|"
    rf"mandated|accountability|disclosure|compensation|human{SP}resources|\bhr\b|personnel|business{SP}(office|services)|"
    rf"employee{SP}(resources|information)|staff{SP}(resources|information)|\bfoia\b|freedom{SP}of{SP}information|"
    rf"annual{SP}financial|\baudits?\b|finance{SP}(office|department)|financial{SP}(reports?|information)", re.I)
NAV_MED = re.compile(
    rf"employ|careers|financ|"
    rf"board{SP}(of{SP}education)?|budget|district{SP}(info|information|office)|departments?|administration|about{SP}us", re.I)
NAV_SKIP = re.compile(
    r"^(mailto|tel|javascript|sms):|calendar|lunch|menu|athletic|sports|news|events?\b|photo|gallery|video|login|"
    r"sign-?in|password|facebook|twitter|x\.com|instagram|youtube|linkedin|pinterest|tiktok|translate|"
    r"powerschool|schoology|canvas|clever|skyward|infinitecampus|google\.com/maps|/search|\?(page|p)=\d{2,}|"
    r"\.(jpe?g|png|gif|svg|webp|mp4|mp3|zip|ics|css|js)(\?|$)", re.I)

def is_doc_url(u):
    lu = u.lower()
    return bool(re.search(r"\.(pdf|docx?)(\?|#|$)", lu) or "drive.google.com/file/" in lu or
                "drive.google.com/open" in lu or "docs.google.com/document/" in lu or "downloadpdf" in lu or
                "/browsefile.aspx" in lu or "/fs/resource-manager/view/" in lu or "/file/" in lu and "boarddocs" in lu
                or "/documents/" in lu and "boardbook" in lu or "attachment.aspx" in lu or "download" in lu and "id=" in lu
                or "/public/files/" in lu and "item=" in lu or "//5il.co/" in lu)   # 5il.co = Apptegy/Thrillshare file links

def download_url(u):
    """Turn viewer links into direct-download links."""
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=)([\w-]{20,})", u)
    if m: return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    m = re.search(r"docs\.google\.com/document/d/([\w-]{20,})", u)
    if m: return f"https://docs.google.com/document/d/{m.group(1)}/export?format=pdf"
    return u

def link_text(a, url):
    t = " ".join([a.get_text(" ", strip=True), a.get("title") or "", a.get("aria-label") or ""])
    path = unquote(urlsplit(url).path + " " + urlsplit(url).query)
    return re.sub(r"\s+", " ", t).strip(), re.sub(r"[_\-+/.]", " ", path)

def classify_link(text, path):
    """-> 'cba', 'admin', 'pay', 'asa', 'afr' or None, from a link's words and its address."""
    both = f"{text} {path}"
    if ASA.search(both):
        return "asa"                # Annual Statement of Affairs (105 ILCS 5/10-17): payments to each vendor
    if AFR.search(both) and not re.search(r"request|rfp|proposal|committee|agenda|minutes", text, re.I):
        return "afr"                # audited Annual Financial Report (ISBE Form 50-35) / financial audit
    if PAY.search(both) and not re.search(r"schedule|step|lane", text, re.I):
        return "pay"                # salary & benefits reports (105 ILCS 5/10-20.47), IMRF/TRS compensation reports
    if EXCLUDE.search(text) and not CBA_STRONG.search(text):
        return None
    if CBA_STRONG.search(both):
        return "cba"
    if CONTRACT.search(both) and UNIT.search(both) and not EXCLUDE.search(both):
        return "cba"
    if CONTRACT.search(both) and ADMIN.search(both) and not EXCLUDE.search(both):
        return "admin"
    return None

def nav_score(text, path):
    both = f"{text} {path}"
    if NAV_STRONG.search(both): return 3
    if NAV_MED.search(both): return 2
    return 0

def same_site(u, root):
    a, b = urlsplit(u).hostname or "", urlsplit(root).hostname or ""
    a, b = a.lower().removeprefix("www."), b.lower().removeprefix("www.")
    base = lambda h: ".".join(h.split(".")[-2:])
    return a == b or a.endswith("." + b) or b.endswith("." + a) or base(a) == base(b)

# --------------------------------------------------------------- reading documents
UNIT_KINDS = [
    ("Paraprofessionals", r"para[\s-]?professional|paraeducator|teacher (assistant|aide)|instructional (assistant|aide)|teacher associate"),
    ("Custodial & maintenance", r"custodia|maintenance|building (and|&) grounds|engineers?\b"),
    ("Secretarial & clerical", r"secretar|clerical|office (staff|personnel|professional)|administrative assistant"),
    ("Transportation", r"bus drivers?|transportation (employees|staff|personnel)|drivers and monitors"),
    ("Food service", r"food service|nutrition|cafeteria|lunchroom"),
    ("Support staff", r"support (staff|personnel|professional)|educational support|\besp\b|classified|non-?certified|"
                      r"non-?licensed|non-?certificated|technology|security"),
    ("Teachers", r"teachers?\b|licensed (staff|personnel|employees|professional)|certified (staff|personnel|employees)|"
                 r"certificated|faculty|professional (staff|educators|employees)|education association|nurses?|"
                 r"social workers?|psychologists?|counselors?"),
]

SUBS_RE = re.compile(r"\bsubstitute (teachers?|employees|staff|agreement|collective|contract|cba|unit)|\bsubstitutes\b", re.I)

def recognition_clause(text):
    m = re.search(r"recogni[sz]\w*.{0,900}", text, re.I | re.S)
    return m.group(0) if m else ""

def unit_of(title, text):
    """Which employees a contract covers. The title wins; then the 'recognition' clause; then page one."""
    if title and SUBS_RE.search(title): return "Substitutes"           # a contract just for substitute teachers
    for src in (title, recognition_clause(text), text[:2500]):
        if not src: continue
        hits = [k for k, p in UNIT_KINDS if re.search(p, src, re.I)]
        if not hits: continue
        support = [h for h in hits if h != "Teachers"]
        if "Teachers" in hits and not support: return "Teachers"
        if "Teachers" in hits and src is title: return "Teachers"
        if len(support) == 1: return support[0]
        if set(support) <= {"Custodial & maintenance", "Transportation"}: return "Custodial & maintenance"   # custodians, maintenance and bus drivers
        if support: return "Support staff"
    return "Other / not sure"

UNION_RE = re.compile(
    r"((?:[A-Z][\w.'’&-]*\s+){0,6}?(?:Education Association|Federation of Teachers|Teachers['’]? (?:Association|Union|Council|Federation)|"
    r"Council of Teachers|Support Staff Council|Education Council|Educational Support Professionals|Paraprofessional Council|"
    r"Faculty Association|Teachers['’]? Association,? Inc\.?|Association of (?:Professional|Educational|Classroom)[\w ]{0,30}))", re.S | re.I)
AFFIL_RE = re.compile(r"\b(IEA[-\s]?NEA|IEA|NEA|IFT[-\s]?AFT|IFT|AFT|SEIU|S\.E\.I\.U|Service Employees International Union|AFSCME|"
                      r"Teamsters|IUOE|Operating Engineers)\b", re.I)
LOCAL_RE = re.compile(r"Local(?:\s+No\.?|\s*#|\s+Number)?\s*(\d{2,5})", re.I)

def union_of(text):
    head = re.sub(r"\s+", " ", text[:4000])
    m = UNION_RE.search(head)
    name = ""
    if m:
        name = re.split(r"\b(?:between|and|with|by|agreement|contract|of education of[^,]*?)\b", m.group(1), flags=re.I)[-1]
        name = re.sub(r"^(?:(?:of|the|an?|and)\s+)+", "", name.strip(" ,.\n"), flags=re.I).strip()
        if name.isupper() or name.islower(): name = name.title().replace(" Of ", " of ").replace("'S", "'s")
    loc = LOCAL_RE.search(head)
    aff = AFFIL_RE.search(head)
    parts = [name] if name else []
    if loc: parts.append(f"Local {loc.group(1)}")
    if aff:
        a = aff.group(1).upper().replace(" ", "-")
        a = "SEIU" if a.startswith(("S.E", "SERVICE")) else "IUOE" if a.startswith("OPERATING") else a
        a = {"TEAMSTERS": "Teamsters"}.get(a, a)
        if not name or a not in name.upper(): parts.append(a)
    return ", ".join(parts)[:120]

YEAR_RANGE = re.compile(r"(?<!\d)((?:19|20)\d\d)\s*(?:[-–—/_]|to|through|thru|until)\s*(?:[A-Z][a-z]+\.?\s+\d{1,2},?\s+)?((?:19|20)?\d\d)(?!\d)", re.I)

def years_of(title, text, now_year):
    """First and last year a contract covers, e.g. (2025, 2030); None if it can't be told."""
    for src in (title, re.sub(r"\s+", " ", text[:3500])):
        if not src: continue
        spans = []
        for a, b in YEAR_RANGE.findall(src):
            a = int(a); b = int(b) if len(b) == 4 else (a // 100) * 100 + int(b)
            if 1990 <= a <= now_year + 2 and a < b <= a + 8: spans.append((a, b))
        if spans:
            return [min(s[0] for s in spans), max(s[1] for s in spans)]
        if src is title:
            ys = sorted({int(y) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", src) if 1995 <= int(y) <= now_year + 8})
            if len(ys) >= 2 and ys[-1] - ys[0] <= 8: return [ys[0], ys[-1]]
    return None

def confirms_cba(text):
    head = text[:12000]
    return bool(re.search(r"agreement|contract", head, re.I) and
                re.search(r"association|federation|union|local\s*#?\s*\d|bargaining|council|seiu|afscme|teamsters", head, re.I) and
                re.search(r"board of education|school district|district no|board", head, re.I))

def confirms_afr(text):
    head = text[:40000]
    return bool(re.search(r"annual financial report|independent auditor|statement of revenues|fund balances?|basic financial statements", head, re.I))

def confirms_admin(text):
    head = text[:8000]
    return bool(re.search(r"superintendent|principal|administrator", head, re.I) and re.search(r"contract|agreement", head, re.I))

def pdf_text(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    pages = []
    for i, p in enumerate(r.pages):
        if i >= 400: break
        try: pages.append(p.extract_text() or "")
        except Exception: pages.append("")
    return "\f".join(pages), len(r.pages)

def doc_text(data, ctype):
    if data[:4] == b"%PDF" or "pdf" in (ctype or ""):
        return pdf_text(data)
    if data[:2] == b"PK" and b"word/" in data[:4000]:
        import zipfile
        z = zipfile.ZipFile(io.BytesIO(data))
        xml = z.read("word/document.xml").decode("utf8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return htmlmod.unescape(re.sub(r"<[^>]+>", "", xml)), 0
    if data[:2] == b"PK" and b"xl/" in data[:4000]:          # Excel (some Statements of Affairs are posted as .xlsx)
        import zipfile
        from reportcard import _rows, _shared, _sheets
        z = zipfile.ZipFile(io.BytesIO(data)); ss = _shared(z); lines = []
        for _, path in _sheets(z):
            for vals in _rows(z, path, ss):
                cells = [str(v) for _, v in sorted(vals.items(), key=lambda kv: (len(kv[0]), kv[0])) if v not in (None, "")]
                cells = [f"{float(c):,.2f}" if re.fullmatch(r"-?\d+\.\d+|\d{5,}", c) else c for c in cells]
                lines.append(" ".join(cells))
                if len(lines) > 60000: break
        return "\n".join(lines), 0
    return "", 0

def title_of(text, fallback):
    lines = [l.strip() for l in text[:2500].splitlines() if len(l.strip()) > 3]
    head = " ".join(lines[:12])
    return re.sub(r"\s+", " ", head)[:160] or fallback

# --------------------------------------------------------------- the crawl
class Site:
    def __init__(self, sess):
        self.s = sess
        self.foia = (0, "")
        self.robots = {}
        self.lock = threading.Lock()

    def allowed(self, url):
        host = urlsplit(url).scheme + "://" + (urlsplit(url).netloc or "")
        rp = self.robots.get(host)
        if rp is None:
            rp = robotparser.RobotFileParser()
            try:
                r = self.s.get(host + "/robots.txt", timeout=10, headers=UA)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except requests.RequestException:
                rp.parse([])
            self.robots[host] = rp
        return rp.can_fetch(UA["User-Agent"], url)

    def page(self, url):
        r = self.s.get(url, timeout=PAGE_TIMEOUT, headers=UA, allow_redirects=True)
        ct = r.headers.get("content-type", "")
        self.last = f"HTTP {r.status_code}" if r.status_code >= 400 else ("not a web page" if "html" not in ct else "")
        if r.status_code >= 400 or "html" not in ct: return None, r.url
        return r.text[:3_000_000], r.url

FALLBACK_PATHS = ["/staff/human-resources", "/human-resources", "/departments/human-resources", "/district/human-resources",
                  "/about-us/human-resources", "/hr", "/page/human-resources", "/o/district/page/human-resources",
                  "/collective-bargaining-agreements", "/negotiated-agreements", "/district/transparency", "/transparency",
                  "/board-of-education/transparency", "/district/collective-bargaining-agreements"]

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
FOIA_WORDS = re.compile(r"\bfoia\b|freedom\s+of\s+information", re.I)

def cf_email(hexstr):
    """Cloudflare hides addresses as hex with a one-byte key."""
    try:
        b = bytes.fromhex(hexstr); return "".join(chr(c ^ b[0]) for c in b[1:])
    except Exception:
        return ""

def foia_emails(soup, page_hint):
    """-> [(score, email)] for addresses on a page that look like the FOIA officer's."""
    out = []
    def add(e, ctx):
        e = e.strip().strip(".").lower()
        if not EMAIL.fullmatch(e) or re.search(r"\.(png|jpe?g|gif|svg|webp)$|example\.|sentry|wixpress|godaddy", e): return
        sc = 10 if "foia" in e.split("@")[0] else 6 if FOIA_WORDS.search(ctx) else 3 if page_hint else 0
        if sc: out.append((sc, e))
    for a in soup.find_all("a", href=True):
        h = a["href"]
        e = h[7:].split("?")[0] if h.lower().startswith("mailto:") else cf_email(h.split("#", 1)[1]) if "email-protection#" in h else ""
        if e:
            box = a.find_parent(["p", "li", "td"]) or a.parent
            ctx = box.get_text(" ", strip=True) if box else ""
            if len(ctx) > 400 or len(EMAIL.findall(ctx)) > 1: ctx = ""   # a big block or a list of contacts: not specific
            add(e, ctx)
    for sp in soup.select("[data-cfemail]"):
        e = cf_email(sp.get("data-cfemail", ""))
        box = sp.find_parent(["p", "li", "td"])
        ctx = box.get_text(" ", strip=True) if box else ""
        add(e, ctx if len(ctx) <= 400 else "")
    text = soup.get_text(" ", strip=True)
    prev_end = 0
    for m in EMAIL.finditer(text):                    # words between the previous address and this one
        add(m.group(0), text[max(prev_end, m.start() - 160): m.start()])
        prev_end = m.end()
    return out

def find_links(site, home, max_pages=MAX_PAGES):
    """Read up to max_pages pages of a district site, most promising first.
    -> ({doc url: {"t": link text, "on": page, "k": 'cba'|'admin'}}, pages read, error or '')"""
    import heapq
    queue, seen, docs, n, err = [(0, 0, home)], {home}, {}, 0, ""
    while queue and n < max_pages:
        _, depth, url = heapq.heappop(queue)
        if not site.allowed(url): continue
        try:
            html, final = site.page(url)
        except requests.RequestException as e:
            if n == 0: err = f"website unreachable ({type(e).__name__})"
            continue
        n += 1
        if n == 1 and (not html or html.count("<a ") < 5):
            # home page refused or built by script: also try the usual staff / HR / contracts pages directly
            if not html: err = f"home page not readable ({getattr(site, 'last', '') or 'no links'})"
            for p in FALLBACK_PATHS:
                fu = urljoin(home, p)
                if fu not in seen: seen.add(fu); heapq.heappush(queue, (-3, 1, fu))
        if not html: continue
        soup = BeautifulSoup(html, "html.parser")
        ptitle = soup.title.get_text(" ", strip=True) if soup.title else ""
        hot_page = bool(NAV_STRONG.search(unquote(urlsplit(final).path) + " " + ptitle))
        try:
            for sc, e in foia_emails(soup, bool(FOIA_WORDS.search(unquote(urlsplit(final).path) + " " + ptitle))):
                if sc > site.foia[0]: site.foia = (sc, e)
        except Exception:
            pass
        # a page that is itself the contracts page (e.g. "Negotiated Agreements") may label links just "TEACHERS"
        cba_page = bool(re.search(r"negotiat|bargain|union contract|labor (contract|agreement)|collectiv|employee (contracts|agreements)",
                                  unquote(urlsplit(final).path) + " " + ptitle, re.I))
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith("#") or NAV_SKIP.search(href): continue
            u = urldefrag(urljoin(final, href))[0]
            if not u.startswith("http"): continue
            text, path = link_text(a, u)
            kind = classify_link(text, path)
            if not kind and hot_page and is_doc_url(u) and not EXCLUDE.search(text) and (
                    CONTRACT.search(f"{text} {path}") or cba_page and (UNIT.search(text) or re.search(r"aides?|staff|employees|supervisors|drivers", text, re.I))):
                # e.g. "ECCFA Contract 2026-2028" on an HR page: keep it if its text reads like a union contract
                docs.setdefault(u, {"t": text or path.strip()[:120], "on": final, "k": "cba", "weak": True})
                continue
            if kind and is_doc_url(u):
                if u not in docs or len(text) > len(docs[u]["t"]):
                    docs[u] = {"t": text or path.strip()[:120], "on": final, "k": kind}
                continue
            if u in seen or depth + 1 > MAX_DEPTH or not same_site(u, home) or is_doc_url(u): continue
            if NAV_SKIP.search(text): continue
            sc = 5 if kind else nav_score(text, path)
            if sc == 0 and depth >= 1: continue
            seen.add(u)
            heapq.heappush(queue, (-sc + depth, depth + 1, u))
    if docs and err.startswith("home page"): err = ""
    return docs, n, err

def fetch_doc(sess, url, prev):
    """Download a document unless the server says it hasn't changed. -> (bytes or None, headers, status)"""
    h = dict(UA)
    if prev and prev.get("et"): h["If-None-Match"] = prev["et"]
    if prev and prev.get("lm"): h["If-Modified-Since"] = prev["lm"]
    r = sess.get(download_url(url), headers=h, timeout=90, stream=True, allow_redirects=True)
    if r.status_code == 304: return None, r.headers, 304
    if r.status_code >= 400: return None, r.headers, r.status_code
    buf = io.BytesIO()
    for chunk in r.iter_content(1 << 16):
        buf.write(chunk)
        if buf.tell() > MAX_DOC_BYTES: raise RuntimeError("document too large")
    data = buf.getvalue()
    if data[:200].lstrip().lower().startswith((b"<!doctype html", b"<html")):
        # a viewer page, not a file; look for a direct file link on it once
        m = re.search(rb'href="([^"]+\.pdf[^"]*)"', data, re.I)
        if m:
            r2 = sess.get(urljoin(r.url, htmlmod.unescape(m.group(1).decode())), headers=UA, timeout=90)
            if r2.ok and r2.content[:4] == b"%PDF": return r2.content, r2.headers, 200
        return None, r.headers, 415
    return data, r.headers, 200

def text_path(h):
    return DATA / "text" / f"{h[:16]}.txt.gz"

def relabel(prev, now_year):
    """Re-read a stored contract's labels with the current rules (so rule fixes reach old entries too)."""
    if prev.get("src") == "manual" or not prev.get("h") or not text_path(prev["h"]).exists():
        return prev
    text = gzip.decompress(text_path(prev["h"]).read_bytes()).decode("utf-8", "ignore")
    t = prev.get("t", "")
    if prev.get("k") in ("pay", "asa", "afr"): return prev
    return dict(prev, unit="Administrator" if prev.get("k") == "admin" else unit_of(t, text),
                un=union_of(text) if prev.get("k") == "cba" else "", y=years_of(t, text, now_year) or prev.get("y"))

def manual_stub(url, info, now_year, err):
    """A hand-added link that couldn't be downloaded right now (some sites block cloud servers): still list it."""
    t = info.get("t") or url.rsplit("/", 1)[-1]
    return {"u": url, "t": t[:160], "k": info.get("k", "cba"), "unit": info.get("unit") or unit_of(t, ""),
            "un": info.get("un", ""), "y": years_of(t, "", now_year), "h": "", "pg": 0, "txt": False, "on": "",
            "first": today(), "chg": "", "seen": "", "src": "manual", "err": err}

def check_doc(sess, url, info, prev, now_year):
    """-> doc record (new or carried forward) or None if it turns out not to be a contract."""
    data, hdrs, status = fetch_doc(sess, url, prev)
    if status == 304 and prev:
        return dict(relabel(prev, now_year), seen=today())
    if data is None:
        if prev: return dict(prev, seen=prev.get("seen"), err=f"HTTP {status}")
        return manual_stub(url, info, now_year, f"HTTP {status}") if info.get("manual") else None
    h = hashlib.sha256(data).hexdigest()
    if prev and prev.get("h") == h:
        return dict(relabel(prev, now_year), seen=today(), et=hdrs.get("etag", ""), lm=hdrs.get("last-modified", ""))
    try:
        text, pages = doc_text(data, hdrs.get("content-type", ""))
    except Exception:
        text, pages = "", 0
    has_text = len(text.strip()) > 400
    kind = info.get("k", "cba")
    if info.get("weak") and not (has_text and confirms_cba(text)):
        return None
    if has_text and not info.get("manual"):
        if kind == "cba" and not confirms_cba(text):
            if confirms_admin(text) and ADMIN.search(text[:3000]): kind = "admin"
            else: return None
        if kind == "admin" and not confirms_admin(text): return None
        if kind == "afr" and not confirms_afr(text): return None
    t = info.get("t") or ""
    if len(t) < 8 or re.fullmatch(r"(click here|here|download|view|pdf|link|open)\W*", t, re.I):
        t = title_of(text, t or url.rsplit("/", 1)[-1])
    elif has_text and not info.get("manual") and not re.search(r"agreement|contract|cba|bargain|schedule|memorandum|\bmou\b", t, re.I):
        t = f"{t} – {title_of(text, '')}"           # e.g. "Faculty" -> "Faculty – Agreement between ..."
    rec = {
        "u": url, "t": t[:160], "k": kind,
        "unit": info.get("unit") or ("Administrator" if kind == "admin" else "Salary & benefits report" if kind == "pay"
                                     else "Annual Statement of Affairs" if kind == "asa"
                                     else "Annual Financial Report" if kind == "afr"
                                     else unit_of(t, text)),
        "un": info.get("un") or (union_of(text) if kind == "cba" else ""),
        "y": years_of(t, text, now_year), "h": h, "pg": pages, "txt": bool(has_text),
        "on": info.get("on", ""), "first": (prev or {}).get("first") or today(),
        "chg": today() if (prev or {}).get("h") else (prev or {}).get("chg") or today(), "seen": today(),
        "et": hdrs.get("etag", ""), "lm": hdrs.get("last-modified", ""),
    }
    if info.get("manual"): rec["src"] = "manual"
    if has_text:
        text_path(h).write_bytes(gzip.compress(text.encode("utf-8"), 9))
    return rec

MANUAL_KINDS = {"afr": ("afr", "Annual Financial Report"), "annual financial report": ("afr", "Annual Financial Report"),
                "acfr": ("afr", "Annual Financial Report"), "asa": ("asa", "Annual Statement of Affairs"),
                "annual statement of affairs": ("asa", "Annual Statement of Affairs"), "pay": ("pay", "Salary & benefits report"),
                "salary & benefits report": ("pay", "Salary & benefits report"),
                "superintendent": ("admin", "Administrator"), "administrator": ("admin", "Administrator")}

def load_manual():
    """data/contracts_manual.csv: district,url,title,unit,union (district = NCES id, RCDTS, or exact name)."""
    p = DATA / "contracts_manual.csv"
    out = {}
    if not p.exists(): return out
    dist = load("districts.json", {})
    by_rc = {v["rc"]: k for k, v in dist.items()}
    by_name = {v["n"].lower(): k for k, v in dist.items()}
    rows = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.lstrip().startswith("#")]
    for r in csv.DictReader(rows):
        key = (r.get("district") or "").strip()
        g = key if key in dist else by_rc.get(key.upper()) or by_name.get(key.lower())
        if not g or not (r.get("url") or "").startswith("http"):
            log(f"  contracts_manual.csv: skipped row {r}"); continue
        unit = (r.get("unit") or "").strip()
        kind, unit = MANUAL_KINDS.get(unit.lower(), ("cba", unit))     # unit "AFR", "ASA" or "Pay" adds a financial report
        out.setdefault(g, {})[r["url"].strip()] = {"t": (r.get("title") or "").strip(), "unit": unit,
                                                   "un": (r.get("union") or "").strip(), "k": kind, "manual": True, "on": ""}
    return out

_FOIA = None
def foia_manual():
    """data/foia_manual.csv: district,email - FOIA addresses entered by hand (win over what the crawl finds)."""
    global _FOIA
    if _FOIA is None:
        _FOIA = {}
        p = DATA / "foia_manual.csv"
        if p.exists():
            for line in p.read_text(encoding="utf8").splitlines():
                parts = [x.strip() for x in line.split(",")]
                if len(parts) >= 2 and parts[0].isdigit() and "@" in parts[1]: _FOIA[parts[0]] = parts[1]
    return _FOIA

def crawl_district(g, site_url, prev, manual, now_year, max_pages=MAX_PAGES):
    sess = requests.Session()
    site = Site(sess)
    found, pages, err = ({}, 0, "") if not site_url else find_links(site, site_url, max_pages)
    if not site_url: err = "no website on file"
    found.update(manual)
    prev_docs = {d["u"]: d for d in (prev or {}).get("docs", [])}
    docs, events = [], []
    for u, info in found.items():
        p = prev_docs.get(u)
        try:
            rec = check_doc(sess, u, info, p, now_year)
        except Exception as e:
            rec = dict(p, err=str(e)[:120]) if p else (manual_stub(u, info, now_year, type(e).__name__) if info.get("manual") else None)
        if not rec: continue
        rec = {k: v for k, v in rec.items() if k != "gone"}   # linked again -> no longer 'removed'
        if info.get("manual"):
            rec["src"] = "manual"
            if info.get("t"): rec["t"] = info["t"][:160]          # the title typed in contracts_manual.csv wins
            if not rec.get("y"): rec["y"] = years_of(rec.get("t", ""), "", now_year)   # e.g. a scanned contract with the years in its typed title
            if info.get("unit") and info.get("k", "cba") == "cba": rec["unit"] = info["unit"]   # so does the employee group
            if info.get("un"): rec["un"] = info["un"]
        if rec.get("k") == "afr": pass                      # financial reports aren't contract news
        elif not p: events.append(("new", rec))
        elif p.get("h") and p.get("h") != rec.get("h"): events.append(("updated", rec))
        docs.append(rec)
    # contracts that are no longer linked: keep for a while, marked, so members can still see what was there
    for u, p in prev_docs.items():
        if u in found: continue
        if not p.get("gone"):
            if p.get("k") != "afr": events.append(("removed", p))
            p = dict(p, gone=today())
        age = (time.mktime(time.strptime(today(), "%Y-%m-%d")) - time.mktime(time.strptime(p["gone"], "%Y-%m-%d"))) / 86400
        if age <= KEEP_REMOVED_DAYS and not err: docs.append(p)
        elif err: docs.append(p)            # the site was down: don't drop anything
    # the same file posted twice (e.g. two links) -> list once
    uniq, seen_h = [], set()
    for d in sorted(docs, key=lambda d: (bool(d.get("gone")), -(d.get("y") or [0, 0])[1])):
        if d.get("h") and d["h"] in seen_h: continue
        seen_h.add(d.get("h")); uniq.append(d)
    foia = foia_manual().get(g) or (site.foia[1] if site.foia[0] >= 6 else (prev or {}).get("foia", ""))
    out = {"w": site_url, "chk": today(), "pages": pages, "err": err, "docs": uniq}
    if foia: out["foia"] = foia
    return out, events

def update_contracts(meta, dry=False, only=None, workers=12, max_pages=MAX_PAGES):
    dist = load("districts.json", {})
    sites = load("websites.json", {})
    old = load("contracts.json", {"d": {}})
    manual = load_manual()
    ids = [g for g in dist if not only or g in only]
    now_year = int(today()[:4])
    out_d = dict(old.get("d", {}))
    changes = load("changes.json", [])
    lock = threading.Lock()
    done = [0]

    def work(g):
        w = (sites.get(g) or {}).get("u", "")
        rec, ev = crawl_district(g, w, out_d.get(g), manual.get(g, {}), now_year, max_pages)
        with lock:
            out_d[g] = rec
            for kind, d in ev:
                changes.insert(0, {"d": today(), "id": g, "n": dist[g]["n"], "kind": kind, "t": d.get("t", ""),
                                   "u": d.get("u", ""), "unit": d.get("unit", ""), "y": d.get("y")})
            done[0] += 1
            if done[0] % 50 == 0: log(f"  {done[0]}/{len(ids)} districts checked")

    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda g: _safe(work, g), ids))
    # remove saved text no longer used by any contract
    used = {text_path(d["h"]).name for v in out_d.values() for d in v.get("docs", []) if d.get("h")}
    if not dry and not only:
        for f in (DATA / "text").glob("*.txt.gz"):
            if f.name not in used: f.unlink()
    n_docs = sum(len(v["docs"]) for v in out_d.values())
    n_with = sum(1 for v in out_d.values() if any(d.get("k") == "cba" and not d.get("gone") for d in v["docs"]))
    new_ev = [c for c in changes if c["d"] == today()]
    if not dry:
        save("contracts.json", {"checked": today(), "d": out_d})
        save("changes.json", changes[:400])
        write_feed(changes[:60], changes[:400])
    meta["contracts_checked"] = today()
    meta["contracts_found"] = n_docs
    meta["districts_with_contracts"] = n_with
    out = [f"Contracts: checked {len(ids)} districts; {n_with} have a contract on file ({n_docs} documents)"]
    if new_ev:
        out.append(f"Contracts: {sum(c['kind']=='new' for c in new_ev)} new, {sum(c['kind']=='updated' for c in new_ev)} updated, "
                   f"{sum(c['kind']=='removed' for c in new_ev)} no longer posted")
    return out

def _safe(fn, g):
    try: fn(g)
    except Exception as e: log(f"  {g}: {type(e).__name__}: {e}")

WSTU_IDS = {"1704020","1704050","1706450","1710200","1713940","1713970","1714100","1715780","1707170","1722740",
            "1723850","1724330","1726880","1732910","1733990","1734770"}

def _feed_xml(items, title, fid):
    from xml.sax.saxutils import escape as x
    verb = {"new": "New contract posted", "updated": "Contract updated", "removed": "Contract no longer posted"}
    ents = []
    for i, c in enumerate(items):
        yrs = f" ({c['y'][0]}–{c['y'][1]})" if c.get("y") else ""
        ents.append(
            f"<entry><title>{x(verb.get(c['kind'], c['kind']))}: {x(c['n'])}{x(yrs)}</title>"
            f"<id>tag:il-contracts,{c['d']}:{x(c['id'])}:{i}:{hashlib.md5(c['u'].encode()).hexdigest()[:10]}</id>"
            f"<updated>{c['d']}T12:00:00Z</updated><link href=\"{x(c['u'])}\"/>"
            f"<summary>{x(c.get('unit') or '')} — {x(c.get('t') or '')}</summary></entry>")
    return ('<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">'
            f"<title>{x(title)}</title>"
            f"<id>tag:il-contracts,{x(fid)}</id><updated>{today()}T12:00:00Z</updated>" + "".join(ents) + "</feed>\n")

def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")

def write_feed(items, all_items=None):
    """Atom feeds of contract changes, so members can follow them in any feed reader or by email:
    data/feed.xml (everything), data/feeds/county-<name>.xml, data/feeds/union-<affiliation>.xml, data/feeds/wstu.xml."""
    (DATA / "feed.xml").write_text(_feed_xml(items, "Illinois school district contracts: recent changes", "feed"), encoding="utf-8")
    all_items = all_items or items
    try:
        D = json.loads((DATA / "districts.json").read_text(encoding="utf-8"))
        C = json.loads((DATA / "contracts.json").read_text(encoding="utf-8")).get("d", {})
    except Exception:
        return
    fd = DATA / "feeds"; fd.mkdir(exist_ok=True)
    groups = {}
    for c in all_items:
        g = c.get("id"); v = D.get(g, {})
        if v.get("c"): groups.setdefault(("county-" + _slug(v["c"]), f"{v['c']} County school contracts: recent changes"), []).append(c)
        affs = {d.get("aff") for d in C.get(g, {}).get("docs", []) if d.get("aff")}
        for a in affs: groups.setdefault(("union-" + _slug(a), f"{a} school contracts in Illinois: recent changes"), []).append(c)
        if g in WSTU_IDS: groups.setdefault(("wstu", "WSTU Local 571 affiliated councils: contract changes"), []).append(c)
    for (name, title), its in groups.items():
        (fd / f"{name}.xml").write_text(_feed_xml(its[:60], title, name), encoding="utf-8")

# --------------------------------------------------------------- district websites
ISBE_DIR_PAGE = "https://www.isbe.net/Pages/Data-Analysis-Directories.aspx"
NCES_DETAIL = "https://nces.ed.gov/ccd/districtsearch/district_detail.asp?ID2={}"

def clean_site(u):
    u = (u or "").strip()
    if not u or u.lower() in ("n/a", "none", "-"): return ""
    if not re.match(r"https?://", u, re.I): u = "https://" + u.lstrip("/")
    return u.rstrip("/") + "/"

def nces_website(html):
    soup = BeautifulSoup(html, "html.parser")
    for el in soup.find_all(string=re.compile(r"Website", re.I)):
        a = el.find_next("a", href=True)
        if a:      # NCES links through its own /transfer.asp?location=... page; the link text is the address
            t = a.get_text(strip=True)
            m = re.search(r"location=([^&]+)", a["href"])
            u = t if t.lower().startswith("http") else (unquote(m.group(1)) if m else a["href"])
            if u and "nces.ed.gov" not in u and not u.startswith("/"):
                return u
    return ""

def isbe_directory_sites(xls_bytes):
    """{RCDTS: website} from ISBE's Directory of Educational Entities, if it has a website column."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(xls_bytes), read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        hdr = None
        for r in rows:
            cells = [str(c or "").strip().lower() for c in r]
            if any("web" in c or c in ("url", "website") for c in cells) and any("rcdts" in c or c in ("region-2", "region") for c in cells):
                hdr = cells; break
        if not hdr: continue
        wi = next(i for i, c in enumerate(hdr) if "web" in c or c in ("url", "website"))
        ri = next((i for i, c in enumerate(hdr) if "rcdts" in c), None)
        for r in rows:
            if ri is None or not r[ri]: continue
            rc = re.sub(r"[^0-9A-Z]", "", str(r[ri]).upper())[:13]
            if r[wi]: out[rc] = clean_site(str(r[wi]))
    return out

def update_websites(meta, dry=False, refresh_days=365):
    """Fill in data/websites.json. Order: data/websites.csv (by hand) > ISBE directory > NCES district page."""
    dist = load("districts.json", {})
    sites = load("websites.json", {})
    by_rc = {v["rc"]: k for k, v in dist.items()}
    manual = {}
    p = DATA / "websites.csv"
    if p.exists():
        rows = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.lstrip().startswith("#")]
        for r in csv.DictReader(rows):
            k = (r.get("district") or "").strip()
            g = k if k in dist else by_rc.get(k.upper())
            if g and r.get("url"): manual[g] = clean_site(r["url"])
    isbe = {}
    try:
        html = get(ISBE_DIR_PAGE).text
        links = re.findall(r'(/Documents/(\d{4})-\d{2}-Directory-Ed-Entities\.xlsx)', html, re.I)
        if links:
            path = max(links, key=lambda x: int(x[1]))[0]
            isbe = isbe_directory_sites(get("https://www.isbe.net" + path, timeout=300).content)
            log(f"  ISBE directory: {len(isbe)} websites")
    except Exception as e:
        log(f"  ISBE directory not used: {e}")
    cutoff = time.time() - refresh_days * 86400
    n_new = 0
    for g, v in dist.items():
        cur = sites.get(g) or {}
        if g in manual:
            sites[g] = {"u": manual[g], "src": "manual", "chk": today()}; continue
        if v["rc"] in isbe:
            if cur.get("u") != isbe[v["rc"]]: n_new += 1
            sites[g] = {"u": isbe[v["rc"]], "src": "isbe", "chk": today()}; continue
        stale = not cur.get("chk") or time.mktime(time.strptime(cur["chk"], "%Y-%m-%d")) < cutoff
        if (not cur.get("u") or stale) and re.fullmatch(r"\d{7}", g):
            try:
                u = clean_site(nces_website(get(NCES_DETAIL.format(g), tries=2, timeout=30).text))
                if u:
                    if cur.get("u") != u: n_new += 1
                    sites[g] = {"u": u, "src": "nces", "chk": today()}
                else:
                    sites[g] = dict(cur, chk=today())
            except Exception as e:
                log(f"  NCES {g}: {e}")
            time.sleep(0.5)
    if not dry: save("websites.json", sites, pretty=True)
    missing = [dist[g]["n"] for g in dist if not (sites.get(g) or {}).get("u")]
    meta["websites"] = len(dist) - len(missing)
    out = [f"Websites: {len(dist) - len(missing)} of {len(dist)} districts on file" + (f" ({n_new} new or changed)" if n_new else "")]
    if missing: out.append(f"Websites: none found for {len(missing)} districts — add them to data/websites.csv: " + "; ".join(missing[:6]))
    return out
