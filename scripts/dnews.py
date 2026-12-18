"""dnews  Recent news about each district that could matter at the bargaining table.

Searches Google News (Bing News as a fallback) for each district's name together with bargaining-related words,
and keeps only headlines that (1) name the district and (2) are about contracts, unions and strikes, layoffs and
staffing, pay and benefits, the budget, taxes and referendums, the superintendent and school board, or school
closings and enrollment. Sports, awards, student events, obituaries and crime stories are left out.

WSTU Local 571 districts are searched every day; every other district about once a week (as many as fit in the
time budget). A few statewide searches run every day too, and their headlines are matched to districts by name.
Keeps headlines from the last 6 months, at most 15 per district. Only the headline, source, date and link are kept.

Output: data/dnews.json  {made, cats:[[id,label]], d:{g:[[date,title,source,url,[cat,...]]]}, chk:{g:date}}
"""
import datetime as dt, re, time

from common import load, log, save
from news import _name_bits, _rss
from urllib.parse import quote_plus

KEEP_DAYS, MAX_PER, RECHECK = 183, 15, 7
WSTU = ["1704020", "1704050", "1706450", "1710200", "1713940", "1713970", "1714100", "1715780", "1707170",
        "1722740", "1723850", "1724330", "1726880", "1732910", "1733990", "1734770"]

TERMS = ('teachers OR union OR contract OR strike OR negotiations OR layoffs OR budget OR deficit OR referendum OR levy '
         'OR superintendent OR "school board" OR staff OR enrollment OR closing OR outsourcing OR salary OR raises '
         'OR insurance OR pension OR cuts OR tax')
STATEWIDE = [
    'Illinois teachers union contract school district',
    'Illinois teachers strike OR "strike vote" school district',
    'Illinois school district "tentative agreement" teachers',
    'Illinois school district layoffs OR "reduction in force" OR "pink slips"',
    'Illinois school district budget deficit cuts',
    'Illinois school district referendum OR levy OR "tax increase"',
    'Illinois school board superintendent contract OR resigns OR hired',
    'Illinois school district outsourcing OR privatize custodians OR "bus drivers" OR paraprofessionals',
    'Illinois school closing OR consolidation enrollment decline district',
]

CATS = [
    ("bargain", "Bargaining & union", r"\bcontracts?\b|negotiat|\bunions?\b|\bstrikes?\b|striking|collective bargaining|tentative agreement|"
                                     r"\bmediat|impasse|picket|federation|education association|\bIEA\b|\bIFT\b|\bAFT\b|\bNEA\b|walk ?out|work stoppage|(teachers|union|staff|members|parents) rall(y|ied|ies)"),
    ("jobs", "Jobs, layoffs & staffing", r"layoffs?|laid off|reduction in force|\bRIF\b|pink slip|eliminat\w* (\w+ )?(jobs|positions)|"
                                        r"cuts? (\d+ |\w+ ){0,2}(jobs|positions|staff|teachers|aides)|shortage|vacanc|outsourc|privatiz|"
                                        r"staffing|\bhiring\b|class sizes?|caseload"),
    ("pay", "Pay & benefits", r"\bsalar|\braises?\b|\bpay\b|compensation|health insurance|\binsurance\b|benefits|pension|\bTRS\b|stipend"),
    ("money", "Budget, taxes & funding", r"budget|deficit|surplus|reserves|fund balance|\blevy|\btax(es)?\b|referendum|\bbonds?\b|\baudit|"
                                        r"funding|evidence[- ]based|state aid|spending|financ|revenue|cost"),
    ("leaders", "Superintendent & board", r"superintendent|school board|board of education|board (member|president|votes?|approves?|election)|"
                                         r"\bresign|administrator|principal"),
    ("schools", "Schools, enrollment & calendar", r"\bclos(e|es|ing|ure)\b|consolidat|\bmerg|enrollment|boundar|new school|construction|"
                                                 r"school calendar|start times?|four-day|school day|e-learning|remote learning"),
]
CAT_RE = [(k, re.compile(p, re.I)) for k, _, p in CATS]
SKIP = re.compile(
    r"football|basketball|baseball|softball|soccer|volleyball|wrestl|hockey|lacrosse|tennis|\bgolf|\btrack\b|cross[- ]country|"
    r"\bswim|bowling|cheer|dance team|varsity|playoff|tournament|\bgame\b|\bgames\b|\bscores?\b|\bdefeats?\b|\bbeats?\b|"
    r"\bseason\b|athlet|\bIHSA\b|\bcoach|state title|championship|sectional|regional final|all-state|"
    r"obituar|\bdies\b|\bdied\b|funeral|honor roll|\bprom\b|homecoming|graduat|musical|concert|theat(er|re)|spelling bee|"
    r"science fair|scholarship|student of the|valedictorian|salutatorian|award|honored|of the year|recogni[sz]|celebrat|"
    r"arrest|charged|accused|shooting|\bshot\b|stabb|crash|police|sheriff|\bfire\b|lockdown|\bthreat|missing|"
    r"real estate|for sale|homes? for|open house|recipe|horoscope|weather|lottery", re.I)

SPORTY = re.compile(r"\bwins?\b|\bwon\b|\bvictory\b|\brally\b", re.I)   # skipped unless the story is about bargaining or pay

