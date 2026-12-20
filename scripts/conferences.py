"""conferences  Which athletic conference each high school district (and unit district) belongs to.

Districts often name the other members of their athletic conference as their comparables at the table, so the
site offers them as a one-click comparison group.

Sources (both public, refreshed weekly):
  IHSA member school directory   https://www.ihsa.org/data/school/<letter>.htm -> schools/<nnnn>.htm
                                 each public member school's page gives its city, county and "Conference(s)"
  ISBE Directory of Educational Entities (updated nightly), to find which public school district runs each school
                                 https://www.isbe.net/Pages/Data-Analysis-Directories.aspx

Writes data/conferences.json:
  {"made", "c": {conference: [NCES district ids]}, "d": {NCES id: [conference, ...]}, "s": {NCES id: [school names]},
   "unmatched": [IHSA schools that couldn't be tied to a district]}
"""
import io, re, string, time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from common import UA, get, load, log, save, today

def _fetch(url):
    """One quick try (a missing page is a 404, not worth retrying); the page text, or None."""
    for i in range(2):
        try:
            r = requests.get(url, headers=UA, timeout=30)
            if r.status_code == 200: return r.text
            if r.status_code in (403, 404, 410): return None
        except requests.RequestException: pass
        time.sleep(3)
    return None

IHSA = "https://www.ihsa.org/data/school/"
ISBE_DIR_PAGE = "https://www.isbe.net/Pages/Data-Analysis-Directories.aspx"
SKIP_CONF = re.compile(r"^(none|independent|n/?a|-+)$", re.I)
STOP = set("high school hs h s community consolidated township twp unit district dist cusd chsd thsd sd cud no the of and "
           "academy campus senior jr junior sr center".split())

def _words(s):
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower().replace("&", " and ").replace("-", " ").replace(".", " "))
    return [w for w in s.split() if w and w not in STOP]

# ------------------------------------------------------------------ IHSA
def _ihsa_school_ids():
    ids = {}
    for ch in string.ascii_lowercase:
        html = _fetch(IHSA + f"{ch}.htm")
        if not html: continue
        for m in re.finditer(r'href="([^"]*?schools/(\d{3,5})\.htm)"[^>]*>([^<]+)<', html, re.I):
            ids.setdefault(m.group(2), (urljoin(IHSA + f"{ch}.htm", m.group(1)), m.group(3).strip()))
        time.sleep(0.3)
    return ids

def _field(lines, label):
    for i, l in enumerate(lines):
        m = re.match(rf"^{label}\s*:?\s*(.*)$", l, re.I)
        if m:
            v = m.group(1).strip()
            if not v and i + 1 < len(lines): v = lines[i + 1].strip()
            return v
    return ""

def _ihsa_school(sid, url, label):
    html = _fetch(url) or _fetch(IHSA + f"schools/{sid}.htm") or _fetch(f"https://ihsa.org/data/school/schools/{sid}.htm")
    if html is None: raise RuntimeError(f"no page at {url}")
    soup = BeautifulSoup(html, "html.parser")
    lines = [l.strip() for l in soup.get_text("\n").split("\n") if l.strip()]
    conf = _field(lines, r"Conference\(s\)") or _field(lines, "Conference")
    typ = _field(lines, "School Type")
    county = _field(lines, "County")
    # city: "Summit (Argo)" -> Summit; the address line "City, IL 60501" is better when present
    city = ""
    for l in lines[:40]:
        m = re.match(r"^([A-Za-z .'\-]+),\s*IL\s+\d{5}", l)
        if m: city = m.group(1).strip(); break
    if not city: city = re.sub(r"\s*\(.*", "", label).strip()
    name = (re.search(r"\(([^)]+)\)", label) or [None, ""])[1] or label
    title = soup.title.get_text(" ").strip() if soup.title else ""
    return {"id": sid, "label": label, "name": name, "title": title, "city": city, "county": county,
            "type": typ, "conf": conf}

def _confs(v):
    out = []
    for c in re.split(r"\s*[;/,]\s*|\s+and\s+(?=[A-Z])", v or ""):
        c = re.sub(r"\s+", " ", c).strip(" .")
        if c and not SKIP_CONF.match(c): out.append(c)
    return out

