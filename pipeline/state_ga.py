"""Georgia General Assembly connector for the state legislatures pages.

Official source: www.legis.ga.gov, the General Assembly's website. Its pages load their votes through a data service
that needs a key the General Assembly has not given us, so this connector does not use it. It reads only the open
documents on the same site:

  Journals        one PDF per chamber and session, with every member's vote on every roll call (ga_journal.py).
                  They come out after a session ends: the 2026 files are dated July (House) and December (Senate)
  status reports  one PDF per year with each bill's official short name and the dates of its steps (ga_status.py)
  House members   a spreadsheet: district, party, office, counties, committees. Home addresses, birth dates, family and
                  staff names in it are never saved
  seating chart   the Senate's, with each senator's last name and district

There is no open list of senators, so states/ga/members.yml says who holds each seat, term by term, and
states/ga/journals.yml says where the Journals and status reports are.

A roll call is published only when every member serving that day is on it exactly once, every seat shown as vacant is
vacant, and the Yea and Nay votes add up to the printed totals. Anything else is held back and listed on the page.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import time
import unicodedata

import yaml

import ga_journal
import ga_status
from common import FetchError, fetch, read_json, write_json
from states_common import ROOT
import roster_check

SITE = "https://www.legis.ga.gov"
DOCS = SITE + "/api/document/docs/default-source/"
HOUSE_LIST = "house-document-library/housemember_publicinfo.xls"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "GA", "slug": "georgia", "name": "Georgia", "body": "Georgia General Assembly", "capital": "Atlanta",
    # 180 House and 56 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 56, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 180,
              "district": "House district"},
    },
    "districts": 180,
    # Members serve until the next General Assembly convenes, on the second Monday in January (Ga. Const. art. III, sec. II,
    # par. V, and sec. IV, par. I): those elected Nov. 3, 2026 take office Jan. 11, 2027. Until then, this page shows the
    # members serving now.
    "term": {"start": "2026-11-04", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},          # the number needed depends on the question: see "terms" below
    "zooms": [
        ["Atlanta area", [-84.85, 33.40, -83.85, 34.20]],
        ["Augusta area", [-82.50, 33.25, -81.85, 33.65]],
        ["Savannah area", [-81.50, 31.80, -80.80, 32.30]],
        ["Macon and Warner Robins", [-83.95, 32.45, -83.40, 33.00]],
        ["Columbus area", [-85.10, 32.35, -84.65, 32.70]],
        ["Athens area", [-83.60, 33.80, -83.15, 34.10]],
    ],
    "words": {"X": "Not voting", "E": "Excused", "A": "Suspended"},
    "credit": {"h": "Georgia General Assembly", "s": "Georgia General Assembly"},          # under each official portrait
    "tally": [["X", "not voting"], ["E", "excused"], ["A", "suspended"]],
    "page": {"VOTE": "roll call", "FRESH": "Votes added when the official Journals come out"},
    # Shown instead of "each vote appears the morning after it happens".
    "late": "Votes appear here when the General Assembly publishes its official Journals, after the session.",
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/search",
        "voter_lookup": "https://mvp.sos.ga.gov/s/",
        "boundaries": SITE + "/find-my-legislator",
        "elections": "https://sos.ga.gov/elections-division-georgia-secretary-states-office",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='13'"},
    "about": {
        "sources": "Roll call votes: the official <a href=\"https://www.legis.ga.gov/house/journals\" rel=\"noopener\">House</a> and <a "
                   "href=\"https://www.legis.ga.gov/senate/journals\" rel=\"noopener\">Senate</a> Journals, which print every member’s vote. Each "
                   "“Official tally” link opens the Journal at that page; the files are large and can take a minute to load. Bill names and "
                   "outcomes: the two chambers’ official status reports; for the June 2026 special session, the official bill pages and the Journals’ captions. Members: the <a href=\"https://www.legis.ga.gov/\" rel=\"noopener\">General "
                   "Assembly</a>’s lists and the Secretary of State’s official election results. District map: the U.S. Census Bureau’s copy of "
                   "Georgia’s House and Senate districts. Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Georgia has 180 House districts and 56 Senate districts. They are drawn separately, so a House district and the Senate "
                     "district with the same number are different places. Your address has one representative and one senator. Use the House and "
                     "Senate buttons above the map to switch maps. Near a district line, check your voter record on the Secretary of State’s <a "
                     "href=\"https://mvp.sos.ga.gov/s/\" rel=\"noopener\">My Voter Page</a>.",
        "terms": "<b>Yea / Nay:</b> the Journal records the member as voting yes or no. <b>Not voting:</b> the Journal shows no vote for the member. "
                 "The Speaker and whoever is presiding rarely vote. <b>Excused:</b> the chamber excused the member. A few Senate lists have a “C” "
                 "beside a name, which the Journal does not explain. It is shown as Excused if the Journal says that senator was excused that day and "
                 "shows no vote by the senator since then, and otherwise as Not voting. <b>Suspended:</b> the member was "
                 "suspended from office by executive order and is not on the roll call. <b>Not in office:</b> the member was not serving when the vote "
                 "happened. <b>By substitute:</b> the chamber voted on a rewritten version of the bill. <b>Engross:</b> in the Senate, a bill that is "
                 "engrossed cannot be amended on the floor. <b>Table:</b> to set a bill aside; it can be taken up again later. <b>Local bills</b> affect "
                 "one county or city. Both chambers usually pass many of them with one roll call, shown here as a block vote. <b>Votes needed:</b> a "
                 "bill needs a majority of all the seats to pass, 91 in the House and 29 in the Senate, not just more Yeas than Nays. Some measures, "
                 "such as local homestead exemptions from property tax, need two-thirds of all the seats. Members sometimes state in the Journal that they meant to "
                 "vote or to vote differently. This page shows the recorded vote. <b>Bill names</b> are the General Assembly’s own, as they read in its "
                 "final status report or, where there is none, shortened from the captions in the Journals. A chamber can change or replace a bill’s "
                 "text while its number and official name stay the same. Where we found that the official name does not fit the text voted on, or leaves "
                 "out a main part of it, the vote shows a title taken from that text’s caption or amendments, shortened.",
        "listed": "Every floor roll call on a bill or resolution printed in the House and Senate Journals since January 2025, the June 2026 special "
                  "session included: passage, amendments, agreement to the other chamber’s changes, conference reports and motions about a bill. Not "
                  "listed: votes taken by voice or by unanimous consent, which have no member-by-member record; confirmations of appointments; elections of officers; "
                  "votes on rulings of the chair; and motions not about a bill, such as motions to adjourn. Committee votes are not included yet.",
        "who": "Party is shown as listed by the General Assembly. For members elected in November 2026, it is the party on the ballot.",
    },
}

CHAMBER = {"h": "house", "s": "senate"}
SEATS = {"h": 180, "s": 56}
KEY_STEP = re.compile(r"^(Passage|Agreeing to (House|Senate) \w+|Withdrawing Senate \w+|Conference report|Adoption of the resolution)\b")
AMEND = re.compile(r"^Amendment\b|^Motion\b.*\bamendment\b")
SEARCH = {"2025rs": 1033, "2026s1": 1034}          # the sessions' numbers in the official bill search
DELAY = 2.0                # seconds between requests
PHOTO_SIZE = (208, 256)
PORTRAITS = SITE + "/api/images/default-source/portraits/"          # the official portraits the member pages show
PORTRAIT_SIZE = "?size=mpLg"          # the size the member pages ask for (261 x 348 pixels)
# Portrait files whose names do not follow "last-first-member number.jpg" from the member's listed name (as the member pages
# show them on Dec. 10, 2026).
PHOTO_FILE: dict[int, str] = {
    5071: "wayfer-baker-sylvia-5071.jpg", 5073: "howard-justin-5073.jpg", 770: "kendrick-dar-shun-770.jpg",
    5045: "martinez-reynaldo--rey--5045.jpg", 5079: "myles-lc-5079.jpg", 4960: "williams--jr-noel-4960.jpg",
    5084: "o-steen-angie-5084.jpg", 5058: "cannon-charles--chas--5058.jpg", 4878: "walker--iii-larry-4878.jpg",
    851: "jones-ii-harold-851.jpg", 855: "rhett-michael--doc--855.jpg", 4909: "payne-chuck--4909.jpg",
}
BUDGET_MINUTES = 25        # Georgia's share of the daily job; anything left is read on the next run
JOB_MINUTES = 95           # and never past this long after the state update started (the GitHub job stops at 2 hours)
MAX_FAILURES = 3           # requests in a row that fail: the website is down, so stop for today
PROCESS_START = time.monotonic()
READER = 1                 # raise this when the reading or wording of votes changes: every Journal is then read once more
RECHECK = 60               # a Journal already read is downloaded again after this many days, in case it was corrected


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", (s or "").replace("’", "'")).encode("ascii", "ignore").decode().lower()).strip()


def parse_bill(text: str):
    """'HB 144', 'hb144', 'H.B. 144', 'House Bill 144', 'SR 3', 'SB 3EX' (special session) -> 'HB144', … (None otherwise)."""
    t = re.sub(r"[.\s]+", "", str(text or "")).upper()
    t = re.sub(r"^(HOUSE|SENATE)(BILL|RESOLUTION)", lambda m: m.group(1)[0] + m.group(2)[0], t)
    m = re.fullmatch(r"([HS][BR])0*(\d{1,4})(EX)?", t)
    return f"{m.group(1)}{m.group(2)}{m.group(3) or ''}" if m else None


bill_label = ga_journal.label


def session_start(year: int) -> int:
    """Georgia's sessions run for two years, from an odd year (2025-2026)."""
    return year if year % 2 else year - 1


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year), or 2026s1 for the special session of June 2026."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"\d{4}s\d", v):
        return v
    if re.fullmatch(r"\d{4}(rs)?", v):
        return f"{session_start(int(v[:4]))}rs"
    return None if v else f"{session_start(added.year)}rs"


