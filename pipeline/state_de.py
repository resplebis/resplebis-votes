"""Delaware General Assembly connector for the state legislatures pages.

Official sources (legis.delaware.gov, the data feeds its own pages use; no key needed), read in
order and politely:

  members     /json/House/GetRepresentatives, /json/Senate/GetSenators (district, party), and each
              member's page /AssemblyMember/{GA}/{LastName} (email, years of service, portrait)
  bills       /json/AllLegislation/GetAllLegislation for each General Assembly (GA 153 = 2025-2026)
  votes       for each bill, /json/BillDetail/GetVotingReportsByLegislationId (its roll calls), then
              /json/RollCall/GetRollCallVoteByRollCallId (each member's vote). The site's list of all
              roll calls was not working when this was built, so votes are found bill by bill.

A roll call is published only when every name on it is matched to a member and the counts add up
to the totals the General Assembly gives for it. Anything else is held back and listed on the page.
"""
from __future__ import annotations

import base64
import datetime as dt
import html as htmlmod
import io
import re
import time
import unicodedata
import urllib.error
import urllib.parse

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://legis.delaware.gov"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "DE", "slug": "delaware", "name": "Delaware", "body": "Delaware General Assembly", "capital": "Dover",
    # 41 House and 21 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 21, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 41,
              "district": "Representative district"},
    },
    "districts": 41,
    # The 154th General Assembly (elected November 2026) and the 153rd before it (2025-2026).
    "term": {"start": "2026-11-04", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {"h": 21, "s": 11},
    "zooms": [
        ["Wilmington area", [-75.72, 39.64, -75.44, 39.84]],
        ["Newark area", [-75.82, 39.6, -75.6, 39.74]],
        ["Dover area", [-75.66, 39.05, -75.42, 39.25]],
    ],
    "words": {"X": "Not voting", "E": "Conflict", "A": "Absent"},
    "tally": [["X", "not voting"], ["E", "conflict"], ["A", "absent"]],
    "page": {"VOTE": "roll call"},
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/AllLegislation",
        "voter_lookup": "https://ivote.de.gov/VoterView",
        "boundaries": "https://legis.delaware.gov/",
        "elections": "https://elections.delaware.gov/",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='10'"},
    "about": {
        "sources": "Roll call votes, bills and members: the <a href=\"https://legis.delaware.gov/\" rel=\"noopener\">Delaware General Assembly</a>’s "
                   "website, from the data its own pages show (each bill’s roll calls and each member’s vote). Photos: official portraits from the same site. "
                   "District map: the U.S. Census Bureau’s copy of Delaware’s 2022 House and Senate districts. Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Delaware has 41 Representative districts and 21 Senate districts. They are drawn separately, so a House district and the Senate district "
                     "with the same number are different places. Your address has one representative and one senator. Use the House and Senate buttons above the "
                     "map to switch maps. Near a district line, the Department of Elections’ <a href=\"https://ivote.de.gov/VoterView\" rel=\"noopener\">voter lookup</a> "
                     "shows the districts on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded yes or no. <b>Conflict:</b> the member declared a conflict of interest and did not vote. <b>Not voting</b> and "
                 "<b>Absent:</b> as recorded on the roll call. <b>Not in office:</b> the member was not serving when the vote happened. Outcomes (Passed, "
                 "Defeated…) are as recorded on the roll call. Each roll call lists the share of votes it needed (for example a majority or three-fourths).",
        "listed": "Every recorded roll call on a bill, resolution or amendment in the 153rd General Assembly (2025-2026) and the 154th (from 2027). "
                  "Ceremonial resolutions (honors, recognitions and commemorative days) adopted with fewer than 10% voting no are not listed. "
                  "Votes on nominations (Senate confirmations) and committee votes are not included yet.",
        "who": "Party is shown as listed by the General Assembly.",
    },
}

