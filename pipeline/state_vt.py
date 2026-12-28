"""Vermont General Assembly connector for the state legislatures pages.

Official sources, all on legislature.vermont.gov. No key is needed. The site's robots.txt asks for 30 seconds between
requests and rules out four addresses: the roll call, detailed status and bills-introduced feeds behind the bill pages
(/bill/loadBillRollCalls/, /bill/loadBillRollCallDetails/, /bill/loadBillDetailedStatus/, /bill/loadBillsIntroduced/).
This page waits 31 seconds between requests and never reads those addresses.

  /house/service/{year}/journal and /senate/service/{year}/journal: each chamber's daily Journals for a biennium, where
      {year} is the biennium's second year (2026 for 2025-2026).
  The Journals (PDF): every roll call, with the question, the result, the printed Yeas and Nays, and each member's vote.
      The House prints each member as "Name of Town" under yes, no, or absent with leave; the Senate prints surnames under
      yes, no, or absent or not voting.
  /people/loadAll/{year}/House and /Senate: the members of each biennium (district, town, party), including members who
      left, with the reason and the date. Each member's own page (/people/single/{year}/{id}) adds their email and phone.
  /bill/loadBillActs/{year}/regular and /bill/loadBillsVetoed/{year}: the bills that became law (with the Act number) and
      the bills the governor vetoed.
  /bill/status/{year}/{bill}: each bill's title and last recorded action.

A vote is published when every name on it matches one member, the names add up to the printed Yeas and Nays, and every
member serving that day is named. Anything that does not check out is held back, tried again on later runs and listed on
the page.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import io
import json
import logging
import re
import time
import unicodedata

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://legislature.vermont.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"
# robots.txt rules these out; the page never asks for them.
BLOCKED = ("/bill/loadBillDetailedStatus/", "/bill/loadBillRollCalls/", "/bill/loadBillRollCallDetails/", "/bill/loadBillsIntroduced/")

CONFIG = {
    "st": "VT", "slug": "vermont", "name": "Vermont", "body": "Vermont General Assembly", "capital": "Montpelier",
    # 109 House districts and 16 Senate districts, drawn separately and known by name (Chittenden-2, Windsor). Many House
    # districts elect two representatives; Senate districts elect one to three senators.
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 30, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 150,
              "district": "House district"},
    },
    "districts": 109,
    # A General Assembly sits for two years. The one elected in 2024 took office Jan. 8, 2025; the one elected Nov. 3, 2026
    # takes office Wednesday, Jan. 6, 2027 (the Wednesday after the first Monday of January). Until then, the members
    # elected in 2024 are serving.
    "term": {"start": "2025-01-08", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "slow_site": True,          # 30 seconds between requests, as the Legislature's robots.txt asks
    "zooms": [
        ["Burlington area", [-73.32, 44.38, -73.02, 44.62]],
        ["Chittenden County", [-73.40, 44.22, -72.80, 44.70]],
        ["Montpelier and Barre", [-72.70, 44.12, -72.40, 44.34]],
        ["Rutland area", [-73.10, 43.48, -72.80, 43.75]],
        ["Brattleboro and Bennington", [-73.30, 42.72, -72.45, 43.05]],
        ["Upper Valley", [-72.60, 43.55, -72.15, 43.85]],
        ["St. Albans and Franklin County", [-73.25, 44.75, -72.55, 45.02]],
        ["Northeast Kingdom", [-72.45, 44.30, -71.46, 45.02]],
    ],
    "words": {"X": "Absent or not voting", "A": "Abstained"},
    "credit": {"h": "Vermont House of Representatives", "s": "Vermont Senate"},          # under each official portrait
    "tally": [["X", "absent or not voting"], ["A", "abstained"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/bill/search/2026",
        "voter_lookup": "https://mvp.vermont.gov/",
        "boundaries": "https://sos.vermont.gov/elections/election-info-resources/reapportionment/",
        "elections": "https://sos.vermont.gov/elections/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='50'"},
    "about": {
        "sources": "Votes: the House and Senate Journals of the <a href=\"https://legislature.vermont.gov/\" rel=\"noopener\">Vermont General "
                   "Assembly</a>, which record every roll call with each member’s vote. Members, bills and Acts: the same website. "
                   "District map: the U.S. Census Bureau’s copy of the House and Senate districts. Address lookup: the U.S. Census Bureau "
                   "geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Vermont has 109 House districts and 16 Senate districts, known by name (Chittenden-2, Windsor). Many House districts "
                     "elect two representatives, and Senate districts elect one to three senators. The House and Senate districts are drawn "
                     "separately, so your address has one House district and one Senate district. Use the House and Senate buttons above "
                     "the map to switch maps. Near a district line, check the "
                     "<a href=\"https://mvp.vermont.gov/\" rel=\"noopener\">My Voter Page</a>.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Absent or not voting:</b> the House Journal lists the member as absent with leave of "
                 "the House and not voting; the Senate Journal lists the senator as absent or not voting, which includes the senator "
                 "presiding. <b>Not in office:</b> the member was not serving when the vote happened. Most votes in Vermont are taken by "
                 "voice; a roll call is taken when members ask for the yeas and nays. "
                 "<b>Third reading:</b> the vote that advances a bill to its final reading in that chamber. <b>Passage:</b> the "
                 "chamber passes the bill. <b>Proposal of amendment:</b> a change one chamber proposes to the other chamber’s bill. "
                 "<b>Concur:</b> agree with the other chamber’s changes. <b>Committee of Conference report:</b> the version a committee "
                 "of both chambers wrote to settle their differences. <b>Veto override:</b> needs a two-thirds vote in each chamber. "
                 "<b>Suspending the rules</b> needs a three-quarters vote. Where a vote needed more than a majority, the vote says how "
                 "many yes votes the Journal records as required.",
        "listed": "Every roll call recorded in the House and Senate Journals since January 2025 on a bill, resolution or other "
                  "question: passage, amendments, concurrence, conference reports, veto overrides and votes on procedure. Not listed: "
                  "votes taken by voice, which have no member-by-member record, and the Senate’s votes on the governor’s nominees. "
                  "Committee votes are not included.",
        "who": "Party is shown as the Legislature lists it; some members were elected as the nominee of two parties "
               "(for example Progressive/Democrat).",
    },
}

CODE = {"h": "House", "s": "Senate"}
SEATS = {"h": 150, "s": 30}
PARTY = {"Democrat": "D", "Democratic": "D", "Republican": "R", "Independent": "I"}
DELAY = 31.0                          # seconds between requests (robots.txt: Crawl-delay 30)
BUDGET_MINUTES = 20                   # Vermont's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95                      # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
MAX_FAILURES = 4                      # consecutive failed requests before the site is left alone for the day
DETAILS_PER_RUN = 6                   # members' own pages (email, phone, portrait) read again per run, oldest first (about monthly)
PHOTO_SIZE = (208, 256)
BILLS_PER_RUN = 12                    # bill pages read again per run, oldest first
JOURNALS_PER_RUN = 12                 # Journals read again per run when the Legislature has posted a corrected copy
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FIRST_YEAR = 2025                     # the first biennium shown: 2025-2026
KEY_STEP = re.compile(r"^(Passage|Third reading|Concurrence|Conference report|Veto override|Adoption)\b")
AMEND = re.compile(r"^(Amendment|Committee amendment|Proposal of amendment)\b")

# Seat changes the member lists do not date (see EDITING.md). The lists give the day a member left ("Resigned June 19,
# 2025"); a member appointed to fill a seat is counted from the first roll call that names them, and the day they took
# the oath is kept here, from the Journals, by the Legislature's person ID ("leg": the biennium's first year, 2025 unless
# given). "from": the first day of service; "to": the last.
CHANGES = [
    {"id": "41827", "from": "2026-01-06"},          # Rep. Lueders of Lincoln (Addison-4), seated Jan. 6, 2026
    {"id": "41882", "from": "2026-01-06"},          # Rep. Hoyt of Hartford (Windsor-4), seated Jan. 6, 2026
    {"id": "41956", "from": "2026-01-07"},          # Rep. Valorie Taylor of Mendon (Rutland-11), seated Jan. 7, 2026
    {"id": "43013", "from": "2026-02-24"},          # Rep. Brigham of St. Albans Town (Franklin-8), seated Feb. 24, 2026
    {"id": "43336", "from": "2026-04-01"},          # Rep. Long of Milton (Chittenden-Franklin), seated April 1, 2026
    {"id": "43427", "from": "2026-04-09"},          # Rep. Soucy of Barre Town (Washington-Orange), seated April 9, 2026
    {"id": "43533", "from": "2026-04-16"},          # Rep. Scully of Burlington (Chittenden-18), seated April 16, 2026
    {"id": "41884", "from": "2025-12-16"},          # Sen. Morley of Orleans, oath Dec. 16, 2025 (Senate Journal, Jan. 6, 2026)
    {"id": "41940", "from": "2026-01-06"},          # Sen. Benson of Orange, oath and seated Jan. 6, 2026
]


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def ap(iso: str) -> str:
    """'2026-06-02' -> 'June 2, 2026'"""
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def biennium_of(year: int) -> int:
    """2025 and 2026 -> 2025 (the 2025-2026 biennium)."""
    return year if year % 2 else year - 1


def url_year(first: int) -> int:
    """The Legislature's addresses name a biennium by its second year: 2025-2026 -> 2026."""
    return first + 1


