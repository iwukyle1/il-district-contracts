"""Grievance articles: the full grievance procedure from each district's posted union contracts.

For the newest posted contract of each employee group in every district (text already saved in data/text/),
finds the grievance article, cuts it out from its heading to the next article, and pulls out the parts a new
leader looks for first: how the contract defines a grievance, the deadlines (with the kind of days), the steps,
and whether it ends in binding arbitration.
Writes data/grievance/<district>.json (loaded only when someone opens that district) and data/grievance/index.json:
  {"made", "d": [[unit, start, end, page, last page, url, {"def", "days": [[n, kind, context]], "steps", "arb"}, text], ...]}
No network use: it only reads files already in the repository.
"""
import datetime as dt, re

from clauses import _text
from common import DATA, load, save

CAP = 14000          # characters of article text kept per contract
HEAD = re.compile(
    r"^[ \t]*(?:(?:ARTICLE|Article|SECTION|Section|PART|Part)[ \t]+[\dIVXLC]+[A-Z]?[ \t]*[.:\-–—]?[ \t]*\n?[ \t]*)?"
    r"(?:[\dIVXLC]+[.)][ \t]*)?"
    r"(GRIEVANCE\s+(?:PROCEDURES?|AND\s+ARBITRATION|PROCESS|RESOLUTION|ADJUSTMENT)?[^\n]{0,40}|GRIEVANCES?[ \t]*$"
    r"|Grievance\s+(?:Procedures?|and\s+Arbitration|Process|Resolution|Adjustment)[^\n]{0,40})[ \t]*$",
    re.M)
INLINE = re.compile(r"\b(?:ARTICLE|Article)\s+[\dIVXLC]+[A-Z]?[.:\-–—]?\s+(?:GRIEVANCE\s+(?:PROCEDURES?|AND\s+ARBITRATION)|Grievance\s+(?:Procedures?|and\s+Arbitration))")
NEXT = re.compile(r"\b(?:ARTICLE|Article)\s+[\dIVXLC]+[A-Z]?[.:\-–—]?\s+[A-Z][A-Z,&\- ]{5,}\b|^[ \t]*(?:ARTICLE|Article)[ \t]+[\dIVXLC]+[A-Z]?\b|^[ \t]*(?:SECTION|PART)[ \t]+[\dIVXLC]+[ \t]*[.:\-–—]?[ \t]*[A-Z]{4,}", re.M)
WORDS = r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|twenty-?one|twenty-?five|thirty|forty|forty-?five|sixty|ninety"
DAYS = re.compile(rf"\b(?:(\d{{1,3}})|({WORDS}))\b(?:\s*\(\s*(\d{{1,3}})\s*\))?\s*(calendar|working|work|school|business|student attendance|attendance|employee work|teacher work|contract)?\s*days?\b", re.I)
NUMW = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
NUMW.update({"twentyone": 21, "twentyfive": 25, "thirty": 30, "forty": 40, "fortyfive": 45, "sixty": 60, "ninety": 90})


def _toc(seg):
    if seg[:500].count("\n") > 28: return True        # one or two words a line: a table of contents
    return bool(re.search(r"\.{4,}|_{5,}", seg[:300])) or len(re.findall(r"\n[^\n]{3,60}?\s\d{1,3}[ \t]*(?=\n)", seg[:600])) >= 4


def _score(seg):
    return len(re.findall(r"\b(step|level)\s*(\d|one|two|three|I{1,3}|four)\b", seg, re.I)) * 2 \
        + len(DAYS.findall(seg[:5000])) + 3 * bool(re.search(r"arbitrat", seg, re.I)) \
        + 3 * bool(re.search(r"grievance\W{1,3}(shall\s+)?(mean|be\s+defined|is\s+(defined\s+as\s+)?a)|defin", seg[:2500], re.I))


def _article(t):
    best = None
    import itertools
    for m in itertools.chain(HEAD.finditer(t), INLINE.finditer(t)):
        i = m.start()
        seg = t[i:i + 6000]
        if _toc(seg): continue
        nx = NEXT.search(t, m.end() + 400)
        j = nx.start() if nx and nx.start() - i < 40000 else min(len(t), i + 20000)
        s = _score(t[i:j])
        if s >= 6 and (best is None or s > best[0]): best = (s, i, j)
    if not best:                                    # no heading: start at the definition of a grievance
        m = re.search(r"(the\s+term\s+)?[\"“]?grievance[\"”]?\W{1,4}(shall\s+)?(mean|be\s+defined|is\s+defined)", t, re.I)
        if not m: return None
        i = t.rfind("\n", 0, m.start()) + 1
        prev = t.rfind("\n", 0, max(0, i - 1)) + 1
        if re.search(r"grievance|definition", t[prev:i], re.I): i = prev
        nx = NEXT.search(t, m.end() + 400)
        j = nx.start() if nx and nx.start() - i < 30000 else min(len(t), i + 15000)
        if _score(t[i:j]) < 6: return None
        best = (0, i, j)
    return best[1], best[2]


