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

**The top set changes by itself every Monday morning.** Four highlights are shown at the
top; the others sit under **More highlights**, just below. Each week's four are chosen in
this order:
1. Any highlight you have pinned (see the tips below).
2. Highlights added that week, or with a new vote that week. The newest leads. If several
   were added on the same day, the one highest in the file goes first.
3. Highlights that have not been at the top yet, then the ones that have waited longest.

So adding a highlight puts it at the top right away, and every highlight gets its turn. A
highlight with nothing new for 90 days sits out once there are at least twelve newer ones.
The rotation reuses the list, so keep adding new votes to it: a list nobody adds to will
repeat every few weeks.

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
- To keep a highlight at the top every week, add a line `  pin: true`. Delete the line to
  let it take turns again.
- When a highlight has more than twelve roll calls, its amendment votes are counted on the
  card ("Plus 19 House votes on amendments") instead of listed. They stay in All votes.
- After a Congress ends (Jan. 3 of odd years), its bills are dead. A highlight still
  waiting on a chamber then says that the Congress ended without a vote. Bill numbers start
  again, so for older bills keep the line `congress: 119` in the highlight.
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

## 3. State legislatures ("Home State")

The state pages live at **https://votes.resplebis.com/states**: a U.S. map where open states
are in color and clickable, each leading to its own page (Maryland:
https://votes.resplebis.com/states/maryland, Virginia: https://votes.resplebis.com/states/virginia).
They work like the Congress page, with their own editor files.

**Open a state or change the rollout list.** Edit
https://github.com/resplebis/resplebis-votes/blob/main/states.yml. Each state has a
`status` (`open` or `next`) and a one-line `note`. States not listed show in gray as
"Planned". A state can be set to `open` only after Claude has built its data connection;
if it is set too early, the update stops with a message and the site keeps the previous
version.

**Highlight a Maryland bill.** Same three ways as for Congress:

- Tick its box in the **Maryland General Assembly** section of the morning watchlist email.
- Ask Claude ("highlight the Maryland vote on HB 1").
- Edit https://github.com/resplebis/resplebis-votes/blob/main/states/md/highlights.yml and
  add a block like this:

  ```yaml
  - headline: Limits on what utilities can charge customers for executive pay
    short: Utility pay limits
    topic: energy
    track: [HB 1]
    added: 2027-01-20
    summary: One to three plain-English sentences in Res Plebis's voice.
  ```

Maryland bill numbers look like `HB 1`, `SB 2`, `HJ 3` and restart every year, so the year in
`added` picks the session (add `session: 2027` to name another year). Most Maryland bills
have an identical "cross-filed" bill in the other chamber; the site follows it automatically,
so one number is enough.

**Change the Maryland topics.** Edit
https://github.com/resplebis/resplebis-votes/blob/main/states/md/topics.yml. It works like
`topics.yml`, except that `subjects` are the General Assembly's own subject terms, spelled as
on its bill pages. Current topic ids: `ice` (Immigration & ICE), `budget` (Budget & taxes),
`energy` (Energy & utilities), `environment`, `health` (Health care), `housing`,
`education`, `elections`, `safety` (Public safety & courts), `labor` (Labor & jobs).

**Good to know about the Maryland data.**

- Floor votes come from the General Assembly's official tallies, which are published only as
  PDF files. A tally is shown only when every name on it matches a lawmaker and the counts
  add up to the printed totals. A tally that cannot be read that way (for example a scanned
  copy) is held back: the morning run flags it once, and the page lists it under "Tallies not
  shown yet" with a link to the official copy. Nothing needs doing unless that vote matters to
  a story; then ask Claude to check it.
- Outcomes (Passed, Rejected and so on) are taken from the bill's official page, not worked
  out from the numbers.
- Quorum calls and ceremonial votes (honors and recognitions) are not listed.
- Until Jan. 13, 2027 the page shows the members serving now, plus who was elected in each
  district once the State Board of Elections makes the results official. From Jan. 13 it
  shows the new legislature as the General Assembly lists it.
- From January through April the site also updates each evening, so a day's votes appear
  that night. The watchlist email still comes once, in the morning.
- The email's state sections list only divided topic votes (at least 10% voted the other
  way), up to three per topic, closest first, with a line saying how many more are on the
  state's page. Votes on bills already in Highlights are always listed. Every vote stays on
  the site. Claude can change the 10% (`DIVIDED` in `pipeline/states_build.py`) or the three
  (`STATE_PER_TOPIC` in `pipeline/watchlist.py`). The Congress section is unchanged.

**Virginia** (https://votes.resplebis.com/states/virginia) works the same way, with its own
files: https://github.com/resplebis/resplebis-votes/blob/main/states/va/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/va/topics.yml (same topic ids as
Maryland). Differences worth knowing:

- Virginia's 100 House districts and 40 Senate districts are drawn separately, so the page has
  a House map and a Senate map. An address gives one delegate and one senator.
- Virginia has no cross-filed bills. A matching House and Senate bill on the same subject have
  different numbers; list both under `track:` if you want both followed, e.g. `track: [HB 1, SB 1]`.
- Special sessions number their bills separately: write `session: 2026s1` for 2026 Special
  Session I (the June 2026 budget session).
- In `topics.yml`, `subjects` are committee names (Virginia has no official subject list), for
  example `Public Safety` or `Education`. Most Virginia topics use `words` instead.
- Votes come from the Legislative Information System's data files, member by member. Many
  uncontested bills pass together in one "block vote"; it is listed once, with every bill in
  it, and appears on the highlight of any bill in it. Block votes are not on watchlist cards.
- The page covers the current two-year term, starting with the 2026 session. Both chambers are
  elected in November 2027; Claude needs to update the term before the 2028 session.

