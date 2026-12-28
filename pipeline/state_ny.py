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
import roster_check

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
    if not m:
        raise FetchError("the bill search form no longer has its list of floor vote days")
    return re.findall(r"<option value='(\d\d/\d\d/\d{4})'", m.group(1))


def asm_iso(date: str) -> str:
    """The Assembly website's '06/17/2025' -> '2025-06-17'."""
    return f"{date[6:]}-{date[:2]}-{date[3:5]}"


def asm_bills_on(run: Run, yr: int, date: str) -> list[str] | None:
    page = run.asm(f"{ASM}/leg/?sh=advanced", {"term": yr, "leg_type": "A", "house": "", "by": "a", "floor_vote": date, "evt_fld": "Search"})
    m = re.search(r"<span[^>]*>(\d+)</span>\s*bills? matched", page)
    bills = [parse_bill(b) for b in re.findall(r'<a href="\?bn=([A-Z]\d+[A-Z]?)&term=\d{4}"', page)]
    if not m or int(m.group(1)) != len(bills) or any(b is None for b in bills):
        return None          # the list could not be read in full: read again on the next run
    return bills


def parse_asm_votes(page: str) -> list[dict]:
    """Every Assembly floor vote on a bill page: date, what was voted on ('Assembly Vote' on the bill, or a
    motion such as 'Stirpe; To reconsider'), the printed Yea/Nay totals, and each member's vote."""
    out, cur = [], None
    for part in re.split(r"(<table[^>]*>.*?</table>)", page, flags=re.S):
        if part.startswith("<table"):
            cap = re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", part))).strip()
            m = re.search(r"YEA/NAY:\s*(\d+)/(\d+)", cap)
            dm = re.search(r"(\d\d)/(\d\d)/(\d{4})", cap)
            if "DATE:" in cap and m and dm:
                mo = re.search(r"MOTION:\s*(.*?)\s*YEA/NAY", cap)
                cur = {"date": f"{dm.group(3)}-{dm.group(1)}-{dm.group(2)}",
                       "kind": "motion" if mo else "bill" if "Assembly Vote" in cap else "",
                       "motion": mo.group(1).strip() if mo else "", "Y": int(m.group(1)), "N": int(m.group(2)), "names": []}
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
        albany, phone = [], ""
        k = next((i for i, x in enumerate(L) if x.startswith("Albany, NY 12248")), None)
        if k:
            albany = [L[k - 1], L[k]]
            phone = L[k + 1] if k + 1 < len(L) and re.fullmatch(r"\d{3}-\d{3}-\d{4}", L[k + 1]) else ""
        if d.isdigit() and name:
            out[d] = {"name": htmlmod.unescape(name.group(1)).strip(), "url": f"{ASM}/mem/{slug.group(1)}" if slug else f"{ASM}/mem/",
                      "email": email, "office": albany,
                      "phone": phone, "img": ASM + img.group(1) if img else ""}
    if len(out) < 128:          # fewer than 85% of the 150 seats: the page has changed, not the Assembly
        raise FetchError(f"only {len(out)} members could be read from the member directory")
    return out


def asm_speaker(run: Run) -> str:
    L = lines_of(run.asm(f"{ASM}/mem/leadership/"))
    return L[L.index("Speaker") + 1] if "Speaker" in L else ""


# ---------------------------------------------------------------- members

KEY_STEP = re.compile(r"passage|floor vote", re.I)          # a floor vote in either house is a vote on passing the bill
CEREMONIAL = re.compile(r"^(honoring|commemorating|congratulating|celebrating|mourning|memorializing the life|recognizing|"
                        r"proclaiming|designating .*\b(day|week|month|year)\b)", re.I)
NOT_CEREMONIAL = re.compile(r"constitutional amendment|\b(urg(es|ing)|calling (on|upon|for)|condemn(s|ing)|support(s|ing)|oppos(es|ing)|"
                            r"memorializing (congress|the governor|the president)|request(s|ing)|direct(s|ing)|amend(s|ing)|propos(es|ing))\b", re.I)
OPENLEG_IMG = "https://legislation.nysenate.gov/static/img/business_assets/members/mini/"


def skip_ceremonial(key: str, title: str, tot: dict) -> bool:
    """Left out: a ceremonial resolution adopted with fewer than 10% Nays (a divided vote is always listed)."""
    return (bool(re.match(r"^[JKBRLCE]\d", key or "")) and bool(CEREMONIAL.search(title or "")) and not NOT_CEREMONIAL.search(title or "")
            and tot.get("N", 0) < 0.1 * max(1, tot.get("Y", 0) + tot.get("N", 0)))


