# -*- coding: utf-8 -*-
"""
Dock-Widgets der Fachschale:

- NavigatorDock (rechts, schmal): Statuszeile + Tabs (Verträge, Pächter, Flurstücke, Aufgaben …)
- DetailDock (unten, breit):      Kopfzeile mit Vertrag + Tabs (Übersicht, Pachtflächen, Historie …)

Die Tabs werden aus der Panel-Registry erzeugt (erweiterbar ohne Änderung dieser Datei).
"""

from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.richtext import esc
from .framework import TARGET_DETAIL, TARGET_NAVIGATOR, panels_for
from .framework.actions import theme_icon
from .hilfe_fenster import zeige_hilfe

SETTINGS_TAB = "kommunal_pacht/ui/tab/"


class _PanelTabs(QTabWidget):
    """Tab-Container: lädt Panels lazy (nur sichtbarer Tab wird sofort aktualisiert)."""

    def __init__(self, ctx, target: str, parent=None, show_icons: bool = True):
        super().__init__(parent)
        self.ctx = ctx
        self.target = target
        self.setDocumentMode(True)
        self.setUsesScrollButtons(True)
        # Tab-Texte nie abkürzen (Lesbarkeit) – notfalls Scroll-Pfeile
        self.setElideMode(Qt.ElideNone)
        self.panels = []
        self._dirty: set = set()
        self._vorher = None  # zuletzt sichtbares Panel (Suchtext beim Verlassen leeren, Issue #102)
        self._sprung = False  # Tabwechsel durch die Anwendung (z. B. „Verträge zum Flurstück“)
        for cls in panels_for(target):
            panel = cls(ctx, self)
            icon = panel.icon() if show_icons else QIcon()
            idx = self.addTab(panel, icon, panel.title)
            self.setTabToolTip(idx, panel.tooltip or panel.title)
            panel.badge_changed.connect(lambda text, p=panel: self.setTabText(self.indexOf(p), text))
            self.panels.append(panel)
        # „?“ in der Ecke der Tab-Leiste: Hilfe zum aktiven Tab (Issue #121; F1 belegt QGIS im Hauptfenster)
        self.btn_hilfe = QToolButton(self)
        self.btn_hilfe.setIcon(theme_icon("hilfe"))
        self.btn_hilfe.setAutoRaise(True)
        self.btn_hilfe.setToolTip("Hilfe zum aktiven Tab – öffnet die Bedienungsanleitung an der passenden Stelle")
        self.btn_hilfe.clicked.connect(self.hilfe_zeigen)
        self.setCornerWidget(self.btn_hilfe, Qt.TopRightCorner)

        last = QSettings().value(SETTINGS_TAB + target, "")
        for p in self.panels:
            if p.panel_id == last:
                self.setCurrentWidget(p)
        self._vorher = self.currentWidget()
        self.currentChanged.connect(self._on_current_changed)

    def hilfe_zeigen(self) -> bool:
        p = self.currentWidget()
        return zeige_hilfe(self, p.hilfe_id) if p is not None and p.hilfe_id else False

    def panel(self, panel_id: str):
        return next((p for p in self.panels if p.panel_id == panel_id), None)

    def show_panel(self, panel_id: str, suche_leeren: bool = False):
        """Panel zeigen. Sprünge der Anwendung lassen die Suche des verlassenen Tabs stehen (Issue #102)."""
        p = self.panel(panel_id)
        if p:
            self._sprung = not suche_leeren
            try:
                self.setCurrentWidget(p)
            finally:
                self._sprung = False

    def refresh_all(self, lazy: bool = True):
        for p in self.panels:
            if not lazy or p is self.currentWidget() or getattr(p, "always_refresh", False):
                p.refresh()
                self._dirty.discard(p)
            else:
                self._dirty.add(p)

    def set_data_mode(self, data_mode: bool):
        for p in self.panels:
            p.set_data_mode(data_mode)

    def _on_current_changed(self, _idx):
        p = self.currentWidget()
        vorher, self._vorher = self._vorher, p
        if vorher is not None and vorher is not p and not self._sprung:
            vorher.suche_leeren()
        if p is None:
            return
        QSettings().setValue(SETTINGS_TAB + self.target, p.panel_id)
        if p in self._dirty:
            p.refresh()
            self._dirty.discard(p)