def session_key(session: str) -> str:
    """'2025rs' -> '2025', '2026s1' -> '2026s1' (what promote.py writes as  session: …)."""
    return session[:4] if re.fullmatch(r"\d{4}rs", session or "") else session if re.fullmatch(r"\d{4}s\d", session or "") else ""


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def bill_url(key: str, session: str) -> str:
    """The official search page, opened at the bill."""
    m = re.fullmatch(r"([HS])([BR])(\d+)(EX)?", key or "")
    s = SEARCH.get(session)
    if not m or not s:
        return SITE + "/search"
    return f"{SITE}/search?s={s}&ch={1 if m.group(1) == 'H' else 2}&d={1 if m.group(2) == 'B' else 2}&ln={m.group(3)}&p=1"


def ap(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July', 'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.'][d.month - 1]} {d.day}, {d.year}"


class OutOfTime(FetchError):
    """No more requests today."""


class Run:
    def __init__(self, data, today: dt.date, args):
        self.failures = 0
        self.started = time.monotonic()
        self.last_request = 0.0
        self.dir = data / "states" / "ga"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Georgia): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, path: str, start: bytes) -> bytes | None:
        """A document, at least two seconds after the last one. None if it is not there: the site then answers with a web page."""
        if self.out_of_time():
            raise OutOfTime(self.out_of_time())
        wait = self.last_request + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            raw = fetch(DOCS + path, timeout=90, tries=2, binary=True)
        except FetchError as e:
            if "HTTP 404" in str(e):
                self.failures = 0
                return None
            self.failures += 1
            raise
        finally:
            self.last_request = time.monotonic()
        self.failures = 0
        return raw if raw.startswith(start) else None

    def out_of_time(self) -> str:
        """Why nothing more can be downloaded today, or ''."""
        now = time.monotonic()
        if self.failures >= MAX_FAILURES:
            return "the General Assembly’s website did not answer"
        return "time ran out" if now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60 else ""


# ---------------------------------------------------------------- members

class Once(yaml.SafeLoader):
    """Refuses a field or a term that is written twice; YAML itself silently keeps the last one."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for k, _ in node.value:
            key = self.construct_object(k, deep=True)
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"“{key}” is written twice", k.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep)


def read_yaml(name: str, kind: type):
    """A file of states/ga, with a message an editor can act on if it can't be read."""
    path = ROOT / "states" / "ga" / name
    try:
        doc = yaml.load(path.read_text(encoding="utf-8"), Loader=Once)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise ValueError(f"states/ga/{name}" + (f", line {mark.line + 1}" if mark else "") + f": this line can't be read ({getattr(e, 'problem', None) or 'check its punctuation'}). "
                         "Compare it with the lines around it: spaces at the start, a comma between fields, both braces, and quotation marks around a web address") from None
    except ValueError as e:
        raise ValueError(f"states/ga/{name}: a date in it does not exist ({e}). Dates are written YYYY-MM-DD") from None
    if doc is not None and not isinstance(doc, kind):
        raise ValueError(f"states/ga/{name}: the file is not laid out as its instructions say")
    return doc


def members_file() -> dict:
    return read_yaml("members.yml", dict) or {}


FIELDS = {"d", "name", "party", "last", "page", "from", "to", "near", "also", "suspended", "vacant"}


def a_day(x, where: str, line) -> str:
    """'2026-03-13' from a date in an editor file, or '' if there is none."""
    if x in (None, ""):
        return ""
    try:
        return dt.date.fromisoformat(str(x)).isoformat()
    except ValueError:
        raise ValueError(f"{where}: “{x}” is not a date. Dates are written YYYY-MM-DD: {line}") from None


def load_terms() -> dict:
    """states/ga/members.yml as {2025: {'begins': '2025-01-13', 'h': [member, …], 's': […]}, …}."""
    where = "states/ga/members.yml"
    out = {}
    doc = members_file()
    bad = [k for k in doc if k != "senate_counties" and not (isinstance(k, int) and k % 2 and isinstance(doc[k], dict))]
    if bad or len(doc) < 2:
        raise ValueError(f"{where}: each term starts with its first year, an odd one, such as 2027: ({bad or 'none was found'})")
    for yr, term in sorted((k, t) for k, t in doc.items() if k != "senate_counties"):
        if set(term) != {"begins", "house", "senate"}:
            raise ValueError(f"{where}: the {yr} term needs begins, senate and house, and nothing else")
        t = {"begins": a_day(term["begins"], where, f"begins, {yr}")}
        if not t["begins"].startswith(f"{yr}-01-"):
            raise ValueError(f"{where}: begins: is the day the {yr} term starts, in January {yr}, not “{term['begins'] or ''}”")
        ends = f"{yr + 2}-01-31"
        for ch, word in CHAMBER.items():
            t[ch], empty = [], set()
            for x in term[word] or []:
                if not isinstance(x, dict) or not str(x.get("d", "")).isdigit() or not 1 <= int(x["d"]) <= SEATS[ch]:
                    raise ValueError(f"{where}: a line under {yr}, {word} needs a district (d:) from 1 to {SEATS[ch]}: {x}")
                if set(x) - FIELDS:
                    raise ValueError(f"{where}: {ga_journal.listed(sorted(map(str, set(x) - FIELDS)))} is not a field of this file: {x}")
                if x.get("vacant"):
                    empty.add(str(int(x["d"])))
                    continue
                if not x.get("name") or str(x.get("party") or "") not in ("", "R", "D", "I") or not str(x.get("page") or 1).isdigit():
                    raise ValueError(f"{where}: a line under {yr}, {word} needs a name; party is R, D or I, and page a number: {x}")
                name = str(x["name"])
                last = str(x.get("last") or ga_journal.SUFFIX.sub("", name).split()[-1])
                day = {k: a_day(x.get(k), where, x) for k in ("from", "to", "suspended")}
                if any(v and not t["begins"] <= v <= ends for v in day.values()):
                    raise ValueError(f"{where}: a date is outside the {yr} term: {x}")
                if day["from"] and day["to"] and day["from"] > day["to"]:
                    raise ValueError(f"{where}: the last day (to:) is before the first (from:): {x}")
                t[ch].append({"id": member_id(ch, name, last), "ch": ch, "d": str(int(x["d"])), "name": name, "last": last, "party": str(x.get("party") or ""),
                              "page": x.get("page"), "also": str(x.get("also") or ""), "near": bool(x.get("near"))} | day)
            for d in map(str, range(1, SEATS[ch] + 1)):
                seat = sorted((m for m in t[ch] if m["d"] == d), key=lambda m: m["from"] or "0")
                if not seat and d not in empty:
                    raise ValueError(f"{where}: {word} district {d} has no line in the {yr} term. If the seat is empty, write {{d: {d}, vacant: true}}")
                if any(not a["to"] or a["to"] >= (b["from"] or "0") for a, b in zip(seat, seat[1:])):
                    raise ValueError(f"{where}: two people hold {word} district {d} on the same day in the {yr} term")
        out[int(yr)] = t
    return out


def member_id(ch: str, name: str, last: str) -> str:
    """'h-adesanya-solomon'"""
    plain = fold(re.sub(r'["“”].*?["“”]', " ", ga_journal.SUFFIX.sub("", name)))
    first = re.sub(r"[^a-z]+", "-", plain.replace(fold(last), " ")).strip("-")
    return f"{ch}-{re.sub(r'[^a-z]+', '-', fold(last)).strip('-')}-{first}"


def serving(terms: dict, ch: str, date: str) -> list[dict]:
    """The members holding a seat that day."""
    yr = max((y for y, t in terms.items() if t["begins"] <= date), default=None)
    return [m for m in terms[yr][ch] if (m["from"] or "0") <= date <= (m["to"] or "9")] if yr else []


def counties(names: str) -> str:
    """'Forysth, Hall' -> 'Forsyth and Hall counties'"""
    c = [COUNTY_FIX.get(y.strip(), y.strip()) for y in names.split(",") if y.strip()]
    return f"{ga_journal.listed(c)} {'counties' if len(c) > 1 else 'County'}" if c else ""


COUNTY_FIX = {"Forysth": "Forsyth", "Troupe": "Troup", "Gwinett": "Gwinnett", "Clark": "Clarke"}          # misspelled on the list


