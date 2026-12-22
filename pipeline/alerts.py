#!/usr/bin/env python3
"""Decide when trouble with a source is worth an email.

GitHub emails when a run fails. Official websites are often down for a morning, and the next run catches up, so
a run is marked failed (the last job in .github/workflows/update.yml) only when

  * a source (Congress or one state) has had trouble on three days without a good run in between,
  * a vote is still held back on the third day, or
  * a message asks for a correction (some of those are given only once),

and at most once a week for the same trouble. Everything else is in the run's log. A run that cannot save the
votes or publish the site always fails, whatever is decided here.

update.py and states_update.py call note() with what went wrong. Then

    python pipeline/alerts.py --data data

prints it, saves alerts.json in the data folder, and tells the workflow whether to fail (outputs "alert", "why").
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_json, write_json  # noqa: E402
from watchlist import ap_date  # noqa: E402

DAYS = 3        # days of trouble before an email
AGAIN = 7       # days before the same trouble is emailed again
# Messages that ask someone to correct or check something.
ACT = re.compile(r"\bplease\b|\badd (them|it|its|each|a line|the|their)\b|\bis added to\b|\bupdate CONFIG\b|pipeline/state_|"
                 r"\bstates/\w+/|states\.yml|would not be noticed|^no .*\bkey\b", re.I)


def note(data: Path, found: dict[str, list[str]], today: dt.date, held: dict[str, dict] | None = None) -> None:
    """Record this run's problems by source (an empty list: the source was read without trouble), and the votes
    each state holds back (by their key in its meta.json)."""
    path, day = Path(data) / "alerts.json", today.isoformat()
    doc = read_json(path, None) or {}
    sources, waiting = doc.setdefault("sources", {}), doc.setdefault("held", {})
    doc.setdefault("told", {})
    for src, msgs in found.items():
        if not msgs:
            sources.pop(src, None)
            continue
        e = sources.setdefault(src, {"since": day, "days": 0, "last": ""})
        e.update({"days": e["days"] + (e["last"] != day), "last": day, "problems": list(msgs), "new": True})
    for src, votes in (held or {}).items():
        # The votes a state holds back when it is first seen here are known already; only later ones are emailed.
        was, first = waiting.get(src) or {}, src not in waiting
        waiting[src] = {k: was.get(k) or {"since": day, "label": str(v.get("label") or k), "told": first} for k, v in votes.items()}
    write_json(path, doc, pretty=True)


def decide(data: Path, today: dt.date) -> list[str]:
    """What to email about now, one line each; remembers it, so it is not repeated within a week."""
    path = Path(data) / "alerts.json"
    doc = read_json(path, None) or {}
    sources, told = doc.get("sources") or {}, doc.get("told") or {}
    old = (today - dt.timedelta(days=AGAIN)).isoformat()
    told = {k: d for k, d in told.items() if d > old}
    why = []
    for src, e in sources.items():
        if not e.pop("new", False):          # not read in this run
            continue
        msgs = e["problems"]
        ask = [m for m in msgs if ACT.search(m) and f"{src}: {m}" not in told]
        if ask:
            why.append(f"{src} needs a correction: " + " / ".join(ask[:3]) + (f" (and {len(ask) - 3} more)" if len(ask) > 3 else ""))
            told.update({f"{src}: {m}": today.isoformat() for m in ask})
        if e["days"] < DAYS:
            e.pop("emailed", None)
        elif (e.get("emailed") or "") <= old:
            why.append(f"{src} has had trouble for {e['days']} days, since {ap_date(e['since'])}: {msgs[0]}"
                       + (f" (and {len(msgs) - 1} more)" if len(msgs) > 1 else ""))
            e["emailed"] = today.isoformat()
    third = (today - dt.timedelta(days=DAYS - 1)).isoformat()
    for src, votes in (doc.get("held") or {}).items():
        due = [v for v in votes.values() if not v["told"] and v["since"] <= third]
        if due:
            why.append(f"{src}: {len(due)} vote{'s' if len(due) > 1 else ''} still left off the page since {ap_date(min(v['since'] for v in due))}: "
                       + ", ".join(v["label"] for v in due[:5]) + (" and others" if len(due) > 5 else ""))
            for v in due:
                v["told"] = True
    if doc:
        doc["told"] = told
        write_json(path, doc, pretty=True)
    return why


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True, help="data folder (the checked-out data branch)")
    ap.add_argument("--today", help="pretend today is this date (testing)")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()
    doc = read_json(Path(args.data) / "alerts.json", None) or {}
    for src, e in (doc.get("sources") or {}).items():
        if e.get("new"):
            for m in e["problems"]:
                print(f"{src} (day {e['days']}): {m}", flush=True)
    why = decide(Path(args.data), today)
    for w in why:
        print(f"EMAIL: {w}", flush=True)
    if not why:
        print("Nothing to email about.", flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        line = " ".join("  |  ".join(why).split())[:3000]
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"alert={'true' if why else 'false'}\nwhy={line}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
