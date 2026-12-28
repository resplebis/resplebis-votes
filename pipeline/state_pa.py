"""Pennsylvania General Assembly connector for the state legislatures pages.

Official sources (www.palegis.us, the General Assembly's website; no key needed), read in order and
politely, one request at a time:

  roll calls  /{house|senate}/roll-calls/summary?sessYr=2025&sessInd=0&rcNum=N: every floor roll call,
              numbered in order in each chamber, with the vote totals and every member's vote (each
              member is linked to their official page, so names never need matching)
  latest      /{house|senate}/roll-calls?sessYr=2025&sessInd=0: the newest roll call numbers
  bills       /legislation/bills/{2025}/{hb407}: the official short title, the last action, the Act
              number once a bill becomes law, and the history lines with each floor vote's totals
              ("Third consideration and final passage, April 8, 2025 (201-2)"), which give outcomes
  members     /{house|senate}/members (district, party, county, leadership, portrait) and each member's
              page (Capitol and district offices, phone, committees)

A roll call is published only when every member on it is linked to an official member page and the
member-by-member votes add up to the totals printed on it. Anything else is held back, retried on
later runs and listed on the page. Attendance roll calls ("master roll call") are not listed.
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import re
import time
import unicodedata

from common import FetchError, fetch, read_json, write_json
import roster_check

SITE = "https://www.palegis.us"
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"

CONFIG = {
    "st": "PA", "slug": "pennsylvania", "name": "Pennsylvania", "body": "Pennsylvania General Assembly", "capital": "Harrisburg",
    # 203 House and 50 Senate districts, drawn separately (they do not nest).
    "layout": "separate",
    "chambers": {
        "s": {"name": "Senate", "member": "Senator", "short": "Sen.", "seats": 50, "district": "Senate district"},
        "h": {"name": "House of Representatives", "member": "Representative", "short": "Rep.", "seats": 203,
              "district": "House district"},
    },
    "districts": 203,
    # The 2025-2026 session, and the 2027-2028 session from January. Members elected in November 2026
    # took office on Dec. 1, 2026.
    "term": {"start": "2026-12-01", "first_year": 2025, "last_year": 2028, "elected": 2026, "election": "2026-11-03"},
    # A bill passes with a majority of the members elected to each chamber (Pa. Const. Art. III, sec. 4).
    "majority": {"h": 102, "s": 26},
    "zooms": [
        ["Philadelphia area", [-75.62, 39.86, -74.95, 40.25]],
        ["Pittsburgh area", [-80.32, 40.22, -79.68, 40.68]],
        ["Harrisburg area", [-77.25, 40.08, -76.55, 40.45]],
        ["Lehigh Valley", [-75.78, 40.45, -75.18, 40.8]],
    ],
    "words": {"X": "No vote", "A": "On leave"},
    "tally": [["X", "no vote"], ["A", "on leave"]],
    "page": {"VOTE": "roll call"},
    "links": {
        "official": SITE + "/",
        "member": "{url}",
        "bill": SITE + "/legislation/bills/{session}/{bill}",
        "voter_lookup": "https://www.pavoterservices.pa.gov/pages/voterregistrationstatus.aspx",
        "boundaries": "https://www.redistricting.state.pa.us/",
        "elections": "https://www.pa.gov/agencies/vote",
    },
    "geocoder": None,
    "district_layer": {"s": TIGER + "/1/query", "h": TIGER + "/2/query", "field": "BASENAME", "where": "STATE='42'"},
    "about": {
        "sources": "Roll call votes, bills and members: the <a href=\"https://www.palegis.us/\" rel=\"noopener\">Pennsylvania General Assembly</a>’s "
                   "official website, from each roll call’s official page (every member’s vote and the totals) and each bill’s page (title, history and "
                   "outcome). Photos: official portraits from the same site. District map: the U.S. Census Bureau’s copy of Pennsylvania’s House and "
                   "Senate districts (the 2022 plan). Address lookup: the U.S. Census Bureau geocoder.",
        "districts_title": "House and Senate districts",
        "districts": "Pennsylvania has 203 House districts and 50 Senate districts. They are drawn separately, so a House district and the Senate "
                     "district with the same number are different places. Your address has one representative and one senator. Use the House and "
                     "Senate buttons above the map to switch maps. Near a district line, the Department of State’s "
                     "<a href=\"https://www.pavoterservices.pa.gov/pages/voterregistrationstatus.aspx\" rel=\"noopener\">voter registration lookup</a> "
                     "shows the districts on your voter record.",
        "terms": "<b>Yea / Nay:</b> a recorded yes or no. <b>No vote:</b> no vote is recorded for the member. <b>On leave:</b> the member was "
                 "on a leave of absence, as the roll call records it. <b>Not in office:</b> the member was not serving when the vote happened. A bill passes with a majority "
                 "of the members elected: 102 votes in the House, 26 in the Senate. Outcomes are as recorded in the bill’s official history; votes "
                 "whose history line gives no outcome show only the totals.",
        "listed": "Every floor roll call on a bill or resolution in the 2025-2026 session and the 2027-2028 session (from January): final passage, "
                  "concurrence in the other chamber’s amendments, amendments, procedural motions, and uncontested calendars (one vote on several "
                  "resolutions or bills), and votes that organize a chamber, such as electing the Speaker. Not listed: attendance roll calls; ceremonial "
                  "resolutions (honors, recognitions and commemorative days) adopted with fewer than 10% voting no; and votes not tied to a bill "
                  "(Senate confirmations of nominees, recesses, approving the journal, suspending a rule). Committee votes are not included yet.",
        "who": "Party is shown as listed by the General Assembly.",
    },
}

BODY = {"h": "house", "s": "senate"}
VOTE_CODE = {"YEA": "Y", "NAY": "N", "NO VOTE": "X", "LEAVE": "A"}
SUMMARY = {"Yea": "Y", "Nay": "N", "No Vote": "X", "Leave": "A"}
BILL_WORDS = {"HOUSE BILL": "HB", "SENATE BILL": "SB", "HOUSE RESOLUTION": "HR", "SENATE RESOLUTION": "SR"}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
# A ceremonial resolution (honors, recognitions, commemorative days) is left out only when the vote on it was
# nearly unanimous (fewer than 10% Nays): a divided vote is news, whatever the resolution says.
CEREMONIAL = re.compile(r"^(a resolution )?(recogniz|honor|commemorat|congratulat|celebrat|mourn|salut|commend|"
                        r"expressing (condolence|sympath|gratitude|appreciation)|(permanently )?designat\w* .*\b(day|week|month|year)\b)", re.I)
NOT_CEREMONIAL = re.compile(r"constitutional amendment|\b(urg(es|ing)?|declar(es|ing)?|condemn(s|ing)?|reiterat\w*|support(s|ing)?|oppos(es|ing)?|"
                            r"call(s|ing)? (on|upon)|request(s|ing)?|direct(s|ing)?|establish(es|ing)?|requir(es|ing)?|amend(s|ing)|"
                            r"appropriat\w*|propos(es|ing)|petition(s|ing)?|disapprov\w*|rules? of the|memorializ\w*|encourag\w*|"
                            r"calling for|should)\b", re.I)
PHOTO_SIZE = (208, 256)
BUDGET_MINUTES = 60        # Pennsylvania's share of the daily job; the rest is read on the next run
JOB_MINUTES = 95           # and never past this long after the state update started (the GitHub job stops at 2 hours)
PROCESS_START = time.monotonic()
MAX_FAILURES = 8           # consecutive failed requests before Pennsylvania stops for the day


# ---------------------------------------------------------------- helpers (also used by the build)

def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().strip()


def parse_bill(text: str):
    """'HB 407', 'H.B. 407', 'hb407', 'House Bill 407', 'SR 12' -> 'HB407', 'SR12' (None otherwise)."""
    t = re.sub(r"\s+", " ", str(text or "")).strip().upper()
    for words, code in BILL_WORDS.items():
        if t.startswith(words + " "):
            t = code + t[len(words):]
    m = re.fullmatch(r"([HS])\.?\s*([BR])\.?\s*0*(\d{1,5})", t)
    return f"{m.group(1)}{m.group(2)}{int(m.group(3))}" if m else None


def bill_label(key: str) -> str:
    m = re.fullmatch(r"([A-Z]+)(\d+)", key or "")
    return f"{m.group(1)} {m.group(2)}" if m else (key or "")


def session_start(year: int) -> int:
    """Pennsylvania's two-year sessions start in odd years (2025-2026)."""
    return year if year % 2 else year - 1


