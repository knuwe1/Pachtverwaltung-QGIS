#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generator für fünf Icon-Sets der Kommunalen Pachtverwaltung (Designentwurf).

Alle Sets teilen dieselben Piktogramme (48er-Raster) und dieselbe Bildsprache aus dem
Plugin-Icon: das unregelmäßige Flurstück und die gestrichelte gelbe Flurstücksgrenze als
wiederkehrendes Markenzeichen, Abzeichen (Badges) für Aktionen wie Neu/Bearbeiten/Prüfen.
Die Sets unterscheiden sich in Träger, Farbführung und Strichcharakter:

  A  Flurstück  – dunkelgrüne Kachel mit Lime-Rand (Weiterentwicklung des Plugin-Icons)
  B  Feldlinie  – reine Linien-Icons ohne Träger, ruhig und modern
  C  Parzelle   – Piktogramm auf einer unregelmäßigen Flurstücks-„Plakette“
  D  Siegel     – runde Amtsplakette mit gestricheltem Grenzring
  E  Feldmark   – helle Kachel mit dunkler „Grenzstein“-Ecke

Ausgabe: <set>/<icon>.svg (64×64, SVG Tiny 1.2-kompatibel für QtSvg) und vorschau.html.

Im Plugin verwendet wird Set B (Feldlinie). Nach Änderungen übernimmt
    python3 scripts/iconsets/generate_iconsets.py --install B_feldlinie
die Icons nach qgis_plugin/kommunal_pacht/icons/ (das Icon „app“ zusätzlich als Plugin-Icon icon.svg).
"""

import argparse

import math
from pathlib import Path

OUT = Path(__file__).resolve().parent
PLUGIN = OUT.parent.parent / "qgis_plugin" / "kommunal_pacht"
P = [(6, 28), (22, 9), (41, 19), (36, 41), (10, 39)]          # Flurstück (wie im Plugin-Icon)
CUT_A, CUT_B = (15.6, 16.6), (24, 40)                          # gestrichelte Grenze durch das Flurstück


def pts(points):
    return " ".join(f"{x:g},{y:g}" for x, y in points)


# ---------------------------------------------------------------------------
# Grundformen (Rollen: o Linie, oh kräftig, ot fein, f Fläche, s weiche Fläche mit Kontur,
# sf weiche Fläche ohne Kontur, p Papier, pf Papierfalz, t Schrift auf Papier, a Grenze gestrichelt,
# as Akzent durchgezogen, af Akzentfläche, ko Freistellung (Halo), kf Ausstanzung)
# ---------------------------------------------------------------------------
def g(transform, items):
    return [("group", transform, items)]


def ink(items):
    """Inhalte auf Papier: dunkle „Tinte“ statt Hauptfarbe (wichtig für helle Piktogramme auf dunklem Träger)."""
    return [("ink", items)]


def parcel(dashed=True):
    items = [("s", f'<polygon points="{pts(P)}"/>')]
    if dashed:
        items.append(("a", f'<line x1="{CUT_A[0]}" y1="{CUT_A[1]}" x2="{CUT_B[0]}" y2="{CUT_B[1]}"/>'))
    return items


def mini_parcel(x, y, k):
    return g(f"translate({x} {y}) scale({k})", parcel())


def doc(x=11, y=4, w=26, h=38, fold=8, lines=True):
    items = [
        ("p", f'<path d="M{x} {y} H{x + w - fold} L{x + w} {y + fold} V{y + h} H{x} Z"/>'),
        ("pf", f'<path d="M{x + w - fold} {y} V{y + fold} H{x + w} Z"/>'),
    ]
    if lines:
        items += [("t", f'<line x1="{x + 5}" y1="{y + 13}" x2="{x + w - 6}" y2="{y + 13}"/>'),
                  ("t", f'<line x1="{x + 5}" y1="{y + 19}" x2="{x + w - 11}" y2="{y + 19}"/>')]
    return items


def contract(x=11, y=4, w=26, h=38):
    return doc(x, y, w, h) + ink(mini_parcel(x + 4, y + h - 17, 0.36))


def person(x=0, y=0, k=1.0, role="s"):
    return g(f"translate({x} {y}) scale({k})", [
        (role, '<circle cx="20" cy="14" r="7"/>'),
        (role, '<path d="M6 40 C6 30 12 25 20 25 C28 25 34 30 34 40 Z"/>'),
    ])


def bell():
    """Glocke für Erinnerungen (Issue #84)."""
    return [
        ("s", '<path d="M10 34 C13 31 13 27 13 21 C13 13.5 17.5 8.5 24 8.5 C30.5 8.5 35 13.5 35 21 '
              'C35 27 35 31 38 34 Z"/>'),
        ("o", '<line x1="24" y1="4" x2="24" y2="8.5"/>'),
        ("o", '<path d="M19.5 38 A4.5 4.5 0 0 0 28.5 38"/>'),
    ]


def magnifier(inner):
    return [("o", '<circle cx="20" cy="20" r="13"/>'), ("oh", '<line x1="29.5" y1="29.5" x2="41" y2="41"/>')] + inner


def arc_path(cx, cy, r, a0, a1):
    """Bogen von a0 nach a1 (Grad, im Uhrzeigersinn auf dem Bildschirm)."""
    x0, y0 = cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0))
    x1, y1 = cx + r * math.cos(math.radians(a1)), cy + r * math.sin(math.radians(a1))
    large = 1 if (a1 - a0) % 360 > 180 else 0
    return f"M{x0:.2f} {y0:.2f} A{r} {r} 0 {large} 1 {x1:.2f} {y1:.2f}"


