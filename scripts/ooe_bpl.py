"""Bebauungspläne weiterer OÖ-Städte (Open Data) laden: Steyr (data.gv.at, Shapefile) und Leonding (ArcGIS Online).

Schreibt Rohdaten (GeoJSON, WGS84) und Aufbau (schema.txt) nach data/<stadt>/ und, sobald die Felder bekannt sind,
die kompakte Fassung bpl.json für die App (gleiches Format wie data/linz/bpl.json).
Aufruf: python3 scripts/ooe_bpl.py [steyr|leonding ...]
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "hausplaner-gebaeude (github actions)"}
LEONDING_APP = "bdcd9589a8a14e8ea16948f4a67f606a"


def get(url, binary=False):
    url = urllib.parse.quote(url, safe=":/?&=%#+,;@")  # Umlaute in Dienstnamen (z. B. „Grundstücke“)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=180) as r:
        data = r.read()
    return data if binary else data.decode("utf-8", "replace")


def get_json(url):
    return json.loads(get(url))


def urls_in(obj):
    if isinstance(obj, dict):
        return [u for v in obj.values() for u in urls_in(v)]
    if isinstance(obj, list):
        return [u for v in obj for u in urls_in(v)]
    return [obj] if isinstance(obj, str) and obj.startswith("http") else []


# Shapefiles der Städte sind oft Windows-1252 ohne .cpg: so lesen, dass Umlaute stimmen
ENV = {**os.environ, "SHAPE_ENCODING": os.environ.get("SHAPE_ENCODING", "CP1252")}


def ogr_schema(path):
    run = lambda args: subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", env=ENV).stdout  # noqa: E731
    return run(["ogrinfo", "-so", "-al", path]), run(["ogrinfo", "-al", "-geom=NO", "-where", "FID < 12", path])


# ---------------------------------------------------------------- Steyr (data.gv.at)
def steyr():
    out = "data/steyr"
    work = "/tmp/steyr_bpl"
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    links = []
    # Übersicht der rechtswirksamen Pläne (PDF der Stadt) zum Nachlesen mitnehmen
    try:
        with open(os.path.join(out, "uebersicht.pdf"), "wb") as f:
            f.write(get("https://ftp.steyr.at/magsteyr/bebauungsplan/Uebersicht_rechtswirksame_Bebauungsplaene.pdf", binary=True))
        print("Übersicht-PDF gespeichert")
    except Exception as e:  # noqa: BLE001
        print("  – Übersicht-PDF:", e)
    ds = "bebauungsplan-plandokumentsgrenzen-steyr-1"
    for url in [
        f"https://www.data.gv.at/api/hub/search/datasets/{ds}",
        f"https://data.europa.eu/api/hub/search/datasets/{ds}",
        f"https://www.data.gv.at/katalog/api/3/action/package_show?id={ds}",
        "https://www.data.gv.at/api/hub/search/search?q=Plandokumentsgrenzen&filter=dataset&limit=20",
    ]:
        try:
            j = get_json(url)
        except Exception as e:  # noqa: BLE001
            print("  –", url, e)
            continue
        allu = sorted(set(urls_in(j)))
        print(url, "→", len(allu), "Adressen")
        for u in allu[:60]:
            print("   ", u)
        found = [u for u in allu if re.search(r"\.(zip|shp|geojson|gpkg)(\?|$)|download|/files/|/hub/store/data/", u, re.I)
                 and not re.search(r"creativecommons|europa\.eu/(data|88u)|/licen", u, re.I)]
        links += found
        if found:
            break
    if not links:
        sys.exit("Steyr: keine Download-Adresse gefunden")
    for u in sorted(set(links)):
        fn = os.path.join(work, re.sub(r"[^A-Za-z0-9._-]", "_", u.split("?")[0].rsplit("/", 1)[-1]))
        print("lade", u)
        data = get(u, binary=True)
        if data[:2] == b"PK" and not fn.lower().endswith(".zip"):
            fn += ".zip"  # Datenspeicher von data.gv.at liefert die ZIP-Datei ohne Endung
        with open(fn, "wb") as f:
            f.write(data)
        if fn.lower().endswith(".zip"):
            subprocess.run(["unzip", "-o", "-q", fn, "-d", work], check=False)
    srcs = [os.path.join(dp, f) for dp, _, fs in os.walk(work) for f in fs if f.lower().endswith((".shp", ".geojson"))]
    if not srcs:
        sys.exit("Steyr: keine Geodaten im Download")
    src = max(srcs, key=os.path.getsize)
    info, sample = ogr_schema(src)
    with open(os.path.join(out, "schema.txt"), "w") as f:
        f.write("Quelle: " + "\n        ".join(sorted(set(links))) + "\n\n" + info + "\n\nBeispiele:\n" + sample[:30000])
    print(info)
    print(sample[:10000])
    raw = os.path.join(out, "roh.geojson")
    if os.path.exists(raw):
        os.remove(raw)
    subprocess.run(["ogr2ogr", "-f", "GeoJSON", "-t_srs", "EPSG:4326", "-lco", "COORDINATE_PRECISION=7", "-lco", "RFC7946=YES", raw, src], check=True, env=ENV)
    print("geschrieben:", raw, os.path.getsize(raw) // 1024, "kB")
    compact_steyr(out)


STEYR_OVERVIEW = "https://ftp.steyr.at/magsteyr/bebauungsplan/Uebersicht_rechtswirksame_Bebauungsplaene.pdf"


def compact_steyr(out):
    """Plannummer (BPLNR), Titel, rechtswirksam ab (REWIDAT); Einzel-PDFs gibt es nicht offen → Übersichtsplan der Stadt"""
    g = json.load(open(os.path.join(out, "roh.geojson")))
    plans = []
    for f in g["features"]:
        p = f.get("properties") or {}
        n = str(p.get("BPLNR") or "").strip()
        if not n:
            continue
        title = re.sub(r"\s+", " ", re.sub(r"^BPL\.?\s*", "", p.get("TITEL") or "")).strip().title()
        title = re.sub(r"\b(?:i{1,3}|iv|vi{0,3}|ix|xi{0,3})\b", lambda m: m.group(0).upper(), title, flags=re.I)  # römische Zahlen
        d = p.get("REWIDAT") or None
        for poly in rings_of(f.get("geometry")):
            plans.append({"n": n, "t": title, "d": d if d and d > "1900" else None, "k": "aenderung" if "." in n else "stamm",
                          "r": [[[round(x, 6), round(y, 6)] for x, y in ring] for ring in poly]})
    data = {"source": "Stadt Steyr – Bebauungsplan, Plandokumentsgrenzen (Open Data, CC BY 4.0)",
            "date": time.strftime("%Y-%m-%d"), "viewer": STEYR_OVERVIEW, "plans": plans}
    with open(os.path.join(out, "bpl.json"), "w") as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    print("geschrieben:", os.path.join(out, "bpl.json"), len(plans), "Flächen")


# ---------------------------------------------------------------- Leonding (ArcGIS Online)
def arcgis_item(item):
    return get_json(f"https://www.arcgis.com/sharing/rest/content/items/{item}/data?f=json")


def leonding():
    out = "data/leonding"
    os.makedirs(out, exist_ok=True)
    app = arcgis_item(LEONDING_APP)
    webmap = (app.get("map") or {}).get("itemId") or app.get("values", {}).get("webmap")
    print("Web-App → Karte:", webmap)
    wm = arcgis_item(webmap)
    with open(os.path.join(out, "webmap.json"), "w") as f:  # Popups (Links zu Plänen) zum Nachlesen
        json.dump(wm, f, ensure_ascii=False, indent=1)
    log = [f"Web-App {LEONDING_APP}, Karte {webmap}"]
    layers = []

    def walk(lst):
        for lyr in lst or []:
            if lyr.get("url"):
                layers.append((lyr.get("title") or lyr.get("id"), lyr["url"], lyr.get("layerType")))
            walk(lyr.get("layers"))

    walk(wm.get("operationalLayers"))
    for title, url, typ in layers:
        log.append(f"- {title} | {typ} | {url}")
    print("\n".join(log))
    saved = []
    for title, url, _ in layers:
        # MapServer/FeatureServer ohne Ebene: alle Ebenen abfragen
        targets = [url] if re.search(r"/(Feature|Map)Server/\d+$", url) else []
        if not targets:
            try:
                meta = get_json(url.rstrip("/") + "?f=json")
                targets = [f"{url.rstrip('/')}/{l['id']}" for l in meta.get("layers", []) if l.get("type", "Feature Layer") == "Feature Layer"]
            except Exception as e:  # noqa: BLE001
                log.append(f"  {url}: {e}")
                continue
        for t in targets:
            try:
                meta = get_json(t + "?f=json")
            except Exception as e:  # noqa: BLE001
                log.append(f"  {t}: {e}")
                continue
            fields = ", ".join(f"{f['name']}:{f['type'].replace('esriFieldType', '')}" for f in meta.get("fields", []) or [])
            log.append(f"  Ebene {t} „{meta.get('name')}“ ({meta.get('geometryType')}) Felder: {fields}")
            if meta.get("geometryType") != "esriGeometryPolygon" or "/Grundst" in t:
                continue  # Grundstücke der Stadt brauchen wir nicht (Kataster kommt vom BEV)
            feats = []
            offset = 0
            while True:
                q = urllib.parse.urlencode({"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
                                            "resultOffset": offset, "resultRecordCount": 1000})
                try:
                    page = get_json(f"{t}/query?{q}")
                except Exception as e:  # noqa: BLE001
                    log.append(f"    Abfrage: {e}")
                    break
                got = page.get("features", [])
                feats += got
                if len(got) < 1000 or not page.get("exceededTransferLimit", len(got) == 1000):
                    break
                offset += len(got)
            name = re.sub(r"[^a-z0-9]+", "_", (meta.get("name") or "ebene").lower()).strip("_")
            fn = os.path.join(out, f"roh_{name}.geojson")
            with open(fn, "w") as f:
                json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False)
            log.append(f"    {len(feats)} Flächen → {fn}")
            if feats:
                log.append("    Beispiel: " + json.dumps(feats[0].get("properties"), ensure_ascii=False)[:800])
            saved.append(fn)
    with open(os.path.join(out, "schema.txt"), "w") as f:
        f.write("\n".join(log) + "\n")
    print("\n".join(log[-40:]))
    if not saved:
        sys.exit("Leonding: keine Flächen-Ebene gefunden")
    compact_leonding(out)


# PDF-Adressen wie in den Popups der Stadtkarte: …/fileadmin/content/bebauungsplaene/<Nummer>.pdf
LEONDING_PDF = "https://www.leonding.at/fileadmin/content/bebauungsplaene/"


def rings_of(geom):
    if not geom:
        return []
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return geom["coordinates"]
    return []


def plan_entries(fc, number_field, kind):
    out = []
    for f in fc.get("features", []):
        n = (f.get("properties") or {}).get(number_field)
        if not n:
            continue
        n = str(n).strip()
        for poly in rings_of(f.get("geometry")):
            out.append({"n": n, "k": kind, "pdf": urllib.parse.quote(n) + ".pdf",
                        "r": [[[round(x, 6), round(y, 6)] for x, y in ring] for ring in poly]})
    return out


def compact_leonding(out):
    files = {os.path.basename(p): p for p in (os.path.join(out, f) for f in os.listdir(out)) if p.endswith(".geojson")}
    plans = []
    stamm = next((p for n, p in files.items() if "bbpl" in n), None)
    aend = next((p for n, p in files.items() if "nderungsplan" in n), None)
    if stamm:
        plans += plan_entries(json.load(open(stamm)), "Bbpl_Nr", "stamm")
    if aend:
        plans += plan_entries(json.load(open(aend)), "Bpl_Ä_nr", "aenderung")
    data = {"source": "Stadt Leonding – Bebauungsplan (öffentliche Stadtkarte, ArcGIS Online)", "date": time.strftime("%Y-%m-%d"),
            "pdfBase": LEONDING_PDF, "viewer": f"https://leonding.maps.arcgis.com/apps/webappviewer/index.html?id={LEONDING_APP}",
            "plans": plans}
    with open(os.path.join(out, "bpl.json"), "w") as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    print("geschrieben:", os.path.join(out, "bpl.json"), len(plans), "Flächen")


if __name__ == "__main__":
    which = sys.argv[1:] or ["steyr", "leonding"]
    failed = []
    for w in which:
        try:
            {"steyr": steyr, "leonding": leonding}[w]()
        except SystemExit as e:
            print(e)
            failed.append(w)
        except Exception as e:  # noqa: BLE001
            print(w, "Fehler:", e)
            failed.append(w)
    if failed and len(failed) == len(which):
        sys.exit(1)
