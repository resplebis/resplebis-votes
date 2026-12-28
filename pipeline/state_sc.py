"""South Carolina General Assembly connector for the state legislatures pages.

Official source: www.scstatehouse.gov, the General Assembly's website (no key needed). Its robots.txt asks
automated readers to stay out of some folders, among them /images/ (the members' photos) and /votehistory
(its vote pages). This connector never opens those (OFF_LIMITS), with one exception the publisher decided on:
each current member's official portrait, /images/members/current/{member}.jpg, the one the member lists show,
read once and again only when the list points to a new version (PORTRAIT). It reads, two seconds apart:

  Journals  /sess126_2025-2026/hj25/20250226.htm: each chamber's official daily Journal. State law (S.C. Code
            sec. 2-7-125) defines a recorded roll call vote as one recorded in the Journals by yeas and nays
            and by name. /sessphp/hjournal.php lists this year's, /sess126_2025-2026/hj25/hjour25.php a past year's
  bills     /billsearch.php?billnumbers=3309,28&session=126: the official short summary, full title, Act number
            and dated history of up to 20 bills at a time, with the names the Journals use for each sponsor
  members   /member.php?chamber=H (seat, party, office) and each member's page (counties, committees). Home
            addresses and home phone numbers on those pages are not used

A roll call is published only when every name on it matches exactly one member serving that day, no district
votes twice, and the names add up to every total printed with it. Anything else is held back and listed on the
page. The Journals give totals and names for each vote; members not named are shown as "No vote recorded".
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import re
import time
import unicodedata
from urllib.parse import quote

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://www.scstatehouse.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"
PORTRAIT = re.compile(r"/images/members/current/\d+\.jpg(\?v=\d+)?")          # the one exception to OFF_LIMITS (see above)
PHOTO_SIZE = (208, 256)
OFF_LIMITS = re.compile(r"/(images/|jpeg/|gif/|dashboard/|sys/|query|votehistory|pdfvotehistory)", re.I)          # robots.txt

CONFIG = {
    "st": "SC", "slug": "south-carolina", "name": "South Carolina", "body": "South Carolina General Assembly", "capital": "Columbia",
    # 124 House and 46 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 46, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 124,
              "district": "House district"},
    },
    "districts": 124,
    # Terms begin the Monday after the general election (S.C. Const. art. III, sec. 10): the representatives elected
    # Nov. 3, 2026 have served since Nov. 9, 2026. The 127th General Assembly convenes Jan. 12, 2027 (art. III, sec. 9).
    "term": {"start": "2026-11-09", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},          # most questions are decided by the members voting, so no fixed number of votes is needed
    "zooms": [
        ["Columbia area", [-81.45, 33.75, -80.65, 34.30]],
        ["Charleston area", [-80.35, 32.55, -79.55, 33.20]],
        ["Greenville and Spartanburg", [-82.60, 34.50, -81.65, 35.22]],
        ["Myrtle Beach area", [-79.35, 33.45, -78.53, 34.10]],
        ["Rock Hill area", [-81.30, 34.75, -80.75, 35.17]],
        ["Hilton Head and Beaufort", [-81.10, 32.05, -80.40, 32.65]],
    ],
    "words": {"X": "No vote recorded", "A": "Abstained"},
    "credit": {"h": "South Carolina General Assembly", "s": "South Carolina General Assembly"},          # under each official portrait
    "tally": [["X", "no vote recorded"], ["A", "abstained"]],
    "page": {"VOTE": "roll call"},
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/billsearch.php?billnumbers={bill}&session=126",
        "voter_lookup": "https://vrems.scvotes.sc.gov/Voter/Login",
        "boundaries": SITE + "/legislatorssearch.php",
        "elections": "https://scvotes.gov/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='45'"},
    "about": {
        "sources": "Roll call votes: the official daily <a href=\"https://www.scstatehouse.gov/sessphp/journals.php\" rel=\"noopener\">House and Senate "
                   "Journals</a>, which print the totals and the name of every member who voted. Bills and members: the <a "
                   "href=\"https://www.scstatehouse.gov/\" rel=\"noopener\">South Carolina General Assembly</a>’s official website. District map: the U.S. "
                   "Census Bureau’s copy of South Carolina’s House and Senate districts. Address lookup: the U.S. Census Bureau geocoder. Members’ photos: "
                   "the General Assembly’s official portraits.",
        "districts_title": "House and Senate districts",
        "districts": "South Carolina has 124 House districts and 46 Senate districts. They are drawn separately, so a House district and the Senate "
                     "district with the same number are different places. Your address has one representative and one senator. Use the House and "
                     "Senate buttons above the map to switch maps. Near a district line, check your voter record on the State Election "
                     "Commission’s <a href=\"https://vrems.scvotes.sc.gov/Voter/Login\" rel=\"noopener\">MyscVOTES page</a>.",
        "terms": "<b>Yea / Nay:</b> the member is named in the Journal as voting yes or no. <b>Abstained:</b> the Senate Journal names the senator as "
                 "abstaining. <b>No vote recorded:</b> the Journal does not name the member on that vote. The member may have been absent, on leave, "
                 "presiding or abstaining, or may have left a bill about one area to the members from there; the Journal often gives the reason elsewhere that day. "
                 "Members sometimes state in the Journal that they voted by mistake or meant to vote. This page shows the recorded vote. <b>Not in office:</b> the member was not serving when "
                 "the vote happened. <b>Second and third reading:</b> a bill must be read three times in each chamber, on three different days. Both "
                 "chambers usually record their votes on passage at second reading. <b>Motion to table:</b> a Yea vote is a vote to set the amendment or motion aside. "
                 "Most questions are decided by a majority of the members voting. Overriding a veto takes two-thirds of the members voting in each chamber, and proposing a "
                 "change to the state constitution takes two-thirds of all the members elected to each chamber. <b>Budget sections:</b> state law requires "
                 "a roll call on each section of the yearly budget bill, so it has far more votes than other bills. Part 1A is the spending and Part 1B the "
                 "conditions on it. <b>Bill names</b> are the General Assembly’s own short summaries, as they read today. If a bill was later turned into "
                 "something else, earlier votes show the title printed with them.",
        "listed": "Every floor roll call on a bill or resolution printed in the House and Senate Journals for the 2025-2026 session and the 2027-2028 "
                  "session: passage, amendments, agreement to the other chamber’s changes, conference reports, veto overrides, budget sections and motions "
                  "about a bill. Not listed: votes taken by voice, which have no member-by-member record; confirmations of appointments; elections of "
                  "judges, board members and officers; and motions not about a bill, such as motions to adjourn. A few roll calls mentioned in "
                  "bills’ official histories are not printed in the Journals, so they are not listed. Committee votes are not included yet.",
        "who": "Party is shown as listed by the General Assembly today. Its list of last session’s members gives no party, so none is shown for members who have left.",
    },
}

CHAMBER = {"h": "H", "s": "S"}
OTHER = {"h": "Senate", "s": "House"}
TITLE = {"h": "Representative", "s": "Senator"}
BILL_WORDS = r"(?:(HOUSE|SENATE|H|S)\s*(?:BILL|JOINT RESOLUTION|CONCURRENT RESOLUTION|RESOLUTION|B|J|JR|CR|R)?\s*(?:NO|NUMBER)?)"
# What the build counts as a bill's main votes, and as votes about amendments.
KEY_STEP = re.compile(r"^(Passage|Agreeing to (the )?(House|Senate) amendments|Withdrawing (House|Senate) amendments|Conference report|Free conference report|Veto override|Adoption of the resolution)\b")
AMEND = re.compile(r"^Amendment\b|^Motion\b.*\bamendment\b")
DELAY = 2.0                # seconds between requests
BUDGET_MINUTES = 60        # South Carolina's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95           # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
MAX_FAILURES = 8           # consecutive failed requests before South Carolina stops for the day
LOOKS = (2, 7, 45, 100)    # Journals are completed and corrected after they are first posted (the Senate's for about three months): read again after these many days
READER = 1                 # raise this when the reading or wording of votes changes: every saved Journal is then read once more
PER_PAGE = 20              # bills asked for at a time
WHOLE = re.compile(r"</html>\s*$", re.I)

# The 2025-2026 session's changes of membership, from the Journals: the official list of that session gives no dates, leaves
# out one representative and puts one senator in the wrong district.
KNOWN = {"2025rs": {
    "1195454402": {"ch": "h", "name": 'Robert J. "RJ" May III', "last": "May", "d": "88",          # House Journal, Dec. 3, 2024 (members by district)
                   "to": "2025-08-07"},          # resigned (House Journal, Jan. 13, 2026)
    "0356818139": {"d": "15"},                   # Climer: the list says 5 (Senate Journal, Dec. 4, 2024: members by district)
    "1907386135": {"to": "2025-01-17"},          # Wheeler resigned (House Journal, Jan. 16, 2025)
    "1896590682": {"from": "2025-04-01"},        # Waters sworn in (House Journal, April 1, 2025); Pendarvis, elected in 2024, resigned before any vote
    "1645738439": {"from": "2026-01-13"},        # Scott sworn in (House Journal, Jan. 13, 2026)
    "1066761236": {"from": "2026-01-13"},        # Lastinger sworn in (the same)
    "0427840858": {"to": "2026-01-05"},          # B. J. Cox resigned (the same)
    "1344175976": {"from": "2026-01-13"},        # D. Mitchell sworn in (the same)
    "1394318015": {"to": "2026-01-05"},          # Murphy resigned (the same)
    "0605681746": {"from": "2026-01-13"},        # Ford sworn in (the same)
    "1424999829": {"to": "2026-01-12"},          # Nutt had resigned by then; no votes were taken between May 28, 2025 and that day
    "0193181795": {"from": "2026-01-13"},        # Bright sworn in (Senate Journal, Jan. 13, 2026)
}}


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", (s or "").replace("’", "'")).encode("ascii", "ignore").decode().lower()).strip()


def parse_bill(text: str):
    """'H. 3309', 'H 3309', 'H3309', 'S.28', 'House Bill 3309', 'HB 3309' -> 'H3309', 'S28' (None otherwise). A number is used once per
    General Assembly, whatever the kind: the Senate's start at 1, the House's at 3001."""
    t = re.sub(r"[.\s]+", " ", str(text or "")).strip().upper()
    m = re.fullmatch(BILL_WORDS + r"\s*0*(\d{1,4})", t)
    return f"{m.group(1)[0]}{int(m.group(2))}" if m and int(m.group(2)) else None


def bill_label(key: str) -> str:
    m = re.fullmatch(r"([HS])(\d+)", key or "")
    return f"{m.group(1)}. {m.group(2)}" if m else (key or "")


def session_start(year: int) -> int:
    """General Assemblies run for two years, from an odd year (2025-2026)."""
    return year if year % 2 else year - 1


def assembly(yr: int) -> int:
    return 126 + (yr - 2025) // 2


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year), or the General Assembly's number, 126."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"1[2-9]\d", v):
        return f"{2025 + 2 * (int(v) - 126)}rs"
    if re.fullmatch(r"\d{4}(rs)?", v):
        return f"{session_start(int(v[:4]))}rs"
    return None if v else f"{session_start(added.year)}rs"


def session_key(session: str) -> str:
    """'2025rs' -> '2025' (what promote.py writes as  session: …)."""
    return session[:4] if re.fullmatch(r"\d{4}rs", session or "") else ""


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def bill_url(key: str, session: str) -> str:
    return f"{SITE}/billsearch.php?billnumbers={key[1:]}&session={assembly(int(session[:4]))}&summary=B"


def general_election(year: int) -> dt.date:
    """The Tuesday after the first Monday in November."""
    d = dt.date(year, 11, 2)
    return d + dt.timedelta(days=(1 - d.weekday()) % 7)


def term_begins(yr: int) -> str:
    """The first day of a General Assembly's terms: the Monday after the election in the year before it meets."""
    return (general_election(yr - 1) + dt.timedelta(days=6)).isoformat()


