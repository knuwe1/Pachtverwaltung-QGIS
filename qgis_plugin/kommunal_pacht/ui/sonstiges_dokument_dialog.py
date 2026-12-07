# -*- coding: utf-8 -*-
"""
Dialog für sonstige Dokumente (Issue #69): Datei wählen (nur beim Hinzufügen), Bezeichnung mit
Vorschlägen aus den Stammdaten, Dokumentdatum und optionale Bemerkung.
"""

from datetime import date
from pathlib import Path

from qgis.PyQt.QtCore import QDate
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from pachtkern.dokumente import DokumentService
from .hilfe_fenster import hilfe_einbauen


class SonstigesDokumentDialog(QDialog):
    """Neues sonstiges Dokument (`dokument` None) bzw. Angaben eines vorhandenen ändern."""

    def __init__(self, dokumente: DokumentService, vertrag: dict, dokument: dict | None = None, parent=None):
        super().__init__(parent)
        self.dokumente = dokumente
        self.vertrag = vertrag
        self.dokument = dokument
        self.regeln = dokumente.stammdaten.sonstige_einstellungen()
        neu = dokument is None
        self.setWindowTitle(("Dokument hinzufügen" if neu else "Angaben ändern")
                            + f" – Vertrag {vertrag.get('vertragsnummer', '')}")
        self.resize(560, 320)

        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_datei = QLineEdit()
        self.ed_datei.setPlaceholderText("Datei wählen …")
        if neu:
            zeile = QHBoxLayout()
            btn = QPushButton("Durchsuchen …")
            btn.clicked.connect(self._datei_waehlen)
            zeile.addWidget(self.ed_datei, 1)
            zeile.addWidget(btn)
            form.addRow("Datei:*", zeile)
        else:
            form.addRow("Datei:", QLabel(dokument["dateiname"]))

        self.cb_bezeichnung = QComboBox()
        self.cb_bezeichnung.setEditable(True)
        self.cb_bezeichnung.setInsertPolicy(QComboBox.NoInsert)
        self.cb_bezeichnung.addItems(self.regeln["vorschlaege"])
        self.cb_bezeichnung.setEditText(dokument["titel"] if dokument else "")
        self.cb_bezeichnung.lineEdit().setPlaceholderText("frei wählbar, z. B. „Kündigung vom 12.03.2026“")
        form.addRow("Bezeichnung:*", self.cb_bezeichnung)

        self.de_datum = QDateEdit()
        self.de_datum.setCalendarPopup(True)
        self.de_datum.setDisplayFormat("dd.MM.yyyy")
        d = (dokument or {}).get("dokument_datum") or date.today()
        self.de_datum.setDate(QDate(d.year, d.month, d.day))
        form.addRow("Dokumentdatum:*", self.de_datum)

        self.ed_bemerkung = QPlainTextEdit((dokument or {}).get("bemerkung") or "")
        self.ed_bemerkung.setPlaceholderText("optional")
        self.ed_bemerkung.setFixedHeight(70)
        form.addRow("Bemerkung:", self.ed_bemerkung)
        # Pächter-Paket: sonstige Dokumente nur mit Freigabe (Vertragsscan, Lageplan, Vertragstext immer)
        from qgis.PyQt.QtWidgets import QCheckBox

        from pachtkern.paechter_paket import PaechterPaketService

        self.paket = PaechterPaketService(dokumente.db, dokumente)
        self.chk_paechter = QCheckBox("im Pächter-Paket mitgeben")
        self.chk_paechter.setToolTip("Das Dokument erscheint in der Datei mit den Pachtdaten, die der Pächter erhält "
                                     "(Daten → Pächter-Pakete erzeugen)")
        try:
            self.chk_paechter.setChecked(bool(dokument) and self.paket.freigegeben(dokument["id"]))
        except Exception:  # noqa: BLE001 – Datenbank-Update steht aus
            self.chk_paechter.setEnabled(False)
        form.addRow("Pächter:", self.chk_paechter)
        lay.addLayout(form)

        if neu:
            hinweis = QLabel(f"Zugelassen: {', '.join(self.regeln['endungen'])} · höchstens {self.regeln['max_mb']:g} MB "
                             "(Stammdaten → Sonstige Dokumente)")
            hinweis.setWordWrap(True)
            hinweis.setEnabled(False)
            lay.addWidget(hinweis)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._speichern)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.dokument_id = dokument["id"] if dokument else None
        hilfe_einbauen(self, "sonstige-dokumente")

    def _datei_waehlen(self):
        muster = " ".join(f"*.{e}" for e in self.regeln["endungen"])
        pfad, _ = QFileDialog.getOpenFileName(self, "Dokument wählen", self.ed_datei.text(),
                                              f"Zugelassene Dokumente ({muster});;Alle Dateien (*)")
        if pfad:
            self.ed_datei.setText(pfad)

    def werte(self) -> dict:
        q = self.de_datum.date()
        return {
            "pfad": self.ed_datei.text().strip(),
            "bezeichnung": self.cb_bezeichnung.currentText().strip(),
            "dokument_datum": date(q.year(), q.month(), q.day()),
            "bemerkung": self.ed_bemerkung.toPlainText().strip(),
        }

    def _speichern(self):
        from .begruendung import begruendung_einholen

        w = self.werte()
        grund = begruendung_einholen(self, self.dokumente.db,
                                     ["DOKUMENT_ABGELEGT" if self.dokument is None else "DOKUMENT_GEAENDERT"],
                                     f"Dokument „{w['bezeichnung']}“ speichern")
        if grund is None:
            return
        try:
            with self.dokumente.db.sitzung(grund=grund):
                self._speichern_db(w)
                if self.chk_paechter.isEnabled() and self.dokument_id and (
                        self.chk_paechter.isChecked() != (bool(self.dokument) and self.paket.freigegeben(self.dokument_id))):
                    self.paket.freigeben(self.dokument_id, self.chk_paechter.isChecked())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Dokument", str(exc))
            return
        self.accept()

    def _speichern_db(self, w: dict):
        if self.dokument is None:
            if not w["pfad"] or not Path(w["pfad"]).is_file():
                raise ValueError("Bitte eine vorhandene Datei wählen.")
            self.dokument_id = self.dokumente.add_sonstiges(
                self.vertrag["id"], w["pfad"], w["bezeichnung"], w["dokument_datum"], w["bemerkung"])
        else:
            self.dokumente.update_angaben(self.dokument["id"], w["bezeichnung"], w["dokument_datum"], w["bemerkung"])
