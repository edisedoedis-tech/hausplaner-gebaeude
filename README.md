# Gebäude Österreich für den Hausplaner

Alle Gebäude Österreichs mit Höhe, als kleine Kacheln zum schnellen Laden im Browser.
Der Hausplaner holt beim Anlegen eines Projekts nur die 2–6 Kacheln rund um das Grundstück
(je ca. 0,8 × 0,8 km) und zeigt die Nachbargebäude sofort in richtiger Höhe – ohne Zeichnen.

## Quelle und Lizenz

- **BEV – Digitales Landschaftsmodell (DLM), Objektbereich Bauwerke** (GeoPackage `DLM_8000_BAUWERK`, Layer `BWK_8100_BAUWERK_F`).
  Flächendeckend für ganz Österreich, kostenlos, Lizenz **CC BY 4.0**, Aktualisierung durch das BEV zweimal im Jahr.
- Pflicht-Quellenangabe in der Anwendung: „Datenquelle: BEV – Digitales Landschaftsmodell Bauwerke, CC BY 4.0“.
- Dieses Repository enthält nur den Ablauf zum Umwandeln. Die Kacheln entstehen in GitHub Actions und werden über GitHub Pages ausgeliefert.

## Was übernommen wird

| Feld im BEV-Datensatz | Bedeutung | im Hausplaner |
|---|---|---|
| `HOEHE_OBJEKT_MAX` | höchster Punkt über dem tiefsten Gelände | Gesamthöhe |
| `HOEHE_OBJEKT_TRAUFE` | Höhe an der Dachtraufe | Wandhöhe; Unterschied zur Gesamthöhe = Dachhöhe |
| `HOEHE_OBJEKT_MEDIAN` | mittlere Höhe | Ersatz, wenn MAX fehlt |
| `HOEHE_BODEN_MIN` | Geländehöhe (m ü. A.) | für später (Gelände) |
| Umriss | Gebäudegrundriss (mit Innenhöfen) | Umriss |

Laut Datenbeschreibung des BEV ist die Objekthöhe der Unterschied zwischen dem Oberflächenmodell der Luftbildbefliegung
und der niedrigsten Geländehöhe. In Salzburg stammt sie aus einem LoD2-Modell bzw. der Laserscan-Punktwolke;
**wo keine Daten vorliegen, setzt das BEV einen Fixwert von 4,5 m** – solche Gebäude sollte man im Tool prüfen.

**Erster Lauf (21.12.2026, Stand BEV 25.03.2025):** 4 492 525 Bauwerke in 84 262 Kacheln, 697 MB.
Die Traufhöhe ist in diesem Stand leer, und sehr viele Gebäude tragen den Fixwert 4,5 m (Maximum und Median gleich).
Der Hausplaner wertet Fixwerte nicht als Messung (dann gilt OpenStreetMap oder die Annahme) und schätzt die Dachhöhe
ohne Traufe aus Gesamthöhe − mittlerer Höhe (× 2).

**Dachform:** Der Datensatz kennt keine Dachform. Der Hausplaner zeigt ein Satteldach, wenn die Gesamthöhe
mindestens 1,5 m über der Traufe liegt und der Grundriss annähernd rechteckig ist; sonst ein Flachdach in Gesamthöhe
(Klötzchenmodell, „LoD1“). Für die Schattenrechnung wird immer die Gesamthöhe verwendet (auf der sicheren Seite).

Weggelassen werden Bauwerke unter 1,5 m (Mauern, Rampen).

## Sauberer Weg: LoD1 aus dem Laserscan (Workflow „Gebäude LoD1 aus Laserscan“)

Statt der DLM-Höhenfelder (teils Fixwert 4,5 m, Traufe leer) wird jede Gebäudehöhe selbst aus dem
BEV-Laserscan berechnet: **ALS-Oberflächenmodell (DOM) minus ALS-Geländemodell (DGM), 1 m Raster, CC BY 4.0**,
flächendeckend in 50-km-Kacheln (Cloud-Optimized GeoTIFF, EPSG:3035).