def last_name(name: str) -> str:
    """'Frank Jereis' -> 'Jereis'; 'John Doe, Jr.' or 'John Doe III' -> 'Doe'."""
    parts = [p for p in name.replace(",", " ").split() if not re.fullmatch(r"(jr|sr)\.?|i{2,3}|iv", p, re.I)]
    return parts[-1] if parts else name.strip()


def name_words(name: str) -> list[str]:
    """'Rodneyse Bichotte Hermelyn' -> ['rodneyse', 'bichotte', 'hermelyn'] (no initials, suffixes or punctuation)."""
    words = re.sub(r"[^a-z]+", " ", fold(name).lower()).split()
    return [w for w in words if len(w) > 1 and w not in ("jr", "sr", "ii", "iii", "iv")]


def same_person(directory_name: str, full: str, last: str) -> bool:
    """The directory's 'Frank Jereis' and the Senate list's 'Frank Jereis' (last name 'Jereis'): same first name and
    the same last name (a two-word last name such as 'Bichotte Hermelyn' counts as one)."""
    a, b, ln = name_words(directory_name), name_words(full), name_words(last)
    return bool(a and b and ln and a[0] == b[0] and " ".join(a).endswith(" ".join(ln)))


def move_votes(run: Run, old: str, new: str) -> None:
    """Record the votes saved under one member id under another (a directory stand-in replaced by the member)."""
    for p in (run.dir / "votes").glob("*/h-*.json"):
        rec = read_json(p, None)
        if not rec or old not in (rec.get("pos") or {}):
            continue
        rec["pos"][new] = rec["pos"].pop(old)
        if old in (rec.get("d") or {}):
            rec["d"][new] = rec["d"].pop(old)
        write_json(p, rec)
    (run.dir / "photos" / f"{old}.jpg").unlink(missing_ok=True)


