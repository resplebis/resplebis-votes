"""New Hampshire General Court connector for the state legislatures pages.

Official sources, all on gc.nh.gov (the General Court's website; gencourt.state.nh.us forwards there). No key is needed.
The site's robots.txt asks for 11 seconds between requests; this page waits 12.

  /bill_status/legacy/bs2016/Roll_calls/billstatus_rcdetails.aspx?vs={n}&sy={year}&lb={H|S}: each roll call, numbered
      through the session year in each chamber, with the date, the question, the totals and every member's vote, party,
      county and district (Yea, Nay, Not Voting, Excused, Presiding).
  /dynamicdatadump/RollCallSummary.txt: the current session year's roll calls (number, date, bill, question, totals,
      title), the General Court's own data table. It says which roll calls are new; each is then read from its page.
  /dynamicdatadump/Docket.txt: each bill's docket. A roll call is tied to its bill and its result through the docket
      entry printed with it ("Ought to Pass with Amendment 2025-0079h: MA RC 351-6 02/06/2025 HJ 4 P. 8").
  /bill_status/legacy/bs2016/results.aspx?txtsessionyear={year}: every bill of a session year, with its title, status
      and chapter of law.
  /dynamicdatadump/legislators.txt and /downloads/members.txt: the members serving now (district, party, email, phone,
      committees).
  /rsa/html/LXIII/662/662-5.htm: RSA 662:5, the law that lists the House districts and their towns, including the
      floterial districts, which overlap other districts.

A vote is published when its page lists every member once, and the members' Yeas and Nays add up to the printed totals.
Anything that does not check out is held back, tried again on later runs and listed on the page.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import io
import csv
import json
import re
import time
import unicodedata

from pathlib import Path

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://gc.nh.gov"
DUMP = SITE + "/dynamicdatadump"
LEGACY = SITE + "/bill_status/legacy/bs2016"
RC_PAGE = LEGACY + "/Roll_calls/billstatus_rcdetails.aspx?vs={n}&sy={y}&lb={b}"
BILLS_PAGE = LEGACY + "/results.aspx?txtsessionyear={y}"
BILL_PAGE = LEGACY + "/bill_status.aspx?lsr={lsr}&sy={y}&txtsessionyear={y}"
BILL_RCS = LEGACY + "/Roll_calls/Billstatus_billrollcalls.aspx?lsr={lsr}&sy={y}"
RSA_DISTRICTS = SITE + "/rsa/html/LXIII/662/662-5.htm"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "NH", "slug": "new-hampshire", "name": "New Hampshire", "body": "New Hampshire General Court", "capital": "Concord",
    # 24 Senate districts, numbered; 203 House districts, known by county and number (Belknap 6). The House and Senate
    # districts are drawn separately. 39 of the House districts are "floterial" districts laid over two or more others.
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 24, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 400,
              "district": "House district"},
    },
    "districts": 203,
    # The General Court elected Nov. 3, 2026 took office Dec. 2, 2026 (the first Wednesday of December after the
    # election); its first session year is 2027.
    "term": {"start": "2026-12-02", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "zooms": [
        ["Manchester", [-71.55, 42.93, -71.37, 43.08]],
        ["Nashua", [-71.57, 42.70, -71.40, 42.82]],
        ["Concord", [-71.66, 43.14, -71.45, 43.30]],
        ["Seacoast", [-71.05, 42.85, -70.70, 43.25]],
        ["Salem and Derry", [-71.40, 42.73, -71.15, 42.95]],
        ["Keene", [-72.45, 42.70, -71.90, 43.10]],
        ["Upper Valley", [-72.35, 43.50, -72.05, 43.80]],
        ["Lakes Region", [-71.70, 43.40, -71.10, 43.80]],
        ["North Country", [-71.85, 44.00, -70.95, 45.31]],
    ],
    "words": {"X": "Not voting", "E": "Excused", "A": "Presiding"},
    "credit": {"h": "New Hampshire House of Representatives", "s": "New Hampshire Senate"},          # under each official portrait
    "tally": [["X", "not voting"], ["E", "excused"], ["A", "presiding"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/bill_status/",
        "voter_lookup": "https://app.sos.nh.gov/viphome",
        "boundaries": SITE + "/redistricting/",
        "elections": "https://www.sos.nh.gov/elections",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='33'"},
    "about": {
        "sources": "Votes: the roll call records of the <a href=\"https://gc.nh.gov/\" rel=\"noopener\">New Hampshire General Court</a>, "
                   "which list each member’s vote, and the House and Senate dockets. Members and bills: the same website. District map: "
                   "the U.S. Census Bureau’s copy of the House and Senate districts; the floterial districts come from the law that "
                   "lists the House districts (RSA 662:5). Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "New Hampshire has 24 Senate districts and 203 House districts, known by county and number (Belknap 6). Most "
                     "House districts elect several representatives. 39 House districts are floterial districts: each is laid over "
                     "two or more smaller districts, so an address there has representatives from both. The map shows the smaller "
                     "districts; each one lists and is shaded by the representatives of the district and of any floterial district "
                     "over it. The House and Senate districts are drawn separately; use the House and Senate buttons above the map to "
                     "switch maps.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Not voting:</b> present but did not vote. <b>Excused:</b> recorded absent. "
                 "<b>Presiding:</b> the Speaker or the Senate President presiding, who does not vote. <b>Not in office:</b> the member "
                 "was not serving when the vote happened. <b>Ought to Pass (OTP), Ought to Pass with Amendment (OTPA):</b> motions to "
                 "pass the bill as reported by a committee. <b>Inexpedient to Legislate (ITL):</b> a motion to kill the bill. "
                 "<b>Table:</b> set the bill aside. <b>Interim study:</b> send the bill back to committee for study after the "
                 "session. <b>Concur:</b> agree with the other chamber’s changes. <b>Committee of Conference report:</b> the version "
                 "a committee of both chambers wrote to settle their differences. <b>Veto override:</b> needs a two-thirds vote in "
                 "each chamber.",
        "listed": "Every roll call in the House and Senate since January 2025 on a bill or resolution: passage motions, motions to kill, "
                  "table or study a bill, amendments, concurrence, conference reports and veto overrides. Not listed: votes taken by "
                  "voice or by division (a count without names), roll calls not tied to a bill (attendance and other procedure), and "
                  "committee votes.",
        "who": "Party is shown as the General Court lists it.",
    },
}

CODE = {"h": "House", "s": "Senate"}
SEATS = {"h": 400, "s": 24}
PARTY = {"Republican": "R", "Democrat": "D", "Democratic": "D", "Independent": "I", "Libertarian": "L", "R": "R", "D": "D",
         "I": "I", "L": "L"}
VOTE = {"Yea": "Y", "Nay": "N", "Not Voting": "X", "Excused": "E", "Presiding": "A",
        "Not Voting/Not Excused": "X", "Not Voting/Excused": "E"}
COUNTIES = ["Belknap", "Carroll", "Cheshire", "Coos", "Grafton", "Hillsborough", "Merrimack", "Rockingham", "Strafford", "Sullivan"]
PHOTO_SIZE = (208, 256)
RETRY_PHOTOS = 30          # representatives with no portrait posted, asked again per run (each costs a 12-second request)
DELAY = 12.0                          # seconds between requests (robots.txt: Crawl-delay 11)
BUDGET_MINUTES = 20                   # New Hampshire's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95
PROCESS_START = time.monotonic()
MAX_FAILURES = 4
PAGES_PER_RUN = 70                    # roll call pages read in one run (about 14 minutes)
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FIRST_YEAR = 2025
KEY_STEP = re.compile(r"^(Ought to pass|Concurrence|Conference report|Veto override|Adoption)\b")
AMEND = re.compile(r"^(Amendment|Floor amendment|Committee amendment)\b")
ROLLCALLS_VERSION = 1
BILLS_VERSION = 1


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def squeeze(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def ap(iso: str) -> str:
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def biennium_of(day: str) -> int:
    """The first year of the General Court a day belongs to: a General Court takes office the first Wednesday of December
    after its election, so '2026-12-02' belongs to 2027-2028."""
    y = int(day[:4])
    return y + 1 if y % 2 == 0 and day[5:7] == "12" else y if y % 2 else y - 1


def term_start(first: int) -> str:
    """The day the General Court of first-first+1 took office: the first Wednesday of December before (2025 -> 2024-12-04)."""
    d = dt.date(first - 1, 12, 1)
    return (d + dt.timedelta(days=(2 - d.weekday()) % 7)).isoformat()


def session_of(year: int) -> str:
    """New Hampshire numbers roll calls and bills by session year: 2025 -> '2025rs'."""
    return f"{year}rs"


def year_of(session: str) -> int:
    return int(session[:4])


def session_key(session: str) -> str:
    return session


KINDS = ["CACR", "HCR", "SCR", "HJR", "SJR", "HB", "SB", "HR", "SR", "HA", "SA"]


def parse_bill(text: str):
    """'HB 60', 'HB60', 'HB0060', 'SB 4', 'CACR 1', 'HCR 2', 'HR 6' -> 'HB60'. The General Court adds letters to some bill
    numbers ('SB20-FN': it has a fiscal note; -A appropriation, -L local cost); they are not part of the number."""
    m = re.fullmatch(r"\s*(" + "|".join(KINDS) + r")\s*0*(\d{1,4})(?:-[A-Z]+)*\s*", (text or "").upper())
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    """'HB60' -> 'HB 60', as the General Court writes it."""
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key or ""


SESSION_HINT = "a year like 2027 (New Hampshire numbers its bills and roll calls by year)"
BILL_EXAMPLES = "HB 60, SB 4, CACR 1, HCR 2, HR 6"


def highlight_session(value, added: dt.date) -> str | None:
    v = str(value or "").strip().lower()
    if not v:
        return session_of(added.year)
    m = re.fullmatch(r"(\d{4})(rs)?", v)
    return session_of(int(m.group(1))) if m else None


def vote_session(year: str) -> str | None:
    m = re.fullmatch(r"(\d{4})", str(year).strip())
    return session_of(int(m.group(1))) if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def house_key(county: str, district) -> str:
    """('Belknap', '06') -> 'Belknap 06', the Census Bureau's name and the map's key."""
    return f"{county.strip().title()} {int(str(district).strip()):02d}"


def senate_key(district) -> str:
    """'05' -> '5' (the map's key)."""
    return str(int(str(district).strip()))


def district_name(ch: str, key: str, floterial: bool = False) -> str:
    if ch == "s":
        return f"Senate District {int(key)}"
    county, n = key.rsplit(" ", 1)
    return f"{county} District {int(n)}" + (" (floterial)" if floterial else "")


def text_of(page: str) -> str:
    page = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", page)
    return squeeze(htmllib.unescape(re.sub(r"<[^>]+>", " ", page)))


def cell(s: str) -> str:
    return squeeze(htmllib.unescape(re.sub(r"<[^>]+>", " ", s)))


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(s)).strip("-")


