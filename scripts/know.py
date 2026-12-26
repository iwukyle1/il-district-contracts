"""Plain-language contract summaries ("Know your contract"): for every posted contract, one short fact per topic
(sick days, personal days, prep time, grievance deadlines ...) with the page it comes from.
Built from the clause library in data/clauses/*.json; writes data/know/<district>.json. Rebuilt with the clauses job."""
import json, re
from pathlib import Path
DATA = Path(__file__).resolve().parent.parent / "data"
W = {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"eleven":11,"twelve":12,
     "thirteen":13,"fourteen":14,"fifteen":15,"sixteen":16,"seventeen":17,"eighteen":18,"nineteen":19,"twenty":20,"thirty":30,
     "forty":40,"forty-five":45,"fifty":50,"sixty":60,"ninety":90}
_WORDS = "|".join(sorted(W, key=len, reverse=True))
# a number as contracts write it: "15", "fifteen", "twenty-one", "fifteen (15)", "three hundred fifty-five (355)"
_NW = r"(?:" + _WORDS + r"|hundred|and)"
NUM = r"(\d{1,3}(?:\s*\(\d{1,3}\))?|(?<![a-z])" + _NW + r"(?:[- ]" + _NW + r"){0,4}\s*\(\d{1,3}\)|(?:" + _WORDS + r")(?:-(?:one|two|three|four|five|six|seven|eight|nine))?)(?!\s*\(\d)"
def n(x):
    x = x.lower().strip(); m = re.search(r"\((\d{1,3})\)", x)
    if m: return int(m.group(1))
    if x.isdigit(): return int(x)
    parts = re.split(r"[- ]", x); v = [W.get(p) for p in parts]
    return sum(v) if v and all(v) else None
def clean(t): return re.sub(r"\s+", " ", t or "").strip(" …")
def sentence(t, kw):
    ss = re.split(r"(?<=[.;])\s+", clean(t))
    c = [s for s in ss if re.search(kw, s, re.I) and 40 < len(s) < 260 and re.search(r"shall|will|\d|entitled|may", s, re.I) and not re.search(r"iVisions|portal|software", s, re.I)]
    return min(c, key=len) if c else ""
