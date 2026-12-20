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
    """Words and their positions on the page (pdfplumber), so the X under "Pass" or "Fail" is read exactly."""
    import pdfplumber
    cn = sorted(counties, key=len, reverse=True)
    rows, shown = {}, 0
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            px = next((w["x0"] for w in words if w["text"] == "Pass"), None)
            fx = next((w["x0"] for w in words if w["text"] == "Fail"), None)
            if px is None or fx is None: continue
            lines = {}
            for w in words:
                k = next((k for k in lines if abs(k - w["top"]) <= 3), w["top"])
                lines.setdefault(k, []).append(w)
            for top in sorted(lines):
                ws = sorted(lines[top], key=lambda w: w["x0"])
                xs = [w["x0"] for w in ws if w["text"] == "X"]
                text = " ".join(w["text"] for w in ws if w["text"] != "X")
                m = ROW.match(text)
                if not m or not xs: continue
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
