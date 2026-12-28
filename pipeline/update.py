#!/usr/bin/env python3
"""Daily data update for the Res Plebis vote map.

Fetches new House and Senate roll call votes, the current member list, official
photos, and bill details, and saves them as small JSON files in the data folder
(the "data" branch on GitHub).

    python pipeline/update.py --data data

Environment:
    CONGRESS_GOV_API_KEY  Congress.gov API key (stored as a GitHub secret). Without it,
                          House votes come from the House Clerk's XML (the same official
                          record the API serves) and bill details are skipped.

Exit code 0 = everything worked; 2 = finished, but some sources had problems
(details are printed and saved in meta.json).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import io
import json
import os
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import roster_check  # noqa: E402
import alerts  # noqa: E402
from common import (BILL_TYPES, CongressAPI, FetchError, bill_key, congress_for, fetch,  # noqa: E402
                    measure_display, now_utc, parse_measure, read_json, session_year, vote_code,
                    write_json)

ROOT = Path(__file__).resolve().parent.parent
LEGISLATORS_URL = "https://unitedstates.github.io/congress-legislators/legislators-current.json"
LEGISLATORS_PAST = "https://unitedstates.github.io/congress-legislators/legislators-historical.json"
HOUSE_TERMS_SINCE = "2023-01-03"   # House terms kept per member, for placing each vote on the district map
SENATE_MENU = "https://www.senate.gov/legislative/LIS/roll_call_lists/vote_menu_{c}_{s}.xml"
SENATE_XML = "https://www.senate.gov/legislative/LIS/roll_call_votes/vote{c}{s}/vote_{c}_{s}_{n:05d}.xml"
SENATE_PAGE = "https://www.senate.gov/legislative/LIS/roll_call_votes/vote{c}{s}/vote_{c}_{s}_{n:05d}.htm"
CLERK_XML = "https://clerk.house.gov/evs/{y}/roll{n:03d}.xml"
CLERK_PAGE = "https://clerk.house.gov/Votes/{y}{n}"
PHOTO_FALLBACK = "https://unitedstates.github.io/images/congress/225x275/{id}.jpg"
PHOTO_SIZE = (132, 162)
PARTY_LETTER = {"democrat": "D", "democratic": "D", "republican": "R", "independent": "I"}


def party_letter(name: str) -> str:
    name = (name or "").strip()
    return PARTY_LETTER.get(name.lower(), name[:1].upper() or "?")


class Run:
    def __init__(self, data: Path, api: CongressAPI, args):
        self.data = data
        self.api = api
        self.args = args
        self.problems: list[str] = []
        self.changed: list[str] = []
        self.lis: dict[str, str] = {}
        self.former: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.today = dt.datetime.now(dt.timezone.utc).date()

    def problem(self, msg: str) -> None:
        print(f"PROBLEM: {msg}", flush=True)
        with self._lock:
            self.problems.append(msg)

    def save_vote(self, rec: dict) -> None:
        if write_json(self.data / "votes" / f"{rec['id']}.json", rec):
            with self._lock:
                self.changed.append(rec["id"])

    def too_old(self, date: str) -> bool:
        return bool(self.args.since and date and date < self.args.since)


# ---------------------------------------------------------------- members

def house_terms(person: dict) -> list:
    """[start, end, state, district] for each House term since HOUSE_TERMS_SINCE (district 0 = at large)."""
    return [[t.get("start"), t.get("end"), t["state"], int(t.get("district") or 0)]
            for t in person.get("terms", []) if t.get("type") == "rep" and (t.get("end") or "9") > HOUSE_TERMS_SINCE]


def update_members(run: Run) -> dict:
    old = read_json(run.data / "members.json", {}) or {}
    run.former = old.get("former", {})
    try:
        raw = json.loads(fetch(LEGISLATORS_URL))
    except Exception as e:  # keep yesterday's list if the source is down
        run.problem(f"Member list (congress-legislators): {e}")
        run.lis = old.get("lis", {})
        return {m["id"]: m for m in old.get("members", [])}
    members, lis = [], {}
    for p in raw:
        t, ids, n = p["terms"][-1], p["id"], p["name"]
        first = n.get("nickname") or n.get("first", "")
        m = {
            "id": ids["bioguide"],
            "name": n.get("official_full") or f"{first} {n.get('last', '')}".strip(),
            "last": n.get("last", ""),
            "party": party_letter(t.get("party", "")),
            "ch": "s" if t["type"] == "sen" else "h",
            "st": t["state"],
            "start": t.get("start"),
            "end": t.get("end"),
        }
        if t["type"] == "rep":
            m["d"] = int(t.get("district") or 0)
        if t.get("state_rank"):
            m["rank"] = t["state_rank"]
        if t.get("url"):
            m["url"] = t["url"]
        if ids.get("lis"):
            lis[ids["lis"]] = ids["bioguide"]
        if house_terms(p):
            m["hd"] = house_terms(p)
        members.append(m)
    members.sort(key=lambda m: (m["st"], m["ch"], m.get("d", 0), m["last"]))
    write_json(run.data / "members.json", {"source": LEGISLATORS_URL, "members": members, "lis": lis,
                                           "former": run.former})
    run.lis = lis
    print(f"Members: {len(members)} current", flush=True)
    return {m["id"]: m for m in members}


def update_former_house(run: Run, members: dict) -> None:
    """House members who voted but are no longer in office need their district for the district map.
    They are looked up once in congress-legislators' historical file (Congress.gov as a backup) and
    kept in members.json under "former"."""
    today = run.today.isoformat()
    known = set(members) | {k for k, f in run.former.items() if f.get("hd") or f.get("retry", "") > today}
    missing = {}
    for p in (run.data / "votes").glob("h-*.json"):
        v = read_json(p) or {}
        for x in v.get("voters", []):
            if x[0] not in known:
                missing[x[0]] = x
    if not missing:
        return
    try:
        past = {p["id"]["bioguide"]: p for p in json.loads(fetch(LEGISLATORS_PAST, timeout=120)) if p["id"].get("bioguide") in missing}
    except Exception as e:
        print(f"Historical member list unavailable ({e}); trying Congress.gov.", flush=True)
        past = {}
    for mid, x in missing.items():
        p = past.get(mid)
        if p and house_terms(p):
            n = p["name"]
            run.former[mid] = {"name": n.get("official_full") or f"{n.get('nickname') or n.get('first', '')} {n.get('last', '')}".strip(),
                               "last": n.get("last", ""), "party": party_letter(p["terms"][-1].get("party", "")),
                               "hd": house_terms(p)}
            continue
        try:
            d = run.api.get(f"member/{mid}")["member"] if run.api.key else None
        except Exception:
            d = None
        terms = [[f"{1789 + 2 * (t['congress'] - 1)}-01-03", f"{1791 + 2 * (t['congress'] - 1)}-01-03",
                  t.get("stateCode") or x[3], int(t.get("district") or 0)]
                 for t in (d or {}).get("terms", []) if t.get("chamber", "").startswith("House") and t.get("congress")]
        if terms:
            run.former[mid] = {"name": x[4], "last": (d or {}).get("lastName", ""), "party": x[2], "hd": terms}
        else:   # reported once, then retried weekly without failing the run again
            msg = f"District map: no district found for former House member {x[4]} ({mid}, {x[3]})"
            run.problem(msg) if mid not in run.former else print(f"Note: {msg}", flush=True)
            run.former[mid] = {"name": x[4], "party": x[2], "hd": [],
                               "retry": (run.today + dt.timedelta(days=7)).isoformat()}
    doc = read_json(run.data / "members.json", {}) or {}
    doc["former"] = run.former
    write_json(run.data / "members.json", doc)
    print(f"Former House members with districts: {len(run.former)}", flush=True)


# ---------------------------------------------------------------- House

def _bill_fields(congress: int, code: str | None, number: str | None):
    if code in BILL_TYPES and number:
        return measure_display(code, number), {"congress": congress, "code": code, "number": str(number),
                                               "key": bill_key(congress, code, str(number))}
    return "", None


def _totals(voters: list) -> dict:
    t = {"Y": 0, "N": 0, "P": 0, "X": 0}
    for v in voters:
        t[v[1] if v[1] in t else "X"] += 1
    return t


def _party_totals(voters: list) -> dict:
    out: dict[str, dict] = {}
    for v in voters:
        p = out.setdefault(v[2] or "?", {"Y": 0, "N": 0, "P": 0, "X": 0})
        p[v[1] if v[1] in p else "X"] += 1
    return out


def house_from_api(run: Run, c: int, s: int, item: dict) -> dict:
    roll = int(item["rollCallNumber"])
    year = session_year(c, s)
    d = run.api.get(f"house-vote/{c}/{s}/{roll}")["houseRollCallVote"]
    path = f"house-vote/{c}/{s}/{roll}/members"
    page = run.api.get(path, limit=500)
    results = list(page.get("houseRollCallVoteMemberVotes", {}).get("results") or [])
    while page.get("pagination", {}).get("next") and len(results) < 600:
        page = run.api.get(path, limit=500, offset=len(results))
        more = page.get("houseRollCallVoteMemberVotes", {}).get("results") or []
        if not more:
            break
        results += more
    voters = [[r["bioguideID"], vote_code(r.get("voteCast")), (r.get("voteParty") or "?")[:1],
               r.get("voteState") or "", f"{r.get('firstName', '')} {r.get('lastName', '')}".strip()]
              for r in results]
    # The bill title is not in the API response; read it from the Clerk's official record header.
    # For a vote only hours old Congress.gov may not name the bill yet, so the header's bill
    # number is used when the API leaves it blank.
    title, clerk_measure = "", None
    src = d.get("sourceDataURL") or item.get("sourceDataURL") or CLERK_XML.format(y=year, n=roll)
    try:
        head = fetch(src, first_bytes=12000)
        m = re.search(r"<vote-desc>(.*?)</vote-desc>", head or "", re.S)
        title = html.unescape(m.group(1)).strip() if m else ""
        m = re.search(r"<legis-num>(.*?)</legis-num>", head or "", re.S)
        clerk_measure = parse_measure(html.unescape(m.group(1)).strip()) if m else None
    except FetchError:
        pass
    party = {}
    for p in d.get("votePartyTotal") or []:
        letter = ((p.get("party") or {}).get("type") or p.get("voteParty") or "?")[:1]
        party[letter] = {"Y": p.get("yeaTotal", 0), "N": p.get("nayTotal", 0),
                         "P": p.get("presentTotal", 0), "X": p.get("notVotingTotal", 0)}
    totals = {k: sum(p[k] for p in party.values()) for k in "YNPX"} if party else _totals(voters)
    legis, bill = _bill_fields(c, (d.get("legislationType") or "").upper(), d.get("legislationNumber"))
    if not bill and clerk_measure:
        legis, bill = _bill_fields(c, *clerk_measure)
    start = d.get("startDate") or item.get("startDate") or ""
    amdt = None
    if d.get("amendmentType"):
        amdt = {"type": d.get("amendmentType"), "number": str(d.get("amendmentNumber") or ""),
                "author": d.get("amendmentAuthor") or ""}
    return {
        "id": f"h-{c}-{s}-{roll}", "ch": "h", "congress": c, "session": s, "roll": roll,
        "date": start[:10], "time": start[11:16], "question": d.get("voteQuestion") or "",
        "type": d.get("voteType") or "", "result": d.get("result") or "",
        "legis": legis, "bill": bill, "title": title, "vote_title": "", "amendment": amdt,
        "totals": totals, "party": party or _party_totals(voters), "voters": voters,
        "source": CLERK_PAGE.format(y=year, n=roll), "from": "congress.gov",
        "updated": item.get("updateDate") or d.get("updateDate") or "",
    }


def house_from_clerk(c: int, s: int, roll: int, xml: bytes) -> dict:
    year = session_year(c, s)
    root = ET.fromstring(xml)
    md = root.find("vote-metadata")
    g = lambda p: (md.findtext(p) or "").strip()  # noqa: E731
    parsed = parse_measure(g("legis-num"))
    legis, bill = _bill_fields(c, *(parsed or (None, None)))
    date = dt.datetime.strptime(g("action-date"), "%d-%b-%Y").date().isoformat()
    t_el = md.find("action-time")
    tm = (t_el.get("time-etz") if t_el is not None else "") or ""
    voters = []
    for rv in root.iter("recorded-vote"):
        leg = rv.find("legislator")
        voters.append([leg.get("name-id"), vote_code(rv.findtext("vote")), (leg.get("party") or "?")[:1],
                       leg.get("state") or "", (leg.text or "").strip()])
    party = {}
    for tp in md.iter("totals-by-party"):
        party[party_letter(tp.findtext("party"))] = {
            "Y": int(tp.findtext("yea-total") or 0), "N": int(tp.findtext("nay-total") or 0),
            "P": int(tp.findtext("present-total") or 0), "X": int(tp.findtext("not-voting-total") or 0)}
    amdt = {"type": "HAMDT", "number": g("amendment-num"), "author": g("amendment-author")} if g("amendment-author") else None
    return {
        "id": f"h-{c}-{s}-{roll}", "ch": "h", "congress": c, "session": s, "roll": roll,
        "date": date, "time": tm[:5], "question": g("vote-question"), "type": g("vote-type"),
        "result": g("vote-result"), "legis": legis, "bill": bill, "title": g("vote-desc"),
        "vote_title": "", "amendment": amdt, "totals": _totals(voters),
        "party": party or _party_totals(voters), "voters": voters,
        "source": CLERK_PAGE.format(y=year, n=roll), "from": "clerk.house.gov", "updated": "",
    }


def update_house(run: Run, c: int, s: int) -> None:
    year = session_year(c, s)
    items = None
    if run.args.house_source != "clerk" and run.api.available:
        try:
            items = run.api.paginate(f"house-vote/{c}/{s}", "houseRollCallVotes")
        except FetchError as e:
            if run.args.house_source == "api":
                raise
            run.problem(f"House vote list from Congress.gov ({c}-{s}) failed; used the House Clerk's records instead. {e}")
    if items is not None:
        todo = []
        for it in items:
            vid = f"h-{c}-{s}-{int(it['rollCallNumber'])}"
            if run.too_old((it.get("startDate") or "")[:10]):
                continue
            old = read_json(run.data / "votes" / f"{vid}.json")
            # A recent vote saved without a bill is read again: Congress.gov fills in new votes over a day or two.
            recheck = old and not old.get("bill") and old.get("date", "") >= (run.today - dt.timedelta(days=3)).isoformat()
            if old and old.get("from") == "congress.gov" and old.get("updated") == it.get("updateDate") and not recheck:
                continue
            todo.append(it)
        todo.sort(key=lambda it: int(it["rollCallNumber"]))
        todo = todo[: run.args.max_new]
        print(f"House {c}-{s}: {len(items)} roll calls listed, {len(todo)} new or updated", flush=True)
        with ThreadPoolExecutor(max_workers=6) as ex:
            futures = {ex.submit(house_from_api, run, c, s, it): it for it in todo}
            for n, f in enumerate(as_completed(futures), 1):
                try:
                    run.save_vote(f.result())
                except Exception as e:
                    run.problem(f"House roll call {futures[f].get('rollCallNumber')} ({c}-{s}): {e}")
                if n % 100 == 0:
                    print(f"  House {c}-{s}: {n}/{len(todo)} read ({run.api.calls} Congress.gov calls so far)", flush=True)
        return
    # Fallback: walk the Clerk's numbered XML files after the last one we have.
    have = [int(p.stem.rsplit("-", 1)[1]) for p in (run.data / "votes").glob(f"h-{c}-{s}-*.json")]
    roll = max([run.args.house_from - 1] + have) + 1 if (have or run.args.house_from > 1) else 1
    count = 0
    while roll < 3000 and count < run.args.max_new:
        try:
            xml = fetch(CLERK_XML.format(y=year, n=roll), binary=True, allow_404=True)
        except FetchError as e:
            run.problem(f"House Clerk roll call {roll} ({year}): {e}")
            break
        # Past the last roll call the Clerk's site answers with an ordinary web page, not a 404.
        if xml is None or b"<rollcall-vote" not in xml[:4000]:
            break
        try:
            rec = house_from_clerk(c, s, roll, xml)
            if not run.too_old(rec["date"]):
                run.save_vote(rec)
                count += 1
        except Exception as e:
            run.problem(f"House Clerk roll call {roll} ({year}) could not be read: {e}")
        roll += 1
    print(f"House {c}-{s}: {count} roll calls read from the House Clerk", flush=True)


# ---------------------------------------------------------------- Senate

def senate_vote(run: Run, c: int, s: int, n: int) -> dict:
    root = ET.fromstring(fetch(SENATE_XML.format(c=c, s=s, n=n), binary=True, retry_403=True, tries=5))
    g = lambda p: re.sub(r"\s+", " ", root.findtext(p) or "").strip()  # noqa: E731
    when = dt.datetime.strptime(g("vote_date"), "%B %d, %Y, %I:%M %p")
    doc_type, doc_name = g("document/document_type"), g("document/document_name")
    amdt_no, amdt_to = g("amendment/amendment_number"), g("amendment/amendment_to_document_number")
    purpose = g("amendment/amendment_purpose")
    legis_raw = amdt_to if (doc_type.startswith("S.Amdt") or not doc_name) and amdt_to else doc_name
    parsed = parse_measure(legis_raw)
    legis, bill = _bill_fields(c, *(parsed or (None, None)))
    if not legis:
        legis = legis_raw  # nominations (PN...), treaties, etc.
    voters = []
    for m in root.iter("member"):
        lis = (m.findtext("lis_member_id") or "").strip()
        voters.append([run.lis.get(lis) or f"LIS:{lis}", vote_code(m.findtext("vote_cast")),
                       (m.findtext("party") or "?").strip()[:1], (m.findtext("state") or "").strip(),
                       f"{(m.findtext('first_name') or '').strip()} {(m.findtext('last_name') or '').strip()}".strip()])
    num = lambda p: int(g(p)) if g(p).isdigit() else 0  # noqa: E731
    totals = {"Y": num("count/yeas"), "N": num("count/nays"), "P": num("count/present"), "X": num("count/absent")}
    if not sum(totals.values()):
        totals = _totals(voters)
    rec = {
        "id": f"s-{c}-{s}-{n}", "ch": "s", "congress": c, "session": s, "roll": n,
        "date": when.date().isoformat(), "time": when.strftime("%H:%M"),
        "question": g("question") or g("vote_question_text"), "type": g("majority_requirement"),
        "result": g("vote_result"), "result_text": g("vote_result_text"),
        "legis": legis, "bill": bill,
        "title": g("vote_document_text") or g("document/document_title"), "vote_title": g("vote_title"),
        "amendment": ({"type": "SAMDT", "number": amdt_no,
                       "purpose": "" if purpose.startswith("No Statement of Purpose") else purpose}
                      if amdt_no else None),
        "totals": totals, "party": _party_totals(voters), "voters": voters,
        "source": SENATE_PAGE.format(c=c, s=s, n=n), "from": "senate.gov", "updated": g("modify_date"),
    }
    if g("tie_breaker/by_whom"):
        rec["tie_breaker"] = {"by": g("tie_breaker/by_whom"), "vote": g("tie_breaker/tie_breaker_vote")}
    return rec


def update_senate(run: Run, c: int, s: int) -> None:
    menu = fetch(SENATE_MENU.format(c=c, s=s), binary=True, allow_404=True)
    if menu is None:
        return
    root = ET.fromstring(menu)
    year = session_year(c, s)
    recheck_after = (run.today - dt.timedelta(days=4)).isoformat()
    todo = []
    for v in root.iter("vote"):
        n = int((v.findtext("vote_number") or "0").strip())
        try:
            date = dt.datetime.strptime(f"{(v.findtext('vote_date') or '').strip()}-{year}", "%d-%b-%Y").date().isoformat()
        except ValueError:
            date = ""
        if n <= 0 or run.too_old(date):
            continue
        old = read_json(run.data / "votes" / f"s-{c}-{s}-{n}.json")
        if old is None or old.get("date", "") >= recheck_after:
            todo.append(n)
    todo = sorted(todo)[: run.args.max_new]
    print(f"Senate {c}-{s}: {len(todo)} roll calls to read", flush=True)
    # One at a time with a short pause: senate.gov starts refusing (HTTP 403) when read in parallel.
    for i, n in enumerate(todo, 1):
        try:
            run.save_vote(senate_vote(run, c, s, n))
        except Exception as e:
            run.problem(f"Senate roll call {n} ({c}-{s}): {e} (will retry tomorrow)")
        if i % 200 == 0:
            print(f"  Senate {c}-{s}: {i}/{len(todo)} read", flush=True)
        time.sleep(0.25)


# ---------------------------------------------------------------- bills & amendments

def highlight_bill_keys() -> set:
    """Bills tracked in highlights.yml. The build checks the file; an entry it cannot read is skipped here."""
    try:
        items = yaml.safe_load((ROOT / "highlights.yml").read_text(encoding="utf-8")) or []
    except (OSError, yaml.YAMLError):
        return set()
    keys = set()
    for h in items if isinstance(items, list) else []:
        if not isinstance(h, dict) or h.get("hide") is True:
            continue
        try:
            added = h.get("added")
            added = added if isinstance(added, dt.date) else dt.date.fromisoformat(str(added).strip())
            c = int(h.get("congress") or congress_for(added))
        except (TypeError, ValueError):
            continue
        track = h.get("track") or []
        for t in [track] if isinstance(track, str) else track:
            p = parse_measure(str(t))
            if p:
                keys.add(bill_key(c, *p))
    return keys


def passage_actions(actions: list) -> list:
    """Each time a chamber passed the bill, from Congress.gov's actions, oldest first:
    {"ch": "s", "date": "2026-12-02", "text": "Passed Senate without amendment by Unanimous Consent.", "roll": false}.
    "roll" is true when the action names a roll call vote. Passage without one (unanimous consent,
    voice vote) leaves no member-by-member record, so the highlight card says so instead of "No vote yet"."""
    out, seen = [], set()
    for a in actions:
        m = re.match(r"Passed/agreed to in (House|Senate):\s*(.*)", a.get("text") or "", re.S)
        if not m:
            continue
        item = {"ch": "h" if m.group(1) == "House" else "s", "date": (a.get("actionDate") or "")[:10],
                "text": m.group(2).strip(), "roll": bool(a.get("recordedVotes"))}
        if (item["ch"], item["date"], item["text"]) not in seen:
            seen.add((item["ch"], item["date"], item["text"]))
            out.append(item)
    return sorted(out, key=lambda x: x["date"])


def update_bills(run: Run) -> None:
    if not run.api.available:
        print("Bill details skipped (no Congress.gov key)", flush=True)
        return
    cutoff = (run.today - dt.timedelta(days=45)).isoformat()
    stale = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
    # Bills in the editor's highlights are read every day, with their actions, so a chamber passing
    # one without a roll call (unanimous consent, voice vote) shows on its card the next morning.
    tracked = highlight_bill_keys()
    daily = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=20)).isoformat()
    bills: dict[str, dict] = {}
    amdts: dict[str, tuple] = {}
    for p in (run.data / "votes").glob("*.json"):
        rec = read_json(p) or {}
        b = rec.get("bill")
        if b:
            cur = bills.setdefault(b["key"], {**b, "last": ""})
            cur["last"] = max(cur["last"], rec.get("date", ""))
        a = rec.get("amendment") or {}
        if a.get("type") == "HAMDT" and a.get("number", "").isdigit():
            amdts[f"{rec['congress']}-hamdt-{a['number']}"] = (rec["congress"], a["number"])
    todo = []
    for key, b in bills.items():
        old = read_json(run.data / "bills" / f"{key}.json")
        # Bills saved before Nov 28, 2026 kept only the first page of subjects (19); re-read those once.
        cut_short = old is not None and not old.get("subjectsAll") and len(old.get("subjects") or []) >= 19
        highlighted = key in tracked and (old is None or "passage" not in old or old.get("fetched", "") < daily)
        if old is None or cut_short or highlighted or (b["last"] >= cutoff and old.get("fetched", "") < stale):
            todo.append(b)
    todo.sort(key=lambda b: b["last"], reverse=True)
    amdt_todo = [(k, c, n) for k, (c, n) in amdts.items() if not (run.data / "amendments" / f"{k}.json").exists()]
    print(f"Bills: {len(todo)} to refresh; House amendments: {len(amdt_todo)} to read", flush=True)

    def one_bill(b):
        t = BILL_TYPES[b["code"]][1]
        base = f"bill/{b['congress']}/{t}/{b['number']}"
        info = run.api.get(base).get("bill", {})
        subj = run.api.get(f"{base}/subjects", limit=250).get("subjects", {})
        titles = run.api.get(f"{base}/titles", limit=100).get("titles", [])
        names = []
        for x in [info.get("title")] + [t.get("title") for t in titles]:
            if x and x not in names:
                names.append(x)
        rec = {
            "key": b["key"], "title": info.get("title", ""), "titles": names[:30],
            "policyArea": (info.get("policyArea") or {}).get("name", ""),
            "subjects": [x.get("name") for x in subj.get("legislativeSubjects", []) if x.get("name")],
            "subjectsAll": True,
            "laws": [f"{x.get('type', '')} {x.get('number', '')}".strip() for x in info.get("laws", []) or []],
            "latestAction": info.get("latestAction") or {},
            "fetched": now_utc(),
        }
        if b["key"] in tracked:
            rec["passage"] = passage_actions(run.api.paginate(f"{base}/actions", "actions"))
        return rec

    def one_amdt(k, c, n):
        a = run.api.get(f"amendment/{c}/hamdt/{n}").get("amendment", {})
        return {"key": k, "description": a.get("description") or "", "purpose": a.get("purpose") or "",
                "fetched": now_utc()}

    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {ex.submit(one_bill, b): ("bills", b["key"]) for b in todo}
        futures.update({ex.submit(one_amdt, k, c, n): ("amendments", k) for k, c, n in amdt_todo})
        for i, f in enumerate(as_completed(futures), 1):
            folder, key = futures[f]
            if i % 100 == 0:
                print(f"  Bills and amendments: {i}/{len(futures)} read ({run.api.calls} Congress.gov calls so far)", flush=True)
            try:
                write_json(run.data / folder / f"{key}.json", f.result())
            except FetchError as e:
                if "budget" in str(e):
                    continue  # picked up on the next run
                # A bill voted on in the last week may not be on Congress.gov yet (a new House rule,
                # for example); nothing is saved, so the next run tries again.
                if folder == "bills" and "HTTP 404" in str(e) and bills[key]["last"] >= (run.today - dt.timedelta(days=7)).isoformat():
                    print(f"Note: bill {key} is not on Congress.gov yet; trying again next run.", flush=True)
                    continue
                run.problem(f"{folder[:-1].capitalize()} {key}: {e}")
            except Exception as e:
                run.problem(f"{folder[:-1].capitalize()} {key}: {e}")


# ---------------------------------------------------------------- photos

def _shrink(raw: bytes) -> bytes:
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return raw
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    img = ImageOps.fit(img, PHOTO_SIZE, Image.LANCZOS, centering=(0.5, 0.3))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
    return out.getvalue()


def update_photos(run: Run, members: dict) -> None:
    folder = run.data / "photos"
    folder.mkdir(parents=True, exist_ok=True)
    sources = read_json(folder / "_sources.json", {}) or {}
    todo = [m for m in members.values() if not (folder / f"{m['id']}.jpg").exists()]
    print(f"Photos: {len(todo)} to download", flush=True)

    def one(m):
        urls = []
        if run.api.available:
            try:
                dep = run.api.get(f"member/{m['id']}").get("member", {}).get("depiction") or {}
                if dep.get("imageUrl"):
                    urls.append(dep["imageUrl"])
            except FetchError:
                pass
        urls.append(PHOTO_FALLBACK.format(id=m["id"]))
        for url in urls:
            try:
                raw = fetch(url, binary=True, tries=2)
                if raw and raw[:2] == b"\xff\xd8":  # a real JPEG
                    (folder / f"{m['id']}.jpg").write_bytes(_shrink(raw))
                    return m["id"], url
            except FetchError:
                continue
        return m["id"], None

    with ThreadPoolExecutor(max_workers=4) as ex:
        for f in as_completed([ex.submit(one, m) for m in todo]):
            mid, url = f.result()
            if url:
                sources[mid] = url
    write_json(folder / "_sources.json", dict(sorted(sources.items())), pretty=True)
    missing = [m["id"] for m in members.values() if not (folder / f"{m['id']}.jpg").exists()]
    if missing:
        print(f"Photos still missing for {len(missing)} members (initials are shown instead)", flush=True)


# ---------------------------------------------------------------- main

def sessions_to_check(today: dt.date, congresses: list[int] | None) -> list[tuple[int, int]]:
    if congresses:
        return [(c, s) for c in congresses for s in (1, 2)]
    c = congress_for(today)
    out = [(c, 1)]
    if today.year >= session_year(c, 2):
        out.append((c, 2))
    if today.year == session_year(c, 1) and today < dt.date(today.year, 2, 15):
        out.insert(0, (c - 1, 2))  # pick up late corrections from the Congress that just ended
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True, help="data folder (the checked-out data branch)")
    ap.add_argument("--congress", type=int, nargs="*", help="only these Congresses (default: the current one)")
    ap.add_argument("--since", help="ignore votes before this date, YYYY-MM-DD (for testing)")
    ap.add_argument("--house-source", choices=["auto", "api", "clerk"], default="auto")
    ap.add_argument("--house-from", type=int, default=1, help="first roll call to read in Clerk mode (testing)")
    ap.add_argument("--max-new", type=int, default=2500, help="cap on votes read per chamber and session")
    ap.add_argument("--api-budget", type=int, default=4500, help="cap on Congress.gov calls per run")
    ap.add_argument("--skip-photos", action="store_true")
    ap.add_argument("--skip-bills", action="store_true")
    ap.add_argument("--email-run", action="store_true", help="this run sends the morning watchlist email")
    args = ap.parse_args()

    data = Path(args.data)
    (data / "votes").mkdir(parents=True, exist_ok=True)
    api = CongressAPI(os.environ.get("CONGRESS_GOV_API_KEY", "").strip(), budget=args.api_budget)
    run = Run(data, api, args)
    if not api.key:
        print("No CONGRESS_GOV_API_KEY set: House votes will come from the House Clerk's XML.", flush=True)

    members = update_members(run)
    for w in roster_check.congress(list(members.values())):
        run.problem(w)
    sessions = sessions_to_check(run.today, args.congress)
    for c, s in sessions:
        for label, fn in (("House", update_house), ("Senate", update_senate)):
            try:
                fn(run, c, s)
            except Exception as e:
                run.problem(f"{label} votes {c}-{s}: {e}")
    try:
        update_former_house(run, members)
    except Exception as e:
        run.problem(f"Former House members' districts: {e}")
    if not args.skip_bills:
        try:
            update_bills(run)
        except Exception as e:
            run.problem(f"Bill details: {e}")
    if not args.skip_photos:
        try:
            update_photos(run, members)
        except Exception as e:
            run.problem(f"Photos: {e}")

    dates = [p.stem for p in (data / "votes").glob("*.json")]
    latest = max(((read_json(data / "votes" / f"{d}.json") or {}).get("date", "") for d in run.changed), default="")
    meta = read_json(data / "meta.json", {}) or {}
    meta.update({
        "last_checked": now_utc(),
        "sessions": [f"{c}-{s}" for c, s in sessions],
        "vote_files": len(dates),
        "new_or_updated": len(run.changed),
        "congress_api_calls": api.calls,
        "problems": run.problems,
    })
    if latest > meta.get("latest_vote", ""):
        meta["latest_vote"] = latest
    write_json(data / "meta.json", meta, pretty=True)
    # New votes collect here until a run that sends the morning email, so votes picked up by an
    # evening or editor-triggered run still reach the next morning's email.
    prev = read_json(data / "changes.json", {}) or {}
    carry = [] if prev.get("emailed", True) else prev.get("votes", [])
    # Votes already in a morning email are not listed again: the day after a vote Congress.gov marks
    # it updated, often with nothing changed, and the vote is read again. "sent" keeps 30 days.
    sent = set(prev.get("sent", [])) | (set(prev.get("votes", [])) if prev.get("emailed", True) else set())
    keep = (run.today - dt.timedelta(days=30)).isoformat()
    sent = {v for v in sent if (read_json(data / "votes" / f"{v}.json", {}) or {}).get("date", "") >= keep}
    write_json(data / "changes.json", {"run": meta["last_checked"],
                                       "votes": sorted((set(carry) | set(run.changed)) - sent),
                                       "emailed": args.email_run, "sent": sorted(sent)}, pretty=True)
    print(f"Done: {len(run.changed)} votes new or updated, {api.calls} Congress.gov calls, "
          f"{len(run.problems)} problems.", flush=True)
    alerts.note(data, {"Congress": run.problems}, run.today)
    return 2 if run.problems else 0


if __name__ == "__main__":
    sys.exit(main())