def read_house_list(raw: bytes) -> dict:
    """The House's spreadsheet -> {district: {name, last, party, sworn, office, phone, email, county, committees, role}}. Only these are read."""
    import xlrd
    book = xlrd.open_workbook(file_contents=raw)
    sh = book.sheet_by_name("House")
    col = {str(sh.cell_value(0, i)).strip().lower(): i for i in range(sh.ncols)}
    need = ["district", "party", "last name", "first name", "house office", "capitol address", "house phone", "swearing in date",
            "counties represented", "legislative email", "title"]
    if any(k not in col for k in need):
        raise ValueError(f"its columns have changed ({', '.join(k for k in need if k not in col)} not found)")
    out = {}
    for r in range(1, sh.nrows):
        def v(k):
            return re.sub(r"\s+", " ", str(sh.cell_value(r, col[k]))).strip()
        if not re.fullmatch(r"\d+(\.0)?", v("district")) or not v("last name") or re.search(r"vacant", v("last name"), re.I):
            continue
        m = re.match(r"(.+?),? (Jr\.?|Sr\.?|II|III|IV)$", v("last name"))
        last = m.group(1) if m else v("last name")
        x = {"name": f"{v('first name')} {last}" + (f" {m.group(2)}" if m else ""), "last": last, "party": v("party")[:1]}
        try:
            x["sworn"] = xlrd.xldate_as_datetime(float(sh.cell_value(r, col["swearing in date"])), book.datemode).date().isoformat()
        except (ValueError, TypeError):
            x["sworn"] = ""
        g = re.fullmatch(r"(.*?)\s*\b(CAP|CLOB)\.?", v("house office"))          # the room number says which building; the address beside it is sometimes the other one's
        room = g.group(1) if g else v("house office")
        capitol = g.group(2) == "CAP" if g else "Square" not in v("capitol address")
        x["office"] = [f"{room} State Capitol" if capitol else f"{room} Coverdell Legislative Office Building"] + ([] if capitol else ["18 Capitol Square"]) + ["Atlanta, GA 30334"] if room else []
        p = re.sub(r"\D", "", v("house phone"))
        x["phone"] = f"({p[:3]}) {p[3:6]}-{p[6:]}" if len(p) == 10 else ""
        x["email"] = v("legislative email") if re.fullmatch(r"[\w.'-]+@house\.ga\.gov", v("legislative email")) else ""
        x["county"] = counties(v("counties represented"))
        coms = [re.sub(r"\s+", " ", str(sh.cell_value(r, i))).strip() for k, i in sorted(col.items(), key=lambda q: q[1]) if k.startswith("committee")]
        coms = [y.replace(" & ", " and ") for y in coms if y]
        roles = [y.strip() for y in v("title").split(",") if y.strip()]
        heads = [re.sub(r"^Chairman - ", "", y).replace(" & ", " and ").replace("Appropriations: ", "Appropriations - ") for y in roles if y.startswith("Chairman - ")]
        # A committee's own name can hold a comma: "Chairman - Energy, Utilities and Telecommunications".
        joined = re.sub(r"^Chairman - ", "", v("title")).replace(" & ", " and ") if len(re.findall("Chairman - ", v("title"))) == 1 and v("title").startswith("Chairman") else ""
        if joined and "," in joined:
            heads, roles = [joined], []
        x["committees"] = [f"{y} (Chair)" for y in heads] + [y for y in coms if y not in heads]
        x["role"] = ", ".join(y.replace("Pro-Tempore", "Pro Tempore") for y in roles if not y.startswith("Chairman - "))
        out[str(int(float(v("district"))))] = x
    if len(out) < 150:
        raise ValueError(f"it lists only {len(out)} members")
    return out


def same_person(m: dict, x: dict) -> bool:
    """Is this line of members.yml the person on the House's list? The last name decides, with the first letter of the first name."""
    a, b = fold(m["name"]), fold(x["name"])
    return fold(m["last"]) == fold(x["last"]) and (a[:1] == b[:1] or bool(set(re.findall(r"[a-z]{3,}", a)) & set(re.findall(r"[a-z]{3,}", b)) - {fold(m["last"])}))


def update_members(run: Run, terms: dict, meta: dict) -> dict:
    """members.json: everyone in members.yml up to today, with the House list's details for the representatives serving now."""
    old = {m["id"]: m for m in (read_json(run.dir / "members.json", {}) or {}).get("members", [])}
    today = run.today.isoformat()
    try:
        raw = run.get(HOUSE_LIST, b"\xd0\xcf\x11\xe0")
        sheet = read_house_list(raw) if raw else None
        if sheet is None:
            run.problem("the House’s list of members was not found; its details were kept as they were")
    except Exception as e:          # xlrd has its own errors for damaged files
        sheet = None
        run.problem(f"the House’s list of members could not be read ({type(e).__name__}: {str(e)[:160]}); its details were kept as they were")
    weekly = run.today.weekday() == 0 or not old
    now = max((y for y, t in terms.items() if t["begins"] <= today), default=min(terms))
    if sheet:          # someone on the House's list who is not in members.yml: shown, and reported once a week
        old_term, late = [], set()
        for d, x in sheet.items():
            mine = [m for m in terms[now]["h"] if m["d"] == d]
            if any(same_person(m, x) for m in mine):
                continue
            before = [m for y, t in terms.items() if y < now for m in t["h"] if m["d"] == d and same_person(m, x)]
            if before and (mine or x["sworn"] <= terms[now]["begins"]):          # the list still has last term's member
                late.add(d)
                old_term.append(f"District {d} ({x['name']}; {mine[-1]['name'] if mine else 'vacant'} in members.yml)")
                continue
            start = x["sworn"] if terms[now]["begins"] < x["sworn"] <= today else ""
            for m in mine:
                if not m["to"]:
                    m["to"] = (dt.date.fromisoformat(start or today) - dt.timedelta(days=1)).isoformat()
            terms[now]["h"].append({"id": member_id("h", x["name"], x["last"]), "ch": "h", "d": d, "name": x["name"], "last": x["last"], "party": x["party"],
                                    "page": before[-1]["page"] if before else None, "from": start, "to": "", "also": "", "suspended": "", "near": False})
            if weekly and not before:
                run.problem(f"House District {d}: the House’s list has {x['name']} ({x['party']}), who is not in states/ga/members.yml. The page shows this person; please add a line")
        # Compared with the page by roster_check. A district where the list still has last term's member, or no one, is
        # reported here; the senators are compared with the seating chart (check_seating).
        roster_check.listed(run, "h", [(d, x["name"]) for d, x in sheet.items() if d not in late]
                            + [(m["d"], m["name"]) for m in serving(terms, "h", today) if m["d"] in late or m["d"] not in sheet])
        for m in serving(terms, "h", today):          # in members.yml, but the list has no one there
            if weekly and m["d"] not in sheet:
                run.problem(f"House District {m['d']}: {m['name']} is in states/ga/members.yml, but the House’s list shows no one there. If the member has left, add the last day (to:)")
        if old_term and weekly and run.today > dt.date.fromisoformat(terms[now]["begins"]) + dt.timedelta(days=45):
            run.problem(f"the House’s list still has last term’s member in {ga_journal.listed(old_term[:3] + ([f'{len(old_term) - 3} more'] if len(old_term) > 3 else []))}. "
                        "The page shows the ones in states/ga/members.yml; please check them")
    else:          # people known only from the list, on a day it can't be read
        for o in old.values():
            if o["ch"] != "h" or not o.get("current") or o["terms"][-1]["term"] != now or any(same_person(m, o) for m in terms[now]["h"] if m["d"] == o["d"]):
                continue
            since = o["terms"][-1]["from"]
            mine = [m for m in terms[now]["h"] if m["d"] == o["d"]]
            if any(m["from"] > since for m in mine):
                continue
            for m in mine:
                m["to"] = m["to"] or (dt.date.fromisoformat(since) - dt.timedelta(days=1)).isoformat()
            terms[now]["h"].append({k: o[k] for k in ("id", "ch", "d", "name", "last", "party", "page")} | {"from": since, "to": "", "also": "", "suspended": "", "near": False})
    if weekly:
        check_seating(run, terms)
        ahead = max(terms) + 2
        if run.today >= dt.date(ahead - 1, 11, 10):
            run.problem(f"states/ga/members.yml has no list for the term that begins in January {ahead}. Please add the members elected in November {ahead - 1}, "
                        f"and move the dates of \"term\" in pipeline/state_ga.py on by two years")
    out: dict = {}
    for yr, t in terms.items():
        if t["begins"] > today:
            continue
        for ch in CHAMBER:
            for m in t[ch]:
                if (m["from"] or "0") > today:
                    continue
                r = out.setdefault(m["id"], {"id": m["id"], "ch": ch, "terms": []})
                r.update({k: m[k] for k in ("name", "last", "d", "party")} | {"page": m["page"] or r.get("page")})
                r["terms"].append({"term": yr, "d": m["d"], "from": m["from"] or t["begins"], "to": m["to"]})
                r["current"] = yr == now and (m["to"] or "9") >= today
                r["left"] = "" if r["current"] else m["to"] or (dt.date.fromisoformat(terms[now]["begins"]) - dt.timedelta(days=1)).isoformat()
                r["suspended"] = m["suspended"] if r["current"] and m["suspended"] and m["suspended"] <= today else ""
                r["near"] = m["near"]
    area = {str(d): counties(str(c)) for d, c in (members_file().get("senate_counties") or {}).items()}
    for r in out.values():
        if r["ch"] == "s" and r["current"]:
            r["county"] = area.get(r["d"], "")
        r["url"] = f"{SITE}/members/{CHAMBER[r['ch']]}/{r['page']}" if r.get("page") else f"{SITE}/members/{CHAMBER[r['ch']]}"
        x = (sheet or {}).get(r["d"]) if r["ch"] == "h" and r["current"] else None
        keep = ("office", "phone", "email", "county", "committees", "role", "since", "since_exact")
        if x and same_person(r, x):
            first = r["terms"][0]["from"]          # members.yml has the day from the Journal; the list is sometimes a day off
            since = first if x["sworn"] and abs((dt.date.fromisoformat(x["sworn"]) - dt.date.fromisoformat(first)).days) <= 7 else x["sworn"]
            r.update({k: x[k] for k in ("office", "phone", "email", "county", "committees", "role")} | {"since": since, "since_exact": bool(since)})
            if x["party"] and x["party"] != r["party"]:
                if weekly and r["party"]:
                    run.problem(f"House District {r['d']}: the House’s list has {r['name']} as {x['party']}, states/ga/members.yml as {r['party']}. The page follows the House’s list")
                r["party"] = x["party"]
        elif r["current"] and not sheet:
            r.update({k: old[r["id"]][k] for k in keep + ("party",) if old.get(r["id"], {}).get(k)})          # the party as last seen on the list
        out_since = r.pop("suspended")
        if out_since:
            r["role"] = f"Suspended from office by executive order, {ap(out_since)}"
        if not r.pop("near") and r["ch"] == "s" and r["current"] and len(r["terms"]) == 1 and r["terms"][0]["from"] > terms[r["terms"][0]["term"]]["begins"]:
            r.update({"since": r["terms"][0]["from"], "since_exact": True})
    if not {m["id"] for m in old.values() if m.get("current")} == {m["id"] for m in out.values() if m["current"]} and old:
        print("Georgia: the members serving have changed", flush=True)
    return out