def session_of(first: int) -> str:
    return f"{first}rs"


def term_start(first: int) -> str:
    """A biennium begins the Wednesday after the first Monday of January of an odd year: Jan. 8, 2025; Jan. 6, 2027."""
    d = dt.date(first, 1, 1)
    monday = d + dt.timedelta(days=(0 - d.weekday()) % 7)
    return (monday + dt.timedelta(days=2)).isoformat()


def term_end(first: int) -> str:
    return (dt.date.fromisoformat(term_start(first + 2)) - dt.timedelta(days=1)).isoformat()


def current_first(today: dt.date) -> int:
    f = biennium_of(today.year)
    return f if today.isoformat() >= term_start(f) else f - 2


KINDS = {"H": "H.", "S": "S.", "JRH": "J.R.H.", "JRS": "J.R.S.", "HCR": "H.C.R.", "SCR": "S.C.R.", "HR": "H.R.", "SR": "S.R.", "PR": "PR."}


def parse_bill(text: str):
    """'H.454', 'H. 454', 'H 454', 'S.71', 'J.R.S. 56', 'H.C.R. 12', 'S.R. 17', 'PR.2', 'Prop. 2', 'Proposal 2' ->
    'H454', 'S71', 'JRS56', 'HCR12', 'SR17', 'PR2'."""
    t = squeeze(text).upper()
    t = re.sub(r"^(?:PROP(?:OSAL)?\.?)\s*", "PR ", t)
    t = re.sub(r"[.\s]", "", t)
    m = re.fullmatch(r"(JRH|JRS|HCR|SCR|HR|SR|PR|H|S)0*(\d{1,4})", t)
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    """'H454' -> 'H.454', 'JRS56' -> 'J.R.S.56', 'PR2' -> 'PR.2', as the Legislature writes them."""
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{KINDS.get(m.group(1), m.group(1))}{m.group(2)}" if m else key or ""


def bill_url(key: str, session: str) -> str:
    return f"{SITE}/bill/status/{url_year(int(session[:4]))}/{bill_label(key)}"


def year_of(session: str) -> int:
    return int(session[:4])


def session_key(session: str) -> str:
    return session[:4] if session.endswith("rs") else session


SESSION_HINT = "a year like 2027 (either year of a biennium: 2025 and 2026 are the 2025-2026 General Assembly)"
BILL_EXAMPLES = "H.454, S.71, J.R.S.56, PR.2"


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year of the 2025-2026 biennium) -> '2025rs'."""
    v = str(value or "").strip().lower()
    if not v:
        return session_of(biennium_of(added.year))
    m = re.fullmatch(r"(\d{4})(rs)?", v)
    return session_of(biennium_of(int(m.group(1)))) if m else None


def vote_session(year: str) -> str | None:
    """For a single roll call in highlights.yml ("House 2026-05-29 #1"): 2026 -> '2025rs'."""
    return highlight_session(year, dt.date.today())


VOTE_EXAMPLE = "House 2026-05-29 #2  or  Senate 2025-06-16 #1"


def vote_ref(text: str) -> str | None:
    """For a single roll call in highlights.yml. The Journals do not number roll calls, so a roll call is named by its
    chamber, the date of the day's Journal and its place among that day's roll calls: "House 2026-05-29 #2" is the second
    roll call printed in the House Journal of May 29, 2026."""
    m = re.fullmatch(r"\s*(house|senate)\s+(\d{4})-(\d{1,2})-(\d{1,2})\s*#?\s*(\d+)\s*", text, re.I)
    if not m:
        return None
    try:
        day = dt.date(int(m.group(2)), int(m.group(3)), int(m.group(4)))
    except ValueError:
        return None
    ch = "h" if m.group(1).lower() == "house" else "s"
    return f"{session_of(biennium_of(day.year))}-{ch}-{day:%Y%m%d}-{int(m.group(5))}"


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def district_key(name: str, ch: str) -> str:
    """The Legislature's district name -> the Census Bureau's (the map's key). House names are the same in both
    ('Chittenden-2', 'Windsor-Orange-1'); Senate: 'Chittenden-Southeast District' -> 'Chittenden South East',
    'Grand Isle District' -> 'Grand Isle'."""
    n = re.sub(r"\s+District$", "", squeeze(name), flags=re.I)
    if ch == "s":
        n = n.replace("-", " ").replace("Southeast", "South East")
    return n


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = -99.0
        self.failures = 0
        self.requests = 0
        self.dir = data / "states" / "vt"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Vermont): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        """One page or file, 31 seconds after the last one (the Legislature's robots.txt asks for 30). Consecutive failures
        are counted, so a site that is down is left alone for the rest of the run."""
        if any(b in url for b in BLOCKED):
            raise FetchError(f"the Legislature's robots.txt rules out {url}")
        if self.failures >= MAX_FAILURES:
            raise FetchError("legislature.vermont.gov did not answer earlier in this run")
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

    def json(self, url: str):
        d = json.loads(self.get(url))
        return d.get("data", d) if isinstance(d, dict) else d

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60 or self.failures >= MAX_FAILURES


def pdf_pages(raw: bytes) -> list[str]:
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)          # it notes every unusual font
    return [p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages]


def text_of(page: str) -> str:
    """A web page's text."""
    page = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", page)
    return squeeze(htmllib.unescape(re.sub(r"<[^>]+>", " ", page)))


DATE_WORDS = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})", re.I)


def date_in(text: str) -> str:
    """'Resigned Jan. 6, 2026' -> '2026-01-06'; '' when there is none."""
    m = DATE_WORDS.search(text or "")
    if not m:
        return ""
    mon = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(m.group(1)[:3].lower()) + 1
    try:
        return dt.date(int(m.group(3)), mon, int(m.group(2))).isoformat()
    except ValueError:
        return ""


# ---------------------------------------------------------------- members

def member_id(ch: str, name: str) -> str:
    return f"{ch}-" + re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")


def phone_of(raw) -> str:
    d = re.sub(r"\D", "", str(raw or ""))
    return f"({d[:3]}) {d[3:6]}-{d[6:10]}" if len(d) == 10 else squeeze(raw)


