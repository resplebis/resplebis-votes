"""Maryland General Assembly connector for the state legislatures pages.

Everything here comes from official sources, read in order and politely (one request at a time):

  members     mgaleg.maryland.gov member pages (HTML): district, party, committees, office, email
  photos      the official portraits on those pages
  bills       mgaleg.maryland.gov/{session}/misc/billsmasterlist/legislation.json
  votes       floor roll call tallies, published only as PDFs:
              mgaleg.maryland.gov/{SESSION}/votes/{house|senate}/NNNN.pdf, numbered in order
  outcomes    the bill page's action line next to each tally ("Third Reading Passed (97-30)")
  elected     State Board of Elections results pages, once the results are official

A tally is published only when every name on it is matched to a member and the counts add up
to the totals printed on it. Anything else is held back, retried on later runs and reported.
"""
from __future__ import annotations

import datetime as dt
import difflib
import html as htmlmod
import io
import json
import re
import time
import unicodedata
import urllib.parse

from common import FetchError, fetch, read_json, write_json
import roster_check

BASE = "https://mgaleg.maryland.gov"
SBE = "https://elections.maryland.gov/elections/{year}/general_results/gen_results_{year}_{n}.html"

CONFIG = {
    "st": "MD", "slug": "maryland", "name": "Maryland", "body": "Maryland General Assembly", "capital": "Annapolis",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 47, "district": "Senate district"},
        "h": {"name": "House of Delegates", "member": "Delegate", "short": "Del.", "seats": 141, "district": "delegate district"},
    },
    "districts": 47,
    # The legislature elected in November 2026 serves 2027-2030 and takes office when the session opens.
    "term": {"start": "2027-01-13", "first_year": 2027, "last_year": 2030, "elected": 2026, "election": "2026-11-03"},
    "session": {"2027": ["2027-01-13", "2027-04-12"]},
    # Final passage needs a majority of all members, not just of those voting (Md. Const. Art. III, sec. 28).
    "majority": {"h": 71, "s": 24},
    "zooms": [
        ["Baltimore area", ["6", "7A", "7B", "8", "9A", "9B", "10", "11A", "11B", "12A", "12B", "31", "40", "41", "42A", "42B", "42C", "43A", "43B", "44A", "44B", "45", "46"]],
        ["Washington suburbs", ["13", "14", "15", "16", "17", "18", "19", "20", "21", "22", "23", "24", "25", "26", "27A", "27B", "27C", "39", "47A", "47B"]],
        ["Annapolis area", ["21", "30A", "30B", "31", "32", "33A", "33B", "33C", "35A", "35B"]],
    ],
    "links": {
        "official": BASE + "/",
        "member": BASE + "/mgawebsite/Members/Details/{id}",
        "bill": BASE + "/mgawebsite/Legislation/Details/{bill}?ys={session}",
        "voter_lookup": "https://voterservices.elections.maryland.gov/VoterSearch",
        "boundaries": "https://planning.maryland.gov/Redistricting/Pages/2020/legiDist.aspx",
        "elections": "https://elections.maryland.gov/",
    },
    # Backup address lookup when the Census geocoder does not answer (both allow browser requests).
    "geocoder": "https://mdgeodata.md.gov/imap/rest/services/GeocodeServices/MD_MultiroleLocator/GeocodeServer/findAddressCandidates",
    "district_layer": "https://mdgeodata.md.gov/imap/rest/services/Boundaries/MD_ElectionBoundaries/FeatureServer/1/query",
    # Delegate districts (42A, 42B, 42C) sit inside the 47 Senate districts, so one map serves both chambers.
    "layout": "nested",
    "words": {},
    "tally": [["X", "not voting"], ["EA", "excused"]],
    "about": {
        "sources": "Floor votes, members, committees and office contacts: the <a href=\"https://mgaleg.maryland.gov/\" rel=\"noopener\">Maryland General Assembly</a>, "
                   "from its official roll call tallies. Photos: official portraits from the same site. District boundaries: the "
                   "<a href=\"https://planning.maryland.gov/Redistricting/Pages/2020/legiDist.aspx\" rel=\"noopener\">Maryland Department of Planning</a> "
                   "(2022 legislative districts); the map is drawn from the U.S. Census Bureau’s shoreline-trimmed copy of the same districts. "
                   "Address lookup: the U.S. Census Bureau geocoder, with the State of Maryland’s geocoder as a backup. Who was elected: official results "
                   "from the <a href=\"https://elections.maryland.gov/\" rel=\"noopener\">State Board of Elections</a>.",
        "districts_title": "Districts and subdistricts",
        "districts": "Maryland has 47 legislative districts. Each elects one senator and 3 delegates. In some districts the delegates are elected "
                     "from smaller subdistricts (for example 42A, 42B and 42C); yours is the one for your subdistrict. Near a district line, the State "
                     "Board of Elections’ <a href=\"https://voterservices.elections.maryland.gov/VoterSearch\" rel=\"noopener\">voter lookup</a> shows the "
                     "district on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded yes or no. <b>Not voting:</b> present but no vote recorded. <b>Excused from voting</b> and "
                 "<b>Excused (absent):</b> as listed in the official tally; the record does not give a reason. <b>Not in office:</b> the member was "
                 "not serving when the vote happened. Outcomes (Passed, Rejected…) are as stated on the bill’s official page.",
        "listed": "Every floor roll call on a bill or resolution, and the votes that organize each chamber (such as electing its presiding officer). "
                  "Quorum calls and ceremonial votes (honors and recognitions) are not listed. Committee votes are not included yet.",
        "who": "Party is shown as listed by the General Assembly.",
    },
}

