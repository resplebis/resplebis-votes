"""Virginia General Assembly connector for the state legislatures pages.

Everything here comes from official sources, read in order and politely (one request at a time):

  votes       the Legislative Information System's (LIS) public data files for each session:
              VOTE.CSV (every recorded vote, member by member), HISTORY.CSV (which bill and action
              each vote belongs to, with its date), BILLS.CSV, Summaries.csv, Members.csv
              https://lis.blob.core.windows.net/lisfiles/{code}/  (code 20261 = 2026 regular session,
              20262 = 2026 Special Session I, and so on)
  members     the House of Delegates' and the Senate's member pages (HTML): district, party,
              committees, Capitol office, phone, email, official portrait

Only floor votes are listed (the House's and the Senate's own roll calls). Committee and
subcommittee votes are in the same files and are left out, as on the Maryland page.
"""
from __future__ import annotations

import csv
import datetime as dt
import html as htmlmod
import io
import re
import time
import urllib.parse

from common import FetchError, fetch, read_json, write_json
import roster_check

LIS = "https://lis.virginia.gov"
FILES = "https://lis.blob.core.windows.net/lisfiles/{code}/{name}"
HOUSE = "https://house.vga.virginia.gov"
SENATE = "https://apps.senate.virginia.gov/Senator"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "VA", "slug": "virginia", "name": "Virginia", "body": "Virginia General Assembly", "capital": "Richmond",
    # The 40 Senate districts and 100 House districts are drawn separately and do not line up, so the
    # page has a House map and a Senate map (Maryland's delegate districts sit inside its Senate districts).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 40, "district": "Senate district"},
        "h": {"name": "House of Delegates", "member": "Delegate", "short": "Del.", "seats": 100, "district": "House district"},
    },
    "districts": 100,
    # Delegates serve two-year terms (elected November 2025, sworn in January 14, 2026); senators serve
    # four (elected 2023). The page covers the 2026 and 2027 sessions. Both chambers are next elected
    # in November 2027: update this block before the 2028 session.
    "term": {"start": "2026-01-14", "first_year": 2026, "last_year": 2027, "elected": 2025, "election": "2025-11-04"},
    "majority": {"h": 51, "s": 21},
    # Map views: [label, [west, south, east, north]] in degrees.
    "zooms": [
        ["Northern Virginia", [-77.75, 38.55, -76.95, 39.12]],
        ["Richmond area", [-77.85, 37.2, -77.05, 37.85]],
        ["Hampton Roads", [-77.0, 36.55, -75.85, 37.35]],
    ],
    # Virginia records abstentions; "A" means Abstained here (in Maryland it means excused, absent).
    "words": {"A": "Abstained"},
    "tally": [["X", "not voting"], ["A", "abstained"]],
    "links": {
        "official": LIS + "/",
        "member": LIS + "/session-details/{lis}/member-information/{id}/member-details",
        "bill": LIS + "/bill-details/{lis}/{bill}",
        "voter_lookup": "https://vote.elections.virginia.gov/VoterInformation",
        "boundaries": "https://www.vpap.org/redistricting/",
        "elections": "https://www.elections.virginia.gov/",
        "house": HOUSE + "/members",
        "senate": SENATE + "/index.php",
    },
    "geocoder": "https://vginmaps.vdem.virginia.gov/arcgis/rest/services/Geocoding/VGIN_Composite_Locator/GeocodeServer/findAddressCandidates",
    # Backup district lookup by map point: the Census Bureau's current state legislative districts.
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='51'"},
    "about": {
        "sources": "Floor votes and bills: the <a href=\"https://lis.virginia.gov/\" rel=\"noopener\">Legislative Information System</a> "
                   "of the Virginia General Assembly, from its public data files (each member’s recorded vote, and the bill history line each vote belongs to). "
                   "Members, committees, offices and photos: the official <a href=\"https://house.vga.virginia.gov/members\" rel=\"noopener\">House of Delegates</a> "
                   "and <a href=\"https://apps.senate.virginia.gov/Senator/index.php\" rel=\"noopener\">Senate</a> member pages. "
                   "District map: the U.S. Census Bureau’s copy of the districts ordered by the Supreme Court of Virginia in December 2021 (first used in the 2023 elections). "
                   "Address lookup: the U.S. Census Bureau geocoder, with the Virginia Geographic Information Network’s geocoder as a backup.",
        "districts_title": "House and Senate districts",
        "districts": "Virginia has 100 House of Delegates districts and 40 Senate districts. They are drawn separately, so a House district and the Senate district "
                     "with the same number are different places. Your address has one delegate and one senator. Use the House and Senate buttons above the map to switch maps. "
                     "Near a district line, the Department of Elections’ <a href=\"https://vote.elections.virginia.gov/VoterInformation\" rel=\"noopener\">voter lookup</a> "
                     "shows the districts on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded yes or no. <b>Abstained:</b> the member chose not to vote yes or no, as recorded. "
                 "<b>Not voting:</b> no vote recorded. <b>Not in office:</b> the member was not serving when the vote happened. "
                 "Outcomes (Passed, Agreed to, Rejected…) are as stated in the bill’s official history. "
                 "Members sometimes note afterward how they intended to vote; those notes are on the official vote page and do not change the recorded vote. "
                 "When the Senate ties, the Lieutenant Governor, who presides, may cast the deciding vote; it is noted with the vote.",
        "listed": "Every floor roll call on a bill or resolution, including block votes that take up many uncontested bills at once (listed once, with every bill in the block). "
                  "Ceremonial resolutions (commendations and memorials) and roll calls the official record does not tie to a bill are not listed. "
                  "Committee and subcommittee votes are not included yet.",
        "who": "Party is shown as listed by the House of Delegates and the Senate.",
    },
}

