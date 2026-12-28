"""North Carolina General Assembly connector for the state legislatures pages.

Official sources (www.ncleg.gov, the General Assembly's website; no key needed). Its robots.txt asks for
two seconds between requests, so this reads one page every two seconds:

  roll calls  /Legislation/Votes/RollCallVoteHistory/2025/{H|S}: one page listing every floor roll call of
              the two-year session, with the bill, the question, the result and the totals
              /Legislation/Votes/RollCallVoteTranscript/2025/{H|S}/N: how every member voted
  names       /Legislation/Votes/MemberVoteHistory/2025/{H|S}: the short name each member has on roll calls
              ("G. Brown"), with the member's official number
  bills       /Legislation/Bills/LastActionByYear/2025/All/RSS: every bill's title today and last action,
              with the Session Law number once it becomes law
  members     /Members/MemberTable/{H|S} (district, party, counties, and the dates members resigned, died or
              were appointed), /Members/MemberList/{H|S} (office and phone), /House and /Senate (the Speaker
              and the President Pro Tempore), and each member's pages (office address, committees, portrait)

A roll call is published only when every name on it matches exactly one member serving on that day, no
district votes twice, and the member-by-member votes equal the totals printed on both the roll call and the
official list. Anything else is held back, retried on later runs and listed on the page.

North Carolina often replaces a bill's contents, and its title, after a chamber has voted on it. Each vote
therefore keeps the title printed on its own roll call; the bill's title today is shown beside it.
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import re
import time
import unicodedata

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://www.ncleg.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "NC", "slug": "north-carolina", "name": "North Carolina", "body": "North Carolina General Assembly", "capital": "Raleigh",
    # 120 House and 50 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 50, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 120,
              "district": "House district"},
    },
    "districts": 120,
    # The 2025-2026 session, and the 2027-2028 session, which opens Jan. 13, 2027 (G.S. 120-11.1). Members elected
    # Nov. 3, 2026 take office Jan. 1, 2027 (N.C. Const. art. II, sec. 9); until then the official list, and this
    # page, show the members serving now.
    "term": {"start": "2026-11-04", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    # A simple majority of the members present and voting decides most questions (House Rule 22), so there is no
    # fixed number of votes a bill needs.
    "majority": {},
    "zooms": [
        ["Charlotte area", [-81.12, 34.98, -80.50, 35.52]],
        ["Raleigh-Durham area", [-79.15, 35.52, -78.25, 36.13]],
        ["Greensboro and Winston-Salem", [-80.52, 35.86, -79.53, 36.27]],
        ["Asheville area", [-82.90, 35.25, -82.15, 35.85]],
        ["Fayetteville area", [-79.20, 34.83, -78.50, 35.27]],
        ["Wilmington area", [-78.15, 33.83, -77.60, 34.42]],
    ],
    "words": {"X": "Not voting", "E": "Excused absence", "A": "Excused from voting"},
    "tally": [["X", "not voting"], ["E", "absent (excused)"], ["A", "excused from voting"]],
    "page": {"VOTE": "roll call"},
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/BillLookUp/{session}/{bill}",
        "voter_lookup": "https://vt.ncsbe.gov/RegLkup/",
        "boundaries": SITE + "/Redistricting",
        "elections": "https://www.ncsbe.gov/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='37'"},
    "about": {
        "sources": "Roll call votes, bills and members: the <a href=\"https://www.ncleg.gov/\" rel=\"noopener\">North Carolina General Assembly</a>’s "
                   "official website, from each roll call’s official page (every member’s vote and the totals) and the official list of bills "
                   "(title and last action). Photos: official portraits from the same site. District map: the U.S. Census Bureau’s copy of North "
                   "Carolina’s House and Senate districts (the 2023 plans). Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "North Carolina has 120 House districts and 50 Senate districts. They are drawn separately, so a House district and the Senate "
                     "district with the same number are different places. Your address has one representative and one senator. Use the House and "
                     "Senate buttons above the map to switch maps. Near a district line, the State Board of Elections’ "
                     "<a href=\"https://vt.ncsbe.gov/RegLkup/\" rel=\"noopener\">voter lookup</a> shows the districts on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded Aye or No. <b>Not voting:</b> the member did not vote and was not excused. <b>Excused absence:</b> the "
                 "member was excused from that day’s session. <b>Excused from voting:</b> the member was excused from voting on that question. "
                 "<b>Not in office:</b> the member was not serving when the vote happened. <b>Second and third reading:</b> a bill must pass both in "
                 "each chamber. Most bills have a recorded vote on second reading only; tax, debt and constitutional amendment bills must have one on both. Most questions are decided by a "
                 "majority of the members voting. Overriding a veto takes three-fifths of the members present and voting in each chamber, and proposing a change "
                 "to the state constitution takes three-fifths of all members (72 in the House, 30 in the Senate). Outcomes are as the official roll call records them. "
                 "<b>Titles:</b> the General Assembly sometimes replaces a bill’s contents and title after a vote, so each vote shows the title "
                 "printed on its own roll call.",
        "listed": "Every floor roll call on a bill or resolution in the 2025-2026 session and the 2027-2028 session (from January): second and third "
                  "readings, amendments, concurrence in the other chamber’s changes, conference reports, veto overrides and procedural motions. Not "
                  "listed: votes taken by voice, which have no member-by-member record; resolutions that honor a person or group, when fewer than 10% "
                  "voted no; and the few Senate roll calls not tied to a bill, such as motions to adjourn. Committee votes are not included yet.",
        "who": "Party is shown as listed by the General Assembly today.",
    },
}

CODE = {"h": "H", "s": "S"}
OTHER = {"h": "Senate", "s": "House"}
GROUPS = {"Ayes": "Y", "Noes": "N", "Not Voting": "X", "Excused Absence": "E", "Excused Vote": "A"}
BILL_WORDS = {"HOUSE JOINT RESOLUTION": "HJR", "SENATE JOINT RESOLUTION": "SJR", "HOUSE RESOLUTION": "HR", "SENATE RESOLUTION": "SR",
              "HOUSE BILL": "HB", "SENATE BILL": "SB"}
# A resolution honoring someone is left out only when the vote on it was nearly unanimous (fewer than 10% Noes).
CEREMONIAL = re.compile(r"^(honor|recogniz|commemorat|congratulat|celebrat|mourn|salut|commend|in memory|remember|expressing \w+ friendship)", re.I)
# What the build counts as a bill's main votes, and as votes about amendments.
KEY_STEP = re.compile(r"^(Second reading|Third reading|Concurrence|Conference report|Veto override|Adoption of the resolution)\b")
AMEND = re.compile(r"^Amendment \d|^(?:Motion|Previous question|Appeal)\b.* amendment \d")
PHOTO_SIZE = (208, 256)
DELAY = 2.0                # seconds between requests, as the site's robots.txt asks
BUDGET_MINUTES = 60        # North Carolina's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95           # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
MAX_FAILURES = 8           # consecutive failed requests before North Carolina stops for the day
SECOND_LOOK = 7            # members may change a vote with the chamber's leave: each vote is read again after a week


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def parse_bill(text: str):
    """'HB 307', 'H307', 'H.B. 307', 'House Bill 307', 'SJR 2' -> 'HB307', 'SJR2' (None otherwise). A number is
    used once per chamber, whatever the kind, so 'H307' is enough; it is read as a bill."""
    t = re.sub(r"\s+", " ", str(text or "")).strip().upper().replace(".", "")
    for words, code in BILL_WORDS.items():
        if t.startswith(words + " "):
            t = code + t[len(words):]
    m = re.fullmatch(r"([HS])\s?(B|R|JR)?\s*0*(\d{1,5})", t)
    return f"{m.group(1)}{m.group(2) or 'B'}{int(m.group(3))}" if m else None


def bill_label(key: str) -> str:
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else (key or "")


def session_start(year: int) -> int:
    """North Carolina's two-year sessions start in odd years (2025-2026)."""
    return year if year % 2 else year - 1


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year of the session)."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"\d{4}(rs)?", v):
        return f"{session_start(int(v[:4]))}rs"
    return None if v else f"{session_start(added.year)}rs"


