# -*- coding: utf-8 -*-
"""
Grafischer Dialog für GIS-Bestandssicherung & Systemtransfer als OGC GeoPackage (.gpkg)
(Issue #6: Pachtvertragdaten exportieren und importieren):
- Tab 1 (Export / Datensicherung): Speichert alle Pächter, Pachtverträge, räumlichen
  Pachtflächen/Teilflächen (EPSG:25832), Flurstücks-Referenzen, Fortführungshistorie
  und Filter-Vorlagen in einer einzigen .gpkg-Datei auf dem PC oder Netzlaufwerk.
- Tab 2 (Import / Wiederherstellung): Liest eine .gpkg-Datei ein, zeigt vorab eine
  detaillierte Inhalts- und Vertrags-Vorschau und erlaubt wahlweise eine 1:1
  Wiederherstellung (Systemtransfer) oder ein Zusammenführen (Merge/Upsert).
"""

from datetime import date
from pathlib import Path
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from ..core.richtext import esc
from ..core.db import DatabaseManager
from pachtkern.geopackage_transfer import PachtGeoPackageTransfer
from ..core.layer_manager import PachtLayerManager
from pachtkern.repository import PachtRepository
from .hilfe_fenster import hilfe_einbauen


class GeoPackageTransferDialog(QDialog):
    """Dialog zum Exportieren und Importieren des Pachtbestands als OGC GeoPackage (.gpkg)."""

    def __init__(
        self,
        db: DatabaseManager,
        repo: PachtRepository,
        layer_manager: PachtLayerManager,
        parent=None,
    ):
        super().__init__(parent)
        self.db = db
        self.repo = repo
        self.layer_manager = layer_manager
        self.transfer = PachtGeoPackageTransfer(self.db)
        self.inspected_info: dict | None = None

        self.setWindowTitle("GIS-Bestandssicherung & Systemtransfer (OGC GeoPackage .gpkg)")
        self.resize(920, 620)
        self._build_ui()
        self._refresh_current_db_stats()
        hilfe_einbauen(self, "geopackage")

    def _build_ui(self):
        layout = QVBoxLayout(self)

        header = QLabel(
            "<b>Sichern und übertragen:</b> Den gesamten Bestand – Pächter, Verträge, Pachtflächen, Dokumente – "
            "als GeoPackage-Datei (<code>.gpkg</code>) sichern oder eine Sicherung wieder einlesen, etwa auf einem "
            "anderen Rechner. Ausführlich: <i>Hilfe</i> (F1)."
        )
        header.setWordWrap(True)
        layout.addWidget(header)

        self.tabs = QTabWidget()
        self.tab_export = QWidget()
        self.tab_import = QWidget()
        self.tabs.addTab(self.tab_export, "1. Bestand exportieren (.gpkg speichern)")
        self.tabs.addTab(self.tab_import, "2. Bestand importieren (.gpkg einlesen)")
        layout.addWidget(self.tabs, stretch=1)

        self._build_export_tab()
        self._build_import_tab()

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        btn_close = QPushButton("Schließen")
        btn_close.clicked.connect(self.reject)
        bottom.addWidget(btn_close)
        layout.addLayout(bottom)

    # -------------------------------------------------------------------------
    # TAB 1: EXPORT (.gpkg)
    # -------------------------------------------------------------------------
    def _build_export_tab(self):
        vbox = QVBoxLayout(self.tab_export)

        grp_status = QGroupBox("Aktueller Datenbestand in der angeschlossenen PostGIS-Datenbank")
        form_st = QFormLayout(grp_status)
        self.lbl_exp_db = QLabel("-")
        self.lbl_exp_counts = QLabel("-")
        self.lbl_exp_sums = QLabel("-")
        form_st.addRow("Quell-Datenbank:", self.lbl_exp_db)
        form_st.addRow("Enthaltene Stammdaten & Geometrien:", self.lbl_exp_counts)
        form_st.addRow("Flächen- & Pachtzinssumme:", self.lbl_exp_sums)
        vbox.addWidget(grp_status)

        grp_target = QGroupBox("Zielort für die OGC GeoPackage-Datei (.gpkg) auf PC oder Netzlaufwerk")
        target_layout = QVBoxLayout(grp_target)

        default_name = f"Pachtbestand_Backup_{date.today().isoformat()}.gpkg"
        default_path = str(Path.home() / default_name)

        row_file = QHBoxLayout()
        self.ed_export_path = QLineEdit(default_path)
        btn_browse_exp = QPushButton("Speicherort auswählen...")
        btn_browse_exp.clicked.connect(self._on_browse_export)
        row_file.addWidget(self.ed_export_path, stretch=1)
        row_file.addWidget(btn_browse_exp)
        target_layout.addLayout(row_file)

        hint = QLabel(
            "<i>Die Sicherung lässt sich auch direkt in QGIS öffnen; sie enthält einen Layer mit den Pachtflächen.</i>"
        )
        hint.setWordWrap(True)
        target_layout.addWidget(hint)

        btn_do_export = QPushButton("Aktuellen Pachtbestand jetzt als GeoPackage (.gpkg) sichern")
        btn_do_export.setStyleSheet(
            "background-color: #1e5631; color: white; font-weight: bold; padding: 8px 16px;"
        )
        btn_do_export.clicked.connect(self._on_execute_export)
        target_layout.addWidget(btn_do_export)

        vbox.addWidget(grp_target)
        vbox.addStretch(1)

    def _refresh_current_db_stats(self):
        try:
            parteien = self.repo.list_parteien()
            vertraege = self.repo.list_vertraege()
            total_lose = sum(int(v["anzahl_lose"]) for v in vertraege)
            total_ha = sum(float(v["gesamt_flaeche_ha"]) for v in vertraege)
            total_eur = sum(float(v["jahrespacht_eur"] or 0) for v in vertraege)

            self.lbl_exp_db.setText(
                f"<b>{esc(self.db.config.database)}</b> auf <code>{esc(self.db.config.host)}:{self.db.config.port}</code>"
            )
            self.lbl_exp_counts.setText(
                f"<b>{len(parteien)}</b> Pächter | <b>{len(vertraege)}</b> Pachtverträge | "
                f"<b>{total_lose}</b> räumliche Pachtflächen / Teilflächen"
            )
            self.lbl_exp_sums.setText(
                f"Gesamtfläche: <b>{total_ha:.2f} ha</b> ({total_ha * 100:.2f} ar) | "
                f"Jahrespachtsumme: <b>{total_eur:.2f} €</b>"
            )
        except Exception as exc:
            self.lbl_exp_db.setText(f"<span style='color:#c0392b;'>Fehler beim Lesen: {esc(exc)}</span>")

    def _on_browse_export(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Pachtbestand als OGC GeoPackage (.gpkg) speichern",
            self.ed_export_path.text().strip(),
            "OGC GeoPackage (*.gpkg)",
        )
        if path:
            if not path.lower().endswith(".gpkg"):
                path += ".gpkg"
            self.ed_export_path.setText(path)

    def _on_execute_export(self):
        target = self.ed_export_path.text().strip()
        if not target:
            QMessageBox.information(self, "Pfad fehlt", "Bitte wählen Sie einen Speicherort für die .gpkg-Datei.")
            return
        try:
            stats = self.transfer.export_to_gpkg(target)
            fehlend = stats.get("dokumente_fehlend") or []
            if fehlend:
                QMessageBox.warning(
                    self,
                    "Dokumente nicht gesichert",
                    f"{len(fehlend)} Dokument(e) aus der Dateisystem-Ablage konnten nicht gelesen werden und "
                    f"fehlen in der Sicherung:\n\n" + "\n".join(fehlend[:15]) + ("\n…" if len(fehlend) > 15 else ""),
                )
            QMessageBox.information(
                self,
                "GeoPackage-Export erfolgreich",
                f"Der gesamte Pachtbestand wurde erfolgreich in folgender Datei gesichert:\n"
                f"{stats['file_path']}\n\n"
                f"• Gesicherte Pächter: {stats['parteien']}\n"
                f"• Gesicherte Pachtverträge: {stats['vertraege']}\n"
                f"• Gesicherte Pachtflächen: {stats['pacht_flaechen']}\n"
                f"• Gesicherte Flurstücks-Referenzen: {stats['flurstueck_refs']}\n"
                f"• Gespeicherte ALKIS-Filtervorlagen: {stats['filter_presets']}\n"
                f"• Gesicherte Dokumente: {stats['dokumente']}\n"
                f"• Jahrespachtsumme: {stats['total_jahrespacht_eur']:.2f} €",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Fehler beim Export", f"Die Datei konnte nicht gespeichert werden:\n{exc}")

    # -------------------------------------------------------------------------
    # TAB 2: IMPORT / RESTORE (.gpkg)
    # -------------------------------------------------------------------------
    def _build_import_tab(self):
        vbox = QVBoxLayout(self.tab_import)

        grp_src = QGroupBox("1. GeoPackage-Sicherungsdatei (.gpkg) auswählen && prüfen")
        src_layout = QVBoxLayout(grp_src)

        row_src = QHBoxLayout()
        self.ed_import_path = QLineEdit()
        self.ed_import_path.setPlaceholderText("Pfad zur .gpkg-Sicherungsdatei auswählen...")
        btn_browse_imp = QPushButton("Datei auswählen...")
        btn_browse_imp.clicked.connect(self._on_browse_import)
        row_src.addWidget(self.ed_import_path, stretch=1)
        row_src.addWidget(btn_browse_imp)
        src_layout.addLayout(row_src)

        self.lbl_imp_meta = QLabel("Noch keine .gpkg-Datei ausgewählt.")
        self.lbl_imp_meta.setWordWrap(True)
        src_layout.addWidget(self.lbl_imp_meta)
        vbox.addWidget(grp_src)

        grp_prev = QGroupBox("2. Vorschau der in der Datei enthaltenen Pachtverträge && Pächter")
        prev_layout = QVBoxLayout(grp_prev)

        self.tbl_imp_preview = QTableWidget(0, 7)
        self.tbl_imp_preview.setHorizontalHeaderLabels(
            [
                "Vertrag-Nr.",
                "Pächter",
                "Buchungszeichen",
                "Status",
                "Laufzeit",
                "Flächen (Lose)",
                "Jahrespacht (€)",
            ]
        )
        self.tbl_imp_preview.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_imp_preview.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_imp_preview.setEditTriggers(QTableWidget.NoEditTriggers)
        prev_layout.addWidget(self.tbl_imp_preview)
        vbox.addWidget(grp_prev, stretch=1)

        grp_mode = QGroupBox("3. Import-Modus wählen && Einspielen starten")
        mode_layout = QVBoxLayout(grp_mode)

        self.rb_restore = QRadioButton(
            "Modus 1 – Vollständige 1:1 Wiederherstellung (Systemtransfer): Ersetzt den aktuellen Bestand komplett durch die Sicherung"
        )
        self.rb_merge = QRadioButton(
            "Modus 2 – Bestand zusammenführen (Merge / Upsert): Behält vorhandene Verträge bei und ergänzt/aktualisiert aus der Datei"
        )
        self.rb_restore.setChecked(True)
        mode_layout.addWidget(self.rb_restore)
        mode_layout.addWidget(self.rb_merge)

        self.btn_do_import = QPushButton("Ausgewählte GeoPackage-Datei (.gpkg) jetzt in Datenbank einspielen")
        self.btn_do_import.setStyleSheet(
            "background-color: #2980b9; color: white; font-weight: bold; padding: 8px 16px;"
        )
        self.btn_do_import.setEnabled(False)
        self.btn_do_import.clicked.connect(self._on_execute_import)
        mode_layout.addWidget(self.btn_do_import)

        vbox.addWidget(grp_mode)

    def _on_browse_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "GeoPackage-Bestandssicherung (.gpkg) zum Import auswählen",
            str(Path.home()),
            "OGC GeoPackage (*.gpkg);;Alle Dateien (*.*)",
        )
        if not path:
            return
        self.ed_import_path.setText(path)
        self._inspect_selected_file(path)

    def _inspect_selected_file(self, path: str):
        try:
            info = self.transfer.inspect_gpkg(path)
            self.inspected_info = info
        except Exception as exc:
            self.inspected_info = None
            self.btn_do_import.setEnabled(False)
            self.tbl_imp_preview.setRowCount(0)
            self.lbl_imp_meta.setText(f"<span style='color:#c0392b;'><b>Ungültige Datei:</b> {esc(exc)}</span>")
            QMessageBox.warning(self, "Ungültige GeoPackage-Datei", str(exc))
            return

        self.lbl_imp_meta.setText(
            f"<span style='color:#1e5631;'><b>Gültiges GeoPackage der Pachtverwaltung erkannt!</b></span><br>"
            f"• <b>Exportiert am:</b> {esc(info['exported_at'])} (Schema-Version {esc(info['schema_version'])}, CRS: <code>{esc(info['crs'])}</code>)<br>"
            f"• <b>Inhalt:</b> <b>{esc(info['count_parteien'])}</b> Pächter | "
            f"<b>{esc(info['count_vertraege'])}</b> Pachtverträge | "
            f"<b>{esc(info['count_pacht_flaechen'])}</b> Pachtflächen ({esc(info['total_flaeche_ha'])} ha) | "
            f"<b>{esc(info['count_flurstueck_refs'])}</b> Flurstücks-Referenzen | "
            + (f"<b>{esc(info['count_dokumente'])}</b> Dokumente | " if info.get("enthaelt_dokumente")
               else "<span style='color:#c0392b;'>keine Dokumente (ältere Sicherung)</span> | ")
            + f"<b>Jahrespachtsumme: {esc(info['total_jahrespacht_eur'])} €</b>"
        )

        preview = info.get("vertraege_preview") or []
        self.tbl_imp_preview.setRowCount(len(preview))
        for r_idx, v in enumerate(preview):
            laufzeit = f"{v['pachtbeginn']} bis {v['pachtende'] or 'unbefr.'}"
            vals = [
                v["vertragsnummer"],
                v["paechter_name"],
                v["buchungszeichen"] or "-",
                v["status"],
                laufzeit,
                f"{v['anzahl_flaechen']} ({v['flaeche_ar']} ar)",
                f"{float(v['jahrespacht_eur'] or 0):.2f} €",
            ]
            for c_idx, text in enumerate(vals):
                self.tbl_imp_preview.setItem(r_idx, c_idx, QTableWidgetItem(str(text)))

        self.btn_do_import.setEnabled(True)

    def _on_execute_import(self):
        if not self.inspected_info:
            return
        replace = self.rb_restore.isChecked()
        if replace:
            dok_hinweis = ""
            if not self.inspected_info.get("enthaelt_dokumente"):
                dok_hinweis = (
                    "ACHTUNG: Diese Sicherung stammt aus einer älteren Version und enthält keine Dokumente. "
                    "Alle vorhandenen Dokumente (z. B. Lagepläne) werden gelöscht!\n\n"
                )
            ans = QMessageBox.warning(
                self,
                "Vollständige Wiederherstellung bestätigen",
                "Sie haben 'Modus 1 – Vollständige 1:1 Wiederherstellung (Systemtransfer)' gewählt.\n"
                "Der aktuelle Vertragsbestand im Schema 'pacht' wird durch die Daten aus der .gpkg-Datei ersetzt "
                "(inkl. Dokumente und Ersteller).\n\n"
                + dok_hinweis
                + "Möchten Sie den Import jetzt starten?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return

        try:
            res = self.transfer.import_from_gpkg(self.inspected_info["file_path"], replace_existing=replace)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Fehler beim Import",
                f"Der Import wurde transaktionssicher abgebrochen (Rollback):\n\n{exc}",
            )
            return

        self.layer_manager.refresh_all_layers()
        self._refresh_current_db_stats()
        QMessageBox.information(
            self,
            "GeoPackage-Import erfolgreich",
            f"Der Datenbestand wurde erfolgreich eingespielt und alle Sequenzen synchronisiert:\n\n"
            f"• Eingelesene Pächter: {res['parteien']}\n"
            f"• Eingelesene Pachtverträge: {res['vertraege']}\n"
            f"• Eingelesene Pachtflächen: {res['pacht_flaechen']}\n"
            f"• Eingelesene Flurstücks-Referenzen: {res['flurstueck_refs']}\n"
            f"• Eingelesene Dokumente: {res['dokumente']} (Ablage gemäß Stammdaten dieses Systems)\n\n"
            f"Alle Verträge und Pachtflächen sind sofort in QGIS sichtbar und weiterbearbeitbar!",
        )
        self.accept()