def update_members(run: Run, meta: dict) -> tuple[dict, list]:
    """Everyone who has served since January 2025, from the Legislature's member lists for each biennium. Returns the
    members by id and the bienniums whose members are listed."""
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    by_pid = {m["pid"]: m for m in members.values()}
    now = current_first(run.today)
    listed = []
    for first in range(FIRST_YEAR, now + 1, 2):
        if first < now and (meta.get("done") or {}).get(str(first)) and any(str(first) in m.get("dist", {}) for m in members.values()):
            listed.append(first)          # a past biennium's list does not change
            continue
        rows = {}
        try:
            for ch in "hs":
                rows[ch] = run.json(f"{SITE}/people/loadAll/{url_year(first)}/{CODE[ch]}")
        except (FetchError, ValueError) as e:
            if first == now and first > FIRST_YEAR and not any(str(first) in m.get("dist", {}) for m in members.values()):
                print(f"  the {first}-{first + 1} members are not listed yet ({e})", flush=True)
                continue
            run.problem(f"the {first}-{first + 1} member lists could not be read ({e}); kept the saved members")
            if any(str(first) in m.get("dist", {}) for m in members.values()):
                listed.append(first)
            continue
        if sum(not squeeze(r.get("TerminationReason")) for r in rows["h"]) < SEATS["h"] * 0.9 or \
                sum(not squeeze(r.get("TerminationReason")) for r in rows["s"]) < SEATS["s"] * 0.9:
            run.problem(f"the {first}-{first + 1} member lists name too few members; kept the saved members")
            if any(str(first) in m.get("dist", {}) for m in members.values()):
                listed.append(first)
            continue
        listed.append(first)
        for ch in "hs":
            if first == now:
                roster_check.listed(run, ch, [(district_key(squeeze(r.get("District")), ch), f"{squeeze(r.get('FirstName'))} {squeeze(r.get('LastName'))}")
                                              for r in rows[ch] if squeeze(r.get("LastName")) and not squeeze(r.get("TerminationReason"))])
            for r in rows[ch]:
                pid = squeeze(r.get("PersonID"))
                last, firstname = squeeze(r.get("LastName")), squeeze(r.get("FirstName"))
                if not pid or not last:
                    continue
                suffix = squeeze(r.get("NameSuffix"))
                name = f"{firstname} {last}" + (f" {suffix}" if suffix else "")
                m = by_pid.get(pid)
                if not m:
                    mid = member_id(ch, f"{firstname} {last}")
                    while mid in members and members[mid].get("pid") != pid:
                        mid += "-2"
                    m = members.setdefault(mid, {"id": mid, "pid": pid, "first_seen": run.today.isoformat()})
                    by_pid[pid] = m
                party = squeeze(r.get("Party"))
                m.update({"ch": ch, "name": name, "last": last, "first": firstname, "party": PARTY.get(party, party)})
                y = str(first)
                m.setdefault("dist", {})[y] = district_key(squeeze(r.get("District")), ch)
                m.setdefault("dname", {})[y] = squeeze(r.get("District"))
                m.setdefault("town", {})[y] = squeeze(r.get("Town"))
                reason = squeeze(r.get("TerminationReason"))
                m.setdefault("ended", {})[y] = date_in(reason) if reason else ""
                if reason and not date_in(reason):
                    run.problem(f"{name} ({CODE[ch]}) is listed as “{reason}” with no date; add their last day to CHANGES in pipeline/state_vt.py")
                    m["ended"][y] = term_start(first)
                m.setdefault("bienniums", [])
                if first not in m["bienniums"]:
                    m["bienniums"] = sorted(m["bienniums"] + [first])
                if first == now or not m.get("url"):
                    m["url"] = f"{SITE}/people/single/{url_year(first)}/{pid}"
    print(f"Vermont members listed for: {', '.join(f'{f}-{f + 1}' for f in listed) or 'none'}", flush=True)
    return members, listed


def update_details(run: Run, members: dict, now: int) -> None:
    """Email, phone and portrait address from each current member's own page: new members first, then those whose portrait
    address is not known yet, then the oldest-read, a few per run. The portrait itself is saved by update_photos."""
    month = (run.today - dt.timedelta(days=30)).isoformat()
    due = sorted((m for m in members.values() if m.get("current") and ((m.get("details_read") or "") < month or "photo_src" not in m)),
                 key=lambda m: (bool(m.get("details_read")), "photo_src" in m, m.get("details_read") or ""))
    for m in due[:DETAILS_PER_RUN if getattr(run.args, "max_details", None) is None else run.args.max_details]:
        if run.out_of_time():
            break
        try:
            page = run.get(m["url"])
        except FetchError as e:
            print(f"  {m['name']}'s page could not be read ({e})", flush=True)
            continue
        t = text_of(page)
        email = re.search(r"Email Address\s+([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,})", t)
        phone = re.search(r"Phone\s+(\(?\d{3}\)?[\s.-]*\d{3}[\s.-]*\d{4})", t)
        m["email"] = email.group(1) if email else ""
        m["phone"] = phone_of(phone.group(1)) if phone else ""
        img = re.search(r'<img[^>]*class="profile-photo"[^>]*src="([^"]+)"', page) or re.search(r'<img[^>]*src="([^"]+)"[^>]*class="profile-photo"', page)
        # Portraits are under /Documents/Legislators/; a member without one gets the site's generic /images/profile.png.
        path = img.group(1).strip() if img else ""
        m["photo_src"] = (SITE + path.replace(" ", "%20")) if path.startswith("/Documents/") else ""
        m["details_read"] = run.today.isoformat()


def update_photos(run: Run, members: dict) -> None:
    """Each current member's official portrait (its address read from their own page), saved again when it changes."""
    for m in sorted(members.values(), key=lambda m: m["id"]):
        src = m.get("photo_src", "")
        if m.get("details_read") and not src:
            # No portrait posted (the page shows the generic silhouette): drop any picture saved before.
            (run.dir / "photos" / f"{m['id']}.jpg").unlink(missing_ok=True)
            m.pop("photo_saved", None)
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


def set_terms(members: dict, listed: list, now: int, first_named: dict) -> None:
    """Each member's days of service: the biennium, cut short on the day the member list gives ("Resigned June 19, 2025"),
    and, for a member appointed during it, starting on the day in CHANGES or else the first roll call that names them."""
    change = {(c["id"], c.get("leg", FIRST_YEAR)): c for c in CHANGES}
    for m in members.values():
        terms = []
        for first in sorted(int(y) for y in m.get("dist", {})):
            if first not in listed:
                continue
            c = change.get((m["pid"], first), {})
            start = term_start(first)
            late = first_named.get(f"{first}:{m['id']}")
            span = first_named.get(f"{first}:{m['ch']}")
            if c.get("from"):
                start = c["from"]
            elif late and late.get("late"):
                start = late["date"]
            elif not late and span:
                # Not named on any roll call so far: appointed after the last one (every roll call names every member).
                start = (dt.date.fromisoformat(span["last"]) + dt.timedelta(days=1)).isoformat()
            end = c.get("to") or m.get("ended", {}).get(str(first)) or (term_end(first) if first < now else None)
            if end and end < start:
                continue          # resigned before taking office (Rep.-elect Brown, Dec. 13, 2024)
            d = m["dist"][str(first)]
            if terms and terms[-1]["d"] == d and terms[-1]["to"] and (dt.date.fromisoformat(terms[-1]["to"]) + dt.timedelta(days=1)).isoformat() == start:
                terms[-1].update({"to": end, "leg": first})          # re-elected to the same seat: one term, now in this biennium
            else:
                terms.append({"d": d, "from": start, "to": end, "leg": first})
        m["terms"] = terms
        last = terms[-1] if terms else None
        m["current"] = bool(last and last["to"] is None and last["leg"] == max(listed))
        m["d"] = last["d"] if last else ""
        m["since"] = next((t["from"] for t in reversed(terms) if t["d"] == m["d"]), "") if terms else ""
        m["since_exact"] = bool(m["since"]) and any(c.get("from") == m["since"] for (pid, _), c in change.items() if pid == m["pid"])
        m["leader"], m["role"] = None, ""
        if m["current"]:
            m.pop("left", None)
        else:
            m["left"] = last["to"] if last else ""


def save_members(run: Run, members: dict) -> None:
    keep = [m for m in members.values() if m.get("terms")]
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(keep, key=lambda m: (m["ch"], m.get("d", ""), m.get("since", ""), m["id"]))},
               pretty=True)


