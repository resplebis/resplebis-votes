"""Florida Legislature connector for the state legislatures pages.

Official sources (no key needed):

  www.flsenate.gov, the Florida Senate's website, which covers both chambers. Its robots.txt asks for 10 seconds
  between requests and closes /api/; this reads one page every 10 seconds and nothing under /api/.
    bill lists  /Session/Bills/2026?chamber=both&PageNumber=1 (50 bills a page, each with its latest action)
    bills       /Session/Bill/2026/1205: title, summary, history, floor amendments and every floor vote
    votes       the one-page PDF of each floor vote: the question, the totals, and every member by name and district
    senators    /Senators (this term) and /Senators/2024-2026, and each senator's page (office, committees, portrait)
  www.flhouse.gov, the Florida House's website:
    members     /Sections/Representatives/representatives.aspx (party, district, counties and dates of service) and
                each member's contact page and portrait
    committees  /Sections/Committees/committees.aspx and each committee's page

Florida holds a regular session every year and special sessions named 2025A, 2025B… Bill numbers start again in each,
so sessions are kept apart: '2026rs', '2026s6' (2026F: the letter's place in the alphabet) and '2026s0' (2026O, the
one-day organization session after an election).

A vote is published only when its PDF and the bill's page give the same date, time, chamber and totals, every name and
district on it matches one member serving that day, no district votes twice, and the marks add up to the totals.
Anything else is held back, tried again on later runs and listed on the page.
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import logging
import re
import time
import unicodedata

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://www.flsenate.gov"
HOUSE = "https://www.flhouse.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "FL", "slug": "florida", "name": "Florida", "body": "Florida Legislature", "capital": "Tallahassee",
    # 120 House and 40 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 40, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 120,
              "district": "House district"},
    },
    "districts": 120,
    # Members take office upon election (Fla. Const. art. III, sec. 15(d)); the 2026-2028 members are serving now.
    "term": {"start": "2026-11-04", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "slow_site": True,          # read alongside the other states (states_update.py)
    "zooms": [
        ["Miami area", [-80.90, 25.40, -80.08, 25.98]],
        ["Fort Lauderdale and Palm Beach", [-80.50, 25.95, -79.98, 26.98]],
        ["Tampa Bay area", [-82.90, 27.55, -82.05, 28.20]],
        ["Orlando area", [-81.70, 28.25, -80.95, 28.85]],
        ["Jacksonville area", [-82.05, 30.00, -81.30, 30.60]],
        ["Tallahassee and the Panhandle", [-87.65, 29.55, -83.90, 31.05]],
        ["Southwest Florida", [-82.55, 25.80, -81.25, 27.50]],
    ],
    "credit": {"h": "Florida House of Representatives", "s": "The Florida Senate"},          # under each official portrait
    "words": {"X": "Not voting", "E": "Excused", "A": "Abstained"},
    "tally": [["X", "not voting"], ["E", "excused"], ["A", "abstained"]],
    "links": {
        "official": "https://www.leg.state.fl.us/",
        "member": "{url}",
        "bill": SITE + "/Session/Bill/{session}/{bill}",
        "voter_lookup": "https://registration.dos.fl.gov/CheckVoterStatus",
        "boundaries": SITE + "/Session/Redistricting",
        "elections": "https://dos.fl.gov/elections/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='12'"},
    "about": {
        "sources": "Votes, bills and official summaries: the <a href=\"https://www.flsenate.gov/Session/Bills\" rel=\"noopener\">Florida Senate’s official website</a>, which "
                   "covers both chambers and posts a record of every floor vote with each member’s name. Members: the <a href=\"https://www.flhouse.gov/\" rel=\"noopener\">Florida "
                   "House</a> and <a href=\"https://www.flsenate.gov/Senators\" rel=\"noopener\">Senate</a>. Official portraits: Florida House of Representatives (representatives) and "
                   "The Florida Senate (senators). Voters’ decisions on constitutional amendments: the Florida Division of Elections. District map: the U.S. Census "
                   "Bureau’s copy of Florida’s House and Senate districts. Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Florida has 120 House districts and 40 Senate districts. They are drawn separately, so a House district and the Senate district with the "
                     "same number are different places. Your address has one representative and one senator. Use the House and Senate buttons above the map to "
                     "switch maps. Near a district line, check your voter record on the Division of Elections’ <a "
                     "href=\"https://registration.dos.fl.gov/CheckVoterStatus\" rel=\"noopener\">voter lookup</a>.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Excused:</b> the chamber had excused the member. <b>Abstained:</b> the record marks the member as abstaining. "
                 "<b>Not voting:</b> the record lists the member without a vote and gives no reason. <b>Not in office:</b> the member was not serving when the vote "
                 "happened. <b>Passage:</b> a bill needs a majority of the members voting. Some need more: two-thirds for a new exemption from the public records "
                 "or open meetings laws, for raising state taxes or fees, and for overriding a veto; three-fifths of all the members (72 representatives and 24 "
                 "senators) to propose a change to the state constitution, which then needs at least 60% of the voters. <b>Final passage:</b> when one chamber "
                 "changes the other’s bill, the first must accept the changes and vote on the bill again. <b>Conference report:</b> one version worked out by members "
                 "of both chambers. <b>Companion bill:</b> the same or a similar bill filed in the other chamber; when one passes, the other is set aside. "
                 "<b>Official summaries</b> are the Legislature’s own, and describe the latest version of each bill, which can differ from the version "
                 "voted on earlier.",
        "listed": "Every recorded floor vote on a bill or resolution in the House and Senate since the 2025 regular session, special sessions included: passage, "
                  "amendments, conference reports, veto overrides and motions about a bill. Not listed: votes taken by voice, which have no member-by-member record "
                  "(most amendments are decided that way); Senate votes on the governor’s appointments; and motions not about a bill. Committee votes are not included yet.",
        "who": "Party is shown as the House and Senate list it today, or as they last listed it for members who have left.",
    },
}

CODE = {"h": "House", "s": "Senate"}
OTHER = {"h": "Senate", "s": "House"}
PARTY = {"Republican": "R", "Democrat": "D", "Democratic": "D", "No Party Affiliation": "NPA"}
MARKS = {"Y": "Y", "N": "N", "EX": "E", "AV": "A", "": "X"}
KINDS = {"BILL": "B", "JOINT RESOLUTION": "JR", "CONCURRENT RESOLUTION": "CR", "RESOLUTION": "R", "MEMORIAL": "M"}
PHOTO_SIZE = (208, 256)
DELAY = {SITE: 10.0, HOUSE: 2.0}          # seconds between requests: flsenate.gov's robots.txt asks for 10
BUDGET_MINUTES = 75        # Florida's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95           # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
MAX_FAILURES = 6           # consecutive failed requests before a site is left alone for the day
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def text_of(fragment: str) -> str:
    return squeeze(htmlmod.unescape(re.sub(r"<[^>]+>", " ", fragment or "")))


def ap(iso: str) -> str:
    """'2026-06-02' -> 'June 2, 2026'"""
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def us_date(text: str) -> str:
    """'6/2/2026 10:53 AM', '11/04/26' -> ISO date ('' if there is none)."""
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", text or "")
    try:
        return dt.date(int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0), int(m.group(1)), int(m.group(2))).isoformat() if m else ""
    except ValueError:
        return ""


def clock(text: str) -> str:
    """'6/2/2026 1:53 PM' -> '13:53'"""
    m = re.search(r"\b(\d{1,2}):(\d\d) ?([AP])M\b", text or "", re.I)
    return f"{int(m.group(1)) % 12 + (12 if m.group(3).upper() == 'P' else 0):02}:{m.group(2)}" if m else ""


def parse_bill(text: str):
    """'HB 1205', 'CS/CS/HB 1205', 'House Bill 1205', 'HJR 1-F', 'SB 4F' -> 'HB1205', 'HJR1F', 'SB4F' (None otherwise)."""
    t = squeeze(str(text or "")).upper().replace(".", "")
    t = re.sub(r"^(?:CS/|COMMITTEE SUBSTITUTE FOR )+", "", t)
    m = re.match(r"(HOUSE|SENATE) (JOINT RESOLUTION|CONCURRENT RESOLUTION|RESOLUTION|MEMORIAL|BILL) ", t)
    if m:
        t = m.group(1)[0] + KINDS[m.group(2)] + " " + t[m.end():]
    m = re.fullmatch(r"([HS])\s?(B|JR|CR|R|M)?\s*0*(\d{1,5})\s*-?\s*(?:([A-Z])|ORG)?", t)
    return f"{m.group(1)}{m.group(2) or 'B'}{int(m.group(3))}{m.group(4) or ('O' if t.endswith('ORG') else '')}" if m else None


def bill_label(key: str) -> str:
    """'HB1205' -> 'HB 1205'; a special session's bill as the Legislature writes it: 'SB2506E' -> 'SB 2506-E', 'SR1O' -> 'SR 1-Org.'"""
    m = re.fullmatch(r"([A-Z]+?)(\d+)([A-Z]?)", key or "")
    if not m:
        return key or ""
    return f"{m.group(1)} {m.group(2)}" + ("-Org." if m.group(3) == "O" else f"-{m.group(3)}" if m.group(3) else "")


