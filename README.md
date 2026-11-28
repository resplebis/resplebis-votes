# Res Plebis: Congressional Vote Map

**https://votes.resplebis.com**: pick a state to see its senators and House members and
how each one voted on recent roll call votes. Editors highlight major votes; a topic
watchlist flags new votes automatically. Strictly the official record: no scores or ratings.

Editors: see **[EDITING.md](EDITING.md)**.

## How it works

```
GitHub Actions, every morning at 10:15 UTC (.github/workflows/update.yml)
  1. pipeline/update.py   fetch new roll calls, members, photos, bill details
                          → saved as JSON on the "data" branch
  2. pipeline/build.py    data + highlights.yml + topics.yml → static site in _site/
  3. deploy to GitHub Pages (custom domain votes.resplebis.com)
  4. pipeline/watchlist.py open a "watchlist" issue listing new votes on watched topics
Ticking a box in that issue runs .github/workflows/promote.yml → pipeline/promote.py,
which appends the measure to highlights.yml and republishes.
```

## Sources (official and free only)

| What | Source |
|---|---|
| House roll calls | Congress.gov API `/house-vote` (Library of Congress); bill titles from the Clerk's XML it links to. Falls back to the House Clerk's XML (`clerk.house.gov/evs/{year}/roll{n}.xml`) if the API is unavailable. |
| Senate roll calls | senate.gov LIS XML (`roll_call_lists/vote_menu_{c}_{s}.xml`, `roll_call_votes/vote{c}{s}/vote_{c}_{s}_{n}.xml`) |
| Members | [unitedstates/congress-legislators](https://github.com/unitedstates/congress-legislators) `legislators-current.json` (also maps Senate LIS ids to Bioguide ids) |
| Photos | Congress.gov member images, falling back to the unitedstates/images project (GPO portraits) |
| Bill titles and subjects | Congress.gov API `/bill`, `/bill/…/subjects`, `/bill/…/titles`, `/amendment` |
| Map shapes | [us-atlas](https://github.com/topojson/us-atlas) (U.S. Census Bureau boundaries, ISC license) |

The ProPublica Congress API is not used (it has shut down).

## Repository layout

| Path | What |
|---|---|
| `site/` | The page: `index.html`, `assets/app.js`, `assets/styles.css`, logos, font (Cormorant Garamond, SIL OFL; see `assets/fonts/OFL.txt`), map shapes |
| `pipeline/` | Python 3.12 scripts (PyYAML, Pillow) |
| `highlights.yml`, `topics.yml` | Editor-maintained lists |
| `data` branch | Normalized vote records (`votes/`), `members.json`, `bills/`, `amendments/`, `photos/`, `meta.json` |

The `data` branch is kept separate so a local clone of `main` stays small
(`git clone --single-branch --branch main …`).

## Running locally

```sh
pip install -r pipeline/requirements.txt
export CONGRESS_GOV_API_KEY=...            # optional; without it House votes come from the Clerk's XML
python pipeline/update.py --data ../votes-data --since 2026-11-01
python pipeline/build.py --data ../votes-data --out ../votes-site
python -m http.server --directory ../votes-site 8000
```

Keep the data and build folders outside any synced (OneDrive) folder.

## Data notes

- Vote codes: `Y` yea/aye, `N` nay/no, `P` present, `X` not voting; `O` (site only) = not in
  office at the time of the vote. Speaker-election votes keep the name cast.
- State tallies come from each vote record itself, so members who have since left office
  still count toward their state.
- Delegates and the resident commissioner do not appear in House roll calls.
- A new Congress begins Jan. 3 of odd years; the pipeline switches automatically and keeps
  checking the previous Congress for late corrections until Feb. 15.

© 2026 Res Plebis. RES PLEBIS™, the RP logo and THE PEOPLE'S BUSINESS™ are trademarks. All rights reserved.