def arrow_head(cx, cy, r, a, size=5.5, clockwise=True):
    """Pfeilspitze am Bogenpunkt a, in Bewegungsrichtung."""
    ax, ay = cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
    t = math.radians(a + (90 if clockwise else -90))           # Tangente
    n = math.radians(a)                                         # Normale
    tip = (ax + size * math.cos(t), ay + size * math.sin(t))
    l = (ax + size * 0.75 * math.cos(n), ay + size * 0.75 * math.sin(n))
    rr = (ax - size * 0.75 * math.cos(n), ay - size * 0.75 * math.sin(n))
    return ("f", f'<polygon points="{pts([tip, l, rr])}"/>')


# ---------------------------------------------------------------------------
# Badges (Abzeichen) – werden vom Stil eingefärbt
# ---------------------------------------------------------------------------
def badge_glyph(kind, cx, cy):
    s = 4.6
    if kind == "plus":
        return [f'<line x1="{cx - s}" y1="{cy}" x2="{cx + s}" y2="{cy}"/>', f'<line x1="{cx}" y1="{cy - s}" x2="{cx}" y2="{cy + s}"/>']
    if kind == "check":
        return [f'<polyline points="{pts([(cx - 4.6, cy + 0.2), (cx - 1.4, cy + 3.4), (cx + 4.8, cy - 3.6)])}"/>']
    if kind == "x":
        return [f'<line x1="{cx - 3.8}" y1="{cy - 3.8}" x2="{cx + 3.8}" y2="{cy + 3.8}"/>',
                f'<line x1="{cx - 3.8}" y1="{cy + 3.8}" x2="{cx + 3.8}" y2="{cy - 3.8}"/>']
    if kind == "pencil":
        return [f'<line x1="{cx - 4.2}" y1="{cy + 4.2}" x2="{cx + 3.6}" y2="{cy - 3.6}"/>',
                f'<line x1="{cx - 4.6}" y1="{cy + 4.6}" x2="{cx - 2.4}" y2="{cy + 4.6}"/>']
    if kind == "down":
        return [f'<line x1="{cx}" y1="{cy - 5}" x2="{cx}" y2="{cy + 3.4}"/>',
                f'<polyline points="{pts([(cx - 3.8, cy - 0.2), (cx, cy + 3.6), (cx + 3.8, cy - 0.2)])}"/>']
    if kind == "in":
        return [f'<line x1="{cx + 4.4}" y1="{cy - 4.4}" x2="{cx - 3}" y2="{cy + 3}"/>',
                f'<polyline points="{pts([(cx - 3.2, cy - 2.2), (cx - 3.2, cy + 3.2), (cx + 2.2, cy + 3.2)])}"/>']
    if kind == "out":
        return [f'<line x1="{cx - 4}" y1="{cy + 4}" x2="{cx + 3.6}" y2="{cy - 3.6}"/>',
                f'<polyline points="{pts([(cx - 1.4, cy - 3.8), (cx + 3.8, cy - 3.8), (cx + 3.8, cy + 1.4)])}"/>']
    if kind == "swap":
        return [f'<polyline points="{pts([(cx - 4.6, cy - 2.4), (cx + 4.6, cy - 2.4), (cx + 2.2, cy - 4.8)])}"/>',
                f'<polyline points="{pts([(cx + 4.6, cy + 2.4), (cx - 4.6, cy + 2.4), (cx - 2.2, cy + 4.8)])}"/>']
    if kind == "sync":
        return [f'<path d="{arc_path(cx, cy, 4.4, 200, 470)}"/>',
                f'<polyline points="{pts([(cx - 0.6, cy - 6.6), (cx + 1.6, cy - 4.4), (cx - 0.6, cy - 2.2)])}"/>']
    if kind == "merge":
        return [f'<polyline points="{pts([(cx - 4.8, cy - 4.4), (cx - 0.6, cy), (cx - 4.8, cy + 4.4)])}"/>',
                f'<line x1="{cx - 0.6}" y1="{cy}" x2="{cx + 4.8}" y2="{cy}"/>',
                f'<polyline points="{pts([(cx + 2.4, cy - 2.4), (cx + 4.8, cy), (cx + 2.4, cy + 2.4)])}"/>']
    if kind == "gear":
        zaehne = [f'<line x1="{cx + 2.9 * math.cos(math.radians(a)):.2f}" y1="{cy + 2.9 * math.sin(math.radians(a)):.2f}" '
                  f'x2="{cx + 5.4 * math.cos(math.radians(a)):.2f}" y2="{cy + 5.4 * math.sin(math.radians(a)):.2f}"/>'
                  for a in range(0, 360, 60)]
        return [f'<circle cx="{cx}" cy="{cy}" r="2.9"/>'] + zaehne
    if kind == "help":  # Fragezeichen (Hilfe, Issue #121)
        return [f'<path d="M{cx - 2.9} {cy - 2.3} A2.9 2.9 0 1 1 {cx + 0.9} {cy + 0.4} C{cx} {cy + 0.9} {cx} {cy + 1.4} '
                f'{cx} {cy + 2.1}"/>', f'<circle cx="{cx}" cy="{cy + 4.6}" r="0.4"/>']
    if kind == "split":  # Schnitt mit Pfeilen nach außen (Flurstück aufteilen, Issue #135)
        return [f'<line x1="{cx}" y1="{cy - 5}" x2="{cx}" y2="{cy + 5}"/>',
                f'<polyline points="{pts([(cx - 2.2, cy - 2.2), (cx - 4.8, cy), (cx - 2.2, cy + 2.2)])}"/>',
                f'<polyline points="{pts([(cx + 2.2, cy - 2.2), (cx + 4.8, cy), (cx + 2.2, cy + 2.2)])}"/>']
    if kind == "spark":  # Stern (Neuerungen, Issue #121)
        return [f'<line x1="{cx}" y1="{cy - 5}" x2="{cx}" y2="{cy + 5}"/>',
                f'<line x1="{cx - 5}" y1="{cy}" x2="{cx + 5}" y2="{cy}"/>',
                f'<line x1="{cx - 3.2}" y1="{cy - 3.2}" x2="{cx + 3.2}" y2="{cy + 3.2}"/>',
                f'<line x1="{cx - 3.2}" y1="{cy + 3.2}" x2="{cx + 3.2}" y2="{cy - 3.2}"/>']
    if kind == "copy":  # zwei versetzte Blätter (Vertrag kopieren)
        return [f'<path d="M{cx - 4.8} {cy - 1.4} V{cy + 4.8} H{cx + 1.4}"/>',
                f'<rect x="{cx - 2.4}" y="{cy - 4.8}" width="7.2" height="7.2" rx="0.8"/>']
    raise ValueError(kind)


