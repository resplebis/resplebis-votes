#!/usr/bin/env python3
"""Make a state's district map for the site (run once per state, then commit the result).

    python pipeline/make_state_map.py MD
    python pipeline/make_state_map.py VA --separate
    python pipeline/make_state_map.py MI --separate --new-senate      (needs the shapely package, only here)

Reads the U.S. Census Bureau's shoreline-trimmed (500K cartographic) state legislative districts
from TIGERweb and writes site/assets/maps/<st>.json: SVG path strings keyed by district code,
already projected, so the page draws the map without any map library.

Without --separate the map has one layer: the House districts, which for Maryland sit inside the
Senate districts (42A, 42B and 42C make up District 42). With --separate (Virginia) the House and
Senate districts are drawn as two layers on the same projection, since they do not line up.
"proj" lets the page place longitude/latitude boxes (map views) on the drawing.

With --new-senate (Michigan) the Senate districts are drawn twice: "s" is the plan used from the
2026 election on, and "s_old" the plan before it, for votes taken under the old lines. The Census
Bureau has no shoreline-trimmed copy of the 2026 lines yet, so its full copy, which runs out into
the Great Lakes, is trimmed here to the shoreline of the 500K House districts.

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

FIPS = {"MD": "24", "VA": "51", "DE": "10", "DC": "11", "NJ": "34", "PA": "42", "NY": "36", "NC": "37", "SC": "45", "GA": "13", "FL": "12", "CT": "09", "RI": "44", "MA": "25", "ME": "23", "VT": "50", "NH": "33", "WV": "54", "OH": "39", "MI": "26", "KY": "21", "TN": "47", "IN": "18", "AL": "01"}
LAYER = "https://tigerweb.geo.census.gov/arcgis/rest/services/Generalized_ACS2024/Legislative/MapServer/{n}/query"
LOWER, UPPER = 9, 8   # 2024 State Legislative Districts - Lower / Upper, 500K
FULL_2026 = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer/{n}/query"
UPPER_2026 = 1        # 2026 State Legislative Districts - Upper, with the water inside them
ROOT = Path(__file__).resolve().parent.parent


OFFSET = 0.0012      # line simplification in degrees; a small place like D.C. needs less: --offset 0.0002


def features(n: int, fips: str, layer: str = LAYER, offset: float | None = None) -> list:
    q = urllib.parse.urlencode({"where": f"STATE='{fips}'", "outFields": "BASENAME", "outSR": 4326,
                                "maxAllowableOffset": OFFSET if offset is None else offset, "geometryPrecision": 5, "f": "geojson"})
    return json.loads(fetch(layer.format(n=n) + "?" + q))["features"]


def polys(g: dict) -> list:
    return g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]


def trimmed(feats: list, land: list) -> list:
    """Districts that run out into the lakes -> the same districts, cut at the shoreline of the land features."""
    from shapely.geometry import MultiPolygon, mapping, shape
    from shapely.ops import unary_union
    from shapely.validation import make_valid
    # Joined at full detail, then simplified as one shape: simplified one by one, the districts leave hairline gaps.
    shore = unary_union([make_valid(shape(f["geometry"])).buffer(0.00005) for f in land]).buffer(-0.00005).simplify(OFFSET)
    out = []
    for f in feats:
        g = make_valid(shape(f["geometry"])).intersection(shore)
        parts = [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 1e-6]          # no slivers
        out.append(f | {"geometry": json.loads(json.dumps(mapping(MultiPolygon(parts))))})
    return out


def main() -> int:
    global OFFSET
    st = sys.argv[1].upper()
    separate = "--separate" in sys.argv[2:]
    if "--offset" in sys.argv:
        OFFSET = float(sys.argv[sys.argv.index("--offset") + 1])
    layers = {"h": features(LOWER, FIPS[st])}
    if separate:
        layers["s"] = features(UPPER, FIPS[st])
        if "--new-senate" in sys.argv:
            layers["s_old"] = layers["s"]
            layers["s"] = trimmed(features(UPPER_2026, FIPS[st], FULL_2026), features(LOWER, FIPS[st], offset=0))
    elif not layers["h"]:
        layers["h"] = features(UPPER, FIPS[st])
    rings = [ring for feats in layers.values() for f in feats for poly in polys(f["geometry"]) for ring in poly]
    lat0 = sum(lat for r in rings for _, lat in r) / sum(len(r) for r in rings)
    k = math.cos(math.radians(lat0))
    xs = [lon * k for r in rings for lon, _ in r]
    ys = [-lat for r in rings for _, lat in r]
    minx, miny = min(xs), min(ys)
    W = 1000
    s = W / (max(xs) - minx)
    H = round((max(ys) - miny) * s)

    def draw(feats: list) -> dict:
        out = {}
        for f in feats:
            code = str(f["properties"]["BASENAME"]).lstrip("0")
            parts = []
            for poly in polys(f["geometry"]):
                for ring in poly:
                    pts = [(round((lon * k - minx) * s, 1), round((-lat - miny) * s, 1)) for lon, lat in ring]
                    pts = [pts[0]] + [p for a, p in zip(pts, pts[1:]) if p != a]
                    if len(pts) >= 4:
                        parts.append("M" + "L".join(f"{x:g},{y:g}" for x, y in pts) + "Z")
            out[code] = "".join(parts)
        return dict(sorted(out.items(), key=lambda kv: (int("".join(c for c in kv[0] if c.isdigit()) or 0), kv[0])))

    doc = {"w": W, "h": H, "source": "U.S. Census Bureau, 2024 state legislative districts (500K)",
           "proj": {"k": round(k, 6), "minx": round(minx, 6), "miny": round(miny, 6), "s": round(s, 4)}}
    if "s_old" in layers:
        doc["source"] = ("U.S. Census Bureau, 2024 state legislative districts (500K); 2026 Senate districts, trimmed to the same shoreline")
    if separate:
        doc["layers"] = {ch: draw(feats) for ch, feats in layers.items()}
    else:
        doc["d"] = draw(layers["h"])
    path = ROOT / "site" / "assets" / "maps" / f"{st.lower()}.json"
    write_json(path, doc)
    n = {ch: len(v) for ch, v in doc["layers"].items()} if separate else len(doc["d"])
    print(f"Wrote {path} ({n} districts, {path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
