# -*- coding: utf-8 -*-
"""
Standard-Panels der Fachschale. Neue Panels hier (oder in eigenen Modulen/Plugins)
über `register_panel(...)` anmelden – die Docks übernehmen sie automatisch.
"""

from ..framework import TARGET_DETAIL, TARGET_NAVIGATOR, register_panel
from .aufgaben_panel import AufgabenPanel
from .detail_panels import FlaechenPanel, UebersichtPanel
from .dokumente_panel import DokumentePanel
from .vertrag_aufgaben_panel import VertragAufgabenPanel
from .flurstuecke_panel import FlurstueckePanel
from .paechter_panel import PaechterPanel
from .vertraege_panel import VertraegePanel
from ..vorgang_dialog import VorgangPanel


def register_default_panels():
    for cls in (VertraegePanel, PaechterPanel, FlurstueckePanel, AufgabenPanel):
        register_panel(TARGET_NAVIGATOR, cls)
    # „Vorgang“ ersetzt den früheren Tab „Historie“: er enthält die Historie und alle weiteren Aktionen
    for cls in (UebersichtPanel, FlaechenPanel, DokumentePanel, VorgangPanel, VertragAufgabenPanel):
        register_panel(TARGET_DETAIL, cls)

