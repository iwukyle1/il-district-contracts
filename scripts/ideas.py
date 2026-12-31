"""Ideas to bargain for: what each district's contract is missing, with model language from other contracts.

Runs with every refresh, so it always follows the contracts currently posted:
  1. For each district, reads the text of every posted contract and side agreement (data/text/) and checks
     which of the IDEAS below it already covers.
  2. For each idea, finds the strongest current passages statewide (newer contracts and IFT/AFT locals first)
     to use as model language, with the page number and a link.
  3. Adds research links from data/ideas_research.csv (ids _bb and _cg are for the two sections), and the laws in data/ideas_law.csv (what Illinois law already requires) and the hand-picked outside models in data/ideas_models.csv (for example the EIU-UPI AI agreement).
     Add a row there to add a model; no code change needed.
Writes data/ideas.json:
  {"made", "ideas": [{"id","t","why","who","m": [[district, unit, start, end, page, passage, url, aff]],
                      "x": [[title, url, note]]}],
   "d": {district: [[unit, start, end, url, [missing ids], [[id, page], ...found]], ...]}}
No network use: it only reads files already in the repository.
"""
import clauses
import csv, datetime as dt, gzip, re

from common import DATA, load, log, save

# id, title, why it matters, who it is for (t = teachers, s = support staff, a = all),
# pattern that shows the contract already covers it, words that make a passage a stronger model
IDEAS = [
    ("ai", "Artificial intelligence protections",
     "AI tools are arriving in schools without rules. Model language keeps AI from replacing staff, from being "
     "used in evaluations or discipline, and from copying anyone's voice or likeness without consent, and it "
     "requires bargaining before new AI tools change the job.",
     "a", r"artificial intelligence|generative (AI|artificial)|\bGenAI\b|\bAI (tool|technolog|system|software|platform)",
     r"replace|evaluat|disciplin|consent|bargain|likeness|layoff|reduc"),
    ("tier2", "Help for Tier 2 pension members",
     "Staff hired since 2011 are in Tier 2: full pension at 67, a cap on pensionable pay and a smaller "
     "cost-of-living raise. Boards can add 403(b)/457 contributions or other supplements for them.",
     "a", r"tier[- ](2|II|two)\b[^.]{0,150}(TRS|IMRF|pension|retire|annuit|403|457|member|employee)|"
          r"(TRS|IMRF|pension|retirement system)[^.]{0,150}tier[- ](2|II|two)\b|(first )?(hired|contributed|employed) (on or )?after (january 1, )?2011",
     r"403|457|contribut|match|supplement|annuit"),
    ("match", "Board contribution to a 403(b) or 457 plan",
     "A board match on retirement savings helps everyone, and it matters most for Tier 2 members and support "
     "staff with small pensions.",
     "a", r"(403\s?\(?b\)?|457)[^.]{0,200}(match|board (shall|will) (contribute|deposit|pay)|employer contribut|"
          r"district (shall|will) (contribute|deposit|pay)|contribut\w* (by|from) the (board|district))",
     r"\$\s?\d|%|match"),
    ("paidpar", "Paid parental leave",
     "Federal leave is unpaid. Paid weeks for birth, adoption and foster placement keep new parents from "
     "draining sick days or taking unpaid time.",
     "a", r"(?<!un)paid (parental|maternity|paternity|family) leave|(parental|maternity|paternity|adoption|child ?rearing|"
          r"family) leave[^.]{0,220}(with (full )?pay|full (pay|salary)|without loss of (pay|salary)|paid for)",
     r"weeks?|days?|full (pay|salary)|adopt|foster"),
    ("loss", "Pregnancy loss and fertility leave",
     "Leave for miscarriage, stillbirth, failed adoption or fertility treatment, separate from sick days.",
     "a", r"pregnancy loss|miscarriage|stillbirth|fertility|reproductive (loss|health leave)|failed adoption",
     r"bereavement|paid|\d+\)? days|days? of"),
    ("subs", "Coverage for permanent substitutes",
     "Permanent, long-term and building substitutes do the same work as regular staff, often without the same pay, benefits or protections. "
     "Some Illinois unions have brought them into the bargaining unit, or have a separate contract for substitutes.",
     "a", r"(permanent|long[- ]term|regular|building|preferred|full[- ]time|daily|day[- ]to[- ]day)\s+(building\s+)?substitutes?[\s\S]{0,250}?"
          r"(bargaining unit|included|inclusive|recogni|member of the unit|covered by this agreement|represent)|"
          r"(bargaining unit|recogni\w+|shall include|includes?|inclusive of|consist\w* of)[\s\S]{0,500}?(permanent|long[- ]term|regular|building|preferred|full[- ]time)\s+(building\s+)?substitutes?|"
          r"substitute teachers? (employed|working) by the (board|district)[\s\S]{0,150}?(bargaining unit|recogni|represent)",
     r"unit|recogni|include|represent|pay|rate|benefit",
     r"exclud|not includ|shall not|except|other than"),
    ("bank", "Sick leave bank",
     "A union sick leave bank lets union members donate days to a fellow member facing a long illness after their own days run out. Keep it a benefit of union membership: only union members give to it and draw from it, and the union runs it.",
     "a", r"sick (leave )?bank|catastrophic (sick |illness )?(leave|bank)|leave (bank|donation)|donat\w* (of )?sick",
     r"donat|contribut|eligib|days"),
    ("wellness", "Mental health or wellness days",
     "Days that can be used for mental health without a doctor's note or a reason.",
     "a", r"mental health (day|leave)|personal wellness (day|leave)|wellness leave",
     r"days?|without|reason|personal|use"),
    ("loan", "Student loan help",
     "Help with Public Service Loan Forgiveness paperwork, or board payments toward student loans, help recruit "
     "and keep staff.",
     "a", r"student loan|public service loan|\bPSLF\b|loan forgiveness",
     r"\$\s?\d|certif|form|forgiv"),
    ("retireehealth", "Retiree health insurance help",
     "Board help with retiree health premiums (TRIP for teachers) until Medicare age.",
     "a", r"\bTRIP\b|retiree (health|insurance|medical)|(health|medical) insurance[^.]{0,80}retire|"
          r"retired (teachers|employees)[^.]{0,80}insurance",
     r"\$\s?\d|%|premium|until|medicare|65"),
    ("class", "Class size limits",
     "Firm limits, with extra pay or an aide when a class goes over, protect learning conditions.",
     "t", r"class[- ]size[^.]{0,200}(\d|maximum|exceed|limit|cap\b)|maximum (number )?of \d+ students|students per (class|section)|"
          r"\d+ students (per|in) (a |each )?(class|section)|(pupil|student) (instructional )?load",
     r"\d+ students|maximum|exceed|aide|compensat|not exceed"),
    ("caseload", "Special education caseload limits",
     "Caseload caps for special education teachers, social workers, psychologists and speech pathologists.",
     "t", r"case ?loads?[^.]{0,160}(\bcap|maximum|not (to )?exceed|limit|\d+ students|exceed)|(\bcap|maximum|limit)\w*[^.]{0,80}case ?load",
     r"capped|maximum|not (to )?exceed|\d+ students|compensat|overload"),
    ("coverage", "Pay for covering classes",
     "Pay when teachers lose planning time to cover another class.",
     "t", r"(class|period) coverage|cover(ing)? (a |another )?(class|teacher)|substitut\w* (for|in) (a |another )?(class|teacher)|in lieu of (a )?(preparation|planning)",
     r"\$\s?\d|rate|paid|compensat"),
    ("acadfree", "Academic freedom",
     "Protects teachers who teach the curriculum and discuss hard topics in good faith.",
     "t", r"academic freedom",
     r"controvers|curricul|discuss|material"),
    ("safety", "Staff safety and assault protections",
     "Steps after a staff member is hurt or threatened: paid assault leave, reporting, and the right to have a "
     "violent student removed.",
     "a", r"(assault|battery|threat)\w* (on|against|of|to) (a |an )?(teacher|employee|staff|member)|assault leave|"
          r"teacher'?s? (right|authority) to remove|workplace violence",
     r"leave|paid|report|remov|days"),
    ("heat", "Building temperature and air conditioning",
     "A plan for classrooms that are too hot or too cold, including early dismissal or room changes.",
     "a", r"air[- ]condition|heat index|room temperature|(temperature|heat)[^.]{0,60}(classroom|building|degrees)",
     r"degrees|\d+\s?°|dismiss|relocat|fan"),
    ("monitor", "Limits on cameras and electronic monitoring",
     "Rules on when video, audio, GPS or computer monitoring can be used against staff.",
     "a", r"(camera|video|audio|electronic|GPS)[^.]{0,40}(monitor|surveil|record)\w*[^.]{0,120}(disciplin|evaluat|employee)|"
          r"surveillance",
     r"disciplin|evaluat|notice|sole"),
    ("elearn", "E-learning and remote work days",
     "Rules and pay for e-learning days, remote instruction and work from home.",
     "a", r"e-?learning|remote (learning|instruction|work)|work(ing)? from home|virtual instruction",
     r"day|paid|hours|plan"),
    # ---- Bargaining for the common good: demands that improve schools and communities, not only pay and benefits ----
    ("community", "Community schools",
     "Community schools partner with families and local groups to bring health care, food, tutoring, adult classes and other services into the school, with a coordinator in each building and a say for parents and staff.",
     "a", r"community schools?\b[^.]{0,120}(model|initiative|coordinator|partner|services|strateg)|sustainable community school|full[- ]service community school",
     r"coordinator|partner|services|family|families|health"),
    ("support", "Counselors, nurses, social workers and psychologists for students",
     "Contract language that sets ratios or minimum numbers of counselors, nurses, social workers and psychologists, so students get help when they need it.",
     "a", r"(counselor|nurse|social worker|psychologist)s?[^.]{0,60}(ratio|for every \d|per \d+ students|in (each|every) (building|school))|full[- ]time (school )?(counselor|nurse|social worker|psychologist)s? (in|at|assigned to) (each|every)",
     r"ratio|every|each|per|\d"),
    ("immig", "Protecting immigrant students and families",
     "Rules for how the school responds if immigration agents come to a school, protection of student and family information, and support for students whose families are affected.",
     "a", r"immigration (agent|enforcement|officer|authorit)|undocumented (student|famil|immigrant)|sanctuary|immigrant (students|families|communit)",
     r"agent|enforcement|warrant|student|famil|protect"),
    ("restore", "Restorative practices and fair student discipline",
     "Training and staff time for restorative practices, so student discipline keeps kids in school and builds relationships instead of relying on suspensions.",
     "a", r"restorative (justice|practices?|approach|circles?)|social[- ]emotional learning",
     r"training|staff|time|student"),
    ("healthy", "Healthy school buildings",
     "Testing and repair for lead in water, mold, asbestos and poor air quality, with results shared with staff and families.",
     "a", r"\blead\b[^.]{0,40}(water|paint|pipe)|\bmold\b|asbestos|air quality|ventilation",
     r"test|inspect|remed|repair|notif|report"),
    ("library", "School librarians and libraries",
     "A certified librarian and an open library in every school.",
     "a", r"(certified|licensed|full[- ]time) (school )?librarians?|librarians? (in|at|for|assigned to) (each|every)|library (shall|will) (be|remain) (open|staffed)",
     r"each|every|staff|open"),
    ("bilingual", "Bilingual education and English learner support",
     "Enough bilingual and English learner teachers and aides, and time and pay for the extra work of serving English learners and their families.",
     "a", r"bilingual (stipend|endorsement|pay|differential)|(bilingual|ESL|ELL|EL|english learner) (teacher )?(caseload|class size|stipend)|(translat|interpret)\w*[^.]{0,60}(stipend|\$\s?\d|per hour|additional (pay|compensation))|dual language",
     r"stipend|teacher|staff|aide|ratio|famil"),
    ("testing", "Less standardized testing, more teaching time",
     "Limits on the time spent on standardized and local testing, and a voice for teachers in choosing assessments.",
     "t", r"(standardized|local|district|benchmark|state) (test|assessment)s?[^.]{0,150}(limit|reduc|shall not exceed|committee|input|not (be )?used)|(test|assessment) (committee|calendar)",
     r"limit|reduc|minutes|committee|input"),
    ("climate", "Green schools and extreme heat",
     "Plans for climate-safe buildings — energy efficiency, solar, shade and cooling — and for extreme weather days.",
     "a", r"climate change|climate[- ]resilien|solar (panel|energy|array)|energy efficien|green schools?\b",
     r"plan|committee|building|energy"),
    ("families", "Support for students’ basic needs",
     "Help for students facing homelessness, hunger or other hardship — food pantries, clothing, transportation and staff time to connect families with services.",
     "a", r"food pantr|food insecur|basic needs|clothing closet|wrap[- ]?around services|students? (experiencing|facing) homelessness",
     r"student|famil|staff|services"),
]
COMMON_GOOD = {"class", "caseload", "heat", "community", "support", "immig", "restore", "healthy", "library", "bilingual", "testing", "climate", "families"}
CAP = 4                               # model passages kept per idea
TEACH = re.compile(r"teach|certif|licensed|faculty", re.I)
SUPPORT = {"Substitutes", "Support staff", "Custodial & maintenance", "Secretarial & clerical", "Paraprofessionals",
           "Transportation", "Food service", "Safety and security"}
