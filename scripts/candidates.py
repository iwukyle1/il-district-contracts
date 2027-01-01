"""candidates  School board candidates for the next consolidated election (April 6, 2027), from the county clerks.

Sources (public candidate filing lists):
  Cook County Clerk   - candidate filing list (JSON behind https://www.cookcountyclerkil.gov/elections/results-and-election-data/election-results/candidate-filing)
  DuPage County Clerk - unofficial candidate listing PDF (https://www.dupagecounty.gov/elected_officials/election_and_voter_information/candidate_information/candidate_listings.php)
Only the name, the candidate's town, the term (4-year or 2-year unexpired) and the filing status are kept.
Home street addresses are never stored.

Writes data/candidates.json:
  {"made", "election", "src": {county: url}, "d": {NCES id: [[name, town, term, status], ...]}, "miss": [unmatched names]}
"""
import io, re

from common import DATA, get, load, log, save, today

ELECTION = "2027-04-06"
COOK_API = "https://www.cookcountyclerkil.gov/api/Candidate/GetCandidateFilingList?electionCode=040627&status=A&language=en"
COOK_PAGE = "https://www.cookcountyclerkil.gov/elections/results-and-election-data/election-results/candidate-filing"
DUPAGE_PAGE = "https://www.dupagecounty.gov/elected_officials/election_and_voter_information/candidate_information/candidate_listings.php"
DUPAGE_PDF = "https://cms5.revize.com/revize/dupage/Election/Documents/Candidate%20Information/WebsiteListingsByElection/2027CE/2027CE%20Candidate%20Listing.pdf"
COUNTY_RC = {"cook": "016", "dupage": "022"}


def county_rc(dist, county):
    """The 3-digit county code in ISBE's RCDT numbers, learned from the districts in that county."""
    import collections
    key = re.sub(r"[^a-z]", "", county.lower())
    if key in COUNTY_RC: return COUNTY_RC[key]
    c = collections.Counter((v.get("rc") or "")[2:5] for v in dist.values() if re.sub(r"[^a-z]", "", (v.get("c") or "").lower()) == key)
    code = c.most_common(1)[0][0] if c else ""
    COUNTY_RC[key] = code
    return code


def _dnum(name):
    """District number from a name: 'School District 152 1/2' -> 152.5, '84.5' -> 84.5, '201-U' -> 201."""
    m = re.search(r"(?:District|Dist\.?|CUSD|CCSD|CHSD|USD|ESD|CSD|HSD|SD|U|D|No\.)\s*[-#]?\s*(?:No\.?\s*)?(\d+)(?:\s*(?:1/2|½)|\.5|-5)?(?![\d])", name, re.I)
    if not m: m = re.search(r"(?:Sch|Schl|School|Dist|HS|Comm)\.?,?\s*#\s*(\d+)(?:\s*(?:1/2|½)|\.5|-5)?(?![\d])", name, re.I)
    if not m: return None
    n = float(m.group(1))
    if re.search(rf"{m.group(1)}\s*(?:1/2|½)|{m.group(1)}\.5\b|{m.group(1)}-5\b", name): n += 0.5
    return n


def _kind(name, jtype=""):
    s = f"{name} {jtype}".lower()
    if "high school" in s or re.search(r"\bchsd\b|\bhsd\b|\bths\b|\bhs\b|high sch", s): return "hs"
    if "unit" in s or "cusd" in s or re.search(r"\bcud\b|\bu-?\d", s): return "unit"
    return "elem"


def _index(dist):
    """(county rc code, district number, kind) -> [NCES ids], from the RCDT code: RR CCC DDDD TT."""
    by = {}
    for g, v in dist.items():
        rc = v.get("rc") or ""
        if len(rc) < 11: continue
        if not rc[5:8].isdigit(): continue
        n = int(rc[5:8]) + (0.5 if rc[8] == "5" else 0)
        t = rc[9:11]
        kind = "hs" if t in ("16", "17") else ("unit" if t == "26" else "elem")
        by.setdefault((rc[2:5], n, kind), []).append(g)
        by.setdefault((rc[2:5], n, "*"), []).append(g)
        by.setdefault(("any", n, kind), []).append(g)
        by.setdefault(("any", n, "*"), []).append(g)
    return by


