# -*- coding: utf-8 -*-
"""
UI-Controller der Fachschale (Issue #12).

Verantwortlich für:
- Services (DB, Repository, Layer) und den gemeinsamen AppContext
- zentrale Aktionen -> QGIS-Toolbar „Pachtverwaltung“ und Menü
- Navigator-Dock (rechts) und Detail-Dock (unten)
- Arbeitsmodi „Karte“ / „Daten“ inkl. Persistenz
- Fachdialoge und den visuellen Vertrags-Picker (Issue #7)
- Stammdaten und Dokumente/Lageplan (Issue #17)
- Vertragsscan: eingescannte Verträge (PDF) einlesen, auslesen, zuordnen (Issue #22)
- Verträge desselben Pächters zusammenführen (Issue #27)
"""

from qgis.PyQt.QtCore import QObject, QSettings, Qt
from qgis.PyQt.QtWidgets import QDialog, QFileDialog, QInputDialog, QMenu, QMessageBox, QToolButton
from qgis.core import QgsProject, QgsVectorLayer

from ..core import parallelbetrieb
from ..core.db import DatabaseManager, DatenbankUpdateErforderlich
from pachtkern.dokumente import DokumentService, StammdatenService
from pachtkern.aufgaben import PACHTLOS, AufgabenService, anmeldename
from pachtkern.statistik import StatistikService
from ..core.statistik_karte import StatistikKarteService
from pachtkern.vertrag_kopie import VertragKopieService
from pachtkern.vertrag_loeschen import VertragLoeschenService
from pachtkern.vorgang import VorgangService
from pachtkern.paechter_paket import PaechterPaketService
from pachtkern.paechter_doubletten import PaechterDoublettenService
from pachtkern.paechter_entfernen import PaechterEntfernenService
from pachtkern.ordner_import import OrdnerImportService
from pachtkern.dokument_pruefung import DokumentPruefungService
from pachtkern.gliederung import GliederungService
from ..core.hilfe import plugin_version
from pachtkern.flaechen_protokoll import FlaechenProtokollService
from pachtkern.pachtflaeche_status import BEENDEN, LOESCHEN, REAKTIVIEREN, PachtflaecheStatusService
from ..core.layer_manager import PachtLayerManager
from pachtkern.repository import PachtRepository
from pachtkern.nutzungsarten import NutzungsartService
from pachtkern.vertragsarten import VertragsartService
from pachtkern.vertragstext import VertragstextService
from pachtkern.vertragsscan import VertragsscanService
from pachtkern.zusammenfuehrung import ZusammenfuehrungService
from . import alkis_filter_service as afs
from .alkis_filter_dialog import AlkisFilterDialog
from .aufgabe_dialog import AufgabeDialog, aufgabe_aus_auswahl_anlegen
from .db_connection_dialog import DbConnectionDialog
from .docks import DetailDock, NavigatorDock
from .excel_import_dialog import ExcelImportDialog
from .flurstueck_aufteilen_dialog import FlurstueckAufteilenDialog
from .fortfuehrung_dialog import FortfuehrungDialog
from .framework import AppContext
from .framework.actions import ActionRegistry, theme_icon
from .geopackage_transfer_dialog import GeoPackageTransferDialog
from .gliederung_dialog import AUFTEILEN, GliederungDialog
from .gliederung_reparatur_dialog import GliederungReparaturDialog
from .hilfe_fenster import neuigkeiten_hinweis, schliesse_hilfe, zeige_handbuch, zeige_neuigkeiten
from .info_dialog import InfoDialog
from .kriterien_dialog import aufgabe_aus_kriterien_anlegen
from .lageplan_dialog import LageplanDialog
from .pachtflaeche_bearbeiten_dialog import PachtflaecheBearbeitenDialog
from .pachtflaeche_status_dialog import PachtflaecheStatusDialog
from .raeumliche_abfrage_dialog import RaeumlicheAbfrageDialog
from .kartenkopie_dialog import KartenkopieDialog
from .pachtflaeche_verschmelzen_dialog import PachtflaecheVerschmelzenDialog
from .sonstiges_dokument_dialog import SonstigesDokumentDialog
from .panels import register_default_panels
from .stammdaten_dialog import StammdatenDialog
from .statistik_fenster import StatistikFenster
from .teilflaeche_wizard import TeilflaecheWizardDialog
from .vertrag_dialog import ParteiDialog, VertragDialog
from .vertrag_kopieren_dialog import VertragKopierenDialog
from .begruendung import NUR_VERWALTUNG, darf_loeschen
from .vertrag_loeschen_dialog import VertragLoeschenDialog
from .ordner_import_dialog import OrdnerImportDialog
from .dokument_pruefung_dialog import DokumentPruefungDialog
from .vertrag_picker import MultiVertragSelectionDialog, VertragPickerMapTool
from .vertragsscan_dialog import VertragsscanDialog
from .vertragstext_dialog import VertragstextDialog
from .zusammenfuehrung_dialog import ZusammenfuehrungDialog

MENU_TITLE = "&Pachtverwaltung"
S_SCAN_DIR = "kommunal_pacht/ui/vertragsscan_dir"
S_MODE = "kommunal_pacht/ui/data_mode"
S_DETAIL_VISIBLE = "kommunal_pacht/ui/detail_visible"