def serving(members: dict, ch: str, date: str) -> list[dict]:
    return [m for m in members.values() if m.get("ch") == ch and any(t["from"] <= date <= (t["to"] or "9999") for t in m.get("terms") or [])]


def district_on(m: dict, date: str) -> str:
    return next(t["d"] for t in m["terms"] if t["from"] <= date <= (t["to"] or "9999"))


# ---------------------------------------------------------------- the Journals

PARSE_VERSION = 8          # raise when the way Journals are read changes: saved Journals are read again, JOURNALS_PER_RUN a day
SPEAKER_VOTES = re.compile(r"Rep\.\s+([A-Z][A-Za-z'’\-]+(?:\s[A-Z][A-Za-z'’\-]+)?)\s+of\s+([A-Z][A-Za-z .'’\-]+?)\s+had\s+(\d+)\s+votes")
JOURNAL_LINK = re.compile(r'href="(/Documents/(\d{4})/Docs/JOURNAL/([hs]j)(\d{6})\.pdf)(?:\?(\d+))?"')
PAGE_HEAD = re.compile(r"^\s*(?:\d+\s+JOURNAL OF THE (?:HOUSE|SENATE)|[A-Z]+DAY,\s+[A-Z]+\s+\d{1,2},\s+\d{4}\s+\d+|JOURNAL OF THE (?:HOUSE|SENATE)"
                       r"|Printed on 100% Recycled Paper)\s*$", re.M)
BILL_LINE = re.compile(r"^\s*(J\.\s?R\.\s?H|J\.\s?R\.\s?S|H\.\s?C\.\s?R|S\.\s?C\.\s?R|H\.\s?R|S\.\s?R|PR|H|S)\.\s?(\d{1,4})\.?\s*$", re.M)
# The printed result of a roll call: "..., was decided in the affirmative. Yeas, 125. Nays, 10." (House), "..., was decided in the
# affirmative, on a roll, Yeas 28, Nays 0." (Senate), or after a motion "Which was agreed to, on a roll call, Yeas 26, Nays 3."
# The Senate Journal also prints the step itself with the tally: "the recommendation of amendment was agreed to, and third
# reading of the bill was ordered, on a roll call, Yeas 29, Nays 0", "the bill was read the third time and passed in
# concurrence, on a roll call, ...", "Was confirmed by the Senate on a roll call, ..." (r3: only with "on a roll call", so a
# vote by division, which has no names, is never taken for one).
ANCHOR = re.compile(r"(?:was\s+decided\s+in\s+the\s+(?P<r1>affirmative|negative)|Which\s+was\s+(?P<r2>agreed|disagreed|not\s+agreed)\s+to"
                    r"|(?P<r3>\b(?:was|were)\s+(?:collectively\s+)?(?:agreed|disagreed|not\s+agreed)\s+to|\bwas\s+(?:ordered|refused)"
                    r"|\b(?:passed|adopted)(?:\s+in\s+concurrence(?:\s+with\s+(?:a\s+)?proposals?\s+of\s+amendment)?)?"
                    r"|\b(?:Was|Were)\s+confirmed\b[^.;]{0,200}?)(?=,?\s*on\s+(?:a\s+)?roll))"
                    r"(?:,?\s*on\s+(?:a\s+)?roll(?:\s+call)?(?:\s+pursuant\s+to\s+[^,]{0,80})?)?[,.]?\s*Yea?s[,.]?\s*(?P<y>\d+)\s*[,.]?\s*Nays[,.]?\s*(?P<n>\d+)\.?"
                    r"(?P<req>\s*\([^()]*?required[^()]*?\))?", re.S | re.I)
MOVED = re.compile(r"(?:Senators?|Reps?\.)\s+[A-Z][A-Za-z'’\-\s]{0,80}?(?:\s+of\s+[A-Z][A-Za-z .'’\-]*?)?,?\s+moved\s+", re.S)
# Another member presiding in the Speaker's place: 'Rep. Surprenant of Barnard presiding.' or 'Rep. Houghton of Essex
# Junction called the House to order.' until 'Speaker presiding.' or 'the Speaker called the House to order'.
PRESIDE = re.compile(r"(?:Rep\.\s+([A-Z][A-Za-z'’\-]+(?:,?\s+[A-Z][A-Za-z'’.\-]+)*\s+of\s+[A-Z][A-Za-z .'’\-]+?)|(Speaker))"
                     r"\s+(?:presiding\.|called\s+the\s+House\s+to\s+order)")
TIE = re.compile(r"equally\s+divided|(?:President|Lieutenant\s+Governor)\s+(?:voted|cast)", re.I)
LIST_HEAD = re.compile(r"(?:Those\s+(?:Senators\s+|members\s+)?|The\s+(?:Senator|member)\s+)(?:who\s+)?(?P<what>voted\s+in\s+the\s+affirmative|voted\s+in\s+the\s+negative|"
                       r"absent[^:]{0,80}?|present[^:]{0,80}?|not\s+voting[^:]{0,60}?|excused[^:]{0,60}?|abstaining)\s*(?:(?:are|were|was|is)\s*)?:", re.I)
NOMINATION = re.compile(r"\bnominations?\b|\bappointments?\b|\bconsent\s+to\s+the\b", re.I)
# A question about the item being taken up ("Shall the bill pass?", "... the report of the Committee of Conference?") is
# about the bill whose number heads the item; a question that names its own subject (a contested election report) is not.
ABOUT_ITEM = re.compile(r"\b(?:the|this|said)\s+(?:bill|resolution|joint\s+resolution|concurrent\s+resolution|proposal)\b|"
                        r"Committee\s+of\s+Conference|\bamend|\bconcur|\bthird\s+time|\bthird\s+reading|\bthe\s+Senate\s+Resolution\b|"
                        r"\bnotwithstanding|\bfurther\s+proposal", re.I)
NAMED_BILL = re.compile(r"\b(?:(House|Senate)\s+[Bb]ill\s+(?:No\.\s*)?(\d{1,4})|(J\.\s?R\.\s?[HS]|H\.\s?C\.\s?R|S\.\s?C\.\s?R|H|S)\.\s?(\d{1,4}))\b")


def journal_index(run: Run, first: int, ch: str) -> dict:
    """The Journals posted for a biennium: {'hj250108': {'url': ..., 'stamp': ...}}. A stamp marks a corrected copy."""
    page = run.get(f"{SITE}/{'house' if ch == 'h' else 'senate'}/service/{url_year(first)}/journal")
    out = {}
    for path, y, kind, day, stamp in JOURNAL_LINK.findall(page):
        if kind[0] != ch or int(y) != url_year(first):
            continue
        out[f"{kind}{day}"] = {"url": SITE + path, "stamp": stamp or ""}
    return out


def journal_date(name: str) -> str:
    return f"20{name[2:4]}-{name[4:6]}-{name[6:8]}"


def clean(text: str) -> str:
    return PAGE_HEAD.sub("", text)


RESULT_SAID = re.compile(r"Which\s+was\s+(?:agreed|disagreed|not\s+agreed)\s+to|was\s+decided\s+in\s+the\s+(?:affirmative|negative)|"
                         r"Thereupon,", re.I)


def motion(text: str, at: int, reach: int) -> str:
    """The motion a result answers: the last 'Senator X moved ...' or 'Rep. X moved ...' before it, with no other result
    or step in between. An amendment's own text ('... be amended as follows: ...') is left to the Journal."""
    win = text[max(0, at - reach):at]
    moved = [m for m in MOVED.finditer(win)]
    if not moved or RESULT_SAID.search(win, moved[-1].end()):
        return ""
    q = re.sub(r",?\s*which$", "", squeeze(win[moved[-1].start():]).rstrip(" ,."))
    cut = re.search(r"\b(?:to\s+read\s+)?as\s+follows\s*:", q)
    if cut:
        q = q[:cut.start()].rstrip(" ,") + " (the text is in the Journal)"
    elif len(q) > 500:
        q = q[:500].rsplit(" ", 1)[0] + " … (the full text is in the Journal)"
    return q + "."


