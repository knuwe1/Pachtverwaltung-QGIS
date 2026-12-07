# -*- coding: utf-8 -*-
"""Detail-Tabs zum ausgewählten Vertrag: Übersicht, Pachtflächen (+ ALKIS-Referenzen), Historie."""

from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..framework import BasePanel, ColumnDef, ConfigurableTable
from ..framework.actions import build_panel_toolbar
from ..framework.collapsible import CollapsibleSection
from ..framework.table_utils import fmt_betrag, fmt_date, fmt_num


def _val(label: QLabel, text):
    label.setText("–" if text in (None, "") else str(text))


class UebersichtPanel(BasePanel):
    panel_id = "uebersicht"
    hilfe_id = "vertragsdetails"
    title = "Übersicht"
    tooltip = "Stammdaten des Vertrags und des Pächters"
    icon_name = "tab_uebersicht"
    order = 10

    FIELDS_VERTRAG = [
        ("vertragsnummer", "Vertrag-Nr."),
        ("status", "Status"),
        ("vertragsart", "Vertragsart"),
        ("laufzeit", "Laufzeit"),
        ("kuendigung", "Kündigungsfrist"),
        ("verlaengerung", "Auto-Verlängerung"),
        ("aktenzeichen", "Aktenzeichen"),
    ]
    FIELDS_SUMMEN = [
        ("anzahl_lose", "Pachtlose"),
        ("flaeche", "Gesamtfläche"),
        ("jahrespacht", "Jahrespacht"),
        ("zahlungsweise", "Zahlungsweise"),
    ]
    FIELDS_PAECHTER = [("paechter_name", "Name"), ("paechter_nr", "Partei-Nr."), ("paechter_ort", "Ort")]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.addWidget(build_panel_toolbar(ctx.actions, ["edit_vertrag", "zoom_vertrag"], self))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        # Gruppen nebeneinander: Detail-Dock liegt unten und ist breit
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        self.labels: dict[str, QLabel] = {}
        for title, fields in (
            ("Vertrag", self.FIELDS_VERTRAG),
            ("Summen", self.FIELDS_SUMMEN),
            ("Pächter", self.FIELDS_PAECHTER),
        ):
            grp = QGroupBox(title)
            form = QFormLayout(grp)
            form.setLabelAlignment(Qt.AlignRight)
            for key, label in fields:
                lbl = QLabel("–")
                lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
                lbl.setWordWrap(True)
                self.labels[key] = lbl
                form.addRow(f"{label}:", lbl)
            row.addWidget(grp, 1)
        self.grp_notes = QGroupBox("Besondere Vereinbarungen")
        nl = QVBoxLayout(self.grp_notes)
        self.lbl_notes = QLabel()
        self.lbl_notes.setWordWrap(True)
        self.lbl_notes.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.lbl_notes.setTextInteractionFlags(Qt.TextSelectableByMouse)
        nl.addWidget(self.lbl_notes)
        row.addWidget(self.grp_notes, 1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        ctx.vertrag_selected.connect(lambda _v: self.refresh())

    def refresh(self):
        v = self.ctx.current_vertrag or {}
        L = self.labels
        _val(L["vertragsnummer"], v.get("vertragsnummer"))
        _val(L["status"], (v.get("status") or "").capitalize())
        art = v.get("vertragsart")
        if art and getattr(self.ctx, "vertragsarten", None):
            try:
                art = self.ctx.vertragsarten.bezeichnungen().get(art, art)
            except Exception:  # noqa: BLE001 – Datenbank vor dem Update: Kürzel anzeigen
                pass
        _val(L["vertragsart"], art)
        if v:
            _val(L["laufzeit"], f"{fmt_date(v.get('pachtbeginn'))} – {fmt_date(v.get('pachtende')) or 'unbefristet'}")
        else:
            _val(L["laufzeit"], None)
        k = v.get("kuendigungsfrist_monate")
        _val(L["kuendigung"], f"{k} Monate" if k else None)
        a = v.get("auto_verlaengerung_jahre")
        _val(L["verlaengerung"], f"{a} Jahr(e)" if a else ("nein" if v else None))
        _val(L["aktenzeichen"], v.get("aktenzeichen"))
        _val(L["anzahl_lose"], v.get("anzahl_lose"))
        _val(L["flaeche"], f"{fmt_num(v.get('gesamt_flaeche_ha'), 4)} ha" if v else None)
        _val(L["jahrespacht"], f"{fmt_betrag(v.get('jahrespacht_eur'))} €" if v.get("jahrespacht_eur") is not None else None)
        _val(L["zahlungsweise"], v.get("zahlungsweise"))
        _val(L["paechter_name"], v.get("paechter_name"))
        _val(L["paechter_nr"], v.get("paechter_nr"))
        _val(L["paechter_ort"], v.get("paechter_ort"))
        notes = v.get("besondere_vereinbarungen")
        self.lbl_notes.setText(notes or "–")


S_BEENDETE = "kommunal_pacht/ui/flaechen/beendete_anzeigen"


class FlaechenPanel(BasePanel):
    panel_id = "flaechen"
    hilfe_id = "pachtflaechen"
    title = "Pachtflächen"
    tooltip = "Pachtlose / Teilflächen des Vertrags und deren ALKIS-Flurstücksbezug"
    icon_name = "tab_flaechen"
    order = 20

    F_COLUMNS = [
        ColumnDef("los", "Pachtlos", core=True, stretch=True),
        ColumnDef("nutzung", "Nutzungsart", core=True),
        ColumnDef("ha", "Fläche (ha)", core=True, numeric=True),
        ColumnDef("eur", "Pachtzins (€)", core=True, numeric=True),
        ColumnDef("typ", "Typ"),
        ColumnDef("modus", "Berechnung"),
        ColumnDef("flst", "Flurstücke", core=True),
        ColumnDef("bearbeitet", "Zuletzt bearbeitet", core=True),
        ColumnDef("auflagen", "Auflagen"),
    ]
    R_COLUMNS = [
        ColumnDef("status", "Status", core=True),
        ColumnDef("flst", "Gemarkung / Flur / Flst.", core=True, stretch=True),
        ColumnDef("amtl", "Amtl. Fläche (m²)", numeric=True),
        ColumnDef("schnitt", "Pacht-Schnitt (m²)", core=True, numeric=True),
        ColumnDef("anteil", "Anteil (%)", core=True, numeric=True),
        ColumnDef("gueltig", "Gültigkeit"),
        ColumnDef("kz", "Kennzeichen"),
    ]
    #: protokollierte Bearbeitungen des gewählten Loses (Issue #72)
    B_COLUMNS = [
        ColumnDef("datum", "Datum", core=True),
        ColumnDef("bearbeiter", "Bearbeiter", core=True),
        ColumnDef("vorher", "Vorher (m²)", numeric=True),
        ColumnDef("nachher", "Nachher (m²)", numeric=True),
        ColumnDef("diff", "Differenz (m²)", core=True, numeric=True),
        ColumnDef("grund", "Grund", core=True, stretch=True),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._building = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        tb = build_panel_toolbar(ctx.actions, ["add_flaeche", "edit_flaeche", "", "flaeche_beenden",
                                               "flaeche_reaktivieren", "flaeche_loeschen", "flaeche_verschmelzen", "", "zoom_flaeche", "flurstueck_aufteilen",
                                               "aufgabe_pachtlose"], self)
        self.chk_beendete = QCheckBox("Beendete anzeigen")
        self.chk_beendete.setToolTip("Auch beendete Pachtlose anzeigen (ausgegraut, mit Beendet-Datum)")
        self.chk_beendete.setChecked(str(QSettings().value(S_BEENDETE, "false")).lower() == "true")
        self.chk_beendete.toggled.connect(self._beendete_umschalten)
        tb.addSeparator()
        tb.addWidget(self.chk_beendete)
        lay.addWidget(tb)

        split = QSplitter(Qt.Horizontal)  # Detail-Dock ist breit -> nebeneinander
        self.tbl = ConfigurableTable("flaechen", self.F_COLUMNS, self)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)  # mehrere Lose beenden/löschen (#75)
        self.tbl.itemSelectionChanged.connect(self._on_selection)
        self.tbl.doubleClicked.connect(lambda _i: ctx.actions.trigger("zoom_flaeche"))
        split.addWidget(self.tbl)

        self.tbl_refs = ConfigurableTable("flaechen_refs", self.R_COLUMNS, self)
        self.sec_refs = CollapsibleSection(
            "flaechen_refs", "ALKIS-Flurstücksbezug & Historie", self.tbl_refs, expanded=True
        )
        self.tbl_bearb = ConfigurableTable("flaechen_bearbeitungen", self.B_COLUMNS, self)
        self.tbl_bearb.setToolTip("Protokollierte Änderungen des Umrisses – auch mit den QGIS-Werkzeugen (Tab Historie)")
        for t in (self.tbl_refs, self.tbl_bearb):
            t.setMinimumHeight(48)  # zwei Abschnitte übereinander: die Detailleiste soll dadurch nicht höher werden
        self.sec_bearb = CollapsibleSection("flaechen_bearbeitungen", "Bearbeitungen", self.tbl_bearb, expanded=True)
        rechts = QWidget()
        self._rechts_lay = QVBoxLayout(rechts)
        self._rechts_lay.setContentsMargins(0, 0, 0, 0)
        self._rechts_lay.addWidget(self.sec_refs, 2)
        self._rechts_lay.addWidget(self.sec_bearb, 0)
        split.addWidget(rechts)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([600, 400])
        lay.addWidget(split, 1)

        ctx.vertrag_selected.connect(lambda _v: self.refresh())

    def set_data_mode(self, data_mode: bool):
        self.tbl.set_data_mode(data_mode)
        self.tbl_refs.set_data_mode(data_mode)
        self.tbl_bearb.set_data_mode(data_mode)

    def _beendete_umschalten(self, checked: bool):
        QSettings().setValue(S_BEENDETE, checked)
        self.refresh()

    @staticmethod
    def _los_text(f: dict) -> str:
        text = f["los_bezeichnung"] + ("  ⚠" if f["hat_alkis_fortfuehrung"] and f.get("aktiv", True) else "")
        if not f.get("aktiv", True):
            text += f"  (beendet {fmt_date(f.get('beendet_am'))})".replace(" )", ")")
        return text

    def refresh(self):
        # berechneter Pachtzins nur, wenn in den Stammdaten eingestellt (Issue #91)
        self.tbl.set_ausgeblendet(set() if self.ctx.pachtzins_berechnet else {"eur"})
        v = self.ctx.current_vertrag
        flaechen = []
        if v and self.ctx.connected:
            try:
                flaechen = self.ctx.repo.list_flaechen_for_vertrag(v["id"])
            except Exception:  # noqa: BLE001
                flaechen = []
        beendete = sum(1 for f in flaechen if not f.get("aktiv", True))
        if not self.chk_beendete.isChecked():
            flaechen = [f for f in flaechen if f.get("aktiv", True)]
        self.chk_beendete.setText(f"Beendete anzeigen ({beendete})" if beendete else "Beendete anzeigen")
        if not v:
            self.tbl.set_leer_text("Kein Vertrag ausgewählt.")
        elif beendete and not flaechen:
            self.tbl.set_leer_text("Alle Pachtflächen sind beendet – „Beendete anzeigen“ blendet sie ein.")
        else:
            self.tbl.set_leer_text("Noch keine Pachtfläche. „Fläche hinzufügen“ übernimmt ganze Flurstücke "
                                   "oder schneidet eine Teilfläche ab.")
        rows = [
            [
                self._los_text(f),
                f["nutzungsart_bezeichnung"] or f["nutzungsart_code"],
                fmt_num(f["flaeche_gis_ha"], 4),
                fmt_num(f["pachtzins_berechnet_eur"]),
                "Teilfläche" if f["ist_teilflaeche"] else "Vollfläche",
                f.get("berechnungsmodus"),
                f["betroffene_flurstuecke"],
                f"✎ {fmt_date(f['zuletzt_bearbeitet'])}" if f.get("zuletzt_bearbeitet") else "",
                f.get("auflagen") or "",
            ]
            for f in flaechen
        ]
        self._building = True
        self.tbl.set_rows(rows, payloads=flaechen,
                          highlight=lambda i: flaechen[i]["hat_alkis_fortfuehrung"] and flaechen[i].get("aktiv", True),
                          dim=lambda i: not flaechen[i].get("aktiv", True))
        self._building = False

        pref = getattr(self.ctx, "preferred_flaeche_id", None)
        row = self.tbl.find_row(lambda d: d and d.get("pacht_flaeche_id") == pref) if pref else -1
        if row < 0 and flaechen:
            row = 0
        if row >= 0:
            self.tbl.select_and_show(row)
        else:
            self.ctx.set_flaeche(None)
            self._fill_refs(None)
            self._fill_bearbeitungen(None)

    def _on_selection(self):
        if self._building:
            return
        f = self.tbl.selected_payload()
        markiert = self.tbl.selected_payloads()
        self.ctx.set_flaeche(f if f in markiert else (markiert[0] if markiert else None), markiert)
        self._fill_refs(self.ctx.current_flaeche)
        self._fill_bearbeitungen(self.ctx.current_flaeche)

    def _fill_bearbeitungen(self, f):
        eintraege = []
        dienst = getattr(self.ctx, "flaechen_protokoll", None)
        if f and dienst and self.ctx.connected:
            try:
                eintraege = dienst.list_bearbeitungen(f["pacht_flaeche_id"])
            except Exception:  # noqa: BLE001 – Protokoll noch nicht eingerichtet (make db-update)
                eintraege = []
        self.tbl_bearb.set_rows(
            [
                [
                    e["ausgefuehrt_am"].strftime("%d.%m.%Y %H:%M") if e["ausgefuehrt_am"] else "",
                    e["bearbeiter"],
                    fmt_num(e["alt_flaeche_m2"], 1),
                    fmt_num(e["neu_flaeche_m2"], 1),
                    fmt_num(e["differenz_flaeche_m2"], 1),
                    e["bemerkung"],
                ]
                for e in eintraege
            ],
            payloads=eintraege,
        )
        self.sec_bearb.set_title(f"Bearbeitungen ({len(eintraege)})" if eintraege else "Bearbeitungen – keine")
        # leere Tabelle ausblenden: der Flurstücksbezug darüber bekommt den Platz
        self.tbl_bearb.setVisible(bool(eintraege) and self.sec_bearb.is_expanded())
        self._rechts_lay.setStretchFactor(self.sec_bearb, 1 if eintraege else 0)

    def _fill_refs(self, f):
        refs = []
        if f and self.ctx.connected:
            try:
                refs = self.ctx.repo.list_flurstueck_refs_for_flaeche(f["pacht_flaeche_id"])
            except Exception:  # noqa: BLE001
                refs = []
        rows = []
        for r in refs:
            status = r["status_zuordnung"]
            if status == "AKTIV" and r["alkis_endet"]:
                status = "UNTERGEGANGEN"
            rows.append(
                [
                    status,
                    f"Gem. {r['gemarkungsnummer']}, Flur {r['flurnummer']}, Flst. {r['flurstueck_nr']}",
                    fmt_num(r["flaeche_alkis_amtlich_m2"], 1),
                    fmt_num(r["flaeche_schnitt_gis_m2"], 1),
                    fmt_num(r["anteil_prozent"], 1),
                    f"{fmt_date(r['gueltig_von'])} – {fmt_date(r['gueltig_bis']) or 'heute'}",
                    r.get("flurstueckskennzeichen"),
                ]
            )
        self.tbl_refs.set_rows(
            rows,
            payloads=refs,
            highlight=lambda i: refs[i]["status_zuordnung"] == "AKTIV" and bool(refs[i]["alkis_endet"]),
            dim=lambda i: refs[i]["status_zuordnung"] != "AKTIV",
        )
        los = f["los_bezeichnung"] if f else ""
        self.sec_refs.set_title(f"ALKIS-Flurstücksbezug ({len(refs)})" + (f" – {los}" if los else ""))


#: lesbare Ereignisarten im Revisions-Log
EREIGNISSE = {
    "KATASTER_FORTFUEHRUNG": "Katasterfortführung",
    "NACHTRAG_FLAECHEN_AENDERUNG": "Nachtrag (Flächen)",
    "TEILFLAECHE_ZUSCHNITT": "Fläche bearbeitet",
    "VERTRAG_ZUSAMMENFUEHRUNG": "Vertrag zusammengeführt",
    "PACHTFLAECHE_BEENDET": "Pachtfläche beendet",
    "PACHTFLAECHE_REAKTIVIERT": "Pachtfläche wieder aktiviert",
    "PACHTFLAECHE_GELOESCHT": "Pachtfläche gelöscht",
    "ANGABEN_GEAENDERT": "Angaben geändert",
    "VERTRAG_GEWECHSELT": "Vertrag gewechselt",
    "WEITERVERPACHTET": "Weiterverpachtet",
}


class HistoriePanel(BasePanel):
    panel_id = "historie"
    hilfe_id = "vertragsdetails"
    title = "Historie"
    tooltip = "Protokoll der Katasterfortführungen und Flächenänderungen dieses Vertrags"
    icon_name = "tab_historie"
    order = 30

    COLUMNS = [
        ColumnDef("datum", "Datum", core=True),
        ColumnDef("typ", "Ereignis", core=True),
        ColumnDef("los", "Pachtlos", core=True, stretch=True),
        ColumnDef("alt", "Alt"),
        ColumnDef("neu", "Neu"),
        ColumnDef("diff", "Differenz (m²)", numeric=True),
        ColumnDef("bearb", "Bearbeiter"),
        ColumnDef("bem", "Bemerkung", core=True, stretch=True),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.lbl = QLabel()
        self.lbl.setEnabled(False)
        lay.addWidget(self.lbl)
        self.tbl = ConfigurableTable("historie", self.COLUMNS, self)
        lay.addWidget(self.tbl, 1)
        ctx.vertrag_selected.connect(lambda _v: self.refresh())

    def set_data_mode(self, data_mode: bool):
        self.tbl.set_data_mode(data_mode)

    def refresh(self):
        v = self.ctx.current_vertrag
        hist = []
        if v and self.ctx.connected:
            try:
                hist = self.ctx.repo.list_fortfuehrung_historie(v["id"])
            except Exception:  # noqa: BLE001
                hist = []
        self.tbl.set_leer_text(
            "Noch keine Einträge – hier erscheinen Flächenänderungen, Beenden und Löschen, Vertragswechsel "
            "und Katasterfortführungen." if v else "Kein Vertrag ausgewählt.")
        self.tbl.set_rows(
            [
                [
                    h["ausgefuehrt_am_fmt"],
                    EREIGNISSE.get(h["ereignis_typ"], h["ereignis_typ"]),
                    h["los_bezeichnung"],
                    h["alt_flurstuecke_text"],
                    h["neu_flurstuecke_text"],
                    fmt_num(h["differenz_flaeche_m2"], 1),
                    h["bearbeiter"],
                    h["bemerkung"],
                ]
                for h in hist
            ],
            payloads=hist,
        )
        self.lbl.setText(f"{len(hist)} Einträge" if hist else "Keine Fortführungen oder Flächenänderungen protokolliert.")
        self.badge_changed.emit(f"{self.title} ({len(hist)})" if hist else self.title)

