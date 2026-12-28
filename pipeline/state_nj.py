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
              {BILL}/{YEAR}: every floor roll call's totals (yes, no, not voting, abstain), each
              member's vote, and the house's sequence number for it, which becomes the vote's id.
  outcomes    the bill history line with the same totals ("PA (50-21-0)" = Passed by the Assembly).

The vote files have no roll call numbers or totals. A roll call is published only when every name
on it is matched to a member and every member's vote equals a roll call on the bill page's official
vote list (same chamber, day and action; the totals must agree too). Anything else is held back and listed on the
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
import roster_check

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
                   "public data downloads, updated daily, each roll call checked member by member against the vote list on the bill’s official page. Photos: official portraits from the same site. District map: the U.S. Census Bureau’s copy of "
                   "New Jersey’s current legislative districts (first used in the 2023 elections). Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "Legislative districts",
        "districts": "New Jersey has 40 legislative districts. Each elects one senator and two members of the General Assembly, so your address has "
                     "three state lawmakers. Near a district line, the State of New Jersey’s <a href=\"https://voter.svrs.nj.gov/registration-check\" rel=\"noopener\">voter "
                     "registration lookup</a> shows the district on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded yes or no. <b>Abstained:</b> the member was recorded as abstaining. <b>Not voting:</b> no vote is recorded "
                 "for the member. <b>Not in office:</b> the member was not serving when the vote happened. A bill passes with a majority of all members: "
                 "41 votes in the General Assembly, 21 in the Senate. Outcomes are as recorded in the bill’s official history; for motions to table, "
                 "the history gives only the totals. Each roll call here matches, member by member, the vote list on the bill’s official page.",
        "listed": "Every floor roll call on a bill or resolution in the 222nd Legislature (2026-2027): final passage, concurring in the other "
                  "house’s amendments, the Governor’s recommendations, amendments and procedural motions. Ceremonial resolutions (honors, recognitions "
                  "and commemorative days) adopted with fewer than 10% voting no are not listed. "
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
# "(50-21-0)" or "(34-2)" in a history line's comment; a few comments are the bare totals ("76-1-0").
HIST_TALLY = re.compile(r"(?:^|\()(\d+)-(\d+)(?:-(\d+))?(?:\)|$)")
KEY_STEP = re.compile(r"final passage|concur|governor|overrid", re.I)
# Ceremonial resolutions are left out: titles that start by honoring, recognizing or commemorating, or that
# designate a day, week or month. A title that also urges, declares, supports or proposes something is kept.
CEREMONIAL = re.compile(r"^(recogniz|honor|commemorat|congratulat|celebrat|memorializ|mourn|salut|commend|"
                        r"expresses (condolence|sympath|gratitude|appreciation)|(permanently )?designates .*\b(day|week|month)\b)", re.I)
NOT_CEREMONIAL = re.compile(r"constitutional amendment|\b(urges?|declares?|condemns?|reiterates?|supports?|opposes?|calls (on|upon)|"
                            r"requests?|directs?|establishes|requires?|amends|appropriates?|proposes?|petitions?)\b", re.I)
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


def is_ceremonial(key: str, title: str) -> bool:
    return bool(re.match(r"^(AR|SR|ACR|SCR|AJR|SJR)\d", key or "") and CEREMONIAL.search(title or "")
                and not NOT_CEREMONIAL.search(title or ""))


def skip_ceremonial(rc: dict, title: str) -> bool:
    """Left out: a ceremonial resolution adopted with fewer than 10% Nays (a divided vote is always listed)."""
    if not is_ceremonial(rc.get("bill", ""), title):
        return False
    codes = [VOTE_CODE.get(v) for v in rc["names"].values()]
    return codes.count("N") < 0.1 * max(1, codes.count("Y") + codes.count("N"))