def check_seating(run: Run, terms: dict) -> None:
    """The Senate's seating chart has every senator's last name and district. It is only used to notice a change."""
    raw = None
    for yr in (run.today.year, run.today.year - 1):
        try:
            raw = run.get(f"secretary-of-the-senate-document-library/{yr}-senate-seating-chart.pdf", b"%PDF")
        except FetchError as e:
            print(f"Georgia: the Senate seating chart could not be read ({e})", flush=True)
            return
        if raw:
            break
    if not raw or yr < session_start(run.today.year):          # none, or last term's
        if run.today.day <= 7 and run.today >= dt.date(session_start(run.today.year), 3, 1):
            run.problem("the Senate’s seating chart for this term was not found, so a change of senators would not be noticed. Please check states/ga/members.yml against the Senate’s list of members")
        return
    chart = read_chart("\n".join(ga_journal.pdf_pages(raw)))
    if len(chart) < 45:          # not the chart this was written for
        run.problem("the Senate’s seating chart looks different, so a change of senators would not be noticed")
        return
    here = {m["d"]: m for m in serving(terms, "s", run.today.isoformat())}
    for d in sorted(set(chart) | set(here), key=int):
        m, seen = here.get(d), chart.get(d, [])
        if m and not seen:
            run.problem(f"Senate District {d}: {m['name']} is in states/ga/members.yml, but the Senate’s seating chart shows no one there. If the senator has left, add the last day (to:)")
        elif not m and (new := [x for x in seen if len(seen) == 1 or not any(on_chart(h, x) for h in here.values())]):
            run.problem(f"Senate District {d}: the Senate’s seating chart has {' '.join(new)}, but states/ga/members.yml has no one there now. Please add the new senator, with the first day (from:)")
        elif m and not any(on_chart(m, x) for x in seen):
            run.problem(f"Senate District {d}: {m['name']} is in states/ga/members.yml, but the Senate’s seating chart has {seen[0] if len(seen) == 1 else 'another name'} there. "
                        "If the senator has left, add the last day (to:) and the new senator")


def read_chart(text: str) -> dict:
    """{district: the names it can be} from the seating chart: a line of names ('H. Jones Jackson Parent 6 Mangham') over a line of districts
    ('22nd 41st …'). With a name of two words ('White Carden') in a row, each district has the two or three names it can be."""
    out = {}
    lines = [x.strip() for x in text.splitlines()]
    for a, b in zip(lines, lines[1:]):
        if not re.fullmatch(r"(?:\d{1,2}(?:st|nd|rd|th)\s*)+", b):
            continue
        people = re.findall(r"(?:[A-Z]\.\s?)?[^\W\d][\w'’-]+", a)
        seats = re.findall(r"\d+", b)
        more = len(people) - len(seats)
        if 0 <= more <= 2:
            out |= {d: [x for x in people[i:i + more + 1] if not re.match("vacant", x, re.I)] for i, d in enumerate(seats)}
    return {d: x for d, x in out.items() if x}


def on_chart(m: dict, seen: str) -> bool:
    """Is this senator the one printed as 'H. Jones' or 'Jackson'? Of a last name of two words, either will do."""
    g = re.fullmatch(r"(?:([A-Z])\.\s?)?(.+)", seen)
    last = {w for n in (m["last"], m["also"]) if n for w in (fold(n), *fold(n).split())}
    return fold(g.group(2)) in last and (not g.group(1) or any(w.startswith(g.group(1).lower()) for w in given(m["name"], m["last"])))


# ---------------------------------------------------------------- names on roll calls

def given(name: str, last: str) -> list[str]:
    """What can follow the last name on a roll call: 'Smith, TP' is Tyler Paul Smith, 'Ridley, Jas' Jason Ridley."""
    words = re.findall(r"[a-z]+", fold(ga_journal.SUFFIX.sub("", re.sub(r'["“”]', "", name))).replace(fold(last), " "))
    return words + ["".join(w[0] for w in words)]


def match(label: str, people: list[dict]) -> list[dict]:
    """The members a printed name can stand for."""
    last, _, more = fold(re.sub(r"\s*\(PRS\)", "", label)).partition(",")
    more = re.sub(r"[^a-z]", "", more)
    last = ga_journal.SUFFIX.sub("", last)
    found = [m for m in people if last in (fold(m["last"]), fold(m["also"]))]
    return [m for m in found if any(g.startswith(more) for g in given(m["name"], m["last"]))] if more and more != "speaker" else found


CODE = {"Y": "Y", "N": "N", "E": "E", "": "X", "P": "X", "C": "X"}


def check(v: dict, ch: str, terms: dict) -> tuple[dict, dict, str]:
    """({member: code}, {member: district}, '') or a reason the roll call can't be used."""
    people = serving(terms, ch, v["day"])
    on_roll = [m for m in people if not (m["suspended"] and m["suspended"] <= v["day"])]
    pos: dict = {}
    vacant = set()
    for code, label in v["names"]:
        g = ga_journal.VACANT.fullmatch(label)
        if g:
            vacant.add(g.group(1))
            continue
        found = match(label, on_roll)
        if len(found) != 1:
            return {}, {}, f"the name “{label}” matches {'no member' if not found else 'more than one member'} serving that day"
        if found[0]["id"] in pos:
            return {}, {}, f"{found[0]['name']} is listed twice"
        pos[found[0]["id"]] = CODE[code]
    missing = [m["name"] for m in on_roll if m["id"] not in pos]
    if missing:
        return {}, {}, f"{ga_journal.listed(missing[:4])} {'is' if len(missing) == 1 else 'are'} not on the list"
    empty = {str(d) for d in range(1, SEATS[ch] + 1)} - {m["d"] for m in people}
    if vacant != empty:
        return {}, {}, f"the Journal lists {'District ' + ga_journal.listed(sorted(vacant, key=int)) if vacant else 'no seat'} as vacant; by members.yml it was {'District ' + ga_journal.listed(sorted(empty, key=int)) if empty else 'none'}"
    if v["odd"] and len(v["odd"]) > 40:
        return {}, {}, "the list is mixed with other text"
    y, n = (sum(c == k for c in pos.values()) for k in "YN")
    if (y, n) != (v["Y"], v["N"]):
        return {}, {}, f"the names add up to {y}-{n}, but the Journal’s total is {v['Y']}-{v['N']}"
    pos |= {m["id"]: "A" for m in people if m["id"] not in pos}
    return pos, {m["id"]: m["d"] for m in people}, ""


# ---------------------------------------------------------------- bill names

COMMON = set("georgia official code annotated relating article chapter title part section sections provide provides related matters repeal conflicting laws purposes other amend "
             "state general provisions provisions certain require requirements entitled resolution proposing amendment constitution effective date authorize definitions shall "
             "enact create revise change changes such that with from this their have been into county city local office department board commission authority".split())


