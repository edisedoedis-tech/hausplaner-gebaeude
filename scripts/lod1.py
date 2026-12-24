#!/usr/bin/env python3
"""LoD1+ für eine 50-km-Kachel: je Gebäude Höhe und Dachform aus BEV-ALS (DOM − DGM, 1 m).

Aufruf:
  lod1.py gebaeude.geojsons.gz ergebnis.jsonl.gz --cell E4600000N2750000 --dsm URL --dtm URL
  lod1.py gebaeude.geojsons.gz ergebnis.jsonl.gz --cell ... --no-raster     (nur DLM-Werte, Ersatz)

Eingabe: GeoJSONSeq (gzip, WGS84 – der Treiber schreibt immer WGS84) mit den DLM-Höhenfeldern, Ausschnitt der Kachel (inkl. Randgebäude).
Ausgabe: je Gebäude eine Zeile
  [hmax, eaves, median, ground, lon, lat, rings_wgs84, roof, az, q]
  q = 1: aus dem Laserscan berechnet; q = 0: nur DLM-Werte (Raster fehlt oder zu wenig Pixel).
Nur Gebäude, deren Mittelpunkt in der Kachel liegt (keine Doppelten zwischen Kacheln).
"""

import argparse
import gzip
import json
import math
import os
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from lod1_core import analyse, polygon_mask  # noqa: E402

SMALL_AREA = 25.0  # m², Nebengebäude
SMALL_MAX_HEIGHT = 3.0  # m

BLOCK = 1000.0  # m, Lesefenster
CELL = 50000.0

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "6")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "5")
os.environ.setdefault("GDAL_HTTP_MULTIPLEX", "YES")
os.environ.setdefault("VSI_CACHE", "TRUE")
os.environ.setdefault("VSI_CACHE_SIZE", "268435456")


def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else round(f, 1)


def field(props, name):
    for k, v in props.items():
        if k.lower() == name:
            return num(v)
    return None


def read_buildings(path, cell, to_laea):
    e0, n0 = cell
    out = []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            feat = json.loads(line)
            geom = feat.get("geometry") or {}
            polys = [geom["coordinates"]] if geom.get("type") == "Polygon" else geom.get("coordinates", []) if geom.get("type") == "MultiPolygon" else []
            props = feat.get("properties") or {}
            dlm = (field(props, "hoehe_objekt_max"), field(props, "hoehe_objekt_traufe"), field(props, "hoehe_objekt_median"), field(props, "hoehe_boden_min"))
            for rings_wgs in polys:
                rings_wgs = [[(p[0], p[1]) for p in r[:-1]] for r in rings_wgs if len(r) >= 4]
                if not rings_wgs:
                    continue
                rings = []
                for r in rings_wgs:
                    xs, ys = to_laea.transform([p[0] for p in r], [p[1] for p in r])
                    rings.append(list(zip(xs, ys)))
                outer = np.asarray(rings[0])
                cx, cy = outer[:, 0].mean(), outer[:, 1].mean()
                if not (e0 <= cx < e0 + CELL and n0 <= cy < n0 + CELL):
                    continue
                out.append((cx, cy, rings, dlm, rings_wgs))
    return out


def open_raster(url, kind):
    import rasterio
    try:
        return rasterio.open("/vsicurl/" + url)
    except Exception as err:  # Bereichsabfragen nicht möglich: ganze Datei laden
        print(f"{kind}: direkt lesen nicht möglich ({err}), lade Datei …", flush=True)
        local = f"/tmp/{kind}.tif"
        subprocess.run(["curl", "-fL", "--retry", "5", "-o", local, url], check=True)
        return rasterio.open(local)