def session_key(session: str) -> str:
    """'2025rs' -> '2025' (what promote.py writes as  session: …)."""
    return session[:4] if re.fullmatch(r"\d{4}rs", session or "") else ""


def skip_ceremonial(key: str, title: str, tot: dict) -> bool:
    """Left out: a resolution honoring a person or group, adopted with fewer than 10% Noes."""
    return bool(re.match(r"^[HS]J?R\d", key or "") and CEREMONIAL.search(title or "")
                and tot.get("N", 0) < 0.1 * max(1, tot.get("Y", 0) + tot.get("N", 0)))


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def bill_url(key: str, session: str) -> str:
    return f"{SITE}/BillLookUp/{session[:4]}/{key[0]}{re.sub(r'[^0-9]', '', key)}"


def text_of(fragment: str) -> str:
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def lines_of(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", page, flags=re.S | re.I)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", "\n", page))
    return [ln for ln in (re.sub(r"\s+", " ", x).strip() for x in text.splitlines()) if ln]


def us_date(text: str) -> str:
    """'3/25/2025 4:39 PM', '6/16/26' -> ISO date ('' if there is none)."""
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", text or "")
    if not m:
        return ""
    y = int(m.group(3))
    try:
        return dt.date(y if y > 99 else 2000 + y, int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return ""


def page_session(page: str) -> int:
    """The session a page says it shows ('2025-2026 Session' -> 2025). The site answers an address for a
    session that has not opened yet with the current session's page, so this is checked every time."""
    m = re.search(r"section-sub-title[^>]*>\s*(\d{4})-\d{4} Session", page)
    return int(m.group(1)) if m else 0


def readable(raw: str, ch: str) -> tuple[str, str]:
    """A roll call's question in plain words, and what kind of question it is.

    'A5 Greene Second Reading' -> 'Amendment 5 (Greene)'; 'M11 Concur' -> 'Concurrence in Senate changes'."""
    t = re.sub(r"\s+", " ", raw or "").strip()
    other = OTHER[ch]
    # "R2 Ruled Mat'l": the changes were ruled material, so the question is voted on at second and third reading.
    rd = re.search(r"\bR([23]) Ruled Mat'?l\b", t, re.I)
    t = re.sub(r"\s*\bR[23] Ruled Mat'?l\b\s*", " ", t, flags=re.I).strip()
    when = f" ({'second' if rd.group(1) == '2' else 'third'} reading)" if rd else ""

    def base(s: str) -> tuple[str, str]:
        """The question itself, without a motion about it."""
        s = s.strip()
        m = re.fullmatch(r"(Second|Third) Reading", s, re.I)
        if m:
            return f"{m.group(1).capitalize()} reading", "pass"
        if re.fullmatch(r"Second Reading with unengrossed H Amends?", s, re.I):
            return "Second reading with unengrossed House amendments", "pass"
        m = re.fullmatch(r"A(\d+) (.+?) (?:(?:Second|Third) Reading|R[23] For Adoption)", s, re.I)
        if m:
            who = re.sub(r"^([^,]+), (.+)$", r"\2 \1", m.group(2))          # "Jones, B." -> "B. Jones"
            return f"Amendment {m.group(1)} ({who})", "adopt"
        m = re.fullmatch(r"Amendment (\d+)", s, re.I)
        if m:
            return f"Amendment {m.group(1)}", "adopt"
        m = re.fullmatch(r"(?:(Second|Third) Reading )?(?:M\d+|Motion \d+)(?: To)? Concur(?: (?:(?:Sen|House|H|S)\.?) Am(?:en)?d\.?s?(?: (\d+))?)?", s, re.I)
        if m:
            what = f"{other} amendment {m.group(2)}" if m.group(2) else f"{other} changes"
            return f"Concurrence in {what}" + (f" ({m.group(1).lower()} reading)" if m.group(1) else when), "concur"
        if re.fullmatch(r"(?:M\d+|Motion \d+)(?: To)? Not Concur", s, re.I):
            return f"Motion not to concur in {other} changes{when}", "motion"
        if re.fullmatch(r"C RPT Adoption|Conference (?:Report|Rpt) Motion \d+ To Adopt", s, re.I):
            return f"Conference report{when}", "adopt"
        m = re.fullmatch(r"Conference (?:Report|Rpt) (Second|Third) Reading", s, re.I)
        if m:
            return f"Conference report ({m.group(1).lower()} reading)", "adopt"
        if re.fullmatch(r"R[23] For Adoption|Motion \d+ To Adopt", s, re.I):
            return "Adoption of the resolution", "adopt"
        if re.fullmatch(r"(?:(?:M\d+|Motion \d+) )?Veto Override", s, re.I):
            return "Veto override", "pass"
        return "", ""

    act, kind = base(t)
    if act:
        return act, kind
    # A motion, alone or about a question: "A3 Morey Second Reading M1 To Lay On The Table".
    m = re.fullmatch(r"(.*?)\s*\b(?:M\d+|Motion \d+)\b[ /]*(.+)", t)
    if m:
        about, what = base(m.group(1))[0], m.group(2).strip()
        lead = about[:1].lower() + about[1:] if about else ""
        u = what.lower()
        on = f" on {'the ' if lead.startswith(('conference', 'veto')) else ''}{lead}" if lead else ""
        if re.fullmatch(r"(to )?(lay on the table|table)", u):
            return (f"Motion to table {lead}" if lead.startswith("amendment") else f"Motion to table{on}"), "motion"
        if u == "previous question":
            return f"Previous question (to end debate){on}", "motion"
        if u == "reconsider":
            return "Motion to reconsider" + (f" ({lead})" if lead else ""), "motion"
        m2 = re.fullmatch(r"re-?refer (.+)", what, re.I)
        if m2:
            return f"Motion to re-refer to {m2.group(1)}", "motion"
        if re.fullmatch(r"appeal ruling of (the )?chair", u):
            return "Appeal of the chair’s ruling", "motion"
        if u in ("divide", "divide question", "to divide question"):
            return "Motion to divide the question", "motion"
        m2 = re.fullmatch(r"to table motion \d+ to (\w+)", u)
        if m2:
            return f"Motion to table the motion to {m2.group(1)}", "motion"
        if u == "to substitute":
            return "Substitute motion", "motion"
        return f"Motion {'to ' if not u.startswith('to ') else ''}{what[:1].lower() + what[1:]}{on}", "motion"
    return (t[:1].upper() + t[1:] if t else "Roll call"), "motion"


def outcome(result: str, kind: str) -> str:
    """The official PASS or FAIL, in the words used for that kind of question ('' if it says anything else)."""
    r = (result or "").strip().upper()
    if r == "FAIL":
        return "Failed"
    return {"pass": "Passed", "concur": "Concurred", "adopt": "Adopted", "motion": "Agreed to"}.get(kind, "Passed") if r == "PASS" else ""


def status_words(last: str) -> tuple[str, str]:
    """A bill's official last action in plain words, and its Session Law number once it has one."""
    a = re.sub(r"\s+", " ", last or "").strip()
    m = re.fullmatch(r"Ch\. (SL|Res) (\d{4}-\d+)", a, re.I)
    if m:
        if m.group(1).upper() == "SL":
            return f"Became law: Session Law {m.group(2)}", f"Session Law {m.group(2)}"
        return f"Adopted: Resolution {m.group(2)}", ""
    a = re.sub(r"\s*\((House|Senate) action\)$", r" (\1)", a)
    a = re.sub(r"^Re-?ref (?:To |to )?(?:the )?Com [Oo]n ", "Re-referred to the Committee on ", a)
    a = re.sub(r"^Ref (?:To |to )?(?:the )?Com [Oo]n ", "Referred to the Committee on ", a)
    a = re.sub(r"^Re-?ref to (?:the )?", "Re-referred to ", a)
    a = re.sub(r"\.\s+If fav, re-ref to ", "; if favorable, to ", a)
    a = re.sub(r", if favorable, ", "; if favorable, to ", a)
    a = re.sub(r"^Conf Com ", "Conference committee ", a).replace("Conference committee Appointed", "Conference committee appointed")
    a = re.sub(r"^Placed [Oo]n Cal For (\d+)/(\d+)/(\d{4})", lambda x: f"On the calendar for {int(x.group(1))}/{int(x.group(2))}/{x.group(3)}", a)
    return a[:200], ""


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last_request = 0.0
        self.failures = 0
        self.dir = data / "states" / "nc"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (North Carolina): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, path: str, **kw):
        """One page, at least two seconds after the last request started and one after it finished. Consecutive
        failures are counted, so a site outage ends the day's reading early."""
        wait = self.last_request + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.last_request = time.monotonic()
        try:
            out = fetch(SITE + path, timeout=60, tries=3, **kw)
            if isinstance(out, str) and not re.search(r"</(html|rss)>\s*$", out[-300:], re.I):
                raise FetchError(f"the page {path} was cut short")
        except FetchError:
            self.failures += 1
            raise
        finally:
            self.last_request = max(self.last_request, time.monotonic() - 1.0)
        self.failures = 0
        return out

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures >= MAX_FAILURES)


