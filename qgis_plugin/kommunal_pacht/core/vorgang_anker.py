# -*- coding: utf-8 -*-
"""Anker der Integritätsprüfung (#463): Stand der letzten unauffälligen Prüfung der Prüfsummen-Kette, außerhalb der
Datenbank im QGIS-Profil des Arbeitsplatzes festgehalten – je Datenbank (Host, Port, Name).

Ohne Anker fallen veränderte oder fehlende Einträge innerhalb der Kette auf, ein gekürztes Ende der Kette aber nicht
(pachtkern.vorgang.VorgangService.integritaet, Core #8). Mit Anker prüft die Datenbank, ob der damals letzte Eintrag
noch mit derselben Prüfsumme vorhanden ist. Gespeichert wird nur das Ergebnis einer unauffälligen Prüfung, damit ein
manipulierter Stand den guten Anker nicht überschreibt.
"""

import hashlib
import json
from datetime import datetime

try:
    from qgis.PyQt.QtCore import QSettings
except ImportError:  # ohne QGIS (Tests des Kerns)
    QSettings = None

PRAEFIX = "kommunal_pacht/vorgang_anker/"


def schluessel(config) -> str:
    """Profilschlüssel je Datenbank; Host, Port und Name nur als Prüfsumme (keine Sonderzeichen im Schlüssel)."""
    kennung = f"{(config.host or '').strip().lower()}:{config.port}/{config.database}"
    return PRAEFIX + hashlib.sha256(kennung.encode("utf-8")).hexdigest()[:24]


def laden(config) -> dict | None:
    """{anzahl, letzte, am} der letzten unauffälligen Prüfung dieser Datenbank oder None."""
    if QSettings is None:
        return None
    roh = QSettings().value(schluessel(config), "", type=str)
    try:
        anker = json.loads(roh) if roh else None
    except ValueError:
        return None
    return anker if isinstance(anker, dict) and anker.get("anzahl") else None


def merken(config, ergebnis: dict) -> bool:
    """Ergebnis von integritaet() als neuen Anker speichern – nur wenn die Prüfung unauffällig war."""
    if QSettings is None or not ergebnis.get("ok") or not ergebnis.get("anzahl"):
        return False
    QSettings().setValue(schluessel(config), json.dumps({
        "anzahl": int(ergebnis["anzahl"]), "letzte": ergebnis.get("letzte"),
        "am": datetime.now().isoformat(timespec="minutes")}))
    return True


def pruefen(dienst, config, versiegeln: bool = True) -> dict:
    """integritaet() mit dem gespeicherten Anker; bei unauffälligem Ergebnis den Anker fortschreiben.
    Zusätzlich im Ergebnis: anker (der verwendete oder None)."""
    anker = laden(config)
    ergebnis = dienst.integritaet(versiegeln=versiegeln, anker=anker)
    merken(config, ergebnis)
    return dict(ergebnis, anker=anker)
