"""conferences  Which athletic conference each high school district (and unit district) belongs to.

Districts often name the other members of their athletic conference as their comparables at the table, so the
site offers them as a one-click comparison group.

Sources (all public, refreshed weekly):
  Conference membership  SuiteTeams' Illinois conference directory (https://www.suiteteams.org/illinois/conferences):
                         each conference's member schools, and each school's page for its town.
                         If that site can't be read, Wikipedia's "List of Illinois High School Association member conferences" and each current
                         conference's article (member school and town tables), read through the Wikipedia API.
                         (IHSA's own school pages no longer load outside a browser.)
  School -> district     ISBE Directory of Educational Entities (updated nightly), matched on town and school name
                         https://www.isbe.net/Pages/Data-Analysis-Directories.aspx

Writes data/conferences.json:
  {"made", "c": {conference: [NCES district ids]}, "d": {NCES id: [conference, ...]}, "s": {NCES id: [schools]},
   "unmatched": [member schools that couldn't be tied to a public district (mostly private schools)]}
"""
import io, re, time

import requests
from bs4 import BeautifulSoup

from common import UA, get, load, log, save, today

WIKI_API = "https://en.wikipedia.org/w/api.php"
LIST_PAGE = "List of Illinois High School Association member conferences"
ISBE_DIR_PAGE = "https://www.isbe.net/Pages/Data-Analysis-Directories.aspx"
STOP = set("high school schools hs community consolidated township twp unit district dist cusd chsd thsd sd cud no the "
           "of and academy campus senior jr junior sr center il illinois".split())
HS_TYPES = ("High School", "Unit (K-12)")
SUITE = "https://www.suiteteams.org"
PRIVATE = re.compile(r"catholic|christian|lutheran|\bprep\b|preparatory|\bst\.? |saint |notre dame|marist|marian|"
                     r"benet|montini|mooseheart|baptist|adventist|hebrew|jewish|islamic|yeshiva|seminary|\bmath(ematics)? and science academy", re.I)

def _words(s):
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower().replace("&", " and ").replace("-", " ").replace(".", " "))
    return {w for w in s.split() if w and w not in STOP and not w.isdigit()}

def _norm_city(s):
    s = re.sub(r"\(.*?\)|,.*", "", s or "").strip().lower()
    s = re.sub(r"^st\.? ", "saint ", s); s = re.sub(r"^mt\.? ", "mount ", s)
    return re.sub(r"[^a-z]", "", s)

# ------------------------------------------------------------------ Wikipedia
def _wiki_html(title):
    for i in range(3):
        try:
            r = requests.get(WIKI_API, headers=UA, timeout=60, params={"action": "parse", "page": title, "prop": "text",
                             "redirects": 1, "format": "json", "formatversion": 2})
            if r.status_code == 200:
                j = r.json()
                if "parse" in j: return j["parse"]["title"], j["parse"]["text"]
                return None, None
        except requests.RequestException: pass
        time.sleep(5 * (i + 1))
    return None, None

def _conference_titles():
    _, html = _wiki_html(LIST_PAGE)
    if not html: raise RuntimeError("Wikipedia's list of IHSA conferences didn't load")
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for h in soup.find_all(["h2", "h3"]):
        if not re.search(r"current", h.get_text(), re.I): continue
        node = h.find_parent("div", class_="mw-heading") or h
        for sib in node.find_next_siblings():
            if sib.name in ("h2", "h3") or (sib.name == "div" and "mw-heading" in (sib.get("class") or [])): break
            for a in sib.find_all("a", href=True):
                t = a.get("title") or ""
                if a["href"].startswith("/wiki/") and "redlink" not in a["href"] and not t.startswith(("Illinois High School Association", "List of")):
                    out.append(t)
        break
    return list(dict.fromkeys(out))

def _members(html):
    """(school, town) rows from the member tables that come before any 'Former' / 'Previous' section."""
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for el in soup.find_all(["h2", "h3", "table"]):
        if el.name in ("h2", "h3"):
            if re.search(r"former|previous|past|timeline", el.get_text(), re.I): break
            continue
        if "wikitable" not in (el.get("class") or []): continue
        trs = el.find_all("tr")
        if not trs: continue
        hdr = [c.get_text(" ", strip=True).lower() for c in trs[0].find_all(["th", "td"])]
        si = next((i for i, h in enumerate(hdr) if "school" in h or h in ("team", "institution")), None)
        ti = next((i for i, h in enumerate(hdr) if re.search(r"location|town|city|community", h)), None)
        if si is None or ti is None: continue
        if any(re.search(r"\bleft\b|departed", h) for h in hdr): continue
        for tr in trs[1:]:
            cs = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if len(cs) <= max(si, ti): continue
            sc, tw = re.sub(r"\[.*?\]", "", cs[si]).strip(), re.sub(r"\[.*?\]", "", cs[ti]).strip()
            if sc and tw: rows.append((sc, tw))
    return rows

