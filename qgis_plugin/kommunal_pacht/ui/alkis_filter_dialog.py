# -*- coding: utf-8 -*-
"""
Dialog & Regel-Baukasten zum gezielten Ein- und Ausblenden von Flurstücken
im Layer 'ALKIS Flurstücke (aktuell)' (Issue #2):
- Auswahl von ALKIS-Flurstücksattributen (Eigentümer, Nutzungsart z.B. Grasland, Gemarkung, Flur, Fläche)
- Merkmale der Pachtdaten (Vertrag, Pachtlos, Pächter; „verpachtet“) und räumliche Regeln (Lage zu Objekten eines
  Layers) – SQL in core/kartenfilter.py
- Attributspezifische Vergleichsoperatoren (enthält, ist gleich, größer/kleiner als, etc.)
- Kombinierbarkeit mehrerer Regeln über UND (AND) oder ODER (OR)
- Live-Vorschau des erzeugten SQL-Ausdrucks & Trefferanzahl in PostGIS
- Dauerhafte Speicherung (Persistenz) von Filter-Vorlagen in pacht.alkis_filter_preset
"""

from datetime import date
from typing import Any

from qgis.PyQt.QtCore import QDate, QObject, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QWidget,
    QVBoxLayout,
)
from qgis.core import QgsMapLayerProxyModel
from qgis.gui import QgsCheckableComboBox, QgsMapLayerComboBox

from pachtkern import aufgaben_abfrage as aa
from ..core.richtext import esc
from ..core import kartenfilter as kf
from ..core.layer_manager import PachtLayerManager
from pachtkern.repository import PachtRepository
from .hilfe_fenster import hilfe_einbauen


from pachtkern.kartenfilter_regeln import (  # noqa: F401 – auch für Tests und Handbuch-Generator
    ALKIS_FILTER_FIELDS,
    ALKIS_FILTER_OPERATORS,
    ALKIS_MERKMAL,
    PACHT_MERKMAL,
    PACHT_NUTZUNGSART,
    _PACHT_AUF_FLURSTUECKEN,
    _flurstueck_regel,
    _nutzungsart_bedingung,
    _pacht_regel,
    build_combined_sql,
    build_pacht_combined_sql,
    build_pacht_rule_sql,
    build_rule_sql,
    pacht_sql_fuer_kartenfilter,
)


