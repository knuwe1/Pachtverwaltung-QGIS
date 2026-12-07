# -*- coding: utf-8 -*-
"""
Navigator-Tab „Pächter“: Pächterliste, zugehörige Verträge (Statusfilter) und Flächenkennzahlen.
Die Verträge stehen in einer aufklappbaren Baumtabelle; unter jedem Vertrag seine Flurstücke.
"""

import re

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QAction,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pachtkern import aufgaben as au
from pachtkern.kennzahlen import nutzungsart_summen
from ..aufgabe_dialog import aufgabe_aus_auswahl_anlegen
from ..framework import BasePanel, ColumnDef, ConfigurableTable
from ..framework.actions import build_panel_toolbar, theme_icon
from ..framework.table_utils import fmt_betrag, fmt_num, zeichne_leer_text
from .vertraege_panel import create_status_combo


#: Sortierschlüssel je Spalte (Qt.UserRole + 1)
SORT_ROLLE = Qt.UserRole + 1


def _natuerlich(text: str) -> tuple:
    """Natürliche Sortierung: „Flst. 9“ vor „Flst. 10“, „255/2“ vor „255/10“."""
    return tuple(int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text or ""))


class _BaumZeile(QTreeWidgetItem):
    """Zeile der Vertragsbaumtabelle; sortiert nach hinterlegtem Schlüssel bzw. natürlich nach dem Text."""

    def __lt__(self, other):
        spalte = self.treeWidget().sortColumn() if self.treeWidget() else 0
        a, b = self.data(spalte, SORT_ROLLE), other.data(spalte, SORT_ROLLE)
        if a is not None and b is not None:
            return a < b
        return _natuerlich(self.text(spalte)) < _natuerlich(other.text(spalte))


class VertragsBaum(QTreeWidget):
    """Verträge eines Pächters mit ihren Flurstücken als Unterzeilen (pivot-ähnlich), sortierbar."""

    def __init__(self, columns: list[ColumnDef], parent=None):
        super().__init__(parent)
        self.columns = columns
        self.setColumnCount(len(columns))
        self.setHeaderLabels([c.title for c in columns])
        self.setRootIsDecorated(True)
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSortingEnabled(True)
        self.sortByColumn(0, Qt.AscendingOrder)
        kopf = self.header()
        kopf.setStretchLastSection(False)
        kopf.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, len(columns)):
            kopf.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        for i, c in enumerate(columns):
            if c.numeric:
                self.headerItem().setTextAlignment(i, Qt.AlignRight | Qt.AlignVCenter)
        self._leer_text = ""

    def set_leer_text(self, text: str) -> None:
        if text != self._leer_text:
            self._leer_text = text
            self.viewport().update()

    def leer_text(self) -> str:
        return self._leer_text

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.topLevelItemCount() == 0:
            zeichne_leer_text(self, self._leer_text)

    def set_data_mode(self, data_mode: bool):
        # im Kartenmodus nur die Kernspalten (wie ConfigurableTable)
        for i, c in enumerate(self.columns):
            self.setColumnHidden(i, not (c.core or data_mode))

    def vertraege_setzen(self, vertraege: list[dict], zeilen: list[list], flurstuecke: dict[int, list[dict]],
                         sortier_schluessel: list[list], hervorheben=None):
        self.setSortingEnabled(False)
        self.clear()
        warn = QBrush(QColor(231, 76, 60, 60))
        grau = QBrush(QColor(90, 90, 90))
        for i, (v, werte) in enumerate(zip(vertraege, zeilen)):
            zeile = _BaumZeile(self, ["" if w is None else str(w) for w in werte])
            zeile.setData(0, Qt.UserRole, v)
            for spalte, schluessel in enumerate(sortier_schluessel[i]):
                if schluessel is not None:
                    zeile.setData(spalte, SORT_ROLLE, schluessel)
            for spalte, c in enumerate(self.columns):
                if c.numeric:
                    zeile.setTextAlignment(spalte, Qt.AlignRight | Qt.AlignVCenter)
            if hervorheben and hervorheben(i):
                for spalte in range(self.columnCount()):
                    zeile.setBackground(spalte, warn)
                f = QFont(zeile.font(0))
                f.setBold(True)
                zeile.setFont(0, f)
            for fs in flurstuecke.get(v["id"], []):
                kind = _BaumZeile(zeile, [f"Flst. {fs['nummer']}"] + [""] * (self.columnCount() - 1))
                kind.setData(0, Qt.UserRole, v)  # Doppelklick öffnet den Vertrag
                kind.setToolTip(0, f"Gemarkung {fs['gemarkungsnummer']}, Flur {fs['flurnummer']}, "
                                   f"Flurstück {fs['nummer']}")
                kind.setForeground(0, grau)
            zeile.setToolTip(0, f"{zeile.childCount()} Flurstück(e) – Pfeil klappt auf bzw. zu")
        self.setSortingEnabled(True)
        self.expandAll()

    def vertrag_zeilen(self) -> list[QTreeWidgetItem]:
        return [self.topLevelItem(i) for i in range(self.topLevelItemCount())]

    def selected_payload(self):
        item = self.currentItem()
        return item.data(0, Qt.UserRole) if item else None


