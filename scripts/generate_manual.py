#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Erzeugt die Screenshots der Bedienungsanleitung: aktuelle Oberfläche der Fachschale (Hauptfenster,
Navigator-Tabs, Detail-Tabs, Werkzeugleiste, Menü, Dialoge, Karten, Lageplan) nach kern/docs/bilder/ (Bilder des Handbuchs, Kapitel 5 der Dokumentation im Kern).
Die Bedienungsanleitung wird im Plugin als Hilfe angezeigt (Issue #121); ein PDF gibt es nicht mehr.

Datenschutz: Läuft ausschließlich gegen den anonymisierten Demobestand „Musterstadt“
(kern/pachtkern/schema/demo/06_seed_demo_data.sql) und bricht ab, wenn andere Katasterdaten verbunden sind.
Aufruf über `make handbuch` – startet dafür einen temporären Demo-Container (Port 55433)
und entfernt ihn danach wieder. Direkt: POSTGRES_PORT=<Demo-Port> python3 scripts/generate_manual.py
"""

import os
from pathlib import Path
import sys
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from qgis.PyQt.QtCore import QCoreApplication, QSettings, QSize, Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage, QPainter  # noqa: E402
from qgis.PyQt.QtSvg import QSvgRenderer  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow, QToolBar  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsProject,
    QgsRectangle,
)
from qgis.gui import QgsMapCanvas  # noqa: E402

SCREENSHOTS = ROOT_DIR / "kern" / "docs" / "bilder"
DEMO_GEMARKUNG = "Musterstadt"
BEISPIEL_VERTRAG = "PV-2024-001"


# ---------------------------------------------------------------------------
# QGIS-Umgebung ohne QGIS-Oberfläche
# ---------------------------------------------------------------------------
#: frei erfundenes Querformat-Logo für die Handbuch-Bilder (Wappenschild + Schriftzug)
DEMO_LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 80">'
    '<path d="M8 6 h52 v34 c0 20 -14 30 -26 36 c-12 -6 -26 -16 -26 -36 z" fill="#1e5631" stroke="#0b2a17" '
    'stroke-width="3"/>'
    '<path d="M20 22 h28 v10 h-28 z M29 14 h10 v40 h-10 z" fill="#f4d03f"/>'
    '<text x="74" y="36" font-family="Sans-Serif" font-size="22" font-weight="bold" fill="#1e5631">Gemeinde</text>'
    '<text x="74" y="64" font-family="Sans-Serif" font-size="22" fill="#1e5631">Musterstadt</text>'
    '</svg>'
).encode("utf-8")


class DummyMessageBar:
    def pushSuccess(self, *_):
        pass

    pushInfo = pushWarning = pushCritical = pushSuccess


class DummyIface:
    def __init__(self, main_window: QMainWindow, canvas: QgsMapCanvas):
        self._mw, self._canvas, self._bar = main_window, canvas, DummyMessageBar()

    def mainWindow(self):
        return self._mw

    def mapCanvas(self):
        return self._canvas

    def messageBar(self):
        return self._bar

    def activeLayer(self):
        return None

    def addToolBar(self, name):
        tb = QToolBar(name, self._mw)
        self._mw.addToolBar(tb)
        return tb

    def addDockWidget(self, area, dock):
        self._mw.addDockWidget(area, dock)

    def removeDockWidget(self, dock):
        self._mw.removeDockWidget(dock)


def pruefe_demobestand(db) -> None:
    """Screenshots nur aus dem anonymisierten Demobestand – niemals aus echten Katasterdaten."""
    with db.get_cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FILTER (WHERE bezeichnung ILIKE %s) AS demo, COUNT(*) AS alle FROM public.ax_gemarkung;",
            (f"%{DEMO_GEMARKUNG}%",),
        )
        r = cur.fetchone()
    if not r["demo"] or r["demo"] != r["alle"]:
        raise SystemExit(
            f"Abbruch: Verbunden mit {db.config.host}:{db.config.port} – das ist nicht (nur) der Demobestand "
            f"„{DEMO_GEMARKUNG}“. Screenshots dürfen keine echten Daten enthalten. Bitte `make handbuch` verwenden."
        )


def warte(app, canvas=None):
    for _ in range(5):
        app.processEvents()
    if canvas is not None:
        canvas.refreshAllLayers()
        canvas.waitWhileRendering()
        app.processEvents()


def render_map_to_image(layers: list, extent: QgsRectangle, width: int = 1280, height: int = 760) -> QImage:
    settings = QgsMapSettings()
    settings.setLayers(layers)
    settings.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:25832"))
    settings.setBackgroundColor(QColor(250, 250, 248))
    settings.setOutputSize(QSize(width, height))
    settings.setOutputDpi(120)
    padded = QgsRectangle(extent)
    padded.scale(1.30)
    settings.setExtent(padded)
    job = QgsMapRendererParallelJob(settings)
    job.start()
    job.waitForFinished()
    return job.renderedImage()


def svg_to_png(svg: bytes, ziel: Path, breite: int = 1400):
    r = QSvgRenderer(svg)
    size = r.defaultSize()
    img = QImage(breite, int(breite * size.height() / size.width()), QImage.Format_ARGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    r.render(p)
    p.end()
    img.save(str(ziel))


#: Text des Demo-Vertragsscans (passend zu PV-2025-002 im Demobestand, PDF mit Textebene)
DEMO_SCAN_TEXT = """Landpachtvertrag
Vertrags-Nr.: PV-2025-002
Az.: AZ-23.4-2025-02

zwischen

der Stadt Musterstadt, vertreten durch das Liegenschaftsamt,
Rathausplatz 1, 48143 Musterstadt
- nachstehend „Verpächter“ genannt -

und

Frau Katharina Brinkmann, Ökohof Brinkmann
Mühlenweg 8
48145 Musterstadt
- nachstehend „Pächter“ genannt -

§ 1 Pachtgegenstand
Verpachtet wird eine Teilfläche des Flurstücks Nr. 102 der Gemarkung Musterstadt-Nord, Flur 3,
in Größe von ca. 1,6 ha. Die Fläche wird als extensives Grünland (Uferwiese) genutzt.

§ 2 Pachtzeit
Das Pachtverhältnis beginnt am 01.10.2025 und endet am 30.09.2035.
Es verlängert sich jeweils um ein weiteres Jahr, wenn es nicht gekündigt wird.
Die Kündigungsfrist beträgt zwölf Monate zum Ende des Pachtjahres.

§ 3 Pachtzins
Der Pachtzins beträgt 120,00 EUR je ha und ist jährlich im Voraus am 01.10. zu zahlen.

§ 4 Besondere Vereinbarungen
Mahd erst ab 15. Juni, keine Düngung, kein Einsatz von Pflanzenschutzmitteln.

Musterstadt, den 15.09.2025

_____________________          _____________________
(Verpächter)                   (Pächter)
"""

MINI_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj "
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


# ---------------------------------------------------------------------------
# Screenshots
# ---------------------------------------------------------------------------
def richte_demoszenario_ein(ctx):
    """
    Zustand wie in Kapitel 7 beschrieben: Der Fall 103/1 ist bereits übernommen (steht im
    Revisions-Protokoll), Flurstück 101 wird per Simulation fortgeführt (offener Fall).
    """
    for k in ctx.repo.list_fortfuehrung_konflikte():
        ctx.repo.resolve_alkis_fortfuehrung(int(k["pacht_flaeche_id"]), "M. Muster",
                                            "Katasterfortführung per Assistent übernommen")
    sql = (ROOT_DIR / "db" / "queries" / "simulate_alkis_fortfuehrung.sql").read_text(encoding="utf-8")
    with ctx.db.get_cursor(commit=True) as cur:
        cur.execute(sql)
    ctx.layer_manager.refresh_all_layers()


def erzeuge_screenshots(app):
    from qgis_plugin.kommunal_pacht.core.lageplan import LageplanGenerator, lese_logo, speichere_logo, speichere_zusatzlayer
    from qgis_plugin.kommunal_pacht.ui.controller import PachtUiController
    from qgis_plugin.kommunal_pacht.ui.excel_import_dialog import ExcelImportDialog
    from qgis_plugin.kommunal_pacht.ui.fortfuehrung_dialog import FortfuehrungDialog
    from qgis_plugin.kommunal_pacht.ui.geopackage_transfer_dialog import GeoPackageTransferDialog
    from qgis_plugin.kommunal_pacht.ui.lageplan_dialog import LageplanDialog
    from qgis.PyQt.QtCore import QDate

    from qgis_plugin.kommunal_pacht.ui.sonstiges_dokument_dialog import SonstigesDokumentDialog
    from qgis_plugin.kommunal_pacht.ui.stammdaten_dialog import StammdatenDialog
    from qgis_plugin.kommunal_pacht.ui.teilflaeche_wizard import TeilflaecheWizardDialog
    from qgis_plugin.kommunal_pacht.ui.gliederung_dialog import GliederungDialog
    from pachtkern import gliederung as gl
    from qgis.core import QgsGeometry
    from qgis_plugin.kommunal_pacht.ui.vertrag_dialog import ParteiDialog, VertragDialog
    from qgis_plugin.kommunal_pacht.ui.vertragsscan_dialog import VertragsscanDialog
    from qgis_plugin.kommunal_pacht.ui.zusammenfuehrung_dialog import ZusammenfuehrungDialog
    from tests.vertragsscan_pdf import erzeuge_pdf

    from qgis_plugin.kommunal_pacht.core.db import DatabaseManager

    pruefe_demobestand(DatabaseManager())  # vor jeder Änderung an kern/docs/bilder/
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    for alt in SCREENSHOTS.glob("*.png"):
        alt.unlink()

    def speichern(bild, name: str):
        bild.save(str(SCREENSHOTS / name))
        print(f"  {name}")

    mw = QMainWindow()
    mw.setWindowTitle("QGIS – Kommunale Pachtverwaltung (Demobestand Musterstadt-Nord, EPSG:25832)")
    canvas = QgsMapCanvas(mw)
    canvas.setCanvasColor(QColor(250, 250, 248))
    mw.setCentralWidget(canvas)
    mw.resize(1600, 980)
    iface = DummyIface(mw, canvas)

    ctrl = PachtUiController(iface, mw)
    ctrl.init_gui()
    ctx = ctrl.ctx
    ctrl.toggle_navigator(True)
    ok, msg = ctx.layer_manager.load_all_layers()
    if not ok:
        raise RuntimeError(msg)
    richte_demoszenario_ein(ctx)
    lm = ctx.layer_manager
    projekt_layer = [l for l in QgsProject.instance().layerTreeRoot().layerOrder()]
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:25832"))
    canvas.setLayers(projekt_layer)
    ausdehnung = QgsRectangle(lm.get_layer(lm.LAYER_ALKIS_AKTUELL).extent())
    ausdehnung.scale(1.15)
    canvas.setExtent(ausdehnung)
    mw.show()
    warte(app, canvas)

    # Demo-Dokumente: Lageplan zum Beispielvertrag, Vertragsscan zu einem weiteren Vertrag
    vertraege = {v["vertragsnummer"]: v for v in ctx.repo.list_vertraege()}
    beispiel = vertraege[BEISPIEL_VERTRAG]
    ersteller_id = ctx.stammdaten.save_ersteller({"name": "M. Muster", "dienststelle": "Liegenschaftsamt",
                                                  "ist_standard": True})
    ersteller = next(e for e in ctx.stammdaten.list_ersteller() if e["id"] == ersteller_id)
    speichere_zusatzlayer(ctx.stammdaten, [lm.LAYER_PACHT_FLAECHEN])
    # Beispiel-Logo (frei erfunden) für Schriftfeld und Stammdaten-Seite (Issue #132)
    speichere_logo(ctx.stammdaten, {"name": "logo_musterstadt.svg", "endung": "svg", "daten": DEMO_LOGO_SVG})
    plan = LageplanGenerator(ctx.db, ctx.dokumente, QgsProject.instance(), [lm.get_layer(lm.LAYER_PACHT_FLAECHEN)],
                             lese_logo(ctx.stammdaten))
    blaetter = plan.erzeuge(beispiel, ersteller)
    svg_to_png(blaetter[0]["inhalt"], SCREENSHOTS / "13_lageplan.png")
    print("  13_lageplan.png")
    andere = next(nr for nr in vertraege if nr != BEISPIEL_VERTRAG)
    ctx.dokumente.add_version(vertraege[andere]["id"], "VERTRAG_SCAN",
                              {"titel": f"Pachtvertrag (Scan) {andere}", "dateiname": "vertragsscan.pdf",
                               "mime_type": "application/pdf", "inhalt": MINI_PDF})
    ctx.data_changed.emit()

    # Hauptfenster mit ausgewähltem Vertrag
    ctx.show_vertrag_requested.emit(int(beispiel["id"]), None)
    ctrl.navigator.tabs.show_panel("vertraege")
    ctrl.detail.tabs.show_panel("flaechen")
    warte(app, canvas)
    speichern(mw.grab(), "01_qgis_hauptansicht.png")
    speichern(ctrl.toolbar.grab(), "14_werkzeugleiste.png")

    # Kapitel 3.3: Menü „Pachtverwaltung“ mit geöffnetem Untermenü „Verträge“ (zwei Ebenen nebeneinander)
    from qgis.PyQt.QtGui import QPainter as _QPainter, QPixmap as _QPixmap

    oben = ctrl.menu
    unter = next(a.menu() for a in oben.actions() if a.menu() and a.text() == "Verträge")
    oben.setActiveAction(next(a for a in oben.actions() if a.menu() is unter))
    bilder = []
    for m in (oben, unter):
        m.ensurePolished()
        m.adjustSize()
        bilder.append(m.grab())
    zeile = next(i for i, a in enumerate(oben.actions()) if a.menu() is unter)
    versatz = oben.actionGeometry(oben.actions()[zeile]).top()
    gesamt = _QPixmap(bilder[0].width() + bilder[1].width() - 4,
                      max(bilder[0].height(), versatz + bilder[1].height()))
    gesamt.fill(Qt.white)
    maler = _QPainter(gesamt)
    maler.drawPixmap(0, 0, bilder[0])
    maler.drawPixmap(bilder[0].width() - 4, versatz, bilder[1])
    maler.end()
    speichern(gesamt, "42_menue_pachtverwaltung.png")

    # Detail-Tabs; am Beispielvertrag zusätzlich ein sonstiges Dokument (Kapitel 9.5)
    import tempfile
    from datetime import date

    with tempfile.TemporaryDirectory(prefix="handbuch_dok_") as tmp:
        brief = Path(tmp) / "Kuendigung_PV-2024-001.pdf"
        brief.write_bytes(MINI_PDF)
        ctx.dokumente.add_sonstiges(int(beispiel["id"]), brief, "Kündigung zum 30.09.2027", date(2026, 3, 12),
                                    "per Einschreiben")
    # Aufgaben (Kapitel 4.4): zwei am Beispielvertrag – eine bald fällige (erscheint im Tab Aufgaben), eine
    # relative –, dazu eine freie Aufgabe ohne Termin
    from datetime import timedelta

    ctx.aufgaben.speichern({"vertrag_id": int(beispiel["id"]), "titel": "Pachtzins prüfen", "kategorie": "Pachtzins",
                            "faellig_am": date.today() + timedelta(days=7), "vorlauf_tage": 14,
                            "wiederholung": "JAEHRLICH", "zustaendig": "M. Muster"})
    if beispiel.get("pachtende"):
        ctx.aufgaben.speichern({"vertrag_id": int(beispiel["id"]), "titel": "Kündigungsfrist prüfen",
                                "kategorie": "Fristen", "bezug": "KUENDIGUNG", "versatz_monate": 2,
                                "vorlauf_tage": 30, "prioritaet": "HOCH"})
    begehung = ctx.aufgaben.speichern({"titel": "Flächenbegehung Musterstadt-Nord", "kategorie": "Kontrolle",
                                       "bezug": "OHNE", "zustaendig": "M. Muster", "status": "IN_ARBEIT",
                                       "beschreibung": "Grünlandflächen auf Umbruch und Zustand der Wege prüfen."})
    ctx.aufgaben.notiz_hinzufuegen(begehung, "Termin mit dem Pächter für Dienstag vereinbart.", "m.muster")
    ctrl.navigator.tabs.show_panel("vertraege")
    ctx.show_vertrag_requested.emit(int(beispiel["id"]), None)
    mw.resizeDocks([ctrl.detail], [320], Qt.Vertical)  # Platz für mehrere Tabellenzeilen
    for panel_id, name in (("uebersicht", "15_detail_uebersicht.png"), ("flaechen", "11_detail_pachtflaechen.png"),
                           ("dokumente", "12_detail_dokumente.png"), ("vertrag_aufgaben", "25_detail_aufgaben.png")):
        ctrl.detail.tabs.show_panel(panel_id)
        warte(app)
        speichern(ctrl.detail.grab(), name)

    # Navigator-Tabs
    for panel_id, name in (("vertraege", "02_navigator_vertraege.png"), ("paechter", "08_navigator_paechter.png")):
        ctrl.navigator.tabs.show_panel(panel_id)
        warte(app)
        speichern(ctrl.navigator.grab(), name)
    ctrl.navigator.tabs.show_panel("flurstuecke")
    flst = ctrl.navigator.tabs.panel("flurstuecke")
    QSettings().remove("kommunal_pacht/flurstueck_suche_verlauf")
    flst.suchen("102")
    warte(app)
    speichern(ctrl.navigator.grab(), "09_navigator_flurstuecke.png")
    lm.get_layer(lm.LAYER_ALKIS_AKTUELL).removeSelection()
    QSettings().remove("kommunal_pacht/flurstueck_suche_verlauf")
    # Tab zurücksetzen: die mehrzeilige Flurstücksinfo würde die übrigen Aufnahmen verschieben
    flst.cb_suche.setEditText("")
    flst.lbl_flst.setText("Noch kein Flurstück abgefragt.")
    flst._hinweis("")
    flst._suche = None
    flst._aktualisiere_vertraege()
    lm.apply_alkis_filter("")
    ctx.alkis_filter_changed.emit()
    ctrl.navigator.tabs.show_panel("aufgaben")
    aufgaben = ctrl.navigator.tabs.panel("aufgaben")
    aufgaben.refresh()
    aufgaben.sec_s.set_expanded(True)
    warte(app)
    speichern(ctrl.navigator.grab(), "10_navigator_aufgaben.png")

    # Karten (Kapitel 5 und 7)
    render_layers = [l for l in (lm.get_layer(lm.LAYER_FORTFUEHRUNG), lm.get_layer(lm.LAYER_PACHT_FLAECHEN),
                                 lm.get_layer(lm.LAYER_ALKIS_AKTUELL)) if l is not None]
    pacht = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
    pacht.selectByExpression('"los_bezeichnung" LIKE \'%102%\'')
    ext_teil = pacht.boundingBoxOfSelected()
    pacht.removeSelection()
    speichern(render_map_to_image(render_layers, ext_teil), "03_karte_teilflaechen_flst102.png")
    speichern(render_map_to_image(render_layers, lm.get_layer(lm.LAYER_ALKIS_AKTUELL).extent()),
              "05_karte_fortfuehrung_flst101.png")

    # Dialoge (Kapitel 4, 5, 7)
    dlg = VertragDialog(ctx.repo, vertrag_data=beispiel)
    dlg.resize(640, 560)
    dlg.show()
    warte(app)
    speichern(dlg.grab(), "04_dialog_vertrag_bearbeiten.png")
    dlg.close()

    dlg = TeilflaecheWizardDialog(iface, ctx.repo, lm, beispiel)
    dlg.resize(820, 640)
    dlg.rb_teil.setChecked(True)
    dlg.ed_fs_search.setText("102")
    if dlg.lst_flurstuecke.count() > 0:
        dlg.lst_flurstuecke.setCurrentRow(0)
    dlg.ed_bezeichnung.setText("Los 1c - Feldgehölz")
    dlg.show()
    warte(app)
    speichern(dlg.grab(), "06_dialog_teilflaechen_assistent.png")
    gml_102 = dlg._ziel_gml_ids()[0] if dlg._ziel_gml_ids() else None
    dlg.close()

    # Kapitel 5: Gliederung des Flurstücks 102 – in TF 1 ein Feldgehölz als unverpachtete Teilfläche (Issue #90)
    tf1 = next((t for t in ctx.gliederung.teilflaechen(gml_102) if t["bezeichnung"] == "TF 1"), None) if gml_102 else None
    if tf1 is not None:
        ausgang = QgsGeometry.fromWkt(tf1["wkt"])
        gehoelz = QgsGeometry.fromPointXY(ausgang.pointOnSurface().asPoint()).buffer(25, 8).intersection(ausgang)
        ctx.gliederung.schneiden(gml_102, tf1["id"], [
            {"wkt": gehoelz.asWkt(), "ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Feldgehölz"},
            {"wkt": ausgang.difference(gehoelz).asWkt(), "ziel": gl.BLEIBT}],
            {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 380}, bearbeiter="handbuch",
            grund="Feldgehölz ausgenommen")
        gdlg = GliederungDialog(ctx, gml_102)
        gdlg.markieren([t["id"] for t in gdlg.teile if t["bezeichnung"] == "Feldgehölz"])
        gdlg.resize(860, 330)
        gdlg.show()
        warte(app)
        speichern(gdlg.grab(), "26_dialog_gliederung.png")
        gdlg.close()

    dlg = FortfuehrungDialog(ctx.repo, lm)
    dlg.resize(1220, 640)
    dlg.show()
    warte(app)
    dlg.tbl_konflikte.resizeColumnsToContents()
    dlg.tbl_historie.resizeColumnsToContents()
    warte(app)
    speichern(dlg.grab(), "07_dialog_fortfuehrung_assistent.png")
    dlg.close()

    def dialog(dlg, name: str, breite: int = 0, hoehe: int = 0):
        if breite:
            dlg.resize(breite, hoehe)
        dlg.show()
        warte(app)
        speichern(dlg.grab(), name)
        dlg.close()

    # Kapitel 4.1: Pächter anlegen
    dlg = ParteiDialog(ctx.repo)
    dlg.ed_nr.setText("P-2026-004")
    dlg.ed_anrede.setText("Herr")
    dlg.ed_nachname.setText("Hof Lindenkamp")
    dlg.ed_vorname.setText("Bernd")
    dlg.ed_strasse.setText("Lindenweg 2")
    dlg.ed_plz.setText("48147")
    dialog(dlg, "16_dialog_paechter.png", 520, 470)

    # Kapitel 4.5: Vertrag vervielfältigen – drei Verträge mit je eigenem Pächter
    from qgis_plugin.kommunal_pacht.ui.vertrag_kopieren_dialog import VertragKopierenDialog

    with ctx.db.get_cursor() as cur:
        cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = %s;", (BEISPIEL_VERTRAG,))
        beispiel_id = cur.fetchone()["id"]
    dlg = VertragKopierenDialog(ctx, beispiel_id)
    dlg.rb_viele.setChecked(True)
    for r in range(dlg.tbl.rowCount()):
        dlg.tbl.cellWidget(r, 1).setCurrentIndex(min(r + 1, dlg.tbl.cellWidget(r, 1).count() - 1))
    dialog(dlg, "40_dialog_vertrag_kopieren.png", 760, 680)

    # Kapitel 4.6: Vertrag löschen – eine nicht benötigte Kopie ist löschbar, der Ursprung mit Flächen nicht
    from qgis_plugin.kommunal_pacht.ui.vertrag_loeschen_dialog import VertragLoeschenDialog

    with ctx.db.get_cursor() as cur:
        cur.execute("SELECT paechter_id FROM pacht.vertrag WHERE id = %s;", (beispiel_id,))
        beispiel_paechter = cur.fetchone()["paechter_id"]
    [klon_id] = ctx.vertrag_kopie.erstellen(beispiel_id, [{"vertragsnummer": f"{BEISPIEL_VERTRAG}-1",
                                                          "paechter_id": beispiel_paechter}])
    dlg = VertragLoeschenDialog(ctx, [beispiel_id, klon_id])
    dlg.ed_grund.setText("irrtümlich angelegt")
    dialog(dlg, "41_dialog_vertrag_loeschen.png", 1000, 330)
    with ctx.db.get_cursor(commit=True) as cur:
        cur.execute("DELETE FROM pacht.vertrag WHERE id = %s;", (klon_id,))

    # Kapitel 9.1: Stammdaten (Seite „Lageplan“)
    dlg = StammdatenDialog(ctx.stammdaten, start_seite="Lageplan")
    dialog(dlg, "17_dialog_stammdaten.png", 1020, 600)
    # Kapitel 9.1: Stammdaten, Seite „Namenserkennung“ mit eigenen Einträgen und Probetext
    dlg = StammdatenDialog(ctx.stammdaten, start_seite="Namenserkennung")
    seite_namen = dlg.seite("Namenserkennung")
    seite_namen.tabs.setCurrentIndex(2)
    seite_namen.listen["organisationen"].setzen(["Backhaus", "Dorfgemeinschaft"])
    seite_namen.probieren()
    dialog(dlg, "45_stammdaten_namenserkennung.png", 1020, 700)

    # Kapitel 9.2: Lageplan-Dialog
    ctx.show_vertrag_requested.emit(int(beispiel["id"]), None)
    dlg = LageplanDialog(ctx, beispiel, QgsProject.instance())
    dialog(dlg, "18_dialog_lageplan.png", 620, 330)

    # Kapitel 9.5: Dialog „Dokument hinzufügen“ (Pfad ohne Benutzerverzeichnis)
    dlg = SonstigesDokumentDialog(ctx.dokumente, beispiel)
    dlg.ed_datei.setText("/daten/eingang/Beschluss_GR_2025-14.pdf")
    dlg.cb_bezeichnung.setEditText("Beschluss GR 2025/14 – Verlängerung")
    dlg.de_datum.setDate(QDate(2025, 5, 2))
    dlg.ed_bemerkung.setPlainText("öffentliche Sitzung, Tagesordnungspunkt 7")
    dialog(dlg, "24_dialog_sonstiges_dokument.png", 600, 330)

    # Kapitel 9.4: Vertragsscan-Prüfdialog (PDF mit Textebene, ohne Texterkennung lauffähig)
    with tempfile.TemporaryDirectory(prefix="handbuch_scan_") as tmp:
        pdf = erzeuge_pdf(Path(tmp) / "PV-2025-002_scan.pdf", [DEMO_SCAN_TEXT], als_scan=False)
        dlg = VertragsscanDialog(ctx, ctx.vertragsscan, str(pdf), auslesen=False)
        dialog(dlg, "19_dialog_vertragsscan.png", 1280, 820)

        # zwei Versionen am Vertrag, ältere eingeblendet (Kapitel 9.4, Versionen)
        dlg = VertragsscanDialog(ctx, ctx.vertragsscan, str(pdf), auslesen=False)
        dlg._uebernehmen()
    vid = int(vertraege["PV-2025-002"]["id"])
    ctx.dokumente.add_version(vid, "VERTRAG_SCAN", {"titel": "Pachtvertrag (Scan) PV-2025-002", "dateiname":
                              "Vertragsscan_PV-2025-002_unterschrieben.pdf", "mime_type": "application/pdf",
                              "inhalt": MINI_PDF})
    ctx.data_changed.emit()
    ctx.show_vertrag_requested.emit(vid, None)
    doks = ctrl.detail.tabs.panel("dokumente")
    doks.chk_versionen.setChecked(True)
    ctrl.detail.tabs.show_panel("dokumente")
    warte(app)
    speichern(ctrl.detail.grab(), "20_detail_dokumente_versionen.png")

    # Kapitel 9.8: Dokumentenordner verarbeiten – Ergebnis der Prüfung (noch nichts angelegt)
    from qgis_plugin.kommunal_pacht.ui.ordner_import_dialog import OrdnerImportDialog

    with tempfile.TemporaryDirectory(prefix="handbuch_ordner_") as tmp:
        eingang = Path(tmp) / "Eingang"
        (eingang / "Altverträge").mkdir(parents=True)
        neu_text = (DEMO_SCAN_TEXT.replace("PV-2025-002", "PV-2019-017").replace("AZ-23.4-2025-02", "AZ-23.4-2019-17")
                    .replace("Frau Katharina Brinkmann, Ökohof Brinkmann", "Herrn Jan Feldkamp")
                    .replace("eine Teilfläche des Flurstücks Nr. 102", "das Flurstück Nr. 104")
                    .replace("in Größe von ca. 1,6 ha", "in Größe von ca. 2,25 ha"))
        erzeuge_pdf(eingang / "Altverträge" / "Pachtvertrag_Feldkamp_2019.pdf", [neu_text], als_scan=False)
        erzeuge_pdf(eingang / "Altverträge" / "Pachtvertrag_Brinkmann.pdf", [DEMO_SCAN_TEXT + "\nZweitschrift"], als_scan=False)
        erzeuge_pdf(eingang / "Rundschreiben_2025.pdf",
                    ["Stadt Musterstadt\n\nRundschreiben an alle Pächter\n\nDie Pachtzahlungen sind zum 01.10. fällig."],
                    als_scan=False)
        (eingang / "Liste.xlsx").write_bytes(b"x")
        dlg = OrdnerImportDialog(ctx, str(eingang))
        dlg.pruefen()
        dlg.ed_ordner.blockSignals(True)
        dlg.ed_ordner.setText("/daten/eingang")
        dialog(dlg, "43_dialog_dokumentenordner.png", 1280, 460)

    # Kapitel 9.9: Dokumente der Verträge prüfen – ein Vertragsscan hängt am falschen Vertrag
    from qgis_plugin.kommunal_pacht.ui.dokument_pruefung_dialog import DokumentPruefungDialog

    with tempfile.TemporaryDirectory(prefix="handbuch_pruefung_") as tmp:
        falsch = erzeuge_pdf(Path(tmp) / "Pachtvertrag_Brinkmann_Kopie.pdf", [DEMO_SCAN_TEXT + "\nKopie"], als_scan=False)
        ctx.vertragsscan.ordne_zu(int(vertraege["PV-2023-003"]["id"]), falsch, {}, aktiv=True)
    dlg = DokumentPruefungDialog(ctx, None)
    dlg.pruefen()
    # stimmige Einträge abgehakt, die Liste als Aufgabe gespeichert, die Abweichung markiert
    for b in dlg.befunde:
        b.erledigt = b.status == "STIMMT"
    abweichung = next((b for b in dlg.befunde if b.status == "ABWEICHUNG"), None)
    if abweichung is not None:
        dlg._fuellen(markieren=abweichung.dokument["id"])
        dlg.notiz("Pächter anrufen – Zweitschrift?")
    with mock.patch("qgis_plugin.kommunal_pacht.ui.dokument_pruefung_dialog.anmeldename", return_value="mmuster"):
        dlg.als_aufgabe_speichern({"titel": "Dokumentprüfung Frühjahr", "zustaendig": "Sachbearbeitung"})
    dialog(dlg, "44_dialog_dokumentpruefung.png", 1440, 540)
    with ctx.db.get_cursor(commit=True) as cur:
        cur.execute("DELETE FROM pacht.dokument WHERE dateiname LIKE '%%Brinkmann_Kopie%%';")
        cur.execute("DELETE FROM pacht.aufgabe WHERE titel = 'Dokumentprüfung Frühjahr';")
    doks.chk_versionen.setChecked(False)

    # Kapitel 9.2a: Kartenkopie – aktive Verträge per Filtervorlage, Umriss aneinanderliegender Lose, Vorschau
    from qgis_plugin.kommunal_pacht.ui import alkis_filter_service as afs
    from qgis_plugin.kommunal_pacht.ui.alkis_filter_dialog import build_combined_sql
    from qgis_plugin.kommunal_pacht.ui.kartenkopie_dialog import KartenkopieDialog

    regeln = [{"field": "pacht:VERTRAG:status", "operator": "in", "value": ["AKTIV"]}]
    preset_id = ctx.repo.save_alkis_filter_preset(name="Aktive Verträge", combine_mode="AND", rules=regeln,
                                                  sql_subset=build_combined_sql(regeln), set_active=False)
    dlg = KartenkopieDialog(ctx, QgsProject.instance())
    dlg.cb_quelle.setCurrentIndex(next(i for i in range(dlg.cb_quelle.count())
                                       if (dlg.cb_quelle.itemData(i) or {}) != "__aktuell__"
                                       and dlg.cb_quelle.itemData(i).get("id") == preset_id))
    if dlg.rb_zusammen.isEnabled():
        dlg.rb_zusammen.setChecked(True)
    dlg.aktualisieren()
    dialog(dlg, "46_dialog_kartenkopie.png", 1180, 760)
    ctx.repo.delete_alkis_filter_preset(preset_id)
    afs.apply_preset(ctx, None)

    # Kapitel 9.3 / 10: Sicherung und Import
    dlg = GeoPackageTransferDialog(ctx.db, ctx.repo, lm)
    dlg.ed_export_path.setText("/daten/sicherung/" + Path(dlg.ed_export_path.text()).name)  # kein Benutzerpfad im Bild
    dialog(dlg, "21_dialog_geopackage.png", 980, 640)
    dialog(ExcelImportDialog(ctx.db, lm), "22_dialog_excel_import.png", 1100, 760)

    # Kapitel 4.3: Zusammenführen – zwei weitere Einzelverträge desselben Pächters
    with ctx.db.get_cursor(commit=True) as cur:
        for nr in ("PV-2024-011", "PV-2024-012"):
            cur.execute(
                "INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, pachtbeginn, pachtende) "
                "VALUES (%s, %s, '2024-10-01', '2030-09-30') RETURNING id;", (nr, beispiel["paechter_id"]))
        cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell WHERE flurstuecksnummer_kurz = '104';")
        gml = cur.fetchone()["gml_id"]
        cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-011';")
        cur.execute("SELECT pacht.fn_create_pacht_flaeche_from_alkis(%s, 'Los 1 - Nordacker (Flst. 104)', 'ACKER', 380, %s, NULL);",
                    (cur.fetchone()["id"], [gml]))
    dlg = ZusammenfuehrungDialog(ctx.zusammenfuehrung, beispiel)
    dlg._alle(True)
    dialog(dlg, "23_dialog_zusammenfuehren.png", 1060, 520)

    # Kapitel 5: Flurstück 104 aufteilen – zwei Verträge mit je einem Los „ganzes Flurstück“ (Issue #135)
    from qgis.core import QgsPointXY

    from pachtkern import gliederung as gl
    from qgis_plugin.kommunal_pacht.ui.flurstueck_aufteilen_dialog import FlurstueckAufteilenDialog

    with ctx.db.get_cursor(commit=True) as cur:
        cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2025-002';")
        cur.execute("SELECT pacht.fn_create_pacht_flaeche_from_alkis(%s, 'Los 3 - Südacker (Flst. 104)', 'ACKER', 380, %s, NULL);",
                    (cur.fetchone()["id"], [gml]))
    adlg = FlurstueckAufteilenDialog(ctx, gml, vertrag_vorgabe=beispiel)
    flst = adlg.flurstueck_geometrie()
    bb, mitte = flst.boundingBox(), flst.pointOnSurface().asPoint()
    adlg.linien = [[QgsPointXY(bb.xMinimum() - 5, mitte.y() + 15), QgsPointXY(bb.xMaximum() + 5, mitte.y() - 15)]]
    adlg.teile_laden()
    for zeile, lo in enumerate(adlg.info["lose"][:2]):
        adlg.teil_zuordnen(zeile, gl.LOS, lo["id"])
    adlg.tbl_teile.clearSelection()
    dialog(adlg, "27_dialog_flurstueck_aufteilen.png", 1000, 820)

    # Kapitel 8.1: Räumliche Abfrage (Issue #168) – erfundenes Beispiel-Wasserschutzgebiet über Flst. 101/102
    from qgis.core import QgsFeature, QgsGeometry, QgsVectorLayer
    from qgis_plugin.kommunal_pacht.ui.raeumliche_abfrage_dialog import RaeumlicheAbfrageDialog

    pacht_lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
    ausdehnung = pacht_lyr.extent()
    wsg = QgsVectorLayer("Polygon?crs=EPSG:25832&field=name:string", "Wasserschutzgebiet (Beispiel)", "memory")
    f = QgsFeature(wsg.fields())
    f["name"] = "WSG Musterbach, Zone III"
    cx, cy = ausdehnung.center().x(), ausdehnung.center().y()
    f.setGeometry(QgsGeometry.fromWkt(f"POLYGON(({cx - 250} {cy - 120},{cx + 60} {cy - 160},{cx + 120} {cy + 140},"
                                      f"{cx - 200} {cy + 180},{cx - 250} {cy - 120}))"))
    wsg.dataProvider().addFeatures([f])
    QgsProject.instance().addMapLayer(wsg, False)
    adlg2 = RaeumlicheAbfrageDialog(ctx)
    adlg2.cb_layer.setLayer(wsg)
    adlg2.abfragen()
    dialog(adlg2, "30_dialog_raeumliche_abfrage.png", 1050, 600)
    QgsProject.instance().removeMapLayer(wsg.id())

    # Kapitel 9.6/9.7: Vertragsgenerator (Issue #152) – Grundgerüste, Verpächter, Vorlage und Vertragstext
    from qgis_plugin.kommunal_pacht.ui.vertragstext_dialog import VertragstextDialog
    from qgis_plugin.kommunal_pacht.ui.vertragstext_stammdaten import VorlageDialog

    ctx.vertragstext.set_verpaechter({"name": "Gemeinde Musterstadt", "anschrift": "Rathausplatz 1, 12345 Musterstadt",
                                      "ort": "Musterstadt", "vertreten": "vertreten durch die Bürgermeisterin"})
    ctx.vertragstext.grundgerueste_anlegen(bearbeiter="handbuch")
    landpacht = next(v for v in ctx.vertragstext.liste_vorlagen("LANDPACHT") if v["vertragsart_code"] == "LANDPACHT")
    vorlage_dlg = VorlageDialog(ctx.vertragstext, ctx.stammdaten, landpacht["id"])
    dialog(vorlage_dlg, "28_dialog_vertragsvorlage.png", 1000, 640)
    vdlg = VertragstextDialog(ctx, beispiel)
    vdlg.cb_vorlage.setCurrentIndex(max(0, vdlg.cb_vorlage.findData(landpacht["id"])))
    vdlg.entwurf_erstellen()
    vdlg.lst.setCurrentRow(1)
    vdlg.satz()  # fehlende Angaben anzeigen
    vdlg.geaendert = False
    dialog(vdlg, "29_dialog_vertragstext.png", 1200, 760)
    # Platzhalter-Fenster mit den Werten des Beispielvertrags
    vdlg.editor.platzhalter_fenster()
    vdlg.editor._fenster.baum.scrollToTop()
    dialog(vdlg.editor._fenster, "31_dialog_platzhalter.png", 760, 600)
    # Dialog „Aufgabe“ (Kapitel 4.4): freie Aufgabe mit Beschreibung und Notiz
    from qgis_plugin.kommunal_pacht.ui.aufgabe_dialog import AufgabeDialog

    aufgabe_dlg = AufgabeDialog(ctx.aufgaben, aufgabe=ctx.aufgaben.get(begehung))
    dialog(aufgabe_dlg, "32_dialog_aufgabe.png", 560, 560)
    # Aufgabe aus einer Auswahl (Kapitel 4.4): zwei Verträge in der Liste, einer erledigt
    alle_ids = [int(v["id"]) for v in ctx.repo.list_vertraege(status_filter="AKTIV")][:2]
    pruefung = ctx.aufgaben.speichern({"titel": "Pachtzins an den Bodenrichtwert anpassen", "kategorie": "Pachtzins",
                                       "faellig_am": date.today() + timedelta(days=60), "zustaendig": "M. Muster"})
    ctx.aufgaben.objekte_hinzufuegen(pruefung, "VERTRAG", alle_ids)
    erstes = ctx.aufgaben.objekte(pruefung)[0]
    ctx.aufgaben.objekt_abhaken(erstes["id"], True, "Nachtrag unterschrieben", "m.muster")
    liste_dlg = AufgabeDialog(ctx.aufgaben, aufgabe=ctx.aufgaben.get(pruefung))
    liste_dlg.tabs.setCurrentWidget(liste_dlg.liste)
    dialog(liste_dlg, "33_dialog_aufgabe_liste.png", 680, 420)
    # Kriterien-Baukasten (Kapitel 4.4): aktive Verträge, Hauptnutzung Ackerland, mehr als 3 ha
    from qgis_plugin.kommunal_pacht.ui.kriterien_dialog import KriterienDialog

    kriterien_dlg = KriterienDialog(ctx, abfrage={"objekt": "VERTRAG", "verknuepfung": "UND", "bedingungen": [
        {"feld": "status", "op": "in", "wert": ["AKTIV"]}, {"feld": "hauptnutzung", "op": "in", "wert": ["ACKER"]},
        {"feld": "flaeche_ha", "op": ">", "wert": 3}]})
    dialog(kriterien_dlg, "34_dialog_kriterien.png", 820, 560)

    # Statistik (Kapitel 8.2): Überblick und eine Auswertung
    from qgis_plugin.kommunal_pacht.ui.statistik_fenster import StatistikFenster

    statistik_dlg = StatistikFenster(ctx)
    statistik_dlg.resize(1240, 800)
    statistik_dlg.show()
    warte(app)
    speichern(statistik_dlg.grab(), "35_statistik_ueberblick.png")
    statistik_dlg.zeige("flaeche_nutzungsart")
    warte(app)
    speichern(statistik_dlg.grab(), "36_statistik_auswertung.png")
    statistik_dlg.zeige("karte:nutzungsart")
    warte(app)
    speichern(statistik_dlg.grab(), "38_statistik_karte.png")
    from qgis_plugin.kommunal_pacht.ui.statistik_eigene_dialog import EigeneAuswertungDialog

    eigene_dlg = EigeneAuswertungDialog(ctx)
    eigene_dlg.ed_titel.setText("Aktive Verträge nach Vertragsart")
    eigene_dlg.kriterien_waehlen({"objekt": "VERTRAG", "verknuepfung": "UND",
                                  "bedingungen": [{"feld": "status", "op": "in", "wert": ["AKTIV"]}]})
    eigene_dlg.cb_gruppe.setCurrentIndex(eigene_dlg.cb_gruppe.findData("vertragsart"))
    eigene_dlg.cb_wert.setCurrentIndex(eigene_dlg.cb_wert.findData("flaeche_ha"))
    eigene_dlg.vorschau()
    dialog(eigene_dlg, "39_statistik_eigene.png", 820, 520)
    from qgis_plugin.kommunal_pacht.ui.statistik_bericht import BerichtDialog

    bericht_dlg = BerichtDialog(statistik_dlg.auswertungen())
    dialog(bericht_dlg, "37_statistik_bericht.png", 460, 640)
    statistik_dlg.close()

    # Dialoge ohne Elternfenster mit Tastenkürzeln (Editor) vor dem Ende der Anwendung freigeben – sonst Absturz
    from qgis.PyQt import sip
    for d in (vorlage_dlg, vdlg, aufgabe_dlg, liste_dlg, kriterien_dlg, bericht_dlg, eigene_dlg, statistik_dlg):
        sip.delete(d)
    del vorlage_dlg, vdlg
    import gc
    gc.collect()

    ctrl.unload()
    mw.close()


def main():
    QCoreApplication.setOrganizationName("KommunalPachtHandbuch")
    QCoreApplication.setApplicationName("Screenshots")
    app = QgsApplication([], True)
    app.initQgis()
    app.setStyle("Fusion")
    QSettings().clear()  # Standard-Spalten und -Modi, unabhängig von lokalen Einstellungen
    try:
        print("Screenshots (Demobestand Musterstadt):")
        erzeuge_screenshots(app)
    finally:
        app.exitQgis()


if __name__ == "__main__":
    main()
