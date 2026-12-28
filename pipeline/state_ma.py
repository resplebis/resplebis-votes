"""Massachusetts Legislature (the General Court) connector for the state legislatures pages.

Official sources, all on malegislature.gov (no key needed; its robots.txt closes nothing):

  /RollCall/{court}/HouseRollCall{n}.pdf and /RollCall/{court}/SenateRollCall{n}.pdf: each roll call's tally sheet.
      House sheets give the bill, the question, the date and time, the totals and each member's vote, by surname (with an
      initial where two members share one; the Speaker is "Mr. Speaker"). Senate sheets give the bill, the question and the
      names of those voting yea and nay, with the totals; senators not named did not vote.
  The Legislature's public data service (/api): the members of each General Court (name, party, district, leadership post,
      email, State House room and phone); each Senate roll call's yeas and nays by member; each bill's title, sponsors and
      official history, which records how each roll call came out ("Amendment 160 rejected - 30 YEAS to 122 NAYS (See YEA
      and NAY No. 271)"), the day of each Senate roll call, and the chapter of the Acts when a bill becomes law; and the
      title and sponsor of each numbered floor amendment.

A General Court sits for two years (the 194th: 2025 and 2026) and numbers its bills and roll calls once for both years.

A vote is published when every name on its sheet matches one member serving that day, every member serving that day is on a
House sheet, the marks add up to the sheet's totals, and (in the Senate) the sheet and the data service name the same yeas and
nays. Its result comes from the bill's official history. Anything that does not check out is held back, tried again on later
runs and listed on the page.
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

SITE = "https://malegislature.gov"
API = SITE + "/api"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "MA", "slug": "massachusetts", "name": "Massachusetts", "body": "Massachusetts Legislature", "capital": "Boston",
    # 160 House and 40 Senate districts, drawn separately and known by name (10th Bristol, Plymouth and Barnstable).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 40, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 160,
              "district": "House district"},
    },
    "districts": 160,
    # The 194th General Court sits from Jan. 1, 2025 to Jan. 5, 2027; the members elected Nov. 3, 2026 take office as the 195th
    # on Wednesday, Jan. 6, 2027 (Mass. Const. amend. art. LXXXII). Until then the data service, and this page, show the
    # members serving now.
    "term": {"start": "2025-01-01", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "slow_site": True,          # the Legislature's server takes several seconds to make each tally sheet
    "zooms": [
        ["Boston area", [-71.19, 42.23, -70.98, 42.42]],
        ["Worcester area", [-71.95, 42.17, -71.66, 42.38]],
        ["Springfield area", [-72.75, 42.02, -72.40, 42.25]],
        ["North Shore and Merrimack Valley", [-71.35, 42.45, -70.80, 42.80]],
        ["South Coast", [-71.25, 41.50, -70.60, 41.85]],
        ["Cape Cod and the Islands", [-70.85, 41.23, -69.92, 42.10]],
        ["Berkshires", [-73.51, 42.04, -72.95, 42.75]],
    ],
    "words": {"X": "Not voting", "A": "Present"},
    "credit": {"h": "Massachusetts House of Representatives", "s": "Massachusetts Senate"},          # under each official portrait
    "tally": [["X", "not voting"], ["A", "present"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/Bills/Search",
        "voter_lookup": "https://www.sec.state.ma.us/VoterRegistrationSearch/MyVoterRegStatus.aspx",
        "boundaries": "https://malegislature.gov/Search/FindMyLegislator",
        "elections": "https://www.sec.state.ma.us/divisions/elections/elections-and-voting.htm",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='25'"},
    "about": {
        "sources": "Votes: each roll call’s official tally sheet from the <a href=\"https://malegislature.gov/\" rel=\"noopener\">Massachusetts "
                   "Legislature</a> (the General Court), and each bill’s official history, which records how each roll call came out. "
                   "Bills, members and amendments: the Legislature’s public data service. District map: the U.S. Census Bureau’s copy of "
                   "the House and Senate districts. Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Massachusetts has 160 House districts and 40 Senate districts, known by name (the 10th Bristol, the Plymouth and "
                     "Barnstable). They are drawn separately, so your address has one representative and one senator. Use the House and "
                     "Senate buttons above the map to switch maps. Near a district line, check the Legislature’s "
                     "<a href=\"https://malegislature.gov/Search/FindMyLegislator\" rel=\"noopener\">Find My Legislator</a>.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Not voting:</b> the member did not vote; most tally sheets do not say whether they "
                 "were absent. A senator a Senate tally sheet does not name is shown as not voting; the Senate President, who presides, "
                 "often does not vote. <b>Present:</b> the member answered “present” instead of voting. <b>Not in office:</b> the member was not serving when the vote happened. <b>Passage (engrossment):</b> a chamber "
                 "approves a bill and sends it on; most bills need a majority of the members voting. <b>Enactment:</b> each chamber’s final "
                 "vote on the bill both have agreed to, after which it goes to the governor. State borrowing (a “state loan”), taking land "
                 "protected for conservation (art. 97) and overriding a governor’s veto take a two-thirds vote. <b>Consolidated amendment:</b> several members’ amendments "
                 "combined into one. <b>Conference report:</b> the version a committee of both chambers wrote to settle their "
                 "differences.",
        "listed": "Every recorded floor roll call on a bill, resolution or order in the House and Senate since January 2025: passage, "
                  "enactment, amendments, conference reports, veto overrides and rulings of the chair. Not listed: votes taken by voice, "
                  "which have no member-by-member record, quorum calls, and the Senate’s election of its President. Committee votes are "
                  "not included.",
        "who": "Party is shown as the Legislature’s data service gives it.",
    },
}

CODE = {"h": "House", "s": "Senate"}
SEATS = {"h": 160, "s": 40}
PARTY = {"Democrat": "D", "Democratic": "D", "Republican": "R", "Unenrolled": "Unenrolled", "Independent": "I"}
PHOTO_SIZE = (208, 256)
PHOTO = "https://malegislature.gov/Legislators/Profile/400/{code}.jpg"          # the portrait on each member's profile page, 400 pixels wide
DELAY = {"site": 1.0}                 # seconds between requests (robots.txt asks for no pause; the server is slow anyway)
BUDGET_MINUTES = 40                   # Massachusetts' share of the daily job; the rest is read on the next run
JOB_MINUTES = 95                      # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
WEEKLY_PER_RUN = 40                   # members, and bills, read again for the weekly check in one run (oldest first), so the
                                      # check is spread over the week instead of falling on one slow day
MAX_FAILURES = 6                      # consecutive failed requests before the site is left alone for the day
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FIRST_COURT = 194                     # the General Court sitting in January 2025
# What the build counts as a bill's main votes, and as votes about amendments.
KEY_STEP = re.compile(r"^(Passage|Enactment|Conference report|Veto override)\b")
AMEND = re.compile(r"^(Floor amendment|Consolidated amendment|Amendment)\b")

# Seat changes in the 194th General Court (see EDITING.md). The data service lists everyone who served, with no dates, so the
# day each member's service began or ended is kept here, by the data service's member code ("court": 194 unless given). Tally
# sheets name members by surname, and the Senate's name only those voting, so these dates decide who was serving on each roll
# call. "d" and "party" fill in a record the data service leaves without them; "never": the person did not serve.
CHANGES = [
    # House (House Journals; "to" is the last day of service, as the Journal gives it)
    {"code": "JAP1", "never": True},                         # Parisella, 6th Essex: declined the office for the 194th (Journal, Jan. 1, 2025)
    {"code": "AMF1", "from": "2025-01-08", "to": "2025-11-27"},  # Ferrante, 5th Essex: qualified Jan. 8, 2025 (Journal, Jan. 9); died Nov. 27, 2025 (Journal, Jan. 7, 2026)
    {"code": "CAD1", "from": "2025-02-05", "to": "2025-02-15"},  # Doherty, 3rd Bristol: qualified Feb. 5, 2025 (Journal, Feb. 6); died Feb. 15, 2025 (Journal, Jan. 7, 2026)
    {"code": "HLB1", "from": "2025-05-21"},                  # Bowen, 6th Essex: elected May 13, qualified May 21, 2025 (Journal, May 21)
    {"code": "LMF1", "from": "2025-07-16"},                  # Field, 3rd Bristol: elected June 10, qualified July 16, 2025 (Journal, July 16)
    {"code": "NMB1", "to": "2026-01-19"},                    # Blais, 1st Franklin: resigned Jan. 19, 2026 (letter in the Journal, Jan. 15)
    {"code": "V_H1", "to": "2026-03-17"},                    # Howard, 17th Middlesex: resigned at the close of business Mar. 17, 2026 (Journal, Mar. 18)
    {"code": "AFT1", "from": "2026-04-15"},                  # Tarr, 5th Essex: elected Mar. 31, qualified Apr. 15, 2026 (Journal, Apr. 15)
    {"code": "RME1", "to": "2026-08-01"},                    # Elliott, 16th Middlesex: resigned effective Aug. 1, 2026 (letter in the Journal, July 9)
    # Senate
    {"code": "EDJ0", "to": "2025-10-01"},                    # Kennedy, First Middlesex: died Oct. 1, 2025 (Senate order of Oct. 20, 2025, S.2656, declaring the seat vacant)
    {"code": "V_H0", "from": "2026-03-18"},                  # Howard, First Middlesex: elected Mar. 3, took the oath Mar. 18, 2026 (Senate Journal, Mar. 18)
]


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def ap(iso: str) -> str:
    """'2026-06-02' -> 'June 2, 2026'"""
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def court_of(year: int) -> int:
    """2025 and 2026 -> 194 (the 194th General Court); 2027 -> 195."""
    return (year - 1637) // 2


def first_year(court: int) -> int:
    return 1637 + 2 * court


def session_of(court: int) -> str:
    return f"{first_year(court)}rs"


def court_start(court: int) -> str:
    """A General Court begins the first Wednesday of January of an odd year: Jan. 1, 2025; Jan. 6, 2027."""
    d = dt.date(first_year(court), 1, 1)
    return (d + dt.timedelta(days=(2 - d.weekday()) % 7)).isoformat()


def court_end(court: int) -> str:
    return (dt.date.fromisoformat(court_start(court + 1)) - dt.timedelta(days=1)).isoformat()


def current_court(today: dt.date) -> int:
    c = court_of(today.year)
    return c if today.isoformat() >= court_start(c) else c - 1


def parse_bill(text: str):
    """'H 5555', 'H.5555', 'H. 5555', 'House Bill 5555', 'S2726', 'House, No. 58' -> 'H5555', 'S2726', 'H58'."""
    t = squeeze(text).upper()
    t = re.sub(r"^(HOUSE|SENATE)\b(?:\s+(?:BILL|DOCUMENT|ORDER|RESOLUTION|DOCKET))?\s*,?\s*(?:NO\.?|NUMBER)?\s*", lambda m: m.group(1)[0] + " ", t)
    m = re.fullmatch(r"([HS])\s*\.?\s*(?:B\.?\s*)?0*(\d{1,5})", t)
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    """'H5555' -> 'H.5555', as the Legislature writes it."""
    m = re.fullmatch(r"([HS])(\d+)", key or "")
    return f"{m.group(1)}.{m.group(2)}" if m else key or ""


def bill_url(key: str, session: str) -> str:
    return f"{SITE}/Bills/{court_of(int(session[:4]))}/{key}"


def year_of(session: str) -> int:
    return int(session[:4])


def session_key(session: str) -> str:
    return session[:4] if session.endswith("rs") else session


SESSION_HINT = "a year like 2027 (either year of a General Court: 2025 and 2026 are the 194th)"


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year of the 194th General Court) -> '2025rs'."""
    v = str(value or "").strip().lower()
    if not v:
        return session_of(court_of(added.year))
    m = re.fullmatch(r"(\d{4})(rs)?", v)
    return session_of(court_of(int(m.group(1)))) if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def district_key(name: str) -> str:
    """The Legislature's district name -> the Census Bureau's (the map's key): 'Berkshire, Hampden, Franklin and Hampshire' ->
    'Berkshire-Hampden-Franklin-Hampshire'; '10th Bristol' and 'Plymouth and Barnstable' are the same in both."""
    n = squeeze(name)
    return re.sub(r",\s*|\s+and\s+", "-", n) if "," in n else n


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = -99.0
        self.failures = 0
        self.dir = data / "states" / "ma"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Massachusetts): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        """One page or file, a second after the last one. Consecutive failures are counted, so a site that is down is left
        alone for the rest of the run."""
        if self.failures >= MAX_FAILURES:
            raise FetchError("malegislature.gov did not answer earlier in this run")
        wait = self.last + DELAY["site"] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            out = fetch(url, timeout=120, tries=3, binary=binary)
            self.failures = 0
            return out
        except FetchError as e:
            if "HTTP 404" not in str(e):
                self.failures += 1
            raise
        finally:
            self.last = time.monotonic()

    def api(self, path: str):
        import json
        return json.loads(self.get(API + path))

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60 or self.failures >= MAX_FAILURES


def pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)          # it notes every unusual font
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)


# ---------------------------------------------------------------- members

def member_id(ch: str, name: str) -> str:
    return f"{ch}-" + re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")


SUFFIX = re.compile(r",?\s+(?:Jr|Sr|II|III|IV)\.?$", re.I)


def name_keys(name: str) -> set:
    """Every way a tally sheet can write a member's surname, letters only: 'Ann-Margaret Ferrante' -> {'ferrante',
    'annmargaretferrante'}; 'William J. Driscoll, Jr.' -> {'driscoll', ...}; 'Jack Patrick Lewis' -> {'lewis', 'patricklewis', ...}."""
    words = [re.sub(r"[^a-z]", "", w) for w in fold(SUFFIX.sub("", squeeze(name))).split()]
    words = [w for w in words if w]
    return {"".join(words[i:]) for i in range(1, len(words))} | ({words[0]} if len(words) == 1 else set())


def first_initial(name: str) -> str:
    return fold(name)[:1]


def phone_of(raw) -> str:
    d = re.sub(r"\D", "", str(raw or ""))
    return f"({d[:3]}) {d[3:6]}-{d[6:10]}" if len(d) == 10 else squeeze(raw)


def update_members(run: Run, meta: dict) -> dict:
    """Everyone who has served since January 2025, from the data service's list of each General Court's members, with the
    dates in CHANGES. Each member's record is read when first seen, and again about once a week."""
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    by_code = {(m["code"], c): m for m in members.values() for c in m.get("courts", [])}
    today, week = run.today.isoformat(), (run.today - dt.timedelta(days=6)).isoformat()
    now = current_court(run.today)
    change = {(c["code"], c.get("court", FIRST_COURT)): c for c in CHANGES}
    courts = list(range(FIRST_COURT, now + 1))
    seen: dict[int, set] = {}
    for court in courts:
        try:
            codes = [squeeze(x.get("MemberCode")) for x in run.api(f"/GeneralCourts/{court}/LegislativeMembers")]
        except (FetchError, ValueError) as e:
            if court == now and court > FIRST_COURT and not any(court in m.get("courts", []) for m in members.values()):
                print(f"  the {court}th General Court's members are not listed yet ({e}); showing the {court - 1}th's", flush=True)
                courts.remove(court)
                now = court - 1
                continue
            run.problem(f"the list of the {court}th General Court's members could not be read ({e}); kept the saved members")
            return members
        seen[court] = {c for c in codes if c}
        if court == now and len(seen[court]) < 180:
            run.problem(f"only {len(seen[court])} members are listed for the {court}th General Court; kept the saved members")
            return members
        due = sorted((c for c in seen[court] if (c, court) in by_code and court == now
                      and (by_code[(c, court)].get("checked") or "") < week), key=lambda c: by_code[(c, court)].get("checked") or "")
        due = set(due[:WEEKLY_PER_RUN])
        for code in sorted(seen[court]):
            if change.get((code, court), {}).get("never"):
                continue
            old = by_code.get((code, court))
            if old and code not in due:
                continue
            if run.out_of_time():
                break
            try:
                r = run.api(f"/GeneralCourts/{court}/LegislativeMembers/{urllib.parse.quote(code)}")
            except (FetchError, ValueError) as e:
                print(f"  member {code} of the {court}th General Court could not be read ({e})", flush=True)
                continue
            ch = {"House": "h", "Senate": "s"}.get(squeeze(r.get("Branch")))
            name = squeeze(r.get("Name"))
            if not ch or not name:
                continue
            c = change.get((code, court), {})
            district = squeeze(r.get("District")) if squeeze(r.get("District")) not in ("", "None") else c.get("d", "")
            if not district:
                # The data service lists a few people with no district or party (members-elect, or records it keeps for
                # other reasons); they are left out unless a tally sheet names them, which is held back for a look.
                meta.setdefault("no_district", {})[f"{court}:{code}"] = name
                continue
            m = old or next((x for x in members.values() if x.get("code") == code and x["ch"] == ch), None)
            if not m:
                mid = member_id(ch, name)
                while mid in members and members[mid].get("code") != code:
                    mid += "-2"
                m = members.setdefault(mid, {"id": mid, "ch": ch, "code": code, "first_seen": today})
            words = SUFFIX.sub("", name).split()
            party = squeeze(r.get("Party")) if squeeze(r.get("Party")) not in ("", "None") else c.get("party", "")
            m.update({
                "name": name, "last": words[-1] if words else name, "first": words[0] if words else "",
                "dname": district, "party": PARTY.get(party, party),
                "role": squeeze(r.get("LeadershipPosition")) if squeeze(r.get("LeadershipPosition")) != "None" else "",
                "email": squeeze(r.get("EmailAddress")) if "@" in str(r.get("EmailAddress") or "") else "",
                "phone": phone_of(r.get("PhoneNumber")) if squeeze(r.get("PhoneNumber")) not in ("", "None") else "",
                "office": [f"Room {squeeze(r.get('RoomNumber'))}, State House"] if squeeze(r.get("RoomNumber")) not in ("", "None") else [],
                "url": f"{SITE}/Legislators/Profile/{urllib.parse.quote(code)}", "contact": "", "county": "", "committees": [],
                "checked": today,
            })
            m.setdefault("dist", {})[str(court)] = district_key(district)
            m["courts"] = sorted(set(m.get("courts", [])) | {court})
            by_code[(code, court)] = m
    # Service dates: each General Court's full term, cut short or started late by CHANGES.
    for m in list(members.values()):
        if any(change.get((m.get("code"), c), {}).get("never") for c in m.get("courts", [])):
            del members[m["id"]]
            continue
        terms = []
        for court in sorted(m.get("courts", [])):
            if court not in seen and court not in [int(k) for k in m.get("dist", {})]:
                continue
            c = change.get((m["code"], court), {})
            start = c.get("from") or court_start(court)
            end = c.get("to") or (court_end(court) if court < now else None)
            d = m["dist"][str(court)]
            if terms and terms[-1]["d"] == d and terms[-1]["to"] and (dt.date.fromisoformat(terms[-1]["to"]) + dt.timedelta(days=1)).isoformat() == start:
                terms[-1]["to"] = end
            else:
                terms.append({"d": d, "from": start, "to": end})
        m["terms"] = terms
        last = terms[-1] if terms else None
        m["current"] = bool(last and last["to"] is None and m["code"] in seen.get(now, set()))
        m["d"] = last["d"] if last else m.get("d", "")
        m["since"] = next((t["from"] for t in reversed(terms) if t["d"] == m["d"]), "") if terms else ""
        m["since_exact"] = (m["code"], max(m.get("courts") or [0])) in change and "from" in change[(m["code"], max(m["courts"]))]
        m["leader"] = "h" if m["ch"] == "h" and m.get("role") == "Speaker of the House" else "s" if m["ch"] == "s" and m.get("role") == "President of the Senate" else None
        if m["current"]:
            m.pop("left", None)
        else:
            m["left"] = last["to"] if last else ""
            m["role"], m["leader"] = "", None
    for ch in "hs":
        cur = [m for m in members.values() if m["ch"] == ch and m["current"]]
        twice = sorted({m["d"] for m in cur if sum(x["d"] == m["d"] for x in cur) > 1})
        if twice:
            run.problem(f"two {CODE[ch]} members are listed as serving now for {', '.join(twice)}; add the seat change to CHANGES "
                        "in pipeline/state_ma.py")
    check_roster(run, members, meta, now)
    save_members(run, members)
    cur = [m for m in members.values() if m["current"]]
    print(f"Massachusetts members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former", flush=True)
    return members


