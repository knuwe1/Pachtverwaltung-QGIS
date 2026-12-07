# -*- coding: utf-8 -*-
"""
Interaktiver Assistent für ALKIS-Fortführungen & Historisierung:
Zeigt alle aktiven Pachtverträge an, in denen ein zugeordnetes ALKIS-Flurstück
durch eine Katasterfortführung (NBA-Import in public.ax_flurstueck, endet IS NOT NULL)
untergegangen oder geteilt wurde.
Stellt Altbestand und räumlich ermittelten Neubestand gegenüber und erlaubt die
revisionssichere Übernahme inkl. Historien-Log.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QGroupBox,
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
from ..core.layer_manager import PachtLayerManager
from pachtkern.repository import PachtRepository
from .hilfe_fenster import hilfe_einbauen


class FortfuehrungDialog(QDialog):
    """Dialog zur Prüfung, Historisierung und Übernahme von ALKIS-Katasterfortführungen."""

    def __init__(
        self,
        repo: PachtRepository,
        layer_manager: PachtLayerManager,
        parent=None,
    ):
        super().__init__(parent)
        self.repo = repo
        self.layer_manager = layer_manager
        self.setWindowTitle("ALKIS-Fortführungs-Assistent & Historisierung (PostNAS)")
        self.resize(940, 620)
        self._build_ui()
        self.refresh_data()
        hilfe_einbauen(self, "fortfuehrung")

    def _build_ui(self):
        layout = QVBoxLayout(self)

        banner = QLabel(
            "<b>Katasterfortführungen:</b> Hier stehen Verträge, deren Flurstücke im ALKIS geteilt, verschmolzen "
            "oder anders fortgeführt wurden. Die Nachfolge-Flurstücke werden vorgeschlagen; „Übernehmen“ stellt das "
            "Pachtlos um und protokolliert es im Revisions-Log. Ausführlich: <i>Hilfe</i> (F1)."
        )
        banner.setWordWrap(True)
        banner.setStyleSheet(
            "background-color: #fef9e7; border: 1px solid #f39c12; padding: 8px; border-radius: 4px;"
        )
        layout.addWidget(banner)

        # 1. Tabelle offener Fortführungs-Konflikte
        grp_open = QGroupBox("Offene ALKIS-Fortführungen in aktiven Pachtverträgen")
        vbox_open = QVBoxLayout(grp_open)

        self.tbl_konflikte = QTableWidget(0, 8)
        self.tbl_konflikte.setHorizontalHeaderLabels(
            [
                "Vertrag-Nr.",
                "Pächter",
                "Pachtlos / Teilfläche",
                "Untergegangenes Flst. (Alt)",
                "endet (ALKIS)",
                "Alte Schnittfl. (m²)",
                "Räumlich ermittelte Nachfolger (Neu)",
                "Neue Schnittfl. (m²)",
            ]
        )
        self.tbl_konflikte.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_konflikte.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_konflikte.setEditTriggers(QTableWidget.NoEditTriggers)
        vbox_open.addWidget(self.tbl_konflikte)

        action_row = QHBoxLayout()
        self.ed_bemerkung = QLineEdit("Katasterfortführung geprüft und Nachfolge-Flurstücke übernommen")
        self.ed_bemerkung.setPlaceholderText("Bemerkung für das Revisions-Protokoll...")

        btn_zoom = QPushButton("In Karte auf Konflikt zoomen")
        btn_zoom.clicked.connect(self._on_zoom_selected)

        self.btn_resolve_one = QPushButton("Ausgewählte Fortführung übernehmen && historisieren")
        self.btn_resolve_one.setStyleSheet(
            "background-color: #1e5631; color: white; font-weight: bold; padding: 6px 12px;"
        )
        self.btn_resolve_one.clicked.connect(self._on_resolve_selected)

        action_row.addWidget(QLabel("Vermerk:"))
        action_row.addWidget(self.ed_bemerkung, stretch=1)
        action_row.addWidget(btn_zoom)
        action_row.addWidget(self.btn_resolve_one)
        vbox_open.addLayout(action_row)
        layout.addWidget(grp_open)

        # 2. Tabelle: Revisionssicheres Fortführungs-Protokoll (Historie)
        grp_hist = QGroupBox("Bereits übernommene Katasterfortführungen (Revisions-Log)")
        vbox_hist = QVBoxLayout(grp_hist)

        self.tbl_historie = QTableWidget(0, 7)
        self.tbl_historie.setHorizontalHeaderLabels(
            [
                "Zeitpunkt",
                "Vertrag-Nr.",
                "Pachtlos",
                "Altbestand (historisiert)",
                "Neubestand (aktiv)",
                "Flächendiff. (m²)",
                "Bearbeiter / Bemerkung",
            ]
        )
        self.tbl_historie.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_historie.setEditTriggers(QTableWidget.NoEditTriggers)
        vbox_hist.addWidget(self.tbl_historie)
        layout.addWidget(grp_hist)

        bottom_row = QHBoxLayout()
        btn_refresh = QPushButton("Aktualisieren")
        btn_refresh.clicked.connect(self.refresh_data)
        btn_close = QPushButton("Schließen")
        btn_close.clicked.connect(self.accept)
        bottom_row.addStretch()
        bottom_row.addWidget(btn_refresh)
        bottom_row.addWidget(btn_close)
        layout.addLayout(bottom_row)

    def refresh_data(self):
        konflikte = self.repo.list_fortfuehrung_konflikte()
        self.tbl_konflikte.setRowCount(len(konflikte))
        for row_idx, k in enumerate(konflikte):
            vals = [
                k["vertragsnummer"],
                k["paechter_name"],
                k["los_bezeichnung"],
                f"Flur {k['flurnummer']} Flst. {k['alt_flurstueck_nr']} ({k['alt_gml_id']})",
                str(k["alkis_untergegangen_am"] or "")[:10],
                f"{float(k['alt_pacht_schnitt_m2']):.1f}",
                k["vorgeschlagene_nachfolger"],
                f"{float(k['neu_pacht_schnitt_summe_m2']):.1f}",
            ]
            for col_idx, text in enumerate(vals):
                item = QTableWidgetItem(str(text))
                if col_idx == 0:
                    item.setData(Qt.UserRole, k)
                self.tbl_konflikte.setItem(row_idx, col_idx, item)

        self.btn_resolve_one.setEnabled(len(konflikte) > 0)

        historie = self.repo.list_fortfuehrung_historie()
        self.tbl_historie.setRowCount(len(historie))
        for row_idx, h in enumerate(historie):
            vals = [
                h["ausgefuehrt_am_fmt"],
                h["vertragsnummer"],
                h["los_bezeichnung"],
                h["alt_flurstuecke_text"],
                h["neu_flurstuecke_text"],
                f"{float(h['differenz_flaeche_m2']):+.2f}",
                f"{h['bearbeiter']} – {h['bemerkung'] or ''}",
            ]
            for col_idx, text in enumerate(vals):
                self.tbl_historie.setItem(row_idx, col_idx, QTableWidgetItem(str(text)))

    def _get_selected_konflikt(self):
        row = self.tbl_konflikte.currentRow()
        if row < 0 and self.tbl_konflikte.rowCount() > 0:
            row = 0
        if row < 0:
            return None
        item = self.tbl_konflikte.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def _on_zoom_selected(self):
        k = self._get_selected_konflikt()
        if not k:
            return
        self.layer_manager.zoom_to_pacht_flaeche(k["pacht_flaeche_id"])

    def _on_resolve_selected(self):
        k = self._get_selected_konflikt()
        if not k:
            QMessageBox.information(self, "Auswahl", "Bitte wählen Sie zuerst eine Zeile in der oberen Tabelle aus.")
            return

        try:
            res = self.repo.resolve_alkis_fortfuehrung(
                pacht_flaeche_id=k["pacht_flaeche_id"],
                bearbeiter="",  # Anmeldename (wie in den Vorgängen)
                bemerkung=self.ed_bemerkung.text().strip() or "Katasterfortführung übernommen",
            )
            self.layer_manager.refresh_all_layers()
            self.refresh_data()
            QMessageBox.information(
                self,
                "Katasterfortführung erfolgreich übernommen",
                f"Die ALKIS-Fortführung für '{k['los_bezeichnung']}' (Vertrag {k['vertragsnummer']}) wurde abgeschlossen:\n\n"
                f"• Historisierte Alt-Flurstücke: {res.get('alt_flurstuecke')}\n"
                f"• Neue aktive Flurstücke: {res.get('neu_flurstuecke')}\n"
                f"• Rechnerische Flächendifferenz: {float(res.get('flaechen_diff_m2', 0)):+.2f} m²",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Fehler bei Fortführungs-Übernahme", str(exc))