PARTY = {"Democrat": "D", "Democratic": "D", "Republican": "R", "Independent": "I", "Unaffiliated": "U",
         "Green": "G", "Libertarian": "L"}
SECTIONS = [("Voting Yea", "Y"), ("Voting Nay", "N"), ("Not Voting", "X"),
            ("Excused from Voting", "E"), ("Excused (Absent)", "A")]
BILL_RE = re.compile(r"^(HB|SB|HJ|SJ|HR|SR)\s*0*(\d+)\b")
RESULT_WORDS = ("Passed", "Failed", "Adopted", "Rejected", "Concurred", "Refused", "Overridden", "Sustained",
                "Withdrawn", "Laid Over", "Special Ordered", "Confirmed", "Not Adopted")
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
PHOTO_SIZE = (208, 256)


def fold(s: str) -> str:
    """Accent-free text for name matching (Peña -> Pena)."""
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


def lines_of(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S | re.I)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", "\n", page))
    return [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]


def bill_key(code: str, number) -> str:
    """('HB', 1) -> 'HB0001', the form the General Assembly uses in its data and URLs."""
    return f"{code.upper()}{int(number):04d}"


def bill_label(key: str) -> str:
    """'HB0001' -> 'HB 1'"""
    m = re.match(r"([A-Z]+)0*(\d+)$", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key


def parse_bill(text: str):
    """'HB 1', 'hb1', 'H.B. 0001', 'SJ 3' -> 'HB0001' (None if not a Maryland bill number)."""
    m = re.match(r"^\s*([HS])\.?\s*([BJR])\.?\s*0*(\d+)\s*$", str(text or ""), re.I)
    return bill_key(m.group(1) + m.group(2), m.group(3)) if m else None


def _date(text: str) -> str | None:
    """'January 9, 2019' / 'August 3, 2026' / '2007' -> ISO date (Jan. 1 when only a year is given)."""
    m = re.search(r"([A-Z][a-z]+) (\d{1,2}), (\d{4})", text or "")
    if m and m.group(1).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
    m = re.search(r"\b(19|20)(\d{2})\b", text or "")
    return f"{m.group(1)}{m.group(2)}-01-01" if m else None


class Run:
    def __init__(self, data, today: dt.date, args):
        self.dir = data / "states" / "md"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Maryland): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, **kw):
        time.sleep(0.15)   # one request at a time, with a pause: these are small state servers
        return fetch(url, **kw)


# ---------------------------------------------------------------- members

