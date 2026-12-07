#!/usr/bin/env python3
"""
Vergleich der GML-Umwandlung für den ALKIS-Import (#369): eigener Weg ohne GDAL (core/gml_geometrie.py, Web-Anwendung)
gegen GDAL (wie bisher im Plugin) für jede Fläche einer NAS-Datei – nur lokal am Arbeitsplatz mit QGIS-Python.

    python3 scripts/nas_vergleich.py /pfad/zur/datei_nas.xml

Liest nur die Datei, keine Datenbank. Ausgegeben werden nur Kennzahlen (Anzahl, Flächen mit Bögen, größte
Abweichungen) – keine Kennzeichen, Namen oder Geometrien.
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from osgeo import ogr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "qgis_plugin"))
from pachtkern import nas_importer as ni  # noqa: E402
from pachtkern.gml_geometrie import gml_zu_wkb  # noqa: E402

ARTEN = {ni.TAG_FLURSTUECK: "Flurstücke", ni.TAG_LANDWIRTSCHAFT: "Landwirtschaft"}


def main(pfad: str) -> None:
    werte = {name: {"anzahl": 0, "boegen": 0, "max_flaeche": 0.0, "max_symdiff": 0.0, "max_rel": 0.0, "fehler": 0}
             for name in ARTEN.values()}
    # Entwicklerskript für eigene Dateien; expat löst keine externen Entitäten auf
    for _, elem in ET.iterparse(pfad, events=("end",)):  # nosec B314
        if elem.tag not in ARTEN:
            continue
        pos = elem.find(f"{{{ni.NAS_NS}}}position")
        if pos is not None and len(pos):
            w = werte[ARTEN[elem.tag]]
            gml = pos[0]
            w["anzahl"] += 1
            text = ET.tostring(gml, encoding="unicode")
            if "Arc" in text or "Circle" in text:
                w["boegen"] += 1
            try:
                eigen = ogr.CreateGeometryFromWkb(gml_zu_wkb(gml))
                g = ogr.CreateGeometryFromGML(text).GetLinearGeometry()
                g.FlattenTo2D()
                g = ogr.ForceToMultiPolygon(g)
                diff = abs(eigen.GetArea() - g.GetArea())
                w["max_flaeche"] = max(w["max_flaeche"], diff)
                w["max_rel"] = max(w["max_rel"], diff / g.GetArea() if g.GetArea() else 0.0)
                w["max_symdiff"] = max(w["max_symdiff"], eigen.SymDifference(g).GetArea())
            except Exception:  # noqa: BLE001 – gezählt, nicht ausgegeben
                w["fehler"] += 1
        elem.clear()
    for name, w in werte.items():
        print(f"{name}: {w['anzahl']} Flächen, davon {w['boegen']} mit Kreisbögen; größte Abweichung der Fläche "
              f"{w['max_flaeche']:.6f} m² (relativ {w['max_rel']:.2e}), größte symmetrische Differenz "
              f"{w['max_symdiff']:.6f} m², nicht umwandelbar: {w['fehler']}")


if __name__ == "__main__":
    main(sys.argv[1])
