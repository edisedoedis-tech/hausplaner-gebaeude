#!/usr/bin/env python3
"""Aktuelle Grundrisse für eine 50-km-Kachel: Katastermappe + basemap.at statt nur DLM-Bauwerke.

Aufruf:
  footprints.py dlm.geojsons.gz grundrisse.geojsons.gz [--workers 16]

Warum: Das DLM (Bauwerke) zeigt oft einen älteren Stand. Neubauten fehlen dort, sind aber in der
Katastermappe (BEV, Nutzung 41 „Gebäude“) oder spätestens in basemap.at (alle 2 Monate) eingezeichnet.
Der Laserscan (ALS, September 2025) erfasst sie meist schon – mit dem richtigen Grundriss lassen sich
dann auch für Neubauten Höhe und Dachform messen.

Regeln (gleich wie in der App, src/engines/gde/buildingTiles.js → currentOutlines):
  – Katastergebäude bleiben, wenn sich ein basemap-Gebäude mit ihnen deckt (≥ 60 % der größeren Fläche),
    keines sie berührt oder die berührenden basemap-Umrisse ganz in ihnen liegen (Gebäudeteile).
  – Liegt ein Katastergebäude ganz in einem basemap-Umriss (zusammengefasste Häuserzeile), bleibt es.
  – Überdeckt ein basemap-Gebäude ein Katastergebäude nur teilweise, ist dort neu gebaut worden: basemap gilt.
  – DLM-Gebäude liefern ihre Höhenwerte an den Grundriss, mit dem sie sich zu ≥ 50 % decken;
    DLM-Gebäude ohne Gegenstück (nichts überdeckt sie zu mehr als 10 %) bleiben mit eigenem Grundriss.
Fallen zu viele Kachelabrufe aus, wird die DLM-Eingabe unverändert übernommen.

Eingabe/Ausgabe: GeoJSONSeq (gzip, WGS84). Ausgabe-Eigenschaften: die DLM-Höhenfelder (falls zugeordnet)
und „src“ = kataster | basemap | dlm.
"""

import argparse
import gzip
import json
import math
import re
import shutil
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

Z = 16
KATASTER = "https://kataster.bev.gv.at/tiles/kataster/{z}/{x}/{y}.pbf"
BASEMAP = "https://mapsneu.wien.gv.at/basemapv/bmapv/3857/tile/{z}/{y}/{x}.pbf"
UA = {"User-Agent": "hausplaner-gebaeude (GitHub Actions; LoD1 Gebäudehöhen, CC BY 4.0)"}


