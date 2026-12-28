"""Connecticut General Assembly connector for the state legislatures pages.

Official sources (no key needed):

  www.cga.ct.gov, the General Assembly's website (its robots.txt sets no pause; this waits a second between requests):
    votes     one PDF per floor roll call, usually posted the same day: /2026/VOTE/H/PDF/2026HV-00097-R00HB05001-HV.PDF.
              House records list surnames only; Senate records give each senator's district and full name.
    Journals  the official House and Senate Journals (/2026/jnl/h/pdf/2026HJL00423-R00-JNL.PDF), which say what each roll
              call was on and how it came out, and print the roll call again.
    towns     the House and Senate Clerks' seating charts (/hco/map/maps/SeatingMap2026.json): the towns of each district.
  ftp.cga.ct.gov, the General Assembly's public file server:
    lists     the file names of every vote record and Journal (the website does not list its folders)
    bills     /pub/data/bill_info.csv and bill_history.csv: titles, Statements of Purpose, act numbers and every action
  data.ct.gov, the state's open data portal: the General Assembly's Legislator Database (dataset rgw6-bpst), updated daily:
    district, party, Capitol office, phone, email and committees. It also holds home addresses, which are neither used nor saved.

The website's robots.txt closes the bill status pages, the member lists under /asp/menu/ and the official photos (/legpics/),
so none of them are read; bill status pages and member lists are only linked. Members' portraits come instead from the four
legislative caucus websites (www.housedems.ct.gov, www.cthousegop.com, senatedems.ct.gov, ctsenaterepublicans.com; see
ct_caucus.py), read about once a week, 3 seconds apart on each, and matched by chamber, district and last name.

www.cga.ct.gov sends its certificate without the intermediate certificate that links it to GoDaddy's root. Browsers fetch it
on their own; Python does not, so it is supplied from pipeline/certs/ (the site is still fully checked).

A vote is published when every name on its record matches one member serving that day, every member serving that day is on
it, and the marks add up to the record's totals. What it was on (passage, an amendment, a motion) and its outcome come from
that day's Journal, matched by time, totals and bill; the Journal's own copy of the roll call must agree name by name. Until
the Journal is out (the House's usually the next day, the Senate's can take weeks) the vote is shown with its totals and
says so. Anything that does not check out is held back, tried again on later runs and listed on the page.
"""
from __future__ import annotations

import csv
import datetime as dt
import html as htmlmod
import io
import json
import logging
import re
import ssl
import time
import unicodedata
from pathlib import Path

import ct_caucus
from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://www.cga.ct.gov"
FTP = "ftp://ftp.cga.ct.gov"
DATA = "https://data.ct.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"
CERT = Path(__file__).resolve().parent / "certs" / "godaddy-secure-g2.pem"

CONFIG = {
    "st": "CT", "slug": "connecticut", "name": "Connecticut", "body": "Connecticut General Assembly", "capital": "Hartford",
    # 151 House and 36 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 36, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 151,
              "district": "House district"},
    },
    "districts": 151,
    # The 2025-2026 session, and the 2027-2028 session, which opens Jan. 6, 2027, the day the members elected Nov. 3, 2026
    # take office (Conn. Const. art. III, secs. 2 and 10). Until then the official list, and this page, show the members
    # serving now.
    "term": {"start": "2026-11-04", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "zooms": [
        ["Hartford area", [-72.86, 41.62, -72.50, 41.90]],
        ["New Haven area", [-73.08, 41.22, -72.77, 41.42]],
        ["Bridgeport and Fairfield County", [-73.73, 41.00, -73.10, 41.35]],
        ["Waterbury area", [-73.15, 41.45, -72.90, 41.65]],
        ["New London and Norwich", [-72.30, 41.30, -71.95, 41.60]],
    ],
    "words": {"X": "Absent, not voting"},
    "credit": {"h": "Connecticut House Democratic and Republican caucuses", "s": "Connecticut Senate Democratic and Republican caucuses"},
    "tally": [["X", "absent and not voting"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/asp/cgabillstatus/cgabillstatus.asp?selBillType=Bill&which_year={session}&bill_num={bill}",
        "voter_lookup": "https://portaldir.ct.gov/sots/LookUp.aspx",
        "boundaries": SITE + "/",
        "elections": "https://portal.ct.gov/sots/election-services",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='09'"},
    "about": {
        "sources": "Votes: the General Assembly’s official record of each floor roll call, posted on <a href=\"https://www.cga.ct.gov/\" "
                   "rel=\"noopener\">cga.ct.gov</a> with every member’s vote, and the official House and Senate Journals, which say what each "
                   "roll call was on. Bills and members: the General Assembly’s own data files, and its Legislator Database on the state’s "
                   "<a href=\"https://data.ct.gov/\" rel=\"noopener\">open data portal</a>. District map: the U.S. Census Bureau’s copy of "
                   "Connecticut’s House and Senate districts. Address lookup: the U.S. Census Bureau geocoder. Members’ photos: the official portraits on the House "
                   "and Senate Democratic and Republican caucus websites (the General Assembly’s own website asks automated readers not to "
                   "copy the photos it posts).",
        "districts_title": "House and Senate districts",
        "districts": "Connecticut has 151 House districts and 36 Senate districts. They are drawn separately, so a House district and the "
                     "Senate district with the same number are different places. Your address has one representative and one senator. Use "
                     "the House and Senate buttons above the map to switch maps. Near a district line, check your voter record on the "
                     "Secretary of the State’s <a href=\"https://portaldir.ct.gov/sots/LookUp.aspx\" rel=\"noopener\">voter lookup</a>.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Absent, not voting:</b> the official record lists the member as absent and not voting. "
                 "<b>Not in office:</b> the member was not serving when the vote happened. <b>Passage:</b> a bill needs a majority of the "
                 "members voting; in the Senate, the Lieutenant Governor, who presides, can break a tie. Overriding a governor’s veto takes "
                 "two-thirds of the members of each chamber (101 representatives and 24 senators). <b>In concurrence:</b> the second "
                 "chamber passes the bill in the form the first chamber passed it, so it goes to the governor. <b>Amendment schedules</b> "
                 "are lettered A, B, C… in each chamber, with their LCO (drafting) number. <b>Consent calendar:</b> uncontested bills or "
                 "resolutions approved together with one roll call. <b>Statements of Purpose</b> are the General Assembly’s own "
                 "descriptions; they do not reflect amendments adopted on the floor.",
        "listed": "Every recorded floor roll call on a bill or resolution in the House and Senate since the 2025 session, special sessions "
                  "included: passage, amendments, consent calendars and motions about a bill. Not listed: votes taken by voice, which have "
                  "no member-by-member record (most amendments are decided that way); roll calls whose official record names no bill or "
                  "resolution, such as some appeals of the chair’s ruling; and roll calls cut short, which the chamber took again minutes "
                  "later because fewer than half the members had voted. Committee votes are not included yet.",
        "who": "Party is shown as the General Assembly’s Legislator Database lists it today, or as it listed the member when they left.",
    },
}

CODE = {"h": "House", "s": "Senate"}
PARTY = {"Democrat": "D", "Democratic": "D", "Republican": "R", "Independent": "I", "Unaffiliated": "U"}
DELAY = {"site": 1.0, "ftp": 1.0, "data": 1.0}          # seconds between requests (data.ct.gov's robots.txt asks for 1)
PHOTO_SIZE = (208, 256)
CAUCUS_DELAY = 3.2         # seconds between requests to each caucus website
BUDGET_MINUTES = 40        # Connecticut's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95           # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
MAX_FAILURES = 6           # consecutive failed requests before a site is left alone for the day
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
# What the build counts as a bill's main votes, and as votes about amendments.
KEY_STEP = re.compile(r"^(Passage|Final passage|Adoption of the resolution|Conference committee report|Veto override)\b")
AMEND = re.compile(r"^(House|Senate) Amendment\b|^Motion\b.*\bamendment\b")

# Seat changes in the 2025-2027 term (each checked against the official record; see EDITING.md). The Legislator Database
# lists only who serves today, so the members who left, and the day each member's service began or ended, are kept here.
# House roll calls name members by surname only, so these dates decide whose vote a name is.
TERM_2025 = "2025-01-08"
CHANGES = [
    # Senate District 21: Kevin Kelly resigned Jan. 7, 2025, before the term began; Jason Perillo won the special election of
    # Feb. 25, 2025 and was sworn in Feb. 28, 2025 (Senate Journal, Feb. 28, 2025).
    {"ch": "s", "d": "21", "name": "Jason Perillo", "from": "2025-02-28"},
    # House District 40: Christine Conley resigned Jan. 7, 2025; Dan Gaiewski took the oath Feb. 28, 2025.
    {"ch": "h", "d": "40", "name": "Dan Gaiewski", "from": "2025-02-28"},
    # House District 113: Jason Perillo served until he took his Senate seat on Feb. 28, 2025; Amy Romano took the oath
    # Apr. 25, 2025 (House Journal, Apr. 28, 2025).
    {"ch": "h", "d": "113", "name": "Jason Perillo", "last": "Perillo", "party": "R", "from": TERM_2025, "to": "2025-02-27"},
    {"ch": "h", "d": "113", "name": "Amy Romano", "from": "2025-04-25"},
    # House District 25: Robert Sanchez resigned Nov. 12, 2025 after his election as mayor of New Britain; Iris Sanchez took
    # the oath Jan. 13, 2026.
    {"ch": "h", "d": "25", "name": "Robert Sanchez", "last": "Sanchez", "first": "Robert", "party": "D", "from": TERM_2025, "to": "2025-11-11"},
    {"ch": "h", "d": "25", "name": "Iris Sanchez", "from": "2026-01-13"},
    # House District 139: Kevin Ryan died Nov. 23, 2025; Larry Pemberton took the oath Jan. 21, 2026.
    {"ch": "h", "d": "139", "name": "Kevin Ryan", "last": "Ryan", "first": "Kevin", "party": "D", "from": TERM_2025, "to": "2025-11-23"},
    {"ch": "h", "d": "139", "name": "Larry Pemberton", "from": "2026-01-21"},
]


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def ap(iso: str) -> str:
    """'2026-06-02' -> 'June 2, 2026'"""
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def parse_bill(text: str):
    """'HB 5001', 'H.B. No. 5001', 'House Bill 5001', 'HB05001', 'SJ 19', 'Senate Joint Resolution No. 19' -> 'HB5001', 'SJ19'."""
    t = squeeze(str(text or "")).upper().replace(".", "")
    t = re.sub(r"^(?:SUBSTITUTE FOR |SUB(?:STITUTE)? )", "", t)
    m = re.match(r"(HOUSE|SENATE) (JOINT RESOLUTION|RESOLUTION|BILL)\s*(?:NO\s*)?", t)
    if m:
        t = m.group(1)[0] + {"JOINT RESOLUTION": "J", "RESOLUTION": "R", "BILL": "B"}[m.group(2)] + " " + t[m.end():]
    m = re.fullmatch(r"([HS])\s?(B|J|JR|R)\s*(?:NO\s*)?0*(\d{1,5})", t)
    return f"{m.group(1)}{m.group(2)[0]}{int(m.group(3))}" if m else None


def bill_label(key: str) -> str:
    """'HB5001' -> 'HB 5001'"""
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key or ""


def year_of(session: str) -> int:
    return int(session[:4])


def session_key(session: str) -> str:
    """What promote.py writes as  session: …  ('2025rs' -> 2025, '2025s1' -> 2025s1)."""
    return session[:4] if session.endswith("rs") else session


SESSION_HINT = "a year like 2027, or a special session like 2025s1 (the year's first special session)"


def highlight_session(value, added: dt.date) -> str | None:
    v = str(value or "").strip().lower()
    if not v:
        return f"{added.year}rs"
    m = re.fullmatch(r"(\d{4})(rs|s\d)?", v)
    return (m.group(1) + (m.group(2) or "rs")) if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def padded(key: str) -> str:
    """'HB5001' -> 'HB05001' (the General Assembly's own form)."""
    m = re.fullmatch(r"([A-Z]+)(\d+)", key)
    return f"{m.group(1)}{int(m.group(2)):05d}" if m else key


def bill_url(key: str, session: str) -> str:
    """Bills: the official bill status page. Resolutions: their text, as introduced (the status page is for bills)."""
    y, m = year_of(session), re.fullmatch(r"([HS])([BJR])(\d+)", key or "")
    if not m:
        return ""
    if m.group(2) == "B":
        return f"{SITE}/asp/cgabillstatus/cgabillstatus.asp?selBillType=Bill&which_year={y}&bill_num={m.group(3)}"
    return f"{SITE}/{y}/TOB/{m.group(1).lower()}/pdf/{y}{m.group(1)}{m.group(2)}-{int(m.group(3)):05d}-R00-{m.group(1)}B.pdf"


def wednesday_after_first_monday(year: int, month: int) -> dt.date:
    d = dt.date(year, month, 1)
    return d + dt.timedelta(days=(0 - d.weekday()) % 7 + 2)


def term_start(year: int) -> str:
    """Members elected in November of an even year take office the Wednesday after the first Monday of January
    (Conn. Const. art. III, sec. 10): Jan. 8, 2025; Jan. 6, 2027."""
    return wednesday_after_first_monday(year + (year % 2 == 0), 1).isoformat()


def current_term(today: dt.date) -> str:
    """The day the term serving on this day began ('2026-12-09' -> '2025-01-08')."""
    y = today.year if today.year % 2 else today.year - 1
    while today.isoformat() < term_start(y):
        y -= 2
    return term_start(y)


def session_end(year: int) -> str:
    """Regular sessions end the Wednesday after the first Monday of June in odd years, of May in even years (art. III, sec. 2)."""
    return wednesday_after_first_monday(year, 6 if year % 2 else 5).isoformat()


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = {k: -99.0 for k in DELAY}
        self.failures = {k: 0 for k in DELAY}
        self.dir = data / "states" / "ct"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []
        self.caucus_last: dict = {}
        self.ctx = ssl.create_default_context()
        if CERT.exists():
            self.ctx.load_verify_locations(cafile=str(CERT))

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Connecticut): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        """One file, a second after the last one from the same server. Consecutive failures are counted, so a server that is
        down is left alone for the rest of the run."""
        kind = "ftp" if url.startswith("ftp:") else "data" if url.startswith(DATA) else "site"
        if self.failures[kind] >= MAX_FAILURES:
            raise FetchError(f"{url.split('/')[2]} did not answer earlier in this run")
        wait = self.last[kind] + DELAY[kind] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            # From GitHub's servers the FTP server often leaves a request hanging: give up on a try sooner and try more often.
            out = fetch(url, timeout=30 if kind == "ftp" else 120, tries=4 if kind == "ftp" else 2, binary=binary,
                        context=self.ctx if kind == "site" else None)
            self.failures[kind] = 0
            return out
        except FetchError:
            self.failures[kind] += 1
            raise
        finally:
            self.last[kind] = time.monotonic()

    def caucus_get(self, url: str, binary: bool = False):
        """A page or portrait from a caucus website, 3.2 seconds after the last request to the same one. Never the General
        Assembly's own website, whose robots.txt closes its photos."""
        host = url.split("/")[2].lower()
        if host.endswith("cga.ct.gov") or "/wp-admin/" in url or (host.endswith("cthousegop.com") and "/api/" in url):
            raise FetchError(f"not read: {url}")
        wait = self.caucus_last.get(host, -99.0) + CAUCUS_DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return fetch(url, timeout=60, tries=2, binary=binary)
        finally:
            self.caucus_last[host] = time.monotonic()

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures["site"] >= MAX_FAILURES)


def pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)          # it notes every unusual font
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)


def listing(text: str) -> dict:
    """An FTP folder listing ('12-09-26  03:00AM   520114 bill_info.csv') -> {name: 'date time size'}"""
    out = {}
    for line in (text or "").splitlines():
        p = line.split()
        if len(p) >= 4 and p[2].isdigit():
            out[p[3]] = " ".join(p[:3])
    return out


# ---------------------------------------------------------------- members

def words_of(name: str) -> list[str]:
    """'Pavalock-D'Amato' -> ['PAVALOCK', 'DAMATO']; 'KAVROS DEGRAW' -> ['KAVROS', 'DEGRAW']"""
    return re.sub(r"[^A-Z ]", "", fold(name).upper().replace("-", " ")).split()


def member_id(ch: str, name: str) -> str:
    return f"{ch}-" + re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")


def ordinal(d: str) -> str:
    n = int(d)
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def towns(description: str) -> str:
    """'<p><img …>Serving the Towns of Hartford and Wethersfield <br>Room: 3705, LOB</p>' -> 'Towns: Hartford and Wethersfield'"""
    t = squeeze(htmlmod.unescape(re.sub(r"<[^>]+>", " ", description or "")))
    m = re.search(r"Serving the Town(?:\(s\)|s)? of (.+?)(?:\s+Room:|$)", t)
    if not m:
        return ""
    places = m.group(1).strip(" ,.")
    return ("Towns: " if re.search(r",| and ", places) else "Town: ") + places


def read_towns(run: Run) -> dict:
    """{('h', '1'): 'Town: Hartford', ...} from the Clerks' seating charts (the newest one each Clerk has posted)."""
    out = {}
    for ch, folder in (("h", "hco"), ("s", "sco")):
        for y in range(run.today.year + 1, run.today.year - 3, -1):
            try:
                doc = json.loads(run.get(f"{SITE}/{folder}/map/maps/SeatingMap{y}.json"))
            except (FetchError, ValueError):
                continue
            for level in doc.get("levels") or []:
                for loc in level.get("locations") or []:
                    d = str(loc.get("id") or "").lstrip("0")
                    if d.isdigit() and towns(loc.get("description")):
                        out[(ch, d)] = towns(loc["description"])
            break
    return out


def update_members(run: Run) -> dict:
    """Today's members from the Legislator Database; the members who left, and seat changes, from CHANGES."""
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    today = run.today.isoformat()
    try:
        rows = json.loads(run.get(f"{DATA}/resource/rgw6-bpst.json?$limit=1000"))
    except (FetchError, ValueError) as e:
        run.problem(f"the Legislator Database could not be read ({e}); kept the saved members")
        return members
    seats = {ch: CONFIG["chambers"][ch]["seats"] for ch in "hs"}
    got = {"h": [], "s": []}
    for r in rows:
        ch = {"H": "h", "S": "s"}.get((r.get("office_code") or "").strip())
        d = str(int(r["dist"])) if str(r.get("dist") or "").strip().isdigit() else ""
        if ch and d and (r.get("last_name") or "").strip():
            got[ch].append((d, r))
    for ch in "hs":
        if len({d for d, _ in got[ch]}) < seats[ch] * 0.9:
            run.problem(f"only {len(got[ch])} {CODE[ch]} members could be read in the Legislator Database; kept the saved members")
            return members
    for ch in "hs":
        roster_check.listed(run, ch, [(d, " ".join(r.get(k) or "" for k in ("commonly_used_name", "first_name", "last_name"))) for d, r in got[ch]])
    try:
        place = read_towns(run)
    except FetchError:
        place = {}
    start = current_term(run.today)
    # Just after a term begins, a member who is new to the list took office that day, and one who is gone left the day before.
    fresh = run.today <= dt.date.fromisoformat(start) + dt.timedelta(days=45)
    listed = set()
    for ch in "hs":
        for d, r in got[ch]:
            first = squeeze(r.get("commonly_used_name") or r.get("first_name") or "")
            mi = squeeze(r.get("middle_initial") or "")
            last, suffix = squeeze(r["last_name"]), squeeze(r.get("suffix") or "")
            name = squeeze(" ".join([first, mi if ch == "s" else "", last, suffix]))
            mid = next((m["id"] for m in members.values() if m["ch"] == ch and m.get("d") == d and m.get("current") and words_of(m["last"]) == words_of(last)), None) \
                or member_id(ch, f"{first} {last}")
            m = members.setdefault(mid, {"id": mid, "ch": ch, "first_seen": today})
            listed.add(mid)
            change = next((c for c in CHANGES if c["ch"] == ch and c["d"] == d and words_of(c["name"])[-1:] == words_of(last)[-1:] and "to" not in c), None)
            since = change["from"] if change else m.get("since") or (start if fresh or not doc.get("members") else today)
            if m.get("d") and m["d"] != d:
                run.problem(f"{name} ({CODE[ch]}) is now listed for District {d}, not {m['d']}")
            email = squeeze(r.get("email") or "")
            office = [x for x in (squeeze(r.get("capitol_street_address") or "") + (f", Room {r['room_number'].strip()}" if (r.get("room_number") or "").strip() else ""),
                                  squeeze(r.get("capitol_city") or "")) if x]
            title = squeeze(r.get("title") or "").replace("Assstant", "Assistant")
            m.update({
                "name": name, "last": last, "first": first, "d": d, "party": PARTY.get(squeeze(r.get("party") or ""), squeeze(r.get("party") or "")),
                "county": place.get((ch, d), m.get("county", "")), "office": office, "phone": squeeze(r.get("capitol_phone") or ""),
                "email": email if "@" in email else "", "contact": email if email.startswith("https://") and "@" not in email else "",
                "committees": [x.strip() for x in (r.get("committee_member1") or "").split(";") if x.strip()],
                "given": squeeze(r.get("first_name") or ""),
                "role": title, "leader": "h" if title == "Speaker of the House" else "s" if title == "Senate President Pro Tempore" else None,
                "url": SITE + ("/asp/menu/hlist.asp" if ch == "h" else "/asp/menu/slist.asp"),
                "since": since, "since_exact": bool(change) or since == start, "current": True,
            })
            if m["role"] == "Senate President Pro Tempore":
                m["role"] = "President Pro Tempore of the Senate"
            m.pop("left", None)
            m["terms"] = [t for t in m.get("terms", []) if t.get("to")] + [{"d": d, "from": since, "to": None}]
            if m["party"] not in PARTY.values():
                run.problem(f"the party listed for {name} is new to this page: {m['party'] or 'none'}")
    # Members who left: those in CHANGES with an end date, and anyone no longer listed.
    for c in CHANGES:
        if "to" in c:
            mid = member_id(c["ch"], c["name"])
            m = members.setdefault(mid, {"id": mid, "ch": c["ch"], "first_seen": today})
            m.update({"name": c["name"], "last": c["last"], "first": c.get("first", c["name"].split()[0]), "d": c["d"], "party": c["party"],
                      "current": False, "left": c["to"], "since": c["from"], "terms": [{"d": c["d"], "from": c["from"], "to": c["to"]}],
                      "role": "", "leader": None, "email": "", "contact": "", "office": [], "phone": "", "committees": []})
            listed.add(mid)
    for m in members.values():
        if m["id"] not in listed and m.get("current"):
            m["current"], m["leader"], m["role"] = False, None, ""
            m["left"] = (dt.date.fromisoformat(start if fresh and m.get("since", "") < start else today) - dt.timedelta(days=1)).isoformat()
            for t in m.get("terms", []):
                t["to"] = t["to"] or m["left"]
            print(f"  {m['name']} ({CODE[m['ch']]} District {m['d']}) is no longer listed; marked as having left", flush=True)
    for ch in "hs":
        cur = [m for m in members.values() if m["ch"] == ch and m.get("current")]
        twice = sorted({m["d"] for m in cur if sum(x["d"] == m["d"] for x in cur) > 1}, key=int)
        if twice:
            run.problem(f"the Legislator Database lists two members for {CODE[ch]} District {', '.join(twice)}")
    save_members(run, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Connecticut members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former", flush=True)
    return members


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("since", ""), m["id"]))}, pretty=True)


