#!/usr/bin/env python3
"""Add the votes ticked in a watchlist issue to highlights.yml (Congress) or to
states/<state>/highlights.yml (state legislatures).

    python pipeline/promote.py "$GITHUB_EVENT_PATH" highlights.yml

Appends one entry per newly ticked measure (skipping measures already highlighted),
keeps every comment in the file, and writes "added=..." to $GITHUB_OUTPUT.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import measure_display, parse_measure  # noqa: E402
from state_connectors import CONNECTORS  # noqa: E402

TICKED = re.compile(r"^\s*[-*]\s*\[[xX]\]\s.*?<!--\s*hl:(\{.*?\})\s*-->", re.M)


def session_key(value) -> str:
    """2027 / "2027" / "2027rs" -> "2027"; "2027s1" -> "2027s1" (special sessions number bills separately)."""
    v = str(value or "").strip().lower()
    return v[:4] if re.fullmatch(r"\d{4}(rs)?", v) else v if re.fullmatch(r"\d{4}s\d", v) else ""


def promote_states(picks: list, root: Path) -> list[str]:
    """Ticked state legislature votes go to states/<state>/highlights.yml, tracked by bill number and session."""
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    added = []
    for st in sorted({p["state"] for p in picks}):
        if st not in CONNECTORS:
            print(f"Skipped ticked votes for {st}: no data connection for that state.")
            continue
        parse_bill = CONNECTORS[st].parse_bill
        # D.C. numbers carry their Council Period (B26-0123): tracked by number alone, no session line.
        own_session = getattr(CONNECTORS[st], "session_of_bill", None)
        # Delaware: General Assembly numbers (session: 153) instead of years.
        ga_key = getattr(CONNECTORS[st], "session_key", None)
        ga_of = getattr(CONNECTORS[st], "highlight_session", None)
        path = root / "states" / st.lower() / "highlights.yml"
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        tracked = set()
        for h in yaml.safe_load(text) or []:
            if not isinstance(h, dict):
                continue
            if ga_of:
                try:
                    added_d = dt.date.fromisoformat(str(h.get("added"))[:10])
                except ValueError:
                    added_d = dt.date.today()
                year = ga_key(ga_of(h.get("session"), added_d) or "")
            else:
                year = "" if own_session else session_key(h.get("session") or str(h.get("added") or "")[:4])
            for t in (h.get("track") or []) if not isinstance(h.get("track"), str) else [h["track"]]:
                k = parse_bill(str(t))
                if k:
                    tracked.add((year, k))
        blocks = []
        for p in (x for x in picks if x["state"] == st):
            key = parse_bill(p.get("bill", ""))
            year = ga_key(p.get("session", "")) if ga_key else "" if own_session else session_key(p.get("session", ""))
            if not key or (not year and not own_session) or (year, key) in tracked:
                continue
            tracked.add((year, key))
            blocks.append(f"\n- headline: {json.dumps(p.get('title') or p['bill'], ensure_ascii=False)}\n  topic: {p['topic']}\n"
                          f"  track: [{p['bill']}]\n" + (f"  session: {year}\n" if year else "") + f"  added: {today}\n"
                          f"  # summary: add a Res Plebis summary here (delete the # to publish it)\n")
            added.append(f"{st} {p['bill']}" + (f" ({year})" if year else ""))
        if blocks:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text.rstrip("\n") + "\n" + "".join(blocks), encoding="utf-8")
            yaml.safe_load(path.read_text(encoding="utf-8"))  # fail loudly if the result is not valid YAML
    return added


def main() -> int:
    event = json.load(open(sys.argv[1], encoding="utf-8"))
    path = Path(sys.argv[2])
    body = (event.get("issue") or {}).get("body") or ""
    picks = []
    for raw in TICKED.findall(body):
        try:
            picks.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    state_picks = [p for p in picks if p.get("state")]
    picks = [p for p in picks if not p.get("state")]
    added = promote_states(state_picks, path.resolve().parent)
    text = path.read_text(encoding="utf-8")
    existing = yaml.safe_load(text) or []
    tracked, refs = set(), set()
    for h in existing:
        if not isinstance(h, dict):
            continue
        for t in (h.get("track") or []) if not isinstance(h.get("track"), str) else [h["track"]]:
            p = parse_measure(str(t))
            if p:
                tracked.add((p, int(h.get("congress") or 0)))
                tracked.add((p, 0))
        refs.update(str(v).strip().lower() for v in h.get("votes") or [])

    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    blocks = []
    for p in picks:
        measure = parse_measure(p.get("legis", ""))
        headline = json.dumps(p.get("title") or p.get("legis") or "Vote", ensure_ascii=False)
        if measure:
            if (measure, int(p["c"])) in tracked or (measure, 0) in tracked:
                continue
            tracked.add((measure, int(p["c"])))
            name = measure_display(*measure)
            blocks.append(f"\n- headline: {headline}\n  topic: {p['topic']}\n  track: [{name}]\n"
                          f"  congress: {int(p['c'])}\n  added: {today}\n"
                          f"  # summary: add a Res Plebis summary here (delete the # to publish it)\n")
            added.append(name)
        else:
            ref = f"{'House' if p['ch'] == 'h' else 'Senate'} {int(p['year'])} #{int(p['roll'])}"
            if ref.lower() in refs:
                continue
            refs.add(ref.lower())
            blocks.append(f"\n- headline: {headline}\n  topic: {p['topic']}\n  votes: [\"{ref}\"]\n"
                          f"  added: {today}\n"
                          f"  # summary: add a Res Plebis summary here (delete the # to publish it)\n")
            added.append(ref)
    if blocks:
        path.write_text(text.rstrip("\n") + "\n" + "".join(blocks), encoding="utf-8")
        yaml.safe_load(path.read_text(encoding="utf-8"))  # fail loudly if the result is not valid YAML
    summary = ", ".join(added)
    print(f"Added: {summary}" if added else "Nothing new to add.")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"added={summary}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
