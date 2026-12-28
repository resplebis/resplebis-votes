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
import alerts  # noqa: E402
import roster_check  # noqa: E402
from common import read_json  # noqa: E402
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
        alerts.note(Path(args.data), {"The list of states": [f"states.yml: {e}"]}, today)
        return 2

    found: dict[str, list[str]] = {"The list of states": []}

    def one(st: str) -> int:
        """Update one state; how many problems it had."""
        name = CONNECTORS[st].CONFIG["name"]
        saved = Path(args.data) / "states" / st.lower() / "members.json"
        before = (read_json(saved, {}) or {}).get("members", [])
        try:
            run = CONNECTORS[st].update(Path(args.data), today, args)
        except Exception as e:     # one state's trouble must never stop the Congress update
            print(f"PROBLEM ({st}): the update stopped: {type(e).__name__}: {e}", flush=True)
            found[name] = [f"the update stopped: {type(e).__name__}: {e}"]
            return 1
        try:          # the members on the page against the official list
            wrong = roster_check.check(CONNECTORS[st], run, before, (read_json(saved, {}) or {}).get("members", []), today.isoformat())
        except Exception as e:
            wrong = [f"the members could not be compared with the official list ({type(e).__name__}: {e})"]
        for w in wrong:
            run.problem(w)
        if getattr(run, "official", None) and not wrong:
            print(f"{st}: the members match the official list ({', '.join(str(len(r)) for r in run.official.values())})", flush=True)
        found[name] = list(run.problems)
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
    held = {CONNECTORS[st].CONFIG["name"]: (read_json(Path(args.data) / "states" / st.lower() / "meta.json", {}) or {}).get("held") or {}
            for st in todo}
    alerts.note(Path(args.data), found, today, held)
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
