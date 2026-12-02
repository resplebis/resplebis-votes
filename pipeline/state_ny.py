"""New York State Legislature connector for the state legislatures pages.

Official sources:

  Senate      the New York State Senate's Open Legislation service (legislation.nysenate.gov/api/3),
              which needs a free key (GitHub secret NY_OPENLEG_API_KEY, sent only to that service and
              never printed): every member of the session in both houses with the short name used on
              roll calls and the district, every bill's title, status and actions, and each Senate
              floor vote with every senator's vote.
  Assembly    the Assembly's own website (nyassembly.gov), which has no data service: its bill search
              lists the bills voted on each floor session day, and each bill's page lists each Assembly
              floor vote with the totals and every member's vote. Member contact details and portraits
              come from its member directory.

A roll call is published only when every name on it is matched to one member of that house and the
member-by-member votes add up to the totals the Legislature gives for it. Anything else is held back,
retried on later runs and listed on the page. Party is not shown: neither source lists it, and New York
candidates can run on several party lines.
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request

from common import FetchError, fetch, read_json, write_json

API = "https://legislation.nysenate.gov/api/3"
ASM = "https://nyassembly.gov"
SENATE_SITE = "https://www.nysenate.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"
KEY_NAME = "NY_OPENLEG_API_KEY"

CONFIG = {
    "st": "NY", "slug": "new-york", "name": "New York", "body": "New York State Legislature", "capital": "Albany",
    # 150 Assembly and 63 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 63, "district": "Senate district"},
        "h": {"name": "Assembly", "member": "Assembly member", "short": "Asm.", "seats": 150, "district": "Assembly district"},
    },
    "districts": 150,
    # The 2025-2026 session, and the 2027-2028 session (members elected Nov. 3, 2026 take office Jan. 1, 2027).
    "term": {"start": "2026-11-04", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    # A bill passes with a majority of the members elected to each house (N.Y. Const. art. III, sec. 14).
    "majority": {"h": 76, "s": 32},
    "zooms": [
        ["New York City", [-74.26, 40.49, -73.70, 40.92]],
        ["Long Island", [-73.80, 40.55, -71.85, 41.20]],
        ["Hudson Valley", [-74.40, 40.90, -73.45, 42.00]],
        ["Capital Region", [-74.30, 42.40, -73.35, 43.10]],
        ["Western New York", [-79.25, 42.70, -77.30, 43.40]],
    ],
    "words": {"X": "Not voting", "E": "Excused", "A": "Absent"},
    "tally": [["X", "not voting"], ["E", "excused"], ["A", "absent"]],
    "page": {"VOTE": "roll call"},
    "links": {
        "official": SENATE_SITE + "/legislation",
        "member": "{url}",
        "bill": SENATE_SITE + "/legislation/bills/{session}/{bill}",
        "voter_lookup": "https://voterlookup.elections.ny.gov/",
        "boundaries": "https://latfor.state.ny.us/",
        "elections": "https://elections.ny.gov/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='36'"},
    "about": {
        "sources": "Senate votes, members of both houses, and bills: the New York State Senate’s <a href=\"https://legislation.nysenate.gov/\" "
                   "rel=\"noopener\">Open Legislation</a> service. Assembly votes, and Assembly members’ contact details and photos: the "
                   "<a href=\"https://nyassembly.gov/\" rel=\"noopener\">New York State Assembly</a>’s website. District map: the U.S. Census "
                   "Bureau’s copy of New York’s Assembly and Senate districts. Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "Assembly and Senate districts",
        "districts": "New York has 150 Assembly districts and 63 Senate districts. They are drawn separately, so an Assembly district and the "
                     "Senate district with the same number are different places. Your address has one Assembly member and one senator. Use the "
                     "buttons above the map to switch maps. Near a district line, the State Board of Elections’ "
                     "<a href=\"https://voterlookup.elections.ny.gov/\" rel=\"noopener\">voter lookup</a> shows the districts on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded yes or no (in the Senate, a yes “with reservations” counts as yes). <b>Excused</b>, <b>Absent</b> "
                 "and <b>Not voting:</b> as recorded on the roll call. <b>Not in office:</b> the member was not serving when the vote happened. "
                 "A bill passes with a majority of the members elected: 76 votes in the Assembly, 32 in the Senate. Outcomes are as recorded "
                 "in the bill’s official actions.",
        "listed": "Every floor roll call on a bill in the 2025-2026 session and the 2027-2028 session (from January). Committee votes are not "
                  "included yet.",
        "who": "Party is not shown: the Legislature does not list it, and New York candidates can run on several party lines.",
    },
}

SENATE_CODE = {"AYE": "Y", "AYEWR": "Y", "NAY": "N", "EXC": "E", "ABS": "A", "ABD": "X"}
ASM_CODE = {"YES": "Y", "NO": "N", "ER": "E", "AB": "A", "NV": "X"}
PHOTO_SIZE = (208, 256)
BUDGET_MINUTES = 60
JOB_MINUTES = 95
PROCESS_START = time.monotonic()
MAX_FAILURES = 8


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


def parse_bill(text: str):
    """'S1234', 'S 1234', 'S01234', 'A2612A', 'Assembly Bill 2612' -> 'S1234', 'A2612' (amendment letters dropped)."""
    t = re.sub(r"\s+", " ", str(text or "")).strip().upper()
    t = re.sub(r"^(SENATE|ASSEMBLY) BILL ", lambda m: m.group(1)[0], t)
    m = re.fullmatch(r"([SAJKBRLCE])\.?\s*0*(\d{1,5})[A-Z]?", t)
    return f"{m.group(1)}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    m = re.fullmatch(r"([A-Z])(\d+)", key or "")
    return f"{m.group(1)}{m.group(2)}" if m else (key or "")


def session_start(year: int) -> int:
    """New York's two-year sessions start in odd years (2025-2026)."""
    return year if year % 2 else year - 1


