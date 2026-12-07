# -*- coding: utf-8 -*-
"""
Geometrie für das Erzeugen von Teilflächen eines Flurstücks (Issue #59) – ohne Oberfläche:
- Abschneiden: Das Flurstück wird entlang einer Linie geteilt, die außen beginnt und außen endet.
- Ausschneiden / frei zeichnen: Eine geschlossene Fläche wird auf das Flurstück zugeschnitten.
Statt des ganzen Flurstücks wird die Ausgangsfläche übergeben (ganzes ungeteiltes Flurstück oder eine Teilfläche
der Flurstücksgliederung, Issue #90); „außen“ heißt dann: außerhalb dieser Fläche, z. B. in einer anderen Teilfläche.
Dieselben Regeln ohne QGIS (in PostGIS): `teilflaeche_teilen.py`.
"""

from qgis.core import Qgis, QgsGeometry, QgsPointXY

# Regeln und Meldungen gemeinsam mit der Fassung ohne QGIS (Web-Anwendung, #333)
from pachtkern.teilflaeche_teilen import (FANG_LINIE_M, GRENZ_TOLERANZ_M, MIN_TEIL_M2, VERLAENGERUNG_M,  # noqa: F401
                                 TeilflaechenFehler)


def einzelteile(geom: QgsGeometry) -> list[QgsGeometry]:
    """Zerlegt (Multi-)Polygone in einzelne Polygone ohne Splitter."""
    if geom is None or geom.isEmpty():
        return []
    teile = geom.asGeometryCollection() if geom.isMultipart() else [QgsGeometry(geom)]
    return [t for t in teile if t.type() == Qgis.GeometryType.Polygon and t.area() >= MIN_TEIL_M2]


def vereinigen(teile: list[QgsGeometry]) -> QgsGeometry | None:
    if not teile:
        return None
    return QgsGeometry.unaryUnion(teile)


def teile_mit_linie(flurstueck: QgsGeometry, punkte: list[QgsPointXY]) -> list[QgsGeometry]:
    """
    Abschneiden: teilt das Flurstück entlang der Linie. Die Linie muss außerhalb beginnen und enden;
    kreuzt sie das Flurstück mehrfach, entstehen entsprechend mehr Teile.
    """
    if len(punkte) < 2:
        raise TeilflaechenFehler("Für das Abschneiden sind mindestens zwei Punkte nötig.")
    rand = QgsGeometry(flurstueck.constGet().boundary())
    for name, pt in (("beginnen", punkte[0]), ("enden", punkte[-1])):
        punkt = QgsGeometry.fromPointXY(pt)
        if flurstueck.contains(punkt) and rand.distance(punkt) > GRENZ_TOLERANZ_M:
            raise TeilflaechenFehler(f"Die Schnittlinie muss außerhalb der Ausgangsfläche {name} "
                                     "(außen oder in einer anderen Teilfläche).")
    linie = [QgsPointXY(p) for p in punkte]
    # Enden auf der Grenze (z. B. eingerastet an einer vorhandenen Pachtfläche) etwas nach außen verlängern
    linie[0] = _verlaengert(linie[1], linie[0])
    linie[-1] = _verlaengert(linie[-2], linie[-1])
    geteilt = QgsGeometry(flurstueck)
    ergebnis, neue, _ = geteilt.splitGeometry(linie, False)
    teile = einzelteile(geteilt) + [t for g in neue for t in einzelteile(g)]
    if ergebnis != Qgis.GeometryOperationResult.Success or len(teile) < 2:
        raise TeilflaechenFehler("Die Schnittlinie muss die Ausgangsfläche vollständig durchqueren.")
    return teile


def _verlaengert(von: QgsPointXY, bis: QgsPointXY) -> QgsPointXY:
    """Punkt `bis`, um VERLAENGERUNG_M in Richtung von→bis hinausgeschoben."""
    dx, dy = bis.x() - von.x(), bis.y() - von.y()
    laenge = (dx * dx + dy * dy) ** 0.5
    if laenge == 0:
        return QgsPointXY(bis)
    return QgsPointXY(bis.x() + dx / laenge * VERLAENGERUNG_M, bis.y() + dy / laenge * VERLAENGERUNG_M)


def flaeche_ausschneiden(flurstueck: QgsGeometry, punkte: list[QgsPointXY],
                         innen_beginnen: bool = True) -> QgsGeometry:
    """
    Ausschneiden: geschlossene Fläche aus den Punkten, auf das Flurstück zugeschnitten. Beim Ausschneiden
    beginnt sie innerhalb des Flurstücks; beim freien Zeichnen (innen_beginnen=False) ist das egal.
    """
    if len(punkte) < 3:
        raise TeilflaechenFehler("Für eine Fläche sind mindestens drei Punkte nötig.")
    if innen_beginnen and not flurstueck.contains(QgsGeometry.fromPointXY(punkte[0])):
        raise TeilflaechenFehler("Beim Ausschneiden beginnt die Fläche innerhalb der Ausgangsfläche.")
    flaeche = QgsGeometry.fromPolygonXY([list(punkte) + [punkte[0]]]).makeValid()
    teile = einzelteile(flaeche.intersection(flurstueck))
    if not teile:
        raise TeilflaechenFehler("Die gezeichnete Fläche liegt nicht in der Ausgangsfläche.")
    return vereinigen(teile)


