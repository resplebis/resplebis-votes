"""Maine Legislature connector for the state legislatures pages.

Official sources, all on legislature.maine.gov (no key needed). Its robots.txt asks automated readers to stay out of the
old bill status pages (/LawMakerWeb) and two bill search pages, which this connector never reads (it only links to them for
readers). The Legislature's older address, www.mainelegislature.org, forwards to this one and asks AI tools not to read it;
this connector never uses that address.

  The data service behind the Legislature's Bill Tracker (/backendLM/breeze/data): every floor roll call of each
      Legislature in both chambers (the motion, the date, the result, the totals and the votes the motion needed), each
      member's vote, every member (by a code for each chamber they served in), and each bill's number, title and amendments.
  The House's member lists by district, for the Legislature sitting now and the one before
      (/house/house/MemberProfiles/List), with each representative's party, town, email address, committees and official
      portrait, and its list of the members serving now with their phone and leadership post
      (/house/house/Home/ExportActiveMembers).
  The Senate's district listing (/senate/district-listing/9526) and each district's page (/DistrictN), with the senator's
      party, county, phone, email and official portrait.
  The House Clerk's roll call PDFs (/house/Repository/Documents/{legislature}/RollCalls/), linked as each House vote's
      official tally.

A Legislature sits for two years from the first Wednesday of December after the election (the 132nd: Dec. 4, 2024 to
Dec. 1, 2026; the 133rd from Dec. 2, 2026) and numbers each chamber's roll calls once for its whole term, special sessions
included.

A vote is published when every member it lists has a district and was serving that day, every member serving that day is
listed, and the marks add up to the totals the Legislature records. Anything else is held back, tried again on later runs and
listed on the page.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import io
import json
import re
import time
import unicodedata
import urllib.parse

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://legislature.maine.gov"
DATA = SITE + "/backendLM/breeze/data"
HOUSE = SITE + "/house/house"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "ME", "slug": "maine", "name": "Maine", "body": "Maine Legislature", "capital": "Augusta",
    # 151 House and 35 Senate districts, drawn separately (they do not nest), numbered, unchanged since the 2022 election.
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 35, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 151,
              "district": "House district"},
    },
    "districts": 151,
    # The 133rd Legislature, elected Nov. 3, 2026, convened Dec. 2, 2026 (Me. Const. art. IV, pt. 3, sec. 1: the first
    # Wednesday of December after the election); its first regular session opens Jan. 6, 2027.
    "term": {"start": "2026-12-02", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "zooms": [
        ["Portland area", [-70.42, 43.56, -70.10, 43.78]],
        ["Southern Maine", [-70.99, 43.07, -70.25, 43.65]],
        ["Lewiston and Auburn", [-70.35, 44.00, -70.08, 44.20]],
        ["Augusta area", [-69.97, 44.20, -69.60, 44.48]],
        ["Midcoast", [-70.05, 43.72, -68.80, 44.45]],
        ["Bangor area", [-68.98, 44.68, -68.55, 44.95]],
    ],
    "words": {"X": "Not voting", "E": "Excused", "A": "Restricted"},
    "tally": [["X", "not voting"], ["E", "excused"], ["A", "restricted"]],
    "credit": {"h": "Maine House of Representatives", "s": "Maine Senate"},          # under each official portrait
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/billtracker/",
        "voter_lookup": "https://www.maine.gov/sos/cec/elec/voter-info/index.html",
        "boundaries": SITE + "/house/house/MemberProfiles/ContactYourLegislator",
        "elections": "https://www.maine.gov/sos/cec/elec/index.html",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='23'"},
    "about": {
        "sources": "Votes, bills and members: the official data behind the <a href=\"https://legislature.maine.gov/\" rel=\"noopener\">"
                   "Maine Legislature</a>’s Bill Tracker, which records the floor roll calls and each member’s vote, each bill’s official "
                   "history, and the House’s and Senate’s member lists. Each House vote links to the House Clerk’s roll call sheet. District map: the U.S. Census "
                   "Bureau’s copy of the House and Senate districts. Address lookup: the U.S. Census Bureau geocoder. Photos: the Maine "
                   "House of Representatives and the Maine Senate.",
        "districts_title": "House and Senate districts",
        "districts": "Maine has 151 House districts and 35 Senate districts. They are drawn separately, so a House district and the "
                     "Senate district with the same number are different places. Your address has one representative and one senator. Use "
                     "the House and Senate buttons above the map to switch maps. The House also seats non-voting representatives of "
                     "Maine’s tribal nations, who have no district and are not on the map. Near a district line, check the Legislature’s "
                     "<a href=\"https://legislature.maine.gov/house/house/MemberProfiles/ContactYourLegislator\" rel=\"noopener\">"
                     "Find Your Legislator</a>.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Not voting:</b> the member did not vote. <b>Excused:</b> the chamber excused the "
                 "member. <b>Restricted:</b> the House did not allow the member to vote on that roll call (the House Clerk’s term). "
                 "<b>Not in office:</b> the member was not serving when the vote happened. "
                 "<b>Prevailed / Failed:</b> the motion carried or did not; most need a majority of the members voting. An emergency "
                 "law, a bond issue, a constitutional amendment and overriding a veto need two-thirds, and the vote says how many yes "
                 "votes it needed. "
                 "<b>Committee reports:</b> a bill comes to the floor with its committee’s report: <i>Ought to Pass</i>, <i>Ought to "
                 "Pass as Amended</i> (with the committee’s changes) or <i>Ought Not to Pass</i>. When the committee splits, the chamber "
                 "votes on which report to accept, and accepting an <i>Ought Not to Pass</i> report rejects the bill. "
                 "<b>Passage to be engrossed:</b> the chamber approves the bill’s final wording. <b>Enactment:</b> the final vote, after "
                 "which a bill goes to the governor (a resolve has a vote on final passage instead). A <i>constitutional "
                 "resolution</i> proposes an amendment to Maine’s Constitution: after final passage it goes to the voters, not the "
                 "governor. "
                 "<b>Recede and concur:</b> the chamber drops its own position and agrees with the other chamber’s. <b>Insist:</b> it "
                 "keeps its position. <b>Indefinitely postpone:</b> set aside for good, which is how a chamber kills a bill or an "
                 "amendment. <b>Amendments</b> are named by their filing number (H-2 in the House, S-1 in the Senate).",
        "listed": "Every recorded floor roll call on a bill, resolve, order or other paper in the House and Senate since the 132nd "
                  "Legislature convened in December 2024: committee reports, passage, enactment, amendments, veto overrides and other "
                  "motions about it. Not listed: votes taken by voice, which have no member-by-member record; the Senate’s votes on the "
                  "governor’s nominees; and a few procedural roll calls not tied to any paper (such as a motion to adjourn or to suspend a "
                  "House rule), which the Legislature’s vote records do not include. Committee votes are not included.",
        "who": "Party is shown as the House’s and Senate’s member lists give it, or as the Legislature listed the member when they "
               "left.",
    },
}

CODE = {"h": "House", "s": "Senate"}
SEATS = {"h": 151, "s": 35}
PARTY = {"D": "D", "R": "R", "I": "I", "U": "Unenrolled", "G": "G", "L": "L", "Democrat": "D", "Democratic": "D",
         "Republican": "R", "Independent": "I", "Unenrolled": "Unenrolled", "Green": "G", "Green Independent": "G",
         "Libertarian": "L"}
DELAY = 1.0                           # seconds between requests (robots.txt asks for no pause)
BUDGET_MINUTES = 25                   # Maine's share of the daily job; the rest is read on the next run
MAX_FAILURES = 6                      # consecutive failed requests before the site is left alone for the day
WEEKLY_PER_RUN = 40                   # bills read again for the weekly check in one run (oldest first)
CHUNK = 40                            # roll calls whose member votes are read in one request
ITEM_SPAN = 150                       # bills and orders read in one request (a range of item numbers)
PHOTO_SIZE = (208, 256)
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FIRST_LEG = 132                       # the Legislature that convened in December 2024
KEY_STEP = re.compile(r"^(Enactment|Final passage|Passage|Veto override)\b")
AMEND = re.compile(r"^(Amendment|Committee amendment)\b")

# The senators of the 132nd Legislature, as the Secretary of State certified them (Senate Legislative Record, Dec. 4, 2024,
# pp. S-1 and S-2): district -> name and town. The Senate's own lists now show only the 133rd.
SENATE_132 = {
    1: ("Susan Y. Bernard", "Caribou"), 2: ("Harold L. Stewart III", "Presque Isle"), 3: ("Bradlee Thomas Farrin", "Norridgewock"),
    4: ("Stacey K. Guerin", "Glenburn"), 5: ("Russell J. Black", "Wilton"), 6: ("Marianne Moore", "Calais"),
    7: ("Nicole C. Grohoski", "Ellsworth"), 8: ("Michael Tipping", "Orono"), 9: ("Joseph M. Baldacci", "Bangor"),
    10: ("David G. Haggan", "Hampden"), 11: ("Glenn Chip Curry", "Belfast"), 12: ("Anne H. Beebe-Center", "Rockland"),
    13: ("Cameron D. Reny", "Bristol"), 14: ("Craig V. Hickman", "Winthrop"), 15: ("Richard T. Bradstreet", "Vassalboro"),
    16: ("Scott Wynn Cyrway", "Albion"), 17: ("Jeffrey L. Timberlake", "Turner"), 18: ("Richard A. Bennett", "Oxford"),
    19: ("Joseph E. Martin", "Rumford"), 20: ("Bruce Bickford", "Auburn"), 21: ("Margaret R. Rotundo", "Lewiston"),
    22: ("James D. Libby", "Standish"), 23: ("Matthea Elisabeth Larsen Daughtry", "Brunswick"), 24: ("Denise Tepler", "Topsham"),
    25: ("Teresa S. Pierce", "Falmouth"), 26: ("Timothy E. Nangle", "Windham"), 27: ("Jill C. Duson", "Portland"),
    28: ("Rachel Talbot Ross", "Portland"), 29: ("Anne M. Carney", "Cape Elizabeth"), 30: ("Stacy Fielding Brenner", "Scarborough"),
    31: ("Donna Bailey", "Saco"), 32: ("Henry L. Ingwersen", "Arundel"), 33: ("Matthew A. Harrington", "Sanford"),
    34: ("Joseph E. Rafferty Jr.", "Kennebunk"), 35: ("Mark W. Lawrence", "Eliot"),
}

# Seat changes during a Legislature (see EDITING.md), by the data service's member code. The member lists give who held each
# seat at the end of a Legislature (or now), so a member who left early, or one who arrived after it convened, is listed here
# with the district and the first and last day of service. "leg" is the Legislature (132 unless given). "shown": False keeps
# a first day off the page ("In office since ...") when only an unofficial source gives it.
CHANGES: list[dict] = [
    # House District 24: Joe Perry, elected in November 2024, became State Treasurer and never took his seat. Sean Faircloth won
    # the special election of Feb. 25, 2025 and was added to the House roll on March 4, 2025 (House Legislative Record, p. H-156).
    {"code": "FAIRSF", "ch": "h", "d": 24, "from": "2025-03-04"},
    # House District 94: Kristen Cloutier resigned effective Oct. 31, 2025. Scott Harriman won the special election of Feb. 24,
    # 2026 and was added to the House roll on Feb. 26, 2026 (House Legislative Record of that day).
    {"code": "HARRSA", "ch": "h", "d": 94, "from": "2026-02-26"},
    # House District 29: Kathy Javner died Jan. 10, 2026. Nancy Theriault won the special election of June 9, 2026 and took the
    # oath of office from the governor on July 14, 2026 (House Republican Office release of that day). The House cast no roll
    # calls between then and Dec. 1, 2026. The date is not from an official record, so the page does not show it ("shown").
    {"code": "THERIN2", "ch": "h", "d": 29, "from": "2026-07-14", "shown": False},
]
# A representative who resigned or died is marked on the House's member list, and the date is on their member page
# ("Resigned: Nov 16, 2026"); the update reads it there (once), so only the Senate's departures and each new member's first
# day need an entry above. An entry with "to" overrides the member page.


# Where official records disagree about a member's vote. The House Clerk's roll call sheet is the House's official record, so
# the page follows it ("marks": member code -> mark on the sheet). The Senate's printed Legislative Record (published through
# May 29, 2025) was compared with every Senate vote it covers; where it names a senator on the other side, the page shows the
# Legislature's roll call record and says so.
SREC = "The Senate’s printed Legislative Record for this day "
CORRECTIONS = {
    # Roll call 603 (HR 2, June 25, 2025): the sheet lists the Speaker under "EXCUSED VOTE"; the vote data lists him as not voting.
    "2025rs-h-603": {"marks": {"FECTRM": "E"},
                     "note": "The House Clerk’s roll call sheet lists the Speaker as excused from this vote; the Legislature’s vote "
                             "data lists him as not voting. This page follows the Clerk’s sheet."},
    "2025rs-s-118": {"note": SREC + "lists Senator Farrin as voting yes and Senator Grohoski as voting no; the Legislature’s roll "
                             "call record, shown here, lists the reverse. The totals are the same either way."},
    "2025rs-s-133": {"note": SREC + "lists Senator Bickford as voting yes and Senator Bennett as voting no; the Legislature’s roll "
                             "call record, shown here, lists the reverse. The totals are the same either way."},
    "2025rs-s-196": {"note": SREC + "lists Senator Hickman among those voting yes, but gives the count as 17 yes and 15 no, which "
                             "matches the Legislature’s roll call record shown here (Senator Hickman voting no)."},
    "2025rs-s-201": {"note": SREC + "lists Senator Bennett among those voting no, but gives the count as 19 yes and 13 no, which "
                             "matches the Legislature’s roll call record shown here (Senator Bennett voting yes)."},
}


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(str(s or "")).replace("\xa0", " ")).strip()


def ap(iso: str) -> str:
    """'2026-06-02' -> 'June 2, 2026'"""
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def leg_year(leg: int) -> int:
    """The first full year of a Legislature: 132 -> 2025."""
    return 2 * leg + 1761


def leg_of_year(year: int) -> int:
    """2025 and 2026 -> 132 (the Legislature that sits in those years); 2027 -> 133."""
    return (year - 1761) // 2


def leg_start(leg: int) -> str:
    """A Legislature convenes the first Wednesday of December of an even year: Dec. 4, 2024 (132nd); Dec. 2, 2026 (133rd)."""
    d = dt.date(leg_year(leg) - 1, 12, 1)
    return (d + dt.timedelta(days=(2 - d.weekday()) % 7)).isoformat()


def leg_end(leg: int) -> str:
    return (dt.date.fromisoformat(leg_start(leg + 1)) - dt.timedelta(days=1)).isoformat()


def current_leg(today: dt.date) -> int:
    leg = FIRST_LEG
    while today.isoformat() >= leg_start(leg + 1) and leg < FIRST_LEG + 50:
        leg += 1
    return leg


def session_of(leg: int) -> str:
    return f"{leg_year(leg)}rs"


def leg_of_session(session: str) -> int:
    return leg_of_year(int(session[:4]))


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def parse_bill(text: str):
    """'LD 209', 'L.D. 209', 'LD209', 'HP 130', 'H.P. 130', 'SP 5', 'HO 8', 'HR 1' -> 'LD209', 'HP130', 'SP5', 'HO8', 'HR1'."""
    t = re.sub(r"[.\s]", "", squeeze(text).upper())
    m = re.fullmatch(r"(LD|HP|SP|HO|SO|HC|SC|HR|SR|IB)0*(\d{1,4})", t)
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    """'LD209' -> 'LD 209', as the Legislature writes it."""
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key or ""


def year_of(session: str) -> int:
    return int(session[:4])


def session_key(session: str) -> str:
    return session[:4]


SESSION_HINT = "a year like 2027 (either year of a Legislature: 2025 and 2026 are the 132nd)"
BILL_EXAMPLES = "LD 210, HP 130, SP 5, HO 8, HR 1"


def vote_session(year: str) -> str | None:
    """For a single roll call in highlights.yml ("House 2026 #600"): roll calls are numbered through both years of a
    Legislature, so 2026 -> '2025rs' (the 132nd)."""
    return highlight_session(year, dt.date.today())


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year of the 132nd Legislature) -> '2025rs'."""
    v = str(value or "").strip().lower()
    if not v:
        return session_of(current_leg(added))
    m = re.fullmatch(r"(\d{4})(rs)?", v)
    return session_of(leg_of_year(int(m.group(1)))) if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = -99.0
        self.failures = 0
        self.dir = data / "states" / "me"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Maine): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        """One page, file or answer, a second after the last one. Consecutive failures are counted, so a site that is down is
        left alone for the rest of the run."""
        if self.failures >= MAX_FAILURES:
            raise FetchError("legislature.maine.gov did not answer earlier in this run")
        wait = self.last + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            out = fetch(url, timeout=120, tries=3, binary=binary)
            self.failures = 0
            return out
        except FetchError as e:
            if not re.search(r"HTTP 4\d\d", str(e)):        # a page that is missing or a question it refused is not an outage
                self.failures += 1
            raise
        finally:
            self.last = time.monotonic()

    def data(self, entity: str, flt: str = "", **extra):
        """The Bill Tracker's data service: OData-style queries ($filter, $orderby, $expand)."""
        q = {"$filter": flt} if flt else {}
        q.update({f"${k}": v for k, v in extra.items()})
        url = f"{DATA}/{entity}" + ("?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote) if q else "")
        out = json.loads(self.get(url))
        if not isinstance(out, list):
            raise ValueError(f"the data service answered {str(out)[:120]}")
        return out

    def out_of_time(self) -> bool:
        return time.monotonic() - self.started > BUDGET_MINUTES * 60 or self.failures >= MAX_FAILURES


def day(stamp) -> str:
    return str(stamp or "")[:10]


# ---------------------------------------------------------------- roll calls

def is_nomination(motion: str) -> bool:
    """The Senate's votes on the governor's nominees ("CONFIRMATION BE OVERRIDDEN"), which are not listed."""
    return "CONFIRMATION" in (motion or "").upper()


def update_rollcalls(run: Run, leg: int, sid: int, again: set | None = None) -> dict:
    """Each roll call of a Legislature, with every member's vote. The list is read on each run; a roll call's member votes
    are read when it first appears, again if its totals change, and on every run while it is held back ("again": chamber and
    number) or less than two weeks old (a correction that leaves the totals alone)."""
    path = run.dir / "rollcalls" / f"{session_of(leg)}.json"
    doc = read_json(path, {}) or {}
    rcs = doc.get("rc", {})
    try:
        listed = run.data("Rollcall", f"SessionID eq {sid}", orderby="RollcallID")
    except (FetchError, ValueError) as e:
        run.problem(f"the list of the {ordinal(leg)} Legislature's roll calls could not be read ({e}); kept the saved votes")
        return rcs
    fresh = {}
    recent = (run.today - dt.timedelta(days=14)).isoformat()
    for r in listed:
        ch = {"H": "h", "S": "s"}.get(r.get("Chamber"))
        if not ch or not r.get("SerialNumber"):
            continue
        key = str(r["RollcallID"])
        rec = {"id": r["RollcallID"], "ch": ch, "n": int(r["SerialNumber"]), "date": day(r.get("RollcallDateTime")),
               "item": r.get("LegislativeItemID"), "motion": squeeze(r.get("MotionText")), "action": squeeze(r.get("ActionText")),
               "out": squeeze(r.get("Outcome")).upper(), "Y": r.get("Yeas") or 0, "N": r.get("Nays") or 0,
               "E": r.get("Excused") or 0, "X": r.get("NotVoting") or 0, "req": r.get("MajorityRequired")}
        old = rcs.get(key)
        if old and all(old.get(k) == rec[k] for k in ("Y", "N", "E", "X")) and old.get("v"):
            rec["v"] = old["v"]
            if rec["date"] >= recent or (ch, rec["n"]) in (again or set()):
                rec["v_old"] = rec.pop("v")       # read again; kept if the reading fails
        fresh[key] = rec
    gone = [k for k in rcs if k not in fresh]
    if gone and (len(gone) > 5 or len(fresh) < len(rcs) * 0.95):
        run.problem(f"the data service now lists {len(fresh)} roll calls of the {ordinal(leg)} Legislature, {len(gone)} fewer than "
                    "before; kept the saved votes until this is checked")
        return rcs
    for k in gone:
        print(f"  the data service no longer lists roll call {rcs[k]['ch'].upper()} {rcs[k]['n']} ({rcs[k]['date']}); taken off", flush=True)
    want = sorted(int(k) for k, r in fresh.items() if "v" not in r and not is_nomination(r["motion"]))
    chunks, cur = [], []
    for i in want:
        if cur and (i - cur[0] >= CHUNK):
            chunks.append(cur)
            cur = []
        cur.append(i)
    if cur:
        chunks.append(cur)
    left = 0
    for c in chunks:
        if run.out_of_time():
            left += len(c)
            continue
        try:
            rows = run.data("RollcallDetail", f"RollcallID ge {c[0]} and RollcallID le {c[-1]}")
        except (FetchError, ValueError) as e:
            print(f"  member votes for {len(c)} roll calls could not be read ({e}); tried again on the next run", flush=True)
            left += len(c)
            continue
        got: dict[str, dict] = {}
        for x in rows:
            got.setdefault(str(x.get("RollcallID")), {})[squeeze(x.get("MemberCode"))] = squeeze(x.get("Vote")).upper()
        for i in c:
            if str(i) in got:
                fresh[str(i)]["v"] = got[str(i)]
                fresh[str(i)].pop("v_old", None)
            elif "v_old" not in fresh[str(i)]:
                left += 1
    for r in fresh.values():
        if "v_old" in r:
            r["v"] = r.pop("v_old")             # not read again this time: the saved votes stay
    if left:
        print(f"  {left} roll calls of the {ordinal(leg)} Legislature still need their member votes; read on the next run", flush=True)
    write_json(path, {"leg": leg, "sid": sid, "checked": run.today.isoformat(), "rc": fresh})
    print(f"Maine {ordinal(leg)} Legislature: {sum(r['ch'] == 'h' for r in fresh.values())} House and "
          f"{sum(r['ch'] == 's' for r in fresh.values())} Senate roll calls", flush=True)
    return fresh


# ---------------------------------------------------------------- members

def member_id(ch: str, name: str) -> str:
    return f"{ch}-" + re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")


SUFFIX = re.compile(r",?\s+(?:Jr|Sr|II|III|IV)\.?$", re.I)


def words_of(name: str) -> list[str]:
    """'Harold "Trey" L. Stewart, III' -> ['harold', 'trey', 'l', 'stewart']"""
    return [w for w in re.split(r"[^a-z]+", fold(SUFFIX.sub("", squeeze(name).replace('"', " ")))) if w]


def same_last(full: str, last: str) -> bool:
    """Does the full name end with this surname? 'Rachel Talbot Ross' and 'Talbot Ross' do."""
    a, b = words_of(full), words_of(last)
    return bool(b) and a[-len(b):] == b


def people(run: Run, meta: dict) -> dict:
    """The data service's list of everyone who has served, by member code: read once a week, or when a roll call names a
    code not seen before. Saved, so a day the data service is down still knows the names."""
    path = run.dir / "people.json"
    doc = read_json(path, {}) or {}
    week = (run.today - dt.timedelta(days=6)).isoformat()
    need = meta.pop("people_stale", False) or (doc.get("checked") or "") < week or not doc.get("people")
    if need:
        try:
            rows = run.data("Member")
            doc = {"checked": run.today.isoformat(), "people": {
                squeeze(r["MemberCode"]): {"ch": {"H": "h", "S": "s"}.get(r.get("Chamber"), ""), "first": squeeze(r.get("FirstName")),
                                           "middle": squeeze(r.get("MiddleName")), "last": squeeze(r.get("LastName")),
                                           "suffix": squeeze(r.get("JrSr")), "town": squeeze(r.get("DistrictName")),
                                           "party": squeeze(r.get("Party"))}
                for r in rows if r.get("MemberCode")}}
            write_json(path, doc)
        except (FetchError, ValueError) as e:
            print(f"  the data service's member list could not be read ({e}); kept the saved one", flush=True)
    return doc.get("people", {})


def in_order(name: str) -> str:
    """'Theriault, Austin L.' -> 'Austin Theriault'; 'Landry, H. S. Jr.' -> 'H. Landry'. Since December 2026 the House's list
    gives the surname first, with middle initials; the page shows first name and surname, as the list did before."""
    last, comma, given = (x.strip() for x in name.partition(","))
    words = SUFFIX.sub("", " " + given).split()
    if not comma or not words:          # 'Austin Theriault', or only a suffix after the comma: 'Harold Stewart, III'
        return name
    return " ".join([words[0]] + [w for w in words[1:] if not re.fullmatch(r"(?:[A-Z]\.)+|[A-Z]", w)] + [last])


def house_roster(run: Run, leg: int) -> list[dict]:
    """The House's member list by district for a Legislature (the members serving now, or at the end of a past one)."""
    page = run.get(f"{HOUSE}/MemberProfiles/List?sort=district&Legislature={leg}")
    body = page[page.find("<tbody"):]
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
        cells = re.findall(r"<td([^>]*)>(.*?)</td>", row, re.S)
        if len(cells) < 6:
            continue
        name_cell = cells[1]
        sortname = re.search(r'data-order="([^"]*)"', name_cell[0])
        link = re.search(r'href="(/house/MemberProfiles/Details/\d+)"[^>]*>(.*?)</a>', name_cell[1], re.S)
        d = squeeze(re.sub(r"<[^>]+>", " ", cells[3][1]))
        if not link or not re.fullmatch(r"\d{1,3}", d):
            continue            # the tribal representatives have no district (and do not vote on roll calls)
        img = re.search(r'<img[^>]+src="([^"]+)"', cells[0][1])
        mail = re.search(r'href="mailto:([^"]+)"', cells[5][1])
        badge = re.search(r'<span class="badge[^"]*">\s*([^<]+?)\s*</span>', name_cell[1])     # "Deceased", "Resigned"
        comm = [squeeze(c) for c in re.sub(r"<[^>]+>", "", cells[6][1].replace("<br>", "\n")).split("\n")] if len(cells) > 6 else []
        out.append({"name": in_order(squeeze(re.sub(r"<[^>]+>", "", link.group(2)))), "sort": squeeze(sortname.group(1)) if sortname else "",
                    "party": squeeze(re.sub(r"<[^>]+>", " ", cells[2][1])), "d": str(int(d)),
                    "town": squeeze(re.sub(r"<[^>]+>", " ", cells[4][1])),
                    "email": urllib.parse.unquote(mail.group(1)).strip() if mail else "",
                    "committees": [c for c in comm if c and c.lower() not in ("none", "n/a")], "url": SITE + "/house" + link.group(1).removeprefix("/house"),
                    "left": squeeze(badge.group(1)) if badge else "",
                    "photo": SITE + img.group(1) if img and "NoPhoto" not in img.group(1) else ""})
    if len(out) < SEATS["h"] * 0.8:
        raise ValueError(f"the House list for the {ordinal(leg)} Legislature names only {len(out)} representatives")
    return out


def house_now(run: Run) -> dict:
    """Phone and leadership post of the representatives serving now, by email address and by name."""
    import csv
    rows = list(csv.DictReader(io.StringIO(run.get(f"{HOUSE}/Home/ExportActiveMembers?format=csv"))))
    return {fold(r.get("Name", "")): r for r in rows}


def left_date(run: Run, url: str, leg: int) -> str:
    """The day a representative resigned or died, from their House member page ("Resigned: Nov 16, 2026")."""
    try:
        page = run.get(f"{url}?Legislature={leg}")
    except FetchError as e:
        print(f"  the House member page {url} could not be read ({e}); tried again on the next run", flush=True)
        return ""
    m = re.search(r"(?:Resigned|Deceased)\s*:\s*([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2}),\s+(\d{4})", squeeze(re.sub(r"<[^>]+>", " ", page)))
    if not m:
        return ""
    try:
        return dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%b %d %Y").date().isoformat()
    except ValueError:
        return ""


COUNTIES = {"Androscoggin", "Aroostook", "Cumberland", "Franklin", "Hancock", "Kennebec", "Knox", "Lincoln", "Oxford", "Penobscot",
            "Piscataquis", "Sagadahoc", "Somerset", "Waldo", "Washington", "York"}


def senate_roster(run: Run) -> list[dict]:
    """The Senate's district listing: district -> senator, party and county (the senators serving now)."""
    page = run.get(f"{SITE}/senate/district-listing/9526").replace("&nbsp;", " ").replace("\xa0", " ")
    out = []
    for m in re.finditer(r"District\s+(\d{1,2})\s*<a[^>]*>\(Map\)</a>\s*-\s*(.*?)</p>", page, re.S):
        d, rest = int(m.group(1)), m.group(2)
        link = re.search(r'<a href="(/[Dd]istrict\d+)"[^>]*>\s*Senator\s+(.*?)</a>\s*(?:&nbsp;|\s)*\(([A-Z])\s*-\s*([^)]+)\)', rest, re.S)
        if not link:
            continue            # "Vacant Seat"
        name = re.sub(r"\.(?=[A-Z][a-z])", ". ", squeeze(re.sub(r"<[^>]+>", "", link.group(2))))      # "Rick G.Mason"
        county = squeeze(re.sub(r"<[^>]*>?", " ", link.group(4))).title()      # "Hancock<a href=...>" on one line of the listing
        out.append({"d": str(d), "name": name, "party": link.group(3),
                    "county": county if county in COUNTIES else "", "url": SITE + link.group(1)})
    if len(out) < SEATS["s"] * 0.8:
        raise ValueError(f"the Senate's district listing names only {len(out)} senators")
    return out


def senate_page(run: Run, url: str) -> dict:
    """A senator's district page: phone, email and portrait."""
    page = run.get(url)
    img = re.search(r'<img[^>]+src="(/uploads/visual_edit/[^"]+\.(?:jpe?g|png))"', page, re.I)
    # The senator's own block ("Mailing Address: ... State House: (207) 287-1515 Email: Craig.Hickman@legislature.maine.gov");
    # the page's header and footer also carry the webmasters' addresses and the Legislature's general numbers.
    text = squeeze(re.sub(r"<[^>]+>", " ", page).replace("&nbsp;", " "))
    own = text[text.find("Mailing Address"):] if "Mailing Address" in text else ""
    phone = re.search(r"State House\s*:\s*(\(\d{3}\)\s*\d{3}-\d{4})", own)
    mail = re.search(r"E-?mail\s*:\s*([A-Za-z0-9._%+-]+@legislature\.maine\.gov)", own, re.I)
    email = mail.group(1) if mail else ""
    if not email:
        email = next((m for m in re.findall(r'mailto:(?:%20|\s)*([A-Za-z0-9._%+-]+@legislature\.maine\.gov)', page, re.I)
                      if not m.lower().startswith("webmaster")), "")
    email = re.sub(r"@.*", "@legislature.maine.gov", email) if email else ""
    return {"photo": SITE + img.group(1) if img else "", "phone": phone.group(1) if phone else "", "email": email}


def fuller(name: str, p: dict) -> str:
    """'H. Landry' -> 'H. Scott Landry': a member the House lists by first initial goes by their middle name (data service)."""
    words = name.split()
    mid = (p or {}).get("middle", "")
    if len(words) >= 2 and re.fullmatch(r"[A-Z]\.", words[0]) and len(mid) > 2 and not mid.endswith(".") and mid not in words:
        return " ".join([words[0], mid] + words[1:])
    return name


def match(row_name: str, sort_name: str, town: str, ch: str, pool: dict, people_: dict) -> str | None:
    """The data service's member code for a name on a member list: same chamber and surname, then the same town (the data
    service's "district name" is the member's town, or a senator's county), then the same first initial."""
    last = sort_name.split(",")[0] if sort_name else ""
    cands = [c for c in pool if people_.get(c, {}).get("ch") == ch
             and (same_last(row_name, people_[c]["last"]) or (last and words_of(last) == words_of(people_[c]["last"])))]
    if len(cands) > 1 and town:
        t = [c for c in cands if fold(people_[c]["town"]) == fold(town)]
        cands = t or cands
    if len(cands) > 1:
        first = (words_of(row_name) or [""])[0][:1]
        cands = [c for c in cands if fold(people_[c]["first"])[:1] == first] or cands
    # the given names must agree too, so a new member listed before the data service has them is not tied to someone else
    # with the same surname (Madison Cook and Mallory Cook)
    return cands[0] if len(cands) == 1 and given_agree(row_name, people_[cands[0]]) else None


def given_agree(row_name: str, p: dict) -> bool:
    """'Rick G. Mason' and Richard G. Mason agree (an initial of each); 'Mike Tipping' and Michael agree (a shortened name);
    'Madison Cook' and Mallory Cook do not."""
    lw = words_of(p.get("last", ""))
    given = words_of(row_name)[:-len(lw)] if lw else words_of(row_name)[:-1]
    known = words_of(f"{p.get('first', '')} {p.get('middle', '')}")
    if not given or not known:
        return True
    full, kfull = {w for w in given if len(w) > 1}, {w for w in known if len(w) > 1}
    if full & kfull or any(a.startswith(b) or b.startswith(a) for a in full for b in kfull if min(len(a), len(b)) > 2):
        return True
    initials, kin = {w for w in given if len(w) == 1}, {w[0] for w in known}
    return bool(initials) and initials <= kin and given[0][0] in kin


def update_members(run: Run, meta: dict, rcs: dict) -> dict:
    """Everyone who has served since December 2024, from the member lists, with the dates in CHANGES."""
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    now = current_leg(run.today)
    today, week = run.today.isoformat(), (run.today - dt.timedelta(days=6)).isoformat()
    ppl = people(run, meta)
    seen = {leg: {(r["ch"], c) for r in rc.values() for c in (r.get("v") or {})} for leg, rc in rcs.items()}
    if any(c not in ppl for leg in seen for _, c in seen[leg]) and not meta.get("people_retry") == today:
        meta["people_stale"], meta["people_retry"] = True, today
        ppl = people(run, meta)
    rosters = meta.setdefault("rosters", {})
    left_on = meta.setdefault("left_on", {})          # House member page -> the day they resigned or died
    roster_seen = meta.setdefault("roster_seen", {})  # Legislature -> member id -> the first day the member lists named them
    joined = meta.setdefault("joined", {})            # "133:s-pat-newcomer" -> first listed, for members who arrived mid-term
    placed_now = {(m["ch"], m.get("code")) for m in members.values() if now in m.get("legs", [])}
    unknown_now = {(ch, c) for ch, c in seen.get(now, set()) if (ch, c) not in placed_now}
    listed_now: dict[str, set] = {"h": set(), "s": set()}
    have_now = False
    ends: dict[tuple, str] = {}
    by_code = {(m["ch"], m.get("code")): m for m in members.values() if m.get("code")}

    def record(ch: str, name: str, code: str | None, url: str = "") -> dict:
        m = by_code.get((ch, code)) if code else None
        if not m and "/MemberProfiles/Details/" in url:
            # the same House member page is the same person, however the list writes the name
            same = [x for x in members.values() if x["ch"] == ch and x.get("url") == url and (not code or not x.get("code"))]
            m = same[0] if len(same) == 1 else None
        if not m:
            # a name the data service could not be matched to: the one member of the chamber with that name, if there is one
            same = [x for x in members.values() if x["ch"] == ch and words_of(x["name"]) == words_of(name)
                    and (not code or not x.get("code"))]
            m = same[0] if len(same) == 1 else None
        if not m:
            mid = member_id(ch, name)
            while mid in members and members[mid].get("code") != code:
                mid += "-2"
            m = members.setdefault(mid, {"id": mid, "ch": ch, "first_seen": today})
        if code:
            m["code"] = code
            by_code[(ch, code)] = m
        return m

    # CHANGES entries with a date outside their Legislature are reported and left out (a missing "leg", most likely)
    changes = []
    for c in CHANGES:
        lg = c.get("leg", 132)
        bad = [k for k in ("from", "to") if c.get(k) and not leg_start(lg) <= c[k] <= leg_end(lg)]
        if bad:
            run.problem(f"CHANGES gives member code {c['code']} a {bad[0]} date ({c[bad[0]]}) outside the {ordinal(lg)} Legislature "
                        f"({leg_start(lg)} to {leg_end(lg)}), so it is not used; give the entry the right \"leg\" (the Legislature number)")
        else:
            changes.append(c)

    def change_of(code, leg):
        return next((c for c in changes if code and c["code"] == code and c.get("leg", 132) == leg), {})

    def leg_note(leg):
        return "" if leg == 132 else f", with \"leg\": {leg}"

    # Who held each seat, Legislature by Legislature.
    unmatched = []
    seats: dict[tuple, list] = {}                    # (Legislature, chamber, district) -> [(member, left?)]
    for leg in range(FIRST_LEG, now + 1):
        key = str(leg)
        # the current lists: once a week, and on any day a roll call names a member they do not have yet
        due = leg == now and ((rosters.get(key, {}).get("checked") or "") < week
                              or unknown_now and rosters.get(key, {}).get("checked") != today) or key not in rosters
        if due:
            try:
                h = house_roster(run, leg)
                s = senate_roster(run) if leg == now else [{"d": str(d), "name": n, "party": "", "county": "", "town": t, "url": ""}
                                                         for d, (n, t) in SENATE_132.items()] if leg == 132 else None
                if s is None:
                    raise ValueError(f"no Senate list for the {ordinal(leg)} Legislature")
                rosters[key] = {"checked": today, "h": h, "s": s}
            except (FetchError, ValueError) as e:
                if key in rosters:
                    print(f"  the {ordinal(leg)} Legislature's member lists could not be read ({e}); kept the saved ones", flush=True)
                else:
                    run.problem(f"the {ordinal(leg)} Legislature's member lists could not be read ({e})")
                    continue
        r = rosters[key]
        for ch in "hs":
            everyone = {c for c, p in ppl.items() if p["ch"] == ch}
            pool = {c for (c2, c) in seen.get(leg, set()) if c2 == ch} or everyone
            for row in r[ch]:
                where = row.get("town") or row.get("county", "")
                # those who voted in this Legislature first; then anyone in the chamber (a member who arrived after its last vote)
                code = match(row["name"], row.get("sort", ""), where, ch, pool, ppl) or match(row["name"], row.get("sort", ""), where, ch, everyone, ppl)
                if not code and seen.get(leg) and any(c2 == ch for c2, _ in seen[leg]) and leg < now:
                    unmatched.append(f"{row['name']} ({CODE[ch]} District {row['d']}, {ordinal(leg)})")
                row = dict(row, name=fuller(row["name"], ppl.get(code or "", {})))
                m = record(ch, row["name"], code, row.get("url", ""))
                seats.setdefault((leg, ch, row["d"]), []).append((m, bool(row.get("left"))))
                m.setdefault("dist", {})[key] = row["d"]
                m["legs"] = sorted(set(m.get("legs", [])) | {leg})
                p = ppl.get(code or "", {})
                if row.get("left") and not change_of(code, leg).get("to"):
                    day_ = left_on.get(row["url"]) or left_date(run, row["url"], leg)
                    if day_:
                        left_on[row["url"]] = ends[(m["id"], leg)] = day_
                    else:
                        run.problem(f"the House list marks {row['name']} (District {row['d']}, {ordinal(leg)} Legislature) as "
                                    f"{row['left'].lower()}, and the member page gives no date; add the last day of service to "
                                    f"CHANGES in pipeline/state_me.py{leg_note(leg)}")
                if leg == now and not row.get("left"):
                    listed_now[ch].add(m["id"])
                    m.update({"name": row["name"], "party": PARTY.get(row["party"], row["party"]), "url": row.get("url", ""),
                              "committees": row.get("committees", []), "town": row.get("town", ""), "county": row.get("county", "")})
                    if ch == "h":       # the Senate's list has neither; senators' come from their district pages
                        m.update({"email": row.get("email", ""), "photo_src": row.get("photo", "")})
                elif not m.get("name") or now not in m.get("legs", []):
                    # the House list's name ("Kathy Javner"); for the 132nd Senate, the data service's (the certificate's is in full)
                    nm = row["name"] if ch == "h" or not p else " ".join(x for x in (p.get("first"), p.get("last")) if x)
                    m.update({"name": nm or row["name"], "party": PARTY.get(row["party"] or p.get("party", ""), row["party"] or p.get("party", "")),
                              "town": p.get("town", "") if ch == "h" else row.get("town", "")})
        if leg == now:
            have_now = True
            for ch in "hs":
                roster_check.listed(run, ch, [(row["d"], row["name"]) for row in r[ch] if not row.get("left")])
            got = roster_seen.setdefault(key, {})
            first_look = not got
            for mid in sorted(listed_now["h"] | listed_now["s"]):
                if mid not in got:
                    got[mid] = today
                    if not first_look:
                        joined[f"{key}:{mid}"] = today      # on the lists now, not on them when this Legislature was first read
    # Seat changes during a Legislature.
    for c in changes:
        leg = c.get("leg", 132)
        p = ppl.get(c["code"], {})
        ch = c.get("ch") or p.get("ch")
        if not ch:
            run.problem(f"CHANGES names member code {c['code']}, which the data service does not list")
            continue
        m = record(ch, " ".join(x for x in (p.get("first"), p.get("last")) if x) or c["code"], c["code"])
        if c.get("d"):
            m.setdefault("dist", {})[str(leg)] = str(c["d"])
            m["legs"] = sorted(set(m.get("legs", [])) | {leg})
        if not m.get("name"):
            m["name"] = " ".join(x for x in (p.get("first"), p.get("last")) if x)
        if not m.get("party"):
            m["party"] = PARTY.get(p.get("party", ""), p.get("party", ""))
    change = {(c["code"], c.get("leg", 132)): c for c in changes}
    # A seat whose holder left during a past Legislature: the member who followed needs their first day in CHANGES.
    for (leg, ch, d), held_by in sorted(seats.items()):
        if leg < now and any(gone for _, gone in held_by):
            for m, gone in held_by:
                if not gone and not change.get((m.get("code"), leg), {}).get("from"):
                    run.problem(f"{m.get('name')} followed a member who left {CODE[ch]} District {d} during the {ordinal(leg)} "
                                f"Legislature; add the day they took office to CHANGES in pipeline/state_me.py{leg_note(leg)}")
    # The Legislature serving now. A member who arrived mid-term (on the lists after they were first read, or in a seat whose
    # holder left) counts from the first list or roll call that names them, never before the day after the last holder left,
    # until CHANGES gives the day they took office; so the votes before they arrived stay on the page.
    first_vote: dict[tuple, str] = {}
    for r in (rcs.get(now) or {}).values():
        for c in r.get("v") or {}:
            if r["date"] < first_vote.get((r["ch"], c), "9999"):
                first_vote[(r["ch"], c)] = r["date"]
    provisional: dict[str, str] = {}
    for (leg, ch, d), held_by in sorted(seats.items()):
        if leg != now:
            continue
        gone_by = [ends.get((x["id"], leg)) for x, gone in held_by if gone]
        for m, gone in held_by:
            arrived = joined.get(f"{leg}:{m['id']}")
            if gone or not (arrived or gone_by) or change.get((m.get("code"), leg), {}).get("from"):
                continue
            lower = max([leg_start(leg)] + [(dt.date.fromisoformat(e) + dt.timedelta(days=1)).isoformat() for e in gone_by if e])
            upper = min([x for x in (arrived, first_vote.get((ch, m.get("code")))) if x], default="")
            provisional[m["id"]] = max(lower, upper)
            run.problem(f"{m.get('name')} took a seat in the {CODE[ch]} (District {d}) during the {ordinal(leg)} Legislature; until "
                        f"the day they took office is added to CHANGES in pipeline/state_me.py{leg_note(leg)}, the page counts them "
                        f"from {ap(provisional[m['id']])}, the first member list or roll call that names them")
    # A member of the Legislature serving now who is no longer on its member list, with no last day known.
    if have_now:
        for m in members.values():
            if (now in m.get("legs", []) and m["id"] in roster_seen.get(str(now), {}) and m["id"] not in listed_now[m["ch"]]
                    and not change.get((m.get("code"), now), {}).get("to") and (m["id"], now) not in ends):
                run.problem(f"{m.get('name')} ({CODE[m['ch']]} District {(m.get('dist') or {}).get(str(now), '?')}) is no longer on the "
                            f"{CODE[m['ch']]}'s member list; add their last day of service to CHANGES in pipeline/state_me.py"
                            f"{leg_note(now)}. Until then, votes that do not list them are held back")
    # Codes that cast votes in a past Legislature but hold no seat here: a seat change missing from CHANGES.
    placed = {(m["ch"], m.get("code"), leg) for m in members.values() for leg in m.get("legs", [])}
    for leg, codes in seen.items():
        lost = sorted(f"{' '.join(x for x in (ppl.get(c, {}).get('first'), ppl.get(c, {}).get('last')) if x) or c} ({c}, {CODE[ch]})"
                      for ch, c in codes if (ch, c, leg) not in placed)
        if lost:
            run.problem(f"{len(lost)} members voted in the {ordinal(leg)} Legislature but are on no member list here: "
                        f"{', '.join(lost)}; add each to CHANGES in pipeline/state_me.py with their district and dates{leg_note(leg)}")
    if unmatched:
        print(f"  names on the member lists not found in the data service: {', '.join(unmatched)}", flush=True)
    # Service dates: each Legislature's full term, cut short or started late by CHANGES.
    for m in members.values():
        terms = []
        for leg in sorted(m.get("legs", [])):
            c = change.get((m.get("code"), leg), {})
            start = c.get("from") or (provisional.get(m["id"]) if leg == now else None) or leg_start(leg)
            end = c.get("to") or ends.get((m["id"], leg)) or (leg_end(leg) if leg < now else None)
            d = m["dist"][str(leg)]
            if terms and terms[-1]["d"] == d and terms[-1]["to"] and (dt.date.fromisoformat(terms[-1]["to"]) + dt.timedelta(days=1)).isoformat() == start:
                terms[-1]["to"] = end
            else:
                terms.append({"d": d, "from": start, "to": end})
        m["terms"] = terms
        last = terms[-1] if terms else None
        m["current"] = bool(last and last["to"] is None)
        m["d"] = last["d"] if last else m.get("d", "")
        m["since"] = next((t["from"] for t in reversed(terms) if t["d"] == m["d"]), "") if terms else ""
        m["since_exact"] = bool(m["since"]) and any(c.get("from") == m["since"] and c.get("shown", True)
                                                for c in change.values() if c["code"] == m.get("code"))
        words = SUFFIX.sub("", m.get("name", "")).split()
        m["last"] = (ppl.get(m.get("code") or "", {}).get("last") or (words[-1] if words else m.get("name", ""))).strip()
        if m["current"]:
            m.pop("left", None)
        else:
            m["left"] = last["to"] if last else ""
            m["role"], m["leader"] = "", None
    # Leadership posts and phones of the members serving now.
    if any(m["current"] for m in members.values()) and (meta.get("posts_checked") or "") < week:
        try:
            rows = house_now(run)
            posts = {squeeze(r.get("Position")) for r in rows.values()}
            # Leadership posts are shown once the list names both parties' floor leaders (until then it may name only one side's).
            both = {"Majority Leader", "Minority Leader"} <= posts
            for m in members.values():
                if m["ch"] == "h" and m["current"]:
                    r = rows.get(fold(m["name"])) or next((x for x in rows.values() if fold(x.get("Email", "")) == fold(m.get("email", ""))), {})
                    pos = squeeze(r.get("Position"))
                    m["role"] = "" if pos in ("", "Ex Officio") or not both else pos
                    ph = re.sub(r"\D", "", r.get("Phone") or "")
                    m["phone"] = f"({ph[:3]}) {ph[3:6]}-{ph[6:]}" if len(ph) == 10 else ""
            meta["posts_checked"] = today
        except (FetchError, ValueError, KeyError) as e:
            print(f"  the House's list of members serving now could not be read ({e}); checked on the next run", flush=True)
    for ch in "hs":
        cur = [m for m in members.values() if m["ch"] == ch and m["current"]]
        twice = sorted({m["d"] for m in cur if sum(x["d"] == m["d"] for x in cur) > 1}, key=int)
        if twice:
            run.problem(f"two {CODE[ch]} members are listed as serving now for district {', '.join(twice)}; add the seat change to "
                        f"CHANGES in pipeline/state_me.py{leg_note(now)}")
    save_members(run, members)
    cur = [m for m in members.values() if m["current"]]
    print(f"Maine members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former", flush=True)
    return members


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("since", ""), m["id"]))},
               pretty=True)