def pa_session(year: int, ind: int = 0) -> str:
    """2025 or 2026 -> '2025rs' (regular session); a special session -> '2025s1'."""
    start = session_start(year)
    return f"{start}rs" if not ind else f"{start}s{ind}"


def highlight_session(value, added: dt.date) -> str | None:
    """For highlights.yml: 'session: 2025' or 2026 (either year of the session), or 2025s1 for a special session."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"\d{4}(rs)?", v):
        return pa_session(int(v[:4]))
    if re.fullmatch(r"\d{4}s\d", v):
        return f"{session_start(int(v[:4]))}s{v[-1]}"
    if v:
        return None
    return pa_session(added.year)


def session_key(session: str) -> str:
    """'2025rs' -> '2025', '2025s1' -> '2025s1' (what promote.py writes as  session: …)."""
    m = re.fullmatch(r"(\d{4})(rs|s\d)", session or "")
    return "" if not m else m.group(1) if m.group(2) == "rs" else session


def is_ceremonial(key: str, title: str) -> bool:
    return bool(re.match(r"^(HR|SR)\d", key or "") and CEREMONIAL.search(title or "") and not NOT_CEREMONIAL.search(title or ""))


def skip_ceremonial(key: str, title: str, tot: dict) -> bool:
    """Left out: a ceremonial resolution adopted with fewer than 10% Nays."""
    return is_ceremonial(key, title) and tot.get("N", 0) < 0.1 * max(1, tot.get("Y", 0) + tot.get("N", 0))


def area_key(ch: str, d: str) -> str:
    return f"{ch}{d}"


def bill_url(key: str, session: str) -> str:
    return f"{SITE}/legislation/bills/{session[:4]}/{key.lower()}"


def lines_of(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", page, flags=re.S | re.I)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", "\n", page))
    return [ln for ln in (re.sub(r"\s+", " ", x).strip() for x in text.splitlines()) if ln]


def parse_date(text: str) -> str:
    """'Tuesday Apr 8, 2025', 'Sept. 9, 2025', 'Oct. 21, 2026' -> ISO date."""
    m = re.search(r"\b([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}), (\d{4})", text or "")
    if not m or m.group(1).lower() not in MONTHS:
        return ""
    return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()


LABELS = {"Vote Date", "Bill", "Action", "Short Title", "Prime Sponsor", "Vote Summary", "Included Bills",
          "Related Floor Votes", "Related Committee Votes"}


def readable(action: str, amendment: str = "", bill: str = "") -> str:
    """The roll call's action, in plain words. House amendment votes name only the amendment number."""
    a = re.sub(r"\s+", " ", action or "").strip()
    u = a.upper()
    if not a:
        if amendment:
            return f"Amendment {amendment}"
        return "Adoption of the resolution" if re.match(r"^(HR|SR)\d", bill or "") else ""
    if u in ("FINAL PASSAGE", "FP"):
        return "Final passage"
    if u.startswith("CONCUR"):
        other = "Senate" if "SENATE" in u else "House" if "HOUSE" in u else ""
        return f"Concurrence in {other} amendments".replace("  ", " ") if other else "Concurrence in amendments"
    m = re.match(r"^(.*?)\s*Amendment No\.? ?([A-Z]-?\d+)", a, re.I)
    if m:
        who, num = m.group(1).strip(" -"), m.group(2).upper()
        # "Motion To Table SAVAL Amendment No. A-1691": a motion about the amendment, not the amendment itself.
        mo = re.match(r"^(Motion [A-Za-z ]+?)\s+([A-Z][A-Z'.-]+(?: [A-Z][A-Z'.-]+)*)$", who)
        if mo:
            return f"{mo.group(1).capitalize()} amendment {num} ({mo.group(2).title()})"
        if who.lower().startswith("motion"):
            return f"{who.capitalize()} amendment {num}"
        return f"Amendment {num}" + (f" ({who.title()})" if who else "")
    if u.startswith("UNCONTESTED CALENDAR"):
        return "Uncontested calendar"
    return a[:1].upper() + a[1:].lower() if a.isupper() else a[:1].upper() + a[1:]