DDEF = [
    re.compile(r"(?:the\s+(?:term|word)\s+)?[“\"'](?:work\s*|school\s+|business\s+|calendar\s+)?days?[”\"'](?:\s*,?\s*as\s+used\s+(?:in|throughout)\s+(?:this|the)\s+(?:Article|Agreement|Section|procedure)\s*,?)?\s*(?:shall\s+mean|means|mean|shall\s+be\s+(?:defined|interpreted|construed|understood)\s+(?:as|to\s+mean)|is\s+defined\s+as|shall\s+refer\s+to|refers?\s+to)[^.]{3,300}\.", re.I),
    re.compile(r"the\s+(?:term|word)\s+days?\s*(?:,?\s*as\s+used\s+(?:in|throughout)\s+(?:this|the)\s+(?:Article|Agreement|Section|procedure)\s*,?)?\s*(?:shall\s+mean|means|refers?\s+to|shall\s+refer\s+to)[^.]{3,300}\.", re.I),
    re.compile(r"(?:all\s+)?references?\s+to\s+[“\"']?days?[”\"']?[^.]{0,250}\b(?:calendar|working|work|school|business|student\s+attendance)\s+days?[^.]{0,120}\.", re.I),
    re.compile(r"[^.]{0,80}\b(?:time\s+limits?|days)\s+(?:in|under|specified\s+in|set\s+forth\s+in|referred\s+to\s+in)\s+this\s+(?:Article|section|procedure|Agreement)[^.]{0,60}\b(?:shall\s+be|are|mean|means|refer\s+to|shall\s+refer\s+to)\b[^.]{0,30}\b(?:calendar|working|work|school|business)\s+days[^.]{0,160}\.", re.I),
    re.compile(r"[^.]{0,80}\b(?:all\s+)?(?:time\s+limits|days)\b[^.]{0,40}\b(?:refer\s+to|shall\s+be|are|mean)\s+(?:calendar|working|school|business)\s+days[^.]{0,160}\.", re.I),
]


def _daysdef(flat):
    for rx in DDEF:
        m = rx.search(flat)
        if m and not re.search(r"\b(sick|personal|vacation|leave|bereavement|holiday)\s+days?\W{0,3}(shall\s+mean|means)", m.group(0), re.I):
            return m
    return None


def _num(a, b, c):
    if c: return int(c)
    if a: return int(a)
    return NUMW.get(re.sub(r"\W", "", b.lower()))


def _facts(seg):
    flat = re.sub(r"\s+", " ", seg.replace("\f", " "))
    df = None
    m = re.search(r"(?:\b(?:A|An|The\s+(?:term|word))\s+)?[“\"]?grievance[”\"]?(?:\s*[,(][^.]{0,60}?[,)])?[^.;:]{0,70}?\b(?:means|shall\s+mean|shall\s+be\s+(?:considered|defined\s+as|any)|is\s+defined\s+as|is\s+an?|is\s+any|refers\s+to|shall\s+consist\s+of)\b[^.]{10,420}\.", flat, re.I) \
        or re.search(r"(?:Any|A)\s+(?:claim|complaint|dispute|alleg)[^.]{10,420}?shall\s+(?:be\s+(?:considered\s+)?a|constitute\s+a)\s+grievance[^.]{0,120}\.", flat, re.I)
    if m:
        df = m.group(0).strip()
        if df[:1].islower(): df = df[0].upper() + df[1:]
    dd = _daysdef(flat)
    days, seen = [], set()
    for d in DAYS.finditer(flat):
        n = _num(d.group(1), d.group(2), d.group(3))
        if not n or n > 120: continue
        kind = (d.group(4) or "").lower().replace("work ", "working ").strip() or "days (kind not stated)"
        if kind in ("work", "employee work", "teacher work"): kind = "working"
        if kind == "attendance": kind = "student attendance"
        a = max(0, flat.rfind(" ", 0, max(0, d.start() - 110)))
        ctx = flat[a:min(len(flat), d.end() + 90)].strip()
        key = (n, kind)
        if key in seen: continue
        seen.add(key); days.append([n, kind, "…" + ctx + "…"])
        if len(days) >= 8: break
    steps = {re.sub(r"\W", "", s.lower()) for s in re.findall(r"\b(?:step|level|stage)\s*(\d|one|two|three|four|five|I{1,3}|IV|V)\b", flat, re.I)}
    norm = {"1": 1, "one": 1, "i": 1, "2": 2, "two": 2, "ii": 2, "3": 3, "three": 3, "iii": 3, "4": 4, "four": 4, "iv": 4, "5": 5, "five": 5, "v": 5}
    st = max([norm.get(s, 0) for s in steps] or [0])
    ords = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
    for o in re.findall(r"\b(first|second|third|fourth|fifth)\s+(?:step|level|stage)\b", flat, re.I): st = max(st, ords[o.lower()])
    for n in re.findall(r"\b(?:step|level|stage)\s+(?:no\.?|number|#)\s*(\d)\b", flat, re.I): st = max(st, int(n))
    lets = re.findall(r"\b(?:Step|STEP|Level|LEVEL)\s+([A-E])\b", flat)
    if lets: st = max(st, max(ord(x) - 64 for x in lets))
    arb = "binding" if re.search(r"(final\s+and\s+)?binding[^.]{0,60}arbitrat|arbitrat[^.]{0,200}(final\s+and\s+binding|shall\s+be\s+binding|binding\s+on)", flat, re.I) \
        else ("advisory" if re.search(r"advisory\s+arbitrat|arbitrat[^.]{0,120}advisory", flat, re.I)
              else ("yes" if re.search(r"arbitrat", flat, re.I) else ""))
    ddt = dd.group(0).strip()[:400] if dd else ""
    if ddt[:1].islower(): ddt = ddt[0].upper() + ddt[1:]
    return {"def": df[:600] if df else "", "dd": ddt, "days": days, "steps": st, "arb": arb}