def subject(text: str) -> set:
    """The telling words of a title, cut to their first five letters ('licensed', 'licensing' and 'license' are alike)."""
    return {w[:5] for w in re.findall(r"[a-z]{4,}", fold(text)) if w not in COMMON}


def another_text(name: str, first: str, cap: str) -> bool:
    """Was the text voted on about something else than the bill's official name? Georgia's chambers sometimes replace a whole bill: one that
    named an official state bread became one that set up a music office. The official name stays. An act's name can be a nickname that
    shares no word with its text, so the caption is compared with the bill's first caption too."""
    n, x, y = subject(name), subject(first), subject(cap)
    if not n or len(x) < 3 or len(y) < 3:
        return False
    like_first, like_name, named = len(x & y) / min(len(x), len(y)), len(n & y) / len(n), len(n & x) / len(n)
    return like_first < 0.3 and like_name <= 0.4 or like_first <= 0.4 and like_name < 0.3 and named >= 0.3


def texts_of(votes: dict) -> dict:
    """{vote: the caption of the text voted on}. A Journal often reprints only the caption a bill was introduced with, so a vote without
    a text of its own is on the version last voted on: the one a chamber approved or, for a motion, the last one in the same chamber."""
    out: dict = {}
    by_bill: dict = {}
    for stem, v in sorted(votes.items(), key=lambda x: (x[1]["date"], x[1]["seq"])):
        if not v.get("bills") and not v.get("bill_session"):
            by_bill.setdefault(v["bill"], []).append((stem, v))
    for mine in by_bill.values():
        for n, (stem, v) in enumerate(mine):
            out[stem] = v.get("cap") or ""
            if v.get("own") or v["act"].startswith("Withdrawing"):
                continue
            motion = v["act"].startswith("Motion")
            back = v["act"].startswith(("Agreeing", "Conference")) or motion          # this chamber is answering the other one
            for old, w in reversed(mine[:n] if not back else [x for x in mine if x[1]["date"] <= v["date"] and (x[1]["ch"] != v["ch"] or x[1]["seq"] < v["seq"] or x[1]["date"] < v["date"])]):
                if not w.get("own") or old not in out and w["ch"] == v["ch"]:
                    continue
                if w["ch"] == v["ch"] and motion or w["res"] in ("Passed", "Agreed to", "Adopted") and KEY_STEP.match(w["act"]) and (w["date"] < v["date"] or w["ch"] == v["ch"] or back):
                    out[stem] = w["cap"]
                    break
    return out


def load_titles() -> dict:
    """states/ga/titles.yml: {(session, bill): [{'words', 'votes', 'title', 'shown'}, …]}, the entries for named votes first."""
    where, out = "states/ga/titles.yml", {}
    for x in read_yaml("titles.yml", list) or []:
        if not isinstance(x, dict) or set(x) not in ({"bill", "session", "words", "title"}, {"bill", "session", "votes", "title"}) or not all(str(v or "").strip() for v in x.values()):
            raise ValueError(f"{where}: an entry needs bill, session, title and either words or votes, and nothing else: {x}")
        key, session = parse_bill(x["bill"]), highlight_session(x["session"], dt.date(2025, 1, 1))
        if not key or not session:
            raise ValueError(f"{where}: the bill number or the session can't be read: {x}")
        votes = [str(v).strip().lower().removeprefix(f"{session}-") for v in (x["votes"] if isinstance(x.get("votes"), list) else [x["votes"]] if "votes" in x else [])]
        wrong = next((v for v in votes if not re.fullmatch(rf"[hs]-20\d{{6}}-{key.lower()}-\d+", v)), None)
        if wrong is not None:
            raise ValueError(f"{where}: “{wrong}” is not a vote on {x['bill']}. Copy the end of the vote’s address, e.g. s-20250402-hb266-1: {x}")
        title = "" if str(x["title"]).strip().lower() == "official" else str(x["title"]).strip()
        entries = out.setdefault((session, key), [])
        entries += [{"words": "", "votes": v, "title": title, "shown": str(x["bill"]), "used": False} for v in votes] or [
            {"words": fold(str(x["words"])), "votes": "", "title": title, "shown": str(x["bill"]), "used": False}]
        entries.sort(key=lambda e: not e["votes"])
    return out


def title_of(key: str, session: str, stem: str, cap: str, b: dict, first: str, titles: dict) -> str:
    """A title for a vote on a text that differs from the bill's official name; '' if the official name fits."""
    for x in titles.get((session, key), []):
        if x["votes"] == stem if x["votes"] else x["words"] in fold(re.sub(r"- (?=[a-z])", "-", cap)):
            x["used"] = True
            return x["title"]
    return caption_title(cap) if b.get("named") != "caption" and another_text(b.get("title", ""), first, cap) else ""


def caption_title(cap: str) -> str:
    """A short name from an official caption: the act's own name, or the first thing it does."""
    m = re.search(r'(?:enact(?: the)?|cited as(?: the)?|create(?: the)?) ["“]([^"”]{6,110}?),?["”]', cap)
    if m:
        return m.group(1)
    m = re.search(r"\bprovide (?:for )?an? ((?:new )?homestead exemption from .+?ad valorem taxes)", cap)
    if m:
        return m.group(1)[0].upper() + m.group(1)[1:]
    t = re.sub(r"^A(?:N)? (?:BILL|RESOLUTION|ACT)\b(?:\s+(?:to be entitled an Act|TO BE ENTITLED AN ACT))?\s*", "", cap, flags=re.I)
    const = re.match(r"proposing an amendment to the Constitution", t, re.I)
    m = re.search(r"\bso as to (.+)", t)
    parts = [re.sub(r"^(?:and )?(?:to )?", "", x.strip(" .,")) for x in (m.group(1) if m else re.sub(r"^to ", "", t, flags=re.I)).split(";")]
    parts = [x for i, x in enumerate(parts) if x and (not i or not re.match(r"(?:provide|revise|define|repeal)\b.{0,20}\b(?:definitions?|terms|short title|related matters|legislative|effective|applicability|conflicting)|"
                                                    r"amend \w+ \d|for other purposes|provide for (?:procedures?|requirements|exceptions|conditions|limitations)|for purposes", x))]
    t = re.sub(r"- (?=[a-z])", "-", parts[0]) if parts else ""
    for x in parts[1:2]:          # the second thing it does, if there is room
        t = f"{t}; {x}" if len(t) + len(x) <= 150 else t
    t = t if len(t) <= 160 else t[:160].rsplit(" ", 1)[0].rstrip(",") + "…"
    return (("Constitutional amendment: " + t) if const else t[:1].upper() + t[1:]) if t else ""


# What no status report says: the voters' decision on constitutional amendments (the Secretary of State's official results of Nov. 3, 2026), and
# the official names and outcomes of a special session's bills (from the official bill pages, Dec. 8, 2026).
SPECIAL = {"2025rs": {
    "HR32": {"status": "Adopted by both chambers (Act 363, signed May 14, 2025). Approved by the voters, Nov. 3, 2026"},
    "HR251": {"status": "Adopted by both chambers (Act 638, signed May 12, 2026). Approved by the voters, Nov. 3, 2026"},
    "HR1243": {"status": "Adopted by both chambers (Act 484, signed May 11, 2026). Approved by the voters, Nov. 3, 2026"},
    "SR283": {"passed": True, "over": True},          # the text adopted set up a committee of the Senate alone
}, "2026s1": {
    "SB3EX": {"title": "Election Equipment Specifications and Standards Committee; establish", "status": "Signed by the Governor, June 25, 2026", "passed": True},
    "SB10EX": {"title": "Sales and Use Taxes; any existing special district option sales and use tax (FLOST) cease; require"},
    "HR3EX": {"title": "General Assembly; motor fuel and diesel fuel taxes; ratify Governor Brian P. Kemp's Executive Order",
              "status": "Adopted by both chambers", "passed": True},
    "SR1EX": {"title": "Senate Rules; adopt"},
    "HR1EX": {"title": "House of Representatives convened; notify Senate"},
}}


def tidy(title: str) -> str:
    """The status report's name: '"Hope for Georgia Patients Act"; enact' is shown as 'Hope for Georgia Patients Act'."""
    t = re.sub(r"\s+", " ", title).strip()
    t = re.sub(r"\s*-\s*CA$", " (constitutional amendment)", t)
    return re.sub(r"""^["'](.{4,110}?)["'](?=;|$| \(const)""", r"\1", re.sub(r"( (?:Acts?|Law)(?: of [\w ]+)?[\"']?(?: - [\w ]+)?); enact$", r"\1", t))


BOTH = re.compile(r"\(constitutional amendment\)|\bcompensat|^Joint\b|\bJoint Study\b|; dedicate$|\bU\.?S\.? Congress\b", re.I)          # resolutions both chambers must adopt


