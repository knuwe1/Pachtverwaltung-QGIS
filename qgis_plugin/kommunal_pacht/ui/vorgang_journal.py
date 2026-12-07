# -*- coding: utf-8 -*-
"""
Vorgangsjournal: die Aktionen aller Vorgänge (neueste zuerst) – für Administration, Analyse und Prüfung. Filter nach
Zeitraum, Objektart, Sicht (Ebenen), Aktion, Akteur, Quelle und Text; Doppelklick öffnet den Vorgang; Export als
CSV; „Integrität prüfen“ rechnet die Prüfsummen-Kette aller Einträge nach.
"""

from datetime import date, timedelta
import json
from pathlib import Path

from qgis.PyQt.QtCore import QDate, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import csv_sicher
from pachtkern import vorgang as vg
from ..core import vorgang_anker
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen
from .vorgang_dialog import EBENE_FARBE, _zeit, vorgang_zeigen

GRENZE = 5000


class VorgangJournalDialog(QDialog):
    SPALTEN = ["Zeitpunkt", "Vorgang", "Objekt", "Ebene", "Aktion", "Beschreibung", "Begründung", "Akteur", "Quelle"]

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: vg.VorgangService = ctx.vorgaenge
        self.zeilen: list[dict] = []
        self.setWindowTitle("Vorgangsjournal – alle Vorgänge")
        self.resize(1320, 720)
        lay = QVBoxLayout(self)
        info = QLabel("Alle Aktionen an Verträgen, Pächtern und Flurstücken, die neuesten zuerst. Die <b>Sicht</b> "
                      "wählt die Ebenen; ein Doppelklick öffnet den Vorgang.")
        info.setWordWrap(True)
        lay.addWidget(info)
        raster = QGridLayout()
        self.de_von, self.de_bis = QDateEdit(), QDateEdit()
        for de, d in ((self.de_von, date.today() - timedelta(days=30)), (self.de_bis, date.today())):
            de.setCalendarPopup(True)
            de.setDisplayFormat("dd.MM.yyyy")
            de.setDate(QDate(d.year, d.month, d.day))
            de.dateChanged.connect(lambda _d: self._spaeter())
        self.cb_art = QComboBox()
        self.cb_art.addItem("alle Objekte", None)
        for code, text in vg.OBJEKT_TEXT.items():
            self.cb_art.addItem(text, code)
        self.cb_sicht = QComboBox()
        for code, text in vg.SICHT_TEXT.items():
            self.cb_sicht.addItem(text, code)
        self.cb_aktion, self.cb_akteur, self.cb_quelle = QComboBox(), QComboBox(), QComboBox()
        werte = self.dienst.filterwerte()
        self.cb_aktion.addItem("alle Aktionen", None)
        for code, text in werte["aktionen"]:
            self.cb_aktion.addItem(text, code)
        self.cb_akteur.addItem("alle Akteure", None)
        for code, text in werte["akteure"]:
            self.cb_akteur.addItem(text, code)
        self.cb_quelle.addItem("alle Quellen", None)
        for q in werte["quellen"]:
            self.cb_quelle.addItem(q, q)
        for cb in (self.cb_art, self.cb_sicht, self.cb_aktion, self.cb_akteur, self.cb_quelle):
            cb.currentIndexChanged.connect(lambda _i: self._spaeter())
        self.ed_suche = QLineEdit()
        self.ed_suche.setPlaceholderText("Text, Begründung, Objekt, Vorgangsnummer, Akteur …")
        self.ed_suche.setClearButtonEnabled(True)
        self.ed_suche.textChanged.connect(lambda _t: self._spaeter())
        for i, (text, w) in enumerate((("von", self.de_von), ("bis", self.de_bis), ("Objekt", self.cb_art),
                                       ("Sicht", self.cb_sicht))):
            raster.addWidget(QLabel(text + ":"), 0, 2 * i)
            raster.addWidget(w, 0, 2 * i + 1)
        for i, (text, w) in enumerate((("Aktion", self.cb_aktion), ("Akteur", self.cb_akteur),
                                       ("Quelle", self.cb_quelle), ("Suche", self.ed_suche))):
            raster.addWidget(QLabel(text + ":"), 1, 2 * i)
            raster.addWidget(w, 1, 2 * i + 1)
        lay.addLayout(raster)

        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setWordWrap(True)
        self.tbl.doubleClicked.connect(lambda _i: self.vorgang_oeffnen())
        lay.addWidget(self.tbl, 1)
        self.lbl = QLabel()
        lay.addWidget(self.lbl)

        knoepfe = QDialogButtonBox(QDialogButtonBox.Close)
        knoepfe.button(QDialogButtonBox.Close).setText("Schließen")
        knoepfe.rejected.connect(self.reject)
        self.btn_oeffnen = QPushButton("Vorgang öffnen")
        self.btn_oeffnen.clicked.connect(lambda _c=False: self.vorgang_oeffnen())
        self.btn_csv = QPushButton("CSV …")
        self.btn_csv.clicked.connect(lambda _c=False: self.exportieren())
        self.btn_pruefen = QPushButton("Integrität prüfen …")
        self.btn_pruefen.setToolTip("Prüfsummen-Kette aller Einträge nachrechnen – zeigt veränderte, eingeschobene oder "
                                    "entfernte Einträge")
        self.btn_pruefen.clicked.connect(lambda _c=False: self.integritaet_pruefen())
        for b in (self.btn_oeffnen, self.btn_csv, self.btn_pruefen):
            b.setAutoDefault(False)
            knoepfe.addButton(b, QDialogButtonBox.ActionRole)
        lay.addWidget(knoepfe)
        hilfe_einbauen(self, "vorgang-journal")
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self.laden)
        self.laden()

    def _spaeter(self):
        self._timer.start()

    @staticmethod
    def _datum(de: QDateEdit) -> date:
        q = de.date()
        return date(q.year(), q.month(), q.day())

    def laden(self) -> list[dict]:
        self._timer.stop()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.zeilen = self.dienst.journal(
                self._datum(self.de_von), self._datum(self.de_bis), self.cb_art.currentData(),
                vg.SICHTEN[self.cb_sicht.currentData()], self.cb_aktion.currentData(), self.cb_akteur.currentData(),
                self.cb_quelle.currentData(), self.ed_suche.text().strip(), GRENZE)
        except Exception as exc:  # noqa: BLE001
            self.zeilen = []
            self.lbl.setText(f"<span style='color:#b03a2e;'>{esc(exc)}</span>")
            return []
        finally:
            QApplication.restoreOverrideCursor()
        self.tbl.setRowCount(len(self.zeilen))
        for r, z in enumerate(self.zeilen):
            werte = [_zeit(z["zeitpunkt"]), z["vorgangsnummer"],
                     f"{vg.OBJEKT_TEXT[z['objekt_art']]} {z['bezeichnung'] or z['objekt_schluessel']}",
                     vg.EBENE_TEXT.get(z["ebene"], z["ebene"]), z["aktion_text"], z["text"] or "", z["grund"] or "",
                     z["akteur_name"] or z["akteur"], z["quelle"] or ""]
            for c, w in enumerate(werte):
                item = QTableWidgetItem(w)
                item.setToolTip(w)
                if c in (3, 4):
                    item.setForeground(EBENE_FARBE.get(z["ebene"]))
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        kopf = self.tbl.horizontalHeader()
        for c, breite in ((2, 220), (4, 220), (5, 380), (6, 200), (7, 160)):
            kopf.resizeSection(c, min(kopf.sectionSize(c), breite))
        kopf.setSectionResizeMode(5, QHeaderView.Stretch)
        self.lbl.setText(f"{len(self.zeilen)} Einträge" + (f" – es werden höchstens {GRENZE} angezeigt, bitte den "
                                                            "Zeitraum oder die Filter einschränken"
                                                            if len(self.zeilen) >= GRENZE else ""))
        self.btn_csv.setEnabled(bool(self.zeilen))
        return self.zeilen

    def markiert(self) -> dict | None:
        r = self.tbl.currentRow()
        return self.zeilen[r] if 0 <= r < len(self.zeilen) and self.tbl.selectedItems() else None

    def vorgang_oeffnen(self):
        z = self.markiert()
        if z:
            return vorgang_zeigen(self.ctx, z["objekt_art"], z["objekt_schluessel"], self)
        return None

    def exportieren(self, pfad: str | None = None) -> Path | None:
        if not self.zeilen:
            return None
        if not isinstance(pfad, str):
            pfad, _ = QFileDialog.getSaveFileName(self, "Journal speichern", f"Vorgangsjournal_{date.today()}.csv",
                                                  "CSV (*.csv)")
            if not pfad:
                return None
        ziel = Path(pfad).with_suffix(".csv")
        with ziel.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv_sicher.writer(f, delimiter=";")
            w.writerow(self.SPALTEN + ["Anmeldename", "Datenbankbenutzer", "Geschäftsvorfall", "Kette", "Details"])
            for z in self.zeilen:
                w.writerow([_zeit(z["zeitpunkt"]), z["vorgangsnummer"],
                            f"{vg.OBJEKT_TEXT[z['objekt_art']]} {z['bezeichnung'] or z['objekt_schluessel']}",
                            vg.EBENE_TEXT.get(z["ebene"], z["ebene"]), z["aktion_text"], z["text"] or "",
                            z["grund"] or "", z["akteur_name"] or z["akteur"], z["quelle"] or "", z["akteur"],
                            z["db_benutzer"], z["geschaeftsvorfall"], z["kette"] or "",
                            json.dumps(z["details"], ensure_ascii=False, default=str) if z["details"] else ""])
        self.ctx.message("Vorgangsjournal", f"Gespeichert: {ziel}", "success")
        return ziel

    def integritaet_pruefen(self, melden: bool = True) -> dict:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            e = vorgang_anker.pruefen(self.dienst, self.dienst.db.config)  # mit Anker (#463)
        finally:
            QApplication.restoreOverrideCursor()
        if e["ok"]:
            text = (f"Die Prüfsummen-Kette ist vollständig und unverändert: {e['anzahl']} versiegelte Einträge.\n\n"
                    f"Letzte Prüfsumme:\n{e['letzte'] or '–'}\n\nDiese Prüfsumme kann z. B. in einer Akte festgehalten "
                    "werden: Jede spätere Änderung an früheren Einträgen fällt dann auf.")
            text += (f"\n\nVerglichen mit der Prüfung vom {e['anker']['am'] or '–'} an diesem Arbeitsplatz "
                     f"({e['anker']['anzahl']} Einträge): kein Eintrag entfernt." if e.get("anker") else
                     "\n\nErste Prüfung an diesem Arbeitsplatz: Ihr Stand wird im QGIS-Profil festgehalten; spätere "
                     "Prüfungen erkennen damit auch ein gekürztes Ende der Kette.")
        else:
            text = (f"Die Prüfung meldet {len(e['befunde'])} Auffälligkeit(en):\n\n" + "\n".join(
                f"Nr. {b['kette']} (Eintrag {b['aktion_id']}): {b['befund']}" for b in e["befunde"][:20])
                + ("\n…" if len(e["befunde"]) > 20 else ""))
        if melden:
            (QMessageBox.information if e["ok"] else QMessageBox.warning)(self, "Integrität der Vorgänge", text)
        self.laden()
        return e
