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
import urllib.parse

from common import FetchError, fetch, read_json, write_json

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
    "words": {},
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
                 "as recorded by the Council. <b>Not in office:</b> the member was not serving when the vote happened. Outcomes are as recorded in LIMS.",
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

def api(run: Run, path: str, body=None):
    key = os.environ.get("DC_LIMS_API_KEY", "").strip()
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if body is not None:
        import urllib.request
        time.sleep(0.15)
        req = urllib.request.Request(API + path, data=json.dumps(body).encode(), method="POST",
                                     headers=headers | {"Content-Type": "application/json", "User-Agent": "votes-map-bot/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode("utf-8"))
    return json.loads(run.get(API + path, headers=headers))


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


def update_votes(run: Run, members: dict, meta: dict) -> None:
    if not os.environ.get("DC_LIMS_API_KEY", "").strip():
        print("D.C. votes: no LIMS developer key yet (GitHub secret DC_LIMS_API_KEY); votes not read", flush=True)
        return
    if getattr(run.args, "probe", False):
        probe(run)
        return
    # The vote reader is built from the probe's output once the key is in place.
    print("D.C. votes: reader not built yet", flush=True)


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
