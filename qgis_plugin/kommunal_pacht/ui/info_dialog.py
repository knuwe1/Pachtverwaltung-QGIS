# -*- coding: utf-8 -*-
"""
Dialog „Über die Pachtverwaltung“: Programm, Version, Beschreibung, Mitwirkende, Lizenz und Systemangaben (zum
Kopieren, z. B. für eine Fehlermeldung). Der Abschnitt Lizenz sind die „Angemessenen rechtlichen Hinweise“ nach
GPL-3.0 § 0 und NOTICE (Copyright, Lizenz, keine Gewährleistung, wo Lizenztext und Hinweise liegen).
"""

import platform

from qgis.PyQt.QtCore import QT_VERSION_STR, Qt, QUrl
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
)

from ..core.richtext import esc
from ..core import hilfe
from .hilfe_fenster import hilfe_einbauen, zeige_handbuch, zeige_neuigkeiten

PROGRAMM = "Kommunale Pachtverwaltung"
BESCHREIBUNG = (
    "Fachschale für QGIS zur Verwaltung kommunaler Pachtverträge auf PostgreSQL/PostGIS: Pächter, Verträge und "
    "Pachtlose auf Basis des amtlichen Liegenschaftskatasters (ALKIS), Teilflächen und Gliederung geteilter "
    "Flurstücke, Übernahme von Katasterfortführungen, Dokumente und Lagepläne, Vertragstexte, räumliche Abfragen "
    "und Aufgaben."
)
#: Mitwirkende: (Name, Rolle)
MITWIRKENDE = [
    ("Knut Wehr", "Software Engineer"),
    ("Jens Rieso", "Product Owner"),
]

COPYRIGHT = "Copyright 2026 Knut Wehr und Jens Rieso"
LIZENZ = "GNU General Public License, Version 3 oder später (GPL-3.0-or-later)"
#: Lizenz und Hinweise: im Plugin-Paket im Plugin-Ordner, bei der Entwicklung im Wurzelverzeichnis des Repositorys
RECHTLICHE_DATEIEN = [("LICENSE", "Lizenztext"), ("NOTICE", "Urheber und Ursprung"),
                      ("THIRD-PARTY-NOTICES.md", "Komponenten Dritter")]


def rechtliche_datei(name: str):
    """Pfad der Lizenz- oder Hinweisdatei oder None."""
    for ordner in (hilfe.PLUGIN_DIR, hilfe.PLUGIN_DIR.resolve().parent.parent):
        if (ordner / name).is_file():
            return ordner / name
    return None


def lizenz_html() -> str:
    verweise = []
    for name, wofuer in RECHTLICHE_DATEIEN:
        datei = rechtliche_datei(name)
        verweise.append(f"<a href='{QUrl.fromLocalFile(str(datei)).toString()}'>{esc(name)}</a> ({esc(wofuer)})" if datei
                        else f"{esc(name)} ({esc(wofuer)})")
    return (f"<p style='margin-bottom:2px'><b>Lizenz</b></p>"
            f"<p style='margin-top:0'>{COPYRIGHT}. Freie Software unter der {LIZENZ}; sie wird ohne jede "
            f"Gewährleistung bereitgestellt. Lizenztext und Hinweise: {', '.join(verweise)}.</p>")