def _cats(t):
    return [k for k, r in CAT_RE if r.search(t)]

SCHOOLISH = re.compile(r"school|district|\bD-?\d|\bboard\b|teacher|educator|superintendent|principal|union|staff|student|"
                       r"referendum|levy|classroom|campus|\bCUSD\b|\bSD\b|\bESD\b|\bHSD\b", re.I)
CPS = re.compile(r"\bCPS\b|Chicago Public Schools|Chicago Teachers Union|\bCTU\b", re.I)

def _ok(t, names, words, num, uniq):
    """Headline names this district and is about a school or district."""
    tl = t.lower()
    if any(n and re.search(r"\b" + re.escape(n) + r"\b", t, re.I if len(n) > 4 else 0) for n in names): return True
    if not words: return False
    if CPS.search(t) and "chicago" not in " ".join(words).lower(): return False
    if not SCHOOLISH.search(t) and not num: return False
    phrase = re.search(r"\b" + r"\W+".join(re.escape(w) for w in words[:2]) + r"\b", t, re.I)
    if not phrase: return False
    if num:
        n = re.escape(num[0])
        numok = re.search(rf"\b(district|dist|d|sd|cusd|ccsd|chsd|esd|unit|no|#)\.?\s*-?#?{n}\b", t, re.I) or \
                re.search(rf"\b{re.escape(words[0])}[\s\-]+(\w+[\s\-]+)?{n}\b", t, re.I)
        return bool(numok) or (uniq and bool(SCHOOLISH.search(t)))
    return bool(SCHOOLISH.search(t))

def _search(q):
    full = f"{q} when:180d"
    try:
        return _rss(f"https://news.google.com/rss/search?q={quote_plus(full)}&hl=en-US&gl=US&ceid=US:en")
    except Exception as e:
        log(f"  dnews: Google failed ({e}); trying Bing")
        return _rss(f"https://www.bing.com/news/search?q={quote_plus(q)}&format=rss&count=50")

def update_dnews(meta, dry=False, only=None, minutes=20):
    D = load("districts.json", {}); D = D.get("d", D)
    S = load("dnews.json", {"d": {}, "chk": {}})
    S.setdefault("d", {}); S.setdefault("chk", {})
    today = dt.date.today(); since = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    first = {}
    bits = {}
    for g in D:
        bits[g] = _name_bits(D[g], False)
        w = bits[g][2]
        if w: first[w[0].lower()] = first.get(w[0].lower(), 0) + 1
    uq = lambda w: bool(w) and first.get(w[0].lower()) == 1

    def add(g, d, t, src, link):
        if not t or SKIP.search(t): return 0
        c = _cats(t)
        if not c or (SPORTY.search(t) and not {"bargain", "pay", "jobs"} & set(c)): return 0
        ds = d.isoformat() if d else ""
        if ds and ds < since: return 0
        k = re.sub(r"\W+", " ", t.lower())[:80]
        cur = {re.sub(r"\W+", " ", x[1].lower())[:80]: x for x in S["d"].get(g, [])}
        if k in cur: return 0
        cur[k] = [ds, t, src, link, c]
        S["d"][g] = sorted(cur.values(), key=lambda x: x[0], reverse=True)[:MAX_PER]
        return 1

    # drop saved headlines that no longer pass, or are too old
    for g in list(S["d"]):
        if g not in bits: S["d"].pop(g); continue
        _, names, words, num = bits[g]
        keep = [x for x in S["d"][g] if (not x[0] or x[0] >= since) and not SKIP.search(x[1]) and _cats(x[1])
                and _ok(x[1], names, words, num, uq(words))]
        for x in keep: x[4] = _cats(x[1])
        if keep: S["d"][g] = keep
        else: S["d"].pop(g)

    found = 0
    if not only:
        for q in STATEWIDE:
            try: items = _search(q)
            except Exception as e: log(f"  dnews statewide: {e}"); continue
            for d, t, src, link in items:
                for g, (_, names, words, num) in bits.items():
                    if _ok(t, names, words, num, uq(words)): found += add(g, d, t, src, link)
            time.sleep(1.5)

    if only: order = [g for g in only if g in D]
    else:
        due = lambda g: not S["chk"].get(g) or (today - dt.date.fromisoformat(S["chk"][g])).days >= RECHECK
        order = [g for g in WSTU if g in D] + sorted((g for g in D if g not in WSTU and due(g)), key=lambda g: S["chk"].get(g, ""))
    stop = time.time() + minutes * 60
    done = fails = 0
    for g in order:
        if time.time() > stop or fails >= 8: break
        q, names, words, num = bits[g]
        try: items = _search(f"{q} ({TERMS})"); fails = 0
        except Exception as e:
            fails += 1; log(f"  dnews {g}: {e}"); time.sleep(10); continue
        for d, t, src, link in items:
            if _ok(t, names, words, num, uq(words)): found += add(g, d, t, src, link)
        S["chk"][g] = today.isoformat(); done += 1
        time.sleep(3)
    S["made"] = today.isoformat()
    S["cats"] = [[k, l] for k, l, _ in CATS]
    if not dry: save("dnews.json", S)
    meta["dnews"] = today.isoformat()
    return [f"District news: searched {done} districts, {found} new headlines; {len(S['d'])} districts have recent bargaining-related news"]