# ---------------------------------------------------------------- members

def parse_member_table(page: str, ch: str) -> list[dict]:
    """Everyone who has served this session: seat, party, counties, and the dates given for changes."""
    out = []
    for tr in re.findall(r"<tr.*?</tr>", page, re.S):
        c = re.findall(r"<td.*?</td>", tr, re.S)
        link = re.search(r'href="/Members/Biography/%s/(\d+)"[^>]*>(.*?)</a>' % CODE[ch], tr, re.S)
        if len(c) < 6 or not link or not text_of(c[1]).isdigit():
            continue
        counties = [text_of(x) for x in re.findall(r'href="/Members/CountyRepresentation/[^"]*"[^>]*>(.*?)</a>', c[5], re.S)]
        r = {"pid": link.group(1), "name": text_of(link.group(2)), "last": text_of(c[3]), "party": text_of(c[0]), "d": str(int(text_of(c[1]))),
             "county": (", ".join(counties) + (" County" if len(counties) == 1 else " counties")) if counties else "", "from": "", "to": "", "odd": ""}
        for word, date in re.findall(r"\(\s*([A-Za-z][A-Za-z ,.-]*?)\s+(\d{1,2}/\d{1,2}/\d{2,4})\s*\)", text_of(c[4])):
            if re.match(r"(Appointed|Elected|Sworn|Seated|Took office)", word, re.I):
                r["from"] = us_date(date)
            elif re.match(r"(Resigned|Deceased|Died|Removed|Retired|Expelled)", word, re.I):
                r["to"] = us_date(date)
            else:
                r["odd"] = f"{word} {date}"
        out.append(r)
    return out


