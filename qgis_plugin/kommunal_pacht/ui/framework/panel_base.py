# -*- coding: utf-8 -*-
"""Basisklasse für alle Inhalts-Panels (Tabs im Navigator- bzw. Detail-Dock)."""

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QTableView, QTreeView, QWidget


class BasePanel(QWidget):
    """
    Ein Panel ist ein eigenständiger Tab-Inhalt.

    Unterklassen setzen die Klassenattribute und implementieren `refresh()`.
    Zugriff auf Services und Signale ausschließlich über `self.ctx` (AppContext).
    """

    #: Eindeutige technische ID (z. B. "vertraege")
    panel_id: str = ""
    #: Tab-Beschriftung
    title: str = ""
    #: Tooltip des Tabs
    tooltip: str = ""
    #: eigenes Icon (z. B. "tab_vertraege", siehe icons/) oder QGIS-Theme-Icon ("mAction….svg"); leer = ohne
    icon_name: str = ""
    #: Sortierreihenfolge innerhalb des Docks
    order: int = 100
    #: Abschnitt der Bedienungsanleitung (Marker <!-- hilfe: … -->) für den „?“-Knopf der Tab-Leiste (Issue #121)
    hilfe_id: str = ""

    #: Panel möchte den Badge-Text seines Tabs ändern (z. B. "Aufgaben (3)")
    badge_changed = pyqtSignal(str)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx

    def icon(self) -> QIcon:
        from .actions import theme_icon

        return theme_icon(self.icon_name)

    def refresh(self):
        """Daten neu laden. Wird bei `data_changed` und beim Aktivieren aufgerufen."""

    def set_data_mode(self, data_mode: bool):
        """Karten- (False) oder Datenmodus (True): Panels können Spalten/Details anpassen."""

    def suche_leeren(self):
        """Suchtext leeren, z. B. beim Verlassen des Tabs (Issue #102); Panels mit Suchfeld überschreiben das."""

    def auswahl_aufheben(self):
        """Markierungen in den Listen des Panels aufheben („Auswahl aufheben“, Issue #102)."""
        for liste in self.findChildren(QTableView) + self.findChildren(QTreeView):
            liste.clearSelection()