# ------------------------------------------------------------------ SuiteTeams
def _page(url):
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=45)
            if r.status_code == 200: return r.text
            if r.status_code in (403, 404, 410): return None
        except requests.RequestException: pass
        time.sleep(4 * (i + 1))
    return None

def _suite():
    """{conference name: [(school, town)]} from SuiteTeams, or {} if it can't be read."""
    html = _page(SUITE + "/illinois/conferences")
    if not html: return {}
    soup = BeautifulSoup(html, "html.parser")
    confs = {}
    for a in soup.find_all("a", href=True):
        m = re.match(r"^(?:https://www\.suiteteams\.org)?/illinois/conferences/([a-z0-9-]+)/?$", a["href"])
        if m and m.group(1) not in confs:
            confs[m.group(1)] = m.group(1)
    log(f"  SuiteTeams: {len(confs)} conferences, e.g. {list(confs.values())[:6]}")
    towns, out = {}, {}
    for slug, name in confs.items():
        ch = _page(f"{SUITE}/illinois/conferences/{slug}"); time.sleep(0.3)
        if not ch: continue
        cs = BeautifulSoup(ch, "html.parser")
        h1 = cs.find("h1")
        if h1 and h1.get_text(strip=True): name = re.sub(r"\s+", " ", h1.get_text(" ", strip=True))
        else: name = slug.replace("-", " ").title()
        mem = []
        for a in cs.find_all("a", href=True):
            m = re.match(r"^(?:https://www\.suiteteams\.org)?/illinois/([a-z0-9-]+)/?$", a["href"])
            if not m or m.group(1) in ("conferences", "schools", "scorezone", "box-scores", "scores", "teams"): continue
            school = re.sub(r"\s*\(?[\d,]+\)?\s*$", "", a.get_text(" ", strip=True)).strip()
            if not school or not re.search(r"[A-Za-z]", school): continue
            sl = m.group(1)
            if sl not in towns:
                sp = _page(f"{SUITE}/illinois/{sl}"); time.sleep(0.3)
                towns[sl] = ""
                if sp:
                    ps = BeautifulSoup(sp, "html.parser")
                    for tag in ps(["script", "style", "footer", "nav", "header"]): tag.decompose()
                    body = ps.find("main") or ps.body or ps
                    t = re.search(r"(?:^|\n)\s*([A-Z][A-Za-z .'\-]{1,40}),\s*IL\b", body.get_text("\n"))
                    if t: towns[sl] = t.group(1).strip()
                    if not towns[sl]:   # rendered in the browser: look in the page's embedded data
                        t = re.search(r'\\?"(?:city|town|locality)\\?"\s*:\s*\\?"([A-Za-z .\'\-]{2,40})\\?"', sp) \
                            or re.search(r"([A-Z][A-Za-z .'\-]{1,40}),\s*(?:IL|Illinois)\b", sp)
                        if t: towns[sl] = t.group(1).strip()
                if len(towns) <= 3:
                    i = (sp or "").find(", IL")
                    log(f"  SuiteTeams school {sl}: town {towns[sl]!r}; near ', IL': {(sp or '')[max(0, i-150):i+30]!r}")
            if len(towns) == 12 and not any(towns.values()):
                log("  SuiteTeams: school pages show no town outside a browser; using Wikipedia"); return {}
            if towns[sl]: mem.append((school, towns[sl]))
        mem = list(dict.fromkeys(mem))
        if mem: out[name] = mem
    log(f"  SuiteTeams: {len(out)} conferences with members, {len(towns)} school pages")
    return out

