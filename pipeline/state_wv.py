"""West Virginia Legislature connector for the state legislatures pages.

Official sources, all on www.wvlegislature.gov (the West Virginia Legislature's website). No key is needed. The site's
robots.txt sets no crawl delay; this page waits 3 seconds between requests and reads one page at a time.

  /legisdocs/{year}/RS/votes/house/{00001}.pdf: each House roll call, numbered through the session, with the bill, the
      question, the date and time, the totals, the result and every delegate's vote (Yea, Nay, Not voting, Excused).
  /legisdocs/{year}/RS/votes/senate/{MM-DD-0001}.pdf: each Senate roll call, filed under its date, with the bill, the
      totals and every senator's vote.
  /Bill_Status/votes.cfm?year={year}&sessiontype=RS&btype=bill: the session's roll calls on bills and resolutions, each
      with what it was ("Passed House", "Effective from passage", "Amendment rejected"). It leaves out some roll calls,
      so the House's are read by number and the Senate's by number on the days around them.
  /Bill_Status/Bills_all_bills.cfm and res_list.cfm: every bill and resolution of a session, with its title and status;
      Bills_history.cfm: one bill's history, read when a Senate roll call is not on the list above.
  /House/roster.cfm and /Senate1/roster.cfm: the members serving now (district, party, email, phone, leadership).

A roll call names members by last name, with an initial only while two members share it ("Smith, B"), so each name is
matched to the one member of that name serving on the day of the vote. Members who have left are listed in PAST below,
with the dates they served (from the Legislature's 2025-2026 Manual and Membership Directories).

A vote is published when every name on it matches exactly one member serving that day, every member serving that day
is on it once, and the names in each group add up to the totals printed on it. Anything that does not check out is
held back, tried again on later runs and listed on the page.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import io
import logging
import re
import time
import unicodedata
import urllib.parse

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://www.wvlegislature.gov"
VOTES_INDEX = SITE + "/Bill_Status/votes.cfm?year={y}&sessiontype={t}&btype=bill"
HOUSE_PDF = SITE + "/legisdocs/{y}/{t}/votes/house/{n:05d}.pdf"
SENATE_PDF = SITE + "/legisdocs/{y}/{t}/votes/senate/{md}-{n:04d}.pdf"
BILLS_PAGE = SITE + "/Bill_Status/Bills_all_bills.cfm?year={y}&sessiontype={t}&btype=bill"
RES_PAGE = SITE + "/Bill_Status/res_list.cfm?year={y}&sessiontype={t}&btype=res"
BILL_HISTORY = SITE + "/Bill_Status/Bills_history.cfm?input={n}&year={y}&sessiontype={t}&btype=bill"
RES_HISTORY = SITE + "/Bill_Status/Resolution_History.cfm?year={y}&sessiontype={t}&input4={n}&billtype={k}&houseorig={o}&btype=res"
ROSTER = {"h": SITE + "/House/roster.cfm", "s": SITE + "/Senate1/roster.cfm"}
MEMBER_PAGE = {"h": SITE + "/House/lawmaker.cfm?member={key}", "s": SITE + "/Senate1/lawmaker.cfm?member={key}"}
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "WV", "slug": "west-virginia", "name": "West Virginia", "body": "West Virginia Legislature", "capital": "Charleston",
    # 17 Senate districts, each with two senators; 100 House districts, each with one delegate. The two are drawn separately.
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 34, "district": "Senate district"},
        "h": {"name": "House of Delegates", "member": "Delegate", "short": "Del.", "seats": 100, "district": "House district"},
    },
    "districts": 117,
    # Members elected Nov. 3, 2026 took office Dec. 1, 2026 (West Virginia Constitution, Article IV, Section 7); the
    # Legislature's 2027 regular session opens on the second Wednesday of January.
    "term": {"start": "2026-12-01", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "zooms": [
        ["Charleston", [-81.85, 38.22, -81.45, 38.48]],
        ["Huntington", [-82.60, 38.30, -82.20, 38.50]],
        ["Morgantown", [-80.10, 39.52, -79.80, 39.72]],
        ["Northern Panhandle", [-80.90, 39.85, -80.50, 40.65]],
        ["Parkersburg", [-81.70, 39.15, -81.40, 39.35]],
        ["Eastern Panhandle", [-78.45, 39.10, -77.70, 39.72]],
        ["Clarksburg and Fairmont", [-80.50, 39.20, -80.05, 39.55]],
        ["Beckley", [-81.35, 37.68, -81.05, 37.88]],
    ],
    "words": {"X": "Not voting", "E": "Excused"},
    "credit": {"h": "West Virginia House of Delegates", "s": "West Virginia Senate"},          # under each official portrait
    "tally": [["X", "not voting"], ["E", "excused"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/Bill_Status/bill_status.cfm",
        "voter_lookup": "https://services.sos.wv.gov/Elections/Voter/AmIRegisteredToVote",
        "boundaries": SITE + "/redistricting.cfm",
        "elections": "https://sos.wv.gov/elections/Pages/default.aspx",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='54'"},
    "about": {
        "sources": "Votes: the roll call records of the <a href=\"https://www.wvlegislature.gov/\" rel=\"noopener\">West Virginia "
                   "Legislature</a>, which list each member’s vote, and its list of roll calls on bills. Members and bills: the same "
                   "website. District map: the U.S. Census Bureau’s copy of the House and Senate districts. Address lookup: the U.S. "
                   "Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "West Virginia has 100 House districts, each electing one delegate, and 17 Senate districts, each electing two "
                     "senators, whose four-year terms overlap. The House and Senate districts are drawn separately; use the House and "
                     "Senate buttons above the map to switch maps.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Not voting:</b> absent or did not vote (the record lists them together). "
                 "<b>Excused:</b> excused from voting. <b>Not in office:</b> the member was not serving when the vote happened. "
                 "<b>Effective from passage:</b> a vote to make a bill take effect when it becomes law instead of 90 days after passage; "
                 "it needs two-thirds of the members elected to each chamber. <b>Constitutional rule:</b> the rule that a bill be read "
                 "on three separate days; dispensing with it needs four-fifths of the members present. <b>Concur:</b> agree with the "
                 "other chamber’s changes. <b>Recede:</b> withdraw an amendment the other chamber would not accept. <b>Previous "
                 "question:</b> a motion to end debate and vote. <b>Conference report:</b> the version a committee of both chambers "
                 "wrote to settle their differences.",
        "listed": "Every roll call in the House of Delegates and Senate since the 2025 session on a bill or resolution: passage, the "
                  "effective date, amendments, concurrence, conference reports, motions and votes after a veto. Not listed: votes by "
                  "voice, roll calls not tied to a bill (quorum calls, rulings of the chair and other procedure), and committee votes.",
        "who": "Party is shown as the Legislature lists it.",
    },
}

CODE = {"h": "House", "s": "Senate"}
SEATS = {"h": 100, "s": 34}
PER_DISTRICT = {"h": 1, "s": 2}
PARTY = {"Republican": "R", "Democrat": "D", "Democratic": "D", "Independent": "I", "Libertarian": "L"}
DELAY = 3.0                           # seconds between requests (robots.txt sets no crawl delay)
PHOTO_SIZE = (208, 256)
BUDGET_MINUTES = 20                   # West Virginia's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95
PROCESS_START = time.monotonic()
MAX_FAILURES = 4
PAGES_PER_RUN = 300                   # roll call files read in one run (about 15 minutes)
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FIRST_YEAR = 2025
TERM_STARTS = {2025: "2024-12-01", 2027: "2026-12-01", 2029: "2028-12-01"}
ROLLCALLS_VERSION = 1
BILLS_VERSION = 1
KEY_STEP = re.compile(r"\b(passed|passage|repassed|concurred|conference|veto|adopted by (the )?(house|senate)|adoption)\b", re.I)
AMEND = re.compile(r"amendment|amends?\b", re.I)

# Members who served in 2025-2026 and have since left, with the days they served: chamber, district, name, the last
# name their roll calls use, party, county, first day, last day. From the Legislature's 2025-2026 Manual (service records)
# and its 2025 and 2026 Membership Directories. Where only the month of leaving is known, the last day is the end of that
# month or the day before the next member took office; no session met in between, so no roll call depends on it.
PAST = [
    ("h", "8", "David Kelly", "Kelly", "R", "Tyler", "2024-12-01", "2025-06-30"),           # resigned June 2025
    ("h", "48", "Thomas C. Clark", "Clark", "R", "Webster", "2024-12-01", "2025-09-30"),    # resigned September 2025
    ("s", "7", "Mike Stuart", "Stuart", "R", "Kanawha", "2024-12-01", "2025-10-30"),
    ("h", "42", "Brandon Steele", "Steele", "R", "Raleigh", "2024-12-01", "2025-12-31"),   # resigned December 2025
    ("s", "3", "Donna J. Boley", "Boley", "R", "Pleasants", "2024-12-01", "2026-01-08"),   # retired Jan. 8, 2026
    ("h", "9", "Trenton Barnhart", "Barnhart", "R", "Pleasants", "2024-12-01", "2026-01-28"),   # voted in the House through Jan. 28,
                                                                                                # then took the Senate oath that day
    ("h", "74", "Michael DeVault", "Devault", "R", "Marion", "2024-12-01", "2026-01-12"),    # resigned Jan. 12, 2026
    ("h", "94", "Larry D. Kump", "Kump", "R", "Berkeley", "2024-12-01", "2026-02-28"),     # died Feb. 28, 2026
    ("h", "4", "Bill Flanigan", "Flanigan", "R", "Ohio", "2024-12-01", "2026-07-22"),
    ("h", "22", "Daniel Linville", "Linville", "R", "Cabell", "2024-12-01", "2026-07-27"),
    ("h", "50", "David Elliott Pritt", "Pritt", "R", "Fayette", "2024-12-01", "2026-08-25"),
]
# Members who took the oath after that day's roll calls: counted from the next day they sat (the day's roll calls do not
# list them). Sen. Barnhart voted in the House on Jan. 28, 2026; Del. Kelly first voted on Feb. 19, 2026.
FIRST_VOTE = {("s", "3", "Barnhart"): "2026-01-29", ("h", "9", "Kelly"): "2026-02-19"}
# Roll calls where the record and the Journal disagree about a member's vote: held back with the reason. Found by comparing
# every published vote with the House and Senate Journals, name by name.
DISAGREE = {
    "2025rs-h-525": "the House Journal of April 11, 2025 records Del. Masters as absent and not voting (98 to 0), while the "
                    "roll call record shows a yes vote (99 to 0)",
    "2026rs-h-168": "the House Journal of Feb. 24, 2026 records Del. Kimble as absent and not voting (91 to 0), while the "
                    "roll call record shows a yes vote (92 to 0)",
    "2026rs-h-575": "the House Journal of March 13, 2026 records 76 to 2 with 21 absent and not voting, while the roll call "
                    "record shows 89 to 2 with 8; the two name 13 members differently",
    "2026rs-h-695": "the House Journal of March 14, 2026 lists Dels. Adkins and Moore among the yeas and Dels. Akers and Hansen "
                    "among the nays; the roll call record shows the reverse (39 to 56 in both)",
    "2025rs-s-512": "the Senate Journal of April 11, 2025 records 32 to 2, with Sens. Hart and Roberts voting no, while the "
                    "roll call record shows 33 to 1, with Sen. Roberts voting yes",
}
# Senate roll calls whose record leaves out the result, with the result from the Senate Journal of that day (the roll call's
# names were checked against the Journal's).
JOURNAL_RESULT = {
    "2026rs-s-574": {"q": "Shall the Chair be sustained? (the President had ruled the Education committee amendment not "
                          "germane to the bill)", "act": "Ruling of the chair", "res": "Not sustained"},   # Journal, March 13, 2026
}
# Senate roll calls taken again a minute later: the Journal records only the second one, and these records print no result.
RETAKEN = {
    "2026rs-s-286": "the Senate took this vote again a minute later (roll call 287, 32 to 0); the Senate Journal records only "
                    "that one, and this record prints no result",
    "2026rs-s-576": "the Senate took this vote again two minutes later (roll call 577, 28 to 2); the Senate Journal records only "
                    "that one, and this record prints no result",
}
# Members serving now who took office during the term (appointed to fill a seat): chamber, district, last name -> the day they
# took the oath. Where the Journals give it, from the Clerk's announcement ("The Clerk announced that Delegate Kelly had taken
# the oath of office on February 18, 2026", House Journal, Feb. 19, 2026; Senate Journals of Jan. 14 and Jan. 29, 2026).
JOINED = {
    ("h", "89", "Cannon"): "2025-02-12", ("h", "91", "Masters"): "2025-01-24", ("h", "8", "Bell"): "2025-07-14",
    ("h", "48", "Watt"): "2025-10-15", ("s", "7", "Maynard"): "2025-10-31", ("h", "42", "Jordan"): "2026-01-13",
    ("s", "3", "Barnhart"): "2026-01-28", ("h", "74", "Ward"): "2026-01-29", ("h", "9", "Kelly"): "2026-02-18",
    ("h", "94", "Bennett"): "2026-03-23", ("h", "4", "Stack"): "2026-07-23", ("h", "22", "Holley"): "2026-07-28",
    ("h", "50", "Vest"): "2026-08-26",
}


def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def cell(s: str) -> str:
    return squeeze(htmllib.unescape(re.sub(r"<[^>]+>", " ", s or "")))


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(s)).strip("-")


def ap(iso: str) -> str:
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def term_first(day: str) -> int:
    """The first year of the Legislature a day belongs to: a Legislature takes office Dec. 1 after its election."""
    y = int(day[:4])
    return y + 1 if y % 2 == 0 and day[5:7] == "12" else y if y % 2 else y - 1


def term_start(day: str) -> str:
    f = term_first(day)
    return TERM_STARTS.get(f, f"{f - 1}-12-01")


# ---------------------------------------------------------------- sessions and bills

def session_of(year: int, kind: str = "RS") -> str:
    """'RS' -> '2025rs'; '1X' (the first extraordinary session) -> '2025s1'."""
    return f"{year}rs" if kind == "RS" else f"{year}s{int(kind[:-1])}"


def kind_of(session: str) -> str:
    return "RS" if session.endswith("rs") else f"{int(session[5:])}X"


KINDS = ["HCR", "SCR", "HJR", "SJR", "HB", "SB", "HR", "SR"]


def parse_bill(text: str):
    """'HB 2024', 'H. B. 2024', 'HB2024', 'SCR 1' -> 'HB2024', 'SCR1'."""
    t = re.sub(r"(?<=[A-Z])\.\s*", "", (text or "").upper())
    m = re.fullmatch(r"\s*(" + "|".join(KINDS) + r")\s*0*(\d{1,4})\s*", t)
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key or ""


def bill_url(key: str, session: str) -> str:
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    if not m:
        return CONFIG["links"]["bill"]
    y, t = session[:4], kind_of(session)
    if m.group(1) in ("HB", "SB"):
        return BILL_HISTORY.format(n=m.group(2), y=y, t=t)
    k = {"HR": "r", "SR": "r", "HCR": "cr", "SCR": "cr", "HJR": "jr", "SJR": "jr"}[m.group(1)]
    return RES_HISTORY.format(y=y, t=t, n=m.group(2), k=k, o=m.group(1)[0].lower())


SESSION_HINT = "a year like 2027, or 2027s1 for the first extraordinary session of 2027"
BILL_EXAMPLES = "HB 2024, SB 1, HJR 7, SCR 3, HR 2"


def highlight_session(value, added: dt.date) -> str | None:
    v = str(value or "").strip().lower()
    if not v:
        return session_of(added.year)
    m = re.fullmatch(r"(\d{4})(rs|s\d)?", v)
    return (m.group(1) + (m.group(2) or "rs")) if m else None


def vote_session(year: str) -> str | None:
    m = re.fullmatch(r"(\d{4})(rs|s\d)?", str(year).strip().lower())
    return (m.group(1) + (m.group(2) or "rs")) if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def district_name(ch: str, d: str) -> str:
    return f"{CODE[ch]} District {int(d)}"


# ---------------------------------------------------------------- requests

class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = -99.0
        self.failures = 0
        self.requests = 0
        self.pages = 0
        self.dir = data / "states" / "wv"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (West Virginia): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        """One page or file, 3 seconds after the last one."""
        if self.failures >= MAX_FAILURES:
            raise FetchError("www.wvlegislature.gov did not answer earlier in this run")
        wait = self.last + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            self.requests += 1
            out = fetch(url, timeout=120, tries=2, binary=binary)
            self.failures = 0
            return out
        except FetchError as e:
            if "HTTP 404" not in str(e):
                self.failures += 1
            raise
        finally:
            self.last = time.monotonic()

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures >= MAX_FAILURES or self.pages >= PAGES_PER_RUN)


def pdf_text(raw: bytes, layout: bool) -> str:
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    r = PdfReader(io.BytesIO(raw))
    return "\n".join((p.extract_text(extraction_mode="layout") if layout else p.extract_text()) or "" for p in r.pages)


# ---------------------------------------------------------------- roll call files

GROUPS = {"YEAS": "Y", "NAYS": "N", "NOT VOTING": "X", "ABSENT": "X", "ABSENT AND NOT VOTING": "X", "EXCUSED": "E",
          "PRESENT": "P"}


def parse_house(text: str, year: int) -> dict | None:
    """A House roll call file (text laid out as printed) -> its facts and the names in each group."""
    lines = [ln.rstrip() for ln in text.splitlines()]
    rc_i = next((i for i, ln in enumerate(lines) if re.search(r"RCS#\s*\d+", ln)), None)
    tot_i = next((i for i, ln in enumerate(lines) if re.search(r"\bYeas:\s*\d+", ln)), None)
    if rc_i is None or tot_i is None or tot_i < rc_i:
        return None
    head = lines[rc_i]
    n = int(re.search(r"RCS#\s*(\d+)", head).group(1))
    parts = re.split(r"\s{2,}", re.sub(r"RCS#\s*\d+", "", head).strip())
    bill_text = parts[0] if parts else ""
    title = [" ".join(parts[1:])] if len(parts) > 1 else []
    when, question = None, ""
    for ln in lines[rc_i + 1:tot_i]:
        m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP]M)", ln)
        if m:
            h = int(m.group(4)) % 12 + (12 if m.group(6) == "PM" else 0)
            when = (f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}", f"{h:02d}:{m.group(5)}")
            rest = squeeze(ln[:m.start()])
            if rest:
                title.append(rest)
            continue
        if ln.strip():
            title.append(ln.strip())
    if title:
        question = title.pop()          # the centred line just above the totals
    if not when:
        return None
    tl = lines[tot_i]
    tot = {}
    for k, code in (("Yeas", "Y"), ("Nays", "N"), ("Absent", "X"), ("Exc", "E")):
        m = re.search(rf"\b{k}:\s*(\d+)", tl)
        if not m:
            return None
        tot[code] = int(m.group(1))
    result = squeeze(re.sub(r".*\bExc:\s*\d+", "", tl))
    groups, printed, cur = {}, {}, None
    for ln in lines[tot_i + 1:]:
        m = re.match(r"\s*([A-Z][A-Z ]+?):\s*(\d+)\s*$", ln)
        if m and m.group(1).strip() in GROUPS:
            cur = GROUPS[m.group(1).strip()]
            printed[cur] = printed.get(cur, 0) + int(m.group(2))
            groups.setdefault(cur, [])
            continue
        if not ln.strip():
            continue
        if cur is None:
            return None
        groups[cur] += [squeeze(x) for x in re.split(r"\s{2,}", ln.strip()) if x.strip()]
    return {"n": n, "date": when[0], "time": when[1], "bill_text": squeeze(bill_text), "title": squeeze(" ".join(title)),
            "question": squeeze(question), "result": result, "tot": tot, "printed": printed, "groups": groups}


SENATE_ENTRY = re.compile(r"(?:^|\s)([YNAE])\s+((?:MR\.? PRESIDENT)|[A-Z][A-Z'’.\-]*(?:,\s*[A-Z]\.?)?(?:\s(?![YNAE]\s)[A-Z][A-Z'’.\-]+)*)(?=\s|$)")


def parse_senate(text: str, year: int) -> dict | None:
    """A Senate roll call file (plain text) -> its facts and each senator's vote."""
    lines = [squeeze(ln) for ln in text.splitlines() if ln.strip()]
    m = re.match(r"[A-Z][a-z]+day,\s+([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP]M)", lines[0] if lines else "")
    tot_i = next((i for i, ln in enumerate(lines) if re.match(r"Yea:\s*\d+\s+Nay:\s*\d+", ln)), None)
    rc = next((re.search(r"RCS\s*#\s*(\d+)", ln) for ln in lines if re.search(r"RCS\s*#\s*\d+", ln)), None)
    if not m or tot_i is None or not rc:
        return None
    month = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
             "December"].index(m.group(1)) + 1
    h = int(m.group(4)) % 12 + (12 if m.group(6) == "PM" else 0)
    head = [ln for ln in lines[1:tot_i] if ln not in ("West Virginia Senate", "Roll Call")]
    bill_text = head[0] if head else ""
    title = " ".join(head[1:])
    tl = lines[tot_i]
    tot = {}
    for k, code in (("Yea", "Y"), ("Nay", "N"), ("Absent", "X"), ("Excused", "E")):
        mm = re.search(rf"\b{k}:\s*(\d+)", tl)
        if not mm:
            return None
        tot[code] = int(mm.group(1))
    groups, footer = {"Y": [], "N": [], "X": [], "E": []}, []
    for ln in lines[tot_i + 1:]:
        if re.match(r"SEQ\.\s*NO\.", ln):
            break
        found = list(SENATE_ENTRY.finditer(ln))
        if found and "".join(x.group(0) for x in found).replace(" ", "") == ln.replace(" ", ""):
            for x in found:
                groups[{"Y": "Y", "N": "N", "A": "X", "E": "E"}[x.group(1)]].append(squeeze(x.group(2)))
        else:
            footer.append(ln)
    return {"n": int(rc.group(1)), "date": f"{m.group(3)}-{month:02d}-{int(m.group(2)):02d}", "time": f"{h:02d}:{m.group(5)}",
            "bill_text": bill_text, "title": title, "question": " ".join(footer), "result": "", "tot": tot,
            "printed": {k: len(v) for k, v in groups.items()}, "groups": groups}


