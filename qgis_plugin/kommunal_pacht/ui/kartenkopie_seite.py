# -*- coding: utf-8 -*-
"""Stammdaten-Seite „Kartenkopie“: Elemente und Texte des Textblocks, Vorgaben für Papier, Umriss und PNG."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core import kartenkopie as kk
from .stammdaten_dialog import LageplanSeite, StammdatenSeite, register_stammdaten_seite


class KartenkopieSeite(StammdatenSeite):
    titel = "Kartenkopie"
    SPALTEN = ["an", "Element", "Text (Platzhalter in {…}) bzw. Zeilen"]

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        info = QLabel("Der <b>Textblock</b> steht unten rechts auf jeder Kartenkopie. Haken Sie die Elemente an, die "
                      "erscheinen sollen, ändern Sie die Texte direkt in der Tabelle und legen Sie die Reihenfolge "
                      "fest. Texte können Platzhalter enthalten:")
        info.setWordWrap(True)
        lay.addWidget(info)
        platz = QLabel("  ".join(f"<b>{{{k}}}</b> {v}" for k, v in kk.PLATZHALTER.items()))
        platz.setWordWrap(True)
        platz.setStyleSheet("color: #444;")
        platz.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(platz)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        lay.addWidget(self.tbl, 1)
        zeile = QHBoxLayout()
        self.btn_hoch = QPushButton("▲ nach oben")
        self.btn_hoch.clicked.connect(lambda _c=False: self.verschieben(-1))
        self.btn_runter = QPushButton("▼ nach unten")
        self.btn_runter.clicked.connect(lambda _c=False: self.verschieben(1))
        self.btn_text = QPushButton("+ Text")
        self.btn_text.setToolTip("Weitere Textzeile, z. B. ein Hinweis oder das Aktenzeichen")
        self.btn_text.clicked.connect(lambda _c=False: self.text_hinzufuegen())
        self.btn_weg = QPushButton("Entfernen")
        self.btn_weg.setToolTip("Nur Textzeilen lassen sich entfernen; andere Elemente abhaken")
        self.btn_weg.clicked.connect(lambda _c=False: self.entfernen())
        self.btn_standard = QPushButton("Vorgabe wiederherstellen")
        self.btn_standard.clicked.connect(lambda _c=False: self.setzen(kk.bereinigt(None)))
        for b in (self.btn_hoch, self.btn_runter, self.btn_text, self.btn_weg):
            zeile.addWidget(b)
        zeile.addStretch(1)
        zeile.addWidget(self.btn_standard)
        lay.addLayout(zeile)

        grp = QGroupBox("Vorgaben im Dialog „Kartenkopie“")
        form = QFormLayout(grp)
        self.cb_papier = QComboBox()
        for code in (kk.A4, kk.A3):
            self.cb_papier.addItem(f"DIN {code}", code)
        form.addRow("Papier:", self.cb_papier)
        self.cb_umriss = QComboBox()
        for code, text in kk.UMRISS_TEXT.items():
            self.cb_umriss.addItem(text, code)
        form.addRow("Rot umranden:", self.cb_umriss)
        self.sp_dpi = QSpinBox()
        self.sp_dpi.setRange(72, 600)
        self.sp_dpi.setSuffix(" dpi")
        form.addRow("Auflösung PNG:", self.sp_dpi)
        lay.addWidget(grp)
        self._gespeichert = None

    # ------------------------------------------------------------------
    def _zeile(self, r: int, e: dict):
        an = QTableWidgetItem()
        an.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        an.setCheckState(Qt.Checked if e.get("an") else Qt.Unchecked)
        an.setData(Qt.UserRole, dict(e))
        self.tbl.setItem(r, 0, an)
        name = QTableWidgetItem(kk.ELEMENT_TEXT[e["typ"]])
        name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.tbl.setItem(r, 1, name)
        if e["typ"] in kk.MIT_TEXT:
            wert = QTableWidgetItem(e.get("text") or "")
            wert.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
        elif e["typ"] == kk.OBJEKTE:
            wert = QTableWidgetItem(str(e.get("zeilen") or 6))
            wert.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
            wert.setToolTip("höchstens so viele Zeilen (weitere als „… und n weitere“)")
        else:
            wert = QTableWidgetItem("")
            wert.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.tbl.setItem(r, 2, wert)

    def setzen(self, daten: dict):
        self.tbl.setRowCount(0)
        for e in daten["elemente"]:
            r = self.tbl.rowCount()
            self.tbl.insertRow(r)
            self._zeile(r, e)
        self.cb_papier.setCurrentIndex(max(0, self.cb_papier.findData(daten["papier"])))
        self.cb_umriss.setCurrentIndex(max(0, self.cb_umriss.findData(daten["umriss"])))
        self.sp_dpi.setValue(int(daten["png_dpi"]))
        self._knoepfe()

    def elemente(self) -> list[dict]:
        ergebnis = []
        for r in range(self.tbl.rowCount()):
            e = dict(self.tbl.item(r, 0).data(Qt.UserRole))
            e["an"] = self.tbl.item(r, 0).checkState() == Qt.Checked
            wert = self.tbl.item(r, 2).text().strip()
            if e["typ"] in kk.MIT_TEXT:
                e["text"] = wert
            elif e["typ"] == kk.OBJEKTE:
                try:
                    e["zeilen"] = int(wert)
                except ValueError:
                    e["zeilen"] = 6
            ergebnis.append(e)
        return ergebnis

    def daten(self) -> dict:
        return kk.bereinigt({"elemente": self.elemente(), "papier": self.cb_papier.currentData(),
                             "umriss": self.cb_umriss.currentData(), "png_dpi": self.sp_dpi.value()})

    def _knoepfe(self):
        r = self.tbl.currentRow() if self.tbl.selectedItems() else -1
        self.btn_hoch.setEnabled(r > 0)
        self.btn_runter.setEnabled(0 <= r < self.tbl.rowCount() - 1)
        self.btn_weg.setEnabled(r >= 0 and self.tbl.item(r, 0).data(Qt.UserRole)["typ"] == kk.TEXT)

    def verschieben(self, schritt: int):
        r = self.tbl.currentRow()
        ziel = r + schritt
        if r < 0 or not 0 <= ziel < self.tbl.rowCount():
            return
        elemente = self.elemente()
        elemente[r], elemente[ziel] = elemente[ziel], elemente[r]
        self.setzen(dict(self.daten(), elemente=elemente))
        self.tbl.selectRow(ziel)

    def text_hinzufuegen(self, text: str = "") -> int:
        r = self.tbl.currentRow() + 1 if self.tbl.selectedItems() else self.tbl.rowCount()
        self.tbl.insertRow(r)
        self._zeile(r, {"typ": kk.TEXT, "an": True, "text": text})
        self.tbl.selectRow(r)
        self.tbl.editItem(self.tbl.item(r, 2))
        return r

    def entfernen(self):
        r = self.tbl.currentRow()
        if r >= 0 and self.tbl.item(r, 0).data(Qt.UserRole)["typ"] == kk.TEXT:
            self.tbl.removeRow(r)
        self._knoepfe()

    # ------------------------------------------------------------------
    def laden(self):
        daten = kk.lese_einstellungen(self.stammdaten)
        self._gespeichert = daten
        self.setzen(daten)

    def speichern(self) -> bool:
        daten = self.daten()
        if daten != self._gespeichert:  # nur Änderungen speichern
            kk.speichere_einstellungen(self.stammdaten, daten)
            self._gespeichert = daten
        return True


register_stammdaten_seite(KartenkopieSeite, nach=LageplanSeite)