def official(session: str) -> str:
    """'2026rs' -> '2026', '2026s6' -> '2026F', '2026s0' -> '2026O' (the Legislature's own names)."""
    m = re.fullmatch(r"(\d{4})(?:rs|s(\d))", session or "")
    if not m:
        return ""
    return m.group(1) + ("" if m.group(2) is None else "O" if m.group(2) == "0" else chr(64 + int(m.group(2))))


def session_id(name: str) -> str:
    """'2026' -> '2026rs', '2026F' -> '2026s6', '2026O' -> '2026s0' ('' if it is something else)."""
    m = re.fullmatch(r"(20\d\d)([A-IO])?", (name or "").strip().upper())
    if not m:
        return ""
    return m.group(1) + ("rs" if not m.group(2) else "s0" if m.group(2) == "O" else f"s{ord(m.group(2)) - 64}")


SESSION_HINT = "a year like 2027, or a special session’s official name, like 2026F"


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2026', or 2026F for a special session."""
    v = str(value or "").strip()
    if re.fullmatch(r"\d{4}(rs|s\d)", v.lower()):
        return v.lower()
    return (session_id(v) or None) if v else f"{added.year}rs"


def session_key(session: str) -> str:
    """'2026s6' -> '2026F' (what promote.py writes as  session: …)."""
    return official(session)


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def bill_url(key: str, session: str) -> str:
    return f"{SITE}/Session/Bill/{official(session)}/{re.sub(r'^[A-Z]+', '', key)}"


def term_of(date: str) -> str:
    """The two-year term a date falls in, by its first year: members take office the day after the November election
    of each even year ('2026-11-17' -> '2026', '2026-06-02' -> '2024')."""
    y = int(date[:4])
    if y % 2:
        return str(y - 1)
    return str(y if date >= term_start(y) else y - 2)


def term_start(year: int) -> str:
    """Nov. 4, 2026: the day after the Tuesday after the first Monday of November, as the House's own list gives it."""
    d = dt.date(year, 11, 2)
    return (d + dt.timedelta(days=(1 - d.weekday()) % 7 + 1)).isoformat()


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last_request = {SITE: -99.0, HOUSE: -99.0}
        self.failures = {SITE: 0, HOUSE: 0}
        self.dir = data / "states" / "fl"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Florida): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, path: str, site: str = SITE, **kw):
        """One page, never sooner than the site asks after the last one ended. Consecutive failures are counted, so a
        site that is down is left alone for the rest of the day."""
        if self.failures[site] >= MAX_FAILURES:
            raise FetchError(f"{site} did not answer earlier in this run")
        for attempt in (1, 2):
            wait = self.last_request[site] + DELAY[site] - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                out = fetch(site + path, timeout=90, tries=1, **kw)
                if isinstance(out, str) and "</html>" not in out[-2000:].lower():
                    raise FetchError(f"the page {path} was cut short")
                self.failures[site] = 0
                return out
            except FetchError as e:
                if attempt == 2 or re.search(r"HTTP 4", str(e)):
                    self.failures[site] += 1
                    raise
                time.sleep(30)
            finally:
                self.last_request[site] = time.monotonic()

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures[SITE] >= MAX_FAILURES)


# ---------------------------------------------------------------- members

SUFFIX = re.compile(r"^(?:Jr|Sr|II|III|IV|V)\.?$")


def split_name(listed: str) -> tuple[str, str]:
    """'Massullo, Ralph E., Jr.' -> ('Ralph E. Massullo Jr.', 'Massullo'); 'Brannan III, Robert Charles "Chuck"' ->
    ('Robert Charles “Chuck” Brannan III', 'Brannan')."""
    parts = [x.strip() for x in squeeze(listed).lstrip("* ").split(",") if x.strip()]
    last, rest = parts[0], parts[1:]
    tail = [x for x in rest if SUFFIX.match(x)]
    words = last.split()
    if len(words) > 1 and SUFFIX.match(words[-1]):
        last, tail = " ".join(words[:-1]), [words[-1]] + tail
    first = " ".join(x for x in rest if not SUFFIX.match(x))
    first = re.sub(r'"([^"]+)"', r"“\1”", re.sub(r"^Dr\. ", "", first))
    return squeeze(" ".join([first, last, *tail])), last


def places(text: str) -> str:
    """'Consists of Osceola county and part of Orange county' -> 'Osceola and part of Orange County'."""
    t = re.sub(r"^Consist(?:s|ed) of ", "", squeeze(text))
    return (t[:1].upper() + t[1:]).replace(" county", " County") if t else ""


def parse_senators(page: str) -> tuple[str, list[dict], set]:
    """The term shown ('2026'), everyone who has served in it, and the districts listed as vacant."""
    term = re.search(r'<option value="(\d{4})-\d{4}" selected', page)
    out, vacant = [], set()
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        link = re.search(r'<a class="senatorLink" href="(/Senators/(?:\d{4}-\d{4}/)?S\d+(?:/\d+)?)"[^>]*>(.*?)</a>(.*?)</th>', tr, re.S)
        cells = [text_of(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if not link or len(cells) < 3 or not cells[0].isdigit():
            continue
        # The official member number is in the portrait's address (S27_5342_Thumbnail.jpg), on both this term's list and older ones.
        pid = re.search(r"/Photos/S\d+_(\d+)_", tr, re.I) or re.search(r"/S\d+/(\d+)$", link.group(1))
        if text_of(link.group(2)) == "Vacant":
            vacant.add(str(int(cells[0])))
            continue
        name, last = split_name(text_of(link.group(2)))
        r = {"pid": pid.group(1) if pid else "", "name": name, "last": last, "d": str(int(cells[0])), "party": PARTY.get(cells[1], cells[1]), "county": places(cells[2]),
             "url": SITE + link.group(1), "from": "", "to": "", "role": "", "odd": ""}
        for x in [text_of(x) for x in re.split(r"<br\s*/?>", link.group(3)) if text_of(x)]:
            if re.match(r"(Elected|Appointed|Sworn) ", x) and us_date(x):
                r["from"] = us_date(x)
            elif re.match(r"(Resigned|Died|Deceased|Removed|Retired|Expelled)\b", x) and us_date(x):
                r["to"] = us_date(x)
            elif re.search(r"President|Leader|Whip|Chair", x):
                r["role"] = "" if us_date(x) else x          # "Minority (Democratic) Leader 4/25/2025-11/3/2026" is over
            else:
                r["odd"] = x
        out.append(r)
    return term.group(1) if term else "", out, vacant


def parse_representatives(page: str) -> tuple[str, list[dict]]:
    """The term shown ('2026') and everyone who has served in it, with the dates of their service."""
    out = []
    for blk in page.split('<div class="team-box">')[1:]:
        link = re.search(r'details\.aspx\?MemberId=(\d+)&(?:amp;)?LegislativeTermId=(\d+)', blk)
        h5 = re.search(r"<h5>(.*?)</h5>", blk, re.S)
        seat = re.search(r"<p>\s*([^<&]+?)\s*(?:&mdash;|—)\s*<span[^>]*>\s*District:\s*(\d+)", blk)
        where = re.search(r'class="rep-counties"[^>]*?>(.*?)</p>', re.sub(r'title="[^"]*"', "", blk), re.S)
        dates = re.search(r"(\d\d/\d\d/\d\d)\s*-\s*(\d\d/\d\d/\d\d)", blk)
        if not (link and h5 and seat and dates):
            continue
        name, last = split_name(text_of(h5.group(1)))
        why = re.search(r"<br\s*/?>\s*\(([A-Z][\w ]+)\)", blk)
        out.append({"pid": link.group(1), "name": name, "last": last, "d": str(int(seat.group(2))), "party": PARTY.get(seat.group(1).strip(), seat.group(1).strip()),
                    "county": counties(text_of(where.group(1)) if where else ""), "from": us_date(dates.group(1)), "to": us_date(dates.group(2)),
                    "why": why.group(1) if why else "", "role": "", "odd": "",
                    "url": f"{HOUSE}/Sections/Representatives/details.aspx?MemberId={link.group(1)}&LegislativeTermId={link.group(2)}"})
    first = min((r["from"] for r in out), default="")
    return (first[:4] if first and int(first[:4]) % 2 == 0 else ""), out


def counties(text: str) -> str:
    """'Parts of Martin, St. Lucie' -> 'Parts of Martin and St. Lucie counties'; 'Putnam and Parts of Clay, Marion' ->
    'Putnam and parts of Clay and Marion counties'; 'Part of Orange' -> 'Part of Orange County'."""
    def join(x: str, last: str = " and ") -> tuple[str, int]:
        names = [n.strip() for n in re.sub(r",?\s+and\s+", ", ", x.strip(" ,")).split(",") if n.strip()]
        return last.join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names), len(names)
    m = re.fullmatch(r"(?:(.*?),?\s*(?:\band\s+)?)?\b(Parts? of)\b\s+(.+)", text, re.I)
    if not text or m and re.search(r"parts? of", m.group(3), re.I):
        return text
    whole, n = join(m.group(1) or "", ", ") if m else join(text)
    part, k = join(m.group(3)) if m else ("", 0)
    words = f"{whole} and {m.group(2).lower()} {part}" if whole and part else f"{m.group(2)} {part}" if part else whole
    return f"{words} {'County' if n + k == 1 else 'counties'}"


def serving(m: dict, date: str) -> dict | None:
    """The term in which a member was serving on that day."""
    for t in (m.get("terms") or {}).values():
        if t["from"] <= date <= (t["to"] or "9999"):
            return t
    return None


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("last", ""), m["id"]))}, pretty=True)