def parse_journal(pages: list[str], ch: str) -> list[dict]:
    """Every roll call in a day's Journal: its question (or motion), result, printed Yeas and Nays, the bill it was about
    (the closest item heading before it), the page, and the raw text of each list of names."""
    text, starts = "", []
    for p in pages:
        starts.append(len(text))
        text += clean(p) + "\n"
    out = []
    anchors = list(ANCHOR.finditer(text))
    for i, a in enumerate(anchors):
        end = anchors[i + 1].start() if i + 1 < len(anchors) else len(text)
        heads = [h for h in LIST_HEAD.finditer(text, a.end(), end)]
        if not heads or heads[0].start() - a.end() > 1500 or not re.search(r"affirmative", heads[0].group("what"), re.I):
            continue          # a result printed without its roll call
        parts = []
        for j, h in enumerate(heads):
            stop = heads[j + 1].start() if j + 1 < len(heads) else min(end, h.end() + 6000)
            what = squeeze(h.group("what")).lower()
            key = "Y" if "affirmative" in what else "N" if "negative" in what else "A" if "abstain" in what else "X"
            if j and key == "Y":
                break          # the next roll call's lists
            parts.append({"mark": key, "head": what, "text": text[h.end():stop]})
        before = text[max(0, a.start() - 1500):a.start()]
        act = ""
        if a.group("r3"):
            # The Senate's own wording: the question, when it is printed ("the pending question, Shall ...?, was agreed
            # to"), else the sentence that reports the step ("The bill was read the third time and passed.").
            verb = squeeze(a.group("r3"))
            win = before[-700:]
            cuts = [m.end() for m in re.finditer(r"Thereupon,\s*|(?<![A-Z][a-z])(?<![A-Z])[.:”?]\s+(?=[A-Z])", win)]
            said = squeeze(win[cuts[-1]:] if cuts else "")
            q_at = [m for m in re.finditer(r"question,\s*", said)]
            q = squeeze(said[q_at[-1].end():]).rstrip(", ") if q_at else ""
            if not q.endswith("?") or len(q) > 600:
                q = (said.rstrip(", ") + " " + verb).strip() + "."
                low = fold(said + " " + verb)
                if re.search(r"\bconfirmed\b", fold(verb)):
                    q = "The nomination was confirmed."          # a vote on the governor's nominee (not listed)
                elif re.search(r"\bthird reading\b", low[-160:]) and re.search(r"ordered|refused", verb):
                    act = "Third reading"
                elif re.search(r"concurrence", verb):
                    act = "Concurrence"
                elif verb.startswith("passed"):
                    act = "Passage"
                elif verb.startswith("adopted"):
                    act = "Adoption"
                elif re.search(r"(?:recommendations?|proposals?)\s+of\s+amend|\bamend", low[-200:]):
                    act = "Committee amendment" if re.search(r"recommend|committee", low[-200:]) else "Amendment"
            r = "negative" if re.search(r"disagreed|not\s+agreed|refused", verb) else "affirmative"
        elif a.group("r1"):
            q_at = [m for m in re.finditer(r"question,\s*", before)]
            q = squeeze(before[q_at[-1].end():]).rstrip(", ") if q_at else ""
            if not q.endswith("?") or len(q) > 600:
                q = motion(text, a.start(), 600)          # "Senator Heffernan moved to commit the bill ..., which was decided in the negative"
            r = a.group("r1").lower()
        else:
            q = motion(text, a.start(), 60000)          # the motion, however long the amendment it prints
            r = "affirmative" if a.group("r2").lower() == "agreed" else "negative"
        if not q:
            q = "The question is not printed with this roll call."
        bills = [b for b in BILL_LINE.finditer(text, 0, a.start())]
        bill, named = None, NAMED_BILL.search(q)
        proposal = re.search(r"\bProposal\s+(\d{1,2})\s+(?:for|of|to)\s+(?:the\s+)?amend", q)
        if proposal:
            bill = parse_bill(f"PR.{proposal.group(1)}")          # a proposal to amend the Vermont Constitution
        elif named:
            bill = parse_bill(f"{named.group(1)[0]}.{named.group(2)}" if named.group(1) else f"{named.group(3)}.{named.group(4)}")
        elif bills and ABOUT_ITEM.search(q) and not NOMINATION.search(q):
            b = bills[-1]
            bill = parse_bill(f"{b.group(1)}.{b.group(2)}")
        page = max(k for k, s in enumerate(starts) if s <= a.start()) + 1
        tail = text[heads[-1].end():min(end, heads[-1].end() + 1500)]
        chair = [m for m in PRESIDE.finditer(text, 0, a.start())]
        presiding = squeeze(chair[-1].group(1)) if chair and chair[-1].group(1) else ""
        out.append({"q": q[:1].upper() + q[1:], "act": act, "r": r, "Y": int(a.group("y")), "N": int(a.group("n")),
                    "req": squeeze(a.group("req") or "").strip("() "), "bill": bill, "page": page,
                    "nomination": (bool(NOMINATION.search(q)) and not bill) or q == "The nomination was confirmed.",
                    "tie": bool(TIE.search(before[-400:]) or TIE.search(tail[:600])), "presiding": presiding,
                    "parts": parts, "before": squeeze(before[-600:])})
    return out


def update_journals(run: Run, first: int, meta: dict) -> dict:
    """Read the Journals posted since the last run, and those the Legislature has corrected since they were read."""
    session = session_of(first)
    path = run.dir / "rollcalls" / f"{session}.json"
    doc = read_json(path, {}) or {}
    saved = doc.get("journals", {})
    if doc.get("version") != PARSE_VERSION:
        for j in saved.values():
            j["stamp_read"] = None          # read again with the new reader (from the saved copy when there is one)
    try:
        posted = {**journal_index(run, first, "h"), **journal_index(run, first, "s")}
    except FetchError as e:
        run.problem(f"the {first}-{first + 1} Journal lists could not be read ({e}); kept the saved roll calls")
        return saved
    new = sorted(k for k in posted if k not in saved)
    again = sorted((k for k in posted if k in saved and saved[k].get("stamp_read") != posted[k]["stamp"]),
                   key=lambda k: saved[k].get("read") or "")[:JOURNALS_PER_RUN]
    for name in new + again:
        if run.out_of_time():
            run.problem(f"{len([k for k in new if k not in saved])} new Journals were left for the next run: out of time")
            break
        url = posted[name]["url"] + (f"?{posted[name]['stamp']}" if posted[name]["stamp"] else "")
        try:
            pages = pdf_pages(run.get(url, binary=True))
        except FetchError as e:
            print(f"  Journal {name} could not be read ({e})", flush=True)
            continue
        except Exception as e:          # a damaged PDF
            run.problem(f"Journal {name} could not be read as a PDF ({e})")
            continue
        rcs = parse_journal(pages, name[0])
        saved[name] = {"url": posted[name]["url"], "stamp": posted[name]["stamp"], "stamp_read": posted[name]["stamp"],
                       "read": run.today.isoformat(), "date": journal_date(name), "ch": name[0], "rc": rcs}
        # The Speaker's election (by ballot): "it appeared that Rep. Krowinski of Burlington had 111 votes and ...".
        votes = SPEAKER_VOTES.findall(clean("\n".join(pages)).replace("\n", " ")) if name[0] == "h" else []
        if votes and re.search(r"elected\s+Speaker", " ".join(pages)):
            who = max(votes, key=lambda v: int(v[2]))
            saved[name]["speaker"] = f"{squeeze(who[0])} of {squeeze(who[1])}"
        if not re.search(r"journal", " ".join(pages[:1]), re.I):
            run.problem(f"Journal {name} does not look like a Journal; check {posted[name]['url']}")
    doc = {"version": PARSE_VERSION, "journals": dict(sorted(saved.items()))}
    write_json(path, doc, pretty=True)
    n = sum(len(j["rc"]) for j in saved.values())
    print(f"Vermont {first}-{first + 1}: {len(saved)} Journals read, {n} roll calls", flush=True)
    return saved


# ---------------------------------------------------------------- names