# Members who left during the 2026 session, before this page existed, so the House and Senate lists
# no longer show them. District and party from their 2026 Regular Session pages on lis.virginia.gov.
FORMER = {
    "H0334": ("Elizabeth B. Bennett-Parker", "h", "5", "D"),   # elected to the Senate (S0135)
    "H0177": ("David L. Bulova", "h", "11", "D"),
    "H0172": ("Mark D. Sickles", "h", "17", "D"),
    "H0340": ("Michelle Lopes Maldonado", "h", "20", "D"),
    "H0330": ("Candi Mundon King", "h", "23", "D"),
    "H0368": ("Michael J. Jones", "h", "77", "D"),             # elected to the Senate (S0134)
    "H0206": ("Barry D. Knight", "h", "98", "R"),
    "S0108": ("Ghazala F. Hashmi", "s", "15", "D"),            # elected Lieutenant Governor
    "S0085": ("Adam P. Ebbin", "s", "39", "D"),
}

PARTY = {"D": "D", "R": "R", "I": "I", "Democrat": "D", "Democratic": "D", "Republican": "R", "Independent": "I"}
BILL_RE = re.compile(r"^\s*([HS])\.?\s*([BJR])\.?\s*0*(\d+)\s*$", re.I)
FLOOR_ID = {"h": re.compile(r"^\d{7,9}$"), "s": re.compile(r"^SV(\d+)$")}
TALLY = re.compile(r"\s*\((?:(\d+)-Y (\d+)-N(?: (\d+)-A)?|Y-(\d+) N-(\d+)(?: A-(\d+))?)(?:,\s*Chair:\s*(\w+))?\)")
CEREMONIAL = re.compile(r"^(Commending|Celebrating|Honoring|Recognizing|Congratulating|Memorializing|Designating .* as .* Day)", re.I)
RESULTS = [(r"\bdefeated\b", "Defeated"), (r"\bfailed\b", "Failed"), (r"\brejected\b", "Rejected"),
           (r"\bpassed\b(?! by)", "Passed"), (r"\bagreed to\b", "Agreed to"), (r"\bconcurred\b", "Concurred"),
           (r"\bacceded\b", "Acceded"), (r"\binsisted\b", "Insisted"), (r"\breceded\b", "Receded"),
           (r"\belect(ed|ion)\b", "Elected")]
# Floor steps that decide a bill (shown as "final" steps on watchlist cards and in the morning email).
KEY_STEP = re.compile(r"passed (house|senate)|read third time and (passed|defeated)|defeated by (house|senate)|"
                      r"conference report (agreed|rejected)|governor's (recommendation|amendment)|rejected governor|"
                      r"substitute (with amendments? )?(agreed to|rejected) by|amendments? (agreed to|rejected) by (house|senate)|"
                      r"^agreed to by (house|senate)|passed in enrolled form|^elect", re.I)
AMEND = re.compile(r"^(contested )?committee amendments?\b|floor amendment|^(delegate|senator) [A-Z]", re.I)
PHOTO_SIZE = (208, 256)
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}