def update_details(run: Run, members: dict) -> None:
    """Senators' phone, email and portrait (from their district pages, read once a month) and every current member's
    portrait (saved again when its address changes)."""
    month = (run.today - dt.timedelta(days=30)).isoformat()
    for m in sorted(members.values(), key=lambda m: m["id"]):
        if not m.get("current") or run.out_of_time():
            continue
        try:
            if m["ch"] == "s" and m.get("url") and (m.get("page_checked") or "") < month:
                got = senate_page(run, m["url"])
                m["photo_src"] = got.pop("photo") or m.get("photo_src", "")
                m.update({k: v for k, v in got.items() if v})
                m["page_checked"] = run.today.isoformat()
            src = m.get("photo_src", "")
            if src and (m.get("photo_saved") != src or not (run.dir / "photos" / f"{m['id']}.jpg").exists()):
                if save_photo(run, m, src):
                    m["photo_saved"] = src
        except (FetchError, ValueError) as e:
            print(f"  details for {m['name']} could not be read ({e}); tried again on the next run", flush=True)


def save_photo(run: Run, m: dict, url: str) -> bool:
    """The official portrait, cropped to the page's size. False if it could not be read (tried again on the next run)."""
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    if run.args.skip_photos:
        return False
    try:
        raw = run.get(url, binary=True)
        img = ImageOps.fit(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.25))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
        return True
    except Exception as e:      # a missing portrait never stops the update
        print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
        return False


