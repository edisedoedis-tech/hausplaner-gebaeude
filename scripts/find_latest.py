#!/usr/bin/env python3
"""Adresse des neuesten GeoPackage DLM_8000_BAUWERK beim BEV finden (Ausgabe für GITHUB_OUTPUT)."""
import re
import sys
import urllib.request

BASE = "https://data.bev.gv.at/download/DLM/"
FALLBACK = BASE + "DLM_20250325/DLM_8000_BAUWERK_20250325.gpkg"


def exists(url):
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status == 200
    except Exception:
        return False


def main():
    given = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    url = given
    if not url:
        try:
            with urllib.request.urlopen(BASE, timeout=60) as r:
                listing = r.read().decode("utf-8", "replace")
            dates = sorted(set(re.findall(r"DLM_(\d{8})/", listing)), reverse=True)
        except Exception:
            dates = []
        for d in dates:
            candidate = f"{BASE}DLM_{d}/DLM_8000_BAUWERK_{d}.gpkg"
            if exists(candidate):
                url = candidate
                break
    url = url or FALLBACK
    stamp = re.search(r"(\d{8})", url)
    label = "BEV DLM Bauwerke" + (f" Stand {stamp.group(1)[6:8]}.{stamp.group(1)[4:6]}.{stamp.group(1)[0:4]}" if stamp else "")
    print(f"url={url}")
    print(f"label={label}")


if __name__ == "__main__":
    main()