def update_members(run: Run) -> dict:
    """This term's lists every day; last term's, whose votes are on the page, once."""
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    today, now = run.today.isoformat(), term_of(run.today.isoformat())
    for ch in ("h", "s"):
        cname, seats = CONFIG["chambers"][ch]["name"], CONFIG["chambers"][ch]["seats"]
        terms = [now]
        if int(now) > 2024 and not any(m["ch"] == ch and str(int(now) - 2) in (m.get("terms") or {}) for m in members.values()):
            terms.insert(0, str(int(now) - 2))
        for term in terms:
            span = f"{term}-{int(term) + 2}"
            try:
                if ch == "s":
                    shown, rows, vacant = parse_senators(run.get("/Senators" if term == now else f"/Senators/{span}"))
                else:
                    # Terms are numbered: 91 is 2024-2026, 92 is 2026-2028.
                    shown, rows = parse_representatives(run.get(f"/Sections/Representatives/representatives.aspx?LegislativeTermId={91 + (int(term) - 2024) // 2}", HOUSE))
                    vacant = set()
            except FetchError as e:
                run.problem(f"the {cname} member list could not be read ({e}); kept the saved list")
                continue
            if shown and shown != term:
                # Around an election, the official list may change to the new term a few days late.
                run.problem(f"the official {cname} list shows the term that began in {shown}, not {term}; kept the saved list")
                continue
            for r in rows:
                r["from"] = r["from"] or term_start(int(term))
                r["to"] = r["to"] or (dt.date.fromisoformat(term_start(int(term) + 2)) - dt.timedelta(days=1)).isoformat()
            serve = [r for r in rows if r["from"] <= (today if term == now else r["from"]) and (term != now or today <= r["to"])]
            if not shown or len({r["d"] for r in serve}) < seats * 0.85 or any(not r["pid"] for r in rows):
                run.problem(f"only {len({r['d'] for r in serve})} of {seats} {cname} seats could be read on the official list for {span}; kept the saved list")
                continue
            if term == now:
                roster_check.listed(run, ch, [(r["d"], r["name"]) for r in serve])
            listed = set()
            for r in rows:
                if r["odd"]:
                    print(f"  note on {r['name']} not understood: {r['odd']}", flush=True)
                if r["party"] not in PARTY.values():
                    run.problem(f"the party listed for {r['name']} is new to this page: {r['party'] or 'none'}")
                mid = f"{ch}{r['pid']}"
                m = members.setdefault(mid, {"id": mid, "ch": ch, "pid": r["pid"], "first_seen": today})
                if m.get("last") and not same_person(m["last"], r["last"]) and m["name"].split()[0] != r["name"].split()[0]:
                    run.problem(f"member number {r['pid']} ({cname}) was {m['name']} and is now {r['name']}; kept the saved member")
                    continue
                listed.add(mid)
                m.pop("missing", None)
                m.setdefault("terms", {})[term] = {"d": r["d"], "from": r["from"], "to": r["to"]}
                m.setdefault("names", [])
                if r["last"] not in m["names"]:
                    m["names"].append(r["last"])          # a surname can change between terms: both are on vote records
                if term == max(m["terms"]):
                    m.update({"name": r["name"], "last": r["last"], "d": r["d"], "party": r["party"], "county": r["county"], "url": r["url"],
                              "current": term == now and r["from"] <= today <= r["to"]})
                    if ch == "s":
                        m["leader"] = "s" if r["role"] == "President" and m["current"] else None
                        m["role"] = {"President": "President of the Senate", "President Pro Tempore": "President Pro Tempore of the Senate"}.get(
                            r["role"], re.sub(r" \((?:Republican|Democratic)\)", "", r["role"])) if m["current"] else ""
                    if not m["current"]:
                        m["left"], m["leader"], m["role"] = r["to"], None, ""
                    else:
                        m.pop("left", None)
            if term != now:
                continue
            for m in members.values():
                if m["ch"] != ch or m["id"] in listed or not m.get("current"):
                    continue
                if now not in m["terms"]:          # did not return after the election
                    m["current"], m["leader"], m["role"], m["left"] = False, None, "", m["terms"][max(m["terms"])]["to"]
                elif m.setdefault("missing", today) != today or m["d"] in vacant or m["d"] in {r["d"] for r in serve}:
                    m["current"], m["leader"], m["role"], m["left"] = False, None, "", m.pop("missing", today)
                    m["terms"][now]["to"] = min(m["terms"][now]["to"], m["left"])
                else:          # dropped with no date given: confirmed on a second day, in case the list was incomplete
                    run.problem(f"{m['name']} ({cname} District {m['d']}) is no longer on the official list; checked again on the next run")
            twice = sorted({r["d"] for r in serve if sum(x["d"] == r["d"] for x in serve) > 1}, key=int)
            if twice:
                run.problem(f"the official {cname} list shows two members serving District {', '.join(twice)}")
    try:
        home = run.get("/", HOUSE)
        boss = re.search(r'MemberId=(\d+)"[^>]*>\s*Speaker(?:\'|&#39;|’)s District Page', home)
        if boss and (members.get(f"h{boss.group(1)}") or {}).get("current"):
            for m in members.values():
                if m["ch"] == "h":
                    m["leader"], m["role"] = ("h", "Speaker of the House") if m["pid"] == boss.group(1) else (None, "")
        else:
            print("  House: no Speaker found on the official home page; kept the saved one", flush=True)
    except FetchError as e:
        print(f"  the House's home page could not be read ({e}); kept the saved Speaker", flush=True)
    save_members(run, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Florida members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former", flush=True)
    return members


def same_person(a: str, b: str) -> bool:
    """Do two surnames share a part? 'Hart' and 'Hart-Lowman', 'López' and 'Lopez' do."""
    words = lambda x: set(re.split(r"[\s-]+", fold(x)))  # noqa: E731
    return bool(words(a) & words(b))


def save_photo(run: Run, m: dict, path: str, site: str) -> None:
    """The official portrait: once per member, and again when a new term starts."""
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    newest = max(m["terms"])
    if run.args.skip_photos or m.get("photo_for") == newest and (photos / f"{m['id']}.jpg").exists():
        return
    try:
        raw = run.get(path, site, binary=True)
        img = ImageOps.fit(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.2))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
        m["photo_for"] = newest
    except Exception as e:      # a missing portrait never stops the update
        print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)


def parse_senator(page: str) -> dict | None:
    """Tallahassee office, phone, email, committees and the portrait's address, from a senator's page."""
    if 'class="senatorName"' not in page:
        return None
    out = {"office": [], "phone": "", "email": "", "committees": [], "photo": ""}
    m = re.search(r"<h4>Tallahassee Office</h4>\s*<div[^>]*>(.*?)</div>", page, re.S)
    for x in [text_of(x) for x in re.split(r"<br\s*/?>", m.group(1))] if m else []:
        if re.fullmatch(r"\(\d{3}\) \d{3}-\d{4}", x):
            out["phone"] = out["phone"] or x
        elif x and not x.startswith("Senate VOIP"):
            out["office"].append(re.sub(r"^(\d+) Senate Building$", r"\1 Senate Building", x))
    m = re.search(r'href="mailto:([\w.+-]+@flsenate\.gov)"', page)
    out["email"] = m.group(1) if m else ""
    m = re.search(r"<h3>Committee Assignments</h3>\s*<ul>(.*?)</ul>", page, re.S)
    for li in re.findall(r"<li>(.*?)</li>", m.group(1), re.S) if m else []:
        name, _, role = text_of(li).partition(",") if re.search(r"<span>\s*,", li) else (text_of(li), "", "")
        if re.search(r"<span>\s*,", li):          # the role is in the span; a committee's own name may have commas
            name, role = text_of(re.sub(r"<span>.*?</span>", "", li, flags=re.S)), text_of(re.search(r"<span>(.*?)</span>", li, re.S).group(1)).strip(", ")
        out["committees"].append(name + (f" ({role})" if role else ""))
    m = re.search(r'src="(/PublishedContent/Senators/[^"]+/Photos/[^"]+\.jpg)" width="185"', page)
    out["photo"] = m.group(1) if m else ""
    return out


