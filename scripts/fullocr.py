"""Full-text OCR for contracts that were posted as scans (no text) or whose text comes out scrambled.

For each such contract: download the PDF, keep the pages whose own text is good, and read the rest with tesseract
(turning sideways pages first). The result replaces data/text/<hash>.txt.gz, page breaks kept, so clause search,
"Know your contract", the grievance lookup and the ideas list can read it, with page numbers matching the original.
Progress is kept in data/fullocr.json so each contract is read once. Newest contract per employee group goes first.
Needs tesseract-ocr and poppler-utils (the workflow installs them for the ocr and fullocr jobs)."""
import gzip, json, os, re, shutil, subprocess, tempfile, time, collections
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests
import contracts
from common import load, save, log

DATA = Path(__file__).resolve().parent.parent / "data"
BUDGET_MIN = 50            # stop starting new documents after this many minutes
ENV = {**os.environ, "OMP_THREAD_LIMIT": "1"}
WORD = re.compile(r"[A-Za-z]{3,}")

def sh(*a, timeout=300):
    return subprocess.run(a, capture_output=True, text=True, timeout=timeout, env=ENV)

def text_of(h):
    p = DATA / "text" / f"{h[:16]}.txt.gz"
    if not p.exists(): return None
    raw = p.read_bytes()
    try: return gzip.decompress(raw).decode("utf-8", "replace")
    except OSError: return raw.decode("utf-8", "replace")

def vocabulary(docs):
    """Words that appear in at least 25 contracts: real contract English, which scrambled text mostly isn't."""
    cnt = collections.Counter()
    for d in docs:
        t = text_of(d["h"])
        if t: cnt.update({w.lower() for w in WORD.findall(t)})
    return {w for w, c in cnt.items() if c >= 25}

def score(t, vocab):
    ws = WORD.findall(t or "")
    return (sum(w.lower() in vocab for w in ws) / len(ws)) if len(ws) >= 30 else 0.0

def needs_ocr(t, vocab):
    if not t: return True
    pages = max(1, t.count("\f") + 1)
    return len(t) / pages < 300 or score(t, vocab) < 0.85

def page_text(pdf, p, work, vocab):
    own = sh("pdftotext", "-layout", "-f", str(p), "-l", str(p), pdf, "-").stdout
    if len(own.strip()) > 400 and score(own, vocab) >= 0.9: return own, False
    os.makedirs(work, exist_ok=True); base = os.path.join(work, f"p{p}")
    sh("pdftoppm", "-f", str(p), "-l", str(p), "-r", "300", "-gray", "-png", "-singlefile", pdf, base, timeout=180)
    img = base + ".png"
    if not os.path.exists(img): return own, False
    m = re.search(r"Rotate:\s+(\d+)", sh("tesseract", img, "-", "--psm", "0", timeout=60).stdout)
    if m and int(m.group(1)) in (90, 180, 270):
        try:
            import cv2
            k = {90: cv2.ROTATE_90_COUNTERCLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_CLOCKWISE}[int(m.group(1))]
            cv2.imwrite(img, cv2.rotate(cv2.imread(img), k))
        except Exception: pass
    ocr = sh("tesseract", img, "-", "--psm", "3", timeout=300).stdout
    try: os.remove(img)
    except OSError: pass
    return (ocr, True) if score(ocr, vocab) > score(own, vocab) or len(own.strip()) < 100 else (own, False)

def read_pdf(pdf, work, vocab):
    n = int(re.search(r"Pages:\s+(\d+)", sh("pdfinfo", pdf).stdout or "Pages: 0").group(1) or 0)
    with ThreadPoolExecutor(os.cpu_count() or 2) as ex:
        parts = list(ex.map(lambda p: page_text(pdf, p, os.path.join(work, str(p)), vocab), range(1, n + 1)))
    return "\f".join(t for t, _ in parts), n, sum(1 for _, o in parts if o)

def update_fullocr(meta, dry=False, only=None, limit=400):
    if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
        return ["Full OCR: tesseract or poppler not installed; skipped"]
    con = load("contracts.json", {"d": {}})
    state = load("fullocr.json", {"d": {}})
    state["d"] = {h: r for h, r in state["d"].items() if not str(r.get("err", "")).startswith(("Command", "HTTP 5", "timed"))}
    all_docs = [(g, d) for g, v in con["d"].items() for d in v.get("docs", [])
                if d.get("k") == "cba" and not d.get("gone") and d.get("h") and not re.search(r"salary\s*schedule", d.get("t", ""), re.I)]
    vocab = vocabulary([d for _, d in all_docs])
    newest = {}
    for g, d in all_docs:
        k = (g, d.get("unit", ""))
        if k not in newest or ((d.get("y") or [0, 0])[1] or 0) > ((newest[k].get("y") or [0, 0])[1] or 0): newest[k] = d
    top = {id(d) for d in newest.values()}
    todo = [(g, d) for g, d in all_docs if (not only or g in only) and d["h"] not in state["d"] and needs_ocr(text_of(d["h"]), vocab)]
    todo.sort(key=lambda x: (id(x[1]) not in top, x[1].get("unit") != "Teachers", -(((x[1].get("y") or [0, 0])[1]) or 0)))
    log(f"Full OCR: {len(todo)} contracts with no text or scrambled text ({sum(id(d) in top for _, d in todo)} are the newest for their group)")
    start, done, better, sess = time.time(), 0, 0, requests.Session()
    with tempfile.TemporaryDirectory() as tmp:
        for g, d in todo[:limit]:
            if (time.time() - start) / 60 > BUDGET_MIN: break
            done += 1
            try:
                data, _, st = contracts.fetch_doc(sess, d["u"], None)
                if not data or data[:5] != b"%PDF-":
                    state["d"][d["h"]] = {"g": g, "err": f"not a PDF (HTTP {st})", "at": time.strftime("%Y-%m-%d")}; continue
                pdf = os.path.join(tmp, "doc.pdf"); open(pdf, "wb").write(data)
                old = text_of(d["h"]) or ""
                t, pages, n_ocr = read_pdf(pdf, os.path.join(tmp, "w"), vocab)
                shutil.rmtree(os.path.join(tmp, "w"), ignore_errors=True)
                s0, s1 = score(old, vocab), score(t, vocab)
                rec = {"g": g, "t": d.get("t", "")[:80], "pages": pages, "ocr_pages": n_ocr, "before": round(s0, 3), "after": round(s1, 3), "at": time.strftime("%Y-%m-%d")}
                if t.strip() and (not old.strip() or s1 > s0 + 0.02):
                    if not dry:
                        with gzip.open(DATA / "text" / f"{d['h'][:16]}.txt.gz", "wt", encoding="utf8") as f: f.write(t)
                    d["txt"] = True; d["ocr"] = True; d["pg"] = pages or d.get("pg")
                    rec["used"] = True; better += 1
                state["d"][d["h"]] = rec
                log(f"Full OCR {g} {d.get('t','')[:50]}: {pages} pages, {n_ocr} read by OCR, quality {s0:.2f} -> {s1:.2f}")
            except Exception as e:
                state["d"][d["h"]] = {"g": g, "err": str(e)[:120], "at": time.strftime("%Y-%m-%d")}
    if not dry:
        save("fullocr.json", state); save("contracts.json", con)
    left = len(todo) - done
    return [f"Full OCR: read {done} contract(s), text added or fixed for {better}; {left} still to do"]