NEEDED = {"SM": "a simple majority", "2/3": "two-thirds", "3/4": "three-fourths", "3/5": "three-fifths"}
VOTE_CODE = {"Y": "Y", "N": "N", "X": "X", "NV": "X", "C": "E", "A": "A"}   # X = not voting (as the official PDF counts it)
CHAMBER = {1: "s", 2: "h"}
TOTALS = {"Y": "YesTotal", "N": "NoTotal", "X": "NotVotingTotal", "E": "ConflictTotal", "A": "AbsentTotal"}
# A ceremonial resolution (honors, recognitions, commemorative days) is left out only when the vote on it was
# nearly unanimous (fewer than 10% Nays): a divided vote is news, whatever the resolution says. A title that
# also urges, declares, supports or proposes something is never ceremonial (the same rule as Pennsylvania's).
CEREMONIAL = re.compile(r"\b(recogniz\w*|honoring|commemorat\w*|congratulat\w*|mourning|memory of|designating .* as .* (day|week|month))\b", re.I)
NOT_CEREMONIAL = re.compile(r"constitutional amendment|\b(urg(es|ing)?|declar(es|ing)?|condemn(s|ing)?|reiterat\w*|support(s|ing)?|oppos(es|ing)?|"
                            r"call(s|ing)? (on|upon)|request(s|ing)?|direct(s|ing)?|establish(es|ing)?|requir(es|ing)?|amend(s|ing)|"
                            r"appropriat\w*|propos(es|ing)|petition(s|ing)?|disapprov\w*|rules? of the|memorializ\w*|encourag\w*|"
                            r"calling for|should)\b", re.I)
RESOLUTION = re.compile(r"^(H|S)(R|CR|JR)\d")
# Raised when the rule above changes: each Assembly's resolutions are then read again once (meta.json "ceremonial_rule").
# 2 (December 2026): before this, a ceremonial resolution was left out however the vote went.
CEREMONIAL_RULE = 2
# Delaware roll calls do not name the step; on a bill or resolution they are passage votes.
KEY_STEP = re.compile(r"^Roll call(?! on an amendment)", re.I)
AMEND = re.compile(r"amendment", re.I)
PHOTO_SIZE = (208, 256)


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().strip()


def parse_bill(text: str):
    """'HB 500', 'hb500', 'HS 1 for HB 5', 'SCR 3' -> 'HB500', 'HS1FORHB5', 'SCR3'."""
    t = re.sub(r"\s+", "", str(text or "")).upper()
    return t if re.fullmatch(r"(H|S)(B|R|CR|JR|S\d+FOR(H|S)B)\d+|(H|S)A\d+TO(H|S)\w+", t) else None


def bill_label(key: str) -> str:
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    if m:
        return f"{m.group(1)} {m.group(2)}"
    m = re.fullmatch(r"(H|S)S(\d+)FOR(H|S)B(\d+)", key or "")
    if m:
        return f"{m.group(1)}S {m.group(2)} for {m.group(3)}B {m.group(4)}"
    m = re.fullmatch(r"((H|S)A)(\d+)TO(.+)", key or "")
    if m:
        return f"{m.group(1)} {m.group(3)} to {bill_label(m.group(4))}"
    return key


def ga_session(ga: int) -> str:
    """General Assembly 153 -> '2025ga153' (each Assembly starts in an odd year)."""
    return f"{1719 + 2 * ga}ga{ga}"


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 153' or 'session: 2026' (any year of the Assembly); default from 'added'."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"\d{3}", v):
        return ga_session(int(v))
    if re.fullmatch(r"\d{4}(ga\d{3})?", v):
        return ga_session((int(v[:4]) - 1719) // 2) if not v[4:] else v
    if v:
        return None
    return ga_session((added.year - 1719) // 2)


def session_key(session: str) -> str:
    """'2025ga153' -> '153' (what promote.py writes as  session: 153)."""
    m = re.fullmatch(r"\d{4}ga(\d{3})", session or "")
    return m.group(1) if m else ""


def item_key(code: str):
    """A bill-list entry's bill. 'HB 5 w/ HA 1' and 'HB 5 -HA 1' (the bill with or without an
    amendment, listed as their own entries) belong to HB 5."""
    return parse_bill(code) or parse_bill(re.split(r"\s+(?:w/|-)", code or "")[0])


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def public_config(meta: dict) -> dict:
    return {}


def is_ceremonial(key: str, title: str) -> bool:
    return bool(RESOLUTION.match(key or "") and CEREMONIAL.search(title or "") and not NOT_CEREMONIAL.search(title or ""))


def skip_ceremonial(key: str, title: str, tot: dict) -> bool:
    """Left out: a ceremonial resolution adopted with fewer than 10% Nays."""
    return is_ceremonial(key, title) and tot.get("N", 0) < 0.1 * max(1, tot.get("Y", 0) + tot.get("N", 0))


def lines_of(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", page, flags=re.S | re.I)
    page = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr|td|span|a|dd|dt)>", "\n", page)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", " ", page))
    return [ln for ln in (re.sub(r"\s+", " ", x).strip() for x in text.splitlines()) if ln]