def tile_of(lon, lat, z=Z):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    s = math.sin(math.radians(lat))
    y = int((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n)
    return x, y


def tile_to_lonlat(z, x, y, px, py, extent):
    n = 2 ** z
    lon = (x + px / extent) / n * 360 - 180
    t = math.pi * (1 - 2 * (y + py / extent) / n)
    return lon, math.degrees(math.atan(math.sinh(t)))


ERRORS = {}  # Fehlerarten je Dienst, für die Diagnose im Log


def fetch(url, tries=3):
    service = "kataster" if "kataster" in url else "basemap"
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
                if r.status == 204:
                    return b""
                data = r.read()
                if data[:2] == b"\x1f\x8b":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as err:
            if err.code in (404, 204):
                return b""
            key = f"{service} HTTP {err.code}"
            ERRORS[key] = ERRORS.get(key, 0) + 1
            time.sleep(2 * (i + 1))
        except Exception as err:
            key = f"{service} {type(err).__name__}"
            ERRORS[key] = ERRORS.get(key, 0) + 1
            time.sleep(2 * (i + 1))
    return None


def polygons_of(geom):
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return geom["coordinates"]
    return []


def decode(data, x, y, wanted, to_m, with_props=False):
    """Flächen einer Kachel → [(shapely-Polygon in EPSG:3035, am_rand)]."""
    import mapbox_vector_tile
    from shapely.geometry import Polygon, box
    from shapely.validation import make_valid

    out = []
    if not data:
        return out
    tile = mapbox_vector_tile.decode(data, default_options={"y_coord_down": True})
    for name, layer in tile.items():
        if not wanted(name, None):
            continue
        extent = layer.get("extent", 4096)
        frame = box(0, 0, extent, extent)
        edge = frame.exterior.buffer(extent / 1024)
        for f in layer.get("features", []):
            if not wanted(name, f.get("properties") or {}):
                continue
            for rings in polygons_of(f.get("geometry") or {"type": ""}):
                if not rings or len(rings[0]) < 3:
                    continue
                try:
                    p = make_valid(Polygon(rings[0], [r for r in rings[1:] if len(r) >= 3])).intersection(frame)
                except Exception:
                    continue
                for part in getattr(p, "geoms", [p]):
                    if part.geom_type != "Polygon" or part.area <= 0:
                        continue
                    at_edge = part.intersects(edge)
                    ll = [tile_to_lonlat(Z, x, y, px, py, extent) for px, py in part.exterior.coords]
                    xs, ys = to_m.transform([p[0] for p in ll], [p[1] for p in ll])
                    poly = Polygon(list(zip(xs, ys)))
                    if poly.is_valid and poly.area > 2:
                        out.append((poly, at_edge) if not with_props else (poly, at_edge, f.get("properties") or {}))
    return out


def stitch(pieces):
    """Am Kachelrand geschnittene Teile wieder zusammenfügen."""
    from shapely.ops import unary_union

    whole = [p for p, e in pieces if not e]
    cut = [p.buffer(0.05) for p, e in pieces if e]
    if cut:
        merged = unary_union(cut)
        whole += [g.buffer(-0.05) for g in getattr(merged, "geoms", [merged])]
    return [g for g in whole if g.geom_type == "Polygon" and g.area > 2]


def share(a, b, larger=False):
    inter = a.intersection(b).area
    ref = max(a.area, b.area) if larger else min(a.area, b.area)
    return inter / ref if ref else 0.0


def join_split(kat, parcels):
    """An Grundstücksgrenzen geteilte Katastergebäude verbinden (wie joinSplitBuildings in der App):
    Teile, die sich auf ≥ 1 m berühren und im selben Grundstück liegen oder von denen eines in einer
    Baufläche („.“-Nummer, z. B. das frühere Haus) liegt. Reihenhäuser auf eigenen Grundstücken bleiben getrennt."""
    from shapely.ops import unary_union
    from shapely.strtree import STRtree

    if len(kat) < 2 or not parcels:
        return kat
    ptree = STRtree([p for p, _ in parcels])

    def parcel_of(g):
        c = g.representative_point()
        hits = [parcels[i] for i in ptree.query(c) if parcels[i][0].contains(c)]
        return min(hits, key=lambda h: h[0].area)[1] if hits else None

    owner = [parcel_of(g) for g in kat]
    root = list(range(len(kat)))

    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    tree = STRtree(kat)
    for i, g in enumerate(kat):
        for j in tree.query(g.buffer(0.3)):
            j = int(j)
            if j <= i:
                continue
            a, b = owner[i], owner[j]
            baufl = lambda key: bool(key) and key.split("/", 1)[-1].startswith(".")  # noqa: E731
            related = (a and b and a == b) or baufl(a) or baufl(b)
            if related and g.boundary.intersection(kat[j].buffer(0.15)).length >= 1:
                root[find(i)] = find(j)
    groups = {}
    for i in range(len(kat)):
        groups.setdefault(find(i), []).append(kat[i])
    out = []
    for parts in groups.values():
        if len(parts) == 1:
            out.append(parts[0])
            continue
        u = unary_union([p.buffer(0.05) for p in parts]).buffer(-0.05)
        out += [g for g in getattr(u, "geoms", [u]) if g.geom_type == "Polygon" and g.area > 2]
    return out


def join_by_dlm(kat, dlm, inside=0.6, cover=0.85):
    """Teile verbinden, die laut DLM ein Gebäude sind (wie joinByReference in der App): Die Katastermappe teilt
    Gebäude auch an Grenzen verschiedener Grundstücke. Teile berühren sich auf ≥ 1 m, liegen je zu ≥ 60 % im selben
    DLM-Umriss und füllen ihn gemeinsam zu ≥ 85 % (sonst ist der DLM-Umriss veraltet). Reihenhäuser mit eigenem
    DLM-Umriss bleiben getrennt."""
    from shapely.ops import unary_union
    from shapely.strtree import STRtree

    if len(kat) < 2 or not dlm:
        return kat
    dtree = STRtree(dlm)
    owner = []
    for g in kat:
        best, best_s = None, inside
        for j in dtree.query(g):
            d = dlm[int(j)]
            if g.area > d.area * 1.1:
                continue
            s_ = g.intersection(d).area / g.area
            if s_ >= best_s:
                best, best_s = int(j), s_
        owner.append(best)
    members = {}
    for i, j in enumerate(owner):
        if j is not None:
            members.setdefault(j, []).append(i)
    root = list(range(len(kat)))

    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for j, idx in members.items():
        if len(idx) < 2:
            continue
        d = dlm[j]
        if sum(kat[i].intersection(d).area for i in idx) / d.area < cover:
            continue
        for a_ in range(len(idx)):
            for b_ in range(a_ + 1, len(idx)):
                i, k = idx[a_], idx[b_]
                if kat[i].boundary.intersection(kat[k].buffer(0.15)).length >= 1:
                    root[find(i)] = find(k)
    groups = {}
    for i in range(len(kat)):
        groups.setdefault(find(i), []).append(kat[i])
    out = []
    for parts in groups.values():
        if len(parts) == 1:
            out.append(parts[0])
            continue
        u = unary_union([p.buffer(0.05) for p in parts]).buffer(-0.05)
        out += [g for g in getattr(u, "geoms", [u]) if g.geom_type == "Polygon" and g.area > 2]
    return out


def current_outlines(kat, bm):
    from shapely.strtree import STRtree

    if not bm:
        return [(k, "kataster") for k in kat]
    tree = STRtree(bm)
    kept = []
    for k in kat:
        touching = [bm[i] for i in tree.query(k) if share(k, bm[i]) > 0.1]
        # bleibt auch, wenn es ganz in einem basemap-Umriss liegt: basemap fasst aneinandergebaute Häuser oft zusammen
        if not touching or any(share(k, b, True) >= 0.6 or (b.area > k.area and share(k, b) >= 0.8) for b in touching) or all(b.area < k.area and share(k, b) >= 0.8 for b in touching):
            kept.append(k)
    out = [(k, "kataster") for k in kept]
    if kept:
        kt = STRtree(kept)
        out += [(b, "basemap") for b in bm if not any(share(kept[i], b) > 0.1 for i in kt.query(b))]
    else:
        out += [(b, "basemap") for b in bm]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--workers", type=int, default=8)  # schonend: höchstens 4 Zellen holen gleichzeitig (lod1.yml)
    # Katastermappe aus dem BEV-Download (Stichtagsdaten, je Bundesland) statt aus den Kartenkacheln:
    # NFL-Flächen mit NS = 41 (Gebäude) und GST (Grundstücke, Felder KG/GNR) als GeoJSONSeq (WGS84). Ohne Kacheldienste.
    ap.add_argument("--dkm-nfl")
    ap.add_argument("--dkm-gst")
    a = ap.parse_args()

    from pyproj import Transformer
    from shapely.geometry import Polygon, mapping
    from shapely.ops import transform as shp_transform
    from shapely.strtree import STRtree

    to_m = Transformer.from_crs(4326, 3035, always_xy=True)
    to_wgs = Transformer.from_crs(3035, 4326, always_xy=True)

    # DLM-Gebäude lesen
    dlm, props_of = [], []
    tiles = set()
    with gzip.open(a.src, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            feat = json.loads(line)
            for rings in polygons_of(feat.get("geometry") or {"type": ""}):
                if len(rings[0]) < 4:
                    continue
                xs, ys = to_m.transform([p[0] for p in rings[0]], [p[1] for p in rings[0]])
                p = Polygon(list(zip(xs, ys)))
                if not p.is_valid:
                    p = p.buffer(0)
                if p.geom_type != "Polygon" or p.area <= 0:
                    continue
                dlm.append(p)
                props_of.append(feat.get("properties") or {})
                # Kacheln aller Eckpunkte plus die vier direkten Nachbarn (für Neubauten daneben); früher 3 × 3 je Gebäude
                for tx, ty in {tile_of(*pt) for pt in rings[0]}:
                    for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
                        tiles.add((tx + dx, ty + dy))
    print(f"DLM: {len(dlm)} Gebäude, {len(tiles)} Kacheln z{Z}", flush=True)

    if a.dkm_nfl:
        return from_download(a, dlm, props_of, to_m, to_wgs)
    is_kat = lambda name, props: name == "nfl" and (props is None or str(props.get("ns")) == "41")  # noqa: E731
    is_bm = lambda name, props: re.search(r"geb(ae|ä)ude", name, re.I) is not None  # noqa: E731

    started = time.time()
    failed = {"kataster": 0, "basemap": 0}

    def load(t):
        x, y = t
        k = fetch(KATASTER.format(z=Z, x=x, y=y))
        b = fetch(BASEMAP.format(z=Z, x=x, y=y))
        return t, k, b

    kat_pieces, bm_pieces, gst_pieces = [], [], []
    is_gst = lambda name, props: name == "gst"  # noqa: E731
    layer_names = set()
    i = -1
    with ThreadPoolExecutor(a.workers) as pool:
        for i, (t, k, b) in enumerate(pool.map(load, sorted(tiles))):
            if k is None:
                failed["kataster"] += 1
            if b is None:
                failed["basemap"] += 1
            if b and i < 50:
                import mapbox_vector_tile
                layer_names.update(mapbox_vector_tile.decode(b).keys())
            kat_pieces += decode(k, *t, is_kat, to_m)
            gst_pieces += [(p, f"{str(pr.get('kg', '')).strip()}/{str(pr.get('gnr', '')).strip()}") for p, _, pr in decode(k, *t, is_gst, to_m, True) if str(pr.get("gnr", "")).strip()]
            bm_pieces += decode(b, *t, is_bm, to_m)
            if i % 1000 == 0 or (i < 1000 and i % 100 == 0):
                print(f"  {i}/{len(tiles)} Kacheln, {time.time() - started:.0f} s, Ausfälle {failed}, Fehler {ERRORS}", flush=True)
            # früh aufgeben statt stundenlang auf Zeitüberschreitungen zu warten (Lauf 22.12.: 512 Kacheln in 100 min)
            if i >= 100 and failed["kataster"] > 0.5 * (i + 1):
                print(f"Katastermappe antwortet nicht ({failed['kataster']} von {i + 1} Kacheln, Fehler {ERRORS}) – DLM-Grundrisse", flush=True)
                pool.shutdown(wait=False, cancel_futures=True)
                break
    if failed["kataster"] > 0.5 * (i + 1) and i >= 100:
        shutil.copyfile(a.src, a.dst)
        return
    print(f"basemap-Ebenen (Auszug): {sorted(layer_names)[:40]}", flush=True)

    if failed["kataster"] > 0.2 * len(tiles):
        print("Zu viele Ausfälle der Katastermappe – DLM-Grundrisse unverändert", flush=True)
        shutil.copyfile(a.src, a.dst)
        return
    if failed["basemap"] > 0.2 * len(tiles):
        print("Zu viele Ausfälle bei basemap.at – nur Katastermappe", flush=True)
        bm_pieces = []

    finish(a, stitch(kat_pieces), gst_pieces, stitch(bm_pieces), dlm, props_of, to_wgs, started)


def read_seq(path, to_m):
    """GeoJSONSeq (gzip oder nicht) → [(Polygon in EPSG:3035, Eigenschaften)]."""
    from shapely.geometry import Polygon
    from shapely.validation import make_valid

    opener = gzip.open if path.endswith(".gz") else open
    out = []
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            feat = json.loads(line)
            for rings in polygons_of(feat.get("geometry") or {"type": ""}):
                if not rings or len(rings[0]) < 4:
                    continue
                conv = []
                for r in rings:
                    xs, ys = to_m.transform([p[0] for p in r], [p[1] for p in r])
                    conv.append(list(zip(xs, ys)))
                try:
                    g = make_valid(Polygon(conv[0], [r for r in conv[1:] if len(r) >= 4]))
                except Exception:
                    continue
                for part in getattr(g, "geoms", [g]):
                    if part.geom_type == "Polygon" and part.area > 2:
                        out.append((part, feat.get("properties") or {}))
    return out


def from_download(a, dlm, props_of, to_m, to_wgs):
    started = time.time()
    kat = [g for g, _ in read_seq(a.dkm_nfl, to_m)]
    gst = []
    if a.dkm_gst:
        for g, pr in read_seq(a.dkm_gst, to_m):
            kg = str(pr.get("KG", pr.get("kg", ""))).strip()
            gnr = str(pr.get("GNR", pr.get("gnr", ""))).strip()
            if gnr:
                gst.append((g, f"{kg}/{gnr}"))
    print(f"Katastermappe (Download): {len(kat)} Gebäudeflächen, {len(gst)} Grundstücke, {time.time() - started:.0f} s", flush=True)
    if not kat:
        print("Keine Gebäude im Download für diese Zelle – DLM-Grundrisse unverändert", flush=True)
        shutil.copyfile(a.src, a.dst)
        return
    finish(a, kat, gst, [], dlm, props_of, to_wgs, started)


def finish(a, kat, gst_pieces, bm, dlm, props_of, to_wgs, started):
    from shapely.geometry import mapping
    from shapely.ops import transform as shp_transform
    from shapely.strtree import STRtree

    n_before = len(kat)
    kat = join_split(kat, gst_pieces)
    print(f"Katastermappe: {n_before - len(kat)} geteilte Gebäude verbunden", flush=True)
    n_before = len(kat)
    try:
        kat = join_by_dlm(kat, dlm)
    except Exception as err:  # Absicherung: lieber ungeteilte Grundrisse als gar keine
        print(f"Verbinden laut DLM übersprungen: {err}", flush=True)
    print(f"Katastermappe: {n_before - len(kat)} weitere Teile laut DLM verbunden", flush=True)
    outlines = current_outlines(kat, bm)
    print(f"Katastermappe {len(kat)}, basemap {len(bm)} → aktuelle Grundrisse {len(outlines)}", flush=True)

    # DLM-Höhenwerte zuordnen; DLM-Gebäude ohne Gegenstück behalten
    geoms = [g for g, _ in outlines]
    tree = STRtree(geoms) if geoms else None
    best = {}
    extra = []
    for j, d in enumerate(dlm):
        hits = [int(i) for i in tree.query(d)] if tree is not None else []
        top, top_i = 0.0, None
        covered = False
        for i in hits:
            s = share(geoms[i], d, True)
            if s > top:
                top, top_i = s, i
            if share(geoms[i], d) > 0.1:
                covered = True
        if top_i is not None and top >= 0.5:
            if top > best.get(top_i, (0, None))[0]:
                best[top_i] = (top, j)
        elif not covered:
            extra.append(j)

    stats = {"kataster": 0, "basemap": 0, "dlm": 0, "mit_dlm_werten": 0}
    with gzip.open(a.dst, "wt", encoding="utf-8") as out:
        def write(geom, props):
            g = shp_transform(lambda xs, ys, zs=None: to_wgs.transform(xs, ys), geom)
            out.write(json.dumps({"type": "Feature", "properties": props, "geometry": mapping(g)}, separators=(",", ":")) + "\n")

        for i, (g, src) in enumerate(outlines):
            props = dict(props_of[best[i][1]]) if i in best else {}
            if i in best:
                stats["mit_dlm_werten"] += 1
            props["src"] = src
            stats[src] += 1
            write(g, props)
        for j in extra:
            write(dlm[j], {**props_of[j], "src": "dlm"})
            stats["dlm"] += 1
    print(f"Fertig: {stats}, {time.time() - started:.0f} s", flush=True)


if __name__ == "__main__":
    main()
