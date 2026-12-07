# -*- coding: utf-8 -*-
"""
Assistent zum Anlegen von Pachtflächen (Pachtlosen):
- Ganze Flurstücke: ein oder mehrere ALKIS-Flurstücke aus der Liste bzw. der QGIS-Kartenauswahl.
- Teilfläche eines Flurstücks: Flurstück anklicken bzw. in der Karte auswählen (auch über eine ausgewählte Pacht-
  oder Teilfläche), dann „Flurstück aufteilen …“. exec_() liefert AUFTEILEN, der Aufrufer öffnet den Assistenten
  „Flurstück aufteilen“ (Issue #135) für `aufteilen_gml` mit diesem Vertrag als Vorgabe. Der frühere Einzelschnitt
  in einer Ausgangsfläche ist entfallen.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)
from qgis.core import QgsProject, QgsVectorLayer

from pachtkern.dokumente import pachtzins_berechnet
from ..core.richtext import esc
from ..core.layer_manager import PachtLayerManager
from pachtkern.nutzungsarten import NutzungsartService
from pachtkern.repository import PachtRepository
from .hilfe_fenster import hilfe_einbauen

#: Rückgabe von exec_(): der Assistent „Flurstück aufteilen“ soll für `aufteilen_gml` geöffnet werden (Issue #135)
AUFTEILEN = 2


class TeilflaecheWizardDialog(QDialog):
    """Assistent zum Hinzufügen eines Pachtloses (ganze Flurstücke oder Teilfläche eines Flurstücks)."""

    def __init__(
        self,
        iface,
        repo: PachtRepository,
        layer_manager: PachtLayerManager,
        vertrag_data: dict,
        parent=None,
    ):
        super().__init__(parent)
        self.iface = iface
        self.repo = repo
        self.layer_manager = layer_manager
        self.vertrag_data = vertrag_data
        self.neue_ids = []
        self.aufteilen_gml: str | None = None  # „Flurstück aufteilen …“ gewählt (Issue #135)

        self.setWindowTitle(
            f"Pachtfläche / Teilfläche hinzufügen – Vertrag {vertrag_data.get('vertragsnummer')}"
        )
        self.resize(720, 760)
        self._build_ui()
        self._load_catalogs_and_alkis()
        hilfe_einbauen(self, "teilflaeche-assistent")

    # ------------------------------------------------------------------
    # Oberfläche
    # ------------------------------------------------------------------
    def _build_ui(self):
        layout = QVBoxLayout(self)

        info = QLabel(
            f"<b>Vertrag:</b> {esc(self.vertrag_data.get('vertragsnummer'))} &nbsp;|&nbsp; "
            f"<b>Pächter:</b> {esc(self.vertrag_data.get('paechter_name'))}"
        )
        layout.addWidget(info)

        # 1. Fachliche Angaben zum Pachtlos
        # Hektarpreis nur bei Pachtzinsberechnung aus den Pachtlosen (Issue #91)
        self.pachtzins_berechnet = pachtzins_berechnet(self.repo.db)
        grp_meta = QGroupBox("1. Bezeichnung, Nutzungsart && Pachtpreis" if self.pachtzins_berechnet
                             else "1. Bezeichnung && Nutzungsart")
        form = QFormLayout(grp_meta)

        self.ed_bezeichnung = QLineEdit("Los - ")
        self.cb_nutzungsart = QComboBox()
        self.cb_nutzungsart.currentIndexChanged.connect(self._on_nutzungsart_changed)
        # von Hand gewählt: kein Vorschlag aus ALKIS mehr (Issue #165)
        self._nutzung_manuell = False
        self.cb_nutzungsart.activated.connect(lambda _i: setattr(self, "_nutzung_manuell", True))
        self.lbl_vorschlag = QLabel()
        self.lbl_vorschlag.setStyleSheet("color: #666;")

        self.sp_preis = QDoubleSpinBox()
        self.sp_preis.setRange(0.0, 50000.0)
        self.sp_preis.setDecimals(2)
        self.sp_preis.setSuffix(" € / ha")

        form.addRow("Los-Bezeichnung:*", self.ed_bezeichnung)
        form.addRow("Nutzungsart:*", self.cb_nutzungsart)
        form.addRow("", self.lbl_vorschlag)
        form.addRow("Hektarpreis (Pachtzins):", self.sp_preis)
        self.sp_preis.setVisible(self.pachtzins_berechnet)
        lbl_preis = form.labelForField(self.sp_preis)
        if lbl_preis is not None:
            lbl_preis.setVisible(self.pachtzins_berechnet)
        layout.addWidget(grp_meta)

        # 2. Art der Pachtfläche
        grp_art = QGroupBox("2. Art der Pachtfläche")
        box_art = QVBoxLayout(grp_art)
        self.rb_ganz = QRadioButton("Ganze Flurstücke – in der Liste anhaken (mehrere möglich)")
        self.rb_teil = QRadioButton(
            "Teilfläche eines Flurstücks – Flurstück in der Liste anklicken, dann aufteilen"
        )
        self.rb_ganz.setChecked(True)
        self._art_gruppe = QButtonGroup(self)
        self._art_gruppe.addButton(self.rb_ganz)
        self._art_gruppe.addButton(self.rb_teil)
        box_art.addWidget(self.rb_ganz)
        box_art.addWidget(self.rb_teil)
        layout.addWidget(grp_art)

        # 3. Auswahl der ALKIS-Flurstücke
        self.grp_alkis = QGroupBox()
        vbox_alkis = QVBoxLayout(self.grp_alkis)

        filter_row = QHBoxLayout()
        self.ed_fs_search = QLineEdit()
        self.ed_fs_search.setPlaceholderText("Flurstücksnummer oder Eigentümer suchen (z.B. 4865, 2023)...")
        self.ed_fs_search.textChanged.connect(self._reload_flurstuecke_list)

        self.chk_gemeinde_only = QCheckBox("Nur Eigentum der Gemeinde/Kommune")
        self.chk_gemeinde_only.setChecked(True)
        self.chk_gemeinde_only.toggled.connect(self._reload_flurstuecke_list)

        btn_from_map_sel = QPushButton("Aus QGIS-Kartenauswahl übernehmen")
        btn_from_map_sel.clicked.connect(lambda _c=False: self._sync_from_qgis_selection(silent=False))

        filter_row.addWidget(self.ed_fs_search, stretch=1)
        filter_row.addWidget(self.chk_gemeinde_only)
        filter_row.addWidget(btn_from_map_sel)
        vbox_alkis.addLayout(filter_row)

        self.lst_flurstuecke = QListWidget()
        self.lst_flurstuecke.itemChanged.connect(lambda _item: self.nutzung_vorschlagen())
        self.lst_flurstuecke.currentItemChanged.connect(lambda *_a: self.nutzung_vorschlagen())
        vbox_alkis.addWidget(self.lst_flurstuecke)
        layout.addWidget(self.grp_alkis)

        # 4. Teilfläche: Flurstück aufteilen (Issue #135)
        self.grp_teil = QGroupBox("4. Flurstück aufteilen")
        vbox_teil = QHBoxLayout(self.grp_teil)
        lbl_auf = QLabel("„Flurstück aufteilen …“ öffnet den gleichnamigen Assistenten: Dort zeichnen Sie die Schnittlinien, "
                         "und jedes Teil bekommt genau ein Pachtlos – auch wenn mehrere Verträge auf dem Flurstück liegen. "
                         "Vorgabe für neue Lose ist dieser Vertrag.")
        lbl_auf.setWordWrap(True)
        vbox_teil.addWidget(lbl_auf, 1)
        layout.addWidget(self.grp_teil)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._on_save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self._art_anzeigen()
        self.rb_teil.toggled.connect(self._on_art_geaendert)

    @property
    def ist_teilflaeche(self) -> bool:
        return self.rb_teil.isChecked()

    def _art_anzeigen(self):
        if self.ist_teilflaeche:
            self.grp_alkis.setTitle("3. Flurstück, das aufgeteilt wird")
            self.lst_flurstuecke.setSelectionMode(QAbstractItemView.SingleSelection)
        else:
            self.grp_alkis.setTitle("3. Flurstücke, die ganz übernommen werden")
            self.lst_flurstuecke.setSelectionMode(QAbstractItemView.NoSelection)
        self.grp_teil.setVisible(self.ist_teilflaeche)
        self.buttons.button(QDialogButtonBox.Save).setText("Flurstück aufteilen …" if self.ist_teilflaeche else "Speichern")

    def _on_art_geaendert(self, _checked: bool = False):
        self._art_anzeigen()
        self._reload_flurstuecke_list()
        self._sync_from_qgis_selection(silent=True)

    # ------------------------------------------------------------------
    # Flurstücke
    # ------------------------------------------------------------------
    def _get_qgis_selected_gml_ids(self) -> list[str]:
        """
        Kartenauswahl: zuerst im Fachschalen-Layer der Flurstücke, dann eine ausgewählte Teilfläche
        (Layer „Teilflächen (Gliederung)“) bzw. Pachtfläche – deren Flurstück wird übernommen (Issue #90) –,
        sonst jeder andere Layer mit Feld gml_id (z. B. ein eigener ALKIS-Layer im Projekt).
        """
        lm = self.layer_manager
        eigener = lm.get_layer(PachtLayerManager.LAYER_ALKIS_AKTUELL)
        if eigener is not None and eigener.selectedFeatureCount():
            return [str(f["gml_id"]) for f in eigener.selectedFeatures()]
        teil = lm.get_layer(PachtLayerManager.LAYER_TEILFLAECHEN)
        if teil is not None and teil.selectedFeatureCount():
            feats = list(teil.selectedFeatures())
            return list(dict.fromkeys(str(f["alkis_gml_id"]).strip() for f in feats))
        pacht = lm.get_layer(PachtLayerManager.LAYER_PACHT_FLAECHEN)
        if pacht is not None and pacht.selectedFeatureCount():
            ids = [int(f["id"]) for f in pacht.selectedFeatures()]
            gml_ids = self.repo.flurstuecke_der_pachtflaechen(ids)
            if gml_ids:
                return gml_ids
        for lyr in QgsProject.instance().mapLayers().values():
            if (lyr is not eigener and isinstance(lyr, QgsVectorLayer) and lyr.fields().indexOf("gml_id") >= 0
                    and lyr.selectedFeatureCount()):
                return [str(f["gml_id"]) for f in lyr.selectedFeatures()]
        return []

    def _load_catalogs_and_alkis(self):
        self.nutzungsarten = self.repo.list_nutzungsarten()
        self.cb_nutzungsart.clear()
        for n in self.nutzungsarten:
            preis = f" – Standard: {n['standard_preis_ha']} €/ha" if self.pachtzins_berechnet else ""
            self.cb_nutzungsart.addItem(f"{n['bezeichnung']} ({n['code']}){preis}", n)
        self._reload_flurstuecke_list()
        self._sync_from_qgis_selection(silent=True)
        self.nutzung_vorschlagen()

    def nutzung_vorschlagen(self) -> str | None:
        """Nutzungsart aus ALKIS vorschlagen (größter Anteil der gewählten Flurstücke), solange nicht von Hand gewählt."""
        gml_ids = self._ziel_gml_ids()
        if self._nutzung_manuell or not gml_ids:
            return None
        try:
            code = NutzungsartService(self.repo.db).vorschlag(gml_ids=gml_ids)
        except Exception:  # noqa: BLE001 – ohne ALKIS-Nutzung bzw. vor dem Datenbank-Update
            code = None
        idx = next((i for i in range(self.cb_nutzungsart.count())
                    if (self.cb_nutzungsart.itemData(i) or {}).get("code") == code), -1) if code else -1
        if idx < 0:
            self.lbl_vorschlag.setText("")
            return None
        self.cb_nutzungsart.setCurrentIndex(idx)
        self.lbl_vorschlag.setText(f"Vorschlag aus ALKIS: {self.cb_nutzungsart.itemData(idx)['bezeichnung']}")
        return code

    def _reload_flurstuecke_list(self):
        # Bereits gewählte Flurstücke merken
        gewaehlt = set(self._ziel_gml_ids())
        qgis_sel = set(self._get_qgis_selected_gml_ids())
        priority_ids = list(gewaehlt | qgis_sel) or None

        self.lst_flurstuecke.blockSignals(True)
        self.lst_flurstuecke.clear()
        rows = self.repo.list_aktuelle_alkis_flurstuecke(
            search_text=self.ed_fs_search.text(),
            gemeinde_only=self.chk_gemeinde_only.isChecked(),
            gml_ids=priority_ids,
            limit=250,
        )
        for fs in rows:
            ha = round(float(fs["amtlicheflaeche"]) / 10000.0, 3)
            text = (
                f"Flst. {fs['flurstuecksnummer_kurz']} ({fs['gemarkung_name']}) "
                f"– {fs['amtlicheflaeche']:.0f} m² ({ha:.2f} ha) | Eigentümer: {fs['eigentuemer_alkis']}"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, fs)
            if self.ist_teilflaeche:
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)  # anklicken statt anhaken
            else:
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if fs["gml_id"] in gewaehlt else Qt.Unchecked)
            self.lst_flurstuecke.addItem(item)
            if self.ist_teilflaeche and fs["gml_id"] in gewaehlt:
                self.lst_flurstuecke.setCurrentItem(item)
                item.setSelected(True)
        self.lst_flurstuecke.blockSignals(False)

    def _items(self) -> list[QListWidgetItem]:
        return [self.lst_flurstuecke.item(i) for i in range(self.lst_flurstuecke.count())]

    def _checked_gml_ids(self) -> list[str]:
        return [it.data(Qt.UserRole)["gml_id"] for it in self._items() if it.checkState() == Qt.Checked]

    def _ziel_gml_ids(self) -> list[str]:
        """Gewählte Flurstücke: angehakt (ganze Flurstücke) bzw. das angeklickte (Teilfläche)."""
        if self.ist_teilflaeche:
            item = self.lst_flurstuecke.currentItem()
            return [item.data(Qt.UserRole)["gml_id"]] if item and item.isSelected() else []
        return self._checked_gml_ids()

    def _on_nutzungsart_changed(self, idx: int):
        data = self.cb_nutzungsart.itemData(idx)
        if data:
            self.sp_preis.setValue(float(data["standard_preis_ha"]))

    def _sync_from_qgis_selection(self, silent: bool = False):
        selected_gml_ids = self._get_qgis_selected_gml_ids()
        if not selected_gml_ids:
            if not silent:
                QMessageBox.information(
                    self,
                    "Keine Auswahl",
                    "In der Karte sind derzeit keine Flurstücke ausgewählt "
                    "(Layer 'ALKIS Flurstücke (aktuell)' oder ein anderer ALKIS-Layer mit Feld gml_id).",
                )
            return

        vorhanden = {it.data(Qt.UserRole)["gml_id"] for it in self._items()}
        if not set(selected_gml_ids) <= vorhanden:
            self._reload_flurstuecke_list()  # ausgewählte Flurstücke stehen danach oben, auch außerhalb des Filters

        if self.ist_teilflaeche:
            # genau ein Flurstück je Vorgang: das erste der Kartenauswahl
            for it in self._items():
                if it.data(Qt.UserRole)["gml_id"] == selected_gml_ids[0]:
                    self.lst_flurstuecke.setCurrentItem(it)
                    it.setSelected(True)
        else:
            for it in self._items():
                if it.data(Qt.UserRole)["gml_id"] in selected_gml_ids:
                    it.setCheckState(Qt.Checked)

        ziel = self._ziel_gml_ids()
        gewaehlt = [it.data(Qt.UserRole) for it in self._items() if it.data(Qt.UserRole)["gml_id"] in ziel]
        if gewaehlt and self.ed_bezeichnung.text().strip() == "Los -":
            self.ed_bezeichnung.setText(f"Los Flst. {gewaehlt[0]['flurstuecksnummer_kurz']}")

    # ------------------------------------------------------------------
    # Teilfläche: Flurstück aufteilen (Issue #135)
    # ------------------------------------------------------------------
    def flurstueck_aufteilen(self):
        """Schließt den Assistenten mit AUFTEILEN; der Aufrufer öffnet „Flurstück aufteilen“ für das Flurstück."""
        gml_ids = self._ziel_gml_ids()
        if not gml_ids:
            self._sync_from_qgis_selection(silent=True)
            gml_ids = self._ziel_gml_ids()
        if not gml_ids:
            QMessageBox.information(self, "Flurstück wählen",
                                    "Bitte das Flurstück, das aufgeteilt wird, in der Liste anklicken oder vorher in "
                                    "der Karte auswählen.")
            return
        self.aufteilen_gml = gml_ids[0]
        self.done(AUFTEILEN)

    # ------------------------------------------------------------------
    # Speichern
    # ------------------------------------------------------------------
    def _on_save(self):
        nutzung = self.cb_nutzungsart.currentData()
        bezeichnung = self.ed_bezeichnung.text().strip() or "Pachtlos"
        basis = {
            "los_bezeichnung": bezeichnung,
            "nutzungsart_code": nutzung["code"] if nutzung else "ACKER",
            "preis_pro_einheit_eur": self.sp_preis.value(),
        }

        if self.ist_teilflaeche:
            self.flurstueck_aufteilen()
            return
        else:
            gml_ids = self._checked_gml_ids()
            if not gml_ids:
                self._sync_from_qgis_selection(silent=True)
                gml_ids = self._checked_gml_ids()
            if not gml_ids:
                QMessageBox.warning(
                    self,
                    "Flurstück wählen",
                    "Bitte wählen Sie mindestens ein ALKIS-Flurstück aus der Liste aus.",
                )
                return
            eintraege = [dict(basis, vertrag_id=self.vertrag_data["id"], flurstueck_gml_ids=gml_ids,
                              teilflaeche_wkt=None)]

        from .begruendung import begruendung_einholen

        grund = begruendung_einholen(self, self.repo.db, ["PACHTFLAECHE_ANGELEGT"],
                                     f"Pachtfläche für Vertrag {self.vertrag_data.get('vertragsnummer', '')} anlegen")
        if grund is None:
            return
        try:
            with self.repo.db.sitzung(grund=grund):
                self.neue_ids = self.repo.create_pacht_flaechen_from_alkis(eintraege)
            self.layer_manager.refresh_all_layers()
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Fehler beim Anlegen der Pachtfläche", str(exc))