RULES = {
 "sick": (r"sick", [(r"(?:accrue|be\s*credited\s*with|credited\s*with|allowed\s*up\s*to|be\s*allowed|be\s*entitled\s*to|entitled\s*to|be\s*granted|granted|receive)\s*" + NUM + r"\s*(?:\w+\s){0,3}?(?:sick\s*(?:leave\s*)?)?days?(?:\s*of\s*(?:paid\s*)?sick\s*leave)?(?:\s*(?:at|with|without)\s*(?:full\s*)?(?:pay|loss\s*of\s*pay))?\s*(?:per|each|a|every|in\s*each)\s*(?:school\s*|fiscal\s*|work\s*|contract\s*)?(?:year|term)", lambda m: f"{n(m.group(1))} sick days a year"),
          (r"sick\s*leave\s*of\s*" + NUM + r"\s*days?\s*(?:per|each|a|every)\s*(?:school\s*|fiscal\s*)?year", lambda m: f"{n(m.group(1))} sick days a year"),
          (r"(?:shall|will)\s*(?:receive|be\s*granted|earn)\s*" + NUM + r"\s*days?\s*(?:each|per|a|every)\s*(?:school\s*|fiscal\s*)?year", lambda m: f"{n(m.group(1))} sick days a year"),
          (r"annual\s*sick\s*leave[\s\S]{0,200}?less\s*than\s*\d+\s+(\d{1,2})\b[\s\S]{0,120}?(?:and\s*more|or\s*more|and\s*over)\s+(\d{1,2})\b", lambda m: f"{m.group(1)} to {m.group(2)} sick days a year, depending on days already saved" if 5 <= int(m.group(1)) < int(m.group(2)) <= 30 else ""),
          (NUM + r"\s*(?:\w+\s){0,2}days?\s*(?:of\s*)?(?:paid\s*)?sick", lambda m: f"{n(m.group(1))} sick days a year"),
          (NUM + r"\s*(?:paid\s*)?sick\s*(?:leave\s*)?days", lambda m: f"{n(m.group(1))} sick days a year"),
          (r"accumulat\w*\s*(?:up\s*)?to\s*[a-z\- ]{3,40}\((\d{2,3})\)\s*(?:sick\s*)?days", lambda m: f"sick leave builds up to {m.group(1)} days"),
          (r"accumulat\w*\s*(?:up\s*)?to\s*" + NUM + r"\s*days", lambda m: f"sick leave builds up to {n(m.group(1))} days"),
          (r"unlimited accumulation", lambda m: "sick leave builds up without limit")]),
 "personal": (r"personal", [(r"(?:use|utilize)\s*(?:up\s*to\s*)?" + NUM + r"\s*(?:\w+\s){0,4}?(?:paid\s*)?sick\s*(?:leave\s*)?days?[^.]{0,80}?personal", lambda m: f"up to {n(m.group(1))} of the sick days may be used as personal days" if 1 <= (n(m.group(1)) or 0) <= 5 else ""),
          (r"(?:not\s*more\s*than|up\s*to)\s*" + NUM + r"\s*(?:\w+\s){0,3}?days?[^.]{0,80}?personal\s*business", lambda m: f"{n(m.group(1))} personal days a year"),
          (r"eligible\s*for\s*" + NUM + r"\s*days?\s*(?:of\s*)?personal", lambda m: f"{n(m.group(1))} personal days a year"),
          (r"(?:allocated|granted|entitled\s*to|receive|allowed)\s*(?:up\s*to\s*)?" + NUM + r"\s*(?:\w+\s){0,3}?(?:emergency\s*/\s*)?(?:personal|business)\s*(?:business\s*)?(?:leave\s*)?(?:/\s*emergency\s*)?days?", lambda m: f"{n(m.group(1))} personal days a year"),
          (NUM + r"\s*(?:paid\s*)?days?\s*(?:per|each|a)\s*(?:school\s*)?year\s*for\s*personal", lambda m: f"{n(m.group(1))} personal days a year"),
          (r"use\s*(?:one|1|a)\s*(?:\(1\)\s*)?sick\s*(?:leave\s*)?day\s*as\s*a\s*third\s*personal", lambda m: "2 personal days a year (a third can come from sick leave with approval)"),
          (NUM + r"\s*(?:\w+\s){0,2}days?\s*of\s*(?:paid\s*)?personal", lambda m: f"{n(m.group(1))} personal days a year"),(NUM + r"\s*(?:\w+\s){0,2}personal\s*(?:business\s*)?(?:leave\s*)?days?", lambda m: f"{n(m.group(1))} personal days a year"),
          (r"personal\s*(?:business\s*)?(?:leave\s*)?days?.{0,40}?" + NUM + r"\s*days", lambda m: f"{n(m.group(1))} personal days a year")]),
 "bereave": (r"bereave|death|funeral", [(NUM + r"\s*(?:\w+\s){0,3}(?:work\s*)?days?.{0,60}(?:bereave|death|funeral)", lambda m: f"up to {n(m.group(1))} days of bereavement leave"),
          (r"(?:bereave\w*|funeral)\s*leave.{0,80}?" + NUM + r"\s*(?:\w+\s){0,2}days", lambda m: f"up to {n(m.group(1))} days of bereavement leave")]),
 "prep": (r"plan|prep", [(r"(\d{2,3})\s*(?:\(\d+\)\s*)?minutes?\s*(?:of\s*)?(?:\w+\s*){0,3}?(?:plan\w*|prep\w*)[^.]{0,60}?(?:per|each|a|every)\s*(day|week)", lambda m: f"{m.group(1)} minutes of planning time a {m.group(2).lower()}"),
          (r"(\d{2,3})\s*(?:\(\d+\)\s*)?minutes?\s*(daily|weekly|per\s*day|per\s*week|each\s*day|each\s*week|a\s*day|a\s*week)[^.]{0,40}?(?:plan\w*|prep\w*)", lambda m: f"{m.group(1)} minutes of planning time a {'week' if 'week' in m.group(2).lower() else 'day'}"),
          (r"(?:plan\w*|prep\w*)\s*(?:time|period)s?[^.]{0,80}?(\d{2,3})\s*minutes?\s*(?:per|each|a|every)\s*(day|week)", lambda m: f"{m.group(1)} minutes of planning time a {m.group(2).lower()}")]),
 "day": (r"work\s*day|workday|day\s*shall", [(r"(?:work\s*day|workday|teacher\s*day|day)\s*(?:\w+\s){0,4}(?:of|be|is)\s*(?:\w+\s){0,2}" + NUM + r"\s*hours?(?:,?\s*(?:and\s*)?" + NUM + r"\s*minutes)?", lambda m: f"{n(m.group(1))} hours{' ' + str(n(m.group(2))) + ' minutes' if m.group(2) else ''} workday" if 5 <= (n(m.group(1)) or 0) <= 9 else "")]),
 "class": (r"class|caseload|students", [(r"(?:not\s*exceed|maximum\s*of|no\s*more\s*than|cap\s*of)\s*(\d{2})\s*students", lambda m: f"class size limit of {m.group(1)} students")]),
 "grievance": (r"grievance", [(r"(?:fil\w*|submit\w*|present\w*|initiat\w*|rais\w*|reduc\w*\s*to\s*writing)[^.]{0,80}?within\s*" + NUM + r"\s*(calendar|working|school|business|work)?\s*days", lambda m: f"file within {n(m.group(1))} {(m.group(2)+' ') if m.group(2) else ''}days")]),
 "parental": (r"parent|matern|patern|child", [(NUM + r"\s*(?:\w+\s){0,2}weeks?.{0,60}(?:paid|leave)", lambda m: f"{n(m.group(1))} weeks of parental leave"),
          (NUM + r"\s*(?:\w+\s){0,2}days?.{0,40}(?:paternity|parental|adoption)", lambda m: f"{n(m.group(1))} days of parental leave")]),
 "insurance": (r"insur|premium", [(r"(?:board|district)\s*(?:shall\s*|will\s*)?(?:pay|contribute)s?\s*(?:up\s*to\s*)?(\d{2,3})\s*(?:%|percent)\s*(?:\(\d+%\)\s*)?of\s*(?:the\s*)?(?:cost\s*of\s*|premium\s*for\s*)?(?:single|individual|employee[- ]only)", lambda m: f"board pays {m.group(1)}% of single coverage"),
          (r"(?:board|district)\s*(?:shall\s*|will\s*)?(?:pay|contribute)s?\s*(?:up\s*to\s*)?(\d{2,3})\s*(?:%|percent)\s*(?:\(\d+%\)\s*)?of\s*(?:the\s*)?(?:cost\s*of\s*|premium\s*for\s*)?(?:family|dependent)", lambda m: f"board pays {m.group(1)}% of family coverage")]),
 "tuition": (r"tuition|credit\s*hour|reimburs", [(r"\$\s?([\d,]{2,6})(?:\.\d\d)?\s*(?:per|a)\s*(credit\s*hour|semester\s*hour|hour|course|year)", lambda m: f"tuition reimbursement of ${m.group(1)} per {m.group(2)}")]),
 "coverage": (r"cover|sub", [(r"\$\s?([\d.]{2,6})\s*(?:per|an|a)\s*(period|class|hour|day)", lambda m: f"${m.group(1)} per {m.group(2)} for covering a class")]),
 "longevity": (r"longevity", [(r"\$\s?([\d,]{3,6})", lambda m: f"longevity pay of ${m.group(1)}")]),
 "bank": (r"bank", [(r"(?:donate|contribute)\s*(?:up\s*to\s*|at\s*least\s*)?" + NUM + r"\s*(?:\w+\s){0,2}?(?:sick\s*)?days?", lambda m: f"sick bank: members give {n(m.group(1))} day{'' if n(m.group(1)) == 1 else 's'} to the bank")]),
 "rif": (r"reduction|layoff|honorable|recall", []),
 "eval": (r"evaluat", []), "discipline": (r"disciplin|just cause", []), "seniority": (r"seniority", []), "transfer": (r"transfer|vacanc", []),
 "union": (r"dues|union|association", []), "raises": (r"increase|raise|%", []), "stipend": (r"stipend|extra\s*duty", []), "retire": (r"retire", []),
 "overtime": (r"overtime", []), "safety": (r"safety|assault", []),
}
TOPIC_NAMES = {}
# The sentence a number comes from must be about the topic: "such leave shall accumulate to four days" in a
# personal-leave paragraph is not a sick-leave cap. (must match, must not match unless the "must" word is there)
GUARD = {"sick": (r"sick", r"personal|business|vacation|bereave"), "personal": (r"personal|business", None),
         "bereave": (r"bereave|death|funeral", None)}
