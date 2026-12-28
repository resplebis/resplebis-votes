"""Rhode Island General Assembly connector for the state legislatures pages.

Official sources (no key needed; none of these sites' robots.txt rules close the pages read here):

  votes.rilegislature.gov, the General Assembly's floor-vote website: one page per roll call, usually posted the same day,
      with the sequence number, date and time, the calendar item (bill and motion), the totals and each member's vote.
      Members are named by surname only; the presiding officer appears as "Mr. Speaker", "Mr. President" or "Madam
      President". Each page says it is not the official record: that is the House or Senate Journal of the day.
  www.rilegislature.gov: the House and Senate Journals (PDF), which say how each roll call came out and print the names of
      those voting yea and nay; the member list (district, party, cities and towns, email, phone, leadership post, photo);
      each member's biography page (committees); and the official photos.
  webserver.rilegislature.gov: each bill's official text (title and the "Explanation by the Legislative Council"), the
      Office of Law Revision's lists of public laws by bill and of vetoes.

The bill status website (status.rilegislature.gov) asks automated readers to stay out of the whole site, so it is never
read: bill pages show floor votes and final outcomes, not committee steps.

A vote is published when every name on its page matches one member serving that day (the presiding officer is the one member
serving not named otherwise, and must be the Speaker or President of that day), every member serving that day is on it, and
the marks add up to the page's totals. Its official result comes from that day's Journal, whose lists of yeas and nays must
agree with the page name by name. Until the Journal is out (usually one to five days; the last day of a session waits until
the next sitting) the vote is shown with its totals and says so. Anything that does not check out is held back, tried again on
later runs and listed on the page.
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import json
import logging
import re
import time
import unicodedata

from common import FetchError, fetch, read_json, write_json
import roster_check

VOTES = "https://votes.rilegislature.gov"
SITE = "https://www.rilegislature.gov"
WEB = "https://webserver.rilegislature.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "RI", "slug": "rhode-island", "name": "Rhode Island", "body": "Rhode Island General Assembly", "capital": "Providence",
    # 75 House and 38 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 38, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 75,
              "district": "House district"},
    },
    "districts": 75,
    # The members elected Nov. 3, 2026 take office Tuesday, Jan. 5, 2027, when the 2027 session opens (R.I. Const. art. IV,
    # sec. 1 and art. VI, sec. 3). Until then the official list, and this page, show the members serving now.
    "term": {"start": "2026-11-04", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "zooms": [
        ["Providence area", [-71.50, 41.76, -71.33, 41.88]],
        ["Warwick and Cranston", [-71.56, 41.64, -71.36, 41.80]],
        ["Pawtucket and Woonsocket", [-71.58, 41.84, -71.33, 42.02]],
        ["Newport and Aquidneck Island", [-71.40, 41.45, -71.17, 41.66]],
        ["South County", [-71.87, 41.30, -71.40, 41.62]],
    ],
    "credit": {"h": "State of Rhode Island General Assembly", "s": "State of Rhode Island General Assembly"},
    "words": {"X": "Not voting", "A": "Recused"},
    "tally": [["X", "not voting"], ["A", "recused"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": "https://status.rilegislature.gov/",
        "voter_lookup": "https://vote.sos.ri.gov/",
        "boundaries": "https://vote.sos.ri.gov/",
        "elections": "https://elections.ri.gov/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='44'"},
    "about": {
        "sources": "Votes: the General Assembly’s <a href=\"https://votes.rilegislature.gov/\" rel=\"noopener\">floor-vote website</a>, which "
                   "lists every member’s vote on each roll call, and the official House and Senate Journals, which give each vote’s "
                   "result. Bills: each bill’s official text and the Office of Law Revision’s lists of public laws and vetoes. Members: the "
                   "General Assembly’s member list and biography pages. District map: the U.S. Census Bureau’s copy of Rhode Island’s House "
                   "and Senate districts. Address lookup: the U.S. Census Bureau geocoder. The General Assembly’s bill status website asks "
                   "automated readers not to use it, so committee steps are not shown; each bill’s full history is on "
                   "<a href=\"https://status.rilegislature.gov/\" rel=\"noopener\">status.rilegislature.gov</a>.",
        "districts_title": "House and Senate districts",
        "districts": "Rhode Island has 75 House districts and 38 Senate districts. They are drawn separately, so a House district and the "
                     "Senate district with the same number are different places. Your address has one representative and one senator. Use "
                     "the House and Senate buttons above the map to switch maps. Near a district line, check your voter record on the "
                     "Secretary of State’s <a href=\"https://vote.sos.ri.gov/\" rel=\"noopener\">voter information center</a>.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Not voting:</b> the member did not vote; the vote record does not say whether they were "
                 "absent. <b>Recused:</b> the member stepped aside from the vote. <b>Not in office:</b> the member was not serving when the "
                 "vote happened. <b>Passage:</b> most bills need a majority of the members voting; overriding a governor’s veto takes "
                 "three-fifths of the members present and voting in each chamber. <b>In concurrence:</b> the chamber passes a bill the "
                 "other chamber already passed. <b>Substitute A, B…:</b> a new version of a bill, usually written by the committee. "
                 "<b>Consent calendar:</b> uncontested bills passed together with one roll call. <b>Proxy votes:</b> a House rule lets "
                 "an absent representative vote by proxy; the vote record shows these as ordinary votes, and a note says so where the "
                 "House Journal records it.",
        "listed": "Every recorded floor roll call on a bill or resolution in the House and Senate since the 2025 session: passage, "
                  "amendments, consent calendars, veto overrides and motions about a bill. Not listed: votes taken by voice, which have no "
                  "member-by-member record; attendance roll calls; and votes on nominations and appointments, which are about no bill. "
                  "Committee votes are not included.",
        "who": "Party is shown as the General Assembly’s member list gives it today, or as it gave it when the member left.",
    },
}

CODE = {"h": "House", "s": "Senate"}
CHAMBER = {"h": "House", "s": "Senate"}
PARTY = {"Democrat": "D", "Democratic": "D", "Republican": "R", "Independent": "I", "Unaffiliated": "U"}
MARK = {"Y": "Y", "N": "N", "NV": "X", "R": "A"}          # the vote page's marks -> this site's
DELAY = {"votes": 1.0, "site": 1.0, "web": 1.0}          # seconds between requests to each server (none of them asks for a pause)
BUDGET_MINUTES = 40        # Rhode Island's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95           # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
MAX_FAILURES = 6           # consecutive failed requests before a server is left alone for the day
PHOTO_SIZE = (208, 256)
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FULL_MONTHS = ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"]
# What the build counts as a bill's main votes, and as votes about amendments.
KEY_STEP = re.compile(r"^(Passage|Veto override)\b")
AMEND = re.compile(r"^Floor amendment\b")

# Seat changes in the 2025-2027 term (see EDITING.md). The member list shows only who serves today, so the members who left,
# and the day each member's service began or ended, are kept here. Vote pages name members by surname only, so these dates
# decide whose vote a name is.
TERM_2025 = "2025-01-07"
CHANGES = [
    # Senate District 4: Senate President Dominick Ruggerio died April 21, 2025 (Senate Journal, April 30, 2025). Stefano V.
    # Famiglietti won the special election of Aug. 5, 2025 and was sworn in Aug. 14, 2025 (General Assembly press release,
    # Jan. 6, 2026).
    {"ch": "s", "d": "4", "name": "Dominick Ruggerio", "last": "Ruggerio", "first": "Dominick", "party": "D", "from": TERM_2025, "to": "2025-04-21",
     "url": SITE + "/senators/Ruggerio/Pages/Biography.aspx"},
    {"ch": "s", "d": "4", "name": "Stefano V. Famiglietti", "from": "2025-08-14"},
    # House District 31: Julie Casimiro resigned at the close of Aug. 31, 2026. The seat is vacant until the member elected
    # Nov. 3, 2026 takes office (the House's list of representatives, Sept. 1, 2026, and the House Journal of Dec. 1, 2026).
    {"ch": "h", "d": "31", "name": "Julie Casimiro", "last": "Casimiro", "first": "Julie", "party": "D", "from": TERM_2025, "to": "2026-08-31",
     "url": SITE + "/representatives/default.aspx"},          # her biography page was taken down
]
# The presiding officers, whom vote pages call "Mr. Speaker", "Mr. President" or "Madam President". K. Joseph Shekarchi was
# Speaker until May 7, 2026, when the House elected Christopher R. Blazejewski (House Journal, May 7, 2026); Dominick Ruggerio
# was President of the Senate until his death on April 21, 2025, and Valarie J. Lawson from April 29, 2025 (Senate Journal,
# April 29, 2025). After the last date here, the presiding officer is the member the member list names Speaker or President.
CHAIRS = [
    {"ch": "h", "last": "Shekarchi", "from": TERM_2025, "to": "2026-05-07"},
    {"ch": "h", "last": "Blazejewski", "from": "2026-05-07"},
    {"ch": "s", "last": "Ruggerio", "from": TERM_2025, "to": "2025-04-21"},
    {"ch": "s", "last": "Lawson", "from": "2025-04-29"},
]
# The member list misspells one surname (the vote pages, Journals, photo and biography page agree on the other spelling).
NAME_FIX = {"Apollonio": "Appollonio"}


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def ap(iso: str) -> str:
    """'2026-06-02' -> 'June 2, 2026'"""
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def parse_bill(text: str):
    """'H 7183', 'H7183', 'HB 7183', '2026-H 7183', 'House Bill 7183', 'House Resolution No. 8639', 'S 2260' -> 'H7183', 'S2260'.
    Bills and resolutions share one series of numbers in each chamber, so the chamber and number name the measure."""
    t = squeeze(str(text or "")).upper().replace(".", "")
    t = re.sub(r"^\d{2,4}\s*-\s*", "", t)
    m = re.match(r"(HOUSE|SENATE)\s+(?:JOINT\s+)?(?:BILL|RESOLUTION)\s*(?:NO\s*)?", t)
    if m:
        t = m.group(1)[0] + " " + t[m.end():]
    m = re.fullmatch(r"([HS])\s?(?:B|R|JR|J)?\s*(?:NO\s*)?0*(\d{1,4})(?:\s*SUB\s*[A-Z])?", t)
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    """'H7183' -> 'H 7183'"""
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key or ""


def year_of(session: str) -> int:
    return int(session[:4])


def session_key(session: str) -> str:
    return session[:4] if session.endswith("rs") else session


SESSION_HINT = "a year like 2027"


def highlight_session(value, added: dt.date) -> str | None:
    v = str(value or "").strip().lower()
    if not v:
        return f"{added.year}rs"
    m = re.fullmatch(r"(\d{4})(rs)?", v)
    return m.group(1) + "rs" if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def first_tuesday(year: int) -> dt.date:
    d = dt.date(year, 1, 1)
    return d + dt.timedelta(days=(1 - d.weekday()) % 7)


def term_start(year: int) -> str:
    """Members elected in November of an even year take office the first Tuesday of the next January (art. IV, sec. 1):
    Jan. 7, 2025; Jan. 5, 2027."""
    return first_tuesday(year + (year % 2 == 0)).isoformat()


def current_term(today: dt.date) -> str:
    y = today.year if today.year % 2 else today.year - 1
    while today.isoformat() < term_start(y):
        y -= 2
    return term_start(y)


def session_over(year: int, today: dt.date) -> bool:
    """Each January session's bills die when it ends (a new session begins each January with new numbers); a session
    usually rises in June, and after June it meets only to take up vetoes or nominations."""
    return today.year > year or today.month > 6


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = {k: -99.0 for k in DELAY}
        self.failures = {k: 0 for k in DELAY}
        self.dir = data / "states" / "ri"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Rhode Island): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        """One page, a second after the last one from the same server. Consecutive failures are counted, so a server that is
        down is left alone for the rest of the run."""
        kind = "votes" if url.startswith(VOTES) else "web" if url.startswith(WEB) else "site"
        if self.failures[kind] >= MAX_FAILURES:
            raise FetchError(f"{url.split('/')[2]} did not answer earlier in this run")
        wait = self.last[kind] + DELAY[kind] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            out = fetch(url, timeout=90, tries=3, binary=binary)
            self.failures[kind] = 0
            return out
        except FetchError as e:
            if "HTTP 404" not in str(e):
                self.failures[kind] += 1
            raise
        finally:
            self.last[kind] = time.monotonic()

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures["votes"] >= MAX_FAILURES)


def page_lines(fragment: str) -> list[str]:
    """An HTML fragment's lines of text ('<br />' ends a line)."""
    x = re.sub(r"<br\s*/?>", "\n", fragment or "", flags=re.I)
    x = htmlmod.unescape(re.sub(r"<[^>]+>", "", x)).replace("\xa0", " ")
    return [squeeze(line) for line in x.split("\n") if squeeze(line)]


def pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)          # it notes every unusual font
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)


# ---------------------------------------------------------------- members

def surname_key(name: str) -> str:
    """How a surname is compared: letters only, without Jr. or III ('ShallcrossSmith', 'Shallcross Smith' -> 'shallcrosssmith';
    'Read, III' -> 'read'; "O'Brien" -> 'obrien')."""
    n = re.sub(r",?\s+(?:jr|sr|ii|iii|iv)\.?$", "", fold(name).strip(), flags=re.I)
    return re.sub(r"[^a-z]", "", n)