def serving(members: dict, ch: str, date: str) -> list[dict]:
    return [m for m in members.values() if m["ch"] == ch and any(t["from"] <= date <= (t["to"] or "9999") for t in m.get("terms") or [])]


def district_on(m: dict, date: str) -> str:
    return next(t["d"] for t in m["terms"] if t["from"] <= date <= (t["to"] or "9999"))


# ---------------------------------------------------------------- bills

BILLS_VERSION = 1


def bill_key(item: dict) -> str:
    if (item.get("LDNum") or 0) > 0:
        return f"LD{item['LDNum']}"
    return f"{squeeze(item.get('PaperType'))}{item.get('PaperNum') or ''}"


def update_bills(run: Run, leg: int, rcs: dict) -> dict:
    """Each bill or order a listed roll call is on: its number, title, amendments and final action. Read when a new roll call
    on it appears, and about once a week until it is law or dead."""
    session = session_of(leg)
    path = run.dir / "bills" / f"{session}.json"
    old = read_json(path, {}) or {}
    items = old.get("items", {})
    week = (run.today - dt.timedelta(days=7)).isoformat()
    want: dict[str, set] = {}
    for r in rcs.values():
        if r.get("item") and not is_nomination(r["motion"]):
            want.setdefault(str(r["item"]), set()).add(str(r["id"]))
    new = [i for i in want if i not in items or items[i].get("v") != BILLS_VERSION or set(items[i].get("rcs", [])) != want[i]]
    weekly = sorted((i for i in want if i not in new and not items[i].get("final") and (items[i].get("checked") or "") < week),
                    key=lambda i: items[i].get("checked") or "")[:WEEKLY_PER_RUN]
    todo = sorted(int(i) for i in new + weekly)
    parts, cur = [], []
    for i in todo:                  # bills close together are read in one request (a range of item numbers)
        if cur and i - cur[0] >= ITEM_SPAN:
            parts.append(cur)
            cur = []
        cur.append(i)
    if cur:
        parts.append(cur)
    left = 0
    for part in parts:
        if run.out_of_time():
            left += len(part)
            continue
        try:
            rows = run.data("LegislativeItem", f"LegislativeItemID ge {part[0]} and LegislativeItemID le {part[-1]}", expand="Amendments")
        except (FetchError, ValueError) as e:
            print(f"  {len(part)} bills could not be read ({e}); tried again on the next run", flush=True)
            left += len(part)
            continue
        wanted = {str(i) for i in part}
        for x in rows:
            i = str(x.get("LegislativeItemID"))
            if i not in wanted:
                continue
            amds = {}
            for a in x.get("Amendments") or []:
                fn = squeeze(a.get("FilingNumber"))
                if fn:
                    amds[fn] = {"type": squeeze(a.get("AmendmentType")), "letter": squeeze(a.get("AmendmentLetter")),
                                "sponsor": squeeze(a.get("SponsorCode")), "title": squeeze(a.get("NewTitle")),
                                "h": a.get("HouseAction"), "s": a.get("SenateAction")}
            items[i] = {"key": bill_key(x), "title": squeeze(x.get("OriginalTitle")).rstrip("."), "type": squeeze(x.get("LRType")),
                        "paper": f"{squeeze(x.get('PaperType'))} {x.get('PaperNum')}", "emergency": bool(x.get("EmergencyStatus")),
                        "gov": squeeze(x.get("GovernorAction")), "gov_date": day(x.get("GovernorActionDate")),
                        "chapter": squeeze(x.get("Chapter")), "law": squeeze(x.get("FinalLawType")), "status": squeeze(x.get("StatusCode")),
                        "legend": squeeze(x.get("LegendText")), "override": squeeze(x.get("GovernorActionOverrideText")),
                        "enacted": [day(x.get("EnactmentDateHouse")), day(x.get("EnactmentDateSenate"))],
                        "amendments": amds, "rcs": sorted(want.get(i, set())), "checked": run.today.isoformat(), "v": BILLS_VERSION}
    if left:
        run.problem(f"{left} bills of the {ordinal(leg)} Legislature are still to be read; they are read on the next run")
    update_history(run, items, [i for i in want if i in items
                                and ("hist" not in items[i] or not items[i].get("final") and (items[i].get("hist_checked") or "") < week)])
    bills = {}
    for i, it in items.items():
        if i not in want:
            continue
        b = {"title": it.get("title", ""), "item": int(i), "paper": it.get("paper", ""),
             "url": f"{SITE}/LawMakerWeb/summary.asp?ID={i}"} | bill_status(it, leg, run.today)
        it["final"] = b.get("over") and b.get("final", False)
        bills[it["key"]] = b
    write_json(path, {"session": session, "checked": run.today.isoformat(), "items": items,
                      "bills": dict(sorted(bills.items()))})
    print(f"Maine {ordinal(leg)} Legislature: {len(bills)} bills and orders with roll calls", flush=True)
    return {"items": items, "bills": bills}