Ablauf je 50-km-Kachel (parallel in GitHub Actions, bis zu 20 gleichzeitig):
1. Grundrisse aus dem DLM (`BWK_8100_BAUWERK_F`) für die Kachel ausschneiden.
2. DOM und DGM blockweise (1 km) direkt aus den COG-Dateien des BEV lesen (Bereichsabfragen, kein Volldownload).
3. Je Grundriss: Pixel im Grundriss ohne 0,75-m-Randstreifen; Bezugshöhe = tiefstes Gelände im Grundriss.
   - **Gesamthöhe** = 98. Perzentil, robust gegen einzelne Ausreißer (Antennen, Äste).
   - **Dachform** durch Vergleich von Modellen mit kleinsten Quadraten: Flachdach, Satteldach (First längs oder quer),
     Walmdach, Pultdach (Ebene). Auswahl nach Restfehler mit Strafe je Parameter (BIC); Neigung mindestens ~7°.
   - **Traufhöhe** = Höhe des gewählten Dachmodells am Rand.
4. Gebäude ohne brauchbare Laserdaten behalten die DLM-Werte (Kennzeichen `q = 0`).
5. Alle Kacheln zusammenführen, Kachelformat Version 2, Veröffentlichung auf GitHub Pages.

Testlauf: „Run workflow“ mit einem Punkt (Breite,Länge) rechnet nur die 50-km-Kachel um diesen Punkt und
legt das Ergebnis als Artefakt ab, ohne die veröffentlichten Kacheln zu ändern. Leer lassen = ganz Österreich.

Grenzen: Laserscan-Stand je Region verschieden (Stichtag laut Aktualitätsübersicht des BEV); Bäume über Dächern
können die Höhe erhöhen; komplexe Dächer werden auf die vier Grundformen vereinfacht (LoD1 mit Dachform, kein LoD2).

## Kachelformat (Version 1)

`tiles/15/{x}/{y}.json` – Web-Mercator-Kacheln in Zoom 15. Kacheln ohne Gebäude gibt es nicht (Antwort 404 = keine Gebäude).

```json
{"v":1,"z":15,"x":17660,"y":11368,"e":8192,
 "b":[[8.4, 6.1, 7.0, 317.2, [[3686,367, 3761,367, 3761,256, 3686,256]]]]}
```

Je Gebäude: `[Gesamthöhe, Traufhöhe, mittlere Höhe, Geländehöhe, [Außenring, Loch, …]]`.
Koordinaten sind ganze Zahlen im Kachelraster 0…8192 (ca. 10 cm), Ringe ohne Wiederholung des ersten Punkts.
Jedes Gebäude liegt in genau einer Kachel (der seines Mittelpunkts) und kann über deren Rand hinausragen;
der Hausplaner lädt deshalb einen Rand mit.

Version 2 (LoD1-Workflow) hängt je Gebäude `dach, richtung, q` an:
dach 0 Flach, 1 Sattel, 2 Walm, 3 Pult, null unbekannt; richtung in Grad (0 = Nord, 90 = Ost):
Firstrichtung (Sattel/Walm, 0–179) bzw. Richtung zur hohen Seite (Pult, 0–359); q 1 = aus Laserscan, 0 = nur DLM-Werte.

`index.json` nennt Stand, Quelle, Anzahl der Kacheln und Gebäude.

## Einrichten (einmalig)

1. Repository **öffentlich** lassen (GitHub Pages ist für private Repositories kostenpflichtig; die Daten sind ohnehin offen).
2. **Settings → Pages → Build and deployment → Source: „GitHub Actions“** wählen.
3. **Actions → „Gebäude Österreich bauen“ → Run workflow.** Dauer etwa 30–90 Minuten.
4. Danach sind die Kacheln unter `https://<konto>.github.io/hausplaner-gebaeude/` erreichbar.
   Der Hausplaner verwendet diese Adresse (`BUILDING_TILES_URL` in `src/engines/gde/buildingTiles.js`).

Der Ablauf läuft danach monatlich von selbst und nimmt automatisch das neueste GeoPackage des BEV.
Eine bestimmte Version lässt sich beim manuellen Start über „gpkg_url“ angeben.

## Größe und Leistung

Geschätzt 2–3 Mio. Gebäude, als Kacheln einige hundert MB (GitHub Pages erlaubt 1 GB).
Eine Kachel in der Stadt hat einige hundert kB, am Land wenige kB; Pages liefert sie komprimiert und mit Zwischenspeicher aus.
Der Browser lädt je Projekt nur die Kacheln um das Grundstück und merkt sie sich.