def vote_date(local: str, stamp: str) -> str:
    """The roll call's own local date ('7/1/26 04:12 AM' -> '2026-07-01'); else from the timestamp,
    read in Eastern time (UTC-4 in summer, UTC-5 in winter)."""
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", local or "")
    if m:
        y = int(m.group(3))
        return dt.date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))).isoformat()
    m = re.search(r"\d{10,}", stamp or "")
    if not m:
        return ""
    t = dt.datetime.fromtimestamp(int(m.group(0)) / 1000, dt.timezone.utc)
    return (t - dt.timedelta(hours=4 if 3 <= t.month <= 10 else 5)).date().isoformat()


BUDGET_MINUTES = 60        # Delaware's share of the daily job; the rest is picked up on the next run
MAX_FAILURES = 8           # consecutive failed requests before Delaware stops for the day


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.failures = 0
        self.dir = data / "states" / "de"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Delaware): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, **kw):
        time.sleep(0.15)
        return fetch(url, **kw)

    def grid(self, path: str, extra: str = "", page_size: int = 500) -> list:
        """All rows of one of the site's data grids (they answer form posts, page by page)."""
        import json
        import urllib.request
        rows, page = [], 1
        while True:
            time.sleep(0.15)
            body = f"sort=&page={page}&pageSize={page_size}&group=&filter={extra}".encode()
            for attempt in range(4):
                try:
                    req = urllib.request.Request(SITE + path, data=body, method="POST", headers={
                        "User-Agent": "votes-map-bot/1.0", "X-Requested-With": "XMLHttpRequest",
                        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
                    with urllib.request.urlopen(req, timeout=90) as r:
                        if "/Error" in r.geturl():
                            raise FetchError(f"{path} answered with its error page")
                        text = r.read().decode("utf-8")
                        d = json.loads(text) if text.strip() else {"Data": [], "Total": 0}
                    break
                except (OSError, ValueError) as e:
                    if attempt == 3:
                        raise FetchError(f"{path}: {type(e).__name__}") from None
                    time.sleep(3 * 2 ** attempt)
            got = d.get("Data") or []
            rows += got
            if len(rows) >= int(d.get("Total") or 0) or not got:
                return rows
            page += 1

    def post(self, path: str, data: dict) -> dict:
        import json
        import urllib.request
        time.sleep(0.15)
        for attempt in range(4):
            try:
                req = urllib.request.Request(SITE + path, data=urllib.parse.urlencode(data).encode(), method="POST", headers={
                    "User-Agent": "votes-map-bot/1.0", "X-Requested-With": "XMLHttpRequest",
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
                with urllib.request.urlopen(req, timeout=90) as r:
                    if "/Error" in r.geturl():
                        raise FetchError(f"{path} answered with its error page")
                    return json.loads(r.read().decode("utf-8"))
            except (OSError, ValueError) as e:
                if attempt == 3:
                    raise FetchError(f"{path}: {type(e).__name__}") from None
                time.sleep(3 * 2 ** attempt)
        return {}


# ---------------------------------------------------------------- members

def parse_member_page(page: str) -> dict:
    L = lines_of(page)
    out = {}
    head = next((ln for ln in L if re.match(r"^(Senator|Representative) .+ \([A-Z]\)$", ln)), "")
    m = re.match(r"^(Senator|Representative) (.+) \(([A-Z])\)$", head)
    if m:
        out["ch"] = "s" if m.group(1) == "Senator" else "h"
        out["name"], out["party"] = m.group(2), m.group(3)
    d = next((re.match(r"^\((SD|RD) (\d+)\)$", ln) for ln in L if re.match(r"^\((SD|RD) \d+\)$", ln)), None)
    if d:
        out["d"] = d.group(2)
    out["email"] = next((ln for ln in L if re.fullmatch(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", ln, re.I)), "")
    svc = next((L[k + 1] for k in range(len(L) - 1) if L[k] == "Legislative Service"), "")
    sm = re.search(r"([A-Z][a-z]+) (\d{1,2}), (\d{4})", svc)
    if sm:
        months = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
        if sm.group(1).lower() in months:
            out["since"] = dt.date(int(sm.group(3)), months.index(sm.group(1).lower()) + 1, int(sm.group(2))).isoformat()
            out["since_exact"] = True
    try:
        a = L.index("Committees", next(k for k, ln in enumerate(L) if ln.startswith("Sponsored Legislation")))
        b = next(k for k in range(a + 1, len(L)) if L[k] in ("Legislator Detail Feeds", "Contact Legislative Hall"))
        out["committees"] = [ln for ln in L[a + 1:b] if ln != "No Committees Listed" and not ln.startswith("http")]
    except (StopIteration, ValueError):
        out["committees"] = []
    img = re.search(r'class="img-avatar" src="data:image[^;]*;base64,([^"]+)"', page)
    if img:
        out["_photo"] = img.group(1)
    out["office"] = ["Legislative Hall, 411 Legislative Avenue", "Dover, DE 19901"]
    return out


def update_members(run: Run, current_ga: int) -> dict:
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    found = {}
    try:
        for ch, p in (("h", "/json/House/GetRepresentatives"), ("s", "/json/Senate/GetSenators")):
            rows = run.grid(p)
            seats = CONFIG["chambers"][ch]["seats"]
            if len([r for r in rows if r.get("PersonId")]) < seats * 0.85:
                run.problem(f"only {len(rows)} of {seats} {CONFIG['chambers'][ch]['name']} members found on the official list; kept the saved list")
                return members
            for r in rows:
                if not r.get("PersonId"):
                    continue          # a vacant seat
                last = (r.get("PersonLastName") or "").strip()
                found[f"p{r['PersonId']}"] = {
                    "id": f"p{r['PersonId']}", "ch": ch, "name": (r.get("PersonFullName") or "").strip(), "last": last,
                    "first": (r.get("PersonFirstName") or "").strip(), "d": str(r.get("DistrictNumber") or ""),
                    "party": (r.get("PartyCode") or "").strip(), "leader": None,
                    "url": f"{SITE}/LegislatorDetail?personId={r['PersonId']}"}
    except FetchError as e:
        run.problem(f"member lists could not be read ({e}); kept the saved list")
        return members
    for ch in "hs":
        roster_check.listed(run, ch, [(r["d"], r["name"]) for r in found.values() if r["ch"] == ch])
    today = run.today.isoformat()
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
    stale = (run.today - dt.timedelta(days=6)).isoformat()
    todo = [m for m in members.values() if m.get("current") and (m.get("details_checked") or "") < stale]
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    photos = run.dir / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    from PIL import Image, ImageOps
    for m in todo:
        try:
            det = parse_member_page(run.get(m["url"]))
        except FetchError as e:
            run.problem(f"member page for {m['name']} could not be read ({e})")
            continue
        raw = det.pop("_photo", None)
        if raw and not run.args.skip_photos:
            try:
                img = ImageOps.fit(Image.open(io.BytesIO(base64.b64decode(raw))).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
                out = io.BytesIO()
                img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
                (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
            except Exception:
                pass
        for k in ("email", "since", "since_exact", "committees", "office"):
            if det.get(k) not in (None, ""):
                m[k] = det[k]
        m["details_checked"] = today
    write_json(path, {"checked": today, "members": sorted(members.values(), key=lambda m: (m["ch"], m.get("last", "")))}, pretty=True)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Delaware members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators "
          f"({len(todo)} member pages read)", flush=True)
    return members


def name_matches(people: list, short: str) -> list:
    """Members a roll call name can mean: 'Bolden' (last name), 'D. Short' or 'Kamela Smith' (first
    name or initial, then last name) when two members share a last name."""
    s = fold(short).replace(".", "")
    exact = [m for m in people if fold(m.get("last")) == s]
    if exact:
        return exact
    first, _, last = s.partition(" ")
    return [m for m in people if last and fold(m.get("last")) == last and fold(m.get("first") or m.get("name")).startswith(first)]


def page_slug(person_id) -> str:
    """The name the site uses in a member's page address ('MinorBrown', 'DShort'), from its own link."""
    import urllib.request

    class _Stop(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        urllib.request.build_opener(_Stop).open(urllib.request.Request(
            f"{SITE}/LegislatorDetail?personId={person_id}", headers={"User-Agent": "votes-map-bot/1.0"}), timeout=60)
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") or ""
        m = re.match(r"^/AssemblyMember/\d+/([^/?#]+)", loc)
        return urllib.parse.unquote(m.group(1)) if m else ""
    except OSError:
        return ""
    return ""


def former_member(run: Run, members: dict, ga: int, ch: str, short: str):
    """A name on an older roll call that is not a current member: read their page for that Assembly."""
    mid = f"{ch}-{ga}-{re.sub(r'[^a-z0-9]+', '-', fold(short)).strip('-')}"
    if mid in members:
        return members[mid]
    try:
        det = parse_member_page(run.get(f"{SITE}/AssemblyMember/{ga}/{urllib.parse.quote(short)}"))
    except FetchError:
        return None
    same = [x for x in members.values() if x.get("current") and det.get("name")
            and fold(x["name"]).replace(".", "") == fold(det["name"]).replace(".", "")]
    if same and same[0].get("ch") == ch:
        # A current member (the roll call wrote their name differently): their record, not a new one.
        same[0]["served"] = sorted(set(same[0].get("served") or []) | {ga})
        return same[0]
    if det.get("ch") != ch or not det.get("d"):
        return det if det.get("name") else None          # now in the other chamber: placed by the roll call
    parts = det["name"].split(" ")
    m = {"id": mid, "ch": ch, "name": det["name"], "last": short, "first": " ".join(parts[:-1]), "d": det["d"],
         "party": det.get("party", ""), "current": False, "ga": ga, "source": f"{SITE}/AssemblyMember/{ga}/{short}"}
    members[mid] = m
    print(f"  former member: {m['name']} ({ch} {m['d']}, GA {ga})", flush=True)
    return m


def placed_member(members: dict, ga: int, ch: str, short: str, det: dict, d: str) -> dict:
    """A member who has since moved to the other chamber: their seat on this roll call is the one
    district no other member on it holds (each district elects one member)."""
    mid = f"{ch}-{ga}-{re.sub(r'[^a-z0-9]+', '-', fold(short)).strip('-')}"
    parts = det["name"].split(" ")
    m = {"id": mid, "ch": ch, "name": det["name"], "last": short, "first": " ".join(parts[:-1]), "d": d,
         "party": det.get("party", ""), "current": False, "ga": ga,
         "source": f"district from GA {ga} roll calls: the only {CONFIG['chambers'][ch]['district']} not held by another member"}
    members[mid] = m
    print(f"  placed by roll call: {m['name']} ({ch} {d}, GA {ga})", flush=True)
    return m


# ---------------------------------------------------------------- bills and roll calls

def assemblies(run: Run) -> list[int]:
    """This term's General Assemblies, from the site's own list of them."""
    term = CONFIG["term"]
    try:
        page = run.get(SITE + "/RollCall")
        gas = {int(x) for x in re.findall(r'<option[^>]*\bvalue="(\d{3})"', page)}
    except FetchError as e:
        run.problem(f"the list of General Assemblies could not be read ({e}); used the one sitting now")
        gas = set()
    gas.add((run.today.year - 1719) // 2)          # 2026 -> 153 (the 154th's members are listed from November 2026)
    return sorted(g for g in gas if term["first_year"] <= 1719 + 2 * g <= term["last_year"])


def update_votes(run: Run, ga: int, members: dict, meta: dict) -> None:
    session = ga_session(ga)
    state = meta.setdefault("bills_seen", {}).setdefault(session, {})
    held = meta.setdefault("held", {})
    if int(session[:4]) + 1 < run.today.year and run.today.weekday() != 0 and state and not run.args.sessions:
        return          # an earlier Assembly: its bill list is re-checked on Mondays
    try:
        items = run.grid("/json/AllLegislation/GetAllLegislation", f"&selectedGA%5B0%5D={ga}&sponsorName=&fromIntroDate=&toIntroDate=&coSponsorCheck=false")
    except FetchError as e:
        run.problem(f"bill list for GA {ga} could not be read ({e}); kept the saved votes")
        return
    bills, titles = {}, {}
    # Some bills are listed only as amended versions ('HB 75 w/ SA 3'); those give the bill its title and record.
    plain = sorted(items, key=lambda b: not parse_bill(b.get("LegislationDisplayCode") or ""))
    for b in plain:
        key = item_key(b.get("LegislationDisplayCode") or "")
        if key and not titles.get(key):
            titles[key] = (b.get("ShortTitle") or b.get("LongTitle") or "").strip()
    for b in plain:
        code = b.get("LegislationDisplayCode") or ""
        key = parse_bill(code) or item_key(code)
        if not key or (key in bills and not parse_bill(code)):
            continue          # an amended version of a bill that is listed itself: its votes are filed under the bill
        # An amendment's parent comes from its own number ('HA 1 to HS 2 for HB 70' -> HS 2 for HB 70): the
        # site's parent field is cut short for substitutes ('HS 2'). Its title is the bill's underneath.
        m = re.fullmatch(r"[HS]A\d+TO(.+)", key)
        parent = m.group(1) if m else parse_bill(b.get("AmendmentParentLegislationDisplayCode") or "") or ""
        base = re.sub(r"^(?:[HS]A\d+TO)+", "", parent)
        own = titles.get(key, "")
        bills[key] = {"title": own or (f"Amendment to {bill_label(parent)}: {titles.get(base, '')}".rstrip(": ") if parent else ""), "synopsis": (b.get("Synopsis") or "")[:600],
                      "status": (b.get("StatusName") or "").strip(), "chapter": "", "passed": (b.get("StatusName") or "") in ("Signed", "Passed"),
                      "sponsor": (b.get("Sponsor") or "").strip(), "lid": b.get("LegislationId"),
                      "url": f"{SITE}/BillDetail?LegislationId={b.get('LegislationId')}", "long": (b.get("LongTitle") or "")[:300]}
    path = run.dir / "bills" / f"{session}.json"
    if not bills and path.exists() and (read_json(path, {}) or {}).get("bills"):
        run.problem(f"the bill list for GA {ga} came back empty; kept the saved list and votes")
        return
    write_json(path, {"session": session, "checked": run.today.isoformat(), "bills": bills})
    rule = meta.setdefault("ceremonial_rule", {})
    if rule.get(session) != CEREMONIAL_RULE:
        # The rule for leaving out ceremonial resolutions changed, and roll calls it left out were not
        # saved: forget that this Assembly's resolutions were read, so they are read again (once).
        again = 0
        for b in items:
            lid = str(b.get("LegislationId") or "")
            if RESOLUTION.match(item_key(b.get("LegislationDisplayCode") or "") or "") and state.pop(lid, None) is not None:
                again += 1
        rule[session] = CEREMONIAL_RULE
        print(f"Delaware GA {ga}: the ceremonial rule changed; {again} resolutions are read again", flush=True)
    folder = run.dir / "votes" / session
    folder.mkdir(parents=True, exist_ok=True)
    by_chamber = {ch: [m for m in members.values() if m.get("ch") == ch] for ch in ("h", "s")}
    checked = new = 0
    for b in items:
        key = item_key(b.get("LegislationDisplayCode") or "")
        lid = b.get("LegislationId")
        if not key or not lid:
            continue
        stamp = str(b.get("LegislationStatusDateTime") or "")
        if state.get(str(lid)) == stamp:
            continue          # nothing new on this bill since it was last checked
        if checked >= run.args.max_new:
            break             # the rest on the next run
        if time.monotonic() - run.started > BUDGET_MINUTES * 60:
            run.problem(f"GA {ga}: stopped after {BUDGET_MINUTES} minutes; the remaining bills are read on the next run")
            break
        if run.failures >= MAX_FAILURES:
            run.problem(f"GA {ga}: the website stopped answering ({run.failures} failed requests in a row); the rest is read on the next run")
            break
        try:
            reports = run.grid(f"/json/BillDetail/GetVotingReportsByLegislationId?legislationId={lid}", page_size=100)
            run.failures = 0
        except FetchError as e:
            run.failures += 1
            run.problem(f"{bill_label(key)} roll calls could not be read ({e}); will retry")
            continue
        checked += 1
        ok = True
        for rc in reports:
            ch = CHAMBER.get(rc.get("ChamberId"))
            rid = rc.get("RollCallId")
            if not ch or not rid:
                continue
            p = folder / f"{ch}-{int(rid):07d}.json"
            hk = f"{session}:{ch}-{rid}"
            if p.exists() and hk not in held:
                continue
            # A nearly unanimous ceremonial resolution is left out, by the totals the General Assembly gives
            # for it, before its member-by-member record is read.
            if skip_ceremonial(key, bills.get(key, {}).get("title", ""), {"Y": int(rc.get("YesTotal") or 0), "N": int(rc.get("NoTotal") or 0)}):
                held.pop(hk, None)
                continue
            try:
                detail =(run.post("/json/RollCall/GetRollCallVoteByRollCallId", {"rollCallId": rid}) or {}).get("Model") or {}
                run.failures = 0
            except FetchError as e:
                run.failures += 1
                run.problem(f"roll call {rid} ({bill_label(key)}) could not be read ({e}); will retry")
                ok = False
                continue
            date = vote_date(detail.get("TakenAtDateTime"), rc.get("TakenAtDateTime"))
            pos, d, why, pending = {}, {}, "", []
            for v in detail.get("AssemblyMemberVotes") or []:
                short = (v.get("ShortName") or "").strip()
                code = VOTE_CODE.get((v.get("SelectVoteTypeCode") or "").strip().upper())
                if not code:
                    why = f"vote value {v.get('SelectVoteTypeCode')!r} is new to this page"
                    break
                cands = list({m["id"]: m for m in name_matches(by_chamber[ch], short)}.values())
                cands = [m for m in cands if (m.get("current") and ga in m.get("served", [ga]))
                         or m.get("ga") == ga or (not m.get("current") and (m.get("left") or "") > date)]
                m = cands[0] if len(cands) == 1 else None
                if not m and not cands:
                    m = former_member(run, members, ga, ch, short)
                    if m and "id" not in m:
                        pending.append((short, code, m))
                        continue
                    if m and all(x["id"] != m["id"] for x in by_chamber[ch]):
                        by_chamber[ch].append(m)
                if not m:
                    why = f"the name {short!r} could not be matched to one member"
                    break
                pos[m["id"]] = code
                d[m["id"]] = m["d"]
            if pending and not why:
                open_seats = sorted(set(str(n) for n in range(1, CONFIG["chambers"][ch]["seats"] + 1)) - set(d.values()), key=int)
                if len(pending) == 1 and len(open_seats) == 1 and not int(rc.get("VacantTotal") or 0):
                    short, code, det = pending[0]
                    m = placed_member(members, ga, ch, short, det, open_seats[0])
                    by_chamber[ch].append(m)
                    pos[m["id"]], d[m["id"]] = code, m["d"]
                else:
                    why = f"{', '.join(repr(x[0]) for x in pending)} could not be placed in a district"
            tot = {c: 0 for c in TOTALS}
            for c in pos.values():
                tot[c] += 1
            given = {c: int(rc.get(TOTALS[c]) or 0) for c in TOTALS}
            # Delaware counts a member who declares a conflict as "not voting" too.
            if tot["X"] + tot["E"] == given["X"] and tot["X"] != given["X"]:
                given["X"] = tot["X"]
            if not why and any(tot[c] != given[c] for c in TOTALS):
                why = "the member-by-member votes do not add up to the totals given for it"
            if why:
                if hk not in held:
                    run.problem(f"{rc.get('ChamberName')} roll call {rid} on {bill_label(key)} held back: {why}")
                held[hk] = {"since": (held.get(hk) or {}).get("since", run.today.isoformat()), "ch": ch, "seq": rid, "session": session,
                            "url": f"{SITE}/json/RollCallController/GenerateRollCallPdf?rollCallId={rid}&chamberId={rc.get('ChamberId')}",
                            "why": why, "label": f"{bill_label(key)} ({date})"}
                ok = False          # read this bill again on the next run
                continue
            held.pop(hk, None)
            res = (rc.get("RollCallResultTypeName") or detail.get("RollCallStatus") or "").strip()
            need = (rc.get("VoteRequirementCode") or "").strip()
            rec = {"id": f"{session}-{ch}-{rid}", "ch": ch, "session": session, "seq": int(rid), "date": date, "bill": key, "q": "",
                   "act": ("Roll call on an amendment" if re.match(r"^(H|S)A\d", key) else "Roll call") + (f" (needed {NEEDED.get(need, need)})" if need else ""),
                   "res": res, "tot": tot,
                   "src": f"{SITE}/json/RollCallController/GenerateRollCallPdf?rollCallId={rid}&chamberId={rc.get('ChamberId')}",
                   "bill_url": bills.get(key, {}).get("url", ""), "pos": pos, "d": d}
            write_json(p, rec)
            run.changed.append(rec["id"])
            new += 1
        if ok:
            state[str(lid)] = stamp
    meta.setdefault("sessions", {})[session] = {"checked": run.today.isoformat(), "votes": len(list(folder.glob("*.json")))}
    print(f"Delaware GA {ga}: {len(items)} bills and resolutions, {checked} checked for new roll calls, {new} roll calls saved", flush=True)


_GAS: list[int] = []


def assemblies_cache(run: Run) -> list[int]:
    if not _GAS:
        _GAS.extend(assemblies(run))
    return _GAS


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    gas = [int(s[-3:]) for s in args.sessions] if args.sessions else assemblies_cache(run)
    _GAS[:] = sorted(set(_GAS) | set(gas))
    members = update_members(run, max(_GAS))
    try:
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; roll calls not read")
        else:
            served_in(run, members, [g for g in _GAS if g < max(_GAS)])
            for ga in gas:
                update_votes(run, ga, members, meta)
    finally:
        finish(run, members, meta)
    return run


def served_in(run: Run, members: dict, earlier: list) -> None:
    """For each current member, which earlier Assemblies they sat in (their page for that Assembly
    names them), so an older roll call's last name is not given to a newer member who shares it."""
    current_ga = max(_GAS)
    for m in members.values():
        if not m.get("current"):
            continue
        served = set(m.get("served") or [current_ga]) | {current_ga}
        for ga in earlier:
            if ga in served or ga in (m.get("not_served") or []):
                continue
            if not m.get("slug"):
                time.sleep(0.15)
                m["slug"] = page_slug(m["id"][1:])
                if not m["slug"]:
                    continue          # try again on the next run
            try:
                det = parse_member_page(run.get(f"{SITE}/AssemblyMember/{ga}/{urllib.parse.quote(m['slug'])}"))
            except FetchError:
                continue          # try again on the next run
            if det.get("name") and fold(det["name"]).replace(".", "") == fold(m["name"]).replace(".", ""):
                served.add(ga)
            else:
                m.setdefault("not_served", []).append(ga)      # another member's page, or none
        m["served"] = sorted(served)
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    by_id = {x["id"]: x for x in doc.get("members", [])}
    for mid, m in members.items():
        if mid in by_id:
            by_id[mid].update({k: m[k] for k in ("served", "not_served", "slug") if k in m})
    write_json(path, {"checked": doc.get("checked"), "members": list(by_id.values())}, pretty=True)


def finish(run: Run, members: dict, meta: dict) -> None:
    """Save what this run learned, even if it stopped part way."""
    doc = read_json(run.dir / "members.json", {}) or {}
    have = {m["id"] for m in doc.get("members", [])}
    extra = [m for m in members.values() if m["id"] not in have]
    if extra:
        doc["members"] = doc.get("members", []) + extra
        write_json(run.dir / "members.json", doc, pretty=True)
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(run.args, "email_run", False))}, pretty=True)
