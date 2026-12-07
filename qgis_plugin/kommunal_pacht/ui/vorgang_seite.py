# -*- coding: utf-8 -*-
"""Stammdaten-Seite „Vorgänge“: Aktionskatalog – Bezeichnung und Begründungspflicht je Aktion."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHeaderView,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import vorgang as vg
from .kartenkopie_seite import KartenkopieSeite
from .stammdaten_dialog import StammdatenSeite, register_stammdaten_seite


class VorgangSeite(StammdatenSeite):
    titel = "Vorgänge"
    SPALTEN = ["Ebene", "Aktion", "Begründung"]

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self.dienst = vg.VorgangService(stammdaten.db)
        lay = QVBoxLayout(self)
        info = QLabel(
            "Jede Aktion an einem Vertrag, Pächter oder Flurstück steht im <b>Vorgang</b> des Objekts (Kap. 9.10). "
            "Hier legen Sie je Aktion fest, wie sie heißt und ob beim Speichern eine <b>Begründung</b> verlangt wird: "
            "<b>Pflicht</b> – der Dialog fragt danach und speichert erst mit Begründung; <b>optional</b> bzw. "
            "<b>keine</b> – es wird nicht gefragt (Dialoge mit eigenem Feld „Grund“ übernehmen ihn trotzdem). "
            "Aktionen mit Pflicht-Grund im Dialog (z. B. Pachtfläche beenden) verlangen ihn unabhängig davon.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        lay.addWidget(self.tbl, 1)
        self._katalog: list[dict] = []
        self._fehler = ""

    def laden(self):
        try:
            self._katalog = self.dienst.katalog()
            self._fehler = ""
        except Exception as exc:  # noqa: BLE001 – Vorgänge noch nicht eingerichtet
            self._katalog, self._fehler = [], str(exc)
        self.tbl.setRowCount(len(self._katalog))
        for r, e in enumerate(self._katalog):
            ebene = QTableWidgetItem(vg.EBENE_TEXT.get(e["ebene"], e["ebene"]))
            ebene.setFlags(Qt.ItemIsEnabled)
            ebene.setData(Qt.UserRole, e["code"])
            ebene.setToolTip(e["code"])
            self.tbl.setItem(r, 0, ebene)
            name = QTableWidgetItem(e["bezeichnung"])
            name.setToolTip(f"Kürzel {e['code']} – Bezeichnung in der Vorgangsakte (änderbar)")
            self.tbl.setItem(r, 1, name)
            cb = QComboBox()
            for code, text in vg.BEGRUENDUNG_TEXT.items():
                cb.addItem(text, code)
            cb.setCurrentIndex(max(0, cb.findData(e["begruendung"])))
            cb.setEnabled(e["ebene"] != vg.TECHNISCH)  # technische Einträge entstehen ohne Dialog
            self.tbl.setCellWidget(r, 2, cb)

    def eintraege(self) -> list[dict]:
        ergebnis = []
        for r in range(self.tbl.rowCount()):
            ergebnis.append({"code": self.tbl.item(r, 0).data(Qt.UserRole),
                             "bezeichnung": self.tbl.item(r, 1).text().strip(),
                             "begruendung": self.tbl.cellWidget(r, 2).currentData()})
        return ergebnis

    def setze_begruendung(self, code: str, begruendung: str) -> bool:
        for r in range(self.tbl.rowCount()):
            if self.tbl.item(r, 0).data(Qt.UserRole) == code:
                cb = self.tbl.cellWidget(r, 2)
                cb.setCurrentIndex(cb.findData(begruendung))
                return True
        return False

    def speichern(self) -> bool:
        if not self._katalog:
            return True
        alt = {e["code"]: (e["bezeichnung"], e["begruendung"]) for e in self._katalog}
        geaendert = [e for e in self.eintraege() if alt.get(e["code"]) != (e["bezeichnung"], e["begruendung"])]
        if not geaendert:  # nur Änderungen speichern
            return True
        try:
            self.dienst.katalog_speichern(geaendert)
        except ValueError as exc:
            QMessageBox.warning(self, "Vorgänge", str(exc))
            return False
        self._katalog = self.dienst.katalog()
        return True


register_stammdaten_seite(VorgangSeite, nach=KartenkopieSeite)