def clean_stamp(text: str) -> str:
    """'Reports [B]READ[/B].^^On motion of ...' -> 'Reports READ. On motion of ...'"""
    return squeeze(re.sub(r"\[/?[A-Z]\]", "", (text or "").replace("^^", " ")))


def update_history(run: Run, items: dict, ids: list) -> None:
    """The official history of each bill with a roll call: its last entries (the data service records a bill's chapter, but
    not a veto or how a bill died) and the entries that record each roll call. Read in ranges of item numbers, like the bills."""
    todo = sorted(int(i) for i in ids)
    parts, cur = [], []
    for i in todo:
        if cur and i - cur[0] >= ITEM_SPAN:
            parts.append(cur)
            cur = []
        cur.append(i)
    if cur:
        parts.append(cur)
    for part in parts:
        if run.out_of_time():
            continue
        try:
            rows = run.data("Stamp", f"LegislativeItemID ge {part[0]} and LegislativeItemID le {part[-1]}", orderby="StampDate",
                            select="LegislativeItemID,StampDate,Chamber,StampText")
        except (FetchError, ValueError) as e:
            print(f"  the histories of {len(part)} bills could not be read ({e}); tried again on the next run", flush=True)
            continue
        got: dict[str, list] = {}
        for x in rows:
            got.setdefault(str(x.get("LegislativeItemID")), []).append(
                {"date": day(x.get("StampDate")), "ch": squeeze(x.get("Chamber")), "text": clean_stamp(x.get("StampText"))})
        for i in part:
            it = items[str(i)]
            h = got.get(str(i), [])
            it["hist"] = h[-HIST_KEEP:]
            # the entries that record a roll call, by chamber and number ("ROLL CALL NO. 424", "Roll Call Number 457")
            it["rc_text"] = {f"{e['ch'].lower()}{m.group(1)}": e["text"][:700] for e in h
                             for m in re.finditer(r"Roll Call (?:No\.|Number)\s*(\d+)", e["text"], re.I)}
            it["hist_checked"] = run.today.isoformat()