def member_id(ch: str, name: str) -> str:
    return f"{ch}-" + re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")


def list_rows(run: Run) -> list[dict] | None:
    """Every row of the General Assembly's member list (a SharePoint list page with its rows as JSON, 30 to a page)."""
    url, rows, seen = f"{SITE}/Lists/legislationInformation/AllItems.aspx", [], set()
    for _ in range(12):
        page = run.get(url)
        m = re.search(r"ListData\s*=\s*(\{.*?\});\s*(?:var |</script>|\n)", page, re.S)
        if not m:
            return None
        doc = json.loads(m.group(1))
        for r in doc.get("Row") or []:
            # the list's text keeps web escapes ('O&#39;Brien', 'David&nbsp; Morales')
            r = {k: htmlmod.unescape(v).replace("\xa0", " ") if isinstance(v, str) else v for k, v in r.items()}
            if r.get("ID") not in seen:
                seen.add(r.get("ID"))
                rows.append(r)
        nxt = doc.get("NextHref")
        if not nxt:
            return rows
        url = f"{SITE}/Lists/legislationInformation/AllItems.aspx" + htmlmod.unescape(nxt).replace("\\u0026", "&")
    return rows


def committees_of(page: str) -> list[str]:
    """The committee lines at the top of a biography page: 'Member, Senate Committee on Commerce' -> 'Commerce';
    'Chairwoman, House Judiciary Committee' -> 'Judiciary (chair)'; 'First Vice Chair, House Finance Committee' ->
    'Finance (first vice chair)'. The pages break lines inside a name with inline tags and line breaks, so only block
    tags start a new line."""
    page = re.sub(r"(?is)<(script|style).*?</\1>", "", page)
    page = re.sub(r"\s+", " ", page)
    page = re.sub(r"(?i)</?(?:h\d|p|li|ul|ol|div|br|tr|td|table|section)\b[^>]*>", "\n", page)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", "", page)).replace("\xa0", " ").replace("\u200b", "")
    out = []
    for line in text.split("\n"):
        line = squeeze(line).rstrip(" ,.;")
        m = re.match(r"(Co-Chair\w*|Chair(?:man|woman|person)?|(?:First |Second |1st |2nd )?Vice[- ]Chair(?:man|woman|person)?|Deputy Chair\w*|"
                     r"Secretary|Member)\s*,\s*(?:the\s+)?(.+)$", line, re.I)
        if not m or len(m.group(2)) > 90:
            continue
        role, body = m.group(1).lower(), m.group(2)
        name = None
        if c := re.match(r"(?:(?:House|Senate)\s+)?(?:Standing\s+)?Committee\s+on\s+(.+)$", body, re.I):
            name = c.group(1)
        elif c := re.match(r"(?:House|Senate)\s+(.+?)\s+Committee$", body, re.I) or re.match(r"(?!.*\b(?:Commission|Council|Board|Caucus)\b)(.+?)\s+Committee$", body, re.I):
            name = c.group(1)
        elif c := re.match(r"Permanent\s+(Joint\s+Committee\s+on\s+.+)$", body, re.I):
            name = c.group(1)
        elif c := re.match(r"(?:House|Senate)\s+(.+?\s+Subcommittee(?:\s+on\s+.+)?)$", body, re.I):
            name = c.group(1)
        elif c := re.match(r"(?:House|Senate)\s+([A-Z][\w&' ]+)$", body):          # 'Member, House Finance' (the word Committee left off)
            name = c.group(1)
        elif out and re.match(r"[A-Z][\w&' ]+$", body) and not re.search(r"\b(?:Commission|Council|Board|Caucus|Association)\b", body):
            name = body          # 'First Vice Chair, State Government and Elections', under other committee lines
        if not name:
            continue
        role = ("" if role == "member" else "co-chair" if role.startswith("co-") else "chair" if role.startswith("chair")
                else role.split(",")[0].replace("-", " ").replace("1st ", "first ").replace("2nd ", "second ").replace("chairman", "chair").replace("chairwoman", "chair").replace("chairperson", "chair"))
        out.append(squeeze(name) + (f" ({role})" if role else ""))
    return list(dict.fromkeys(out))


def save_photo(run: Run, m: dict, url: str) -> None:
    """The official photo: once per member, and again when a new term starts."""
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    newest = max(t["from"] for t in m["terms"])
    if run.args.skip_photos or m.get("photo_for") == newest and (photos / f"{m['id']}.jpg").exists():
        return
    try:
        raw = run.get(url, binary=True)
        img = ImageOps.fit(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.2))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
        m["photo_for"] = newest
    except Exception as e:      # a missing photo never stops the update
        print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)


DETAILS_VERSION = 2          # raise to read every biography page again after a change to committees_of


def update_details(run: Run, members: dict) -> None:
    """Committees (from each member's biography page) and photos: new members first, then everyone about once a week."""
    today, week = run.today.isoformat(), (run.today - dt.timedelta(days=6)).isoformat()
    todo = sorted((m for m in members.values() if m.get("current") and m.get("bio")
                   and ((m.get("details_checked") or "") < week or m.get("details_v") != DETAILS_VERSION)),
                  key=lambda m: (m.get("details_v") == DETAILS_VERSION, m.get("details_checked") or ""))
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    never = sum(1 for m in todo if not m.get("details_checked") or m.get("details_v") != DETAILS_VERSION)
    for m in todo[:max(never, 20)]:
        if run.out_of_time():
            break
        try:
            got = committees_of(run.get(m["bio"]))
            if got or not m.get("committees"):
                m["committees"] = got
            m["details_checked"], m["details_v"] = today, DETAILS_VERSION
        except FetchError as e:
            print(f"  biography page of {m['name']} could not be read ({e})", flush=True)
    for m in members.values():
        if m.get("current") and m.get("photo_file"):
            if run.out_of_time():
                break
            save_photo(run, m, f"{SITE}/LegislationPictures/{m['photo_file']}")


def spelled(name: str) -> str:
    """A name with the member list's misspellings put right (NAME_FIX)."""
    for bad, good in NAME_FIX.items():
        name = re.sub(rf"\b{bad}\b", good, name)
    return name


def update_members(run: Run) -> dict:
    """Today's members from the member list; the members who left, and seat changes, from CHANGES."""
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    today = run.today.isoformat()
    try:
        rows = list_rows(run)
    except (FetchError, ValueError) as e:
        run.problem(f"the General Assembly's member list could not be read ({e}); kept the saved members")
        return members
    if rows is None:
        run.problem("the General Assembly's member list has changed its layout; kept the saved members")
        return members
    seats = {ch: CONFIG["chambers"][ch]["seats"] for ch in "hs"}
    got = {"h": [], "s": []}
    for r in rows:
        ch = {"House": "h", "Senate": "s"}.get(squeeze(r.get("chamber")))
        d = squeeze(r.get("district")).split(".")[0]
        last = squeeze(r.get("last_name"))
        if ch and d.isdigit() and last and squeeze(r.get("ActiveFlag")) == "Yes" and last.lower() != "vacant":
            got[ch].append((str(int(d)), r))
    for ch in "hs":
        if len({d for d, _ in got[ch]}) < seats[ch] * 0.9:
            run.problem(f"only {len(got[ch])} {CODE[ch]} members could be read in the member list; kept the saved members")
            return members
    start = current_term(run.today)
    # Between Election Day and the day the new members take office, the list may already show members-elect: they are not added
    # (and no one is marked as having left) until the new term begins.
    nxt = term_start(run.today.year + (run.today.year % 2 == 0))
    waiting = nxt > today and today >= CONFIG["term"]["election"][:4] + "-11-01" and today[:4] == CONFIG["term"]["election"][:4]
    fresh = run.today <= dt.date.fromisoformat(start) + dt.timedelta(days=45)
    roster_check.listed(run)
    if not waiting:
        for ch in "hs":
            roster_check.listed(run, ch, [(d, f"{squeeze(r.get('first_name'))} {spelled(squeeze(r['last_name']))}") for d, r in got[ch]])
    listed = set()
    for ch in "hs":
        for d, r in got[ch]:
            last = spelled(squeeze(r["last_name"]))
            plain = re.sub(r",?\s+(?:Jr|Sr|II|III|IV)\.?$", "", last)
            first = squeeze(r.get("first_name"))
            display = squeeze(r.get("legislator_name")) or f"{first} {last}"
            display = spelled(display)
            mid = next((m["id"] for m in members.values() if m["ch"] == ch and m.get("d") == d and m.get("current")
                        and surname_key(m["last"]) == surname_key(plain)), None) or member_id(ch, f"{first} {plain}")
            if mid not in members and waiting and doc.get("members"):
                print(f"  {display} ({CODE[ch]} District {d}) is new to the list before the new term begins; added when it does", flush=True)
                continue
            m = members.setdefault(mid, {"id": mid, "ch": ch, "first_seen": today})
            listed.add(mid)
            change = next((c for c in CHANGES if c["ch"] == ch and c["d"] == d and "to" not in c and surname_key(c["name"].split()[-1]) == surname_key(plain)), None)
            since = change["from"] if change else m.get("since") or (start if fresh or not doc.get("members") else today)
            if m.get("d") and m["d"] != d:
                run.problem(f"{display} ({CODE[ch]}) is now listed for District {d}, not {m['d']}")
            email = re.search(r"[\w.+-]+@[\w.-]+", r.get("email") or "")
            role = squeeze(r.get("leadership_role"))
            bio = next((x for x in (squeeze(r.get("legislator_bioURL")), squeeze(r.get("legislator_bioURL.desc"))) if re.match(r"https?://|/", x)), "")
            if bio.startswith("/"):
                bio = SITE + bio
            party = squeeze(r.get("political_party"))
            m.update({
                "name": display, "last": plain, "first": first, "d": d, "party": PARTY.get(party, party),
                "county": ("Communities: " + squeeze(r.get("city"))) if squeeze(r.get("city")) else "",
                "office": [], "phone": squeeze(r.get("phone")), "email": email.group(0) if email else "", "contact": "",
                "role": role, "leader": "h" if role == "Speaker of the House" else "s" if role == "President of the Senate" else None,
                "url": bio.replace(" ", "%20") or SITE + ("/representatives/default.aspx" if ch == "h" else "/senators/default.aspx"), "bio": bio.replace(" ", "%20"),
                "photo_file": squeeze(r.get("file_Name")),
                "since": since, "since_exact": bool(change), "current": True,          # the list does not say when anyone else first took office
            })
            m.pop("left", None)
            m["terms"] = [t for t in m.get("terms", []) if t.get("to")] + [{"d": d, "from": since, "to": None}]
            if m["party"] not in PARTY.values():
                run.problem(f"the party listed for {display} is new to this page: {m['party'] or 'none'}")
    # Members who left: those in CHANGES with an end date, and anyone no longer listed.
    for c in CHANGES:
        if "to" in c:
            mid = member_id(c["ch"], c["name"])
            m = members.setdefault(mid, {"id": mid, "ch": c["ch"], "first_seen": today})
            m.update({"name": c["name"], "last": c["last"], "first": c.get("first", c["name"].split()[0]), "d": c["d"], "party": c["party"],
                      "current": False, "left": c["to"], "since": c["from"], "terms": [{"d": c["d"], "from": c["from"], "to": c["to"]}],
                      "role": "", "leader": None, "email": "", "contact": "", "office": [], "phone": "", "committees": [], "county": "",
                      "url": c.get("url") or SITE + ("/representatives/default.aspx" if c["ch"] == "h" else "/senators/default.aspx")})
            listed.add(mid)
    for m in members.values():
        if m["id"] not in listed and m.get("current"):
            if waiting:
                listed.add(m["id"])
                continue
            m["current"], m["leader"], m["role"] = False, None, ""
            m["url"] = SITE + ("/representatives/default.aspx" if m["ch"] == "h" else "/senators/default.aspx")          # biography pages are taken down
            m["left"] = (dt.date.fromisoformat(start if fresh and m.get("since", "") < start else today) - dt.timedelta(days=1)).isoformat()
            for t in m.get("terms", []):
                t["to"] = t["to"] or m["left"]
            print(f"  {m['name']} ({CODE[m['ch']]} District {m['d']}) is no longer listed; marked as having left", flush=True)
    for ch in "hs":
        cur = [m for m in members.values() if m["ch"] == ch and m.get("current")]
        twice = sorted({m["d"] for m in cur if sum(x["d"] == m["d"] for x in cur) > 1}, key=int)
        if twice:
            run.problem(f"the member list shows two members for {CODE[ch]} District {', '.join(twice)}")
    update_details(run, members)
    save_members(run, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Rhode Island members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former", flush=True)
    return members


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("since", ""), m["id"]))}, pretty=True)


def serving(members: dict, ch: str, date: str) -> list[dict]:
    """The members of a chamber serving on a day."""
    return [m for m in members.values() if m["ch"] == ch and any(t["from"] <= date <= (t["to"] or "9999") for t in m.get("terms") or [])]


