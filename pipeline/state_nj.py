"""New Jersey Legislature connector for the state legislatures pages.

Official sources (the New Jersey Legislature's own public downloads; no key needed), read once a day:

  bills, members, committees, bill histories
              pub.njleg.state.nj.us/leg-databases/{YEAR}data/DB{YEAR}_TEXT.zip, the Legislature's
              database for the two-year session that starts in YEAR (2026 = the 222nd Legislature,
              2026-2027), as comma-separated text tables. Refreshed daily.
  votes       pub.njleg.state.nj.us/votes/A{YEAR}.zip and S{YEAR}.zip: every member's vote on every
              floor roll call in the General Assembly and the Senate in that calendar year.
  photos      the official portraits the database links to (LEGBIO.TXT).

  checks      each bill page's official vote list, www.njleg.state.nj.us/api/billDetail/sessionVotes/
              {BILL}/{YEAR}: every floor roll call's totals (yes, no, not voting, abstain) and the
              Legislature's sequence number for it, which becomes the vote's id.
  outcomes    the bill history line with the same totals ("PA (50-21-0)" = Passed by the Assembly).

The vote files have no roll call numbers or totals. A roll call is published only when every name
on it is matched to a member and the counts equal the totals of a roll call on the bill page's
official vote list (same chamber, day and action). Anything else is held back and listed on the
page. When the bill's history line gives different totals (members can change their vote after the
roll call), the roll call is published with both sets of numbers, as the Virginia page does.
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import io
import json
import re
import time
import unicodedata
import zipfile

from common import FetchError, fetch, read_json, write_json

SITE = "https://www.njleg.state.nj.us"
PUB = "https://pub.njleg.state.nj.us"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "NJ", "slug": "new-jersey", "name": "New Jersey", "body": "New Jersey Legislature", "capital": "Trenton",
    # 40 legislative districts; each elects one senator and two members of the General Assembly.
    "layout": "nested",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 40, "district": "legislative district"},
        "h": {"name": "General Assembly", "member": "Assembly member", "short": "Asm.", "seats": 80,
              "district": "legislative district"},
    },
    "districts": 40,
    # The 222nd Legislature (2026-2027). The Assembly was elected in November 2025; both houses are
    # elected in November 2027 for the 223rd (from January 2028): update this before then.
    "term": {"start": "2026-01-13", "first_year": 2026, "last_year": 2027, "elected": 2025, "election": "2025-11-04"},
    # A bill passes with a majority of all members (41 of 80, 21 of 40), not just of those voting.
    "majority": {"h": 41, "s": 21},
    "zooms": [
        ["North Jersey", [-74.75, 40.6, -73.88, 41.36]],
        ["Newark & Jersey City", [-74.36, 40.62, -74.0, 40.88]],
        ["Central Jersey", [-74.95, 40.05, -73.95, 40.65]],
        ["South Jersey", [-75.6, 38.9, -74.3, 40.05]],
    ],
    "words": {"X": "Not voting", "A": "Abstained"},
    "tally": [["X", "not voting"], ["A", "abstained"]],
    "page": {},
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/bill-search/2026/{bill}",
        "voter_lookup": "https://voter.svrs.nj.gov/registration-check",
        "boundaries": SITE + "/districts",
        "elections": "https://www.nj.gov/state/elections/",
    },
    "geocoder": None,
    "district_layer": {"url": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='34'"},
    "about": {
        "sources": "Roll call votes, bills, bill histories, members and committees: the <a href=\"https://www.njleg.state.nj.us/\" rel=\"noopener\">New Jersey Legislature</a>’s "
                   "public data downloads, updated daily, checked against each bill page’s official vote list. Photos: official portraits from the same site. District map: the U.S. Census Bureau’s copy of "
                   "New Jersey’s current legislative districts (first used in the 2023 elections). Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "Legislative districts",
        "districts": "New Jersey has 40 legislative districts. Each elects one senator and two members of the General Assembly, so your address has "
                     "three state lawmakers. Near a district line, the State of New Jersey’s <a href=\"https://voter.svrs.nj.gov/registration-check\" rel=\"noopener\">voter "
                     "registration lookup</a> shows the district on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded yes or no. <b>Abstained:</b> the member was recorded as abstaining. <b>Not voting:</b> no vote is recorded "
                 "for the member. <b>Not in office:</b> the member was not serving when the vote happened. A bill passes with a majority of all members: "
                 "41 votes in the General Assembly, 21 in the Senate. Outcomes are as recorded in the bill’s official history; for motions to table, "
                 "the history gives only the totals. Each roll call here is checked against the totals on the bill page’s official vote list.",
        "listed": "Every floor roll call on a bill or resolution in the 222nd Legislature (2026-2027): final passage, concurring in the other "
                  "house’s amendments, the Governor’s recommendations, amendments and procedural motions. Ceremonial resolutions are not listed. "
                  "Committee votes are not included yet.",
        "who": "Party is shown as listed by the Legislature.",
    },
}

# What each vote file's action code means, in plain words (other codes are shown as written).
ACTIONS = {
    "3RDG FINAL PASSAGE": "Third reading and final passage",
    "CONCUR IN SA": "Concur in Senate amendments",
    "CONCUR ASMB AMEND": "Concur in Assembly amendments",
    "ADOPT GR": "Concur in the Governor’s recommendations",
    "OVERRIDE": "Override the Governor’s veto",
    "AMEND": "Floor amendment",
    "MOTION TAB MOTION": "Motion to table",
    "TABLE MOTION": "Motion to table",
    "RECONSIDER": "Motion to reconsider",
}
# The bill-history codes a roll call's totals can sit on, by the kind of vote.
PASSAGE_CODES = re.compile(r"^(PA|PS|2RSG|2RAG|PA PBH|PS PBH|PA FILE|PS FILE|R/S|R/A|OVR)\b|PBH|GR", re.I)
HIST_TALLY = re.compile(r"\((\d+)-(\d+)(?:-(\d+))?\)")
KEY_STEP = re.compile(r"final passage|concur|governor|overrid", re.I)
CEREMONIAL = re.compile(r"\b(recogniz\w*|honor(s|ing)?|commemorat\w*|congratulat\w*|mourn\w*|memory of|"
                        r"designat\w* .* as .* (day|week|month)|celebrat\w*|anniversary)\b", re.I)
GOVERNOR = {"APP": "Signed into law", "AV": "Vetoed by the Governor", "CV": "Conditionally vetoed by the Governor",
            "LIV": "Line-item vetoed by the Governor", "PV": "Pocket vetoed"}
PARTY = {"D": "D", "R": "R", "I": "I"}
PHOTO_SIZE = (208, 256)


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def parse_bill(text: str):
    """'A4071', 'A 4071', 'A-4071', 'S. 3521', 'ACR 12' -> 'A4071', 'S3521', 'ACR12' (None otherwise)."""
    m = re.fullmatch(r"\s*(ACR|AJR|AR|SCR|SJR|SR|A|S)[\s.-]*0*(\d{1,5})\s*", str(text or ""), re.I)
    return f"{m.group(1).upper()}{int(m.group(2))}" if m else None


def bill_label(key: str) -> str:
    """The Legislature writes bill numbers without a space: A4071, SCR12."""
    return key or ""


def session_start(year: int) -> int:
    """New Jersey's two-year sessions start in even years (2026-2027 is the 222nd Legislature)."""
    return year if year % 2 == 0 else year - 1