# ---------------------------------------------------------------- small helpers (also used by the build)

def parse_bill(text: str):
    """'HB 1', 'hb1', 'H.B. 0001', 'SJ 3' -> 'HB1' (the form LIS uses); None if not a bill number."""
    m = BILL_RE.match(str(text or ""))
    return f"{m.group(1).upper()}{m.group(2).upper()}{int(m.group(3))}" if m else None


def bill_label(key: str) -> str:
    """'HB1490' -> 'HB 1490'"""
    m = re.match(r"([A-Z]+)0*(\d+)$", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else key


def lis_code(session: str) -> str:
    """'2026rs' -> '20261', '2026s1' -> '20262' (LIS numbers special sessions after the regular one)."""
    m = re.fullmatch(r"(\d{4})(rs|s(\d))", session)
    if not m:
        raise ValueError(f"not a session name: {session}")
    return m.group(1) + ("1" if m.group(2) == "rs" else str(int(m.group(3)) + 1))


def bill_url(key: str, session: str) -> str:
    return CONFIG["links"]["bill"].format(lis=lis_code(session), bill=key)


def area_key(ch: str, d: str) -> str:
    """House district 5 and Senate district 5 are different places, so files are kept per chamber."""
    return f"{ch}{d}"


def public_config(meta: dict) -> dict:
    """Values for the page that depend on the data (the member page links follow the latest session)."""
    links = dict(CONFIG["links"])
    links["member"] = links["member"].replace("{lis}", meta.get("member_session") or "20261")
    return {"links": links}


def _iso(mdy: str) -> str:
    m, d, y = (int(x) for x in mdy.strip().split("/"))
    return dt.date(y, m, d).isoformat()


def _date(text: str) -> str | None:
    m = re.search(r"([A-Z][a-z]+) (\d{1,2}), (\d{4})", text or "")
    if m and m.group(1).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
    return None


def lines_of(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", page, flags=re.S | re.I)
    page = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr|td|span|a|dd|dt)>", "\n", page)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", " ", page))
    return [ln for ln in (re.sub(r"\s+", " ", x).strip() for x in text.splitlines()) if ln]


def result_of(act: str) -> str:
    for pat, word in RESULTS:
        if re.search(pat, act, re.I):
            return word
    return ""


class Run:
    def __init__(self, data, today: dt.date, args):
        self.dir = data / "states" / "va"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Virginia): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, **kw):
        time.sleep(0.15)   # one request at a time, with a pause
        return fetch(url, **kw)


# ---------------------------------------------------------------- members

def _name(last_first: str) -> tuple[str, str, str]:
    """'Anthony, Bonita G.' -> ('Bonita G. Anthony', 'Anthony', 'Bonita G.'); suffixes stay with the name."""
    last, _, first = last_first.partition(",")
    first, last = first.strip(), last.strip()
    m = re.match(r"(.*?),?\s+(Jr\.|Sr\.|II|III|IV)$", first)
    if m:
        return f"{m.group(1)} {last}, {m.group(2)}", last, m.group(1)
    return f"{first} {last}".strip(), last, first


def parse_house_index(page: str) -> list[dict]:
    rows = []
    for card in re.split(r'<div\s+class="delegate-card', page)[1:]:
        mid = re.search(r'href="/members/(H\d{4})"', card)
        name = re.search(r'aria_label="View profile for ([^"]+)"', card) or re.search(r'href="/members/H\d{4}">([^<]+)<', card)
        dist = re.search(r"District:</span>\s*(\d+)", card)
        if not (mid and name and dist):
            continue
        full, last, first = _name(htmlmod.unescape(name.group(1)))
        search = re.search(r'data-search="([^"]*)"', card)
        party = re.search(r"\s([dri])\s", search.group(1)) if search else None
        desc = re.search(r"Description:</span>\s*([^<]+)<", card)
        img = re.search(r'src="(/delegate_photos/[^"]+)"', card)
        rows.append({"id": mid.group(1), "ch": "h", "name": full, "last": last, "first": first,
                     "d": dist.group(1).lstrip("0"), "party_hint": party.group(1).upper() if party else "",
                     "county": htmlmod.unescape(desc.group(1)).strip() if desc else "",
                     "img": HOUSE + img.group(1).replace("/thumbs/", "/") if img else ""})
    return rows