def parse_rep_contact(page: str) -> dict | None:
    """The Capitol office and phone on a representative's contact page (new members' are added weeks after the election)."""
    m = re.search(r">\s*Capitol Office\s*<(.*?)(?:Map/Driving Directions|District Office)", page, re.S)
    if not m:
        return {"office": [], "phone": ""} if re.search(r"<title>[^<]*Representative", page) else None
    L = [x for x in (squeeze(htmlmod.unescape(x)) for x in re.sub(r"<[^>]+>", "\n", "<" + m.group(1)).split("\n")) if x]
    phone = next((x for x in L if re.fullmatch(r"\(\d{3}\) \d{3}-\d{4}", x)), "")
    return {"office": [x for x in L if x != phone][:4], "phone": phone}


def parse_house_committee(page: str) -> tuple[str, dict]:
    """A House committee's name and {member number: role}."""
    name = re.search(r"Leadership for\s+([^<]+?)\s*</h2>", page)
    roles: dict[str, str] = {}
    for blk in page.split('<div class="member-card">')[1:]:
        who, role = re.search(r"details\.aspx\?MemberId=(\d+)", blk), re.search(r'class="textLargerBold">(.*?)</div>', blk, re.S)
        if who and role:
            roles.setdefault(who.group(1), text_of(role.group(1)))
    for pid in re.findall(r"details\.aspx\?MemberId=(\d+)", page):
        roles.setdefault(pid, "")
    return text_of(name.group(1)) if name else "", roles


def update_details(run: Run, members: dict) -> None:
    """Offices, committees and portraits: new members first, then everyone about once a week."""
    today, week = run.today.isoformat(), (run.today - dt.timedelta(days=6)).isoformat()
    todo = sorted((m for m in members.values() if m.get("current") and ((m.get("details_checked") or "") < week or m.get("photo_for") != max(m["terms"]))),
                  key=lambda m: m.get("details_checked") or "")
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    never = sum(1 for m in todo if not m.get("details_checked"))
    # Senators' pages are on the slow site: at most eight a day once everyone has been read.
    sen = [m for m in todo if m["ch"] == "s"]
    sen = sen[:max(sum(1 for m in sen if not m.get("details_checked")), 8)]
    done = 0
    for m in [x for x in todo if x["ch"] == "h"][:max(never, 25)] + sen:
        if run.out_of_time():
            break
        try:
            if m["ch"] == "s":
                # A current senator's page '/Senators/2026-2028/S9' redirects to '/Senators/S9'; ask for that one directly.
                d = parse_senator(run.get(re.sub(r"^/Senators/\d{4}-\d{4}/(S\d+)$", r"/Senators/\1", m["url"][len(SITE):])))
            else:
                d = parse_rep_contact(run.get(f"/Sections/Representatives/contactmember.aspx?MemberId={m['pid']}", HOUSE))
        except FetchError as e:
            print(f"  page for {m['name']} could not be read ({e})", flush=True)
            continue
        if not d:
            print(f"  page for {m['name']} shows no office", flush=True)
            continue
        for k in ("office", "phone", "email", "committees"):
            if k in d and (d[k] or k == "committees"):
                m[k] = d[k]
        m["details_checked"] = today
        done += 1
        photo = d.get("photo") if m["ch"] == "s" else f"/FileStores/Web/Imaging/Member/{m['pid']}.jpg"
        if photo:
            save_photo(run, m, photo, SITE if m["ch"] == "s" else HOUSE)
    print(f"Florida: {done} members' offices read", flush=True)


def update_house_committees(run: Run, members: dict, meta: dict) -> None:
    """House committee assignments are listed only on the committees' own pages: read once a week."""
    if (meta.get("committees_checked") or "") > (run.today - dt.timedelta(days=7)).isoformat() or run.args.max_details is not None:
        return
    got: dict[str, list] = {}
    try:
        page = run.get("/Sections/Committees/committees.aspx", HOUSE)
        ids = list(dict.fromkeys(re.findall(r"committeesdetail\.aspx\?CommitteeId=(\d+)", page)))
        for c in ids:
            name, roles = parse_house_committee(run.get(f"/Sections/Committees/committeesdetail.aspx?CommitteeId={c}", HOUSE))
            if not name:
                raise FetchError(f"committee {c} shows no name")
            for pid, role in roles.items():
                got.setdefault(pid, []).append(name + (f" ({role})" if role and role != "Member" else ""))
    except FetchError as e:
        print(f"  House committees could not be read ({e}); kept the saved ones", flush=True)
        return
    if not ids:
        return
    for m in members.values():
        if m["ch"] == "h" and m.get("current"):
            m["committees"] = got.get(m["pid"], [])
    meta["committees_checked"] = run.today.isoformat()
    print(f"Florida: {len(ids)} House committees read", flush=True)


# ---------------------------------------------------------------- bill lists and bill pages

def parse_bill_list(page: str) -> list[dict]:
    """Every bill on one page of the list: number, title and latest action."""
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        link = re.search(r'href="/Session/Bill/(20\d\d[A-Z]?)/(\d+[A-Z]?)', tr)
        cells = [text_of(x) for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        act = next((x for x in cells if x.startswith("Last Action:")), "")
        key = parse_bill(cells[0]) if cells else None
        if link and key and act:
            out.append({"key": key, "session": link.group(1), "num": link.group(2), "title": cells[1], "act": squeeze(act[len("Last Action:"):])})
    return out


# A bill whose latest action is one of these, in the chamber where it was filed, has not been on the floor.
EARLY = re.compile(r"^(?:Filed|Referred to|Now in|Reference|Introduced|On Committee agenda|Added to .* agenda|PCS? added|1st Reading|CS Filed|CS by .* read 1st time|"
                   r"Favorable|CS/?.* by|Reported out|Reported Favorably|Unfavorable|Laid on Table under Rule|Temporarily postponed|Temporarily deferred|Not considered|Pending reference|"
                   r"Pending review|Original reference|Remaining references?|Withdrawn|Died in (?!(?:returning )?Messages|Conference)|Died, not introduced|Died pending|"
                   r"Indefinitely postponed and withdrawn from consideration$|Bill (?:referred|released)|Committee Substitute|Subcommittee)", re.I)


def off_floor(row: dict) -> bool:
    m = re.match(r"\S+ ([HS]) (.*)", row["act"])
    return bool(m) and m.group(1) == row["key"][0] and bool(EARLY.match(m.group(2)))


def parse_bill_page(page: str) -> dict | None:
    """Title, summary, latest action, history, floor amendments and floor votes; None if it is not a bill's page."""
    head = re.search(r"<h2>\s*([^<:]+?):\s*(.*?)</h2>\s*<p>\s*([^<]+?)\s*<span>by</span>(.*?)</p>", page, re.S)
    votes = page.rfind('id="Votes">Vote History - Floor')
    if not head or votes < 0 or not parse_bill(text_of(head.group(1))):
        return None
    out = {"label": text_of(head.group(1)), "key": parse_bill(text_of(head.group(1))), "title": text_of(head.group(2)), "kind": text_of(head.group(3)).capitalize(),
           "by": text_of(head.group(4)), "summary": "", "last": "", "history": [], "amendments": {}, "votes": []}
    m = re.search(r'<p class="width80">\s*<span>(.*?)</span>(.*?)</p>', page[head.end():], re.S)
    if m:
        out["summary"] = text_of(m.group(2))
        out["title"] = text_of(m.group(1)).rstrip("; ") or out["title"]
    m = re.search(r">Last Action:</span>(.*?)<br", page, re.S)
    out["last"] = re.sub(r" (?=\))|(?<=\d) (?=-(?:[A-I]|Org)\b)", "", text_of(m.group(1))) if m else ""          # 'HB 5001 -E (Ch. 2026-232 )'
    i = page.find('id="tabBodyBillHistory"')
    table = page[page.find("<table", i):page.find("</table>", i)] if i >= 0 else ""
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
        c = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(c) == 3 and us_date(text_of(c[0])):
            ch = {"House": "h", "Senate": "s"}.get(text_of(c[1]), "")
            for x in re.split(r"<br\s*/?>", c[2]):
                x = text_of(x).lstrip("•").strip()
                if x:
                    out["history"].append((us_date(text_of(c[0])), ch, x))
    i = page.find('id="tabBodyAmendments"')
    floor = page.find("Floor Amendments", i)
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page[floor:page.find('id="tabBody', floor)] if 0 < i < floor else "", re.S):
        c = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        m = re.match(r"(\d{6}) - (.+)", text_of(re.sub(r"<span.*?</span>", "", c[0], flags=re.S))) if len(c) >= 4 else None
        if m:
            out["amendments"][m.group(1)] = {"kind": m.group(2), "by": text_of(c[1]), "result": text_of(c[3])}
    table = page[page.find("<tbody", votes):page.find("</table>", votes)] if "<table" in page[votes:votes + 200] else ""
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
        c = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        link = re.search(r'href="([^"]+)"[^>]*>\s*(\d+) Yeas? - (\d+) Nays?', c[3]) if len(c) == 4 else None
        ch = {"House": "h", "Senate": "s"}.get(text_of(c[2])) if link else None
        if not link or not ch:
            out.setdefault("unclear", 0)
            out["unclear"] += 1
            continue
        num = re.search(r"\b(\d{6})\b", text_of(c[0]))
        # A conference report can be listed twice: as the bill, and as the report's amendment.
        twin = next((v for v in out["votes"] if (v["ch"], v["date"], v["time"], v["pdf"]) == (ch, us_date(text_of(c[1])), clock(text_of(c[1])), htmlmod.unescape(link.group(1)))), None)
        if twin:
            twin["amendment"] = twin["amendment"] or (num.group(1) if num else "")
            continue
        out["votes"].append({"ch": ch, "date": us_date(text_of(c[1])), "time": clock(text_of(c[1])), "amendment": num.group(1) if num else "",
                             "version": text_of(c[0]), "y": int(link.group(2)), "n": int(link.group(3)), "pdf": htmlmod.unescape(link.group(1))})
    return out


