"""
GML-Flächen der ALKIS-NAS ohne GDAL (#369): core/gml_geometrie.py muss dieselben Geometrien liefern wie der bisherige
Weg über GDAL im NAS-Importer (CreateGeometryFromGML → GetLinearGeometry → FlattenTo2D → ForceToMultiPolygon) –
auch bei Kreisbögen in beide Richtungen, Bogenfolgen, Vollkreisen, Löchern, mehreren Flächen und Höhenwerten.
"""
import math
import unittest
import xml.etree.ElementTree as ET

from pachtkern.gml_geometrie import bogen, gml_zu_wkb

try:
    from osgeo import ogr
except ImportError:  # ohne GDAL nur die Prüfungen gegen die exakte Fläche
    ogr = None

NS = 'xmlns:gml="http://www.opengis.net/gml/3.2"'


def flaeche(segmente: str, innen: str = "") -> str:
    return (f'<gml:Surface {NS}><gml:patches><gml:PolygonPatch><gml:exterior><gml:Ring><gml:curveMember><gml:Curve>'
            f'<gml:segments>{segmente}</gml:segments></gml:Curve></gml:curveMember></gml:Ring></gml:exterior>{innen}'
            '</gml:PolygonPatch></gml:patches></gml:Surface>')


def linie(punkte: str, dim: str = "") -> str:
    return f"<gml:LineStringSegment><gml:posList{dim}>{punkte}</gml:posList></gml:LineStringSegment>"


FAELLE = {
    "Bogen gegen den Uhrzeigersinn": flaeche(linie("0 0 10 0 10 10") + "<gml:Arc><gml:posList>10 10 5 15 0 10</gml:posList></gml:Arc>" + linie("0 10 0 0")),
    "Bogen im Uhrzeigersinn (nach innen)": flaeche(linie("0 0 10 0 10 10") + "<gml:Arc><gml:posList>10 10 5 7 0 10</gml:posList></gml:Arc>" + linie("0 10 0 0")),
    "Bogenfolge (ArcString)": flaeche(linie("0 0 20 0") + "<gml:ArcString><gml:posList>20 0 23 5 20 10 17 15 20 20</gml:posList></gml:ArcString>" + linie("20 20 0 20 0 0")),
    "Vollkreis als Loch": (
        f'<gml:Polygon {NS}><gml:exterior><gml:LinearRing><gml:posList>0 0 100 0 100 100 0 100 0 0</gml:posList>'
        '</gml:LinearRing></gml:exterior><gml:interior><gml:Ring><gml:curveMember><gml:Curve><gml:segments>'
        '<gml:Circle><gml:posList>40 50 50 60 60 50</gml:posList></gml:Circle></gml:segments></gml:Curve>'
        '</gml:curveMember></gml:Ring></gml:interior></gml:Polygon>'),
    "zwei Flächen (MultiSurface)": (
        f'<gml:MultiSurface {NS}><gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList>'
        '0 0 10 0 10 10 0 0</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>'
        '<gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList>20 0 30 0 30 10 20 0'
        '</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember></gml:MultiSurface>'),
    "mit Höhenwerten (srsDimension 3)": flaeche(linie("0 0 5 10 0 5 10 10 5", ' srsDimension="3"') + linie("10 10 5 0 10 5 0 0 5", ' srsDimension="3"')),
    "flacher Bogen (Straßenrand)": flaeche(linie("0 0 300 0") + "<gml:Arc><gml:posList>300 0 304 150 300 300</gml:posList></gml:Arc>" + linie("300 300 0 300 0 0")),
    "Koordinaten in UTM": flaeche(linie("405200 5755000 405400 5755000 405400 5755200") + "<gml:Arc><gml:posList>405400 5755200 405300 5755241.42 405200 5755200</gml:posList></gml:Arc>" + linie("405200 5755200 405200 5755000")),
}


class GmlGeometrieTest(unittest.TestCase):
    def test_halbkreis_exakt_genaehert(self):
        w = gml_zu_wkb(ET.fromstring(FAELLE["Bogen gegen den Uhrzeigersinn"]))
        self.assertIsNotNone(w)
        punkte = bogen((10, 10), (5, 15), (0, 10))
        self.assertEqual(len(punkte), 46)  # 180° in 45 Schritten wie GDAL
        self.assertTrue(all(abs(math.hypot(x - 5, y - 10) - 5) < 1e-9 for x, y in punkte))

    @unittest.skipIf(ogr is None, "GDAL nicht vorhanden")
    def test_schrittzahl_wie_gdal(self):
        """Auch flache Bögen (wenige Grad, großer Radius – typisch für Straßenränder) wie GDAL zerlegen."""
        for grad in (0.3, 2, 5, 12, 29, 31, 45, 90, 135, 200, 300):
            for radius in (8.0, 450.0, 25000.0):
                with self.subTest(grad=grad, radius=radius):
                    a = math.radians(grad)
                    p = [(405000 + radius * math.cos(w), 5755000 + radius * math.sin(w)) for w in (0, a / 3, a)]
                    cs = ogr.Geometry(ogr.wkbCircularString)
                    for x, y in p:
                        cs.AddPoint_2D(x, y)
                    self.assertEqual(len(bogen(*p)), cs.GetLinearGeometry().GetPointCount())

    @unittest.skipIf(ogr is None, "GDAL nicht vorhanden")
    def test_gleich_wie_gdal(self):
        for name, gml in FAELLE.items():
            with self.subTest(name):
                eigen = ogr.CreateGeometryFromWkb(gml_zu_wkb(ET.fromstring(gml)))
                g = ogr.CreateGeometryFromGML(gml).GetLinearGeometry()
                g.FlattenTo2D()
                g = ogr.ForceToMultiPolygon(g)
                self.assertEqual(eigen.GetGeometryCount(), g.GetGeometryCount())
                # bis auf Rundung bei großen Koordinaten (UTM): unter 0,01 m², weit unter der Katastergenauigkeit
                self.assertAlmostEqual(eigen.GetArea(), g.GetArea(), delta=0.01)
                self.assertLess(eigen.SymDifference(g).GetArea(), 0.01, name)


if __name__ == "__main__":
    unittest.main()