def teile_waehlen(teile: list[QgsGeometry], klickpunkte: list[QgsPointXY]) -> tuple[list[int], list[int]]:
    """
    Indizes der gewählten und der übrigen Teile. Ein Teil gilt als gewählt, wenn er eine ungerade Zahl
    der Klickpunkte enthält (erneuter Klick hebt die Wahl auf). Über die Klickpunkte statt über die
    Reihenfolge bleibt die Wahl erhalten, wenn sich die Teile beim Nachjustieren neu bilden.
    """
    gewaehlt, uebrig = [], []
    for i, teil in enumerate(teile):
        treffer = sum(1 for pt in klickpunkte if teil.contains(QgsGeometry.fromPointXY(pt)))
        (gewaehlt if treffer % 2 else uebrig).append(i)
    return gewaehlt, uebrig


def anteil_prozent(teil: QgsGeometry, flurstueck: QgsGeometry) -> float:
    gesamt = flurstueck.area()
    return round(100.0 * teil.area() / gesamt, 1) if gesamt else 0.0


# ---------------------------------------------------------------------------
# Flurstück aufteilen (Issue #135): beliebig viele Schnittlinien auf einmal
# ---------------------------------------------------------------------------
def _rand(geom: QgsGeometry) -> QgsGeometry:
    return QgsGeometry(geom.constGet().boundary())


def linien_einrasten(flurstueck: QgsGeometry, linien: list[list[QgsPointXY]],
                     kanten: list[QgsGeometry] | None = None) -> list[QgsGeometry]:
    """
    Schnittlinien als Geometrien. Endpunkte nahe am Flurstücksrand, an einer Teilflächenkante oder an einer
    anderen Linie werden genau dorthin gerückt (T-Stück ohne Lücke); endet eine Linie nahe ihrem Anfang, wird
    sie geschlossen (Ausschnitt).
    """
    raender = [_rand(flurstueck)] + [_rand(k) for k in kanten or [] if k is not None and not k.isEmpty()]
    roh = [[QgsPointXY(p) for p in linie] for linie in linien if len(linie) >= 2]
    geoms = [QgsGeometry.fromPolylineXY(pts) for pts in roh]
    ergebnis = []
    for i, pts in enumerate(roh):
        if len(pts) >= 3 and pts[0].distance(pts[-1]) <= FANG_LINIE_M:
            pts[-1] = QgsPointXY(pts[0])
        else:
            andere = raender + [g for j, g in enumerate(geoms) if j != i]
            for k in (0, -1):
                punkt = QgsGeometry.fromPointXY(pts[k])
                treffer = min(((a.distance(punkt), n) for n, a in enumerate(andere)), default=None)
                if treffer and treffer[0] <= FANG_LINIE_M:
                    pts[k] = andere[treffer[1]].nearestPoint(punkt).asPoint()
        ergebnis.append(QgsGeometry.fromPolylineXY(pts))
    return ergebnis


def teile_aus_linien(flurstueck: QgsGeometry, linien: list[list[QgsPointXY]],
                     kanten: list[QgsGeometry] | None = None) -> list[QgsGeometry]:
    """
    Teile des Flurstücks an den Schnittlinien und den Kanten der übergebenen Teilflächen (Polygonisierung wie in
    der Datenbank: GliederungService.teile_bilden). Linien dürfen über den Rand hinausragen; Linien, die innen
    enden, teilen nichts. Reihenfolge: von oben nach unten, links nach rechts.
    """
    netz = [_rand(flurstueck)] + [_rand(k) for k in kanten or [] if k is not None and not k.isEmpty()]
    netz += linien_einrasten(flurstueck, linien, kanten)
    geknotet = QgsGeometry.unaryUnion(netz)
    polygone = QgsGeometry.polygonize([geknotet])
    teile = []
    for p in (polygone.asGeometryCollection() if polygone.isMultipart() else [polygone]):
        if p.type() != Qgis.GeometryType.Polygon or p.isEmpty():
            continue
        if not flurstueck.contains(p.pointOnSurface()):
            continue
        teile += einzelteile(p.intersection(flurstueck))
    teile.sort(key=lambda g: (-g.boundingBox().yMaximum(), g.boundingBox().xMinimum()))
    return teile