def parse_senate_index(page: str) -> list[dict]:
    rows = []
    for card in re.split(r'<div class="card senator-card">', page)[1:]:
        mid = re.search(r"memberpage\.php\?id=S(\d+)", card)
        name = re.search(r"alt='Photo of ([^']+)'", card)
        dist = re.search(r"senator-chip\">\s*District\s+(\d+)", card)
        party = re.search(r"<strong>Party:</strong>\s*([A-Za-z]+)", card)
        if not (mid and name and dist):
            continue
        full = re.sub(r"\s+", " ", htmlmod.unescape(name.group(1))).strip()
        parts = re.sub(r",? (Jr\.|Sr\.|II|III|IV)$", "", full).split(" ")
        img = re.search(r'src="([^"]*member_photos/[^"]+)"', card)
        rows.append({"id": f"S{int(mid.group(1)):04d}", "page": f"S{int(mid.group(1))}", "ch": "s", "name": full,
                     "last": parts[-1], "first": " ".join(parts[:-1]), "d": dist.group(1).lstrip("0"),
                     "party": PARTY.get(party.group(1), party.group(1)[:1]) if party else "",
                     "img": urllib.parse.quote(img.group(1), safe=":/") if img else ""})
    return rows


def parse_house_details(page: str) -> dict:
    L = lines_of(page)
    try:
        i = next(k for k, ln in enumerate(L) if re.fullmatch(r"\d+(st|nd|rd|th) District", ln))
    except StopIteration:
        return {}
    out = {"leader": "h" if "Speaker of the House" in L[i:i + 6] else None}
    p = next((re.match(r"^([DRI]) - (.*)$", ln) for ln in L[i + 1:i + 4] if re.match(r"^([DRI]) - ", ln)), None)
    if p:
        out["party"], out["county"] = p.group(1), p.group(2)
    since = next((ln for ln in L[i:i + 8] if ln.startswith("Member Since:")), "")
    exact = _date(since)
    year = re.search(r"\b(19|20)\d{2}\b", since)
    out["since"] = exact or (f"{year.group(0)}-01-01" if year else None)
    out["since_exact"] = bool(exact)

    def after(label: str, n: int = 1, start: int = i) -> list[str]:
        try:
            a = L.index(label, start)
        except ValueError:
            return []
        return L[a + 1:a + 1 + n]

    # The page lists its section names twice (tabs) before the sections themselves: the Capitol Office
    # section is the one followed by the building's address.
    cap = next((k for k in range(i, len(L) - 1) if L[k] == "Capitol Office" and "Building" in L[k + 1]), i)
    building = after("Capitol Office", 1, cap)
    room = after("Room Number:", 1, cap)
    office = []
    if building:
        office.append(re.sub(r"\s*201 North 9th Street.*$", "", building[0]) + (f", Room {room[0]}" if room else ""))
        office.append("201 North 9th Street, Richmond, VA 23219")
    out["office"] = office
    out["phone"] = (after("Office:", 1, cap) or [""])[0]
    out["email"] = next((x for x in after("Email Address:", 1, cap) if "@" in x), "")
    try:
        a = L.index("Committee Assignments", i)
        b = next(k for k in range(a + 1, len(L)) if L[k] in ("Other Commission & Committee Appointments", "Legislation"))
    except (ValueError, StopIteration):
        a = b = 0
    committees = []
    block = L[a + 1:b]
    for k, ln in enumerate(block):
        if " - " in ln or ln.startswith("–"):
            continue
        role = block[k + 1].lstrip("– ").strip() if k + 1 < len(block) and block[k + 1].startswith("–") else ""
        committees.append(f"{ln} ({role})" if role else ln)
    out["committees"] = committees
    return out