# ---------------------------------------------------------------- the list of roll calls

def parse_index(page: str, year: int, kind: str) -> dict:
    """The session's list of roll calls on bills -> {('h', 413): [{'bill', 'text', 'date', 'file'}], ...}."""
    out = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(tds) < 4:
            continue
        bill = parse_bill(cell(tds[0]))
        for href, text in re.findall(r'<a href="([^"]*/votes/(?:house|senate)/[^"]+\.pdf)"[^>]*>(.*?)</a>', tds[3], re.S):
            mh = re.search(rf"/legisdocs/{year}/{kind}/votes/house/(\d+)\.pdf", href, re.I)
            ms = re.search(rf"/legisdocs/{year}/{kind}/votes/senate/(\d\d)-(\d\d)-(\d+)\.pdf", href, re.I)
            if not (mh or ms):
                continue
            t = cell(text)
            rn = re.search(r"\(Roll No\.\s*(\d+)\s*\)", t)
            ch, n = ("h", int(mh.group(1))) if mh else ("s", int(ms.group(3)))
            out.setdefault((ch, n), []).append({"bill": bill or "", "text": squeeze(re.sub(r"\(Roll No\.\s*\d+\s*\)", "", t)),
                                                "roll": int(rn.group(1)) if rn else None, "date": cell(tds[2]),
                                                "md": f"{ms.group(1)}-{ms.group(2)}" if ms else ""})
    return out


