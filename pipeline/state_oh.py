"""Ohio General Assembly connector for the state legislatures pages.

Official sources. No key is needed; neither site sets a crawl delay, and this page waits 3.5 seconds between requests.

  www.legislature.ohio.gov/legislation/{136}/{hb96}/votes: each bill's and resolution's floor votes, with the date, the
      chamber, the result, the totals and the name of every member who voted yea and nay (passage, concurrence,
      conference reports, votes to override a veto, adoption of resolutions).
  www.legislature.ohio.gov/legislation/{136}/{hb96}/status: the bill's history (what each vote was: "Passed",
      "Concurred in House amendments", "Conference report agreed to", "Item passed notwithstanding objections of the
      Governor"), and whether the governor signed or vetoed it.
  search-prod.lis.state.oh.us/api/v2/general_assembly_{136}/: the Legislature's public data service: every bill and
      resolution with its title and latest version (a new version means a chamber acted on it), the members (district,
      party, leadership) and the House and Senate Journals, whose list of roll calls says which bills were voted on.

The records list only who voted yea and nay. A member serving that day who is on neither list is shown as not voting.
Members who joined or left during a General Assembly are in CHANGES below, with the days they served.

A vote is published when every name on it matches exactly one member serving that day, no one is listed twice, and the
names add up to the totals printed with it. Anything that does not check out is held back, tried again on later runs and
listed on the page.

www.legislature.ohio.gov sends a certificate that names an intermediate certificate it does not send. Browsers fetch it
on their own; Python does not, so it is supplied from pipeline/certs/ (the site is still fully checked).
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import io
import json
import logging
import re
import ssl
import time
import unicodedata
import urllib.parse
from pathlib import Path

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://www.legislature.ohio.gov"
API = "https://search-prod.lis.state.oh.us"
VOTES_TAB = SITE + "/legislation/{ga}/{item}/votes"
STATUS_TAB = SITE + "/legislation/{ga}/{item}/status"
ITEM_PAGE = SITE + "/legislation/{ga}/{item}"
API_GA = API + "/api/v2/general_assembly_{ga}/"
CERT = Path(__file__).resolve().parent / "certs" / "sectigo-public-server-ov-r36.pem"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "OH", "slug": "ohio", "name": "Ohio", "body": "Ohio General Assembly", "capital": "Columbus",
    # 33 Senate districts, each made of three House districts; 99 House districts. One member each.
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 33, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 99,
              "district": "House district"},
    },
    "districts": 132,
    # The 136th General Assembly's terms began Jan. 1, 2025; members elected Nov. 3, 2026 take office Jan. 1, 2027
    # (Ohio Constitution, Article II, Section 2), and the 137th General Assembly convenes Jan. 4, 2027.
    "term": {"start": "2025-01-01", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {},
    "zooms": [
        ["Columbus", [-83.25, 39.85, -82.75, 40.15]],
        ["Cleveland", [-81.95, 41.35, -81.45, 41.62]],
        ["Cincinnati", [-84.75, 39.02, -84.25, 39.32]],
        ["Toledo", [-83.80, 41.53, -83.40, 41.75]],
        ["Akron and Canton", [-81.65, 40.70, -81.25, 41.20]],
        ["Dayton", [-84.40, 39.62, -84.00, 39.90]],
        ["Youngstown", [-80.85, 40.95, -80.52, 41.25]],
    ],
    "words": {"X": "Not voting"},
    "credit": {"h": "Ohio House of Representatives", "s": "Ohio Senate"},          # under each official portrait
    "tally": [["X", "not voting"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/legislation/search",
        "voter_lookup": "https://voterlookup.ohiosos.gov/voterlookup.aspx",
        "boundaries": "https://www.redistricting.ohio.gov/maps",
        "elections": "https://www.ohiosos.gov/elections/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='39'"},
    "about": {
        "sources": "Votes: each bill’s vote record on the <a href=\"https://www.legislature.ohio.gov/\" rel=\"noopener\">Ohio "
                   "Legislature’s website</a>, which lists every member who voted yea and nay, and each bill’s history there. "
                   "Members and bills: the same website and the Legislature’s public data service. District map: the U.S. Census "
                   "Bureau’s copy of the House and Senate districts. Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Ohio has 99 House districts and 33 Senate districts, one member each. Each Senate district is made up of "
                     "three House districts. Use the House and Senate buttons above the map to switch maps.",
        "terms": "<b>Yea / Nay:</b> yes or no. <b>Not voting:</b> serving that day but not listed as voting yea or nay (absent or "
                 "did not vote; the record lists only yeas and nays). <b>Not in office:</b> the member was not serving when the "
                 "vote happened. <b>Concur:</b> agree with the other chamber’s changes. <b>Conference report:</b> the version a "
                 "committee of both chambers wrote to settle their differences. <b>Passed notwithstanding the objections of the "
                 "Governor:</b> a vote to override a veto, which needs three-fifths of the members of each chamber.",
        "listed": "Every vote since January 2025 that the Legislature’s website lists member by member: passage of bills and "
                  "resolutions, concurrence, conference reports and votes to override a veto. Not listed: votes on amendments, "
                  "motions to table and other procedural votes, which are printed only in the House and Senate Journals, and "
                  "committee votes.",
        "who": "Party is shown as the General Assembly lists it.",
    },
}

CODE = {"h": "House", "s": "Senate"}
SEATS = {"h": 99, "s": 33}
PARTY = {"party_democrat_1": "D", "party_republican_1": "R", "party_independent_1": "I"}
ROLES = {"position_h_speaker_1": "Speaker", "position_h_speaker_pro_temp_1": "Speaker Pro Tempore",
         "position_h_maj_flr_leader_1": "Majority Floor Leader", "position_h_min_leader_1": "Minority Leader",
         "position_h_maj_whip_1": "Majority Whip", "position_h_min_whip_1": "Minority Whip",
         "position_s_president_1": "Senate President", "position_s_pres_pro_temp_1": "President Pro Tempore",
         "position_s_maj_flr_leader_1": "Majority Floor Leader", "position_s_min_leader_1": "Minority Leader",
         "position_s_maj_whip_1": "Majority Whip", "position_s_min_whip_1": "Minority Whip"}
DELAY = 3.5
PHOTO_SIZE = (208, 256)
DIRECTORY = {"h": "https://ohiohouse.gov/members/directory", "s": "https://ohiosenate.gov/members/directory"}
BUDGET_MINUTES = 20
JOB_MINUTES = 95
PROCESS_START = time.monotonic()
MAX_FAILURES = 4
PAGES_PER_RUN = 250
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
FIRST_GA = 136
FLOOR = ("Passed", "Failed", "Adopted", "Not Adopted", "Rejected")
KEY_STEP = re.compile(r"\b(Passage|Adoption|Concurrence|Conference report|Veto override)\b")
AMEND = re.compile(r"^Amendment\b")
RAW_VERSION = 1

# Members who joined or left during a General Assembly: (General Assembly, chamber, district, last name) -> first and
# last day served. Dates from the House and Senate resolutions that filled each seat, the members' resignations and the
# chambers' own announcements. Where only the month of leaving is known, the last day is the end of the month; no
# session met in between, so no vote depends on it.
CHANGES = {
    (136, "s", "29", "Timken"): ("2025-01-29", None),              # elected by the Senate to fill the seat, sworn in Jan. 29, 2025
    (136, "h", "95", "Jones"): (None, "2025-05-31"),                # resigned effective June 1, 2025
    (136, "h", "95", "Moore"): ("2025-06-18", None),                # elected by the House effective June 18, 2025
    (136, "h", "26", "Denson"): (None, "2025-08-08"),               # resigned effective Aug. 8, 2025
    (136, "h", "26", "Bryant Bailey"): ("2025-10-01", None),        # sworn in Oct. 1, 2025
    (136, "s", "13", "Manning"): (None, "2026-07-31"),              # resigned to join the court of appeals (letter of July 31, 2026)
    (136, "h", "66", "Ray"): (None, "2026-09-14"),
    (136, "h", "66", "Hutson"): ("2026-09-30", None),               # elected by the House Sept. 30, 2026
    (136, "h", "89", "Swearingen"): (None, "2026-10-31"),           # resigned in October 2026
    (136, "h", "89", "Stidham"): ("2026-11-10", None),              # elected by the House Nov. 10, 2026
}

# Votes whose bill page and Journal disagree, held back with the reason shown on the page (vote id -> reason). Checked by
# hand against the House or Senate Journal of that day.
DISAGREE = {
    "2025rs-s-hb519-20260930": "the Senate Journal of Sept. 30, 2026 records the bill’s passage as 26 to 5, while the "
                               "bill’s vote page shows 31 to 1; the Journal has no 31-1 roll call that day",
}


def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def name_key(s: str) -> str:
    """'Willis E. Blackshear, Jr. (D)' -> 'willis e blackshear jr'."""
    return re.sub(r"[^a-z0-9 ]", "", fold(re.sub(r"\s*\([A-Z]\)\s*$", "", s or "").replace("-", " ")))


def squeeze(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def cell(s: str) -> str:
    return squeeze(htmllib.unescape(re.sub(r"<[^>]+>", " ", s or "")))


def ap(iso: str) -> str:
    return f"{MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}, {iso[:4]}" if iso else ""


def ga_of(year: int) -> int:
    return FIRST_GA + (year - 2025) // 2


def first_year(ga: int) -> int:
    return 2025 + (ga - FIRST_GA) * 2


def session_of(ga: int) -> str:
    """The 136th General Assembly (2025-2026) -> '2025rs'. Bills are numbered through a General Assembly."""
    return f"{first_year(ga)}rs"


def iso(mdy: str) -> str:
    m = re.fullmatch(r"\s*(\d{1,2})-(\d{1,2})-(\d{4})\s*", mdy or "")
    return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else ""


# ---------------------------------------------------------------- bills

KINDS = ["HCR", "SCR", "HJR", "SJR", "HB", "SB", "HR", "SR"]


def parse_bill(text: str):
    """'HB 96', 'H.B. 96', 'H. B. No. 96', 'Am. Sub. H. B. No. 96', 'hb96' -> 'HB96'."""
    t = re.sub(r"\b(AM|SUB|AM\.\s*SUB)\.?\s+", "", (text or "").upper())
    t = re.sub(r"\bNO\.?\s*(?=\d)", "", t)          # before the dots go, or 'H. B. No. 96' runs together as 'HBNO96'
    t = re.sub(r"(?<=[A-Z])\.\s*", "", t)
    m = re.fullmatch(r"\s*(" + "|".join(KINDS) + r")\s*0*(\d{1,4})\s*", t)
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key or ""


def bill_url(key: str, session: str) -> str:
    return ITEM_PAGE.format(ga=ga_of(int(session[:4])), item=(key or "").lower())


SESSION_HINT = "a year like 2027 (Ohio numbers its bills through each two-year General Assembly: 2025 for 2025-2026)"
BILL_EXAMPLES = "HB 96, SB 1, HJR 1, SCR 3, HR 244"


def highlight_session(value, added: dt.date) -> str | None:
    v = str(value or "").strip().lower()
    if not v:
        return session_of(ga_of(added.year))
    m = re.fullmatch(r"(\d{4})(rs)?", v)
    return session_of(ga_of(int(m.group(1)))) if m else None


def vote_session(year: str) -> str | None:
    m = re.fullmatch(r"(\d{4})", str(year).strip())
    return session_of(ga_of(int(m.group(1)))) if m else None


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def district_name(ch: str, d: str) -> str:
    return f"{CODE[ch]} District {int(d)}"


# ---------------------------------------------------------------- requests

class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.last = -99.0
        self.failures = 0
        self.requests = 0
        self.pages = 0
        self.dir = data / "states" / "oh"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []
        self.ctx = ssl.create_default_context()
        if CERT.exists():
            self.ctx.load_verify_locations(cafile=str(CERT))

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Ohio): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, binary: bool = False):
        if self.failures >= MAX_FAILURES:
            raise FetchError("the Ohio Legislature's websites did not answer earlier in this run")
        wait = self.last + DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            self.requests += 1
            out = fetch(url, timeout=120, tries=2, binary=binary, context=self.ctx)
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
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures >= MAX_FAILURES or self.pages >= PAGES_PER_RUN)


# ---------------------------------------------------------------- pages

def parse_votes_tab(page: str) -> list | None:
    """A Votes tab -> [{'date', 'ch', 'result', 'Y', 'N', 'yeas': [names], 'nays': [names]}], newest first as listed."""
    if "legislation-votes-table" not in page:
        return [] if re.search(r"No votes|no votes", page) or "legislation-tabs" in page else None
    body = page.split("legislation-votes-table", 1)[1]
    out = []
    for r in re.split(r'<tr>\s*<th class="date-cell"', body)[1:]:
        date = re.search(r"<span>\s*([\d-]+)\s*</span>", r)
        chamber = re.search(r'chamber-cell">\s*<span>\s*([^<]*?)\s*</span>', r)
        result = re.search(r'result-cell">\s*([^<]*?)\s*<', r)
        counts = dict(re.findall(r'vote-count-column">\s*(Yeas|Nays):\s*(\d+)\s*<', r))
        if not (date and chamber and result and "Yeas" in counts and "Nays" in counts):
            return None
        lists = {"Yeas": [], "Nays": []}
        parts = re.split(r"<h3>\s*([^<]*?)\s*</h3>", r)
        for i in range(1, len(parts), 2):
            if parts[i] in lists:
                section = parts[i + 1].split("</table>", 1)[0]          # this list's own table
                lists[parts[i]] = [cell(x) for x in re.findall(r"<td>\s*<div>\s*(?:<a [^>]*>|<span>)(.*?)</(?:a|span)>", section, re.S)]
        links = {name_key(cell(n)): u for u, n in re.findall(r'<a href="(https://(?:www\.)?ohio(?:house|senate)\.gov/members/[^"]+)"[^>]*>(.*?)</a>', r)}
        out.append({"date": iso(date.group(1)), "ch": "h" if chamber.group(1).lower() == "house" else "s" if chamber.group(1).lower() == "senate" else "",
                    "result": squeeze(result.group(1)), "Y": int(counts["Yeas"]), "N": int(counts["Nays"]),
                    "yeas": lists["Yeas"], "nays": lists["Nays"], "links": links})
    return out


def parse_status_tab(page: str) -> list | None:
    if "legislation-status-table" not in page:
        return None
    body = page.split("legislation-status-table", 1)[1].split("</table>", 1)[0]
    out = []
    for r in re.findall(r"<tr>(.*?)</tr>", body, re.S):
        cells = [cell(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)]
        if len(cells) >= 3 and iso(cells[0]):
            out.append({"date": iso(cells[0]), "ch": {"House": "h", "Senate": "s"}.get(cells[1], ""), "action": cells[2],
                        "committee": cells[3] if len(cells) > 3 else ""})
    return out


NOT_FLOOR = re.compile(r"^(Introduced|Referred|Re-referred|Reported|Conference managers|Insist|Sent To The Governor|Signed|"
                       r"Veto receipt|line item veto|Effective|Filed|Withdrawn|Recalled|Rereferred|Informally passed|"
                       r"Removed|Added|Messaged|Received)", re.I)


def describe(row: dict, status: list) -> tuple[str, str, str]:
    """(question, step, result) for a vote: the bill history's floor action that day in that chamber, if there is one."""
    acts = [s["action"] for s in status if s["date"] == row["date"] and s["ch"] == row["ch"] and not NOT_FLOOR.match(s["action"])
            and "without objection" not in s["action"].lower()]          # no roll call is taken on those
    q = acts[0] if len(set(acts)) == 1 else ""          # two votes the same day on the same step share its wording
    low = q.lower()
    if "notwithstanding" in low:
        act = "Veto override"
    elif "conference report" in low:
        act = "Conference report"
    elif "concur" in low:
        act = "Concurrence"
    elif "reconsider" in low:
        act = "Reconsideration"
    elif "adopt" in low or (not q and row["result"] in ("Adopted", "Not Adopted")):          # "Resolution Adopted"
        act = "Adoption"
    elif low.startswith("passed") or not q:
        act = "Passage"
    else:
        act = ""
    if not q:
        q = {"Passage": "Passage", "Adoption": "Adoption"}.get(act, "")
    res = {"Not Adopted": "Rejected"}.get(row["result"], row["result"])
    if act == "Concurrence":
        res = "Concurred" if row["result"] == "Passed" else "Rejected" if row["result"] == "Failed" else res
    elif act == "Conference report":
        res = "Adopted" if row["result"] in ("Passed", "Adopted") else "Rejected" if row["result"] in ("Failed", "Not Adopted") else res
    if act == "Veto override":
        res = "Overridden" if row["result"] == "Passed" else "Sustained" if row["result"] == "Failed" else res
    return q, act, res