def kind(act: str, blocks=None) -> str:
    """What kind of vote a roll call is, for matching it to a bill history line."""
    a = (act or "").lower()
    if a.startswith("final passage"):
        return "passage"
    if a.startswith("concurrence"):
        return "concur"
    if a.startswith("amendment"):
        return "amend"
    if a.startswith("adoption of the resolution") or (blocks and len(blocks) == 1):
        return "adopt"
    return "motion"          # motions and other questions: the history gives no outcome for them


def line_kind(text: str) -> str:
    t = (text or "").lower()
    if "final passage" in t:
        return "passage"
    if "concurred" in t:
        return "concur"
    if t.startswith("amended") or "amendment" in t:
        return "amend"
    if "adopted" in t:
        return "adopt"
    return ""


def outcome(text: str, k: str) -> str:
    """The outcome a bill history line of this kind records."""
    t = (text or "").lower()
    failed = bool(re.search(r"\b(fail|failed|defeated|lost|rejected|not adopted|negatived)\b", t))
    if k == "passage":
        return "Failed" if failed else "Passed"
    if k == "concur":
        return "Not concurred" if re.search(r"non-?concurred|refused to concur", t) else "Failed" if failed else "Concurred"
    if k in ("amend", "adopt"):
        return "Failed" if failed else "Adopted"
    return ""