def sessions_of(run: Run, year: int, meta: dict) -> list[str]:
    """The regular session and any extraordinary sessions of a year (the vote list says when one does not exist)."""
    known = (meta.get("sessions") or {}).get(str(year))
    if known and year < run.today.year:
        return known
    out = ["RS"]
    for k in range(1, 8):
        kind = f"{k}X"
        try:
            page = run.get(VOTES_INDEX.format(y=year, t=kind))
        except FetchError:
            break
        if re.search(r"does not exist", page, re.I):
            break
        out.append(kind)
    meta.setdefault("sessions", {})[str(year)] = out
    return out


def update_rollcalls(run: Run, year: int, kind: str, meta: dict) -> tuple[dict, dict]:
    """Reads the session's new roll call files; returns (roll calls, list entries)."""
    session = session_of(year, kind)
    path = run.dir / "rollcalls" / f"{session}.json"
    doc = read_json(path, {}) or {}
    if doc.get("version") != ROLLCALLS_VERSION:
        doc = {"version": ROLLCALLS_VERSION, "h": {}, "s": {}, "absent": {"h": [], "s": []}, "tried": {}}
    index = {}
    try:
        page = run.get(VOTES_INDEX.format(y=year, t=kind))
        index = parse_index(page, year, kind)
        doc["index"] = {f"{ch}{n}": v for (ch, n), v in sorted(index.items())}
    except FetchError as e:
        run.problem(f"the {year} list of roll calls could not be read ({e}); kept the saved one")
        index = {(k[0], int(k[1:])): v for k, v in (doc.get("index") or {}).items()}
    done = doc.get("done") and year < run.today.year
    if not done:
        read_house(run, year, kind, doc, index)
        read_senate(run, year, kind, doc, index)
        if year < run.today.year and not run.out_of_time():
            doc["done"] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, doc)
    return doc, index


