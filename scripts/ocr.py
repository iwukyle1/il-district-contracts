"""Read salary schedules that are pictures (scanned contracts, schedules pasted in as images).

For teacher contracts whose salary schedule could not be read from the PDF's text, download the
PDF, find the pages that are images, and run OCR (tesseract) on them. Table lines are removed first
and sideways pages are turned upright, because both break OCR of salary grids. Only pages that look
like pay tables are kept, in data/text/<hash>.ocr.txt.gz, which salary.py reads after the PDF text.
data/ocr.json remembers which documents were tried so each is read once.
Needs: tesseract-ocr and poppler-utils (apt), opencv-python-headless (pip). The workflow installs them
when this job runs.
"""
import gzip, json, os, re, shutil, subprocess, tempfile, time
import requests
from common import DATA, load, log, save
import contracts

MONEY = re.compile(r"\b\d{2,3},\d{3}\b")
BUDGET_MIN = 45            # stop starting new documents after this many minutes

ENV = {**os.environ, "OMP_THREAD_LIMIT": "1"}   # tesseract's own threads fight the page-level pool

def sh(*a, **k):
    try:
        return subprocess.run(a, capture_output=True, text=True, env=ENV, **k)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(a, 1, "", "timeout")

def page_count(pdf):
    m = re.search(r"Pages:\s+(\d+)", sh("pdfinfo", pdf).stdout)
    return int(m.group(1)) if m else 0

