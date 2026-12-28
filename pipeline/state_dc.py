"""Council of the District of Columbia connector for the state legislatures pages.

Official sources, read in order and politely (one request at a time):

  members     dccouncil.gov Councilmember pages (HTML): seat (Ward 1-8, at-large, Chairman),
              party, term, Wilson Building office, phone, email, committees, official portrait
  votes       the Council's Legislative Information Management System (LIMS) public API, which
              needs a free developer key (GitHub secret DC_LIMS_API_KEY; sent as a Bearer token).
              The LIMS website itself asks automated tools not to crawl it, so only the API is used.

The Council has one chamber: 13 members, one from each of the 8 wards and 5 elected citywide
(4 at-large members and the Chairman). The page's map shows the wards; at-large members are listed
with every vote. Bills and resolutions are numbered by Council Period (B26-0123 is a bill of
Council Period 26, 2025-2026), so a bill number alone names its session.
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://dccouncil.gov"
LIMS = "https://lims.dccouncil.gov"
API = LIMS + "/api/v2/PublicData"
DCGIS = "https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/Administrative_Other_Boundaries_WebMercator/MapServer/53/query"

CONFIG = {
    "st": "DC", "slug": "dc", "name": "D.C.", "body": "Council of the District of Columbia", "capital": "Wilson Building",
    # One chamber; members represent a ward or the whole city (at-large, "AL").
    "layout": "wards",
    "page": {"LAWMAKERS": "Councilmembers", "WHERE": "at the John A. Wilson Building", "UNIT": "ward", "UNITS": "wards",
             "VOTE": "recorded vote", "BACKUP": ""},
    "chambers": {"c": {"name": "Council", "member": "Councilmember", "short": "Councilmember", "seats": 13,
                       "district": "ward", "tag": "Council"}},
    "districts": 8,
    # Council Period 26 (2025-2026) and 27 (2027-2028). Members elected in November 2026 (Chairman, two
    # at-large seats, Wards 1, 3, 5 and 6) take office January 2, 2027.
    "term": {"start": "2025-01-02", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    "majority": {"c": 7},
    "zooms": [],
    "words": {"X": "Present", "E": "Recused", "A": "Absent"},
    "tally": [["X", "present"], ["E", "recused"], ["A", "absent"]],
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": LIMS + "/Legislation/{bill}",
        "voter_lookup": "https://www.dcboe.org/voters/register-to-vote/check-voter-registration-status",
        "boundaries": "https://opendata.dc.gov/datasets/ward-from-2022",
        "elections": "https://www.dcboe.org/",
    },
    "geocoder": None,
    # Backup ward lookup by map point: DC GIS's official 2022 wards.
    "district_layer": {"url": DCGIS, "field": "WARD"},
    "about": {
        "sources": "Votes and legislation: the Council’s <a href=\"https://lims.dccouncil.gov/\" rel=\"noopener\">Legislative Information Management System</a> (LIMS), "
                   "through its public data service. Members, committees, offices and photos: the official "
                   "<a href=\"https://dccouncil.gov/councilmembers/\" rel=\"noopener\">Councilmember pages</a>. Ward map: the U.S. Census Bureau’s copy of the "
                   "2022 wards; the backup ward lookup uses <a href=\"https://opendata.dc.gov/datasets/ward-from-2022\" rel=\"noopener\">DC GIS</a>’s official ward boundaries. "
                   "Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "Wards and at-large seats",
        "districts": "The Council has 13 members. Each of the 8 wards elects one Councilmember; four at-large Councilmembers and the Chairman are elected citywide "
                     "and represent every resident. Your Councilmembers are your ward’s member plus the five citywide members. Near a ward line, the "
                     "<a href=\"https://www.dcboe.org/\" rel=\"noopener\">Board of Elections</a> shows the ward on your voter record.",
        "terms": "<b>Yes / No:</b> a recorded yes or no (shown as Yea and Nay, as for the state legislatures). <b>Present</b>, <b>Recused</b> and <b>Absent</b>: "
                 "as recorded by the Council. <b>Not in office:</b> the member was not serving when the vote happened. Outcomes (Approved, Failed…) are as recorded in LIMS. "
                 "Most Council votes are voice votes; the Council still records how each member voted, and a member can ask to be recorded as voting no or present. "
                 "Each vote says whether it was a voice vote or a roll call. Routine items adopted together are marked as on the consent agenda.",
        "listed": "Every recorded vote of the full Council on a bill or resolution, at its legislative meetings. Ceremonial resolutions are not listed. "
                  "Committee votes are not included yet.",
        "who": "Party is shown as listed on the Council’s website.",
    },
}

PARTY = {"Democratic Party": "D", "Democrat": "D", "Republican Party": "R", "Republican": "R",
         "Independent": "I", "Statehood Green Party": "G", "D.C. Statehood Green Party": "G", "Libertarian Party": "L"}
PHOTO_SIZE = (208, 256)
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
BILL_RE = re.compile(r"^\s*(B|PR|CER|CA|R|A|L|GBM|HFR|IG|MR|RC)\s*-?\s*(\d{2})\s*-\s*0*(\d+)\s*$", re.I)


# ---------------------------------------------------------------- helpers (also used by the build)

def parse_bill(text: str):
    """'B26-123', 'b26-0123', 'PR 26-45' -> 'B26-0123' (LIMS's form); None if not a legislation number."""
    m = BILL_RE.match(str(text or ""))
    return f"{m.group(1).upper()}{m.group(2)}-{int(m.group(3)):04d}" if m else None


def bill_label(key: str) -> str:
    """'B26-0123' -> 'B26-0123' (the Council writes its numbers this way)."""
    return key


def session_of_bill(key: str) -> str | None:
    """'B26-0123' -> '2025cp26': Council Period 26 began in 2025 (each period is two years, from 1975)."""
    m = re.match(r"^[A-Z]+(\d{2})-", key or "")
    if not m:
        return None
    cp = int(m.group(1))
    return f"{1975 + 2 * (cp - 1)}cp{cp}"


def bill_url(key: str, session: str) -> str:
    return CONFIG["links"]["bill"].format(bill=key)


def area_key(ch: str, d: str) -> str:
    return d or ""


def public_config(meta: dict) -> dict:
    return {}


def lines_of(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", page, flags=re.S | re.I)
    page = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr|td|span|a|dd|dt)>", "\n", page)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", " ", page))
    return [ln for ln in (re.sub(r"\s+", " ", x).strip() for x in text.splitlines()) if ln]


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r",? (Jr|Sr)\.?$", "", name).lower()).strip("-")