def read_house(run: Run, year: int, kind: str, doc: dict, index: dict) -> None:
    """House files are numbered 1, 2, 3...: read every number not read yet, through the last one listed, then on until three
    numbers in a row are missing."""
    have = doc["h"]
    absent = set(doc["absent"]["h"])
    top = max([n for (ch, n) in index if ch == "h"] + [int(k) for k in have] + [0])
    n, miss = 0, 0
    while not run.out_of_time():
        n += 1
        if str(n) in have:
            miss = 0
            continue
        if n in absent and n < top and ("h", n) not in index:
            miss += 1
            continue
        if n > top and miss >= 3:
            break
        url = HOUSE_PDF.format(y=year, t=kind, n=n)
        try:
            raw = run.get(url, binary=True)
            run.pages += 1
        except FetchError as e:
            if "HTTP 404" in str(e):
                absent.add(n)
                miss += 1
                continue
            raise
        miss = 0
        rc = parse_house(pdf_text(raw, layout=True), year)
        if not rc or rc["n"] != n:
            run.problem(f"House roll call {n} of {year} could not be read ({url})")
            continue
        rc["url"] = url
        have[str(n)] = rc
    doc["absent"]["h"] = sorted(absent)


def read_senate(run: Run, year: int, kind: str, doc: dict, index: dict) -> None:
    """Senate files are filed under their date ('03-24-0156'): read each one the list links to, then try each missing number
    on the days of the roll calls just before and after it."""
    have = doc["s"]
    days = {n: v[0]["md"] for (ch, n), v in index.items() if ch == "s" and v[0]["md"]}
    for n, rc in have.items():
        days.setdefault(int(n), rc["date"][5:])
    tried = doc.setdefault("tried", {})
    wanted = sorted(days)
    top = max(wanted + [0])
    for n in range(1, top + 1):
        if run.out_of_time():
            return
        if str(n) in have:
            continue
        if n in days:
            options = [days[n]]
        else:
            near = [days[j] for j in (max([j for j in days if j < n] or [0]), min([j for j in days if j > n] or [0])) if j]
            options = [d for i, d in enumerate(near) if d not in near[:i]]
        options = [d for d in options if d not in tried.get(str(n), [])]
        for md in options:
            url = SENATE_PDF.format(y=year, t=kind, md=md, n=n)
            try:
                raw = run.get(url, binary=True)
                run.pages += 1
            except FetchError as e:
                if "HTTP 404" in str(e):
                    tried.setdefault(str(n), []).append(md)
                    continue
                raise
            rc = parse_senate(pdf_text(raw, layout=False), year)
            if not rc or rc["n"] != n:
                run.problem(f"Senate roll call {n} of {year} could not be read ({url})")
                break
            rc["url"] = url
            have[str(n)] = rc
            break