def serving_session(today: dt.date) -> int:
    """The General Assembly whose members are serving: 2027 from Nov. 9, 2026."""
    yr = session_start(today.year)
    return yr + 2 if today.isoformat() >= term_begins(yr + 2) else yr


def text_of(fragment: str) -> str:
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last_request = 0.0
        self.failures = 0
        self.dir = data / "states" / "sc"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []
        self.lists: dict = {}

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (South Carolina): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, path: str) -> str:
        """One page, at least two seconds after the last request started and one after it finished. Consecutive
        failures are counted, so a site outage ends the day's reading early."""
        if OFF_LIMITS.match(path):
            raise FetchError(f"{path} is off limits (robots.txt)")
        wait = self.last_request + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.last_request = time.monotonic()
        try:
            try:          # the site sends .php and .htm addresses on to the same address without the ending
                out = fetch(SITE + re.sub(r"\.(php|htm)(?=\?|$)", "", path), timeout=90, tries=3)
            except FetchError as e:
                if "HTTP 404" not in str(e):
                    raise
                time.sleep(DELAY)
                out = fetch(SITE + path, timeout=90, tries=3)
            if not WHOLE.search(out[-400:]):          # cut short, unless the official page itself ends that way
                time.sleep(DELAY)
                if fetch(SITE + re.sub(r"\.(php|htm)(?=\?|$)", "", path), timeout=90, tries=3) != out:
                    raise FetchError(f"the page {path} was cut short")
        except FetchError:
            self.failures += 1
            raise
        finally:
            self.last_request = max(self.last_request, time.monotonic() - 1.0)
        self.failures = 0
        return out

    def index(self, ch: str) -> tuple[int, list]:
        """This year's list of Journals, read once per run."""
        if ch not in self.lists:
            self.lists[ch] = parse_index(self.get(f"/sessphp/{ch}journal.php"), ch)
        return self.lists[ch]

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures >= MAX_FAILURES)


# ---------------------------------------------------------------- reading a Journal

INLINE = re.compile(r"</?(?:b|i|u|a|font|span|sup|sub|em|strong|small|big|tt)\b[^>]*>", re.I)
TALLY = re.compile(r"(?:Yeas|Ayes)\W{0,4}(\d+)\W{1,4}(?:and\s+)?Nays\W{0,4}(\d+)((?:\W{1,4}[A-Z][A-Za-z ]{3,14}\W{0,4}\d+)*)\W*", re.I)
TAKEN = re.compile(r"(yeas and nays|ayes\W{1,3}and\W{1,3}nays)\b.*\btaken\b.*\bresulting as follows", re.I)
GROUP = re.compile(r"(?:Those (?:who|that) (?:voted|abstained|were)\b.*?\b(affirmative|negative|abstain\w*|present)\b.*|(AYES?|YEAS?|NAYS?|ABSTAIN\w*|ABSTENTIONS?|PRESENT|NOT VOTING))\s*:?")
TOTAL = re.compile(r"Total\W{0,5}(\d+)\b\s*(.*)", re.I)
# A bill's heading ("H. 5683--SENT TO THE SENATE") or its title ("S. 62 (Word version) -- Senators …", "(R. 62, H. 3247) --").
HEAD = re.compile(r"\(?(?:R\.?\s*\d+\s*[,;]?\s*)?(?:H\.)?([HS])\.?\s*(\d{1,4})\b(?!\.\d).{0,60}?(?:--|—|–| - )")
REF = re.compile(r"\b([HS])\.\s*(\d{1,4})\b(?!\.\d)")
SPEAKS = re.compile(r"(?:Reps?\.|REPS?\.|Senators?\b|The question\b|On motion\b|At \d|Pursuant\b|Having voted\b|By motion\b|The Senate (?:resumed|proceeded)\b|The House (?:resumed|proceeded)\b|Debate was\b)")
# "Rep. KING proposed the following Amendment No. 11 to S. 62 (LC-62.WAB0034H), which was tabled:"
PROPOSED = re.compile(r"(?:Reps?\.|Senators?|(The Committee on))\s(.+?),? (?:propose[sd]?\b.*?\bthe following|the following)\b[^()]{0,40}?\bamendment\b(?: No\.? ?(\d+[A-Z]?))?", re.I)


def lines_of(page: str) -> list[tuple[str, int, bool]]:
    """A Journal page as (text, Journal page number, is it in a list of names) lines, in order."""
    page = re.sub(r"<!--.*?-->|<script.*?</script>|<style.*?</style>", "", page, flags=re.S | re.I)
    out, pg = [], 0
    for i, part in enumerate(re.split(r"<pre[^>]*>(.*?)</pre>", page, flags=re.S | re.I)):
        if i % 2:
            out += [(ln.rstrip(), pg, True) for ln in htmlmod.unescape(re.sub(r"<[^>]+>", "", part)).splitlines() if ln.strip()]
            continue
        part = re.sub(r'<a name="?p(\d+)"?[^>]*>', "\x00\\1\x00", part, flags=re.I)
        for ln in re.split(r"<[^>]+>", re.sub(r"\s+", " ", INLINE.sub("", part))):
            for p in re.findall("\x00(\\d+)\x00", ln):
                pg = int(p)
            ln = re.sub(r"\s+", " ", htmlmod.unescape(re.sub("\x00\\d+\x00", "", ln))).strip()
            if ln:
                out.append((ln, pg, False))
    return out


def group_code(m: re.Match) -> str:
    w = (m.group(1) or m.group(2)).lower()
    if w.startswith(("affirm", "aye", "yea")):
        return "Y"
    return "N" if w.startswith(("neg", "nay")) else "A" if w.startswith("abst") else "?" + w


def roll_calls(lines: list) -> list[dict]:
    """Every roll call in a Journal: its printed totals, the names in each group, and the words around it."""
    out, i, last = [], 0, 0
    while i < len(lines):
        m = None if lines[i][2] else TALLY.fullmatch(lines[i][0])
        if not m:
            i += 1
            continue
        tot = {"Y": int(m.group(1)), "N": int(m.group(2))}
        rc = {"at": i, "pg": lines[i][1], "tally": lines[i][0], "tot": tot, "names": [], "odd": "", "since": last}
        for word, n in re.findall(r"([A-Za-z][A-Za-z ]+?)\W{0,4}(\d+)", m.group(3) or ""):
            if word.strip().lower().startswith("abst"):
                tot["A"] = int(n)
            elif int(n):
                rc["odd"] = f"the total “{word.strip()} {n}” is new to this page"
        cur, sums, j = "", {}, i + 1
        while j < len(lines):
            t, _, pre = lines[j]
            t = t.strip()
            g, s = GROUP.fullmatch(t), TOTAL.fullmatch(t)
            after = TOTAL.fullmatch(lines[j + 1][0].strip()) if j + 1 < len(lines) else None
            if not cur and not g and not s and after and set(sums) == {"Y"} and int(after.group(1)) == tot["N"] == len(t.split()):
                # The "NAYS" heading was left out (Senate, April 23, 2026, H. 5127), but the names and their total are there.
                rc["names"] += [(x, "N") for x in t.split()]
                cur = "N"
            elif pre and cur:
                rc["names"] += [(x.strip(), cur) for x in re.split(r"\s{2,}", t) if x.strip()]
            elif g and not pre:
                cur = group_code(g)
            elif s:          # "Total--45", sometimes with the next group's heading on the same line
                if cur:
                    sums[cur] = sums.get(cur, 0) + int(s.group(1))
                g = GROUP.fullmatch(s.group(2).strip())
                cur = group_code(g) if g else ""
                if s.group(2).strip() and not g:
                    break
            else:
                break
            j += 1
        rc["sums"], rc["end"] = sums, j
        out.append(rc)
        i = last = max(j, i + 1)
    return out


PART = re.compile(r"PART I([AB])\s*$|Debate was resumed\b.*\bconsideration of Part I([AB])\b", re.I)
ITEM = re.compile(r"Veto (?:No\. ?)?(\d+)\b(?! ?-)(.*?)(?:(?:,| -) (?:Part|Section|Page)\b.*)?$")          # "Veto 1 Department of Education, Part IB, Section 1, …"
AGAIN = re.compile(r"\bmoved to reconsider the vote whereby (?:the )?Veto (?:No\. ?)?(\d+)()\b")
ASKS = re.compile(r"\b(moved|question|motion|unanimous consent to)\b|\bshall\b.*\?", re.I)          # puts a question to the chamber
DECIDED = re.compile(r", which was (agreed to|adopted|rejected|tabled|not agreed to)\.?$", re.I)          # a motion already settled without a roll call


def bill_at(lines: list, upto: int) -> int:
    """The line of the last bill heading or title before this one (-1 if there is none)."""
    for k in range(upto - 1, -1, -1):
        if not lines[k][2] and HEAD.match(lines[k][0]):
            return k
    return -1


def key_of(m: re.Match) -> str:
    return m.group(1).upper() + str(int(m.group(2)))


