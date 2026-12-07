# -*- coding: utf-8 -*-
"""
Kontexthilfe aus der Bedienungsanleitung (Issue #121) – ohne Oberfläche.

Quelle ist das Handbuch des Plugins: Kapitel 5 der Dokumentation im Kern (kern/docs/05-plugin-bedienung.md).
Abschnitte werden über Marker gefunden, die direkt vor einer Überschrift stehen:

    <!-- hilfe: pachtflaeche-beenden -->
    ### Pachtfläche beenden, wieder aktivieren oder endgültig löschen

Ein Abschnitt reicht bis zur nächsten Überschrift derselben oder einer höheren Ebene. Im Plugin-Paket liegen
Handbuch, Bilder und Changelog mit denselben relativen Pfaden unter `hilfe/` (scripts/package_plugin.py); in der
Entwicklungsumgebung werden sie direkt aus dem Repository gelesen.
"""

import configparser
from pathlib import Path
import re

HANDBUCH = "kern/docs/05-plugin-bedienung.md"
CHANGELOG = "CHANGELOG.md"
PLUGIN_DIR = Path(__file__).resolve().parent.parent

MARKER = re.compile(r"^<!--\s*hilfe:\s*([a-z0-9-]+)\s*-->\s*$")
UEBERSCHRIFT = re.compile(r"^(#{1,6})\s+(.*?)\s*$")


def hilfe_verzeichnis(plugin_dir: Path = PLUGIN_DIR) -> Path | None:
    """Basisverzeichnis, unter dem HANDBUCH und CHANGELOG liegen: Plugin-Paket, sonst Repository."""
    for kandidat in (plugin_dir / "hilfe", plugin_dir.parent.parent):
        if (kandidat / HANDBUCH).is_file():
            return kandidat
    return None



def handbuch_verzeichnis(plugin_dir: Path = PLUGIN_DIR) -> Path | None:
    """Verzeichnis des Handbuchs; die Bildpfade im Handbuch sind relativ dazu."""
    basis = hilfe_verzeichnis(plugin_dir)
    return (basis / HANDBUCH).parent if basis else None


def plugin_version(plugin_dir: Path = PLUGIN_DIR) -> str:
    meta = configparser.ConfigParser()
    meta.read(plugin_dir / "metadata.txt", encoding="utf-8")
    return meta["general"].get("version", "")


def slug(text: str) -> str:
    """Sprungmarke einer Überschrift wie auf GitHub (wie im Link-Test der Doku: Satzzeichen weg, Leerzeichen → „-“)."""
    text = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", text.strip().lower())
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def _zeilen_ohne_code(text: str) -> list[tuple[str, bool]]:
    """Zeilen mit Kennzeichen „in Codeblock“ – dort gelten # nicht als Überschrift."""
    ergebnis, im_code = [], False
    for zeile in text.splitlines():
        if zeile.lstrip().startswith("```"):
            im_code = not im_code
            ergebnis.append((zeile, True))
            continue
        ergebnis.append((zeile, im_code))
    return ergebnis


def ueberschriften(text: str) -> list[dict]:
    """Alle Überschriften mit Ebene, Titel, Sprungmarke, Zeilennummer und vorangestelltem Marker."""
    liste, marker = [], None
    for nr, (zeile, im_code) in enumerate(_zeilen_ohne_code(text)):
        m = None if im_code else MARKER.match(zeile)
        if m:
            marker = m.group(1)
            continue
        u = None if im_code else UEBERSCHRIFT.match(zeile)
        if u:
            liste.append({"ebene": len(u.group(1)), "titel": u.group(2), "slug": slug(u.group(2)), "zeile": nr,
                          "marker": marker})
        if zeile.strip():
            marker = None  # ein Marker gilt nur für die nächste Überschrift; Leerzeilen dazwischen sind erlaubt
    return liste


def marker(text: str) -> dict[str, dict]:
    """Hilfe-IDs → Überschrift; Marker ohne direkt folgende Überschrift fehlen hier (Test prüft das)."""
    return {u["marker"]: u for u in ueberschriften(text) if u["marker"]}


def alle_marker(text: str) -> list[str]:
    return [m.group(1) for zeile, im_code in _zeilen_ohne_code(text) if not im_code
            for m in [MARKER.match(zeile)] if m]


def _abschnitt_ab(text: str, kopf: dict) -> str:
    zeilen = text.splitlines()
    ende = len(zeilen)
    for u in ueberschriften(text):
        if u["zeile"] > kopf["zeile"] and u["ebene"] <= kopf["ebene"]:
            ende = u["zeile"]
            break
    teil = [z for z in zeilen[kopf["zeile"]:ende] if not MARKER.match(z)]
    while teil and teil[-1].strip() in ("", "---"):
        teil.pop()
    return "\n".join(teil) + "\n"


def abschnitt(text: str, hilfe_id: str) -> str | None:
    """Markdown des Abschnitts mit diesem Marker (samt Unterabschnitten) oder None."""
    kopf = marker(text).get(hilfe_id)
    return _abschnitt_ab(text, kopf) if kopf else None


def abschnitt_zu_slug(text: str, sprungmarke: str) -> str | None:
    """Markdown des Abschnitts zur Sprungmarke einer Überschrift (z. B. aus dem Inhaltsverzeichnis)."""
    kopf = next((u for u in ueberschriften(text) if u["slug"] == sprungmarke), None)
    return _abschnitt_ab(text, kopf) if kopf else None


def inhaltsverzeichnis(text: str) -> str:
    """Inhaltsverzeichnis des Handbuchs aus seinen Überschriften der Ebenen 2 und 3, als Links auf die Abschnitte."""
    zeilen = ["## Inhaltsverzeichnis", ""]
    for u in ueberschriften(text):
        if u["ebene"] in (2, 3):
            zeilen.append(f"{'  ' * (u['ebene'] - 2)}- [{u['titel']}](#{u['slug']})")
    return "\n".join(zeilen) + "\n"


def neuigkeiten(changelog: str, version: str) -> str | None:
    """Changelog-Abschnitt „## <version> – Datum“ (ohne die Überschrift „Changelog“) oder None."""
    kopf = next((u for u in ueberschriften(changelog)
                 if u["ebene"] == 2 and re.match(rf"{re.escape(version)}(\s|$)", u["titel"])), None)
    return _abschnitt_ab(changelog, kopf) if kopf else None


def bildpfade(text: str) -> list[str]:
    """Relative Bildpfade im Markdown (für die Paketierung und den Test)."""
    return [p for p in re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", text) if "://" not in p]