**D.C. Council** (https://votes.resplebis.com/states/dc) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/dc/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/dc/topics.yml (same topic ids).
Differences worth knowing:

- One chamber, 13 members: 8 ward members (on the map) and 5 elected citywide (four at-large
  members and the Chairman), listed with every vote. An address gives a resident all six.
- Legislation numbers include the Council Period, so `track:` needs no session:
  `track: [B26-0123]` or `track: [PR26-0456]`. Emergency, temporary and permanent versions of
  a measure have different numbers; list each one you want followed.
- Votes come from the Council's LIMS data service, which needs the developer key saved in
  GitHub as `DC_LIMS_API_KEY`. If the key stops working, the run flags it and the page keeps
  the votes it has. The key belongs to whoever registered it at lims.dccouncil.gov.
- Most Council votes are voice votes, but LIMS records each member's vote; each vote says
  whether it was a voice vote or a roll call. Consent-agenda items are listed but are not
  watchlist cards or email items. Ceremonial resolutions (CER numbers) are not listed.
- Council Period 27 (from Jan. 2, 2027) is picked up automatically. Before Period 28 (2029), Claude
  needs to extend the term in `pipeline/state_dc.py`; the daily run flags it if not.

**Delaware** (https://votes.resplebis.com/states/delaware) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/de/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/de/topics.yml (same topic ids).
Differences worth knowing:

- Like Virginia, the 41 House and 21 Senate districts are drawn separately: House and Senate maps,
  and an address gives one representative and one senator.
- Bill numbers restart with each General Assembly, so `session:` is the Assembly number:
  `session: 153` (2025-2026) or `session: 154` (2027-2028). A substitute is its own number,
  written as on the bill page: `track: [HS 1 for HB 5]`.
- Votes come from the General Assembly's website, bill by bill: each bill's roll calls and each
  member's vote. A roll call is shown only when every name matches a member and the votes add up
  to its totals; otherwise it is listed under "Votes not shown yet" with a link to the official PDF.
- Delaware roll calls do not say which step they were (they are nearly all passage votes); each
  shows the share of votes it needed. Senate confirmation votes are not included yet.
- Ceremonial resolutions (titles that honor, recognize, commemorate, congratulate or mourn, or
  that designate a day, week or month, unless they also urge, declare, support or propose
  something) are not listed when fewer than 10% voted no; a divided vote is always listed.
- The page shows the 153rd General Assembly (2025-2026) and the 154th (from 2027).

**New Jersey** (https://votes.resplebis.com/states/new-jersey) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/nj/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/nj/topics.yml (same topic ids).
Differences worth knowing:

- Like Maryland, one map serves both chambers: each of the 40 districts elects one senator and
  two members of the General Assembly.
- Bill numbers are written as the Legislature writes them, with no space: `track: [A4071]`,
  `track: [S3521]`, `track: [ACR12]`. A bill's identical bill in the other house is followed
  automatically. Numbers restart with each two-year Legislature, so `session:` is the
  Legislature's number or a year in it: `session: 222` (2026-2027) or `session: 223` (2028-2029).
- Votes come from the Legislature's public data downloads (every member's vote, updated daily).
  Each roll call is shown only when every name matches a member and every member's vote matches
  the vote list on the bill's official page; otherwise it is listed under "Votes not shown yet"
  (usually for a day, when the bill page has not caught up).
  For about 10 roll calls, the bill's history line gives different totals (members can change
  their vote after the roll call); those show both sets of numbers.
- Ceremonial resolutions (titles that start by honoring, recognizing or commemorating, or that
  designate a day, week or month, unless they also urge, declare, support or propose something)
  are not listed when fewer than 10% voted no; a divided vote is always listed. Committee votes
  are not listed. Motions to table show the totals but no outcome, because the official history line for
  them gives only the totals.
- The page shows the 222nd Legislature (2026-2027). Both houses are elected in November 2027;
  before the 223rd takes office in January 2028, Claude needs to update the term in
  `pipeline/state_nj.py`.

**Pennsylvania** (https://votes.resplebis.com/states/pennsylvania) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/pa/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/pa/topics.yml (same topic ids).
Differences worth knowing:

- Like Virginia and Delaware, the 203 House and 50 Senate districts are drawn separately: House
  and Senate maps, and an address gives one representative and one senator.
- Bill numbers are written like `track: [HB 407]` or `track: [SB 64]`; a bill keeps its number in
  both chambers. Numbers restart each two-year session, so `session:` is a year of the session:
  `session: 2025` (2025-2026) or `session: 2027` (2027-2028).
- Votes come from each roll call's official page, which links every member to their official
  page. A roll call is shown only when the member-by-member votes add up to the totals printed on
  it; otherwise it is listed under "Votes not shown yet". Outcomes (Passed, Concurred, Adopted…)
  come from the bill's official history line with the same date and totals.
- "Uncontested calendar" roll calls adopt several resolutions or bills in one vote; they are shown
  as one vote on all of them. Not listed: attendance roll calls ("master roll call"), ceremonial
  resolutions (honors, recognitions, commemorative days) when fewer than 10% voted no, and votes
  not tied to a bill (confirmations, recesses, journal approvals, rule suspensions). Votes that
  organize a chamber, such as electing the Speaker, are listed. Motions show only their totals.
- The General Assembly does not publish members' email addresses; the page shows their Capitol
  office and phone. New members take office on Dec. 1 after an election; the page switches when
  the official member list does.

**New York** (https://votes.resplebis.com/states/new-york) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/ny/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/ny/topics.yml (same topic ids).
Differences worth knowing:

- Like Virginia and Pennsylvania, the 150 Assembly and 63 Senate districts are drawn separately.
- Bill numbers are written like `track: [S1234]` or `track: [A2612]`. A New York bill usually has
  a Senate number and an Assembly number (one is "substituted" for the other before the final
  vote), so list both: `track: [S1234, A2612]`. `session:` is a year of the two-year session:
  `session: 2025` (2025-2026) or `session: 2027` (2027-2028).
- Senate votes, members and bills come from the Senate's Open Legislation service, which needs
  the free key in the GitHub secret `NY_OPENLEG_API_KEY`. If the key stops working, the daily run
  flags it and the page keeps the votes it has. Assembly votes come from the Assembly's website and
  are checked against the Yea/Nay totals printed on each vote.
- Party is not shown: neither source lists it, and New York candidates can run on several lines.
- Members elected in November take office on Jan. 1.

**North Carolina** (https://votes.resplebis.com/states/north-carolina) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/nc/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/nc/topics.yml (same topic ids).
Differences worth knowing:

- Like Virginia and Pennsylvania, the 120 House and 50 Senate districts are drawn separately.
- Bill numbers are written like `track: [HB 307]` or `track: [SB 266]`; a bill keeps its number in
  both chambers. `session:` is a year of the two-year session: `session: 2025` (2025-2026) or
  `session: 2027` (2027-2028).
- **Titles change.** The General Assembly often replaces a bill's contents, and its title, after one
  chamber has voted. For example, the House voted on HB 192 as "Salary Adjustments and Budget
  Offsets"; the bill's title today is "Defund Planned Parenthood & Cost Transparency". Every vote
  shows the title printed on its own roll call, and says so when the bill's title today is
  different. If you highlight such a bill, votes taken under another title keep that title instead of
  your headline and topic. Before writing a highlight, check what each vote was on.
- Most bills have one recorded vote per chamber, on second reading; the third reading is usually by
  voice. "Motion not to concur" means a Yea was a vote against accepting the other chamber's changes.
- A roll call is shown only when every name matches one member serving that day and the votes add
  up to the official totals; otherwise it is listed under "Votes not shown yet". Not listed: voice
  votes, resolutions honoring someone (when fewer than 10% voted no), and Senate roll calls not tied
  to a bill.
- Members may change a vote with the chamber's permission, so each vote is read again a week later.
- The General Assembly's site hides email addresses from automated readers; the page shows each
  member's office and phone, and links to their official page. Members elected in November take
  office on Jan. 1; the page switches when the official member list does.

**South Carolina** (https://votes.resplebis.com/states/south-carolina) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/sc/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/sc/topics.yml (same topic ids).
Differences worth knowing:

- Like North Carolina, the 124 House and 46 Senate districts are drawn separately.
- Bill numbers are written like `track: [H. 3309]` or `track: [S. 62]`; a bill keeps its number in
  both chambers. `session:` is a year of the two-year session: `session: 2025` (2025-2026) or
  `session: 2027` (2027-2028).
- Votes come from the official daily House and Senate Journals, which print the name of every member
  who voted. A roll call is shown only when every name matches one member serving that day and the
  names add up to the printed totals; otherwise it is listed under "Votes not shown yet". Journals
  are corrected after they are posted, so each one is read again after 2, 7, 45 and 100 days.
- A member the Journal does not name on a vote shows as "No vote recorded". That can mean absent, on
  leave, presiding or abstaining.
- State law requires a roll call on each section of the yearly budget bill, so that bill has hundreds
  of votes (H. 4025 has more than 380). A highlight on it makes a very long card.
- "Motion to table" an amendment means a Yea was a vote to set the amendment aside.
- **Photos** are the General Assembly's official portraits (/images/members/current/{member}.jpg). Its
  robots.txt asks automated readers to stay out of /images/ and its vote history pages; the publisher
  decided to use the portraits anyway (read once each, and again only when the member list points to a
  new version). Nothing else in the closed folders is read, and votes still come from the Journals.
- Party is as the General Assembly lists it today. Its list of last session's members gives no party,
  so none is shown for members who have left.
- Representatives take office the Monday after the November election, so new members show as "Not in
  office" on votes from before then.

**Georgia** (https://votes.resplebis.com/states/georgia) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/ga/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/ga/topics.yml (same topic ids), and three
more files: `members.yml` (who holds each seat), `journals.yml` (where the votes come from) and
`titles.yml` (titles of rewritten bills).
Differences worth knowing:

- **Votes arrive late.** Georgia's website shows votes through a data service that needs a key, which
  the General Assembly has not given us. This page reads the official House and Senate Journals
  instead. They list every member's vote, but are published after the session: the 2026 files are
  dated July (House) and December (Senate). The page says so at the top.
- The update looks for each year's new Journals by itself from mid-April. If it reports that one was
  not found, or after a special session, add the Journal's address to
  https://github.com/resplebis/resplebis-votes/blob/main/states/ga/journals.yml (the steps are at the
  top of that file). Add each year's final "composite status" report there too: it has the bills'
  official names and outcomes.
- **Members are kept by hand.** When someone resigns or wins a special election, update
  https://github.com/resplebis/resplebis-votes/blob/main/states/ga/members.yml (the steps are at the
  top). Every seat needs a line in every term. The update compares the file with the House's own list
  and the Senate's seating chart and flags differences. It already has the members elected in November 2026, who take office Jan. 11, 2027.
- The 180 House and 56 Senate districts are drawn separately.
- Bill numbers are written like `track: [HB 111]` or `track: [SB 68]`; a bill keeps its number in both
  chambers. `session:` is a year of the two-year session (`session: 2025` or `session: 2027`), or
  `2026s1` for the special session of June 2026, whose bills end in EX (`track: [SB 3EX]`).
- **A bill can become something else.** A chamber sometimes replaces a bill's whole text while its
  number and official name stay. HB 14 is still officially about a state bread; the votes were on a
  state music office. Such votes show a title from the text voted on, and say so. If a vote's title
  does not fit its text, or leaves out a main part of it, add one to
  https://github.com/resplebis/resplebis-votes/blob/main/states/ga/titles.yml (the steps are at the
  top). Before writing a highlight, check what each vote was on.
- Bills that affect one county or city are usually passed many at a time, with one roll call. They show
  as "Block vote on N bills".
- A bill needs a majority of all the seats (91 in the House, 29 in the Senate), and some need
  two-thirds, so a bill can fail with more Yeas than Nays. The page says so on those votes.
- Photos are the official portraits the member pages show (/api/images/default-source/portraits/,
  named "last-first-member number.jpg"; they load without the data service's key). A portrait whose
  file name does not follow that pattern goes in PHOTO_FILE in pipeline/state_ga.py. No office or
  phone for senators: there is no open official list of them. Each member's card links to the
  official page.

**Florida** (https://votes.resplebis.com/states/florida) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/fl/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/fl/topics.yml (same topic ids).
Differences worth knowing:

- The 120 House and 40 Senate districts are drawn separately.
- Bill numbers are written like `track: [HB 1205]`, `track: [SB 4]` or `track: [HJR 1215]`. Leave out
  "CS/", which only means that a committee rewrote the bill. Numbers start again every year and in every
  special session: `session: 2026` is the 2026 regular session and `session: 2026F` is a special
  session, whose bill numbers end in the same letter, as the Legislature writes them (`track: [HJR 1-F]`).
- Often the same bill is filed in both chambers (companions) and only one is voted on. The other shows
  as "Set aside … for a companion bill that passed", with its number. Track the one that passed.
- Each vote shows the Legislature's own **official summary** of the bill. It describes the bill's latest
  version, so it may not fit a vote taken before the bill was changed; the page says so.
- Most amendments are decided by voice, which leaves no record of who voted how. Only recorded votes are
  listed.
- **Photos** are the official House and Senate portraits, credited under each one.
- The Senate's website asks automated readers to wait 10 seconds between pages, so on a busy day some
  votes can arrive a day later. The update says how many bills are still to open.
- A vote is shown only when every name matches one member serving that day and the votes add up to the
  official totals; otherwise it is listed under "Votes not shown yet". One House vote (HB 399, March 13,
  2026) stays there on purpose: its record names a member the House says took office 11 days later.
- The Senate's website sometimes replaces an old roll call's record with a later one under the same file
  name. Those votes are held back with "a different time or totals". Ask Claude to take them from the
  official Senate Journal, as was done for SB 7040 (Feb. 11, 2026) and SB 2506-E and SB 2508-E
  (May 12, 2026); the page then says where the vote came from.
- The House numbers every roll call, including attendance ("quorum") calls. Those are not votes on
  bills, so some numbers are missing from the list on purpose.
- After voters decide on a constitutional amendment, ask Claude to add the official result: the
  Legislature's website does not give it.

**Connecticut** (https://votes.resplebis.com/states/connecticut) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/ct/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/ct/topics.yml (same topic ids).
Differences worth knowing:

- The 151 House and 36 Senate districts are drawn separately.
- Bill numbers are written like `track: [HB 5001]`, `track: [SB 1]` or `track: [HJ 11]` (a joint
  resolution). House bills are numbered from 5001 and Senate bills from 1, and numbers start again every
  year: `session: 2026`. The November 2025 special session is `session: 2025s1`.
- Every roll call has an official record, posted the same day, with each member's vote. House records
  list members by surname only, so each name is matched to the member serving that day.
- What a vote was on (passage, an amendment or a motion) and its result come from the official House or
  Senate Journal for that day. The House Journal usually comes out the next day; the Senate Journal can
  take weeks. Until then a vote shows its totals and says the Journal is not out yet; it is filled in
  automatically. The Journal prints the roll call again, and the two must agree name by name.
- The Journal sometimes prints a roll call with another vote's time and totals, or under the wrong bill.
  The update then looks for the entry that fits: for an item the Journal placed on a consent calendar, that
  calendar's vote; otherwise the one entry under the bill's own heading on the same question with the
  result the official totals give. The vote then shows what it was on from that entry, its time and totals
  from the official record, and a note saying so. For example, the Senate's 42 roll calls of April 8, 2026
  at 4:14 p.m. (nominations on that day's consent calendar) are 36-0 on their records, but the Journal
  prints the consent calendar vote as 32-3 at 3:53 p.m. When no entry fits, the vote shows its official
  totals and a note.
- Senate records from 2025 name the question ("ADOPT SENATE AMD A LCO 8971"), but the label is sometimes
  left over from the vote before. When the Journal says that amendment was decided by voice vote, or lists
  the item on the consent calendar, the page follows the Journal and says so. Other disagreements are
  shown from the record, with a note. When the record and the Journal give an amendment different LCO
  numbers, the page shows both. When the Journal's sentence names a different bill (a misprint), the page
  says which bill the record is for.
- Each vote shows the bill's **Statement of Purpose**, the General Assembly's own description. It is
  written for the bill as printed, so when an amendment was adopted on the floor the page says it may not
  describe the bill as passed.
- **Photos** come from the four caucus websites (House and Senate, Democratic and Republican), because the
  General Assembly's own website asks automated readers not to copy its photos. They are read about once
  a week (pipeline/ct_caucus.py) and used only when the caucus names the same member for that district.
- **Contact:** Senate Democrats publish no email addresses, only an email form on their caucus website;
  their cards link to that form. No other party or caucus websites are linked.
- **Seat changes:** the Legislator Database lists only who serves today, so the members who left and the
  dates each new member was sworn in are written in pipeline/state_ct.py (CHANGES). After a resignation
  or special election, House votes naming the new member are held back ("matches no member serving that
  day") until Claude adds the date the member was sworn in.
- A vote is shown only when every name matches one member serving that day, every member serving that
  day is listed, and the votes add up to the official totals; otherwise it is listed under "Votes not
  shown yet".
- Not listed: roll calls whose record names no bill or resolution (such as some appeals of the chair's
  ruling), and roll calls cut short. Twice in 2026 the Senate took a vote again minutes later because
  fewer than half the senators had voted the first time; only the vote taken again is shown, so no one
  appears "absent" from a vote that was not completed.
- A bill counts as "Passed by both chambers" only when both passed the same version: if the second
  chamber amended it and the first never agreed, or a chamber reconsidered its vote, the status says so,
  and a reconsidered vote carries a note.
- New files are found through the General Assembly's FTP server, which often fails to answer GitHub's
  servers. A list that cannot be read is tried again the next morning (nothing saved is lost); the run
  reports it only after three days without a good read. Lists for past years are read once a week.
- The website (cga.ct.gov) sends its security certificate without the intermediate certificate that
  links it to GoDaddy's root. Browsers fill it in on their own; the update supplies it from
  pipeline/certs/, so the site is still fully checked. If GoDaddy's certificate changes, ask Claude to
  replace that file.

**Rhode Island** (https://votes.resplebis.com/states/rhode-island) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/ri/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/ri/topics.yml (same topic ids).
Differences worth knowing:

- The 75 House and 38 Senate districts are drawn separately.
- Bill numbers are written like `track: [H 7183]` or `track: [S 2260]`. Bills and resolutions share one
  series of numbers in each chamber, and numbers start again every year: `session: 2026`.
- Votes come from the General Assembly's floor-vote website (votes.rilegislature.gov), usually posted the
  same day. It names members by surname only, so each name is matched to the member serving that day. The
  presiding officer ("Mr. Speaker", "Madam President") is matched by date, from the list in
  pipeline/state_ri.py (CHAIRS).
- What a vote was on and its result come from the official House or Senate Journal for that day, whose
  lists of yeas and nays must agree with the vote website name by name. Until the Journal is out (usually
  a few days; the last day of a session waits until the next sitting), a vote shows its totals and says
  so; it is filled in automatically. When the Journal names different members with the same totals, the
  vote is listed under "Votes not shown yet". When the Journal does not print the roll call, the vote shows
  its totals and a note if its vote page says what it was on (for example, when the House took a vote again
  a minute later and the Journal kept the first); otherwise it is listed under "Votes not shown yet".
- The House passes uncontested bills together on a consent calendar: one vote, listing every bill. The
  Senate's consent calendar pages do not name the bills, so those votes appear once the Senate Journal is
  out.
- A House rule lets an absent representative vote by proxy. The vote website shows these as ordinary
  votes; a note says so where the House Journal records it.
- Not listed: attendance roll calls, votes on nominations and appointments, votes approving the Journal,
  and voice votes (no names are recorded).
- Each vote shows the bill's **Explanation by the Legislative Council**, the General Assembly's own
  summary of the bill's newest text, and "Became law" with its public law chapter from the Office of Law
  Revision. Committee steps are not shown: the bill status website (status.rilegislature.gov) asks
  automated readers not to use it. Each bill links to its official text.
- Photos are the General Assembly's official photos, credited. Phone numbers are the ones the General
  Assembly lists for each member.
- **Seat changes:** the member list shows only who serves today, so the members who left and the dates
  each new member took office are written in pipeline/state_ri.py (CHANGES). After a resignation or
  special election, votes naming the new member are held back ("matches no member serving that day")
  until Claude adds the date the member was sworn in. House District 31 is vacant until Jan. 5, 2027.
- The members elected Nov. 3, 2026 take office Jan. 5, 2027. Until then the page shows the members
  serving now; new names in the member list are added when the new term begins.

**Massachusetts** (https://votes.resplebis.com/states/massachusetts) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/ma/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/ma/topics.yml (same topic ids).
Differences worth knowing:

- The 160 House and 40 Senate districts are drawn separately and known by name ("10th Bristol",
  "Plymouth and Barnstable"), not by number.
- The Legislature (officially the General Court) sits for two years and numbers its bills once for both:
  the 194th General Court is 2025 and 2026. Bill numbers are written like `track: [H.5700]` or
  `track: [S.2726]`, with `session: 2025` or `session: 2026` (either year of the 194th).
- Votes come from each roll call's official tally sheet. House sheets name members by surname (with an
  initial where two share one), so each name is matched to the member serving that day; the Speaker is
  "Mr. Speaker". Senate sheets name those voting yea and nay (the early 2025 sheets also the absent and
  any who answered "present"); every other senator serving that day is shown as not voting. The Senate's
  yeas and nays must also agree, name by name, with the Legislature's data service.
- Each vote's result (and the day of each Senate roll call) comes from the bill's official history. Until
  the history records it, a vote shows its totals and says so.
- Votes on a numbered floor amendment show the amendment's title and sponsor from the data service.
- Not listed: quorum calls, the Senate's election of its President, and voice votes (no names are
  recorded). Committee votes are not included.
- A roll call on a bill the Senate or House then reprinted under a new number ("Reprinted as amended, see
  S18") is shown under the number on the tally sheet; its result comes from the new number's history.
- Photos are the official portraits on each member's profile page (/Legislators/Profile/400/{code}.jpg).
  Phone numbers and State House rooms are the Legislature's.
- **Seat changes:** the data service lists everyone who served, without dates, so the dates each member's
  service began or ended are written in pipeline/state_ma.py (CHANGES), from the House and Senate
  Journals. After a resignation or special election, votes naming the new member are held back ("matches
  no member serving that day") until Claude adds the date the member was sworn in. Once a week the update
  also compares the members shown as serving with the Legislature's own lists of current members
  (malegislature.gov/Legislators/Members/House and /Senate) and reports any difference.
- The members elected Nov. 3, 2026 take office as the 195th General Court on Jan. 6, 2027. The page
  switches to them once the data service lists them; the 2025-2026 votes stay on the page.

**Maine** (https://votes.resplebis.com/states/maine) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/me/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/me/topics.yml (same topic ids).
Differences worth knowing:

- The 151 House and 35 Senate districts are drawn separately and numbered. The House also seats
  non-voting representatives of Maine's tribal nations, who have no district and are not on the map.
- A Legislature sits for two years and numbers its bills once for both: the 132nd Legislature is 2025
  and 2026. Bills are known by their Legislative Document number, written like `track: [LD 210]`, with
  `session: 2025` or `session: 2026` (either year of the 132nd). Orders and papers without an LD
  number work too: `HP 130`, `SP 5`, `HO 8`, `HR 1`. A single roll call is written like
  `votes: [House 2026 #600]`: the year and the roll call number on the Clerk's sheet (numbers run through
  both years of a Legislature).
- Votes come from the official data behind the Legislature's Bill Tracker, which records each roll call
  and every member's vote. Each House vote links to the House Clerk's roll call sheet (a PDF); each
  Senate vote links to the Legislature's roll call page.
- A vote is shown only when every member it lists was serving that day, every member serving that day
  is listed, and the members' votes add up to the recorded totals. Anything else is held back and listed
  at the bottom of the page.
- Each vote says what it was on (a committee report, passage to be engrossed, enactment, an amendment,
  a veto override). When a motion needed more than a simple majority (an emergency law, a bond issue, a
  veto override), the vote says how many yes votes it needed. Votes on an amendment show the amendment's
  sponsor.
- Where a bill ended up comes from the Legislature's records: the chapter of law it became (cited the
  Maine way, "Public Law 2025, chapter 640", for both years of the 132nd), or, from the bill's official
  history, a sustained veto, an accepted Ought Not to Pass report, a disagreement between the chambers,
  or dying when the Legislature adjourned.
- Every House vote was checked member by member against the Clerk's roll call sheet, and every Senate
  vote through May 29, 2025 against the Senate's printed Legislative Record (published only that far).
  Where the records disagree, the vote carries a note saying so; for the House the page follows the
  Clerk's sheet. These are written in pipeline/state_me.py (CORRECTIONS).
- Not listed: votes taken by voice (no names are recorded), the Senate's votes on the governor's nominees
  (including motions to table them or send them to committee), and a few procedural roll calls not tied
  to any bill or order (a motion to adjourn, to suspend a House rule), which the Legislature's vote data
  leaves out (the House Clerk's sheets for them are at
  https://legislature.maine.gov/house/house/Documents/RollCallPDF). Committee votes are not included.
- Photos are the Legislature's official portraits, credited to the Maine House of Representatives and
  the Maine Senate. Phone numbers and email addresses are the Legislature's.
- **Seat changes:** the House's member list marks a representative who resigned or died, and the update
  reads the date from that member's page. A member who arrives mid-term (after a special election) is
  counted from the first member list or roll call that names them, so no earlier vote leaves the page, and
  the update reports a problem until their first day is written in pipeline/state_me.py (CHANGES, with
  `"leg": 133` for the 133rd Legislature). A senator who leaves, or any member who drops off the lists
  without a date, is also reported: add their last day to CHANGES the same way; until then, votes that do
  not list them are held back.
- Leadership posts (Majority and Minority Leader) are shown once the House's list of current members
  names both parties' leaders.
- The 133rd Legislature, elected Nov. 3, 2026, took office Dec. 2, 2026; its first regular session
  opens Jan. 6, 2027. The 2025-2026 votes stay on the page with the members who cast them.
- legislature.maine.gov asks automated readers not to use its older bill status pages (LawMakerWeb), so
  the update never reads them; the page only links readers to them. The Legislature's older address,
  www.mainelegislature.org, asks AI tools not to read it, and the update never uses it.

**Vermont** (https://votes.resplebis.com/states/vermont) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/vt/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/vt/topics.yml (same topic ids).
Differences worth knowing:

- The 109 House districts and 16 Senate districts are drawn separately and known by name
  (Chittenden-2, Windsor-Orange-1, Chittenden-Southeast). Many House districts elect two
  representatives, and Senate districts elect one to three senators; the district panel lists each
  member's vote by name.
- A General Assembly sits for two years and numbers its bills once for both: 2025 and 2026 are the
  2025-2026 biennium. Bills are written the Legislature's way, like `track: [H.454]` or `track: [S.71]`,
  with `session: 2025` or `session: 2026` (either year). Resolutions work too: `J.R.S.56`, `J.R.H.3`,
  `H.C.R.100`, `S.R.5`, and proposals of amendment to the Vermont Constitution: `PR.2`.
- The Journals do not number roll calls, so a single roll call is written like
  `votes: [House 2026-05-29 #2]`: the chamber, the date of the day's Journal and its place among that
  day's roll calls (the second roll call printed in the House Journal of May 29, 2026).
- Votes come from the House and Senate Journals (PDFs), which print every roll call with the question,
  the result, the Yeas and Nays, and each member's vote. Each vote links to its page of the Journal.
  The Legislature's own roll call feeds are closed to automated readers by its robots.txt, so the update
  never reads them, and it waits 31 seconds between requests, as the site asks. Because of that wait, a
  day's new Journals, bills and member pages can take a few days to catch up after a busy week.
- A vote is shown only when every name in the Journal's lists matches one member, the names add up to
  the printed Yeas and Nays, and every member serving that day is named. Anything else is held back and
  listed at the bottom of the page. The Speaker usually presides and does not vote, and the House
  Journal does not list her; those votes say so. The Senate lists its presiding senator as not voting.
- Each vote says what it was on (third reading, passage, an amendment or proposal of amendment,
  concurrence, a Committee of Conference report, a veto override, a motion to suspend the rules). When
  a motion needed more than a majority, the vote says how many yes votes the Journal records as required.
- Where a bill ended up comes from the Legislature's lists of Acts and vetoed bills and from the bill's
  page: the Act it became (whether the governor signed it, let it become law without signing, or it
  passed over a veto), a veto, or the last recorded action.
- Not listed: votes taken by voice (most votes in Vermont; no names are recorded), the Senate's votes on
  the governor's nominees, and committee votes.
- Photos are the Legislature's official portraits: their addresses are read from each member's page
  (a few pages a day, about monthly), the portraits saved in states/vt/photos. Phone numbers and email
  addresses are from the same pages.
- **Seat changes:** the Legislature's member lists give the day a member left ("Resigned June 19,
  2025"). A member appointed to fill a seat is counted from the first roll call that names them, so no
  earlier vote leaves the page; the day they took the oath is written in pipeline/state_vt.py (CHANGES)
  from the Journals. If a roll call is held back because it names someone not yet on the lists, or
  leaves out someone who has left, Claude adds the date to CHANGES.
- The General Assembly elected Nov. 3, 2026 takes office Jan. 6, 2027. The page switches to its members
  once the Legislature lists them; the 2025-2026 votes stay on the page with the members who cast them.

**New Hampshire** (https://votes.resplebis.com/states/new-hampshire) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/nh/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/nh/topics.yml (same topic ids).
Differences worth knowing:

- The House has 400 seats in 203 districts, known by county and number (Belknap 6); most elect several
  representatives. 39 of them are floterial districts, laid over two or more smaller districts (Belknap 8
  covers Belknap 3 and 4). The map draws the smaller districts; each is shaded by its own representatives
  and those of any floterial district over it, and its panel lists both. The 24 Senate districts are drawn
  separately.
- Bills are numbered by year, like `track: [HB 2]` or `track: [SB 295]` with `session: 2025`. Leave off the
  letters the General Court adds after some numbers (SB 20-FN is SB 20). A 2025 bill kept in committee into
  2026 is listed under 2026, so use `session: 2026` for it. Resolutions and constitutional amendments work
  too: `HR 6`, `HCR 2`, `HJR 1`, `CACR 1`.
- A single roll call is written like `votes: [House 2025 #36]`: the year and the roll call number on the
  General Court's roll call page (numbers start again each year in each chamber).
- Votes come from the General Court's roll call pages, which list every member with their vote. A vote is
  shown when every name matches one member and the Yeas and Nays add up to the printed totals; anything else
  is held back and listed at the bottom of the page. Each vote says what the motion was (Ought to Pass,
  Inexpedient to Legislate, Table, a floor amendment, Concur, a Committee of Conference report, a veto
  override) and whether it was adopted, from the bill's docket.
- Not listed: votes by voice or by division (a count without names), roll calls not tied to a bill (the
  House rules, for example), and committee votes. Leadership posts are not shown: the General Court's
  member files do not list them. Each vote names the member who presided.
- Photos are the General Court's official portraits (/house/images/memberpics/{member}.jpg for
  representatives, /senate/images/senators/{district}.jpg for senators); a representative with no
  portrait there yet is tried again after a month. Phone numbers and email addresses are from the
  General Court's member file.
- Seat changes need no editing: a member is counted from the first roll call that lists them to the last.
- The General Court elected Nov. 3, 2026 took office Dec. 2, 2026. Until its member lists change, the page
  shows the 2025-2026 members, with a note; the 2025-2026 votes stay with the members who cast them.
- gc.nh.gov asks automated readers to wait 11 seconds between requests; the update waits 12, so a busy week
  can take a few days to catch up.

**West Virginia** (https://votes.resplebis.com/states/west-virginia) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/wv/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/wv/topics.yml (same topic ids).
Differences worth knowing:

- The 100 House districts elect one delegate each; the 17 Senate districts elect two senators each, with
  overlapping four-year terms. The House and Senate districts are drawn separately.
- Bills are numbered by session: 2025's House bills run from HB 2001 and 2026's from HB 4001. Write them
  like `track: [HB 2024]` with `session: 2025`; an extraordinary session is `2025s1`, `2026s2` and so
  on. Resolutions work too: `HR 2`, `HCR 13`, `SCR 3`, `HJR 7`, `SJR 9`. A single roll call is written
  like `votes: [House 2025 #36]`: the year and the number printed on the record ("RCS# 36"; numbers start
  again each session in each chamber).
- Votes come from the roll call records the Legislature posts as PDFs, which list every member's vote:
  Yea, Nay, Not voting (absent or did not vote; the House record lists them together) or Excused. The
  Legislature's list of roll calls on bills says what most votes were on; it leaves some out, so the
  House's records are read by number and the Senate's by date.
- A vote is shown only when every name on it matches one member serving that day, every member serving
  that day is on it once, and each group adds up to the totals printed on it. Anything else is held back
  and listed at the bottom of the page.
- Where the Legislature's list and the roll call record disagree about the outcome, the page follows the
  record and prints a line in the update's log.
- Every vote was also compared, name by name, with the House and Senate Journals. Where a Journal and the
  roll call record disagree about how a member voted (five roll calls in 2025-2026), the vote is held back
  with the reason (pipeline/state_wv.py, DISAGREE). Where only the Journal's own lists and counts disagree
  with each other and its yea and nay counts match the record, the vote is shown as the record has it.
- Votes to make a bill effective from passage say they need two-thirds of the members elected (67 of 100,
  23 of 34); votes to dispense with the constitutional rule say they need four-fifths of those present.
- Not listed: votes by voice, roll calls not tied to a bill (quorum calls, rulings of the chair) and
  committee votes.
- Photos are the Legislature's official portraits, from the House and Senate rosters. Email addresses
  and phone numbers are the Legislature's.
- **Seat changes:** the Legislature's rosters show only the members serving now. Members who left during
  2025-2026 are written in pipeline/state_wv.py (PAST), and the first day of members appointed to fill a
  seat in JOINED: the day they took the oath, from the Clerk's announcements in the Journals where there
  is one, otherwise the 2025-2026 Manual, the Membership Directories and the Legislature's announcements.
  A member sworn in after that day's roll calls is counted from the next day they sat (FIRST_VOTE). A member who appears on the roster later is counted from the first day the update sees
  them, and the update reports it until the day they took office is added.
- Members elected Nov. 3, 2026 took office Dec. 1, 2026; the 2027 regular session opens Jan. 13, 2027.
  The page shows the new members once the Legislature's rosters list them; the 2025-2026 votes stay on
  the page with the members who cast them.
- The update reads only www.wvlegislature.gov, one page at a time, and stays out of the folders its
  robots.txt closes.

**Ohio** (https://votes.resplebis.com/states/ohio) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/oh/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/oh/topics.yml (same topic ids).
Differences worth knowing:

- The 99 House and 33 Senate districts are numbered; each Senate district is made of three House
  districts. The map shows them separately.
- A General Assembly sits for two years and numbers its bills once for both: the 136th is 2025 and 2026.
  Bills are written like `track: [HB 96]` with `session: 2025` (the first year of the General Assembly).
  Resolutions and constitutional amendments work too: `HR 244`, `SCR 3`, `HJR 1`. The records do not
  number roll calls, so single votes cannot be listed under `votes:`; track the bill instead.
- Votes come from each bill's Votes tab on the Legislature's website, which lists the members who voted
  yea and nay on passage, concurrence, conference reports, veto overrides and resolutions. Votes on
  amendments and other motions are printed only in the House and Senate Journals and are not listed.
  Committee votes are not included.
- The record lists only yeas and nays. A member serving that day who is on neither list is shown as
  "not voting".
- A vote is shown only when every name on it matches one member serving that day, no one is listed
  twice, and the names add up to the printed totals. Anything else is held back and listed at the bottom
  of the page.
- What each vote was on ("Passed", "Concurred in Senate amendments", "Conference report agreed to") and
  where the bill ended up (signed, vetoed, became law over a veto, the latest step) come from the bill's
  history on the same website.
- Every vote was checked member by member against the House and Senate Journals before the page opened.
  Where a bill's vote page and the Journal disagree, the vote is held back with the reason
  (pipeline/state_oh.py, DISAGREE).
- Photos are the official portraits from the House and Senate member directories (ohiohouse.gov,
  ohiosenate.gov, read once a week), matched by district and checked against the member's last name.
  Each member links to their House or Senate page for contact details.
- **Seat changes:** members who joined or left during the 136th General Assembly are written in
  pipeline/state_oh.py (CHANGES), from the resolutions that filled each seat and the members'
  resignations. When the Legislature's member list stops showing a member, or shows a new one, the update
  reports a problem and counts them from or to that day until Claude adds the right date to CHANGES.
- The 137th General Assembly, elected Nov. 3, 2026, takes office Jan. 1, 2027. The page switches to its
  members once the Legislature's data lists them; the 2025-2026 votes stay on the page.
- codes.ohio.gov asks automated readers to stay out, and the update never reads it.

**Kentucky** (https://votes.resplebis.com/states/kentucky) has its own
https://github.com/resplebis/resplebis-votes/blob/main/states/ky/highlights.yml and
https://github.com/resplebis/resplebis-votes/blob/main/states/ky/topics.yml (same topic ids).
Differences worth knowing:

- The 100 House and 38 Senate districts are numbered separately and do not nest, so the map shows one
  chamber at a time.
- Kentucky starts its bill numbers again every year. Bills are written like `track: [HB 1]` with
  `session: 2026`. Joint and concurrent resolutions work too: `HJR 50`, `SCR 9`. A special session is
  written `2027s1`. Single votes are listed like `votes: [House 2026 #134]` or
  `[Senate 2026 #3863]`: the number printed after "RCS#" (House) or "RSN#" (Senate).
- Votes come from the vote history the General Assembly publishes with each bill, which names every
  member on every roll call. Each vote links to it. Committee votes and voice votes are not included.
  Nor are the Senate's confirmations of appointments. One chamber's own resolutions are read too when they
  are not ceremonial: in 2026 the House took recorded votes on HR 124 (articles of impeachment) and
  HR 141 (a censure).
- In 2025 the House printed votes to override a veto as "Final Passage". The page calls them veto
  overrides, because the bill's page says the veto was overridden with the same count that day.
- A vote is shown only when every printed name matches one member serving that day, no one is listed
  twice, and the names add up to the printed totals. Passage votes are then compared with the list of
  actions on the bill's page. Anything that does not agree is held back and listed at the bottom of the
  page.
- Two votes from 2025 cannot be shown by member: the Senate's agreement to House changes on SB 1 (37 to 0,
  March 14) and SB 4 (33 to 4, March 13). The bills' pages give the counts, but the published vote histories
  leave those roll calls out. They stay listed at the bottom of the page.
- "Final passage" is the vote on a bill after a chamber agreed to the other chamber's changes, or to a
  conference report. The record prints no outcome for motions; the page gives one only when the totals
  settle it.
- Senators can ask afterward to be recorded another way. The Senate publishes a list of those requests;
  the page shows them in a note under the vote, and the vote itself stays as it was taken.
- Titles are the official ones and are often short, so the page also shows the General Assembly's own
  summary of each bill, and topics go mostly by its index headings.
- Photos are the official portraits on the General Assembly's website.
- **Seat changes:** when a member list shows someone new or stops showing someone, the update reports a
  problem and counts them from or to that day until Claude adds the right date to CHANGES in
  pipeline/state_ky.py.
- **New terms** begin on Jan. 1 after each election. The page switches when the General Assembly's
  member lists do; until then a line at the top says so.

## 4. Run an update right now

Go to https://github.com/resplebis/resplebis-votes/actions/workflows/update.yml, click
**Run workflow**, then the green **Run workflow** button. It takes a few minutes.

## 5. If GitHub emails you that a run failed

- The site keeps showing the last good version, so readers are never shown broken data.
- Open the failed run from the email and read the red step. "Not published" means a typo
  in highlights.yml, topics.yml, states.yml or a file in states/; the message names the line.
  "The site was updated, but a source needs attention" means the site is fine. It is sent when
  Congress or one state has had trouble for three days in a row, when a vote is still left off
  the page on the third day, or when something needs a correction; the message says which. The
  same trouble is emailed at most once a week. An official website that is down for a morning
  is only noted in the run's log ("Decide whether to email about source problems"), and the
  next run catches up on its own.
- If a message starting with "Georgia" asks you to add, correct or check something in a file in
  states/ga/, please do it (or ask Claude), even if the next run is green: some of these
  messages are sent only once or once a week.
- After every update, each page's members are compared with the official member list. An email is
  sent the same day if someone is missing from the page, shown twice or shown in the wrong seat, if
  a member's record changes to another person's name, or if names look backwards. It names the
  people; ask Claude to look at it. In a few places the comparison is less frequent: Massachusetts
  weekly, Georgia's senators weekly (with the Senate's seating chart), and New York and Rhode Island
  not between the November election and the start of the new term, when their lists already change.
- If you get one of these emails and it does not say what to correct, ask Claude to look at it.

## 6. Keep in mind

- The Congress.gov API key is stored as an encrypted GitHub secret named
  `CONGRESS_GOV_API_KEY` (Settings → Secrets and variables → Actions). To replace it,
  open that page, click the pencil next to it, paste the new key and save.
- Vote data lives on the `data` branch of the repository, not in OneDrive.
- GitHub turns off scheduled runs in repositories with no activity for 60 days. The daily
  update counts as activity, so this only matters if updates have been failing for two
  months.