def describe(lines: list, rc: dict, ch: str, people=lambda s: "") -> dict:
    """Which bill a roll call is about, the question in plain words and its outcome. 'bill' is '' for votes that are not
    about a bill (adjourning, confirming an appointment, electing someone)."""
    # The question: the last thing said before the vote, without "Rep. X demanded the yeas and nays".
    k, said = rc["at"] - 1, []
    while k >= rc["since"] and len(said) < 3:
        t = lines[k][0]
        if lines[k][2] or HEAD.match(t):
            break
        lead = TAKEN.search(t)
        rest = re.sub(r"(?:(?:Reps?\.|Senators?)[^.]*?|The|and|, ?)?\s*[\"“”']*(?:yeas and nays|ayes\W{1,3}and\W{1,3}nays)\b.*$", "", t, flags=re.I).strip() if lead else t
        if rest:
            said.append(rest)
        if rest and ASKS.search(rest):
            break
        k -= 1
    q = said[-1] if said and ASKS.search(said[-1]) and not DECIDED.search(said[-1]) else ""
    if not q and k - 1 >= rc["since"] and HEAD.match(lines[k][0]) and re.search(r"\bmoved that the Committee of Conference on the following\b", lines[k - 1][0]):
        q = lines[k - 1][0]          # the motion is printed above the bill's title
    if re.search(r"\bto table the motion\b(?! to)", q, re.I):          # which motion: the one made just before
        before = next((lines[j][0] for j in range(k - 1, max(k - 6, rc["since"] - 1), -1) if re.search(r"\bmoved\b", lines[j][0])), "")
        if motion_words(before):
            q = re.sub(r"\bto table the motion\b.*", f"to table the motion to {motion_words(before)}", q, flags=re.I)
    o = " ".join(x[0] for x in lines[rc["end"]:rc["end"] + 1])[:600]
    y, n = rc["tot"]["Y"], rc["tot"]["N"]
    none = {"bill": "", "act": "", "res": "", "q": q, "o": o}

    both = f"{q} {o}"
    if re.search(r"\bappointments?\b.*\bconfirm|\bconfirmation of\b|\bduly elected\b|\bnominat|\bnominees\b|\bslate of\b", both, re.I):
        return none
    if re.search(r"\b(adjourn(ed|s)?(?! (?:\(postpone\) )?debate)|receded?(?! from .{0,30}\bamendment)|recess|stand at ease)\b", q or o, re.I) or \
            any(re.match(r"The following named (Senators|Representatives)\b", x[0]) for x in lines[max(0, rc["at"] - 3):rc["at"] + 4]):          # a joint assembly
        return none

    at = bill_at(lines, rc["at"])
    bill = key_of(HEAD.match(lines[at][0])) if at >= 0 else ""
    named = list(dict.fromkeys(a + str(int(b)) for a, b in REF.findall(q)))
    if len(named) == 1:
        bill = named[0]          # "moved … to call H. 4216 from the Contested Calendar"
    elif len(named) > 1:
        bill = ""
    if not bill or not named and re.search(r"\b(vary the order|order of the day|motion period|contested calendar)\b", q, re.I):
        return none

    # The amendment being considered: the last one proposed since the bill came up.
    amd, by, fate = "", "", ""
    for j in range(rc["at"] - 1, max(at, 0), -1):
        t, _, pre = lines[j]
        num = re.fullmatch(r"Amendment No\.? ?(\d+[A-Z]?)", lines[j - 1][0], re.I)          # the Senate prints it on the line before
        before = num.group(1) if num else ""
        p = None if pre else PROPOSED.match(t)
        if p:
            amd = p.group(3) or before
            amd = "" if re.search(r"[a-z]", amd) else amd          # "No. 2o" is a misprint, and which number was meant is not known
            by = (p.group(2) + " Committee") if p.group(1) else people(p.group(2))
            fate = (re.search(r"\bwhich was (adopted|rejected|not adopted)\b", t, re.I) or ["", ""])[1].lower()
            break
    amendment = "amendment" + (f" {amd}" if amd else "") + (f" ({by})" if by else "")
    act, res = question(q, o, ch, y, n, amendment, fate)
    if act.startswith("Budget section") and "Part" not in act:          # the House votes on Part IA (the money) and Part IB (the provisos) separately
        part = next(((m.group(1) or m.group(2)).upper() for j in range(rc["at"] - 1, -1, -1) if not lines[j][2] and (m := PART.match(lines[j][0]))), "")
        act += f", Part 1{part}" if part else ""
    if act.startswith("Veto override"):          # the budget's items are vetoed, and voted on, one by one
        near = range(rc["at"] - 1, max(rc["since"], at - 4) - 1, -1)
        item = next((m for j in near if not lines[j][2] and (m := ITEM.match(lines[j][0]) or AGAIN.search(lines[j][0]))), None)
        if item and item.re is AGAIN:          # taken up again: what it is about was printed the first time
            item = next((m for j in range(near[-1], -1, -1) if not lines[j][2] and (m := ITEM.match(lines[j][0])) and m.group(1) == item.group(1)), item)
        if item:
            of = item.group(2).strip(" .,:-")
            act = act.replace("Veto override", f"Veto override, item {item.group(1)}" + (f" ({of})" if 3 < len(of) < 80 else ""), 1)
    # About a veto: the words say so, or the bill is headed as already ratified ("R. 271, H. 5150").
    veto = bool(re.search(r"\bveto", f"{act} {both}", re.I)) or at >= 0 and bool(re.match(r"\(?R\.?\s*\d", lines[at][0]))
    return {"bill": bill, "act": act, "res": res, "q": q, "o": o, "veto": veto}


# "H. 3305 (Word version) -- Rep. W. Newton: A BILL TO AMEND …"
PRINTED = re.compile(r": ?(AN? (?:BILL|ACT|JOINT RESOLUTION|CONCURRENT RESOLUTION|HOUSE RESOLUTION|SENATE RESOLUTION|RESOLUTION)\b.*)")
CODE = re.compile(r"\b\d{1,2}[A-Z]?-\d{1,3}-\d+")          # a section of the Code of Laws: 15-38-15
COMMON = set("relating section sections bill amend amending adding south carolina code laws that with from such other chapter title article provide provides providing "
             "require requirements purposes certain define necessary conforming changes make terms repealing reserved subsection state must this shall resolution joint".split())


def subject(text: str) -> set:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in COMMON}


def unrelated(a: str, b: str) -> bool:
    """Do two titles of one bill share hardly a word? (Short titles are never called unrelated.)"""
    x, y = subject(a), subject(b)
    return min(len(x), len(y)) >= 3 and len(x & y) < 0.1 * min(len(x), len(y))


def printed_title(lines: list, key: str, upto: int) -> str:
    """The bill's title as last printed above this line, in this chamber's Journal of that day."""
    for k in range(upto, -1, -1):
        m = None if lines[k][2] else HEAD.match(lines[k][0])
        t = PRINTED.search(lines[k][0]) if m and key_of(m) == key else None
        if t:
            return t.group(1)
    return ""


def replaced(lines: list, R: list) -> dict:
    """Bills whose whole text was replaced that day with something else: {'H3430': how many of the day's roll calls came before}. The
    amendment must strike everything, be printed as adopted, change other sections of the Code and share few words with the bill's title."""
    out = {}
    for i, (t, _, pre) in enumerate(lines):
        if pre or not re.search(r"\b(?:striking|deleting) all after the (?:enacting|resolving) words", t, re.I) or not any(
                re.search(r"\bamendment\b.*\bwhich was adopted\b", x[0], re.I) for x in lines[max(0, i - 3):i + 1]):
            continue
        at = bill_at(lines, i)
        key = key_of(HEAD.match(lines[at][0])) if at >= 0 else ""
        title, end = printed_title(lines, key, i), i + 1
        while end < len(lines) and not re.match(r"Renumber sections|Amend title", lines[end][0]):
            end += 1
        text = " ".join(x[0] for x in lines[i + 1:end])
        words = subject(title)
        if len(words) > 3 and len(words & subject(text)) < 0.33 * len(words) and not set(CODE.findall(title)) & set(CODE.findall(text[:6000])):
            out.setdefault(key, sum(1 for rc in R if rc["at"] < i))
    return out


def motion_words(q: str) -> str:
    """'Rep. X moved that Rule 3.9 be invoked' -> 'invoke Rule 3.9'; '… moved to recommit the Bill.' -> 'recommit the bill'."""
    q = re.sub(r"(?:, which was\b.*| and requested\b.*|, pursuant to\b.*)$", "", q.strip())
    m = re.search(r"\bmoved that (Rule [\d.]+) be (invoke|waive)d", q, re.I)
    if m:
        return f"{m.group(2).lower()} {m.group(1)}"
    if re.search(r"\bmoved (?:to invoke )?cloture\b", q, re.I):
        return "end debate (cloture)"
    m = re.search(r"\bmoved (?:under (?:the provisions of )?Rule [\d.A-Z]+,? )?(?:that the (?:House|Senate) (?:now |do now )?|to )(.+?)\.?$", q, re.I) or re.search(r"\bmotion to (.+?)\.?$", q, re.I)
    return plain(re.sub(r"^resolve itself\b", "resolve", m.group(1))) if m and len(m.group(1)) < 140 else ""


NO = re.compile(r"\b(refused|rejected|not adopted|not agreed|failed|nonconcurred|non-concurred|not granted|not tabled|not waived|was lost|not concur)\b", re.I)