# ---------------------------------------------------------------------------
# Piktogramme (48er-Raster)
# ---------------------------------------------------------------------------
LOT1 = [(6, 28), CUT_A, CUT_B, (10, 39)]
LOT2 = [CUT_A, (22, 9), (41, 19), (36, 41), CUT_B]
M = [(5, 10), (24, 6), (43, 12), (6, 26), (22, 24), (42, 28), (4, 42), (25, 43), (44, 40)]

ICONS = {
    # id: (Titel, Funktion, Elemente, Badge)
    "app": ("Pachtverwaltung", "Plugin / Navigator anzeigen", parcel(), ("check", "tr")),
    "details": ("Vertragsdetails", "Detailbereich ein-/ausblenden", [
        ("o", '<rect x="5" y="8" width="38" height="32" rx="3"/>'),
        ("sf", '<rect x="6.5" y="27" width="35" height="11.5"/>'),
        ("o", '<line x1="5" y1="27" x2="43" y2="27"/>'),
        ("ot", '<line x1="11" y1="15" x2="30" y2="15"/>'),
        ("ot", '<line x1="11" y1="20" x2="24" y2="20"/>'),
        ("a", '<line x1="11" y1="33" x2="37" y2="33"/>'),
    ], None),
    "datenmodus": ("Datenmodus", "Tabellen und Detailbereich vergrößern", [
        ("f", '<path d="M5 11 a3 3 0 0 1 3 -3 H40 a3 3 0 0 1 3 3 V16 H5 Z"/>'),
        ("o", '<rect x="5" y="8" width="38" height="32" rx="3"/>'),
        ("ot", '<line x1="5" y1="24" x2="43" y2="24"/>'),
        ("ot", '<line x1="5" y1="32" x2="43" y2="32"/>'),
        ("ot", '<line x1="18" y1="16" x2="18" y2="40"/>'),
        ("ot", '<line x1="31" y1="16" x2="31" y2="40"/>'),
    ], None),
    "aktualisieren": ("Aktualisieren", "Daten neu laden", [
        ("o", f'<path d="{arc_path(24, 24, 16, 200, 330)}"/>'), arrow_head(24, 24, 16, 330),
        ("o", f'<path d="{arc_path(24, 24, 16, 20, 150)}"/>'), arrow_head(24, 24, 16, 150),
    ] + mini_parcel(12.8, 12.6, 0.48), None),
    "layer_laden": ("GIS-Layer laden", "Fachschalen-Layer ins Projekt laden", [
        ("o", f'<polyline points="{pts([(6, 31), (24, 40), (42, 31)])}"/>'),
        ("o", f'<polyline points="{pts([(6, 24), (24, 33), (42, 24)])}"/>'),
        ("s", f'<polygon points="{pts([(24, 6), (42, 15), (24, 24), (6, 15)])}"/>'),
        ("a", '<line x1="15" y1="10.5" x2="33" y2="19.5"/>'),
    ], ("plus", "br")),
    "karte_klicken": ("Vertrag in Karte klicken", "Kartenwerkzeug: Flurstück anklicken", [
        ("group", "translate(-2 -2) scale(0.8)", parcel()),
        ("ko", '<polygon points="22,18 22,43 28.5,37 33.5,46.5 38,44.5 33,35 41.5,35"/>'),
        ("f", '<polygon points="22,18 22,43 28.5,37 33.5,46.5 38,44.5 33,35 41.5,35"/>'),
    ], None),
    "aus_auswahl": ("Vertrag aus Kartenauswahl", "Vertrag zum ausgewählten Objekt öffnen", [
        ("a", '<rect x="5" y="7" width="38" height="34"/>'),
        ("f", '<rect x="2.5" y="4.5" width="5" height="5"/>'), ("f", '<rect x="40.5" y="4.5" width="5" height="5"/>'),
        ("f", '<rect x="2.5" y="38.5" width="5" height="5"/>'), ("f", '<rect x="40.5" y="38.5" width="5" height="5"/>'),
        ("group", "translate(8.5 9) scale(0.65)", parcel(dashed=False)),
    ], None),
    "auswahl_aufheben": ("Auswahl aufheben", "Alle Auswahlen in Karte und Navigator aufheben", [
        ("a", '<rect x="5" y="7" width="38" height="34"/>'),
        ("f", '<rect x="2.5" y="4.5" width="5" height="5"/>'), ("f", '<rect x="40.5" y="4.5" width="5" height="5"/>'),
        ("f", '<rect x="2.5" y="38.5" width="5" height="5"/>'), ("f", '<rect x="40.5" y="38.5" width="5" height="5"/>'),
        ("group", "translate(8.5 9) scale(0.65)", parcel(dashed=False)),
    ], ("x", "br")),
    "hilfe": ("Handbuch", "Bedienungsanleitung im Hilfefenster", doc(), ("help", "br")),
    "hilfe_neu": ("Was ist neu", "Neuerungen der installierten Version", doc(), ("spark", "br")),
    "vertrag_neu": ("Neuer Vertrag", "Pachtvertrag anlegen", contract(), ("plus", "br")),
    "vertrag_bearbeiten": ("Vertrag bearbeiten", "Pachtvertrag ändern", contract(), ("pencil", "br")),
    "zoom_vertrag": ("Auf Vertrag zoomen", "Karte auf alle Flächen des Vertrags", magnifier(
        g("translate(12.5 9.5) scale(0.55)", doc(lines=True))), None),
    "paechter_neu": ("Neuer Pächter", "Vertragspartei anlegen", person(4, 2), ("plus", "br")),
    "flaeche_neu": ("Pachtfläche hinzufügen", "Voll- oder Teilfläche aus ALKIS", parcel(), ("plus", "br")),
    "flaeche_verschmelzen": ("Pachtlose verschmelzen", "Angrenzende Lose zu einem Los", parcel(), ("merge", "br")),
    "raeumliche_abfrage": ("Räumliche Abfrage", "Pachtflächen in/nahe Gebieten eines Layers", magnifier(
        g("translate(12.5 9.5) scale(0.55)", parcel())), None),
    "flurstueck_aufteilen": ("Flurstück aufteilen", "Flurstück in Teile zerlegen, je Teil ein Los", parcel(),
                             ("split", "br")),
    "flaeche_bearbeiten": ("Pachtfläche bearbeiten", "Umriss nachjustieren oder neu zuschneiden", parcel(),
                           ("pencil", "br")),
    "flaeche_beenden": ("Pachtfläche beenden", "Los beenden (bleibt erhalten, zählt nicht mehr)", parcel(),
                        ("x", "br")),
    "flaeche_reaktivieren": ("Pachtfläche wieder aktivieren", "Beendetes Los wieder aktivieren", parcel(),
                             ("check", "br")),
    "lageplan": ("Lageplan erzeugen", "DIN-A4-Lageplan als Dokument", [
        ("p", '<rect x="4" y="8" width="40" height="32" rx="2"/>'),
    ] + ink([
        ("group", "translate(7 12) scale(0.52)", parcel()),
        ("f", '<rect x="30" y="30" width="11" height="7" rx="0.8"/>'),
        ("f", '<polygon points="37,11 39.8,19.5 37,17.8 34.2,19.5"/>'),
    ]), None),
    "vertragstext": ("Vertragstext", "Vertrag aus Vorlage und Textbausteinen", doc(), ("pencil", "br")),
    "vertragsscan": ("Vertragsscan einlesen", "Papiervertrag (PDF) auslesen", [
        ("o", '<polyline points="4,11 4,4 11,4"/>'), ("o", '<polyline points="37,4 44,4 44,11"/>'),
        ("o", '<polyline points="4,37 4,44 11,44"/>'), ("o", '<polyline points="37,44 44,44 44,37"/>'),
    ] + doc(13, 9, 22, 30, 7) + [("ko", '<line x1="7" y1="27" x2="41" y2="27"/>'),
                                   ("as", '<line x1="7" y1="27" x2="41" y2="27"/>')], None),
    "zoom_flaeche": ("Auf Pachtlos zoomen", "Karte auf die gewählte Fläche", magnifier(
        g("translate(9.5 9.8) scale(0.58)", parcel())), None),
    "fortfuehrung": ("Fortführungs-Assistent", "Katasterfortführungen übernehmen", [
        ("s", f'<polygon points="{pts(LOT1)}"/>'), ("o", f'<polygon points="{pts(LOT2)}"/>'),
        ("a", f'<line x1="{CUT_A[0]}" y1="{CUT_A[1]}" x2="{CUT_B[0]}" y2="{CUT_B[1]}"/>'),
    ], ("sync", "br")),
    "alkis_filter": ("ALKIS-Filterregeln", "Flurstücke nach Regeln filtern", [
        ("s", '<path d="M6 8 H42 L28 25 V39 L20 43 V25 Z"/>'),
        ("a", '<line x1="12" y1="13.5" x2="36" y2="13.5"/>'),
    ], None),
    "import_tabelle": ("Import aus Excel/ODS/CSV", "Bestandslisten einlesen", [
        ("p", '<rect x="6" y="5" width="30" height="37" rx="2"/>'),
        ("sf", '<rect x="7.3" y="6.3" width="27.4" height="7.2"/>'),
        ("t", '<line x1="6" y1="13.5" x2="36" y2="13.5"/>'), ("t", '<line x1="6" y1="21.5" x2="36" y2="21.5"/>'),
        ("t", '<line x1="6" y1="29.5" x2="36" y2="29.5"/>'), ("t", '<line x1="16" y1="6" x2="16" y2="41"/>'),
        ("t", '<line x1="26" y1="6" x2="26" y2="41"/>'),
    ], ("in", "br")),
    "sicherung": ("Sicherung / Transfer", "GeoPackage exportieren und einspielen", [
        ("s", f'<polygon points="{pts([(24, 5), (41, 13), (24, 21), (7, 13)])}"/>'),
        ("o", f'<polygon points="{pts([(7, 13), (24, 21), (24, 42), (7, 34)])}"/>'),
        ("o", f'<polygon points="{pts([(24, 21), (41, 13), (41, 34), (24, 42)])}"/>'),
        ("a", '<line x1="15.5" y1="9" x2="32.5" y2="17"/>'),
    ], ("swap", "br")),
    "stammdaten": ("Stammdaten", "Ersteller, Dokumentablage, Texterkennung", [
        ("p", '<path d="M5 15 a3 3 0 0 1 3 -3 H9 V8 a2 2 0 0 1 2 -2 H20 a2 2 0 0 1 2 2 V12 H40 a3 3 0 0 1 3 3 V37 a3 3 0 0 1 -3 3 H8 a3 3 0 0 1 -3 -3 Z"/>'),
    ] + ink([
        ("group", "translate(9 17) scale(0.38)", [("s", '<circle cx="20" cy="14" r="7"/>'),
                                                  ("s", '<path d="M6 40 C6 30 12 25 20 25 C28 25 34 30 34 40 Z"/>')]),
        ("t", '<line x1="25" y1="21" x2="37" y2="21"/>'), ("t", '<line x1="25" y1="27" x2="34" y2="27"/>'),
        ("a", '<line x1="10" y1="34" x2="37" y2="34"/>'),
    ]), None),
    "datenbank": ("Datenbankverbindung", "PostGIS-Verbindung einrichten", [
        ("o", '<path d="M7 11 V35 A15 5.5 0 0 0 37 35 V11"/>'),
        ("o", '<path d="M7 23 A15 5.5 0 0 0 37 23"/>'),
        ("s", '<ellipse cx="22" cy="11" rx="15" ry="5.5"/>'),
    ], ("gear", "br")),
    "vertraege_zusammen": ("Verträge zusammenführen", "Einzeln erfasste Verträge vereinen",
                           doc(17, 3, 24, 32, 7, lines=False) + contract(8, 10, 24, 34), ("merge", "br")),
    "vertrag_kopieren": ("Vertrag kopieren", "Folgevertrag oder viele gleichartige Verträge erstellen",
                         doc(17, 3, 24, 32, 7, lines=False) + contract(8, 10, 24, 34), ("copy", "br")),
    "vertrag_loeschen": ("Vertrag löschen", "Vertrag ohne Flächen und Dokumente löschen", contract(), ("x", "br")),
    "ordner_import": ("Dokumentenordner verarbeiten", "PDF-Dokumente eines Ordners klassifizieren und ablegen",
                      doc(17, 3, 24, 32, 7, lines=False) + doc(8, 10, 24, 34, 7), ("down", "br")),
    "dokument_pruefung": ("Dokumente der Verträge prüfen", "Abgelegte Dokumente erneut lesen und vergleichen",
                          doc(17, 3, 24, 32, 7, lines=False) + doc(8, 10, 24, 34, 7), ("check", "br")),
    "tab_vertraege": ("Verträge", "Navigator-Tab", doc(17, 3, 24, 32, 7, lines=False) + contract(8, 10, 24, 34), None),
    "tab_paechter": ("Pächter", "Navigator-Tab", person(16, 0, 0.82, "o") + person(2, 6, 0.95), None),
    "tab_flurstuecke": ("Flurstücke", "Navigator-Tab", [
        ("s", f'<polygon points="{pts([M[0], M[1], M[4], M[3]])}"/>'),
        ("o", f'<polygon points="{pts([M[1], M[2], M[5], M[4]])}"/>'),
        ("o", f'<polygon points="{pts([M[3], M[4], M[7], M[6]])}"/>'),
        ("s", f'<polygon points="{pts([M[4], M[5], M[8], M[7]])}"/>'),
        ("a", f'<line x1="{M[4][0]}" y1="{M[4][1]}" x2="{M[7][0]}" y2="{M[7][1]}"/>'),
    ], None),
    "tab_aufgaben": ("Aufgaben", "Fortführungen und Fristen", [
        ("af", '<path d="M24 5 L44.5 41 H3.5 Z"/>'),
        ("th", '<line x1="24" y1="17" x2="24" y2="28"/>'),
        ("tf", '<circle cx="24" cy="34.5" r="2.4"/>'),
    ], None),
    "tab_uebersicht": ("Übersicht", "Detail-Tab", [
        ("p", '<rect x="5" y="8" width="38" height="32" rx="3"/>'),
    ] + ink([
        ("f", '<circle cx="16" cy="20" r="6.5"/>'),
        ("kf", '<rect x="14.9" y="18.6" width="2.2" height="6" rx="0.6"/>'),
        ("kf", '<circle cx="16" cy="16.3" r="1.3"/>'),
        ("t", '<line x1="27" y1="17" x2="37" y2="17"/>'), ("t", '<line x1="27" y1="23" x2="34" y2="23"/>'),
        ("a", '<line x1="10" y1="32" x2="38" y2="32"/>'),
    ]), None),
    "tab_flaechen": ("Pachtflächen", "Detail-Tab (Pachtlose)", [
        ("s", f'<polygon points="{pts(LOT1)}"/>'), ("s", f'<polygon points="{pts(LOT2)}"/>'),
        ("a", f'<line x1="{CUT_A[0]}" y1="{CUT_A[1]}" x2="{CUT_B[0]}" y2="{CUT_B[1]}"/>'),
        ("f", '<circle cx="11" cy="32" r="2.2"/>'), ("f", '<circle cx="29" cy="25" r="2.2"/>'),
    ], None),
    "tab_dokumente": ("Dokumente", "Detail-Tab", doc(10, 6, 28, 38, 8) + [
        ("ko", '<path d="M19 18 V7 a3.2 3.2 0 0 1 6.4 0 V20 a1.8 1.8 0 0 1 -3.6 0 V10"/>'),
        ("as", '<path d="M19 18 V7 a3.2 3.2 0 0 1 6.4 0 V20 a1.8 1.8 0 0 1 -3.6 0 V10"/>'),
    ], None),
    "tab_erinnerungen": ("Erinnerungen", "Detail-Tab (Fristen und Wiedervorlagen)", bell(), None),
    "erinnerung_neu": ("Erinnerung anlegen", "Neue Erinnerung am Vertrag", bell(), ("plus", "br")),
    "erinnerung_bearbeiten": ("Erinnerung bearbeiten", "Betreff, Fälligkeit, Wiederholung", bell(), ("pencil", "br")),
    "erinnerung_erledigt": ("Erinnerung erledigt", "Als erledigt markieren", bell(), ("check", "br")),
    "erinnerung_wiedervorlage": ("Wiedervorlage", "Fälligkeit verschieben", bell(), ("sync", "br")),
    "tab_historie": ("Historie", "Detail-Tab (Fortführungen)", [
        ("o", f'<path d="{arc_path(24, 24, 17, 215, 505)}"/>'), arrow_head(24, 24, 17, 215, clockwise=False),
        ("sf", '<circle cx="24" cy="24" r="11"/>'),
        ("o", '<polyline points="24,15 24,24 31,28"/>'),
    ], None),
    "dok_oeffnen": ("Dokument öffnen", "Im Standardprogramm anzeigen", doc(), ("out", "br")),
    "dok_speichern": ("Speichern unter", "Dokument exportieren", doc(), ("down", "br")),
    "dok_loeschen": ("Löschen", "Dokument entfernen", [
        ("o", '<line x1="7" y1="11" x2="41" y2="11"/>'),
        ("o", '<path d="M18.5 11 V7 a1.5 1.5 0 0 1 1.5 -1.5 H28 a1.5 1.5 0 0 1 1.5 1.5 V11"/>'),
        ("s", '<path d="M10.5 11 L13 42 H35 L37.5 11"/>'),
        ("ot", '<line x1="20" y1="18" x2="20.5" y2="35"/>'), ("ot", '<line x1="28" y1="18" x2="27.5" y2="35"/>'),
    ], None),
    "dok_aktiv": ("Als aktive Version", "Vertragsscan-Version aktivieren", doc(), ("check", "br")),
    "dok_neu": ("Dokument hinzufügen", "Sonstiges Dokument an den Vertrag hängen", doc(), ("plus", "br")),
    "dok_bearbeiten": ("Angaben ändern", "Bezeichnung, Datum, Bemerkung", doc(), ("pencil", "br")),
}