def check_roster(run: Run, members: dict, meta: dict, now: int) -> None:
    """The Legislature's own lists of the members serving now (malegislature.gov/Legislators/Members/House and /Senate) must
    name the same people this page shows as serving: a difference means a seat change is missing from CHANGES. Read once a
    week while they agree, and on every run while they do not."""
    week = (run.today - dt.timedelta(days=7)).isoformat()
    roster_check.listed(run)          # names and districts are compared on the days these lists are read
    if now != current_court(run.today) or (meta.get("roster_ok") or "") > week:
        return
    try:
        listed, rows = {}, {}
        for ch in "hs":
            page = run.get(f"{SITE}/Legislators/Members/{CODE[ch]}")
            listed[ch] = {urllib.parse.unquote(c) for c in re.findall(r'href="/Legislators/Profile/([^"/?#]+)"', page)}
            if len(listed[ch]) < SEATS[ch] * 0.8:
                raise ValueError(f"the {CODE[ch]} list names only {len(listed[ch])} members")
            rows[ch] = [(district_key(squeeze(htmllib.unescape(d))), htmllib.unescape(f"{first} {last}")) for first, last, d in re.findall(
                r'<td><a href="/Legislators/Profile/[^"]+">([^<]*)</a></td>\s*<td><a href="/Legislators/Profile/[^"]+">([^<]*)</a></td>\s*<td>([^<]*)</td>', page)]
            if len(rows[ch]) != len(listed[ch]):
                raise ValueError(f"the {CODE[ch]} list has changed its layout")
    except (FetchError, ValueError) as e:
        print(f"  the Legislature's lists of members serving now could not be read ({e}); checked on the next run", flush=True)
        return
    for ch in "hs":
        roster_check.listed(run, ch, rows[ch])
    bad = []
    for ch in "hs":
        ours = {m["code"]: m for m in members.values() if m["ch"] == ch and m["current"]}
        gone = sorted(m["name"] for c, m in ours.items() if c not in listed[ch])
        new = sorted(listed[ch] - set(ours))
        if gone:
            bad.append(f"{', '.join(gone)} ({CODE[ch]}) no longer listed as serving: add the day they left to CHANGES")
        if new:
            names = [next((m["name"] for m in members.values() if m["code"] == c), c) for c in new]
            bad.append(f"{', '.join(names)} ({CODE[ch]}) listed as serving but not shown as serving here: add the day they took "
                       "office to CHANGES")
    if bad:
        run.problem("the Legislature's lists of members serving now differ from this page: " + "; ".join(bad)
                    + " (pipeline/state_ma.py)")
    else:
        meta["roster_ok"] = run.today.isoformat()


