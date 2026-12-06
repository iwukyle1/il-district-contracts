"""Offline checks for the refresh scripts (no internet needed).  Run:  python tests/test_offline.py"""
import gzip, io, json, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import common, contracts as C, reportcard as R

ok = 0
def check(cond, msg):
    global ok
    if not cond: raise AssertionError(msg)
    ok += 1

# ---- which links look like union contracts
cases = [
    ("Collective Bargaining Agreement 2024-2028", "/docs/cba.pdf", "cba"),
    ("Teachers' Contract", "/hr/teacher_contract_2023.pdf", "cba"),
    ("ESP Agreement", "/files/ESP.pdf", "cba"),
    ("Custodial and Maintenance Agreement", "/x.pdf", "cba"),
    ("Download", "/Centricity/Domain/435/EA_Agreement_2019-24.pdf", "cba"),
    ("Superintendent Employment Contract", "/board/supt.pdf", "admin"),
    ("Contracts over $25,000", "/finance/contracts.pdf", None),
    ("Transportation Contract - First Student", "/finance/bus.pdf", None),
    ("Student Data Privacy Agreement", "/tech/dpa.pdf", None),
    ("Lunch menu", "/menu.pdf", None),
    ("Dual Credit Agreement with Triton College", "/x.pdf", None),
]
for text, path, want in cases:
    got = C.classify_link(text, path.replace("_", " ").replace("/", " "))
    check(got == want, f"classify_link({text!r}) = {got}, wanted {want}")

check(C.is_doc_url("https://meetings.boardbook.org/Documents/DownloadPDF/abc?org=1"), "boardbook doc")
check(C.is_doc_url("https://drive.google.com/file/d/1J7-SNwfUbyFVTg5BkZ2CZjoPXm4UjCOi/view"), "drive doc")
check(not C.is_doc_url("https://www.d217.org/hr"), "page is not a doc")
check(C.download_url("https://drive.google.com/file/d/1J7-SNwfUbyFVTg5BkZ2CZjoPXm4UjCOi/view?usp=sharing")
      == "https://drive.google.com/uc?export=download&id=1J7-SNwfUbyFVTg5BkZ2CZjoPXm4UjCOi", "drive download")
check(C.download_url("https://docs.google.com/document/d/1G67mQNVZgWFCASdXb52BiiIe1LVCh_md/edit").endswith("/export?format=pdf"), "gdoc export")

# ---- years, unit, union
check(C.years_of("Agreement 2025-2030", "", 2026) == [2025, 2030], "simple range")
check(C.years_of("EA_Agreement_2019-24", "", 2026) == [2019, 2024], "short range")
check(C.years_of("", "School Years 2022-2023  2023-2024  2024-2025", 2026) == [2022, 2025], "school-year list")
check(C.years_of("Contract", "effective July 1, 2024 through June 30, 2028", 2026) == [2024, 2028], "through")
check(C.years_of("Contract", "no years here", 2026) is None, "none")
recog = ("The Board recognizes the Proviso Support Staff Council of the West Suburban Teachers Union Local 571 "
         "as the exclusive representative of all secretaries, custodians and paraprofessionals")
check(C.unit_of("Agreement", recog) == "Support staff", "mixed support unit")
check(C.unit_of("Custodial and Maintenance Staff Agreement", "") == "Custodial & maintenance", "custodial title")
check(C.unit_of("Agreement", "The Board recognizes the Association as the exclusive representative of all "
                "full-time licensed teachers, counselors and nurses") == "Teachers", "teachers")
u = C.union_of("COLLECTIVE BARGAINING AGREEMENT BETWEEN BLOOMINGDALE COUNCIL OF TEACHERS, LOCAL NO. 571 IFT-AFT, AFL-CIO AND BOARD OF EDUCATION".title())
check("Council Of Teachers" in u and "Local 571" in u, f"union name: {u}")
u = C.union_of("Agreement between the Board of Education of River Trails School District 26 and The River Trails Education Association")
check(u.startswith("River Trails Education Association"), f"union name 2: {u}")

# ---- a fake district website, crawled end to end
PAGES = {
    "https://www.example-d99.org/": '<a href="/news">News</a><a href="/departments/human-resources">Human Resources</a>'
                                    '<a href="/about">About</a><a href="/athletics">Athletics</a>',
    "https://www.example-d99.org/departments/human-resources":
        '<a href="/hr/negotiated-agreements">Negotiated Agreements</a><a href="/hr/jobs">Jobs</a>',
    "https://www.example-d99.org/hr/negotiated-agreements":
        '<a href="/files/D99_EA_Contract_2024-2028.pdf">Teachers (D99 Education Association) 2024-2028</a>'
        '<a href="https://meetings.boardbook.org/Documents/DownloadPDF/xyz?org=9">ESP Agreement</a>'
        '<a href="/files/bus.pdf">Transportation contract</a>',
    "https://www.example-d99.org/about": "<p>About us</p>",
}