def district_on(m: dict, date: str) -> str:
    return next(t["d"] for t in m["terms"] if t["from"] <= date <= (t["to"] or "9999"))


def chairs_on(members: dict, ch: str, date: str) -> set:
    """Surname keys of who may preside that day: the Speaker or President of that day (CHAIRS), or after the last change
    listed there, the member the list names Speaker or President."""
    out = {surname_key(c["last"]) for c in CHAIRS if c["ch"] == ch and c["from"] <= date <= c.get("to", "9999")}
    last = max(c["from"] for c in CHAIRS if c["ch"] == ch)
    if date > last or not out:
        out |= {surname_key(m["last"]) for m in members.values() if m.get("current") and m["ch"] == ch and m.get("leader") == ch}
    return out


def match_names(entries: list, members: dict, ch: str, date: str) -> tuple[dict, dict, str]:
    """A vote page's names -> {member id: mark}, {member id: district}, or a reason it does not check out."""
    pool = serving(members, ch, date)
    by_key: dict[str, list] = {}
    for m in pool:
        by_key.setdefault(surname_key(m["last"]), []).append(m)
    pos, dist, chair, vacant = {}, {}, None, 0
    for code, name in entries:
        if name.lower() == "vacant":
            vacant += 1
            if code not in ("NV", ""):
                return {}, {}, f"a vacant seat is marked {code}"
            continue
        if re.fullmatch(r"(?:Mr\.|Madam)\s+(?:Speaker|President)", name):
            if chair:
                return {}, {}, "the presiding officer is listed twice"
            chair = (code, name)
            continue
        hits = by_key.get(surname_key(name), [])
        if not hits and code in ("NV", ""):
            # After a member's death the pages kept the name, marked not voting, for the empty seat (Ruggerio, Senate
            # District 4, from April 22, 2025 until the seat was filled): counted as a vacant seat.
            held_seats = {district_on(p, date) for p in pool}
            if any(m["ch"] == ch and surname_key(m["last"]) == surname_key(name) and (m.get("terms") or [])
                   and max(t["to"] or "9999" for t in m["terms"]) < date and m["terms"][-1]["d"] not in held_seats
                   for m in members.values()):
                vacant += 1
                continue
        if len(hits) != 1:
            return {}, {}, f"the name {name} on the page matches {len(hits) or 'no'} {'member' if len(hits) == 1 else 'members'} serving that day"
        m = hits[0]
        if m["id"] in pos:
            return {}, {}, f"{m['name']} is listed twice"
        if code not in MARK:
            return {}, {}, f"the mark {code!r} for {name} is new to this page"
        pos[m["id"]], dist[m["id"]] = MARK[code], district_on(m, date)
    left = [m for m in pool if m["id"] not in pos]
    if chair:
        if len(left) != 1:
            return {}, {}, f"“{chair[1]}” should be the one member serving that day not named otherwise, but {len(left)} are not named"
        m = left[0]
        if surname_key(m["last"]) not in chairs_on(members, ch, date):
            return {}, {}, f"“{chair[1]}” would be {m['name']}, who was not the presiding officer that day"
        if chair[0] not in MARK:
            return {}, {}, f"the mark {chair[0]!r} for {chair[1]} is new to this page"
        pos[m["id"]], dist[m["id"]] = MARK[chair[0]], district_on(m, date)
        left = []
    if left:
        return {}, {}, f"the page does not list {', '.join(m['name'] for m in left)}, who was serving that day"
    seats = CONFIG["chambers"][ch]["seats"]
    if vacant > seats - len(pool):          # a page may also leave a vacant seat out
        return {}, {}, f"the page lists {vacant} vacant {'seat' if vacant == 1 else 'seats'}, and {len(pool)} of {seats} members were serving that day"
    return pos, dist, ""


# ---------------------------------------------------------------- vote pages

DAYS = r"(?:MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)"
ENTRY = re.compile(r'inline-block;">\s*([A-Z]{1,2})?\s*</span>\s*<span>(?:&nbsp;|\s)*([^<]*?)\s*</span>')


def parse_report(page: str) -> dict | None:
    """One vote page: sequence number, date, time, the calendar item's lines, totals and the list of (mark, name)."""
    seq = re.search(r"SEQUENCE\s+NO\.\s*(\d+)", page)
    when = re.search(DAYS + r",\s+([A-Z]+)\s+(\d{1,2}),\s+(\d{4})\s*(?:<br\s*/?>)?\s*(\d{1,2}):(\d\d):(\d\d)\s*([AP])M", page)
    item = re.search(r'font-family:\s*monospace[^>]*>\s*<td[^>]*>(.*?)</td>', page, re.S)
    tot = re.search(r"YEAS\s*-\s*(\d+).*?NAYS\s*-\s*(\d+).*?NOT VOTING\s*-\s*(\d+)(?:.*?RECUSED\s*-\s*(\d+))?", page, re.S)
    if not (seq and when and item and tot) or when.group(1) not in FULL_MONTHS:
        return None
    grid = page[tot.end():]
    entries = [(c or "", htmlmod.unescape(n).replace("\xa0", " ").strip()) for c, n in ENTRY.findall(grid)]
    h = int(when.group(4)) % 12 + (12 if when.group(7) == "P" else 0)
    return {"seq": int(seq.group(1)),
            "date": f"{when.group(3)}-{FULL_MONTHS.index(when.group(1)) + 1:02}-{int(when.group(2)):02}",
            "time": f"{h:02}:{when.group(5)}", "sec": when.group(6),
            "lines": page_lines(item.group(1)),
            "tot": [int(tot.group(1)), int(tot.group(2)), int(tot.group(3)), int(tot.group(4) or 0)],
            "list": ";".join(f"{c} {n}" for c, n in entries)}


def entries_of(s: str) -> list:
    return [tuple(x.split(" ", 1)) if " " in x else (x, "") for x in s.split(";")] if s else []


BILL_IN = re.compile(r"(?:^|[\s/(-])(?:(\d{2,4})\s*-\s*)?([HS])\s*-?\s*(\d{1,4})\b(?:\s*SUB\s*([A-Z]))?", re.I)


def item_bill(lines: list, year: int, chambers: dict) -> tuple[str | None, str]:
    """The bill a vote page's calendar item is about, and its version ('SUB A', 'as amended'), from its first lines:
    'ITEM 1 2026-H 7183', '2026-S 2906 SUB A', '2525 SUB A as amended' (number only: the chamber from the year's bill
    numbers), 'HOUSE BILL 2026 H-8611', 'SENATE BILL - S 2045 sub a'. Nominations ('ITEM 2 0') give None."""
    head = " ".join(lines[:2])
    m = re.match(r"(?:.*?\bITEM\s+(?:\d+\s+)?)?(?:(\d{4}|\d{2})\s*-\s*)?-?\s*([HS])\s*-?\s*(\d{1,4})\b(.*)$", lines[1] if len(lines) > 1 else "", re.I) if len(lines) > 1 else None
    version = ""
    if m and m.group(1) and int(m.group(1)) not in (year, year % 100):
        return None, ""          # a bill of another year: never expected (each session's bills die with it)
    if m:
        key = f"{m.group(2).upper()}{int(m.group(3))}"
        version = squeeze(m.group(4))
    else:
        bare = re.match(r"(?:.*?\bITEM\s+\d+\s+)?(\d{1,4})\b(.*)$", lines[1] if len(lines) > 1 else "", re.I)
        if bare and int(bare.group(1)) == 0:
            return None, ""
        if bare:
            n = int(bare.group(1))
            where = chambers.get(n, "")
            key = f"{where}{n}" if len(where) == 1 else None
            version = squeeze(bare.group(2))
        else:
            key = None
            for x in BILL_IN.finditer(head):
                if not x.group(1) or int(x.group(1)) in (year, year % 100):
                    key = f"{x.group(2).upper()}{int(x.group(3))}"
                    break
            # The Senate's own wording: 'SEN ACOSTA No. 2067' / 'SENATE RESOLUTION CONDEMNING …'
            no = re.search(r"\bNo\.?\s*(\d{1,4})\b", head, re.I)
            if key is None and no:
                text, n = " ".join(lines[:3]).upper(), int(no.group(1))
                ch = "S" if re.search(r"\bSENATE\s+(?:BILL|RESOLUTION|JOINT)", text) else "H" if re.search(r"\bHOUSE\s+(?:BILL|RESOLUTION|JOINT)", text) else ""
                where = chambers.get(n, "")
                key = f"{ch}{n}" if ch else f"{where}{n}" if len(where) == 1 else None
    return key, version


def motion_of(lines: list) -> str:
    """What the vote page says the vote was on: override, amend, concur, amended, reconsider, point, passage or ''."""
    text = " / ".join(lines[2:]).upper()
    if re.search(r"NOTWITHSTANDING\s+THE\s+VETO|OVERRIDE", text):
        return "override"
    if re.search(r"PASSAGE OF AMENDMENT|APPROVAL OF AMENDMENT|ADOPTION OF AMENDMENT|(?:^|/ )AMENDMENT\b(?!\s+TO\s+THE\s+CONSTITUTION)", text):
        return "amend"
    if re.search(r"\bRECONSIDER", text):
        return "reconsider"
    if lines and re.match(r"POINT\s+OF\s+ORDER", lines[0], re.I):
        return "point"
    if re.search(r"IN CONCURRENCE", text):
        return "concur"
    if re.search(r"(?:^|/ )(?:PASSAGE )?AS AMENDED(?: /|$)|PASSAGE AS AMENDED", text):
        return "amended"
    if re.search(r"(?:^|/ )PASSAGE(?: /|$)", text):
        return "passage"
    return ""


STEP = {"override": "Veto override", "amend": "Floor amendment", "concur": "Passage in concurrence", "amended": "Passage as amended",
        "passage": "Passage", "reconsider": "Motion to reconsider", "point": "Point of order"}


def kind_of(lines: list) -> str:
    """'roll' (attendance), 'journal' (approving the Journal), 'nomination', 'consent' or 'item'."""
    first = (lines[0] if lines else "").upper()
    text = " ".join(lines).upper()
    if first.startswith("ROLL CALL") and len(lines) == 1:
        return "roll"
    if first.startswith("JOURNAL"):
        return "journal"
    if re.search(r"\bNOMINATION\b|\bAPPOINTMENT\b|\bREAPPOINTMENT\b|ADVICE AND CONSENT", text) and not re.search(r"\b[HS]\s*-?\s*\d{2,4}\b", text.split("ITEM")[-1] if "ITEM" in text else ""):
        return "nomination"
    if "CONSENT" in first or re.fullmatch(r"#\s*\d+", first.strip()):          # the Senate's second calendar of June 10, 2026 is just '#2'
        return "consent"
    return "item"


def bill_chambers(index: dict) -> dict:
    """{number: 'H' or 'S' or 'HS'} from the year's bill-text indexes."""
    out = {}
    for ch in "HS":
        for n in index.get(ch, {}):
            out[int(n)] = out.get(int(n), "") + ch
    return out


def read_days(run: Run, year: int, ch: str, meta: dict) -> list[str] | None:
    """The year's session days with recorded votes, from the floor-vote website's calendar for that year. A past year's
    calendar is read once a week."""
    st = meta.setdefault("days", {}).setdefault(f"{year}{ch}", {})
    week = (run.today - dt.timedelta(days=6)).isoformat()
    if year < run.today.year and st.get("checked", "") >= week and st.get("list") is not None:
        return st["list"]
    try:
        page = run.get(f"{VOTES}/Votes/{CHAMBER[ch]}/{year}")
    except FetchError as e:
        print(f"  the {year} {CODE[ch]} vote calendar could not be read ({e}); tried again on the next run", flush=True)
        return st.get("list")
    days = sorted(set(re.findall(rf"/Votes/{CHAMBER[ch]}/Session/({year}\d{{4}})\b", page)))
    if len(days) < len(st.get("list") or []):
        run.problem(f"the {year} {CODE[ch]} vote calendar lists fewer days than before ({len(days)}, {len(st['list'])} known); kept the saved ones")
        return st["list"]
    st.update({"checked": run.today.isoformat(), "list": days})
    return days


REPORTS_VERSION = 1          # raise when the way vote pages are read changes, so every saved page is parsed again (read again)


