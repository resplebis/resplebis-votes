#!/usr/bin/env python3
"""Fetch state legislature data (members, bills, roll call votes) for the states in states.yml
that are open or coming next and have a data connection.

    python pipeline/states_update.py --data data
    python pipeline/states_update.py --data ../test-data --sessions 2026rs --max-new 40   (testing)

Saves into the data folder under states/<state>/ (on GitHub: the "data" branch).
Exit code 0 = everything worked; 2 = finished, but some sources had problems (details are
printed and saved in states/<state>/meta.json).
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from state_connectors import CONNECTORS  # noqa: E402
from states_common import ROOT, StatesError, load_states  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True, help="data folder (the checked-out data branch)")
    ap.add_argument("--state", help="only this state, e.g. MD")
    ap.add_argument("--sessions", nargs="*", help="read these sessions instead of the current ones, e.g. 2026rs (testing)")
    ap.add_argument("--max-new", type=int, default=2500, help="cap on new roll calls read per chamber and session")
    ap.add_argument("--max-details", type=int, help="cap on member pages read this run (testing)")
    ap.add_argument("--skip-photos", action="store_true")
    ap.add_argument("--today", help="pretend today is this date (testing)")
    ap.add_argument("--email-run", action="store_true", help="this run sends the morning watchlist email")
    ap.add_argument("--probe", action="store_true", help="print the shape of a source's answers (building a new connector)")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()
    try:
        states = load_states(ROOT / "states.yml", CONNECTORS)
    except StatesError as e:      # reported, but the day's Congress data is still saved
        print(f"::error::{e}")
        return 2

    def one(st: str) -> int:
        """Update one state; how many problems it had."""
        try:
            run = CONNECTORS[st].update(Path(args.data), today, args)
        except Exception as e:     # one state's trouble must never stop the Congress update
            print(f"PROBLEM ({st}): the update stopped: {type(e).__name__}: {e}", flush=True)
            return 1
        print(f"{st}: {len(run.changed)} new roll calls, {len(run.problems)} problems", flush=True)
        return len(run.problems)

    todo = []
    for st in CONNECTORS:
        if args.state and st != args.state.upper():
            continue
        if states.get(st, {}).get("status") not in ("open", "next"):
            print(f"{st}: not open or next in states.yml; skipped")
            continue
        todo.append(st)
    # A state whose website asks for long pauses (Florida: 10 seconds) is read alongside the others, which go one by one.
    slow = [st for st in todo if CONNECTORS[st].CONFIG.get("slow_site")]
    with ThreadPoolExecutor(max_workers=max(1, len(slow))) as pool:
        waiting = [pool.submit(one, st) for st in slow]
        problems = sum(one(st) for st in todo if st not in slow) + sum(w.result() for w in waiting)
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