def house_keys(m: dict, first: int) -> list[str]:
    """How the House Journal writes a member: 'Arsenault of Williston'; 'Morgan, L. of Milton' where two share a surname
    and town."""
    town = m.get("town", {}).get(str(first), "")
    last = m["last"]
    return [f"{last} of {town}", f"{last}, {m.get('first', '')[:1]}. of {town}"]


def norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", s).strip()


def squash(s: str) -> str:
    """Letters only, lower case: 'Morgan, L. of Milton' -> 'morganlofmilton'. The Journal's spacing varies."""
    return re.sub(r"[^a-z]", "", fold(s))


PARTIAL = re.compile(r"^[A-Z][A-Za-z'\- ,.]{0,30}\sof(?:\s+[A-Z][A-Za-z'.\-]*){0,2}$")
CONT = re.compile(r"^[A-Z][A-Za-z'.\-]*(?:\s+[A-Z][A-Za-z'.\-]*){0,2}$")


def split_house(text: str, keys: dict, last: bool) -> tuple[list[str], str]:
    """One list of names from the House Journal -> member ids, or ([], reason). The Journal prints names in three columns
    ('Arsenault of Williston'); a name too long for its column wraps ('Burkhardt of South' / 'Burlington'), and at the foot
    of a column it continues at the top of the same column on the next page, which the PDF's text gives later. An asterisk
    marks a member who gave a written vote explanation. The last list of a roll call ends where the names stop."""
    def pieces(x: str) -> list[str]:
        """A line the PDF's text runs together from two columns: 'Goslant of Northfield Nielsen of Brandon', or the end of a
        wrapped name and the next name: 'Town White of Bethel'."""
        if squash(x) in keys:
            return [x]
        w = x.split(" ")
        for i in range(1, len(w)):
            left, rest = " ".join(w[:i]), " ".join(w[i:])
            named = squash(left) in keys
            if not named and not (CONT.match(left) and " of " not in f" {left} "):
                continue
            more = pieces(rest)
            # After a whole name, the rest may be a name that wraps; after the end of a wrapped name, only whole names.
            if squash(rest) in keys or more != [rest] or (named and PARTIAL.match(rest)):
                return [left] + more
        return [x]

    lines = [norm(x.replace("*", " ")) for x in text.split("\n")]
    lines = [p for x in lines if x for p in pieces(x)]
    if lines and re.match(r"None\b", lines[0], re.I):
        return [], ""
    ids, dangling, prev = [], [], None
    for x in lines:
        sx = squash(x)
        if sx in keys:
            ids.append(keys[sx])
            prev = None
            continue
        if CONT.match(x) and " of " not in f" {x} ":
            cands = ([prev] if prev else []) + [d for d in dangling if d is not prev]
            hit = next((d for d in cands if squash(d + " " + x) in keys), None)
            if hit:
                ids.append(keys[squash(hit + " " + x)])
                dangling.remove(hit)
                prev = None
                continue
            if last and not dangling:
                break
            return [], f"the name “{x}” in the Journal’s list matches no member"
        if PARTIAL.match(x) and not re.match(r"(?:Rep|Sen|Senator|Representative)\b", x):
            dangling.append(x)
            prev = x
            continue
        if last:
            break
        return [], f"the name “{x[:40]}” in the Journal’s list matches no member"
    if dangling:
        return [], f"the name “{dangling[0]}” in the Journal’s list matches no member"
    return ids, ""


def split_senate(text: str) -> tuple[list[str], list[str]]:
    """'Beck, Bongartz, Brennan, ..., Williams.' -> surnames, and those marked '(presiding)'. 'None.' -> []."""
    # A list whose closing period the Journal left out ('... was: Morley' then the heading 'Adjournment') ends at the
    # line break before a line that is not part of a list (no comma, no closing period).
    text = re.sub(r"(?<=[A-Za-z])[ \t]*\n[ \t]*(?=[^,\n]*[A-Za-z]\s*\n)(?![^\n]*[.,]\s*\n)", ".\n", text.replace("*", ""), count=1)
    t = norm(text)
    m = re.match(r"(.*?)\.(?:\s|$)", t + " ") if not re.match(r"none\b", t, re.I) else None
    if not m:
        return [], []
    body = m.group(1)
    names, presiding = [], []
    for part in re.split(r",\s*|\s+and\s+", body):
        part = part.strip()
        if not part:
            continue
        p = re.match(r"(.+?)\s*\((presiding)\)$", part)
        if p:
            part = p.group(1)
            presiding.append(part)
        names.append(part)
    return names, presiding


def match_house(rc: dict, members: dict, first: int, speaker: str = "") -> tuple[dict, list, str]:
    """A House roll call's lists -> {member id: mark}, the Speaker when presiding and not listed, or the reason it does not
    check out."""
    pool = [m for m in members.values() if m.get("ch") == "h" and str(first) in m.get("dist", {})]
    keys, twice = {}, set()
    for m in pool:
        for k in map(squash, house_keys(m, first)):
            if k in keys and keys[k] != m["id"]:
                twice.add(k)
            keys[k] = m["id"]
    keys = {k: v for k, v in keys.items() if k not in twice}
    pos = {}
    parts = rc["parts"]
    for n, part in enumerate(parts):
        mark = part["mark"]
        ids, why = split_house(part["text"], keys, n == len(parts) - 1)
        if why:
            return {}, [], why
        for i in ids:
            if i in pos:
                return {}, [], f"{members[i]['name']} is listed twice"
            pos[i] = mark
    y, n = sum(c == "Y" for c in pos.values()), sum(c == "N" for c in pos.values())
    if (y, n) != (rc["Y"], rc["N"]):
        return {}, [], f"{y} yeas and {n} nays were read from the Journal’s lists, which print Yeas, {rc['Y']}. Nays, {rc['N']}"
    # A member presiding in the Speaker's place is not listed.
    pr = keys.get(squash(rc.get("presiding") or "")) if rc.get("presiding") else None
    if pr and pr not in pos:
        pos[pr] = "X"
        return pos, [pr], ""
    # The Speaker usually presides and does not vote; the Journal then does not list her.
    sp = keys.get(squash(speaker)) if speaker else None
    if sp and sp not in pos:
        pos[sp] = "X"
        return pos, [sp], ""
    return pos, [], ""


def match_senate(rc: dict, members: dict, first: int) -> tuple[dict, list, str]:
    """A Senate roll call's lists -> {member id: mark}, the presiding senators, or the reason it does not check out."""
    pool = [m for m in members.values() if m.get("ch") == "s" and str(first) in m.get("dist", {})]
    pos, presiding = {}, []
    for part in rc["parts"]:
        mark = part["mark"]
        if True:
            names, pres = split_senate(part["text"])
            for sur in names:
                k = re.sub(r"[^a-z]", "", fold(sur))
                hits = [m for m in pool if re.sub(r"[^a-z]", "", fold(m["last"])) == k]
                if len(hits) > 1:
                    hits = [m for m in hits if any(t["from"] <= rc["date"] <= (t["to"] or "9999") for t in m.get("terms") or [])] or hits
                if len(hits) != 1:
                    return {}, [], f"the name {sur} in the Journal matches {len(hits) or 'no'} senators"
                if hits[0]["id"] in pos:
                    return {}, [], f"{hits[0]['name']} is listed twice"
                pos[hits[0]["id"]] = mark
                if sur in pres:
                    presiding.append(hits[0]["id"])
    y, n = sum(c == "Y" for c in pos.values()), sum(c == "N" for c in pos.values())
    if (y, n) != (rc["Y"], rc["N"]):
        return {}, [], f"{y} yeas and {n} nays were read from the Journal’s lists, which print Yeas {rc['Y']}, Nays {rc['N']}"
    return pos, presiding, ""


# ---------------------------------------------------------------- bills

BILLS_VERSION = 1


