# -*- coding: utf-8 -*-
"""
Dialog „Pachtlose verschmelzen“ (Issue #146): mehrere angrenzende Lose eines Vertrags zu einem. Das führende Los
behält Nutzungsart, Preis und Auflagen und bekommt die Gesamtfläche; die übrigen werden gelöscht
(core/pachtflaeche_status.py: PachtflaecheStatusService.verschmelzen).
"""

import getpass

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern.dokumente import pachtzins_berechnet
from pachtkern.pachtflaeche_status import PachtflaecheStatusService
from .framework.table_utils import fmt_betrag, fmt_num
from .hilfe_fenster import hilfe_einbauen


class PachtflaecheVerschmelzenDialog(QDialog):
    """Vorschau, führendes Los, Bezeichnung und Grund; Verschmelzen in einer Transaktion."""

    def __init__(self, dienst: PachtflaecheStatusService, flaeche_ids: list[int], parent=None):
        super().__init__(parent)
        self.dienst = dienst
        self.info = dienst.verschmelzen_vorschau(flaeche_ids)  # ValueError: Aufrufer zeigt den Hinweis
        self.ergebnis: dict | None = None
        lose = self.info["lose"]
        self.berechnet = pachtzins_berechnet(dienst.db)
        self.setWindowTitle(f"Pachtlose verschmelzen – Vertrag {self.info['vertrag']['vertragsnummer']}")
        self.resize(680, 420)

        lay = QVBoxLayout(self)
        kopf = QLabel(f"<b>{len(lose)} Pachtlose</b> werden zu einem Los mit zusammen "
                      f"<b>{fmt_num(self.info['flaeche_m2'] / 10000, 4)} ha</b> verschmolzen. Das führende Los behält "
                      "Nutzungsart, Preis und Auflagen; die übrigen werden gelöscht. Gemeinsame Grenzen – auch die "
                      "der Teilflächen in den Flurstücken – entfallen.")
        kopf.setWordWrap(True)
        lay.addWidget(kopf)

        spalten = ["Pachtlos", "Nutzungsart", "Fläche (ha)"] + (["Preis", "Pachtzins"] if self.berechnet else [])
        self.tbl = QTableWidget(len(lose), len(spalten))
        self.tbl.setHorizontalHeaderLabels(spalten)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for r, lo in enumerate(lose):
            werte = [lo["los_bezeichnung"], lo["nutzungsart"] or lo["nutzungsart_code"],
                     fmt_num(float(lo["flaeche_gis_m2"] or 0) / 10000, 4)]
            if self.berechnet:
                werte += [fmt_betrag(lo["preis_pro_einheit_eur"]), fmt_betrag(lo["pachtzins_berechnet_eur"])]
            for c, wert in enumerate(werte):
                item = QTableWidgetItem(str(wert))
                if c >= 2:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        lay.addWidget(self.tbl, 1)

        form = QFormLayout()
        self.cb_fuehrend = QComboBox()
        for lo in lose:
            self.cb_fuehrend.addItem(f"{lo['los_bezeichnung']} ({lo['nutzungsart'] or lo['nutzungsart_code']})", lo["id"])
        # Vorgabe: das größte Los
        groesstes = max(range(len(lose)), key=lambda i: float(lose[i]["flaeche_gis_m2"] or 0))
        self.cb_fuehrend.setCurrentIndex(groesstes)
        self.cb_fuehrend.currentIndexChanged.connect(self._fuehrend_geaendert)
        form.addRow("Führendes Los:", self.cb_fuehrend)
        self.ed_bezeichnung = QLineEdit()
        form.addRow("Bezeichnung danach:", self.ed_bezeichnung)
        self.ed_grund = QLineEdit()
        self.ed_grund.setPlaceholderText("Pflichtangabe für das Revisions-Log, z. B. „Bewirtschaftungseinheit“")
        self.ed_grund.textChanged.connect(self._knopf)
        form.addRow("Grund:*", self.ed_grund)
        lay.addLayout(form)
        self.lbl_hinweis = QLabel()
        self.lbl_hinweis.setWordWrap(True)
        lay.addWidget(self.lbl_hinweis)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Verschmelzen")
        self.buttons.accepted.connect(self._verschmelzen)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._fuehrend_geaendert()
        self._knopf()
        hilfe_einbauen(self, "pachtflaeche-verschmelzen")

    def fuehrend(self) -> dict:
        return next(lo for lo in self.info["lose"] if lo["id"] == self.cb_fuehrend.currentData())

    def _fuehrend_geaendert(self, *_):
        lo = self.fuehrend()
        self.ed_bezeichnung.setText(lo["los_bezeichnung"])
        arten = {x["nutzungsart_code"] for x in self.info["lose"]}
        preise = {float(x["preis_pro_einheit_eur"] or 0) for x in self.info["lose"]}
        hinweise = []
        if len(arten) > 1:
            hinweise.append(f"Die Lose haben verschiedene Nutzungsarten – danach gilt „{lo['nutzungsart'] or lo['nutzungsart_code']}“.")
        if self.berechnet and len(preise) > 1:
            hinweise.append(f"Die Preise unterscheiden sich – danach gilt {fmt_betrag(lo['preis_pro_einheit_eur'])} "
                            "für die ganze Fläche; der berechnete Pachtzins ändert sich entsprechend.")
        self.lbl_hinweis.setText(" ".join(hinweise))

    def _knopf(self, *_):
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.ed_grund.text().strip()))

    def _verschmelzen(self):
        try:
            self.ergebnis = self.dienst.verschmelzen(
                [lo["id"] for lo in self.info["lose"]], self.cb_fuehrend.currentData(), self.ed_grund.text(),
                bearbeiter=getpass.getuser(), los_bezeichnung=self.ed_bezeichnung.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Pachtlose verschmelzen", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Pachtlose verschmelzen", f"Die Pachtlose konnten nicht verschmolzen werden:\n{exc}")
            return
        self.accept()