def bill_record(key: str, report: dict, year: int, dates: dict, caption: str) -> dict:
    """What the page needs from a status report. dates: {(chamber, '3/3'): '2025-03-03'}, from the votes themselves.
    A two-year session ends with its even year: until that year's report is out, a bill passed by one chamber can still go on."""
    b = report[key]
    own = "h" if key[0] == "H" else "s"
    names, word = {"h": "House", "s": "Senate"}, "adopted" if key[1] == "R" else "passed"
    final = year % 2 == 0
    title = tidy(b["title"])
    if fold(caption).startswith("a resolution proposing an amendment to the constitution") and "constitutional amendment" not in title.lower():
        title += " (constitutional amendment)"
    out = {"title": title, "chapter": "", "kind": "Bill" if key[1] == "B" else "Resolution", "passed": False, "over": final, "status": "", "report": year}
    steps = {c: b[c] for c in "hs"}
    act = next((x for c in "hs" for x in steps[c].get("act", [])), "")
    signed = next((x for c in "hs" for x in steps[c].get("signed", [])), "")
    when = ap(f"{year}-{int(signed.split('/')[0]):02}-{int(signed.split('/')[1]):02}") if signed else ""
    done = {c: [x for k in ("passed", "agreed", "conference") for x in steps[c].get(k, [])] for c in "hs"}

    def days(c: str) -> list[str]:
        return [dates[c, x] for x in steps[c].get("passed", []) if (c, x) in dates]
    if act.startswith("V"):
        out |= {"status": "Vetoed by the Governor" + (f", {when}" if when else ""), "over": True}
    elif act:
        law = f"Act {act}" + (f", signed {when}" if when else "")
        if "(constitutional amendment)" in title:
            out |= {"status": f"Adopted by both chambers ({law}). It takes effect only if voters approve it", "passed": True, "over": True}
        else:
            out |= {"chapter": law, "status": f"Became law: {law}", "passed": True, "over": True}
    elif done["h"] and done["s"]:
        if key[1] == "R":
            out |= {"status": "Adopted by both chambers", "passed": True, "over": True}
        else:
            out["status"] = "Passed by both chambers" + (", but did not become law: the official report shows no final version sent to the Governor" if final else "")
    elif done["h"] or done["s"]:
        c, other = ("h", "s") if done["h"] else ("s", "h")
        when = days(c)
        out["status"] = f"{word.capitalize()} by the {names[c]}" + (f", {ap(max(when))}" if when else "")
        # A resolution of one chamber is finished when that chamber adopts it; one still listed the year after needed the other chamber too.
        needs = key[1] == "B" or c != own or bool(BOTH.search(title)) or final and bool(when) and int(max(when)[:4]) < year
        if not needs:
            out |= {"passed": True, "over": True}
        elif final:
            out["status"] += f". Not {word} by the {names[other]} before the session ended"
    else:
        lost = next((c for c in "hs" if steps[c].get("lost")), "")
        if lost and len(steps[lost].get("reconsidered", [])) >= len(steps[lost]["lost"]):
            out["status"] = f"Defeated in the {names[lost]}, which then voted to reconsider" + (f". Not {word} before the session ended" if final else "")
        elif lost:
            out |= {"status": f"Defeated in the {names[lost]}", "over": True}
        elif final:
            out["status"] = f"Not {word} by either chamber before the session ended"
    return out


# ---------------------------------------------------------------- Journals

def load_sources() -> dict:
    """states/ga/journals.yml: {'journals': [{ch, session, year, file}], 'reports': [{session, year, file}]}"""
    where = "states/ga/journals.yml"
    doc = read_yaml("journals.yml", dict) or {}
    out = {"journals": [], "reports": []}
    if set(doc) - {"journals", "status_reports"}:
        raise ValueError(f"{where}: the file has two lists, journals and status_reports, and nothing else")
    for kind, need in (("journals", {"chamber", "session", "year", "file"}), ("status_reports", {"year", "file"})):
        for x in doc.get(kind) or []:
            if not isinstance(x, dict) or set(x) != need or not re.fullmatch(r"20\d\d", str(x["year"])):
                raise ValueError(f"{where}: a line under {kind} needs {ga_journal.listed(sorted(need))}, and nothing else: {x}")
            file, year = address(x["file"]), int(x["year"])
            if not re.fullmatch(r"[\w./-]+\.pdf", file) or file.startswith(("http", "/")) or ".." in file:
                raise ValueError(f"{where}: the file must be a PDF in the General Assembly’s document library ({DOCS}…): {x}")
            if kind == "status_reports":
                out["reports"].append({"session": f"{session_start(year)}rs", "year": year, "file": file})
                continue
            ch, session = {"house": "h", "senate": "s"}.get(str(x["chamber"]).lower()), str(x["session"]).lower()
            if not ch or not re.fullmatch(rf"{session_start(year)}rs|{year}s\d", session):
                raise ValueError(f"{where}: chamber is house or senate; the session of a {year} Journal is {session_start(year)}rs, or {year}s1 for a special session: {x}")
            if any((y["ch"], y["session"], y["year"]) == (ch, session, year) for y in out["journals"]):
                raise ValueError(f"{where}: this Journal is listed twice: {x}")
            out["journals"].append({"ch": ch, "session": session, "year": year, "file": file})
    return out


def address(file: str) -> str:
    """A file's place in the document library, from that or its whole address."""
    return re.sub(r"[?#].*$", "", str(file).strip()).split("/docs/default-source/")[-1]


def look_for_new(run: Run, sources: dict, meta: dict) -> None:
    """Once a week, from April on, try the names this year's Journals are likely to have. They are added by themselves if found."""
    found = meta.setdefault("found", [])
    listed = {(y["ch"], y["session"], y["year"]) for y in sources["journals"]}          # an address in journals.yml counts before one found earlier
    sources["journals"] += [x for x in found if (x["ch"], x["session"], x["year"]) not in listed]
    if run.today.weekday() != 0 and meta.get("looked"):
        return
    meta["looked"] = run.today.isoformat()
    for year in (run.today.year - 1, run.today.year):
        if year < 2027 or run.today < dt.date(year, 4, 15):
            continue
        for ch, names in {"h": (f"{year}-house-journal", f"{year}-regular-session-house-journal"), "s": (f"{year}-senate-journal", f"{year}-regular-session-senate-journal")}.items():
            if any(x["ch"] == ch and x["year"] == year and x["session"].endswith("rs") for x in sources["journals"]):
                continue
            for name in names:
                if run.out_of_time():
                    return
                file = f"{CHAMBER[ch]}-journal-document-library/{name}.pdf"
                try:
                    raw = run.get(file, b"%PDF")
                except FetchError as e:
                    print(f"Georgia: could not look for {file} ({e})", flush=True)
                    continue
                if raw:
                    found.append({"ch": ch, "session": f"{session_start(year)}rs", "year": year, "file": file})
                    sources["journals"].append(found[-1])
                    print(f"Georgia: found a new Journal, {file}", flush=True)
                    break
            else:
                if run.today >= dt.date(year + 1, 1, 15) and run.today.day <= 7:
                    run.problem(f"the {year} {CHAMBER[ch].capitalize()} Journal was not found. If it is on the General Assembly’s website, add its address to states/ga/journals.yml")


def roster(terms: dict, ch: str, year: int) -> str:
    """Changes when the list of who served that term does."""
    t = terms.get(session_start(year)) or {}
    return hashlib.sha256(repr([(m["id"], m["d"], m["last"], m["also"], m["from"], m["to"], m["suspended"]) for m in t.get(ch, [])]).encode()).hexdigest()[:12]


def read_journal(raw: bytes, src: dict, terms: dict) -> tuple[list[dict], list[dict], dict]:
    """(votes, held back, first captions of the chamber's own bills) of one Journal."""
    ch, session = src["ch"], src["session"]
    people = terms[session_start(src["year"])][ch]
    J = ga_journal.Journal(ga_journal.pdf_pages(raw), ch, {n for m in people for n in (m["last"], m["also"]) if n})
    votes, held, count, order = [], [], {}, {}
    for v in J.votes():
        if v.get("skip"):
            continue
        date = v["day"]
        order[date] = order.get(date, 0) + 1
        link = f"{DOCS}{src['file']}#page={v['page']}"
        keys = v.get("bills") or []
        if not date.startswith(str(src["year"])):
            why = "its date could not be read"
        elif v.get("why"):
            why = v["why"]
        else:
            pos, d, why = check(v, ch, terms)
        if why:
            held.append({"ch": ch, "seq": order[date], "session": session, "url": link, "why": why, "date": date, "bill": keys[0] if len(keys) == 1 else "",
                         "label": ", ".join(x for x in (ap(date) if re.fullmatch(r"\d{4}-\d\d-\d\d", date) else "", bill_label(keys[0]) if len(keys) == 1 else "", f"page {v['page']}") if x)})
            continue
        n = count[date, keys[0]] = count.get((date, keys[0]), 0) + 1
        rec = {"id": f"{session}-{ch}-{date.replace('-', '')}-{keys[0].lower()}-{n}", "ch": ch, "session": session, "seq": order[date], "date": date, "bill": keys[0],
               "q": "", "act": v["act"], "res": v["res"], "tot": {c: sum(x == c for x in pos.values()) for c in "YNXEA"}, "src": link, "journal": src["file"],
               "page": v["page"], "cap": v.get("cap", ""), "pos": pos, "d": d} | ({"own": True} if v.get("own") else {})
        if len(keys) > 1:
            rec["bills"] = keys
            if v.get("note"):
                rec["note"] = v["note"]
        if session[4] == "s" and not keys[0].endswith("EX"):          # a special session can take up a vetoed bill of the regular one
            rec["bill_session"] = f"{session_start(src['year'])}rs"
        votes.append(rec)
    return votes, held, J.captions()


