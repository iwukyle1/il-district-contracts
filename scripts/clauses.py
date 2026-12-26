"""Contract language library: how every district's contract words the same topic.

For each topic below, reads the newest posted contract for each employee group in every district (the text already
saved in data/text/) and keeps the one or two passages that best state that topic, with the page number.
Writes data/clauses/<topic id>.json, one small file per topic, so the site can load one topic at a time:
  {"id": "class", "t": "Class size", "made": date, "d": {district: [[unit, start, end, page, passage, url], ...]}}
No network use: it only reads files already in the repository.
"""
import datetime as dt, gzip, re

from common import DATA, load, log, save

NUM = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)"
# id, label, pattern that finds the topic, words that make a passage more likely to state the term itself
TOPICS = [
    ("class", "Class size and caseloads", r"class[- ]size|students per (class|section|teacher)|maximum (number )?of \d+ students|caseload", r"\d"),
    ("prep", "Planning / prep time and preparations", r"planning (time|period)|prep(aration)? (time|period)|plan time|\bpreparations\b", r"minutes|per (day|week)|no more than|\(\d+\)"),
    ("day", "Length of the workday", r"(work|teacher|employee)'?s? ?day (shall|will) (be|consist|not exceed)|length of (the )?(work|school) ?day|hours? per day|(\d+|seven|eight) (and (one-)?half )?hours", r"minutes|hours|a\.m\.|p\.m\."),
    ("sick", "Sick leave", r"sick (leave|days?)", rf"{NUM}\s*(\(\d+\)\s*)?(days?|hours)|accumulat"),
    ("bank", "Sick leave bank", r"sick (leave )?bank|catastrophic (leave|illness)", r"donat|contribut|eligib"),
    ("personal", "Personal days", r"personal (leave|business|days?)", rf"{NUM}\s*(\(\d+\)\s*)?days?"),
    ("bereave", "Bereavement leave", r"bereavement|funeral leave|death in the (immediate )?family", r"days?"),
    ("parental", "Parental / maternity leave", r"maternity|paternity|parental leave|child ?rearing|adoption leave|childbirth", r"weeks?|days?|paid"),
    ("insurance", "Health insurance: board's share", r"premium", r"\d+(\.\d+)?\s?%|health|medical|hospital|single|family|employee only|PPO|HMO"),
    ("raises", "Raises and salary increases", r"\b(increase[ds]?|raise)\b[^.]{0,100}?\d+(\.\d+)?\s?%", r"salar|schedule|base|step"),
    ("stipend", "Extra duty and stipends", r"extra[- ]duty|extracurricular|co-?curricular|stipend", r"\$\s?\d|%|index"),
    ("coverage", "Class coverage / subbing pay", r"(class|period) coverage|cover(ing)? (a |another )?(class|teacher)|substitut\w* (for|in) (a |another )?(class|teacher)|in lieu of (a )?(preparation|planning)", r"\$\s?\d|rate|paid|compensat"),
    ("overtime", "Overtime pay", r"overtime|time and (one-)?(a )?half|call[- ]back pay", r"hours?|rate|1\.5|time and"),
    ("subs", "Substitute pay", r"substitute (teacher|pay|rate)s?|daily (substitute|sub) rate|per diem substitute|long[- ]term substitute", r"\$\s?\d|per day|daily|rate|step|schedule"),
    ("rtw", "Retirees returning to work", r"retire(e|d) (teacher|employee|staff)s? (who )?return|return[- ]to[- ]work|post[- ]retirement employment|(re-?employ|rehire)\w* (a |of )?retire", r"\$\s?\d|days|TRS|rate|hours"),
    ("longevity", "Longevity pay", r"longevity", r"\$\s?\d|years"),
    ("retire", "Retirement incentives", r"retire\w*", r"incentive|\d+(\.\d+)?\s?%|\$\s?\d|notice"),
    ("tuition", "Tuition reimbursement", r"tuition reimburse\w*|reimburse\w* (for )?(tuition|course)", r"\$\s?\d|credit|hours"),
    ("rif", "Layoffs / reduction in force", r"reduction in force|honorable dismissal|lay ?offs?|recall", r"seniority|order|recall|sequence"),
    ("seniority", "Seniority", r"seniority", r"defin|list|tie|date"),
    ("eval", "Evaluation", r"evaluat\w*", r"observ|plan|rating|remediat|cycle"),
    ("grievance", "Grievance and arbitration", r"grievance|arbitrat\w*", r"days?|binding|step|level"),
    ("discipline", "Discipline and just cause", r"just cause|progressive discipline|disciplinary action", r"cause|notice|representation"),
    ("safety", "Student discipline and staff safety", r"(assault|battery|threat)\w* (on|against|of) (a |an )?(teacher|employee|staff)|teacher'?s? (right|authority) to remove|removal of (a )?student", r"report|remove|leave|paid"),
    ("transfer", "Transfers and vacancies", r"(involuntary |voluntary )?transfers?|vacanc(y|ies)", r"post|notice|apply|seniority"),
    ("union", "Union rights (dues, release time, leave)", r"dues deduction|union (business|leave|release)|association (business|leave|president)|release time", r"days?|paid|president|deduct"),
]
CAP = 2        # passages per contract