def parse_contacts(page: str, ch: str) -> dict:
    """Office room and phone for each member, from the list with photos."""
    out = {}
    for blk in page.split('class="col-8 col-md-7 member-info-col"')[1:]:
        link = re.search(r"/Members/Biography/%s/(\d+)" % CODE[ch], blk)
        room = re.search(r"<strong>Office</strong>:(.*?)</p>", blk, re.S)
        phone = re.search(r"<strong>Phone</strong>:(.*?)</p>", blk, re.S)
        if link:
            out[link.group(1)] = {"room": text_of(room.group(1)) if room else "", "phone": text_of(phone.group(1)) if phone else ""}
    return out


def parse_short_names(page: str) -> dict:
    """{'794': 'G. Brown'}: the name each member has on roll calls, by official member number."""
    return {n: re.sub(r"^(Rep|Sen)\. ", "", text_of(t)) for n, t in re.findall(r'<option[^>]*value="(\d+)"[^>]*>(.*?)</option>', page, re.S)
            if re.match(r"(Rep|Sen)\. ", text_of(t))}


def parse_leader(page: str, ch: str) -> str:
    """The member number of the Speaker (on /House) or the President Pro Tempore (on /Senate)."""
    m = re.search(r'/Members/Biography/%s/(\d+)"[^>]*>\s*<img[^>]*alt="(?:%s)' % (CODE[ch], {"h": "Speaker of the House", "s": "President Pro Tem"}[ch]), page)
    return m.group(1) if m else ""


def parse_office(page: str) -> list[str]:
    """The legislative office address on a member's page. Other mailing addresses may be homes and are not used."""
    L = lines_of(page)
    for label in ("Legislative Office:", "Mailing Address:"):
        if label in L:
            k = L.index(label) + 1
            two = L[k:k + 2]
            if len(two) == 2 and re.match(r"(16 W|300 N)", two[0]) and two[1].startswith("Raleigh, NC"):
                return two
    return []


def parse_committees(page: str) -> list[str] | None:
    """Committees and roles; None if the page is not a committee page."""
    if "Standing or Select Committees" not in page:
        return None
    out = []
    for name, role in re.findall(r'href="/Committees/CommitteeInfo/[^"]*">\s*<div class="row">\s*<div class="col-9">(.*?)</div>\s*<div class="col-3[^"]*">(.*?)</div>', page, re.S):
        name, role = text_of(name), text_of(role)
        out.append(name + (f" ({role})" if role and role != "Member" else ""))
    return out


def serving(m: dict, session: str, date: str) -> bool:
    t = (m.get("terms") or {}).get(session)
    return bool(t) and (not t.get("from") or t["from"] <= date) and (not t.get("to") or date <= t["to"])


def record_id(r: dict, ch: str, by_pid: dict, members: dict) -> str:
    """Our record for a line of the official list. Normally the official member number; if a number is given to
    someone else, or someone is given a new number, the person keeps one record and no one's votes change hands."""
    def alike(m: dict, r: dict) -> int:
        return (fold(m["last"]) == fold(r["last"])) + (fold(m["name"]).split()[0] == fold(r["name"]).split()[0]) + (m["d"] == r["d"])

    def same(m: dict, r: dict) -> bool:
        return alike(m, r) >= 2          # a new surname, a new district or a fuller first name, but not two of them
    here = [m for m in members.values() if m["ch"] == ch]
    mine = [m for m in here if m["pid"] == r["pid"]]
    for m in mine:
        if same(m, r):
            return m["id"]
    for m in here:          # the same person (Amanda P. Cook, Amanda Cook), whose old number is now unused or someone else's
        if (fold(m["name"]) == fold(r["name"]) or alike(m, r) == 3) and not (m["pid"] in by_pid and same(m, by_pid[m["pid"]])):
            return m["id"]
    mid = f"{ch}{r['pid']}"
    if mid in members:
        print(f"  member number {r['pid']} now belongs to {r['name']}, not {members[mid]['name']}", flush=True)
        for m in mine:
            m["url"], m["pid"] = "", ""
    while mid in members:
        mid += "b"
    return mid