def update_votes(run: Run, terms: dict, sources: dict, meta: dict) -> None:
    done = meta.setdefault("journals", {})
    held = meta.setdefault("held", {})
    only = {s.lower() for s in run.args.sessions} if run.args.sessions else None
    for src in sources["journals"]:
        if only and src["session"] not in only or session_start(src["year"]) not in terms:
            continue
        seen = done.get(src["file"]) or {}
        mark = [READER, roster(terms, src["ch"], src["year"])]
        fresh = seen.get("mark") == mark
        if fresh and run.today.isoformat() < seen.get("next", "") or seen.get("refused", [""])[0] == mark and run.today.isoformat() < seen["refused"][1]:
            continue
        if run.out_of_time():
            run.problem(f"stopped for today before every Journal was read ({run.out_of_time()}); the rest are read tomorrow")
            break
        later = (run.today + dt.timedelta(days=RECHECK)).isoformat()
        name = f"the {journal_name(src)}"
        try:
            raw = run.get(src["file"], b"%PDF")
        except FetchError as e:
            run.problem(f"{name} could not be downloaded ({e}); its votes were kept as they were")
            continue
        if not raw:
            run.problem(f"{name} is no longer at {DOCS}{src['file']}; its votes were kept as they were")
            if fresh:
                seen["next"] = (run.today + dt.timedelta(days=7)).isoformat()
            continue
        digest = hashlib.sha256(raw).hexdigest()[:16]
        if fresh and digest == seen.get("sha"):
            seen["next"] = later
            continue
        print(f"Georgia: reading {name} ({len(raw) // 1_000_000} MB)", flush=True)
        try:
            votes, back, caps = read_journal(raw, src, terms)
        except Exception as e:          # pypdf has many kinds of errors for a damaged file
            run.problem(f"{name} could not be read ({type(e).__name__}: {str(e)[:160]}); its votes were kept as they were")
            continue
        folder = run.dir / "votes" / src["session"]
        have = {p.stem: p for p in folder.glob(f"{src['ch']}-{src['year']}*.json")}
        why = ""
        if len(have) - len(votes) > max(2, 0.02 * len(have)):          # a Journal only grows or is corrected
            why = f"{name} now gives {len(votes)} votes instead of {len(have)}; the earlier ones were kept"
        elif src["session"].endswith("rs") and len(votes) + len(back) < 100:          # each has had about 400
            why = f"{name} gives only {len(votes)} votes, so it may be unfinished or look different; none of them were added"
        if why:          # tried again in a week, or when the reader or the member list changes
            run.problem(why + (f". {len(back)} were held back, the first because {back[0]['why']}" if back else ""))
            done[src["file"]] = seen | {"refused": [mark, (run.today + dt.timedelta(days=7)).isoformat()]}
            continue
        if len(votes) < len(have):
            run.problem(f"{name} now gives {len(votes)} votes instead of {len(have)}. The page follows the Journal as it is now")
        if back:
            run.problem(f"{len(back)} roll call{'s' if len(back) > 1 else ''} of {name} {'were' if len(back) > 1 else 'was'} held back. The first: {back[0]['label']}, because {back[0]['why']}")
        for rec in votes:
            stem = rec["id"].split("-", 1)[1]
            p = have.pop(stem, None)
            if p is None:
                run.changed.append(rec["id"])
            elif (read_json(p) or {}).get("title"):
                rec["title"] = read_json(p)["title"]          # settled again below
            write_json(folder / f"{stem}.json", rec)
        for p in have.values():          # no longer in the Journal under this name
            p.unlink()
        path = run.dir / "captions" / f"{src['session']}.json"          # {bill: [year, caption]}: the earliest is kept
        first = read_json(path, {}) or {}
        first |= {k: [src["year"], c[:900]] for k, c in caps.items() if k not in first or first[k][0] >= src["year"]}
        write_json(path, dict(sorted(first.items())))
        for k in [k for k, h in held.items() if h.get("journal") == src["file"]]:
            del held[k]
        for h in back:
            held[f"{src['session']}-{src['ch']}-{h['date']}-{h['seq']}"] = h | {"since": run.today.isoformat(), "journal": src["file"]}
        done[src["file"]] = {"mark": mark, "sha": digest, "read": run.today.isoformat(), "next": later, "votes": len(votes), "held": len(back)}


def journal_name(src: dict) -> str:
    return f"{src['year']} {CHAMBER[src['ch']].capitalize()} Journal" + (" of the special session" if src["session"][4] == "s" else "")


def mostly_held(x: dict) -> bool:
    """Was a large part of this Journal held back? Then members.yml probably differs from it."""
    return x.get("held", 0) > max(5, 0.05 * (x.get("held", 0) + x.get("votes", 0)))


def remind(run: Run, sources: dict, meta: dict) -> None:
    """Once a week, while a large part of a Journal is held back."""
    for src in sources["journals"]:
        x = meta["journals"].get(src["file"]) or {}
        if run.today.weekday() == 0 and mostly_held(x) and x.get("read") != run.today.isoformat():
            h = next((h for h in meta["held"].values() if h.get("journal") == src["file"]), {})
            run.problem(f"{x['held']} of {x['held'] + x['votes']} roll calls of the {journal_name(src)} are still held back. The first: {h.get('label', '')}, "
                        f"because {h.get('why', '')}. Please correct states/ga/members.yml; the Journal is then read again")


def update_bills(run: Run, sources: dict, meta: dict, titles: dict) -> None:
    """Names and outcomes from the status reports, saved for the bills that were voted on, and the titles of votes on another text."""
    reports = meta.setdefault("reports", {})
    saved = {s.name: {p.stem: read_json(p) for p in s.glob("*.json")} for s in (run.dir / "votes").glob("*") if s.is_dir()}
    for session, votes in sorted(saved.items()):
        path = run.dir / "bills" / f"{session}.json"
        bills = (read_json(path, {}) or {}).get("bills", {})
        keys = {k for v in votes.values() for k in (v.get("bills") or [v["bill"]]) if not v.get("bill_session")}
        keys |= {v["bill"] for other in saved.values() for v in other.values() if v.get("bill_session") == session}
        dates = {}
        for v in votes.values():
            if not v.get("bill_session"):
                dates[v["ch"], f"{int(v['date'][5:7])}/{int(v['date'][8:])}"] = v["date"]
        twice = {k for k in dates if len({v["date"] for v in votes.values() if (v["ch"], f"{int(v['date'][5:7])}/{int(v['date'][8:])}") == k}) > 1}
        # The first captions are kept only for bills that came to a roll call.
        cpath = run.dir / "captions" / f"{session}.json"
        first = {k: c for k, c in (read_json(cpath, {}) or {}).items() if k in keys}
        write_json(cpath, first)
        for src in sorted((r for r in sources["reports"] if r["session"] == session), key=lambda r: r["year"]):
            seen = reports.get(src["file"]) or {}
            if seen.get("reader") == READER and run.today.isoformat() < seen.get("next", "") and keys <= set(bills):
                continue
            if run.out_of_time():
                run.problem(f"stopped for today before the {src['year']} bill status report was read ({run.out_of_time()}); bill names were kept as they were")
                break
            try:
                raw = run.get(src["file"], b"%PDF")
                report = ga_status.read(raw) if raw else {}
            except Exception as e:
                run.problem(f"the {src['year']} bill status report could not be read ({type(e).__name__}: {str(e)[:120]}); bill names were kept as they were")
                continue
            if len(report) < 500:
                run.problem(f"the {src['year']} bill status report was not found, or looks different; bill names were kept as they were")
                continue
            for k in keys & set(report):
                if (bills.get(k) or {}).get("report", 0) > src["year"]:          # a later year's report has already said how it ended
                    continue
                own = {}
                for v in votes.values():          # a date without a year: take it from this bill's own votes
                    if k in (v.get("bills") or [v["bill"]]) and not v.get("bill_session"):
                        own[v["ch"], f"{int(v['date'][5:7])}/{int(v['date'][8:])}"] = v["date"]
                bills[k] = bill_record(k, report, src["year"], {x: y for x, y in dates.items() if x not in twice} | own, (first.get(k) or [0, ""])[1])
            reports[src["file"]] = {"reader": READER, "read": run.today.isoformat(), "next": (run.today + dt.timedelta(days=RECHECK)).isoformat(), "bills": len(report)}
        for k in keys:
            b = bills.setdefault(k, {"title": "", "chapter": "", "kind": "Bill" if k[1] == "B" else "Resolution", "passed": False, "over": False, "status": ""})
            if session[4] == "s":
                b["over"] = True
            b |= SPECIAL.get(session, {}).get(k, {})
            intro = (first.get(k) or [0, ""])[1] or next((v["cap"] for _, v in sorted(votes.items(), key=lambda x: (x[1]["date"], x[1]["seq"])) if v["bill"] == k and not v.get("bills") and v.get("cap")), "")
            b["synopsis"] = intro[:500]
            if not b["title"] or b.get("named") == "caption":          # no status report yet
                b |= {"title": caption_title(intro) or bill_label(k), "named": "caption"}
        write_json(path, {"bills": dict(sorted(bills.items()))}, pretty=True)
        texts = texts_of(votes)
        for stem, v in votes.items():
            b = bills.get(v["bill"]) or {}
            cap = texts.get(stem) or ""
            want = title_of(v["bill"], session, stem, cap, b, (first.get(v["bill"]) or [0, ""])[1], titles) if cap else ""
            new = {k: x for k, x in v.items() if k not in ("title", "heading")} | ({"title": want, "heading": cap[:700]} if want else {})
            if new != v:
                write_json(run.dir / "votes" / session / f"{stem}.json", new)
        meta.setdefault("sessions", {})[session] = {"votes": len(votes), "bills": len(keys)}
    unread = {x["session"] for x in sources["journals"] if not (meta["journals"].get(x["file"]) or {}).get("votes")}
    for (session, _), entries in titles.items():
        for x in entries:
            if not x["used"] and session in saved and session not in unread:
                run.problem(f"states/ga/titles.yml: there is no vote {x['votes']} on a text of {x['shown']}" if x["votes"] else
                            f"states/ga/titles.yml: no vote on {x['shown']} was on a text with these words: {x['words'][:80]}")


