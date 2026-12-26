"""Probe: Haben die Bebauungsplan-PDFs von Linz und Leonding Koordinaten (GeoPDF)?

Lädt eine Stichprobe (Linz digital/analog, Leonding Stamm/Änderung) und prüft je PDF:
- gdalinfo: erkennt GDAL ein Koordinatensystem und Eckkoordinaten?
- pypdf: /VP mit /Measure /GEO (ISO 32000, „Geospatial PDF“) bzw. /LGIDict (alte TerraGo-GeoPDF)
Ergebnis: data/geopdf_check.json (je PDF: Seitengröße, Georeferenz ja/nein, Koordinatensystem, Passpunkte)
Aufruf: python3 scripts/geopdf_check.py
"""
import json
import os
import random
import re
import subprocess
import time
import urllib.request

UA = {"User-Agent": "hausplaner-gebaeude (github actions)"}
random.seed(26122026)


def sample():
    out = []
    for city, groups in (("linz", {"digital": 6, "analog": 3}), ("leonding", {"stamm": 4, "aenderung": 3})):
        d = json.load(open(f"data/{city}/bpl.json"))
        seen = set()
        for kind, n in groups.items():
            plans = [p for p in d["plans"] if p.get("k") == kind and p.get("pdf") and p["pdf"] not in seen]
            random.shuffle(plans)
            for p in plans[:n]:
                seen.add(p["pdf"])
                out.append({"city": city, "kind": kind, "number": p["n"], "url": d["pdfBase"] + p["pdf"]})
    return out


def geo_pypdf(path):
    from pypdf import PdfReader
    info = {}
    r = PdfReader(path)
    info["pages"] = len(r.pages)
    page = r.pages[0]
    info["mediabox_pt"] = [round(float(v)) for v in page.mediabox]
    vps = page.get("/VP")
    if vps:
        res = []
        for vp in vps.get_object():
            vp = vp.get_object()
            m = vp.get("/Measure")
            m = m.get_object() if m else None
            if not m:
                continue
            gcs = m.get("/GCS")
            gcs = gcs.get_object() if gcs else {}
            res.append({
                "bbox": [float(v) for v in vp.get("/BBox", [])],
                "subtype": str(m.get("/Subtype")),
                "gpts": [float(v) for v in m.get("/GPTS", [])][:8],
                "lpts": [float(v) for v in m.get("/LPTS", [])][:8],
                "epsg": gcs.get("/EPSG"),
                "wkt": str(gcs.get("/WKT", ""))[:160],
            })
        info["vp"] = res
    if page.get("/LGIDict"):
        info["lgidict"] = True
    if r.trailer["/Root"].get("/LGIDict"):
        info["lgidict_root"] = True
    return info


def geo_gdal(path):
    p = subprocess.run(["gdalinfo", path], capture_output=True, text=True, errors="replace")
    txt = p.stdout + p.stderr
    corners = re.findall(r"(Upper Left|Lower Right)\s*\(\s*([-\d.]+),\s*([-\d.]+)\)", txt)
    epsg = re.findall(r'ID\["EPSG",(\d+)\]\]\s*$', txt, re.M)
    return {
        "driver": (re.search(r"Driver: (\S+)", txt) or [None, None])[1],
        "size": (re.search(r"Size is (\d+, \d+)", txt) or [None, None])[1],
        "crs": bool(re.search(r"Coordinate System is:\s*\n\s*(PROJCRS|GEOGCRS|PROJCS|GEOGCS)", txt)),
        "epsg": epsg[-1] if epsg else None,
        "corners": [(c[0], float(c[1]), float(c[2])) for c in corners],
        "error": None if p.returncode == 0 else txt[-300:],
    }


def main():
    os.makedirs("/tmp/geopdf", exist_ok=True)
    results = []
    for i, s in enumerate(sample()):
        path = f"/tmp/geopdf/{i}.pdf"
        try:
            req = urllib.request.Request(s["url"], headers=UA)
            with urllib.request.urlopen(req, timeout=180) as r, open(path, "wb") as f:
                f.write(r.read())
            s["bytes"] = os.path.getsize(path)
            s["gdal"] = geo_gdal(path)
            try:
                s["pdf"] = geo_pypdf(path)
            except Exception as e:  # noqa: BLE001
                s["pdf"] = {"error": repr(e)}
            # /VP mit /Measure /RL ist nur ein Maßstab (Messwerkzeug), keine Koordinaten – Georeferenz nur bei /GEO
            vp_geo = any(v.get("subtype") == "/GEO" for v in s["pdf"].get("vp", []))
            s["massstab"] = any(v.get("subtype") == "/RL" for v in s["pdf"].get("vp", []))
            s["georef"] = bool(s["gdal"].get("crs") or vp_geo or s["pdf"].get("lgidict"))
        except Exception as e:  # noqa: BLE001
            s["error"] = repr(e)
        print(json.dumps(s, ensure_ascii=False), flush=True)
        results.append(s)
        time.sleep(1)
    summary = {}
    for s in results:
        key = f"{s['city']}/{s['kind']}"
        summary.setdefault(key, {"geprueft": 0, "mit_koordinaten": 0, "nur_massstab": 0, "fehler": 0})
        summary[key]["nur_massstab"] += 1 if s.get("massstab") and not s.get("georef") else 0
        summary[key]["geprueft"] += 1
        summary[key]["mit_koordinaten"] += 1 if s.get("georef") else 0
        summary[key]["fehler"] += 1 if s.get("error") else 0
    print("Zusammenfassung:", json.dumps(summary, ensure_ascii=False))
    with open("data/geopdf_check.json", "w") as f:
        json.dump({"checked": time.strftime("%Y-%m-%d"), "summary": summary, "pdfs": results}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