def _match(by, dist, county, name, jtype=""):
    n = _dnum(name)
    if n is None: return None
    c = county_rc(dist, county)
    words = set(re.findall(r"[a-z]{4,}", name.lower())) - {"school", "district", "community", "consolidated", "high", "unit", "elementary", "township"}
    ov = lambda g: len(words & set(re.findall(r"[a-z]{4,}", dist[g]["n"].lower())))
    k = _kind(name, jtype)
    ids = by.get((c, n, k)) or []
    if not ids or (words and not any(ov(g) for g in ids)):   # main office in another county (Barrington 220 is in Lake)
        other = [g for g in by.get(("any", n, k), []) if ov(g)]
        if other: ids = other
    if not ids: ids = by.get((c, n, "*")) or []
    if not ids or (words and not any(ov(g) for g in ids)):   # e.g. "YORKVILLE SCHOOL DISTRICT 115" on Kane's list
        other = [g for g in by.get(("any", n, "*"), []) if ov(g)]
        if other: ids = other
    ids = sorted(ids, key=lambda g: -ov(g))
    return ids[0] if ids else None


def _status(s):
    s = (s or "").strip().lower()
    return {"challenged": "objection filed", "removed": "removed from ballot", "withdrawn": "withdrew"}.get(s, s)


def cook(by, dist, out, miss):
    rows = get(COOK_API, headers={"Accept": "application/json", "Referer": COOK_PAGE}).json().get("CandidateFilings") or []
    for r in rows:
        if "school" not in (r.get("JurisdictionType") or "").lower(): continue
        j = r.get("Jurisdiction") or ""
        g = _match(by, dist, "cook", j, r.get("JurisdictionType") or "")
        if not g: miss.append(f"Cook: {j}"); continue
        term = (r.get("Term") or "").strip()
        out.setdefault(g, []).append([(r.get("FullName") or "").strip(), (r.get("City") or "").strip().title(),
                                      int(term) if term.isdigit() else None, _status(r.get("Status"))])
    return len(rows)


def dupage_text(pdf):
    import pdfplumber
    with pdfplumber.open(io.BytesIO(pdf)) as p:
        return "\n\f".join((pg.extract_text(layout=True) or "") for pg in p.pages)


SCHOOL_HEAD = re.compile(r"(School District|High School District|Unit School District|CUSD|CHSD|SD)\s*\d", re.I)


TOWNS = """Addison Aurora Bartlett Bensenville Bloomingdale Bolingbrook Burr Ridge Carol Stream Chicago Clarendon Hills Darien
Downers Grove Elk Grove Village Elmhurst Glendale Heights Glendale Hts Glen Ellyn Hanover Park Hinsdale Itasca Lemont Lisle
Lombard Medinah Naperville Oak Brook Oakbrook Terrace Plainfield Roselle Romeoville Schaumburg St. Charles St Charles
Villa Park Warrenville Wayne West Chicago Westmont Wheaton Willowbrook Willow Springs Winfield Wood Dale Woodridge
Indian Head Park Western Springs Northlake Hodgkins La Grange Countryside Streamwood Elgin Oswego Montgomery Downers""".split("\n")
TOWN_RX = re.compile(r"(" + "|".join(sorted({t.strip() for l in TOWNS for t in re.split(r"(?<=[a-z])\s(?=[A-Z][a-z]+\s[A-Z])|\s{2,}", l)} |
    {"Burr Ridge", "Carol Stream", "Clarendon Hills", "Downers Grove", "Elk Grove Village", "Glendale Heights", "Glendale Hts", "Glen Ellyn",
     "Hanover Park", "Oak Brook", "Oakbrook Terrace", "St. Charles", "St Charles", "Villa Park", "West Chicago", "Willow Springs", "Wood Dale",
     "Indian Head Park", "Western Springs", "La Grange", "Addison", "Aurora", "Bartlett", "Bensenville", "Bloomingdale", "Bolingbrook", "Chicago",
     "Darien", "Elmhurst", "Hinsdale", "Itasca", "Lemont", "Lisle", "Lombard", "Medinah", "Naperville", "Plainfield", "Roselle", "Romeoville",
     "Schaumburg", "Warrenville", "Wayne", "Westmont", "Wheaton", "Willowbrook", "Winfield", "Woodridge", "Northlake", "Countryside",
     "Streamwood", "Elgin", "Oswego", "Montgomery"}, key=len, reverse=True)).replace(".", r"\.") + r"),\s*IL\b")