class PaechterPanel(BasePanel):
    panel_id = "paechter"
    hilfe_id = "navigator-paechter"
    title = "Pächter"
    tooltip = "Pächter (Personen, Vereine, Firmen) und deren Verträge"
    icon_name = "tab_paechter"
    order = 20

    COLUMNS = [
        ColumnDef("name", "Name / Firma", core=True, stretch=True),
        ColumnDef("ort", "Ort", core=True),
        ColumnDef("nr", "Partei-Nr."),
        ColumnDef("strasse", "Straße"),
        ColumnDef("plz", "PLZ"),
        ColumnDef("tel", "Telefon"),
        ColumnDef("mail", "E-Mail"),
        ColumnDef("bnr", "Betriebs-Nr."),
        ColumnDef("kz", "Kassenzeichen"),
    ]
    V_COLUMNS = [
        ColumnDef("nr", "Vertrag-Nr.", core=True),
        ColumnDef("status", "Status", core=True),
        ColumnDef("ha", "Fläche (ha)", core=True, numeric=True),
        ColumnDef("eur", "Pacht/Jahr (€)", numeric=True),
    ]
    K_COLUMNS = [
        ColumnDef("nutzungsart", "Nutzungsart", core=True, stretch=True),
        ColumnDef("ha", "Fläche (ha)", core=True, numeric=True),
        ColumnDef("anteil", "Anteil Kommune", core=True, numeric=True),
        ColumnDef("gesamt", "Gesamt Kommune (ha)", numeric=True),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._parteien: list[dict] = []
        self._vertraege: list[dict] = []
        self._nutzungsart_flaechen: list[dict] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        self.ed_search = QLineEdit()
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setPlaceholderText("Pächter suchen (Name, Ort, Nr.) …")
        self.ed_search.textChanged.connect(self._fill_parteien)
        self.cb_filter = QComboBox()
        for text, code in (("Aktive Pächter", "aktiv"), ("Aktive ohne Vertrag", "ohne"), ("Inaktive Pächter", "inaktiv"),
                           ("Alle Pächter", "alle")):
            self.cb_filter.addItem(text, code)
        self.cb_filter.setToolTip("Welche Pächter die Liste zeigt – inaktive erscheinen ausgegraut (Issue #259)")
        self.cb_filter.currentIndexChanged.connect(self._fill_parteien)
        suche = QHBoxLayout()
        suche.addWidget(self.ed_search, 1)
        suche.addWidget(self.cb_filter)
        lay.addLayout(suche)
        tb = build_panel_toolbar(ctx.actions, ["new_paechter"], self)
        self.act_aufgabe = QAction(theme_icon("erinnerung_neu"), "Aufgabe …", self)
        self.act_aufgabe.setToolTip("Aufgabe mit den markierten Pächtern als Liste anlegen (mehrere mit Strg/Umschalt "
                                    "markieren)")
        self.act_aufgabe.triggered.connect(lambda _c=False: self.aufgabe_aus_auswahl())
        self.act_entfernen = QAction(theme_icon("dok_loeschen"), "Löschen / deaktivieren …", self)
        self.act_entfernen.setToolTip("Markierte Pächter ohne Vertrag löschen oder deaktivieren")
        self.act_entfernen.triggered.connect(lambda _c=False: self.entfernen())
        tb.addSeparator()
        tb.addAction(self.act_aufgabe)
        tb.addAction(self.act_entfernen)
        lay.addWidget(tb)

        split = QSplitter(Qt.Vertical)
        self.tbl = ConfigurableTable("paechter", self.COLUMNS, self)
        self.tbl.set_sortable(True)
        self.tbl.itemSelectionChanged.connect(self._fill_vertraege)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)  # mehrere für eine Aufgabe (#177)
        self.tbl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tbl.customContextMenuRequested.connect(self._kontextmenue)
        split.addWidget(self.tbl)

        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.lbl_v = QLabel("<b>Verträge des Pächters</b> mit Flurstücken (Doppelklick öffnet)")
        self.cb_status = create_status_combo()
        self.cb_status.setToolTip("Statusfilter für Verträge und Kennzahlen")
        self.cb_status.currentIndexChanged.connect(self._fill_vertraege)
        head.addWidget(self.lbl_v, 1)
        head.addWidget(self.cb_status)
        ll.addLayout(head)
        self.tbl_v = VertragsBaum(self.V_COLUMNS, self)
        self.tbl_v.setToolTip("Unter jedem Vertrag seine Flurstücke · Pfeil klappt auf bzw. zu · "
                              "Doppelklick öffnet den Vertrag · Klick auf den Spaltenkopf sortiert")
        self.tbl_v.set_data_mode(False)
        # Kopf und drei Zeilen (Vertrag mit zwei Flurstücken) ohne Scrollen; ebenso die Pächterliste
        zeile = self.fontMetrics().height() + 8
        self.tbl_v.setMinimumHeight(self.tbl_v.header().sizeHint().height() + 3 * zeile + 4)
        self.tbl.setMinimumHeight(self.tbl.horizontalHeader().sizeHint().height() + 3 * zeile + 4)
        self.tbl_v.itemDoubleClicked.connect(self._open_vertrag)
        ll.addWidget(self.tbl_v)
        split.addWidget(lower)

        summen = QWidget()
        sl = QVBoxLayout(summen)
        sl.setContentsMargins(0, 0, 0, 0)
        self.lbl_k = QLabel()
        self.lbl_k.setWordWrap(True)
        self.lbl_k.setToolTip(
            "Anteil = Fläche des Pächters je Nutzungsart im Verhältnis zur Pachtfläche dieser\n"
            "Nutzungsart aller Verträge der Kommune mit gleichem Statusfilter"
        )
        sl.addWidget(self.lbl_k)
        self.tbl_k = ConfigurableTable("paechter_kennzahlen", self.K_COLUMNS, self)
        self.tbl_k.set_sortable(True)
        self.tbl_k.setSelectionMode(self.tbl_k.NoSelection)
        # Kopf + drei Nutzungsarten sollen ohne Scrollen sichtbar bleiben
        self.tbl_k.setMinimumHeight(self.tbl_k.horizontalHeader().sizeHint().height() + 3 * self.tbl_k.verticalHeader().defaultSectionSize() + 4)
        sl.addWidget(self.tbl_k)
        split.addWidget(summen)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setStretchFactor(2, 1)
        lay.addWidget(split, 1)

    def set_data_mode(self, data_mode: bool):
        self.tbl.set_data_mode(data_mode)
        self.tbl_v.set_data_mode(data_mode)
        self.tbl_k.set_data_mode(data_mode)

    def refresh(self):
        if not self.ctx.connected:
            self._parteien, self._vertraege, self._nutzungsart_flaechen = [], [], []
        else:
            try:
                self._parteien = self.ctx.repo.list_parteien(nur_aktive=False)
                self._vertraege = [v for v in self.ctx.repo.list_vertraege() if v["ist_aktuelle_version"]]
                self._nutzungsart_flaechen = self.ctx.repo.list_nutzungsart_flaechen()
            except Exception:  # noqa: BLE001
                self._parteien, self._vertraege, self._nutzungsart_flaechen = [], [], []
        self._fill_parteien()

    def suche_leeren(self):
        if self.ed_search.text():
            self.ed_search.clear()  # füllt die Liste neu

    def zeige_partei(self, partei_id: int):
        """Pächter auswählen (Suchtext leeren, falls er ihn ausblendet) – z. B. aus der Vertragsliste."""
        if not self._parteien:
            self.refresh()
        if self.ed_search.text():
            self.ed_search.clear()  # füllt die Liste neu
        row = self.tbl.find_row(lambda p: p and p.get("id") == partei_id)
        if row < 0 and self.cb_filter.currentData() != "alle":
            self.cb_filter.setCurrentIndex(self.cb_filter.findData("alle"))  # z. B. ein inaktiver Pächter
            row = self.tbl.find_row(lambda p: p and p.get("id") == partei_id)
        if row >= 0:
            self.tbl.clearSelection()
            self.tbl.select_and_show(row)

    def _fill_parteien(self):
        needle = self.ed_search.text().strip().lower()
        filt = self.cb_filter.currentData() or "aktiv"
        data = []
        for p in self._parteien:
            aktiv = p.get("aktiv", True)
            if (filt in ("aktiv", "ohne") and not aktiv) or (filt == "inaktiv" and aktiv) \
                    or (filt == "ohne" and p.get("vertraege_anzahl")):
                continue
            name = p["nachname_oder_firma"] + (f", {p['vorname']}" if p.get("vorname") else "") \
                + ("" if aktiv else " (inaktiv)")
            hay = f"{name} {p.get('ort') or ''} {p.get('partei_nr') or ''}".lower()
            if needle and needle not in hay:
                continue
            data.append((p, name))
        rows = [
            [
                name,
                p.get("ort"),
                p.get("partei_nr"),
                p.get("strasse_hausnr"),
                p.get("plz"),
                p.get("telefon"),
                p.get("email"),
                p.get("betriebsnummer_lw"),
                p.get("kassenzeichen_hkr"),
            ]
            for p, name in data
        ]
        self.tbl.set_leer_text("Kein Pächter passt zur Suche." if needle else
                               "Kein Pächter passt zum Filter." if filt != "aktiv" and self._parteien else
                               "Noch keine Pächter – „Neuer Pächter“ legt einen an." if self.ctx.connected
                               else "Keine Datenbankverbindung.")
        self.tbl.set_rows(rows, payloads=[p for p, _ in data], dim=lambda i: not data[i][0].get("aktiv", True))
        if rows:
            self.tbl.selectRow(0)
        else:
            self._fill_vertraege()

    def _kontextmenue(self, pos):
        if self.tbl.itemAt(pos) is None:
            return
        menue = QMenu(self)
        n = len(self.tbl.selected_payloads())
        menue.addAction(theme_icon("erinnerung_neu"), f"Aufgabe für {n} markierte(n) Pächter …",
                        lambda: self.aufgabe_aus_auswahl())
        p = self.tbl.selected_payload()
        if p:
            menue.addAction(theme_icon("tab_historie"), "Vorgang des Pächters …", lambda: self.vorgang_zeigen())
        menue.addAction(theme_icon("tab_paechter"), f"Pächter-Paket für {n} markierte(n) Pächter …",
                        lambda: self._paket())
        menue.addSeparator()
        menue.addAction(theme_icon("tab_paechter"), "Pächter vereinigen …" if n > 1 else "Mit anderem Pächter vereinigen …",
                        lambda: self.vereinigen())
        menue.addSeparator()
        if any(x and x.get("aktiv", True) for x in self.tbl.selected_payloads()):
            menue.addAction(theme_icon("dok_loeschen"), "Löschen / deaktivieren …", lambda: self.entfernen())
        if any(x and not x.get("aktiv", True) for x in self.tbl.selected_payloads()):
            menue.addAction(theme_icon("tab_paechter"), "Reaktivieren", lambda: self.reaktivieren())
        menue.exec_(self.tbl.viewport().mapToGlobal(pos))

    def vereinigen(self):
        """Markierte Pächter vereinigen (Issue #254) – bei einem zuerst den zweiten wählen."""
        from ..paechter_doubletten_dialog import vereinigen_starten

        ids = [int(x["id"]) for x in self.tbl.selected_payloads() if x]
        e = vereinigen_starten(self.ctx, ids, self)
        if e:
            self.refresh()
        return e

    def entfernen(self):
        """Markierte Pächter ohne Vertrag löschen oder deaktivieren (Issue #259)."""
        from ..paechter_entfernen_dialog import entfernen_starten

        ids = [int(x["id"]) for x in self.tbl.selected_payloads() if x]
        e = entfernen_starten(self.ctx, ids, self)
        if e:
            self.refresh()
        return e

    def reaktivieren(self):
        """Markierte deaktivierte Pächter wieder aktivieren (Issue #259)."""
        from ..paechter_entfernen_dialog import reaktivieren

        ids = [int(x["id"]) for x in self.tbl.selected_payloads() if x and not x.get("aktiv", True)]
        n = reaktivieren(self.ctx, ids, self)
        if n:
            self.refresh()
        return n

    def _paket(self):
        """Pächter-Pakete für die markierten Pächter (Controller-Aktion mit Vorauswahl)."""
        from ..paechter_paket_dialog import PaechterPaketDialog

        ids = [int(x["id"]) for x in self.tbl.selected_payloads() if x]
        dlg = PaechterPaketDialog(self.ctx, ids, self)
        dlg.exec_()
        return dlg

    def vorgang_zeigen(self):
        """Vorgangsakte des markierten Pächters."""
        from ..vorgang_dialog import vorgang_zeigen

        p = self.tbl.selected_payload()
        return vorgang_zeigen(self.ctx, "PAECHTER", p["id"], self) if p else None

    def aufgabe_aus_auswahl(self):
        """Aufgabe mit den markierten Pächtern als Liste (Issue #177)."""
        ids = [int(p["id"]) for p in self.tbl.selected_payloads() if p]
        aufgabe_aus_auswahl_anlegen(self, self.ctx, au.PAECHTER, ids)

    def _fill_vertraege(self):
        p = self.tbl.selected_payload()
        if not p:
            self.tbl_v.set_leer_text("Oben einen Pächter auswählen." if self.tbl.rowCount() else "")
            self.tbl_v.vertraege_setzen([], [], {}, [])
            self._fill_kennzahlen([])
            return
        status = self.cb_status.currentData() or ""
        vs = [
            v for v in self._vertraege
            if v.get("paechter_id") == p["id"] and (not status or v["status"] == status)
        ]
        self.tbl_v.set_leer_text("Keine Verträge mit diesem Status." if status else "Keine Verträge.")
        self.lbl_v.setText(f"<b>Verträge des Pächters</b> ({len(vs)}) mit Flurstücken – Doppelklick öffnet")
        try:
            flurstuecke = self.ctx.repo.flurstuecke_je_vertrag([v["id"] for v in vs]) if vs else {}
        except Exception:  # noqa: BLE001
            flurstuecke = {}
        self.tbl_v.vertraege_setzen(
            vs,
            [[v["vertragsnummer"], v["status"].capitalize(), fmt_num(v["gesamt_flaeche_ha"]),
              fmt_betrag(v["jahrespacht_eur"])] for v in vs],
            flurstuecke,
            [[_natuerlich(v["vertragsnummer"]), None, float(v["gesamt_flaeche_ha"] or 0),
              float(v["jahrespacht_eur"]) if v["jahrespacht_eur"] is not None else -1.0] for v in vs],
            hervorheben=lambda i: vs[i]["hat_fortfuehrung"],
        )
        self._fill_kennzahlen(vs)

    def _fill_kennzahlen(self, vs: list[dict]):
        status = self.cb_status.currentData() or ""
        summen = nutzungsart_summen(self._nutzungsart_flaechen, {v["id"] for v in vs}, status)
        gesamt_ha = sum(s["flaeche_ha"] for s in summen)
        pacht_eur = sum(float(v["jahrespacht_eur"] or 0) for v in vs)
        self.lbl_k.setText(
            f"<b>Kennzahlen</b> – {len(vs)} Verträge · {fmt_num(gesamt_ha)} ha · {fmt_num(pacht_eur)} € / Jahr"
        )
        self.tbl_k.set_rows(
            [
                [s["bezeichnung"], fmt_num(s["flaeche_ha"]), f"{fmt_num(s['anteil_prozent'], 1)} %", fmt_num(s["gesamt_ha"])]
                for s in summen
            ]
        )

    def _open_vertrag(self, item=None, _spalte=0):
        v = item.data(0, Qt.UserRole) if item is not None else self.tbl_v.selected_payload()
        if v:
            self.ctx.show_vertrag_requested.emit(int(v["id"]), None)

