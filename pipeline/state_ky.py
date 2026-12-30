"""Kentucky General Assembly connector for the state legislatures pages.

Official sources, all from the Legislative Research Commission. No key is needed, and the site's rules (robots.txt and the
disclaimer page) do not restrict automated reading of these pages; this reader waits 3 seconds between requests.

  apps.legislature.ky.gov/record/26rs/hb1/vote_history.pdf: every floor roll call on a bill, one to a page, with its
      number, date, time, question, totals and the name of every member under each heading.
  apps.legislature.ky.gov/record/26rs/hb1.html: the bill's page: title, official summary, index headings, and a dated list
      of actions that repeats the totals of every passage vote. Each passage vote is compared with it.
  apps.legislature.ky.gov/record/26rs/{passed_one_house, passed_both_houses, vetoed, law ...}.html and the pages of each
      chamber's daily proceedings: which bills moved, so only those pages are read again.
  apps.legislature.ky.gov/record/26rs/senate_votes/item_vote_mod.pdf: senators who asked afterward to be recorded another
      way. The roll call itself does not change; the page says so under the vote.
  legislature.ky.gov/Legislators/{house-of-representatives, senate}: the members with party, district and counties, and one
      page each with office, telephone, email, leadership post and official portrait.

Bills are numbered anew each year, and a special session has its own numbers ("26ss"). Terms begin on Jan. 1 after the
election (Kentucky Constitution, Section 30): two years in the House, four in the Senate, half of it every two years.

The House and Senate Journals are the official record, but the site says they are not available online.

A vote is published when every name printed matches exactly one member serving that day, no one is listed twice, the names
add up to the printed totals, and the bill's page does not contradict it. Anything that does not check out is held back,
tried again on later runs and listed on the page.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html as htmllib
import io
import logging
import re
import time
import unicodedata

from common import FetchError, fetch, read_json, write_json
import roster_check

RECORD = "https://apps.legislature.ky.gov/record"
SITE = "https://legislature.ky.gov"
LISTS = {"h": SITE + "/Legislators/house-of-representatives", "s": SITE + "/Legislators/senate"}
PROFILE = SITE + "/Legislators/Pages/Legislator-Profile.aspx?DistrictNumber={n}"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "KY", "slug": "kentucky", "name": "Kentucky", "body": "Kentucky General Assembly", "capital": "Frankfort",
    # 38 Senate districts and 100 House districts, drawn separately. One member each.
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 38, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 100,
              "district": "House district"},
    },
    "districts": 138,
    # Members elected Nov. 3, 2026 take office Jan. 1, 2027 (public_config below says so on the page); the 2027 regular
    # session opens Jan. 5.
    "term": {"start": "2025-01-01", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "zooms": [
        ["Louisville", [-85.95, 38.00, -85.40, 38.38]],
        ["Lexington", [-84.70, 37.85, -84.25, 38.20]],
        ["Northern Kentucky", [-84.85, 38.78, -84.23, 39.15]],
        ["Bowling Green", [-86.65, 36.82, -86.15, 37.15]],
        ["Owensboro", [-87.35, 37.62, -86.90, 37.90]],
        ["Elizabethtown", [-86.10, 37.55, -85.65, 37.90]],
        ["Paducah", [-88.85, 36.92, -88.35, 37.18]],
        ["Richmond and Berea", [-84.50, 37.50, -84.05, 37.85]],
    ],
    "words": {"X": "Not voting", "A": "Abstained", "E": "Answered “pass”"},
    "credit": {"h": "Kentucky Legislative Research Commission", "s": "Kentucky Legislative Research Commission"},
    "tally": [["X", "not voting"], ["A", "abstained"], ["E", "answered “pass”"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/Legislation/Pages/default.aspx",
        "voter_lookup": "https://elect.ky.gov/Resources/Pages/Registration.aspx",
        "boundaries": SITE + "/Public%20Services/GIS/Pages/Redistricting-Information.aspx",
        "elections": "https://elect.ky.gov/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='21'"},
    "about": {
        "sources": "Votes: the vote history the <a href=\"https://legislature.ky.gov/\" rel=\"noopener\">Kentucky General Assembly</a> "
                   "publishes for each bill, which names every member on every roll call, compared with the actions on the bill’s "
                   "page. (The House and Senate Journals, the official record, are not available online.) Bills: the Legislative Record’s titles, summaries and index headings. Members and portraits: the General "
                   "Assembly’s website. District map: the U.S. Census Bureau’s copy of the House and Senate districts. Address "
                   "lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Kentucky has 100 House districts and 38 Senate districts, one member each, drawn separately. Representatives "
                     "serve two years; senators serve four, and half of them are elected every two years. Use the House and Senate "
                     "buttons above the map to switch maps.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Not voting:</b> absent or did not vote (the record lists them together). "
                 "<b>Abstained:</b> chose not to vote yes or no (House). <b>Answered “pass”:</b> a senator who answered “pass” when "
                 "called, which counts neither for nor against. <b>Not in office:</b> the member was not serving when the vote "
                 "happened. <b>Final passage:</b> the vote on a bill after a chamber agreed to the other chamber’s changes or to a "
                 "conference report. <b>Consent:</b> a list of bills with no known opposition, each with its own roll call. "
                 "<b>Veto override:</b> passing a bill over the governor’s veto, which takes a majority of all members elected: 51 "
                 "representatives and 20 senators.",
        "listed": "Every floor roll call the General Assembly publishes for bills and resolutions since the 2025 session. Not listed: "
                  "voice votes, the Senate’s confirmations of appointments, roll calls not tied to a bill (such as attendance), and "
                  "committee votes.",
        "who": "Party is shown as the General Assembly lists it.",
    },
}

CODE = {"h": "House", "s": "Senate"}
SEATS = {"h": 100, "s": 38}
DELAY = 3.0
PHOTO_SIZE = (208, 256)
BUDGET_MINUTES = 40
JOB_MINUTES = 95
PROCESS_START = time.monotonic()
MAX_FAILURES = 4
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FIRST_YEAR = 2025
RAW_VERSION = 1
KEY_STEP = re.compile(r"^(Passage|Final passage|Adoption|Veto override)\b")
AMEND = re.compile(r"^Amendment\b")
UNCONFIRMED_DAYS = 4          # a passage vote its bill's page still does not show after this many days is reported
# The lists a bill moves between once a chamber has passed it. A bill's page is read again when its place on them changes.
MOVED = ["passed_one_house", "passed_both_houses", "for_concurrence", "orders_concurrence_Senate", "conference", "enrolled", "vetoed", "law"]
DAILY = ["proceedings_House", "proceedings_Senate"]
OWN = ["house_resolutions_title", "senate_resolutions_title"]
CEREMONIAL = {"honoring", "adjourning", "recognizing", "commemorating", "congratulating", "celebrating", "commending", "confirming"}

# Members who joined or left between elections: (chamber, district, last name) -> first and last day served.
CHANGES: dict[tuple, tuple] = {
    ("s", "37", "Clemons"): ("2026-01-06", None),          # elected Dec. 16, 2025; seated the first day of the session (Senate roll call 3750 and SR 1 of 2026)
}
# People who served since January 2025 and are no longer on the lists.
# Checked against the chambers' own membership lists: HR 1 and SR 1 of 2025 and of 2026. This was the only change.
FORMER: list[dict] = [
    # Left in October 2025 to become Jefferson County clerk. The Senate took no roll call between March 28, 2025 and Jan. 6, 2026, so
    # the exact day changes no vote.
    {"ch": "s", "name": "David Yates", "last": "Yates", "party": "D", "d": "37", "from": "2025-01-01", "to": "2025-10-15"},
]
# Names the roll calls used before a member's name changed: (chamber, district) -> last name printed then.
ONCE = {("h", "81"): "Frazier Gordon"}
# A member one roll call lists by first name: "T.J." for T.J. Roberts (House roll call 2 of 2025, which has no Roberts).
FIRST = {("h", "66", "Roberts"): "T.J."}
SURNAMES = ("Tackett Laferty", "Raque Adams", "Mays Bledsoe", "Funke Frommeyer", "Chambers Armstrong")

# Votes the roll call and the bill's page record differently, checked by hand (vote id -> the reason shown on the page).
DISAGREE: dict[str, str] = {}
# Votes checked by hand where the bill's page is the one in error or silent (vote id -> what the check found).
CONFIRMED: dict[str, str] = {
    "2025rs-s-3477": "The roll call names 37 of the 38 senators: it does not list Sen. Shelley Funke Frommeyer. The bill’s page counts 30 yeas, 5 nays "
                     "and one “pass.”",
    "2025rs-s-3433": "The roll call names 37 of the 38 senators: it does not list Senate President Robert Stivers. The bill’s page counts 37 yeas, no nays "
                     "and one “pass.”",
    "2025rs-s-3401": "The roll call names 37 of the 38 senators: it does not list Senate President Robert Stivers. The bill’s page counts 35 yeas, no nays "
                     "and one “pass.”",
}


# ---------------------------------------------------------------- small helpers

def squeeze(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def cell(s: str) -> str:
    return squeeze(htmllib.unescape(re.sub(r"<[^>]+>", " ", s or "")))


def fold(s: str) -> str:
    """'O’Neal' -> 'oneal'; 'Chester-Burton' -> 'chester burton'"""
    t = unicodedata.normalize("NFKD", (s or "").replace("’", "'")).encode("ascii", "ignore").decode().lower().replace("'", "").replace("-", " ")
    return re.sub(r"\s+", " ", t).strip()


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(s)).strip("-")


def ap(iso: str) -> str:
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def iso_of(us: str) -> str:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{2,4})$", squeeze(us))
    return f"{2000 + int(m.group(3)) % 100}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else ""


# ---------------------------------------------------------------- sessions and bills

SESSION_HINT = "a year like 2027, or 2027s1 for a special session of 2027"
BILL_EXAMPLES = "HB 1, SB 25, HJR 8, SCR 12"
VOTE_EXAMPLE = "House 2027 #62  or  Senate 2027 #4200"
KINDS = {"House Bill": "HB", "Senate Bill": "SB", "House Joint Resolution": "HJR", "Senate Joint Resolution": "SJR",
         "House Concurrent Resolution": "HCR", "Senate Concurrent Resolution": "SCR", "House Resolution": "HR", "Senate Resolution": "SR"}


def folder(session: str) -> str:
    """'2026rs' -> '26rs'; '2026s1' -> '26ss' (the site's name for a special session)"""
    return session[2:4] + ("rs" if session.endswith("rs") else "ss")


def parse_bill(text: str):
    """'HB 1', 'House Bill 1', 'hjr50' -> 'HB1', 'HB1', 'HJR50'"""
    t = squeeze(text)
    for name, k in KINDS.items():
        t = re.sub(rf"^{name}\b", k, t, flags=re.I)
    m = re.fullmatch(r"(HB|SB|HJR|SJR|HCR|SCR|HR|SR)\s*(?:NO\.?\s*)?0*(\d{1,4})", t.upper().replace(".", ""))
    return f"{m.group(1)}{m.group(2)}" if m else None


def split_key(key: str) -> tuple[str, int]:
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return (m.group(1), int(m.group(2))) if m else ("", 0)


def bill_label(key: str) -> str:
    kind, n = split_key(key)
    return f"{kind} {n}" if kind else key or ""


def bill_url(key: str, session: str) -> str:
    return f"{RECORD}/{folder(session)}/{key.lower()}.html"


def highlight_session(value, added: dt.date) -> str | None:
    v = str(value or "").strip().lower()
    if not v:
        return f"{added.year}rs"
    m = re.fullmatch(r"(\d{4})(rs|s1)?", v)
    return m.group(1) + (m.group(2) or "rs") if m else None


def vote_ref(text: str) -> str | None:
    """'House 2026 #134' -> '2026rs-h-134'"""
    m = re.fullmatch(r"\s*(house|senate)\s+(\d{4})(rs|s1)?\s*#?\s*(\d+)\s*", text or "", re.I)
    return f"{m.group(2)}{(m.group(3) or 'rs').lower()}-{m.group(1)[0].lower()}-{int(m.group(4))}" if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


# ---------------------------------------------------------------- requests

class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = -99.0
        self.failures = 0
        self.requests = 0
        self.dir = data / "states" / "ky"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Kentucky): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        if self.failures >= MAX_FAILURES:
            raise FetchError("the Kentucky General Assembly's website did not answer earlier in this run")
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
        return now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60 or self.failures >= MAX_FAILURES