def bill_status(status: list) -> dict:
    acts = [s["action"].lower() for s in status]
    if any("notwithstanding" in a for a in acts) and not any("item passed" in a for a in acts):
        return {"status": "Became law over the governor’s veto", "passed": True, "over": True}
    if any(a.startswith("signed by the governor") for a in acts):
        line = any("line item veto" in a for a in acts)
        return {"status": "Signed by the governor" + (" (with items vetoed)" if line else ""), "passed": True, "over": True}
    if any(a.startswith("veto receipt") or a.startswith("vetoed") for a in acts):
        return {"status": "Vetoed by the governor", "passed": True, "over": True}
    if any("without signature" in a for a in acts):
        return {"status": "Became law without the governor’s signature", "passed": True, "over": True}
    if any(a.startswith("filed with the secretary of state") for a in acts):
        return {"status": "Filed with the Secretary of State", "passed": True, "over": True}
    if any(a.startswith("sent to the governor") for a in acts):
        return {"status": "Sent to the governor", "passed": True, "over": False}
    if status:
        s = status[0]
        where = f"{CODE[s['ch']]}: " if s["ch"] else ""
        return {"status": f"{where}{s['action']} ({ap(s['date'])})", "passed": False, "over": False}
    return {"status": "", "passed": False, "over": False}


