# -*- coding: utf-8 -*-
"""
Hauptklasse des QGIS-Plugins 'Kommunale Pachtverwaltung (ALKIS / PostNAS)'.
Bindet Toolbar, Menü und die Docks (Navigator rechts, Vertragsdetails unten) in QGIS ein.
Die eigentliche UI-Logik liegt im PachtUiController (ui/controller.py, Issue #12).
"""

import os


from .core import datei_oeffnen
from .ui.controller import PachtUiController


class KommunalPachtPlugin:
    """QGIS Plugin Controller."""

    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.controller: PachtUiController | None = None

    def initGui(self):
        # Reste temporärer Dokumentkopien nach einem Absturz bzw. aus älteren Versionen (#450)
        try:
            datei_oeffnen.altlasten_entfernen()
        except Exception:  # noqa: BLE001 – Aufräumen darf den Start nie verhindern
            pass
        self.controller = PachtUiController(self.iface, self.iface.mainWindow())
        self.controller.init_gui()

    def unload(self):
        datei_oeffnen.aufraeumen()  # temporäre Kopien mit personenbezogenen Daten (#450)
        if self.controller:
            self.controller.unload()
            self.controller.deleteLater()
            self.controller = None