def update_members(run: Run) -> dict:
    doc = read_json(run.dir / "members.json", {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    today = run.today.isoformat()
    for ch in ("h", "s"):
        cname, seats = CONFIG["chambers"][ch]["name"], CONFIG["chambers"][ch]["seats"]
        try:
            page = run.get(f"/Members/MemberTable/{CODE[ch]}")
        except FetchError as e:
            run.problem(f"the {cname} member list could not be read ({e}); kept the saved list")
            continue
        yr, rows = page_session(page), parse_member_table(page, ch)
        if yr > session_start(run.today.year):
            # Members of the next session take office on Jan. 1 (N.C. Const. art. II, sec. 9).
            print(f"  the official {cname} list already shows the {yr}-{yr + 1} session; kept the members serving now", flush=True)
            roster_check.listed(run)
            continue
        now = [r for r in rows if (not r["to"] or r["to"] >= today) and (not r["from"] or r["from"] <= today)]
        if not yr or len({r["d"] for r in now}) < seats * 0.85:
            run.problem(f"only {len({r['d'] for r in now})} of {seats} {cname} seats found on the official list; kept the saved list")
            continue
        session = f"{yr}rs"
        before = [m for m in members.values() if m["ch"] == ch]
        if before and not any(session in (m.get("terms") or {}) for m in before):          # the first list of a new session
            empty = sorted({str(d) for d in range(1, seats + 1)} - {r["d"] for r in now}, key=int)
            if len(empty) > seats * 0.05:
                run.problem(f"the new {cname} list for {yr}-{yr + 1} is missing {len(empty)} of {seats} districts; kept the last session's members until it is complete")
                continue
            if empty:
                run.problem(f"the new {cname} list for {yr}-{yr + 1} shows no member for District {', '.join(empty)}")
        # The short names used on roll calls, and contacts: a page that fails or is nearly empty keeps what is saved.
        short, contacts, leader = {}, {}, ""
        try:
            page = run.get(f"/Legislation/Votes/MemberVoteHistory/{yr}/{CODE[ch]}")
            short = parse_short_names(page) if page_session(page) == yr else {}
            if 0 < page_session(page) < yr:
                print(f"  {cname}: the names used on roll calls in the {yr}-{yr + 1} session are not on the official site yet", flush=True)
            elif len(short) < seats * 0.85:
                run.problem(f"the {cname} list of names used on roll calls shows only {len(short)} names; kept the saved names")
        except FetchError as e:
            run.problem(f"the {cname} list of names used on roll calls could not be read ({e}); kept the saved names")
        try:
            contacts = parse_contacts(run.get(f"/Members/MemberList/{CODE[ch]}"), ch)
            if sum(1 for c in contacts.values() if c["phone"]) < seats * 0.5:
                print(f"  {cname} contact list looks incomplete; kept the saved contacts", flush=True)
                contacts = {}
        except FetchError as e:
            print(f"  {cname} contact list could not be read ({e}); kept the saved contacts", flush=True)
        try:
            leader = parse_leader(run.get("/House" if ch == "h" else "/Senate"), ch)
        except FetchError as e:
            print(f"  {cname} page could not be read ({e}); kept the saved leader", flush=True)
        leader = leader if leader in {r["pid"] for r in now} else ""
        if not leader:
            print(f"  {cname}: no leader found on the official page; kept the saved one", flush=True)

        roster_check.listed(run, ch, [(r["d"], r["name"]) for r in now])
        listed, current, by_pid = set(), {id(r) for r in now}, {r["pid"]: r for r in rows}
        for r in rows:
            mid = record_id(r, ch, by_pid, members)
            listed.add(mid)
            if r["from"] > today and mid not in members:
                continue          # appointed from a later date: added once they are serving
            m = members.setdefault(mid, {"id": mid, "ch": ch, "first_seen": today})
            m["pid"] = r["pid"]          # the official member number
            m.pop("missing", None)
            if r["odd"]:
                print(f"  note on {r['name']} not understood: {r['odd']}", flush=True)
            m.update({"name": r["name"], "last": r["last"], "d": r["d"], "party": r["party"], "county": r["county"],
                      "url": f"{SITE}/Members/Biography/{CODE[ch]}/{r['pid']}", "current": id(r) in current})
            m.setdefault("terms", {})[session] = {"d": r["d"], "from": r["from"], "to": r["to"]}
            if short.get(r["pid"]):
                m.setdefault("short", {})[session] = short[r["pid"]]
            c = contacts.get(r["pid"])
            if c and c["phone"]:
                m["phone"] = c["phone"]
            if c and c["room"] and c["room"] != m.get("room"):
                m["room"], m["office"] = c["room"], [c["room"], "Raleigh, NC"]          # the street address follows from the member's page
                m.pop("details_checked", None)
            if leader:
                lead = r["pid"] == leader
                m["leader"] = ch if lead else None
                m["role"] = {"h": "Speaker of the House", "s": "President Pro Tempore of the Senate"}[ch] if lead else ""
            if m["current"]:
                m["last_seen"] = today
                m.pop("left", None)
            else:
                m["left"] = r["to"] or m.get("left") or today
                m["leader"], m["role"] = None, ""
        # No longer on the official list: their service ended (a new session's list leaves out members who did not return).
        for m in members.values():
            if m["ch"] == ch and m["id"] not in listed and m.get("current"):
                old = max((s for s in m.get("terms") or {}), default=session)
                # Dropped during a session with no date given: confirmed on a second day, in case the list was incomplete.
                if old == session and m["d"] not in {r["d"] for r in now} and m.setdefault("missing", today) == today:
                    run.problem(f"{m['name']} ({cname} District {m['d']}) is no longer on the official list; checked again on the next run")
                    continue
                m["current"], m["leader"], m["role"] = False, None, ""
                m["left"] = f"{yr}-01-01" if old < session else m.pop("missing", today)
                if old == session and not m["terms"][session].get("to"):
                    m["terms"][session]["to"] = m["left"]
        dup = [d for d in {r["d"] for r in now} if sum(r["d"] == d for r in now) > 1]
        if dup:
            run.problem(f"the official {cname} list shows two members serving District {', '.join(sorted(dup, key=int))}")
    save_members(run, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"North Carolina members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former", flush=True)
    return members


def update_photos(run: Run, members: dict) -> None:
    """Official portraits: once per member, and again when a new session starts."""
    if run.args.skip_photos:
        return
    from PIL import Image, ImageOps
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    for m in members.values():
        newest = max(m.get("terms") or {}, default="")
        if not m.get("current") or run.out_of_time():
            continue
        if m.get("photo_for") == newest and (photos / f"{m['id']}.jpg").exists():
            continue
        try:
            raw = run.get(f"/Members/MemberImage/{CODE[m['ch']]}/{m['pid']}/Low", binary=True)
            img = ImageOps.fit(Image.open(io.BytesIO(raw)).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.2))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
            (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
            m["photo_for"] = newest
        except Exception as e:      # a missing portrait never stops the update
            print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)


def update_details(run: Run, members: dict) -> None:
    """Office address and committees from each member's pages: new members first, then the oldest read, so
    everyone is read again about once a week."""
    week = (run.today - dt.timedelta(days=6)).isoformat()
    todo = sorted((m for m in members.values() if m.get("current") and (m.get("details_checked") or "") < week),
                  key=lambda m: m.get("details_checked") or "")
    never = sum(1 for m in todo if not m.get("details_checked"))
    todo = todo[:max(never, 30)]
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    done = 0
    for m in todo:
        if run.out_of_time():
            break
        who = f"{CODE[m['ch']]}/{m['pid']}"
        try:
            office = parse_office(run.get(f"/Members/Biography/{who}"))
            com = parse_committees(run.get(f"/Members/Committees/{who}"))
        except FetchError as e:
            print(f"  member pages for {m['name']} could not be read ({e})", flush=True)
            continue
        if office:
            m["office"] = office
        if com is not None:
            m["committees"] = com
            m["details_checked"] = run.today.isoformat()
            done += 1
    print(f"North Carolina: {done} members' offices and committees read", flush=True)


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("last", ""), m["id"]))}, pretty=True)


# ---------------------------------------------------------------- roll calls