class Run:
    def __init__(self, data, today: dt.date, args):
        self.dir = data / "states" / "dc"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (D.C.): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, **kw):
        time.sleep(0.15)
        return fetch(url, **kw)


# ---------------------------------------------------------------- members

def parse_index(page: str) -> list[dict]:
    rows, seen = [], set()
    for url, text in re.findall(r'<a href="(https://dccouncil\.gov/council/[^"]+)"[^>]*class="button-text-link[^"]*">([^<]+)</a>', page):
        text = htmlmod.unescape(text).strip()
        m = re.match(r"^(Chairman|At-Large Councilmember|Ward (\d) Councilmember)\s+(.+)$", text)
        if not m or url in seen:
            continue
        seen.add(url)
        name = m.group(3).strip()
        d = m.group(2) or "AL"
        parts = re.sub(r",? (Jr|Sr)\.?$", "", name).split(" ")
        rows.append({"id": slug(name), "ch": "c", "name": name, "last": parts[-1], "first": " ".join(parts[:-1]), "d": d,
                     "url": url, "leader": "c" if m.group(1) == "Chairman" else None,
                     "title": "Chairman" if m.group(1) == "Chairman" else "Councilmember",
                     "county": f"Ward {d}" if d != "AL" else "All of D.C. (at-large)"})
    return rows


