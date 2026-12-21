"""Gebäudehöhe und Dachform aus dem Laserscan (nDSM = Oberflächenmodell − Geländemodell) je Grundriss.

Nur numpy. Koordinaten in Metern (EPSG:3035). Wird von lod1.py aufgerufen und ist lokal testbar.

Ergebnis je Gebäude:
  hmax   Gesamthöhe (98. Perzentil des nDSM im Grundriss, ohne 0,75-m-Randstreifen)
  eaves  Traufhöhe (Höhe des Dachmodells am Rand) bzw. Gesamthöhe bei Flachdach
  roof   0 Flachdach, 1 Satteldach, 2 Walmdach, 3 Pultdach
  az     Richtung in Grad (0 = Nord, 90 = Ost, im Koordinatensystem der Eingabe):
         Satteldach = Firstrichtung (0–179), Pultdach = Richtung zur hohen Seite (0–359), sonst None
"""

import math

import numpy as np


def azimuth(vec, modulo):
    return int(round(math.degrees(math.atan2(vec[0], vec[1])))) % modulo

FLAT, GABLE, HIP, SHED = 0, 1, 2, 3
INNER = 0.75  # Randstreifen (Dachüberstand, Lage-Ungenauigkeit) in m
MIN_PIXELS = 6
MIN_RISE = 1.2  # darunter Flachdach
MIN_SLOPE = 0.12  # Neigung (tan) mindestens ~7°


def ring_arrays(rings):
    return [np.asarray(r, dtype=float) for r in rings if len(r) >= 3]


def polygon_mask(xs, ys, rings):
    """Punkt im Polygon (gerade-ungerade, Löcher inklusive), vektorisiert."""
    inside = np.zeros(xs.shape, dtype=bool)
    for ring in ring_arrays(rings):
        x0, y0 = ring[:, 0], ring[:, 1]
        x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
        for a, b, c, d in zip(x0, y0, x1, y1):
            if b == d:
                continue
            cross = (b > ys) != (d > ys)
            xint = a + (ys - b) * (c - a) / (d - b)
            inside ^= cross & (xs < xint)
    return inside


def edge_distance(xs, ys, rings):
    """Abstand jedes Punkts zur nächsten Kante (alle Ringe)."""
    best = np.full(xs.shape, np.inf)
    for ring in ring_arrays(rings):
        x0, y0 = ring[:, 0], ring[:, 1]
        x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
        for a, b, c, d in zip(x0, y0, x1, y1):
            dx, dy = c - a, d - b
            l2 = dx * dx + dy * dy
            if l2 == 0:
                continue
            t = np.clip(((xs - a) * dx + (ys - b) * dy) / l2, 0, 1)
            best = np.minimum(best, np.hypot(xs - (a + t * dx), ys - (b + t * dy)))
    return best


def oriented_box(outer):
    """Kleinstes umschließendes Rechteck über die Kantenrichtungen. u = lange Achse."""
    pts = np.asarray(outer, dtype=float)
    best = None
    for i in range(len(pts)):
        e = pts[(i + 1) % len(pts)] - pts[i]
        n = np.hypot(*e)
        if n < 1e-6:
            continue
        u = e / n
        v = np.array([-u[1], u[0]])
        pu, pv = pts @ u, pts @ v
        area = (pu.max() - pu.min()) * (pv.max() - pv.min())
        if best is None or area < best[0]:
            best = (area, u, v, pu.min(), pu.max(), pv.min(), pv.max())
    if best is None:
        return None
    _, u, v, umin, umax, vmin, vmax = best
    hu, hv = (umax - umin) / 2, (vmax - vmin) / 2
    centre = u * (umin + umax) / 2 + v * (vmin + vmax) / 2
    if hv > hu:
        u, v, hu, hv = v, -u, hv, hu
    return centre, u, v, hu, hv


def _fit(x, h):
    """Kleinste Quadrate h ≈ X·k; liefert (k, Restquadratsumme)."""
    k, *_ = np.linalg.lstsq(x, h, rcond=None)
    r = h - x @ k
    return k, float(r @ r)