def parse_index(page: str, ch: str) -> list[dict]:
    rows = []
    for mid, img, alt, rest in re.findall(
            r'<a href="/mgawebsite/Members/Details/([^"]+)" aria-hidden="true"[^>]*>\s*<img[^>]*src="([^"]+)"[^>]*alt="([^"]+)"[^>]*/?>(.*?)</a>',
            page, flags=re.S):
        rest = htmlmod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", rest))).strip()
        m = re.search(r"District (\d+[A-C]?) (.+?(?:County|Counties|City)) (" + "|".join(PARTY) + r")\b", rest)
        if not m:
            continue
        name = htmlmod.unescape(alt).strip()
        last, _, first = name.partition(",")
        first, _, suffix = first.partition(",")          # 'Conaway, Frank M., Jr.' -> 'Frank M. Conaway Jr.'
        rows.append({"id": mid, "ch": ch, "last": last.strip(), "first": first.strip(),
                     "name": " ".join(x.strip() for x in (first, last, suffix) if x.strip()), "d": m.group(1).lstrip("0"),
                     "county": m.group(2), "party": PARTY.get(m.group(3), m.group(3)[:1]),
                     "img": urllib.parse.quote(img if img.startswith("http") else BASE + img, safe=":/")})
    return rows


def parse_details(page: str) -> dict:
    L = lines_of(page)
    try:
        i = next(k for k in range(len(L)) if re.match(r"^(Delegate|Senator) \S", L[k]) and "District" in L[k + 1:k + 8])
    except StopIteration:
        return {}

    def block(start: str, stops: tuple) -> list[str]:
        try:
            a = L.index(start, i)
        except ValueError:
            return []
        out = []
        for ln in L[a + 1:]:
            if ln in stops:
                break
            out.append(ln)
        return out

    office = block("Annapolis Info", ("Interim Info", "Contact", "Party"))
    phone = next((re.sub(r"^Phone:?\s*", "", ln).split("|")[0].strip() for ln in office if ln.startswith("Phone")), "")
    email = next((ln for ln in block("Contact", ("Party",)) if re.fullmatch(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", ln, re.I)), "")
    tenure = next((ln for ln in L[i:] if re.match(r"^(First elected|Appointed|Member of the)", ln)), "")
    sworn = re.search(r"sworn in (?:on )?([A-Z][a-z]+ \d{1,2}, \d{4})", tenure)
    since = sworn or re.search(r"(?:Member of the [A-Za-z ]+ since|since) ([^.]+)", tenure)
    elected = re.search(r"First elected to the [A-Za-z ]+ in (\d{4})", tenure)
    current = block("Current Assignments", ("Past House Service", "Past Senate Service", "Public Service", "Memberships",
                                            "Awards", "Biographical Information", "Press Releases"))
    leader = "h" if "Speaker of the House" in current else "s" if "President of the Senate" in current else None
    return {
        "committees": block("Committee Assignment(s)", ("Annapolis Info",)),
        "office": [ln for ln in office if not re.match(r"^(Phone|Toll|Fax)", ln)][:4],
        "phone": phone, "email": email, "tenure": tenure,
        "since": _date(since.group(1)) if since else f"{int(elected.group(1)) + 1}-01-01" if elected else None,
        "since_exact": bool(since and re.search(r"[A-Z][a-z]+ \d{1,2}, \d{4}", since.group(1))),
        "leader": leader,
    }


def update_members(run: Run) -> dict:
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    found = {}
    for ch, page in (("h", "house"), ("s", "senate")):
        try:
            rows = parse_index(run.get(f"{BASE}/mgawebsite/Members/Index/{page}"), ch)
        except FetchError as e:
            run.problem(f"member list for the {CONFIG['chambers'][ch]['name']} could not be read ({e}); kept the saved list")
            return members
        seats = CONFIG["chambers"][ch]["seats"]
        if len(rows) < seats * 0.85:
            run.problem(f"only {len(rows)} of {seats} {CONFIG['chambers'][ch]['name']} members found on the official list; kept the saved list")
            return members
        for r in rows:
            found[r["id"]] = r
    for ch in "hs":
        roster_check.listed(run, ch, [(r["d"], r["name"]) for r in found.values() if r["ch"] == ch])
    today = run.today.isoformat()
    term_start = CONFIG["term"]["start"]
    for mid, r in found.items():
        m = members.get(mid) or {"id": mid, "first_seen": today}
        if m.get("ch") and (m["ch"], m.get("d")) != (r["ch"], r["d"]):
            # Same person, new seat (a delegate appointed to the Senate keeps one official page).
            # Keep the old seat so earlier votes stay with the district and chamber of that day.
            m.setdefault("past", []).append({"ch": m["ch"], "d": m.get("d"), "since": m.get("since"), "until": today})
            m["since"], m["since_exact"] = today, False
            m["details_checked"] = ""
            print(f"  new seat: {r['name']} now {r['ch']} {r['d']}")
        m.update(r)
        m.update({"current": True, "last_seen": today})
        m.pop("left", None)
        members[mid] = m
    for mid, m in members.items():
        if mid not in found and m.get("current"):
            m["current"] = False
            # First day the official list no longer shows this member. A member missing once the new
            # term has begun left when it began, even if the list was only updated later.
            m["left"] = term_start if (m.get("last_seen") or "") < term_start <= today else today
            print(f"  no longer listed: {m['name']} ({m['d']})")
    # Member pages: new members first, then anyone not checked for six days (about 30 pages a day).
    stale = (run.today - dt.timedelta(days=6)).isoformat()
    todo = sorted((m for m in members.values() if m.get("current") and (m.get("details_checked") or "") < stale),
                  key=lambda m: m.get("details_checked") or "")
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    for m in todo:
        try:
            det = parse_details(run.get(CONFIG["links"]["member"].format(id=m["id"])))
        except FetchError as e:
            run.problem(f"member page for {m['name']} could not be read ({e})")
            continue
        if not det:
            run.problem(f"member page for {m['name']} did not have the expected layout")
            continue
        m.update(det)
        m["details_checked"] = today
    leaders = {c: [m["id"] for m in members.values() if m.get("current") and m.get("leader") == c] for c in ("h", "s")}
    for c, ids in leaders.items():
        if len(ids) > 1:
            run.problem(f"more than one presiding officer found for the {CONFIG['chambers'][c]['name']}: {ids}")
    write_json(path, {"checked": today, "members": sorted(members.values(), key=lambda m: (m["ch"], m["last"], m["first"]))}, pretty=True)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Maryland members: {sum(m['ch'] == 'h' for m in cur)} delegates, {sum(m['ch'] == 's' for m in cur)} senators "
          f"({len(todo)} member pages read)", flush=True)
    return members


def update_photos(run: Run, members: dict) -> None:
    folder = run.dir / "photos"
    folder.mkdir(parents=True, exist_ok=True)
    sources = read_json(folder / "_sources.json", {}) or {}
    todo = [m for m in members.values() if m.get("current") and m.get("img")
            and (sources.get(m["id"]) != m["img"] or not (folder / f"{m['id']}.jpg").exists())]
    from PIL import Image, ImageOps
    for m in todo:
        try:
            raw = run.get(m["img"], binary=True, tries=2)
        except FetchError:
            continue
        if not raw or raw[:2] != b"\xff\xd8":
            continue
        img = ImageOps.fit(Image.open(io.BytesIO(raw)).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (folder / f"{m['id']}.jpg").write_bytes(out.getvalue())
        sources[m["id"]] = m["img"]
    write_json(folder / "_sources.json", dict(sorted(sources.items())), pretty=True)
    print(f"Maryland photos: {len(todo)} downloaded", flush=True)


# ---------------------------------------------------------------- members-elect

def parse_results(page: str) -> tuple[bool, dict]:
    official = bool(re.search(r"\bOfficial\b", page)) and not re.search(r"Unofficial \d{4}", page)
    contests = {}
    for d, body in re.findall(r"<h3>\s*District (\d+[A-C]?)\s*</h3>(.*?)(?=<h3>|$)", page, flags=re.S):
        winners = []
        for row in re.findall(r"<tr>(.*?)</tr>", body, flags=re.S):
            if "check.gif" not in row:
                continue
            cells = [" ".join(lines_of(c)) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)]
            if len(cells) >= 2:
                winners.append({"name": cells[0], "party": PARTY.get(cells[1], cells[1][:1] if cells[1] else "")})
        contests[d.lstrip("0")] = winners
    return official, contests


def update_elected(run: Run) -> None:
    term = CONFIG["term"]
    if run.today.isoformat() >= term["start"]:
        return       # the new legislature has taken office; members come from the General Assembly now
    saved = read_json(run.dir / "elected.json", {}) or {}
    if saved.get("year") == term["elected"] and saved.get("official"):
        return       # the certified results do not change, so the State Board's site is not read again
    out = {"year": term["elected"], "checked": run.today.isoformat(), "official": True, "s": {}, "h": {}}
    for ch, n in (("s", 5), ("h", 6)):
        url = SBE.format(year=term["elected"], n=n)
        try:
            official, contests = parse_results(run.get(url))
        except FetchError as e:
            run.problem(f"election results could not be read ({e})")
            return
        out["official"] = out["official"] and official
        out[ch] = contests
        out[f"{ch}_url"] = url
    won = sum(len(v) for c in ("s", "h") for v in out[c].values())
    print(f"Maryland election results: {'official' if out['official'] else 'unofficial'}, {won} winners marked", flush=True)
    write_json(run.dir / "elected.json", out, pretty=True)


# ---------------------------------------------------------------- bills

def sessions_for(run: Run) -> list[str]:
    """Sessions to read: the requested ones, or this year's regular session plus any special sessions
    listed on the General Assembly's open data page."""
    if run.args.sessions:
        return [s.lower() for s in run.args.sessions]
    # Only the current term's sessions are read (the term elected in 2026 starts with the 2027 session).
    year = max(run.today.year, CONFIG["term"]["first_year"])
    out = [f"{year}rs"]
    try:
        page = run.get(f"{BASE}/mgawebsite/Legislation/OpenData")
        out += sorted({s.lower() for s in re.findall(rf"/({year}s\d)/misc/billsmasterlist", page, flags=re.I)})
    except FetchError:
        pass
    return out


def clean_subject(name: str) -> str:
    return re.sub(r"\s*-see also-.*$", "", name or "").strip()


def update_bills(run: Run, session: str) -> dict:
    path = run.dir / "bills" / f"{session}.json"
    saved = (read_json(path, {}) or {}).get("bills", {})
    try:
        raw = run.get(f"{BASE}/{session}/misc/billsmasterlist/legislation.json", allow_404=True)
    except FetchError as e:
        run.problem(f"bill list for {session} could not be read ({e})")
        return saved
    if raw is None:
        print(f"Maryland bills {session}: not posted yet", flush=True)
        return saved
    try:
        items = json.loads(raw.strip()) if raw.strip() else []
    except json.JSONDecodeError:
        run.problem(f"bill list for {session} was not readable data; kept the saved list")
        return saved
    bills = {}
    for b in items:
        key = b.get("BillNumber")
        if not key:
            continue
        bills[key] = {
            "title": b.get("Title") or "", "synopsis": (b.get("Synopsis") or "")[:600],
            "cross": b.get("CrossfileBillNumber") or "", "sponsor": b.get("SponsorPrimary") or "",
            "status": b.get("Status") or "", "chapter": b.get("ChapterNumber") or "",
            "passed": bool(b.get("PassedByMGA")),
            "broad": [clean_subject(s.get("Name")) for s in b.get("BroadSubjects") or []],
            "narrow": [clean_subject(s.get("Name")) for s in b.get("NarrowSubjects") or []],
        }
    if bills or not path.exists():
        write_json(path, {"session": session, "checked": run.today.isoformat(), "bills": bills})
    print(f"Maryland bills {session}: {len(bills)}", flush=True)
    return bills


# ---------------------------------------------------------------- roll calls

class TallyError(Exception):
    pass


def pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(raw)).pages)