NAME = re.compile(r"(?:(?<!\S)(Y|N|EX|AV) )?(?<!\S)([^\d\s].*?)-(\d{1,3})(?!\S)")


def parse_vote(text: str) -> dict | None:
    """One vote record: who voted how, as printed. None if the page is not a vote record."""
    L = [squeeze(x) for x in text.split("\n")]
    L = [x for x in L if x and x != "Y=Yea N=Nay EX=Excused AV=Abstain"]          # the key, printed on every page
    top = " ".join(L[:8])
    seq = re.search(r"Sequence: (\d+) The Florida (House of Representatives|Senate) Date: (\d\d/\d\d/\d{4})", top)
    when = re.search(r"\bTime: (\d\d:\d\d [AP]M)", top)
    a = next((i for i, x in enumerate(L) if x.startswith("Calendar Page:")), None)
    b = next((i for i, x in enumerate(L) if re.match(r"Yeas - \d+", x)), None)
    tot = re.match(r"Yeas - (\d+) Nays - (\d+) Not Voting - (\d+)", L[b]) if b else None
    if not (seq and when and a is not None and tot and a < b):
        return None
    out = {"seq": int(seq.group(1)), "ch": "h" if seq.group(2)[0] == "H" else "s", "date": us_date(seq.group(3)), "time": clock(when.group(1)),
           "doc": L[a + 1] if a + 1 < b else "", "q": L[a + 2:b], "y": int(tot.group(1)), "n": int(tot.group(2)), "nv": int(tot.group(3)), "names": [], "odd": [], "after": [], "pref": []}
    late = next((i for i, x in enumerate(L) if x.startswith(("Votes after roll call", "Indication of Vote Preference"))), len(L))
    part = ""
    for x in L[late:]:
        if x.startswith(("Votes after roll call", "Indication of Vote Preference")):
            part = x
            continue
        # 'Osgood—Nay to Yea', 'Gruters—Yea' (after the roll call); 'March 09, 2026: Yea—Martin' (a later indication of a preference).
        # Neither is part of the list or the totals.
        m = re.fullmatch(r"(.+?)\s*[—–-]\s*(Yea|Nay)(?: to (Yea|Nay))?", x) if part.startswith("Votes after") else None
        p = re.fullmatch(r"(?:([A-Z][a-z]+ \d\d?, \d{4}):\s*)?(Yea|Nay)\s*[—–-]\s*(.+)", x) if part.startswith("Indication") else None
        if m:
            out["after"].append((re.sub(r"^(President|Speaker) ", "", m.group(1)), m.group(2), m.group(3) or ""))
        elif p:
            when = dt.datetime.strptime(p.group(1), "%B %d, %Y").date().isoformat() if p.group(1) else ""
            out["pref"] += [(when, p.group(2), re.sub(r"^(President|Speaker) ", "", n.strip())) for n in p.group(3).split(",") if n.strip()]
        else:
            out["odd"].append(x)
    for x in L[b + 1:late]:
        if x.startswith("Presiding - "):          # the member in the chair is also in the list below, with any vote
            continue
        out["names"] += [(n.strip(), str(int(d)), MARKS[k]) for k, n, d in NAME.findall(x)]
        rest = NAME.sub("", x).strip()
        if rest:
            out["odd"].append(rest)
    return out


def names_on(doc: str) -> set:
    """The bills a vote record is about: 'CS/HB 1205, 1st Eng.' -> {HB1205}; 'CS/CS/SB's 658 & 608' -> {SB658, SB608}."""
    first = re.split(r"[ ,]+\(|,", doc)[0]
    two = re.fullmatch(r"(?:CS/)*([HS](?:B|JR|CR|R|M))'s (\d+) & (\d+)", first.strip())
    return {two.group(1) + two.group(2), two.group(1) + two.group(3)} if two else {parse_bill(first)}


def match_votes(rec: dict, members: dict) -> tuple[dict, dict, str]:
    """Each member's vote and district; problem text if anything does not add up."""
    pos, d, seats = {}, {}, {}
    if rec["odd"]:
        return {}, {}, f"part of its record could not be read ({rec['odd'][0][:40]})"
    for name, dist, code in rec["names"]:
        who = re.sub(r"^(President|Speaker) ", "", name)
        last = who.split(",")[0]
        hits = [m for m in members.values() if m["ch"] == rec["ch"] and (serving(m, rec["date"]) or {}).get("d") == dist]
        hits = [m for m in hits if any(same_person(x, last) for x in m["names"])]
        if len(hits) != 1:
            other = [m for m in members.values() if m["ch"] == rec["ch"] and any(same_person(x, last) for x in m["names"])
                     and any(t["d"] == dist for t in (m.get("terms") or {}).values())]
            if not hits and len(other) == 1:
                t = next(t for t in other[0]["terms"].values() if t["d"] == dist)
                return {}, {}, (f"it lists {name} for District {dist}, but the official member list shows {other[0]['name']} serving that district "
                                f"from {ap(t['from'])}{' to ' + ap(t['to']) if t.get('to') and t['to'] < '9999' else ''}")
            return {}, {}, f"{name} of District {dist} does not match exactly one member serving that day"
        if dist in seats:
            return {}, {}, f"two members are listed for District {dist}"
        seats[dist] = pos[hits[0]["id"]] = code
        d[hits[0]["id"]] = dist
    n = {k: sum(1 for c in pos.values() if c == k) for k in "YNXEA"}
    if not pos or (n["Y"], n["N"], n["X"] + n["E"] + n["A"]) != (rec["y"], rec["n"], rec["nv"]):
        return {}, {}, "the members’ votes do not add up to the totals printed on it"
    return pos, d, ""


# Senate roll calls whose own record on the Senate's site was later replaced: the site reuses a record's file name when a bill
# gets the same vote number on another day. These come from the official Senate Journal instead, which lists Yeas and Nays only.
# Keyed like the held list: session:chamber-date-time-bill number as in the bill's address. Names as the Journal prints them
# ("Mr. President" is the Senate President, Albritton). To add one: copy the Journal's lists and give the page.
SJ_2026_I = SITE + "/usercontent/session/archive/journals/2026/2026-sj-bound-vI.pdf"
SJ_2026_II = SITE + "/usercontent/session/archive/journals/2026/2026-sj-bound-vII.pdf"
_MAY12_EXCUSED = "Bradley Burton DiCeglie Grall Gruters Osgood Polsky Sharief"          # 'Excused:' at that morning's roll call
_SB2506E_YEAS = ("Albritton Arrington Avila Berman Bernard Boyd Bracy_Davis Brodeur Burgess Calatayud Davis Gaetz Garcia Harrell Hooper Jones Leek Martin "
                 "Massullo Mayfield McClain Nathan Passidomo Pizzo Rodriguez Rouson Simon Smith Truenow Trumbull Wright Yarborough")
JOURNAL = {
    "2026s5:s-2026-05-12-10:16-2506E": {"seq": 2, "q": "Third Reading", "yeas": _SB2506E_YEAS, "nays": "", "excused": _MAY12_EXCUSED, "page": "Special Session E, May 12, 2026, page 7",
                                         "url": SJ_2026_II + "#page=254"},
    "2026s5:s-2026-05-12-10:18-2508E": {"seq": 3, "q": "Third Reading", "yeas": _SB2506E_YEAS, "nays": "", "excused": _MAY12_EXCUSED, "page": "Special Session E, May 12, 2026, page 7",
                                         "url": SJ_2026_II + "#page=254"},
    # Passage on Feb. 11, 2026 (sequence 11), replaced by the vote of March 13, 2026 that has the same number.
    "2026rs:s-2026-02-11-13:26-7040": {"seq": 11, "q": "Third Reading",
                                        "yeas": "Albritton Avila Boyd Bradley Brodeur Burgess Burton Calatayud DiCeglie Gaetz Garcia Grall Gruters Harrell Hooper Leek "
                                                "Martin Massullo Mayfield McClain Passidomo Pizzo Rodriguez Rouson Simon Truenow Trumbull Wright Yarborough",
                                        "nays": "Arrington Berman Bernard Bracy_Davis Davis Jones Osgood Polsky Sharief Smith", "excused": "",
                                        "who": "All 39 senators present that day voted.", "page": "Feb. 11, 2026, page 294", "url": SJ_2026_I + "#page=301"},
}


MORE_NEEDED = "The official record lists this as failed although more members voted Yea than Nay: some questions need a two-thirds vote."


