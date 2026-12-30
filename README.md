# Res Plebis: Congressional Vote Map and state legislatures

**https://votes.resplebis.com**: enter an address or pick a state or House district to see
your senators and representative and how each one voted on recent roll call votes. House votes
can be shown district by district. Editors highlight major votes; a topic
watchlist flags new votes automatically. Strictly the official record: no scores or ratings.

**https://votes.resplebis.com/states** ("Home State"): the same for state legislatures,
opened one state at a time (Maryland first). Enter an address to find your state lawmakers,
see a district map shaded by how they voted, and every floor vote.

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
| Map shapes | States: [us-atlas](https://github.com/topojson/us-atlas) (U.S. Census Bureau boundaries, ISC license). House districts: U.S. Census Bureau TIGERweb, 119th Congress (500K) and 120th Congress (full detail, trimmed to the 500K shoreline), made with `pipeline/make_cd_map.py` |
| Address lookup | U.S. Census geocoder (JSONP), one vintage per Congress's lines: `ACS2025_Current` = 119th, `Current_Current` = 120th; "Use my location" queries TIGERweb (`tigerWMS_ACS2025` / `tigerWMS_Current`, layer 54) |
| Former members' districts | congress-legislators `legislators-historical.json` (Congress.gov `/member` as a backup), looked up once and kept in `members.json` under `former` |

The ProPublica Congress API is not used (it has shut down).

## House district map

Each House vote file carries `seats`: `{"TX-37": [bioguide id, vote code]}` for every member who
voted, placed by the House term they held on the vote's date (`hd` in members.json: start, end,
state, district). A district with no entry was vacant that day. The page draws the lines of the
vote's own Congress (`site/assets/maps/cd<N>.json`, with sharper per-state files in
`cd<N>/<ST>.json` loaded on zoom), so votes keep their original districts after redistricting.

New Congress: run `pip install shapely` and `python pipeline/make_cd_map.py <N>` once the Census
Bureau publishes that Congress's districts (add the layer to `LAYERS` in the script and the address
lookup vintage to `LINES` in `site/assets/app.js`), then commit the map files.

## State legislatures

```
pipeline/alerts.py          decides when trouble with a source is worth an email (alerts.json on the data branch keeps count)
pipeline/roster_check.py    compares each page's members with the official list after every update (each reader hands its list to listed())
pipeline/states_update.py   runs each state's data connection (pipeline/state_md.py, state_va.py;
                            listed in pipeline/state_connectors.py)
                            -> states/<st>/ on the "data" branch
pipeline/states_build.py    -> /states/ (national map) and /states/<name>/ (one page per open state)
states.yml                  the rollout: which states are open or coming next
states/<st>/highlights.yml, states/<st>/topics.yml   per-state editor files
site/states/                the national map page and the one state page template
site/assets/state.js, states.js, maps/<st>.json      page scripts and district maps
pipeline/make_state_map.py  makes a state's district map from Census shapes (run once per state)
```

Maryland sources (official and free; no keys):

| What | Source |
|---|---|
| Members, committees, offices, photos | mgaleg.maryland.gov member pages |
| Bills, subjects, cross-files | `mgaleg.maryland.gov/{session}/misc/billsmasterlist/legislation.json` |
| Floor votes | Official tallies, PDF only: `mgaleg.maryland.gov/{SESSION}/votes/{house,senate}/NNNN.pdf`, read with pypdf. Published only when every name matches and the counts equal the printed totals. Outcomes come from the bill page. |
| Members-elect (before Jan. 13, 2027) | State Board of Elections results pages, once official |
| District boundaries | Maryland Department of Planning (2022 plan; also used for the backup address lookup). The map is drawn from the Census Bureau's shoreline-trimmed copy (TIGERweb 500K). |
| Address lookup | U.S. Census geocoder (JSONP, since it sends no CORS headers), with Maryland iMAP's geocoder as backup |

Virginia sources (official and free; no keys):

| What | Source |
|---|---|
| Floor votes, bills, history, summaries | Legislative Information System data files: `lis.blob.core.windows.net/lisfiles/{code}/` (`VOTE.CSV` member by member, `HISTORY.CSV` ties each vote to its bill, date and action, `BILLS.CSV`, `Summaries.csv`, `Members.csv`). Session codes: `20261` = 2026 regular session, `20262` = 2026 Special Session I. House floor votes have numeric ids, Senate floor votes `SV…`; committee votes are skipped. |
| Members, committees, offices, photos | house.vga.virginia.gov/members and apps.senate.virginia.gov/Senator member pages. Members who left before the pipeline first ran are in `FORMER` in `state_va.py` (from their LIS session pages). |
| District map | Census TIGERweb 500K House and Senate layers (the 2021 Supreme Court of Virginia plan), drawn as two layers: `make_state_map.py VA --separate` |
| Address lookup | U.S. Census geocoder, with the Virginia Geographic Information Network's geocoder and TIGERweb district layers as backup |

