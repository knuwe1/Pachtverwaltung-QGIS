# -*- coding: utf-8 -*-
"""Navigator-Tab „Verträge“: Suche, Status- und Dokumentfilter, kompakte Vertragsliste (sortierbar)."""

from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QAction,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pachtkern import aufgaben as au
from ..aufgabe_dialog import aufgabe_aus_auswahl_anlegen
from ..framework import BasePanel, ColumnDef, ConfigurableTable
from ..framework.actions import build_panel_toolbar, theme_icon
from ..framework.table_utils import fmt_betrag, fmt_date, fmt_num

STATUS_ICONS = {"AKTIV": "●", "ENTWURF": "○", "GEKUENDIGT": "◐", "ABGELAUFEN": "×", "RUHEND": "◌"}
LAGEPLAN, VERTRAG_SCAN, VERTRAGSTEXT = "LAGEPLAN", "VERTRAG_SCAN", "VERTRAGSTEXT"

#: Zusatzfilter: Dokumente (Issue #33) und fällige Aufgaben am Vertrag (Issue #84/#177) – Bezeichnung -> Prüffunktion je Vertrag
DOK_FILTER = [
    ("Dokumente: alle", lambda v: True),
    ("mit Dokumenten", lambda v: bool(dok_arten(v))),
    ("ohne Dokumente", lambda v: not dok_arten(v)),
    ("ohne Vertragsscan", lambda v: VERTRAG_SCAN not in dok_arten(v)),
    ("ohne Lageplan", lambda v: LAGEPLAN not in dok_arten(v)),
    ("ohne Vertragstext", lambda v: VERTRAGSTEXT not in dok_arten(v)),
    ("mit fälliger Aufgabe", lambda v: bool(v.get("aufgaben_faellig"))),
    ("Ⓚ Klone, noch zu prüfen", lambda v: bool(v.get("klon_pruefen"))),
]
#: Kennzeichen kopierter, noch nicht geprüfter Verträge vor der Vertragsnummer
KLON = "Ⓚ "


def dok_arten(v: dict) -> set[str]:
    return {d["art"] for d in (v.get("dokumente") or [])}


def dok_symbole(v: dict) -> str:
    """Kompakte Kennzeichnung der aktiven Dokumente, z. B. „🗺 📄“ (Symbol aus pacht.dokument_art)."""
    return " ".join((d.get("symbol") or d["art"][:2]) + (f"×{d['anzahl']}" if d["art"] != LAGEPLAN and d["anzahl"] > 1 else "")
                    for d in (v.get("dokumente") or []))


def dok_tooltip(v: dict) -> str:
    teile = []
    for d in v.get("dokumente") or []:
        if d["art"] == LAGEPLAN:
            text = f"{d['bezeichnung']} ({d['anzahl']} Blatt, {d['erstellt_am']})"
        elif d.get("version"):
            text = f"{d['bezeichnung']}, Version {d['version']} aktiv ({d['erstellt_am']})"
        elif d.get("titel"):  # sonstige Dokumente: Bezeichnungen nennen (Issue #69)
            titel = d["titel"][:5] + (["…"] if len(d["titel"]) > 5 else [])
            text = f"{d['bezeichnung']} ({d['anzahl']}): " + "; ".join(titel)
        else:
            text = f"{d['bezeichnung']} ({d['anzahl']}, {d['erstellt_am']})"
        teile.append(f"{d.get('symbol') or ''} {text}".strip())
    return "\n".join(teile) + "\n\nDoppelklick: Dokumente anzeigen" if teile else "Keine Dokumente"


def create_status_combo(parent=None) -> QComboBox:
    """Statusfilter (Alle + Vertragsstatus); currentData() liefert den Status-Code bzw. ''."""
    cb = QComboBox(parent)
    cb.addItem("Alle", "")
    for st in STATUS_ICONS:
        cb.addItem(st.capitalize(), st)
    cb.setToolTip("Statusfilter")
    return cb


