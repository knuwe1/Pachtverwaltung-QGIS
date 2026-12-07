# -*- coding: utf-8 -*-
"""
Dialog „Räumliche Abfrage“ (Issue #168): Pachtflächen in bzw. nahe Objekten eines wählbaren Layers finden – z. B.
alle Pachtflächen, die ganz oder teilweise in einem Wasserschutzgebiet liegen oder höchstens 500 m davon entfernt
sind. Nicht modal: bleibt offen, während man in der Karte arbeitet (z. B. Gebiete auswählt).

Ergebnis je Pachtlos mit Fläche im Gebiet, Anteil, Abstand und Gebiet(en); Auswahl in der Karte, Doppelklick öffnet
den Vertrag, „Vertragsliste filtern“ zeigt die betroffenen Verträge im Navigator, Export als Excel bzw. CSV.
"""

from pathlib import Path

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)
from qgis.core import QgsMapLayerProxyModel, QgsProject, QgsRectangle
from qgis.gui import QgsFieldComboBox, QgsMapLayerComboBox

from pachtkern import aufgaben
from ..core.richtext import esc
from ..core import raeumliche_abfrage as ra
from .aufgabe_dialog import aufgabe_aus_auswahl_anlegen
from .framework import ColumnDef, ConfigurableTable
from .framework.table_utils import fmt_num
from .hilfe_fenster import hilfe_einbauen


