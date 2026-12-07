"""
Abnahme Phase 4 (#375): räumliche Abfrage Plugin ↔ Web-Anwendung.

Die Referenzdatei `tests/referenz/raeumliche_abfrage.json` enthält Lose (Demobestand Musterstadt), Gebiete
(Flächen sowie Linie und Punkt) und die Treffer der **Web-Anwendung** (PostGIS) für zehn Bedingungen. Sie ist eine
Kopie aus der Web-Anwendung (Repository Pachtverwaltung-Web, `server/tests/referenz/`, dort hält `test_raeumliche_abfrage.py::test_referenz_mit_dem_plugin`
sie aktuell); seit der Trennung (#426) wird sie bei einer gewollten Änderung von Hand übernommen. Hier rechnet das **Plugin**
dieselben Fälle mit `core/raeumliche_abfrage.auswerten` (QgsGeometry) – Treffer, Fläche im Gebiet, Anteil, Abstand und
Gebietsnamen müssen gleich sein. Keine Datenbank nötig.
"""
import json
import unittest
from pathlib import Path

REFERENZ = Path(__file__).resolve().parent / "referenz" / "raeumliche_abfrage.json"

try:
    from qgis.core import QgsGeometry

    from qgis_plugin.kommunal_pacht.core import raeumliche_abfrage as ra
except ImportError:  # ohne QGIS
    ra = None


@unittest.skipIf(ra is None, "QGIS nicht verfügbar")
class RaeumlicheAbfrageReferenz(unittest.TestCase):
    def test_gleiche_treffer_wie_die_web_anwendung(self):
        ref = json.loads(REFERENZ.read_text(encoding="utf-8"))
        lose = [{"pacht_flaeche_id": lo["pacht_flaeche_id"], "flaeche_m2": lo["flaeche_m2"], "wkt": lo["wkt"],
                 "vertragsnummer": "", "los_bezeichnung": str(lo["pacht_flaeche_id"])} for lo in ref["lose"]]
        gebiete = {name: [ra.Gebiet(QgsGeometry.fromWkt(wkt), n) for n, wkt in teile]
                   for name, teile in ref["gebiete"].items()}
        self.assertEqual(len(ref["faelle"]), 10)
        for fall in ref["faelle"]:
            with self.subTest(gebiet=fall["gebiet"], modus=fall["modus"], abstand=fall["abstand_m"],
                              mindestanteil=fall["mindestanteil"]):
                plugin = {str(t.los["pacht_flaeche_id"]): t for t in ra.auswerten(
                    lose, gebiete[fall["gebiet"]], fall["modus"], fall["abstand_m"], fall["mindestanteil"])}
                self.assertEqual(set(plugin), set(fall["treffer"]))
                for k, (im, anteil, abstand, namen) in fall["treffer"].items():
                    t = plugin[k]
                    self.assertEqual(sorted(t.gebiete), namen)
                    self.assertAlmostEqual(t.im_gebiet_m2, im, delta=0.02)
                    self.assertAlmostEqual(t.anteil, anteil, delta=0.11)
                    self.assertAlmostEqual(t.abstand_m, abstand, delta=0.11)


if __name__ == "__main__":
    unittest.main()