def read_block(ds, bounds):
    from rasterio.windows import from_bounds
    win = from_bounds(*bounds, transform=ds.transform).round_offsets().round_lengths()
    arr = ds.read(1, window=win, boundless=True, fill_value=np.nan, masked=True).astype("float32").filled(np.nan)
    if ds.nodata is not None:
        arr[arr == ds.nodata] = np.nan
    t = ds.window_transform(win)
    return arr, t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--cell", required=True)  # E4600000N2750000
    ap.add_argument("--dsm")
    ap.add_argument("--dtm")
    ap.add_argument("--no-raster", action="store_true")
    a = ap.parse_args()
    e0 = float(a.cell.split("N")[0][1:])
    n0 = float(a.cell.split("N")[1])
    from pyproj import Transformer
    to_wgs = Transformer.from_crs(3035, 4326, always_xy=True)
    to_laea = Transformer.from_crs(4326, 3035, always_xy=True)
    buildings = read_buildings(a.src, (e0, n0), to_laea)
    print(f"Kachel {a.cell}: {len(buildings)} Gebäude", flush=True)
    dsm = dtm = None
    if not a.no_raster and a.dsm and a.dtm:
        try:
            dsm, dtm = open_raster(a.dsm, "dsm"), open_raster(a.dtm, "dtm")
        except Exception as err:
            print(f"Raster nicht verfügbar: {err} – nur DLM-Werte", flush=True)
    blocks = {}
    for b in buildings:
        blocks.setdefault((int((b[0] - e0) // BLOCK), int((b[1] - n0) // BLOCK)), []).append(b)
    stats = {"lod": 0, "dlm": 0, "fehler": 0}
    started = time.time()
    bi = 0
    with gzip.open(a.dst, "wt", encoding="utf-8") as out:
        for bi, (key, items) in enumerate(sorted(blocks.items())):
            arr_dsm = arr_dtm = None
            if dsm is not None:
                xs_all = [p[0] for it in items for p in it[2][0]]
                ys_all = [p[1] for it in items for p in it[2][0]]
                bounds = (min(xs_all) - 3, min(ys_all) - 3, max(xs_all) + 3, max(ys_all) + 3)
                try:
                    arr_dsm, t = read_block(dsm, bounds)
                    arr_dtm, t2 = read_block(dtm, bounds)
                    if arr_dsm.shape != arr_dtm.shape or t != t2:
                        arr_dsm = arr_dtm = None
                except Exception as err:
                    print(f"Block {key}: {err}", flush=True)
                    arr_dsm = arr_dtm = None
                    stats["fehler"] += 1
            for cx, cy, rings, dlm, rings_src in items:
                res = None
                ground = dlm[3]
                if arr_dsm is not None:
                    outer = np.asarray(rings[0])
                    # Pixelbereich des Grundrisses
                    c0, r0 = ~t * (outer[:, 0].min(), outer[:, 1].max())
                    c1, r1 = ~t * (outer[:, 0].max(), outer[:, 1].min())
                    c0, r0 = max(0, int(math.floor(c0))), max(0, int(math.floor(r0)))
                    c1, r1 = min(arr_dsm.shape[1], int(math.ceil(c1)) + 1), min(arr_dsm.shape[0], int(math.ceil(r1)) + 1)
                    if c1 > c0 and r1 > r0:
                        cols, rows = np.meshgrid(np.arange(c0, c1) + 0.5, np.arange(r0, r1) + 0.5)
                        xs = t.c + cols * t.a + rows * t.b
                        ys = t.f + cols * t.d + rows * t.e
                        m = polygon_mask(xs, ys, rings)
                        if m.sum() >= 4:
                            sub_dsm = arr_dsm[r0:r1, c0:c1][m]
                            sub_dtm = arr_dtm[r0:r1, c0:c1][m]
                            if np.isfinite(sub_dtm).sum() >= 2:
                                g = float(np.nanmin(sub_dtm))
                                res = analyse(sub_dsm - g, xs[m], ys[m], rings)
                                if res:
                                    ground = round(g, 1)
                lon, lat = to_wgs.transform(cx, cy)
                rings_wgs = [[[round(x, 7), round(y, 7)] for x, y in r] for r in rings_src]
                if res and not res.get("low"):
                    # Gartenhütten (unter 25 m²) höchstens 3 m: höhere Werte kommen meist von Bäumen über der Hütte
                    o = np.asarray(rings[0])
                    area = 0.5 * abs(float(np.dot(o[:, 0], np.roll(o[:, 1], 1)) - np.dot(o[:, 1], np.roll(o[:, 0], 1))))
                    if area < SMALL_AREA and res["hmax"] > SMALL_MAX_HEIGHT:
                        res = {**res, "hmax": SMALL_MAX_HEIGHT, "eaves": min(res["eaves"], SMALL_MAX_HEIGHT if res["roof"] == 0 else SMALL_MAX_HEIGHT - 1.0)}
                        stats["klein"] = stats.get("klein", 0) + 1
                    rec = [res["hmax"], res["eaves"], dlm[2], ground, lon, lat, rings_wgs, res["roof"], res["az"], 1]
                    stats["lod"] += 1
                else:
                    rec = [dlm[0], dlm[1], dlm[2], dlm[3], lon, lat, rings_wgs, None, None, 0]
                    stats["dlm"] += 1
                out.write(json.dumps(rec, separators=(",", ":")) + "\n")
        if bi % 200 == 0:
            print(f"  Block {bi}/{len(blocks)}, {time.time() - started:.0f} s, {stats}", flush=True)
    print(f"Fertig {a.cell}: {stats}", flush=True)


if __name__ == "__main__":
    main()