def sick_years(t):
    """Every yearly sick-day grant in a passage ("sixteen (16) sick leave days each year", "21 days of sick leave per year")."""
    out = []
    t = re.sub(r"\b[a-z]+(?:[- ][a-z]+){0,3}\s*\((\d{1,3})\)", r"\1", t, flags=re.I)   # "twenty-one (21)" -> "21"
    for rx in (NUM + r"\s*(?:paid\s*)?sick\s*(?:leave\s*)?days?\s*(?:each|per|a|every)\s*(?:school\s*|fiscal\s*|work\s*|contract\s*)?(?:year|term)",
               NUM + r"\s*(?:\w+\s){0,2}days?\s*(?:of\s*)?(?:paid\s*)?sick\s*leave\s*(?:each|per|a|every)\s*(?:school\s*|fiscal\s*|work\s*|contract\s*)?(?:year|term)",
               r"(?<=receive\s)" + NUM + r"\s*days?\s*(?:each|per|a|every)\s*(?:school\s*|fiscal\s*)?year"):
        for m in re.finditer(rx, t, re.I):
            pre = t[max(0, m.start()-70):m.start()]
            if re.search(r"limited\s*to|accumulat|maximum|up\s*to|exceed|beyond|more\s*than|consecutive|used?\b|excess|in\s*lieu|convert|retire|part[- ]time|job\s*share", pre, re.I): continue
            x = n(m.group(1))
            if x: out.append(x)
    return out