# ---------------------------------------------------------------- requests

class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = -99.0
        self.failures = 0
        self.requests = 0
        self.dir = data / "states" / "nh"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (New Hampshire): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        """One page or file, 12 seconds after the last one (the General Court's robots.txt asks for 11)."""
        if self.failures >= MAX_FAILURES:
            raise FetchError("gc.nh.gov did not answer earlier in this run")
        wait = self.last + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            self.requests += 1
            out = fetch(url, timeout=180, tries=2, binary=binary)
            self.failures = 0
            return out
        except FetchError as e:
            if "HTTP 404" not in str(e):
                self.failures += 1
            raise
        finally:
            self.last = time.monotonic()

    def table(self, name: str) -> list[list[str]]:
        """One of the General Court's data tables (pipe-separated text)."""
        t = self.get(f"{DUMP}/{name}.txt")
        return [ln.lstrip("﻿").split("|") for ln in t.splitlines() if ln.strip()]

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60 or self.failures >= MAX_FAILURES


# ---------------------------------------------------------------- districts

def map_base() -> list[str]:
    """The House districts on the map (the Census Bureau draws only the districts that are not floterial)."""
    p = Path(__file__).resolve().parent.parent / "site" / "assets" / "maps" / "nh.json"
    try:
        return sorted(json.loads(p.read_text())["layers"]["h"])
    except (OSError, ValueError, KeyError):
        return []


def read_districts(run: Run, meta: dict) -> dict:
    """RSA 662:5 -> {'Belknap 08': {'towns': [...], 'floterial': True, 'over': ['Belknap 03', 'Belknap 04']}}. Read once a
    month; the House districts change only by law."""
    saved = meta.get("districts") or {}
    if saved and (meta.get("districts_read") or "") >= (run.today - dt.timedelta(days=30)).isoformat():
        return saved
    try:
        page = run.get(RSA_DISTRICTS)
    except FetchError as e:
        print(f"  RSA 662:5 could not be read ({e}); kept the saved districts", flush=True)
        return saved
    out = parse_districts(page, set(meta.get("base") or []))
    if out:
        meta["districts"], meta["districts_read"] = out, run.today.isoformat()
    return out or saved