class VertraegePanel(BasePanel):
    panel_id = "vertraege"
    hilfe_id = "navigator-vertraege"
    title = "Verträge"
    tooltip = "Alle Pachtverträge suchen, filtern und auswählen"
    icon_name = "tab_vertraege"
    order = 10
    #: steuert die globale Vertragsauswahl -> immer aktuell halten
    always_refresh = True

    COLUMNS = [
        ColumnDef("nr", "Vertrag-Nr.", core=True),
        ColumnDef("paechter", "Pächter", core=True, stretch=True),
        ColumnDef("status", "Status", core=True),
        ColumnDef("dok", "Dokumente", core=True),
        ColumnDef("beginn", "Beginn"),
        ColumnDef("ende", "Ende"),
        ColumnDef("lose", "Lose", numeric=True),
        ColumnDef("ha", "Fläche (ha)", numeric=True),
        ColumnDef("eur", "Pacht/Jahr (€)", numeric=True),
        ColumnDef("az", "Aktenzeichen"),
        ColumnDef("lageplan", "Lageplan"),
        ColumnDef("scan", "Vertragsscan"),
    ]
    DOK_SPALTE = next(i for i, c in enumerate(COLUMNS) if c.key == "dok")
    NR_SPALTE = next(i for i, c in enumerate(COLUMNS) if c.key == "nr")
    PAECHTER_SPALTE = next(i for i, c in enumerate(COLUMNS) if c.key == "paechter")

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._building = False
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self.refresh)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        row = QHBoxLayout()
        self.ed_search = QLineEdit()
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setPlaceholderText("Suche: Vertrag, Pächter, Flurstück …")
        self.ed_search.setToolTip("Volltextsuche (Strg+Umschalt+F)")
        self.ed_search.textChanged.connect(lambda _t: self._search_timer.start())
        self.cb_status = create_status_combo()
        self.cb_status.currentIndexChanged.connect(self.refresh)
        self.cb_dok = QComboBox()
        for text, _ in DOK_FILTER:
            self.cb_dok.addItem(text)
        self.cb_dok.setToolTip("Filter: Verträge mit/ohne hinterlegte Dokumente, mit fälliger Aufgabe bzw. kopierte "
                               "Verträge (Ⓚ), die noch zu prüfen sind")
        self.cb_dok.currentIndexChanged.connect(self.refresh)
        row.addWidget(self.ed_search, 1)
        row.addWidget(self.cb_status)
        row.addWidget(self.cb_dok)
        lay.addLayout(row)

        # Filter auf eine Menge von Verträgen, z. B. Ergebnis der räumlichen Abfrage (Issue #168)
        self.id_filter: tuple[str, set[int]] | None = None
        self.w_id_filter = QWidget()
        fz = QHBoxLayout(self.w_id_filter)
        fz.setContentsMargins(0, 0, 0, 0)
        self.lbl_id_filter = QLabel()
        self.lbl_id_filter.setStyleSheet("background:#fef9e7; border:1px solid #f39c12; padding:2px 6px;")
        self.btn_id_filter = QPushButton("Filter aufheben")
        self.btn_id_filter.clicked.connect(lambda _c=False: self.id_filter_aufheben())
        fz.addWidget(self.lbl_id_filter, 1)
        fz.addWidget(self.btn_id_filter)
        self.w_id_filter.setVisible(False)
        lay.addWidget(self.w_id_filter)

        tb = build_panel_toolbar(ctx.actions, ["new_vertrag", "edit_vertrag", "vertrag_kopieren", "merge_vertraege", "",
                                               "zoom_vertrag"], self)
        self.act_aufgabe = QAction(theme_icon("erinnerung_neu"), "Aufgabe …", self)
        self.act_aufgabe.setToolTip("Aufgabe mit den markierten Verträgen als Liste anlegen (mehrere mit Strg/Umschalt "
                                    "markieren)")
        self.act_aufgabe.triggered.connect(lambda _c=False: self.aufgabe_aus_auswahl())
        tb.addAction(self.act_aufgabe)
        tb.widgetForAction(self.act_aufgabe).setToolButtonStyle(Qt.ToolButtonIconOnly)  # Leiste ist schon voll
        lay.addWidget(tb)

        self.table = ConfigurableTable("vertraege", self.COLUMNS, self)
        self.table.set_sortable(True)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)  # mehrere für eine Aufgabe (#177)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.setToolTip(
            "Doppelklick: Vertrag-Nr. → erste Pachtfläche in der Karte · Pächter → Tab Pächter · "
            "Dokumente → Tab Dokumente · sonst Zoom auf den Vertrag"
        )
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        lay.addWidget(self.table, 1)

        self.lbl_count = QLabel()
        self.lbl_count.setEnabled(False)
        lay.addWidget(self.lbl_count)

        ctx.search_requested.connect(self._on_search_requested)
        ctx.vertrag_filter_requested.connect(self.set_id_filter)
        ctx.show_vertrag_requested.connect(self.show_vertrag)

    # ------------------------------------------------------------------
    def focus_search(self):
        self.ed_search.setFocus()
        self.ed_search.selectAll()

    def set_data_mode(self, data_mode: bool):
        self.table.set_data_mode(data_mode)

    def refresh(self):
        if not self.ctx.connected:
            self.table.set_rows([])
            self.table.set_leer_text("Keine Datenbankverbindung – Pachtverwaltung → System → Datenbankverbindung …")
            self.lbl_count.setText("Keine Datenbankverbindung")
            return
        keep_id = (self.ctx.current_vertrag or {}).get("id")
        try:
            vertraege = self.ctx.repo.list_vertraege(
                search_text=self.ed_search.text(), status_filter=self.cb_status.currentData() or ""
            )
        except Exception as exc:  # noqa: BLE001
            self.lbl_count.setText(f"Fehler beim Laden: {exc}")
            return
        gesamt = len(vertraege)
        faellig = {}
        if getattr(self.ctx, "aufgaben", None):
            try:
                faellig = self.ctx.aufgaben.faellige_je_vertrag()
            except Exception:  # noqa: BLE001 – Aufgaben noch nicht eingerichtet (Datenbank-Update)
                faellig = {}
        klone = {}
        if getattr(self.ctx, "vertrag_kopie", None):
            try:
                klone = self.ctx.vertrag_kopie.kennzeichen()
            except Exception:  # noqa: BLE001 – Tabelle fehlt noch (Datenbank-Update)
                klone = {}
        for v in vertraege:
            v["aufgaben_faellig"] = faellig.get(v["id"], 0)
            k = klone.get(v["id"])
            v["klon_pruefen"] = bool(k and k["pruefen"])
            v["kopiert_aus"] = k["ursprung_nummer"] if k else None
        pruef = DOK_FILTER[max(0, self.cb_dok.currentIndex())][1]
        vertraege = [v for v in vertraege if pruef(v)]
        if self.id_filter is not None:
            vertraege = [v for v in vertraege if v["id"] in self.id_filter[1]]

        rows = []
        for v in vertraege:
            rows.append(
                [
                    (KLON if v["klon_pruefen"] else "") + v["vertragsnummer"] + ("  ⚠" if v["hat_fortfuehrung"] else "")
                    + ("  🔔" if v["aufgaben_faellig"] else ""),
                    v["paechter_name"],
                    f"{STATUS_ICONS.get(v['status'], '')} {v['status'].capitalize()}",
                    dok_symbole(v),
                    fmt_date(v["pachtbeginn"]),
                    fmt_date(v["pachtende"]) or "unbefristet",
                    v["anzahl_lose"],
                    fmt_num(v["gesamt_flaeche_ha"], 2),
                    fmt_betrag(v["jahrespacht_eur"], 2),
                    v.get("aktenzeichen") or "",
                    "✔" if LAGEPLAN in dok_arten(v) else "–",
                    "✔" if VERTRAG_SCAN in dok_arten(v) else "–",
                ]
            )
        if gesamt == 0 and not self.ed_search.text().strip() and not self.cb_status.currentData():
            self.table.set_leer_text("Noch keine Verträge. „Neu“ legt einen Vertrag an; einen Bestand übernehmen "
                                     "Sie mit „Import aus Excel/ODS/CSV“.")
        elif self.id_filter is not None:
            self.table.set_leer_text(f"Kein Vertrag aus „{self.id_filter[0]}“ passt zu Suche und Filter.")
        else:
            self.table.set_leer_text("Kein Vertrag passt zu Suche und Filter.")
        self._building = True
        self.table.set_rows(rows, payloads=vertraege, highlight=lambda i: vertraege[i]["hat_fortfuehrung"])
        for r in range(self.table.rowCount()):
            item = self.table.item(r, self.DOK_SPALTE)
            v = self.table.item(r, 0).data(Qt.UserRole)
            if item and v:
                item.setToolTip(dok_tooltip(v))
                item.setTextAlignment(Qt.AlignCenter)
            nr = self.table.item(r, self.NR_SPALTE)
            tipps = []
            if v and v.get("klon_pruefen"):
                tipps.append(f"Ⓚ Kopie von {v.get('kopiert_aus') or '–'}, noch zu prüfen – „Klon geprüft“ im "
                             "Kontextmenü entfernt das Kennzeichen")
            elif v and v.get("kopiert_aus"):
                tipps.append(f"Kopie von {v['kopiert_aus']}")
            if v and v.get("aufgaben_faellig"):
                n = v["aufgaben_faellig"]
                tipps.append(f"🔔 {n} Aufgabe{'n' if n > 1 else ''} fällig – Tab Aufgaben")
            if nr and tipps:
                nr.setToolTip("\n".join(tipps))
        self._building = False
        eingeschraenkt = bool(self.ed_search.text().strip() or self.cb_status.currentData()
                              or self.cb_dok.currentIndex() > 0 or self.id_filter is not None)
        karte = ""
        lm = getattr(self.ctx, "layer_manager", None)
        if lm is not None:  # Karte folgt der Liste: nur Pachtflächen der gezeigten Verträge
            lm.set_vertrag_filter([v["id"] for v in vertraege] if eingeschraenkt else None)
            karte = " · Karte: nur diese Verträge" if eingeschraenkt else ""
        self.lbl_count.setText(f"{len(vertraege)} Verträge" + (f" (von {gesamt})" if len(vertraege) != gesamt else "")
                               + karte)

        row = self.table.find_row(lambda d: d and d.get("id") == keep_id) if keep_id else -1
        if row < 0 and vertraege:
            row = 0
        if row >= 0:
            self.table.select_and_show(row)
        else:
            self.ctx.set_vertrag(None)

    def _on_double_click(self, index):
        v = self.table.selected_payload()
        spalte = index.column()
        if spalte == self.DOK_SPALTE:
            self.ctx.detail_panel_requested.emit("dokumente")
        elif spalte == self.PAECHTER_SPALTE and v:
            self.ctx.partei_requested.emit(int(v["paechter_id"]))
        elif spalte == self.NR_SPALTE and v:
            self.zeige_erste_flaeche(v)
        else:
            self.ctx.actions.trigger("zoom_vertrag")

    def zeige_erste_flaeche(self, v: dict):
        """Erste aktive Pachtfläche des Vertrags in der Karte auswählen und zeigen (Issue #78)."""
        try:
            flaechen = [f for f in self.ctx.repo.list_flaechen_for_vertrag(v["id"]) if f.get("aktiv", True)]
        except Exception:  # noqa: BLE001
            flaechen = []
        if not flaechen:
            self.ctx.actions.trigger("zoom_vertrag")
            self.ctx.message("Vertrag", f"{v['vertragsnummer']}: keine aktive Pachtfläche – Zoom auf den Vertrag.")
            return
        erste = flaechen[0]["pacht_flaeche_id"]
        self.ctx.set_vertrag(v, preferred_flaeche_id=erste)  # Tab Pachtflächen markiert dieses Los
        self.ctx.layer_manager.zoom_to_pacht_flaeche(erste)
        self.ctx.detail_panel_requested.emit("flaechen")

    def _on_selection(self):
        if self._building:
            return
        self.ctx.set_vertrag(self.table.selected_payload())

    def set_id_filter(self, ids, bezeichnung: str):
        """Nur diese Verträge zeigen (z. B. Ergebnis der räumlichen Abfrage); Hinweiszeile mit „Filter aufheben“."""
        ids = {int(i) for i in ids}
        self.id_filter = (bezeichnung, ids)
        self.lbl_id_filter.setText(f"Gefiltert: {bezeichnung} – {len(ids)} Vertrag/Verträge")
        self.w_id_filter.setVisible(True)
        self.refresh()

    def id_filter_aufheben(self):
        self.id_filter = None
        self.w_id_filter.setVisible(False)
        self.refresh()

    def suche_leeren(self):
        if self.ed_search.text():
            self.ed_search.clear()

    def auswahl_aufheben(self):
        # nur die Markierung – der gewählte Vertrag und die Vertragsdetails bleiben (Issue #102)
        self._building = True
        try:
            super().auswahl_aufheben()
        finally:
            self._building = False

    def _on_context_menu(self, pos):
        if self.table.itemAt(pos) is None:
            return
        menu = QMenu(self)
        for aid in ["edit_vertrag", "zoom_vertrag", None, "add_flaeche", None, "new_vertrag", "vertrag_kopieren", None,
                    "vertrag_loeschen"]:
            if aid is None:
                menu.addSeparator()
            elif self.ctx.actions.get(aid):
                menu.addAction(self.ctx.actions.get(aid))
        klone = [v for v in self.table.selected_payloads() if v and v.get("klon_pruefen")]
        if klone:
            ids = [int(v["id"]) for v in klone]
            menu.addAction(f"Klon geprüft – Ⓚ bei {len(klone)} Vertrag/Verträgen entfernen",
                           lambda: self.klon_geprueft(ids))
        menu.addSeparator()
        n = len(self.table.selected_payloads())
        menu.addAction(theme_icon("erinnerung_neu"), f"Aufgabe für {n} markierte(n) Vertrag/Verträge …",
                       lambda: self.aufgabe_aus_auswahl())
        menu.exec_(self.table.viewport().mapToGlobal(pos))

    def klon_geprueft(self, ids: list[int] | None = None) -> int:
        """Kennzeichen „Klon – noch zu prüfen“ entfernen (ohne `ids`: alle markierten Klone)."""
        if ids is None:
            ids = [int(v["id"]) for v in self.table.selected_payloads() if v and v.get("klon_pruefen")]
        n = self.ctx.vertrag_kopie.pruefung_abschliessen(ids, au.anmeldename())
        if n:
            self.ctx.message("Klon geprüft", f"Kennzeichen Ⓚ bei {n} Vertrag/Verträgen entfernt.", "success")
            self.ctx.data_changed.emit()
        return n

    def aufgabe_aus_auswahl(self):
        """Aufgabe mit den markierten Verträgen als Liste (Issue #177)."""
        ids = [int(v["id"]) for v in self.table.selected_payloads() if v]
        nr = ", ".join(v["vertragsnummer"] for v in self.table.selected_payloads()[:3] if v)
        aufgabe_aus_auswahl_anlegen(self, self.ctx, au.VERTRAG, ids,
                                    titel="" if len(ids) != 1 else f"Vertrag {nr} prüfen")

    def _on_search_requested(self, text: str):
        for cb in (self.cb_status, self.cb_dok):
            cb.blockSignals(True)
            cb.setCurrentIndex(0)
            cb.blockSignals(False)
        self.ed_search.setText(text)
        self._search_timer.stop()
        self.refresh()

    def show_vertrag(self, vertrag_id: int, pacht_flaeche_id=None):
        """Vertrag auswählen; blendet ihn verdeckende Filter automatisch aus (Issue #7 AC 5)."""
        pred = lambda d: d and int(d.get("id", -1)) == int(vertrag_id)  # noqa: E731
        row = self.table.find_row(pred)
        if row < 0:
            for w in (self.ed_search, self.cb_status, self.cb_dok):
                w.blockSignals(True)
            self.ed_search.clear()
            self.cb_status.setCurrentIndex(0)
            self.cb_dok.setCurrentIndex(0)
            for w in (self.ed_search, self.cb_status, self.cb_dok):
                w.blockSignals(False)
            if self.id_filter is not None and int(vertrag_id) not in self.id_filter[1]:
                self.id_filter = None
                self.w_id_filter.setVisible(False)
            self.refresh()
            row = self.table.find_row(pred)
        if row < 0:
            return
        self._building = True
        self.table.select_and_show(row)
        self._building = False
        self.ctx.set_vertrag(self.table.selected_payload(), preferred_flaeche_id=pacht_flaeche_id)
