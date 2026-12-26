"""RIS „Gemeinderecht authentisch“: im RIS kundgemachte Bebauungs- und Flächenwidmungspläne eines Bundeslandes auflisten.

Seit 1.1.2026 müssen OÖ-Gemeinden neu beschlossene Flächenwidmungs- und Bebauungspläne im RIS kundmachen; nur das
dort veröffentlichte PDF ist rechtswirksam. Dieses Skript fragt die offene RIS-Schnittstelle (OGD, ohne Schlüssel,
CC BY 4.0, Quelle: RIS – data.bka.gv.at) ab und schreibt eine Liste nach data/ris/<bundesland>_plaene.json.

Nur von Hand starten (jährliche Prüfung, siehe docs/IDEEN.md im App-Repository). Höflich abfragen: 1,5 s Pause je Seite,
größere Abfragen außerhalb der Bürozeiten; Massendownloads vorher an ris.it@bka.gv.at melden.
Aufruf: python3 scripts/ris_plaene.py [Oberoesterreich] [2026-01-01]
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request

API = "https://data.bka.gv.at/ris/api/v2.6/Gemeinden"
UA = {"User-Agent": "hausplaner-gebaeude/1.0 (Hausplaner, Liste der Bebauungs- und Flächenwidmungspläne)", "Accept": "application/json"}
SUCHE = ["Bebauungsplan", "Flächenwidmungsplan"]


def as_list(x):
    return x if isinstance(x, list) else [] if x is None else [x]


def text(x):
    if isinstance(x, dict):
        return x.get("#text") or x.get("text") or next((v for v in x.values() if isinstance(v, str)), None)
    return x


def query(bundesland, suchwort, seit, seite):
    params = [("Applikation", "GrA"), ("Bundesland", bundesland), ("Suchworte", suchwort),
              ("Kundmachungsdatum.Von", seit), ("DokumenteProSeite", "OneHundred"), ("Seitennummer", str(seite))]
    req = urllib.request.Request(f"{API}?{urllib.parse.urlencode(params)}", headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def records(envelope):
    res = envelope.get("OgdSearchResult", {}).get("OgdDocumentResults", {})
    hits = int(text(res.get("Hits", {})) or 0) if isinstance(res.get("Hits"), (dict, str, int)) else 0
    out = []
    for ref in as_list(res.get("OgdDocumentReference")):
        data = ref.get("Data", {})
        meta = data.get("Metadaten", {})
        gem = meta.get("Gemeinden", {}) if isinstance(meta.get("Gemeinden"), dict) else {}
        sub = next((v for k, v in gem.items() if isinstance(v, dict)), {})
        urls = []
        for cref in as_list(data.get("Dokumentliste", {}).get("ContentReference")):
            for cu in as_list(cref.get("Urls", {}).get("ContentUrl")):
                if isinstance(cu, dict) and cu.get("Url"):
                    urls.append({"typ": cu.get("DataType"), "url": cu.get("Url")})
        out.append({
            "id": text(meta.get("Technisch", {}).get("ID")),
            "gemeinde": text(gem.get("Gemeinde")),
            "titel": text(gem.get("Titel")) or text(gem.get("Kurztitel")),
            "kundmachung": text(sub.get("Kundmachungsdatum")) or text(sub.get("Kundmachungsorgan")),
            "seite": text(meta.get("Allgemein", {}).get("DokumentUrl")),
            "dateien": urls,
        })
    return hits, out


def main():
    bundesland = sys.argv[1] if len(sys.argv) > 1 else "Oberoesterreich"
    seit = sys.argv[2] if len(sys.argv) > 2 else "2026-01-01"
    found = {}
    for wort in SUCHE:
        seite = 1
        while True:
            hits, recs = records(query(bundesland, wort, seit, seite))
            for r in recs:
                found[r["id"]] = r
            print(f"{wort}: Seite {seite}, {len(recs)} Treffer (gesamt {hits})")
            if len(recs) < 100:
                break
            seite += 1
            time.sleep(1.5)
        time.sleep(1.5)
    os.makedirs("data/ris", exist_ok=True)
    plaene = sorted(found.values(), key=lambda r: (r.get("gemeinde") or "", r.get("kundmachung") or ""))
    gemeinden = sorted({r["gemeinde"] for r in plaene if r.get("gemeinde")})
    out = {"quelle": "RIS – Rechtsinformationssystem des Bundes, Gemeinderecht authentisch (data.bka.gv.at, CC BY 4.0)",
           "bundesland": bundesland, "seit": seit, "abgerufen": time.strftime("%Y-%m-%d"),
           "anzahl": len(plaene), "gemeinden": gemeinden, "plaene": plaene}
    fn = f"data/ris/{bundesland.lower()}_plaene.json"
    with open(fn, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"geschrieben: {fn} – {len(plaene)} Pläne aus {len(gemeinden)} Gemeinden")


if __name__ == "__main__":
    main()