# ---------------------------------------------------------------- bills

def parse_bill_rows(page: str) -> dict:
    out = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(tds) < 3:
            continue
        k = parse_bill(cell(tds[0]))
        if not k:
            continue
        out[k] = {"title": cell(tds[1]), "raw_status": cell(tds[2])}
    return out


def update_bills(run: Run, year: int, kind: str, meta: dict, wanted: set) -> dict:
    """A session's bills and resolutions: read every day in the session's year, weekly the next year, then once more."""
    session = session_of(year, kind)
    path = run.dir / "bills" / f"{session}.json"
    doc = read_json(path, {}) or {}
    bills = doc.get("bills", {}) if doc.get("version") == BILLS_VERSION else {}
    read = (meta.get("bills_read") or {}).get(session, "")
    age = (run.today - dt.date.fromisoformat(read)).days if read else 999
    stale = not read or (year == run.today.year and age >= 1) or (year == run.today.year - 1 and age >= 7) or \
        any(k not in bills for k in wanted)
    if stale and not run.out_of_time():
        try:
            got = parse_bill_rows(run.get(BILLS_PAGE.format(y=year, t=kind)))
            got |= parse_bill_rows(run.get(RES_PAGE.format(y=year, t=kind)))
            if got:
                bills = {k: (bills.get(k, {}) | v) for k, v in got.items()}
                meta.setdefault("bills_read", {})[session] = run.today.isoformat()
        except FetchError as e:
            print(f"  the {session} bill list could not be read ({e}); kept the saved one", flush=True)
    ended = year < run.today.year
    for k, b in bills.items():
        b["url"] = bill_url(k, session)
        b.update(bill_status(b.get("raw_status", ""), ended))
    write_json(path, {"version": BILLS_VERSION, "bills": dict(sorted(bills.items()))}, pretty=True)
    return bills


def bill_status(raw: str, ended: bool) -> dict:
    s = squeeze(raw)
    low = s.lower()
    if low.startswith("signed"):
        return {"status": "Signed by the governor", "passed": True, "over": True}
    if "without signature" in low:
        return {"status": "Became law without the governor’s signature", "passed": True, "over": True}
    if low.startswith("vetoed"):
        return {"status": "Vetoed by the governor", "passed": True, "over": True}
    if low.startswith("adopted"):
        return {"status": "Adopted", "passed": True, "over": True}
    if low.startswith("rejected"):
        return {"status": "Rejected", "passed": False, "over": True}
    m = re.match(r"incorporated into (.*)", s, re.I)
    if m:
        return {"status": f"Folded into {m.group(1)}", "passed": False, "over": True}
    if ended:
        return {"status": "Not passed before the session ended" if low in ("pending", "") else s, "passed": False, "over": True}
    return {"status": "" if low == "pending" else s, "passed": False, "over": False}


def history_text(run: Run, year: int, kind: str, bill: str, ch: str, n: int, meta: dict) -> str:
    """What a bill's history says a roll call was ('Passed Senate'), for a roll call the session's list leaves out."""
    saved = meta.setdefault("history_text", {})
    k = f"{session_of(year, kind)}:{bill}:{ch}{n}"
    if k in saved:
        return saved[k]
    if run.out_of_time():
        return ""
    try:
        page = run.get(bill_url(bill, session_of(year, kind)))
    except FetchError:
        return ""
    folder = "house" if ch == "h" else "senate"
    pat = rf"/votes/{folder}/{n:05d}\.pdf" if ch == "h" else rf"/votes/{folder}/\d\d-\d\d-{n:04d}\.pdf"
    found = re.search(r'href="[^"]*' + pat + r'"[^>]*>(.*?)</a>', page, re.S | re.I)
    text = squeeze(re.sub(r"\(Roll No\.\s*\d+\s*\)", "", cell(found.group(1)))) if found else ""
    if text:
        saved[k] = text
    return text


# ---------------------------------------------------------------- members

def parse_roster(page: str, ch: str) -> tuple[list, dict]:
    """A roster page -> (members, leadership roles by roster key)."""
    out = []
    for row in re.findall(r'<tr valign="top">(.*?)</tr>', page, re.S):
        tds = re.findall(r'<td class="tdborder"[^>]*>(.*?)</td>', row, re.S)
        if len(tds) < 5:
            continue
        key = re.search(r'member=([^"]+)"', tds[0])
        if not key:
            continue
        name = cell(tds[0])
        dist = re.match(r"\s*0*(\d+)\s*(?:<br\s*/?>\s*(.*))?", tds[2], re.I | re.S)
        if not dist:
            continue
        email = re.search(r"mailto:\s*([\w.'-]+@wv(?:house|senate)\.gov)", row, re.I)
        img = re.search(r'<img src="([^"]*images/members/[^"]+)"', tds[0], re.I)
        phone = re.search(r"\(\d{3}\) \d{3}-\d{4}", cell(row))
        out.append({"key": htmllib.unescape(key.group(1)).strip(), "name": name, "party": cell(tds[1]),
                    "d": str(int(dist.group(1))), "county": cell(dist.group(2) or "") if ch == "s" else "",
                    "email": email.group(1).strip() if email else "", "phone": phone.group(0) if phone else "",
                    "photo": urllib.parse.urljoin(ROSTER[ch], img.group(1).strip()) if img else ""})
    roles = {}
    for title, links in re.findall(r"<strong>([^<:]+):?\s*</strong>(.*?)<br", page, re.S):
        t = squeeze(title)
        norm = {"Speaker of the House": "Speaker", "President": "Senate President", "President of the Senate": "Senate President"}.get(t, t)
        if not re.fullmatch(r"(Speaker|Senate President|(Majority|Minority) (Leader|Whip)|(Speaker|President) Pro Tempore)", norm):
            continue
        for key in re.findall(r'member=([^"]+)"', links):
            roles.setdefault(htmllib.unescape(key).strip(), norm)
    return out, roles


