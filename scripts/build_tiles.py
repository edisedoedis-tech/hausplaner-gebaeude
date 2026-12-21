#!/usr/bin/env python3
"""Gebäude Österreich (BEV DLM-Bauwerke) in kleine Kacheln für den Hausplaner zerlegen.

Eingabe: GeoJSONSeq (eine Zeile je Gebäude, WGS84), erzeugt mit ogr2ogr aus dem GeoPackage des BEV.
Ausgabe: tiles/15/{x}/{y}.json und index.json.

Kachelformat (Version 1, nur DLM-Werte):
  {"v":1,"z":15,"x":..,"y":..,"e":8192,
   "b":[[hMax, hTraufe, hMedian, boden, [[x,y,x,y,...], [Loch], ...]], ...]}
  Koordinaten als ganze Zahlen im Kachelraster 0..e (Gebäude über den Rand: Werte außerhalb erlaubt).
  Höhen in Metern mit einer Nachkommastelle; fehlender Wert = null.
  Jedes Gebäude steht genau in einer Kachel (der seines Mittelpunkts).

Kachelformat (Version 2, LoD1 aus dem Laserscan, Modus --records):
  je Gebäude [hMax, hTraufe, hMedian, boden, Ringe, dach, richtung, q]
  dach: 0 Flach, 1 Sattel, 2 Walm, 3 Pult, null = unbekannt;
  richtung (Grad, 0 = Nord, 90 = Ost): Sattel-/Walmdach Firstrichtung 0–179, Pultdach Richtung zur hohen Seite 0–359;
  q: 1 = aus Laserscan berechnet, 0 = nur DLM-Werte.

Nur Python-Standardbibliothek. Zwei Durchgänge, damit der Speicher klein bleibt:
  1. Zeilen nach Zoom-10-Eimern in Dateien verteilen,
  2. je Eimer die Zoom-15-Kacheln bauen.
"""

import glob
import gzip
import json
import math
import os
import sys
from datetime import date

Z = 15
BUCKET_Z = 10
EXTENT = 8192
MIN_HEIGHT = 1.5  # niedrigere Bauwerke (Mauern, Rampen) weglassen

# Feldnamen laut Datenbeschreibung DLM_8000_BAUWERK (Groß-/Kleinschreibung egal)
FIELDS = {
    "max": "hoehe_objekt_max",
    "eaves": "hoehe_objekt_traufe",
    "median": "hoehe_objekt_median",
    "ground": "hoehe_boden_min",
}