def serving(members: dict, ch: str, date: str) -> list[dict]:
    """The members of a chamber serving on a day, each with the district they held."""
    out = []
    for m in members.values():
        if m["ch"] == ch:
            for t in m.get("terms") or []:
                if t["from"] <= date <= (t["to"] or "9999"):
                    out.append(m)
                    break
    return out


# ---------------------------------------------------------------- vote records

FILE = re.compile(r"(\d{4})([HS])V-(\d{5})-R00([A-Z]{2}\d{5})?(?:SS\d|VS\d)?-[HS]V\.PDF", re.I)
TOTALS = {"voting": r"Total Number Voting", "need": r"Necessary for (Passage|Adoption)(?:[^\n\d.]|\d+/\d+\w*)*", "Y": r"Those voting Yea", "N": r"Those voting Nay",
          "X": r"Those absent and not voting"}


def totals(text: str) -> dict | None:
    out = {}
    for k, pat in TOTALS.items():
        m = re.search(pat + r"\s*\.*\s*(\d+)", text)
        if not m:
            return None
        out[k] = int(m.group(m.lastindex))
        if k == "need":
            out["word"] = m.group(1)
    return out


def clock(text: str) -> str:
    """'4:32 p.m.' -> '16:32'"""
    m = re.search(r"(\d{1,2}):(\d\d)\s*([ap])\.?\s*m\.?", text or "", re.I)
    return f"{int(m.group(1)) % 12 + (12 if m.group(3).lower() == 'p' else 0):02}:{m.group(2)}" if m else ""


def house_entries(text: str) -> list[tuple[str, str]]:
    """The House list: [('Y', 'ALLIE-BRENNAN'), ('X', 'SANCHEZ, J.'), ('', 'VACANT'), ...]. Four columns run together on each
    line, so a line is split at each vote mark. Text that is neither a name after a mark nor VACANT comes back marked '?'."""
    out = []
    for line in text.splitlines():
        if not re.search(r"(?:(?<=\s)|^)[YNX](?=\s)|\bVACANT\b", line):
            continue
        parts = re.split(r"(?:(?<=\s)|^)([YNX])(?=\s)", line)
        for code, seg in [("", parts[0])] + [(parts[i], parts[i + 1]) for i in range(1, len(parts) - 1, 2)]:
            bits = [b.strip() for b in re.split(r"\s{2,}", seg.strip()) if b.strip()]
            for j, b in enumerate(bits):
                if b == "VACANT":
                    out.append(("", "VACANT"))
                else:
                    out.append((code if j == 0 and code else "?", b.replace("’", "'")))
    return out


def senate_entries(text: str) -> list[tuple[str, str, str]]:
    """The Senate list: [('Y', '1', 'JOHN W. FONFARA'), ('', '21', '') for a vacant seat, ...]. Each entry starts with a vote
    mark (Y, N, or A for absent) and a district number; the name runs to the next entry."""
    out = []
    for line in text.splitlines():
        if not re.match(r"\s*(?:[YNA]\s+)?\d{1,2}(?:\s+[A-Z]|\s*$)", line):
            continue
        marks = list(re.finditer(r"(?:(?<=\s)|^)(?:([YNA])\s+)?(\d{1,2})(?=\s|$)", line))
        for i, m in enumerate(marks):
            name = squeeze(line[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(line)])
            out.append(("X" if m.group(1) == "A" else m.group(1) or "", m.group(2), name.replace("’", "'")))
    return out


def roll_list(text: str) -> str:
    """The text after 'The following is the roll call vote:'."""
    m = re.search(r"The following is the roll call vote:?(.*)", text, re.S)
    return m.group(1) if m else ""


def parse_vote(text: str, ch: str) -> dict | None:
    """One vote record: its number, bill, date (month and day), clock time, label, totals and member list."""
    head = re.search(r"Vote for\s*([A-Z]{2})?-?\s*(\d+)?\s*(?:Roll Call|Sequence) Number\s*(\d+)\s*Taken on\s*(\d{1,2})/(\d{1,2})(.*)", text)
    tot = totals(text)
    if not head or not tot:
        return None
    rec = {"num": int(head.group(3)), "md": (int(head.group(4)), int(head.group(5))), "label": squeeze(head.group(6)),
           "time": clock(re.search(r"(?:roll call at|result of the vote at)\s*([\d:]+\s*[ap]\.?\s*m\.?)", text, re.I).group(1)) if re.search(r"(?:roll call at|result of the vote at)\s*([\d:]+\s*[ap]\.?\s*m\.?)", text, re.I) else "",
           "tot": tot, "doc": (head.group(1) or "") + (head.group(2) or "")}
    body = roll_list(text)
    rec["list"] = house_entries(body) if ch == "h" else senate_entries(body)
    return rec


def match_house(entries: list, members: dict, date: str) -> tuple[dict, dict, str]:
    """Each surname on a House record -> the one member of that name serving that day."""
    pool = serving(members, "h", date)
    pos, dist, used = {}, {}, set()
    vacant = sum(1 for c, n in entries if n == "VACANT")
    for code, name in entries:
        if name == "VACANT":
            continue
        surname, _, init = name.partition(", ")
        want = words_of(surname)
        hits = [m for m in pool if words_of(m["last"]) == want and (not init or init[0] in {fold(m.get(k) or "")[:1].upper() for k in ("first", "given")})]
        if len(hits) != 1:
            return {}, {}, f"the name {name} on the record matches {len(hits) or 'no'} {'member' if len(hits) == 1 else 'members'} serving that day"
        m = hits[0]
        if m["id"] in used:
            return {}, {}, f"{m['name']} is listed twice"
        used.add(m["id"])
        pos[m["id"]], dist[m["id"]] = code, next(t["d"] for t in m["terms"] if t["from"] <= date <= (t["to"] or "9999"))
    missing = [m["name"] for m in pool if m["id"] not in used]
    if missing:
        return {}, {}, f"the record does not list {', '.join(missing)}, who was serving that day"
    if len(entries) != CONFIG["chambers"]["h"]["seats"] or len(pool) + vacant != CONFIG["chambers"]["h"]["seats"]:
        return {}, {}, f"the record lists {len(entries)} seats ({vacant} vacant), and {len(pool)} members were serving that day"
    return pos, dist, ""


def match_senate(entries: list, members: dict, date: str) -> tuple[dict, dict, str]:
    """Each district and name on a Senate record -> the senator serving that district that day."""
    pool = {next(t["d"] for t in m["terms"] if t["from"] <= date <= (t["to"] or "9999")): m for m in serving(members, "s", date)}
    pos, dist, seen = {}, {}, set()
    for code, d, name in entries:
        d = str(int(d))
        if d in seen:
            return {}, {}, f"District {d} is listed twice"
        seen.add(d)
        m = pool.get(d)
        if not name:
            if m:
                return {}, {}, f"District {d} is listed as vacant, but {m['name']} was serving that day"
            continue
        if not m:
            return {}, {}, f"{name} is listed for District {d}, but no senator of that district was serving that day"
        printed, last = words_of(name), words_of(m["last"])
        if printed[-len(last):] != last:
            return {}, {}, f"{name} is listed for District {d}, which {m['name']} represented that day"
        if not code:
            return {}, {}, f"no vote is marked for {name}"
        pos[m["id"]], dist[m["id"]] = code, d
    if len(seen) != CONFIG["chambers"]["s"]["seats"]:
        return {}, {}, f"the record lists {len(seen)} districts, not {CONFIG['chambers']['s']['seats']}"
    return pos, dist, ""


def check_totals(pos: dict, tot: dict) -> str:
    got = {k: sum(1 for c in pos.values() if c == k) for k in "YNX"}
    if (got["Y"], got["N"], got["X"]) != (tot["Y"], tot["N"], tot["X"]) or tot["voting"] != tot["Y"] + tot["N"]:
        return (f"the names add up to {got['Y']} Yea, {got['N']} Nay and {got['X']} absent, but the record’s totals are "
                f"{tot['Y']}, {tot['N']} and {tot['X']}")
    return ""


# ---------------------------------------------------------------- Journals

JNL_VERSION = 11          # raise when the way Journals are read changes, so every Journal is read again
JNL_FILE = re.compile(r"(\d{4})([HS])JL0(\d\d)(\d\d)-R00(SS\d|VS\d)?-JNL\.PDF", re.I)
BILL_REF = re.compile(r"\b(?:(H|S)\.\s?(B|J|R)\.\s?No\.\s?(\d+)|(House|Senate) (Bill|Joint Resolution|Resolution) (?:No\.\s?)?(\d+))")
# A bill's heading where the Journal takes it up: "APPROPRIATIONS. Substitute for H.B. No. 5001 (RAISED) (File No. 528) …"
HEADING = re.compile(r"^(?:[A-Z][A-Z ,.'&()/-]*?\.\s+)?(?:Substitute for |Emergency Certified |Emergency Certification\.? )?(H|S)\.\s?(B|J|R)\.\s?No\.\s?(\d+)\b", re.M)
_WORDS = r"((?:not\s+)?(?:passed|past|pass|adopted|rejected|reject|defeated|lost|failed|carried|sustained|overruled|repassed|accepted|approved|confirmed|agreed to|ordered)(?:[^.]*?))"
_END = r"(?:(?<!\bNo)\.(?:\s|$)|(?=\s+The following is the roll call))"
_SAID = r"((?:[^.]|(?<=\bNo)\.|\.(?=\S))*?)"          # within one sentence ("No. 5001" is not its end)
RESULT = re.compile(r"On (?:a|the) roll call vote,?\s+" + _SAID + r"(?:\s+|(?<=[)\"]))(?:was|were)\s+" + _WORDS + _END, re.S | re.I)
RESULT_BARE = re.compile(r"On (?:a|the) roll call vote,?\s+" + _SAID + r"\s+" + _WORDS + _END, re.S | re.I)          # "… House Amendment Schedule "A" failed."


def ref_key(m: re.Match) -> str:
    if m.group(1):
        return f"{m.group(1)}{m.group(2)}{int(m.group(3))}"
    return m.group(4)[0] + {"Bill": "B", "Joint Resolution": "J", "Resolution": "R"}[m.group(5)] + str(int(m.group(6)))


