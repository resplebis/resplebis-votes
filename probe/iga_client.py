"""Reads api.iga.in.gov with the key kept in the GitHub secret IN_API_KEY. The key goes in two headers, so: no redirect is ever followed
with them, no header is ever printed, and an error message names only the path and the status."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

HOST = "https://api.iga.in.gov"
GAP = 1.0          # seconds between requests (the limit is 100 a second)
PAUSE = 120        # after a 429: the office asks for at least 1-2 minutes


class ApiError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)
_last = 0.0


def get(path: str, accept: str = "application/json"):
    """The parsed JSON, or the bytes of a PDF. A file kept on another host is fetched from there without either header."""
    global _last
    key = os.environ.get("IN_API_KEY", "").strip()
    if not key:
        raise ApiError("no key (GitHub secret IN_API_KEY)")
    if not path.startswith("/") or path.startswith("//"):
        raise ApiError("not a path on the data service")
    for n in range(3):
        time.sleep(max(0.0, _last + GAP - time.monotonic()))
        req = urllib.request.Request(HOST + path, headers={"Accept": accept})
        req.add_unredirected_header("x-api-key", key)
        req.add_unredirected_header("User-Agent", f"iga-api-client-{key}")
        try:
            with OPENER.open(req, timeout=60) as r:
                body = r.read()
            return json.loads(body) if accept == "application/json" else body
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                return elsewhere(e.headers.get("Location", ""), accept)
            if e.code == 429 and n < 2:
                time.sleep(PAUSE)
                continue
            if e.code >= 500 and n < 2:
                time.sleep(10 * (n + 1))
                continue
            raise ApiError(f"HTTP {e.code} for {path.split('?')[0]}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
            if n == 2:
                raise ApiError(f"{type(e).__name__} for {path.split('?')[0]}") from None
            time.sleep(10 * (n + 1))
        finally:
            _last = time.monotonic()
    raise ApiError(f"no answer for {path.split('?')[0]}")


def elsewhere(url: str, accept: str):
    """Follows one redirect with a plain agent and no key."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise ApiError("redirect without an https address")
    if u.hostname == "api.iga.in.gov":
        raise ApiError("redirect inside the data service")
    if not (u.hostname.endswith(".in.gov") or u.hostname.endswith(".amazonaws.com")):
        raise ApiError(f"redirect to another host: {u.hostname}")
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "Mozilla/5.0 (compatible; public-records-research/1.0)"})
    try:
        with OPENER.open(req, timeout=60) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        raise ApiError(f"HTTP {e.code} from {u.hostname}") from None
    return json.loads(body) if accept == "application/json" else body