HIST_KEEP = 8                         # history entries kept for each bill (the last ones say how it ended)

LAW_TYPES = {"ACTPUB": "Public Law", "ACTPS": "Private and Special Law", "RESOLV": "Resolve", "RESLV": "Resolve", "CONRES": "Constitutional Resolution",
             "IB": "Initiated Bill", "INBILL": "Initiated Bill", "JTRES": "Joint Resolution"}


def ontp_accepted(t: str) -> bool:
    """True when a history entry records that a chamber accepted an Ought Not to Pass report (and not a failed motion to)."""
    for m in re.finditer(r"Ought Not to Pass(?: Report)?\s*(?:was\s+)?ACCEPTED|\bACCEPT(?:ED)?\b[^.]{0,40}?Ought Not to Pass(?: Report)?", t, re.I):
        if not re.match(r"[^.]{0,25}?\bFAILED", t[m.end():], re.I) and not re.search(r"(?<!On )\bMotion (?:by|of)\b[^.]{0,60}$", t[:m.start()], re.I):
            return True
    return False


def bill_status(it: dict, leg: int, today: dt.date) -> dict:
    """Where the bill stands: the chapter of law from the data service, otherwise its official history (a veto, or how it
    died). The Legislature numbers chapters through both years and cites them by the first ("Public Law 2025, chapter 640")."""
    over = today.isoformat() > leg_end(leg)
    law = LAW_TYPES.get(it.get("law"), "")
    hist = it.get("hist") or []
    texts = [h["text"] for h in hist]
    every = " ".join(texts)
    if it.get("chapter") and law == "Constitutional Resolution":
        # passed by two-thirds of both chambers; it goes to the voters, not to the governor
        ch = f"{law} {leg_year(leg)}, chapter {it['chapter']}"
        return {"status": f"Passed by the Legislature and sent to the voters: {ch}", "chapter": "", "passed": True, "over": True,
                "final": True}
    if it.get("chapter") and law:
        ch = f"{law} {leg_year(leg)}, chapter {it['chapter']}"
        how = {"S": "signed by the governor", "ES": "signed by the governor", "LNS": "became law without the governor’s signature",
               "ELNS": "became law without the governor’s signature"}.get(it.get("gov", ""), "")
        if re.search(r"become (?:a )?law notwithstanding the objections of the Governor", every, re.I) and not how:
            how = "veto overridden"
        return {"status": f"Became law: {ch}" + (f" ({how})" if how else ""), "chapter": ch, "passed": True, "over": True, "final": True}
    dead = {"passed": False, "over": True, "final": True, "chapter": ""}
    for t in reversed(texts):
        if re.search(r"veto was sustained|not become (?:a )?law", t, re.I):
            return dead | {"status": "Vetoed by the governor; the veto was sustained", "passed": True}
        m = re.search(r"Died in (?:the )?Possession of the (House|Senate|Committee)|in the possession of the (House|Senate) when the "
                      r"Legislature adjourned", t, re.I)
        if m:
            where = (m.group(1) or m.group(2)).title()
            return dead | {"status": f"Died in {'committee' if where == 'Committee' else 'the ' + where} when the Legislature adjourned"}
        if re.search(r"\(DEAD\)|PLACED IN THE LEGISLATIVE FILES", t, re.I):
            if re.search(r"\bINSIST|NON-CONCURRENCE", t, re.I):
                return dead | {"status": "Died: the House and Senate did not agree"}
            if ontp_accepted(t):
                return dead | {"status": "Did not pass: the Ought Not to Pass report was accepted"}
            return dead | {"status": "Did not become law" if it.get("key", "").startswith("LD") else "Did not pass"}
    if not it.get("key", "").startswith("LD") and texts and re.search(r"ORDERED PLACED ON FILE", texts[-1], re.I):
        return {"status": "Placed on file", "chapter": "", "passed": False, "over": True, "final": True}
    if not it.get("key", "").startswith("LD") and texts and re.search(r"\b(?:READ and )?(PASSED|ADOPTED)\b", texts[-1]):
        word = "Adopted" if re.search(r"\bADOPTED\b", texts[-1]) else "Passed"
        # a joint order or resolution (HP, SP) needs both chambers: until the history says "in concurrence", only one has acted
        if it.get("key", "")[:2] in ("HP", "SP") and not re.search(r"in concurrence", texts[-1], re.I) and not over:
            where = {"H": "House", "S": "Senate"}.get((hist[-1].get("ch") or "").upper(), "")
            return {"status": f"{word} by the {where}" if where else word, "chapter": "", "passed": False, "over": False, "final": False}
        return {"status": word, "chapter": "", "passed": True, "over": True, "final": True}
    if all(it.get("enacted") or ["", ""]) and not over:
        return {"status": "Enacted by the House and the Senate", "chapter": "", "passed": True, "over": True, "final": False}
    if over and it.get("key", "").startswith("LD"):
        return dead | {"status": "Did not become law"}
    return {"status": "", "chapter": "", "passed": False, "over": over, "final": over}


