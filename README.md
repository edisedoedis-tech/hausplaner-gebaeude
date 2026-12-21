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