def journal_blocks(text: str, ch: str) -> list[dict]:
    """Every roll call printed in a Journal: its time, totals, result sentence, the bill being taken up, and the names."""
    text = text.replace("“", '"').replace("”", '"').replace("’", "'")
    text = "\n".join(x for x in text.splitlines() if not re.search(r"JOURNAL OF THE (?:HOUSE|SENATE)|^\s*-\s*\d+\s*-\s*$", x))          # page headers
    src = text
    starts = [m.start() for m in re.finditer(r"(?:ordered the vote be taken by roll call at|The following is the result of the vote at)", text)]
    out = []
    for i, s in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        chunk = text[s:end]
        tot = totals(chunk[:1500])
        if not tot:
            continue
        flat = squeeze(chunk[:4000])
        res = RESULT.search(flat) or RESULT_BARE.search(flat)
        whole = re.search(r"On (?:a|the) roll call vote,?\s+" + _SAID + _END, flat)
        refs = list(HEADING.finditer(src, 0, s))
        lo = refs[-1].start() if refs else max(0, s - 30000)
        amends = list(AMD_REF.finditer(src, lo, s))
        offers = {m.group(2): m for m in OFFER.finditer(src, lo, s)}          # the last one offered under each letter
        said = squeeze(res.group(1)) if res else ""
        # The amendment this roll call decided, named as where it was offered (the result sentence sometimes misprints
        # its chamber or LCO number).
        sm = AMD_REF.match(fix_said(said))
        a = sm or (amends[-1] if amends and re.match(r"the amendment\b|it\b", said, re.I) else None)
        voice, offs = [], list(OFFER.finditer(src, lo, s))
        for k, o in enumerate(offs):
            upto = offs[k + 1].start() if k + 1 < len(offs) else s
            if re.search(r"On a voice vote,?\s+the\s+amendment\s+was\s+(?:adopted|rejected)", src[o.end():upto]):
                voice.append(o.group(2))
        if a:
            o = offers.get(a.group(2))
            amend = amendment(o, ch, (o.group(3) if o else None) or a.group(3)) if o else amendment(a, ch)
        else:
            amend = amendment(amends[-1], ch) if amends else ""
        if res and re.match(r"\s*In concur", flat[res.end():res.end() + 20]) and "concur" not in res.group(2).lower():
            res_more = " in concurrence"          # "… was passed. In concurrence with the House."
        else:
            res_more = ""
        out.append({"time": clock(chunk[:80]), "tot": tot, "said": said, "result": re.sub(r"^(?:(not )?)(past|pass|reject)\b", lambda x: (x.group(1) or "") + {"past": "passed", "pass": "passed", "reject": "rejected"}[x.group(2)],
                                                         squeeze(res.group(2)).lower()) + res_more if res else "",
                    "sentence": squeeze(whole.group(1)) if whole else "",
                    "text": squeeze(whole.group(1)) if whole and not res else "", "bill": ref_key(refs[-1]) if refs else "",
                    "amend": amend, "voice": voice, "said_lco": (sm.group(3) or "") if sm else "",
                    "list": roll_entries(roll_list(chunk), ch)})
    # A result sentence printed under one heading and its roll call under the next (2025 Senate Journal, May 8): join them.
    joined = []
    for i, b in enumerate(out):
        nxt = out[i + 1] if i + 1 < len(out) else None
        if b["sentence"] and not b["list"] and nxt and nxt["list"] and not nxt["sentence"]:
            nxt.update({k: b[k] for k in ("said", "result", "sentence", "text", "amend")})
            continue
        joined.append(b)
    return joined


def consent_items(text: str) -> list:
    """The bills and resolutions a Journal places on a consent calendar: one at a time ("… the bill was placed on the Consent
    Calendar No.1") or in a list ("The following bills were … placed on the Consent Calendar No. 1", then their headings)."""
    text = "\n".join(x for x in text.splitlines() if not re.search(r"JOURNAL OF THE (?:HOUSE|SENATE)|^\s*-\s*\d+\s*-\s*$|<<<PAGE", x))
    # One at a time: the sentence under the bill's own heading (not a list's opening sentence, and not "the vote on business
    # placed on the Consent Calendar", which follows whatever bill came last).
    plain = re.sub(r"The\s+following\s[^.]*?placed\s+on\s+the\s+Consent\s+Calendar|business\s+placed", " ", text, flags=re.I)
    heads = list(HEADING.finditer(plain))
    out = set()
    for i, h in enumerate(heads):
        upto = heads[i + 1].start() if i + 1 < len(heads) else len(plain)
        if re.search(r"placed\s+on\s+the\s+Consent\s+Calendar", plain[h.end():upto], re.I):
            out.add(f"{h.group(1)}{h.group(2)}{int(h.group(3))}")
    for m in re.finditer(r"The\s+following\s[^.]*?placed\s+on\s+the\s+Consent\s+Calendar[^\n]*", text, re.I):
        rest = text[m.end():]
        e = re.search(r"explained\s+the|ordered\s+the\s+vote|^\s*(?:BUSINESS|CONSENT CALENDAR|FAVORABLE|UNFAVORABLE|MATTERS|BILLS|RESOLUTIONS|"
                      r"EXECUTIVE|JUDICIAL|DISCHARGE|PLACE|REMOVED?)\b", rest, re.M)
        for h in HEADING.finditer(rest[:e.start() if e else 0]):
            out.add(f"{h.group(1)}{h.group(2)}{int(h.group(3))}")
    return sorted(out)


def roll_entries(roll: str, ch: str) -> list:
    """A Journal's roll call: from its first line of names to the first line of other text after them."""
    entry = re.compile(r"(?:(?<=\s)|^)[YNX](?=\s)|\bVACANT\b" if ch == "h" else r"^\s*(?:[YNA]\s+)?\d{1,2}(?:\s+[A-Z]|\s*$)")
    keep, seen = [], False
    for line in roll.splitlines():
        if entry.search(line) and not re.search(r"[a-z]", line):
            keep.append(line)
            seen = True
        elif line.strip() and seen:
            break
    body = "\n".join(keep)
    return house_entries(body) if ch == "h" else senate_entries(body)


def journal_date(name: str) -> str:
    m = JNL_FILE.fullmatch(name)
    return f"{m.group(1)}-{m.group(3)}-{m.group(4)}" if m else ""


# ---------------------------------------------------------------- what a vote was on

AMD_REF = re.compile(r'([A-Z][a-z]+)\s+Amendment\s+Schedule\s+"([A-Z]+)"(?:\s*\(LCO\s*(?:No\.\s*)?(\d+)\))?')
OFFER = re.compile(r'offered\s+' + AMD_REF.pattern)


def amendment(m: re.Match, ch: str = "", lco: str | None = None) -> str:
    """'House Amendment Schedule "A" (LCO 742)'. The Journal sometimes misprints the chamber ("Senator", "Howard"): a word that
    is not House or Senate means the Journal's own chamber."""
    word = m.group(1)
    word = "Senate" if word in ("Senate", "Senator") else "House" if word == "House" else CODE.get(ch, word)
    lco = lco or m.group(3)
    return f'{word} Amendment Schedule "{m.group(2)}"' + (f" (LCO {lco})" if lco else "")


def fix_said(said: str) -> str:
    """The Journal's misprints: 'Senator Bill No. 1520', 'senate Bill No. 277', 'the Senate Resolution 4'."""
    said = re.sub(r"^(?:the\s+)?(senator|senate|house)\b(?=\s+(?:Bill|Joint|Resolution|Amendment))",
                  lambda x: "Senate" if x.group(1).lower().startswith("senat") else "House", said or "", flags=re.I)
    return re.sub(r"^(?:Emergency Certified|Emergency Certification|Substitute for|by)\s+", "", said, flags=re.I)


def question(v: dict, kind: str) -> tuple[str, str]:
    """(step, outcome) from the Journal's sentence: 'House Bill No. 5001 as amended by … was passed in concurrence with the
    House' -> ('Passage in concurrence', 'Passed'). kind is the bill's type: B, J or R."""
    said, result, amend = v.get("said", ""), v.get("result", ""), v.get("amend", "")
    failed = re.match(r"(?:not |rejected|defeated|lost|failed)", result)
    said = fix_said(said)
    if (re.match(r"the amendment\b|it\b", said, re.I) or AMD_REF.match(said)) and AMD_REF.match(amend or ""):
        return amend, "Rejected" if failed else "Adopted"
    m = AMD_REF.match(said)
    if m:
        return amendment(m), "Rejected" if failed else "Adopted"
    if re.match(r"(?:the )?(?:Consent Calendar|Resolutions\b|Bills\b)", said, re.I):          # "the Resolutions": the House's consent calendar
        n = re.search(r"No\.\s*(\d+)", said)
        what = f"Consent Calendar No. {n.group(1)}" if n else "the Consent Calendar"
        if kind == "B":
            return f"Passage on {what} (uncontested bills passed together)", "Failed" if failed else "Passed"
        return f"Adoption of the resolutions on {what} (approved together)", "Rejected" if failed else "Adopted"
    if BILL_REF.match(said) or re.match(r"as amended by\b", said, re.I) and BILL_REF.search(said):
        if re.match(r"repassed|passed.*notwithstanding", result):
            return "Veto override", "Overridden"
        if kind == "B":
            return ("Passage in concurrence" if "concur" in result else "Passage"), "Failed" if failed else "Passed"
        return ("Adoption of the resolution in concurrence" if "concur" in result else "Adoption of the resolution"), "Rejected" if failed else "Adopted"
    if said:
        what = re.sub(r"^the ", "", said)
        if re.match(r"appeal of the (?:chair|ruling)", what, re.I):
            what = "Appeal of the chair’s ruling"
        first = result.split()[0] if result else ""
        word = first.title() if first in {"sustained", "overruled", "rejected", "adopted", "carried", "defeated", "lost", "failed", "approved"} \
            else "Failed" if failed else "Adopted"
        return what[:1].upper() + what[1:], word
    return "", ""


def provisional(v: dict) -> tuple[str, str]:
    """Without the Journal's sentence: the question named by the record itself (the Senate's 2025 records carry a label, and
    House records say "Necessary for Passage" only on the passage of a bill); the result from the record's own totals and the
    number it gives as necessary. Otherwise no question and no result are claimed."""
    lab, need, kind = v.get("label", ""), v["need"], v["bill"][1]
    passed = v["tot"]["Y"] >= need[0]
    m = re.match(r"ADOPT\s+(HOUSE|SENATE)\s+AMD\s+([A-Z]{1,2}?)(?=\s|LCO|$)\s*(?:LCO\s*(\d+))?", lab)
    if m:
        return f'{m.group(1).title()} Amendment Schedule "{m.group(2)}"' + (f" (LCO {m.group(3)})" if m.group(3) else ""), "Adopted" if passed else "Rejected"
    if lab == "CONSENT CALENDAR":
        if kind == "B":
            return "Passage on the Consent Calendar (uncontested bills passed together)", "Passed" if passed else "Failed"
        return "Adoption of the resolutions on the Consent Calendar (approved together)", "Adopted" if passed else "Rejected"
    if kind == "B" and (re.match(r"PASS\b|AS AMENDED BY\b|ADOPT AS AMENDED\b", lab) or need[1] == "Passage"):
        return "Passage", "Passed" if passed else "Failed"
    if kind in "JR" and re.match(r"ADOPT\b|PASS\b|AS AMENDED BY\b", lab):
        return "Adoption of the resolution", "Adopted" if passed else "Rejected"
    return "Roll call vote", ""


def record_question(v: dict) -> str | None:
    """What the record's own label says the roll call was on: 'amd A', 'final', or None (most records have no label)."""
    lab = v.get("label", "")
    m = re.match(r"(?:ADOPT|PASS)?\s*(?:SENATE|HOUSE)\s+AMD\s+([A-Z]{1,2}?)(?=\s|LCO|$)", lab)
    if m:
        return "amd " + m.group(1)
    return "final" if re.match(r"PASS\b|ADOPT\b|AS AMENDED BY\b|CONSENT CALENDAR\b", lab) else None


def act_question(act: str) -> str | None:
    m = re.match(r'(?:House|Senate) Amendment Schedule "([A-Z]+)"', act)
    if m:
        return "amd " + m.group(1)
    return "final" if act.startswith(("Passage", "Adoption of the resolution", "Veto override")) else None


def journal_note(v: dict, journal_out: bool) -> str:
    j = "House Journal" if v["ch"] == "h" else "Senate Journal"
    need = f"{v['need'][0]} votes were necessary for {v['need'][1].lower()}"
    known = v.get("act") != "Roll call vote"          # the record itself names the question
    if journal_out and known:
        return (f"The {j} for this day does not print a roll call with this time and these totals. What this vote was on is taken "
                f"from its official record, and the result from its totals: {need}.")
    if journal_out:
        return (f"The {j} for this day does not print a roll call with this time and these totals, so what this vote was on, and its "
                f"result, are not shown. The official record says {need}.")
    if known:
        return (f"What this vote was on is taken from its official record, and the result from its totals: {need}. The official "
                f"{j}, which gives the exact question, is not out yet; it is added automatically when it is.")
    return (f"The official {j}, which says what this roll call was on (passage, an amendment or a motion), is not out yet. This is "
            f"filled in automatically when it is. The official record says {need}.")


# ---------------------------------------------------------------- bills

def read_csv(raw: bytes) -> list[dict]:
    """The General Assembly's data files: UTF-8 with a byte-order mark since 2026, Windows-1252 before."""
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return [{k.strip(): (x or "").strip() for k, x in r.items() if k} for r in csv.DictReader(io.StringIO(text))]


