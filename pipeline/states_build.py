#!/usr/bin/env python3
"""Build the state legislatures pages ("Home State") into the site folder.

    python pipeline/states_build.py --data data --out _site [--watch-out watch-states.json]

Run after build.py (which writes the Congress pages and clears the folder first). Writes
/states/ (the national map) and one page per open state, e.g. /states/maryland/.
If states.yml or a state's highlights.yml or topics.yml has a mistake, the build stops with a
plain-English message and nothing is published.
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import ConfigError, load_topics, load_yaml_list, tag_topics  # noqa: E402
from common import read_json, write_json  # noqa: E402
from state_connectors import CONNECTORS  # noqa: E402
from states_common import NAMES, ROOT, StatesError, load_states  # noqa: E402

HISTORY = 60          # recent votes per member in the district files
WATCH_DAYS = 45       # how long a watchlist card stays up after its latest vote
WATCH_MAX = 6
DIVIDED = 0.10        # morning email: a topic vote is listed when at least this share voted the other way
ORG = re.compile(r"^ELECTION OF|ADOPTION OF (THE )?RULES|\bRule \d+\b|\bContested Election\b", re.I)          # Vermont: seating a member
AMEND = re.compile(r"^(FLA|Floor Amendment|Amendment)\b|Floor Amendment", re.I)
KEY_STEP = re.compile(r"third reading|final passage|concur|conference|veto|overrid|adoption of the resolution", re.I)
VOTE_REF = re.compile(r"^\s*(house|senate)\s+(\d{4}(?:s\d)?)\s*#?\s*(\d+)\s*$", re.I)


SMALL_WORDS = {"a", "an", "and", "for", "in", "of", "on", "the", "to"}


def same_title(printed: str, today: str) -> bool:
    """Is a bill's title today the one printed on the roll call, give or take punctuation and abbreviations?
    'Constitutional Amendment Property Tax Levy Limit.' and 'Const. Amend. Property Tax Levy Limit.' are the same;
    '2025 Appropriations Act.' and '2026 Appropriations Act.' are not."""
    def words(t: str) -> list[str]:
        t = re.sub(r"-AB\s*$|\([A-Z.]{2,}\)", "", t.strip()).lower().replace("&", " and ")          # "-AB" marks a state agency's bill
        return re.findall(r"[a-z0-9]+", re.sub(r"\b(\w)\.(?=\w\.)", r"\1", re.sub(r"\.?['’]", "", t)))          # P.A.V.E. is one word

    def short_for(a: str, b: str) -> bool:
        """Is one the other word or an abbreviation of it (mods, modifications)? Numbers must be equal."""
        if a == b:
            return True
        a, b = sorted((a, b), key=len)
        if not a.isalpha() or not b.isalpha() or a[0] != b[0] or re.fullmatch(r"[ivx]+", a):
            return False
        if re.fullmatch(a + r"(ville|ton|town|burg|boro|field|ia)", b) or b == "stanley":          # Gaston and Gastonia are different places
            return False
        rest = iter(b)
        return all(c in rest for c in a)

    cut = printed.endswith("…")          # a long title cut short on the roll call: compared as far as it goes
    t = words(today)

    @functools.lru_cache(maxsize=None)
    def match(i: int, j: int, p: tuple) -> bool:          # t[i:] stands for all of p[j:]
        if cut and i and j == len(p):
            return True
        if cut and i and j == len(p) - 1 and (any(w.startswith(p[j]) for w in SMALL_WORDS) or i < len(t) and t[i].startswith(p[j])):
            return True          # the last word may be cut too
        if i == len(t):
            return all(w in SMALL_WORDS for w in p[j:])
        if t[i] in SMALL_WORDS and match(i + 1, j, p):
            return True
        if j == len(p):
            return False
        if p[j] in SMALL_WORDS and match(i, j + 1, p) or short_for(t[i], p[j]) and match(i + 1, j + 1, p):
            return True
        # An acronym for the next words: SBOE, State Board of Elections; DHHS, Department of Health and Human Services.
        def acronym(k: int, jj: int) -> bool:
            if k == len(t[i]) or k > 1 and t[i][k:] == "s":          # PTs, Physical Therapists
                if match(i + 1, jj, p):
                    return True
            if k == len(t[i]):
                return False
            return jj < len(p) and (p[jj][0] == t[i][k] and acronym(k + 1, jj + 1) or p[jj] in SMALL_WORDS and acronym(k, jj + 1))
        return len(t[i]) > 1 and not re.fullmatch(r"[ivx]+", t[i]) and t[i].isalpha() and acronym(0, j)

    return match(0, 0, tuple(words(printed)))


def stamp(page: Path, out: Path) -> None:
    """Add a content fingerprint to /assets/ CSS and JS links, so browsers never mix old and new files."""
    html = page.read_text(encoding="utf-8")
    for rel in sorted(set(re.findall(r'"/assets/([\w./-]+\.(?:css|js))"', html))):
        f = out / "assets" / rel
        if f.exists():
            html = html.replace(f'"/assets/{rel}"', f'"/assets/{rel}?v={hashlib.sha256(f.read_bytes()).hexdigest()[:10]}"')
    page.write_text(html, encoding="utf-8", newline="\n")


def load_state_highlights(path: Path, st: str, mod, topic_ids: list[str], bills_by_session: dict, today: dt.date) -> list[dict]:
    if not path.exists():
        return []
    where0 = f"states/{st.lower()}/highlights.yml"
    out, slugs = [], set()
    for i, h in enumerate(load_yaml_list(path, "highlights") or [], 1):
        where = f"{where0}, highlight {i}"
        if not isinstance(h, dict):
            raise ConfigError(f"{where}: expected fields like headline:, track: and added:.")
        if h.get("hide") is True:
            continue
        headline = str(h.get("headline") or "").strip()
        if not headline:
            raise ConfigError(f"{where}: the headline is missing.")
        where = f'{where0}, "{headline}"'
        added = h.get("added")
        try:
            added_d = added if isinstance(added, dt.date) else dt.date.fromisoformat(str(added).strip())
        except ValueError:
            raise ConfigError(f"{where}: add the date you added it, like  added: {today.isoformat()}") from None
        sv = str(h.get("session") or added_d.year).strip().lower()
        if hasattr(mod, "highlight_session"):          # Delaware: General Assemblies (session: 153)
            session = mod.highlight_session(h.get("session"), added_d)
            if not session:
                raise ConfigError(f"{where}: session should be {getattr(mod, 'SESSION_HINT', 'a General Assembly number like 153, or a year like 2026')}.")
        elif re.fullmatch(r"\d{4}(rs)?", sv):
            session = f"{sv[:4]}rs"
        elif re.fullmatch(r"\d{4}s\d", sv):
            session = sv          # a special session, e.g. 2027s1
        else:
            raise ConfigError(f"{where}: session should be a year like 2027 (or 2027s1 for a special session).")
        track = h.get("track") or []
        track = [track] if isinstance(track, str) else track
        keys = []
        for t in track:
            k = mod.parse_bill(str(t))
            if not k:
                raise ConfigError(f'{where}: "{t}" is not a {mod.CONFIG["name"]} bill number this site understands. '
                                  f'Examples: {getattr(mod, "BILL_EXAMPLES", "HB 1, SB 2, HJ 3")}.')
            # D.C. numbers carry their Council Period (B26-0123), so the number alone names the session.
            s_k = mod.session_of_bill(k) if hasattr(mod, "session_of_bill") else session
            keys.append(f"{s_k}:{k}")
            cross = (bills_by_session.get(s_k, {}).get(k) or {}).get("cross")
            if cross:
                keys.append(f"{s_k}:{cross}")
        votes = []
        for v in h.get("votes") or []:
            if hasattr(mod, "vote_ref"):             # Vermont: the Journals do not number roll calls
                vid = mod.vote_ref(str(v))
                if not vid:
                    raise ConfigError(f'{where}: the vote "{v}" should look like  {mod.VOTE_EXAMPLE}')
                votes.append(vid)
                continue
            m = VOTE_REF.match(str(v))
            if not m:
                raise ConfigError(f'{where}: the vote "{v}" should look like  House 2027 #62  or  Senate 2027 #100')
            if hasattr(mod, "vote_session"):         # Maine: roll calls are numbered through both years of a Legislature
                sess = mod.vote_session(m.group(2))
                if not sess:
                    raise ConfigError(f'{where}: the vote "{v}" should look like  House 2027 #62  or  Senate 2027 #100')
            else:
                sess = m.group(2).lower() if "s" in m.group(2).lower() else f"{m.group(2)}rs"
            votes.append(f"{sess}-{'h' if m.group(1).lower() == 'house' else 's'}-{int(m.group(3))}")
        if not keys and not votes:
            raise ConfigError(f"{where}: list at least one bill number under track: (or a roll call under votes:).")
        topic = str(h.get("topic") or "").strip().lower() or None
        if topic and topic not in topic_ids:
            raise ConfigError(f'{where}: the topic "{topic}" is not in states/{st.lower()}/topics.yml. Use one of: {", ".join(topic_ids)}.')
        sl = re.sub(r"[^a-z0-9]+", "-", str(h.get("short") or headline).lower()).strip("-")[:40] or f"h{i}"
        while sl in slugs:
            sl += "-2"
        slugs.add(sl)
        out.append({"id": sl, "headline": headline, "short": str(h.get("short") or "").strip(), "topic": topic,
                    "keys": list(dict.fromkeys(keys)), "votes": votes, "added": added_d.isoformat(),
                    "summary": str(h.get("summary") or "").strip(), "note": str(h.get("note") or "").strip()})
    return out


def build_state(st: str, mod, data: Path, out: Path, site: Path, today: dt.date, sessions_override, watch: list) -> dict:
    cfg = mod.CONFIG
    src = data / "states" / st.lower()
    page_dir = out / "states" / cfg["slug"]
    d = page_dir / "data"
    (d / "votes").mkdir(parents=True, exist_ok=True)
    (d / "history").mkdir(exist_ok=True)

    edit = ROOT / "states" / st.lower()
    topics = load_topics(edit / "topics.yml") if (edit / "topics.yml").exists() else []
    term = cfg["term"]
    if sessions_override:
        sessions = [s.lower() for s in sessions_override]
    else:
        sessions = sorted(p.name for p in (src / "votes").glob("*") if p.is_dir()
                          and term["first_year"] <= int(p.name[:4]) <= term["last_year"])
    bills_by_session = {s: (read_json(src / "bills" / f"{s}.json", {}) or {}).get("bills", {}) for s in sessions}
    for y in range(term["first_year"], term["last_year"] + 1):      # highlights may name a session not read yet
        bills_by_session.setdefault(f"{y}rs", {})
    highlights = load_state_highlights(edit / "highlights.yml", st, mod, [t["id"] for t in topics], bills_by_session, today)
    label_of = mod.bill_label
    url_of = getattr(mod, "bill_url", None) or (lambda key, s: (bills_by_session.get(s, {}).get(key) or {}).get("url")
                                                 or cfg["links"]["bill"].format(bill=key.lower(), session=s.upper()))
    # Where each member's recent votes are filed: by district number when the House districts sit inside
    # the Senate districts (Maryland: 42A, 42B and 42C are in District 42), else by chamber and district.
    area = getattr(mod, "area_key", None) or (lambda ch, d: re.sub(r"[A-C]$", "", d or ""))
    key_step, amend = getattr(mod, "KEY_STEP", KEY_STEP), getattr(mod, "AMEND", AMEND)

    # ---- members
    mdoc = read_json(src / "members.json", {}) or {}
    members = {m["id"]: m for m in mdoc.get("members", [])}
    photos = {p.stem for p in (src / "photos").glob("*.jpg")} if (src / "photos").exists() else set()
    current = [m for m in members.values() if m.get("current")]
    pub = []
    for m in sorted(current, key=lambda m: (m["ch"] != "s", int(re.sub(r"\D", "", m["d"]) or 0), m["d"], m["last"])):
        pub.append({k: m.get(k) for k in ("id", "name", "last", "ch", "d", "party", "county", "committees", "office",
                                          "phone", "email", "contact", "since", "since_exact", "leader", "role", "title", "url")} | {"photo": m["id"] in photos})
    former = [{k: m.get(k) for k in ("id", "name", "last", "ch", "d", "party", "left")}
              for m in members.values() if not m.get("current")]

    # ---- votes
    votes, held = [], []
    meta = read_json(src / "meta.json", {}) or {}
    def bills_of(s):
        if s not in bills_by_session:
            bills_by_session[s] = (read_json(src / "bills" / f"{s}.json", {}) or {}).get("bills", {})
        return bills_by_session[s]

    for s in sessions:
        for p in sorted((src / "votes" / s).glob("*.json")):
            v = read_json(p)
            if not v or not v.get("id"):
                continue
            bs = v.get("bill_session") or s          # a veto override can take up last year's bill
            bills = bills_of(bs)
            kind = "bill" if v.get("bill") else "org" if ORG.search(v.get("q", "")) else None
            if not kind:
                continue          # quorum calls, honors and recognitions are not listed
            b = bills.get(v.get("bill") or "", {})
            block = v.get("bills") or []          # one roll call taking up many uncontested bills (Virginia)
            amd = bool(amend.search(v.get("act") or v.get("q", "")))
            sig = kind == "bill" and not block and not amd and bool(key_step.search((v.get("act") or "") + " " + v.get("q", "")))
            # North Carolina: the title printed on this roll call, which a later rewrite of the bill can change.
            title = v.get("title") or b.get("title") or v.get("pdf_title") or ""
            # A bill that became something else after this vote is tagged by what it was then (South Carolina keeps that title in "heading").
            then = v["heading"] if v.get("title") and v.get("heading") else b.get("synopsis")
            text = " ".join(x for x in (v.get("title") or b.get("title"), then, v.get("q"), v.get("act")) if x)
            subjects = {x.lower() for x in (b.get("broad") or []) + (b.get("narrow") or []) + (b.get("subjects") or [])}
            t = v["tot"]
            rec = {
                "id": v["id"], "ch": v["ch"], "s": s, "seq": v["seq"], "date": v["date"],
                "bill": label_of(v["bill"]) if v.get("bill") else "", "key": v.get("bill") or "",
                "title": title, "q": v.get("q", ""), "act": v.get("act", ""),
                "res": v.get("res", ""), "tot": [t.get("Y", 0), t.get("N", 0), t.get("X", 0), t.get("E", 0), t.get("A", 0)],
                "topics": tag_topics(text, subjects, topics) if kind == "bill" and not block else [], "sig": sig, "amd": amd,
                "src": v["src"], "cross": label_of(b["cross"]) if b.get("cross") else "",
                "url": url_of(v["bill"], bs) if v.get("bill") and not block else "",
                "_pos": v.get("pos", {}), "_skeys": [f"{bs}:{k}" for k in (block or [v.get("bill")])],
                "_sum": b.get("sum", "") if kind == "bill" and not block else "",          # Florida: the Legislature's own summary
                "_sumnote": b.get("sum_note", "") if kind == "bill" and not block else "",          # Connecticut: when it may no longer fit
                "_d": v.get("d") or {mid: (members.get(mid) or {}).get("d") for mid in v.get("pos", {})},
            }
            if block:
                rec["blk"] = [label_of(k) for k in block]
                if len(block) > 1:
                    rec["title"] = f"Block vote on {len(block)} bills"
            if v.get("title") and b.get("title") and not same_title(v["title"], b["title"]):
                rec["now"] = b["title"]
            for k in ("printed", "chair", "swap", "note"):
                if v.get(k):
                    rec[k] = v[k]
            votes.append(rec)
    for k, h in (meta.get("held") or {}).items():
        if h.get("session") in sessions or not sessions_override and term["first_year"] <= int((h.get("session") or "0")[:4] or 0) <= term["last_year"]:
            held.append({"ch": h["ch"], "seq": h["seq"], "url": h["url"], "why": h["why"], "label": h.get("label", "")})
    votes.sort(key=lambda v: (v["date"], v["seq"]), reverse=True)
    index = {v["id"]: v for v in votes}

    # ---- editor highlights
    by_bill: dict[str, list] = {}
    for v in votes:
        if v["key"]:
            for k in v["_skeys"]:
                by_bill.setdefault(k, []).append(v["id"])
    editor, in_editor = [], set()
    for h in highlights:
        ids = {i for k in h["keys"] for i in by_bill.get(k, [])} | {i for i in h["votes"] if i in index}
        steps = sorted(ids, key=lambda i: (index[i]["date"], index[i]["ch"] != "h", index[i]["seq"]))
        for i in steps:
            index[i]["hl"] = h["id"]
            # Not on a vote taken before the bill was retitled: that vote may have been on something else.
            if h["topic"] and h["topic"] not in index[i]["topics"] and not index[i].get("now"):
                index[i]["topics"].append(h["topic"])
            in_editor.add(i)
        sess, key = h["keys"][0].split(":") if h["keys"] else (None, None)
        b = bills_by_session.get(sess, {}).get(key, {}) if key else {}
        chambers = {index[i]["ch"] for i in steps}
        passed_one = any(index[i]["sig"] and index[i]["res"] in ("Passed", "Prevailed") for i in steps)      # Maine: "Prevailed"
        bicameral = len(cfg["chambers"]) == 2
        waiting = ("s" if chambers == {"h"} else "h") if bicameral and len(chambers) == 1 and passed_one and not b.get("passed") and not b.get("over") else None
        editor.append({"kind": "editor", "id": h["id"], "headline": h["headline"], "short": h["short"], "topic": h["topic"],
                       "summary": h["summary"], "note": h["note"], "steps": steps, "added": h["added"], "waiting": waiting,
                       "bill": label_of(key) if key else "", "status": b.get("status", ""),
                       "chapter": b.get("chapter", ""), "url": url_of(key, sess) if key else ""})
        if not steps:
            print(f"Note ({st}): no roll call votes yet for highlight \"{h['headline']}\".")
    editor.sort(key=lambda c: max([index[i]["date"] for i in c["steps"]] + [c["added"]]), reverse=True)

    # ---- watchlist cards: bills with recent final-passage votes on a followed topic
    window = (today - dt.timedelta(days=WATCH_DAYS)).isoformat()
    groups: dict[str, list] = {}
    for v in votes:
        if v["id"] not in in_editor and v["sig"] and v["topics"]:
            groups.setdefault(v["_skeys"][0], []).append(v["id"])
    watch_cards = []
    for k, ids in groups.items():
        newest = max(ids, key=lambda i: (index[i]["date"], index[i]["seq"]))
        if index[newest]["date"] < window:
            continue
        steps = sorted(ids, key=lambda i: (index[i]["date"], index[i]["seq"]))[-8:]
        sess, key = k.split(":")
        b = bills_by_session.get(sess, {}).get(key, {})
        topic = next(t["id"] for t in topics if t["id"] in index[newest]["topics"])
        watch_cards.append({"kind": "watch", "id": f"w-{k}", "topic": topic, "bill": index[newest]["bill"],
                            "title": index[newest]["title"], "steps": steps, "newest": index[newest]["date"],
                            "status": b.get("status", ""), "chapter": b.get("chapter", "")})
    watch_cards.sort(key=lambda c: c["newest"], reverse=True)
    watch_cards = watch_cards[:WATCH_MAX]

    # ---- members-elect (shown before the new legislature takes office, once results are official)
    elected = None
    transition = today.isoformat() < term["start"]
    if transition:
        e = read_json(src / "elected.json", {}) or {}
        new_listed = any((m.get("since") or "") >= term["start"] for m in current)
        if e.get("official") and not new_listed and any(e.get("s", {}).values()):
            elected = {"s": e.get("s", {}), "h": e.get("h", {}), "s_url": e.get("s_url"), "h_url": e.get("h_url")}

    # ---- write
    page = page_dir / "index.html"
    html = (site / "states" / "state.html").read_text(encoding="utf-8")
    # Page wording; a state's CONFIG["page"] can change any of it (D.C.: Councilmembers, wards).
    words = {"LAWMAKERS": "state lawmakers", "WHERE": f"in {cfg['capital']}", "UNIT": "district", "UNITS": "legislative districts",
             "VOTE": "floor vote", "FRESH": "Updated daily",
             # The backup address lookup is mentioned only for states that have one (Maryland, Virginia).
             "BACKUP": f" (or, if that does not answer, the State of {cfg['name']}’s)" if cfg.get("geocoder") else ""} | cfg.get("page", {})
    for k, val in {"ST": st, "SLUG": cfg["slug"], "NAME": cfg["name"], "BODY": cfg["body"], "CAPITAL": cfg["capital"]}.items() | words.items():
        html = html.replace("{{" + k + "}}", val)
    page.write_text(html, encoding="utf-8", newline="\n")
    stamp(page, out)
    public = lambda v: {k: x for k, x in v.items() if not k.startswith("_")}  # noqa: E731
    write_json(d / "votes.json", [public(v) for v in votes])
    write_json(d / "members.json", {"current": pub, "former": former})
    write_json(d / "topics.json", [{"id": t["id"], "name": t["name"]} for t in topics])
    write_json(d / "highlights.json", {"editor": editor, "watch": watch_cards})
    for v in votes:
        write_json(d / "votes" / f"{v['id']}.json", public(v) | {"pos": v["_pos"], "d": v["_d"]} | ({"sum": v["_sum"]} if v["_sum"] else {}) | ({"sumNote": v["_sumnote"]} if v["_sum"] and v["_sumnote"] else {}))
    by_ch = {c: [v["id"] for v in votes if v["ch"] == c] for c in cfg["chambers"]}
    card_ids = {i for c in editor + watch_cards for i in c["steps"]}
    # Each member's recent votes, filed under the district they represented on the day of each vote, and under the one
    # they represent now if that is another (Michigan's senators, whose districts were redrawn).
    here = {m["id"]: area(m["ch"], m["d"]) for m in current if m.get("d")}
    per: dict[str, dict] = {}
    for c in cfg["chambers"]:
        for vid in by_ch[c]:                  # newest first
            v = index[vid]
            for mid, code in v["_pos"].items():
                n = area(c, v["_d"].get(mid)) if v["_d"].get(mid) else ""
                for at in dict.fromkeys((n, here.get(mid, n))):
                    rows = per.setdefault(at, {}).setdefault(mid, [])
                    if len(rows) < HISTORY or vid in card_ids:
                        rows.append([vid, code])
    districts = {area(m["ch"], m["d"]) for m in members.values() if m.get("d")} | set(per)
    for n in sorted(x for x in districts if x):
        hist = per.get(n, {})
        refs = {i for rows in hist.values() for i, _ in rows}
        write_json(d / "history" / f"{n}.json", {"members": hist, "votes": {i: public(index[i]) for i in refs}})
    if (src / "photos").exists():
        shutil.copytree(src / "photos", d / "photos", ignore=shutil.ignore_patterns("_*"), dirs_exist_ok=True)
    latest = votes[0]["date"] if votes else None
    write_json(d / "state.json", {
        "st": st, "name": cfg["name"], "body": cfg["body"], "capital": cfg["capital"], "chambers": cfg["chambers"],
        "layout": cfg.get("layout", "nested"), "districts": cfg["districts"], "majority": cfg["majority"],
        "zooms": cfg["zooms"], "links": cfg["links"], "words": cfg.get("words", {}), "tally": cfg.get("tally"),
        "about": cfg.get("about", {}), "geocoder": cfg["geocoder"], "districtLayer": cfg["district_layer"], "term": term,
        "credit": cfg.get("credit"), "transition": transition, "elected": elected, "sessions": sessions, "held": held,
        "lastChecked": meta.get("last_checked"), "latestVote": latest, "voteCount": len(votes),
        "built": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
    } | (mod.public_config(meta) if hasattr(mod, "public_config") else {}))

    # ---- morning watchlist email: this run's new votes on highlighted bills, and divided votes on
    # followed topics. State legislatures pass hundreds of bills a week near-unanimously during
    # session, so a topic vote is emailed only when at least DIVIDED of the Yea and Nay votes went
    # the other way. Every vote is still on the site.
    changes = set((read_json(src / "changes.json", {}) or {}).get("votes", []))
    fresh = (today - dt.timedelta(days=10)).isoformat()
    names = {t["id"]: t["name"] for t in topics}
    heads = {c["id"]: c["headline"] for c in editor}

    def divided(v: dict) -> bool:
        y, n = v["tot"][0], v["tot"][1]
        return y + n > 0 and min(y, n) >= DIVIDED * (y + n)

    for i in sorted(changes, key=lambda i: (index[i]["date"], index[i]["ch"], index[i]["seq"]) if i in index else ("", "", 0)):
        v = index.get(i)
        if v and v["date"] >= fresh and (v.get("hl") or (v["topics"] and v["sig"] and divided(v))):
            watch.append(public(v) | {"state": st, "stateName": cfg["name"], "bodyName": cfg["body"], "slug": cfg["slug"],
                                      "topicNames": [names[t] for t in v["topics"] if t in names],
                                      "hlName": heads.get(v.get("hl"), ""), "chamberName": cfg["chambers"][v["ch"]]["name"]})
    print(f"{st}: {len(votes)} votes listed, {len(pub)} members, {len(editor)} editor highlights, "
          f"{len(watch_cards)} watchlist cards, {len(held)} tallies held back")
    return {"url": f"/states/{cfg['slug']}/", "latestVote": latest, "votes": len(votes)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--site", default=str(ROOT / "site"))
    ap.add_argument("--watch-out", help="write this run's new watchlist matches here (for the morning email)")
    ap.add_argument("--sessions", nargs="*", help="show these sessions instead of the current term's (testing)")
    ap.add_argument("--today", help="pretend today is this date (testing)")
    args = ap.parse_args()
    data, out, site = Path(args.data), Path(args.out), Path(args.site)
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()
    try:
        states = load_states(ROOT / "states.yml", CONNECTORS)
        watch: list = []
        built = {}
        for st, info in states.items():
            if info["status"] == "open":
                built[st] = build_state(st, CONNECTORS[st], data, out, site, today, args.sessions, watch)
    except (StatesError, ConfigError) as e:
        print(f"::error::Not published. {e} The site still shows the previous version.")
        return 1
    except yaml.YAMLError as e:
        print(f"::error::Not published. A state editor file could not be read ({e}). The site still shows the previous version.")
        return 1
    land = out / "states"
    land.mkdir(parents=True, exist_ok=True)
    shutil.copy(site / "states" / "index.html", land / "index.html")
    (land / "state.html").unlink(missing_ok=True)      # the page template, copied over by build.py
    stamp(land / "index.html", out)
    rows = [{"st": st, "name": NAMES[st], "status": i["status"], "note": i["note"], "url": built.get(st, {}).get("url", ""),
             "layout": CONNECTORS[st].CONFIG.get("layout", "nested") if st in CONNECTORS else ""}
            for st, i in sorted(states.items(), key=lambda kv: kv[1]["order"])]
    write_json(land / "data" / "states.json", {"states": rows, "built": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()})
    if args.watch_out:
        write_json(Path(args.watch_out), {"date": today.isoformat(), "matches": watch}, pretty=True)
    print(f"Built /states/ with {len(built)} open state(s): {', '.join(built) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