def update_members(run: Run, yr: int) -> dict:
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    for m in members.values():          # saved before members listed their sessions: the session of that list
        m.setdefault("sessions", [session_start(int((doc.get("checked") or str(yr))[:4]))])
    # After the November election the list marks everyone who is not returning as no longer incumbent, although they
    # serve until the new session starts on January 1. Once the next session's list is filled in, the members saved as
    # current stay current until then (so a resignation in those last weeks shows on January 1).
    staying = set()
    try:
        items = run.api_all(f"/members/{yr}", full=True)
        if run.today.year == yr + 1 and run.today.month >= 11:
            ahead = [it for it in run.api_all(f"/members/{yr + 2}", full=True) if it.get("incumbent") and not it.get("alternate")]
            if len(ahead) >= 213 * 0.85:
                staying = {mid for mid, m in members.items() if m.get("current")}
    except FetchError as e:
        run.problem(f"the Senate's member list could not be read ({e}); kept the saved list")
        return members
    # The Assembly's directory and leadership page. If either cannot be read, what was saved is kept.
    try:
        directory = asm_directory(run)
    except FetchError as e:
        run.problem(f"the Assembly member directory could not be read ({e}); Assembly contact details kept as saved")
        directory = None
    try:
        speaker = asm_speaker(run) or None
    except FetchError as e:
        print(f"  the Assembly's leadership page could not be read ({e}); the Speaker kept as saved", flush=True)
        speaker = None
    found = {}
    for it in items:
        ch = {"SENATE": "s", "ASSEMBLY": "h"}.get(it.get("chamber") or "")
        if not ch or it.get("alternate"):
            continue
        mid = f"{ch}{it['memberId']}"
        sess = [x for x in ((it.get("sessionShortNameMap") or {}).get(str(yr)) or []) if not x.get("alternate")]
        person = it.get("person") or {}
        d = str((sess[-1] if sess else it).get("districtCode") or it.get("districtCode") or "")
        m = {"id": mid, "ch": ch, "name": person.get("fullName") or it.get("fullName") or "", "last": person.get("lastName") or "",
             "d": d, "party": "", "shorts": sorted({x["shortName"] for x in sess if x.get("shortName")} | {it.get("shortName") or ""} - {""}),
             "current": bool(it.get("incumbent")) or mid in staying}
        if ch == "s":
            m.update({"leader": None, "role": "", "url": f"{SENATE_SITE}/district/{d}", "email": person.get("email") or ""})
            img = it.get("imgName") or person.get("imgName") or ""
            m["photo_url"] = OPENLEG_IMG + urllib.parse.quote(img) if img and not img.startswith("no_image") else ""
        else:
            dr = (directory or {}).get(d) or {}
            if dr and fold(m["last"]).lower() in fold(dr["name"]).lower():
                m.update({"url": dr["url"], "email": dr["email"], "office": dr["office"], "phone": dr["phone"], "photo_url": dr["img"]})
            elif directory is not None or mid not in members:
                m.update({"url": f"{ASM}/mem/", "email": "", "office": [], "phone": "", "photo_url": ""})
            if speaker is not None:          # otherwise the saved Speaker stays
                sp, nm = fold(speaker).lower().replace(".", "").split(), fold(m["name"]).lower().replace(".", "").split()
                is_sp = bool(sp and nm and m["current"] and (sp[0], sp[-1]) == (nm[0], nm[-1]))          # "Carl E. Heastie" = "Carl Heastie"
                m["leader"], m["role"] = ("h", "Speaker of the Assembly") if is_sp else (None, "")
            elif not m["current"]:
                m["leader"], m["role"] = None, ""
        found[mid] = m
    # An Assembly seat the Senate's list has no current member for yet (a special election winner it has not
    # added): the member the Assembly's own directory lists for it.
    held_seats = {m["d"] for m in found.values() if m["ch"] == "h" and m["current"]}
    for d, dr in (directory or {}).items():
        if d not in held_seats:
            last = last_name(dr["name"])
            mid = f"hdir{d}-{re.sub(r'[^a-z]', '', fold(last).lower())}"
            found[mid] = {"id": mid, "ch": "h", "name": dr["name"], "last": last, "d": d, "party": "", "shorts": [last.upper()],
                          "current": True, "leader": None, "role": "", "url": dr["url"], "email": dr["email"], "office": dr["office"],
                          "phone": dr["phone"], "photo_url": dr["img"], "source": "Assembly directory"}
    if directory is None:          # the directory's own members stay as saved until it can be read again
        found.update({mid: members[mid] for mid in members if mid.startswith("hdir") and members[mid].get("current")
                      and members[mid]["d"] not in held_seats})
    for ch, seats in (("s", 63), ("h", 150)):
        n = sum(1 for m in found.values() if m["ch"] == ch and m["current"])
        if n < seats * 0.85:
            run.problem(f"only {n} of {seats} current {CONFIG['chambers'][ch]['name']} members in the Senate's member list; kept the saved list")
            return members
    roster_check.listed(run)
    if not staying:          # until January 1 the list names the next session's members
        for ch in "hs":
            roster_check.listed(run, ch, [(r["d"], r["name"]) for r in found.values() if r["ch"] == ch and r["current"]])
    today = run.today.isoformat()
    for mid, r in found.items():
        m = members.get(mid) or {"id": mid, "first_seen": today}
        was = m.get("current")
        m.update(r)
        m["sessions"] = sorted(set(m.get("sessions") or []) | {yr})
        if r["current"]:
            m.pop("left", None)
        elif was:
            m["left"] = today
        members[mid] = m
    # Members no longer on the list (after a new session starts, or a directory stand-in) are former members.
    for mid, m in members.items():
        if mid not in found and m.get("current"):
            m.update({"current": False, "left": today, "leader": None, "role": ""})
    # A seat filled from the Assembly's directory, once the Senate's list adds that member: the votes recorded
    # for the stand-in move to the member, and the stand-in is removed.
    for mid in [k for k in members if k.startswith("hdir")]:
        old = members[mid]
        new = next((m for m in found.values() if m["ch"] == "h" and not m["id"].startswith("hdir") and m["current"]
                    and m["d"] == old["d"] and same_person(old["name"], m["name"], m["last"])), None)
        if new:
            move_votes(run, mid, new["id"])
            del members[mid]
            print(f"  {old['name']} (Assembly District {old['d']}) is now on the Senate's member list; votes moved", flush=True)
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    from PIL import Image, ImageOps
    todo = [m for m in members.values() if m.get("current") and m.get("photo_url") and not run.args.skip_photos
            and (not (photos / f"{m['id']}.jpg").exists() or m.get("photo_from") != m["photo_url"])]
    for m in todo:
        if run.out_of_time():
            break
        try:
            time.sleep(0.2)
            raw = fetch(m["photo_url"], binary=True, timeout=60, tries=2)
            img = ImageOps.fit(Image.open(io.BytesIO(raw)).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
            (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
            m["photo_from"] = m["photo_url"]
        except Exception as e:          # a missing portrait never stops the update
            print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
    save_members(run, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"New York members: {sum(m['ch'] == 'h' for m in cur)} Assembly members, {sum(m['ch'] == 's' for m in cur)} senators, "
          f"{len(members) - len(cur)} former ({len(todo)} photos read)", flush=True)
    return members


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("last", "")))}, pretty=True)