# ------------------------------------------------------------------ ISBE directory
def _isbe_schools():
    """Public schools and districts: [(rcdt11, name, city)]."""
    html = get(ISBE_DIR_PAGE, tries=2).text
    links = re.findall(r'href="([^"]+?\.xlsx?)"', html, re.I)
    link = next((l for l in links if re.search(r"dir_ed_entities", l, re.I)), None)
    if not link: raise RuntimeError(f"no Directory of Educational Entities link on ISBE's page ({len(links)} spreadsheet links)")
    if link.startswith("/"): link = "https://www.isbe.net" + link
    blob = get(link, timeout=300).content
    if blob[:2] == b"PK":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
        sheets = [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    else:
        import xlrd
        bk = xlrd.open_workbook(file_contents=blob)
        sheets = [(sh.name, [sh.row_values(i) for i in range(sh.nrows)]) for sh in bk.sheets()]
    out = []
    for title, rows in sheets:
        hdr, hi = None, None
        for i, r in enumerate(rows[:15]):
            cells = [re.sub(r"\s+", " ", str(c or "")).strip().lower() for c in r]
            if "facilityname" in [c.replace(" ", "") for c in cells] and "city" in cells: hdr, hi = cells, i; break
        if not hdr: continue
        flat = [c.replace(" ", "") for c in hdr]
        ci = {k: flat.index(k) for k in ("facilityname", "city", "type") if k in flat}
        rcd = next((i for i, c in enumerate(hdr) if "district" in c and "region" in c), None)
        rcf = next((i for i, c in enumerate(flat) if c in ("rcdts", "rcdtscode")), None)
        n0 = len(out)
        for r in rows[hi + 1:]:
            try:
                name, city = str(r[ci["facilityname"]]).strip(), str(r[ci["city"]]).strip()
                if rcf is not None: rc = re.sub(r"\D", "", str(r[rcf]))[:11]
                else:
                    t = r[ci["type"]]; t = f"{int(float(t)):02d}" if str(t).strip() else ""
                    rc = re.sub(r"[^0-9A-Za-z]", "", str(r[rcd])).upper()[:9] + t
            except (IndexError, KeyError, ValueError, TypeError): continue
            if name and city and len(rc) == 11: out.append((rc, name, city))
        log(f"  ISBE sheet {title}: {len(out) - n0} rows")
    return out

# ------------------------------------------------------------------ build
def update_conferences(meta, dry=False):
    dist = load("districts.json", {}); dist = dist.get("d", dist)
    by_rc = {v["rc"][:11].upper(): g for g, v in dist.items() if v.get("rc")}
    isbe = _isbe_schools()
    city = {}                     # town -> [(district id, school words, school name)]
    for rc, name, c in isbe:
        g = by_rc.get(rc)
        if g and dist[g].get("t") in HS_TYPES:
            city.setdefault(_norm_city(c), []).append((g, _words(name), name))
    log(f"  ISBE: {len(isbe)} entities; {sum(len(v) for v in city.values())} in high-school or unit districts")
    member = {}
    try: member = _suite()
    except Exception as e: log(f"  SuiteTeams not read: {e}")
    src = "SuiteTeams Illinois conference directory"
    if len(member) < 30:
        src = "Wikipedia conference membership tables (IHSA member conferences)"
        member = {}
        titles = _conference_titles()
        log(f"  Wikipedia: {len(titles)} current conferences")
        if len(titles) < 30: raise RuntimeError(f"only {len(titles)} conferences found on Wikipedia's list")
        for t in titles:
            title, html = _wiki_html(t); time.sleep(0.5)
            if not html: continue
            mem = _members(html)
            if mem: member[re.sub(r"\s*\((Illinois|IHSA)[^)]*\)", "", title).strip()] = mem

    conf, dconf, dsch, miss = {}, {}, {}, []
    for cname, mem in member.items():
        got = []
        for school, town in mem:
            school = re.sub(r"\s+[\d,]+$", "", school)
            towns_ = [town] + re.split(r"\s*[-/]\s*", town)      # "Franklin Park-Northlake", "Berwyn-Cicero"
            cands = [x for t_ in dict.fromkeys(towns_) for x in city.get(_norm_city(t_), [])]
            w = _words(school) or _words(town)                  # "Community High School", Oak Lawn -> oak lawn
            g = None
            if PRIVATE.search(school): miss.append(f"{school} ({town}) - {cname}"); continue
            if cands:
                best = max(cands, key=lambda x: len(x[1] & w))
                if best[1] & w: g = best[0]
                else:   # "Leyden High Schools" -> the district named Leyden among the town's districts
                    hit = {x[0] for x in cands if _words(dist[x[0]]["n"]) & w}
                    if len(hit) == 1: g = hit.pop()
            if not g: miss.append(f"{school} ({town}) - {cname}"); continue
            got.append(g)
            dsch.setdefault(g, [])
            if school not in dsch[g]: dsch[g].append(school)
        got = list(dict.fromkeys(got))
        if len(got) >= 2:
            conf[cname] = got
            for g in got:
                dconf.setdefault(g, [])
                if cname not in dconf[g]: dconf[g].append(cname)
    out = {"made": today(), "src": src + "; ISBE Directory of Educational Entities",
           "c": dict(sorted(conf.items())), "d": dconf, "s": dsch, "unmatched": sorted(miss)}
    old = load("conferences.json", {})
    if dry: pass
    elif not old or len(dconf) >= 0.8 * len(old.get("d", {})): save("conferences.json", out)
    else: log(f"  not saved: {len(dconf)} districts vs {len(old.get('d', {}))} before")
    return [f"Athletic conferences: {len(conf)} conferences, {len(dconf)} districts ({len(miss)} member schools not tied to a public district)"]
