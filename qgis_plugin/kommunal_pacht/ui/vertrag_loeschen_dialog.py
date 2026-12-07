# -*- coding: utf-8 -*-
"""
Dialog „Vertrag löschen“: prüft die markierten Verträge (keine Pachtflächen, keine Dokumente, kein Nachtrag), nennt,
was mit ihnen entfällt, und löscht die löschbaren mit Grund. „Löschprotokoll …“ zeigt die bisherigen Löschungen.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import vertrag_loeschen as vl
from pachtkern.aufgaben import anmeldename
from .hilfe_fenster import hilfe_einbauen

ROT, GRUEN = QColor("#b03a2e"), QColor("#1b5e20")


class VertragLoeschenDialog(QDialog):
    SPALTEN = ["Vertrag", "Pächter", "Status", "Prüfung"]

    def __init__(self, ctx, vertrag_ids: list[int], parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: vl.VertragLoeschenService = ctx.vertrag_loeschen
        self.geloescht: list[str] = []
        self.setWindowTitle("Vertrag löschen")
        self.resize(820, 420)
        lay = QVBoxLayout(self)
        hinweis = QLabel("Gelöscht werden nur Verträge <b>ohne Pachtflächen</b> (auch ohne beendete Lose) und <b>ohne "
                         "Dokumente</b>. Pachtflächen beenden und endgültig löschen bzw. einem anderen Vertrag zuordnen "
                         "Sie vorher im Tab <i>Pachtflächen</i>, Dokumente im Tab <i>Dokumente</i>.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.tbl, 1)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        zeile = QHBoxLayout()
        zeile.addWidget(QLabel("Grund:"))
        self.ed_grund = QLineEdit()
        self.ed_grund.setPlaceholderText("z. B. irrtümlich angelegt, doppelt erfasst – steht im Löschprotokoll")
        self.ed_grund.textChanged.connect(lambda _t: self._knoepfe())
        zeile.addWidget(self.ed_grund, 1)
        lay.addLayout(zeile)
        unten = QHBoxLayout()
        self.btn_protokoll = QPushButton("Löschprotokoll …")
        self.btn_protokoll.setAutoDefault(False)
        self.btn_protokoll.clicked.connect(lambda _c=False: self.protokoll_zeigen())
        unten.addWidget(self.btn_protokoll)
        unten.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Löschen")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(lambda: self.loeschen())
        self.buttons.rejected.connect(self.reject)
        unten.addWidget(self.buttons)
        lay.addLayout(unten)
        self.pruefung = self.dienst.pruefen(vertrag_ids)
        self._fuellen()
        hilfe_einbauen(self, "vertrag-loeschen")

    # ------------------------------------------------------------------
    def loeschbar(self) -> list[dict]:
        return [p for p in self.pruefung if not p["hindernisse"]]

    def _fuellen(self):
        self.tbl.setRowCount(len(self.pruefung))
        for r, p in enumerate(self.pruefung):
            if p["hindernisse"]:
                text, farbe = "nicht löschbar: " + ", ".join(p["hindernisse"]), ROT
            else:
                mit = self.dienst.mit_text(p["mit"])
                text, farbe = "löschbar" + (f" – entfällt mit: {mit}" if mit else ""), GRUEN
            for c, wert in enumerate([p["vertragsnummer"], p["paechter"], (p["status"] or "").capitalize(), text]):
                item = QTableWidgetItem(wert)
                item.setToolTip(wert)
                if c == 3:
                    item.setForeground(farbe)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        n, gesamt = len(self.loeschbar()), len(self.pruefung)
        if not n:
            self.lbl.setText("<span style='color:#b03a2e;'><b>Kein Vertrag kann gelöscht werden.</b></span>")
        elif n < gesamt:
            self.lbl.setText(f"<b>{n} von {gesamt} Verträgen</b> können gelöscht werden; die übrigen bleiben.")
        else:
            self.lbl.setText(f"<b>{n} Vertrag/Verträge</b> können gelöscht werden.")
        self._knoepfe()

    def _knoepfe(self):
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.loeschbar()) and bool(self.ed_grund.text().strip()))

    def loeschen(self, nachfragen: bool = True) -> list[str]:
        ziel = self.loeschbar()
        if not ziel:
            return []
        nummern = ", ".join(p["vertragsnummer"] for p in ziel[:5]) + (" …" if len(ziel) > 5 else "")
        if nachfragen and QMessageBox.question(
                self, "Vertrag löschen", f"{len(ziel)} Vertrag/Verträge endgültig löschen?\n{nummern}\n\n"
                "Das lässt sich nicht rückgängig machen.") != QMessageBox.Yes:
            return []
        try:
            self.geloescht = self.dienst.loeschen([p["id"] for p in ziel], self.ed_grund.text(), anmeldename())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Vertrag löschen", str(exc).strip())
            self.pruefung = self.dienst.pruefen([p["id"] for p in self.pruefung])
            self._fuellen()
            return []
        self.accept()
        return self.geloescht

    def protokoll_zeigen(self) -> QDialog:
        dlg = LoeschprotokollDialog(self.dienst, self)
        dlg.exec_()
        return dlg


class LoeschprotokollDialog(QDialog):
    SPALTEN = ["Gelöscht am", "Vertrag", "Pächter", "Grund", "von"]

    def __init__(self, dienst: vl.VertragLoeschenService, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Löschprotokoll der Verträge")
        self.resize(820, 420)
        lay = QVBoxLayout(self)
        self.zeilen = dienst.protokoll()
        self.tbl = QTableWidget(len(self.zeilen), len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        for r, z in enumerate(self.zeilen):
            werte = [f"{z['geloescht_am']:%d.%m.%Y %H:%M}", z["vertragsnummer"], z["paechter"] or "", z["grund"],
                     z["geloescht_von"] or ""]
            for c, w in enumerate(werte):
                item = QTableWidgetItem(w)
                item.setToolTip(w)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.tbl, 1)
        if not self.zeilen:
            lay.addWidget(QLabel("Bisher wurde kein Vertrag gelöscht."))
        knopf = QDialogButtonBox(QDialogButtonBox.Close)
        knopf.button(QDialogButtonBox.Close).setText("Schließen")
        knopf.rejected.connect(self.reject)
        lay.addWidget(knopf)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        hilfe_einbauen(self, "vertrag-loeschen")
