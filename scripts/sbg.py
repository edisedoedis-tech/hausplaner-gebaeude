"""Salzburg: offene Daten für die App laden und prüfen.

1) Stadt Salzburg – Bebauungspläne (WFS data.stadt-salzburg.at, CC BY 3.0 AT): Geltungsbereiche mit Plan-PDF
   → data/salzburg-stadt/roh_*.geojson, schema.txt, bpl.json (gleiches Format wie data/linz/bpl.json)
2) Land Salzburg – SAGIS Raumordnung (ArcGIS REST, OGD): Ebenen, Felder und Legende der Flächenwidmung sowie
   Probeabfragen an bekannten Punkten → data/salzburg/sagis_*.json (zum Prüfen des Dienstes, den die App abfragt)

Aufruf: python3 scripts/sbg.py [stadt|sagis ...]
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
WFS = "https://data.stadt-salzburg.at/geodaten/wfs"
SAGIS = "https://service.salzburg.gv.at/arcgis/rest/services/OGD/OGD_Raumordnung_Land_Salzburg/MapServer"
# Probepunkte (Länge, Breite): Stadt Salzburg Riedenburg, Seekirchen Zentrum, Saalfelden, Hallein
PROBES = {"Salzburg Riedenburg": (13.0335, 47.7995), "Seekirchen": (13.1335, 47.8985), "Saalfelden": (12.8480, 47.4265), "Hallein": (13.0950, 47.6830)}


def get(url, binary=False, tries=3, timeout=180):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            return data if binary else data.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"  Versuch {i + 1} fehlgeschlagen ({url[:90]}…): {e!r}", flush=True)
            time.sleep(10 * (i + 1))
    raise last


def get_json(url):
    return json.loads(get(url))


def run(args):
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout + p.stderr


def rings_of(geom):
    if not geom:
        return []
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return geom["coordinates"]
    return []


# ---------------------------------------------------------------- 1) Stadt Salzburg
def stadt():
    out = "data/salzburg-stadt"
    os.makedirs(out, exist_ok=True)
    base = WFS
    try:
        cap = get(f"{base}?service=WFS&request=GetCapabilities", timeout=120)
    except Exception:  # noqa: BLE001 – Dienst ist auch per http erreichbar (Spatineo-Eintrag)
        base = WFS.replace("https://", "http://")
        cap = get(f"{base}?service=WFS&request=GetCapabilities", timeout=120)
    with open(os.path.join(out, "capabilities.xml"), "w") as f:
        f.write(cap)
    names = sorted(set(re.findall(r"<(?:wfs:)?Name>([^<]+)</(?:wfs:)?Name>", cap)))
    print(f"WFS: {len(names)} Ebenen")
    bpl = [n for n in names if re.search(r"bebauungsplan", n, re.I)]
    print("Bebauungsplan-Ebenen:", bpl)
    if not bpl:
        print("\n".join(names))
        raise SystemExit("keine Bebauungsplan-Ebene im WFS gefunden")
    schema = []
    for name in bpl:
        safe = re.sub(r"[^a-z0-9]+", "_", name.split(":")[-1].lower()).strip("_")
        dst = os.path.join(out, f"roh_{safe}.geojson")
        # GeoServer: GeoJSON direkt, WFS 1.0.0 liefert Länge/Breite in dieser Reihenfolge
        try:
            raw = get(f"{base}?service=WFS&version=1.0.0&request=GetFeature&typeName={name}&outputFormat=application/json&srsName=EPSG:4326", timeout=300)
            g = json.loads(raw)
        except Exception as e:  # noqa: BLE001
            print(name, "GeoJSON fehlgeschlagen:", repr(e), "– versuche ogr2ogr")
            code, log = run(["ogr2ogr", "-f", "GeoJSON", "-t_srs", "EPSG:4326", "-lco", "COORDINATE_PRECISION=7", dst, f"WFS:{base}", name])
            if code != 0 or not os.path.exists(dst):
                print(name, "ogr2ogr fehlgeschlagen:", log[-800:])
                continue
            g = json.load(open(dst))
        # Achsen prüfen (Salzburg: Länge ~13, Breite ~47.8)
        first = next((f["geometry"]["coordinates"] for f in g.get("features", []) if f.get("geometry")), None)
        while isinstance(first, list) and first and isinstance(first[0], list):
            first = first[0]
        if first and first[0] > 40 and first[1] < 20:
            print("  Achsen vertauscht – drehe auf Länge/Breite")
            def swap(c):
                return [swap(x) for x in c] if c and isinstance(c[0], list) else [c[1], c[0], *c[2:]]
            for f in g["features"]:
                if f.get("geometry"):
                    f["geometry"]["coordinates"] = swap(f["geometry"]["coordinates"])
        with open(dst, "w") as f:
            json.dump(g, f, ensure_ascii=False)
        feats = g.get("features", [])
        print(f"{name}: {len(feats)} Flächen")
        schema.append(f"== {name}: {len(feats)} Flächen")
        for feat in feats[:6]:
            schema.append(json.dumps(feat.get("properties"), ensure_ascii=False))
    with open(os.path.join(out, "schema.txt"), "w") as f:
        f.write("\n".join(schema) + "\n")
    compact_stadt(out)


def pick(props, pattern, longest=False):
    vals = [(k, v) for k, v in props.items() if isinstance(v, str) and v.strip() and re.search(pattern, k, re.I)]
    if not vals:
        return None
    return (max(vals, key=lambda kv: len(kv[1])) if longest else vals[0])[1].strip()


def compact_stadt(out):
    plans = []
    fields = {}
    for fn in sorted(os.listdir(out)):
        if not (fn.startswith("roh_") and fn.endswith(".geojson")):
            continue
        status = "auflage" if "auflage" in fn else "rechtswirksam"
        for feat in json.load(open(os.path.join(out, fn))).get("features", []):
            p = feat.get("properties") or {}
            pdf = next((v.strip() for v in p.values() if isinstance(v, str) and re.match(r"https?://", v.strip()) and re.search(r"\.pdf", v, re.I)), None)
            link = pdf or next((v.strip() for v in p.values() if isinstance(v, str) and re.match(r"https?://", v.strip())), None)
            n = pick(p, r"^(nummer|bplnr|plannr|nr|kennung)$") or pick(p, r"^(bezeichnung|name|plan_?name|titel)$") or pick(p, r"(name|bezeich|titel|nummer|plan)")
            if not n:
                continue
            t = pick(p, r"^titel$") or pick(p, r"(titel|bezeich|beschreib|bereich)", longest=True)
            typ = pick(p, r"^typ$")
            if typ and t:
                t = f"{t} ({typ})"
            d = pick(p, r"(wirksam_ab|rechtskr|rechtsw|wirksam|beschluss|kundm|datum)")
            if d and re.match(r"\d{4}-\d{2}-\d{2}", d):
                d = d[:10]
            fields.update({k: type(v).__name__ for k, v in p.items()})
            for poly in rings_of(feat.get("geometry")):
                plans.append({"n": n, "t": t if t and t != n else None, "d": d, "k": status, "pdf": link,
                              "r": [[[round(x, 6), round(y, 6)] for x, y, *_ in ring] for ring in poly]})
    print("Felder:", fields)
    data = {"source": "Stadt Salzburg – Bebauungspläne (Open Government Data, CC BY 3.0 AT)", "date": time.strftime("%Y-%m-%d"),
            "viewer": "https://www.stadt-salzburg.at/bebauungsplanung/", "plans": plans}
    with open(os.path.join(out, "bpl.json"), "w") as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    print("geschrieben:", os.path.join(out, "bpl.json"), len(plans), "Flächen")


# ---------------------------------------------------------------- 2) SAGIS
def sagis():
    out = "data/salzburg"
    os.makedirs(out, exist_ok=True)
    info = get_json(f"{SAGIS}?f=json")
    layers = [{"id": l["id"], "name": l["name"], "parent": l.get("parentLayerId")} for l in info.get("layers", [])]
    result = {"service": SAGIS, "copyright": info.get("copyrightText"), "description": (info.get("serviceDescription") or "")[:1500],
              "layers": layers, "checked": time.strftime("%Y-%m-%d")}
    print(json.dumps(layers, ensure_ascii=False, indent=0)[:4000])
    details = {}
    for l in layers:
        if not re.search(r"(widmung|bebauungsplan|kennzeichnung|bauland)", l["name"], re.I):
            continue
        try:
            d = get_json(f"{SAGIS}/{l['id']}?f=json")
        except Exception as e:  # noqa: BLE001
            print(l, "Fehler:", e)
            continue
        r = (d.get("drawingInfo") or {}).get("renderer") or {}
        details[l["id"]] = {
            "name": d.get("name"), "type": d.get("type"), "geometryType": d.get("geometryType"),
            "fields": [(f["name"], f.get("alias"), f.get("type")) for f in d.get("fields") or []],
            "renderer": {"type": r.get("type"), "field1": r.get("field1"),
                         "values": [(v.get("value"), v.get("label"), (v.get("symbol") or {}).get("color")) for v in r.get("uniqueValueInfos") or []][:120]},
            "maxRecordCount": d.get("maxRecordCount"),
        }
        probes = {}
        for label, (x, y) in PROBES.items():
            q = urllib.parse.urlencode({"f": "json", "where": "1=1", "geometryType": "esriGeometryPoint", "inSR": 4326, "spatialRel": "esriSpatialRelIntersects",
                                        "outFields": "*", "returnGeometry": "false", "geometry": json.dumps({"x": x, "y": y, "spatialReference": {"wkid": 4326}})})
            try:
                res = get_json(f"{SAGIS}/{l['id']}/query?{q}")
                probes[label] = [f.get("attributes") for f in res.get("features", [])][:3] or res.get("error")
            except Exception as e:  # noqa: BLE001
                probes[label] = f"Fehler: {e}"
        details[l["id"]]["probes"] = probes
        print(l["id"], l["name"], json.dumps(probes, ensure_ascii=False)[:1200])
    result["details"] = details
    with open(os.path.join(out, "sagis_raumordnung.json"), "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("geschrieben:", os.path.join(out, "sagis_raumordnung.json"))


if __name__ == "__main__":
    which = [w for w in sys.argv[1:] if w in ("stadt", "sagis")] or ["sagis", "stadt"]
    failed = []
    for w in which:
        try:
            {"stadt": stadt, "sagis": sagis}[w]()
        except SystemExit as e:
            print(w, e)
            failed.append(w)
        except Exception as e:  # noqa: BLE001
            print(w, "Fehler:", repr(e))
            failed.append(w)
    if failed and len(failed) == len(which):
        sys.exit(1)