def update_photos(run: Run, members: dict) -> None:
    """Each current member's official portrait from their profile page, saved again when its address changes."""
    for m in sorted(members.values(), key=lambda m: m["id"]):
        if not m.get("current") or not m.get("code") or run.out_of_time():
            continue
        src = PHOTO.format(code=urllib.parse.quote(m["code"]))
        m["photo_src"] = src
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


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], m.get("d", ""), m.get("since", ""), m["id"]))},
               pretty=True)


def serving(members: dict, ch: str, date: str) -> list[dict]:
    return [m for m in members.values() if m["ch"] == ch and any(t["from"] <= date <= (t["to"] or "9999") for t in m.get("terms") or [])]


def district_on(m: dict, date: str) -> str:
    return next(t["d"] for t in m["terms"] if t["from"] <= date <= (t["to"] or "9999"))


# ---------------------------------------------------------------- tally sheets

SHEET_VERSION = 4          # raise when the way tally sheets are read changes: every saved sheet is read again from its text
HOUSE_HEAD = re.compile(r"^\s*(?:([HS])\.\s*(\d{1,5})\b\s*(,\s*(?:as\s+)?(?:amended|changed))?)?\s*[-–]?\s*(\S.*?)\s*Yea and Nay\s+(\d\d)/(\d\d)/(\d{4})\s+(\d\d):(\d\d)\s*([AP]M)\s*$")
HOUSE_TOTALS = re.compile(r"^\s*No\.\s*(\d+)\s+(\d+)\s+YEAS\s+(\d+)\s+NAYS\s+(\d+)\s+N/V\s*$")
# The House sheet's question field holds about 45 characters, so a long question loses the end of its last word
# ("On adoption of consolidated amendme"). The word is completed from this list when only one fits (the shortest if several).
QUESTION_WORDS = ("amendment", "amendments", "report", "concurrence", "committee", "conference", "consolidated", "engrossed",
                  "engrossment", "enactment", "enacted", "acceptance", "adoption", "reconsideration", "substitution", "reading",
                  "taking", "amended", "changed", "further", "objections", "governor", "stand")


def complete_question(q: str, field: str) -> str:
    words = q.split()
    if len(field) < 44 or not words or words[-1].lower() in QUESTION_WORDS:
        return q
    fits = sorted((w for w in QUESTION_WORDS if w.startswith(words[-1])), key=len) if re.fullmatch(r"[a-z]{4,}", words[-1]) else []
    if fits:
        return " ".join(words[:-1] + [fits[0]])
    return q + "…" + (")" if q.count("(") > q.count(")") else "")      # "Shall item 4512-0200 (Bureau of Substance Add…)"


HOUSE_ENTRY = re.compile(r"(\S.*?)\s?(\*)?([YNXP])(?=\s|$)")


def parse_house(text: str) -> dict | None:
    """A House tally sheet: the bill, the question, the date and time, the totals and each name with its mark."""
    lines = [x for x in text.split("\n") if x.strip()]
    if len(lines) < 4 or "HOUSE OF REPRESENTATIVES" not in lines[0]:
        return None
    h, t = HOUSE_HEAD.match(lines[1]), HOUSE_TOTALS.match(lines[2])
    if not h or not t:
        return None
    hour = int(h.group(8)) % 12 + (12 if h.group(10) == "PM" else 0)
    names = []
    for line in lines[3:]:
        if "AFTER VOTE" in line:
            break
        names += [[squeeze(m.group(1)), m.group(3), bool(m.group(2))] for m in HOUSE_ENTRY.finditer(line)]
    field = lines[1][h.end(2) if h.group(2) else 0:lines[1].rfind("Yea and Nay")].strip()
    q = complete_question(squeeze(h.group(4)).strip("\"'“”‘’"), field)
    return {"bill": f"{h.group(1)}{int(h.group(2))}" if h.group(1) else "", "extra": squeeze(h.group(3)).strip(", "),
            "q": re.sub(r"decis ion", "decision", q), "n": int(t.group(1)),
            "date": f"{h.group(7)}-{h.group(5)}-{h.group(6)}", "time": f"{hour:02d}:{h.group(9)}",
            "tot": {"Y": int(t.group(2)), "N": int(t.group(3)), "X": int(t.group(4))}, "names": names}


SENATE_HEAD = re.compile(r"^\s*Senate\s*--\s*Roll\s*Call\s*#\s*(\d+)\s*$")
SECTION = re.compile(r"^\s*([A-Z][A-Z ,“”\"]+?)\s*(?:[−–-]\s*(\d+))?\.\s*$")   # "YEAS.", "NAYS − 0.", "ANSWERED “PRESENT”."
# The lists on a Senate sheet, and what each means. The President, who seldom votes, is in none of them when not voting.
SENATE_LISTS = {"YEAS": ("Yeas", "Y"), "NAYS": ("Nays", "N"), "ABSENT OR NOT VOTING": ("Absent", "X"), "ANSWERED PRESENT": ("", "A")}
COUNT = re.compile(r"\s*[−–-]\s*(\d+)\.\s*$")
SURNAME = re.compile(r"(?<![\w'’\-])([A-Z][\w'’\-]*[a-z]), ")


def parse_senate(text: str) -> dict | None:
    """A Senate tally sheet: the bill and question, then 'YEAS.' and 'NAYS.' (and any other heading) with the names, written
    'Surname, Given names', two to a line, and each list's count ('− 35.')."""
    lines = [x for x in text.split("\n") if x.strip()]
    if not lines or not SENATE_HEAD.match(lines[0]):
        return None
    head, i = [], 1
    while i < len(lines) and not SECTION.match(lines[i]):
        head.append(lines[i])
        i += 1
    top = squeeze(" ".join(head))
    m = re.match(r"^([HS])\.?\s*(\d{1,5})\s*(.*?)\s*--\s*(.*)$", top)
    bill, extra, q = (f"{m.group(1)}{int(m.group(2))}", squeeze(m.group(3)).strip(", "), m.group(4)) if m else ("", "", re.sub(r"^--\s*", "", top))
    sections, cur = {}, None
    for line in lines[i:]:
        s = SECTION.match(line)
        if s:
            cur = squeeze(re.sub(r"[“”\"]", "", s.group(1)))
            sections[cur] = {"text": "", "count": int(s.group(2)) if s.group(2) else None}
            continue
        if cur is None:
            continue
        c = COUNT.search(line)
        if c:
            sections[cur]["count"] = int(c.group(1))
            line = line[:c.start()]
        sections[cur]["text"] += " " + line.strip()
    out = {"bill": bill, "extra": extra, "q": squeeze(q), "n": int(SENATE_HEAD.match(lines[0]).group(1)), "sections": {}}
    for k, s in sections.items():
        names = SURNAME.findall(s["text"] + " ")
        out["sections"][k] = {"surnames": names, "count": s["count"] if s["count"] is not None else len(names), "text": squeeze(s["text"])}
    return out


def sheet_url(court: int, ch: str, n: int) -> str:
    return f"{SITE}/RollCall/{court}/{CODE[ch]}RollCall{n}.pdf"


