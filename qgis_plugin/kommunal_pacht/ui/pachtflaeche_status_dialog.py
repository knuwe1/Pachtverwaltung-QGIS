# -*- coding: utf-8 -*-
"""
Dialog „Pachtfläche beenden / wieder aktivieren / endgültig löschen“ (Issue #75): zeigt die markierten Lose
und die Auswirkung auf den Vertrag, verlangt einen Grund und bietet bei Pauschalpacht an, den Betrag anzupassen –
ohne Pachtzinsberechnung (Stammdaten, Issue #91) immer die Jahrespacht des Vertrags.
"""

import getpass
from datetime import date

from qgis.PyQt.QtCore import QDate
from qgis.PyQt.QtWidgets import (
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

from pachtkern.pachtflaeche_status import BEENDEN, LOESCHEN, REAKTIVIEREN, PachtflaecheStatusService
from ..core.richtext import esc
from .framework import ColumnDef, ConfigurableTable
from .framework.table_utils import fmt_date, fmt_num
from .hilfe_fenster import hilfe_einbauen

TEXTE = {
    BEENDEN: ("Pachtfläche beenden", "Beenden",
              "Die Lose bleiben mit allen Angaben erhalten, zählen aber nicht mehr mit (Fläche, Pachtzins, Karte, "
              "Lageplan). „Wieder aktivieren“ macht das rückgängig."),
    REAKTIVIEREN: ("Pachtfläche wieder aktivieren", "Wieder aktivieren",
                   "Die beendeten Lose werden wieder aktiv und zählen wieder mit."),
    LOESCHEN: ("Pachtfläche endgültig löschen", "Endgültig löschen",
               "<b>Nur für Fehleingaben:</b> Die Lose werden endgültig entfernt. Im Revisions-Log bleiben "
               "Bezeichnung, Fläche und Umriss erhalten. Für zurückgegebene Flächen bitte „Beenden“ verwenden."),
}


def fmt_eur(wert) -> str:
    return f"{fmt_num(wert)} €"


class PachtflaecheStatusDialog(QDialog):
    COLUMNS = [
        ColumnDef("los", "Pachtlos", core=True, stretch=True),
        ColumnDef("ha", "Fläche (ha)", core=True, numeric=True),
        ColumnDef("eur", "Pachtzins (€)", core=True, numeric=True),
        ColumnDef("flst", "Flurstücke", core=True),
        ColumnDef("status", "Status", core=True),
    ]

    def __init__(self, dienst: PachtflaecheStatusService, flaeche_ids: list[int], aktion: str, parent=None):
        super().__init__(parent)
        self.dienst = dienst
        self.flaeche_ids = list(flaeche_ids)
        self.aktion = aktion
        self.ergebnis: dict | None = None
        self.info = dienst.vorschau(self.flaeche_ids, aktion)  # ValueError bei ungeeigneter Auswahl
        titel, knopf, erklaerung = TEXTE[aktion]
        v = self.info["vertrag"]
        self.setWindowTitle(f"{titel} – Vertrag {v['vertragsnummer']}")
        self.resize(720, 460)

        lay = QVBoxLayout(self)
        hinweis = QLabel(erklaerung)
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)

        tbl = ConfigurableTable("pachtflaeche_status", self.COLUMNS, self)
        tbl.set_ausgeblendet(set() if self.info["pachtzins_berechnet"] else {"eur"})
        tbl.set_rows(
            [[lo["los_bezeichnung"], fmt_num(float(lo["flaeche_gis_m2"] or 0) / 10000, 4),
              fmt_num(lo["pachtzins_berechnet_eur"]), lo["betroffene_flurstuecke"],
              "aktiv" if lo["aktiv"] else f"beendet {fmt_date(lo['beendet_am'])}".strip()]
             for lo in self.info["lose"]],
            payloads=self.info["lose"],
        )
        lay.addWidget(tbl, 1)

        i = self.info
        summe = (f"Vertrag {esc(v['vertragsnummer'])} (aktive Lose): Fläche {fmt_num(i['flaeche_vorher_m2'] / 10000, 4)} ha "
                 f"→ <b>{fmt_num(i['flaeche_nachher_m2'] / 10000, 4)} ha</b>")
        if i["pachtzins_berechnet"]:
            summe += (f", berechnete Pacht {fmt_eur(i['pacht_lose_vorher_eur'])} → "
                      f"<b>{fmt_eur(i['pacht_lose_nachher_eur'])}</b>")
        self.lbl_summe = QLabel(summe)
        self.lbl_summe.setWordWrap(True)
        lay.addWidget(self.lbl_summe)
        self.lbl_letzte = QLabel("<span style='color:#b03a2e;'><b>Achtung:</b> Der Vertrag hat danach keine "
                                 "aktive Pachtfläche mehr.</span>")
        self.lbl_letzte.setWordWrap(True)
        self.lbl_letzte.setVisible(i["keine_aktive_mehr"])
        lay.addWidget(self.lbl_letzte)

        form = QFormLayout()
        self.de_beendet = QDateEdit()
        self.de_beendet.setCalendarPopup(True)
        self.de_beendet.setDisplayFormat("dd.MM.yyyy")
        self.de_beendet.setDate(QDate.currentDate())
        if aktion == BEENDEN:
            form.addRow("Beendet zum:*", self.de_beendet)
        self.sp_pauschal = QDoubleSpinBox()
        self.sp_pauschal.setRange(0.0, 10_000_000.0)
        self.sp_pauschal.setDecimals(2)
        self.sp_pauschal.setSuffix(" €")
        bisher = v["pachtzins_pauschal_eur"]
        if i["pauschal"] and i["pachtzins_berechnet"]:
            self.sp_pauschal.setValue(float(bisher))
            form.addRow("Neue Pauschalpacht:", self.sp_pauschal)
            form.addRow("", QLabel(f"bisher {fmt_eur(bisher)} – die Pauschalpacht ersetzt die "
                                   "berechnete Pacht der Lose"))
        elif i["pauschal"]:
            self.sp_pauschal.setSpecialValueText("keine Angabe")
            self.sp_pauschal.setValue(float(bisher or 0))
            form.addRow("Neue Jahrespacht:", self.sp_pauschal)
            form.addRow("", QLabel(f"bisher {fmt_eur(bisher) if bisher is not None else 'keine Angabe'} – "
                                   "bitte bei Bedarf anpassen"))
        self.ed_grund = QLineEdit()
        self.ed_grund.setPlaceholderText("z. B. Teilrückgabe zum 30.09., doppelt erfasst (wird protokolliert)")
        form.addRow("Grund:*", self.ed_grund)
        lay.addLayout(form)

        self.btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btns.button(QDialogButtonBox.Ok).setText(knopf)
        self.btns.accepted.connect(self._ausfuehren)
        self.btns.rejected.connect(self.reject)
        lay.addWidget(self.btns)
        hilfe_einbauen(self, "pachtflaeche-beenden")

    def _ausfuehren(self):
        q = self.de_beendet.date()
        if self.aktion == LOESCHEN and QMessageBox.question(
            self, "Endgültig löschen",
            f"{len(self.flaeche_ids)} Pachtfläche(n) endgültig löschen? Das lässt sich nicht rückgängig machen.",
        ) != QMessageBox.Yes:
            return
        try:
            self.ergebnis = self.dienst.ausfuehren(
                self.flaeche_ids, self.aktion, self.ed_grund.text(), bearbeiter=getpass.getuser(),
                beendet_am=date(q.year(), q.month(), q.day()),
                neue_pauschalpacht=self.sp_pauschal.value() if self.info["pauschal"] else None,
            )
        except ValueError as exc:
            QMessageBox.warning(self, TEXTE[self.aktion][0], str(exc))
            return
        self.accept()