TIER_ROW = re.compile(r"(\d{1,3}\s*(?:-|–|to)\s*\d{1,3}|less\s*than\s*\d{1,3}|\d{1,3}\s*(?:\+|or\s*more|and\s*more|and\s*over|days\s*or\s*less|or\s*less))\s*(?:days?\s*|years?\s*)?[:=–-]?\s*(\d{1,2})(?:\s*days)?\b", re.I)
def tier_table(t):
    """A sick-leave chart flattened into text: pairs of (days saved or years) and days granted."""
    best = None
    for m in re.finditer(r"sick", t, re.I):
        w = t[max(0, m.start() - 450):m.start() + 700]
        rows = [(a, int(b)) for a, b in TIER_ROW.findall(w) if 5 <= int(b) <= 30]
        if len(rows) >= 2 and rows[0][1] >= 8 and re.search(r"accumulat|years?|service|experience", w, re.I) and re.search(r"granted|entitled|receive|allocat|schedule|chart|per\s*(?:school\s*)?year|annual", w, re.I):
            vals = [b for _, b in rows]
            if vals == sorted(vals) and vals[-1] > vals[0]:
                by = "years of service" if re.search(r"years?|service|experience", w[:400], re.I) and not re.search(r"accumulat", w[:300], re.I) else "days already saved"
                best = (f"{vals[0]} to {vals[-1]} sick days a year, depending on {by}", w[:500]); break
    return best

# Last resort for the yearly grant, sentence by sentence: "Each teacher shall be entitled to three (3) full days or six
# (6) half days per year for personal business", "sick leave in the amount of fourteen (14) days at full pay in each
# school term", "12 days for each year of this agreement". Strict guards keep caps, notice rules and payouts out.
GEN_TOPIC = {"sick": (r"sick", 5, 30, "sick days a year"), "personal": (r"personal|business|emergency", 1, 6, "personal days a year")}
GEN_BAD = re.compile(r"pool|immediate\s*family|family\s*illness|accumulat|maximum|exceed|more\s*than|beyond|carr(?:y|ied)|roll|consecutive|notice|advance|prior|"
                     r"\blast\b|within|birth|adopt|foster|bereave|death|funeral|FMLA|retire|convert|\bsell|payment|\$|bank|donat|"
                     r"half\s*days?|reduced|semester|probation|part[- ]time|vacation|holiday|jury|workers|after\s*(?:the\s*)?\w+\s*years?", re.I)