MIN = 5                               # weakest passage still shown as a model

def _text(h):
    p = DATA / "text" / f"{h[:16]}.txt.gz"
    if not p.exists(): return None
    raw = p.read_bytes()
    try: return gzip.decompress(raw).decode("utf-8", "replace")
    except OSError: return raw.decode("utf-8", "replace")

def _toc(ctx):
    return bool(re.search(r"\.{4,}|(\s\d+\s+){4,}|_{6,}", ctx)) or len(re.findall(r"\b\d+\.\d+\s+[A-Z]", ctx)) >= 3 \
        or len(re.findall(r"\b(SECTION|ARTICLE|Section|Article)\s+[\dIVX]+[-.\d]*\.?\s", ctx)) >= 3

ZONED = {"subs"}
BAD = {"library": re.compile(r"recogni|exclusive (and sole )?(bargaining|negotiating)|bargaining (unit|agent|representative)|negotiating agent|unit shall (include|consist)", re.I)}   # a librarian named in the recognition clause is not library staffing                      # ideas judged only inside the contract's recognition (who is covered) article
def _zones(t):
    return [(max(0, m.start() - 600), m.start() + 2500) for m in re.finditer(r"recognition\b", t, re.I)]

def _find(t, rx, pref, neg=None, zones=None, bad=None):
    """Best real (not table-of-contents) mention: (score, page, passage) or None."""
    best = None
    for n, m in enumerate(rx.finditer(t)):
        if n > 300: break
        i = m.start()
        a = max(0, t.rfind(" ", 0, max(0, i - 200)))
        b = min(len(t), i + 520)
        ctx = t[a:b]
        if _toc(ctx): continue
        if zones is not None and not any(z0 <= i < z1 for z0, z1 in zones): continue
        if bad is not None and bad.search(t[max(0, i - 400):i + 100]): continue
        if neg is not None:                         # "excluded from the unit: ... substitutes" doesn't count; "includes ... substitutes" does
            s0 = max(0, i - 80)
            sw = re.search(r"substitut", t[i:m.end()], re.I); sp = i + (sw.start() if sw else 0)
            if neg.search(t[s0:sp]): continue
        near = t[max(0, i - 150):i] + " " + t[m.end():m.end() + 400]
        s = min(4, len(pref.findall(near))) * 2 + (1 if re.search(r"\b(shall|will)\b", near, re.I) else 0)
        if best is None or s > best[0]:
            snip = re.sub(r"\s+", " ", ctx.replace("\f", " ")).strip()
            best = (s, t.count("\f", 0, i) + 1, ("…" if a else "") + snip + "…")
    return best

