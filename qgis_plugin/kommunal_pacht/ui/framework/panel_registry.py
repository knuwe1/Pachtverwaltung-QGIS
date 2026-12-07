# -*- coding: utf-8 -*-
"""
Registry für Panels. Neue Funktionen registrieren hier ihre Panel-Klasse:

    from ..framework import register_panel, TARGET_NAVIGATOR
    register_panel(TARGET_NAVIGATOR, MeinPanel)

Die Docks bauen ihre Tabs beim Erzeugen aus dieser Registry auf.
"""

TARGET_NAVIGATOR = "navigator"
TARGET_DETAIL = "detail"

_REGISTRY: dict[str, list[type]] = {TARGET_NAVIGATOR: [], TARGET_DETAIL: []}


def register_panel(target: str, panel_cls: type) -> type:
    """Registriert eine BasePanel-Unterklasse für das Ziel-Dock. Mehrfachregistrierung wird ignoriert."""
    if target not in _REGISTRY:
        raise ValueError(f"Unbekanntes Panel-Ziel: {target}")
    if panel_cls not in _REGISTRY[target]:
        _REGISTRY[target].append(panel_cls)
    return panel_cls


def panels_for(target: str) -> list[type]:
    """Liefert die registrierten Panel-Klassen eines Docks sortiert nach `order`."""
    return sorted(_REGISTRY.get(target, []), key=lambda c: (c.order, c.title))