def key_last(key: str) -> tuple[str, str]:
    """'Delegate Smith, B.' -> ('Smith', 'B'); 'Speaker Hanshaw' -> ('Hanshaw', ''); 'Senator Maynard, Z.' -> ('Maynard', 'Z')."""
    k = re.sub(r"^(Delegate|Senator|Speaker|President)\s+", "", key.strip())
    m = re.fullmatch(r"(.+?),\s*([A-Z])\.?", k)
    return (m.group(1).strip(), m.group(2)) if m else (k.strip(), "")


def update_members(run: Run, meta: dict) -> dict:
    """The members: those on the rosters now, everyone who was on them before (kept in members.json), and the members
    in PAST. Each has the days they served, to match roll call names by date."""
    path = run.dir / "members.json"
    saved = {m["id"]: m for m in (read_json(path, {}) or {}).get("members", [])}
    members, used = {}, set()

    def new_id(ch, name):
        base = f"{ch}-{slug(name)}"
        mid, k = base, 2
        while mid in used:
            mid, k = f"{base}-{k}", k + 1
        used.add(mid)
        return mid

    for ch, d, name, last, party, county, start, end in PAST:
        mid = new_id(ch, name)
        members[mid] = {"id": mid, "ch": ch, "name": name, "last": last, "first": name.split()[0], "party": party,
                        "county": county, "d": d, "current": False, "terms": [{"d": d, "from": start, "to": end}],
                        "since": start, "since_exact": False, "left": end, "url": ""}          # most served before 2024
    rosters_ok = True
    for ch in ("s", "h"):
        try:
            rows, roles = parse_roster(run.get(ROSTER[ch]), ch)
        except FetchError as e:
            run.problem(f"the {CODE[ch]} roster could not be read ({e}); kept the saved members")
            rows, roles = [], {}
        if len(rows) < SEATS[ch] * 0.8:
            rosters_ok = False
            continue
        roster_check.listed(run, ch, [(r["d"], r["name"]) for r in rows])
        for r in rows:
            last, initial = key_last(r["key"])
            prev = next((m for m in saved.values() if m["ch"] == ch and m.get("roster_key") == r["key"] and m["d"] == r["d"]
                         and fold(m["name"]) == fold(r["name"])), None)
            mid = prev["id"] if prev and prev["id"] not in used else new_id(ch, r["name"])
            used.add(mid)
            start = JOINED.get((ch, r["d"], last)) or (prev or {}).get("since") or new_since(run, bool(saved))
            if start == run.today.isoformat() and not prev:
                run.problem(f"{r['name']} ({CODE[ch]} District {r['d']}) is new on the roster; counted from today until the day they "
                            f"took office is added to JOINED in pipeline/state_wv.py")
            members[mid] = {"id": mid, "ch": ch, "name": r["name"], "last": last, "first": r["name"].split()[0], "initial": initial,
                            "party": PARTY.get(r["party"], r["party"][:1]), "county": r["county"], "d": r["d"], "current": True,
                            "terms": [{"d": r["d"], "from": FIRST_VOTE.get((ch, r["d"], last), start), "to": None}], "since": start,
                            "since_exact": (ch, r["d"], last) in JOINED,          # only a date the Manual or a press release gives
                            "roster_key": r["key"], "url": MEMBER_PAGE[ch].format(key=r["key"].replace(" ", "%20")),
                            "email": r["email"], "phone": r["phone"], "photo_src": r["photo"],
                            "photo_saved": (prev or {}).get("photo_saved", "")}
            role = roles.get(r["key"]) or {"President": "Senate President", "Speaker": "Speaker"}.get(r["key"].split()[0])
            if role:
                members[mid]["role"] = role
    # Anyone on the rosters before who is not now (and not in PAST) has left: kept as a former member.
    for mid, m in saved.items():
        if mid in members or any(p["ch"] == m["ch"] and p["d"] == m["d"] and fold(p["last"]) == fold(m["last"]) and not p["current"]
                                 for p in members.values()):
            continue
        if not rosters_ok:
            members[mid] = m
            continue
        if m.get("current"):
            left = (dt.date.fromisoformat(CONFIG["term"]["start"]) - dt.timedelta(days=1)).isoformat() \
                if m.get("since", "") < CONFIG["term"]["start"] <= run.today.isoformat() else run.today.isoformat()
            m = m | {"current": False, "left": left, "terms": [t | {"to": t.get("to") or left} for t in m.get("terms", [])]}
            if left == run.today.isoformat():
                run.problem(f"{m['name']} ({CODE[m['ch']]} District {m['d']}) is no longer on the roster; counted to today until "
                            f"the last day is added to PAST in pipeline/state_wv.py")
        members[mid] = m
    for m in members.values():
        m["first_seen"] = (saved.get(m["id"]) or {}).get("first_seen") or run.today.isoformat()
    return members


def new_since(run: Run, had_members: bool) -> str:
    """When a member first on the roster today took office: the start of the term while the term's first session is
    still ahead or under way (an elected member), else today (a member appointed since, until the date is added to JOINED)."""
    if not had_members:
        return "2024-12-01"
    start = term_start(run.today.isoformat())
    return start if run.today.isoformat() < f"{int(start[:4]) + 1}-04-01" else run.today.isoformat()


def serving(members: dict, ch: str, day: str) -> list:
    return [m for m in members.values() if m["ch"] == ch and any(t["from"] <= day and (t["to"] is None or day <= t["to"])
                                                                 for t in m["terms"])]