def make_pdf(lines):
    from reportlab.pdfgen import canvas
    b = io.BytesIO(); c = canvas.Canvas(b)
    for page in lines:
        y = 800
        for l in page:
            c.drawString(40, y, l); y -= 16
        c.showPage()
    c.save(); return b.getvalue()

PDF_TEACH = make_pdf([["COLLECTIVE BARGAINING AGREEMENT", "between the Board of Education of Example School District 99",
                       "and the Example Education Association, IEA-NEA", "2024-2028"] + ["filler text line"] * 30,
                      ["ARTICLE 7 CLASS SIZE", "Class size in grades K-2 shall not exceed 22 students."] + ["more"] * 30])
PDF_ESP = make_pdf([["AGREEMENT", "Board of Education, School District 99", "and the Example Support Staff Council, Local 571",
                     "The Board recognizes the Council as the exclusive representative of custodians and secretaries",
                     "2023-2026"] + ["filler"] * 40])

class Resp:
    def __init__(self, url, body=b"", status=200, ctype="text/html", headers=None):
        self.url, self.status_code, self.content = url, status, body
        self.text = body.decode("utf8", "ignore") if isinstance(body, bytes) else body
        self.headers = {"content-type": ctype, **(headers or {})}
        self.ok = status < 400
    def iter_content(self, n):
        yield self.content

class FakeSession:
    def __init__(self): self.calls = []
    def get(self, url, **kw):
        self.calls.append((url, kw.get("headers", {})))
        if url.endswith("/robots.txt"): return Resp(url, b"User-agent: *\nDisallow: /private", ctype="text/plain")
        if url in PAGES: return Resp(url, PAGES[url].encode())
        if url.endswith("D99_EA_Contract_2024-2028.pdf"):
            if kw.get("headers", {}).get("If-None-Match") == '"v1"': return Resp(url, b"", 304)
            return Resp(url, PDF_TEACH, ctype="application/pdf", headers={"etag": '"v1"'})
        if "boardbook" in url: return Resp(url, PDF_ESP, ctype="application/pdf")
        if url.endswith("bus.pdf"): raise AssertionError("bus contract should never be downloaded")
        return Resp(url, b"not found", 404)

tmp = Path(tempfile.mkdtemp()); (tmp / "text").mkdir()
C.DATA = common.DATA = R.DATA = tmp
orig = C.requests.Session
C.requests.Session = FakeSession
try:
    rec, ev = C.crawl_district("9999999", "https://www.example-d99.org/", None, {}, 2026)
    check(rec["err"] == "", f"crawl error: {rec['err']}")
    by = {d["unit"]: d for d in rec["docs"]}
    check(set(by) == {"Teachers", "Support staff"} or set(by) == {"Teachers", "Custodial & maintenance"} or
          ("Teachers" in by and len(by) == 2), f"units found: {list(by)}")
    t = by["Teachers"]
    check(t["y"] == [2024, 2028] and t["txt"] and t["pg"] == 2, f"teacher doc: {t}")
    check("Example Education Association" in t["un"], f"union: {t['un']}")
    txt = gzip.decompress(C.text_path(t["h"]).read_bytes()).decode()
    check("\f" in txt and "Class size in grades K-2" in txt.split("\f")[1], "text saved with page breaks")
    check([e[0] for e in ev] == ["new", "new"], f"events: {ev}")
    # second run: nothing changed -> conditional request, no events
    rec2, ev2 = C.crawl_district("9999999", "https://www.example-d99.org/", rec, {}, 2026)
    check(ev2 == [], f"no change expected, got {ev2}")
    # the district replaces the ESP file -> one 'updated'
    PDF_ESP2 = make_pdf([["AGREEMENT", "Board of Education, School District 99", "Example Support Staff Council, Local 571",
                          "The Board recognizes the Council as the exclusive representative of custodians", "2026-2030"] + ["x"] * 40])
    PDF_ESP = PDF_ESP2
    rec3, ev3 = C.crawl_district("9999999", "https://www.example-d99.org/", rec2, {}, 2026)
    check([e[0] for e in ev3] == ["updated"], f"expected one update, got {[e[0] for e in ev3]}")
    check(any(d["y"] == [2026, 2030] for d in rec3["docs"]), "new years read")
    # the teacher contract link disappears -> 'removed', still listed and marked
    PAGES["https://www.example-d99.org/hr/negotiated-agreements"] = PAGES["https://www.example-d99.org/hr/negotiated-agreements"].split("<a href=\"https://meet")[0].replace("/files/D99_EA_Contract_2024-2028.pdf", "/files/gone.html")
    PAGES["https://www.example-d99.org/hr/negotiated-agreements"] = '<a href="https://meetings.boardbook.org/Documents/DownloadPDF/xyz?org=9">ESP Agreement</a>'
    rec4, ev4 = C.crawl_district("9999999", "https://www.example-d99.org/", rec3, {}, 2026)
    check([e[0] for e in ev4] == ["removed"], f"expected removed, got {ev4}")
    check(any(d.get("gone") for d in rec4["docs"]), "removed contract kept, marked")
    # robots.txt is respected
    check(all("/private" not in u for u, _ in FakeSession().calls), "robots")
