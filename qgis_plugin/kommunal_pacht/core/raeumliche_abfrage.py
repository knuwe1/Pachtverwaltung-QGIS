# -*- coding: utf-8 -*-
"""
Räumliche Abfrage (Issue #168): Pachtlose, die Objekte eines beliebigen Layers berühren, ganz darin liegen oder
höchstens einen Abstand davon entfernt sind – z. B. alle Pachtflächen in oder bis 500 m an Wasserschutzgebieten.

- Die Gebiete kommen aus einem QGIS-Vektorlayer (alle oder ausgewählte Objekte), werden nach EPSG:25832 umgerechnet
  und mit einem räumlichen Index durchsucht; Polygone, Linien und Punkte sind möglich (Fläche/Anteil nur bei
  Polygonen).
- Je Pachtlos: Fläche im Gebiet (Vereinigung aller berührten Gebiete), Anteil, kleinster Abstand (0 = darin) und die
  Namen der betroffenen Gebiete.
- Export als CSV (Semikolon, UTF-8 mit BOM für Excel) bzw. XLSX (GDAL, ohne Zusatzbibliothek).
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsGeometry,
    QgsProject,
    QgsRectangle,
    QgsSpatialIndex,
    QgsWkbTypes,
)

SCHNEIDET, VOLLSTAENDIG, ABSTAND = "schneidet", "vollstaendig", "abstand"
ZIEL_KBS = "EPSG:25832"
#: Toleranz für „vollständig darin“ (m²): Rundung und Digitalisierung an gemeinsamen Grenzen
TOLERANZ_M2 = 0.5


@dataclass
class Gebiet:
    geom: QgsGeometry
    name: str = ""
    fid: int | None = None


@dataclass
class Treffer:
    los: dict[str, Any]
    im_gebiet_m2: float = 0.0
    anteil: float = 0.0
    abstand_m: float = 0.0
    gebiete: list[str] = field(default_factory=list)


def gebiete_aus_layer(layer, nur_ausgewaehlte: bool = False, namensfeld: str = "") -> list[Gebiet]:
    """Objekte des Layers als Gebiete in EPSG:25832 (ungültige Geometrien werden repariert, leere übersprungen)."""
    ziel = QgsCoordinateReferenceSystem(ZIEL_KBS)
    trafo = None
    if layer.crs().isValid() and layer.crs() != ziel:
        trafo = QgsCoordinateTransform(layer.crs(), ziel, QgsProject.instance())
    features = layer.getSelectedFeatures() if nur_ausgewaehlte else layer.getFeatures(QgsFeatureRequest())
    gebiete = []
    idx_name = layer.fields().indexOf(namensfeld) if namensfeld else -1
    for f in features:
        g = QgsGeometry(f.geometry())
        if g is None or g.isEmpty():
            continue
        if trafo is not None:
            g.transform(trafo)
        if not g.isGeosValid():
            g = g.makeValid()
        name = str(f[idx_name]) if idx_name >= 0 and f[idx_name] not in (None, "") else f"Objekt {f.id()}"
        gebiete.append(Gebiet(g, name, f.id()))
    return gebiete


def auswerten(lose: list[dict[str, Any]], gebiete: list[Gebiet], modus: str = SCHNEIDET, abstand_m: float = 0.0,
              mindestanteil: float = 0.0) -> list[Treffer]:
    """
    `lose`: dicts mit mindestens `wkt` (EPSG:25832) und `flaeche_m2`. Liefert die Treffer nach Bedingung:
    SCHNEIDET (Fläche im Gebiet > 0 bzw. Berührung bei Linien/Punkten; optional Mindestanteil in %),
    VOLLSTAENDIG (Los ganz in einem Gebiet bzw. in deren Vereinigung), ABSTAND (kleinster Abstand ≤ abstand_m).
    """
    if not gebiete:
        return []
    index = QgsSpatialIndex()
    for i, gb in enumerate(gebiete):
        f = QgsFeature(i)
        f.setGeometry(gb.geom)
        index.addFeature(f)
    puffer = max(0.0, float(abstand_m or 0)) if modus == ABSTAND else 0.0
    ergebnis = []
    for lo in lose:
        g = QgsGeometry.fromWkt(lo["wkt"])
        if g is None or g.isEmpty():
            continue
        box = QgsRectangle(g.boundingBox())
        box.grow(puffer + 0.01)
        kandidaten = [gebiete[i] for i in index.intersects(box)]
        if not kandidaten:
            continue
        flaeche = float(lo.get("flaeche_m2") or g.area() or 0)
        abstaende = [(gb, g.distance(gb.geom)) for gb in kandidaten]
        beruehrt = [gb for gb, d in abstaende if d <= 0.0]
        polygone = [gb.geom for gb in beruehrt if gb.geom.type() == QgsWkbTypes.PolygonGeometry]
        im_gebiet = 0.0
        if polygone:
            vereinigt = QgsGeometry.unaryUnion(polygone) if len(polygone) > 1 else polygone[0]
            schnitt = g.intersection(vereinigt)
            im_gebiet = schnitt.area() if schnitt and not schnitt.isEmpty() else 0.0
        anteil = 100.0 * im_gebiet / flaeche if flaeche else 0.0
        kleinster = min(d for _gb, d in abstaende)
        if modus == SCHNEIDET:
            ok = bool(beruehrt) and (im_gebiet >= TOLERANZ_M2 or not polygone) and anteil + 1e-9 >= float(mindestanteil or 0)
            namen = [gb.name for gb in beruehrt]
        elif modus == VOLLSTAENDIG:
            ok = bool(polygone) and flaeche - im_gebiet <= max(TOLERANZ_M2, 0.0001 * flaeche)
            namen = [gb.name for gb in beruehrt if gb.geom.type() == QgsWkbTypes.PolygonGeometry]
        elif modus == ABSTAND:
            ok = kleinster <= puffer
            namen = [gb.name for gb, d in sorted(abstaende, key=lambda x: x[1]) if d <= puffer]
        else:
            raise ValueError(f"Unbekannte Bedingung: {modus}")
        if ok:
            ergebnis.append(Treffer(lo, round(im_gebiet, 2), round(min(anteil, 100.0), 1), round(kleinster, 1),
                                    list(dict.fromkeys(namen))))
    ergebnis.sort(key=lambda t: (str(t.los.get("vertragsnummer") or ""), str(t.los.get("los_bezeichnung") or "")))
    return ergebnis


def lose_laden(db, nur_aktive_vertraege: bool = False) -> list[dict[str, Any]]:
    """Aktive Pachtlose mit Vertrag, Pächter, Nutzungsart, Fläche und Geometrie (WKT, EPSG:25832)."""
    with db.get_cursor() as cur:
        cur.execute(
            """
            SELECT pf.id AS pacht_flaeche_id, pf.los_bezeichnung, pf.nutzungsart_code,
                   COALESCE(nk.bezeichnung, pf.nutzungsart_code) AS nutzungsart,
                   pf.flaeche_gis_m2 AS flaeche_m2, v.id AS vertrag_id, v.vertragsnummer, v.status,
                   pa.nachname_oder_firma || COALESCE(', ' || pa.vorname, '') AS paechter_name,
                   ST_AsText(pf.geom) AS wkt
            FROM pacht.pacht_flaeche pf
            JOIN pacht.vertrag v ON v.id = pf.vertrag_id
            JOIN pacht.partei pa ON pa.id = v.paechter_id
            LEFT JOIN pacht.nutzungsart_katalog nk ON nk.code = pf.nutzungsart_code
            WHERE pf.aktiv AND (NOT %s OR v.status = 'AKTIV')
            ORDER BY v.vertragsnummer, pf.los_bezeichnung;
            """,
            (nur_aktive_vertraege,),
        )
        return [dict(r, flaeche_m2=float(r["flaeche_m2"] or 0)) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
SPALTEN = [("Vertrag-Nr.", "vertragsnummer"), ("Pächter", "paechter_name"), ("Pachtlos", "los_bezeichnung"),
           ("Nutzungsart", "nutzungsart"), ("Status", "status"), ("Fläche (m²)", "flaeche_m2"),
           ("im Gebiet (m²)", "im_gebiet_m2"), ("Anteil (%)", "anteil"), ("Abstand (m)", "abstand_m"),
           ("Gebiet(e)", "gebiete")]


def zeilen(treffer: list[Treffer]) -> list[list[Any]]:
    out = []
    for t in treffer:
        werte = dict(t.los, im_gebiet_m2=t.im_gebiet_m2, anteil=t.anteil, abstand_m=t.abstand_m,
                     gebiete=", ".join(t.gebiete), flaeche_m2=round(float(t.los.get("flaeche_m2") or 0), 2))
        out.append([werte.get(k) for _t, k in SPALTEN])
    return out


def export_csv(treffer: list[Treffer], pfad: str | Path) -> Path:
    from pachtkern import csv_sicher
    pfad = Path(pfad)
    with pfad.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv_sicher.writer(f, delimiter=";")
        w.writerow([t for t, _k in SPALTEN])
        for z in zeilen(treffer):
            w.writerow([str(v).replace(".", ",") if isinstance(v, float) else ("" if v is None else v) for v in z])
    return pfad


def export_xlsx(treffer: list[Treffer], pfad: str | Path, blatt: str = "Pachtflächen") -> Path:
    """XLSX über den GDAL-Treiber (Zahlen als Zahlen, Text als Text)."""
    from osgeo import ogr
    pfad = Path(pfad)
    if pfad.exists():
        pfad.unlink()
    treiber = ogr.GetDriverByName("XLSX")
    if treiber is None:
        raise RuntimeError("Der Excel-Export (GDAL-Treiber XLSX) ist nicht verfügbar – bitte als CSV exportieren.")
    ds = treiber.CreateDataSource(str(pfad))
    lyr = ds.CreateLayer(blatt, geom_type=ogr.wkbNone)
    typen = {"flaeche_m2": ogr.OFTReal, "im_gebiet_m2": ogr.OFTReal, "anteil": ogr.OFTReal, "abstand_m": ogr.OFTReal}
    for titel, key in SPALTEN:
        lyr.CreateField(ogr.FieldDefn(titel, typen.get(key, ogr.OFTString)))
    for z in zeilen(treffer):
        f = ogr.Feature(lyr.GetLayerDefn())
        for i, wert in enumerate(z):
            if wert is not None:
                f.SetField(i, wert if isinstance(wert, (int, float)) else str(wert))
        lyr.CreateFeature(f)
        f = None
    ds = None  # schreibt die Datei
    return pfad