def match_name(label: str, ch: str, pool: list) -> list:
    """A roll call name -> the members serving that day it can be ('Smith, B' -> the Smith whose first name starts with B)."""
    t = squeeze(label)
    if re.fullmatch(r"MR\.? PRESIDENT", t, re.I):
        return [m for m in pool if m.get("role") == "Senate President"]
    speaker = re.fullmatch(r"Speaker\s+(.+)", t)
    if speaker:
        t = speaker.group(1)
    m = re.fullmatch(r"(.+?),\s*([A-Za-z])\.?", t)
    last, initial = (m.group(1), m.group(2).upper()) if m else (t, "")
    out = [p for p in pool if fold(p["last"]) == fold(last)]
    if initial:
        out = [p for p in out if (p.get("initial") or p["first"][:1]).upper() == initial]
    if speaker:
        out = [p for p in out if p.get("role") == "Speaker"]
    return out


# ---------------------------------------------------------------- what each roll call was

def describe(ch: str, rc: dict, entry: dict | None) -> tuple[str, str, str]:
    """(question, step, result) from the list's wording ('House concurred in Senate amendment and passed bill') or, for a
    roll call not on the list, from the record itself."""
    text = (entry or {}).get("text", "")
    q = text or tidy_question(rc.get("question", ""))
    low = (text or rc.get("question", "")).lower()
    if re.search(r"veto|obj(?:ections?|\.)\s+of\s+the\s+governor", low):          # "repassed to meet the obj. of the Governor"
        act = "After veto"
    elif re.search(r"conference", low):
        act = "Conference report"
    elif re.search(r"refused? to concur", low):          # the motion to refuse, whatever it asks of the other chamber
        act = "Refuse to concur"
    elif re.search(r"\brecede", low):
        act = "Recede"
    elif re.search(r"concur", low):
        act = "Concurrence"
    elif re.search(r"\beffect", low):
        act = "Effective date"
    elif re.search(r"constitutional rule|dispense", low):
        act = "Constitutional rule"
    elif re.match(r"passage\b", low) or (re.search(r"reconsider", low) and re.search(r"\bpassed\b", low)):
        act = "Passage"          # "Passage-senate amended hb"; "Senate reconsidered action and passed bill"
    elif re.search(r"amend", low) and not re.search(r"passed", low):
        act = "Amendment"
    elif re.search(r"previous question", low):
        act = "Previous question"
    elif re.search(r"\bmotion\b|\btable\b|discharge|postpone|refer\b|reconsider|laid over|reference", low):
        act = "Motion"
    elif re.search(r"\bpass|3rd reading|third reading|reject", low):
        act = "Passage"
    elif re.search(r"adopt", low):
        act = "Adoption"
    else:
        act = ""
    res = ""
    printed = (rc.get("result") or "").upper()
    if printed in ("PASSED", "ADOPTED", "REJECTED", "FAILED", "LOST"):
        res = printed.capitalize()
        if res == "Lost":
            res = "Failed"
    if not res and text:
        if re.search(r"\b(rejected|failed|refused)\b(?!\s+to\s+concur)", low):
            res = "Rejected"
        elif re.search(r"\b(passed|repassed)\b", low):
            res = "Passed"
        elif re.search(r"\b(adopted|suspended|dispensed|concurred|receded|effective|amended)\b", low):
            res = "Adopted"
    if res in ("Adopted",) and act == "Passage":
        res = "Passed"
    return q, act, res


QUESTIONS = [(r"^PASSAGE\b", "Passage"), (r"^EFFECT FROM PASSAGE", "Effective from passage"),
             (r"^SUSPEND CONSTITUTIONAL RULE", "Dispense with the constitutional rule"), (r"^ADOPTION", "Adoption"),
             (r"^PREVIOUS QUESTION", "Previous question"), (r"^RULING OF THE CHAIR", "Ruling of the chair"),
             (r"^3rd Reading", "Third reading"), (r"^Concur and Pass", "Concur and pass")]


def tidy_question(q: str) -> str:
    t = squeeze(q)
    for a, b in QUESTIONS:
        if re.match(a, t, re.I):
            return b + t[re.match(a, t, re.I).end():].lower()
    m = re.match(r"^HFA\s+([A-Z'\-]+)\s+(\S+)\s*(#\d+)?", t)
    if m:
        return f"House floor amendment ({m.group(1).title()}{' ' + m.group(3) if m.group(3) else ''})"
    return t[:1].upper() + t[1:].lower() if t.isupper() else t


def disagrees(rc: dict, entry: dict | None) -> bool:
    """True when the House record prints one outcome and the list's wording says the other (the list names some actions the
    same way whatever the outcome: "Dispensed with Constitutional Rule" on a roll call the record shows rejected)."""
    text = ((entry or {}).get("text") or "").lower()
    printed = (rc.get("result") or "").upper()
    if not text or printed not in ("PASSED", "ADOPTED", "REJECTED", "FAILED", "LOST"):
        return False
    neg = bool(re.search(r"\b(rejected|failed|refused)\b(?!\s+to\s+concur)", text))
    return neg != (printed in ("REJECTED", "FAILED", "LOST"))