def update_ideas(meta, dry=False):
    con = load("contracts.json", {"d": {}}).get("d", {})
    year = dt.date.today().year
    rxs = [(i[0], re.compile(i[4], re.I), re.compile(i[5], re.I), re.compile(i[6], re.I) if len(i) > 6 else None) for i in IDEAS]
    who = {i[0]: i[3] for i in IDEAS}
    cand = {i[0]: [] for i in IDEAS}
    out = {}
    for g, c in con.items():
        docs = [d for d in c.get("docs", []) if d.get("k") == "cba" and not d.get("gone") and d.get("txt") and d.get("h")]
        if not docs: continue
        newest = {}                                   # newest contract per employee group
        for d in docs:
            u = d.get("unit") or "Other"
            if u not in newest or clauses.rank(d) > clauses.rank(newest[u]): newest[u] = d
        texts = {d["h"]: _text(d["h"]) for d in docs}
        rows = []
        for u, d in newest.items():
            t = texts.get(d["h"])
            if not t: continue
            teach = u == "Teachers" or (u not in SUPPORT and bool(TEACH.search(d.get("un") or "")) and
                                         not re.search(r"support|para|custod|clerical|secretar|PSRP", d.get("un") or "", re.I))
            others = [texts[x["h"]] for x in docs if x.get("unit") == d.get("unit") and x["h"] != d["h"] and texts.get(x["h"])]
            y = d.get("y") or [None, None]
            miss, found = [], []
            for iid, rx, pref, neg in rxs:
                if who[iid] == "t" and not teach: continue
                hit = _find(t, rx, pref, neg, _zones(t) if iid in ZONED else None, BAD.get(iid))
                if hit:
                    found.append([iid, hit[1]])
                    end = y[1] or 0
                    score = hit[0] + (3 if end >= year else 0) + (2 if d.get("aff") == "IFT" else 0)
                    if iid == "bank":   # model language for a members-only bank: union members give and draw, the union runs it
                        score += 8 if re.search(r"union\s*members?|members?\s*of\s*the\s*(?:union|association|federation)|association\s*members?|council\s*members?|dues[- ]paying", hit[2], re.I) else -4
                    if hit[0] >= MIN or iid in ZONED: cand[iid].append((score, end, g, u, y[0], y[1], hit[1], hit[2][:700], d["u"], d.get("aff") or ""))
                elif not any(_find(o, rx, pref, neg, _zones(o) if iid in ZONED else None, BAD.get(iid)) for o in others):   # covered in an MOU or older agreement still counts
                    miss.append(iid)
            rows.append([u, y[0], y[1], d["u"], miss, found])
        if rows: out[g] = rows
    def _rows(name):
        got, p = {}, DATA / name
        if p.exists():
            with p.open(encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if r.get("id") and r.get("url"):
                        got.setdefault(r["id"].strip(), []).append([r.get("title", "").strip(), r["url"].strip(), r.get("note", "").strip()])
        return got
    extra, law, res = _rows("ideas_models.csv"), _rows("ideas_law.csv"), _rows("ideas_research.csv")
    ideas = []
    for iid, title, why, w, *_ in IDEAS:
        picks, seen = [], set()
        for s in sorted(cand[iid], key=lambda x: (-x[0], -x[1])):
            if s[2] in seen: continue                 # one model per district
            seen.add(s[2]); picks.append([s[2], s[3], s[4], s[5], s[6], s[7], s[8], s[9]])
            if len(picks) >= CAP: break
        has = sum(1 for rows in out.values() if any(iid in [f[0] for f in r[5]] for r in rows))
        ideas.append({"id": iid, "t": title, "why": why, "who": w, "n": has, "m": picks, "x": extra.get(iid, []), "law": law.get(iid, []), "r": res.get(iid, []), "cat": "cg" if iid in COMMON_GOOD else "bb"})
    made = dt.date.today().isoformat()
    if not dry:
        save("ideas.json", {"made": made, "ideas": ideas, "d": out, "sec": {"bb": res.get("_bb", []), "cg": res.get("_cg", [])}})
    meta["ideas"] = made
    gaps = sum(len(r[4]) for rows in out.values() for r in rows)
    return [f"Ideas to bargain for: {len(out)} districts, {gaps} gaps found, {len(IDEAS)} ideas"]

if __name__ == "__main__":
    for line in update_ideas({}): log(line)