# ---------------------------------------------------------------- bills (Open Legislation)

def bill_info(run: Run, yr: int, key: str) -> dict | None:
    """Title, status, actions and Senate floor votes of one bill."""
    try:
        d = run.api(f"/bills/{yr}/{key}", view="no_fulltext")
        run.failures = 0
    except FetchError as e:
        run.failures += 1
        print(f"  bill {key} could not be read ({e})", flush=True)
        return None
    b = d.get("result") or {}
    if not b.get("basePrintNo"):
        return None
    acts = [{"date": a.get("date", ""), "ch": {"SENATE": "s", "ASSEMBLY": "h"}.get(a.get("chamber") or "", ""), "seq": a.get("sequenceNo") or 0,
             "text": (a.get("text") or "").strip()} for a in (b.get("actions") or {}).get("items", [])]
    chap = next((re.search(r"CHAP\.?\s*(\d+)", a["text"]) for a in acts if re.search(r"SIGNED CHAP", a["text"])), None)
    year = next((a["date"][:4] for a in acts if re.search(r"SIGNED CHAP", a["text"])), "")
    st = (b.get("status") or {}).get("statusDesc") or ""
    status = (f"Signed into law: Chapter {chap.group(1)} of {year}" if chap else "Vetoed by the Governor" if b.get("vetoed") else
              "Signed into law" if b.get("signed") else "Adopted" if b.get("adopted") else st)
    floor = []
    for v in (b.get("votes") or {}).get("items", []):
        if v.get("voteType") != "FLOOR":
            continue
        rows = []
        for code, grp in ((v.get("memberVotes") or {}).get("items") or {}).items():
            for x in grp.get("items") or []:
                rows.append({"code": code, "memberId": x.get("memberId"), "chamber": x.get("chamber"), "d": str(x.get("districtCode") or ""),
                             "name": x.get("fullName") or x.get("shortName") or ""})
        floor.append({"date": v.get("voteDate") or "", "seq": int(v.get("sequenceNo") or 0), "version": v.get("version") or "", "rows": rows})
    return {"title": (b.get("title") or "").strip(), "status": status, "chapter": f"Chapter {chap.group(1)} of {year}" if chap else "",
            "passed": bool(chap or b.get("signed")), "summary": (b.get("summary") or "")[:600], "url": bill_url(key, f"{yr}rs"),
            "sub": ((b.get("substitutedBy") or {}).get("basePrintNo") or ""), "actions": acts, "floor": floor, "checked": run.today.isoformat()}


def act_of(res: str) -> str:
    return "Final passage" if res in ("Passed", "Failed") else "Adoption of the resolution" if res == "Adopted" else "Floor vote"


RESULTS = {          # what a bill's official actions say about each kind of roll call, and the result shown
    "bill": [(r"(RE)?PASSED {house}", "Passed"), (r"ADOPTED$", "Adopted"), (r"(LOST|DEFEATED|FAILED)", "Failed")],
    "reconsider": [(r"VOTE RECONSIDERED", "Agreed to")],
    "discharge": [(r"MOTION TO DISCHARGE (LOST|DEFEATED|FAILED)", "Failed"), (r"MOTION TO DISCHARGE (CARRIED|ADOPTED|AGREED)", "Agreed to")],
}


def outcome(actions: list, ch: str, date: str, used: set, kind: str = "bill", roll_dates=()) -> str:
    """The outcome the bill's actions record for that house on that day (each action used once). A session that
    runs past midnight dates its roll calls the next day while the actions keep the session's date, so when that
    house has no action on the vote's day and no roll call on the day before, the day before is read instead."""
    house = {"s": "SENATE", "h": "ASSEMBLY"}[ch]
    pats = [(p.format(house=house), r) for p, r in RESULTS.get(kind, [])]
    days = [date]
    prev = (dt.date.fromisoformat(date) - dt.timedelta(days=1)).isoformat()
    if prev not in roll_dates and not any(a["ch"] == ch and a["date"] == date for a in actions):
        days.append(prev)
    for day in days:
        for a in actions:
            if a["ch"] != ch or a["date"] != day or (a["seq"], a["text"]) in used:
                continue
            t = a["text"].upper().strip()
            for p, r in pats:
                if re.match(p, t):
                    used.add((a["seq"], a["text"]))
                    return r
    return ""