def analyse(h, xs, ys, rings):
    """h: nDSM-Werte (m über Gelände) an den Pixelmitten xs, ys innerhalb des Grundrisses. None = zu wenig Daten."""
    ok = np.isfinite(h)
    h, xs, ys = h[ok], xs[ok], ys[ok]
    if h.size < MIN_PIXELS:
        return None
    dist = edge_distance(xs, ys, rings)
    inner = dist >= INNER
    if inner.sum() >= MIN_PIXELS:
        h, xs, ys, dist = h[inner], xs[inner], ys[inner], dist[inner]
    hmax = float(np.percentile(h, 98))
    if hmax < 2.0:
        return {"hmax": round(hmax, 1), "eaves": round(hmax, 1), "roof": FLAT, "az": None, "low": True}
    hlow = float(np.percentile(h, 10))
    flat = {"hmax": round(hmax, 1), "eaves": round(hmax, 1), "roof": FLAT, "az": None}
    if hmax - hlow < MIN_RISE:
        return flat
    box = oriented_box(rings[0])
    if box is None:
        return flat
    centre, u, v, hu, hv = box
    pu = (xs - centre[0]) * u[0] + (ys - centre[1]) * u[1]
    pv = (xs - centre[0]) * v[0] + (ys - centre[1]) * v[1]
    # Hohe Ausreißer (Bäume, Kamine) dämpfen
    keep = h <= hmax + 0.5
    h, pu, pv = h[keep], pu[keep], pv[keep]
    one = np.ones_like(h)
    n = h.size
    cands = {}
    _, cands["flat"] = _fit(one[:, None], h)
    # Satteldach: Höhe steigt mit dem Abstand zur Traufseite (First längs bzw. quer)
    # First darf etwas aus der Mitte verschoben sein (ungleiche Dachseiten): beste Lage aus 7 Stufen
    def gable(p, half):
        best = None
        for off in np.linspace(-0.3, 0.3, 7) * half:
            d = half - np.abs(p - off)
            k, rss = _fit(np.c_[one, d], h)
            if best is None or rss < best[1]:
                best = (k, rss, d)
        return best
    kl, cands["gable_long"], dl = gable(pv, hv)
    ks, cands["gable_short"], ds = gable(pu, hu)
    # Walmdach: Abstand zur nächsten Rechteckseite
    dh = np.minimum(dl, ds)
    kh, cands["hip"] = _fit(np.c_[one, dh], h)
    # Pultdach: Ebene
    kp, cands["shed"] = _fit(np.c_[one, pu, pv], h)
    # Vergleich mit Strafe je Parameter (BIC-ähnlich), Neigung muss positiv und deutlich sein
    # Pultdach nur, wenn die Ebene deutlich besser passt (sonst wählt sie bei Gauben oder Versätzen zu oft)
    pen = {"flat": 1, "gable_long": 3, "gable_short": 3, "hip": 2, "shed": 6}
    valid = {"flat": True, "gable_long": kl[1] > MIN_SLOPE, "gable_short": ks[1] > MIN_SLOPE, "hip": kh[1] > MIN_SLOPE,
             "shed": max(abs(kp[1]), abs(kp[2])) > MIN_SLOPE}
    score = {k: n * np.log(max(cands[k], 1e-6) / n) + pen[k] * np.log(n) for k in cands if valid[k]}
    best = min(score, key=score.get)
    if best == "flat":
        return flat
    if best == "gable_long":
        return {"hmax": round(hmax, 1), "eaves": round(max(0.5, float(kl[0])), 1), "roof": GABLE, "az": azimuth(u, 180)}
    if best == "gable_short":
        return {"hmax": round(hmax, 1), "eaves": round(max(0.5, float(ks[0])), 1), "roof": GABLE, "az": azimuth(v, 180)}
    if best == "hip":
        return {"hmax": round(hmax, 1), "eaves": round(max(0.5, float(kh[0])), 1), "roof": HIP, "az": azimuth(u, 180)}
    # Pultdach: tiefste Seite = Traufe
    across = 1 if abs(kp[1]) > abs(kp[2]) else 0  # Gefälle entlang der langen Achse
    slope, half = (kp[1], hu) if across else (kp[2], hv)
    sign = 1 if slope > 0 else -1
    eaves = float(kp[0] - abs(slope) * half)
    high = (u if across else v) * sign
    return {"hmax": round(hmax, 1), "eaves": round(max(0.5, eaves), 1), "roof": SHED, "az": azimuth(high, 360)}