def name_key(name: str) -> str:
    """'Azzariti Jr., John V.' and 'Azzariti, John V.' -> 'azzariti, john v' (for matching names across files)."""
    last, _, first = fold(name).partition(",")
    last = re.sub(r"\b(jr|sr|ii|iii|iv|md|m\.d|esq)\b\.?", "", last)
    return re.sub(r"[^a-z, ]", "", re.sub(r"\s+", " ", f"{last.strip()}, {first.strip()}")).strip()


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
    for ch, code in (("h", "A"), ("s", "S")):
        roster_check.listed(run, ch, [(int(r["District"]), f"{r['Firstname']} {r['MidName']} {r['LastName']}") for r in roster if r["House"] == code])
    comm = {r["Code"]: r for r in rows_of(db.get("COMMITTEE.TXT", ""))}
    seats_by_name = collections.defaultdict(list)
    for r in rows_of(db.get("COMEMBER.TXT", "")):
        c = comm.get(r["Code"])
        if c and c.get("Description"):
            role = {"C": "Chair", "V": "Vice-Chair"}.get(r.get("Position_on_Committee", ""), "")
            seats_by_name[name_key(r["Member"])].append(c["Description"] + (f" ({role})" if role else ""))
    today = run.today.isoformat()
    found = {}
    for r in roster:
        key = r["Roster Key"]
        bio = bios.get(key, {})
        ch = "s" if r["House"] == "S" else "h"
        sfx = r.get("Suffix") or ""
        name = " ".join(x for x in (r["Firstname"], r["MidName"], r["LastName"]) if x) + (
            (f", {sfx}" if re.fullmatch(r"(M\.D\.|Esq\.|Ph\.D\.|D\.O\.)", sfx) else f" {sfx}") if sfx else "")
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
            "committees": sorted(seats_by_name.get(name_key(vname), [])),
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

def roll_calls_in(tables: dict, ch: str) -> list[dict]:
    """The roll calls in every text file of one vote zip (A2025.zip holds A2025.txt and A2025End.txt, the
    session's last votes, added weeks later). A roll call repeated in a later file is counted once."""
    out, seen = [], set()
    for n in sorted(tables, key=lambda n: (n.endswith("END.TXT"), n)):
        if not n.endswith(".TXT"):
            continue
        mine = roll_calls(tables[n], ch)
        sig = lambda rc: (rc["bill"], rc["date"], rc["action"], tuple(sorted(rc["names"].items())))  # noqa: E731
        out += [rc for rc in mine if sig(rc) not in seen]
        seen |= {sig(rc) for rc in mine}
    return out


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


def kind(action: str) -> str:
    a = action.upper()
    return ("amend" if a == "AMEND" else "reconsider" if "RECONSIDER" in a else "table" if "TAB" in a
            else "motion" if "MOTION" in a else "passage")


def kind_of(action: str, hist: dict) -> bool:
    """Is this bill history line the same kind of vote as the roll call?"""
    h, k = hist["action"].upper(), kind(action)
    if k == "amend":
        return h.startswith(("SA", "AA"))          # floor amendments adopted ("SA 2RS (23-15) (Ruiz)")
    if k == "reconsider":
        return h.startswith("RCON")
    if k == "table":
        return h.startswith("MOTION") and "table" in (hist.get("comment") or "").lower()
    if k == "motion":
        return h.startswith("MOTION")
    return bool(PASSAGE_CODES.search(h))


def result_of(action: str, hist_action: str) -> str:
    """The outcome, as the bill history line records it. A motion's history line gives only its totals."""
    h = hist_action.upper()
    k = kind(action)
    if k == "amend" and h.startswith(("SA", "AA")):
        return "Adopted"
    if k == "reconsider" and h.startswith("RCON"):
        return "Reconsidered"
    if k != "passage":
        return ""
    if re.match(r"^(2RSG|2RAG)\b", h):
        return "Concurred"
    if re.match(r"^(PA|PS)\b", h) or "PBH" in h:
        return "Passed"
    return ""


def check_roll_call(rc: dict, ch: str, by_name: dict) -> tuple[dict, dict, dict, str]:
    """Match each name to one member. Returns (votes by member id, their districts, totals, problem)."""
    pos, d = {}, {}
    for name, v in rc["names"].items():
        c = VOTE_CODE.get(v)
        if c is None:
            return {}, {}, {}, f"vote value {v!r} is new to this page"
        cands = [m for m in by_name.get((ch, name_key(name)), []) if m.get("current") or (m.get("left") or "") > rc["date"]]
        if len(cands) != 1:
            return {}, {}, {}, f"the name {name!r} could not be matched to one member"
        pos[cands[0]["id"]] = c
        d[cands[0]["id"]] = cands[0]["d"]
    tot = {c: 0 for c in "YNXEA"}
    for c in pos.values():
        tot[c] += 1
    return pos, d, tot, ""


