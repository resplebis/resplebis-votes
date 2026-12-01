#!/usr/bin/env python3
"""Make the U.S. House district maps for the Congress page (run once per Congress, then commit).

    pip install shapely                     # only this script needs it
    python pipeline/make_cd_map.py 119
    python pipeline/make_cd_map.py 120

Writes, for that Congress:
  site/assets/maps/cd<N>.json           the whole country, light enough for the first view
  site/assets/maps/cd<N>/<ST>.json      one file per state with sharper lines, loaded on zoom

The shapes are projected the same way as site/assets/us-states.json (d3.geoAlbersUsa, scale 1300,
translate [487.5, 305], with the Alaska and Hawaii insets), so the districts line up with the state
map and the page needs no map library. District keys look like "TX-37"; at-large seats are "AK-0".

Sources (U.S. Census Bureau TIGERweb):
  119th Congress: the 500K cartographic layer, already trimmed to the shoreline.
  120th Congress: the full-detail layer (the 500K version is not out yet). Full-detail districts
                  run out over coastal water and the Great Lakes, so each one is trimmed to the
                  Census Bureau's 500K shoreline outline of its state.
D.C.'s and Puerto Rico's delegate districts are left out: they have no floor vote.
"""
from __future__ import annotations

import json
import math
import sys
import urllib.parse
from pathlib import Path

from shapely.geometry import Polygon, shape
from shapely.ops import polylabel

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import fetch, write_json  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TIGER = "https://tigerweb.geo.census.gov/arcgis/rest/services/"
LAYERS = {
    119: TIGER + "Generalized_ACS2025/Legislative/MapServer/5/query",   # 119th CDs, 500K
    120: TIGER + "TIGERweb/Legislative/MapServer/0/query",              # 120th CDs, full detail
}
STATES_500K = TIGER + "Generalized_ACS2025/State_County/MapServer/7/query"
FIPS = {"01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE",
        "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS",
        "21": "KY", "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS",
        "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY",
        "37": "NC", "38": "ND", "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC",
        "46": "SD", "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA", "54": "WV",
        "55": "WI", "56": "WY"}
COARSE, FINE = 0.01, 0.0004     # line simplification in degrees: whole-country file, state files
AT_LARGE = 0.003                # state files for states with a single at-large seat
Q_COARSE, Q_FINE = 0.1, 0.01    # coordinate precision in map units (the map is 975 wide)


# ---------------------------------------------------------------- projection (d3.geoAlbersUsa)

def conic(par0: float, par1: float, rot: float, center: tuple, scale: float, tx: float, ty: float):
    """d3.geoConicEqualArea().parallels([par0, par1]).rotate([rot, 0]).center(center).scale().translate()."""
    r = math.radians
    sy0 = math.sin(r(par0))
    n = (sy0 + math.sin(r(par1))) / 2
    c = 1 + sy0 * (2 * n - sy0)
    r0 = math.sqrt(c) / n

    def raw(lam: float, phi: float):
        rho = math.sqrt(c - 2 * n * math.sin(phi)) / n
        return rho * math.sin(lam * n), r0 - rho * math.cos(lam * n)
    cx, cy = raw(r(center[0]), r(center[1]))

    def proj(lon: float, lat: float):
        lam = (r(lon + rot) + math.pi) % (2 * math.pi) - math.pi
        x, y = raw(lam, r(lat))
        return tx + scale * (x - cx), ty - scale * (y - cy)
    return proj


K, X, Y = 1300, 487.5, 305
LOWER48 = conic(29.5, 45.5, 96, (-0.6, 38.7), K, X, Y)
ALASKA = conic(55, 65, 154, (-2, 58.5), K * 0.35, X - 0.307 * K, Y + 0.201 * K)
HAWAII = conic(8, 18, 157, (-3, 19.9), K, X - 0.205 * K, Y + 0.212 * K)
HAWAII_BOX = (X - 0.214 * K, Y + 0.166 * K, X - 0.115 * K, Y + 0.234 * K)   # d3 clips the inset here


def polygons(geom) -> list:
    """The polygons in a shape; trimming to the shoreline can also leave stray lines and points."""
    if isinstance(geom, Polygon):
        return [] if geom.is_empty else [geom]
    return [p for g in getattr(geom, "geoms", []) for p in polygons(g)]


def project(geom, st: str):
    """Shapely (Multi)Polygon in lon/lat -> list of projected Polygons."""
    proj = ALASKA if st == "AK" else HAWAII if st == "HI" else LOWER48
    out = []
    for poly in polygons(geom):
        ext = [proj(*p[:2]) for p in poly.exterior.coords]
        if st == "HI" and not all(HAWAII_BOX[0] <= x <= HAWAII_BOX[2] and HAWAII_BOX[1] <= y <= HAWAII_BOX[3] for x, y in ext):
            continue   # the Northwestern Hawaiian Islands fall outside the inset, as on the state map
        holes = [[proj(*p[:2]) for p in ring.coords] for ring in poly.interiors]
        out.append(Polygon(ext, holes))
    return out


# ---------------------------------------------------------------- SVG paths

