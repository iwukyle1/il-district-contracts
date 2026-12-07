"""News stories about each district's misuse of money (last 5 years).

For each district, a news search (Google News RSS, with Bing News RSS as a fallback) looks for the district's
name together with words like embezzlement, misspent, fraud, theft, audit or investigation, first across all news
and then within Illinois newspapers, TV and radio stations (Patch, Tribune, Sun-Times, WGN, Pantagraph and others
listed in OUTLETS). Only headlines that
name the district and use one of those words are kept, so the list is short but may still include a story
that is about something else; readers open each one. Each district is searched again about once a month.
A second search looks for good news about the people who work there: teachers, support staff and other union
members who win awards, are honored, or are recognized for their work. It keeps headlines that name the district,
mention a staff member or the union, and use a word like award, honored or "teacher of the year".
Only the headline, source, date and link are kept (no article text).

Shared by the K-12 and community college sites.
"""
import datetime as dt, re, time, html
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import requests

from common import UA, load, log, save

TERMS = ('embezzlement OR embezzled OR misspent OR misspending OR misuse OR "misused" OR fraud OR theft OR stole '
         'OR "audit" OR overspending OR overpaid OR kickback OR "inspector general" OR investigation OR indicted '
         'OR "credit card" OR "improper"')
KEEP = re.compile(r"embezzl|misspen|misus|fraud|theft|\bstole|\bstolen|\baudit(s|ed|ing|or|ors)?\b|overspen|overpa(id|y)|kickback|"
                  r"inspector general|investigat|indict|charged|credit card|improper|misconduct|missing (money|funds)|"
                  r"\bwaste(d|ful)?\b|scandal|bid[- ]rigging|conflict of interest|overbill|double[- ]dipp|"
                  r"\bseverance|buyout|golden parachute|pension spik|no-bid|unauthori[sz]ed|"
                  r"probe|subpoena|lavish|perks?\b|junket|swank|questionable|spen\w* (thousands|millions|\$)|"
                  r"travel (costs|expenses|spending|bills)", re.I)
GENERIC = set("""school schools district dist community consolidated unit high elementary township twp public of the and no
cusd ccsd chsd sd esd usd county college colleges city area""".split())

POS_TERMS = ('award OR honored OR honor OR "of the year" OR recognized OR recognition OR "Golden Apple" '
             'OR "Those Who Excel" OR "National Board" OR celebrates OR hero OR retires OR named OR wins')
POS = re.compile(r"\baward|\bhonor|of the year|recogni[sz]|golden apple|those who excel|national board|"
                 r"\bcelebrat|\bhero|\bretir|\bwins?\b|\bwon\b|finalist|kohl|milken|presidential|"
                 r"\bthank|lifesav|saves? (a )?(life|student)|scholarship|grant", re.I)
STAFF = re.compile(r"teacher|educator|faculty|professor|instructor|\bstaff|employee|paraprofessional|\bpara\b|aide|"
                   r"custodian|janitor|bus driver|driver|nurse|counselor|social worker|psychologist|librarian|coach|"
                   r"secretary|cafeteria|lunch lad|food service|maintenance|union|federation|\bAFT\b|\bIEA\b|"
                   r"\bIFT\b|local \d+", re.I)
NEG = re.compile(r"charged|arrest|accused|lawsuit|sued|fired|resign|abuse|misconduct|investigat|indict|guilty|"
                 r"sentenc|dies|died|death|killed|shooting|crash|\bpresident\b|superintendent|chancellor|"
                 r"\bhired\b|\bhires\b|new (head )?coach|head (\w+\W+){0,3}coach|assistant (\w+\W+){0,3}coach", re.I)
STUDENTS_ONLY = re.compile(r"\bstudents?\b", re.I)
STAFF_CORE = re.compile(r"teacher|educator|faculty|professor|instructor|\bstaff|employee|union|federation", re.I)

def _name_bits(v, college):
    n = v.get("n") or ""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'\-]+", n) if w.lower() not in GENERIC and len(w) > 2]
    num = re.findall(r"\b(\d{1,3}[A-Z]?)\b", n)
    if college:
        return f'"{n}"', [n] + v.get("cn", []), words, num
    if "Chicago Public School" in n or n.startswith("City of Chicago"):
        return "Chicago Public Schools", ["Chicago Public Schools", "CPS"], ["Chicago"], []
    if words and num:
        q = f'"{" ".join(words[:2])}" "{num[0]}"'
    elif num:
        q = f'"District {num[0]}" "{v.get("c", "")}"'
    else:
        q = f'"{n}"'
    return q, [n], words, num