def question(q: str, o: str, ch: str, y: int, n: int, amendment: str, fate: str = "") -> tuple[str, str]:
    """The question and the outcome in plain words. The outcome is left out if the Journal's words and the count disagree."""
    other, no, won = OTHER[ch], bool(NO.search(o)), y > n

    def sure(act: str, yes: str, lost: str = "Failed", two_thirds: bool = False) -> tuple[str, str]:
        if not no and won:
            return act, yes
        if no and not won:
            return act, lost
        if no and (two_thirds or re.search(r"\bnecessary vote", o, re.I)):          # 29-17 is not enough to propose a constitutional amendment
            return f"{act} (more than a majority needed)", lost
        return act, ""

    # ---- motions to table: a Yea is a vote to set something aside, and a majority decides
    t = re.search(r"\b(?:moved|motion) to (?:table|lay) (.+?)(?: on the table)?(?:, which\b.*|, pursuant\b.*| and requested\b.*|;.*|\.)?$", q, re.I)
    if not t and not won and fate in ("rejected", "not adopted") and re.search(r"\bamendment was tabled\b", o, re.I):
        # House, May 19, 2026, H. 5683: no motion to table is printed, the amendment "was rejected", and 32-77 would not have tabled it.
        return amendment[:1].upper() + amendment[1:], "Rejected"
    if t or re.search(r"\b(was tabled|refused to table|laid on the table|motion to table failed)\b", o, re.I):
        what = t.group(1).strip() if t else ""
        m = re.search(r"\bthe (motion to .+?|amendment|bill|resolution|joint resolution|concurrent resolution) was (?:tabled|laid)|refused to table (?:the )?(.+?)\.?$", o, re.I)
        if m and (not what or re.fullmatch(r"the motion", what, re.I)):
            what = "the " + (m.group(1) or m.group(2))
        if re.search(r"\bamendment\b", what, re.I) and not re.search(r"motion to", what, re.I):
            what = amendment
        clash = not t and won == bool(NO.search(o) or re.search(r"\brefused to table\b", o, re.I))          # with no motion printed, the words must fit the count
        return f"Motion to table {plain(what) or 'the motion'}", "" if clash else "Agreed to" if won else "Failed"

    # ---- the budget, section by section
    m = re.match(r"(?:So, )?(Sections? [\dA-Z][\w, &-]*?)(?:, as amended)?,? (?:was|were) (?:then )?(adopted|rejected|not adopted)", o)
    if m:
        s = re.sub(r"^Sections? ", "", m.group(1)).strip(" ,")
        return sure(f"Budget section {s}", "Adopted", "Rejected")

    # ---- a veto
    if re.search(r"\bveto\b.*\b(overridden|sustained)\b", o, re.I) or re.search(r"\bveto\b.*\bnotwithstanding", q, re.I):          # not "moved to continue Veto Nos. 45 through 73"
        if re.search(r"\boverridden\b", o, re.I) and won:
            return "Veto override", "Overridden"
        if re.search(r"\bsustained\b", o, re.I):
            return "Veto override" + (" (two-thirds needed)" if won else ""), "Veto sustained"
        return "Veto override", ""

    # ---- passage
    m = re.search(r"\bread (?:the |a )?(second|third) time\b", o, re.I)
    if m and not re.search(r"\breconsider", q, re.I):
        return sure(f"Passage on {m.group(1).lower()} reading", "Passed")
    m = re.search(r"\bquestion\b.*\b(second|third) reading of the\b", q, re.I)
    if m:
        return sure(f"Passage on {m.group(1).lower()} reading", "Passed")

    # ---- conference committees
    if re.search(r"free conference", f"{q} {o}", re.I) and re.search(r"\b(powers|resolve the Committee|be resolved into)\b", f"{q} {o}", re.I):
        return sure("Motion to allow a free conference committee", "Agreed to", two_thirds=True)
    if re.search(r"(conference report|report of (?:the )?committee of (?:free )?conference)", f"{q} {o}", re.I):
        free = re.search(r"free conference", f"{q} {o}", re.I)
        return sure("Free conference report" if free else "Conference report", "Adopted", "Rejected", two_thirds=bool(free))

    # ---- a chamber's own amendments, given up, and the other chamber's
    own = OTHER["s" if ch == "h" else "h"]
    if re.search(r"\brecede[sd]? from\b.{0,30}\bamendment", f"{q} {o}", re.I):
        return sure(f"Withdrawing {own} amendments", "Agreed to")
    if re.search(rf"\b{other} amendments\b", f"{q} {o}", re.I):
        if re.search(rf"\b{other} amendments were amended\b", o, re.I):
            return sure(f"Agreeing to {other} amendments with changes", "Agreed to")
        return sure(f"Agreeing to {other} amendments", "Agreed to", "Rejected")

    # ---- amendments
    if re.search(r"\bthe amendment was (then )?(adopted|rejected|not adopted)\b", o, re.I) or re.search(r"\badoption of (the|this) amendment\b", q, re.I):
        return sure(amendment[:1].upper() + amendment[1:], "Adopted", "Rejected")

    # ---- resolutions
    if re.search(r"\b(resolution)\b.*\b(was|were) (then )?(adopted|agreed to|rejected|not adopted)\b", o, re.I) and not re.search(r"\bmoved\b", q, re.I):
        return sure("Adoption of the resolution", "Passed")
    if re.search(r"\bpassage of the\b", q, re.I):
        return sure("Passage on second reading" if ch == "h" else "Passage", "Passed")
    if re.search(r"\badoption of the (concurrent |joint |house |senate )?resolution\b", q, re.I):
        return sure("Adoption of the resolution", "Passed")

    # ---- other motions about the bill
    if re.search(r"\bcloture\b", f"{q} {o}", re.I):
        return sure("Motion to end debate (cloture)", "Agreed to", two_thirds=True)
    if re.search(r"\bwaive the two.hour time limit\b", q, re.I):
        return sure("Motion to waive the two-hour limit (Senate Rule 15A)", "Agreed to", two_thirds=True)
    m = re.search(r"\bRule (15[AB]?)\b", q)
    if m and re.search(r"brought to a close|limit|no further amendments", q, re.I):
        return sure(f"Motion to {'end' if 'brought to a close' in q else 'limit'} debate (Senate Rule {m.group(1)})", "Agreed to", two_thirds=True)
    if re.search(r"\bquestion\b.*\bconsideration of the amendment on third reading\b", q, re.I):
        return sure("Motion to consider an amendment on third reading", "Agreed to", two_thirds=True)
    if re.search(r"\bspecial order\b", q, re.I) and re.search(r"\b(moved|motion)\b", q, re.I):
        return sure("Motion to make the bill a special order", "Agreed to", two_thirds=True)
    if re.search(r"\bto call .{1,40} from the Contested Calendar\b", q, re.I):
        return sure("Motion to take up the bill from the Contested Calendar", "Agreed to", two_thirds=True)
    m = re.search(r"\bwaive (?:the provisions of )?(?:the .{3,40}? under the provisions of )?(Rule [\d.A-Z]+)\b", q, re.I) or re.search(r"\b(Rule [\d.A-Z]+?)\.? was waived", o)
    if m:
        return sure(f"Motion to waive {m.group(1).rstrip('.').replace('RULE', 'Rule')}", "Agreed to", two_thirds=True)
    return sure(f"Motion to {motion_words(q)}", "Agreed to", two_thirds=True) if motion_words(q) else ("", "")


