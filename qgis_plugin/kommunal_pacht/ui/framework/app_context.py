# -*- coding: utf-8 -*-
"""
AppContext: gemeinsamer Zustand und Kommunikationsbus aller Panels.

Panels kennen sich gegenseitig nicht, sondern kommunizieren ausschließlich über
die Signale dieses Objekts (lose Kopplung). Neue Funktionen können sich so
einklinken, ohne bestehenden Code zu verändern.
"""

from qgis.PyQt.QtCore import QObject, pyqtSignal


class AppContext(QObject):
    """Zentrale Services + Auswahlzustand der Fachschale."""

    # Ausgewählter Vertrag (dict aus PachtRepository.list_vertraege) oder None
    vertrag_selected = pyqtSignal(object)
    # Ausgewählte Pachtfläche (dict aus list_flaechen_for_vertrag) oder None
    flaeche_selected = pyqtSignal(object)
    # Anforderung: Vertrag (und optional Pachtfläche) in der UI anzeigen (vertrag_id, pacht_flaeche_id|None)
    show_vertrag_requested = pyqtSignal(int, object)
    # Anforderung: Vertragsliste nach Text filtern (z. B. "Flst. 255/2")
    search_requested = pyqtSignal(str)
    # Daten wurden verändert (Neuanlage, Import, Fortführung ...) -> alle Panels neu laden
    data_changed = pyqtSignal()
    # Verbindungsstatus (ok, Meldungstext)
    connection_changed = pyqtSignal(bool, str)
    # Anzahl offener Aufgaben (z. B. Fortführungskonflikte) für Badges
    tasks_count_changed = pyqtSignal(int)
    # ALKIS-Kartenfilter geändert
    alkis_filter_changed = pyqtSignal()
    # Flurstück per Kartenklick/Auswahl abgefragt (flurstueck-dict|None, vertraege-list)
    flurstueck_picked = pyqtSignal(object, object)
    #: Detail-Tab anzeigen (panel_id), z. B. „dokumente“ (Issue #33)
    detail_panel_requested = pyqtSignal(str)
    # Navigator: Tab „Pächter“ öffnen und diesen Pächter auswählen (partei_id, Issue #78)
    partei_requested = pyqtSignal(int)
    # Vertragsliste auf diese Verträge filtern (IDs, Bezeichnung des Filters; Issue #168)
    vertrag_filter_requested = pyqtSignal(object, str)
    # Assistent „Flurstück aufteilen“ für dieses Flurstück öffnen (gml_id; Issue #135)
    flurstueck_aufteilen_requested = pyqtSignal(str)

    def __init__(self, iface, db, repo, layer_manager, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.db = db
        self.repo = repo
        self.layer_manager = layer_manager
        self.current_vertrag: dict | None = None
        self.current_flaeche: dict | None = None
        # alle im Tab Pachtflächen markierten Lose (Mehrfachauswahl, z. B. zum Beenden; Issue #75)
        self.ausgewaehlte_flaechen: list[dict] = []
        self.preferred_flaeche_id: int | None = None
        self.connected = False
        # Stammdaten „Pachtzinsberechnung“ (Issue #91): False = Jahrespacht wie am Vertrag erfasst
        self.pachtzins_berechnet = False
        self.actions = None  # wird vom Controller gesetzt (ActionRegistry)
        self.stammdaten = None  # StammdatenService (Controller)
        self.dokumente = None  # DokumentService (Controller)
        self.vertragsscan = None  # VertragsscanService (Controller, Issue #22)
        self.zusammenfuehrung = None  # ZusammenfuehrungService (Controller, Issue #27)
        self.gliederung = None  # GliederungService (Controller, Issue #90)
        self.vertragsarten = None  # VertragsartService (Controller, Issue #143)
        self.nutzungsarten = None  # NutzungsartService (Controller, Issue #165)
        self.vertragstext = None  # VertragstextService (Controller, Issue #152)

    # --- Auswahl ----------------------------------------------------------
    def set_vertrag(self, vertrag: dict | None, preferred_flaeche_id: int | None = None):
        self.current_vertrag = vertrag
        self.current_flaeche = None
        self.ausgewaehlte_flaechen = []
        # Wird vom Pachtflächen-Panel nach dem Laden ausgewertet (z. B. nach Kartenklick)
        self.preferred_flaeche_id = preferred_flaeche_id
        self.vertrag_selected.emit(vertrag)

    def set_flaeche(self, flaeche: dict | None, ausgewaehlt: list[dict] | None = None):
        self.current_flaeche = flaeche
        self.ausgewaehlte_flaechen = list(ausgewaehlt) if ausgewaehlt is not None else ([flaeche] if flaeche else [])
        self.flaeche_selected.emit(flaeche)

    # --- Hilfen -----------------------------------------------------------
    def message(self, title: str, text: str, level: str = "info"):
        """Nicht-blockierende Meldung in der QGIS-Message-Bar."""
        if not self.iface or not self.iface.messageBar():
            return
        bar = self.iface.messageBar()
        method = {"success": "pushSuccess", "warning": "pushWarning", "critical": "pushCritical"}.get(level, "pushInfo")
        push = getattr(bar, method, None) or getattr(bar, "pushInfo", None) or getattr(bar, "pushSuccess", None)
        if push:
            push(title, text)