def update_bills(run: Run, first: int, journals: dict, meta: dict) -> dict:
    """Each bill with a roll call: its title and last recorded action from its page, and whether it became law (the Acts)
    or was vetoed. A bill's page is read when it first has a roll call, and again about weekly while the biennium lasts."""
    session = session_of(first)
    path = run.dir / "bills" / f"{session}.json"
    doc = read_json(path, {}) or {}
    bills = doc.get("bills", {}) if doc.get("version") == BILLS_VERSION else {}
    y = url_year(first)
    over = run.today.isoformat() > term_end(first)
    acts, vetoed = {}, set()
    day = run.today.isoformat()
    if (meta.get("acts_read") or {}).get(session) != day:
        try:
            for r in run.json(f"{SITE}/bill/loadBillActs/{y}/regular"):
                k = parse_bill(squeeze(r.get("BillNumber")))
                if k and squeeze(r.get("ActNo")):
                    acts[k] = {"act": squeeze(r.get("ActNo")), "title": squeeze(r.get("Title"))}
            for r in run.json(f"{SITE}/bill/loadBillsVetoed/{y}"):
                k = parse_bill(squeeze(r.get("BillNumber") or r.get("BillSortNumber")))
                if k:
                    vetoed.add(k)
            meta.setdefault("acts", {})[session] = acts
            meta.setdefault("vetoed", {})[session] = sorted(vetoed)
            meta.setdefault("acts_read", {})[session] = day
        except (FetchError, ValueError) as e:
            print(f"  the list of Acts could not be read ({e}); kept the saved one", flush=True)
    acts = (meta.get("acts") or {}).get(session, {})
    vetoed = set((meta.get("vetoed") or {}).get(session, []))
    wanted = sorted({rc["bill"] for j in journals.values() for rc in j["rc"] if rc.get("bill")})
    week = (run.today - dt.timedelta(days=7)).isoformat()
    new = [k for k in wanted if k not in bills]
    due = sorted((k for k in wanted if k in bills and not over and not bills[k].get("final") and (bills[k].get("read") or "") < week),
                 key=lambda k: bills[k].get("read") or "")[:BILLS_PER_RUN]
    for k in new + due:
        if run.out_of_time():
            break
        try:
            page = run.get(bill_url(k, session))
        except FetchError as e:
            print(f"  bill {bill_label(k)} could not be read ({e})", flush=True)
            if "HTTP 404" in str(e):
                bills.setdefault(k, {"title": "", "read": day})
            continue
        bills[k] = read_bill_page(page) | {"read": day}
    for k in wanted:
        b = bills.setdefault(k, {"title": "", "read": ""})
        if not b.get("title") and acts.get(k, {}).get("title"):
            b["title"] = acts[k]["title"]
        b.update(bill_status(k, b, acts.get(k), k in vetoed, over))
    write_json(path, {"version": BILLS_VERSION, "bills": dict(sorted(bills.items()))}, pretty=True)
    return bills


def read_bill_page(page: str) -> dict:
    """A bill's page: 'H.454 (Act 73) An act relating to ... Rep. ... 6/16/2025 - House message: Governor approved bill on
    July 1, 2025 Sponsor(s) ...'."""
    title = ""
    m = re.search(r'<h3[^>]*class="[^"]*\bcharge\b[^"]*"[^>]*>(.*?)</h3>', page, re.S)
    if m:
        title = squeeze(htmllib.unescape(re.sub(r"<[^>]+>", " ", m.group(1))))
    t = text_of(page)
    last = re.search(r"Last Recorded Action\s+(House|Senate|Governor|)\s*(\d{1,2}/\d{1,2}/\d{4})\s*-\s*(.+?)\s+(?:Bill/Resolution Text|Committee|Detailed Status|Fiscal)", t)
    action = {"ch": last.group(1), "date": last.group(2), "text": squeeze(last.group(3))} if last else {}
    act = re.search(r"\(Act\s+(\d+)\)", t)
    return {"title": title, "last": action, "act_page": act.group(1) if act else ""}


def bill_status(key: str, b: dict, act: dict | None, vetoed: bool, over: bool) -> dict:
    """What happened to a bill: an Act; vetoed; adopted (resolutions); or the last recorded action."""
    last = (b.get("last") or {}).get("text", "")
    n = (act or {}).get("act") or b.get("act_page")
    if n:
        how = " (became law without the governor’s signature)" if re.search(r"without\s+(?:the\s+)?(?:Governor'?s\s+)?signature", last, re.I) \
            else " (passed over the governor’s veto)" if re.search(r"notwithstanding|over\s+(?:the\s+)?(?:Governor'?s\s+)?veto|veto\s+overrid", last, re.I) \
            else ""
        return {"status": f"Became law: Act {n}{how}", "chapter": f"Act {n}", "passed": True, "over": True, "final": True}
    if vetoed:
        sustained = re.search(r"sustain", last, re.I)
        return {"status": "Vetoed by the governor" + ("; the veto was sustained" if sustained else ""), "chapter": "",
                "passed": True, "over": bool(sustained or over), "final": bool(sustained or over)}
    if key[:2] in ("JR", "HC", "SC", "HR", "SR") and re.search(r"\badopted\b", last, re.I):
        both = key[:2] in ("JR", "HC", "SC") and not re.search(r"in\s+concurrence", last, re.I)
        return {"status": "Adopted" + (" by one chamber" if both else ""), "chapter": "", "passed": not both, "over": not both or over,
                "final": not both or over}
    if over:
        return {"status": "Did not become law" if key[0] in "HS" and key[1:2].isdigit() else "Not adopted", "chapter": "",
                "passed": False, "over": True, "final": True}
    when = (b.get("last") or {}).get("date", "")
    return {"status": f"{last}" + (f" ({when})" if when else "") if last else "", "chapter": "", "passed": False,
            "over": False, "final": False}


# ---------------------------------------------------------------- votes

def step(q: str) -> str:
    """The question as the Journal prints it -> a short label."""
    t = fold(q)
    if re.search(r"notwithstanding the governor", t):
        return "Veto override"
    if re.search(r"\bsuspend\b.*\brules\b|\brules be suspended\b", t):
        return "Suspend the rules"          # also "... suspended to permit consideration of the Committee of Conference report"
    if re.search(r"committee of conference", t):
        return "Conference report"
    if re.search(r"\breconsider", t):
        return "Reconsideration"
    if re.search(r"\b(?:re)?commit(?:ted)?\b", t):
        return "Commit to committee"
    if re.search(r"\baccept\b.*\breport\b", t):
        return "Committee report"
    if re.search(r"\blie\b|\btable\b", t):
        return "Lay on the table"
    if re.search(r"\badopt\b.*\bresolution\b|\bresolution\b.*\badopted\b", t):
        return "Adoption"
    if re.search(r"\bconcur\b.*\bfurther proposal", t):
        return "Concurrence with further amendment"
    if re.search(r"\bconcur", t):
        return "Concurrence"
    if re.search(r"\bamend", t):
        if re.search(r"recommended by the committee|\bcommittee on\b", t) and \
                not re.search(r"\b(?:recommended|offered) by (?:senator|rep)|\bmoved\b", t):
            return "Committee amendment"          # not a member's amendment to the committee's
        if re.search(r"propose to the (?:house|senate)", t):
            return "Proposal of amendment"
        return "Amendment"
    if re.search(r"\bthird time\b|\bthird reading\b|\badvance", t):
        return "Third reading"
    if re.search(r"\bresolution\b|\badopt\b", t):
        return "Adoption"
    if re.search(r"\bpass\b", t):
        return "Passage"
    return ""


RESULTS = {"Veto override": ("Overridden", "Sustained"), "Committee report": ("Accepted", "Rejected"), "Amendment": ("Adopted", "Rejected"), "Committee amendment": ("Adopted", "Rejected"),
           "Proposal of amendment": ("Adopted", "Rejected"), "Conference report": ("Adopted", "Rejected"), "Adoption": ("Adopted", "Rejected"),
           "Concurrence": ("Concurred", "Rejected"), "Concurrence with further amendment": ("Concurred", "Rejected")}


def result_of(act: str, r: str) -> str:
    yes, no = RESULTS.get(act, ("Passed", "Failed"))
    return yes if r == "affirmative" else no


