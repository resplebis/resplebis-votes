#!/usr/bin/env python3
"""Add the votes ticked in a watchlist issue to highlights.yml.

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

TICKED = re.compile(r"^\s*[-*]\s*\[[xX]\]\s.*?<!--\s*hl:(\{.*?\})\s*-->", re.M)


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
    blocks, added = [], []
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