def asm_motion(text: str) -> tuple[str, str]:
    """A motion as the Assembly's page gives it ('Stirpe; To reconsider': who moved it; what) -> (the step's
    name on the page, the kind of roll call used to read its outcome)."""
    what = text.split(";", 1)[-1].strip()
    w = what.lower()
    if w.startswith("to reconsider"):
        return "Motion to reconsider", "reconsider"
    if w.startswith("to discharge"):
        return "Motion to discharge the committee", "discharge"
    if "appeal" in w and "chair" in w:
        return "Appeal of the chair’s ruling", "appeal"
    if not what:
        return "Motion", "motion"
    return ("Motion " + what[0].lower() + what[1:]) if w.startswith("to ") else f"Motion: {what}", "motion"


# ---------------------------------------------------------------- roll calls

def senate_bills(run: Run, yr: int, meta: dict, bills: dict) -> tuple[set, str | None]:
    """Bills with Senate floor votes to read: all of them the first time, then those whose votes changed since the
    last run (the change list). Returns (bills, the new watermark) or (set(), None) if they could not be listed.
    A first read that runs out of time goes on where it stopped the next day; the watermark is then the time
    the first read began, so votes taken in between are picked up from the change list."""
    since = (meta.get("senate_since") or {}).get(str(yr))
    started = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()[:19]
    try:
        if not since:
            fill = meta.setdefault("senate_fill", {}).setdefault(str(yr), started)
            items = run.api_all(f"/bills/{yr}/search", term="votes.items.voteType:FLOOR")
            keys = {parse_bill((it.get("result") or it).get("basePrintNo") or "") for it in items}
            keys = {k for k in keys if k and (bills.get(k) or {}).get("senate_read", "") < fill[:10]}
            return keys, fill
        frm = (dt.datetime.fromisoformat(since) - dt.timedelta(days=1)).isoformat()[:19]
        items = run.api_all(f"/bills/updates/{frm}", filter="vote", detail=True)
        keys = {parse_bill((it.get("id") or {}).get("basePrintNo") or "") for it in items
                if str((it.get("fields") or {}).get("Vote Type") or "").lower() == "floor"
                and int((it.get("id") or {}).get("session") or yr) == yr}
    except FetchError as e:
        run.problem(f"the Senate's list of bills with floor votes could not be read ({e}); kept the saved votes")
        return set(), None
    return {k for k in keys if k}, started


def asm_new_dates(run: Run, yr: int, meta: dict) -> tuple[dict, list]:
    """Assembly floor session days not read yet, with the bills voted on each."""
    done = meta.setdefault("asm_dates", {}).setdefault(str(yr), [])
    try:
        dates = asm_floor_dates(run, yr)
    except FetchError as e:
        run.problem(f"the Assembly's list of floor vote days could not be read ({e}); kept the saved votes")
        return {}, []
    out = {}
    for date in sorted(set(dates) - set(done), key=lambda x: (x[6:], x[:5])):
        if run.out_of_time():
            break
        try:
            bills = asm_bills_on(run, yr, date)
        except FetchError as e:
            print(f"  Assembly bills for {date} could not be read ({e}); will retry", flush=True)
            continue
        if bills is None:
            print(f"  Assembly bills for {date}: the list did not add up; will retry", flush=True)
            continue
        out[date] = bills
    return out, dates


def asm_matcher(members: dict, yr: int):
    """Roll call names -> Assembly members of this session (a stand-in from the directory only while it is current)."""
    by_short: dict = {}
    for m in members.values():
        if m["ch"] == "h" and yr in (m.get("sessions") or []) and (m.get("current") or not m["id"].startswith("hdir")):
            for s in m.get("shorts") or []:
                by_short.setdefault(short_key(s), []).append(m)
    speaker = [m for m in members.values() if m["ch"] == "h" and m.get("leader") == "h" and m.get("current")]

    def match(name: str) -> list:
        k = short_key(name)
        if k in ("MR SPEAKER", "MADAM SPEAKER"):
            return speaker
        if k in by_short:
            return by_short[k]
        # 'Carroll RC' on the Assembly's page is 'CARROLL R' in the member list: the same name, more initials.
        parts = k.split(" ")
        if len(parts) >= 2 and re.fullmatch(r"[A-Z]{1,3}", parts[-1]):
            base, ini = " ".join(parts[:-1]), parts[-1]
            found = [m for s, ms in by_short.items() for m in ms
                     if " ".join(s.split(" ")[:-1]) == base and re.fullmatch(r"[A-Z]{1,3}", s.split(" ")[-1])
                     and (ini.startswith(s.split(" ")[-1]) or s.split(" ")[-1].startswith(ini))]
            if found:
                return found
        if len(name.strip()) >= 15:          # the Assembly's pages cut long names at 15 characters
            return [m for s, ms in by_short.items() if s.startswith(k) for m in ms]
        return []
    return match