def tile_xy(lon, lat, z):
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    r = math.radians(lat)
    y = (1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * n
    return x, y


def num(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or v < 0 or v > 4000:
        return None
    return round(v, 1)


def prop(props, key):
    want = FIELDS[key]
    for k, v in props.items():
        if k.lower() == want:
            return num(v)
    return None


def polygons(geometry):
    if not geometry:
        return []
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return geometry["coordinates"]
    return []


def split(src, work):
    """Durchgang 1: Gebäude als kompakte Zeilen in Zoom-10-Eimer schreiben."""
    os.makedirs(work, exist_ok=True)
    handles = {}
    count = skipped = 0
    with open(src, encoding="utf-8") as f:
        for line in f:
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            try:
                feature = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            props = feature.get("properties") or {}
            h = {k: prop(props, k) for k in FIELDS}
            if (h["max"] or 0) < MIN_HEIGHT and (h["median"] or 0) < MIN_HEIGHT:
                skipped += 1
                continue
            for rings in polygons(feature.get("geometry")):
                outer = rings[0] if rings else None
                if not outer or len(outer) < 4:
                    continue
                lon = sum(p[0] for p in outer[:-1]) / (len(outer) - 1)
                lat = sum(p[1] for p in outer[:-1]) / (len(outer) - 1)
                bx, by = tile_xy(lon, lat, BUCKET_Z)
                key = f"{int(bx)}_{int(by)}"
                fh = handles.get(key)
                if fh is None:
                    if len(handles) > 200:  # nicht zu viele offene Dateien
                        for other in handles.values():
                            other.close()
                        handles.clear()
                    fh = handles[key] = open(os.path.join(work, key + ".jsonl"), "a", encoding="utf-8")
                fh.write(json.dumps([h["max"], h["eaves"], h["median"], h["ground"], lon, lat, rings], separators=(",", ":")) + "\n")
                count += 1
    for fh in handles.values():
        fh.close()
    return count, skipped


def split_records(files, work):
    """Durchgang 1 für Ergebnisse aus lod1.py (bereits in WGS84, mit Dachform)."""
    os.makedirs(work, exist_ok=True)
    handles = {}
    count = 0
    for path in files:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                hmax, eaves, median, ground, lon, lat, rings = rec[:7]
                if (hmax or 0) < MIN_HEIGHT and (median or 0) < MIN_HEIGHT:
                    continue
                rings = [r + [r[0]] for r in rings]  # wie GeoJSON: Ring geschlossen
                bx, by = tile_xy(lon, lat, BUCKET_Z)
                key = f"{int(bx)}_{int(by)}"
                fh = handles.get(key)
                if fh is None:
                    if len(handles) > 200:
                        for other in handles.values():
                            other.close()
                        handles.clear()
                    fh = handles[key] = open(os.path.join(work, key + ".jsonl"), "a", encoding="utf-8")
                fh.write(json.dumps([hmax, eaves, median, ground, lon, lat, rings] + rec[7:], separators=(",", ":")) + "\n")
                count += 1
    for fh in handles.values():
        fh.close()
    return count


def quantize(rings, tx, ty):
    out = []
    for ring in rings:
        flat = []
        last = None
        for lon, lat in [(p[0], p[1]) for p in ring[:-1]]:
            x, y = tile_xy(lon, lat, Z)
            q = (round((x - tx) * EXTENT), round((y - ty) * EXTENT))
            if q == last:
                continue
            flat.extend(q)
            last = q
        if len(flat) >= 6:
            out.append(flat)
    return out


def build(work, out_dir, label, version=1):
    tiles = 0
    buildings = 0
    for name in sorted(os.listdir(work)):
        groups = {}
        with open(os.path.join(work, name), encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                hmax, eaves, median, ground, lon, lat, rings = rec[:7]
                x, y = tile_xy(lon, lat, Z)
                tx, ty = int(x), int(y)
                q = quantize(rings, tx, ty)
                if not q:
                    continue
                groups.setdefault((tx, ty), []).append([hmax, eaves, median, ground, q] + rec[7:])
        for (tx, ty), items in groups.items():
            folder = os.path.join(out_dir, "tiles", str(Z), str(tx))
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"{ty}.json"), "w", encoding="utf-8") as fh:
                json.dump({"v": version, "z": Z, "x": tx, "y": ty, "e": EXTENT, "b": items}, fh, separators=(",", ":"))
            tiles += 1
            buildings += len(items)
    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "v": version,
            "z": Z,
            "extent": EXTENT,
            "tiles": tiles,
            "buildings": buildings,
            "built": date.today().isoformat(),
            "source": label,
            "attribution": "Datenquelle: BEV – Digitales Landschaftsmodell Bauwerke, CC BY 4.0",
            "url": "tiles/{z}/{x}/{y}.json",
        }, fh, ensure_ascii=False, indent=1)
    return tiles, buildings


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--records":
        # build_tiles.py --records ausgabeordner "Quelle" ergebnis1.jsonl.gz ...
        out_dir, label = sys.argv[2], sys.argv[3]
        files = [f for pattern in sys.argv[4:] for f in glob.glob(pattern)]
        work = os.path.join(out_dir, "_work")
        print(f"Gebäude aus {len(files)} Dateien: {split_records(files, work)}")
        tiles, buildings = build(work, out_dir, label, version=2)
        for name in os.listdir(work):
            os.remove(os.path.join(work, name))
        os.rmdir(work)
        print(f"Kacheln: {tiles}, Gebäude: {buildings}")
        return
    if len(sys.argv) < 3:
        print("Aufruf: build_tiles.py eingabe.geojsons ausgabeordner [Quellenangabe]")
        sys.exit(2)
    src, out_dir = sys.argv[1], sys.argv[2]
    label = sys.argv[3] if len(sys.argv) > 3 else "BEV DLM Bauwerke"
    work = os.path.join(out_dir, "_work")
    count, skipped = split(src, work)
    print(f"Gebäude verteilt: {count}, übersprungen: {skipped}")
    tiles, buildings = build(work, out_dir, label)
    for name in os.listdir(work):
        os.remove(os.path.join(work, name))
    os.rmdir(work)
    print(f"Kacheln: {tiles}, Gebäude: {buildings}")


if __name__ == "__main__":
    main()
