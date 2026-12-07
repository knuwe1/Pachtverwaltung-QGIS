# -*- coding: utf-8 -*-
"""Gemeinsame Logik des ALKIS-Kartenfilters (Issue #2) für Toolbar-Menü und Tab „Flurstücke“."""

import json


def pacht_sql(preset: dict | None) -> str:
    """Filter der Pachtflächen zu einer Vorlage (Regeln aus rules_json, sonst über die Flurstücke)."""
    from .alkis_filter_dialog import pacht_sql_fuer_kartenfilter

    if not preset:
        return ""
    regeln = preset.get("rules_json")
    if isinstance(regeln, str):
        try:
            regeln = json.loads(regeln)
        except ValueError:
            regeln = None
    return pacht_sql_fuer_kartenfilter(preset.get("sql_subset") or "", regeln or None,
                                       preset.get("combine_mode") or "AND")


def list_presets(ctx) -> list[dict]:
    """Anwendbare Vorlagen. Vorlagen ohne gültige Regeln (altes freies SQL, Core #5) lassen sich nicht mehr anwenden
    und erscheinen nur im Filterdialog – dort zum Löschen oder Neuaufbau aus Regeln."""
    try:
        return [p for p in ctx.repo.list_alkis_filter_presets() if not p.get("ungueltig")]
    except Exception:  # noqa: BLE001
        return []


def current_sql(ctx) -> str:
    return ctx.layer_manager.get_current_alkis_filter() or ""


def active_preset_id(ctx, presets: list[dict] | None = None):
    sql = current_sql(ctx)
    if not sql:
        return None
    for p in presets if presets is not None else list_presets(ctx):
        if (p.get("sql_subset") or "").strip() == sql:
            return p.get("id")
    return "custom"


def apply_preset(ctx, preset: dict | None) -> tuple[bool, str]:
    """Wendet eine Vorlage an (None = alle Flurstücke zeigen) und informiert alle Panels."""
    if not preset:
        try:
            ctx.repo.set_active_alkis_filter_preset(None)
        except Exception:  # noqa: BLE001
            pass
        ok, msg = ctx.layer_manager.apply_alkis_filter("", zoom_to_filtered=False, pacht_sql="")
    else:
        if preset.get("ungueltig"):
            return False, ("Diese Vorlage enthält freies SQL und lässt sich nicht mehr anwenden. Bitte im Filterdialog "
                           "aus Regeln neu anlegen.")
        if preset.get("id"):
            try:
                ctx.repo.set_active_alkis_filter_preset(preset["id"])
            except Exception:  # noqa: BLE001
                pass
        ok, msg = ctx.layer_manager.apply_alkis_filter((preset.get("sql_subset") or "").strip(), zoom_to_filtered=True,
                                                       pacht_sql=pacht_sql(preset))
    ctx.alkis_filter_changed.emit()
    return ok, msg


def restore_active_preset(ctx):
    """Nach dem Laden der Layer: in der DB als aktiv markierte Vorlage wieder anwenden."""
    if current_sql(ctx):
        return
    for p in list_presets(ctx):
        if p.get("ist_aktiv"):
            ctx.layer_manager.apply_alkis_filter(p["sql_subset"], zoom_to_filtered=True, pacht_sql=pacht_sql(p))
            ctx.alkis_filter_changed.emit()
            return


def status_text(ctx) -> tuple[bool, str]:
    """(Filter aktiv?, Kurztext)"""
    sql = current_sql(ctx)
    if not sql:
        return False, "Alle Flurstücke sichtbar"
    try:
        matched, total = ctx.repo.count_alkis_flurstuecke_matching(sql)
        return True, f"Filter aktiv: {matched} von {total} Flurstücken sichtbar, Pachtflächen ebenso gefiltert"
    except Exception:  # noqa: BLE001
        return True, "Filter aktiv"