def generic(topic, t):
    kw, lo, hi, label = GEN_TOPIC[topic]
    for sent in re.split(r"(?<=[.;])\s+", t):
        if not re.search(kw, sent, re.I): continue
        yearly = re.search(r"year|term|annual", sent, re.I)
        if topic == "personal" and re.search(r"sick\s*(?:leave\s*)?days?\s*(?:may|shall|can)", sent, re.I) and not re.search(r"personal\s*(?:business\s*)?(?:leave\s*)?days", sent, re.I): continue
        for m in re.finditer(NUM + r"\s*(?:full\s*|paid\s*|working\s*|work\s*|school\s*)*(?:" + (r"personal\s*|business\s*|emergency\s*|leave\s*|/\s*)*" if topic == "personal" else r"sick\s*(?:leave\s*)?)?") + r"days?\b", sent, re.I):
            v = n(m.group(1))
            if v is None or not lo <= v <= hi: continue
            pre = sent[max(0, m.start() - 60):m.start()]; post = sent[m.end():m.end() + 90]
            if GEN_BAD.search(pre) or re.search(r"\d\s*\.\s*$", pre): continue
            if not (topic == "personal" and re.match(r"\s*(?:of\s*)?(?:paid\s*)?(?:leave\s*)?for\s*(?:the\s*purpose\s*of\s*)?personal", post, re.I)) and not re.search(r"(?:per|each|a|every|for\s*each|in\s*each|in\s*any\s*one)\s*(?:\(\d\)\s*)?(?:school\s*|fiscal\s*|work\s*|contract\s*|calendar\s*)?(?:year|term)|annual|of\s*this\s*agreement", post + " " + pre, re.I): continue
            if topic == "sick" and not re.search(r"sick", pre + m.group(0) + post, re.I): continue
            if topic == "personal" and (not re.search(r"personal", pre + m.group(0) + post, re.I) or re.search(r"union|released|association", sent, re.I)): continue
            return re.sub(r"^1 (\w+ )?days", r"1 \1day", f"{v} {label}"), sent[:240]
    return None

TIME = r"(\d{1,2})(?::(\d{2}))?\s*(a\.?\s*m\.?|p\.?\s*m\.?)?"
def workday_times(t):
    """'7:30 a.m. to 3:15 p.m.' in a sentence about the workday -> start, end and length."""
    t = re.sub(r"\b([apAP])\.\s?[mM]\.?", r"\1m", t)
    for sent in re.split(r"(?<=[.;])\s+", t):
        if not re.search(r"work\s*day|workday|teacher\s*day|day\s*(?:shall|will)|report|hours\s*of\s*work|duty|work\s*hours|shift", sent, re.I): continue
        if re.search(r"student|bell|institute|early\s*(?:dismissal|release)|half|summer|conference|in-?service|late\s*start|overtime|part[- ]time|example|vacation|thanksgiving|winter|spring", sent, re.I): continue
        for m in re.finditer(TIME + r"\s*(?:to|until|through|-|–)\s*" + TIME, sent, re.I):
            h1, m1, a1, h2, m2, a2 = m.groups()
            if not (m1 or a1) or not (m2 or a2): continue
            h1, h2 = int(h1), int(h2); m1, m2 = int(m1 or 0), int(m2 or 0)
            if h1 > 12 or h2 > 12: continue
            if a1 and a1[0].lower() == "p" and h1 != 12: h1 += 12
            if (a2 and a2[0].lower() == "p" and h2 != 12) or (not a2 and h2 < h1): h2 += 12
            mins = (h2 * 60 + m2) - (h1 * 60 + m1)
            if not 330 <= mins <= 600: continue
            fmt = lambda h, mm: f"{(h - 1) % 12 + 1}:{mm:02d} {'a.m.' if h < 12 else 'p.m.'}"
            return f"{fmt(h1, m1)} to {fmt(h2, m2)} ({mins // 60} hours{f' {mins % 60} minutes' if mins % 60 else ''})", sent[:240]
    return None
def prep_generic(t):
    for sent in re.split(r"(?<=[.;])\s+", t):
        if not re.search(r"plan\w*|prep\w*", sent, re.I) or re.search(r"lunch|duty[- ]free|substitut|cover|in\s*lieu|\bpay\b|stipend|IEP|meeting", sent, re.I): continue
        m = re.search(r"(\d{2,3})\s*(?:\(\d+\)\s*)?(?:consecutive\s*|uninterrupted\s*|continuous\s*)*minutes?[^.]{0,80}?(?:per|each|a|every)\s*(day|week)", sent, re.I) or \
            re.search(r"(?:per|each|a|every)\s*(day|week)[^.]{0,60}?(\d{2,3})\s*minutes", sent, re.I)
        if not m: continue
        a, b = (m.group(1), m.group(2)) if m.group(1).isdigit() else (m.group(2), m.group(1))
        v, per = int(a), b.lower()
        if (per == "day" and 20 <= v <= 150) or (per == "week" and 60 <= v <= 700):
            return f"{v} minutes of planning time a {per}", sent[:240]
    return None

