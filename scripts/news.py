"""News stories about each district's misuse of money (last 5 years).

For each district, a news search (Google News RSS, with Bing News RSS as a fallback) looks for the district's
name together with words like embezzlement, misspent, fraud, theft, audit or investigation, first across all news
and then within Illinois newspapers, TV and radio stations (Patch, Tribune, Sun-Times, WGN, Pantagraph and others
listed in OUTLETS). Only headlines that
name the district and use one of those words are kept, so the list is short but may still include a story
that is about something else; readers open each one. Each district is searched again about once a month.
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

def _ok(t, names, words, num, college, uniq=False):
    """Does the headline name this district/college and use a money-problem word?"""
    tl = t.lower()
    if not KEEP.search(t): return False
    if any(n and n.lower() in tl for n in names): return True
    if not words: return False
    if college:  # e.g. "Moraine Valley" + "college"
        return all(w.lower() in tl for w in words[:2]) and "college" in tl
    if num:      # e.g. "Lockport" + "205"; or "Cicero school officials" when only one district starts with "Cicero"
        return words[0].lower() in tl and (bool(re.search(rf"\b{re.escape(num[0])}\b", t)) or
                                           (uniq and bool(re.search(r"school|district|board|superintendent", tl))))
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

def search(q):
    """General news search, then one search per group of Illinois outlets. Fails only if every search fails."""
    out, errs = [], []
    for full in [f"{q} ({TERMS})"] + [f"{q} ({SHORT_TERMS}) (" + " OR ".join("site:" + s for s in grp) + ")" for grp in OUTLETS]:
        try: out += _one(full)
        except Exception as e: errs.append(str(e))
        time.sleep(1.5)
    if errs and not out: raise RuntimeError("; ".join(errs[:2]))
    return out, "news"

def update_news(meta, dry=False, college=False, minutes=50, recheck_days=28, years=5):
    D = load("districts.json", {})
    S = load("news.json", {"d": {}, "chk": {}})
    if S.get("v") != 2:   # v2 added the Illinois-outlet searches: search everyone again
        S["chk"], S["v"] = {}, 2
    today = dt.date.today()
    since = today - dt.timedelta(days=365 * years)
    order = sorted(D, key=lambda g: S["chk"].get(g, ""))
    stop = time.time() + minutes * 60
    done = found = fails = 0
    first = {}
    for g in D:
        w = _name_bits(D[g], college)[2]
        if w: first[w[0].lower()] = first.get(w[0].lower(), 0) + 1
    uq = lambda w: bool(w) and first.get(w[0].lower()) == 1
    cleaned = 0
    for g in list(S["d"]):  # drop saved headlines that no longer pass the current name check
        if g not in D: continue
        _, names, words, num = _name_bits(D[g], college)
        keep_old = [x for x in S["d"][g] if _ok(x[1], names, words, num, college, uq(words))]
        cleaned += len(S["d"][g]) - len(keep_old)
        if keep_old: S["d"][g] = keep_old
        else: S["d"].pop(g)
    if cleaned and not dry: save("news.json", S)
    for g in order:
        if time.time() > stop or fails >= 8: break
        last = S["chk"].get(g)
        if last and (today - dt.date.fromisoformat(last)).days < recheck_days: continue
        q, names, words, num = _name_bits(D[g], college)
        try:
            items, eng = search(q)
            fails = 0
        except Exception as e:
            fails += 1; log(f"  news {g}: {e}"); time.sleep(10); continue
        keep = {}
        for d, t, src, link in items:
            if d and d < since: continue
            tl = t.lower()
            if not _ok(t, names, words, num, college, uq(words)): continue
            k = re.sub(r"\W+", " ", tl)[:80]
            if k not in keep: keep[k] = [d.isoformat() if d else "", t, src, link]
        old = {re.sub(r"\W+", " ", x[1].lower())[:80]: x for x in S["d"].get(g, [])}
        old.update(keep)
        lst = sorted((x for x in old.values() if not x[0] or x[0] >= since.isoformat()), key=lambda x: x[0], reverse=True)[:12]
        if lst: S["d"][g] = lst
        else: S["d"].pop(g, None)
        S["chk"][g] = today.isoformat()
        done += 1; found += len(keep)
        time.sleep(2.5)
        if done % 50 == 0 and not dry: save("news.json", S)
    if not dry and done: save("news.json", S)
    meta["news_checked"] = done
    return [f"News: searched {done} districts, kept {found} headlines; {len(S['d'])} districts have stories"] if done else []
