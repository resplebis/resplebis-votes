"""Shared helpers for the Res Plebis vote map pipeline.

Standard library only (plus PyYAML / Pillow where noted by callers).
"""
from __future__ import annotations

import datetime as dt
import gzip
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

USER_AGENT = "Mozilla/5.0 (compatible; votes-map-bot/1.0)"
CONGRESS_API = "https://api.congress.gov/v3"

# Two-letter codes for the 50 states, D.C. and the five territories with a House delegate.
STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "PR": "Puerto Rico", "GU": "Guam", "VI": "U.S. Virgin Islands", "AS": "American Samoa",
    "MP": "Northern Mariana Islands",
}

# Vote codes used everywhere: Y yea, N nay, P present, X not voting.
VOTE_CODES = {
    "yea": "Y", "aye": "Y", "yes": "Y", "guilty": "Y",
    "nay": "N", "no": "N", "not guilty": "N",
    "present": "P", "present, giving live pair": "P",
    "not voting": "X",
}


def vote_code(raw: str) -> str:
    """Map an official vote string to Y/N/P/X. Anything else (a name in a
    Speaker election, for example) is kept as written."""
    raw = (raw or "").strip()
    return VOTE_CODES.get(raw.lower(), raw or "X")


class FetchError(Exception):
    pass


def _redact(text: str) -> str:
    """Hide keys sent in a web address (Congress.gov's api_key=, the New York Senate's key=)."""
    return re.sub(r"([?&](?:api_)?key=)[^&\s]+", r"\1***", str(text))


def fetch(url: str, *, headers: dict | None = None, tries: int = 4, timeout: int = 45,
          binary: bool = False, allow_404: bool = False, first_bytes: int | None = None,
          retry_403: bool = False, context=None):
    """GET a URL with retries on 429 / 5xx / network errors (and 403 when retry_403 is set:
    senate.gov answers 403 for a while when it thinks requests come too fast). context: an ssl.SSLContext for a site
    whose certificate needs help to be checked (Connecticut's leaves out an intermediate certificate)."""
    h = {"User-Agent": USER_AGENT}
    if first_bytes:
        h["Range"] = f"bytes=0-{first_bytes - 1}"
    else:
        h["Accept-Encoding"] = "gzip"
    if headers:
        h.update(headers)
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body if binary else body.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404 and allow_404:
                return None
            if e.code in (400, 401, 404, 410) or (e.code == 403 and not retry_403) or attempt == tries - 1:
                raise FetchError(f"HTTP {e.code} for {_redact(url)}") from None
            last = f"HTTP {e.code}"
            retry_after = e.headers.get("Retry-After") if e.headers else None
            wait = int(retry_after) if retry_after and retry_after.isdigit() else 5 * 2 ** attempt
            print(f"  waiting {min(wait, 120)}s after HTTP {e.code} from {_redact(url).split('?')[0]}", flush=True)
            time.sleep(min(wait, 120))
        except http.client.InvalidURL as e:
            raise FetchError(f"{_redact(url)} is not a valid address") from e
        # HTTPException, EOFError and zlib.error: an answer that was cut short.
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException, EOFError, zlib.error) as e:
            last = type(e).__name__
            print(f"  retrying after {last} from {_redact(url).split('?')[0]}", flush=True)
            time.sleep(3 * 2 ** attempt)
    raise FetchError(f"{_redact(url)} failed after {tries} tries ({last})")


class CongressAPI:
    """Small client for the Congress.gov API. The key travels in a header, never in URLs or logs."""

    def __init__(self, key: str, budget: int = 4500):
        self.key = key
        self.budget = budget
        self.calls = 0
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return bool(self.key) and self.calls < self.budget

    def get(self, path: str, **params) -> dict:
        with self._lock:
            if self.calls >= self.budget:
                raise FetchError("Congress.gov call budget for this run is used up")
            self.calls += 1
        params = {"format": "json", **params}
        url = f"{CONGRESS_API}/{path}?{urllib.parse.urlencode(params)}"
        return json.loads(fetch(url, headers={"X-Api-Key": self.key}))

    def paginate(self, path: str, list_key: str, limit: int = 250) -> list:
        out, offset = [], 0
        while True:
            page = self.get(path, limit=limit, offset=offset)
            items = page.get(list_key) or []
            out.extend(items)
            if not page.get("pagination", {}).get("next") or not items:
                return out
            offset += len(items)


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, obj, pretty: bool = False) -> bool:
    """Write JSON only when the content changed (keeps git history quiet). Returns True if written."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=1 if pretty else None,
                      separators=None if pretty else (",", ":"), sort_keys=False)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def congress_for(day: dt.date) -> int:
    """Congress in session on a date. A new Congress starts at noon on Jan. 3 of odd years."""
    year = day.year
    if year % 2 == 1 and day.month == 1 and day.day < 3:
        year -= 1
    return (year - 1789) // 2 + 1


def first_year(congress: int) -> int:
    return 1789 + (congress - 1) * 2


def session_year(congress: int, session: int) -> int:
    return first_year(congress) + session - 1


BILL_TYPES = {
    # code: (display prefix, congress.gov API type)
    "HR": ("H.R.", "hr"), "S": ("S.", "s"),
    "HRES": ("H.Res.", "hres"), "SRES": ("S.Res.", "sres"),
    "HJRES": ("H.J.Res.", "hjres"), "SJRES": ("S.J.Res.", "sjres"),
    "HCONRES": ("H.Con.Res.", "hconres"), "SCONRES": ("S.Con.Res.", "sconres"),
}
_DISPLAY_TO_CODE = {re.sub(r"[^A-Z]", "", v[0].upper()): k for k, v in BILL_TYPES.items()}


def parse_measure(text: str):
    """Parse 'H.R. 2347', 'H R 2347', 'HR2347', 'S.J.Res. 197', 'H CON RES 93' -> ('HR', '2347').
    Returns None for nominations, treaties and anything else."""
    if not text:
        return None
    m = re.match(r"^\s*([A-Za-z. ]+?)\s*(\d+)\s*$", text.strip())
    if not m:
        return None
    letters = re.sub(r"[^A-Z]", "", m.group(1).upper())
    code = _DISPLAY_TO_CODE.get(letters) or (letters if letters in BILL_TYPES else None)
    return (code, m.group(2)) if code else None


def measure_display(code: str, number: str) -> str:
    return f"{BILL_TYPES[code][0]} {number}"


def bill_key(congress: int, code: str, number: str) -> str:
    return f"{congress}-{BILL_TYPES[code][1]}-{number}"


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
