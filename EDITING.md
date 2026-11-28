# Editor's guide: Res Plebis vote map

The site at **https://votes.resplebis.com** updates itself every morning from official
records. This guide covers the things an editor may want to do. Everything happens on
GitHub.com in a browser, signed in as **resplebis**. No software to install.

---

## 1. Highlight a vote

Highlights sit at the top of the page. Each one follows a measure through every roll call
vote on it, in both chambers. When a later vote happens on the same bill (for example the
House finally voting on a Senate-passed bill), it appears in the highlight automatically
the next morning.

There are three ways to add one:

**A. Tick a box in the morning email.** On mornings when new votes match your watched
topics, GitHub emails you an issue called "Watchlist: … new votes on your topics". Open
it on GitHub, tick the box next to any vote you want highlighted, and it goes live within
a few minutes. A reply on the issue confirms it.

**B. Ask Claude** in the "votes map" project to highlight something ("highlight the vote
on the BAAJA permitting bill"). Claude finds every roll call, including votes held under a
different bill number, and drafts a factual summary for your approval.

**C. Edit the list yourself.**
1. Open https://github.com/resplebis/resplebis-votes/blob/main/highlights.yml
2. Click the pencil icon (Edit this file).
3. Copy this block to the bottom of the file and fill it in:

   ```yaml
   - headline: Homeland Security spending bill
     short: DHS funding
     topic: ice
     track: [H.R. 7744]
     added: 2026-11-28
     summary: One to three plain-English sentences in Res Plebis's voice.
   ```

4. Click **Commit changes…** and then **Commit changes**. The site updates in about
   five minutes.

Tips:
- **track** takes every bill number the measure moves under. Congress often passes one
  bill's text inside another bill (BAAJA passed the Senate inside H.R. 2347), so list both
  numbers when that happens. Formats that work: `H.R. 2347`, `S. 5653`, `H.J.Res. 7`,
  `S.Con.Res. 33`, `H.Res. 852`.
- **topic** is optional. Use one id from the topic list below.
- **summary** is optional and appears on the site labeled "Res Plebis summary". The vote
  records themselves always show the official wording.
- To take a highlight down without deleting it, add a line `  hide: true` to it.
- Indentation matters: each field starts with two spaces, and each highlight starts with
  `- `. If something is off, the update stops with a message explaining which line to
  fix, and the site keeps showing the previous version.

## 2. Change the watched topics

Open https://github.com/resplebis/resplebis-votes/blob/main/topics.yml, click the pencil,
and add or remove words. Instructions are at the top of that file. Current topic ids:

| id | Topic |
|---|---|
| `ice` | Immigration & ICE |
| `israel` | Israel & Gaza |
| `war` | War powers & defense |
| `spending` | Spending & budget |
| `energy` | Energy & permitting |
| `health` | Health care & Medicaid |
| `food` | SNAP & food aid |
| `voting` | Voting rights & elections |
| `labor` | Labor & workers |
| `climate` | Climate & environment |
| `trade` | Tariffs & trade |

## 3. Run an update right now

Go to https://github.com/resplebis/resplebis-votes/actions/workflows/update.yml, click
**Run workflow**, then the green **Run workflow** button. It takes a few minutes.

## 4. If GitHub emails you that a run failed

- The site keeps showing the last good version, so readers are never shown broken data.
- Open the failed run from the email and read the red step. "Not published" means a typo
  in highlights.yml or topics.yml; the message names the line. "Some sources had problems"
  usually means Congress.gov or Senate.gov was briefly down; the next morning's run catches
  up on its own.
- If it fails two days in a row, ask Claude to look at it.

## 5. Keep in mind

- The Congress.gov API key is stored as an encrypted GitHub secret named
  `CONGRESS_GOV_API_KEY` (Settings → Secrets and variables → Actions). To replace it,
  open that page, click the pencil next to it, paste the new key and save.
- Vote data lives on the `data` branch of the repository, not in OneDrive.
- GitHub turns off scheduled runs in repositories with no activity for 60 days. The daily
  update counts as activity, so this only matters if updates have been failing for two
  months.