def fact(topic, text):
    kw, pats = RULES.get(topic, (r".", []))
    t = clean(text); need, avoid = GUARD.get(topic, (None, None))
    if topic == "sick":
        tt = tier_table(t)
        if tt: return tt
    if topic == "day":
        w = workday_times(t)
        if w: return w
    for rx, f in pats:
        for m in re.finditer(rx, t, re.I):
            try:
                out = f(m)
                if not out or "None" in out: continue
                a = max(t.rfind(". ", 0, m.start()), t.rfind("; ", 0, m.start())); b = t.find(". ", m.end())
                sent = t[a+2 if a >= 0 else 0: b+1 if b >= 0 else len(t)]
                if topic == "sick" and out.endswith("sick days a year"):   # a yearly allowance is 5-30 days, not a cap or a count of days used
                    v = int(re.match(r"\d+", out).group()); pre = t[max(0, m.start()-70):m.start()]
                    if not 5 <= v <= 30 or re.search(r"\d\.\s*$", pre) or re.search(r"limited\s*to|accumulat|maximum|up\s*to|exceed|beyond|more\s*than|after|first|consecutive|absen|used?\b|excess|over\b|in\s*lieu|convert|retire", pre, re.I): continue
                    vals = sorted({x for x in sick_years(t) if 5 <= x <= 30} | {v})
                    if len(vals) > 1: out = f"{vals[0]} to {vals[-1]} sick days a year, depending on the job, tenure or years of service"
                if topic in ("personal", "sick") and re.search(r"\d\s*\.\s*$", t[max(0, m.start()-6):m.start()]): continue   # "6.5 Personal Days" is a section number
                if topic == "personal" and out.endswith("personal days a year"):   # a yearly allowance, not a carry-over, cap on use or notice rule
                    v = int(re.match(r"\d+", out).group())
                    st = max(t.rfind(". ", 0, m.start()), t.rfind("; ", 0, m.start())); pre = t[st+1 if st >= 0 else 0:m.start()] + " " + m.group(0)
                    pre = re.sub(r"not\s*more\s*than", " ", pre, flags=re.I)
                    pre = re.sub(r"(?:out\s*of|from|deducted\s*from|charged\s*(?:to|against))\s*(?:their\s*|the\s*)?(?:accumulated\s*)?sick\s*leave", " ", pre, flags=re.I)
                    post = t[m.end():m.end()+40]
                    if not 1 <= v <= 6 or re.search(r"unused|carr(?:y|ied)|accumulat|exceed|beyond|convert|credited\s*to|in\s*excess|more\s*than|consecutive|roll", pre, re.I): continue
                    if re.search(r"notice|consecutive|or\s*more|advance|prior", m.group(0) + post, re.I): continue
                    chk = pre + post
                    if re.search(r"\bonly\b|restrict|conjunction|additional|discretionary|both|exhaust|newly|less\s*than", chk, re.I): continue
                    if v == 1 and re.search(r"part[- ]time|probation|non-?tenured|first|carry|over\b", chk, re.I): continue
                    if re.search(r"maximum|up\s*to", pre, re.I) and not re.search(r"per\s*(?:school\s*|fiscal\s*|work\s*)?(?:year|term)|annual|each\s*(?:school\s*)?year", post, re.I): continue
                if topic in ("bereave", "prep", "grievance", "parental"):
                    st = max(t.rfind(". ", 0, m.start()), t.rfind("; ", 0, m.start())); pre = t[st+1 if st >= 0 else 0:m.start()]
                    v = int((re.search(r"\d+", out) or re.search(r"0", "0")).group())
                    if topic == "bereave" and (not 1 <= v <= 10 or re.search(r"additional|accumulat|beyond|deduct|exceed|sick\s*leave\s*days?\s*$", pre + m.group(0), re.I)): continue
                    if topic == "bereave" and (not re.search(r"bereave|funeral|death", sent, re.I) or re.search(r"advance|notice|absence\s*of|mental|behavioral|consecutive", sent, re.I)): continue
                    if topic == "parental" and "weeks" in out and v < 2: continue
                    if topic == "bereave" and re.search(r"unpaid|bereavement\s*leave\s*act|aunt|uncle|niece|nephew|cousin|friend|co-?worker|not\s*(?:part\s*of\s*|in\s*)?the\s*immediate|other\s*relative|non-?immediate", sent, re.I): continue
                    if topic == "parental" and not re.search(r"parent|matern|patern|birth|adopt|child", pre + m.group(0) + t[m.end():m.end()+60], re.I): continue
                    if topic == "prep" and (v < 20 or ("a day" in out and v > 150) or ("a week" in out and v > 700) or re.search(r"lunch|duty[- ]free|substitut|cover|in\s*lieu|pay", sent, re.I)): continue
                    if topic == "grievance" and (not re.search(r"grievan", sent, re.I) or re.search(r"arbitrat|step\s*(?:2|3|4|ii|iii|iv|two|three|four)|response|decision|appeal|answer|meet|inform|hearing|reply|notif", sent, re.I)): continue
                    if topic == "parental" and (not re.search(r"\bpaid\b|with\s*pay|full\s*pay", sent, re.I) or re.search(r"FMLA|family\s*(?:and\s*)?medical|unpaid|without\s*pay|sick\s*leave|disabilit|extend|return|beyond", sent, re.I)): continue
                if topic == "bank" and not 1 <= int(re.search(r"\d+", out).group()) <= 5: continue
                if topic == "day" and re.search(r"professional|institute|in-?service|early\s*(?:dismissal|release)|half|improvement|collaborat|summer|student\s*day|bell", sent, re.I): continue
                if topic == "insurance" and re.search(r"dental|vision|life\s*insurance|disability", sent, re.I): continue
                if topic == "longevity" and (int(re.sub(r"\D", "", out) or 0) > 5000 or not re.search(r"longevity", sent, re.I)): continue
                big = topic == "sick" and "builds up" in out and max([int(x) for x in re.findall(r"\d+", out)] or [0]) >= 30   # personal-leave caps are never this large
                if need and not big and not re.search(need, sent, re.I): continue
                if avoid and not big and re.search(avoid, sent, re.I) and not re.search(r"sick\s*(leave|days?)", sent, re.I): continue
                out = re.sub(r"\b1 (day|week|personal day|sick day|minute)s\b", r"1 \1", out)
                return out, sent[:240]
            except Exception: pass
    if topic in GEN_TOPIC:
        g = generic(topic, t)
        if g: return g
    if topic == "prep":
        g = prep_generic(t)
        if g: return g
    return "", ""