OFFICIAL_CODE = {"YES": "Y", "NO": "N", "NOT VOTING": "X", "ABSTAIN": "A"}
MAX_FAILURES = 8           # consecutive failed bill-page reads before New Jersey stops reading them for the day


def signature(pairs) -> str:
    """A short fingerprint of a roll call's member-by-member votes, to compare the two official sources."""
    import hashlib
    return hashlib.sha1("|".join(sorted(f"{name_key(n)}={c}" for n, c in pairs)).encode()).hexdigest()[:16]


def official_votes(run: Run, session: str, bill: str, cache: dict, fresh: bool):
    """The floor roll calls on the bill's official page: for each, the Legislature's sequence number, the
    totals, and a fingerprint of every member's vote (each house numbers its roll calls separately). Kept between runs (fresh=False) only after a reading
    that confirmed every roll call the vote files list for the bill. None if it could not be read."""
    ck = f"{session}:{bill}"
    month_ago = (run.today - dt.timedelta(days=30)).isoformat()
    if not fresh and ck in cache and (cache[ck].get("read") or "") >= month_ago:
        return cache[ck]["rows"]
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
    if not isinstance(d, list) or len(d) < 4 or not all(isinstance(x, list) for x in d[:4]):
        return []
    who = collections.defaultdict(list)
    for v in d[3]:
        if isinstance(v, dict) and v.get("VoteKey") is not None:          # numbered separately in each house
            who[(v.get("House"), int(v["VoteKey"]))].append((v.get("FullName") or "", OFFICIAL_CODE.get((v.get("Vote") or "").strip().upper(), "?")))
    rows = []
    for v in d[1]:
        if isinstance(v, dict) and v.get("Sequence_Number") is not None and v.get("HouseForVotes") in ("A", "S"):
            seq = int(v["Sequence_Number"])
            rows.append({"ch": "h" if v["HouseForVotes"] == "A" else "s", "date": _date(v.get("Agenda_Date") or ""),
                         "action": (v.get("Action") or "").strip().upper(), "seq": seq,
                         "t": [int(v.get(k) or 0) for k in ("Votes_Yes", "Votes_No", "Not_Voting", "Abstains")],
                         "sig": signature(who.get((v["HouseForVotes"], seq), []))})
    return rows


def history_line(rc: dict, tot: dict, lines: list, used: set):
    """The bill history line for this roll call, for its outcome: the same kind of vote with the same totals,
    else the one line of that kind left (its totals are then shown next to the roll call's)."""
    free = [(k, h) for k, h in lines if (k, h["seq"]) not in used and kind_of(rc["action"], h)]
    got = (tot["Y"], tot["N"], tot["A"])
    same = [x for x in free if x[1]["t"] == got]
    if same:
        return same[0], None
    if len(free) == 1:
        return free[0], list(free[0][1]["t"])
    return None, None


def vote_files(run: Run, ch: str, start: int) -> tuple[list, bool]:
    """Every roll call in the session's vote files for one chamber. Returns (roll calls, all files read).
    Only the current year's file may be missing (no votes yet that year)."""
    code = "A" if ch == "h" else "S"
    first_day = CONFIG["term"]["start"] if start == 2026 else f"{start}-01-01"
    out, ok = [], True
    for year in (start, start + 1):
        if year > run.today.year:
            break
        try:
            tables = run.zip_tables(f"{PUB}/votes/{code}{year}.zip")
        except FetchError as e:
            run.problem(f"the {CONFIG['chambers'][ch]['name']} vote file for {year} could not be read ({e}); kept the saved votes")
            ok = False
            continue
        if tables is None:
            if year < run.today.year:
                run.problem(f"the {CONFIG['chambers'][ch]['name']} vote file for {year} is missing from the Legislature's site; kept the saved votes")
                ok = False
            continue
        out += [rc for rc in roll_calls_in(tables, ch) if rc["bill"] and rc["date"] and rc["date"] >= first_day]
    return out, ok