# ---------------------------------------------------------------- the daily update

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    terms, sources, titles = load_terms(), load_sources(), load_titles()          # a mistake in one of the files stops the update with its message
    fixed = load_terms()          # votes are matched only against members.yml, so reading a Journal again gives the same result
    old = {m["id"]: m for m in (read_json(run.dir / "members.json", {}) or {}).get("members", [])}
    members = update_members(run, terms, meta)
    for m in members.values():
        for k in ("photo_src", "photo_saved", "photo_missing"):
            if (old.get(m["id"]) or {}).get(k):
                m[k] = old[m["id"]][k]
    write_json(run.dir / "members.json", {"checked": today.isoformat(), "members": sorted(members.values(), key=lambda m: (m["ch"], int(m["d"]), m["last"], m["id"]))}, pretty=True)
    try:
        look_for_new(run, sources, meta)
        update_votes(run, fixed, sources, meta)
        remind(run, sources, meta)
        update_bills(run, sources, meta, titles)
        read = [x for x in sources["journals"] if (meta["journals"].get(x["file"]) or {}).get("votes")]
        for year in sorted({x["year"] for x in read if x["session"].endswith("rs")} - {x["year"] for x in sources["reports"]}):
            if today.weekday() == 0 and today.day <= 7:
                run.problem(f"states/ga/journals.yml has no status report for {year}, so its bills show names from the Journals and no outcomes. Please add the final one")
        meta["notice"] = notice(today, terms, read, [x for x in sources["journals"] if mostly_held(meta["journals"].get(x["file"]) or {})])
        if not args.skip_photos:
            update_photos(run, members)
            write_json(run.dir / "members.json", {"checked": today.isoformat(), "members": sorted(members.values(), key=lambda m: (m["ch"], int(m["d"]), m["last"], m["id"]))}, pretty=True)
    finally:
        meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
        write_json(run.dir / "meta.json", meta, pretty=True)
        prev = read_json(run.dir / "changes.json", {}) or {}
        carry = [] if prev.get("emailed", True) else prev.get("votes", [])
        write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                              "emailed": bool(getattr(args, "email_run", False))}, pretty=True)
    return run


def photo_files(m: dict) -> list[str]:
    """The portrait file names to try for a member: PHOTO_FILE, then "last-first-number.jpg" from the listed name, with the
    nickname in quotes and the full given names as other guesses."""
    if not m.get("page"):
        return []
    if m["page"] in PHOTO_FILE:
        return [PHOTO_FILE[m["page"]]]
    slug = lambda x: re.sub(r"[^a-z0-9]+", "-", fold(x).lower().replace("'", "")).strip("-")
    dash = lambda x: re.sub(r"[^a-z0-9]+", "-", fold(x).lower()).strip("-")          # "O'Steen" -> "o-steen"
    name = re.sub(r",?\s+(Jr\.?|Sr\.?|II|III|IV)$", "", m["name"].strip())
    nick = re.search(r'"([^"]+)"', name)
    plain = re.sub(r'\s*"[^"]+"\s*', " ", name).split()
    given = plain[:-len(m["last"].split())] if plain[-len(m["last"].split()):] == m["last"].split() else plain[:-1]
    firsts = [given[0]] if given else []
    if nick:
        firsts.append(nick.group(1))
    if len(given) > 1:
        firsts.append(" ".join(given))
    out = []
    for f in firsts:
        for x in (f"{slug(m['last'])}-{slug(f)}-{m['page']}.jpg", f"{dash(m['last'])}-{dash(f)}-{m['page']}.jpg"):
            if x not in out:
                out.append(x)
    return out


def update_photos(run: Run, members: dict) -> None:
    """Each current member's official portrait, the one their page on the General Assembly's website shows. A member whose
    portrait file is not found is tried again after a month (add the file name to PHOTO_FILE to fix it sooner)."""
    from PIL import Image, ImageOps
    month = (run.today - dt.timedelta(days=30)).isoformat()
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    for m in sorted(members.values(), key=lambda m: m["id"]):
        if not m.get("current") or run.out_of_time():
            continue
        have = (photos / f"{m['id']}.jpg").exists()
        if have and m.get("photo_saved") and m.get("photo_saved") == m.get("photo_src"):
            continue
        if not have and (m.get("photo_missing") or "") > month:
            continue
        files = [m["photo_src"].rsplit("/", 1)[-1]] if m.get("photo_src") and m["photo_src"].endswith(f"-{m.get('page')}.jpg") else []
        files += [f for f in photo_files(m) if f not in files]
        for f in files:
            wait = run.last_request + DELAY - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                raw = fetch(PORTRAITS + f + PORTRAIT_SIZE, timeout=120, tries=2, binary=True)
            except FetchError as e:
                if "HTTP 404" not in str(e):
                    print(f"  photo for {m['name']} could not be read ({e})", flush=True)
                    break
                continue
            finally:
                run.last_request = time.monotonic()
            try:
                img = ImageOps.fit(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS,
                                   centering=(0.5, 0.25))
            except Exception as e:      # not a picture: try the next name
                print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
                continue
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
            (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
            m["photo_src"] = m["photo_saved"] = PORTRAITS + f
            m.pop("photo_missing", None)
            break
        else:
            if not have:
                m["photo_missing"] = run.today.isoformat()
                print(f"  Georgia: no portrait found for {m['name']} ({m['ch'].upper()}D{m['d']}, member {m.get('page')}); "
                      f"tried {', '.join(files)}", flush=True)


def notice(today: dt.date, terms: dict, read: list, stuck: list) -> str:
    """Why this year's votes are not here yet, and who is shown around a change of term."""
    yr = today.year if today >= dt.date(today.year, 1, 8) else today.year - 1
    have = {y: {x["ch"] for x in read if x["year"] == y and x["session"].endswith("rs")} for y in range(2025, yr + 1)}
    late = [y for y in have if have[y] | {x["ch"] for x in stuck if x["year"] == y and x["session"].endswith("rs")} != {"h", "s"}]
    out = ["Georgia’s votes come from the official House and Senate Journals, which are published after the session."]
    if late:
        out.append(f"Votes from {ga_journal.listed([str(y) for y in late])} will appear here when {'its' if len(late) == 1 else 'their'} Journals come out.")
        for y in late:
            if have[y]:
                here, there = ("House", "Senate") if have[y] == {"h"} else ("Senate", "House")
                out.append(f"The {here}’s votes from {y} are here; the {there}’s are not yet.")
    else:
        out.append(("The 2026 files are dated July (House) and December (Senate), so votes" if yr == 2026 else "Votes") + f" from the {yr + 1} session will not appear here until after it ends.")
    if stuck:
        out.append(f"The {ga_journal.listed([journal_name(x) for x in stuck])} {'is' if len(stuck) == 1 else 'are'} out, but many of {'its' if len(stuck) == 1 else 'their'} roll calls "
                   "do not match this page’s list of members yet. They are held back until that is settled.")
    begun = [t for t in terms.values() if t["begins"] <= today.isoformat()]
    ahead = [(y, t) for y, t in terms.items() if t["begins"] > today.isoformat()]
    if ahead and today > dt.date(ahead[0][0] - 1, 11, 2):
        out.append(f"Members elected in November {ahead[0][0] - 1} take office {ap(ahead[0][1]['begins'])}. Until then, this page shows the members serving now.")
    elif len(begun) > 1 and today < dt.date.fromisoformat(begun[-1]["begins"]) + dt.timedelta(days=365) and late:
        out.append(f"This page shows the members who took office {ap(begun[-1]['begins'])}. Earlier votes were cast by the members serving then, so new members show as “Not in office” on them.")
    return " ".join(out)


def public_config(meta: dict) -> dict:
    return {"late": CONFIG["late"], "fresh": CONFIG["page"]["FRESH"]} | ({"notice": meta["notice"]} if meta.get("notice") else {})