def update_reports(run: Run, year: int, meta: dict) -> dict:
    """Read the vote pages of every session day not read yet (and of days in the last few days, which can still grow)."""
    path = run.dir / "reports" / f"{year}.json"
    saved = read_json(path, {}) or {}
    if saved.get("v") != REPORTS_VERSION:
        saved = {"v": REPORTS_VERSION, "days": {}, "pages": {}}
    for ch in "hs":
        days = read_days(run, year, ch, meta) or []
        for day in days:
            iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
            known = saved["days"].get(f"{ch}{day}")
            if known and known["read"] >= (dt.date.fromisoformat(iso) + dt.timedelta(days=3)).isoformat() \
                    and all(i in saved["pages"] for i in known["ids"]):
                continue
            if run.out_of_time():
                run.problem(f"stopped for today with {year} {CODE[ch]} vote pages still to read; they are read on the next run")
                break
            try:
                page = run.get(f"{VOTES}/Votes/{CHAMBER[ch]}/Session/{day}")
            except FetchError as e:
                print(f"  {CODE[ch]} votes of {ap(iso)} could not be read ({e}); tried again on the next run", flush=True)
                continue
            ids = list(dict.fromkeys(re.findall(rf"/Votes/{CHAMBER[ch]}/Report/(\d+)", page)))
            for i in ids:
                if i in saved["pages"]:
                    continue
                if run.out_of_time():
                    break
                try:
                    rec = parse_report(run.get(f"{VOTES}/Votes/{CHAMBER[ch]}/Report/{i}"))
                except FetchError as e:
                    print(f"  {CODE[ch]} vote page {i} could not be read ({e}); tried again on the next run", flush=True)
                    continue
                if not rec:
                    run.problem(f"the {CODE[ch]} vote page {VOTES}/Votes/{CHAMBER[ch]}/Report/{i} could not be understood")
                    continue
                saved["pages"][i] = rec | {"ch": ch, "day": iso}
            if all(i in saved["pages"] for i in ids):
                saved["days"][f"{ch}{day}"] = {"read": run.today.isoformat(), "ids": ids}
            write_json(path, saved)
    return saved


def journal_day(date: str, clock: str) -> str:
    """A sitting that runs past midnight is one legislative day: votes before 6 a.m. belong to the day before."""
    return (dt.date.fromisoformat(date) - dt.timedelta(days=1)).isoformat() if clock < "06:00" else date


def update_votes(run: Run, year: int, members: dict, meta: dict, chambers: dict) -> tuple[dict, list]:
    """Turn the year's vote pages into votes. A roll call can have several pages (the House's consent calendar: one for the
    calendar and one for each bill on it), all with one sequence number. Returns the votes by id, and the Senate's consent
    calendars, whose bills are named only in the Journal."""
    reports = update_reports(run, year, meta)
    held, today, session = meta.setdefault("held", {}), run.today.isoformat(), f"{year}rs"
    meta["no_bill"] = {k: x for k, x in (meta.get("no_bill") or {}).items() if not k.startswith(str(year))}
    groups: dict[tuple, list] = {}
    for i, p in reports["pages"].items():
        groups.setdefault((p["ch"], p["seq"]), []).append((int(i), p))
    old = {}
    for p in (run.dir / "votes" / session).glob("*.json"):
        v = read_json(p, {}) or {}
        if v.get("id"):
            old[v["id"]] = v
    saved, pending, skipped, added = {}, [], {}, 0
    for (ch, seq), pages in sorted(groups.items()):
        pages.sort()
        base = next((p for _, p in pages if kind_of(p["lines"]) == "consent" and not item_bill(p["lines"], year, chambers)[0]), pages[0][1])
        key, vid = f"{year}{ch}{seq}", f"{session}-{ch}-{seq}"
        urls = [f"{VOTES}/Votes/{CHAMBER[ch]}/Report/{i}" for i, _ in pages]
        why = ""
        if any((p["date"], p["time"]) != (base["date"], base["time"]) for _, p in pages):
            why = "its vote pages under this sequence number do not agree on the date or time"
        kind = kind_of(base["lines"])
        if not why and kind in ("roll", "journal", "nomination"):
            skipped[kind] = skipped.get(kind, 0) + 1
            held.pop(key, None)
            continue
        bills, version = [], ""
        for _, p in pages:
            b, ver = item_bill(p["lines"], year, chambers)
            if b and b not in bills:
                bills.append(b)
                version = version or ver
        if not why and not bills and kind != "consent":
            skipped["no bill"] = skipped.get("no bill", 0) + 1
            meta.setdefault("no_bill", {})[key] = " / ".join(base["lines"])[:200]
            held.pop(key, None)
            continue
        vac_nv = 0
        if not why:
            pos, d, why = match_names(entries_of(base["list"]), members, ch, base["date"])
        if not why:
            got = [sum(1 for c in pos.values() if c == k) for k in ("Y", "N", "X", "A")]
            vac = len(entries_of(base["list"])) - len(pos)          # entries for empty seats ('Vacant', or a late member's name)
            if got != base["tot"] and [got[0], got[1], got[2] + vac, got[3]] == base["tot"]:
                vac_nv = vac          # the page counts the empty seat(s) as not voting: members are counted here, with a note
            elif got != base["tot"]:
                why = f"the names add up to {got[0]} Yea, {got[1]} Nay, {got[2]} not voting and {got[3]} recused, but the page’s totals are {', '.join(map(str, base['tot']))}"
        # The pages of one roll call (a consent calendar's) have once disagreed on a member's vote: each version is kept, and
        # the Journal decides which is the roll call (see apply_journals).
        versions: dict[tuple, int] = {}
        vbills: dict[tuple, list] = {}
        for _, p in pages:
            versions[(tuple(p["tot"]), p["list"])] = versions.get((tuple(p["tot"]), p["list"]), 0) + 1
            vbills.setdefault((tuple(p["tot"]), p["list"]), []).append(item_bill(p["lines"], year, chambers)[0])
        alts = []
        for (atot, alist), n in versions.items():
            if why or (atot, alist) == (tuple(base["tot"]), base["list"]):
                continue
            apos, ad, awhy = match_names(entries_of(alist), members, ch, base["date"])
            agot = [sum(1 for c in apos.values() if c == k) for k in ("Y", "N", "X", "A")]
            avac = len(entries_of(alist)) - len(apos)
            if awhy or (agot != list(atot) and [agot[0], agot[1], agot[2] + avac, agot[3]] != list(atot)):
                why = "its vote pages under this sequence number do not agree, and one of them does not check out"
                break
            alts.append({"pos": apos, "d": ad, "n": n, "bills": [b for b in vbills[(atot, alist)] if b],
                         "tot": {"Y": atot[0], "N": atot[1], "X": atot[2], "E": 0, "A": atot[3]}})
        if why:
            if key not in held or held[key].get("stage"):
                run.problem(f"{CODE[ch]} roll call {seq} of {year} held back: {why}")
            held[key] = {"since": (held.get(key) or {}).get("since", today), "ch": ch, "seq": seq, "session": session, "url": urls[0], "why": why,
                         "label": f"{CODE[ch]} roll call {seq}" + (f" on {bill_label(bills[0])}" if bills else "") + f", {ap(base['date'])}"}
            continue
        if not (held.get(key) or {}).get("stage"):
            held.pop(key, None)
        motion = motion_of(next((p["lines"] for _, p in pages if item_bill(p["lines"], year, chambers)[0]), base["lines"]))
        item = re.search(r"\bITEM\s+(\d{1,3})\b(?!\s*-)", " ".join(base["lines"][:2]))
        was = old.get(vid) or {}
        v = {"id": vid, "ch": ch, "session": session, "seq": seq, "date": base["date"], "time": base["time"], "day": journal_day(base["date"], base["time"]),
             "bill": bills[0] if bills else None, "bills": bills if len(bills) > 1 else [], "kind": kind, "motion": motion, "version": version,
             "item": int(item.group(1)) if item else None, "lines": base["lines"],
             "tot": {"Y": base["tot"][0], "N": base["tot"][1], "X": base["tot"][2] - vac_nv, "E": 0, "A": base["tot"][3]},
             "src": urls[0], "srcs": urls[1:], "pos": pos, "d": d, "read": was.get("read") or today}
        v |= {k: was[k] for k in ("q", "act", "res", "note", "jnl", "jmiss") if k in was}
        if vac_nv:
            v["vac_nv"] = vac_nv
        if alts:
            v |= {"alts": alts, "n": versions[(tuple(base["tot"]), base["list"])]}          # not saved: apply_journals settles them
        if kind == "consent" and not bills:
            v |= {k: was[k] for k in ("bill", "bills") if was.get(k)}
            pending.append(v)
            continue
        if not was:
            added += key not in held          # listed as new (run.changed) once apply_journals saves it
        elif (was.get("pos"), was.get("tot")) not in [(pos, v["tot"])] + [(a["pos"], a["tot"]) for a in alts]:
            print(f"  {vid}: the vote page changed; saved the new one", flush=True)
        saved[vid] = v
    for k in [k for k, h in held.items() if k.startswith(str(year)) and (h["ch"], h["seq"]) not in groups]:
        held.pop(k)
    for vid, v in old.items():
        if vid not in saved and not any(p["id"] == vid for p in pending):
            print(f"  {vid} is no longer a listed vote; removed", flush=True)
            (run.dir / "votes" / session / f"{vid}.json").unlink(missing_ok=True)
    print(f"Rhode Island {year}: {len(reports['pages'])} vote pages, {len(groups)} roll calls, {added} new votes, {len(saved)} on bills, "
          f"{len(pending)} Senate consent calendars, not listed: {', '.join(f'{n} {k}' for k, n in sorted(skipped.items())) or 'none'}; "
          f"{sum(1 for k in held if k.startswith(str(year)))} held back", flush=True)
    return saved, pending


# ---------------------------------------------------------------- Journals

JNL_VERSION = 10          # raise when the way Journals are read changes, so every Journal is read again
OPENER = re.compile(r"(?<!\w)(?:The\s+(?:bill|act|senate|house|joint|concurrent|resolution|motion|amendment|consent|nomination|question|"
                    r"veto|appointment|budget)\b|Read\s+and\s+passed\b|Upon\s+motion\b)|(?<![\w,] )(?<![\w,])(?:Article|Page|Sections?)\s+\d")
LIST_HEAD = re.compile(r"\b(YEAS|NAYS|RECUSED|ABSTAINED)\s*[-–]\s*(\d+)\s*:?")          # one House Journal leaves out a colon
ITEM_HEAD = re.compile(r"(?m)^\s*(\d{1,3})\.\s+(?:(\d{2,4})\s*-\s*)?([HS])\s*(\d{1,4})\b(?:\s+SUB\s+([A-Z]))?")
OTHER_HEAD = re.compile(r"(?m)^\s*(\d{1,3})\.\s+(?:The\s+)?(?:Nomination|Appointment|Reappointment|Re-appointment|Election)\b")
CONSENT_HEAD = re.compile(r"(?m)^\s*(?:Appendix\s+)?CONSENT\s+CALENDAR\b")
ITEM2_HEAD = re.compile(r"(?m)^\s*(\d{1,3})\.\s+(House|Senate)\s+(?:Bill|Resolution|Joint\s+Resolution)\s+No\.\s*(\d{1,4})\b")   # '67. House Bill No. 5522'
COMM_HEAD = re.compile(r"(?m)^\s*(House|Senate)\s+(?:Bill|Resolution|Joint\s+Resolution)\s+No\.\s*(\d{1,4})\b")


def journal_url(ch: str, day: str, prefix: bool) -> str:
    """'2026-06-11' -> the Journal's address. The Senate's 2026 file names start with 'SJ '; its 2025 ones do not."""
    y, m, d = day[:4], day[5:7], day[8:10]
    folder = f"housejournals//{y}%20House%20Journals/" if ch == "h" else f"senatejournals//{y}%20Senate%20Journals/"
    return f"{SITE}/journals/{folder}{('HJ%20' if ch == 'h' else 'SJ%20') if prefix else ''}{m}-{d}-{y}.pdf"


def journal_text(text: str) -> str:
    """A Journal's text without page headers ('H.J. -- 3 JOURNAL Tuesday, December 1, 2026'), with plain dashes and quotes."""
    text = text.replace("–", "-").replace("—", "-").replace("“", '"').replace("”", '"').replace("’", "'").replace(" ", " ")
    return "\n".join(x for x in text.splitlines() if not re.match(r"\s*[HS]\.\s?J\.\s*-+\s*\d+\s+JOURNAL\b", x))


def name_list(text: str) -> list[str]:
    """'The Honorable Speaker Blazejewski and Representatives Abney, Ajello, ..., Voas.' -> ['Blazejewski', 'Abney', ...];
    'Senators de la Cruz, Morgan, and Rogers.' -> ['de la Cruz', 'Morgan', 'Rogers']. The list ends at its closing period."""
    t = squeeze(text).lstrip(",;: ")          # 'YEAS – 37:, Senators Acosta, …'
    if not re.match(r"(?:The\s+Honorable|Senators?\b|Representatives?\b|Speaker\b|President\b)", t):
        return []
    end = re.search(r"(?<!\b[A-Z])(?<!\bJr)(?<!\bSr)\.(?=\s|$)", t)
    t = t[:end.start()] if end else t[:600]
    t = re.sub(r"\bThe\s+Honorable\s+(?:Speaker|President)\s+", "", t)
    t = re.sub(r"(?<=[a-z])(?<!\band)\s+(?=(?:Representatives?|Senators?)\s)", ", ", t)          # 'President Dominick Ruggerio Senators Acosta, …'
    t = re.sub(r"\b(?:Representatives?|Senators?)\s+", "", t)
    out = []
    for part in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", t):
        part = part.strip(" ,;")
        if not part or re.fullmatch(r"(?:Jr|Sr|II|III|IV)\.?", part):
            continue
        junk = re.search(r"[\d:]|\b[A-Z]{3,}\b", part)
        if len(part.split()) > 4 or junk:
            # the list's closing period is missing and the next heading follows ('Senator Morgan 50. 2026-H 8544 …')
            head = part[:junk.start()].strip(" ,;") if junk else ""
            if head and len(head.split()) <= 4:
                out.append(head)
            break
        out.append(part)
    return out