def seat_on(m: dict, day: str):
    """(chamber, district) the member held on that day, or None."""
    for p in m.get("past") or []:
        if (not p.get("since") or p["since"] <= day) and day < p["until"]:
            return p["ch"], p["d"]
    if m.get("since") and m["since"] > day:
        return None
    if m.get("left") and m["left"] <= day:
        return None
    if any(day < p["until"] for p in m.get("past") or []):
        return None
    return m["ch"], m["d"]


def eligible(m: dict, ch: str, day: str) -> bool:
    s = seat_on(m, day)
    return bool(s) and s[0] == ch


def name_keys(members: dict, ch: str, day: str) -> dict:
    """Names as the tallies print them: last name, plus first initial when two members share it."""
    ms = [m for m in members.values() if eligible(m, ch, day)]
    count: dict[str, int] = {}
    for m in ms:
        count[fold(m["last"])] = count.get(fold(m["last"]), 0) + 1
    keys = {}
    for m in ms:
        last = fold(m["last"])
        keys[last if count[last] == 1 else f"{last}, {fold(m['first'])[:1]}."] = m["id"]
    return keys


def parse_tally(text: str, ch: str, members: dict, leader: str | None) -> dict:
    """leader: the member the official member pages list as presiding officer of this chamber, if any."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    head = re.search(r"SEQ NO\. (\d+) Calendar Date: (\w+ \d+, \d{4}) ([\d:]+ \(\w+\))", text)
    tot = re.search(r"(\d+) Yeas (\d+) Nays (\d+) Not Voting (\d+) Excused (\d+) Absent", text)
    if not head or not tot:
        raise TallyError("the tally did not have the usual header")
    seq = int(head.group(1))
    day = dt.datetime.strptime(head.group(2), "%b %d, %Y").date().isoformat()
    legday = re.search(r"Legislative Date: (\w+ \d+, \d{4})", text)
    totals = dict(zip("YNXEA", (int(x) for x in tot.groups())))
    i_tot = next(k for k, ln in enumerate(lines) if re.search(r"\d+ Yeas \d+ Nays", ln))
    i_sess = next((k for k, ln in enumerate(lines[:i_tot]) if re.search(r"(Regular|Special) Session", ln)), 2)
    hdr = lines[i_sess + 1:i_tot]
    rec = {"seq": seq, "date": day, "time": head.group(3).replace(" (", " ").rstrip(")"),
           "legday": dt.datetime.strptime(legday.group(1), "%b %d, %Y").date().isoformat() if legday else day}
    bm = BILL_RE.match(hdr[0]) if hdr else None
    if bm:
        rec["bill"] = bill_key(bm.group(1), bm.group(2))
        rec["calendar"] = hdr[0][bm.end():].strip()
        rec["sponsor"] = hdr[1] if len(hdr) > 1 else ""
        rec["q"] = hdr[-1] if len(hdr) > 2 else ""
        rec["pdf_title"] = " ".join(hdr[2:-1])
    else:
        rec["bill"] = None
        rec["q"] = " ".join(hdr)
    keys = name_keys(members, ch, day)
    shared: dict[str, list] = {}
    for k, mid in keys.items():
        if ", " in k:
            shared.setdefault(k.split(", ")[0], []).append(mid)
    leader_re = r"^(Speaker|Mr\. President|Madam President)\b"
    order = sorted(keys, key=len, reverse=True)
    pos, sec, leader_code = {}, None, None
    for ln in lines[i_tot + 1:]:
        s = next((c for lab, c in SECTIONS if ln.startswith(lab)), None)
        if s:
            sec = s
            continue
        ln = re.sub(r"-?\s*COPY\s*-?|\*\s*Indicates Vote Change", "", ln).replace("*", " ").strip()
        if not ln or sec is None:
            continue
        rest = fold(ln)
        while rest:
            lm = re.match(leader_re, rest)
            if lm:
                leader_code = sec
                rest = rest[lm.end():].strip()
                continue
            k = next((k for k in order if rest.startswith(k) and (len(rest) == len(k) or rest[len(k)] == " ")), None)
            if k:
                mid = keys[k]
            else:
                # A bare surname we expected with an initial: two members share it only because the
                # official list has not yet dropped one who left. Accept it if exactly one is still listed.
                last = next((x for x in sorted(shared, key=len, reverse=True)
                             if rest.startswith(x) and (len(rest) == len(x) or rest[len(x)] == " ")), None)
                cand = [i for i in shared.get(last, []) if members[i].get("current") and not members[i].get("left")]
                if not last or len(cand) != 1:
                    raise TallyError(f"name not matched to a member: {rest.split(' ')[0]!r}")
                mid, k = cand[0], last
            if mid in pos:
                raise TallyError(f"{k} is listed twice")
            pos[mid] = sec
            rest = rest[len(k):].strip()
    if leader_code:
        # Every member serving that day is printed once, so the presiding officer is the one not printed
        # by name. If more than one is missing, use the officer named on the official member pages.
        missing = [mid for mid in keys.values() if mid not in pos]
        lid = missing[0] if len(missing) == 1 else leader if leader in missing else None
        if not lid:
            raise TallyError("could not tell who the presiding officer was")
        pos[lid] = leader_code
    got = {c: sum(1 for v in pos.values() if v == c) for c in "YNXEA"}
    if got != totals:
        raise TallyError(f"names add up to {got}, the tally says {totals}")
    rec["tot"] = totals
    rec["pos"] = dict(sorted(pos.items()))
    rec["d"] = {mid: seat_on(members[mid], day)[1] for mid in rec["pos"]}   # district on the day of the vote
    return rec


def bill_actions(run: Run, session: str, bill: str, cache: dict) -> dict:
    """Map each tally PDF linked on a bill page ("/2027rs/votes/house/0062.pdf") to the action text beside it."""
    if (session, bill) in cache:
        return cache[(session, bill)]
    out = {}
    try:
        page = run.get(CONFIG["links"]["bill"].format(bill=bill.lower(), session=session.upper()))
    except FetchError:
        cache[(session, bill)] = out
        return out
    for dd in re.findall(r"<dd[^>]*>(.*?)</dd>", page, flags=re.S):
        for href in re.findall(r'href="([^"]*/votes/(?:house|senate)/\d+\.pdf)"', dd, flags=re.I):
            text = " ".join(lines_of(dd))
            text = re.sub(r"\s+", " ", re.sub(r"\s*\(\d+-\d+\)\s*$", "", text).replace("{", "")).strip()
            out["/" + href.lower().split("/", 3)[-1] if href.startswith("http") else href.lower()] = text
    cache[(session, bill)] = out
    return out


def similar(a: str, b: str) -> bool:
    norm = lambda s: re.sub(r"[^a-z0-9 ]", "", (s or "").lower())[:60]  # noqa: E731
    return bool(a and b) and difflib.SequenceMatcher(None, norm(a), norm(b)).ratio() > 0.8


def result_of(action: str) -> str:
    for w in sorted(RESULT_WORDS, key=len, reverse=True):
        if re.search(rf"\b{w}\b\s*$", action or "", re.I):
            return w
    return ""


def update_votes(run: Run, session: str, members: dict, meta: dict, bill_lists: dict) -> None:
    state = meta.setdefault("sessions", {}).setdefault(session, {"h": 0, "s": 0})
    meta.pop("leaders", None)
    leaders = {}
    for c in ("h", "s"):
        flagged = [m["id"] for m in members.values() if m.get("current") and m.get("leader") == c]
        leaders[c] = flagged[0] if len(flagged) == 1 else None
    held = meta.setdefault("held", {})
    cache: dict = {}
    folder = run.dir / "votes" / session
    folder.mkdir(parents=True, exist_ok=True)
    recent = (run.today - dt.timedelta(days=10)).isoformat()

    def bills_of(s: str) -> dict:
        if s not in bill_lists:
            bill_lists[s] = (read_json(run.dir / "bills" / f"{s}.json", {}) or {}).get("bills") or update_bills(run, s)
        return bill_lists[s]

    def bill_session(rec: dict) -> str:
        """Veto overrides are taken up in a later session, under the bill's original number: when the
        tally's printed title matches last year's bill rather than this year's, the bill is last year's."""
        if not rec.get("pdf_title") or similar((bills_of(session).get(rec["bill"]) or {}).get("title"), rec["pdf_title"]):
            return session
        prev = f"{int(session[:4]) - 1}rs"
        return prev if similar((bills_of(prev).get(rec["bill"]) or {}).get("title"), rec["pdf_title"]) else session

    def add_outcome(rec: dict, word: str) -> None:
        if rec.get("bill") and not rec.get("act"):
            s = rec.get("bill_session") or session
            act = bill_actions(run, s, rec["bill"], cache).get(f"/{session}/votes/{word}/{rec['seq']:04d}.pdf")
            if act:
                rec["act"], rec["res"] = act, result_of(act)

    def exists(word: str, seq: int) -> bool:
        url = f"{BASE}/{session.upper()}/votes/{word}/{seq:04d}.pdf"
        return run.get(url, binary=True, allow_404=True, tries=2, first_bytes=64) is not None

    def read(ch: str, word: str, seq: int) -> str:
        """Fetch and save one tally. Returns 'missing', 'held' or 'saved'."""
        url = f"{BASE}/{session.upper()}/votes/{word}/{seq:04d}.pdf"
        key = f"{session}:{ch}-{seq:04d}"
        raw = run.get(url, binary=True, allow_404=True, tries=3)
        if raw is None or not raw.lstrip()[:5].startswith(b"%PDF"):
            return "missing"          # not published (or an error page in its place)
        try:
            text = pdf_text(raw)
        except Exception:          # damaged or cut-off file: hold it and try again later
            text = None
        try:
            if not (text or "").strip():
                raise TallyError("the PDF could not be opened" if text is None else "the tally is a scanned image with no text to read")
            rec = parse_tally(text, ch, members, leaders.get(ch))
        except Exception as e:
            why = str(e) if isinstance(e, TallyError) else f"the tally could not be read ({type(e).__name__})"
            if key not in held:   # reported once; it stays listed on the site with a link to the official copy
                run.problem(f"{word} tally {seq} held back: {why} ({url})")
            held[key] = {"since": held.get(key, {}).get("since", run.today.isoformat()), "why": why, "url": url,
                         "ch": ch, "seq": seq, "session": session}
            return "held"
        held.pop(key, None)
        rec.update({"id": f"{session}-{ch}-{seq}", "ch": ch, "session": session, "src": url})
        if rec.get("bill"):
            bs = bill_session(rec)
            if bs != session:
                rec["bill_session"] = bs
        add_outcome(rec, word)
        write_json(folder / f"{ch}-{seq:04d}.json", rec)
        run.changed.append(rec["id"])
        return "saved"

    for ch, word in (("h", "house"), ("s", "senate")):
        try:
            # 1. tallies held back on earlier runs
            # (daily for two weeks, then weekly: a scanned tally will not change on its own)
            for key in sorted(k for k in list(held) if k.startswith(f"{session}:{ch}-")):
                age = (run.today - dt.date.fromisoformat(held[key]["since"])).days
                if age <= 14 or age % 7 == 0:
                    read(ch, word, int(key.split("-")[-1]))
            # 2. saved tallies whose outcome was not yet on the bill page (checked for 10 days)
            for p in sorted(folder.glob(f"{ch}-*.json")):
                rec = read_json(p) or {}
                if rec.get("bill") and not rec.get("act") and rec.get("date", "") >= recent:
                    add_outcome(rec, word)
                    if rec.get("act"):
                        write_json(p, rec)
            # 3. new tallies, in order. Some numbers are never published (Senate 2026 had no tallies
            #    1-5 or 45-50), so keep going through 15 missing numbers, then look a little further
            #    ahead before deciding there is nothing new yet.
            seq, misses, new = state[ch] + 1, 0, 0
            while new < run.args.max_new:
                if misses >= 15:
                    jump = next((j for j in (seq + 5, seq + 25, seq + 65) if exists(word, j)), None)
                    if jump is None:
                        break
                    misses = seq - jump     # read every number up to the one found, skipping none
                got = read(ch, word, seq)
                if got == "missing":
                    misses += 1
                else:
                    misses = 0
                    new += 1
                    state[ch] = seq
                seq += 1
        except FetchError as e:
            run.problem(f"{word} tallies for {session} could not be read ({e}); the next run continues from tally {state[ch] + 1}")
        print(f"Maryland {session} {word}: read through tally {state[ch]}", flush=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = update_members(run)
    if not args.skip_photos:
        try:
            update_photos(run, members)
        except Exception as e:  # photos are optional; initials are shown instead
            run.problem(f"photos: {e}")
    update_elected(run)
    bill_lists: dict = {}
    for session in sessions_for(run):
        bill_lists[session] = update_bills(run, session)
        update_votes(run, session, members, meta, bill_lists)
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
                 "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    # New votes collect here until a run that sends the morning email, so the evening run's votes
    # are still in the next morning's email.
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(args, "email_run", False))}, pretty=True)
    return run
