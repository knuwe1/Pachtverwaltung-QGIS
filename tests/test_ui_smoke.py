# -*- coding: utf-8 -*-
"""
Offscreen-Smoke-Tests des neuen UI (Issue #12): Toolbar/Menü, Navigator- und Detail-Dock,
Signalfluss Auswahl -> Details, Arbeitsmodi und Panel-Registry.

Voraussetzung: laufender PostGIS-Container (localhost:55432) und QGIS-Python-Bindings.
Ausführen:  QT_QPA_PLATFORM=offscreen python3 -m unittest tests.test_ui_smoke -v
"""

import contextlib
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Testdaten sollen keine Vorgänge in der Arbeitsdatenbank hinterlassen (Vorgangstests schalten sie gezielt ein)
os.environ["KOMMUNAL_PACHT_VORGANG"] = "aus"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tests import testdatenbank  # noqa: E402

testdatenbank.bereitstellen()  # gegen eine Kopie der Datenbank, nie gegen die echte (Issue #256)

from qgis.core import QgsApplication  # noqa: E402
from qgis.gui import QgsMapCanvas  # noqa: E402
from qgis.PyQt.QtCore import QCoreApplication, QSettings, Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow, QToolBar  # noqa: E402

_APP = None


def _app():
    global _APP
    if _APP is None:
        QCoreApplication.setOrganizationName("KommunalPachtTest")
        QCoreApplication.setApplicationName("UiSmoke")
        # eigene, frische Authentifizierungsdatenbank (#446) mit festem Master-Passwort: kein Dialog, kein Profil
        import tempfile

        os.environ["QGIS_AUTH_DB_DIR_PATH"] = tempfile.mkdtemp(prefix="pacht_auth_") + os.sep
        _APP = QgsApplication([], True)
        _APP.initQgis()
        QgsApplication.authManager().setMasterPassword("nur-fuer-tests", True)
    return _APP


def _klartext(html_text: str) -> str:
    """Sichtbarer Text eines Rich-Texts."""
    from qgis.PyQt.QtGui import QTextDocument

    doc = QTextDocument()
    doc.setHtml(html_text)
    return doc.toPlainText()


class _Bar:
    def __init__(self):
        self.messages = []

    def _push(self, title, text):
        self.messages.append((title, text))

    pushInfo = pushSuccess = pushWarning = pushCritical = _push


class DummyIface:
    def __init__(self):
        self.mw = QMainWindow()
        self.canvas = QgsMapCanvas(self.mw)
        self.mw.setCentralWidget(self.canvas)
        self.mw.resize(1600, 1000)
        self.bar = _Bar()

    def mainWindow(self):
        return self.mw

    def mapCanvas(self):
        return self.canvas

    def messageBar(self):
        return self.bar

    def activeLayer(self):
        return None

    def addToolBar(self, name):
        tb = QToolBar(name, self.mw)
        self.mw.addToolBar(tb)
        return tb

    def addDockWidget(self, area, dock):
        self.mw.addDockWidget(area, dock)

    def removeDockWidget(self, dock):
        self.mw.removeDockWidget(dock)


def DOK_FILTER():
    from qgis_plugin.kommunal_pacht.ui.panels.vertraege_panel import DOK_FILTER as f

    return f


@contextlib.contextmanager
def vorgaenge_erfassen(db):
    """Vorgänge für einen Testabschnitt erfassen (sonst abgeschaltet) und die dabei entstandenen Einträge danach im
    Pflegemodus wieder entfernen."""
    vorher = os.environ.pop("KOMMUNAL_PACHT_VORGANG", None)
    with db.get_cursor() as cur:
        cur.execute("SELECT COALESCE((SELECT MAX(id) FROM pacht.vorgang), 0) AS v, "
                    "COALESCE((SELECT MAX(id) FROM pacht.vorgang_aktion), 0) AS a;")
        start = dict(cur.fetchone())
    try:
        yield
    finally:
        if vorher is not None:
            os.environ["KOMMUNAL_PACHT_VORGANG"] = vorher
        with db.get_cursor(commit=True) as cur:
            cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
            cur.execute("DELETE FROM pacht.vorgang_aktion WHERE id > %s;", (start["a"],))
            cur.execute("DELETE FROM pacht.vorgang g WHERE g.id > %s AND NOT EXISTS "
                        "(SELECT 1 FROM pacht.vorgang_aktion a WHERE a.vorgang_id = g.id);", (start["v"],))


class UiSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _app()
        QSettings().clear()
        from qgis_plugin.kommunal_pacht.core.db import DatabaseManager
        from qgis_plugin.kommunal_pacht.ui.controller import PachtUiController

        testdatenbank.pruefen(DatabaseManager())

        cls.iface = DummyIface()
        cls._stichtage = cls._stichtage_lesen()  # der Controller speichert monatlich Stichtagswerte (Issue #202)
        cls._vorgang_start = cls._vorgang_stand()
        cls.ctrl = PachtUiController(cls.iface, cls.iface.mw)
        cls.ctrl.init_gui()
        cls.ctrl.toggle_navigator(True)
        cls.iface.mw.show()
        _APP.processEvents()

    @staticmethod
    def _stichtage_lesen():
        from qgis_plugin.kommunal_pacht.core.db import DatabaseManager

        with DatabaseManager().get_cursor() as cur:
            cur.execute("SELECT to_regclass('pacht.statistik_stichtag') IS NOT NULL AS da;")
            if not cur.fetchone()["da"]:
                return []
            cur.execute("SELECT DISTINCT stichtag FROM pacht.statistik_stichtag;")
            return [r["stichtag"] for r in cur.fetchall()]

    @staticmethod
    def _vorgang_stand():
        """Höchste IDs der Vorgänge vor dem Testlauf (None: noch keine Vorgänge)."""
        from qgis_plugin.kommunal_pacht.core.db import DatabaseManager

        with DatabaseManager().get_cursor() as cur:
            cur.execute("SELECT to_regclass('pacht.vorgang_aktion') IS NOT NULL AS da;")
            if not cur.fetchone()["da"]:
                return None
            cur.execute("SELECT COALESCE((SELECT MAX(id) FROM pacht.vorgang), 0) AS v, "
                        "COALESCE((SELECT MAX(id) FROM pacht.vorgang_aktion), 0) AS a;")
            return dict(cur.fetchone())

    @classmethod
    def tearDownClass(cls):
        # Stichtage, die erst dieser Testlauf gespeichert hat, wieder entfernen
        with cls.ctrl.ctx.db.get_cursor(commit=True) as cur:
            cur.execute("DELETE FROM pacht.statistik_stichtag WHERE NOT (stichtag = ANY(%s::date[]));",
                        (cls._stichtage,))
            # Vorgangseinträge aus QGIS-Layerbearbeitungen der Tests (deren Verbindungen gehen am Plugin vorbei und
            # erfassen trotz KOMMUNAL_PACHT_VORGANG=aus) und dadurch eröffnete leere Vorgänge entfernen
            start = cls._vorgang_start
            cur.execute("SELECT to_regclass('pacht.vorgang_aktion') IS NOT NULL AS da;")
            if cur.fetchone()["da"]:
                start = start or {"v": 0, "a": 0}
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE id > %s AND quelle = 'QGIS (Kartenbearbeitung)';",
                            (start["a"],))
                cur.execute("DELETE FROM pacht.vorgang g WHERE g.id > %s AND NOT EXISTS "
                            "(SELECT 1 FROM pacht.vorgang_aktion a WHERE a.vorgang_id = g.id);", (start["v"],))
        cls.ctrl.unload()
        cls.iface.mw.close()

    def setUp(self):
        from pachtkern.gliederung import GliederungService

        db = self.ctrl.ctx.db
        GliederungService(db).ensure_schema()
        with db.get_cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS m FROM pacht.teilflaeche;")
            self._teilflaeche_max = cur.fetchone()["m"]

    def tearDown(self):
        # Gliederungen, die ein Test auf echten Flurstücken entstehen lässt, wieder entfernen (Issue #90)
        with self.ctrl.ctx.db.get_cursor(commit=True) as cur:
            cur.execute("DELETE FROM pacht.teilflaeche WHERE id > %s;", (self._teilflaeche_max,))

    def test_01_toolbar_menu_and_actions(self):
        self.assertIsNotNone(self.ctrl.toolbar)
        self.assertIsNotNone(self.ctrl.menu)
        for aid in ("picker", "pick_selection", "new_vertrag", "edit_vertrag", "excel_import",
                    "gpkg_transfer", "fortfuehrung", "db_setup", "load_layers", "data_mode", "add_flaeche",
                    "lageplan", "stammdaten", "vertragsscan", "merge_vertraege", "edit_flaeche", "dokument_neu",
                    "flaeche_beenden", "flaeche_reaktivieren", "flaeche_loeschen", "flaeche_verschmelzen"):
            self.assertIsNotNone(self.ctrl.actions.get(aid), aid)
        menu_texts = [a.text() for a in self.ctrl.menue_aktionen()]
        self.assertIn("Import aus Excel/ODS/CSV …", menu_texts)

    def test_01c_menue_gegliedert(self):
        """Menü „Pachtverwaltung“: zwei Ebenen – oben die Anzeige-Schalter, Statistik und die Untermenüs; jede Aktion
        (außer der Suche, die nur per Tastenkürzel gilt) genau einmal; keine Untermenüs in den Untermenüs."""
        oben = [a for a in self.ctrl.menu.actions() if not a.isSeparator()]
        self.assertEqual([a.text() for a in oben if a.menu()],
                         ["Verträge", "Pachtflächen", "Karte", "Aufgaben", "Kataster (ALKIS)", "Daten", "System",
                          "Hilfe"])
        self.assertEqual([a.objectName() for a in oben if not a.menu()],
                         ["kommunal_pacht_toggle_navigator", "kommunal_pacht_toggle_detail", "kommunal_pacht_data_mode",
                          "kommunal_pacht_statistik"])
        self.assertLessEqual(len(oben), 14)
        for a in oben:
            if a.menu():
                self.assertFalse(any(u.menu() for u in a.menu().actions()), a.text())
                self.assertFalse(a.icon().isNull(), a.text())
        im_menue = self.ctrl.menue_aktionen()
        self.assertEqual(len(im_menue), len(set(im_menue)))
        fehlen = [aid for aid, act in self.ctrl.actions.all().items() if act not in im_menue and aid != "focus_search"]
        self.assertEqual(fehlen, [])
        vertraege = next(a.menu() for a in oben if a.text() == "Verträge")
        self.assertEqual(vertraege.actions()[0], self.ctrl.actions.get("new_vertrag"))

    def test_01b_eigene_icons_feldlinie(self):
        """Alle Aktionen und Tabs nutzen die eigenen Icons (Set „Feldlinie“) und diese sind gültige SVGs."""
        from qgis.PyQt.QtSvg import QSvgRenderer

        from qgis_plugin.kommunal_pacht.ui.framework.actions import ICON_DIR

        svgs = sorted(ICON_DIR.glob("*.svg"))
        self.assertEqual(len(svgs), 55)
        for svg in svgs:
            self.assertTrue(QSvgRenderer(str(svg)).isValid(), svg.name)
        ohne = [aid for aid, act in self.ctrl.actions.all().items()
                if act.icon().isNull() and aid not in ("reset_layout", "focus_search")]
        self.assertEqual(ohne, [])
        for tabs in (self.ctrl.navigator.tabs, self.ctrl.detail.tabs):
            for panel in tabs.panels:
                self.assertTrue((ICON_DIR / f"{panel.icon_name}.svg").is_file(), panel.panel_id)
                self.assertFalse(panel.icon().isNull(), panel.panel_id)

    def test_01d_warnung_bei_eigentuemer_konto_issue_444(self):
        """Superuser oder Eigentümer des Schemas: einmal je Sitzung eine Warnung, eine Arbeitsplatz-Rolle nicht."""
        from unittest import mock

        with self.ctrl.ctx.db.get_cursor() as cur:
            cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user;")
            superuser = cur.fetchone()["rolsuper"]
        self.ctrl.__dict__.pop("_gemeldet", None)
        with mock.patch.object(self.ctrl.ctx, "message") as melden:
            self.ctrl._konto_pruefen()
            self.ctrl._konto_pruefen()
        if superuser:
            self.assertEqual(melden.call_count, 1)
            self.assertIn("Superuser", melden.call_args.args[1])
            self.assertEqual(melden.call_args.args[2], "warning")
        with mock.patch.object(self.ctrl.ctx, "message") as melden, self.ctrl.ctx.db.get_cursor() as cur:
            cur.execute("SET LOCAL ROLE pacht_arbeitsplatz;")
            with mock.patch.object(self.ctrl.ctx.db, "get_cursor", return_value=contextlib.nullcontext(cur)):
                self.ctrl.__dict__.pop("_gemeldet", None)
                self.ctrl._konto_pruefen()
            cur.execute("RESET ROLE;")
        self.assertEqual(melden.call_count, 0, "persönliche Arbeitsplatz-Anmeldung: keine Warnung")

    def test_02_docks_and_tabs_from_registry(self):
        nav_ids = [p.panel_id for p in self.ctrl.navigator.tabs.panels]
        det_ids = [p.panel_id for p in self.ctrl.detail.tabs.panels]
        self.assertEqual(nav_ids, ["vertraege", "paechter", "flurstuecke", "aufgaben"])
        self.assertEqual(det_ids, ["uebersicht", "flaechen", "dokumente", "vorgang", "vertrag_aufgaben"])
        self.assertTrue(self.ctrl.ctx.connected, "PostGIS-Container muss laufen")

    def test_03_selection_flows_into_detail(self):
        self.ctrl.navigator.tabs.show_panel("vertraege")
        panel = self.ctrl.navigator.tabs.panel("vertraege")
        panel.refresh()
        self.assertGreater(panel.table.rowCount(), 0)
        v = self.ctrl.ctx.current_vertrag
        self.assertIsNotNone(v)
        self.assertIn(v["vertragsnummer"], self.ctrl.detail.lbl_head.text())
        self.assertTrue(self.ctrl.actions.get("edit_vertrag").isEnabled())
        uebersicht = self.ctrl.detail.tabs.panel("uebersicht")
        self.assertEqual(uebersicht.labels["vertragsnummer"].text(), v["vertragsnummer"])

    def test_04_show_vertrag_resets_filters(self):
        panel = self.ctrl.navigator.tabs.panel("vertraege")
        all_v = self.ctrl.ctx.repo.list_vertraege()
        target = all_v[-1]
        panel.ed_search.setText("§§§_kein_treffer_§§§")
        panel.refresh()
        self.assertEqual(panel.table.rowCount(), 0)
        self.ctrl.ctx.show_vertrag_requested.emit(int(target["id"]), None)
        self.assertEqual(panel.ed_search.text(), "")
        self.assertEqual(self.ctrl.ctx.current_vertrag["id"], target["id"])

    def test_05_flaechen_preferred_selection(self):
        repo = self.ctrl.ctx.repo
        for v in repo.list_vertraege():
            fl = repo.list_flaechen_for_vertrag(v["id"])
            if len(fl) > 1:
                want = fl[-1]["pacht_flaeche_id"]
                self.ctrl.ctx.show_vertrag_requested.emit(int(v["id"]), int(want))
                self.assertEqual(self.ctrl.ctx.current_flaeche["pacht_flaeche_id"], want)
                return
        self.skipTest("Kein Vertrag mit mehreren Pachtflächen vorhanden")

    def test_06_data_mode_shows_more_columns(self):
        table = self.ctrl.navigator.tabs.panel("vertraege").table
        self.ctrl.set_data_mode(False)
        hidden_map = sum(table.isColumnHidden(i) for i in range(table.columnCount()))
        self.ctrl.set_data_mode(True)
        hidden_data = sum(table.isColumnHidden(i) for i in range(table.columnCount()))
        self.assertGreater(hidden_map, hidden_data)
        self.assertTrue(self.ctrl.detail.isVisible())
        self.ctrl.set_data_mode(False)

    def test_07_other_tabs_refresh_without_error(self):
        for pid in ("paechter", "flurstuecke", "aufgaben"):
            self.ctrl.navigator.tabs.show_panel(pid)
            self.ctrl.navigator.tabs.panel(pid).refresh()
        self.assertGreater(self.ctrl.navigator.tabs.panel("paechter").tbl.rowCount(), 0)
        self.ctrl.detail.tabs.panel("vorgang").refresh()

    def test_08_paechter_statusfilter_and_kennzahlen(self):
        panel = self.ctrl.navigator.tabs.panel("paechter")
        self.ctrl.navigator.tabs.show_panel("paechter")
        panel.refresh()
        row = panel.tbl.find_row(lambda p: any(v["paechter_id"] == p["id"] for v in panel._vertraege))
        self.assertGreaterEqual(row, 0)
        panel.tbl.selectRow(row)
        panel.cb_status.setCurrentIndex(0)
        n_alle = panel.tbl_v.topLevelItemCount()
        self.assertGreater(n_alle, 0)
        self.assertGreater(panel.tbl_k.rowCount(), 0)
        self.assertIn("Kennzahlen", panel.lbl_k.text())
        self.assertGreater(panel.cb_status.findData("RUHEND"), 0)
        for i in range(1, panel.cb_status.count()):
            panel.cb_status.setCurrentIndex(i)
            st = panel.cb_status.currentData()
            for zeile in panel.tbl_v.vertrag_zeilen():
                self.assertEqual(zeile.data(0, Qt.UserRole)["status"], st)
            self.assertLessEqual(panel.tbl_v.topLevelItemCount(), n_alle)
        panel.cb_status.setCurrentIndex(0)

    def test_09_lageplan_end_to_end_issue_17(self):
        """
        Lageplan erzeugen, als Dokument speichern und anzeigen. ALKIS-Flurstücke immer und ungefiltert,
        Zusatzlayer aus den Stammdaten, Pachtflächen (bzw. laut Einstellung Flurstücke) rot umrandet, Schriftfeld
        mit Los-Bezeichnung und Fläche bzw. Flurstücksnummer ohne Kennzeichen.
        """
        from datetime import date

        from qgis.core import QgsLayoutItemLabel, QgsLayoutItemMap, QgsProject

        from qgis_plugin.kommunal_pacht.core import lageplan as lp
        from qgis_plugin.kommunal_pacht.ui.lageplan_dialog import LageplanDialog
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        ok, msg = lm.load_all_layers()
        self.assertTrue(ok, msg)
        zusatz_vorher = lp.lese_zusatzlayer(ctx.stammdaten)
        lm.apply_alkis_filter("\"eigentuemer_alkis\" ILIKE '%Gemeinde%'")
        ersteller_id = ctx.stammdaten.save_ersteller({"name": "Smoke Test", "dienststelle": "QA"})
        # nur Verträge ohne Dokumente: das Erzeugen ersetzt vorhandene Lagepläne
        v = next(v for v in ctx.repo.list_vertraege() if not v["dokumente"]
                 and any(f["anzahl_flurstuecke"] for f in ctx.repo.list_flaechen_for_vertrag(v["id"])))
        try:
            dlg = StammdatenDialog(ctx.stammdaten)
            self.assertIsNotNone(dlg.seite("Ersteller"))
            self.assertIsNotNone(dlg.seite("Dokumentablage"))
            self.assertIn("Texterkennung", dlg.seite("Texterkennung").lbl.text())
            # Stammdaten-Seite „Lageplan“: Pachtflächen-Layer als Zusatzlayer festlegen (+ ein fehlender Layer)
            seite = dlg.seite("Lageplan")
            namen = [seite.liste.item(i).data(Qt.UserRole) for i in range(seite.liste.count())]
            self.assertNotIn(lm.LAYER_ALKIS_AKTUELL, namen)
            seite.liste.item(namen.index(lm.LAYER_PACHT_FLAECHEN)).setCheckState(Qt.Checked)
            seite._fehlend = ["Gibt es nicht"]
            dlg._accept()
            self.assertEqual(lp.lese_zusatzlayer(ctx.stammdaten), [lm.LAYER_PACHT_FLAECHEN, "Gibt es nicht"])

            dlg = LageplanDialog(ctx, v, QgsProject.instance())
            self.assertEqual(dlg.fehlende_layer, ["Gibt es nicht"])
            self.assertIn("Gibt es nicht", dlg.lbl_hinweis.text())
            idx = dlg.cb_ersteller.findText("Smoke Test (QA)")
            self.assertGreaterEqual(idx, 0)
            dlg.cb_ersteller.setCurrentIndex(idx)
            self.assertTrue(dlg.buttons.button(dlg.buttons.Ok).isEnabled())
            dlg._erzeugen()
            self.assertGreater(len(dlg.erzeugt), 0)
            svg = dlg.erzeugt[0]["inhalt"]
            self.assertIn(b"<svg", svg[:500])
            self.assertIn(v["vertragsnummer"].encode(), svg)
            self.assertIn(b"#dc1414", svg)                         # rote Umrandung der Pachtflächen
            # Standard: Umriss und Textblock nach Pachtflächen – Los-Bezeichnung und Fläche
            self.assertEqual(dlg.generator.inhalt, lp.lese_inhalt(ctx.db))
            if dlg.generator.inhalt == lp.PACHTFLAECHEN:
                lose = lp.lade_pachtflaechen(ctx.db, v["id"])
                auf_blatt = [lo for lo in lose if lo["id"] in dlg.erzeugt[0]["metadaten"]["pachtflaechen"]]
                self.assertTrue(auf_blatt)
                m2 = lp.fmt_flaeche_m2(auf_blatt[0]["flaeche_m2"]).replace(" ", "\u00a0")
                self.assertIn(f"Fläche:\u00a0{m2}".encode(), svg)
                self.assertEqual(dlg.erzeugt[0]["metadaten"]["layer"],
                                 ["Pachtflächen des Pachtvertrags", lm.LAYER_PACHT_FLAECHEN, lm.LAYER_ALKIS_AKTUELL])
                self.assertEqual(dlg.erzeugt[0]["metadaten"]["inhalt"], lp.PACHTFLAECHEN)
                self.assertTrue(set(dlg.erzeugt[0]["metadaten"]["pachtflaechen"]) <= {lo["id"] for lo in lose})
            # Einstellung „Flurstücke“: Flurstücksnummern im Textblock, Gliederung (#90) unter dem roten Rahmen
            gen = lp.LageplanGenerator(ctx.db, ctx.dokumente, QgsProject.instance(), inhalt=lp.FLURSTUECKE)
            flst, blaetter = gen.plane(v["id"])
            gen.layers = gen.druck_layer(flst, v["id"])
            gegliedert = bool(ctx.gliederung.lageplan_teilflaechen(v["id"]))
            self.assertEqual([l.name() for l in gen.layers],
                             ["Flurstücke des Pachtvertrags"]
                             + (["Gliederung der Vertragsflurstücke"] if gegliedert else [])
                             + [lm.LAYER_ALKIS_AKTUELL])
            layout = gen.build_layout(v, blaetter[0], [flst[i] for i in blaetter[0].indizes], "", date(2026, 1, 1), 1, 1)
            texte = "\n".join(i.text() for i in layout.items() if isinstance(i, QgsLayoutItemLabel))
            self.assertIn(f"Flst. {lp.flurstueck_nr(flst[0])}", texte)
            self.assertNotIn(f"({flst[0]['gemarkungsnummer']})", texte)   # Gemarkung ohne Nummer
            # Übersichtsfenster unten links (Issue #261): Gemarkungsumriss und rote Marker, ohne Text
            karten = {i.id(): i for i in layout.items() if isinstance(i, QgsLayoutItemMap)}
            if gen._uebersicht_mm:
                ue = karten["uebersicht"]
                self.assertEqual([l.name() for l in ue.layers()], ["Lage (Übersicht)", "Gemarkung (Übersicht)"])
                self.assertEqual(ue.layers()[0].featureCount(), len(blaetter[0].indizes))
                self.assertGreater(ue.layers()[1].featureCount(), 0)
                pos = ue.positionWithUnits()
                self.assertAlmostEqual(pos.x(), lp.RAND_MM + lp.UEBERSICHT_PAD_MM, places=3)
                for lbl in (i for i in layout.items() if isinstance(i, QgsLayoutItemLabel)):
                    self.assertGreaterEqual(lbl.positionWithUnits().x(), ue.positionWithUnits().x() + ue.rect().width())
            ohne = lp.LageplanGenerator(ctx.db, ctx.dokumente, QgsProject.instance(), inhalt=lp.FLURSTUECKE,
                                        uebersicht=False)
            o_flst, o_blaetter = ohne.plane(v["id"])
            ohne.layers = ohne.druck_layer(o_flst, v["id"])
            o_layout = ohne.build_layout(v, o_blaetter[0], [o_flst[i] for i in o_blaetter[0].indizes], "",
                                         date(2026, 1, 1), 1, 1)
            self.assertNotIn("uebersicht", [i.id() for i in o_layout.items() if isinstance(i, QgsLayoutItemMap)])
            # ALKIS im Druck ungefiltert, Projekt-Layer behält seinen Filter
            self.assertEqual(dlg.generator.layers[-1].subsetString(), "")
            self.assertIn("Gemeinde", lm.get_layer(lm.LAYER_ALKIS_AKTUELL).subsetString())

            ctx.show_vertrag_requested.emit(int(v["id"]), None)
            panel = self.ctrl.detail.tabs.panel("dokumente")
            panel.refresh()
            self.assertEqual(panel.tbl.rowCount(), len(dlg.erzeugt))
            self.assertEqual(ctx.dokumente.read_inhalt(panel.tbl.item(0, 0).data(Qt.UserRole)["id"]), svg)
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE vertrag_id = %s AND ersteller = 'Smoke Test, QA';",
                            (v["id"],))
                cur.execute("DELETE FROM pacht.ersteller WHERE id = %s;", (ersteller_id,))
            lp.speichere_zusatzlayer(ctx.stammdaten, zusatz_vorher)
            lm.apply_alkis_filter("")

    def test_11_vertragsscan_end_to_end_issue_22(self):
        """PDF erzeugen, auslesen, neuen Vertrag (ENTWURF) mit neuem Pächter anlegen, zweite Version zuordnen."""
        import tempfile
        from pathlib import Path

        from pachtkern import pdf_lesen
        from qgis_plugin.kommunal_pacht.ui.vertragsscan_dialog import VertragsscanDialog
        from tests.vertragsscan_pdf import erzeuge_pdf

        status = pdf_lesen.ocr_status()
        if not status["kann_lesen"]:
            self.skipTest("Kein PDF-Werkzeug (pypdfium2/GDAL-PDF) verfügbar")
        # mit Texterkennung: reiner Scan; sonst PDF mit Textebene
        als_scan = status["kann_ocr"]
        if not als_scan and not (status["pdfium"] or status["pdftotext"]):
            self.skipTest("Weder Texterkennung noch Textebenen-Leser verfügbar")
        ctx = self.ctrl.ctx
        text = (Path(__file__).parent / "fixtures" / "vertragsscan" / "landpacht_blockform.txt").read_text(encoding="utf-8")
        text = text.replace("LP-2019-014", "UISCAN-2019-014").replace("Karl Beispiel", "Karla Uiscantest")
        # Flurstücke aus dem Testbestand (testdatenbank.py), damit die Zuordnung in jeder Testkopie gelingt
        text = (text.replace("Gemarkung Musterstadt, Flur 0:", f"Gemarkung Musterstadt-Nord, Flur {testdatenbank.TESTFLUR}:")
                .replace("Flurstück Nr. 412/1 mit 0,8512 ha", "Flurstück Nr. 905 mit 1,2000 ha")
                .replace("Flurstücke 1424 und 5352", "Flurstücke 906 und 907"))
        with tempfile.TemporaryDirectory() as tmp:
            pdf = erzeuge_pdf(Path(tmp) / "scan.pdf", [text], als_scan=als_scan, unterschriften={"paechter"})
            try:
                dlg = VertragsscanDialog(ctx, ctx.vertragsscan, str(pdf))
                self.assertIsNotNone(dlg.analyse)
                self.assertEqual(dlg.ed_nr.text(), "UISCAN-2019-014")
                self.assertTrue(dlg.rb_neu.isChecked())
                self.assertEqual(dlg.dt_beginn.date().toString("dd.MM.yyyy"), "01.10.2019")
                self.assertEqual(dlg.cb_zahlung.currentText(), "JAEHRLICH")
                self.assertAlmostEqual(dlg.sp_zins.value(), 345.5)
                self.assertEqual(dlg.tbl_flst.rowCount(), 3)
                self.assertIsNotNone(dlg.tbl_flst.cellWidget(0, 1).currentData())
                if als_scan:
                    self.assertTrue(dlg.chk_u_paechter.isChecked())
                    self.assertFalse(dlg.chk_u_verpaechter.isChecked())
                dlg.rb_p_neu.setChecked(True)
                self.assertEqual(dlg.ed_p["nachname_oder_firma"].text(), "Uiscantest")
                dlg.ed_p["partei_nr"].setText("UISCAN-P-1")
                dlg._uebernehmen()
                self.assertEqual(dlg.result(), dlg.Accepted)
                vid = dlg.ergebnis_vertrag_id
                v = ctx.vertragsscan.lade_vertrag(vid)
                self.assertEqual((v["status"], v["vertragsnummer"]), ("ENTWURF", "UISCAN-2019-014"))
                self.assertEqual(len(ctx.repo.list_flaechen_for_vertrag(vid)), 3)
                meta = ctx.dokumente.list_dokumente(vid)[0]["metadaten"]
                self.assertEqual(meta["bestaetigt"]["vertragsnummer"], "UISCAN-2019-014")
                self.assertEqual(meta["erkennung"]["pachtbeginn"]["wert"], "2019-10-01")

                # zweiter Scan desselben Vertrags: Vorschlag „gleiche Vertragsnummer“ -> Zuordnung als Version 2
                dlg2 = VertragsscanDialog(ctx, ctx.vertragsscan, str(pdf))
                self.assertTrue(dlg2.rb_bestehend.isChecked())
                self.assertEqual(dlg2.cb_vertrag.currentData(), vid)
                dlg2._uebernehmen()
                docs = sorted(ctx.dokumente.list_dokumente(vid), key=lambda d: d["version"])
                self.assertEqual([(d["version"], d["ist_aktiv"]) for d in docs], [(1, False), (2, True)])

                # Dokumente-Tab: ältere Version ausgeblendet, einblendbar und aktivierbar
                ctx.show_vertrag_requested.emit(int(vid), None)
                panel = self.ctrl.detail.tabs.panel("dokumente")
                panel.chk_versionen.setChecked(False)
                panel.refresh()
                self.assertEqual(panel.tbl.rowCount(), 1)
                self.assertIn("ausgeblendet", panel.lbl.text())
                panel.chk_versionen.setChecked(True)
                self.assertEqual(panel.tbl.rowCount(), 2)
                r = panel.tbl.find_row(lambda d: d["version"] == 1)
                panel.tbl.selectRow(r)
                self.assertTrue(panel.act_aktiv.isEnabled())
                panel.activate_selected()
                aktiv = [d["version"] for d in ctx.dokumente.list_dokumente(vid) if d["ist_aktiv"]]
                self.assertEqual(aktiv, [1])
            finally:
                panel = self.ctrl.detail.tabs.panel("dokumente")
                panel.chk_versionen.setChecked(False)
                with ctx.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer = 'UISCAN-2019-014';")
                    cur.execute("DELETE FROM pacht.partei WHERE partei_nr = 'UISCAN-P-1';")

    def test_11b_dokumentenordner_verarbeiten(self):
        """Dokumentenordner: Ordnerwahl prüft noch nicht; die Prüfung lässt sich abbrechen und ändert nichts;
        klassifiziert sind Pachtvertrag mit neuem Pächter (neuer Vertrag),
        zweites Exemplar, Pachtvertrag und Schreiben zu einem bestehenden Vertrag; liegen bleiben Unklares, ein
        Vertrag auf einem schon verpachteten Flurstück und Nicht-PDFs. Durchführen legt an, verschiebt, protokolliert."""
        import tempfile
        from pathlib import Path
        from unittest import mock

        from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox

        from pachtkern import ordner_import as oi
        from pachtkern import pdf_lesen
        from qgis_plugin.kommunal_pacht.ui.ordner_import_dialog import OrdnerImportDialog
        from tests.vertragsscan_pdf import erzeuge_pdf

        status = pdf_lesen.ocr_status()
        if not (status["pdfium"] or status["pdftotext"]):
            self.skipTest("Kein Leser für PDF-Textebenen verfügbar")
        ctx = self.ctrl.ctx
        self.assertIn(self.ctrl.actions.get("ordner_import"), self.ctrl.menue_aktionen())
        with ctx.db.get_cursor() as cur:
            cur.execute("""
                SELECT f.gml_id, f.flurstuecksnummer_kurz AS nr FROM public.v_alkis_flurstuecke_aktuell f
                WHERE NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                  AND (SELECT COUNT(*) FROM public.v_alkis_flurstuecke_aktuell g
                       WHERE g.zaehler = f.zaehler AND g.nenner IS NOT DISTINCT FROM f.nenner) = 1
                ORDER BY f.ogc_fid LIMIT 2;""")
            frei = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT COUNT(*) AS n FROM pacht.vertrag;")
            vertraege_vorher = cur.fetchone()["n"]
        if len(frei) < 2:
            self.skipTest("Zu wenige freie Flurstücke mit eindeutiger Nummer")
        muster = (Path(__file__).parent / "fixtures" / "vertragsscan" / "landpacht_blockform.txt").read_text(encoding="utf-8")
        muster = muster.replace("Flurstücke 1424 und 5352\n", "")

        def vertrag(nummer, name, flst):
            return (muster.replace("LP-2019-014", nummer).replace("Karl Beispiel", name)
                    .replace("Betriebsnummer: 09 999 0123\n", "")
                    .replace("Flurstück Nr. 412/1 mit 0,8512 ha", f"Flurstück Nr. {flst} mit 0,1 ha"))

        bestand, partei = None, None
        try:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname) "
                            "VALUES ('OITEST-P', 'Ordnerbestand', 'Bernd') RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('OITEST-B', %s, '2020-01-01') RETURNING id;", (partei,))
                bestand = cur.fetchone()["id"]
            ctx.repo.create_pacht_flaeche_from_alkis(bestand, "OITEST Los", "ACKER", 400.0, [frei[1]["gml_id"]])
            with tempfile.TemporaryDirectory() as tmp:
                ordner = Path(tmp) / "Eingang"
                (ordner / "unter").mkdir(parents=True)
                erzeuge_pdf(ordner / "unter" / "vertrag_neu.pdf", [vertrag("OI-2019-014", "Karla Ordnertest", frei[0]["nr"])])
                erzeuge_pdf(ordner / "vertrag_neu.pdf",        # gleicher Dateiname wie im Unterordner
                            [vertrag("OI-2019-014", "Karla Ordnertest", frei[0]["nr"]) + "\nZweitschrift"])
                erzeuge_pdf(ordner / "bestand_vertrag.pdf", [vertrag("OI-ALT-7", "Bernd Ordnerbestand", frei[1]["nr"])])
                erzeuge_pdf(ordner / "schreiben.pdf", [
                    f"Rathaus, Liegenschaften\n\nBetreff: Ihre Pachtfläche Flurstück Nr. {frei[1]['nr']}\n\n"
                    "Sehr geehrter Herr Ordnerbestand,\nwir bitten um Rückschnitt der Hecke bis zum 31.03.\n\n"
                    "Mit freundlichen Grüßen"])
                erzeuge_pdf(ordner / "unklar.pdf", ["Allgemeine Mitteilung ohne Bezug zu einer Fläche. " * 3])
                erzeuge_pdf(ordner / "fremd.pdf", [vertrag("OI-2021-099", "Paula Ordnerfremd", frei[1]["nr"])])
                (ordner / "notiz.txt").write_text("kein PDF", encoding="utf-8")

                # 0. Ordner wählen prüft noch nicht – erst der Knopf „Prüfen“
                dlg = OrdnerImportDialog(ctx)
                self.assertFalse(dlg.btn_pruefen.isEnabled())
                with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(ordner)), \
                        mock.patch.object(dlg.dienst, "pruefen") as pruefung:
                    self.assertEqual(dlg.ordner_waehlen(), str(ordner))
                    pruefung.assert_not_called()
                self.assertEqual(dlg.ed_ordner.text(), str(ordner))
                self.assertIsNone(dlg.plan)
                self.assertIn("Noch nicht geprüft", dlg.lbl.text())
                self.assertTrue(dlg.btn_pruefen.isEnabled())
                self.assertEqual(dlg.btn_pruefen.text(), "Prüfen")
                self.assertTrue(dlg.balken.isHidden())
                self.assertFalse(dlg.btn_durchfuehren.isEnabled())

                # 0b. Abbrechen während der Prüfung: kontrolliertes Ende, Teilergebnis, kein Durchführen
                echt = ctx.vertragsscan.analysiere
                gesehen = []

                def analysiere(pfad, **kw):
                    gesehen.append(Path(pfad).name)
                    # während des Laufs: Fortschritt sichtbar, Knopf heißt „Abbrechen“, Eingaben gesperrt
                    self.assertEqual(dlg.btn_pruefen.text(), "Abbrechen")
                    self.assertFalse(dlg.balken.isHidden())
                    self.assertFalse(dlg.ed_ordner.isEnabled())
                    self.assertFalse(dlg.btn_durchfuehren.isEnabled())
                    if len(gesehen) == 2:
                        dlg.pruefen_oder_abbrechen()      # Klick auf „Abbrechen“ in der zweiten Datei
                        self.assertFalse(dlg.btn_pruefen.isEnabled())
                    return echt(pfad, **kw)

                with mock.patch.object(ctx.vertragsscan, "analysiere", side_effect=analysiere):
                    teil = dlg.pruefen()
                self.assertTrue(teil.abgebrochen)
                self.assertEqual(len(gesehen), 2)                      # nach der zweiten Datei ist Schluss
                self.assertEqual(len(teil.dokumente), 1)               # die abgebrochene Datei zählt nicht
                self.assertIn("abgebrochen", dlg.lbl.text())
                self.assertEqual(dlg.btn_pruefen.text(), "Prüfen")
                self.assertTrue(dlg.balken.isHidden() and dlg.ed_ordner.isEnabled())
                self.assertFalse(dlg.btn_durchfuehren.isEnabled())
                self.assertIsNone(dlg.durchfuehren(nachfragen=False))
                with self.assertRaisesRegex(ValueError, "abgebrochen"):
                    ctx.ordner_import.ausfuehren(teil)
                self.assertIn("Prüfung abgebrochen bei", "\n".join(teil.protokoll))
                self.assertFalse((ordner / oi.ZIELORDNER).exists())
                # Abbruch schon beim Durchsuchen bzw. gleich bei der ersten Seite
                self.assertEqual(ctx.ordner_import.pruefen(ordner, lambda i, n, t: False).dokumente, [])
                frueh = ctx.ordner_import.pruefen(ordner, lambda i, n, t: "Seite" not in t)
                self.assertTrue(frueh.abgebrochen)
                self.assertEqual(frueh.dokumente, [])
                # anderer Ordner im Feld: das alte Ergebnis verschwindet
                dlg.ed_ordner.setText(str(ordner) + "x")
                self.assertIsNone(dlg.plan)
                self.assertEqual(dlg.tbl.rowCount(), 0)
                dlg.ed_ordner.setText(str(ordner))

                # 1. Prüfung (Simulation) über den Dialog: nichts wird angelegt oder verschoben
                plan = dlg.pruefen()
                self.assertFalse(plan.abgebrochen)
                d = {x.relativ.replace("\\", "/"): x for x in plan.dokumente}
                self.assertEqual(set(d), {"unter/vertrag_neu.pdf", "vertrag_neu.pdf", "bestand_vertrag.pdf",
                                          "schreiben.pdf", "unklar.pdf", "fremd.pdf"})
                self.assertEqual(plan.uebersprungen, ["notiz.txt"])
                neu = d["unter/vertrag_neu.pdf"]
                self.assertEqual((neu.art, neu.aktion, neu.vertragsnummer), (oi.PACHTVERTRAG, oi.NEUER_VERTRAG, "OI-2019-014"))
                self.assertEqual(neu.paechter_neu["nachname_oder_firma"], "Ordnertest")
                self.assertTrue(neu.paechter_neu["partei_nr"].startswith("P-"))
                zweit = d["vertrag_neu.pdf"]
                self.assertEqual((zweit.aktion, zweit.vertragsnummer, zweit.vertrag_id), (oi.ZUORDNEN, "OI-2019-014", None))
                best = d["bestand_vertrag.pdf"]
                self.assertEqual((best.art, best.aktion, best.vertrag_id, best.paechter_id),
                                 (oi.PACHTVERTRAG, oi.ZUORDNEN, bestand, partei))
                brief = d["schreiben.pdf"]
                self.assertEqual((brief.art, brief.aktion, brief.vertrag_id), (oi.SONSTIGES, oi.ZUORDNEN, bestand))
                self.assertEqual((d["unklar.pdf"].aktion, d["unklar.pdf"].klassifiziert), (oi.BLEIBT, False))
                self.assertIn("kein Flurstück", " ".join(d["unklar.pdf"].gruende))
                self.assertEqual(d["fremd.pdf"].aktion, oi.BLEIBT)
                self.assertIn("bereits verpachtet in OITEST-B", " ".join(d["fremd.pdf"].gruende))
                z = plan.zahlen()
                self.assertEqual((z["pdf"], z["klassifiziert"], z["neue_vertraege"], z["neue_paechter"], z["zuordnen"],
                                  z["bleiben"], z["uebersprungen"]), (6, 4, 1, 1, 3, 2, 1))
                self.assertIn("noch nichts angelegt", dlg.lbl.text())
                self.assertTrue(dlg.balken.isHidden())                  # Fortschritt nur während des Laufs
                self.assertIn("4 klassifiziert", dlg.lbl.text())
                self.assertEqual(dlg.tbl.rowCount(), 6)
                dlg.chk_nur.setChecked(True)
                self.assertEqual(dlg.tbl.rowCount(), 4)
                dlg.chk_nur.setChecked(False)
                self.assertTrue(dlg.btn_durchfuehren.isEnabled())
                self.assertFalse((ordner / oi.ZIELORDNER).exists())
                with ctx.db.get_cursor() as cur:
                    cur.execute("SELECT COUNT(*) AS n FROM pacht.vertrag;")
                    self.assertEqual(cur.fetchone()["n"], vertraege_vorher + 1)   # nur der Testvertrag OITEST-B
                self.assertEqual(ctx.dokumente.list_dokumente(bestand), [])

                # 2. Rückfrage: „Nein“ beendet den Vorgang
                with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as frage:
                    self.assertIsNone(dlg.durchfuehren())
                    self.assertIn("wirklich durchgeführt", frage.call_args[0][2])
                self.assertFalse((ordner / oi.ZIELORDNER).exists())

                # 3. „Ja“: anlegen, ablegen, verschieben, protokollieren
                with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    protokoll = dlg.durchfuehren()
                ziel = ordner / oi.ZIELORDNER
                self.assertEqual(protokoll.parent, ziel)
                self.assertEqual(sorted(str(p.relative_to(ziel)).replace("\\", "/") for p in ziel.rglob("*.pdf")),
                                 # je Vertrag ein Unterordner mit der Vertragsnummer; gleiche Namen überschreiben sich nicht
                                 ["OI-2019-014/vertrag_neu.pdf", "OI-2019-014/vertrag_neu_2.pdf",
                                  "OITEST-B/bestand_vertrag.pdf", "OITEST-B/schreiben.pdf"])
                self.assertEqual(sorted(p.name for p in ziel.iterdir()),
                                 ["OI-2019-014", "OITEST-B", protokoll.name])   # Protokoll liegt im Zielordner selbst
                self.assertEqual((oi.vertragsordner("PV 2024/7"), oi.vertragsordner(" a\\b:c*? . "), oi.vertragsordner("")),
                                 ("PV 2024_7", "a_b_c_", "ohne Vertragsnummer"))
                self.assertEqual(sorted(p.name for p in ordner.iterdir() if p.is_file()),
                                 ["fremd.pdf", "notiz.txt", "unklar.pdf"])
                self.assertFalse((ordner / "unter" / "vertrag_neu.pdf").exists())
                text = protokoll.read_text(encoding="utf-8")
                for erwartet in ("Prüfung des Ordners", "übersprungen (kein PDF): notiz.txt",
                                 "Vertrag OI-2019-014 angelegt", "neu angelegt", "als Vertragsscan am Vertrag OITEST-B",
                                 "als sonstiges Dokument am Vertrag OITEST-B",
                                 f"verschoben nach {oi.ZIELORDNER}/OITEST-B/schreiben.pdf".replace("/", os.sep),
                                 "nicht klassifiziert: kein Flurstück", "Ergebnis: 4 Dokument(e) abgelegt, 0 mit Fehler"):
                    self.assertIn(erwartet, text)
                with ctx.db.get_cursor() as cur:
                    cur.execute("SELECT v.id, v.status, v.pachtbeginn, v.pachtzins_pauschal_eur, p.nachname_oder_firma, "
                                "p.vorname, p.partei_nr FROM pacht.vertrag v JOIN pacht.partei p ON p.id = v.paechter_id "
                                "WHERE v.vertragsnummer = 'OI-2019-014';")
                    v = cur.fetchone()
                self.assertEqual((v["status"], str(v["pachtbeginn"]), float(v["pachtzins_pauschal_eur"]),
                                  v["nachname_oder_firma"], v["vorname"]),
                                 ("ENTWURF", "2019-10-01", 345.5, "Ordnertest", "Karla"))
                self.assertEqual(v["partei_nr"], neu.paechter_neu["partei_nr"])
                self.assertEqual(len(ctx.repo.list_flaechen_for_vertrag(v["id"])), 1)
                scans = sorted(ctx.dokumente.list_dokumente(v["id"]), key=lambda x: x["version"])
                self.assertEqual([(x["dokument_art_code"], x["version"], x["ist_aktiv"]) for x in scans],
                                 [("VERTRAG_SCAN", 1, True), ("VERTRAG_SCAN", 2, False)])
                self.assertEqual(scans[0]["metadaten"]["ordnerverarbeitung"].replace("\\", "/"), "unter/vertrag_neu.pdf")
                arten = sorted(x["dokument_art_code"] for x in ctx.dokumente.list_dokumente(bestand))
                self.assertEqual(arten, ["SONSTIGES", "VERTRAG_SCAN"])
                self.assertIn("Durchgeführt", dlg.lbl.text())
                self.assertFalse(dlg.btn_durchfuehren.isEnabled())
                self.assertFalse(dlg.btn_protokoll.isHidden())
                with self.assertRaisesRegex(ValueError, "bereits ausgeführt"):
                    ctx.ordner_import.ausfuehren(plan)

                # 4. erneute Prüfung: Zielordner wird nicht mehr durchsucht, der Rest bleibt unklassifiziert
                wieder = ctx.ordner_import.pruefen(ordner)
                self.assertEqual(sorted(x.relativ for x in wieder.dokumente), ["fremd.pdf", "unklar.pdf"])
                self.assertEqual(wieder.klassifizierte(), [])
                # dasselbe Dokument noch einmal im Ordner: schon am Vertrag abgelegt -> bleibt liegen
                (ordner / "nochmal.pdf").write_bytes((ziel / "OITEST-B" / "bestand_vertrag.pdf").read_bytes())
                doppelt = next(x for x in ctx.ordner_import.pruefen(ordner).dokumente if x.relativ == "nochmal.pdf")
                self.assertEqual(doppelt.aktion, oi.BLEIBT)
                self.assertIn("bereits am Vertrag OITEST-B abgelegt", " ".join(doppelt.gruende))
                dlg.deleteLater()
            with self.assertRaisesRegex(ValueError, "existiert nicht"):
                ctx.ordner_import.pruefen(Path(tmp) / "gibt_es_nicht")
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer IN ('OI-2019-014', 'OI-ALT-7', 'OI-2021-099', "
                            "'OITEST-B');")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr = 'OITEST-P' OR nachname_oder_firma IN "
                            "('Ordnertest', 'Ordnerfremd');")

    def test_11c_namenserkennung_und_dokumentpruefung(self):
        """Stammdaten „Namenserkennung“ (eigene Einträge, Ausprobieren); Ordnerverarbeitung legt bei „der Firma / Name /
        Ansprechpartner“ die Firma als Pächter an; Dokumentprüfung bewertet abgelegte Dokumente und ordnet neu zu
        bzw. ändert die Art."""
        from datetime import date
        import tempfile
        from pathlib import Path
        from unittest import mock

        from qgis.PyQt.QtCore import Qt
        from qgis.PyQt.QtWidgets import QApplication, QDialog, QMessageBox

        from pachtkern import dokument_pruefung as dp
        from pachtkern import namensregeln as nr
        from pachtkern import ordner_import as oi
        from pachtkern import pdf_lesen
        from qgis_plugin.kommunal_pacht.ui.aufgabe_dialog import AufgabeDialog
        from qgis_plugin.kommunal_pacht.ui.dokument_pruefung_dialog import (
            OFFEN,
            DokumentPruefungDialog,
            PaechterWahlDialog,
            PrueflisteWahlDialog,
            VertragWahlDialog,
        )
        from qgis_plugin.kommunal_pacht.ui.namensregeln_seite import NamensregelnSeite
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog
        from tests.vertragsscan_pdf import erzeuge_pdf

        status = pdf_lesen.ocr_status()
        if not (status["pdfium"] or status["pdftotext"]):
            self.skipTest("Kein Leser für PDF-Textebenen verfügbar")
        ctx = self.ctrl.ctx
        self.assertIn(self.ctrl.actions.get("dokument_pruefung"), self.ctrl.menue_aktionen())
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (nr.KEY_REGELN,))
            r = cur.fetchone()
            regeln_vorher = r["wert"] if r else None
            cur.execute("""
                SELECT f.gml_id, f.flurstuecksnummer_kurz AS nr FROM public.v_alkis_flurstuecke_aktuell f
                WHERE NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                  AND (SELECT COUNT(*) FROM public.v_alkis_flurstuecke_aktuell g
                       WHERE g.zaehler = f.zaehler AND g.nenner IS NOT DISTINCT FROM f.nenner) = 1
                ORDER BY f.ogc_fid LIMIT 3;""")
            frei = [dict(x) for x in cur.fetchall()]
        if len(frei) < 3:
            self.skipTest("Zu wenige freie Flurstücke mit eindeutiger Nummer")
        muster = (Path(__file__).parent / "fixtures" / "vertragsscan" / "landpacht_blockform.txt").read_text(encoding="utf-8")
        muster = muster.replace("Flurstücke 1424 und 5352\n", "").replace("Betriebsnummer: 09 999 0123\n", "")

        def vertrag(nummer, partei_block, flst):
            return (muster.replace("LP-2019-014", nummer).replace("Herrn Karl Beispiel", partei_block)
                    .replace("Flurstück Nr. 412/1 mit 0,8512 ha", f"Flurstück Nr. {flst} mit 0,1 ha"))

        parteien, vertraege = {}, {}
        try:
            # --- Stammdaten: eigene Einträge, Ausprobieren ------------------------------------------
            sd = StammdatenDialog(ctx.stammdaten)
            seite = next(sd.tabs.widget(i) for i in range(sd.tabs.count())
                         if isinstance(sd.tabs.widget(i), NamensregelnSeite))
            seite.laden()
            self.assertEqual(set(seite.listen), set(nr.KATEGORIEN))
            self.assertIn("Müller Agrar GmbH", seite.lbl_probe.text())        # Beispieltext: Firma erkannt
            self.assertIn("Ansprechpartner:</b> Hans Mühlmuster", seite.lbl_probe.text())
            seite.ed_probe.setPlainText("der")
            self.assertIn("Kein Pächtername", seite.lbl_probe.text())
            seite.ed_probe.setPlainText("Dorfbackhaus Musterstadt\nPlatzwart: Otto Kern")
            self.assertIn("Person", seite.lbl_probe.text())                     # ohne eigene Regel: als Person gelesen
            seite.listen["organisationen"].setzen(["Backhaus"])
            seite.listen["ansprechpartner"].setzen(["Platzwart"])
            p = seite.probieren()
            self.assertEqual((p.art, p.nachname_oder_firma, p.ansprechpartner),
                             (nr.EINRICHTUNG, "Dorfbackhaus Musterstadt", "Otto Kern"))
            self.assertTrue(seite.speichern())
            self.assertEqual(ctx.vertragsscan.regeln().art("Dorfbackhaus Musterstadt"), nr.EINRICHTUNG)
            sd.deleteLater()

            with ctx.db.get_cursor(commit=True) as cur:
                for nrp, name, vorname in (("DPTEST-A", "Pruefbestand", "Bernd"), ("DPTEST-B", "Pruefanders", "Clara")):
                    cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname) "
                                "VALUES (%s, %s, %s) RETURNING id;", (nrp, name, vorname))
                    parteien[nrp] = cur.fetchone()["id"]
                for nrv, nrp in (("DPTEST-VA", "DPTEST-A"), ("DPTEST-VB", "DPTEST-B")):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2020-01-01') RETURNING id;", (nrv, parteien[nrp]))
                    vertraege[nrv] = cur.fetchone()["id"]
            va, vb = vertraege["DPTEST-VA"], vertraege["DPTEST-VB"]
            ctx.repo.create_pacht_flaeche_from_alkis(va, "DP Los A", "ACKER", 400.0, [frei[0]["gml_id"]])
            ctx.repo.create_pacht_flaeche_from_alkis(vb, "DP Los B", "ACKER", 400.0, [frei[1]["gml_id"]])

            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                # --- Ordnerverarbeitung: „der Firma / Name / Ansprechpartner“ ---------------------------
                ordner = tmp / "Eingang"
                ordner.mkdir()
                erzeuge_pdf(ordner / "firma.pdf", [vertrag(
                    "DPTEST-F1", "der Firma\nDptest Landtechnik GmbH\nAnsprechpartner: Herr Kuno Dptester",
                    frei[2]["nr"])])
                plan = ctx.ordner_import.pruefen(ordner)
                [d] = plan.dokumente
                self.assertEqual((d.aktion, d.paechter_neu["nachname_oder_firma"], d.paechter_neu["ansprechpartner"]),
                                 (oi.NEUER_VERTRAG, "Dptest Landtechnik GmbH", "Kuno Dptester"))
                self.assertIn("Ansprechpartner: Kuno Dptester", d.hinweise)
                ctx.ordner_import.ausfuehren(plan)
                with ctx.db.get_cursor() as cur:
                    cur.execute("SELECT p.nachname_oder_firma, p.vorname, p.anrede, p.bemerkung FROM pacht.vertrag v "
                                "JOIN pacht.partei p ON p.id = v.paechter_id WHERE v.vertragsnummer = 'DPTEST-F1';")
                    neu = cur.fetchone()
                self.assertEqual((neu["nachname_oder_firma"], neu["vorname"], neu["anrede"]),
                                 ("Dptest Landtechnik GmbH", None, "Firma"))
                self.assertIn("Ansprechpartner: Kuno Dptester", neu["bemerkung"])
                # ein Dokument, dessen Pächter nur „der“ wäre, wird nicht klassifiziert
                with mock.patch.object(ctx.vertragsscan, "regeln", return_value=nr.STANDARD):
                    ungueltig = oi.Dokument(ordner / "x.pdf", "x.pdf", art=oi.PACHTVERTRAG)
                    analyse = mock.Mock()
                    analyse.felder = {"paechter": mock.Mock(gefunden=True, wert=nr.Partei(nachname_oder_firma="der"))}
                    ctx.ordner_import._paechter(ungueltig, analyse, "", [])
                self.assertEqual(ungueltig.gruende, ["kein gültiger Pächtername erkannt („der“)"])
                self.assertIsNone(ungueltig.paechter_neu)

                # --- Dokumentprüfung -------------------------------------------------------------------
                pdf = {
                    "passt": erzeuge_pdf(tmp / "passt.pdf", [vertrag("DPTEST-VA", "Herrn Bernd Pruefbestand", frei[0]["nr"])]),
                    "fremd": erzeuge_pdf(tmp / "fremd.pdf", [vertrag("DPTEST-X9", "Frau Clara Pruefanders", frei[1]["nr"])]),
                    "brief": erzeuge_pdf(tmp / "brief.pdf", [
                        f"Rathaus\n\nBetreff: Ihre Pachtfläche Flurstück Nr. {frei[0]['nr']}\n\n"
                        "Sehr geehrter Herr Bernd Pruefbestand,\nbitte schneiden Sie die Hecke.\n\nMit freundlichen Grüßen"]),
                    "leer": erzeuge_pdf(tmp / "leer.pdf", ["Allgemeine Mitteilung ohne Bezug zu einer Fläche. " * 3]),
                }
                (tmp / "notiz.txt").write_text("kein PDF", encoding="utf-8")
                ids = {
                    "passt": ctx.vertragsscan.ordne_zu(va, pdf["passt"], {}, aktiv=True),
                    "fremd": ctx.vertragsscan.ordne_zu(va, pdf["fremd"], {}, aktiv=False),     # gehört zu VB
                    "brief": ctx.vertragsscan.ordne_zu(va, pdf["brief"], {}, aktiv=False),     # ist kein Vertrag
                    "leer": ctx.dokumente.add_sonstiges(vb, pdf["leer"], "Mitteilung", date(2025, 1, 1)),
                    "notiz": ctx.dokumente.add_sonstiges(vb, tmp / "notiz.txt", "Notiz", date(2025, 1, 1)),
                }
                befunde, abgebrochen = ctx.dokument_pruefung.pruefen([va, vb])
                self.assertFalse(abgebrochen)
                b = {name: next(x for x in befunde if x.dokument["id"] == i) for name, i in ids.items()}
                self.assertEqual({n: x.status for n, x in b.items()},
                                 {"passt": dp.STIMMT, "fremd": dp.ABWEICHUNG, "brief": dp.ABWEICHUNG,
                                  "leer": dp.UNKLAR, "notiz": dp.NICHT_PRUEFBAR})
                self.assertEqual((b["passt"].art_erkannt, b["passt"].abweichungen), (oi.PACHTVERTRAG, []))
                self.assertEqual((b["fremd"].vorschlag_vertrag_id, b["fremd"].vorschlag_nummer, b["fremd"].vorschlag_art),
                                 (vb, "DPTEST-VB", None))
                self.assertIn("der Vertrag gehört Pruefbestand, Bernd", " ".join(b["fremd"].abweichungen))
                self.assertIn("gehört nicht zu diesem Vertrag", " ".join(b["fremd"].abweichungen))
                self.assertEqual((b["brief"].art_erkannt, b["brief"].vorschlag_art, b["brief"].vorschlag_vertrag_id),
                                 (oi.SONSTIGES, dp.ART_SONSTIGES, None))
                self.assertIn("kein PDF", " ".join(b["notiz"].hinweise))
                # Abbruch: Teilergebnis
                teil, abgebrochen = ctx.dokument_pruefung.pruefen([va, vb], lambda i, n, t: i < 2)
                self.assertTrue(abgebrochen)
                self.assertEqual(len(teil), 2)

                # Dialog: nur der gewählte Vertrag, Filter, Vorschläge übernehmen
                v = next(x for x in ctx.repo.list_vertraege() if x["id"] == va)
                dlg = DokumentPruefungDialog(ctx, v)
                self.assertTrue(dlg.rb_einer.isChecked())
                self.assertFalse(dlg.btn_zuordnen.isEnabled())
                dlg.pruefen()
                self.assertEqual(dlg.tbl.rowCount(), 3)
                self.assertIn("2 mit Abweichung", dlg.lbl.text())
                self.assertTrue(dlg.balken.isHidden())
                dlg.cb_filter.setCurrentIndex(dlg.cb_filter.findData(dp.ABWEICHUNG))
                self.assertEqual(dlg.tbl.rowCount(), 2)
                csv_datei = dlg.liste_speichern(str(tmp / "liste"))
                zeilen = csv_datei.read_text(encoding="utf-8-sig").splitlines()
                self.assertEqual(len(zeilen), 3)
                self.assertTrue(zeilen[0].startswith("Vertrag;Pächter (Vertrag);Dokument;abgelegt als"))
                dlg.cb_filter.setCurrentIndex(0)
                # Dokument „fremd“: Vorschlag = Vertrag VB
                self.assertTrue(dlg.markiere(ids["fremd"]))
                self.assertTrue(dlg.btn_vorschlag.isEnabled())
                wahl = VertragWahlDialog(ctx.repo, "x", ausser=va, vorgabe=vb)
                self.assertEqual(wahl.vertrag_id(), vb)
                self.assertEqual(wahl.cb.findData(va), -1)
                with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                    self.assertFalse(dlg.vorschlag_uebernehmen())
                self.assertTrue(dlg.vorschlag_uebernehmen(nachfragen=False))
                scans_b = [x for x in ctx.dokumente.list_dokumente(vb) if x["dokument_art_code"] == "VERTRAG_SCAN"]
                self.assertEqual([(x["id"], x["version"], x["ist_aktiv"]) for x in scans_b], [(ids["fremd"], 1, True)])
                neu = next(x for x in dlg.befunde if x.dokument["id"] == ids["fremd"])
                self.assertEqual((neu.status, neu.dokument["vertragsnummer"]), (dp.STIMMT, "DPTEST-VB"))
                self.assertEqual(scans_b[0]["metadaten"]["dokumentpruefung"]["neu_zugeordnet_von"], "DPTEST-VA")
                # Dokument „brief“: zuerst aktiv setzen, dann Art ändern -> die verbleibende Version wird aktiv
                ctx.dokumente.set_aktiv(ids["brief"])
                self.assertTrue(dlg.markiere(ids["brief"]))
                with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    self.assertTrue(dlg.art_aendern())
                docs_a = {x["id"]: x for x in ctx.dokumente.list_dokumente(va)}
                self.assertEqual((docs_a[ids["brief"]]["dokument_art_code"], docs_a[ids["brief"]]["version"]),
                                 ("SONSTIGES", None))
                self.assertEqual((docs_a[ids["passt"]]["version"], docs_a[ids["passt"]]["ist_aktiv"]), (1, True))
                self.assertEqual(next(x for x in dlg.befunde if x.dokument["id"] == ids["brief"]).status, dp.STIMMT)
                # Regeln des Dienstes: gleiches Ziel, falsche Art, Nicht-PDF als Vertragsscan
                with self.assertRaisesRegex(ValueError, "bereits an diesem Vertrag"):
                    ctx.dokument_pruefung.neu_zuordnen(ids["passt"], va)
                with self.assertRaisesRegex(ValueError, "bereits als"):
                    ctx.dokument_pruefung.art_aendern(ids["passt"], dp.ART_SCAN)
                with self.assertRaisesRegex(ValueError, "Nur PDF"):
                    ctx.dokument_pruefung.art_aendern(ids["notiz"], dp.ART_SCAN)
                # sonstiges Dokument wird Vertragsscan (VB hat schon einen aktiven -> weitere Version, nicht aktiv)
                ctx.dokument_pruefung.art_aendern(ids["leer"], dp.ART_SCAN)
                leer = next(x for x in ctx.dokumente.list_dokumente(vb) if x["id"] == ids["leer"])
                self.assertEqual((leer["dokument_art_code"], leer["version"], leer["ist_aktiv"]), ("VERTRAG_SCAN", 2, False))
                # aktiven Scan wegzuordnen macht den verbleibenden aktiv
                ctx.dokument_pruefung.neu_zuordnen(ids["fremd"], va)
                leer = next(x for x in ctx.dokumente.list_dokumente(vb) if x["id"] == ids["leer"])
                self.assertTrue(leer["ist_aktiv"])

                # --- Pächter ändern: Vorschlag aus dem Dokument, Auswahl vorbelegt, neu anlegen ----------------
                dlg.befunde, _weg = ctx.dokument_pruefung.neu_bewerten(dlg.befunde)
                i = next(n for n, x in enumerate(dlg.befunde) if x.dokument["id"] == ids["passt"])
                passt = dlg.befunde[i]
                dlg.befunde[i] = ctx.dokument_pruefung.bewerten(passt.dokument, dict(
                    passt.erkannt, paechter_id=parteien["DPTEST-B"], paechter_text="Pruefanders, Clara",
                    aktion=oi.BLEIBT, vertrag_id=None))
                dlg._fuellen()
                self.assertTrue(dlg.markiere(ids["passt"]))
                b = dlg.markiert()
                self.assertEqual((b.status, b.vorschlag_paechter_id), (dp.ABWEICHUNG, parteien["DPTEST-B"]))
                self.assertTrue(dlg.btn_paechter.isEnabled() and dlg.btn_vorschlag.isEnabled())
                wahl = PaechterWahlDialog(ctx.dokument_pruefung, ctx.repo, b, dlg)
                self.assertEqual((wahl.paechter_id(), wahl.rb_bestand.isChecked()), (parteien["DPTEST-B"], True))
                self.assertEqual(wahl.cb.findData(parteien["DPTEST-A"]), -1)       # der bisherige Pächter fehlt
                wahl.deleteLater()
                self.assertTrue(dlg.vorschlag_uebernehmen(nachfragen=False))
                self.assertEqual(next(x for x in ctx.repo.list_vertraege() if x["id"] == va)["paechter_id"],
                                 parteien["DPTEST-B"])
                b = next(x for x in dlg.befunde if x.dokument["id"] == ids["passt"])
                self.assertEqual(b.status, dp.STIMMT)
                self.assertIn("Pächter des Vertrags DPTEST-VA: Pruefbestand, Bernd → Pruefanders, Clara", b.verlauf[-1])
                self.assertTrue(dlg.markiere(ids["passt"]))
                self.assertTrue(dlg.paechter_aendern(neuer_paechter={"nachname_oder_firma": "Dptest Neuhof GbR"}))
                with ctx.db.get_cursor() as cur:
                    cur.execute("SELECT p.nachname_oder_firma, p.partei_nr FROM pacht.vertrag v "
                                "JOIN pacht.partei p ON p.id = v.paechter_id WHERE v.id = %s;", (va,))
                    r = cur.fetchone()
                self.assertEqual(r["nachname_oder_firma"], "Dptest Neuhof GbR")
                self.assertIn(f"neu angelegt als {r['partei_nr']}", dlg.markiert().verlauf[-1])

                # --- Prüfliste: Notiz, abhaken, als Aufgabe speichern, wieder laden ------------------------
                self.assertTrue(dlg.notiz("Pächterwechsel geklärt"))
                self.assertTrue(dlg.abhaken(ids["passt"]))
                QApplication.processEvents()
                dlg.cb_filter.setCurrentIndex(dlg.cb_filter.findData(OFFEN))
                self.assertEqual(dlg.tbl.rowCount(), len(dlg.befunde) - 1)
                dlg.cb_filter.setCurrentIndex(0)
                self.assertEqual(dlg.btn_aufgabe.text(), "Als Aufgabe speichern …")
                self.assertTrue(dlg.als_aufgabe_speichern({"titel": "DPTEST Prüfliste"}))
                aid = dlg.aufgabe["aufgabe_id"]
                self.assertEqual((dlg.geaendert, dlg.btn_aufgabe.text()), (False, "In Aufgabe speichern"))
                self.assertEqual(ctx.aufgaben.get(aid)["bezug"], "OHNE")
                dlg2 = DokumentPruefungDialog(ctx, aufgabe_id=aid)
                self.assertEqual(len(dlg2.befunde), len(dlg.befunde))
                b = next(x for x in dlg2.befunde if x.dokument["id"] == ids["passt"])
                # neu bewertet: der Vertrag gehört jetzt dem neu angelegten Pächter, das Dokument nennt Pruefanders
                self.assertEqual((b.erledigt, b.notiz, b.status, b.vorschlag_paechter_id),
                                 (True, "Pächterwechsel geklärt", dp.ABWEICHUNG, parteien["DPTEST-B"]))
                self.assertTrue(dlg2.rb_einer.isChecked())
                self.assertIn("DPTEST-VA", dlg2.rb_einer.text())
                self.assertIn("DPTEST Prüfliste", dlg2.lbl_aufgabe.text())
                # Haken in der Tabelle setzen; beim Schließen speichern
                self.assertTrue(dlg2.markiere(ids["brief"]))
                dlg2.tbl.item(dlg2.tbl.currentRow(), 0).setCheckState(Qt.Checked)
                QApplication.processEvents()
                self.assertTrue(dlg2.geaendert)
                with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Save):
                    dlg2.reject()
                gespeichert = ctx.dokument_pruefung.pruefliste_laden(aid)["daten"]["befunde"]
                self.assertTrue(next(x for x in gespeichert if x["dokument_id"] == ids["brief"])["erledigt"])
                self.assertEqual(len(ctx.aufgaben.notizen(aid)), 2)
                # laden über „Gespeicherte Prüfliste laden …“, aus der Aufgabe und über das Menü
                dlg3 = DokumentPruefungDialog(ctx)
                with mock.patch.object(PrueflisteWahlDialog, "exec_", return_value=QDialog.Accepted), \
                        mock.patch.object(PrueflisteWahlDialog, "aufgabe_id", return_value=aid):
                    self.assertTrue(dlg3.pruefliste_waehlen())
                self.assertEqual(sum(1 for x in dlg3.befunde if x.erledigt), 2)
                ad = AufgabeDialog(ctx.aufgaben, aufgabe=ctx.aufgaben.get(aid), ctx=ctx)
                self.assertIsNotNone(ad.btn_pruefliste)
                self.assertIn("Prüfliste", ad.lbl_bezug.text())
                with mock.patch.object(DokumentPruefungDialog, "exec_", return_value=0):
                    self.assertEqual(ad.pruefliste_oeffnen().aufgabe["aufgabe_id"], aid)
                    self.assertEqual(self.ctrl.open_dokument_pruefung(aid).aufgabe["aufgabe_id"], aid)
                for w in (dlg2, dlg3, ad):
                    w.deleteLater()
                dlg.deleteLater()
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                if regeln_vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (nr.KEY_REGELN,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (regeln_vorher, nr.KEY_REGELN))
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel = 'DPTEST Prüfliste';")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'DPTEST-%%';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr LIKE 'DPTEST-%%' "
                            "OR nachname_oder_firma IN ('Dptest Landtechnik GmbH', 'Dptest Neuhof GbR');")

    def test_12_vertraege_zusammenfuehren_issue_27(self):
        """Dialog: Ziel wählen, Quellverträge ankreuzen, Pauschalpacht wählen, zusammenführen."""
        from qgis_plugin.kommunal_pacht.ui.zusammenfuehrung_dialog import ZusammenfuehrungDialog

        ctx = self.ctrl.ctx
        try:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIMERGE-P', 'Uimerge') RETURNING id;")
                pid = cur.fetchone()["id"]
                ids = []
                for nr, pauschal in (("UIMERGE-1", 120), ("UIMERGE-2", 80), ("UIMERGE-3", None)):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtzins_pauschal_eur) "
                                "VALUES (%s, %s, '2021-01-01', %s) RETURNING id;", (nr, pid, pauschal))
                    ids.append(cur.fetchone()["id"])
            start = {"id": ids[0], "paechter_id": pid, "paechter_name": "Uimerge"}
            dlg = ZusammenfuehrungDialog(ctx.zusammenfuehrung, start)
            self.assertEqual(len(dlg.vertraege), 3)
            ok = dlg.buttons.button(dlg.buttons.Ok)
            self.assertFalse(ok.isEnabled())                       # nur der Zielvertrag angekreuzt
            dlg.setze_auswahl(ids[0], ids[1:])
            self.assertTrue(ok.isEnabled())
            self.assertIn("gelöscht werden", dlg.lbl_pruefung.text())
            texte = [dlg.cb_pauschal.itemText(i) for i in range(dlg.cb_pauschal.count())]
            self.assertEqual(len(texte), 4)                        # keine, 120, 80, Summe
            self.assertEqual(dlg.cb_pauschal.currentData(), 120)   # Vorgabe: Wert des Zielvertrags
            dlg.cb_pauschal.setCurrentIndex(3)
            from unittest import mock
            from qgis_plugin.kommunal_pacht.ui import zusammenfuehrung_dialog as zd
            with mock.patch.object(zd, "begruendung_einholen", return_value=None) as frage:   # abgebrochen (#463)
                dlg._zusammenfuehren(bestaetigt=True)
            frage.assert_called_once()
            self.assertEqual(len([v for v in ctx.repo.list_vertraege() if v["vertragsnummer"].startswith("UIMERGE")]), 3)
            with mock.patch.object(zd, "begruendung_einholen", return_value="Verträge vereinheitlicht"):
                dlg._zusammenfuehren(bestaetigt=True)
            self.assertEqual(dlg.result(), dlg.Accepted)
            self.assertEqual(dlg.ergebnis["geloescht"], ["UIMERGE-2", "UIMERGE-3"])
            rest = [v for v in ctx.repo.list_vertraege() if v["vertragsnummer"].startswith("UIMERGE")]
            self.assertEqual([(v["vertragsnummer"], float(v["pachtzins_pauschal_eur"])) for v in rest], [("UIMERGE-1", 200.0)])
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'UIMERGE-%%';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr = 'UIMERGE-P';")

    def test_12b_loeschen_nur_verwaltung_core_9(self):
        """Ohne Löschrecht (Rolle pacht_arbeitsplatz) sind Vertrag löschen und Zusammenführen gesperrt, Pächter lassen
        sich nur deaktivieren (Core #9)."""
        from unittest import mock
        from qgis.PyQt.QtWidgets import QMessageBox
        from qgis_plugin.kommunal_pacht.ui import controller as ctrl_modul
        from qgis_plugin.kommunal_pacht.ui import paechter_doubletten_dialog as pdd
        from qgis_plugin.kommunal_pacht.ui import paechter_entfernen_dialog as ped
        from qgis_plugin.kommunal_pacht.ui.begruendung import NUR_VERWALTUNG

        ctx = self.ctrl.ctx
        v = next(x for x in ctx.repo.list_vertraege() if x["status"] == "AKTIV")
        ctx.set_vertrag(v)
        try:
            self.ctrl._darf_loeschen = False
            self.ctrl._update_action_states()
            self.assertFalse(self.ctrl.actions.get("vertrag_loeschen").isEnabled())
            self.assertFalse(self.ctrl.actions.get("merge_vertraege").isEnabled())
            self.assertTrue(self.ctrl.actions.get("vertrag_kopieren").isEnabled())
            with mock.patch.object(ctrl_modul, "darf_loeschen", return_value=False), \
                    mock.patch.object(QMessageBox, "information") as info:
                self.assertEqual(self.ctrl.vertrag_loeschen([v["id"]]), [])
                self.ctrl.merge_vertraege()
            self.assertEqual([c.args[2] for c in info.call_args_list], [NUR_VERWALTUNG, NUR_VERWALTUNG])
            pid = v["paechter_id"]
            with mock.patch.object(ped, "darf_loeschen", return_value=False):
                dlg = ped.PaechterEntfernenDialog(ctx, [pid])
            self.assertFalse(dlg.rb_loeschen.isEnabled())
            self.assertTrue(dlg.rb_deaktivieren.isChecked())
            dlg.deleteLater()
            andere = [p["id"] for p in ctx.paechter_doubletten.parteien() if p["id"] != pid][:1]
            with mock.patch.object(pdd, "darf_loeschen", return_value=False):
                dlg = pdd.VereinigenDialog(ctx, [pid] + andere)
            self.assertFalse(dlg.rb_loeschen.isEnabled())
            self.assertTrue(dlg.rb_deaktivieren.isChecked())
            dlg.deleteLater()
        finally:
            self.ctrl._darf_loeschen = True
            self.ctrl._update_action_states()
            ctx.set_vertrag(None)

    def test_13_dokumente_in_vertragsliste_issue_33(self):
        """Spalte/Tooltip, Filter, Datenmodus-Spalten, Doppelklick -> Tab Dokumente, Aufgaben ohne Scan."""
        ctx = self.ctrl.ctx
        panel = self.ctrl.navigator.tabs.panel("vertraege")
        v = next(x for x in ctx.repo.list_vertraege() if not x["dokumente"] and x["status"] == "AKTIV")
        try:
            ctx.dokumente.add_version(v["id"], "VERTRAG_SCAN", {"titel": "UI-Listentest", "dateiname": "ui_liste.pdf",
                                                                "mime_type": "application/pdf", "inhalt": b"%PDF-ui"})
            panel.cb_status.setCurrentIndex(0)
            panel.cb_dok.setCurrentIndex([t for t, _ in DOK_FILTER()].index("mit Dokumenten"))
            panel.refresh()
            r = panel.table.find_row(lambda d: d and d["id"] == v["id"])
            self.assertGreaterEqual(r, 0)
            self.assertIn("📄", panel.table.item(r, panel.DOK_SPALTE).text())
            self.assertIn("Version 1 aktiv", panel.table.item(r, panel.DOK_SPALTE).toolTip())
            spalten = [c.key for c in panel.COLUMNS]
            self.assertEqual(panel.table.item(r, spalten.index("scan")).text(), "✔")
            self.assertTrue(all(d["dokumente"] for d in (panel.table.item(i, 0).data(Qt.UserRole)
                                                          for i in range(panel.table.rowCount()))))
            panel.cb_dok.setCurrentIndex([t for t, _ in DOK_FILTER()].index("ohne Vertragsscan"))
            self.assertLess(panel.table.find_row(lambda d: d and d["id"] == v["id"]), 0)

            # Sortierung per Spaltenkopf behält die Zuordnung Zeile -> Vertrag
            panel.cb_dok.setCurrentIndex(0)
            panel.table.sortItems(spalten.index("scan"), Qt.DescendingOrder)
            self.assertEqual(panel.table.item(0, spalten.index("scan")).text(), "✔")
            self.assertTrue(panel.table.item(0, 0).data(Qt.UserRole)["dokumente"])

            # Doppelklick auf die Dokumentenspalte öffnet den Detail-Tab „Dokumente“
            r = panel.table.find_row(lambda d: d and d["id"] == v["id"])
            panel.table.selectRow(r)
            self.ctrl.detail.tabs.show_panel("uebersicht")
            panel._on_double_click(panel.table.model().index(r, panel.DOK_SPALTE))
            self.assertEqual(self.ctrl.detail.tabs.currentWidget().panel_id, "dokumente")

            # Aufgaben: Vertrag mit Scan nicht in „ohne Vertragsscan“
            aufgaben = self.ctrl.navigator.tabs.panel("aufgaben")
            aufgaben.refresh()
            ids = [aufgaben.tbl_s.item(i, 0).data(Qt.UserRole)["id"] for i in range(aufgaben.tbl_s.rowCount())]
            self.assertNotIn(v["id"], ids)
            self.assertGreater(len(ids), 0)
            self.assertTrue(aufgaben.sec_s.isVisibleTo(aufgaben))
        finally:
            panel.cb_dok.setCurrentIndex(0)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE titel = 'UI-Listentest';")

    def test_14_flurstuecke_vertraege_zur_auswahl(self):
        """Tab Flurstücke: Verträge zur Selektion bzw. zum Kartenfilter; sortierbar nach Vertrag und Pächter."""
        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        ok, msg = lm.load_all_layers()
        self.assertTrue(ok, msg)
        panel = self.ctrl.navigator.tabs.panel("flurstuecke")
        alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
        try:
            lm.apply_alkis_filter("")
            alkis.removeSelection()
            panel.refresh()
            panel._aktualisiere_vertraege()
            self.assertEqual(panel.tbl_v.rowCount(), 0)
            self.assertIn("auswählen", panel.lbl_quelle.text())

            # Selektion: Flurstücke mit aktiven Pachtlosen auswählen
            with ctx.db.get_cursor() as cur:
                cur.execute(
                    """
                    SELECT f.ogc_fid, f.gml_id FROM public.v_alkis_flurstuecke_aktuell f
                    WHERE EXISTS (SELECT 1 FROM pacht.pacht_flurstueck_ref r
                                  JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id AND pf.aktiv
                                  WHERE r.alkis_gml_id = f.gml_id AND r.status_zuordnung = 'AKTIV')
                    ORDER BY f.ogc_fid LIMIT 5;
                    """
                )
                auswahl = [dict(r) for r in cur.fetchall()]
            alkis.selectByIds([a["ogc_fid"] for a in auswahl])
            self.assertEqual(sorted(panel.ausgewaehlte_gml_ids()), sorted(a["gml_id"] for a in auswahl))
            panel._aktualisiere_vertraege()
            erwartet = ctx.repo.find_vertraege_fuer_flurstuecke(gml_ids=[a["gml_id"] for a in auswahl])
            # eine Zeile je Vertrag und Pächter, nicht je Pachtlos
            self.assertEqual(panel.tbl_v.rowCount(), len({(v["vertrag_id"], v["paechter_name"]) for v in erwartet}))
            self.assertGreater(len(erwartet), 0)
            self.assertIn(f"{len(auswahl)} Flurstück(e) ausgewählt", panel.lbl_quelle.text())

            # Kartenfilter ohne Selektion
            alkis.removeSelection()
            lm.apply_alkis_filter("\"nutzungsarten_alkis\" ILIKE '%Grasland%'")
            panel._aktualisiere_vertraege()
            erwartet = ctx.repo.find_vertraege_fuer_flurstuecke(sql_subset=lm.get_current_alkis_filter())
            self.assertEqual(panel.tbl_v.rowCount(), len({(v["vertrag_id"], v["paechter_name"]) for v in erwartet}))
            self.assertIn("Kartenfilter", panel.lbl_quelle.text())

            # sortierbar nach Vertrag und nach Pächter
            for spalte in (0, 1):
                panel.tbl_v.sortItems(spalte, Qt.AscendingOrder)
                werte = [panel.tbl_v.item(i, spalte).text().lower() for i in range(panel.tbl_v.rowCount())]
                self.assertEqual(werte, sorted(werte))
                self.assertEqual(panel.tbl_v.item(0, 0).data(Qt.UserRole)["vertragsnummer"],
                                 panel.tbl_v.item(0, 0).text())
        finally:
            alkis.removeSelection()
            lm.apply_alkis_filter("")

    def test_15_navigator_tabellen_sortierbar(self):
        """Alle Tabellen der Tabs rechts sind per Spaltenkopf sortierbar; Zeile und Datensatz bleiben zusammen."""
        from qgis_plugin.kommunal_pacht.ui.framework import ConfigurableTable

        from qgis_plugin.kommunal_pacht.ui.panels.paechter_panel import VertragsBaum

        for panel in self.ctrl.navigator.tabs.panels:
            for tabelle in panel.findChildren(ConfigurableTable):
                self.assertTrue(tabelle.isSortingEnabled(), f"{panel.panel_id}/{tabelle.table_id}")
            for baum in panel.findChildren(VertragsBaum):
                self.assertTrue(baum.isSortingEnabled(), panel.panel_id)
        paechter = self.ctrl.navigator.tabs.panel("paechter")
        paechter.refresh()
        tbl = paechter.tbl
        self.assertGreater(tbl.rowCount(), 1)
        for reihenfolge in (Qt.AscendingOrder, Qt.DescendingOrder):
            tbl.sortItems(0, reihenfolge)
            namen = [tbl.item(i, 0).text().lower() for i in range(tbl.rowCount())]
            self.assertEqual(namen, sorted(namen, reverse=reihenfolge == Qt.DescendingOrder))
            p = tbl.item(0, 0).data(Qt.UserRole)
            self.assertTrue(tbl.item(0, 0).text().startswith(p["nachname_oder_firma"]))

    def test_16b_zugangsdaten_in_authdb_und_tls_issue_446(self):
        """Passwort nur in der Authentifizierungsdatenbank von QGIS, Layer-Quellen mit authcfg statt Passwort,
        Übernahme des Klartext-Passworts älterer Versionen, TLS-Stufe in psycopg2 und in der Layer-Quelle."""
        from unittest import mock

        from qgis_plugin.kommunal_pacht.core import db as dbm
        from qgis_plugin.kommunal_pacht.ui.db_connection_dialog import DbConnectionDialog

        s = QSettings()
        schluessel = ("kommunal_pacht/db_host", "kommunal_pacht/db_user", dbm.S_PASSWORT_ALT, dbm.S_AUTHCFG,
                      dbm.S_SSLMODE, dbm.S_SSLROOTCERT)
        alt = {k: s.value(k) for k in schluessel}
        # TLS-Stufe nur aus dem Profil, nicht aus der Umgebung (die CI setzt POSTGRES_SSLMODE=disable)
        umgebung = mock.patch.dict(os.environ)
        umgebung.start()
        os.environ.pop("POSTGRES_SSLMODE", None)
        try:
            # Altbestand: Passwort im Klartext im Profil -> beim Laden in die Authentifizierungsdatenbank
            for k in (dbm.S_AUTHCFG, dbm.S_SSLMODE, dbm.S_SSLROOTCERT):
                s.remove(k)
            s.setValue("kommunal_pacht/db_host", "localhost")
            s.setValue("kommunal_pacht/db_user", "pruef_nutzer")
            s.setValue(dbm.S_PASSWORT_ALT, "geheim-446")
            cfg = dbm.DbConfig.from_qsettings_or_env()
            self.assertEqual((cfg.user, cfg.password), ("pruef_nutzer", "geheim-446"))
            self.assertTrue(cfg.authcfg)
            self.assertFalse(s.contains(dbm.S_PASSWORT_ALT))
            self.assertEqual(s.value(dbm.S_AUTHCFG), cfg.authcfg)
            self.assertEqual(dbm.zugangsdaten_laden(cfg.authcfg), ("pruef_nutzer", "geheim-446"))
            # erneutes Laden: aus der Authentifizierungsdatenbank, ohne neuen Eintrag
            self.assertEqual(dbm.DbConfig.from_qsettings_or_env().authcfg, cfg.authcfg)

            # Layer-Quelle: authcfg, weder Benutzer noch Passwort; lokal ohne TLS-Pflicht
            quelle = dbm.DatabaseManager(cfg).build_qgis_uri("pacht", "v_test", "geom").uri(False)
            self.assertIn(f"authcfg={cfg.authcfg}", quelle)
            self.assertNotIn("geheim-446", quelle)
            self.assertNotIn("pruef_nutzer", quelle)
            self.assertEqual(cfg.sslmode, "")

            # Speichern aktualisiert denselben Eintrag, das Profil enthält kein Passwort
            cfg.password, cfg.sslmode = "neu-446", "verify-full"
            self.assertTrue(cfg.save_to_qsettings())
            self.assertEqual(s.value(dbm.S_AUTHCFG), cfg.authcfg)
            self.assertEqual(dbm.zugangsdaten_laden(cfg.authcfg), ("pruef_nutzer", "neu-446"))
            self.assertFalse(s.contains(dbm.S_PASSWORT_ALT))
            geladen = dbm.DbConfig.from_qsettings_or_env()
            self.assertEqual((geladen.password, geladen.sslmode), ("neu-446", "verify-full"))
            self.assertEqual(geladen.verbindungsparameter()["sslmode"], "verify-full")
            self.assertIn("sslmode=verify-full", dbm.DatabaseManager(geladen).build_qgis_uri("pacht", "v", "g").uri(False))

            # entfernter Server ohne Angabe: mindestens verschlüsselt
            s.remove(dbm.S_SSLMODE)
            s.setValue("kommunal_pacht/db_host", "db.example.org")
            entfernt = dbm.DbConfig.from_qsettings_or_env()
            self.assertEqual(entfernt.sslmode, "require")
            self.assertIn("sslmode=require", dbm.DatabaseManager(entfernt).build_qgis_uri("pacht", "v", "g").uri(False))
            dlg = DbConnectionDialog(dbm.DatabaseManager(entfernt))
            self.assertEqual(dlg.cb_ssl.currentData(), "require")
            dlg.close()

            # ohne nutzbare Authentifizierungsdatenbank: nichts im Klartext speichern, Passwort nur in der Sitzung
            with mock.patch.object(dbm, "_auth_manager", return_value=None):
                ohne = dbm.DbConfig(host="localhost", user="u", password="nur-sitzung")
                self.assertFalse(ohne.save_to_qsettings())
            self.assertFalse(s.contains(dbm.S_PASSWORT_ALT))
            self.assertFalse(s.contains(dbm.S_AUTHCFG))
            self.assertIn("password=", dbm.DatabaseManager(ohne).build_qgis_uri("pacht", "v", "g").uri(False))
        finally:
            umgebung.stop()
            for k, v in alt.items():
                if v is None:
                    s.remove(k)
                else:
                    s.setValue(k, v)

    def test_16_port_5432_bleibt_erhalten_issue_48(self):
        """Port 5432 wird nur einmalig (Altbestand) auf 55432 umgestellt; danach bzw. nach Speichern bleibt er."""
        from qgis_plugin.kommunal_pacht.core.db import S_PORT_MIGRIERT, DbConfig

        s = QSettings()
        alt = {k: s.value(k) for k in ("kommunal_pacht/db_port", S_PORT_MIGRIERT)}
        try:
            # Altbestand: 5432 aus früherer Version, noch nicht migriert -> einmalig 55432
            s.setValue("kommunal_pacht/db_port", 5432)
            s.remove(S_PORT_MIGRIERT)
            self.assertEqual(DbConfig.from_qsettings_or_env().port, 55432)
            # danach bewusst 5432 gespeichert (Server auf Standardport) -> bleibt bei jedem Start
            cfg = DbConfig.from_qsettings_or_env()
            cfg.port = 5432
            cfg.save_to_qsettings()
            for _ in range(2):
                self.assertEqual(DbConfig.from_qsettings_or_env().port, 5432)
            # neues Profil ohne Altbestand: 5432 wird nicht angetastet, sobald die Markierung gesetzt ist
            s.remove("kommunal_pacht/db_port")
            # ohne gespeicherten Port gilt die Umgebung (POSTGRES_PORT, Vorgabe 55432)
            self.assertEqual(DbConfig.from_qsettings_or_env().port, int(os.environ.get("POSTGRES_PORT", "55432")))
        finally:
            for k, v in alt.items():
                if v is None:
                    s.remove(k)
                else:
                    s.setValue(k, v)

    def _freies_flurstueck(self, ctx) -> str:
        """gml_id eines Flurstücks ohne aktive Pachtfläche – vollständig frei zum Abschneiden (Issue #87)."""
        with ctx.db.get_cursor() as cur:
            cur.execute("""
                SELECT f.gml_id FROM public.v_alkis_flurstuecke_aktuell f
                WHERE f.amtlicheflaeche > 500 AND NOT EXISTS (
                    SELECT 1 FROM pacht.pacht_flaeche pf
                    WHERE pf.aktiv AND ST_Intersects(pf.geom, f.wkb_geometry))
                ORDER BY f.ogc_fid LIMIT 1;""")
            return cur.fetchone()["gml_id"]

    def _wizard_teilflaeche(self, vertrag=None, gml=None):
        """Assistent in der Art „Teilfläche eines Flurstücks“; oben in der Liste steht `gml` bzw. ein freies Flurstück."""
        from qgis_plugin.kommunal_pacht.ui.teilflaeche_wizard import TeilflaecheWizardDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
        # Kartenauswahl stellt das freie Flurstück an die erste Stelle der Liste
        alkis.selectByExpression(f"\"gml_id\" = '{gml or self._freies_flurstueck(ctx)}'")
        v = vertrag or ctx.repo.list_vertraege()[0]
        dlg = TeilflaecheWizardDialog(self.iface, ctx.repo, ctx.layer_manager, v)
        dlg.chk_gemeinde_only.setChecked(False)
        dlg.rb_teil.setChecked(True)
        alkis.removeSelection()
        self.assertFalse(dlg.grp_teil.isHidden())
        self.assertGreater(dlg.lst_flurstuecke.count(), 0)
        # keine Häkchen bei Teilflächen: das Flurstück wird angeklickt
        self.assertFalse(dlg.lst_flurstuecke.item(0).flags() & Qt.ItemIsUserCheckable)
        self.assertIsNone(dlg.lst_flurstuecke.item(0).data(Qt.CheckStateRole))
        dlg.lst_flurstuecke.setCurrentRow(0)
        return dlg

    def test_17_zeichenansicht_teilflaeche_issue_59(self):
        """„Fläche hinzufügen“ (Teilfläche) übernimmt das Flurstück aus der Karte und führt zu „Flurstück aufteilen“;
        beim Zeichnen sind Füllungen und Auswahlfarbe aus, das Flurstück umrandet; danach alles wie vorher."""
        from unittest import mock

        from qgis.core import QgsFeature, QgsProject, QgsVectorLayer
        from qgis.gui import QgsMapToolPan
        from qgis.PyQt.QtCore import QEvent
        from qgis.PyQt.QtGui import QKeyEvent

        from qgis_plugin.kommunal_pacht.ui import teilflaeche_wizard as tw
        from qgis_plugin.kommunal_pacht.ui.flurstueck_aufteilen_dialog import FlurstueckAufteilenDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        ok, msg = lm.load_all_layers()
        self.assertTrue(ok, msg)
        canvas = self.iface.canvas
        pan = QgsMapToolPan(canvas)
        canvas.setMapTool(pan)
        auswahl_vorher = canvas.selectionColor().name(QColor.HexArgb)

        def fuellungen():
            stile = []
            for name in (lm.LAYER_ALKIS_AKTUELL, lm.LAYER_PACHT_FLAECHEN):
                for sym in lm._renderer_symbole(lm.get_layer(name).renderer()):
                    stile += [sym.symbolLayer(i).brushStyle() for i in range(sym.symbolLayerCount())]
            return stile

        stile_vorher = fuellungen()
        self.assertNotIn(Qt.NoBrush, stile_vorher)
        dlg = self._wizard_teilflaeche()
        # „Ganze Flurstücke“ hat weiterhin Häkchen und keinen Bereich „Flurstück aufteilen“
        dlg.rb_ganz.setChecked(True)
        self.assertTrue(dlg.grp_teil.isHidden())
        self.assertEqual(dlg.buttons.button(dlg.buttons.Save).text(), "Speichern")
        self.assertTrue(dlg.lst_flurstuecke.item(0).flags() & Qt.ItemIsUserCheckable)
        dlg.rb_teil.setChecked(True)
        self.assertEqual(dlg.buttons.button(dlg.buttons.Save).text(), "Flurstück aufteilen …")
        alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
        gml = dlg.lst_flurstuecke.item(0).data(Qt.UserRole)["gml_id"]
        try:
            # ohne Flurstück: Hinweis, Assistent bleibt offen
            dlg.lst_flurstuecke.clearSelection()
            with mock.patch.object(tw.QMessageBox, "information") as hinweis:
                dlg.flurstueck_aufteilen()
            hinweis.assert_called_once()
            self.assertIsNone(dlg.aufteilen_gml)
            # Flurstück nur in der Karte ausgewählt (nicht angeklickt) -> wird übernommen; „Speichern“ = aufteilen
            alkis.selectByExpression(f"\"gml_id\" = '{gml}'")
            dlg._on_save()
            self.assertEqual((dlg.result(), dlg.aufteilen_gml), (tw.AUFTEILEN, gml))
            alkis.removeSelection()
            # Auswahl in einem eigenen ALKIS-Layer des Projekts, Flurstück außerhalb des Gemeinde-Filters
            fremd = next(f for f in ctx.repo.list_aktuelle_alkis_flurstuecke(gemeinde_only=False, limit=1000)
                         if "gemeinde" not in (f["eigentuemer_alkis"] or "").lower()
                         and "stadt" not in (f["eigentuemer_alkis"] or "").lower())
            eigen = QgsVectorLayer("Polygon?crs=EPSG:25832&field=gml_id:string", "Eigener ALKIS-Layer", "memory")
            feat = QgsFeature(eigen.fields())
            feat["gml_id"] = fremd["gml_id"]
            eigen.dataProvider().addFeatures([feat])
            QgsProject.instance().addMapLayer(eigen, False)
            try:
                dlg2 = self._wizard_teilflaeche()
                dlg2.chk_gemeinde_only.setChecked(True)
                dlg2.lst_flurstuecke.clearSelection()
                eigen.selectAll()
                dlg2.flurstueck_aufteilen()
                self.assertEqual(dlg2.aufteilen_gml, fremd["gml_id"])
                dlg2.close()
            finally:
                QgsProject.instance().removeMapLayer(eigen.id())
        finally:
            dlg.close()

        # Zeichenansicht im Assistenten „Flurstück aufteilen“
        adlg = FlurstueckAufteilenDialog(ctx, gml)

        def starten():
            adlg.show()
            adlg.start_zeichnen()
            self.assertIs(canvas.mapTool(), adlg.sitzung.werkzeug)
            self.assertFalse(adlg.isVisible())
            self.assertTrue(lm.zeichenansicht_aktiv)
            self.assertEqual(set(fuellungen()), {Qt.NoBrush})
            self.assertEqual(canvas.selectionColor().alpha(), 0)
            self.assertEqual(len(adlg.sitzung.umriss_baender), 2)
            self.assertTrue(all(b.numberOfVertices() > 3 for b in adlg.sitzung.umriss_baender))
            self.assertIn("Esc", adlg.sitzung.letzter_status)

        def wie_vorher():
            self.assertFalse(lm.zeichenansicht_aktiv)
            self.assertEqual(fuellungen(), stile_vorher)
            self.assertEqual(canvas.selectionColor().name(QColor.HexArgb), auswahl_vorher)
            self.assertEqual(adlg.sitzung.umriss_baender, [])
            self.assertIs(canvas.mapTool(), pan)
            self.assertTrue(adlg.isVisible())

        try:
            # Abbruch mit Esc
            starten()
            adlg.sitzung.werkzeug.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
            wie_vorher()
            self.assertEqual(adlg.linien, [])
            # Werkzeugwechsel pausiert nur (Zoomen/Verschieben); Abbrechen aus der Pause stellt alles wieder her
            starten()
            canvas.setMapTool(QgsMapToolPan(canvas))
            self.assertTrue(adlg.sitzung.pausiert)
            self.assertTrue(lm.zeichenansicht_aktiv)
            self.assertFalse(adlg.isVisible())
            adlg.sitzung.pause_abbrechen()
            self.assertFalse(lm.zeichenansicht_aktiv)
            self.assertTrue(adlg.isVisible())
            canvas.setMapTool(pan)
            # Schließen während des Zeichnens hinterlässt keine veränderte Darstellung
            starten()
            adlg.reject()
            self.assertFalse(lm.zeichenansicht_aktiv)
            self.assertEqual(fuellungen(), stile_vorher)
        finally:
            lm.zeichenansicht_beenden()
            canvas.setMapTool(pan)
            adlg.close()

    def test_18_abschneiden_ausschneiden_issue_59(self):
        """Zeichenwerkzeug (auch für „Pachtfläche bearbeiten“): Abschneiden mit Nachjustieren, Teilwahl und Rest,
        Mausbedienung mit Einrasten, Ausschneiden."""
        from qgis.core import QgsGeometry, QgsPointXY
        from qgis.gui import QgsMapMouseEvent, QgsMapToolPan
        from qgis.PyQt.QtCore import QEvent, QPoint
        from qgis.PyQt.QtWidgets import QDialog

        from qgis_plugin.kommunal_pacht.core import teilflaeche_geometrie as tg
        from qgis_plugin.kommunal_pacht.ui.teilflaeche_werkzeug import (
            ABSCHNEIDEN, AUSSCHNEIDEN, NACHJUSTIEREN, ZeichenSitzung)

        ctx = self.ctrl.ctx
        ok, msg = ctx.layer_manager.load_all_layers()
        self.assertTrue(ok, msg)
        canvas = self.iface.canvas
        pan = QgsMapToolPan(canvas)
        canvas.setMapTool(pan)
        gml = self._freies_flurstueck(ctx)
        fs = QgsGeometry.fromWkt(ctx.repo.flurstueck_umrisse_wkt([gml])[0])
        bb = fs.boundingBox()
        mitte = fs.pointOnSurface().asPoint()
        links, rechts = QgsPointXY(bb.xMinimum() - 5, mitte.y()), QgsPointXY(bb.xMaximum() + 5, mitte.y())
        dlg = QDialog()
        sitzung = ZeichenSitzung(dlg, self.iface, ctx.layer_manager)
        ergebnis = {}

        def fertig(teil, rest):
            ergebnis.update(teil=teil, rest=rest)

        try:
            # --- Abschneiden: Linie innen beenden -> Hinweis, bleibt im Zeichnen
            dlg.show()
            sitzung.starten(fs, ABSCHNEIDEN, fertig)
            w = sitzung.werkzeug
            w.punkt_setzen(links)
            w.punkt_setzen(mitte)
            self.assertFalse(w.zeichnen_beenden())
            self.assertIn("außerhalb", sitzung.letzter_status)
            w.letzten_punkt_zuruecknehmen()
            w.punkt_setzen(QgsPointXY(mitte.x(), mitte.y() + 1))
            w.punkt_setzen(rechts)
            self.assertTrue(w.zeichnen_beenden())
            self.assertEqual(w.phase, NACHJUSTIEREN)
            self.assertGreaterEqual(len(w.teile), 2)
            # ohne gewählten Teil kein Übernehmen
            self.assertFalse(w.uebernehmen())
            self.assertIn("anklicken", sitzung.letzter_status)
            # Nachjustieren: Punkt einfügen, verschieben, löschen
            w.punkt_einfuegen(0, QgsPointXY((links.x() + mitte.x()) / 2, mitte.y()))
            self.assertEqual(len(w.punkte), 4)
            w.punkt_verschieben(1, QgsPointXY((links.x() + mitte.x()) / 2, mitte.y() - 0.5))
            w.punkt_loeschen(1)
            self.assertEqual(len(w.punkte), 3)
            # Teil wählen (Klick), erneuter Klick hebt die Wahl auf, dritter wählt wieder
            klick = w.teile[0].pointOnSurface().asPoint()
            for _ in range(3):
                w.teil_umschalten(klick)
            teil, rest = w.ergebnis()
            self.assertIsNotNone(teil)
            self.assertAlmostEqual(teil.area() + rest.area(), fs.area(), delta=0.5)
            self.assertIn("ha", sitzung.letzter_status)
            self.assertTrue(w.uebernehmen())
            self.assertTrue(dlg.isVisible())
            self.assertAlmostEqual(ergebnis["teil"].area(), teil.area(), delta=0.01)
            self.assertFalse(ctx.layer_manager.zeichenansicht_aktiv)

            # --- Mausbedienung: Klicks, Einrasten an einem Eckpunkt, Ziehen, Rechtsklick
            alkis = ctx.layer_manager.get_layer(ctx.layer_manager.LAYER_ALKIS_AKTUELL)
            canvas.resize(800, 600)
            canvas.setLayers([alkis])
            canvas.setExtent(bb.buffered(20))
            canvas.refresh()
            _APP.processEvents()

            def px(pt):
                p = canvas.getCoordinateTransform().transform(pt)
                return QPoint(int(round(p.x())), int(round(p.y())))

            def maus(werkzeug, typ, pt, taste=Qt.LeftButton, mod=Qt.NoModifier):
                ev = QgsMapMouseEvent(canvas, typ, px(pt), taste, taste, mod)
                {QEvent.MouseButtonPress: werkzeug.canvasPressEvent, QEvent.MouseMove: werkzeug.canvasMoveEvent,
                 QEvent.MouseButtonRelease: werkzeug.canvasReleaseEvent}[typ](ev)

            ergebnis.clear()
            sitzung.starten(fs, ABSCHNEIDEN, fertig)
            w = sitzung.werkzeug
            ecke = QgsPointXY(fs.vertexAt(0))
            daneben = QgsPointXY(ecke.x() + 2 * canvas.mapUnitsPerPixel(), ecke.y())
            maus(w, QEvent.MouseMove, daneben)
            self.assertTrue(w.snap_marker.isVisible(), "Einrasten an Flurstücksgrenze")
            w.einrasten = False  # weiter ohne Einrasten, damit die Linie sicher außen beginnt/endet
            for pt in (links, mitte, rechts):
                maus(w, QEvent.MouseButtonPress, pt)
            self.assertEqual(len(w.punkte), 3)
            maus(w, QEvent.MouseButtonPress, rechts, Qt.RightButton)
            self.assertEqual(w.phase, NACHJUSTIEREN)
            # mittleren Punkt ziehen
            ziel = QgsPointXY(mitte.x(), mitte.y() + 2)
            maus(w, QEvent.MouseButtonPress, w.punkte[1])
            maus(w, QEvent.MouseMove, ziel)
            maus(w, QEvent.MouseButtonRelease, ziel)
            self.assertAlmostEqual(w.punkte[1].y(), ziel.y(), delta=2 * canvas.mapUnitsPerPixel())
            # Strg+Klick auf die Linie fügt einen Punkt ein, Umschalt+Klick löscht ihn wieder
            auf_linie = QgsPointXY((links.x() + w.punkte[1].x()) / 2, (links.y() + w.punkte[1].y()) / 2)
            maus(w, QEvent.MouseButtonPress, auf_linie, mod=Qt.ControlModifier)
            self.assertEqual(len(w.punkte), 4)
            maus(w, QEvent.MouseButtonPress, w.punkte[1], mod=Qt.ShiftModifier)
            self.assertEqual(len(w.punkte), 3)
            # Klick in einen Teil, Rechtsklick übernimmt
            maus(w, QEvent.MouseButtonPress, w.teile[0].pointOnSurface().asPoint())
            maus(w, QEvent.MouseButtonPress, rechts, Qt.RightButton)
            self.assertIn("teil", ergebnis)
            canvas.setLayers([])

            # --- Ausschneiden: beginnt außen -> Hinweis; innen -> Fläche, kein Rest
            ergebnis.clear()
            sitzung.starten(fs, AUSSCHNEIDEN, fertig)
            w = sitzung.werkzeug
            for pt in (links, mitte, QgsPointXY(mitte.x(), mitte.y() + 1)):
                w.punkt_setzen(pt)
            self.assertFalse(w.zeichnen_beenden())
            self.assertIn("innerhalb", sitzung.letzter_status)
            w.punkte.clear()
            klein = QgsGeometry.fromPointXY(mitte).buffer(5, 4).intersection(fs)
            for pt in klein.asPolygon()[0][:-1]:
                w.punkt_setzen(pt)
            self.assertTrue(w.zeichnen_beenden())
            self.assertTrue(w.uebernehmen())
            self.assertAlmostEqual(ergebnis["teil"].area(), klein.area(), delta=0.01)
            self.assertIsNone(ergebnis["rest"])
            self.assertGreater(tg.anteil_prozent(ergebnis["teil"], fs), 0)
        finally:
            ctx.layer_manager.zeichenansicht_beenden()
            canvas.setMapTool(pan)
            canvas.setLayers([])
            dlg.close()

    def test_19_pachtflaeche_bearbeiten_issue_59(self):
        """Umriss nachjustieren, mit Grund speichern; Revisions-Log und Historie-Tab zeigen die Änderung."""
        import getpass

        from qgis.core import QgsPointXY
        from qgis.gui import QgsMapToolPan

        from qgis_plugin.kommunal_pacht.ui.pachtflaeche_bearbeiten_dialog import PachtflaecheBearbeitenDialog
        from qgis_plugin.kommunal_pacht.ui.teilflaeche_werkzeug import NACHJUSTIEREN

        ctx = self.ctrl.ctx
        ok, msg = ctx.layer_manager.load_all_layers()
        self.assertTrue(ok, msg)
        canvas = self.iface.canvas
        pan = QgsMapToolPan(canvas)
        canvas.setMapTool(pan)
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid LIMIT 1;")
            gml = cur.fetchone()["gml_id"]
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIPROTO-P', 'UI-Protokoll') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIPROTO-59', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        try:
            fid = ctx.repo.create_pacht_flaeche_from_alkis(vid, "UIPROTO Los", "ACKER", 400.0, [gml])
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            ctx.set_vertrag(v, preferred_flaeche_id=fid)
            self.assertTrue(self.ctrl.actions.get("edit_flaeche").isEnabled())

            dlg = PachtflaecheBearbeitenDialog(self.iface, ctx.db, ctx.layer_manager, fid)
            self.assertTrue(dlg.btn_nachjustieren.isEnabled())
            self.assertTrue(dlg.btn_abschneiden.isEnabled())
            speichern = dlg.btns.button(dlg.btns.Save)
            self.assertFalse(speichern.isEnabled())
            dlg.show()
            dlg._nachjustieren()
            w = dlg.sitzung.werkzeug
            self.assertIs(canvas.mapTool(), w)
            self.assertEqual(w.phase, NACHJUSTIEREN)
            self.assertGreaterEqual(len(w.punkte), 3)
            # ersten Punkt deutlich nach innen ziehen
            mitte = dlg.geom_alt.pointOnSurface().asPoint()
            p0 = w.punkte[0]
            w.punkt_verschieben(0, QgsPointXY(p0.x() + (mitte.x() - p0.x()) * 0.5, p0.y() + (mitte.y() - p0.y()) * 0.5))
            self.assertTrue(w.uebernehmen())
            self.assertIs(canvas.mapTool(), pan)
            self.assertTrue(dlg.isVisible())
            self.assertFalse(ctx.layer_manager.zeichenansicht_aktiv)
            self.assertTrue(speichern.isEnabled())
            self.assertIn("Differenz -", dlg.lbl_status.text())
            dlg.ed_grund.setText("UI-Test: Ecke an Feldweg")
            with vorgaenge_erfassen(ctx.db):
                dlg._speichern()
                self.assertEqual(dlg.result(), dlg.Accepted)
                self.assertLess(dlg.differenz_m2, 0)

                hist = ctx.repo.list_fortfuehrung_historie(vid)
                self.assertEqual([(h["ereignis_typ"], h["bemerkung"], h["bearbeiter"]) for h in hist],
                                 [("TEILFLAECHE_ZUSCHNITT", "UI-Test: Ecke an Feldweg", getpass.getuser())])
                self.assertLess(float(hist[0]["differenz_flaeche_m2"]), 0)
                # Tab „Vorgang“ (fachliche Sicht) zeigt den Zuschnitt mit Grund
                panel = self.ctrl.detail.tabs.panel("vorgang")
                panel.refresh()
                eintraege = [(e["aktion_text"], e["grund"]) for e in panel.akte.eintraege]
                self.assertIn(("Pachtfläche zugeschnitten", "UI-Test: Ecke an Feldweg"), eintraege)
            # Tab Pachtflächen (Issue #72): Spalte „Zuletzt bearbeitet“ und Abschnitt „Bearbeitungen“
            fl = self.ctrl.detail.tabs.panel("flaechen")
            ctx.set_vertrag(v, preferred_flaeche_id=fid)
            fl.refresh()
            spalte = [c.key for c in fl.F_COLUMNS].index("bearbeitet")
            self.assertTrue(fl.tbl.item(0, spalte).text().startswith("✎ "))
            self.assertEqual(fl.tbl_bearb.rowCount(), 1)
            self.assertEqual(fl.tbl_bearb.item(0, 5).text(), "UI-Test: Ecke an Feldweg")
            self.assertEqual(fl.sec_bearb.btn.text(), "Bearbeitungen (1)")

            # Bearbeitung mit den QGIS-Werkzeugen: nach dem Speichern Meldung und neuer Stand (Issue #72)
            from qgis.core import QgsFeatureRequest

            lm = ctx.layer_manager
            pf_layer = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
            self.ctrl.refresh_all()  # verbindet den Layer
            self.iface.bar.messages.clear()
            feat = next(pf_layer.getFeatures(QgsFeatureRequest().setFilterExpression(f'"id" = {fid}')))
            self.assertTrue(pf_layer.startEditing())
            pf_layer.changeGeometry(feat.id(), feat.geometry().buffer(-0.5, 2))
            self.assertTrue(pf_layer.commitChanges(), pf_layer.commitErrors())
            _APP.processEvents()
            self.assertTrue(any("protokolliert" in text for _t, text in self.iface.bar.messages),
                            self.iface.bar.messages)
            fl.refresh()
            self.assertEqual(fl.tbl_bearb.rowCount(), 2)
            self.assertEqual(fl.tbl_bearb.item(0, 1).text(), ctx.db.config.user)
        finally:
            ctx.layer_manager.zeichenansicht_beenden()
            canvas.setMapTool(pan)
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_20_flurstueck_suche_issue_66(self):
        """Suchfeld im Tab Flurstücke: auswählen, zoomen, Verträge; mehrere Nummern, Eigentümer, Filter, Verlauf."""
        from qgis_plugin.kommunal_pacht.ui.panels import flurstuecke_panel as fp_mod

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        ok, msg = lm.load_all_layers()
        self.assertTrue(ok, msg)
        alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
        panel = self.ctrl.navigator.tabs.panel("flurstuecke")
        s = QSettings()
        verlauf_vorher = s.value(fp_mod.S_VERLAUF)
        filter_vorher = lm.get_current_alkis_filter()
        with ctx.db.get_cursor() as cur:
            # zwei verpachtete Flurstücke – eindeutig über Gemarkungsnummer und Flur
            cur.execute("""
                SELECT DISTINCT f.gml_id, f.gemarkungsnummer, f.flurnummer, f.flurstuecksnummer_kurz, f.eigentuemer_alkis
                FROM pacht.pacht_flurstueck_ref r
                JOIN public.v_alkis_flurstuecke_aktuell f ON f.gml_id = r.alkis_gml_id
                WHERE r.status_zuordnung = 'AKTIV' ORDER BY f.gml_id LIMIT 2;""")
            fs = cur.fetchall()
        self.assertEqual(len(fs), 2, "zu wenige verpachtete Flurstücke für den Test")

        def text(f):
            return f"{f['gemarkungsnummer']} Flur {f['flurnummer']} {f['flurstuecksnummer_kurz']}"

        def ausgewaehlt():
            return sorted(str(f["gml_id"]) for f in alkis.selectedFeatures())

        try:
            s.remove(fp_mod.S_VERLAUF)
            lm.apply_alkis_filter("")
            alkis.removeSelection()
            # 1. ein Flurstück: ausgewählt, Karte zeigt es, Verträge darunter
            panel.suchen(text(fs[0]))
            self.assertEqual(ausgewaehlt(), [fs[0]["gml_id"]])
            self.assertTrue(self.iface.canvas.extent().contains(alkis.boundingBoxOfSelected()))
            _APP.processEvents()
            self.assertGreaterEqual(panel.tbl_v.rowCount(), 1)
            self.assertIn("Suche", panel.lbl_quelle.text())
            self.assertIn(fs[0]["flurstuecksnummer_kurz"], panel.lbl_flst.text())
            self.assertTrue(panel.tbl_treffer.isHidden())
            # 2. mehrere Nummern, eine davon unbekannt
            panel.suchen(f"{text(fs[0])}, {text(fs[1])}, 99999999")
            self.assertEqual(ausgewaehlt(), sorted([fs[0]["gml_id"], fs[1]["gml_id"]]))
            self.assertIn("Nicht gefunden: 99999999", panel.lbl_suche.text())
            # 3. Eigentümer: Trefferliste, „Alle auswählen“
            eig = (fs[0]["eigentuemer_alkis"] or "")[:6].strip()
            panel.suchen(eig)
            if not panel.tbl_treffer.isHidden():
                self.assertGreater(len(panel._treffer), 1)
                panel.btn_alle.click()
            self.assertIn(fs[0]["gml_id"], ausgewaehlt())
            # 4. durch den Kartenfilter ausgeblendet: gefunden, mit Hinweis; Verträge trotzdem
            lm.apply_alkis_filter(f"\"gml_id\" <> '{fs[0]['gml_id']}'")
            panel.suchen(text(fs[0]))
            self.assertEqual(ausgewaehlt(), [])
            self.assertIn("Kartenfilter", panel.lbl_suche.text())
            _APP.processEvents()
            self.assertGreaterEqual(panel.tbl_v.rowCount(), 1)
            lm.apply_alkis_filter("")
            # 5. kein Treffer: Hinweis, Auswahl bleibt
            panel.suchen(text(fs[1]))
            panel.suchen("Zzqx nicht vorhanden 12345678")
            self.assertIn("Kein aktuelles Flurstück", panel.lbl_suche.text())
            self.assertEqual(ausgewaehlt(), [fs[1]["gml_id"]])
            # 6. Verlauf: neueste zuerst, ohne Doppelungen, höchstens 10, Auswahl startet die Suche
            verlauf = fp_mod.lese_verlauf()
            self.assertEqual(verlauf[0], "Zzqx nicht vorhanden 12345678")
            self.assertEqual(verlauf.count(text(fs[0])), 1)
            for i in range(12):
                fp_mod.merke_suche(f"Test {i}")
            self.assertEqual(len(fp_mod.lese_verlauf()), 10)
            panel._verlauf_laden([text(fs[0])])
            panel.cb_suche.setCurrentIndex(0)
            panel.cb_suche.activated.emit(0)
            self.assertEqual(ausgewaehlt(), [fs[0]["gml_id"]])
            # andere Auswahl in der Karte ersetzt das Suchergebnis
            alkis.selectByExpression(f"\"gml_id\" = '{fs[1]['gml_id']}'")
            panel._aktualisiere_vertraege()
            self.assertIsNone(panel._suche)
        finally:
            alkis.removeSelection()
            lm.apply_alkis_filter(filter_vorher)
            if verlauf_vorher is None:
                s.remove(fp_mod.S_VERLAUF)
            else:
                s.setValue(fp_mod.S_VERLAUF, verlauf_vorher)

    def test_21_sonstige_dokumente_issue_69(self):
        """Dialog mit Pflichtfeldern und Vorschlägen, Tab Dokumente, Stammdaten-Seite, Tooltip der Vertragsliste."""
        from pathlib import Path
        import tempfile
        from unittest import mock

        from qgis.PyQt.QtCore import QDate

        from pachtkern import dokumente as dok
        from qgis_plugin.kommunal_pacht.ui import sonstiges_dokument_dialog as sdd
        from qgis_plugin.kommunal_pacht.ui.panels.vertraege_panel import dok_symbole, dok_tooltip
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog

        ctx = self.ctrl.ctx
        sd = ctx.stammdaten
        regeln_vorher = sd.sonstige_einstellungen()
        ablage_vorher = sd.dokument_ablage()
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UISONST-P', 'UI-Sonstige') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UISONST-69', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                datei = Path(tmp) / "beschluss.pdf"
                datei.write_bytes(b"%PDF-Beschluss")
                sd.set_dokument_ablage(dok.ABLAGE_DB)
                sd.set_sonstige_einstellungen(dok.SONSTIGE_ENDUNGEN_STANDARD, 25, ["Kündigung", "Beschluss"])
                v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
                ctx.set_vertrag(v)
                self.assertTrue(self.ctrl.actions.get("dokument_neu").isEnabled())

                # Stammdaten-Seite zeigt die Einstellungen und speichert Änderungen
                dlg_sd = StammdatenDialog(sd)
                seite = dlg_sd.seite("Sonstige Dokumente")
                self.assertIn("pdf", seite.ed_endungen.text())
                self.assertEqual(seite.vorschlaege(), ["Kündigung", "Beschluss"])
                seite.liste.addItem(seite._eintrag("Protokoll"))
                seite.sp_max.setValue(10)
                self.assertTrue(seite.speichern())
                self.assertEqual((sd.sonstige_einstellungen()["max_mb"], sd.sonstige_einstellungen()["vorschlaege"]),
                                 (10.0, ["Kündigung", "Beschluss", "Protokoll"]))
                dlg_sd.close()

                # Dialog: Vorschläge, Pflichtfelder, Speichern
                dlg = sdd.SonstigesDokumentDialog(ctx.dokumente, v)
                self.assertEqual([dlg.cb_bezeichnung.itemText(i) for i in range(dlg.cb_bezeichnung.count())],
                                 ["Kündigung", "Beschluss", "Protokoll"])
                self.assertEqual(dlg.de_datum.date(), QDate.currentDate())
                dlg.ed_datei.setText(str(datei))
                dlg.cb_bezeichnung.setEditText("")
                with mock.patch.object(sdd.QMessageBox, "warning") as warnung:
                    dlg._speichern()
                self.assertIn("Bezeichnung", warnung.call_args[0][2])
                self.assertNotEqual(dlg.result(), dlg.Accepted)
                dlg.cb_bezeichnung.setCurrentIndex(1)
                dlg.cb_bezeichnung.setEditText(dlg.cb_bezeichnung.currentText() + " GR 2025/14")
                dlg.de_datum.setDate(QDate(2025, 5, 2))
                dlg.ed_bemerkung.setPlainText("öffentliche Sitzung")
                dlg._speichern()
                self.assertEqual(dlg.result(), dlg.Accepted)

                # Tab Dokumente: Zeile mit Bezeichnung, Datum, Bemerkung; „Angaben ändern“ nur hier aktiv
                panel = self.ctrl.detail.tabs.panel("dokumente")
                panel.refresh()
                self.assertEqual(panel.tbl.rowCount(), 1)
                panel.tbl.select_and_show(0)
                self.assertEqual(panel.tbl.item(0, 1).text(), "Beschluss GR 2025/14")
                self.assertEqual(panel.tbl.item(0, 2).text(), "02.05.2025")
                self.assertTrue(panel.act_angaben.isEnabled())
                self.assertFalse(panel.act_aktiv.isEnabled())
                d = panel.tbl.selected_payload()
                dlg2 = sdd.SonstigesDokumentDialog(ctx.dokumente, v, dokument=d)
                self.assertEqual(dlg2.cb_bezeichnung.currentText(), "Beschluss GR 2025/14")
                dlg2.ed_bemerkung.setPlainText("Niederschrift liegt bei")
                dlg2._speichern()
                self.assertEqual(ctx.dokumente.list_dokumente(vid)[0]["bemerkung"], "Niederschrift liegt bei")
                ctx.dokumente.replace_dokumente(vid, "LAGEPLAN", [{"titel": "Lageplan", "dateiname": "lp.svg",
                                                                    "mime_type": "image/svg+xml", "inhalt": b"<svg/>"}])
                panel.refresh()
                zeile = next(i for i in range(panel.tbl.rowCount()) if panel.tbl.item(i, 0).text() == "Lageplan")
                panel.tbl.select_and_show(zeile)
                self.assertFalse(panel.act_angaben.isEnabled())

                # Vertragsliste: Symbol und Bezeichnung im Tooltip
                v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
                self.assertIn("📎", dok_symbole(v))
                self.assertIn("Beschluss GR 2025/14", dok_tooltip(v))
        finally:
            sd.set_dokument_ablage(*ablage_vorher)
            sd.set_sonstige_einstellungen(regeln_vorher["endungen"], regeln_vorher["max_mb"], regeln_vorher["vorschlaege"])
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_22_pachtflaeche_beenden_loeschen_issue_75(self):
        """Tab Pachtflächen: Mehrfachauswahl, Aktionen je Zustand, Dialog mit Pauschalpacht, Beendete anzeigen."""
        from unittest import mock

        from qgis.PyQt.QtCore import QItemSelectionModel
        from qgis.PyQt.QtWidgets import QMessageBox

        from pachtkern.pachtflaeche_status import BEENDEN, LOESCHEN, REAKTIVIEREN
        from qgis_plugin.kommunal_pacht.ui import pachtflaeche_status_dialog as psd

        ctx = self.ctrl.ctx
        akt = self.ctrl.actions
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid LIMIT 3;")
            gml = [r["gml_id"] for r in cur.fetchall()]
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UISTAT-P', 'UI-Status') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtzins_pauschal_eur) "
                        "VALUES ('UISTAT-75', %s, '2024-01-01', 500) RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        panel = self.ctrl.detail.tabs.panel("flaechen")
        try:
            ids = [ctx.repo.create_pacht_flaeche_from_alkis(vid, f"UI-Los {i}", "ACKER", 400.0, [g])
                   for i, g in enumerate(gml, start=1)]
            panel.chk_beendete.setChecked(False)
            ctx.set_vertrag(next(v for v in ctx.repo.list_vertraege() if v["id"] == vid))
            panel.refresh()

            def markiere(*zeilen):
                panel.tbl.clearSelection()
                for r in zeilen:
                    panel.tbl.selectionModel().select(panel.tbl.model().index(r, 0),
                                                      QItemSelectionModel.Select | QItemSelectionModel.Rows)
                _APP.processEvents()

            markiere(0, 1)
            self.assertEqual(len(ctx.ausgewaehlte_flaechen), 2)
            self.assertEqual([akt.get(a).isEnabled() for a in ("edit_flaeche", "flaeche_beenden",
                                                               "flaeche_reaktivieren", "flaeche_loeschen")],
                             [False, True, False, True])

            # Beenden mit Pauschalpacht-Anpassung; Grund ist Pflicht
            dlg = psd.PachtflaecheStatusDialog(ctx.pachtflaeche_status, ids[:2], BEENDEN)
            self.assertEqual(dlg.sp_pauschal.value(), 500.0)
            self.assertFalse(dlg.lbl_letzte.isVisibleTo(dlg))
            with mock.patch.object(psd.QMessageBox, "warning") as warnung:
                dlg._ausfuehren()
            self.assertIn("Grund", warnung.call_args[0][2])
            dlg.ed_grund.setText("Teilrückgabe")
            dlg.sp_pauschal.setValue(350)
            dlg._ausfuehren()
            self.assertEqual(dlg.result(), dlg.Accepted)
            ctx.set_vertrag(next(v for v in ctx.repo.list_vertraege() if v["id"] == vid))
            panel.refresh()
            self.assertEqual(panel.tbl.rowCount(), 1)
            self.assertEqual(panel.chk_beendete.text(), "Beendete anzeigen (2)")
            self.assertEqual(float(ctx.current_vertrag["pachtzins_pauschal_eur"]), 350.0)

            # Beendete anzeigen: ausgegraut mit Datum; nur „Wieder aktivieren“ und „Löschen“ möglich
            panel.chk_beendete.setChecked(True)
            self.assertEqual(panel.tbl.rowCount(), 3)
            beendet = [r for r in range(3) if "(beendet" in panel.tbl.item(r, 0).text()]
            self.assertEqual(len(beendet), 2)
            markiere(*beendet)
            self.assertEqual([akt.get(a).isEnabled() for a in ("edit_flaeche", "flaeche_beenden",
                                                               "flaeche_reaktivieren", "flaeche_loeschen")],
                             [False, False, True, True])
            dlg = psd.PachtflaecheStatusDialog(ctx.pachtflaeche_status, ids[:1], REAKTIVIEREN)
            dlg.ed_grund.setText("doch weiter")
            dlg._ausfuehren()

            # Endgültig löschen der übrigen aktiven: Hinweis „keine aktive Fläche mehr“, Rückfrage
            dlg = psd.PachtflaecheStatusDialog(ctx.pachtflaeche_status, [ids[0], ids[2]], LOESCHEN)
            self.assertTrue(dlg.lbl_letzte.isVisibleTo(dlg))
            dlg.ed_grund.setText("doppelt erfasst")
            with mock.patch.object(psd.QMessageBox, "question", return_value=QMessageBox.Yes):
                dlg._ausfuehren()
            self.assertEqual(dlg.result(), dlg.Accepted)

            # Historie (im Tab „Vorgang“ als fachliche Schritte; hier die zugrunde liegenden Einträge)
            hist = ctx.repo.list_fortfuehrung_historie(vid)
            self.assertEqual(sorted(h["ereignis_typ"] for h in hist),
                             ["PACHTFLAECHE_BEENDET", "PACHTFLAECHE_BEENDET", "PACHTFLAECHE_GELOESCHT",
                              "PACHTFLAECHE_GELOESCHT", "PACHTFLAECHE_REAKTIVIERT"])
            self.assertIn("UI-Los 1", [h["los_bezeichnung"] for h in hist])
        finally:
            panel.chk_beendete.setChecked(False)
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_23_doppelklick_vertragsliste_issue_78(self):
        """Doppelklick: Vertrag-Nr. -> erste Pachtfläche in der Karte; Pächter -> Tab Pächter mit Auswahl."""
        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        ok, msg = lm.load_all_layers()
        self.assertTrue(ok, msg)
        nav = self.ctrl.navigator
        nav.tabs.show_panel("vertraege")
        vp = nav.tabs.panel("vertraege")
        vp.ed_search.clear()
        vp.refresh()
        pf_layer = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
        # Vertrag mit mehreren aktiven Pachtflächen
        v = next(x for x in ctx.repo.list_vertraege()
                 if len([f for f in ctx.repo.list_flaechen_for_vertrag(x["id"]) if f.get("aktiv", True)]) >= 2)
        erste = min(f["pacht_flaeche_id"] for f in ctx.repo.list_flaechen_for_vertrag(v["id"]) if f.get("aktiv", True))
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIDOPPEL-78', %s, '2024-01-01') RETURNING id;", (v["paechter_id"],))
            leer_id = cur.fetchone()["id"]
        try:
            vp.refresh()

            def doppelklick(vertrag_id, spalte):
                row = vp.table.find_row(lambda d: d and d["id"] == vertrag_id)
                self.assertGreaterEqual(row, 0)
                vp.table.select_and_show(row)
                _APP.processEvents()
                vp._on_double_click(vp.table.model().index(row, spalte))
                _APP.processEvents()

            doppelklick(v["id"], vp.NR_SPALTE)
            self.assertEqual(ctx.current_vertrag["id"], v["id"])
            self.assertEqual(sorted(pf_layer.selectedFeatureIds()), [erste])
            self.assertTrue(self.iface.canvas.extent().intersects(pf_layer.boundingBoxOfSelected()))
            fl = self.ctrl.detail.tabs.panel("flaechen")
            self.assertIs(self.ctrl.detail.tabs.currentWidget(), fl)
            self.assertEqual(fl.tbl.selected_payload()["pacht_flaeche_id"], erste)

            # Pächter: auch wenn im Tab Pächter ein Suchtext steht, der ihn ausblendet
            pp = nav.tabs.panel("paechter")
            nav.tabs.show_panel("paechter")
            pp.ed_search.setText("zzz-niemand")
            nav.tabs.show_panel("vertraege")
            doppelklick(v["id"], vp.PAECHTER_SPALTE)
            self.assertIs(nav.tabs.currentWidget(), pp)
            self.assertEqual(pp.ed_search.text(), "")
            self.assertEqual(pp.tbl.selected_payload()["id"], v["paechter_id"])

            # Vertrag ohne aktive Pachtfläche: Zoom auf den Vertrag mit Hinweis
            nav.tabs.show_panel("vertraege")
            self.iface.bar.messages.clear()
            doppelklick(leer_id, vp.NR_SPALTE)
            self.assertTrue(any("keine aktive Pachtfläche" in t for _h, t in self.iface.bar.messages))
        finally:
            pf_layer.removeSelection()
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (leer_id,))

    def test_24_aufgaben_issue_84_177(self):
        """Aufgaben (früher Erinnerungen): Detail-Tab, Dialog (relativ, Wiederholung, Kategorie, Priorität),
        freie Aufgabe ohne Termin, Abschnitt im Tab Aufgaben, Vertragsliste, Stammdaten, Anmeldename, Hinweis."""
        from datetime import date, timedelta
        from unittest import mock

        from qgis.PyQt.QtCore import QDate

        from pachtkern import aufgaben as au
        from qgis_plugin.kommunal_pacht.ui import aufgabe_dialog as ad
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog

        ctx = self.ctrl.ctx
        dienst = ctx.aufgaben
        regeln_vorher = dienst.einstellungen()
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIAUFG-P', 'UI-Aufgabe') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtende, "
                        "kuendigungsfrist_monate) VALUES ('UIAUFG-177', %s, '2024-01-01', '2030-09-30', 6) RETURNING id;",
                        (partei,))
            vid = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.ersteller (name, anmeldename) VALUES ('UI Bearbeiterin 177', 'ui-login-177') "
                        "RETURNING id;")
            ersteller = cur.fetchone()["id"]
        try:
            # Stammdaten-Seite „Aufgaben“; Anmeldename auf der Seite „Ersteller“
            sd = StammdatenDialog(ctx.stammdaten)
            seite = sd.seite("Aufgaben")
            seite.sp_vorlauf.setValue(21)
            seite.vorschlag_liste.setzen(["Pachtzins prüfen", "Begehung"])
            seite.kategorie_liste.setzen(["Fristen", "UI-Kategorie"])
            self.assertTrue(seite.speichern())
            ers = sd.seite("Ersteller")
            ers.laden()
            self.assertIn("ui-login-177", [ers.tbl.item(r, 4).text() for r in range(ers.tbl.rowCount())])
            sd.close()
            self.assertEqual(dienst.einstellungen(), {"vorschlaege": ["Pachtzins prüfen", "Begehung"],
                                                      "kategorien": ["Fristen", "UI-Kategorie"], "vorlauf_tage": 21})
            self.assertEqual(dienst.ich("UI-LOGIN-177"), "UI Bearbeiterin 177")
            self.assertIsNone(dienst.ich("niemand-177"))

            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            ctx.set_vertrag(v)
            panel = self.ctrl.detail.tabs.panel("vertrag_aufgaben")
            panel.refresh()
            self.assertEqual(panel.tbl.rowCount(), 0)
            self.assertTrue(panel.act_neu.isEnabled())

            # Dialog: Vorschläge, Kategorien, Standard-Vorlauf, relative Vorschau, keine Wiederholung bei relativ;
            # Zuständig vorbelegt mit dem Bearbeiter zum Anmeldenamen
            with mock.patch.object(au, "anmeldename", return_value="ui-login-177"):
                dlg = ad.AufgabeDialog(dienst, vertrag=v)
            self.assertEqual(dlg.cb_zustaendig.currentText(), "UI Bearbeiterin 177")
            self.assertEqual([dlg.cb_titel.itemText(i) for i in range(dlg.cb_titel.count())],
                             ["Pachtzins prüfen", "Begehung"])
            self.assertIn("UI-Kategorie", [dlg.cb_kategorie.itemText(i) for i in range(dlg.cb_kategorie.count())])
            self.assertEqual(dlg.sp_vorlauf.value(), 21)
            dlg.cb_bezug.setCurrentIndex(dlg.cb_bezug.findData(au.KUENDIGUNG))
            dlg.sp_versatz.setValue(1)
            self.assertIn("28.02.2030", dlg.lbl_berechnet.text())
            self.assertFalse(dlg.cb_wiederholung.isEnabled())
            dlg.cb_bezug.setCurrentIndex(dlg.cb_bezug.findData(au.FEST))
            dlg.cb_titel.setEditText("")
            with mock.patch.object(ad.QMessageBox, "warning") as warnung:
                dlg._speichern()
            self.assertIn("Titel", warnung.call_args[0][2])
            dlg.cb_titel.setEditText("Pachtzins prüfen")
            dlg.de_faellig.setDate(QDate.currentDate().addDays(5))
            dlg.cb_wiederholung.setCurrentIndex(dlg.cb_wiederholung.findData(au.JAHRE))
            self.assertFalse(dlg.sp_jahre.isHidden())
            dlg.sp_jahre.setValue(3)
            dlg.cb_kategorie.setCurrentText("UI-Kategorie")
            dlg.cb_prioritaet.setCurrentIndex(dlg.cb_prioritaet.findData(au.HOCH))
            dlg._speichern()
            self.assertEqual(dlg.result(), dlg.Accepted)
            gespeichert = dienst.get(dlg.aufgabe_id)
            self.assertEqual((gespeichert["kategorie"], gespeichert["prioritaet"], gespeichert["vertrag_id"]),
                             ("UI-Kategorie", au.HOCH, vid))
            # unbefristeter Vertrag: relative Aufgabe abgelehnt
            dlg2 = ad.AufgabeDialog(dienst, vertrag=dict(v, pachtende=None))
            dlg2.cb_bezug.setCurrentIndex(dlg2.cb_bezug.findData(au.PACHTENDE))
            self.assertIn("unbefristet", dlg2.lbl_hinweis.text())
            # freie Aufgabe: nur festes Datum oder ohne Termin
            dlg3 = ad.AufgabeDialog(dienst)
            self.assertEqual([dlg3.cb_bezug.itemData(i) for i in range(dlg3.cb_bezug.count())], [au.FEST, au.OHNE])

            # Detail-Tab
            ctx.data_changed.emit()
            panel.refresh()
            self.assertEqual(panel.tbl.rowCount(), 1)
            self.assertEqual(panel.tbl.item(0, 6).text(), "alle 3 Jahre")
            panel.tbl.select_and_show(0)
            self.assertTrue(panel.act_erledigt.isEnabled())

            # Tab Aufgaben: Abschnitt mit fälliger Aufgabe; Vertragsliste mit 🔔 und Filter
            aufg = self.ctrl.navigator.tabs.panel("aufgaben")
            aufg.refresh()
            self.assertFalse(aufg.sec_e.isHidden())
            zeilen = [aufg.tbl_e.item(r, 2).text() for r in range(aufg.tbl_e.rowCount())]
            self.assertIn("UIAUFG-177", zeilen)
            vp = self.ctrl.navigator.tabs.panel("vertraege")
            vp.ed_search.setText("UIAUFG-177")
            vp.refresh()
            self.assertIn("🔔", vp.table.item(0, vp.NR_SPALTE).text())
            vp.ed_search.clear()

            # freie Aufgabe ohne Termin über „Neu …“ im Tab Aufgaben: steht sofort in der Liste
            def anlegen(d):
                d.cb_titel.setEditText("UI177 freie Aufgabe")
                d.cb_bezug.setCurrentIndex(d.cb_bezug.findData(au.OHNE))
                d._speichern()
                return d.result()

            with mock.patch.object(ad.AufgabeDialog, "exec_", anlegen):
                aufg.aufgaben.act_neu.trigger()
            aufg.refresh()
            frei = [aufg.tbl_e.item(r, 0).text() for r in range(aufg.tbl_e.rowCount())
                    if aufg.tbl_e.item(r, 1).text() == "UI177 freie Aufgabe"]
            self.assertEqual(frei, ["ohne Termin"])

            # Erledigen im Tab Aufgaben: Folgeaufgabe in 3 Jahren, nicht mehr fällig
            r = [aufg.tbl_e.item(i, 2).text() for i in range(aufg.tbl_e.rowCount())].index("UIAUFG-177")
            aufg.tbl_e.select_and_show(r)
            with mock.patch.object(ad.QInputDialog, "getText", return_value=("erledigt", True)), \
                    mock.patch.object(ad.QMessageBox, "information") as info:
                aufg.aufgaben.erledigen()
            folge = au.naechste_faelligkeit(date.today() + timedelta(days=5), au.JAHRE, 3)
            self.assertIn(f"{folge:%d.%m.%Y}", info.call_args[0][2])
            aufg.refresh()
            self.assertNotIn("UIAUFG-177", [aufg.tbl_e.item(r, 2).text() for r in range(aufg.tbl_e.rowCount())])
            panel.chk_erledigte.setChecked(True)
            self.assertEqual(panel.tbl.rowCount(), 2)
            # Verwerfen beendet die Serie: keine weitere Folgeaufgabe
            offen = next(r for r in range(panel.tbl.rowCount()) if not panel.tbl.item(r, 0).data(Qt.UserRole)
                         .get("erledigt_am"))
            panel.tbl.select_and_show(offen)
            with mock.patch.object(ad.QInputDialog, "getText", return_value=("hinfällig", True)):
                panel.verwerfen()
            panel.refresh()
            self.assertEqual(panel.tbl.rowCount(), 2)
            self.assertTrue(any("verworfen" in panel.tbl.item(r, 2).text() for r in range(2)))
            panel.chk_erledigte.setChecked(False)

            # Hinweis beim Verbinden: einmal je Sitzung
            dienst.speichern({"vertrag_id": vid, "titel": "Sofort", "faellig_am": date.today(), "vorlauf_tage": 0})
            self.ctrl._aufgaben_gemeldet = False
            self.iface.bar.messages.clear()
            self.ctrl._aufgaben_melden()
            self.ctrl._aufgaben_melden()
            hinweise = [t for _h, t in self.iface.bar.messages if "fällig" in t]
            self.assertEqual(len(hinweise), 1)
        finally:
            dienst.set_einstellungen(regeln_vorher["vorschlaege"], regeln_vorher["vorlauf_tage"],
                                     regeln_vorher["kategorien"])
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel LIKE 'UI177%%';")
                cur.execute("DELETE FROM pacht.ersteller WHERE id = %s;", (ersteller,))
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_24b_aufgabenliste_filter_notizen_issue_177(self):
        """Teil 2: Aufgabenliste (fällig/laufend/abgeschlossen, meine, Kategorie, Priorität), Verwerfen und Wieder
        öffnen, Notizen im Dialog, abgeschlossene schreibgeschützt, Menü „Neue Aufgabe …“."""
        from datetime import date, timedelta
        from unittest import mock

        from pachtkern import aufgaben as au
        from qgis_plugin.kommunal_pacht.ui import aufgabe_dialog as ad
        from qgis_plugin.kommunal_pacht.ui import aufgaben_liste as al

        ctx = self.ctrl.ctx
        dienst = ctx.aufgaben
        heute = date.today()
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.ersteller (name, anmeldename) VALUES ('UI Liste 177', 'ui-liste-177') "
                        "RETURNING id;")
            ersteller = cur.fetchone()["id"]
        liste = self.ctrl.navigator.tabs.panel("aufgaben").aufgaben
        vorher = {k: liste.cb_ansicht.currentData() if k == "ansicht" else None for k in ("ansicht",)}
        try:
            faellig = dienst.speichern({"titel": "UI177L fällig meine", "faellig_am": heute, "vorlauf_tage": 0,
                                        "zustaendig": "UI Liste 177", "kategorie": "Kontrolle",
                                        "prioritaet": au.HOCH})
            spaeter = dienst.speichern({"titel": "UI177L später", "faellig_am": heute + timedelta(days=90),
                                        "vorlauf_tage": 7, "zustaendig": "Jemand anderes", "kategorie": "Fristen"})

            def titel():
                liste.refresh()
                return sorted(liste.tbl.item(r, 1).text() for r in range(liste.tbl.rowCount())
                              if liste.tbl.item(r, 1).text().startswith("UI177L"))

            with mock.patch.object(au, "anmeldename", return_value="ui-liste-177"):
                liste.filter_setzen(ansicht=al.FAELLIG, zustaendig=al.ALLE, kategorie=al.ALLE, prioritaet="")
                self.assertEqual(titel(), ["UI177L fällig meine"])
                liste.filter_setzen(ansicht=al.LAUFEND)
                self.assertEqual(titel(), ["UI177L fällig meine", "UI177L später"])
                self.assertIn("Meine (UI Liste 177)", [liste.cb_zustaendig.itemText(i)
                                                       for i in range(liste.cb_zustaendig.count())])
                liste.filter_setzen(zustaendig=al.MEINE)
                self.assertEqual(titel(), ["UI177L fällig meine"])
                liste.filter_setzen(zustaendig=al.ALLE, kategorie="Fristen")
                self.assertEqual(titel(), ["UI177L später"])
                liste.filter_setzen(kategorie=al.ALLE, prioritaet=au.HOCH)
                self.assertEqual(titel(), ["UI177L fällig meine"])
                liste.filter_setzen(prioritaet="")

                # Verwerfen in der Liste, danach unter „Abgeschlossene“ wieder öffnen
                r = next(i for i in range(liste.tbl.rowCount()) if liste.tbl.item(i, 1).text() == "UI177L später")
                liste.tbl.select_and_show(r)
                with mock.patch.object(ad.QInputDialog, "getText", return_value=("entfällt", True)):
                    liste.act_verwerfen.trigger()
                self.assertEqual(titel(), ["UI177L fällig meine"])
                liste.filter_setzen(ansicht=al.ABGESCHLOSSEN)
                self.assertEqual(titel(), ["UI177L später"])
                self.assertTrue(liste.act_oeffnen.isVisible())
                liste.tbl.select_and_show(next(i for i in range(liste.tbl.rowCount())
                                               if liste.tbl.item(i, 1).text() == "UI177L später"))
                self.assertIn("verworfen", liste.tbl.item(liste.tbl.currentRow(), 5).text())
                # abgeschlossene: Dialog schreibgeschützt, Notizen möglich
                dlg = ad.AufgabeDialog(dienst, aufgabe=liste.tbl.selected_payload())
                self.assertTrue(dlg.abgeschlossen)
                self.assertFalse(dlg.tabs.widget(0).isEnabled())
                self.assertIn("verworfen am", dlg.lbl_verlauf.text())
                self.assertTrue(dlg.notiz_hinzufuegen("Nachtrag zur verworfenen Aufgabe"))
                dlg.close()
                liste.act_oeffnen.trigger()
                self.assertEqual(titel(), [])
                self.assertEqual(dienst.get(spaeter)["status"], au.OFFEN)

            # Notizen im Dialog: neue Aufgabe erst nach dem Speichern, sonst sofort gespeichert
            neu = ad.AufgabeDialog(dienst)
            self.assertFalse(neu.btn_notiz.isEnabled())
            dlg = ad.AufgabeDialog(dienst, aufgabe=dienst.get(faellig))
            self.assertEqual(dlg.tabs.tabText(1), "Notizen")
            dlg.ed_notiz.setPlainText("Pächter angerufen")
            dlg.btn_notiz.click()
            self.assertEqual(dlg.tabs.tabText(1), "Notizen (1)")
            self.assertIn("Pächter angerufen", dlg.lst_notizen.item(0).text())
            self.assertEqual(dlg.ed_notiz.toPlainText(), "")
            with mock.patch.object(ad.QMessageBox, "information") as hinweis:
                self.assertFalse(dlg.notiz_hinzufuegen("  "))
            hinweis.assert_called_once()
            dlg.close()

            # Menü „Neue Aufgabe …“ legt eine freie Aufgabe an und zeigt den Tab Aufgaben
            def anlegen(d):
                d.cb_titel.setEditText("UI177L aus dem Menü")
                d.cb_bezug.setCurrentIndex(d.cb_bezug.findData(au.OHNE))
                d._speichern()
                return d.result()

            self.assertIn(self.ctrl.actions.get("aufgabe_neu"), self.ctrl.menue_aktionen())
            with mock.patch.object(ad.AufgabeDialog, "exec_", anlegen):
                self.ctrl.actions.get("aufgabe_neu").trigger()
            self.assertTrue(any(a["titel"] == "UI177L aus dem Menü" for a in dienst.list_faellig()))
        finally:
            liste.filter_setzen(ansicht=vorher["ansicht"] or al.FAELLIG, zustaendig=al.ALLE, kategorie=al.ALLE,
                                prioritaet="")
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel LIKE 'UI177L%%';")
                cur.execute("DELETE FROM pacht.ersteller WHERE id = %s;", (ersteller,))

    def test_24c_aufgabe_aus_auswahl_issue_177(self):
        """Teil 3: Aufgabe aus markierten Verträgen, Pächtern, Pachtlosen und der räumlichen Abfrage; Reiter Liste
        (Vorschau, abhaken, Notiz, entfernen, Vertrag öffnen); Liste am Vertrag sichtbar."""
        from unittest import mock

        from pachtkern import aufgaben as au
        from qgis_plugin.kommunal_pacht.core import raeumliche_abfrage as ra
        from qgis_plugin.kommunal_pacht.ui import aufgabe_dialog as ad
        from qgis_plugin.kommunal_pacht.ui.raeumliche_abfrage_dialog import RaeumlicheAbfrageDialog

        ctx = self.ctrl.ctx
        dienst = ctx.aufgaben
        gml = self._freies_flurstueck(ctx)
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIAUSW-P', 'UI-Auswahl') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            vids = []
            for nr in ("UIAUSW-1", "UIAUSW-2"):
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
                vids.append(cur.fetchone()["id"])

        def speichern(d):
            d._speichern()
            return d.result()

        def letzte():
            return dienst.get(max(a["id"] for a in dienst.liste() if a["titel"].startswith("UI177A")))

        try:
            fid = ctx.repo.create_pacht_flaeche_from_alkis(vids[0], "UI177A Los", "ACKER", 400.0, [gml])

            # Vertragsliste: zwei markierte Verträge -> Aufgabe mit zwei Verträgen
            vp = self.ctrl.navigator.tabs.panel("vertraege")
            vp.ed_search.setText("UIAUSW-")
            vp.refresh()
            vp.table.selectAll()
            self.assertEqual(len(vp.table.selected_payloads()), 2)

            def vertraege(d):
                self.assertEqual(d.tabs.tabText(1), "Liste (2)")
                self.assertIn("Liste: 2 Verträge", d.lbl_bezug.text())
                d.cb_titel.setEditText("UI177A Verträge prüfen")
                return speichern(d)

            with mock.patch.object(ad.AufgabeDialog, "exec_", vertraege):
                vp.aufgabe_aus_auswahl()
            a = letzte()
            self.assertEqual((a["titel"], a["objekte_anzahl"]), ("UI177A Verträge prüfen", 2))
            self.assertTrue(any("2 Verträge" in t for _h, t in self.iface.bar.messages))
            vp.ed_search.clear()

            # Vorschau: Objekte entfernen; leere Liste wird nicht gespeichert
            dlg = ad.AufgabeDialog(dienst, objekte=(au.VERTRAG, vids), titel_vorschlag="UI177A leer")
            self.assertEqual(dlg.cb_titel.currentText(), "UI177A leer")
            dlg.liste.tbl.selectAll()
            self.assertEqual(dlg.liste.entfernen(), 2)
            self.assertEqual(dlg.tabs.tabText(1), "Liste (0)")
            with mock.patch.object(ad.QMessageBox, "warning") as warnung:
                dlg._speichern()
            self.assertIn("Liste ist leer", warnung.call_args[0][2])
            dlg.close()
            # ohne Auswahl: Hinweis statt Dialog
            with mock.patch.object(ad.QMessageBox, "information") as hinweis:
                self.assertIsNone(ad.aufgabe_aus_auswahl(None, dienst, au.PAECHTER, []))
            self.assertIn("Pächter markieren", hinweis.call_args[0][2])

            # Pächterliste
            pp = self.ctrl.navigator.tabs.panel("paechter")
            pp.refresh()
            pp.tbl.select_and_show(pp.tbl.find_row(lambda p: p and p.get("id") == partei))

            def paechter(d):
                d.cb_titel.setEditText("UI177A Pächter anschreiben")
                return speichern(d)

            with mock.patch.object(ad.AufgabeDialog, "exec_", paechter):
                pp.aufgabe_aus_auswahl()
            self.assertEqual([o["art"] for o in dienst.objekte(letzte()["id"])], [au.PAECHTER])

            # Pachtlose: im Tab Pachtflächen markiert
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vids[0])
            ctx.set_vertrag(v, preferred_flaeche_id=fid)
            self.assertEqual(self.ctrl.pachtlose_fuer_aufgabe(), [fid])

            def pachtlose(d):
                d.cb_titel.setEditText("UI177A Los begehen")
                return speichern(d)

            with mock.patch.object(ad.AufgabeDialog, "exec_", pachtlose):
                self.ctrl.actions.get("aufgabe_pachtlose").trigger()
            los_aufgabe = letzte()
            self.assertEqual([(o["art"], o["pacht_flaeche_id"]) for o in dienst.objekte(los_aufgabe["id"])],
                             [(au.PACHTLOS, fid)])

            # Räumliche Abfrage: Treffer als Aufgabe mit Verträgen bzw. Pachtlosen
            rdlg = RaeumlicheAbfrageDialog(ctx)
            rdlg.treffer = [ra.Treffer({"vertrag_id": vids[0], "pacht_flaeche_id": fid, "flaeche_m2": 400.0}),
                            ra.Treffer({"vertrag_id": vids[0], "pacht_flaeche_id": fid, "flaeche_m2": 400.0})]
            rdlg._knoepfe()
            self.assertTrue(rdlg.btn_aufgabe.isEnabled())

            def abfrage(d):
                self.assertTrue(d.cb_titel.currentText().startswith("Prüfung: Pachtflächen"))
                d.cb_titel.setEditText("UI177A " + d.cb_titel.currentText())
                return speichern(d)

            with mock.patch.object(ad.AufgabeDialog, "exec_", abfrage):
                rdlg.als_aufgabe(au.VERTRAG)
            self.assertEqual(letzte()["objekte_anzahl"], 1)  # ein Vertrag, nicht doppelt
            rdlg.close()

            # Reiter Liste einer vorhandenen Aufgabe: abhaken (sofort), Notiz, Vertrag öffnen, entfernen
            geoeffnet = []
            vertrag_aufgabe = next(a for a in dienst.liste() if a["titel"] == "UI177A Verträge prüfen")
            dlg = ad.AufgabeDialog(dienst, aufgabe=vertrag_aufgabe, vertrag_oeffnen=geoeffnet.append)
            liste = dlg.liste
            self.assertEqual(dlg.tabs.tabText(1), "Liste (0/2)")
            liste.tbl.item(0, 0).setCheckState(Qt.Checked)
            self.assertEqual(dlg.tabs.tabText(1), "Liste (1/2)")
            self.assertEqual(dienst.get(vertrag_aufgabe["id"])["objekte_erledigt"], 1)
            liste.tbl.selectRow(1)
            self.assertTrue(liste.notiz("Pächter verlängert"))
            self.assertEqual(liste.tbl.item(1, 3).text(), "Pächter verlängert")
            liste.tbl.selectRow(1)
            liste.oeffnen()
            self.assertEqual(geoeffnet, [vids[1]])
            liste.tbl.selectRow(1)
            with mock.patch.object(ad.QMessageBox, "question", return_value=ad.QMessageBox.Yes):
                self.assertEqual(liste.entfernen(), 1)
            self.assertEqual(dlg.tabs.tabText(1), "Liste (1/1)")
            dlg.close()

            # die Listen-Aufgaben stehen auch am Vertrag (Tab Aufgaben), mit Fortschritt
            panel = self.ctrl.detail.tabs.panel("vertrag_aufgaben")
            panel.refresh()
            bezug = {panel.tbl.item(r, 1).text(): panel.tbl.item(r, 7).text() for r in range(panel.tbl.rowCount())}
            self.assertEqual(bezug["UI177A Verträge prüfen"], "in der Liste (1/1)")
            self.assertEqual(bezug["UI177A Los begehen"], "in der Liste (0/1)")
            self.assertIn("UI177A Pächter anschreiben", bezug)
        finally:
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel LIKE 'UI177A%%';")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = ANY(%s);", (vids,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_24d_aufgabe_aus_kriterien_issue_177(self):
        """Teil 4: Kriterien-Dialog (Felder, Vergleiche, Werte, Vorschau, Fehlerhinweis, Laden), Aufgabe aus Kriterien
        mit gespeicherter Abfrage, Reiter Liste mit Kriterien, „Neu ermitteln“, „Kriterien ändern“, Menü."""
        from unittest import mock

        from pachtkern import aufgaben as au
        from pachtkern import aufgaben_abfrage as aa
        from qgis_plugin.kommunal_pacht.ui import aufgabe_dialog as ad
        from qgis_plugin.kommunal_pacht.ui import kriterien_dialog as kd

        ctx = self.ctrl.ctx
        dienst = ctx.aufgaben
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIKRIT-P', 'UI-Kriterien') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            vids = []
            for nr in ("UIKRIT-1", "UIKRIT-2"):
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, aktenzeichen) "
                            "VALUES (%s, %s, '2024-01-01', 'AZ-UIKRIT') RETURNING id;", (nr, partei))
                vids.append(cur.fetchone()["id"])
        try:
            dlg = kd.KriterienDialog(ctx)
            self.assertEqual(len(dlg.zeilen), 1)
            z = dlg.zeilen[0]
            z.cb_feld.setCurrentIndex(z.cb_feld.findData("aktenzeichen"))
            self.assertEqual([z.cb_op.itemData(i) for i in range(z.cb_op.count())], ["enthaelt", "nicht_enthaelt"])
            self.assertIs(z.stapel.currentWidget(), z.ed_text)
            z.ed_text.setText("")
            self.assertIsNone(dlg.vorschau())  # fehlender Wert: Hinweis, kein Übernehmen
            self.assertIn("bitte einen Wert", dlg.lbl_treffer.text())
            self.assertFalse(dlg.buttons.button(dlg.buttons.Ok).isEnabled())
            z.ed_text.setText("AZ-UIKRIT")
            self.assertEqual(sorted(dlg.vorschau()), sorted(vids))
            self.assertIn("2 Verträge", dlg.lbl_treffer.text())
            self.assertEqual(dlg.lst_treffer.count(), 2)
            # Datum: in den nächsten … Monaten -> Monatsfeld; „ist leer“ ohne Wert
            z2 = dlg.bedingung_hinzufuegen()
            z2.cb_feld.setCurrentIndex(z2.cb_feld.findData("pachtende"))
            self.assertIs(z2.stapel.currentWidget(), z2.sp_monate)
            z2.cb_op.setCurrentIndex(z2.cb_op.findData("leer"))
            self.assertIs(z2.stapel.currentWidget(), z2.leer)
            # Auswahl: Mehrfachauswahl aus dem Katalog
            z3 = dlg.bedingung_hinzufuegen()
            z3.cb_feld.setCurrentIndex(z3.cb_feld.findData("status"))
            z3.auswahl.setzen(["AKTIV"])
            self.assertEqual(z3.auswahl.text(), "Aktiv")
            abfrage = dlg.abfrage()
            self.assertEqual(abfrage["bedingungen"], [
                {"feld": "aktenzeichen", "op": "enthaelt", "wert": "AZ-UIKRIT"}, {"feld": "pachtende", "op": "leer"},
                {"feld": "status", "op": "in", "wert": ["AKTIV"]}])
            self.assertEqual(sorted(dlg.vorschau()), sorted(vids))
            self.assertIn("Pachtende ist leer und Status ist einer von Aktiv", dlg.lbl_text.text())
            dlg._entfernen(z2)
            self.assertEqual(len(dlg.abfrage()["bedingungen"]), 2)
            # Laden einer gespeicherten Abfrage
            dlg2 = kd.KriterienDialog(ctx, abfrage=abfrage)
            self.assertEqual(dlg2.abfrage(), abfrage)
            dlg.close()
            dlg2.close()
            # andere Objektart: neue Felder, eine leere Bedingung
            dlg3 = kd.KriterienDialog(ctx)
            dlg3.cb_objekt.setCurrentIndex(dlg3.cb_objekt.findData(au.PACHTLOS))
            self.assertEqual(dlg3.zeilen[0].cb_feld.currentData(), "nutzungsart")
            dlg3.close()

            # Aufgabe aus Kriterien: Abfrage und Liste gespeichert
            nur_ein = {"objekt": au.VERTRAG, "verknuepfung": aa.UND,
                       "bedingungen": [{"feld": "aktenzeichen", "op": "enthaelt", "wert": "AZ-UIKRIT"}]}

            def kriterien(d):
                d.setzen(nur_ein)
                d._uebernehmen()
                return d.result()

            def aufgabe(d):
                self.assertTrue(d.cb_titel.currentText().startswith("Prüfung Verträge: Aktenzeichen enthält"))
                self.assertIn("Kriterien:", d.liste.lbl_abfrage.text())
                d.cb_titel.setEditText("UI177K Aktenzeichen prüfen")
                d._speichern()
                return d.result()

            self.assertIn(self.ctrl.actions.get("aufgabe_kriterien"), self.ctrl.menue_aktionen())
            with mock.patch.object(kd.KriterienDialog, "exec_", kriterien), \
                    mock.patch.object(ad.AufgabeDialog, "exec_", aufgabe):
                self.ctrl.actions.get("aufgabe_kriterien").trigger()
            a = next(x for x in dienst.liste() if x["titel"] == "UI177K Aktenzeichen prüfen")
            self.assertEqual((a["objekte_anzahl"], a["abfrage"]), (2, nur_ein))

            # Reiter Liste: Kriterien sichtbar; neuer passender Vertrag wird mit „Neu ermitteln“ aufgenommen
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, aktenzeichen) "
                            "VALUES ('UIKRIT-3', %s, '2024-01-01', 'AZ-UIKRIT') RETURNING id;", (partei,))
                vids.append(cur.fetchone()["id"])
            dlg = ad.AufgabeDialog(dienst, aufgabe=a, ctx=ctx)
            self.assertFalse(dlg.liste.btn_ermitteln.isHidden())
            self.assertFalse(dlg.liste.btn_kriterien.isHidden())
            with mock.patch.object(ad.QMessageBox, "information") as info:
                self.assertEqual(dlg.liste.neu_ermitteln(), 1)
            self.assertIn("1 Objekt", info.call_args[0][2])
            self.assertEqual(dlg.tabs.tabText(1), "Liste (0/3)")
            # Kriterien ändern: engere Abfrage, vorhandene Objekte bleiben
            enger = {"objekt": au.VERTRAG, "verknuepfung": aa.UND,
                     "bedingungen": [{"feld": "paechter", "op": "enthaelt", "wert": "UI-Kriterien"}]}

            def aendern(d):
                self.assertEqual(d.abfrage(), nur_ein)
                d.setzen(enger)
                d._uebernehmen()
                return d.result()

            with mock.patch.object(kd.KriterienDialog, "exec_", aendern):
                self.assertTrue(dlg.liste.kriterien_aendern())
            self.assertEqual(dienst.get(a["id"])["abfrage"], enger)
            self.assertIn("Pächter enthält", dlg.liste.lbl_abfrage.text())
            dlg.close()
            # leere Trefferliste: Rückfrage; bei „Ja“ trotzdem übernehmen
            d0 = kd.KriterienDialog(ctx, abfrage={"objekt": au.VERTRAG, "bedingungen": [
                {"feld": "aktenzeichen", "op": "enthaelt", "wert": "gibt es nicht 177"}]})
            with mock.patch.object(kd.QMessageBox, "question", return_value=kd.QMessageBox.No) as frage:
                d0._uebernehmen()
            frage.assert_called_once()
            self.assertNotEqual(d0.result(), d0.Accepted)
            d0.close()
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.aufgabe WHERE titel LIKE 'UI177K%%';")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = ANY(%s);", (vids,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_25_flaeche_hinzufuegen_aus_kartenauswahl_issue_90(self):
        """Ausgewählte Pacht- bzw. Teilfläche (gelb markiert) bestimmt im Assistenten das Flurstück zum Aufteilen."""
        from qgis.core import QgsGeometry, QgsRectangle

        from pachtkern import gliederung as gl
        from qgis_plugin.kommunal_pacht.ui import teilflaeche_wizard as tw

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        gml = self._freies_flurstueck(ctx)
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIFREI-P', 'UI-Frei') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIFREI-87', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
        dlgs = []
        try:
            fs = QgsGeometry.fromWkt(ctx.repo.flurstueck_umrisse_wkt([gml])[0])
            bb = fs.boundingBox()
            links = fs.intersection(QgsGeometry.fromRect(QgsRectangle(
                bb.xMinimum() - 1, bb.yMinimum() - 1, (bb.xMinimum() + bb.xMaximum()) / 2, bb.yMaximum() + 1)))
            erg = ctx.gliederung.schneiden(gml, None, [
                {"wkt": links.asWkt(), "ziel": gl.NEUES_LOS, "vertrag_id": vid, "bezeichnung": "UIFREI Teil 1"},
                {"wkt": fs.difference(links).asWkt(), "ziel": gl.NICHT_VERPACHTET}],
                {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 300})
            f1 = erg["neue_lose"][0]
            lm.refresh_all_layers()
            lm.get_layer(lm.LAYER_ALKIS_AKTUELL).removeSelection()
            for name, ausdruck in ((lm.LAYER_PACHT_FLAECHEN, f'"id" = {f1}'),
                                   (lm.LAYER_TEILFLAECHEN, f'"pacht_flaeche_id" = {f1}')):
                lyr = lm.get_layer(name)
                lyr.selectByExpression(ausdruck)
                self.assertEqual(lyr.selectedFeatureCount(), 1, name)
                auswahl = tw.TeilflaecheWizardDialog(self.iface, ctx.repo, lm, v)
                dlgs.append(auswahl)
                auswahl.rb_teil.setChecked(True)
                self.assertEqual(auswahl._ziel_gml_ids(), [gml], name)
                auswahl.flurstueck_aufteilen()
                self.assertEqual((auswahl.result(), auswahl.aufteilen_gml), (tw.AUFTEILEN, gml), name)
                lyr.removeSelection()
        finally:
            for d in dlgs:
                d.close()
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
            lm.refresh_all_layers()

    def test_26_pachtzinsberechnung_issue_91(self):
        """Stammdaten-Seite „Pachtzins“; ohne Berechnung keine Pachtzins-Spalte, -Beschriftung und kein Hektarpreis."""
        from pachtkern import dokumente as dok
        from pachtkern.pachtflaeche_status import BEENDEN
        from qgis_plugin.kommunal_pacht.ui import pachtflaeche_status_dialog as psd
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog
        from qgis_plugin.kommunal_pacht.ui.vertrag_dialog import VertragDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_PACHT_FLAECHEN) is None:
            lm.load_all_layers()
        vorher = ctx.stammdaten.get_einstellung(dok.KEY_PACHTZINS, "")
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid LIMIT 1;")
            gml = cur.fetchone()["gml_id"]
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIPZ-P', 'UI-Pachtzins') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIPZ-91', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        panel = self.ctrl.detail.tabs.panel("flaechen")
        dlgs = []

        def einstellen(berechnet: bool):
            sd = StammdatenDialog(ctx.stammdaten)
            seite = sd.seite("Pachtzins")
            (seite.rb_pachtlose if berechnet else seite.rb_vertrag).setChecked(True)
            self.assertTrue(seite.speichern())
            sd.close()
            ctx.data_changed.emit()  # wie nach „OK“ im Stammdaten-Dialog
            self.assertEqual(ctx.pachtzins_berechnet, berechnet)
            ctx.set_vertrag(next(v for v in ctx.repo.list_vertraege() if v["id"] == vid))
            panel.refresh()

        def eur_spalte_sichtbar() -> bool:
            idx = next(i for i, c in enumerate(panel.tbl.columns) if c.key == "eur")
            return not panel.tbl.isColumnHidden(idx)

        def beschriftung() -> str:
            return lm.get_layer(lm.LAYER_PACHT_FLAECHEN).labeling().settings().fieldName

        try:
            fid = ctx.repo.create_pacht_flaeche_from_alkis(vid, "UI-PZ Los", "ACKER", 400.0, [gml])

            # Standard: keine Berechnung
            einstellen(False)
            sd = StammdatenDialog(ctx.stammdaten)
            self.assertTrue(sd.seite("Pachtzins").rb_vertrag.isChecked())
            sd.close()
            self.assertFalse(eur_spalte_sichtbar())
            self.assertNotIn("€", beschriftung())
            self.assertIsNone(ctx.current_vertrag["jahrespacht_eur"])
            dlg = VertragDialog(ctx.repo, vertrag_data=ctx.current_vertrag)
            dlgs.append(dlg)
            self.assertEqual(dlg.sp_pauschal.specialValueText(), "keine Angabe")
            dlg = self._wizard_teilflaeche(ctx.current_vertrag)
            dlgs.append(dlg)
            self.assertFalse(dlg.sp_preis.isVisibleTo(dlg))
            self.assertNotIn("€/ha", dlg.cb_nutzungsart.itemText(0))
            dlg = psd.PachtflaecheStatusDialog(ctx.pachtflaeche_status, [fid], BEENDEN)
            dlgs.append(dlg)
            self.assertNotIn("berechnete Pacht", dlg.lbl_summe.text())
            self.assertEqual(dlg.sp_pauschal.specialValueText(), "keine Angabe")

            # mit Berechnung aus den Pachtlosen
            einstellen(True)
            self.assertTrue(eur_spalte_sichtbar())
            self.assertIn("€", beschriftung())
            self.assertGreater(float(ctx.current_vertrag["jahrespacht_eur"]), 0)
            dlg = self._wizard_teilflaeche(ctx.current_vertrag)
            dlgs.append(dlg)
            self.assertTrue(dlg.sp_preis.isVisibleTo(dlg))
            dlg = psd.PachtflaecheStatusDialog(ctx.pachtflaeche_status, [fid], BEENDEN)
            dlgs.append(dlg)
            self.assertIn("berechnete Pacht", dlg.lbl_summe.text())
        finally:
            for d in dlgs:
                d.close()
            ctx.layer_manager.zeichenansicht_beenden()
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                if vorher:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (vorher, dok.KEY_PACHTZINS))
                else:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_PACHTZINS,))
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
            ctx.data_changed.emit()

    def test_27_gliederung_des_flurstuecks_issue_90(self):
        """Dialog „Gliederung des Flurstücks“: Aufruf über die Kartenauswahl, umbenennen, zusammenlegen, zuordnen."""
        from unittest import mock

        from qgis.core import QgsProject
        from qgis.PyQt.QtWidgets import QDialog

        from pachtkern import gliederung as gl
        from qgis_plugin.kommunal_pacht.core.lageplan import LageplanGenerator, lade_flurstuecke
        from qgis_plugin.kommunal_pacht.ui import controller as ctrl_mod
        from qgis_plugin.kommunal_pacht.ui import gliederung_dialog as gd

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        self.assertIsNotNone(lm.get_layer(lm.LAYER_TEILFLAECHEN))
        gml = self._freies_flurstueck(ctx)
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIGL-P', 'UI-Gliederung') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIGL-90', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
            cur.execute("""
                WITH g AS (SELECT wkb_geometry AS geom FROM public.ax_flurstueck WHERE gml_id = %s AND endet IS NULL),
                x AS (SELECT ST_XMin(geom) x0, ST_XMax(geom) x1, ST_YMin(geom) - 1 y0, ST_YMax(geom) + 1 y1 FROM g)
                SELECT ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 - 1, y0, x0 + (x1 - x0) / 3, y1, 25832))) w,
                       ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 + (x1 - x0) / 3, y0, x0 + 2 * (x1 - x0) / 3, y1, 25832))) m,
                       ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(x0 + 2 * (x1 - x0) / 3, y0, x1 + 1, y1, 25832))) o
                FROM g, x;""", (gml,))
            s = cur.fetchone()
        dlg = None
        try:
            ctx.gliederung.schneiden(gml, None, [
                {"wkt": s["w"], "ziel": gl.NEUES_LOS, "vertrag_id": vid, "bezeichnung": "UIGL Los"},
                {"wkt": s["m"], "ziel": gl.NICHT_VERPACHTET}, {"wkt": s["o"], "ziel": gl.NICHT_VERPACHTET}],
                {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 300})

            # ohne Auswahl: Hinweis; mit Kartenauswahl: Dialog zu diesem Flurstück
            alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
            alkis.removeSelection()
            self.ctrl.navigator.tabs.panel("flurstuecke")._abgefragt_gml = None
            with mock.patch.object(ctrl_mod.QMessageBox, "information") as info:
                self.ctrl.open_gliederung()
            self.assertIn("Flurstück", info.call_args[0][2])
            alkis.selectByExpression(f"\"gml_id\" = '{gml}'")
            self.assertEqual(self.ctrl.gliederung_flurstueck(), gml)
            self.assertIn(self.ctrl.actions.get("gliederung"), self.ctrl.menue_aktionen())

            dlg = gd.GliederungDialog(ctx, gml)
            self.assertEqual(dlg.tbl.rowCount(), 3)
            self.assertIn("lückenlos", dlg.lbl_pruefung.text())
            frei = [t for t in dlg.teile if t["status"] == gl.UNVERPACHTET]
            dlg.markieren([frei[0]["id"]])
            self.assertTrue(dlg.btn_zuordnen.isEnabled() and dlg.btn_umbenennen.isEnabled())
            self.assertIsNotNone(dlg._markierung)

            # Umbenennen
            ersatz = mock.Mock()
            ersatz.exec_.return_value = QDialog.Accepted
            ersatz.ed_bezeichnung.text.return_value = "Weg"
            ersatz.ed_bemerkung.toPlainText.return_value = "Zufahrt"
            with mock.patch.object(gd, "UmbenennenDialog", return_value=ersatz):
                dlg.umbenennen()
            self.assertIn("Weg", [t["bezeichnung"] for t in dlg.teile])
            self.assertTrue(dlg.geaendert)

            # Zusammenlegen der beiden unverpachteten (Rückfrage), danach zuordnen
            dlg.markieren([t["id"] for t in dlg.teile if t["status"] == gl.UNVERPACHTET])
            self.assertTrue(dlg.btn_zusammen.isEnabled())
            self.assertFalse(dlg.btn_zuordnen.isEnabled())
            with mock.patch.object(gd.QMessageBox, "question", return_value=gd.QMessageBox.Yes):
                dlg.zusammenlegen()
            self.assertEqual(dlg.tbl.rowCount(), 2)
            self.assertEqual([t["bezeichnung"] for t in dlg.ausgewaehlt()], ["Weg"])
            zuordnung = mock.Mock()
            zuordnung.exec_.return_value = QDialog.Accepted
            zuordnung.cb_vertrag.currentData.return_value = vid
            zuordnung.ed_los.text.return_value = "UIGL Los Weg"
            zuordnung.vorlage.return_value = {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 300}
            with mock.patch.object(gd, "ZuordnenDialog", return_value=zuordnung):
                dlg.zuordnen()
            self.assertEqual(sorted(t["status"] for t in dlg.teile), [gl.VERPACHTET, gl.VERPACHTET])

            # Lageplan: Ebene mit der Gliederung, beide Teilflächen dieses Vertrags
            gen = LageplanGenerator(ctx.db, ctx.dokumente, QgsProject.instance(), inhalt="FLURSTUECKE")
            ebenen = gen.druck_layer(lade_flurstuecke(ctx.db, vid), vid)
            gliederung = next(l for l in ebenen if l.name() == "Gliederung der Vertragsflurstücke")
            self.assertEqual(gliederung.featureCount(), 2)
            self.assertEqual({f["eigen"] for f in gliederung.getFeatures()}, {1})
        finally:
            if dlg:
                dlg.close()
            lm.get_layer(lm.LAYER_ALKIS_AKTUELL).removeSelection()
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))

    def test_28_auswahl_aufheben_und_suche_beim_tabwechsel_issue_102(self):
        """„Auswahl aufheben“ (alle Layer, Navigator, Vertrag bleibt); Suchtext des verlassenen Tabs wird geleert."""
        from qgis.core import QgsFeature, QgsProject, QgsVectorLayer
        from qgis.PyQt.QtGui import QKeySequence

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        tabs = self.ctrl.navigator.tabs
        vp, pp, fp = tabs.panel("vertraege"), tabs.panel("paechter"), tabs.panel("flurstuecke")
        akt = self.ctrl.actions.get("auswahl_aufheben")
        self.assertEqual(akt.shortcut(), QKeySequence("Ctrl+Shift+X"))
        self.assertIn(akt, self.ctrl.menue_aktionen())
        self.assertIn(akt, self.ctrl.toolbar.actions())

        # --- Suchtext beim manuellen Tabwechsel
        tabs.setCurrentWidget(vp)
        vp.refresh()
        vp.ed_search.setText("UITEST-102-gibt-es-nicht")
        tabs.setCurrentWidget(pp)
        self.assertEqual(vp.ed_search.text(), "")
        pp.ed_search.setText("xyz")
        tabs.setCurrentWidget(fp)
        self.assertEqual(pp.ed_search.text(), "")
        fp.suchen("102")
        verlauf = fp.cb_suche.count()
        self.assertGreater(verlauf, 0)
        tabs.setCurrentWidget(vp)
        self.assertEqual(fp.cb_suche.currentText(), "")
        self.assertEqual(fp.cb_suche.count(), verlauf)  # Suchverlauf bleibt
        self.assertTrue(fp.tbl_treffer.isHidden())

        # --- Sprünge der Anwendung behalten den Suchtext des verlassenen Tabs
        vp.ed_search.setText("Flst. 102")
        tabs.show_panel("paechter")
        self.assertEqual(vp.ed_search.text(), "Flst. 102")
        tabs.show_panel("vertraege")
        vp.ed_search.clear()
        vp.refresh()

        # --- Auswahl aufheben: alle Layer (auch eigene), Navigator-Markierung; Vertrag bleibt
        eigen = QgsVectorLayer("Polygon?crs=EPSG:25832", "UITEST-102 eigener Layer", "memory")
        eigen.dataProvider().addFeatures([QgsFeature()])
        QgsProject.instance().addMapLayer(eigen, False)
        try:
            alkis, pacht = lm.get_layer(lm.LAYER_ALKIS_AKTUELL), lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
            alkis.selectByExpression('"ogc_fid" < 50')
            pacht.selectByExpression('"aktiv" = true')
            eigen.selectAll()
            vp.table.select_and_show(0)
            vertrag = ctx.current_vertrag
            self.assertIsNotNone(vertrag)
            self.assertTrue(all(l.selectedFeatureCount() for l in (alkis, pacht, eigen)))
            akt.trigger()
            self.assertEqual([l.selectedFeatureCount() for l in (alkis, pacht, eigen)], [0, 0, 0])
            self.assertEqual(vp.table.selectionModel().selectedRows(), [])
            self.assertIs(ctx.current_vertrag, vertrag)
        finally:
            QgsProject.instance().removeMapLayer(eigen.id())

    def test_29_flurstuecke_vertraege_einmal_je_vertrag(self):
        """Tab Flurstücke: Vertrag und Pächter je nur eine Zeile, Lose und Flurstücke zusammengefasst."""
        from qgis_plugin.kommunal_pacht.ui.panels.flurstuecke_panel import vertraege_zusammenfassen

        vs = [
            {"vertrag_id": 1, "vertragsnummer": "A-1", "paechter_name": "Hubermuster", "los_bezeichnung": "Los 1",
             "pacht_flaeche_id": 11, "flurstuecke": "102", "status": "AKTIV"},
            {"vertrag_id": 2, "vertragsnummer": "B-2", "paechter_name": "Maiermuster", "los_bezeichnung": "Los 9",
             "pacht_flaeche_id": 21, "flurstuecke": "102", "status": "AKTIV"},
            {"vertrag_id": 1, "vertragsnummer": "A-1", "paechter_name": "Hubermuster", "los_bezeichnung": "Los 2",
             "pacht_flaeche_id": 12, "flurstuecke": "102, 103", "status": "AKTIV"},
            {"vertrag_id": 1, "vertragsnummer": "A-1", "paechter_name": "Hubermuster", "los_bezeichnung": "Los 2",
             "pacht_flaeche_id": 12, "flurstuecke": "103", "status": "AKTIV"},
        ]
        zeilen = vertraege_zusammenfassen(vs)
        self.assertEqual([(z["vertragsnummer"], z["los_bezeichnung"], z["flurstuecke"]) for z in zeilen],
                         [("A-1", "Los 1; Los 2", "102, 103"), ("B-2", "Los 9", "102")])
        self.assertEqual(zeilen[0]["pacht_flaeche_id"], 11)  # Doppelklick öffnet den Vertrag beim ersten Los

        panel = self.ctrl.navigator.tabs.panel("flurstuecke")
        panel._zeige_vertraege(vs)
        self.assertEqual(panel.tbl_v.rowCount(), 2)
        self.assertEqual(panel.tbl_v.item(0, 2).text(), "Los 1; Los 2")
        panel._zeige_vertraege([])

    def test_30_beendete_pachtflaechen_auch_in_aelterem_projekt_ausgeblendet(self):
        """Pachtflächen-Layer ohne Filter (QGIS-Projekt von vor #75): Aktualisieren blendet beendete Lose aus."""
        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_PACHT_FLAECHEN) is None:
            lm.load_all_layers()
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
        lyr.setSubsetString("")  # wie im alten Projekt
        self.ctrl.refresh_all()
        self.assertEqual(lyr.subsetString(), lm.PACHT_FLAECHEN_FILTER)
        # während der Bearbeitung bleibt der Layer unangetastet
        lyr.startEditing()
        try:
            self.assertFalse(lm.pacht_flaechen_filter_sicherstellen())
        finally:
            lyr.rollBack()

    def test_30b_karte_folgt_kartenfilter_und_vertragsliste(self):
        """Pachtflächen in der Karte folgen dem Kartenfilter (Nutzungsart der Pachtfläche je Los, ALKIS-Merkmale über
        die Flurstücke, frei bearbeitetes SQL) und der Vertragsliste; zurücksetzen; während der Bearbeitung nicht."""
        from qgis.core import QgsFeatureRequest

        from qgis_plugin.kommunal_pacht.ui import alkis_filter_dialog as afd
        from qgis_plugin.kommunal_pacht.ui import alkis_filter_service as afs

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_PACHT_FLAECHEN) is None:
            lm.load_all_layers()
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
        alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
        vp = self.ctrl.navigator.tabs.panel("vertraege")

        def ids(layer):
            return {f["id"] for f in layer.getFeatures(QgsFeatureRequest().setNoAttributes()
                                                       .setSubsetOfAttributes(["id"], layer.fields()))}

        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT pf.id, n.bezeichnung, pf.vertrag_id FROM pacht.pacht_flaeche pf "
                        "JOIN pacht.nutzungsart_katalog n ON n.code = pf.nutzungsart_code WHERE pf.aktiv;")
            lose = {r["id"]: (r["bezeichnung"], r["vertrag_id"]) for r in cur.fetchall()}
        haeufig = max({b for b, _v in lose.values()}, key=lambda b: sum(1 for x, _ in lose.values() if x == b))
        try:
            # Vorlage mit „Nutzungsart der Pachtfläche“: nur Lose dieser Nutzungsart, Flurstücke mit solchem Los
            regeln = [{"field": afd.PACHT_NUTZUNGSART, "operator": "ILIKE", "value": haeufig}]
            vorlage = {"sql_subset": afd.build_combined_sql(regeln), "rules_json": regeln, "combine_mode": "AND"}
            ok, msg = afs.apply_preset(ctx, vorlage)
            self.assertTrue(ok, msg)
            self.assertEqual(lm.pacht_eingeschraenkt(), ["Kartenfilter"])
            sichtbar = ids(lyr)
            self.assertEqual(sichtbar, {i for i, (b, _v) in lose.items() if haeufig.lower() in b.lower()})
            self.assertGreater(alkis.featureCount(), 0)
            # „enthält nicht“: genau die übrigen Lose
            regeln_nicht = [{"field": afd.PACHT_NUTZUNGSART, "operator": "NOT ILIKE", "value": haeufig}]
            afs.apply_preset(ctx, {"sql_subset": afd.build_combined_sql(regeln_nicht), "rules_json": regeln_nicht})
            self.assertEqual(ids(lyr), set(lose) - sichtbar)

            # ALKIS-Merkmal (Flurstücksnummer leer ausgeschlossen): Pachtflächen auf eingeblendeten Flurstücken
            regel_alkis = [{"field": "flurstuecksnummer_kurz", "operator": "ILIKE", "value": "1"}]
            afs.apply_preset(ctx, {"sql_subset": afd.build_combined_sql(regel_alkis), "rules_json": regel_alkis})
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT DISTINCT r.pacht_flaeche_id FROM pacht.pacht_flurstueck_ref r "
                            "JOIN public.v_alkis_flurstuecke_aktuell f ON f.gml_id = r.alkis_gml_id "
                            "JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id "
                            "WHERE r.status_zuordnung = 'AKTIV' AND pf.aktiv AND f.flurstuecksnummer_kurz ILIKE '%1%';")
                erwartet = {r["pacht_flaeche_id"] for r in cur.fetchall()}
            self.assertEqual(ids(lyr), erwartet)
            # frei bearbeitetes SQL (ohne passende Regeln): ebenfalls über die Flurstücke
            ok, _msg = lm.apply_alkis_filter("\"flurstuecksnummer_kurz\" ILIKE '%1%'")
            self.assertTrue(ok)
            self.assertEqual(ids(lyr), erwartet)

            # Eigentümer (ALKIS) UND Nutzungsart „Ackerland“: Flurstücke nach Eigentümer, Pachtflächen nur Acker-Lose
            regeln = [{"field": "eigentuemer_alkis", "operator": "ILIKE", "value": "e"},
                      {"field": "nutzungsarten_alkis", "operator": "ILIKE", "value": "Ackerland"}]
            afs.apply_preset(ctx, {"sql_subset": afd.build_combined_sql(regeln), "rules_json": regeln,
                                   "combine_mode": "AND"})
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT DISTINCT pf.id FROM pacht.pacht_flaeche pf "
                            "JOIN pacht.pacht_flurstueck_ref r ON r.pacht_flaeche_id = pf.id "
                            "AND r.status_zuordnung = 'AKTIV' "
                            "JOIN public.v_alkis_flurstuecke_aktuell f ON f.gml_id = r.alkis_gml_id "
                            "WHERE pf.aktiv AND pf.nutzungsart_code = 'ACKER' AND f.eigentuemer_alkis ILIKE '%e%';")
                acker = {r["id"] for r in cur.fetchall()}
            self.assertEqual(ids(lyr), acker)
            self.assertTrue(all(lose[i][0] == "Ackerland" for i in ids(lyr)))
            # „Grasland“ (ALKIS-Begriff) findet die Lose „Grünland“ über die ALKIS-Kennzahl
            gras = [{"field": "nutzungsarten_alkis", "operator": "ILIKE", "value": "Grasland"}]
            afs.apply_preset(ctx, {"sql_subset": afd.build_combined_sql(gras), "rules_json": gras})
            self.assertEqual({lose[i][0] for i in ids(lyr)} - {"Grünland"}, set())

            # Vertragsliste: Suche schränkt zusätzlich ein; Hinweis in der Zählzeile
            afs.apply_preset(ctx, None)
            self.assertEqual(lm.pacht_eingeschraenkt(), [])
            vid = next(iter(sorted(v for _b, v in lose.values())))
            nr = next(v["vertragsnummer"] for v in ctx.repo.list_vertraege() if v["id"] == vid)
            vp.ed_search.setText(nr)
            vp.refresh()
            gezeigt = {vp.table.item(r, 0).data(Qt.UserRole)["id"] for r in range(vp.table.rowCount())}
            self.assertIn("Karte: nur diese Verträge", vp.lbl_count.text())
            self.assertEqual(ids(lyr), {i for i, (_b, v) in lose.items() if v in gezeigt})
            # während der Bearbeitung bleibt der Filter stehen
            lyr.startEditing()
            try:
                vp.ed_search.clear()
                vp.refresh()
                self.assertNotEqual(lyr.subsetString(), lm.PACHT_FLAECHEN_FILTER)
            finally:
                lyr.rollBack()
            self.ctrl.refresh_all()
            self.assertEqual(lyr.subsetString(), lm.PACHT_FLAECHEN_FILTER)
            self.assertNotIn("Karte:", vp.lbl_count.text())
        finally:
            afs.apply_preset(ctx, None)
            vp.ed_search.clear()
            vp.refresh()

    def test_30b2_kartenfilter_pachtdaten_und_lage(self):
        """Kartenfilter mit Regeln über Pachtdaten (Vertrag, Pachtlos, Pächter, verpachtet) und Lage zu Objekten
        eines Layers: SQL für Flurstücke und Pachtflächen, Regelzeilen im Dialog, Vorlage speichern und laden."""
        from qgis.core import QgsFeature, QgsFeatureRequest, QgsGeometry, QgsProject, QgsVectorLayer

        from qgis_plugin.kommunal_pacht.core import kartenfilter as kf
        from qgis_plugin.kommunal_pacht.ui import alkis_filter_dialog as afd
        from qgis_plugin.kommunal_pacht.ui import alkis_filter_service as afs

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_PACHT_FLAECHEN) is None:
            lm.load_all_layers()
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
        repo = ctx.repo

        def ids(layer):
            return {f["id"] for f in layer.getFeatures(QgsFeatureRequest().setNoAttributes()
                                                       .setSubsetOfAttributes(["id"], layer.fields()))}

        def anzahl(sql):
            return repo.count_alkis_flurstuecke_matching(sql)[0]

        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT COUNT(DISTINCT f.gml_id) AS n FROM public.v_alkis_flurstuecke_aktuell f "
                        "JOIN pacht.pacht_flurstueck_ref r ON r.alkis_gml_id = f.gml_id AND r.status_zuordnung = 'AKTIV' "
                        "JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id AND pf.aktiv "
                        "JOIN pacht.vertrag v ON v.id = pf.vertrag_id WHERE v.status = 'AKTIV';")
            aktiv_flst = cur.fetchone()["n"]
            cur.execute("SELECT pf.id FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id "
                        "WHERE pf.aktiv AND v.status = 'AKTIV';")
            aktiv_lose = {r["id"] for r in cur.fetchall()}
            # ein verpachtetes Flurstück als Testgebiet
            cur.execute("SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt FROM public.v_alkis_flurstuecke_aktuell f "
                        "WHERE EXISTS (SELECT 1 FROM pacht.pacht_flurstueck_ref r WHERE r.alkis_gml_id = f.gml_id "
                        "AND r.status_zuordnung = 'AKTIV') AND ST_Area(f.wkb_geometry) > 500 ORDER BY f.ogc_fid LIMIT 1;")
            flst = cur.fetchone()
        if not aktiv_lose or flst is None:
            self.skipTest("Keine aktiven Verträge mit Pachtflächen")
        _gesamt = repo.count_alkis_flurstuecke_matching("")[1]
        status = [{"field": "pacht:VERTRAG:status", "operator": "in", "value": ["AKTIV"]}]
        gebiet = QgsVectorLayer("Polygon?crs=EPSG:25832", "KF Testgebiet", "memory")
        f = QgsFeature()
        f.setGeometry(QgsGeometry.fromWkt(flst["wkt"]).buffer(-1.0, 4))
        gebiet.dataProvider().addFeatures([f])
        QgsProject.instance().addMapLayer(gebiet)
        preset_id = None
        aktiv_vorher = next((p["id"] for p in repo.list_alkis_filter_presets() if p.get("ist_aktiv")), None)
        try:
            # --- Pachtdaten: Flurstücke mit aktivem Vertrag; Pachtflächen der aktiven Verträge -----------------
            self.assertEqual(anzahl(afd.build_combined_sql(status)), aktiv_flst)
            ok, msg = afs.apply_preset(ctx, {"sql_subset": afd.build_combined_sql(status), "rules_json": status})
            self.assertTrue(ok, msg)
            self.assertEqual(ids(lyr), aktiv_lose)
            # verpachtet ja/nein teilen die Flurstücke auf
            ja = anzahl(afd.build_combined_sql([{"field": kf.VERPACHTET, "operator": "ja"}]))
            nein = anzahl(afd.build_combined_sql([{"field": kf.VERPACHTET, "operator": "nein"}]))
            self.assertEqual((ja + nein, ja > 0), (_gesamt, True))
            self.assertEqual(afd.build_pacht_combined_sql([{"field": kf.VERPACHTET, "operator": "nein"}]), "FALSE")
            # relative Datumsangaben bleiben relativ (CURRENT_DATE), Texte werden maskiert, Zahlen geprüft
            sql = afd.build_combined_sql([{"field": "pacht:VERTRAG:pachtende", "operator": "in_monaten", "value": 600},
                                          {"field": "pacht:PAECHTER:ort", "operator": "enthaelt", "value": "O'Hara"}],
                                         "OR")
            self.assertIn("CURRENT_DATE", sql)
            self.assertIn("'%O''Hara%'", sql)
            anzahl(sql)  # gültiges SQL
            with self.assertRaisesRegex(ValueError, "keine Zahl"):
                kf.pacht_bedingung({"field": "pacht:PACHTLOS:flaeche_ha", "operator": ">", "value": "viel"})
            with self.assertRaisesRegex(ValueError, "ungültige Geometrie"):
                kf.raum_bedingung({"field": kf.RAUM, "operator": kf.SCHNEIDET, "wkt": "POINT(1 1)'); --"}, "geom")
            self.assertFalse(kf.regel_vollstaendig({"field": "pacht:VERTRAG:status", "operator": "in", "value": []}))
            self.assertTrue(kf.regel_vollstaendig({"field": "pacht:VERTRAG:pachtende", "operator": "leer"}))
            # bisherige ALKIS-Regeln unverändert
            self.assertEqual(afd.build_combined_sql([{"field": "eigentuemer_alkis", "operator": "ILIKE",
                                                      "value": "Gemeinde"}]), "\"eigentuemer_alkis\" ILIKE '%Gemeinde%'")

            # --- Dialog: räumliche Regel aus dem Layer --------------------------------------------------------
            dlg = afd.AlkisFilterDialog(repo, lm)
            dlg._on_clear_rules()
            z = dlg._add_rule_row({"field": kf.RAUM, "operator": kf.SCHNEIDET})
            self.assertEqual((z.art(), z.wkt, z.cb_op.count()), (kf.RAUM, "", 3))
            self.assertEqual(dlg._extract_rules_from_table(), [])           # ohne Gebiete keine Regel
            self.assertEqual(z.gebiete_uebernehmen(gebiet), 1)
            self.assertIn("ST_Relate", dlg.ed_sql.toPlainText())
            self.assertEqual(anzahl(dlg.ed_sql.toPlainText()), 1)            # nur das Flurstück, nicht die Nachbarn
            self.assertIn("<b>1</b> von", dlg.lbl_match_count.text())
            # „liegt ganz in“: Gebiete neu aus dem Layer (gepuffert) – das um 1 m verkleinerte Gebiet deckt nichts
            z.cb_op.setCurrentIndex(z.cb_op.findData(kf.VOLLSTAENDIG))
            self.assertIn("ST_CoveredBy", dlg.ed_sql.toPlainText())
            self.assertEqual(anzahl(dlg.ed_sql.toPlainText()), 0)
            # „höchstens 5 m entfernt“: das Flurstück und seine Nachbarn
            z.cb_op.setCurrentIndex(z.cb_op.findData(kf.ABSTAND))
            z.sp_abstand.setValue(5)
            self.assertGreater(anzahl(dlg.ed_sql.toPlainText()), 1)
            # Pachtdaten-Regel dazu (UND): Merkmalwechsel baut die Werteingabe passend
            z2 = dlg._add_rule_row("eigentuemer_alkis", "ILIKE", "")
            z2.cb_feld.setCurrentIndex(z2.cb_feld.findData("pacht:VERTRAG:status"))
            self.assertIsNotNone(z2.cb_auswahl)
            z2.cb_auswahl.setItemCheckState(z2.cb_auswahl.findData("AKTIV"), Qt.Checked)
            regeln = dlg._extract_rules_from_table()
            self.assertEqual([r["field"] for r in regeln], [kf.RAUM, "pacht:VERTRAG:status"])
            self.assertEqual(regeln[1]["value"], ["AKTIV"])
            sql = dlg.ed_sql.toPlainText()
            self.assertEqual(sql, afd.build_combined_sql(regeln))
            with ctx.db.get_cursor() as cur:                                     # Pachtflächen-Filter gültig
                cur.execute(f"SELECT COUNT(*) AS n FROM pacht.pacht_flaeche WHERE {afd.build_pacht_combined_sql(regeln)};")
                self.assertGreaterEqual(cur.fetchone()["n"], 1)
            # Datum: Monate bzw. Datum, „ist leer“ ohne Wert
            z2.cb_feld.setCurrentIndex(z2.cb_feld.findData("pacht:VERTRAG:pachtende"))
            z2.cb_op.setCurrentIndex(z2.cb_op.findData("in_monaten"))
            self.assertIsNotNone(z2.sp_monate)
            z2.cb_op.setCurrentIndex(z2.cb_op.findData("leer"))
            self.assertEqual(z2.regel()["value"], "")
            self.assertTrue(kf.regel_vollstaendig(z2.regel()))

            # --- Vorlage speichern und laden: Gebiete stehen in der Regel (auch ohne Layer) -----------------
            regeln = dlg._extract_rules_from_table()
            preset_id = repo.save_alkis_filter_preset(name="KFTEST Lage", combine_mode="AND", rules=regeln,
                                                      sql_subset=afd.build_combined_sql(regeln), set_active=False)
            dlg.deleteLater()
            QgsProject.instance().removeMapLayer(gebiet.id())
            gebiet = None
            dlg2 = afd.AlkisFilterDialog(repo, lm)
            dlg2.cb_presets.setCurrentIndex(next(i for i in range(dlg2.cb_presets.count())
                                                 if (dlg2.cb_presets.itemData(i) or {}).get("id") == preset_id))
            self.assertEqual([z.art() for z in dlg2.zeilen], [kf.RAUM, afd.PACHT_MERKMAL])
            self.assertEqual(dlg2.zeilen[0].wkt, regeln[0]["wkt"])
            self.assertIn("KF Testgebiet", dlg2.zeilen[0].lbl_gebiete.text())
            self.assertEqual(dlg2.ed_sql.toPlainText(), afd.build_combined_sql(regeln))
            dlg2.deleteLater()
        finally:
            afs.apply_preset(ctx, None)
            if preset_id:
                repo.delete_alkis_filter_preset(preset_id)
            if aktiv_vorher:  # eine aktive Vorlage der Sachbearbeitung wieder aktiv setzen
                repo.set_active_alkis_filter_preset(aktiv_vorher)
            if gebiet is not None:
                QgsProject.instance().removeMapLayer(gebiet.id())

    def test_30b2b_kartenfilter_vorlagen_nur_aus_regeln(self):
        """Core #5: Vorlagen mit freiem SQL sind ungültig (nicht anwendbar, im Dialog markiert); von Hand geänderte
        Ausdrücke lassen sich anwenden, gespeichert werden nur die Regeln."""
        from unittest import mock

        from qgis.PyQt.QtWidgets import QMessageBox

        from qgis_plugin.kommunal_pacht.ui import alkis_filter_dialog as afd
        from qgis_plugin.kommunal_pacht.ui import alkis_filter_service as afs

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        repo = ctx.repo
        aktiv_vorher = next((p["id"] for p in repo.list_alkis_filter_presets() if p.get("ist_aktiv")), None)
        regel = {"field": "eigentuemer_alkis", "operator": "ILIKE", "value": "Gemeinde"}
        with ctx.db.get_cursor(commit=True) as cur:  # Altbestand: Vorlage nur mit freiem SQL
            cur.execute("INSERT INTO pacht.alkis_filter_preset (name, combine_mode, rules_json, sql_subset) "
                        "VALUES ('KFTEST frei', 'AND', '[]'::jsonb, 'TRUE') RETURNING id;")
            frei_id = cur.fetchone()["id"]
        try:
            alle = {p["id"]: p for p in repo.list_alkis_filter_presets()}
            self.assertTrue(alle[frei_id]["ungueltig"])
            self.assertNotIn(frei_id, [p["id"] for p in afs.list_presets(ctx)])     # Menü, Reiter, Kartenkopie
            ok, msg = afs.apply_preset(ctx, alle[frei_id])
            self.assertFalse(ok)
            self.assertIn("freies SQL", msg)

            dlg = afd.AlkisFilterDialog(repo, lm)
            i = next(i for i in range(dlg.cb_presets.count()) if (dlg.cb_presets.itemData(i) or {}).get("id") == frei_id)
            self.assertTrue(dlg.cb_presets.itemText(i).endswith("[ungültig]"))
            dlg.cb_presets.setCurrentIndex(i)
            self.assertEqual(dlg.ed_sql.toPlainText(), "")
            self.assertIn("nicht mehr anwendbar", dlg.lbl_match_count.text())

            # ohne Regeln: Hinweis, nichts gespeichert
            dlg._on_clear_rules()
            dlg.ed_preset_name.setText("KFTEST frei")
            dlg.ed_sql.setPlainText('"flurnummer" = 1')
            with mock.patch.object(QMessageBox, "information") as hinweis:
                dlg._on_save_and_apply()
            self.assertIn("Regeln", hinweis.call_args[0][1])
            self.assertTrue({p["id"]: p for p in repo.list_alkis_filter_presets()}[frei_id]["ungueltig"])

            # Regel plus von Hand geänderter Ausdruck: Rückfrage; Nein speichert nichts, Ja die Regeln
            dlg._add_rule_row(dict(regel))
            dlg.ed_sql.setPlainText(afd.build_combined_sql([regel]) + ' AND "flurnummer" = 1')
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as frage:
                dlg._on_save_and_apply()
            self.assertIn("von Hand", frage.call_args[0][1])
            self.assertTrue({p["id"]: p for p in repo.list_alkis_filter_presets()}[frei_id]["ungueltig"])
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dlg._on_save_and_apply()
            v = {p["id"]: p for p in repo.list_alkis_filter_presets()}[frei_id]
            self.assertFalse(v["ungueltig"])
            self.assertEqual(v["sql_subset"], afd.build_combined_sql([regel]))
            self.assertEqual(lm.get_current_alkis_filter(), afd.build_combined_sql([regel]))
            dlg.deleteLater()

            # frei geschriebener Ausdruck mit zweiter Anweisung wird nicht angewendet
            dlg2 = afd.AlkisFilterDialog(repo, lm)
            dlg2.ed_sql.setPlainText("TRUE; DELETE FROM pacht.vertrag")
            self.assertIn("Prüffehler", dlg2.lbl_match_count.text())
            with mock.patch.object(QMessageBox, "warning") as warnung:
                dlg2._on_apply_only()
            warnung.assert_called_once()
            dlg2.deleteLater()
        finally:
            afs.apply_preset(ctx, None)
            repo.delete_alkis_filter_preset(frei_id)
            if aktiv_vorher:
                repo.set_active_alkis_filter_preset(aktiv_vorher)

    def test_30b3_kartenkopie(self):
        """Kartenkopie: Planung (A4/A3, Ausrichtung, Maßstab neben dem Textblock), Textblock mit Platzhaltern,
        Umriss einzeln bzw. aneinanderliegender Objekte, Dialog mit Filtervorlage, Export PDF/SVG/PNG, Stammdaten."""
        import tempfile
        from datetime import date
        from pathlib import Path
        from unittest import mock

        from qgis.core import QgsProject

        from qgis_plugin.kommunal_pacht.core import kartenkopie as kk
        from pachtkern.lageplan_blatt import Bbox
        from qgis_plugin.kommunal_pacht.ui import alkis_filter_dialog as afd
        from qgis_plugin.kommunal_pacht.ui.kartenkopie_dialog import KartenkopieDialog
        from qgis_plugin.kommunal_pacht.ui.kartenkopie_seite import KartenkopieSeite
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog

        ctx = self.ctrl.ctx
        repo = ctx.repo
        # --- Planung und Texte ohne Layout ------------------------------------------------------------------
        breit = kk.plane(Bbox(0, 0, 900, 300), kk.A4, lambda _a: (92.0, 40.0))
        hoch = kk.plane(Bbox(0, 0, 300, 900), kk.A4, lambda _a: (92.0, 40.0))
        self.assertEqual((breit.ausrichtung, hoch.ausrichtung), (kk.QUER, kk.HOCH))
        a3 = kk.plane(Bbox(0, 0, 900, 300), kk.A3, lambda _a: (115.0, 40.0))
        self.assertLess(a3.massstab, breit.massstab)                     # A3: größerer Maßstab
        self.assertIn(kk.runde_massstab(26000), (30000,))                  # feinere Stufen oberhalb 1:25.000
        self.assertEqual(kk.text_ersetzen("{datum} {unbekannt} {filter}", {"datum": "1.1.", "filter": "F"}),
                         "1.1. {unbekannt} F")
        d = kk.bereinigt({"elemente": [{"typ": "titel", "text": "X"}, {"typ": "quatsch"}], "papier": "A0",
                          "png_dpi": 5000})
        self.assertEqual((d["elemente"], d["papier"], d["png_dpi"]), ([{"typ": "titel", "an": True, "text": "X"}],
                                                                      kk.A4, 600))
        quadrat = "POLYGON(({x} 0, {y} 0, {y} 10, {x} 10, {x} 0))"
        objekte = [{"wkt": quadrat.format(x=0, y=10), "los": "A"}, {"wkt": quadrat.format(x=10, y=20), "los": "B"},
                   {"wkt": quadrat.format(x=50, y=60), "los": "C"}]
        self.assertEqual(kk.anzahl_gruppen(objekte), 2)                    # A und B liegen aneinander
        self.assertEqual([u["los"] for u in kk.umrisse(objekte, kk.EINZELN)], ["A", "B", "C"])
        zusammen = kk.umrisse(objekte, kk.ZUSAMMEN)
        self.assertEqual(len(zusammen), 2)
        bs = kk.textblock(kk.STANDARD_ELEMENTE, {"filter": "Vorlage X", "inhalt": "2 Pachtflächen", "datum": "x",
                                                 "gemarkungen": "G", "ersteller": "E"},
                          kk.Auswahl(), 92.0, mit_logo=False)
        self.assertEqual([b.typ for b in bs], [kk.TITEL, kk.KARTE, kk.TEXT, kk.TEXT, kk.TEXT, kk.TEXT, kk.TEXT])
        self.assertIn("Auswahl: Vorlage X", bs[2].zeilen)

        # --- Dialog: Filtervorlage „aktive Verträge“, Umriss, Export ----------------------------------------
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id "
                        "WHERE pf.aktiv AND v.status = 'AKTIV' AND pf.geom IS NOT NULL;")
            n_aktiv = cur.fetchone()["n"]
        if not n_aktiv:
            self.skipTest("Keine aktiven Verträge mit Pachtflächen")
        regeln = [{"field": "pacht:VERTRAG:status", "operator": "in", "value": ["AKTIV"]}]
        preset_id = repo.save_alkis_filter_preset(name="KKTEST aktive", combine_mode="AND", rules=regeln,
                                                  sql_subset=afd.build_combined_sql(regeln), set_active=False)
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (kk.KEY_TEXTBLOCK,))
            r = cur.fetchone()
            vorher = r["wert"] if r else None
        try:
            dlg = KartenkopieDialog(ctx, QgsProject.instance())
            i = next(i for i in range(dlg.cb_quelle.count())
                     if isinstance(dlg.cb_quelle.itemData(i), dict) and dlg.cb_quelle.itemData(i)["id"] == preset_id)
            dlg.cb_quelle.setCurrentIndex(i)
            self.assertTrue(dlg.chk_pacht.isChecked())
            self.assertTrue(dlg.chk_flst.isChecked())                       # die Vorlage filtert die Flurstücke
            dlg.chk_flst.setChecked(False)
            self.assertEqual((len(dlg.auswahl.pachtflaechen), dlg.auswahl.flurstuecke), (n_aktiv, []))
            self.assertIn("Pachtfläche", dlg.lbl_anzahl.text())
            dlg.rb_a3.setChecked(True)
            dlg.ed_titel.setText("Aktive Verträge {datum}")
            dlg.aktualisieren()
            self.assertIsNotNone(dlg.layout)
            self.assertFalse(dlg.vorschau.pixmap().isNull())
            self.assertEqual(dlg.kopie.blatt.papier, kk.A3)
            self.assertIn("DIN A3", dlg.lbl_blatt.text())
            titel = next(b for b in dlg.kopie.bausteine if b.typ == kk.TITEL)
            self.assertEqual(titel.zeilen, [f"Aktive Verträge {date.today():%d.%m.%Y}"])
            self.assertIn("Auswahl: KKTEST aktive", " ".join(z for b in dlg.kopie.bausteine for z in b.zeilen))
            if dlg.rb_zusammen.isEnabled():                                  # aneinanderliegende Lose
                dlg.rb_zusammen.setChecked(True)
                dlg.aktualisieren()
                self.assertLess(len(dlg.kopie.umrisse), n_aktiv)
            for art in (kk.SVG, kk.PNG):
                dlg.chk_formate[art].setChecked(True)
            dlg.einstellungen["png_dpi"] = 72
            with tempfile.TemporaryDirectory() as tmp:
                dateien = dlg.speichern(str(Path(tmp) / "kopie.pdf"))
                self.assertEqual(sorted(p.suffix for p in dateien), [".pdf", ".png", ".svg"])
                self.assertTrue(all(p.stat().st_size > 1000 for p in dateien))
                self.assertTrue(dateien[0].read_bytes().startswith(b"%PDF"))
            dlg.deleteLater()
            # aktueller Kartenfilter ohne Filter: Flurstücke nicht vorgewählt
            with mock.patch("qgis_plugin.kommunal_pacht.ui.alkis_filter_service.current_sql", return_value=""):
                dlg2 = KartenkopieDialog(ctx, QgsProject.instance())
                self.assertEqual((dlg2.chk_pacht.isChecked(), dlg2.chk_flst.isChecked()), (True, False))
                self.assertIn("kein Kartenfilter", dlg2.filter_text)
                dlg2.deleteLater()

            # --- Stammdaten-Seite: Text hinzufügen, verschieben, speichern ----------------------------------
            sd = StammdatenDialog(ctx.stammdaten)
            seite = next(sd.tabs.widget(i) for i in range(sd.tabs.count())
                         if isinstance(sd.tabs.widget(i), KartenkopieSeite))
            seite.laden()
            self.assertEqual(len(seite.elemente()), len(kk.STANDARD_ELEMENTE))
            seite.tbl.selectRow(0)
            seite.text_hinzufuegen("Az. {anzahl_pachtflaechen}")
            seite.verschieben(-1)
            seite.cb_papier.setCurrentIndex(seite.cb_papier.findData(kk.A3))
            self.assertTrue(seite.speichern())
            gespeichert = kk.lese_einstellungen(ctx.stammdaten)
            self.assertEqual(gespeichert["elemente"][0], {"typ": kk.TEXT, "an": True, "text": "Az. {anzahl_pachtflaechen}"})
            self.assertEqual(gespeichert["papier"], kk.A3)
            self.assertTrue(KartenkopieDialog(ctx, QgsProject.instance()).rb_a3.isChecked())
            sd.deleteLater()
        finally:
            repo.delete_alkis_filter_preset(preset_id)
            with ctx.db.get_cursor(commit=True) as cur:
                if vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (kk.KEY_TEXTBLOCK,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;", (vorher, kk.KEY_TEXTBLOCK))

    def test_30d_vorgangsakte(self):
        """Vorgangsakte: Detail-Tab „Vorgang“ zum Vertrag, Dialog mit Sichten, Suche, Details, verknüpften Vorgängen
        (mit Zurück) und CSV; Aufruf über das Menü, den Pächter-Tab und den Flurstücke-Tab."""
        import tempfile
        from pathlib import Path
        from unittest import mock

        from pachtkern import vorgang as vg
        from qgis_plugin.kommunal_pacht.ui import vorgang_dialog as vd

        ctx = self.ctrl.ctx
        ctx.vorgaenge.ensure_schema()
        self.assertIn(self.ctrl.actions.get("vorgang"), self.ctrl.menue_aktionen())
        with ctx.db.get_cursor() as cur:  # ein Vertrag mit Flurstücken (Altbestand), nur lesend
            cur.execute("SELECT g.objekt_schluessel FROM pacht.vorgang g JOIN pacht.vertrag v ON v.id::text = "
                        "g.objekt_schluessel WHERE g.objekt_art = 'VERTRAG' AND EXISTS (SELECT 1 FROM "
                        "pacht.pacht_flaeche pf JOIN pacht.pacht_flurstueck_ref r ON r.pacht_flaeche_id = pf.id "
                        "WHERE pf.vertrag_id = v.id) ORDER BY g.id LIMIT 1;")
            r = cur.fetchone()
        if not r:
            self.skipTest("Kein Vertrag mit Vorgang und Flurstücken")
        vid = int(r["objekt_schluessel"])
        dlg = vd.VorgangDialog(ctx, vg.VERTRAG, vid)
        akte = dlg.akte
        self.assertIsNotNone(akte.vorgang)
        self.assertIn(akte.vorgang.vorgangsnummer, akte.lbl_kopf.text())
        self.assertGreater(akte.tbl.rowCount(), 0)
        self.assertTrue(all(e["ebene"] == vg.FACHLICH for e in akte.eintraege))
        akte.cb_sicht.setCurrentIndex(akte.cb_sicht.findData("komplett"))
        self.assertGreaterEqual(len(akte.eintraege), akte.tbl.rowCount())
        self.assertIn("Akteur:", akte.txt_details.toPlainText())          # Details zum jüngsten Eintrag
        akte.ed_suche.setText("§§nichtvorhanden§§")
        self.assertEqual(akte.tbl.rowCount(), 0)
        akte.ed_suche.clear()
        with tempfile.TemporaryDirectory() as tmp:
            datei = akte.exportieren(str(Path(tmp) / "vorgang"))
            zeilen = datei.read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(len(zeilen) - 1, len(akte.eintraege))
            self.assertTrue(zeilen[0].startswith("Vorgang;Objekt;Zeitpunkt"))
        # verknüpfter Vorgang (Flurstück) und zurück
        flst = next(i for i in range(akte.lst_verknuepft.count())
                    if akte.lst_verknuepft.item(i).data(Qt.UserRole)[0] == vg.FLURSTUECK)
        akte._verknuepft_oeffnen(akte.lst_verknuepft.item(flst))
        self.assertEqual(akte.vorgang.objekt_art, vg.FLURSTUECK)
        self.assertTrue(dlg.btn_zurueck.isEnabled())
        dlg.zurueck()
        self.assertEqual((akte.vorgang.objekt_art, akte.vorgang.objekt_schluessel), (vg.VERTRAG, str(vid)))
        dlg.deleteLater()
        # Detail-Tab „Vorgang“ folgt dem gewählten Vertrag
        panel = self.ctrl.detail.tabs.panel("vorgang")
        self.assertIsNotNone(panel)
        ctx.current_vertrag = next(v for v in ctx.repo.list_vertraege() if v["id"] == vid)
        panel.refresh()
        self.assertEqual(panel.akte.vorgang.objekt_schluessel, str(vid))
        # Menü: Vorgang des gewählten Vertrags
        with mock.patch.object(vd.VorgangDialog, "show"):
            ctx.current_vertrag = next(v for v in ctx.repo.list_vertraege() if v["id"] == vid)
            d = self.ctrl.open_vorgang()
            self.assertEqual(d.akte.vorgang.objekt_schluessel, str(vid))
            d.deleteLater()

    def test_30e_begruendungspflicht(self):
        """Stammdaten → Vorgänge: Begründung für „Vertragsstatus geändert“ zur Pflicht machen; der Vertragsdialog
        fragt beim Statuswechsel danach (Abbrechen speichert nicht), die Begründung steht im Vorgang."""
        from unittest import mock

        from qgis.PyQt.QtWidgets import QDialog

        from pachtkern import vorgang as vg
        from qgis_plugin.kommunal_pacht.ui import begruendung as bg
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog
        from qgis_plugin.kommunal_pacht.ui.vertrag_dialog import VertragDialog
        from qgis_plugin.kommunal_pacht.ui.vorgang_seite import VorgangSeite

        ctx = self.ctrl.ctx
        ctx.vorgaenge.ensure_schema()
        katalog_vorher = {e["code"]: (e["bezeichnung"], e["begruendung"]) for e in ctx.vorgaenge.katalog()}
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIBEG-P', 'UI-Begruendung') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtende, status) "
                        "VALUES ('UIBEG-1', %s, '2024-01-01', '2030-12-31', 'AKTIV') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        try:
            sd = StammdatenDialog(ctx.stammdaten)
            seite = next(sd.tabs.widget(i) for i in range(sd.tabs.count())
                         if isinstance(sd.tabs.widget(i), VorgangSeite))
            seite.laden()
            self.assertGreater(seite.tbl.rowCount(), 20)
            self.assertTrue(seite.setze_begruendung("VERTRAG_STATUS", vg.PFLICHT))
            self.assertTrue(seite.speichern())
            self.assertEqual(ctx.vorgaenge.begruendung(["VERTRAG_STATUS"])[0], vg.PFLICHT)
            sd.deleteLater()

            def dialog():
                v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
                d = VertragDialog(ctx.repo, v)
                d.cb_status.setCurrentText("GEKUENDIGT")
                return d

            with vorgaenge_erfassen(ctx.db):
                d = dialog()
                self.assertEqual(d.aktionen({**d.vertrag_data, "status": "GEKUENDIGT"})[:1], ["VERTRAG_STATUS"])
                with mock.patch.object(bg.BegruendungDialog, "exec_", return_value=QDialog.Rejected):
                    d._on_save()
                self.assertIsNone(d.saved_vertrag_id)                     # abgebrochen: nichts gespeichert
                self.assertEqual(next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)["status"], "AKTIV")
                d = dialog()
                with mock.patch.object(bg.BegruendungDialog, "exec_", return_value=QDialog.Accepted), \
                        mock.patch.object(bg.BegruendungDialog, "text", return_value="Kündigung des Pächters vom 3.11."):
                    d._on_save()
                self.assertEqual(d.saved_vertrag_id, vid)
                v = ctx.vorgaenge.vorgang(vg.VERTRAG, vid)
                status = next(a for a in ctx.vorgaenge.aktionen(v.id) if a["aktion"] == "VERTRAG_STATUS")
                self.assertEqual(status["grund"], "Kündigung des Pächters vom 3.11.")
                # ohne Pflicht wird nicht gefragt
                ctx.vorgaenge.katalog_speichern([{"code": "VERTRAG_STATUS", "bezeichnung": katalog_vorher["VERTRAG_STATUS"][0],
                                                  "begruendung": vg.OPTIONAL}])
                d = dialog()
                d.cb_status.setCurrentText("ABGELAUFEN")
                with mock.patch.object(bg.BegruendungDialog, "exec_", side_effect=AssertionError("nicht fragen")):
                    d._on_save()
                self.assertEqual(d.saved_vertrag_id, vid)
        finally:
            ctx.vorgaenge.katalog_speichern([{"code": c, "bezeichnung": b, "begruendung": r}
                                             for c, (b, r) in katalog_vorher.items()])
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer = 'UIBEG-1';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr = 'UIBEG-P';")

    def test_30e_integritaet_mit_anker_issue_463(self):
        """Stand der letzten unauffälligen Prüfung als Anker im QGIS-Profil, je Datenbank; ein auffälliges Ergebnis
        überschreibt ihn nicht, die nächste Prüfung bekommt ihn mit."""
        from types import SimpleNamespace

        from qgis_plugin.kommunal_pacht.core import vorgang_anker as va

        class Dienst:
            def __init__(self):
                self.aufrufe, self.ergebnis = [], {"ok": True, "anzahl": 5, "letzte": "abc", "befunde": []}

            def integritaet(self, versiegeln=True, anker=None):
                self.aufrufe.append(anker)
                return dict(self.ergebnis)

        cfg = SimpleNamespace(host="db.test", port=5432, database="anker_test_463")
        andere = SimpleNamespace(host="db.test", port=5432, database="andere_463")
        QSettings().remove(va.schluessel(cfg))
        QSettings().remove(va.schluessel(andere))
        d = Dienst()
        self.assertIsNone(va.pruefen(d, cfg)["anker"])  # erste Prüfung: ohne Anker
        self.assertEqual(va.laden(cfg)["anzahl"], 5)
        self.assertIsNone(va.laden(andere))  # je Datenbank
        d.ergebnis = {"ok": False, "anzahl": 3, "letzte": "xyz", "befunde": [{"befund": "gekürzt"}]}
        e = va.pruefen(d, cfg)
        self.assertEqual(d.aufrufe[-1], {"anzahl": 5, "letzte": "abc", "am": va.laden(cfg)["am"]})
        self.assertFalse(e["ok"])
        self.assertEqual(va.laden(cfg)["letzte"], "abc")  # auffällig: Anker bleibt
        d.ergebnis = {"ok": True, "anzahl": 7, "letzte": "def", "befunde": []}
        va.pruefen(d, cfg)
        self.assertEqual((va.laden(cfg)["anzahl"], va.laden(cfg)["letzte"]), (7, "def"))
        QSettings().setValue(va.schluessel(cfg), "kein json")
        self.assertIsNone(va.laden(cfg))
        QSettings().remove(va.schluessel(cfg))

    def test_30f_vorgangsjournal_und_auszug(self):
        """Vorgangsjournal (Filter, Sicht, CSV, Integritätsprüfung, Vorgang öffnen) und Vorgangsauszug als PDF aus der
        Vorgangsakte; Menüeintrag unter „System“."""
        import tempfile
        from datetime import date
        from pathlib import Path
        from unittest import mock

        from qgis.PyQt.QtCore import QDate
        from qgis.PyQt.QtWidgets import QMessageBox

        from pachtkern import vorgang as vg
        from qgis_plugin.kommunal_pacht.ui import vorgang_dialog as vd
        from qgis_plugin.kommunal_pacht.ui.vorgang_journal import VorgangJournalDialog

        ctx = self.ctrl.ctx
        ctx.vorgaenge.ensure_schema()
        self.assertIn(self.ctrl.actions.get("vorgang_journal"), self.ctrl.menue_aktionen())
        dlg = VorgangJournalDialog(ctx)
        dlg.de_von.setDate(QDate(2000, 1, 1))
        dlg.cb_sicht.setCurrentIndex(dlg.cb_sicht.findData("fachlich"))
        dlg.laden()
        if not dlg.zeilen:
            self.skipTest("Keine Vorgangseinträge")
        self.assertTrue(all(z["ebene"] == vg.FACHLICH for z in dlg.zeilen))
        self.assertEqual(dlg.tbl.rowCount(), len(dlg.zeilen))
        dlg.cb_art.setCurrentIndex(dlg.cb_art.findData(vg.VERTRAG))
        dlg.laden()
        self.assertTrue(all(z["objekt_art"] == vg.VERTRAG for z in dlg.zeilen))
        with tempfile.TemporaryDirectory() as tmp:
            datei = dlg.exportieren(str(Path(tmp) / "journal"))
            self.assertEqual(len(datei.read_text(encoding="utf-8-sig").splitlines()) - 1, len(dlg.zeilen))
        with mock.patch.object(QMessageBox, "information") as info, \
                mock.patch.object(QMessageBox, "warning") as warnung:  # ein Befund soll scheitern, nicht hängen
            e = dlg.integritaet_pruefen()
        self.assertTrue(e["ok"], warnung.call_args)
        self.assertIn(e["letzte"], info.call_args[0][2])
        dlg.tbl.selectRow(0)
        with mock.patch.object(vd.VorgangDialog, "show"):
            akte = dlg.vorgang_oeffnen()
            self.assertEqual(akte.akte.vorgang.objekt_schluessel, dlg.zeilen[0]["objekt_schluessel"])
        dlg.deleteLater()

        # Vorgangsauszug (PDF) aus der Akte – ohne Ablage am Vertrag
        vid = int(dlg.zeilen[0]["objekt_schluessel"])
        akte = vd.VorgangDialog(ctx, vg.VERTRAG, vid).akte
        self.assertTrue(akte.btn_pdf.isEnabled())
        with tempfile.TemporaryDirectory() as tmp:
            pdf = akte.auszug_speichern(str(Path(tmp) / "auszug"), ablegen=False)
            self.assertEqual(pdf.suffix, ".pdf")
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
        from qgis_plugin.kommunal_pacht.ui import vorgang_auszug as va
        html_text = va.auszug_html(akte.vorgang, akte.eintraege, "fachlich", [], "Musterstadt", None,
                                   {"ok": True, "anzahl": 5, "letzte": "ab" * 32, "befunde": []})
        self.assertIn(akte.vorgang.vorgangsnummer, html_text)
        self.assertIn("Prüfsummen-Kette", html_text)
        self.assertIn(f"{date.today():%d.%m.%Y}", html_text)

    def test_30g_paechter_paket(self):
        """Pächter-Pakete: Dialog mit Vorauswahl, je Pächter zufälliges Passwort (Passwortliste an eigenem Ablageort, #452),
        eigenes Passwort zu kurz; Freigabe sonstiger Dokumente im Dokumentdialog; Menüeintrag unter „Daten“."""
        import csv as _csv
        import tempfile
        from datetime import date
        from pathlib import Path

        from qgis_plugin.kommunal_pacht.ui.paechter_paket_dialog import PaechterPaketDialog
        from qgis_plugin.kommunal_pacht.ui.sonstiges_dokument_dialog import SonstigesDokumentDialog

        ctx = self.ctrl.ctx
        self.assertIn(self.ctrl.actions.get("paechter_paket"), self.ctrl.menue_aktionen())
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid LIMIT 1;")
            gml = cur.fetchone()["gml_id"]
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname) "
                        "VALUES ('UIPP-P', 'Uipaket', 'Ute') RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIPP-1', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        try:
            ctx.repo.create_pacht_flaeche_from_alkis(vid, "UIPP Los", "ACKER", 400.0, [gml])
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            # Freigabe im Dokumentdialog
            with tempfile.TemporaryDirectory() as tmp:
                datei = Path(tmp) / "brief.pdf"
                datei.write_bytes(b"%PDF-1.4 brief")
                dlg = SonstigesDokumentDialog(ctx.dokumente, v)
                dlg.ed_datei.setText(str(datei))
                dlg.cb_bezeichnung.setEditText("UIPP Brief")
                dlg.chk_paechter.setChecked(True)
                dlg._speichern()
            self.assertTrue(ctx.paechter_paket.freigegeben(dlg.dokument_id))
            d = next(x for x in ctx.dokumente.list_dokumente(vid) if x["id"] == dlg.dokument_id)
            dlg2 = SonstigesDokumentDialog(ctx.dokumente, v, dokument=d)
            self.assertTrue(dlg2.chk_paechter.isChecked())
            dlg2.chk_paechter.setChecked(False)
            dlg2._speichern()
            self.assertFalse(ctx.paechter_paket.freigegeben(dlg.dokument_id))

            pd = PaechterPaketDialog(ctx, [partei])
            self.assertEqual(pd.gewaehlt(), [partei])
            pd.ed_liste.setText("")
            self.assertFalse(pd.btn_erzeugen.isEnabled())  # ohne Ablageort der Passwortliste (#452)
            pd.ed_ordner.setText(str(Path(tempfile.gettempdir()) / "pakete"))
            pd.ed_liste.setText(str(Path(tempfile.gettempdir()) / "liste"))
            self.assertTrue(pd.btn_erzeugen.isEnabled())
            pd.rb_eigen.setChecked(True)
            pd.ed_passwort.setText("kurz")
            self.assertFalse(pd.btn_erzeugen.isEnabled())
            self.assertIn("mindestens 14", pd.lbl.text())
            pd.rb_zufall.setChecked(True)
            with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as tmp_liste:
                # Passwortliste nie im Paketordner (#452): ohne Ablageort oder darin kein Paket
                from unittest import mock

                with mock.patch("qgis_plugin.kommunal_pacht.ui.paechter_paket_dialog.QMessageBox.warning") as warnung:
                    self.assertEqual(pd.erzeugen(tmp, ""), [])
                    self.assertEqual(pd.erzeugen(tmp, str(Path(tmp) / "Passwoerter")), [])
                    self.assertEqual(warnung.call_count, 2)
                self.assertEqual(list(Path(tmp).iterdir()), [])
                pd.ed_ordner.setText(tmp)
                pd.ed_liste.setText(tmp)
                self.assertFalse(pd.btn_erzeugen.isEnabled())
                pd.ed_liste.setText(tmp_liste)
                self.assertTrue(pd.btn_erzeugen.isEnabled())
                erg = pd.erzeugen(tmp, tmp_liste)
                self.assertEqual(len(erg), 1)
                self.assertTrue(erg[0]["pfad"].is_file())
                self.assertFalse(list(Path(tmp).rglob("Passwortliste_*.csv")))
                listen = list(Path(tmp_liste).glob("Passwortliste_*.csv"))
                self.assertEqual(len(listen), 1)
                if os.name == "posix":
                    self.assertEqual(listen[0].stat().st_mode & 0o077, 0)
                with listen[0].open(encoding="utf-8-sig") as f:
                    zeilen = list(_csv.reader(f, delimiter=";"))
                self.assertEqual(zeilen[1][:2], ["Uipaket, Ute", erg[0]["pfad"].name])
                self.assertRegex(zeilen[1][2], r"^\w{4}-\w{4}-\w{4}$")
                self.assertIn(f"{date.today():%Y-%m-%d}", erg[0]["pfad"].name)
            pd.ed_suche.setText("§§kein§§")
            self.assertTrue(all(pd.tbl.isRowHidden(r) for r in range(pd.tbl.rowCount())))
            pd.deleteLater()
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang_pflege', 'an', true);")
                cur.execute("DELETE FROM pacht.vorgang_aktion WHERE vorgang_id IN (SELECT id FROM pacht.vorgang "
                            "WHERE objekt_art = 'PAECHTER' AND objekt_schluessel = %s);", (str(partei),))
                cur.execute("DELETE FROM pacht.vorgang WHERE objekt_art = 'PAECHTER' AND objekt_schluessel = %s;",
                            (str(partei),))
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_30h_paechter_doubletten_issue_254(self):
        """Pächter-Doubletten: Menüeintrag, Suchlauf mit „Keine Doublette“, Wahldialog, Vereinigungsdialog
        (Ziel wählbar, Begründungspflicht, Feldauswahl, Deaktivieren) und Kontextmenü im Pächter-Tab."""
        from qgis_plugin.kommunal_pacht.ui.paechter_doubletten_dialog import (
            DoublettenSuchlaufDialog, PaechterWahlDialog, VereinigenDialog)

        ctx = self.ctrl.ctx
        self.assertIn(self.ctrl.actions.get("paechter_doubletten"), self.ctrl.menue_aktionen())
        ids = {}
        with ctx.db.get_cursor(commit=True) as cur:
            for key, nr, name, vor, ort in (("a", "UIDB-1", "Uidoppel", "Gerd", "Musterstadt"),
                                            ("b", "UIDB-2", "Gerd Uidoppel", None, None),
                                            ("c", "UIDB-3", "Uidoppelt", "Gerda", None)):
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname, ort) "
                            "VALUES (%s, %s, %s, %s) RETURNING id;", (nr, name, vor, ort))
                ids[key] = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIDB-V1', %s, '2024-01-01');", (ids["b"],))
        paar = lambda x, y: tuple(sorted((ids[x], ids[y])))  # noqa: E731
        try:
            with vorgaenge_erfassen(ctx.db):
                s = DoublettenSuchlaufDialog(ctx)
                self.assertEqual(s.sp_schwelle.value(), 75)
                s.suchen()
                zeilen = {(k.a["id"], k.b["id"]): r for r, k in enumerate(s.kandidaten)}
                self.assertIn(paar("a", "b"), zeilen)
                self.assertFalse(s.btn_vereinigen.isEnabled())
                if paar("a", "c") in zeilen:  # ähnlicher Name – ausdrücklich keine Doublette
                    s.tbl.selectRow(zeilen[paar("a", "c")])
                    self.assertTrue(s.btn_keine.isEnabled())
                    self.assertTrue(s.keine_doublette())
                    self.assertNotIn(paar("a", "c"), {(k.a["id"], k.b["id"]) for k in s.kandidaten})
                s.tbl.selectRow(next(r for r, k in enumerate(s.kandidaten) if (k.a["id"], k.b["id"]) == paar("a", "b")))
                self.assertTrue(s.btn_vereinigen.isEnabled())
                s.deleteLater()

                w = PaechterWahlDialog(ctx, ids["a"])
                self.assertEqual(w.cb.findData(ids["a"]), -1)
                w.cb.setCurrentIndex(w.cb.findData(ids["b"]))
                self.assertEqual(w.partei_id(), ids["b"])
                w.deleteLater()

                d = VereinigenDialog(ctx, [ids["a"], ids["b"]])
                self.assertEqual(d.ziel_id(), ids["b"])  # Vorschlag: der mit Verträgen
                self.assertIn("<b>0 Vertrag", d.lbl_vorschau.text())
                d.rb_ziel[ids["a"]].setChecked(True)     # der Benutzer entscheidet
                self.assertIn("UIDB-V1", d.lbl_vorschau.text())
                self.assertEqual(d.quell_ids(), [ids["b"]])
                self.assertFalse(d.btn_ok.isEnabled())   # Begründung Pflicht
                d.ed_grund.setPlainText("doppelt angelegt")
                self.assertTrue(d.btn_ok.isEnabled())
                self.assertEqual(d.werte()["ort"], "Musterstadt")
                d.rb_deaktivieren.setChecked(True)
                e = d.ausfuehren(nachfragen=False)
                self.assertEqual(e["vertraege"], ["UIDB-V1"])
                with ctx.db.get_cursor() as cur:
                    cur.execute("SELECT paechter_id FROM pacht.vertrag WHERE vertragsnummer = 'UIDB-V1';")
                    self.assertEqual(cur.fetchone()["paechter_id"], ids["a"])
                    cur.execute("SELECT aktiv FROM pacht.partei WHERE id = %s;", (ids["b"],))
                    self.assertFalse(cur.fetchone()["aktiv"])

                # Kontextmenü im Pächter-Tab
                from unittest import mock

                panel = next(x for x in self.ctrl.navigator.tabs.panels if x.panel_id == "paechter")
                with mock.patch("qgis_plugin.kommunal_pacht.ui.paechter_doubletten_dialog.vereinigen_starten",
                                return_value=None) as m:
                    panel.vereinigen()
                    m.assert_called_once()
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer = 'UIDB-V1';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr LIKE 'UIDB-%%';")

    def test_30j_parallelbetrieb_issue_273(self):
        """Verbinden im Parallelbetrieb: keine Schemaänderungen, Hinweis und Statuszeile; bei „nur lesen“ sind
        Datenbanksitzungen schreibgeschützt und der Pachtflächen-Layer gesperrt – und danach wieder frei."""
        from qgis_plugin.kommunal_pacht.core import parallelbetrieb as pb

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        status = []
        ctx.connection_changed.connect(lambda ok, text: status.append(text))
        bar = self.iface.bar
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("CREATE SCHEMA pacht_migration; CREATE TABLE pacht_migration.angewendet (nummer int PRIMARY KEY);")
        try:
            self.ctrl.refresh_all()
            self.assertFalse(ctx.db.nur_lesen)
            self.assertTrue(status and status[-1].endswith("· Parallelbetrieb"), status[-1:])
            self.assertTrue(any("Parallelbetrieb" in t for _, t in bar.messages))
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s) "
                            "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;", (pb.KEY_MODUS, pb.NUR_LESEN))
            self.ctrl.refresh_all()
            self.assertTrue(ctx.db.nur_lesen)
            self.assertTrue(status[-1].endswith("· nur lesen"), status[-1])
            self.assertTrue(any(t.startswith("Nur lesen") for _, t in bar.messages))
            lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
            if lyr is not None:
                self.assertTrue(lyr.readOnly())
        finally:
            ctx.db.nur_lesen = False
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DROP SCHEMA IF EXISTS pacht_migration CASCADE;")
                cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (pb.KEY_MODUS,))
            self.ctrl.refresh_all()
        self.assertFalse(ctx.db.nur_lesen)
        self.assertNotIn("·", status[-1])
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
        if lyr is not None:
            self.assertFalse(lyr.readOnly())

    def test_30i_paechter_loeschen_deaktivieren_issue_259(self):
        """Pächter-Tab: Filter aktiv/ohne Vertrag/inaktiv/alle, inaktive ausgegraut mit Zusatz; Dialog sperrt Pächter mit
        Vertrag, zeigt Bezüge, Begründungspflicht, Deaktivieren und Löschen; Reaktivieren."""
        from unittest import mock

        from qgis_plugin.kommunal_pacht.ui import paechter_entfernen_dialog as ped

        ctx = self.ctrl.ctx
        ids = {}
        with ctx.db.get_cursor(commit=True) as cur:
            for key, nr, name in (("mit", "UIENTF-1", "Uientfmit"), ("ohne", "UIENTF-2", "Uientfohne")):
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES (%s, %s) RETURNING id;",
                            (nr, name))
                ids[key] = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIENTF-V1', %s, '2024-01-01');", (ids["mit"],))
        panel = next(x for x in self.ctrl.navigator.tabs.panels if x.panel_id == "paechter")
        try:
            with vorgaenge_erfassen(ctx.db):
                panel.refresh()

                def namen():
                    return [panel.tbl.item(r, 0).text() for r in range(panel.tbl.rowCount())
                            if "Uientf" in panel.tbl.item(r, 0).text()]

                panel.cb_filter.setCurrentIndex(panel.cb_filter.findData("ohne"))
                self.assertEqual(namen(), ["Uientfohne"])
                d = ped.PaechterEntfernenDialog(ctx, list(ids.values()))
                self.assertEqual((d.frei, d.gesperrt), ([ids["ohne"]], [ids["mit"]]))
                self.assertIn("1 Pächter mit Vertrag", d.lbl.text())
                self.assertTrue(d.rb_deaktivieren.isChecked())
                self.assertTrue(d.btn_ok.isEnabled())
                d.ausfuehren(nachfragen=False)
                self.assertEqual(d.ergebnis, {"deaktiviert": 1})
                panel.refresh()
                self.assertEqual(namen(), [])                                  # Filter: aktive ohne Vertrag
                panel.cb_filter.setCurrentIndex(panel.cb_filter.findData("inaktiv"))
                self.assertEqual(namen(), ["Uientfohne (inaktiv)"])
                panel.cb_filter.setCurrentIndex(panel.cb_filter.findData("aktiv"))
                panel.zeige_partei(ids["ohne"])                                # wechselt auf „alle“
                self.assertEqual(panel.cb_filter.currentData(), "alle")
                self.assertEqual(panel.tbl.selected_payload()["id"], ids["ohne"])
                with mock.patch.object(ped, "begruendung_einholen", return_value="wieder da"):
                    self.assertEqual(panel.reaktivieren(), 1)
                self.assertTrue(next(p for p in ctx.repo.list_parteien() if p["id"] == ids["ohne"])["aktiv"])

                # Löschen mit Begründungspflicht
                with ctx.db.get_cursor() as cur:
                    cur.execute("SELECT begruendung FROM pacht.vorgang_aktionsart WHERE code = 'PAECHTER_GELOESCHT';")
                    stufe = cur.fetchone()["begruendung"]
                with ctx.db.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' "
                                "WHERE code = 'PAECHTER_GELOESCHT';")
                try:
                    d = ped.PaechterEntfernenDialog(ctx, [ids["ohne"]])
                    d.rb_loeschen.setChecked(True)
                    self.assertFalse(d.btn_ok.isEnabled())
                    self.assertIn("Pflicht", d.lbl_grund.text())
                    d.ed_grund.setPlainText("nicht mehr benötigt")
                    self.assertTrue(d.btn_ok.isEnabled())
                    d.ausfuehren(nachfragen=False)
                    self.assertEqual(d.ergebnis["namen"], ["Uientfohne"])
                finally:
                    with ctx.db.get_cursor(commit=True) as cur:
                        cur.execute("UPDATE pacht.vorgang_aktionsart SET begruendung = %s "
                                    "WHERE code = 'PAECHTER_GELOESCHT';", (stufe,))
                d = ped.PaechterEntfernenDialog(ctx, [ids["mit"]])              # nur gesperrte: nichts zu tun
                self.assertFalse(d.btn_ok.isEnabled())
                self.assertIsNone(d.ausfuehren(nachfragen=False))
                d.deleteLater()
        finally:
            panel.cb_filter.setCurrentIndex(panel.cb_filter.findData("aktiv"))
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.vorgang', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer = 'UIENTF-V1';")
                cur.execute("DELETE FROM pacht.partei WHERE partei_nr LIKE 'UIENTF-%%';")

    def test_30c_info_dialog(self):
        """„Über die Pachtverwaltung“: Version, Mitwirkende, Systemangaben mit Datenbank, Kopieren, Menüeintrag."""
        from unittest import mock

        from qgis.PyQt.QtWidgets import QApplication

        from qgis_plugin.kommunal_pacht.core.hilfe import plugin_version
        from qgis_plugin.kommunal_pacht.ui import info_dialog as idlg

        self.assertIn(self.ctrl.actions.get("info"), self.ctrl.menue_aktionen())
        dlg = idlg.InfoDialog(self.ctrl.ctx.db)
        try:
            self.assertIn("Knut Wehr", dlg.lbl_mitwirkende.text())
            self.assertIn("Software Engineer", dlg.lbl_mitwirkende.text())
            self.assertIn("Jens Rieso", dlg.lbl_mitwirkende.text())
            self.assertIn("Product Owner", dlg.lbl_mitwirkende.text())
            # Angemessene rechtliche Hinweise (GPL-3.0 § 0): Copyright, Lizenz, keine Gewährleistung, Lizenztext
            lizenz = dlg.lbl_lizenz.text()
            for teil in ("Copyright 2026 Knut Wehr und Jens Rieso", "GPL-3.0-or-later", "ohne jede Gewährleistung",
                         "LICENSE</a>", "NOTICE</a>", "THIRD-PARTY-NOTICES.md</a>"):
                self.assertIn(teil, lizenz)
            angaben = dict(dlg.angaben)
            self.assertEqual(angaben["Plugin"], f"Kommunale Pachtverwaltung {plugin_version()}")
            self.assertRegex(angaben["PostgreSQL / PostGIS"], r"^\d+.* / \d")
            text = dlg.kopieren()
            self.assertEqual(QApplication.clipboard().text(), text)
            self.assertIn("QGIS:", text)
        finally:
            dlg.close()
        # ohne Datenbank: keine Datenbankzeilen
        self.assertNotIn("Datenbank", dict(idlg.systemangaben(None)))
        with mock.patch.object(idlg.InfoDialog, "exec_", return_value=0) as anzeigen:
            self.ctrl.actions.get("info").trigger()
        anzeigen.assert_called_once()

    def test_30d_gliederung_reparatur(self):
        """Reparatur: übrig gebliebene unverpachtete Teilflächen erscheinen als Befund; Gliederungsdialog „Auflösen“
        bzw. Wartungsdialog „Markierte reparieren“, Bericht, Menüeintrag."""
        from unittest import mock

        from qgis.PyQt.QtWidgets import QApplication

        from pachtkern import gliederung as gl
        from pachtkern import pachtflaeche_status as ps
        from qgis_plugin.kommunal_pacht.ui import gliederung_dialog as gd
        from qgis_plugin.kommunal_pacht.ui import gliederung_reparatur_dialog as rd

        ctx = self.ctrl.ctx
        svc = ctx.gliederung
        vorlage = {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 400.0}
        vertrag = partei = None
        gml_liste = []

        def anlegen():
            with ctx.db.get_cursor() as cur:
                cur.execute("""
                    SELECT f.gml_id, ST_AsText(f.wkb_geometry) AS wkt FROM public.ax_flurstueck f
                    WHERE f.endet IS NULL AND ST_Area(f.wkb_geometry) > 6000
                      AND NOT EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE ST_Intersects(pf.geom, f.wkb_geometry))
                      AND NOT EXISTS (SELECT 1 FROM pacht.teilflaeche t WHERE t.alkis_gml_id = f.gml_id)
                    ORDER BY ST_Area(f.wkb_geometry) DESC LIMIT 1 OFFSET 5;""")
                f = cur.fetchone()
                cur.execute("""
                    WITH g AS (SELECT ST_GeomFromText(%s, 25832) AS geom),
                    x AS (SELECT ST_XMin(geom) AS x0, ST_XMax(geom) AS x1, ST_YMin(geom) - 1 AS y0,
                                 ST_YMax(geom) + 1 AS y1 FROM g)
                    SELECT ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope(x0 - 1, y0, (x0 + x1) / 2, y1, 25832))) AS w,
                           ST_AsText(ST_Intersection(g.geom, ST_MakeEnvelope((x0 + x1) / 2, y0, x1 + 1, y1, 25832))) AS o
                    FROM g, x;""", (f["wkt"],))
                s_ = cur.fetchone()
            gml_liste.append(f["gml_id"])
            svc.schneiden(f["gml_id"], None, [
                {"wkt": s_["w"], "ziel": gl.NEUES_LOS, "vertrag_id": vertrag, "bezeichnung": "UIREP Los"},
                {"wkt": s_["o"], "ziel": gl.NICHT_VERPACHTET}], vorlage)
            los = next(t["pacht_flaeche_id"] for t in svc.teilflaechen(f["gml_id"]) if t["status"] == gl.VERPACHTET)
            ps.PachtflaecheStatusService(ctx.db).ausfuehren([los], ps.LOESCHEN, "Test Reparatur")
            return f["gml_id"]

        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIREP-P', 'UI-Reparatur') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIREP-1', %s, '2024-01-01') RETURNING id;", (partei,))
            vertrag = cur.fetchone()["id"]
        try:
            # Gliederungsdialog: Befund und „Auflösen …“
            gml = anlegen()
            dlg = gd.GliederungDialog(ctx, gml)
            self.assertEqual(len(dlg.teile), 2)
            self.assertIn("keine davon verpachtet", dlg.lbl_pruefung.text())
            self.assertTrue(dlg.btn_aufloesen.isEnabled())
            with mock.patch.object(gd.QMessageBox, "question", return_value=gd.QMessageBox.Yes):
                dlg.btn_aufloesen.click()
            self.assertEqual(dlg.teile, [])
            self.assertFalse(dlg.btn_aufloesen.isEnabled())
            dlg.close()

            # Wartungsdialog: Befund gelistet, markiert reparieren, Bericht
            gml2 = anlegen()
            wd = rd.GliederungReparaturDialog(ctx)
            zeile = next(r for r in range(wd.tbl.rowCount()) if wd.tbl.item(r, 0).data(Qt.UserRole)["gml"] == gml2)
            self.assertEqual(wd.tbl.item(zeile, 6).text(), "Gliederung auflösen")
            for r in range(wd.tbl.rowCount()):  # nur die eigene Zeile reparieren
                if r != zeile and wd.tbl.item(r, 0).flags() & Qt.ItemIsUserCheckable:
                    wd.tbl.item(r, 0).setCheckState(Qt.Unchecked)
            self.assertEqual([b["gml"] for b in wd.angehakt()], [gml2])
            self.assertEqual(wd.reparieren(nachfragen=False), 1)
            self.assertNotIn(gml2, [b["gml"] for b in wd.befunde])
            self.assertEqual(svc.teilflaechen(gml2), [])
            text = wd.bericht_kopieren()
            self.assertEqual(QApplication.clipboard().text(), text)
            self.assertIn("Gliederung auflösen – danach 0 Teilfläche(n)", text)
            wd.close()
            self.assertIn(self.ctrl.actions.get("gliederung_reparatur"), self.ctrl.menue_aktionen())
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vertrag,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                for g in gml_liste:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (g,))

    def test_30e_statistik_fenster_issue_202(self):
        """Fenster „Statistik“: Menü, Überblick mit Kacheln und Diagrammen, Auswertung mit Tabelle (numerisch
        sortiert), Summenzeile, Diagrammart und Wertspalte wählbar, Export CSV/XLSX, Diagramm als Bild."""
        from datetime import date
        import tempfile
        from pathlib import Path
        from unittest import mock

        from pachtkern import statistik as st
        from qgis_plugin.kommunal_pacht.core import statistik_karte as sk
        from qgis_plugin.kommunal_pacht.ui import statistik_fenster as sf

        self.assertIn(self.ctrl.actions.get("statistik"), self.ctrl.menue_aktionen())
        dlg = self.ctrl.open_statistik()
        try:
            self.assertIsInstance(dlg, sf.StatistikFenster)
            self.assertIs(self.ctrl.open_statistik(), dlg)  # zweiter Aufruf: dasselbe Fenster
            # Überblick
            self.assertEqual(dlg.aktueller_code(), sf.UEBERBLICK)
            self.assertEqual(dlg.seiten.currentIndex(), 0)
            self.assertEqual(set(dlg.kacheln), {k.code for k in st.KENNZAHLEN})
            aktiv = next(k for k in dlg.kennzahlen if k["code"] == "vertraege_aktiv")
            self.assertEqual(dlg.kacheln["vertraege_aktiv"].lbl_wert.text(), aktiv["text"])
            self.assertFalse(dlg.ueberblick_diagramme["flaeche_nutzungsart"].leer())
            # Baum: alle Auswertungen nach Gruppen
            codes = [it.data(0, sf.ROLLE_CODE) for it in dlg.baum.findItems("*", Qt.MatchWildcard | Qt.MatchRecursive)
                     if it.data(0, sf.ROLLE_CODE)]
            self.assertEqual(codes, [sf.UEBERBLICK] + [a.code for _g, l in st.nach_gruppen() for a in l]
                             + [sf.KARTE + t.code for t in sk.THEMEN])

            # Auswertung: Tabelle, Summe, Diagramm
            self.assertTrue(dlg.zeige("paechter_flaeche"))
            self.assertEqual(dlg.seiten.currentIndex(), 1)
            e = dlg.ergebnis
            self.assertEqual(dlg.tbl.rowCount(), len(e.zeilen))
            self.assertEqual([dlg.tbl.horizontalHeaderItem(c).text() for c in range(dlg.tbl.columnCount())],
                             [s.titel for s in e.auswertung.spalten])
            self.assertIn("Summe:", dlg.lbl_summe.text())
            self.assertEqual(dlg.cb_diagramm.currentData(), st.BALKEN_QUER)
            self.assertFalse(dlg.diagramm.leer())
            # numerisch sortieren: Fläche absteigend -> größter Pächter oben
            dlg.tbl.sortItems(3, Qt.DescendingOrder)
            groesste = max(float(z["ha"]) for z in e.zeilen)
            self.assertEqual(dlg.tbl.item(0, 3).text(), st.wert_text(groesste, st.HA))
            # andere Wertspalte und Diagrammart
            dlg.cb_wert.setCurrentIndex(dlg.cb_wert.findData("pacht"))
            dlg.cb_diagramm.setCurrentIndex(dlg.cb_diagramm.findData(st.KREIS))
            dlg._diagramm_zeigen()
            self.assertEqual((dlg.diagramm.art, dlg.diagramm.typ), (st.KREIS, st.EURO))
            dlg.cb_diagramm.setCurrentIndex(dlg.cb_diagramm.findData(st.OHNE))
            dlg._diagramm_zeigen()
            self.assertTrue(dlg.diagramm.isHidden())
            bild = dlg.ueberblick_diagramme["flaeche_nutzungsart"].bild(600, 350)
            self.assertEqual((bild.width(), bild.height()), (600, 350))

            # Export
            with tempfile.TemporaryDirectory() as tmp:
                csv = dlg.exportieren("csv", str(Path(tmp) / "pächter"))
                self.assertEqual(csv.suffix, ".csv")
                self.assertTrue(csv.read_text(encoding="utf-8-sig").startswith("Pächter;Ort;Verträge;Fläche (ha)"))
                xlsx = dlg.exportieren("xlsx", str(Path(tmp) / "pächter.xlsx"))
                self.assertTrue(xlsx.exists())
                # Teil 2: Diagramm als Bild (PNG, SVG)
                dlg.cb_diagramm.setCurrentIndex(dlg.cb_diagramm.findData(st.BALKEN))
                dlg._diagramm_zeigen()
                self.assertTrue(dlg.btn_bild.isEnabled())
                png = dlg.bild_speichern(str(Path(tmp) / "diagramm.png"))
                self.assertEqual(png.read_bytes()[:4], b"\x89PNG")
                svg = dlg.bild_speichern(str(Path(tmp) / "diagramm.svg"))
                self.assertIn("<svg", svg.read_text(encoding="utf-8"))
                # Teil 2: PDF-Bericht
                from qgis_plugin.kommunal_pacht.ui import statistik_bericht as sb

                auswahl = sb.BerichtDialog(dlg.auswertungen(), parent=dlg)
                self.assertTrue(auswahl.ueberblick())
                self.assertEqual(auswahl.codes(), [a.code for a in st.AUSWERTUNGEN if a.code in sb.STANDARD])
                auswahl.alle(False)
                auswahl.it_ueberblick.setCheckState(0, Qt.Unchecked)
                self.assertFalse(auswahl.buttons.button(auswahl.buttons.Ok).isEnabled())
                auswahl.alle(True)
                self.assertEqual(len(auswahl.codes()), len(st.AUSWERTUNGEN))
                auswahl.deleteLater()
                pdf = dlg.bericht(str(Path(tmp) / "bericht"), ["flaeche_nutzungsart", "verlauf_vertraege", "pacht_fehlt"])
                self.assertEqual(pdf.suffix, ".pdf")
                self.assertEqual(pdf.read_bytes()[:5], b"%PDF-")
                self.assertGreater(pdf.stat().st_size, 20000)
                e = dlg.dienst.ausfuehren("flaeche_nutzungsart")
                rumpf = sb.bericht_html([e], dlg.dienst.kennzahlen(), "Musterstadt",
                                        vergleich=(date(2026, 1, 1), {"vertraege_aktiv": 1.0}))
                for text in ("Statistik der Pachtverwaltung", "Musterstadt", "Überblick", "Aktive Verträge",
                             "seit 01.01.2026", "Flächen: Fläche nach Nutzungsart", "data:image/png", "<b>Summe</b>"):
                    self.assertIn(text, rumpf)
                self.assertIsNone(sb.diagramm_png(dlg.dienst.ausfuehren("pacht_fehlt")))
                self.assertNotIn("Überblick", sb.bericht_html([e], None))
            # Verlauf
            self.assertTrue(dlg.zeige("verlauf_vertraege"))
            self.assertEqual(dlg.cb_diagramm.currentData(), st.LINIE)
            self.assertFalse(dlg.diagramm.leer())
            self.assertTrue(dlg.zeige("verlauf_stichtage"))
            # Überblick: Änderung seit dem letzten Stichtag, „Stichtag speichern“
            with mock.patch.object(dlg.dienst, "vergleich", return_value=(date(2026, 1, 1), {"vertraege_aktiv": 1.0})), \
                    mock.patch.object(dlg.dienst, "stichtag_speichern", return_value=12) as speichern:
                self.assertTrue(dlg.zeige(sf.UEBERBLICK))
                self.assertRegex(dlg.kacheln["vertraege_aktiv"].lbl_aenderung.text(), r"^\+\d+ seit 01\.01\.2026$")
                self.assertEqual(dlg.kacheln["flaeche_ha"].lbl_aenderung.text(), "")
                self.assertTrue(dlg.stichtag_speichern())
                speichern.assert_called_once()
            # Teil 3: Kartenthemen – Legende, Layer in eigener Gruppe, GeoPackage
            from qgis.core import QgsProject, QgsVectorLayer

            projekt = QgsProject.instance()
            self.assertTrue(dlg.zeige(sf.KARTE + "nutzungsart"))
            self.assertEqual(dlg.seiten.currentIndex(), 2)
            self.assertTrue(dlg.w_eigentuemer.isHidden())
            self.assertEqual(dlg.tbl_legende.rowCount(), len(dlg.legende))
            self.assertGreater(len(dlg.legende), 0)
            self.assertEqual(dlg.karte_diagramm.farben, [k["farbe"] for k in dlg.legende if k["ha"] > 0])
            self.assertFalse(dlg.btn_karte_entfernen.isEnabled())
            lyr = dlg.karte_zeigen()
            try:
                self.assertTrue(lyr.isValid())
                self.assertEqual(lyr.featureCount(), sum(k["anzahl"] for k in dlg.legende))
                self.assertEqual((lyr.renderer().type(), lyr.renderer().classAttribute()), ("categorizedSymbol", "klasse"))
                self.assertEqual(len(lyr.renderer().categories()), len(dlg.legende))
                gruppe = projekt.layerTreeRoot().findGroup(sk.GRUPPE)
                self.assertEqual([n.name() for n in gruppe.children()], [sk.LAYER_PRAEFIX + "Pachtflächen nach Nutzungsart"])
                dlg.karte_zeigen()  # ersetzt den Layer, kein zweiter
                self.assertEqual(len(projekt.mapLayersByName(dlg.karte.layername("nutzungsart"))), 1)
                self.assertTrue(dlg.btn_karte_entfernen.isEnabled())
                self.assertTrue(dlg.zeige(sf.KARTE + "restlaufzeit"))
                self.assertEqual([dlg.tbl_legende.item(r, 1).text() for r in range(dlg.tbl_legende.rowCount())],
                                 [k.wert for k in sk.thema("restlaufzeit").klassen])
                dlg.karte_zeigen()
                self.assertEqual(len(projekt.layerTreeRoot().findGroup(sk.GRUPPE).children()), 2)
            finally:
                dlg.karte.aus_karte()
            self.assertIsNone(projekt.layerTreeRoot().findGroup(sk.GRUPPE))
            # Flurstücke der Kommune: ohne Angabe zum Eigentümer nur der Hinweis
            with mock.patch.object(dlg.karte, "eigentuemer", return_value=""), \
                    mock.patch.object(dlg.karte, "set_eigentuemer") as setzen:
                self.assertTrue(dlg.zeige(sf.KARTE + "kommunal"))
                self.assertFalse(dlg.w_eigentuemer.isHidden())
                self.assertGreater(dlg.cb_eigentuemer.count(), 0)
                self.assertIn("Eigentümer", dlg.lbl_karte_hinweis.text())
                self.assertFalse(dlg.btn_karte_zeigen.isEnabled())
                dlg.cb_eigentuemer.setCurrentIndex(0)
                dlg.eigentuemer_uebernehmen()
                setzen.assert_called_once_with(dlg.cb_eigentuemer.itemData(0))
                with tempfile.TemporaryDirectory() as tmp:
                    self.assertTrue(dlg.zeige(sf.KARTE + "pachtpreis"))
                    gpkg = dlg.karte_exportieren(str(Path(tmp) / "thema"))
                    self.assertEqual(gpkg.suffix, ".gpkg")
                    ziel = QgsVectorLayer(f"{gpkg}|layername=pachtpreis", "x", "ogr")
                    self.assertEqual(ziel.featureCount(), sum(k["anzahl"] for k in dlg.legende))
                    self.assertEqual(ziel.renderer().type(), "categorizedSymbol")  # Stil liegt im GeoPackage
                    del ziel
                    alle = dlg.karte_exportieren(str(Path(tmp) / "alle.gpkg"), alle=True)
                    from osgeo import ogr

                    ds = ogr.Open(str(alle))
                    namen = {ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())}
                    ds = None
                    self.assertTrue({"nutzungsart", "pachtpreis", "restlaufzeit"} <= namen)
                    self.assertNotIn("kommunal", namen)  # ohne Eigentümer nicht berechenbar
            # Teil 4: eigene Auswertungen – Baukasten und SQL, bearbeiten, löschen, im Bericht
            from pachtkern import statistik_eigene as se
            from qgis.PyQt.QtWidgets import QMessageBox

            from qgis_plugin.kommunal_pacht.ui.statistik_eigene_dialog import EigeneAuswertungDialog

            self.assertFalse(dlg.btn_bearbeiten.isEnabled())
            try:
                eigen = EigeneAuswertungDialog(self.ctrl.ctx, parent=dlg)
                self.assertEqual((eigen.art, eigen.seiten.currentIndex(), eigen.cb_diagramm.currentData()),
                                 (se.BAUKASTEN, 0, st.BALKEN_QUER))
                self.assertIsNone(eigen.vorschau())                       # noch keine Kriterien
                self.assertIn("Kriterien", eigen.lbl_vorschau.text())
                eigen.kriterien_waehlen({"objekt": "VERTRAG", "verknuepfung": "UND",
                                         "bedingungen": [{"feld": "status", "op": "in", "wert": ["AKTIV"]}]})
                self.assertIn("Status", eigen.lbl_kriterien.text())
                self.assertEqual([eigen.cb_wert.itemData(i) for i in range(eigen.cb_wert.count())],
                                 [se.ANZAHL, "flaeche_ha", "jahrespacht"])
                eigen.cb_gruppe.setCurrentIndex(eigen.cb_gruppe.findData("vertragsart"))
                eigen.cb_wert.setCurrentIndex(eigen.cb_wert.findData("flaeche_ha"))
                e = eigen.vorschau()
                self.assertEqual(eigen.tbl.rowCount(), len(e.zeilen))
                self.assertEqual(eigen.tbl.horizontalHeaderItem(0).text(), "Vertragsart")
                with mock.patch.object(QMessageBox, "warning") as warnung:
                    self.assertIsNone(eigen.speichern())                  # ohne Titel
                    warnung.assert_called_once()
                eigen.ed_titel.setText("STAT202 UI Fläche je Vertragsart")
                neu = eigen.speichern()
                self.assertIsNotNone(neu)
                dlg._baum_fuellen(f"{se.CODE_PRAEFIX}{neu}")
                self.assertEqual(dlg.aktueller_code(), f"{se.CODE_PRAEFIX}{neu}")
                self.assertEqual(dlg.seiten.currentIndex(), 1)
                self.assertTrue(dlg.btn_bearbeiten.isEnabled() and dlg.btn_loeschen.isEnabled())
                self.assertEqual(dlg.cb_wert.currentData(), "flaeche_ha")
                self.assertFalse(dlg.diagramm.leer())
                self.assertEqual(dlg.baum.currentItem().parent().text(0), se.GRUPPE)
                # bearbeiten: Dialog zeigt die gespeicherte Definition
                eigen = EigeneAuswertungDialog(self.ctrl.ctx, dlg._eigene_daten(), parent=dlg)
                self.assertEqual((eigen.ed_titel.text(), eigen.cb_gruppe.currentData(), eigen.cb_wert.currentData()),
                                 ("STAT202 UI Fläche je Vertragsart", "vertragsart", "flaeche_ha"))
                # SQL-Auswertung über das Fenster anlegen; Spalten ergeben sich aus der Abfrage
                sql_id = dlg.eigene_neu({"titel": "STAT202 UI SQL", "art": se.SQL, "diagramm": st.KREIS, "sql_text":
                                         "SELECT status, COUNT(*) AS vertraege FROM pacht.vertrag GROUP BY 1 ORDER BY 2 DESC"})
                self.assertEqual(dlg.aktueller_code(), f"{se.CODE_PRAEFIX}{sql_id}")
                self.assertEqual([dlg.tbl.horizontalHeaderItem(c).text() for c in range(dlg.tbl.columnCount())],
                                 ["Status", "Vertraege"])
                self.assertEqual(dlg.cb_diagramm.currentData(), st.KREIS)
                eigen = EigeneAuswertungDialog(self.ctrl.ctx, dlg._eigene_daten(), parent=dlg)
                self.assertEqual((eigen.art, eigen.seiten.currentIndex()), (se.SQL, 1))
                self.assertIn("pacht.vertrag", eigen.ed_sql.toPlainText())
                eigen.ed_sql.setPlainText("SELECT 1; DROP TABLE x")
                self.assertIsNone(eigen.vorschau())
                self.assertIn("Semikolon", eigen.lbl_vorschau.text())
                # ohne Administrationsrechte: SQL nicht wählbar, vorhandene nicht änderbar
                with mock.patch.object(dlg.dienst, "darf_sql", return_value=False):
                    eigen = EigeneAuswertungDialog(self.ctrl.ctx, dlg._eigene_daten(), parent=dlg)
                    self.assertTrue(eigen.ed_sql.isReadOnly())
                    self.assertFalse(eigen.buttons.button(eigen.buttons.Save).isEnabled())
                    self.assertFalse(EigeneAuswertungDialog(self.ctrl.ctx, parent=dlg).cb_art.model().item(1).isEnabled())
                    with mock.patch.object(QMessageBox, "information") as info:
                        self.assertFalse(dlg.eigene_loeschen(nachfragen=False))
                        info.assert_called_once()
                # eigene Auswertungen stehen auch im Bericht zur Wahl
                with tempfile.TemporaryDirectory() as tmp:
                    pdf = dlg.bericht(str(Path(tmp) / "eigene.pdf"), [f"{se.CODE_PRAEFIX}{neu}", f"{se.CODE_PRAEFIX}{sql_id}"],
                                      ueberblick=False)
                    self.assertGreater(pdf.stat().st_size, 10000)
                self.assertTrue(dlg.eigene_loeschen(nachfragen=False))
                self.assertEqual(dlg.aktueller_code(), sf.UEBERBLICK)
                self.assertNotIn("STAT202 UI SQL", [a.titel for a in dlg.auswertungen()])
            finally:
                with self.ctrl.ctx.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.statistik_auswertung WHERE titel LIKE 'STAT202%%';")
                dlg._baum_fuellen()
            # Liste ohne Diagramm
            self.assertTrue(dlg.zeige("pacht_fehlt"))
            self.assertTrue(dlg.diagramm.isHidden() or dlg.diagramm.leer())
            self.assertFalse(dlg.btn_bild.isEnabled())
            self.assertFalse(dlg.zeige("gibt_es_nicht"))
            self.assertTrue(dlg.zeige(sf.UEBERBLICK))
            self.assertEqual(dlg.seiten.currentIndex(), 0)
        finally:
            dlg.close()

    def test_30f_vertrag_kopieren(self):
        """Vertrag kopieren / vervielfältigen: Aktion, Dialog (Nummern, Pächter je Zeile, Flächenwahl, Felder aus den
        Stammdaten), Ⓚ und Filter in der Vertragsliste, Kennzeichen im Vertragsdialog und per Kontextmenü."""
        from unittest import mock

        from qgis.PyQt.QtWidgets import QDialog, QMessageBox

        from pachtkern import vertrag_kopie as vk
        from pachtkern import vertrag_sortierung as vs
        from qgis_plugin.kommunal_pacht.ui import vertrag_kopieren_dialog as kd
        from qgis_plugin.kommunal_pacht.ui.panels import vertraege_panel as vp
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog
        from qgis_plugin.kommunal_pacht.ui.vertrag_dialog import VertragDialog

        ctx = self.ctrl.ctx
        self.assertIn(self.ctrl.actions.get("vertrag_kopieren"), self.ctrl.menue_aktionen())
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (vk.KEY_FELDER,))
            r = cur.fetchone()
            felder_vorher = r["wert"] if r else None
        parteien, vid = [], None
        try:
            with ctx.db.get_cursor(commit=True) as cur:
                for nr in ("UIKOPIE-P1", "UIKOPIE-P2"):
                    cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES (%s, 'Uikopie') "
                                "RETURNING id;", (nr,))
                    parteien.append(cur.fetchone()["id"])
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, vertragsart, pachtbeginn, "
                            "aktenzeichen) VALUES ('UIKOPIE', %s, 'KLEINGARTEN', '2022-04-01', 'AZ-UI') RETURNING id;",
                            (parteien[0],))
                vid = cur.fetchone()["id"]
            # Stammdaten-Seite: Vorgabe der übernommenen Angaben
            sd = StammdatenDialog(ctx.stammdaten)
            seite = next(sd.tabs.widget(i) for i in range(sd.tabs.count())
                         if isinstance(sd.tabs.widget(i), kd.VertragKopieSeite))
            seite.laden()
            for code, chk in seite.chk.items():
                chk.setChecked(code in ("vertragsart", "aktenzeichen"))
            # Sortierung der Vertragsauswahl auf derselben Seite
            self.assertEqual(seite.titel, "Verträge")
            self.assertEqual(seite.sortierung(), vs.lese_sortierung(ctx.db))
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (vs.KEY_SORTIERUNG,))
                r = cur.fetchone()
                sortierung_vorher = r["wert"] if r else None
            seite.rb_sortierung[vs.NUMMER].setChecked(True)
            self.assertTrue(seite.speichern())
            self.assertEqual(ctx.vertrag_kopie.felder(), ["vertragsart", "aktenzeichen"])
            self.assertEqual(vs.lese_sortierung(ctx.db), vs.NUMMER)
            self.assertTrue(ctx.repo.list_vertraege()[0]["auswahl_text"].startswith(
                ctx.repo.list_vertraege()[0]["vertragsnummer"]))
            seite.rb_sortierung[vs.PAECHTER].setChecked(True)
            seite.speichern()
            erste = ctx.repo.list_vertraege()[0]
            self.assertEqual(erste["auswahl_text"], f"{erste['paechter_name']} – {erste['vertragsnummer']}")
            with ctx.db.get_cursor(commit=True) as cur:
                if sortierung_vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vs.KEY_SORTIERUNG,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (sortierung_vorher, vs.KEY_SORTIERUNG))
            sd.deleteLater()

            # Dialog: ohne Pachtlose nur „nicht übernehmen“; Felder aus den Stammdaten; Vertragstext nicht wählbar
            dlg = kd.VertragKopierenDialog(ctx, vid)
            self.assertEqual(dlg.ed_nummer.text(), "UIKOPIE-1")
            self.assertEqual(dlg.cb_paechter.partei(), parteien[0])
            self.assertTrue(dlg.rb_flaechen[vk.OHNE].isChecked())
            self.assertFalse(dlg.rb_flaechen[vk.UMGEHAENGT].isEnabled())
            self.assertEqual(dlg.felder(), ["vertragsart", "aktenzeichen"])
            self.assertFalse(dlg.chk_felder["vertragstext"].isEnabled())
            self.assertTrue(dlg.dt_beginn.isEnabled())               # Laufzeit wird nicht übernommen
            dlg.chk_felder["laufzeit"].setChecked(True)
            self.assertFalse(dlg.dt_beginn.isEnabled())
            dlg.chk_felder["laufzeit"].setChecked(False)
            # Vervielfältigen: drei Zeilen mit freien Nummern, Pächter je Zeile
            dlg.rb_viele.setChecked(True)
            self.assertEqual(dlg.seiten.currentIndex(), 1)
            self.assertEqual(dlg.cb_status.currentData(), "ENTWURF")
            self.assertEqual([dlg.tbl.item(r, 0).text() for r in range(dlg.tbl.rowCount())],
                             ["UIKOPIE-1", "UIKOPIE-2", "UIKOPIE-3"])
            dlg.sp_anzahl.setValue(2)
            self.assertEqual(dlg.tbl.rowCount(), 2)
            with mock.patch.object(QMessageBox, "warning") as warnung:      # Pächter fehlen
                self.assertEqual(dlg.erstellen(), [])
                self.assertIn("Pächter", warnung.call_args[0][2])
            dlg.tbl.cellWidget(0, 1).setCurrentIndex(dlg.tbl.cellWidget(0, 1).findData(parteien[1]))
            dlg.tbl.setCurrentCell(0, 0)
            dlg.paechter_fuer_alle()
            self.assertEqual([dlg.tbl.cellWidget(r, 1).partei() for r in range(2)], [parteien[1]] * 2)
            dlg.tbl.cellWidget(1, 1).setCurrentIndex(dlg.tbl.cellWidget(1, 1).findData(parteien[0]))
            dlg.dt_beginn.setDate(dlg.dt_beginn.date().addDays(10))
            neu = dlg.erstellen()
            self.assertEqual(len(neu), 2)
            self.assertEqual(dlg.result(), QDialog.Accepted)
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT vertragsnummer, paechter_id, vertragsart, aktenzeichen, status FROM pacht.vertrag "
                            "WHERE id = ANY(%s) ORDER BY vertragsnummer;", (neu,))
                self.assertEqual([tuple(r.values()) for r in cur.fetchall()],
                                 [("UIKOPIE-1", parteien[1], "KLEINGARTEN", "AZ-UI", "ENTWURF"),
                                  ("UIKOPIE-2", parteien[0], "KLEINGARTEN", "AZ-UI", "ENTWURF")])

            # nach dem Vervielfältigen zeigt die Liste nur die neuen Verträge, mit Ⓚ
            self.ctrl.nach_kopie(neu, "UIKOPIE")
            _APP.processEvents()
            panel = self.ctrl.navigator.tabs.panel("vertraege")
            panel.refresh()
            nummern = [panel.table.item(r, 0).text() for r in range(panel.table.rowCount())]
            self.assertEqual(sorted(nummern), [vp.KLON + "UIKOPIE-1", vp.KLON + "UIKOPIE-2"])
            self.assertIn("Kopie von UIKOPIE", panel.table.item(0, 0).toolTip())
            panel.id_filter_aufheben()
            # Filter „Ⓚ Klone, noch zu prüfen“
            i = next(i for i, (t, _f) in enumerate(vp.DOK_FILTER) if t.startswith("Ⓚ"))
            panel.cb_dok.setCurrentIndex(i)
            gezeigt = {panel.table.item(r, 0).data(Qt.UserRole)["id"] for r in range(panel.table.rowCount())}
            self.assertTrue(set(neu) <= gezeigt)
            self.assertNotIn(vid, gezeigt)
            # Vertragsdialog: Haken entfernen -> Kennzeichen weg
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == neu[0])
            vd = VertragDialog(ctx.repo, vertrag_data=v)
            self.assertTrue(vd.chk_klon.isChecked())
            vd.chk_klon.setChecked(False)
            vd._on_save()
            self.assertFalse(ctx.vertrag_kopie.kennzeichen()[neu[0]]["pruefen"])
            # Kontextmenü-Funktion für markierte Klone
            panel.refresh()
            self.assertEqual(panel.klon_geprueft([neu[1]]), 1)
            panel.refresh()
            self.assertEqual(panel.table.rowCount(), len([1 for k in ctx.vertrag_kopie.kennzeichen().values()
                                                          if k["pruefen"]]))
            panel.cb_dok.setCurrentIndex(0)
            vd = VertragDialog(ctx.repo, vertrag_data=next(x for x in ctx.repo.list_vertraege() if x["id"] == vid))
            self.assertFalse(vd.chk_klon.isVisibleTo(vd))             # Ursprung ist kein Klon

            # einzelne Kopie über die Aktion des Controllers – mit Übertragen eines Dokuments
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT code FROM pacht.dokument_art ORDER BY code LIMIT 1;")
                art = cur.fetchone()["code"]
                cur.execute("INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, "
                            "ablage, inhalt, groesse_bytes) VALUES (%s, %s, 'UIKOPIE Dok', 'ui.txt', 'text/plain', "
                            "'DB', 'x', 1) RETURNING id;", (vid, art))
                dok_id = cur.fetchone()["id"]

            def kopieren(d):
                self.assertEqual(list(d.chk_dokumente), [art])
                self.assertIn("UIKOPIE Dok", d.chk_dokumente[art].toolTip())
                self.assertFalse(d.chk_dokumente[art].isChecked())       # Vorgabe: nicht übertragen
                d.chk_dokumente[art].setChecked(True)
                self.assertIn("behält sie nicht", d.lbl_hinweis.text())
                return d.erstellen() and QDialog.Accepted

            with mock.patch.object(kd.VertragKopierenDialog, "exec_", kopieren):
                ids = self.ctrl.vertrag_kopieren(vid)
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT vertrag_id FROM pacht.dokument WHERE id = %s;", (dok_id,))
                self.assertEqual(cur.fetchone()["vertrag_id"], ids[0])     # übertragen, nicht kopiert
                cur.execute("SELECT COUNT(*) AS n FROM pacht.dokument WHERE vertrag_id = %s;", (vid,))
                self.assertEqual(cur.fetchone()["n"], 0)
            self.assertEqual(len(ids), 1)
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT vertragsnummer, paechter_id FROM pacht.vertrag WHERE id = %s;", (ids[0],))
                self.assertEqual(tuple(cur.fetchone().values()), ("UIKOPIE-3", parteien[0]))
            self.assertEqual(ctx.vertrag_kopie.kennzeichen()[ids[0]]["art"], vk.KOPIE)
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                if felder_vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vk.KEY_FELDER,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (felder_vorher, vk.KEY_FELDER))
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'UIKOPIE%%';")
                for pid in parteien:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (pid,))
            panel = self.ctrl.navigator.tabs.panel("vertraege")
            panel.cb_dok.setCurrentIndex(0)
            panel.id_filter_aufheben()

    def test_30g_vertrag_loeschen(self):
        """Vertrag löschen: Aktion, Prüfung je markiertem Vertrag (gesperrt mit Fläche bzw. Dokument), Grund Pflicht,
        nur löschbare werden gelöscht, Löschprotokoll; danach ist der gelöschte Vertrag nicht mehr gewählt."""
        from unittest import mock

        from qgis.PyQt.QtWidgets import QDialog, QMessageBox

        from qgis_plugin.kommunal_pacht.ui import vertrag_loeschen_dialog as ld

        ctx = self.ctrl.ctx
        self.assertIn(self.ctrl.actions.get("vertrag_loeschen"), self.ctrl.menue_aktionen())
        partei, ids = None, {}
        try:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell ORDER BY ogc_fid LIMIT 1;")
                gml = cur.fetchone()["gml_id"]
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UILOE-P', 'Uiloesch') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                for nr in ("UILOE-1", "UILOE-2", "UILOE-3"):
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
                    ids[nr] = cur.fetchone()["id"]
                cur.execute("SELECT code FROM pacht.dokument_art ORDER BY code LIMIT 1;")
                cur.execute("INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, "
                            "ablage, inhalt, groesse_bytes) VALUES (%s, %s, 'UI', 'ui.txt', 'text/plain', 'DB', 'x', 1);",
                            (ids["UILOE-3"], cur.fetchone()["code"]))
            ctx.repo.create_pacht_flaeche_from_alkis(ids["UILOE-2"], "UILOE Los", "ACKER", 400.0, [gml])

            dlg = ld.VertragLoeschenDialog(ctx, list(ids.values()))
            ok = dlg.buttons.button(dlg.buttons.Ok)
            self.assertEqual([dlg.tbl.item(r, 0).text() for r in range(dlg.tbl.rowCount())],
                             ["UILOE-1", "UILOE-2", "UILOE-3"])
            self.assertEqual(dlg.tbl.item(0, 3).text(), "löschbar")
            self.assertIn("Pachtlos", dlg.tbl.item(1, 3).text())
            self.assertIn("1 Dokument", dlg.tbl.item(2, 3).text())
            self.assertIn("1 von 3", dlg.lbl.text())
            self.assertFalse(ok.isEnabled())                       # ohne Grund
            dlg.ed_grund.setText("UI-Test")
            self.assertTrue(ok.isEnabled())
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                self.assertEqual(dlg.loeschen(), [])
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                self.assertEqual(dlg.loeschen(), ["UILOE-1"])
            self.assertEqual(dlg.result(), QDialog.Accepted)
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT vertragsnummer FROM pacht.vertrag WHERE vertragsnummer LIKE 'UILOE-%%' ORDER BY 1;")
                self.assertEqual([r["vertragsnummer"] for r in cur.fetchall()], ["UILOE-2", "UILOE-3"])
            # Löschprotokoll
            with mock.patch.object(ld.LoeschprotokollDialog, "exec_", return_value=0):
                prot = dlg.protokoll_zeigen()
            self.assertEqual(prot.tbl.item(0, 1).text(), "UILOE-1")
            self.assertEqual(prot.tbl.item(0, 3).text(), "UI-Test")
            # nur gesperrte: Knopf bleibt aus
            dlg = ld.VertragLoeschenDialog(ctx, [ids["UILOE-2"], ids["UILOE-3"]])
            dlg.ed_grund.setText("x")
            self.assertFalse(dlg.buttons.button(dlg.buttons.Ok).isEnabled())
            self.assertIn("Kein Vertrag", dlg.lbl.text())
            # über den Controller: markierter Vertrag, gewählter Vertrag wird danach zurückgesetzt
            # wie per Rechtsklick: Zeile in der Vertragsliste markieren
            panel = self.ctrl.navigator.tabs.panel("vertraege")
            panel.refresh()
            panel.table.select_and_show(panel.table.find_row(lambda d: d and d.get("id") == ids["UILOE-3"]))
            self.assertEqual(ctx.current_vertrag["id"], ids["UILOE-3"])
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.dokument WHERE vertrag_id = %s;", (ids["UILOE-3"],))

            def bestaetigen(d):
                d.ed_grund.setText("Controller")
                return QDialog.Accepted if d.loeschen(nachfragen=False) else QDialog.Rejected

            # über die Aktion (Menü/Kontextmenü): der gewählte Vertrag wird genommen, keine Rückfrage „auswählen“
            with mock.patch.object(ld.VertragLoeschenDialog, "exec_", bestaetigen), \
                    mock.patch.object(QMessageBox, "information") as hinweis:
                self.assertTrue(self.ctrl.actions.get("vertrag_loeschen").isEnabled())
                self.ctrl.actions.get("vertrag_loeschen").trigger()
                hinweis.assert_not_called()
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM pacht.vertrag WHERE id = %s;", (ids["UILOE-3"],))
                self.assertEqual(cur.fetchone()["n"], 0)
            self.assertNotEqual((ctx.current_vertrag or {}).get("id"), ids["UILOE-3"])  # Liste wählt neu
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag_loeschung WHERE vertragsnummer LIKE 'UILOE-%%';")
                cur.execute("DELETE FROM pacht.vertrag WHERE vertragsnummer LIKE 'UILOE-%%';")
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_31_pachtflaeche_angaben_und_zuordnung_issue_110(self):
        """Dialog „Pachtfläche bearbeiten“: Angaben ändern (Grund Pflicht), anderem Vertrag zuordnen, unverpachtet."""
        from unittest import mock

        from qgis.PyQt.QtWidgets import QDialog

        from pachtkern import pachtflaeche_status as ps
        from qgis_plugin.kommunal_pacht.ui import jahrespacht as jp
        from qgis_plugin.kommunal_pacht.ui import pachtflaeche_bearbeiten_dialog as pbd

        ctx = self.ctrl.ctx
        gml = self._freies_flurstueck(ctx)
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIVW-P', 'UI-Wechsel') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            ids = []
            for nr in ("UIVW-A", "UIVW-B"):
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES (%s, %s, '2024-01-01') RETURNING id;", (nr, partei))
                ids.append(cur.fetchone()["id"])
        va, vb = ids
        dlgs = []
        try:
            fid = ctx.repo.create_pacht_flaeche_from_alkis(va, "UIVW Los", "ACKER", 400.0, [gml])
            dlg = pbd.PachtflaecheBearbeitenDialog(self.iface, ctx.db, ctx.layer_manager, fid)
            dlgs.append(dlg)
            speichern = dlg.btns.button(dlg.btns.Save)
            self.assertFalse(speichern.isEnabled())
            self.assertEqual(dlg.ed_los.text(), "UIVW Los")
            self.assertEqual(dlg.cb_nutzung.currentData()["code"], "ACKER")
            gruen = next(i for i in range(dlg.cb_nutzung.count()) if dlg.cb_nutzung.itemData(i)["code"] == "GRUENLAND")
            with mock.patch.object(pbd.QMessageBox, "question") as frage:  # ohne Pachtzinsberechnung keine Preisfrage
                dlg.cb_nutzung.setCurrentIndex(gruen)
            self.assertFalse(frage.called)
            dlg.ed_auflagen.setText("kein Umbruch")
            self.assertTrue(speichern.isEnabled())
            with mock.patch.object(pbd.QMessageBox, "warning") as warnung:
                dlg._speichern()
            self.assertIn("Grund", warnung.call_args[0][2])
            dlg.ed_grund.setText("Umwandlung in Grünland")
            dlg._speichern()
            self.assertEqual(dlg.result(), QDialog.Accepted)
            self.assertIn("Nutzungsart, Auflagen geändert", dlg.meldung)
            self.assertEqual(ctx.repo.list_fortfuehrung_historie(va)[0]["ereignis_typ"], ps.ANGABEN)

            # Anderem Vertrag zuordnen: Korrektur; Jahrespacht-Abfrage abgebrochen = unverändert
            dlg = pbd.PachtflaecheBearbeitenDialog(self.iface, ctx.db, ctx.layer_manager, fid)
            dlgs.append(dlg)
            wechsel = pbd.VertragWechselnDialog(dlg.status_dienst, dlg.repo, dlg.angaben, False, "", dlg)
            dlgs.append(wechsel)
            with mock.patch.object(pbd.QMessageBox, "warning") as warnung:
                wechsel._zuordnen()
            self.assertIn("Vertrag", warnung.call_args[0][2])
            cb = wechsel.cb_vertrag  # Anzeigetext je nach Sortierung „Pächter – Nr.“ oder „Nr. – Pächter“
            wechsel.cb_vertrag.setEditText(next(cb.itemText(i) for i in range(cb.count()) if cb.itemData(i)["id"] == vb))
            self.assertEqual(wechsel.ziel()["id"], vb)
            wechsel.rb_korrektur.setChecked(True)
            self.assertFalse(wechsel.de_datum.isEnabled())
            wechsel.ed_grund.setText("falsch erfasst")
            with mock.patch.object(jp.QInputDialog, "getDouble", return_value=(0.0, False)) as betrag:
                wechsel._zuordnen()
            self.assertEqual(betrag.call_count, 2)  # beide Verträge (ohne Pachtzinsberechnung)
            self.assertEqual(wechsel.result(), QDialog.Accepted)
            self.assertIn("UIVW-A an Vertrag UIVW-B", wechsel.meldung)
            self.assertEqual(dlg.status_dienst.los_angaben(fid)["vertrag_id"], vb)

            # Als unverpachtet markieren: öffnet „Beenden“ für dieses Los
            dlg = pbd.PachtflaecheBearbeitenDialog(self.iface, ctx.db, ctx.layer_manager, fid)
            dlgs.append(dlg)
            beenden = mock.Mock()
            beenden.exec_.return_value = QDialog.Accepted
            with mock.patch.object(pbd, "PachtflaecheStatusDialog", return_value=beenden) as status_dlg:
                dlg._als_unverpachtet()
            self.assertEqual(status_dlg.call_args[0][1:3], ([fid], ps.BEENDEN))
            self.assertEqual(dlg.result(), QDialog.Accepted)
            self.assertIn("unverpachtet", dlg.meldung)
        finally:
            for d in dlgs:
                d.close()
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                for vid in ids:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_32_paechter_vertraege_mit_flurstuecken(self):
        """Tab Pächter: unter jedem Vertrag seine Flurstücke; Sortieren hält sie beim Vertrag; Doppelklick öffnet."""
        ctx = self.ctrl.ctx
        panel = self.ctrl.navigator.tabs.panel("paechter")
        self.ctrl.navigator.tabs.show_panel("paechter")
        panel.refresh()
        panel.cb_status.setCurrentIndex(0)
        je_pachter = {}
        for v in panel._vertraege:
            je_pachter.setdefault(v["paechter_id"], []).append(v)
        # Pächter mit mehreren Verträgen und Flurstücken
        fs = ctx.repo.flurstuecke_je_vertrag()
        pid = max(je_pachter, key=lambda p: (len(je_pachter[p]), sum(len(fs.get(v["id"], [])) for v in je_pachter[p])))
        panel.tbl.select_and_show(panel.tbl.find_row(lambda p: p and p["id"] == pid))
        baum = panel.tbl_v
        self.assertEqual(baum.topLevelItemCount(), len(je_pachter[pid]))
        for zeile in baum.vertrag_zeilen():
            v = zeile.data(0, Qt.UserRole)
            self.assertTrue(zeile.isExpanded())
            self.assertEqual([zeile.child(i).text(0) for i in range(zeile.childCount())],
                             [f"Flst. {f['nummer']}" for f in fs.get(v["id"], [])])
        # Sortieren nach Fläche absteigend: Flurstücke bleiben unter ihrem Vertrag
        baum.sortByColumn(2, Qt.DescendingOrder)
        flaechen = [float(z.data(0, Qt.UserRole)["gesamt_flaeche_ha"] or 0) for z in baum.vertrag_zeilen()]
        self.assertEqual(flaechen, sorted(flaechen, reverse=True))
        for zeile in baum.vertrag_zeilen():
            v = zeile.data(0, Qt.UserRole)
            self.assertEqual(zeile.childCount(), len(fs.get(v["id"], [])))
        # Kartenmodus: Pacht/Jahr ausgeblendet; Doppelklick auf ein Flurstück öffnet den Vertrag
        modus = panel.tbl.data_mode
        baum.set_data_mode(False)
        self.assertTrue(baum.isColumnHidden(3))
        baum.set_data_mode(True)
        self.assertFalse(baum.isColumnHidden(3))
        baum.set_data_mode(modus)
        zeile = next(z for z in baum.vertrag_zeilen() if z.childCount())
        geoeffnet = []
        ctx.show_vertrag_requested.connect(lambda vid, fid: geoeffnet.append((vid, fid)))
        panel._open_vertrag(zeile.child(0), 0)
        self.assertEqual(geoeffnet[-1], (int(zeile.data(0, Qt.UserRole)["id"]), None))
        baum.sortByColumn(0, Qt.AscendingOrder)

    def test_33_dokumente_sortierbar(self):
        """Tab Dokumente: Klick auf den Spaltenkopf sortiert; Größe nach Bytes (KB/MB gemischt), Datensatz bleibt."""
        from pachtkern import dokumente as dok

        ctx = self.ctrl.ctx
        sd = ctx.stammdaten
        ablage_vorher = sd.dokument_ablage()
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIDOKS-P', 'UI-Sortierung') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIDOKS-1', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        panel = self.ctrl.detail.tabs.panel("dokumente")
        try:
            sd.set_dokument_ablage(dok.ABLAGE_DB)
            groessen = {"Mittel": 300 * 1024, "Gross": int(1.2 * 1024 * 1024), "Klein": 50 * 1024}
            ctx.dokumente.replace_dokumente(vid, "LAGEPLAN", [
                {"titel": titel, "dateiname": f"{titel}.svg", "mime_type": "image/svg+xml", "inhalt": b"x" * n,
                 "blatt_nr": i, "blatt_anzahl": 3, "metadaten": {}}
                for i, (titel, n) in enumerate(groessen.items(), start=1)])
            ctx.set_vertrag(next(v for v in ctx.repo.list_vertraege() if v["id"] == vid))
            panel.refresh()
            tbl = panel.tbl
            self.assertTrue(tbl.isSortingEnabled())
            self.assertEqual(tbl.rowCount(), 3)
            spalte = [c.key for c in tbl.columns].index("groesse")
            for reihenfolge, erwartet in ((Qt.AscendingOrder, ["Klein", "Mittel", "Gross"]),
                                          (Qt.DescendingOrder, ["Gross", "Mittel", "Klein"])):
                tbl.sortItems(spalte, reihenfolge)
                self.assertEqual([tbl.item(r, 0).data(Qt.UserRole)["titel"] for r in range(3)], erwartet)
                self.assertEqual([tbl.item(r, 1).text() for r in range(3)], erwartet)  # Zeile bleibt zusammen
            self.assertIn("MB", tbl.item(0, spalte).text())
            # nach Titel; die Sortierung bleibt beim Neuladen erhalten
            tbl.sortItems(1, Qt.AscendingOrder)
            panel.refresh()
            self.assertEqual([tbl.item(r, 1).text() for r in range(3)], ["Gross", "Klein", "Mittel"])
        finally:
            panel.tbl.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
            ctx.set_vertrag(None)
            sd.set_dokument_ablage(*ablage_vorher)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_34_hilfefenster_issue_121(self):
        """Menü Handbuch / Was ist neu; eigenes Fenster, Links zu Abschnitten, Zurück/Vor, Bilder passen ins Fenster."""
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QTextCursor

        from qgis_plugin.kommunal_pacht.core import hilfe
        from qgis_plugin.kommunal_pacht.ui import hilfe_fenster as hf

        menue = self.ctrl.menue_aktionen()
        for aid in ("hilfe_handbuch", "hilfe_neu"):
            self.assertIn(self.ctrl.actions.get(aid), menue)
        self.assertIn(hilfe.plugin_version(), self.ctrl.actions.get("hilfe_neu").text())
        try:
            self.ctrl.actions.get("hilfe_handbuch").trigger()
            fenster = hf.hilfe_fenster()
            self.assertTrue(fenster.isVisible())
            self.assertTrue(fenster.isWindow())
            self.assertFalse(fenster.isModal())
            self.assertIn("Inhaltsverzeichnis", fenster.text.toPlainText())
            self.assertFalse(fenster.btn_zurueck.isEnabled())
            # Link aus dem Inhaltsverzeichnis -> nur dieser Abschnitt
            fenster._link(QUrl("#544-aufgaben"))
            self.assertTrue(fenster.text.toPlainText().startswith("5.4.4 Aufgaben"))
            self.assertNotIn("5.4.3 Einzeln erfasste", fenster.text.toPlainText())
            fenster.btn_zurueck.click()
            self.assertIn("Inhaltsverzeichnis", fenster.text.toPlainText())
            fenster.btn_vor.click()
            self.assertTrue(fenster.text.toPlainText().startswith("5.4.4 Aufgaben"))
            # Bilder höchstens so breit wie das Fenster
            fenster.resize(500, 600)
            fenster._link(QUrl("#91-stammdaten-pflegen-menü-pachtverwaltung--stammdaten-"))
            fenster._bilder_anpassen()
            breiten = []
            block = fenster.text.document().begin()
            while block.isValid():
                it = block.begin()
                while not it.atEnd():
                    fmt = it.fragment().charFormat()
                    if fmt.isImageFormat():
                        breiten.append(fmt.toImageFormat().width())
                    it += 1
                block = block.next()
            self.assertTrue(breiten)
            self.assertLessEqual(max(breiten), fenster.text.viewport().width())
            # Was ist neu: Changelog-Abschnitt der installierten Version
            self.ctrl.actions.get("hilfe_neu").trigger()
            self.assertTrue(fenster.text.toPlainText().startswith(hilfe.plugin_version()))
            # Links in andere Kapitel der Dokumentation sind nicht enthalten: Hinweis statt Fehler; unbekannte Hilfe-ID ebenso
            fenster._link(QUrl("07-betrieb.md"))
            self.assertIn("nicht enthalten", fenster.lbl_status.text())
            self.assertFalse(hf.zeige_hilfe(None, "gibt-es-nicht"))
            self.assertIn("nicht vorhanden", fenster.lbl_status.text())
            fenster.text.moveCursor(QTextCursor.End)
        finally:
            hf.schliesse_hilfe()

    def test_35_kontexthilfe_issue_121(self):
        """„Hilfe“-Knopf und F1 in Dialogen; „?“ in den Tab-Leisten zeigt die Hilfe zum aktiven Tab."""
        from qgis.PyQt.QtGui import QKeySequence
        from qgis.PyQt.QtWidgets import QDialogButtonBox, QShortcut

        from qgis_plugin.kommunal_pacht.ui import hilfe_fenster as hf
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog
        from qgis_plugin.kommunal_pacht.ui.vertrag_dialog import ParteiDialog
        from qgis_plugin.kommunal_pacht.ui.vertrag_picker import MultiVertragSelectionDialog

        ctx = self.ctrl.ctx

        def erste_zeile():
            return hf.hilfe_fenster().text.toPlainText().splitlines()[0]

        try:
            # Dialog mit Knopfleiste: Knopf „Hilfe“ in der Leiste, schließt den Dialog nicht
            dlg = StammdatenDialog(ctx.stammdaten)
            self.assertEqual(dlg.hilfe_knopf.text(), "Hilfe")
            leiste = dlg.findChildren(QDialogButtonBox)[-1]
            self.assertEqual(leiste.buttonRole(dlg.hilfe_knopf), QDialogButtonBox.HelpRole)
            dlg.show()
            dlg.hilfe_knopf.click()
            self.assertTrue(erste_zeile().startswith("5.9.1 Stammdaten pflegen"))
            self.assertTrue(dlg.isVisible())
            self.assertIsNone(hf.hilfe_fenster().parentWidget())  # Dialog ohne Elternfenster: Hilfe unabhängig
            dlg.close()
            hf.schliesse_hilfe()
            # F1 im Dialog (Dialog am Hauptfenster: Hilfefenster ebenfalls am Hauptfenster)
            dlg = ParteiDialog(ctx.repo, parent=self.iface.mw)
            f1 = [k for k in dlg.findChildren(QShortcut) if k.key() == QKeySequence(Qt.Key_F1)]
            self.assertEqual(len(f1), 1)
            self.assertEqual(f1[0].context(), Qt.WindowShortcut)
            f1[0].activated.emit()
            self.assertTrue(erste_zeile().startswith("5.4.1 Neuen Pächter anlegen"))
            self.assertIs(hf.hilfe_fenster().parentWidget(), self.iface.mw)
            dlg.close()
            # Dialog ohne Knopfleiste: Knopf unten angefügt
            dlg = MultiVertragSelectionDialog(None, [], self.iface.mw)
            self.assertIs(dlg.hilfe_knopf.window(), dlg)
            dlg.hilfe_knopf.click()
            self.assertTrue(erste_zeile().startswith("5.3.3 Werkzeugleiste"))
            dlg.close()
            # die Hilfe hält den Dialog nicht fest (sonst lebte er bis Programmende, vgl. Absturz beim Beenden)
            import gc
            import weakref

            from qgis.PyQt.QtWidgets import QDialog, QVBoxLayout

            frei = QDialog()
            QVBoxLayout(frei)
            hf.hilfe_einbauen(frei, "stammdaten")
            ref = weakref.ref(frei)
            del frei
            gc.collect()
            self.assertIsNone(ref())
            # „?“ in den Tab-Leisten: Hilfe zum aktiven Tab
            for tabs in (self.ctrl.navigator.tabs, self.ctrl.detail.tabs):
                self.assertIs(tabs.cornerWidget(Qt.TopRightCorner), tabs.btn_hilfe)
                for panel in tabs.panels:
                    tabs.setCurrentWidget(panel)
                    self.assertTrue(tabs.hilfe_zeigen(), panel.panel_id)
            self.ctrl.navigator.tabs.show_panel("flurstuecke")
            self.ctrl.navigator.tabs.btn_hilfe.click()
            self.assertEqual(erste_zeile(), "Tab „Flurstücke“")
            self.ctrl.navigator.tabs.show_panel("vertraege")
        finally:
            hf.schliesse_hilfe()

    def test_36_leere_zustaende_issue_121(self):
        """Leere Listen nennen den nächsten Schritt (Platzhaltertext im Inhalt der Tabelle)."""
        from qgis_plugin.kommunal_pacht.ui.framework.table_utils import ColumnDef, ConfigurableTable

        ctx = self.ctrl.ctx
        nav, det = self.ctrl.navigator.tabs, self.ctrl.detail.tabs
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UILEER-P', 'UI-Leer') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UILEER-1', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        vertraege = nav.panel("vertraege")
        paechter = nav.panel("paechter")
        try:
            # Vertrag ohne Pachtflächen, Dokumente, Historie, Erinnerungen
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            ctx.set_vertrag(v)
            for pid, erwartet in (("flaechen", "Fläche hinzufügen"), ("dokumente", "Dokument hinzufügen"),
                                  ("vertrag_aufgaben", "„Neu …“")):
                panel = det.panel(pid)
                panel.refresh()
                self.assertEqual(panel.tbl.rowCount(), 0, pid)
                self.assertIn(erwartet, panel.tbl.leer_text(), pid)
            vorgang = det.panel("vorgang")  # ohne erfasste Aktion noch kein Vorgang
            vorgang.refresh()
            self.assertEqual(vorgang.akte.tbl.rowCount(), 0)
            self.assertIn("noch kein Vorgang", vorgang.akte.lbl_kopf.text())
            ctx.set_vertrag(None)
            det.panel("flaechen").refresh()
            self.assertEqual(det.panel("flaechen").tbl.leer_text(), "Kein Vertrag ausgewählt.")

            # Verträge: Suche ohne Treffer
            vertraege.ed_search.setText("xyz-gibt-es-nicht-4711")
            vertraege.refresh()
            self.assertEqual(vertraege.table.rowCount(), 0)
            self.assertEqual(vertraege.table.leer_text(), "Kein Vertrag passt zu Suche und Filter.")

            # Pächter: Suche ohne Treffer – unten der Hinweis, oben einen Pächter zu wählen, fällt weg
            paechter.refresh()
            paechter.ed_search.setText("xyz-gibt-es-nicht-4711")
            self.assertEqual(paechter.tbl.rowCount(), 0)
            self.assertEqual(paechter.tbl.leer_text(), "Kein Pächter passt zur Suche.")
            self.assertEqual(paechter.tbl_v.leer_text(), "")
            # Pächter ohne Verträge mit dem gewählten Status
            paechter.ed_search.setText("UI-Leer")
            self.assertEqual(paechter.tbl.rowCount(), 1)
            idx = paechter.cb_status.findData("beendet")
            if idx >= 0:
                paechter.cb_status.setCurrentIndex(idx)
                self.assertEqual(paechter.tbl_v.topLevelItemCount(), 0)
                self.assertEqual(paechter.tbl_v.leer_text(), "Keine Verträge mit diesem Status.")
                paechter.cb_status.setCurrentIndex(0)

            # der Text wird tatsächlich in die leere Tabelle gezeichnet
            tbl = ConfigurableTable("test_leer", [ColumnDef("a", "Spalte A", core=True)])
            tbl.resize(400, 200)
            ohne = tbl.grab().toImage()
            tbl.set_leer_text("Noch nichts da – „Neu“ legt etwas an.")
            self.assertNotEqual(tbl.grab().toImage(), ohne)
            tbl.set_rows([["x"]])
            tbl.set_leer_text("anderer Text")  # mit Zeilen kein Platzhalter
            mit_zeile = tbl.grab().toImage()
            tbl.set_leer_text("")
            self.assertEqual(tbl.grab().toImage(), mit_zeile)
        finally:
            vertraege.ed_search.clear()
            paechter.ed_search.clear()
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
            vertraege.refresh()
            paechter.refresh()

    def test_37_was_ist_neu_hinweis_issue_121(self):
        """Nach einem Update einmal je Version ein Hinweis in der Meldungsleiste; „Was ist neu …“ öffnet die Hilfe."""
        import gc

        from qgis.PyQt.QtCore import QSettings
        from qgis.PyQt.QtTest import QTest
        from qgis.PyQt.QtWidgets import QApplication, QPushButton
        from qgis.gui import QgsMessageBar

        from qgis_plugin.kommunal_pacht.core.hilfe import plugin_version
        from qgis_plugin.kommunal_pacht.ui import hilfe_fenster as hf

        einst = QSettings()
        vorher = einst.value(hf.S_VERSION_GESEHEN)
        bar = QgsMessageBar()
        version = plugin_version()
        try:
            # Update von einer älteren Version: Hinweis mit beiden Knöpfen
            einst.setValue(hf.S_VERSION_GESEHEN, "0.0.1")
            item = hf.neuigkeiten_hinweis(bar, self.iface.mw)
            self.assertIsNotNone(item)
            self.assertIn(f"aktualisiert auf Version {version}", item.text())
            self.assertEqual(einst.value(hf.S_VERSION_GESEHEN), version)
            knoepfe = {k.text(): k for k in item.widget().findChildren(QPushButton)}
            self.assertEqual(set(knoepfe), {"Was ist neu …", "Handbuch …"})
            self.assertIs(bar.currentItem(), item)
            knoepfe["Was ist neu …"].click()
            self.assertTrue(hf.hilfe_fenster().text.toPlainText().startswith(version))
            self.assertIs(bar.currentItem(), item)  # erst nach dem Klick entfernen – der Knopf gehört zur Meldung
            QApplication.processEvents()
            self.assertIsNone(bar.currentItem())  # Meldung nach dem Klick geschlossen
            del item, knoepfe
            # derselbe Start noch einmal: kein Hinweis mehr
            self.assertIsNone(hf.neuigkeiten_hinweis(bar, self.iface.mw))
            # Erstinstallation: ebenfalls ein Hinweis
            einst.remove(hf.S_VERSION_GESEHEN)
            item = hf.neuigkeiten_hinweis(bar, self.iface.mw)
            self.assertIn(f"Version {version} ist bereit", item.text())
            # Version ohne Abschnitt im Changelog: nur „Handbuch …“
            item = hf.neuigkeiten_hinweis(bar, self.iface.mw, version="99.0.0")
            self.assertEqual([k.text() for k in item.widget().findChildren(QPushButton)], ["Handbuch …"])
            # Meldungsleiste ohne pushItem (z. B. Testattrappe): still nichts
            self.assertIsNone(hf.neuigkeiten_hinweis(self.iface.messageBar(), None, version="99.0.1"))
            # wie beim QGIS-Start: Ergebnis verworfen, Speicher aufgeräumt – der Klick darf nicht ins Leere laufen
            hf.schliesse_hilfe()
            QApplication.processEvents()
            self.assertIsNone(bar.currentItem())
            einst.setValue(hf.S_VERSION_GESEHEN, "0.0.1")
            hf.neuigkeiten_hinweis(bar, self.iface.mw)
            gc.collect()
            QApplication.processEvents()
            gc.collect()
            for text in ("Was ist neu …", "Handbuch …"):
                knopf = next(k for k in bar.currentItem().widget().findChildren(QPushButton) if k.text() == text)
                QTest.mouseClick(knopf, Qt.LeftButton)
                self.assertTrue(hf.hilfe_fenster().isVisible())
                del knopf
                QApplication.processEvents()
                self.assertIsNone(bar.currentItem())
                hf.schliesse_hilfe()
                einst.setValue(hf.S_VERSION_GESEHEN, "0.0.1")
                hf.neuigkeiten_hinweis(bar, self.iface.mw)
                gc.collect()
            # Entladen des Plugins nimmt den Hinweis mit
            hf.schliesse_hilfe()
            QApplication.processEvents()
            self.assertIsNone(bar.currentItem())
        finally:
            hf.schliesse_hilfe()
            if vorher is None:
                einst.remove(hf.S_VERSION_GESEHEN)
            else:
                einst.setValue(hf.S_VERSION_GESEHEN, vorher)

    def test_38_hilfe_aus_modalem_dialog_issue_121(self):
        """Hilfe aus einem modalen Dialog bleibt bedienbar (hängt am Dialog) und bleibt nach dessen Ende offen."""
        from qgis.PyQt.QtCore import QTimer
        from qgis.PyQt.QtWidgets import QApplication

        from qgis_plugin.kommunal_pacht.ui import hilfe_fenster as hf
        from qgis_plugin.kommunal_pacht.ui.vertrag_dialog import ParteiDialog

        ctx = self.ctrl.ctx
        befund = {}
        try:
            hf.zeige_handbuch(self.iface.mw)  # Hilfe schon offen, am Hauptfenster
            self.assertIs(hf.hilfe_fenster().parentWidget(), self.iface.mw)
            dlg = ParteiDialog(ctx.repo, parent=self.iface.mw)

            def im_dialog():
                befund["modal"] = QApplication.activeModalWidget()
                dlg.hilfe_knopf.click()
                f = hf.hilfe_fenster()
                # ein modaler Dialog sperrt alle Fenster außer seinen eigenen – die Hilfe muss an ihm hängen
                befund["eltern"] = f.parentWidget()
                befund["sichtbar"] = f.isVisible()
                befund["fenster"] = bool(f.windowFlags() & Qt.Window)
                befund["text"] = f.text.toPlainText().splitlines()[0]
                dlg.reject()

            QTimer.singleShot(0, im_dialog)
            dlg.exec_()
            self.assertIs(befund["modal"], dlg)
            self.assertIs(befund["eltern"], dlg)
            self.assertTrue(befund["sichtbar"] and befund["fenster"])
            self.assertTrue(befund["text"].startswith("5.4.1 Neuen Pächter anlegen"))
            # Dialog zu: Hilfe wieder am Hauptfenster, weiter offen, überlebt das Löschen des Dialogs
            f = hf.hilfe_fenster()
            self.assertIs(f.parentWidget(), self.iface.mw)
            self.assertTrue(f.isVisible())
            dlg.deleteLater()
            QApplication.sendPostedEvents(None, 0)
            QApplication.processEvents()
            self.assertIs(hf.hilfe_fenster(), f)
            self.assertTrue(f.isVisible())
        finally:
            hf.schliesse_hilfe()

    def test_39c_richtext_maskiert_und_nur_eingebettete_bilder_issue_449(self):
        """Datenwerte erscheinen in Rich-Text als Text; Vertragstext-Dokumente und der Texteditor laden Bilder nur
        eingebettet (data-URI), keine lokalen Dateien oder Netzpfade."""
        import base64
        import tempfile
        from pathlib import Path

        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QTextDocument
        from qgis.PyQt.QtWidgets import QLabel

        from qgis_plugin.kommunal_pacht.core import vertragstext_satz as vs
        from qgis_plugin.kommunal_pacht.core.richtext import ressource_erlaubt, sicheres_dokument
        from qgis_plugin.kommunal_pacht.ui.panels.flurstuecke_panel import FlurstueckePanel
        from qgis_plugin.kommunal_pacht.ui.texteditor import TextEditor

        b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
        datei = Path(tempfile.mkdtemp(prefix="pacht_449_")) / "bild.png"
        datei.write_bytes(base64.b64decode(b64))
        lokal = QUrl.fromLocalFile(str(datei))
        eingebettet = QUrl(f"data:image/png;base64,{b64}")
        bild = QTextDocument.ImageResource

        self.assertTrue(ressource_erlaubt(eingebettet))
        for url in (lokal, QUrl("\\\\server\\x.png"), QUrl("//server/x.png"), QUrl("https://example.org/x.png"),
                    QUrl("bild.png")):
            self.assertFalse(ressource_erlaubt(url), url.toString())

        # Gegenprobe: ein gewöhnliches QTextDocument lädt die lokale Datei
        self.assertIsNotNone(QTextDocument().loadResource(bild, lokal))
        for doc in (sicheres_dokument(), vs._dokument(f'<img src="{lokal.toString()}">', {}, 400.0),
                    TextEditor().edit.document()):
            self.assertIsNone(doc.loadResource(bild, lokal))
            self.assertIsNotNone(doc.loadResource(bild, eingebettet))
        doc = vs._dokument(f'<p>x</p><img src="{lokal.toString()}">', {}, 400.0)
        self.assertIsNone(doc.resource(bild, lokal))

        # Datenwert mit HTML erscheint als Text, nicht als Bild oder Formatierung
        boese = '<img src="\\\\server\\x.png"><b>Fremd</b>'
        lbl = QLabel(FlurstueckePanel._flurstueck_info({"flurstuecksnummer_kurz": "1/2", "eigentuemer_alkis": boese}))
        self.assertIn("&lt;img", lbl.text())
        self.assertNotIn("<img", lbl.text())
        self.assertIn(boese, _klartext(lbl.text()))

    def test_39b_logo_endung_aus_datenbank_issue_447(self):
        """Die Endung des Logos kommt aus pacht.einstellung und wird Teil eines Dateinamens: nur zulässige Endungen."""
        import base64
        import json
        from pathlib import Path

        from qgis_plugin.kommunal_pacht.core import lageplan as lp

        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")

        class Stammdaten:
            def __init__(self, endung):
                self.wert = json.dumps({"name": "x", "endung": endung, "daten": base64.b64encode(png).decode()})

            def get_einstellung(self, _schluessel, _vorgabe=""):
                return self.wert

        for boese in ("x\\..\\..\\Startup\\a.bat", "../../a.bat", "png/../../a", "exe", "", None, 7, ["png"]):
            self.assertIsNone(lp.logo_endung(boese), boese)
            self.assertIsNone(lp.lese_logo(Stammdaten(boese)), boese)
        self.assertEqual(lp.logo_endung(" PNG "), "png")
        self.assertEqual(lp.logo_endung("JPEG"), "jpg")
        self.assertEqual(lp.lese_logo(Stammdaten("PNG"))["endung"], "png")

        # Auch ein Logo-Wert an lese_logo vorbei führt zu keinem Dateipfad außerhalb des temporären Verzeichnisses
        gen = lp.LageplanGenerator.__new__(lp.LageplanGenerator)
        gen._logo_tmp = None
        gen.setze_logo({"name": "x", "endung": "../../a.bat", "daten": png})
        self.assertEqual((gen.logo_pfad, gen._logo_tmp), ("", None))
        gen.setze_logo({"name": "x", "endung": "png", "daten": png})
        try:
            self.assertEqual(Path(gen.logo_pfad).name, "logo.png")
            self.assertEqual(Path(gen.logo_pfad).read_bytes(), png)
        finally:
            gen.setze_logo(None)

    def test_39_lageplan_logo_issue_132(self):
        """Logo in den Stammdaten hinterlegen; im Lageplan eingepasst (Hoch-/Querformat, Seitenverhältnis bleibt)."""
        from datetime import date
        from pathlib import Path
        import tempfile
        from unittest import mock

        from qgis.PyQt.QtCore import QSize
        from qgis.PyQt.QtGui import QColor, QImage
        from qgis.core import QgsLayoutExporter, QgsLayoutItemPicture, QgsLayoutItemShape, QgsProject

        from qgis_plugin.kommunal_pacht.core import lageplan as lp
        from qgis_plugin.kommunal_pacht.ui import stammdaten_dialog as sd_mod
        from qgis_plugin.kommunal_pacht.ui.lageplan_dialog import LageplanDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        ok, msg = lm.load_all_layers()
        self.assertTrue(ok, msg)
        logo_vorher = ctx.stammdaten.get_einstellung(lp.KEY_LOGO, "")

        def png(pfad, b, h):
            bild = QImage(b, h, QImage.Format_RGB32)
            bild.fill(QColor(0, 0, 255))
            self.assertTrue(bild.save(str(pfad)))
            return pfad

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            hoch = png(tmp / "wappen.png", 100, 300)
            quer = png(tmp / "schriftzug.png", 1000, 100)
            svg = tmp / "logo.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20">'
                           '<rect width="40" height="20" fill="#0000ff"/></svg>', encoding="utf-8")
            (tmp / "logo.gif").write_bytes(b"GIF89a")
            (tmp / "kaputt.png").write_bytes(b"kein Bild")
            (tmp / "riesig.png").write_bytes(b"0" * (lp.LOGO_MAX_BYTES + 1))

            # Prüfen beim Einlesen
            self.assertEqual(lp.logo_ausrichtung(*[lp.logo_aus_datei(hoch)[k] for k in ("breite", "hoehe")]),
                             "Hochformat")
            self.assertEqual(lp.logo_ausrichtung(1000, 100), "Querformat")
            self.assertEqual((lp.logo_aus_datei(svg)["breite"], lp.logo_aus_datei(svg)["hoehe"]), (40.0, 20.0))
            for name, teil in (("logo.gif", "PNG-, JPG- und SVG"), ("kaputt.png", "nicht als Bild"),
                               ("riesig.png", "höchstens 1 MB")):
                with self.assertRaises(ValueError) as fehler:
                    lp.logo_aus_datei(tmp / name)
                self.assertIn(teil, str(fehler.exception))

            try:
                # Stammdaten-Seite „Lageplan“: wählen, Vorschau, speichern, entfernen
                dlg = sd_mod.StammdatenDialog(ctx.stammdaten)
                seite = dlg.seite("Lageplan")
                with mock.patch.object(sd_mod.QFileDialog, "getOpenFileName", return_value=(str(hoch), "")):
                    self.assertTrue(seite.logo_waehlen())
                self.assertIn("wappen.png · Hochformat (100 × 300)", seite.lbl_logo_info.text())
                self.assertTrue(seite.btn_logo_weg.isEnabled())
                vorschau = seite.lbl_logo.pixmap().toImage()
                self.assertEqual((vorschau.width(), vorschau.height()), seite.VORSCHAU_PX)
                self.assertEqual(vorschau.pixelColor(vorschau.width() // 2, vorschau.height() // 2), QColor(0, 0, 255))
                self.assertEqual(vorschau.pixelColor(10, vorschau.height() // 2), QColor(255, 255, 255))
                with mock.patch.object(sd_mod.QFileDialog, "getOpenFileName", return_value=(str(tmp / "logo.gif"), "")), \
                        mock.patch.object(sd_mod.QMessageBox, "warning") as warnung:
                    self.assertFalse(seite.logo_waehlen())
                    warnung.assert_called_once()
                self.assertEqual(seite.logo()["name"], "wappen.png")  # ungültige Wahl ändert nichts
                dlg._accept()
                gespeichert = lp.lese_logo(ctx.stammdaten)
                self.assertEqual((gespeichert["name"], gespeichert["daten"]), ("wappen.png", hoch.read_bytes()))
                dlg = sd_mod.StammdatenDialog(ctx.stammdaten)
                seite = dlg.seite("Lageplan")
                self.assertEqual(seite.logo()["name"], "wappen.png")
                seite.btn_logo_weg.click()
                self.assertEqual(seite.lbl_logo.text(), "kein Logo")
                dlg._accept()
                self.assertIsNone(lp.lese_logo(ctx.stammdaten))

                # Lageplan-Dialog übernimmt das Logo aus den Stammdaten
                lp.speichere_logo(ctx.stammdaten, lp.logo_aus_datei(quer))
                v = next(v for v in ctx.repo.list_vertraege()
                         if any(f["anzahl_flurstuecke"] for f in ctx.repo.list_flaechen_for_vertrag(v["id"])))
                ldlg = LageplanDialog(ctx, v, QgsProject.instance())
                self.assertEqual(ldlg.lbl_logo.text(), "schriftzug.png")
                self.assertTrue(ldlg.generator.logo_pfad.endswith(".png"))
                ldlg.close()

                # Layout: Logozeile über dem Schriftfeld, Logo eingepasst
                gen = lp.LageplanGenerator(ctx.db, ctx.dokumente, QgsProject.instance())
                flst, blaetter = gen.plane(v["id"])
                gen.layers = gen.druck_layer(flst, v["id"])
                blatt = blaetter[0]
                blatt_flst = [flst[i] for i in blatt.indizes]

                def logo_im_druck(logo):
                    gen.setze_logo(logo)
                    layout = gen.build_layout(v, blatt, blatt_flst, "", date(2026, 1, 1), 1, 1)
                    bilder = [i for i in layout.items() if isinstance(i, QgsLayoutItemPicture) and i.id() == "logo"]
                    hoehen = sorted(round(i.sizeWithUnits().height(), 1) for i in layout.items()
                                    if isinstance(i, QgsLayoutItemShape)
                                    and round(i.sizeWithUnits().width(), 1) == lp.SCHRIFTFELD_B_MM)
                    if not bilder:
                        return None, hoehen
                    rahmen = bilder[0]
                    dpi = 254  # 10 px je mm
                    bild = QgsLayoutExporter(layout).renderPageToImage(0, QSize(), dpi)
                    pos, groesse = rahmen.positionWithUnits(), rahmen.sizeWithUnits()
                    blau = [(x, y) for x in range(int(pos.x() * 10), int((pos.x() + groesse.width()) * 10))
                            for y in range(int(pos.y() * 10), int((pos.y() + groesse.height()) * 10))
                            if bild.pixelColor(x, y).blue() > 200 and bild.pixelColor(x, y).red() < 60]
                    self.assertTrue(blau)
                    b = (max(x for x, _ in blau) - min(x for x, _ in blau) + 1) / 10
                    h = (max(y for _, y in blau) - min(y for _, y in blau) + 1) / 10
                    return ((round(groesse.width(), 1), round(groesse.height(), 1)), b, h), hoehen

                ohne, hoehen = logo_im_druck(None)
                self.assertIsNone(ohne)
                self.assertEqual(hoehen, [lp.SCHRIFTFELD_H_MM])
                (rahmen, b, h), hoehen = logo_im_druck(lp.logo_aus_datei(hoch))
                feld = lp.LOGO_ZEILE_MM - 2 * lp.LOGO_LUFT_MM
                self.assertEqual(rahmen, (lp.SCHRIFTFELD_B_MM - 6, feld))
                self.assertEqual(hoehen, [lp.LOGO_ZEILE_MM, lp.SCHRIFTFELD_H_MM + lp.LOGO_ZEILE_MM])
                self.assertAlmostEqual(h, feld, delta=0.4)          # Hochformat: Höhe voll genutzt
                self.assertAlmostEqual(b / h, 1 / 3, delta=0.03)    # Seitenverhältnis bleibt
                (rahmen, b, h), _ = logo_im_druck(lp.logo_aus_datei(quer))
                self.assertAlmostEqual(b, lp.SCHRIFTFELD_B_MM - 6, delta=0.4)  # breites Querformat: Breite voll
                self.assertAlmostEqual(b / h, 10, delta=0.6)
                (rahmen, b, h), _ = logo_im_druck(lp.logo_aus_datei(svg))
                self.assertAlmostEqual(h, feld, delta=0.4)
                self.assertAlmostEqual(b / h, 2, delta=0.1)
                # SVG-Export enthält das Logo
                gen.setze_logo(lp.logo_aus_datei(hoch))
                self.assertIn(b"<image", gen.render_svg(v, blatt, blatt_flst, "", date(2026, 1, 1), 1, 1))
            finally:
                ctx.stammdaten.set_einstellung(lp.KEY_LOGO, logo_vorher)

    def test_40_flurstueck_aufteilen_issue_135(self):
        """Assistent „Flurstück aufteilen“: Übersicht mit Doppelverpachtung, Linien zeichnen (Teile live), Zuordnung
        an vorhandene Lose (ein Los = ein Teil), Speichern; Abbruch räumt die Karte auf."""
        from unittest import mock

        from qgis.core import QgsGeometry, QgsPointXY
        from qgis.gui import QgsMapToolPan

        from pachtkern import gliederung as gl
        from qgis_plugin.kommunal_pacht.core import teilflaeche_geometrie as tg
        from qgis_plugin.kommunal_pacht.ui import flurstueck_aufteilen_dialog as fad
        from qgis_plugin.kommunal_pacht.ui.flurstueck_aufteilen_dialog import SPALTE_ZIEL, FlurstueckAufteilenDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        ok, msg = lm.load_all_layers()
        self.assertTrue(ok, msg)
        canvas = self.iface.canvas
        pan = QgsMapToolPan(canvas)
        canvas.setMapTool(pan)
        gml = self._freies_flurstueck(ctx)
        fs = QgsGeometry.fromWkt(ctx.repo.flurstueck_umrisse_wkt([gml])[0])
        bb, mitte = fs.boundingBox(), fs.pointOnSurface().asPoint()
        vids, parteien, dlg = [], [], None
        try:
            with ctx.db.get_cursor(commit=True) as cur:
                for name in "AB":
                    cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES (%s, %s) RETURNING id;",
                                (f"UIAUF-{name}", f"Aufteilen {name}"))
                    parteien.append(cur.fetchone()["id"])
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01') RETURNING id;", (f"UIAUF-{name}", parteien[-1]))
                    vids.append(cur.fetchone()["id"])
            a, b = vids
            lose = {v: ctx.repo.create_pacht_flaeche_from_alkis(v, f"Ganz {n}", "ACKER", 300.0, [gml])
                    for v, n in zip(vids, "AB")}

            # Geometrie: Linien einrasten (T-Stück, Schließen) und Teile bilden
            links, rechts = QgsPointXY(bb.xMinimum() - 5, mitte.y()), QgsPointXY(bb.xMaximum() + 5, mitte.y())
            quer = [links, rechts]
            teile = tg.teile_aus_linien(fs, [quer])
            self.assertGreaterEqual(len(teile), 2)
            self.assertAlmostEqual(sum(t.area() for t in teile), fs.area(), delta=0.5)
            # Linie von oben bis knapp (0,3 m) vor die Querlinie: Ende rastet ein, teilt das obere Teil
            oben = [QgsPointXY(mitte.x(), bb.yMaximum() + 5), QgsPointXY(mitte.x(), mitte.y() + 0.3)]
            self.assertEqual(len(tg.teile_aus_linien(fs, [quer, oben])), len(teile) + 1)
            self.assertEqual(len(tg.teile_aus_linien(fs, [quer, [oben[0], QgsPointXY(mitte.x(), mitte.y() + 3)]])),
                             len(teile))  # innen endend: teilt nichts
            geschlossen = [QgsPointXY(mitte.x() - 2, mitte.y() + 2), QgsPointXY(mitte.x() + 2, mitte.y() + 2),
                           QgsPointXY(mitte.x() + 2, mitte.y() + 6), QgsPointXY(mitte.x() - 2, mitte.y() + 6),
                           QgsPointXY(mitte.x() - 2, mitte.y() + 2.2)]
            self.assertEqual(len(tg.teile_aus_linien(fs, [geschlossen])), 2)  # Ausschnitt, Ende rastet am Anfang ein

            # Dialog: Übersicht
            dlg = FlurstueckAufteilenDialog(ctx, gml, vertrag_vorgabe=None)
            self.assertEqual(dlg.tbl_lose.rowCount(), 2)
            self.assertIn("Doppelt verpachtet", dlg.lbl_kopf.text())
            self.assertEqual(len(dlg.teile), 1)  # ungeteilt: das ganze Flurstück, ohne Vorgabe (zwei Lose)
            self.assertIsNone(dlg.tbl_teile.cellWidget(0, SPALTE_ZIEL).currentData())
            self.assertFalse(dlg.chk_kanten.isEnabled())
            # Abbruch beim Zeichnen: Dialog wieder sichtbar, Zeichenansicht aus
            dlg.show()
            dlg.start_zeichnen()
            self.assertTrue(lm.zeichenansicht_aktiv)
            self.assertFalse(dlg.isVisible())
            dlg.sitzung.werkzeug.abbrechen()
            self.assertFalse(lm.zeichenansicht_aktiv)
            self.assertTrue(dlg.isVisible())
            self.assertIs(canvas.mapTool(), pan)
            # Zeichnen: eine Linie, Übernehmen ohne begonnene Linie
            dlg.start_zeichnen()
            w = dlg.sitzung.werkzeug
            w.punkt_setzen(links)
            self.assertFalse(w.uebernehmen())  # Linie mit einem Punkt: Hinweis
            self.assertIn("zwei Punkte", dlg.sitzung.letzter_status)
            w.punkt_setzen(rechts)
            self.assertTrue(w.linie_beenden())
            self.assertGreaterEqual(len(w.teile), 2)
            w.punkt_setzen(oben[0])
            w.letzten_punkt_zuruecknehmen()  # begonnene Linie verworfen
            self.assertEqual((len(w.linien), len(w.aktuell)), (1, 0))
            self.assertTrue(w.uebernehmen())
            self.assertTrue(dlg.isVisible())
            self.assertEqual(len(dlg.linien), 1)
            n = len(dlg.teile)
            self.assertGreaterEqual(n, 2)
            self.assertEqual(dlg.tbl_teile.rowCount(), n)
            self.assertIn(f"Ganz A (UIAUF-A) 100 %", dlg.tbl_teile.item(0, fad.SPALTE_BISHER).text())
            # ein Los = ein Teil: dasselbe Los in zwei Zeilen setzt die erste zurück
            dlg.teil_zuordnen(0, gl.LOS, lose[a])
            dlg.teil_zuordnen(1, gl.LOS, lose[a])
            self.assertIsNone(dlg.tbl_teile.cellWidget(0, SPALTE_ZIEL).currentData())
            self.assertIn("Zuordnung wählen", dlg.lbl_zusammenfassung.text())
            dlg.teil_zuordnen(0, gl.LOS, lose[b])
            for zeile in range(2, n):
                dlg.teil_zuordnen(zeile, gl.NICHT_VERPACHTET, bezeichnung="Rest")
            self.assertIn("UIAUF-A", dlg.lbl_zusammenfassung.text())
            self.assertNotIn("leer", dlg.lbl_zusammenfassung.text())
            with mock.patch.object(fad.QMessageBox, "question", return_value=fad.QMessageBox.Yes), \
                    mock.patch.object(fad, "jahrespacht_abfragen", return_value={}) as jp:
                dlg._on_save()
            self.assertTrue(dlg.geaendert)
            self.assertEqual(sorted(dlg.ergebnis["geaendert"]), sorted(lose.values()))
            self.assertEqual({v["vertrag_id"] for v in jp.call_args[0][1]}, {a, b})
            with ctx.db.get_cursor() as cur:
                cur.execute("SELECT vertrag_id, COUNT(*) AS n, SUM(flaeche_gis_m2) AS m2 FROM pacht.pacht_flaeche "
                            "WHERE vertrag_id = ANY(%s) AND aktiv GROUP BY vertrag_id;", (vids,))
                rows = {r["vertrag_id"]: r for r in cur.fetchall()}
                self.assertEqual({r["n"] for r in rows.values()}, {1})
                self.assertAlmostEqual(float(rows[a]["m2"]), dlg.teile[1]["flaeche_m2"], delta=0.6)
                self.assertAlmostEqual(float(rows[b]["m2"]), dlg.teile[0]["flaeche_m2"], delta=0.6)
                cur.execute("SELECT COUNT(*) AS n FROM pacht.v_doppelverpachtung_warnung "
                            "WHERE flaeche_a_id = ANY(%s) OR flaeche_b_id = ANY(%s);", (list(lose.values()),) * 2)
                self.assertEqual(cur.fetchone()["n"], 0)
            self.assertEqual(ctx.gliederung.pruefen(gml)["anzahl"], n)
            # Menü und Tab Flurstücke bieten den Assistenten an
            akt = self.ctrl.actions.get("flurstueck_aufteilen")
            self.assertIn(akt, self.ctrl.menue_aktionen())
        finally:
            if dlg:
                dlg.close()
            canvas.setMapTool(pan)
            lm.zeichenansicht_beenden()
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                if vids:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = ANY(%s);", (vids,))
                if parteien:
                    cur.execute("DELETE FROM pacht.partei WHERE id = ANY(%s);", (parteien,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
            lm.refresh_all_layers()

    def test_40b_flurstuecke_gemeinsam_aufteilen(self):
        """Mehrere aneinandergrenzende Flurstücke gemeinsam aufteilen: Einstieg über die Kartenauswahl, Kopfzeile,
        Option „Flurstücksgrenzen teilen mit“, Linie über die Grenze, ein Los über beide Flurstücke."""
        from unittest import mock

        from qgis.core import QgsPointXY

        from pachtkern import gliederung as gl
        from qgis_plugin.kommunal_pacht.ui import controller as ctl
        from qgis_plugin.kommunal_pacht.ui import flurstueck_aufteilen_dialog as fad

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        vertrag = partei = None
        gmls = []
        with ctx.db.get_cursor(commit=True) as cur:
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
                ORDER BY a.gml_id LIMIT 1 OFFSET 1;""")
            paar = cur.fetchone()
            gmls = [paar["a"], paar["b"]]
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIGEB-P', 'UI-Gebiet') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIGEB-1', %s, '2024-01-01') RETURNING id;", (partei,))
            vertrag = cur.fetchone()["id"]
        try:
            # Einstieg: zwei in der Karte ausgewählte Flurstücke -> Liste; der Assistent bekommt beide
            self.ctrl.navigator.tabs.show_panel("vertraege")
            with mock.patch.object(self.ctrl, "gliederung_flurstuecke", return_value=list(gmls)):
                self.assertEqual(self.ctrl.aufteilen_flurstueck(), gmls)
                geoeffnet = []
                with mock.patch.object(ctl.FlurstueckAufteilenDialog, "exec_", lambda d: geoeffnet.append(d.gml_ids)):
                    self.ctrl.open_flurstueck_aufteilen()
                self.assertEqual(geoeffnet, [gmls])
            with mock.patch.object(self.ctrl, "gliederung_flurstuecke", return_value=[gmls[0]]):
                self.assertEqual(self.ctrl.aufteilen_flurstueck(), gmls[0])

            dlg = fad.FlurstueckAufteilenDialog(ctx, gmls)
            self.assertTrue(dlg.gebiet)
            self.assertIn("2 aneinandergrenzende Flurstücke", dlg.lbl_kopf.text())
            self.assertTrue(dlg.windowTitle().startswith("Flurstücke "))
            self.assertFalse(dlg.chk_grenzen.isHidden())
            self.assertEqual(len(dlg.teile), 1)  # ganzes Gebiet
            dlg.chk_grenzen.setChecked(True)
            self.assertEqual(len(dlg.teile), 2)  # je Flurstück
            dlg.chk_grenzen.setChecked(False)
            # eine Linie quer über beide Flurstücke
            dlg._on_linien_fertig([[QgsPointXY(paar["x0"] - 5, paar["y"]), QgsPointXY(paar["x1"] + 5, paar["y"])]])
            self.assertGreaterEqual(len(dlg.teile), 2)
            gross = max(range(len(dlg.teile)), key=lambda i: dlg.teile[i]["flaeche_m2"])
            for i in range(len(dlg.teile)):
                if i == gross:
                    dlg.teil_zuordnen(i, gl.NEUES_LOS, vertrag, "UIGEB Los")
                else:
                    dlg.teil_zuordnen(i, gl.NICHT_VERPACHTET)
            self.assertIn("UIGEB-1", dlg.lbl_zusammenfassung.text())
            with mock.patch.object(fad.QMessageBox, "question", return_value=fad.QMessageBox.Yes) as frage, \
                    mock.patch.object(fad, "jahrespacht_abfragen", return_value={}):
                dlg._on_save()
            self.assertIn("Flurstücke", frage.call_args[0][2])
            self.assertEqual(dlg.result(), dlg.Accepted)
            los = dlg.ergebnis["neue_lose"][0]
            self.assertEqual(sorted(ctx.repo.flurstuecke_der_pachtflaechen([los])), sorted(gmls))
            for g in gmls:
                self.assertEqual(ctx.gliederung.befunde(g), [])
            # einzelnes Flurstück: keine Gebietsoption
            einzel = fad.FlurstueckAufteilenDialog(ctx, gmls[0])
            self.assertFalse(einzel.gebiet)
            self.assertTrue(einzel.chk_grenzen.isHidden())
            self.assertEqual(einzel.gml_id, gmls[0])
            einzel.reject()
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vertrag,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                for g in gmls:
                    cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (g,))
            lm.refresh_all_layers()

    def test_41_aufteilen_einstiege_issue_135(self):
        """Einstiege zum Assistenten: Aufgaben-Tab (doppelt verpachtete Flurstücke), Pachtflächen-Tab (Flurstück des
        Loses), Assistent „Fläche hinzufügen“ und Gliederungsdialog geben AUFTEILEN zurück; Stammdaten-Seite."""
        from unittest import mock

        from pachtkern import dokumente as dok
        from qgis_plugin.kommunal_pacht.ui import controller as ctl
        from qgis_plugin.kommunal_pacht.ui import gliederung_dialog as gd
        from qgis_plugin.kommunal_pacht.ui import teilflaeche_wizard as tw
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        gml = self._freies_flurstueck(ctx)
        vids, parteien = [], []
        leere_vorher = ctx.stammdaten.get_einstellung(dok.KEY_LEERE_LOSE, "")
        try:
            with ctx.db.get_cursor(commit=True) as cur:
                for name in "AB":
                    cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES (%s, %s) RETURNING id;",
                                (f"UIEIN-{name}", f"Einstieg {name}"))
                    parteien.append(cur.fetchone()["id"])
                    cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                                "VALUES (%s, %s, '2024-01-01') RETURNING id;", (f"UIEIN-{name}", parteien[-1]))
                    vids.append(cur.fetchone()["id"])
                cur.execute("INSERT INTO pacht.nutzungsart_katalog (code, bezeichnung, standard_preis_ha) "
                            "VALUES ('UITEST_JAGD', 'Jagd (UI-Test)', 10);")
            lose = {v: ctx.repo.create_pacht_flaeche_from_alkis(v, f"Ganz {n}", "ACKER", 300.0, [gml])
                    for v, n in zip(vids, "AB")}

            # Aufgaben-Tab: Abschnitt mit dem Flurstück, markierte Zeile ist der Kandidat
            aufgaben = self.ctrl.navigator.tabs.panel("aufgaben")
            aufgaben.refresh()
            zeile = aufgaben.tbl_d.find_row(lambda d: d and d["gml_id"] == gml)
            self.assertGreaterEqual(zeile, 0)
            self.assertIn("UIEIN-A, UIEIN-B", aufgaben.tbl_d.item(zeile, 1).text())
            self.assertTrue(aufgaben.sec_d.isVisible() or not aufgaben.isVisible())
            self.ctrl.navigator.tabs.show_panel("aufgaben")
            aufgaben.tbl_d.select_and_show(zeile)
            self.assertEqual(aufgaben.doppelverpachtung_kandidat(), gml)
            self.assertEqual(self.ctrl.aufteilen_flurstueck(), gml)
            geoeffnet = []
            with mock.patch.object(ctl.FlurstueckAufteilenDialog, "exec_", lambda d: geoeffnet.append(d.gml_id)):
                aufgaben._aufteilen()  # Doppelklick-Weg über das Signal
                self.ctrl.open_flurstueck_aufteilen()
            self.assertEqual(geoeffnet, [gml, gml])
            # Pachtflächen-Tab: Flurstück des markierten Loses
            self.ctrl.navigator.tabs.show_panel("vertraege")
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vids[0])
            ctx.set_vertrag(v)
            f = next(x for x in ctx.repo.list_flaechen_for_vertrag(vids[0]))
            ctx.set_flaeche(f)
            self.assertEqual(self.ctrl.aufteilen_flurstueck(), gml)
            # Assistent „Fläche hinzufügen“: Teilfläche -> „Flurstück aufteilen …“ beendet ihn mit AUFTEILEN
            dlg = self._wizard_teilflaeche(vertrag=v, gml=gml)
            dlg.buttons.button(dlg.buttons.Save).click()
            self.assertEqual((dlg.result(), dlg.aufteilen_gml), (tw.AUFTEILEN, gml))
            dlg.close()
            geoeffnet.clear()
            def wizard_exec(d):
                d.aufteilen_gml = gml  # wie ein Klick auf „Flurstück aufteilen …“
                return tw.AUFTEILEN

            with mock.patch.object(ctl.TeilflaecheWizardDialog, "exec_", wizard_exec), \
                    mock.patch.object(ctl.FlurstueckAufteilenDialog, "exec_", lambda d: geoeffnet.append(d.vertrag_vorgabe["id"])):
                self.ctrl.add_flaeche()
            self.assertEqual(geoeffnet, [vids[0]])
            # Gliederungsdialog: Knopf beendet mit AUFTEILEN; der Controller öffnet den Assistenten und danach wieder die Gliederung
            gdlg = gd.GliederungDialog(ctx, gml)
            gdlg.btn_aufteilen.click()
            self.assertEqual(gdlg.result(), gd.AUFTEILEN)
            gdlg.close()
            codes = iter([gd.AUFTEILEN, gd.QDialog.Rejected])
            geoeffnet.clear()
            with mock.patch.object(ctl, "GliederungDialog") as fake, \
                    mock.patch.object(self.ctrl, "gliederung_flurstueck", return_value=gml), \
                    mock.patch.object(ctl.FlurstueckAufteilenDialog, "exec_", lambda d: geoeffnet.append(d.gml_id)):
                fake.return_value.exec_.side_effect = lambda: next(codes)
                fake.return_value.geaendert = False
                self.ctrl.open_gliederung()
            self.assertEqual((geoeffnet, fake.call_count), ([gml], 2))

            # Stammdaten-Seite „Pachtflächen“: leere Lose, überlagernde Nutzungsart
            sdlg = StammdatenDialog(ctx.stammdaten)
            seite = sdlg.seite("Pachtflächen")
            # zeigt die gespeicherte Einstellung (lokal evtl. vom Benutzer geändert)
            self.assertEqual(seite.rb_loeschen.isChecked(), ctx.stammdaten.leere_lose_aktion() == dok.LEERE_LOSE_LOESCHEN)
            seite.rb_beenden.setChecked(True)
            sdlg._accept()
            self.assertEqual(ctx.stammdaten.leere_lose_aktion(), dok.LEERE_LOSE_BEENDEN)
            sdlg = StammdatenDialog(ctx.stammdaten)
            seite = sdlg.seite("Pachtflächen")
            self.assertTrue(seite.rb_beenden.isChecked())
            seite.rb_loeschen.setChecked(True)
            sdlg._accept()
            self.assertEqual(ctx.stammdaten.leere_lose_aktion(), dok.LEERE_LOSE_LOESCHEN)
            sdlg = StammdatenDialog(ctx.stammdaten)
            self.assertTrue(sdlg.seite("Pachtflächen").rb_loeschen.isChecked())
            # überlagernd: jetzt auf der Seite „Nutzungsarten“ (Issue #165)
            nseite = sdlg.seite("Nutzungsarten")
            nseite.markieren("UITEST_JAGD")
            with mock.patch.object(type(nseite), "_dialog") as dlg_fabrik:
                dlg_fabrik.return_value.exec_.return_value = 1
                dlg_fabrik.return_value.werte.return_value = {
                    "bezeichnung": "Jagd (UI-Test)", "code": "", "standard_preis_ha": 10, "ueberlagernd": True,
                    "aktiv": True, "beschreibung": ""}
                self.assertTrue(nseite.bearbeiten())
            self.assertTrue(next(n for n in ctx.gliederung.nutzungsarten() if n["code"] == "UITEST_JAGD")["ueberlagernd"])
            sdlg.close()
        finally:
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                if vids:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = ANY(%s);", (vids,))
                if parteien:
                    cur.execute("DELETE FROM pacht.partei WHERE id = ANY(%s);", (parteien,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
                cur.execute("DELETE FROM pacht.nutzungsart_katalog WHERE code = 'UITEST_JAGD';")
                cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s) "
                            "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;", (dok.KEY_LEERE_LOSE, leere_vorher))
                if not leere_vorher:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (dok.KEY_LEERE_LOSE,))
            lm.refresh_all_layers()
            self.ctrl.navigator.tabs.show_panel("vertraege")
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                if vids:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = ANY(%s);", (vids,))
                if parteien:
                    cur.execute("DELETE FROM pacht.partei WHERE id = ANY(%s);", (parteien,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
            lm.refresh_all_layers()

    def test_42_vertragsarten_issue_143(self):
        """Stammdaten-Seite „Vertragsarten“; Vertragsdialog bietet aktive Arten mit Bezeichnung an, die eigene bleibt
        auch inaktiv wählbar; Übersicht zeigt die Bezeichnung."""
        from unittest import mock

        from qgis_plugin.kommunal_pacht.ui import stammdaten_dialog as sdm
        from qgis_plugin.kommunal_pacht.ui.vertrag_dialog import VertragDialog

        ctx = self.ctrl.ctx
        ctx.vertragsarten.ensure_schema()
        vid, partei = None, None
        try:
            dlg = sdm.StammdatenDialog(ctx.stammdaten)
            seite = dlg.seite("Vertragsarten")
            self.assertIn("LANDPACHT", [seite.tbl.item(r, 1).text() for r in range(seite.tbl.rowCount())])
            with mock.patch.object(sdm.QInputDialog, "getText", return_value=("UI 143 Weide", True)):
                code = seite.neu()
            self.assertEqual(code, "UI_143_WEIDE")
            self.assertEqual(seite.ausgewaehlt()["code"], code)
            with mock.patch.object(sdm.QMessageBox, "warning") as warnung:
                self.assertIsNone(seite.neu("UI 143 Weide"))  # doppelt
            warnung.assert_called_once()
            self.assertTrue(seite.umbenennen("UI 143 Pferdeweide"))
            self.assertEqual(seite.ausgewaehlt()["bezeichnung"], "UI 143 Pferdeweide")
            r = seite.tbl.currentRow()
            seite.verschieben(-1)
            self.assertEqual(seite.tbl.currentRow(), r - 1)
            self.assertEqual(seite.ausgewaehlt()["code"], code)
            seite.verschieben(1)

            # Vertrag mit der neuen Art
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIVA-P', 'UI-Art') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, vertragsart) "
                            "VALUES ('UIVA-143', %s, '2024-01-01', %s) RETURNING id;", (partei, code))
                vid = cur.fetchone()["id"]
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            vdlg = VertragDialog(ctx.repo, vertrag_data=v)
            self.assertEqual((vdlg.cb_art.currentText(), vdlg.cb_art.currentData()), ("UI 143 Pferdeweide", code))
            self.assertIn("Landpacht", [vdlg.cb_art.itemText(i) for i in range(vdlg.cb_art.count())])
            vdlg.close()
            ctx.set_vertrag(v)
            uebersicht = self.ctrl.detail.tabs.panel("uebersicht")
            uebersicht.refresh()
            self.assertEqual(uebersicht.labels["vertragsart"].text(), "UI 143 Pferdeweide")

            # deaktivieren: für neue Verträge nicht wählbar, der eigene behält sie; verwendet -> nicht löschbar
            seite.laden()
            seite.markieren(code)
            self.assertFalse(seite.btn_loeschen.isEnabled())
            self.assertTrue(seite.aktiv_umschalten())
            self.assertEqual(seite.btn_aktiv.text(), "Aktivieren")
            neu = VertragDialog(ctx.repo)
            self.assertNotIn(code, [neu.cb_art.itemData(i) for i in range(neu.cb_art.count())])
            self.assertEqual(neu.cb_art.currentData(), "LANDPACHT")
            neu.close()
            vdlg = VertragDialog(ctx.repo, vertrag_data=v)
            self.assertEqual(vdlg.cb_art.currentData(), code)
            vdlg.close()
            with mock.patch.object(sdm.QMessageBox, "warning") as warnung:
                self.assertFalse(seite.loeschen(nachfragen=False))
            self.assertIn("deaktivieren", warnung.call_args[0][2])
            # ohne Vertrag löschbar
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
            vid = None
            seite.laden()
            seite.markieren(code)
            self.assertTrue(seite.btn_loeschen.isEnabled())
            self.assertTrue(seite.loeschen(nachfragen=False))
            self.assertNotIn(code, ctx.vertragsarten.bezeichnungen())
            dlg.close()
        finally:
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                if vid:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                if partei:
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.vertragsart_katalog WHERE code LIKE 'UI_143%%';")

    def test_43_pachtlose_verschmelzen_issue_146(self):
        """Tab Pachtflächen: zwei angrenzende Lose markieren -> „Verschmelzen“; Dialog mit führendem Los, Grund,
        Hinweis auf verschiedene Nutzungsarten; nicht angrenzende werden abgelehnt."""
        from unittest import mock

        from qgis.core import QgsGeometry, QgsRectangle
        from qgis.PyQt.QtCore import QItemSelectionModel

        from qgis_plugin.kommunal_pacht.ui import controller as ctl
        from qgis_plugin.kommunal_pacht.ui.pachtflaeche_verschmelzen_dialog import PachtflaecheVerschmelzenDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        gml = self._freies_flurstueck(ctx)
        fs = QgsGeometry.fromWkt(ctx.repo.flurstueck_umrisse_wkt([gml])[0])
        bb = fs.boundingBox()
        dx = bb.width() / 3
        streifen = [fs.intersection(QgsGeometry.fromRect(QgsRectangle(bb.xMinimum() - 1 + (i and i * dx + 1),
                                                                      bb.yMinimum() - 1,
                                                                      bb.xMinimum() + (i + 1) * dx + (i == 2),
                                                                      bb.yMaximum() + 1))).asWkt()
                    for i in range(3)]
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIVS-P', 'UI-Verschmelzen') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIVS-146', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        panel = self.ctrl.detail.tabs.panel("flaechen")
        akt = self.ctrl.actions.get("flaeche_verschmelzen")
        try:
            ids = [ctx.repo.create_pacht_flaeche_from_alkis(vid, f"UIVS {n}", art, 300.0, [gml], w)
                   for n, art, w in zip(("West", "Mitte", "Ost"), ("ACKER", "GRUENLAND", "ACKER"), streifen)]
            panel.chk_beendete.setChecked(False)
            ctx.set_vertrag(next(v for v in ctx.repo.list_vertraege() if v["id"] == vid))
            panel.refresh()

            def markiere(*los_ids):
                panel.tbl.clearSelection()
                for r in range(panel.tbl.rowCount()):
                    if panel.tbl.item(r, 0).data(Qt.UserRole)["pacht_flaeche_id"] in los_ids:
                        panel.tbl.selectionModel().select(panel.tbl.model().index(r, 0),
                                                          QItemSelectionModel.Select | QItemSelectionModel.Rows)
                _APP.processEvents()

            markiere(ids[0])
            self.assertFalse(akt.isEnabled())
            markiere(ids[0], ids[2])
            self.assertTrue(akt.isEnabled())
            # nicht angrenzend: Hinweis, kein Dialog
            with mock.patch.object(ctl.QMessageBox, "information") as hinweis:
                self.ctrl.pachtlose_verschmelzen()
            self.assertIn("grenzen nicht aneinander", hinweis.call_args[0][2])

            # Dialog: Vorgabe größtes Los, Hinweis auf Nutzungsarten, Grund ist Pflicht
            dlg = PachtflaecheVerschmelzenDialog(ctx.pachtflaeche_status, ids[:2])
            self.assertEqual(dlg.tbl.rowCount(), 2)
            self.assertFalse(dlg.buttons.button(dlg.buttons.Ok).isEnabled())
            dlg.cb_fuehrend.setCurrentIndex(dlg.cb_fuehrend.findData(ids[0]))
            self.assertEqual(dlg.ed_bezeichnung.text(), "UIVS West")
            self.assertIn("verschiedene Nutzungsarten", dlg.lbl_hinweis.text())
            dlg.close()

            # über die Aktion: West + Mitte -> West führt
            markiere(ids[0], ids[1])

            def ausfuehren(d):
                d.cb_fuehrend.setCurrentIndex(d.cb_fuehrend.findData(ids[0]))
                d.ed_bezeichnung.setText("UIVS West+Mitte")
                d.ed_grund.setText("ein Schlag")
                d._verschmelzen()
                return d.result()

            with mock.patch.object(ctl.PachtflaecheVerschmelzenDialog, "exec_", ausfuehren):
                self.ctrl.pachtlose_verschmelzen()
            lose = ctx.repo.list_flaechen_for_vertrag(vid)
            self.assertEqual(sorted(f["los_bezeichnung"] for f in lose), ["UIVS Ost", "UIVS West+Mitte"])
            west = next(f for f in lose if f["pacht_flaeche_id"] == ids[0])
            self.assertEqual(west["nutzungsart_code"], "ACKER")
            self.assertEqual(ctx.current_flaeche["pacht_flaeche_id"] if ctx.current_flaeche else ids[0], ids[0])
            self.assertEqual(len(ctx.gliederung.teilflaechen(gml)), 2)
            self.assertEqual(ctx.repo.list_fortfuehrung_historie(vid)[0]["vertrag_id"], vid)
        finally:
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
            lm.refresh_all_layers()

    def test_44_vertragstext_satz_issue_152(self):
        """Platzhalter, Nummerierung, Tabelle, Unterschrift und Anlagen; PDF mit Kopf-/Fußzeile und „Seite x von y“
        über mehrere Seiten, Briefbogen auf Seite 1; ODT mit Text und Bild."""
        import io
        import shutil
        import subprocess
        import tempfile
        import zipfile
        from pathlib import Path

        from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice
        from qgis.PyQt.QtGui import QImage

        from qgis_plugin.kommunal_pacht.core import vertragstext_satz as vs

        bild = QImage(60, 30, QImage.Format_RGB32)
        bild.fill(QColor(0, 0, 255))
        ba = QByteArray()
        puffer = QBuffer(ba)
        puffer.open(QIODevice.WriteOnly)
        bild.save(puffer, "PNG")
        werte = {
            "Vertrag.Nummer": "PV-T-1", "Pächter.Name": "Muster & Söhne <GbR>", "Verpächter.Name": "Gemeinde Test",
            "Verpächter.Ort": "Testort", "Vertrag.Jahrespacht": "1.000,00", "Fläche.ha": "1,2345",
            "Bild.Logo": vs.bild_html(bytes(ba), hoehe_mm=10),
            "_flurstuecke": [{"gemarkung": "Testmark", "flur": 3, "nummer": "101", "flaeche_m2": 12345,
                              "verpachtet_m2": 12000}],
        }
        abschnitte = [
            vs.Abschnitt("Vertragsparteien", "<p>Zwischen «Verpächter.Name» und «Pächter.Name».</p>", nummeriert=False),
            vs.Abschnitt("Pachtgegenstand", "<p>Fläche «Fläche.ha» ha:</p><p>«Flurstücke.Tabelle»</p>"),
            vs.Abschnitt("Ausgeblendet", "<p>nicht im Text</p>", aktiv=False),
            vs.Abschnitt("Pachtzins", "<html><body><p>«Vertrag.Jahrespacht» € («Vertrag.Zahlungsweise»)</p>"
                                      + "<p>Langer Text.</p>" * 120 + "</body></html>"),
        ]
        satz = vs.zusammensetzen(abschnitte, {"briefbogen": True, "kopf_erste_seite_html": "<p>BRIEFKOPF «Bild.Logo»</p>"},
                                 werte, titel="Landpachtvertrag", anlagen=["Lageplan"])
        self.assertIn("Muster &amp; Söhne &lt;GbR&gt;", satz.rumpf_html)  # maskiert
        self.assertIn("§ 1 Pachtgegenstand", satz.rumpf_html)
        self.assertIn("§ 2 Pachtzins", satz.rumpf_html)
        self.assertNotIn("Ausgeblendet", satz.rumpf_html)
        self.assertNotIn("<p>«Flurstücke.Tabelle»", satz.rumpf_html)
        self.assertIn("Testmark", satz.rumpf_html)
        self.assertIn("<table", satz.rumpf_html)
        self.assertIn(vs.FEHLT, satz.rumpf_html)
        self.assertEqual(satz.fehlend, ["Vertrag.Zahlungsweise"])
        self.assertIn("Testort, den", satz.rumpf_html)  # Unterschriftenblock
        self.assertIn("<li>Lageplan</li>", satz.rumpf_html)
        self.assertEqual(vs.platzhalter_in("«A.b» und «Pächter.Name»"), ["A.b", "Pächter.Name"])

        daten = vs.pdf(satz)
        self.assertTrue(daten.startswith(b"%PDF"))
        if shutil.which("pdftotext"):
            with tempfile.TemporaryDirectory() as tmp:
                pfad = Path(tmp) / "v.pdf"
                pfad.write_bytes(daten)
                text = subprocess.run(["pdftotext", "-layout", str(pfad), "-"], capture_output=True, text=True).stdout
            seiten = text.split("\f")
            seiten = [s for s in seiten if s.strip()]
            self.assertGreaterEqual(len(seiten), 3)
            self.assertIn(f"Seite 1 von {len(seiten)}", seiten[0])
            self.assertIn(f"Seite {len(seiten)} von {len(seiten)}", seiten[-1])
            self.assertIn("BRIEFKOPF", seiten[0])
            self.assertNotIn("BRIEFKOPF", seiten[1])
            self.assertIn("Pachtvertrag PV-T-1", seiten[1])
            self.assertIn("Landpachtvertrag", seiten[0])
        odt = vs.odt(satz)
        with zipfile.ZipFile(io.BytesIO(odt)) as z:
            inhalt = z.read("content.xml").decode("utf-8")
            self.assertIn("Muster &amp; Söhne", inhalt)
            self.assertIn("Pachtgegenstand", inhalt)
            self.assertTrue(any(n.startswith("Pictures/") for n in z.namelist()))  # Logo
        vorschau = vs.html_dokument(satz)
        self.assertIn("BRIEFKOPF", vorschau)

    def test_45_vertragstext_stammdaten_issue_152(self):
        """Stammdaten „Vertragsvorlagen“ (Grundgerüste, Verpächter, Vorlage mit Abschnitten, Layout, Vorschau) und
        „Textbausteine“ (Versionen); Editor: Formatierung, Platzhalter, Tabelle, Bild, Seitenumbruch, Suchen/Ersetzen."""
        import tempfile
        from pathlib import Path
        from unittest import mock

        from qgis.PyQt.QtGui import QImage, QTextCursor

        from pachtkern import vertragstext as vt
        from qgis_plugin.kommunal_pacht.ui import vertragstext_stammdaten as vsd
        from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog

        ctx = self.ctrl.ctx
        dienst = vt.VertragstextService(ctx.db)
        dienst.ensure_schema()
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT id FROM pacht.vertragsvorlage;")
            vorher_v = [r["id"] for r in cur.fetchall()]
            cur.execute("SELECT id FROM pacht.textbaustein;")
            vorher_b = [r["id"] for r in cur.fetchall()]
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (vt.KEY_VERPAECHTER,))
            r = cur.fetchone()
            vp_vorher = r["wert"] if r else None
        try:
            dlg = StammdatenDialog(ctx.stammdaten)
            titel = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
            i = titel.index("Vertragsarten")
            self.assertEqual(titel[i + 1:i + 3], ["Vertragsvorlagen", "Textbausteine"])
            seite = dlg.seite("Vertragsvorlagen")
            # Öffnen allein legt nichts an und speichert nichts; erst das Anzeigen der Seite (erste Nutzung)
            if not vorher_v and not vorher_b:
                self.assertEqual(seite.tbl.rowCount(), 0)
                dlg.tabs.setCurrentWidget(seite)
                dlg.show()
                self.assertGreaterEqual(seite.tbl.rowCount(), 5)
            self.assertEqual(seite.erste_nutzung(), 0)  # nur einmal
            # Verpächter speichern mit OK – nur geänderte Felder
            seite.ed_vp["name"].setText("Gemeinde UI-Test")
            seite.ed_vp["name"].setModified(True)
            seite.ed_vp["ort"].setText("UI-Ort")
            seite.ed_vp["ort"].setModified(True)
            dlg._accept()
            self.assertEqual((dienst.verpaechter()["name"], dienst.verpaechter()["ort"]), ("Gemeinde UI-Test", "UI-Ort"))

            # --- Textbaustein mit Editor anlegen
            bdlg = vsd.BausteinDialog(dienst, ctx.stammdaten)
            bdlg.ed_bezeichnung.setText("UI 152 Pachtzins")
            bdlg.cb_typ.setCurrentIndex(bdlg.cb_typ.findData("PACHTZINS"))
            for k in range(bdlg.lst_arten.count()):
                if bdlg.lst_arten.item(k).data(Qt.UserRole) == "LANDPACHT":
                    bdlg.lst_arten.item(k).setCheckState(Qt.Checked)
            ed = bdlg.editor
            ed.edit.setPlainText("Pacht: ")
            ed.edit.moveCursor(QTextCursor.End)
            ed.platzhalter_einfuegen("Vertrag.Jahrespacht")
            ed.edit.selectAll()
            ed.act_fett.setChecked(True)
            ed.fett()
            self.assertIn("«Vertrag.Jahrespacht»", ed.edit.toPlainText())
            self.assertIn("font-weight", ed.html())
            ed.edit.moveCursor(QTextCursor.End)
            ed.edit.textCursor().insertBlock()
            tab = ed.tabelle_einfuegen(2, 3)
            self.assertEqual((tab.rows(), tab.columns()), (2, 3))
            ed.edit.moveCursor(QTextCursor.End)
            with tempfile.TemporaryDirectory() as tmp:
                bild = QImage(400, 100, QImage.Format_RGB32)
                bild.fill(QColor(0, 128, 0))
                pfad = Path(tmp) / "b.png"
                bild.save(str(pfad))
                self.assertTrue(ed.bild_einfuegen(str(pfad)))
            self.assertIn("data:image/png;base64", ed.html())
            ed.edit.moveCursor(QTextCursor.End)
            ed.edit.moveCursor(QTextCursor.Left)
            self.assertTrue(ed.bildgroesse(50))
            ed.edit.textCursor().insertBlock()
            ed.edit.textCursor().insertText("Neue Seite")
            ed.seitenumbruch()
            ed.absatzformat(2)
            self.assertIn("page-break-before", ed.html())
            self.assertEqual(ed.edit.textCursor().blockFormat().headingLevel(), 2)
            suche = ed.suchen()
            suche.ed_suchen.setText("Pacht:")
            suche.ed_ersetzen.setText("Jahrespacht:")
            self.assertEqual(suche.alle(), 1)
            suche.close()
            self.assertTrue(ed.edit.toPlainText().startswith("Jahrespacht:"))
            bdlg._speichern()
            self.assertEqual(bdlg.result(), bdlg.Accepted)
            bid = bdlg.gespeichert_id
            b = dienst.baustein(bid)
            self.assertEqual((b["abschnitt_typ"], b["vertragsarten"], b["version"]), ("PACHTZINS", ["LANDPACHT"], 1))
            # zweite Fassung, ältere wieder laden
            bdlg = vsd.BausteinDialog(dienst, ctx.stammdaten, bid)
            bdlg.editor.set_html("<p>Neue Fassung «Vertrag.Jahrespacht»</p>")
            bdlg._speichern()
            bdlg = vsd.BausteinDialog(dienst, ctx.stammdaten, bid)
            self.assertEqual(bdlg.cb_version.count(), 2)
            bdlg.cb_version.setCurrentIndex(1)
            bdlg._version_laden()
            self.assertTrue(bdlg.editor.edit.toPlainText().startswith("Jahrespacht:"))
            bdlg.close()
            # Seite „Textbausteine“: Filter und Deaktivieren
            sdlg = StammdatenDialog(ctx.stammdaten)
            bseite = sdlg.seite("Textbausteine")
            bseite.cb_typ.setCurrentIndex(bseite.cb_typ.findData("PACHTZINS"))
            bseite.cb_art.setCurrentIndex(bseite.cb_art.findData("LANDPACHT"))
            bseite.markieren(bid)
            self.assertEqual(bseite.ausgewaehlt()["version"], 2)
            bseite.aktiv_umschalten()
            self.assertFalse(dienst.baustein(bid)["aktiv"])
            self.assertTrue(bseite.chk_inaktive.isChecked())
            bseite.markieren(bid)
            bseite.aktiv_umschalten()
            self.assertTrue(dienst.baustein(bid)["aktiv"])
            self.assertEqual(dienst.baustein(bid)["version"], 2)  # Text unverändert: keine neue Version

            # --- Vorlage: Abschnitte, Baustein-Auswahl je Abschnittsart, Layout, Vorschau, Speichern
            vdlg = vsd.VorlageDialog(dienst, ctx.stammdaten)
            vdlg.ed_bezeichnung.setText("UI 152 Vorlage")
            vdlg.cb_art.setCurrentIndex(vdlg.cb_art.findData("LANDPACHT"))
            vdlg.ed_titel.setText("UI-Pachtvertrag")
            r = vdlg.abschnitt_hinzufuegen()
            vdlg.tbl.cellWidget(r, vsd.SP_TYP).setCurrentIndex(vdlg.tbl.cellWidget(r, vsd.SP_TYP).findData("PACHTZINS"))
            self.assertEqual(vdlg.tbl.item(r, vsd.SP_TITEL).text(), "Pachtzins und Zahlung")  # Titel aus der Art
            cb = vdlg.tbl.cellWidget(r, vsd.SP_BAUSTEIN)
            self.assertGreaterEqual(cb.findData(bid), 0)
            cb.setCurrentIndex(cb.findData(bid))
            r2 = vdlg.abschnitt_hinzufuegen({"titel": "Parteien", "abschnitt_typ": "VERTRAGSPARTEIEN", "pflicht": True,
                                             "nummeriert": False, "standard_baustein_id": None})
            vdlg.tbl.selectRow(r2)
            vdlg.verschieben(-1)
            self.assertEqual([a["titel"] for a in vdlg.abschnitte()], ["Parteien", "Pachtzins und Zahlung"])
            vdlg.sp["rand_links_mm"].setValue(30)
            vdlg.chk_briefbogen.setChecked(True)
            vdlg.ed_kopf1.set_html("<p>UI-BRIEFKOPF</p>")
            lay = vdlg.layout_werte()
            self.assertEqual((lay["rand_links_mm"], lay["briefbogen"]), (30, True))
            self.assertIn("UI-BRIEFKOPF", lay["kopf_erste_seite_html"])
            self.assertTrue(vdlg.vorschau_pdf().startswith(b"%PDF"))
            with mock.patch.object(vsd, "pdf_oeffnen") as oeffnen:
                vdlg.vorschau()
            self.assertTrue(oeffnen.call_args[0][0].startswith(b"%PDF"))
            vdlg._speichern()
            vid = vdlg.gespeichert_id
            v = dienst.vorlage(vid)
            self.assertEqual([(a["titel"], a["nummeriert"], a["standard_baustein_id"]) for a in v["abschnitte"]],
                             [("Parteien", False, None), ("Pachtzins und Zahlung", True, bid)])
            self.assertEqual(v["layout"]["rand_links_mm"], 30)
            # Seite: Kopieren und Löschen
            vseite = sdlg.seite("Vertragsvorlagen")
            vseite.laden()
            vseite.markieren(vid)
            with mock.patch.object(vsd.VorlageDialog, "exec_", lambda d: (d._speichern(), d.result())[1]):
                vseite.kopieren()
            kopie = next(x for x in dienst.liste_vorlagen(nur_aktive=False) if x["bezeichnung"] == "UI 152 Vorlage (Kopie)")
            self.assertEqual(kopie["anzahl_abschnitte"], 2)
            vseite.markieren(kopie["id"])
            self.assertTrue(vseite.loeschen(nachfragen=False))
            self.assertNotIn(kopie["id"], [x["id"] for x in dienst.liste_vorlagen(nur_aktive=False)])
            sdlg.close()
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertragsvorlage WHERE NOT (id = ANY(%s));", (vorher_v,))
                cur.execute("DELETE FROM pacht.textbaustein WHERE NOT (id = ANY(%s));", (vorher_b,))
                if vp_vorher is None:
                    cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vt.KEY_VERPAECHTER,))
                else:
                    cur.execute("UPDATE pacht.einstellung SET wert = %s WHERE schluessel = %s;",
                                (vp_vorher, vt.KEY_VERPAECHTER))

    def test_46_vertragstext_dialog_issue_152(self):
        """„Vertragstext …“: Vorlage und Bausteine wählen, optionalen Abschnitt abwählen, bearbeiten (Gliederung,
        Abschnitt hinzufügen/entfernen/verschieben, anderer Baustein, Platzhalter in Text), Vorschau, ODT,
        Entwurf speichern, wieder öffnen, verwerfen."""
        import tempfile
        import zipfile
        from pathlib import Path
        from unittest import mock

        from qgis.PyQt.QtGui import QTextCursor

        from pachtkern import vertragstext as vt
        from qgis_plugin.kommunal_pacht.ui import vertragstext_dialog as vtd
        from qgis_plugin.kommunal_pacht.ui import controller as ctl

        ctx = self.ctrl.ctx
        dienst = ctx.vertragstext
        dienst.ensure_schema()
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT id FROM pacht.vertragsvorlage;")
            vorher_v = [r["id"] for r in cur.fetchall()]
            cur.execute("SELECT id FROM pacht.textbaustein;")
            vorher_b = [r["id"] for r in cur.fetchall()]
        gml = self._freies_flurstueck(ctx)
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname) "
                        "VALUES ('UIVT-P', 'Textmann', 'Tom') RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtzins_pauschal_eur) "
                        "VALUES ('UIVT-152', %s, '2026-10-01', 777) RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        try:
            ctx.repo.create_pacht_flaeche_from_alkis(vid, "UIVT Los", "ACKER", 300.0, [gml])
            b1 = dienst.baustein_speichern(None, "UIVT Parteien", "VERTRAGSPARTEIEN",
                                           "<p>Pächter: «Pächter.Name»</p>", [], bearbeiter="t")
            b2 = dienst.baustein_speichern(None, "UIVT Pacht A", "PACHTZINS", "<p>Pacht A «Vertrag.Jahrespacht»</p>",
                                           ["LANDPACHT"], bearbeiter="t")
            b3 = dienst.baustein_speichern(None, "UIVT Pacht B", "PACHTZINS", "<p>Pacht B «Pächter.Betriebsnummer»</p>",
                                           ["LANDPACHT"], bearbeiter="t")
            vorlage = dienst.vorlage_speichern({
                "bezeichnung": "UIVT Vorlage", "vertragsart_code": "LANDPACHT", "titel": "UIVT-Vertrag",
                "abschnitte": [{"titel": "Parteien", "abschnitt_typ": "VERTRAGSPARTEIEN", "nummeriert": False,
                                "standard_baustein_id": b1},
                               {"titel": "Pachtzins", "abschnitt_typ": "PACHTZINS", "standard_baustein_id": b2},
                               {"titel": "Optional", "abschnitt_typ": "SONSTIGES", "pflicht": False}]})
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            ctx.set_vertrag(v)
            self.assertTrue(self.ctrl.actions.get("vertragstext").isEnabled())

            dlg = vtd.VertragstextDialog(ctx, v)
            self.assertEqual(dlg.stack.currentIndex(), 0)
            dlg.cb_vorlage.setCurrentIndex(dlg.cb_vorlage.findData(vorlage))
            self.assertEqual(dlg.tbl_start.rowCount(), 3)
            cb = dlg.tbl_start.cellWidget(1, 1)
            self.assertEqual(cb.currentData(), b2)
            self.assertGreaterEqual(cb.findData(b3), 0)
            self.assertFalse(dlg.tbl_start.item(0, 2).flags() & Qt.ItemIsUserCheckable)  # Pflicht
            dlg.tbl_start.item(2, 2).setCheckState(Qt.Unchecked)
            dlg.entwurf_erstellen()
            self.assertEqual(dlg.stack.currentIndex(), 1)
            self.assertIsNone(dlg.lageplan())  # kein Lageplan am Vertrag
            self.assertFalse(dlg.chk_lageplan.isChecked())
            self.assertEqual([dlg.lst.item(i).text() for i in range(3)], ["Parteien", "§ 1 Pachtzins", "Optional"])
            self.assertEqual(dlg.lst.item(2).checkState(), Qt.Unchecked)
            self.assertEqual(dlg.ed_titel.text(), "UIVT-Vertrag")

            # Platzhalter durch den Wert ersetzen (Abschnitt „Parteien“)
            dlg.lst.setCurrentRow(0)
            self.assertIn("UIVT Parteien", dlg.lbl_herkunft.text())
            c = dlg.editor.edit.textCursor()
            c.movePosition(QTextCursor.End)
            c.movePosition(QTextCursor.Left, n=3)
            dlg.editor.edit.setTextCursor(c)
            self.assertEqual(dlg.editor.platzhalter_unter_cursor()[1], "Pächter.Name")
            self.assertTrue(dlg.editor.platzhalter_durch_wert())
            self.assertEqual(dlg.editor.edit.toPlainText(), "Pächter: Textmann, Tom")
            # anderer Abschnitt: Text des vorigen übernommen; anderer Baustein
            dlg.lst.setCurrentRow(1)
            self.assertTrue(dlg.baustein_uebernehmen(b3, nachfragen=False))
            self.assertIn("UIVT Pacht B", dlg.lbl_herkunft.text())
            self.assertIn("Pacht B", dlg.editor.edit.toPlainText())
            # Abschnitt hinzufügen, umbenennen, verschieben, optionalen wieder aufnehmen, entfernen
            self.assertTrue(dlg.abschnitt_hinzufuegen("Zusatz"))
            self.assertEqual(dlg.lst.currentRow(), 2)
            dlg.editor.edit.setPlainText("Zusatztext")
            dlg.verschieben(-1)
            self.assertEqual([a["titel"] for a in dlg.inhalt["abschnitte"]], ["Parteien", "Zusatz", "Pachtzins", "Optional"])
            self.assertEqual(dlg.inhalt["abschnitte"][1]["html"].count("Zusatztext"), 1)
            dlg.lst.item(3).setCheckState(Qt.Checked)
            self.assertTrue(dlg.inhalt["abschnitte"][3]["aktiv"])
            dlg.lst.setCurrentRow(3)
            self.assertTrue(dlg.abschnitt_entfernen(nachfragen=False))
            dlg.lst.setCurrentRow(0)
            self.assertFalse(dlg.abschnitt_entfernen(nachfragen=False))  # Pflicht
            # Satz mit aktuellen Werten; fehlende Angaben werden genannt
            satz = dlg.satz()
            self.assertIn("Pächter: Textmann, Tom", satz.rumpf_html)
            self.assertIn("§ 1 Zusatz", satz.rumpf_html)
            self.assertIn("§ 2 Pachtzins", satz.rumpf_html)
            self.assertEqual(satz.fehlend, ["Pächter.Betriebsnummer"])
            self.assertIn("Pächter.Betriebsnummer", dlg.lbl_fehlend.text())
            with mock.patch.object(vtd, "pdf_oeffnen") as oeffnen:
                dlg.vorschau()
            self.assertTrue(oeffnen.call_args[0][0].startswith(b"%PDF"))
            with tempfile.TemporaryDirectory() as tmp:
                ziel = Path(tmp) / "v"
                self.assertTrue(dlg.odt_speichern(str(ziel)))
                with zipfile.ZipFile(str(ziel) + ".odt") as z:
                    self.assertIn("Textmann", z.read("content.xml").decode("utf-8"))
            # Speichern und erneut öffnen
            dlg.ed_titel.setText("UIVT-Vertrag geändert")
            dlg._markiere_geaendert()
            self.assertTrue(dlg.speichern())
            self.assertFalse(dlg.ungespeichert())
            dlg.close()
            dlg = vtd.VertragstextDialog(ctx, v)
            self.assertEqual(dlg.stack.currentIndex(), 1)
            self.assertEqual(dlg.ed_titel.text(), "UIVT-Vertrag geändert")
            self.assertEqual(dlg.lst.count(), 3)
            # Schließen mit Änderung: Rückfrage, verwerfen
            dlg.editor.edit.setPlainText("geändert")
            with mock.patch.object(vtd.QMessageBox, "question", return_value=vtd.QMessageBox.Discard) as frage:
                dlg.reject()
            frage.assert_called_once()
            self.assertNotIn("geändert", str(dienst.entwurf(vid)["abschnitte"]))
            # Entwurf verwerfen -> Start
            dlg = vtd.VertragstextDialog(ctx, v)
            self.assertTrue(dlg.verwerfen(nachfragen=False))
            self.assertIsNone(dienst.entwurf(vid))
            self.assertEqual(dlg.stack.currentIndex(), 0)
            dlg.close()
            # Aufruf über die Aktion
            with mock.patch.object(ctl.VertragstextDialog, "exec_", return_value=0) as ausf:
                self.ctrl.open_vertragstext()
            ausf.assert_called_once()
        finally:
            ctx.set_vertrag(None)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
                cur.execute("DELETE FROM pacht.vertragsvorlage WHERE NOT (id = ANY(%s));", (vorher_v,))
                cur.execute("DELETE FROM pacht.textbaustein WHERE NOT (id = ANY(%s));", (vorher_b,))

    def test_47_vertragstext_endfassung_issue_152(self):
        """Endfassung als PDF-Version (eingefrorene Werte, Herkunft, fehlende Angaben), zweite Version, Tab Dokumente
        „Als Entwurf übernehmen“, Vertragsliste mit Symbol und Filter „ohne Vertragstext“."""
        import json
        from unittest import mock

        from pachtkern import dokumente as dok
        from qgis_plugin.kommunal_pacht.ui import vertragstext_dialog as vtd
        from qgis_plugin.kommunal_pacht.ui.panels import vertraege_panel as vp

        ctx = self.ctrl.ctx
        dienst = ctx.vertragstext
        dienst.ensure_schema()
        ablage_vorher = ctx.stammdaten.dokument_ablage()
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT id FROM pacht.vertragsvorlage;")
            vorher_v = [r["id"] for r in cur.fetchall()]
            cur.execute("SELECT id FROM pacht.textbaustein;")
            vorher_b = [r["id"] for r in cur.fetchall()]
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIEF-P', 'Endfass') RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtzins_pauschal_eur) "
                        "VALUES ('UIEF-152', %s, '2026-10-01', 500) RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        try:
            ctx.stammdaten.set_dokument_ablage(dok.ABLAGE_DB)
            bid = dienst.baustein_speichern(None, "UIEF Pacht", "PACHTZINS",
                                            "<p>«Pächter.Name» zahlt «Vertrag.Jahrespacht» € – «Pächter.Betriebsnummer»</p>",
                                            [], bearbeiter="t")
            vorlage = dienst.vorlage_speichern({"bezeichnung": "UIEF Vorlage", "vertragsart_code": None, "titel": "UIEF",
                                                "abschnitte": [{"titel": "Pacht", "abschnitt_typ": "PACHTZINS",
                                                                "standard_baustein_id": bid}]})
            dienst.entwurf_speichern(vid, dienst.entwurf_aus_vorlage(vorlage))
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            self.assertTrue(vp.DOK_FILTER[[n for n, _ in vp.DOK_FILTER].index("ohne Vertragstext")][1](v))

            dlg = vtd.VertragstextDialog(ctx, v)
            self.assertEqual(dlg.stack.currentIndex(), 1)
            with mock.patch.object(vtd.QMessageBox, "question", return_value=vtd.QMessageBox.No) as frage:
                self.assertIsNone(dlg.endfassung())
            self.assertIn("Pächter.Betriebsnummer", frage.call_args[0][2])  # fehlende Angabe genannt
            with mock.patch.object(vtd.QMessageBox, "question", return_value=vtd.QMessageBox.Yes), \
                    mock.patch.object(vtd.QMessageBox, "information") as info:
                erg = dlg.endfassung()
            self.assertEqual((erg["version"], erg["titel"]), (1, "UIEF UIEF-152"))
            self.assertIn("Version 1", info.call_args[0][2])
            self.assertTrue(dlg.gespeichert)
            docs = [d for d in ctx.dokumente.list_dokumente(vid) if d["dokument_art_code"] == "VERTRAGSTEXT"]
            self.assertEqual(len(docs), 1)
            d1 = docs[0]
            self.assertEqual((d1["mime_type"], d1["version"], d1["ist_aktiv"]), ("application/pdf", 1, True))
            self.assertTrue(ctx.dokumente.read_inhalt(d1["id"]).startswith(b"%PDF"))
            meta = d1["metadaten"]
            self.assertEqual(meta["werte"]["Pächter.Name"], "Endfass")
            self.assertEqual(meta["fehlend"], ["Pächter.Betriebsnummer"])
            self.assertEqual(meta["bausteine"][0]["baustein_id"], bid)
            self.assertNotIn("Bild.Logo", meta["werte"])
            self.assertEqual(meta["quelle"]["abschnitte"][0]["titel"], "Pacht")
            json.dumps(meta)  # vollständig serialisierbar
            # zweite Fassung mit geändertem Text
            dlg.lst.setCurrentRow(0)
            dlg.editor.edit.setPlainText("Zweite Fassung «Pächter.Name»")
            erg2 = dlg.endfassung(nachfragen=False)
            self.assertEqual(erg2["version"], 2)
            self.assertIn("Zweite Fassung", str(dienst.entwurf(vid)["abschnitte"]))  # Entwurf mitgespeichert
            dlg.close()
            docs = sorted([d for d in ctx.dokumente.list_dokumente(vid) if d["dokument_art_code"] == "VERTRAGSTEXT"],
                          key=lambda d: d["version"])
            self.assertEqual([(d["version"], d["ist_aktiv"]) for d in docs], [(1, False), (2, True)])

            # Vertragsliste: Symbol und Filter
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            self.assertIn("📝", vp.dok_symbole(v))
            self.assertFalse(vp.DOK_FILTER[[n for n, _ in vp.DOK_FILTER].index("ohne Vertragstext")][1](v))

            # Tab Dokumente: Version 1 als Entwurf übernehmen
            ctx.set_vertrag(v)
            panel = self.ctrl.detail.tabs.panel("dokumente")
            panel.chk_versionen.setChecked(True)
            panel.refresh()
            zeile = panel.tbl.find_row(lambda d: d and d["id"] == docs[0]["id"])
            panel.tbl.select_and_show(zeile)
            self.assertTrue(panel.act_entwurf.isEnabled())
            from qgis_plugin.kommunal_pacht.ui.panels import dokumente_panel as dp
            with mock.patch.object(dp.QMessageBox, "question", return_value=dp.QMessageBox.Yes) as frage:
                self.assertTrue(panel.als_entwurf())
            frage.assert_called_once()  # vorhandener Entwurf wird ersetzt
            self.assertNotIn("Zweite Fassung", str(dienst.entwurf(vid)["abschnitte"]))
            # anderes Dokument: Aktion nicht verfügbar
            panel.tbl.setCurrentCell(-1, -1)
            panel._update_actions()
            self.assertFalse(panel.act_entwurf.isEnabled())
            panel.chk_versionen.setChecked(False)
        finally:
            ctx.set_vertrag(None)
            ctx.stammdaten.set_dokument_ablage(*ablage_vorher)
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.vertragsvorlage WHERE NOT (id = ANY(%s));", (vorher_v,))
                cur.execute("DELETE FROM pacht.textbaustein WHERE NOT (id = ANY(%s));", (vorher_b,))

    def test_47b_vertragstext_nur_im_web_issue_310(self):
        """Nach der Umstellung im Web (Einstellung „vertragstext.bearbeitung“ = web) zeigt das Plugin Vertragstexte,
        Vorlagen und Bausteine nur noch an: Hinweis, Editor schreibgeschützt, Ändern gesperrt – auch im Fachdienst;
        Vorschau und ODT bleiben."""
        from qgis.PyQt.QtWidgets import QLabel

        from pachtkern import vertragstext as vt
        from qgis_plugin.kommunal_pacht.ui import vertragstext_dialog as vtd
        from qgis_plugin.kommunal_pacht.ui import vertragstext_stammdaten as vsd

        ctx = self.ctrl.ctx
        dienst = vt.VertragstextService(ctx.db)
        dienst.ensure_schema()
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIWEB-P', 'Webmann') "
                        "RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) VALUES ('UIWEB-310', %s, "
                        "'2026-10-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        try:
            dienst.entwurf_speichern(vid, {"titel": "Web-Vertrag", "layout": {}, "anlagen": [], "format": "web-1",
                                           "abschnitte": [{"titel": "Pachtzins", "nummeriert": True, "aktiv": True,
                                                           "html": '<p style="text-align: center"><strong>Fett</strong> '
                                                                   "«Pächter.Name»</p>"}]}, "t")
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, 'web') ON CONFLICT (schluessel) "
                            "DO UPDATE SET wert = 'web';", (vt.KEY_BEARBEITUNG,))
            self.assertTrue(dienst.nur_im_web())
            v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vid)
            dlg = vtd.VertragstextDialog(ctx, v)
            self.assertTrue(dlg.nur_lesen)
            self.assertIsNotNone(dlg.findChild(QLabel, "nur_web_hinweis"))
            self.assertEqual(dlg.stack.currentIndex(), 1)
            self.assertTrue(dlg.editor.edit.isReadOnly())
            self.assertIn("Fett", dlg.editor.edit.toPlainText())  # Web-Format wird angezeigt
            for w in (dlg.btn_speichern, dlg.btn_endfassung, dlg.btn_verwerfen, dlg.btn_neu, dlg.btn_entfernen,
                      dlg.btn_baustein):
                self.assertFalse(w.isEnabled(), w.text())
            self.assertTrue(dlg.btn_vorschau.isEnabled() and dlg.btn_odt.isEnabled())
            self.assertTrue(dlg.ed_titel.isReadOnly())
            self.assertGreater(len(dlg.satz().rumpf_html), 0)  # drucken geht
            dlg.close()
            with self.assertRaises(vt.VertragstextGesperrt):
                dienst.entwurf_speichern(vid, {"titel": "x", "abschnitte": []}, "t")
            with self.assertRaises(vt.VertragstextGesperrt):
                dienst.baustein_speichern(None, "x", "SONSTIGES", "<p>x</p>")
            seite = vsd.TextbausteineSeite(ctx.stammdaten)
            self.assertFalse(seite.btn_neu.isEnabled())
            self.assertIsNotNone(seite.findChild(QLabel, "nur_web_hinweis"))
            seite = vsd.VertragsvorlagenSeite(ctx.stammdaten)
            self.assertFalse(seite.btn_neu.isEnabled() or seite.btn_grund.isEnabled())
            self.assertTrue(all(ed.isReadOnly() for ed in seite.ed_vp.values()))
            self.assertTrue(seite.speichern())  # nichts zu speichern, kein Fehler
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.einstellung WHERE schluessel = %s;", (vt.KEY_BEARBEITUNG,))
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))

    def test_48_aufteilen_zoomen_verschieben_pause(self):
        """Linien zeichnen: Mausrad zoomt, Navigationstasten gehen an die Karte; ein anderes Kartenwerkzeug pausiert
        nur (Linien und begonnene Linie bleiben); Weiterzeichnen, Übernehmen und Abbrechen aus der Pause."""
        from qgis.core import QgsGeometry, QgsPointXY
        from qgis.gui import QgsMapToolPan, QgsMapToolZoom, QgsMessageBar
        from qgis.PyQt.QtCore import QEvent, QPoint, QPointF
        from qgis.PyQt.QtGui import QKeyEvent, QWheelEvent

        from qgis_plugin.kommunal_pacht.ui.flurstueck_aufteilen_dialog import FlurstueckAufteilenDialog

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
            lm.load_all_layers()
        canvas = self.iface.canvas
        pan = QgsMapToolPan(canvas)
        canvas.setMapTool(pan)
        bar_vorher = self.iface.bar
        self.iface.bar = QgsMessageBar()
        gml = self._freies_flurstueck(ctx)
        fs = QgsGeometry.fromWkt(ctx.repo.flurstueck_umrisse_wkt([gml])[0])
        bb, mitte = fs.boundingBox(), fs.pointOnSurface().asPoint()
        links, rechts = QgsPointXY(bb.xMinimum() - 5, mitte.y()), QgsPointXY(bb.xMaximum() + 5, mitte.y())
        oben = QgsPointXY(mitte.x(), bb.yMaximum() + 5)
        dlg = FlurstueckAufteilenDialog(ctx, gml)
        try:
            canvas.resize(800, 600)
            canvas.setExtent(bb.buffered(20))
            dlg.show()
            dlg.start_zeichnen()
            s = dlg.sitzung
            w = s.werkzeug
            self.assertIn("Mausrad", s.letzter_status)
            w.punkt_setzen(links)
            w.punkt_setzen(rechts)
            self.assertTrue(w.linie_beenden())
            # Mausrad zoomt die Karte, ohne das Werkzeug zu wechseln
            massstab = canvas.scale()
            rad = QWheelEvent(QPointF(400, 300), QPointF(400, 300), QPoint(0, 0), QPoint(0, 120), Qt.NoButton,
                              Qt.NoModifier, Qt.NoScrollPhase, False)
            canvas.wheelEvent(rad)
            self.assertNotAlmostEqual(canvas.scale(), massstab, delta=massstab * 0.01)
            self.assertIs(canvas.mapTool(), w)
            # Leertaste und Pfeiltasten gehen an die Karte (Verschieben), Esc bleibt beim Werkzeug
            for taste in (Qt.Key_Space, Qt.Key_Left):
                ev = QKeyEvent(QEvent.KeyPress, taste, Qt.NoModifier)
                w.keyPressEvent(ev)
                self.assertFalse(ev.isAccepted(), taste)
            # begonnene zweite Linie, dann Werkzeugwechsel (Zoom-Werkzeug der Werkzeugleiste): nur Pause
            w.punkt_setzen(oben)
            canvas.setMapTool(QgsMapToolZoom(canvas, False))
            self.assertTrue(s.pausiert)
            self.assertTrue(lm.zeichenansicht_aktiv)
            self.assertFalse(dlg.isVisible())
            self.assertEqual((len(w.linien), len(w.aktuell)), (1, 1))
            self.assertIsNotNone(s.pause_meldung)
            self.assertIn("pausiert", s.letzter_status)
            self.assertEqual(w.band_linien.numberOfVertices(), 2)  # Linie bleibt sichtbar
            # Weiterzeichnen: dasselbe Werkzeug, begonnene Linie fortsetzen
            s.weiterzeichnen()
            self.assertIs(canvas.mapTool(), w)
            self.assertFalse(s.pausiert)
            self.assertIsNone(s.pause_meldung)
            w.punkt_setzen(QgsPointXY(mitte.x(), mitte.y() + 0.2))
            self.assertTrue(w.linie_beenden())
            self.assertEqual(len(w.linien), 2)
            # erneut pausieren und aus der Pause übernehmen
            canvas.setMapTool(QgsMapToolPan(canvas))
            self.assertTrue(s.pausiert)
            self.assertTrue(s.pause_uebernehmen())
            self.assertTrue(dlg.isVisible())
            self.assertFalse(lm.zeichenansicht_aktiv)
            self.assertEqual(len(dlg.linien), 2)
            self.assertGreaterEqual(len(dlg.teile), 3)
            # Pause und Abbrechen: Linien des Dialogs bleiben wie vorher
            dlg.start_zeichnen()
            s.werkzeug.punkt_setzen(links)
            canvas.setMapTool(QgsMapToolPan(canvas))
            s.pause_abbrechen()
            self.assertTrue(dlg.isVisible())
            self.assertFalse(lm.zeichenansicht_aktiv)
            self.assertEqual(len(dlg.linien), 2)
            # Schließen des Dialogs während der Pause räumt auf
            dlg.start_zeichnen()
            canvas.setMapTool(QgsMapToolPan(canvas))
            dlg.reject()
            self.assertFalse(lm.zeichenansicht_aktiv)
            self.assertIsNone(s.pause_meldung)
        finally:
            self.iface.bar = bar_vorher
            lm.zeichenansicht_beenden()
            canvas.setMapTool(pan)
            dlg.close()

    def test_49_knoepfe_oeffnen_dialoge_und_fragen_nach(self):
        """Echte Klicks: „Neu …“/„Umbenennen …“ öffnen das Eingabefenster, „Löschen“ fragt nach (Vertragsarten,
        Vertragsvorlagen, Abschnitt im Vertragstext), „Bild …“ öffnet die Dateiauswahl."""
        import tempfile
        from pathlib import Path
        from unittest import mock

        from qgis.PyQt.QtGui import QImage

        from qgis_plugin.kommunal_pacht.ui import stammdaten_dialog as sdm
        from qgis_plugin.kommunal_pacht.ui import texteditor as te
        from qgis_plugin.kommunal_pacht.ui import vertragstext_dialog as vtd
        from qgis_plugin.kommunal_pacht.ui import vertragstext_stammdaten as vsd

        ctx = self.ctrl.ctx
        ctx.vertragsarten.ensure_schema()
        ctx.vertragstext.ensure_schema()
        with ctx.db.get_cursor() as cur:
            cur.execute("SELECT id FROM pacht.vertragsvorlage;")
            vorher_v = [r["id"] for r in cur.fetchall()]
        try:
            # --- Vertragsarten: Neu, Umbenennen, Löschen über die Knöpfe
            dlg = sdm.StammdatenDialog(ctx.stammdaten)
            seite = dlg.seite("Vertragsarten")
            with mock.patch.object(sdm.QInputDialog, "getText", return_value=("UI Klick Art", True)) as eingabe:
                seite.btn_neu.click()
            eingabe.assert_called_once()
            self.assertIn("UI_KLICK_ART", ctx.vertragsarten.bezeichnungen())
            self.assertEqual(seite.ausgewaehlt()["code"], "UI_KLICK_ART")
            with mock.patch.object(sdm.QInputDialog, "getText", return_value=("UI Klick Art 2", True)) as eingabe:
                seite.btn_umbenennen.click()
            eingabe.assert_called_once()
            self.assertEqual(ctx.vertragsarten.bezeichnungen()["UI_KLICK_ART"], "UI Klick Art 2")
            with mock.patch.object(sdm.QMessageBox, "question", return_value=sdm.QMessageBox.No) as frage:
                seite.btn_loeschen.click()
            frage.assert_called_once()
            self.assertIn("UI_KLICK_ART", ctx.vertragsarten.bezeichnungen())
            with mock.patch.object(sdm.QMessageBox, "question", return_value=sdm.QMessageBox.Yes):
                seite.btn_loeschen.click()
            self.assertNotIn("UI_KLICK_ART", ctx.vertragsarten.bezeichnungen())

            # --- Vertragsvorlagen: Löschen fragt nach
            vid = ctx.vertragstext.vorlage_speichern({"bezeichnung": "UI Klick Vorlage", "abschnitte": [
                {"titel": "A", "abschnitt_typ": "SONSTIGES"}]})
            vseite = dlg.seite("Vertragsvorlagen")
            vseite.laden()
            vseite.markieren(vid)
            with mock.patch.object(vsd.QMessageBox, "question", return_value=vsd.QMessageBox.No) as frage:
                vseite.btn_loeschen.click()
            frage.assert_called_once()
            self.assertIn(vid, [v["id"] for v in ctx.vertragstext.liste_vorlagen(nur_aktive=False)])
            dlg.close()

            # --- Editor: „Bild …“ öffnet die Dateiauswahl; „Tabelle …“ fragt Zeilen/Spalten ab
            ed = te.TextEditor()
            bild_akt = next(a for a in ed.leiste2.actions() if a.text() == "Bild …")
            with tempfile.TemporaryDirectory() as tmp:
                pfad = Path(tmp) / "k.png"
                bild = QImage(50, 20, QImage.Format_RGB32)
                bild.fill(QColor(255, 0, 0))
                bild.save(str(pfad))
                with mock.patch.object(te.QFileDialog, "getOpenFileName", return_value=(str(pfad), "")) as wahl:
                    bild_akt.trigger()
            wahl.assert_called_once()
            self.assertIn("data:image/png;base64", ed.html())
            tab_akt = next(a for a in ed.leiste2.actions() if a.text() == "Tabelle …")
            with mock.patch.object(te.QDialog, "exec_", return_value=te.QDialog.Accepted) as tab_dlg:
                tab_akt.trigger()
            tab_dlg.assert_called_once()

            # --- Vertragstext: „Entfernen“ fragt nach
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIKL-P', 'Klick') "
                            "RETURNING id;")
                partei = cur.fetchone()["id"]
                cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                            "VALUES ('UIKL-1', %s, '2026-01-01') RETURNING id;", (partei,))
                vertrag_id = cur.fetchone()["id"]
            try:
                v = next(x for x in ctx.repo.list_vertraege() if x["id"] == vertrag_id)
                vtdlg = vtd.VertragstextDialog(ctx, v)
                vtdlg.cb_vorlage.setCurrentIndex(max(0, vtdlg.cb_vorlage.findData(vid)))
                vtdlg.entwurf_erstellen()
                vtdlg.abschnitt_hinzufuegen("Zusatz")
                with mock.patch.object(vtd.QMessageBox, "question", return_value=vtd.QMessageBox.No) as frage:
                    vtdlg.btn_entfernen.click()
                frage.assert_called_once()
                self.assertIn("Zusatz", [a["titel"] for a in vtdlg.inhalt["abschnitte"]])
                vtdlg.geaendert = False
                vtdlg._text_neu = False
                vtdlg.close()
            finally:
                with ctx.db.get_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vertrag_id,))
                    cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.vertragsvorlage WHERE NOT (id = ANY(%s));", (vorher_v,))
                cur.execute("DELETE FROM pacht.vertragsart_katalog WHERE code = 'UI_KLICK_ART';")

    def test_50_nutzungsarten_stammdaten_und_vorschlag_issue_165(self):
        """Seite „Nutzungsarten“ (echte Klicks): eigene anlegen, bearbeiten, deaktivieren, löschen mit Rückfrage; ALKIS
        nicht löschbar. „Fläche hinzufügen“ schlägt die Nutzungsart aus ALKIS vor, bis von Hand gewählt wird."""
        from unittest import mock

        from qgis_plugin.kommunal_pacht.ui import stammdaten_dialog as sdm

        ctx = self.ctrl.ctx
        ctx.nutzungsarten.ensure_schema()
        try:
            dlg = sdm.StammdatenDialog(ctx.stammdaten)
            titel = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
            self.assertLess(titel.index("Nutzungsarten"), titel.index("Pachtflächen"))
            seite = dlg.seite("Nutzungsarten")
            zeilen = {seite.tbl.item(r, 1).text(): r for r in range(seite.tbl.rowCount())}
            self.assertEqual(seite.tbl.item(zeilen["GRUENLAND"], 2).text(), "ALKIS: Landwirtschaft 1020")
            self.assertEqual(seite.tbl.item(zeilen["WALD"], 2).text(), "ALKIS: Wald")
            seite.markieren("ACKER")
            self.assertFalse(seite.btn_loeschen.isEnabled())

            def ausfuellen(bez, preis, ueberlagernd=False):
                def exec_(d):
                    d.ed_bezeichnung.setText(bez)
                    d.sp_preis.setValue(preis)
                    d.chk_ueberlagernd.setChecked(ueberlagernd)
                    return sdm.QDialog.Accepted
                return exec_

            with mock.patch.object(sdm.NutzungsartDialog, "exec_", ausfuellen("UI 165 Jagdbezirk", 12, True)):
                seite.btn_neu.click()
            n = next(x for x in ctx.nutzungsarten.liste() if x["code"] == "UI_165_JAGDBEZIRK")
            self.assertEqual((n["quelle"], n["ueberlagernd"], float(n["standard_preis_ha"])), ("EIGEN", True, 12.0))
            self.assertEqual(seite.ausgewaehlt()["code"], "UI_165_JAGDBEZIRK")
            with mock.patch.object(sdm.NutzungsartDialog, "exec_", ausfuellen("UI 165 Jagd", 15, True)):
                seite.btn_bearbeiten.click()
            self.assertEqual(next(x for x in ctx.nutzungsarten.liste() if x["code"] == "UI_165_JAGDBEZIRK")["bezeichnung"],
                             "UI 165 Jagd")
            seite.btn_aktiv.click()
            self.assertFalse(next(x for x in ctx.nutzungsarten.liste() if x["code"] == "UI_165_JAGDBEZIRK")["aktiv"])
            self.assertEqual(seite.btn_aktiv.text(), "Aktivieren")
            with mock.patch.object(sdm.QMessageBox, "question", return_value=sdm.QMessageBox.No) as frage:
                seite.btn_loeschen.click()
            frage.assert_called_once()
            self.assertIn("UI_165_JAGDBEZIRK", [x["code"] for x in ctx.nutzungsarten.liste()])
            with mock.patch.object(sdm.QMessageBox, "question", return_value=sdm.QMessageBox.Yes):
                seite.btn_loeschen.click()
            self.assertNotIn("UI_165_JAGDBEZIRK", [x["code"] for x in ctx.nutzungsarten.liste()])
            dlg.close()

            # Vorschlag in „Fläche hinzufügen“ (ganze Flurstücke): Flurstück überwiegend Grünland
            with ctx.db.get_cursor() as cur:
                cur.execute("""
                    SELECT f.gml_id FROM public.ax_flurstueck f
                    JOIN public.ax_landwirtschaft l ON l.endet IS NULL AND l.vegetationsmerkmal = 1020
                        AND ST_Intersects(l.wkb_geometry, f.wkb_geometry)
                    WHERE f.endet IS NULL AND ST_Area(ST_Intersection(l.wkb_geometry, f.wkb_geometry)) > 0.9 * ST_Area(f.wkb_geometry)
                    ORDER BY f.gml_id LIMIT 1;""")
                r = cur.fetchone()
            if r:
                from qgis_plugin.kommunal_pacht.ui.teilflaeche_wizard import TeilflaecheWizardDialog

                gruen = next(x for x in ctx.nutzungsarten.liste() if x["code"] == "GRUENLAND")
                lm = ctx.layer_manager
                if lm.get_layer(lm.LAYER_ALKIS_AKTUELL) is None:
                    lm.load_all_layers()
                alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
                alkis.selectByExpression(f"\"gml_id\" = '{r['gml_id']}'")  # vorher in der Karte ausgewählt
                wiz = TeilflaecheWizardDialog(self.iface, ctx.repo, lm, ctx.repo.list_vertraege()[0])
                alkis.removeSelection()
                item = next(wiz.lst_flurstuecke.item(i) for i in range(wiz.lst_flurstuecke.count())
                            if wiz.lst_flurstuecke.item(i).data(Qt.UserRole)["gml_id"] == r["gml_id"])
                item.setCheckState(Qt.Checked)
                self.assertEqual(wiz.cb_nutzungsart.currentData()["code"], "GRUENLAND")
                self.assertIn(gruen["bezeichnung"], wiz.lbl_vorschlag.text())
                # von Hand gewählt: kein Überschreiben mehr
                wiz.cb_nutzungsart.setCurrentIndex(0)
                wiz.cb_nutzungsart.activated.emit(0)
                item.setCheckState(Qt.Unchecked)
                item.setCheckState(Qt.Checked)
                self.assertNotEqual(wiz.cb_nutzungsart.currentData()["code"], "GRUENLAND")
                wiz.close()
        finally:
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM pacht.nutzungsart_katalog WHERE code LIKE 'UI_165%%';")

    def test_51_raeumliche_abfrage_issue_168(self):
        """Dialog „Räumliche Abfrage“ mit einem Gebietslayer in WGS 84: teilweise darin, nur ausgewählte Objekte,
        Abstand; Karte, Vertrag öffnen, Vertragsliste filtern und aufheben, Export."""
        import tempfile
        from pathlib import Path
        from unittest import mock

        from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsGeometry,
                               QgsProject, QgsVectorLayer)

        from qgis_plugin.kommunal_pacht.ui import raeumliche_abfrage_dialog as rad

        ctx = self.ctrl.ctx
        lm = ctx.layer_manager
        if lm.get_layer(lm.LAYER_PACHT_FLAECHEN) is None:
            lm.load_all_layers()
        # fern der übrigen Verträge: der Filter auf die Treffer muss die Vertragsliste sichtbar verkleinern
        gml = testdatenbank.FERNES_FLURSTUECK
        fs = QgsGeometry.fromWkt(ctx.repo.flurstueck_umrisse_wkt([gml])[0])
        mitte = fs.centroid().asPoint()
        with ctx.db.get_cursor(commit=True) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma) VALUES ('UIRA-P', 'Raum') RETURNING id;")
            partei = cur.fetchone()["id"]
            cur.execute("INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn) "
                        "VALUES ('UIRA-168', %s, '2024-01-01') RETURNING id;", (partei,))
            vid = cur.fetchone()["id"]
        # Gebietslayer in WGS 84: „Schutzgebiet Nord“ über der Flurstücksmitte, „Schutzgebiet Fern“ 300 m östlich
        nach_wgs = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:25832"),
                                          QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        gebiet = QgsVectorLayer("Polygon?crs=EPSG:4326&field=name:string", "UI Schutzgebiete", "memory")
        bb = fs.boundingBox()
        rechts = bb.xMaximum()
        for name, wkt in (
            ("Schutzgebiet Nord", f"POLYGON(({mitte.x()} {mitte.y()},{rechts + 50} {mitte.y()},{rechts + 50} "
                                  f"{bb.yMaximum() + 50},{mitte.x()} {bb.yMaximum() + 50},{mitte.x()} {mitte.y()}))"),
            ("Schutzgebiet Fern", f"POLYGON(({rechts + 300} {bb.yMinimum()},{rechts + 400} {bb.yMinimum()},"
                                  f"{rechts + 400} {bb.yMaximum()},{rechts + 300} {bb.yMaximum()},{rechts + 300} {bb.yMinimum()}))"),
        ):
            g = QgsGeometry.fromWkt(wkt)
            g.transform(nach_wgs)
            f = QgsFeature(gebiet.fields())
            f["name"] = name
            f.setGeometry(g)
            gebiet.dataProvider().addFeatures([f])
        QgsProject.instance().addMapLayer(gebiet, False)
        try:
            los_id = ctx.repo.create_pacht_flaeche_from_alkis(vid, "UIRA Los", "ACKER", 300.0, [gml])
            dlg = self.ctrl.open_raeumliche_abfrage()
            self.assertIs(self.ctrl.open_raeumliche_abfrage(), dlg)  # zweiter Aufruf: derselbe Dialog
            self.assertFalse(dlg.btn_export.isEnabled())
            dlg.cb_layer.setLayer(gebiet)
            self.assertEqual(dlg.cb_feld.currentField(), "name")
            self.assertFalse(dlg.chk_auswahl.isEnabled())

            def unsere(treffer):
                return [x for x in treffer if x.los["pacht_flaeche_id"] == los_id]

            # ganz oder teilweise darin: Anteil etwa ein Viertel, Gebiet „Nord“
            t = unsere(dlg.abfragen())
            self.assertEqual(len(t), 1)
            self.assertEqual(t[0].gebiete, ["Schutzgebiet Nord"])
            self.assertTrue(10 < t[0].anteil < 50, t[0].anteil)
            self.assertIn("ganz oder teilweise in „UI Schutzgebiete“", dlg.lbl_summe.text())
            # Mindestanteil 60 %: nicht mehr dabei; vollständig: nicht dabei
            dlg.chk_anteil.setChecked(True)
            dlg.sp_anteil.setValue(60)
            self.assertEqual(unsere(dlg.abfragen()), [])
            dlg.chk_anteil.setChecked(False)
            dlg.rb_voll.setChecked(True)
            self.assertEqual(unsere(dlg.abfragen()), [])
            # nur ausgewähltes Objekt „Fern“: erst mit Abstand 500 m dabei, Abstand ca. 300 m
            fern = next(f.id() for f in gebiet.getFeatures() if f["name"] == "Schutzgebiet Fern")
            gebiet.selectByIds([fern])
            self.assertTrue(dlg.chk_auswahl.isEnabled())
            self.assertIn("(1)", dlg.chk_auswahl.text())
            dlg.chk_auswahl.setChecked(True)
            dlg.rb_schneidet.setChecked(True)
            self.assertEqual(unsere(dlg.abfragen()), [])
            dlg.rb_abstand.setChecked(True)
            dlg.sp_abstand.setValue(500)
            t = unsere(dlg.abfragen())
            self.assertEqual(len(t), 1)
            self.assertAlmostEqual(t[0].abstand_m, 300, delta=5)
            self.assertEqual(t[0].gebiete, ["Schutzgebiet Fern"])
            dlg.sp_abstand.setValue(200)
            self.assertEqual(unsere(dlg.abfragen()), [])
            dlg.sp_abstand.setValue(500)
            dlg.abfragen()
            # Karte, Vertrag öffnen
            zeile = dlg.tbl.find_row(lambda x: x and x.los["pacht_flaeche_id"] == los_id)
            dlg.tbl.select_and_show(zeile)
            pacht = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
            self.assertIn(los_id, [f["id"] for f in pacht.selectedFeatures()])
            empfangen = []
            ctx.show_vertrag_requested.connect(lambda v, f: empfangen.append((v, f)))
            dlg.vertrag_oeffnen()
            self.assertIn((vid, los_id), empfangen)
            self.assertGreaterEqual(dlg.in_karte_auswaehlen(alle=True, zoomen=False), 1)
            # Vertragsliste filtern und aufheben
            panel = self.ctrl.navigator.tabs.panel("vertraege")
            ids = dlg.vertragsliste_filtern()
            self.assertIn(vid, ids)
            self.assertTrue(panel.w_id_filter.isVisibleTo(panel))
            self.assertIn("UI Schutzgebiete", panel.lbl_id_filter.text())
            self.assertEqual({panel.table.item(r, 0).data(Qt.UserRole)["id"] for r in range(panel.table.rowCount())}, ids)
            panel.btn_id_filter.click()
            self.assertIsNone(panel.id_filter)
            self.assertGreater(panel.table.rowCount(), len(ids))
            # Export
            with tempfile.TemporaryDirectory() as tmp:
                ziel = dlg.exportieren(str(Path(tmp) / "abfrage"))
                self.assertEqual(ziel.suffix, ".xlsx")
                self.assertTrue(ziel.exists())
                ziel = dlg.exportieren(str(Path(tmp) / "abfrage.csv"))
                self.assertIn("UIRA-168", ziel.read_text(encoding="utf-8-sig"))
            dlg.close()
            pacht.removeSelection()
        finally:
            QgsProject.instance().removeMapLayer(gebiet.id())
            with ctx.db.get_cursor(commit=True) as cur:
                cur.execute("SELECT set_config('pacht.protokoll', 'aus', true), set_config('pacht.gliederung', 'aus', true);")
                cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (vid,))
                cur.execute("DELETE FROM pacht.partei WHERE id = %s;", (partei,))
                cur.execute("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", (gml,))
            lm.refresh_all_layers()
            self.ctrl.navigator.tabs.panel("vertraege").id_filter_aufheben()

    def test_52_platzhalter_einfuegen(self):
        """Platzhalter: Vorschlagsliste („<<“, „«“, Strg+Leertaste), Fenster mit Suche/Werten/Einfügen/Ziehen,
        Bereich Kopf-/Fußzeile, rote Markierung unbekannter bzw. unpassender Platzhalter."""
        from qgis.PyQt.QtCore import QEvent
        from qgis.PyQt.QtGui import QKeyEvent, QTextCharFormat
        from qgis.PyQt.QtTest import QTest
        from qgis.PyQt.QtWidgets import QApplication

        from qgis_plugin.kommunal_pacht.core import vertragstext_satz as vs
        from qgis_plugin.kommunal_pacht.ui import texteditor as te
        from qgis_plugin.kommunal_pacht.ui.platzhalter_auswahl import wert_anzeige

        # Kern: Suche, Zulässigkeit, Probleme
        self.assertEqual(vs.suche("jahresp")[0][0], "Vertrag.Jahrespacht")
        self.assertEqual(vs.suche("seite"), [])
        self.assertEqual([s for s, _t in vs.suche("seite", vs.BEREICH_KOPF_FUSS)], ["Seite.Nummer", "Seite.Anzahl"])
        self.assertEqual(vs.probleme_in("«Vertrag.Nummer» «Seite.Nummer» «Pächter.Nmae»"),
                         ["Seite.Nummer", "Pächter.Nmae"])
        self.assertEqual(vs.probleme_in("«Seite.Nummer»", vs.BEREICH_KOPF_FUSS), [])
        self.assertEqual(sum(len(e) for _g, e in vs.gruppen()), len(vs.PLATZHALTER))
        self.assertEqual(wert_anzeige("Bild.Logo", {"Bild.Logo": "<img src='x'>"}), "(Bild vorhanden)")
        self.assertEqual(wert_anzeige("Flurstücke.Tabelle", vs.MUSTERWERTE), "(Tabelle mit 2 Flurstücken)")

        ed = te.TextEditor(beispiel_werte=vs.MUSTERWERTE)
        ed.show()

        def tippe(text):
            for z in text:
                QApplication.sendEvent(ed.edit, QKeyEvent(QEvent.KeyPress, Qt.Key_Space if z == " " else 0,
                                                          Qt.NoModifier, z))

        try:
            v = ed.edit.vorschlag
            # „<<“ wird zu „«“ und öffnet die Vorschlagsliste, Weitertippen filtert, Enter setzt ein
            QTest.keyClicks(ed.edit, "Herr <<")
            self.assertEqual(ed.edit.toPlainText(), "Herr «")
            self.assertTrue(v.aktiv)
            tippe("pächter ort")
            self.assertEqual(v.modell.item(0).data(Qt.UserRole + 1), "Pächter.Ort")
            QTest.keyClick(ed.edit, Qt.Key_Return)
            self.assertEqual(ed.edit.toPlainText(), "Herr «Pächter.Ort»")
            self.assertFalse(v.aktiv)
            # Strg+Leertaste ohne „«“, Tab übernimmt
            QTest.keyClicks(ed.edit, " ")
            QTest.keyClick(ed.edit, Qt.Key_Space, Qt.ControlModifier)
            QTest.keyClicks(ed.edit, "jahresp")
            QTest.keyClick(ed.edit, Qt.Key_Tab)
            self.assertEqual(ed.edit.toPlainText(), "Herr «Pächter.Ort» «Vertrag.Jahrespacht»")
            # „«“ startet; Esc bricht ab, Text bleibt
            tippe(" «")
            self.assertTrue(v.aktiv)
            QTest.keyClick(ed.edit, Qt.Key_Escape)
            self.assertFalse(v.aktiv)
            self.assertTrue(ed.edit.toPlainText().endswith(" «"))
            # Seitenzahl wird im Vertragstext nicht vorgeschlagen
            ed.edit.clear()
            tippe("«seite")
            self.assertEqual(v.modell.rowCount(), 0)
            QTest.keyClick(ed.edit, Qt.Key_Escape)

            # Fenster: Werte als Beispiel, Suche wählt den ersten Treffer, Einfügen an der Schreibmarke
            ed.edit.clear()
            f = ed.platzhalter_fenster()
            self.assertIs(ed.platzhalter_fenster(), f)
            self.assertEqual(f.baum.headerItem().text(2), "Beispiel")
            f.ed_suche.setText("vertrag nummer")
            self.assertEqual(f.baum.schluessel(), "Vertrag.Nummer")
            f.btn_einfuegen.click()
            self.assertEqual(ed.edit.toPlainText(), "«Vertrag.Nummer»")
            f.ed_suche.setText("seite")  # nur ausgegraute Treffer -> nichts auswählbar
            self.assertIsNone(f.baum.schluessel())
            self.assertFalse(f.btn_einfuegen.isEnabled())
            self.assertFalse(f.einfuegen("Seite.Nummer"))
            f.ed_suche.clear()
            it = f.baum.findItems("«Pächter.Ort»", Qt.MatchExactly | Qt.MatchRecursive)[0]
            self.assertEqual(it.text(2), "12345 Musterdorf")
            self.assertEqual(f.baum.mimeData([it]).text(), "«Pächter.Ort»")  # Ziehen liefert den Platzhalter
            f.close()

            # Rot markiert: unbekannt und Seitenzahl im Vertragstext; in der Kopfzeile ist die Seitenzahl korrekt
            ed.edit.setPlainText("«Seite.Nummer» «Vertrag.Nummer» «Pächter.Nmae»")
            formate = {r.start: r.format.underlineStyle()
                       for r in ed.edit.document().firstBlock().layout().formats()}
            self.assertEqual(formate[0], QTextCharFormat.WaveUnderline)
            self.assertNotEqual(formate[15], QTextCharFormat.WaveUnderline)
            self.assertEqual(formate[32], QTextCharFormat.WaveUnderline)
        finally:
            ed.close()

        kopf = te.TextEditor(kompakt=True, bereich=vs.BEREICH_KOPF_FUSS, beispiel_werte=vs.MUSTERWERTE)
        kopf.edit.setPlainText("Seite «Seite.Nummer» von «Seite.Anzahl»")
        formate = [r.format.underlineStyle() for r in kopf.edit.document().firstBlock().layout().formats()]
        self.assertNotIn(QTextCharFormat.WaveUnderline, formate)
        f = kopf.platzhalter_fenster()
        f.ed_suche.setText("seite")
        self.assertEqual(f.baum.schluessel(), "Seite.Nummer")
        menue = kopf.btn_platzhalter.menu()
        seite = next(a.menu() for a in menue.actions() if a.text() == "Seite")
        self.assertTrue(all(a.isEnabled() for a in seite.actions()))
        f.close()
        kopf.close()

    def test_10_registry_is_extensible(self):
        from qgis_plugin.kommunal_pacht.ui.framework import TARGET_DETAIL, BasePanel, panels_for, register_panel

        class DemoPanel(BasePanel):
            panel_id = "demo"
            title = "Demo"
            order = 999

        register_panel(TARGET_DETAIL, DemoPanel)
        self.assertIs(panels_for(TARGET_DETAIL)[-1], DemoPanel)


if __name__ == "__main__":
    unittest.main()