def journal_vote(row: dict, j: dict, members: dict, doc: str) -> tuple[dict, dict, dict, str]:
    """A Senate roll call from the Journal's lists: (record, votes, districts, problem). Senators the Journal lists as excused
    that day are shown as excused; any others on neither list as not voting."""
    names = {k: [x.replace("_", " ") for x in j.get(k, "").split()] for k in ("yeas", "nays", "excused")}
    pos, d = {}, {}
    sitting = [m for m in members.values() if m["ch"] == "s" and serving(m, row["date"])]
    for k, code in (("yeas", "Y"), ("nays", "N"), ("excused", "E")):
        for n in names[k]:
            hits = [m for m in sitting if any(fold(x).replace(" ", "") == fold(n).replace(" ", "") for x in m["names"])]
            if len(hits) != 1 or hits[0]["id"] in pos:
                return {}, {}, {}, f"{n} in the Senate Journal does not match exactly one senator serving that day"
            pos[hits[0]["id"]] = code
    for m in sitting:
        pos.setdefault(m["id"], "X")
    d = {m["id"]: serving(m, row["date"])["d"] for m in sitting}
    rec = {"seq": j["seq"], "ch": "s", "date": row["date"], "time": row["time"], "doc": doc, "q": [j["q"]], "y": len(names["yeas"]), "n": len(names["nays"]),
           "after": [], "pref": []}
    if (rec["y"], rec["n"]) != (row["y"], row["n"]):
        return {}, {}, {}, "the Senate Journal's lists do not add up to the totals on the bill's page"
    return rec, pos, d, ""


def journal_note(j: dict) -> str:
    who = j.get("who") or ("The Journal lists the Yeas, the Nays and the senators excused that day; any other senator is shown as not voting." if j.get("excused")
                           else "The Journal lists only Yeas and Nays; the other senators are shown as not voting.")
    return (f"The Senate's own record of this roll call was later replaced on its website by another vote's record, so this vote comes from the official "
            f"Senate Journal ({j['page']}). {who}")


def after_note(after: list, pref: list = ()) -> str:
    """The votes a Senate record adds below the roll call, and any later indication of a preference, in words."""
    say = {("Yea", ""): "{} as voting Yea", ("Nay", ""): "{} as voting Nay", ("Yea", "Nay"): "{} as changing from Yea to Nay", ("Nay", "Yea"): "{} as changing from Nay to Yea"}
    parts = [words.format(listed([n for n, a, b in after if (a, b) == k])) for k, words in say.items() if any((a, b) == k for _, a, b in after)]
    out = [f"After the roll call, the official record lists {listed(parts)}."] if parts else []
    for when, how in dict.fromkeys((w, h) for w, h, _ in pref):
        who = listed([n for w, h, n in pref if (w, h) == (when, how)])
        out.append(f"{'On ' + ap(when) + ', ' if when else 'Later, '}the official record lists {who} as indicating a preference of {how} on this vote.")
    return " ".join(out + ["The totals and the map show the roll call itself."]) if out else ""


def listed(x: list[str]) -> str:
    return " and ".join([", ".join(x[:-1]), x[-1]]) if len(x) > 1 else "".join(x)


# ---------------------------------------------------------------- what each vote was on, and how it came out

# What the build counts as a bill's main votes, and as votes about amendments.
KEY_STEP = re.compile(r"^(Passage|Final passage|Conference report|Veto override|Adoption of the)\b")
AMEND = re.compile(r"^(?:Amendment|Motion\b.* amendment)\b")
TOTALS = re.compile(r"YEAS ?(\d+)\s*,?\s*NAYS ?(\d+)", re.I)          # "YEAS 113 , NAYS 0" and "YEAS112" too


def on_day(b: dict, v: dict) -> list[str]:
    """The history lines of that chamber and day."""
    return [x for d, ch, x in b["history"] if d == v["date"] and ch == v["ch"]]


# The letters printed before an amendment's number, where they say more than "amendment".
AMEND_KIND = {"D": "rewriting the whole bill", "AA": "to another amendment", "SA": "offered in place of another", "T": "to the title"}
AMEND_WORDS = [(r"(?:strike|delete).?all", "rewriting the whole bill"), (r"amendment to .*amendment", "to another amendment"), (r"substitute", "offered in place of another"),
               (r"title", "to the title")]


def question(v: dict, b: dict) -> tuple[str, str]:
    """A vote's question in plain words and its official outcome ('' when the record gives none).

    v: the saved vote, with 'raw' (the lines printed on the vote record) and 'amendment' (its number)."""
    raw, day = " | ".join(v["raw"]), on_day(b, v)
    local = raw.startswith("Local Bills")          # the Senate's local-bill calendar; the question follows, if one is printed
    raw = re.sub(r"^Local Bills(?: \| |$)", "", raw)
    y, n = v["tot"]["Y"], v["tot"]["N"]
    other = CODE["h" if v["ch"] == "s" else "s"]
    # The line of the bill's history that gives this vote's totals.
    line = next((x for x in day if any((int(a), int(c)) == (y, n) for a, c in TOTALS.findall(x))), "")
    if local and not line:          # the history can give other totals (HB 4031 of 2025: 36-0 there; 35-1 on the record and in the Journal)
        line = next((x for x in day if re.search(r"\bpassed\b", x, re.I)), "")
    res = ("Failed" if re.search(r"\bfail|not (?:passed|adopted)|\blost\b", line, re.I) else "Adopted" if re.search(r"\badopted\b", line.split("YEAS")[0], re.I) and "pass" not in line.lower() else
           "Passed" if re.search(r"\bpassed\b", line, re.I) else "")
    m = re.match(r"([A-Z]{1,3}) - (\d{6})\b", raw)
    kind = re.match(r"[HS](B|JR|CR|R|M)", b["key"]).group(1)
    passed = bool(re.search(r"\bpassed\b", line, re.I))
    # What this chamber did that day with the other chamber's changes to the bill before voting on it again.
    before = day[:day.index(line)] if line else day
    did = next((x for x in reversed(before) if re.search(r"\b(?:concur|recede)", x, re.I)), "")
    if re.search(r"refuse|not concur", did, re.I):
        did = ""
    # Agreeing to one of the other chamber's changes only after amending it sends the bill back, even when other lines that day say just 'Concur'.
    since = before[max((i + 1 for i, x in enumerate(before) if re.search(r"\bpassed\b", x, re.I)), default=0):]
    amended = any(re.search(r"\bconcur.*\bas amended\b", x, re.I) for x in since)
    # That vote can also be recorded under the amendment's number, or with no question printed at all.
    final = raw in ("Passage", "Returning Messages", "Returning Messages | Passage") or passed and bool(m and "Returning Messages" in raw or not raw and did)
    if "Motion to Co-Introduce" in raw:          # a Yea adds the senator as a co-introducer (of the bill, or of the amendment named)
        return (f"Motion to Co-Introduce Amendment {m.group(2)} (add co-sponsors to the amendment)" if m else "Motion to Co-Introduce (add co-sponsors)"), "Failed" if y <= n else ""
    # On a bill, a bare 'Adoption' (or one on second reading) can only be of an amendment.
    if not final and (m or re.match(r"(?:Adoption|Amendment)\b", raw) and kind in ("B", "JR") and ("Second Reading" in raw or raw == "Adoption")):
        num = m.group(2) if m else v["amendment"]
        a = b["amendments"].get(num) or {}
        what = AMEND_KIND.get(m.group(1), "") if m else ""
        what = what or next((w for pat, w in AMEND_WORDS if re.search(pat, a.get("kind", ""), re.I)), "")
        by = f"offered by {a['by']}" if a.get("by") else ""
        note = ", ".join(x for x in (what, by) if x)
        return f"Amendment{f' {num}' if num else ''}" + (f" ({note})" if note else "" if num else " (the vote record does not say which one)"), amendment_result(num, v, b, day) or ("Failed" if y <= n else "")
    if "Conference Committee Report" in raw:
        return "Conference report and final passage", res
    if raw.startswith("Cosponsorship"):          # taken right after passage; a Yea lists the member as a co-sponsor
        return "Co-sponsorship (a Yea adds the member as a co-sponsor)", ""
    if kind in ("R", "CR", "M") and re.match(r"(?:Adoption|Passage|Third Reading|Second Reading)", raw):
        return f"Adoption of the {'memorial' if kind == 'M' else 'resolution'}", "Adopted" if res == "Passed" else res
    if final:
        if re.search(r"\brecede", did, re.I):
            return f"Final passage, withdrawing the {CODE[v['ch']]}’s changes", res
        if amended:          # 'Concurred in Senate amendment 184030 as amended'
            return f"Passage, agreeing to the {other}’s changes after amending them (sent back to the {other})", res
        return "Final passage" + (f", agreeing to the {other}’s changes" if did else ""), res
    if raw in ("Passage | Third Reading", "Third Reading") or not raw and passed:          # some records print no question
        return ("Passage as amended" if re.search(r"\bas amended\b", line) else "Passage"), res
    if raw.startswith("Motion"):
        what = raw.split(" | ")[0]
        # Fewer Yeas than Nays fails under any rule; with more Yeas, only the record can say (some motions need two-thirds).
        said = res if "motion" in line.lower() else ""          # a vote on the bill that day can have the same totals
        if what == "Motion to read Third Time" and not said and any(re.match(r"Read 3rd time", x, re.I) for x in day):
            said = "Adopted"          # the bill was read the third time that day, which the motion allowed
        return {"Motion to temporarily postpone": "Motion to temporarily postpone the bill (put it off for now)", "Motion to Co-Introduce": "Motion to Co-Introduce (add co-sponsors)",
                "Motion to read Third Time": "Motion to read the bill a third time on the same day (needs a two-thirds vote)"}.get(what, what), said or ("Failed" if y <= n else "")
    print(f"  new kind of question on {v['id']} ({b['label']}): {raw!r}; history: {line!r}", flush=True)
    return raw.replace(" | ", ", "), res


