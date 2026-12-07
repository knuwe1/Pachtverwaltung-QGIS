# -*- coding: utf-8 -*-
"""
Grafischer Import-Assistent (Wizard) für Pächter- und Pachtvertragsdaten
aus Excel (.xlsx), LibreOffice (.ods) und CSV (.csv) Dateien (Issue #4):
- Dateiauswahl, Tabellenblatt-Wahl und Start-/Endzeilen-Einstellung
- Konfigurierbares Spalten-Mapping (Auto-Erkennung + Dropdowns)
- Vorab-Prüfung (Dry-Run) mit Ampel-Übersicht (GRÜN / GELB / ROT) und Filterung
- Transaktionssicherer Datenbank-Import (Ergänzen/Upsert oder Bestand neu aufbauen)
- Direkter Export des Prüf- und Nacharbeitsprotokolls (.csv & .md)
"""

from pathlib import Path
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from ..core.db import DatabaseManager
from pachtkern.excel_importer import (
    ColumnMapping,
    DryRunSummary,
    PachtExcelImporter,
    auto_detect_header_and_mapping,
    list_spreadsheet_sheets,
    read_spreadsheet_sheet,
)
from ..core.layer_manager import PachtLayerManager
from .hilfe_fenster import hilfe_einbauen

# Vorgaben je Kommune – dieselben Einstellungen wie in der Web-Anwendung (#368, #436)
VORGABEN = {"alkis_praefix": "import.alkis_praefix", "vertrags_praefix": "import.vertrags_praefix",
            "paechter_praefix": "import.paechter_praefix", "ort": "import.ort"}


def vorgaben_laden(db) -> dict[str, str]:
    """Gespeicherte Vorgaben der Kommune; sonst ALKIS-Präfix aus dem Bestand, `IMP-<Jahr>`, `P-`, kein Ort."""
    from datetime import date

    e: dict[str, str] = {}
    alkis = ""
    try:
        with db.get_cursor() as cur:
            cur.execute("SELECT schluessel, wert FROM pacht.einstellung WHERE schluessel = ANY(%s);",
                        (list(VORGABEN.values()),))
            e = {r["schluessel"]: r["wert"] for r in cur.fetchall()}
            if not e.get(VORGABEN["alkis_praefix"]):
                # häufigstes Präfix „LLGGGG-FFF-“ (Land, Gemarkung, Flur) des aktuellen ALKIS-Bestands
                cur.execute("""SELECT left(flurstueckskennzeichen, 9) AS p, count(*) FROM public.v_alkis_flurstuecke_aktuell
                               WHERE flurstueckskennzeichen ~ '^[0-9]{9}' GROUP BY 1 ORDER BY 2 DESC LIMIT 1;""")
                r = cur.fetchone()
                alkis = f"{r['p'][:6]}-{r['p'][6:9]}-" if r else ""
    except Exception:  # noqa: BLE001 – ohne Datenbank: neutrale Vorgaben
        pass
    return {
        "alkis_praefix": e.get(VORGABEN["alkis_praefix"]) or alkis,
        "vertrags_praefix": e.get(VORGABEN["vertrags_praefix"]) or f"IMP-{date.today().year}",
        "paechter_praefix": e.get(VORGABEN["paechter_praefix"]) or "P-",
        "ort": e.get(VORGABEN["ort"]) or "",
    }


def vorgaben_speichern(db, werte: dict[str, str]) -> bool:
    """Zuletzt verwendete Vorgaben als Vorgabe der Kommune merken; ohne Schreibrecht still auslassen."""
    try:
        with db.get_cursor(commit=True) as cur:
            for name, schluessel in VORGABEN.items():
                cur.execute("""INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s)
                               ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;""",
                            (schluessel, (werte.get(name) or "").strip()))
        return True
    except Exception:  # noqa: BLE001
        return False