def parse_list(page: str) -> list[dict]:
    """Every roll call on a chamber's list."""
    out = []
    for tr in re.findall(r"<tr.*?</tr>", page, re.S):
        c = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(c) != 13 or not text_of(c[0]).isdigit() or not all(text_of(x).isdigit() for x in c[7:13]):
            continue
        # The title and the question share a cell, with a run of spaces between them.
        subject = htmlmod.unescape(re.sub(r"<[^>]+>", " ", c[4]))
        title, _, raw = subject.rpartition("      ") if "      " in subject else ("", "", subject)
        out.append({"n": int(text_of(c[0])), "doc": text_of(c[3]), "title": re.sub(r"\s+", " ", title).strip(), "raw": re.sub(r"\s+", " ", raw).strip(),
                    "date": us_date(text_of(c[5])), "result": text_of(c[6]).upper(),
                    "tot": dict(zip("YNXEA", (int(text_of(x)) for x in c[7:12])))})
    return out


def parse_roll_call(page: str, n: int) -> dict | None:
    """One roll call page; None if it does not show roll call n."""
    i = page.find('<div class="section-sub-title mb-3">')
    body = page[i:page.find("</main", i)] if i >= 0 else ""
    num = re.search(r"Roll Call</span>\s*#(\d+)\s*<", body)
    if not num or int(num.group(1)) != n:
        return None

    def field(label: str) -> str:
        m = re.search(r'<span class="fw-bold">%s:</span>(.*?)</div>' % re.escape(label), body, re.S)
        return text_of(m.group(1)) if m else ""

    head = re.search(r'<span class="fw-bold">\s*(?:<a [^>]*>)?([^<]*?)(?:</a>)?\s*:</span>(.*?)</div>', body, re.S)
    doc = text_of(head.group(1)) if head and head.group(1).strip() != "Vote" else ""
    tot = {}
    for label, code in GROUPS.items():
        v = field(label)
        if v.isdigit():
            tot[code] = int(v)
    out = {"doc": doc, "title": text_of(head.group(2)) if doc else "", "raw": field("Vote"), "result": field("Outcome").upper(),
           "date": us_date(field("Time")), "tot": tot, "names": [], "odd": ""}
    # Groups are headed "Ayes (Democrat)", "Excused Absence (Unaffiliated)"…, each followed by its names.
    for label, names in re.findall(r'<span class="fw-bold">([^<:]+?\([^<)]*\))</span></div>\s*<div class="col-12">(.*?)</div>', body, re.S):
        g = re.match(r"(.+?)\s*\(", text_of(label)).group(1)
        if g not in GROUPS:
            out["odd"] = text_of(label)
            continue
        for x in text_of(names).split(";"):
            if x.strip() and x.strip() != "None":
                out["names"].append((x.strip(), GROUPS[g]))
    return out


def match_name(label: str, ch: str, session: str, date: str, members: dict) -> dict | None:
    """The one member serving on that day whose roll call name this is."""
    name = fold(re.sub(r"\s*\([^)]*\)\s*$", "", label))          # "D. Hall (Speaker)"
    here = [m for m in members.values() if m["ch"] == ch and serving(m, session, date)]
    hits = [m for m in here if fold((m.get("short") or {}).get(session)) == name]
    if not hits:          # the name on the day differs from the name on today's list: surname, or initial and surname
        hits = [m for m in here if fold(m["last"]) == name]
    if not hits:
        hits = [m for m in here if name.endswith(" " + fold(m["last"])) and fold(m["name"]).startswith(name[:-len(fold(m["last"])) - 1].rstrip("."))]
    return hits[0] if len(hits) == 1 else None


def check(rc: dict, row: dict, ch: str, session: str, members: dict) -> tuple[dict, dict, str]:
    """Each member's vote and district on this roll call; problem text if anything does not add up."""
    if not row["date"]:
        return {}, {}, "the official list gives no date for it"
    if rc["odd"]:
        return {}, {}, f"a group of names ({rc['odd']}) is new to this page"
    if (parse_bill(rc["doc"]), rc["date"], rc["result"]) != (parse_bill(row["doc"]), row["date"], row["result"]) or fold(rc["raw"]) != fold(row["raw"]):
        return {}, {}, "the roll call’s page and the official list describe it differently"
    if set(rc["tot"]) != set("YNXEA") or rc["tot"] != row["tot"]:
        return {}, {}, "the totals on the roll call’s page and on the official list differ"
    pos, d, seats = {}, {}, {}
    for label, code in rc["names"]:
        m = match_name(label, ch, session, row["date"], members)
        if not m:
            return {}, {}, f"the name {label} does not match exactly one member serving that day"
        if m["id"] in pos:
            return {}, {}, f"{label} is listed twice"
        dist = m["terms"][session]["d"]
        if dist in seats:
            return {}, {}, f"two members are listed for District {dist}"
        seats[dist] = pos[m["id"]] = code
        d[m["id"]] = dist
    if any(sum(1 for c in pos.values() if c == k) != rc["tot"][k] for k in "YNXEA") or not pos:
        return {}, {}, "the member-by-member votes do not add up to the totals printed on it"
    return pos, d, ""


def full_title(title: str, today_title: str) -> str:
    """The printed title. House titles are cut at 75 characters: completed from today's title when that is the
    same one, otherwise marked as cut."""
    t = title.strip()
    if len(t) >= 73 and not t.endswith((".", "!", "?")) and not t.endswith("-AB"):
        return today_title if today_title and fold(today_title).startswith(fold(t)) else t.rstrip(" /,-") + "…"
    return t


def read_bill_feed(run: Run, yr: int) -> dict:
    """{'HB307': {'title', 'status', 'chapter', 'passed'}} for every bill of the session, or {} if unreadable."""
    try:
        feed = run.get(f"/Legislation/Bills/LastActionByYear/{yr}/All/RSS")
    except FetchError as e:
        run.problem(f"the list of bills could not be read ({e}); kept the saved titles and statuses")
        return {}
    out = {}
    for it in feed.split("<item>")[1:]:
        t, a, link = (re.search(rf"<{k}>(.*?)</{k}>", it, re.S) for k in ("title", "description", "link"))
        if not t or not link or f"/{yr}/" not in link.group(1):
            continue
        label, _, title = text_of(t.group(1)).partition(" - ")
        key = parse_bill(label)
        if key:
            status, chapter = status_words(re.sub(r"^Last action:\s*", "", text_of(a.group(1)) if a else ""))
            out[key] = {"title": htmlmod.unescape(title), "status": status, "chapter": chapter, "passed": bool(chapter) or status.startswith("Adopted: ")}
    if len(out) < 5:
        print(f"  the {yr} list of bills shows {len(out)} bills; kept the saved titles and statuses", flush=True)
        return {}
    return out