def parse_districts(page: str, base: set) -> dict:
    """The law's tables: one per county ('I. Belknap County'), rows of [district, town, number of representatives]. Where
    a town is a city ward the ward number sometimes stands in the last column ('Laconia Ward' | '1'). base: the districts the
    Census Bureau draws (the others are floterial)."""
    out = {}
    for m in re.finditer(r"([IVX]+)\.\s*([A-Za-z]+)\s+County\s*(?:<br\s*/?>\s*)*<table>(.*?)</table>", page, re.S):
        county = m.group(2).title()
        cur = None
        for row in re.findall(r"<tr>(.*?)</tr>", m.group(3), re.S):
            cells = [cell(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            if len(cells) < 2:
                continue
            d = re.match(r"District No\.\s*(\d+)", cells[0])
            if d:
                cur = house_key(county, d.group(1))
                out[cur] = {"towns": []}
            if not cur:
                continue
            town = cells[1]
            if re.search(r"\bWard$", town) and len(cells) > 2 and cells[2].isdigit():
                town += " " + cells[2]
            town = re.sub(r"\s+\d+$", "", town) if not re.search(r"\bWard\s+\d+$", town) else town
            if town:
                out[cur]["towns"].append(town)
    for k, d in out.items():
        d["floterial"] = bool(base) and k not in base
    where = {}
    for k, d in out.items():
        if not d["floterial"]:
            for t in d["towns"]:
                where.setdefault(t, set()).add(k)
    for k, d in out.items():
        if d["floterial"]:
            over = set()
            for t in d["towns"]:
                over |= where.get(t, set()) or {b for tt, bs in where.items() if tt.startswith(t + " ") for b in bs}
            d["over"] = sorted(over)
    return out


# ---------------------------------------------------------------- roll calls

def parse_rc_page(page: str) -> dict | None:
    """A roll call page -> {date, motion, totals, rows: [[name, party, county, district, vote, link]]}; None when the page
    lists no members (past the last roll call)."""
    rows = []
    body = page[page.find("<tbody"):page.find("</tbody>")] if "<tbody" in page else ""
    for r in re.findall(r"<tr>(.*?)</tr>", body, re.S):
        cs = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)
        if len(cs) != 5:
            continue
        link = re.search(r"member=(\d+)|district(\d+)\.aspx", cs[0])
        rows.append([cell(c) for c in cs] + [(link.group(1) or "") if link else ""])
    if not rows:
        return None
    facts = {cell(k): cell(v) for k, v in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", page, re.S)}
    date = facts.get("Vote Date", "")
    try:
        iso = dt.datetime.strptime(date, "%m/%d/%Y").date().isoformat()
    except ValueError:
        iso = ""
    num = lambda k: int(re.sub(r"\D", "", facts.get(k, "")) or 0)
    return {"date": iso, "motion": facts.get("Question / Motion", ""), "Y": num("Yeas"), "N": num("Nays"),
            "present": num("Not Voting"), "absent": num("Absent"), "rows": rows}


def dump_rollcalls(run: Run) -> dict:
    """The current session year's roll calls from the General Court's data table: {(year, 'H', n): {...}}."""
    out = {}
    for r in run.table("RollCallSummary"):
        if len(r) < 13 or not r[2].isdigit():
            continue
        try:
            d = dt.datetime.strptime(r[3].split()[0], "%m/%d/%Y").date().isoformat()
        except ValueError:
            continue
        out[(int(r[0]), r[1], int(r[2]))] = {"date": d, "bill": parse_bill(r[4]) or "", "Y": int(r[5] or 0), "N": int(r[6] or 0),
                                              "motion": squeeze(r[11]), "title": squeeze(r[12] + " " + r[13])}
    return out


def update_rollcalls(run: Run, year: int, meta: dict, listed: dict) -> dict:
    """Read the roll calls of one session year not read yet. listed: the data table's roll calls for the current year
    (which numbers exist, and the bill each is on); for a past year, pages are read in turn until three in a row list no
    members."""
    path = run.dir / "rollcalls" / f"{year}.json"
    doc = read_json(path, {}) or {}
    if doc.get("version") != ROLLCALLS_VERSION:
        doc = {"version": ROLLCALLS_VERSION, "H": {}, "S": {}, "done": {}}
    pages = 0
    for b in ("H", "S"):
        have = doc[b]
        if listed:
            want = sorted(n for (y, bb, n) in listed if y == year and bb == b and str(n) not in have)
        elif doc["done"].get(b):
            want = []
        else:
            want = None
        n = max([int(k) for k in have] or [0])
        empty = 0
        while True:
            if want is not None:
                if not want:
                    break
                n = want.pop(0)
            else:
                n += 1
            if run.out_of_time() or pages >= PAGES_PER_RUN:
                run.problem(f"{year} {CODE['h' if b == 'H' else 's']} roll calls not all read today; the rest are read on the next run")
                break
            url = RC_PAGE.format(n=n, y=year, b=b)
            try:
                page = run.get(url)
                pages += 1
            except FetchError as e:
                run.problem(f"{year} {b} roll call {n} could not be read ({e})")
                if want is None:
                    empty += 1
                    if empty >= 3:
                        break
                continue
            rc = parse_rc_page(page)
            if rc is None:
                if want is None:
                    empty += 1
                    if empty >= 3:
                        if year < run.today.year:
                            doc["done"][b] = run.today.isoformat()
                        break
                continue
            empty = 0
            extra = listed.get((year, b, n)) if listed else None
            if extra:
                rc["bill"], rc["title"], rc["dump_motion"] = extra["bill"], extra["title"], extra["motion"]
            have[str(n)] = rc
        doc[b] = dict(sorted(have.items(), key=lambda kv: int(kv[0])))
    write_json(path, doc)
    print(f"New Hampshire {year}: {len(doc['H'])} House and {len(doc['S'])} Senate roll calls saved; {pages} pages read", flush=True)
    return doc


# ---------------------------------------------------------------- docket: which bill each roll call was on

DOCKET_RC = re.compile(r"\b(RC|DV)\s+(\d+)\s*Y?\s*-\s*(\d+)\s*N?\b")
DOCKET_DATE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
JOURNAL_PAGE = re.compile(r"\b[HS]J\s+(\d+)(?:\s+P\.\s*(\d+))?")


def docket_rollcalls(rows: list[list[str]]) -> dict:
    """Docket entries that record a roll call (RC) or a division (DV, a count printed without names): {(body, date, yeas,
    nays): [entry, ...]} with each entry's bill, its session year, the text and the result (MA motion adopted, MF failed,
    AA amendment adopted, AF amendment failed). The House docket sometimes records an electronic roll call as a division."""
    out = {}
    for r in rows:
        if len(r) < 6:
            continue
        text = squeeze(r[5])
        m = DOCKET_RC.search(text)
        if not m:
            continue
        d = DOCKET_DATE.search(text[m.end():]) or DOCKET_DATE.search(text)
        if not d:
            continue
        date = f"{d.group(3)}-{d.group(1)}-{d.group(2)}"
        res = re.search(r"\b(MA|MF|AA|AF)\b", text)
        jp = JOURNAL_PAGE.search(text)
        key = (r[4].strip().upper()[:1], date, int(m.group(2)), int(m.group(3)))
        out.setdefault(key, []).append({"bill": parse_bill(r[3]) or "", "year": int(r[0]) if r[0].isdigit() else 0,
                                        "text": text, "res": res.group(1) if res else "", "kind": m.group(1),
                                        "jp": (int(jp.group(1)), int(jp.group(2) or 0)) if jp else (0, 0)})
    for k in out:
        out[k].sort(key=lambda e: e["jp"])
    return out


def docket_question(text: str) -> str:
    """'Ought to Pass with Amendment 2025-0079h: MA RC 351-6 02/06/2025  HJ 4  P. 8' -> 'Ought to Pass with Amendment
    2025-0079h'; 'Ought to Pass with Amendment #2025-0144s, RC 15Y-8N, MA; OT3rdg; 01/30/2025;  SJ 4' -> the same."""
    t = re.split(r"[:,]?\s*\b(?:MA|MF|AA|AF)\b\s*(?:RC|DV)\b|,?\s*\b(?:RC|DV)\s+\d", text)[0]
    return expand(squeeze(t).rstrip(" :,;"))


# ---------------------------------------------------------------- bills

def parse_bill_list(page: str, year: int) -> dict:
    """The legacy search's list of a session year's bills -> {'HB60': {title, lsr, chapter, gstatus, hstatus, sstatus}}."""
    out = {}
    for art in re.findall(r'<article class="bill".*?</article>', page, re.S):
        h = re.search(r"<h3[^>]*>(.*?)</h3>", art, re.S)
        k = parse_bill(cell(h.group(1))) if h else None
        if not k:
            continue
        lsr = re.search(r"lsr=(\d+)", art)
        title = re.search(r"<strong>Title:</strong>(.*?)</p>", art, re.S)
        dd = {cell(a).rstrip(":"): cell(b) for a, b in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", art, re.S)}
        chap = re.search(r"Chaptered\s+Law:\s*(\d+)", cell(art))
        out[k] = {"title": cell(title.group(1)) if title else "", "lsr": lsr.group(1) if lsr else "", "number": cell(h.group(1)),
                  "url": BILL_PAGE.format(lsr=lsr.group(1), y=year) if lsr else "",
                  "chapter_no": str(int(chap.group(1))) if chap else "", "gstatus": dd.get("G-Status", ""),
                  "hstatus": dd.get("House Status", ""), "sstatus": dd.get("Senate Status", ""), "year": year}
    return out


def update_bills(run: Run, year: int, meta: dict, wanted: set) -> dict:
    """A session year's bills, read once a day while the year's session lasts and once after."""
    path = run.dir / "bills" / f"{session_of(year)}.json"
    doc = read_json(path, {}) or {}
    bills = doc.get("bills", {}) if doc.get("version") == BILLS_VERSION else {}
    read = (meta.get("bills_read") or {}).get(str(year), "")
    stale = not read or (year >= run.today.year - 1 and read < run.today.isoformat()) or any(k not in bills for k in wanted)
    if stale and not run.out_of_time():
        try:
            page = run.get(BILLS_PAGE.format(y=year))
            got = parse_bill_list(page, year)
            if got:
                bills = {k: (bills.get(k, {}) | v) for k, v in got.items()}
                meta.setdefault("bills_read", {})[str(year)] = run.today.isoformat()
        except FetchError as e:
            print(f"  the {year} bill list could not be read ({e}); kept the saved one", flush=True)
    for k, b in bills.items():
        b.update(bill_status(b))
    write_json(path, {"version": BILLS_VERSION, "bills": dict(sorted(bills.items()))}, pretty=True)
    return bills


def bill_status(b: dict) -> dict:
    g, hs, ss = (b.get("gstatus") or "").upper(), (b.get("hstatus") or ""), (b.get("sstatus") or "")
    year = b.get("year") or ""
    if b.get("chapter_no"):
        how = " (became law without the governor’s signature)" if "WITHOUT SIGNATURE" in g else \
            " (passed over the governor’s veto)" if "OVERRIDDEN" in g else ""
        return {"status": f"Became law: Chapter {b['chapter_no']}, Laws of {year}{how}", "chapter": f"Chapter {b['chapter_no']} ({year})",
                "passed": True, "over": True}
    if "VETOED" in g:
        return {"status": "Vetoed by the governor", "chapter": "", "passed": True, "over": True}
    if "POCKET" in g:
        return {"status": "Pocket veto", "chapter": "", "passed": True, "over": True}
    if g == "PASSED":
        return {"status": "Passed both chambers", "chapter": "", "passed": True, "over": False}
    last = [x for x in ((CODE["h"], hs), (CODE["s"], ss)) if x[1]]
    dead = any(re.search(r"INEXPEDIENT|DIED|KILLED|INDEFINITELY POSTPONED|LAID ON TABLE|INTERIM STUDY", x[1], re.I) for x in last)
    words = "; ".join(f"{c}: {x[1].capitalize()}" for c, x in [(c, (c, s)) for c, s in last])
    return {"status": words if words else "", "chapter": "", "passed": False, "over": dead}


# ---------------------------------------------------------------- what each roll call was

ABBR = [(r"\bOTPA\b", "Ought to Pass with Amendment"), (r"\bOTP\b", "Ought to Pass"), (r"\bITL\b", "Inexpedient to Legislate"),
        (r"\bCofC\b", "Committee of Conference"), (r"\bw/\s*", "with "), (r"\bFLAM\b", "Floor Amendment")]


def expand(motion: str) -> str:
    t = squeeze(motion)
    for a, b in ABBR:
        t = re.sub(a, b, t)
    return t


def step(q: str) -> str:
    t = fold(q)
    if re.search(r"veto", t):
        return "Veto override"
    if re.search(r"committee of conference|conference committee|cofc", t):
        return "Conference report"
    if re.search(r"\bnon-?concur", t):
        return "Nonconcurrence"
    if re.search(r"\bconcur", t):
        return "Concurrence"
    if re.search(r"remove from (the )?table", t):
        return "Remove from the table"
    if re.search(r"\btable\b", t):
        return "Lay on the table"
    if re.search(r"interim study", t):
        return "Interim study"
    if re.search(r"indefinitely postpone", t):
        return "Indefinitely postpone"
    if re.search(r"reconsider", t):
        return "Reconsideration"
    if re.search(r"inexpedient", t):
        return "Inexpedient to Legislate"
    if re.search(r"floor amendment|flam\b", t):
        return "Floor amendment"
    if re.search(r"committee amendment", t):
        return "Committee amendment"
    if re.search(r"ought to pass", t):
        return "Ought to pass"
    if re.search(r"\bamend", t):
        return "Amendment"
    if re.search(r"suspen", t) and re.search(r"rule", t):
        return "Suspend the rules"
    if re.search(r"special order", t):
        return "Special order"
    if re.search(r"ruling of the chair", t):
        return "Ruling of the chair"
    if re.search(r"\badopt\b|\bpass\b|third reading", t):
        return "Adoption"
    return ""


RESULTS = {"Veto override": ("Overridden", "Sustained"), "Ought to pass": ("Passed", "Failed")}


def result_of(act: str, adopted: bool) -> str:
    yes, no = RESULTS.get(act, ("Adopted", "Rejected"))
    return yes if adopted else no


# ---------------------------------------------------------------- members

def member_rows(rcs_by_year: dict) -> dict:
    """Everyone named on a roll call: {(ch, name, district): {...}} with the first and last dates and the page's party."""
    out = {}
    for year, doc in sorted(rcs_by_year.items()):
        for b in ("H", "S"):
            ch = b.lower()
            for n, rc in sorted(doc[b].items(), key=lambda kv: int(kv[0])):
                for name, party, county, dist, vote, link in rc["rows"]:
                    d = house_key(county, dist) if ch == "h" else senate_key(dist)
                    k = (ch, name, d)
                    e = out.setdefault(k, {"ch": ch, "name": name, "d": d, "county": county, "party": party, "link": link,
                                           "first": rc["date"], "last": rc["date"]})
                    e["first"], e["last"] = min(e["first"], rc["date"]), max(e["last"], rc["date"])
                    e["party"], e["link"] = party or e["party"], link or e["link"]
    return out


def flip(name: str) -> tuple[str, str]:
    """'Aldrich, Glen' -> ('Glen', 'Aldrich')."""
    last, _, first = name.partition(",")
    return squeeze(first), squeeze(last)


def same_first(a: str, b: str) -> bool:
    """'Pete' and 'Peter', 'J. Robert' and 'Robert', 'R.' and 'Rick' can be one person; 'Christine' and 'Lucius' cannot."""
    x, y = (re.findall(r"\w+", fold(n)) for n in (a, b))
    if not x or not y:
        return False
    return any(p.startswith(q) or q.startswith(p) for p in x for q in y if min(len(p), len(q)) > 2) or \
        (1 in (len(x[0]), len(y[0])) and x[0][0] == y[0][0])


def update_members(run: Run, rcs_by_year: dict, meta: dict) -> dict:
    """The members: everyone named on a roll call (their district, party and the dates they were named), and everyone on
    the General Court's current lists (email, phone, committees), including members not on a roll call yet. A member is
    one name in one district of one chamber (members do not change district during a term). Ids stay the same from run to
    run: 'h-glen-aldrich', and 'h-john-smith-2' for a second member of the same name."""
    path = run.dir / "members.json"
    saved = {m["id"]: m for m in (read_json(path, {}) or {}).get("members", [])}
    known = dict(meta.get("member_ids") or {})          # 'h|Aldrich, Glen|Belknap 06' -> id, kept across runs
    now_rows, details = [], {}
    try:
        now_rows = run.table("legislators")
        raw = run.get(f"{SITE}/downloads/members.txt", binary=True)
        text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
        for r in csv.DictReader(io.StringIO(text), delimiter="\t"):
            ch = (r.get("LegislativeBody") or "").strip().lower()
            if ch in ("h", "s"):
                details[(ch, fold(r.get("LastName")), fold(r.get("FirstName")))] = r
    except (FetchError, UnicodeError) as e:
        run.problem(f"the member lists could not be read ({e}); kept the saved members")
        meta["lists_failed"] = run.today.isoformat()
    current = {}
    for r in now_rows:
        if len(r) < 9 or r[4] not in ("H", "S"):
            continue
        ch = r[4].lower()
        county = COUNTIES[int(r[6]) - 1] if r[6].isdigit() and 1 <= int(r[6]) <= 10 else ""
        if ch == "h" and (not county or not r[7].strip().isdigit()) or ch == "s" and not r[7].strip().isdigit():
            continue
        d = house_key(county, r[7]) if ch == "h" else senate_key(r[7])
        current[(ch, f"{squeeze(r[1])}, {squeeze(r[2])}", d)] = {"party": r[8].strip(), "county": county}
    for ch in "hs":
        if any(k[0] == ch for k in current):
            roster_check.listed(run, ch, [(d, name) for c, name, d in current if c == ch])
    used_ids = set(known.values())

    def id_for(key) -> str:
        if f"{key[0]}|{key[1]}|{key[2]}" in known:
            return known[f"{key[0]}|{key[1]}|{key[2]}"]
        first, last = flip(key[1])
        base = f"{key[0]}-{slug(first + ' ' + last)}"
        mid, k = base, 2
        while mid in used_ids:
            mid, k = f"{base}-{k}", k + 1
        used_ids.add(mid)
        known[f"{key[0]}|{key[1]}|{key[2]}"] = mid
        return mid

    rows = member_rows(rcs_by_year)
    # Each current member's roll call name: the same name, or else the only member of that district with the same last name
    # and a first name that agrees (in December 2026 Christine Parshall followed Lucius Parshall in Cheshire 8).
    by_name = {(k[0], fold(k[1]), k[2]): k for k in rows}
    by_last = {}
    for k in rows:
        by_last.setdefault((k[0], k[2], fold(flip(k[1])[1])), []).append(k)
    on_list, matched = set(), {}
    for ck in current:
        k = by_name.get((ck[0], fold(ck[1]), ck[2]))
        if not k:
            same = [rk for rk in by_last.get((ck[0], ck[2], fold(flip(ck[1])[1])), [])
                    if rk not in on_list and same_first(flip(rk[1])[0], flip(ck[1])[0])]
            k = same[0] if len(same) == 1 and (ck[0], fold(same[0][1]), ck[2]) not in {(c[0], fold(c[1]), c[2]) for c in current} else None
        if k:
            on_list.add(k)
            matched[ck] = k
    members = {}
    # Every member serving is listed on every roll call, so a member on the chamber's first roll call of the term served
    # from the start of the term; anyone else from the first roll call that lists them.
    opening = {}
    for e in rows.values():
        k = (e["ch"], biennium_of(e["first"]))
        opening[k] = min(opening.get(k, "9999"), e["first"])
    for key, e in sorted(rows.items(), key=lambda kv: (kv[1]["first"], kv[0])):
        ch, name, d = key
        first, last = flip(name)
        mid = id_for(key)
        now = key in on_list
        start = term_start(biennium_of(e["first"])) if e["first"] == opening.get((ch, biennium_of(e["first"]))) else e["first"]
        members[mid] = {"id": mid, "ch": ch, "name": f"{first} {last}", "last": last, "first": first,
                        "party": PARTY.get(e["party"], e["party"][:1]), "county": e["county"], "d": d, "link": e["link"],
                        "current": now, "terms": [{"d": d, "from": start, "to": None if now else e["last"]}],
                        "since": start, "since_exact": False}          # a roll call date, not the day the member took office
    # Current members not on a roll call yet (a new term, or a member elected to fill a seat).
    for key, c in sorted(current.items()):
        if key in matched:
            continue
        mid = id_for(key)
        ch, name, d = key
        first, last = flip(name)
        start = (saved.get(mid) or {}).get("since") or (run.today.isoformat() if run.today.isoformat() > CONFIG["term"]["start"]
                                                       else CONFIG["term"]["start"])
        members[mid] = {"id": mid, "ch": ch, "name": f"{first} {last}", "last": last, "first": first,
                        "party": PARTY.get(c["party"], c["party"][:1]), "county": c["county"], "d": d, "link": "",
                        "current": True, "terms": [{"d": d, "from": start, "to": None}], "since": start, "since_exact": False}
    if not now_rows:          # the lists could not be read: keep who was current last time
        for m in members.values():
            if (saved.get(m["id"]) or {}).get("current"):
                m["current"] = True
                m["terms"][-1]["to"] = None
    for m in members.values():
        if m["ch"] == "h" and m["link"]:
            m["url"] = f"{SITE}/house/members/member.aspx?member={m['link']}"
        elif m["ch"] == "s":
            m["url"] = f"{SITE}/senate/members/webpages/district{int(m['d']):02d}.aspx"
        else:
            m["url"] = f"{SITE}/house/members/"
        old = saved.get(m["id"]) or {}
        for k in ("photo_src", "photo_saved", "photo_missing"):
            if old.get(k):
                m[k] = old[k]
        det = details.get((m["ch"], fold(m["last"]), fold(m["first"])))
        if det and m["current"]:
            email = squeeze(det.get("WorkEmail"))
            m["email"] = email if re.fullmatch(r"[\w.'-]+@gc\.nh\.gov", email, re.I) else ""
            phone = squeeze(det.get("Phone"))
            m["phone"] = phone if re.fullmatch(r"\(\d{3}\) \d{3}-\d{4}", phone) else ""
            m["committees"] = [squeeze(det.get(f"Committee{i}")) for i in range(1, 6) if squeeze(det.get(f"Committee{i}"))]
        elif old and m["current"]:
            for k in ("email", "phone", "committees"):
                if old.get(k):
                    m[k] = old[k]
        m["first_seen"] = old.get("first_seen") or run.today.isoformat()
        if not m["current"]:
            m["left"] = m["terms"][-1]["to"] or ""
    meta["member_ids"] = meta["member_keys"] = dict(sorted(known.items()))
    new = sorted(m["name"] for m in members.values() if m["current"] and not any(k for k in rows if known.get(f"{k[0]}|{k[1]}|{k[2]}") == m["id"]))
    if now_rows:
        meta["not_yet_named"] = len(new)
    if new:
        print(f"  on the current lists but on no roll call yet: {', '.join(new[:12])}{' …' if len(new) > 12 else ''}", flush=True)
    return members


def save_members(run: Run, members: dict) -> None:
    out = []
    for m in sorted(members.values(), key=lambda m: m["id"]):
        out.append({k: v for k, v in m.items() if not k.startswith("_")})
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(), "members": out}, pretty=True)


# ---------------------------------------------------------------- votes

def bill_rollcalls(run: Run, key: str, year: int, bills_by: dict, meta: dict) -> set | None:
    """The roll calls a bill's own page lists: {'2025S1', '2025H35'} (year, chamber, number); None when it cannot be read.
    Saved, since a past year's list does not change."""
    saved = meta.setdefault("bill_rcs", {})
    k = f"{year}:{key}"
    if k in saved:
        return set(saved[k])
    lsr = (bills_by.get(year, {}).get(key) or {}).get("lsr")
    if not lsr or run.out_of_time():
        return None
    try:
        page = run.get(BILL_RCS.format(lsr=lsr, y=year))
    except FetchError:
        return None
    got = {f"{y}{b}{n}" for n, y, b in re.findall(r"rcdetails\.aspx\?vs=(\d+)&(?:amp;)?sy=(\d+)&(?:amp;)?lb=([HS])", page, re.I)}
    if year < run.today.year:
        saved[k] = sorted(got)
    return got


def tie_bills(run: Run, year: int, doc: dict, docket: dict, bills_by: dict, meta: dict) -> dict:
    """Which bill each roll call was on, and the docket entry that records it: {('H', '12'): entry}. An entry is
    {'bill', 'year', 'text', 'res'}; 'ambiguous' when the docket lists several bills that cannot be told apart. A roll call
    the docket does not record (the House rules, for example) is not in the result.

    The current year's data table names each roll call's bill. Before that, a roll call is found in the docket by its day
    and tally. Where several roll calls on one day have the same tally, the House docket's journal page numbers give the
    order; if the bills still cannot be told apart, each bill's own list of roll calls settles it."""
    out = {}
    for b in ("H", "S"):
        groups = {}
        for n, rc in doc[b].items():
            groups.setdefault((rc["date"], rc["Y"], rc["N"]), []).append(n)
        for (date, y, nn), ns in groups.items():
            ns.sort(key=int)
            cands = [e for e in docket.get((b, date, y, nn), []) if e.get("kind", "RC") == "RC"]
            named = {n: doc[b][n].get("bill") for n in ns if doc[b][n].get("bill")}
            if named:
                pool = list(cands)
                for n in ns:
                    bill = named.get(n)
                    if not bill:
                        continue
                    hit = next((e for e in pool if e["bill"] == bill), None)
                    if hit:
                        pool.remove(hit)
                    out[(b, n)] = hit or {"bill": bill, "year": year, "text": "", "res": ""}
                continue
            if not cands:
                continue
            bills = {e["bill"] for e in cands}
            if len(ns) == 1 and len(cands) == 1:
                out[(b, ns[0])] = cands[0]
                continue
            pages = [e["jp"] for e in cands]
            if len(cands) == len(ns) and (len(bills) == 1 or (all(pg[1] for pg in pages) and len(set(pages)) == len(pages))):
                for n, e in zip(ns, cands):          # journal page order is roll call order
                    out[(b, n)] = e
                continue
            # Ask each bill's own list of roll calls.
            lists = {}
            for bill in sorted(bills):
                ey = next(e["year"] for e in cands if e["bill"] == bill)
                lists[bill] = bill_rollcalls(run, bill, ey, bills_by, meta)
            if any(v is None for v in lists.values()):
                for n in ns:
                    out[(b, n)] = "unknown"          # a bill's list could not be read: tried again next run
                continue
            for n in ns:
                on = [bill for bill, got in lists.items() if f"{year}{b}{n}" in got]
                if len(on) != 1:
                    out[(b, n)] = "ambiguous" if len(ns) > 1 or on else out.get((b, n), "ambiguous")
                    continue
                mine = [e for e in cands if e["bill"] == on[0]]
                k = [m for m in ns if [bb for bb, got in lists.items() if f"{year}{b}{m}" in got] == on].index(n)
                out[(b, n)] = mine[min(k, len(mine) - 1)]
        # A roll call the docket records only as a division with the same day and tally: taken when there is exactly one
        # such entry and its journal page falls between those of the roll calls just before and after it.
        tied = {n: e["jp"] for (bb, n), e in out.items() if bb == b and isinstance(e, dict) and e.get("jp")}
        order = sorted(doc[b], key=int)
        for i, n in enumerate(order):
            if (b, n) in out:
                continue
            rc = doc[b][n]
            dv = [e for e in docket.get((b, rc["date"], rc["Y"], rc["N"]), []) if e.get("kind") == "DV"]
            if len(dv) != 1 or not dv[0]["jp"][0]:
                continue
            before = next((tied[m] for m in reversed(order[:i]) if m in tied and doc[b][m]["date"] == rc["date"]), None)
            after = next((tied[m] for m in order[i + 1:] if m in tied and doc[b][m]["date"] == rc["date"]), None)
            if (before or after) and (before is None or before <= dv[0]["jp"]) and (after is None or dv[0]["jp"] <= after):
                out[(b, n)] = dv[0]
    return out


def update_votes(run: Run, year: int, doc: dict, ties: dict, bills_by: dict, members: dict, meta: dict) -> None:
    session = session_of(year)
    vdir = run.dir / "votes" / session
    vdir.mkdir(parents=True, exist_ok=True)
    held = {k: h for k, h in (meta.get("held") or {}).items() if h.get("session") != session}
    keys = meta.get("member_keys") or {}
    written = set()
    for b in ("H", "S"):
        ch = b.lower()
        for n, rc in sorted(doc[b].items(), key=lambda kv: int(kv[0])):
            vid = f"{session}-{ch}-{n}"
            src = RC_PAGE.format(n=n, y=year, b=b)
            label = f"{CODE[ch]} roll call {n}, {ap(rc['date'])}"
            pos, d, why = {}, {}, ""
            for name, party, county, dist, vote, link in rc["rows"]:
                dk = house_key(county, dist) if ch == "h" else senate_key(dist)
                mid = keys.get(f"{ch}|{name}|{dk}")
                code = VOTE.get(vote)
                if not mid:
                    why = f"the roll call lists {name}, who could not be matched to one member"
                    break
                if not code:
                    why = (f"the roll call shows {vote!r} for {name}, which is not one of its vote codes" if vote else
                           f"the roll call shows no vote for {name} (the cell is blank)")
                    break
                if mid in pos:
                    why = f"{name} is listed twice"
                    break
                pos[mid], d[mid] = code, dk
            if not why:
                y, nn = sum(c == "Y" for c in pos.values()), sum(c == "N" for c in pos.values())
                if (y, nn) != (rc["Y"], rc["N"]):
                    why = f"the members' votes add up to {y}-{nn}, but the page prints {rc['Y']}-{rc['N']}"
                elif len(pos) > SEATS[ch]:
                    why = f"the roll call lists {len(pos)} members, more than the {SEATS[ch]} seats"
            tie = ties.get((b, n))
            p = vdir / f"{vid}.json"
            if not why and tie == "unknown":
                if p.exists():          # keep the vote as saved until the bills' lists can be read
                    written.add(vid)
                    continue
                why = "the docket lists more than one bill with this day and tally; the bills’ own roll call lists are read on the next run"
            if not why and tie == "ambiguous":
                why = "the docket lists more than one bill with this day and tally, and the bills’ own lists do not settle which"
            if why:
                held[vid] = {"session": session, "ch": ch, "seq": int(n), "url": src, "why": why, "label": label}
                if p.exists():
                    p.unlink()
                continue
            tie = tie or {}
            bill, text, res_code = tie.get("bill", ""), docket_question(tie.get("text", "")), tie.get("res", "")
            bill_year = tie.get("year") or year
            motion = expand(rc.get("dump_motion") or rc["motion"])
            q = text or motion
            act = step(q) or step(motion)
            if res_code:
                adopted = res_code in ("MA", "AA")
            elif act == "Veto override":
                adopted = rc["Y"] * 3 >= (rc["Y"] + rc["N"]) * 2
            else:
                adopted = rc["Y"] > rc["N"]
            notes = []
            if act == "Veto override":
                need = -(-(rc["Y"] + rc["N"]) * 2 // 3)
                notes.append(f"Overriding a veto needs two-thirds of the members voting: {need} of {rc['Y'] + rc['N']}.")
            pres = [mid for mid, c in pos.items() if c == "A"]
            if pres:
                notes.append(f"{members[pres[0]]['name']} presided and did not vote.")
            v = {"id": vid, "ch": ch, "session": session, "seq": int(n), "date": rc["date"], "time": "", "bill": bill, "bills": [],
                 "q": q, "act": act, "res": result_of(act, adopted),
                 "tot": {"Y": rc["Y"], "N": rc["N"], "X": sum(c == "X" for c in pos.values()), "E": sum(c == "E" for c in pos.values()),
                         "A": sum(c == "A" for c in pos.values())},
                 "src": src, "pos": pos, "d": d, "note": " ".join(notes)}
            if bill and bill_year != year:
                v["bill_session"] = session_of(bill_year)
            if bill and bill not in bills_by.get(bill_year, {}) and rc.get("title"):
                v["title"] = rc["title"]
            old = read_json(p, None)
            if old != v:
                write_json(p, v)
                if old is None:
                    run.changed.append(vid)
            written.add(vid)
    meta["held"] = held
    print(f"New Hampshire {year}: {len(written)} roll calls saved, {sum(1 for h in held.values() if h['session'] == session)} held back",
          flush=True)


# ---------------------------------------------------------------- the run

def update_photos(run: Run, members: dict) -> None:
    """Each current member's official portrait: the one on their House page (/house/images/memberpics/{member}.jpg) or on
    the Senate roster (/senate/images/senators/{district}.jpg). Saved again when its address changes; a member with no
    portrait yet is tried again after a month, at most RETRY_PHOTOS of them per run (oldest first)."""
    month = (run.today - dt.timedelta(days=30)).isoformat()
    retries = 0
    roster = None          # the Senate roster's name for each district's portrait, read only when a senator needs one
    for m in sorted(members.values(), key=lambda m: (m.get("photo_missing") or "", m["id"])):
        if not m.get("current") or run.out_of_time():
            continue
        if m["ch"] == "h":
            if not m.get("link"):
                continue
            src = f"{SITE}/house/images/memberpics/{m['link']}.jpg"
        else:
            src = f"{SITE}/senate/images/senators/{int(m['d']):02d}.jpg"
        m["photo_src"] = src
        have = (run.dir / "photos" / f"{m['id']}.jpg").exists()
        if have and m.get("photo_saved") == src:
            continue
        if not have and (m.get("photo_missing") or "") > month:
            continue
        if m["ch"] == "s":
            # Senate portraits are filed by district: use one only when the roster names this senator for it.
            if roster is None:
                try:
                    page = run.get(f"{SITE}/senate/members/senate_roster.aspx")
                    roster = {str(int(d)): n for n, d in re.findall(r"<img alt=\"Senator ([^\"]+)\" src='/senate/images/senators/(\d+)\.jpg'", page)}
                except FetchError as e:
                    print(f"  the Senate roster could not be read ({e}); senators' portraits tried again on the next run", flush=True)
                    roster = {}
            if fold(m["last"]) not in fold(roster.get(m["d"], "")):
                continue
        if not have and m.get("photo_missing"):
            if retries >= RETRY_PHOTOS:
                continue
            retries += 1
        got = save_photo(run, m, src)
        if got:
            m["photo_saved"] = src
            m.pop("photo_missing", None)
        elif got is None:
            m["photo_missing"] = run.today.isoformat()


def save_photo(run: Run, m: dict, url: str):
    """The official portrait, cropped to the page's size. True if saved, None if the General Court has none, False if it
    could not be read (tried again on the next run)."""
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
    except FetchError as e:
        if "HTTP 404" in str(e):
            return None
        print(f"  photo for {m['name']} could not be read ({e})", flush=True)
        return False
    except Exception as e:      # a missing portrait never stops the update
        print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
        return False


def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = {}
    try:
        listed = {}
        try:
            listed = dump_rollcalls(run)
        except FetchError as e:
            run.problem(f"the roll call table could not be read ({e})")
        dump_years = {k[0] for k in listed}
        years = list(range(FIRST_YEAR, today.year + 1))
        if getattr(args, "sessions", None):
            years = sorted({int(s[:4]) for s in args.sessions})
        rcs = {}
        for y in range(FIRST_YEAR, today.year + 1):          # members come from every year's roll calls, read today or before
            if y in years:
                rcs[y] = update_rollcalls(run, y, meta, {k: v for k, v in listed.items() if k[0] == y} if y in dump_years else {})
            else:
                rcs[y] = read_json(run.dir / "rollcalls" / f"{y}.json", {}) or {"H": {}, "S": {}}
        members = update_members(run, rcs, meta)
        meta["base"] = map_base() or sorted(meta.get("base") or [])
        districts = read_districts(run, meta)
        try:
            docket = docket_rollcalls(run.table("Docket"))
        except FetchError as e:
            run.problem(f"the docket could not be read ({e}); kept the saved votes")
            raise          # without it, saved votes would lose their bills
        bills_by = {}
        for y in years:
            wanted = {rc.get("bill") for b in ("H", "S") for rc in rcs[y][b].values() if rc.get("bill")}
            bills_by[y] = update_bills(run, y, meta, wanted)
        for y in years:
            update_votes(run, y, rcs[y], tie_bills(run, y, rcs[y], docket, bills_by, meta), bills_by, members, meta)
        meta["districts"] = districts
        if not args.skip_photos:
            update_photos(run, members)
    except FetchError as e:
        run.problem(f"the General Court's website could not be read ({e}); kept the saved votes")
    finally:
        if members:
            save_members(run, members)
        finish(run, meta, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"New Hampshire members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{sum(1 for m in members.values() if not m.get('current'))} former; {run.requests} requests", flush=True)
    return run


def public_config(meta: dict) -> dict:
    dist = meta.get("districts") or {}
    over = {k: d["over"] for k, d in dist.items() if d.get("floterial") and d.get("over")}
    out = {"dnames": meta.get("dnames", {}), "over": over, "officeLabel": "Phone listed by the General Court",
           "memberLink": {"h": "House page", "s": "Senate page"}}
    day = (meta.get("last_checked") or "")[:10]
    if day and day < "2027-07-01":
        if (meta.get("not_yet_named") or 0) < 40:          # the lists have not changed to the new members yet
            out["notice"] = ("New Hampshire’s General Court elected Nov. 3, 2026 took office Dec. 2, 2026. The General Court’s member "
                             "lists still show the members of 2025–2026, so this page does too until those lists change.")
        else:
            out["notice"] = ("New Hampshire’s General Court elected Nov. 3, 2026 took office Dec. 2, 2026. Votes before then show the "
                             "members who cast them; lawmakers who have since left are listed as former members.")
    return out


def finish(run: Run, meta: dict, members: dict) -> None:
    dist = meta.get("districts") or {}
    names = {}
    for m in members.values():
        for t in m.get("terms") or []:
            names[f"{m['ch']}{t['d']}"] = district_name(m["ch"], t["d"], bool((dist.get(t["d"]) or {}).get("floterial")) if m["ch"] == "h" else False)
    for k, d in dist.items():
        names.setdefault(f"h{k}", district_name("h", k, bool(d.get("floterial"))))
    meta["dnames"] = dict(sorted(names.items()))
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