TITLES = (r"(?:The\s+Honorable\s+)?(?:(?:Senate|House)\s+)?(?:Majority|Minority|Deputy|Assistant)?\s*(?:Leader|Whip)|Floor\s+Manager|"
          r"(?:Vice[- ]?)?Chair(?:man|woman|person)?|Speaker|President(?:\s+Pro\s+Tempore)?|Representatives?|Senators?")


def amendment_movers(before: str) -> list[str]:
    """Who the Journal says offered a floor amendment: 'By unanimous consent, Chairman Marszalkowski, Majority Leader Kazarian,
    Representatives Slater and Diaz, seconded by …, offer a written motion to amend' -> ['Marszalkowski', 'Kazarian',
    'Slater', 'Diaz']; 'Senator Euer, seconded by Senators …, offers the following written motion to amend' -> ['Euer'].
    (The name under 'Respectfully submitted' is who signed the amendment, often a committee chair, not who offered it.)"""
    flat = squeeze(before)
    m = None
    for m in re.finditer(r"offers?\s+(?:the\s+following\s+|a\s+)?written\s+motion\s+to\s+amend", flat):
        pass
    if not m:
        return []
    head = flat[max(0, m.start() - 600):m.start()]
    head = re.split(r"(?<![A-Z])(?<!\bNo)\.\s+|By\s+unanimous\s+consent,|[:=]\s", head)[-1]
    who = re.split(r",?\s*\bseconded\s+by\b", head)[0]
    who = re.sub(rf"\b(?:{TITLES})\b\.?", " ", who)
    names = [squeeze(x).strip(" ,") for x in re.split(r",|\band\b", who)]
    names = [x for x in names if x]
    return names if names and all(1 <= len(x.split()) <= 3 and re.match(r"(?:(?:de|la|del|van|von|di|da|du)\s+)*[A-Z]", x) for x in names) else []


def journal_blocks(text: str) -> list[dict]:
    """Every roll call a Journal prints: the sentence giving its result, the item it was under (bill and calendar number),
    the bills on a consent calendar, the amendment's sponsor, and the lists of yeas, nays and recusals with their printed totals."""
    text = journal_text(text)
    starts = [m for m in LIST_HEAD.finditer(text) if m.group(1) == "YEAS"]
    out, prev, carry = [], 0, (None, None)
    for i, m in enumerate(starts):
        stop = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        lists = {}
        for h in LIST_HEAD.finditer(text, m.start(), stop):
            if h.group(1) in lists or h.start() > m.start() + 6000:
                break
            nxt = LIST_HEAD.search(text, h.end(), stop)
            body = text[h.end():nxt.start() if nxt and nxt.start() - h.end() < 3000 else min(stop, h.end() + 3000)]
            lists[h.group(1)] = (int(h.group(2)), name_list(body))
        before = text[prev:m.start()]
        flat = squeeze(before)
        rc = list(re.finditer(r"roll\s+call(?:\s+vote)?", flat))          # 'upon a roll call vote with …' or 'on a roll call, 67 members …'
        k = rc[-1].start() if rc else -1
        sentence = ""
        if k >= 0:
            head = flat[:k]
            start = max([head.rfind("========") + 8 if "========" in head else 0]
                        + [x.end() for x in re.finditer(r"(?<![A-Z])(?<!\bNo)(?<!\bSt)(?<!\bJr)(?<!\bSr)\.\s+(?=[A-Z])", head)]
                        + [x.end() for x in LIST_HEAD.finditer(head)]
                        + [x.start() for x in OPENER.finditer(head) if x.start() > len(head) - 600])
            sentence = squeeze(flat[start:k] + rc[-1].group(0) + re.split(r"\s+as follows|:", flat[rc[-1].end():], maxsplit=1)[0]).lstrip("= ").rstrip(" ,")
        heads = [(x.start(), "item", x) for x in ITEM_HEAD.finditer(text, 0, m.start())] + \
                [(x.start(), "other", x) for x in OTHER_HEAD.finditer(text, 0, m.start())] + \
                [(x.start(), "item2", x) for x in ITEM2_HEAD.finditer(text, 0, m.start())] + \
                [(x.start(), "comm", x) for x in COMM_HEAD.finditer(text, 0, m.start())]
        bill, item, head_at = None, None, None
        if heads:
            head_at, kind, x = max(heads, key=lambda h: h[0])
            if kind == "item":
                bill, item = f"{x.group(3)}{int(x.group(4))}", int(x.group(1))
            elif kind == "other":
                item = int(x.group(1))
            elif kind == "item2":
                bill, item = f"{x.group(2)[0]}{int(x.group(3))}", int(x.group(1))
            else:
                bill = f"{x.group(1)[0]}{int(x.group(2))}"
        # The bill a printed floor amendment is to, which can differ from the heading above it (June 11, 2026: S 2045's
        # reconsideration printed under the heading of H 7654); it also covers the passage vote that follows under that heading.
        amd = re.findall(r"FLOOR\s+AMENDMENT\s+TO\s+(?:\d{4}\s*-+\s*)?([HS])\s*-?\s*(\d{1,4})\b", before)
        also = f"{amd[-1][0]}{int(amd[-1][1])}" if amd else carry[1] if carry[0] == head_at else None
        carry = (head_at, also)
        consent = []
        if re.search(r"consent\s+calendar", sentence, re.I):
            sec = [x.end() for x in CONSENT_HEAD.finditer(text, 0, m.start())]
            lo = max(sec[-1] if sec else 0, max((b["end"] for b in out), default=0))
            consent = list(dict.fromkeys(f"{x.group(3)}{int(x.group(4))}" for x in ITEM_HEAD.finditer(text, lo, m.start())))
        movers = amendment_movers(before) if is_amend(sentence) else []
        by = re.findall(r"Respectfully\s+submitted,\s*_*\s*(Representative|Senator|REPRESENTATIVE|SENATOR)\s+([A-Za-z' .-]+?)\s*(?:=|\n|$)", before[-1500:])
        lc = re.findall(r"=+\s*(LC\d+/[\w/]+)\s*=+", before[-1500:])
        y, n = lists.get("YEAS", (0, [])), lists.get("NAYS", (0, []))
        r = lists.get("RECUSED") or lists.get("ABSTAINED") or (0, [])
        objected = bool(re.search(r"\bobjects?\b|\bobjection\b", squeeze(before)[-1500:]))
        out.append({"sentence": sentence, "bill": bill, "also": also if also and bill and also != bill else None,
                    "item": item, "consent": consent, "objected": objected,
                    "movers": movers,
                    "by": (lambda n: n.title() if n.isupper() else n)(squeeze(by[-1][1])) if by and "amend" in sentence.lower() else "", "lc": lc[-1] if lc and "amend" in sentence.lower() else "",
                    "printed": [y[0], n[0], r[0]], "Y": y[1], "N": n[1], "R": r[1], "end": m.end()})
        prev = m.end()
    for b in out:
        b.pop("end")
    return out


def proxies(text: str) -> list[dict]:
    """The House's proxy votes (House Rule 33(e)): who asked, how they were recorded and on which calendar items.
    'he has received a request from Chairman Abney to be recorded in the affirmative for items #1 through #6'."""
    out = []
    flat = squeeze(journal_text(text))
    for m in re.finditer(r"PROXY VOTES\s+(.{0,600}?)\bto be recorded in the (affirmative|negative) for (items?\s*#?\s*\d+(?:\s*(?:through|to|-|and|,)\s*#?\s*\d+)*)", flat):
        who = re.sub(r"\b(?:Chairman|Chairwoman|Chair|Majority|Minority|Deputy|Leader|Whip|Speaker|Pro|Tempore|Representatives?)\b", " ", m.group(1).split("from", 1)[-1])
        names = [squeeze(x) for x in re.split(r",|\band\b", who) if squeeze(x) and squeeze(x)[0].isupper()]
        nums = [int(x) for x in re.findall(r"\d+", m.group(3))]
        items = set(range(nums[0], nums[-1] + 1)) if re.search(r"through|to|-", m.group(3)) and len(nums) == 2 else set(nums)
        out.append({"names": names, "mark": "Y" if m.group(2) == "affirmative" else "N", "items": sorted(items)})
    return out


def find_journal(run: Run, ch: str, day: str, listed: dict) -> tuple[str, bytes] | None:
    """The Journal of a legislative day, if it is out: the address the Journal list gives, else the usual file names."""
    urls = [listed[(ch, day)]] if (ch, day) in listed else [journal_url(ch, day, False), journal_url(ch, day, True)]
    for url in urls:
        try:
            return url, run.get(url, binary=True)
        except FetchError as e:
            if "HTTP 404" not in str(e):
                raise
    return None


def journal_list(run: Run) -> dict:
    """{(chamber, day): address} for the Journals the House and Senate Journal pages list (this year's)."""
    out = {}
    for ch, page in (("h", f"{SITE}/journals/housejournals/SiteAssets/HouseJournal.aspx"), ("s", f"{SITE}/journals/senatejournals/SitePages/senateJournals.aspx")):
        try:
            text = run.get(page)
        except FetchError as e:
            print(f"  the {CODE[ch]} Journal page could not be read ({e})", flush=True)
            continue
        for u in re.findall(r'href="(https?://www\.rilegislature\.gov/journals/[^"]+?\.pdf)"', text, re.I):
            m = re.search(r"(\d\d)-(\d\d)-(\d{4})\.pdf$", u)
            if m:
                out[(ch, f"{m.group(3)}-{m.group(1)}-{m.group(2)}")] = u.replace("http://", "https://")
    return out


def update_journals(run: Run, year: int, meta: dict, days: set) -> dict:
    """Read the Journal of every legislative day with votes, once it is out. Returns {'h2026-06-11': Journal, ...}."""
    path = run.dir / "journals" / f"{year}.json"
    saved = read_json(path, {}) or {}
    todo = sorted((d for d in days if (saved.get(f"{d[0]}{d[1]}") or {}).get("v") != JNL_VERSION), key=lambda d: d[1], reverse=True)
    if not todo:
        return saved
    listed = journal_list(run) if any(d[1][:4] == str(run.today.year) for d in todo) else {}
    tried = meta.setdefault("jnl_tried", {})
    for ch, day in todo:
        key = f"{ch}{day}"
        if run.out_of_time():
            run.problem(f"stopped for today with {year} Journals still to read; they are read on the next run")
            break
        # A Journal not out yet is looked for on every run for two weeks, then once a week (the last day of a session waits
        # until the next sitting, months later).
        if key not in saved and tried.get(key, "") >= (run.today - dt.timedelta(days=6)).isoformat() and \
                day < (run.today - dt.timedelta(days=14)).isoformat() and (ch, day) not in listed:
            continue
        try:
            got = find_journal(run, ch, day, listed)
        except FetchError as e:
            print(f"  the {CODE[ch]} Journal of {ap(day)} could not be read ({e}); tried again on the next run", flush=True)
            continue
        tried[key] = run.today.isoformat()
        if not got:
            continue
        url, raw = got
        try:
            text = pdf_text(raw)
        except Exception as e:          # one unreadable Journal never stops the rest
            print(f"  the {CODE[ch]} Journal of {ap(day)} could not be read ({type(e).__name__}: {e}); will retry", flush=True)
            continue
        saved[key] = {"v": JNL_VERSION, "ch": ch, "date": day, "url": url, "blocks": journal_blocks(text), "proxies": proxies(text) if ch == "h" else []}
        tried.pop(key, None)
        write_json(path, dict(sorted(saved.items())))
    print(f"Rhode Island {year} Journals: {len(saved)} read, {sum(1 for d in days if f'{d[0]}{d[1]}' not in saved)} not out yet", flush=True)
    return saved


# ---------------------------------------------------------------- what each vote was on, and its official result

def journal_member(name: str, by_key: dict) -> str | None:
    """A Journal's name ('Blazejewski', 'Valarie J. Lawson', 'Shallcross Smith') -> the one member serving that day. The 2025
    Senate Journals were scanned, so a name one letter off from exactly one member's is taken as that member's."""
    words = name.split()
    for k in (surname_key(name), surname_key(words[-1]) if words else "", surname_key(" ".join(words[-2:])) if len(words) > 1 else ""):
        if k in by_key:
            return by_key[k]
    k = surname_key(name)
    near = [mid for key, mid in by_key.items() if len(k) >= 5 and abs(len(key) - len(k)) <= 1 and one_off(k, key)]
    return near[0] if len(near) == 1 else None


def one_off(a: str, b: str) -> bool:
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    a, b = sorted((a, b), key=len)
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def journal_ids(b: dict, members: dict, ch: str, date: str) -> dict:
    by_key = {surname_key(m["last"]): m["id"] for m in serving(members, ch, date)}
    out = {}
    for k in ("Y", "N", "R"):
        ids = []
        for n in b[k]:
            words = n.split()
            # two names run together where a comma is missing ('de la Cruz Morgan')
            split = next(([by_key[surname_key(" ".join(words[:i]))], by_key[surname_key(" ".join(words[i:]))]]
                          for i in range(1, len(words)) if surname_key(n) not in by_key
                          and surname_key(" ".join(words[:i])) in by_key and surname_key(" ".join(words[i:])) in by_key), None)
            ids += split or [journal_member(n, by_key)]
        out[k] = ids
    return out


