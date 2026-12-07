# -*- coding: utf-8 -*-
"""
Dokumente sicher öffnen (Sicherheitsprüfung 12/2026, Issue #443).

Dateiname, Dateipfad und Inhalt eines Dokuments stammen aus der Datenbank bzw. aus Sicherungen und sind damit nicht
vertrauenswürdig. Deshalb:

- Direkt geöffnet werden nur Dateitypen aus einer fest im Code stehenden Liste (Dokumente, Bilder, Tabellen ohne
  Makros). Alles andere – etwa ``.hta``, ``.bat``, ``.js``, ``.lnk``, ``.exe`` – startet kein Programm; dafür gibt es
  „Speichern unter“.
- Geöffnet wird immer eine Kopie mit bereinigtem Namen in einem frischen temporären Verzeichnis (``mkdtemp``), nie die
  Datei der Ablage selbst und nie ein Pfad aus der Datenbank.
- Ein Dateipfad der Dateisystem-Ablage wird zuerst nur als Text gegen das Basisverzeichnis geprüft, bevor irgendetwas
  das Dateisystem berührt: Ein fremder UNC-Pfad (``\\\\server\\freigabe\\…``) löst so keine Netzwerkanmeldung aus.
  Danach liest der Kern mit seiner eigenen Prüfung (Pachtverwaltung-Core #7).
- Die temporären Kopien enthalten personenbezogene Daten (#450): Sie werden beim Entladen des Plugins und beim Beenden
  von QGIS gelöscht; Reste nach einem Absturz und das Verzeichnis ``kommunal_pacht_dokumente`` älterer Versionen
  entfernt ``altlasten_entfernen()`` beim nächsten Start.
"""
from __future__ import annotations

import atexit
import ntpath
import os
import posixpath
import shutil
import tempfile
import time
from pathlib import Path

from pachtkern.dokumente import ABLAGE_DATEISYSTEM, sicherer_dateiname

#: Dateitypen, die mit dem Standardprogramm geöffnet werden dürfen (fest im Code, nicht aus der Datenbank)
OEFFNEN_ERLAUBT = frozenset({
    "pdf", "txt", "csv", "rtf", "odt", "ods", "odg", "doc", "docx", "xls", "xlsx",
    "png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "webp",
})

_verzeichnisse: list[str] = []
#: Vorsilbe der temporären Verzeichnisse (auch das Verzeichnis „kommunal_pacht_dokumente“ älterer Versionen)
PRAEFIX = "kommunal_pacht_"
#: Reste erst ab diesem Alter entfernen: ein zweites laufendes QGIS kann seine Kopien noch geöffnet haben
ALTLAST_SEKUNDEN = 24 * 3600


def endung(dateiname: str) -> str:
    name = sicherer_dateiname(dateiname)
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def oeffnen_erlaubt(dateiname: str) -> bool:
    return endung(dateiname) in OEFFNEN_ERLAUBT


def _normalisiert(pfad: str) -> str:
    """Pfad nur als Text normalisieren (kein Zugriff aufs Dateisystem), Windows- und POSIX-Schreibweise."""
    text = (pfad or "").strip()
    if "\\" in text or (len(text) > 1 and text[1] == ":"):
        return ntpath.normcase(ntpath.normpath(text))
    return posixpath.normpath(text)


def unter_basis(pfad: str, basis: str) -> bool:
    """Liegt `pfad` dem Text nach unter `basis`? Ohne Dateisystemzugriff – vor jeder echten Prüfung."""
    if not (pfad or "").strip() or not (basis or "").strip():
        return False
    p, b = _normalisiert(pfad), _normalisiert(basis)
    sep = "\\" if "\\" in b or (len(b) > 1 and b[1] == ":") else "/"
    if ".." in p.replace("\\", "/").split("/"):
        return False
    return p != b and p.startswith(b.rstrip(sep) + sep)


def temp_kopie(dateiname: str, inhalt: bytes) -> Path:
    """Inhalt unter bereinigtem Namen in ein frisches temporäres Verzeichnis schreiben (beim Beenden entfernt)."""
    verzeichnis = tempfile.mkdtemp(prefix=PRAEFIX)
    _verzeichnisse.append(verzeichnis)
    ziel = Path(verzeichnis) / sicherer_dateiname(dateiname)
    ziel.write_bytes(inhalt)
    return ziel


def dokument_kopie(dokumente, stammdaten, d: dict) -> Path:
    """Kopie eines Dokuments zum Öffnen. ValueError, wenn der Dateityp nicht direkt geöffnet werden darf oder der Pfad
    der Ablage nicht unter dem Basisverzeichnis liegt."""
    if not oeffnen_erlaubt(d.get("dateiname") or ""):
        raise ValueError(f"Dateien vom Typ „.{endung(d.get('dateiname') or '') or '?'}“ werden nicht direkt geöffnet. "
                         "Bitte „Speichern unter“ verwenden und die Datei bewusst öffnen.")
    if d.get("ablage") == ABLAGE_DATEISYSTEM and d.get("dateipfad"):
        _art, basis = stammdaten.dokument_ablage()
        if not unter_basis(d["dateipfad"], basis):
            raise ValueError(f"„{d['dateipfad']}“ liegt außerhalb der Dokumentablage und wird nicht geöffnet.")
    return temp_kopie(d.get("dateiname") or "dokument", dokumente.read_inhalt(d["id"]))


def aufraeumen() -> None:
    """Alle temporären Kopien dieser Sitzung löschen (beim Entladen des Plugins und beim Beenden von QGIS)."""
    while _verzeichnisse:
        shutil.rmtree(_verzeichnisse.pop(), ignore_errors=True)


def _eigenes(pfad: Path) -> bool:
    """Gehört der Eintrag dem angemeldeten Benutzer? (Unter Windows ist TEMP ohnehin je Benutzer.)"""
    if not hasattr(os, "getuid"):
        return True
    try:
        return pfad.lstat().st_uid == os.getuid()
    except OSError:
        return False


def altlasten_entfernen(basis: str | Path | None = None, jetzt: float | None = None) -> int:
    """Temporäre Verzeichnisse des Plugins, die älter als ALTLAST_SEKUNDEN sind und dem Benutzer gehören, löschen
    (Reste nach einem Absturz, ``kommunal_pacht_dokumente`` älterer Versionen); liefert die Anzahl."""
    basis = Path(basis or tempfile.gettempdir())
    grenze = (jetzt if jetzt is not None else time.time()) - ALTLAST_SEKUNDEN
    aktuell = set(_verzeichnisse)
    anzahl = 0
    try:
        eintraege = list(basis.glob(PRAEFIX + "*"))
    except OSError:
        return 0
    for v in eintraege:
        try:
            if (str(v) in aktuell or v.is_symlink() or not v.is_dir() or v.lstat().st_mtime > grenze
                    or not _eigenes(v)):
                continue
        except OSError:
            continue
        shutil.rmtree(v, ignore_errors=True)
        anzahl += not v.exists()
    return anzahl


atexit.register(aufraeumen)


def mit_standardprogramm_oeffnen(pfad: Path) -> None:
    """Datei öffnen – nur für Pfade aus temp_kopie bzw. eigene, vom Plugin erzeugte Dateien."""
    from qgis.PyQt.QtCore import QUrl
    from qgis.PyQt.QtGui import QDesktopServices

    QDesktopServices.openUrl(QUrl.fromLocalFile(os.fspath(pfad)))