def update_votes(run: Run, session: str, members: dict, bills: dict, hist: dict, meta: dict) -> None:
    folder = run.dir / "votes" / session
    folder.mkdir(parents=True, exist_ok=True)
    old_held = meta.get("held") or {}
    # Held roll calls are worked out again from the full vote files on every run.
    held = {k: v for k, v in old_held.items() if v.get("session") != session}
    cache = meta.setdefault("official", {})
    announced = set(meta.setdefault("announced", {}).get(session, []))
    start = session_start(int(session[:4]))
    by_name = collections.defaultdict(list)
    for m in members.values():
        by_name[(m["ch"], name_key(m.get("vname", "")))].append(m)
    saved = {p.stem: read_json(p, {}) or {} for p in folder.glob("*.json")}
    keep: set = set()
    rcs = []
    for ch in ("h", "s"):
        got, ok = vote_files(run, ch, start)
        had = {n for n in saved if n.startswith(f"{ch}-")}
        if not ok or (had and len(got) < 0.8 * len(had)):
            if ok:
                run.problem(f"the {CONFIG['chambers'][ch]['name']} vote files list {len(got)} roll calls, fewer than the {len(had)} saved; kept the saved votes")
            keep |= had
            held.update({k: v for k, v in old_held.items() if v.get("session") == session and v.get("ch") == ch})
            continue
        rcs += got

    def hold(rc, why, url):
        base = f"{session}:{rc['ch']}-{rc['date']}-{rc['bill']}-{re.sub(r'[^A-Z0-9]+', '', rc['action'])}"
        n = 1
        while f"{base}-{n}" in held:
            n += 1
        hk = f"{base}-{n}"
        act = ACTIONS.get(rc["action"], rc["action"].capitalize())
        if hk not in old_held:
            run.problem(f"{CONFIG['chambers'][rc['ch']]['name']} roll call on {rc['bill']} ({rc['date']}, {act.lower()}) held back: {why}")
        held[hk] = {"since": (old_held.get(hk) or {}).get("since", run.today.isoformat()), "ch": rc["ch"], "seq": 0, "session": session,
                    "url": url, "why": why, "label": f"{rc['bill']}, {act.lower()} ({rc['date']})"}

    by_bill = collections.defaultdict(list)
    for rc in rcs:
        b = bills.get(rc["bill"], {})
        if not skip_ceremonial(rc, b.get("title", "")):
            by_bill[rc["bill"]].append(rc)
    new = 0
    used_hist: set = set()
    for key in sorted(by_bill):
        mine = sorted(by_bill[key], key=lambda r: (r["date"], r["ch"]))
        b = bills.get(key, {})
        url = b.get("url") or f"{SITE}/bill-search/{start}/{key}"
        ck = f"{session}:{key}"
        sigs = {id(rc): signature((n, VOTE_CODE.get(v, "?")) for n, v in rc["names"].items()) for rc in mine}
        saved_here = {n: v for n, v in saved.items() if v.get("bill") == key}
        # A roll call published before is found again by its member-by-member fingerprint.
        before = collections.defaultdict(list)
        for n, v in sorted(saved_here.items()):
            before[(v.get("ch"), v.get("date"), v.get("code"), v.get("sig"))].append(n)
        # The saved reading of the bill page is used only while it still covers every roll call the files list.
        official = official_votes(run, session, key, cache, fresh=False)
        if official is not None and not all(any(o["sig"] == sigs[id(rc)] for o in official) for rc in mine):
            official = official_votes(run, session, key, cache, fresh=True)
        if official is None:
            # The bill page could not be read: what was published stays; a new roll call waits for the next run.
            keep |= set(saved_here)
            for rc in mine:
                if not before.get((rc["ch"], rc["date"], rc["action"], sigs[id(rc)])):
                    hold(rc, "its bill page could not be read to check it; it is checked again on the next run", url)
            continue
        # Does the page list as many floor roll calls as the files? (A substitution line lists no votes.)
        complete = sum(1 for o in official if o["t"][0] + o["t"][1] + o["t"][3] > 0) >= len(mine)
        used: set = set()
        confirmed = True
        for rc in mine:
            ch = rc["ch"]
            pos, d, tot, why = check_roll_call(rc, ch, by_name)
            pick = None
            if not why:
                same = [o for o in official if o["ch"] == ch and o["date"] == rc["date"] and o["action"] == rc["action"]
                        and o["sig"] == sigs[id(rc)] and (ch, o["seq"]) not in used]
                if same:
                    pick = min(same, key=lambda o: o["seq"])
                    if pick["t"] != [tot["Y"], tot["N"], tot["X"], tot["A"]]:
                        why = "the member-by-member votes do not add up to the totals on the bill page’s official vote list"
                elif not complete:
                    why = "it is not on the bill page’s official vote list yet"
                else:
                    why = "the bill page’s official vote list does not show this roll call with the same member-by-member votes"
            if why:
                confirmed = False
                prev = next((n for n in before.get((ch, rc["date"], rc["action"], sigs[id(rc)]), []) if n not in keep), None)
                if prev and not complete:
                    keep.add(prev)          # checked before; the page is behind or answered in part today
                    continue
                hold(rc, why, url)
                continue
            used.add((ch, pick["seq"]))
            seq = int(f"{rc['date'][:4]}{pick['seq']:06d}")          # the year, in case the numbering restarts
            name = f"{ch}-{seq}"
            keep.add(name)
            act = ACTIONS.get(rc["action"], rc["action"].capitalize())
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
                   "act": act, "res": res, "tot": tot, "src": url, "bill_url": b.get("url", ""), "pos": pos, "d": d,
                   "code": rc["action"], "sig": sigs[id(rc)]}
            if printed:
                rec["printed"] = printed
            p = folder / f"{name}.json"
            old = read_json(p, None) if p.exists() else None
            if old != rec:
                write_json(p, rec)
            if rec["id"] not in announced:          # a vote is announced (morning email) only once
                announced.add(rec["id"])
                run.changed.append(rec["id"])
                new += 1
        if confirmed:
            cache[ck] = {"rows": official, "read": run.today.isoformat()}
        else:
            cache.pop(ck, None)          # read the page again on the next run
    # A saved roll call that the vote files no longer list (or that is now held back) is removed.
    for n in set(saved) - keep:
        (folder / f"{n}.json").unlink(missing_ok=True)
    meta["held"] = held
    meta["announced"][session] = sorted(announced)
    meta.setdefault("sessions", {})[session] = {"checked": run.today.isoformat(), "votes": len(list(folder.glob("*.json")))}
    print(f"New Jersey {session}: {len(keep)} roll calls published ({new} new), "
          f"{sum(1 for h in held.values() if h.get('session') == session)} held back", flush=True)