def question(sentence: str, motion: str, lines: list, objected: bool = False) -> tuple[str, str]:
    """(step, result) from the Journal's sentence: 'The bill marked Substitute "A" is read and passed, in concurrence, …' ->
    ('Passage in concurrence', 'Passed'); 'The motion to amend fails …' -> ('Floor amendment', 'Rejected')."""
    s = sentence.lower()
    failed = bool(re.search(r"\bfails?\b|\bfailed\b|\bnot\s+(?:pass|passed|prevail|adopted|sustained|carried)\b|\bis lost\b|\bdefeated\b|\brejected\b", s))
    art = re.match(r"\s*article\s+(\d+)", s)
    if "allowed to proceed" in s and objected:
        return "Motion to proceed despite an objection to immediate consideration", "Rejected" if failed else "Adopted"
    if "ruling of the chair" in s:
        return "Motion to sustain the presiding officer’s ruling", "Overturned" if failed else "Sustained"
    part = re.search(r"\b((?:page\s+\d+,\s*)?sections?\s+\d[\w.]*.*?),?\s+(?:prevails?|fails?)\b", sentence, re.I)
    if part and (re.search(r"\bpassed\b", s) or re.match(r"\s*(?:page\s+\d+,\s*)?sections?\s+\d", s)):          # voting in sections
        return f"Part of the bill voted on separately ({part.group(1).lower()})", "Failed" if failed else "Passed"
    if "veto" in s and re.search(r"override|overrid|notwithstanding", s):
        return "Veto override", "Not overridden" if failed else "Overridden"
    if "consent calendar" in s:
        return ("Passage" + (" in concurrence" if "concurrence" in s else "") + " on the consent calendar (uncontested bills passed together)",
                "Failed" if failed else "Passed")
    if re.search(r"motion to amend|amendment\b", s) and not art:
        return "Floor amendment", "Rejected" if failed else "Adopted"
    if art:
        return f"Article {art.group(1)} of the budget" + (", as amended" if "as amended" in s else ""), "Rejected" if failed else "Adopted"
    if "reconsider" in s:
        return "Motion to reconsider", "Rejected" if failed else "Adopted"
    if re.search(r"\bpass(?:ed|es|age)?\b|\bprevails?\b", s):          # also 'is read and fails passage'
        act = "Passage" + (" as amended" if "as amended" in s else "")
        if "concurrence" in s:
            act += (", in concurrence" if "as amended" in s else " in concurrence")
        return act, "Failed" if failed else "Passed"
    return provisional(motion, lines), ""


def article_of(lines: list) -> str:
    """The budget article a vote page is about ('ARTICLE 11'), if any."""
    return next((re.match(r"ARTICLE\s+(\d+)\b", x, re.I).group(1) for x in lines if re.match(r"ARTICLE\s+\d+\b", x, re.I)), "")


def journal_question(sentence: str) -> str:
    """The Journal's sentence without its count ('The act is read and passed, in concurrence, upon a roll call vote, with 37
    members voting in the affirmative …' -> 'The act is read and passed, in concurrence.'), kept for searching votes."""
    q = re.sub(r"\s*,?\s*\b(?:on|upon)\s+a\s+roll\s+call(?:\s+vote)?(?![a-z]).*?(?:\bnegative\b(?:,?\s+and\s+\d+\s+members?\s+abstaining)?|$)", "",
               sentence, count=1, flags=re.I | re.S).strip(" ,.")
    q = re.sub(r"\s*,?\s*needing\s+a\s+\S+\s+vote\s+to\s+override\s*$", "", q, flags=re.I).strip(" ,.")
    return (q[0].upper() + q[1:] + ".") if q else ""


def yn(y: int, n: int) -> str:
    return f"{y} {'yea' if y == 1 else 'yeas'} and {n} {'nay' if n == 1 else 'nays'}"


def said_totals(sentence: str):
    """(yeas, nays) as a Journal's sentence words them, if it does."""
    y = re.search(r"(\d+)\s+(?:Senators?|members?|Representatives?)\s+voting\s+in\s+the\s+affirmative", sentence)
    n = re.search(r"(\d+)\s+(?:Senators?|members?|Representatives?)\s+voting\s+in\s+the\s+negative", sentence)
    return (int(y.group(1)), int(n.group(1))) if y and n else None


def journal_diff(v: dict, x: dict, members: dict) -> list:
    """'Elaine J. Morgan (nay on the vote website, not listed in the Journal)' for each member the two copies differ on."""
    page = {"Y": "yea", "N": "nay", "X": "not voting", "A": "recused"}
    out = []
    for m in sorted(set(v["pos"]) | x["Y"] | x["N"] | x["R"], key=lambda m: members.get(m, {}).get("last", m)):
        lists = [c for c in ("Y", "N", "A") if m in {"Y": x["Y"], "N": x["N"], "A": x["R"]}[c]]
        p = v["pos"].get(m)
        if ([p] if p in ("Y", "N", "A") else []) != lists:
            out.append(f"{members[m]['name'] if m in members else m} ({page.get(p, 'not listed')} on the vote website, "
                       + (f"{page[lists[0]]} in the Journal" if len(lists) == 1 else
                          f"listed as both {' and '.join(page[c] for c in lists)} in the Journal" if lists else "not listed in the Journal") + ")")
    return out


def differ(v: dict, alts: list, members: dict) -> list:
    """The members whose votes differ between the versions of a roll call."""
    ids = sorted({m for a in alts for m in set(a["pos"]) | set(v["pos"]) if a["pos"].get(m) != v["pos"].get(m)})
    return [members[m]["name"] for m in ids if m in members]


def provisional(motion: str, lines: list) -> str:
    """What the vote page itself says the vote was on (its official result waits for the Journal)."""
    n = article_of(lines)
    if n:
        return f"Floor amendment to Article {n} of the budget" if motion == "amend" else f"Article {n} of the budget" + (", as amended" if motion == "amended" else "")
    if lines and "CONSENT" in lines[0].upper():
        return "Passage on the consent calendar (uncontested bills passed together)"
    return STEP.get(motion, "Roll call vote")


def proxy_note(v: dict, j: dict, members: dict) -> str:
    """The House Journal's proxy votes on this calendar item, for members recorded the way the proxy asked."""
    if v["ch"] != "h" or v.get("kind") != "item" or not v.get("item") or not v["lines"][0].upper().startswith("CALENDAR") \
            or v["motion"] == "amend" or v.get("act", "").startswith("Floor amendment"):
        return ""
    by_key = {surname_key(m["last"]): m["id"] for m in serving(members, "h", v["date"])}
    who = []
    for p in j.get("proxies") or []:
        if v["item"] in p["items"]:
            for n in p["names"]:
                mid = journal_member(n, by_key)
                if mid and v["pos"].get(mid) == p["mark"]:
                    who.append(members[mid]["name"])
    if not who:
        return ""
    names = " and ".join(who) if len(who) < 3 else ", ".join(who[:-1]) + " and " + who[-1]
    return (f"The House Journal records that {'the vote of ' if len(who) == 1 else 'the votes of '}{names} {'was' if len(who) == 1 else 'were'} "
            f"cast by proxy, which House Rule 33(e) allows for a member who is absent.")


def minutes(hhmm: str) -> int:
    h, m = (hhmm or "0:0").split(":")[:2]
    return int(h) * 60 + int(m)


def is_amend(sentence: str) -> bool:
    return bool(re.search(r"motion\s+to\s+amend|\bamendment\b", sentence, re.I))