def update_sheets(run: Run, court: int, meta: dict) -> dict:
    """New tally sheets: the Senate's from the data service's list of roll calls, the House's by asking for the next numbers
    until five in a row are missing (the House skipped a number in 2026). Numbers missing between others are asked for
    again once a week."""
    path = run.dir / "sheets" / f"{court}.json"
    doc = read_json(path, {}) or {}
    sheets = {ch: doc.get(ch, {}) for ch in "hs"}
    gaps = doc.get("gaps", {"h": {}, "s": {}})
    week = (run.today - dt.timedelta(days=7)).isoformat()
    # Saved sheets are read again from their text when the reader changes.
    for ch in "hs":
        for k, s in sheets[ch].items():
            if s.get("v") != SHEET_VERSION and s.get("text"):
                got = (parse_house if ch == "h" else parse_senate)(s["text"])
                if got:
                    s.update(got | {"v": SHEET_VERSION})
    todo = {"h": [], "s": []}
    try:
        listed = sorted(int(x["RollCallNumber"]) for x in run.api(f"/GeneralCourts/{court}/Branches/Senate/RollCalls"))
        todo["s"] = [n for n in listed if str(n) not in sheets["s"] and gaps["s"].get(str(n), "") < week]
    except (FetchError, ValueError, KeyError, TypeError) as e:
        run.problem(f"the Senate's list of roll calls could not be read ({e}); tried again on the next run")
    todo["h"] = [int(n) for n, when in gaps["h"].items() if when < week]
    nxt = max([int(n) for n in sheets["h"]] + [0]) + 1
    new = 0
    for ch in "sh":
        queue = list(todo[ch])
        misses = 0
        while True:
            if queue:
                n = queue.pop(0)
                probing = False
            elif ch == "h" and misses < 5:
                n, nxt, probing = nxt, nxt + 1, True
            else:
                break
            if run.out_of_time():
                run.problem("not every new tally sheet was read today: out of time; the rest are read on the next run")
                break
            url = sheet_url(court, ch, n)
            try:
                text = pdf_text(run.get(url, binary=True))
            except FetchError as e:
                if "HTTP 404" in str(e):
                    misses += probing
                    gaps[ch][str(n)] = run.today.isoformat()
                    continue
                run.problem(f"the {CODE[ch]} tally sheet for roll call {n} could not be read ({e}); tried again on the next run")
                break
            except Exception as e:          # a damaged PDF
                run.problem(f"the {CODE[ch]} tally sheet for roll call {n} could not be read ({type(e).__name__})")
                continue
            misses = 0
            got = (parse_house if ch == "h" else parse_senate)(text)
            rec = {"src": url, "read": run.today.isoformat(), "text": text, "v": SHEET_VERSION}
            if got:
                rec.update(got)
            sheets[ch][str(n)] = rec
            gaps[ch].pop(str(n), None)
            new += 1
    # Senate roll calls: the yeas and nays by member, from the data service (kept once both lists add up to the sheet).
    for n, s in sorted(sheets["s"].items(), key=lambda kv: int(kv[0])):
        if s.get("codes") or run.out_of_time():
            continue
        try:
            r = run.api(f"/GeneralCourts/{court}/Branches/Senate/RollCalls/{n}")
            s["codes"] = {k: [squeeze(x.get("MemberCode")) for x in (r.get(k) or [])] for k in ("Yeas", "Nays", "Absent")}
        except (FetchError, ValueError, AttributeError) as e:
            print(f"  Senate roll call {n}: the data service's record could not be read ({e})", flush=True)
    for ch in "hs":
        gaps[ch] = {n: w for n, w in gaps[ch].items() if int(n) < max([int(x) for x in sheets[ch]] + [0])}
    write_json(path, {"court": court, "h": dict(sorted(sheets["h"].items(), key=lambda kv: int(kv[0]))),
                      "s": dict(sorted(sheets["s"].items(), key=lambda kv: int(kv[0]))), "gaps": gaps})
    print(f"Massachusetts {court}th General Court: {len(sheets['h'])} House and {len(sheets['s'])} Senate tally sheets ({new} new)", flush=True)
    return sheets


# ---------------------------------------------------------------- bills: titles, histories, amendments

BILLS_VERSION = 1
REF = re.compile(r"\(?\s*-?\s*see\s+(?:YEA\s+and\s+NAY\s+No\.?|Roll\s*Call\s*(?:#|No\.?))\s*(\d+)\s*\)?", re.I)
PRINTED = re.compile(r"(\d+)\s+YEAS?\s+to\s+(\d+)\s+NAYS?|\(?\s*Yeas?\s+(\d+)\s+to\s+Nays?\s+(\d+)\s*\)?", re.I)
SEE_BILL = re.compile(r"\bsee\s+([HS])\.?\s?(\d{1,5})\b")       # "Reprinted as amended, see S18"; "New draft substituted, see H4038"
LAW = re.compile(r"Chapter\s+(\d+)\s+of\s+the\s+(Acts|Resolves)\s+of\s+(\d{4})", re.I)


def history_votes(history: list) -> dict:
    """{('h', 271): {'date', 'text', 'printed'}} for each roll call the bill's history refers to."""
    out = {}
    for a in history:
        text = squeeze(a.get("Action"))
        ch = {"House": "h", "Senate": "s"}.get(squeeze(a.get("Branch")))
        for m in REF.finditer(text):
            if not ch:
                continue
            p = PRINTED.search(text)
            nums = [int(x) for x in p.groups() if x is not None] if p else []
            out[(ch, int(m.group(1)))] = {"date": str(a.get("Date") or "")[:10], "text": text, "printed": nums[:2]}
    return out