# ---------------------------------------------------------------- members

def update_members(run: Run, ga: int, meta: dict, links: dict) -> dict:
    """The members of a General Assembly from the data service, with the days each served."""
    path = run.dir / "members.json"
    saved = {m["id"]: m for m in (read_json(path, {}) or {}).get("members", [])}
    try:
        rows = json.loads(run.get(API_GA.format(ga=ga) + "legislators/"))
    except (FetchError, ValueError) as e:
        if ga > FIRST_GA and "HTTP 404" in str(e):
            print(f"  Ohio: the {ga}th General Assembly's members are not listed yet", flush=True)
        else:
            run.problem(f"the member list could not be read ({e}); kept the saved members")
        return saved
    start, end = f"{first_year(ga)}-01-01", f"{first_year(ga) + 1}-12-31"
    past = run.today.isoformat() > end
    if ga == ga_of(run.today.year):
        for ch, body in (("h", "House"), ("s", "Senate")):
            roster_check.listed(run, ch, [(int(r["district"]), r["displayname"]) for r in rows if r.get("active") and r.get("chamber") == body and r.get("displayname")
                                          and str(r.get("district", "")).isdigit() and not re.match(r"(rep|sen)_district_", r.get("lpid") or "")])
    known = any(t.get("ga") == ga for m in saved.values() for t in m.get("terms", []))
    members = dict(saved)
    # A leadership post is shown only when one member holds it (the data service files assistant whips as whips).
    held_by = {}
    for r in rows:
        if r.get("active") and r.get("displayname"):
            held_by[r.get("position")] = held_by.get(r.get("position"), 0) + 1
    for r in rows:
        lpid = r.get("lpid") or ""
        if not r.get("displayname") or re.match(r"(rep|sen)_district_", lpid):
            continue          # a vacant seat
        ch = "h" if r.get("chamber") == "House" else "s" if r.get("chamber") == "Senate" else ""
        if not ch or not str(r.get("district", "")).isdigit():
            continue
        d = str(int(r["district"]))
        last = re.sub(r",\s*[A-Z]\.$", "", squeeze(r.get("lastname")))
        frm, to = CHANGES.get((ga, ch, d, last), (None, None))
        old = members.get(lpid) or {}
        had = next((t for t in old.get("terms", []) if t.get("ga") == ga), None)
        if not r.get("active") and not to and not past:
            to = (had or {}).get("to") or run.today.isoformat()
            run.problem(f"{r['displayname']} ({CODE[ch]} District {d}) is no longer listed as serving; counted to {ap(to)} until "
                        f"the last day is added to CHANGES in pipeline/state_oh.py")
        if not frm and known and not had:
            # A member who joined after the first load: counted from the day first listed until the day sworn in is added.
            frm = run.today.isoformat()
            run.problem(f"{r['displayname']} ({CODE[ch]} District {d}) is newly listed; counted from {ap(frm)} until the day "
                        f"sworn in is added to CHANGES in pipeline/state_oh.py")
        elif not frm and had and had["from"] != start:
            frm = had["from"]
        term = {"d": d, "from": frm or start, "to": to or (end if past else None), "ga": ga}
        terms = [t for t in old.get("terms", []) if t.get("ga") != ga] + [term]
        terms.sort(key=lambda t: t["from"])
        current = term["to"] is None and ga == ga_of(run.today.year)
        m = {"id": lpid, "ch": ch, "name": squeeze(r["displayname"]), "last": last, "first": squeeze(r.get("firstname")),
             "party": PARTY.get(r.get("party"), (r.get("party") or "")[6:7].upper()), "d": d, "current": current,
             "terms": terms, "since": terms[0]["from"], "since_exact": bool(CHANGES.get((first_ga(terms), ch, d, last), (None,))[0]), "url": links.get(name_key(r["displayname"])) or old.get("url")
             or ("https://ohiohouse.gov/members" if ch == "h" else "https://ohiosenate.gov/senators")}
        if ROLES.get(r.get("position")) and held_by.get(r.get("position")) == 1:
            m["role"] = ROLES[r["position"]]
        if not current:
            m["left"] = terms[-1]["to"]
        m["first_seen"] = old.get("first_seen") or run.today.isoformat()
        for k in ("photo_src", "photo_saved"):
            if old.get(k):
                m[k] = old[k]
        members[lpid] = m
    return members


