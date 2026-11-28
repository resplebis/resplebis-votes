#!/usr/bin/env python3
"""Make a state's district map for the site (run once per state, then commit the result).

    python pipeline/make_state_map.py MD

Reads the U.S. Census Bureau's shoreline-trimmed (500K cartographic) state legislative districts
from TIGERweb and writes site/assets/maps/<st>.json: SVG path strings keyed by district code,
already projected, so the page draws the map without any map library.

For Maryland the districts are the 2022 plan, the same lines as the Maryland Department of
Planning's official file; Planning's file includes the Chesapeake Bay inside the districts,
which is why the drawing uses the Census version. Address lookups use the official lines.
"""
from __future__ import annotations

import json
import math
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import fetch, write_json  # noqa: E402

FIPS = {"MD": "24", "VA": "51", "DE": "10"}
LAYER = "https://tigerweb.geo.census.gov/arcgis/rest/services/Generalized_ACS2024/Legislative/MapServer/{n}/query"
LOWER, UPPER = 9, 8   # 2024 State Legislative Districts - Lower / Upper, 500K
ROOT = Path(__file__).resolve().parent.parent


def features(n: int, fips: str) -> list:
    q = urllib.parse.urlencode({"where": f"STATE='{fips}'", "outFields": "BASENAME", "outSR": 4326,
                                "maxAllowableOffset": 0.0012, "geometryPrecision": 4, "f": "geojson"})
    return json.loads(fetch(LAYER.format(n=n) + "?" + q))["features"]


def main() -> int:
    st = sys.argv[1].upper()
    feats = features(LOWER, FIPS[st])
    if not feats:
        feats = features(UPPER, FIPS[st])
    rings = []
    for f in feats:
        g = f["geometry"]
        for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]):
            rings.extend(poly)
    lat0 = sum(lat for r in rings for _, lat in r) / sum(len(r) for r in rings)
    k = math.cos(math.radians(lat0))
    xs = [lon * k for r in rings for lon, _ in r]
    ys = [-lat for r in rings for _, lat in r]
    minx, miny = min(xs), min(ys)
    W = 1000
    s = W / (max(xs) - minx)
    H = round((max(ys) - miny) * s)
    out = {}
    for f in feats:
        code = str(f["properties"]["BASENAME"]).lstrip("0")
        g = f["geometry"]
        parts = []
        for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]):
            for ring in poly:
                pts = [(round((lon * k - minx) * s, 1), round((-lat - miny) * s, 1)) for lon, lat in ring]
                pts = [pts[0]] + [p for a, p in zip(pts, pts[1:]) if p != a]
                if len(pts) >= 4:
                    parts.append("M" + "L".join(f"{x:g},{y:g}" for x, y in pts) + "Z")
        out[code] = "".join(parts)
    path = ROOT / "site" / "assets" / "maps" / f"{st.lower()}.json"
    write_json(path, {"w": W, "h": H, "source": "U.S. Census Bureau, 2024 state legislative districts (500K)",
                      "d": dict(sorted(out.items(), key=lambda kv: (int("".join(c for c in kv[0] if c.isdigit())), kv[0])))})
    print(f"Wrote {path} ({len(out)} districts, {path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
