# -*- coding: utf-8 -*-
"""
Dialog „Dokumentenordner verarbeiten“: Ordner wählen, mit „Prüfen“ prüfen lassen (Simulation – es wird nichts
angelegt oder verschoben), das Ergebnis je Dokument und als Zusammenfassung ansehen und erst nach Rückfrage
durchführen. Danach stehen Protokoll und Zielordner zum Öffnen bereit.

Prüfen und Durchführen zeigen den Fortschritt im Dialog (Balken, Datei, Seite); der Knopf „Prüfen“ wird währenddessen
zu „Abbrechen“. Abgebrochen wird kontrolliert: die Prüfung auch mitten in einer Datei, das Durchführen nach dem
laufenden Dokument.
"""

from pathlib import Path

from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import ordner_import as oi
from pachtkern.aufgaben import anmeldename
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen

GRUEN, ROT, GRAU = QColor("#1b5e20"), QColor("#b03a2e"), QColor("#666666")
NOCH_NICHT = "Noch nicht geprüft – wählen Sie einen Ordner und klicken Sie auf „Prüfen“."


class OrdnerImportDialog(QDialog):
    SPALTEN = ["Datei", "Art", "Flurstück", "Pächter", "Ergebnis", "Begründung / Hinweis"]

    def __init__(self, ctx, ordner: str | None = None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: oi.OrdnerImportService = ctx.ordner_import
        self.plan: oi.Plan | None = None
        self.setWindowTitle("Dokumentenordner verarbeiten")
        self.resize(1280, 660)
        lay = QVBoxLayout(self)
        hinweis = QLabel(
            "Der Ordner wird mit allen Unterordnern nach <b>PDF-Dokumenten</b> durchsucht. Ein Dokument ist "
            "<b>klassifiziert</b>, wenn Dokumentart (Pachtvertrag oder sonstiges), Flurstück und Pächter eindeutig "
            "feststehen. Klassifizierte Dokumente werden am passenden Vertrag abgelegt – gibt es zu einem Pachtvertrag "
            "noch keinen, wird er als Entwurf angelegt – und nach „" + oi.ZIELORDNER + "“ verschoben, "
            "je Vertrag in einen Unterordner mit der Vertragsnummer. "
            "<b>Zuerst wird nur geprüft</b>; angelegt und verschoben wird erst nach Ihrer Bestätigung.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        zeile = QHBoxLayout()
        zeile.addWidget(QLabel("Ordner:"))
        self.ed_ordner = QLineEdit(ordner or "")
        self.ed_ordner.textChanged.connect(lambda _t: self._ordner_geaendert())
        zeile.addWidget(self.ed_ordner, 1)
        self.btn_waehlen = QPushButton("Ordner wählen …")
        self.btn_waehlen.clicked.connect(lambda _c=False: self.ordner_waehlen())
        self.btn_pruefen = QPushButton("Prüfen")
        self.btn_pruefen.setToolTip("Ordner durchsuchen und Dokumente klassifizieren – es wird nichts geändert")
        self.btn_pruefen.clicked.connect(lambda _c=False: self.pruefen_oder_abbrechen())
        for b in (self.btn_waehlen, self.btn_pruefen):
            b.setAutoDefault(False)
            zeile.addWidget(b)
        lay.addLayout(zeile)

        # Fortschritt im Dialog – sichtbar nur während Prüfen bzw. Durchführen
        self.balken = QProgressBar()
        self.balken.setTextVisible(True)
        self.lbl_fortschritt = QLabel()
        self.lbl_fortschritt.setStyleSheet("color: #444;")
        lay.addWidget(self.balken)
        lay.addWidget(self.lbl_fortschritt)
        self._laeuft = ""  # "pruefen", "durchfuehren" oder ""
        self._abbruch = False

        self.lbl = QLabel(NOCH_NICHT)
        self.lbl.setWordWrap(True)
        self.lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lbl)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setWordWrap(True)
        self.tbl.setTextElideMode(Qt.ElideMiddle)
        lay.addWidget(self.tbl, 1)
        self.chk_nur = QCheckBox("nur klassifizierte Dokumente zeigen")
        self.chk_nur.toggled.connect(lambda _a: self._fuellen())
        lay.addWidget(self.chk_nur)

        unten = QHBoxLayout()
        self.btn_protokoll = QPushButton("Protokoll öffnen")
        self.btn_protokoll.clicked.connect(lambda _c=False: self.oeffnen(self.plan.protokoll_datei))
        self.btn_zielordner = QPushButton("Zielordner öffnen")
        self.btn_zielordner.clicked.connect(lambda _c=False: self.oeffnen(self.plan.zielordner))
        for b in (self.btn_protokoll, self.btn_zielordner):
            b.setAutoDefault(False)
            unten.addWidget(b)
        unten.addStretch(1)
        self.btn_durchfuehren = QPushButton("Durchführen …")
        self.btn_durchfuehren.setToolTip("Verträge anlegen, Dokumente ablegen und Dateien verschieben – nach Rückfrage")
        self.btn_durchfuehren.setAutoDefault(False)
        self.btn_durchfuehren.clicked.connect(lambda _c=False: self.durchfuehren())
        unten.addWidget(self.btn_durchfuehren)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.button(QDialogButtonBox.Close).setText("Schließen")
        self.buttons.rejected.connect(self.reject)
        unten.addWidget(self.buttons)
        lay.addLayout(unten)
        hilfe_einbauen(self, "dokumentenordner")
        self._knoepfe()

    # ------------------------------------------------------------------
    def _knoepfe(self):
        p = self.plan
        frei = not self._laeuft
        self.balken.setVisible(not frei)
        self.lbl_fortschritt.setVisible(not frei)
        self.ed_ordner.setEnabled(frei)
        self.btn_waehlen.setEnabled(frei)
        self.btn_pruefen.setText("Prüfen" if frei else "Abbrechen")
        self.btn_pruefen.setToolTip("Ordner durchsuchen und Dokumente klassifizieren – es wird nichts geändert" if frei
                                    else "Vorgang kontrolliert abbrechen")
        self.btn_pruefen.setEnabled((bool(self.ed_ordner.text().strip()) if frei else not self._abbruch))
        self.btn_durchfuehren.setEnabled(frei and bool(p and not p.ausgefuehrt and not p.abgebrochen
                                                      and p.klassifizierte()))
        self.buttons.button(QDialogButtonBox.Close).setEnabled(frei)
        self.btn_protokoll.setVisible(bool(p and p.protokoll_datei))
        self.btn_zielordner.setVisible(bool(p and p.ausgefuehrt))

    def ordner_waehlen(self) -> str:
        """Ordner auswählen – geprüft wird erst mit „Prüfen“."""
        pfad = QFileDialog.getExistingDirectory(self, "Ordner mit Dokumenten wählen", self.ed_ordner.text())
        if pfad:
            self.ed_ordner.setText(pfad)
            self.btn_pruefen.setFocus()
        return pfad

    def _ordner_geaendert(self):
        """Anderer Ordner: das bisherige Ergebnis gilt nicht mehr."""
        if self.plan is not None and not self._laeuft:
            self.plan = None
            self.tbl.setRowCount(0)
            self.lbl.setText(NOCH_NICHT)
        self._knoepfe()

    def _starten(self, vorgang: str, text: str):
        self._laeuft, self._abbruch = vorgang, False
        self.balken.setRange(0, 0)  # zunächst „beschäftigt“, bis die Anzahl feststeht
        self.lbl_fortschritt.setText(text)
        self._knoepfe()
        QApplication.processEvents()

    def _beenden(self):
        self._laeuft, self._abbruch = "", False
        self._knoepfe()

    def _melden(self, i: int, n: int, text: str) -> bool:
        """Fortschritt anzeigen und die Oberfläche bedienbar halten; False nach „Abbrechen“."""
        if n:
            self.balken.setRange(0, n)
            self.balken.setValue(i)
            self.balken.setFormat(f"%v von {n} Dokumenten")
            self.lbl_fortschritt.setText(text)
        else:
            self.balken.setRange(0, 0)
            self.lbl_fortschritt.setText(text)
        QApplication.processEvents()
        return not self._abbruch

    def abbrechen(self):
        """Laufenden Vorgang kontrolliert beenden (wirkt beim nächsten Fortschrittsschritt)."""
        if self._laeuft and not self._abbruch:
            self._abbruch = True
            self.lbl_fortschritt.setText("Wird abgebrochen …")
            self._knoepfe()

    def pruefen_oder_abbrechen(self):
        if self._laeuft:
            self.abbrechen()
        else:
            self.pruefen()

    def reject(self):
        if self._laeuft:  # Schließen während eines Laufs bricht ihn ab, statt das Fenster wegzunehmen
            self.abbrechen()
            return
        super().reject()

    def pruefen(self) -> oi.Plan | None:
        """Simulation: Ordner durchsuchen und klassifizieren, Ergebnis anzeigen."""
        ordner = self.ed_ordner.text().strip()
        if not ordner or self._laeuft:
            return None
        self._starten("pruefen", "Ordner wird durchsucht …")
        try:
            self.plan = self.dienst.pruefen(ordner, self._melden)
        except Exception as exc:  # noqa: BLE001
            self._beenden()
            QMessageBox.warning(self, "Dokumentenordner", str(exc).strip())
            return None
        self._beenden()
        self._fuellen()
        return self.plan

    def _zusammenfassung(self) -> str:
        p = self.plan
        z = p.zahlen()
        teile = [f"<b>Ergebnis der Prüfung</b> – es wurde noch nichts angelegt oder verschoben."
                 if not p.ausgefuehrt else "<b>Durchgeführt.</b>",
                 f"{z['pdf']} PDF-Dokument(e) geprüft"
                 + (f", {z['uebersprungen']} andere Datei(en) übersprungen" if z["uebersprungen"] else "") + "."]
        if z["klassifiziert"]:
            teile.append(f"<span style='color:#1b5e20;'><b>{z['klassifiziert']} klassifiziert:</b></span> "
                         f"{z['neue_vertraege']} neue(r) Vertrag/Verträge"
                         + (f" (dabei {z['neue_paechter']} neue(r) Pächter)" if z["neue_paechter"] else "")
                         + f", {z['zuordnen']} Dokument(e) zu vorhandenen bzw. diesen neuen Verträgen.")
        else:
            teile.append("<span style='color:#b03a2e;'><b>Kein Dokument ist klassifiziert.</b></span>")
        teile.append(f"{z['bleiben']} nicht klassifiziert – bleiben liegen.")
        if p.ausgefuehrt:
            teile.append(f"<b>{z['erledigt']} abgelegt</b>" + (f", <span style='color:#b03a2e;'>{esc(z['fehler'])} mit "
                                                              "Fehler</span>" if z["fehler"] else "") + ".")
        if p.abgebrochen:
            teile.append("<span style='color:#b03a2e;'><b>Die Prüfung wurde abgebrochen</b> – nicht alle Dateien sind "
                         "geprüft. Zum Durchführen bitte erneut prüfen.</span>")
        if not p.ocr_verfuegbar:
            teile.append("<span style='color:#b03a2e;'>Die Texterkennung ist auf diesem Arbeitsplatz nicht eingerichtet "
                         "– eingescannte PDFs ohne Textebene lassen sich nicht lesen.</span>")
        return " ".join(teile)

    def _fuellen(self):
        p = self.plan
        if p is None:
            return
        self.lbl.setText(self._zusammenfassung())
        zeilen = [d for d in p.dokumente if d.klassifiziert or not self.chk_nur.isChecked()]
        self.tbl.setRowCount(len(zeilen))
        for r, d in enumerate(zeilen):
            if d.fehler:
                ergebnis, farbe = ("abgelegt, nicht verschoben" if d.erledigt else "Fehler"), ROT
            elif d.erledigt:
                ergebnis, farbe = "abgelegt: " + d.aktion_text.replace("ablegen bei ", ""), GRUEN
            else:
                ergebnis, farbe = d.aktion_text, (GRUEN if d.klassifiziert else GRAU)
            grund = "; ".join(([d.fehler] if d.fehler else []) + d.gruende + d.hinweise)
            for c, text in enumerate([d.relativ, oi.ART_TEXT[d.art], d.flurstueck_text, d.paechter_text, ergebnis, grund]):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if c == 4:
                    item.setForeground(farbe)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        kopf = self.tbl.horizontalHeader()
        for c, breite in ((0, 250), (2, 210), (3, 190), (4, 250)):
            kopf.resizeSection(c, min(kopf.sectionSize(c), breite))
        kopf.setSectionResizeMode(5, QHeaderView.Stretch)
        self.tbl.resizeRowsToContents()
        self._knoepfe()

    def durchfuehren(self, nachfragen: bool = True) -> Path | None:
        """Nach Rückfrage: Verträge anlegen, Dokumente ablegen, Dateien verschieben, Protokoll schreiben."""
        p = self.plan
        if p is None or p.ausgefuehrt or p.abgebrochen or not p.klassifizierte() or self._laeuft:
            return None
        z = p.zahlen()
        if nachfragen and QMessageBox.question(
                self, "Dokumentenordner verarbeiten",
                f"Soll der Vorgang jetzt wirklich durchgeführt werden?\n\n"
                f"• {z['neue_vertraege']} neue(r) Vertrag/Verträge als Entwurf"
                + (f", dabei {z['neue_paechter']} neue(r) Pächter" if z["neue_paechter"] else "") + "\n"
                f"• {z['zuordnen']} Dokument(e) an Verträgen ablegen\n"
                f"• {z['klassifiziert']} Datei(en) nach „{oi.ZIELORDNER}“ verschieben (je Vertrag ein Unterordner)\n\n"
                f"{z['bleiben']} nicht klassifizierte Datei(en) bleiben, wo sie sind.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return None
        self._starten("durchfuehren", "Dokumente werden abgelegt …")
        try:
            protokoll = self.dienst.ausfuehren(p, anmeldename(), self._melden)
        except Exception as exc:  # noqa: BLE001
            self._beenden()
            QMessageBox.warning(self, "Dokumentenordner", str(exc).strip())
            return None
        self._beenden()
        self._fuellen()
        self.ctx.data_changed.emit()
        if self.ctx.layer_manager:
            self.ctx.layer_manager.refresh_all_layers()
        z = p.zahlen()
        self.ctx.message("Dokumentenordner", f"{z['erledigt']} Dokument(e) abgelegt"
                         + (f", {z['fehler']} mit Fehler" if z["fehler"] else "") + f" – Protokoll: {protokoll}",
                         "warning" if z["fehler"] else "success")
        return protokoll

    @staticmethod
    def oeffnen(pfad) -> None:
        if pfad:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(pfad)))