def first_ga(terms: list) -> int:
    return min(t.get("ga", FIRST_GA) for t in terms) if terms else FIRST_GA


def serving(members: dict, ch: str, day: str) -> list:
    return [m for m in members.values() if m["ch"] == ch and any(t["from"] <= day and (t["to"] is None or day <= t["to"])
                                                                 for t in m["terms"])]


# ---------------------------------------------------------------- which bills to read

def journal_items(text: str) -> set:
    """The bills and resolutions a Journal shows a roll call on: the last one named before each 'yeas and nays'."""
    out = set()
    refs = [(m.start(), m.group(0)) for m in re.finditer(r"(?:Am\.\s*)?(?:Sub\.\s*)?([HS])\.\s*(B|R|C\.\s*R|J\.\s*R)\.\s*No\.\s*\d+", text)]
    for m in re.finditer(r"yeas and nays were taken", text):
        before = [r for pos, r in refs if pos < m.start()]
        if before:
            k = parse_bill(before[-1])
            if k:
                out.add(k.lower())
    return out


def pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages)


def items_to_read(run: Run, ga: int, raw: dict, meta: dict) -> tuple[list, dict]:
    """Bills and resolutions whose votes may have changed: those with a new version since they were last read (a chamber
    acted on them), and those a Journal not yet read shows a roll call on (a vote that changed no version: a bill passed
    without amendment keeps its "As Introduced" version, a failed vote, a veto override). Every Journal is read once,
    the first load included. Returns (items, titles)."""
    titles, wanted = {}, []
    try:
        listing = json.loads(run.get(API_GA.format(ga=ga) + "legislation/"))
    except (FetchError, ValueError) as e:
        if ga > FIRST_GA and "HTTP 404" in str(e):
            print(f"  Ohio: the {ga}th General Assembly's bills are not listed yet", flush=True)
        else:
            run.problem(f"the list of bills could not be read ({e}); kept the saved votes")
        return [], {}
    for x in listing:
        item = (x.get("number") or "").lower()
        if not parse_bill(item):
            continue
        titles[item] = squeeze(x.get("short_title"))
        ver = f"{x.get('version')}|{x.get('revno')}"
        have = raw.get(item)
        if (x.get("version") or "").lower() != "as introduced" and (not have or have.get("ver") != ver):
            wanted.append(item)
        raw.setdefault(item, {})["ver_now"] = ver
    seen = meta.setdefault("journals_read", {}).setdefault(str(ga), [])
    for ch in ("house", "senate"):
        try:
            jl = json.loads(run.get(API_GA.format(ga=ga) + f"journals/{ch}/"))
        except (FetchError, ValueError) as e:
            run.problem(f"the {ch} journal list could not be read ({e})")
            continue
        for j in sorted(jl, key=lambda j: j.get("date", "")):
            key = f"{ch}:{j.get('date')}:{j.get('revno')}"
            if key in seen or not j.get("pdf_download_link"):
                continue
            if run.out_of_time():
                break
            try:
                items = journal_items(pdf_text(run.get(API + j["pdf_download_link"], binary=True)))
            except (FetchError, Exception) as e:          # a Journal that cannot be read is tried again next run
                print(f"  the {ch} journal of {j.get('date')} could not be read ({e})", flush=True)
                continue
            for it in sorted(items):
                if it not in wanted:
                    wanted.append(it)
            seen.append(key)
    return wanted, titles


