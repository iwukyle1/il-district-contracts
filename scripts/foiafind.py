"""foia  Find each district's Freedom of Information officer email (and online FOIA portal, if any).

The weekly crawl notices FOIA addresses on the pages it happens to read. This job looks on purpose: it opens the
district's home page, follows links that mention FOIA / Freedom of Information, tries the usual FOIA page addresses,
and keeps the address that reads most like the FOIA officer's. Online request portals (JustFOIA, GovQA,
NextRequest, ...) are kept too. Results go into data/contracts.json ("foia", "foiaurl") for districts missing them;
data/foia_manual.csv still wins.
"""
import concurrent.futures as cf, re, threading
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from common import load, log, save
from contracts import FOIA_WORDS, UA, Site, foia_emails, foia_manual, same_site

PATHS = ["/foia", "/page/foia", "/page/freedom-of-information-act", "/page/freedom-of-information-act-foia",
         "/freedom-of-information", "/freedom-of-information-act", "/district/foia", "/about/foia", "/about-us/foia",
         "/district/freedom-of-information-act", "/our-district/foia", "/o/district/page/foia", "/community/foia",
         "/departments/foia", "/board-of-education/foia", "/board/foia"]
PORTAL = re.compile(r"justfoia\.com|govqa\.us|nextrequest\.com|mycusthelp\.com|foia-?center|/foia/request|"
                    r"forms\.gle|docs\.google\.com/forms|jotform\.com|formstack", re.I)

def find(g, home):
    sess = requests.Session(); site = Site(sess)
    best, portal, seen, todo = (0, ""), "", set(), [home] + [urljoin(home, p) for p in PATHS]
    n = 0
    while todo and n < 14:
        u = todo.pop(0)
        if u in seen: continue
        seen.add(u)
        try:
            html, final = site.page(u)
        except requests.RequestException:
            continue
        if not html: continue
        n += 1
        soup = BeautifulSoup(html, "html.parser")
        title = (soup.title.get_text(" ", strip=True) if soup.title else "") + " " + urlsplit(final).path
        hint = bool(FOIA_WORDS.search(title))
        for sc, e in foia_emails(soup, hint):
            same = same_site("https://" + e.split("@")[1], home)
            sc += 2 if same else -4
            if sc > best[0]: best = (sc, e)
        for a in soup.find_all("a", href=True):
            t = " ".join([a.get_text(" ", strip=True), a.get("title") or "", a["href"]])
            h = urljoin(final, a["href"].strip())
            if not h.startswith("http"): continue
            if FOIA_WORDS.search(t) or PORTAL.search(h) and hint:
                if PORTAL.search(h) and not portal: portal = h
                elif same_site(h, home) and h not in seen and not re.search(r"\.(pdf|docx?)(\?|$)", h, re.I):
                    todo.insert(0, h)
        if best[0] >= 12: break
    return (best[1] if best[0] >= 6 else ""), portal

def update_foia(meta, dry=False, only=None, workers=12):
    dist = load("districts.json", {}); sites = load("websites.json", {})
    con = load("contracts.json", {"d": {}}); man = foia_manual()
    ids = [g for g in dist if (not only or g in only) and g not in man and not (con["d"].get(g) or {}).get("foia")]
    lock, found = threading.Lock(), [0, 0]
    def work(g):
        w = (con["d"].get(g) or {}).get("w") or (sites.get(g) or {}).get("u", "")
        if not w: return
        try: e, p = find(g, w)
        except Exception as ex:
            log(f"  {g}: {type(ex).__name__}: {ex}"); return
        with lock:
            rec = con["d"].setdefault(g, {"w": w, "docs": []})
            if e: rec["foia"] = e; found[0] += 1
            if p: rec["foiaurl"] = p; found[1] += 1
    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(work, ids))
    if not dry: save("contracts.json", con)
    return [f"FOIA contacts: looked at {len(ids)} districts; found {found[0]} email addresses and {found[1]} online request forms"]