# ---------------------------------------------------------------- the bill pages

def parse_page(page: str) -> dict | None:
    """A bill's page -> {'title', 'sum', 'sumof', 'heads', 'last', 'acts': [[date, [actions]]], 'votes': bool}; None if it is not one."""
    at = page.find('id="actions"')
    top = page[:at]          # each amendment further down has a summary and index headings of its own
    row = lambda name: next((m.group(1) for m in re.finditer(rf"(?s)<th[^>]*>\s*{name}\s*</th>\s*<td[^>]*>(.*?)</td>", top)), "")  # noqa: E731
    title = cell(row("Title"))
    if not title or at < 0:
        return None
    out = {"title": title, "last": cell(row("Last Action")), "votes": "vote_history.pdf" in page}
    for label, kind in (("Summary of Enacted Version", "enacted"), ("Summary", "adopted"), ("Summary of Original Version", "original")):
        text = cell(row(label))
        if text:
            out["sum"], out["sumof"] = text, kind
            break
    heads = row("Index Headings of Original Version") or row("Index Headings")
    out["heads"] = sorted({cell(x) for x in re.findall(r'<a href="\d+\.html">(.*?)</a>', heads, re.S)})
    end = page.find('id="amendments"', at)
    acts = page[at:end if end > at else len(page)]
    out["acts"] = [[iso_of(d), [cell(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", body, re.S)]]
                   for d, body in re.findall(r"(?s)<th[^>]*>\s*(\d\d/\d\d/\d\d)\s*</th>\s*<td[^>]*>(.*?)</td>", acts)]
    return out


def counts(acts: list) -> list:
    """The roll calls in a bill's actions -> [{'date', 'ch', 'Y', 'N', 'P', 'text', 'before'}], in order."""
    out, ch = [], ""
    for day, lines in acts:
        seen, here = [], []          # the day's actions so far, and those in this chamber
        for x in lines:
            m = re.search(r"\b(?:introduced in|received in|returned to|to) (House|Senate)\b", x)
            if m:
                ch, here = m.group(1)[0].lower(), []
            if re.search(r"\b(?:bill|vote|resolution|passage)\b.*\breconsidered\b", x, re.I):          # the vote before this one was taken back
                for v in out:
                    v["redo"] = v.get("redo") or v["ch"] == ch
            m = re.search(r"\b(?:passed|adopted|defeated|failed|rejected|overridden|sustained|lost)\b\D{0,60}?(\d{1,3}) ?- ?(\d{1,3})(?: ?- ?(\d{1,3}))?\b", x, re.I) or \
                re.search(r"\b(\d{1,3}) ?- ?(\d{1,3})(?: ?- ?(\d{1,3}))? (?:passed|adopted|defeated)\b", x, re.I)          # "3rd reading, 86-0 passed"
            if m:
                out.append({"date": day, "ch": ch, "Y": int(m.group(1)), "N": int(m.group(2)), "P": int(m.group(3) or 0), "text": x,
                            "veto": any("veto" in y.lower() for y in seen), "third": any("3rd reading" in y for y in here + [x])})
            seen.append(x)
            here.append(x)
    return out


def untold(acts: list, day: str) -> bool:
    """Whether the bill's page says it passed that day without giving the count ("adopted with Committee Substitute (1)")."""
    return any(d == day and re.match(r"(?:3rd reading, )?(?:passed|adopted)\b(?!.*\d ?- ?\d)", x) for d, lines in acts for x in lines)


# ---------------------------------------------------------------- the roll calls

PAGE = re.compile(r"(?m)^\s*COMMONWEALTH OF KENTUCKY\s+(?:SENATE|HOUSE OF REPRESENTATIVES)\b", re.I)          # a title can name the Commonwealth too
HEAD = re.compile(r"^(?P<lab>[^\n]*?) (?P<kind>RCS|RSN)# ?(?P<no>\d+)(?P<title>.*?)\n\s*(?P<day>\d{1,2}/\d{1,2}/\d{4})\s*\n?\s*"
                  r"(?P<time>\d{1,2}:\d\d:\d\d ?[AP]M)(?P<q>.*?)\n\s*YEAS: (?P<Y>\d+)", re.S | re.M)
TOTALS = {"Y": "YEAS", "N": "NAYS", "A": "ABSTAINED", "E": "PASSES", "X": "NOT VOTING"}


def pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)


def parse_votes(text: str) -> list:
    """A bill's vote history -> [{'ch', 'no', 'date', 'time', 'lab', 'q', 'tot': {...}, 'names': {code: printed names}}].
    A page that cannot be read has only 'err' and the start of its text."""
    out = []
    starts = [m.start() for m in PAGE.finditer(text)]
    for i, a in enumerate(starts):
        t = text[a:starts[i + 1] if i + 1 < len(starts) else len(text)]
        m = HEAD.search(t)
        if not m:
            out.append({"err": squeeze(t)[:200]})
            continue
        r = {"ch": "h" if m.group("kind") == "RCS" else "s", "no": int(m.group("no")), "date": iso_of(m.group("day")), "time": clock(m.group("time")),
             "lab": squeeze(m.group("lab")), "q": squeeze(m.group("q")), "tot": {}, "names": {}}
        for code, word in TOTALS.items():
            n = re.search(rf"(?m)^\s*{word}: (\d+)", t)
            if n:
                r["tot"][code] = int(n.group(1))
        cuts = sorted((x.start(), x.end(), code) for code, word in TOTALS.items() for x in [re.search(rf"(?m)^\s*{word} : (\d+)", t)] if x)
        for j, (_, b, code) in enumerate(cuts):
            r["names"][code] = squeeze(t[b:cuts[j + 1][0] if j + 1 < len(cuts) else len(t)].replace("\n", " | ")).strip(" |")
        out.append(r)
    return out


def clock(t: str) -> str:
    m = re.match(r"(\d{1,2}):(\d\d):\d\d ?([AP])M", t)
    return f"{int(m.group(1))}:{m.group(2)} {m.group(3).lower()}.m." if m else ""


# ---------------------------------------------------------------- what a vote was

ITEMS = {"HFA": "House Floor Amendment", "HCS": "House Committee Substitute", "HCA": "House Committee Amendment", "SFA": "Senate Floor Amendment",
         "SCS": "Senate Committee Substitute", "SCA": "Senate Committee Amendment", "CCR": "Conference Committee Report",
         "FCCR": "Free Conference Committee Report"}
# "SFTA 19", "scta1": a title amendment, written that way in 2025
ITEM = re.compile(r"\b(HFA|HFTA|HCS|HCA|HCTA|SFA|SFTA|SCS|SCA|SCTA|FCCR|CCR)(?![a-z]) ?(\d+)?( ?\(T\))?", re.I)


def items(text: str) -> list[str]:
    """'w/ SCS 1, SCA 1 (T)' -> ['Senate Committee Substitute 1', 'Senate Committee Amendment 1 (title)']"""
    return [ITEMS[a.upper().replace("TA", "A")] + (f" {n}" if n else "") + (" (title)" if t or a.upper().endswith("TA") else "")
            for a, n, t in ITEM.findall(text)]


def listing(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1] if words else ""


def describe(r: dict) -> tuple[str, str] | None:
    """(question, step) from a roll call's label and printed question; None if the wording is new."""
    q = r["q"]
    what = listing(items(r["lab"]))          # the House prints an amendment beside the bill's number
    if re.fullmatch(r"(veto override|override)", q, re.I) or re.match(r"OVERRIDE VETO", q, re.I):
        return "Passage over the governor’s veto", "Veto override"
    m = re.search(r" w/? (.+)", q, re.I)          # "PASS HB 10 w/ SCS 1, SCA 1 (T)"
    with_ = listing(items(m.group(1))) if m else ""
    tail = f", with {with_}" if with_ else ""
    if re.match(r"FINAL PASS(?:AGE)?\b", q, re.I):
        return f"Final passage{tail}", "Final passage"
    if re.match(r"CONSENT PASSAGE\b", q, re.I):
        return f"Passage on the consent list{tail}", "Passage"
    if re.fullmatch(r"pass", q, re.I) or re.match(r"PASS\b", q, re.I):
        return f"Passage{tail}", "Passage"
    if re.fullmatch(r"table|lay on the table", q, re.I):
        return "Motion to table" + (f" {what}" if what else ""), "Motion to table"
    if re.fullmatch(r"lay on the clerk['’]?s['’]? desk", q, re.I):
        return "Motion to lay" + (f" {what}" if what else " the bill") + " on the clerk’s desk", "Motion"
    if re.fullmatch(r"strike (?:the )?enacting clause", q, re.I):
        return "Motion to strike the enacting clause" + (f" of {what}" if what else ""), "Motion"
    if re.fullmatch(r"reconsider", q, re.I):
        return "Motion to reconsider", "Motion"
    if re.fullmatch(r"suspend the rules", q, re.I):
        return "Motion to suspend the rules" + (f" to take up {what}" if what else ""), "Motion to suspend the rules"
    if not q and what:          # the amendment is named, the question is not
        return f"Adoption of {what}", "Amendment"
    if re.search(r"\badopt\b", q, re.I) or re.match(r"(CONSENT )?ADOPTION\b", q, re.I):
        if what:
            return f"Adoption of {what}", "Amendment"
        return f"Adoption{tail}", "Adoption"
    if re.fullmatch(rf"(?:{ITEM.pattern}[ ,]*)+", q, re.I):          # the Senate of 2025 prints an amendment vote as "SFA 5"
        return f"Adoption of {listing(items(q))}", "Amendment"
    if re.fullmatch(r"previous question", q, re.I):
        return "Motion to end debate and vote (the previous question)", "Motion to end debate"
    if re.fullmatch(r"misc\.?", q, re.I):
        return "A question the record does not name", "Other"
    return None


def outcome(r: dict, act: str, shown: dict | None) -> str:
    """The result: from the bill's page where it shows the vote, else only what the totals settle on their own."""
    y, n, ch = r["tot"].get("Y", 0), r["tot"].get("N", 0), r["ch"]
    if act == "Veto override":
        return "Overridden" if y > SEATS[ch] // 2 else "Sustained"
    word = {"Adoption": "Adopted", "Amendment": "Adopted", "Motion to table": "Agreed to", "Motion to suspend the rules": "Agreed to",
            "Motion to end debate": "Agreed to", "Motion": "Agreed to"}.get(act, "Passed")
    if act == "Other":
        return ""
    if shown:
        lost = re.search(r"\b(defeated|failed|rejected|lost|not (?:passed|adopted))\b", shown["text"], re.I)
        return ("Defeated" if act in ("Passage", "Final passage") else "Not adopted") if lost else word
    if act == "Motion" and n < y <= SEATS[ch] // 2:          # the vote it needed is not in the record
        return ""
    if act == "Motion to suspend the rules":          # House Rule 74 of 2026: a majority of all members elected
        return word if y > SEATS[ch] // 2 else "Not agreed to"
    if act == "Motion to end debate":                 # House Rule 12 of 2026: three-fifths of all members elected
        return word if ch == "h" and y >= 60 or ch == "s" and y > n else "Not agreed to"
    return word if y > n else "Not agreed to" if word == "Agreed to" else "Not adopted" if word == "Adopted" else "Defeated"


def explain(r: dict, act: str) -> str:
    """A line under a vote whose outcome or question needs one."""
    if act == "Other":
        return "The record labels this roll call only “Misc” and does not say what the question was."
    if not r["q"]:
        return "The roll call names the amendment but does not print the question."
    if re.search(r"enacting clause", r["q"], re.I):
        return "A bill cannot become law without its enacting clause."
    if act == "Motion to suspend the rules" and r["ch"] == "h" and r["tot"].get("N", 0) < r["tot"].get("Y", 0) <= SEATS["h"] // 2:
        return "Suspending the rules takes a majority of all members elected to the House: 51 votes."
    return ""


# ---------------------------------------------------------------- matching names to members

def tails(name: str) -> list[str]:
    """How a name can end up printed: 'Ashley Tackett Laferty' -> ['laferty', 'tackett laferty']"""
    w = fold(re.sub(r",?\s+(Jr|Sr|II|III|IV)\b\.?$", "", name)).split()
    return [" ".join(w[-n:]) for n in range(1, min(4, len(w)))] or w


def labels(pool: list) -> dict:
    """Each way a member serving that day can be printed ('lewis', 'lewis d', 'tackett laferty') -> the members it fits."""
    out: dict[str, list] = {}
    for m in pool:
        own = [fold(m["last"])] + [t for t in tails(m["name"]) if t != fold(m["last"])]
        own += [fold(ONCE[m["ch"], m["d"]])] if (m["ch"], m["d"]) in ONCE and fold(m["last"]) in fold(ONCE[m["ch"], m["d"]]) else []
        own += [fold(FIRST[m["ch"], m["d"], m["last"]])] if (m["ch"], m["d"], m["last"]) in FIRST else []
        for t in own:
            out.setdefault(t, []).append(m)
            out.setdefault(f"{t} {fold(m['name'])[:1]}", []).append(m)
    return out


def match(r: dict, pool: list) -> tuple[dict, dict, str]:
    """Printed names -> ({member id: vote code}, {member id: district}, why not)."""
    by = labels(pool)
    loose = {k.replace(" ", ""): v for k, v in by.items()}          # a wrapped column drops the space: "ChambersArmstrong"
    find = re.compile(r"(?<![a-z])(" + "|".join(re.escape(k).replace(r"\ ", r"\s*") for k in sorted(by, key=len, reverse=True)) + r")(?![a-z])\.?") if by else None
    pos, d, plain = {}, {}, []
    for code, word in TOTALS.items():
        if code not in r["tot"]:
            continue
        # Two names that ran together ("StiversNeal") come apart at the capital; "McCool" does not.
        t = fold(re.sub(r"(?<![A-Z][a-z])(?<!Mac)(?<=[a-z])(?=[A-Z])", " ", r["names"].get(code, "")))
        found = find.findall(t) if find else []
        left = re.sub(r"[|\s]+", " ", find.sub("", t)).strip(" ,.") if find else t
        if left:
            return {}, {}, f"the roll call lists “{left[:60]}” under {word.capitalize()}, which could not be matched to a member serving that day"
        if len(found) != r["tot"][code]:
            return {}, {}, f"the roll call lists {len(found)} names under {word.capitalize()} but prints {r['tot'][code]}"
        for n in found:
            who = loose[re.sub(r"\s", "", n)]
            if len(who) != 1:
                plain.append((n, who, code))
                continue
            m = who[0]
            if m["id"] in pos:
                return {}, {}, f"{m['name']} is listed twice"
            pos[m["id"]], d[m["id"]] = code, m["on"]
    for n, who, code in plain:          # "Lewis" beside "Lewis D" and "Lewis S": the one Lewis not listed by initial
        free = [m for m in who if m["id"] not in pos]
        if len(free) != 1 or sum(x[0] == n for x in plain) > 1:
            return {}, {}, f"the roll call lists {n.title()}, which fits {len(who)} members"
        pos[free[0]["id"]], d[free[0]["id"]] = code, free[0]["on"]
    return pos, d, ""


# ---------------------------------------------------------------- members

def parse_list(page: str, ch: str) -> dict:
    """The House or Senate member list -> {district: row}"""
    out = {}
    for n, b in re.findall(r'(?s)<a href="/Legislators/Pages/Legislator-Profile\.aspx\?DistrictNumber=(\d+)" class="Legislator-Card.*?>(.*?)</a>', page):
        name, party = re.search(r"<h3>(.*?)</h3>", b, re.S), re.search(r"<small>(.*?)</small>", b, re.S)
        d = int(n) - (100 if ch == "s" else 0)
        if not name or not 1 <= d <= SEATS[ch] or not cell(name.group(1)) or re.search("vacan", name.group(1), re.I):
            continue
        who = re.sub(r",?\s+(Jr|Sr)\b\.?$", r" \1.", cell(name.group(1)))
        out[str(d)] = {"name": who, "last": surname(who), "party": {"Democrat": "D", "Republican": "R", "Independent": "I"}.get(cell(party.group(1)) if party else "", ""),
                       "url": PROFILE.format(n=n), "photo": f"{SITE}/Legislators%20Thumbnail%20Images/{'house' if ch == 'h' else 'senate'}{n}.jpg"}
    return out


def surname(name: str) -> str:
    t = re.sub(r",?\s+(Jr|Sr|II|III|IV)\b\.?$", "", name)
    return next((x for x in SURNAMES if t.endswith(" " + x)), t.split()[-1])


def parse_profile(page: str) -> dict:
    """A member's own page -> office, telephone, email, leadership post, first year in the chamber."""
    part = lambda title, tag="p": next((m.group(1) for m in re.finditer(rf'(?s)<p class="title">\s*{title}\s*</p>\s*<{tag}[^>]*>(.*?)</{tag}>', page)), "")  # noqa: E731
    office = [cell(x) for x in re.split(r"<br\s*/?>", part("Legislative Address", "address")) if cell(x)]
    phone = re.search(r"LRC:\s*([\d-]{12,14}(?:\s*(?:ext|x)\.?\s*\d+)?)", cell(part(r"Phone Number\(s\)")))
    mail = re.search(r"[\w.+-]+@(?:kylegislature\.gov|lrc\.ky\.gov)", cell(part("Email")))
    head = re.search(r"(?s)<h\d[^>]*>\s*(?:Senator|Representative)\b.*?</h\d>\s*(.*?)<img", page)
    role = cell(head.group(1)) if head else ""
    return {"office": office, "phone": phone.group(1) if phone else "", "email": mail.group(0) if mail else "", "role": role if len(role) < 70 else "",
            "service": cell(part("Service"))}


def up_for_election(ch: str, d: str, year: int) -> bool:
    """Whether the seat was filled at the election before Jan. 1 of an odd year: every House seat; Senate districts with even
    numbers in 2026 and 2030, odd numbers in 2024 and 2028."""
    return year % 2 == 1 and (ch == "h" or (int(d) % 2 == 0) == ((year - 1) % 4 == 2))


def update_members(run: Run, meta: dict) -> dict:
    path = run.dir / "members.json"
    members = {m["id"]: m for m in (read_json(path, {}) or {}).get("members", [])}
    today = run.today.isoformat()
    if not members:
        for x in FORMER:
            mid = f"{x['ch']}-{slug(x['last'])}-{slug(x['name'].split()[0])}"
            members[mid] = {"id": mid, "ch": x["ch"], "name": x["name"], "last": x["last"], "party": x["party"], "d": x["d"], "url": LISTS[x["ch"]], "current": False,
                            "terms": [{"d": x["d"], "from": x["from"], "to": x["to"]}], "since": x["from"], "since_exact": x["from"] > "2025-01-01", "left": x["to"], "first_seen": today}
    roster_check.listed(run)
    for ch in ("h", "s"):
        try:
            rows = parse_list(run.get(LISTS[ch]), ch)
        except FetchError as e:
            run.problem(f"the {CODE[ch]}'s member list could not be read ({e}); kept the saved members")
            continue
        if len(rows) < SEATS[ch] * 0.85:
            run.problem(f"the {CODE[ch]}'s member list shows only {len(rows)} members; kept the saved members")
            continue
        apply(run, meta, members, ch, rows)
    return members


def apply(run: Run, meta: dict, members: dict, ch: str, rows: dict) -> None:
    """Take a chamber's list as its members of today: new members, changed details, and who is no longer listed."""
    today, year = run.today.isoformat(), run.today.year
    now = {m["d"]: m for m in members.values() if m["ch"] == ch and m.get("current")}
    first = not now
    is_same = lambda m, r: roster_check.same_person(m["name"], m["last"], r["name"])  # noqa: E731
    new = [d for d, r in rows.items() if d not in now or not is_same(now[d], r)]
    if not first and len(new) > 3 and run.today.month >= 11 and year % 2 == 0:          # the list already shows the members elected in November
        meta.setdefault("early", {})[ch] = today
        print(f"  Kentucky: the {CODE[ch]} list already shows {len(new)} members whose terms begin Jan. 1, {year + 1}; kept the members serving now", flush=True)
        return
    meta.get("early", {}).pop(ch, None)
    # From Jan. 1 to the end of March after an election, a new name in a seat that was up is the member elected in November.
    turn = f"{year}-01-01" if year % 2 == 1 and run.today.month <= 3 else ""
    fresh = (meta.get("shown") or {}).get(ch) != year          # the list has not shown this term's members before today
    seen = set()
    for d, r in rows.items():
        same = [m for m in members.values() if m["ch"] == ch and is_same(m, r) and (m["d"] == d or fold(m["last"]) == fold(r["last"]))]
        same.sort(key=lambda m: (m["d"] != d, not m.get("current")))
        m = same[0] if same else None
        if not m:
            mid = f"{ch}-{slug(r['last'])}-{slug(r['name'].split()[0])}"
            while mid in members:
                mid += "-2"
            m = members[mid] = {"id": mid, "ch": ch, "terms": [], "first_seen": today}
        seen.add(m["id"])
        frm, to = CHANGES.get((ch, d, r["last"]), (None, None))
        term = next((t for t in m["terms"] if t["d"] == d and t["to"] is None), None)
        if not term:
            if first:
                frm = frm or "2025-01-01"
            elif not frm:
                # Not if someone held the seat after that day: then this is a later replacement.
                since = [x for x in members.values() if x is not m and x["ch"] == ch for t in x["terms"]
                         if t["d"] == d and (t["from"] >= turn or (t["to"] or "") >= turn)]
                elected = bool(turn) and up_for_election(ch, d, year) and not since
                frm = turn if elected else today
                if not elected:
                    run.problem(f"{r['name']} ({CODE[ch]} District {d}) is newly listed; counted from {ap(today)} until the day sworn in is added "
                                f"to CHANGES in pipeline/state_ky.py")
            for t in m["terms"]:
                if t["to"] is None:          # the same person, now in another district
                    t["to"] = (dt.date.fromisoformat(frm) - dt.timedelta(days=1)).isoformat()
            m["terms"] = sorted(m["terms"] + [{"d": d, "from": frm, "to": to}], key=lambda t: t["from"])
            for k in ("role", "read", "left"):
                m.pop(k, None)
        m.pop("missing", None)
        m.update({"name": r["name"], "last": r["last"], "d": d, "party": r["party"], "url": r["url"], "photo_src": r["photo"], "current": True})
        m["since"] = m["terms"][0]["from"]
        m["since_exact"] = (ch, m["terms"][0]["d"], m["last"]) in CHANGES or m["since"] > "2025-01-01"
    for m in members.values():
        if m["ch"] != ch or m["id"] in seen or not m.get("current"):
            continue
        d = m["d"]
        if d not in rows and (m.get("missing") or today) == today:          # one more day, in case the list was incomplete
            m["missing"] = today
            continue
        taken = next((x for x in members.values() if x["id"] in seen and x["d"] == d and x["terms"][-1]["from"] == turn), None)
        end = CHANGES.get((ch, d, m["last"]), (None, None))[1] or (f"{year - 1}-12-31" if turn and (taken or fresh and up_for_election(ch, d, year)) else
                                                                    (run.today - dt.timedelta(days=1)).isoformat() if d in rows else m["missing"])
        m["terms"][-1]["to"] = m["left"] = end
        m["current"] = False
        m.pop("missing", None)
        if not (turn and end == f"{year - 1}-12-31"):
            run.problem(f"{m['name']} ({CODE[ch]} District {d}) is no longer listed; counted to {ap(end)} until the last day is added to CHANGES in pipeline/state_ky.py")
    if new and turn and not first:
        meta.setdefault("shown", {})[ch] = year          # this chamber's list has the members of the new term
    roster_check.listed(run, ch, [(d, r["name"]) for d, r in rows.items()])


def update_profiles(run: Run, members: dict) -> None:
    """Each member's own page once a week (a seventh of them each day), and at once for a new member."""
    for m in sorted((m for m in members.values() if m.get("current")), key=lambda m: m["id"]):
        if m.get("read") and (int(m["d"]) % 7 != run.today.weekday() or m["read"] == run.today.isoformat()):
            continue
        if run.out_of_time():
            break
        try:
            p = parse_profile(run.get(m["url"]))
        except FetchError as e:
            print(f"  Kentucky: the page of {m['name']} could not be read ({e}); tried again on a later run", flush=True)
            continue
        m.update({k: p[k] for k in ("office", "phone", "email")} | {"read": run.today.isoformat(), "service": p["service"]})
        if p["role"]:
            m["role"] = p["role"]
        else:
            m.pop("role", None)


def serving(members: dict, ch: str, day: str) -> list:
    """The members serving on a day, each with the district held then ("on")."""
    out = []
    for m in members.values():
        t = next((t for t in m["terms"] if m["ch"] == ch and t["from"] <= day and (t["to"] is None or day <= t["to"])), None)
        if t:
            out.append(m | {"on": t["d"]})
    return out


# ---------------------------------------------------------------- reading what is new

def keys_in(page: str) -> list[str]:
    return sorted({k for k in (parse_bill(x) for x in re.findall(r'href="([a-z]{2,3}\d{1,4})\.html"', page, re.I)) if k})


def own_resolutions(page: str) -> list[str]:
    """One chamber's own resolutions (HR, SR) that can take a roll call, from the list with titles. Left out: the ceremonial ones,
    which are adopted by voice, and the Senate's confirmations of appointments."""
    out = []
    for k, x in re.findall(r'(?s)href="([hs]r\d+)\.html"[^>]*>.*?</a>(.*?)(?=href="[hs]r\d+\.html"|$)', page, re.I):
        m = re.search(r"\bRESOLUTION (\w+)", cell(x))
        if not (m and m.group(1).lower() in CEREMONIAL):
            out.append(parse_bill(k))
    return out


def acted_on(page: str) -> set:
    """The bills a chamber's page of daily proceedings lists under a heading where a roll call can happen."""
    out = set()
    for head, body in re.findall(r"(?s)<h4[^>]*>(.*?)</h4>(.*?)(?=<h4|$)", page):
        if re.search(r"pass|concur|adopt|defeat|veto|report|table|orders of the day", cell(head), re.I):
            out |= set(keys_in(body))
    return out


def settled(k: str, b: dict, places: dict) -> bool:
    """Whether nothing more can happen to it: it became law, or it is one chamber's own resolution and was adopted."""
    if split_key(k)[0] in ("HR", "SR"):
        return any(re.match(r"(?:3rd reading, )?adopted\b|defeated\b", x, re.I) for _, lines in b["acts"] for x in lines)
    return "law" in places.get(k, [])


def over_date(session: str) -> str:
    """A regular session ends by March 30 in odd years and April 15 in even ones (Kentucky Constitution, Sections 36 and 42);
    a few weeks later no bill of it can still change."""
    return f"{session[:4]}-05-15" if session.endswith("rs") else f"{int(session[:4]) + 1}-01-31"


def read_session(run: Run, session: str, meta: dict) -> dict | None:
    """Reads a session's new and changed bill pages and their votes into raw/{session}.json. None if there is no such session (yet)."""
    path = run.dir / "raw" / f"{session}.json"
    doc = read_json(path, {}) or {}
    today, base = run.today.isoformat(), f"{RECORD}/{folder(session)}"
    if doc.get("done"):
        return doc
    bills = doc.setdefault("bills", {})
    places: dict[str, list] = {}
    found = 0
    for name in MOVED:
        try:
            page = run.get(f"{base}/{name}.html")
            found += 1
        except FetchError as e:
            if "HTTP 404" in str(e):
                if name == MOVED[0] and not bills:
                    return None
                continue
            run.problem(f"the list of {session[:4]} bills “{name}” could not be read ({e}); kept the saved votes")
            return doc
        for k in keys_in(page):
            places.setdefault(k, []).append(name)
    hot = set()
    for name in DAILY:
        try:
            hot |= acted_on(run.get(f"{base}/{name}.html"))
        except FetchError as e:
            print(f"  Kentucky: {name} of {session} could not be read ({e})", flush=True)
    own = set()
    for name in OWN:
        try:
            own |= set(own_resolutions(run.get(f"{base}/{name}.html")))
        except FetchError as e:
            print(f"  Kentucky: {name} of {session} could not be read ({e})", flush=True)
    over = today > over_date(session)
    need = []
    for k in sorted({k for k in set(places) | hot if split_key(k)[0] not in ("HR", "SR")} | own | set(bills), key=split_key):
        b = bills.get(k)
        age = (run.today - dt.date.fromisoformat(b["read"])).days if b and b.get("read") else 999
        if not b or b.get("v") != RAW_VERSION or b.get("in") != places.get(k, []) or k in hot and age > 0 or b.get("again") or \
                not settled(k, b, places) and age >= (30 if over else 12 if split_key(k)[0] in ("HR", "SR") else 4):
            need.append(k)
    left = 0
    try:
        for n, k in enumerate(need):
            if run.out_of_time():
                left = len(need) - n
                print(f"  Kentucky: {left} bill pages of {session} are left for the next run", flush=True)
                break
            try:
                read_bill(run, session, k, bills, places.get(k, []))
            except FetchError as e:
                if "HTTP 404" in str(e) and k not in bills:
                    continue
                left += 1
                print(f"  Kentucky: {bill_label(k)} of {session} could not be read ({e}); left for the next run", flush=True)
            if n % 100 == 99:
                write_json(path, doc)
                print(f"  Kentucky {session}: {n + 1} of {len(need)} bill pages read", flush=True)
        if left > 5:
            run.problem(f"{left} bill pages of the {session[:4]} session were not read; tried again on the next run")
        try:
            doc["mods"] = parse_mods(pdf_text(run.get(f"{base}/senate_votes/item_vote_mod.pdf", binary=True)))
        except Exception as e:          # an extra note on the vote; the vote itself does not depend on it
            if "HTTP 404" not in str(e):
                print(f"  Kentucky: the Senate's list of changed votes of {session} could not be read ({type(e).__name__}: {e})", flush=True)
        if over and not left and not any(b.get("again") for b in bills.values()):
            doc["done"] = today
    finally:
        write_json(path, doc)
    return doc


def read_bill(run: Run, session: str, k: str, bills: dict, place: list) -> None:
    page = parse_page(run.get(bill_url(k, session)))
    if not page:
        raise FetchError("the page does not look like a bill's page")
    old = bills.get(k) or {}
    sig = hashlib.sha1(repr(page["acts"]).encode()).hexdigest()[:12]
    b = {"v": RAW_VERSION, "read": run.today.isoformat(), "in": place, "sig": old.get("sig", ""), "rolls": old.get("rolls", [])} | page
    if page["votes"] and (old.get("sig") != sig or old.get("again")):
        try:
            b["rolls"] = parse_votes(pdf_text(run.get(f"{RECORD}/{folder(session)}/{k.lower()}/vote_history.pdf", binary=True)))
            b["sig"] = sig
        except FetchError:
            b["again"] = True
            bills[k] = b
            raise
        # The bill's page can show a vote some hours before the vote history does: look again on the next run.
        if len([r for r in b["rolls"] if "err" not in r]) < len(counts(page["acts"])):
            b["again"] = (run.today - dt.date.fromisoformat(max(x["date"] for x in counts(page["acts"])))).days <= 10
        if any("err" in r for r in b["rolls"]):
            b["again"] = True
    if not b.get("again"):
        b.pop("again", None)
    bills[k] = b


# ---------------------------------------------------------------- senators recorded another way afterward

def parse_mods(text: str) -> dict:
    """The Senate's "Vote Modifications by Roll Call Vote" -> {'HB2': [['FINAL PASSAGE OF HB 2', 'Berg, Nay'], ...]}"""
    t = re.sub(r"(?m)^(Updated:.*|\d{4} .*Legislative Day|Kentucky State Senate|Vote Modifications.*|Page \d+ of \d+)\s*$", "", text)
    out: dict[str, list] = {}
    for x in re.split(r"\n(?=(?:HB|SB|HJR|SJR|HCR|SCR|HR|SR) \d+ )", "\n" + t):
        x = squeeze(x)
        m = re.match(r"((?:HB|SB|HJR|SJR|HCR|SCR|HR|SR) \d+) (.*?), Senators? (.+)$", x)
        if m:
            out.setdefault(parse_bill(m.group(1)), []).append([m.group(2), m.group(3).rstrip(" ;")])
    return out


def later(r: dict, k: str, mods: dict) -> list[tuple[str, str]]:
    """Senators who asked afterward to be recorded another way on this roll call -> [(name as printed, 'Yea')]."""
    norm = lambda s: re.sub(r"[^a-z0-9/]", "", s.lower().replace(f"{bill_label(k).lower()}", ""))  # noqa: E731
    kind = lambda s: "override" if re.search("override", s, re.I) else "final" if re.search("final passage", s, re.I) else \
        "consent" if re.search("consent", s, re.I) else "pass"  # noqa: E731
    same = [who for q, who in (mods or {}).get(k, []) if norm(q) == norm(r["q"])] or [who for q, who in (mods or {}).get(k, []) if kind(q) == kind(r["q"])]
    if len(same) != 1:
        return []
    each = []
    for x in same[0].split(";"):
        m = re.match(r"\s*(.+?), (?:(Yea|Nay|Pass|Not Voting) to )?(Yea|Nay|Pass|Not Voting)\s*$", x)
        if not m:
            return []
        each.append((m.group(1).strip(), m.group(3)))
    return each


def changed_later(r: dict, k: str, mods: dict) -> str:
    """The note under a Senate vote that senators asked to change afterward."""
    say = {"Pass": "“pass”", "Not Voting": "not voting"}
    each = [f"{name} ({say.get(to, to.lower())})" for name, to in later(r, k, mods)]
    return ("Afterward, " + ("this senator" if len(each) == 1 else "these senators") + " asked the Senate to record a different vote: " + ", ".join(each)
            + ". The roll call and its totals do not change.") if each else ""


def recounted(r: dict, k: str, mods: dict) -> dict:
    """The roll call's totals with those later changes, which is how some bills' pages count it."""
    tot, code = dict(r["tot"]), {"Yea": "Y", "Nay": "N", "Pass": "E", "Not Voting": "X"}
    for name, to in later(r, k, mods):
        was = [c for c, names in r["names"].items() if re.search(rf"\b{re.escape(name)}\b", names)]
        if len(was) == 1:
            tot[was[0]] -= 1
            tot[code[to]] = tot.get(code[to], 0) + 1
    return tot


# ---------------------------------------------------------------- votes

def nice_title(t: str) -> str:
    """'AN ACT relating to child care.' -> 'An act relating to child care'"""
    t = re.sub(r"^(AN ACT|A JOINT RESOLUTION|A CONCURRENT RESOLUTION|A RESOLUTION)\b", lambda m: m.group(0).capitalize(), squeeze(t))
    return t.rstrip(" .")


def bill_status(b: dict, session: str, today: str, kind: str = "") -> dict:
    """Where the bill stands, from its list of actions."""
    lines = [(d, x) for d, xs in b["acts"] for x in xs]
    text = " | ".join(x for _, x in lines)
    chapter = re.findall(r"\(Acts Ch\.? ?(\d+)\)", text)
    if chapter:
        parts = re.search(r"\bline (?:items? )?veto", text, re.I)
        how = " without the governor’s signature" if re.search(r"(?:became law|filed) without", text, re.I) else \
            " over the governor’s veto" if re.search(r"veto overridden", text, re.I) and not parts else ""
        more = "" if not parts else ". The governor vetoed parts of it" + (", and the General Assembly overrode those vetoes" if re.search(r"overridden", text, re.I) else "")
        return {"status": f"Became law{how}: Acts Chapter {chapter[-1]}{more}", "chapter": f"Acts Chapter {chapter[-1]}", "passed": True, "over": True}
    day, last = lines[-1] if lines else ("", "")
    ended = today > over_date(session)
    if kind in ("HR", "SR"):          # one chamber's own resolution
        done = next(((d, x) for d, x in reversed(lines) if re.match(r"(?:3rd reading, )?(adopted|defeated)\b", x, re.I)), None)
        if done:
            word = "Defeated in" if re.search("defeated", done[1], re.I) else "Adopted by"
            after = f". Last action: {last} ({ap(day)})" if last != done[1] else ""
            return {"status": f"{word} the {'House' if kind == 'HR' else 'Senate'} ({ap(done[0])}){after}", "passed": word == "Adopted by", "over": True}
        if ended:
            return {"status": f"Not adopted before the {session[:4]} session ended. Last action: {last} ({ap(day)})", "passed": False, "over": True}
    vetoed = [d for d, x in lines if re.match(r"vetoed\b", x, re.I)]
    if vetoed:
        return {"status": f"Vetoed by the governor ({ap(vetoed[-1])})", "passed": True, "over": ended}
    if re.search(r"delivered to (the )?Governor", last, re.I):
        return {"status": f"Sent to the governor ({ap(day)})", "passed": True, "over": False}
    if re.search(r"delivered to (the )?Secretary of State", last, re.I):
        return {"status": f"Passed both chambers; delivered to the Secretary of State ({ap(day)})", "passed": True, "over": True}
    if re.search(r"\bdefeated\b", last, re.I):
        return {"status": f"Defeated ({ap(day)})", "passed": False, "over": ended}
    if ended:
        return {"status": f"Not enacted before the {session[:4]} {'regular' if session.endswith('rs') else 'special'} session ended. Last action: {last} ({ap(day)})",
                "passed": False, "over": True}
    return {"status": f"{last[:1].upper()}{last[1:]} ({ap(day)})" if last else "", "passed": False, "over": False}


def short(text: str, limit: int = 600) -> str:
    """An official summary, cut at the end of a clause when it runs for pages."""
    if len(text) <= limit:
        return text
    cut = max(text.rfind("; ", 0, limit), text.rfind(". ", 0, limit))
    return text[:cut if cut > limit // 2 else limit].rstrip(" ;.,") + " … (shortened here; the bill’s page has the whole summary)"


def update_votes(run: Run, session: str, doc: dict, members: dict, meta: dict) -> None:
    vdir = run.dir / "votes" / session
    vdir.mkdir(parents=True, exist_ok=True)
    today = run.today.isoformat()
    held = {k: h for k, h in (meta.get("held") or {}).items() if h.get("session") != session}
    votes, late, wording = {}, [], set()
    for k, b in doc.get("bills", {}).items():
        shown = counts(b["acts"])
        used = [False] * len(shown)
        src = f"{RECORD}/{folder(session)}/{k.lower()}/vote_history.pdf"
        for i, r in enumerate(b["rolls"]):
            if "err" in r:
                held[f"{session}-{k}-page{i + 1}"] = {"session": session, "ch": "h", "seq": i + 1, "url": src, "why": "the page of the vote history could not be read",
                                                     "label": f"A roll call on {bill_label(k)}"}
                continue
            ch, no = r["ch"], r["no"]
            vid = f"{session}-{ch}-{no}"
            label = f"{CODE[ch]} roll call {no}, {ap(r['date'])}, on {bill_label(k)}"
            hold = lambda why: held.__setitem__(vid, {"session": session, "ch": ch, "seq": no, "url": src, "why": why, "label": label})  # noqa: B023, E731
            if vid in DISAGREE:
                hold(DISAGREE[vid])
                continue
            if vid in votes:
                other = votes.pop(vid)
                hold(f"the same roll call number is printed for {bill_label(other['bill'])} and {bill_label(k)}")
                continue
            if vid in held:
                continue
            said = describe(r)
            if not said:
                wording.add(f"“{r['q'][:80]}” ({label})")
                hold("the roll call words the question in a way this page does not read yet")
                continue
            if parse_bill(re.sub(rf"\s+(?:{'|'.join(ITEMS)})\b.*$", "", r["lab"])) != k:
                hold(f"the vote history of {bill_label(k)} prints this roll call for “{r['lab'][:40]}”")
                continue
            pool = serving(members, ch, r["date"])
            pos, d, why = match(r, pool)
            if not why and vid not in CONFIRMED:
                missing = [m for m in pool if m["id"] not in pos]
                why = f"the roll call does not list {missing[0]['name']}, who was serving that day" if missing else ""
            if why:
                hold(why)
                continue
            q, act = said
            t, redone = r["tot"], ""
            find = lambda t: [j for j, x in enumerate(shown) if not used[j] and x["date"] == r["date"] and x["Y"] == t.get("Y", 0) and x["N"] == t.get("N", 0)]  # noqa: B023, E731
            fits = find(t)
            t2 = recounted(r, k, doc.get("mods")) if ch == "s" and not fits else t
            fits = fits or find(t2)
            j = next((j for j in fits if shown[j]["ch"] == ch), fits[0] if fits else None)          # a day's actions are sometimes listed out of order
            if j is not None:
                used[j] = True
                if act == "Final passage" and shown[j]["third"]:          # the Senate of 2025 once printed a first vote on a House bill as "FINAL PASS"
                    q, act = q.replace("Final passage", "Passage"), "Passage"
                elif act == "Final passage" and shown[j]["veto"]:          # the House of 2025 prints an override as "Final Passage"
                    q, act = "Passage over the governor’s veto", "Veto override"
            elif act in ("Passage", "Final passage", "Veto override", "Adoption") and vid not in CONFIRMED and not untold(b["acts"], r["date"]):
                again = next((x for x in b["rolls"] if x.get("ch") == ch and x["date"] == r["date"] and x["no"] > no and re.fullmatch(r"reconsider", x["q"], re.I)
                              and x["tot"].get("Y", 0) > x["tot"].get("N", 0)), None)
                near = next((x for j, x in enumerate(shown) if not used[j] and x["date"] == r["date"] and x["ch"] == ch), None)
                if near and again:          # the bill's page shows only the vote that counted
                    redone = f"The {CODE[ch]} voted to reconsider this vote later that day (roll call {again['no']}) and then voted {near['Y']} to {near['N']}."
                    if near["veto"]:
                        q, act = "Passage over the governor’s veto", "Veto override"
                elif near:
                    hold(f"the roll call records {t['Y']} to {t['N']}, while the bill’s page shows {near['Y']} to {near['N']}")
                    continue
                else:
                    late.append((r["date"], f"{label} ({t['Y']} to {t['N']})"))
            notes = [x for x in (explain(r, act), redone, changed_later(r, k, doc.get("mods")) if ch == "s" else "", CONFIRMED.get(vid, ""),
                                 f"The bill’s page counts these changes: {t2['Y']} to {t2['N']}." if j is not None and t2 is not t else "") if x]
            tot = {c: sum(x == c for x in pos.values()) for c in "YNXEA"}
            votes[vid] = {"id": vid, "ch": ch, "session": session, "seq": no, "date": r["date"], "time": r["time"], "bill": k, "bills": [], "q": q, "act": act,
                          "res": outcome(r, act, shown[j] if j is not None else None), "tot": tot, "src": src, "pos": pos, "d": d, "note": " ".join(notes)}
        for j, x in enumerate(shown):
            if used[j] or not x.get("redo"):
                continue
            used[j] = True
            after = next((v for v in sorted(votes.values(), key=lambda v: (v["date"], v["seq"])) if v["bill"] == k and v["ch"] == x["ch"] and v["date"] >= x["date"]
                          and v["act"] in ("Passage", "Final passage", "Adoption")), None)
            if after:
                after["note"] = (after["note"] + f" The bill’s page also shows an earlier vote, {x['Y']} to {x['N']} on {ap(x['date'])}, that was reconsidered; the "
                                 "vote history does not list how members voted on it.").strip()
        for x in [x for j, x in enumerate(shown if not b.get("again") else []) if not used[j] and not vote_known(held, session, x, k)
                  and (run.today - dt.date.fromisoformat(x["date"])).days > UNCONFIRMED_DAYS]:
            key = f"{session}-{k}-{x['ch']}-{x['date']}"          # listed on the page; reported as a problem the first time only
            held[key] = {"session": session, "ch": x["ch"], "seq": 0, "url": bill_url(k, session), "label": f"{bill_label(k)}, {CODE[x['ch']]} vote of {ap(x['date'])}, {x['Y']} to {x['N']}",
                         "why": "the General Assembly’s vote history does not include this roll call, so how each member voted is not known"}
            if key not in (meta.get("held") or {}):
                late.append((x["date"], f"{bill_label(k)}’s page shows a vote of {x['Y']} to {x['N']} on {ap(x['date'])} that its vote history does not have"))
    if wording:
        run.problem("new wording in the roll calls: " + "; ".join(sorted(wording)[:4]) + ". Add it to describe() in pipeline/state_ky.py")
    old = [x for d, x in late if (run.today - dt.date.fromisoformat(d)).days > UNCONFIRMED_DAYS]
    if old:
        run.problem(f"{len(old)} vote(s) do not agree with the bill's page: " + "; ".join(old[:5]) + (" and more" if len(old) > 5 else "") + ". Please check")
    bills = {}
    for k in sorted({v["bill"] for v in votes.values()}, key=split_key):
        b = doc["bills"][k]
        bills[k] = {"title": nice_title(b["title"]), "url": bill_url(k, session), "subjects": b["heads"]} | bill_status(b, session, today, split_key(k)[0])
        if b.get("sum"):
            bills[k]["sum"] = short(b["sum"])
            bills[k]["sum_note"] = {"enacted": "of the bill as it became law", "adopted": "by the Legislative Research Commission"}.get(
                b["sumof"], "of the bill as first filed; it may have changed since")
    for vid, v in votes.items():
        p = vdir / f"{vid}.json"
        have = read_json(p, None)
        if have != v:
            write_json(p, v)
            if have is None:
                run.changed.append(vid)
    for p in vdir.glob("*.json"):
        if p.stem not in votes:
            p.unlink()
    meta["held"] = held
    write_json(run.dir / "bills" / f"{session}.json", {"bills": bills}, pretty=True)
    print(f"Kentucky {session}: {len(votes)} votes saved, {sum(1 for h in held.values() if h['session'] == session)} held back", flush=True)


def vote_known(held: dict, session: str, x: dict, k: str) -> bool:
    """Whether a vote shown on a bill's page is one of the votes held back."""
    return any(h["session"] == session and h["ch"] == x["ch"] and h["label"].endswith(f"on {bill_label(k)}") for h in held.values())


# ---------------------------------------------------------------- the run

def sessions_of(run: Run, year: int, doc: dict) -> list[str]:
    """A year's regular session, and its special session if there is one (asked once a week while the year lasts)."""
    known = doc.setdefault(str(year), {})
    if not known.get("special") and (known.get("asked", "") <= (run.today - dt.timedelta(days=7)).isoformat()) and (run.today.year == year or known.get("asked", "")[:4] <= str(year)):
        try:
            run.get(f"{RECORD}/{str(year)[2:]}ss/record.html")
            known["special"] = True
        except FetchError as e:
            if "HTTP 404" not in str(e):
                return [f"{year}rs"]
        known["asked"] = run.today.isoformat()
    return [f"{year}rs"] + ([f"{year}s1"] if known.get("special") else [])


def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = {}
    try:
        members = update_members(run, meta)
        years = range(FIRST_YEAR, today.year + 1)
        if getattr(args, "sessions", None):
            years = sorted({int(s[:4]) for s in args.sessions})
        for y in years:
            for session in sessions_of(run, y, meta.setdefault("sessions", {})):
                doc = read_session(run, session, meta)
                if doc and doc.get("bills"):
                    update_votes(run, session, doc, members, meta)
        update_profiles(run, members)
        if members and not args.skip_photos:
            update_photos(run, members)
    except FetchError as e:
        run.problem(f"the General Assembly's website could not be read ({e}); kept the saved votes")
    finally:
        if members:
            write_json(run.dir / "members.json", {"checked": today.isoformat(), "members": [members[k] for k in sorted(members)]}, pretty=True)
        finish(run, meta)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Kentucky members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former; {run.requests} requests", flush=True)
    return run


def update_photos(run: Run, members: dict) -> None:
    """Each current member's official portrait. A seat's picture keeps its address when the member changes, so it is read
    again for a new member, and once a month."""
    month = run.today.isoformat()[:7]
    for m in sorted((m for m in members.values() if m.get("current")), key=lambda m: m["id"]):
        have = (run.dir / "photos" / f"{m['id']}.jpg").exists()
        if have and (m.get("photo_saved") == month or int(m["d"]) % 28 + 1 > run.today.day):
            continue
        if run.out_of_time():
            break
        if save_photo(run, m, m["photo_src"]):
            m["photo_saved"] = month


def save_photo(run: Run, m: dict, url: str) -> bool:
    """The official portrait, cropped to the page's size. False if it could not be read (tried again on the next run)."""
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    try:
        raw = run.get(url, binary=True)
        img = ImageOps.fit(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.25))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        twin = next((p for p in photos.glob("*.jpg") if p.stem != m["id"] and p.stat().st_size == len(out.getvalue()) and p.read_bytes() == out.getvalue()), None)
        if twin:          # a stand-in, or still the picture of the member who held the seat before
            print(f"  the picture for {m['name']} is the same as {twin.stem}'s; not used", flush=True)
            return False
        (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
        return True
    except Exception as e:      # a missing portrait never stops the update
        print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
        return False


def public_config(meta: dict) -> dict:
    out = {"memberLink": {"h": "Representative’s page", "s": "Senator’s page"}}
    day = (meta.get("last_checked") or "")[:10]
    if "2026-11-04" <= day < "2027-01-01":
        out["notice"] = ("Kentucky’s legislators elected Nov. 3, 2026 take office Jan. 1, 2027. Until then this page shows the members "
                         "serving in 2026.")
    elif "2027-01-01" <= day < "2027-07-01":
        behind = [ch for ch in ("h", "s") if (meta.get("shown") or {}).get(ch) != 2027]
        if behind:
            who = " and ".join(CODE[ch] for ch in behind)
            out["notice"] = (f"Kentucky’s legislators elected Nov. 3, 2026 took office Jan. 1, 2027. The General Assembly’s list of {who} members "
                             "still shows the members of 2026, so this page does too until it changes.")
    return out


def finish(run: Run, meta: dict) -> None:
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