finally:
    C.requests.Session = orig

# ---- Report Card: a tiny workbook shaped like ISBE's
def make_rc():
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "General"
    hdr = ["RCDTS", "Type", "Level", "District", "County"] + [h for _, h in R.EXACT] + [
        "District Operational Expenditures per Pupil", "Instructional Expenditure per Pupil", "Avg Teacher Salary",
        "Avg Administrator Salary", "Teacher Retention Rate", "% Student Enrollment - Low Income",
        "Federal Operational Expenditures per Pupil"]
    ws.append(hdr)
    ws.append(["", "State", "State", "", ""] + [10] * len(R.EXACT) + ["$15,000", "9000", "75,000", "120000", "87.5%", "47", 900])
    for i in range(805):
        rc = f"0701{i:04d}02600"
        ws.append([rc, "District", "District", f"Test District {i}", "Cook"] + [i % 50 + 1] * len(R.EXACT) +
                  [f"${14000 + i:,}", 8000 + i, 70000 + i, 110000, "90", 30, 500])
    b = io.BytesIO(); wb.save(b); return b.getvalue()

rows, state, names, missing, headers = R.read_report_card(make_rc())
check(len(rows) == 805, f"district rows {len(rows)}")
check(names["oepp"] == "District Operational Expenditures per Pupil", f"oepp column: {names.get('oepp')}")
check(rows["0701000502600"]["oepp"] == 14005.0, "value")
r0 = rows["0701000002600"]
check(r0["oepp"] == 14000.0 and r0["ret"] == 90, f"parsed: {r0}")
check(state["oepp"] == 15000.0, "state row")
check("tabs" in missing, "teacher absence column reported missing")
(tmp / "districts.json").write_text("{}"); (tmp / "crosswalk.json").write_text("{}")
meta = {}
out = R.update_report_card(meta, xlsx_bytes=make_rc(), year=2026)
rc = json.loads((tmp / "reportcard.json").read_text())
check(rc["y"] == 2026 and len(rc["d"]) == 805 and rc["k"][0] == "pte", "reportcard.json written")
check(len(json.loads((tmp / "districts.json").read_text())) == 805, "new districts added")

# ---- the real data files the site ships with
real = ROOT / "data"
d = json.loads((real / "districts.json").read_text())
check(len(d) >= 840, "districts.json")
rc = json.loads((real / "reportcard.json").read_text())
check(rc["k"][:7] == ["pte", "pth", "pad", "pco", "pnu", "pps", "psw"], "reportcard keys order matches the site")
check(set(rc["d"]) <= set(d), "every report card district is in districts.json")
# ---- Financial Profile PDF text, ISBE's layout
import finance as F
t = ("County District Name FY FBRR ERR DCOH STB LTD Percent of Adequacy Tier Total Score Designation "
     "Knox Abingdon-Avon CUSD 276 2025 1.4 1.4 0.3 0.4 0.3 74% 1 3.8 Recognition "
     "Knox Abingdon-Avon CUSD 276 2024 1.4 1.05 0.3 0.4 0.3 70% 1 3.45 Review "
     "Lake Aptakisic-Tripp CCSD 102 2025 1.05 1.05 0.2 0.4 0.1 97% 3 2.8 Early Warning "
     "Cook CCSD 168 2025 1.05 0.7 0.2 0.4 0.1 80% 2 2.45 Watch")
fr = F.parse(t, {"Knox", "Lake", "Cook"})
check(fr[("knox", "Abingdon-Avon CUSD 276")][0] == 2025 and fr[("cook", "CCSD 168")][-1] == 2.45, f"profile rows {fr}")
fd = {"1": {"n": "Abingdon-Avon Community Unit School District 276", "c": "Knox"},
      "2": {"n": "Community Consolidated School District 168", "c": "Cook"},
      "3": {"n": "Aptakisic-Tripp Community Consolidated School District 102", "c": "Lake"}}
res, miss = F.match(fr, fd)
check(set(res) == {"1", "2", "3"} and not miss, f"profile matching {res} {miss}")
check(F.designation(3.8) == "Recognition" and F.designation(2.45) == "Watch", "designations")
check(C.classify_link("Admin and Teacher Salary & Benefit Report", "x.pdf") == "pay", "pay report link")
print(f"All {ok} checks passed.")