def clean_lines(src, dst):
    """Erase ruled table lines so tesseract reads the numbers in a grid."""
    import cv2, numpy as np
    im = cv2.imread(src, 0)
    if im is None: return False
    th = cv2.adaptiveThreshold(~im, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 15, -2)
    h = cv2.morphologyEx(th, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, im.shape[1] // 30), 1)))
    v = cv2.morphologyEx(th, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, im.shape[0] // 30))))
    out = im.copy(); out[cv2.dilate(h | v, np.ones((3, 3), np.uint8)) > 0] = 255
    return cv2.imwrite(dst, out)

def rotate(src, deg):
    import cv2
    im = cv2.imread(src, 0)
    k = {90: cv2.ROTATE_90_COUNTERCLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_CLOCKWISE}[deg]   # tesseract's 'Rotate: N' turns counterclockwise
    cv2.imwrite(src, cv2.rotate(im, k))

def ocr(img):
    return sh("tesseract", img, "-", "--psm", "6", timeout=300).stdout

def fix(t):
    """Common OCR slips in pay tables: $ or S read for 5, stray quote marks, O for 0 inside numbers."""
    t = re.sub(r"[‘’'«»\"|]", " ", t)
    t = re.sub(r"(?<![\d,])[\$S](\d,\d{3})\b", r"5\1", t)
    t = re.sub(r"(?<=\d)[Oo](?=\d)|(?<=\d,)[Oo](?=\d\d)|(?<=\d,\d)[Oo](?=\d)|(?<=\d,\d\d)[Oo]\b", "0", t)
    return t

def one_page(pdf, p, work):
    """OCR one page if it is a picture that looks like a pay table. -> text or ''"""
    txt = sh("pdftotext", "-layout", "-f", str(p), "-l", str(p), pdf, "-").stdout
    if len(MONEY.findall(txt)) >= 15 or len(txt.strip()) > 600:
        return ""                                      # real text: salary.py already reads it
    os.makedirs(work, exist_ok=True)
    lo = os.path.join(work, "lo")
    sh("pdftoppm", "-r", "150", "-gray", "-singlefile", "-f", str(p), "-l", str(p), "-png", pdf, lo)
    lo += ".png"
    if not os.path.exists(lo): return ""
    m = re.search(r"Rotate:\s+(\d+)", sh("tesseract", lo, "-", "--psm", "0", timeout=60).stdout)
    deg = int(m.group(1)) if m else 0
    if deg: rotate(lo, deg)
    nums = lambda t: len(re.findall(r"\b\d{2}[,.]?\d{3}\b", t))
    quick = nums(ocr(lo))
    if quick < 12 and deg in (90, 270):                # orientation guess backwards: try the other way
        rotate(lo, 180); q2 = nums(ocr(lo))
        if q2 > quick: quick, deg = q2, (deg + 180) % 360
    if quick < 12:
        return ""                                      # prose, a cover page or a signature page
    hi = os.path.join(work, "hi")
    sh("pdftoppm", "-r", "300", "-gray", "-singlefile", "-f", str(p), "-l", str(p), "-png", pdf, hi)
    hi += ".png"
    if deg: rotate(hi, deg)
    clean = os.path.join(work, "c.png")
    clean_lines(hi, clean)
    t = fix(ocr(clean))
    return f"\f[OCR page {p}]\n{t}" if len(MONEY.findall(t)) >= 15 else ""

def read_pdf(pdf, work):
    """-> (OCR text of the pages that look like pay tables, page count)"""
    from concurrent.futures import ThreadPoolExecutor
    n = page_count(pdf)
    with ThreadPoolExecutor(os.cpu_count() or 2) as ex:
        parts = list(ex.map(lambda p: one_page(pdf, p, os.path.join(work, str(p))), range(1, n + 1)))
    shutil.rmtree(work, ignore_errors=True); os.makedirs(work, exist_ok=True)
    return "\n".join(x for x in parts if x), n

def update_ocr(meta, dry=False, only=None, limit=60):
    if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
        return ["OCR: tesseract or poppler not installed; skipped"]
    con = load("contracts.json", {"d": {}})["d"]
    sal = load("salary.json", {"d": {}})["d"]
    done = load("ocr.json", {"d": {}})
    done["d"] = {h: r for h, r in done["d"].items() if not str(r.get("err", "")).startswith("Command")}   # retry timeouts
    start, msgs, n_new, tried = time.time(), [], 0, 0
    sess = requests.Session()
    todo = []
    for g, c in con.items():
        if only and g not in only: continue
        if not only and g in sal: continue
        docs = [d for d in c.get("docs", []) if d.get("k") == "cba" and d.get("unit") == "Teachers" and not d.get("gone") and d.get("h")]
        docs.sort(key=lambda d: -((d.get("y") or [0, 0])[1] or 0))           # the newest contract only
        if docs and docs[0]["h"] not in done["d"]:
            todo.append((g, docs[0]))
    log(f"OCR: {len(todo)} teacher contracts without a readable salary schedule")
    with tempfile.TemporaryDirectory() as tmp:
        work = os.path.join(tmp, "w"); os.makedirs(work)
        for g, d in todo[:limit]:
            if (time.time() - start) / 60 > BUDGET_MIN: break
            tried += 1
            try:
                data, _, st = contracts.fetch_doc(sess, d["u"], None)
                if not data or not data[:5] == b"%PDF-":
                    done["d"][d["h"]] = {"g": g, "err": f"not a PDF ({st})", "at": time.strftime("%Y-%m-%d")}; continue
                pdf = os.path.join(tmp, "doc.pdf"); open(pdf, "wb").write(data)
                t, pages = read_pdf(pdf, work)
                rec = {"g": g, "pages": pages, "found": t.count("[OCR page"), "at": time.strftime("%Y-%m-%d")}
                if t:
                    with gzip.open(DATA / "text" / f"{d['h'][:16]}.ocr.txt.gz", "wt", encoding="utf8") as f: f.write(t)
                    n_new += 1
                done["d"][d["h"]] = rec
                log(f"OCR {g}: {pages} pages, {rec['found']} pay-table page(s)")
            except Exception as e:
                done["d"][d["h"]] = {"g": g, "err": str(e)[:120], "at": time.strftime("%Y-%m-%d")}
    if not dry: save("ocr.json", done)
    msgs.append(f"OCR: read {tried} contract(s); pay tables found in {n_new}")
    return msgs