def check_asm(v: dict, match) -> tuple[dict, dict, dict, str]:
    pos, d = {}, {}
    for code, name in v["names"]:
        c = ASM_CODE.get(code)
        if not c:
            return {}, {}, {}, f"vote value {code!r} is new to this page"
        ms = {m["id"]: m for m in match(name)}
        if len(ms) != 1:
            return {}, {}, {}, f"the name {name!r} could not be matched to one Assembly member"
        m = next(iter(ms.values()))
        if m["id"] in pos:
            return {}, {}, {}, f"{name} is listed twice"
        if m["d"] in d.values():
            return {}, {}, {}, f"two names on it were matched to members for Assembly District {m['d']}"
        pos[m["id"]], d[m["id"]] = c, m["d"]
    tot = {c: 0 for c in "YNXEA"}
    for c in pos.values():
        tot[c] += 1
    if (tot["Y"], tot["N"]) != (v["Y"], v["N"]):
        return {}, {}, {}, "the member-by-member votes do not add up to the Yea/Nay totals printed on it"
    if len(pos) > 150:
        return {}, {}, {}, f"{len(pos)} members are listed, more than the 150 seats"
    return pos, d, tot, ""


def check_senate(v: dict, members: dict) -> tuple[dict, dict, dict, str]:
    pos, d = {}, {}
    for r in v["rows"]:
        c = SENATE_CODE.get(r["code"])
        if not c:
            return {}, {}, {}, f"vote value {r['code']!r} is new to this page"
        mid = f"s{r['memberId']}"
        if r.get("chamber") not in (None, "SENATE") or mid not in members:
            return {}, {}, {}, f"{r['name'] or r['memberId']} is not a member of the Senate this session"
        if mid in pos:
            return {}, {}, {}, f"{r['name']} is listed twice"
        pos[mid], d[mid] = c, r["d"] or members[mid]["d"]
    tot = {c: 0 for c in "YNXEA"}
    for c in pos.values():
        tot[c] += 1
    if not pos or len(pos) > 63:
        return {}, {}, {}, f"{len(pos)} senators are listed"
    return pos, d, tot, ""