SMALL = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "of", "on", "or", "the", "to", "with", "upon", "under", "over", "per"}


def casing(texts) -> dict:
    """How words are written in mixed-case text (Statements of Purpose): {'PFAS': 'PFAS', 'UCONN': 'UConn', 'CONNECTICUT': 'Connecticut'}."""
    seen: dict[str, dict[str, int]] = {}
    for t in texts:
        for w in re.findall(r"[A-Za-z][A-Za-z'’]*", t or ""):
            if w.isupper() and len(w) > 1 and len(t) > 40 and sum(c.isupper() for c in t) > len(t) / 2:
                continue          # a capitalized passage says nothing about the word
            seen.setdefault(w.upper(), {}).setdefault(w, 0)
            seen[w.upper()][w] += 1
    out = {}
    for up, forms in seen.items():
        best = max(forms, key=forms.get)
        if best != best.lower() and (best.isupper() or best[1:] != best[1:].lower() or forms.get(best.lower(), 0) == 0):
            out[up] = best
    return out


ABBREV = {"FDA": "FDA", "USDA": "USDA", "UCONN": "UConn", "SNAP": "SNAP", "ATV": "ATV", "ATVS": "ATVs", "AFL": "AFL",
          "CIO": "CIO", "IV": "IV", "VI": "VI", "VII": "VII", "VIII": "VIII", "XI": "XI", "XII": "XII"}


def nice_title(title: str, cases: dict) -> str:
    """'AN ACT CONCERNING ABSENTEE VOTING FOR ALL.' -> 'An Act Concerning Absentee Voting for All.'"""
    if not title or title != title.upper():
        return title
    out = []
    for i, w in enumerate(re.split(r"(\s+|(?<=-)|(?=-))", title)):
        if not w or w.isspace() or w == "-":
            out.append(w)
            continue
        core = re.match(r"([^A-Za-z]*)([A-Za-z][A-Za-z'’.]*?)([^A-Za-z]*)$", w)
        if not core:
            out.append(w)
            continue
        pre, word, post = core.groups()
        known = cases.get(word.upper().rstrip("."))
        if re.fullmatch(r"(?:[A-Z]\.){2,}", word):
            new = word
        elif known and (known.isupper() or known[1:] != known[1:].lower()):
            new = known + word[len(known):]
        elif out and word.lower() in SMALL and not pre:
            new = word.lower()
        else:
            new = word[:1] + word[1:].lower()
            new = re.sub(r"^([OD]['’])([a-z])", lambda x: x.group(1) + x.group(2).upper(), new)          # O'Dowd, D'Andrea
            new = re.sub(r"^Mc([a-z])", lambda x: "Mc" + x.group(1).upper(), new)          # McLaurin
            new = {"Llc": "LLC", "Iii": "III", "Ii": "II"}.get(new, new)
            new = ABBREV.get(word.upper(), new)
            rest = title[sum(len(x) for x in out) + len(w):]
            if word.upper() == "PA" and re.match(r"\s+\d", rest):          # "PA 20-1" (a public act)
                new = "PA"
            if word.upper() == "STEM" and not re.match(r"\s+CELL", rest):          # STEM degrees, not stem cells
                new = "STEM"
        out.append(pre + new + post)
    return re.sub(r"\bAct\b", "Act", "".join(out))


def act_number(info: dict, year: int) -> str:
    kind = {"P": "Public Act", "S": "Special Act"}.get(info.get("pasa_type", ""))
    num = info.get("pasa_num", "").strip()
    return f"{kind} {year % 100}-{int(num)}" if kind and num.isdigit() and int(num) else ""


def passed_now(acts: list) -> tuple[dict, str]:
    """Which chambers have passed the bill in its final form, from its history in order: a chamber that changes the bill (its own
    amendment) sends it back to the other, and a passage the chamber reconsiders no longer counts. Also the chamber whose
    reconsideration was the last word, if any. "IN CONCURRENCE" marks the second chamber agreeing to the first one's version."""
    now, undone = {"H": False, "S": False}, ""
    for a, _, _ in acts:
        if a.endswith("IN CONCURRENCE"):          # the second chamber agreed to the version the first passed
            now, undone = {"H": True, "S": True}, ""
            continue
        ch = "H" if re.match(r"HOUSE\b|ADOPTED,? HOUSE", a) else "S" if re.match(r"SEN(?:ATE|\.)?\s|ADOPTED,? SEN", a) else None
        if not ch:
            continue
        if re.match(r"(?:HOUSE|SEN(?:ATE|\.)?) RECONSIDERED", a):
            now[ch], undone = False, "House" if ch == "H" else "Senate"
        elif re.match(r"HOUSE PASSED|SEN(?:ATE|\.)? PASSED|ADOPTED,? (?:HOUSE|SEN)", a):
            if re.search(r"HOUSE AMEND|AS AMENDED BY HO" if ch == "H" else r"SEN\. AMEND|AS AMENDED BY SEN", a):
                now["S" if ch == "H" else "H"] = False
            now[ch], undone = True, ""
    return now, undone


def reconsidered(hist: list[dict]) -> list:
    """A chamber's passage that it then reconsidered (within a day), from the bill's history in order, and whether that chamber
    passed the bill again afterwards: [{"ch": "s", "date": "2026-05-05", "again": False}]."""
    out, last = [], {}
    for r in hist:
        a, d = (r.get("act_desc") or "").upper(), (r.get("act_date") or "")[:10]
        ch = "h" if re.match(r"HOUSE\b", a) else "s" if re.match(r"SEN(?:ATE|\.)?\s", a) else None
        if not ch or not d:
            continue
        if re.match(r"HOUSE PASSED|SEN(?:ATE|\.)? PASSED", a):
            for x in out:
                if x["ch"] == ch:
                    x["again"] = True
            last[ch] = d
        elif re.match(r"(?:HOUSE|SEN(?:ATE|\.)?) RECONSIDERED", a) and last.get(ch) and \
                (dt.date.fromisoformat(d) - dt.date.fromisoformat(last[ch])).days in (0, 1):
            out.append({"ch": ch, "date": d, "again": False})
    return out


def recon_note(v: dict, saved: dict, bills: dict) -> str:
    """For a passage vote the chamber reconsidered: say so, from the bill's official history."""
    if not v.get("act", "").startswith("Passage") or v.get("res") != "Passed":
        return ""
    for r in (bills.get(v["session"]) or {}).get(v["bill"], {}).get("recons", []):
        if r["ch"] != v["ch"]:
            continue
        near = lambda x: abs((dt.date.fromisoformat(x["date"]) - dt.date.fromisoformat(r["date"])).days) <= 1
        votes = sorted((x for x in saved.values() if x["ch"] == v["ch"] and x["bill"] == v["bill"] and x.get("act", "").startswith("Passage") and near(x)),
                       key=lambda x: x["seq"])
        which = votes[-2] if r["again"] and len(votes) >= 2 else votes[-1] if votes and not r["again"] else None
        if which and which["id"] == v["id"]:
            who = CODE[v["ch"]]
            return (f"The {who} reconsidered this vote and voted on the bill again." if r["again"] else
                    f"The bill’s official history shows the {who} reconsidered this vote afterwards and has not passed the bill again.")
    return ""


def status_of(key: str, info: dict, hist: list[dict], session: str, today: str) -> dict:
    """Where the bill stands, from its official history."""
    y, kind = year_of(session), key[1]
    acts = [(r["act_desc"].upper(), r["act_date"][:10], r.get("qual1", "")) for r in hist]
    law = act_number(info, y)
    veto = [d for a, d, _ in acts if a.startswith("VETOED BY GOVERNOR")]
    items = any(a.startswith("LINE ITEM VETOED") for a, _, _ in acts)
    house = any(re.match(r"HOUSE PASSED|ADOPTED, HOUSE|ADOPTED HOUSE", a) for a, _, _ in acts)
    senate = any(re.match(r"SEN(?:ATE|\.)? PASSED|ADOPTED, SENATE|ADOPTED SEN", a) for a, _, _ in acts)
    final, undone = passed_now(acts)
    both = final["H"] and final["S"]
    last = max((d for _, d, _ in acts), default="")
    over = today > (session_end(y) if session.endswith("rs") else (dt.date.fromisoformat(last) + dt.timedelta(days=30)).isoformat() if last else today)
    if veto:
        words = f"Passed by both chambers. Vetoed by the governor, {ap(veto[-1])}" + (f" ({law})" if law else "")
        return {"status": words, "chapter": law, "passed": True, "over": True}
    if law:
        return {"status": f"Became law: {law}" + (", with some items vetoed by the governor" if items else ""), "chapter": law, "passed": True, "over": True}
    if kind == "R":
        return {"status": f"Adopted by the {'House' if key[0] == 'H' else 'Senate'}" if house or senate else "", "chapter": "", "passed": house or senate, "over": True}
    if kind == "J" and both:
        return {"status": "Adopted by both chambers", "chapter": "", "passed": True, "over": True}
    if both:
        return {"status": "Passed by both chambers", "chapter": "", "passed": True, "over": over}
    if house and senate and kind == "B":          # passed both, but the last word was a change or a reconsideration
        if undone:
            other = "House" if undone == "Senate" else "Senate"
            words = f"Passed the {other}. The {undone} passed it, then reconsidered that vote" + (", and it did not pass before the session ended" if over else "")
        else:
            first, second = ("House", "Senate") if key[0] == "H" else ("Senate", "House")
            words = f"Passed both chambers in different versions" + (f". The {first} did not agree to the {second}’s changes before the session ended" if over else
                                                                     f"; the {first} has yet to agree to the {second}’s changes")
        return {"status": words, "chapter": "", "passed": False, "over": over}
    if any(a == "HOUSE REJECTED BILL" for a, _, _ in acts):
        return {"status": "Failed in the House", "chapter": "", "passed": False, "over": True}
    if house or senate:
        here, there = ("House", "Senate") if house else ("Senate", "House")
        verb = "Adopted by" if kind == "J" else "Passed"
        tail = f". The {there} did not {'adopt' if kind == 'J' else 'pass'} it before the session ended" if over else ""
        return {"status": f"{verb} {'the ' if kind == 'J' else 'the '}{here}{tail}".replace("Passed the", "Passed the"), "chapter": "", "passed": False, "over": over}
    return {"status": "", "chapter": "", "passed": False, "over": over}


def bill_files(run: Run, year: int, meta: dict) -> tuple[list, list] | None:
    """bill_info and bill_history for a year: the current year's from /pub/data/ (rewritten nightly), earlier years' from
    the archive (read again weekly)."""
    current = meta.get("data_year")
    places = ([f"{FTP}/pub/data/"] if current in (None, year) else []) + [f"{FTP}/pub/data/archive/{year}/", f"{FTP}/pub/data/archive/{year}"]
    for base in places:
        try:
            info = read_csv(run.get(base + "bill_info.csv", binary=True))
        except FetchError:
            continue
        years = {r.get("sess_year") for r in info}
        if base.endswith("/pub/data/"):
            meta["data_year"] = int(max(years)) if years else current
            if str(year) not in years:
                continue
        hist = read_csv(run.get(base + "bill_history.csv", binary=True))
        return [r for r in info if r.get("sess_year") == str(year)], [r for r in hist if r.get("sess_year") == str(year)]
    return None


BILLS_VERSION = 3          # raise when the way bills are read changes, so past years are read again


