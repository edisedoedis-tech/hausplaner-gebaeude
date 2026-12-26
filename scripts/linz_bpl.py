"""Bebauungsplan Linz (Open Data, Stadt Linz, CC BY 4.0) laden und als GeoJSON (WGS84) ablegen.

Sucht den neuesten Datensatz „Bebauungsplan <Jahr> (Linz)“ im Open-Data-Katalog, lädt alle Teile
des Shapefiles, schreibt Aufbau und Beispiele ins Protokoll (data/linz/schema.txt) und wandelt nach
data/linz/bebauungsplan.geojson um. Aufruf: python3 scripts/linz_bpl.py
"""

import json
import os
import re
import subprocess
import sys
import urllib.request

OUT = "data/linz"
WORK = "/tmp/linz_bpl"
UA = {"User-Agent": "hausplaner-gebaeude (github actions)"}


def get(url, binary=False):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    return data if binary else data.decode("utf-8", "replace")


def try_json(url):
    try:
        return json.loads(get(url))
    except Exception as e:  # noqa: BLE001
        print(f"  – {url}: {e}")
        return None


def urls_in(obj):
    """alle http(s)-Adressen in einem JSON-Objekt (Distributionen haben je nach Katalog andere Felder)"""
    found = []
    if isinstance(obj, dict):
        for v in obj.values():
            found += urls_in(v)
    elif isinstance(obj, list):
        for v in obj:
            found += urls_in(v)
    elif isinstance(obj, str) and obj.startswith("http"):
        found.append(obj)
    return found


def candidates():
    """(Kennung, Titel) der Bebauungsplan-Datensätze der Stadt Linz, neueste zuerst"""
    names = set()
    for url in [
        "https://www.data.gv.at/katalog/api/3/action/package_search?q=Bebauungsplan%20Linz&rows=50",
        "https://www.data.gv.at/api/hub/search/search?q=Bebauungsplan%20Linz&filter=dataset&limit=50",
        "https://data.europa.eu/api/hub/search/search?q=Bebauungsplan%20Linz&filter=dataset&limit=50",
    ]:
        j = try_json(url)
        if not j:
            continue
        text = json.dumps(j)
        for m in re.finditer(r"bebauungsplan[-_a-z0-9]*linz[-_a-z0-9]*|stadt-linz_bebauungsplan\d{4}", text, re.I):
            names.add(m.group(0).lower())
    for year in range(2030, 2018, -1):
        names.add(f"bebauungsplan-linz-{year}")
        names.add(f"stadt-linz_bebauungsplan{year}")
    year = lambda n: int((re.findall(r"(20\d\d)", n) or ["0"])[-1])  # noqa: E731
    return sorted(names, key=year, reverse=True)


def distributions(name):
    for url in [
        f"https://www.data.gv.at/katalog/api/3/action/package_show?id={name}",
        f"https://www.data.gv.at/api/hub/search/datasets/{name}",
        f"https://data.europa.eu/api/hub/search/datasets/{name}",
    ]:
        j = try_json(url)
        if not j:
            continue
        links = [u for u in urls_in(j) if re.search(r"\.(shp|shx|dbf|prj|cpg|zip|json|geojson|gpkg)(\?|$)", u, re.I)]
        if links:
            print(f"Datensatz {name} über {url}:")
            for u in sorted(set(links)):
                print("   ", u)
            return sorted(set(links))
    return []


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(WORK, exist_ok=True)
    links = []
    for name in candidates():
        links = distributions(name)
        if links:
            break
    if not links:
        sys.exit("Kein Bebauungsplan-Datensatz der Stadt Linz gefunden")
    zips = [u for u in links if u.lower().split("?")[0].endswith(".zip")]
    for u in zips or links:
        fn = os.path.join(WORK, re.sub(r"[^A-Za-z0-9._-]", "_", u.split("?")[0].rsplit("/", 1)[-1]))
        print("lade", u)
        with open(fn, "wb") as f:
            f.write(get(u, binary=True))
        if fn.lower().endswith(".zip"):
            subprocess.run(["unzip", "-o", "-q", fn, "-d", WORK], check=True)
    shps = [os.path.join(dp, f) for dp, _, fs in os.walk(WORK) for f in fs if f.lower().endswith(".shp")]
    if not shps:
        sys.exit("Kein Shapefile in den Downloads")
    shp = max(shps, key=os.path.getsize)
    info = subprocess.run(["ogrinfo", "-so", "-al", shp], capture_output=True, text=True).stdout
    sample = subprocess.run(["ogrinfo", "-al", "-geom=NO", "-where", "FID < 15", shp], capture_output=True, text=True).stdout
    with open(os.path.join(OUT, "schema.txt"), "w") as f:
        f.write("Quelle: " + "\n        ".join(links) + "\n\n" + info + "\n\nBeispiele:\n" + sample[:30000])
    print(info)
    print(sample[:12000])
    out = os.path.join(OUT, "bebauungsplan.geojson")
    if os.path.exists(out):
        os.remove(out)
    subprocess.run(
        ["ogr2ogr", "-f", "GeoJSON", "-t_srs", "EPSG:4326", "-lco", "COORDINATE_PRECISION=7", "-lco", "RFC7946=YES", out, shp],
        check=True,
    )
    print("geschrieben:", out, os.path.getsize(out) // 1024, "kB")
    date = (re.findall(r"(20\d{6})", os.path.basename(shp)) or [""])[0]
    compact(out, os.path.join(OUT, "bpl.json"), f"{date[:4]}-{date[4:6]}-{date[6:]}" if date else None)


KIND = {"digitale": "digital", "analoge": "analog", "ohne": "ohne"}


def compact(src, dst, date):
    """kleine Fassung für die App: Plannummer, Art, PDF-Pfad, Umrisse (6 Nachkommastellen ≈ 0,1 m)"""
    g = json.load(open(src))
    plans = []
    for f in g["features"]:
        p, geom = f["properties"], f["geometry"]
        if not geom:
            continue
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]] if geom["type"] == "Polygon" else [
            c["coordinates"] for c in geom.get("geometries", []) if c["type"] == "Polygon"]
        pdf = (p.get("FILE_PDF") or "").replace("\\", "/")
        pdf = re.sub(r"^https?://webgis\.linz\.at/", "", pdf)
        kind = next((v for k, v in KIND.items() if (p.get("HAUPTKAPIT") or "").lower().startswith(k)), "")
        for poly in polys:
            rings = [[[round(x, 6), round(y, 6)] for x, y in ring] for ring in poly]
            plans.append({"n": (p.get("PLANNR") or "").strip(), "k": kind, "pdf": pdf, "r": rings})
    out = {"source": "Stadt Linz – Bebauungsplan (Open Data, CC BY 4.0)", "date": date, "pdfBase": "https://webgis.linz.at/", "plans": plans}
    with open(dst, "w") as fh:
        json.dump(out, fh, separators=(",", ":"), ensure_ascii=False)
    print("geschrieben:", dst, os.path.getsize(dst) // 1024, "kB,", len(plans), "Flächen")


if __name__ == "__main__":
    main()