def plain(s: str) -> str:
    """Journal capitals toned down: 'recommit the Bill to the Committee on Judiciary' -> 'recommit the bill to …'."""
    s = re.sub(r"\(word version\)", "", s.strip(" ."), flags=re.I)
    s = re.sub(r"\b(Bill|Joint Resolution|Concurrent Resolution|Resolution|Amendment|Section|Motion)\b(?! No| \d)", lambda m: m.group(0).lower(), s)
    s = re.sub(r"\bthe ruling of (?:the )?(?:ACTING )?(?:SPEAKER|PRESIDENT|chair)\b.*", "the chair’s ruling", s, flags=re.I)
    s = re.sub(r"\bappeal the Ruling of.*", "appeal the chair’s ruling", s, flags=re.I)
    s = re.sub(r"\badjourn debate\b", "adjourn (postpone) debate", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- members

SUFFIX = re.compile(r",?\s+(Jr\.?|Sr\.?|II|III|IV|Ph\.?\s?D\.?|M\.?D\.?|D\.?M\.?D\.?|Esq\.?)$", re.I)


def surname(name: str) -> str:
    while SUFFIX.search(name):
        name = SUFFIX.sub("", name)
    return name.split()[-1] if name.split() else ""


def parse_member_list(page: str, ch: str) -> list[dict]:
    """Seats on an official list. Today's list also gives party, phone and office; a past session's only names."""
    out = []
    for blk in page.split('<div class="memberOutline">')[1:]:
        d = re.search(r'href="/member\.php\?code=(\d+)[^"]*">\s*District (\d+)\s*</a>', blk)
        n = re.search(r'class="membername"[^>]*>(.*?)</a>\s*(?:\(([A-Z])\))?', blk, re.S)
        if not d or not n or not text_of(n.group(1)).startswith(TITLE[ch] + " "):
            continue
        get = lambda k: text_of((re.search(rf'<div id="{k}">(.*?)</div>', blk, re.S) or [0, ""])[1])  # noqa: E731
        name = text_of(n.group(1))[len(TITLE[ch]) + 1:]
        pic = re.search(r'<img[^>]*class="memberpic"[^>]*src="(/images/members/current/%s\.jpg(?:\?v=\d+)?)"' % d.group(1), blk)
        out.append({"pid": d.group(1), "name": name, "last": surname(name), "d": str(int(d.group(2))), "party": n.group(2) or "",
                    "phone": get("phone"), "address": get("address"), "photo": SITE + pic.group(1) if pic else ""})
    return out


def office_lines(address: str) -> list[str]:
    """A Columbia office address in two lines. Anything that is not in Columbia is not used: it could be a home."""
    m = re.fullmatch(r"(.+?),\s*(columbia),?\s*(?:SC)?\s*(\d{5}(?:-\d{4})?)?", address or "", re.I)
    return [m.group(1).strip(), "Columbia, SC" + (f" {m.group(3)}" if m.group(3) else "")] if m else []


def parse_leader(page: str, ch: str) -> str:
    """The member number of the Speaker of the House or the President of the Senate, from the officers page."""
    m = re.search(r'href="/member\.php\?code=(\d+)[^"]*">\s*%s\s+-\s' % {"h": "Speaker", "s": "President"}[ch], page)
    return m.group(1) if m else ""


def parse_member_page(page: str, name: str) -> dict | None:
    """Party, counties, committees and the Columbia office on a member's page; None if it is not that member's."""
    h = re.search(r'<h2 class="barheader">(.*?)</h2>', page, re.S)
    if not h or fold(name) not in fold(text_of(h.group(1))):
        return None
    out = {}
    m = re.search(r">\s*(Republican|Democrat|Independent)\b[^<]*<", page)
    out["party"] = m.group(1)[0] if m else ""
    m = re.search(r">\s*District (\d+) - <span[^>]*>(.*?)</span>", page, re.S)
    out["d"], out["county"] = (str(int(m.group(1))), text_of(m.group(2)).replace(" & ", " and ").replace("Counties", "counties")) if m else ("", "")
    m = re.search(r"<h2[^>]*>\s*Columbia Address\s*</h2>(.*?)</div>", page, re.S)
    col = m.group(1) if m else ""
    a = re.search(r"<p[^>]*>(.*?)</p>", col, re.S)
    out["office"] = office_lines(text_of(a.group(1))) if a else []
    p = re.search(r"Business Phone\s*</span>\s*(\([\d]{3}\) ?\d{3}-\d{4})", col)
    out["phone"] = p.group(1) if p else ""
    roles = {"Chairman": "Chair", "Chairwoman": "Chair", "Chair": "Chair", "V.C.": "Vice Chair", "1st V.C.": "First Vice Chair", "2nd V.C.": "Second Vice Chair",
             "3rd V.C.": "Third Vice Chair", "Secy./Treas.": "Secretary-Treasurer", "Secy.": "Secretary", "Treas.": "Treasurer", "Ex.Officio Member": "Ex Officio"}
    out["committees"] = []
    for c in re.findall(r'href="/committee\.php\?chamber=[HSJ]#[^"]*"[^>]*>(.*?)</a>', page, re.S | re.I):
        role = re.search(r"<span[^>]*>(.*?)</span>", c, re.S)
        cname, r = re.sub(r" Com\.$", "", text_of(re.sub(r"<span.*", "", c, flags=re.S)).rstrip(" ,")), text_of(role.group(1)) if role else ""
        out["committees"].append(cname + (f" ({roles.get(r, r)})" if r else ""))
    return out


def serving(m: dict, session: str, date: str) -> bool:
    t = (m.get("terms") or {}).get(session)
    return bool(t) and (not t.get("from") or t["from"] <= date) and (not t.get("to") or date <= t["to"])


def record_id(r: dict, ch: str, by_pid: dict, members: dict) -> str:
    """Our record for a line of the official list. Normally the official member number; if a number is given to
    someone else, or someone is given a new number, the person keeps one record and no one's votes change hands."""
    def alike(m: dict, r: dict) -> int:
        return (fold(m["last"]) == fold(r["last"])) + (fold(m["name"]).split()[0] == fold(r["name"]).split()[0]) + (m["d"] == r["d"])
    here = [m for m in members.values() if m["ch"] == ch]
    mine = [m for m in here if m["pid"] == r["pid"]]
    for m in mine:
        if alike(m, r) >= 2:          # a new surname, a new district or a fuller first name, but not two of them
            return m["id"]
    for m in here:
        if (fold(m["name"]) == fold(r["name"]) or alike(m, r) == 3) and not (m["pid"] in by_pid and alike(m, by_pid[m["pid"]]) >= 2):
            return m["id"]
    mid = f"{ch}{r['pid']}"
    if mid in members:
        print(f"  member number {r['pid']} now belongs to {r['name']}, not {members[mid]['name']}", flush=True)
        for m in mine:
            m["url"], m["pid"] = "", ""
    while mid in members:
        mid += "b"
    return mid


def update_members(run: Run) -> dict:
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    today, yr = run.today.isoformat(), serving_session(run.today)
    session = f"{yr}rs"
    for ch in ("h", "s"):
        cname, seats = CONFIG["chambers"][ch]["name"], CONFIG["chambers"][ch]["seats"]
        try:
            rows = parse_member_list(run.get(f"/member.php?chamber={CHAMBER[ch]}"), ch)
        except FetchError as e:
            run.problem(f"the {cname} member list could not be read ({e}); kept the saved list")
            continue
        found = {r["d"] for r in rows}
        if len(found) < seats * 0.85 or sum(1 for r in rows if r["party"]) < len(rows) * 0.85:
            run.problem(f"only {len(found)} of {seats} {cname} seats found on the official list; kept the saved list")
            continue
        before = [m for m in members.values() if m["ch"] == ch]
        first = not any(session in (m.get("terms") or {}) for m in before)          # the first list read since this term began
        if first and before and (ch == "h" or (yr - 1) % 4 == 0):
            # Until the site posts the new members, its list still shows the old ones. (Senators were last elected in 2024, next in 2028.)
            old = {(m["pid"], m["d"]) for m in before if m.get("current")}
            if old and len({(r["pid"], r["d"]) for r in rows} & old) > len(old) * 0.97 and run.today < dt.date(yr, 1, 20):
                print(f"  the official {cname} list does not show the new members yet; kept the saved list", flush=True)
                roster_check.listed(run)
                continue
        empty = sorted({str(d) for d in range(1, seats + 1)} - found, key=int)
        if first and len(empty) > seats * 0.05:
            run.problem(f"the new {cname} list is missing {len(empty)} of {seats} districts; kept the saved members until it is complete")
            continue
        if first and empty:
            print(f"  the official {cname} list shows no member for District {', '.join(empty)}", flush=True)
        try:
            leader = parse_leader(run.get(f"/member.php?chamber={CHAMBER[ch]}&order=O"), ch)
        except FetchError as e:
            leader = ""
            print(f"  {cname} officers could not be read ({e}); kept the saved leader", flush=True)
        leader = leader if leader in {r["pid"] for r in rows} else ""
        listed, by_pid = set(), {r["pid"]: r for r in rows}
        roster_check.listed(run, ch, [(r["d"], r["name"]) for r in rows])
        for r in rows:
            mid = record_id(r, ch, by_pid, members)
            listed.add(mid)
            m = members.setdefault(mid, {"id": mid, "ch": ch, "first_seen": today})
            m.pop("missing", None)
            m.pop("left", None)
            m.update({"pid": r["pid"], "name": r["name"], "last": r["last"], "d": r["d"], "party": r["party"], "current": True, "last_seen": today,
                      "url": f"{SITE}/member.php?code={r['pid']}"})
            if r.get("photo"):
                m["photo_src"] = r["photo"]
            if office_lines(r["address"]):
                m["office"] = office_lines(r["address"])
            if re.fullmatch(r"\(\d{3}\) ?\d{3}-\d{4}", r["phone"]):
                m["phone"] = r["phone"]
            t = m.setdefault("terms", {}).get(session)
            if not t or t["d"] != r["d"]:
                # Someone new during a term is counted from the first day a Journal names them (see read_journal).
                m["terms"][session] = {"d": r["d"], "from": term_begins(yr) if first else today, "to": ""} | ({} if first else {"new": True})
            if leader:
                lead = r["pid"] == leader
                m["leader"] = ch if lead else None
                m["role"] = {"h": "Speaker of the House", "s": "President of the Senate"}[ch] if lead else ""
        for m in before:
            if m["id"] in listed or not m.get("current"):
                continue
            # Gone from the list during a term: confirmed on a second day, in case the list was incomplete.
            if not first and m["d"] not in found and m.setdefault("missing", today) == today:
                run.problem(f"{m['name']} ({cname} District {m['d']}) is no longer on the official list; checked again on the next run")
                continue
            m["current"], m["leader"], m["role"] = False, None, ""
            m["left"] = term_begins(yr) if first else m.pop("missing", today)
            if not first and session in m["terms"] and not m["terms"][session].get("to"):
                m["terms"][session]["to"] = m["left"]
        dup = [d for d in found if sum(r["d"] == d for r in rows) > 1]
        if dup:
            run.problem(f"the official {cname} list shows two members for District {', '.join(sorted(dup, key=int))}")
    save_members(run, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"South Carolina members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former", flush=True)
    return members


def add_past_session(run: Run, yr: int, members: dict) -> None:
    """The members of an earlier General Assembly, so that its roll calls can be matched. Read once."""
    session = f"{yr}rs"
    for ch in ("h", "s"):
        cname, seats = CONFIG["chambers"][ch]["name"], CONFIG["chambers"][ch]["seats"]
        if any(session in (m.get("terms") or {}) for m in members.values() if m["ch"] == ch):
            continue
        try:
            rows = parse_member_list(run.get(f"/member.php?chamber={CHAMBER[ch]}&session={assembly(yr)}"), ch)
        except FetchError as e:
            run.problem(f"the {cname} member list for {yr}-{yr + 1} could not be read ({e})")
            continue
        known = KNOWN.get(session, {})
        rows += [dict(x, pid=k) for k, x in known.items() if x.get("ch") == ch and k not in {r["pid"] for r in rows}]
        if len(rows) < seats * 0.95:
            run.problem(f"the {cname} member list for {yr}-{yr + 1} shows only {len(rows)} members; read again on the next run")
            continue
        by_pid = {r["pid"]: r for r in rows}
        for r in by_pid.values():
            fix = known.get(r["pid"], {})
            r["d"] = fix.get("d", r["d"])
            mid = record_id(r, ch, by_pid, members)
            m = members.setdefault(mid, {"id": mid, "ch": ch, "first_seen": run.today.isoformat(), "pid": r["pid"], "name": r["name"], "last": r["last"], "d": r["d"],
                                         "party": "", "current": False, "left": fix.get("to") or term_begins(yr + 2), "leader": None, "role": "",
                                         "url": f"{SITE}/member.php?code={r['pid']}&session={assembly(yr)}"})
            m.setdefault("terms", {})[session] = {"d": r["d"], "from": fix.get("from") or term_begins(yr), "to": fix.get("to") or ""}
    save_members(run, members)


def update_details(run: Run, members: dict) -> None:
    """Counties and committees from each member's page: new members first, then the oldest read, so everyone is read
    again about once a week."""
    week = (run.today - dt.timedelta(days=6)).isoformat()
    todo = sorted((m for m in members.values() if m.get("current") and (m.get("details_checked") or "") < week),
                  key=lambda m: m.get("details_checked") or "")
    never = sum(1 for m in todo if not m.get("details_checked"))
    todo = todo[:max(never, 30)]
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    done = 0
    for m in todo:
        if run.out_of_time():
            break
        try:
            info = parse_member_page(run.get(m["url"][len(SITE):]), m["name"])
        except FetchError as e:
            print(f"  the page for {m['name']} could not be read ({e})", flush=True)
            continue
        m["details_checked"] = run.today.isoformat()
        if not info:
            print(f"  the page for {m['name']} shows someone else or nothing; kept what is saved", flush=True)
            continue
        done += 1
        m["committees"] = info["committees"]
        if info["d"] == m["d"] and info["county"]:
            m["county"] = info["county"]
        for k in ("office", "phone"):
            if info[k]:
                m[k] = info[k]
    print(f"South Carolina: {done} members' pages read", flush=True)


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("last", ""), m["id"]))}, pretty=True)


# ---------------------------------------------------------------- names on roll calls

def squash(name: str) -> str:
    return re.sub(r"[^a-z-]", "", fold(name))


def match_name(label: str, ch: str, session: str, date: str, members: dict) -> dict | None:
    """The one member serving on that day whose name on the roll call this is: 'Alexander', 'J. E. Johnson'."""
    here = [m for m in members.values() if m["ch"] == ch and serving(m, session, date)]
    want = squash(label)
    hits = [m for m in here if squash(m["last"]) == want]          # the surname alone, when only one member has it
    if len(hits) == 1:
        return hits[0]
    hits = [m for m in here if want and want in (m.get("short") or {}).get(session, [])]          # the name on official lists of sponsors
    if len(hits) == 1:
        return hits[0]
    m0 = re.fullmatch(r"((?:[A-Z][a-z]?\.\s*)+)(.+)", label.strip())
    if not m0:
        return None
    first = re.findall(r"[A-Z]", m0.group(1))
    hits = []
    for m in here:
        if squash(m["last"]) != squash(m0.group(2)):
            continue
        given = iter(w[0] for w in re.findall(r"[A-Za-z]+", m["name"][:m["name"].rfind(m["last"])]))
        if all(c in given for c in first):          # J. E. Johnson: Jeffrey E. "Jeff" Johnson
            hits.append(m)
    return hits[0] if len(hits) == 1 else None


def check(rc: dict, ch: str, session: str, date: str, members: dict) -> tuple[dict, dict, dict, str]:
    """Each member's vote and district on this roll call, and the totals; problem text if anything does not add up."""
    if rc["odd"]:
        return {}, {}, {}, rc["odd"]
    strange = next((c for _, c in rc["names"] if c not in "YNA"), "") or next((c for c in rc["sums"] if c not in "YNA"), "")
    if strange:
        return {}, {}, {}, f"a group of names ({strange[1:]}) is new to this page"
    pos, d, seats = {}, {}, {}
    for label, code in rc["names"]:
        m = match_name(label, ch, session, date, members)
        if not m:
            return {}, {}, {}, f"the name {label} does not match exactly one member serving that day"
        if m["id"] in pos:
            return {}, {}, {}, f"{label} is listed twice"
        dist = m["terms"][session]["d"]
        if dist in seats:
            return {}, {}, {}, f"two members are listed for District {dist}"
        seats[dist] = pos[m["id"]] = code
        d[m["id"]] = dist
    for k in "YNA":
        n = sum(1 for c in pos.values() if c == k)
        if n != rc["tot"].get(k, 0) or (k in "YN" or n) and n != rc["sums"].get(k, 0):
            return {}, {}, {}, "the names printed do not add up to the totals printed with them"
    if not pos:
        return {}, {}, {}, "no names are printed with it"
    for m in members.values():          # everyone else serving that day
        if m["ch"] == ch and m["id"] not in pos and serving(m, session, date) and m["terms"][session]["d"] not in seats and not m["terms"][session].get("new"):
            pos[m["id"]], d[m["id"]] = "X", m["terms"][session]["d"]
    return pos, d, {"Y": rc["tot"]["Y"], "N": rc["tot"]["N"], "X": sum(1 for c in pos.values() if c == "X"), "E": 0, "A": rc["tot"].get("A", 0)}, ""


# ---------------------------------------------------------------- bills