class RaeumlicheAbfrageDialog(QDialog):
    COLUMNS = [
        ColumnDef("nr", "Vertrag-Nr.", core=True),
        ColumnDef("paechter", "Pächter", core=True),
        ColumnDef("los", "Pachtlos", core=True, stretch=True),
        ColumnDef("nutzung", "Nutzungsart", core=True),
        ColumnDef("ha", "Fläche (ha)", core=True, numeric=True),
        ColumnDef("im", "im Gebiet (ha)", core=True, numeric=True),
        ColumnDef("anteil", "Anteil (%)", core=True, numeric=True),
        ColumnDef("abstand", "Abstand (m)", core=True, numeric=True),
        ColumnDef("gebiet", "Gebiet(e)", core=True),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.treffer: list[ra.Treffer] = []
        self._layer = None  # Layer, dessen Auswahl beobachtet wird
        self.setWindowTitle("Räumliche Abfrage – Pachtflächen in oder nahe Gebieten")
        self.resize(1050, 640)
        lay = QVBoxLayout(self)

        grp = QGroupBox("Gebiete")
        form = QFormLayout(grp)
        self.cb_layer = QgsMapLayerComboBox()
        self.cb_layer.setFilters(QgsMapLayerProxyModel.VectorLayer)
        self.cb_layer.setAllowEmptyLayer(True)
        self.cb_layer.setToolTip("Layer des Projekts mit den Gebieten, z. B. Wasserschutzgebiete")
        self._eigene_layer_ausblenden()
        self.cb_layer.layerChanged.connect(self._layer_gewechselt)
        form.addRow("Layer:", self.cb_layer)
        self.chk_auswahl = QCheckBox("nur ausgewählte Objekte")
        self.chk_auswahl.setToolTip("Nur die im Layer ausgewählten Objekte (z. B. ein bestimmtes Schutzgebiet)")
        form.addRow("", self.chk_auswahl)
        self.cb_feld = QgsFieldComboBox()
        self.cb_feld.setAllowEmptyFieldName(True)
        self.cb_feld.setToolTip("Feld mit dem Namen des Gebiets – erscheint in der Ergebnisliste")
        form.addRow("Name aus Feld:", self.cb_feld)

        grp_b = QGroupBox("Bedingung")
        bl = QVBoxLayout(grp_b)
        self.rb_schneidet = QRadioButton("ganz oder teilweise darin")
        self.rb_voll = QRadioButton("vollständig darin")
        self.rb_abstand = QRadioButton("darin oder höchstens")
        self.gruppe = QButtonGroup(self)
        for rb in (self.rb_schneidet, self.rb_voll, self.rb_abstand):
            self.gruppe.addButton(rb)
        self.rb_schneidet.setChecked(True)
        z1 = QHBoxLayout()
        z1.addWidget(self.rb_schneidet)
        self.chk_anteil = QCheckBox("mit mindestens")
        self.sp_anteil = QDoubleSpinBox()
        self.sp_anteil.setRange(0, 100)
        self.sp_anteil.setDecimals(1)
        self.sp_anteil.setValue(10)
        self.sp_anteil.setSuffix(" % der Pachtfläche")
        z1.addSpacing(16)
        z1.addWidget(self.chk_anteil)
        z1.addWidget(self.sp_anteil)
        z1.addStretch(1)
        bl.addLayout(z1)
        bl.addWidget(self.rb_voll)
        z3 = QHBoxLayout()
        z3.addWidget(self.rb_abstand)
        self.sp_abstand = QDoubleSpinBox()
        self.sp_abstand.setRange(0, 100000)
        self.sp_abstand.setDecimals(0)
        self.sp_abstand.setValue(500)
        self.sp_abstand.setSuffix(" m entfernt")
        z3.addWidget(self.sp_abstand)
        z3.addStretch(1)
        bl.addLayout(z3)
        self.chk_aktive_vertraege = QCheckBox("nur Verträge mit Status „aktiv“")
        bl.addWidget(self.chk_aktive_vertraege)
        for w in (self.rb_schneidet, self.rb_voll, self.rb_abstand, self.chk_anteil):
            w.toggled.connect(lambda _c: self._bedingung_zeigen())
        self._bedingung_zeigen()
        zeile = QHBoxLayout()
        zeile.addWidget(grp, 1)
        zeile.addWidget(grp_b, 1)
        self.btn_abfragen = QPushButton("Abfragen")
        self.btn_abfragen.setDefault(True)
        self.btn_abfragen.clicked.connect(lambda _c=False: self.abfragen())
        zeile.addWidget(self.btn_abfragen, 0, Qt.AlignBottom)
        lay.addLayout(zeile)

        self.tbl = ConfigurableTable("raeumliche_abfrage", self.COLUMNS, self)
        self.tbl.set_sortable(True)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl.set_leer_text("Layer wählen, Bedingung festlegen und „Abfragen“ klicken.")
        self.tbl.itemSelectionChanged.connect(self._auswahl_in_karte)
        self.tbl.doubleClicked.connect(lambda _i: self.vertrag_oeffnen())
        self.tbl.setToolTip("Markierte Zeilen werden in der Karte ausgewählt · Doppelklick öffnet den Vertrag")
        lay.addWidget(self.tbl, 1)
        self.lbl_summe = QLabel()
        lay.addWidget(self.lbl_summe)

        unten = QHBoxLayout()
        self.btn_karte = QPushButton("Alle in der Karte auswählen")
        self.btn_karte.clicked.connect(lambda _c=False: self.in_karte_auswaehlen(alle=True))
        self.btn_filter = QPushButton("Vertragsliste filtern")
        self.btn_filter.setToolTip("Nur die betroffenen Verträge im Navigator (Tab Verträge) zeigen")
        self.btn_filter.clicked.connect(lambda _c=False: self.vertragsliste_filtern())
        self.btn_export = QPushButton("Exportieren …")
        self.btn_export.setToolTip("Ergebnis als Excel (.xlsx) oder CSV speichern")
        self.btn_export.clicked.connect(lambda _c=False: self.exportieren())
        self.btn_aufgabe = QPushButton("Als Aufgabe …")
        self.btn_aufgabe.setToolTip("Aufgabe anlegen, deren Liste die betroffenen Verträge bzw. Pachtlose enthält")
        menue = QMenu(self.btn_aufgabe)
        menue.addAction("mit den betroffenen Verträgen …", lambda: self.als_aufgabe(aufgaben.VERTRAG))
        menue.addAction("mit den gefundenen Pachtlosen …", lambda: self.als_aufgabe(aufgaben.PACHTLOS))
        self.btn_aufgabe.setMenu(menue)
        for b in (self.btn_karte, self.btn_filter, self.btn_export, self.btn_aufgabe):
            unten.addWidget(b)
        unten.addStretch(1)
        btn_schliessen = QPushButton("Schließen")
        btn_schliessen.clicked.connect(lambda _c=False: self.close())
        unten.addWidget(btn_schliessen)
        lay.addLayout(unten)
        self._knoepfe()
        self._layer_gewechselt(self.cb_layer.currentLayer())
        hilfe_einbauen(self, "raeumliche-abfrage")

    # ------------------------------------------------------------------
    def _eigene_layer_ausblenden(self):
        lm = self.ctx.layer_manager
        eigene = []
        for name in (getattr(lm, "LAYER_PACHT_FLAECHEN", None), getattr(lm, "LAYER_TEILFLAECHEN", None)):
            lyr = lm.get_layer(name) if lm and name else None
            if lyr is not None:
                eigene.append(lyr)
        self.cb_layer.setExceptedLayerList(eigene)

    def _layer_gewechselt(self, layer):
        if self._layer is not None:
            try:
                self._layer.selectionChanged.disconnect(self._auswahl_gezaehlt)
            except (TypeError, RuntimeError):
                pass
        self._layer = layer
        if layer is not None:
            layer.selectionChanged.connect(self._auswahl_gezaehlt)
        self.cb_feld.setLayer(layer)
        self._auswahl_gezaehlt()
        if layer is not None:
            # Namensfeld vorschlagen: erstes Feld mit „name“, „bez“ bzw. „titel“
            for f in layer.fields():
                if any(s in f.name().lower() for s in ("name", "bez", "titel")):
                    self.cb_feld.setField(f.name())
                    break

    def _auswahl_gezaehlt(self, *_):
        layer = self._layer
        try:
            n = layer.selectedFeatureCount() if layer is not None else 0
        except RuntimeError:
            n = 0
        self.chk_auswahl.setText(f"nur ausgewählte Objekte ({n})")
        self.chk_auswahl.setEnabled(n > 0)
        if not n:
            self.chk_auswahl.setChecked(False)

    def done(self, result):
        self._layer_gewechselt(None)  # Verbindung zur Layerauswahl lösen
        super().done(result)

    def closeEvent(self, event):
        self._layer_gewechselt(None)
        super().closeEvent(event)

    def _bedingung_zeigen(self):
        self.chk_anteil.setEnabled(self.rb_schneidet.isChecked())
        self.sp_anteil.setEnabled(self.rb_schneidet.isChecked() and self.chk_anteil.isChecked())
        self.sp_abstand.setEnabled(self.rb_abstand.isChecked())

    def modus(self) -> str:
        if self.rb_voll.isChecked():
            return ra.VOLLSTAENDIG
        if self.rb_abstand.isChecked():
            return ra.ABSTAND
        return ra.SCHNEIDET

    def beschreibung(self) -> str:
        layer = self.cb_layer.currentLayer()
        name = layer.name() if layer else "?"
        if self.modus() == ra.VOLLSTAENDIG:
            return f"vollständig in „{name}“"
        if self.modus() == ra.ABSTAND:
            return f"in oder bis {self.sp_abstand.value():.0f} m an „{name}“"
        zusatz = f" (mind. {self.sp_anteil.value():g} %)" if self.chk_anteil.isChecked() else ""
        return f"ganz oder teilweise in „{name}“{zusatz}"

    # ------------------------------------------------------------------
    def abfragen(self) -> list[ra.Treffer] | None:
        layer = self.cb_layer.currentLayer()
        if layer is None:
            QMessageBox.information(self, "Räumliche Abfrage", "Bitte zuerst den Layer mit den Gebieten wählen.")
            return None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            gebiete = ra.gebiete_aus_layer(layer, self.chk_auswahl.isChecked() and self.chk_auswahl.isEnabled(),
                                           self.cb_feld.currentField())
            lose = ra.lose_laden(self.ctx.db, self.chk_aktive_vertraege.isChecked())
            self.treffer = ra.auswerten(lose, gebiete, self.modus(), self.sp_abstand.value(),
                                        self.sp_anteil.value() if self.chk_anteil.isChecked() else 0.0)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Räumliche Abfrage", f"Die Abfrage ist fehlgeschlagen:\n{exc}")
            return None
        QApplication.restoreOverrideCursor()
        if not gebiete:
            self.tbl.set_leer_text("Der Layer enthält keine (ausgewählten) Objekte.")
        else:
            self.tbl.set_leer_text(f"Keine Pachtfläche {self.beschreibung()}.")
        self._anzeigen()
        return self.treffer

    def _anzeigen(self):
        t = self.treffer
        self.tbl.set_rows(
            [[x.los["vertragsnummer"], x.los["paechter_name"], x.los["los_bezeichnung"], x.los["nutzungsart"],
              fmt_num(float(x.los["flaeche_m2"]) / 10000, 4), fmt_num(x.im_gebiet_m2 / 10000, 4),
              fmt_num(x.anteil, 1), fmt_num(x.abstand_m, 0), ", ".join(x.gebiete)] for x in t],
            payloads=t,
            sort_keys=[[None, None, None, None, float(x.los["flaeche_m2"]), x.im_gebiet_m2, x.anteil, x.abstand_m, None]
                       for x in t],
        )
        vertraege = {x.los["vertrag_id"] for x in t}
        self.lbl_summe.setText(
            f"<b>{len(t)} Pachtlos/-lose</b> in {len(vertraege)} Vertrag/Verträgen {esc(self.beschreibung())} – "
            f"Fläche {fmt_num(sum(float(x.los['flaeche_m2']) for x in t) / 10000, 4)} ha, davon im Gebiet "
            f"{fmt_num(sum(x.im_gebiet_m2 for x in t) / 10000, 4)} ha" if t else "")
        self._knoepfe()

    def _knoepfe(self):
        for b in (self.btn_karte, self.btn_filter, self.btn_export, self.btn_aufgabe):
            b.setEnabled(bool(self.treffer))

    # ------------------------------------------------------------------
    def _pacht_layer(self):
        lm = self.ctx.layer_manager
        return lm.get_layer(lm.LAYER_PACHT_FLAECHEN) if lm else None

    def in_karte_auswaehlen(self, alle: bool = False, zoomen: bool = True) -> int:
        lyr = self._pacht_layer()
        treffer = self.treffer if alle else [p for p in self.tbl.selected_payloads() if p]
        if lyr is None:
            return 0
        ids = [int(t.los["pacht_flaeche_id"]) for t in treffer]
        idx = lyr.fields().indexOf("id")
        fids = [f.id() for f in lyr.getFeatures(f'"id" IN ({",".join(map(str, ids))})')] if ids and idx >= 0 else []
        lyr.selectByIds(fids)
        canvas = self.ctx.iface.mapCanvas() if self.ctx.iface else None
        if zoomen and fids and canvas is not None:
            box = QgsRectangle(lyr.boundingBoxOfSelected())
            box.grow(max(box.width(), box.height()) * 0.1 + 20)
            try:
                from qgis.core import QgsCoordinateTransform
                trafo = QgsCoordinateTransform(lyr.crs(), canvas.mapSettings().destinationCrs(), QgsProject.instance())
                box = trafo.transformBoundingBox(box)
            except Exception:  # noqa: BLE001
                pass
            canvas.setExtent(box)
            canvas.refresh()
        return len(fids)

    def _auswahl_in_karte(self):
        if self.tbl.selected_payloads():
            self.in_karte_auswaehlen(alle=False, zoomen=False)

    def vertrag_oeffnen(self):
        t = self.tbl.selected_payload()
        if t:
            self.ctx.show_vertrag_requested.emit(int(t.los["vertrag_id"]), int(t.los["pacht_flaeche_id"]))

    def vertragsliste_filtern(self) -> set[int]:
        ids = {int(t.los["vertrag_id"]) for t in self.treffer}
        if ids:
            self.ctx.vertrag_filter_requested.emit(sorted(ids), f"Pachtflächen {self.beschreibung()}")
        return ids

    def als_aufgabe(self, art: str) -> int | None:
        """Aufgabe mit den Verträgen bzw. Pachtlosen der Treffer als Liste (Issue #177)."""
        if art == aufgaben.VERTRAG:
            ids = list(dict.fromkeys(int(t.los["vertrag_id"]) for t in self.treffer))
        else:
            ids = [int(t.los["pacht_flaeche_id"]) for t in self.treffer]
        return aufgabe_aus_auswahl_anlegen(self, self.ctx, art, ids, titel=f"Prüfung: Pachtflächen {self.beschreibung()}")

    def exportieren(self, pfad: str | None = None) -> Path | None:
        if not self.treffer:
            return None
        if pfad is None:
            layer = self.cb_layer.currentLayer()
            vorschlag = f"Pachtflaechen_{(layer.name() if layer else 'Abfrage').replace(' ', '_')}.xlsx"
            pfad, _ = QFileDialog.getSaveFileName(self, "Ergebnis exportieren", vorschlag,
                                                  "Excel-Arbeitsmappe (*.xlsx);;CSV, Semikolon (*.csv)")
            if not pfad:
                return None
        try:
            if pfad.lower().endswith(".csv"):
                ziel = ra.export_csv(self.treffer, pfad)
            else:
                if not pfad.lower().endswith(".xlsx"):
                    pfad += ".xlsx"
                ziel = ra.export_xlsx(self.treffer, pfad)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Export", f"Die Datei konnte nicht geschrieben werden:\n{exc}")
            return None
        self.ctx.message("Räumliche Abfrage", f"{len(self.treffer)} Pachtlos/-lose exportiert: {ziel}", "success")
        return ziel