# ------------------------------------------------------------------ ISBE directory
def _isbe_schools():
    """Public schools: [(rcdt11, school name, city)]."""
    html = get(ISBE_DIR_PAGE, tries=2).text
    links = re.findall(r'href="([^"]+?\.xlsx?)"', html, re.I)
    link = next((l for l in links if re.search(r"dir_ed_entities|directory", l, re.I)), None)
    if not link: raise RuntimeError(f"no Directory of Educational Entities link on ISBE's page ({len(links)} spreadsheet links)")
    if link.startswith("/"): link = "https://www.isbe.net" + link
    log(f"  ISBE directory: {link}")
    blob = get(link, timeout=300).content
    if blob[:2] == b"PK":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
        sheets = [(ws.title, ws.iter_rows(values_only=True)) for ws in wb.worksheets]
    else:   # old .xls
        import xlrd
        bk = xlrd.open_workbook(file_contents=blob)
        sheets = [(sh.name, (sh.row_values(i) for i in range(sh.nrows))) for sh in bk.sheets()]
    out = []
    for title, rows in sheets:
        hdr, n = None, 0
        for r in rows:
            n += 1
            cells = [str(c or "").strip().lower() for c in r]
            if hdr is None:
                if any("name" in c for c in cells) and any(c == "city" or c.startswith("city") for c in cells): hdr = cells
                if n > 15: break
                continue
            rec = dict(zip(hdr, r))
            def col(*keys):
                for k in hdr:
                    if any(k == k2 or k.startswith(k2) for k2 in keys): return rec.get(k)
                return None
            region, county, dist, typ = col("region-2", "region"), col("county-3", "county"), col("district-4", "district"), col("type-2", "type")
            sch = col("school-4", "school")
            name = col("facility name", "facilityname", "school name", "name")
            city = col("city")
            code = col("rcdts", "rcdts code")
            if code: rc = re.sub(r"\D", "", str(code))[:11]
            elif region is not None and dist is not None:
                try: rc = f"{int(region):02d}{int(county):03d}{int(dist):04d}{int(typ):02d}"
                except (TypeError, ValueError): continue
            else: continue
            if name and city and len(rc) == 11: out.append((rc, str(name).strip(), str(city).strip()))
        log(f"  ISBE sheet {title}: header {hdr[:16] if hdr else None}")
    return out

# ------------------------------------------------------------------ match
def update_conferences(meta, dry=False):
    dist = load("districts.json", {}); dist = dist.get("d", dist)
    by_rc = {}
    for g, v in dist.items():
        if v.get("rc"): by_rc[v["rc"][:11]] = g
    hs_types = ("High School", "Unit (K-12)")
    try:
        isbe = _isbe_schools()
    except Exception as e:
        log(f"  ISBE directory not read: {e}"); isbe = []
    # city -> [(district id, school words)] for public high/unit districts
    city = {}
    for rc, name, c in isbe:
        g = by_rc.get(rc)
        if not g or dist[g].get("t") not in hs_types: continue
        city.setdefault(c.lower(), []).append((g, set(_words(name)), name))
    log(f"  ISBE: {len(isbe)} public entities, {sum(len(v) for v in city.values())} in high-school or unit districts")

    ids = _ihsa_school_ids()
    log(f"  IHSA: {len(ids)} member schools listed")
    conf, dconf, dsch, miss = {}, {}, {}, []
    sample = 0
    fails = 0
    for sid, (url, label) in sorted(ids.items()):
        try: s = _ihsa_school(sid, url, label)
        except Exception as e:
            fails += 1
            if fails <= 5: log(f"  IHSA {sid}: {e}")
            if fails >= 40 and fails > len(conf) * 3 and not dsch:
                raise RuntimeError(f"IHSA school pages aren't loading ({fails} failed, e.g. {url})")
            continue
        time.sleep(0.25)
        if sample < 4: log(f"  sample: {s}"); sample += 1
        if "public" not in (s["type"] or "").lower(): continue
        cs = _confs(s["conf"])
        if not cs: continue
        cands = city.get(s["city"].lower(), [])
        w = set(_words(s["name"])) | set(_words(s["title"]))
        g = None
        if cands:
            best = max(cands, key=lambda x: len(x[1] & w))
            if len(best[1] & w) or len({x[0] for x in cands}) == 1: g = best[0]
        if not g:   # fall back to the district's own name ("Argo" -> Argo Community HSD 217) within the county
            pool = [(x, set(_words(v["n"]))) for x, v in dist.items() if v.get("t") in hs_types
                    and (v.get("c") or "").lower() == (s["county"] or "").lower()]
            hit = [x for x, ww in pool if w and ww & w]
            if len(hit) == 1: g = hit[0]
        if not g: miss.append(f"{s['label']} ({s['city']}, {s['county']}) - {', '.join(cs)}"); continue
        for c in cs:
            conf.setdefault(c, [])
            if g not in conf[c]: conf[c].append(g)
            dconf.setdefault(g, [])
            if c not in dconf[g]: dconf[g].append(c)
        dsch.setdefault(g, [])
        if s["label"] not in dsch[g]: dsch[g].append(s["label"])
    # a conference made of one district's own schools isn't a comparison group
    conf = {c: v for c, v in conf.items() if len(v) >= 2}
    dconf = {g: [c for c in cs if c in conf] for g, cs in dconf.items()}
    dconf = {g: cs for g, cs in dconf.items() if cs}
    out = {"made": today(), "src": "IHSA member school directory; ISBE Directory of Educational Entities",
           "c": dict(sorted(conf.items())), "d": dconf, "s": dsch, "unmatched": sorted(miss)}
    old = load("conferences.json", {})
    if not dry and (len(dconf) >= 0.8 * len(old.get("d", {})) or not old):
        save("conferences.json", out)
    else:
        log(f"  not saved: {len(dconf)} districts vs {len(old.get('d', {}))} before")
    return [f"Athletic conferences: {len(conf)} conferences, {len(dconf)} districts ({len(miss)} public schools unmatched)"]