# ---------------------------------------------------------------- votes

def update_votes(run: Run, ga: int, raw: dict, titles: dict, members: dict, meta: dict) -> None:
    session = session_of(ga)
    vdir = run.dir / "votes" / session
    vdir.mkdir(parents=True, exist_ok=True)
    bills = {}
    held = {k: h for k, h in (meta.get("held") or {}).items() if h.get("session") != session}
    written = set()
    for item, rec in sorted(raw.items()):
        if item.startswith("_") or "rows" not in rec:
            continue
        key = parse_bill(item)
        status = rec.get("status") or []
        bills[key] = {"title": titles.get(item) or rec.get("title", ""), "url": ITEM_PAGE.format(ga=ga, item=item)} | bill_status(status)
        rows = [r for r in rec["rows"] if r["result"] in FLOOR]
        for r in [r for r in rows if r["ch"] in SEATS and r["Y"] + r["N"] <= SEATS[r["ch"]] // 2]:
            # Fewer votes than a quorum (a majority of the members): a committee vote, or a resolution filling a vacancy,
            # on which only the members of the departing member's party vote (HR 244, 2025). Neither is a vote of the
            # whole chamber.
            print(f"  Ohio: left out a {r['Y']}-{r['N']} vote on {bill_label(key)} of {r['date']} (fewer votes than a quorum)", flush=True)
            rows.remove(r)
        count = {}
        for r in sorted(rows, key=lambda r: r["date"]):
            k = (r["ch"], r["date"])
            count[k] = count.get(k, 0) + 1
            vid = f"{session}-{r['ch']}-{item}-{r['date'].replace('-', '')}" + (f"-{count[k]}" if count[k] > 1 else "")
            p = vdir / f"{vid}.json"
            src = VOTES_TAB.format(ga=ga, item=item)
            label = f"{CODE.get(r['ch'], '?')} vote on {bill_label(key)}, {ap(r['date'])}"
            why = DISAGREE.get(vid, "")
            if not why and r["ch"] not in ("h", "s"):
                why = "the record does not say which chamber voted"
            pool = serving(members, r["ch"], r["date"]) if not why else []
            by = {}
            for m in pool:
                by.setdefault(name_key(m["name"]), []).append(m)
            pos, d = {}, {}
            for code, names, total in (("Y", r["yeas"], r["Y"]), ("N", r["nays"], r["N"])):
                if why:
                    break
                if len(names) != total:
                    why = f"the record lists {len(names)} names under {'Yeas' if code == 'Y' else 'Nays'} but prints {total}"
                    break
                for n in names:
                    found = by.get(name_key(n), [])
                    if len(found) != 1:
                        why = f"the record names {n}, who could not be matched to one member serving that day"
                        break
                    if found[0]["id"] in pos:
                        why = f"{found[0]['name']} is listed twice"
                        break
                    pos[found[0]["id"]], d[found[0]["id"]] = code, found[0]["d"]
            if not why and len(pool) > SEATS[r["ch"]]:
                why = f"{len(pool)} members would be serving that day, more than the {SEATS[r['ch']]} seats"
            if why:
                held[vid] = {"session": session, "ch": r["ch"] or "h", "seq": count[k], "url": src, "why": why, "label": label}
                if p.exists():
                    p.unlink()
                continue
            for m in pool:
                if m["id"] not in pos:
                    pos[m["id"]], d[m["id"]] = "X", m["d"]
            q, act, res = describe(r, status)
            notes = []
            if act == "Veto override":
                need = -(-SEATS[r["ch"]] * 3 // 5)
                notes.append(f"Overriding a veto needs three-fifths of the members: {need} of {SEATS[r['ch']]}.")
            v = {"id": vid, "ch": r["ch"], "session": session, "seq": count[k], "date": r["date"], "time": "", "bill": key, "bills": [],
                 "q": q, "act": act, "res": res,
                 "tot": {"Y": r["Y"], "N": r["N"], "X": sum(c == "X" for c in pos.values()), "E": 0, "A": 0},
                 "src": src, "pos": pos, "d": d, "note": " ".join(notes)}
            old = read_json(p, None)
            if old != v:
                write_json(p, v)
                if old is None:
                    run.changed.append(vid)
            written.add(vid)
    for p in vdir.glob("*.json"):
        if p.stem not in written and p.stem not in held:
            p.unlink()
    meta["held"] = held
    write_json(run.dir / "bills" / f"{session}.json", {"bills": dict(sorted(bills.items()))}, pretty=True)
    print(f"Ohio {session}: {len(written)} votes saved, {sum(1 for h in held.values() if h['session'] == session)} held back", flush=True)


# ---------------------------------------------------------------- the run

def read_items(run: Run, ga: int, raw: dict, items: list) -> None:
    for item in items:
        if run.out_of_time():
            print(f"  Ohio: {len([i for i in items if raw.get(i, {}).get('ver') != raw.get(i, {}).get('ver_now')])} bills left for the next run",
                  flush=True)
            return
        try:
            votes = parse_votes_tab(run.get(VOTES_TAB.format(ga=ga, item=item)))
            run.pages += 1
            if votes is None:
                run.problem(f"the votes of {bill_label(parse_bill(item))} could not be read")
                continue
            rec = raw.setdefault(item, {})
            rec["rows"] = [{k: v for k, v in r.items() if k != "links"} for r in votes]
            for r in votes:
                raw.setdefault("_links", {}).update(r["links"])
            if any(r["result"] in FLOOR for r in votes):
                status = parse_status_tab(run.get(STATUS_TAB.format(ga=ga, item=item)))
                run.pages += 1
                if status is None:
                    run.problem(f"the history of {bill_label(parse_bill(item))} could not be read")
                    continue
                rec["status"] = status
            rec["ver"] = rec.get("ver_now")
            rec["read"] = run.today.isoformat()
        except FetchError as e:
            if "HTTP 404" in str(e):
                continue
            raise


def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = {}
    try:
        gas = list(range(FIRST_GA, ga_of(today.year) + 1))
        if getattr(args, "sessions", None):
            gas = sorted({ga_of(int(s[:4])) for s in args.sessions})
        for ga in gas:
            session = session_of(ga)
            rpath = run.dir / "raw" / f"{session}.json"
            raw = read_json(rpath, {}) or {}
            if raw.get("_version") != RAW_VERSION:
                raw = {"_version": RAW_VERSION}
            done = ga < ga_of(today.year) and today.isoformat() > f"{first_year(ga) + 2}-03-31" and raw.get("_first_load_done")
            items, titles = ([], {}) if done else items_to_read(run, ga, raw, meta)
            if titles:
                for it, t in titles.items():
                    if it in raw:
                        raw[it]["title"] = t
            try:
                read_items(run, ga, raw, items)
            finally:
                members = update_members(run, ga, meta, raw.get("_links") or {}) or members
                if not run.out_of_time():
                    raw["_first_load_done"] = True
                rpath.parent.mkdir(parents=True, exist_ok=True)
                write_json(rpath, raw)
            update_votes(run, ga, raw, titles or {i: r.get("title", "") for i, r in raw.items() if not i.startswith("_")}, members, meta)
        if members and not args.skip_photos:
            update_photos(run, members, meta)
    except FetchError as e:
        run.problem(f"the Legislature's website could not be read ({e}); kept the saved votes")
    finally:
        if members and not any(m.get("current") for m in members.values()):
            # A new General Assembly whose members are not listed yet: keep showing the last one's.
            latest = max(t.get("ga", FIRST_GA) for m in members.values() for t in m["terms"])
            for m in members.values():
                t = m["terms"][-1]
                if t.get("ga") == latest and t["to"] == f"{first_year(latest) + 1}-12-31":
                    m["current"] = True
                    m.pop("left", None)
            meta["members_ga"] = latest
        elif members:
            meta["members_ga"] = max(t.get("ga", FIRST_GA) for m in members.values() if m.get("current") for t in m["terms"])
        if members:
            write_json(run.dir / "members.json", {"checked": today.isoformat(),
                                                  "members": [members[k] for k in sorted(members)]}, pretty=True)
        finish(run, meta, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Ohio members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{sum(1 for m in members.values() if not m.get('current'))} former; {run.requests} requests", flush=True)
    return run


def directory_photos(page: str, base: str) -> dict:
    """A House or Senate member directory -> {district: (name, portrait address)}."""
    out = {}
    for block in page.split('class="media-container')[1:]:
        name = re.search(r'media-overlay-caption-text-line-1">\s*([^<]+?)\s*<', block)
        dist = re.search(r"District\s+(\d+)", block)
        img = re.search(r"background-image:url\(([^)]+?\.jpe?g)\)", block, re.I)
        if name and dist and img:
            out[str(int(dist.group(1)))] = (squeeze(htmllib.unescape(name.group(1))), urllib.parse.urljoin(base, img.group(1).strip("'\" ")))
    return out


def update_photos(run: Run, members: dict, meta: dict) -> None:
    """Each current member's official portrait from the House and Senate member directories (read once a week), saved
    again when its address changes. A directory entry is used only when its district and last name match the member."""
    week = (run.today - dt.timedelta(days=7)).isoformat()
    cur = [m for m in members.values() if m.get("current")]
    missing = any(not (run.dir / "photos" / f"{m['id']}.jpg").exists() for m in cur)
    if not missing and (meta.get("photos_checked") or "") > week:
        return
    for ch, url in DIRECTORY.items():
        try:
            found = directory_photos(run.get(url), url)
        except FetchError as e:
            print(f"  Ohio {CODE[ch]} directory could not be read ({e}); portraits tried again on the next run", flush=True)
            continue
        for m in cur:
            if m["ch"] != ch or m["d"] not in found:
                continue
            name, src = found[m["d"]]
            if re.sub(r"[^a-z]", "", fold(m["last"])) not in re.sub(r"[^a-z]", "", fold(name)):
                print(f"  Ohio {CODE[ch]} directory lists {name} for District {m['d']}, not {m['name']}; portrait not changed", flush=True)
                continue
            m["photo_src"] = src
    for m in sorted(cur, key=lambda m: m["id"]):
        src = m.get("photo_src", "")
        if src and (m.get("photo_saved") != src or not (run.dir / "photos" / f"{m['id']}.jpg").exists()):
            if save_photo(run, m, src):
                m["photo_saved"] = src
    meta["photos_checked"] = run.today.isoformat()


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


def public_config(meta: dict) -> dict:
    out = {"dnames": meta.get("dnames", {}), "memberLink": {"h": "House page", "s": "Senate page"}}
    day = (meta.get("last_checked") or "")[:10]
    if day and day < "2027-01-01":
        out["notice"] = ("Ohio’s 137th General Assembly, elected Nov. 3, 2026, takes office Jan. 1, 2027. Until then this page shows "
                         "the members of the 136th General Assembly.")
    elif day and meta.get("members_ga", FIRST_GA) < ga_of(int(day[:4])):
        out["notice"] = (f"Ohio’s {ga_of(int(day[:4]))}th General Assembly took office Jan. 1, {first_year(ga_of(int(day[:4])))}. The "
                         f"Legislature’s member list still shows the members of the {meta.get('members_ga', FIRST_GA)}th, so this page "
                         "does too until it changes.")
    return out


def finish(run: Run, meta: dict, members: dict) -> None:
    names = {f"h{i}": district_name("h", str(i)) for i in range(1, 100)} | {f"s{i}": district_name("s", str(i)) for i in range(1, 34)}
    meta["dnames"] = dict(sorted(names.items()))
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