def _ok(t, names, words, num, college, uniq=False, kind="d"):
    """Does the headline name this district/college and fit the kind of story?
    kind "d": uses a money-problem word.  kind "p": good news about a staff member or the union."""
    tl = t.lower()
    if kind == "d" and not KEEP.search(t): return False
    if kind == "p" and not (POS.search(t) and STAFF.search(t) and not NEG.search(t)): return False
    if kind == "p" and STUDENTS_ONLY.search(t) and not STAFF_CORE.search(t): return False   # students honored, not staff
    if any(n and n.lower() in tl for n in names): return True
    if not words: return False
    if college:  # e.g. "Moraine Valley" + "college"
        return all(w.lower() in tl for w in words[:2]) and "college" in tl
    if num:      # e.g. "Lockport" + "205"; or "Cicero school officials" when only one district starts with "Cicero"
        n = re.escape(num[0])
        numok = re.search(rf"\b(district|dist|d|sd|cusd|ccsd|chsd|esd|unit|no|#)\.?\s*#?{n}\b", t, re.I) or \
                re.search(rf"\b{re.escape(words[0])}\W+(\w+\W+){{0,3}}?{n}\b", t, re.I)       # "Lockport 205", "District 99"
        return words[0].lower() in tl and (bool(numok) or (uniq and bool(re.search(r"school|district|board|superintendent", tl))))
    return all(w.lower() in tl for w in words[:2]) and bool(re.search(r"school|district|board|superintendent", tl))

def _rss(url):
    r = requests.get(url, headers=UA, timeout=40)
    if r.status_code != 200 or b"<rss" not in r.content[:500]:
        raise RuntimeError(f"HTTP {r.status_code}")
    root = ET.fromstring(r.content)
    out = []
    for it in root.iter("item"):
        t = html.unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        src = (it.findtext("source") or "").strip()
        try: d = parsedate_to_datetime(it.findtext("pubDate") or "").date()
        except Exception: d = None
        if not src and " - " in t: t, src = t.rsplit(" - ", 1)
        elif src and t.endswith(" - " + src): t = t[: -len(src) - 3]
        out.append((d, t, src, link))
    return out

# Illinois newspapers, TV and radio newsrooms searched by name, in addition to the general search, so local
# stories that the general search ranks low still turn up. Each group is one extra search per district.
OUTLETS = [
    # Chicago-area papers and local news sites
    ["patch.com", "chicagotribune.com", "suntimes.com", "dailyherald.com", "shawlocal.com", "chicagoreader.com",
     "chalkbeat.org", "capitolnewsillinois.com", "nwi.com", "chicagocrusader.com"],
    # Chicago TV and radio
    ["wgntv.com", "wgnradio.com", "wbez.org", "news.wttw.com", "abc7chicago.com", "nbcchicago.com",
     "cbsnews.com/chicago", "fox32chicago.com", "audacy.com/wbbm780", "wlsam.com"],
    # Downstate papers
    ["pantagraph.com", "news-gazette.com", "pjstar.com", "sj-r.com", "rrstar.com", "herald-review.com",
     "qconline.com", "bnd.com", "thesouthern.com", "stltoday.com", "jg-tc.com", "whig.com"],
    # Downstate TV and public radio
    ["nprillinois.org", "wglt.org", "wcbu.org", "wnij.org", "wsiu.org", "wjbc.com", "wcia.com", "wandtv.com",
     "wifr.com", "kwqc.com", "ksdk.com", "kmov.com", "week.com", "wsil.com", "khqa.com"],
]
SHORT_TERMS = "embezzlement OR misspent OR misuse OR fraud OR theft OR audit OR investigation OR indicted"

def _one(full):
    try:
        return _rss(f"https://news.google.com/rss/search?q={quote_plus(full + ' when:5y')}&hl=en-US&gl=US&ceid=US:en")
    except Exception as e:
        log(f"  news: Google failed ({e}); trying Bing")
        return _rss(f"https://www.bing.com/news/search?q={quote_plus(full)}&format=rss&count=50")