class Run:
    def __init__(self, data, today: dt.date, args):
        self.started = time.monotonic()
        self.failures = 0
        self.dir = data / "states" / "pa"
        self.today = today
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []

    def problem(self, msg: str) -> None:
        print(f"PROBLEM (Pennsylvania): {msg}", flush=True)
        self.problems.append(msg)

    def get(self, url: str, **kw) -> str:
        time.sleep(0.25)
        return fetch(url, timeout=60, tries=3, **kw)

    def out_of_time(self) -> bool:
        now = time.monotonic()
        return (now - self.started > BUDGET_MINUTES * 60 or now - PROCESS_START > JOB_MINUTES * 60
                or self.failures >= MAX_FAILURES)


# ---------------------------------------------------------------- members

def parse_member_list(page: str, ch: str) -> list[dict]:
    out = []
    for part in page.split('data-name="')[1:]:
        head = part.split('class="col-6')[0][:3000]          # this member's entry only
        attr = lambda k: (re.search(k + r'="([^"]*)"', head) or [None, ""])[1]  # noqa: E731
        link = re.search(r"href=['\"]\s*(/(?:house|senate)/members/bio/(\d+)/[^'\"]*)['\"]", head)
        name = re.search(r'thumb-info-inner">([^<]+)<', head)
        img = re.search(r'<img src="([^"]+/members/\d+/\d+\.jpg)', head)
        district = attr("data-district")
        county = next((ln for ln in lines_of(head) if re.search(r"\b(County|Counties)$", ln)), "")
        if not county and attr("data-county"):          # the Senate list gives only the county names
            names = [c.strip().title() for c in attr("data-county").split(",") if c.strip()]
            county = ", ".join(names) + (" County" if len(names) == 1 else " counties")
        if not link or not district.isdigit():
            continue
        out.append({"pid": link.group(2), "path": link.group(1), "name": htmlmod.unescape((name.group(1) if name else "")).strip(),
                    "party": attr("data-party"), "county": county, "d": str(int(district)),
                    "leadership": htmlmod.unescape(attr("data-leadership")).strip(), "img": img.group(1) if img else "",
                    # Until the new session opens (January), the official list labels newly elected members "-elect".
                    "elect": any(ln.endswith("-elect") for ln in lines_of(head))})
    return out


def parse_bio(page: str) -> dict:
    L = lines_of(page)
    out = {}

    def block(label: str) -> tuple[list, str]:
        if label not in L:
            return [], ""
        k = L.index(label) + 2            # skip the member's name
        lines, phone = [], ""
        while k < len(L) and len(lines) < 5:
            if re.fullmatch(r"\(\d{3}\) \d{3}-\d{4}", L[k]):
                phone = L[k]
                break
            if L[k] in ("Stay Connected", "Capitol Address", "District Address", "Committee Assignments"):
                break
            lines.append(L[k])
            k += 1
        return lines, phone

    office, phone = block("Capitol Address")
    if office:
        out["office"], out["phone"] = office, phone
    if "Committee Assignments" in L:
        k = L.index("Committee Assignments") + 1
        com = []
        while k < len(L) and not L[k].startswith("Legislation Sponsored") and len(com) < 20:
            if com and re.fullmatch(r"((Majority|Minority) )?(Chair|Chairman|Vice Chair|Vice-Chair|Secretary)", L[k]):
                com[-1] += f" ({L[k]})"          # a role printed on its own line belongs to the committee above it
            else:
                com.append(L[k])
            k += 1
        out["committees"] = com
    return out