# ---------------------------------------------------------------- entry point

def sessions_to_read(today: dt.date) -> list[int]:
    """The session sitting now; in January and February of a new session also the one before, whose last
    votes (the January lame-duck days) are added to the vote files weeks later."""
    start = session_start(today.year)
    return [start - 2, start] if today.year == start and today.month <= 2 else [start]


def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    starts = sorted({session_start(int(s[:4])) for s in args.sessions}) if args.sessions else sessions_to_read(today)
    try:
        dbs = {}
        for start in starts:
            try:
                db = run.zip_tables(f"{PUB}/leg-databases/{start}data/DB{start}_TEXT.zip")
            except FetchError as e:
                run.problem(f"the Legislature's {start} database could not be read ({e}); kept the saved data")
                continue
            if db is None and start == session_start(today.year) and today.month <= 2:
                continue          # a new session's database appears in January
            missing = [t for t in ("MAINBILL.TXT", "BILLHIST.TXT", "ROSTER.TXT", "LEGBIO.TXT") if len(rows_of((db or {}).get(t, ""))) < 10]
            if missing:
                run.problem(f"the Legislature's {start} database is missing or incomplete ({', '.join(missing) or 'not published'}); kept the saved data")
                continue
            dbs[start] = db
        members = {m["id"]: m for m in (read_json(run.dir / "members.json", {}) or {}).get("members", [])}
        if dbs:
            members = update_members(run, dbs[max(dbs)])
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; roll calls not read")
            return run
        for start, db in sorted(dbs.items()):
            session = nj_session(start)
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