def _town(addr):
    m = TOWN_RX.search(addr)
    t = m.group(1) if m else ""
    return {"Glendale Hts": "Glendale Heights", "St Charles": "St. Charles"}.get(t, t)


def dupage(by, dist, out, miss):
    """The listing is grouped under each district's name, then its office line ('... Board of Education Member Vote for 3',
    with 'Unexpired 2 Year Term' on the next line for a short term), then one candidate per line: name, home address,
    filing time. Only the name and the town are kept; street addresses are never stored."""
    pdf = get(DUPAGE_PDF, timeout=120).content
    txt = dupage_text(pdf)
    g, term, n = None, 4, 0
    for line in txt.splitlines():
        s = line.strip()
        if not s: continue
        if re.search(r"^unexpired\b.*\byear", s, re.I):
            term = 2 if re.search(r"\b2\s*year", s, re.I) else (6 if re.search(r"\b6\s*year", s, re.I) else term); continue
        if re.search(r"board of education|board member|regional school board|educational service region", s, re.I) or (SCHOOL_HEAD.search(s) and not re.search(r",\s*IL\b", s)):
            m = _match(by, dist, "dupage", s) if not re.search(r"regional|service region|trustee", s, re.I) else None
            if re.search(r"regional|service region|trustee", s, re.I): g = None
            elif m: g = m
            if re.search(r"vote for|member", s, re.I):
                term = 2 if re.search(r"unexpired\s*2|2\s*year", s, re.I) else 4
            continue
        if g is None: continue
        mm = re.match(r"^(.+?)\s{2,}(.+?,\s*IL\b.*)$", s)
        if not mm: continue
        name = mm.group(1).strip(" ,")
        if re.search(r"no candidate|congressional township", name, re.I) or len(name.split()) < 2: continue
        st = "withdrew" if re.search(r"withdr", s, re.I) else ("removed from ballot" if re.search(r"removed|stricken", s, re.I) else "")
        out.setdefault(g, []).append([name, _town(mm.group(2)), term, st])
        n += 1
    log("  DuPage sample: " + "; ".join(f"{dist[k]['n']}: {[r[0]+' / '+r[1]+' / '+str(r[2]) for r in v][:3]}" for k, v in list(out.items())[-3:]))
    return n


OTHER_OFFICE = re.compile(r"\b(village|city of|park district|library|fire protection|township|sanitary|college|mayor|alder|clerk|"
                          r"trustee(?!s? of school)|commissioner|collector|assessor|regional (?:board|superintendent)|forest preserve|"
                          r"mosquito|cemetery|airport|water|museum|multi-township|road district|conservation|hospital|transit)\b", re.I)
SCHOOLISH = re.compile(r"school|district|\bsch\b|\bdist\b|\b(?:c?c?u?|e|h|ch|cc|g)sd\b|\bu-?\d|\bunit\b|board of education", re.I)
NOTNAME = re.compile(r"\b(vote|for|board|member|members|term|terms|district|school|candidates?|unexpired|full|year|years|election|page|"
                     r"county|education|consolidated|unofficial|list|listing|updated|office|seat|seats|filed|none|no|of|the|and|ballot)\b", re.I)