def update_bills(run: Run, year: int, meta: dict) -> dict | None:
    """Read a year's bills; save each session's titles and status. Returns {'HB08002': '2025s1', …} for every bill."""
    state = meta.setdefault("bills", {}).setdefault(str(year), {})
    week = (run.today - dt.timedelta(days=6)).isoformat()
    if state.get("checked", "") >= week and year < (meta.get("data_year") or run.today.year) and state.get("sessions") and state.get("v") == BILLS_VERSION:
        return state["sessions"]
    try:
        got = bill_files(run, year, meta)
    except FetchError as e:
        run.problem(f"the {year} bill files could not be read ({e}); kept the saved bills")
        return state.get("sessions")
    if not got or not got[0]:
        if year <= run.today.year and run.today.isoformat() >= term_start(year) if year % 2 else run.today.month > 1:
            print(f"  no {year} bill files yet", flush=True)
        return state.get("sessions")
    info, hist = got
    nums = {}
    for r in info:
        nums[r["sess_num"]] = nums.get(r["sess_num"], 0) + 1
    regular = max(nums, key=nums.get)
    special = {n: f"{year}s{i}" for i, n in enumerate(sorted((n for n in nums if n != regular), key=int), 1)}
    sessions, by_bill = {}, {}
    for r in hist:
        by_bill.setdefault(r["bill_num"], []).append(r)
    cases = casing(r.get("stmt_purp", "") for r in info)
    out: dict[str, dict] = {}
    today = run.today.isoformat()
    for r in info:
        s = special.get(r["sess_num"], f"{year}rs")
        key = parse_bill(r["bill_num"])
        if not key:
            continue
        if r["bill_num"] in sessions and sessions[r["bill_num"]] != s:
            print(f"  {bill_label(key)} of {year} is in two sessions; votes on it are matched by date", flush=True)
            sessions[r["bill_num"]] = "two"
        else:
            sessions[r["bill_num"]] = s
        h = sorted(by_bill.get(r["bill_num"], []), key=lambda x: int(x.get("sort_order") or 0))
        # The Statement of Purpose is written for the bill as printed; an amendment adopted on the floor can change the bill entirely.
        amended = any(re.search(r"\bADOPTED\b.*\bAMEND", x.get("act_desc") or "") for x in h)
        out.setdefault(s, {})[key] = {"title": nice_title(squeeze(r.get("bill_title", "")), cases), "sum": squeeze(r.get("stmt_purp", "")),
                                      "emergency": r.get("emergency_cert") in ("1", "True")} | status_of(key, r, h, s, today) \
            | ({"sum_note": "written for the bill before it was amended on the floor, so it may not describe the bill as passed"} if amended else {}) \
            | ({"recons": rc} if (rc := reconsidered(h)) else {})
    for s, bills in out.items():
        write_json(run.dir / "bills" / f"{s}.json", {"session": s, "checked": today, "bills": dict(sorted(bills.items()))})
    state.update({"checked": today, "sessions": sessions, "special": sorted(special.values()), "v": BILLS_VERSION})
    print(f"Connecticut {year}: {len(info)} bills and resolutions in the official files ({', '.join(f'{s} {len(b)}' for s, b in sorted(out.items()))})", flush=True)
    return sessions


# ---------------------------------------------------------------- reading votes and Journals

def session_of(bill_key: str, sessions: dict, year: int, date: str, meta: dict) -> str | None:
    s = sessions.get(padded(bill_key))
    if s == "two":          # a number used in two sessions of one year: the special session's dates decide
        spans = (meta.get("special_days") or {})
        s = next((x for x, (a, b) in spans.items() if x.startswith(str(year)) and a <= date <= b), f"{year}rs")
    return s


def code_string(entries: list, ch: str) -> str:
    """A Journal's roll call, kept compactly: 'Y ALLIE-BRENNAN;N O'DEA;…' (House) or 'Y 1;N 7;…' (Senate)."""
    return ";".join(f"{c} {n}" if ch == "h" else f"{c} {d}|{n}" for c, *rest in entries for n, d in [(rest[-1], rest[0])])


def entries_of(roll: str, ch: str) -> list:
    out = []
    for x in roll.split(";") if roll else []:
        code, _, rest = x.partition(" ")
        if ch == "h":
            out.append((code, rest))
        else:
            d, _, n = rest.partition("|")
            out.append((code, d, n))
    return out


def read_listing(run: Run, year: int, kind: str, ch: str, meta: dict) -> dict | None:
    """{file name: 'date time size'} for one FTP folder; {} if the folder does not exist yet, None if it was not read today.
    A past year's folders rarely change, so they are read once a week. A folder that cannot be read is read again on the next
    run; it is reported as a problem only after three days without a good read (the saved records are kept meanwhile)."""
    key, seen, today = f"{year}-{kind}-{ch}", meta.setdefault("listed", {}), run.today.isoformat()
    if year < (meta.get("data_year") or run.today.year) and seen.get(key, "") >= (run.today - dt.timedelta(days=6)).isoformat():
        return None
    what = f"the list of {year} {CODE[ch]} {'vote records' if kind == 'vote' else 'Journals'}"
    try:
        raw = run.get(f"{FTP}/{year}/{kind}/{ch}/pdf/", binary=True)
    except FetchError as e:
        if re.search(r"550|No such|not found|HTTP 404", str(e), re.I):
            seen[key] = today
            return {}
        since = seen.setdefault(key, today)
        if since < (run.today - dt.timedelta(days=2)).isoformat():
            run.problem(f"{what} has not been readable since {ap(since)} ({e}); kept the saved ones")
        else:
            print(f"  {what} could not be read today ({e}); kept the saved ones, tried again on the next run", flush=True)
        return None
    seen[key] = today
    return listing(raw.decode("latin-1") if isinstance(raw, bytes) else raw)


def update_journals(run: Run, year: int, meta: dict) -> dict:
    """Read every new or changed Journal of the year; keep each roll call it prints."""
    path = run.dir / "journals" / f"{year}.json"
    saved = read_json(path, {}) or {}
    for ch in "hs":
        lst = read_listing(run, year, "jnl", ch, meta)
        if lst is None:
            continue
        todo = sorted((n for n in lst if JNL_FILE.fullmatch(n) and ((saved.get(n) or {}).get("sig"), (saved.get(n) or {}).get("v")) != (lst[n], JNL_VERSION)),
                      key=journal_date, reverse=True)
        for n in todo:
            if run.out_of_time():
                run.problem(f"stopped for today with {len(todo) - todo.index(n)} {year} {CODE[ch]} Journals still to read; they are read on the next run")
                break
            url = f"{SITE}/{year}/jnl/{ch}/pdf/{n}"
            try:
                text = pdf_text(run.get(url, binary=True))
            except Exception as e:          # one unreadable Journal never stops the rest
                print(f"  {n} could not be read ({type(e).__name__}: {e}); will retry", flush=True)
                continue
            blocks = journal_blocks(text, ch)
            m = JNL_FILE.fullmatch(n)
            saved[n] = {"sig": lst[n], "v": JNL_VERSION, "ch": ch, "date": journal_date(n), "special": (m.group(5) or "").upper(), "url": url,
                        "blocks": [{"time": b["time"], "tot": [b["tot"][k] for k in ("voting", "need", "Y", "N", "X")], "word": b["tot"]["word"],
                                    "said": b["said"], "result": b["result"], "text": b["text"], "sentence": b["sentence"], "bill": b["bill"], "amend": b["amend"],
                                    "voice": b["voice"], "said_lco": b["said_lco"], "roll": code_string(b["list"], ch)} for b in blocks],
                        "consent": consent_items(text)}
            write_json(path, dict(sorted(saved.items())))
        print(f"Connecticut {year} {CODE[ch]} Journals: {sum(1 for x in saved.values() if x['ch'] == ch)} read, {len(todo)} new or changed", flush=True)
    return saved


def said_bills(said: str) -> set:
    """The bills a Journal sentence names, by kind and number, ignoring the chamber (the Journal sometimes misprints it):
    'Senate Bill No. 7095' -> {('B', '7095')}."""
    return {(k[1], k[2:]) for k in (ref_key(m) for m in BILL_REF.finditer(fix_said(said)))}


def decided_amendment(b: dict) -> str | None:
    said = b.get("amend", "") if re.match(r"the amendment\b|it\b", b.get("said", ""), re.I) else b.get("said", "")
    m = AMD_REF.match(said or "")
    return m.group(2) if m else None


def is_consent(b: dict) -> bool:
    return bool(re.match(r"(?:the )?(?:Consent Calendar|Resolutions\b|Bills\b)", fix_said(b.get("said", "")), re.I))


def narrow(v: dict, found: list) -> list:
    """Among Journal roll calls with the vote's time and totals, the one it is: the consent calendar, for an item the Journal
    placed on it; else by the record's own label (the Senate's 2025 records name the question), then by the bill named in the
    Journal's sentence."""
    consent = [x for x in found if is_consent(x[1]) and set(v.get("bills") or [v["bill"]]) & set(x[0].get("consent", []))]
    if consent:
        return consent
    lab = v.get("label", "")
    m = re.match(r"ADOPT\s+(?:HOUSE|SENATE)\s+AMD\s+([A-Z]{1,2}?)(?=\s|LCO|$)", lab)
    if m:
        found = [x for x in found if decided_amendment(x[1]) == m.group(1)]
    elif record_question(v) == "final":
        found = [x for x in found if decided_amendment(x[1]) is None]
    want = {(k[1], k[2:]) for k in (v.get("bills") or [v["bill"]])}
    named = [x for x in found if said_bills(x[1]["said"]) & want]
    return named or [x for x in found if not said_bills(x[1]["said"])]          # not a roll call on another bill


def journal_matches(saved: dict, journals: dict) -> dict:
    """vote id -> (Journal, its roll call, whether that day's Journal is out). A Journal roll call matches a vote when it has the
    same chamber, clock time and totals, on the vote's day or the day before (a session day can run past midnight). When several
    do, votes that share the same roll calls are paired with them in order, if there are as many of each; otherwise the record's
    label and the bill named in the Journal decide."""
    blocks: dict[tuple, list] = {}
    for n, j in journals.items():
        for i, b in enumerate(j["blocks"]):
            blocks.setdefault((j["ch"], b["time"], *b["tot"][2:], b["tot"][0]), []).append((j, b, (j["date"], i)))
    cands, out = {}, {}
    for vid, v in saved.items():
        day = dt.date.fromisoformat(v["date"])
        days = {v["date"], (day - dt.timedelta(days=1)).isoformat()}
        t = v["tot"]
        cands[vid] = sorted((x for x in blocks.get((v["ch"], v["time"], t["Y"], t["N"], t["X"], t["Y"] + t["N"]), []) if x[0]["date"] in days),
                            key=lambda x: x[2])
        out[vid] = any(j["ch"] == v["ch"] and j["date"] == v["date"] for j in journals.values())
    groups: dict[tuple, list] = {}
    for vid, c in cands.items():
        if len({(b["said"], b["result"]) for _, b, _ in c}) > 1:
            groups.setdefault(tuple(x[2] for x in c), []).append(vid)
    paired = {}
    for key, vids in groups.items():
        c = cands[vids[0]]
        if len(vids) == len(c):
            pairs = list(zip(sorted(vids, key=lambda i: saved[i]["seq"]), c))
            if all(not said_bills(b["said"]) or said_bills(b["said"]) & {(k[1], k[2:]) for k in (saved[i].get("bills") or [saved[i]["bill"]])}
                   for i, (_, b, _) in pairs):
                paired.update({i: [x] for i, x in pairs})
    res = {}
    for vid, v in saved.items():
        c = paired.get(vid) or cands[vid]
        if len({(b["said"], b["result"]) for _, b, _ in c}) > 1 or any(is_consent(b) for _, b, _ in c):
            c = narrow(v, c)
        if c and len({(b["said"], b["result"]) for _, b, _ in c}) == 1 and plausible(v, c[0][0], c[0][1], saved):
            res[vid] = (c[0][0], c[0][1], True, "")
        else:
            res[vid] = (None, None, out[vid], "")
    # Votes the Journal prints with another roll call's time and totals: the consent calendar, for an item placed on it, or the
    # one entry under the bill's own heading that is on the same question, with the same result, and used by no other vote.
    used = {(j["url"], id(b)) for j, b, _, _ in res.values() if b}
    found: dict[str, tuple] = {}
    for vid, v in saved.items():
        if res[vid][1] or not res[vid][2]:
            continue
        day = dt.date.fromisoformat(v["date"])
        days = {v["date"], (day - dt.timedelta(days=1)).isoformat()}
        mine = set(v.get("bills") or [v["bill"]])
        js = [j for j in journals.values() if j["ch"] == v["ch"] and j["date"] in days]
        pick = [(j, b, "consent") for j in js if mine & set(j.get("consent", [])) for b in j["blocks"] if is_consent(b)]
        if len(pick) != 1:
            want = {(k[1], k[2:]) for k in mine}
            pick = [(j, b, "moved") for j in js for b in j["blocks"] if b["said"] and (j["url"], id(b)) not in used and not is_consent(b)
                    and (want & said_bills(b["said"]) or b["bill"] in mine and not said_bills(b["said"]))]
            pick = [x for x in pick if fits(v, x[1])]
        if len(pick) == 1 and fits(v, pick[0][1]):
            found[vid] = pick[0]
    taken = {}
    for vid, (j, b, how) in found.items():
        if how == "moved":
            taken.setdefault((j["url"], id(b)), []).append(vid)
    for vid, (j, b, how) in found.items():
        if how == "consent" or len(taken[(j["url"], id(b))]) == 1:
            res[vid] = (j, b, True, how)
    return res