def _clean(seg, page0):
    out, p = [], page0
    for k, part in enumerate(seg.split("\f")):
        if k: p += 1; out.append(f"\n[page {p}]\n")
        out.append(part)
    s = re.sub(r"[ \t]+", " ", "".join(out))
    s = re.sub(r"\n\s*\n+", "\n\n", s).strip()
    # rejoin lines the PDF broke mid-sentence; keep breaks before headings, steps and list items
    s = re.sub(r"(?<![.:;!?\n])[ ]?\n(?!\n|\s*(?:[A-Z][.)]\s|[A-Z]{3,}|\d+(?:\.\d+)*[.)]?\s|\(?[a-z0-9ivx]{1,4}\)|Step\b|STEP\b|Level\b|LEVEL\b|Section\b|SECTION\b|Article\b|ARTICLE\b|\[page))", " ", s)
    return s[:CAP] + ("…" if len(s) > CAP else "")


def update_grievance(meta=None, dry=False):
    con = load("contracts.json", {"d": {}}).get("d", {})
    out, n_docs, n_found = {}, 0, 0
    for g, c in con.items():
        best = {}
        for d in c.get("docs", []):
            if d.get("k") != "cba" or d.get("gone") or not d.get("txt") or not d.get("h"): continue
            u = d.get("unit") or "Other"
            if u not in best or (d.get("y") or [0, 0])[1] > (best[u].get("y") or [0, 0])[1]: best[u] = d
        for d in best.values():
            n_docs += 1
            t = _text(d["h"])
            if not t: continue
            a = _article(t)
            if not a: continue
            i, j = a
            p0, p1 = t.count("\f", 0, i) + 1, t.count("\f", 0, j) + 1
            y = d.get("y") or [None, None]
            f = _facts(t[i:j])
            if not f["dd"]:                          # "days" is often defined once, at the front of the contract
                tf = t.replace("\f", " ").replace("\n", " ")
                dm = _daysdef(tf)
                if dm and not re.search(r"definition|grievance|time\s+limit", tf[max(0, dm.start() - 700):dm.start()], re.I): dm = None
                if dm and re.search(r"hours|leave|absence", dm.group(0), re.I): dm = None
                if dm:
                    f["dd"] = re.sub(r"\s+", " ", dm.group(0)).strip()[:400]
                    f["dd"] = f["dd"][:1].upper() + f["dd"][1:]
                    f["dp"] = t[:dm.start()].count("\f") + 1   # same length after the replace, so the offset holds
            out.setdefault(g, []).append([d.get("unit") or "", y[0], y[1], p0, p1, d["u"], f, _clean(t[i:j], p0)])
            n_found += 1
    made = dt.date.today().isoformat()
    if not dry:
        folder = DATA / "grievance"
        folder.mkdir(exist_ok=True)
        for f in folder.glob("*.json"):
            if f.stem != "index" and f.stem not in out: f.unlink()
        for g, rows in out.items():
            save(f"grievance/{g}.json", {"made": made, "d": rows})
        save("grievance/index.json", {"made": made, "d": {g: len(r) for g, r in out.items()}})
    if meta is not None: meta["grievance"] = made
    return [f"Grievance articles: found in {n_found} of {n_docs} contracts ({len(out)} districts)"]


if __name__ == "__main__":
    print(update_grievance(dry=False))