def parse_bills(page: str, yr: int) -> dict:
    """{'H3309': {'title', 'synopsis', 'status', 'chapter', 'passed', 'rolls', 'sponsors'}} from the official bill lookup."""
    if f"Session {assembly(yr)} - ({yr}-{yr + 1})" not in page:
        return {}
    out = {}
    for it in page.split('<div class="bill-list-item"')[1:]:
        head = re.search(r'<span style="font-weight:bold;">\s*([HS])[ *]\s*0*(\d+)\s*(.*?)</span>(.*?)(?:View full text|<table)', it, re.S)
        if not head:
            continue
        key = head.group(1) + head.group(2)
        info, rest = text_of(re.sub(r"<a .*", "", head.group(3), flags=re.S)), head.group(4)
        m = re.search(r"<b>\s*Summary:\s*</b>(.*?)<br\s*/?>(.*)", rest, re.S)
        short, full = (text_of(m.group(1)), text_of(m.group(2))) if m else ("", text_of(rest))
        full = re.sub(r"\s*- (RATIFIED|AMENDED|LATEST|PASSED|ENROLLED)[A-Z ]*TITLE\s*$", "", full)
        acts = [(us_date(a), text_of(c), text_of(re.sub(r"\(<a .*?</a>\)", "", t, flags=re.S))) for a, c, t in
                re.findall(r'<td class="actiondate[^>]*>(.*?)</td>\s*<td class="actionchamber[^>]*>(.*?)</td>\s*<td class="actionitem[^>]*>(.*?)</td>', it, re.S)]
        law = re.search(r"Act #\s*0*(\d+) of (\d{4})", info)
        out[key] = {"title": short_title(short, full), "synopsis": full[:500], "full": full, "chapter": f"Act No. {law.group(1)} of {law.group(2)}" if law else "",
                    "kind": (re.search(r"(General Bill|Local Bill|Joint Resolution|Concurrent Resolution|House Resolution|Senate Resolution|Resolution|Local)", info) or [0, ""])[1],
                    "acts": acts, "sponsors": [(p.zfill(10), squash(htmlmod.unescape(n))) for p, n in
                                               re.findall(r'<a href="/member\.php\?code=(\d+)[^"]*">(.*?)</a>', head.group(3), re.S)]}
        out[key] |= status_of(out[key], yr)
    return out


def us_date(text: str) -> str:
    """'02/26/25' -> ISO date ('' if there is none)."""
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", text or "")
    try:
        return dt.date(int(m.group(3)) % 100 + 2000, int(m.group(1)), int(m.group(2))).isoformat() if m else ""
    except ValueError:
        return ""


def short_title(short: str, full: str) -> str:
    """The official short summary, with the name the bill gives itself: 'Electrical Utilities (South Carolina Energy Security Act)'."""
    m = re.search(r'\b(?:TO ENACT|BY ENACTING|ENACT) THE "([^"]{6,120}?)[,.;]*"', full)
    name = capital_words(m.group(1)) if m else ""
    if not short:
        return name or (full[:160].rsplit(" ", 1)[0] + "…" if len(full) > 160 else full).capitalize()
    if name and short.endswith(" Act"):          # the summary is another form of the same name
        return name
    return f"{short} ({name})" if name and fold(name) not in fold(short) and fold(short) not in fold(name) else name if name and fold(short) in fold(name) else short


def heading_words(title: str) -> str:
    """A short name from a full official title: the act's own name, or what its first change to the law is about."""
    m = re.search(r'"(?:THE )?([^"]{6,120}? ACT)[,.;]*"', title)
    if m:
        return capital_words(m.group(1))
    first = re.sub(r"^AN? [A-Z ]*?(?:BILL|ACT|RESOLUTION) (?:TO )?", "", title).split(";")[0].rstrip(" .,")
    m = re.search(r"\bRELATING TO (?:THE )?(.{6,})", first) or re.search(r"\bSO AS TO (.{6,})", first)
    words = m.group(1) if m else first
    return capital_words(words if len(words) <= 160 else words[:160].rsplit(" ", 1)[0] + "…")


def capital_words(s: str) -> str:
    small = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"}
    words = [w if re.search(r"\d|\.\w|^\([A-Z-]{2,6}\)", w) else w.lower() if i and w.lower() in small else "-".join(p[:1].upper() + p[1:].lower() for p in w.split("-"))
             for i, w in enumerate(s.split())]
    return re.sub(r"\bSc\b", "SC", " ".join(words))


def status_of(b: dict, yr: int) -> dict:
    """Where the bill stands, from its official history."""
    if b["chapter"]:
        return {"status": f"Became law: {b['chapter']}", "passed": True}
    acts = [a for a in b["acts"] if a[2] and not re.match(r"(Scrivener|Member\(s\) request|Roll call|Companion|Word version|Fiscal)", a[2])]
    if not acts:
        return {"status": "", "passed": False}
    date, where, what = acts[-1]
    veto = next((a[0] for a in reversed(acts) if re.match(r"Vetoed by Governor", a[2], re.I)), None)          # not "Certain items vetoed by Governor"
    since = acts[max((i for i, a in enumerate(acts) if re.match(r"Vetoed by Governor", a[2], re.I)), default=0):]
    won = {a[1]: a[0] for a in since if re.match(r"Veto overridden\b", a[2], re.I)}
    if veto is not None and {"House", "Senate"} <= set(won):          # its Act number can come months later
        return {"status": "Became law over the Governor’s veto" + (f", {ap(max(won.values()))}" if all(won.values()) else ""), "passed": True}
    if veto is not None:          # whole bill vetoed, and it has not become an act
        words = re.sub(r"\s*\b(?:Yeas|Ayes)-(\d+)\s+Nays-(\d+)", r" \1-\2", what)
        return {"status": "Vetoed by the Governor" + (f", {ap(veto)}" if veto else "") + ("" if re.match(r"Vetoed", what, re.I) else
                f". Last action: {words}" + (f" ({where})" if where in ("House", "Senate") else "") + (f", {ap(date)}" if date else "")), "passed": False}
    if b["kind"] in ("House Resolution", "Senate Resolution", "Resolution") and re.search(r"\badopted\b", what, re.I):          # needs only its own chamber
        return {"status": f"Adopted by the {where}" if where in ("House", "Senate") else "Adopted", "passed": True}
    if b["kind"] == "Concurrent Resolution" and any(re.search(r"returned (to \w+ )?with concurrence|adopted.*returned to (House|Senate) with concurrence|^concurred in (House|Senate) amendments?\b.*\benrolled", a[2], re.I) for a in acts):
        return {"status": "Adopted by both chambers", "passed": True}
    return {"status": f"Last action: {what}" + (f" ({where})" if where in ("House", "Senate") and where not in what else "") + (f", {ap(date)}" if date else ""), "passed": False}