def expected(v: dict) -> str | None:
    """What kind of question the record shows the vote was on: its label's, or for a bill in the House, passage when the record
    says votes were "necessary for passage" and an amendment otherwise (Senate records say "adoption" for both)."""
    rec = record_question(v)
    if rec:
        return rec
    return ("final" if v["need"][1] == "Passage" else "amd") if v["bill"][1] == "B" and v["ch"] == "h" else None


def fits(v: dict, b: dict) -> bool:
    """A Journal entry printed with other numbers can stand for a vote only if it is on the same kind of question and its result
    is the one the record's own totals give."""
    act, outcome = question(b, v["bill"][1])
    want, got = expected(v), (act_question(act) or "")
    if want and not (got == want or want == "amd" and got.startswith("amd ")):
        return False
    passed = v["tot"]["Y"] >= v["need"][0]
    return outcome in (("Passed", "Adopted", "Overridden") if passed else ("Failed", "Rejected"))


def plausible(v: dict, j: dict, b: dict, saved: dict) -> bool:
    """A Journal roll call with the vote's time and totals is still not this vote when it is the consent calendar and the Journal
    did not place the vote's bill on it but prints an entry for the bill that no other record matches, or when both its heading and its sentence are about another bill that has its own roll
    call in this chamber that day (the Journal printed the numbers under the wrong bill)."""
    mine = set(v.get("bills") or [v["bill"]])

    def claimed(x: dict) -> bool:          # another record on the same bill that day has this Journal entry's time and totals
        return any(o["id"] != v["id"] and o["ch"] == v["ch"] and o["bill"] in mine and abs((dt.date.fromisoformat(o["date"]) - dt.date.fromisoformat(j["date"])).days) <= 1
                   and o["time"] == x["time"] and [o["tot"]["Y"], o["tot"]["N"], o["tot"]["X"]] == x["tot"][2:] for o in saved.values())
    if is_consent(b) and not mine & set(j.get("consent", [])) and any(
            not is_consent(x) and x["bill"] in mine and {(k[1], k[2:]) for k in mine} & said_bills(x["said"]) and not claimed(x) for x in j["blocks"]):
        return False          # not placed on the calendar, and the Journal's own entry for the bill has no other record
    named = said_bills(b["said"])
    if named and not {(k[1], k[2:]) for k in mine} & named and b["bill"] not in mine:
        others = {(x["bill"][1], x["bill"][2:]) for x in saved.values() if x["ch"] == v["ch"] and x["date"] == v["date"] and x["id"] != v["id"]}
        if named & others:
            return False
    return True


def update_votes(run: Run, year: int, members: dict, meta: dict, sessions: dict) -> dict:
    """Read every new or changed vote record of the year. Returns the year's saved votes by id."""
    fpath = run.dir / "files" / f"{year}.json"
    files = read_json(fpath, {}) or {}          # file name -> {"sig", and "id", "held" or "skip"}
    held, today = meta.setdefault("held", {}), run.today.isoformat()
    saved = {}
    for folder in sorted((run.dir / "votes").glob(f"{year}*")):
        for p in folder.glob("*.json"):
            v = read_json(p, {}) or {}
            if v.get("id"):
                saved[v["id"]] = v
    lists = {}
    for ch in "hs":
        lst = read_listing(run, year, "vote", ch, meta)
        if lst is not None:
            lists[ch] = {n: x for n, x in lst.items() if FILE.fullmatch(n)}
    groups: dict[tuple, list] = {}
    for ch, lst in lists.items():
        for n in lst:
            groups.setdefault((ch, int(FILE.fullmatch(n).group(3))), []).append(n)
    # New or changed records, and held ones (read again every day, so that a fix on either side clears them).
    todo = [g for g, names in groups.items() if f"{year}{g[0]}{g[1]}" in held
            or any((files.get(n) or {}).get("sig") != lists[g[0]][n] or (files.get(n) or {}).get("held") for n in names)]
    todo.sort(key=lambda g: g[1], reverse=True)          # the newest first
    if run.args.max_new is not None:
        todo = todo[:run.args.max_new]
    added = 0
    for i, (ch, num) in enumerate(todo):
        if run.out_of_time():
            run.problem(f"stopped for today with {len(todo) - i} {year} roll calls still to read; they are read on the next run")
            break
        names, recs = sorted(groups[(ch, num)]), []
        try:
            for n in names:
                url = f"{SITE}/{year}/VOTE/{ch.upper()}/PDF/{n}"
                rec = parse_vote(pdf_text(run.get(url, binary=True)), ch) or {}
                b = FILE.fullmatch(n).group(4)
                recs.append(rec | {"bill": parse_bill(b) if b else None, "url": url})
        except Exception as e:          # one unreadable record never stops the rest
            print(f"  {CODE[ch]} roll call {num} of {year} could not be read ({type(e).__name__}: {e}); will retry", flush=True)
            continue
        key, base, why, date, session, pos, d = f"{year}{ch}{num}", recs[0], "", "", None, {}, {}
        bills = list(dict.fromkeys(r["bill"] for r in recs if r["bill"]))
        if any(not r.get("list") for r in recs):
            why = "its official record could not be understood"
        elif any((r["num"], r["md"], r["time"], r["tot"], r["list"]) != (num, base["md"], base["time"], base["tot"], base["list"]) for r in recs):
            why = "its record’s number, date, time, totals or names do not agree" + (" across the files filed under this number" if len(recs) > 1 else " with its file name")
        else:
            try:
                date = dt.date(year, *base["md"]).isoformat()
            except ValueError:
                why = "its date could not be read"
        if not why and not bills:
            for n in names:
                files[n] = {"sig": lists[ch][n], "skip": "not about a bill"}
            held.pop(key, None)
            continue
        if not why:
            found = {session_of(b, sessions or {}, year, date, meta) for b in bills}
            session = found.pop() if len(found) == 1 else None
            if None in ({session} | found):
                why = f"{bill_label(bills[0])} is not yet in the General Assembly’s bill files" if not found else "its bills are in different sessions"
        if not why:
            pos, d, why = (match_house if ch == "h" else match_senate)(base["list"], members, date)
        if not why:
            why = check_totals(pos, base["tot"])
        if why:
            if key not in held:
                run.problem(f"{CODE[ch]} roll call {num} of {year} held back: {why}")
            held[key] = {"since": (held.get(key) or {}).get("since", today), "ch": ch, "seq": num, "session": session or f"{year}rs", "url": recs[0]["url"],
                         "why": why, "label": f"{CODE[ch]} roll call {num}" + (f" on {bill_label(bills[0])}" if bills else "") + (f", {ap(date)}" if date else f" of {year}")}
            for n in names:
                files[n] = {"sig": lists[ch][n], "held": key}
            continue
        held.pop(key, None)
        vid = f"{session}-{ch}-{num}"
        was = saved.get(vid) or {}
        v = {"id": vid, "ch": ch, "session": session, "seq": num, "date": date, "time": base["time"], "bill": bills[0], "bills": bills if len(bills) > 1 else [],
             "label": base["label"], "need": [base["tot"]["need"], base["tot"]["word"]], "tot": {k: sum(1 for c in pos.values() if c == k) for k in "YNXEA"},
             "src": recs[0]["url"], "srcs": [r["url"] for r in recs[1:]], "pos": pos, "d": d, "read": was.get("read") or today}
        v |= {k: was[k] for k in ("q", "act", "res", "note", "jnl", "jsig") if k in was}
        if not was:
            added += 1
            run.changed.append(vid)
        elif (was.get("pos"), was.get("tot")) != (pos, v["tot"]):
            print(f"  {vid}: the official record changed; saved the new one", flush=True)
            v.pop("jsig", None)
        saved[vid] = v
        for n in names:
            files[n] = {"sig": lists[ch][n], "id": vid}
    # Records no longer on the server (checked only when a chamber's list was read and is not much shorter than before).
    for ch, lst in lists.items():
        known = [n for n in files if n[4] == ch.upper()]
        if len(lst) < 0.9 * len(known):
            run.problem(f"the list of {year} {CODE[ch]} vote records is much shorter than before ({len(lst)} files, {len(known)} known); nothing removed")
            continue
        for n in [n for n in known if n not in lst]:
            gone = files.pop(n)
            vid = gone.get("id")
            if vid and vid in saved and not any(f.get("id") == vid for f in files.values()):
                print(f"  {vid} is no longer on the General Assembly’s server; removed", flush=True)
                (run.dir / "votes" / saved[vid]["session"] / f"{vid}.json").unlink(missing_ok=True)
                saved.pop(vid)
            if gone.get("held"):
                held.pop(gone["held"], None)
    write_json(fpath, dict(sorted(files.items())))
    print(f"Connecticut {year}: {sum(len(x) for x in lists.values())} vote records listed, {len(todo)} to read, {added} new roll calls, "
          f"{len(saved)} saved, {sum(1 for k in held if k.startswith(str(year)))} held back", flush=True)
    return saved


SEATS = {ch: CONFIG["chambers"][ch]["seats"] for ch in "hs"}


def ampm(t: str) -> str:
    """'16:32' -> '4:32 p.m.'"""
    h, m = t.split(":")
    return f"{(int(h) - 1) % 12 + 1}:{m} {'a.m.' if int(h) < 12 else 'p.m.'}"


def cut_short(saved: dict) -> dict:
    """Roll calls in which fewer than half the members voted and that the chamber took again on the same bill within 30 minutes,
    with most members voting (the first one was cut short): vote id -> which vote replaced it."""
    def minutes(t: str) -> int:
        return int(t[:2]) * 60 + int(t[3:5])
    by, out = {}, {}
    for v in saved.values():
        by.setdefault((v["ch"], v["date"], v["bill"]), []).append(v)
    for vs in by.values():
        for v in vs:
            if (v["tot"]["Y"] + v["tot"]["N"]) * 2 >= SEATS[v["ch"]]:
                continue
            later = [x for x in vs if x["seq"] > v["seq"] and 0 <= minutes(x["time"]) - minutes(v["time"]) <= 30
                     and (x["tot"]["Y"] + x["tot"]["N"]) * 2 >= SEATS[x["ch"]]]
            if later:
                x = min(later, key=lambda x: x["seq"])
                out[v["id"]] = f"{x['id']} at {ampm(x['time'])}"
    return out


