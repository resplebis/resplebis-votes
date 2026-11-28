"""Shared helpers for the state legislatures pages (states.yml and per-state editor files)."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}


class StatesError(Exception):
    pass


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def load_states(path: Path, connectors: dict) -> dict:
    """Read states.yml. Returns {code: {"status", "note", "order"}}; raises StatesError with a plain message."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise StatesError(f"states.yml could not be read{f' near line {mark.line + 1}' if mark else ''}. "
                          "Check indentation, colons and quotes on that line.") from None
    if not isinstance(raw, list):
        raise StatesError("states.yml must be a list of states, each starting with a dash (-).")
    out = {}
    for i, s in enumerate(raw, 1):
        if not isinstance(s, dict):
            raise StatesError(f"states.yml, entry {i}: expected fields like state:, status: and note:.")
        code = str(s.get("state") or "").strip().upper()
        if code not in NAMES:
            raise StatesError(f'states.yml, entry {i}: "{code}" is not a two-letter state code (use DC for D.C.).')
        status = str(s.get("status") or "").strip().lower()
        if status not in ("open", "next"):
            raise StatesError(f'states.yml, {code}: status must be "open" or "next" (leave a state out to show it as planned).')
        if status == "open" and code not in connectors:
            raise StatesError(f"states.yml, {code}: this state's data connection is not built yet, so it cannot be "
                              "open. Use status: next for now.")
        if code in out:
            raise StatesError(f"states.yml: {code} is listed twice.")
        out[code] = {"status": status, "note": str(s.get("note") or "").strip(), "order": i}
    return out
