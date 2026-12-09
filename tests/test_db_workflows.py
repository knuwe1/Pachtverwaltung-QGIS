# -*- coding: utf-8 -*-
"""
Automatisierte Tests für die Kommunale Pachtverwaltungs-Fachschale:
1. Statische Struktur- und Syntaxprüfung aller SQL-Skripte (kern/pachtkern/schema/init/*.sql) und PyQGIS-Module.
2. Live-Datenbank-Integrationstests (falls der PostGIS-Container auf localhost:55432 läuft):
   - Prüft Teilflächen-Verschneidung (Schlag-Aufteilung auf zwei Verträge)
   - Prüft die ALKIS-Fortführungserkennung & Historisierung per pacht.fn_resolve_alkis_fortfuehrung(...)
"""

import ast
import os
import dataclasses
from datetime import date
from pathlib import Path
import sqlite3
import tempfile
import unittest

# Testdaten sollen keine Vorgänge in der Arbeitsdatenbank hinterlassen (Vorgangstests schalten sie gezielt ein)
os.environ["KOMMUNAL_PACHT_VORGANG"] = "aus"

from tests import testdatenbank  # noqa: E402

testdatenbank.bereitstellen()  # Live-Tests laufen gegen eine Kopie der Datenbank, nie gegen die echte (Issue #256)

from qgis_plugin.kommunal_pacht.core.db import DatabaseManager, DatenbankUpdateErforderlich, anmeldename
from pachtkern import dokumente as dok
from pachtkern import flaechen_protokoll as fp
from pachtkern import pachtflaeche_status as ps
from pachtkern import aufgaben as au
from pachtkern import aufgaben_abfrage as aa
from pachtkern import erinnerungen as er
from pachtkern import gliederung as gl
from pachtkern import nutzungsarten as na
from pachtkern import lageplan_blatt as lb
from pachtkern.excel_importer import (
    PachtExcelImporter,
    format_norm_fsk,
    parse_flurstueck_tokens,
    parse_tenant_name,
)
from pachtkern import geopackage_transfer as gt
from pachtkern.geopackage_transfer import PachtGeoPackageTransfer
from pachtkern.kennzahlen import nutzungsart_summen
from pachtkern import repository as rp
from pachtkern.repository import PachtRepository
from pachtkern import vertragsarten as va
from pachtkern import vertragsscan as vs
from pachtkern import vertragstext as vt
from pachtkern import vertragsscan_extraktion as vx
from pachtkern import zusammenfuehrung as zf
from qgis_plugin.kommunal_pacht.ui.alkis_filter_dialog import build_combined_sql

ROOT_DIR = Path(__file__).resolve().parent.parent
SCAN_FIXTURES = ROOT_DIR / "tests" / "fixtures" / "vertragsscan"


def _scan_felder(name: str) -> dict:
    return vx.extrahiere([(SCAN_FIXTURES / name).read_text(encoding="utf-8")])


class TestStaticStructureAndSyntax(unittest.TestCase):
    """Prüft SQL-Initialisierungsskripte und Python-Module ohne laufende DB."""

    def test_csv_exporte_ohne_formeln(self):
        """CSV-Exporte des Plugins über pachtkern.csv_sicher (Core #12): Zellen mit führendem = + - @ werden entschärft."""
        from pachtkern import csv_sicher

        plugin = ROOT_DIR / "qgis_plugin"
        funde = [str(d.relative_to(plugin)) for d in plugin.rglob("*.py")
                 if "csv.writer(" in d.read_text("utf-8") or "csv.DictWriter(" in d.read_text("utf-8")]
        self.assertEqual(funde, [])
        self.assertEqual(csv_sicher.zeile(["=1+1", "-1,5", "@x", 3]), ["'=1+1", "-1,5", "'@x", 3])

    def test_keine_ortsangaben_der_pilotkommune(self):
        """Nur Demodaten „Musterstadt“ im Repository (#436), auch nicht in .gitignore (#463). Ausgenommen ist der Kern
        (eigener Test dort). Die Begriffe stehen kodiert hier."""
        import base64
        import subprocess

        pilot = [base64.b64decode(w).decode()
                 for w in ("ZGV0dGluZ2Vu", "NzMyNjU=", "MDgxODIw", "a2lyY2hoZWltIHVudGVy", "NzMyMzA=")]
        try:
            dateien = subprocess.run(["git", "ls-files"], cwd=ROOT_DIR, capture_output=True, text=True,
                                     check=True).stdout.splitlines()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("kein Git-Arbeitsverzeichnis")
        ausnahmen = {"kern"}
        funde = []
        for name in dateien:
            if name in ausnahmen or not (ROOT_DIR / name).is_file():
                continue
            try:
                text = (ROOT_DIR / name).read_text(encoding="utf-8").lower()
            except (UnicodeDecodeError, OSError):
                continue
            funde += [f"{name}: {w[:3]}…" for w in pilot if w in text]
        self.assertEqual(funde, [])

    def test_sql_init_files_exist_and_use_epsg_25832(self):
        init_dir = ROOT_DIR / "kern" / "pachtkern" / "schema" / "init"
        expected_files = [
            "01_extensions.sql",
            "02_public_alkis_mock.sql",
            "03_schema_pacht.sql",
            "04_triggers_spatial.sql",
            "05_fortfuehrung_engine.sql",
            "07_dokumente_stammdaten.sql",
            "08_vertrag_zusammenfuehrung.sql",
        ]
        for fname in expected_files:
            fpath = init_dir / fname
            self.assertTrue(fpath.is_file(), f"SQL-Datei fehlt: {fpath}")
            content = fpath.read_text(encoding="utf-8")
            self.assertGreater(len(content), 100)

        alkis_sql = (init_dir / "02_public_alkis_mock.sql").read_text(encoding="utf-8")
        self.assertIn("public.ax_flurstueck", alkis_sql)
        self.assertIn("25832", alkis_sql)

        pacht_sql = (init_dir / "03_schema_pacht.sql").read_text(encoding="utf-8")
        self.assertIn("pacht.pacht_flaeche", pacht_sql)
        self.assertIn("pacht.pacht_flurstueck_ref", pacht_sql)
        self.assertIn("geometry(MultiPolygon, 25832)", pacht_sql)

    def test_dokument_schema_ddl_in_sync_issue_17(self):
        """Laufzeit-DDL des Plugins entspricht dem Init-Skript (Neuinstallation == Bestandsinstallation)."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "07_dokumente_stammdaten.sql").read_text(encoding="utf-8")
        self.assertIn(dok.SCHEMA_DDL.strip(), sql)

    def test_teilflaeche_geometrie_issue_59(self):
        """Abschneiden (auch mehrfach kreuzend), Ausschneiden, Teilwahl und Fehlermeldungen."""
        from qgis.core import QgsGeometry, QgsPointXY as P

        from qgis_plugin.kommunal_pacht.core import teilflaeche_geometrie as tg

        fs = QgsGeometry.fromWkt("MULTIPOLYGON(((0 0,100 0,100 100,0 100,0 0)))")
        teile = tg.teile_mit_linie(fs, [P(-10, 50), P(50, 40), P(110, 50)])
        self.assertEqual(len(teile), 2)
        self.assertAlmostEqual(sum(t.area() for t in teile), 10000, places=3)
        teile = tg.teile_mit_linie(fs, [P(-10, 30), P(50, 30), P(50, 110), P(70, 110), P(70, -10)])
        self.assertEqual(sorted(round(t.area()) for t in teile), [3000, 3500, 3500])
        for punkte, text in (([P(-10, 50), P(50, 50)], "enden"), ([P(50, 50), P(110, 50)], "beginnen"),
                             ([P(-10, 50), P(-10, 60)], "durchqueren"), ([P(-10, 50)], "zwei Punkte")):
            with self.assertRaisesRegex(tg.TeilflaechenFehler, text):
                tg.teile_mit_linie(fs, punkte)
        # Teilwahl über Klickpunkte: ungerade Anzahl im Teil = gewählt (zweiter Klick hebt die Wahl auf)
        gew, rest = tg.teile_waehlen(teile, [P(80, 50)])
        self.assertEqual(len(gew), 1)
        self.assertEqual(round(teile[gew[0]].area()), 3000)
        self.assertEqual(len(rest), 2)
        self.assertEqual(tg.teile_waehlen(teile, [P(80, 50), P(81, 50)])[0], [])
        self.assertEqual(len(tg.teile_waehlen(teile, [P(80, 50), P(10, 10)])[0]), 2)
        # Ausschneiden: Überstand wird zugeschnitten, Schleifen werden repariert
        self.assertAlmostEqual(tg.flaeche_ausschneiden(fs, [P(10, 10), P(50, 10), P(50, 120), P(10, 50)]).area(),
                               2885.7, delta=0.1)
        self.assertAlmostEqual(tg.flaeche_ausschneiden(fs, [P(10, 10), P(40, 40), P(40, 10), P(10, 40)]).area(), 450)
        with self.assertRaisesRegex(tg.TeilflaechenFehler, "innerhalb"):
            tg.flaeche_ausschneiden(fs, [P(-5, 10), P(50, 10), P(50, 50)])
        self.assertGreater(tg.flaeche_ausschneiden(fs, [P(-5, 10), P(50, 10), P(50, 50)], innen_beginnen=False).area(), 0)
        with self.assertRaisesRegex(tg.TeilflaechenFehler, "nicht in der Ausgangsfläche"):
            tg.flaeche_ausschneiden(fs, [P(200, 200), P(210, 200), P(210, 210)], innen_beginnen=False)
        self.assertEqual(tg.anteil_prozent(teile[gew[0]], fs), 30.0)
        # zweiter Schnitt in der Ausgangsfläche (Issue #87, #90): Start auf/nahe der Grenze einer vorhandenen Teilfläche
        frei = fs.difference(QgsGeometry.fromWkt("POLYGON((0 0,50 0,50 100,0 100,0 0))"))
        for start in (P(50, 50), P(50.01, 50), P(49.99, 50)):
            self.assertEqual(sorted(round(t.area()) for t in tg.teile_mit_linie(frei, [start, P(75, 50), P(75, 110)])),
                             [1250, 3750])
        with self.assertRaisesRegex(tg.TeilflaechenFehler, "beginnen"):
            tg.teile_mit_linie(frei, [P(60, 50), P(75, 50), P(75, 110)])

    def test_flaechen_protokoll_ddl_in_sync_issue_59(self):
        """Init-Skript 10 enthält die Laufzeit-DDL des Flächenprotokolls und deren aktuelle Versionsmarke."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "10_flaechen_protokoll.sql").read_text(encoding="utf-8")
        self.assertIn(fp.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{fp.KEY_SCHEMA}', '{fp.SCHEMA_STAND}')", sql)

    def test_flurstueck_suche_eingabe_issue_66(self):
        """Ein Suchfeld: Flurstück (mit Gemarkung/Flur), mehrere Nummern, Kennzeichen, Eigentümer."""
        from pachtkern import flurstueck_suche as fsu

        def kurz(text):
            return [(t.art, t.gemarkung, t.flur, t.zaehler, t.nenner) for t in fsu.zerlege(text)]

        F, K, E = fsu.FLURSTUECK_ART, fsu.KENNZEICHEN_ART, fsu.EIGENTUEMER_ART
        self.assertEqual(kurz("102"), [(F, None, None, 102, None)])
        self.assertEqual(kurz("102/1"), kurz("102/ 1"))
        self.assertEqual(kurz("Flst. 102/1"), [(F, None, None, 102, 1)])
        self.assertEqual(kurz("Flur 3 102/1"), [(F, None, 3, 102, 1)])
        self.assertEqual(kurz("Musterstadt Flur 3 102/1"), [(F, "Musterstadt", 3, 102, 1)])
        self.assertEqual(kurz("Gemarkung 1234 102"), [(F, "1234", None, 102, None)])
        self.assertEqual(kurz("102, 103; 105/2"), [(F, None, None, 102, None), (F, None, None, 103, None),
                                                   (F, None, None, 105, 2)])
        self.assertEqual(kurz("081234___00102000100"), [(K, None, None, None, None)])
        self.assertEqual(kurz("Gemeinde"), [(E, None, None, None, None)])
        # Eigentümer „Nachname, Vorname“: das Komma trennt hier nicht
        self.assertEqual([t.roh for t in fsu.zerlege("Muster, Erika; 102")], ["Muster, Erika", "102"])
        self.assertEqual(fsu.zerlege(" ; ,"), [])

    def test_pachtflaeche_status_ddl_in_sync_issue_75(self):
        """Init-Skript 11 enthält die Laufzeit-DDL (Beenden/Löschen) und deren aktuelle Versionsmarke."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "11_pachtflaeche_beenden.sql").read_text(encoding="utf-8")
        self.assertIn(ps.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{ps.KEY_SCHEMA}', '{ps.SCHEMA_STAND}')", sql)

    def test_erinnerungen_ddl_und_datum_issue_84(self):
        """Init-Skripte 12 und 17 synchron; Datumsrechnung für Wiederholungen (Monatsende, alle n Jahre)."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "12_erinnerungen.sql").read_text(encoding="utf-8")
        self.assertIn(er.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{er.KEY_SCHEMA}', '{er.SCHEMA_STAND}')", sql)
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "17_aufgaben.sql").read_text(encoding="utf-8")
        self.assertIn(au.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{au.KEY_SCHEMA}', '{au.SCHEMA_STAND}')", sql)
        self.assertEqual(au.plus_monate(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(au.plus_monate(date(2026, 3, 31), -1), date(2026, 2, 28))
        self.assertEqual(au.plus_monate(date(2024, 2, 29), 12), date(2025, 2, 28))
        self.assertEqual(au.naechste_faelligkeit(date(2026, 3, 1), au.JAHRE, 3), date(2029, 3, 1))
        self.assertEqual(au.naechste_faelligkeit(date(2026, 3, 1), au.VIERTELJAEHRLICH), date(2026, 6, 1))
        self.assertIsNone(au.naechste_faelligkeit(date(2026, 3, 1), au.EINMALIG))
        self.assertEqual(au.wiederholung_text({"wiederholung": au.JAHRE, "wiederholung_jahre": 5}), "alle 5 Jahre")
        self.assertEqual(au.bezug_kurz({"vertragsnummer": "PV-1", "objekte_anzahl": 3}), "PV-1, 3 Objekte")
        self.assertEqual(au.bezug_kurz({}), "")
        # ältere Sicherung: Erinnerung wird zur Aufgabe am Vertrag
        a = gt.aufgabe_aus_erinnerung({"id": 4, "vertrag_id": 9, "betreff": "Pachtzins prüfen", "bezug": "PACHTENDE",
                                       "versatz_monate": 3, "erledigt_am": "2026-01-02 10:00:00+01"})
        self.assertEqual((a["titel"], a["vertrag_id"], a["bezug"], a["status"]), ("Pachtzins prüfen", 9, "PACHTENDE",
                                                                                   "ERLEDIGT"))
        self.assertEqual(set(a) - {"id"}, set(gt.AUFGABE_SPALTEN["aufgabe"]) - {"id"})

    def test_gliederung_ddl_in_sync_issue_90(self):
        """Init-Skript 13 enthält die Laufzeit-DDL (Flurstücksgliederung) und deren aktuelle Versionsmarke."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "13_flurstuecksgliederung.sql").read_text(encoding="utf-8")
        self.assertIn(gl.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{gl.KEY_SCHEMA}', '{gl.SCHEMA_STAND}')", sql)

    def test_vertragsarten_ddl_in_sync_issue_143(self):
        """Init-Skript 14 enthält die Laufzeit-DDL (Vertragsarten) und deren Versionsmarke; Kürzel aus Bezeichnung."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "14_vertragsarten.sql").read_text(encoding="utf-8")
        self.assertIn(va.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{va.KEY_SCHEMA}', '{va.SCHEMA_STAND}')", sql)
        self.assertEqual(va.kuerzel_aus("Fischerei-Pacht (Teich)"), "FISCHEREI_PACHT_TEICH")
        self.assertEqual(va.kuerzel_aus("Grünflächen­pflege äußere"), "GRUENFLAECHENPFLEGE_AEUSSERE")
        arten = [{"code": "A", "bezeichnung": "Aktiv", "aktiv": True}, {"code": "I", "bezeichnung": "Inaktiv", "aktiv": False}]
        self.assertEqual(va.eintraege_fuer_auswahl(arten), [("Aktiv", "A")])
        self.assertEqual(va.eintraege_fuer_auswahl(arten, "I"), [("Aktiv", "A"), ("Inaktiv", "I")])
        self.assertEqual(va.eintraege_fuer_auswahl(arten, "X"), [("Aktiv", "A"), ("X", "X")])

    def test_vertragstext_ddl_in_sync_issue_152(self):
        """Init-Skript 15 enthält die Laufzeit-DDL (Vertragsgenerator) und deren Versionsmarke."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "15_vertragstext.sql").read_text(encoding="utf-8")
        self.assertIn(vt.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{vt.KEY_SCHEMA}', '{vt.SCHEMA_STAND}')", sql)
        # jeder Abschnittstyp eines Grundgerüsts ist bekannt
        for _titel, typen in vt.VertragstextService.GRUNDGERUESTE.values():
            self.assertTrue(set(typen) <= set(vt.TYP_TITEL), typen)

    def test_knoepfe_ohne_bool_parameter(self):
        """Knöpfe/Aktionen nicht direkt mit Methoden verbinden, die optionale Parameter haben: clicked(bool) bzw.
        triggered(bool) übergibt sonst False – z. B. „Neu …“ ohne Eingabefenster oder „Löschen“ ohne Rückfrage."""
        befunde = []
        for f in sorted((ROOT_DIR / "qgis_plugin" / "kommunal_pacht" / "ui").rglob("*.py")):
            baum = ast.parse(f.read_text(encoding="utf-8"))
            for cls in [n for n in ast.walk(baum) if isinstance(n, ast.ClassDef)]:
                optional = {m.name for m in cls.body if isinstance(m, ast.FunctionDef)
                            and len(m.args.args) > 1 and m.args.defaults}
                for node in ast.walk(cls):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    if node.func.attr == "connect" and isinstance(node.func.value, ast.Attribute) \
                            and node.func.value.attr in ("clicked", "triggered", "toggled"):
                        ziele = node.args[:1]
                    elif node.func.attr == "addAction" and len(node.args) >= 2:
                        ziele = node.args[1:2]
                    else:
                        continue
                    for z in ziele:
                        if isinstance(z, ast.Attribute) and isinstance(z.value, ast.Name) and z.value.id == "self" \
                                and z.attr in optional and z.attr not in ("_on_art_geaendert",):
                            befunde.append(f"{f.relative_to(ROOT_DIR)}:{node.lineno} {cls.name}.{z.attr}")
        self.assertEqual(befunde, [], "mit lambda verbinden: " + ", ".join(befunde))

    def test_nutzungsarten_ddl_in_sync_issue_165(self):
        """Init-Skript 16 enthält die Laufzeit-DDL (Nutzungsarten) und deren Versionsmarke; ALKIS-Liste eindeutig."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "16_nutzungsarten.sql").read_text(encoding="utf-8")
        self.assertIn(na.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{na.KEY_SCHEMA}', '{na.SCHEMA_STAND}')", sql)
        codes = [c for c, *_ in na.ALKIS_NUTZUNGSARTEN]
        schluessel = [(o, m) for _c, _b, o, m, _p, _s in na.ALKIS_NUTZUNGSARTEN]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(len(schluessel), len(set(schluessel)))
        self.assertTrue({o for o, _m in schluessel} <= set(na.ALKIS_TABELLEN))
        self.assertEqual(na.NutzungsartService.herkunft({"quelle": "ALKIS", "alkis_objektart": "AX_Landwirtschaft",
                                                          "alkis_veg_merkmal": 1020}), "ALKIS: Landwirtschaft 1020")
        self.assertEqual(na.NutzungsartService.herkunft({"quelle": "EIGEN"}), "eigene")

    def test_raeumliche_abfrage_auswerten_issue_168(self):
        """Bedingungen teilweise (mit Mindestanteil), vollständig, Abstand; Linien-Gebiet; Export CSV/XLSX."""
        from qgis.core import QgsGeometry

        from qgis_plugin.kommunal_pacht.core import raeumliche_abfrage as ra

        def los(i, x0, y0, b=100, h=100):
            return {"pacht_flaeche_id": i, "vertrag_id": 10 + i, "vertragsnummer": f"V-{i}", "los_bezeichnung": f"Los {i}",
                    "paechter_name": "Test", "nutzungsart": "Acker", "status": "AKTIV", "flaeche_m2": b * h,
                    "wkt": f"POLYGON(({x0} {y0},{x0 + b} {y0},{x0 + b} {y0 + h},{x0} {y0 + h},{x0} {y0}))"}

        lose = [los(1, 0, 0), los(2, 1000, 0), los(3, 0, 400)]   # 3: 300 m nördlich von Gebiet A
        gebiete = [ra.Gebiet(QgsGeometry.fromWkt("POLYGON((-50 -50,30 -50,30 100,-50 100,-50 -50))"), "A"),   # 30 % von Los 1
                   ra.Gebiet(QgsGeometry.fromWkt("POLYGON((900 -100,1200 -100,1200 200,900 200,900 -100))"), "B")]  # Los 2 ganz
        t = {x.los["pacht_flaeche_id"]: x for x in ra.auswerten(lose, gebiete, ra.SCHNEIDET)}
        self.assertEqual(sorted(t), [1, 2])
        self.assertEqual((t[1].im_gebiet_m2, t[1].anteil, t[1].abstand_m, t[1].gebiete), (3000.0, 30.0, 0.0, ["A"]))
        self.assertEqual((t[2].anteil, t[2].gebiete), (100.0, ["B"]))
        self.assertEqual([x.los["pacht_flaeche_id"] for x in ra.auswerten(lose, gebiete, ra.SCHNEIDET, mindestanteil=50)], [2])
        self.assertEqual([x.los["pacht_flaeche_id"] for x in ra.auswerten(lose, gebiete, ra.VOLLSTAENDIG)], [2])
        a = {x.los["pacht_flaeche_id"]: x for x in ra.auswerten(lose, gebiete, ra.ABSTAND, abstand_m=500)}
        self.assertEqual(sorted(a), [1, 2, 3])
        self.assertEqual((a[3].abstand_m, a[3].anteil, a[3].gebiete), (300.0, 0.0, ["A"]))
        self.assertEqual(sorted(x.los["pacht_flaeche_id"] for x in ra.auswerten(lose, gebiete, ra.ABSTAND, abstand_m=200)),
                         [1, 2])
        # Linie (z. B. Gewässer): teilweise = berührt, ohne Fläche; Abstand zur Linie
        bach = [ra.Gebiet(QgsGeometry.fromWkt("LINESTRING(50 -100, 50 600)"), "Bach")]
        self.assertEqual(sorted(x.los["pacht_flaeche_id"] for x in ra.auswerten(lose, bach, ra.SCHNEIDET)), [1, 3])
        self.assertEqual(ra.auswerten(lose, bach, ra.VOLLSTAENDIG), [])
        self.assertEqual([x.los["pacht_flaeche_id"] for x in ra.auswerten(lose, bach, ra.ABSTAND, abstand_m=1000)],
                         [1, 2, 3])
        self.assertEqual(ra.auswerten(lose, [], ra.SCHNEIDET), [])
        with self.assertRaises(ValueError):
            ra.auswerten(lose, gebiete, "gibt_es_nicht")
        # Export
        with tempfile.TemporaryDirectory() as tmp:
            csv_pfad = ra.export_csv(list(t.values()), Path(tmp) / "e.csv")
            text = csv_pfad.read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(text[0].split(";")[:3], ["Vertrag-Nr.", "Pächter", "Pachtlos"])
            self.assertIn("30,0", text[1])
            xlsx = ra.export_xlsx(list(t.values()), Path(tmp) / "e.xlsx")
            from osgeo import ogr
            ds = ogr.Open(str(xlsx))
            lyr = ds.GetLayer(0)
            self.assertEqual(lyr.GetFeatureCount(), 2)
            f = lyr.GetNextFeature()
            self.assertEqual(f.GetField("Vertrag-Nr."), "V-1")
            self.assertAlmostEqual(f.GetFieldAsDouble("Anteil (%)"), 30.0)
            ds = None

    def test_lageplan_schriftfeld_verdeckt_nichts(self):
        """Maßstab und Format so, dass das Schriftfeld (auch mit Logozeile) keine Flurstücke verdeckt: Fall 57 × 28 m
        im Querformat (mit Logo 1:500 statt 1:250) und zufällige Ausdehnungen gegen die tatsächliche Platzierung."""
        import random

        # wie gemeldet: ohne Logo 1:250 und über dem Schriftfeld; mit Logozeile (82 mm) passt das nicht mehr
        bb = lb.Bbox(0, 0, 57, 28)
        self.assertEqual(lb.plane_blaetter([bb], schriftfeld_mm=(92, 62))[0].massstab, 250)
        self.assertEqual(lb.plane_blaetter([bb], schriftfeld_mm=(92, 82))[0].massstab, 500)
        self.assertEqual(lb.plane_blaetter([bb])[0].massstab, 250)  # ohne Schriftfeld wie bisher

        def ueberlappt(blatt, sf):
            rb, rh = lb.kartenrahmen_mm(blatt.format)
            cx, cy = lb.kartenmitte(blatt, sf)
            m = blatt.massstab / 1000.0
            x0 = rb / 2 + (blatt.bbox.xmin - cx) / m
            x1 = rb / 2 + (blatt.bbox.xmax - cx) / m
            y0 = rh / 2 - (blatt.bbox.ymax - cy) / m   # oben (mm, nach unten wachsend)
            y1 = rh / 2 - (blatt.bbox.ymin - cy) / m
            im_rahmen = x0 >= -0.01 and y0 >= -0.01 and x1 <= rb + 0.01 and y1 <= rh + 0.01
            schriftfeld = x1 > rb - sf[0] + 0.01 and y1 > rh - sf[1] + 0.01
            return schriftfeld, im_rahmen

        zufall = random.Random(4711)
        for _ in range(500):
            b, h = zufall.uniform(5, 3000), zufall.uniform(5, 3000)
            sf = (92.0, zufall.choice([62.0, 82.0]))
            blatt = lb.plane_blaetter([lb.Bbox(1000, 2000, 1000 + b, 2000 + h)], schriftfeld_mm=sf)[0]
            verdeckt, im_rahmen = ueberlappt(blatt, sf)
            self.assertFalse(verdeckt, (b, h, sf, blatt.format, blatt.massstab))
            self.assertTrue(im_rahmen, (b, h, sf, blatt.format, blatt.massstab))

    def test_lageplan_uebersicht_verdeckt_nichts_issue_261(self):
        """Übersichtsfenster unten links: Flächen liegen weder unter ihm noch unter dem Schriftfeld (unten rechts) und
        bleiben im Rahmen; ohne Fenster bleibt die Planung wie bisher."""
        import random

        def lage(blatt, sf, ue):
            rb, rh = lb.kartenrahmen_mm(blatt.format)
            cx, cy = lb.kartenmitte(blatt, sf, uebersicht_mm=ue)
            m = blatt.massstab / 1000.0
            x0 = rb / 2 + (blatt.bbox.xmin - cx) / m
            x1 = rb / 2 + (blatt.bbox.xmax - cx) / m
            y0 = rh / 2 - (blatt.bbox.ymax - cy) / m
            y1 = rh / 2 - (blatt.bbox.ymin - cy) / m
            im_rahmen = x0 >= -0.01 and y0 >= -0.01 and x1 <= rb + 0.01 and y1 <= rh + 0.01
            schriftfeld = x1 > rb - sf[0] + 0.01 and y1 > rh - sf[1] + 0.01
            fenster = x0 < ue[0] - 0.01 and y1 > rh - ue[1] + 0.01
            return schriftfeld or fenster, im_rahmen

        zufall = random.Random(261)
        for _ in range(500):
            b, h = zufall.uniform(5, 3000), zufall.uniform(5, 3000)
            sf = (92.0, zufall.choice([62.0, 82.0]))
            ue = (zufall.uniform(18, 40), zufall.uniform(18, 40))
            bbox = lb.Bbox(1000, 2000, 1000 + b, 2000 + h)
            blatt = lb.plane_blaetter([bbox], schriftfeld_mm=sf, uebersicht_mm=ue)[0]
            verdeckt, im_rahmen = lage(blatt, sf, ue)
            self.assertFalse(verdeckt, (b, h, sf, ue, blatt.format, blatt.massstab))
            self.assertTrue(im_rahmen, (b, h, sf, ue, blatt.format, blatt.massstab))
            # das Fenster kostet höchstens Maßstab, nie Fläche: ohne Fenster nie gröber
            ohne = lb.plane_blaetter([bbox], schriftfeld_mm=sf)[0]
            self.assertLessEqual(ohne.massstab, blatt.massstab)
        # ohne Fenster unverändert: über dem Schriftfeld bzw. links daneben
        blatt = lb.plane_blaetter([lb.Bbox(0, 0, 57, 28)], schriftfeld_mm=(92, 62))[0]
        cx, cy = lb.kartenmitte(blatt, (92, 62))
        self.assertAlmostEqual(cx, 28.5)
        self.assertAlmostEqual(cy, 14 - 31 * blatt.massstab / 1000.0)

    def test_hilfe_abschnitte_issue_121(self):
        """Abschnitte über Marker bzw. Sprungmarke, Codeblöcke, „Was ist neu“ der installierten Version."""
        from qgis_plugin.kommunal_pacht.core import hilfe

        text = "\n".join([
            "# Titel", "Einleitung", "<!-- hilfe: zwei -->", "## 2. Zwei", "Text zwei", "```bash", "# kein Kopf",
            "```", "### 2.1 Unter", "Text unter", "<!-- hilfe: drei -->", "", "## 3. Drei", "Text drei",
            "<!-- hilfe: verwaist -->", "Kein Kopf direkt danach",
        ])
        # Leerzeilen zwischen Marker und Überschrift sind erlaubt, Text nicht
        self.assertEqual(set(hilfe.marker(text)), {"zwei", "drei"})
        self.assertEqual(hilfe.alle_marker(text), ["zwei", "drei", "verwaist"])
        zwei = hilfe.abschnitt(text, "zwei")
        self.assertTrue(zwei.startswith("## 2. Zwei"))
        self.assertIn("# kein Kopf", zwei)
        self.assertIn("### 2.1 Unter", zwei)
        self.assertNotIn("Drei", zwei)
        self.assertNotIn("<!--", zwei)
        self.assertEqual(hilfe.abschnitt_zu_slug(text, "21-unter").splitlines()[0], "### 2.1 Unter")
        self.assertIsNone(hilfe.abschnitt(text, "gibt-es-nicht"))
        # Inhaltsverzeichnis aus den Überschriften: jeder Eintrag führt zu seinem Abschnitt, auch im echten Handbuch
        self.assertIn("- [2. Zwei](#2-zwei)", hilfe.inhaltsverzeichnis(text))
        self.assertIn("  - [2.1 Unter](#21-unter)", hilfe.inhaltsverzeichnis(text))
        import re
        handbuch = (ROOT_DIR / hilfe.HANDBUCH).read_text(encoding="utf-8")
        for titel, sprung in re.findall(r"\[(.+)\]\(#([^)]+)\)", hilfe.inhaltsverzeichnis(handbuch)):
            self.assertTrue(hilfe.abschnitt_zu_slug(handbuch, sprung).lstrip("#").strip().startswith(titel), sprung)
        # Changelog: Abschnitt der installierten Version (sonst fehlt „Was ist neu“ nach einem Release)
        version = hilfe.plugin_version()
        neu = hilfe.neuigkeiten((ROOT_DIR / hilfe.CHANGELOG).read_text(encoding="utf-8"), version)
        self.assertIsNotNone(neu, f"CHANGELOG.md hat keinen Abschnitt „## {version} – …“")
        self.assertNotIn("\n## ", neu)

    def test_hilfe_marker_und_paket_issue_121(self):
        """Jede Hilfe-ID im Code hat einen Marker im Handbuch (und umgekehrt); das Paket enthält die Hilfe."""
        import importlib.util
        import re
        import zipfile

        from qgis_plugin.kommunal_pacht.core import hilfe

        handbuch = (ROOT_DIR / hilfe.HANDBUCH).read_text(encoding="utf-8")
        code = "\n".join(p.read_text(encoding="utf-8")
                         for p in (ROOT_DIR / "qgis_plugin" / "kommunal_pacht").rglob("*.py") if "vendor" not in p.parts)
        im_code = set(re.findall(r'hilfe_id\s*=\s*"([a-z0-9-]+)"', code)) \
            | set(re.findall(r'zeige_hilfe\([^,()]*,\s*"([a-z0-9-]+)"', code)) \
            | set(re.findall(r'hilfe_einbauen\(self,\s*"([a-z0-9-]+)"', code))
        alle = hilfe.alle_marker(handbuch)
        self.assertEqual(len(alle), len(set(alle)), "Marker doppelt")
        self.assertEqual(set(alle), set(hilfe.marker(handbuch)), "Marker ohne direkt folgende Überschrift")
        self.assertEqual(im_code - set(alle), set(), "Hilfe-ID im Code ohne Marker im Handbuch")
        self.assertEqual(set(alle) - im_code, set(), "Marker im Handbuch, den der Code nicht verwendet")

        spec = importlib.util.spec_from_file_location("package_plugin", ROOT_DIR / "scripts" / "package_plugin.py")
        paket = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(paket)
        with tempfile.TemporaryDirectory() as tmp:
            datei = paket.main(Path(tmp))
            namen = set(zipfile.ZipFile(datei).namelist())
        bilder = [str(Path(hilfe.HANDBUCH).parent / b) for b in hilfe.bildpfade(handbuch)]
        erwartet = {f"kommunal_pacht/hilfe/{p}" for p in [hilfe.HANDBUCH, hilfe.CHANGELOG] + bilder}
        self.assertTrue(bilder, "Handbuch ohne Bilder")
        self.assertEqual(erwartet - namen, set())
        self.assertIn("kommunal_pacht/core/hilfe.py", namen)
        # Lizenz und Hinweise gehen mit jeder Weitergabe mit (GPL-3.0, Apache-2.0 des Kerns)
        for name in ("LICENSE", "NOTICE", "THIRD-PARTY-NOTICES.md", "_kern/LICENSE", "_kern/NOTICE"):
            self.assertIn(f"kommunal_pacht/{name}", namen)

    def test_jeder_dialog_hat_hilfe_issue_121(self):
        """Jeder Dialog des Plugins baut die Kontexthilfe ein (Knopf „Hilfe“ und F1)."""
        ohne = []
        for p in sorted((ROOT_DIR / "qgis_plugin" / "kommunal_pacht" / "ui").rglob("*.py")):
            for k in ast.parse(p.read_text(encoding="utf-8")).body:
                if isinstance(k, ast.ClassDef) and any(getattr(b, "id", "") in ("QDialog", "QWizard") for b in k.bases):
                    init = next((f for f in k.body if isinstance(f, ast.FunctionDef) and f.name == "__init__"), None)
                    aufrufe = [c for c in ast.walk(init)] if init else []
                    if not any(isinstance(c, ast.Call) and getattr(c.func, "id", "") == "hilfe_einbauen" for c in aufrufe):
                        ohne.append(f"{p.name}:{k.name}")
        self.assertEqual(ohne, [])

    def test_schema_versionsmarken_in_sync_issue_49(self):
        """Neuinstallationen erhalten die aktuellen Versionsmarken, sonst bräuchte der erste Start DDL-Rechte."""
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "09_rechte_arbeitsplatz.sql").read_text(encoding="utf-8")
        self.assertIn(f"('{dok.KEY_SCHEMA}', '{dok.SCHEMA_STAND}')", sql)
        self.assertIn(f"('{rp.KEY_SCHEMA_ALKIS}', '{rp.SCHEMA_STAND_ALKIS}')", sql)
        self.assertIn("pacht_arbeitsplatz", sql)

    def test_zusammenfuehrung_schema_und_pauschal_issue_27(self):
        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "08_vertrag_zusammenfuehrung.sql").read_text(encoding="utf-8")
        self.assertIn(zf.SCHEMA_DDL.strip(), sql)
        opts = zf.ZusammenfuehrungService.pauschal_optionen([
            {"vertragsnummer": "A", "pachtzins_pauschal_eur": 100},
            {"vertragsnummer": "B", "pachtzins_pauschal_eur": None},
            {"vertragsnummer": "C", "pachtzins_pauschal_eur": 50.5},
        ])
        self.assertEqual([w for _, w in opts], [None, 100, 50.5, 150.5])
        self.assertIn("wie A", opts[1][0])
        self.assertIn("Summe", opts[-1][0])
        self.assertEqual(len(zf.ZusammenfuehrungService.pauschal_optionen([{"vertragsnummer": "A", "pachtzins_pauschal_eur": None}])), 1)

    def test_dokumente_in_vertragsliste_hilfsfunktionen_issue_33(self):
        """Symbole, Tooltip und Dokumentfilter der Vertragsliste; Sortierschlüssel der Tabellen."""
        # reine Hilfsfunktionen der UI-Module – ohne laufende QGIS-Oberfläche nutzbar
        from qgis_plugin.kommunal_pacht.ui.framework import table_utils as tu
        from qgis_plugin.kommunal_pacht.ui.panels import vertraege_panel as vp

        mit_beidem = {"dokumente": [
            {"art": "LAGEPLAN", "bezeichnung": "Lageplan", "symbol": "🗺", "anzahl": 2, "version": None, "erstellt_am": "30.10.2026"},
            {"art": "VERTRAG_SCAN", "bezeichnung": "Pachtvertrag (Scan)", "symbol": "📄", "anzahl": 1, "version": 3, "erstellt_am": "31.10.2026"},
        ]}
        ohne = {"dokumente": []}
        nur_plan = {"dokumente": mit_beidem["dokumente"][:1]}
        self.assertEqual(vp.dok_symbole(mit_beidem), "🗺 📄")
        self.assertEqual(vp.dok_symbole(ohne), "")
        tip = vp.dok_tooltip(mit_beidem)
        self.assertIn("Lageplan (2 Blatt, 30.10.2026)", tip)
        self.assertIn("Version 3 aktiv", tip)
        self.assertEqual(vp.dok_tooltip(ohne), "Keine Dokumente")
        filter_ = dict(vp.DOK_FILTER)
        faelle = [mit_beidem, ohne, nur_plan]
        self.assertEqual([filter_["mit Dokumenten"](v) for v in faelle], [True, False, True])
        self.assertEqual([filter_["ohne Dokumente"](v) for v in faelle], [False, True, False])
        self.assertEqual([filter_["ohne Vertragsscan"](v) for v in faelle], [False, True, True])
        self.assertEqual([filter_["ohne Lageplan"](v) for v in faelle], [False, True, False])
        self.assertEqual([filter_["mit fälliger Aufgabe"](dict(v, aufgaben_faellig=n))
                          for v, n in zip(faelle, (0, 2, 0))], [False, True, False])
        self.assertEqual(sorted(["10", "9", "1.234,50", "", "02.01.2020", "31.12.2019"], key=tu.sort_key),
                         ["9", "10", "1.234,50", "31.12.2019", "02.01.2020", ""])
        self.assertEqual(sorted(["100,0 %", "9,5 %", "12,3 %"], key=tu.sort_key), ["9,5 %", "12,3 %", "100,0 %"])
        self.assertEqual(sorted(["1.234,00 €", "99,50 €", "-5", "unbefristet"], key=tu.sort_key),
                         ["-5", "99,50 €", "1.234,00 €", "unbefristet"])

    def test_dokumentation_links_und_anker(self):
        """Alle relativen Links (inkl. Sprungmarken) in README und Changelog zeigen auf vorhandene Ziele.
        Die Dokumentation selbst (kern/docs) prüft der Kern (kern/tests/test_doku.py)."""
        import re
        from urllib.parse import unquote

        def slug(text):
            text = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", text.strip().lower())
            return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")

        def anker(datei):
            return {slug(m.group(1)) for m in re.finditer(r"^#{1,6}\s+(.+)$", datei.read_text(encoding="utf-8"), re.M)}

        dateien = [ROOT_DIR / "README.md", ROOT_DIR / "CHANGELOG.md"]
        fehler = []
        for datei in dateien:
            for m in re.finditer(r"\]\(([^)\s]+)\)", datei.read_text(encoding="utf-8")):
                ziel = m.group(1)
                if ziel.startswith(("http", "mailto:")):
                    continue
                pfad, _, sprung = unquote(ziel).partition("#")
                ziel_datei = (datei.parent / pfad).resolve() if pfad else datei.resolve()
                if not ziel_datei.exists():
                    fehler.append(f"{datei.relative_to(ROOT_DIR)}: {ziel} (Datei fehlt)")
                elif sprung and ziel_datei.suffix == ".md" and sprung not in anker(ziel_datei):
                    fehler.append(f"{datei.relative_to(ROOT_DIR)}: {ziel} (Sprungmarke fehlt)")
        self.assertEqual(fehler, [])

    def test_nas_import_schutzabfrage_issue_47(self):
        """Fachdaten werden nur ausdrücklich und bei vorhandenen Verträgen nur nach Bestätigung geleert."""
        import contextlib
        import io

        from pachtkern.nas_importer import BESTAETIGUNG, pruefe_loeschung

        ausgabe = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(ausgabe))   # Warnmeldungen nicht in die Testausgabe
        leer = {"vertraege": 0, "parteien": 0, "dokumente": 0, "dateien": 0}
        voll = {"vertraege": 3, "parteien": 3, "dokumente": 2, "dateien": 1}
        pruefe_loeschung(voll, fachdaten_loeschen=False)                  # Standard: nichts wird gelöscht
        pruefe_loeschung(leer, fachdaten_loeschen=True)                   # leere Datenbank: keine Rückfrage
        with self.assertRaises(SystemExit):
            pruefe_loeschung(voll, fachdaten_loeschen=True)               # ohne Terminal und ohne --ja: Abbruch
        with self.assertRaises(SystemExit):
            pruefe_loeschung(voll, True, interaktiv=True, frage=lambda _t: "ja")   # falsche Eingabe
        pruefe_loeschung(voll, True, interaktiv=True, frage=lambda _t: BESTAETIGUNG)
        pruefe_loeschung(voll, True, bestaetigt=True)
        self.assertIn("3 Verträge", ausgabe.getvalue())
        self.assertIn("Dateisystem-Ablage", ausgabe.getvalue())

    def test_lageplan_schriftfeld_texte(self):
        """Schriftfeld: Gemarkung ohne Nummer, Flurstücke ohne Kennzeichen in Klammern."""
        from qgis_plugin.kommunal_pacht.core import lageplan as lp

        flst = [
            {"gemarkung": "Musterstadt", "gemarkungsnummer": 1245, "flurnummer": 3, "zaehler": 255, "nenner": 2,
             "flurstueckskennzeichen": "051245003002550002"},
            {"gemarkung": "Musterstadt", "gemarkungsnummer": 1245, "flurnummer": 0, "zaehler": 491, "nenner": None,
             "flurstueckskennzeichen": "051245000004910000"},
            {"gemarkung": None, "gemarkungsnummer": 1246, "flurnummer": None, "zaehler": 7, "nenner": None,
             "flurstueckskennzeichen": "x"},
        ]
        self.assertEqual(lp.gemarkungen_text(flst), "Musterstadt, Gemarkung 1246")
        self.assertEqual(lp.flurstuecke_text(flst), "Flur 3, Flst. 255/2\nFlst. 491\nFlst. 7")
        self.assertIn("weitere", lp.flurstuecke_text(flst * 3, max_zeilen=4))
        # mit Anteil an der Pachtfläche: „Fläche: … m²“ hinter der Flurstücksnummer (volle m², ohne Trennzeichen)
        mit = [dict(flst[0], verpachtet_m2=1234.56), dict(flst[1], verpachtet_m2=812), dict(flst[2], verpachtet_m2=None)]
        self.assertEqual(lp.flurstuecke_text(mit),
                         "Flur 3, Flst. 255/2, Fläche: 1235 m²\nFlst. 491, Fläche: 812 m²\nFlst. 7")
        self.assertEqual(lp.fmt_flaeche_m2(0.4), "0 m²")
        # nach Pachtflächen: Los-Bezeichnung und Fläche; ohne Bezeichnung „Pachtfläche <Nr>“ (aus der Abfrage)
        lose = [{"los": "Los 1 Wiese", "flaeche_m2": 1234.5, "gemarkungen": ["Musterstadt", "Beispielheim"]},
                {"los": "Pachtfläche 17", "flaeche_m2": 80, "gemarkungen": ["Musterstadt"]}]
        self.assertEqual(lp.pachtflaechen_text(lose),
                         "Los 1 Wiese, Fläche:\u00a01234\u00a0m²\nPachtfläche 17, Fläche:\u00a080\u00a0m²")
        self.assertEqual(lp.eintraege_text(lose), lp.pachtflaechen_text(lose))
        self.assertEqual(lp.pachtflaechen_text(lose * 4, max_zeilen=3).splitlines()[-1], "… und 6 weitere Pachtflächen")
        self.assertEqual(lp.gemarkungen_text(lose), "Musterstadt, Beispielheim")
        self.assertEqual(lp.eintraege_text([]), "")
        self.assertEqual(lp.fmt_flaeche_m2(24000.49), "24000 m²")

    def test_lageplan_blattplanung_issue_17(self):
        """Format-/Maßstabswahl, Mehrblatt-Aufteilung und Platzierung neben dem Schriftfeld (Issue #17)."""
        self.assertEqual(lb.runde_massstab(480), 500)
        self.assertEqual(lb.runde_massstab(1001), 1500)
        self.assertEqual(lb.runde_massstab(61000), 70000)
        # breites Objekt -> Querformat, hohes Objekt -> Hochformat
        self.assertEqual(lb.waehle_format(400, 100)[0], lb.QUER)
        self.assertEqual(lb.waehle_format(100, 400)[0], lb.HOCH)
        # Maßstab reicht für die Ausdehnung inkl. Puffer
        fmt, m = lb.waehle_format(400, 100)
        rb, rh = lb.kartenrahmen_mm(fmt)
        self.assertLessEqual(400 * lb.PUFFER * 1000 / m, rb)
        self.assertEqual(m, 2000)

        nah = [lb.Bbox(0, 0, 100, 80), lb.Bbox(150, 20, 260, 90)]
        fern = [lb.Bbox(20000, 0, 20100, 50)]
        blaetter = lb.plane_blaetter(nah + fern)
        self.assertEqual(len(blaetter), 2)
        self.assertEqual(blaetter[0].indizes, [0, 1])
        self.assertEqual(blaetter[1].indizes, [2])
        self.assertTrue(all(b.massstab <= lb.MAX_MASSSTAB_GEMEINSAM for b in blaetter))
        # sehr großes Einzelflurstück -> eigenes Blatt mit kleinerem Maßstab
        gross = lb.plane_blaetter([lb.Bbox(0, 0, 3000, 2000)])
        self.assertEqual(len(gross), 1)
        self.assertGreater(gross[0].massstab, lb.MAX_MASSSTAB_GEMEINSAM)

        # kleines Objekt wird oberhalb des Schriftfelds platziert (Kartenmitte nach Süden verschoben)
        b = lb.plane_blaetter([lb.Bbox(0, 0, 40, 20)])[0]
        cx, cy = lb.kartenmitte(b, (92.0, 62.0))
        self.assertAlmostEqual(cx, 20.0)
        self.assertLess(cy, 10.0)

    def test_all_plugin_python_files_compile_cleanly(self):
        plugin_dir = ROOT_DIR / "qgis_plugin" / "kommunal_pacht"
        py_files = list(plugin_dir.rglob("*.py"))
        self.assertGreaterEqual(len(py_files), 8)
        for py_file in py_files:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            self.assertIsNotNone(tree)

    def test_excel_importer_parsers_issue_4(self):
        """Prüft die Parser-Regeln für Pächter, Flurstücks-Normierung und Sammelzeilen (Issue #4)."""
        # 1. Einzelperson (Familienname Vorname)
        p1 = parse_tenant_name("Mustermann Erika")
        self.assertEqual(p1["nachname_oder_firma"], "Mustermann")
        self.assertEqual(p1["vorname"], "Erika")
        self.assertFalse(p1["ist_institution"])

        # 2. Verein / Institution
        p2 = parse_tenant_name("Musikverein")
        self.assertEqual(p2["nachname_oder_firma"], "Musikverein")
        self.assertIsNone(p2["vorname"])
        self.assertTrue(p2["ist_institution"])

        # 3. Flurstücks-Normierung (255/2 -> 051245-000-00255/002)
        toks, _ = parse_flurstueck_tokens("255/2")
        self.assertEqual(toks, [(255, 2)])
        self.assertEqual(format_norm_fsk("051245-000-", 255, 2), "051245-000-00255/002")

        # 4. Sammelangaben & Bereiche
        toks_multi, _ = parse_flurstueck_tokens("727/2 + 728/1+2")
        self.assertEqual(toks_multi, [(727, 2), (728, 1), (728, 2)])
        toks_range, _ = parse_flurstueck_tokens("2830-40")
        self.assertEqual(len(toks_range), 11)
        self.assertEqual(toks_range[0], (2830, None))
        self.assertEqual(toks_range[-1], (2840, None))

    def test_nutzungsart_summen_issue_14(self):
        """Fläche je Nutzungsart und Anteil an der Gesamtfläche gleichen Status (Issue #14)."""
        rows = [
            {"vertrag_id": 1, "status": "AKTIV", "nutzungsart_code": "ACKER", "nutzungsart_bezeichnung": "Ackerland", "flaeche_m2": 30000},
            {"vertrag_id": 1, "status": "AKTIV", "nutzungsart_code": "GRUENLAND", "nutzungsart_bezeichnung": "Grünland", "flaeche_m2": 5000},
            {"vertrag_id": 2, "status": "AKTIV", "nutzungsart_code": "ACKER", "nutzungsart_bezeichnung": "Ackerland", "flaeche_m2": 90000},
            {"vertrag_id": 3, "status": "ABGELAUFEN", "nutzungsart_code": "ACKER", "nutzungsart_bezeichnung": "Ackerland", "flaeche_m2": 10000},
        ]
        aktiv = nutzungsart_summen(rows, {1}, "AKTIV")
        self.assertEqual([r["code"] for r in aktiv], ["ACKER", "GRUENLAND"])
        self.assertAlmostEqual(aktiv[0]["flaeche_ha"], 3.0)
        self.assertAlmostEqual(aktiv[0]["gesamt_ha"], 12.0)
        self.assertAlmostEqual(aktiv[0]["anteil_prozent"], 25.0)
        self.assertAlmostEqual(aktiv[1]["anteil_prozent"], 100.0)

        alle = nutzungsart_summen(rows, {1, 3}, "")
        self.assertAlmostEqual(alle[0]["flaeche_ha"], 4.0)
        self.assertAlmostEqual(alle[0]["gesamt_ha"], 13.0)

        self.assertEqual(nutzungsart_summen(rows, {3}, "AKTIV"), [])

    def test_vertragsscan_erkennung_blockform_issue_22(self):
        """Parteienblock „zwischen … und …“, Flurstücksliste, Laufzeit, Pachtzins, Fristen (Issue #22)."""
        f = _scan_felder("landpacht_blockform.txt")
        self.assertEqual(f["verpaechter"].wert, "Gemeinde Musterstadt am Berg")
        p = f["paechter"].wert
        self.assertEqual((p.anrede, p.vorname, p.nachname_oder_firma), ("Herr", "Karl", "Beispiel"))
        self.assertEqual((p.strasse_hausnr, p.plz, p.ort), ("Beispielheimer Straße 12", "12345", "Musterstadt am Berg"))
        self.assertEqual(p.betriebsnummer_lw, "099990123")
        flst = f["flurstuecke"].wert
        self.assertEqual([a.nummer for a in flst], ["412/1", "1424", "5352"])
        self.assertTrue(all(a.gemarkung == "Musterstadt" and a.flur == 0 for a in flst))
        self.assertEqual(flst[0].flaeche_m2, 8512.0)
        self.assertEqual(f["vertragsart"].wert, "LANDPACHT")
        self.assertEqual(f["nutzungsart"].wert, "GRUENLAND")
        self.assertEqual(f["pachtbeginn"].wert, date(2019, 10, 1))
        self.assertEqual(f["pachtende"].wert, date(2031, 9, 30))
        self.assertEqual(f["pachtzins"].wert, {"betrag": 345.5, "bezug": "JAHR"})
        self.assertEqual(f["zahlungsweise"].wert, "JAEHRLICH")
        self.assertEqual(f["faelligkeitstag"].wert, "01.10.")
        self.assertEqual(f["kuendigungsfrist_monate"].wert, 6)
        self.assertEqual(f["auto_verlaengerung_jahre"].wert, 1)
        self.assertEqual(f["vertragsnummer"].wert, "LP-2019-014")
        self.assertEqual(f["aktenzeichen"].wert, "23.4-7711/2019")
        self.assertEqual(f["vertragsdatum"].wert, date(2019, 8, 12))
        self.assertIn("Gewässerrandstreifen", f["besondere_vereinbarungen"].wert)
        self.assertEqual(f["pachtbeginn"].seite, 1)
        self.assertIn("01.10.2019", f["pachtbeginn"].beleg)

    def test_vertragsscan_erkennung_ocr_fehler_und_tabelle_issue_22(self):
        """Etikettform mit OCR-Fehlern (fehlende Umlaute, „Flurstiick“) und Flurstückstabelle (Issue #22)."""
        f = _scan_felder("kleingarten_etikett_ocr.txt")
        self.assertEqual(f["verpaechter"].wert, "Stadt Musterstadt")
        p = f["paechter"].wert
        self.assertEqual((p.anrede, p.vorname, p.nachname_oder_firma, p.strasse_hausnr), ("Frau", "Erika", "Mustermann", "Gartenweg 3a"))
        a = f["flurstuecke"].wert
        self.assertEqual([(x.gemarkung, x.flur, x.nummer, x.flaeche_m2) for x in a], [("Musterstadt", 2, "205", 450.0)])
        self.assertEqual(f["vertragsart"].wert, "KLEINGARTEN")
        self.assertEqual(f["pachtbeginn"].wert, date(2021, 4, 1))
        self.assertTrue(f["unbefristet"].wert)
        self.assertFalse(f["pachtende"].gefunden)
        self.assertEqual(f["pachtzins"].wert, {"betrag": 0.5, "bezug": "QM"})
        self.assertEqual(f["zahlungsweise"].wert, "HALBJAEHRLICH")
        self.assertEqual(f["faelligkeitstag"].wert, "01.04./01.10.")
        self.assertEqual(f["kuendigungsfrist_monate"].wert, 3)
        self.assertFalse(f["vertragsnummer"].gefunden)

        f = _scan_felder("tabelle_hektarpreis.txt")
        p = f["paechter"].wert
        self.assertEqual((p.nachname_oder_firma, p.vorname, p.plz), ("Exempel", "Martin", "12345"))
        self.assertEqual([(x.gemarkung, x.flur, x.nummer, x.flaeche_m2) for x in f["flurstuecke"].wert],
                         [("1245", 0, "7446", 12034.0), ("1245", 0, "5352", 4410.0)])
        self.assertEqual(f["nutzungsart"].wert, "ACKER")
        self.assertEqual((f["pachtbeginn"].wert, f["pachtende"].wert), (date(1998, 11, 1), date(2010, 10, 31)))
        self.assertEqual(f["pachtzins"].wert, {"betrag": 380.0, "bezug": "HA"})
        self.assertEqual(f["zahlungsweise"].wert, "QUARTALSWEISE")
        self.assertEqual(f["kuendigungsfrist_monate"].wert, 12)
        self.assertEqual(f["auto_verlaengerung_jahre"].wert, 2)
        self.assertEqual(f["vertragsnummer"].wert, "98/17")
        self.assertEqual(f["vertragsart"].sicherheit, vx.UNSICHER)

        # Textebene mit Windows-Zeilenenden (pypdfium2): gleiches Ergebnis wie mit \n
        text = (SCAN_FIXTURES / "landpacht_blockform.txt").read_text(encoding="utf-8")
        lf, crlf = vx.extrahiere([text]), vx.extrahiere([text.replace("\n", "\r\n")])
        self.assertEqual({k: repr(f.wert) for k, f in crlf.items()}, {k: repr(f.wert) for k, f in lf.items()})
        self.assertEqual(crlf["paechter"].wert.strasse_hausnr, "Beispielheimer Straße 12")

        # leerer Text: nichts erkannt, alles „fehlt“, Metadaten bleiben serialisierbar
        leer = vx.extrahiere([""])
        self.assertTrue(all(not fe.gefunden for k, fe in leer.items() if k != "unbefristet"))
        import json
        json.dumps(vx.felder_als_json(_scan_felder("landpacht_blockform.txt")))

    def test_namensregeln_paechter_erkennen(self):
        """Regelwerk der Namenserkennung: Artikel und Anreden sind kein Name, Firmen an der Rechtsform, Vereine an
        „e. V.“ bzw. der Bezeichnung, Einrichtungen und Betriebe, Ansprechpartner, Personen; eigene Einträge."""
        from pachtkern import namensregeln as nr

        r = nr.STANDARD

        def z(block):
            p = r.zerlege(block)
            return p.art, p.nachname_oder_firma, p.vorname, p.anrede, p.ansprechpartner

        # der gemeldete Fall: „der Firma“ / Name / Ansprechpartner – der Pächter heißt nie „der“
        p = r.zerlege("der Firma\nMüller Agrar GmbH & Co. KG\nAnsprechpartner: Herr Hans Mühlmuster\nIndustriestraße 12\n"
                      "12346 Beispielheim am Fluss")
        self.assertEqual((p.art, p.nachname_oder_firma, p.vorname, p.anrede, p.ansprechpartner),
                         (nr.FIRMA, "Müller Agrar GmbH & Co. KG", "", "Firma", "Hans Mühlmuster"))
        self.assertEqual((p.strasse_hausnr, p.plz, p.ort), ("Industriestraße 12", "12346", "Beispielheim am Fluss"))
        for kein_name in ("der", "der Firma", "Herrn", "die", "vertreten durch", "Frau", "123", "A", ""):
            self.assertFalse(r.ist_name(kein_name), kein_name)
            self.assertEqual(r.zerlege(kein_name).nachname_oder_firma, "", kein_name)
        for name in ("Müller", "Li", "Hof Schulze-Berge GbR", "TSV Musterstadt"):
            self.assertTrue(r.ist_name(name), name)
        # Firmen an der Rechtsform, auch ohne „Firma“ davor und mit Person daneben
        self.assertEqual(z("Firma Agrar Müller GbR\nFeldweg 7\n12345 Musterstadt"),
                         (nr.FIRMA, "Agrar Müller GbR", "", "Firma", ""))
        self.assertEqual(z("Müller Agrar GmbH\nHans Mühlmuster\nHauptstr. 1"),
                         (nr.FIRMA, "Müller Agrar GmbH", "", "Firma", "Hans Mühlmuster"))
        self.assertEqual(z("Fa. Exempel & Söhne, Inh. Karl Exempel"), (nr.FIRMA, "Exempel & Söhne", "", "Firma", "Karl Exempel"))
        self.assertEqual(z("Agrar GmbH\nvertreten durch die Geschäftsführerin Frau Dr. Eva Leitermann")[4], "Eva Leitermann")
        # Vereine: „e. V.“ in allen Schreibweisen, Bezeichnungen, Kürzel
        for verein in ("Musikverein Musterstadt e.V.", "Musikverein Musterstadt e. V.", "Sportfreunde Musterstadt eV",
                       "TSV Musterstadt 1900", "Narrenzunft Bergwichtel", "Obst- und Gartenbauverein Musterstadt"):
            self.assertEqual(r.art(verein), nr.VEREIN, verein)
        self.assertEqual(z("dem Musikverein Musterstadt e.V.\nvertreten durch den 1. Vorsitzenden Herrn Peter Kleinmuster\n"
                           "Schulstr. 3, 12345 Musterstadt"),
                         (nr.VEREIN, "Musikverein Musterstadt e.V.", "", "", "Peter Kleinmuster"))
        self.assertEqual(z("TSV Musterstadt 1900\nz. Hd. Frau Sabine Maiermuster\nPostfach 12")[4], "Sabine Maiermuster")
        # Einrichtungen und Betriebe; Zusätze gehören zur Bezeichnung
        self.assertEqual(z("Freiwillige Feuerwehr Musterstadt, Abteilung Nord, Kommandant Fritz Langmuster, Hauptstraße 1"),
                         (nr.EINRICHTUNG, "Freiwillige Feuerwehr Musterstadt, Abteilung Nord", "", "", "Fritz Langmuster"))
        self.assertEqual(z("Evangelische Kirchengemeinde Musterstadt\nvertreten durch\nPfarrer Thomas Rothmuster\nKirchplatz 2"),
                         (nr.EINRICHTUNG, "Evangelische Kirchengemeinde Musterstadt", "", "", "Thomas Rothmuster"))
        self.assertEqual(z("der Schäferei Wolfmuster\nInhaber: Georg Wolfmuster"), (nr.BETRIEB, "Schäferei Wolfmuster", "", "", "Georg Wolfmuster"))
        self.assertEqual(z("die Erbengemeinschaft Hubermuster, vertreten durch Frau Anna Hubermuster, Bergstr. 5")[1:5:3],
                         ("Erbengemeinschaft Hubermuster", "Anna Hubermuster"))
        # Personen: Reihenfolge, Titel, Adelsprädikat, Eheleute; Anrede allein leitet die nächste Zeile ein
        self.assertEqual(z("Herrn Karl Beispiel\nBeispielheimer Straße 12"), (nr.PERSON, "Beispiel", "Karl", "Herr", ""))
        self.assertEqual(z("Mustermann, Max\nGartenweg 3a, 12345 Musterstadt"), (nr.PERSON, "Mustermann", "Max", "", ""))
        self.assertEqual(z("Herrn\nWalter Viktormuster\nBeispielheimer Str. 112"), (nr.PERSON, "Viktormuster", "Walter", "Herr", ""))
        self.assertEqual(z("Herrn Dr. Hans-Peter von der Heide\nSchlossallee 1"),
                         (nr.PERSON, "von der Heide", "Hans-Peter", "Herr Dr.", ""))
        self.assertEqual(z("Eheleute Hans und Maria Probstmann, Lindenweg 4"), (nr.PERSON, "Probstmann", "Hans und Maria", "Eheleute", ""))
        # zuerst die Person, danach der Betrieb: Pächter ist die Person, der Betrieb bleibt für den Abgleich
        p = r.zerlege("Exempel, Martin\nHofgut Exempelhof GbR\nExempelweg 2\n12345 Musterstadt")
        self.assertEqual((p.nachname_oder_firma, p.vorname, p.weitere_namen), ("Exempel", "Martin", ["Hofgut Exempelhof GbR"]))
        # Abgleich mit dem Bestand: Rechtsform und Anrede zählen nicht, der Betrieb neben der Person zählt
        self.assertEqual(r.vergleichsform("Müller Agrar GmbH & Co. KG"), "müller agrar")
        self.assertEqual(vs.bewerte_partei(vx.Partei(nachname_oder_firma="Müller Agrar GmbH"),
                                           {"nachname_oder_firma": "Firma Müller Agrar"}), 1.0)
        self.assertEqual(vs.bewerte_partei(p, {"nachname_oder_firma": "Hofgut Exempelhof", "vorname": "Martin"}), 1.0)
        self.assertLess(vs.bewerte_partei(vx.Partei(nachname_oder_firma="Müller Agrar GmbH"),
                                          {"nachname_oder_firma": "Schulze Bau GmbH"}), 0.6)
        # eigene Einträge aus den Stammdaten
        eigen = nr.Regeln.aus_einstellung('{"kein_name": ["Bewerber"], "rechtsformen": ["XYZ-Ges."], '
                                          '"organisationen": ["Backhaus"], "ansprechpartner": ["Platzwart"]}')
        self.assertEqual(r.art("Dorfbackhaus Musterstadt"), "")
        self.assertEqual(eigen.art("Dorfbackhaus Musterstadt"), nr.EINRICHTUNG)
        self.assertEqual(eigen.art("Meier XYZ-Ges."), nr.FIRMA)
        self.assertFalse(eigen.ist_name("Bewerber"))
        p = eigen.zerlege("Dorfbackhaus Musterstadt\nPlatzwart: Otto Kern")
        self.assertEqual((p.nachname_oder_firma, p.ansprechpartner), ("Dorfbackhaus Musterstadt", "Otto Kern"))
        self.assertEqual(nr.eigene_regeln("kaputt{")["kein_name"], [])
        self.assertEqual(set(nr.eigene_regeln(None)), set(nr.KATEGORIEN))
        # im ganzen Vertrag (Blockform): der Pächter ist die Firma, nicht „der“
        text = (ROOT_DIR / "tests" / "fixtures" / "vertragsscan" / "landpacht_blockform.txt").read_text(encoding="utf-8")
        text = text.replace("Herrn Karl Beispiel\nBeispielheimer Straße 12", "der Firma\nBeispiel Landtechnik GmbH\n"
                            "Ansprechpartner: Karl Beispiel\nBeispielheimer Straße 12")
        pa = vx.extrahiere([text])["paechter"].wert
        self.assertEqual((pa.nachname_oder_firma, pa.ansprechpartner, pa.art),
                         ("Beispiel Landtechnik GmbH", "Karl Beispiel", nr.FIRMA))

    def test_vertragsscan_partei_und_aehnlichkeit_issue_22(self):
        p = vx.parse_partei("Firma Agrar Müller GbR\nFeldweg 7\n12345 Musterstadt")
        self.assertEqual((p.nachname_oder_firma, p.vorname, p.anrede), ("Agrar Müller GbR", "", "Firma"))
        self.assertEqual(vs.bewerte_partei(vx.Partei(nachname_oder_firma="Mühlmuster", vorname="Hans"),
                                           {"nachname_oder_firma": "Muehlmuster", "vorname": "Hans"}), 1.0)
        self.assertGreater(vs.bewerte_partei(vx.Partei(nachname_oder_firma="Beispiel", vorname="Karl"),
                                             {"nachname_oder_firma": "Beispiel", "vorname": "Karl Junior"}), 0.8)
        self.assertLess(vs.bewerte_partei(vx.Partei(nachname_oder_firma="Beispiel", vorname="Karl"),
                                          {"nachname_oder_firma": "Schweizermuster", "vorname": "Thomas"}), 0.5)
        self.assertEqual(vs.bewerte_partei(vx.Partei(nachname_oder_firma="X", betriebsnummer_lw="09 999 0123"),
                                           {"nachname_oder_firma": "Y", "betriebsnummer_lw": "099990123"}), 1.0)


class TestLivePostGISWorkflows(unittest.TestCase):
    """Führt End-to-End-Tests gegen den PostGIS-Container aus, sofern dieser erreichbar ist."""

    @classmethod
    def setUpClass(cls):
        cls.db = DatabaseManager()
        testdatenbank.pruefen(cls.db)
        ok, msg = cls.db.test_connection()
        if not ok:
            raise unittest.SkipTest(f"PostGIS-Container derzeit nicht erreichbar ({msg}) – überspringe Live-DB-Tests.")
        cls.repo = PachtRepository(cls.db)
        dok.StammdatenService(cls.db).ensure_schema()
        fp.FlaechenProtokollService(cls.db).ensure_schema()
        ps.PachtflaecheStatusService(cls.db).ensure_schema()
        au.AufgabenService(cls.db).ensure_schema()
        gl.GliederungService(cls.db).ensure_schema()

    def setUp(self):
        with self.db.get_cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS m FROM pacht.teilflaeche;")
            self._teilflaeche_max = cur.fetchone()["m"]

    def tearDown(self):
        # Gliederungen, die ein Test auf echten Flurstücken entstehen lässt, wieder entfernen (Issue #90)
        with self.db.get_cursor(commit=True) as cur:
            cur.execute("DELETE FROM pacht.teilflaeche WHERE id > %s;", (self._teilflaeche_max,))

    def _testvertrag_mit_flaeche(self, nr: str) -> dict:
        """Eigener Pächter, Vertrag und Pachtfläche (ganzes Flurstück) – mit _testvertrag_entfernen löschen."""
        with self.db.get_cursor(commit=True) as cur:
            cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid LIMIT 1;")
            gml = cur.fetchone()["gml_id"]
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES (%s, 'Protokolltest') "
                        "RETURNING id;", (f"{nr}-P",))
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
            vertrag = cur.fetchone()["id"]
        flaeche = self.repo.create_pacht_flaeche_from_alkis(vertrag, f"{nr} Los", "ACKER", 400.0, [gml])
        return {"partei": partei, "vertrag": vertrag, "flaeche": flaeche, "gml": gml}

    def _testvertrag_entfernen(self, t: dict | None):
        if not t:
            return
        with self.db.get_cursor(commit=True) as cur:
            cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (t["vertrag"],))
            cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (t["partei"],))

    def _ohne_dokumente(self, anzahl: int = 1) -> list[dict]:
        """
        Verträge ohne vorhandene Dokumente: Tests ersetzen Lagepläne bzw. hängen Versionen an und
        dürfen keine echten Dokumente der Sachbearbeitung überschreiben.
        """
        frei = [v for v in self.repo.list_vertraege() if not v["dokumente"]]
        self.assertGreaterEqual(len(frei), anzahl, "zu wenige Verträge ohne Dokumente für den Test")
        return frei[:anzahl]

    def test_01_seed_vertraege_and_teilflaechen(self):
        vertraege = self.repo.list_vertraege()
        self.assertGreaterEqual(len(vertraege), 3)

        # Unterstützt sowohl den Musterstadt-Demobestand (PV-2024-001) als auch reale Importbestände (eigene Präfixe)
        v1 = next((v for v in vertraege if v["vertragsnummer"] == "PV-2024-001"), vertraege[0])
        self.assertGreaterEqual(float(v1["gesamt_flaeche_m2"]), 0.0)

        flaechen_v1 = self.repo.list_flaechen_for_vertrag(v1["id"])
        self.assertGreaterEqual(len(flaechen_v1), 1)

        gem_fs = self.repo.list_aktuelle_alkis_flurstuecke(gemeinde_only=True, limit=50)
        self.assertGreaterEqual(len(gem_fs), 1)

    def test_02_alkis_fortfuehrung_detection_and_resolution(self):
        konflikte = self.repo.list_fortfuehrung_konflikte()
        if not konflikte:
            hist = self.repo.list_fortfuehrung_historie()
            self.assertIsInstance(hist, list)
            return

        k = konflikte[0]
        self.assertIsNotNone(k["alt_flurstueck_nr"])
        self.assertNotIn("Kein aktuelles", k["vorgeschlagene_nachfolger"])

        res = self.repo.resolve_alkis_fortfuehrung(
            pacht_flaeche_id=k["pacht_flaeche_id"],
            bearbeiter="Unit-Test",
            bemerkung="Automatischer Test der Katasterfortführung",
        )
        self.assertEqual(int(res["historisierte_refs"]), 1)
        self.assertGreaterEqual(int(res["neue_aktive_refs"]), 2)
        self.assertAlmostEqual(float(res["flaechen_diff_m2"]), 0.0, places=1)

    def test_03_alkis_flurstueck_filter_and_presets_issue_2(self):
        """Prüft alle 4 Akzeptanzkriterien + Persistenz für Issue #2 (Flurstücke ausblenden)."""
        presets = self.repo.list_alkis_filter_presets()
        self.assertGreaterEqual(len(presets), 4)

        sql_ac1 = build_combined_sql(
            [{"field": "eigentuemer_alkis", "operator": "ILIKE", "value": "Gemeinde"}],
            combine_mode="AND",
        )
        sql_ac2 = build_combined_sql(
            [{"field": "nutzungsarten_alkis", "operator": "ILIKE", "value": "Grasland"}],
            combine_mode="AND",
        )
        sql_ac3 = build_combined_sql(
            [
                {"field": "eigentuemer_alkis", "operator": "ILIKE", "value": "Gemeinde"},
                {"field": "nutzungsarten_alkis", "operator": "ILIKE", "value": "Grasland"},
            ],
            combine_mode="AND",
        )
        sql_ac4 = build_combined_sql(
            [
                {"field": "eigentuemer_alkis", "operator": "ILIKE", "value": "Gemeinde"},
                {"field": "nutzungsarten_alkis", "operator": "ILIKE", "value": "Grasland"},
            ],
            combine_mode="OR",
        )

        m1, total = self.repo.count_alkis_flurstuecke_matching(sql_ac1)
        m2, _ = self.repo.count_alkis_flurstuecke_matching(sql_ac2)
        m3, _ = self.repo.count_alkis_flurstuecke_matching(sql_ac3)
        m4, _ = self.repo.count_alkis_flurstuecke_matching(sql_ac4)

        self.assertGreater(total, 0)
        self.assertGreater(m2, 0)
        # Mengenlehre: |A OR B| == |A| + |B| - |A AND B|
        self.assertEqual(m4, m1 + m2 - m3)

        # Persistenz-Test: Eigenen Filter speichern und wieder löschen
        preset_id = self.repo.save_alkis_filter_preset(
            name="UnitTest-Filter-Temporär",
            combine_mode="AND",
            rules=[{"field": "nutzungsarten_alkis", "operator": "ILIKE", "value": "Grasland"}],
            sql_subset=sql_ac2,
            beschreibung="Temporärer Testfilter",
            set_active=False,
        )
        self.assertGreater(preset_id, 0)
        self.repo.delete_alkis_filter_preset(preset_id)

    def test_04_geopackage_export_and_import_roundtrip_issue_6(self):
        """Prüft den vollständigen OGC GeoPackage (.gpkg) Export, Inspect und Re-Import (Issue #6)."""
        transfer = PachtGeoPackageTransfer(self.db)
        vertraege_before = self.repo.list_vertraege()
        parteien_before = self.repo.list_parteien()
        self.assertGreater(len(vertraege_before), 0)

        def zeitstempel():
            """IDs mit erstellt_am (und aktualisiert_am bei Pächter und Vertrag) – bleiben beim Wiederherstellen."""
            with self.db.get_cursor() as cur:
                cur.execute("SELECT 'P' || id AS k, erstellt_am, aktualisiert_am FROM pacht.partei UNION ALL "
                            "SELECT 'V' || id, erstellt_am, aktualisiert_am FROM pacht.vertrag UNION ALL "
                            "SELECT 'F' || id, erstellt_am, NULL FROM pacht.pacht_flaeche;")
                return {r["k"]: (r["erstellt_am"], r["aktualisiert_am"]) for r in cur.fetchall()}

        stempel_vorher = zeitstempel()
        # Vorgänge: Ein Eintrag mit Dezimalwert (0.00) muss die Sicherung unverändert überstehen, sonst stimmen
        # die Prüfsummen nach dem Wiederherstellen nicht mehr
        from pachtkern import vorgang as vg

        vg.VorgangService(self.db).ensure_schema()
        with self.db.get_cursor(commit=True) as cur:
            cur.execute("SELECT pacht.fn_vorgang_aktion('PAECHTER', 'GPKG-RT', 'GPKG Roundtrip', 'PAECHTER_GEAENDERT', "
                        "'BEARBEITUNG', 'Test', '{\"wert\": [0.00, 12.50]}'::jsonb);")
            cur.execute("SELECT pacht.fn_vorgang_versiegeln();")

        with tempfile.TemporaryDirectory() as tmpdir:
            gpkg_path = Path(tmpdir) / "test_backup.gpkg"

            # 1. Export (AC 1)
            exp_stats = transfer.export_to_gpkg(gpkg_path)
            self.assertTrue(gpkg_path.is_file())
            self.assertEqual(exp_stats["vertraege"], len(vertraege_before))
            self.assertEqual(exp_stats["parteien"], len(parteien_before))

            # 2. Inspect / Inhalts-Vorschau vor Import (AC 2)
            info = transfer.inspect_gpkg(gpkg_path)
            self.assertEqual(info["count_vertraege"], len(vertraege_before))
            self.assertEqual(info["count_parteien"], len(parteien_before))
            self.assertEqual(info["crs"], "EPSG:25832")

            # 3. Vollständiger Re-Import / Restore (AC 3 & AC 4)
            imp_stats = transfer.import_from_gpkg(gpkg_path, replace_existing=True)
            self.assertEqual(imp_stats["vertraege"], len(vertraege_before))

            vertraege_after = self.repo.list_vertraege()
            self.assertEqual(len(vertraege_after), len(vertraege_before))
            sum_before = sum(float(v["jahrespacht_eur"] or 0) for v in vertraege_before)
            sum_after = sum(float(v["jahrespacht_eur"] or 0) for v in vertraege_after)
            self.assertAlmostEqual(sum_before, sum_after, places=2)
            self.assertEqual(zeitstempel(), stempel_vorher)
            with self.db.get_cursor() as cur:
                cur.execute("SELECT details::text AS d FROM pacht.vorgang_aktion a JOIN pacht.vorgang v "
                            "ON v.id = a.vorgang_id WHERE v.objekt_schluessel = 'GPKG-RT';")
                self.assertEqual(cur.fetchone()["d"], '{"wert": [0.00, 12.50]}')
                cur.execute("SELECT * FROM pacht.fn_vorgang_pruefen();")
                self.assertEqual(cur.fetchall(), [])

    def test_05_visual_vertrag_picker_queries_issue_7(self):
        """Prüft die räumlichen und attributiven Abfragen des Visuellen Pachtvertrag-Pickers (Issue #7)."""
        vertraege = self.repo.list_vertraege()
        self.assertGreater(len(vertraege), 0)
        first_v = vertraege[0]
        flaechen = self.repo.list_flaechen_for_vertrag(first_v["id"])
        self.assertGreater(len(flaechen), 0)
        pf_id = flaechen[0]["pacht_flaeche_id"]

        # 1. Abfrage über Pachtflächen-ID
        res_pf = self.repo.find_vertraege_by_pacht_flaeche_id(pf_id)
        self.assertEqual(len(res_pf["vertraege"]), 1)
        self.assertEqual(int(res_pf["vertraege"][0]["vertrag_id"]), int(first_v["id"]))

        # 2. Abfrage über ALKIS-Flurstück & Kartenklick-Koordinate (ST_PointOnSurface)
        refs = self.repo.list_flurstueck_refs_for_flaeche(pf_id)
        if refs:
            gml_id = refs[0]["alkis_gml_id"]
            res_fs = self.repo.find_vertraege_by_alkis_flurstueck(gml_id=gml_id)
            self.assertIsNotNone(res_fs["flurstueck"])
            self.assertGreaterEqual(len(res_fs["vertraege"]), 1)

            with self.db.get_cursor() as cur:
                cur.execute(
                    """
                    SELECT ST_X(ST_PointOnSurface(geom)) AS x, ST_Y(ST_PointOnSurface(geom)) AS y
                    FROM pacht.pacht_flaeche
                    WHERE id = %s;
                    """,
                    (pf_id,),
                )
                pt = cur.fetchone()
            res_pt = self.repo.find_vertraege_at_point(float(pt["x"]), float(pt["y"]))
            self.assertGreaterEqual(len(res_pt["vertraege"]), 1)

        # 3. Klick ins Leere (Koordinate weit außerhalb) -> leere Liste, kein Fehler (AC 4)
        res_empty = self.repo.find_vertraege_at_point(100.0, 100.0)
        self.assertIsNone(res_empty["flurstueck"])
        self.assertEqual(len(res_empty["vertraege"]), 0)


    def test_06_paechter_kennzahlen_issue_14(self):
        """Nutzungsart-Flächen summieren sich je Pächter auf 100 % der Kommune (Issue #14)."""
        flaechen = self.repo.list_nutzungsart_flaechen()
        self.assertGreater(len(flaechen), 0)
        vertraege = [v for v in self.repo.list_vertraege() if v["ist_aktuelle_version"]]
        ids = {v["id"] for v in vertraege}
        self.assertTrue({f["vertrag_id"] for f in flaechen} <= ids)

        for status in ("", "AKTIV"):
            anteile: dict[str, float] = {}
            for pid in {v["paechter_id"] for v in vertraege}:
                v_ids = {v["id"] for v in vertraege if v["paechter_id"] == pid and (not status or v["status"] == status)}
                for s in nutzungsart_summen(flaechen, v_ids, status):
                    anteile[s["code"]] = anteile.get(s["code"], 0.0) + s["anteil_prozent"]
            for code, summe in anteile.items():
                self.assertAlmostEqual(summe, 100.0, places=6, msg=f"{status or 'Alle'}/{code}")

    def test_07_stammdaten_und_dokumente_issue_17(self):
        """Ersteller, Dokumentablage (DB und Dateisystem) und Ersetzen von Dokumenten einer Art (Issue #17)."""
        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        ablage_vorher = sd.dokument_ablage()
        vertrag = self._ohne_dokumente()[0]
        ids = []
        try:
            e1 = sd.save_ersteller({"name": "Test Ersteller A", "dienststelle": "Testamt", "ist_standard": True})
            e2 = sd.save_ersteller({"name": "Test Ersteller B", "ist_standard": True})
            ids = [e1, e2]
            standard = [e for e in sd.list_ersteller() if e["ist_standard"]]
            self.assertEqual([e["id"] for e in standard], [e2])
            sd.deactivate_ersteller(e1)
            self.assertNotIn(e1, [e["id"] for e in sd.list_ersteller()])
            with self.assertRaises(ValueError):
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, "")

            def doc(n):
                return {"titel": f"Test {n}", "dateiname": f"test_{n}.svg", "mime_type": "image/svg+xml",
                        "inhalt": f"<svg>{n}</svg>".encode(), "blatt_nr": n, "blatt_anzahl": 2}

            sd.set_dokument_ablage(dok.ABLAGE_DB)
            ds.replace_dokumente(vertrag["id"], "LAGEPLAN", [doc(1), doc(2)])
            docs = [d for d in ds.list_dokumente(vertrag["id"]) if d["dokument_art_code"] == "LAGEPLAN"]
            self.assertEqual([d["blatt_nr"] for d in docs], [1, 2])
            self.assertEqual(ds.read_inhalt(docs[0]["id"]), b"<svg>1</svg>")

            with tempfile.TemporaryDirectory() as tmp:
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, tmp)
                ds.replace_dokumente(vertrag["id"], "LAGEPLAN", [doc(3)])
                docs = [d for d in ds.list_dokumente(vertrag["id"]) if d["dokument_art_code"] == "LAGEPLAN"]
                self.assertEqual(len(docs), 1)
                self.assertEqual(docs[0]["ablage"], dok.ABLAGE_DATEISYSTEM)
                pfad = Path(docs[0]["dateipfad"])
                self.assertTrue(pfad.is_file())
                self.assertEqual(ds.read_inhalt(docs[0]["id"]), b"<svg>3</svg>")
                ds.delete_dokument(docs[0]["id"])
                self.assertFalse(pfad.exists())
        finally:
            sd.set_dokument_ablage(*ablage_vorher)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE vertrag_id = %s AND titel LIKE 'Test %%';", (vertrag["id"],))
                if ids:
                    cur.execute("DELETE FROM pacht.ersteller WHERE id = ANY(%s);", (ids,))


    def test_08_geopackage_mit_dokumenten_issue_19(self):
        """Dokumente, Ersteller und Einstellungen in Export, Restore und Merge (Issue #19)."""
        transfer = PachtGeoPackageTransfer(self.db)
        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        ablage_vorher = sd.dokument_ablage()
        v1, v2 = self._ohne_dokumente(2)

        def doc(n, titel="GPKG-Test"):
            return {"titel": f"{titel} {n}", "dateiname": f"gpkg_test_{n}.svg", "mime_type": "image/svg+xml",
                    "inhalt": f"<svg>{titel} {n}</svg>".encode(), "blatt_nr": n, "blatt_anzahl": 2,
                    "metadaten": {"massstab": 1000}}

        def lageplaene(vid):
            return [d for d in ds.list_dokumente(vid) if d["dokument_art_code"] == "LAGEPLAN"]

        ersteller_id = None
        with tempfile.TemporaryDirectory() as quelle, tempfile.TemporaryDirectory() as ziel, \
                tempfile.TemporaryDirectory() as tmp:
            try:
                ersteller_id = sd.save_ersteller({"name": "GPKG Test", "dienststelle": "QA"})
                sd.set_dokument_ablage(dok.ABLAGE_DB)
                ds.replace_dokumente(v1["id"], "LAGEPLAN", [doc(1), doc(2)])
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, quelle)
                ds.replace_dokumente(v2["id"], "LAGEPLAN", [doc(3)])
                vorher = {d["titel"]: ds.read_inhalt(d["id"]) for d in lageplaene(v1["id"]) + lageplaene(v2["id"])}
                self.assertEqual(len(vorher), 3)

                # Export enthält alle Dokumente (auch aus der Dateisystem-Ablage)
                gpkg = Path(tmp) / "backup.gpkg"
                stats = transfer.export_to_gpkg(gpkg)
                self.assertEqual(stats["dokumente_fehlend"], [])
                self.assertGreaterEqual(stats["dokumente"], 3)
                info = transfer.inspect_gpkg(gpkg)
                self.assertTrue(info["enthaelt_dokumente"])
                self.assertEqual(info["count_dokumente"], stats["dokumente"])

                # Restore: Ablage richtet sich nach dem Zielsystem (hier Dateisystem „ziel“)
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, ziel)
                res = transfer.import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual(res["dokumente"], stats["dokumente"])
                self.assertEqual(sd.dokument_ablage(), (dok.ABLAGE_DATEISYSTEM, ziel))
                nachher = lageplaene(v1["id"]) + lageplaene(v2["id"])
                self.assertEqual({d["titel"]: ds.read_inhalt(d["id"]) for d in nachher}, vorher)
                self.assertTrue(all(d["dateipfad"].startswith(ziel) for d in nachher))
                self.assertEqual(lageplaene(v1["id"])[0]["metadaten"], {"massstab": 1000})
                self.assertIn(ersteller_id, [e["id"] for e in sd.list_ersteller()])

                # Merge: vorhandene Dokumente gleicher Art am Zielvertrag werden ersetzt
                sd.set_dokument_ablage(dok.ABLAGE_DB)
                ds.replace_dokumente(v1["id"], "LAGEPLAN", [doc(9, "Lokal")])
                transfer.import_from_gpkg(gpkg, replace_existing=False)
                merged = lageplaene(v1["id"])
                self.assertEqual(sorted(d["titel"] for d in merged), ["GPKG-Test 1", "GPKG-Test 2"])
                self.assertTrue(all(d["ablage"] == dok.ABLAGE_DB for d in merged))
                self.assertEqual(len([e for e in sd.list_ersteller() if e["name"] == "GPKG Test"]), 1)

                # Nicht lesbare Datei aus der Dateisystem-Ablage wird gemeldet statt still zu fehlen
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, quelle)
                ds.replace_dokumente(v2["id"], "LAGEPLAN", [doc(3)])
                Path(lageplaene(v2["id"])[0]["dateipfad"]).unlink()
                stats2 = transfer.export_to_gpkg(Path(tmp) / "backup2.gpkg")
                self.assertTrue(any("gpkg_test_3.svg" in f for f in stats2["dokumente_fehlend"]))
            finally:
                sd.set_dokument_ablage(*ablage_vorher)
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.dokument WHERE titel LIKE 'GPKG-Test %%' OR titel LIKE 'Lokal %%';")
                    cur.execute("DELETE FROM pacht.ersteller WHERE name = 'GPKG Test';")

    def test_08b_fachdaten_leeren_mit_dateiablage_core_11(self):
        """Core #11: Das Leeren der Fachdaten nimmt die Dokumente per CASCADE mit; ihre Dateien in der Ablage werden
        vorher erfasst und danach gelöscht. Hier in einer Transaktion, die zurückgerollt wird."""
        from pachtkern.db import tabellen_leeren

        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        ablage_vorher = sd.dokument_ablage()
        t = None
        with tempfile.TemporaryDirectory() as ablage:
            try:
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, ablage)
                t = self._testvertrag_mit_flaeche("CORE11-LEEREN")
                ds.replace_dokumente(t["vertrag"], "LAGEPLAN", [{
                    "titel": "Core11-Test", "dateiname": "core11.svg", "mime_type": "image/svg+xml",
                    "inhalt": b"<svg>Core 11</svg>", "blatt_nr": 1, "blatt_anzahl": 1}])
                datei = Path(ds.list_dokumente(t["vertrag"])[0]["dateipfad"])
                self.assertTrue(datei.is_file())
                with self.db.get_cursor() as cur:  # ohne commit: wird zurückgerollt
                    basis, pfade = dok.ablage_dateien(cur)
                    tabellen_leeren(cur, ["fortfuehrung_historie", "pacht_flurstueck_ref", "pacht_flaeche", "vertrag",
                                          "partei"])
                    cur.execute("SELECT count(*) AS n FROM pacht.dokument;")
                    self.assertEqual(cur.fetchone()["n"], 0, "Dokumente gehen per CASCADE mit")
                self.assertEqual(basis, ablage)
                self.assertIn(str(datei), pfade)
                self.assertEqual(dok.ablage_dateien_entfernen([str(datei)], basis), [])
                self.assertFalse(datei.exists())
            finally:
                sd.set_dokument_ablage(*ablage_vorher)
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.dokument WHERE titel = 'Core11-Test';")
                self._testvertrag_entfernen(t)

    def test_09_dokument_versionen_issue_22(self):
        """Mehrere Versionen je Vertrag, genau eine aktiv; Umschalten und Löschen der aktiven Version."""
        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        vertrag = self._ohne_dokumente()[0]

        def scan(n):
            return {"titel": f"Versionstest {n}", "dateiname": f"versionstest_{n}.pdf", "mime_type": "application/pdf",
                    "inhalt": f"%PDF-{n}".encode()}

        def scans():
            return sorted((d for d in ds.list_dokumente(vertrag["id"]) if d["dokument_art_code"] == vs.DOKUMENT_ART),
                          key=lambda d: d["version"])

        try:
            sd.ensure_schema()
            ids = [ds.add_version(vertrag["id"], vs.DOKUMENT_ART, scan(n)) for n in (1, 2)]
            self.assertEqual([(d["version"], d["ist_aktiv"]) for d in scans()], [(1, False), (2, True)])
            self.assertTrue(all(d["versioniert"] for d in scans()))
            # nicht aktiv hinzugefügt -> bisherige aktive Version bleibt aktiv
            id3 = ds.add_version(vertrag["id"], vs.DOKUMENT_ART, scan(3), aktiv=False)
            self.assertEqual([d["ist_aktiv"] for d in scans()], [False, True, False])
            ds.set_aktiv(ids[0])
            self.assertEqual([d["ist_aktiv"] for d in scans()], [True, False, False])
            # Datenbank erzwingt höchstens eine aktive Version
            with self.assertRaises(Exception):
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.dokument SET ist_aktiv = TRUE WHERE id = %s;", (ids[1],))
            # aktive Version löschen -> gewählte bzw. jüngste wird aktiv
            ds.delete_dokument(ids[0], neue_aktive_id=ids[1])
            self.assertEqual([(d["version"], d["ist_aktiv"]) for d in scans()], [(2, True), (3, False)])
            ds.delete_dokument(ids[1])
            self.assertEqual([(d["version"], d["ist_aktiv"]) for d in scans()], [(3, True)])
            self.assertEqual(ds.read_inhalt(id3), b"%PDF-3")
            # nächste Version zählt weiter, Lageplan (ersetzend) hat keine Version
            ds.add_version(vertrag["id"], vs.DOKUMENT_ART, scan(4))
            self.assertEqual([d["version"] for d in scans()], [3, 4])
            ds.replace_dokumente(vertrag["id"], "LAGEPLAN", [{**scan(9), "mime_type": "image/svg+xml"}])
            lp = [d for d in ds.list_dokumente(vertrag["id"]) if d["titel"] == "Versionstest 9"][0]
            self.assertIsNone(lp["version"])
            self.assertTrue(lp["ist_aktiv"])
            with self.assertRaises(ValueError):
                ds.set_aktiv(lp["id"])
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE titel LIKE 'Versionstest %%';")

    def test_10_vertragsscan_uebernahme_issue_22(self):
        """Abgleich, neuer Vertrag (ENTWURF) mit neuem Pächter und Pachtflächen, Zuordnung als Version."""
        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        svc = vs.VertragsscanService(self.db, ds)
        sd.ensure_schema()
        with self.db.get_cursor() as cur:
            cur.execute(
                """
                SELECT zaehler, nenner, flurnummer, gemarkungsnummer, gml_id FROM public.v_alkis_flurstuecke_aktuell
                ORDER BY ogc_fid LIMIT 2;
                """
            )
            fs = [dict(r) for r in cur.fetchall()]
        vid = partei_id = None
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "scan.pdf"
            pdf.write_bytes(b"%PDF-1.4 Testscan")
            try:
                # Flurstücksabgleich
                t = svc.abgleich_flurstueck(vx.FlurstueckAngabe(fs[0]["zaehler"], fs[0]["nenner"],
                                                                fs[0]["flurnummer"], str(fs[0]["gemarkungsnummer"])))
                self.assertEqual((t.status, t.gml_id), (vs.GEFUNDEN, fs[0]["gml_id"]))
                self.assertEqual(svc.abgleich_flurstueck(vx.FlurstueckAngabe(99999, 999)).status, vs.NICHT_GEFUNDEN)

                nr = svc.naechste_nummer("vertrag", "vertragsnummer", "SCANTEST-")
                self.assertEqual(nr, "SCANTEST-001")
                daten = {
                    "vertragsnummer": nr, "vertragsart": "LANDPACHT", "pachtbeginn": date(2019, 10, 1),
                    "pachtende": date(2031, 9, 30), "kuendigungsfrist_monate": 6, "auto_verlaengerung_jahre": 1,
                    "zahlungsweise": "JAEHRLICH", "faelligkeitstag": "01.10.", "aktenzeichen": "AZ-SCANTEST",
                    "preis_pro_einheit_eur": 250.0, "berechnungsmodus": "HEKTARPREIS",
                    "neuer_paechter": {"partei_nr": "SCANTEST-P-1", "nachname_oder_firma": "Scantest", "vorname": "Erika",
                                       "plz": "12345", "ort": "Musterstadt"},
                    "flurstuecke": [{"gml_id": f["gml_id"], "los_bezeichnung": f"Los {i}", "nutzungsart_code": "GRUENLAND"}
                                    for i, f in enumerate(fs, start=1)],
                }
                vid = svc.lege_vertrag_an(daten, pdf, {"quelle_datei": "scan.pdf"})
                v = svc.lade_vertrag(vid)
                partei_id = v["paechter_id"]
                self.assertEqual((v["status"], v["aktenzeichen"]), ("ENTWURF", "AZ-SCANTEST"))
                flaechen = self.repo.list_flaechen_for_vertrag(vid)
                self.assertEqual(len(flaechen), 2)
                self.assertTrue(all(f["nutzungsart_code"] == "GRUENLAND" and float(f["preis_pro_einheit_eur"]) == 250.0
                                    for f in flaechen))
                docs = ds.list_dokumente(vid)
                self.assertEqual([(d["dokument_art_code"], d["version"], d["ist_aktiv"]) for d in docs],
                                 [(vs.DOKUMENT_ART, 1, True)])
                self.assertEqual(ds.read_inhalt(docs[0]["id"]), b"%PDF-1.4 Testscan")
                self.assertEqual(docs[0]["metadaten"], {"quelle_datei": "scan.pdf"})

                # Vorschläge finden den neuen Vertrag/Pächter wieder (Doppelanlage vermeiden)
                felder = vx.extrahiere([f"Pachtvertrag Nr. {nr}\nPächter: Erika Scantest, 12345 Musterstadt"])
                treffer = svc.vertrag_vorschlaege(felder, [fs[0]["gml_id"]], None)
                self.assertEqual(treffer[0][1]["id"], vid)
                self.assertIn("gleiche Vertragsnummer", treffer[0][0])
                self.assertEqual(svc.paechter_vorschlaege(felder["paechter"].wert)[0][1]["id"], partei_id)

                # Zuordnung als neue (aktive) Version + Übernahme einzelner Werte
                svc.ordne_zu(vid, pdf, {"quelle_datei": "scan2.pdf"})
                svc.ordne_zu(vid, pdf, {"quelle_datei": "scan3.pdf"}, aktiv=False)
                docs = sorted(ds.list_dokumente(vid), key=lambda d: d["version"])
                self.assertEqual([(d["version"], d["ist_aktiv"]) for d in docs], [(1, False), (2, True), (3, False)])
                diffs = svc.vergleiche(v, {"zahlungsweise": "HALBJAEHRLICH", "aktenzeichen": "az-scantest"})
                self.assertEqual([d[0] for d in diffs], ["zahlungsweise"])
                svc.uebernehme_werte(vid, {"zahlungsweise": "HALBJAEHRLICH", "status": "AKTIV"})
                v = svc.lade_vertrag(vid)
                self.assertEqual((v["zahlungsweise"], v["status"]), ("HALBJAEHRLICH", "ENTWURF"))

                # Fehler in der Transaktion: weder Pächter noch Vertrag bleiben zurück
                with self.assertRaises(Exception):
                    svc.lege_vertrag_an({**daten, "vertragsnummer": "SCANTEST-ROLLBACK",
                                         "neuer_paechter": {**daten["neuer_paechter"], "partei_nr": "SCANTEST-P-2"},
                                         "flurstuecke": [{"gml_id": "gibt-es-nicht", "los_bezeichnung": "x"}]},
                                        pdf, {})
                with self.db.get_cursor() as cur:
                    cur.execute("SELECT COUNT(*) AS n FROM pacht.partei WHERE partei_nr = 'SCANTEST-P-2';")
                    self.assertEqual(cur.fetchone()["n"], 0)
            finally:
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'SCANTEST-%%';")
                    cur.execute("DELETE FROM pacht.partei WHERE partei_nr LIKE 'SCANTEST-P-%%';")

    def test_11_geopackage_mit_versionen_issue_22(self):
        """Versionen und Aktiv-Kennzeichen in Restore; Merge hängt Versionen an (idempotent)."""
        transfer = PachtGeoPackageTransfer(self.db)
        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        ablage_vorher = sd.dokument_ablage()
        vertrag = self._ohne_dokumente()[0]

        def scan(n):
            return {"titel": f"GPKG-Version {n}", "dateiname": f"gpkg_version_{n}.pdf", "mime_type": "application/pdf",
                    "inhalt": f"%PDF-version-{n}".encode()}

        def scans():
            return sorted(((d["titel"], d["version"], d["ist_aktiv"]) for d in ds.list_dokumente(vertrag["id"])
                           if d["dokument_art_code"] == vs.DOKUMENT_ART), key=lambda x: x[1])

        with tempfile.TemporaryDirectory() as tmp:
            try:
                sd.set_dokument_ablage(dok.ABLAGE_DB)
                ds.add_version(vertrag["id"], vs.DOKUMENT_ART, scan(1))
                ds.add_version(vertrag["id"], vs.DOKUMENT_ART, scan(2))
                ds.set_aktiv([d for d in ds.list_dokumente(vertrag["id"]) if d["titel"] == "GPKG-Version 1"][0]["id"])
                gesichert = scans()
                self.assertEqual(gesichert, [("GPKG-Version 1", 1, True), ("GPKG-Version 2", 2, False)])
                gpkg = Path(tmp) / "versionen.gpkg"
                transfer.export_to_gpkg(gpkg)

                transfer.import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual(scans(), gesichert)

                # Merge: lokale Version 3 bleibt, identische Versionen werden nicht doppelt angehängt,
                # die in der Quelle aktive Version wird aktiv
                ds.add_version(vertrag["id"], vs.DOKUMENT_ART, scan(3))
                transfer.import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(scans(), [("GPKG-Version 1", 1, True), ("GPKG-Version 2", 2, False),
                                           ("GPKG-Version 3", 3, False)])
                transfer.import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(len(scans()), 3)

                # Merge in einen Bestand ohne diese Versionen: angehängt mit neuer Nummer
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.dokument WHERE titel IN ('GPKG-Version 1', 'GPKG-Version 2');")
                transfer.import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(scans(), [("GPKG-Version 3", 3, False), ("GPKG-Version 1", 4, True),
                                           ("GPKG-Version 2", 5, False)])
            finally:
                sd.set_dokument_ablage(*ablage_vorher)
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.dokument WHERE titel LIKE 'GPKG-Version %%';")

    def test_13_dokumente_in_vertragsliste_issue_33(self):
        """list_vertraege liefert die aktiven Dokumente je Art (ohne inaktive Versionen)."""
        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        sd.ensure_schema()
        ablage_vorher = sd.dokument_ablage()
        v = next(x for x in self.repo.list_vertraege() if not x["dokumente"])

        def scan(n):
            return {"titel": f"Listentest {n}", "dateiname": f"liste_{n}.pdf", "mime_type": "application/pdf",
                    "inhalt": f"%PDF-{n}".encode()}

        try:
            sd.set_dokument_ablage(dok.ABLAGE_DB)
            ds.add_version(v["id"], vs.DOKUMENT_ART, scan(1))
            ds.add_version(v["id"], vs.DOKUMENT_ART, scan(2))
            ds.replace_dokumente(v["id"], "LAGEPLAN", [{**scan(n), "mime_type": "image/svg+xml", "blatt_nr": n}
                                                      for n in (3, 4)])
            treffer = next(x for x in self.repo.list_vertraege() if x["id"] == v["id"])
            arten = {d["art"]: d for d in treffer["dokumente"]}
            self.assertEqual(set(arten), {"LAGEPLAN", vs.DOKUMENT_ART})
            self.assertEqual((arten["LAGEPLAN"]["anzahl"], arten["LAGEPLAN"]["symbol"]), (2, "🗺"))
            self.assertEqual((arten[vs.DOKUMENT_ART]["anzahl"], arten[vs.DOKUMENT_ART]["version"]), (1, 2))
            self.assertEqual(arten[vs.DOKUMENT_ART]["symbol"], "📄")
        finally:
            sd.set_dokument_ablage(*ablage_vorher)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE titel LIKE 'Listentest %%';")

    def test_12_vertraege_zusammenfuehren_issue_27(self):
        """Flächen, Historie, Dokumente wandern zum Zielvertrag; Quellverträge werden gelöscht; Prüfungen."""
        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        svc = zf.ZusammenfuehrungService(self.db)
        sd.ensure_schema()
        ablage_vorher = sd.dokument_ablage()
        with self.db.get_cursor() as cur:
            cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid DESC LIMIT 3;")
            gml = [r["gml_id"] for r in cur.fetchall()]

        def vertrag(cur, nr, partei, pauschal=None, vereinbarung=None, vorgaenger=None):
            cur.execute(
                """
                INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtzins_pauschal_eur,
                                           besondere_vereinbarungen, vorgänger_vertrag_id, zahlungsweise)
                VALUES (%s, %s, '2020-10-01', %s, %s, %s, %s) RETURNING id;
                """,
                (nr, partei, pauschal, vereinbarung, vorgaenger, "HALBJAEHRLICH" if nr.endswith("B") else "JAEHRLICH"),
            )
            return cur.fetchone()["id"]

        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('MERGE-P-1', 'Mergetest') RETURNING id;")
                p1 = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('MERGE-P-2', 'Fremd') RETURNING id;")
                p2 = cur.fetchone()["id"]
                ziel = vertrag(cur, "MERGE-Z", p1, 100, "Ziel-Vereinbarung")
                qa = vertrag(cur, "MERGE-A", p1, 40, "Kein Umbruch")
                qb = vertrag(cur, "MERGE-B", p1)
                fremd = vertrag(cur, "MERGE-F", p2)
                alt = vertrag(cur, "MERGE-ALT", p1)
                mit_vorgaenger = vertrag(cur, "MERGE-N", p1, vorgaenger=alt)
                for vid, los, g in ((ziel, "Los 1", gml[0]), (qa, "Los 1", gml[1]), (qb, "Los 7", gml[2])):
                    cur.execute("SELECT pacht.fn_create_pacht_flaeche_from_alkis(%s, %s, 'ACKER', 300, %s, NULL) AS id;",
                                (vid, los, [g]))
                cur.execute("SELECT id FROM pacht.pacht_flaeche WHERE vertrag_id = %s;", (qa,))
                fa = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO pacht.fortfuehrung_historie (vertrag_id, pacht_flaeche_id, ereignis_typ,
                                                             alt_flurstuecke_text, neu_flurstuecke_text)
                    VALUES (%s, %s, 'KATASTER_FORTFUEHRUNG', 'alt', 'neu');
                    """,
                    (qa, fa),
                )

            def scan(n):
                return {"titel": f"Mergescan {n}", "dateiname": f"merge_{n}.pdf", "mime_type": "application/pdf",
                        "inhalt": f"%PDF-merge-{n}".encode()}

            sd.set_dokument_ablage(dok.ABLAGE_DB)
            ds.add_version(ziel, vs.DOKUMENT_ART, scan("Z1"))
            ds.add_version(qa, vs.DOKUMENT_ART, scan("A1"))
            ds.add_version(qa, vs.DOKUMENT_ART, scan("A2"))
            with tempfile.TemporaryDirectory() as tmp:
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, tmp)
                ds.replace_dokumente(qb, "LAGEPLAN", [{**scan("LP"), "mime_type": "image/svg+xml", "titel": "Mergeplan"}])
                plan_datei = Path([d for d in ds.list_dokumente(qb)][0]["dateipfad"])
                self.assertTrue(plan_datei.is_file())

                # Kandidaten: nur aktuelle Versionen dieses Pächters
                kand = {k["vertragsnummer"] for k in svc.kandidaten(p1)}
                self.assertEqual(kand, {"MERGE-Z", "MERGE-A", "MERGE-B", "MERGE-N"})

                # Prüfungen
                self.assertFalse(svc.pruefe(ziel, []).ok)
                self.assertTrue(any("anderen Pächter" in f for f in svc.pruefe(ziel, [fremd]).fehler))
                self.assertTrue(any("Vorversionen" in f for f in svc.pruefe(ziel, [mit_vorgaenger]).fehler))
                self.assertTrue(any("abgelöst" in f for f in svc.pruefe(ziel, [alt]).fehler))
                ok = svc.pruefe(ziel, [qa, qb])
                self.assertTrue(ok.ok)
                self.assertTrue(any("Zahlungsweise" in w for w in ok.warnungen))
                with self.assertRaises(ValueError):
                    svc.fuehre_zusammen(ziel, [qa, fremd], None)
                self.assertEqual(len(self.repo.list_flaechen_for_vertrag(qa)), 1)   # Rollback: unverändert

                # Zusammenführen
                e = svc.fuehre_zusammen(ziel, [qa, qb], 140)
                self.assertEqual((e["geloescht"], e["pachtflaechen"], e["lageplaene_geloescht"]),
                                 (["MERGE-A", "MERGE-B"], 2, 1))
                self.assertFalse(plan_datei.exists())
            with self.db.get_cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM pacht.vertrag WHERE id = ANY(%s);", ([qa, qb],))
                self.assertEqual(cur.fetchone()["n"], 0)
                cur.execute("SELECT * FROM pacht.vertrag WHERE id = %s;", (ziel,))
                z = cur.fetchone()
                cur.execute("SELECT ereignis_typ, alt_flurstuecke_text FROM pacht.fortfuehrung_historie "
                            "WHERE vertrag_id = %s ORDER BY id;", (ziel,))
                hist = [(r["ereignis_typ"], r["alt_flurstuecke_text"]) for r in cur.fetchall()]
            self.assertEqual(float(z["pachtzins_pauschal_eur"]), 140.0)
            self.assertEqual(z["zahlungsweise"], "JAEHRLICH")
            self.assertIn("Ziel-Vereinbarung", z["besondere_vereinbarungen"])
            self.assertIn("aus: MERGE-A, MERGE-B", z["besondere_vereinbarungen"])
            self.assertIn("Aus MERGE-A: Kein Umbruch", z["besondere_vereinbarungen"])
            lose = sorted(f["los_bezeichnung"] for f in self.repo.list_flaechen_for_vertrag(ziel))
            self.assertEqual(lose, ["Los 1", "Los 1 (aus MERGE-A)", "Los 7"])
            self.assertIn(("KATASTER_FORTFUEHRUNG", "alt"), hist)
            self.assertIn((zf.EREIGNIS, "Vertrag MERGE-A: Los 1"), hist)
            self.assertIn((zf.EREIGNIS, "Vertrag MERGE-B: Los 7"), hist)
            scans = sorted(((d["titel"], d["version"], d["ist_aktiv"]) for d in ds.list_dokumente(ziel)), key=lambda x: x[1])
            self.assertEqual(scans, [("Mergescan Z1", 1, True), ("Mergescan A1", 2, False), ("Mergescan A2", 3, False)])
        finally:
            sd.set_dokument_ablage(*ablage_vorher)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET vorgänger_vertrag_id = NULL WHERE vertragsnummer LIKE 'MERGE-%%';")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'MERGE-%%';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr LIKE 'MERGE-P-%%';")

    def test_15_flaechen_protokoll_issue_59(self):
        """Jede Geometrieänderung einer Pachtfläche steht im Revisions-Log – mit Grund, Bearbeiter, alter Geometrie."""
        svc = fp.FlaechenProtokollService(self.db)
        t = None
        try:
            t = self._testvertrag_mit_flaeche("PROTO-59")
            d = svc.flaeche_fuer_bearbeitung(t["flaeche"])
            self.assertEqual(d["gml_ids"], [t["gml"].strip()])
            self.assertTrue(d["flurstuecke_wkt"])
            alt_m2 = float(d["flaeche_m2"])
            with self.db.get_cursor() as cur:
                cur.execute("SELECT pachtzins_berechnet_eur FROM pacht.pacht_flaeche WHERE id = %s;", (t["flaeche"],))
                zins_alt = float(cur.fetchone()["pachtzins_berechnet_eur"])
                # halbe Fläche: Schnitt des Flurstücks mit der linken Hälfte seiner Bounding Box
                cur.execute("""
                    SELECT ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(ST_XMin(geom), ST_YMin(geom),
                           (ST_XMin(geom) + ST_XMax(geom)) / 2, ST_YMax(geom), 25832))) AS wkt
                    FROM pacht.pacht_flaeche WHERE id = %s;""", (t["flaeche"],))
                halb = cur.fetchone()["wkt"]

            def protokoll():
                with self.db.get_cursor() as cur:
                    cur.execute("SELECT ereignis_typ, bearbeiter, bemerkung, alt_flaeche_m2, neu_flaeche_m2, "
                                "differenz_flaeche_m2, alt_geom IS NOT NULL AS hat_alt_geom "
                                "FROM pacht.fortfuehrung_historie WHERE pacht_flaeche_id = %s ORDER BY id;",
                                (t["flaeche"],))
                    return cur.fetchall()

            self.assertEqual(protokoll(), [])
            neu = svc.geometrie_aendern(t["flaeche"], halb, grund="Grenze an Feldweg angepasst", bearbeiter="Testerin")
            p = protokoll()
            self.assertEqual(len(p), 1)
            self.assertEqual((p[0]["ereignis_typ"], p[0]["bearbeiter"], p[0]["bemerkung"]),
                             (fp.EREIGNIS, "Testerin", "Grenze an Feldweg angepasst"))
            self.assertAlmostEqual(float(p[0]["alt_flaeche_m2"]), alt_m2, delta=0.01)
            self.assertAlmostEqual(float(p[0]["neu_flaeche_m2"]), float(neu["neu_m2"]), delta=0.01)
            self.assertAlmostEqual(float(p[0]["differenz_flaeche_m2"]), float(neu["neu_m2"]) - alt_m2, delta=0.02)
            self.assertTrue(p[0]["hat_alt_geom"])
            # Pachtzins des Loses folgt der Fläche (Entscheidung zu #59), Vertragsdaten bleiben
            with self.db.get_cursor() as cur:
                cur.execute("SELECT pachtzins_berechnet_eur, ist_teilflaeche FROM pacht.pacht_flaeche WHERE id = %s;",
                            (t["flaeche"],))
                row = cur.fetchone()
            self.assertLess(float(row["pachtzins_berechnet_eur"]), zins_alt)
            self.assertTrue(row["ist_teilflaeche"])
            # wie eine Bearbeitung direkt in QGIS: ohne Sitzungsvariablen -> Datenbankbenutzer und Standardtext
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.pacht_flaeche SET geom = ST_Multi(ST_Buffer(geom, -0.5)) WHERE id = %s;",
                            (t["flaeche"],))
                # unveränderte Geometrie bzw. andere Spalten -> kein Eintrag
                cur.execute("UPDATE pacht.pacht_flaeche SET geom = geom, los_bezeichnung = 'PROTO-59 neu' WHERE id = %s;",
                            (t["flaeche"],))
            p = protokoll()
            self.assertEqual(len(p), 2)
            # ohne ausdrücklichen Bearbeiter: der Anmeldename der Verbindung (Vorgänge), sonst der DB-Benutzer
            self.assertEqual(p[1]["bearbeiter"], anmeldename() or self.db.config.user)
            self.assertEqual(p[1]["bemerkung"], "Geometrie der Pachtfläche geändert")
            # zu kleine Fläche wird abgelehnt, nichts protokolliert
            with self.assertRaises(ValueError):
                svc.geometrie_aendern(t["flaeche"], "POLYGON((0 0,0.1 0,0.1 0.1,0 0))")
            self.assertEqual(len(protokoll()), 2)
        finally:
            self._testvertrag_entfernen(t)

    def test_16_sonstige_dokumente_issue_69(self):
        """Sonstige Dokumente: frei bezeichnet, beliebig viele, unversioniert; Prüfungen, Ablage, Liste, Merge, GPKG."""
        from datetime import date

        sd = dok.StammdatenService(self.db)
        ds = dok.DokumentService(self.db, sd)
        sd.ensure_schema()
        ablage_vorher = sd.dokument_ablage()
        regeln_vorher = sd.sonstige_einstellungen()
        transfer = PachtGeoPackageTransfer(self.db)
        t = t2 = None
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "a").mkdir()
            (tmp / "b").mkdir()
            brief_a, brief_b = tmp / "a" / "brief.pdf", tmp / "b" / "brief.pdf"
            brief_a.write_bytes(b"%PDF-Kuendigung")
            brief_b.write_bytes(b"%PDF-Antwort")
            (tmp / "foto.jpg").write_bytes(b"\xff\xd8JPEG" * 50)
            (tmp / "prog.exe").write_bytes(b"MZ")

            def sonstige(vid):
                return sorted((d for d in ds.list_dokumente(vid) if d["dokument_art_code"] == dok.SONSTIGES),
                              key=lambda d: d["id"])

            try:
                t = self._testvertrag_mit_flaeche("SONST-69")
                vid = t["vertrag"]
                sd.set_dokument_ablage(dok.ABLAGE_DB)
                sd.set_sonstige_einstellungen(dok.SONSTIGE_ENDUNGEN_STANDARD, 25, ["Kündigung", "Beschluss"])
                regeln = sd.sonstige_einstellungen()
                self.assertIn("pdf", regeln["endungen"])
                self.assertEqual(regeln["vorschlaege"], ["Kündigung", "Beschluss"])

                # beliebig viele, auch gleichnamig; Lageplan bleibt ersetzend
                ds.replace_dokumente(vid, "LAGEPLAN", [{"titel": "Lageplan", "dateiname": "lp.svg",
                                                         "mime_type": "image/svg+xml", "inhalt": b"<svg/>"}])
                id1 = ds.add_sonstiges(vid, brief_a, "Kündigung", date(2026, 3, 12), "per Einschreiben")
                id2 = ds.add_sonstiges(vid, brief_b, "Kündigung", date(2026, 3, 20))
                ds.replace_dokumente(vid, "LAGEPLAN", [{"titel": "Lageplan neu", "dateiname": "lp.svg",
                                                         "mime_type": "image/svg+xml", "inhalt": b"<svg/>"}])
                docs = sonstige(vid)
                self.assertEqual([(d["titel"], d["dokument_datum"], d["bemerkung"], d["version"], d["einzeln"])
                                  for d in docs],
                                 [("Kündigung", date(2026, 3, 12), "per Einschreiben", None, True),
                                  ("Kündigung", date(2026, 3, 20), None, None, True)])
                self.assertEqual(ds.read_inhalt(id2), b"%PDF-Antwort")
                self.assertEqual(docs[0]["mime_type"], "application/pdf")
                self.assertEqual(len([d for d in ds.list_dokumente(vid) if d["dokument_art_code"] == "LAGEPLAN"]), 1)

                # Prüfungen: Bezeichnung, Dokumentdatum, Dateityp, Größe (aus den Stammdaten)
                with self.assertRaisesRegex(ValueError, "Bezeichnung"):
                    ds.add_sonstiges(vid, brief_a, "  ", date.today())
                with self.assertRaisesRegex(ValueError, "Dokumentdatum"):
                    ds.add_sonstiges(vid, brief_a, "Brief", None)
                with self.assertRaisesRegex(ValueError, "nicht zugelassen"):
                    ds.add_sonstiges(vid, tmp / "prog.exe", "Programm", date.today())
                sd.set_sonstige_einstellungen("pdf, jpg, exe", 0.0001, ["Kündigung"])  # 0,0001 MB ≈ 105 Byte
                ds.add_sonstiges(vid, tmp / "prog.exe", "jetzt zugelassen", date.today())
                with self.assertRaisesRegex(ValueError, "höchstens 0.0001 MB"):
                    ds.add_sonstiges(vid, tmp / "foto.jpg", "zu groß", date.today())
                with self.assertRaises(ValueError):
                    sd.set_sonstige_einstellungen("", 10, [])
                sd.set_sonstige_einstellungen(dok.SONSTIGE_ENDUNGEN_STANDARD, 25, ["Kündigung"])
                ds.delete_dokument(sonstige(vid)[-1]["id"])
                self.assertEqual(len(sonstige(vid)), 2)

                # Angaben ändern – nur bei sonstigen Dokumenten
                ds.update_angaben(id2, "Antwort des Pächters", date(2026, 3, 21), "Eingang Poststelle")
                self.assertEqual([(d["titel"], d["dokument_datum"], d["bemerkung"]) for d in sonstige(vid)][1],
                                 ("Antwort des Pächters", date(2026, 3, 21), "Eingang Poststelle"))
                lp = next(d for d in ds.list_dokumente(vid) if d["dokument_art_code"] == "LAGEPLAN")
                with self.assertRaises(ValueError):
                    ds.update_angaben(lp["id"], "Umbenannt", date.today())

                # Ablage im Verzeichnis: gleichnamige Dateien überschreiben sich nicht; Löschen entfernt die Datei
                sd.set_dokument_ablage(dok.ABLAGE_DATEISYSTEM, str(tmp / "ablage"))
                f1 = ds.add_sonstiges(vid, brief_a, "Brief 1", date.today())
                f2 = ds.add_sonstiges(vid, brief_b, "Brief 2", date.today())
                pfade = {d["id"]: d["dateipfad"] for d in sonstige(vid) if d["id"] in (f1, f2)}
                self.assertNotEqual(pfade[f1], pfade[f2])
                self.assertEqual((ds.read_inhalt(f1), ds.read_inhalt(f2)), (b"%PDF-Kuendigung", b"%PDF-Antwort"))
                ds.delete_dokument(f1)
                self.assertFalse(Path(pfade[f1]).exists())
                self.assertTrue(Path(pfade[f2]).exists())
                ds.delete_dokument(f2)
                sd.set_dokument_ablage(dok.ABLAGE_DB)

                # Vertragsliste: Art SONSTIGES mit Anzahl und Bezeichnungen
                v = next(x for x in self.repo.list_vertraege() if x["id"] == vid)
                eintrag = next(d for d in v["dokumente"] if d["art"] == dok.SONSTIGES)
                self.assertEqual((eintrag["anzahl"], eintrag["symbol"]), (2, "📎"))
                self.assertEqual(eintrag["titel"], ["Antwort des Pächters", "Kündigung"])

                # Verträge zusammenführen: sonstige Dokumente wandern zum Zielvertrag
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES ('SONST-69-B', %s, '2024-01-01') RETURNING id;", (t["partei"],))
                    t2 = {"vertrag": cur.fetchone()["id"]}
                ds.add_sonstiges(t2["vertrag"], brief_b, "Beschluss GR", date(2025, 5, 2))
                zf.ZusammenfuehrungService(self.db).fuehre_zusammen(vid, [t2["vertrag"]], None)
                t2 = None
                self.assertEqual(sorted(d["titel"] for d in sonstige(vid)),
                                 ["Antwort des Pächters", "Beschluss GR", "Kündigung"])

                # GeoPackage: Wiederherstellen mit allen Angaben; Zusammenführen hängt an, ohne Doppelungen
                gpkg = tmp / "sicherung.gpkg"
                transfer.export_to_gpkg(gpkg)
                vorher = [(d["titel"], d["dokument_datum"], d["bemerkung"]) for d in sonstige(vid)]
                transfer.import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual([(d["titel"], d["dokument_datum"], d["bemerkung"]) for d in sonstige(vid)], vorher)
                ds.add_sonstiges(vid, brief_a, "Nur lokal", date.today())
                transfer.import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(sorted(d["titel"] for d in sonstige(vid)),
                                 ["Antwort des Pächters", "Beschluss GR", "Kündigung", "Nur lokal"])
            finally:
                sd.set_dokument_ablage(*ablage_vorher)
                sd.set_sonstige_einstellungen(regeln_vorher["endungen"], regeln_vorher["max_mb"],
                                              regeln_vorher["vorschlaege"])
                if t2:
                    with self.db.get_cursor(commit=True) as cur:
                        cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (t2["vertrag"],))
                self._testvertrag_entfernen(t)

    def test_17_pachtflaeche_beenden_loeschen_issue_75(self):
        """Beenden, wieder aktivieren, löschen (auch wie in QGIS); Summen, Protokoll, Pauschalpacht, GeoPackage."""
        svc = ps.PachtflaecheStatusService(self.db)
        transfer = PachtGeoPackageTransfer(self.db)
        t = None

        def lose():
            return {f["pacht_flaeche_id"]: f for f in self.repo.list_flaechen_for_vertrag(t["vertrag"])}

        def protokoll():
            return [(h["ereignis_typ"], h["los_bezeichnung"], h["bemerkung"])
                    for h in reversed(self.repo.list_fortfuehrung_historie(t["vertrag"]))]

        def vertrag():
            return next(v for v in self.repo.list_vertraege() if v["id"] == t["vertrag"])

        try:
            t = self._testvertrag_mit_flaeche("STATUS-75")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid LIMIT 3 OFFSET 1;")
                weitere = [r["gml_id"] for r in cur.fetchall()]
                cur.execute("UPDATE pacht.vertrag SET pachtzins_pauschal_eur = 500 WHERE id = %s;", (t["vertrag"],))
            f2, f3, f4 = [self.repo.create_pacht_flaeche_from_alkis(t["vertrag"], f"Los {i}", "ACKER", 400.0, [g])
                          for i, g in zip((2, 3, 4), weitere)]
            f1 = t["flaeche"]
            alle_m2 = sum(float(f["flaeche_gis_m2"]) for f in lose().values())
            self.assertAlmostEqual(float(vertrag()["gesamt_flaeche_m2"]), alle_m2, delta=0.1)

            # Beenden (zwei Lose, Pauschalpacht angepasst): bleiben erhalten, zählen nicht mehr
            with self.assertRaisesRegex(ValueError, "Grund"):
                svc.ausfuehren([f1, f2], ps.BEENDEN, "  ")
            vorschau = svc.vorschau([f1, f2], ps.BEENDEN)
            self.assertTrue(vorschau["pauschal"])
            self.assertFalse(vorschau["keine_aktive_mehr"])
            erg = svc.ausfuehren([f1, f2], ps.BEENDEN, "Teilrückgabe", "Testerin", date(2026, 9, 30), 300)
            self.assertEqual(erg["anzahl"], 2)
            l = lose()
            self.assertEqual([(l[f]["aktiv"], l[f]["beendet_am"]) for f in (f1, f2)],
                             [(False, date(2026, 9, 30))] * 2)
            self.assertAlmostEqual(float(vertrag()["gesamt_flaeche_m2"]),
                                   float(l[f3]["flaeche_gis_m2"]) + float(l[f4]["flaeche_gis_m2"]), delta=0.1)
            self.assertEqual(float(vertrag()["pachtzins_pauschal_eur"]), 300.0)
            with self.assertRaisesRegex(ValueError, "nicht erneut"):
                svc.vorschau([f1], ps.BEENDEN)
            with self.assertRaisesRegex(ValueError, "Nur beendete"):
                svc.vorschau([f3], ps.REAKTIVIEREN)
            # Fortführungs-View berücksichtigt nur aktive Lose
            with self.db.get_cursor() as cur:
                cur.execute("SELECT pg_get_viewdef('pacht.v_alkis_fortfuehrung_konflikte'::regclass) AS d;")
                self.assertIn("pf.aktiv", cur.fetchone()["d"])

            # Wieder aktivieren, endgültig löschen (auch ein beendetes Los), Löschen wie mit QGIS
            svc.ausfuehren([f1], ps.REAKTIVIEREN, "doch weiter verpachtet", "Testerin")
            self.assertTrue(lose()[f1]["aktiv"])
            self.assertIsNone(lose()[f1]["beendet_am"])
            self.assertTrue(svc.vorschau([f3, f4, f1], ps.LOESCHEN)["keine_aktive_mehr"])
            svc.ausfuehren([f2, f3], ps.LOESCHEN, "doppelt erfasst", "Testerin")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.pacht_flaeche WHERE id = %s;", (f4,))
            self.assertEqual(set(lose()), {f1})
            self.assertEqual(protokoll(), [
                ("PACHTFLAECHE_BEENDET", "STATUS-75 Los", "Teilrückgabe – Jahrespacht 500,00 € → 300,00 €"),
                ("PACHTFLAECHE_BEENDET", "Los 2", "Teilrückgabe – Jahrespacht 500,00 € → 300,00 €"),
                ("PACHTFLAECHE_REAKTIVIERT", "STATUS-75 Los", "doch weiter verpachtet"),
                ("PACHTFLAECHE_GELOESCHT", "Los 2", "doppelt erfasst"),
                ("PACHTFLAECHE_GELOESCHT", "Los 3", "doppelt erfasst"),
                ("PACHTFLAECHE_GELOESCHT", "Los 4", "Pachtfläche gelöscht"),
            ])
            with self.db.get_cursor() as cur:
                cur.execute("SELECT bearbeiter, alt_geom IS NOT NULL AS geo FROM pacht.fortfuehrung_historie "
                            "WHERE vertrag_id = %s AND ereignis_typ = 'PACHTFLAECHE_GELOESCHT' ORDER BY id;",
                            (t["vertrag"],))
                self.assertEqual([(r["bearbeiter"], r["geo"]) for r in cur.fetchall()],
                                 [("Testerin", True), ("Testerin", True), (anmeldename() or self.db.config.user, True)])

            # GeoPackage: Wiederherstellen erhält Beendet-Datum und das Protokoll gelöschter Lose samt Zeitpunkt;
            # Zusammenführen ersetzt Flächen ohne „gelöscht“-Einträge
            svc.ausfuehren([f1], ps.BEENDEN, "Rückgabe", "Testerin", date(2026, 10, 1))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT min(ausgefuehrt_am) AS t FROM pacht.fortfuehrung_historie WHERE vertrag_id = %s;",
                            (t["vertrag"],))
                erster = cur.fetchone()["t"]
            vorher = protokoll()
            with tempfile.TemporaryDirectory() as tmp:
                gpkg = Path(tmp) / "status.gpkg"
                transfer.export_to_gpkg(gpkg)
                transfer.import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual(protokoll(), vorher)
                self.assertEqual(lose()[f1]["beendet_am"], date(2026, 10, 1))
                with self.db.get_cursor() as cur:
                    cur.execute("SELECT min(ausgefuehrt_am) AS t FROM pacht.fortfuehrung_historie "
                                "WHERE vertrag_id = %s;", (t["vertrag"],))
                    self.assertEqual(cur.fetchone()["t"], erster)
                transfer.import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual([e for e in protokoll() if e[0] == "PACHTFLAECHE_GELOESCHT"],
                                 [e for e in vorher if e[0] == "PACHTFLAECHE_GELOESCHT"])
        finally:
            self._testvertrag_entfernen(t)

    def test_19_pachtzinsberechnung_einstellung_issue_91(self):
        """Stammdaten-Einstellung: Jahrespacht am Vertrag (Standard) oder aus den Pachtlosen berechnet."""
        sd = dok.StammdatenService(self.db)
        svc = ps.PachtflaecheStatusService(self.db)
        with self.db.get_cursor() as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_PACHTZINS,))
            row = cur.fetchone()
        vorher = row["wert"] if row else None
        t = None

        def jahrespacht():
            v = next(v for v in self.repo.list_vertraege() if v["id"] == t["vertrag"])
            return v["jahrespacht_eur"]

        def picker():
            return self.repo.find_vertraege_by_pacht_flaeche_id(t["flaeche"])["vertraege"][0]["vertrag_pacht_eur"]

        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_PACHTZINS,))
            self.assertFalse(sd.pachtzins_berechnet())  # Standard: keine Berechnung
            self.assertFalse(dok.pachtzins_berechnet(self.db))
            t = self._testvertrag_mit_flaeche("PZ-91")
            berechnet = sum(float(f["pachtzins_berechnet_eur"] or 0)
                            for f in self.repo.list_flaechen_for_vertrag(t["vertrag"]))
            self.assertGreater(berechnet, 0)

            # ohne Berechnung: nur der Wert am Vertrag, ohne Eintrag keine Jahrespacht
            self.assertIsNone(jahrespacht())
            self.assertIsNone(picker())
            info = svc.vorschau([t["flaeche"]], ps.BEENDEN)
            self.assertTrue(info["pauschal"])
            self.assertEqual(info["betrag_bezeichnung"], "Jahrespacht")
            erg = svc.ausfuehren([t["flaeche"]], ps.BEENDEN, "Rückgabe", neue_pauschalpacht=250)
            self.assertTrue(erg["pacht_angepasst"])
            self.assertEqual(jahrespacht(), 250)
            self.assertEqual(self.repo.list_fortfuehrung_historie(t["vertrag"])[0]["bemerkung"],
                             "Rückgabe – Jahrespacht keine Angabe → 250,00 €")
            erg = svc.ausfuehren([t["flaeche"]], ps.REAKTIVIEREN, "doch nicht", neue_pauschalpacht=0)
            self.assertTrue(erg["pacht_angepasst"])
            self.assertIsNone(jahrespacht())  # 0 = keine Angabe
            erg = svc.ausfuehren([t["flaeche"]], ps.BEENDEN, "Test", neue_pauschalpacht=0)
            self.assertFalse(erg["pacht_angepasst"])
            svc.ausfuehren([t["flaeche"]], ps.REAKTIVIEREN, "Test")

            # mit Berechnung: Summe der Lose, Pauschalpacht hat Vorrang
            sd.set_pachtzins_berechnet(True)
            self.assertTrue(sd.pachtzins_berechnet())
            self.assertAlmostEqual(float(jahrespacht()), berechnet, places=2)
            self.assertAlmostEqual(float(picker()), berechnet, places=2)
            info = svc.vorschau([t["flaeche"]], ps.BEENDEN)
            self.assertFalse(info["pauschal"])
            self.assertEqual(info["betrag_bezeichnung"], "Pauschalpacht")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET pachtzins_pauschal_eur = 123 WHERE id = %s;", (t["vertrag"],))
            self.assertEqual(jahrespacht(), 123)
            sd.set_pachtzins_berechnet(False)
            self.assertEqual(jahrespacht(), 123)
            self.assertEqual(picker(), 123)

            # Zusammenführen: Wortwahl folgt der Einstellung
            opts = zf.ZusammenfuehrungService.pauschal_optionen(
                [{"vertragsnummer": "A", "pachtzins_pauschal_eur": 1}, {"vertragsnummer": "B", "pachtzins_pauschal_eur": 2}],
                pachtzins_berechnet=False,
            )
            self.assertEqual(opts[0][0], "Keine Jahrespacht angeben")
            self.assertTrue(opts[-1][0].endswith("Summe der Jahrespachten"))
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                if t:
                    cur.execute("DELETE FROM pacht.fortfuehrung_historie WHERE vertrag_id = %s;", (t["vertrag"],))
                if vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_PACHTZINS,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (vorher, dok.KEY_PACHTZINS))
            self._testvertrag_entfernen(t)

    def test_20_flurstuecksgliederung_issue_90(self):
        """20 Teilflächen auf einem Flurstück; Beenden, Löschen, Verkleinern; Übernahme baut die Gliederung neu auf."""
        svc = gl.GliederungService(self.db)
        status = ps.PachtflaecheStatusService(self.db)
        vertraege, partei, gml = [], None, None

        def tf():
            return svc.teilflaechen(gml)

        def lueckenlos():
            p = svc.pruefen(gml)
            self.assertLess(p["ueberlappung_m2"], 0.5, p)
            self.assertLess(p["luecke_m2"], 0.5, p)
            self.assertAlmostEqual(p["summe_m2"], p["flurstueck_m2"], delta=0.5)
            return p

        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_XMin(f.wkb_geometry) AS x0, ST_XMax(f.wkb_geometry) AS x1,
                           ST_YMin(f.wkb_geometry) AS y0, ST_YMax(f.wkb_geometry) AS y1
                    FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 8000
                      AND ST_XMax(f.wkb_geometry) - ST_XMin(f.wkb_geometry) > 60
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1;""")
                f = cur.fetchone()
                gml = f["gml_id"]
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('GL-90-P', 'Gliederung') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                for nr in ("GL-90-A", "GL-90-B"):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
                    vertraege.append(cur.fetchone()["id"])
            x0, x1, y0, y1 = (float(f[k]) for k in ("x0", "x1", "y0", "y1"))
            breite = (x1 - x0) / 20

            def streifen(i: float, bis: float | None = None) -> str:
                a, b = x0 + i * breite, x0 + (bis if bis is not None else i + 1) * breite
                return f"POLYGON(({a} {y0 - 1}, {b} {y0 - 1}, {b} {y1 + 1}, {a} {y1 + 1}, {a} {y0 - 1}))"

            # 19 Streifen nacheinander verpachten (zwei Verträge im Wechsel), der letzte bleibt frei
            lose = [self.repo.create_pacht_flaeche_from_alkis(vertraege[i % 2], f"GL Los {i + 1}", "ACKER", 400.0,
                                                              [gml], streifen(i)) for i in range(19)]
            teile = [t for t in tf() if t["flaeche_m2"] > 1]
            self.assertGreaterEqual(len(teile), 20)
            verpachtet = [t for t in teile if t["status"] == gl.VERPACHTET]
            self.assertEqual(sorted(t["pacht_flaeche_id"] for t in verpachtet), sorted(lose))
            self.assertEqual({t["vertragsnummer"] for t in verpachtet}, {"GL-90-A", "GL-90-B"})
            self.assertTrue(all(t["bezeichnung"].startswith("TF ") for t in teile))
            self.assertEqual(len({t["bezeichnung"] for t in teile}), len(teile))
            self.assertAlmostEqual(sum(t["anteil_prozent"] for t in tf()), 100, delta=0.5)
            lueckenlos()
            # Abgleich ist stabil: erneuter Aufruf ändert nichts
            vorher = [(t["id"], t["flaeche_m2"]) for t in tf()]
            svc.abgleichen(gml)
            self.assertEqual([(t["id"], t["flaeche_m2"]) for t in tf()], vorher)

            # Beenden und Löschen hinterlassen unverpachtete Teilflächen; die Gliederung bleibt
            status.ausfuehren([lose[0]], ps.BEENDEN, "Test Gliederung")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                cur.execute("DELETE FROM pacht.pacht_flaeche WHERE id = %s;", (lose[1],))
            nach = {t["id"]: t for t in tf()}
            self.assertEqual(len(nach), len(vorher))
            frei = [t for t in nach.values() if t["status"] == gl.UNVERPACHTET]
            self.assertGreaterEqual(len(frei), 3)
            self.assertIn(lose[0], [t["pacht_flaeche_id"] for t in frei])  # beendet: Verweis bleibt
            lueckenlos()
            # Wieder aktivieren: verpachtet wie vorher
            status.ausfuehren([lose[0]], ps.REAKTIVIEREN, "Test Gliederung")
            self.assertIn(lose[0], [t["pacht_flaeche_id"] for t in tf() if t["status"] == gl.VERPACHTET])

            # Pachtlos verkleinern (z. B. mit den QGIS-Werkzeugen): die Lücke wird eine neue Teilfläche
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.pacht_flaeche SET geom = ST_Multi(ST_Intersection(geom, "
                            "ST_GeomFromText(%s, 25832))) WHERE id = %s;",
                            (streifen(5, 5.5), lose[5]))
            p = lueckenlos()
            self.assertEqual(p["anzahl"], len(vorher) + 1)

            # Zwei Lose zusammen über das ganze Flurstück: Gliederung wird aufgelöst, wenn nur ein Teil bleibt
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.gliederung', 'aus', true);")
                cur.execute("UPDATE pacht.teilflaeche SET aktiv = FALSE WHERE alkis_gml_id = %s;", (gml,))
            self.assertEqual(tf(), [])
            # Übernahme des Bestands baut die Gliederung aus den Pachtlosen wieder auf:
            # je aktivem Los eine Teilfläche, der freie Rest (Streifen 2, 20 und die Lücke) wird eine Teilfläche
            self.assertGreaterEqual(svc.uebernehmen(), 1)
            neu = tf()
            self.assertEqual(len([t for t in neu if t["status"] == gl.VERPACHTET]), 18)
            self.assertEqual(len([t for t in neu if t["status"] == gl.UNVERPACHTET]), 1)
            lueckenlos()

            # GeoPackage (Schema 1.8.0): eigener Layer „teilflaeche“; Restore übernimmt IDs, Herkunft und Bezeichnungen
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.teilflaeche SET bezeichnung = 'Weg', bemerkung = 'Test' "
                            "WHERE alkis_gml_id = %s AND aktiv AND pacht_flaeche_id IS NULL;", (gml,))
            vorher = {t["id"]: (t["bezeichnung"], t["eltern_id"], t["pacht_flaeche_id"], t["flaeche_m2"]) for t in tf()}
            with self.db.get_cursor() as cur:
                cur.execute("SELECT id, erstellt_am FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
                erstellt = {r["id"]: r["erstellt_am"] for r in cur.fetchall()}
            with tempfile.TemporaryDirectory() as tmp:
                datei = Path(tmp) / "gliederung.gpkg"
                self.assertGreater(PachtGeoPackageTransfer(self.db).export_to_gpkg(datei)["teilflaechen"], 0)
                con = sqlite3.connect(str(datei))
                con.row_factory = sqlite3.Row
                zeilen = [dict(r) for r in con.execute("SELECT * FROM teilflaeche WHERE alkis_gml_id = ?;", (gml,))]
                self.assertEqual(con.execute("SELECT data_type FROM gpkg_contents WHERE table_name = 'teilflaeche';")
                                 .fetchone()[0], "features")
                con.close()
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
                PachtGeoPackageTransfer._import_teilflaechen(cur, zeilen)
            self.assertEqual({t["id"]: (t["bezeichnung"], t["eltern_id"], t["pacht_flaeche_id"], t["flaeche_m2"])
                              for t in tf()}, vorher)
            self.assertIn("Weg", [t["bezeichnung"] for t in tf()])
            with self.db.get_cursor() as cur:
                cur.execute("SELECT id, erstellt_am FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
                self.assertEqual({r["id"]: r["erstellt_am"] for r in cur.fetchall()}, erstellt)  # Datum bleibt
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                for vid in vertraege:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_21_schneiden_in_ausgangsflaeche_issue_90(self):
        """Schneiden in einer gewählten Ausgangsfläche, Teile zuordnen (auch unverpachtet), Los verkleinern; 20 Teile."""
        svc = gl.GliederungService(self.db)
        vertraege, partei, gml = [], None, None
        vorlage = {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 400.0}

        def teilen(wkt: str) -> tuple[str, str]:
            """Zwei Hälften einer Fläche, quer zur längeren Seite durch den Schwerpunkt – so bleiben die Teile auch
            nach vielen Halbierungen kompakt (sonst entstehen Streifen unter 10 cm Breite, die der Dienst ablehnt)."""
            with self.db.get_cursor() as cur:
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom),
                    l AS (SELECT ST_Intersection(geom, CASE
                                 WHEN ST_XMax(geom) - ST_XMin(geom) >= ST_YMax(geom) - ST_YMin(geom)
                                 THEN ST_MakeEnvelope(ST_XMin(geom) - 1, ST_YMin(geom) - 1,
                                                      ST_X(ST_Centroid(geom)), ST_YMax(geom) + 1, 25832)
                                 ELSE ST_MakeEnvelope(ST_XMin(geom) - 1, ST_YMin(geom) - 1,
                                                      ST_XMax(geom) + 1, ST_Y(ST_Centroid(geom)), 25832) END) AS geom
                          FROM g)
                    SELECT ST_AsText(l.geom) AS links, ST_AsText(ST_Difference(g.geom, l.geom)) AS rechts FROM g, l;""",
                            (wkt,))
                r = cur.fetchone()
            return r["links"], r["rechts"]

        def loch(wkt: str) -> tuple[str, str]:
            """Kleine Fläche im Inneren (Ausschneiden) und der Ring darum."""
            with self.db.get_cursor() as cur:
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom),
                    h AS (SELECT ST_Intersection(geom, ST_Buffer(ST_PointOnSurface(geom), 3)) AS geom FROM g)
                    SELECT ST_AsText(h.geom) AS loch, ST_AsText(ST_Difference(g.geom, h.geom)) AS ring FROM g, h;""",
                            (wkt,))
                r = cur.fetchone()
            return r["loch"], r["ring"]

        def tf(bezeichnung=None):
            teile = svc.teilflaechen(gml)
            return next(t for t in teile if t["bezeichnung"] == bezeichnung) if bezeichnung else teile

        def lueckenlos():
            p = svc.pruefen(gml)
            self.assertLess(p["ueberlappung_m2"], 0.5, p)
            self.assertLess(p["luecke_m2"], 0.5, p)

        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 8000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 1;""")
                gml = cur.fetchone()["gml_id"]
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('GS-90-P', 'Schnitt') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                for nr in ("GS-90-A", "GS-90-B"):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, "
                                "pachtzins_pauschal_eur) VALUES (%s, %s, '2024-01-01', 900) RETURNING id;", (nr, partei))
                    vertraege.append(cur.fetchone()["id"])
            va, vb = vertraege

            # 1. Ungeteiltes Flurstück: einzige Ausgangsfläche, unverpachtet
            ausgang = svc.ausgangsflaechen(gml)
            self.assertEqual(len(ausgang), 1)
            self.assertIsNone(ausgang[0]["id"])
            self.assertEqual(ausgang[0]["status"], gl.UNVERPACHTET)
            links, rechts = teilen(ausgang[0]["wkt"])
            with self.assertRaisesRegex(ValueError, "nicht verpachtet"):
                svc.schneiden(gml, None, [{"wkt": links, "ziel": gl.NEUES_LOS, "vertrag_id": va},
                                          {"wkt": rechts, "ziel": gl.BLEIBT}], vorlage)
            erg = svc.schneiden(gml, None, [
                {"wkt": links, "ziel": gl.NEUES_LOS, "vertrag_id": va, "bezeichnung": "GS Los West"},
                {"wkt": rechts, "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Weg"}], vorlage)
            self.assertEqual(len(erg["neue_lose"]), 1)
            self.assertEqual(erg["anzahl"], 2)
            self.assertEqual({t["bezeichnung"]: t["status"] for t in tf()}, {"TF 1": gl.VERPACHTET, "Weg": gl.UNVERPACHTET})
            lueckenlos()
            with self.assertRaisesRegex(ValueError, "gegliedert"):
                svc.schneiden(gml, None, [{"wkt": links, "ziel": gl.NICHT_VERPACHTET}], vorlage)

            # 2. In der unverpachteten Teilfläche „Weg“: ein Teil an Vertrag B, Rest „Graben“; Herkunft bleibt
            weg = tf("Weg")
            links, rechts = teilen(weg["wkt"])
            svc.schneiden(gml, weg["id"], [
                {"wkt": links, "ziel": gl.NEUES_LOS, "vertrag_id": vb, "bezeichnung": "GS Los Ost"},
                {"wkt": rechts, "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Graben"}], vorlage)
            self.assertNotIn("Weg", [t["bezeichnung"] for t in tf()])
            self.assertEqual(tf("Graben")["eltern_id"], weg["id"])
            self.assertEqual({t["vertragsnummer"] for t in tf() if t["status"] == gl.VERPACHTET}, {"GS-90-A", "GS-90-B"})
            lueckenlos()
            with self.assertRaisesRegex(ValueError, "gibt es nicht mehr"):
                svc.schneiden(gml, weg["id"], [{"wkt": links, "ziel": gl.NICHT_VERPACHTET}], vorlage)

            # 3. In der verpachteten Teilfläche: Gehölz ausschneiden -> Los West wird kleiner, Protokoll, Jahrespacht
            west = next(t for t in tf() if t["los_bezeichnung"] == "GS Los West")
            innen, ring = loch(west["wkt"])
            teile = [{"wkt": innen, "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Gehölz"},
                     {"wkt": ring, "ziel": gl.BLEIBT}]
            ausgang = next(a for a in svc.ausgangsflaechen(gml) if a["id"] == west["id"])
            vorschau = svc.schneiden_vorschau(ausgang, teile)
            self.assertEqual([v["los_bezeichnung"] for v in vorschau], ["GS Los West"])
            self.assertLess(float(vorschau[0]["nachher_m2"]), float(vorschau[0]["vorher_m2"]))
            with self.assertRaisesRegex(ValueError, "vollständig entfallen"):
                svc.schneiden(gml, west["id"], [{"wkt": innen, "ziel": gl.NICHT_VERPACHTET},
                                                {"wkt": ring, "ziel": gl.NEUES_LOS, "vertrag_id": vb}], vorlage)
            erg = svc.schneiden(gml, west["id"], teile, vorlage, bearbeiter="tester", grund="Gehölz ausgenommen",
                                pacht_neu={va: 850})
            self.assertEqual(erg["verkleinert"], [west["pacht_flaeche_id"]])
            self.assertAlmostEqual(float(tf("Gehölz")["flaeche_m2"]),
                                   float(vorschau[0]["vorher_m2"]) - float(vorschau[0]["nachher_m2"]), delta=1.0)
            west_neu = next(t for t in tf() if t["los_bezeichnung"] == "GS Los West")
            self.assertEqual(west_neu["id"], west["id"])  # verpachtete Teilfläche bleibt, nur kleiner
            self.assertAlmostEqual(float(west_neu["flaeche_m2"]), float(vorschau[0]["nachher_m2"]), delta=0.5)
            hist = self.repo.list_fortfuehrung_historie(va)
            self.assertEqual((hist[0]["ereignis_typ"], hist[0]["bearbeiter"], hist[0]["bemerkung"]),
                             ("TEILFLAECHE_ZUSCHNITT", "tester", "Gehölz ausgenommen"))
            self.assertEqual(next(v for v in self.repo.list_vertraege() if v["id"] == va)["jahrespacht_eur"], 850)
            lueckenlos()

            # 4. Bis 20 Teilflächen: immer die größte unverpachtete halbieren, abwechselnd verpachten
            i = 0
            while len(tf()) < 20:
                frei = max((t for t in tf() if t["status"] == gl.UNVERPACHTET), key=lambda t: t["flaeche_m2"])
                links, rechts = teilen(frei["wkt"])
                svc.schneiden(gml, frei["id"], [
                    {"wkt": links, "ziel": gl.NEUES_LOS, "vertrag_id": vertraege[i % 2], "bezeichnung": f"GS Los {i}"},
                    {"wkt": rechts, "ziel": gl.NICHT_VERPACHTET}], vorlage)
                i += 1
                lueckenlos()
            self.assertEqual(len(tf()), 20)
            self.assertEqual(len({t["bezeichnung"] for t in tf()}), 20)
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                for vid in vertraege:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_22_gliederung_pflegen_issue_90(self):
        """Gliederung des Flurstücks: umbenennen, unverpachtete Teilfläche zuordnen, zusammenlegen; Lageplan-Daten."""
        svc = gl.GliederungService(self.db)
        vertraege, partei, gml = [], None, None
        vorlage = {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 400.0}

        def tf(bezeichnung=None):
            teile = svc.teilflaechen(gml)
            return next(t for t in teile if t["bezeichnung"] == bezeichnung) if bezeichnung else teile

        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 8000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 2;""")
                f = cur.fetchone()
                gml = f["gml_id"]
                # drei Streifen: West | Mitte | Ost (je ein Drittel der Fläche entlang x)
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom),
                    x AS (SELECT ST_XMin(geom) AS x0, ST_XMax(geom) AS x1, ST_YMin(geom) - 1 AS y0,
                                 ST_YMax(geom) + 1 AS y1 FROM g)
                    SELECT ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope(x0 - 1, y0, x0 + (x1 - x0) / 3, y1, 25832))) AS w,
                           ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope(x0 + (x1 - x0) / 3, y0,
                                                                             x0 + 2 * (x1 - x0) / 3, y1, 25832))) AS m,
                           ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope(x0 + 2 * (x1 - x0) / 3, y0, x1 + 1, y1, 25832))) AS o
                    FROM g, x;""", (f["wkt"],))
                streifen = cur.fetchone()
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('GP-90-P', 'Pflege') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                for nr in ("GP-90-A", "GP-90-B"):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
                    vertraege.append(cur.fetchone()["id"])
            va, vb = vertraege
            svc.schneiden(gml, None, [
                {"wkt": streifen["w"], "ziel": gl.NEUES_LOS, "vertrag_id": va, "bezeichnung": "GP Los West"},
                {"wkt": streifen["m"], "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Weg"},
                {"wkt": streifen["o"], "ziel": gl.NICHT_VERPACHTET}], vorlage)
            west = next(t for t in tf() if t["status"] == gl.VERPACHTET)
            ost = next(t for t in tf() if t["status"] == gl.UNVERPACHTET and t["bezeichnung"] != "Weg")

            # Umbenennen: eindeutig im Flurstück, Bemerkung
            with self.assertRaisesRegex(ValueError, "gibt es in diesem Flurstück schon"):
                svc.umbenennen(ost["id"], "weg")
            svc.umbenennen(ost["id"], "Graben", "Entwässerung, nicht verpachten")
            self.assertEqual(tf("Graben")["bemerkung"], "Entwässerung, nicht verpachten")

            # Zusammenlegen: nicht benachbart -> Hinweis; Weg + Graben -> eine unverpachtete Teilfläche
            with self.assertRaisesRegex(ValueError, "grenzen nicht aneinander"):
                svc.zusammenlegen_vorschau([west["id"], ost["id"]])
            v = svc.zusammenlegen_vorschau([tf("Weg")["id"], ost["id"]])
            self.assertIsNone(v["los"])
            bleibt = svc.zusammenlegen([tf("Weg")["id"], ost["id"]])
            self.assertEqual(len(tf()), 2)
            self.assertEqual(tf("Weg")["id"], bleibt)
            p = svc.pruefen(gml)
            self.assertLess(p["luecke_m2"] + p["ueberlappung_m2"], 0.5)

            # Zuordnen: unverpachtete Teilfläche wird Los in Vertrag B, Bezeichnung bleibt
            with self.assertRaisesRegex(ValueError, "bereits verpachtet"):
                svc.zuordnen(west["id"], vb, "x", vorlage)
            los = svc.zuordnen(bleibt, vb, "GP Los Ost", vorlage)
            weg = tf("Weg")
            self.assertEqual((weg["status"], weg["pacht_flaeche_id"], weg["vertragsnummer"]),
                             (gl.VERPACHTET, los, "GP-90-B"))
            with self.assertRaisesRegex(ValueError, "verschiedener Pachtlose"):
                svc.zusammenlegen_vorschau([west["id"], weg["id"]])

            # Los B beenden -> Teilfläche unverpachtet; mit West zusammenlegen: Los West wächst, Protokoll
            ps.PachtflaecheStatusService(self.db).ausfuehren([los], ps.BEENDEN, "Test")
            v = svc.zusammenlegen_vorschau([west["id"], tf("Weg")["id"]])
            self.assertEqual(v["bleibt"]["id"], west["id"])
            self.assertGreater(v["los"]["nachher_m2"], v["los"]["vorher_m2"])
            svc.zusammenlegen([west["id"], tf("Weg")["id"]], bearbeiter="tester", grund="Weg aufgegeben")
            # nur noch eine Teilfläche: Flurstück ganz an Los West verpachtet, Gliederung aufgelöst
            self.assertEqual(tf(), [])
            flaeche = next(x for x in self.repo.list_flaechen_for_vertrag(va) if x["los_bezeichnung"] == "GP Los West")
            self.assertAlmostEqual(float(flaeche["flaeche_gis_m2"]), float(p["flurstueck_m2"]), delta=1.0)
            hist = self.repo.list_fortfuehrung_historie(va)
            self.assertEqual((hist[0]["ereignis_typ"], hist[0]["bemerkung"]), ("TEILFLAECHE_ZUSCHNITT", "Weg aufgegeben"))
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                for vid in vertraege:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_22b_gliederung_reparieren(self):
        """Reparatur: Gliederung ohne Pachtlos (Zuordnen + Löschen lässt sie stehen) auflösen; Lücke neu aufbauen;
        fehlende Gliederung abgleichen; verpachtete Gliederung nicht auflösen."""
        svc = gl.GliederungService(self.db)
        status = ps.PachtflaecheStatusService(self.db)
        vertrag, partei, gml = None, None, None
        vorlage = {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 400.0}

        def befund():
            b = svc.befunde(gml)
            return (b[0]["befund"], b[0]["aktion"]) if b else None

        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 8000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 3;""")
                f = cur.fetchone()
                gml = f["gml_id"]
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom),
                    x AS (SELECT ST_XMin(geom) AS x0, ST_XMax(geom) AS x1, ST_YMin(geom) - 1 AS y0,
                                 ST_YMax(geom) + 1 AS y1 FROM g)
                    SELECT ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope(x0 - 1, y0, x0 + (x1 - x0) / 3, y1, 25832))) AS w,
                           ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope(x0 + (x1 - x0) / 3, y0,
                                                                             x0 + 2 * (x1 - x0) / 3, y1, 25832))) AS m,
                           ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope(x0 + 2 * (x1 - x0) / 3, y0, x1 + 1, y1, 25832))) AS o
                    FROM g, x;""", (f["wkt"],))
                streifen = cur.fetchone()
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('REP-P', 'Reparatur') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('REP-1', %s, '2024-01-01') RETURNING id;", (partei,))
                vertrag = cur.fetchone()["id"]
            svc.schneiden(gml, None, [
                {"wkt": streifen["w"], "ziel": gl.NEUES_LOS, "vertrag_id": vertrag, "bezeichnung": "REP Los"},
                {"wkt": streifen["m"], "ziel": gl.NICHT_VERPACHTET},
                {"wkt": streifen["o"], "ziel": gl.NICHT_VERPACHTET}], vorlage)
            self.assertIsNone(befund())  # stimmig
            los = next(t["pacht_flaeche_id"] for t in svc.teilflaechen(gml) if t["status"] == gl.VERPACHTET)
            with self.assertRaisesRegex(ValueError, "verpachtete Teilflächen"):
                svc.reparieren(gml, gl.AUFLOESEN)

            # Los löschen: drei unverpachtete Teilflächen bleiben – auch Zuordnen und erneutes Löschen ändert nichts
            status.ausfuehren([los], ps.LOESCHEN, "Test Reparatur")
            self.assertEqual(len(svc.teilflaechen(gml)), 3)
            neu = svc.zuordnen(svc.teilflaechen(gml)[0]["id"], vertrag, "REP neu", vorlage)
            status.ausfuehren([neu], ps.LOESCHEN, "Test Reparatur")
            self.assertEqual(len(svc.teilflaechen(gml)), 3)
            self.assertEqual(befund(), (gl.OHNE_LOS, gl.AUFLOESEN))
            self.assertEqual(svc.reparieren(gml, gl.AUFLOESEN), 0)
            self.assertEqual(svc.teilflaechen(gml), [])
            self.assertIsNone(befund())

            # Lücke in der Gliederung: neu aufbauen bildet sie aus dem Los neu
            svc.schneiden(gml, None, [
                {"wkt": streifen["w"], "ziel": gl.NEUES_LOS, "vertrag_id": vertrag, "bezeichnung": "REP Los 2"},
                {"wkt": streifen["m"], "ziel": gl.NICHT_VERPACHTET},
                {"wkt": streifen["o"], "ziel": gl.NICHT_VERPACHTET}], vorlage)
            frei = next(t for t in svc.teilflaechen(gml) if t["status"] == gl.UNVERPACHTET)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.teilflaeche SET geom = ST_Multi(ST_Buffer(geom, -3)) WHERE id = %s;",
                            (frei["id"],))
            self.assertEqual(befund(), (gl.LUECKE, gl.NEU_AUFBAUEN))
            self.assertEqual(svc.reparieren(gml, gl.NEU_AUFBAUEN), 2)  # Los + unverpachteter Rest
            p = svc.pruefen(gml)
            self.assertLess(p["luecke_m2"] + p["ueberlappung_m2"], 0.5)
            self.assertIsNone(befund())

            # Gliederung fehlt trotz teilweise verpachtetem Flurstück: abgleichen
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.teilflaeche SET aktiv = FALSE WHERE alkis_gml_id = %s;", (gml,))
            self.assertEqual(befund(), (gl.FEHLT, gl.ABGLEICHEN))
            self.assertEqual(svc.reparieren(gml, gl.ABGLEICHEN), 2)
            self.assertIsNone(befund())
            with self.assertRaisesRegex(ValueError, "Unbekannte Reparatur"):
                svc.reparieren(gml, "loeschen")
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                if vertrag:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vertrag,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_23_gliederung_lose_ersetzen_issue_90(self):
        """Mehrere Lose in einer Anweisung löschen und neu anlegen (wie beim Zusammenführen einer Sicherung):
        kein Fehler, die Teilflächen behalten ID, Bezeichnung und Bemerkung."""
        svc = gl.GliederungService(self.db)
        vid, partei, gml = None, None, None
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 8000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 3;""")
                f = cur.fetchone()
                gml = f["gml_id"]
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom),
                    x AS (SELECT ST_XMin(geom) x0, ST_XMax(geom) x1, ST_YMin(geom) - 1 y0, ST_YMax(geom) + 1 y1 FROM g)
                    SELECT ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 - 1, y0, x0 + (x1 - x0) / 3, y1, 25832))) w,
                           ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 + (x1 - x0) / 3, y0, x0 + 2 * (x1 - x0) / 3, y1, 25832))) m,
                           ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 + 2 * (x1 - x0) / 3, y0, x1 + 1, y1, 25832))) o
                    FROM g, x;""", (f["wkt"],))
                s = cur.fetchone()
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('GE-90-P', 'Ersetzen') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('GE-90', %s, '2024-01-01') RETURNING id;", (partei,))
                vid = cur.fetchone()["id"]
            svc.schneiden(gml, None, [
                {"wkt": s["w"], "ziel": gl.NEUES_LOS, "vertrag_id": vid, "bezeichnung": "GE West"},
                {"wkt": s["m"], "ziel": gl.NEUES_LOS, "vertrag_id": vid, "bezeichnung": "GE Mitte"},
                {"wkt": s["o"], "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Rest"}],
                {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 300})
            west = next(t for t in svc.teilflaechen(gml) if t["los_bezeichnung"] == "GE West")
            svc.umbenennen(west["id"], "Nordteil", "an Hecke")
            vorher = {t["id"]: (t["bezeichnung"], t["bemerkung"]) for t in svc.teilflaechen(gml)}

            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                cur.execute("SELECT los_bezeichnung, ST_AsText(geom) AS wkt FROM pacht.pacht_flaeche "
                            "WHERE vertrag_id = %s ORDER BY id;", (vid,))
                lose = cur.fetchall()
                cur.execute("DELETE FROM pacht.pacht_flaeche WHERE vertrag_id = %s;", (vid,))  # beide auf einmal
            self.assertEqual({t["status"] for t in svc.teilflaechen(gml)}, {gl.UNVERPACHTET})
            self.assertEqual({t["id"]: (t["bezeichnung"], t["bemerkung"]) for t in svc.teilflaechen(gml)}, vorher)

            for lo in lose:  # neu angelegt mit gleicher Geometrie -> vorhandene Teilflächen werden weiterverwendet
                self.repo.create_pacht_flaeche_from_alkis(vid, lo["los_bezeichnung"], "ACKER", 300.0, [gml], lo["wkt"])
            nachher = svc.teilflaechen(gml)
            self.assertEqual({t["id"]: (t["bezeichnung"], t["bemerkung"]) for t in nachher}, vorher)
            self.assertEqual(next(t for t in nachher if t["bezeichnung"] == "Nordteil")["los_bezeichnung"], "GE West")
            self.assertEqual(sorted(t["status"] for t in nachher), [gl.UNVERPACHTET, gl.VERPACHTET, gl.VERPACHTET])
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                if vid:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_25_flurstueck_aufteilen_issue_135(self):
        """Flurstück mit vier Vollflächen-Losen in einem Durchgang auf vier Verträge aufteilen (ein Los = ein Teil,
        kein Rest, keine Doppelverpachtung); Zuordnung nachträglich ändern (leere Lose löschen bzw. beenden);
        überlagernde Nutzungsart bleibt unberührt; Stammdaten-Einstellung."""
        svc = gl.GliederungService(self.db)
        sd = dok.StammdatenService(self.db)
        vids, parteien, gml, jagd_los = [], [], None, None
        leere_vorher = sd.get_einstellung(dok.KEY_LEERE_LOSE, "")
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt, ST_Area(f.wkb_geometry) AS m2,
                           ST_X(ST_Centroid(f.wkb_geometry)) AS cx, ST_Y(ST_Centroid(f.wkb_geometry)) AS cy,
                           ST_XMin(f.wkb_geometry) x0, ST_XMax(f.wkb_geometry) x1, ST_YMin(f.wkb_geometry) y0, ST_YMax(f.wkb_geometry) y1
                    FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 8000
                      AND ST_Area(f.wkb_geometry) > 0.7 * ST_Area(ST_Envelope(f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 5;""")
                f = cur.fetchone()
                gml, flst_m2 = f["gml_id"], float(f["m2"])
                for i, name in enumerate("ABCDE"):
                    cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES (%s, %s) RETURNING id;",
                                (f"AUF-135-{name}", f"Aufteilung {name}"))
                    parteien.append(cur.fetchone()["id"])
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtzins_pauschal_eur) "
                                "VALUES (%s, %s, '2024-01-01', 1000) RETURNING id;", (f"AUF-135-{name}", parteien[-1]))
                    vids.append(cur.fetchone()["id"])
            a, b, c, d, e = vids
            # vier Verträge mit je einem Los „ganzes Flurstück“ (wie nach dem Excel-Import)
            lose = {v: self.repo.create_pacht_flaeche_from_alkis(v, f"Ganz {v}", "ACKER", 300.0, [gml]) for v in (a, b, c, d)}

            info = svc.uebersicht(gml)
            self.assertEqual(info["flurstueck"]["gml_id"], gml)
            self.assertEqual([lo["id"] for lo in info["lose"]], [lose[v] for v in (a, b, c, d)])
            self.assertTrue(all(lo["ganz"] and not lo["andere_flurstuecke"] for lo in info["lose"]))
            self.assertAlmostEqual(info["doppelt_m2"], flst_m2, delta=0.01 * flst_m2)
            self.assertEqual(info["teilflaechen"], [])
            with self.db.get_cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM pacht.v_doppelverpachtung_warnung "
                            "WHERE flaeche_a_id = ANY(%s) AND flaeche_b_id = ANY(%s);", (list(lose.values()),) * 2)
                self.assertEqual(cur.fetchone()["n"], 6)
            doppelt = next(z for z in svc.doppelverpachtungen() if z["gml_id"] == gml)
            self.assertEqual(doppelt["vertraege"], [f"AUF-135-{n}" for n in "ABCD"])
            self.assertAlmostEqual(doppelt["doppelt_m2"], flst_m2, delta=0.01 * flst_m2)

            # zwei Linien durch den Schwerpunkt, über den Rand hinaus: mindestens vier Teile, lückenlos
            senkrecht = f"LINESTRING({f['cx']} {float(f['y0']) - 10}, {f['cx']} {float(f['y1']) + 10})"
            waagerecht = f"LINESTRING({float(f['x0']) - 10} {f['cy']}, {float(f['x1']) + 10} {f['cy']})"
            teile = svc.teile_bilden(gml, [senkrecht, waagerecht])
            self.assertGreaterEqual(len(teile), 4)
            self.assertAlmostEqual(sum(t["flaeche_m2"] for t in teile), flst_m2, delta=1.0)
            self.assertTrue(all(t["vorschlag"] is None for t in teile))  # vier Lose zu 100 %: keine Vorgabe
            self.assertEqual({lo["los_id"] for lo in teile[0]["lose"]}, set(lose.values()))

            # Prüfungen
            zuordnung = [dict(t, ziel=gl.LOS, los_id=lose[v]) for t, v in zip(teile, (a, b, c, d))]
            zuordnung += [dict(t, ziel=gl.NICHT_VERPACHTET, bezeichnung="Rest") for t in teile[4:]]
            with self.assertRaisesRegex(ValueError, "lückenlos"):
                svc.aufteilen(gml, zuordnung[1:])
            with self.assertRaisesRegex(ValueError, "nur ein Teil"):
                svc.aufteilen(gml, [dict(zuordnung[0]), dict(zuordnung[1], los_id=lose[a])] + zuordnung[2:])
            with self.assertRaisesRegex(ValueError, "fehlt der Vertrag"):
                svc.aufteilen(gml, [dict(zuordnung[0], ziel=gl.NEUES_LOS, vertrag_id=None)] + zuordnung[1:])
            with self.assertRaisesRegex(ValueError, "Zuordnung wählen"):
                svc.aufteilen(gml, [dict(zuordnung[0], ziel=None)] + zuordnung[1:])
            with self.assertRaisesRegex(ValueError, "gibt es auf diesem Flurstück nicht"):
                svc.aufteilen(gml, [dict(zuordnung[0], los_id=-1)] + zuordnung[1:])

            # Aufteilen: jedes Los wird sein Teil – kein Rest, keine Doppelverpachtung
            vorschau = svc.aufteilen_vorschau(gml, zuordnung)
            self.assertEqual({v["vertrag_id"]: v["lose"][0]["art"] for v in vorschau["vertraege"]},
                             {a: "geaendert", b: "geaendert", c: "geaendert", d: "geaendert"})
            self.assertEqual(vorschau["leere_lose"], [])
            self.assertEqual(vorschau["vertraege_ohne_pachtflaeche"], [])
            self.assertFalse(any(v["keine_aktive_mehr"] for v in vorschau["vertraege"]))
            erg = svc.aufteilen(gml, zuordnung, grund="Test 135 Aufteilung")
            self.assertEqual(sorted(erg["geaendert"]), sorted(lose.values()))
            self.assertEqual((erg["beendet"], erg["geloescht"], erg["neue_lose"]), ([], [], []))
            self.assertEqual(erg["anzahl"], len(teile))
            with self.db.get_cursor() as cur:
                for t, v in zip(teile, (a, b, c, d)):
                    cur.execute("SELECT id, ist_teilflaeche, flaeche_gis_m2, "
                                "ST_Area(ST_SymDifference(geom, ST_GeomFromText(%s, 25832))) AS diff "
                                "FROM pacht.pacht_flaeche WHERE vertrag_id = %s AND aktiv;", (t["wkt"], v))
                    rows = cur.fetchall()
                    self.assertEqual(len(rows), 1, f"Vertrag {v} hat {len(rows)} Lose")
                    self.assertEqual(rows[0]["id"], lose[v])
                    self.assertTrue(rows[0]["ist_teilflaeche"])
                    self.assertLess(float(rows[0]["diff"]), 0.5)
                    self.assertAlmostEqual(float(rows[0]["flaeche_gis_m2"]), t["flaeche_m2"], delta=0.6)
                cur.execute("SELECT COUNT(*) AS n FROM pacht.v_doppelverpachtung_warnung "
                            "WHERE flaeche_a_id = ANY(%s) OR flaeche_b_id = ANY(%s);", (list(lose.values()),) * 2)
                self.assertEqual(cur.fetchone()["n"], 0)
                cur.execute("SELECT pacht_flaeche_id, bemerkung FROM pacht.fortfuehrung_historie "
                            "WHERE ereignis_typ = 'TEILFLAECHE_ZUSCHNITT' AND pacht_flaeche_id = ANY(%s);",
                            (list(lose.values()),))
                log = cur.fetchall()
                self.assertEqual({r["pacht_flaeche_id"] for r in log}, set(lose.values()))
                self.assertTrue(all(r["bemerkung"] == "Test 135 Aufteilung" for r in log))
            pruef = svc.pruefen(gml)
            self.assertEqual(pruef["anzahl"], len(teile))
            self.assertLess(pruef["ueberlappung_m2"] + pruef["luecke_m2"], 1.0)
            self.assertEqual(svc.uebersicht(gml)["doppelt_m2"], 0.0)
            self.assertNotIn(gml, [z["gml_id"] for z in svc.doppelverpachtungen()])
            tf_ids = {t["pacht_flaeche_id"]: t["id"] for t in svc.teilflaechen(gml)}

            # ohne neue Linien: die Teile sind die Teilflächen, Vorschlag = ihr Los bzw. unverpachtet
            wieder = svc.teile_bilden(gml)
            self.assertEqual(len(wieder), len(teile))
            self.assertEqual({t["vorschlag"]["los_id"] for t in wieder if t["vorschlag"]["ziel"] == gl.LOS}, set(lose.values()))
            self.assertTrue(all(t["vorschlag"]["bezeichnung"] == "Rest" for t in wieder
                                if t["vorschlag"]["ziel"] == gl.NICHT_VERPACHTET))

            # Zuordnung ändern: Teil von D an neuen Vertrag E, Teil von C unverpachtet („Weg“); leere Lose löschen
            def teil_von(los_id):
                return next(t for t in wieder if t["vorschlag"]["ziel"] == gl.LOS and t["vorschlag"]["los_id"] == los_id)
            neu = []
            for t in wieder:
                vs = t["vorschlag"]
                if vs["ziel"] == gl.LOS and vs["los_id"] == lose[d]:
                    neu.append(dict(t, ziel=gl.NEUES_LOS, vertrag_id=e, bezeichnung="Los E"))
                elif vs["ziel"] == gl.LOS and vs["los_id"] == lose[c]:
                    neu.append(dict(t, ziel=gl.NICHT_VERPACHTET, bezeichnung="Weg"))
                else:
                    neu.append(dict(t, ziel=vs["ziel"], los_id=vs.get("los_id"), bezeichnung=vs.get("bezeichnung")))
            vorschau = svc.aufteilen_vorschau(gml, neu)
            arten = {(v["vertrag_id"], lo["los_bezeichnung"]): lo["art"] for v in vorschau["vertraege"] for lo in v["lose"]}
            self.assertEqual(arten[(a, f"Ganz {a}")], "bleibt")
            self.assertEqual((arten[(c, f"Ganz {c}")], arten[(d, f"Ganz {d}")], arten[(e, "Los E")]), ("leer", "leer", "neu"))
            self.assertEqual({lo["id"] for lo in vorschau["leere_lose"]}, {lose[c], lose[d]})
            # C und D verlieren ihr einziges Los: Warnung vor dem Speichern (danach z. B. kein Lageplan)
            self.assertEqual({v["vertrag_id"]: v["keine_aktive_mehr"] for v in vorschau["vertraege"]},
                             {a: False, b: False, c: True, d: True, e: False})
            self.assertEqual([v["vertrag_id"] for v in vorschau["vertraege_ohne_pachtflaeche"]],
                             [v["vertrag_id"] for v in vorschau["vertraege"] if v["vertrag_id"] in (c, d)])
            self.assertAlmostEqual(vorschau["unverpachtet_m2"], teil_von(lose[c])["flaeche_m2"]
                                   + sum(t["flaeche_m2"] for t in teile[4:]), delta=0.1)
            erg = svc.aufteilen(gml, neu, {"nutzungsart_code": "GRUENLAND", "preis_pro_einheit_eur": 200},
                                leere_lose=gl.LEERE_LOSE_LOESCHEN, grund="Test 135 Korrektur")
            self.assertEqual(sorted(erg["geloescht"]), sorted([lose[c], lose[d]]))
            self.assertEqual((erg["geaendert"], erg["beendet"], len(erg["neue_lose"])), ([], [], 1))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT id, los_bezeichnung, nutzungsart_code FROM pacht.pacht_flaeche WHERE vertrag_id = %s;", (e,))
                los_e = cur.fetchone()
                self.assertEqual((los_e["los_bezeichnung"], los_e["nutzungsart_code"]), ("Los E", "GRUENLAND"))
                cur.execute("SELECT COUNT(*) AS n FROM pacht.pacht_flaeche WHERE vertrag_id = ANY(%s);", ([c, d],))
                self.assertEqual(cur.fetchone()["n"], 0)
                cur.execute("SELECT vertrag_id, los_bezeichnung FROM pacht.fortfuehrung_historie "
                            "WHERE ereignis_typ = 'PACHTFLAECHE_GELOESCHT' AND vertrag_id = ANY(%s) ORDER BY vertrag_id;", ([c, d],))
                self.assertEqual([(r["vertrag_id"], r["los_bezeichnung"]) for r in cur.fetchall()],
                                 [(c, f"Ganz {c}"), (d, f"Ganz {d}")])
            nachher = svc.teilflaechen(gml)
            self.assertEqual(len(nachher), len(teile))
            # unveränderte Teilflächen behalten ihre ID; das Teil von E ist die bisherige Teilfläche von D
            self.assertEqual({t["pacht_flaeche_id"]: t["id"] for t in nachher if t["pacht_flaeche_id"] in (lose[a], lose[b])},
                             {lose[a]: tf_ids[lose[a]], lose[b]: tf_ids[lose[b]]})
            self.assertEqual(next(t["id"] for t in nachher if t["pacht_flaeche_id"] == los_e["id"]), tf_ids[lose[d]])
            weg = next(t for t in nachher if t["bezeichnung"] == "Weg")
            self.assertEqual((weg["status"], weg["id"]), (gl.UNVERPACHTET, tf_ids[lose[c]]))

            # leer ausgehendes Los beenden (Standard): E gibt sein Teil frei
            wieder = svc.teile_bilden(gml)
            neu = [dict(t, ziel=gl.NICHT_VERPACHTET, bezeichnung="frei") if t["vorschlag"]["ziel"] == gl.LOS
                   and t["vorschlag"]["los_id"] == los_e["id"]
                   else dict(t, ziel=t["vorschlag"]["ziel"], los_id=t["vorschlag"].get("los_id"),
                             bezeichnung=t["vorschlag"].get("bezeichnung")) for t in wieder]
            erg = svc.aufteilen(gml, neu, beendet_am=date(2026, 6, 30), grund="Test 135 Rückgabe")
            self.assertEqual(erg["beendet"], [los_e["id"]])
            with self.db.get_cursor() as cur:
                cur.execute("SELECT aktiv, beendet_am FROM pacht.pacht_flaeche WHERE id = %s;", (los_e["id"],))
                self.assertEqual(dict(cur.fetchone()), {"aktiv": False, "beendet_am": date(2026, 6, 30)})
                cur.execute("SELECT bemerkung, neu_flurstuecke_text FROM pacht.fortfuehrung_historie "
                            "WHERE ereignis_typ = 'PACHTFLAECHE_BEENDET' AND pacht_flaeche_id = %s;", (los_e["id"],))
                r = cur.fetchone()
                self.assertEqual((r["bemerkung"], r["neu_flurstuecke_text"]), ("Test 135 Rückgabe", "beendet zum 30.06.2026"))
            self.assertEqual(next(t for t in svc.teilflaechen(gml) if t["id"] == tf_ids[lose[d]])["bezeichnung"], "frei")

            # überlagernde Nutzungsart (z. B. Jagd): Los über das ganze Flurstück, stört Gliederung und Aufteilung nicht
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.nutzungsart_katalog (code, bezeichnung, standard_preis_ha, ueberlagernd) "
                            "VALUES ('TEST135_JAGD', 'Jagd (Test)', 10, TRUE);")
            self.assertTrue(next(n for n in svc.nutzungsarten() if n["code"] == "TEST135_JAGD")["ueberlagernd"])
            jagd_los = self.repo.create_pacht_flaeche_from_alkis(c, "Jagd", "TEST135_JAGD", 10.0, [gml])
            info = svc.uebersicht(gml)
            self.assertEqual([lo["id"] for lo in info["ueberlagernd"]], [jagd_los])
            self.assertNotIn(jagd_los, [lo["id"] for lo in info["lose"]])
            self.assertEqual(info["doppelt_m2"], 0.0)
            self.assertEqual(len(svc.teilflaechen(gml)), len(teile))
            self.assertEqual({t["vorschlag"]["los_id"] for t in svc.teile_bilden(gml) if t["vorschlag"]["ziel"] == gl.LOS},
                             {lose[a], lose[b]})
            with self.db.get_cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM pacht.v_doppelverpachtung_warnung "
                            "WHERE flaeche_a_id = %s OR flaeche_b_id = %s;", (jagd_los, jagd_los))
                self.assertEqual(cur.fetchone()["n"], 0)
            svc.set_ueberlagernd("TEST135_JAGD", False)  # jetzt nimmt das Los teil: Doppelverpachtung mit A und B
            with self.db.get_cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM pacht.v_doppelverpachtung_warnung "
                            "WHERE flaeche_a_id = %s OR flaeche_b_id = %s;", (jagd_los, jagd_los))
                self.assertEqual(cur.fetchone()["n"], 2)
            self.assertIn(jagd_los, [lo["id"] for lo in svc.uebersicht(gml)["lose"]])

            # Stammdaten: leer ausgehende Lose (Standard ohne Eintrag: beenden; lokal evtl. vom Benutzer geändert)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_LEERE_LOSE,))
            self.assertEqual(sd.leere_lose_aktion(), dok.LEERE_LOSE_BEENDEN)
            sd.set_leere_lose_aktion(dok.LEERE_LOSE_LOESCHEN)
            self.assertEqual(sd.leere_lose_aktion(), dok.LEERE_LOSE_LOESCHEN)
            with self.assertRaises(ValueError):
                sd.set_leere_lose_aktion("egal")
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                if vids:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = ANY(%s);", (vids,))
                if parteien:
                    cur.execute("DELETE FROM pacht.partei WHERE id = ANY(%s);", (parteien,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
                cur.execute("DELETE FROM pacht.nutzungsart_katalog WHERE code = 'TEST135_JAGD';")
                cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s) "
                            "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;", (dok.KEY_LEERE_LOSE, leere_vorher))
                if not leere_vorher:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_LEERE_LOSE,))

    def test_26_vertragsarten_verwalten_issue_143(self):
        """Katalog statt CHECK: anlegen, umbenennen, deaktivieren, löschen nur ohne Verträge; Importe ergänzen
        unbekannte Kürzel."""
        svc = va.VertragsartService(self.db)
        svc.ensure_schema()
        vid, partei = None, None
        try:
            with self.db.get_cursor() as cur:
                cur.execute("SELECT conname FROM pg_constraint WHERE conrelid = 'pacht.vertrag'::regclass "
                            "AND conname LIKE 'vertrag_vertragsart_%';")
                self.assertEqual([r["conname"] for r in cur.fetchall()], ["vertrag_vertragsart_fkey"])
            codes = [a["code"] for a in svc.liste()]
            for c in ("LANDPACHT", "KLEINGARTEN", "JAGDPACHT", "GESTATTUNG", "SONSTIGES"):
                self.assertIn(c, codes)
            code = svc.anlegen("Test 143 Fischerei")
            self.assertEqual(code, "TEST_143_FISCHEREI")
            self.assertEqual(svc.liste()[-1]["code"], code)  # ans Ende
            with self.assertRaisesRegex(ValueError, "gibt es schon"):
                svc.anlegen("test 143 fischerei")
            with self.assertRaisesRegex(ValueError, "Bezeichnung"):
                svc.anlegen("  ")
            # Vertrag mit der neuen Art
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('VA-143-P', 'Vertragsart') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, vertragsart) "
                            "VALUES ('VA-143', %s, '2024-01-01', %s) RETURNING id;", (partei, code))
                vid = cur.fetchone()["id"]
            # unbekanntes Kürzel scheitert am Fremdschlüssel
            with self.assertRaises(Exception):
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.vertrag SET vertragsart = 'GIBT_ES_NICHT_143' WHERE id = %s;", (vid,))
            svc.aendern(code, "Test 143 Fischereipacht", True)
            self.assertEqual(svc.bezeichnungen()[code], "Test 143 Fischereipacht")
            with self.assertRaisesRegex(ValueError, "gibt es schon"):
                svc.aendern(code, "Landpacht", True)
            eintrag = next(a for a in svc.liste(mit_anzahl=True) if a["code"] == code)
            self.assertEqual(eintrag["anzahl_vertraege"], 1)
            with self.assertRaisesRegex(ValueError, "deaktivieren"):
                svc.loeschen(code)
            svc.aendern(code, "Test 143 Fischereipacht", False)
            self.assertNotIn(code, [a["code"] for a in svc.liste(nur_aktive=True)])
            self.assertIn(code, [a["code"] for a in svc.liste()])
            # Reihenfolge
            alle = [a["code"] for a in svc.liste()]
            svc.reihenfolge([code] + [c for c in alle if c != code])
            self.assertEqual(svc.liste()[0]["code"], code)
            svc.reihenfolge(alle)
            # Import: unbekanntes Kürzel wird ergänzt
            with self.db.get_cursor(commit=True) as cur:
                self.assertEqual(va.vertragsart_sicherstellen(cur, "TEST_143_IMPORT"), "TEST_143_IMPORT")
                self.assertEqual(va.vertragsart_sicherstellen(cur, ""), va.STANDARD)
            self.assertEqual(svc.bezeichnungen()["TEST_143_IMPORT"], "Test 143 Import")
            svc.loeschen("TEST_143_IMPORT")
            # nach dem Löschen des Vertrags lässt sich die Art löschen
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
            vid = None
            svc.loeschen(code)
            self.assertNotIn(code, svc.bezeichnungen())
        finally:
            with self.db.get_cursor(commit=True) as cur:
                if vid:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.vertragsart_katalog WHERE code LIKE 'TEST_143%%';")

    def test_27_pachtlose_verschmelzen_issue_146(self):
        """Angrenzende Lose eines Vertrags verschmelzen (Fuge geschlossen), Gliederung, Revisions-Log; Ablehnungen."""
        svc = ps.PachtflaecheStatusService(self.db)
        gls = gl.GliederungService(self.db)
        vid, vid2, partei, gml = None, None, None, None
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_Area(f.wkb_geometry) AS m2, ST_AsText(f.wkb_geometry) AS wkt
                    FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 8000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 6;""")
                f = cur.fetchone()
                gml, flst_m2 = f["gml_id"], float(f["m2"])
                # drei Streifen West | Mitte | Ost; zwischen West und Mitte eine 2-cm-Fuge (Digitalisierung)
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom),
                    x AS (SELECT ST_XMin(geom) x0, ST_XMax(geom) x1, ST_YMin(geom) - 1 y0, ST_YMax(geom) + 1 y1 FROM g)
                    SELECT ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 - 1, y0, x0 + (x1 - x0) / 3, y1, 25832))) w,
                           ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 + (x1 - x0) / 3 + 0.02, y0, x0 + 2 * (x1 - x0) / 3, y1, 25832))) m,
                           ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 + 2 * (x1 - x0) / 3, y0, x1 + 1, y1, 25832))) o
                    FROM g, x;""", (f["wkt"],))
                s = cur.fetchone()
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('VS-146-P', 'Verschmelzen') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('VS-146', %s, '2024-01-01') RETURNING id;", (partei,))
                vid = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('VS-146-B', %s, '2024-01-01') RETURNING id;", (partei,))
                vid2 = cur.fetchone()["id"]
            west = self.repo.create_pacht_flaeche_from_alkis(vid, "VS West", "ACKER", 300.0, [gml], s["w"])
            mitte = self.repo.create_pacht_flaeche_from_alkis(vid, "VS Mitte", "GRUENLAND", 200.0, [gml], s["m"])
            ost = self.repo.create_pacht_flaeche_from_alkis(vid, "VS Ost", "ACKER", 300.0, [gml], s["o"])
            self.assertEqual(len(gls.teilflaechen(gml)), 3)  # die 2-cm-Fuge ist ein Splitter, keine Teilfläche

            # Ablehnungen
            with self.assertRaisesRegex(ValueError, "mindestens zwei"):
                svc.verschmelzen_vorschau([west])
            with self.assertRaisesRegex(ValueError, "grenzen nicht aneinander"):
                svc.verschmelzen_vorschau([west, ost])
            fremd = self.repo.create_pacht_flaeche_from_alkis(vid2, "VS fremd", "ACKER", 300.0, [gml], s["o"])
            with self.assertRaisesRegex(ValueError, "desselben Vertrags"):
                svc.verschmelzen_vorschau([ost, fremd])
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                cur.execute("DELETE FROM pacht.pacht_flaeche WHERE id = %s;", (fremd,))
            with self.assertRaisesRegex(ValueError, "Grund"):
                svc.verschmelzen([west, mitte], west, " ")
            with self.assertRaisesRegex(ValueError, "führende Los"):
                svc.verschmelzen([west, mitte], ost, "Test")

            # West + Mitte -> Mitte führt (Nutzungsart Grünland bleibt), neue Bezeichnung
            info = svc.verschmelzen_vorschau([west, mitte])
            self.assertEqual(info["flurstuecke"], [gml])
            summe = info["flaeche_m2"]
            erg = svc.verschmelzen([west, mitte], mitte, "Bewirtschaftungseinheit", bearbeiter="tester",
                                   los_bezeichnung="VS West+Mitte")
            self.assertEqual((erg["pacht_flaeche_id"], erg["geloescht"]), (mitte, [west]))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT id, los_bezeichnung, nutzungsart_code, ST_NumGeometries(geom) AS teile, "
                            "flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE vertrag_id = %s ORDER BY id;", (vid,))
                rows = [dict(r) for r in cur.fetchall()]
            self.assertEqual([r["id"] for r in rows], [mitte, ost])
            self.assertEqual((rows[0]["los_bezeichnung"], rows[0]["nutzungsart_code"], rows[0]["teile"]),
                             ("VS West+Mitte", "GRUENLAND", 1))
            self.assertGreaterEqual(float(rows[0]["flaeche_gis_m2"]), summe)  # Fuge geschlossen
            self.assertLess(float(rows[0]["flaeche_gis_m2"]) - summe, 10.0)
            # Gliederung: zwei Teilflächen, lückenlos
            teile = gls.teilflaechen(gml)
            self.assertEqual(sorted(t["pacht_flaeche_id"] for t in teile), sorted([mitte, ost]))
            p = gls.pruefen(gml)
            self.assertLess(p["luecke_m2"] + p["ueberlappung_m2"], 0.5)
            # Revisions-Log: Vergrößerung und Löschung mit Grund
            hist = self.repo.list_fortfuehrung_historie(vid)
            arten = {(h["ereignis_typ"], h["los_bezeichnung"]) for h in hist}
            self.assertIn(("PACHTFLAECHE_GELOESCHT", "VS West"), arten)
            self.assertTrue(any(h["ereignis_typ"] == "TEILFLAECHE_ZUSCHNITT" and "Bewirtschaftungseinheit" in h["bemerkung"]
                                and "VS West, VS Mitte" in h["bemerkung"] for h in hist))

            # alle: Flurstück wieder ungeteilt
            svc.verschmelzen([mitte, ost], ost, "Ganzer Schlag")
            self.assertEqual(gls.teilflaechen(gml), [])
            with self.db.get_cursor() as cur:
                cur.execute("SELECT ist_teilflaeche, flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", (ost,))
                r = cur.fetchone()
            self.assertFalse(r["ist_teilflaeche"])
            self.assertAlmostEqual(float(r["flaeche_gis_m2"]), flst_m2, delta=1.0)
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                for v in (vid, vid2):
                    if v:
                        cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (v,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_28_vertragsgenerator_kern_issue_152(self):
        """Grundgerüste je Vertragsart, Bausteine mit Versionen, Vorlage speichern, Entwurf als Kopie mit Herkunft,
        Platzhalter-Werte eines Vertrags; Stammdaten des Verpächters."""
        svc = vt.VertragstextService(self.db)
        va.VertragsartService(self.db).ensure_schema()
        svc.ensure_schema()
        with self.db.get_cursor() as cur:
            cur.execute("SELECT versioniert, symbol FROM pacht.dokument_art WHERE code = 'VERTRAGSTEXT';")
            self.assertEqual(dict(cur.fetchone()), {"versioniert": True, "symbol": "📝"})
            cur.execute("SELECT id FROM pacht.vertragsvorlage;")
            vorher_vorlagen = {r["id"] for r in cur.fetchall()}
            cur.execute("SELECT id FROM pacht.textbaustein;")
            vorher_bausteine = {r["id"] for r in cur.fetchall()}
        verpaechter_vorher = svc.verpaechter()
        vid, partei, gml = None, None, None
        try:
            # Grundgerüste: je aktive Vertragsart eine Vorlage, idempotent
            neu = svc.grundgerueste_anlegen(bearbeiter="tester")
            arten_mit = {v["vertragsart_code"] for v in svc.liste_vorlagen()}
            for code in ("LANDPACHT", "KLEINGARTEN", "JAGDPACHT", "GESTATTUNG", "SONSTIGES"):
                self.assertIn(code, arten_mit)
            self.assertEqual(svc.grundgerueste_anlegen(), 0)
            land = next(v for v in svc.liste_vorlagen("LANDPACHT") if v["vertragsart_code"] == "LANDPACHT")
            vorlage = svc.vorlage(land["id"])
            typen = [a["abschnitt_typ"] for a in vorlage["abschnitte"]]
            if neu:
                self.assertEqual(typen[:4], ["VERTRAGSPARTEIEN", "PACHTGEGENSTAND", "PACHTZEIT", "PACHTZINS"])
                self.assertFalse(vorlage["abschnitte"][0]["nummeriert"])
            self.assertEqual(vorlage["layout"]["rand_links_mm"], 25.0)  # Standard ergänzt

            # Baustein: neue Version nur bei geändertem Inhalt
            bid = svc.baustein_speichern(None, "Test 152 Pachtzins", "PACHTZINS",
                                         "<p>Pacht «Vertrag.Jahrespacht» €</p>", ["LANDPACHT"], bearbeiter="tester")
            svc.baustein_speichern(bid, "Test 152 Pachtzins", "PACHTZINS", "<p>Pacht «Vertrag.Jahrespacht» €</p>",
                                   ["LANDPACHT"])
            self.assertEqual(len(svc.versionen(bid)), 1)
            svc.baustein_speichern(bid, "Test 152 Pachtzins", "PACHTZINS", "<p>Pacht jährlich «Vertrag.Jahrespacht» €</p>",
                                   ["LANDPACHT"], bearbeiter="tester2")
            self.assertEqual([v["version"] for v in svc.versionen(bid)], [2, 1])
            self.assertEqual(svc.baustein(bid, 1)["inhalt_html"], "<p>Pacht «Vertrag.Jahrespacht» €</p>")
            self.assertIn(bid, [b["id"] for b in svc.liste_bausteine("PACHTZINS", "LANDPACHT")])
            self.assertNotIn(bid, [b["id"] for b in svc.liste_bausteine("PACHTZINS", "JAGDPACHT")])
            with self.assertRaisesRegex(ValueError, "Abschnittstyp"):
                svc.baustein_speichern(None, "X", "GIBT_ES_NICHT", "")

            # Vorlage speichern und Entwurf daraus: Kopie des gewählten Bausteins mit Herkunft
            vorlage_id = svc.vorlage_speichern({
                "bezeichnung": "Test 152 Vorlage", "vertragsart_code": "LANDPACHT", "titel": "Testvertrag",
                "layout": {"rand_links_mm": 30, "unbekannt": 1},
                "abschnitte": [{"titel": "Parteien", "abschnitt_typ": "VERTRAGSPARTEIEN", "nummeriert": False},
                               {"titel": "Pachtzins", "abschnitt_typ": "PACHTZINS", "standard_baustein_id": bid},
                               {"titel": "Schluss", "abschnitt_typ": "SCHLUSS", "pflicht": False}]})
            v = svc.vorlage(vorlage_id)
            self.assertEqual((v["layout"]["rand_links_mm"], "unbekannt" in v["layout"]), (30, False))
            with self.assertRaisesRegex(ValueError, "mindestens einen Abschnitt"):
                svc.vorlage_speichern({"bezeichnung": "leer", "abschnitte": []})
            inhalt = svc.entwurf_aus_vorlage(vorlage_id, {v["abschnitte"][2]["id"]: None})
            self.assertEqual([a["titel"] for a in inhalt["abschnitte"]], ["Parteien", "Pachtzins", "Schluss"])
            self.assertEqual(inhalt["abschnitte"][1]["herkunft"],
                             {"baustein_id": bid, "version": 2, "bezeichnung": "Test 152 Pachtzins"})
            self.assertIn("jährlich", inhalt["abschnitte"][1]["html"])
            self.assertEqual((inhalt["abschnitte"][0]["html"], inhalt["abschnitte"][2]["html"]), ("", ""))

            # Vertrag mit Fläche: Platzhalter-Werte, Entwurf speichern und laden
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 1000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 7;""")
                gml = cur.fetchone()["gml_id"]
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname, strasse_hausnr, plz, ort) "
                            "VALUES ('VT-152-P', 'Generator', 'Gerda', 'Feldweg 1', '12345', 'Musterdorf') RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtende, "
                            "pachtzins_pauschal_eur, kuendigungsfrist_monate, zahlungsweise) "
                            "VALUES ('VT-152', %s, '2025-10-01', NULL, 1234.5, 6, 'JAEHRLICH') RETURNING id;", (partei,))
                vid = cur.fetchone()["id"]
            self.repo.create_pacht_flaeche_from_alkis(vid, "VT Los", "ACKER", 300.0, [gml])
            svc.set_verpaechter({"name": "Gemeinde Test", "anschrift": "Rathausplatz 1, 12345 Test", "ort": "Test",
                                 "vertreten": "vertreten durch den Bürgermeister"})
            w = svc.werte(vid, heute=date(2026, 11, 13))
            self.assertEqual((w["Vertrag.Nummer"], w["Vertrag.Art"], w["Vertrag.Pachtbeginn"], w["Vertrag.Pachtende"]),
                             ("VT-152", "Landpacht", "01.10.2025", "unbefristet"))
            self.assertEqual((w["Vertrag.Jahrespacht"], w["Vertrag.Zahlungsweise"], w["Vertrag.Kündigungsfrist"]),
                             ("1.234,50", "jährlich", 6))
            self.assertEqual((w["Pächter.Name"], w["Pächter.Anschrift"]), ("Generator, Gerda", "Feldweg 1, 12345 Musterdorf"))
            self.assertEqual((w["Verpächter.Name"], w["Verpächter.Ort"], w["Datum.Heute"]), ("Gemeinde Test", "Test", "13.11.2026"))
            self.assertEqual(w["Flurstücke.Anzahl"], 1)
            self.assertEqual(len(w["_flurstuecke"]), 1)
            self.assertIn("Flur", w["Flurstücke.Liste"])
            self.assertIsNone(w["Bild.Logo"])
            # Satz: Werte eingesetzt, nummeriert ab dem ersten nummerierten Abschnitt
            inhalt["abschnitte"][0]["html"] = "<p>«Pächter.Name» und «Verpächter.Name»</p>"
            satz = svc.satz(inhalt, w)
            self.assertIn("Generator, Gerda und Gemeinde Test", satz.rumpf_html)
            self.assertIn("§ 1 Pachtzins", satz.rumpf_html)
            self.assertIn("1.234,50", satz.rumpf_html)
            svc.entwurf_speichern(vid, inhalt, bearbeiter="tester")
            geladen = svc.entwurf(vid)
            self.assertEqual(geladen["abschnitte"], inhalt["abschnitte"])
            self.assertEqual(geladen["_bearbeiter"], "tester")
            svc.entwurf_loeschen(vid)
            self.assertIsNone(svc.entwurf(vid))
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                if vid:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
                # nur die Testdaten entfernen; Grundgerüste aus diesem Lauf ebenfalls, vorhandene Vorlagen bleiben
                cur.execute("DELETE FROM pacht.vertragsvorlage WHERE NOT (id = ANY(%s));", (list(vorher_vorlagen),))
                cur.execute("DELETE FROM pacht.textbaustein WHERE NOT (id = ANY(%s));", (list(vorher_bausteine),))
            svc.set_verpaechter(verpaechter_vorher)
            if not any(verpaechter_vorher.values()):
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vt.KEY_VERPAECHTER,))

    def test_29_nutzungsarten_issue_165(self):
        """ALKIS-Standard im Katalog, bisherige Kürzel zugeordnet, Pachtlose unverändert; eigene anlegen/ändern/löschen;
        ALKIS nur deaktivieren; Liste mit inaktiver eigener Art; Vorschlag aus der ALKIS-Nutzung."""
        svc = na.NutzungsartService(self.db)
        gl.GliederungService(self.db).ensure_schema()
        with self.db.get_cursor() as cur:
            cur.execute("SELECT nutzungsart_code, COUNT(*) AS n FROM pacht.pacht_flaeche GROUP BY 1;")
            lose_vorher = {r["nutzungsart_code"]: r["n"] for r in cur.fetchall()}
        svc.ensure_schema()
        with self.db.get_cursor() as cur:
            cur.execute("SELECT code, aktiv FROM pacht.nutzungsart_katalog;")
            aktiv_vorher = {r["code"]: r["aktiv"] for r in cur.fetchall()}
        try:
            alle = {n["code"]: n for n in svc.liste()}
            for code, bez, objektart, merkmal, _p, _s in na.ALKIS_NUTZUNGSARTEN:
                self.assertEqual((alle[code]["quelle"], alle[code]["alkis_objektart"], alle[code]["alkis_veg_merkmal"]),
                                 ("ALKIS", objektart, merkmal), code)
            self.assertEqual(alle["GRUENLAND"]["alkis_veg_merkmal"], 1020)
            for code in ("OEKOKONTO", "SONSTIGES"):
                if code in alle:
                    self.assertEqual(alle[code]["quelle"], "EIGEN")
            with self.db.get_cursor() as cur:
                cur.execute("SELECT nutzungsart_code, COUNT(*) AS n FROM pacht.pacht_flaeche GROUP BY 1;")
                self.assertEqual({r["nutzungsart_code"]: r["n"] for r in cur.fetchall()}, lose_vorher)
            reihenfolge = [n["code"] for n in svc.liste()]
            self.assertLess(reihenfolge.index("ACKER"), reihenfolge.index("GRUENLAND"))
            self.assertLess(reihenfolge.index("UNLAND"), reihenfolge.index("SONSTIGES") if "SONSTIGES" in reihenfolge
                            else len(reihenfolge))

            # eigene Nutzungsart
            code = svc.anlegen("Test 165 Blühstreifen", 120)
            self.assertEqual(code, "TEST_165_BLUEHSTREIFEN")
            with self.assertRaisesRegex(ValueError, "gibt es schon"):
                svc.anlegen("test 165 blühstreifen")
            svc.aendern(code, "Test 165 Blühfläche", 130, False, False)
            n = next(x for x in svc.liste() if x["code"] == code)
            self.assertEqual((n["bezeichnung"], float(n["standard_preis_ha"]), n["aktiv"]), ("Test 165 Blühfläche", 130, False))
            self.assertNotIn(code, [x["code"] for x in svc.liste(nur_aktive=True)])
            self.assertIn(code, [x["code"] for x in svc.liste(nur_aktive=True, auch=code)])
            self.assertNotIn(code, [x["code"] for x in self.repo.list_nutzungsarten()])
            self.assertIn(code, [x["code"] for x in self.repo.list_nutzungsarten(auch=code)])
            svc.loeschen(code)
            self.assertNotIn(code, [x["code"] for x in svc.liste()])
            with self.assertRaisesRegex(ValueError, "deaktivieren"):
                svc.loeschen("ACKER")
            if lose_vorher.get("ACKER"):
                with self.assertRaises(ValueError):
                    svc.loeschen("ACKER")

            # Vorschlag aus ALKIS: Flurstück überwiegend Grünland bzw. Ackerland
            with self.db.get_cursor() as cur:
                cur.execute("""
                    SELECT f.gml_id, l.vegetationsmerkmal
                    FROM public.ax_flurstueck f
                    JOIN public.ax_landwirtschaft l ON l.endet IS NULL AND ST_Intersects(l.wkb_geometry, f.wkb_geometry)
                    WHERE f.endet IS NULL AND l.vegetationsmerkmal IN (1010, 1020)
                      AND ST_Area(ST_Intersection(l.wkb_geometry, f.wkb_geometry)) > 0.9 * ST_Area(f.wkb_geometry)
                    ORDER BY l.vegetationsmerkmal, f.gml_id;""")
                treffer = {r["vegetationsmerkmal"]: r["gml_id"] for r in cur.fetchall()}
            if 1020 in treffer:
                self.assertEqual(svc.vorschlag(gml_ids=[treffer[1020]]), "GRUENLAND")
                svc.aendern("GRUENLAND", alle["GRUENLAND"]["bezeichnung"], alle["GRUENLAND"]["standard_preis_ha"],
                            alle["GRUENLAND"]["ueberlagernd"], False, alle["GRUENLAND"]["beschreibung"] or "")
                self.assertIsNone(svc.vorschlag(gml_ids=[treffer[1020]]))  # inaktiv: kein Vorschlag
            if 1010 in treffer:
                self.assertEqual(svc.vorschlag(gml_ids=[treffer[1010]]), "ACKER")
            self.assertIsNone(svc.vorschlag(wkt="POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))"))
            self.assertIsNone(svc.vorschlag())
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.nutzungsart_katalog WHERE code LIKE 'TEST_165%%';")
                for code, aktiv in aktiv_vorher.items():
                    cur.execute("UPDATE pacht.nutzungsart_katalog SET aktiv = %s WHERE code = %s;", (aktiv, code))

    def test_24_los_angaben_und_vertragswechsel_issue_110(self):
        """Angaben ändern; anderem Vertrag zuordnen als Korrektur bzw. Weiterverpachten (Gliederung bleibt)."""
        svc = ps.PachtflaecheStatusService(self.db)
        gls = gl.GliederungService(self.db)
        vertraege, partei, gml = [], None, None
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 5000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 4;""")
                f = cur.fetchone()
                gml = f["gml_id"]
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom)
                    SELECT ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(ST_XMin(geom) - 1, ST_YMin(geom) - 1,
                               ST_X(ST_Centroid(geom)), ST_YMax(geom) + 1, 25832))) AS links,
                           ST_AsText(ST_Difference(geom, ST_MakeEnvelope(ST_XMin(geom) - 1, ST_YMin(geom) - 1,
                               ST_X(ST_Centroid(geom)), ST_YMax(geom) + 1, 25832))) AS rechts FROM g;""", (f["wkt"],))
                s = cur.fetchone()
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('VW-110-P', 'Wechsel') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                for nr in ("VW-110-A", "VW-110-B", "VW-110-C"):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
                    vertraege.append(cur.fetchone()["id"])
            va, vb, vc = vertraege
            gls.schneiden(gml, None, [
                {"wkt": s["links"], "ziel": gl.NEUES_LOS, "vertrag_id": va, "bezeichnung": "VW Los West"},
                {"wkt": s["rechts"], "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Ost"}],
                {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 300})
            fid = next(t["pacht_flaeche_id"] for t in gls.teilflaechen(gml) if t["status"] == gl.VERPACHTET)
            tf_id = next(t["id"] for t in gls.teilflaechen(gml) if t["status"] == gl.VERPACHTET)
            gls.umbenennen(tf_id, "Westteil")

            # Angaben ändern: ohne Änderung nichts, ohne Grund Hinweis, sonst protokolliert
            self.assertEqual(svc.angaben_aendern(fid, "VW Los West", "ACKER", None, ""), [])
            with self.assertRaisesRegex(ValueError, "Grund"):
                svc.angaben_aendern(fid, "VW Los West", "GRUENLAND", None, " ")
            geaendert = svc.angaben_aendern(fid, "VW Wiese West", "GRUENLAND", "kein Umbruch", "umgewandelt",
                                            bearbeiter="tester", preis_pro_einheit_eur=220)
            self.assertEqual(geaendert, ["Bezeichnung", "Nutzungsart", "Auflagen", "Preis"])
            a = svc.los_angaben(fid)
            self.assertEqual((a["los_bezeichnung"], a["nutzungsart_code"], a["auflagen"], float(a["preis_pro_einheit_eur"])),
                             ("VW Wiese West", "GRUENLAND", "kein Umbruch", 220.0))
            h = self.repo.list_fortfuehrung_historie(va)[0]
            self.assertEqual((h["ereignis_typ"], h["bemerkung"], h["bearbeiter"]), (ps.ANGABEN, "umgewandelt", "tester"))
            self.assertIn("Nutzungsart: ACKER", h["alt_flurstuecke_text"])
            self.assertIn("Nutzungsart: GRUENLAND", h["neu_flurstuecke_text"])

            # Korrektur: das Los wechselt den Vertrag; beide Verträge protokollieren; Teilfläche zeigt Vertrag B
            with self.assertRaisesRegex(ValueError, "anderen Vertrag"):
                svc.vertrag_wechseln(fid, va, "x")
            erg = svc.vertrag_wechseln(fid, vb, "falsch erfasst", bearbeiter="tester")
            self.assertEqual((erg["pacht_flaeche_id"], erg["von"], erg["nach"]), (fid, "VW-110-A", "VW-110-B"))
            self.assertEqual(svc.los_angaben(fid)["vertrag_id"], vb)
            for vid in (va, vb):
                self.assertEqual(self.repo.list_fortfuehrung_historie(vid)[0]["ereignis_typ"], ps.GEWECHSELT)
            self.assertEqual(next(t for t in gls.teilflaechen(gml) if t["id"] == tf_id)["vertragsnummer"], "VW-110-B")

            # Weiterverpachten zum Datum: altes Los beendet, neues Los in C, Teilfläche „Westteil“ bleibt
            erg = svc.vertrag_wechseln(fid, vc, "Pächterwechsel", weiterverpachten_zum=date(2026, 10, 1),
                                       pacht_neu={vc: 777})
            neu = erg["pacht_flaeche_id"]
            self.assertNotEqual(neu, fid)
            alt = svc.los_angaben(fid)
            self.assertFalse(alt["aktiv"])
            self.assertEqual(svc.los_angaben(neu)["vertrag_id"], vc)
            self.assertEqual(svc.los_angaben(neu)["nutzungsart_code"], "GRUENLAND")
            westteil = next(t for t in gls.teilflaechen(gml) if t["id"] == tf_id)
            self.assertEqual((westteil["bezeichnung"], westteil["pacht_flaeche_id"], westteil["vertragsnummer"]),
                             ("Westteil", neu, "VW-110-C"))
            self.assertEqual([h["ereignis_typ"] for h in self.repo.list_fortfuehrung_historie(vb)][:1], [ps.BEENDET])
            self.assertIn("weiterverpachtet an Vertrag VW-110-C",
                          self.repo.list_fortfuehrung_historie(vb)[0]["neu_flurstuecke_text"])
            self.assertEqual(self.repo.list_fortfuehrung_historie(vc)[0]["ereignis_typ"], ps.WEITERVERPACHTET)
            self.assertEqual(next(v for v in self.repo.list_vertraege() if v["id"] == vc)["jahrespacht_eur"], 777)
            p = gls.pruefen(gml)
            self.assertLess(p["luecke_m2"] + p["ueberlappung_m2"], 0.5)
            with self.assertRaisesRegex(ValueError, "Beendete"):
                svc.vertrag_wechseln(fid, va, "x")
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                for vid in vertraege:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_17d_vertrag_kopieren(self):
        """Verträge kopieren (umhängen, kopieren, ohne Flächen) und vervielfältigen: übernommene Angaben laut
        Einstellung, Nummernvorschlag, Kennzeichen „Klon – noch zu prüfen“, Gliederung bleibt stimmig, GeoPackage."""
        from datetime import timedelta

        from pachtkern import vertrag_kopie as vk
        from pachtkern import vertragstext as vt

        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "19_vertrag_kopie.sql").read_text(encoding="utf-8")
        self.assertIn(vk.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{vk.KEY_SCHEMA}', '{vk.SCHEMA_STAND}')", sql)
        self.assertEqual(vk.nummern_vorschlag("PV-1", {"pv-1-2", "PV-1"}, 3), ["PV-1-1", "PV-1-3", "PV-1-4"])

        svc = vk.VertragKopieService(self.db)
        svc.ensure_schema(erzwingen=True)
        gls = gl.GliederungService(self.db)
        with self.db.get_cursor() as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (vk.KEY_FELDER,))
            r = cur.fetchone()
            felder_vorher = r["wert"] if r else None
        vertraege, parteien, gml = [], [], None
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 5000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 6;""")
                f = cur.fetchone()
                gml = f["gml_id"]
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom)
                    SELECT ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(ST_XMin(geom) - 1, ST_YMin(geom) - 1,
                               ST_X(ST_Centroid(geom)), ST_YMax(geom) + 1, 25832))) AS links,
                           ST_AsText(ST_Difference(geom, ST_MakeEnvelope(ST_XMin(geom) - 1, ST_YMin(geom) - 1,
                               ST_X(ST_Centroid(geom)), ST_YMax(geom) + 1, 25832))) AS rechts FROM g;""", (f["wkt"],))
                s = cur.fetchone()
                for nr in ("KV-211-P1", "KV-211-P2", "KV-211-P3"):
                    cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES (%s, 'Kopie') "
                                "RETURNING id;", (nr,))
                    parteien.append(cur.fetchone()["id"])
                cur.execute("""INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, vertragsart, pachtbeginn, pachtende,
                                   kuendigungsfrist_monate, auto_verlaengerung_jahre, zahlungsweise, faelligkeitstag,
                                   pachtzins_pauschal_eur, aktenzeichen, besondere_vereinbarungen)
                               VALUES ('KV-211', %s, 'KLEINGARTEN', '2020-01-01', '2032-12-31', 3, 2, 'QUARTALSWEISE',
                                       '15.11.', 480, 'AZ-211', 'Hecke schneiden') RETURNING id;""", (parteien[0],))
                ursprung = cur.fetchone()["id"]
                vertraege.append(ursprung)
            gls.schneiden(gml, None, [
                {"wkt": s["links"], "ziel": gl.NEUES_LOS, "vertrag_id": ursprung, "bezeichnung": "KV Los West"},
                {"wkt": s["rechts"], "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Ost"}],
                {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 300})
            los = next(t["pacht_flaeche_id"] for t in gls.teilflaechen(gml) if t["status"] == gl.VERPACHTET)
            vt.VertragstextService(self.db).ensure_schema()
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.vertragstext_entwurf (vertrag_id, inhalt) VALUES (%s, %s);",
                            (ursprung, '{"abschnitte": []}'))

            # Einstellung: Standard ohne Aktenzeichen; gespeicherte Auswahl gilt
            svc.set_felder([])
            self.assertEqual(svc.felder(), [])
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vk.KEY_FELDER,))
            self.assertEqual(svc.felder(), [f.code for f in vk.FELDER if f.code != "aktenzeichen"])
            svc.set_felder(["vertragsart", "fristen", "gibt_es_nicht"])
            self.assertEqual(svc.felder(), ["vertragsart", "fristen"])

            # Vervielfältigung: drei Verträge, je eigener Pächter, keine Flächen, Angaben laut Einstellung
            nummern = svc.nummern(ursprung, 3)
            self.assertEqual(nummern, ["KV-211-1", "KV-211-2", "KV-211-3"])
            with self.assertRaisesRegex(ValueError, "keine Pachtflächen"):
                svc.erstellen(ursprung, [{"vertragsnummer": n, "paechter_id": parteien[1]} for n in nummern],
                              flaechen=vk.KOPIERT)
            with self.assertRaisesRegex(ValueError, "schon vergeben"):
                svc.erstellen(ursprung, [{"vertragsnummer": "kv-211", "paechter_id": parteien[1]}])
            with self.assertRaisesRegex(ValueError, "mehrfach"):
                svc.erstellen(ursprung, [{"vertragsnummer": "X1", "paechter_id": parteien[1]},
                                         {"vertragsnummer": "x1", "paechter_id": parteien[1]}])
            with self.assertRaisesRegex(ValueError, "Pächter"):
                svc.erstellen(ursprung, [{"vertragsnummer": "X1", "paechter_id": None}])
            klone = svc.erstellen(ursprung, [{"vertragsnummer": n, "paechter_id": p}
                                             for n, p in zip(nummern, parteien)], pachtbeginn=date(2027, 1, 1),
                                  bearbeiter="tester")
            vertraege += klone
            with self.db.get_cursor() as cur:
                cur.execute("SELECT * FROM pacht.vertrag WHERE id = ANY(%s) ORDER BY id;", (klone,))
                neu = [dict(r) for r in cur.fetchall()]
                cur.execute("SELECT COUNT(*) AS n FROM pacht.pacht_flaeche WHERE vertrag_id = ANY(%s);", (klone,))
                self.assertEqual(cur.fetchone()["n"], 0)
            self.assertEqual([v["paechter_id"] for v in neu], parteien)
            for v in neu:
                self.assertEqual((v["vertragsart"], v["kuendigungsfrist_monate"], v["auto_verlaengerung_jahre"]),
                                 ("KLEINGARTEN", 3, 2))                      # übernommen
                self.assertEqual((v["pachtbeginn"], v["pachtende"], v["zahlungsweise"], v["faelligkeitstag"],
                                  v["pachtzins_pauschal_eur"], v["aktenzeichen"], v["besondere_vereinbarungen"],
                                  v["status"], v["vorgänger_vertrag_id"]),
                                 (date(2027, 1, 1), None, "JAEHRLICH", "01.10.", None, None, None, "ENTWURF", None))
            k = svc.kennzeichen()
            self.assertEqual({k[i]["art"] for i in klone}, {vk.VERVIELFAELTIGUNG})
            self.assertTrue(all(k[i]["pruefen"] and k[i]["ursprung_nummer"] == "KV-211" for i in klone))
            self.assertEqual(svc.nummern(ursprung, 1), ["KV-211-4"])
            # Prüfung abschließen und wieder markieren
            self.assertEqual(svc.pruefung_abschliessen(klone[:2], "tester"), 2)
            self.assertEqual(svc.pruefung_abschliessen(klone[:2]), 0)
            k = svc.kennzeichen()
            self.assertEqual([k[i]["pruefen"] for i in klone], [False, False, True])
            svc.als_klon_markieren(klone[0])
            self.assertTrue(svc.kennzeichen()[klone[0]]["pruefen"])

            # Kopie mit allen Angaben und kopierten Flächen: Ursprung unverändert, Doppelverpachtung
            alle = [f.code for f in vk.FELDER]
            [kopie] = svc.erstellen(ursprung, [{"vertragsnummer": "KV-211-K", "paechter_id": parteien[0]}], alle,
                                    flaechen=vk.KOPIERT, status="AKTIV", pruefen=False)
            vertraege.append(kopie)
            with self.db.get_cursor() as cur:
                cur.execute("SELECT * FROM pacht.vertrag WHERE id = %s;", (kopie,))
                v = cur.fetchone()
                cur.execute("SELECT * FROM pacht.pacht_flaeche WHERE vertrag_id = %s;", (kopie,))
                kopien = cur.fetchall()
                cur.execute("SELECT COUNT(*) AS n FROM pacht.vertragstext_entwurf WHERE vertrag_id = %s;", (kopie,))
                self.assertEqual(cur.fetchone()["n"], 1)
            self.assertEqual((v["pachtbeginn"], v["pachtende"], v["zahlungsweise"], v["faelligkeitstag"],
                              float(v["pachtzins_pauschal_eur"]), v["aktenzeichen"], v["besondere_vereinbarungen"],
                              v["status"]),
                             (date(2020, 1, 1), date(2032, 12, 31), "QUARTALSWEISE", "15.11.", 480.0, "AZ-211",
                              "Hecke schneiden", "AKTIV"))
            self.assertEqual(len(kopien), 1)
            self.assertEqual((kopien[0]["los_bezeichnung"], kopien[0]["nutzungsart_code"]), ("KV Los West", "ACKER"))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT aktiv FROM pacht.pacht_flaeche WHERE id = %s;", (los,))
                self.assertTrue(cur.fetchone()["aktiv"])                   # Ursprung unverändert
            h = self.repo.list_fortfuehrung_historie(kopie)[0]
            self.assertIn("kopiert aus Vertrag KV-211", h["neu_flurstuecke_text"])
            self.assertFalse(svc.kennzeichen()[kopie]["pruefen"])
            # kopiertes Los wieder entfernen, damit die Gliederung für den Folgevertrag eindeutig bleibt
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (kopie,))
            vertraege.remove(kopie)
            self.assertNotIn(kopie, svc.kennzeichen())                     # Kennzeichen mit dem Vertrag gelöscht

            # Folgevertrag: Flächen umhängen – Lose des Ursprungs enden, Ursprung endet am Vortag
            with self.assertRaisesRegex(ValueError, "Wechsel"):
                svc.erstellen(ursprung, [{"vertragsnummer": "KV-211-F", "paechter_id": parteien[1]}],
                              flaechen=vk.UMGEHAENGT)
            with self.assertRaisesRegex(ValueError, "nach dem Pachtbeginn"):
                svc.erstellen(ursprung, [{"vertragsnummer": "KV-211-F", "paechter_id": parteien[1]}],
                              flaechen=vk.UMGEHAENGT, pachtbeginn=date(2019, 1, 1))
            # Dokumente des Ursprungs: zwei Versionen einer Art und ein weiteres Dokument
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT code FROM pacht.dokument_art ORDER BY code LIMIT 2;")
                art_a, art_b = [r["code"] for r in cur.fetchall()]
                for art, aktiv in ((art_a, False), (art_a, True), (art_b, True)):
                    cur.execute("INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, "
                                "ablage, inhalt, groesse_bytes, ist_aktiv) VALUES (%s, %s, 'KV', 'kv.txt', 'text/plain', "
                                "'DB', 'x', 1, %s);", (ursprung, art, aktiv))
            doks = {d["code"]: d for d in svc.dokumente(ursprung)}
            self.assertEqual((doks[art_a]["anzahl"], doks[art_b]["anzahl"]), (2, 1))
            with self.assertRaisesRegex(ValueError, "nur auf einen neuen Vertrag"):
                svc.erstellen(ursprung, [{"vertragsnummer": "X1", "paechter_id": parteien[1]},
                                         {"vertragsnummer": "X2", "paechter_id": parteien[1]}], dokument_arten=[art_a])
            [folge] = svc.erstellen(ursprung, [{"vertragsnummer": "KV-211-F", "paechter_id": parteien[1]}], alle,
                                    flaechen=vk.UMGEHAENGT, status="AKTIV", pachtbeginn=date(2025, 7, 1),
                                    bearbeiter="tester", dokument_arten=[art_a])
            # übertragen, nicht kopiert: beide Versionen nur noch am neuen Vertrag, die andere Art bleibt
            with self.db.get_cursor() as cur:
                cur.execute("SELECT vertrag_id, dokument_art_code, COUNT(*) AS n FROM pacht.dokument "
                            "WHERE vertrag_id = ANY(%s) GROUP BY 1, 2 ORDER BY 1, 2;", ([ursprung, folge],))
                self.assertEqual(sorted((r["vertrag_id"], r["dokument_art_code"], r["n"]) for r in cur.fetchall()),
                                 sorted([(ursprung, art_b, 1), (folge, art_a, 2)]))
            vertraege.append(folge)
            with self.db.get_cursor() as cur:
                cur.execute("SELECT id, pachtbeginn, pachtende, status FROM pacht.vertrag WHERE id = ANY(%s);",
                            ([ursprung, folge],))
                v = {r["id"]: r for r in cur.fetchall()}
                cur.execute("SELECT id, aktiv, beendet_am FROM pacht.pacht_flaeche WHERE id = %s;", (los,))
                alt = cur.fetchone()
                cur.execute("SELECT id, los_bezeichnung FROM pacht.pacht_flaeche WHERE vertrag_id = %s AND aktiv;",
                            (folge,))
                neu_lose = cur.fetchall()
            self.assertEqual((v[ursprung]["pachtende"], v[ursprung]["status"]), (date(2025, 6, 30), "ABGELAUFEN"))
            self.assertEqual((v[folge]["pachtbeginn"], v[folge]["pachtende"], v[folge]["status"]),
                             (date(2025, 7, 1), date(2032, 12, 31), "AKTIV"))
            self.assertEqual((alt["aktiv"], alt["beendet_am"]), (False, date(2025, 7, 1)))
            self.assertEqual([r["los_bezeichnung"] for r in neu_lose], ["KV Los West"])
            west = next(t for t in gls.teilflaechen(gml) if t["status"] == gl.VERPACHTET)
            self.assertEqual((west["pacht_flaeche_id"], west["vertragsnummer"]), (neu_lose[0]["id"], "KV-211-F"))
            p = gls.pruefen(gml)
            self.assertLess(p["luecke_m2"] + p["ueberlappung_m2"], 0.5)
            self.assertEqual(self.repo.list_fortfuehrung_historie(folge)[0]["ereignis_typ"], ps.WEITERVERPACHTET)
            self.assertEqual(svc.kennzeichen()[folge]["flaechen"], vk.UMGEHAENGT)
            with self.assertRaisesRegex(ValueError, "keine aktiven Pachtflächen"):
                svc.erstellen(ursprung, [{"vertragsnummer": "KV-211-G", "paechter_id": parteien[1]}],
                              flaechen=vk.UMGEHAENGT, pachtbeginn=date(2026, 1, 1))
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE vertrag_id = ANY(%s);", ([ursprung, folge],))
            # Wechsel in der Zukunft: Ursprung „gekündigt“
            [folge2] = svc.erstellen(folge, [{"vertragsnummer": "KV-211-F2", "paechter_id": parteien[2]}],
                                     flaechen=vk.UMGEHAENGT, pachtbeginn=date.today() + timedelta(days=30))
            vertraege.append(folge2)
            with self.db.get_cursor() as cur:
                cur.execute("SELECT status, pachtende FROM pacht.vertrag WHERE id = %s;", (folge,))
                self.assertEqual(dict(cur.fetchone()), {"status": "GEKUENDIGT",
                                                         "pachtende": date.today() + timedelta(days=29)})

            # GeoPackage: Kennzeichen übersteht Wiederherstellen und Zusammenführen
            with tempfile.TemporaryDirectory() as tmp:
                gpkg = Path(tmp) / "kopie.gpkg"
                PachtGeoPackageTransfer(self.db).export_to_gpkg(gpkg)
                vorher = {i: (x["pruefen"], x["ursprung_id"], x["art"]) for i, x in svc.kennzeichen().items()}
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual({i: (x["pruefen"], x["ursprung_id"], x["art"]) for i, x in svc.kennzeichen().items()},
                                 vorher)
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(len(svc.kennzeichen()), len(vorher))
        finally:
            with self.db.get_cursor(commit=True) as cur:
                if felder_vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vk.KEY_FELDER,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (felder_vorher, vk.KEY_FELDER))
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                for vid in reversed(vertraege):
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                for pid in parteien:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (pid,))
                if gml:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_17f_vertrag_sortierung(self):
        """Vertragsauswahl nach Pächter (Nachname bzw. Hofname, Vorname, Vertragsnummer; ä wie a) oder Nummer."""
        from pachtkern import vertrag_sortierung as vs

        vertraege = [
            {"vertragsnummer": "PV-10", "paechter_name": "Ökohof Brinkmann", "paechter_nachname": "Ökohof Brinkmann",
             "paechter_vorname": None},
            {"vertragsnummer": "PV-9", "paechter_name": "Schulzmuster, Anna", "paechter_nachname": "Schulzmuster",
             "paechter_vorname": "Anna"},
            {"vertragsnummer": "PV-2", "paechter_name": "Hof Achterberg", "paechter_nachname": "Hof Achterberg",
             "paechter_vorname": None},
            {"vertragsnummer": "PV-1", "paechter_name": "schulzmuster, Anna", "paechter_nachname": "schulzmuster",
             "paechter_vorname": "Anna"},
            {"vertragsnummer": "PV-3", "paechter_name": "Oberle, Max"},          # Name nur zusammengesetzt
        ]
        self.assertEqual([v["vertragsnummer"] for v in vs.sortieren(vertraege, vs.PAECHTER)],
                         ["PV-2", "PV-3", "PV-10", "PV-1", "PV-9"])
        self.assertEqual([v["vertragsnummer"] for v in vs.sortieren(vertraege, vs.NUMMER)],
                         ["PV-1", "PV-2", "PV-3", "PV-9", "PV-10"])
        self.assertEqual(vs.auswahl_text(vertraege[1], vs.PAECHTER), "Schulzmuster, Anna – PV-9")
        self.assertEqual(vs.auswahl_text(vertraege[1], vs.NUMMER), "PV-9 – Schulzmuster, Anna")
        self.assertEqual(vs.namensteile(vertraege[4]), ("Oberle", "Max"))

        with self.db.get_cursor() as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (vs.KEY_SORTIERUNG,))
            r = cur.fetchone()
            vorher = r["wert"] if r else None
        try:
            self.assertEqual(vs.lese_sortierung(self.db), vorher or vs.PAECHTER)   # Standard: nach Pächter
            with self.assertRaises(ValueError):
                vs.speichere_sortierung(self.db, "XYZ")
            for art in (vs.PAECHTER, vs.NUMMER):
                vs.speichere_sortierung(self.db, art)
                liste = self.repo.list_vertraege()
                self.assertEqual([v["id"] for v in liste], [v["id"] for v in vs.sortieren(liste, art)])
                self.assertEqual(liste[0]["auswahl_text"], vs.auswahl_text(liste[0], art))
        finally:
            with self.db.get_cursor(commit=True) as cur:
                if vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vs.KEY_SORTIERUNG,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;", (vorher, vs.KEY_SORTIERUNG))

    def test_17e_vertrag_loeschen(self):
        """Verträge löschen: nur ohne Pachtflächen (auch beendete), ohne Dokumente und ohne Nachtrag; Grund Pflicht;
        Aufgaben, Historie und Entwurf entfallen mit; Löschprotokoll, auch in der GeoPackage-Sicherung."""
        from pachtkern import vertrag_loeschen as vl
        from pachtkern import vertragstext as vt

        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "20_vertrag_loeschen.sql").read_text(encoding="utf-8")
        self.assertIn(vl.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{vl.KEY_SCHEMA}', '{vl.SCHEMA_STAND}')", sql)
        svc = vl.VertragLoeschenService(self.db)
        svc.ensure_schema(erzwingen=True)
        vt.VertragstextService(self.db).ensure_schema()
        t, partei, ids = None, None, {}
        try:
            t = self._testvertrag_mit_flaeche("VL-1")                     # mit Pachtfläche
            with self.db.get_cursor(commit=True) as cur:
                partei = t["partei"]
                for nr in ("VL-2", "VL-3", "VL-4"):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, aktenzeichen) "
                                "VALUES (%s, %s, '2024-01-01', 'AZ-VL') RETURNING id;", (nr, partei))
                    ids[nr] = cur.fetchone()["id"]
                # VL-3: Nachtrag VL-3N verweist auf VL-3 als Vorgänger
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, version, "
                            "vorgänger_vertrag_id) VALUES ('VL-3N', %s, '2025-01-01', 2, %s) RETURNING id;",
                            (partei, ids["VL-3"]))
                ids["VL-3N"] = cur.fetchone()["id"]
                # VL-2: Aufgabe, Historie, Entwurf des Vertragstexts
                cur.execute("INSERT INTO pacht.aufgabe (titel, vertrag_id, bezug, faellig_am) "
                            "VALUES ('VL Aufgabe', %s, 'FEST', CURRENT_DATE) RETURNING id;", (ids["VL-2"],))
                cur.execute("INSERT INTO pacht.fortfuehrung_historie (vertrag_id, ereignis_typ, alt_flurstuecke_text, "
                            "neu_flurstuecke_text, bearbeiter, bemerkung) VALUES (%s, 'NACHTRAG_FLAECHEN_AENDERUNG', "
                            "'-', '-', 'test', 'VL');", (ids["VL-2"],))
                cur.execute("INSERT INTO pacht.vertragstext_entwurf (vertrag_id, inhalt) VALUES (%s, '{}');",
                            (ids["VL-2"],))
            # VL-4: Dokument (auch eine ältere, nicht aktive Version zählt)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT code FROM pacht.dokument_art ORDER BY code LIMIT 1;")
                art = cur.fetchone()["code"]
                cur.execute("INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, "
                            "ablage, inhalt, groesse_bytes, ist_aktiv) VALUES (%s, %s, 'VL', 'vl.txt', 'text/plain', "
                            "'DB', 'x', 1, FALSE);", (ids["VL-4"], art))

            pruefung = {p["vertragsnummer"]: p for p in svc.pruefen([t["vertrag"], *ids.values()])}
            self.assertEqual(pruefung["VL-1"]["hindernisse"], ["1 aktive(s) Pachtlos(e)"])
            self.assertEqual(pruefung["VL-2"]["hindernisse"], [])
            self.assertEqual(pruefung["VL-2"]["mit"], {"aufgaben": 1, "historie": 1, "vertragstext": 1})
            self.assertIn("1 Aufgabe(n) am Vertrag", svc.mit_text(pruefung["VL-2"]["mit"]))
            self.assertEqual(pruefung["VL-3"]["hindernisse"], ["Vorgänger des Nachtrags VL-3N"])
            self.assertEqual(pruefung["VL-4"]["hindernisse"], ["1 Dokument(e)"])
            self.assertEqual(pruefung["VL-3N"]["hindernisse"], [])

            # beendete Lose sperren ebenfalls
            ps.PachtflaecheStatusService(self.db).ausfuehren([t["flaeche"]], ps.BEENDEN, "Test")
            self.assertEqual(svc.pruefen([t["vertrag"]])[0]["hindernisse"], ["1 beendete(s) Pachtlos(e)"])

            # Grund Pflicht; ein gesperrter Vertrag verhindert die ganze Löschung
            with self.assertRaisesRegex(ValueError, "Grund"):
                svc.loeschen([ids["VL-2"]], " ")
            with self.assertRaisesRegex(ValueError, "VL-4: 1 Dokument"):
                svc.loeschen([ids["VL-2"], ids["VL-4"]], "Test")
            self.assertEqual(len(svc.pruefen([ids["VL-2"]])), 1)          # nichts gelöscht

            with tempfile.TemporaryDirectory() as tmp:
                gpkg = Path(tmp) / "loeschen.gpkg"
                self.assertEqual(svc.loeschen([ids["VL-2"], ids["VL-3N"]], "irrtümlich angelegt", "tester"),
                                 ["VL-2", "VL-3N"])
                with self.db.get_cursor() as cur:
                    cur.execute("SELECT COUNT(*) AS n FROM pacht.vertrag WHERE id = ANY(%s);",
                                ([ids["VL-2"], ids["VL-3N"]],))
                    self.assertEqual(cur.fetchone()["n"], 0)
                    cur.execute("SELECT COUNT(*) AS n FROM pacht.aufgabe WHERE titel = 'VL Aufgabe';")
                    self.assertEqual(cur.fetchone()["n"], 0)
                prot = [z for z in svc.protokoll() if z["vertragsnummer"] in ("VL-2", "VL-3N")]
                self.assertEqual(len(prot), 2)
                z = next(z for z in prot if z["vertragsnummer"] == "VL-2")
                self.assertEqual((z["grund"], z["geloescht_von"], z["paechter"], z["vertrag_id"]),
                                 ("irrtümlich angelegt", "tester", "Protokolltest", ids["VL-2"]))
                self.assertEqual((z["daten"]["aktenzeichen"], z["daten"]["mit_geloescht"]["aufgaben"]), ("AZ-VL", 1))
                # nach dem Löschen des Nachtrags ist auch sein Vorgänger löschbar
                self.assertEqual(svc.pruefen([ids["VL-3"]])[0]["hindernisse"], [])

                # GeoPackage: Löschprotokoll übersteht Wiederherstellen; Zusammenführen ohne Doppelungen
                PachtGeoPackageTransfer(self.db).export_to_gpkg(gpkg)
                vorher = len(svc.protokoll(10000))
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual(len(svc.protokoll(10000)), vorher)
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(len(svc.protokoll(10000)), vorher)
                self.assertEqual(next(z for z in svc.protokoll() if z["vertragsnummer"] == "VL-2")["daten"]["aktenzeichen"],
                                 "AZ-VL")
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT to_regclass('pacht.vertrag_loeschung') IS NOT NULL AS da;")
                if cur.fetchone()["da"]:
                    cur.execute("DELETE FROM pacht.vertrag_loeschung WHERE vertragsnummer LIKE 'VL-%%';")
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel = 'VL Aufgabe';")
                cur.execute("UPDATE pacht.vertrag SET vorgänger_vertrag_id = NULL WHERE vertragsnummer LIKE 'VL-%%';")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'VL-%%' AND id <> %s;",
                            ((t or {}).get("vertrag", 0),))
            self._testvertrag_entfernen(t)

    def test_17g_dokumentpruefung_paechter_prueflisten(self):
        """Dokumentprüfung: Bewerten ohne erneutes Lesen, Vorschlag „anderer Pächter“, Pächter des Vertrags ändern
        (Bestand oder neu), Prüfliste als Aufgabe speichern und laden (Haken, Notiz, Verlauf bleiben; neu bewertet;
        gelöschte Dokumente entfallen), GeoPackage-Sicherung."""
        from pachtkern import dokument_pruefung as dp
        from pachtkern import ordner_import as oi

        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "21_dokumentpruefung.sql").read_text(encoding="utf-8")
        self.assertIn(dp.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{dp.KEY_SCHEMA}', '{dp.SCHEMA_STAND}')", sql)
        au.AufgabenService(self.db).ensure_schema()
        svc = dp.DokumentPruefungService(self.db, None, None)
        svc.ensure_schema(erzwingen=True)
        aufgaben = au.AufgabenService(self.db)
        t, aid = None, None
        try:
            t = self._testvertrag_mit_flaeche("DPL-1")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname) "
                            "VALUES ('DPL-P2', 'Dplanders', 'Paul') RETURNING id;")
                p2 = cur.fetchone()["id"]
            ds = dok.DokumentService(self.db, dok.StammdatenService(self.db))
            with tempfile.TemporaryDirectory() as tmp:
                datei = Path(tmp) / "brief.pdf"
                datei.write_bytes(b"%PDF-1.4 Testbrief")
                doc = ds.add_sonstiges(t["vertrag"], datei, "DPL Brief", date.today())
            [d] = svc.dokumente_liste(dokument_ids=[doc])
            erkannt = {"lesbar": True, "art": oi.SONSTIGES, "paechter_id": p2, "paechter_text": "Dplanders, Paul",
                       "gml_ids": [t["gml"]], "flurstueck_text": "Flst.", "aktion": oi.BLEIBT, "gruende": []}
            b = svc.bewerten(d, erkannt)
            self.assertEqual((b.status, b.vorschlag_paechter_id, b.vorschlag_vertrag_id), (dp.ABWEICHUNG, p2, None))
            self.assertIn("Pächter des Vertrags: Dplanders, Paul", b.vorschlag_text)
            # nicht im Bestand -> Vorschlag „neu anlegen“; Flurstück fremd -> kein Pächtervorschlag
            neu_b = svc.bewerten(d, dict(erkannt, paechter_id=None, paechter_neu={"nachname_oder_firma": "Dplneu"},
                                         partei={"nachname_oder_firma": "Dplneu", "vorname": "Nina"}))
            self.assertEqual((neu_b.vorschlag_paechter_neu, neu_b.vorschlag_paechter_name),
                             ({"nachname_oder_firma": "Dplneu"}, "Dplneu, Nina"))
            self.assertFalse(svc.bewerten(d, dict(erkannt, gml_ids=["DEXXfremd"])).vorschlag_paechter_id)
            self.assertEqual(svc.bewerten(d, {"lesbar": False, "gruende": ["kein PDF"]}).status, dp.NICHT_PRUEFBAR)

            # Prüfliste als Aufgabe speichern und laden
            b.erledigt, b.notiz = True, "angerufen"
            b.vermerken("geprüft", "tester")
            aid = aufgaben.speichern({"titel": "DPL Prüfliste", "bezug": au.OHNE}, bearbeiter="tester")
            self.assertFalse(svc.hat_pruefliste(aid))
            svc.pruefliste_speichern(aid, svc.snapshot([b], {"vertrag_id": t["vertrag"], "vertragsnummer": "DPL-1"}),
                                     "tester")
            self.assertTrue(svc.hat_pruefliste(aid))
            info = svc.pruefliste_laden(aid)
            self.assertEqual((info["titel"], info["gespeichert_von"], info["daten"]["umfang"]["vertragsnummer"]),
                             ("DPL Prüfliste", "tester", "DPL-1"))
            liste = next(x for x in svc.prueflisten() if x["aufgabe_id"] == aid)
            self.assertEqual((liste["anzahl"], liste["offen"]), (1, 0))
            [geladen], weg = svc.aus_snapshot(info["daten"])
            self.assertEqual((geladen.status, geladen.erledigt, geladen.notiz, weg), (dp.ABWEICHUNG, True, "angerufen", []))
            self.assertTrue(geladen.verlauf[0].endswith("tester: geprüft"))
            self.assertEqual([n["text"] for n in aufgaben.notizen(aid)], ["Prüfliste gespeichert: 1 Dokument(e), 0 offen."])
            with self.assertRaisesRegex(ValueError, "neueren Programmversion"):
                svc.aus_snapshot(dict(info["daten"], version=dp.SNAPSHOT_VERSION + 1))

            # Pächter ändern: Bestand, dann neu angelegt; danach bewertet die geladene Liste „stimmt“
            e = svc.paechter_aendern(t["vertrag"], p2, bearbeiter="tester", dokument_id=doc)
            self.assertEqual((e["vertrag"], e["von"], e["nach"], e["neu"]), ("DPL-1", "Protokolltest", "Dplanders, Paul",
                                                                             False))
            self.assertEqual(svc.aus_snapshot(info["daten"])[0][0].status, dp.STIMMT)
            with self.assertRaisesRegex(ValueError, "gehört bereits"):
                svc.paechter_aendern(t["vertrag"], p2)
            with self.assertRaisesRegex(ValueError, "Bitte einen Pächter"):
                svc.paechter_aendern(t["vertrag"], None, {"nachname_oder_firma": " "})
            e = svc.paechter_aendern(t["vertrag"], neuer_paechter={"nachname_oder_firma": "Dplneu", "vorname": "Nina",
                                                                   "ansprechpartner": "Otto"})
            self.assertTrue(e["neu"])
            self.assertRegex(e["partei_nr"], rf"^P-{date.today().year}-\d{{3}}$")
            with self.db.get_cursor() as cur:
                cur.execute("SELECT p.nachname_oder_firma, p.bemerkung FROM pacht.vertrag v "
                            "JOIN pacht.partei p ON p.id = v.paechter_id WHERE v.id = %s;", (t["vertrag"],))
                r = cur.fetchone()
                cur.execute("SELECT metadaten FROM pacht.dokument WHERE id = %s;", (doc,))
                vermerk = cur.fetchone()["metadaten"]["dokumentpruefung"]["paechter_geaendert"]
            self.assertEqual((r["nachname_oder_firma"], r["bemerkung"]),
                             ("Dplneu", "Angelegt aus der Dokumentprüfung – Ansprechpartner: Otto"))
            self.assertEqual(vermerk, {"vertrag": "DPL-1", "von": "Protokolltest", "nach": "Dplanders, Paul"})

            # GeoPackage: Prüfliste übersteht das Wiederherstellen
            with tempfile.TemporaryDirectory() as tmp:
                gpkg = Path(tmp) / "pruefliste.gpkg"
                PachtGeoPackageTransfer(self.db).export_to_gpkg(gpkg)
                with sqlite3.connect(gpkg) as con:
                    self.assertEqual(con.execute("SELECT COUNT(*) FROM aufgabe_pruefliste WHERE aufgabe_id = ?;",
                                                 (aid,)).fetchone()[0], 1)
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=True)
            self.assertEqual(svc.pruefliste_laden(aid)["daten"]["befunde"][0]["notiz"], "angerufen")

            # gelöschtes Dokument entfällt beim Laden
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE id = %s;", (doc,))
            befunde, weg = svc.aus_snapshot(svc.pruefliste_laden(aid)["daten"])
            self.assertEqual((befunde, [x["dokument_id"] for x in weg]), ([], [doc]))
            aufgaben.loeschen(aid)
            self.assertFalse(svc.hat_pruefliste(aid))          # mit der Aufgabe entfällt die Prüfliste
            aid = None
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel = 'DPL Prüfliste';")
                if t:
                    cur.execute("DELETE FROM pacht.dokument WHERE vertrag_id = %s;", (t["vertrag"],))
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (t["vertrag"],))
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr = 'DPL-P2' OR nachname_oder_firma = 'Dplneu';")
            self._testvertrag_entfernen(t)

    def test_17h_vorgaenge(self):
        """Vorgänge: je Vertrag, Pächter und Flurstück genau einer; fachliche, Bearbeitungs- und technische Einträge
        aus den Triggern mit Akteur, Begründung, Quelle und Geschäftsvorfall; Historie gespiegelt; Löschen schließt
        den Vorgang ab; nur anfügen; verknüpfte Vorgänge; Altbestand übernommen."""
        from pachtkern import vorgang as vg

        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "22_vorgang.sql").read_text(encoding="utf-8")
        self.assertIn(vg.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{vg.KEY_SCHEMA}', '{vg.SCHEMA_STAND}')", sql)
        svc = vg.VorgangService(self.db)
        svc.ensure_schema(erzwingen=True)
        with self.db.get_cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS a FROM pacht.vorgang_aktion;")
            start_aktion = cur.fetchone()["a"]
            cur.execute("SELECT COALESCE(MAX(id), 0) AS v FROM pacht.vorgang;")
            start_vorgang = cur.fetchone()["v"]
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = 'vorgang.altbestand';")
            self.assertIsNotNone(cur.fetchone())                          # Altbestand übernommen
        vorher = os.environ.pop("KOMMUNAL_PACHT_VORGANG", None)          # Erfassung für diesen Test an
        t, p2, gml = None, None, None
        try:
            t = self._testvertrag_mit_flaeche("VGT-1")
            gml = t["gml"].strip()
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Verlängerung lt. Schreiben', true);")
                cur.execute("UPDATE pacht.vertrag SET pachtende = '2030-12-31', aktenzeichen = 'AZ-VGT' WHERE id = %s;",
                            (t["vertrag"],))
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname) "
                            "VALUES ('VGT-P2', 'Vgtneu', 'Nina') RETURNING id;")
                p2 = cur.fetchone()["id"]
                cur.execute("UPDATE pacht.vertrag SET paechter_id = %s WHERE id = %s;", (p2, t["vertrag"]))
            # Historie wird gespiegelt (z. B. Pachtfläche beendet mit Grund)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.fortfuehrung_historie (vertrag_id, pacht_flaeche_id, ereignis_typ, "
                            "alt_flurstuecke_text, neu_flurstuecke_text, bemerkung) "
                            "VALUES (%s, %s, 'PACHTFLAECHE_BEENDET', 'Flst. 1', '–', 'Rückgabe');",
                            (t["vertrag"], t["flaeche"]))

            v = svc.vorgang(vg.VERTRAG, t["vertrag"])
            self.assertRegex(v.vorgangsnummer, r"^VG-V-\d{6}$")
            fach = svc.aktionen(v.id, vg.SICHTEN["fachlich"])
            codes = [a["aktion"] for a in fach]
            for code in ("VERTRAG_ANGELEGT", "PACHTFLAECHE_ANGELEGT", "PAECHTERWECHSEL", "PACHTFLAECHE_BEENDET"):
                self.assertIn(code, codes)
            self.assertNotIn("VERTRAG_GEAENDERT", codes)                    # Bearbeitung erst in der nächsten Sicht
            bearb = [a for a in svc.aktionen(v.id, vg.SICHTEN["bearbeitung"]) if a["aktion"] == "VERTRAG_GEAENDERT"]
            self.assertEqual(len(bearb), 1)
            self.assertIn("Pachtende: – → 31.12.2030", bearb[0]["text"])
            self.assertIn("Aktenzeichen: – → AZ-VGT", bearb[0]["text"])
            self.assertEqual(bearb[0]["grund"], "Verlängerung lt. Schreiben")
            e = bearb[0]
            self.assertEqual((e["akteur"], e["quelle"]), (anmeldename(), "Kommunale Pachtverwaltung"))
            beendet = next(a for a in fach if a["aktion"] == "PACHTFLAECHE_BEENDET")
            self.assertEqual(beendet["grund"], "Rückgabe")
            technisch = svc.aktionen(v.id, vg.SICHTEN["technisch"])
            self.assertTrue(any(a["aktion"] == "DB_UPDATE" and "pachtende" in a["details"]["aenderung"] for a in technisch))
            self.assertEqual(svc.aktionen(v.id, vg.SICHTEN["fachlich"], suche="Rückgabe")[0]["aktion"],
                             "PACHTFLAECHE_BEENDET")
            # Pächterwechsel: ein Geschäftsvorfall in drei Vorgängen
            wechsel = next(a for a in fach if a["aktion"] == "PAECHTERWECHSEL")
            fall = svc.geschaeftsvorfall(wechsel["geschaeftsvorfall"])
            self.assertEqual({x["objekt_art"] for x in fall if x["ebene"] == vg.FACHLICH}, {vg.VERTRAG, vg.PAECHTER})
            neu = svc.vorgang(vg.PAECHTER, p2)
            self.assertIn("übernommen von Protokolltest",
                          " ".join(a["text"] for a in svc.aktionen(neu.id, vg.SICHTEN["fachlich"])))
            # Flurstück: verpachtet (am Ende der Transaktion festgestellt)
            f = svc.vorgang(vg.FLURSTUECK, gml)
            verpachtet = [a for a in svc.aktionen(f.id) if a["aktion"] == "FLURSTUECK_VERPACHTET"
                          and a["details"]["vertrag_id"] == t["vertrag"]]
            self.assertEqual(len(verpachtet), 1)
            self.assertIn("VGT-1", verpachtet[0]["text"])
            verkn = {(x["objekt_art"], x["schluessel"]) for x in svc.verknuepfte(v)}
            self.assertIn((vg.PAECHTER, str(p2)), verkn)
            self.assertIn((vg.FLURSTUECK, gml), verkn)
            # nur anfügen
            with self.assertRaisesRegex(Exception, "revisionssicher"):
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.vorgang_aktion SET text = 'x' WHERE id = %s;", (e["id"],))
            with self.assertRaisesRegex(Exception, "revisionssicher"):
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.vorgang WHERE id = %s;", (v.id,))
            # Löschen: Vorgang bleibt und wird abgeschlossen; das Flurstück ist nicht mehr verpachtet
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Testende', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (t["vertrag"],))
            v = svc.vorgang(vg.VERTRAG, t["vertrag"])
            self.assertIsNotNone(v.abgeschlossen_am)
            self.assertEqual(v.abschlussgrund, "Vertrag gelöscht: Testende")
            self.assertEqual(svc.aktionen(v.id)[-1]["aktion"], "VERTRAG_GELOESCHT")
            ende = [a for a in svc.aktionen(f.id) if a["aktion"] == "FLURSTUECK_PACHT_BEENDET"
                    and a["details"]["vertrag_id"] == t["vertrag"]]
            self.assertEqual(len(ende), 1)
            self.assertIn("VGT-1", ende[0]["text"])
            # mit abgeschalteter Erfassung entsteht nichts
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("UPDATE pacht.partei SET ort = 'Ohneort' WHERE id = %s;", (p2,))
            self.assertFalse(svc.aktionen(neu.id, vg.SICHTEN["komplett"], suche="Ohneort"))
        finally:
            if vorher is not None:
                os.environ["KOMMUNAL_PACHT_VORGANG"] = vorher
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer = 'VGT-1';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr IN ('VGT-P2', 'VGT-1-P');")
                # Einträge dieses Tests entfernen (Pflegemodus des Eigentümers)
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE id > %s AND vorgang_id IN ("
                            "SELECT id FROM pacht.vorgang WHERE id > %s OR (objekt_art = 'FLURSTUECK' "
                            "AND objekt_schluessel = %s));", (start_aktion, start_vorgang, gml or ""))
                cur.execute("DELETE FROM pacht.vorgang WHERE id > %s AND NOT EXISTS ("
                            "SELECT 1 FROM pacht.vorgang_aktion a WHERE a.vorgang_id = pacht.vorgang.id);",
                            (start_vorgang,))

    def test_17i_vorgaenge_begruendung_quelle(self):
        """Vorgänge, Etappe 2: Begründung und Quelle über db.sitzung bzw. @mit_quelle; Katalog mit Begründungsregel;
        Kopie eines Vertrags und Aufgaben am Vertrag erscheinen im Vorgang."""
        from pachtkern import vorgang as vg
        from qgis_plugin.kommunal_pacht.core.db import mit_quelle

        svc = vg.VorgangService(self.db)
        svc.ensure_schema()
        aufgaben = au.AufgabenService(self.db)
        aufgaben.ensure_schema()
        with self.db.get_cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS a FROM pacht.vorgang_aktion;")
            start_aktion = cur.fetchone()["a"]
            cur.execute("SELECT COALESCE(MAX(id), 0) AS v FROM pacht.vorgang;")
            start_vorgang = cur.fetchone()["v"]
        katalog_vorher = {e["code"]: (e["bezeichnung"], e["begruendung"]) for e in svc.katalog()}
        vorher = os.environ.pop("KOMMUNAL_PACHT_VORGANG", None)
        t, kopie, aid = None, None, None
        try:
            t = self._testvertrag_mit_flaeche("VGQ-1")
            # Begründung und Quelle für alle Änderungen im Block
            with self.db.sitzung(grund="Beschluss GR vom 1.12.", quelle="Testquelle"):
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.vertrag SET status = 'GEKUENDIGT' WHERE id = %s;", (t["vertrag"],))
            v = svc.vorgang(vg.VERTRAG, t["vertrag"])
            status = next(a for a in svc.aktionen(v.id) if a["aktion"] == "VERTRAG_STATUS")
            self.assertEqual((status["grund"], status["quelle"]), ("Beschluss GR vom 1.12.", "Testquelle"))
            self.assertIn("AKTIV → GEKUENDIGT", status["text"])
            # außerhalb des Blocks wieder ohne
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-VGQ' WHERE id = %s;", (t["vertrag"],))
            bearb = [a for a in svc.aktionen(v.id, vg.SICHTEN["bearbeitung"]) if a["aktion"] == "VERTRAG_GEAENDERT"]
            self.assertEqual((bearb[-1]["grund"], bearb[-1]["quelle"]), (None, "Kommunale Pachtverwaltung"))

            class Dienst:  # Quelle per Dekorator
                def __init__(self, db):
                    self.db = db

                @mit_quelle("Dekoriert")
                def aendern(self, vid):
                    with self.db.get_cursor(commit=True) as cur:
                        cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-DEKO' WHERE id = %s;", (vid,))

            Dienst(self.db).aendern(t["vertrag"])
            self.assertEqual(svc.aktionen(v.id, vg.SICHTEN["bearbeitung"])[-1]["quelle"], "Dekoriert")

            # Kopie und Prüfung
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('VGQ-1-K', %s, '2025-01-01') RETURNING id;", (t["partei"],))
                kopie = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag_kopie (vertrag_id, ursprung_id, ursprung_nummer, art, flaechen, "
                            "pruefen) VALUES (%s, %s, 'VGQ-1', 'KOPIE', 'OHNE', TRUE);", (kopie, t["vertrag"]))
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag_kopie SET pruefen = FALSE, geprueft_am = NOW(), geprueft_von = 'pruefer' "
                            "WHERE vertrag_id = %s;", (kopie,))
            vk = svc.vorgang(vg.VERTRAG, kopie)
            texte = {a["aktion"]: a for a in svc.aktionen(vk.id)}
            self.assertIn("aus Vertrag VGQ-1 entstanden", texte["VERTRAG_KOPIERT"]["text"])
            self.assertEqual(texte["KLON_GEPRUEFT"]["akteur"], "pruefer")
            self.assertTrue(any("kopiert nach Vertrag VGQ-1-K" in (a["text"] or "") for a in svc.aktionen(v.id)))

            # Aufgabe am Vertrag: angelegt, erledigt mit Notiz
            aid = aufgaben.speichern({"titel": "VGQ prüfen", "vertrag_id": t["vertrag"], "bezug": au.OHNE},
                                     bearbeiter="tester")
            aufgaben.erledigen(aid, "Ortstermin war ok", bearbeiter="tester")
            auf = [a for a in svc.aktionen(v.id) if a["aktion"].startswith("AUFGABE_")]
            self.assertEqual([a["aktion"] for a in auf], ["AUFGABE_ANGELEGT", "AUFGABE_ERLEDIGT"])
            self.assertEqual((auf[1]["grund"], auf[1]["akteur"]), ("Ortstermin war ok", "tester"))

            # Katalog: Begründungsregel und Bezeichnung
            self.assertEqual(svc.begruendung(["VERTRAG_STATUS"])[0], vg.OPTIONAL)
            self.assertEqual(svc.begruendung(["VERTRAG_STATUS", "VERTRAG_GELOESCHT"])[0], vg.PFLICHT)
            self.assertEqual(svc.begruendung([])[0], vg.KEINE)
            self.assertEqual(svc.katalog_speichern([{"code": "VERTRAG_STATUS", "bezeichnung": "Status geändert",
                                                     "begruendung": vg.PFLICHT}]), 1)
            self.assertEqual(svc.begruendung(["VERTRAG_STATUS"]), (vg.PFLICHT, ["Status geändert"]))
            with self.assertRaisesRegex(ValueError, "Begründungsregel"):
                svc.katalog_speichern([{"code": "VERTRAG_STATUS", "bezeichnung": "x", "begruendung": "IMMER"}])
        finally:
            if vorher is not None:
                os.environ["KOMMUNAL_PACHT_VORGANG"] = vorher
            svc.katalog_speichern([{"code": c, "bezeichnung": b, "begruendung": r}
                                   for c, (b, r) in katalog_vorher.items()])
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel = 'VGQ prüfen';")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer IN ('VGQ-1-K');")
            self._testvertrag_entfernen(t)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE id > %s AND vorgang_id IN ("
                            "SELECT id FROM pacht.vorgang WHERE id > %s OR (objekt_art = 'FLURSTUECK' "
                            "AND objekt_schluessel = %s));", (start_aktion, start_vorgang, (t or {}).get("gml", "").strip()))
                cur.execute("DELETE FROM pacht.vorgang WHERE id > %s AND NOT EXISTS ("
                            "SELECT 1 FROM pacht.vorgang_aktion a WHERE a.vorgang_id = pacht.vorgang.id);",
                            (start_vorgang,))

    def test_17i2_begruendungspflicht_datenbank_issue_463(self):
        """Begründungspflicht in der Datenbank: Aktionen aus dem Plugin ohne vorgeschriebenen Grund lehnt sie ab
        (BegruendungFehlt, nichts gespeichert); Geometrie ist ausgenommen; Zusammenführen nur mit Grund."""
        from pachtkern import vorgang as vg
        from pachtkern import zusammenfuehrung as zf
        from pachtkern.db import BegruendungFehlt

        svc = vg.VorgangService(self.db)
        svc.ensure_schema()
        with self.db.get_cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS a FROM pacht.vorgang_aktion;")
            start_aktion = cur.fetchone()["a"]
            cur.execute("SELECT COALESCE(MAX(id), 0) AS v FROM pacht.vorgang;")
            start_vorgang = cur.fetchone()["v"]
        vorher = os.environ.pop("KOMMUNAL_PACHT_VORGANG", None)
        t, quelle = None, None
        try:
            t = self._testvertrag_mit_flaeche("BGP-1")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('BGP-2', %s, '2024-01-01') RETURNING id;", (t["partei"],))
                quelle = cur.fetchone()["id"]
            # Vertrag löschen ohne Grund: abgelehnt, der Vertrag bleibt
            with self.assertRaises(BegruendungFehlt) as fehler:
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (quelle,))
            self.assertEqual(fehler.exception.aktion, "VERTRAG_GELOESCHT")
            self.assertIsInstance(fehler.exception, ValueError)
            self.assertIn("Begründung vorgeschrieben", str(fehler.exception))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT count(*)::int AS n FROM pacht.vertrag WHERE id = %s;", (quelle,))
                self.assertEqual(cur.fetchone()["n"], 1)
            # Geometrie (Zuschnitt) ohne eigenen Grund bleibt möglich
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.pacht_flaeche SET geom = ST_Multi(ST_Buffer(geom, -0.5)) WHERE id = %s;",
                            (t["flaeche"],))
            # Zusammenführen löscht den Quellvertrag: nur mit Grund (der Dialog fragt danach)
            with self.assertRaises(BegruendungFehlt):
                zf.ZusammenfuehrungService(self.db).fuehre_zusammen(t["vertrag"], [quelle], None)
            with self.db.sitzung(grund="Verträge vereinheitlicht"):
                zf.ZusammenfuehrungService(self.db).fuehre_zusammen(t["vertrag"], [quelle], None)
            v = svc.vorgang(vg.VERTRAG, quelle)
            self.assertEqual(v.abschlussgrund, "Vertrag gelöscht: Verträge vereinheitlicht")
            quelle = None
            # mit Grund gelöscht
            with self.db.sitzung(grund="Test #463"), self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.pacht_flaeche WHERE vertrag_id = %s;", (t["vertrag"],))
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (t["vertrag"],))
            self.assertEqual(svc.vorgang(vg.VERTRAG, t["vertrag"]).abschlussgrund, "Vertrag gelöscht: Test #463")
        finally:
            if vorher is not None:
                os.environ["KOMMUNAL_PACHT_VORGANG"] = vorher
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer IN ('BGP-1', 'BGP-2');")
            self._testvertrag_entfernen(t)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE id > %s AND vorgang_id IN ("
                            "SELECT id FROM pacht.vorgang WHERE id > %s OR (objekt_art = 'FLURSTUECK' "
                            "AND objekt_schluessel = %s));", (start_aktion, start_vorgang, (t or {}).get("gml", "").strip()))
                cur.execute("DELETE FROM pacht.vorgang WHERE id > %s AND NOT EXISTS ("
                            "SELECT 1 FROM pacht.vorgang_aktion a WHERE a.vorgang_id = pacht.vorgang.id);",
                            (start_vorgang,))

    def test_17j_vorgaenge_integritaet_journal(self):
        """Vorgänge, Etappe 3: Prüfsummen-Kette (versiegeln, prüfen, Manipulation und Lücke erkennen), Journal über
        alle Vorgänge mit Filtern, Auswertungen der Statistik-Gruppe „Vorgänge“."""
        from datetime import date

        from pachtkern import statistik as st
        from pachtkern import vorgang as vg

        svc = vg.VorgangService(self.db)
        svc.ensure_schema()
        svc.versiegeln()
        self.assertTrue(svc.integritaet()["ok"])
        with self.db.get_cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS a FROM pacht.vorgang_aktion;")
            start_aktion = cur.fetchone()["a"]
            cur.execute("SELECT COALESCE(MAX(id), 0) AS v FROM pacht.vorgang;")
            start_vorgang = cur.fetchone()["v"]
        vorher = os.environ.pop("KOMMUNAL_PACHT_VORGANG", None)
        t = None
        try:
            t = self._testvertrag_mit_flaeche("VGJ-1")
            with self.db.sitzung(grund="Journaltest", quelle="Journal-Test"):
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-VGJ' WHERE id = %s;", (t["vertrag"],))
            e = svc.integritaet()                                         # versiegelt die neuen Einträge
            self.assertTrue(e["ok"])
            self.assertEqual(e["offen"], 0)
            self.assertRegex(e["letzte"], r"^[0-9a-f]{64}$")
            # Journal: Filter nach Quelle, Objekt, Sicht, Text
            heute = date.today()
            j = svc.journal(heute, heute, vg.VERTRAG, vg.SICHTEN["bearbeitung"], quelle="Journal-Test")
            self.assertEqual([(z["aktion"], z["bezeichnung"], z["grund"]) for z in j],
                             [("VERTRAG_GEAENDERT", "VGJ-1", "Journaltest")])
            self.assertIsNotNone(j[0]["kette"])
            self.assertEqual(svc.journal(heute, heute, vg.PAECHTER, vg.SICHTEN["bearbeitung"], quelle="Journal-Test"), [])
            self.assertTrue(svc.journal(heute, heute, None, vg.SICHTEN["komplett"], suche="VGJ-1"))
            self.assertEqual(svc.journal(heute, heute, aktion="VERTRAG_GEAENDERT", quelle="Journal-Test",
                                         ebenen=vg.SICHTEN["fachlich"]), [])
            werte = svc.filterwerte()
            self.assertIn("Journal-Test", werte["quellen"])
            self.assertIn("VERTRAG_STATUS", [c for c, _t in werte["aktionen"]])
            # Manipulation (Pflegemodus) fällt auf; wieder hergestellt ist die Kette in Ordnung
            ziel = j[0]
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("UPDATE pacht.vorgang_aktion SET grund = 'nachträglich geändert' WHERE id = %s;", (ziel["id"],))
            befunde = svc.integritaet()["befunde"]
            self.assertEqual([(b["aktion_id"], "Prüfsumme" in b["befund"]) for b in befunde], [(ziel["id"], True)])
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("UPDATE pacht.vorgang_aktion SET grund = 'Journaltest' WHERE id = %s;", (ziel["id"],))
            self.assertTrue(svc.integritaet()["ok"])
            # Auswertungen der Gruppe „Vorgänge“ laufen
            stat = st.StatistikService(self.db)
            codes = [a.code for a in st.AUSWERTUNGEN if a.gruppe == st.G_VORGAENGE]
            self.assertEqual(len(codes), 6)
            quellen = {z["quelle"]: z for z in stat.ausfuehren("vorgaenge_quellen").zeilen}
            self.assertIn("Journal-Test", quellen)
            for code in codes:
                stat.ausfuehren(code)
        finally:
            if vorher is not None:
                os.environ["KOMMUNAL_PACHT_VORGANG"] = vorher
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
            self._testvertrag_entfernen(t)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE id > %s AND vorgang_id IN ("
                            "SELECT id FROM pacht.vorgang WHERE id > %s OR (objekt_art = 'FLURSTUECK' "
                            "AND objekt_schluessel = %s));", (start_aktion, start_vorgang, (t or {}).get("gml", "").strip()))
                cur.execute("DELETE FROM pacht.vorgang WHERE id > %s AND NOT EXISTS ("
                            "SELECT 1 FROM pacht.vorgang_aktion a WHERE a.vorgang_id = pacht.vorgang.id);",
                            (start_vorgang,))
            self.assertTrue(svc.integritaet()["ok"])                      # Ende der Kette entfernt: weiter in Ordnung

    def test_17k_paechter_paket(self):
        """Pächter-Paket: Inhalt (Verträge, Lose mit Geometrie, Flurstücke ohne Eigentümer, Dokumente nur mit
        Freigabe bzw. immer mitgegebene Arten), Verschlüsselung (falsches Passwort scheitert), Passwortregeln,
        Vermerk im Vorgang des Pächters."""
        import base64
        import json as _json
        import re
        import struct
        import zlib

        from pachtkern import paechter_paket as pp
        from pachtkern import paket_krypto as pk

        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "23_paechter_paket.sql").read_text(encoding="utf-8")
        self.assertIn(pp.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{pp.KEY_SCHEMA}', '{pp.SCHEMA_STAND}')", sql)
        ds = dok.DokumentService(self.db, dok.StammdatenService(self.db))
        svc = pp.PaechterPaketService(self.db, ds)
        svc.ensure_schema(erzwingen=True)
        t = None
        try:
            t = self._testvertrag_mit_flaeche("PPK-1")
            with tempfile.TemporaryDirectory() as tmp:
                for name in ("frei", "intern"):
                    (Path(tmp) / f"{name}.pdf").write_bytes(b"%PDF-1.4 " + name.encode())
                frei = ds.add_sonstiges(t["vertrag"], Path(tmp) / "frei.pdf", "PPK freigegeben", date.today())
                ds.add_sonstiges(t["vertrag"], Path(tmp) / "intern.pdf", "PPK intern", date.today())
            svc.freigeben(frei)
            self.assertTrue(svc.freigegeben(frei))
            kopf, inhalte = svc.daten(t["partei"])
            self.assertEqual([v["nr"] for v in kopf["vertraege"]], ["PPK-1"])
            self.assertEqual(len(kopf["lose"]), 1)
            self.assertEqual(kopf["lose"][0]["geom"]["type"], "MultiPolygon")
            self.assertTrue(kopf["flurstuecke"])
            self.assertNotIn("eigentuemer", _json.dumps(kopf).lower())
            self.assertEqual([d["titel"] for d in kopf["dokumente"]], ["PPK freigegeben"])
            self.assertEqual(inhalte, [b"%PDF-1.4 frei"])
            # Verschlüsseln und Entschlüsseln wie im Browser
            text = svc.html(kopf, inhalte, "Paket-Passwort-1", iterationen=2000)
            huelle = _json.loads(re.search(r'<script id="huelle" type="application/json">(.*?)</script>', text, re.S).group(1))
            geheim = base64.b64decode(re.search(r'<script id="daten" type="text/plain">(.*?)</script>', text, re.S).group(1))
            roh = zlib.decompress(pk.entschluesseln(huelle, geheim, "Paket-Passwort-1"))
            n = struct.unpack(">I", roh[3:7])[0]
            self.assertEqual((roh[:3], _json.loads(roh[7:7 + n])["paechter"]["name"]), (b"PP1", "Protokolltest"))
            self.assertEqual(roh[7 + n:], b"%PDF-1.4 frei")
            with self.assertRaisesRegex(ValueError, "Passwort falsch"):
                pk.entschluesseln(huelle, geheim, "falsch-falsch")
            self.assertNotIn("Protokolltest", text)  # weder Hülle noch Titel im Klartext (Core #13)
            self.assertIn("leaflet", text.lower())
            with self.assertRaisesRegex(ValueError, "mindestens 14"):
                svc.html(kopf, inhalte, "kurz")
            self.assertIsNone(pp.passwort_pruefen(pp.passwort_erzeugen()))
            # Erzeugen: Datei und Vermerk im Vorgang des Pächters
            with tempfile.TemporaryDirectory() as tmp:
                e = svc.erzeugen(t["partei"], "Paket-Passwort-1", tmp, "tester")
                self.assertRegex(e["pfad"].name, r"^Pachtdaten_[A-Za-z0-9_-]+_\d{4}-\d{2}-\d{2}\.html$")
                self.assertNotIn("Protokolltest", e["pfad"].name)  # kein Name im Dateinamen (Core #13)
                self.assertEqual((e["vertraege"], e["lose"], e["dokumente"]), (1, 1, 1))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT a.text, a.akteur, a.quelle FROM pacht.vorgang_aktion a JOIN pacht.vorgang g "
                            "ON g.id = a.vorgang_id WHERE g.objekt_art = 'PAECHTER' AND g.objekt_schluessel = %s "
                            "AND a.aktion = 'PAECHTER_AUSKUNFT';", (str(t["partei"]),))
                vermerk = cur.fetchone()
            self.assertEqual((vermerk["akteur"], vermerk["quelle"]), ("tester", "Pächter-Paket"))
            self.assertIn("1 Vertrag", vermerk["text"])
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                if t:
                    cur.execute("DELETE FROM pacht.vorgang_aktion WHERE vorgang_id IN (SELECT id FROM pacht.vorgang "
                                "WHERE objekt_art = 'PAECHTER' AND objekt_schluessel = %s);", (str(t["partei"]),))
                    cur.execute("DELETE FROM pacht.vorgang WHERE objekt_art = 'PAECHTER' AND objekt_schluessel = %s;",
                                (str(t["partei"]),))
                    cur.execute("DELETE FROM pacht.dokument WHERE vertrag_id = %s;", (t["vertrag"],))
            self._testvertrag_entfernen(t)

    def test_17l_paechter_doubletten_issue_254(self):
        """Pächter-Doubletten: Suchlauf (Name ohne Rechtsform/Anrede, Umlaute, Reihenfolge; Betriebsnummer), „keine
        Doublette“, Vereinigung (Verträge, Bewirtschafter, Aufgabenlisten; Quellen gelöscht bzw. deaktiviert;
        Angaben übernommen; Begründungspflicht; Vorgänge)."""
        from pachtkern import paechter_doubletten as pdb
        from pachtkern import vorgang as vg

        sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "24_paechter_doubletten.sql").read_text(encoding="utf-8")
        self.assertIn(pdb.SCHEMA_DDL.strip(), sql)
        self.assertIn(f"('{pdb.KEY_SCHEMA}', '{pdb.SCHEMA_STAND}')", sql)
        vg.VorgangService(self.db).ensure_schema()
        svc = pdb.PaechterDoublettenService(self.db)
        svc.ensure_schema(erzwingen=True)
        aufgaben = au.AufgabenService(self.db)
        vorher = os.environ.pop("KOMMUNAL_PACHT_VORGANG", None)
        ids = {}
        try:
            with self.db.get_cursor(commit=True) as cur:
                for key, nr, name, vor, extra in (
                        ("firma1", "DBL-1", "Dbltest Agrar GmbH", None, {"plz": "12345", "ort": "Musterstadt"}),
                        ("firma2", "DBL-2", "Firma Dbltest Agrar", None, {"iban": "DE02 1203 0000 0000 2020 51"}),
                        ("person1", "DBL-3", "Dbltestmüller", "Hans", {}),
                        ("person2", "DBL-4", "Hans Dbltestmueller", None, {}),
                        ("betrieb1", "DBL-5", "Dbltestbetrieb Eins", "Ida", {"betriebsnummer_lw": "09 999 9999"}),
                        ("betrieb2", "DBL-6", "Ganz Anders", "Otto", {"betriebsnummer_lw": "099999999"}),
                        ("fremd", "DBL-7", "Dbltestfremd", "Zora", {})):
                    spalten = ["partei_nr", "nachname_oder_firma", "vorname"] + list(extra)
                    cur.execute(f"INSERT INTO pacht.partei ({', '.join(spalten)}) VALUES "
                                f"({', '.join(['%s'] * len(spalten))}) RETURNING id;", [nr, name, vor] + list(extra.values()))
                    ids[key] = cur.fetchone()["id"]
                for nr, p in (("DBL-V1", "firma1"), ("DBL-V2", "firma2"), ("DBL-V3", "firma2")):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01');", (nr, ids[p]))
            # Suchlauf
            treffer = {(k.a["id"], k.b["id"]): k for k in svc.suchen(0.75)}
            paar = lambda a, b: tuple(sorted((ids[a], ids[b])))  # noqa: E731
            self.assertIn(paar("firma1", "firma2"), treffer)                      # Rechtsform/Anrede egal
            self.assertIn("gleicher Name", treffer[paar("firma1", "firma2")].gruende)
            self.assertIn(paar("person1", "person2"), treffer)                    # Umlaut, Reihenfolge
            b = treffer[paar("betrieb1", "betrieb2")]                             # ganz anderer Name
            self.assertEqual((b.aehnlichkeit, b.gruende[0], b.sicher), (1.0, "gleiche Betriebsnummer", True))
            self.assertLessEqual(treffer[paar("firma1", "firma2")].aehnlichkeit, 0.92)  # nur Name: nicht „sicher“
            self.assertFalse(any(ids["fremd"] in p for p in treffer))
            # keine Doublette
            svc.keine_doublette(ids["person1"], ids["person2"], "tester")
            self.assertNotIn(paar("person1", "person2"), {(k.a["id"], k.b["id"]) for k in svc.suchen(0.75)})
            # Vorschau und Vereinigung (firma2 -> firma1): Begründung Pflicht
            v = svc.vorschau(ids["firma1"], [ids["firma2"]])
            self.assertEqual(sorted(x["vertragsnummer"] for x in v["vertraege"]), ["DBL-V2", "DBL-V3"])
            self.assertEqual(svc.vorschlag_ziel(svc.parteien([ids["firma1"], ids["firma2"]])), ids["firma2"])
            with self.db.get_cursor(commit=True) as cur:  # eigene Test-Pachtfläche (weit außerhalb), nie echte Lose
                cur.execute("INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, bewirtschafter_partei_id, geom) "
                            "SELECT id, 'DBL Los', %s, ST_Multi(ST_GeomFromText("
                            "'POLYGON((100 100,110 100,110 110,100 110,100 100))', 25832)) "
                            "FROM pacht.vertrag WHERE vertragsnummer = 'DBL-V3' RETURNING id;", (ids["firma2"],))
                lo = cur.fetchone()
            aid = aufgaben.speichern({"titel": "DBL Liste", "bezug": au.OHNE}, bearbeiter="tester")
            aufgaben.objekte_hinzufuegen(aid, au.PAECHTER, [ids["firma1"], ids["firma2"], ids["betrieb2"]])
            with self.assertRaisesRegex(ValueError, "Begründung"):
                svc.vereinigen(ids["firma1"], [ids["firma2"]], grund="")
            werte = svc.werte_vorschlag(svc.parteien([ids["firma1"]])[0], svc.parteien([ids["firma2"]]))
            self.assertEqual((werte["iban"], werte["plz"]), ("DE02 1203 0000 0000 2020 51", "12345"))  # Lücken gefüllt
            e = svc.vereinigen(ids["firma1"], [ids["firma2"]], werte, pdb.LOESCHEN, "doppelt erfasst", "tester")
            self.assertEqual((sorted(e["vertraege"]), e["bewirtschafter"]), (["DBL-V2", "DBL-V3"], 1))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT vertragsnummer, paechter_id FROM pacht.vertrag WHERE vertragsnummer LIKE 'DBL-V%%';")
                self.assertEqual({r["paechter_id"] for r in cur.fetchall()}, {ids["firma1"]})
                cur.execute("SELECT COUNT(*) AS n FROM pacht.partei WHERE id = %s;", (ids["firma2"],))
                self.assertEqual(cur.fetchone()["n"], 0)
                cur.execute("SELECT iban FROM pacht.partei WHERE id = %s;", (ids["firma1"],))
                self.assertEqual(cur.fetchone()["iban"], "DE02 1203 0000 0000 2020 51")
                cur.execute("SELECT bewirtschafter_partei_id FROM pacht.pacht_flaeche WHERE id = %s;", (lo["id"],))
                self.assertEqual(cur.fetchone()["bewirtschafter_partei_id"], ids["firma1"])
                cur.execute("SELECT partei_id FROM pacht.aufgabe_objekt WHERE aufgabe_id = %s ORDER BY partei_id;", (aid,))
                self.assertEqual([r["partei_id"] for r in cur.fetchall()], sorted([ids["firma1"], ids["betrieb2"]]))
            vs = vg.VorgangService(self.db)
            quelle = vs.vorgang(vg.PAECHTER, ids["firma2"])
            self.assertIn("vereinigt mit Dbltest Agrar GmbH", quelle.abschlussgrund)
            q_akt = [a for a in vs.aktionen(quelle.id) if a["aktion"] == "PAECHTER_VEREINIGT"]
            self.assertEqual((len(q_akt), q_akt[0]["grund"], q_akt[0]["quelle"]), (1, "doppelt erfasst", "Pächter vereinigen"))
            ziel = vs.aktionen(vs.vorgang(vg.PAECHTER, ids["firma1"]).id)
            self.assertTrue(any(a["aktion"] == "PAECHTER_VEREINIGT" and "DBL-V2" in a["text"] for a in ziel))
            # Deaktivieren statt Löschen
            svc.vereinigen(ids["betrieb1"], [ids["betrieb2"]], {}, pdb.DEAKTIVIEREN, "gleiche Betriebsnummer", "tester")
            self.assertFalse(svc.parteien([ids["betrieb2"]])[0]["aktiv"])
            with self.assertRaisesRegex(ValueError, "mindestens einen"):
                svc.vereinigen(ids["betrieb1"], [ids["betrieb1"]], grund="x")
        finally:
            if vorher is not None:
                os.environ["KOMMUNAL_PACHT_VORGANG"] = vorher
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel = 'DBL Liste';")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'DBL-V%%';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr LIKE 'DBL-%%';")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE vorgang_id IN (SELECT id FROM pacht.vorgang WHERE "
                            "(objekt_art = 'PAECHTER' AND objekt_schluessel = ANY(%s)) OR (objekt_art = 'VERTRAG' AND "
                            "bezeichnung LIKE 'DBL-V%%'));", ([str(i) for i in ids.values()],))
                cur.execute("DELETE FROM pacht.vorgang WHERE (objekt_art = 'PAECHTER' AND objekt_schluessel = ANY(%s)) "
                            "OR (objekt_art = 'VERTRAG' AND bezeichnung LIKE 'DBL-V%%');", ([str(i) for i in ids.values()],))

    def test_17n_parallelbetrieb_web_anwendung_issue_273(self):
        """Parallelbetrieb mit der Web-Anwendung: erkannt an pacht_migration.angewendet; passt der Schema-Stand nicht
        oder steht plugin.modus = nur_lesen, schaltet das Plugin auf nur lesen – durchgesetzt in der Datenbank."""
        import psycopg2

        from qgis_plugin.kommunal_pacht.core import parallelbetrieb as pb
        from pachtkern import vorgang as vg
        from qgis_plugin.kommunal_pacht.core.db import ist_rechtefehler

        dienste = [("Dokumente und Stammdaten", dok.StammdatenService(self.db).schema_aktuell),
                   ("Vorgänge", vg.VorgangService(self.db).schema_aktuell)]
        self.assertFalse(pb.pruefen(self.db, dienste).parallel, "ohne Web-Anwendung wie bisher")
        with self.db.get_cursor(commit=True) as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_SCHEMA,))
            marke = cur.fetchone()["wert"]
            cur.execute("CREATE SCHEMA pacht_migration; CREATE TABLE pacht_migration.angewendet (nummer int PRIMARY KEY);")
        try:
            z = pb.pruefen(self.db, dienste)
            self.assertEqual((z.parallel, z.nur_lesen, z.abweichend), (True, False, []))
            self.assertIn("Parallelbetrieb", z.meldung())
            # Stand passt nicht zu dieser Plugin-Version → nur lesen, mit Nennung des Bereichs
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.einstellung SET wert = 'andere-fassung' WHERE schluessel = %s;", (dok.KEY_SCHEMA,))
            z = pb.pruefen(self.db, dienste)
            self.assertEqual((z.nur_lesen, z.abweichend, z.ausdruecklich), (True, ["Dokumente und Stammdaten"], False))
            self.assertIn("Dokumente und Stammdaten", z.meldung())
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;", (marke, dok.KEY_SCHEMA))
                cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s) "
                            "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;", (pb.KEY_MODUS, pb.NUR_LESEN))
            z = pb.pruefen(self.db, dienste)
            self.assertEqual((z.nur_lesen, z.ausdruecklich, z.kurztext()), (True, True, "nur lesen"))
            # Schreibschutz in der Datenbank: Daten und Schema bleiben unverändert, lesen geht
            lesend = DatabaseManager(self.db.config)
            lesend.nur_lesen = True
            with self.assertRaises(psycopg2.Error) as fehler:
                with lesend.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.vertrag SET status = status WHERE false;")
            self.assertTrue(ist_rechtefehler(fehler.exception))
            with self.assertRaises(DatenbankUpdateErforderlich):
                dok.StammdatenService(lesend).ensure_schema(erzwingen=True)
            with lesend.get_cursor() as cur:
                cur.execute("SELECT count(*) AS n FROM pacht.vertrag;")
                self.assertGreaterEqual(cur.fetchone()["n"], 0)
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DROP SCHEMA IF EXISTS pacht_migration CASCADE;")
                cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (pb.KEY_MODUS,))
                cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;", (marke, dok.KEY_SCHEMA))

    def test_17m_paechter_loeschen_deaktivieren_issue_259(self):
        """Pächter ohne Vertrag deaktivieren, reaktivieren und löschen: Sperre bei Vertrag, Bewirtschafter geleert,
        Aufgabenlisten mit Notiz, Begründungspflicht, Vorgang bleibt mit Momentaufnahme und Grund."""
        from pachtkern import paechter_entfernen as pe
        from pachtkern import vorgang as vg

        vg.VorgangService(self.db).ensure_schema()
        svc = pe.PaechterEntfernenService(self.db)
        aufgaben = au.AufgabenService(self.db)
        vorher = os.environ.pop("KOMMUNAL_PACHT_VORGANG", None)
        with self.db.get_cursor() as cur:
            cur.execute("SELECT begruendung FROM pacht.vorgang_aktionsart WHERE code = 'PAECHTER_GELOESCHT';")
            stufe = cur.fetchone()["begruendung"]
        ids = {}
        try:
            with self.db.get_cursor(commit=True) as cur:
                for key, nr, name in (("mit", "ENTF-1", "Entfmitvertrag"), ("bew", "ENTF-2", "Entfbewirtschafter"),
                                      ("leer", "ENTF-3", "Entfohnealles")):
                    cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname, ort) "
                                "VALUES (%s, %s, 'Eva', 'Musterstadt') RETURNING id;", (nr, name))
                    ids[key] = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, status) "
                            "VALUES ('ENTF-V1', %s, '2020-01-01', 'ABGELAUFEN') RETURNING id;", (ids["mit"],))
                vid = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, bewirtschafter_partei_id, "
                            "geom) VALUES (%s, 'ENTF Los', %s, ST_Multi(ST_GeomFromText("
                            "'POLYGON((100 100,110 100,110 110,100 110,100 100))', 25832))) RETURNING id;",
                            (vid, ids["bew"]))
                los = cur.fetchone()["id"]
            aid = aufgaben.speichern({"titel": "ENTF Liste", "bezug": au.OHNE}, bearbeiter="tester")
            aufgaben.objekte_hinzufuegen(aid, au.PAECHTER, [ids["bew"], ids["mit"]])

            b = svc.bezuege(list(ids.values()))
            self.assertEqual(b[ids["mit"]]["vertraege"], ["ENTF-V1"])            # auch ein abgelaufener Vertrag zählt
            self.assertEqual(b[ids["bew"]]["bewirtschafter"], ["ENTF-V1 – ENTF Los"])
            self.assertEqual(b[ids["bew"]]["aufgaben"], ["ENTF Liste"])
            self.assertEqual(list(svc.mit_vertrag(list(ids.values()))), [ids["mit"]])
            with self.assertRaisesRegex(ValueError, "ENTF-V1"):
                svc.deaktivieren([ids["mit"], ids["leer"]], "x")
            with self.assertRaisesRegex(ValueError, "ENTF-V1"):
                svc.loeschen([ids["mit"]], "x")

            # Deaktivieren und Reaktivieren
            self.assertEqual(svc.deaktivieren([ids["leer"]], "ruht", "tester"), 1)
            self.assertNotIn(ids["leer"], [p["id"] for p in self.repo.list_parteien()])
            alle = {p["id"]: p for p in self.repo.list_parteien(nur_aktive=False)}
            self.assertEqual((alle[ids["leer"]]["aktiv"], alle[ids["mit"]]["vertraege_anzahl"]), (False, 1))
            self.assertEqual(svc.reaktivieren([ids["leer"]], "", "tester"), 1)
            self.assertIn(ids["leer"], [p["id"] for p in self.repo.list_parteien()])

            # Löschen: Begründungspflicht laut Katalog
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' WHERE code = 'PAECHTER_GELOESCHT';")
            with self.assertRaisesRegex(ValueError, "Begründung"):
                svc.loeschen([ids["bew"]], "")
            e = svc.loeschen([ids["bew"], ids["leer"]], "nicht mehr benötigt", "tester")
            self.assertEqual((sorted(e["namen"]), e["bewirtschafter"], e["aufgaben"]),
                             (["Entfbewirtschafter, Eva", "Entfohnealles, Eva"], 1, 1))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM pacht.partei WHERE id = ANY(%s);", ([ids["bew"], ids["leer"]],))
                self.assertEqual(cur.fetchone()["n"], 0)
                cur.execute("SELECT bewirtschafter_partei_id FROM pacht.pacht_flaeche WHERE id = %s;", (los,))
                self.assertIsNone(cur.fetchone()["bewirtschafter_partei_id"])
                cur.execute("SELECT partei_id FROM pacht.aufgabe_objekt WHERE aufgabe_id = %s;", (aid,))
                self.assertEqual([r["partei_id"] for r in cur.fetchall()], [ids["mit"]])
            notizen = [n["text"] for n in aufgaben.notizen(aid)]
            self.assertTrue(any("Entfbewirtschafter, Eva (ENTF-2) gelöscht" in t and "nicht mehr benötigt" in t
                                for t in notizen), notizen)
            # Vorgang bleibt vollständig: Momentaufnahme, Grund, abgeschlossen, Prüfsummen-Kette intakt
            vs = vg.VorgangService(self.db)
            vorgang = vs.vorgang(vg.PAECHTER, ids["bew"])
            self.assertIsNotNone(vorgang.abgeschlossen_am)
            self.assertEqual(vorgang.abschlussgrund, "Pächter gelöscht: nicht mehr benötigt")
            geloescht = [a for a in vs.aktionen(vorgang.id) if a["aktion"] == "PAECHTER_GELOESCHT"]
            self.assertEqual(len(geloescht), 1)
            self.assertEqual(geloescht[0]["grund"], "nicht mehr benötigt")
            self.assertEqual(geloescht[0]["details"]["zeile"]["partei_nr"], "ENTF-2")
            self.assertEqual(geloescht[0]["details"]["zeile"]["ort"], "Musterstadt")
            leer = vs.aktionen(vs.vorgang(vg.PAECHTER, ids["leer"]).id)
            self.assertEqual([a["aktion"] for a in leer if a["aktion"] == "PAECHTER_AKTIV"], ["PAECHTER_AKTIV"] * 2)
            self.assertTrue(vs.integritaet(versiegeln=False)["ok"])  # nicht versiegeln: Testeinträge werden entfernt
        finally:
            if vorher is not None:
                os.environ["KOMMUNAL_PACHT_VORGANG"] = vorher
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("UPDATE pacht.vorgang_aktionsart SET begruendung = %s WHERE code = 'PAECHTER_GELOESCHT';",
                            (stufe,))
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel = 'ENTF Liste';")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer = 'ENTF-V1';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr LIKE 'ENTF-%%';")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                schluessel = [str(i) for i in ids.values()]
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE vorgang_id IN (SELECT id FROM pacht.vorgang WHERE "
                            "(objekt_art = 'PAECHTER' AND objekt_schluessel = ANY(%s)) OR (objekt_art = 'VERTRAG' AND "
                            "bezeichnung = 'ENTF-V1') OR (objekt_art = 'AUFGABE' AND bezeichnung = 'ENTF Liste'));",
                            (schluessel,))
                cur.execute("DELETE FROM pacht.vorgang WHERE (objekt_art = 'PAECHTER' AND objekt_schluessel = ANY(%s)) "
                            "OR (objekt_art = 'VERTRAG' AND bezeichnung = 'ENTF-V1') "
                            "OR (objekt_art = 'AUFGABE' AND bezeichnung = 'ENTF Liste');", (schluessel,))

    def test_18_aufgaben_issue_84_177(self):
        """Aufgaben (früher Erinnerungen): Übernahme, Vorlauf, relative Fälligkeit, Wiederholung, Wiedervorlage,
        Status, frei/ohne Termin, Checkliste, Notizen, Verwerfen, Zusammenführen, GeoPackage."""
        from datetime import timedelta

        svc = au.AufgabenService(self.db)
        heute = date.today()
        t = t2 = None
        erinnerung = None

        def eigene(stichtag=None):
            return sorted(a["titel"] for a in svc.list_faellig(stichtag) if a["vertrag_id"] == t["vertrag"])

        try:
            t = self._testvertrag_mit_flaeche("AUFG-177")
            vid = t["vertrag"]
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET pachtende = '2030-09-30', kuendigungsfrist_monate = 6 "
                            "WHERE id = %s;", (vid,))
                # Übernahme einer Erinnerung (Issue #84): einmalig, auch beim erneuten Einspielen der DDL
                cur.execute("INSERT INTO pacht.erinnerung (vertrag_id, betreff, faellig_am, zustaendig) "
                            "VALUES (%s, 'Aus Erinnerung', '2031-01-15', 'Altamt') RETURNING id;", (vid,))
                erinnerung = cur.fetchone()["id"]
            svc.ensure_schema(erzwingen=True)
            svc.ensure_schema(erzwingen=True)
            uebernommen = [a for a in svc.list_fuer_vertrag(vid) if a["erinnerung_id"] == erinnerung]
            self.assertEqual([(a["titel"], a["faellig"], a["zustaendig"], a["status"]) for a in uebernommen],
                             [("Aus Erinnerung", date(2031, 1, 15), "Altamt", au.OFFEN)])

            # Vorlauf: 10 Tage bis Fälligkeit -> mit 14 Tagen Vorlauf fällig, mit 7 noch nicht
            a = svc.speichern({"vertrag_id": vid, "titel": "Pachtzins prüfen", "faellig_am": heute + timedelta(days=10),
                               "vorlauf_tage": 14, "wiederholung": au.MONATLICH, "zustaendig": "Liegenschaften",
                               "kategorie": "Pachtzins", "prioritaet": au.HOCH})
            svc.speichern({"vertrag_id": vid, "titel": "Noch nicht", "faellig_am": heute + timedelta(days=10),
                           "vorlauf_tage": 7})
            svc.speichern({"vertrag_id": vid, "titel": "Überfällig", "faellig_am": heute - timedelta(days=3),
                           "vorlauf_tage": 0})
            # zurückgestellt: erst am Fälligkeitstag, nicht schon mit Vorlauf
            svc.speichern({"vertrag_id": vid, "titel": "Zurückgestellt", "faellig_am": heute + timedelta(days=2),
                           "vorlauf_tage": 30, "status": au.ZURUECKGESTELLT})
            self.assertEqual(eigene(), ["Pachtzins prüfen", "Überfällig"])
            self.assertIn("Zurückgestellt", eigene(heute + timedelta(days=2)))
            faellig = [x for x in svc.list_faellig() if x["vertrag_id"] == vid]
            self.assertEqual([x["titel"] for x in faellig][0], "Überfällig")  # überfällige zuerst
            self.assertEqual(svc.faellige_je_vertrag()[vid], 2)

            # relative Aufgaben folgen dem Vertrag
            k = svc.speichern({"vertrag_id": vid, "titel": "Kündigungsfrist prüfen", "bezug": au.KUENDIGUNG,
                               "versatz_monate": 1})
            p_ = svc.speichern({"vertrag_id": vid, "titel": "Pachtende", "bezug": au.PACHTENDE, "versatz_monate": 3})
            self.assertEqual((svc.get(k)["faellig"], svc.get(p_)["faellig"]), (date(2030, 2, 28), date(2030, 6, 30)))
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET pachtende = '2031-03-31' WHERE id = %s;", (vid,))
            self.assertEqual((svc.get(k)["faellig"], svc.get(p_)["faellig"]), (date(2030, 8, 31), date(2030, 12, 31)))
            with self.assertRaisesRegex(ValueError, "nicht wiederholt"):
                svc.speichern({"vertrag_id": vid, "titel": "x", "bezug": au.PACHTENDE, "wiederholung": au.JAEHRLICH})
            with self.assertRaisesRegex(ValueError, "Titel"):
                svc.speichern({"vertrag_id": vid, "titel": " ", "faellig_am": heute})
            with self.assertRaisesRegex(ValueError, "braucht einen Vertrag"):
                svc.speichern({"titel": "AUFG177 frei relativ", "bezug": au.PACHTENDE})
            with self.assertRaisesRegex(ValueError, "nicht wiederkehren"):
                svc.speichern({"titel": "AUFG177 frei", "bezug": au.OHNE, "wiederholung": au.JAEHRLICH})

            # freie Aufgabe ohne Termin: sofort fällig, ohne Vertrag
            frei = svc.speichern({"titel": "AUFG177 Begehung", "bezug": au.OHNE, "status": au.IN_ARBEIT})
            eintrag = next(x for x in svc.list_faellig() if x["id"] == frei)
            self.assertEqual((eintrag["vertrag_id"], eintrag["faellig"], eintrag["status"]), (None, None, au.IN_ARBEIT))

            # Checkliste: Vertrag, Pächter, Pachtlos; doppelt wird nicht aufgenommen; Notizen
            self.assertEqual(svc.objekte_hinzufuegen(frei, au.VERTRAG, [vid, vid]), 1)
            self.assertEqual(svc.objekte_hinzufuegen(frei, au.PAECHTER, [t["partei"]]), 1)
            self.assertEqual(svc.objekte_hinzufuegen(frei, au.PACHTLOS, [t["flaeche"], -1]), 1)
            self.assertEqual(svc.objekte_hinzufuegen(frei, au.VERTRAG, [vid]), 0)
            objekte = svc.objekte(frei)
            self.assertEqual([o["art"] for o in objekte], [au.VERTRAG, au.PAECHTER, au.PACHTLOS])
            self.assertTrue(objekte[0]["bezeichnung"].startswith("AUFG-177 – "))
            self.assertEqual({o["oeffnen_vertrag_id"] for o in objekte if o["art"] != au.PAECHTER}, {vid})
            svc.objekt_abhaken(objekte[0]["id"], True, "geprüft", "Testerin")
            self.assertEqual((svc.get(frei)["objekte_anzahl"], svc.get(frei)["objekte_erledigt"]), (3, 1))
            self.assertEqual(au.fortschritt_text(svc.get(frei)), "1/3")
            # die freie Aufgabe steht über ihre Liste auch am Vertrag
            self.assertIn(frei, [x["id"] for x in svc.list_fuer_vertrag(vid)])
            svc.notiz_hinzufuegen(frei, "Termin mit Pächter vereinbart", "Testerin")
            self.assertEqual([n["text"] for n in svc.notizen(frei)], ["Termin mit Pächter vereinbart"])
            with self.assertRaisesRegex(ValueError, "leer"):
                svc.notiz_hinzufuegen(frei, "  ")

            # Erledigen mit Wiederholung legt die nächste an (mit offener Checkliste); Wiedervorlage verschiebt
            svc.objekte_hinzufuegen(a, au.VERTRAG, [vid])
            svc.objekt_abhaken(svc.objekte(a)[0]["id"], True)
            neu = svc.erledigen(a, "erledigt per Telefon", "Testerin")
            alt = svc.get(a)
            self.assertEqual((alt["status"], alt["erledigt_von"], alt["erledigt_notiz"]),
                             (au.ERLEDIGT, "Testerin", "erledigt per Telefon"))
            folge = svc.get(neu)
            self.assertEqual((folge["faellig"], folge["zustaendig"], folge["kategorie"], folge["prioritaet"],
                              folge["vorgaenger_id"], folge["objekte_anzahl"], folge["objekte_erledigt"]),
                             (au.plus_monate(heute + timedelta(days=10), 1), "Liegenschaften", "Pachtzins", au.HOCH,
                              a, 1, 0))
            with self.assertRaisesRegex(ValueError, "bereits abgeschlossen"):
                svc.erledigen(a)
            with self.assertRaisesRegex(ValueError, "abgeschlossen"):
                svc.speichern(dict(alt, titel="geändert", status=au.OFFEN))
            # Verwerfen beendet die Serie; wieder öffnen
            self.assertIsNone(svc.abschliessen(neu, au.VERWORFEN, "hinfällig"))
            self.assertEqual(svc.get(neu)["status"], au.VERWORFEN)
            svc.wieder_oeffnen(neu)
            self.assertEqual((svc.get(neu)["status"], svc.get(neu)["erledigt_am"]), (au.OFFEN, None))
            svc.verwerfen(neu)
            ueber = next(x["id"] for x in svc.list_fuer_vertrag(vid) if x["titel"] == "Überfällig")
            svc.wiedervorlage(ueber, heute + timedelta(days=30))
            self.assertNotIn("Überfällig", eigene())
            svc.wiedervorlage(k, heute)  # relativ -> fest
            self.assertEqual(svc.get(k)["bezug"], au.FEST)
            self.assertIn("Kündigungsfrist prüfen", eigene())

            # Vertragsstatus „Gekündigt“: Aufgaben am Vertrag nicht ausgewertet
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET status = 'GEKUENDIGT' WHERE id = %s;", (vid,))
            self.assertEqual(eigene(), [])
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET status = 'AKTIV' WHERE id = %s;", (vid,))

            # Verträge zusammenführen: Aufgaben und Listeneinträge wandern zum Zielvertrag (ohne Doppelung)
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('AUFG-177-B', %s, '2024-01-01') RETURNING id;", (t["partei"],))
                t2 = cur.fetchone()["id"]
            svc.speichern({"vertrag_id": t2, "titel": "Aus Quellvertrag", "faellig_am": heute, "vorlauf_tage": 0})
            liste = svc.speichern({"titel": "AUFG177 Liste", "bezug": au.OHNE})
            svc.objekte_hinzufuegen(liste, au.VERTRAG, [vid, t2])
            svc.objekte_hinzufuegen(frei, au.VERTRAG, [t2])
            zf.ZusammenfuehrungService(self.db).fuehre_zusammen(vid, [t2], None)
            t2 = None
            self.assertIn("Aus Quellvertrag", eigene())
            self.assertEqual([o["vertrag_id"] for o in svc.objekte(liste)], [vid])

            # GeoPackage: Wiederherstellen erhält Aufgaben, Listen und Notizen; Zusammenführen ohne Doppelungen
            def stand():
                return sorted((x["titel"], x["faellig"], x["status"], x["objekte_anzahl"], x["objekte_erledigt"])
                              for x in svc.liste(mit_abgeschlossenen=True)
                              if x["vertrag_id"] == vid or x["titel"].startswith("AUFG177"))

            vorher = stand()
            with tempfile.TemporaryDirectory() as tmp:
                gpkg = Path(tmp) / "aufgaben.gpkg"
                stat = PachtGeoPackageTransfer(self.db).export_to_gpkg(gpkg)
                self.assertGreaterEqual(stat["aufgaben"], len(vorher))
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual(stand(), vorher)
                self.assertEqual([n["text"] for n in svc.notizen(frei)], ["Termin mit Pächter vereinbart"])
                self.assertEqual(svc.get(neu)["vorgaenger_id"], a)
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(stand(), vorher)
                self.assertEqual(len(svc.notizen(frei)), 1)
            svc.speichern({"vertrag_id": vid, "titel": "Neu nach Restore", "faellig_am": heute})  # Sequenz ok
            svc.objekte_hinzufuegen(frei, au.PACHTLOS, [t["flaeche"]])
            svc.notiz_hinzufuegen(frei, "nach Restore")
        finally:
            with self.db.get_cursor(commit=True) as cur:
                if t2:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (t2,))
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel LIKE 'AUFG177%%';")
                if erinnerung:
                    cur.execute("DELETE FROM pacht.erinnerung WHERE id = %s;", (erinnerung,))
            self._testvertrag_entfernen(t)

    def test_18b_aufgaben_kriterien_issue_177(self):
        """Teil 4: Kriterien (Pachtende in n Monaten, Hauptnutzung, Fläche, Status, Gemarkung, Dokumente, Text,
        ODER), Prüfung der Eingaben, Beschreibung; gespeicherte Abfrage, Neuermittlung bei Wiederholung."""
        from datetime import timedelta

        svc = au.AufgabenService(self.db)
        heute = date.today()
        t = None
        try:
            t = self._testvertrag_mit_flaeche("KRIT-177")
            vid, fid = t["vertrag"], t["flaeche"]
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.pacht_flaeche SET nutzungsart_code = 'GRUENLAND' WHERE id = %s;", (fid,))
                cur.execute("UPDATE pacht.vertrag SET pachtende = %s, aktenzeichen = 'AZ-KRIT-177' WHERE id = %s;",
                            (au.plus_monate(heute, 1), vid))
                cur.execute("SELECT flaeche_gis_m2 / 10000.0 AS ha FROM pacht.pacht_flaeche WHERE id = %s;", (fid,))
                ha = float(cur.fetchone()["ha"])

            def treffer(objekt, *bedingungen, verknuepfung=aa.UND, stichtag=None):
                return aa.ermitteln(self.db, {"objekt": objekt, "verknuepfung": verknuepfung,
                                              "bedingungen": list(bedingungen)}, stichtag)

            beispiel = [{"feld": "pachtende", "op": "in_monaten", "wert": 2},
                        {"feld": "hauptnutzung", "op": "in", "wert": ["GRUENLAND"]},
                        {"feld": "flaeche_ha", "op": ">", "wert": ha - 0.01}]
            self.assertIn(vid, treffer(au.VERTRAG, *beispiel))
            self.assertNotIn(vid, treffer(au.VERTRAG, *beispiel[:2], {"feld": "flaeche_ha", "op": ">", "wert": ha}))
            self.assertNotIn(vid, treffer(au.VERTRAG, *beispiel, stichtag=au.plus_monate(heute, 2)))  # schon vorbei
            self.assertNotIn(vid, treffer(au.VERTRAG, {"feld": "hauptnutzung", "op": "nicht_in", "wert": ["GRUENLAND"]},
                                          {"feld": "aktenzeichen", "op": "enthaelt", "wert": "krit-177"}))
            self.assertIn(vid, treffer(au.VERTRAG, {"feld": "aktenzeichen", "op": "enthaelt", "wert": "krit-177"},
                                       {"feld": "status", "op": "in", "wert": ["GEKUENDIGT"]}, verknuepfung=aa.ODER))
            self.assertIn(vid, treffer(au.VERTRAG, {"feld": "aktenzeichen", "op": "enthaelt", "wert": "KRIT-177"},
                                       {"feld": "dokumente", "op": "nicht_in", "wert": ["VERTRAG_SCAN"]},
                                       {"feld": "kuendigungsfrist", "op": "abgelaufen"},
                                       {"feld": "aktuell", "op": "ja"}))
            self.assertIn(fid, treffer(au.PACHTLOS, {"feld": "nutzungsart", "op": "in", "wert": ["GRUENLAND"]},
                                       {"feld": "pachtende", "op": "in_monaten", "wert": 3}))
            self.assertIn(t["partei"], treffer(au.PAECHTER, {"feld": "nutzungsart", "op": "in", "wert": ["GRUENLAND"]},
                                               {"feld": "pachtende", "op": "vor", "wert": au.plus_monate(heute, 2)}))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT gemarkungsnummer::text AS g FROM pacht.pacht_flurstueck_ref "
                            "WHERE pacht_flaeche_id = %s AND status_zuordnung = 'AKTIV' LIMIT 1;", (fid,))
                g = cur.fetchone()
            if g:
                self.assertIn(vid, treffer(au.VERTRAG, {"feld": "gemarkung", "op": "in", "wert": [g["g"]]},
                                           {"feld": "aktenzeichen", "op": "enthaelt", "wert": "KRIT-177"}))
            # Eingaben werden geprüft; Feldausdrücke kommen nur aus dem Katalog
            with self.assertRaisesRegex(ValueError, "Unbekanntes Feld"):
                treffer(au.VERTRAG, {"feld": "1=1; DROP TABLE x", "op": "in", "wert": ["A"]})
            with self.assertRaisesRegex(ValueError, "Vergleich"):
                treffer(au.VERTRAG, {"feld": "flaeche_ha", "op": "OR 1=1", "wert": 1})
            with self.assertRaisesRegex(ValueError, "bitte einen Wert"):
                treffer(au.VERTRAG, {"feld": "status", "op": "in", "wert": []})
            namen = aa.namen_aus_db(self.db)
            self.assertEqual(aa.abfrage_text({"objekt": au.VERTRAG, "bedingungen": beispiel[:2] + [
                {"feld": "flaeche_ha", "op": ">", "wert": 3}]}, namen),
                "Verträge: Pachtende in den nächsten 2 Monaten und Hauptnutzung ist einer von "
                f"{namen('nutzungsart', 'GRUENLAND')} und Fläche (ha) größer als 3")
            self.assertEqual(aa.abfrage_text(aa.leere_abfrage(au.PACHTLOS)), "alle Pachtlose")

            # gespeicherte Abfrage: Liste ergänzen, Folgeaufgabe ermittelt die Liste bei Fälligkeit neu
            abfrage = {"objekt": au.VERTRAG, "verknuepfung": aa.UND,
                       "bedingungen": [{"feld": "aktenzeichen", "op": "enthaelt", "wert": "AZ-KRIT-177"}]}
            a = svc.speichern({"titel": "KRIT177 monatlich", "faellig_am": heute, "vorlauf_tage": 3,
                               "wiederholung": au.MONATLICH})
            svc.abfrage_setzen(a, abfrage)
            self.assertIsNotNone(svc.get(a)["liste_ermittelt_am"])
            self.assertEqual(svc.liste_ermitteln(a), 1)
            self.assertEqual(svc.liste_ermitteln(a), 0)  # nichts doppelt
            svc.objekt_abhaken(svc.objekte(a)[0]["id"], True)
            neu = svc.erledigen(a)
            folge = svc.get(neu)
            self.assertEqual((folge["objekte_anzahl"], folge["liste_ermittelt_am"]), (0, None))
            self.assertEqual(folge["abfrage"]["bedingungen"][0]["wert"], "AZ-KRIT-177")
            # noch nicht im Vorlauf -> bleibt leer; ab Anzeigebeginn ermittelt
            self.assertNotIn(neu, svc.listen_aktualisieren(heute))
            beginn = folge["faellig"] - timedelta(days=3)
            self.assertIn(neu, svc.listen_aktualisieren(beginn))
            self.assertEqual((svc.get(neu)["objekte_anzahl"], svc.get(neu)["objekte_erledigt"]), (1, 0))
            self.assertNotIn(neu, svc.listen_aktualisieren(beginn))  # nur einmal
            with self.assertRaisesRegex(ValueError, "keine gespeicherte Abfrage"):
                svc.liste_ermitteln(svc.speichern({"titel": "KRIT177 ohne", "bezug": au.OHNE}))
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel LIKE 'KRIT177%%';")
            self._testvertrag_entfernen(t)

    def test_25b_flurstuecke_gemeinsam_aufteilen(self):
        """Aufteilen über mehrere aneinandergrenzende Flurstücke: Gebiet, Linie über die Grenze, Lose über beide
        Flurstücke, Gliederung je Flurstück, Flurstücksgrenzen als Option, Ausschnitt, erneutes Laden."""
        svc = gl.GliederungService(self.db)
        vertraege, partei, gmls = [], None, []
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("""
                    WITH frei AS (
                        SELECT f.gml_id, ST_MakeValid(f.wkb_geometry) AS g FROM public.ax_flurstueck f
                        WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) BETWEEN 3000 AND 60000
                          AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                          AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    )
                    SELECT a.gml_id AS a, b.gml_id AS b,
                           ST_Y(ST_LineInterpolatePoint(ST_LineMerge(ST_Intersection(ST_Boundary(a.g), ST_Boundary(b.g))), 0.5)) AS y,
                           ST_XMin(ST_Union(a.g, b.g)) AS x0, ST_XMax(ST_Union(a.g, b.g)) AS x1
                    FROM frei a JOIN frei b ON a.gml_id < b.gml_id AND ST_Intersects(a.g, b.g)
                    WHERE GeometryType(ST_LineMerge(ST_Intersection(ST_Boundary(a.g), ST_Boundary(b.g)))) = 'LINESTRING'
                      AND ST_Length(ST_Intersection(ST_Boundary(a.g), ST_Boundary(b.g))) > 30
                      AND ST_YMax(ST_Intersection(ST_Boundary(a.g), ST_Boundary(b.g)))
                          - ST_YMin(ST_Intersection(ST_Boundary(a.g), ST_Boundary(b.g))) > 20
                    ORDER BY a.gml_id LIMIT 1;""")
                paar = cur.fetchone()
                self.assertIsNotNone(paar, "kein Paar freier Nachbarflurstücke gefunden")
                gmls = [paar["a"], paar["b"]]
                cur.execute("SELECT f.gml_id FROM public.ax_flurstueck f WHERE f.endet IS NULL AND NOT ST_DWithin("
                            "f.wkb_geometry, (SELECT wkb_geometry FROM public.ax_flurstueck WHERE gml_id = %s "
                            "AND endet IS NULL LIMIT 1), 500) LIMIT 1;", (gmls[0],))
                fern = cur.fetchone()["gml_id"]
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('GEB-P', 'Gebiet') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                for nr in ("GEB-A", "GEB-B"):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
                    vertraege.append(cur.fetchone()["id"])
            va, vb = vertraege
            linie = f"LINESTRING({paar['x0'] - 5} {paar['y']}, {paar['x1'] + 5} {paar['y']})"

            # Gebiet: zwei Flurstücke, zusammenhängend; nicht benachbarte und zu viele werden abgelehnt
            info = svc.uebersicht(gmls)
            self.assertEqual((len(info["flurstuecke"]), info["gml_ids"], info["lose"]), (2, gmls, []))
            self.assertAlmostEqual(float(info["flurstueck"]["flaeche_m2"]),
                                   sum(float(f["flaeche_m2"]) for f in info["flurstuecke"]), delta=1.0)
            self.assertIn(", ", info["flurstueck"]["flurstueck_nr"])
            with self.assertRaisesRegex(ValueError, "grenzen nicht alle aneinander"):
                svc.uebersicht([gmls[0], fern])
            with self.assertRaisesRegex(ValueError, "höchstens 30"):
                gl.gml_liste([f"X{i}" for i in range(31)])
            self.assertEqual(gl.flurstuecke_text(["1", "2", "3", "4", "5", "6"]), "1, 2, 3 … (6 Flurstücke)")

            # ohne Linien: ein Teil (das ganze Gebiet, unverpachtet); mit Flurstücksgrenzen: zwei
            ganz = svc.teile_bilden(gmls)
            self.assertEqual((len(ganz), ganz[0]["vorschlag"]["ziel"]), (1, gl.NICHT_VERPACHTET))
            self.assertEqual(len(svc.teile_bilden(gmls, flurstuecksgrenzen=True)), 2)

            # eine Linie über beide Flurstücke: jedes Teil reicht über die Flurstücksgrenze
            teile = svc.teile_bilden(gmls, [linie])
            self.assertGreaterEqual(len(teile), 2)
            self.assertAlmostEqual(sum(t["flaeche_m2"] for t in teile), float(info["flurstueck"]["flaeche_m2"]), delta=1.0)
            gross = sorted(teile, key=lambda t: -t["flaeche_m2"])
            zuordnung = []
            for t in teile:
                if t is gross[0]:
                    zuordnung.append({"wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"], "ziel": gl.NEUES_LOS,
                                      "vertrag_id": va, "bezeichnung": "GEB Los A"})
                elif t is gross[1]:
                    zuordnung.append({"wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"], "ziel": gl.NEUES_LOS,
                                      "vertrag_id": vb, "bezeichnung": "GEB Los B"})
                else:
                    zuordnung.append({"wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"], "ziel": gl.NICHT_VERPACHTET})
            vorschau = svc.aufteilen_vorschau(gmls, zuordnung)
            self.assertEqual({v["vertragsnummer"] for v in vorschau["vertraege"]}, {"GEB-A", "GEB-B"})
            erg = svc.aufteilen(gmls, zuordnung, {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 400},
                                grund="Test Gebiet")
            self.assertEqual(len(erg["neue_lose"]), 2)
            with self.db.get_cursor() as cur:
                cur.execute("SELECT id, vertrag_id FROM pacht.pacht_flaeche WHERE id = ANY(%s);", (erg["neue_lose"],))
                je_vertrag = {r["vertrag_id"]: r["id"] for r in cur.fetchall()}
            los_a, los_b = je_vertrag[va], je_vertrag[vb]
            with self.db.get_cursor() as cur:
                cur.execute("SELECT pacht_flaeche_id, COUNT(DISTINCT alkis_gml_id)::int AS n "
                            "FROM pacht.pacht_flurstueck_ref WHERE pacht_flaeche_id = ANY(%s) "
                            "AND status_zuordnung = 'AKTIV' GROUP BY 1;", ([los_a, los_b],))
                bezuege = {r["pacht_flaeche_id"]: r["n"] for r in cur.fetchall()}
                cur.execute("SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", (los_a,))
                flaeche_a = float(cur.fetchone()["flaeche_gis_m2"])
            self.assertEqual(bezuege[los_a], 2)  # ein Los über beide Flurstücke
            self.assertAlmostEqual(flaeche_a, gross[0]["flaeche_m2"], delta=1.0)
            # Gliederung je Flurstück: lückenlos, ohne Befund
            for g in gmls:
                p = svc.pruefen(g)
                self.assertLess(p["luecke_m2"] + p["ueberlappung_m2"], 0.5, g)
                self.assertGreaterEqual(len(svc.teilflaechen(g)), 2)
                self.assertEqual(svc.befunde(g), [])

            # erneut laden: dieselben Teile, Lose als Vorschlag – die Flurstücksgrenze teilt nicht
            wieder = svc.teile_bilden(gmls)
            self.assertEqual(len(wieder), len(teile))
            self.assertEqual({t["vorschlag"]["los_id"] for t in wieder if t["vorschlag"] and t["vorschlag"]["ziel"] == gl.LOS},
                             {los_a, los_b})
            self.assertGreater(len(svc.teile_bilden(gmls, flurstuecksgrenzen=True)), len(teile))

            # Ausschnitt (geschlossene Linie) in Los A: wird unverpachtet „Biotop“, Los A kleiner, B unverändert
            with self.db.get_cursor() as cur:
                cur.execute("SELECT ST_AsText(ST_Buffer(ST_PointOnSurface(ST_Buffer(geom, -10)), 4, 4)) AS wkt "
                            "FROM pacht.pacht_flaeche WHERE id = %s;", (los_a,))
                ausschnitt = cur.fetchone()["wkt"]
            mit = svc.teile_bilden(gmls, flaechen_wkt=[ausschnitt])
            self.assertEqual(len(mit), len(teile) + 1)
            neu = []
            for t in mit:
                e = {"wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"]}
                anteile = {lo["los_id"]: lo["anteil_prozent"] for lo in t["lose"]}
                if t["flaeche_m2"] < 80 and anteile.get(los_a, 0) > 90:
                    e.update(ziel=gl.NICHT_VERPACHTET, bezeichnung="Biotop")
                elif anteile.get(los_a, 0) > 90:
                    e.update(ziel=gl.LOS, los_id=los_a)
                elif anteile.get(los_b, 0) > 90:
                    e.update(ziel=gl.LOS, los_id=los_b)
                else:
                    e.update(ziel=gl.NICHT_VERPACHTET)
                neu.append(e)
            erg = svc.aufteilen(gmls, neu, grund="Test Gebiet Ausschnitt")
            self.assertEqual((erg["geaendert"], erg["neue_lose"], erg["beendet"], erg["geloescht"]),
                             ([los_a], [], [], []))
            with self.db.get_cursor() as cur:
                cur.execute("SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", (los_a,))
                self.assertLess(float(cur.fetchone()["flaeche_gis_m2"]), flaeche_a - 30)
            namen = [t["bezeichnung"] for g in gmls for t in svc.teilflaechen(g)]
            self.assertIn("Biotop", namen)
            for g in gmls:
                p = svc.pruefen(g)
                self.assertLess(p["luecke_m2"] + p["ueberlappung_m2"], 0.5, g)
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                for vid in vertraege:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                for g in gmls:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (g,))

    def test_26_lageplan_flaeche_je_flurstueck(self):
        """Lageplan: je Flurstück der Anteil an der Pachtfläche des Vertrags (zwei Lose auf einem Flurstück zählen
        zusammen, Überlappung nur einmal)."""
        from qgis_plugin.kommunal_pacht.core import lageplan as lp

        t = None
        try:
            t = self._testvertrag_mit_flaeche("LP-FL")
            with self.db.get_cursor() as cur:
                cur.execute("SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", (t["flaeche"],))
                ganz = float(cur.fetchone()["flaeche_gis_m2"])
            flst = lp.lade_flurstuecke(self.db, t["vertrag"])
            self.assertEqual(len(flst), 1)
            self.assertAlmostEqual(float(flst[0]["verpachtet_m2"]), ganz, delta=1.0)
            self.assertIn(f", Fläche: {lp.fmt_flaeche_m2(flst[0]['verpachtet_m2'])}", lp.flurstuecke_text(flst))
            # zweites Los desselben Vertrags auf demselben Flurstück (überlappt ganz): Fläche bleibt
            self.repo.create_pacht_flaeche_from_alkis(t["vertrag"], "LP-FL Los 2", "ACKER", 400.0, [t["gml"]])
            flst = lp.lade_flurstuecke(self.db, t["vertrag"])
            self.assertEqual(len(flst), 1)
            self.assertAlmostEqual(float(flst[0]["verpachtet_m2"]), ganz, delta=1.0)
            # Lageplan nach Pachtflächen (Standard): je Los Bezeichnung und Fläche, Gemarkung aus den Bezügen
            lose = lp.lade_pachtflaechen(self.db, t["vertrag"])
            self.assertEqual([lo["los"] for lo in lose], ["LP-FL Los", "LP-FL Los 2"])
            self.assertAlmostEqual(float(lose[0]["flaeche_m2"]), ganz, delta=0.01)
            self.assertTrue(lose[0]["wkt"].startswith("MULTIPOLYGON") and lose[0]["xmax"] > lose[0]["xmin"])
            self.assertEqual(lp.gemarkungen_text(lose), lp.gemarkungen_text(flst))
            self.assertEqual(lp.eintraege_text(lose).replace("\u00a0", " ").splitlines(),
                             [f"LP-FL Los, Fläche: {round(ganz)} m²", f"LP-FL Los 2, Fläche: {round(ganz)} m²"])
            self.assertEqual(lp.eintraege_text(flst), lp.flurstuecke_text(flst))
            ps.PachtflaecheStatusService(self.db).ausfuehren([t["flaeche"]], ps.BEENDEN, "Test")
            self.assertEqual([lo["los"] for lo in lp.lade_pachtflaechen(self.db, t["vertrag"])], ["LP-FL Los 2"])
        finally:
            self._testvertrag_entfernen(t)

    def test_27_statistik_issue_202(self):
        """Statistik: alle Kennzahlen und Auswertungen laufen, Summen stimmen überein, ein neuer Vertrag zählt mit,
        Abfragen laufen nur lesend; Formatierung, Diagrammdaten, Export CSV/XLSX."""
        from pachtkern import statistik as st
        from pachtkern import statistik_export as sx

        svc = st.StatistikService(self.db)
        # Formatierung
        self.assertEqual([st.wert_text(1234.5, t) for t in (st.ZAHL, st.HA, st.EURO, st.EURO_HA, st.PROZENT)],
                         ["1.234,50", "1.234,50 ha", "1.234,50 €", "1.234,50 €/ha", "1.234,5 %"])
        self.assertEqual((st.wert_text(267, st.ZAHL), st.wert_text(None, st.HA), st.wert_text(date(2030, 9, 30), st.DATUM)),
                         ("267", "", "30.09.2030"))
        self.assertEqual((st.wert_export(1234.5678, st.EURO), st.wert_export(3, st.ZAHL), st.wert_export(1.23456, st.HA)),
                         (1234.57, 3, 1.2346))
        self.assertEqual(len({a.code for a in st.AUSWERTUNGEN}), len(st.AUSWERTUNGEN))
        self.assertEqual([g for g, _l in st.nach_gruppen()], st.GRUPPEN)

        def kennzahl(code):
            return float(next(k for k in svc.kennzahlen() if k["code"] == code)["wert"] or 0)

        vorher = {c: kennzahl(c) for c in ("vertraege_aktiv", "flaeche_ha", "paechter")}
        t = None
        try:
            t = self._testvertrag_mit_flaeche("STAT-202")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET pachtzins_pauschal_eur = 500, pachtende = '2099-12-31' "
                            "WHERE id = %s;", (t["vertrag"],))
                cur.execute("SELECT flaeche_gis_m2 / 10000.0 AS ha FROM pacht.pacht_flaeche WHERE id = %s;", (t["flaeche"],))
                ha = float(cur.fetchone()["ha"])
            self.assertEqual(kennzahl("vertraege_aktiv"), vorher["vertraege_aktiv"] + 1)
            self.assertAlmostEqual(kennzahl("flaeche_ha"), vorher["flaeche_ha"] + ha, places=2)
            self.assertEqual(kennzahl("paechter"), vorher["paechter"] + 1)

            ergebnisse = {}
            for a in st.AUSWERTUNGEN:
                e = ergebnisse[a.code] = svc.ausfuehren(a)
                for z in e.zeilen[:1]:
                    self.assertTrue({s.name for s in a.spalten} <= set(z), a.code)
                if a.diagramm:
                    self.assertIn(a.x, [s.name for s in a.spalten], a.code)
                    self.assertTrue(set(a.y) <= {s.name for s in a.spalten}, a.code)
            # dieselbe Fläche und Pacht aus verschiedenen Blickwinkeln
            flaeche = kennzahl("flaeche_ha")
            for code in ("flaeche_nutzungsart", "flaeche_vertragsart", "vertraege_groesse", "vertraege_ende_jahr",
                         "paechter_flaeche", "paechter_ort"):
                self.assertAlmostEqual(ergebnisse[code].summen()["ha"], flaeche, places=1, msg=code)
            pacht = kennzahl("jahrespacht")
            for code in ("pacht_nutzungsart", "pacht_vertragsart", "pacht_zahlungsweise", "paechter_flaeche"):
                self.assertAlmostEqual(ergebnisse[code].summen()["pacht"], pacht, places=1, msg=code)
            self.assertEqual(ergebnisse["vertraege_art"].summen()["vertraege"], kennzahl("vertraege_aktiv"))
            jahr = next(z for z in ergebnisse["vertraege_ende_jahr"].zeilen if z["jahr"] == "2099")
            self.assertEqual((jahr["vertraege"], float(jahr["pacht"])), (1, 500.0))
            eigen = next(z for z in ergebnisse["paechter_flaeche"].zeilen if z["paechter"] == "Protokolltest")
            self.assertAlmostEqual(float(eigen["ha"]), ha, places=3)
            # Anteile ergeben 100 %
            self.assertAlmostEqual(sum(float(z["anteil"] or 0) for z in ergebnisse["flaeche_nutzungsart"].zeilen), 100.0,
                                   delta=0.6)

            # Diagrammdaten: überzählige Einträge als „übrige“, Summe bleibt
            e = ergebnisse["paechter_flaeche"]
            labels, reihen = e.diagramm_daten()
            if len(e.zeilen) > e.auswertung.max_diagramm:
                self.assertEqual(len(labels), e.auswertung.max_diagramm)
                self.assertTrue(labels[-1].startswith("übrige ("))
            self.assertAlmostEqual(sum(reihen[0][1]), flaeche, places=1)
            self.assertEqual(ergebnisse["teilflaechen_unverpachtet"].diagramm_daten(), ([], []))

            # nur lesend: Schreiben über die Statistik ist nicht möglich
            with self.assertRaises(Exception) as fehler:
                svc._lesen("UPDATE pacht.vertrag SET aktenzeichen = 'x' WHERE id = %s RETURNING id;", (t["vertrag"],))
            self.assertIn("read-only", str(fehler.exception).lower())
            with self.assertRaisesRegex(ValueError, "liefert die Spalte"):
                svc.ausfuehren(st.Auswertung("x", "Test", "Test", "SELECT 1 AS a", [st.Spalte("b", "B")]))

            # Export: CSV mit Einheit im Kopf, Dezimalkomma und Summenzeile; XLSX lesbar
            e = ergebnisse["flaeche_nutzungsart"]
            kopf, zeilen = sx.tabelle(e)
            self.assertEqual(kopf, ["Nutzungsart", "Pachtlose", "Fläche (ha)", "Anteil (%)"])
            self.assertEqual(zeilen[-1][0], "Summe")
            self.assertAlmostEqual(zeilen[-1][2], flaeche, places=1)
            with tempfile.TemporaryDirectory() as tmp:
                csv_pfad = sx.export_csv(e, Path(tmp) / "a.csv")
                text = csv_pfad.read_text(encoding="utf-8-sig").splitlines()
                self.assertEqual(text[0], "Nutzungsart;Pachtlose;Fläche (ha);Anteil (%)")
                self.assertTrue(text[-1].startswith("Summe;"))
                self.assertIn(",", text[1].split(";")[2])
                xlsx = sx.export_xlsx(e, Path(tmp) / "a.xlsx")
                self.assertGreater(xlsx.stat().st_size, 2000)
                from osgeo import ogr

                ds = ogr.Open(str(xlsx))
                lyr = ds.GetLayer(0)
                self.assertEqual(lyr.GetFeatureCount(), len(e.zeilen) + 1)
                self.assertEqual(lyr.GetLayerDefn().GetFieldDefn(2).GetName(), "Fläche (ha)")
                ds = None
            self.assertRegex(sx.dateiname(e), r"^Statistik_Flaeche_nach_Nutzungsart_\d{4}-\d{2}-\d{2}$")

            # --- Teil 2: Verlauf und Stichtagswerte ------------------------------------------------
            sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "18_statistik.sql").read_text(encoding="utf-8")
            self.assertIn(st.SCHEMA_DDL.strip(), sql)
            self.assertIn(f"('{st.KEY_SCHEMA}', '{st.SCHEMA_STAND}')", sql)
            svc.ensure_schema(erzwingen=True)
            self.assertTrue(svc.schema_aktuell())
            # abgeleiteter Verlauf: der Testvertrag (Beginn 2024) zählt ab 2024 mit, endet erst 2099
            verlauf = {z["jahr"]: z for z in ergebnisse["verlauf_vertraege"].zeilen}
            jetzt = str(date.today().year)
            self.assertGreaterEqual(verlauf[jetzt]["aktiv"], kennzahl("vertraege_aktiv"))  # zählt auch ruhende
            self.assertGreaterEqual(verlauf["2024"]["zugaenge"], 1)
            self.assertGreaterEqual(verlauf["2024"]["aktiv"], verlauf["2023"]["aktiv"] + 1 - verlauf["2024"]["abgaenge"])
            self.assertEqual(list(verlauf)[-1], jetzt)
            self.assertLessEqual(len(verlauf), 25)
            # Stichtage (weit in der Vergangenheit, damit echte Werte unberührt bleiben)
            alt, neu = date(1990, 1, 15), date(1990, 3, 2)
            self.assertEqual(svc.stichtag_speichern(alt, "Test"), len(st.KENNZAHLEN))
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.statistik_stichtag SET wert = wert - 3 WHERE stichtag = %s "
                            "AND kennzahl = 'vertraege_aktiv';", (alt,))
                cur.execute("UPDATE pacht.statistik_stichtag SET wert = wert + 1.25 WHERE stichtag = %s "
                            "AND kennzahl = 'flaeche_ha';", (alt,))
            self.assertFalse(svc.monatlich_sichern(date(1990, 1, 31)))   # Januar hat schon einen Stichtag
            svc._monat_gesichert = None
            self.assertTrue(svc.monatlich_sichern(neu))                  # März noch nicht
            self.assertFalse(svc.monatlich_sichern(neu))                 # in der Sitzung gemerkt
            svc._monat_gesichert = None
            self.assertFalse(svc.monatlich_sichern(date(1990, 3, 30)))   # und in der Datenbank
            self.assertEqual([t_ for t_ in svc.stichtage() if t_.year == 1990], [alt, neu])
            svc.stichtag_speichern(alt.replace(day=16))
            svc.stichtag_loeschen(alt.replace(day=16))
            self.assertIsNone(svc.vergleich(heute=date(1990, 1, 20)))    # Stichtag liegt keine 20 Tage zurück
            tag, werte = svc.vergleich(heute=date(1990, 3, 10))          # der vom 02.03. ist zu jung -> 15.01.
            self.assertEqual(tag, alt)
            k = {x["code"]: x for x in svc.kennzahlen()}
            self.assertEqual(st.aenderung_text(k["vertraege_aktiv"], werte["vertraege_aktiv"]), "+3")
            self.assertEqual(st.aenderung_text(k["flaeche_ha"], werte["flaeche_ha"]), "−1,25 ha")
            self.assertEqual(st.aenderung_text(k["paechter"], werte["paechter"]), "unverändert")
            self.assertEqual(st.aenderung_text(k["paechter"], None), "")
            zeilen = {z["stichtag"]: z for z in svc.ausfuehren("verlauf_stichtage").zeilen}
            self.assertEqual(float(zeilen[alt]["vertraege_aktiv"]), kennzahl("vertraege_aktiv") - 3)
            self.assertAlmostEqual(float(zeilen[neu]["flaeche_ha"]), flaeche, places=3)
            # GeoPackage: Wiederherstellen bringt die Stichtage der Sicherung zurück, Zusammenführen lässt sie stehen
            with tempfile.TemporaryDirectory() as tmp:
                gpkg = Path(tmp) / "statistik.gpkg"
                PachtGeoPackageTransfer(self.db).export_to_gpkg(gpkg)
                svc.stichtag_loeschen(alt)
                svc.stichtag_speichern(date(1990, 5, 5))
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual([t_ for t_ in svc.stichtage() if t_.year == 1990], [neu, date(1990, 5, 5)])
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual([t_ for t_ in svc.stichtage() if t_.year == 1990], [alt, neu])
                self.assertEqual(svc.vergleich(heute=date(1990, 3, 10))[1]["vertraege_aktiv"], werte["vertraege_aktiv"])
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT to_regclass('pacht.statistik_stichtag') IS NOT NULL AS da;")
                if cur.fetchone()["da"]:
                    cur.execute("DELETE FROM pacht.statistik_stichtag WHERE stichtag < '1991-01-01';")
            self._testvertrag_entfernen(t)

    def test_27b_statistik_karte_issue_202(self):
        """Kartenthemen der Statistik: Abfragen und Legenden stimmen mit den Kennzahlen überein; „Flurstücke der
        Kommune“ braucht die Einstellung zum Eigentümer und erkennt verpachtete Flurstücke."""
        from pachtkern import statistik as st
        from qgis_plugin.kommunal_pacht.core import statistik_karte as sk

        svc = sk.StatistikKarteService(self.db)
        self.assertEqual(sk.eigentuemer_bedingung(" ; "), "")
        self.assertEqual(sk.eigentuemer_bedingung("Stadt A; O'Hara 50%_x"),
                         "(f.eigentuemer_alkis ILIKE '%Stadt A%' OR f.eigentuemer_alkis ILIKE '%O''Hara 50\\%\\_x%')")
        self.assertEqual(len({t.code for t in sk.THEMEN}), len(sk.THEMEN))
        with self.db.get_cursor() as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (sk.KEY_EIGENTUEMER,))
            r = cur.fetchone()
            vorher = r["wert"] if r else None
        t = None
        try:
            t = self._testvertrag_mit_flaeche("STAT-202-K")
            with self.db.get_cursor(commit=True) as cur:
                # 500 €/ha unabhängig von der Größe des Flurstücks -> Klasse „über 400 €/ha“
                cur.execute("UPDATE pacht.vertrag SET pachtzins_pauschal_eur = (SELECT ceil(ST_Area(geom) / 10000 * 500) "
                            "FROM pacht.pacht_flaeche WHERE id = %s), pachtende = '2099-12-31' WHERE id = %s;",
                            (t["flaeche"], t["vertrag"]))
                cur.execute("""SELECT f.eigentuemer_alkis AS name, f.ogc_fid FROM public.v_alkis_flurstuecke_aktuell f
                               JOIN pacht.pacht_flaeche pf ON pf.id = %s AND ST_Intersects(pf.geom, f.wkb_geometry)
                               ORDER BY ST_Area(ST_Intersection(pf.geom, f.wkb_geometry)) DESC LIMIT 1;""",
                            (t["flaeche"],))
                flst = cur.fetchone()
            kennzahlen = {k["code"]: float(k["wert"] or 0) for k in st.StatistikService(self.db).kennzahlen()}
            for code in ("nutzungsart", "pachtpreis", "restlaufzeit"):
                legende = svc.legende(code)
                self.assertAlmostEqual(sum(k["ha"] for k in legende), kennzahlen["flaeche_ha"], places=1, msg=code)
                self.assertTrue(all(k["farbe"].startswith("#") for k in legende), code)
            self.assertEqual([k["klasse"] for k in svc.legende("pachtpreis")], [k.wert for k in sk.thema("pachtpreis").klassen])
            self.assertGreaterEqual(next(k for k in svc.legende("restlaufzeit") if k["klasse"] == "über 5 Jahre")["anzahl"], 1)
            with self.db.get_cursor() as cur:
                cur.execute(f"SELECT klasse, eur_je_ha, vertragsnummer FROM ({svc.sql('pachtpreis')}) q WHERE id = %s;",
                            (t["flaeche"],))
                eigen = cur.fetchone()
            self.assertEqual((eigen["vertragsnummer"], eigen["klasse"]), ("STAT-202-K", "über 400 €/ha"))

            # Flurstücke der Kommune
            svc.set_eigentuemer("")
            with self.assertRaises(sk.EigentuemerFehlt):
                svc.sql("kommunal")
            self.assertTrue(svc.eigentuemer_vorschlaege())
            svc.set_eigentuemer(flst["name"])
            self.assertEqual(svc.eigentuemer(), flst["name"])
            legende = svc.legende("kommunal")
            self.assertEqual([k["klasse"] for k in legende], ["nicht verpachtet", "teilweise verpachtet", "verpachtet"])
            with self.db.get_cursor() as cur:
                cur.execute(f"SELECT klasse, verpachtet_prozent FROM ({svc.sql('kommunal').replace('%', '%%')}) q WHERE id = %s;",
                            (flst["ogc_fid"],))
                zeile = cur.fetchone()
            self.assertIn(zeile["klasse"], ("teilweise verpachtet", "verpachtet"))
            self.assertGreaterEqual(float(zeile["verpachtet_prozent"]), sk.SCHWELLE_UNVERPACHTET)
        finally:
            with self.db.get_cursor(commit=True) as cur:
                if vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (sk.KEY_EIGENTUEMER,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (vorher, sk.KEY_EIGENTUEMER))
            self._testvertrag_entfernen(t)

    def test_27c_statistik_eigene_auswertungen_issue_202(self):
        """Eigene Auswertungen: Baukasten (gruppiert und als Liste), SQL (nur lesend, eine Abfrage), Speichern mit
        Prüfung, eindeutiger Titel, GeoPackage-Sicherung."""
        from unittest import mock

        from pachtkern import statistik as st
        from pachtkern import statistik_eigene as se

        svc = st.StatistikService(self.db)
        svc.ensure_schema(erzwingen=True)
        t = None
        try:
            t = self._testvertrag_mit_flaeche("STAT-202-E")
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("UPDATE pacht.vertrag SET pachtzins_pauschal_eur = 500, pachtende = '2099-12-31', "
                            "aktenzeichen = 'STAT202-AZ' WHERE id = %s;", (t["vertrag"],))
                cur.execute("SELECT flaeche_gis_m2 / 10000.0 AS ha FROM pacht.pacht_flaeche WHERE id = %s;", (t["flaeche"],))
                ha = float(cur.fetchone()["ha"])
            abfrage = {"objekt": "VERTRAG", "verknuepfung": "UND",
                       "bedingungen": [{"feld": "aktenzeichen", "op": "enthaelt", "wert": "STAT202-AZ"}]}
            # Baukasten, gruppiert nach Pachtende (Jahr): eine Gruppe mit dem Testvertrag
            gruppiert = {"titel": "STAT202 nach Pachtende", "art": se.BAUKASTEN, "diagramm": st.BALKEN,
                         "definition": {"abfrage": abfrage, "gruppe": "pachtende", "wert": "jahrespacht"}}
            a = svc.eigene_auswertung(gruppiert)
            self.assertEqual((a.gruppe, a.eigene, a.x, a.y, a.diagramm), (se.GRUPPE, True, "gruppe", ["jahrespacht"], st.BALKEN))
            self.assertIn("gruppiert nach Pachtende", a.beschreibung)
            e = svc.ausfuehren(a)
            self.assertEqual([(z["gruppe"], z[se.ANZAHL], float(z["jahrespacht"])) for z in e.zeilen], [("2099", 1, 500.0)])
            self.assertAlmostEqual(float(e.zeilen[0]["flaeche_ha"]), ha, places=3)
            self.assertEqual([s.typ for s in a.spalten], [st.TEXT, st.ZAHL, st.HA, st.EURO])
            # Gruppe mit Codes: Anzeigetext statt Code
            e = svc.ausfuehren(svc.eigene_auswertung({**gruppiert, "definition": {"abfrage": abfrage, "gruppe": "status"}}))
            self.assertEqual([z["gruppe"] for z in e.zeilen], ["Aktiv"])
            # ohne Gruppe: Liste der Treffer mit Zahlen- und Datumsfeldern
            liste = svc.eigene_auswertung({**gruppiert, "definition": {"abfrage": abfrage}})
            e = svc.ausfuehren(liste)
            self.assertEqual(len(e.zeilen), 1)
            self.assertTrue(e.zeilen[0]["bezeichnung"].startswith("STAT-202-E – "))
            self.assertEqual(e.zeilen[0]["pachtende"], date(2099, 12, 31))
            self.assertAlmostEqual(e.summen()["flaeche_ha"], ha, places=3)
            # Pächter: die Trefferzahl kollidiert nicht mit dem Feld „Anzahl aktiver Verträge“
            p = svc.eigene_auswertung({"titel": "x", "definition": {"abfrage": {"objekt": "PAECHTER", "bedingungen": []},
                                                                    "gruppe": "ort"}})
            self.assertEqual(len({s.name for s in p.spalten}), len(p.spalten))
            self.assertGreater(len(svc.ausfuehren(p).zeilen), 0)
            for objekt in ("VERTRAG", "PACHTLOS", "PAECHTER"):
                self.assertEqual(se.wertfelder(objekt)[0][0], se.ANZAHL)
                for f in se.gruppenfelder(objekt):
                    svc.ausfuehren(svc.eigene_auswertung(
                        {"titel": "x", "definition": {"abfrage": {"objekt": objekt, "bedingungen": []}, "gruppe": f.code}}))
            with self.assertRaisesRegex(ValueError, "Kriterien"):
                svc.eigene_auswertung({"titel": "x", "definition": {}})
            with self.assertRaisesRegex(ValueError, "gruppieren"):
                svc.eigene_auswertung({"titel": "x", "definition": {"abfrage": abfrage, "gruppe": "flaeche_ha"}})

            # SQL: Spalten aus dem Ergebnis, Einheiten aus dem Namen, nur lesend, nur eine Abfrage
            sql = {"titel": "STAT202 SQL", "art": se.SQL, "diagramm": st.KREIS, "sql_text":
                   "SELECT v.status, COUNT(*) AS vertraege, SUM(500.0) AS pacht_eur, 12.5 AS anteil_prozent, "
                   "MIN(v.pachtbeginn) AS \"Erster Beginn\" FROM pacht.vertrag v WHERE v.aktenzeichen LIKE 'STAT202%' "
                   "GROUP BY 1;"}
            e = svc.ausfuehren(svc.eigene_auswertung(sql))
            self.assertEqual([(s.name, s.titel, s.typ, s.summe) for s in e.auswertung.spalten],
                             [("status", "Status", st.TEXT, False), ("vertraege", "Vertraege", st.ZAHL, False),
                              ("pacht_eur", "Pacht", st.EURO, True), ("anteil_prozent", "Anteil", st.PROZENT, False),
                              ("Erster Beginn", "Erster Beginn", st.DATUM, False)])
            self.assertEqual((e.auswertung.x, e.auswertung.y), ("status", ["vertraege"]))
            self.assertEqual(e.diagramm_daten(), (["AKTIV"], [("Vertraege", [1.0])]))
            self.assertEqual(se.sql_pruefen(" select ';' as a ; "), "select ';' as a")
            for falsch in ("", "DELETE FROM pacht.vertrag", "SELECT 1; SELECT 2", "EXPLAIN SELECT 1"):
                with self.assertRaises(ValueError, msg=falsch):
                    se.sql_pruefen(falsch)
            with self.assertRaises(Exception) as fehler:
                svc.ausfuehren(svc.eigene_auswertung({"titel": "x", "art": se.SQL, "sql_text":
                               "WITH x AS (UPDATE pacht.vertrag SET aktenzeichen = 'y' RETURNING 1) SELECT * FROM x"}))
            # schreibgeschützt und mit den Rechten von pacht_lesen (Core #6): scheitert an einem von beiden
            self.assertRegex(str(fehler.exception).lower(), "read-only|permission denied")
            leer = svc.ausfuehren(svc.eigene_auswertung({"titel": "x", "art": se.SQL, "sql_text": "SELECT 1 AS a WHERE FALSE"}))
            self.assertEqual(([s.name for s in leer.auswertung.spalten], leer.zeilen), (["a"], []))

            # Speichern, ändern, eindeutiger Titel, Liste
            self.assertTrue(svc.darf_sql())
            id1 = svc.eigene_speichern(gruppiert, "Test")
            id2 = svc.eigene_speichern(sql)
            with self.assertRaisesRegex(ValueError, "gibt es schon"):
                svc.eigene_speichern({**sql, "titel": "stat202 NACH pachtende"})
            with self.assertRaisesRegex(ValueError, "Titel"):
                svc.eigene_speichern({**sql, "titel": " "})
            with self.assertRaises(Exception):
                svc.eigene_speichern({"titel": "STAT202 kaputt", "art": se.SQL, "sql_text": "SELECT gibt_es_nicht"})
            self.assertEqual(svc.eigene_speichern({**gruppiert, "id": id1, "beschreibung": "geändert"}), id1)
            eigene = {a.code: a for a in svc.eigene() if a.titel.startswith("STAT202")}
            self.assertEqual(set(eigene), {f"{se.CODE_PRAEFIX}{id1}", f"{se.CODE_PRAEFIX}{id2}"})
            self.assertEqual(eigene[f"{se.CODE_PRAEFIX}{id1}"].beschreibung, "geändert")
            self.assertEqual(eigene[f"{se.CODE_PRAEFIX}{id1}"].daten["erstellt_von"], "Test")
            with mock.patch.object(svc, "darf_sql", return_value=False):
                with self.assertRaisesRegex(ValueError, "Administration"):
                    svc.eigene_speichern({**sql, "id": id2})
                svc.eigene_speichern({**gruppiert, "id": id1, "beschreibung": "geändert"})  # Baukasten: alle
            # eine Definition mit unbekanntem Feld wird übersprungen, nicht zum Fehler
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.statistik_auswertung (titel, art, definition) VALUES "
                            "('STAT202 alt', 'BAUKASTEN', '{\"abfrage\": {\"objekt\": \"VERTRAG\", \"bedingungen\": "
                            "[{\"feld\": \"gibt_es_nicht\", \"op\": \"in\", \"wert\": [1]}]}}');")
            self.assertNotIn("STAT202 alt", [a.titel for a in svc.eigene()])

            # GeoPackage: Wiederherstellen ersetzt, Zusammenführen ergänzt fehlende Titel – nur Baukasten, kein SQL aus
            # fremden Dateien (Core #6)
            def titel():
                return sorted(d["titel"] for d in svc.eigene_liste() if d["titel"].startswith("STAT202"))

            with tempfile.TemporaryDirectory() as tmp:
                gpkg = Path(tmp) / "eigene.gpkg"
                PachtGeoPackageTransfer(self.db).export_to_gpkg(gpkg)
                svc.eigene_loeschen(id2)
                svc.eigene_speichern({**sql, "titel": "STAT202 später"})
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=False)
                self.assertEqual(titel(), ["STAT202 alt", "STAT202 nach Pachtende", "STAT202 später"])
                PachtGeoPackageTransfer(self.db).import_from_gpkg(gpkg, replace_existing=True)
                self.assertEqual(titel(), ["STAT202 SQL", "STAT202 alt", "STAT202 nach Pachtende"])
                wieder = next(d for d in svc.eigene_liste() if d["id"] == id1)
                self.assertEqual((wieder["definition"]["gruppe"], wieder["beschreibung"]), ("pachtende", "geändert"))
            svc.eigene_speichern({**sql, "titel": "STAT202 nach Restore"})  # Sequenz stimmt
        finally:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.statistik_auswertung WHERE titel LIKE 'STAT202%%';")
            self._testvertrag_entfernen(t)

    def test_14_arbeitsplatz_nur_datenrechte_issue_49(self):
        """Ein Benutzer der Rolle pacht_arbeitsplatz arbeitet ohne Schemarechte; DDL scheitert verständlich."""
        rechte_sql = (ROOT_DIR / "kern" / "pachtkern" / "schema" / "init" / "09_rechte_arbeitsplatz.sql").read_text(encoding="utf-8")
        benutzer, passwort = "kp_test_issue49", "kp_test_issue49"
        leser = "kp_test_lesen"
        gruppen = ("pacht_verwaltung", "pacht_arbeitsplatz", "pacht_lesen")  # Core #9; Reihenfolge fürs Aufräumen
        with self.db.get_cursor() as cur:
            cur.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s);", (list(gruppen),))
            gruppen_vorher = {r["rolname"] for r in cur.fetchall()}
        # setzt auch die Versionsmarken; Laufzeit-DDL vorher, damit die Marken zum Schema passen
        self.repo.update_alkis_filter_schema()
        with self.db.get_cursor(commit=True) as cur:
            cur.execute(rechte_sql)
            cur.execute(f"DROP ROLE IF EXISTS {benutzer};")
            cur.execute(f"CREATE ROLE {benutzer} LOGIN PASSWORD '{passwort}' IN ROLE pacht_arbeitsplatz;")
            cur.execute(f"DROP ROLE IF EXISTS {leser};")
            cur.execute(f"CREATE ROLE {leser} LOGIN PASSWORD '{passwort}' IN ROLE pacht_lesen;")
        try:
            db = DatabaseManager(dataclasses.replace(self.db.config, user=benutzer, password=passwort))
            sd = dok.StammdatenService(db)
            ds = dok.DokumentService(db, sd)
            repo = PachtRepository(db)
            vertrag = self._ohne_dokumente()[0]

            sd.ensure_schema()  # Marke passt -> keine DDL
            self.assertTrue(sd.schema_aktuell())
            self.assertTrue(repo.list_vertraege())
            self.assertTrue(repo.list_alkis_filter_presets())
            preset_id = repo.save_alkis_filter_preset(
                name="UnitTest-Filter-Rechte", combine_mode="AND",
                rules=[{"field": "flurnummer", "operator": "=", "value": "1"}], sql_subset="",
                beschreibung="Issue #49", set_active=False,
            )
            repo.delete_alkis_filter_preset(preset_id)
            doc_id = ds.add_version(vertrag["id"], vs.DOKUMENT_ART, {
                "titel": "Rechtetest", "dateiname": "rechtetest.pdf", "mime_type": "application/pdf",
                "inhalt": b"%PDF-49"})
            self.assertEqual(ds.read_inhalt(doc_id), b"%PDF-49")
            ds.delete_dokument(doc_id)
            self.assertFalse(ds.list_dokumente(vertrag["id"]))
            zf.ZusammenfuehrungService(db).ensure_schema()
            sd.get_einstellung(dok.KEY_ABLAGE)
            # Flächenbearbeitung mit Protokoll (Issue #59) genügt mit Datenrechten
            proto = fp.FlaechenProtokollService(db)
            proto.ensure_schema()
            testflaeche = self._testvertrag_mit_flaeche("RECHTE-59")
            with db.get_cursor() as cur:
                cur.execute("SELECT ST_AsText(ST_Buffer(geom, -0.5)) AS wkt FROM pacht.pacht_flaeche WHERE id = %s;",
                            (testflaeche["flaeche"],))
                kleiner = cur.fetchone()["wkt"]
            proto.geometrie_aendern(testflaeche["flaeche"], kleiner, grund="Rechtetest")
            with db.get_cursor() as cur:
                cur.execute("SELECT bearbeiter FROM pacht.fortfuehrung_historie WHERE pacht_flaeche_id = %s;",
                            (testflaeche["flaeche"],))
                self.assertEqual([r["bearbeiter"] for r in cur.fetchall()], [benutzer])
            with self.assertRaises(DatenbankUpdateErforderlich):
                fp.FlaechenProtokollService(db).ensure_schema(erzwingen=True)
            # Erinnerungen (Issue #84) mit Datenrechten anlegen und erledigen
            aufg = au.AufgabenService(db)
            eid = aufg.speichern({"vertrag_id": testflaeche["vertrag"], "titel": "Rechtetest", "faellig_am": date.today(),
                                  "wiederholung": au.JAEHRLICH})
            aufg.objekte_hinzufuegen(eid, au.PACHTLOS, [testflaeche["flaeche"]])
            aufg.notiz_hinzufuegen(eid, "Rechtetest")
            aufg.erledigen(eid, "ok")
            aufg.set_einstellungen(**{k: v for k, v in aufg.einstellungen().items()})

            # Schemaänderungen bleiben dem Eigentümer vorbehalten – mit verständlicher Meldung
            with self.assertRaises(DatenbankUpdateErforderlich):
                dok.StammdatenService(db).ensure_schema(erzwingen=True)
            with self.assertRaises(DatenbankUpdateErforderlich):
                repo.update_alkis_filter_schema()

            # Abgestufte Rollen (Core #9): geschützte Einstellungen nur mit pacht_verwaltung, unverändert speichern geht
            import psycopg2

            from pachtkern import rechte
            from qgis_plugin.kommunal_pacht.core import parallelbetrieb as pb
            from qgis_plugin.kommunal_pacht.core.db import ist_rechtefehler
            sd.set_dokument_ablage(*sd.dokument_ablage())
            sd.set_sonstige_einstellungen(**{k: v for k, v in sd.sonstige_einstellungen().items()})
            with self.assertRaises(psycopg2.Error) as fehler:
                sd.set_einstellung(dok.KEY_ABLAGE_PFAD, "/umgelenkt")
            self.assertTrue(ist_rechtefehler(fehler.exception))
            self.assertIn("pacht_verwaltung", fehler.exception.diag.message_primary)
            with self.assertRaises(psycopg2.Error):
                sd.save_ersteller({"name": "Rechtetest"})
            self.assertFalse(rechte.darf_verwalten(db))
            self.assertFalse(pb.pruefen(db, []).nur_lesen)
            # nur lesen per Rolle: das Plugin erkennt es beim Verbinden
            nur_lesen = DatabaseManager(dataclasses.replace(self.db.config, user=leser, password=passwort))
            z = pb.pruefen(nur_lesen, [])
            self.assertEqual((z.nur_lesen, z.leserechte, z.kurztext()), (True, True, "nur lesen"))
            self.assertIn("pacht_lesen", z.meldung())
            self.assertTrue(PachtRepository(nur_lesen).list_vertraege())
            with self.assertRaises(psycopg2.Error) as fehler:
                with nur_lesen.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.vertrag SET status = status WHERE false;")
            self.assertTrue(ist_rechtefehler(fehler.exception))
        finally:
            self._testvertrag_entfernen(locals().get("testflaeche"))
            with self.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.alkis_filter_preset WHERE name = 'UnitTest-Filter-Rechte';")
                cur.execute("DELETE FROM pacht.dokument WHERE titel = 'Rechtetest';")
                cur.execute(f"DROP ROLE IF EXISTS {benutzer};")
                cur.execute(f"DROP ROLE IF EXISTS {leser};")
                for g in gruppen:
                    if g not in gruppen_vorher:
                        cur.execute(f"DROP OWNED BY {g}; DROP ROLE {g};")


if __name__ == "__main__":
    unittest.main()