def differs(rec: dict, row: dict) -> bool:
    """Has the official list changed since this roll call was read?"""
    return (rec["tot"], rec["date"], rec.get("raw"), rec.get("out"), rec["bill"]) != (row["tot"], row["date"], row["raw"], row["result"], parse_bill(row["doc"]))


def update_votes(run: Run, yr: int, members: dict, meta: dict) -> None:
    session = f"{yr}rs"
    folder = run.dir / "votes" / session
    held, unread = meta.setdefault("held", {}), meta.setdefault("unread", {})
    saved = {}
    for p in sorted(folder.glob("*.json")):
        v = read_json(p, {}) or {}
        if v.get("id"):
            saved[v["ch"], v["seq"]] = v
    today = run.today.isoformat()
    path = lambda ch, n: folder / f"{ch}-{n:05d}.json"  # noqa: E731
    hk = lambda ch, n: f"{session}:{ch}-{n}"  # noqa: E731

    def drop(ch: str, n: int) -> None:
        """Not a roll call this page lists (any more)."""
        path(ch, n).unlink(missing_ok=True)
        saved.pop((ch, n), None)
        held.pop(hk(ch, n), None)
        unread.pop(hk(ch, n), None)

    # ---- the official lists
    lists = {}
    for ch in ("h", "s"):
        cname, have = CONFIG["chambers"][ch]["name"], sum(1 for c, _ in saved if c == ch)
        if yr == session_start(run.today.year) - 2 and not any(m["ch"] == ch and session in (m.get("terms") or {}) for m in members.values()):
            continue          # no member list from that session: its names cannot be matched
        try:
            page = run.get(f"/Legislation/Votes/RollCallVoteHistory/{yr}/{CODE[ch]}")
        except FetchError as e:
            run.problem(f"the {cname} roll call list could not be read ({e}); kept the saved votes")
            continue
        if page_session(page) != yr:
            # Until a new session opens, its address shows the previous session's list.
            if have or run.today >= dt.date(yr, 2, 15):
                run.problem(f"the {cname} roll call list did not show the {yr}-{yr + 1} session; kept the saved votes")
            else:
                print(f"North Carolina {cname}: the {yr}-{yr + 1} session is not on the official site yet", flush=True)
            continue
        rows = parse_list(page)
        if rows and not any(m["ch"] == ch and session in (m.get("terms") or {}) for m in members.values()):
            run.problem(f"no {cname} member list for the {yr}-{yr + 1} session yet; its roll calls are read once there is one")
            continue
        if len(rows) < 0.95 * have:
            run.problem(f"the {cname} roll call list could be read only in part ({len(rows)} roll calls; {have} saved); kept the saved votes")
            continue
        twice = {r["n"] for r in rows if sum(x["n"] == r["n"] for x in rows) > 1}
        unclear = sum(1 for tr in re.findall(r"<tr.*?</tr>", page, re.S) if "<td" in tr) - len(rows) + len(twice)
        if unclear:
            run.problem(f"{unclear} lines of the {cname} roll call list could not be understood; the rest were read")
        lists[ch] = {r["n"]: r for r in rows if r["n"] not in twice}
    if not any(lists.values()):
        return
    feed = read_bill_feed(run, yr)
    bills_path = run.dir / "bills" / f"{session}.json"
    bills = (read_json(bills_path, {}) or {}).get("bills", {})
    title_today = lambda k: (feed.get(k) or bills.get(k) or {}).get("title", "")  # noqa: E731

    # ---- what to read: changed roll calls, new ones (newest first), then each recent vote once more after a week
    changed, new, again = [], [], []
    for ch, rows in lists.items():
        for n, row in rows.items():
            key = parse_bill(row["doc"])
            if (not key and not row["doc"]) or (key and skip_ceremonial(key, row["title"], row["tot"])):
                drop(ch, n)
                continue
            rec = saved.get((ch, n))
            if not rec:
                new.append((ch, n))
            elif differs(rec, row):
                changed.append((ch, n))
            else:
                due = (dt.date.fromisoformat(rec["date"]) + dt.timedelta(days=SECOND_LOOK)).isoformat()
                if rec.get("read", "") < due <= today:
                    again.append((ch, n))
        # A roll call that left the official list, whether shown or held back: its own page decides.
        ours = {n for c, n in saved if c == ch} | {int(k.rsplit("-", 1)[1]) for k in [*held, *unread] if k.startswith(f"{session}:{ch}-")}
        changed += [(ch, n) for n in sorted(ours - set(rows))]
    newest = lambda x: (lists[x[0]][x[1]]["date"], x[1]) if x[1] in lists[x[0]] else ("", x[1])  # noqa: E731
    new.sort(key=newest, reverse=True)
    if run.args.max_new is not None:
        new = new[:run.args.max_new]
    # Pages that failed on an earlier run go last, the longest untried first, so bad pages never keep the rest from being read.
    todo, read, added = sorted(changed + new + again, key=lambda x: (hk(*x) in unread, (unread.get(hk(*x)) or {}).get("tried", ""))), 0, 0

    def entry(ch: str, n: int) -> dict:
        """How a roll call that cannot be shown is listed on the page."""
        row = lists[ch][n]
        return {"since": (held.get(hk(ch, n)) or unread.get(hk(ch, n)) or {}).get("since", today), "ch": ch, "seq": n, "session": session,
                "url": f"{SITE}/Legislation/Votes/RollCallVoteTranscript/{yr}/{CODE[ch]}/{n}",
                "label": f"{CONFIG['chambers'][ch]['name']} roll call {n} on {row['doc']} ({row['date']})", "bill": parse_bill(row["doc"]) or ""}

    for i, (ch, n) in enumerate(todo):
        cname = CONFIG["chambers"][ch]["name"]
        if run.out_of_time():
            left = sum(1 for x in new if x not in saved)
            why = "after repeated failed requests" if run.failures >= MAX_FAILURES else "for today"
            run.problem(f"stopped {why} with {read} roll calls read; {left} new ones are still to read, on the next run")
            break
        src = f"/Legislation/Votes/RollCallVoteTranscript/{yr}/{CODE[ch]}/{n}"
        row, was = lists[ch].get(n), saved.get((ch, n))
        try:
            page = run.get(src)
            rc = parse_roll_call(page, n) if page_session(page) == yr else None
            err = "" if rc else "its official page does not show the roll call"
        except Exception as e:          # one unreadable page never stops the rest
            page, rc, err = "", None, "its official page could not be read"
            print(f"  {cname} roll call {n} could not be read ({type(e).__name__}: {e}); will retry", flush=True)
        if row is None:
            if page and not rc and "No votes found" in page and page_session(page) == yr:
                print(f"  {cname} roll call {n} was withdrawn from the official record", flush=True)
                drop(ch, n)
            elif err:
                unread.setdefault(hk(ch, n), {"since": today})["tried"] = today
            continue
        key = parse_bill(row["doc"])
        if err:          # tried again on the next run; listed on the page if it is still unread on another day
            unread[hk(ch, n)] = {"since": entry(ch, n)["since"], "tried": today, "why": err}
            continue
        read += 1
        unread.pop(hk(ch, n), None)
        pos, d, why = check(rc, row, ch, session, members) if key else ({}, {}, f"the bill number {row['doc']} is not understood")
        if why:
            if hk(ch, n) not in held:
                run.problem(f"{cname} roll call {n} held back: {why}")
            held[hk(ch, n)] = entry(ch, n) | {"why": why}
            path(ch, n).unlink(missing_ok=True)
            saved.pop((ch, n), None)
            continue
        held.pop(hk(ch, n), None)
        act, kind = readable(row["raw"], ch)
        rec = {"id": f"{session}-{ch}-{n}", "ch": ch, "session": session, "seq": n, "date": row["date"], "bill": key, "q": "", "act": act,
               "res": outcome(row["result"], kind), "tot": row["tot"], "title": full_title(rc["title"], title_today(key)), "raw": row["raw"], "out": row["result"],
               "src": SITE + src, "bill_url": bill_url(key, session), "pos": pos, "d": d, "read": today}
        folder.mkdir(parents=True, exist_ok=True)
        write_json(path(ch, n), rec)
        saved[ch, n] = rec
        if not was:
            added += 1
            run.changed.append(rec["id"])
        elif any(was.get(k) != rec[k] for k in ("pos", "res", "tot", "act")):
            print(f"  {cname} roll call {n} was changed in the official record; updated", flush=True)

    # ---- pages that have failed since an earlier day, whether or not they were tried today
    stale = []
    for ch, rows in lists.items():
        for n, row in rows.items():
            u = unread.get(hk(ch, n))
            if not u or u["since"] >= today:
                continue
            if (ch, n) not in saved:
                held[hk(ch, n)] = entry(ch, n) | {"why": u.get("why") or "its official page could not be read"}
            elif differs(saved[ch, n], row):
                stale.append(f"{CONFIG['chambers'][ch]['name']} {n}")
    if stale:
        run.problem(f"the official list has changed for roll calls whose own pages cannot be read, so the site still shows the earlier record: {', '.join(stale[:10])}")

    # ---- titles and statuses of the bills voted on
    for k in {v["bill"] for v in saved.values()}:
        if k in feed:
            bills[k] = feed[k]
        elif k not in bills:
            bills[k] = {"title": max((v for v in saved.values() if v["bill"] == k), key=lambda v: (v["date"], v["seq"]))["title"],
                        "status": "", "chapter": "", "passed": False}
    write_json(bills_path, {"session": session, "checked": today, "bills": dict(sorted(bills.items()))})
    left = sum(1 for x in new if x not in saved)
    if len(lists) < 2:          # a chamber's list was not read: what is left there is as it was
        left = max(left, ((meta.get("sessions") or {}).get(session) or {}).get("left", 1))
    meta.setdefault("sessions", {})[session] = {"checked": today, "votes": len(saved), "left": left}
    print(f"North Carolina {session}: {sum(len(r) for r in lists.values())} roll calls on the official lists, {read} read, {added} new, "
          f"{left} still to read, {sum(1 for k in held if k.startswith(session + ':'))} held back", flush=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = update_members(run)
    meta["notice"] = notice(today, members)
    try:
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; roll calls not read")
        else:
            update_photos(run, members)
            now = session_start(today.year)
            years = sorted({int(s[:4]) for s in args.sessions}) if args.sessions else [now]
            # The session before this one is read until March of the new one, and while any of it is unfinished.
            prev = (meta.get("sessions") or {}).get(f"{now - 2}rs") or {}
            if not args.sessions and (today < dt.date(now, 3, 1) or prev.get("left")
                                               or any(h.get("session") == f"{now - 2}rs" for h in (meta.get("held") or {}).values())):
                years = [now, now - 2]
            for yr in years:
                update_votes(run, yr, members, meta)
            run.failures = 0
            update_details(run, members)
    finally:
        save_members(run, members)
        finish(run, meta)
    return run


def notice(today: dt.date, members: dict) -> str:
    """A note on the page from an election until the new members are shown, in both chambers."""
    yr = session_start(today.year)
    if today.year > yr:          # the second year of a session: the next one's members are elected in November
        vote = dt.date(today.year, 11, 2)
        vote += dt.timedelta(days=(1 - vote.weekday()) % 7)          # the Tuesday after the first Monday
        return (f"Members elected Nov. {vote.day}, {vote.year} take office Jan. 1, {yr + 2}. Until then, this page shows the members of the "
                f"{yr}-{yr + 1} session.") if today > vote else ""
    newest = {ch: max((int(s[:4]) for m in members.values() if m["ch"] == ch and m.get("current") for s in m.get("terms") or {}), default=yr) for ch in "hs"}
    late = [word for ch, word in (("h", "representatives"), ("s", "senators")) if newest[ch] < yr]
    return (f"A new term began Jan. 1, {yr}. This page still shows the {yr - 2}-{yr - 1} {' and '.join(late)}, until the General Assembly’s new official "
            "list can be read.") if late else ""


def public_config(meta: dict) -> dict:
    return {"notice": meta["notice"]} if meta.get("notice") else {}


def finish(run: Run, meta: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