def parse_details(page: str) -> dict:
    L = lines_of(page)

    def after(label: str) -> str:
        try:
            return L[L.index(label) + 1]
        except (ValueError, IndexError):
            return ""

    out = {}
    party = after("Political Affiliation")
    out["party"] = PARTY.get(party, party[:1] if party else "")
    since = after("Time on Council")
    m = re.search(r"([A-Z][a-z]+)\s+(\d{4})", since) or re.search(r"\b(\d{4})\b", since)
    if m and m.lastindex == 2 and m.group(1).lower() in MONTHS:
        out["since"], out["since_exact"] = f"{m.group(2)}-{MONTHS[m.group(1).lower()]:02d}-01", False
    elif m:
        out["since"], out["since_exact"] = f"{m.group(m.lastindex)}-01-01", False
    term = re.findall(r"(\d{2})/(\d{2})/(\d{4})", after("Term"))
    if len(term) == 2:
        out["term_end"] = f"{term[1][2]}-{term[1][0]}-{term[1][1]}"
    office = after("Office")
    out["office"] = [re.sub(r",?\s*Washington,? DC \d{5}$", "", office).rstrip(", "), "Washington, DC 20004"] if office else []
    # The member's own email and phone come first on the page (staff contacts follow).
    out["email"] = next((L[k + 1] for k in range(len(L) - 1) if L[k] == "Email:" and "@" in L[k + 1]), "")
    out["phone"] = next((L[k + 1] for k in range(len(L) - 1) if L[k] == "Telephone:"), "")
    committees = []
    try:
        a = L.index("Committee Participation")
        role = ""
        for ln in L[a + 1:a + 20]:
            if ln in ("Chairperson", "Committees"):
                role = "Chair" if ln == "Chairperson" else ""
                continue
            if not re.match(r"^(Committee|Sub-?[Cc]ommittee|Special Committee)\b", ln):
                break
            name = re.sub(r"^Committee (on|of) (the )?", lambda x: "" if x.group(1) == "on" else "Committee of the ", ln)
            committees.append(f"{name} (Chair)" if role else name)
    except ValueError:
        pass
    out["committees"] = list(dict.fromkeys(committees))
    img = re.search(r'og:image" content="([^"]+)"', page)
    if img:
        out["img"] = urllib.parse.quote(img.group(1), safe=":/")
    return out