def _name_from(line):
    """The candidate's name from a list line: the text before the street address, party tag, date or time."""
    s = re.sub(r"\s*\((?:NP|Ind|IND|NON|Non-?Partisan)\)", "", line.strip())
    s = re.split(r"\s{2,}|\t|\s(?=\d)|\s(?=[NSEW]\d)|,\s*(?=\d)", s)[0].strip(" ,;-*")
    if not s or re.search(r"\d", s): return None
    words = s.split()
    if not 2 <= len(words) <= 6: return None
    if NOTNAME.search(re.sub(r"\b(?:Jr|Sr|II|III|IV)\b\.?", "", s)) and not re.search(r"^[A-Z][a-z]+,\s", s): return None
    if not all(re.match(r"^[\"'(“‘A-Z]", w) or w in ("de", "la", "van", "von", "del", "da", "di", "le", "y") for w in words): return None
    return s


def _title(s):
    keep = {"II", "III", "IV", "JR", "SR"}
    def w(x):
        u = x.upper().strip(".,")
        if u in ("II", "III", "IV"): return x.upper()
        if u in ("JR", "SR"): return x.capitalize()
        return re.sub(r"(^|[-'(\"“])([a-z])", lambda m: m.group(1) + m.group(2).upper(), x.lower())
    t = " ".join(w(x) for x in s.split())
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), t)


def generic(by, dist, county, text, out, miss, show):
    g, term, n, heads = None, 4, 0, []
    for raw in text.splitlines():
        line = raw.strip()
        if not line: continue
        rt = re.match(r"^(Full|Unexpired)(?:\s+\d\s*Y(?:ea)?r)?\s+Term\s+(.+)$", line, re.I)   # Peoria: 'Full Term  Name (Jubilee Township)  address  time  date'
        rest = re.sub(r"\s*\((?:[A-Za-z .'-]+ Township|(?:un)?incorporated)\)", "", rt.group(2), flags=re.I) if rt else ""
        wd = bool(rt and re.search(r"\s+-\s*WITHDRAWN\b", rest, re.I))   # Peoria: 'Name - WITHDRAWN  address'
        if wd: rest = re.sub(r"\s+-\s*WITHDRAWN\b", "", rest, flags=re.I)
        cand = bool(rt and g is not None and _name_from(rest))
        if cand:
            line = rest + (" (withdrawn)" if wd else "")
            term = 2 if rt.group(1).lower() == "unexpired" else 4
        if not cand and re.search(r"regional (?:school )?(?:board|superintendent|office)|board of (?:school )?trustees", line, re.I):
            g = None; continue
        if re.search(r"unexpired", line, re.I) and not _name_from(line):
            term = 2 if re.search(r"\b2\b|two", line, re.I) else term
        if not cand and OTHER_OFFICE.search(line) and not re.search(r"board of education|school", line, re.I):
            g = None; continue
        if not cand and SCHOOLISH.search(line) and _dnum(line) is not None:
            m = _match(by, dist, county, line)
            if m:
                if m != g: term = 2 if re.search(r"unexpired|2[- ]year", line, re.I) else 4
                g = m
            elif len(heads) < 15: heads.append(line[:90])
            continue
        if re.search(r"vote for|full term|4[- ]year", line, re.I) and not _name_from(line):
            if re.search(r"vote for", line, re.I) and not re.search(r"unexpired", line, re.I): term = 4
            continue
        if g is None: continue
        if re.match(r"^(objection|petition)\s+(sustained|overruled|denied|granted|withdrawn)", line, re.I) and out.get(g):
            out[g][-1][3] = "removed from ballot" if re.search(r"sustained|granted", line, re.I) else "objection overruled"
            continue
        name = _name_from(line)
        if not name or re.match(r"^(objection|petition|withdrawn|removed)\b", name, re.I): continue
        name = re.sub(r"\s*\((?:un)?incorporated\)$", "", name, flags=re.I)   # Peoria marks residence area
        tm = re.search(r"\s*\(([A-Z][A-Za-z.]+(?:\s[A-Z][A-Za-z.]+)?)\)$", name)   # Kane adds the township: "Danielle Ward (Plato)"
        if tm and len(name.split()) > 2: name = name[:tm.start()].strip()
        if name.isupper(): name = _title(name)
        st = "withdrew" if re.search(r"withdr", line, re.I) else ("removed from ballot" if re.search(r"removed|stricken|disqualif", line, re.I) else
             ("objection filed" if re.search(r"objection|challeng", line, re.I) else ""))
        out.setdefault(g, []).append([name, "", term, st]); n += 1
    if show:
        log(f"  {county}: {n} candidates; sample " + "; ".join(f"{dist[k]['n']}: {[r[0] for r in v][:4]}" for k, v in list(out.items())[-4:]))
        if heads: log(f"  {county}: school-like lines not matched to a district: {heads}")
    return n