POS_SITES = ["patch.com", "chicagotribune.com", "suntimes.com", "dailyherald.com", "shawlocal.com", "pantagraph.com",
             "news-gazette.com", "pjstar.com", "sj-r.com", "rrstar.com", "herald-review.com", "wgntv.com", "nprillinois.org"]

def search(q, kind="d"):
    """General news search, then searches limited to Illinois outlets. Fails only if every search fails.
    kind "d" (money problems): one search per outlet group.  kind "p" (good news): one search of the main local outlets."""
    out, errs = [], []
    if kind == "d":
        qs = [f"{q} ({TERMS})"] + [f"{q} ({SHORT_TERMS}) (" + " OR ".join("site:" + s for s in grp) + ")" for grp in OUTLETS]
    else:
        qs = [f"{q} (teacher OR teachers OR staff OR educator) ({POS_TERMS})",
              f"{q} (teacher OR staff) (award OR honored OR recognized OR \"of the year\") (" + " OR ".join("site:" + s for s in POS_SITES) + ")"]
    for full in qs:
        try: out += _one(full)
        except Exception as e: errs.append(str(e))
        time.sleep(1.5)
    if errs and not out: raise RuntimeError("; ".join(errs[:2]))
    return out, "news"

def update_news(meta, dry=False, college=False, minutes=50, recheck_days=28, years=5):
    D = load("districts.json", {})
    S = load("news.json", {"d": {}, "p": {}, "chk": {}})
    S.setdefault("p", {})
    if S.get("v") != 3:   # v2 added the Illinois-outlet searches, v3 the good-news search: search everyone again
        S["chk"], S["v"] = {}, 3
    today = dt.date.today()
    since = today - dt.timedelta(days=365 * years)
    order = sorted(D, key=lambda g: S["chk"].get(g, ""))
    stop = time.time() + minutes * 60
    done = found = good = fails = 0
    first = {}
    for g in D:
        w = _name_bits(D[g], college)[2]
        if w: first[w[0].lower()] = first.get(w[0].lower(), 0) + 1
    uq = lambda w: bool(w) and first.get(w[0].lower()) == 1
    cleaned = 0
    for kind in ("d", "p"):  # drop saved headlines that no longer pass the current checks
        for g in list(S[kind]):
            if g not in D: continue
            _, names, words, num = _name_bits(D[g], college)
            keep_old = [x for x in S[kind][g] if _ok(x[1], names, words, num, college, uq(words), kind)]
            cleaned += len(S[kind][g]) - len(keep_old)
            if keep_old: S[kind][g] = keep_old
            else: S[kind].pop(g)
    if cleaned and not dry: save("news.json", S)
    for g in order:
        if time.time() > stop or fails >= 8: break
        last = S["chk"].get(g)
        if last and (today - dt.date.fromisoformat(last)).days < recheck_days: continue
        q, names, words, num = _name_bits(D[g], college)
        try:
            got = {kind: search(q, kind)[0] for kind in ("d", "p")}
            fails = 0
        except Exception as e:
            fails += 1; log(f"  news {g}: {e}"); time.sleep(10); continue
        for kind, items in got.items():
            keep = {}
            for d, t, src, link in items:
                if d and d < since: continue
                if not _ok(t, names, words, num, college, uq(words), kind): continue
                k = re.sub(r"\W+", " ", t.lower())[:80]
                if k not in keep: keep[k] = [d.isoformat() if d else "", t, src, link]
            old = {re.sub(r"\W+", " ", x[1].lower())[:80]: x for x in S[kind].get(g, [])}
            old.update(keep)
            lst = sorted((x for x in old.values() if not x[0] or x[0] >= since.isoformat()), key=lambda x: x[0], reverse=True)[:12]
            if lst: S[kind][g] = lst
            else: S[kind].pop(g, None)
            if kind == "d": found += len(keep)
            else: good += len(keep)
        S["chk"][g] = today.isoformat()
        done += 1
        time.sleep(2.5)
        if done % 50 == 0 and not dry: save("news.json", S)
    if not dry and done: save("news.json", S)
    meta["news_checked"] = done
    return [f"News: searched {done} districts; kept {found} spending-problem and {good} good-news headlines; "
            f"{len(S['d'])} districts have spending stories, {len(S['p'])} have good news about staff"] if done else []