def parse_senate_details(page: str) -> dict:
    L = lines_of(page)
    try:
        i = next(k for k, ln in enumerate(L) if re.fullmatch(r"(Democrat|Republican|Independent), District \d+", ln))
    except StopIteration:
        return {}
    out = {"party": PARTY.get(L[i].split(",")[0], L[i][:1])}
    try:
        a = L.index("Committees", i)
        b = next(k for k in range(a + 1, len(L)) if L[k] in ("Biography", "Studies and Commissions"))
        committees = []
        for ln in L[a + 1:b]:
            if ln.startswith("(") and committees:          # "(Chair)" on its own line belongs to the committee above
                committees[-1] += " " + ln
            elif not ln.startswith("http"):
                committees.append(ln)
        out["committees"] = committees
    except (ValueError, StopIteration):
        out["committees"] = []
    desc = next((L[k + 1] for k in range(i, len(L) - 1) if re.fullmatch(r"District \d+ Description", L[k])), "")
    out["county"] = desc
    bio = " ".join(L[i:i + 40])
    m = re.search(r"Member of the Senate:\s*(\d{4})", bio)
    out["since"], out["since_exact"] = (f"{m.group(1)}-01-01", False) if m else (None, False)
    try:
        s = L.index("Session Office")
        block = L[s + 1:s + 12]
    except ValueError:
        block = []
    room = next((re.sub(r"^Room No:\s*", "", x) for x in block if x.startswith("Room No")), "")
    bld = next((x for x in block if "General Assembly Building" in x), "")
    out["office"] = ([f"{bld}, Room {room}" if room else bld] if bld else []) + (["201 North 9th Street, Richmond, VA 23219"] if bld else [])
    out["phone"] = next((re.sub(r"^Phone:\s*", "", x) for x in block if x.startswith("Phone:")), "")
    out["email"] = next((L[k + 1] for k in range(len(L) - 1) if L[k] == "Email Address" and "@" in L[k + 1]), "")
    out["leader"] = None
    return out


def update_members(run: Run) -> dict:
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    for mid, (name, ch, d, party) in FORMER.items():       # seeded once; never overwrites what was seen live
        if mid not in members:
            parts = re.sub(r",? (Jr\.|Sr\.|II|III|IV)$", "", name).split(" ")
            members[mid] = {"id": mid, "ch": ch, "d": d, "party": party, "name": name, "last": parts[-1],
                            "first": " ".join(parts[:-1]), "current": False, "source": "LIS 2026 session member page"}
    found = {}
    for ch, url, parser in (("h", HOUSE + "/members", parse_house_index), ("s", SENATE + "/index.php", parse_senate_index)):
        try:
            raw = run.get(url, binary=True)
            page = raw.decode("utf-8") if ch == "h" else raw.decode("latin-1")
            rows = parser(page)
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
    for mid, r in found.items():
        m = members.get(mid) or {"id": mid, "first_seen": today}
        if m.get("d") and m.get("ch") == r["ch"] and m["d"] != r["d"]:
            # A new district for the same member (only after redistricting): keep the old one for earlier votes.
            m.setdefault("past", []).append({"ch": m["ch"], "d": m["d"], "since": m.get("since"), "until": today})
            print(f"  new district: {r['name']} now {r['ch']} {r['d']}")
        hint = r.pop("party_hint", "")
        m.update(r)
        if hint and not m.get("party"):
            m["party"] = hint
        m.update({"current": True, "last_seen": today})
        m.pop("left", None)
        members[mid] = m
    for mid, m in members.items():
        if mid not in found and m.get("current"):
            m["current"] = False
            m["left"] = today
            print(f"  no longer listed: {m['name']} ({m['ch']} {m['d']})")
    stale = (run.today - dt.timedelta(days=6)).isoformat()
    todo = sorted((m for m in members.values() if m.get("current") and (m.get("details_checked") or "") < stale),
                  key=lambda m: m.get("details_checked") or "")
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    for m in todo:
        try:
            if m["ch"] == "h":
                det = parse_house_details(run.get(f"{HOUSE}/members/{m['id']}"))
            else:
                det = parse_senate_details(run.get(f"{SENATE}/memberpage.php?id={m['page']}", binary=True).decode("latin-1"))
        except FetchError as e:
            run.problem(f"member page for {m['name']} could not be read ({e})")
            continue
        if not det:
            run.problem(f"member page for {m['name']} did not have the expected layout")
            continue
        m.update({k: v for k, v in det.items() if v not in (None, "") or k in ("leader",)})
        m["details_checked"] = today
    speakers = [m["id"] for m in members.values() if m.get("current") and m.get("leader") == "h"]
    if len(speakers) > 1:
        run.problem(f"more than one Speaker found on the House member pages: {speakers}")
    write_json(path, {"checked": today, "members": sorted(members.values(), key=lambda m: (m["ch"], m.get("last", ""), m.get("first", "")))}, pretty=True)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Virginia members: {sum(m['ch'] == 'h' for m in cur)} delegates, {sum(m['ch'] == 's' for m in cur)} senators "
          f"({len(todo)} member pages read)", flush=True)
    return members


