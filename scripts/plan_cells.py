#!/usr/bin/env python3
"""50-km-Kacheln des BEV-Laserscans (ALS DOM/DGM 1 m, EPSG:3035) finden: je Kachel die neueste Ausgabe,
bevorzugt mit Oberflächen- und Geländemodell vom selben Stichtag. Ausgabe: JSON-Liste für die Matrix.

Aufruf: plan_cells.py ["lat,lon; lat,lon"]   (mit Punkten: nur die Kacheln, die sie enthalten – zum Testen)
"""
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://data.bev.gv.at/download/ALS"
DATES = ["20260915", "20250915", "20240915", "20230915", "20220915", "20210915", "20200401", "20190915"]
E_RANGE = range(4250000, 4900000, 50000)
N_RANGE = range(2550000, 2900000, 50000)


def exists(url):
    for _ in range(3):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status == 200
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
        except Exception:
            pass
    return False


def urls(kind, date, n, e):
    name = f"CRS3035RES50000mN{n}E{e}.tif"
    return [f"{BASE}/{kind}/{date}/ALS_{kind}_{name}", f"{BASE}/{kind}/{date}/{name}"]


def find(kind, date, n, e):
    for u in urls(kind, date, n, e):
        if exists(u):
            return u
    return None


def cell_info(ne):
    n, e = ne
    found = {"DSM": {}, "DTM": {}}
    for date in DATES:
        for kind in ("DSM", "DTM"):
            u = find(kind, date, n, e)
            if u:
                found[kind][date] = u
        common = set(found["DSM"]) & set(found["DTM"])
        if common:
            d = max(common)
            return {"cell": f"E{e}N{n}", "dsm": found["DSM"][d], "dtm": found["DTM"][d], "date": d}
    if found["DSM"] and found["DTM"]:
        return {"cell": f"E{e}N{n}", "dsm": found["DSM"][max(found["DSM"])], "dtm": found["DTM"][max(found["DTM"])], "date": "gemischt"}
    return None


def main():
    cells = [(n, e) for n in N_RANGE for e in E_RANGE]
    if len(sys.argv) > 1 and sys.argv[1].strip():
        from pyproj import Transformer
        # ein oder mehrere Punkte „Breite,Länge; Breite,Länge“
        tr = Transformer.from_crs(4326, 3035, always_xy=True)
        cells = []
        for point in sys.argv[1].split(";"):
            if not point.strip():
                continue
            lat, lon = [float(v) for v in point.split(",")]
            e, n = tr.transform(lon, lat)
            cell = (int(n // 50000 * 50000), int(e // 50000 * 50000))
            if cell not in cells:
                cells.append(cell)
    with ThreadPoolExecutor(12) as pool:
        result = [c for c in pool.map(cell_info, cells) if c]
    print(json.dumps(result), file=sys.stderr)
    print(f"cells={json.dumps(result, separators=(',', ':'))}")
    print(f"count={len(result)}")


if __name__ == "__main__":
    main()
