# -*- coding: utf-8 -*-
"""
Navigator-Tab „Aufgaben“: zentrale Arbeitsliste (Fortführungen, fällige Aufgaben – Issue #177, früher Erinnerungen #84,
doppelt verpachtete Flurstücke – Issue #135, auslaufende Verträge) und aktive Verträge ohne Vertragsscan als Arbeitsliste für die Digitalisierung (Issue #33).
"""

import datetime

from qgis.PyQt.QtWidgets import QLabel, QVBoxLayout, QWidget

from ..framework import BasePanel, ColumnDef, ConfigurableTable
from ..aufgaben_liste import ABGESCHLOSSEN, FAELLIG, LAUFEND, AufgabenListe
from ..framework.actions import build_panel_toolbar
from ..framework.collapsible import CollapsibleSection
from ..framework.table_utils import fmt_date, fmt_num

AUSLAUF_TAGE = 180


class AufgabenPanel(BasePanel):
    panel_id = "aufgaben"
    hilfe_id = "navigator-aufgaben"
    title = "Aufgaben"
    tooltip = "Fällige Aufgaben, offene ALKIS-Fortführungen, auslaufende Verträge und Verträge ohne Vertragsscan"
    icon_name = "tab_aufgaben"
    order = 40
    #: auch im Hintergrund aktualisieren, damit Badge/Statuszeile stimmen
    always_refresh = True

    F_COLUMNS = [
        ColumnDef("nr", "Vertrag-Nr.", core=True),
        ColumnDef("flst", "Flurstück (alt)", core=True, stretch=True),
        ColumnDef("los", "Pachtlos"),
        ColumnDef("paechter", "Pächter"),
        ColumnDef("datum", "Untergegangen am"),
        ColumnDef("nachf", "Nachfolger"),
    ]
    A_COLUMNS = [
        ColumnDef("nr", "Vertrag-Nr.", core=True),
        ColumnDef("ende", "Ende", core=True),
        ColumnDef("paechter", "Pächter"),
        ColumnDef("tage", "Resttage", numeric=True),
    ]
    D_COLUMNS = [
        ColumnDef("flst", "Flurstück", core=True),
        ColumnDef("vertraege", "Verträge", core=True, stretch=True),
        ColumnDef("ha", "doppelt (ha)", core=True, numeric=True),
    ]
    S_COLUMNS = [
        ColumnDef("nr", "Vertrag-Nr.", core=True),
        ColumnDef("paechter", "Pächter", core=True, stretch=True),
        ColumnDef("beginn", "Beginn"),
        ColumnDef("az", "Aktenzeichen"),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)

        self.lbl_empty = QLabel("✓ Keine dringenden Aufgaben.")
        lay.addWidget(self.lbl_empty)

        self.tbl_f = ConfigurableTable("aufgaben_fortfuehrung", self.F_COLUMNS, self)
        self.tbl_f.set_sortable(True)
        self.tbl_f.doubleClicked.connect(lambda _i: self._open(self.tbl_f, "vertrag_id", "pacht_flaeche_id"))

        wf = QWidget()
        lf = QVBoxLayout(wf)
        lf.setContentsMargins(0, 0, 0, 0)
        lf.addWidget(build_panel_toolbar(ctx.actions, ["fortfuehrung"], self))
        lf.addWidget(self.tbl_f)
        self.sec_f = CollapsibleSection("aufgaben_fortfuehrung", "ALKIS-Fortführungen", wf, expanded=True)
        lay.addWidget(self.sec_f, 1)

        # Aufgaben (Issue #177, früher Erinnerungen #84): fällige bzw. gefilterte Liste
        self.aufgaben = AufgabenListe(ctx, self, oeffnen=self._vertrag_der_aufgabe)
        self.aufgaben.geaendert.connect(ctx.data_changed.emit)
        self.tbl_e = self.aufgaben.tbl
        we = self.aufgaben
        self.sec_e = CollapsibleSection("aufgaben_faellig", "Aufgaben", we, expanded=True)
        lay.addWidget(self.sec_e, 1)

        # Doppelt verpachtete Flurstücke (Issue #135): mit „Flurstück aufteilen“ auflösen
        self.tbl_d = ConfigurableTable("aufgaben_doppelverpachtung", self.D_COLUMNS, self)
        self.tbl_d.set_sortable(True)
        self.tbl_d.setToolTip("Doppelklick oder „Aufteilen“: das Flurstück in Teile zerlegen und jedes Teil genau "
                              "einem Pachtlos zuordnen")
        self.tbl_d.doubleClicked.connect(lambda _i: self._aufteilen())
        wd = QWidget()
        ld = QVBoxLayout(wd)
        ld.setContentsMargins(0, 0, 0, 0)
        ld.addWidget(build_panel_toolbar(ctx.actions, ["flurstueck_aufteilen"], self))
        ld.addWidget(self.tbl_d)
        self.sec_d = CollapsibleSection("aufgaben_doppelverpachtung", "Doppelt verpachtete Flurstücke", wd, expanded=True)
        lay.addWidget(self.sec_d, 1)

        self.tbl_a = ConfigurableTable("aufgaben_auslauf", self.A_COLUMNS, self)
        self.tbl_a.set_sortable(True)
        self.tbl_a.doubleClicked.connect(lambda _i: self._open(self.tbl_a, "id", None))
        self.sec_a = CollapsibleSection(
            "aufgaben_auslauf", f"Auslaufende Verträge (≤ {AUSLAUF_TAGE} Tage)", self.tbl_a, expanded=True
        )
        lay.addWidget(self.sec_a, 1)

        self.tbl_s = ConfigurableTable("aufgaben_ohne_scan", self.S_COLUMNS, self)
        self.tbl_s.set_sortable(True)
        self.tbl_s.doubleClicked.connect(lambda _i: self._open(self.tbl_s, "id", None, "dokumente"))
        ws = QWidget()
        ls = QVBoxLayout(ws)
        ls.setContentsMargins(0, 0, 0, 0)
        ls.addWidget(build_panel_toolbar(ctx.actions, ["vertragsscan"], self))
        ls.addWidget(self.tbl_s)
        # Arbeitsliste, keine dringende Aufgabe: standardmäßig eingeklappt und nicht im Zähler
        self.sec_s = CollapsibleSection("aufgaben_ohne_scan", "Aktive Verträge ohne Vertragsscan", ws, expanded=False)
        lay.addWidget(self.sec_s, 1)
        lay.addStretch(0)

    def set_data_mode(self, data_mode: bool):
        self.tbl_f.set_data_mode(data_mode)
        self.aufgaben.set_data_mode(data_mode)
        self.tbl_a.set_data_mode(data_mode)
        self.tbl_d.set_data_mode(data_mode)
        self.tbl_s.set_data_mode(data_mode)

    def doppelverpachtung_kandidat(self) -> str | None:
        """gml_id des markierten doppelt verpachteten Flurstücks (für „Flurstück aufteilen“)."""
        d = self.tbl_d.selected_payload()
        return d["gml_id"] if d else None

    def _aufteilen(self):
        gml = self.doppelverpachtung_kandidat()
        if gml:
            self.ctx.flurstueck_aufteilen_requested.emit(gml)

    def refresh(self):
        konflikte, auslauf, ohne_scan, erinnerungen, doppelt = [], [], [], [], []
        if self.ctx.connected:
            try:
                konflikte = self.ctx.repo.list_fortfuehrung_konflikte()
            except Exception:  # noqa: BLE001
                konflikte = []
            if getattr(self.ctx, "gliederung", None):
                try:
                    doppelt = self.ctx.gliederung.doppelverpachtungen()
                except Exception:  # noqa: BLE001 – Gliederung noch nicht eingerichtet (Datenbank-Update)
                    doppelt = []
            if getattr(self.ctx, "aufgaben", None):
                try:
                    self.ctx.aufgaben.listen_aktualisieren()  # Listen fällig gewordener Wiederholungen ermitteln
                    erinnerungen = self.ctx.aufgaben.list_faellig()  # zählen immer die fälligen
                except Exception:  # noqa: BLE001 – Aufgaben noch nicht eingerichtet (Datenbank-Update)
                    erinnerungen = []
            try:
                heute = datetime.date.today()
                for v in self.ctx.repo.list_vertraege(status_filter="AKTIV"):
                    if v.get("ist_aktuelle_version", True) and not any(
                            d["art"] == "VERTRAG_SCAN" for d in (v.get("dokumente") or [])):
                        ohne_scan.append(v)
                    ende = v.get("pachtende")
                    if ende and hasattr(ende, "toordinal"):
                        tage = (ende - heute).days
                        if tage <= AUSLAUF_TAGE:
                            auslauf.append(dict(v, rest_tage=tage))
                auslauf.sort(key=lambda v: v["rest_tage"])
            except Exception:  # noqa: BLE001
                auslauf, ohne_scan = [], []

        self.tbl_f.set_rows(
            [
                [
                    k["vertragsnummer"],
                    f"Flur {k['flurnummer']} / {k['alt_flurstueck_nr']}",
                    k["los_bezeichnung"],
                    k["paechter_name"],
                    fmt_date(k["alkis_untergegangen_am"]),
                    k.get("vorgeschlagene_nachfolger") or "",
                ]
                for k in konflikte
            ],
            payloads=konflikte,
            highlight=lambda _i: True,
        )
        liste = self.aufgaben.refresh()
        ansicht = {FAELLIG: "fällig", LAUFEND: "laufend", ABGESCHLOSSEN: "abgeschlossen"}[self.aufgaben.ansicht]
        self.sec_e.set_title(f"Aufgaben – {ansicht} ({len(liste)})")
        self.tbl_d.set_rows(
            [[f"Flur {d['flurnummer']} / {d['flurstueck_nr']}", ", ".join(d["vertraege"]),
              fmt_num(d["doppelt_m2"] / 10000, 4)] for d in doppelt],
            payloads=doppelt,
            sort_keys=[[None, None, d["doppelt_m2"]] for d in doppelt],
            highlight=lambda _i: True,
        )
        self.sec_d.set_title(f"Doppelt verpachtete Flurstücke ({len(doppelt)})")
        self.sec_d.setVisible(bool(doppelt))
        self.tbl_a.set_rows(
            [[v["vertragsnummer"], fmt_date(v["pachtende"]), v["paechter_name"], v["rest_tage"]] for v in auslauf],
            payloads=auslauf,
            highlight=lambda i: auslauf[i]["rest_tage"] < 0,
        )
        self.tbl_s.set_rows(
            [[v["vertragsnummer"], v["paechter_name"], fmt_date(v["pachtbeginn"]), v.get("aktenzeichen") or ""]
             for v in ohne_scan],
            payloads=ohne_scan,
        )
        self.sec_s.set_title(f"Aktive Verträge ohne Vertragsscan ({len(ohne_scan)})")
        self.sec_s.setVisible(bool(ohne_scan))
        self.sec_f.set_title(f"ALKIS-Fortführungen ({len(konflikte)})")
        self.sec_a.set_title(f"Auslaufende Verträge ≤ {AUSLAUF_TAGE} Tage ({len(auslauf)})")
        self.sec_f.setVisible(bool(konflikte))
        self.sec_a.setVisible(bool(auslauf))
        self.lbl_empty.setVisible(not konflikte and not auslauf and not erinnerungen and not doppelt)

        total = len(konflikte) + len(auslauf) + len(erinnerungen) + len(doppelt)
        self.badge_changed.emit(f"{self.title} ({total})" if total else self.title)
        self.ctx.tasks_count_changed.emit(len(konflikte) + len(erinnerungen) + len(doppelt))

    def _vertrag_der_aufgabe(self, a: dict):
        """Doppelklick auf eine Aufgabe am Vertrag: Vertrag mit Detail-Tab Aufgaben öffnen."""
        self.ctx.show_vertrag_requested.emit(int(a["vertrag_id"]), None)
        self.ctx.detail_panel_requested.emit("vertrag_aufgaben")

    def _open(self, table, vid_key, pf_key, detail_panel: str | None = None):
        d = table.selected_payload()
        if d:
            pf = d.get(pf_key) if pf_key else None
            self.ctx.show_vertrag_requested.emit(int(d[vid_key]), int(pf) if pf else None)
            if detail_panel:
                self.ctx.detail_panel_requested.emit(detail_panel)