def update_bills(run: Run, court: int, sheets: dict, meta: dict) -> dict:
    """Each bill named on a tally sheet: its title and sponsors, and its official history. A bill's history is read again
    when a new roll call on it appears, while one of its roll calls has no recorded result, and otherwise about once a week."""
    session = session_of(court)
    path = run.dir / "bills" / f"{session}.json"
    old = (read_json(path, {}) or {}).get("bills", {})
    today, week = run.today.isoformat(), (run.today - dt.timedelta(days=7)).isoformat()
    wanted: dict[str, list] = {}
    for ch in "hs":
        for n, s in sheets[ch].items():
            if s.get("bill"):
                wanted.setdefault(s["bill"], []).append((ch, int(n)))
    out, todo = {}, 0
    known = {(r[0], r[1]) for b in old.values() for r in b.get("refs", [])}
    # Bills whose history may say something new come first.
    def stale(key):
        b = old.get(key) or {}
        asked = {(x[0], x[1]) for x in b.get("asked", [])}
        return (b.get("v") != BILLS_VERSION, any(x not in known and x not in asked for x in wanted[key]), (b.get("checked") or "") < week)

    def read(key):
        nonlocal todo
        b = dict(old.get(key) or {})
        need_doc, need_hist, weekly = stale(key)
        if need_doc or need_hist or weekly:
            if run.out_of_time():
                todo += 1
            else:
                try:
                    if need_doc or not b.get("title"):
                        d = run.api(f"/GeneralCourts/{court}/Documents/{key}")
                        sponsor = d.get("PrimarySponsor") or {}
                        b.update({"title": squeeze(d.get("Title")).rstrip("."), "type": squeeze(d.get("LegislationTypeName")),
                                  "sponsor": squeeze(sponsor.get("Name")) if isinstance(sponsor, dict) else "",
                                  "url": f"{SITE}/Bills/{court}/{key}", "v": BILLS_VERSION})
                    hist = run.api(f"/GeneralCourts/{court}/Documents/{key}/DocumentHistoryActions")
                    b["history"] = [{"date": str(a.get("Date") or "")[:10], "ch": squeeze(a.get("Branch")), "text": squeeze(a.get("Action"))}
                                    for a in hist if not a.get("IsStricken")]
                    b["refs"] = [[ch, n] for ch, n in history_votes(hist)]
                    b["asked"] = sorted([ch, n] for ch, n in set(wanted[key]))
                    b["checked"] = today
                except (FetchError, ValueError, AttributeError) as e:
                    print(f"  {bill_label(key)}: could not be read ({e}); tried again on the next run", flush=True)
                    todo += 1
        out[key] = b

    weekly = sorted((k for k in wanted if stale(k)[2] and not any(stale(k)[:2])), key=lambda k: old[k].get("checked") or "")
    later = set(weekly[WEEKLY_PER_RUN:])
    for key in sorted(wanted, key=lambda k: tuple(not x for x in stale(k))):
        if key in later:
            out[key] = dict(old[key])          # its weekly check waits for a later run
            continue
        read(key)
    # A roll call on a bill that was then reprinted or redrafted under a new number ("Reprinted as amended, see S18") is
    # recorded in the new document's history, so that one is read too.
    for _ in range(3):
        have = {(r[0], r[1]) for b in out.values() for r in b.get("refs", [])}
        more: dict[str, list] = {}
        for key, rcs in list(wanted.items()):
            lost = [x for x in rcs if x not in have]
            for f in (SEE_BILL.findall(" ".join(a["text"] for a in out.get(key, {}).get("history", []))) if lost else []):
                k2 = f"{f[0]}{int(f[1])}"
                if k2 != key and k2 not in out:
                    more.setdefault(k2, []).extend(lost)
        if not more:
            break
        for k2, rcs in more.items():
            wanted[k2] = wanted.get(k2, []) + rcs
            read(k2)
    # Numbered floor amendments: the title and sponsor, once each.
    said = {}
    for b in out.values():
        for k, r in history_votes([{"Action": a["text"], "Branch": a["ch"], "Date": a["date"]} for a in b.get("history", [])]).items():
            said.setdefault(k, r["text"])
    for ch in "hs":
        for n, s in sheets[ch].items():
            a = vote_amendment(s.get("q", ""), said.get((ch, int(n)), ""))
            b = out.get(s.get("bill") or "")
            if not a or b is None or f"{ch}{a}" in b.get("amendments", {}) or run.out_of_time():
                continue
            try:
                r = run.api(f"/GeneralCourts/{court}/Documents/{s['bill']}/Branches/{CODE[ch]}/Amendments/{a}")
                sp = r.get("Sponsor") or {}
                b.setdefault("amendments", {})[f"{ch}{a}"] = {"title": squeeze(r.get("Title")),
                                                             "sponsor": squeeze(sp.get("Name")) if isinstance(sp, dict) else ""}
            except FetchError as e:
                b.setdefault("amendments", {})[f"{ch}{a}"] = {} if "HTTP 404" in str(e) else None
            except (ValueError, AttributeError):
                b.setdefault("amendments", {})[f"{ch}{a}"] = {}
            if b["amendments"].get(f"{ch}{a}") is None:
                del b["amendments"][f"{ch}{a}"]
    if todo:
        run.problem(f"{todo} bills of the {court}th General Court are still to be read; they are read on the next run")
    for key, b in out.items():
        b |= bill_status(key, b.get("history", []), run.today, court)
        if b.get("title"):
            b["title"] = b["title"].rstrip(".")
    write_json(path, {"session": session, "checked": today, "bills": dict(sorted(out.items(), key=lambda kv: (kv[0][0], int(kv[0][1:]))))})
    print(f"Massachusetts {court}th General Court: {len(out)} bills with roll calls, "
          f"{sum(1 for b in out.values() if b.get('chapter'))} became law", flush=True)
    return out


def amendment_no(q: str) -> str:
    m = re.search(r"\bamendment\s*(?:#\s*|No\.\s*)?(\d+)\b", q or "", re.I)
    return m.group(1) if m else ""


def bill_status(key: str, history: list, today: dt.date, court: int) -> dict:
    """Where the bill stands, from its official history."""
    over = today.isoformat() > court_end(court)
    for a in reversed(history):
        m = LAW.search(a["text"])
        if m and re.search(r"signed|approved|became law|law without|chapter", a["text"], re.I) and not re.search(r"vetoed", a["text"], re.I):
            return {"status": f"Became law: Chapter {m.group(1)} of the {m.group(2).title()} of {m.group(3)}" + (f", {ap(a['date'])}" if a["date"] else ""),
                    "chapter": f"Chapter {m.group(1)} of the {m.group(2).title()} of {m.group(3)}", "passed": True, "over": True}
    veto = next((a for a in reversed(history) if re.search(r"\bvetoed by the governor\b|\bveto\b.*\bgovernor\b", a["text"], re.I)
                 and not re.search(r"item|section", a["text"], re.I)), None)
    if veto:
        return {"status": f"Vetoed by the governor, {ap(veto['date'])}", "chapter": "", "passed": True, "over": True}
    enacted = {c for c in ("House", "Senate") if any(a["ch"] == c and re.match(r"(?:passed\s+to\s+be\s+)?enacted\b", a["text"], re.I) for a in history)}
    eng = {c for c in ("House", "Senate") if any(a["ch"] == c and re.match(r"passed\s+to\s+be\s+engrossed\b|engrossed\b", a["text"], re.I) for a in history)}
    if enacted == {"House", "Senate"}:
        return {"status": "Enacted by the House and the Senate", "chapter": "", "passed": True, "over": True}
    if len(eng) == 2:
        return {"status": "Passed the House and the Senate", "chapter": "", "passed": True, "over": over}
    if eng:
        return {"status": f"Passed the {next(iter(eng))}", "chapter": "", "passed": False, "over": over}
    return {"status": "", "chapter": "", "passed": False, "over": over}


# ---------------------------------------------------------------- votes

def vote_amendment(q: str, said: str = "") -> str:
    """The floor amendment a roll call was on: from the question, or, when it says only "the amendment", from the bill's
    history entry for the roll call ("Amendment #2 (Edwards) adopted -see Roll Call #92")."""
    a = amendment_no(q)
    if a or not re.search(r"\badoption of (?:the )?amendment\s*\.?\s*$", q or "", re.I):
        return a
    return amendment_no(said)


def history_step(q: str, said: str) -> str:
    """When the tally sheet's heading and the bill's history disagree about what a roll call was on, the history's words:
    a sheet headed "On acceptance of conference report" that the history records as "Enacted - 127 YEAS to 23 NAYS", or a
    Senate sheet headed "passing the bill to be engrossed" recorded as "Report accepted, as amended"."""
    t, h = fold(q), fold(said)
    if "conference" in t and re.match(r"\s*enacted\b", h):
        return "Enactment"
    if "acceptance" not in t and re.match(r"\s*report accepted\b", h):
        return "Acceptance of the report"
    return ""