def nj_session(year: int) -> str:
    """2026 or 2027 -> '2026lg222'."""
    start = session_start(year)
    return f"{start}lg{222 + (start - 2026) // 2}"


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 222' (the Legislature) or 'session: 2026' (either year of it); default from 'added'."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"2\d\d", v):
        return nj_session(2026 + 2 * (int(v) - 222))
    if re.fullmatch(r"\d{4}(lg\d{3})?", v):
        return nj_session(int(v[:4]))
    if v:
        return None
    return nj_session(added.year)


def session_key(session: str) -> str:
    """'2026lg222' -> '2026' (what promote.py writes as  session: 2026)."""
    m = re.fullmatch(r"(\d{4})lg\d{3}", session or "")
    return m.group(1) if m else ""


def public_config(meta: dict) -> dict:
    return {"officeLabel": "District office"}


def _date(s: str) -> str:
    """'3/23/2026 0:00:00' or '03/23/2026' -> '2026-03-23'."""
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat() if m else ""


def _key(btype: str, number) -> str | None:
    return parse_bill(f"{(btype or '').strip()}{str(number or '').strip()}")


class Run:
    def __init__(self, data, today: dt.date, args):
        self.dir = data / "states" / "nj"
        self.failures = 0
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (New Jersey): {msg}", flush=True)
        self.problems.append(msg)

    def zip_tables(self, url: str) -> dict | None:
        """The text files inside one of the Legislature's zip downloads, or None if it is not published (yet)."""
        raw = fetch(url, binary=True, timeout=180, allow_404=True)
        if raw is None:
            return None
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise FetchError(f"{url} is not a zip file") from None
        return {n.upper(): zf.read(n).decode("cp1252") for n in zf.namelist()}