def systemangaben(db=None) -> list[tuple[str, str]]:
    """(Bezeichnung, Wert) für Plugin, QGIS, Qt, Python, Betriebssystem und – falls verbunden – die Datenbank."""
    try:
        from qgis.core import Qgis

        qgis_version = Qgis.QGIS_VERSION
    except Exception:  # noqa: BLE001
        qgis_version = "?"
    zeilen = [
        ("Plugin", f"{PROGRAMM} {hilfe.plugin_version()}"),
        ("QGIS", qgis_version),
        ("Qt", QT_VERSION_STR),
        ("Python", platform.python_version()),
        ("Betriebssystem", f"{platform.system()} {platform.release()}"),
    ]
    if db is not None:
        cfg = getattr(db, "config", None)
        if cfg is not None:
            zeilen.append(("Datenbank", f"{cfg.database} @ {cfg.host}:{cfg.port}"))
        try:
            with db.get_cursor() as cur:
                cur.execute("SELECT current_setting('server_version') AS pg, "
                            "(SELECT extversion FROM pg_extension WHERE extname = 'postgis') AS postgis;")
                r = cur.fetchone()
            zeilen.append(("PostgreSQL / PostGIS", f"{r['pg']} / {r['postgis'] or '–'}"))
        except Exception:  # noqa: BLE001 – keine Verbindung
            zeilen.append(("PostgreSQL / PostGIS", "keine Verbindung"))
    return zeilen


class InfoDialog(QDialog):
    def __init__(self, db=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Über die {PROGRAMM}")
        self.resize(560, 600)
        lay = QVBoxLayout(self)

        kopf = QHBoxLayout()
        symbol = QLabel()
        icon = hilfe.PLUGIN_DIR / "icon.svg"
        if icon.is_file():
            symbol.setPixmap(QIcon(str(icon)).pixmap(64, 64))
        symbol.setAlignment(Qt.AlignTop)
        kopf.addWidget(symbol)
        titel = QLabel(f"<h2 style='margin:0'>{PROGRAMM}</h2>"
                       f"<p style='margin:2px 0 0 0'>Version {hilfe.plugin_version()}</p>")
        titel.setTextInteractionFlags(Qt.TextSelectableByMouse)
        kopf.addWidget(titel, 1)
        lay.addLayout(kopf)

        self.lbl_beschreibung = QLabel(BESCHREIBUNG)
        self.lbl_beschreibung.setWordWrap(True)
        lay.addWidget(self.lbl_beschreibung)

        zeilen = "".join(f"<tr><td style='padding:2px 12px 2px 0'><b>{esc(name)}</b></td><td>{esc(rolle)}</td></tr>"
                         for name, rolle in MITWIRKENDE)
        self.lbl_mitwirkende = QLabel(f"<p style='margin-bottom:2px'><b>Mitwirkende</b></p><table>{zeilen}</table>")
        self.lbl_mitwirkende.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lbl_mitwirkende)

        self.lbl_lizenz = QLabel(lizenz_html())
        self.lbl_lizenz.setWordWrap(True)
        self.lbl_lizenz.setOpenExternalLinks(True)
        self.lbl_lizenz.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(self.lbl_lizenz)

        lay.addWidget(QLabel("<b>Systemangaben</b> – bei Fragen oder Fehlermeldungen bitte mitschicken:"))
        self.angaben = systemangaben(db)
        self.ed_system = QPlainTextEdit("\n".join(f"{k}: {v}" for k, v in self.angaben))
        self.ed_system.setReadOnly(True)
        self.ed_system.setMaximumHeight(130)
        lay.addWidget(self.ed_system)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.button(QDialogButtonBox.Close).setText("Schließen")
        self.btn_kopieren = self.buttons.addButton("Systemangaben kopieren", QDialogButtonBox.ActionRole)
        self.btn_kopieren.clicked.connect(lambda _c=False: self.kopieren())
        self.btn_neu = self.buttons.addButton("Was ist neu …", QDialogButtonBox.ActionRole)
        self.btn_neu.clicked.connect(lambda _c=False: zeige_neuigkeiten(self))
        self.btn_handbuch = self.buttons.addButton("Handbuch …", QDialogButtonBox.ActionRole)
        self.btn_handbuch.clicked.connect(lambda _c=False: zeige_handbuch(self))
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        hilfe_einbauen(self, "info")

    def kopieren(self) -> str:
        text = f"{PROGRAMM}\n" + self.ed_system.toPlainText()
        QApplication.clipboard().setText(text)
        return text