# ---------------------------------------------------------------------------
# Stile
# ---------------------------------------------------------------------------
DUNKEL, LIME, HELL, GELB, WEISS = "#1e5631", "#a4de02", "#76ba1b", "#ffdd00", "#ffffff"

STYLES = {
    "A_flurstueck": dict(
        titel="A · Flurstück", text="Dunkelgrüne Kachel mit Lime-Rand – die konsequente Weiterentwicklung des "
        "Plugin-Icons. Weiße Piktogramme, hellgrüne Flächen, gelbe Grenzlinie. Hoher Wiedererkennungswert in der Toolbar.",
        defs='<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2a7444"/>'
             '<stop offset="1" stop-color="#174a29"/></linearGradient>',
        bg='<rect x="4" y="4" width="56" height="56" rx="11" fill="url(#bg)" stroke="#a4de02" stroke-width="3"/>'
           '<path d="M8 22 V16 a9 9 0 0 1 9 -9 H47" fill="none" stroke="#ffffff" stroke-opacity="0.18" stroke-width="1.6" stroke-linecap="round"/>',
        box=(13, 13, 38), sw=2.7, main=WEISS, soft=HELL, soft_op=0.75, accent=GELB, accent_fill=GELB,
        accent_stroke=GELB, knock="#1d5530", paper=WEISS, fold="#cfe7a9", text_c=DUNKEL,
        badge_bg=WEISS, badge_fg=DUNKEL, badge_ring="#1d5530", badge_pos=None),
    "B_feldlinie": dict(
        titel="B · Feldlinie", text="Reine Linien-Icons ohne Träger, kräftiger runder Strich in Dunkelgrün, "
        "Flächen in Lime. Wirkt modern und ruhig, fügt sich nahtlos zwischen die QGIS-Standardsymbole ein.",
        defs="", bg="", box=(3, 3, 58), sw=3.2, main="#2f8a43", soft=LIME, soft_op=0.6, accent="#e8a800",
        accent_fill="#ffd21f", accent_stroke="#2f8a43", knock=WEISS, paper=WEISS, fold="#d8efb0", text_c="#2f8a43",
        badge_bg="#2f8a43", badge_fg=WEISS, badge_ring=WEISS, badge_pos=None),
    "C_parzelle": dict(
        titel="C · Parzelle", text="Jedes Piktogramm liegt auf einer unregelmäßigen Flurstücks-Plakette mit "
        "gestrichelter Grenze – die Fachlichkeit (Kataster) ist in jedem einzelnen Icon sichtbar. Eigenständig und unverwechselbar.",
        defs='<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#eef8de"/>'
             '<stop offset="1" stop-color="#cfe8a6"/></linearGradient>',
        bg='<polygon points="7,15 31,4 59,13 60,49 35,60 4,51" fill="url(#bg)" stroke="#76ba1b" stroke-width="2.4" stroke-linejoin="round"/>'
           '<polygon points="11,17.5 31,8.5 55,16 55.5,46.5 34.5,55.5 8.5,48" fill="none" stroke="#e0a400" stroke-width="1.1" stroke-dasharray="2.6,2.4" stroke-linejoin="round"/>',
        box=(14, 14, 36), sw=2.6, main=DUNKEL, soft=HELL, soft_op=0.7, accent="#d98e00", accent_fill="#ffd21f",
        accent_stroke=DUNKEL, knock="#e3f1cd", paper=WEISS, fold="#cfe7a9", text_c=DUNKEL,
        badge_bg=DUNKEL, badge_fg=WEISS, badge_ring="#e3f1cd", badge_pos=None),
    "D_siegel": dict(
        titel="D · Siegel", text="Runde Plakette wie ein Amtssiegel, Lime-Ring und innerer gestrichelter Grenzring. "
        "Wirkt hoheitlich und seriös – passend zu einer kommunalen Fachanwendung.",
        defs='<radialGradient id="bg" cx="0.35" cy="0.3" r="0.8"><stop offset="0" stop-color="#2e7a48"/>'
             '<stop offset="1" stop-color="#143f24"/></radialGradient>',
        bg='<circle cx="32" cy="32" r="28.5" fill="url(#bg)" stroke="#a4de02" stroke-width="3"/>'
           '<circle cx="32" cy="32" r="24.3" fill="none" stroke="#ffdd00" stroke-opacity="0.85" stroke-width="1" stroke-dasharray="2.2,2.2"/>',
        box=(15, 15, 34), sw=2.6, main=WEISS, soft=HELL, soft_op=0.8, accent=GELB, accent_fill=GELB,
        accent_stroke=GELB, knock="#1b5130", paper=WEISS, fold="#cfe7a9", text_c=DUNKEL,
        badge_bg=LIME, badge_fg=DUNKEL, badge_ring="#1b5130", badge_pos=None),
    "E_feldmark": dict(
        titel="E · Feldmark", text="Helle Kachel mit dunkelgrüner Ecke und gelbem „Grenzstein“. Freundlich und "
        "leicht, gut lesbar auf hellen und dunklen QGIS-Themes; das Ecksignet hält das Set zusammen.",
        defs='<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fbfdf7"/>'
             '<stop offset="1" stop-color="#e9f4d9"/></linearGradient>',
        bg='<rect x="4" y="4" width="56" height="56" rx="9" fill="url(#bg)" stroke="#76ba1b" stroke-width="2"/>'
           '<path d="M42 4 H51 a9 9 0 0 1 9 9 V22 Z" fill="#1e5631"/>'
           '<circle cx="53" cy="11" r="2.6" fill="#ffdd00"/>',
        box=(10, 13, 38), sw=2.7, main=DUNKEL, soft=LIME, soft_op=0.6, accent="#d98e00", accent_fill="#ffd21f",
        accent_stroke=DUNKEL, knock="#f1f8e6", paper=WEISS, fold="#d8efb0", text_c=DUNKEL,
        badge_bg=DUNKEL, badge_fg=WEISS, badge_ring="#f1f8e6", badge_pos="br"),
}