def amendment_result(num: str, v: dict, b: dict, day: list[str]) -> str:
    """What the official record says became of an amendment in this chamber that day."""
    said = [x for x in day if num and num in x and "mendment" in x]
    said += [x for x in [(b["amendments"].get(num) or {}).get("result", "")] if x.startswith(CODE[v["ch"]]) and us_date(x) == v["date"]]
    for x in said:
        if re.search(r"\bfailed\b", x, re.I):
            return "Failed"
        if re.search(r"\badopted\b", x, re.I):
            return "Adopted"
    return ""


# The voters' decisions on constitutional amendments (the Division of Elections' official results of Nov. 3, 2026).
VOTERS = {("2025rs", "HJR5019"): "Rejected by the voters, Nov. 3, 2026 (40.9% voted yes; 60% was needed)",
          ("2025rs", "HJR1215"): "Rejected by the voters, Nov. 3, 2026 (58.21% voted yes; 60% was needed)",
          ("2026s6", "HJR1F"): "Approved by the voters, Nov. 3, 2026 (61.98% voted yes; 60% was needed)"}


def companions(text: str) -> str:
    """'see CS/CS/HB 175 (Ch. 2026-176), SR 12 (Adopted)' -> 'HB 175 (Chapter 2026-176) and SR 12 (adopted)'"""
    out = []
    text = re.sub(r"(?<=\d) ([A-I])(?= ?\(|,|$)", r"-\1", text)          # 'HB 5001 E (Ch. 2026-232)'
    for doc, what in re.findall(r"(?:CS[/ ])*([HS](?:B|JR|CR|R|M) [\d]+-?(?:[A-I]\b|Org\.)?)(?:\s*\(([^)]*)\))?", text):
        key = parse_bill(doc.strip())
        if key:
            what = re.sub(r"^Ch\.\s*", "Chapter ", what)
            out.append(bill_label(key) + (f" ({what if what.startswith('Chapter') else what.lower()})" if what else ""))
    return listed(out)


def status_words(b: dict, session: str) -> tuple[str, str, bool, bool]:
    """(status in plain words, chapter of the Laws of Florida, passed by both chambers, finished)"""
    hist, own = b["history"], "h" if b["key"][0] == "H" else "s"
    law = [m.group(1) for _, _, x in hist for m in [re.search(r"Chapter No\.?\s*(\d{4}-\d+)", x)] if m]
    if law:
        return f"Became law: Chapter {law[-1]}, Laws of Florida", f"Chapter {law[-1]}, Laws of Florida", True, True
    veto = [d for d, _, x in hist if re.match(r"Vetoed by (the )?Governor", x, re.I)]
    if veto:
        return f"Vetoed by the governor, {ap(veto[-1])}", "", True, True
    when = us_date(b["last"])          # '5/12/2026 Senate - Laid on Table', '7/1/2026 - Chapter No. 2026-230'
    m = re.match(r"\S+ (House|Senate)? ?- (.*)", b["last"])
    at = m.group(1)[0].lower() if m and m.group(1) else own
    act = re.sub(r"\s*-SJ \d+.*$", "", m.group(2) if m else b["last"])
    main, _, rest = re.sub(r"[,;] companion bill\(?s?\)? passed, see", "\0", act, flags=re.I).partition("\0")
    also = f" A companion bill passed: {companions(rest)}." if companions(rest) else ""
    here, there = CODE[at], CODE["s" if at == "h" else "h"]
    joint = b["key"][1:3] == "JR"
    if "filed with Secretary of State" in main:
        if joint:
            return "Passed by both chambers. " + VOTERS.get((session, b["key"]), "It takes effect only if at least 60% of voters approve it"), "", True, True
        return f"Adopted by both chambers, {ap(when)}", "", True, True
    passed = {ch for d, ch, x in hist if ch and re.search(r"\bpassed\b.*YEAS", x, re.I)}
    if re.match(r"Died in returning messages", main, re.I):
        return "Passed by both chambers in different versions. Died when the session ended without agreement on one." + also, "", False, True
    if re.match(r"Died in conference", main, re.I):
        return "Passed by both chambers in different versions. Died in a conference committee when the session ended." + also, "", False, True
    if re.match(r"Died in messages", main, re.I) and at != own:
        return f"Passed by the {there}. Died in the {here}, which did not take it up before the session ended." + also, "", False, True
    d = re.match(r"Died (?:in|on) (.+)", main) or re.match(r"Died (pending .+)", main)
    if d and re.search(r"calendar", d.group(1), re.I):
        return (f"Passed by the {there}. " if at != own and passed else "") + f"Died on the {here}’s calendar when the session ended." + also, "", False, True
    if d:
        where = "before it was sent to a committee" if d.group(1).startswith("pending") else f"in committee ({d.group(1)})"
        return (f"Passed by the {there}. " if at != own and passed else "") + f"Died in the {here} {where} when the session ended." + also, "", False, True
    if re.match(r"(?:Original bill )?Laid on Table|Substituted\b", main, re.I):
        other = companions(rest) or companions(main)
        return (f"Set aside in the {here} for a companion bill that passed: {other}" if companions(rest) else
                f"Set aside in the {here} for another bill: {other}" if other else f"Set aside in the {here} (laid on the table)"), "", False, True
    d = re.search(r"failed to pass.*?YEAS ?(\d+)\s*,?\s*NAYS ?(\d+)", main, re.I)
    if d:
        return f"Failed to pass in the {here}, {ap(when)} ({d.group(1)}–{d.group(2)})", "", False, True
    if re.match(r"Adopted", main) and b["key"][1] == "R":
        return f"Adopted by the {here}, {ap(when)}", "", True, True
    return main + (f" ({here})" if m and m.group(1) else "") + f", {ap(when)}", "", False, False


def bill_record(b: dict, session: str) -> dict:
    status, chapter, passed, over = status_words(b, session)
    return {"title": b["title"], "sum": b["summary"], "status": status.rstrip("."), "chapter": chapter, "passed": passed, "over": over}


# ---------------------------------------------------------------- reading bills and votes

def season(session: str) -> tuple[str, str]:
    """When a session's bill list is read: daily between these dates, then about weekly until the next summer (a later
    session can override a veto)."""
    y = int(session[:4])
    if not session.endswith("rs"):
        return f"{y}-01-01", f"{y}-12-31"
    d = dt.date(y, 3, 2) if y % 2 else dt.date(y, 1, 9)          # the Tuesday after the first Monday of March; the second one in January
    return (d + dt.timedelta(days=(1 - d.weekday()) % 7)).isoformat(), f"{y}-08-31"


def sessions_today(run: Run, names: list[str], meta: dict) -> list[str]:
    """Which sessions to read on this run, the newest first."""
    today, out = run.today.isoformat(), []
    for s in sorted({session_id(x) for x in names} - {""}, key=lambda s: (s[:4], s[4] == "s", s), reverse=True):
        if int(s[:4]) < CONFIG["term"]["first_year"]:
            continue
        state = (meta.get("sessions") or {}).get(s) or {}
        start, end = season(s)
        unfinished = not state.get("checked") or state.get("left")
        week = (run.today - dt.timedelta(days=6)).isoformat()
        if start <= today <= end or unfinished and today >= start or state.get("checked", "") < week and today <= f"{int(s[:4]) + 1}-07-31":
            out.append(s)
    return out


def read_list(run: Run, session: str, first: str = "") -> list[dict] | None:
    """Every bill of a session with its latest action; None if the list could not be read in full."""
    out: dict[str, dict] = {}
    name = official(session)
    for p in range(1, 100):
        page = first if p == 1 and first else run.get(f"/Session/Bills/{name}?chamber=both&PageNumber={p}")
        rows = [r for r in parse_bill_list(page) if r["session"] == name]
        new = [r for r in rows if r["num"] not in out]
        out.update({r["num"]: r for r in new})
        if len(rows) < 50 or not new:          # past the last page, the last page is shown again
            return list(out.values())
    return None


