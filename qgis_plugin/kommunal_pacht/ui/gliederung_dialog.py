# -*- coding: utf-8 -*-
"""
Dialog „Gliederung des Flurstücks“ (Issue #90, Teil 3): alle Teilflächen eines geteilten Flurstücks mit
Bezeichnung, Fläche, Anteil und Zuordnung; Teilflächen umbenennen, unverpachtete einem Vertrag zuordnen und
benachbarte zusammenlegen. Markierte Teilflächen werden in der Karte hervorgehoben.
"""

import getpass

from qgis.PyQt.QtCore import QItemSelectionModel, Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)
from qgis.core import QgsGeometry, QgsWkbTypes
from qgis.gui import QgsRubberBand

from pachtkern import gliederung as gl
from ..core.richtext import esc
from .framework import ColumnDef, ConfigurableTable
from .framework.table_utils import fmt_num
from .hilfe_fenster import hilfe_einbauen

#: Rückgabe von exec_(): „Flurstück aufteilen …“ gewählt – der Aufrufer öffnet den Assistenten (Issue #135)
AUFTEILEN = 2


class UmbenennenDialog(QDialog):
    def __init__(self, teilflaeche: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Teilfläche umbenennen – {teilflaeche['bezeichnung']}")
        form = QFormLayout(self)
        self.ed_bezeichnung = QLineEdit(teilflaeche["bezeichnung"])
        self.ed_bezeichnung.setMaxLength(100)
        self.ed_bemerkung = QPlainTextEdit(teilflaeche.get("bemerkung") or "")
        self.ed_bemerkung.setFixedHeight(70)
        form.addRow("Bezeichnung:*", self.ed_bezeichnung)
        form.addRow("Bemerkung:", self.ed_bemerkung)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)
        hilfe_einbauen(self, "gliederung")


class ZuordnenDialog(QDialog):
    """Vertrag, Los-Bezeichnung und Nutzungsart für eine unverpachtete Teilfläche."""

    def __init__(self, repo, teilflaeche: dict, vertrag_vorgabe: int | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Teilfläche verpachten – {teilflaeche['bezeichnung']}")
        self.resize(520, 160)
        form = QFormLayout(self)
        self.cb_vertrag = QComboBox()
        for v in repo.list_vertraege():
            self.cb_vertrag.addItem(v["auswahl_text"], v["id"])
        if vertrag_vorgabe is not None:
            self.cb_vertrag.setCurrentIndex(max(0, self.cb_vertrag.findData(vertrag_vorgabe)))
        self.ed_los = QLineEdit(f"Los {teilflaeche['bezeichnung']} (Flst. {teilflaeche.get('flurstueck_nr') or ''})")
        self.cb_nutzung = QComboBox()
        for n in repo.list_nutzungsarten():
            self.cb_nutzung.addItem(f"{n['bezeichnung']} ({n['code']})", n)
        form.addRow("Vertrag:*", self.cb_vertrag)
        form.addRow("Los-Bezeichnung:*", self.ed_los)
        form.addRow("Nutzungsart:*", self.cb_nutzung)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)
        hilfe_einbauen(self, "gliederung")

    def vorlage(self) -> dict:
        n = self.cb_nutzung.currentData() or {}
        return {"nutzungsart_code": n.get("code") or "ACKER", "preis_pro_einheit_eur": n.get("standard_preis_ha") or 0}