def render(icon_id: str, style: dict) -> str:
    _, _, items, badge = ICONS[icon_id]
    x0, y0, size = style["box"]
    k = size / 48.0
    sw = style["sw"] / k                                         # Strichstärke im 48er-Raster

    def attrs(role, local_k, tinte=False):
        w = sw / local_k
        m, s = (style["text_c"] if tinte else style["main"]), style["soft"]
        accent = "#d98e00" if tinte else style["accent"]
        knock = style["paper"] if tinte else style["knock"]
        rund = 'stroke-linecap="round" stroke-linejoin="round"'
        return {
            "o": f'fill="none" stroke="{m}" stroke-width="{w:.2f}" {rund}',
            "oh": f'fill="none" stroke="{m}" stroke-width="{w * 1.55:.2f}" {rund}',
            "ot": f'fill="none" stroke="{m}" stroke-width="{w * 0.7:.2f}" {rund}',
            "f": f'fill="{m}" stroke="{m}" stroke-width="{w * 0.5:.2f}" {rund}',
            "s": f'fill="{s}" fill-opacity="{style["soft_op"]}" stroke="{m}" stroke-width="{w:.2f}" {rund}',
            "sf": f'fill="{s}" fill-opacity="{style["soft_op"]}" stroke="none"',
            "p": f'fill="{style["paper"]}" stroke="{m}" stroke-width="{w:.2f}" {rund}',
            "pf": f'fill="{style["fold"]}" stroke="{m}" stroke-width="{w:.2f}" {rund}',
            "t": f'fill="none" stroke="{style["text_c"]}" stroke-width="{w * 0.62:.2f}" {rund}',
            "th": f'fill="none" stroke="{style["text_c"]}" stroke-width="{w * 1.3:.2f}" {rund}',
            "tf": f'fill="{style["text_c"]}" stroke="none"',
            "a": f'fill="none" stroke="{accent}" stroke-width="{w * 0.85:.2f}" stroke-dasharray="{w * 1.25:.2f},{w * 1.05:.2f}" stroke-linecap="butt"',
            "as": f'fill="none" stroke="{accent}" stroke-width="{w * 0.95:.2f}" {rund}',
            "af": f'fill="{style["accent_fill"]}" stroke="{style["accent_stroke"]}" stroke-width="{w:.2f}" {rund}',
            "ko": f'fill="{knock}" stroke="{knock}" stroke-width="{w * 2.2:.2f}" {rund}',
            "kf": f'fill="{knock}" stroke="none"',
        }[role]

    def emit(elems, local_k=1.0, tinte=False):
        out = []
        for e in elems:
            if e[0] == "group":
                _, transform, inner = e
                scale = float(transform.split("scale(")[1].rstrip(")")) if "scale(" in transform else 1.0
                out.append(f'<g transform="{transform}">' + "".join(emit(inner, local_k * scale, tinte)) + "</g>")
            elif e[0] == "ink":
                out.extend(emit(e[1], local_k, True))
            else:
                role, snippet = e
                out.append(snippet.replace("/>", f" {attrs(role, local_k, tinte)}/>", 1))
        return out

    body = "".join(emit(items))
    if badge:
        kind, pos = badge
        pos = style["badge_pos"] or pos
        cx, cy, r = (38.5, 9.5, 9.0) if pos == "tr" else (37.5, 37.5, 9.6)
        body += (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{style["badge_bg"]}" stroke="{style["badge_ring"]}" '
                 f'stroke-width="{sw * 0.95:.2f}"/>')
        for glyph in badge_glyph(kind, cx, cy):
            body += glyph.replace("/>", f' fill="none" stroke="{style["badge_fg"]}" stroke-width="{sw * 0.82:.2f}" '
                                        'stroke-linecap="round" stroke-linejoin="round"/>', 1)
    defs = f"<defs>{style['defs']}</defs>" if style["defs"] else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
            f'{defs}{style["bg"]}<g transform="translate({x0} {y0}) scale({k:.4f})">{body}</g></svg>\n')