def step(q: str, extra: str, said: str = "") -> str:
    """What a roll call was on, in a few words, from the sheet's question and the bill's history entry for it."""
    t, h = fold(q), fold(said)
    a = vote_amendment(q, said)
    if a:
        return f"Floor amendment {a}"
    m = re.search(r"consolidated\s+amendment\s+([a-z])\b", t) or ("consolidated" in t and re.search(r"consolidated\s+amendment\s+([a-z])\b", h))
    if m:
        return f"Consolidated amendment {m.group(1).upper()}"
    m = re.search(r"\bitem\s+(\d{4}-\d{4})", q, re.I)
    if m and (t.startswith("shall item") or "notwithstanding" in t or "over veto" in h):
        return f"Veto override: item {m.group(1)}"
    if "bundled amendments" in t:
        return "Bundled amendments"
    if re.search(r"\bconcurred\b.*\bwith a (?:still )?further amendment\b", h):
        return "Concurrence with a further amendment"
    if re.search(r"\bamendment\b", t) and "conference" not in t:
        return "Amendment"
    if "notwithstanding" in t or "veto" in t or "objections of" in t:
        return "Veto override"
    if "conference" in t or ("acceptance" in t and "conference" in h):
        return "Conference report"
    if "decision of the chair" in t or "ruling of the chair" in t:
        return "Ruling of the chair"
    if "land taking" in t:
        return "Enactment (land taking)"
    if "state loan" in t:
        return "Enactment (state borrowing)"
    if "enacted (2/3)" in t:
        return "Enactment (two-thirds vote)"
    if "enact" in t:
        return "Enactment"
    if "engross" in t:
        return "Passage as amended" if "as amended" in t or "as amended" in fold(extra) else "Passage"
    if "third reading" in t:
        return "Third reading"
    if "adoption of the order" in t or re.search(r"\border\b", t):
        return "Order"
    if "concurrence" in t:
        return "Concurrence"
    if "suspension of the rules" in t:
        return "Suspension of the rules"
    if "acceptance" in t:
        return "Acceptance of the report"
    if "substitut" in t:
        return "Substitution"
    rest = squeeze(re.sub(r"^(?:question\s+)?on\s+", "", q, flags=re.I)).rstrip(".?")
    return rest[:1].upper() + rest[1:]


def result_of(text: str) -> str:
    """The result, from the bill's history entry for a roll call."""
    t = fold(REF.split(text)[0])
    for pat, res in ((r"\bnot\s+(?:adopted|accepted|passed|enacted|ordered)\b|\brejected\b|\bfailed\b|\bnegatived\b|\brefused\b"
                      r"|\b(?:does|did)\s+not\s+prevail\b", "Rejected"),
                     (r"\boverridden\b|\bnotwithstanding\b|\bover\s+(?:the\s+)?(?:governor.s\s+)?veto\b", "Overridden"),
                     (r"\bsustained\b", "Sustained"),
                     (r"\badopted\b", "Adopted"),
                     (r"\baccepted\b", "Accepted"),
                     (r"\bconcurred\b", "Concurred"),
                     (r"\bprevail(?:s|ed)?\b", "Adopted"),
                     (r"\benacted\b|\bpassed\b|\bengrossed\b|\bordered\b|\bagreed\b|\bsubstituted\b", "Passed"),
                     (r"\bdecision\b.*\bstand|\bruling\b.*\bsustained|\bchair\b.*\bsustained", "Sustained")):
        if re.search(pat, t):
            return res
    return ""


def match_house(names: list, members: dict, date: str) -> tuple[dict, dict, list, str]:
    """A House sheet's names -> {member id: mark}, {member id: district}, the names marked after the vote, or a reason."""
    pool = serving(members, "h", date)
    pos, dist, after = {}, {}, []
    speaker = [m for m in pool if m.get("leader") == "h"]
    for name, mark, star in names:
        n = name.strip("- ")
        if re.fullmatch(r"(?:Mr\.|Madam)\s+Speaker", n):
            hits = speaker
        else:
            # 'Moran, M.' and 'Moran M.' (an initial where two members share a surname), or the surname alone
            two = re.fullmatch(r"(.+?)(?:,\s*|\s+)([A-Z])\.", n)
            sur, ini = (two.group(1), two.group(2)) if two else (n, "")
            key = re.sub(r"[^a-z]", "", fold(sur))
            hits = [m for m in pool if key in name_keys(m["name"]) and (not ini or first_initial(m["name"]) == fold(ini))]
        if len(hits) != 1:
            return {}, {}, [], f"the name {n} on the tally sheet matches {len(hits) or 'no'} {'member' if len(hits) == 1 else 'members'} serving that day"
        m = hits[0]
        if m["id"] in pos:
            return {}, {}, [], f"{m['name']} is listed twice"
        pos[m["id"]], dist[m["id"]] = {"Y": "Y", "N": "N", "X": "X", "P": "A"}[mark], district_on(m, date)
        if star:
            after.append(m["id"])
    left = [m for m in pool if m["id"] not in pos]
    if left:
        return {}, {}, [], f"the tally sheet does not list {', '.join(m['name'] for m in left)}, who was serving that day"
    return pos, dist, after, ""


def match_senate(sheet: dict, members: dict, date: str) -> tuple[dict, dict, str]:
    """A Senate sheet -> {member id: mark}, {member id: district}, or a reason. The yeas and nays come from the data service by
    member, and must be the senators the sheet names, list by list; every other senator serving that day did not vote."""
    pool = serving(members, "s", date)
    by_code = {m["code"]: m for m in pool}
    secs = sheet.get("sections", {})
    if set(secs) - set(SENATE_LISTS):
        return {}, {}, f"the tally sheet has a list this page does not read yet: {', '.join(sorted(set(secs) - set(SENATE_LISTS)))}"
    codes = sheet.get("codes") or {}
    pos, dist = {}, {}
    for sec, (key, mark) in SENATE_LISTS.items():
        if sec not in secs and mark in "XA":
            continue
        s = secs.get(sec, {"surnames": [], "count": 0})
        if len(s["surnames"]) != s["count"]:
            return {}, {}, f"{len(s['surnames'])} names were read in the {sec.lower()} on the tally sheet, which counts {s['count']}"
        got = []
        # The data service's yeas and nays by member code are checked against the sheet's names; its "Absent" list only when
        # it has one (it is often empty).
        if codes.get(key) or (mark in "YN" and (codes.get("Yeas") or codes.get("Nays"))):
            for c in codes.get(key, []):
                if c not in by_code:
                    return {}, {}, f"the data service lists member {c} in the {sec.lower()}, who was not serving that day"
                got.append(by_code[c])
            want = sorted(re.sub(r"[^a-z]", "", fold(x)) for x in s["surnames"])
            have = sorted(re.sub(r"[^a-z]", "", fold(m["last"])) for m in got)
            if want != have:
                return {}, {}, f"the tally sheet and the data service name different senators in the {sec.lower()}"
        else:
            for sur in s["surnames"]:
                key2 = re.sub(r"[^a-z]", "", fold(sur))
                hits = [m for m in pool if key2 in name_keys(m["name"])]
                if len(hits) != 1:
                    return {}, {}, f"the name {sur} on the tally sheet matches {len(hits) or 'no'} senators serving that day"
                got.append(hits[0])
        for m in got:
            if m["id"] in pos:
                return {}, {}, f"{m['name']} is listed twice"
            pos[m["id"]], dist[m["id"]] = mark, district_on(m, date)
    rest = [m for m in pool if m["id"] not in pos]
    if "ABSENT OR NOT VOTING" in secs and [m for m in rest if m.get("leader") != "s"]:
        # A sheet that lists the absent should account for every senator but the President.
        return {}, {}, f"the tally sheet does not list {', '.join(m['name'] for m in rest if m.get('leader') != 's')}, who was serving that day"
    for m in rest:
        pos[m["id"]], dist[m["id"]] = "X", district_on(m, date)
    return pos, dist, ""


