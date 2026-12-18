"""slim  Smaller copies of big data files for the web page (the full files stay for the scripts).

data/contracts_site.json = data/contracts.json without the fields only the weekly crawler needs
(HTTP cache headers and the last-seen date). The page loads it first and falls back to the full file.
"""
from common import load, save

DROP = {"lm", "et", "seen"}

def update_slim(meta, dry=False):
    c = load("contracts.json", {"d": {}})
    for v in c.get("d", {}).values():
        v["docs"] = [{k: x for k, x in d.items() if k not in DROP} for d in v.get("docs", [])]
    if not dry: save("contracts_site.json", c)
    return []