def apply_journals(run: Run, year: int, saved: dict, pending: list, journals: dict, members: dict, meta: dict) -> None:
    """Find each vote in its day's Journal (the same yeas and nays, name by name), take its official result from there, and save
    the votes. The Senate's consent calendars get their bills from the Journal."""
    held, today, session, missing = meta.setdefault("held", {}), run.today.isoformat(), f"{year}rs", 0
    blocks: dict[tuple, list] = {}
    for key, j in journals.items():
        for i, b in enumerate(j["blocks"]):
            ids = journal_ids(b, members, j["ch"], j["date"])
            clean = all(x for k in ("Y", "N", "R") for x in ids[k])
            said = said_totals(b["sentence"])
            marks = [x for k in ("Y", "N", "R") for x in ids[k]]
            fits = (clean and len(ids["Y"]) == b["printed"][0] and len(ids["N"]) == b["printed"][1] and said in (None, (len(ids["Y"]), len(ids["N"])))
                    and len(marks) == len(set(marks)))          # no one listed twice
            blocks.setdefault((j["ch"], j["date"]), []).append({"j": j, "i": i, "b": b, "Y": frozenset(x for x in ids["Y"] if x),
                                                                  "N": frozenset(x for x in ids["N"] if x), "R": frozenset(x for x in ids["R"] if x),
                                                                  "fits": fits, "said": said})
    allv = list(saved.values()) + pending
    by_day: dict[tuple, list] = {}
    for v in allv:
        by_day.setdefault((v["ch"], v["day"]), []).append(v)
    found: dict[str, tuple] = {}
    chosen: dict[str, int] = {}
    for (ch, day), vs in by_day.items():
        bs = blocks.get((ch, day), [])
        used = set()

        def compatible(v, x):
            b = x["b"]
            if v["kind"] == "consent":
                return bool(b["consent"]) or "consent calendar" in b["sentence"].lower()
            if b["consent"] or (b["bill"] is None and b["item"] is not None):
                return False
            return b["bill"] is None or bool({b["bill"], b.get("also")} & set(v.get("bills") or [v["bill"]]))
        for v in sorted(vs, key=lambda v: v["seq"]):
            for k, pos in [(None, v["pos"])] + [(k, a["pos"]) for k, a in enumerate(v.get("alts") or [])]:
                want = (frozenset(m for m, c in pos.items() if c == "Y"), frozenset(m for m, c in pos.items() if c == "N"))
                same = [x for x in bs if x["i"] not in used and (x["Y"], x["N"]) == want and compatible(v, x)]
                # An amendment and the passage vote after it often have the same names: each goes to the entry of its own kind.
                x = next((x for x in same if (v["motion"] == "amend") == is_amend(x["b"]["sentence"])), None) or next(iter(same), None)
                if x:
                    used.add(x["i"])
                    found[v["id"]] = (x, "same")
                    if k is not None:
                        chosen[v["id"]] = k
                    break
        # Roll calls the Journal prints with other names: the Journal follows the order of business, so each one is looked for
        # between the Journal entries of the votes before and after it, on the same bill (or consent calendar).
        order = sorted(vs, key=lambda v: (v["date"], v["time"], v["seq"]))
        groups: dict[tuple, list] = {}
        for k, v in enumerate(order):
            if v["id"] in found or v.get("alts"):
                continue
            lo = max((found[w["id"]][0]["i"] for w in order[:k] if w["id"] in found), default=-1)
            hi = min((found[w["id"]][0]["i"] for w in order[k + 1:] if w["id"] in found), default=10 ** 6)
            groups.setdefault((lo, hi, v["kind"] == "consent", tuple(v.get("bills") or [v["bill"]])), []).append(v)
        for (lo, hi, _, _), gv in groups.items():
            cands = [x for x in bs if lo < x["i"] < hi and x["i"] not in used and compatible(gv[0], x) and (x["b"]["bill"] or gv[0]["kind"] == "consent")]
            if len(cands) == len(gv):
                pairs = list(zip(gv, cands))
            else:
                pairs = []
                for v in gv:
                    same = [x for x in cands if (len(x["Y"]), len(x["N"])) == (v["tot"]["Y"], v["tot"]["N"])
                            or tuple(x["b"]["printed"][:2]) == (v["tot"]["Y"], v["tot"]["N"])]
                    if len(same) == 1 and all(same[0] is not y for _, y in pairs):
                        pairs.append((v, same[0]))
            for v, x in pairs:
                # never pair a roll call with a Journal entry far from it (by any of the Journal's own counts: its names,
                # its list headers or its sentence)
                own = [(len(x["Y"]), len(x["N"])), tuple(x["b"]["printed"][:2])] + ([x["said"]] if x["said"] else [])
                if min(abs(a - v["tot"]["Y"]) + abs(c - v["tot"]["N"]) for a, c in own) <= 4:
                    used.add(x["i"])
                    found[v["id"]] = (x, "near")
    by_seq = {(w["ch"], w["seq"]): w for w in allv}
    for v in sorted(allv, key=lambda v: (v["date"], v["seq"])):
        vid, key = v["id"], f"{year}{v['ch']}{v['seq']}"
        jname = "House Journal" if v["ch"] == "h" else "Senate Journal"
        j_out = f"{v['ch']}{v['day']}" in journals
        x, how = found.get(vid, (None, None))
        alts, n_base = v.pop("alts", None), v.pop("n", None)
        before = json.dumps(v, sort_keys=True)
        note = []
        why = ""
        if x and how == "near" and x["fits"] and (len(x["Y"]), len(x["N"])) == (v["tot"]["Y"], v["tot"]["N"]):
            # no colon: the page shows only what follows the last one
            why = f"the vote website and the {jname} differ on " + "; ".join(journal_diff(v, x, members)[:4])
        if alts and not x:
            why = "its vote pages under this sequence number do not agree on " + ", ".join(differ(v, alts, members)[:4]) + \
                  ("; the Journal agrees with none of them" if j_out else "; the Journal of the day, which decides, is not out yet")
        if not why and not x and j_out and v["kind"] == "item" and not v["motion"] and not article_of(v["lines"]):
            # neither the vote page nor the Journal says what this roll call was on
            why = f"the {jname} does not print this roll call, and its vote page does not say what it was on"
        if why:
            if key not in held:
                run.problem(f"{CODE[v['ch']]} roll call {v['seq']} of {year} held back: {why}")
            held[key] = {"since": (held.get(key) or {}).get("since", today), "ch": v["ch"], "seq": v["seq"], "session": session, "url": v["src"], "why": why,
                         "label": f"{CODE[v['ch']]} roll call {v['seq']}" + (f" on {bill_label(v['bill'])}" if v.get("bill") else "") + f", {ap(v['date'])}",
                         "stage": "journal"}
            (run.dir / "votes" / session / f"{vid}.json").unlink(missing_ok=True)
            saved.pop(vid, None)
            continue
        held.pop(key, None)
        if x:
            b, j = x["b"], x["j"]
            if v["kind"] == "consent" and v["ch"] == "s":
                bills = [k for k in b["consent"] if k]
                if not bills:
                    continue          # a consent calendar of nominations only
                v["bill"], v["bills"] = bills[0], bills if len(bills) > 1 else []
            elif v["kind"] == "consent" and b["consent"] and set(b["consent"]) != set(v.get("bills") or [v["bill"]]):
                mine = v.get("bills") or [v["bill"]]
                extra, gone = [k for k in b["consent"] if k not in mine], [k for k in mine if k not in b["consent"]]
                both = lambda ks: " and ".join(map(bill_label, ks)) if len(ks) < 3 else ", ".join(map(bill_label, ks[:-1])) + " and " + bill_label(ks[-1])
                note.append(f"The {jname}’s list of the bills on this consent calendar differs from the vote website’s pages for it"
                            + (f": it also lists {both(extra)}" if extra else "") + (" and" if extra and gone else ":" if gone else "")
                            + (f" it leaves out {both(gone)}" if gone else "") + ". The bills here are from the vote website’s pages.")
            v["act"], v["res"] = question(b["sentence"], v["motion"], v["lines"], b.get("objected", False))
            if not v["res"] and b["sentence"]:
                note.append(f"The {jname}’s wording for this roll call does not say how it came out. It reads: “{b['sentence'].rstrip('.')}.”")
            if v["act"] == "Floor amendment":
                art = article_of(v["lines"])
                if art:
                    v["act"] = f"Floor amendment to Article {art} of the budget"
                keys = {surname_key(m["last"]): m["id"] for m in serving(members, v["ch"], v["date"])}
                mids = [journal_member(n, keys) for n in b.get("movers") or []]
                if mids and all(mids):
                    names = [members[mid]["last"] for mid in dict.fromkeys(mids)]
                    short = CONFIG["chambers"][v["ch"]]["short"]
                    v["act"] += (f"{',' if art else ''} offered by {short if len(names) == 1 else short[:-1] + 's.'} "
                                 + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]))
            v["q"] = journal_question(b["sentence"])
            v["jnl"] = j["url"]
            if how == "near":
                diffs = journal_diff(v, x, members)
                own = []
                if tuple(b["printed"][:2]) != (len(x["Y"]), len(x["N"])):
                    own.append(f"its lists are headed {yn(*b['printed'][:2])}")
                if x["said"] and x["said"] != (len(x["Y"]), len(x["N"])) and x["said"] != tuple(b["printed"][:2]):
                    own.append(f"its sentence says {yn(*x['said'])}")
                note.append(f"The {jname} prints this roll call with {yn(len(x['Y']), len(x['N']))}" + (f" ({' and '.join(own)})" if own else "")
                            + (f" and differs from the vote website for {'; '.join(diffs[:5])}" + ("; and others" if len(diffs) > 5 else "") if diffs else "")
                            + ". The names here are from the vote website; what the vote was on and its result are from the Journal.")
            if b.get("also") and b["bill"] not in (v.get("bills") or [v["bill"]]):
                note.append(f"The {jname} prints this roll call under the heading of {bill_label(b['bill'])}; the floor amendment printed "
                            f"under that heading, like the vote website, is for {bill_label(v['bill'])}.")
            p = proxy_note(v, j, members)
            if p:
                note.append(p)
            v.pop("jmiss", None)
            if alts:
                pick = ([{"pos": v["pos"], "d": v["d"], "tot": v["tot"], "n": n_base, "bills": []}] + alts)[chosen[vid] + 1 if vid in chosen else 0]
                names = differ(v, alts, members)
                v["pos"], v["d"], v["tot"] = pick["pos"], pick["d"], pick["tot"]
                total = n_base + sum(a["n"] for a in alts)
                note.append(f"The vote website’s {total} pages for this roll call do not all agree: they differ on the "
                            f"vote{'s' if len(names) > 1 else ''} of {' and '.join(names) if len(names) < 3 else ', '.join(names[:-1]) + ' and ' + names[-1]}. "
                            + (f"The {jname}, the official record, agrees with the page for {bill_label(pick['bills'][0])}, which is shown here."
                               if pick["n"] == 1 and len(pick["bills"]) == 1 else
                               f"The {jname}, the official record, agrees with {pick['n']} of them, and that version is shown here."))
        else:
            if v["kind"] == "consent" and not v.get("bill"):
                if j_out and not v.get("jmiss"):
                    print(f"  {vid} (Senate consent calendar, {v['date']}): not found in that day’s Journal; not listed", flush=True)
                    v["jmiss"] = today
                continue
            v["act"], v["res"], v["q"] = provisional(v["motion"], v["lines"]), "", ""
            v.pop("jnl", None)
            w = by_seq.get((v["ch"], v["seq"] - 1))
            gap = minutes(v["time"]) - minutes(w["time"]) if w and w["day"] == v["day"] else None
            if j_out and w and w["id"] in found and w.get("bill") == v.get("bill") and w["lines"] == v["lines"] and gap is not None and 0 <= gap <= 5:
                # the chamber took the same roll call again at once, and the Journal prints only the first
                v["act"] = w.get("act") or v["act"]
                note.append(f"The vote website records this roll call {'a minute' if gap <= 1 else f'{gap} minutes'} after roll call {w['seq']} "
                            f"on the same question. The {jname} prints only the earlier roll call"
                            + (f" ({w['res'].lower()}, {w['tot']['Y']}–{w['tot']['N']})" if w.get("res") else "")
                            + ", so the official result of this one is not shown.")
            elif j_out:
                note.append(f"The {jname} for this day does not print a roll call with these names, so its official result is not shown.")
                if not v.get("jmiss"):
                    print(f"  {vid} ({bill_label(v.get('bill'))}, {v['date']} {v['time']}): not found in that day’s Journal", flush=True)
                    v["jmiss"] = today
                    missing += 1
            else:
                note.append(f"The official result is recorded in the {jname} for this day, which is not out yet. It is added automatically when it is.")
        if v.get("vac_nv"):
            seats = "the vacant seat" if v["vac_nv"] == 1 else f"the {v['vac_nv']} vacant seats"
            note.append(f"The official tally counts {seats} as not voting; the count here is of members only.")
        v["note"] = " ".join(note)
        if not v["note"]:
            v.pop("note")
        saved[vid] = v
        path = run.dir / "votes" / session / f"{vid}.json"
        if not path.exists():
            run.changed.append(vid)
        if before != json.dumps(v, sort_keys=True) or not path.exists():
            write_json(path, v)
    if missing:
        run.problem(f"{missing} roll call{'s' if missing > 1 else ''} of {year} could not be found in a Journal that is out; shown with totals and a note")


# ---------------------------------------------------------------- bills

BILLS_VERSION = 2          # raise when the way bill texts are read changes, so every text is read again
KINDS = {"ANACT": "AN ACT", "JOINTRESOLUTION": "JOINT RESOLUTION", "HOUSERESOLUTION": "HOUSE RESOLUTION",
         "SENATERESOLUTION": "SENATE RESOLUTION", "RESOLUTION": "RESOLUTION", "CONCURRENTRESOLUTION": "CONCURRENT RESOLUTION",
         "JOINTANDCONCURRENTRESOLUTION": "JOINT AND CONCURRENT RESOLUTION"}


def text_url(year: int, name: str) -> str:
    yy = f"{year % 100:02}"
    return f"{WEB}/BillText{yy}/{'HouseText' if name[0] == 'H' else 'SenateText'}{yy}/{name}"


def read_index(run: Run, year: int, meta: dict) -> dict:
    """{'H': {7183: ['H7183.htm', 'H7183A.htm']}, 'S': {...}} from the year's lists of bill texts (read daily for the current
    year, weekly for past ones)."""
    st = meta.setdefault("index", {}).setdefault(str(year), {})
    week = (run.today - dt.timedelta(days=6)).isoformat()
    path = run.dir / "bills" / f"index-{year}.json"
    saved = read_json(path, {}) or {}
    if saved and (year < run.today.year and st.get("checked", "") >= week or st.get("checked") == run.today.isoformat()):
        return {ch: {int(n): v for n, v in d.items()} for ch, d in saved.items()}
    out = {}
    yy = f"{year % 100:02}"
    for ch, folder in (("H", "HouseText"), ("S", "SenateText")):
        try:
            page = run.get(f"{WEB}/BillText{yy}/{folder}{yy}/{folder}{yy}.html")
        except FetchError as e:
            if "HTTP 404" in str(e):
                out[ch] = {}
                continue
            print(f"  the {year} {CODE[ch.lower()]} bill-text list could not be read ({e}); kept the saved one", flush=True)
            return {c: {int(n): v for n, v in d.items()} for c, d in saved.items()}
        files = {}
        for name in re.findall(r'href="(?:[^"]*/)?([HS]\d{3,4}[A-Za-z]*\.htm)"', page, re.I):
            m = re.fullmatch(r"([HS])(\d+)([A-Za-z]*)\.htm", name, re.I)
            if m and m.group(1).upper() == ch:
                files.setdefault(int(m.group(2)), [])
                if name not in files[int(m.group(2))]:
                    files[int(m.group(2))].append(name)
        out[ch] = files
    if sum(len(x) for x in out.values()) < sum(len(x) for x in saved.values()) * 0.9:
        run.problem(f"the {year} bill-text lists are much shorter than before; kept the saved ones")
        return {c: {int(n): v for n, v in d.items()} for c, d in saved.items()}
    write_json(path, {ch: {str(n): v for n, v in sorted(d.items())} for ch, d in out.items()})
    st["checked"] = run.today.isoformat()
    return out


def version_rank(name: str) -> tuple:
    """'H7183.htm' < 'H7183aa.htm' (as amended) < 'H7183A.htm' (Substitute A) < 'H7183Aaa.htm' < 'H7183B.htm' …"""
    suf = re.fullmatch(r"[HS]\d+([A-Za-z]*)\.htm", name, re.I).group(1)
    sub = suf[0] if suf[:1].isupper() else ""
    return (ord(sub) - 64 if sub else 0, suf.endswith("aa"))


def version_words(name: str) -> str:
    """'H7183A.htm' -> 'Substitute A'; 'H7183aa.htm' -> 'as amended'; 'H7183Aaa.htm' -> 'Substitute A as amended'; '' for the original."""
    suf = re.fullmatch(r"[HS]\d+([A-Za-z]*)\.htm", name, re.I).group(1)
    sub = f"Substitute {suf[0]}" if suf[:1].isupper() else ""
    return squeeze(f"{sub} {'as amended' if suf.endswith('aa') else ''}")


def parse_text(page: str) -> dict:
    """A bill text's kind and title ('AN ACT RELATING TO …'), its sponsors and the Legislative Council's explanation."""
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", page)
    t = htmlmod.unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)<br\s*/?>|</p>", "\n", t))).replace("\xa0", " ")
    lines = [squeeze(x) for x in t.split("\n") if squeeze(x) and not re.fullmatch(r"\d{1,3}", squeeze(x))]
    out = {"title": "", "sum": "", "sponsors": ""}
    for i, x in enumerate(lines):
        kind = KINDS.get(x.replace(" ", "").upper()) if re.fullmatch(r"(?:[A-Z] ){2,}[A-Z]", x) else None
        if kind:
            rest = []
            for y in lines[i + 1:]:
                if re.match(r"Introduced By:|Date Introduced:|It is enacted|WHEREAS|RESOLVED", y):
                    break
                rest.append(y)
            out["title"] = squeeze(f"{kind} {' '.join(rest)}")
            break
    sp = re.search(r"Introduced By:\s*(.*?)\s*(?:Date Introduced:|Referred To:|$)", "\n".join(lines), re.S)
    if sp:
        out["sponsors"] = squeeze(sp.group(1))
    exp = next((i for i, x in enumerate(lines) if x.upper() == "EXPLANATION"), None)
    if exp is not None:
        body, started = [], False
        for y in lines[exp + 1:]:
            if y == "***":
                started = True
                continue
            if not started:
                continue
            if re.match(r"=+$|LC\d{6}", y):
                break
            body.append(y)
        out["sum"] = squeeze(" ".join(body))
    return out