# ---------------------------------------------------------------- votes

AMD = re.compile(r"\b([HSC])([A-Z])([HS])-(\d+)\b")           # HAH-2: House Amendment "A" (H-2); CAH-1: Committee Amendment "A" (H-1)
AMD_LONG = re.compile(r"\b(SENATE|HOUSE|COMMITTEE)\s+AMENDMENT\s*(?:[\"“']?([A-Z])[\"”']?\s*)?\(([HS])-(\d+)\)", re.I)
AMD_KIND = {"H": "House Amendment", "S": "Senate Amendment", "C": "Committee Amendment"}


def split_amended(motion: str) -> tuple[str, str]:
    """'ADOPT C A AS AM BY HRH-33' -> ('ADOPT C A', 'HRH-33'): the amendment acted on, and what it was amended by."""
    parts = re.split(r"\bas\s+(?:am|amd|amended|amend)\.?\s+by\b", motion, maxsplit=1, flags=re.I)
    return parts[0], parts[1] if len(parts) > 1 else ""


def amendments_in(motion: str) -> list[tuple[str, str, str]]:
    """The amendments a motion names, in order: (kind, letter, filing number)."""
    out = [(AMD_KIND[m.group(1)], m.group(2), f"{m.group(3)}-{m.group(4)}") for m in AMD.finditer(motion.upper())]
    out += [(m.group(1).title() + " Amendment", m.group(2) or "", f"{m.group(3).upper()}-{m.group(4)}") for m in AMD_LONG.finditer(motion)]
    return out


def report_label(t: str) -> str:
    """'ACC MAJ OTP AS AMENDED REP' -> 'Majority report: ought to pass as amended'."""
    if re.search(r"\bontp\b|ought not", t):
        kind = "ought not to pass"
    elif re.search(r"otp-?\s*am\b|otp as amend|ought to pass as amend|otp-am", t):
        kind = "ought to pass as amended"
    elif re.search(r"\botp\b|ought to pass", t):
        kind = "ought to pass"
    else:
        kind = ""
    m = re.search(r"\b(?:report|rep|rpt)\s*[\"'“]?([a-c])[\"'”]?(?=\W|$)", t)
    which = "Majority report" if re.search(r"\bmaj(?:ority)?\b", t) else "Minority report" if re.search(r"\bmin(?:ority)?\b", t) \
        else f"Report {m.group(1).upper()}" if m else "Committee report"
    return f"{which}: {kind}" if kind else which


def what_was_postponed(motion: str, said: str, n: int) -> str:
    """A bare 'INDEFINITELY POSTPONE' motion, when the bill's history says it was on an amendment ("the Senate INDEFINITELY
    POSTPONED Senate Amendment "D" (S-437) PREVAILED Roll Call Ordered Roll Call Number 628") -> that amendment named."""
    if not re.fullmatch(r"\s*INDEFINITELY POSTPONE\s*", motion, re.I):
        return motion
    m = re.search(r"INDEFINITELY POSTPONED\s+((?:House|Senate|Committee)\s+Amendment\s+\"[A-Z]\"\s+\([HS]-\d+\))[^.]{0,40}?"
                  rf"Roll Call (?:Ordered\s+Roll Call\s+)?(?:No\.|Number)\s*{n}\b", said, re.I)
    return f"{motion.strip()} {m.group(1)}" if m else motion


def report_named(act: str, said: str, n: int | None = None) -> str:
    """'Committee report' or 'Majority report' (the motion did not say which report) -> 'Committee report: ought to pass as
    amended', from the bill's history entry for the roll call ("the Majority Ought to Pass as Amended Report was ACCEPTED")."""
    if act not in ("Committee report", "Majority report", "Minority report") or not said:
        return act
    at = re.search(rf"Roll Call (?:No\.|Number)\s*{n if n else ''}\d*\b", said, re.I)
    if at:      # the last clause before the roll call that names a report ("... Ought Not to Pass Report FAILED. Roll Call Number 707")
        parts = [x for x in re.split(r"(?<=[.^])\s+(?=[A-Z])|\bSubsequently\b|Roll Call Ordered", said[:at.start()]) if x.strip()]
        said = next((x for x in reversed(parts) if re.search(r"Report|Ought", x, re.I)), "")
    m = re.search(r"\b(?:the\s+)?(Majority|Minority)?\s*(Ought\s+(?:Not\s+)?to\s+Pass(?:\s+as\s+Amended)?)\s+Report\b", said, re.I)
    if not m:
        return act
    which = (m.group(1) or "").title()
    if act != "Committee report" and which and which != act.split()[0]:
        return act              # the entry is about another report
    label = report_label(fold(f"{which or act.split()[0]} {m.group(2)}"))
    return label if ":" in label else act