def apply_journals(run: Run, year: int, saved: dict, journals: dict, members: dict, meta: dict) -> None:
    """Fill in what each vote was on from the Journal, and check the Journal's copy of the names; save the votes."""
    held, today, missing = meta.setdefault("held", {}), run.today.isoformat(), 0
    for vid, again in cut_short(saved).items():          # roll calls taken again minutes later because most members had not voted
        v = saved.pop(vid)
        if (run.dir / "votes" / v["session"] / f"{vid}.json").exists() or vid in run.changed:
            print(f"  {vid}: only {v['tot']['Y'] + v['tot']['N']} members voted and the {CODE[v['ch']]} took the vote again ({again}); not listed", flush=True)
        (run.dir / "votes" / v["session"] / f"{vid}.json").unlink(missing_ok=True)
        if vid in run.changed:
            run.changed.remove(vid)
    matches = journal_matches(saved, journals)
    bills = {s: (read_json(run.dir / "bills" / f"{s}.json", {}) or {}).get("bills", {}) for s in {v["session"] for v in saved.values()}}
    for vid, v in sorted(saved.items()):
        j, b, out, how = matches[vid]
        before = json.dumps(v, sort_keys=True)
        kind = v["bill"][1]
        if b:
            jl = entries_of(b["roll"], v["ch"]) if not how else []
            if len(jl) == SEATS[v["ch"]]:
                pos2, _, why = (match_house if v["ch"] == "h" else match_senate)(jl, members, v["date"])
                if why or pos2 != v["pos"]:
                    who = [members[m]["name"] for m in v["pos"] if pos2.get(m) != v["pos"][m]] if not why else []
                    why = why or f"its official record and the {CODE[v['ch']]} Journal differ for {', '.join(who[:3])}"
                    key = f"{year}{v['ch']}{v['seq']}"
                    if key not in held:
                        run.problem(f"{CODE[v['ch']]} roll call {v['seq']} of {year} held back: {why}")
                    held[key] = {"since": (held.get(key) or {}).get("since", today), "ch": v["ch"], "seq": v["seq"], "session": v["session"], "url": v["src"],
                                 "why": why, "label": f"{CODE[v['ch']]} roll call {v['seq']} on {bill_label(v['bill'])}, {ap(v['date'])}"}
                    (run.dir / "votes" / v["session"] / f"{vid}.json").unlink(missing_ok=True)
                    continue
            jname = "House Journal" if v["ch"] == "h" else "Senate Journal"
            if b["said"]:
                v["act"], v["res"] = question(b, kind)
                v["q"], v["note"] = (b.get("sentence") or f'{b["said"]} was {b["result"]}') + ".", ""
                rec, jq = record_question(v), act_question(v["act"])
                lab = re.match(r"ADOPT\s+(HOUSE|SENATE)\s+AMD\s+([A-Z]{1,2}?)(?=\s|LCO|$)\s*(?:LCO\s*(\d+))?", v.get("label", ""))
                if rec and jq and rec != jq:          # the Journal's sentence and the record's own label disagree
                    voice = bool(lab) and lab.group(2) in b.get("voice", [])
                    consent = is_consent(b) and set(v.get("bills") or [v["bill"]]) & set(j.get("consent", []))
                    prior = None if voice or consent or not lab or jq != "final" else next(
                        (x for x in sorted(saved.values(), key=lambda x: -x["seq"]) if x["ch"] == v["ch"] and x["date"] == v["date"]
                         and x["bill"] == v["bill"] and x["seq"] < v["seq"] and matches.get(x["id"]) and matches[x["id"]][1]
                         and decided_amendment(matches[x["id"]][1]) == lab.group(2)), None)
                    if voice or consent or prior:
                        # The record's label is left over from an earlier question: the Journal says that amendment was decided by
                        # voice vote or by an earlier roll call, or lists this item on the consent calendar.
                        v["note"] = (f"The official record of this roll call is labeled “{v['label']}”, but "
                                     + (f"the {jname} says that amendment was decided earlier by voice vote, and" if voice
                                        else f"the {jname} places this item on the consent calendar, and" if consent
                                        else f"the {jname} prints the vote on that amendment as the roll call at {ampm(prior['time'])}, and")
                                     + f" prints this roll call’s time and totals with the sentence “{v['q']}” What it was on is taken from the Journal.")
                    else:
                        v["act"], v["res"] = provisional(v)
                        v["note"] = (f"The {jname}’s sentence for this roll call (“{v['q']}”) does not match the question named on its official "
                                     f"record. What it was on is taken from the record, and the result from its totals: {v['need'][0]} votes "
                                     f"were necessary for {v['need'][1].lower()}.")
                        v["q"] = ""
                shown = re.match(r'(House|Senate) Amendment Schedule "([A-Z]+)"(?: \(LCO (\d+)\))?', v["act"])
                if shown and lab and lab.group(2) == shown.group(2):
                    if lab.group(1).title() != shown.group(1):          # the Journal misprinted the chamber
                        v["act"] = lab.group(1).title() + v["act"][len(shown.group(1)):]
                    rec_l, shown_l = lab.group(3), shown.group(3)
                    if rec_l and shown_l and rec_l != shown_l:
                        if rec_l == b.get("said_lco"):          # the record and the Journal's own result sentence agree
                            v["act"] = v["act"].replace(f"(LCO {shown_l})", f"(LCO {rec_l})")
                            more = (f"The official record and the {jname}’s result sentence name this amendment LCO {rec_l}; the Journal "
                                    f"names it LCO {shown_l} where it was offered.")
                        else:
                            more = f"The official record names this amendment LCO {rec_l}; the {jname} names it LCO {shown_l}."
                        v["note"] = " ".join(x for x in (v["note"], more) if x)
                other = BILL_REF.search(fix_said(v["q"])) if v["q"] else None
                if other and ref_key(other) not in set(v.get("bills") or [v["bill"]]):
                    v["note"] = " ".join(x for x in (v["note"], f"The {jname}’s sentence names {other.group(0)}; the official record of this roll "
                                                     f"call is for {bill_label(v['bill'])}.") if x)
                if how:
                    when = ampm(b["time"])
                    nums = f"{b['tot'][2]}–{b['tot'][3]}"
                    v["note"] = " ".join(x for x in ((
                        f"The {jname} records this item as approved with the rest of the consent calendar, but prints that roll call with "
                        f"another time and other totals ({when}, {nums}). The time and totals here are from the official record."
                        if how == "consent" else
                        f"The {jname} prints the entry for this vote with another time and other totals ({when}, {nums}); what it was on is "
                        f"taken from that entry. The time and totals here are from the official record."), v["note"]) if x)
            elif b.get("text"):
                t = b["text"]
                point = re.search(r"\bpoint\b.*\bwell taken\b", t)
                v["act"] = "Point of order" if point else t[:1].upper() + t[1:].rstrip(".")
                v["res"] = ("Not well taken" if "not well taken" in t else "Well taken") if point else ""
                v["q"], v["note"] = t, (f"The {jname} records the result as: “{t}”" if point else "")
            else:
                v["act"], v["res"] = provisional(v)
                v["q"], v["note"] = "", f"The {jname} prints this roll call without saying what it was on."
            v["jnl"] = j["url"]
            if len(jl) != SEATS[v["ch"]] and not how:
                print(f"  {vid}: the Journal’s copy of the names could not be read in full ({len(jl)} of {SEATS[v['ch']]}); not compared", flush=True)
        else:
            v["act"], v["res"] = provisional(v)
            v["q"], v["note"] = "", journal_note(v, out)
            v.pop("jnl", None)
            if out and not v.get("jmiss"):          # reported once
                print(f"  {vid} ({bill_label(v['bill'])}, {v['date']} {v['time']}): not found in that day’s Journal", flush=True)
                v["jmiss"] = today
                missing += 1
        rc = recon_note(v, saved, bills)
        if rc:
            v["note"] = " ".join(x for x in (v.get("note", ""), rc) if x)
        if before != json.dumps(v, sort_keys=True) or not (run.dir / "votes" / v["session"] / f"{vid}.json").exists():
            write_json(run.dir / "votes" / v["session"] / f"{vid}.json", v)
    if missing:
        run.problem(f"{missing} roll call{'s' if missing > 1 else ''} of {year} could not be found in a Journal that is out; shown with totals and a note")


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = update_members(run)
    try:
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; votes not read")
        else:
            years = sorted({int(s[:4]) for s in args.sessions} if args.sessions else
                           range(CONFIG["term"]["first_year"], min(today.year, CONFIG["term"]["last_year"]) + 1), reverse=True)
            for y in years:
                if run.out_of_time():
                    run.problem(f"the {y} votes were not checked today: out of time")
                    continue
                sessions = update_bills(run, y, meta)
                saved = update_votes(run, y, members, meta, sessions or {})
                journals = update_journals(run, y, meta)
                apply_journals(run, y, saved, journals, members, meta)
            if not args.skip_photos and not run.out_of_time():
                update_photos(run, members, meta)
    except FetchError as e:
        run.problem(f"the General Assembly’s website could not be read ({e}); kept the saved votes")
    finally:
        save_members(run, members)
        finish(run, meta)
    return run


def update_photos(run: Run, members: dict, meta: dict) -> None:
    """Each current member's official portrait from their caucus website. The caucus pages are read about once a week (or
    sooner when a member has no portrait yet); a portrait is used only when its chamber and district match and the caucus
    names the same member (last name). Saved again when its address changes."""
    cur = [m for m in members.values() if m.get("current")]
    missing = [m for m in cur if not (run.dir / "photos" / f"{m['id']}.jpg").exists()]
    week = (run.today - dt.timedelta(days=7)).isoformat()
    if (meta.get("photos_checked") or "") <= week or (missing and (meta.get("photos_checked") or "") < run.today.isoformat()):
        notes = []
        try:
            found = ct_caucus.photos(run.caucus_get, problems=notes)
        except (FetchError, ValueError) as e:
            print(f"  Connecticut: the caucus websites could not be read ({e}); portraits tried again on the next run", flush=True)
            found = None
        if found is not None:
            for n in notes:
                print(f"  Connecticut portraits: {n}", flush=True)
            for m in cur:
                e = found.get((m["ch"], str(m["d"])))
                if not e:
                    print(f"  Connecticut: no caucus portrait for {m['name']} ({CODE[m['ch']]} District {m['d']})", flush=True)
                elif ct_caucus.norm(m["last"]) not in ct_caucus.norm(e["name"]):
                    print(f"  Connecticut: the {e['source']} lists {e['name']} for {CODE[m['ch']]} District {m['d']}, not "
                          f"{m['name']}; portrait not changed", flush=True)
                else:
                    m["photo_src"] = e["photo"]
            meta["photos_checked"] = run.today.isoformat()
    for m in sorted(cur, key=lambda m: m["id"]):
        src = m.get("photo_src", "")
        if src and not run.out_of_time() and (m.get("photo_saved") != src or not (run.dir / "photos" / f"{m['id']}.jpg").exists()):
            if save_photo(run, m, src):
                m["photo_saved"] = src


def save_photo(run: Run, m: dict, url: str) -> bool:
    """The official portrait, cropped to the page's size (a transparent background becomes white). False if it could not
    be read (tried again on the next run)."""
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    try:
        raw = None
        full = re.sub(r"-\d+x\d+(\.\w+)$", r"\1", url)          # a WordPress size copy: try the full-size original first
        if full != url:
            try:
                raw = run.caucus_get(full, binary=True)
                Image.open(io.BytesIO(raw)).verify()
            except Exception:          # noqa: BLE001 - no original: the listed copy
                raw = None
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw or run.caucus_get(url, binary=True))))
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            back = Image.new("RGBA", img.size, (255, 255, 255, 255))
            back.alpha_composite(img)
            img = back
        img = ImageOps.fit(img.convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.25))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
        return True
    except Exception as e:      # a missing portrait never stops the update
        print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
        return False


def public_config(meta: dict) -> dict:
    # Members have no page of their own on the General Assembly's website (only on caucus websites, not linked here).
    return {"sumLabel": "Statement of Purpose", "sumNote": "the General Assembly’s own description of the bill",
            "memberLink": {"h": "Official list of representatives", "s": "Official list of senators"}}


def finish(run: Run, meta: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