def update_photos(run: Run, members: dict) -> None:
    folder = run.dir / "photos"
    folder.mkdir(parents=True, exist_ok=True)
    sources = read_json(folder / "_sources.json", {}) or {}
    todo = [m for m in members.values() if m.get("current") and m.get("img")
            and (sources.get(m["id"]) != m["img"] or not (folder / f"{m['id']}.jpg").exists())]
    from PIL import Image, ImageOps
    got = 0
    for m in todo:
        try:
            raw = run.get(m["img"], binary=True, tries=2)
        except FetchError:
            continue
        try:          # some portraits are PNG or WebP files despite the .jpg name
            img = ImageOps.fit(Image.open(io.BytesIO(raw or b"")).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
        except Exception:
            continue
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (folder / f"{m['id']}.jpg").write_bytes(out.getvalue())
        sources[m["id"]] = m["img"]
        got += 1
    write_json(folder / "_sources.json", dict(sorted(sources.items())), pretty=True)
    print(f"Virginia photos: {got} downloaded", flush=True)


# ---------------------------------------------------------------- sessions, bills and votes

def csv_rows(raw: bytes) -> list[list[str]]:
    text = raw.decode("utf-8-sig", "replace") if raw[:3] == b"\xef\xbb\xbf" else raw.decode("latin-1")
    return list(csv.reader(io.StringIO(text)))


def get_file(run: Run, session: str, name: str, required: bool = True):
    url = FILES.format(code=lis_code(session), name=name)
    raw = run.get(url, binary=True, allow_404=True, tries=3, timeout=120)
    if raw is None and required:
        raise FetchError(f"{name} for {session} is not posted")
    return raw


def sessions_for(run: Run) -> list[str]:
    """This term's sessions up to this year: each year's regular session and any special sessions
    (LIS numbers them in order, so look until one is missing)."""
    if run.args.sessions:
        return [s.lower() for s in run.args.sessions]
    term = CONFIG["term"]
    out = []
    for year in range(term["first_year"], min(run.today.year, term["last_year"]) + 1):
        for n in range(1, 10):
            session = f"{year}rs" if n == 1 else f"{year}s{n - 1}"
            if n > 1:
                try:
                    if run.get(FILES.format(code=lis_code(session), name="VOTE.CSV"), binary=True, allow_404=True,
                               tries=2, first_bytes=64) is None:
                        break
                except FetchError:
                    break
            out.append(session)
    return out


def update_bills(run: Run, session: str, bills_raw: bytes, history: list[dict]) -> dict:
    path = run.dir / "bills" / f"{session}.json"
    rows = csv_rows(bills_raw)
    head = rows[0] if rows else []
    committees: dict[str, list] = {}
    for h in history:
        m = re.match(r"^[HS] (?:Referred|Rereferred|referred) to (?:Committee on )?(.+?)$", h["History_description"])
        if m:
            name = re.sub(r"^[HS]-", "", m.group(1)).strip()
            committees.setdefault(h["Bill_id"], [])
            if name not in committees[h["Bill_id"]]:
                committees[h["Bill_id"]].append(name)
    summaries = {}
    try:
        raw = get_file(run, session, "Summaries.csv", required=False)
        for r in csv_rows(raw)[1:] if raw else []:
            if len(r) >= 4:
                key = parse_bill(re.sub(r"^([A-Z]+)0*", r"\1 ", r[0].strip()))
                if key and key not in summaries:
                    summaries[key] = re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", r[3]))).strip()[:600]
    except FetchError:
        pass
    bills = {}
    for r in rows[1:]:
        b = dict(zip(head, r))
        key = (b.get("Bill_id") or "").strip()
        if not key:
            continue
        acts = [(b.get(f"Last_{w}_action_date") or "", b.get(f"Last_{w}_action") or "") for w in ("house", "senate", "conference", "governor")]
        acts = [(_iso(d) if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", d.strip()) else "", a) for d, a in acts if a.strip()]
        status = max(acts)[1].strip() if acts else ""
        chap = re.sub(r"\D", "", b.get("Chapter_id") or "")
        bills[key] = {"title": (b.get("Bill_description") or "").strip(), "synopsis": summaries.get(key, ""),
                      "sponsor": (b.get("Patron_name") or "").strip(), "status": status,
                      "chapter": f"CH{int(chap):04d}" if chap else "", "passed": b.get("Passed") == "Y",
                      "subjects": committees.get(key, [])}
    if bills or not path.exists():
        write_json(path, {"session": session, "checked": run.today.isoformat(), "bills": bills})
    print(f"Virginia bills {session}: {len(bills)}", flush=True)
    return bills


def seat_on(m: dict, day: str):
    for p in m.get("past") or []:
        if (not p.get("since") or p["since"] <= day) and day < p["until"]:
            return p["ch"], p["d"]
    return (m["ch"], m.get("d")) if m.get("ch") else None


def update_votes(run: Run, session: str, members: dict, meta: dict, bills: dict, raw_votes: bytes, history: list[dict],
                 lis_members: dict) -> None:
    folder = run.dir / "votes" / session
    folder.mkdir(parents=True, exist_ok=True)
    code = lis_code(session)
    # Senate floor vote ids (SV1, SV2...) restart every session, and a session's history file also
    # carries other sessions' lines for bills taken up in both (the 2026 budget bill's June special
    # session votes are in the 2026 regular session's file). House ids start with the session
    # ("261..."), so the dates of this session's House floor votes mark which lines belong here.
    house_days = sorted(_iso(h["History_date"]) for h in history
                        if FLOOR_ID["h"].match((h.get("History_refid") or "").strip())
                        and h["History_refid"].strip().startswith(code[2:]))
    first = house_days[0] if house_days else f"{session[:4]}-01-01"
    last = (dt.date.fromisoformat(house_days[-1]) + dt.timedelta(days=7)).isoformat() if house_days else f"{session[:4]}-12-31"
    byref: dict[str, list] = {}
    for h in history:
        ref = (h.get("History_refid") or "").strip()
        if not ref:
            continue
        if FLOOR_ID["s"].match(ref) and not (first <= _iso(h["History_date"]) <= last):
            continue
        byref.setdefault(ref, []).append(h)
    unknown = set(meta.get("unknown_members") or [])
    saved = skipped = 0
    seen = set()
    for r in csv_rows(raw_votes):
        if not r:
            continue
        vid = r[0].strip()
        ch = "s" if FLOOR_ID["s"].match(vid) else "h" if FLOOR_ID["h"].match(vid) and vid.startswith(code[2:]) else None
        if not ch or vid not in byref:
            continue                     # committee votes, and roll calls not tied to a bill
        pos = {}
        for mid, c in zip(r[1::2], r[2::2]):
            mid, c = mid.strip(), c.strip().upper()
            if mid and c in ("Y", "N", "X", "A"):
                pos[mid] = c
        if not pos:
            continue                     # voice votes carry no names
        rows = byref[vid]
        tot = {"Y": 0, "N": 0, "X": 0, "E": 0, "A": 0}
        for c in pos.values():
            tot[c] += 1
        if len({h["History_date"] for h in rows}) > 1:
            # Still lines from more than one day under one id: keep the day whose printed totals match the record.
            def fits(h):
                t = TALLY.search(h["History_description"])
                return bool(t) and t.group(1) is not None and [int(t.group(1)), int(t.group(2))] == [tot["Y"], tot["N"]]
            days = {h["History_date"] for h in rows if fits(h)}
            if len(days) != 1:
                run.problem(f"{session} vote {vid} is linked to bills on different days in the official history; left out")
                continue
            rows = [h for h in rows if h["History_date"] in days]
        keys = list(dict.fromkeys(h["Bill_id"].strip() for h in rows))
        if all(re.match(r"^[HS][JR]\d", k) and CEREMONIAL.match((bills.get(k) or {}).get("title", "")) for k in keys):
            skipped += 1
            continue
        first = next(h for h in rows if h["Bill_id"].strip() == keys[0])
        desc = re.sub(r"^[HSCG] ", "", first["History_description"].strip())
        t = TALLY.search(desc)
        act = re.sub(r"\s+", " ", TALLY.sub("", desc).replace("Block Vote", "")).strip()
        block = len(keys) > 1 or "Block Vote" in desc
        date = _iso(first["History_date"])
        seq = int(vid[2:]) if ch == "s" else int(vid[3:])
        rec = {"id": f"{session}-{ch}-{seq}", "ch": ch, "session": session, "seq": seq, "ref": vid, "date": date,
               "bill": keys[0], "q": "", "act": act, "res": result_of(act), "tot": tot,
               "src": f"{LIS}/vote-details/{keys[0]}/{code}/{vid}", "pos": pos}
        if block:
            rec["bills"] = keys
        if t:
            y, n, a = (t.group(1), t.group(2), t.group(3)) if t.group(1) else (t.group(4), t.group(5), t.group(6))
            printed = [int(y), int(n), int(a or 0)]
            if printed != [tot["Y"], tot["N"], tot["A"]]:
                rec["printed"] = printed          # the history line's totals differ from the member-by-member record
            if t.group(7):
                rec["chair"] = "Y" if t.group(7).lower().startswith(("y", "a")) else "N" if t.group(7).lower().startswith("n") else t.group(7)
        d = {}
        for mid in pos:
            m = members.get(mid)
            if not m:
                name = lis_members.get(mid)
                if mid not in unknown:
                    run.problem(f"{name or mid} voted on {date} but is not on the current member lists; their district is unknown "
                                f"(add them to FORMER in pipeline/state_va.py)")
                    unknown.add(mid)
                if name:
                    parts = re.sub(r",? (Jr\.|Sr\.|II|III|IV)$", "", name).split(" ")
                    members[mid] = {"id": mid, "ch": "s" if mid.startswith("S") else "h", "name": name, "last": parts[-1],
                                    "first": " ".join(parts[:-1]), "current": False, "d": None, "party": ""}
                continue
            s = seat_on(m, date)
            if s and s[1]:
                d[mid] = s[1]
        rec["d"] = d
        seen.add(rec["id"])
        p = folder / f"{ch}-{seq:06d}.json"
        old = read_json(p, None)
        if old != rec:
            write_json(p, rec)
            if old is None:
                run.changed.append(rec["id"])
            saved += 1
    before = ((meta.get("sessions") or {}).get(session) or {}).get("votes") or 0
    if before and len(seen) < before * 0.9:
        # Far fewer votes than last time: more likely a cut-off or changed file than real corrections.
        run.problem(f"{session}: the official files list {len(seen)} floor votes, down from {before}; kept the saved votes")
        return
    for p in folder.glob("*.json"):          # a vote LIS no longer lists (corrected record) is removed
        rec = read_json(p, {}) or {}
        if rec.get("id") and rec["id"] not in seen:
            p.unlink()
            print(f"  removed {rec['id']}: no longer in the official vote file")
    meta["unknown_members"] = sorted(unknown)
    meta.setdefault("sessions", {})[session] = {"votes": len(seen), "checked": run.today.isoformat()}
    print(f"Virginia {session}: {len(seen)} floor votes ({saved} new or changed, {skipped} ceremonial skipped)", flush=True)


def update_session(run: Run, session: str, members: dict, meta: dict) -> None:
    """Read one session's files. Sessions from earlier years are re-read weekly (Mondays) for late corrections."""
    info = (meta.get("sessions") or {}).get(session) or {}
    if (int(session[:4]) < run.today.year and info.get("checked") and run.today.weekday() != 0
            and not run.args.sessions):
        return
    try:
        raw_votes = get_file(run, session, "VOTE.CSV")
        hist_raw = get_file(run, session, "HISTORY.CSV")
        bills_raw = get_file(run, session, "BILLS.CSV")
        mem_raw = get_file(run, session, "Members.csv", required=False)
    except FetchError as e:
        run.problem(f"{session} files could not be read ({e}); kept the saved votes")
        return
    hrows = csv_rows(hist_raw)
    history = [dict(zip(hrows[0], r)) for r in hrows[1:]] if hrows else []
    lis_members = {r[1].strip(): r[2].strip() for r in csv_rows(mem_raw)[1:] if len(r) >= 3} if mem_raw else {}
    if lis_members:
        meta["member_session"] = max(meta.get("member_session") or "", lis_code(session))
    bills = update_bills(run, session, bills_raw, history)
    update_votes(run, session, members, meta, bills, raw_votes, history, lis_members)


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
    for session in sessions_for(run):
        update_session(run, session, members, meta)
    if any(not m.get("current") and m.get("d") is None for m in members.values()):
        doc = read_json(run.dir / "members.json", {}) or {}
        known = {m["id"] for m in doc.get("members", [])}
        doc["members"] = doc.get("members", []) + [m for m in members.values() if m["id"] not in known]
        write_json(run.dir / "members.json", doc, pretty=True)
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
                 "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(args, "email_run", False))}, pretty=True)
    return run
