"""slim  Smaller copies of big data files for the web page (the full files stay for the scripts).

data/contracts_site.json = data/contracts.json without the fields only the weekly crawler needs
(HTTP cache headers and the last-seen date), with the text hash shortened to the 16 characters the page uses. The page loads it first and falls back to the full file.
"""
from common import load, save

DROP = {"lm", "et", "seen"}

def update_slim(meta, dry=False):
    c = load("contracts.json", {"d": {}})
    for v in c.get("d", {}).values():
        v["docs"] = [{k: (x[:16] if k == "h" and isinstance(x, str) else x) for k, x in d.items() if k not in DROP}
                     for d in v.get("docs", [])]   # the page only needs the first 16 characters of the text hash
    if not dry: save("contracts_site.json", c)
    return []