class NavigatorDock(QDockWidget):
    def __init__(self, ctx, parent=None):
        super().__init__("Pachtverwaltung", parent)
        self.setObjectName("KommunalPachtNavigatorDock")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.ctx = ctx

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)

        # Statuszeile: DB-Ampel, Fortführungs-Badge, Aktualisieren
        status = QHBoxLayout()
        status.setContentsMargins(4, 0, 0, 0)
        self.lbl_db = QLabel("● Prüfe Verbindung …")
        self.lbl_db.setToolTip("Status der PostGIS-Verbindung")
        self.btn_tasks = QToolButton()
        self.btn_tasks.setAutoRaise(True)
        self.btn_tasks.setIcon(theme_icon("tab_aufgaben"))
        self.btn_tasks.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_tasks.setToolTip("Offene ALKIS-Fortführungen – Klick öffnet die Aufgabenliste")
        self.btn_tasks.setStyleSheet("QToolButton { color: #e74c3c; font-weight: bold; }")
        self.btn_tasks.setVisible(False)
        self.btn_tasks.clicked.connect(lambda: self.tabs.show_panel("aufgaben", suche_leeren=True))
        ctx.partei_requested.connect(self._zeige_partei)
        status.addWidget(self.lbl_db, 1)
        status.addWidget(self.btn_tasks)
        for aid in ("data_mode", "refresh"):
            act = ctx.actions.get(aid)
            if act:
                b = QToolButton()
                b.setDefaultAction(act)
                b.setAutoRaise(True)
                status.addWidget(b)
        lay.addLayout(status)

        # schmales Dock: Tabs ohne Icons, damit alle Beschriftungen vollständig lesbar bleiben
        self.tabs = _PanelTabs(ctx, TARGET_NAVIGATOR, self, show_icons=False)
        lay.addWidget(self.tabs, 1)
        self.setWidget(body)

        ctx.connection_changed.connect(self._on_connection)
        ctx.tasks_count_changed.connect(self._on_tasks)
        ctx.show_vertrag_requested.connect(lambda *_: self.tabs.show_panel("vertraege"))
        ctx.vertrag_filter_requested.connect(lambda *_: self.tabs.show_panel("vertraege"))

    def _on_connection(self, ok: bool, text: str):
        color = "#27ae60" if ok else "#e74c3c"
        self.lbl_db.setText(f"<span style='color:{color};'>●</span> {esc(text)}")

    def _on_tasks(self, count: int):
        self.btn_tasks.setText(str(count))
        self.btn_tasks.setVisible(count > 0)

    def _zeige_partei(self, partei_id: int):
        """Tab „Pächter“ öffnen und den Pächter auswählen (Doppelklick in der Vertragsliste, Issue #78)."""
        self.setVisible(True)
        self.raise_()
        self.tabs.show_panel("paechter")
        panel = self.tabs.panel("paechter")
        if panel:
            panel.zeige_partei(partei_id)


class DetailDock(QDockWidget):
    def __init__(self, ctx, parent=None):
        super().__init__("Vertragsdetails", parent)
        self.setObjectName("KommunalPachtDetailDock")
        self.setAllowedAreas(Qt.AllDockWidgetAreas)
        self.ctx = ctx

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self.lbl_head = QLabel()
        self.lbl_head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lbl_head)
        self.tabs = _PanelTabs(ctx, TARGET_DETAIL, self)
        lay.addWidget(self.tabs, 1)
        self.setWidget(body)

        ctx.vertrag_selected.connect(self._on_vertrag)
        ctx.detail_panel_requested.connect(self._zeige_panel)
        self._on_vertrag(None)

    def _zeige_panel(self, panel_id: str):
        self.setVisible(True)
        self.raise_()
        self.tabs.show_panel(panel_id)

    def _on_vertrag(self, v):
        if not v:
            self.lbl_head.setText("<i>Kein Vertrag ausgewählt – bitte im Navigator einen Vertrag wählen.</i>")
            self.setWindowTitle("Vertragsdetails")
            return
        warn = "  <span style='color:#e74c3c;'>⚠ ALKIS-Fortführung offen</span>" if v.get("hat_fortfuehrung") else ""
        self.lbl_head.setText(
            f"<b>{esc(v['vertragsnummer'])}</b> · {esc(v['paechter_name'])} · "
            f"{esc((v.get('status') or '').capitalize())}{warn}"
        )
        self.setWindowTitle(f"Vertragsdetails – {v['vertragsnummer']}")