def vorschau(sets: dict[str, dict[str, str]]) -> str:
    karten = []
    for sid, style in STYLES.items():
        zellen = "".join(
            f'<figure title="{ICONS[i][1]}"><div class="big">{svg}</div>'
            f'<div class="small"><span class="l">{svg}</span><span class="d">{svg}</span></div>'
            f'<figcaption>{ICONS[i][0]}</figcaption></figure>'
            for i, svg in sets[sid].items()
        )
        leiste = "".join(f'<span>{sets[sid][i]}</span>' for i in TOOLBAR)
        karten.append(
            f'<section id="{sid}"><header><h2>{style["titel"]}</h2><p>{style["text"]}</p></header>'
            f'<div class="toolbar"><b>Toolbar 24 px</b><div class="tb light">{leiste}</div>'
            f'<div class="tb dark">{leiste}</div></div><div class="grid">{zellen}</div></section>'
        )
    nav = " ".join(f'<a href="#{sid}">{s["titel"]}</a>' for sid, s in STYLES.items())
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Icon-Sets Pachtverwaltung</title>
<style>
:root{{--bg:#f6f7f4;--card:#fff;--ink:#1d2a20;--muted:#5c6b60;--line:#dfe5da}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151a16;--card:#1d241f;--ink:#e8efe9;--muted:#9fb0a3;--line:#2c362f}}}}
body{{margin:0;font:15px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--ink)}}
main{{max-width:1180px;margin:0 auto;padding:24px 16px 64px}} h1{{margin:0 0 4px}} nav{{position:sticky;top:0;z-index:2;background:var(--bg);padding:10px 0;border-bottom:1px solid var(--line)}}
nav a{{margin-right:14px;color:inherit;font-weight:600;text-decoration:none}}
section{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px;margin:22px 0}}
header h2{{margin:0}} header p{{margin:4px 0 14px;color:var(--muted);max-width:820px}}
.toolbar{{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:16px}}
.tb{{display:flex;gap:6px;padding:6px 8px;border-radius:6px;flex-wrap:wrap}} .tb span svg{{width:24px;height:24px;display:block}}
.light{{background:#eceeea;border:1px solid #d3d7d0}} .dark{{background:#2b2f2c;border:1px solid #3c423e}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(128px,1fr));gap:12px}}
figure{{margin:0;padding:10px 6px;border-radius:10px;text-align:center;border:1px solid var(--line)}}
.big svg{{width:64px;height:64px}} .small{{display:flex;justify-content:center;gap:6px;margin:4px 0}}
.small span{{padding:4px;border-radius:4px;line-height:0}} .small svg{{width:24px;height:24px}}
.l{{background:#eceeea}} .d{{background:#2b2f2c}} figcaption{{font-size:12.5px;color:var(--muted)}}
</style></head><body><main><h1>Icon-Sets · Kommunale Pachtverwaltung</h1>
<p>Fünf Entwürfe mit denselben 33 Piktogrammen. Je Icon: 64 px sowie 24 px auf hellem und dunklem QGIS-Theme.
Verbindendes Markenzeichen aller Sets ist die gestrichelte gelbe Flurstücksgrenze aus dem Plugin-Icon.</p>
<nav>{nav}</nav>{''.join(karten)}</main></body></html>
"""


TOOLBAR = ["app", "details", "datenmodus", "karte_klicken", "aus_auswahl", "zoom_vertrag", "layer_laden",
           "alkis_filter", "aktualisieren", "vertrag_neu", "flaeche_neu", "lageplan", "vertragsscan", "fortfuehrung"]


def install(sid: str) -> None:
    """Set ins Plugin übernehmen (ohne Vorschau-Dateien)."""
    ziel = PLUGIN / "icons"
    ziel.mkdir(exist_ok=True)
    for icon_id in ICONS:
        (ziel / f"{icon_id}.svg").write_text(render(icon_id, STYLES[sid]), encoding="utf-8")
    (PLUGIN / "icon.svg").write_text(render("app", STYLES[sid]), encoding="utf-8")
    print(f"{STYLES[sid]['titel']}: {len(ICONS)} Icons -> {ziel}")


def main():
    parser = argparse.ArgumentParser(description="Icon-Sets erzeugen bzw. ein Set ins Plugin übernehmen")
    parser.add_argument("--install", choices=sorted(STYLES), help="Set nach qgis_plugin/kommunal_pacht/icons übernehmen")
    args = parser.parse_args()
    if args.install:
        install(args.install)
        return
    sets = {}
    for sid, style in STYLES.items():
        ordner = OUT / sid
        ordner.mkdir(exist_ok=True)
        sets[sid] = {}
        for icon_id in ICONS:
            svg = render(icon_id, style)
            (ordner / f"{icon_id}.svg").write_text(svg, encoding="utf-8")
            # eindeutige Verlaufs-IDs je Set, da die Vorschau alle Sets in einer Seite einbettet
            sets[sid][icon_id] = svg.replace('id="bg"', f'id="bg_{sid}"').replace("url(#bg)", f"url(#bg_{sid})")
    (OUT / "vorschau.html").write_text(vorschau(sets), encoding="utf-8")
    print(f"{len(STYLES)} Sets × {len(ICONS)} Icons -> {OUT}")


if __name__ == "__main__":
    main()