def ap(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July', 'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.'][d.month - 1]} {d.day}, {d.year}"


# ---------------------------------------------------------------- Journals and roll calls

def parse_index(page: str, ch: str) -> tuple[int, list[tuple[str, str]]]:
    """The year a list of Journals is for, and [(date, address)], newest first."""
    page = re.sub(r"<!--.*?-->", "", page, flags=re.S)
    m = re.search(r"%s Daily Journals\s+(\d{4}) Session" % {"h": "House", "s": "Senate"}[ch], page)
    out = {}
    for folder, label in re.findall(r'href="[^"]*?(/sess\d+_\d{4}-\d{4}/%sj\d\d/)[^"/]*\.docx?"[^>]*>(.*?)</a>' % ch, page, re.S | re.I):
        d = re.search(r"([A-Z][a-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})", text_of(label))
        try:
            date = dt.datetime.strptime(f"{d.group(1)} {d.group(2)} {d.group(3)}", "%B %d %Y").date().isoformat()
        except (AttributeError, ValueError):
            print(f"  a line of the list of Journals is not understood: {text_of(label)[:80]}", flush=True)
            continue
        out[date] = f"{folder}{date.replace('-', '')}.htm"
    return int(m.group(1)) if m else 0, sorted(out.items(), reverse=True)


def is_journal(lines: list, ch: str, date: str) -> bool:
    """Is this the Journal it should be? Its first lines name the chamber and the day. (The General Assembly is in the address;
    the page for Jan. 16, 2025, is headed with the one before, and the page for Jan. 23, 2026, has the day only on its title page.)"""
    d, top = dt.date.fromisoformat(date), [x[0] for x in lines[:30]]
    if any(f"{ {'h': 'House', 's': 'Senate'}[ch]} Journal for {d.month}/{d.day}/{d.year}" in x for x in top[:6]):
        return True
    words = [x.upper().rstrip(".") for x in top]
    return "JOURNAL" in words and {"h": "HOUSE OF REPRESENTATIVES", "s": "SENATE"}[ch] in words and f"{d:%A}, {d:%B} {d.day}, {d.year}".upper() in words


def settle_new(R: list, ch: str, session: str, date: str, members: dict) -> None:
    """Someone who joined during a term counts as serving from the first day a Journal names them on a roll call."""
    for m in members.values():
        t = (m.get("terms") or {}).get(session)
        if m["ch"] != ch or not t or (not t.get("new") and t.get("from", "") <= date) or "first_vote" in t and t["first_vote"] <= date or not (t.get("new") or "first_vote" in t):
            continue
        was = t["from"]
        names = {n for rc in R for n, _ in rc["names"] if not match_name(n, ch, session, date, {k: x for k, x in members.items() if x is not m})}
        t["from"] = date
        if any(match_name(n, ch, session, date, members) is m for n in names):
            t["first_vote"] = date
            t.pop("new", None)
        else:
            t["from"] = was


def people_of(ch: str, session: str, date: str, members: dict):
    """Turns 'J. L. JOHNSON and KING' into the names used on this page; '' if any name is not clear."""
    def names(text: str) -> str:
        text = re.sub(r"\s+", " ", re.sub(r"\b(et al\.?|others)\b", "", text)).strip(" ,")
        out = []
        for x in re.split(r",\s*(?:and\s+)?|\s+and\s+", text):
            if not x.strip():
                continue
            m = match_name(re.sub(r"[A-Za-z'’-]{2,}$", lambda w: w.group(0).title(), x.strip()), ch, session, date, members)
            if not m:
                return ""
            out.append(x.strip()[:-len(m["last"])] + m["last"] if squash(x).endswith(squash(m["last"])) else m["last"])
        return "" if not out else out[0] if len(out) == 1 else f"{out[0]} and {out[1]}" if len(out) == 2 else f"{out[0]} and others"
    return names


def read_journal(page: str, ch: str, date: str, path: str, yr: int, members: dict) -> tuple[list[dict], list[dict], dict] | None:
    """A Journal's roll calls about bills: those that check out, and those that must be held back; and the bills whose whole text was
    replaced that day. None if the page is not that Journal."""
    lines, session, ymd = lines_of(page), f"{yr}rs", date.replace("-", "")
    if not is_journal(lines, ch, date):
        return None
    R = roll_calls(lines)
    settle_new(R, ch, session, date, members)
    names = people_of(ch, session, date, members)
    tallies = [rc["tally"] for rc in R]
    good, bad, count = [], [], {}
    cname = CONFIG["chambers"][ch]["name"]

    def link(pg: int, tally: str = "") -> str:
        # The browser jumps to the Journal page and, if these totals appear once that day, to the vote itself.
        find = f":~:text={quote(tally, safe='')}" if tally and tallies.count(tally) == 1 else ""
        return f"{SITE}{path}" + (f"#{f'p{pg}' if pg else ''}{find}" if pg or find else "")

    for i, rc in enumerate(R, 1):
        about = describe(lines, rc, ch, names)
        if not about["bill"]:
            continue
        key = about["bill"]
        count[key] = count.get(key, 0) + 1
        vid = f"{ch}-{ymd}-{key.lower()}-{count[key]}"
        pos, d, tot, why = check(rc, ch, session, date, members)
        base = {"id": f"{session}-{vid}", "ch": ch, "session": session, "seq": i, "date": date, "bill": key}
        if why:
            bad.append(base | {"why": why, "url": link(rc["pg"], rc["tally"]), "label": f"{cname} vote on {bill_label(key)}, {ap(date)} ({rc['tally']})"})
            continue
        # Wording this page does not know is shown as the Journal has it.
        act = about["act"] or f"Roll call: “{(about['q'] or about['o'])[:160].rstrip(' .')}”"
        good.append(base | {"veto": about["veto"], "q": "", "act": act, "res": about["res"], "tot": tot, "raw": [about["q"][:300], about["o"][:300]],
                            "src": link(rc["pg"], rc["tally"]), "bill_url": bill_url(key, session), "heading": printed_title(lines, key, rc["at"])[:500], "pos": pos, "d": d})
    # A roll call announced with no totals this page can read (an attendance call lists names only).
    at = {rc["at"] for rc in R}
    for k, (t, pg, pre) in enumerate(lines):
        if not pre and TAKEN.search(t) and not at & set(range(k, k + 4)) and not any(re.match(r"Total Present", x[0], re.I) for x in lines[k + 1:k + 80]):
            bad.append({"id": f"{session}-{ch}-{ymd}-line{k}", "ch": ch, "session": session, "seq": 1000 + k, "date": date, "bill": "", "url": link(pg),
                        "label": f"{cname} vote, {ap(date)}", "why": "its totals could not be read"})
    return good, bad, replaced(lines, R)


def earlier_bill(run: Run, rec: dict, yr: int) -> None:
    """A new General Assembly can vote on the Governor's vetoes of the last one's bills, whose numbers start over: link such a vote to the right bill."""
    if not rec.pop("veto") or rec["date"] >= f"{yr + 1}":
        return
    before = f"{yr - 2}rs"
    b = ((read_json(run.dir / "bills" / f"{before}.json", {}) or {}).get("bills") or {}).get(rec["bill"])
    if not b or not b.get("synopsis"):
        return
    x, y = subject(rec["heading"]), subject(b["synopsis"])
    if len(x & y) >= 0.5 * min(len(x), len(y)) if x and y else rec["date"] < f"{yr}-02-15":          # too early for a new bill to have been vetoed
        rec["bill_session"], rec["bill_url"] = before, bill_url(rec["bill"], before)


def name_votes(key: str, full: str, saved: dict, swaps: list, path_of) -> None:
    """A bill can be turned into something else after a vote. Votes taken before keep the title printed with them. Where the official title was
    never changed, votes on passing the new text say which chamber replaced it."""
    votes = sorted((v for v in saved.values() if v["bill"] == key and not v.get("bill_session")), key=lambda v: (v["date"], v["seq"]))
    last = ""
    for v in votes:
        last = v.get("heading") or last
        # The other chamber can only have taken the new text up after it was adopted.
        after = [c for date, c, n in swaps if date < v["date"] or date == v["date"] and (c != v["ch"] or n < v["seq"])]
        new = bool(last) and unrelated(last, full)
        want = {"title": heading_words(last) if new and not after else "", "swap": after[-1] if after and not new and v["act"].startswith("Passage") else ""}
        if any((v.get(f) or "") != (x or "") for f, x in want.items()):
            for f, x in want.items():
                v.pop(f, None)
                if x:
                    v[f] = x
            write_json(path_of(v["id"]), v)


def update_votes(run: Run, yr: int, members: dict, meta: dict) -> None:
    session, today = f"{yr}rs", run.today.isoformat()
    folder = run.dir / "votes" / session
    held, unread, done = meta.setdefault("held", {}), meta.setdefault("unread", {}), meta.setdefault("finished", [])
    jpath = run.dir / "journals.json"
    seen = read_json(jpath, {}) or {}          # {"h-2025-02-26": {"read", "votes", "held", …}}
    saved = {}
    for p in sorted(folder.glob("*.json")):
        v = read_json(p, {}) or {}
        if v.get("id"):
            saved[v["id"]] = v
    path_of = lambda vid: folder / f"{vid[len(session) + 1:]}.json"  # noqa: E731

    # ---- the official lists of Journals
    todo, total, listed = [], 0, 0
    for ch in ("h", "s"):
        cname = CONFIG["chambers"][ch]["name"]
        if not any(m["ch"] == ch and session in (m.get("terms") or {}) for m in members.values()):
            print(f"  no {cname} member list for {yr}-{yr + 1} yet; its Journals are read once there is one", flush=True)
            continue
        years = [y for y in (yr, yr + 1) if f"{ch}{y}" not in done and y <= run.today.year + 1]
        try:
            this, newest = run.index(ch) if years else (0, [])          # this year's list; a past year has its own page
        except FetchError as e:
            run.problem(f"the list of {cname} Journals could not be read ({e}); kept the saved votes")
            continue
        if years and not this:
            run.problem(f"the official list of {cname} Journals does not say which year it is for; kept the saved votes")
        for y in years:
            try:
                now, rows = this, newest
                if y != now:
                    if y > now:
                        continue
                    n2 = f"{y % 100:02d}"
                    now, rows = parse_index(run.get(f"/sess{assembly(yr)}_{yr}-{yr + 1}/{ch}j{n2}/{ch}jour{n2}.php"), ch)
            except FetchError as e:
                run.problem(f"the list of {cname} Journals for {y} could not be read ({e}); kept the saved votes")
                continue
            have = sum(1 for k, j in seen.items() if k.startswith(ch) and j.get("year") == y)
            if now != y or len(rows) < 0.95 * have:
                run.problem(f"the list of {cname} Journals for {y} could be read only in part ({len(rows)} Journals; {have} read before); kept the saved votes")
                continue
            listed += 1
            total += len(rows)
            settled = True
            for date, path in rows:
                if date > today:
                    continue
                j = seen.get(f"{ch}-{date}")
                due = [(dt.date.fromisoformat(date) + dt.timedelta(days=n)).isoformat() for n in LOOKS]
                if not j:
                    todo.append((0, date, ch, path, y))
                elif any(j["read"] < x <= today for x in due + [j.get("again") or "9"]) or j.get("fewer") and j["fewer"][0] < today:
                    todo.append((1, date, ch, path, y))
                elif j.get("held") and j["read"] < today:
                    todo.append((2, date, ch, path, y))
                elif j.get("reader") != READER:
                    todo.append((3, date, ch, path, y))
                settled = settled and bool(j) and not j.get("held") and not j.get("again") and not j.get("fewer") and j["read"] >= due[-1] and j.get("reader") == READER
            if settled and rows and y < run.today.year:
                done.append(f"{ch}{y}")
    # New Journals first, the newest first; then second looks. Pages that failed before go last, so bad pages never keep the rest from being read.
    uk = lambda x: f"{x[2]}-{x[1]}"  # noqa: E731
    todo.sort(key=lambda x: x[1], reverse=True)
    todo.sort(key=lambda x: (uk(x) in unread, (unread.get(uk(x)) or {}).get("tried", ""), x[0]))
    new = [x for x in todo if x[0] == 0]
    read = added = 0

    for _, date, ch, path, y in todo:
        k, cname = f"{ch}-{date}", CONFIG["chambers"][ch]["name"]
        if run.out_of_time() or added >= run.args.max_new:
            why = "after repeated failed requests" if run.failures >= MAX_FAILURES else "for today"
            run.problem(f"stopped {why} with {read} Journals read; {sum(1 for x in new if uk(x) not in seen)} new ones are still to read, on the next run")
            break
        try:
            got = read_journal(run.get(path), ch, date, path, yr, members)
            err = "" if got else "its official page does not show that day’s Journal"
        except Exception as e:          # one unreadable page never stops the rest
            got, err = None, "its official page could not be read"
            print(f"  {cname} Journal of {date} could not be read ({type(e).__name__}: {e}); will retry", flush=True)
        if err:          # tried again on the next run; listed on the page if it is still unread on another day
            unread[k] = {"since": (unread.get(k) or {}).get("since", today), "tried": today, "why": err, "ch": ch, "date": date, "path": path, "session": session}
            continue
        read += 1
        unread.pop(k, None)
        good, bad, swaps = got
        j, n, again = seen.get(k), [len(good), len(bad)], ""
        if j and (sum(n) < j["votes"] + j["held"] or n[0] < j["votes"]):          # votes are gone or no longer add up: believed only if another day's reading shows the same
            day, count = j.get("fewer") or ["", []]
            now_has = f"the {cname} Journal of {ap(date)} now shows {n[0]} roll calls on bills that can be used, not {j['votes']}"
            if count != n or day >= today:
                seen[k] = j | {"fewer": [day if count == n else today, n]}
                run.problem(f"{now_has}; kept the saved votes and will check again")
                continue
            run.problem(f"{now_has}, as on {ap(day)}; followed the Journal, and will read it once more in five days")
            again = (run.today + dt.timedelta(days=5)).isoformat()
        known = j and j.get("reader") == READER          # otherwise this page reads the same Journal in a new way, which is not news
        for rec in good:
            earlier_bill(run, rec, yr)
        mine = f"{session}-{ch}-{date.replace('-', '')}-"
        was = {i: v for i, v in saved.items() if i.startswith(mine)}
        same = lambda a, b: all(a.get(f) == b.get(f) for f in (("bill", "act", "tot", "pos") if known else ("bill", "tot", "pos")))  # noqa: E731
        folder.mkdir(parents=True, exist_ok=True)
        for rec in good:
            old = was.get(rec["id"])
            rec["read"] = today
            for f in ("printed", "title", "swap"):          # settled with the bill's official history and title (update_bills)
                if old and old.get(f):
                    rec[f] = old[f]
            write_json(path_of(rec["id"]), rec)
            saved[rec["id"]] = rec
            # News, unless it was there before: a correction can add a vote and so move the others to new ids.
            if not any(same(o, rec) for o in was.values()) and (not old or any(same(old, g) for g in good)):
                run.changed.append(rec["id"])
            if not old:
                added += 1
            elif any(old.get(f) != rec[f] for f in ("pos", "res", "tot", "act")):
                print(f"  {rec['id']} was changed in the official Journal; updated", flush=True)
        for i in set(was) - {r["id"] for r in good}:          # held back now, or no longer in the Journal
            path_of(i).unlink(missing_ok=True)
            saved.pop(i, None)
        for h in [h for h in held if h.startswith(f"{session}:{ch}-{date}:")]:
            if h.split(":", 2)[2] not in {b["id"] for b in bad}:
                held.pop(h)
        for b in bad:
            hk = f"{session}:{ch}-{date}:{b['id']}"
            if hk not in held:
                run.problem(f"{b['label']} held back: {b['why']}")
            held[hk] = {"since": (held.get(hk) or {}).get("since", today)} | {f: b[f] for f in ("ch", "seq", "session", "url", "label", "bill", "why")}
        seen[k] = {"read": today, "year": y, "votes": len(good), "held": len(bad), "reader": READER} | ({"swaps": swaps} if swaps else {}) | ({"again": again} if again else {})

    # ---- Journals unread since an earlier day
    for k, u in unread.items():
        hk = f"{u['session']}:{k}:journal"
        if u["since"] < today and k not in seen and u["session"] == session:
            held[hk] = {"since": u["since"], "ch": u["ch"], "seq": 0, "session": session, "url": SITE + u["path"], "bill": "", "why": u["why"],
                        "label": f"{CONFIG['chambers'][u['ch']]['name']} Journal of {ap(u['date'])}"}
    for hk in [h for h in held if h.endswith(":journal") and h.split(":")[1] not in unread]:
        held.pop(hk)
    write_json(jpath, dict(sorted(seen.items())), pretty=True)
    swaps: dict[str, list] = {}
    for k, j in seen.items():
        for b, n in (j.get("swaps") or {}).items():
            if session_start(j["year"]) == yr:
                swaps.setdefault(b, []).append((k[2:], k[0], n))
                swaps[b].sort()
    update_bills(run, yr, saved, members, path_of, swaps)
    left = sum(1 for x in new if uk(x) not in seen)
    if not listed and not done:
        left = ((meta.get("sessions") or {}).get(session) or {}).get("left", 0)
    meta.setdefault("sessions", {})[session] = {"checked": today, "votes": len(saved), "left": left}
    print(f"South Carolina {session}: {total} Journals on the official lists, {read} read, {added} new roll calls, {len(saved)} in all, "
          f"{left} Journals still to read, {sum(1 for k in held if k.startswith(session + ':'))} held back", flush=True)


def update_bills(run: Run, yr: int, saved: dict, members: dict, path_of, swaps: dict) -> None:
    """Names and statuses of the bills voted on, 20 at a time: new ones first, then those that may have moved."""
    session, today = f"{yr}rs", run.today.isoformat()
    bpath = run.dir / "bills" / f"{session}.json"
    bills = (read_json(bpath, {}) or {}).get("bills", {})
    last, read_on = {}, {}
    for v in saved.values():
        if not v.get("bill_session"):
            last[v["bill"]], read_on[v["bill"]] = max(last.get(v["bill"], ""), v["date"]), max(read_on.get(v["bill"], ""), v["read"])
    over = term_begins(yr + 2)          # bills end with the General Assembly that took them up
    ago = lambda n: (run.today - dt.timedelta(days=n)).isoformat()  # noqa: E731

    def stale(k: str) -> bool:
        b = bills.get(k)
        if not b or not b.get("checked") or b.get("reader") != READER:
            return True
        if b["checked"] >= today:
            return False
        if b["checked"] <= max(last[k], read_on[k]):          # voted on, or a vote on it read, since
            return True
        if b["passed"] or b["checked"] > over:
            # An override can take months to get its Act number.
            return b["checked"] < ago(30) and last[k] > ago(400 if b["passed"] and not b["chapter"] and not b["kind"].endswith("Resolution") else 120)
        return b["checked"] < (ago(0) if last[k] > ago(45) else ago(6))

    todo = sorted((k for k in last if stale(k)), key=lambda k: ((bills.get(k) or {}).get("checked", ""), k))
    read = 0
    for i in range(0, len(todo), PER_PAGE):
        if run.out_of_time():
            print(f"  {len(todo) - i} bills not looked up today; the next run continues", flush=True)
            break
        some = todo[i:i + PER_PAGE]
        try:
            got = parse_bills(run.get(f"/billsearch.php?billnumbers={','.join(k[1:] for k in some)}&session={assembly(yr)}&summary=B"), yr)
        except FetchError as e:
            print(f"  bills {some[0]} to {some[-1]} could not be looked up ({e}); will retry", flush=True)
            continue
        for k in some:
            b = got.get(k)
            if not b:
                print(f"  {bill_label(k)} is not in the official bill lookup", flush=True)
                continue
            read += 1
            for pid, short in b.pop("sponsors"):          # the name the Journals use for each member
                for m in members.values():
                    if m.get("pid") == pid and session in (m.get("terms") or {}) and short not in m.setdefault("short", {}).setdefault(session, []):
                        m["short"][session].append(short)
            compare(k, b.pop("acts"), saved, path_of)
            name_votes(k, b.pop("full"), saved, swaps.get(k, []), path_of)
            bills[k] = ended(b, yr, today) | {"checked": today, "reader": READER}
    for k in last:
        bills.setdefault(k, {"title": "Title not available yet", "synopsis": "", "status": "", "chapter": "", "passed": False, "kind": ""})
    write_json(bpath, {"session": session, "checked": today, "bills": dict(sorted(bills.items()))})
    print(f"South Carolina {session}: {read} bills looked up", flush=True)

    # ---- the last General Assembly's bills whose vetoes came up in this one
    opath = run.dir / "bills" / f"{yr - 2}rs.json"
    doc = read_json(opath, {}) or {}
    again = sorted({v["bill"] for v in saved.values() if v.get("bill_session") == f"{yr - 2}rs" and v["bill"] in doc.get("bills", {})
                    and not doc["bills"][v["bill"]].get("checked") == today
                    and (doc["bills"][v["bill"]].get("checked") or "") <= max(v["date"], v["read"], ago(30) if v["date"] > ago(120 if doc["bills"][v["bill"]].get("chapter") else 400) else "")})
    if again and not run.out_of_time():
        try:
            got = parse_bills(run.get(f"/billsearch.php?billnumbers={','.join(k[1:] for k in again[:PER_PAGE])}&session={assembly(yr - 2)}&summary=B"), yr - 2)
        except FetchError as e:
            got = {}
            print(f"  last session's vetoed bills could not be looked up ({e}); will retry", flush=True)
        for k in set(again) & set(got):
            b = {f: x for f, x in got[k].items() if f not in ("acts", "sponsors", "full")}
            doc["bills"][k] = ended(b, yr - 2, today) | {"checked": today}
        write_json(opath, doc)


def ended(b: dict, yr: int, today: str) -> dict:
    """Bills not enacted by the end of their General Assembly are over."""
    if today >= term_begins(yr + 2) and not b["passed"]:
        b["over"] = True
        if not b["status"].startswith("Vetoed"):
            b["status"] = b["status"].replace("Last action: ", f"Not {'adopted by both chambers' if b['kind'] == 'Concurrent Resolution' else 'enacted'} in the {yr}-{yr + 1} session. Last action: ", 1)
    return b


def compare(key: str, acts: list, saved: dict, path_of) -> None:
    """The bill's official history gives the totals of its main roll calls too. Where a day's only main vote has other totals
    there, the page says so."""
    rolls: dict[tuple, list] = {}
    for date, where, what in acts:
        m = re.match(r"(?:Roll call|Veto (?:overridden|sustained)\b.*?) (?:Yeas|Ayes)-(\d+)\s+Nays-(\d+)", what, re.I)
        if m and where in ("House", "Senate"):
            rolls.setdefault((where[0].lower(), date), []).append([int(m.group(1)), int(m.group(2))])
    for (ch, date), official in rolls.items():
        ours = [v for v in saved.values() if v["bill"] == key and v["ch"] == ch and v["date"] == date]
        left = [r for r in official if r not in [[v["tot"]["Y"], v["tot"]["N"]] for v in ours]]
        main = [v for v in ours if KEY_STEP.match(v["act"]) and [v["tot"]["Y"], v["tot"]["N"]] not in official]
        for v in ours:
            want = left[0] if len(left) == 1 and len(main) == 1 and v is main[0] else None
            if v.get("printed") != want:
                v.pop("printed", None)
                if want:
                    v["printed"] = want
                write_json(path_of(v["id"]), v)


# ---------------------------------------------------------------- entry point

def update_photos(run: Run, members: dict) -> None:
    """Each current member's official portrait, the one the member lists show, saved again when the list points to a new
    version. Only addresses matching PORTRAIT are read (see the note at the top)."""
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    for m in sorted(members.values(), key=lambda m: m["id"]):
        src = m.get("photo_src", "")
        if not m.get("current") or not src or run.out_of_time():
            continue
        if m.get("photo_saved") == src and (photos / f"{m['id']}.jpg").exists():
            continue
        if not PORTRAIT.fullmatch(src[len(SITE):]):
            continue
        wait = run.last_request + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            raw = fetch(src, timeout=90, tries=2, binary=True)
            img = ImageOps.fit(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS,
                               centering=(0.5, 0.25))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
            (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
            m["photo_saved"] = src
        except Exception as e:      # a missing portrait never stops the update
            print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
        finally:
            run.last_request = time.monotonic()


def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    if meta.get("reader") != READER:          # every saved Journal is read once more
        meta["reader"], meta["finished"] = READER, []
    members = update_members(run)
    try:
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; Journals not read")
        else:
            now = serving_session(today)
            years = sorted({int(s[:4]) for s in args.sessions}, reverse=True) if args.sessions else [now]
            if not args.sessions and now - 2 >= CONFIG["term"]["first_year"] and not {f"{c}{y}" for c in "hs" for y in (now - 2, now - 1)} <= set(meta.get("finished") or []):
                years = [now, now - 2]
            for yr in years:
                if yr < now:
                    add_past_session(run, yr, members)
                update_votes(run, yr, members, meta)
            run.failures = 0
            update_details(run, members)
            if not args.skip_photos:
                update_photos(run, members)
        meta["notice"] = notice(today, meta, any(f"{serving_session(today)}rs" in (m.get("terms") or {}) for m in members.values() if m["ch"] == "h"))
    finally:
        save_members(run, members)
        finish(run, meta)
    return run


def notice(today: dt.date, meta: dict, listed: bool = True) -> str:
    """From the start of a term until its members have voted: why the earlier votes show new members as not in office."""
    yr = serving_session(today)
    votes = ((meta.get("sessions") or {}).get(f"{yr}rs") or {}).get("votes", 0)
    if votes >= 20 or today >= dt.date(yr, 4, 1):
        return ""
    start = dt.date.fromisoformat(term_begins(yr))
    opens = dt.date(yr, 1, 8) + dt.timedelta(days=(1 - dt.date(yr, 1, 8).weekday()) % 7)          # the second Tuesday in January
    who = "representatives and senators" if (yr - 1) % 4 == 0 else "representatives"
    if not listed:
        return (f"The {who} elected {ap(general_election(yr - 1).isoformat())} began their terms {ap(start.isoformat())}. The General Assembly’s website does not list "
                "them yet, so this page still shows the members who served before.")
    return (f"This page shows the {who} elected {ap(general_election(yr - 1).isoformat())}, whose terms began {ap(start.isoformat())}. The {yr - 2}-{yr - 1} votes were cast by "
            f"the members serving then, so new members show as “Not in office” on them. The {yr}-{yr + 1} session {'opens' if today <= opens else 'opened'} {ap(opens.isoformat())}.")


def public_config(meta: dict) -> dict:
    return {"notice": meta["notice"]} if meta.get("notice") else {}


def finish(run: Run, meta: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