def _prefix_match(dist, county, line):
    """A district label whose number is cut short ('SHILOH SCHOOL DISTRICT #8' for Shiloh Village SD 85): the one district in the
    county whose name starts with the label's first word and whose number starts with the label's number."""
    w, n = re.match(r"^\s*([A-Za-z']+)", line), _dnum(line)
    if not w or n is None: return None
    hits = [k for k, v in dist.items() if (v.get("c") or "").lower() == county.lower()
            and (v.get("n") or "").lower().startswith(w.group(1).lower() + " ")
            and _dnum(v.get("n") or "") is not None and str(int(_dnum(v.get("n")))).startswith(str(int(n)))]
    return hits[0] if len(hits) == 1 else None


def blocks(by, dist, county, text, out, miss, show):
    """Lists that give each candidate as a block, name first and office after (St. Clair's filing site):
    NAME / Filed: date / office / district / party, status / VIEW PETITION."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    n, heads = 0, []
    for i, l in enumerate(lines):
        if not re.match(r"^Filed:", l, re.I) or i == 0: continue
        name = lines[i - 1]
        if not _name_from(name) and not re.match(r"^[A-Z][A-Z .'\"()\-]+$", name): continue
        g, st = None, ""
        for x in lines[i + 1:i + 8]:
            if re.match(r"^VIEW PETITION", x, re.I): break
            if re.search(r"regional|rgb|trustee", x, re.I): g = None; break
            if g is None and SCHOOLISH.search(x) and _dnum(x) is not None:
                g = _match(by, dist, county, x) or _prefix_match(dist, county, x)
                if not g and len(heads) < 10: heads.append(x)
            if re.search(r"objection sustained", x, re.I): st = "removed from ballot"
            elif re.search(r"withdr", x, re.I): st = "withdrew"
            elif re.search(r"objection", x, re.I) and not st: st = "objection filed"
        if not g: continue
        nm = _title(name) if name.isupper() else name
        term = 2 if re.search(r"unexpired|2[- ]year", " ".join(lines[i + 1:i + 4]), re.I) else 4
        out.setdefault(g, []).append([nm, "", term, st]); n += 1
    if show:
        log(f"  {county}: {n} candidates (block list); sample " + "; ".join(f"{dist[k]['n']}: {[r[0] for r in v][:4]}" for k, v in list(out.items())[-3:]))
        if heads: log(f"  {county}: district lines not matched: {heads}")
    return n


def coded(by, dist, county, text, out, miss, show):
    """Lists that head each district with a type letter and number (LaSalle: 'U001 LELAND', 'G044 STREATOR ELEMENTARY',
    'H140 OTTAWA HIGH TOWNSHIP') and give each seat as '4YR [UN]INCORPORATED Name' or '2YR UNEXPIRED Name'."""
    g, n, heads = None, 0, []
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line: continue
        m = re.match(r"^([UGH])(\d{3})(5)?\s+(\S.*)$", line)
        if m:
            kind = {"U": "unit", "G": "elem", "H": "hs"}[m.group(1)]
            num = int(m.group(2)) + (0.5 if m.group(3) else 0)
            label = f"{m.group(4)} {'High School' if kind == 'hs' else ('Unit' if kind == 'unit' else '')} District {m.group(2).lstrip('0') or '0'}"
            g = _match(by, dist, county, label)
            if not g or dist[g]["n"] and _dnum(dist[g]["n"]) not in (None, num): g = None
            if not g:   # a district whose RCDT code is off: match by county, number and kind from its name
                key = re.sub(r"[^a-z]", "", county.lower())
                cand = [k for k, v in dist.items() if re.sub(r"[^a-z]", "", (v.get("c") or "").lower()) == key
                        and _dnum(v.get("n") or "") == num
                        and ("hs" if re.search(r"high", v.get("n") or "", re.I) else "unit" if re.search(r"\bunit\b|cusd", v.get("n") or "", re.I) else "elem") == kind]
                g = cand[0] if len(cand) == 1 else None
            if not g and len(heads) < 15: heads.append(line[:90])
            continue
        r = re.match(r"^(\d)\s*YR\b\s*(UNEXPIRED)?\s*(?:UN)?(?:INCORPORATED)?\s*(.*)$", line, re.I)
        if not r:
            g = None; continue   # a category or other-office heading ends the district
        if g is None: continue
        name = re.sub(r"^(?:remaining\s+)?congressional\s+townships?\b\s*", "", r.group(3).strip(), flags=re.I)
        name = re.sub(r"\s*\([A-Za-z .]+\)$", "", name).strip(" ,;-*")   # residence area in parentheses
        if not name or re.search(r"no candidate|\d|\b(?:township|congressional|remaining|incorporated|at large)\b", name, re.I) or len(name.split()) < 2: continue
        term = 2 if r.group(2) or r.group(1) == "2" else 4
        if name.isupper(): name = _title(name)
        out.setdefault(g, []).append([name, "", term, ""]); n += 1
    if show:
        log(f"  {county}: {n} candidates (coded list); sample " + "; ".join(f"{dist[k]['n']}: {[r[0] for r in v][:4]}" for k, v in list(out.items())[-4:]))
        if heads: log(f"  {county}: district lines not matched: {heads}")
    return n


SECTION = re.compile(r"^(SCHOOL DISTRICTS?|SCHOOL BOARDS?|CITY|CITIES|VILLAGES?|TOWNSHIPS?|PARK DISTRICTS?|LIBRARY DISTRICTS?|FIRE(?: PROTECTION)? DISTRICTS?|"
                     r"COMMUNITY COLLEGES?|REGIONAL BOARD OF (?:SCHOOL )?TRUSTEES|SANITARY DISTRICTS?|FOREST PRESERVE|AIRPORT AUTHORITY|MUNICIPAL|"
                     r"MULTI-TOWNSHIP|ROAD DISTRICTS?|CEMETERY|WATER RECLAMATION|MOSQUITO ABATEMENT)\b(?:\s*\(CONT[A-Z.]*\))?$")


def sections(by, dist, county, text, out, miss, show):
    """Lists grouped by office type ('SCHOOL DISTRICT', 'PARK DISTRICT', ...) with each school district headed by its
    name and number ('DURAND #322', 'ROCKFORD #205'), then 'FULL TERM -' / 'VOTE FOR 3', then one candidate per line
    with the home address after the name (Winnebago). Only names are kept."""
    g, term, n, heads, school = None, 4, 0, [], False
    for raw in text.splitlines():
        line = re.sub(r"(?<=[A-Za-z.])(?=\d)", " ", re.sub(r"\s+", " ", raw)).strip()   # 'JR.1634 ...' -> 'JR. 1634 ...'
        if not line: continue
        sm = SECTION.match(line.upper()) if line.isupper() else None
        if sm:
            school = line.upper().startswith("SCHOOL"); g = None; continue
        if not school: continue
        dm = re.match(r"^([A-Z][A-Za-z .'\-]+?)\s*#\s*(\d+)\b\s*(.*)$", line)
        if dm and not re.search(r"\bSUB\b", line, re.I):
            g = _match(by, dist, county, f"{dm.group(1)} School District {dm.group(2)}")
            term = 4
            if not g and len(heads) < 15: heads.append(line[:90])
            line = dm.group(3).strip()   # the first candidate can share the heading's line
            if not line: continue
        if g is None: continue
        while True:   # 'FULL TERM -' / 'UNEXPIRED 2 YEAR TERM' / 'VOTE FOR 3' can share a line with the first name
            pm = re.match(r"^(?:(full\s+term)|(unexpired)\b.*?\bterm|vote\s+for\s+\d+|sub[- ]?dist\.?\s+[A-Z]\b)\s*-?\s*", line, re.I)
            if not pm or not pm.group(0): break
            if pm.group(1): term = 4
            if pm.group(2): term = 2
            line = line[pm.end():]
        if not line or re.search(r"sub[- ]?dist|congressional|township|\btwps?\b\.?|remaining|incorporated", re.split(r"\s(?=\d)", line)[0], re.I): continue
        name = _name_from(line)
        if not name or re.search(r",|\bIL$", name): continue
        if re.sub(r"\bMc", "MC", name).isupper(): name = _title(name)
        st = "withdrew" if re.search(r"withdr", line, re.I) else ""
        out.setdefault(g, []).append([name, "", term, st]); n += 1
    if show:
        log(f"  {county}: {n} candidates (sectioned list); sample " + "; ".join(f"{dist[k]['n']}: {[r[0] for r in v][:4]}" for k, v in list(out.items())[-4:]))
        if heads: log(f"  {county}: district lines not matched: {heads}")
    return n


def _source_text(url, kind):
    r = get(url, timeout=120)
    ct = r.headers.get("content-type", "").lower()
    if kind == "pdf" or "pdf" in ct or r.content[:4] == b"%PDF":
        return dupage_text(r.content)
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(r.text, "html.parser")
    for t in soup(["script", "style", "nav", "header", "footer"]): t.decompose()
    for br in soup.find_all(["br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "td"]): br.append("\n")
    return soup.get_text()


def other_counties(by, dist, out, miss, msgs):
    import csv
    p = DATA / "candidate_sources.csv"
    if not p.exists(): return
    for row in csv.DictReader(l for l in p.open(encoding="utf-8") if not l.startswith("#")):
        county, url = row["county"].strip(), row["url"].strip()
        if not url or county.lower() in ("cook", "dupage"): continue
        try:
            kind = (row.get("kind") or "").strip()
            txt = _source_text(url, kind)
            k = (coded if kind == "coded" else sections if kind == "sections" else blocks if kind == "blocks" or re.search(r"\nFiled:", txt) else generic)(by, dist, county, txt, out, miss, True)
            msgs.append(f"{county}: {k}")
            SRC[county] = row.get("page", "").strip() or url
        except Exception as e:
            msgs.append(f"{county}: failed ({e})")


SRC = {}


def update_candidates(meta=None, dry=False):
    dist = load("districts.json", {})
    by = _index(dist)
    out, miss, msgs = {}, [], []
    for name, fn in (("Cook", cook), ("DuPage", dupage)):
        try:
            k = fn(by, dist, out, miss)
            msgs.append(f"{name}: {k} rows")
        except Exception as e:
            msgs.append(f"{name}: failed ({e})")
            if meta is not None: meta.setdefault("errors", []).append(f"candidates {name}: {e}")
    other_counties(by, dist, out, miss, msgs)
    old = load("candidates.json", {})
    if not out and old.get("d"):
        return [f"Candidates: nothing read, kept the old list ({'; '.join(msgs)})"]
    for g in out:                          # keep the county clerk's order; drop exact repeats
        seen, rows = set(), []
        for r in out[g]:
            if r[0].lower() in seen: continue
            seen.add(r[0].lower()); rows.append(r)
        out[g] = rows
    res = {"made": today(), "election": ELECTION, "src": {"Cook": COOK_PAGE, "DuPage": DUPAGE_PAGE, **SRC}, "d": out, "miss": sorted(set(miss))}
    if not dry: save("candidates.json", res)
    log(f"  candidates: {len(out)} districts, {sum(len(v) for v in out.values())} candidates; unmatched {len(res['miss'])}: {res['miss'][:10]}")
    return [f"Candidates: {len(out)} districts ({'; '.join(msgs)})"]


if __name__ == "__main__":
    print(update_candidates())