# Leave that depends on days saved, years of service, tenure or job (a table or "after 10 years ..." wording):
# keep the contract's own words so the flyer can print them under the summary.
TIER_TOPICS = {"sick", "personal", "bereave", "bank", "parental"}
TIER_RX = re.compile(r"less\s*than\s*\d+|\b\d+\s*(?:or|and)\s*(?:more|over|above)\b|\b\d+\s*-\s*\d+\s*(?:years|yrs|days)?\b(?!\.)|years?\s*of\s*(?:service|experience|employment)|"
                     r"\bnon-?tenured|\btenured|month\s*employees?|(?:after|beginning\s*with|upon\s*completion\s*of|more\s*than)\s*(?:the\s*)?\w+(?:\s*\(\d+\))?\s*(?:full\s*)?(?:consecutive\s*)?years|extended\s*family", re.I)
def tiers(topic, txt, q, f):
    if topic not in TIER_TOPICS: return ""
    t = clean(txt); i = t.find(q[:60]) if q else -1
    if i < 0: i = max(0, t.lower().find(topic[:4]))
    w = t[i:i + 520]
    hits = {h.lower() for h in TIER_RX.findall(w)}
    if not f or not (re.search(r"\d+ to \d+", f) or len(hits) >= 2): return ""
    j = max(w.rfind(". ", 0, 520), 280)            # end on a sentence
    return w[:j + 1].strip()

def _full_text(h):
    import gzip
    p = DATA / "text" / f"{h[:16]}.txt.gz"
    if not p.exists(): return ""
    raw = p.read_bytes()
    try: return gzip.decompress(raw).decode("utf-8", "replace")
    except OSError: return raw.decode("utf-8", "replace")