def step(motion: str) -> str:
    """What a roll call was on, in a few words, from the official motion."""
    t = fold(motion).replace("“", '"').replace("”", '"').replace("'", '"')
    if "veto" in t:
        return "Veto override"
    if t.startswith("recon"):
        return "Reconsideration"
    # A vote on an amendment: the motion leads with what is done to it (adopt, postpone, dispense with the reading) or names
    # it first ('HA "A" BE INDEF PP'). Only the amendment acted on counts, not one it was amended by ("ADOPT C A AS AM BY HRH-33").
    head, _ = split_amended(motion)
    th = fold(head).replace("“", '"').replace("”", '"').replace("'", '"')
    amds = amendments_in(head)
    short = re.search(r"\b([hs])a\s*\"([a-z])\"|\b([hs])\s*\"([a-z])\"", th)          # ha "a", H"D": a House or Senate amendment by letter
    committee = re.search(r"\bcommittee amendment\b|\bc\s?a\b(?!\s*\")", th)
    lead = re.match(r"\s*(?:adopt|indef|ipp\b|dispens|(?:house|senate|committee) amendment|[hsc]a\b|[hsc]\s*\"|[hsc][a-z][hs]-\d)", th)
    if lead and (amds or short or committee or re.search(r"\b(?:senate|house) amendment\b", th)):
        if amds:
            what = f"{'Committee amendment' if amds[0][0] == 'Committee Amendment' else 'Amendment'} {amds[0][2]}"
        elif short:
            what = f"{'House' if (short.group(1) or short.group(3)) == 'h' else 'Senate'} Amendment “{(short.group(2) or short.group(4)).upper()}”"
        else:
            what = "Committee amendment" if committee else "Amendment"
        if re.search(r"\bindef|\bipp\b", t):
            return f"{what}: indefinitely postpone"
        if re.search(r"\badopt", t):
            return f"{what}: adoption"
        if "dispens" in t:
            return f"{what}: dispense with the reading"
        return what
    if re.search(r"\b(?:1st|first) reading\b", t):
        return "First reading" + (" without reference to a committee" if "without reference" in t else "")
    if re.search(r"\brefer\b|\breference\b|\bcommit\b|^rule comm\b", t):
        return "Send to committee"
    if "substitut" in t:
        return "Substitution"
    if re.search(r"\b(?:acc|ac|accept|acceptance)\b|\breport\b|\brep\b|\botp\b|\bontp\b|\botp-am\b", t):
        return report_label(t)
    if "recede and concur" in t:
        return "Recede and concur"
    if t.startswith("recede"):
        return "Recede"
    if "insist" in t:
        return "Insist and ask for a conference committee" if "conference" in t else "Insist"
    if "enact" in t:
        kind = " (emergency)" if "emer" in t else " (bond issue)" if "bond" in t else " (state mandate)" if "mandate" in t else ""
        return "Enactment" + kind
    if "final passage" in t:
        return "Final passage" + (" (emergency)" if "emer" in t else " (constitutional resolution)" if "con res" in t else "")
    if "engross" in t:
        return "Passage to be engrossed" + (" as amended" if "amended" in t else "")
    if t.startswith("passage"):
        return "Passage" + (" (emergency)" if "emergency" in t else "")
    if t.startswith("adopt"):
        return "Adoption"
    if re.search(r"\bindef(?:initely)?\s*(?:pp|postpone)", t):
        return "Indefinite postponement"
    if t.startswith("table"):
        return "Tabling"
    if "suspen" in t:
        return "Suspension of the rules"
    if "forthwith" in t:
        return "Send forthwith"
    if "on file" in t:
        return "Place on file"
    if t.startswith("appeal"):
        return "Appeal of the chair’s ruling"
    if "previous question" in t:
        return "Previous question"
    if "reading" in t:
        return "Dispense with the reading" if "dispens" in t else "Reading"
    if "committee of the whole" in t:
        return "Committee of the whole"
    return motion[:1].upper() + motion[1:].lower()


# The Clerk's and Secretary's abbreviations, spelled out (applied in order, to the motion in capitals).
WORDS = [
    (r"^RULE COMM$", "REFERENCE TO THE JOINT SELECT COMMITTEE ON JOINT RULES"),      # House Record, Jan. 21, 2025 (roll call 2)
    (r"\bINSIST/ASK FOR\b", "INSIST AND ASK FOR"),
    (r"\bENACT(?:MENT)?\s*-\s*EMER(?:GENCY)?\b", "ENACTMENT (EMERGENCY)"),
    (r"\bENACTMENT\s*-\s*BOND ISSUE\b", "ENACTMENT (BOND ISSUE)"),
    (r"\bENACTMENT\s*-\s*MANDATE\b", "ENACTMENT (STATE MANDATE)"),
    (r"\bFINAL PASSAGE\s*-\s*EMER(?:GENCY)?\b", "FINAL PASSAGE (EMERGENCY)"),
    (r"\bFINAL PASSAGE\s*-\s*CON RES\b", "FINAL PASSAGE (CONSTITUTIONAL RESOLUTION)"),
    (r"\bRECONSIDERATION\s*-\s*VETO\b", "RECONSIDERATION AFTER THE GOVERNOR’S VETO"),
    (r"\(?\b2/3 ELECT(?:ED)?\b\)?", "(TWO-THIRDS OF THE MEMBERS ELECTED)"),
    (r"\(2/3\)", "(TWO-THIRDS)"),
    (r"\s+-$", ""),
    (r"\b1ST\b", "FIRST"),
    (r"\bJOINT RES\b", "JOINT RESOLUTION"),
    (r"\bCOMMITTEE (?:RPT|REP)\b", "COMMITTEE REPORT"),
    (r"\bRECON(?:SIDER(?:ATION)?)? OF\b", "RECONSIDERATION OF"),
    (r"\bRECON\b", "RECONSIDER"),
    (r"\bACC OF\b|\bACCEPTANCE OF\b", "§ACCEPTANCE OF"),
    (r"\bACC(?:EPT)?\b|^AC\b", "§ACCEPT"),
    (r"\bMAJ(?:ORITY)?\b", "§MAJORITY"), (r"\bMIN(?:ORITY)?\b", "§MINORITY"),
    (r"(?<!COMMITTEE )\bREP(?:ORT)?\b|\bRPT\b", "§REPORT"),
    (r"\bOTP-AM\b|\bOTP AS AMEND(?:ED)?\b|\bOUGHT TO PASS AS AMEND(?:ED)?\b", "§OUGHT TO PASS AS AMENDED"),
    (r"\bOTP\b|\bOUGHT TO PASS\b", "§OUGHT TO PASS"), (r"\bONTP\b|\bOUGHT NOT TO PASS\b", "§OUGHT NOT TO PASS"),
    (r"\bBE INDEF(?:INITELY)? (?:PP|POSTPONED?)\b", "BE INDEFINITELY POSTPONED"),
    (r"\bINDEF(?:INITELY)? (?:PP|POSTPONE)\b|\bIPP\b", "INDEFINITELY POSTPONE"),
    (r"\bCA[ -]\"?([A-C])\"?", r'COMMITTEE AMENDMENT "\1"'),
    (r"\bHA\s*\"([A-Z])\"|\bH\"([A-Z])\"", lambda m: f'HOUSE AMENDMENT "{m.group(1) or m.group(2)}"'),
    (r"\bSA\s*\"([A-Z])\"|\bS\"([A-Z])\"", lambda m: f'SENATE AMENDMENT "{m.group(1) or m.group(2)}"'),
    (r"\bEMER\b", "EMERGENCY"), (r"\bAMD?\b", "AMENDED"),
]
# Names kept in capitals after the rest is put in sentence case.
PROPER = [(r"\b(house|senate|committee) amendment\b", lambda m: m.group(1).title() + " Amendment"),
          (r"\bhouse rule\b", "House Rule"), (r"\brule (\d)", r"Rule \1"), (r"\bjoint select committee on joint rules\b",
          "Joint Select Committee on Joint Rules"), (r"\breference to (house ethics|judiciary)\b",
          lambda m: "reference to " + m.group(1).title()), (r"\bgovernor\b", "Governor")]


def motion_text(motion: str) -> str:
    """The official motion, with the Clerk's abbreviations spelled out: 'ACC MAJ OTP AS AMENDED REP' -> 'Accept Majority Ought
    to Pass as Amended Report'; 'INDEF PP HAH-2 TO CAH-1' -> 'Indefinitely postpone House Amendment "A" (H-2) to Committee
    Amendment "A" (H-1)'."""
    t = squeeze(motion).upper().replace("“", '"').replace("”", '"').replace("'", '"')
    t = AMD.sub(lambda m: f'{AMD_KIND[m.group(1)].upper()} "{m.group(2)}" ({m.group(3)}-{m.group(4)})', t)
    # 'SENATE AMENDMENT (SBS-468)' -> 'SENATE AMENDMENT "B" (S-468)', not the amendment named twice
    t = re.sub(r'\b(SENATE|HOUSE|COMMITTEE) AMENDMENT \(\1 AMENDMENT ("[A-Z]" \([HS]-\d+\))\)', r"\1 AMENDMENT \2", t)
    t = re.sub(r"\bCOMMITEE\b", "COMMITTEE", t)
    t = re.sub(r"^ADOPT C A\b", "ADOPT COMMITTEE AMENDMENT", t)
    for pat, rep in WORDS:
        t = re.sub(pat, rep, t).strip()
    # Sentence case, keeping the names of committee reports in capitals as the Legislature writes them ("Majority Ought to
    # Pass as Amended Report"); words marked with § are those names.
    words = []
    for w in t.split(" "):
        low = w.lower()
        words.append(low.replace("§", "").title().replace("To ", "to ") if w.startswith("§") else low)
    out = " ".join(words)
    out = re.sub(r"\bOught (not )?to pass( as amended)?", lambda m: "Ought " + ("Not " if m.group(1) else "") + "to Pass"
                 + (" as Amended" if m.group(2) else ""), out, flags=re.I)
    for pat, rep in PROPER:
        out = re.sub(pat, rep, out)
    out = re.sub(r'"([a-z])"', lambda m: f'"{m.group(1).upper()}"', out)
    out = re.sub(r"\b(Amendment) ([a-z]) (?=\()", lambda m: f'{m.group(1)} "{m.group(2).upper()}" ', out)      # House Amendment r (H-33)
    out = re.sub(r"\bReport ([a-c])\b", lambda m: f"Report {m.group(1).upper()}", out)
    out = re.sub(r"\b(ld|sp|hp|ho|so|hr|sr|hc|sc)\s+(\d+)\b", lambda m: f"{m.group(1).upper()} {m.group(2)}", out)
    out = re.sub(r"\(([hs])-(\d+)\)", lambda m: f"({m.group(1).upper()}-{m.group(2)})", out)
    out = re.sub(r"\b([hs])-(\d+)\b", lambda m: f"{m.group(1).upper()}-{m.group(2)}", out)
    return out[:1].upper() + out[1:] + ("" if out.endswith((".", "?")) else ".")


