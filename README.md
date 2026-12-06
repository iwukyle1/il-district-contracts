# Illinois School District Contract Finder

Search one or many Illinois public school districts and get, for each:

- **Its posted union contracts** — teachers, paraprofessionals, custodial, clerical, transportation, food service — with the years each covers, the union, and whether it is current, expiring this school year (a bargaining year), or expired. Administrator contracts are listed too when a district posts them.
- **Links to its Illinois Report Card** (main page and per-student spending page).
- **Pupil-to-staff ratios** from the latest Report Card: teachers (elementary and high school), administrators, counselors, nurses, psychologists, social workers — each compared with the professional recommendation (ASCA 250:1, NASN 750:1, NASP 500:1, NASW/SSWAA 250:1) and the median Illinois district.
- **Money**: operating and instructional spending per pupil, average teacher and administrator salaries, Evidence-Based Funding percent of adequacy, tier, adequacy target per student, and gap.
- **Staff**: full-time counts of teachers, counselors, nurses, psychologists, social workers; teacher retention; class size and student demographics when ISBE's file has them.

Plus three tools for bargaining teams:

- **Compare side by side** — any set of districts in one table, best and worst values highlighted, with the Illinois median; download it as a spreadsheet (CSV) or print it.
- **Add comparable districts** — one click adds the five districts most like the last one picked (same type, closest enrollment, same county first).
- **Search contract language** — find words like “class size” or “sick leave bank” across every selected district's contracts, with the page number and a link to that page.
- **Recently posted or updated contracts** on the home page, also as a feed (`data/feed.xml`) anyone can follow in a feed reader.
- **Shareable lists** — the chosen districts are saved in the page address.

Created by Kyle Stern, President of West Suburban Teachers Union, Local 571.

## How it stays up to date (nobody has to touch it)

| What | Source | When |
|---|---|---|
| Union contracts: new, changed, or taken down | Each district's own website (Illinois law, 105 ILCS 5/10-20.44, requires districts with websites to post every contract with an exclusive bargaining representative) | Every week (Sunday night). Each document is re-checked; if the district replaced the file, the site shows it as “Updated” with the date |
| District website addresses | ISBE Directory of Educational Entities, then the NCES district directory; your fixes in `data/websites.csv` win | Weekly, before the contract check (each address re-verified yearly) |
| Ratios, spending, salaries, staffing | ISBE Illinois Report Card Public Data Set | Checked daily; downloads only when ISBE posts a new year (usually late October–November) |
| Funding adequacy | ISBE Evidence-Based Funding Full Calculation | Checked daily; changes once a year |

The site ships with real data already filled in: the 2026 Report Card ratios and staff counts and FY 2027 Evidence-Based Funding for all 850 districts. **Per-pupil spending, salaries and the contracts fill in on the first run** (step 4 below).

## One-time setup (about 10 minutes)

1. **Create a new repository** on GitHub, e.g. `il-district-contracts` (Public).
2. **Upload everything in this folder**, keeping the folder structure (`index.html`, `data/`, `scripts/`, `tests/`, `.github/`). On github.com: *Add file → Upload files*, then drag the folders in. (The `.github` folder is hidden on some computers — make sure it goes up; it holds the schedule.)
3. **Turn on the website**: *Settings → Pages → Build and deployment → Source: GitHub Actions*.
4. **Run it once now**: *Actions* tab → *Update data and publish* → **Run workflow**. The first run visits all ~850 district websites and takes 1–3 hours. After that it runs on its own.

Your site will be at `https://<your-github-name>.github.io/il-district-contracts/`. No API keys or secrets are needed.

## When the automatic search misses something

Districts post contracts in very different places (HR pages, “Transparency” pages, board packets, Google Drive, BoardBook). The weekly check follows the most likely links on each site, but it will miss some. Three easy fixes, all by editing a file on github.com:

- **Add a contract link by hand**: `data/contracts_manual.csv` — one line per contract: district, link, title, unit, union. Hand-added links are checked every week like the rest (and searched).
- **Fix a district's website address**: `data/websites.csv`.
- **Members can report problems**: the site's “report a problem” links open a short form in the repository's *Issues* tab.

To re-check just a few districts right away: *Actions → Update data and publish → Run workflow*, set *What to refresh* to `contracts` and list the district ids (the numbers in the site's address after `#d=`).

## If something goes wrong

- GitHub emails you when a run hits a problem (for example, ISBE renames a column). The site keeps the last good data meanwhile.
- `data/meta.json` lists the last run's problems (`errors`) and recent changes (`changes`). `rc_columns` there shows which ISBE column fed each figure; `data/rc_columns.txt` lists every column in ISBE's file.

## Files

- `index.html` — the website
- `data/` — everything the site shows (the scheduled runs rewrite these); `data/text/` holds contract text for the language search
- `scripts/update.py` — runs the refresh; `scripts/contracts.py` — website and contract finder; `scripts/reportcard.py` — ISBE Report Card and EBF
- `tests/test_offline.py` — offline checks (`python tests/test_offline.py`)
- `.github/workflows/update.yml` — the schedule

## Ideas for later

- Days of cash on hand and fund balance (ISBE Financial Profile / Annual Financial Report), to answer “the district can't afford it.”
- Property tax rates and equalized assessed value per pupil.
- Each district's salary schedule pulled out of the contract into a comparable table (BA start, MA top, steps).
- Superintendent and administrator compensation (the TRS/IMRF “over $150,000” postings).
- Teacher salary trends from ISBE's Teacher Salary Study.