LAWS_VERSION = 1          # raise when the way the law and veto lists are read changes


def read_laws(run: Run, year: int, meta: dict, chambers: dict) -> tuple[dict, dict]:
    """The Office of Law Revision's lists: {bill: (chapter, enacted)} of public laws, and {bill: date vetoed}."""
    path = run.dir / "bills" / f"laws-{year}.json"
    saved = read_json(path, {}) or {}
    st = meta.setdefault("laws", {}).setdefault(str(year), {})
    week = (run.today - dt.timedelta(days=6)).isoformat()
    if saved and saved.get("v") == LAWS_VERSION and (year < run.today.year and st.get("checked", "") >= week or st.get("checked") == run.today.isoformat()):
        return saved.get("laws", {}), saved.get("vetoes", {})

    def which(ch: str, n: int) -> str | None:
        where = chambers.get(n, "")
        return f"{ch}{n}" if ch in where else f"{where}{n}" if len(where) == 1 else None
    laws, vetoes = dict(saved.get("laws", {})), dict(saved.get("vetoes", {}))
    pages = dict(saved.get("pages", {}))          # {chapter: [bill, date]} read from the law itself, where the list is doubtful
    try:
        page = run.get(f"{WEB}/Lawrevision/plshort/pl{year}bil.htm").replace("\x96", "-")
        rows = []
        for row in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", page):
            cells = [squeeze(htmlmod.unescape(re.sub(r"<[^>]+>", " ", c))) for c in re.findall(r"(?is)<td[^>]*>(.*?)</td>", row)]
            link = re.search(r"law\d\d(\d{3})\.htm", row)
            # the chapter number from its link: the cell can split it ('01' '7')
            chap = int(link.group(1)) if link else int(re.sub(r"\s+", "", cells[0])) if cells and re.fullmatch(r"[\d\s]+", cells[0]) else None
            if len(cells) >= 4 and chap:
                m = re.match(r"([HS])S?0*(\d+)", re.sub(r"\s+", "", cells[1]).upper())
                when = re.match(r"(\d\d)/(\d\d)/(\d\d)$", cells[3])
                rows.append([chap, which(m.group(1), int(m.group(2))) if m else None, f"20{when.group(3)}-{when.group(1)}-{when.group(2)}" if when else ""])
        count: dict = {}
        for _, key, _ in rows:
            count[key] = count.get(key, 0) + 1
        got, fixed = {}, 0
        for chap, key, when in rows:
            # The list has slips (S3832 for S2832, one bill listed for two chapters, an enactment dated 2016): those chapters
            # are read from the law itself ('Chapter 152 / 2026 -- S 2832 / Enacted 06/18/2026').
            if key is None or count[key] > 1 or not (str(year) <= when[:4] <= str(year + 1)):
                if str(chap) not in pages and fixed < 40 and not run.out_of_time():
                    fixed += 1
                    try:
                        law = squeeze(htmlmod.unescape(re.sub(r"<[^>]+>", " ", run.get(f"{WEB}/PublicLaws/law{year % 100:02}/law{year % 100:02}{chap:03}.htm"))))
                        b = re.search(rf"\b{year}\s*-+\s*([HS])\s*0*(\d+)", law)
                        e = re.search(r"Enacted\s+(\d\d)/(\d\d)/(\d{4})", law)
                        pages[str(chap)] = [which(b.group(1), int(b.group(2))) if b else None, f"{e.group(3)}-{e.group(1)}-{e.group(2)}" if e else ""]
                    except FetchError as e:
                        print(f"  public law {year} ch. {chap} could not be read ({e})", flush=True)
                if str(chap) in pages:
                    key, when = pages[str(chap)][0], pages[str(chap)][1] or when
                if key is None:
                    print(f"  public law {year} ch. {chap}: the bill it lists is not a {year} bill", flush=True)
                    continue
                if not (str(year) <= when[:4] <= str(year + 1)):
                    when = ""
            if key in got and got[key][0] != chap:
                print(f"  {bill_label(key)} of {year} is listed for chapters {got[key][0]} and {chap}", flush=True)
            got[key] = [chap, when]
        if got or not laws:
            laws = got
    except FetchError as e:
        print(f"  the {year} public laws list could not be read ({e}); kept the saved one", flush=True)
    try:
        page = run.get(f"{WEB}/lawrevision/veto{year}.htm")
        text = squeeze(htmlmod.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script).*?</\1>", "", page))))
        got = {}
        for m in re.finditer(r"\b\d+\.\s+\(?(\d{1,4})\)?\s+(?:AN ACT|JOINT RESOLUTION|RESOLUTION).*?(\d{1,2})/(\d{1,2})/(\d{4})", text):
            where = chambers.get(int(m.group(1)), "")
            if len(where) == 1:
                got[f"{where}{int(m.group(1))}"] = f"{m.group(4)}-{int(m.group(2)):02}-{int(m.group(3)):02}"
        vetoes = got
    except FetchError as e:
        print(f"  the {year} veto list could not be read ({e}); kept the saved one", flush=True)
    write_json(path, {"v": LAWS_VERSION, "laws": laws, "vetoes": vetoes, "pages": pages})
    st["checked"] = run.today.isoformat()
    return laws, vetoes


def title_case(title: str, cases: dict) -> str:
    from state_ct import nice_title          # the same rules as Connecticut's all-capital titles
    t = re.sub(r"\s*--\s*", " — ", nice_title(title, cases))
    t = re.sub(r"\b(\d+)(St|Nd|Rd|Th)\b", lambda m: m.group(1) + m.group(2).lower(), t)          # 83Rd -> 83rd
    # words joined by a slash, left in capitals: DIRECTOR/EMBALMER -> Director/Embalmer, AND/OR -> and/or (HIV/AIDS stays)
    t = re.sub(r"\b[A-Z]{2,}(?:/[A-Z]{2,})+\b", lambda m: "/".join(
        w.lower() if w in ("AND", "OR") else w.capitalize() for w in m.group(0).split("/"))
        if all(len(w) >= 5 or w in ("AND", "OR") for w in m.group(0).split("/")) else m.group(0), t)
    t = re.sub(r"\bFy\b(?=\s*\d)", "FY", t)                                                    # Fy 2026 -> FY 2026
    t = re.sub(r"\b(\d+(?:-\d+)*-)([A-Za-z]{1,3})\b", lambda m: m.group(1) + m.group(2).upper(), t)   # docket 25-45-GE
    t = re.sub(r"\(([A-Z][a-z]{1,5})\)", lambda m: f"({m.group(1).upper()})", t)                 # (AHEPA)
    return t


def bill_status(key: str, year: int, title: str, votes: list, law, veto, over: bool) -> dict:
    """Where the bill stands: a public law or a veto from the Office of Law Revision's lists; otherwise its floor votes."""
    if law:
        words = f"Became law: P.L. {year}, ch. {law[0]}" + (f", {ap(law[1])}" if law[1] else "") + (", over the governor’s veto" if veto else "")
        return {"status": words, "chapter": f"P.L. {year}, ch. {law[0]}", "passed": True, "over": True}
    if veto:
        ov = [v for v in votes if v.get("act") == "Veto override" and v.get("res") == "Overridden"]
        tail = "".join(f"; the {CODE[c]} voted to override" for c in "hs" if any(v["ch"] == c for v in ov))
        return {"status": f"Passed by both chambers. Vetoed by the governor, {ap(veto)}{tail}", "chapter": "", "passed": True, "over": True}
    passes = sorted((v for v in votes if v.get("act", "").startswith("Passage") and v.get("res") == "Passed"),
                    key=lambda v: (v["date"], v.get("time", ""), v["seq"]))          # the two chambers' sequence numbers are separate
    fails = [v for v in votes if v.get("act", "").startswith("Passage") and v.get("res") == "Failed"]
    own = "House" if key[0] == "H" else "Senate"
    single = bool(re.match(r"(?:HOUSE|SENATE) RESOLUTION\b", title.upper()))
    hp, sp = any(v["ch"] == "h" for v in passes), any(v["ch"] == "s" for v in passes)
    if single:
        return {"status": f"Adopted by the {own}" if passes else "", "chapter": "", "passed": bool(passes), "over": True}
    # Both chambers passed the same version when the last passage was in concurrence, or was the second chamber's passage on
    # its consent calendar (which takes up only bills sent over by the other chamber, for passage in concurrence).
    last = passes[-1] if passes else {}
    both = (hp and sp and "as amended" not in last["act"]
            and ("in concurrence" in last["act"] or (last["ch"] != key[0].lower() and "consent calendar" in last["act"])))
    if both:
        return {"status": "Passed both chambers", "chapter": "", "passed": True, "over": over}
    if hp and sp:
        return {"status": "Passed the House and the Senate, in different versions", "chapter": "", "passed": False, "over": over}
    if hp or sp:
        return {"status": f"Passed the {'House' if hp else 'Senate'}", "chapter": "", "passed": False, "over": over}
    if fails:
        return {"status": f"Failed in the {CODE[fails[-1]['ch']]}", "chapter": "", "passed": False, "over": over}
    return {"status": "", "chapter": "", "passed": False, "over": over}


def update_bills(run: Run, year: int, meta: dict, index: dict, saved: dict) -> None:
    """Titles and summaries from each voted-on bill's newest text; where it stands from the law and veto lists and its votes."""
    session, today = f"{year}rs", run.today.isoformat()
    path = run.dir / "bills" / f"{session}.json"
    old = (read_json(path, {}) or {}).get("bills", {})
    chambers = bill_chambers(index)
    laws, vetoes = read_laws(run, year, meta, chambers)
    by_bill: dict[str, list] = {}
    for v in saved.values():
        for k in v.get("bills") or [v["bill"]]:
            if k:
                by_bill.setdefault(k, []).append(v)
    out, todo = {}, 0
    for key in sorted(set(by_bill) | set(laws) & set(old)):
        b = dict(old.get(key) or {})
        names = index.get(key[0], {}).get(int(key[1:]), [])
        newest = max(names, key=version_rank) if names else None
        if newest and (b.get("file") != newest or b.get("v") != BILLS_VERSION):
            if run.out_of_time():
                todo += 1
            else:
                try:
                    got = parse_text(run.get(text_url(year, newest)))
                    b.update({"raw_title": got["title"] or b.get("raw_title", ""), "sum": got["sum"], "sponsors": got["sponsors"],
                              "file": newest, "v": BILLS_VERSION, "url": text_url(year, newest)})
                    if not got["title"]:
                        print(f"  {bill_label(key)} of {year}: no title found in {newest}", flush=True)
                except FetchError as e:
                    print(f"  {bill_label(key)} of {year}: its text could not be read ({e}); tried again on the next run", flush=True)
                    todo += 1
        out[key] = b
    if todo:
        run.problem(f"{todo} {year} bill texts are still to be read; they are read on the next run")
    from state_ct import casing
    cases = casing(b.get("sum", "") for b in out.values())
    over = session_over(year, run.today)
    for key, b in out.items():
        b["title"] = title_case(b.get("raw_title", ""), cases) if b.get("raw_title") else ""
        words = version_words(b["file"]) if b.get("file") else ""
        if b.get("sum") and words:
            b["sum_note"] = f"the General Assembly’s own summary of the bill’s newest text, {words}"
        else:
            b.pop("sum_note", None)
        b |= bill_status(key, year, b.get("raw_title", ""), by_bill.get(key, []), laws.get(key), vetoes.get(key), over)
        b.setdefault("url", "")
    write_json(path, {"session": session, "checked": today, "bills": dict(sorted(out.items(), key=lambda kv: (kv[0][0], int(kv[0][1:]))))})
    print(f"Rhode Island {year}: {len(out)} bills with votes, {sum(1 for b in out.values() if b.get('chapter'))} public laws among them", flush=True)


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
                index = read_index(run, y, meta)
                saved, pending = update_votes(run, y, members, meta, bill_chambers(index))
                journals = update_journals(run, y, meta, {(v["ch"], v["day"]) for v in list(saved.values()) + pending})
                apply_journals(run, y, saved, pending, journals, members, meta)
                update_bills(run, y, meta, index, saved)
    except FetchError as e:
        run.problem(f"the General Assembly’s website could not be read ({e}); kept the saved votes")
    finally:
        save_members(run, members)
        finish(run, meta)
    return run


def public_config(meta: dict) -> dict:
    return {"sumLabel": "Explanation by the Legislative Council", "sumNote": "the General Assembly’s own summary of the bill’s latest version",
            "officeLabel": "Phone listed by the General Assembly",
            "memberLink": {"h": "General Assembly page", "s": "General Assembly page"}}


def finish(run: Run, meta: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