## Grenzen

- Höhen aus Befliegungen der letzten Jahre: Neubauten fehlen evtl. noch, Abbrüche können noch enthalten sein.
- Genauigkeit der Laserscan-Höhen etwa ± 0,5 m; komplexe Dächer sind vereinfacht.
- Nicht rechtsverbindlich. Für Einreichpläne gelten die Naturmaße bzw. Pläne der Nachbarn.

## Weiter (nicht umgesetzt)

- Gelände: BEV ALS-Geländemodell 1 m (CC BY 4.0) statt der groben Höhenkacheln – gleicher Weg (Kacheln vorab rechnen).
- Dachformen genauer: Oberflächenmodell (ALS-DOM 1 m) je Gebäude auswerten (First, Pultdach, Flachdach).
- Deutschland: LoD2-Gebäudemodelle der Länder bzw. basemap.de 3D.

## Grundrisse (ab Dezember 2026)

Der LoD1-Lauf rechnet nicht mehr nur mit den DLM-Bauwerken, sondern mit dem aktuellen Gebäudestand
(`scripts/footprints.py`): Gebäude der Katastermappe (BEV-Vektorkacheln, Nutzung 41) und basemap.at
(Ebene `GEBAEUDE_F_GEBAEUDE`, alle 2 Monate aktualisiert). Regeln wie in der App (`currentOutlines`):
deckungsgleich → Kataster-Umriss; Katastergebäude in einer zusammengefassten basemap-Zeile → Kataster;
basemap überdeckt ein Katastergebäude nur teilweise → Neubau, basemap gilt. DLM-Gebäude liefern ihre
Vergleichswerte an den passenden Grundriss (≥ 50 % Deckung) und bleiben dort, wo sonst nichts liegt.
Testlauf Vöcklabruck (E4550000N2750000): 236 365 Grundrisse (168 419 Kataster, 67 946 basemap, 4 955 DLM),
216 871 Gebäude aus dem Laserscan gemessen. Bei Ausfällen der Kacheldienste (> 20 %) bleibt die Kachel bei den DLM-Grundrissen.

Ablauf seit 22.12.2026: Die Grundrisse laufen als eigener Schritt mit höchstens 4 Zellen gleichzeitig (je 8 Abrufe),
weil 20 gleichzeitige Zellen die Kacheldienste so stark bremsten, dass 45 von 55 Zellen ohne neue Grundrisse blieben.
Geladen werden die Kacheln aller DLM-Eckpunkte plus die vier direkten Nachbarn (statt 3 × 3). Zusätzlich werden
Katasterteile verbunden, die laut DLM ein Gebäude sind (Teilung an Grenzen verschiedener Grundstücke): Teile berühren
sich auf ≥ 1 m, liegen je zu ≥ 60 % im selben DLM-Umriss und füllen ihn gemeinsam zu ≥ 85 %.

**Einzelne Orte neu rechnen (seit 23.12.2026):** Im Workflow „Gebäude LoD1 aus Laserscan“ die Option „Einzelne Orte“ wählen
(Standard: Wels und Vöcklabruck, sonst Punkte „Breite,Länge; …“). Nur deren 50-km-Zellen werden neu gerechnet; alle anderen
Zellen kommen unverändert aus dem Basislauf (Lauf-ID, Standard: letzter veröffentlichter Komplettlauf), danach wird
veröffentlicht. Liefert die Katastermappe für eine Zelle keine Grundrisse, bleibt sie wie im Basislauf.

**Katastermappe als Download (seit 24.12.2026):** Die Kartenkacheln von Katastermappe und basemap.at sperren
GitHub-Server inzwischen weitgehend. Der Job „dkm“ lädt deshalb die Stichtagsdaten der Katastermappe je Bundesland
als Shapefile-ZIP von data.bev.gv.at (Eingabe „bundeslaender“, Standard Oberoesterreich), nimmt alle Gebäudeflächen
(NFL, NS = 41) und Grundstücke (GST) und schneidet sie je Zelle aus. `footprints.py --dkm-nfl … --dkm-gst …` rechnet
damit ohne Netzabrufe; Höhe, Traufe, Dachform und Firstrichtung werden dann je Kataster-Umriss gemessen.