def read_vote(run: Run, row: dict) -> dict:
    """The vote record behind one line of a bill's vote table."""
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)          # it notes every unusual font
    raw = run.get(row["pdf"], binary=True)
    return parse_vote("\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)) or {}


def update_bills(run: Run, session: str, rows: list[dict], members: dict, meta: dict) -> None:
    """Open every bill that has been on the floor and whose latest action is new, and save its votes."""
    today, name = run.today.isoformat(), official(session)
    folder, bills_path = run.dir / "votes" / session, run.dir / "bills" / f"{session}.json"
    doc = read_json(bills_path, {}) or {}
    bills, seen = doc.get("bills", {}), doc.get("seen", {})
    held, retry = meta.setdefault("held", {}), meta.setdefault("retry", {})
    saved = {v["id"]: v for v in (read_json(p, {}) or {} for p in sorted(folder.glob("*.json"))) if v.get("id")}

    def due(r: dict) -> bool:
        again = retry.get(f"{session}:{r['num']}")
        return seen.get(r["num"]) != r["act"] if not again else again <= today or seen.get(r["num"]) != r["act"]

    todo = [r for r in rows if (not off_floor(r) or r["num"] in seen) and due(r)]
    todo.sort(key=lambda r: us_date(r["act"]), reverse=True)          # the latest actions first
    if run.args.max_new is not None:
        todo = todo[:run.args.max_new]
    opened = added = 0

    def save() -> None:
        write_json(bills_path, {"session": session, "checked": today, "bills": dict(sorted(bills.items())), "seen": dict(sorted(seen.items(), key=lambda kv: (len(kv[0]), kv[0])))})

    for i, r in enumerate(todo):
        if run.out_of_time():
            run.problem(f"stopped {'after repeated failed requests' if run.failures[SITE] >= MAX_FAILURES else 'for today'} with {len(todo) - i} bills of the "
                        f"{name} session still to open; they are read on the next run")
            break
        url = f"/Session/Bill/{name}/{r['num']}"
        try:
            b = parse_bill_page(run.get(url))
        except FetchError as e:
            print(f"  {r['key']} could not be read ({e}); will retry", flush=True)
            continue
        if not b or b["key"] != r["key"]:
            run.problem(f"the page of {bill_label(r['key'])} ({name}) could not be understood; will retry")
            continue
        opened += 1
        ok, mine = True, set()
        before = [v for v in saved.values() if v["bill"] == b["key"]]
        for row in b["votes"]:
            hk = f"{session}:{row['ch']}-{row['date']}-{row['time']}-{r['num']}"
            src = JOURNAL[hk]["url"] if hk in JOURNAL else SITE + row["pdf"]
            was = next((v for v in before if (v["ch"], v["date"], v["time"], v["src"]) == (row["ch"], row["date"], row["time"], src)), None)
            if was and (was["tot"]["Y"], was["tot"]["N"]) == (row["y"], row["n"]):
                was["amendment"] = row["amendment"]
                mine.add(was["id"])
                held.pop(hk, None)
                continue
            why, rec, pos, d = "", {}, {}, {}
            if hk in JOURNAL:          # its own record was replaced on the site; read from the Senate Journal
                rec, pos, d, why = journal_vote(row, JOURNAL[hk], members, b["label"])
            else:
                try:
                    rec = read_vote(run, row)
                    if not rec:
                        why = "its official record could not be understood"
                except Exception as e:          # one unreadable record never stops the rest
                    print(f"  {b['label']} vote of {row['date']} {row['time']} could not be read ({type(e).__name__}: {e})", flush=True)
                    why = "its official record could not be read"
                if not why and (rec["ch"], rec["date"], rec["time"], rec["y"], rec["n"]) != (row["ch"], row["date"], row["time"], row["y"], row["n"]):
                    why = "its official record and the bill’s page give a different time or totals"
                if not why and b["key"] not in names_on(rec["doc"]):
                    why = f"its official record names another bill ({rec['doc']})"
                if not why:
                    pos, d, why = match_votes(rec, members)
            if why:
                ok = False
                if hk not in held:
                    run.problem(f"{CODE[row['ch']]} vote on {bill_label(b['key'])} ({ap(row['date'])}) held back: {why}")
                held[hk] = {"since": (held.get(hk) or {}).get("since", today), "ch": row["ch"], "seq": rec.get("seq", 0), "session": session, "url": SITE + row["pdf"], "why": why,
                            "label": f"{CODE[row['ch']]} vote on {bill_label(b['key'])}, {ap(row['date'])} ({row['y']}–{row['n']})", "bill": b["key"]}
                continue
            held.pop(hk, None)
            # House votes are numbered through the term; Senate votes start again at 1 each day, so the date is part of the number.
            seq = rec["seq"] if rec["ch"] == "h" else int(rec["date"][5:7] + rec["date"][8:10]) * 1000 + rec["seq"]
            v = {"id": f"{session}-{rec['ch']}-{seq}", "ch": rec["ch"], "session": session, "seq": seq, "date": rec["date"], "time": rec["time"], "bill": b["key"],
                 "q": "", "act": "", "res": "", "note": journal_note(JOURNAL[hk]) if hk in JOURNAL else after_note(rec["after"], rec.get("pref", [])), "tot": {k: sum(1 for c in pos.values() if c == k) for k in "YNXEA"}, "doc": rec["doc"], "raw": rec["q"],
                 "amendment": row["amendment"], "version": row["version"], "src": src, "bill_url": bill_url(b["key"], session), "pos": pos, "d": d, "read": today}
            if v["id"] in saved and saved[v["id"]]["bill"] != b["key"]:
                run.problem(f"{v['id']} is the number of votes on two bills: {saved[v['id']]['bill']} and {b['key']}")
                ok = False
                continue
            if v["id"] not in saved:
                added += 1
                run.changed.append(v["id"])
            saved[v["id"]] = v
            mine.add(v["id"])
        if b.get("unclear"):
            run.problem(f"{b['unclear']} lines of the vote table of {bill_label(b['key'])} ({name}) could not be understood")
            ok = False
        else:
            for v in [v for v in saved.values() if v["bill"] == b["key"] and v["id"] not in mine]:
                print(f"  {v['id']} ({v['bill']}) is no longer on the bill's page; removed", flush=True)
                (folder / f"{v['id']}.json").unlink(missing_ok=True)
                saved.pop(v["id"])
        folder.mkdir(parents=True, exist_ok=True)
        for vid in sorted(mine):
            v = saved[vid]
            v["act"], v["res"] = question(v, b)
            note = v["note"].replace(MORE_NEEDED, "").strip()
            v["note"] = f"{note} {MORE_NEEDED}".strip() if v["res"] == "Failed" and v["tot"]["Y"] > v["tot"]["N"] else note
            write_json(folder / f"{vid}.json", v)
        if mine or any(h.get("bill") == b["key"] and h["session"] == session for h in held.values()):
            bills[b["key"]] = bill_record(b, session)
        seen[r["num"]] = r["act"]
        rk = f"{session}:{r['num']}"
        if ok:
            retry.pop(rk, None)
        else:          # tried again the next day, then weekly
            retry[rk] = (run.today + dt.timedelta(days=7 if rk in retry else 1)).isoformat()
        if opened % 25 == 0:
            save()
    if rows or bills:
        save()
    left = sum(1 for r in rows if not off_floor(r) and r["num"] not in seen)
    meta.setdefault("sessions", {})[session] = {"checked": today, "votes": len(saved), "left": left}
    print(f"Florida {name}: {len(rows)} bills on the official list, {opened} opened, {added} new votes, {len(saved)} saved, {left} bills still to open, "
          f"{sum(1 for h in held.values() if h['session'] == session)} votes held back", flush=True)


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
            # The newest regular session's list also names every other session.
            year = today.year + (today.isoformat() >= term_start(today.year) if today.year % 2 == 0 else today.month == 12)
            first = run.get(f"/Session/Bills/{year}?chamber=both&PageNumber=1")
            names = re.findall(r'<option[^>]*value="(20\d\d[A-Z]?)"', first)
            if len(names) < 5:
                run.problem("the official list of sessions could not be read; only the sessions already known are read")
            names = [official(s.lower()) for s in args.sessions] if args.sessions else names + [official(s) for s in meta.get("sessions") or {}]
            for s in sessions_today(run, names, meta) if not args.sessions else [session_id(x) for x in names]:
                if run.out_of_time():
                    run.problem(f"the {official(s)} session was not checked today: out of time")
                    continue
                try:
                    rows = read_list(run, s, first if s == f"{year}rs" else "")
                except FetchError as e:
                    run.problem(f"the list of {official(s)} bills could not be read ({e}); kept the saved votes")
                    continue
                known = len((read_json(run.dir / "bills" / f"{s}.json", {}) or {}).get("seen", {}))
                if rows is None or len(rows) < known:
                    run.problem(f"the list of {official(s)} bills could be read only in part; kept the saved votes")
                    continue
                update_bills(run, s, rows, members, meta)
            update_house_committees(run, members, meta)
            update_details(run, members)
    except FetchError as e:
        run.problem(f"the Senate's website could not be read ({e}); kept the saved votes")
    finally:
        save_members(run, members)
        finish(run, meta)
    return run


def finish(run: Run, meta: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
