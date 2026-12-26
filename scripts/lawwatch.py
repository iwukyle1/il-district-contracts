"""Watch the official text of the state rules the site summarizes, so a summary never goes stale quietly.

For each rule in data/law/*.json, download the official page (Joint Committee on Administrative Rules copy on
ilga.gov), keep a fingerprint of its text, and when the text changes mark the summary "changed" with the date.
The site then shows a notice that the rule changed and links to the official text until the summary is
re-checked by hand (which resets "changed" and updates "checked")."""
import datetime as dt, hashlib, json, re
from pathlib import Path
from common import get, log

DATA = Path(__file__).resolve().parent.parent / "data"

def _text(html):
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"&nbsp;|&#160;", " ", t)
    return re.sub(r"\s+", " ", t).strip()

def update_lawwatch(meta=None, dry_run=False):
    out = []
    for p in sorted((DATA / "law").glob("*.json")):
        d = json.loads(p.read_text())
        d.setdefault("hash", {})
        changed = False
        for r in d.get("rules", []):
            try:
                txt = _text(get(r["url"]).text)
            except Exception as e:
                out.append(f"{p.name} {r['id']}: could not read the official text ({e})"); continue
            if len(txt) < 500:
                out.append(f"{p.name} {r['id']}: official page looked empty; skipped"); continue
            h = hashlib.sha256(txt.encode()).hexdigest()[:16]
            old = d["hash"].get(r["id"])
            if old and old != h:
                d.setdefault("changed", {})[r["id"]] = dt.date.today().isoformat(); changed = True
                out.append(f"{p.name} {r['id']}: OFFICIAL TEXT CHANGED, summary needs re-checking")
            d["hash"][r["id"]] = h
        d["watched"] = dt.date.today().isoformat()
        if not dry_run: p.write_text(json.dumps(d, ensure_ascii=False, indent=1))
        if not changed: out.append(f"{p.name}: no change in the official rules")
    for x in out: log("  " + x)
    return out