D.C. Council sources:

| What | Source |
|---|---|
| Votes, legislation | LIMS public API (`lims.dccouncil.gov/api/v2/PublicData`): `LegislationVoteDetails/{rows}/0` (every member's vote; at most 25,000 rows an answer, and rows change order between pages, so votes are read half a year at a time with `voteStartDate` and `voteEndDate`; votes on the start date itself are not included), `BulkData/{1,6}/{period}` (bills, resolutions), `CouncilPeriods`. Needs a free developer key, sent as a Bearer token from the `DC_LIMS_API_KEY` secret. The LIMS website's robots.txt disallows crawling, so only the API is used. Votes have no id in LIMS; each (legislation, date, action, type, result) gets a stable number kept in `meta.json`. |
| Members | dccouncil.gov Councilmember pages; members who left before the pipeline first ran are in `FORMER` in `state_dc.py` |
| Ward map, lookup | Census TIGERweb 500K (D.C. wards are the Census "upper" districts), Census geocoder; backup "use my location" uses DC GIS Ward 2022 |

Delaware sources (legis.delaware.gov, the data feeds its own pages use; no key):

| What | Source |
|---|---|
| Bills | `POST /json/AllLegislation/GetAllLegislation` (form post with `selectedGA[0]=153`), paged |
| Roll calls | `POST /json/BillDetail/GetVotingReportsByLegislationId?legislationId=…` (empty body = none), then `POST /json/RollCall/GetRollCallVoteByRollCallId` (`rollCallId`). The site's all-roll-calls grid was failing in November 2026, so votes are read bill by bill; only bills whose status time changed are re-read. A ceremonial resolution's roll call with fewer than 10% Nays (by the totals in the voting report) is not read or saved; when that rule changes, raise `CEREMONIAL_RULE` in `state_de.py` and each Assembly's resolutions are read again once (`meta.json` `ceremonial_rule`). |
| Members | `POST /json/House/GetRepresentatives`, `/json/Senate/GetSenators` (current Assembly); member pages `/LegislatorDetail?personId=…` (email, service dates, portrait as base64). Members of an earlier Assembly who left: `/AssemblyMember/{GA}/{LastName}`. A member who moved to the other chamber is placed by elimination on that Assembly's roll calls (the only district no other member holds). |

New Jersey sources (pub.njleg.state.nj.us and www.njleg.state.nj.us; no key):

| What | Source |
|---|---|
| Bills, members, committees, bill histories | `pub.njleg.state.nj.us/leg-databases/{YEAR}data/DB{YEAR}_TEXT.zip` (the Legislature's database for the session starting in YEAR, as CSV text tables in cp1252: `MAINBILL`, `BILLHIST`, `BILLSUBJ`, `ROSTER`, `LEGBIO`, `COMMITTEE`, `COMEMBER`), refreshed daily |
| Votes | `pub.njleg.state.nj.us/votes/A{YEAR}.zip` and `S{YEAR}.zip`: one row per member per floor roll call (bill, name, date, action, Y/N/A/blank), with no roll call number. Rows of one roll call come together; a name seen twice starts the next roll call on the same bill, action and day. |
| Checks and roll call numbers | the bill page's vote list, `www.njleg.state.nj.us/api/billDetail/sessionVotes/{BILL}/{YEAR}`: list 1 has each floor roll call's totals and sequence number (numbered separately in each house), list 3 every member's vote (`House`, `VoteKey`). A roll call is published when its member-by-member votes equal one on the page; the id is `{ch}-{year}{seq:06d}`. A reading is cached in `meta.json` (`official`) only when it confirmed every roll call on the bill, and re-read when the vote files change or after 30 days. Each vote file stores its fingerprint (`sig`), so a vote stays up on a day the page is behind. Outcomes come from the bill history line of the same kind with the same totals. |
| Photos | the portrait URLs in `LEGBIO` |
| District map, lookup | Census TIGERweb (the 40 districts are both the upper and lower layers), Census geocoder |

Pennsylvania sources (www.palegis.us; no key; robots.txt answers 403, which the robots standard treats as no restrictions):

| What | Source |
|---|---|
| Roll calls | `/{house|senate}/roll-calls/summary?sessYr=2025&sessInd=0&rcNum=N` (numbered in order in each chamber): date, bill, action, short title, vote summary (Yea, Nay, No Vote, Leave), "Included Bills" for uncontested calendars, and one `rc-member` block per member with a link to `/…/members/bio/{id}/…`, the party, the district and the vote. The newest numbers come from `/{house|senate}/roll-calls?sessYr=…`. Attendance ("MASTER ROLL CALL"), ceremonial and missing numbers are remembered in `meta.json` (`skipped`) so they are not read again (missing ones are retried after a week). |
| Bills | `/legislation/bills/{2025}/{hb407}`: short title, "Last Action", "Act No.", and history lines with totals ("Third consideration and final passage, April 8, 2025 (201-2)") matched to roll calls by date and Yea-Nay for outcomes |
| Members | `/{house|senate}/members` (`data-district`, `data-party`, `data-county`, `data-leadership`, bio link, portrait); member pages for the Capitol office, phone and committees, read weekly. Members who left are created from the roll calls that list them. |
| District map, lookup | Census TIGERweb 500K House and Senate layers (2022 plan), `make_state_map.py PA --separate`; Census geocoder |

New York sources:

| What | Source |
|---|---|
| Members (both houses), bills, Senate floor votes | Senate Open Legislation API `legislation.nysenate.gov/api/3` with `?key=` from the `NY_OPENLEG_API_KEY` secret (redacted in logs by `common._redact`; 10 requests/second, no daily quota). `/members/{year}?full=true` (memberId, chamber, incumbent, session short names as printed on roll calls, district; from the November election to December 31 `incumbent` is false for members who are not returning, so those saved as current are kept until January 1; senators' portraits at `/static/img/business_assets/members/mini/{imgName}`), `/bills/{year}/search?term=votes.items.voteType:FLOOR` (first run) then `/bills/updates/{from}?filter=vote&detail=true` (daily), `/bills/{year}/{printNo}?view=no_fulltext` (title, status, actions, FLOOR votes with every senator by memberId). Outcomes from the bill's actions in that house on that day ("PASSED SENATE", "PASSED ASSEMBLY"). |
| Assembly floor votes | nyassembly.gov (no data service): `POST /leg/?sh=advanced` lists the floor vote days and the bills voted each day; each bill's page (`/leg/?bn=A02612&term=2025&Floor%26nbspVotes=Y`) lists each vote's date, "YEA/NAY" totals and every member by short name (matched to the session's Assembly short names; long names are cut at 15 characters; "Mr. Speaker"). Days already read are kept in `meta.json` (`asm_dates`); a bill whose page does not show that day's vote yet is retried for two weeks (`asm_pending`). |
| Assembly contacts | `nyassembly.gov/mem/` (email, LOB office, phone, portrait by district); the Speaker from `/mem/leadership/`; a seat Open Legislation has no current member for is filled from this directory. |
| Map, lookup | Census TIGERweb 500K Assembly and Senate layers, `make_state_map.py NY --separate`; Census geocoder |

North Carolina sources (www.ncleg.gov; no key; robots.txt asks for 2 seconds between requests, which `state_nc.py` keeps):

| What | Source |
|---|---|
| Roll calls | `/Legislation/Votes/RollCallVoteHistory/{2025}/{H|S}` lists every roll call of the session (number, bill, title and question, date, PASS/FAIL, totals). It is read every run; a roll call is read when it is new, when its line changed, and once more a week after the vote. `/Legislation/Votes/RollCallVoteTranscript/{2025}/{H|S}/{N}` has the names by vote and party. An address for a session that has not opened shows the current session, so the session printed on each page is checked. |
| Names on roll calls | `/Legislation/Votes/MemberVoteHistory/{2025}/{H|S}`: the dropdown pairs each roll call name ("G. Brown") with the member number used in `/Members/Biography/{H|S}/{id}`. Numbers are per chamber, so ids are `h697`, `s64`. Only members serving on the day of the vote are matched. |
| Bills | `/Legislation/Bills/LastActionByYear/{2025}/All/RSS`: today's title and last action of every bill ("Ch. SL 2025-93" = Session Law). Each vote file keeps the `title` printed on its roll call, because titles change when a bill is rewritten; the build adds `now` when today's title differs. |
| Members | `/Members/MemberTable/{H|S}` (party, district, counties, and "(Resigned 6/16/26)", "(Appointed 6/23/26)" notes), `/Members/MemberList/{H|S}` (room, phone), `/House` and `/Senate` (leaders), `/Members/Biography/…` and `/Members/Committees/…` (office address, committees; about weekly), `/Members/MemberImage/{H|S}/{id}/Low` (portrait) |
| Map, lookup | Census TIGERweb 500K House and Senate layers (2023 plans), `make_state_map.py NC --separate`; Census geocoder |

South Carolina sources (www.scstatehouse.gov; no key; `state_sc.py` waits 2 seconds between requests and never opens the paths its robots.txt disallows, among them `/images/` (portraits) and `/votehistory`):

| What | Source |
|---|---|
| Roll calls | The daily Journals, `/sess126_2025-2026/{hj25|sj25|hj26|sj26}/{YYYYMMDD}.htm`, listed at `/sessphp/{h|s}journal.php` (this year) and `/sess126_2025-2026/hj25/hjour25.php` (a past year). Each roll call has its totals and the names in each group; the bill, question and outcome come from the text around it. `journals.json` records when each was read; they are read again after 2, 7, 45 and 100 days because they are completed and corrected after posting. If a later reading shows fewer usable roll calls, the saved ones stay until another day's reading shows the same. When `READER` in `state_sc.py` is raised (do this when the wording or reading of votes changes), every Journal and bill of this and the last General Assembly is read once more. `title` on a vote is the title printed with it, set only if the bill was later turned into something else; `swap` names the chamber (`h` or `s`) whose amendment had replaced the whole text, but not the name, before a vote on passage; `bill_session` links a vote on a veto to last session's bill. Vote ids are the nth vote on a bill that day (`2025rs-h-20250226-s62-9`). |
| Names in Journals | Surnames, with initials when two members share one. Matched to the members serving that day by surname, then by the short names on the bill lookup's sponsor links, then by initials. `KNOWN` holds the 2025-2026 changes of membership, each with the Journal it comes from. |
| Bills | `/billsearch.php?billnumbers=3309,28,…&session=126&summary=B`, 20 at a time: short summary, full title, Act number, history. The history repeats the totals of the main roll calls; where they differ from the Journal's, the vote gets `printed`. |
| Members | `/member.php?chamber={H|S}` (district, party, office; `&session=126` for a past session, without party or dates), `&order=O` (officers), `/member.php?code=…` (counties, committees, Columbia office and business phone; home details are not used) |
| Map, lookup | Census TIGERweb 500K House and Senate layers, `make_state_map.py SC --separate`; Census geocoder |

Georgia sources (www.legis.ga.gov; no key). The site's pages load votes from a data service that needs a key the General Assembly has not given us; `state_ga.py` does not use it. It reads only open documents, under `/api/document/docs/default-source/`, 2 seconds apart:

| What | Source |
|---|---|
| Roll calls | The House and Senate Journals, one large PDF per chamber and session, published after the session (`states/ga/journals.yml`; new regular-session ones are looked for weekly from mid-April, `look_for_new`). `ga_journal.py` reads every roll call list (Y, N, E, blank) with its printed totals and works out the bill, question and outcome from the text around it. Official tally links open the PDF at the page. A Journal is downloaded again every 60 days (`RECHECK`) and read again when it changed, when `READER` is raised, or when that term's list in `members.yml` changes. `SEARCH` holds the session numbers of the official bill search, for bill links: add each new session's. |
| Who is on a roll call | `states/ga/members.yml`: every member by term, with first and last days. A roll call is published only when every member serving that day is on it once, the seats printed as vacant are the ones without a member, and the names add up to the totals; others are held back and reported. If a Journal suddenly gives fewer votes, the earlier ones are kept. |
| Bills | The yearly "composite status" reports (`journals.yml`, read by `ga_status.py` from the column positions): official short name, dates of each step, Act number. The official name does not change when a chamber replaces a bill's text, so `text_voted_on` follows which substitute, amendment or conference report was before the chamber at each vote, and its caption (`cap`) is compared with the name and the bill's first caption (`another_text`). A vote on another text gets its own `title`, from `states/ga/titles.yml` (checked by hand; an entry names words of the caption, or single votes where an amendment came without a new caption; one that fits no vote is reported) or from the caption. The special session has no report: names come from the captions and `SPECIAL`, which also holds the voters' decisions on constitutional amendments. |
| Members | `housemember_publicinfo.xls` (House: office, phone, email, counties, committees; home addresses, birth dates and family details in it are not read), the Senate seating chart (weekly, only to notice a change), `members.yml` (counties of the Senate districts, from the official results of Nov. 3, 2026) |
| Map, lookup | Census TIGERweb 500K House and Senate layers, `make_state_map.py GA --separate`; Census geocoder |

Florida sources (no key). www.flsenate.gov covers both chambers; its robots.txt asks for 10 seconds between requests and closes `/api/`. www.flhouse.gov (2 seconds) is used for representatives. Because of the pauses, `states_update.py` reads Florida alongside the other states (`slow_site`), and its first load was run once on a computer (about 10 hours):

| What | Source |
|---|---|
| Which bills to open | `/Session/Bills/{2026|2026F}?chamber=both&PageNumber=1`: every bill with its latest action. A bill is opened when it has been on the floor (`EARLY` lists the actions that come before) and its latest action is new; `bills/<session>.json` keeps the last action seen in `seen`. |
| Votes | The bill's page, `/Session/Bill/{2026}/{1205}`, lists every floor vote in both chambers with its amendment number; each links to a one-page PDF with the question, totals and every member by name and district. The outcome comes from the bill's history. House votes are numbered through the term; Senate votes start again at 1 each day, so the id adds the date (`2026s6-s-602005` = June 2, vote 5). Sessions: `2026rs`, and `2026s6` for 2026F (the letter's place in the alphabet). |
| Bills | The same page: title, official summary (`sum`, written only into each vote's own file), history, chapter number. `VOTERS` holds the voters' decisions on constitutional amendments, from the Division of Elections. |
| Representatives | `/Sections/Representatives/representatives.aspx` (party, district, counties, dates of service; `?LegislativeTermId=91` for 2024-2026), `contactmember.aspx` (offices), the committees' pages, `/FileStores/Web/Imaging/Member/{id}.jpg` (portrait) |
| Senators | `/Senators` and `/Senators/2024-2026` (party, district, counties, dates), each senator's page (offices, committees, portrait) |
| Map, lookup | Census TIGERweb 500K House and Senate layers, `make_state_map.py FL --separate`; Census geocoder |

Rhode Island sources (no key; one request a second to each server; status.rilegislature.gov, whose robots.txt closes the whole site, is never read):

| What | Source |
|---|---|
| Votes | votes.rilegislature.gov: `/Votes/{House|Senate}/{2026}` (session days), `/Votes/{House}/Session/{20260611}` (that day's roll calls), `/Votes/{House}/Report/{id}` (sequence number, date and time, the calendar item, totals, each member by surname: Y, N, NV, R). The House's consent calendar has one page for the calendar and one per bill, all with one sequence number. Pages read are kept in `reports/{year}.json`. Ids: `2026rs-h-319`. |
| Results | The House and Senate Journals (PDF), `www.rilegislature.gov/journals/housejournals//2026%20House%20Journals/06-11-2026.pdf` and `…/senatejournals//2026%20Senate%20Journals/SJ%2006-11-2026.pdf`, found through the Journal list pages. Each roll call's sentence gives the question and result; its YEAS/NAYS lists must match the vote page name by name. Senate consent calendars get their bills here. Kept in `journals/{year}.json`. |
| Bills | webserver.rilegislature.gov: `/BillText26/HouseText26/HouseText26.html` (every text; the newest version gives the title and the Legislative Council's explanation), `/Lawrevision/plshort/pl2026bil.htm` (public laws by bill), `/lawrevision/veto2026.htm` (vetoes) |
| Members | `www.rilegislature.gov/Lists/legislationInformation/AllItems.aspx` (district, party, towns, email, phone, leadership post, photo file), biography pages (committees), `/LegislationPictures/{file}` (photos). Members who left and service dates: `CHANGES` and `CHAIRS` in `state_ri.py`. |
| Map, lookup | Census TIGERweb 500K House and Senate layers, `make_state_map.py RI --separate --offset 0.0005`; Census geocoder |

Massachusetts sources (no key; malegislature.gov, whose robots.txt closes nothing; one request a second, and the server takes a few seconds to answer):

| What | Source |
|---|---|
| Votes | `/RollCall/194/HouseRollCall{n}.pdf` and `/RollCall/194/SenateRollCall{n}.pdf`: each roll call's tally sheet (House: bill, question, date and time, totals, each member by surname with Y, N, X or P; Senate: bill, question, the yeas and nays by name with their counts). The Senate's numbers come from `/api/GeneralCourts/194/Branches/Senate/RollCalls`; the House's are asked for in turn until five in a row are missing. Sheets read are kept, with their text, in `sheets/{court}.json`. Ids: `2025rs-h-254` (the 194th General Court is session `2025rs`). |
| Senate yeas and nays by member | `/api/GeneralCourts/194/Branches/Senate/RollCalls/{n}` (member codes; its "Absent" list is not used: senators not named on the sheet did not vote) |
| Results, Senate dates | `/api/GeneralCourts/194/Documents/{H5700}/DocumentHistoryActions`: entries like "Passed to be engrossed - 152 YEAS to 0 NAYS (See YEA and NAY No. 275)" and "Passed to be engrossed -see Roll Call #241 (Yeas 35 to Nays 4)"; the chapter of the Acts when a bill becomes law |
| Bills, amendments | `/api/GeneralCourts/194/Documents/{H5700}` (title, sponsor), `/api/GeneralCourts/194/Documents/{H5699}/Branches/House/Amendments/{160}` (title, sponsor). Kept in `bills/{session}.json`. |
| Members | `/api/GeneralCourts/194/LegislativeMembers` and `/…/LegislativeMembers/{code}` (name, branch, district, party, leadership post, email, room, phone). Service dates: `CHANGES` in `state_ma.py`, from the House and Senate Journals. `/Legislators/Members/House` and `/Senate` (the members serving now) are compared with it once a week. |
| Photos | `/Legislators/Profile/400/{code}.jpg` (the portrait on each member's profile page) |
| Map, lookup | Census TIGERweb 500K House and Senate layers, `make_state_map.py MA --separate --offset 0.0008` (keys are the Census Bureau's district names; `dnames` in the page settings gives the Legislature's); Census geocoder |

Maine sources (no key; legislature.maine.gov, one request a second. Its robots.txt closes `/LawMakerWeb` and two bill search pages, which are never read, only linked; www.mainelegislature.org asks AI tools to stay out and is never used):

| What | Source |
|---|---|
| Votes | `/backendLM/breeze/data/Rollcall?$filter=SessionID eq 16` (every roll call of the 132nd Legislature: chamber, number, date, motion, outcome, totals, votes required) and `/backendLM/breeze/data/RollcallDetail?$filter=RollcallID ge … and RollcallID le …` (each member's mark: Y, N, X not voting, E excused, Z restricted). Kept in `rollcalls/{session}.json`; a roll call's member votes are read once. Ids: `2025rs-h-254` (the 132nd Legislature is session `2025rs`). `LegislativeSession` gives each Legislature's SessionID. |
| Bills, amendments | `/backendLM/breeze/data/LegislativeItem?$filter=LegislativeItemID eq …&$expand=Amendments` (LD and paper number, title, governor's action, chapter, amendments with filing number and sponsor). Kept in `bills/{session}.json`. Readers are linked to `/LawMakerWeb/summary.asp?ID=…`. |
| Tally sheets | `/house/house/Documents/RollCallPDF?Legislature=132` lists the House Clerk's PDFs (`/house/Repository/Documents/132/RollCalls/…pdf`), linked from each House vote. Senate votes link to `/LawMakerWeb/rollcall.asp?ID=…&chamber=S&serialnumber=…`. |
| Members | `/backendLM/breeze/data/Member` (member codes, one per chamber; name, town, party). `/house/house/MemberProfiles/List?sort=district&Legislature=132` and `=133` (who held each House seat; party, town, email, committees, photo), `/house/house/Home/ExportActiveMembers?format=csv` (phone, leadership post), `/senate/district-listing/9526` and `/DistrictN` (senators now: party, county, phone, email, photo). The 132nd Senate is `SENATE_132` in `state_me.py`, from the Senate Legislative Record of Dec. 4, 2024. A representative the House list marks "Resigned" or "Deceased": the date from `/house/MemberProfiles/Details/{id}?Legislature=132` ("Resigned: Nov 16, 2026"), read once. Arrivals mid-term and Senate changes: `CHANGES` in `state_me.py`. |
| Bill outcomes | A chapter and law type from `LegislativeItem`; otherwise the last entries of the bill's official history, `/backendLM/breeze/data/Stamp?$filter=LegislativeItemID ge … and LegislativeItemID le …` (vetoes, bills that died), kept in `bills/{session}.json`. |
| Map, lookup | Census TIGERweb House and Senate layers, `make_state_map.py ME --separate`; Census geocoder |

Vermont sources (no key; legislature.vermont.gov, 31 seconds between requests, as its robots.txt asks. The roll call, detailed status and bills-introduced feeds that robots.txt closes, `/bill/loadBillRollCalls/`, `/bill/loadBillRollCallDetails/`, `/bill/loadBillDetailedStatus/` and `/bill/loadBillsIntroduced/`, are never read):

| What | Source |
|---|---|
| Votes | `/house/service/2026/journal` and `/senate/service/2026/journal` list each day's Journal (`/Documents/2026/Docs/JOURNAL/hj250108.pdf`, `sj…`; a `?stamp` marks a corrected copy, which is read again). Each roll call: the question, the result, the printed Yeas and Nays, and the lists (House: "Surname of Town" in three columns, under yes, no, and absent with leave; Senate: surnames, with "(presiding)"). Read Journals are kept, parsed, in `rollcalls/{session}.json`. Ids: `2025rs-h-20260529-2` (the second roll call in the House Journal of May 29, 2026; the 2025-2026 biennium is session `2025rs`). |
| Members | `/people/loadAll/2026/House` and `/Senate` (every member of the biennium, with district, town, party and, for members who left, the reason and date). `/people/single/2026/{id}` (email, phone), read about monthly. The Speaker: from the first day's House Journal ("had 111 votes ... elected Speaker"). Appointments: `CHANGES` in `state_vt.py`. |
| Photos | the portrait on each current member's page `/people/single/2026/{id}` (`/Documents/Legislators/…`) |
| Bills | `/bill/loadBillActs/2026/regular` (Act numbers, titles), `/bill/loadBillsVetoed/2026`, read once a day; `/bill/status/2026/H.454` (title, last recorded action), read when a bill first has a roll call and weekly until it is settled. Kept in `bills/{session}.json`. |
| Map, lookup | Census TIGERweb House and Senate layers, `make_state_map.py VT --separate` (keys are the Census Bureau's district names; the Senate's differ slightly from the Legislature's, "Chittenden South East"); Census geocoder |

New Hampshire sources (no key; gc.nh.gov, 12 seconds between requests, as its robots.txt asks for 11. The General Court's ODBC database login is not used):

| What | Source |
|---|---|
| Votes | `/bill_status/legacy/bs2016/Roll_calls/billstatus_rcdetails.aspx?vs={n}&sy={year}&lb={H\|S}`: each roll call (numbered through the year in each chamber) with the date, question, totals and every member's name, party, county, district and vote (Yea, Nay, Not Voting, Excused, Presiding). `/dynamicdatadump/RollCallSummary.txt` (the current year's roll calls and their bills) says which numbers are new; past years are read until three numbers in a row list no one. Read pages are kept in `rollcalls/{year}.json`. Ids: `2025rs-h-36` (House roll call 36 of 2025). |
| Which bill | The current year: `RollCallSummary.txt`. Earlier: `/dynamicdatadump/Docket.txt`, the docket entry with the same day and tally ("Inexpedient to Legislate: MF RC 167-190 02/20/2025 HJ 6 P. 29"); same-day ties are ordered by journal page or settled by the bill's own roll call list, `Roll_calls/Billstatus_billrollcalls.aspx?lsr={lsr}&sy={year}`. A roll call the docket records only as a division (DV) is matched when the journal page order agrees. |
| Members | Everyone named on a roll call (district, party, first and last roll call). `/dynamicdatadump/legislators.txt` (current members) and `/downloads/members.txt` (UTF-16; email, phone, committees). Ids are kept in `meta.json` (`member_ids`). |
| Photos | `/house/images/memberpics/{member}.jpg` and `/senate/images/senators/{district}.jpg` |
| Bills | `/bill_status/legacy/bs2016/results.aspx?txtsessionyear={year}` (every bill of a year: title, General Court status, House and Senate status, chapter of law), read daily during the year. A bill kept in committee into the next year is listed under that year. Kept in `bills/{session}.json`. |
| Map, lookup | Census TIGERweb House and Senate layers, `make_state_map.py NH --separate`. The Census Bureau draws the 164 House districts that are not floterial; the 39 floterial districts and the districts under each come from RSA 662:5 (`/rsa/html/LXIII/662/662-5.htm`), read monthly, and reach the page as `CFG.over`. Census geocoder |

West Virginia sources (no key; www.wvlegislature.gov only, one page at a time, 3 seconds apart, staying out of the folders its robots.txt closes):

| What | Source |
|---|---|
| House votes | `/legisdocs/{2025}/RS/votes/house/{00036}.pdf`: each House roll call by number (bill, question, date and time, totals, result, each delegate's vote: Yea, Nay, Not voting, Excused). Read by number until three in a row past the last known are missing. Ids: `2025rs-h-36`; extraordinary sessions are `2025s1` and so on (`1X` in the Legislature's addresses). |
| Senate votes | `/legisdocs/{2025}/RS/votes/senate/{03-12}-{0036}.pdf`: each Senate roll call, filed under its date (bill, totals, each senator's vote). Dates come from the list of roll calls below, then the days around them for numbers it leaves out. Ids: `2025rs-s-36`. |
| What each vote was | `/Bill_Status/votes.cfm?year=2025&sessiontype=RS&btype=bill` ("Passed House", "Effective from passage", "Amendment rejected"); the bill's history (`/Bill_Status/Bills_history.cfm`) for a Senate roll call the list leaves out. Kept in `rollcalls/{session}.json`. |
| Bills | `/Bill_Status/Bills_all_bills.cfm` and `/Bill_Status/res_list.cfm` (title, status). Kept in `bills/{session}.json`. |
| Members | `/House/roster.cfm` and `/Senate1/roster.cfm` (the members serving now: district, party, county, email, phone, leadership), linked to `/House/lawmaker.cfm?member=…` and `/Senate1/lawmaker.cfm?member=…`. Members who left and appointees' first days: `PAST` and `JOINED` in `state_wv.py`, from the 2025-2026 Manual and Membership Directories. |
| Photos | the portraits on the rosters (`/images/members/2025/house/…`, `/images/members/2025/senate/…`) |
| Map, lookup | Census TIGERweb House and Senate layers, `make_state_map.py WV --separate`; Census geocoder |

Ohio sources (no key; www.legislature.ohio.gov and its data service search-prod.lis.state.oh.us, 3.5 seconds between requests; codes.ohio.gov asks automated readers to stay out and is never used. The website's server leaves out an intermediate certificate, which is supplied from `pipeline/certs/sectigo-public-server-ov-r36.pem`):

| What | Source |
|---|---|
| Votes | `/legislation/136/{hb96}/votes`: each floor vote on the bill (date, chamber, result, totals, the members who voted yea and nay, with links to their pages). Kept in `raw/{session}.json`. Ids: `2025rs-h-hb96-20250430` (the 136th General Assembly is session `2025rs`). |
| What each vote was, outcomes | `/legislation/136/{hb96}/status`: the bill's history ("Passed", "Concurred in Senate amendments", "Signed by the Governor"). Kept in `raw/{session}.json` and `bills/{session}.json`. |
| Which bills to read | `/api/v2/general_assembly_136/legislation/` (every bill and resolution, its title and latest version: a new version means a chamber acted), and `/api/v2/general_assembly_136/journals/house/` and `/senate/` (the Journals; a bill named before "The yeas and nays were taken" in a new Journal is read again) |
| Members | `/api/v2/general_assembly_136/legislators/` (name, chamber, district, party, leadership post, whether serving). Members who joined or left mid-term: `CHANGES` in `state_oh.py`. |
| Photos | the House and Senate member directories (`ohiohouse.gov/members/directory`, `ohiosenate.gov/members/directory`), matched by district and last name |
| Map, lookup | Census TIGERweb House and Senate layers, `make_state_map.py OH --separate`; Census geocoder |

Kentucky sources (no key; apps.legislature.ky.gov and legislature.ky.gov, 3 seconds between requests; robots.txt closes only `/_Layouts/`, `/SiteAssets/`, `/Lists/`, `/_catalogs/` and `/WorkflowTasks/`, which are never read):

| What | Source |
|---|---|
| Votes | `/record/26rs/hb1/vote_history.pdf`: every floor roll call on a bill, one to a page, with every member's name. House numbers follow "RCS#", Senate numbers "RSN#". Ids: `2026rs-h-134`. |
| Bills, check on each vote | `/record/26rs/hb1.html`: title, official summary, index headings, and a dated list of actions with the totals of each passage vote. Read again when the bill moves between the session's lists (`passed_one_house.html`, `vetoed.html`, `law.html` ...), when a chamber's daily proceedings name it, and every 4 days while it can still change. Pages and roll calls are kept in `raw/{session}.json`. |
| Changed votes | `/record/26rs/senate_votes/item_vote_mod.pdf`: senators who asked afterward to be recorded another way (shown in a note) |
| Members | `legislature.ky.gov/Legislators/house-of-representatives` and `/senate`; each member's own page once a week. Members who joined or left between elections: `CHANGES` and `FORMER` in `state_ky.py`. |
| Photos | the portraits on the members' own pages |
| Map, lookup | Census TIGERweb House and Senate layers, `make_state_map.py KY --separate`; Census geocoder |

Adding a state: write `pipeline/state_<st>.py` with a `CONFIG` and `update()` like Maryland's
or Virginia's (plus `parse_bill`, `bill_label`, and optionally `bill_url`, `area_key`,
`public_config`, `KEY_STEP`, `AMEND`), add it to `pipeline/state_connectors.py`, run
`make_state_map.py` (with `--separate` when the House and Senate districts do not nest, and set
`"layout": "separate"`), add `states/<st>/topics.yml` and `highlights.yml`, then set the state
to `open` in states.yml.

## Repository layout

| Path | What |
|---|---|
| `site/` | The page: `index.html`, `assets/app.js`, `assets/styles.css`, logos, font (Cormorant Garamond, SIL OFL; see `assets/fonts/OFL.txt`), map shapes |
| `pipeline/` | Python 3.12 scripts (PyYAML, Pillow) |
| `highlights.yml`, `topics.yml` | Editor-maintained lists (Congress) |
| `states.yml`, `states/` | State legislatures rollout and per-state editor files |
| `data` branch | Normalized vote records (`votes/`), `members.json`, `bills/`, `amendments/`, `photos/`, `meta.json` |

The `data` branch is kept separate so a local clone of `main` stays small
(`git clone --single-branch --branch main …`).

## Running locally

```sh
pip install -r pipeline/requirements.txt
export CONGRESS_GOV_API_KEY=...            # optional; without it House votes come from the Clerk's XML
python pipeline/update.py --data ../votes-data --since 2026-11-01
python pipeline/build.py --data ../votes-data --out ../votes-site
python pipeline/states_update.py --data ../votes-data          # state legislatures (MD, VA; D.C. needs DC_LIMS_API_KEY)
python pipeline/states_build.py --data ../votes-data --out ../votes-site
python -m http.server --directory ../votes-site 8000
```

Keep the data and build folders outside any synced (OneDrive) folder.

## Data notes

- Vote codes: `Y` yea/aye, `N` nay/no, `P` present, `X` not voting; `O` (site only) = not in
  office at the time of the vote. Speaker-election votes keep the name cast.
- State tallies come from each vote record itself, so members who have since left office
  still count toward their state.
- Delegates and the resident commissioner appear only on some amendment votes (in the Committee of
  the Whole). The district map shades D.C. only when its delegate voted.
- A new Congress begins Jan. 3 of odd years; the pipeline switches automatically and keeps
  checking the previous Congress for late corrections until Feb. 15.

© 2026 Res Plebis. RES PLEBIS™, the RP logo and THE PEOPLE'S BUSINESS™ are trademarks. All rights reserved.