class RegelZeile(QObject):
    """
    Eine Zeile des Regel-Baukastens: Merkmal (ALKIS, Pachtdaten oder Lage), Vergleich und eine zum Merkmal passende
    Werteingabe. `regel()` liefert die Regel als dict (siehe core/kartenfilter.py), `geaendert` meldet Änderungen.
    """

    geaendert = pyqtSignal()

    def __init__(self, repo: PachtRepository, regel: dict[str, Any] | None = None, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.wkt = ""  # Gebiete der räumlichen Regel (EPSG:25832)
        self.anzahl = 0
        self.layer_name = ""
        self._layer = None  # gewählter Layer (bleibt beim Wechsel des Vergleichs erhalten)
        self.cb_feld = QComboBox()
        for key, label, _typ in ALKIS_FILTER_FIELDS:
            self.cb_feld.addItem(label, key)
        self.cb_feld.insertSeparator(self.cb_feld.count())
        for key, label, _f in kf.pacht_felder():
            self.cb_feld.addItem(label, key)
        self.cb_feld.insertSeparator(self.cb_feld.count())
        self.cb_feld.addItem("Lage: zu Objekten eines Layers (räumlich)", kf.RAUM)
        self.cb_feld.setMaxVisibleItems(30)
        self.cb_op = QComboBox()
        self.wert = QWidget()
        self.wert_lay = QHBoxLayout(self.wert)
        self.wert_lay.setContentsMargins(0, 0, 0, 0)
        self.btn_entfernen = QPushButton("Entfernen")
        regel = regel or {"field": "eigentuemer_alkis", "operator": "ILIKE", "value": ""}
        i = self.cb_feld.findData(regel.get("field"))
        self.cb_feld.setCurrentIndex(i if i >= 0 else 0)
        self._ops_fuellen(regel.get("operator"))
        self._wert_bauen(regel)
        self.cb_feld.currentIndexChanged.connect(lambda _i: self._feld_gewechselt())
        self.cb_op.currentIndexChanged.connect(lambda _i: self._op_gewechselt())

    # --- Art des Merkmals ------------------------------------------------
    @property
    def feld(self) -> str:
        return self.cb_feld.currentData() or ""

    def art(self) -> str:
        if self.feld == kf.RAUM:
            return kf.RAUM
        return PACHT_MERKMAL if self.feld.startswith(kf.PACHT_PRAEFIX) else ALKIS_MERKMAL

    def pacht_feld(self) -> aa.Feld | None:
        return kf.pacht_feld(self.feld) if self.art() == PACHT_MERKMAL else None

    def _ops_fuellen(self, vorgabe: str | None = None):
        self.cb_op.blockSignals(True)
        self.cb_op.clear()
        if self.art() == kf.RAUM:
            ops = list(kf.RAUM_OPS.items())
        elif self.art() == PACHT_MERKMAL:
            ops = list(aa.OPS[self.pacht_feld().typ].items())
        else:
            ops = list(ALKIS_FILTER_OPERATORS)
        for code, text in ops:
            self.cb_op.addItem(text, code)
        i = self.cb_op.findData(vorgabe)
        self.cb_op.setCurrentIndex(i if i >= 0 else 0)
        self.cb_op.blockSignals(False)

    def _feld_gewechselt(self):
        alt = self.regel()
        self._ops_fuellen(self.cb_op.currentData())
        # ALKIS -> ALKIS: Text behalten; sonst neu beginnen
        self._wert_bauen({"field": self.feld, "operator": self.cb_op.currentData(),
                          "value": alt.get("value") if self.art() == ALKIS_MERKMAL else ""})
        self.geaendert.emit()

    def _op_gewechselt(self):
        regel = self.regel()
        self._wert_bauen(regel)
        self.geaendert.emit()

    # --- Werteingabe -----------------------------------------------------
    def _leeren(self):
        while self.wert_lay.count():
            w = self.wert_lay.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for name in ("cb_wert", "ed_wert", "sp_monate", "de_datum", "cb_auswahl", "cb_layer", "chk_auswahl",
                     "sp_abstand", "lbl_gebiete"):
            setattr(self, name, None)

    def _wert_bauen(self, regel: dict[str, Any]):
        self._leeren()
        art, op, wert = self.art(), self.cb_op.currentData(), regel.get("value")
        if art == ALKIS_MERKMAL:
            self.cb_wert = QComboBox()
            self.cb_wert.setEditable(True)
            try:
                for s in self.repo.get_alkis_attribute_suggestions(self.feld, limit=30):
                    self.cb_wert.addItem(s)
            except Exception:  # noqa: BLE001
                pass
            self.cb_wert.setEditText(str(wert or ""))
            self.cb_wert.editTextChanged.connect(lambda _t: self.geaendert.emit())
            self.cb_wert.currentIndexChanged.connect(lambda _i: self.geaendert.emit())
            self.wert_lay.addWidget(self.cb_wert)
        elif art == PACHT_MERKMAL:
            f = self.pacht_feld()
            if f.typ == aa.AUSWAHL:
                self.cb_auswahl = QgsCheckableComboBox()
                self.cb_auswahl.setDefaultText("bitte wählen …")
                try:
                    werte = aa.auswahlwerte(self.repo.db, f.auswahl)
                except Exception:  # noqa: BLE001
                    werte = []
                gewaehlt = set(kf._werte(wert))
                for code, text in werte:
                    self.cb_auswahl.addItemWithCheckState(text, Qt.Checked if code in gewaehlt else Qt.Unchecked,
                                                         code)
                # auch Haken, die per Programm gesetzt werden (checkedItemsChanged meldet nur Klicks)
                self.cb_auswahl.model().dataChanged.connect(lambda *_a: self.geaendert.emit())
                self.wert_lay.addWidget(self.cb_auswahl)
            elif f.typ in (aa.ZAHL, aa.TEXT):
                self.ed_wert = QLineEdit(str(wert or ""))
                self.ed_wert.setPlaceholderText("z. B. 2,5" if f.typ == aa.ZAHL else "Text, der enthalten sein soll")
                self.ed_wert.textChanged.connect(lambda _t: self.geaendert.emit())
                self.wert_lay.addWidget(self.ed_wert)
            elif f.typ == aa.DATUM and op in ("in_monaten", "vor_monaten"):
                self.sp_monate = QSpinBox()
                self.sp_monate.setRange(1, 600)
                self.sp_monate.setSuffix(" Monate")
                try:
                    self.sp_monate.setValue(int(float(str(wert or 3).replace(",", "."))))
                except ValueError:
                    self.sp_monate.setValue(3)
                self.sp_monate.valueChanged.connect(lambda _v: self.geaendert.emit())
                self.wert_lay.addWidget(self.sp_monate)
            elif f.typ == aa.DATUM and op in ("vor", "ab"):
                self.de_datum = QDateEdit()
                self.de_datum.setCalendarPopup(True)
                self.de_datum.setDisplayFormat("dd.MM.yyyy")
                try:
                    d = date.fromisoformat(str(wert)[:10])
                except ValueError:
                    d = date.today()
                self.de_datum.setDate(QDate(d.year, d.month, d.day))
                self.de_datum.dateChanged.connect(lambda _d: self.geaendert.emit())
                self.wert_lay.addWidget(self.de_datum)
            else:
                self.wert_lay.addWidget(QLabel("– kein Wert nötig –"))
        else:  # räumlich
            self.cb_layer = QgsMapLayerComboBox()
            self.cb_layer.setFilters(QgsMapLayerProxyModel.VectorLayer)
            self.cb_layer.setAllowEmptyLayer(True)
            self.cb_layer.setLayer(None)
            self.cb_layer.setToolTip("Layer des Projekts mit den Gebieten, z. B. Wasserschutzgebiete")
            self.chk_auswahl = QCheckBox("nur ausgewählte")
            self.chk_auswahl.setChecked(bool(regel.get("auswahl")))
            self.sp_abstand = QDoubleSpinBox()
            self.sp_abstand.setRange(0, 100000)
            self.sp_abstand.setDecimals(0)
            self.sp_abstand.setSuffix(" m")
            try:
                self.sp_abstand.setValue(float(regel.get("value") or 100))
            except (TypeError, ValueError):
                self.sp_abstand.setValue(100)
            self.sp_abstand.setVisible(op == kf.ABSTAND)
            self.lbl_gebiete = QLabel()
            self.lbl_gebiete.setStyleSheet("color: #555;")
            for w in (self.cb_layer, self.chk_auswahl, self.sp_abstand, self.lbl_gebiete):
                self.wert_lay.addWidget(w)
            self.wert_lay.setStretch(0, 1)
            # gespeicherte Gebiete übernehmen (auch ohne den Layer) – bei „liegt ganz in“ sind sie gepuffert, beim
            # Wechsel von bzw. zu „liegt ganz in“ werden sie aus dem Layer neu berechnet
            passt = regel.get("operator") == op or kf.VOLLSTAENDIG not in (op, regel.get("operator"))
            if regel.get("field") == kf.RAUM and regel.get("wkt") and passt:
                self.wkt, self.anzahl = regel["wkt"], int(regel.get("anzahl") or 0)
                self.layer_name = regel.get("layer") or ""
            else:
                self.wkt, self.anzahl = "", 0
            layer = self._layer if self._layer_gueltig() else None
            if layer is not None:
                self.cb_layer.setLayer(layer)
            self._gebiete_anzeigen()
            self.cb_layer.layerChanged.connect(lambda _l: self.gebiete_uebernehmen())
            self.chk_auswahl.toggled.connect(lambda _a: self.gebiete_uebernehmen())
            self.sp_abstand.valueChanged.connect(lambda _v: self.geaendert.emit())
            if layer is not None and not self.wkt:
                self.gebiete_uebernehmen(layer)

    def _layer_gueltig(self) -> bool:
        try:
            return self._layer is not None and bool(self._layer.id())
        except RuntimeError:  # Layer inzwischen aus dem Projekt entfernt
            return False

    # --- räumliche Regel -------------------------------------------------
    def _gebiete_anzeigen(self):
        if self.lbl_gebiete is None:
            return
        if self.wkt:
            self.lbl_gebiete.setText(f"{self.anzahl} Objekt(e) aus „{self.layer_name}“")
        else:
            self.lbl_gebiete.setText("<span style='color:#b03a2e;'>Layer wählen</span>")

    def gebiete_uebernehmen(self, layer=None) -> int:
        """Gebiete aus dem gewählten Layer (alle bzw. die ausgewählten Objekte) übernehmen; Anzahl der Objekte."""
        from ..core import raeumliche_abfrage as ra

        layer = layer or (self.cb_layer.currentLayer() if self.cb_layer is not None else None)
        if layer is None:
            return 0
        if self.cb_layer is not None and self.cb_layer.currentLayer() is not layer:
            self.cb_layer.blockSignals(True)
            self.cb_layer.setLayer(layer)
            self.cb_layer.blockSignals(False)
        self._layer = layer
        gebiete = ra.gebiete_aus_layer(layer, self.chk_auswahl is not None and self.chk_auswahl.isChecked())
        self.wkt = kf.gebiete_wkt([g.geom for g in gebiete], self.cb_op.currentData())
        self.anzahl, self.layer_name = len(gebiete), layer.name()
        self._gebiete_anzeigen()
        self.geaendert.emit()
        return self.anzahl

    # --- Ergebnis --------------------------------------------------------
    def regel(self) -> dict[str, Any]:
        art, op = self.art(), self.cb_op.currentData()
        r: dict[str, Any] = {"field": self.feld, "operator": op}
        if art == ALKIS_MERKMAL:
            r["value"] = self.cb_wert.currentText().strip() if self.cb_wert is not None else ""
        elif art == PACHT_MERKMAL:
            if self.cb_auswahl is not None:
                r["value"] = [str(x) for x in self.cb_auswahl.checkedItemsData()]
            elif self.ed_wert is not None:
                r["value"] = self.ed_wert.text().strip()
            elif self.sp_monate is not None:
                r["value"] = self.sp_monate.value()
            elif self.de_datum is not None:
                r["value"] = self.de_datum.date().toString("yyyy-MM-dd")
            else:
                r["value"] = ""
        else:
            r.update(value=self.sp_abstand.value() if op == kf.ABSTAND and self.sp_abstand is not None else "",
                     wkt=self.wkt, layer=self.layer_name, anzahl=self.anzahl,
                     auswahl=bool(self.chk_auswahl is not None and self.chk_auswahl.isChecked()))
        return r


class AlkisFilterDialog(QDialog):
    """
    Komfort-Dialog zum Erstellen, Kombinieren (UND/ODER), Testen und Speichern
    von ALKIS-Flurstücksfiltern (Issue #2).
    """

    def __init__(
        self,
        repo: PachtRepository,
        layer_manager: PachtLayerManager,
        parent=None,
    ):
        super().__init__(parent)
        self.repo = repo
        self.layer_manager = layer_manager
        self.presets: list[dict[str, Any]] = []

        self.zeilen: list[RegelZeile] = []
        self.setWindowTitle("Flurstücke filtern / ausblenden (Regel-Baukasten)")
        self.resize(1020, 660)
        self._build_ui()
        self._load_presets_into_ui()
        hilfe_einbauen(self, "navigator-flurstuecke")

    def _build_ui(self):
        layout = QVBoxLayout(self)

        info = QLabel(
            "<b>Flurstücksfilter:</b> Beschränken Sie die im Layer <i>ALKIS Flurstücke (aktuell)</i> "
            "dargestellten Flurstücke anhand von <b>ALKIS-Merkmalen</b> (Eigentümer, Nutzungsart …), "
            "<b>Pachtdaten</b> (Vertrag, Pachtlos, Pächter, z. B. <i>Vertrag: Pachtende in den nächsten 6 Monaten</i> "
            "oder <i>verpachtet: nein</i>) und der <b>Lage</b> zu Objekten eines Layers (z. B. <i>liegt in einem "
            "Wasserschutzgebiet</i>). Regeln lassen sich mit <b>UND</b> / <b>ODER</b> kombinieren und dauerhaft "
            "speichern. Die <b>Pachtflächen</b> folgen dem Filter: bei Pachtdaten und Lage zählt das einzelne "
            "Pachtlos, sonst die eingeblendeten Flurstücke."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        # 1. Gespeicherte Filter-Vorlagen (Presets) laden / verwalten
        grp_preset = QGroupBox("1. Gespeicherte Filter-Vorlagen (Persistenz in Datenbank)")
        preset_layout = QVBoxLayout(grp_preset)

        row_preset = QHBoxLayout()
        row_preset.addWidget(QLabel("Vorlage auswählen:"))
        self.cb_presets = QComboBox()
        self.cb_presets.currentIndexChanged.connect(self._on_preset_selected)
        row_preset.addWidget(self.cb_presets, stretch=1)

        btn_delete_preset = QPushButton("Vorlage löschen")
        btn_delete_preset.clicked.connect(self._on_delete_preset)
        row_preset.addWidget(btn_delete_preset)
        preset_layout.addLayout(row_preset)

        form_save = QFormLayout()
        self.ed_preset_name = QLineEdit()
        self.ed_preset_name.setPlaceholderText("z. B. Eigentum Kommune UND Grasland")
        self.ed_preset_desc = QLineEdit()
        self.ed_preset_desc.setPlaceholderText("Optionale Beschreibung des Filters...")
        form_save.addRow("Name für Speicherung:", self.ed_preset_name)
        form_save.addRow("Beschreibung:", self.ed_preset_desc)
        preset_layout.addLayout(form_save)

        layout.addWidget(grp_preset)

        # 2. Regel-Baukasten (Attribute + Operatoren + Werte + UND/ODER)
        grp_rules = QGroupBox("2. Filterregeln definieren && kombinieren")
        rules_layout = QVBoxLayout(grp_rules)

        combine_row = QHBoxLayout()
        combine_row.addWidget(QLabel("<b>Verknüpfung mehrerer Regeln:</b>"))
        self.rb_and = QRadioButton("UND (Alle Regeln müssen gleichzeitig zutreffen)")
        self.rb_or = QRadioButton("ODER (Mindestens eine Regel muss zutreffen)")
        self.rb_and.setChecked(True)
        self.rb_and.toggled.connect(self._rebuild_sql_from_table)
        self.rb_or.toggled.connect(self._rebuild_sql_from_table)
        combine_row.addWidget(self.rb_and)
        combine_row.addWidget(self.rb_or)
        combine_row.addStretch(1)
        rules_layout.addLayout(combine_row)

        self.tbl_rules = QTableWidget(0, 4)
        self.tbl_rules.setHorizontalHeaderLabels(
            [
                "Merkmal (ALKIS, Pachtdaten, Lage)",
                "Vergleichsoperator",
                "Regeltext / Vergleichswert (Auswahl oder Freitext)",
                "Aktion",
            ]
        )
        self.tbl_rules.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl_rules.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tbl_rules.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl_rules.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        rules_layout.addWidget(self.tbl_rules)

        rule_btns = QHBoxLayout()
        btn_add_rule = QPushButton("+ Neue Regelzeile hinzufügen")
        btn_add_rule.setStyleSheet("font-weight: bold;")
        btn_add_rule.clicked.connect(lambda: self._add_rule_row("eigentuemer_alkis", "ILIKE", ""))

        btn_pacht = QPushButton("+ Pachtdaten-Regel")
        btn_pacht.setToolTip("Regel über Vertrag, Pachtlos oder Pächter – z. B. Status des Vertrags")
        btn_pacht.clicked.connect(lambda: self._add_rule_row({"field": "pacht:VERTRAG:status", "operator": "in",
                                                               "value": ["AKTIV"]}))
        btn_raum = QPushButton("+ Räumliche Regel")
        btn_raum.setToolTip("Lage zu Objekten eines Layers: liegt darin, ganz darin oder höchstens n m entfernt")
        btn_raum.clicked.connect(lambda: self._add_rule_row({"field": kf.RAUM, "operator": kf.SCHNEIDET}))

        btn_quick_kommune = QPushButton("+ Schnellregel: Besitzer = Kommune/Gemeinde")
        btn_quick_kommune.clicked.connect(lambda: self._add_rule_row("eigentuemer_alkis", "ILIKE", "Gemeinde"))

        btn_quick_grasland = QPushButton("+ Schnellregel: Nutzungsart = Grasland")
        btn_quick_grasland.clicked.connect(lambda: self._add_rule_row("nutzungsarten_alkis", "ILIKE", "Grasland"))

        btn_clear_rules = QPushButton("Alle Regeln leeren")
        btn_clear_rules.clicked.connect(self._on_clear_rules)

        rule_btns.addWidget(btn_add_rule)
        rule_btns.addWidget(btn_pacht)
        rule_btns.addWidget(btn_raum)
        rule_btns.addWidget(btn_quick_kommune)
        rule_btns.addWidget(btn_quick_grasland)
        rule_btns.addWidget(btn_clear_rules)
        rules_layout.addLayout(rule_btns)

        layout.addWidget(grp_rules, stretch=1)

        # 3. Generierter SQL-Filterausdruck & Live-Trefferprüfung
        grp_sql = QGroupBox("3. Generierter SQL-Filterausdruck (anpassbar, dann nur anwenden – Vorlagen entstehen aus den Regeln)")
        sql_layout = QVBoxLayout(grp_sql)

        self.ed_sql = QPlainTextEdit()
        self.ed_sql.setMaximumHeight(68)
        self.ed_sql.setPlaceholderText(
            'Beispiel: ("eigentuemer_alkis" ILIKE \'%Gemeinde%\') AND ("nutzungsarten_alkis" ILIKE \'%Grasland%\')'
        )
        self.ed_sql.textChanged.connect(self._update_match_preview)
        sql_layout.addWidget(self.ed_sql)

        preview_row = QHBoxLayout()
        self.lbl_match_count = QLabel("Treffer-Vorschau: -")
        self.cb_zoom = QCheckBox("Karte beim Anwenden auf gefilterte Flurstücke zoomen")
        self.cb_zoom.setChecked(True)
        preview_row.addWidget(self.lbl_match_count, stretch=1)
        preview_row.addWidget(self.cb_zoom)
        sql_layout.addLayout(preview_row)

        layout.addWidget(grp_sql)

        # 4. Aktionsbuttons unten
        bottom = QHBoxLayout()
        btn_reset = QPushButton("Filter zurücksetzen (Alle Flurstücke einblenden)")
        btn_reset.clicked.connect(self._on_reset_filter)

        btn_save_and_apply = QPushButton("Filter speichern && auf Karte anwenden")
        btn_save_and_apply.setStyleSheet("background-color: #1e5631; color: white; font-weight: bold;")
        btn_save_and_apply.clicked.connect(self._on_save_and_apply)

        btn_apply_only = QPushButton("Nur auf Karte anwenden")
        btn_apply_only.clicked.connect(self._on_apply_only)

        btn_close = QPushButton("Schließen")
        btn_close.clicked.connect(self.reject)

        bottom.addWidget(btn_reset)
        bottom.addStretch(1)
        bottom.addWidget(btn_apply_only)
        bottom.addWidget(btn_save_and_apply)
        bottom.addWidget(btn_close)
        layout.addLayout(bottom)

    # -------------------------------------------------------------------------
    # Regel-Tabellen-Logik
    # -------------------------------------------------------------------------
    def _add_rule_row(self, field_key: str | dict = "eigentuemer_alkis", operator_key: str = "ILIKE",
                      value: Any = "") -> RegelZeile:
        """Neue Regelzeile – mit Merkmal, Vergleich und Wert oder mit einer vollständigen Regel (dict)."""
        regel = dict(field_key) if isinstance(field_key, dict) else {"field": field_key, "operator": operator_key,
                                                                      "value": value}
        zeile = RegelZeile(self.repo, regel, self)
        row = self.tbl_rules.rowCount()
        self.tbl_rules.insertRow(row)
        self.tbl_rules.setCellWidget(row, 0, zeile.cb_feld)
        self.tbl_rules.setCellWidget(row, 1, zeile.cb_op)
        self.tbl_rules.setCellWidget(row, 2, zeile.wert)
        self.tbl_rules.setCellWidget(row, 3, zeile.btn_entfernen)
        zeile.btn_entfernen.clicked.connect(lambda _c=False, z=zeile: self._remove_rule(z))
        zeile.geaendert.connect(self._rebuild_sql_from_table)
        self.zeilen.append(zeile)
        self._rebuild_sql_from_table()
        return zeile

    def _remove_rule(self, zeile: RegelZeile):
        for r in range(self.tbl_rules.rowCount()):
            if self.tbl_rules.cellWidget(r, 3) is zeile.btn_entfernen:
                self.tbl_rules.removeRow(r)
                break
        if zeile in self.zeilen:
            self.zeilen.remove(zeile)
        self._rebuild_sql_from_table()

    def _extract_rules_from_table(self) -> list[dict[str, Any]]:
        """Vollständige Regeln der Tabelle (unvollständige – z. B. ohne Wert – werden übergangen)."""
        return [r for r in (z.regel() for z in self.zeilen) if kf.regel_vollstaendig(r)]

    def _rebuild_sql_from_table(self):
        combine_mode = "OR" if self.rb_or.isChecked() else "AND"
        rules = self._extract_rules_from_table()
        try:
            sql = build_combined_sql(rules, combine_mode=combine_mode)
        except ValueError as exc:
            self.lbl_match_count.setText(f"<span style='color:#c0392b;'><b>Regel unvollständig:</b> {esc(exc)}</span>")
            return
        self.ed_sql.blockSignals(True)
        self.ed_sql.setPlainText(sql)
        self.ed_sql.blockSignals(False)
        self._update_match_preview()

    def _on_clear_rules(self):
        self.tbl_rules.setRowCount(0)
        self.zeilen.clear()
        self.ed_sql.setPlainText("")
        self._update_match_preview()

    def _update_match_preview(self):
        sql = self.ed_sql.toPlainText().strip()
        try:
            matched, total = self.repo.count_alkis_flurstuecke_matching(sql)
            hidden = total - matched
            if not sql:
                self.lbl_match_count.setText(
                    f"<span style='color:#2c3e50;'><b>Kein Filter aktiv:</b> Alle {total} Flurstücke werden angezeigt.</span>"
                )
            else:
                self.lbl_match_count.setText(
                    f"<span style='color:#1e5631;'><b>Gültiger Filter:</b> <b>{matched}</b> von {total} Flurstücken "
                    f"werden angezeigt ({hidden} Flurstücke ausgeblendet).</span>"
                )
        except Exception as exc:
            self.lbl_match_count.setText(
                f"<span style='color:#c0392b;'><b>SQL-Prüffehler:</b> {esc(exc)}</span>"
            )

    # -------------------------------------------------------------------------
    # Presets laden / speichern / anwenden
    # -------------------------------------------------------------------------
    def _load_presets_into_ui(self):
        try:
            self.presets = self.repo.list_alkis_filter_presets()
        except Exception:
            self.presets = []

        self.cb_presets.blockSignals(True)
        self.cb_presets.clear()
        self.cb_presets.addItem("-- Eigener Filter / Vorlage wählen --", None)

        active_idx = 0
        for idx, p in enumerate(self.presets, start=1):
            suffix = " [ungültig]" if p.get("ungueltig") else (" [AKTIV]" if p.get("ist_aktiv") else "")
            self.cb_presets.addItem(f"{p['name']}{suffix}", p)
            if p.get("ist_aktiv") and not p.get("ungueltig"):
                active_idx = idx

        self.cb_presets.setCurrentIndex(active_idx)
        self.cb_presets.blockSignals(False)

        if active_idx > 0:
            self._on_preset_selected()
        else:
            current_layer_sql = self.layer_manager.get_current_alkis_filter()
            if current_layer_sql:
                self.ed_sql.setPlainText(current_layer_sql)
            else:
                self._add_rule_row("eigentuemer_alkis", "ILIKE", "Gemeinde")

    def _on_preset_selected(self):
        preset = self.cb_presets.currentData()
        if not preset:
            return

        self.ed_preset_name.setText(preset.get("name", ""))
        self.ed_preset_desc.setText(preset.get("beschreibung", ""))

        combine = (preset.get("combine_mode") or "AND").upper()
        self.rb_or.blockSignals(True)
        self.rb_and.blockSignals(True)
        self.rb_or.setChecked(combine == "OR")
        self.rb_and.setChecked(combine != "OR")
        self.rb_or.blockSignals(False)
        self.rb_and.blockSignals(False)

        self.tbl_rules.setRowCount(0)
        self.zeilen.clear()
        rules = preset.get("rules_json") or []
        if preset.get("ungueltig"):
            self.ed_sql.setPlainText("")
            self.lbl_match_count.setText(
                "<span style='color:#c0392b;'><b>Vorlage nicht mehr anwendbar:</b> Sie enthält freies SQL statt "
                "Regeln. Bitte die Regeln neu anlegen und unter demselben Namen speichern oder die Vorlage löschen."
                "</span>")
            return
        if isinstance(rules, list) and len(rules) > 0:
            for r in rules:
                self._add_rule_row(dict(r))
        else:
            self.ed_sql.setPlainText(preset.get("sql_subset", ""))

    def _on_delete_preset(self):
        preset = self.cb_presets.currentData()
        if not preset:
            QMessageBox.information(self, "Vorlage wählen", "Bitte wählen Sie zuerst eine gespeicherte Vorlage aus.")
            return
        ans = QMessageBox.question(
            self,
            "Filter-Vorlage löschen",
            f"Möchten Sie die Filter-Vorlage '{preset['name']}' wirklich aus der Datenbank löschen?",
        )
        if ans == QMessageBox.Yes:
            self.repo.delete_alkis_filter_preset(preset["id"])
            self._load_presets_into_ui()

    def _validate_current_sql(self) -> tuple[bool, str]:
        sql = self.ed_sql.toPlainText().strip()
        if not sql:
            return True, ""
        try:
            self.repo.count_alkis_flurstuecke_matching(sql)
            return True, sql
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Ungültiger Filterausdruck",
                f"Der Filterausdruck konnte nicht gegen die Datenbank ausgeführt werden:\n\n{exc}",
            )
            return False, ""

    def _on_apply_only(self):
        valid, sql = self._validate_current_sql()
        if not valid:
            return
        preset = self.cb_presets.currentData()
        if preset and not preset.get("ungueltig") and preset.get("sql_subset", "").strip() == sql:
            self.repo.set_active_alkis_filter_preset(preset["id"])
        elif not sql:
            self.repo.set_active_alkis_filter_preset(None)

        ok, msg = self.layer_manager.apply_alkis_filter(sql, zoom_to_filtered=self.cb_zoom.isChecked(),
                                                        pacht_sql=self._pacht_sql(sql))
        if ok:
            self.accept()
        else:
            QMessageBox.warning(self, "Filter konnte nicht angewendet werden", msg)

    def _on_save_and_apply(self):
        valid, sql = self._validate_current_sql()
        if not valid:
            return
        if not sql:
            QMessageBox.information(
                self,
                "Keine Filterregel definiert",
                "Bitte legen Sie mindestens eine Filterregel an, bevor Sie die Vorlage speichern.",
            )
            return

        name = self.ed_preset_name.text().strip()
        if not name:
            QMessageBox.information(
                self,
                "Name fehlt",
                "Bitte geben Sie oben unter 'Name für Speicherung' einen Namen für den Filter ein.",
            )
            self.ed_preset_name.setFocus()
            return

        combine_mode = "OR" if self.rb_or.isChecked() else "AND"
        rules = self._extract_rules_from_table()
        desc = self.ed_preset_desc.text().strip()

        # Vorlagen entstehen nur aus Regeln (Core #5): frei bearbeitetes SQL lässt sich anwenden, nicht speichern
        try:
            erzeugt = build_combined_sql(rules, combine_mode=combine_mode) if rules else ""
        except ValueError:
            erzeugt = ""
        if not erzeugt:
            QMessageBox.information(
                self,
                "Vorlage braucht Regeln",
                "Eine Vorlage wird aus den Filterregeln gebildet. Bitte legen Sie unter 2. mindestens eine vollständige "
                "Regel an.\n\nEinen von Hand geschriebenen Filterausdruck können Sie mit „Nur auf Karte anwenden“ "
                "nutzen, aber nicht als Vorlage speichern.",
            )
            return
        if " ".join(sql.split()) != " ".join(erzeugt.split()):
            ans = QMessageBox.question(
                self,
                "Filterausdruck von Hand geändert",
                "Der Filterausdruck unter 3. weicht von den Regeln ab. Gespeichert werden nur die Regeln – von Hand "
                "geänderte Ausdrücke lassen sich mit „Nur auf Karte anwenden“ nutzen, aber nicht als Vorlage "
                "speichern.\n\nVorlage aus den Regeln speichern und anwenden?",
            )
            if ans != QMessageBox.Yes:
                return
            sql = erzeugt

        try:
            self.repo.save_alkis_filter_preset(
                name=name,
                combine_mode=combine_mode,
                rules=rules,
                sql_subset=sql,
                beschreibung=desc,
                set_active=True,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Fehler beim Speichern", f"Filter konnte nicht gespeichert werden:\n{exc}")
            return

        ok, msg = self.layer_manager.apply_alkis_filter(sql, zoom_to_filtered=self.cb_zoom.isChecked(),
                                                        pacht_sql=self._pacht_sql(sql))
        if ok:
            self.accept()
        else:
            QMessageBox.warning(self, "Filter gespeichert, aber Layer-Fehler", msg)

    def _pacht_sql(self, sql: str) -> str:
        """Filter der Pachtflächen zu den Regeln der Tabelle (bei frei bearbeitetem SQL über die Flurstücke)."""
        combine_mode = "OR" if self.rb_or.isChecked() else "AND"
        return pacht_sql_fuer_kartenfilter(sql, self._extract_rules_from_table(), combine_mode)

    def _on_reset_filter(self):
        self.repo.set_active_alkis_filter_preset(None)
        ok, msg = self.layer_manager.apply_alkis_filter("", zoom_to_filtered=False, pacht_sql="")
        if ok:
            self.accept()
        else:
            QMessageBox.warning(self, "Hinweis", msg)

