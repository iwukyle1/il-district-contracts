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


def _dnum(name):
    """District number from a name: 'School District 152 1/2' -> 152.5, '84.5' -> 84.5, '201-U' -> 201."""
    m = re.search(r"(?:District|Dist\.?|D)\s*(?:No\.?\s*)?(\d+)(?:\s*(?:1/2|½)|\.5|-5)?", name, re.I)
    if not m: return None
    n = float(m.group(1))
    if re.search(rf"{m.group(1)}\s*(?:1/2|½)|{m.group(1)}\.5\b|{m.group(1)}-5\b", name): n += 0.5
    return n


def _kind(name, jtype=""):
    s = f"{name} {jtype}".lower()
    if "high school" in s: return "hs"
    if "unit" in s or "cusd" in s or re.search(r"\bcud\b", s): return "unit"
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
    return by


def _match(by, dist, county, name, jtype=""):
    n = _dnum(name)
    if n is None: return None
    c = COUNTY_RC[county]
    words = set(re.findall(r"[a-z]{4,}", name.lower())) - {"school", "district", "community", "consolidated", "high", "unit", "elementary", "township"}
    ov = lambda g: len(words & set(re.findall(r"[a-z]{4,}", dist[g]["n"].lower())))
    k = _kind(name, jtype)
    ids = by.get((c, n, k)) or []
    if not ids or (words and not any(ov(g) for g in ids)):   # main office in another county (Barrington 220 is in Lake)
        other = [g for g in by.get(("any", n, k), []) if ov(g)]
        if other: ids = other
    if not ids: ids = by.get((c, n, "*")) or []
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
    old = load("candidates.json", {})
    if not out and old.get("d"):
        return [f"Candidates: nothing read, kept the old list ({'; '.join(msgs)})"]
    for g in out:                          # keep the county clerk's order; drop exact repeats
        seen, rows = set(), []
        for r in out[g]:
            if r[0].lower() in seen: continue
            seen.add(r[0].lower()); rows.append(r)
        out[g] = rows
    res = {"made": today(), "election": ELECTION, "src": {"Cook": COOK_PAGE, "DuPage": DUPAGE_PAGE}, "d": out, "miss": sorted(set(miss))}
    if not dry: save("candidates.json", res)
    log(f"  candidates: {len(out)} districts, {sum(len(v) for v in out.values())} candidates; unmatched {len(res['miss'])}: {res['miss'][:10]}")
    return [f"Candidates: {len(out)} districts ({'; '.join(msgs)})"]


if __name__ == "__main__":
    print(update_candidates())
