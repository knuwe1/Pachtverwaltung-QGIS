# -*- coding: utf-8 -*-
"""
Visueller Pachtvertrag-Picker (Issue #7):
- QgsMapTool ('VertragPickerMapTool'): Ermöglicht das direkte Anklicken einer Fläche
  im QGIS-Kartenfenster (unabhängig vom aktiven Layer) und transformiert die Klick-Koordinate
  nach EPSG:25832.
- Auswahldialog ('MultiVertragSelectionDialog'): Falls auf dem angeklickten Flurstück
  mehrere Pachtverträge liegen (z.B. Kleingartenanlage 2048/1, 2167/2 oder Teilflächen 1520),
  kann der Sachbearbeiter entweder gezielt einen Vertrag auswählen oder alle Verträge
  dieses Flurstücks in der rechten Vertragstabelle filtern.
"""

from typing import Any
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QCursor
from qgis.PyQt.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsProject,
)
from qgis.gui import QgsMapTool

from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen


class VertragPickerMapTool(QgsMapTool):
    """
    Interaktives QGIS-Kartenwerkzeug mit Fadenkreuz-Cursor zum Auswählen eines
    Pachtvertrags per Klick auf ein Flurstück oder eine Pachtfläche in der Karte.
    """

    pointPicked = pyqtSignal(float, float)
    deactivatedSignal = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.setCursor(QCursor(Qt.CrossCursor))

    def canvasReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pt_map = self.toMapCoordinates(event.pos())
        canvas_crs = self.canvas.mapSettings().destinationCrs()
        target_crs = QgsCoordinateReferenceSystem("EPSG:25832")

        if canvas_crs.isValid() and canvas_crs != target_crs:
            xform = QgsCoordinateTransform(canvas_crs, target_crs, QgsProject.instance())
            pt_25832 = xform.transform(pt_map)
        else:
            pt_25832 = pt_map

        self.pointPicked.emit(float(pt_25832.x()), float(pt_25832.y()))

    def deactivate(self):
        super().deactivate()
        self.deactivatedSignal.emit()


class MultiVertragSelectionDialog(QDialog):
    """
    Kompakter Auswahldialog, wenn auf einem angeklickten ALKIS-Flurstück mehrere
    Pachtverträge / Teilflächen liegen (Issue #7, AC 2).
    """

    def __init__(
        self,
        flurstueck_info: dict[str, Any] | None,
        vertraege: list[dict[str, Any]],
        parent=None,
    ):
        super().__init__(parent)
        self.flurstueck_info = flurstueck_info
        self.vertraege = vertraege
        self.selected_entry: dict[str, Any] | None = None
        self.filter_all_for_flurstueck: bool = False

        fs_nr = flurstueck_info["flurstuecksnummer_kurz"] if flurstueck_info else "Gewählte Fläche"
        self.setWindowTitle(f"Mehrere Pachtverträge auf Flurstück {fs_nr} gefunden")
        self.resize(760, 420)
        self._build_ui()
        hilfe_einbauen(self, "werkzeugleiste")

    def _build_ui(self):
        layout = QVBoxLayout(self)

        if self.flurstueck_info:
            fs = self.flurstueck_info
            amtl_ar = float(fs["amtlicheflaeche"] or 0) / 100.0
            info_text = (
                f"<b>Flurstück {esc(fs['flurstuecksnummer_kurz'])}</b> "
                f"(Gemarkung {esc(fs['gemarkung_name'])}, amtl. Fläche: <b>{amtl_ar:.2f} ar</b> / {float(fs['amtlicheflaeche']):.0f} m², "
                f"Eigentümer: <i>{esc(fs['eigentuemer_alkis'])}</i>)<br>"
                f"Auf diesem Flurstück liegen <b>{len(self.vertraege)} Pachtverträge / Teilflächen</b>. "
                f"Bitte wählen Sie den gewünschten Vertrag aus:"
            )
        else:
            info_text = (
                f"An dieser Stelle liegen <b>{len(self.vertraege)} Pachtverträge / Teilflächen</b>. "
                f"Bitte wählen Sie den gewünschten Vertrag aus:"
            )

        lbl = QLabel(info_text)
        lbl.setWordWrap(True)
        layout.addWidget(lbl)

        self.tbl = QTableWidget(len(self.vertraege), 6)
        self.tbl.setHorizontalHeaderLabels(
            [
                "Vertrag-Nr.",
                "Pächter",
                "Buchungszeichen",
                "Pachtlos / Bezeichnung",
                "Fläche (ar)",
                "Pachtzins (€)",
            ]
        )
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.itemDoubleClicked.connect(self._on_select_clicked)

        for idx, v in enumerate(self.vertraege):
            vals = [
                v["vertragsnummer"],
                v["paechter_name"],
                v.get("buchungszeichen") or "-",
                v["los_bezeichnung"],
                f"{float(v.get('flaeche_ar') or 0):.2f}",
                f"{float(v['vertrag_pacht_eur']):.2f} €" if v.get("vertrag_pacht_eur") is not None else "–",
            ]
            for c_idx, text in enumerate(vals):
                item = QTableWidgetItem(str(text))
                if c_idx == 0:
                    item.setData(Qt.UserRole, v)
                self.tbl.setItem(idx, c_idx, item)

        if self.vertraege:
            self.tbl.selectRow(0)
        layout.addWidget(self.tbl, stretch=1)

        btns = QHBoxLayout()
        if self.flurstueck_info:
            btn_filter_all = QPushButton(
                f"Alle {len(self.vertraege)} Verträge von Flst. {self.flurstueck_info['flurstuecksnummer_kurz']} rechts filtern"
            )
            btn_filter_all.clicked.connect(self._on_filter_all_clicked)
            btns.addWidget(btn_filter_all)

        btns.addStretch(1)
        btn_select = QPushButton("Markierten Vertrag rechts auswählen")
        btn_select.setStyleSheet("background-color: #1e5631; color: white; font-weight: bold; padding: 6px 12px;")
        btn_select.clicked.connect(self._on_select_clicked)
        btn_cancel = QPushButton("Abbrechen")
        btn_cancel.clicked.connect(self.reject)

        btns.addWidget(btn_select)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)

    def _on_select_clicked(self):
        row = self.tbl.currentRow()
        if row < 0:
            return
        item = self.tbl.item(row, 0)
        if item:
            self.selected_entry = item.data(Qt.UserRole)
            self.accept()

    def _on_filter_all_clicked(self):
        self.filter_all_for_flurstueck = True
        row = self.tbl.currentRow()
        if row >= 0 and self.tbl.item(row, 0):
            self.selected_entry = self.tbl.item(row, 0).data(Qt.UserRole)
        self.accept()
