# -*- coding: utf-8 -*-
"""
Wartung „Gliederung prüfen und reparieren“: findet Gliederungen geteilter Flurstücke, die nicht (mehr) stimmen –
übrig gebliebene Teilflächen ohne Pachtlos, untergegangene Flurstücke, Lücken und Überlappungen, Abweichungen vom
Pachtlos, fehlende Gliederungen – und repariert die markierten. Der Bericht lässt sich kopieren (z. B. an die
Betreuung schicken).
"""

from datetime import datetime

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import gliederung as gl
from ..core.hilfe import plugin_version
from .hilfe_fenster import hilfe_einbauen


class GliederungReparaturDialog(QDialog):
    SPALTEN = ["Reparieren", "Gemarkung", "Flur", "Flurstück", "Teilflächen", "Befund", "Empfehlung"]

    def __init__(self, ctx, gliederung_oeffnen=None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: gl.GliederungService = ctx.gliederung
        self.gliederung_oeffnen = gliederung_oeffnen  # Funktion(gml): Dialog „Gliederung des Flurstücks“
        self.befunde: list[dict] = []
        self.protokoll: list[str] = []
        self.setWindowTitle("Gliederung prüfen und reparieren")
        self.resize(940, 520)
        lay = QVBoxLayout(self)
        hinweis = QLabel(
            "Geprüft werden alle geteilten Flurstücke. <b>Gliederung auflösen</b> entfernt übrig gebliebene "
            "Teilflächen, wenn keine davon verpachtet ist; <b>neu abgleichen</b> passt die Teilflächen an die "
            "Pachtlose an; <b>neu aufbauen</b> bildet sie aus den Pachtlosen neu (Bezeichnungen unverpachteter "
            "Teilflächen gehen verloren). Pachtlose und Verträge bleiben unverändert.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        self.lbl = QLabel()
        lay.addWidget(self.lbl)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.tbl.doubleClicked.connect(lambda _i: self.zoomen())
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        lay.addWidget(self.tbl, 1)

        zeile = QHBoxLayout()
        self.btn_pruefen = QPushButton("Erneut prüfen")
        self.btn_pruefen.clicked.connect(lambda _c=False: self.pruefen())
        self.btn_reparieren = QPushButton("Markierte reparieren")
        self.btn_reparieren.setToolTip("Für jede Zeile mit Haken die empfohlene Reparatur ausführen")
        self.btn_reparieren.clicked.connect(lambda _c=False: self.reparieren())
        self.btn_zoom = QPushButton("Zoom")
        self.btn_zoom.clicked.connect(lambda _c=False: self.zoomen())
        self.btn_gliederung = QPushButton("Gliederung öffnen …")
        self.btn_gliederung.setToolTip("Teilflächen des Flurstücks ansehen und einzeln bearbeiten")
        self.btn_gliederung.clicked.connect(lambda _c=False: self.gliederung())
        self.btn_bericht = QPushButton("Bericht kopieren")
        self.btn_bericht.setToolTip("Befunde und ausgeführte Reparaturen als Text in die Zwischenablage")
        self.btn_bericht.clicked.connect(lambda _c=False: self.bericht_kopieren())
        for b in (self.btn_pruefen, self.btn_reparieren, self.btn_zoom, self.btn_gliederung, self.btn_bericht):
            b.setAutoDefault(False)
            zeile.addWidget(b)
        zeile.addStretch(1)
        lay.addLayout(zeile)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.button(QDialogButtonBox.Close).setText("Schließen")
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        hilfe_einbauen(self, "gliederung-reparatur")
        self.pruefen()

    # ------------------------------------------------------------------
    def pruefen(self) -> list[dict]:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.befunde = self.dienst.befunde()
        finally:
            QApplication.restoreOverrideCursor()
        self.tbl.setRowCount(len(self.befunde))
        for r, b in enumerate(self.befunde):
            haken = QTableWidgetItem()
            if b.get("aktion"):
                haken.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                haken.setCheckState(Qt.Checked)
            else:
                haken.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            haken.setData(Qt.UserRole, b)
            self.tbl.setItem(r, 0, haken)
            werte = [b.get("gemarkung") or "", "" if b.get("flurnummer") is None else str(b["flurnummer"]),
                     b.get("flurstueck_nr") or b["gml"], str(b.get("anzahl") or 0), b["text"],
                     gl.AKTION_TEXT.get(b.get("aktion"), "– (keine Reparatur)")]
            for c, w in enumerate(werte, start=1):
                item = QTableWidgetItem(w)
                item.setToolTip(w)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.lbl.setText(f"<b>{len(self.befunde)} Befund(e)</b>" if self.befunde
                         else "<b>Alle Gliederungen sind in Ordnung.</b>")
        self._knoepfe()
        return self.befunde

    def _markiert(self) -> dict | None:
        r = self.tbl.currentRow()
        item = self.tbl.item(r, 0) if r >= 0 else None
        return item.data(Qt.UserRole) if item else None

    def angehakt(self) -> list[dict]:
        return [self.tbl.item(r, 0).data(Qt.UserRole) for r in range(self.tbl.rowCount())
                if self.tbl.item(r, 0).checkState() == Qt.Checked and self.tbl.item(r, 0).data(Qt.UserRole)
                .get("aktion")]

    def _knoepfe(self):
        b = self._markiert()
        self.btn_reparieren.setEnabled(any(x.get("aktion") for x in self.befunde))
        self.btn_zoom.setEnabled(b is not None and bool(b.get("aktuell")))
        self.btn_gliederung.setEnabled(b is not None and bool(b.get("aktuell")) and self.gliederung_oeffnen is not None)

    def reparieren(self, nachfragen: bool = True) -> int:
        liste = self.angehakt()
        if not liste:
            QMessageBox.information(self, "Reparieren", "Bitte mindestens eine Zeile mit Haken versehen.")
            return 0
        if nachfragen and QMessageBox.question(
                self, "Reparieren", f"{len(liste)} Gliederung(en) reparieren? Pachtlose und Verträge bleiben "
                "unverändert.") != QMessageBox.Yes:
            return 0
        ok, fehler = 0, []
        for b in liste:
            nr = f"{b.get('gemarkung') or ''} Flur {b.get('flurnummer') or '–'} Flst. {b.get('flurstueck_nr')}"
            try:
                n = self.dienst.reparieren(b["gml"], b["aktion"])
                ok += 1
                self.protokoll.append(f"{nr}: {gl.AKTION_TEXT[b['aktion']]} – danach {n} Teilfläche(n)")
            except Exception as exc:  # noqa: BLE001 – übrige Flurstücke trotzdem reparieren
                fehler.append(f"{nr}: {exc}")
                self.protokoll.append(f"{nr}: FEHLER {exc}")
        if self.ctx.layer_manager:
            self.ctx.layer_manager.refresh_all_layers()
        self.ctx.data_changed.emit()
        self.pruefen()
        if fehler:
            QMessageBox.warning(self, "Reparieren", f"{ok} repariert, {len(fehler)} mit Fehler:\n" + "\n".join(fehler))
        else:
            self.ctx.message("Gliederung", f"{ok} Gliederung(en) repariert.", "success")
        return ok

    def zoomen(self):
        b = self._markiert()
        canvas = self.ctx.iface.mapCanvas() if self.ctx.iface else None
        if not b or canvas is None or not b.get("aktuell"):
            return
        with self.ctx.db.get_cursor() as cur:
            cur.execute("SELECT ST_XMin(g) AS x0, ST_YMin(g) AS y0, ST_XMax(g) AS x1, ST_YMax(g) AS y1 FROM "
                        "(SELECT ST_Envelope(wkb_geometry) AS g FROM public.ax_flurstueck WHERE gml_id = %s "
                        "AND endet IS NULL LIMIT 1) x;", (b["gml"],))
            r = cur.fetchone()
        if not r:
            return
        from qgis.core import QgsRectangle

        box = QgsRectangle(r["x0"], r["y0"], r["x1"], r["y1"])
        box.grow(max(box.width(), box.height(), 20) * 0.2)
        canvas.setExtent(box)
        canvas.refresh()

    def gliederung(self):
        b = self._markiert()
        if b and self.gliederung_oeffnen:
            self.gliederung_oeffnen(b["gml"])
            self.pruefen()

    def bericht(self) -> str:
        zeilen = [f"Gliederung prüfen und reparieren – Kommunale Pachtverwaltung {plugin_version()}",
                  f"{datetime.now():%d.%m.%Y %H:%M}, Datenbank {getattr(self.ctx.db.config, 'database', '?')}", ""]
        zeilen.append(f"Befunde ({len(self.befunde)}):" if self.befunde else "Befunde: keine")
        for b in self.befunde:
            zeilen.append(f"- {b.get('gemarkung') or ''} Flur {b.get('flurnummer') or '–'} Flst. "
                          f"{b.get('flurstueck_nr')} [{b['gml']}]: {b['text']}; {b.get('anzahl') or 0} Teilflächen, "
                          f"{b.get('verpachtet') or 0} verpachtet; Empfehlung: "
                          f"{gl.AKTION_TEXT.get(b.get('aktion'), 'keine')}")
        if self.protokoll:
            zeilen += ["", "Ausgeführt:"] + [f"- {p}" for p in self.protokoll]
        return "\n".join(zeilen)

    def bericht_kopieren(self) -> str:
        text = self.bericht()
        QApplication.clipboard().setText(text)
        return text