def update_members(run: Run) -> dict:
    path = run.dir / "members.json"
    doc = read_json(path, {}) or {}
    members = {m["id"]: m for m in doc.get("members", [])}
    found = {}
    try:
        for ch in ("h", "s"):
            rows = parse_member_list(run.get(f"{SITE}/{BODY[ch]}/members"), ch)
            seats = CONFIG["chambers"][ch]["seats"]
            if len(rows) < seats * 0.85:
                run.problem(f"only {len(rows)} of {seats} {CONFIG['chambers'][ch]['name']} members found on the official list; kept the saved list")
                return members
            for r in rows:
                lead = r["leadership"]
                leader = "h" if ch == "h" and lead == "Speaker" else "s" if ch == "s" and "President Pro Tempore" in lead else None
                parts = r["name"].split()
                last = next((p for p in reversed(parts) if not re.fullmatch(r"(Jr|Sr|II|III|IV)\.?,?", p)), parts[-1] if parts else "")
                found[f"{ch}{r['pid']}"] = {
                    "id": f"{ch}{r['pid']}", "ch": ch, "name": r["name"], "last": last, "d": r["d"], "party": r["party"],
                    "county": r["county"],
                    "leader": leader, "role": {"h": "Speaker of the House", "s": "President Pro Tempore of the Senate"}.get(leader or "", ""),
                    "title": (CONFIG["chambers"][ch]["member"] + "-elect") if r["elect"] else None,
                    "position": lead, "url": SITE + r["path"].strip(), "photo_url": r["img"].replace("/members/200/", "/members/300/").split("?")[0]}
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
        if run.out_of_time():
            break
        try:
            det = parse_bio(run.get(m["url"]))
            run.failures = 0
        except FetchError as e:
            run.failures += 1
            print(f"  member page for {m['name']} could not be read ({e})", flush=True)
            continue
        for k in ("office", "phone", "committees"):
            if det.get(k):
                m[k] = det[k]
        if m.get("photo_url") and not run.args.skip_photos and (not (photos / f"{m['id']}.jpg").exists() or m.get("photo_from") != m["photo_url"]):
            try:
                time.sleep(0.25)
                raw = fetch(m["photo_url"], binary=True, timeout=60)
                img = ImageOps.fit(Image.open(io.BytesIO(raw)).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
                out = io.BytesIO()
                img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
                (photos / f"{m['id']}.jpg").write_bytes(out.getvalue())
                m["photo_from"] = m["photo_url"]
            except Exception as e:      # a missing portrait never stops the update
                print(f"  photo for {m['name']} could not be read ({type(e).__name__})", flush=True)
        m["details_checked"] = today
    save_members(run, members)
    cur = [m for m in members.values() if m.get("current")]
    print(f"Pennsylvania members: {sum(m['ch'] == 'h' for m in cur)} representatives, {sum(m['ch'] == 's' for m in cur)} senators "
          f"({len(todo)} member pages checked)", flush=True)
    return members


def save_members(run: Run, members: dict) -> None:
    write_json(run.dir / "members.json", {"checked": run.today.isoformat(),
                                          "members": sorted(members.values(), key=lambda m: (m["ch"], int(m.get("d") or 0), m.get("last", "")))}, pretty=True)


# ---------------------------------------------------------------- roll calls

def parse_roll_call(page: str, n: int) -> dict | None:
    """One roll call page. None if the page does not show roll call n (past the last one)."""
    head = f"Details for RCS No. {n}"
    L = lines_of(page)
    if head not in L:
        return None
    i = L.index(head)
    j = next((k for k in range(i + 1, len(L)) if L[k].startswith("Details for RCS No.")), len(L))
    seg = L[i:j]

    def after(label: str) -> str:
        v = seg[seg.index(label) + 1] if label in seg and seg.index(label) + 1 < len(seg) else ""
        return "" if v in LABELS else v          # an empty field: the next line is the next label

    bill_lines = seg[seg.index("Bill") + 1:seg.index("Action")] if "Bill" in seg and "Action" in seg else []
    amendment = next((x for x in bill_lines if re.fullmatch(r"A-?\d+", x)), "")

    out = {"date": parse_date(after("Vote Date")), "bill": parse_bill(after("Bill")) if "Bill" in seg else None,
           "action": after("Action"), "amendment": amendment, "title": after("Short Title"), "tot": {}, "included": [], "voters": []}
    if "Vote Summary" in seg:
        k = seg.index("Vote Summary") + 1
        while k + 1 < len(seg) and seg[k] in SUMMARY and re.fullmatch(r"\d+", seg[k + 1]):
            out["tot"][SUMMARY[seg[k]]] = int(seg[k + 1])
            k += 2
    if "Included Bills" in seg:
        k = seg.index("Included Bills") + 1
        while k < len(seg) and parse_bill(seg[k]):
            out["included"].append(parse_bill(seg[k]))
            k += 1
    for blk in re.split(r'<div class="rc-member ', page)[1:]:
        link = re.search(r"href=['\"](/(house|senate)/members/bio/(\d+)/[^'\"]*)['\"][^>]*>([^<]+)</a>", blk)
        badge = re.search(r'<span class="badge [^"]*" title="([^"]+)"', blk)
        dist = re.search(r"(?:House|Senate) District(?:&nbsp;|\s)+(\d+)", blk)
        party = re.search(r"bg-party-([A-Z]+)", blk)
        out["voters"].append({"path": link.group(1) if link else "", "body": link.group(2) if link else "", "pid": link.group(3) if link else "",
                              "name": htmlmod.unescape(link.group(4)).strip() if link else "", "vote": (badge.group(1) if badge else "").upper(),
                              "d": dist.group(1) if dist else "", "party": party.group(1) if party else ""})
    return out


def check(rc: dict, ch: str, members: dict, run: Run) -> tuple[dict, dict, dict, str]:
    """Each member's vote and district on this roll call; problem text if anything does not add up."""
    pos, d = {}, {}
    if not rc["voters"]:
        return {}, {}, {}, "the page lists no members"
    for v in rc["voters"]:
        if v["body"] != BODY[ch] or not v["pid"] or not v["d"]:
            return {}, {}, {}, f"a voter ({v['name'] or 'unnamed'}) is not linked to a {CONFIG['chambers'][ch]['name']} member page"
        code = VOTE_CODE.get(v["vote"])
        if not code:
            return {}, {}, {}, f"vote value {v['vote']!r} is new to this page"
        mid = f"{ch}{v['pid']}"
        if mid in pos:
            return {}, {}, {}, f"{v['name']} is listed twice"
        if mid not in members:
            # A former member (the official list shows only members serving now): their record from the roll call.
            name = re.sub(r"^(Rep|Sen|Representative|Senator)\.? ", "", v["name"])
            parts = name.split()
            members[mid] = {"id": mid, "ch": ch, "name": name, "last": next((p for p in reversed(parts) if not re.fullmatch(r"(Jr|Sr|II|III|IV)\.?,?", p)), name),
                            "d": v["d"], "party": v["party"], "current": False, "url": SITE + v["path"], "source": "roll call"}
            print(f"  former member: {name} ({ch} {v['d']})", flush=True)
        pos[mid], d[mid] = code, v["d"]
    tot = {c: 0 for c in "YNXEA"}
    for c in pos.values():
        tot[c] += 1
    if any(tot[c] != rc["tot"].get(c, 0) for c in "YNXA") or not rc["tot"]:
        return {}, {}, {}, "the member-by-member votes do not add up to the totals printed on it"
    if len(pos) > CONFIG["chambers"][ch]["seats"]:
        return {}, {}, {}, f"{len(pos)} members are listed, more than the {CONFIG['chambers'][ch]['seats']} seats"
    return pos, d, tot, ""


def latest_number(run: Run, ch: str, yr: int, ind: int) -> int:
    page = run.get(f"{SITE}/{BODY[ch]}/roll-calls?sessYr={yr}&sessInd={ind}")
    nums = [int(x) for x in re.findall(r"roll-calls/summary\?sessYr=%d&(?:amp;)?sessInd=%d&(?:amp;)?rcNum=(\d+)" % (yr, ind), page)]
    return max(nums) if nums else 0


def bill_page(run: Run, key: str, yr: int) -> dict | None:
    """Title, status, Act number and the history lines with vote totals, from the bill's official page."""
    url = f"{SITE}/legislation/bills/{yr}/{key.lower()}"
    try:
        page = run.get(url)
        run.failures = 0
    except FetchError as e:
        run.failures += 1
        print(f"  bill page for {bill_label(key)} could not be read ({e})", flush=True)
        return None
    L = lines_of(page)
    if "Short Title" not in L:          # an error or maintenance page
        run.failures += 1
        print(f"  bill page for {bill_label(key)} did not show the bill; will retry", flush=True)
        return None
    out = {"url": url, "checked": run.today.isoformat(), "hist": [], "title": L[L.index("Short Title") + 1]}
    if "Act No." in L:
        k = L.index("Act No.")
        out["chapter"] = f"Act {L[k + 1]} {L[k + 2].split(',')[0]}".strip()          # "Act 87 of 2026"
    if "Last Action:" in L:
        k, parts = L.index("Last Action:") + 1, []
        while k < len(L) and len(parts) < 3 and L[k] not in ("House", "Senate") and '"' not in L[k]:
            parts.append(L[k])
            k += 1
        out["last"] = re.sub(r"\s+([,.])", r"\1", " ".join(parts))
    seen = set()
    for ln in L:
        m = re.match(r"^(.*?),? ((?:[A-Z][a-z]{2,8}\.?) \d{1,2}, \d{4}) \((\d+)-(\d+)\)", ln)
        if m and ln not in seen:
            seen.add(ln)
            out["hist"].append([parse_date(m.group(2)), m.group(1).strip(), int(m.group(3)), int(m.group(4))])
    return out


def apply_outcomes(votes: list, bill: dict) -> list:
    """Each roll call's outcome from the bill history: the line of the same kind with the same date and
    Yea-Nay, each line used once. Returns the votes whose outcome or wording changed."""
    used, changed = set(), []
    for v in sorted(votes, key=lambda v: v["seq"]):
        k = kind(v.get("act", ""), v.get("bills"))
        res, line = "", None
        if k != "motion":
            for i, h in enumerate(bill.get("hist", [])):
                if i not in used and h[0] == v["date"] and (h[2], h[3]) == (v["tot"]["Y"], v["tot"]["N"]) and line_kind(h[1]) == k:
                    line = i
                    break
        if line is not None:
            used.add(line)
            res = outcome(bill["hist"][line][1], k)
        act = v.get("act") or "Roll call"
        if (res, act) != (v.get("res"), v.get("act")):
            v["res"], v["act"] = res, act
            changed.append(v)
    return changed


def update_votes(run: Run, ch: str, yr: int, ind: int, members: dict, meta: dict) -> None:
    session = pa_session(yr, ind)
    folder = run.dir / "votes" / session
    folder.mkdir(parents=True, exist_ok=True)
    bills_path = run.dir / "bills" / f"{session}.json"
    bills = (read_json(bills_path, {}) or {}).get("bills", {})
    held = meta.setdefault("held", {})
    # Roll calls not to read again: attendance, ceremonial, not tied to a bill, and numbers with no roll call.
    skip = meta.setdefault("skipped", {}).setdefault(f"{session}:{ch}", {})
    saved_files = sorted(folder.glob(f"{ch}-*.json"))
    try:
        last = latest_number(run, ch, yr, ind)
        run.failures = 0
    except FetchError as e:
        run.problem(f"the {CONFIG['chambers'][ch]['name']} roll call list could not be read ({e}); kept the saved votes")
        return
    if not last:
        if saved_files and session_start(run.today.year) == yr:
            run.problem(f"the {CONFIG['chambers'][ch]['name']} roll call list shows no roll calls; kept the saved votes")
        return
    saved = {int(p.stem.split("-")[1]) for p in saved_files}
    week_ago = (run.today - dt.timedelta(days=7)).isoformat()

    def due(n: int) -> bool:
        x = skip.get(str(n))
        return not x or (x.get("why") == "missing" and (x.get("n", 1) < 2 or x.get("since", "") < week_ago))
    todo = [n for n in range(1, last + 1) if n not in saved and due(n)][:run.args.max_new]
    new_recs, missing = [], []
    for n in todo:
        if run.out_of_time():
            run.problem(f"{CONFIG['chambers'][ch]['name']}: stopped for today after {len(new_recs)} roll calls; the rest are read on the next run")
            break
        url = f"{SITE}/{BODY[ch]}/roll-calls/summary?sessYr={yr}&sessInd={ind}&rcNum={n}"
        try:
            rc = parse_roll_call(run.get(url), n)
            run.failures = 0
        except FetchError as e:
            run.failures += 1
            print(f"  roll call {n} could not be read ({e}); will retry", flush=True)
            continue
        hk = f"{session}:{ch}-{n}"
        if rc is None:
            missing.append(n)
            continue
        if rc["action"].upper().startswith("MASTER ROLL CALL"):
            skip[str(n)] = {"why": "attendance"}
            continue
        key = rc["bill"] or (rc["included"][0] if rc["included"] else None)
        if not key and not re.match(r"^(ELECTION OF|ADOPTION OF (THE )?(TEMPORARY )?RULES)", rc["action"], re.I):
            skip[str(n)] = {"why": "no bill", "q": rc["action"][:80]}          # recesses, journals, nominations, rule suspensions
            continue
        if key and rc["title"] and not bills.get(key, {}).get("title"):
            bills.setdefault(key, {}).update({"title": rc["title"], "url": bill_url(key, session)})
        pos, d, tot, why = check(rc, ch, members, run)
        if why:
            if hk not in held:
                run.problem(f"{CONFIG['chambers'][ch]['name']} roll call {n} held back: {why}")
            held[hk] = {"since": (held.get(hk) or {}).get("since", run.today.isoformat()), "ch": ch, "seq": n, "session": session,
                        "url": url, "why": why, "label": f"{CONFIG['chambers'][ch]['name']} roll call {n}" + (f" on {bill_label(key)}" if key else "")
                        + (f" ({rc['date']})" if rc["date"] else "")}
            continue
        held.pop(hk, None)
        if rc["bill"] and not rc["included"] and skip_ceremonial(rc["bill"], rc["title"] or bills.get(rc["bill"], {}).get("title", ""), tot):
            skip[str(n)] = {"why": "ceremonial", "bill": rc["bill"]}
            continue
        rec = {"id": f"{session}-{ch}-{n}", "ch": ch, "session": session, "seq": n, "date": rc["date"], "bill": key or "",
               "q": "" if key else rc["action"], "act": readable(rc["action"], rc["amendment"], key or ""), "res": "", "tot": tot, "src": url,
               "bill_url": bill_url(key, session) if key else "", "pos": pos, "d": d}
        if rc["included"]:
            rec["bills"] = rc["included"]
        new_recs.append(rec)
    # A number that shows no roll call: the newest ten are always read again; others are tried again the next
    # day, then weekly. Many at once means the site had trouble: all are read again on the next run.
    if len(missing) > 5:
        run.problem(f"{CONFIG['chambers'][ch]['name']}: {len(missing)} roll call pages showed no roll call (numbers {missing[0]}-{missing[-1]}); "
                    "they are read again on the next run")
    else:
        for n in missing:
            if n <= last - 10:
                prev = skip.get(str(n)) or {}
                skip[str(n)] = {"why": "missing", "since": run.today.isoformat(), "n": prev.get("n", 0) + 1}

    def solo(v):
        return v["bill"] if v.get("bill") and (not v.get("bills") or len(v["bills"]) == 1) else None
    saved_votes = {p.stem: read_json(p, {}) or {} for p in saved_files}
    by_bill: dict = {}
    for v in list(saved_votes.values()) + new_recs:
        if solo(v):
            by_bill.setdefault(solo(v), []).append(v)
    # Bill pages to read: bills with a new roll call; bills never read or whose recent vote has no outcome yet
    # (read again every 3 days for 4 months); and, weekly, recently voted bills (a bill can become law later).
    soon = (run.today - dt.timedelta(days=3)).isoformat()
    recent = (run.today - dt.timedelta(days=120)).isoformat()
    def last_read(k):
        return (bills.get(k) or {}).get("checked", "")
    wanted = {solo(r) for r in new_recs if solo(r)}
    for k, vs in by_bill.items():
        if not last_read(k) or (last_read(k) < soon and any(not v.get("res") and kind(v.get("act", ""), v.get("bills")) != "motion"
                                                           and v["date"] >= recent for v in vs)):
            wanted.add(k)
    weekly = sorted((k for k, vs in by_bill.items() if k not in wanted and last_read(k) < week_ago and max(v["date"] for v in vs) >= recent),
                    key=last_read)[:40]
    read_now = set()
    for k in sorted(wanted) + weekly:
        if run.out_of_time():
            break
        info = bill_page(run, k, yr)
        if info:
            bills[k] = (bills.get(k) or {}) | info
            read_now.add(k)
    # An uncontested calendar of one honorary resolution, adopted nearly unanimously, is left out.
    keep = []
    for rec in new_recs:
        k = solo(rec)
        if rec.get("bills") and k and skip_ceremonial(k, bills.get(k, {}).get("title", ""), rec["tot"]):
            skip[str(rec["seq"])] = {"why": "ceremonial", "bill": k}
            by_bill[k] = [v for v in by_bill.get(k, []) if v is not rec]
        else:
            keep.append(rec)
    # Outcomes for every vote on the bills read today and on the bills with new roll calls, then save.
    new_ids = {r["id"] for r in keep}
    changed = []
    for k in read_now | {solo(r) for r in keep if solo(r)}:
        if k in bills:
            changed += apply_outcomes(by_bill.get(k, []), bills[k])
    for rec in keep:
        rec["act"] = rec["act"] or "Roll call"
        write_json(folder / f"{rec['ch']}-{rec['seq']:05d}.json", rec)
        run.changed.append(rec["id"])
    for v in changed:
        if v["id"] not in new_ids:
            write_json(folder / f"{v['ch']}-{v['seq']:05d}.json", v)
    for b in bills.values():
        la = re.sub(r"\s+(House|Senate)$", "", (b.get("last") or "").strip())
        b["status"] = (f"Became law: {b['chapter']}" if b.get("chapter") else "" if la.startswith("(") else la)[:160]
        b["passed"] = bool(b.get("chapter"))
    write_json(bills_path, {"session": session, "checked": run.today.isoformat(), "bills": bills})
    meta.setdefault("sessions", {})[session] = {"checked": run.today.isoformat(), "votes": len(list(folder.glob("*.json")))}
    print(f"Pennsylvania {CONFIG['chambers'][ch]['name']} {session}: latest roll call {last}, {len(todo)} read, {len(new_recs)} new, "
          f"{len(read_now)} bill pages read, {sum(1 for k in held if k.startswith(f'{session}:{ch}-'))} held back", flush=True)


# ---------------------------------------------------------------- entry point

def update(data, today: dt.date, args) -> Run:
    run = Run(data, today, args)
    run.dir.mkdir(parents=True, exist_ok=True)
    meta = read_json(run.dir / "meta.json", {}) or {}
    members = update_members(run)
    try:
        if not any(m.get("current") for m in members.values()):
            run.problem("no member list yet; roll calls not read")
        else:
            now = session_start(today.year)
            years = sorted({int(s[:4]) for s in args.sessions}) if args.sessions else [now]
            # The previous session is read again while it has roll calls held back (to clear them).
            if not args.sessions and any(h.get("session") == pa_session(now - 2) for h in (meta.get("held") or {}).values()):
                years = [now - 2, now]
            for yr in years:
                for ch in ("h", "s"):
                    update_votes(run, ch, yr, 0, members, meta)
    finally:
        save_members(run, members)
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