class GliederungDialog(QDialog):
    COLUMNS = [
        ColumnDef("bez", "Bezeichnung", core=True),
        ColumnDef("ha", "Fläche (ha)", core=True, numeric=True),
        ColumnDef("anteil", "Anteil (%)", core=True, numeric=True),
        ColumnDef("zuordnung", "Zuordnung", core=True, stretch=True),
        ColumnDef("bemerkung", "Bemerkung", core=True),
    ]

    def __init__(self, ctx, gml_id: str, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.gml_id = gml_id
        self.dienst: gl.GliederungService = ctx.gliederung
        self.geaendert = False
        self._markierung: QgsRubberBand | None = None
        self.resize(820, 480)

        lay = QVBoxLayout(self)
        self.lbl_kopf = QLabel()
        self.lbl_kopf.setWordWrap(True)
        lay.addWidget(self.lbl_kopf)

        self.tbl = ConfigurableTable("gliederung", self.COLUMNS, self)
        self.tbl.setSelectionMode(self.tbl.ExtendedSelection)
        self.tbl.setToolTip("Strg+Klick: mehrere Teilflächen markieren (z. B. zum Zusammenlegen) · "
                            "Doppelklick: umbenennen")
        self.tbl.itemSelectionChanged.connect(self._auswahl_geaendert)
        self.tbl.doubleClicked.connect(lambda _i: self.umbenennen())
        lay.addWidget(self.tbl, 1)

        self.lbl_pruefung = QLabel()
        self.lbl_pruefung.setWordWrap(True)
        lay.addWidget(self.lbl_pruefung)

        zeile = QHBoxLayout()
        self.btn_umbenennen = QPushButton("Umbenennen …")
        self.btn_umbenennen.clicked.connect(self.umbenennen)
        self.btn_zuordnen = QPushButton("Vertrag zuordnen …")
        self.btn_zuordnen.setToolTip("Unverpachtete Teilfläche als neues Pachtlos einem Vertrag zuordnen")
        self.btn_zuordnen.clicked.connect(self.zuordnen)
        self.btn_zusammen = QPushButton("Zusammenlegen …")
        self.btn_zusammen.setToolTip("Markierte benachbarte Teilflächen zu einer zusammenlegen "
                                     "(höchstens eine davon verpachtet – deren Los wird größer)")
        self.btn_zusammen.clicked.connect(self.zusammenlegen)
        self.btn_zoom = QPushButton("Zoom")
        self.btn_zoom.clicked.connect(self.zoomen)
        self.btn_aufteilen = QPushButton("Flurstück aufteilen …")
        self.btn_aufteilen.setToolTip("Neue Schnittlinien oder die Zuordnung der Teilflächen ändern – jedes Teil "
                                      "gehört genau einem Los")
        self.btn_aufteilen.clicked.connect(lambda: self.done(AUFTEILEN))
        self.btn_aufloesen = QPushButton("Auflösen …")
        self.btn_aufloesen.setToolTip("Alle Teilflächen entfernen – nur wenn keine verpachtet ist (z. B. übrig "
                                      "gebliebene Teilflächen nach dem Löschen eines Pachtloses)")
        self.btn_aufloesen.clicked.connect(lambda _c=False: self.reparieren(gl.AUFLOESEN))
        self.btn_neu = QPushButton("Neu aufbauen …")
        self.btn_neu.setToolTip("Teilflächen verwerfen und aus den Pachtlosen neu bilden (bei Lücken, Überlappungen "
                                "oder Abweichungen)")
        self.btn_neu.clicked.connect(lambda _c=False: self.reparieren(gl.NEU_AUFBAUEN))
        for b in (self.btn_umbenennen, self.btn_zuordnen, self.btn_zusammen, self.btn_aufteilen, self.btn_zoom,
                  self.btn_aufloesen, self.btn_neu):
            zeile.addWidget(b)
        zeile.addStretch(1)
        btn_schliessen = QPushButton("Schließen")
        btn_schliessen.clicked.connect(self.accept)
        zeile.addWidget(btn_schliessen)
        lay.addLayout(zeile)

        self.laden()
        hilfe_einbauen(self, "gliederung")

    # ------------------------------------------------------------------
    def laden(self):
        markiert = {t["id"] for t in self.ausgewaehlt()}
        self.teile = self.dienst.teilflaechen(self.gml_id)
        flst = self.dienst.ausgangsflaechen(self.gml_id)[0] if not self.teile else self.teile[0]
        nr = flst.get("flurstueck_nr") or ""
        self.setWindowTitle(f"Gliederung des Flurstücks {nr}")
        if self.teile:
            frei = [t for t in self.teile if t["status"] == gl.UNVERPACHTET]
            self.lbl_kopf.setText(
                f"<b>Flurstück {esc(nr)}</b>: {len(self.teile)} Teilflächen, davon {len(frei)} unverpachtet "
                f"({fmt_num(sum(float(t['flaeche_m2']) for t in frei) / 10000, 4)} ha).")
        else:
            self.lbl_kopf.setText(f"<b>Flurstück {esc(nr)}</b> ist ungeteilt – „Flurstück aufteilen …“ zerlegt es in "
                                  "Teile und ordnet jedes Teil einem Pachtlos zu.")
        self.tbl.set_rows(
            [[t["bezeichnung"], fmt_num(float(t["flaeche_m2"]) / 10000, 4), fmt_num(t["anteil_prozent"], 1),
              (f"{t['los_bezeichnung']} – Vertrag {t['vertragsnummer']} ({t['paechter_name']})"
               if t["status"] == gl.VERPACHTET else "unverpachtet"),
              t["bemerkung"] or ""] for t in self.teile],
            payloads=self.teile,
        )
        for r, t in enumerate(self.teile):
            if t["status"] == gl.UNVERPACHTET:
                for c in range(self.tbl.columnCount()):
                    item = self.tbl.item(r, c)
                    if item:
                        item.setForeground(QColor(110, 80, 40))
        self.markieren(markiert)
        if self.teile:
            p = self.dienst.pruefen(self.gml_id)
            ok = p["luecke_m2"] < 0.5 and p["ueberlappung_m2"] < 0.5
            self.lbl_pruefung.setText(
                f"Summe {fmt_num(p['summe_m2'], 1)} m² von {fmt_num(p['flurstueck_m2'], 1)} m² – "
                + ("lückenlos und überlappungsfrei" if ok else
                   f"<span style='color:#b03a2e;'>Lücke {fmt_num(p['luecke_m2'], 1)} m², "
                   f"Überlappung {fmt_num(p['ueberlappung_m2'], 1)} m²</span>"))
        else:
            self.lbl_pruefung.setText("")
        try:
            self.befund = next(iter(self.dienst.befunde(self.gml_id)), None)
        except Exception:  # noqa: BLE001 – Prüfung darf die Anzeige nicht verhindern
            self.befund = None
        if self.befund and self.befund.get("aktion"):
            self.lbl_pruefung.setText(
                (self.lbl_pruefung.text() + "<br>" if self.lbl_pruefung.text() else "")
                + f"<span style='color:#b03a2e;'>Prüfung: {esc(self.befund['text'])} – Empfehlung: "
                  f"<b>{gl.AKTION_TEXT[self.befund['aktion']]}</b>.</span>")
        verpachtet = any(t["status"] == gl.VERPACHTET for t in self.teile)
        self.btn_aufloesen.setEnabled(bool(self.teile) and not verpachtet)
        self.btn_neu.setEnabled(bool(self.teile) or bool(self.befund))
        self._auswahl_geaendert()

    def ausgewaehlt(self) -> list[dict]:
        if self.tbl.selectionModel() is None:
            return []
        return [p for p in self.tbl.selected_payloads() if p]

    def markieren(self, ids):
        """Teilflächen mit diesen IDs markieren (auch mehrere)."""
        self.tbl.clearSelection()
        for r in range(self.tbl.rowCount()):
            t = self.tbl.item(r, 0).data(Qt.UserRole) if self.tbl.item(r, 0) else None
            if t and t["id"] in set(ids):
                self.tbl.selectionModel().select(self.tbl.model().index(r, 0),
                                                 QItemSelectionModel.Select | QItemSelectionModel.Rows)

    def _auswahl_geaendert(self):
        sel = self.ausgewaehlt()
        self.btn_umbenennen.setEnabled(len(sel) == 1)
        self.btn_zuordnen.setEnabled(len(sel) == 1 and sel[0]["status"] == gl.UNVERPACHTET)
        self.btn_zusammen.setEnabled(len(sel) >= 2)
        self.btn_zoom.setEnabled(bool(sel))
        self._markierung_zeigen(sel)

    def _markierung_zeigen(self, sel: list[dict]):
        self._markierung_entfernen()
        canvas = self.ctx.iface.mapCanvas() if self.ctx.iface else None
        if not sel or canvas is None:
            return
        self._markierung = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        for t in sel:
            self._markierung.addGeometry(QgsGeometry.fromWkt(t["wkt"]), None)
        self._markierung.setFillColor(QColor(0, 120, 255, 90))
        self._markierung.setStrokeColor(QColor(0, 90, 200))
        self._markierung.setWidth(2)

    def _markierung_entfernen(self):
        if self._markierung is not None:
            canvas = self.ctx.iface.mapCanvas() if self.ctx.iface else None
            self._markierung.reset(QgsWkbTypes.PolygonGeometry)
            if canvas:
                canvas.scene().removeItem(self._markierung)
            self._markierung = None

    def done(self, result):
        self._markierung_entfernen()
        super().done(result)

    def _nach_aenderung(self):
        self.geaendert = True
        if self.ctx.layer_manager:
            self.ctx.layer_manager.refresh_all_layers()
        self.laden()

    # ------------------------------------------------------------------
    def umbenennen(self):
        sel = self.ausgewaehlt()
        if len(sel) != 1:
            return
        dlg = UmbenennenDialog(sel[0], self)
        if dlg.exec_() != QDialog.Accepted:
            return
        try:
            self.dienst.umbenennen(sel[0]["id"], dlg.ed_bezeichnung.text(), dlg.ed_bemerkung.toPlainText())
        except ValueError as exc:
            QMessageBox.warning(self, "Umbenennen", str(exc))
            return
        self._nach_aenderung()

    def zuordnen(self):
        sel = self.ausgewaehlt()
        if len(sel) != 1 or sel[0]["status"] != gl.UNVERPACHTET:
            return
        vorgabe = (self.ctx.current_vertrag or {}).get("id")
        dlg = ZuordnenDialog(self.ctx.repo, sel[0], vorgabe, self)
        if dlg.exec_() != QDialog.Accepted:
            return
        try:
            self.dienst.zuordnen(sel[0]["id"], dlg.cb_vertrag.currentData(), dlg.ed_los.text(), dlg.vorlage())
        except ValueError as exc:
            QMessageBox.warning(self, "Vertrag zuordnen", str(exc))
            return
        self._nach_aenderung()

    def zusammenlegen(self):
        sel = self.ausgewaehlt()
        ids = [t["id"] for t in sel]
        try:
            v = self.dienst.zusammenlegen_vorschau(ids)
        except ValueError as exc:
            QMessageBox.warning(self, "Zusammenlegen", str(exc))
            return
        namen = ", ".join(esc(t["bezeichnung"]) for t in sel)
        text = f"{namen} zu „{esc(v['bleibt']['bezeichnung'])}“ ({fmt_num(v['flaeche_m2'] / 10000, 4)} ha) zusammenlegen?"
        if v["los"]:
            text += (f"<br><br>Das Pachtlos <b>{esc(v['los']['los_bezeichnung'])}</b> (Vertrag {esc(v['los']['vertragsnummer'])}) "
                     f"wird größer: {fmt_num(v['los']['vorher_m2'] / 10000, 4)} ha → "
                     f"<b>{fmt_num(v['los']['nachher_m2'] / 10000, 4)} ha</b>. Die Änderung wird im Revisions-Log "
                     "protokolliert; die Jahrespacht bitte bei Bedarf im Vertrag anpassen.")
        if QMessageBox.question(self, "Zusammenlegen", text) != QMessageBox.Yes:
            return
        try:
            bleibt = self.dienst.zusammenlegen(ids, bearbeiter=getpass.getuser(),
                                               grund=f"Teilflächen zusammengelegt: {namen}")
        except ValueError as exc:
            QMessageBox.warning(self, "Zusammenlegen", str(exc))
            return
        self._nach_aenderung()
        self.markieren([bleibt])

    def reparieren(self, aktion: str, nachfragen: bool = True) -> bool:
        """Gliederung auflösen bzw. aus den Pachtlosen neu aufbauen (mit Rückfrage)."""
        texte = {
            gl.AUFLOESEN: "Alle Teilflächen dieses Flurstücks entfernen? Keine davon ist verpachtet; das Flurstück "
                          "ist danach ungeteilt. Bezeichnungen und Bemerkungen der Teilflächen gehen verloren.",
            gl.NEU_AUFBAUEN: "Die Teilflächen verwerfen und aus den Pachtlosen neu bilden? Verpachtete Teilflächen "
                             "entstehen wieder aus ihrem Los, der unverpachtete Rest wird eine Teilfläche; "
                             "Bezeichnungen und Bemerkungen unverpachteter Teilflächen gehen verloren.",
        }
        if nachfragen and QMessageBox.question(self, gl.AKTION_TEXT[aktion].capitalize(), texte[aktion]) \
                != QMessageBox.Yes:
            return False
        try:
            self.dienst.reparieren(self.gml_id, aktion)
        except ValueError as exc:
            QMessageBox.warning(self, gl.AKTION_TEXT[aktion].capitalize(), str(exc))
            return False
        self._nach_aenderung()
        return True

    def zoomen(self):
        sel = self.ausgewaehlt()
        canvas = self.ctx.iface.mapCanvas() if self.ctx.iface else None
        if not sel or canvas is None:
            return
        geom = QgsGeometry.unaryUnion([QgsGeometry.fromWkt(t["wkt"]) for t in sel])
        canvas.setExtent(geom.boundingBox().buffered(max(geom.boundingBox().width(), 20) * 0.2))
        canvas.refresh()