def update_members(run: Run) -> dict:
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    try:
        rows = parse_index(run.get(SITE + "/councilmembers/"))
    except FetchError as e:
        run.problem(f"the Councilmember list could not be read ({e}); kept the saved list")
        return members
    if len(rows) < 11:
        run.problem(f"only {len(rows)} of 13 Councilmembers found on the official list; kept the saved list")
        return members
    today = run.today.isoformat()
    found = {r["id"]: r for r in rows}
    roster_check.listed(run, "c", [(r["d"], r["name"]) for r in rows])
    for mid, r in found.items():
        m = members.get(mid) or {"id": mid, "first_seen": today}
        if m.get("d") and m["d"] != r["d"]:
            m.setdefault("past", []).append({"ch": "c", "d": m["d"], "since": m.get("since"), "until": today})
        m.update(r)
        m.update({"current": True, "last_seen": today})
        m.pop("left", None)
        members[mid] = m
    for m in members.values():
        if m["id"] not in found and m.get("current"):
            m["current"] = False
            m["left"] = today
            print(f"  no longer listed: {m['name']} ({m['d']})")
    stale = (run.today - dt.timedelta(days=6)).isoformat()
    todo = [m for m in members.values() if m.get("current") and (m.get("details_checked") or "") < stale]
    if run.args.max_details is not None:
        todo = todo[:run.args.max_details]
    for m in todo:
        try:
            det = parse_details(run.get(m["url"]))
        except FetchError as e:
            run.problem(f"Councilmember page for {m['name']} could not be read ({e})")
            continue
        if not det.get("party") and not det.get("email"):
            run.problem(f"Councilmember page for {m['name']} did not have the expected layout")
            continue
        m.update({k: v for k, v in det.items() if v not in (None, "")})
        m["details_checked"] = today
    write_json(path, {"checked": today, "members": sorted(members.values(), key=lambda m: (m["d"] == "AL", m["d"], m["last"]))}, pretty=True)
    cur = [m for m in members.values() if m.get("current")]
    print(f"D.C. members: {sum(m['d'] != 'AL' for m in cur)} ward, {sum(m['d'] == 'AL' for m in cur)} citywide "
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
            img = ImageOps.fit(Image.open(io.BytesIO(raw or b"")).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
        except Exception:
            continue
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        (folder / f"{m['id']}.jpg").write_bytes(out.getvalue())
        sources[m["id"]] = m["img"]
        got += 1
    write_json(folder / "_sources.json", dict(sorted(sources.items())), pretty=True)
    print(f"D.C. photos: {got} downloaded", flush=True)


# ---------------------------------------------------------------- votes (LIMS public API)

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None          # never follow a redirect with the key: report it instead


_OPENER = urllib.request.build_opener(_NoRedirect)


def api(run: Run, path: str, body=None, tries: int = 4):
    """GET (or POST, with a body) to the LIMS public API. The key goes only to lims.dccouncil.gov:
    it is sent as an unredirected header and redirects are refused. Retries server errors and
    timeouts; error messages name the path only."""
    key = os.environ.get("DC_LIMS_API_KEY", "").strip()
    last = ""
    for attempt in range(tries):
        time.sleep(0.15 if not attempt else 3 * 2 ** attempt)
        req = urllib.request.Request(API + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Accept": "application/json", "User-Agent": "votes-map-bot/1.0",
                                              **({"Content-Type": "application/json"} if body is not None else {})})
        req.add_unredirected_header("Authorization", f"Bearer {key}")
        try:
            with _OPENER.open(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in (400, 401, 403, 404) or 300 <= e.code < 400:
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, json.JSONDecodeError) as e:
            last = type(e).__name__
    raise FetchError(f"LIMS {path.split('/')[1] if '/' in path else path}: {last}")


def probe(run: Run) -> None:
    """Print summary statistics of the LIMS vote data (names and counts only; never the key).
    Used to build the vote reader; run with  states_update.py --state DC --probe."""
    import collections
    try:
        print("categories:", [(c.get("categoryId"), c.get("name")) for c in api(run, "/LegislationCategories")], flush=True)
        for cp in (26, 27):
            try:
                ms = api(run, f"/Members/{cp}")
                print(f"members {cp}:", [(m.get("id"), m.get("name"), m.get("title"), (m.get("startDate") or "")[:10], (m.get("endDate") or "")[:10]) for m in ms], flush=True)
            except Exception as e:
                print(f"members {cp} failed:", type(e).__name__, flush=True)
    except Exception as e:
        print("lookups failed:", type(e).__name__, str(e)[:200], flush=True)
    rows, off, size = [], 0, 5000
    while True:
        try:
            page = api(run, f"/LegislationVoteDetails/{size}/{off}", body={"councilPeriodId": 26})
        except Exception as e:
            print("vote page failed at", off, type(e).__name__, str(e)[:200], flush=True)
            break
        rows += page
        print("page", off, len(page), "total", (page[0].get("totalCount") if page else None), flush=True)
        if len(page) < size:
            break
        off += size
    print("rows:", len(rows), flush=True)
    if not rows:
        return
    C = collections.Counter
    print("voteType:", C(r.get("voteType") for r in rows).most_common(), flush=True)
    print("memberVote:", C(r.get("memberVote") for r in rows).most_common(), flush=True)
    print("voteResult:", C(r.get("voteResult") for r in rows).most_common(), flush=True)
    print("description:", C(r.get("description") for r in rows).most_common(30), flush=True)
    print("prefix:", C(re.sub(r"\d.*", "", r.get("legislationNumber") or "") for r in rows).most_common(), flush=True)
    print("members:", C(r.get("councilMember") for r in rows).most_common(), flush=True)
    print("keys:", sorted(rows[0].keys()), flush=True)
    key = lambda r: (r.get("legislationNumber"), r.get("voteDateForSearch"), r.get("description"), r.get("voteType"), r.get("voteResult"))
    groups = collections.defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    dup = [k for k, g in groups.items() if len({x.get("councilMember") for x in g}) != len(g)]
    print("votes (grouped):", len(groups), "groups with a member twice:", len(dup), dup[:5], flush=True)
    print("group sizes:", C(len(g) for g in groups.values()).most_common(8), flush=True)
    roll = [g for g in groups.values() if g[0].get("voteType") != "Voice Vote"]
    print("non-voice votes:", len(roll), flush=True)
    split = [(k[0], k[2], C(x.get("memberVote") for x in g).most_common()) for k, g in groups.items()
             if len({x.get("memberVote") for x in g} - {"Absent"}) > 1][:12]
    print("divided examples:", split, flush=True)
    dates = sorted(r.get("voteDateForSearch") or "" for r in rows)
    print("dates:", dates[0], dates[-1], flush=True)
    titles = C((re.sub(r"\d.*", "", k[0] or ""), (g[0].get("title") or "")[:50]) for k, g in groups.items())
    print("title samples:", [t for t, _ in titles.most_common(25)], flush=True)


VOTE_CODE = {"yes": "Y", "no": "N", "present": "X", "recused": "E", "absent": "A"}
CEREMONIAL = re.compile(r"\b(Recognition|Commemorati\w*|Appreciation|Congratulatory|Memorial|Honoring)\s+(Day\s+)?Resolution\b", re.I)
# Final votes (watchlist cards and the morning email). Consent-agenda items are routine and left out of both.
KEY_STEP = re.compile(r"^final reading(?!.*consent)", re.I)
AMEND = re.compile(r"amendment|substitute", re.I)
# Members who voted this Council Period but are no longer on the Council's member list: seat from the
# Council's records (all three served in citywide seats while all eight ward seats were filled).
FORMER = {
    "kenyan-r-mcduffie": ("Kenyan R. McDuffie", "AL", "I"),
    "robert-c-white": ("Robert C. White, Jr.", "AL", "D"),
    "doni-crawford": ("Doni Crawford", "AL", ""),
}


def council_periods(run: Run) -> list[tuple[int, str]]:
    """This term's Council Periods that have begun: [(26, "2025cp26"), ...]."""
    term, today = CONFIG["term"], run.today.isoformat()
    out = []
    for c in api(run, "/CouncilPeriods"):
        start = str(c.get("startDate") or "")[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start) or start > today:
            continue
        cp = int(c["councilPeriodId"])
        if int(start[:4]) > term["last_year"]:
            run.problem(f"Council Period {cp} has begun but is past the page's term (through {term['last_year']}); "
                        f"update CONFIG['term'] in pipeline/state_dc.py")
        elif int(start[:4]) >= term["first_year"]:
            if session_of_bill(f"B{cp}-0001") != f"{start[:4]}cp{cp}":
                run.problem(f"Council Period {cp} starts {start}, not the year session_of_bill expects; highlights may not match")
            out.append((cp, f"{start[:4]}cp{cp}"))
    return sorted(out)


LIMS_ROWS = 25000          # the most rows LIMS sends in one answer (asked for more, it sends none)


def vote_rows(run: Run, cp: int, year: int) -> tuple[list, int]:
    """Every member's vote this Council Period (which starts in `year`), and how many LIMS says there are.
    Read by date, half a year at a time and each part in one answer: LIMS does not keep its rows in the same order
    from one page to the next, so over several pages some rows repeat and others go missing."""
    asked = 0

    def ask(rows: int, dates: dict) -> tuple[list, int]:
        nonlocal asked
        asked += 1
        if asked > 60:
            raise FetchError("too many requests for one Council Period")
        got = api(run, f"/LegislationVoteDetails/{rows}/0", body={"councilPeriodId": cp, **dates}) or []
        return got, int((got[0].get("totalCount") if got else 0) or 0)

    def span(after: dt.date, to: dt.date) -> list:
        """The votes later than `after`, up to and including `to` (how LIMS reads its start and end dates)."""
        got, n = ask(LIMS_ROWS, {"voteStartDate": after.isoformat(), "voteEndDate": to.isoformat()})
        if any(not after.isoformat() < str(r.get("voteDateForSearch") or "")[:10] <= to.isoformat() for r in got):
            raise FetchError("LIMS sent votes from other dates than asked")
        if len(got) >= n:
            return got
        if (to - after).days < 2:
            raise FetchError(f"{n} rows on {to}, more than LIMS sends in one answer")
        mid = after + (to - after) // 2
        return span(after, mid) + span(mid, to)

    ends = [dt.date(year - 1, 1, 1), dt.date(year, 6, 30), dt.date(year, 12, 31), dt.date(year + 1, 6, 30), dt.date(year + 2, 12, 31)]
    for attempt in range(2):          # once more if LIMS added votes while they were read
        rows = [r for after, to in zip(ends, ends[1:]) for r in span(after, to)]
        total = ask(1, {})[1]
        if len(rows) == total:
            print(f"  read {total} member votes in {asked} requests", flush=True)
            break
    return rows, total


def update_bill_info(run: Run, cp: int, session: str) -> dict:
    """Title, status, committee and act/law numbers for bills and resolutions (LIMS bulk data, refreshed daily)."""
    path = run.dir / "bills" / f"{session}.json"
    saved = (read_json(path, {}) or {}).get("bills", {})
    bills = {}
    for cat in (1, 6):          # Bill, Resolution
        try:
            items = api(run, f"/BulkData/{cat}/{cp}", body={})
        except Exception as e:
            run.problem(f"bill list ({'bills' if cat == 1 else 'resolutions'}) for Council Period {cp} could not be read ({type(e).__name__}); kept the saved list")
            return saved
        for b in items or []:
            key = parse_bill(b.get("legislationNumber") or "")
            if not key:
                continue
            status = (b.get("status") or "").strip()
            act = (b.get("lawNumber") or b.get("actResNumber") or "").strip()
            bills[key] = {"title": (b.get("title") or "").strip(), "status": status + (f" ({act})" if act and act not in status else ""),
                          "chapter": "", "passed": status.lower() in ("enacted", "adopted", "law", "approved"),
                          "subjects": [s.strip() for s in re.split(r";|\s{2,}", b.get("committeeReferral") or "") if s.strip()],
                          "sponsor": (b.get("introducedBy") or "").strip(), "kind": (b.get("legislationSubCategory") or "").strip()}
    if bills or not path.exists():
        write_json(path, {"session": session, "checked": run.today.isoformat(), "bills": bills})
    print(f"D.C. legislation {session}: {len(bills)}", flush=True)
    return bills or saved


def update_votes(run: Run, members: dict, meta: dict) -> None:
    if not os.environ.get("DC_LIMS_API_KEY", "").strip():
        run.problem("no LIMS developer key (GitHub secret DC_LIMS_API_KEY); Council votes not read")
        return
    if getattr(run.args, "probe", False):
        probe(run)
        return
    by_slug = {m["id"]: m for m in members.values()}
    for mid, (name, d, party) in FORMER.items():
        if mid not in by_slug:
            parts = re.sub(r",? (Jr|Sr)\.?$", "", name).split(" ")
            by_slug[mid] = members[mid] = {"id": mid, "ch": "c", "name": name, "last": parts[-1], "first": " ".join(parts[:-1]),
                                           "d": d, "party": party, "current": False, "title": "Councilmember",
                                           "source": "Council records (LIMS member list)"}
    unknown = set(meta.get("unknown_members") or [])
    try:
        periods = council_periods(run)
    except Exception as e:
        run.problem(f"Council Periods could not be read ({type(e).__name__}); kept the saved votes")
        return
    for cp, session in periods:
        bills = update_bill_info(run, cp, session)
        try:
            rows, total = vote_rows(run, cp, int(session[:4]))
        except Exception as e:
            run.problem(f"Council Period {cp} votes could not be read ({type(e).__name__}); kept the saved votes")
            continue
        if len(rows) != total:
            run.problem(f"Council Period {cp}: {len(rows)} of {total} vote records read; kept the saved votes")
            continue
        if not rows and run.today.isoformat() >= f"{session[:4]}-03-01":
            # Weeks into a Council Period there are always votes: an empty answer is a problem, not news.
            run.problem(f"Council Period {cp}: LIMS returned no vote records; kept the saved votes")
            continue
        groups: dict[tuple, list] = {}
        for r in rows:
            k = (parse_bill(r.get("legislationNumber") or "") or "", str(r.get("voteDateForSearch") or "")[:10],
                 re.sub(r"\s+", " ", (r.get("description") or "").strip()), (r.get("voteType") or "").strip(),
                 (r.get("voteResult") or "").strip())
            if k[0] and k[1]:
                groups.setdefault(k, []).append(r)
        # Two votes on the same measure, day and step, recorded identically (e.g. two "Amendment
        # (Mendelson)" votes): every member appears the same number of times with the same vote.
        # They are shown as separate votes; anything less regular is held back below.
        for k in list(groups):
            g = groups[k]
            by_name: dict[str, list] = {}
            for r in g:
                by_name.setdefault(re.sub(r"\s+", " ", (r.get("councilMember") or "").strip()), []).append(r)
            n = {len(v) for v in by_name.values()}
            if len(n) == 1 and (c := n.pop()) > 1 and all(len({(x.get("memberVote") or "") for x in v}) == 1 for v in by_name.values()):
                del groups[k]
                for i in range(c):
                    groups[k + (f"#{i + 1}",)] = [v[i] for v in by_name.values()]
        # Stable numbers: each vote keeps the number it was first given (saved in meta.json).
        registry = meta.setdefault("ids", {}).setdefault(session, {})
        nxt = max(registry.values(), default=0) + 1
        alike: dict[tuple, int] = {}
        for k in groups:
            alike[k[:4]] = alike.get(k[:4], 0) + 1

        def id_key(k: tuple) -> str:
            return "|".join(k if alike[k[:4]] > 1 else k[:4])

        for k in sorted(groups, key=lambda k: (k[1], k[0], k[2])):
            ks = id_key(k)
            if ks not in registry:
                registry[ks], nxt = nxt, nxt + 1
        folder = run.dir / "votes" / session
        folder.mkdir(parents=True, exist_ok=True)
        seen, saved, skipped = set(), 0, 0
        held = meta.setdefault("held", {})
        for key in [h for h in held if h.startswith(session + ":")]:
            held[key]["seen"] = False
        for k, g in groups.items():
            num, day, desc, vtype, result = k[:5]
            title = (bills.get(num) or {}).get("title") or (g[0].get("title") or "").strip()
            if num.startswith("CER") or CEREMONIAL.search(title):
                skipped += 1
                continue
            pos, d = {}, {}
            names = [re.sub(r"\s+", " ", (r.get("councilMember") or "").strip()) for r in g]
            if len(set(names)) != len(names):
                # Two records for one member under one vote (two same-day votes recorded alike): the
                # page cannot tell them apart, so they are listed with a link to the official record.
                seq = registry[id_key(k)]
                hk = f"{session}:c-{seq}"
                if hk not in held:
                    run.problem(f"{num} {desc} on {day}: the Council's record lists a member twice; left out and listed on the page")
                held[hk] = {"since": (held.get(hk) or {}).get("since", run.today.isoformat()), "ch": "c", "seq": seq,
                            "session": session, "url": f"{LIMS}/Legislation/{num}", "seen": True,
                            "why": f"{num}, {desc} on {day}: the record lists a member twice", "label": f"{num} ({day})"}
                continue
            odd = sorted({v for v in {(r.get("memberVote") or "").strip() for r in g} if v and v.lower() not in VOTE_CODE})
            if odd:
                seq = registry[id_key(k)]
                hk = f"{session}:c-{seq}"
                if hk not in held:
                    run.problem(f"{num} {desc} on {day}: vote value(s) {odd} are new to this page; left out and listed on the page "
                                f"(add them to VOTE_CODE in pipeline/state_dc.py)")
                held[hk] = {"since": (held.get(hk) or {}).get("since", run.today.isoformat()), "ch": "c", "seq": seq,
                            "session": session, "url": f"{LIMS}/Legislation/{num}", "seen": True,
                            "why": f"{num}, {desc} on {day}: a vote recorded as {', '.join(odd)}", "label": f"{num} ({day})"}
                continue
            for name, r in zip(names, g):
                code = VOTE_CODE.get((r.get("memberVote") or "").strip().lower())
                mid = slug(name)
                m = by_slug.get(mid) or next((x for x in by_slug.values() if x.get("last") and slug(x["last"]) in mid
                                              and mid.startswith(slug(x.get("first", "x"))[:1])), None)
                if not code:
                    continue
                if not m:
                    if name not in unknown:
                        run.problem(f"{name} voted on {day} but is not on the Council's member list; their seat is unknown "
                                    f"(add them to FORMER in pipeline/state_dc.py)")
                        unknown.add(name)
                    continue
                pos[m["id"]] = code
                past = next((p for p in m.get("past") or [] if (not p.get("since") or p["since"] <= day) and day < p["until"]), None)
                d[m["id"]] = past["d"] if past else m.get("d")
            if not pos:
                continue
            tot = {"Y": 0, "N": 0, "X": 0, "E": 0, "A": 0}
            for c in pos.values():
                tot[c] += 1
            consent = bool(re.search(r",\s*CC$", desc))
            step = re.sub(r",\s*CC$", "", desc)
            step = re.sub(r"\bReading\b", "reading", step)
            act = (step or "Vote") + (" on the consent agenda" if consent else "") + (" (voice vote)" if vtype.lower().startswith("voice") else " (roll call)")
            seq = registry[id_key(k)]
            rec = {"id": f"{session}-c-{seq}", "ch": "c", "session": session, "seq": seq, "date": day, "bill": num, "q": "",
                   "act": act, "res": result, "tot": tot, "src": f"{LIMS}/Legislation/{num}", "pos": pos, "d": d}
            seen.add(rec["id"])
            p = folder / f"c-{seq:05d}.json"
            old = read_json(p, None)
            if old != rec:
                write_json(p, rec)
                if old is None:
                    run.changed.append(rec["id"])
                saved += 1
        before = ((meta.get("sessions") or {}).get(session) or {}).get("votes") or 0
        if before and len(seen) < before * 0.9:
            run.problem(f"{session}: LIMS lists {len(seen)} votes, down from {before}; kept the saved votes")
            for v in held.values():
                v["seen"] = True
            continue
        for key in [h for h, v in held.items() if h.startswith(session + ":") and not v.get("seen")]:
            del held[key]          # the Council corrected the record
        for p in folder.glob("*.json"):
            rec = read_json(p, {}) or {}
            if rec.get("id") and rec["id"] not in seen:
                p.unlink()
        meta.setdefault("sessions", {})[session] = {"votes": len(seen), "checked": run.today.isoformat()}
        print(f"D.C. {session}: {len(seen)} votes ({saved} new or changed, {skipped} ceremonial skipped; {len(rows)} member records)", flush=True)
    meta["unknown_members"] = sorted(unknown)
    # Former members seeded above go into members.json so the page can name them.
    doc = read_json(run.dir / "members.json", {}) or {}
    have = {m["id"] for m in doc.get("members", [])}
    extra = [m for m in members.values() if m["id"] not in have]
    if extra:
        doc["members"] = doc.get("members", []) + extra
        write_json(run.dir / "members.json", doc, pretty=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = update_members(run)
    if not args.skip_photos:
        try:
            update_photos(run, members)
        except Exception as e:
            run.problem(f"photos: {e}")
    update_votes(run, members, meta)
    meta.update({"last_checked": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
                 "problems": run.problems})
    write_json(run.dir / "meta.json", meta, pretty=True)
    prev = read_json(run.dir / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    write_json(run.dir / "changes.json", {"run": meta["last_checked"], "votes": sorted(set(carry) | set(run.changed)),
                                          "emailed": bool(getattr(args, "email_run", False))}, pretty=True)
    return run