def needed_note(r: dict, ch: str) -> str:
    """When a motion needed more than a majority of those voting (an emergency law, a bond issue, a veto override)."""
    req, y, n = r.get("req") or 0, r["Y"], r["N"]
    simple = (y + n) // 2 + 1
    if not req or req <= simple:
        return ""
    who = "representatives" if ch == "h" else "senators"
    seats = SEATS[ch]
    if req == -(-2 * seats // 3):
        why = f", two-thirds of all {seats} {who} elected"
    elif req == -(-2 * (y + n) // 3):
        why = f", two-thirds of the {who} voting"
    else:
        why = ""
    return f"This motion needed {req} votes in favor{why}."


def house_pdfs(run: Run, leg: int, meta: dict) -> dict:
    """The House Clerk's roll call PDFs for a Legislature: roll call number -> address."""
    key = f"pdfs{leg}"
    try:
        page = run.get(f"{HOUSE}/Documents/RollCallPDF?Legislature={leg}")
    except FetchError as e:
        print(f"  the House's list of roll call PDFs could not be read ({e}); kept the saved one", flush=True)
        return meta.get(key, {})
    out = {}
    for path, n, lg in re.findall(rf'href="(/house/Repository/Documents/{leg}/RollCalls/\d{{3}}\.(\d{{3,4}})\.(\d{{3}})[RS]\d+\.pdf)"', page):
        if int(lg) == leg:
            out[str(int(n))] = SITE + path
    meta[key] = out
    return out


def amendment_note(amd: tuple, it: dict, ppl: dict) -> str:
    """('Senate Amendment', 'D', 'S-437') -> 'Senate Amendment “D” (S-437), offered by Senator Richard Bennett'."""
    kind, letter, fn = amd
    a = (it.get("amendments") or {}).get(fn, {})
    p = ppl.get(a.get("sponsor") or "", {})
    who = " ".join(x for x in (p.get("first"), p.get("last")) if x)
    title = f"{kind} “{letter or a.get('letter', '')}” ({fn})".replace(" “” ", " ")
    return title + (f", offered by {'Representative' if p.get('ch') == 'h' else 'Senator'} {who}"
                    + (f" of {p['town'].title()}" if p.get("town") and p.get("ch") == "h" else "") if who else "")


def update_votes(run: Run, leg: int, rcs: dict, bills: dict, members: dict, ppl: dict, meta: dict) -> None:
    session = session_of(leg)
    vdir = run.dir / "votes" / session
    vdir.mkdir(parents=True, exist_ok=True)
    held = {k: h for k, h in (meta.get("held") or {}).items() if h.get("session") != session}
    by_code = {(m["ch"], m.get("code")): m for m in members.values() if m.get("code")}
    items = bills["items"]
    pdfs = meta.get(f"pdfs{leg}", {})
    if any(r["ch"] == "h" and str(r["n"]) not in pdfs for r in rcs.values()):
        pdfs = house_pdfs(run, leg, meta)
    serials: dict[tuple, list] = {}
    for r in rcs.values():
        serials.setdefault((r["ch"], r["n"]), []).append(r)
    written = set()
    for r in sorted(rcs.values(), key=lambda r: r["id"]):
        if is_nomination(r["motion"]):
            continue
        ch, n = r["ch"], r["n"]
        same = sorted(serials[(ch, n)], key=lambda x: x["id"])
        if any(x["item"] == r["item"] and x["id"] > r["id"] for x in same):
            continue            # a later record of the same roll call replaces this one (House roll call 341: the later one matches the sheet)
        others = [x for x in same if x["item"] != r["item"]]
        vid = f"{session}-{ch}-{n}" + ("" if not others or min(x["id"] for x in same) == r["id"] else f"-{sorted({x['item'] for x in same}).index(r['item']) + 1}")
        label = f"{CODE[ch]} roll call {n}"
        src = pdfs.get(str(n)) if ch == "h" else None
        src = src or f"{SITE}/LawMakerWeb/rollcall.asp?ID={r['item']}&chamber={ch.upper()}&serialnumber={n}"

        def hold(why):
            held[vid] = {"session": session, "ch": ch, "seq": n, "url": src, "why": why, "label": label}
        if not r.get("v"):
            hold("the Legislature’s record of each member’s vote is not available yet")
            continue
        it = items.get(str(r["item"])) or {}
        if not it:
            hold("the bill this roll call is on could not be read yet")
            continue
        if it.get("paper", "").startswith("SC ") and re.search(r"\bnomination\b", it.get("title", ""), re.I):
            continue            # a motion about one of the governor's nominees (tabling it, sending it to committee): not listed
        date = r["date"]
        pool = serving(members, ch, date)
        pos, dist, why = {}, {}, ""
        marks, want = dict(r["v"]), {k: r[k] for k in "YNEX"}
        fix = CORRECTIONS.get(vid, {})
        for code, mark in fix.get("marks", {}).items():
            was = marks.get(code)
            if was in want and mark in want:
                want[was] -= 1
                want[mark] += 1
            marks[code] = mark
        for code, mark in sorted(marks.items()):
            m = by_code.get((ch, code))
            if not m or m not in pool:
                p = ppl.get(code, {})
                nm = " ".join(x for x in (p.get("first"), p.get("last")) if x) or code
                why = f"the record lists {nm}, who is not shown as serving in the {CODE[ch]} that day"
                break
            if mark not in ("Y", "N", "X", "E", "Z"):
                why = f"the record gives {m['name']} a mark this page does not know ({mark})"
                break
            pos[m["id"]], dist[m["id"]] = {"Z": "A"}.get(mark, mark), district_on(m, date)
        if not why:
            left = [m for m in pool if m["id"] not in pos]
            twice = sorted({d for d in dist.values() if list(dist.values()).count(d) > 1})
            if left:
                why = f"the record does not list {', '.join(m['name'] for m in left)}, who was serving that day"
            elif twice:
                why = f"two members are listed for district {', '.join(twice)}"
        tot = {"Y": sum(c == "Y" for c in pos.values()), "N": sum(c == "N" for c in pos.values()), "X": sum(c == "X" for c in pos.values()),
               "E": sum(c == "E" for c in pos.values()), "A": sum(c == "A" for c in pos.values())}
        if not why and [tot[k] for k in "YNEX"] != [want[k] for k in "YNEX"]:
            why = (f"the members’ votes add up to {tot['Y']}–{tot['N']} with {tot['X']} not voting and {tot['E']} excused, but the "
                   f"recorded totals are {r['Y']}–{r['N']} with {r['X']} and {r['E']}")
        if why:
            hold(why)
            continue
        said = (it.get("rc_text") or {}).get(f"{ch}{n}", "")
        motion = what_was_postponed(r["motion"], said, n)
        act = report_named(step(motion), said, n)
        res = {"PREVAILS": "Prevailed", "PREVAILED": "Prevailed", "FAILS": "Failed", "FAILED": "Failed"}.get(r["out"], "")
        v = {"id": vid, "ch": ch, "session": session, "seq": n, "date": date, "time": "", "bill": it.get("key", ""), "bills": [],
             "q": motion_text(motion), "act": act, "res": res, "tot": tot, "src": src, "pos": pos, "d": dist}
        notes = []
        head, by = split_amended(motion)
        amds = amendments_in(head) if act.startswith(("Amendment", "Committee amendment", "House Amendment", "Senate Amendment")) else []
        by_amds = amendments_in(by) if act.startswith(("Amendment", "Committee amendment")) else []
        if amds:
            notes.append(amendment_note(amds[0], it, ppl) + ".")
        elif by_amds:
            title, _, who = amendment_note(by_amds[0], it, ppl).partition(", offered by ")
            notes.append(f"The vote was on the committee amendment as amended by {title}" + (f", which {who} offered" if who else "") + ".")
        need = needed_note(r, ch)
        if need:
            notes.append(need)
        if fix.get("note"):
            notes.append(fix["note"])
        if tot["A"]:
            notes.append("The House did not allow " + ("one member" if tot["A"] == 1 else f"{tot['A']} members")
                         + " to vote on this roll call; the Clerk’s sheet lists " + ("that vote" if tot["A"] == 1 else "those votes") + " as restricted.")
        if notes:
            v["note"] = " ".join(notes)
        path = vdir / f"{vid}.json"
        prev = read_json(path)
        if write_json(path, v, pretty=True) and not prev:
            run.changed.append(vid)
        written.add(vid)
        held.pop(vid, None)
    for p in vdir.glob("*.json"):
        if p.stem not in written:
            p.unlink()          # a vote held back after a fix to this page is not left showing
    meta["held"] = held
    print(f"Maine {ordinal(leg)} Legislature: {len(written)} roll calls shown, {sum(h['session'] == session for h in held.values())} held back", flush=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members: dict = {}
    try:
        now = current_leg(today)
        legs = [leg for leg in range(FIRST_LEG, now + 1) if leg == now or not (meta.get("done") or {}).get(str(leg))]
        try:
            sids = {int(m.group(1)): s["SessionID"] for s in run.data("LegislativeSession")
                    if (m := re.match(r"(\d+)(?:st|nd|rd|th) Legislature", squeeze(s.get("SessionType"))))}
            meta["sids"] = {str(k): v for k, v in sids.items()}
        except (FetchError, ValueError) as e:
            run.problem(f"the data service's list of Legislatures could not be read ({e})")
            sids = {int(k): v for k, v in (meta.get("sids") or {}).items()}
        rcs = {}
        for leg in range(FIRST_LEG, now + 1):
            path = run.dir / "rollcalls" / f"{session_of(leg)}.json"
            if leg in legs and leg in sids and not run.out_of_time():
                again = {(h["ch"], h["seq"]) for h in (meta.get("held") or {}).values() if h.get("session") == session_of(leg)}
                rcs[leg] = update_rollcalls(run, leg, sids[leg], again)
            else:
                rcs[leg] = (read_json(path, {}) or {}).get("rc", {})
        members = update_members(run, meta, rcs)
        ppl = (read_json(run.dir / "people.json", {}) or {}).get("people", {})
        for leg in legs:
            if not rcs.get(leg):
                continue
            bills = update_bills(run, leg, rcs[leg])
            update_votes(run, leg, rcs[leg], bills, members, ppl, meta)
            if leg < now and today.isoformat() > (dt.date.fromisoformat(leg_end(leg)) + dt.timedelta(days=60)).isoformat() \
                    and not any(h.get("session") == session_of(leg) for h in (meta.get("held") or {}).values()):
                meta.setdefault("done", {})[str(leg)] = today.isoformat()          # a past Legislature's record is complete
        update_details(run, members)
    except FetchError as e:
        run.problem(f"the Legislature’s website could not be read ({e}); kept the saved votes")
    finally:
        if members:
            save_members(run, members)
        finish(run, meta)
    return run


def public_config(meta: dict) -> dict:
    out = {"officeLabel": "Phone listed by the Legislature", "memberLink": {"h": "House page", "s": "Senate page"}}
    if (meta.get("last_checked") or "") < "2027-07-01":
        out["notice"] = ("Maine’s 133rd Legislature took office Dec. 2, 2026. Votes before that day show the members of the 132nd "
                         "Legislature who cast them; lawmakers who have since left are listed as former members.")
    return out


def finish(run: Run, meta: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