class PachtUiController(QObject):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.mw = iface.mainWindow()
        db = DatabaseManager()
        repo = PachtRepository(db)
        layer_manager = PachtLayerManager(iface, db)
        self.ctx = AppContext(iface, db, repo, layer_manager, self)
        self.ctx.stammdaten = StammdatenService(db)
        self.ctx.dokumente = DokumentService(db, self.ctx.stammdaten)
        self.ctx.vertragsscan = VertragsscanService(db, self.ctx.dokumente)
        self.ctx.zusammenfuehrung = ZusammenfuehrungService(db)
        self.ctx.flaechen_protokoll = FlaechenProtokollService(db)
        self.ctx.pachtflaeche_status = PachtflaecheStatusService(db)
        self.ctx.aufgaben = AufgabenService(db)
        self.ctx.statistik = StatistikService(db)
        self.ctx.statistik_karte = StatistikKarteService(db)
        self.ctx.vertrag_kopie = VertragKopieService(db)
        self.ctx.vertrag_loeschen = VertragLoeschenService(db)
        self.ctx.vorgaenge = VorgangService(db)
        self.ctx.ordner_import = OrdnerImportService(db, self.ctx.dokumente, self.ctx.vertragsscan)
        self.ctx.dokument_pruefung = DokumentPruefungService(db, self.ctx.dokumente, self.ctx.ordner_import)
        self.ctx.paechter_paket = PaechterPaketService(db, self.ctx.dokumente)
        self.ctx.paechter_doubletten = PaechterDoublettenService(db)
        self.ctx.paechter_entfernen = PaechterEntfernenService(db)
        self.ctx.gliederung = GliederungService(db)
        self.ctx.vertragsarten = VertragsartService(db)
        self.ctx.nutzungsarten = NutzungsartService(db)
        self.ctx.vertragstext = VertragstextService(db)
        self.actions = ActionRegistry(self.mw)
        self.ctx.actions = self.actions
        self.toolbar = None
        self.menu = None
        self._pf_layer = None  # Pachtflächen-Layer, dessen Speichern beobachtet wird (Issue #72)
        self._darf_loeschen = True  # Verträge und Pächter löschen nur pacht_verwaltung (Core #9)
        self._aufgaben_gemeldet = False  # Hinweis auf fällige Aufgaben einmal je Sitzung (Issue #84/#177)
        self._pf_geaendert = 0
        self.navigator: NavigatorDock | None = None
        self.detail: DetailDock | None = None
        self.picker_tool: VertragPickerMapTool | None = None
        self.previous_map_tool = None
        self.data_mode = False

    # ------------------------------------------------------------------
    # Aufbau / Abbau
    # ------------------------------------------------------------------
    def init_gui(self):
        self._create_actions()
        self._create_toolbar()
        self._create_menu()
        self.ctx.data_changed.connect(self.refresh_all)
        self.ctx.vertrag_selected.connect(self._update_action_states)
        self.ctx.flaeche_selected.connect(self._update_action_states)
        self.ctx.flurstueck_aufteilen_requested.connect(self.aufteilen_oeffnen)
        self._update_action_states()
        try:  # einmal je Version: Hinweis auf „Was ist neu“ (Issue #121)
            neuigkeiten_hinweis(self.iface.messageBar(), self.mw)
        except Exception:  # noqa: BLE001 – ein fehlender Hinweis darf den Start nicht verhindern
            pass

    def unload(self):
        self._deactivate_picker()
        schliesse_hilfe()
        try:
            if getattr(self, "_abfrage_dlg", None) is not None:
                self._abfrage_dlg.close()
            if getattr(self, "_statistik_dlg", None) is not None:
                self._statistik_dlg.close()
        except RuntimeError:
            pass
        for dock in (self.navigator, self.detail):
            if dock:
                self.iface.removeDockWidget(dock)
                dock.deleteLater()
        self.navigator = self.detail = None
        if self.toolbar:
            self.toolbar.deleteLater()
            self.toolbar = None
        if self.menu:
            self.menu.menuAction().setVisible(False)
            self.menu.deleteLater()
            self.menu = None
        for act in self.actions.all().values():
            self.mw.removeAction(act)
            act.deleteLater()

    def _ensure_docks(self):
        if self.navigator:
            return
        register_default_panels()
        self.navigator = NavigatorDock(self.ctx, self.mw)
        self.detail = DetailDock(self.ctx, self.mw)
        self.iface.addDockWidget(Qt.RightDockWidgetArea, self.navigator)
        self.iface.addDockWidget(Qt.BottomDockWidgetArea, self.detail)
        self.navigator.visibilityChanged.connect(self._sync_toggle_states)
        self.detail.visibilityChanged.connect(self._sync_toggle_states)
        self.navigator.resize(420, self.navigator.height())
        try:
            self.mw.resizeDocks([self.navigator], [420], Qt.Horizontal)
        except Exception:  # noqa: BLE001
            pass
        self.data_mode = str(QSettings().value(S_MODE, "false")).lower() == "true"
        self.actions.get("data_mode").setChecked(self.data_mode)
        self._apply_mode(initial=True)

    # ------------------------------------------------------------------
    # Aktionen, Toolbar, Menü
    # ------------------------------------------------------------------
    def _create_actions(self):
        a = self.actions
        a.add("toggle_navigator", "Pachtverwaltung anzeigen", self.toggle_navigator, "app", checkable=True,
                    tooltip="Navigator der Kommunalen Pachtverwaltung ein-/ausblenden")
        a.add("toggle_detail", "Vertragsdetails anzeigen", self.toggle_detail, "details",
              "Detailbereich (Übersicht, Pachtflächen, Historie) unter der Karte ein-/ausblenden",
              checkable=True, short="Details")
        a.add("data_mode", "Datenmodus", self.set_data_mode, "datenmodus",
              "Umschalten zwischen Kartenmodus (maximale Karte) und Datenmodus (alle Spalten, großer Detailbereich)",
              "Ctrl+Shift+D", checkable=True, short="Daten")
        a.add("refresh", "Aktualisieren", self.refresh_all, "aktualisieren", "Daten neu laden", short="Neu laden")
        a.add("load_layers", "GIS-Layer laden", self.load_layers, "layer_laden",
              "Layer der Pachtverwaltung (ALKIS-Flurstücke, Pachtflächen, Teilflächen, Warnungen) ins Projekt laden", short="Layer")
        a.add("picker", "Vertrag in Karte klicken", self.toggle_picker, "karte_klicken",
              "Kartenwerkzeug: auf Flurstück/Pachtfläche klicken, um den Vertrag zu öffnen",
              "Ctrl+Shift+P", checkable=True, short="Karte klicken")
        a.add("pick_selection", "Vertrag aus Kartenauswahl", self.pick_from_selection, "aus_auswahl",
              "Vertrag zum ausgewählten Objekt im aktiven Layer öffnen", short="Aus Auswahl")
        a.add("auswahl_aufheben", "Auswahl aufheben", self.auswahl_aufheben, "auswahl_aufheben",
              "Alle Auswahlen aufheben: Kartenauswahl in allen Layern und Markierungen im Navigator "
              "(der gewählte Vertrag bleibt) – Strg+Umschalt+X", "Ctrl+Shift+X", short="Auswahl aufheben")
        a.add("new_vertrag", "Neuer Vertrag …", self.new_vertrag, "vertrag_neu", short="Neu")
        a.add("edit_vertrag", "Vertrag bearbeiten …", self.edit_vertrag, "vertrag_bearbeiten", short="Bearbeiten")
        a.add("merge_vertraege", "Verträge zusammenführen …", self.merge_vertraege, "vertraege_zusammen",
              "Fälschlich einzeln erfasste Verträge desselben Pächters zu einem Vertrag zusammenführen",
              short="Zusammenführen")
        a.add("vertrag_kopieren", "Vertrag kopieren / vervielfältigen …", self.vertrag_kopieren, "vertrag_kopieren",
              "Aus dem gewählten Vertrag einen neuen Vertrag (z. B. Folgevertrag) oder viele gleichartige Verträge "
              "mit je eigenem Pächter erstellen", short="Kopieren")
        a.add("vertrag_loeschen", "Vertrag löschen …", self.vertrag_loeschen, "vertrag_loeschen",
              "Markierte Verträge ohne Pachtflächen und ohne Dokumente endgültig löschen (mit Grund im Löschprotokoll)",
              short="Löschen")
        a.add("zoom_vertrag", "Auf Vertrag zoomen", self.zoom_vertrag, "zoom_vertrag", short="Zoom")
        a.add("new_paechter", "Neuer Pächter …", self.new_paechter, "paechter_neu", short="Neuer Pächter")
        a.add("add_flaeche", "Pachtfläche hinzufügen …", self.add_flaeche, "flaeche_neu",
              "Assistent: Voll- oder Teilfläche aus ALKIS-Flurstücken anlegen", short="Fläche hinzufügen")
        a.add("lageplan", "Lageplan erzeugen …", self.create_lageplan, "lageplan",
              "Lageplan (DIN A4, SVG) der Vertragsflurstücke (ALKIS + Zusatzlayer aus den Stammdaten) erzeugen "
              "und als Dokument am Vertrag speichern", short="Lageplan")
        a.add("vertragsscan", "Vertragsscan einlesen …", self.import_vertragsscan, "vertragsscan",
              "Eingescannten Pachtvertrag (PDF) einlesen, Vertragsdaten automatisch auslesen und als neuen "
              "Vertrag anlegen oder einem bestehenden Vertrag zuordnen", short="Vertragsscan")
        a.add("vertragstext", "Vertragstext …", self.open_vertragstext, "vertragstext",
              "Vertragstext aus Vorlage und Textbausteinen erstellen bzw. den Entwurf bearbeiten", short="Vertragstext")
        a.add("dokument_neu", "Dokument hinzufügen …", self.add_sonstiges_dokument, "dok_neu",
              "Sonstiges Dokument (z. B. Schreiben, Beschluss, Foto) mit frei wählbarer Bezeichnung an den Vertrag "
              "hängen", short="Dokument hinzufügen")
        a.add("edit_flaeche", "Pachtfläche bearbeiten …", self.edit_flaeche, "flaeche_bearbeiten",
              "Umriss des gewählten Pachtloses nachjustieren oder neu zuschneiden (wird protokolliert)",
              short="Fläche bearbeiten")
        a.add("flaeche_beenden", "Pachtfläche beenden …", lambda: self.pachtflaeche_status(BEENDEN), "flaeche_beenden",
              "Markierte Pachtlose beenden – sie bleiben erhalten, zählen aber nicht mehr mit (wird protokolliert)",
              short="Beenden")
        a.add("flaeche_verschmelzen", "Pachtlose verschmelzen …", self.pachtlose_verschmelzen, "flaeche_verschmelzen",
              "Markierte angrenzende Pachtlose dieses Vertrags zu einem Los verschmelzen (Strg+Klick: mehrere "
              "markieren)", short="Verschmelzen")
        a.add("flaeche_reaktivieren", "Pachtfläche wieder aktivieren …", lambda: self.pachtflaeche_status(REAKTIVIEREN),
              "flaeche_reaktivieren", "Markierte beendete Pachtlose wieder aktivieren (wird protokolliert)",
              short="Wieder aktivieren")
        a.add("flaeche_loeschen", "Pachtfläche endgültig löschen …", lambda: self.pachtflaeche_status(LOESCHEN),
              "dok_loeschen", "Markierte Pachtlose endgültig löschen – nur für Fehleingaben (wird protokolliert)",
              short="Löschen")
        a.add("zoom_flaeche", "Auf Pachtlos zoomen", self.zoom_flaeche, "zoom_flaeche", short="Zoom")
        a.add("gliederung", "Gliederung des Flurstücks …", self.open_gliederung, "tab_flurstuecke",
              "Teilflächen des ausgewählten bzw. abgefragten Flurstücks: umbenennen, einem Vertrag zuordnen, "
              "zusammenlegen", short="Gliederung")
        a.add("aufgabe_neu", "Neue Aufgabe …", self.neue_aufgabe, "erinnerung_neu",
              "Freie Aufgabe ohne Bezug auf einen Vertrag anlegen (Aufgaben am Vertrag: Vertragsdetails, Tab Aufgaben)",
              short="Aufgabe")
        a.add("aufgabe_pachtlose", "Aufgabe für Pachtlose …", self.aufgabe_fuer_pachtlose, "erinnerung_neu",
              "Aufgabe mit den im Tab Pachtflächen markierten Pachtlosen als Liste anlegen – sonst mit den in der "
              "Karte ausgewählten Pachtflächen", short="Aufgabe")
        a.add("aufgabe_kriterien", "Aufgabe aus Kriterien …", self.aufgabe_aus_kriterien, "erinnerung_neu",
              "Aufgabe mit allen Verträgen, Pächtern oder Pachtlosen anlegen, die Bedingungen erfüllen – z. B. "
              "Pachtende in 2 Monaten, Hauptnutzung Grünland, Fläche über 3 ha", short="Kriterien")
        a.add("statistik", "Statistik …", self.open_statistik, "histogram.svg",
              "Kennzahlen und Auswertungen über Flächen, Pacht, Verträge, Pächter und Aufgaben – mit Diagrammen und "
              "Export", short="Statistik")
        a.add("vorgang", "Vorgang des Vertrags …", self.open_vorgang, "tab_historie",
              "Lückenlose Dokumentation des gewählten Vertrags: alle Aktionen chronologisch – fachlich, Bearbeitung, "
              "technisch", short="Vorgang")
        a.add("paechter_doubletten", "Pächter-Doubletten suchen …", self.open_paechter_doubletten, "tab_paechter",
              "Doppelt erfasste Pächter finden (Name, Betriebsnummer, IBAN, Anschrift …) und vereinigen",
              short="Doubletten")
        a.add("paechter_paket", "Pächter-Pakete erzeugen …", self.open_paechter_paket, "tab_paechter",
              "Je Pächter eine verschlüsselte HTML-Datei mit Verträgen, Flächen (Karte), Auswertungen und Dokumenten – "
              "für PC und Handy", short="Pächter-Paket")
        a.add("vorgang_journal", "Vorgangsjournal …", self.open_vorgang_journal, "tab_historie",
              "Alle Aktionen aller Vorgänge mit Filtern, Export und Integritätsprüfung (Administration, Analyse)",
              short="Journal")
        a.add("kartenkopie", "Kartenkopie …", self.open_kartenkopie, "lageplan",
              "Die gefilterten Pachtflächen bzw. Flurstücke auf einer Karte (DIN A4/A3) rot umrandet – als PDF, SVG "
              "oder PNG", short="Kartenkopie")
        a.add("raeumliche_abfrage", "Räumliche Abfrage …", self.open_raeumliche_abfrage, "raeumliche_abfrage",
              "Pachtflächen in oder nahe Objekten eines Layers finden (z. B. Wasserschutzgebiete, Abstand bis … m)",
              short="Räumliche Abfrage")
        a.add("flurstueck_aufteilen", "Flurstück aufteilen …", self.open_flurstueck_aufteilen, "tab_flurstuecke",
              "Das ausgewählte bzw. abgefragte Flurstück in einem Durchgang in Teile zerlegen und jedes Teil einem "
              "Pachtlos zuordnen – auch bei mehreren Verträgen auf dem Flurstück. Mehrere ausgewählte, "
              "aneinandergrenzende Flurstücke werden gemeinsam aufgeteilt", short="Aufteilen")
        a.get("flurstueck_aufteilen").setIcon(theme_icon("flurstueck_aufteilen"))
        a.add("fortfuehrung", "Fortführungs-Assistent …", self.open_fortfuehrung, "fortfuehrung",
              "Untergegangene ALKIS-Flurstücke in Verträgen bearbeiten", short="Assistent öffnen")
        a.add("alkis_rules", "Filterregeln für Flurstücke …", self.open_alkis_rules, "alkis_filter")
        a.add("excel_import", "Import aus Excel/ODS/CSV …", self.open_excel_import, "import_tabelle")
        a.add("ordner_import", "Dokumentenordner verarbeiten …", self.open_ordner_import, "ordner_import",
              "PDF-Dokumente eines Ordners klassifizieren (Art, Flurstück, Pächter) und am passenden Vertrag ablegen – "
              "erst als Prüfung, dann nach Rückfrage")
        a.add("dokument_pruefung", "Dokumente der Verträge prüfen …", self.open_dokument_pruefung, "dokument_pruefung",
              "Abgelegte Vertragsscans und sonstige Dokumente erneut lesen, mit ihrem Vertrag vergleichen und bei Bedarf "
              "neu zuordnen oder in der Art ändern")
        a.add("gpkg_transfer", "Sicherung / Transfer (.gpkg) …", self.open_gpkg_transfer, "sicherung")
        a.add("stammdaten", "Stammdaten …", self.open_stammdaten, "stammdaten",
              "Stammdaten pflegen (Ersteller, Dokumentablage, Lageplan, Texterkennung)")
        a.add("db_setup", "Datenbankverbindung …", self.configure_db, "datenbank")
        a.add("reset_layout", "Fensteranordnung zurücksetzen", self.reset_layout)
        a.add("focus_search", "Vertragssuche", self.focus_search, shortcut="Ctrl+Shift+F")
        a.add("hilfe_handbuch", "Handbuch …", lambda: zeige_handbuch(self.mw), "hilfe",
              "Bedienungsanleitung mit Inhaltsverzeichnis in einem eigenen Fenster")
        a.add("gliederung_reparatur", "Gliederung prüfen und reparieren …", self.open_gliederung_reparatur,
              "tab_flurstuecke", "Übrig gebliebene, lückenhafte oder fehlende Gliederungen geteilter Flurstücke finden "
              "und reparieren")
        a.add("info", "Über die Pachtverwaltung …", self.open_info, "hilfe",
              "Programm, Version, Mitwirkende und Systemangaben")
        a.add("hilfe_neu", f"Was ist neu in {plugin_version()} …", lambda: zeige_neuigkeiten(self.mw), "hilfe_neu",
              "Neuerungen, Fehlerbehebungen und Hinweise zum Update der installierten Version")
        self.mw.addAction(a.get("focus_search"))

    def _create_toolbar(self):
        tb = self.iface.addToolBar("Pachtverwaltung")
        tb.setObjectName("KommunalPachtToolbar")
        tb.setToolTip("Kommunale Pachtverwaltung")
        for aid in ("toggle_navigator", "toggle_detail", "data_mode", None, "picker", "pick_selection",
                    "auswahl_aufheben", "zoom_vertrag", None, "load_layers"):
            if aid is None:
                tb.addSeparator()
            else:
                tb.addAction(self.actions.get(aid))
        # ALKIS-Filter als Dropdown (Menü wird beim Öffnen frisch aufgebaut -> immer synchron)
        self.btn_filter = QToolButton(tb)
        self.btn_filter.setIcon(theme_icon("alkis_filter"))
        self.btn_filter.setToolTip("ALKIS-Kartenfilter: Vorlage wählen")
        self.btn_filter.setPopupMode(QToolButton.InstantPopup)
        filt_menu = QMenu(self.btn_filter)
        filt_menu.aboutToShow.connect(lambda: self._build_filter_menu(filt_menu))
        self.btn_filter.setMenu(filt_menu)
        tb.addWidget(self.btn_filter)
        tb.addAction(self.actions.get("refresh"))
        self.toolbar = tb

    def _build_filter_menu(self, menu: QMenu):
        menu.clear()
        presets = afs.list_presets(self.ctx)
        active = afs.active_preset_id(self.ctx, presets)
        act_all = menu.addAction("Alle Flurstücke (kein Filter)")
        act_all.setCheckable(True)
        act_all.setChecked(active is None)
        act_all.triggered.connect(lambda: afs.apply_preset(self.ctx, None))
        menu.addSeparator()
        for p in presets:
            act = menu.addAction(p["name"])
            act.setCheckable(True)
            act.setChecked(p.get("id") == active)
            act.triggered.connect(lambda _c=False, preset=p: afs.apply_preset(self.ctx, preset))
        menu.addSeparator()
        menu.addAction(self.actions.get("alkis_rules"))

    def _create_menu(self):
        menubar = self.mw.menuBar()
        self.menu = QMenu(MENU_TITLE, self.mw)
        self.menu.setObjectName("KommunalPachtMenu")
        self.menue_aufbauen(self.menu)
        # vor dem Menü „Hilfe“ einfügen
        help_act = None
        for m in menubar.actions():
            label = m.text().replace("&", "").lower()
            if m.menu() and label in ("hilfe", "help"):
                help_act = m
                break
        if help_act:
            menubar.insertMenu(help_act, self.menu)
        else:
            menubar.addMenu(self.menu)

    #: Gliederung des Menüs „Pachtverwaltung“: Aktion (ID), Untermenü (Titel, Icon, Einträge) oder None (Trennlinie)
    MENUE = [
        "toggle_navigator", "toggle_detail", "data_mode",
        None,
        ("Verträge", "tab_vertraege", ["new_vertrag", "edit_vertrag", "vertrag_kopieren", "merge_vertraege",
                                        "vertrag_loeschen", "vorgang", None, "new_paechter", None, "vertragstext", "lageplan",
                                        "vertragsscan", "dokument_neu"]),
        ("Pachtflächen", "tab_flaechen", ["add_flaeche", "edit_flaeche", "flaeche_verschmelzen", None,
                                          "flaeche_beenden", "flaeche_reaktivieren", "flaeche_loeschen", None,
                                          "gliederung", "flurstueck_aufteilen"]),
        ("Karte", "karte_klicken", ["picker", "pick_selection", "auswahl_aufheben", None, "zoom_vertrag",
                                    "zoom_flaeche", None, "raeumliche_abfrage", "kartenkopie", None, "load_layers"]),
        ("Aufgaben", "tab_aufgaben", ["aufgabe_neu", "aufgabe_kriterien", "aufgabe_pachtlose"]),
        ("Kataster (ALKIS)", "fortfuehrung", ["fortfuehrung", "alkis_rules"]),
        "statistik",
        None,
        ("Daten", "sicherung", ["excel_import", "ordner_import", "dokument_pruefung", "paechter_doubletten",
                                "paechter_paket", "gpkg_transfer"]),
        ("System", "stammdaten", ["stammdaten", "db_setup", "refresh", "reset_layout", None,
                                  "gliederung_reparatur", "vorgang_journal"]),
        None,
        ("Hilfe", "hilfe", ["hilfe_handbuch", "hilfe_neu", "info"]),
    ]

    def menue_aufbauen(self, menu: QMenu, eintraege: list | None = None) -> None:
        """Menü „Pachtverwaltung“ mit Untermenüs (zwei Ebenen) aus MENUE aufbauen."""
        for e in self.MENUE if eintraege is None else eintraege:
            if e is None:
                menu.addSeparator()
            elif isinstance(e, tuple):
                titel, icon, unter = e
                sub = menu.addMenu(theme_icon(icon), titel)
                sub.setObjectName(f"KommunalPachtMenu_{titel}")
                self.menue_aufbauen(sub, unter)
            else:
                menu.addAction(self.actions.get(e))

    def menue_aktionen(self, menu: QMenu | None = None) -> list:
        """Alle Aktionen des Menüs „Pachtverwaltung“ einschließlich der Untermenüs."""
        ergebnis = []
        for act in (menu or self.menu).actions():
            if act.menu() is not None:
                ergebnis += self.menue_aktionen(act.menu())
            elif not act.isSeparator():
                ergebnis.append(act)
        return ergebnis

    def _update_action_states(self, *_):
        has_v = self.ctx.current_vertrag is not None
        has_f = self.ctx.current_flaeche is not None
        for aid in ("edit_vertrag", "zoom_vertrag", "add_flaeche", "lageplan", "merge_vertraege", "dokument_neu",
                    "vertragstext", "vertrag_kopieren", "vertrag_loeschen"):
            self.actions.get(aid).setEnabled(has_v)
        if not getattr(self, "_darf_loeschen", True):  # Core #9: nur die Verwaltung löscht Verträge
            for aid in ("merge_vertraege", "vertrag_loeschen"):
                self.actions.get(aid).setEnabled(False)
        markiert = self.ctx.ausgewaehlte_flaechen
        aktiv = [bool(f.get("aktiv", True)) for f in markiert]
        self.actions.get("zoom_flaeche").setEnabled(has_f)
        self.actions.get("edit_flaeche").setEnabled(len(markiert) == 1 and all(aktiv))
        self.actions.get("flaeche_beenden").setEnabled(bool(markiert) and all(aktiv))
        self.actions.get("flaeche_reaktivieren").setEnabled(bool(markiert) and not any(aktiv))
        self.actions.get("flaeche_loeschen").setEnabled(bool(markiert))
        self.actions.get("flaeche_verschmelzen").setEnabled(len(markiert) >= 2 and all(aktiv))

    def _sync_toggle_states(self, *_):
        if self.navigator:
            self.actions.get("toggle_navigator").setChecked(self.navigator.isVisible())
        if self.detail:
            self.actions.get("toggle_detail").setChecked(self.detail.isVisible())

    # ------------------------------------------------------------------
    # Docks & Modi
    # ------------------------------------------------------------------
    def toggle_navigator(self, checked: bool):
        self._ensure_docks()
        self.navigator.setVisible(checked)
        if checked:
            self.refresh_all()
            if str(QSettings().value(S_DETAIL_VISIBLE, "true")).lower() == "true" or self.data_mode:
                self.detail.setVisible(True)
        else:
            self.detail.setVisible(False)
        self._sync_toggle_states()

    def toggle_detail(self, checked: bool):
        self._ensure_docks()
        self.detail.setVisible(checked)
        if checked:
            self.detail.raise_()
        QSettings().setValue(S_DETAIL_VISIBLE, checked)

    def set_data_mode(self, checked: bool):
        self._ensure_docks()
        self.data_mode = checked
        QSettings().setValue(S_MODE, checked)
        self._apply_mode()

    def _apply_mode(self, initial: bool = False):
        self.navigator.tabs.set_data_mode(self.data_mode)
        self.detail.tabs.set_data_mode(self.data_mode)
        canvas_h = self.mw.height()
        try:
            if self.data_mode:
                self.detail.setVisible(True)
                self.mw.resizeDocks([self.detail], [int(canvas_h * 0.45)], Qt.Vertical)
                self.mw.resizeDocks([self.navigator], [520], Qt.Horizontal)
            elif not initial:
                self.mw.resizeDocks([self.detail], [int(canvas_h * 0.25)], Qt.Vertical)
                self.mw.resizeDocks([self.navigator], [420], Qt.Horizontal)
        except Exception:  # noqa: BLE001
            pass
        self.actions.get("data_mode").setText("Kartenmodus" if self.data_mode else "Datenmodus")

    def reset_layout(self):
        self._ensure_docks()
        for dock, area in ((self.navigator, Qt.RightDockWidgetArea), (self.detail, Qt.BottomDockWidgetArea)):
            dock.setFloating(False)
            self.mw.addDockWidget(area, dock)
            dock.setVisible(True)
        self.actions.get("data_mode").setChecked(False)
        self.set_data_mode(False)

    def auswahl_aufheben(self):
        """Kartenauswahl in allen Layern des Projekts und Markierungen im Navigator aufheben (Issue #102)."""
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.selectedFeatureCount():
                lyr.removeSelection()
        if self.navigator:
            for panel in self.navigator.tabs.panels:
                panel.auswahl_aufheben()
        if self.iface and self.iface.mapCanvas():
            self.iface.mapCanvas().refresh()

    def focus_search(self):
        self._ensure_docks()
        self.navigator.setVisible(True)
        self.navigator.raise_()
        self.navigator.tabs.show_panel("vertraege")
        panel = self.navigator.tabs.panel("vertraege")
        if panel:
            panel.focus_search()

    # ------------------------------------------------------------------
    # Daten
    # ------------------------------------------------------------------
    def refresh_all(self):
        self._verbinde_pachtflaechen_layer()
        if self.ctx.layer_manager:
            self.ctx.layer_manager.pacht_flaechen_filter_sicherstellen()  # ältere Projekte ohne Filter
        if not self.navigator:
            return
        db = self.ctx.db
        db.nur_lesen = False  # Betriebsart wird bei jedem Verbinden neu ermittelt
        ok, _ = db.test_connection()
        self.ctx.connected = ok
        betrieb = parallelbetrieb.Zustand()
        if ok:
            betrieb = self._betriebsart_pruefen()
            self._konto_pruefen()
            self._darf_loeschen = darf_loeschen(db)
            self._update_action_states()
        elif not (db.config.user and db.config.password):
            self._melden_einmal("ohne_konto", "Keine Datenbankverbindung eingerichtet: Bitte unter Pachtverwaltung → System → "
                                "Datenbankverbindung … die persönliche Anmeldung eintragen (Benutzer und Passwort "
                                "von der Administration).", "warning")
        if ok and betrieb.parallel:
            pass  # Parallelbetrieb (Issue #273): das Schema pflegt die Web-Anwendung, das Plugin ändert es nicht
        elif ok:
            try:
                self.ctx.stammdaten.ensure_schema()  # Dokumenttabellen werden von list_vertraege abgefragt
                self.ctx.flaechen_protokoll.ensure_schema()  # protokolliert auch Bearbeitungen direkt in QGIS
                self.ctx.pachtflaeche_status.ensure_schema()  # Beenden/Löschen, Lösch-Protokoll (Issue #75)
                self.ctx.aufgaben.ensure_schema()  # Aufgaben (Issue #177), übernimmt die Erinnerungen
                self.ctx.gliederung.ensure_schema()  # Flurstücksgliederung (Issue #90)
                self.ctx.nutzungsarten.ensure_schema()  # Nutzungsarten aus ALKIS (Issue #165)
                self.ctx.vertragsarten.ensure_schema()  # Vertragsarten (Issue #143)
                self.ctx.vertragstext.ensure_schema()  # Vertragsgenerator (Issue #152), nach den Vertragsarten
                self.ctx.vertrag_kopie.ensure_schema()  # Verträge kopieren und vervielfältigen
                self.ctx.vertrag_loeschen.ensure_schema()  # Löschprotokoll der Verträge
                self.ctx.dokument_pruefung.ensure_schema()  # Prüflisten der Dokumentprüfung, nach den Aufgaben
                self.ctx.vorgaenge.ensure_schema()  # Vorgänge (lückenlose Dokumentation), zuletzt: Trigger auf allem
                self.ctx.paechter_paket.ensure_schema()  # Pächter-Paket (Freigabe sonstiger Dokumente)
                self.ctx.paechter_doubletten.ensure_schema()  # Pächter-Doubletten (Issue #254)
                try:
                    self.ctx.vorgaenge.versiegeln()  # neue Einträge an die Prüfsummen-Kette anhängen
                except Exception:  # noqa: BLE001 – versiegelt wird auch bei der nächsten Prüfung
                    pass
            except DatenbankUpdateErforderlich as exc:
                self.ctx.message("Kommunale Pachtverwaltung", str(exc), "warning")
            except Exception:  # noqa: BLE001
                pass
        if ok:
            if betrieb.parallel and not betrieb.nur_lesen:
                try:
                    self.ctx.vorgaenge.versiegeln()  # Prüfsummen-Kette fortschreiben (keine Schemaänderung)
                except Exception:  # noqa: BLE001
                    pass
            try:
                if db.nur_lesen:
                    raise RuntimeError("nur lesen")  # Kennzahlen werden dann von der Web-Anwendung gesichert
                # Statistik (Issue #202): Kennzahlen einmal im Monat für die Verläufe festhalten
                self.ctx.statistik.monatlich_sichern(bearbeiter=anmeldename())
            except Exception:  # noqa: BLE001 – ohne Tabelle (Datenbank-Update steht aus) gibt es keinen Verlauf
                pass
            try:
                self.ctx.pachtzins_berechnet = self.ctx.stammdaten.pachtzins_berechnet()
            except Exception:  # noqa: BLE001
                self.ctx.pachtzins_berechnet = False
            if self.ctx.layer_manager:
                self.ctx.layer_manager.set_pachtzins_berechnet(self.ctx.pachtzins_berechnet)
            self._aufgaben_melden()
            zusatz = f" · {betrieb.kurztext()}" if betrieb.kurztext() else ""
            self.ctx.connection_changed.emit(True, f"{db.config.database} @ {db.config.host}:{db.config.port}{zusatz}")
        else:
            self.ctx.connection_changed.emit(False, f"Keine Verbindung ({db.config.host}:{db.config.port})")
        self.navigator.tabs.refresh_all(lazy=True)
        self.detail.tabs.refresh_all(lazy=True)

    def _melden_einmal(self, schluessel: str, text: str, stufe: str = "info") -> None:
        """Hinweis in der Meldungsleiste – je Text nur einmal je Sitzung."""
        gemeldet = self.__dict__.setdefault("_gemeldet", set())
        if (schluessel, text) not in gemeldet:
            gemeldet.add((schluessel, text))
            self.ctx.message("Kommunale Pachtverwaltung", text, stufe)

    def _konto_pruefen(self) -> None:
        """Warnen, wenn die Anmeldung Superuser oder Eigentümer des Schemas ist (Issue #444): Für die Tagesarbeit
        gehört eine persönliche Anmeldung mit pacht_arbeitsplatz bzw. pacht_verwaltung."""
        try:
            with self.ctx.db.get_cursor() as cur:
                cur.execute("""
                    SELECT current_user AS name, r.rolsuper AS superuser,
                           COALESCE((SELECT pg_has_role(current_user, n.nspowner, 'MEMBER')
                                     FROM pg_namespace n WHERE n.nspname = 'pacht'), false) AS eigentuemer
                    FROM pg_roles r WHERE r.rolname = current_user;""")
                r = cur.fetchone()
        except Exception:  # noqa: BLE001 – die Prüfung darf das Verbinden nicht stören
            return
        if not r or not (r["superuser"] or r["eigentuemer"]):
            return
        art = "Superuser" if r["superuser"] else "Eigentümer des Schemas"
        self._melden_einmal("konto", f"Angemeldet als „{r['name']}“ ({art}). Dieses Konto ist für Installation und "
                            "Datenbank-Update gedacht, nicht für die Tagesarbeit: Bitte eine persönliche Anmeldung "
                            "der Rolle pacht_arbeitsplatz bzw. pacht_verwaltung verwenden (Administrationshandbuch, "
                            "Benutzer und Rechte).", "warning")

    def _betriebsart_pruefen(self) -> "parallelbetrieb.Zustand":
        """Parallelbetrieb mit der Web-Anwendung erkennen (Issue #273): Schema nur lesend prüfen, bei Abweichung
        oder ausdrücklicher Vorgabe nur lesen – Datenbanksitzungen schreibgeschützt, Pachtflächen-Layer gesperrt.
        Ebenso nur lesen, wenn die Anmeldung nur Leserechte hat (Rolle pacht_lesen, Core #9)."""
        c = self.ctx
        dienste = [("Dokumente und Stammdaten", c.stammdaten), ("Flächenprotokoll", c.flaechen_protokoll),
                   ("Pachtflächen beenden", c.pachtflaeche_status), ("Aufgaben", c.aufgaben),
                   ("Gliederung", c.gliederung), ("Nutzungsarten", c.nutzungsarten), ("Vertragsarten", c.vertragsarten),
                   ("Vertragstext", c.vertragstext), ("Verträge kopieren", c.vertrag_kopie),
                   ("Verträge löschen", c.vertrag_loeschen), ("Dokumentprüfung", c.dokument_pruefung),
                   ("Vorgänge", c.vorgaenge), ("Pächter-Paket", c.paechter_paket),
                   ("Pächter-Doubletten", c.paechter_doubletten)]
        try:
            zustand = parallelbetrieb.pruefen(c.db, [(name, d.schema_aktuell) for name, d in dienste])
        except Exception:  # noqa: BLE001 – ohne Prüfung bleibt es beim bisherigen Verhalten
            return parallelbetrieb.Zustand()
        c.db.nur_lesen = zustand.nur_lesen
        lm = c.layer_manager
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN) if lm else None
        if lyr is not None:
            lyr.setReadOnly(zustand.nur_lesen)
        if zustand.meldung() and zustand.meldung() != getattr(self, "_betrieb_gemeldet", ""):
            self._betrieb_gemeldet = zustand.meldung()  # je Zustand nur einmal melden
            c.message("Kommunale Pachtverwaltung", zustand.meldung(), "warning" if zustand.nur_lesen else "info")
        return zustand

    # ------------------------------------------------------------------
    # Bearbeitung mit den QGIS-Werkzeugen (Issue #72)
    # ------------------------------------------------------------------
    def _verbinde_pachtflaechen_layer(self):
        """Nach „Layeränderungen speichern“ im Pachtflächen-Layer aktualisieren und auf das Protokoll hinweisen."""
        lm = self.ctx.layer_manager
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN) if lm else None
        if lyr is self._pf_layer:
            return
        if self._pf_layer is not None:
            try:
                self._pf_layer.committedGeometriesChanges.disconnect(self._pf_geometrien_gespeichert)
                self._pf_layer.afterCommitChanges.disconnect(self._pf_gespeichert)
            except (TypeError, RuntimeError):
                pass
        self._pf_layer = lyr
        if lyr is not None:
            lyr.committedGeometriesChanges.connect(self._pf_geometrien_gespeichert)
            lyr.afterCommitChanges.connect(self._pf_gespeichert)
            lyr.willBeDeleted.connect(self._pf_layer_entfernt)

    def _pf_layer_entfernt(self):
        self._pf_layer = None

    def _pf_geometrien_gespeichert(self, _layer_id, geaendert):
        self._pf_geaendert += len(geaendert)

    def _pf_gespeichert(self):
        if self._pf_geaendert:
            self.ctx.message(
                "Pachtflächen gespeichert",
                f"{self._pf_geaendert} Geometrieänderung(en) im Revisions-Log protokolliert – "
                "Tab Vorgang bzw. Pachtflächen → Bearbeitungen.",
                "success",
            )
        self._pf_geaendert = 0
        self.ctx.data_changed.emit()  # Fläche, Pachtzins, Flurstücksbezüge und Historie neu laden

    def _aufgaben_melden(self):
        """Beim ersten Verbinden einer Sitzung auf fällige Aufgaben hinweisen (Issue #84/#177)."""
        if self._aufgaben_gemeldet:
            return
        try:
            anzahl = len(self.ctx.aufgaben.list_faellig())
        except Exception:  # noqa: BLE001 – Schema fehlt noch (Datenbank-Update) oder keine Rechte
            return
        self._aufgaben_gemeldet = True
        if anzahl:
            self.ctx.message("Aufgaben", f"{anzahl} Aufgabe{'n' if anzahl > 1 else ''} fällig – "
                             "siehe Tab Aufgaben.", "info")

    def _after_dialog(self, accepted: bool):
        if accepted:
            self.ctx.data_changed.emit()

    def load_layers(self):
        ok, msg = self.ctx.layer_manager.load_all_layers()
        if ok:
            self.ctx.message("Kommunale Pachtverwaltung", msg, "success")
            afs.restore_active_preset(self.ctx)
            self.ctx.alkis_filter_changed.emit()
            self.refresh_all()
        else:
            QMessageBox.warning(self.mw, "Layer-Ladefehler", msg)

    def configure_db(self):
        dlg = DbConnectionDialog(self.ctx.db, self.mw)
        if dlg.exec_() == QDialog.Accepted:
            lm = self.ctx.layer_manager
            if lm.get_layer(lm.LAYER_ALKIS_AKTUELL):
                lm.load_all_layers()
            self.refresh_all()

    def new_vertrag(self):
        self._after_dialog(VertragDialog(self.ctx.repo, parent=self.mw).exec_() == QDialog.Accepted)

    def edit_vertrag(self):
        v = self.ctx.current_vertrag
        if v:
            self._after_dialog(VertragDialog(self.ctx.repo, vertrag_data=v, parent=self.mw).exec_() == QDialog.Accepted)

    def vertrag_kopieren(self, vertrag_id: int | None = None) -> list[int]:
        """Dialog „Vertrag kopieren / vervielfältigen“; danach die neuen Verträge zeigen (mehrere gefiltert)."""
        v = self.ctx.current_vertrag
        vid = vertrag_id or (v or {}).get("id")
        if not vid:
            QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
            return []
        try:
            dlg = VertragKopierenDialog(self.ctx, int(vid), parent=self.mw)
        except DatenbankUpdateErforderlich as exc:
            QMessageBox.warning(self.mw, "Vertrag kopieren", str(exc))
            return []
        if dlg.exec_() != QDialog.Accepted or not dlg.neue_ids:
            return []
        return self.nach_kopie(dlg.neue_ids, dlg.u["vertragsnummer"])

    def open_dokument_pruefung(self, aufgabe_id: int | None = None):
        """Dialog „Dokumente der Verträge prüfen“ – vorbelegt mit dem gewählten Vertrag bzw. mit der gespeicherten
        Prüfliste der Aufgabe."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Dokumente prüfen", "Keine Verbindung zur Datenbank.")
            return None
        dlg = DokumentPruefungDialog(self.ctx, self.ctx.current_vertrag, parent=self.mw,
                                     aufgabe_id=aufgabe_id if isinstance(aufgabe_id, int) else None)
        dlg.exec_()
        return dlg

    def open_ordner_import(self):
        """Dialog „Dokumentenordner verarbeiten“ (prüfen, zusammenfassen, nach Rückfrage durchführen)."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Dokumentenordner", "Keine Verbindung zur Datenbank.")
            return None
        dlg = OrdnerImportDialog(self.ctx, parent=self.mw)
        dlg.exec_()
        return dlg

    def vertrag_loeschen(self, vertrag_ids: list[int] | None = None) -> list[str]:
        """Dialog „Vertrag löschen“ für die markierten Verträge der Liste (sonst den gewählten)."""
        if not isinstance(vertrag_ids, (list, tuple)):
            panel = self.navigator.tabs.panel("vertraege") if self.navigator else None
            markiert = [int(v["id"]) for v in (panel.table.selected_payloads() if panel is not None else []) if v]
            gewaehlt = int(self.ctx.current_vertrag["id"]) if self.ctx.current_vertrag else None
            # markierte Verträge der Liste, sofern der gewählte darunter ist – sonst der gewählte Vertrag
            vertrag_ids = markiert if gewaehlt in markiert else ([gewaehlt] if gewaehlt else markiert)
        if not vertrag_ids:
            QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
            return []
        if not darf_loeschen(self.ctx.db):
            QMessageBox.information(self.mw, "Vertrag löschen", NUR_VERWALTUNG)
            return []
        try:
            dlg = VertragLoeschenDialog(self.ctx, vertrag_ids, parent=self.mw)
        except DatenbankUpdateErforderlich as exc:
            QMessageBox.warning(self.mw, "Vertrag löschen", str(exc))
            return []
        if dlg.exec_() != QDialog.Accepted or not dlg.geloescht:
            return []
        return self.nach_loeschen(dlg.geloescht)

    def nach_loeschen(self, nummern: list[str]) -> list[str]:
        if self.ctx.current_vertrag and self.ctx.current_vertrag.get("vertragsnummer") in nummern:
            self.ctx.set_vertrag(None)
        self.ctx.message("Vertrag gelöscht", f"Gelöscht: {', '.join(nummern)} – steht im Löschprotokoll.", "success")
        self.ctx.data_changed.emit()
        if self.ctx.layer_manager:
            self.ctx.layer_manager.refresh_all_layers()
        return nummern

    def nach_kopie(self, ids: list[int], ursprung: str) -> list[int]:
        self.ctx.data_changed.emit()
        if self.ctx.layer_manager:
            self.ctx.layer_manager.refresh_all_layers()
        if len(ids) == 1:
            self.ctx.message("Vertrag kopiert", f"Neuer Vertrag aus {ursprung} angelegt.", "success")
            if self.navigator:
                self.ctx.show_vertrag_requested.emit(int(ids[0]), None)
        else:
            self.ctx.message("Vertrag vervielfältigt", f"{len(ids)} Verträge aus {ursprung} angelegt – die Liste "
                             "zeigt nur diese.", "success")
            self.ctx.vertrag_filter_requested.emit(list(ids), f"neue Verträge aus {ursprung}")
        return ids

    def new_paechter(self):
        self._after_dialog(ParteiDialog(self.ctx.repo, parent=self.mw).exec_() == QDialog.Accepted)

    def zoom_vertrag(self):
        v = self.ctx.current_vertrag
        if v:
            self.ctx.layer_manager.zoom_to_vertrag(v["id"])

    def zoom_flaeche(self):
        f = self.ctx.current_flaeche
        if f:
            self.ctx.layer_manager.zoom_to_pacht_flaeche(f["pacht_flaeche_id"])

    def add_flaeche(self):
        v = self.ctx.current_vertrag
        if not v:
            QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
            return
        dlg = TeilflaecheWizardDialog(self.iface, self.ctx.repo, self.ctx.layer_manager, v, parent=self.mw)
        code = dlg.exec_()
        if code == AUFTEILEN:  # „Flurstück aufteilen …“ aus dem Assistenten (Issue #135)
            self.aufteilen_oeffnen(dlg.aufteilen_gml, vertrag_vorgabe=v)
            return
        self._after_dialog(code == QDialog.Accepted)

    def edit_flaeche(self):
        f, v = self.ctx.current_flaeche, self.ctx.current_vertrag
        if not f or not v:
            QMessageBox.information(self.mw, "Pachtfläche auswählen",
                                    "Bitte wählen Sie zuerst im Tab „Pachtflächen“ ein Pachtlos aus.")
            return
        try:
            dlg = PachtflaecheBearbeitenDialog(self.iface, self.ctx.db, self.ctx.layer_manager,
                                               f["pacht_flaeche_id"], parent=self.mw)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Pachtfläche bearbeiten", str(exc))
            return
        if dlg.exec_() == QDialog.Accepted:
            self.ctx.message("Pachtfläche bearbeitet",
                             f"{dlg.meldung} – im Vorgang protokolliert (Tab Vorgang bzw. Pachtflächen → "
                             "Bearbeitungen).", "success")
            self.ctx.set_vertrag(v, preferred_flaeche_id=f["pacht_flaeche_id"])
            self.ctx.data_changed.emit()

    def pachtflaeche_status(self, aktion: str):
        """Markierte Pachtlose beenden, wieder aktivieren oder endgültig löschen (Issue #75)."""
        v, markiert = self.ctx.current_vertrag, list(self.ctx.ausgewaehlte_flaechen)
        if not v or not markiert:
            QMessageBox.information(self.mw, "Pachtfläche auswählen",
                                    "Bitte markieren Sie im Tab „Pachtflächen“ ein oder mehrere Pachtlose.")
            return
        try:
            dlg = PachtflaecheStatusDialog(self.ctx.pachtflaeche_status, [f["pacht_flaeche_id"] for f in markiert],
                                           aktion, parent=self.mw)
        except ValueError as exc:
            QMessageBox.information(self.mw, "Pachtfläche", str(exc))
            return
        if dlg.exec_() != QDialog.Accepted:
            return
        text = {BEENDEN: "beendet", REAKTIVIEREN: "wieder aktiviert", LOESCHEN: "endgültig gelöscht"}[aktion]
        zusatz = f" {dlg.ergebnis['betrag_bezeichnung']} angepasst." if dlg.ergebnis.get("pacht_angepasst") else ""
        self.ctx.message("Pachtflächen", f"{dlg.ergebnis['anzahl']} Pachtlos/-lose {text} und im Revisions-Log "
                         f"protokolliert – Tab Vorgang.{zusatz}", "success")
        self.ctx.layer_manager.refresh_all_layers()
        self.ctx.set_vertrag(v)
        self.ctx.data_changed.emit()

    def pachtlose_verschmelzen(self):
        """Markierte angrenzende Pachtlose des Vertrags zu einem verschmelzen (Issue #146)."""
        v, markiert = self.ctx.current_vertrag, list(self.ctx.ausgewaehlte_flaechen)
        if not v or len(markiert) < 2:
            QMessageBox.information(self.mw, "Pachtlose verschmelzen",
                                    "Bitte markieren Sie im Tab „Pachtflächen“ mindestens zwei angrenzende Pachtlose "
                                    "(Strg+Klick).")
            return
        try:
            dlg = PachtflaecheVerschmelzenDialog(self.ctx.pachtflaeche_status,
                                                 [f["pacht_flaeche_id"] for f in markiert], parent=self.mw)
        except ValueError as exc:
            QMessageBox.information(self.mw, "Pachtlose verschmelzen", str(exc))
            return
        if dlg.exec_() != QDialog.Accepted:
            return
        erg = dlg.ergebnis
        self.ctx.message("Pachtflächen", f"{len(erg['geloescht']) + 1} Pachtlose zu „{erg['los_bezeichnung']}“ "
                         "verschmolzen und im Vorgang protokolliert – Tab Vorgang.", "success")
        self.ctx.layer_manager.refresh_all_layers()
        self.ctx.set_vertrag(v, preferred_flaeche_id=erg["pacht_flaeche_id"])
        self.ctx.data_changed.emit()

    def gliederung_flurstueck(self) -> str | None:
        """Flurstück für die Gliederung: Tab Flurstücke (Auswahl bzw. Abfrage), sonst Auswahl im ALKIS-Layer."""
        panel = self.navigator.tabs.panel("flurstuecke") if self.navigator else None
        kandidaten = panel.gliederung_kandidaten() if panel else []
        lm = self.ctx.layer_manager
        lyr = lm.get_layer(lm.LAYER_ALKIS_AKTUELL) if lm and not kandidaten else None
        if lyr is not None and lyr.selectedFeatureCount():
            kandidaten = [str(f["gml_id"]) for f in lyr.selectedFeatures()]
        return kandidaten[0] if kandidaten else None

    def gliederung_flurstuecke(self) -> list[str]:
        """Alle in der Karte bzw. im Tab Flurstücke ausgewählten Flurstücke (sonst das zuletzt abgefragte)."""
        panel = self.navigator.tabs.panel("flurstuecke") if self.navigator else None
        kandidaten = list(panel.gliederung_kandidaten()) if panel else []
        lm = self.ctx.layer_manager
        lyr = lm.get_layer(lm.LAYER_ALKIS_AKTUELL) if lm and not kandidaten else None
        if lyr is not None and lyr.selectedFeatureCount():
            kandidaten = [str(f["gml_id"]) for f in lyr.selectedFeatures()]
        return list(dict.fromkeys(kandidaten))

    def open_gliederung(self):
        gml = self.gliederung_flurstueck()
        if not gml:
            QMessageBox.information(self.mw, "Gliederung des Flurstücks",
                                    "Bitte zuerst ein Flurstück in der Karte auswählen oder abfragen "
                                    "(Tab Flurstücke: Suche, Auswahl oder „Vertrag in Karte klicken“).")
            return
        self.gliederung_oeffnen(gml)

    def gliederung_oeffnen(self, gml: str):
        """Dialog „Gliederung des Flurstücks“ für dieses Flurstück (auch aus der Reparatur)."""
        try:
            dlg = GliederungDialog(self.ctx, gml, parent=self.mw)
        except DatenbankUpdateErforderlich as exc:
            QMessageBox.warning(self.mw, "Gliederung des Flurstücks", str(exc))
            return
        geaendert = False
        while True:
            code = dlg.exec_()
            geaendert = geaendert or dlg.geaendert
            if code != AUFTEILEN:
                break
            self.aufteilen_oeffnen(gml)  # danach die Gliederung erneut zeigen (Issue #135)
            dlg = GliederungDialog(self.ctx, gml, parent=self.mw)
        if geaendert:
            self.ctx.data_changed.emit()

    def aufteilen_flurstueck(self):
        """Flurstück(e) für „Flurstück aufteilen“: Aufgaben-Tab (markierte Doppelverpachtung), Tab Flurstücke bzw.
        Kartenauswahl – mehrere ausgewählte Flurstücke werden gemeinsam aufgeteilt (Liste) –, sonst das bzw. die
        Flurstücke des markierten Pachtloses. Liefert eine gml_id, eine Liste oder None."""
        tabs = self.navigator.tabs if self.navigator else None
        aktiv = tabs.currentWidget() if tabs else None
        if aktiv is not None and getattr(aktiv, "panel_id", "") == "aufgaben":
            gml = aktiv.doppelverpachtung_kandidat()
            if gml:
                return gml
        mehrere = self.gliederung_flurstuecke()
        if mehrere:
            return mehrere[0] if len(mehrere) == 1 else mehrere
        f = self.ctx.current_flaeche
        if f and f.get("pacht_flaeche_id"):
            gml_ids = self.ctx.repo.flurstuecke_der_pachtflaechen([int(f["pacht_flaeche_id"])])
            if len(gml_ids) == 1:
                return gml_ids[0]
            if gml_ids:
                with self.ctx.db.get_cursor() as cur:
                    cur.execute("SELECT gml_id, zaehler::text || COALESCE('/' || nenner::text, '') AS nr "
                                "FROM public.ax_flurstueck WHERE gml_id = ANY(%s) AND endet IS NULL ORDER BY zaehler, nenner;",
                                (gml_ids,))
                    einzeln = {f"Flurstück {r['nr']}": r["gml_id"] for r in cur.fetchall()}
                alle = f"alle {len(einzeln)} Flurstücke gemeinsam"
                text, ok = QInputDialog.getItem(self.mw, "Flurstück aufteilen", "Das Pachtlos liegt auf mehreren "
                                                "Flurstücken – was soll aufgeteilt werden?",
                                                [alle] + list(einzeln), 0, False)
                if not ok:
                    return None
                return list(einzeln.values()) if text == alle else einzeln.get(text)
        return None

    def open_gliederung_reparatur(self):
        """Wartung: Gliederungen aller Flurstücke prüfen und reparieren."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Gliederung prüfen", "Keine Verbindung zur Datenbank.")
            return
        GliederungReparaturDialog(self.ctx, gliederung_oeffnen=self.gliederung_oeffnen, parent=self.mw).exec_()

    def open_info(self):
        """Dialog „Über die Pachtverwaltung“."""
        InfoDialog(self.ctx.db if self.ctx.connected else None, parent=self.mw).exec_()

    def neue_aufgabe(self):
        """Freie Aufgabe anlegen (Issue #177) und den Tab Aufgaben zeigen."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Neue Aufgabe", "Keine Verbindung zur Datenbank.")
            return
        if AufgabeDialog(self.ctx.aufgaben, parent=self.mw).exec_():
            self.ctx.data_changed.emit()
            self._ensure_docks()
            self.navigator.tabs.show_panel("aufgaben")

    def aufgabe_aus_kriterien(self):
        """Aufgabe aus dem Kriterien-Baukasten (Issue #177, Teil 4) und den Tab Aufgaben zeigen."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Aufgabe", "Keine Verbindung zur Datenbank.")
            return
        if aufgabe_aus_kriterien_anlegen(self.mw, self.ctx):
            self._ensure_docks()
            self.navigator.tabs.show_panel("aufgaben")

    def pachtlose_fuer_aufgabe(self) -> list[int]:
        """Im Tab Pachtflächen markierte Pachtlose, sonst die in der Karte ausgewählten Pachtflächen."""
        markiert = [int(f["pacht_flaeche_id"]) for f in self.ctx.ausgewaehlte_flaechen if f.get("pacht_flaeche_id")]
        if markiert:
            return markiert
        lm = self.ctx.layer_manager
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN) if lm else None
        if lyr is None or lyr.fields().indexOf("id") < 0:
            return []
        return [int(f["id"]) for f in lyr.selectedFeatures() if f["id"] is not None]

    def aufgabe_fuer_pachtlose(self):
        """Aufgabe mit markierten bzw. in der Karte ausgewählten Pachtlosen als Liste (Issue #177)."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Aufgabe", "Keine Verbindung zur Datenbank.")
            return
        if aufgabe_aus_auswahl_anlegen(self.mw, self.ctx, PACHTLOS, self.pachtlose_fuer_aufgabe()):
            self._ensure_docks()
            self.navigator.tabs.show_panel("aufgaben")

    def open_statistik(self):
        """Nicht modales Fenster „Statistik“ (Issue #202); ein zweiter Aufruf holt es nach vorn und aktualisiert."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Statistik", "Keine Verbindung zur Datenbank.")
            return None
        dlg = getattr(self, "_statistik_dlg", None)
        try:
            if dlg is not None and dlg.isVisible():
                dlg.aktualisieren()
                dlg.raise_()
                dlg.activateWindow()
                return dlg
        except RuntimeError:
            pass
        self._statistik_dlg = StatistikFenster(self.ctx, parent=self.mw)
        self._statistik_dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        self._statistik_dlg.show()
        return self._statistik_dlg

    def open_vorgang(self, objekt_art: str | None = None, schluessel=None):
        """Vorgangsakte – ohne Angabe die des gewählten Vertrags (nicht modal)."""
        from .vorgang_dialog import vorgang_zeigen

        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Vorgang", "Keine Verbindung zur Datenbank.")
            return None
        if not isinstance(objekt_art, str):
            v = self.ctx.current_vertrag
            if not v:
                QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
                return None
            objekt_art, schluessel = "VERTRAG", v["id"]
        return vorgang_zeigen(self.ctx, objekt_art, schluessel, self.mw)

    def open_paechter_doubletten(self):
        """Suchlauf „Pächter-Doubletten“ (Issue #254)."""
        from .paechter_doubletten_dialog import DoublettenSuchlaufDialog

        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Pächter-Doubletten", "Keine Verbindung zur Datenbank.")
            return None
        dlg = DoublettenSuchlaufDialog(self.ctx, parent=self.mw)
        dlg.exec_()
        return dlg

    def open_paechter_paket(self, partei_ids: list[int] | None = None):
        """Dialog „Pächter-Pakete erzeugen“ – vorbelegt mit den übergebenen bzw. dem Pächter des gewählten Vertrags."""
        from .paechter_paket_dialog import PaechterPaketDialog

        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Pächter-Pakete", "Keine Verbindung zur Datenbank.")
            return None
        if not isinstance(partei_ids, list):
            v = self.ctx.current_vertrag
            partei_ids = [v["paechter_id"]] if v and v.get("paechter_id") else []
        dlg = PaechterPaketDialog(self.ctx, partei_ids, parent=self.mw)
        dlg.exec_()
        return dlg

    def open_vorgang_journal(self):
        """Vorgangsjournal (nicht modal)."""
        from .vorgang_journal import VorgangJournalDialog

        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Vorgangsjournal", "Keine Verbindung zur Datenbank.")
            return None
        try:
            dlg = VorgangJournalDialog(self.ctx, parent=self.mw)
        except Exception as exc:  # noqa: BLE001 – z. B. Vorgänge noch nicht eingerichtet
            QMessageBox.warning(self.mw, "Vorgangsjournal", str(exc))
            return None
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.show()
        return dlg

    def open_kartenkopie(self):
        """Dialog „Kartenkopie“ – Auswahl nach dem Kartenfilter bzw. einer Filtervorlage."""
        if not self.ctx.connected:
            QMessageBox.information(self.mw, "Kartenkopie", "Keine Verbindung zur Datenbank.")
            return None
        try:
            dlg = KartenkopieDialog(self.ctx, QgsProject.instance(), parent=self.mw)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Kartenkopie", f"Die Kartenkopie kann nicht vorbereitet werden:\n{exc}")
            return None
        dlg.exec_()
        return dlg

    def open_raeumliche_abfrage(self):
        """Nicht modaler Dialog „Räumliche Abfrage“ (Issue #168); ein zweiter Aufruf holt ihn nach vorn."""
        dlg = getattr(self, "_abfrage_dlg", None)
        try:
            if dlg is not None and dlg.isVisible():
                dlg.raise_()
                dlg.activateWindow()
                return dlg
        except RuntimeError:
            pass
        self._abfrage_dlg = RaeumlicheAbfrageDialog(self.ctx, parent=self.mw)
        self._abfrage_dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        self._abfrage_dlg.show()
        return self._abfrage_dlg

    def open_flurstueck_aufteilen(self):
        gml = self.aufteilen_flurstueck()
        if not gml:
            QMessageBox.information(self.mw, "Flurstück aufteilen",
                                    "Bitte zuerst ein Flurstück – oder mehrere aneinandergrenzende – in der Karte "
                                    "auswählen oder abfragen (Tab Flurstücke) oder ein Pachtlos im Tab „Pachtflächen“ "
                                    "markieren.")
            return
        self.aufteilen_oeffnen(gml)

    def aufteilen_oeffnen(self, gml, vertrag_vorgabe: dict | None = None):
        """Assistent „Flurstück aufteilen“ für dieses Flurstück (Issue #135) bzw. mehrere aneinandergrenzende
        Flurstücke gemeinsam (Liste)."""
        try:
            dlg = FlurstueckAufteilenDialog(self.ctx, gml, parent=self.mw,
                                            vertrag_vorgabe=vertrag_vorgabe or self.ctx.current_vertrag)
        except DatenbankUpdateErforderlich as exc:
            QMessageBox.warning(self.mw, "Flurstück aufteilen", str(exc))
            return
        except ValueError as exc:
            QMessageBox.warning(self.mw, "Flurstück aufteilen", str(exc))
            return
        dlg.exec_()
        if dlg.geaendert:
            self.ctx.data_changed.emit()

    def open_stammdaten(self):
        try:
            if StammdatenDialog(self.ctx.stammdaten, parent=self.mw).exec_() == QDialog.Accepted:
                self.ctx.data_changed.emit()  # z. B. geänderte Pachtzinsberechnung (Issue #91)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Stammdaten", f"Die Stammdaten konnten nicht geladen werden:\n{exc}")

    def add_sonstiges_dokument(self):
        v = self.ctx.current_vertrag
        if not v:
            QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
            return
        dlg = SonstigesDokumentDialog(self.ctx.dokumente, v, parent=self.mw)
        if dlg.exec_() == QDialog.Accepted:
            self.ctx.message("Dokument hinzugefügt", dlg.werte()["bezeichnung"], "success")
            self.ctx.data_changed.emit()

    def create_lageplan(self):
        v = self.ctx.current_vertrag
        if not v:
            QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
            return
        try:
            dlg = LageplanDialog(self.ctx, v, QgsProject.instance(), parent=self.mw)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Lageplan", f"Der Lageplan kann nicht vorbereitet werden:\n{exc}")
            return
        if dlg.exec_() == QDialog.Accepted:
            n = len(dlg.erzeugt)
            self.ctx.message("Lageplan erzeugt",
                             f"{v['vertragsnummer']}: {n} Blatt als Dokument gespeichert.", "success")
            self.ctx.data_changed.emit()
            if self.detail:
                self.detail.setVisible(True)
                self.detail.tabs.show_panel("dokumente")

    def merge_vertraege(self):
        v = self.ctx.current_vertrag
        if not v:
            QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
            return
        if not darf_loeschen(self.ctx.db):  # die Quellverträge werden gelöscht (Core #9)
            QMessageBox.information(self.mw, "Verträge zusammenführen", NUR_VERWALTUNG)
            return
        try:
            dlg = ZusammenfuehrungDialog(self.ctx.zusammenfuehrung, v, parent=self.mw)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Verträge zusammenführen", f"Die Verträge können nicht geladen werden:\n{exc}")
            return
        if len(dlg.vertraege) < 2:
            QMessageBox.information(self.mw, "Verträge zusammenführen",
                                    "Der Pächter hat nur diesen einen (aktuellen) Vertrag – es gibt nichts zusammenzuführen.")
            return
        if dlg.exec_() != QDialog.Accepted or not dlg.ergebnis:
            return
        e = dlg.ergebnis
        self.ctx.message("Verträge zusammengeführt",
                         f"{', '.join(e['geloescht'])} → {e['ziel']}: {e['pachtflaechen']} Pachtlos(e), "
                         f"{e['dokumente']} Dokument(e) übernommen.", "success")
        self.ctx.data_changed.emit()
        if self.navigator:
            self.ctx.show_vertrag_requested.emit(int(e["ziel_id"]), None)
        if e["lageplaene_geloescht"] and QMessageBox.question(
                self.mw, "Lageplan", f"Die Lagepläne der zusammengeführten Verträge wurden entfernt.\n"
                                     f"Lageplan für {e['ziel']} jetzt neu erzeugen?") == QMessageBox.Yes:
            self.create_lageplan()

    def open_vertragstext(self):
        """Vertragstext des gewählten Vertrags erstellen bzw. bearbeiten (Issue #152)."""
        v = self.ctx.current_vertrag
        if not v:
            QMessageBox.information(self.mw, "Vertrag auswählen", "Bitte wählen Sie zuerst einen Pachtvertrag aus.")
            return
        try:
            dlg = VertragstextDialog(self.ctx, v, parent=self.mw)
        except DatenbankUpdateErforderlich as exc:
            QMessageBox.warning(self.mw, "Vertragstext", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Vertragstext", f"Der Vertragstext kann nicht geöffnet werden:\n{exc}")
            return
        dlg.exec_()
        if dlg.gespeichert:
            self.ctx.data_changed.emit()

    def import_vertragsscan(self):
        pfad, _ = QFileDialog.getOpenFileName(self.mw, "Vertragsscan einlesen", str(QSettings().value(S_SCAN_DIR, "")),
                                              "PDF-Dokumente (*.pdf *.PDF)")
        if not pfad:
            return
        QSettings().setValue(S_SCAN_DIR, pfad.replace("\\", "/").rsplit("/", 1)[0])
        try:
            dlg = VertragsscanDialog(self.ctx, self.ctx.vertragsscan, pfad,
                                     vorgabe_vertrag=self.ctx.current_vertrag, parent=self.mw)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Vertragsscan", f"Der Vertragsscan kann nicht vorbereitet werden:\n{exc}")
            return
        if dlg.exec_() != QDialog.Accepted or not dlg.ergebnis_vertrag_id:
            return
        self.ctx.message("Vertragsscan", "Neuer Vertrag (Entwurf) angelegt und Scan gespeichert." if dlg.ergebnis_neu
                         else "Scan dem Vertrag als neue Version zugeordnet.", "success")
        self.ctx.data_changed.emit()
        if self.navigator:
            self.ctx.show_vertrag_requested.emit(int(dlg.ergebnis_vertrag_id), None)
        if self.detail:
            self.detail.setVisible(True)
            self.detail.tabs.show_panel("dokumente")

    def open_fortfuehrung(self):
        FortfuehrungDialog(self.ctx.repo, self.ctx.layer_manager, parent=self.mw).exec_()
        self.ctx.data_changed.emit()

    def open_alkis_rules(self):
        if AlkisFilterDialog(self.ctx.repo, self.ctx.layer_manager, parent=self.mw).exec_() == QDialog.Accepted:
            self.ctx.alkis_filter_changed.emit()

    def open_excel_import(self):
        self._after_dialog(
            ExcelImportDialog(self.ctx.db, self.ctx.layer_manager, parent=self.mw).exec_() == QDialog.Accepted
        )

    def open_gpkg_transfer(self):
        dlg = GeoPackageTransferDialog(self.ctx.db, self.ctx.repo, self.ctx.layer_manager, parent=self.mw)
        self._after_dialog(dlg.exec_() == QDialog.Accepted)

    # ------------------------------------------------------------------
    # Visueller Vertrags-Picker (Issue #7)
    # ------------------------------------------------------------------
    def toggle_picker(self, checked: bool):
        canvas = self.iface.mapCanvas() if self.iface else None
        if not canvas:
            return
        if checked:
            self._ensure_docks()
            self.previous_map_tool = canvas.mapTool()
            if self.picker_tool is None:
                self.picker_tool = VertragPickerMapTool(canvas)
                self.picker_tool.setAction(self.actions.get("picker"))
                self.picker_tool.pointPicked.connect(self._on_point_picked)
                self.picker_tool.deactivatedSignal.connect(self._on_picker_deactivated)
            canvas.setMapTool(self.picker_tool)
            self.ctx.message("Vertrags-Picker aktiv", "Klicken Sie in der Karte auf ein Flurstück oder eine Pachtfläche.")
        else:
            self._deactivate_picker()

    def _deactivate_picker(self):
        canvas = self.iface.mapCanvas() if self.iface else None
        if canvas and self.picker_tool and canvas.mapTool() == self.picker_tool:
            if self.previous_map_tool:
                canvas.setMapTool(self.previous_map_tool)
            else:
                canvas.unsetMapTool(self.picker_tool)

    def _on_picker_deactivated(self):
        act = self.actions.get("picker")
        if act and act.isChecked():
            act.blockSignals(True)
            act.setChecked(False)
            act.blockSignals(False)

    def _on_point_picked(self, x: float, y: float):
        try:
            res = self.ctx.repo.find_vertraege_at_point(x, y)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self.mw, "Abfragefehler", f"Fehler bei der räumlichen Vertragsabfrage:\n{exc}")
            return
        flst = res.get("flurstueck")
        vertraege = res.get("vertraege") or []
        lm = self.ctx.layer_manager
        alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
        if alkis and flst and flst.get("ogc_fid"):
            alkis.selectByIds([int(flst["ogc_fid"])])
        if not flst and not vertraege:
            self.ctx.message("Kein Flurstück", f"An der Position ({x:.1f} / {y:.1f}) liegt kein Flurstück und keine Pachtfläche.",
                             "warning")
            return
        self._handle_pick_result(flst, vertraege)

    def pick_from_selection(self):
        lm = self.ctx.layer_manager
        alkis = lm.get_layer(lm.LAYER_ALKIS_AKTUELL)
        pacht = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
        if not alkis and not pacht:
            QMessageBox.warning(self.mw, "Layer nicht geladen",
                                "Die GIS-Layer sind noch nicht geladen. Bitte zuerst „GIS-Layer laden“ ausführen.")
            return
        active = self.iface.activeLayer()
        allowed = {lm.LAYER_ALKIS_AKTUELL, lm.LAYER_PACHT_FLAECHEN}
        if active is None or active.name() not in allowed:
            QMessageBox.warning(
                self.mw, "Falscher Layer ausgewählt",
                f"Aktiver Layer: '{active.name() if active else 'kein Layer'}'.\n\n"
                f"Bitte wählen Sie im Layerbaum '{lm.LAYER_ALKIS_AKTUELL}' oder '{lm.LAYER_PACHT_FLAECHEN}' "
                f"oder nutzen Sie „Vertrag in Karte klicken“.",
            )
            return
        feats = active.selectedFeatures()
        if not feats:
            QMessageBox.information(self.mw, "Keine Fläche ausgewählt",
                                    f"Im Layer '{active.name()}' ist kein Objekt ausgewählt.")
            return
        feat = feats[0]
        names = feat.fields().names()
        if active.name() == lm.LAYER_ALKIS_AKTUELL:
            res = self.ctx.repo.find_vertraege_by_alkis_flurstueck(
                ogc_fid=int(feat["ogc_fid"] if "ogc_fid" in names else feat.id()))
        else:
            res = self.ctx.repo.find_vertraege_by_pacht_flaeche_id(int(feat["id"] if "id" in names else feat.id()))
        self._ensure_docks()
        self._handle_pick_result(res.get("flurstueck"), res.get("vertraege") or [])

    def _handle_pick_result(self, flst, vertraege):
        self.ctx.flurstueck_picked.emit(flst, vertraege)
        if not vertraege:
            # Kein Vertrag: Flurstücksinfo im Tab „Flurstücke“ anzeigen statt Modal-Dialog
            self.navigator.setVisible(True)
            self.navigator.tabs.show_panel("flurstuecke")
            self.ctx.message("Kein Pachtvertrag",
                             "Für diese Fläche existiert kein Pachtvertrag – Details im Tab „Flurstücke“.", "info")
            return
        unique = {v["vertrag_id"] for v in vertraege}
        if len(unique) == 1:
            hit = vertraege[0]
            self._show_hit(hit)
            self.ctx.message("Pachtvertrag ausgewählt", f"{hit['vertragsnummer']} ({hit['paechter_name']})", "success")
            return
        dlg = MultiVertragSelectionDialog(flst, vertraege, parent=self.mw)
        if dlg.exec_() == QDialog.Accepted:
            if dlg.filter_all_for_flurstueck and flst:
                self.navigator.tabs.show_panel("vertraege")
                self.ctx.search_requested.emit(f"Flst. {flst['flurstuecksnummer_kurz']}")
            elif dlg.selected_entry:
                self._show_hit(dlg.selected_entry)

    def _show_hit(self, hit: dict):
        pf = int(hit["pacht_flaeche_id"]) if hit.get("pacht_flaeche_id") else None
        self.navigator.setVisible(True)
        self.ctx.show_vertrag_requested.emit(int(hit["vertrag_id"]), pf)
        lm = self.ctx.layer_manager
        lyr = lm.get_layer(lm.LAYER_PACHT_FLAECHEN)
        if lyr and pf is not None:
            lyr.selectByIds([pf])
        if self.detail and not self.detail.isVisible():
            self.detail.setVisible(True)
        if self.detail:
            self.detail.tabs.show_panel("flaechen")