def needed_note(req: str, ch: str) -> str:
    """'2/3 of 135 votes - 90 Yeas - required to override.' -> a sentence."""
    m = re.search(r"(2/3|3/4)\s+of\s+(\d+)\s+votes?\s*-\s*(\d+)\s+Yeas", req or "")
    if not m:
        return ""
    share = "two-thirds" if m.group(1) == "2/3" else "three-quarters"
    return f"This motion needed {share} of the {'representatives' if ch == 'h' else 'senators'} voting: {m.group(3)} of {m.group(2)}."


def update_votes(run: Run, first: int, journals: dict, bills: dict, members: dict, meta: dict, speakers: dict) -> None:
    session = session_of(first)
    vdir = run.dir / "votes" / session
    vdir.mkdir(parents=True, exist_ok=True)
    held = {k: h for k, h in (meta.get("held") or {}).items() if h.get("session") != session}
    written = set()
    for name, j in sorted(journals.items()):
        ch, date = j["ch"], j["date"]
        for k, rc in enumerate(j["rc"], 1):
            if rc.get("nomination"):
                continue          # the Senate's votes on the governor's nominees are not listed
            vid = f"{session}-{ch}-{date.replace('-', '')}-{k}"
            src = f"{j['url']}#page={rc['page']}"
            label = f"{CODE[ch]} Journal, {ap(date)}, roll call {k}"
            rc = dict(rc, date=date)
            if ch == "h":
                pos, presiding, why = match_house(rc, members, first, speakers.get(first, ""))
            else:
                pos, presiding, why = match_senate(rc, members, first)
            if not why:
                pool = serving(members, ch, date)
                ids = {m["id"] for m in pool}
                gone = [members[i]["name"] for i in pos if i not in ids]
                missing = [m for m in pool if m["id"] not in pos]
                if gone:
                    why = f"the Journal names {', '.join(gone)}, who was not serving that day by the member list"
                elif missing:
                    why = f"the Journal does not name {', '.join(m['name'] for m in missing)}, who was serving that day"
            if why:
                held[vid] = {"session": session, "ch": ch, "seq": k, "url": src, "why": why, "label": label}
                continue
            act = rc.get("act") or step(rc["q"])
            v = {"id": vid, "ch": ch, "session": session, "seq": k, "date": date, "time": "", "bill": rc.get("bill") or "", "bills": [],
                 "q": rc["q"], "act": act, "res": result_of(act, rc["r"]),
                 "tot": {"Y": rc["Y"], "N": rc["N"], "X": sum(c == "X" for c in pos.values()), "E": 0,
                         "A": sum(c == "A" for c in pos.values())},
                 "src": src, "pos": pos, "d": {i: district_on(members[i], date) for i in pos}}
            notes = []
            need = needed_note(rc.get("req", ""), ch)
            if need:
                notes.append(need)
            for i in presiding:
                notes.append(f"Senator {members[i]['last']} presided and is listed as not voting." if ch == "s" else
                             f"{members[i]['name']} presided in the Speaker’s place and did not vote; the Journal does not list the presiding "
                             f"member." if rc.get("presiding") else
                             f"The Speaker, {members[i]['name']}, presided and did not vote; the Journal does not list the Speaker.")
            if rc.get("tie"):
                notes.append("The Journal records that the presiding officer voted to break a tie; that vote is not counted in the "
                             "totals here. See the Journal.")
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
    print(f"Vermont {first}-{first + 1}: {len(written)} roll calls shown, {sum(h['session'] == session for h in held.values())} held back", flush=True)


def first_named(journals_by: dict, members: dict, speakers: dict) -> dict:
    """For each biennium, the first roll call (in each chamber) that names each member, and whether that member was not
    named on the chamber's first roll call of the biennium (an appointment during it); and, by "{first}:{ch}", the dates of
    the chamber's first and last roll calls."""
    out = {}
    for first, journals in journals_by.items():
        for name, j in sorted(journals.items()):
            for rc in j["rc"]:
                if rc.get("nomination"):
                    continue
                ch = j["ch"]
                if ch == "h":
                    pos, _, why = match_house(rc, members, first, speakers.get(first, ""))
                else:
                    pos, _, why = match_senate(dict(rc, date=j["date"]), members, first)
                if why:
                    continue
                span = out.setdefault(f"{first}:{ch}", {"first": j["date"], "last": j["date"]})
                span["last"] = j["date"]
                for i in pos:
                    key = f"{first}:{i}"
                    if key not in out:
                        out[key] = {"date": j["date"], "late": j["date"] > span["first"]}
    return out


def speakers_of(journals_by: dict) -> dict:
    """The Speaker elected for each biennium, as the House Journal writes the name ('Krowinski of Burlington')."""
    out = {}
    for first, journals in journals_by.items():
        for name, j in sorted(journals.items()):
            if j.get("speaker"):
                out[first] = j["speaker"]
    return out


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members, listed = update_members(run, meta)
    now = current_first(today)
    try:
        if not listed:
            run.problem("no member list yet; votes not read")
        else:
            firsts = sorted({biennium_of(int(s[:4])) for s in args.sessions} if getattr(args, "sessions", None) else
                            {f for f in listed if f == max(listed) or not (meta.get("done") or {}).get(str(f))})
            journals_by = {}
            for first in firsts:
                if run.out_of_time():
                    run.problem(f"the {first}-{first + 1} votes were not checked today: out of time")
                    continue
                journals_by[first] = update_journals(run, first, meta)
            # Terms first (an appointed member is counted from the first roll call that names them), then the votes.
            speakers = speakers_of(journals_by)
            set_terms(members, listed, now if now in listed else max(listed), first_named(journals_by, members, speakers))
            for first, sp in speakers.items():
                for m in members.values():
                    if m.get("ch") == "h" and str(first) in m.get("dist", {}) and squash(sp) in map(squash, house_keys(m, first)) \
                            and first == max(listed) and m.get("current"):
                        m["leader"], m["role"] = "h", "Speaker of the House"
            for first, journals in journals_by.items():
                bills = update_bills(run, first, journals, meta)
                update_votes(run, first, journals, bills, members, meta, speakers)
                if first < now and today.isoformat() > (dt.date.fromisoformat(term_end(first)) + dt.timedelta(days=60)).isoformat() \
                        and not any(h["session"] == session_of(first) for h in (meta.get("held") or {}).values()):
                    meta.setdefault("done", {})[str(first)] = today.isoformat()          # a past biennium's record is complete
            update_details(run, members, now)
            if not args.skip_photos:
                update_photos(run, members)
    except FetchError as e:
        run.problem(f"the Legislature’s website could not be read ({e}); kept the saved votes")
    finally:
        if not any(m.get("terms") for m in members.values()):
            set_terms(members, listed, now, {})
        save_members(run, members)
        finish(run, meta, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Vermont members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{sum(1 for m in members.values() if m.get('terms') and not m.get('current'))} former; {run.requests} requests", flush=True)
    return run


def public_config(meta: dict) -> dict:
    out = {"dnames": meta.get("dnames", {}), "officeLabel": "Phone listed by the Legislature",
           "memberLink": {"h": "Legislature page", "s": "Legislature page"}}
    day = (meta.get("last_checked") or "")[:10]
    if day and day < "2027-01-06":
        out["notice"] = ("Vermont’s new General Assembly, elected Nov. 3, 2026, takes office Jan. 6, 2027. Until then, this page shows "
                         "the lawmakers elected in 2024, who are still serving.")
    elif day and day < "2027-07-01":
        out["notice"] = ("Vermont’s new General Assembly took office Jan. 6, 2027. Votes before that day show the members of the "
                         "2025–2026 General Assembly who cast them; lawmakers who have since left are listed as former members.")
    return out


def finish(run: Run, meta: dict, members: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    names = {}
    for m in sorted(members.values(), key=lambda m: m.get("since", "")):
        for y, d in (m.get("dist") or {}).items():
            dn = (m.get("dname") or {}).get(y, d)
            names[f"{m['ch']}{d}"] = dn if m["ch"] == "s" else f"{dn} District"
    meta["dnames"] = dict(sorted(names.items()))
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