def build():
    idx = json.loads((DATA / "clauses" / "index.json").read_text())
    topics = [t[0] for t in idx["topics"]]
    for t in idx["topics"]: TOPIC_NAMES[t[0]] = t[1]
    per = {}
    for t in topics:
        try: c = json.loads((DATA / "clauses" / f"{t}.json").read_text())
        except Exception: continue
        for g, items in c.get("d", {}).items():
            for unit, a, b, pg, txt, url in items:
                key = (unit, a, b, url)
                rec = per.setdefault(g, {}).setdefault(key, {})
                if t in rec and rec[t][0]: continue
                f, fq = fact(t, txt); q = fq or sentence(txt, RULES.get(t, (t,))[0])
                if t not in rec or (f and not rec[t][0]): rec[t] = [f, pg, q[:240], tiers(t, txt, q, f)]
    # The clause library keeps only two short passages per topic, and the yearly grant is often elsewhere in the
    # leave article: when a line is still blank, search the whole contract for it.
    try:
        con = json.loads((DATA / "contracts.json").read_text())["d"]
        h_of = {d["u"]: d["h"] for v in con.values() for d in v.get("docs", []) if d.get("h")}
    except Exception: h_of = {}
    KW = {"sick": r"sick", "personal": r"personal|business\s*(?:leave|days?)|emergency\s*(?:leave|days?)", "bereave": r"bereave|funeral|death",
          "day": r"work\s*day|workday|teacher\s*day|hours\s*of\s*work|work\s*hours|report\s*(?:to|for)\s*work|shift", "prep": r"plan\w*\s*(?:time|period)|prep\w*\s*(?:time|period)",
          "bank": r"sick\s*(?:leave\s*)?bank|leave\s*bank|sick\s*day\s*pool|donat"}
    for g, cons in per.items():
        for (u, a, b, url), rec in cons.items():
            gaps = [t for t in KW if not (rec.get(t) and rec[t][0]) or (t == "sick" and rec[t][0].startswith("sick leave builds"))]
            if not gaps or url not in h_of: continue
            full = _full_text(h_of[url])
            if not full: continue
            pages = full.split("\f")
            for t in gaps:
                hit = None
                for i, pg_txt in enumerate(pages):
                    if re.search(r"\.{6,}|…{3,}", pg_txt) and len(re.findall(r"\.{6,}", pg_txt)) > 4: continue   # table of contents
                    c = clean(pg_txt)
                    for m in re.finditer(KW[t], c, re.I):
                        w = c[max(0, m.start() - 350):m.start() + 650]
                        f, fq = fact(t, w)
                        if f: hit = [f, i + 1, (fq or "")[:240], tiers(t, w, fq, f)]; break
                    if hit: break
                if not hit and t == "bank" and not re.search(r"sick\s*(?:leave\s*)?bank|leave\s*bank|day\s*pool|donat\w*\s*(?:sick|days?)", full, re.I):
                    hit = ["no sick leave bank found in this contract", "", "", ""]
                if hit:
                    if t == "sick" and rec.get(t) and rec[t][0].startswith("sick leave builds") and "builds" not in hit[0]:
                        hit[0] += "; " + rec[t][0].replace("sick leave builds", "builds")
                    rec[t] = hit
    import csv   # lines checked by hand win over what was read automatically
    mp = DATA / "know_manual.csv"
    if mp.exists():
        for r in csv.reader(l for l in mp.read_text().splitlines() if l.strip() and not l.startswith("#")):
            if len(r) < 6: continue
            g, url, t, f, pg, q = r[:6]
            hit = False
            for key, rec in per.get(g, {}).items():
                if key[3] == url: rec[t] = [f, int(pg) if pg.isdigit() else pg, q[:240], q]; hit = True
            if not hit:   # a contract the site can't read as text (a refused download): lines checked by hand only
                try: doc = next(d for d in con.get(g, {}).get("docs", []) if d.get("u") == url)
                except (StopIteration, NameError): doc = None
                if doc:
                    y = doc.get("y") or [None, None]
                    per.setdefault(g, {}).setdefault((doc.get("unit") or "Teachers", y[0], y[1], url), {})[t] = [f, int(pg) if pg.isdigit() else pg, q[:240], q]
    out_dir = DATA / "know"; out_dir.mkdir(exist_ok=True)
    for p in out_dir.glob("*.json"): p.unlink()
    for g, cons in per.items():
        rows = [[u, a, b, url, [[t, *v] for t, v in sorted(rec.items(), key=lambda x: topics.index(x[0]) if x[0] in topics else 99)]]
                for (u, a, b, url), rec in cons.items()]
        rows.sort(key=lambda r: -(r[2] or 0))
        (out_dir / f"{g}.json").write_text(json.dumps({"names": TOPIC_NAMES, "c": rows}, ensure_ascii=False, separators=(",", ":")))
    return [f"Know your contract: summaries for {len(per)} districts"]
def update_know(): return build()
if __name__ == "__main__": print(build())
