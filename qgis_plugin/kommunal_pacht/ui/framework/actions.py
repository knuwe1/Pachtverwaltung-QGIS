# -*- coding: utf-8 -*-
"""
Zentrale Aktions-Registry: jede Funktion existiert genau einmal als QAction und
kann in Toolbar, Menü, Panel-Toolbars und Kontextmenüs wiederverwendet werden.
"""

from pathlib import Path

from qgis.PyQt.QtGui import QIcon, QKeySequence
from qgis.PyQt.QtWidgets import QAction, QToolBar, QToolButton

#: Eigene Icons der Fachschale (Set „Feldlinie“, erzeugt mit docs/iconsets/generate_iconsets.py)
ICON_DIR = Path(__file__).resolve().parent.parent.parent / "icons"


def theme_icon(name: str) -> QIcon:
    """Eigenes Icon (Name ohne Endung, z. B. „vertrag_neu“) oder ein QGIS-Theme-Icon („mAction….svg“)."""
    if not name:
        return QIcon()
    eigenes = ICON_DIR / f"{name}.svg"
    if eigenes.is_file():
        return QIcon(str(eigenes))
    try:
        from qgis.core import QgsApplication

        return QgsApplication.getThemeIcon(name)
    except Exception:
        return QIcon()


class ActionRegistry:
    def __init__(self, parent):
        self.parent = parent
        self._actions: dict[str, QAction] = {}

    def add(
        self,
        action_id: str,
        text: str,
        slot=None,
        icon: str = "",
        tooltip: str = "",
        shortcut: str = "",
        checkable: bool = False,
        short: str = "",
    ) -> QAction:
        act = QAction(theme_icon(icon), text, self.parent)
        if short:
            # Kurzbeschriftung für schmale Panel-Toolbars
            act.setIconText(short)
        act.setObjectName(f"kommunal_pacht_{action_id}")
        act.setCheckable(checkable)
        if tooltip:
            act.setToolTip(tooltip)
            act.setStatusTip(tooltip)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        if slot is not None:
            if checkable:
                act.triggered.connect(slot)  # erhält den neuen Zustand (an/aus)
            else:
                # triggered liefert immer `checked` (False) mit – ohne Weitergabe, damit optionale Parameter der Slots
                # (z. B. vertrag_ids=None) nicht mit False belegt werden
                act.triggered.connect(lambda _checked=False, s=slot: s())
        self._actions[action_id] = act
        return act

    def get(self, action_id: str) -> QAction | None:
        return self._actions.get(action_id)

    def all(self) -> dict[str, QAction]:
        return dict(self._actions)

    def trigger(self, action_id: str):
        act = self.get(action_id)
        if act and act.isEnabled():
            act.trigger()


def build_panel_toolbar(actions: ActionRegistry, action_ids: list[str], parent=None) -> QToolBar:
    """Kompakte Icon-Toolbar für Panels (None/'' = Trenner)."""
    tb = QToolBar(parent)
    tb.setIconSize(tb.iconSize() * 0.8)
    tb.setToolButtonStyle(2)  # Qt.ToolButtonTextBesideIcon
    for aid in action_ids:
        if not aid:
            tb.addSeparator()
            continue
        act = actions.get(aid)
        if act:
            tb.addAction(act)
    for btn in tb.findChildren(QToolButton):
        btn.setAutoRaise(True)
    return tb