def notes_for(ch: str, act: str, q: str, tot: dict) -> list:
    out = []
    if act == "Effective date" and re.search(r"from passage", q, re.I):
        need = -(-SEATS[ch] * 2 // 3)
        out.append(f"Making a bill effective from passage needs two-thirds of the members elected: {need} of {SEATS[ch]}.")
    if act == "Constitutional rule":
        out.append("Dispensing with the rule that a bill be read on three days needs four-fifths of the members present.")
    return out


# ---------------------------------------------------------------- votes

def update_votes(run: Run, year: int, kind: str, doc: dict, index: dict, bills: dict, members: dict, meta: dict) -> None:
    session = session_of(year, kind)
    vdir = run.dir / "votes" / session
    vdir.mkdir(parents=True, exist_ok=True)
    held = {k: h for k, h in (meta.get("held") or {}).items() if h.get("session") != session}
    written = set()
    for ch in ("h", "s"):
        for n, rc in sorted(doc[ch].items(), key=lambda kv: int(kv[0])):
            n = int(n)
            vid = f"{session}-{ch}-{n}"
            p = vdir / f"{vid}.json"
            label = f"{CODE[ch]} roll call {n}, {ap(rc['date'])}"
            entries = index.get((ch, n)) or []
            bill = parse_bill(rc["bill_text"])
            block = []
            if not bill:
                kinds = re.fullmatch(r"(HCR|SCR|HR|SR|HJR|SJR)", rc["bill_text"].strip())
                listed = [e["bill"] for e in entries if e["bill"]]
                if kinds and listed and all(re.match(kinds.group(1) + r"\d", b) for b in listed):
                    block = sorted(set(listed), key=lambda b: int(re.sub(r"\D", "", b)))
                    bill = block[0]
            if not bill:
                continue          # quorum calls and rulings of the chair: not tied to a bill, not listed
            entry = next((e for e in entries if e["bill"] == bill), None)
            if not entry and entries and not block:
                entry = None          # the list files this roll call under another bill; the record's own bill is used
            why = DISAGREE.get(vid) or RETAKEN.get(vid) or ""
            pool = serving(members, ch, rc["date"])
            pos, d = {}, {}
            for code, names in rc["groups"].items():
                if code not in ("Y", "N", "X", "E"):
                    why = why or f"the record has a group of names it calls {code}"
                    continue
                if len(names) != rc["tot"].get(code, -1):
                    why = why or f"the record lists {len(names)} names under {code} but prints {rc['tot'].get(code)}"
                for name in names:
                    found = match_name(name, ch, pool)
                    if len(found) != 1:
                        why = why or (f"the record names {name}, who could not be matched to a member serving that day" if not found
                                      else f"the record names {name}, which fits more than one member serving that day")
                        continue
                    mid = found[0]["id"]
                    if mid in pos:
                        why = why or f"{found[0]['name']} is listed twice"
                    pos[mid], d[mid] = code, found[0]["d"]
            if not why:
                for code in ("Y", "N", "X", "E"):
                    if sum(c == code for c in pos.values()) != rc["tot"].get(code, 0):
                        why = f"the names add up to {sum(c == 'Y' for c in pos.values())}-{sum(c == 'N' for c in pos.values())}, " \
                              f"but the record prints {rc['tot']['Y']}-{rc['tot']['N']}"
                        break
            if not why:
                missing = [m["name"] for m in pool if m["id"] not in pos]
                if missing:
                    why = f"the record does not list {', '.join(missing[:3])}, serving that day"
            if not why and not entries and ch == "s":
                text = history_text(run, year, kind, bill, ch, n, meta)
                if text:
                    entry = {"bill": bill, "text": text}
            if disagrees(rc, entry):          # the record's own question and result
                print(f"  {vid}: the list says “{entry['text']}”, the record {rc['result'].lower()}; shown as the record has it", flush=True)
                entry = None
            q, act, res = describe(ch, rc, entry)
            fix = JOURNAL_RESULT.get(vid) if not res else None
            if fix:
                q, act, res = fix.get("q", q), fix.get("act", act), fix["res"]
            if not why and not res:
                why = "the record does not print the result, and the bill’s history does not list this roll call yet"
            if why:
                held[vid] = {"session": session, "ch": ch, "seq": n, "url": rc["url"], "why": why, "label": label}
                if p.exists():
                    p.unlink()
                continue
            notes = notes_for(ch, act, q, rc["tot"])
            v = {"id": vid, "ch": ch, "session": session, "seq": n, "date": rc["date"], "time": rc["time"], "bill": bill,
                 "bills": block if len(block) > 1 else [], "q": q, "act": act, "res": res,
                 "tot": {"Y": rc["tot"]["Y"], "N": rc["tot"]["N"], "X": rc["tot"]["X"], "E": rc["tot"]["E"], "A": 0},
                 "src": rc["url"], "pos": pos, "d": d, "note": " ".join(notes)}
            if bill not in bills and rc.get("title"):
                v["title"] = rc["title"]
            old = read_json(p, None)
            if old != v:
                write_json(p, v)
                if old is None:
                    run.changed.append(vid)
            written.add(vid)
    for p in vdir.glob("*.json"):
        if p.stem not in written and p.stem not in held:
            p.unlink()
    meta["held"] = held
    print(f"West Virginia {session}: {len(written)} roll calls saved, {sum(1 for h in held.values() if h['session'] == session)} held back",
          flush=True)


# ---------------------------------------------------------------- the run

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = {}
    try:
        members = update_members(run, meta)
        years = list(range(FIRST_YEAR, today.year + 1))
        wanted = None
        if getattr(args, "sessions", None):
            wanted = {s.lower() for s in args.sessions}
            years = sorted({int(s[:4]) for s in wanted})
        for y in years:
            for kind in sessions_of(run, y, meta):
                session = session_of(y, kind)
                if wanted and session not in wanted and str(y) not in wanted:
                    continue
                doc, index = update_rollcalls(run, y, kind, meta)
                need = {parse_bill(rc["bill_text"]) for ch in ("h", "s") for rc in doc[ch].values()} - {None}
                bills = update_bills(run, y, kind, meta, need)
                update_votes(run, y, kind, doc, index, bills, members, meta)
        if not args.skip_photos:
            update_photos(run, members)
    except FetchError as e:
        run.problem(f"the Legislature's website could not be read ({e}); kept the saved votes")
    finally:
        if members:
            out = [{k: v for k, v in m.items() if not k.startswith("_")} for m in sorted(members.values(), key=lambda m: m["id"])]
            write_json(run.dir / "members.json", {"checked": today.isoformat(), "members": out}, pretty=True)
        finish(run, meta, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"West Virginia members: {sum(m['ch'] == 'h' for m in cur)} delegates, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{sum(1 for m in members.values() if not m.get('current'))} former; {run.requests} requests", flush=True)
    return run


def update_photos(run: Run, members: dict) -> None:
    """Each current member's official portrait from the roster, saved again when its address changes."""
    for m in sorted(members.values(), key=lambda m: m["id"]):
        src = m.get("photo_src", "")
        if not m.get("current") or not src or run.out_of_time():
            continue
        if m.get("photo_saved") != src or not (run.dir / "photos" / f"{m['id']}.jpg").exists():
            if save_photo(run, m, src):
                m["photo_saved"] = src


def save_photo(run: Run, m: dict, url: str) -> bool:
    """The official portrait, cropped to the page's size. False if it could not be read (tried again on the next run)."""
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    try:
        raw = run.get(url, binary=True)
        img = ImageOps.fit(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS,
                           centering=(0.5, 0.25))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
        return True
    except Exception as e:      # a missing portrait never stops the update
        print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
        return False


def public_config(meta: dict) -> dict:
    out = {"dnames": meta.get("dnames", {}), "officeLabel": "Phone listed by the Legislature",
           "memberLink": {"h": "House page", "s": "Senate page"}}
    day = (meta.get("last_checked") or "")[:10]
    if day and day < "2027-07-01" and meta.get("roster_term", "") < CONFIG["term"]["start"]:
        out["notice"] = ("West Virginia’s legislators elected Nov. 3, 2026 took office Dec. 1, 2026. The Legislature’s member lists "
                         "still show the members of 2025–2026, so this page does too until those lists change.")
    return out


def finish(run: Run, meta: dict, members: dict) -> None:
    names = {f"h{i}": district_name("h", str(i)) for i in range(1, 101)} | {f"s{i}": district_name("s", str(i)) for i in range(1, 18)}
    meta["dnames"] = dict(sorted(names.items()))
    # The rosters show the new Legislature once a member who was not serving before Dec. 1, 2026 appears on them.
    if any(m.get("current") and m.get("since", "") >= CONFIG["term"]["start"] for m in members.values()):
        meta["roster_term"] = CONFIG["term"]["start"]
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
