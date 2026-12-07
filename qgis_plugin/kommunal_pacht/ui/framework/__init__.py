# -*- coding: utf-8 -*-
"""
Erweiterbares UI-Framework der Kommunalen Pachtverwaltung (Issue #12).

- AppContext:      zentrale Services (DB, Repository, Layer) + Auswahl-Signale
- BasePanel:       Basisklasse für alle Inhalts-Panels (Navigator- oder Detail-Dock)
- panel_registry:  Registrierung neuer Panels ohne Änderung an den Docks
- ConfigurableTable: kompakte Tabellen mit ein-/ausblendbaren, persistierten Spalten
"""

from .app_context import AppContext
from .panel_base import BasePanel
from .panel_registry import TARGET_DETAIL, TARGET_NAVIGATOR, panels_for, register_panel
from .table_utils import ColumnDef, ConfigurableTable

__all__ = [
    "AppContext",
    "BasePanel",
    "ColumnDef",
    "ConfigurableTable",
    "TARGET_DETAIL",
    "TARGET_NAVIGATOR",
    "panels_for",
    "register_panel",
]