def rows_of(text: str) -> list[dict]:
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(io.StringIO(text))]


# ---------------------------------------------------------------- members

def update_members(run: Run, db: dict) -> dict:
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    roster = rows_of(db.get("ROSTER.TXT", ""))
    bios = {r["Roster Key"]: r for r in rows_of(db.get("LEGBIO.TXT", ""))}
    roster = [r for r in roster if r.get("LegStatus", "Active") == "Active" and r.get("Roster Key")]
    for ch, code in (("h", "A"), ("s", "S")):
        seats = CONFIG["chambers"][ch]["seats"]
        n = sum(r["House"] == code for r in roster)
        if n < seats * 0.85:
            run.problem(f"only {n} of {seats} {CONFIG['chambers'][ch]['name']} members found in the official roster; kept the saved list")
            return members
    comm = {r["Code"]: r for r in rows_of(db.get("COMMITTEE.TXT", ""))}
    seats_by_name = collections.defaultdict(list)
    for r in rows_of(db.get("COMEMBER.TXT", "")):
        c = comm.get(r["Code"])
        if c and c.get("Description"):
            role = {"C": "Chair", "V": "Vice-Chair"}.get(r.get("Position_on_Committee", ""), "")
            seats_by_name[fold(r["Member"])].append(c["Description"] + (f" ({role})" if role else ""))
    today = run.today.isoformat()
    found = {}
    for r in roster:
        key = r["Roster Key"]
        bio = bios.get(key, {})
        ch = "s" if r["House"] == "S" else "h"
        name = " ".join(x for x in (r["Firstname"], r["MidName"], r["LastName"]) if x) + (f" {r['Suffix']}" if r.get("Suffix") else "")
        title = re.match(r"^(Senator|Assemblyman|Assemblywoman|Assemblymember|Assembly Member)\b", bio.get("PictureText", ""))
        vname = bio.get("Legislator") or f"{r['LastName']}, {r['Firstname']}" + (f" {r['MidName']}" if r.get("MidName") else "")
        pos = r.get("LegPos", "")
        leader = "h" if ch == "h" and pos in ("Assembly Speaker", "Speaker") else "s" if ch == "s" and pos == "Senate President" else None
        found[f"m{key}"] = {
            "id": f"m{key}", "ch": ch, "name": name, "last": r["LastName"], "first": r["Firstname"], "d": str(int(r["District"])),
            "party": PARTY.get(r["Party"], r["Party"]), "vname": vname, "title": title.group(1) if title else None,
            "leader": leader, "role": {"h": "Speaker of the General Assembly", "s": "President of the Senate"}.get(leader or "", ""),
            "position": pos, "url": f"{SITE}/legislative-roster/{key}",
            "office": [x for x in (r.get("Address"), " ".join(y for y in (f"{r.get('City', '')}," if r.get("City") else "", r.get("State"), r.get("Zipcode")) if y)) if x],
            "phone": r.get("Phone", ""), "email": r.get("Email", ""),
            "committees": sorted(seats_by_name.get(fold(vname), [])),
            "photo_url": (bio.get("URLPicture") or "").replace("http://", "https://"),
        }
    for mid, r in found.items():
        m = members.get(mid) or {"id": mid, "first_seen": today}
        if m.get("d") and (m.get("ch"), m["d"]) != (r["ch"], r["d"]):
            m.setdefault("past", []).append({"ch": m["ch"], "d": m["d"], "since": m.get("since"), "until": today})
        m.update(r)
        m.update({"current": True, "last_seen": today})
        m.pop("left", None)
        members[mid] = m
    for m in members.values():
        if m["id"] not in found and m.get("current"):
            m["current"], m["left"] = False, today
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    stale = (run.today - dt.timedelta(days=27)).isoformat()
    todo = [m for m in members.values() if m.get("current") and m.get("photo_url") and not run.args.skip_photos
            and (not (photos / f"{m['id']}.jpg").exists() or (m.get("photo_checked") or "") < stale
                 or m.get("photo_from") != m["photo_url"])]
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    from PIL import Image, ImageOps
    for m in todo:
        time.sleep(0.15)
        try:
            raw = fetch(m["photo_url"], binary=True, timeout=60)
            img = ImageOps.fit(Image.open(io.BytesIO(raw)).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
            (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
            m["photo_checked"], m["photo_from"] = today, m["photo_url"]
        except Exception as e:      # a missing portrait never stops the update
            print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
    write_json(path, {"checked": today, "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("last", "")))}, pretty=True)
    cur = [m for m in members.values() if m.get("current")]
    print(f"New Jersey members: {sum(m['ch'] == 'h' for m in cur)} Assembly members, {sum(m['ch'] == 's' for m in cur)} senators "
          f"({len(todo)} photos read)", flush=True)
    return members


# ---------------------------------------------------------------- bills

def bill_status(b: dict, hist: list, comm: dict) -> tuple[str, str, bool]:
    gov = (b.get("GovernorAction") or "").strip()
    if b.get("ChapterLaw"):
        return f"Signed into law: P.L.{b.get('PamphletLaw') or ''}, c.{b['ChapterLaw']}", f"P.L.{b.get('PamphletLaw') or ''}, c.{b['ChapterLaw']}", True
    if gov in GOVERNOR:
        return GOVERNOR[gov], "", True
    if any("PBH" in h["Action"] for h in hist):
        return "Passed both houses", "", True
    c = comm.get(b.get("CurrentStatus", ""))
    if c and c.get("Description"):
        house = {"A": "Assembly", "S": "Senate"}.get(c.get("House", ""), "")
        return f"In the {house} {c['Description']} Committee".replace("  ", " "), "", False
    return "", "", False


def update_bills(run: Run, db: dict, session: str) -> tuple[dict, dict]:
    """Saves bills/<session>.json. Returns (bills, history lines by bill)."""
    comm = {r["Code"]: r for r in rows_of(db.get("COMMITTEE.TXT", ""))}
    hist = collections.defaultdict(list)
    for r in rows_of(db.get("BILLHIST.TXT", "")):
        k = _key(r["BillType"], r["BillNumber"])
        if k:
            hist[k].append(r)
    subjects = collections.defaultdict(list)
    for r in rows_of(db.get("BILLSUBJ.TXT", "")):
        k = _key(r["BillType"], r["BillNumber"])
        if k and r.get("SubjectKey"):
            subjects[k].append(r["SubjectKey"].title())
    bills = {}
    year = session[:4]
    for b in rows_of(db.get("MAINBILL.TXT", "")):
        k = _key(b["BillType"], b["BillNumber"])
        if not k:
            continue
        status, chapter, passed = bill_status(b, hist.get(k, []), comm)
        ident = [x for x in (parse_bill(y) for y in re.split(r"[\s,;]+", b.get("IdenticalBillNumber", ""))) if x]
        # Some of the Legislature's synopses end in an asterisk (a marker on its bill lists); it is left off the title.
        bills[k] = {"title": (b.get("Synopsis") or b.get("Abstract") or "").strip().rstrip("*").strip(), "synopsis": (b.get("Abstract") or "").strip(),
                    "status": status, "chapter": chapter, "passed": passed, "sponsor": (b.get("FirstPrime") or "").strip().rstrip(","),
                    "subjects": subjects.get(k, []), "cross": ident[0] if ident else "",
                    "url": f"{SITE}/bill-search/{year}/{k}"}
    path = run.dir / "bills" / f"{session}.json"
    if not bills and path.exists() and (read_json(path, {}) or {}).get("bills"):
        run.problem(f"the bill list for {session} came back empty; kept the saved list")
        return (read_json(path, {}) or {}).get("bills", {}), hist
    write_json(path, {"session": session, "checked": run.today.isoformat(), "bills": bills})
    return bills, hist


# ---------------------------------------------------------------- roll calls

def roll_calls(text: str, ch: str) -> list[dict]:
    """The roll calls in one vote file. Rows of one roll call come together; the same bill, action and
    day can hold more than one roll call (two motions to table), so a name seen twice starts the next."""
    out, cur = [], None
    for r in rows_of(text):
        bill = parse_bill(r.get("Bill", ""))
        k = (bill, _date(r.get("Session_Date", "")), r.get("Action", "").upper())
        name = r.get("Full_Name", "")
        if cur is None or cur["k"] != k or name in cur["names"]:
            cur = {"k": k, "bill": bill, "date": k[1], "action": k[2], "ch": ch, "names": {}}
            out.append(cur)
        cur["names"][name] = r.get("Legislator_Vote", "").upper()
    return out


VOTE_CODE = {"Y": "Y", "N": "N", "A": "A", "": "X"}


def history_tallies(hist_rows: list, ch: str, date: str) -> list[dict]:
    out = []
    for r in hist_rows:
        if r.get("House") != {"h": "A", "s": "S"}[ch] or _date(r.get("DateAction", "")) != date:
            continue
        m = HIST_TALLY.search(r.get("Comment", "")) or HIST_TALLY.search(r.get("Action", ""))
        if m:
            out.append({"t": (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)), "action": r.get("Action", ""),
                        "comment": r.get("Comment", ""), "seq": int(r.get("Sequence") or 0)})
    return out


def is_motion(action: str) -> bool:
    return bool(re.search(r"MOTION|RECONSIDER|^AMEND$", action))


def kind_of(action: str, hist_action: str) -> bool:
    """Is this history line the same kind of vote as the roll call?"""
    h = hist_action.upper()
    if action == "AMEND":
        return h.startswith(("SA", "AA"))          # floor amendments adopted ("SA 2RS (23-15)")
    if is_motion(action):
        return h.startswith(("MOTION", "RCON"))
    return bool(PASSAGE_CODES.search(h))


def result_of(action: str, hist_action: str) -> str:
    """The outcome, as the bill history line records it. A motion's history line gives only its totals."""
    h = hist_action.upper()
    if action == "AMEND" and h.startswith(("SA", "AA")):
        return "Adopted"
    if is_motion(action):
        return "Reconsidered" if h.startswith("RCON") else ""
    if re.match(r"^(2RSG|2RAG)\b", h):
        return "Concurred"
    if re.match(r"^(PA|PS)\b", h) or "PBH" in h:
        return "Passed"
    return ""


def check_roll_call(rc: dict, ch: str, by_vname: dict) -> tuple[dict, dict, dict, str]:
    """Match each name to one member. Returns (votes by member id, their districts, totals, problem)."""
    pos, d = {}, {}
    for name, v in rc["names"].items():
        c = VOTE_CODE.get(v)
        if c is None:
            return {}, {}, {}, f"vote value {v!r} is new to this page"
        cands = [m for m in by_vname.get((ch, fold(name)), []) if m.get("current") or (m.get("left") or "") > rc["date"]]
        if len(cands) != 1:
            return {}, {}, {}, f"the name {name!r} could not be matched to one member"
        pos[cands[0]["id"]] = c
        d[cands[0]["id"]] = cands[0]["d"]
    tot = {c: 0 for c in "YNXEA"}
    for c in pos.values():
        tot[c] += 1
    if len(pos) != CONFIG["chambers"][ch]["seats"] and len(pos) + 2 < CONFIG["chambers"][ch]["seats"]:
        return {}, {}, {}, f"only {len(pos)} members are listed on it"
    return pos, d, tot, ""


MAX_FAILURES = 8           # consecutive failed bill-page reads before New Jersey stops reading them for the day


def official_votes(run: Run, session: str, bill: str, need: int, cache: dict):
    """The floor roll calls on the bill's official page (its vote list: totals and the Legislature's
    roll call sequence number), saved between runs and read again when the vote files list more roll
    calls for the bill than the saved copy covers. None if it could not be read."""
    ck = f"{session}:{bill}"
    c = cache.get(ck)
    if c and c.get("n") == need:
        return c["rows"]
    if run.failures >= MAX_FAILURES:
        return None
    time.sleep(0.15)
    try:
        d = json.loads(fetch(f"{SITE}/api/billDetail/sessionVotes/{bill}/{session[:4]}", timeout=60))
        run.failures = 0
    except (FetchError, ValueError) as e:
        run.failures += 1
        if run.failures == MAX_FAILURES:
            run.problem(f"the Legislature's bill pages stopped answering ({e}); the rest are read on the next run")
        return None
    rows = []
    for grp in d if isinstance(d, list) else []:
        for v in grp if isinstance(grp, list) else []:
            if isinstance(v, dict) and v.get("Sequence_Number") is not None and v.get("HouseForVotes") in ("A", "S"):
                rows.append({"ch": "h" if v["HouseForVotes"] == "A" else "s", "date": _date(v.get("Agenda_Date") or ""),
                             "action": (v.get("Action") or "").strip().upper(), "seq": int(v["Sequence_Number"]),
                             "t": [int(v.get(k) or 0) for k in ("Votes_Yes", "Votes_No", "Not_Voting", "Abstains")]})
    cache[ck] = {"n": need, "rows": rows, "read": run.today.isoformat()}
    return rows


def history_line(rc: dict, tot: dict, lines: list, used: set):
    """The bill history line for this roll call, for its outcome: same totals and kind first, then the one
    line of that kind left (its totals are then shown next to the roll call's, as the Virginia page does)."""
    free = [(k, h) for k, h in lines if (k, h["seq"]) not in used]
    got = (tot["Y"], tot["N"], tot["A"])
    for c in ([x for x in free if x[1]["t"] == got and kind_of(rc["action"], x[1]["action"])],
              [x for x in free if x[1]["t"] == got]):
        if c:
            return c[0], None
    c = [x for x in free if kind_of(rc["action"], x[1]["action"])]
    if len(c) == 1:
        return c[0], list(c[0][1]["t"])
    return None, None


def update_votes(run: Run, session: str, members: dict, bills: dict, hist: dict, meta: dict) -> None:
    folder = run.dir / "votes" / session
    folder.mkdir(parents=True, exist_ok=True)
    old_held = meta.get("held") or {}
    # Held roll calls are worked out again from the full vote files on every run.
    held = {k: v for k, v in old_held.items() if v.get("session") != session}
    cache = meta.setdefault("official", {})
    start = session_start(int(session[:4]))
    first_day = CONFIG["term"]["start"] if start == 2026 else f"{start}-01-01"
    by_vname = collections.defaultdict(list)
    for m in members.values():
        by_vname[(m["ch"], fold(m.get("vname", "")))].append(m)
    saved = {}
    for p in folder.glob("*.json"):
        saved[p.stem] = (read_json(p, {}) or {}).get("bill", "")
    keep: set = set()
    rcs = []
    for ch, code in (("h", "A"), ("s", "S")):
        got, failed = [], False
        for year in (start, start + 1):
            if year > run.today.year:
                break
            try:
                tables = run.zip_tables(f"{PUB}/votes/{code}{year}.zip")
            except FetchError as e:
                run.problem(f"the {CONFIG['chambers'][ch]['name']} vote file for {year} could not be read ({e}); kept the saved votes")
                failed = True
                continue
            if tables is None:
                continue          # no votes published for that year yet
            text = next((t for n, t in tables.items() if n.endswith(".TXT")), "")
            got += [rc for rc in roll_calls(text, ch) if rc["bill"] and rc["date"] and rc["date"] >= first_day]
        had = {s for s in saved if s.startswith(f"{ch}-")}
        if failed or (had and len(got) < 0.8 * len(had)):
            if not failed:
                run.problem(f"the {CONFIG['chambers'][ch]['name']} vote files list {len(got)} roll calls, fewer than the {len(had)} saved; kept the saved votes")
            keep |= had
            held.update({k: v for k, v in old_held.items() if v.get("session") == session and v.get("ch") == ch})
            continue
        rcs += got
    per_bill = collections.Counter(rc["bill"] for rc in rcs)
    used_official: set = set()
    used_hist: set = set()
    seen = collections.Counter()
    new = 0
    for rc in sorted(rcs, key=lambda r: (r["date"], r["bill"])):
        ch, key = rc["ch"], rc["bill"]
        b = bills.get(key, {})
        act = ACTIONS.get(rc["action"], rc["action"].capitalize())
        if CEREMONIAL.search(b.get("title", "")) and re.match(r"^(AR|SR|ACR|SCR|AJR|SJR)\d", key):
            continue          # honors, recognitions and commemorative days are not listed
        url = b.get("url") or f"{SITE}/bill-search/{start}/{key}"
        pos, d, tot, why = check_roll_call(rc, ch, by_vname)
        official = official_votes(run, session, key, per_bill[key], cache)
        if official is None:
            keep |= {s for s, bk in saved.items() if bk == key and s.startswith(f"{ch}-")}
            continue          # the bill page could not be read: kept what was saved, read again on the next run
        pick = None
        if not why:
            mine = [o for o in official if o["ch"] == ch and o["date"] == rc["date"] and o["action"] == rc["action"]
                    and (ch, o["seq"]) not in used_official]
            same = [o for o in mine if o["t"] == [tot["Y"], tot["N"], tot["X"], tot["A"]]]
            if same:
                pick = min(same, key=lambda o: o["seq"])
            else:
                why = ("it is not on the bill page’s official vote list" if not mine else
                       "the member-by-member votes do not add up to the totals on the bill page’s official vote list")
        if why:
            base = f"{session}:{ch}-{rc['date']}-{key}-{re.sub(r'[^A-Z0-9]+', '', rc['action'])}"
            seen[base] += 1
            hk = f"{base}-{seen[base]}"
            if hk not in old_held:
                run.problem(f"{CONFIG['chambers'][ch]['name']} roll call on {key} ({rc['date']}, {act.lower()}) held back: {why}")
            held[hk] = {"since": (old_held.get(hk) or {}).get("since", run.today.isoformat()), "ch": ch, "seq": 0, "session": session,
                        "url": url, "why": why, "label": f"{key}, {act.lower()} ({rc['date']})"}
            continue
        used_official.add((ch, pick["seq"]))
        seq = pick["seq"]
        name = f"{ch}-{seq}"
        keep.add(name)
        # The outcome comes from the bill history (a substitute's history can sit on the bill it replaced).
        lines = [(key, h) for h in history_tallies(hist.get(key, []), ch, rc["date"])]
        if b.get("cross"):
            lines += [(b["cross"], h) for h in history_tallies(hist.get(b["cross"], []), ch, rc["date"])]
        line, printed = history_line(rc, tot, lines, used_hist)
        res = ""
        if line:
            used_hist.add((line[0], line[1]["seq"]))
            res = result_of(rc["action"], line[1]["action"])
            movers = re.findall(r"\(([A-Z][A-Za-z'. -]+)\)", line[1]["comment"] or "")
            if is_motion(rc["action"]) and movers:
                act += f" (moved by {movers[-1]})"
        rec = {"id": f"{session}-{name}", "ch": ch, "session": session, "seq": seq, "date": rc["date"], "bill": key, "q": "",
               "act": act, "res": res, "tot": tot, "src": url, "bill_url": b.get("url", ""), "pos": pos, "d": d}
        if printed:
            rec["printed"] = printed
        p = folder / f"{name}.json"
        old = read_json(p, None) if p.exists() else None
        if old != rec:
            write_json(p, rec)
            if not old:
                run.changed.append(rec["id"])
                new += 1
    # A roll call saved earlier that the files no longer list in the same way is removed (it is held back instead).
    for s in set(saved) - keep:
        (folder / f"{s}.json").unlink(missing_ok=True)
    meta["held"] = held
    meta.setdefault("sessions", {})[session] = {"checked": run.today.isoformat(), "votes": len(list(folder.glob("*.json")))}
    print(f"New Jersey {session}: {len(keep)} roll calls published ({new} new), "
          f"{sum(1 for h in held.values() if h.get('session') == session)} held back", flush=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    starts = sorted({session_start(int(s[:4])) for s in args.sessions}) if args.sessions else [session_start(today.year)]
    members: dict = {}
    try:
        for start in starts:
            session = nj_session(start)
            try:
                db = run.zip_tables(f"{PUB}/leg-databases/{start}data/DB{start}_TEXT.zip")
            except FetchError as e:
                run.problem(f"the Legislature's {start} database could not be read ({e}); kept the saved data")
                continue
            if not db:
                run.problem(f"the Legislature's {start} database is not published; kept the saved data")
                continue
            if start == max(starts):
                members = update_members(run, db)
            elif not members:
                members = {m["id"]: m for m in (read_json(run.dir / "members.json", {}) or {}).get("members", [])}
            if not any(m.get("current") for m in members.values()):
                run.problem("no member list yet; roll calls not read")
                continue
            bills, hist = update_bills(run, db, session)
            update_votes(run, session, members, bills, hist, meta)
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