def ny_session(year: int) -> str:
    return f"{session_start(year)}rs"


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year of the session); default from 'added'."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"\d{4}(rs)?", v):
        return ny_session(int(v[:4]))
    if v:
        return None
    return ny_session(added.year)


def session_key(session: str) -> str:
    m = re.fullmatch(r"(\d{4})rs", session or "")
    return m.group(1) if m else ""


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def bill_url(key: str, session: str) -> str:
    return f"{SENATE_SITE}/legislation/bills/{session[:4]}/{key}"


def asm_bill_code(key: str) -> str:
    """'A2612' -> 'A02612' (the Assembly website pads bill numbers to five digits)."""
    m = re.fullmatch(r"([A-Z])(\d+)", key)
    return f"{m.group(1)}{int(m.group(2)):05d}" if m else key


def lines_of(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", page, flags=re.S | re.I)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", "\n", page))
    return [ln for ln in (re.sub(r"\s+", " ", x).strip() for x in text.splitlines()) if ln]


def short_key(name: str) -> str:
    """A roll call short name, compared without case, accents or punctuation: 'Carroll P', 'CARROLL P' -> 'CARROLL P'."""
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 \-]", "", fold(name).upper())).strip()


def seq_of(date: str, key: str, n: int) -> int:
    """A stable number for a roll call (neither house numbers them in these sources): day, bill and the
    vote's place among that bill's votes that day. 2026-06-05, A2612, first vote -> 2026060510261201."""
    m = re.fullmatch(r"([A-Z])(\d+)", key)
    letter = "SAJKBRLCE".index(m.group(1)) + 1 if m else 0
    return int(date.replace("-", "")) * 10 ** 8 + letter * 10 ** 7 + (int(m.group(2)) if m else 0) * 100 + n


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.failures = 0
        self.dir = data / "states" / "ny"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []
        self.key = os.environ.get(KEY_NAME, "").strip()

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (New York): {msg}", flush=True)
        self.problems.append(msg)

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures >= MAX_FAILURES)

    def api(self, path: str, **params) -> dict:
        """One Open Legislation request. The key travels only to legislation.nysenate.gov and is hidden in
        every message."""
        if not self.key:
            raise FetchError(f"no {KEY_NAME}")
        time.sleep(0.12)
        q = urllib.parse.urlencode({**{k: str(v).lower() if isinstance(v, bool) else v for k, v in params.items()}, "key": self.key})
        try:
            text = fetch(f"{API}{path}?{q}", timeout=60, tries=3)
        except FetchError as e:
            raise FetchError(str(e).replace(self.key, "***")) from None
        try:
            d = json.loads(text)
        except ValueError:
            raise FetchError(f"{path}: not JSON") from None
        if d.get("success") is False:
            raise FetchError(f"{path}: {str(d.get('message') or d.get('errorCode'))[:120]}")
        return d

    def api_all(self, path: str, limit: int = 1000, **params) -> list:
        """Every item of a paged list (offset starts at 1; stop when offsetEnd reaches total)."""
        out, offset = [], 1
        while True:
            d = self.api(path, limit=limit, offset=offset, **params)
            items = ((d.get("result") or {}).get("items") or [])
            out += items
            if not items or int(d.get("offsetEnd") or 0) >= int(d.get("total") or 0):
                return out
            offset = int(d["offsetEnd"]) + 1

    def asm(self, url: str, data: dict | None = None) -> str:
        """One Assembly website request (a form post for its bill search)."""
        time.sleep(0.3)
        if data is None:
            return fetch(url, timeout=60, tries=3)
        body = urllib.parse.urlencode(data).encode()
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=body, method="POST", headers={
                    "User-Agent": "Mozilla/5.0 (compatible; votes-map-bot/1.0)", "Content-Type": "application/x-www-form-urlencoded"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.read().decode("utf-8", "replace")
            except OSError as e:
                if attempt == 2:
                    raise FetchError(f"{url}: {type(e).__name__}") from None
                time.sleep(5 * 2 ** attempt)
        return ""


# ---------------------------------------------------------------- probe (building the connector)

def probe(run: Run, yr: int) -> None:
    """Save sample Open Legislation answers (never the key) to states/ny/probe/ for building the connector."""
    out = run.dir / "probe"
    out.mkdir(parents=True, exist_ok=True)
    tries = {
        "members": (f"/members/{yr}", {"full": True, "limit": 3}),
        "members_assembly": (f"/members/{yr}/assembly", {"full": True, "limit": 2}),
        "floor_search": (f"/bills/{yr}/search", {"term": "votes.items.voteType:FLOOR", "limit": 3}),
        "bills_list": (f"/bills/{yr}", {"limit": 2, "view": "no_fulltext"}),
        "updates": ("/bills/updates/" + (run.today - dt.timedelta(days=200)).isoformat() + "T00:00:00",
                    {"limit": 3, "filter": "vote", "detail": True}),
    }
    first = None
    for name, (path, params) in tries.items():
        try:
            d = run.api(path, **params)
            write_json(out / f"{name}.json", d, pretty=True)
            res = d.get("result") or {}
            print(f"probe {name}: ok, total={d.get('total')}, result keys={sorted(res)[:12]}", flush=True)
            if name == "floor_search" and (res.get("items") or []):
                it = res["items"][0]
                first = (it.get("result") or it).get("basePrintNo") or (it.get("result") or it).get("printNo")
        except FetchError as e:
            print(f"probe {name}: {e}", flush=True)
    if first:
        for view in ("default", "no_fulltext"):
            try:
                d = run.api(f"/bills/{yr}/{first}", view=view)
                write_json(out / f"bill_{first}_{view}.json", d, pretty=True)
                print(f"probe bill {first} ({view}): ok, {len(json.dumps(d))} bytes", flush=True)
            except FetchError as e:
                print(f"probe bill {first} ({view}): {e}", flush=True)


# ---------------------------------------------------------------- Assembly website

def asm_floor_dates(run: Run, yr: int) -> list[str]:
    page = run.asm(f"{ASM}/leg/?sh=advanced", {"term": yr, "leg_type": "A", "house": "", "by": "a", "evt_fld": "Term"})
    m = re.search(r"<select[^>]*name='floor_vote'[^>]*>(.*?)</select>", page, re.S)
    return [d for d in re.findall(r"<option value='(\d\d/\d\d/\d{4})'", m.group(1))] if m else []


def asm_bills_on(run: Run, yr: int, date: str) -> list[str] | None:
    page = run.asm(f"{ASM}/leg/?sh=advanced", {"term": yr, "leg_type": "A", "house": "", "by": "a", "floor_vote": date, "evt_fld": "Search"})
    m = re.search(r"<span[^>]*>(\d+)</span>\s*bills? matched", page)
    bills = [parse_bill(b) for b in re.findall(r'<a href="\?bn=([A-Z]\d+[A-Z]?)&term=\d{4}"', page)]
    if not m or int(m.group(1)) != len(bills) or any(b is None for b in bills):
        return None          # the list could not be read in full: read again on the next run
    return bills


def parse_asm_votes(page: str) -> list[dict]:
    """Every Assembly floor vote on a bill page: date, the printed Yea/Nay totals, and each member's vote."""
    out, cur = [], None
    for part in re.split(r"(<table[^>]*>.*?</table>)", page, flags=re.S):
        if part.startswith("<table"):
            spans = [htmlmod.unescape(re.sub(r"<[^>]+>", "", s)).strip() for s in re.findall(r"<span[^>]*>(.*?)</span>", part, re.S)]
            m = re.search(r"YEA/NAY:\s*(\d+)/(\d+)", part)
            dm = re.search(r"(\d\d)/(\d\d)/(\d{4})", part)
            if "DATE:" in part and m and dm:
                cur = {"date": f"{dm.group(3)}-{dm.group(1)}-{dm.group(2)}", "label": next((s for s in spans[2:] if s and "YEA/NAY" not in s), ""),
                       "Y": int(m.group(1)), "N": int(m.group(2)), "names": []}
                out.append(cur)
            else:
                cur = None
        elif cur is not None:
            for v, n in re.findall(r"<div class='vote'\s*>(.*?)</div><div class='name'>(.*?)</div>", part, re.S):
                cur["names"].append((htmlmod.unescape(v).replace("‡", "").strip().upper(), htmlmod.unescape(n).strip()))
    return out


def asm_directory(run: Run) -> dict:
    """The Assembly's member directory: by district, the name, page, email, offices and portrait."""
    page = run.asm(f"{ASM}/mem/")
    out = {}
    for it in re.split(r'<section class="mem-item" id="', page)[1:]:
        d = it[:3].lstrip("0")
        L = lines_of(it.split(">", 1)[1])
        name = re.search(r'alt="\s*([^"]+)"', it)
        slug = re.search(r'<a href="([A-Za-z0-9.\-\']+)"', it)
        img = re.search(r'<img src="(/write/upload/member_files/\d+/headshot/\d+\.jpg)', it)
        email = next((x for x in L if re.fullmatch(r"[\w.+-]+@nyassembly\.gov", x)), "")
        albany = []
        if "Albany, NY 12248" in " ".join(L):
            k = next(i for i, x in enumerate(L) if x.startswith("Albany, NY 12248"))
            albany = [L[k - 1], L[k]]
            phone = L[k + 1] if k + 1 < len(L) and re.fullmatch(r"\d{3}-\d{3}-\d{4}", L[k + 1]) else ""
        else:
            phone = ""
        if d.isdigit() and name:
            out[d] = {"name": htmlmod.unescape(name.group(1)).strip(), "url": f"{ASM}/mem/{slug.group(1)}" if slug else f"{ASM}/mem/",
                      "email": email, "office": albany,
                      "phone": phone, "img": ASM + img.group(1) if img else ""}
    return out


def asm_speaker(run: Run) -> str:
    L = lines_of(run.asm(f"{ASM}/mem/leadership/"))
    return L[L.index("Speaker") + 1] if "Speaker" in L else ""


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    yr = session_start(today.year)
    if getattr(args, "probe", False):
        probe(run, yr)
        return run
    run.problem("the New York connection is still being built")
    return run
