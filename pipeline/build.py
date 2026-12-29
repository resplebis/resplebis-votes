#!/usr/bin/env python3
"""Build the website from site/ + the data folder + highlights.yml + topics.yml.

    python pipeline/build.py --data data --out _site

If highlights.yml or topics.yml has a mistake, the build stops with a plain-English
message and nothing is published (the site keeps showing the previous version).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import re
import shutil
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import STATES, bill_key, congress_for, parse_measure, read_json, write_json  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RECENT_COUNT = 200        # votes in the first list the page loads
WATCH_DAYS = 45           # how long a watchlist card stays up after its latest vote
WATCH_MAX = 6             # watchlist cards shown at most
HISTORY = 60              # recent votes per member in the state files
TOP_SET = 4               # editor's highlights shown at the top of the page; the rest go under "More highlights"
ROTATE_DAYS = 7           # a new set every Monday (14 = every other Monday)
REST_DAYS = 90            # a highlight with nothing new for this long sits out, once three sets' worth of newer ones exist
LONG_CARD = 12            # a card with more roll calls than this counts its amendment votes instead of listing them
PROCEDURAL = re.compile(
    r"previous question|to table|journal|adjourn|quorum|recommit|postpone|reconsider|"
    r"motion to instruct|point of order|appeal the ruling", re.I)
RULE_TITLE = re.compile(r"^\s*providing for (the )?consideration", re.I)
KEY_STEP = re.compile(
    r"passage|and pass|concur|conference report|agreeing to the resolution|joint resolution|"
    r"concurrent resolution|the resolution|overrid|objections of the president|nomination|"
    r"cloture|motion to proceed|discharge|veto|treaty|article|guilty", re.I)
BILL_CODES_BOTH_CHAMBERS = {"HR", "S", "HJRES", "SJRES", "HCONRES", "SCONRES"}
PASSED = re.compile(r"passed|agreed to", re.I)
PASSAGE_Q = re.compile(r"passage|and pass|joint resolution|concurrent resolution|agreeing to the resolution", re.I)


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- editor files

def load_yaml_list(path: Path, what: str) -> list:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark else ""
        raise ConfigError(f"{path.name} could not be read{where}. Check indentation, colons and "
                          f"quotes on that line. ({getattr(e, 'problem', e)})") from None
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError(f"{path.name} must be a list of {what}, each starting with a dash (-).")
    return raw


def load_topics(path: Path) -> list[dict]:
    topics, seen = [], set()
    for i, t in enumerate(load_yaml_list(path, "topics"), 1):
        if not isinstance(t, dict) or not t.get("id") or not t.get("name"):
            raise ConfigError(f"topics.yml, topic {i}: every topic needs an id and a name.")
        tid = str(t["id"]).strip().lower()
        if not re.fullmatch(r"[a-z0-9-]+", tid):
            raise ConfigError(f'topics.yml: the id "{tid}" may only use lowercase letters, numbers and dashes.')
        if tid in seen:
            raise ConfigError(f'topics.yml: the id "{tid}" is used twice.')
        seen.add(tid)
        words = [str(w).strip() for w in t.get("words") or [] if str(w).strip()]
        exact = [str(w).strip() for w in t.get("exact_case") or [] if str(w).strip()]
        pats = [re.compile(r"(?<![A-Za-z0-9])" + re.escape(w), re.I) for w in words]
        pats += [re.compile(r"(?<![A-Za-z0-9])" + re.escape(w) + r"(?![A-Za-z0-9])") for w in exact]
        topics.append({"id": tid, "name": str(t["name"]).strip(), "pats": pats,
                       "subjects": {str(s).strip().lower() for s in t.get("subjects") or []},
                       "exclude": [str(x).strip().lower() for x in t.get("exclude") or [] if str(x).strip()]})
    return topics


VOTE_REF = re.compile(r"^\s*(house|senate)\s+(\d{4})\s*#?\s*(\d+)\s*$", re.I)


def vote_ref(text: str) -> str | None:
    m = VOTE_REF.match(text)
    if m:
        year = int(m.group(2))
        c = (year - 1789) // 2 + 1
        return f"{'h' if m.group(1).lower() == 'house' else 's'}-{c}-{1 if year % 2 else 2}-{int(m.group(3))}"
    return text if re.fullmatch(r"[hs]-\d+-\d-\d+", text) else None


def load_highlights(path: Path, topic_ids: list[str], today: dt.date) -> list[dict]:
    out, slugs = [], set()
    for i, h in enumerate(load_yaml_list(path, "highlights"), 1):
        where = f"highlights.yml, highlight {i}"
        if not isinstance(h, dict):
            raise ConfigError(f"{where}: expected fields like headline:, track: and added:.")
        if h.get("hide") is True:
            continue
        headline = str(h.get("headline") or "").strip()
        if not headline:
            raise ConfigError(f"{where}: the headline is missing.")
        where = f'highlights.yml, "{headline}"'
        added = h.get("added")
        if isinstance(added, dt.date):
            added_d = added
        else:
            try:
                added_d = dt.date.fromisoformat(str(added).strip())
            except ValueError:
                raise ConfigError(f"{where}: add the date you added it, like  added: {today.isoformat()}") from None
        congress = h.get("congress") or congress_for(added_d)
        try:
            congress = int(congress)
        except (TypeError, ValueError):
            raise ConfigError(f"{where}: congress should be a number like 119.") from None
        track = h.get("track") or []
        track = [track] if isinstance(track, str) else track
        keys = []
        for t in track:
            p = parse_measure(str(t))
            if not p:
                raise ConfigError(f'{where}: "{t}" is not a bill number this site understands. '
                                  "Examples: H.R. 2347, S. 5653, H.J.Res. 7, S.Con.Res. 33.")
            keys.append(bill_key(congress, *p))
        votes = []
        for v in h.get("votes") or []:
            ref = vote_ref(str(v))
            if not ref:
                raise ConfigError(f'{where}: the vote "{v}" should look like  Senate 2026 #270  or  House 2026 #87')
            votes.append(ref)
        if not keys and not votes:
            raise ConfigError(f"{where}: list at least one bill number under track: (or a roll call under votes:).")
        topic = str(h.get("topic") or "").strip().lower() or None
        if topic and topic not in topic_ids:
            raise ConfigError(f'{where}: the topic "{topic}" is not in topics.yml. Use one of: {", ".join(topic_ids)}.')
        slug = re.sub(r"[^a-z0-9]+", "-", str(h.get("short") or headline).lower()).strip("-")[:40] or f"h{i}"
        while slug in slugs:
            slug += "-2"
        slugs.add(slug)
        out.append({"id": slug, "headline": headline, "short": str(h.get("short") or "").strip(),
                    "topic": topic, "keys": keys, "votes": votes, "added": added_d.isoformat(),
                    "congress": congress, "pin": h.get("pin") is True,
                    "summary": str(h.get("summary") or "").strip(), "note": str(h.get("note") or "").strip()})
    return out


FIRST_MONDAY = dt.date(2026, 11, 23)


def rotate(cards: list[dict], today: dt.date) -> list[dict]:
    """This week's top set first, then the other highlights, newest first.

    Worked out from the dates alone, by replaying every week since the first highlight, so there is
    nothing to store and any run on the same day gives the same page. Each week's set is filled with:
      1. highlights with  pin: true
      2. highlights added that week or with a new vote that week, newest first
      3. highlights that have never been in the top set, then those that have waited longest
    Ties follow the order of highlights.yml. Each card needs "added", "votes_on" (dates) and "pin".
    """
    week = lambda d: (d - FIRST_MONDAY).days // ROTATE_DAYS
    # A vote is on the page the morning after it happens, so that is the day it counts as news.
    news = [sorted({min(c["added"], today)} | {min(d + dt.timedelta(days=1), today) for d in c["votes_on"] if d > c["added"]})
            for c in cards]
    last_shown: dict[int, int] = {}
    top: list[int] = []
    for w in range(min((week(n[0]) for n in news), default=0), week(today) + 1):
        start = FIRST_MONDAY + dt.timedelta(days=w * ROTATE_DAYS)
        pool = {i: [d for d in n if week(d) <= w][-1] for i, n in enumerate(news) if week(n[0]) <= w}  # card -> latest news
        old = {i for i, latest in pool.items() if (start - latest).days > REST_DAYS}
        resting = old if len(pool) - len(old) >= 3 * TOP_SET else set()   # with fewer, the same few would never leave the top

        def turn(i: int) -> tuple:
            latest = pool[i]
            if cards[i]["pin"]:
                return (0, 0, 0, i)
            if week(latest) == w:
                return (1, 0, -latest.toordinal(), i)
            return (3 if i in resting else 2, last_shown.get(i, -10**6), -latest.toordinal(), i)
        top = sorted(pool, key=turn)[:TOP_SET]
        last_shown.update({i: w for i in top})
    newest = lambda i: max([cards[i]["added"], *cards[i]["votes_on"]])
    rest = sorted((i for i in range(len(cards)) if i not in top), key=lambda i: (-newest(i).toordinal(), i))
    return [cards[i] for i in top + rest]


# ---------------------------------------------------------------- votes

def amendment_info(v: dict, amdts: dict) -> tuple[str, str]:
    a = v.get("amendment") or {}
    if not a:
        return "", ""
    if a.get("type") == "SAMDT":
        return a.get("number", ""), a.get("purpose", "")
    info = amdts.get(f"{v['congress']}-hamdt-{a.get('number')}") or {}
    label = f"H.Amdt. {a['number']}" if a.get("number") else ""
    text = info.get("description") or info.get("purpose") or ""
    return label, text


def tag_topics(text: str, subjects: set, topics: list[dict]) -> list[str]:
    low = text.lower()
    found = []
    for t in topics:
        if any(x in low for x in t["exclude"]):
            continue
        if subjects & t["subjects"] or any(p.search(text) for p in t["pats"]):
            found.append(t["id"])
    return found


def how_passed(text: str) -> str:
    """'Passed Senate without amendment by Unanimous Consent.' -> 'by unanimous consent'."""
    low = text.lower()
    for phrase in ("unanimous consent", "voice vote", "without objection"):
        if phrase in low:
            return phrase if phrase == "without objection" else "by " + phrase
    return ""


def significant(v: dict) -> bool:
    if PROCEDURAL.search(v.get("question", "")):
        return False
    if v.get("legis", "").startswith("H.Res.") and RULE_TITLE.search(v.get("title", "")):
        return False
    return True


def seat_finder(members: list, former: dict):
    """Returns seat(member_id, state, date) -> "TX-37" (at large: "AK-0"), the House seat the member
    held on that date, from the House terms the update keeps for current and former members."""
    terms = {m["id"]: m.get("hd") or [] for m in members}
    for mid, f in (former or {}).items():
        terms.setdefault(mid, f.get("hd") or [])

    def seat(mid: str, st: str, date: str) -> str | None:
        same = [t for t in terms.get(mid, []) if t[2] == st]
        # A term ends on the day the next one starts (Jan. 3), so look for a term that has begun
        # and not yet ended first, then allow the end date itself (a vote on a member's last day).
        for inclusive in (False, True):
            for start, end, _, d in same:
                if (not start or start <= date) and (not end or date < end or (inclusive and date == end)):
                    return f"{st}-{d}"
        return f"{st}-{same[-1][3]}" if same else None
    return seat


def counts(codes) -> list[int]:
    out = [0, 0, 0, 0]
    for c in codes:
        out["YNPX".index(c) if c in ("Y", "N", "P") else 3] += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--site", default=str(ROOT / "site"))
    ap.add_argument("--watch-out", help="write new watchlist matches here (for the morning email)")
    ap.add_argument("--today", help="pretend today is this date (testing)")
    args = ap.parse_args()
    data, out = Path(args.data), Path(args.out)
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()

    try:
        topics = load_topics(ROOT / "topics.yml")
        highlights = load_highlights(ROOT / "highlights.yml", [t["id"] for t in topics], today)
    except ConfigError as e:
        print(f"::error::Not published. {e} The site still shows the previous version.")
        return 1

    members_doc = read_json(data / "members.json", {}) or {}
    members = members_doc.get("members", [])
    current = {m["id"] for m in members}
    photos = {p.stem for p in (data / "photos").glob("*.jpg")} if (data / "photos").exists() else set()
    bills = {p.stem: read_json(p) for p in (data / "bills").glob("*.json")} if (data / "bills").exists() else {}
    amdts = {p.stem: read_json(p) for p in (data / "amendments").glob("*.json")} if (data / "amendments").exists() else {}
    votes = [read_json(p) for p in (data / "votes").glob("*.json")] if (data / "votes").exists() else []
    votes = [v for v in votes if v and v.get("id")]
    votes.sort(key=lambda v: (v["date"], v.get("time", ""), v["roll"]), reverse=True)
    print(f"Building from {len(votes)} votes, {len(members)} members, {len(bills)} bills")

    # --- per-vote facts
    index, positions = {}, {}
    for v in votes:
        b = v.get("bill") or {}
        info = bills.get(b.get("key", "")) or {}
        amd_label, amd_text = amendment_info(v, amdts)
        # Topic tagging. A bill's titles and official subjects describe the whole bill, so they
        # only count for its main votes (passage, cloture, concurrence...). Amendment and
        # procedural votes are tagged by their own text; otherwise every amendment to a large
        # defense or spending bill would inherit all of that bill's topics.
        own = [v.get("question", ""), v.get("vote_title", ""), amd_text]
        if v.get("amendment") or not significant(v):
            text = " ".join(x for x in own + ([v.get("title", "")] if v["ch"] == "s" and v.get("amendment") else []) if x)
            subjects = set()
        else:
            text = " ".join(x for x in own + [v.get("title", ""), v.get("legis", ""),
                                              *(info.get("titles") or [info.get("title", "")])] if x)
            subjects = {s.lower() for s in info.get("subjects", [])}
            if info.get("policyArea"):
                subjects.add(info["policyArea"].lower())
        t = v["totals"]
        index[v["id"]] = {
            "id": v["id"], "ch": v["ch"], "c": v["congress"], "s": v["session"], "roll": v["roll"],
            "date": v["date"], "legis": v.get("legis", ""), "title": v.get("title", ""),
            "vt": v.get("vote_title", ""), "q": v.get("question", ""), "type": v.get("type", ""),
            "result": v.get("result", ""), "tot": [t.get("Y", 0), t.get("N", 0), t.get("P", 0), t.get("X", 0)],
            "amdt": amd_label, "amdtText": amd_text[:300], "src": v.get("source", ""),
            "topics": tag_topics(text, subjects, topics), "sig": significant(v),
            "bill": b.get("key"), "law": ", ".join(info.get("laws") or []),
        }
        positions[v["id"]] = {x[0]: x[1] for x in v.get("voters", [])}

    # --- editor highlights
    by_bill: dict[str, list] = {}
    for v in votes:
        if v.get("bill"):
            by_bill.setdefault(v["bill"]["key"], []).append(v["id"])
    editor_cards, in_editor, turns = [], set(), []
    for h in highlights:
        ids = {vid for k in h["keys"] for vid in by_bill.get(k, [])} | {vid for vid in h["votes"] if vid in index}
        steps = sorted(ids, key=lambda i: (index[i]["date"], index[i]["roll"]))
        for vid in steps:
            index[vid]["hl"] = h["id"]
            if h["topic"] and h["topic"] not in index[vid]["topics"]:
                index[vid]["topics"].append(h["topic"])
            in_editor.add(vid)
        chambers = {index[i]["ch"] for i in steps}
        law = next((bills.get(k, {}).get("laws") for k in h["keys"] if (bills.get(k) or {}).get("laws")), None)
        waiting = None
        codes = {k.split("-")[1].upper() for k in h["keys"]}
        if (len(chambers) == 1 and not law and codes & BILL_CODES_BOTH_CHAMBERS
                and any(PASSED.search(index[i]["result"]) and PASSAGE_Q.search(index[i]["q"]) for i in steps)):
            waiting = "s" if chambers == {"h"} else "h"
        # A chamber that passed the bill without a roll call (unanimous consent, voice vote) has no
        # member-by-member record; the card says how it passed instead of "No vote yet". Only for a
        # chamber with no roll calls on the card: a vehicle bill's earlier passage (H.R. 2347 by voice
        # vote in April, before BAAJA's text was added) is not this measure's.
        quiet = []
        for ch in ("h", "s"):
            if ch in chambers:
                continue
            acts = [a for k in h["keys"] for a in (bills.get(k) or {}).get("passage") or [] if a["ch"] == ch and not a.get("roll")]
            if acts:
                a = max(acts, key=lambda a: a["date"])
                quiet.append({"ch": ch, "date": a["date"], "how": how_passed(a["text"])})
        if any(q["ch"] == waiting for q in quiet):
            waiting = None
        # Bills die when a Congress ends (Jan. 3 at noon), so from the next day the card stops saying a vote may still come.
        end = dt.date(1789 + 2 * h["congress"], 1, 3)
        ended = {"ch": waiting, "congress": h["congress"], "date": end.isoformat()} if waiting and today > end else None
        if ended:
            waiting = None
        # A bill with dozens of amendment votes would bury its main votes: count those instead.
        # They stay in the vote list, marked with this highlight.
        amdts_on = [i for i in steps if index[i]["amdt"]] if len(steps) > LONG_CARD else []
        votes_on = [dt.date.fromisoformat(index[i]["date"]) for i in steps]
        steps = [i for i in steps if i not in amdts_on]
        editor_cards.append({"kind": "editor", "id": h["id"], "headline": h["headline"], "short": h["short"],
                             "topic": h["topic"], "summary": h["summary"], "note": h["note"],
                             "law": ", ".join(law) if law else "", "waiting": waiting, "ended": ended, "quiet": quiet,
                             "steps": steps, "amdts": {ch: n for ch in "hs" if (n := sum(index[i]["ch"] == ch for i in amdts_on))},
                             "added": h["added"]})
        turns.append({"card": editor_cards[-1], "added": dt.date.fromisoformat(h["added"]), "votes_on": votes_on, "pin": h["pin"]})
        if not steps:
            print(f"Note: no roll call votes found yet for highlight \"{h['headline']}\" ({', '.join(h['keys'] + h['votes'])}).")
    editor_cards = [t["card"] for t in rotate(turns, today)]

    # --- watchlist cards: bills with recent significant votes on a tracked topic
    window = (today - dt.timedelta(days=WATCH_DAYS)).isoformat()
    groups: dict[str, list] = {}
    for vid, m in index.items():
        if vid in in_editor or not m["sig"] or not m["topics"]:
            continue
        groups.setdefault(m["bill"] or vid, []).append(vid)
    watch_cards = []
    for key, ids in groups.items():
        newest = max(ids, key=lambda i: (index[i]["date"], index[i]["roll"]))
        if index[newest]["date"] < window:
            continue
        # Cards show the main steps (passage, cloture, concurrence...). Amendment votes stay in the
        # vote list, tagged by topic, so a spending bill with 30 amendments doesn't flood the card.
        steps = [i for i in ids if not index[i]["amdt"] and KEY_STEP.search(index[i]["q"])] or [newest]
        steps = sorted(set(steps), key=lambda i: (index[i]["date"], index[i]["roll"]))[-8:]
        first = index[steps[0]]
        topic = next(t["id"] for t in topics if t["id"] in index[newest]["topics"])
        watch_cards.append({"kind": "watch", "id": f"w-{key}", "topic": topic, "legis": first["legis"],
                            "title": first["title"] or first["vt"], "steps": steps,
                            "law": index[newest]["law"], "newest": index[newest]["date"]})
    watch_cards.sort(key=lambda c: c["newest"], reverse=True)
    watch_cards = watch_cards[:WATCH_MAX]

    # --- write the site
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)  # a local preview server may hold a folder open
    shutil.copytree(args.site, out, dirs_exist_ok=True)
    # Stamp the stylesheet and script links with a fingerprint of their contents, so a browser
    # that gets a new page also fetches the matching new CSS and JS instead of an older cached copy.
    page = out / "index.html"
    html = page.read_text(encoding="utf-8")
    for rel in ("assets/styles.css", "assets/app.js"):
        stamp = hashlib.sha256((out / rel).read_bytes()).hexdigest()[:10]
        html = html.replace(f'"{rel}"', f'"{rel}?v={stamp}"')
    page.write_text(html, encoding="utf-8", newline="\n")
    d = out / "data"
    (d / "votes").mkdir(parents=True, exist_ok=True)
    (d / "states").mkdir(exist_ok=True)
    pub_members = []
    for m in members:
        pm = {k: m[k] for k in ("id", "name", "last", "party", "ch", "st", "d", "rank", "end", "url") if k in m}
        pm["photo"] = m["id"] in photos
        pub_members.append(pm)
    write_json(d / "members.json", pub_members)
    write_json(d / "topics.json", [{"id": t["id"], "name": t["name"]} for t in topics])
    write_json(d / "highlights.json", {"editor": editor_cards, "top": TOP_SET, "watch": watch_cards})

    card_ids = {i for c in editor_cards + watch_cards for i in c["steps"]}
    all_index = list(index.values())
    recent = [m for m in all_index[:RECENT_COUNT]] + [index[i] for i in card_ids if i not in
                                                     {m["id"] for m in all_index[:RECENT_COUNT]}]
    write_json(d / "votes-recent.json", recent)
    write_json(d / "votes-all.json", all_index)

    seat_of = seat_finder(members, members_doc.get("former"))
    unplaced = set()
    for v in votes:
        pos = positions[v["id"]]
        bystate: dict[str, list] = {}
        for x in v.get("voters", []):
            bystate.setdefault(x[3], []).append(x[1])
        rec = dict(index[v["id"]])
        rec.update({
            "party": v.get("party", {}), "time": v.get("time", ""), "resultText": v.get("result_text", ""),
            "tieBreaker": v.get("tie_breaker"),
            "bystate": {st: counts(codes) for st, codes in bystate.items()},
            "pos": {k: c for k, c in pos.items() if k in current},
            "former": [x for x in v.get("voters", []) if x[0] not in current],
        })
        if v["ch"] == "h":   # the district map: who held each seat that day, and how they voted
            seats = {}
            for x in v.get("voters", []):
                k = seat_of(x[0], x[3], v["date"])
                if not k or k in seats:
                    unplaced.add(f"{x[4]} ({x[0]}, {x[3]})" + (f": seat {k} already taken on {v['id']}" if k else ""))
                    continue
                seats[k] = [x[0], x[1]]
            rec["seats"] = seats
        write_json(d / "votes" / f"{v['id']}.json", rec)

    if unplaced:
        print("Note: not placed on the district map (no House term found): " + "; ".join(sorted(unplaced)[:40]))
    by_ch = {"h": [v["id"] for v in votes if v["ch"] == "h"], "s": [v["id"] for v in votes if v["ch"] == "s"]}
    for st in STATES:
        ms = [m for m in members if m["st"] == st]
        hist, refs = {}, set()
        for m in ms:
            ids = by_ch[m["ch"]][:HISTORY] + [i for i in by_ch[m["ch"]][HISTORY:] if i in card_ids]
            hist[m["id"]] = [[i, positions[i].get(m["id"], "O")] for i in ids]
            refs.update(ids)
        write_json(d / "states" / f"{st}.json", {"st": st, "members": hist,
                                                   "votes": {i: index[i] for i in refs}})

    if (data / "photos").exists():
        shutil.copytree(data / "photos", d / "photos", ignore=shutil.ignore_patterns("_*"), dirs_exist_ok=True)
    meta = read_json(data / "meta.json", {}) or {}
    write_json(d / "meta.json", {
        "last_checked": meta.get("last_checked"), "latest_vote": votes[0]["date"] if votes else None,
        "votes": len(votes), "built": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "status": "partial" if meta.get("problems") else "ok"})

    if args.watch_out:
        changes = set((read_json(data / "changes.json", {}) or {}).get("votes", []))
        fresh = (today - dt.timedelta(days=10)).isoformat()
        names = {t["id"]: t["name"] for t in topics}
        heads = {c["id"]: c["headline"] for c in editor_cards}
        matches = [dict(index[i], topicNames=[names[t] for t in index[i]["topics"]],
                        hlName=heads.get(index[i].get("hl"), ""))
                   for i in changes if i in index and index[i]["date"] >= fresh
                   and (index[i].get("hl") or (index[i]["topics"] and index[i]["sig"]))]
        matches.sort(key=lambda m: (m["date"], m["roll"]))
        write_json(Path(args.watch_out), {"date": today.isoformat(), "matches": matches}, pretty=True)

    print("Top highlights this week: " + "; ".join(c["short"] or c["headline"] for c in editor_cards[:TOP_SET]))
    print(f"Built {out}: {len(editor_cards)} editor highlights, {len(watch_cards)} watchlist cards, "
          f"{len(recent)} recent votes listed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