def rank(d):
    """Which posted document is "the contract" for a group: a full agreement beats an MOU, extension or side letter
    (those change a few sections and would hide the rest), then the newest end year."""
    amend = bool(re.search(r"MOU|memorand|extension|side\s*letter|addendum|amendment|tentative", d.get("t", ""), re.I)) or 0 < (d.get("pg") or 0) <= 6
    return (not amend, (d.get("y") or [0, 0])[1] or 0)

def _text(h):
    p = DATA / "text" / f"{h[:16]}.txt.gz"
    if not p.exists(): return None
    raw = p.read_bytes()
    try: return gzip.decompress(raw).decode("utf-8", "replace")
    except OSError: return raw.decode("utf-8", "replace")

def _toc(ctx):
    return bool(re.search(r"\.{4,}|(\s\d+\s+){4,}|_{6,}", ctx)) or len(re.findall(r"\b\d+\.\d+\s+[A-Z]", ctx)) >= 3 \
        or len(re.findall(r"[A-Za-z]\s+\d{1,3}\s+(\d+\.)?\d*\s*[A-Z]", ctx)) >= 4

def _best(t, rx, pref, n=CAP):
    cand, seen = [], 0
    for m in rx.finditer(t):
        seen += 1
        if seen > 600 or len(cand) > 120: break
        i = m.start()
        a = max(0, t.rfind(" ", 0, max(0, i - 160)))
        b = min(len(t), i + 340)
        ctx = t[a:b]
        if _toc(ctx): continue
        near = t[max(0, i - 120):i] + " " + t[m.end():m.end() + 220]          # around the match, not the match itself
        score = 2 * min(2, len(pref.findall(near))) + (1 if re.search(r"\b(shall|will)\b", near, re.I) else 0)
        if re.search(r"(^|\n|\d\.\s*|[A-Z]\.\s*)$", t[max(0, i - 8):i]) and re.match(r"[^\n.]{0,40}[:.]", t[m.start():m.start() + 60]):
            score += 2                                                        # a heading: "15. Preparations:"
        cand.append((score, i, a, b))
    out = []
    for score, i, a, b in sorted(cand, key=lambda x: (-x[0], x[1])):
        if len(out) >= n: break
        if any(abs(i - o[0]) < 400 for o in out): continue
        page = t.count("\f", 0, i) + 1
        snip = re.sub(r"\s+", " ", t[a:b].replace("\f", " ")).strip()
        out.append((i, page, ("…" if a else "") + snip + "…"))
    return [(p, s) for i, p, s in out]          # best first

def update_clauses(meta, dry=False):
    con = load("contracts.json", {"d": {}}).get("d", {})
    picks = []                                   # newest contract per employee group in each district
    for g, c in con.items():
        best = {}
        for d in c.get("docs", []):
            if d.get("k") != "cba" or d.get("gone") or not d.get("txt") or not d.get("h"): continue
            u = d.get("unit") or "Other"
            if u not in best or rank(d) > rank(best[u]): best[u] = d
        picks += [(g, d) for d in best.values()]
    texts = {}
    out = {tid: {} for tid, *_ in TOPICS}
    rxs = [(tid, re.compile(p, re.I), re.compile(pr, re.I)) for tid, lab, p, pr in TOPICS]
    for g, d in picks:
        t = texts.get(d["h"]) or _text(d["h"])
        if not t: continue
        y = d.get("y") or [None, None]
        for tid, rx, pr in rxs:
            for page, snip in _best(t, rx, pr):
                out[tid].setdefault(g, []).append([d.get("unit") or "", y[0], y[1], page, snip[:520], d["u"]])
    (DATA / "clauses").mkdir(exist_ok=True)
    made = dt.date.today().isoformat()
    sizes = []
    if not dry:
        for tid, lab, *_ in TOPICS:
            save(f"clauses/{tid}.json", {"id": tid, "t": lab, "made": made, "d": out[tid]})
            sizes.append(len(out[tid]))
        save("clauses/index.json", {"made": made, "n": len(picks),
                                    "topics": [[tid, lab, len(out[tid])] for tid, lab, *_ in TOPICS]})
    meta["clauses"] = made
    return [f"Contract language library: {len(picks)} contracts, {len(TOPICS)} topics"]