def update_votes(run: Run, yr: int, members: dict, meta: dict) -> None:
    session = ny_session(yr)
    folder = run.dir / "votes" / session
    folder.mkdir(parents=True, exist_ok=True)
    bills_path = run.dir / "bills" / f"{session}.json"
    bills = (read_json(bills_path, {}) or {}).get("bills", {})
    held = meta.setdefault("held", {})
    announced = set(meta.setdefault("announced", {}).get(session, []))
    new = 0

    def save(rec: dict, why: str, hk: str, url: str, label: str, bill: str = "") -> None:
        nonlocal new
        if why:
            if hk not in held:
                run.problem(f"{label} held back: {why}")
            held[hk] = {"since": (held.get(hk) or {}).get("since", run.today.isoformat()), "ch": rec["ch"], "seq": 0, "session": session,
                        "url": url, "why": why, "label": label, "bill": bill}
            return
        held.pop(hk, None)
        p = folder / f"{rec['ch']}-{rec['seq']}.json"
        if read_json(p, None) != rec:
            write_json(p, rec)
        if rec["id"] not in announced:
            announced.add(rec["id"])
            run.changed.append(rec["id"])
            new += 1

    # A new session: what the last session still had to retry is listed as held back (no longer read).
    for name in ("asm_pending", "senate_retry", "recheck"):
        for old in [k for k in (meta.get(name) or {}) if k != str(yr)]:
            osess = ny_session(int(old))
            for item, since in meta[name].pop(old).items():
                if name == "recheck":
                    continue          # those votes are published; only their result line stays blank
                if name == "asm_pending":
                    date, key = item.split("|")
                    hk, url, label = f"{osess}:h-{asm_iso(date)}-{key}", f"{ASM}/leg/?bn={asm_bill_code(key)}&term={old}", f"Assembly vote on {key} ({asm_iso(date)})"
                else:
                    key = item
                    hk, url, label = f"{osess}:s-bill-{key}", bill_url(key, osess), f"Senate floor votes on {key}"
                if not any(h.get("bill") == key and h.get("session") == osess and h.get("label") == label for h in held.values()):
                    held.setdefault(hk, {"since": since, "ch": "h" if name == "asm_pending" else "s", "seq": 0, "session": osess, "url": url,
                                         "why": "not read again after the session ended", "label": label, "bill": key})
    today = run.today.isoformat()

    def ago(days: int) -> str:
        return (run.today - dt.timedelta(days=days)).isoformat()

    # Read again on later runs: Senate bills that could not be read (two weeks), and recent votes whose result
    # the bill's actions did not give yet, since the actions can lag a day behind the vote (one week).
    s_retry = meta.setdefault("senate_retry", {}).setdefault(str(yr), {})
    recheck = meta.setdefault("recheck", {}).setdefault(str(yr), {})
    for item in [i for i, since in recheck.items() if since < ago(7)]:
        recheck.pop(item)

    # Senate floor votes, from Open Legislation.
    keys, mark = senate_bills(run, yr, meta, bills)
    keys |= set(s_retry) | {i.split("|")[1] for i in recheck if i.startswith("s|")}
    keys |= {h["bill"] for h in held.values() if h.get("session") == session and h.get("ch") == "s" and h.get("bill")}
    quick = run.args.max_new < 2500          # a quick test (--max-new): a sample of bills and the last two Assembly days
    if quick:
        keys, mark = set(sorted(keys)[:run.args.max_new]), None
    read = 0
    for key in sorted(keys):
        if run.out_of_time():
            run.problem(f"stopped for today after reading {read} Senate bills; the rest are read on the next run")
            mark = None
            break
        info = bill_info(run, yr, key)
        if not info:
            if f"{session}:s-bill-{key}" not in held:          # already listed as held back: just read again next run
                s_retry.setdefault(key, today)
            continue
        s_retry.pop(key, None)
        held.pop(f"{session}:s-bill-{key}", None)
        recheck.pop(f"s|{key}", None)
        read += 1
        bills[key] = info | {"senate_read": today}
        used: set = set()
        by_day: dict = {}
        for v in sorted(info["floor"], key=lambda v: (v["date"], v["seq"])):
            by_day.setdefault(v["date"], []).append(v)
        for date, vs in by_day.items():
            for n, v in enumerate(vs, 1):
                seq = seq_of(date, key, n)
                hk = f"{session}:s-{seq}"
                pos, d, tot, why = check_senate(v, members)
                if not why and skip_ceremonial(key, info["title"], tot):
                    held.pop(hk, None)
                    continue
                res = outcome(info["actions"], "s", date, used, "bill", by_day) if not why else ""
                if not why and not res and date >= ago(7):
                    recheck.setdefault(f"s|{key}", today)
                rec = {"id": f"{session}-s-{seq}", "ch": "s", "session": session, "seq": seq, "date": date, "bill": key, "q": "",
                       "act": act_of(res), "res": res, "tot": tot,
                       "src": bill_url(key, session), "bill_url": bill_url(key, session), "pos": pos, "d": d}
                save(rec, why, hk, bill_url(key, session), f"Senate floor vote on {key} ({date})", key)
    if mark:
        meta.setdefault("senate_since", {})[str(yr)] = mark
        (meta.get("senate_fill") or {}).pop(str(yr), None)
    stale = sorted(k for k, since in s_retry.items() if since <= ago(3))
    if stale:
        run.problem(f"{len(stale)} Senate bills could not be read for three days or more ({', '.join(stale[:5])}); "
                    "each is tried again for two weeks")
    for k in [k for k, since in s_retry.items() if since < ago(14)]:          # listed as held back, and still read each run
        save({"ch": "s"}, "the bill could not be read from the Senate’s Open Legislation service for two weeks",
             f"{session}:s-bill-{k}", bill_url(k, session), f"Senate floor votes on {k}", k)
        s_retry.pop(k)

    # Assembly floor votes, from the Assembly's website (each new session day's bills).
    match = asm_matcher(members, yr)
    days, all_dates = asm_new_dates(run, yr, meta)
    done = meta["asm_dates"][str(yr)]
    if quick:
        days = dict(sorted(days.items(), key=lambda kv: (kv[0][6:], kv[0][:5]))[-2:])
    listed = set(days)          # days whose full bill list was read this run (only these can be marked done)
    # A bill listed for a day whose page does not show that day's vote yet, could not be read, or had a roll
    # call held back is tried again for two weeks.
    pending = meta.setdefault("asm_pending", {}).setdefault(str(yr), {})
    for item in list(pending):
        date, key = item.split("|")
        if pending[item] < ago(14):
            iso = asm_iso(date)
            if not any(h.get("bill") == key and h.get("label", "").endswith(f"({iso})") for h in held.values()):
                save({"ch": "h"}, "the bill’s Assembly page has not shown this vote, or could not be read", f"{session}:h-{iso}-{key}",
                     f"{ASM}/leg/?bn={asm_bill_code(key)}&term={yr}", f"Assembly vote on {key} ({iso})", key)
            pending.pop(item)          # after two weeks it stays listed as held back and is no longer read
        elif key not in days.setdefault(date, []):
            days[date].append(key)
    for item in [i for i in recheck if i.startswith("h|")]:
        _, date, key = item.split("|")
        if key not in days.setdefault(date, []):
            days[date].append(key)
    pages: dict = {}
    for date, day_bills in days.items():
        complete = True
        iso = asm_iso(date)
        for key in day_bills:
            if run.out_of_time():
                complete = False
                break
            if key not in pages:
                url = f"{ASM}/leg/?default_fld=&leg_video=&bn={asm_bill_code(key)}&term={yr}&Floor%26nbspVotes=Y"
                try:
                    pages[key] = (parse_asm_votes(run.asm(url)), url)
                    run.failures = 0
                except FetchError as e:
                    run.failures += 1
                    print(f"  Assembly page for {key} could not be read ({e}); will retry", flush=True)
                    pending.setdefault(f"{date}|{key}", today)
                    continue
            votes, url = pages[key]
            if key not in bills or bills[key].get("checked", "") < today:
                info = bill_info(run, yr, key)
                if info:
                    bills[key] = (bills.get(key) or {}) | info
            if key not in bills:          # no title or actions yet: read again on the next run
                pending.setdefault(f"{date}|{key}", today)
                continue
            info = bills[key]
            todays = [v for v in votes if v["date"] == iso]
            if not todays:
                pending.setdefault(f"{date}|{key}", today)
                continue
            since = pending.pop(f"{date}|{key}", None)
            recheck.pop(f"h|{date}|{key}", None)
            used: set = set()
            any_held = False
            roll_dates = {x["date"] for x in votes}
            for n, v in enumerate(todays, 1):
                seq = seq_of(iso, key, n)
                hk = f"{session}:h-{seq}"
                pos, d, tot, why = check_asm(v, match)
                any_held = any_held or bool(why)
                if not why and skip_ceremonial(key, info.get("title", ""), tot):
                    held.pop(hk, None)
                    continue
                # The page says what each roll call was on: the bill itself ('Assembly Vote') or a motion.
                act, kind = asm_motion(v["motion"]) if v["kind"] == "motion" else ("", v["kind"])
                res = outcome(info.get("actions", []), "h", iso, used, kind, roll_dates) if not why and kind else ""
                if not why and not res and kind in RESULTS and iso >= ago(7):
                    recheck.setdefault(f"h|{date}|{key}", today)
                rec = {"id": f"{session}-h-{seq}", "ch": "h", "session": session, "seq": seq, "date": iso, "bill": key,
                       "q": f"Motion: {v['motion']}" if v["motion"] else "", "act": act or act_of(res), "res": res, "tot": tot,
                       "src": url, "bill_url": bill_url(key, session), "pos": pos, "d": d}
                save(rec, why, hk, url, f"Assembly vote on {key} ({iso})", key)
            if any_held:
                pending[f"{date}|{key}"] = since or today          # tried again for two weeks from the first try
        if complete:
            # A day is read again until it is two days old: the evening run can read a day still in session.
            if date in listed and date not in done and not quick and iso <= ago(2):
                done.append(date)
        else:
            break          # read this day again (and the later ones) on the next run
    left = sorted((x for x in set(all_dates) - set(done) if asm_iso(x) <= ago(2)), key=asm_iso)
    if left and not quick:
        run.problem(f"stopped for today with {len(left)} Assembly floor session days still to read; they are read on the next run"
                    if run.out_of_time() else
                    f"{len(left)} Assembly floor session days could not be read in full ({', '.join(left[:3])}); tried again on the next run")
    meta["announced"][session] = sorted(announced)
    write_json(bills_path, {"session": session, "checked": run.today.isoformat(),
                            "bills": {k: {x: y for x, y in b.items() if x not in ("floor",)} for k, b in bills.items()}})
    meta.setdefault("sessions", {})[session] = {"checked": run.today.isoformat(), "votes": len(list(folder.glob("*.json")))}
    print(f"New York {session}: {read} Senate bills read, {len(days)} Assembly days, {new} new roll calls, "
          f"{sum(1 for h in held.values() if h.get('session') == session)} held back", flush=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    yr = session_start(today.year)
    if getattr(args, "probe", False):
        probe(run, yr)
        return run
    meta = read_json(run.dir / "meta.json", {}) or {}
    try:
        if not run.key:
            run.problem(f"no Open Legislation key (GitHub secret {KEY_NAME}); New York not updated")
            return run
        members = update_members(run, yr)
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; roll calls not read")
            return run
        update_votes(run, yr, members, meta)
    finally:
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