def num(v: int, q: float) -> str:
    s = f"{v * q:.{max(0, -int(math.floor(math.log10(q))))}f}".rstrip("0").rstrip(".")
    s = s.replace("0.", ".", 1) if s.startswith("0.") else s.replace("-0.", "-.", 1)
    return s or "0"


def ring_path(coords, q: float) -> str:
    pts = []
    for x, y in coords:
        p = (round(x / q), round(y / q))
        if not pts or p != pts[-1]:
            pts.append(p)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < 3:
        return ""
    out = "M" + num(pts[0][0], q) + "," + num(pts[0][1], q) + "l"
    prev = pts[0]
    for i, p in enumerate(pts[1:]):
        dx, dy = num(p[0] - prev[0], q), num(p[1] - prev[1], q)
        sep = "" if i == 0 or dx.startswith("-") else " "
        out += sep + dx + ("" if dy.startswith("-") else ",") + dy
        prev = p
    return out + "z"


def svg_path(polys: list, q: float) -> str:
    parts = []
    for poly in polys:
        if poly.area < q * q * 4:          # specks smaller than the precision
            continue
        parts.append(ring_path(poly.exterior.coords, q))
        parts += [ring_path(r.coords, q) for r in poly.interiors]
    return "".join(p for p in parts if p)


# ---------------------------------------------------------------- Census queries

def query(url: str, where: str, offset: float, fields: str = "GEOID") -> list:
    q = urllib.parse.urlencode({"where": where, "outFields": fields, "outSR": 4326, "returnGeometry": "true",
                                "maxAllowableOffset": offset, "geometryPrecision": 5, "f": "geojson"})
    return json.loads(fetch(url + "?" + q, timeout=180))["features"]


def districts(congress: int, fips: str, offset: float, land) -> dict:
    out = {}
    for f in query(LAYERS[congress], f"STATE='{fips}'", offset):
        geoid = f["properties"]["GEOID"]
        if not geoid[2:].isdigit() or geoid[2:] == "98":   # "ZZ" = water with no district; 98 = delegate
            continue
        d = int(geoid[2:])
        g = shape(f["geometry"]).buffer(0)
        if land is not None:
            g = g.intersection(land)
        out[f"{FIPS[fips]}-{d}"] = g
    return out


def land_outline(fips: str, offset: float):
    feats = query(STATES_500K, f"STATE='{fips}'", offset, "STATE")
    return shape(feats[0]["geometry"]).buffer(0)


def label_point(polys: list) -> list:
    big = max(polys, key=lambda p: p.area)
    pt = polylabel(big, tolerance=max(0.02, math.sqrt(big.area) / 50))
    return [round(pt.x, 2), round(pt.y, 2)]


def main() -> int:
    if len(sys.argv) < 2 or not sys.argv[1].isdigit() or int(sys.argv[1]) not in LAYERS:
        print(__doc__)
        return 2
    congress = int(sys.argv[1])
    only = {s.upper() for s in sys.argv[2:]}
    trim = congress != 119
    folder = ROOT / "site" / "assets" / "maps" / f"cd{congress}"
    whole = {"congress": congress, "w": 975, "h": 610,
             "source": f"U.S. Census Bureau, {congress}th Congressional Districts"
                       + (" (500K)" if not trim else ", trimmed to the 500K shoreline"),
             "d": {}, "lab": {}, "box": {}}
    for fips, st in FIPS.items():
        if only and st not in only:
            continue
        fine = districts(congress, fips, FINE, land_outline(fips, FINE) if trim else None)
        if len(fine) == 1:     # an at-large state needs no sharper lines than the state map
            fine = districts(congress, fips, AT_LARGE, land_outline(fips, AT_LARGE) if trim else None)
        coarse = districts(congress, fips, COARSE, land_outline(fips, COARSE) if trim else None)
        detail = {}
        xs, ys = [], []
        for key in sorted(fine, key=lambda k: int(k.split("-")[1])):
            polys = project(fine[key], st)
            detail[key] = svg_path(polys, Q_FINE)
            whole["lab"][key] = label_point(polys)
            whole["d"][key] = svg_path(project(coarse.get(key, fine[key]), st), Q_COARSE)
            for p in polys:
                x0, y0, x1, y1 = p.bounds
                xs += [x0, x1]
                ys += [y0, y1]
        whole["box"][st] = [round(min(xs), 1), round(min(ys), 1), round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)]
        write_json(folder / f"{st}.json", {"congress": congress, "st": st, "d": detail})
        print(f"{st}: {len(detail)} districts, {(folder / f'{st}.json').stat().st_size // 1024} KB", flush=True)
    if only:   # partial run (testing): merge into the existing whole-country file
        path = ROOT / "site" / "assets" / "maps" / f"cd{congress}.json"
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for k in ("d", "lab", "box"):
            whole[k] = {**old.get(k, {}), **whole[k]}
    path = ROOT / "site" / "assets" / "maps" / f"cd{congress}.json"
    write_json(path, whole)
    print(f"Wrote {path} ({len(whole['d'])} districts, {path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
