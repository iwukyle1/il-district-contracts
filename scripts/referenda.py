"""referenda  Past school tax and bond referendums in each district, and whether voters passed them.

Source: ISBE, "School District Bond and Tax Levy/Extension Referendum" chart (calendar years 2006-2018, prepared by
ISBE's School Business Services Division from Illinois State Board of Elections results):
  https://www.isbe.net/Documents/tax-bond-referendum-chart.pdf
ISBE stopped updating it after 2018; newer results are on the Illinois State Board of Elections site and county
clerks' sites, which the district page links to.

Writes data/referenda.json: {"made", "src", "d": {NCES id: [[year, election, kind "tax"|"bond", description, "pass"|"fail"], ...]}}
"""
import io, re

from common import get, load, log, save, today
from finance import match

PDF = "https://www.isbe.net/Documents/tax-bond-referendum-chart.pdf"
ROW = re.compile(r"^\s*(?P<pre>.+?)\s+(?P<yr>(?:19|20)\d\d)\s+(?P<el>Primary|General|Consolidated|Special|Emergency|Consolidated Primary|General Primary)\b(?P<rest>.*)$", re.I)

def parse(pdf_bytes, counties):
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(pdf_bytes))
    cn = sorted(counties, key=len, reverse=True)
    rows, shown = {}, 0
    for page in rd.pages:
        try: text = page.extract_text(extraction_mode="layout")
        except TypeError: text = page.extract_text()
        lines = (text or "").split("\n")
        pcol = fcol = None
        for l in lines:
            if re.search(r"\bPass\b", l) and re.search(r"\bFail\b", l):
                pcol, fcol = l.index("Pass") + 2, re.search(r"\bFail\b", l).start() + 2
        for l in lines:
            m = ROW.match(l)
            if not m or "X" not in m.group("rest").upper(): continue
            pre = re.sub(r"\s{2,}", "  ", m.group("pre")).strip()
            cty = next((c for c in cn if re.search(r"\s" + re.escape(c) + r"$", pre, re.I)), None)
            if not cty: continue
            name = pre[: -len(cty)].strip()
            rest = m.group("rest")
            xs = [m.start("rest") + x.start() for x in re.finditer(r"\bX\b", rest)]
            res = None
            if pcol is not None and xs:
                x = xs[-1]; res = "pass" if abs(x - pcol) < abs(x - fcol) else "fail"
            desc = re.sub(r"\bX\b", "", rest).strip(" -")
            desc = re.sub(r"\s{2,}", " ", desc)
            kind = "tax" if re.search(r"rate|tax|levy|limit|ptell|extension", desc, re.I) else "bond"
            if shown < 5: log(f"  sample: {name!r} | {cty} | {m.group('yr')} {m.group('el')} | {desc!r} | {res} | x={xs} p={pcol} f={fcol}"); shown += 1
            if res: rows.setdefault((cty.lower(), name), []).append([int(m.group("yr")), m.group("el").title(), kind, desc, res])
    return rows

def update_referenda(meta, dry=False, pdf_bytes=None):
    dist = load("districts.json", {}); dist = dist.get("d", dist)
    counties = {v.get("c", "") for v in dist.values() if v.get("c")}
    if pdf_bytes is None:     # ISBE took the chart down; fall back to the 2006-2016 edition and Internet Archive copies
        for u in (PDF, "https://www.isbe.net/Documents/tax-bond-referendum-chart-2006-2016.pdf",
                  "https://web.archive.org/web/2020id_/" + PDF, "https://web.archive.org/web/2017id_/https://www.isbe.net/Documents/tax-bond-referendum-chart-2006-2016.pdf"):
            try:
                b = get(u, tries=2, timeout=120).content
                if b[:4] == b"%PDF": pdf_bytes = b; log(f"  using {u}"); break
            except Exception as e: log(f"  {u}: {e}")
        if pdf_bytes is None: raise RuntimeError("ISBE's referendum chart isn't available")
    rows = parse(pdf_bytes, counties)
    res, miss = match(rows, dist)
    n = sum(len(v) for v in res.values())
    log(f"  {len(rows)} districts in the chart, {len(res)} matched; unmatched e.g. {miss[:8]}")
    if not res: raise RuntimeError("no referendum rows read from ISBE's chart")
    if not dry:
        save("referenda.json", {"made": today(), "src": PDF, "years": "2006-2018",
                                "d": {g: sorted(v, key=lambda r: r[0]) for g, v in res.items()}})
    return [f"Referenda: {n} school tax/bond referendums in {len(res)} districts (2006-2018)"]
