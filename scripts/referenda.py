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
    """Rows are rebuilt from each text piece's position on the page, so the X under "Pass" or "Fail" is read exactly."""
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(pdf_bytes))
    cn = sorted(counties, key=len, reverse=True)
    rows, shown = {}, 0
    for page in rd.pages:
        items = []
        def vis(text, cm, tm, fd, fs):
            if text and text.strip():
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]; y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                items.append((round(y), x, text))
        page.extract_text(visitor_text=vis)
        if shown == 0 and not getattr(parse, "_dbg", False):
            parse._dbg = True; log(f"  debug items: {[(y, round(x), t) for y, x, t in items[:60]]}")
        px = fx = None
        for y, x, t in items:
            if t.strip() == "Pass" and px is None: px = x
            if t.strip() == "Fail" and fx is None: fx = x
        lines = {}
        for y, x, t in items:
            k = next((k for k in lines if abs(k - y) <= 2), y)
            lines.setdefault(k, []).append((x, t))
        for y in sorted(lines, reverse=True):
            parts = sorted(lines[y])
            xs = [x for x, t in parts if t.strip().upper() == "X"]
            text = re.sub(r"\s+", " ", " ".join(t.strip() for x, t in parts if t.strip().upper() != "X")).strip()
            m = ROW.match(text)
            if not m or not xs or px is None or fx is None: continue
            pre = m.group("pre").strip()
            cty = next((c for c in cn if re.search(r"\s" + re.escape(c) + r"$", pre, re.I)), None)
            if not cty: continue
            name = pre[: -len(cty)].strip()
            x = xs[-1]; res = "pass" if abs(x - px) < abs(x - fx) else "fail"
            desc = m.group("rest").strip(" -")
            kind = "tax" if re.search(r"rate|tax|levy|limit|ptell|extension", desc, re.I) else "bond"
            if shown < 6: log(f"  sample: {name!r} | {cty} | {m.group('yr')} {m.group('el')} | {desc!r} | {res} | x={x:.0f} pass={px:.0f} fail={fx:.0f}"); shown += 1
            rows.setdefault((cty.lower(), name), []).append([int(m.group("yr")), m.group("el").title(), kind, desc, res])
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
    if not res:
        log("  no referendum rows read; keeping the existing file"); return ["Referenda: nothing read (kept the existing data)"]
    if not dry:
        yrs = sorted({r[0] for v in res.values() for r in v})
        save("referenda.json", {"made": today(), "src": PDF, "years": f"{yrs[0]}–{yrs[-1]}",
                                "d": {g: sorted(v, key=lambda r: r[0]) for g, v in res.items()}})
    return [f"Referenda: {n} school tax/bond referendums in {len(res)} districts"]
