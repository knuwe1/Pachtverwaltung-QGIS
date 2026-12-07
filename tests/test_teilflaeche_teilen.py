"""
Teilflächen bilden ohne QGIS (#333): `core/teilflaeche_teilen.py` (PostGIS) liefert dieselben Teile, Flächen und
Meldungen wie `core/teilflaeche_geometrie.py` (QGIS). Nur Rechnungen auf Literalen – die Datenbank wird nicht geändert.
"""
import os
import unittest

os.environ["KOMMUNAL_PACHT_VORGANG"] = "aus"

from tests import testdatenbank  # noqa: E402

testdatenbank.bereitstellen()  # Live-Tests laufen gegen eine Kopie der Datenbank, nie gegen die echte (Issue #256)

from qgis.core import QgsGeometry, QgsPointXY as P  # noqa: E402

from qgis_plugin.kommunal_pacht.core import teilflaeche_geometrie as tg  # noqa: E402
from pachtkern import teilflaeche_teilen as tt  # noqa: E402
from qgis_plugin.kommunal_pacht.core.db import DatabaseManager  # noqa: E402

FS = "MULTIPOLYGON(((0 0,100 0,100 100,0 100,0 0)))"
FREI = "POLYGON((50 0,100 0,100 100,50 100,50 0))"  # Ausgangsfläche neben einer vorhandenen Teilfläche


def flaechen_qgis(teile) -> list[float]:
    return sorted(round(t.area(), 3) for t in teile)


class TeilflaecheTeilenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = DatabaseManager()
        testdatenbank.pruefen(cls.db)
        ok, msg = cls.db.test_connection()
        if not ok:
            raise unittest.SkipTest(f"PostGIS-Container derzeit nicht erreichbar ({msg}).")

    def flaechen(self, teile) -> list[float]:
        return sorted(round(tt.flaeche_m2(self.db, w), 3) for w in teile)

    def test_abschneiden_wie_qgis(self):
        q = QgsGeometry.fromWkt(FS)
        for linie in ([(-10, 50), (50, 40), (110, 50)],
                      [(-10, 30), (50, 30), (50, 110), (70, 110), (70, -10)],
                      [(-5, -5), (105, 105)]):
            self.assertEqual(self.flaechen(tt.teile_mit_linie(self.db, FS, linie)),
                             flaechen_qgis(tg.teile_mit_linie(q, [P(*p) for p in linie])), linie)
        # Start auf bzw. nahe der Grenze einer vorhandenen Teilfläche (Issue #87, #90)
        frei = QgsGeometry.fromWkt(FREI)
        for start in ((50, 50), (50.01, 50), (49.99, 50)):
            linie = [start, (75, 50), (75, 110)]
            self.assertEqual(self.flaechen(tt.teile_mit_linie(self.db, FREI, linie)),
                             flaechen_qgis(tg.teile_mit_linie(frei, [P(*p) for p in linie])))

    def test_meldungen_wie_qgis(self):
        q = QgsGeometry.fromWkt(FS)
        for punkte, text in (([(-10, 50), (50, 50)], "enden"), ([(50, 50), (110, 50)], "beginnen"),
                             ([(-10, 50), (-10, 60)], "durchqueren"), ([(-10, 50)], "zwei Punkte")):
            with self.assertRaisesRegex(tt.TeilflaechenFehler, text):
                tt.teile_mit_linie(self.db, FS, punkte)
            with self.assertRaisesRegex(tt.TeilflaechenFehler, text):
                tg.teile_mit_linie(q, [P(*p) for p in punkte])
        with self.assertRaisesRegex(tt.TeilflaechenFehler, "innerhalb"):
            tt.flaeche_ausschneiden(self.db, FS, [(-5, 10), (50, 10), (50, 50)])
        with self.assertRaisesRegex(tt.TeilflaechenFehler, "nicht in der Ausgangsfläche"):
            tt.flaeche_ausschneiden(self.db, FS, [(200, 200), (210, 200), (210, 210)], innen_beginnen=False)

    def test_ausschneiden_und_teilwahl_wie_qgis(self):
        q = QgsGeometry.fromWkt(FS)
        for punkte, innen in (([(10, 10), (50, 10), (50, 120), (10, 50)], True),
                              ([(10, 10), (40, 40), (40, 10), (10, 40)], True),  # Schleife wird repariert
                              ([(-5, 10), (50, 10), (50, 50)], False)):
            self.assertAlmostEqual(tt.flaeche_m2(self.db, tt.flaeche_ausschneiden(self.db, FS, punkte, innen)),
                                   tg.flaeche_ausschneiden(q, [P(*p) for p in punkte], innen).area(), places=3)
        teile = tt.teile_mit_linie(self.db, FS, [(-10, 30), (50, 30), (50, 110), (70, 110), (70, -10)])
        gew, rest = tt.teile_waehlen(self.db, teile, [(80, 50)])
        self.assertEqual((len(gew), len(rest)), (1, 2))
        self.assertEqual(round(tt.flaeche_m2(self.db, teile[gew[0]])), 3000)
        self.assertEqual(tt.teile_waehlen(self.db, teile, [(80, 50), (81, 50)])[0], [])
        self.assertEqual(tt.anteil_prozent(self.db, teile[gew[0]], FS), 30.0)
        self.assertAlmostEqual(tt.flaeche_m2(self.db, tt.vereinigen(self.db, teile)), 10000, places=3)

    def test_aufteilen_wie_qgis(self):
        """Mehrere Linien, Enden rasten an Rand, Kanten und anderen Linien ein (Issue #135)."""
        q = QgsGeometry.fromWkt(FS)
        kante = "POLYGON((0 0,30 0,30 100,0 100,0 0))"
        faelle = [
            ([[(-5, 50), (105, 50)], [(60, 50.3), (60, 105)]], None),       # T-Stück: rastet an der ersten Linie
            ([[(30.4, 20), (100.2, 20)]], [kante]),                         # beide Enden rasten (Kante, Rand)
            ([[(40, 40), (60, 40), (60, 60), (40, 60), (40.3, 40.2)]], None),  # geschlossen → Ausschnitt
            ([[(20, 20), (40, 40)]], None),                                  # endet innen → teilt nichts
        ]
        for linien, kanten in faelle:
            qk = [QgsGeometry.fromWkt(k) for k in kanten or []]
            erwartet = tg.teile_aus_linien(q, [[P(*p) for p in li] for li in linien], qk)
            teile = tt.teile_aus_linien(self.db, FS, linien, kanten)
            self.assertEqual(self.flaechen(teile), flaechen_qgis(erwartet), linien)
            # gleiche Reihenfolge (oben nach unten, links nach rechts)
            self.assertEqual([round(tt.flaeche_m2(self.db, w), 1) for w in teile],
                             [round(g.area(), 1) for g in erwartet])
        beschrieben = tt.teile_beschreiben(self.db, tt.teile_aus_linien(self.db, FS, [[(-5, 50), (105, 50)]]), FS)
        self.assertEqual([(t["nr"], t["flaeche_m2"], t["anteil_prozent"]) for t in beschrieben],
                         [(1, 5000.0, 50.0), (2, 5000.0, 50.0)])


if __name__ == "__main__":
    unittest.main()