class ExcelImportDialog(QDialog):
    """Geführter Assistent zum Importieren von Pächter- und Pachtvertragslisten (.xlsx, .ods, .csv)."""

    def __init__(self, db: DatabaseManager, layer_manager: PachtLayerManager, parent=None):
        super().__init__(parent)
        self.db = db
        self.layer_manager = layer_manager
        self.importer = PachtExcelImporter(self.db)
        self.current_summary: DryRunSummary | None = None
        self.loaded_rows: list[list[str]] = []
        self.vorgaben = vorgaben_laden(self.db)

        self.setWindowTitle("Datei-Import-Assistent (Excel / ODS / CSV) – Pächter & Pachtverträge")
        self.resize(1040, 720)
        self._build_ui()
        hilfe_einbauen(self, "excel-import")

    def _build_ui(self):
        layout = QVBoxLayout(self)

        info = QLabel(
            "<b>Bestandslisten importieren:</b> Pächter und Verträge aus <b>.xlsx</b>, <b>.ods</b> oder <b>.csv</b> "
            "übernehmen. Ein <b>Prüflauf</b> zeigt vorher für jede Zeile, ob sie übernommen werden kann; gespeichert "
            "wird erst danach. Ausführlich: <i>Hilfe</i> (F1)."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        # 1. Datei, Tabellenblatt & Zeilenbereich
        grp_file = QGroupBox("1. Quelldatei, Tabellenblatt && Zeilenbereich auswählen")
        file_layout = QVBoxLayout(grp_file)

        row_f = QHBoxLayout()
        row_f.addWidget(QLabel("Datei (.xlsx / .ods / .csv):"))
        self.ed_file = QLineEdit()
        self.ed_file.setPlaceholderText("Pfad zur Excel-, ODS- oder CSV-Pachtliste auswählen...")
        btn_browse = QPushButton("Durchsuchen...")
        btn_browse.clicked.connect(self._on_browse_file)
        row_f.addWidget(self.ed_file, stretch=1)
        row_f.addWidget(btn_browse)
        file_layout.addLayout(row_f)

        row_cfg = QHBoxLayout()
        row_cfg.addWidget(QLabel("Tabellenblatt:"))
        self.cb_sheet = QComboBox()
        self.cb_sheet.currentIndexChanged.connect(self._on_sheet_changed)
        row_cfg.addWidget(self.cb_sheet, stretch=1)

        row_cfg.addWidget(QLabel("Ab Zeile:"))
        self.sp_start_row = QSpinBox()
        self.sp_start_row.setRange(1, 50000)
        self.sp_start_row.setValue(7)
        row_cfg.addWidget(self.sp_start_row)

        row_cfg.addWidget(QLabel("Bis einschl. Zeile:"))
        self.sp_end_row = QSpinBox()
        self.sp_end_row.setRange(1, 50000)
        self.sp_end_row.setValue(308)
        row_cfg.addWidget(self.sp_end_row)

        row_cfg.addWidget(QLabel("ALKIS-Präfix:"))
        self.ed_prefix = QLineEdit(self.vorgaben["alkis_praefix"])
        self.ed_prefix.setPlaceholderText("z. B. 051245-003-")
        self.ed_prefix.setMaximumWidth(130)
        row_cfg.addWidget(self.ed_prefix)

        row_cfg.addWidget(QLabel("Vertrags-Präfix:"))
        self.ed_contract_prefix = QLineEdit(self.vorgaben["vertrags_praefix"])
        self.ed_contract_prefix.setMaximumWidth(110)
        row_cfg.addWidget(self.ed_contract_prefix)

        file_layout.addLayout(row_cfg)

        # Nummer und Ort neuer Pächter (Vorgaben der Kommune, werden nach dem Import gemerkt)
        row_p = QHBoxLayout()
        row_p.addWidget(QLabel("Pächter-Nr.-Präfix:"))
        self.ed_paechter_prefix = QLineEdit(self.vorgaben["paechter_praefix"])
        self.ed_paechter_prefix.setMaximumWidth(110)
        row_p.addWidget(self.ed_paechter_prefix)
        row_p.addWidget(QLabel("Ort neuer Pächter:"))
        self.ed_ort = QLineEdit(self.vorgaben["ort"])
        self.ed_ort.setPlaceholderText("leer = kein Ort")
        row_p.addWidget(self.ed_ort, stretch=1)
        file_layout.addLayout(row_p)
        layout.addWidget(grp_file)

        # 2. Spalten-Mapping (Auto-Erkennung + Dropdowns)
        grp_map = QGroupBox("2. Spalten-Zuordnung (wird beim Laden automatisch erkannt)")
        grid_map = QGridLayout(grp_map)

        self.cb_cols: dict[str, QComboBox] = {}
        fields = [
            ("col_name", "Spalte Pächter (Name):", 0),
            ("col_buchungszeichen", "Spalte Buchungszeichen:", 1),
            ("col_bezeichnung", "Spalte Gewann / Lage:", 2),
            ("col_nutzung", "Spalte Nutzungsart:", 3),
            ("col_flurstueck", "Spalte Flurst.-Nr.:", 4),
            ("col_groesse_ar", "Spalte Größe (ar):", 5),
            ("col_pacht_pro_ar", "Spalte Pacht / ar (€):", 6),
            ("col_pachtzins", "Spalte Pachtzins (€):", 7),
            ("col_pacht_ab", "Spalte Pacht ab:", 8),
            ("col_bemerkung", "Spalte Bemerkungen:", 9),
        ]
        for idx_f, (key, label, default_col) in enumerate(fields):
            cb = QComboBox()
            for c_i in range(16):
                col_letter = chr(ord("A") + c_i)
                cb.addItem(f"Spalte {col_letter} (#{c_i + 1})", c_i)
            cb.setCurrentIndex(default_col)
            self.cb_cols[key] = cb
            r_grid = idx_f // 5
            c_grid = (idx_f % 5) * 2
            grid_map.addWidget(QLabel(label), r_grid, c_grid)
            grid_map.addWidget(cb, r_grid, c_grid + 1)

        layout.addWidget(grp_map)

        # 3. Prüflauf (Dry-Run) & Vorschau-Tabelle
        grp_preview = QGroupBox("3. Vorab-Prüfung (Dry-Run) && Ampel-Vorschau")
        prev_layout = QVBoxLayout(grp_preview)

        bar_dry = QHBoxLayout()
        btn_dry_run = QPushButton("1. Prüflauf (Dry-Run) starten && Daten validieren")
        btn_dry_run.setStyleSheet("background-color: #2980b9; color: white; font-weight: bold; padding: 5px 12px;")
        btn_dry_run.clicked.connect(self._on_run_dry_run)
        bar_dry.addWidget(btn_dry_run)

        self.lbl_summary = QLabel("Noch kein Prüflauf durchgeführt.")
        bar_dry.addWidget(self.lbl_summary, stretch=1)

        bar_dry.addWidget(QLabel("Anzeige filtern:"))
        self.cb_filter_status = QComboBox()
        self.cb_filter_status.addItem("Alle Zeilen anzeigen", "ALL")
        self.cb_filter_status.addItem("🟢 Nur GRÜN (Direkt importierbar)", "GREEN")
        self.cb_filter_status.addItem("🟡 Nur GELB (Import mit Nacharbeit / Teilfläche)", "YELLOW")
        self.cb_filter_status.addItem("🔴 Nur ROT (Nicht erfassbar – Nacharbeitsliste)", "RED")
        self.cb_filter_status.currentIndexChanged.connect(self._populate_preview_table)
        bar_dry.addWidget(self.cb_filter_status)
        prev_layout.addLayout(bar_dry)

        self.tbl_preview = QTableWidget(0, 9)
        self.tbl_preview.setHorizontalHeaderLabels(
            [
                "Zeile",
                "Ampel",
                "Vertrags-Nr.",
                "Pächter (Nachname, Vorname / Institution)",
                "Buchungsz.",
                "Flurst.-Nr. (Normiert)",
                "Fläche (ar)",
                "Pachtzins (€)",
                "Prüfergebnis / Hinweis für Nacharbeitsliste",
            ]
        )
        self.tbl_preview.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeToContents)
        self.tbl_preview.horizontalHeader().setSectionResizeMode(8, QHeaderView.Stretch)
        self.tbl_preview.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_preview.setEditTriggers(QTableWidget.NoEditTriggers)
        prev_layout.addWidget(self.tbl_preview)

        layout.addWidget(grp_preview, stretch=1)

        # 4. Import-Modus & Abschluss-Aktionen
        bottom_box = QGroupBox("4. Import-Modus && Ausführung")
        bottom_layout = QHBoxLayout(bottom_box)

        self.rb_upsert = QRadioButton("Modus A: Ergänzen / Aktualisieren (Upsert)")
        self.rb_replace = QRadioButton("Modus B: Bestehende Verträge löschen && Bestand komplett neu aufbauen")
        self.rb_upsert.setChecked(True)
        bottom_layout.addWidget(self.rb_upsert)
        bottom_layout.addWidget(self.rb_replace)
        bottom_layout.addStretch(1)

        self.btn_export_report = QPushButton("Nacharbeitsliste speichern (.csv && .md)...")
        self.btn_export_report.setEnabled(False)
        self.btn_export_report.clicked.connect(self._on_export_reports)
        bottom_layout.addWidget(self.btn_export_report)

        self.btn_execute_import = QPushButton("2. Gültige Daten jetzt in Datenbank importieren")
        self.btn_execute_import.setStyleSheet(
            "background-color: #1e5631; color: white; font-weight: bold; padding: 6px 14px;"
        )
        self.btn_execute_import.setEnabled(False)
        self.btn_execute_import.clicked.connect(self._on_execute_import)
        bottom_layout.addWidget(self.btn_execute_import)

        btn_close = QPushButton("Schließen")
        btn_close.clicked.connect(self.reject)
        bottom_layout.addWidget(btn_close)

        layout.addWidget(bottom_box)

    # -------------------------------------------------------------------------
    # Datei- & Blatt-Events
    # -------------------------------------------------------------------------
    def _on_browse_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Pachtliste (.xlsx, .ods, .csv) auswählen",
            str(Path.home()),
            "Tabellendateien (*.xlsx *.ods *.csv *.tsv);;Alle Dateien (*.*)",
        )
        if not path:
            return
        self.ed_file.setText(path)
        try:
            sheets = list_spreadsheet_sheets(path)
            self.cb_sheet.blockSignals(True)
            self.cb_sheet.clear()
            for s in sheets:
                self.cb_sheet.addItem(s)
            self.cb_sheet.blockSignals(False)
            self._on_sheet_changed()
        except Exception as exc:
            QMessageBox.critical(self, "Fehler beim Lesen der Datei", f"Datei konnte nicht geöffnet werden:\n{exc}")

    def _on_sheet_changed(self):
        fpath = self.ed_file.text().strip()
        if not fpath or not Path(fpath).is_file():
            return
        sheet = self.cb_sheet.currentText() or None
        try:
            self.loaded_rows = read_spreadsheet_sheet(fpath, sheet)
            start_r, end_r, mapping = auto_detect_header_and_mapping(self.loaded_rows)
            self.sp_start_row.setValue(start_r)
            self.sp_end_row.setValue(end_r)

            # Spaltenüberschriften in die Mapping-Dropdowns eintragen
            header_idx = max(0, start_r - 2)
            header_row = self.loaded_rows[header_idx] if header_idx < len(self.loaded_rows) else []
            for key, cb in self.cb_cols.items():
                cb.blockSignals(True)
                for c_i in range(cb.count()):
                    col_letter = chr(ord("A") + c_i)
                    h_text = header_row[c_i] if c_i < len(header_row) and header_row[c_i] else "-"
                    cb.setItemText(c_i, f"{col_letter}: {h_text[:22]}")
                cb.setCurrentIndex(getattr(mapping, key, 0))
                cb.blockSignals(False)
        except Exception as exc:
            QMessageBox.warning(self, "Hinweis", f"Tabellenblatt konnte nicht analysiert werden:\n{exc}")

    def _build_current_mapping(self) -> ColumnMapping:
        return ColumnMapping(
            col_name=self.cb_cols["col_name"].currentData(),
            col_buchungszeichen=self.cb_cols["col_buchungszeichen"].currentData(),
            col_bezeichnung=self.cb_cols["col_bezeichnung"].currentData(),
            col_nutzung=self.cb_cols["col_nutzung"].currentData(),
            col_flurstueck=self.cb_cols["col_flurstueck"].currentData(),
            col_groesse_ar=self.cb_cols["col_groesse_ar"].currentData(),
            col_pacht_pro_ar=self.cb_cols["col_pacht_pro_ar"].currentData(),
            col_pachtzins=self.cb_cols["col_pachtzins"].currentData(),
            col_pacht_ab=self.cb_cols["col_pacht_ab"].currentData(),
            col_bemerkung=self.cb_cols["col_bemerkung"].currentData(),
        )

    # -------------------------------------------------------------------------
    # Dry-Run & Vorschau
    # -------------------------------------------------------------------------
    def _on_run_dry_run(self):
        fpath = self.ed_file.text().strip()
        if not fpath or not Path(fpath).is_file():
            QMessageBox.information(self, "Datei fehlt", "Bitte wählen Sie zuerst eine Excel-, ODS- oder CSV-Datei aus.")
            return

        try:
            self.current_summary = self.importer.run_dry_run(
                file_path=fpath,
                sheet_name=self.cb_sheet.currentText() or None,
                start_row=self.sp_start_row.value(),
                end_row=self.sp_end_row.value(),
                gemarkung_prefix=self.ed_prefix.text().strip(),
                mapping=self._build_current_mapping(),
                contract_prefix=self.ed_contract_prefix.text().strip() or self.vorgaben["vertrags_praefix"],
            )
        except Exception as exc:
            QMessageBox.critical(self, "Fehler beim Prüflauf", f"Der Prüflauf konnte nicht durchgeführt werden:\n{exc}")
            return

        s = self.current_summary
        self.lbl_summary.setText(
            f"<b>Prüfergebnis ({s.total_rows} Zeilen):</b> "
            f"<span style='color:#1e5631;'><b>🟢 {len(s.green_rows)} direkt OK</b></span> | "
            f"<span style='color:#b7950b;'><b>🟡 {len(s.yellow_rows)} mit Hinweis (Teilfläche)</b></span> | "
            f"<span style='color:#c0392b;'><b>🔴 {len(s.red_rows)} nicht erfassbar</b></span> "
            f"— Summe importierbar: <b>{len(s.importable_rows)} Verträge ({s.total_importable_flaechen} Flst., {s.total_importable_pachtzins_eur:.2f} €)</b>"
        )
        self.btn_export_report.setEnabled(True)
        self.btn_execute_import.setEnabled(len(s.importable_rows) > 0)
        self._populate_preview_table()

    def _populate_preview_table(self):
        if not self.current_summary:
            self.tbl_preview.setRowCount(0)
            return

        flt = self.cb_filter_status.currentData() or "ALL"
        rows = [
            r
            for r in self.current_summary.rows
            if flt == "ALL" or r.status == flt
        ]

        self.tbl_preview.setRowCount(len(rows))
        for r_idx, r in enumerate(rows):
            pp = r.parsed_partei
            p_display = pp["nachname_oder_firma"] + (f", {pp['vorname']}" if pp.get("vorname") else "")
            if r.status == "GREEN":
                ampel = "🟢 GRÜN"
                bg = QColor(234, 250, 241)
            elif r.status == "YELLOW":
                ampel = "🟡 GELB"
                bg = QColor(254, 249, 231)
            else:
                ampel = "🔴 ROT"
                bg = QColor(253, 237, 236)

            norm_str = ", ".join(r.flurstuecke_normiert[:3])
            if len(r.flurstuecke_normiert) > 3:
                norm_str += f" (+{len(r.flurstuecke_normiert) - 3} weitere)"

            msg_str = " | ".join(r.messages) if r.messages else f"OK ({len(r.allocated_parcels)} Flurstück(e) zugeordnet)"

            vals = [
                str(r.excel_row),
                ampel,
                "-" if r.status == "RED" else r.vertragsnummer,
                p_display,
                r.buchungszeichen or "-",
                norm_str or "-",
                f"{r.total_vertrag_m2 / 100:.2f}" if r.total_vertrag_m2 > 0 else (r.groesse_ar_raw or "-"),
                f"{r.total_pachtzins_eur:.2f}",
                msg_str,
            ]
            for c_idx, text in enumerate(vals):
                item = QTableWidgetItem(str(text))
                item.setBackground(bg)
                self.tbl_preview.setItem(r_idx, c_idx, item)

    # -------------------------------------------------------------------------
    # Export & Datenbank-Import
    # -------------------------------------------------------------------------
    def _on_export_reports(self):
        if not self.current_summary:
            return
        default_dir = str(Path(self.current_summary.file_path).parent)
        csv_path, _ = QFileDialog.getSaveFileName(
            self,
            "Nacharbeitsliste als CSV speichern",
            str(Path(default_dir) / "Nacharbeitsliste_Import.csv"),
            "CSV-Datei (*.csv)",
        )
        if not csv_path:
            return
        md_path = str(Path(csv_path).with_suffix(".md"))
        try:
            self.importer.export_reports(self.current_summary, csv_path, md_path)
            QMessageBox.information(
                self,
                "Nacharbeitsliste gespeichert",
                f"Die Nacharbeits- und Prüfprotokolle wurden erfolgreich gespeichert:\n\n"
                f"• CSV (für Excel): {csv_path}\n"
                f"• Markdown-Bericht: {md_path}",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Fehler beim Speichern", f"Protokoll konnte nicht geschrieben werden:\n{exc}")

    def _on_execute_import(self):
        if not self.current_summary:
            return
        replace = self.rb_replace.isChecked()
        if replace:
            ans = QMessageBox.warning(
                self,
                "Bestand komplett neu aufbauen?",
                "Sie haben 'Modus B (Bestehende Verträge löschen & neu aufbauen)' gewählt.\n"
                "Alle vorhandenen Verträge im Schema 'pacht' werden dadurch ersetzt.\n"
                "Ihre Dokumente werden mitgelöscht, bei Ablage im Dateisystem auch die Dateien.\n\n"
                "Möchten Sie fortfahren?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return

        try:
            stats = self.importer.execute_import(
                self.current_summary, replace_existing=replace,
                partei_praefix=self.ed_paechter_prefix.text().strip() or "P-", ort=self.ed_ort.text().strip() or None)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Datenbank-Fehler beim Import",
                f"Der Import wurde transaktionssicher zurückgerollt (Rollback):\n\n{exc}",
            )
            return

        vorgaben_speichern(self.db, {
            "alkis_praefix": self.ed_prefix.text(), "vertrags_praefix": self.ed_contract_prefix.text(),
            "paechter_praefix": self.ed_paechter_prefix.text(), "ort": self.ed_ort.text()})
        self.layer_manager.refresh_all_layers()
        dateien = ""
        if "dateien_entfernt" in stats:  # nur beim Ersetzen mit Dateisystem-Ablage (Core #11)
            dateien = f"\n• Gelöschte Dateien der Dokumentablage: {stats['dateien_entfernt']}"
            if stats.get("dateien_geblieben"):
                dateien += (f"\n• Nicht gelöschte Dateien (außerhalb der Ablage oder nicht erreichbar, bitte "
                            f"von Hand entfernen): {stats['dateien_geblieben']}")
        QMessageBox.information(
            self,
            "Import erfolgreich abgeschlossen",
            f"Der Datenimport wurde transaktionssicher durchgeführt:\n\n"
            f"• Angelegte / aktualisierte Pächter: {stats['parteien']}\n"
            f"• Importierte Pachtverträge: {stats['vertraege']}\n"
            f"• Angelegte Pachtflächen / Flurstücks-Lose: {stats['pachtflaechen']}\n"
            f"• Davon Teilflächen mit Nacharbeitshinweis (🟡): {stats['nacharbeit_teilflaechen']}\n"
            f"• Nicht erfassbare Zeilen auf Nacharbeitsliste (🔴): {stats['nicht_erfasst']}{dateien}",
        )
        self.accept()