def update_votes(run: Run, court: int, sheets: dict, bills: dict, members: dict, meta: dict) -> None:
    session = session_of(court)
    vdir = run.dir / "votes" / session
    vdir.mkdir(parents=True, exist_ok=True)
    held = {k: h for k, h in (meta.get("held") or {}).items() if h.get("session") != session}
    refs = {}
    for key, b in bills.items():
        hv = history_votes([{"Action": a["text"], "Branch": a["ch"], "Date": a["date"]} for a in b.get("history", [])])
        for (ch, n), r in hv.items():
            refs.setdefault((ch, n), []).append((key, r))
    sdates = {n: lst[0][1]["date"] for (c, n), lst in refs.items() if c == "s" and lst[0][1]["date"]}
    written = set()
    for ch in "hs":
        for n, s in sheets[ch].items():
            n = int(n)
            vid = f"{session}-{ch}-{n}"
            label = f"{CODE[ch]} roll call {n}"

            def hold(why):
                held[vid] = {"session": session, "ch": ch, "seq": n, "url": s["src"], "why": why, "label": label}
            if "q" not in s:
                hold("its tally sheet could not be read")
                continue
            if not s.get("bill"):
                if re.search(r"\bquorum\b|\belection of (?:a |the )?(?:President|Speaker)\b", s["q"], re.I):
                    continue          # quorum calls and the election of the presiding officer are not listed
                hold("its tally sheet names no bill")
                continue
            hits = refs.get((ch, n), [])
            own = [r for k, r in hits if k == s["bill"]] or [r for _, r in hits]
            r = own[0] if own else None
            date = s.get("date") or (r["date"] if r else "")
            unnumbered = False
            if not date and ch == "s":
                # The Senate numbers its roll calls in order. When the bill's history records a vote without its number, its day
                # is known if the roll calls just before and after it were taken the same day, and an amendment's result is the
                # history's entry for that amendment that day.
                lo = max((k for k in sdates if k < n), default=None)
                hi = min((k for k in sdates if k > n), default=None)
                if lo is not None and hi is not None and sdates[lo] == sdates[hi] and not hits:
                    date, unnumbered = sdates[lo], True
                    a_no = vote_amendment(s["q"])
                    same = [a for a in bills.get(s["bill"], {}).get("history", []) if a_no and a["ch"] == "Senate" and a["date"] == date
                            and re.match(rf"Amendment\s*#\s*{a_no}\b[^#]*?\b(adopted|rejected)\b", a["text"], re.I) and not REF.search(a["text"])]
                    if len(same) == 1:
                        r = {"date": date, "text": same[0]["text"], "printed": []}
            if not date:
                hold("the bill’s official history does not list this roll call yet, so its date is not known")
                continue
            if ch == "h":
                pos, dist, after, why = match_house(s["names"], members, date)
                if not why:
                    tot = {"Y": sum(c == "Y" for c in pos.values()), "N": sum(c == "N" for c in pos.values()),
                           "X": sum(c == "X" for c in pos.values())}     # the sheet's N/V does not count P (present)
                    if tot != s["tot"]:
                        why = f"the marks add up to {tot['Y']}–{tot['N']} with {tot['X']} not voting, but the sheet’s totals are {s['tot']['Y']}–{s['tot']['N']} with {s['tot']['X']}"
            else:
                pos, dist, why = match_senate(s, members, date)
                after = []
            if why:
                hold(why)
                continue
            b = bills.get(s["bill"], {})
            said = r["text"] if r else ""
            a_no = vote_amendment(s["q"], said)
            amd = (b.get("amendments") or {}).get(f"{ch}{a_no}") if a_no else None
            over = history_step(s["q"], said)
            act = over or step(s["q"], s.get("extra", ""), said)
            v = {"id": vid, "ch": ch, "session": session, "seq": n, "date": date, "time": s.get("time", ""), "bill": s["bill"], "bills": [],
                 "q": s["q"].rstrip() + ("" if re.search(r"[.?!]$", s["q"].strip()) else "."),
                 "act": act, "res": result_of(r["text"]) if r else "",
                 "tot": {"Y": sum(c == "Y" for c in pos.values()), "N": sum(c == "N" for c in pos.values()),
                         "X": sum(c == "X" for c in pos.values()), "E": 0, "A": sum(c == "A" for c in pos.values())},
                 "src": s["src"], "pos": pos, "d": dist}
            notes = []
            if over:
                notes.append(f"The tally sheet’s heading reads “{s['q'].rstrip('.')}”; the bill’s official history records this roll call "
                             f"as “{REF.split(said)[0].strip(' -–(')}”.")
            if amd and amd.get("title"):
                who = amd.get("sponsor", "")
                notes.append(f"Amendment {a_no}: “{amd['title'].rstrip('.')}”" + (f", offered by {who}" if who else "") + ("" if who.endswith(".") else "."))
            if r and r["printed"] and r["printed"] != [v["tot"]["Y"], v["tot"]["N"]]:
                v["printed"] = r["printed"] + [0]
            if after:
                notes.append(f"The House’s tally sheet marks {len(after)} of these votes “after vote” (*); the official totals count "
                             + ("it." if len(after) == 1 else "them."))
            if not v["res"] and re.search(r"\bsustaining the ruling of the chair\b|\bdecision of the chair stand\b", fold(s["q"])) \
                    and 3 * v["tot"]["Y"] >= 2 * (v["tot"]["Y"] + v["tot"]["N"]) > 0:
                v["res"] = "Sustained"           # two-thirds or more voted to sustain: the ruling stood under any rule
                notes.append(f"The result is shown from the tally: {v['tot']['Y']} of the {v['tot']['Y'] + v['tot']['N']} "
                             f"{'senators' if ch == 's' else 'representatives'} voting voted to sustain the ruling.")
            if unnumbered:
                notes.append("The bill’s official history records this vote without its roll call number; the date is that of the Senate "
                             "roll calls just before and after it" + (f", and the result is the history’s entry “{r['text']}”." if r else
                                                                       "." if v["res"] else ", and the result is not shown."))
            elif r is None:
                recent = (run.today - dt.date.fromisoformat(date)).days <= 30
                notes.append("The bill’s official history does not record this roll call’s result"
                             + (" yet; it is added automatically once it does." if recent else "."))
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
    print(f"Massachusetts {court}th General Court: {len(written)} roll calls shown, {sum(h['session'] == session for h in held.values())} held back", flush=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = update_members(run, meta)
    try:
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; votes not read")
        else:
            now = current_court(today)
            courts = sorted({court_of(int(s[:4])) for s in args.sessions} if getattr(args, "sessions", None) else
                            {c for c in range(FIRST_COURT, now + 1) if c == now or not (meta.get("done") or {}).get(str(c))}, reverse=True)
            for court in courts:
                if run.out_of_time():
                    run.problem(f"the {court}th General Court's votes were not checked today: out of time")
                    continue
                if not any(court in m.get("courts", []) for m in members.values()):
                    continue          # its members are not listed yet
                sheets = update_sheets(run, court, meta)
                bills = update_bills(run, court, sheets, meta)
                update_votes(run, court, sheets, bills, members, meta)
                if court < now and today.isoformat() > (dt.date.fromisoformat(court_end(court)) + dt.timedelta(days=60)).isoformat():
                    meta.setdefault("done", {})[str(court)] = today.isoformat()          # a past General Court's record is complete
        if not args.skip_photos:
            update_photos(run, members)
    except FetchError as e:
        run.problem(f"the Legislature’s website could not be read ({e}); kept the saved votes")
    finally:
        save_members(run, members)
        finish(run, meta, members)
    return run


def public_config(meta: dict) -> dict:
    return {"dnames": meta.get("dnames", {}), "officeLabel": "State House office",
            "memberLink": {"h": "Legislature page", "s": "Legislature page"}}


def finish(run: Run, meta: dict, members: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    names = {}
    for m in sorted(members.values(), key=lambda m: m.get("since", "")):
        for court, d in (m.get("dist") or {}).items():
            names[f"{m['ch']}{d}"] = f"{m.get('dname') if d == m.get('d') else d} District"
    meta["dnames"] = dict(sorted(names.items()))
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
