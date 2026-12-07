# -*- coding: utf-8 -*-
"""
Navigator-Tab „Flurstücke“: Flurstückssuche (Issue #66), ALKIS-Kartenfilter, Flächenabfrage per Karte
und die Verträge zur aktuellen Auswahl – Suchergebnis bzw. selektierte ALKIS-Flurstücke, sonst die
Flurstücke des Kartenfilters, nach einem Kartenklick das Abfrageergebnis. Die Vertragstabelle ist per
Spaltenkopf sortierbar.
"""

from qgis.PyQt.QtCore import QSettings, Qt, QTimer
from qgis.PyQt.QtWidgets import QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
from qgis.core import QgsRectangle

from pachtkern import flurstueck_suche as fsu
from ...core.richtext import esc
from .. import alkis_filter_service as afs
from ..framework import BasePanel, ColumnDef, ConfigurableTable
from ..framework.actions import build_panel_toolbar
from ..framework.table_utils import fmt_num


#: Verlauf der Flurstückssuche im QGIS-Profil (letzte Suchen, neueste zuerst)
S_VERLAUF = "kommunal_pacht/flurstueck_suche_verlauf"
MAX_VERLAUF = 10


def lese_verlauf() -> list[str]:
    wert = QSettings().value(S_VERLAUF, [])
    if isinstance(wert, str):  # QSettings liefert eine einelementige Liste mitunter als Text
        wert = [wert]
    return [str(v) for v in (wert or []) if str(v).strip()]


def merke_suche(text: str) -> list[str]:
    verlauf = ([text] + [v for v in lese_verlauf() if v != text])[:MAX_VERLAUF]
    QSettings().setValue(S_VERLAUF, verlauf)
    return verlauf


def vertraege_zusammenfassen(vs: list[dict]) -> list[dict]:
    """
    Eine Zeile je Vertrag und Pächter statt je Pachtlos: Lose und Flurstücke werden zusammengefasst
    (z. B. mehrere Teilflächen desselben Vertrags auf einem Flurstück). Reihenfolge wie geliefert.
    """
    zeilen: dict[tuple, dict] = {}
    for v in vs:
        schluessel = (v.get("vertrag_id"), v.get("paechter_name"))
        z = zeilen.get(schluessel)
        if z is None:
            z = zeilen[schluessel] = dict(v, lose=[], flurstueck_liste=[])
        if v.get("los_bezeichnung") and v["los_bezeichnung"] not in z["lose"]:
            z["lose"].append(v["los_bezeichnung"])
        for f in str(v.get("flurstuecke") or "").split(", "):
            if f and f not in z["flurstueck_liste"]:
                z["flurstueck_liste"].append(f)
    for z in zeilen.values():
        z["los_bezeichnung"] = "; ".join(z["lose"])
        z["flurstuecke"] = ", ".join(z["flurstueck_liste"])
    return list(zeilen.values())


class FlurstueckePanel(BasePanel):
    panel_id = "flurstuecke"
    hilfe_id = "navigator-flurstuecke"
    title = "Flurstücke"
    tooltip = "ALKIS-Flurstücke filtern und per Kartenklick Verträge finden"
    icon_name = "tab_flurstuecke"
    order = 30

    T_COLUMNS = [
        ColumnDef("flst", "Flurstück", core=True),
        ColumnDef("gem", "Gemarkung", core=True),
        ColumnDef("flur", "Flur", numeric=True),
        ColumnDef("ha", "Fläche (ha)", numeric=True),
        ColumnDef("eig", "Eigentümer", core=True, stretch=True),
    ]

    V_COLUMNS = [
        ColumnDef("nr", "Vertrag-Nr.", core=True),
        ColumnDef("paechter", "Pächter", core=True, stretch=True),
        ColumnDef("los", "Pachtlose"),
        ColumnDef("flst", "Flurstück(e)"),
        ColumnDef("status", "Status"),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._auswahl_layer = None
        self._suche: set[str] | None = None  # gml_ids des aktiven Suchergebnisses
        self._such_quelle = ""
        self._treffer: list[dict] = []
        self._listen_hinweis = ""
        self._abgefragt_gml = None  # zuletzt per Karte abgefragtes Flurstück (für die Gliederung, Issue #90)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)  # Auswahländerungen bündeln (Rechteckauswahl feuert mehrfach)
        self._timer.timeout.connect(self._aktualisiere_vertraege)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)

        # --- Flurstückssuche (Issue #66): kompakte Zeile ohne Rahmen, damit der Tab nicht höher wird
        zeile = QHBoxLayout()
        self.cb_suche = QComboBox()
        self.cb_suche.setEditable(True)
        self.cb_suche.setInsertPolicy(QComboBox.NoInsert)
        self.cb_suche.lineEdit().setPlaceholderText("Flurstück suchen: 102/1 · Flur 3 102 · 102, 103 · Eigentümer")
        self.cb_suche.setToolTip(
            "Flurstücksnummer (auch mit Gemarkung bzw. Flur davor), Flurstückskennzeichen oder Eigentümer.\n"
            "Mehrere Nummern mit Komma, mehrere Suchbegriffe mit Semikolon trennen.\n"
            "Die Liste enthält die letzten Suchen."
        )
        self.cb_suche.lineEdit().returnPressed.connect(self.suchen)
        self.cb_suche.activated.connect(lambda _i: self.suchen())
        self.btn_suchen = QPushButton("Suchen")
        self.btn_suchen.clicked.connect(lambda: self.suchen())
        zeile.addWidget(self.cb_suche, 1)
        zeile.addWidget(self.btn_suchen)
        lay.addLayout(zeile)
        self.lbl_suche = QLabel()
        self.lbl_suche.setTextFormat(Qt.RichText)  # Werte maskiert (#449)
        self.lbl_suche.setWordWrap(True)
        self.lbl_suche.setVisible(False)
        lay.addWidget(self.lbl_suche)
        self.tbl_treffer = ConfigurableTable("flurstueck_treffer", self.T_COLUMNS, self)
        self.tbl_treffer.set_sortable(True)
        self.tbl_treffer.setMaximumHeight(160)
        self.tbl_treffer.setToolTip("Klick wählt das Flurstück aus und zoomt hin")
        self.tbl_treffer.clicked.connect(self._treffer_gewaehlt)
        self.btn_alle = QPushButton("Alle auswählen")
        self.btn_alle.clicked.connect(lambda: self._auswaehlen(self._treffer))
        lay.addWidget(self.tbl_treffer)
        lay.addWidget(self.btn_alle)
        self._trefferliste_zeigen(False)
        self._verlauf_laden()

        # --- ALKIS-Filter ---------------------------------------------------
        grp = QGroupBox("Kartenfilter (Flurstücke ausblenden)")
        gl = QVBoxLayout(grp)
        self.cb_preset = QComboBox()
        self.cb_preset.setToolTip("Gespeicherte Filtervorlage anwenden")
        self.cb_preset.activated.connect(self._on_preset_chosen)
        gl.addWidget(self.cb_preset)
        row = QHBoxLayout()
        btn_rules = QPushButton("Regeln …")
        btn_rules.setToolTip("Regel-Baukasten: Filter nach ALKIS-Attributen (UND/ODER) erstellen und speichern")
        btn_rules.clicked.connect(lambda: ctx.actions.trigger("alkis_rules"))
        self.btn_reset = QPushButton("Alle zeigen")
        self.btn_reset.clicked.connect(lambda: afs.apply_preset(ctx, None))
        btn_kopie = QPushButton("Kartenkopie …")
        btn_kopie.setToolTip("Die gefilterten Pachtflächen bzw. Flurstücke als Karte (PDF, SVG, PNG)")
        btn_kopie.clicked.connect(lambda: ctx.actions.trigger("kartenkopie"))
        row.addWidget(btn_rules)
        row.addWidget(self.btn_reset)
        row.addWidget(btn_kopie)
        row.addStretch(1)
        gl.addLayout(row)
        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        gl.addWidget(self.lbl_status)
        lay.addWidget(grp)

        # --- Abfrage per Karte ---------------------------------------------
        grp2 = QGroupBox("Verträge zu den Flurstücken (Auswahl, Filter, Kartenklick)")
        g2 = QVBoxLayout(grp2)
        g2.addWidget(build_panel_toolbar(ctx.actions, ["picker", "pick_selection", "gliederung", "flurstueck_aufteilen", "raeumliche_abfrage"], self))
        self.lbl_flst = QLabel("Noch kein Flurstück abgefragt.")
        self.lbl_flst.setTextFormat(Qt.RichText)  # Werte maskiert (#449)
        self.lbl_flst.setWordWrap(True)
        self.lbl_flst.setTextInteractionFlags(Qt.TextSelectableByMouse)
        g2.addWidget(self.lbl_flst)
        self.btn_vorgang = QPushButton("Vorgang des Flurstücks …")
        self.btn_vorgang.setToolTip("Lückenlose Dokumentation des abgefragten bzw. ausgewählten Flurstücks")
        self.btn_vorgang.clicked.connect(lambda _c=False: self.vorgang_zeigen())
        g2.addWidget(self.btn_vorgang, 0, Qt.AlignLeft)
        self.lbl_quelle = QLabel()
        self.lbl_quelle.setTextFormat(Qt.RichText)  # Werte maskiert (#449)
        self.lbl_quelle.setWordWrap(True)
        g2.addWidget(self.lbl_quelle)
        self.tbl_v = ConfigurableTable("flurstueck_vertraege", self.V_COLUMNS, self)
        self.tbl_v.set_sortable(True)
        self.tbl_v.setMinimumHeight(140)
        self.tbl_v.doubleClicked.connect(self._open_vertrag)
        self.tbl_v.setToolTip("Doppelklick öffnet den Vertrag · Klick auf den Spaltenkopf sortiert")
        g2.addWidget(self.tbl_v, 1)
        lay.addWidget(grp2, 1)

        ctx.alkis_filter_changed.connect(self.refresh)
        ctx.flurstueck_picked.connect(self._on_picked)

    def set_data_mode(self, data_mode: bool):
        self.tbl_v.set_data_mode(data_mode)

    def refresh(self):
        presets = afs.list_presets(self.ctx) if self.ctx.connected else []
        active = afs.active_preset_id(self.ctx, presets)
        self.cb_preset.blockSignals(True)
        self.cb_preset.clear()
        self.cb_preset.addItem("Alle Flurstücke (kein Filter)", None)
        sel = 0
        for p in presets:
            self.cb_preset.addItem(p["name"], p)
            if p.get("id") == active:
                sel = self.cb_preset.count() - 1
        if active == "custom":
            self.cb_preset.addItem("Benutzerdefinierter Filter [aktiv]", {"sql_subset": afs.current_sql(self.ctx)})
            sel = self.cb_preset.count() - 1
        self.cb_preset.setCurrentIndex(sel)
        self.cb_preset.blockSignals(False)

        is_active, text = afs.status_text(self.ctx)
        self.lbl_status.setText(f"<b>{esc(text)}</b>" if is_active else text)
        self.btn_reset.setEnabled(is_active)
        self._verbinde_auswahl()
        self._timer.start()

    # ------------------------------------------------------------------
    # Verträge zur Auswahl / zum Kartenfilter
    # ------------------------------------------------------------------
    def _verbinde_auswahl(self):
        """Auf Selektionsänderungen des ALKIS-Layers reagieren (Layer kann neu geladen worden sein)."""
        lm = self.ctx.layer_manager
        lyr = lm.get_layer(lm.LAYER_ALKIS_AKTUELL) if lm else None
        if lyr is self._auswahl_layer:
            return
        if self._auswahl_layer is not None:
            try:
                self._auswahl_layer.selectionChanged.disconnect(self._auswahl_geaendert)
            except (TypeError, RuntimeError):
                pass
        self._auswahl_layer = lyr
        if lyr is not None:
            lyr.selectionChanged.connect(self._auswahl_geaendert)
            lyr.willBeDeleted.connect(self._layer_entfernt)

    def _layer_entfernt(self):
        self._auswahl_layer = None

    def _auswahl_geaendert(self, *_):
        self._timer.start()

    def ausgewaehlte_gml_ids(self) -> list[str]:
        lyr = self._auswahl_layer
        if lyr is None or not lyr.selectedFeatureCount():
            return []
        idx = lyr.fields().indexOf("gml_id")
        return [f[idx] for f in lyr.selectedFeatures()] if idx >= 0 else []

    def suche_leeren(self):
        """Eingabe und Trefferliste leeren; der Suchverlauf bleibt (Issue #102)."""
        if not self.cb_suche.currentText() and self._suche is None:
            return
        self.cb_suche.setEditText("")
        self._trefferliste_zeigen(False)
        self._hinweis()
        self._suche = None
        self._timer.start()  # Verträge zur Kartenauswahl bzw. zum Filter

    def auswahl_aufheben(self):
        super().auswahl_aufheben()
        self._abgefragt_gml = None

    def vorgang_zeigen(self):
        """Vorgangsakte des abgefragten bzw. (ersten) ausgewählten Flurstücks."""
        from qgis.PyQt.QtWidgets import QMessageBox

        from ..vorgang_dialog import vorgang_zeigen

        kandidaten = self.gliederung_kandidaten()
        if not kandidaten:
            QMessageBox.information(self, "Vorgang", "Bitte zuerst ein Flurstück in der Karte abfragen oder auswählen.")
            return None
        return vorgang_zeigen(self.ctx, "FLURSTUECK", kandidaten[0], self)

    def gliederung_kandidaten(self) -> list[str]:
        """Flurstücke für „Gliederung des Flurstücks“: Kartenauswahl, sonst das zuletzt abgefragte."""
        return self.ausgewaehlte_gml_ids() or ([self._abgefragt_gml] if self._abgefragt_gml else [])

    def _aktualisiere_vertraege(self):
        if not self.ctx.connected:
            return
        gml = self.ausgewaehlte_gml_ids()
        if self._suche is not None and not set(gml) <= self._suche:
            self._suche = None  # andere Auswahl in der Karte ersetzt das Suchergebnis
        sql = afs.current_sql(self.ctx)
        try:
            if self._suche is not None:
                # auch Flurstücke, die der Kartenfilter ausblendet (dort nicht auswählbar)
                vs = self.ctx.repo.find_vertraege_fuer_flurstuecke(gml_ids=sorted(self._suche))
                quelle = self._such_quelle
            elif gml:
                vs = self.ctx.repo.find_vertraege_fuer_flurstuecke(gml_ids=gml)
                quelle = f"{len(gml)} Flurstück(e) ausgewählt"
            elif sql:
                vs = self.ctx.repo.find_vertraege_fuer_flurstuecke(sql_subset=sql)
                quelle = "Flurstücke des Kartenfilters"
            else:
                self.lbl_quelle.setText("Flurstücke in der Karte auswählen, einen Kartenfilter setzen oder ein "
                                        "Flurstück per Klick abfragen, um die zugehörigen Verträge zu sehen.")
                self.tbl_v.set_leer_text("Noch keine Flurstücke ausgewählt.")
                self._zeige_vertraege([])
                return
        except Exception as exc:  # noqa: BLE001
            self.lbl_quelle.setText(f"Verträge konnten nicht ermittelt werden: {esc(exc)}")
            return
        self.tbl_v.set_leer_text("Auf diesen Flurstücken liegt kein Vertrag.")
        anzahl = len({v["vertrag_id"] for v in vs})
        if anzahl:
            self.lbl_quelle.setText(f"<b>{anzahl} Vertrag/Verträge</b> ({len(vs)} Pachtlose) · {esc(quelle)}")
        else:
            self.lbl_quelle.setText(f"<b>Kein Vertrag</b> · {esc(quelle)}")
        self._zeige_vertraege(vs)

    def _zeige_vertraege(self, vs: list[dict]):
        vs = vertraege_zusammenfassen(vs)
        self.tbl_v.set_rows(
            [[v.get("vertragsnummer"), v.get("paechter_name"), v.get("los_bezeichnung"),
              v.get("flurstuecke") or "", v.get("status") or v.get("vertragsstatus") or ""] for v in vs],
            payloads=vs,
        )

    def _on_preset_chosen(self, _idx):
        ok, msg = afs.apply_preset(self.ctx, self.cb_preset.currentData())
        if not ok and msg:
            self.ctx.message("ALKIS-Filter", msg, "warning")

    @staticmethod
    def _flurstueck_info(flst: dict) -> str:
        amtl = float(flst.get("amtlicheflaeche") or 0)
        return (
            f"<b>Flst. {esc(flst.get('flurstuecksnummer_kurz', ''))}</b> · Gemarkung {esc(flst.get('gemarkung_name', ''))}<br>"
            f"{fmt_num(amtl / 100.0)} ar · {esc(flst.get('nutzungsarten_alkis') or '–')}<br>"
            f"Eigentümer: {esc(flst.get('eigentuemer_alkis') or 'unbekannt')}<br>"
            f"<small>{esc(flst.get('flurstueckskennzeichen', ''))}</small>"
        )

    def _on_picked(self, flst, vertraege):
        self._suche = None
        self._abgefragt_gml = (flst or {}).get("gml_id")
        if flst:
            self.lbl_flst.setText(self._flurstueck_info(flst))
        else:
            self.lbl_flst.setText("Pachtfläche ohne ALKIS-Bezug abgefragt.")
        vs = vertraege or []
        self._timer.stop()  # Ergebnis der Kartenabfrage hat Vorrang vor der (gleichzeitigen) Selektion
        nr = (flst or {}).get("flurstuecksnummer_kurz")
        self.lbl_quelle.setText(f"<b>{len({v['vertrag_id'] for v in vs})} Vertrag/Verträge</b> · Kartenabfrage"
                                + (f" Flst. {esc(nr)}" if nr else ""))
        self._zeige_vertraege([dict(v, flurstuecke=v.get("flurstuecke") or nr or "") for v in vs])

    def _open_vertrag(self, _index):
        v = self.tbl_v.selected_payload()
        if v:
            pf = v.get("pacht_flaeche_id")
            self.ctx.show_vertrag_requested.emit(int(v["vertrag_id"]), int(pf) if pf else None)

    # ------------------------------------------------------------------
    # Flurstückssuche (Issue #66)
    # ------------------------------------------------------------------
    def _verlauf_laden(self, verlauf: list[str] | None = None):
        text = self.cb_suche.currentText()
        self.cb_suche.blockSignals(True)
        self.cb_suche.clear()
        self.cb_suche.addItems(verlauf if verlauf is not None else lese_verlauf())
        self.cb_suche.setEditText(text)
        self.cb_suche.blockSignals(False)

    def _hinweis(self, *teile: str):
        text = " · ".join(t for t in teile if t)
        self.lbl_suche.setText(text)
        self.lbl_suche.setVisible(bool(text))

    def _trefferliste_zeigen(self, sichtbar: bool):
        self.tbl_treffer.setVisible(sichtbar)
        self.btn_alle.setVisible(sichtbar)
        if not sichtbar:
            self._listen_hinweis = ""

    def suchen(self, text: str | None = None):
        """Sucht Flurstücke; ein eindeutiges Ergebnis wird direkt ausgewählt, sonst als Trefferliste gezeigt."""
        text = (text if text is not None else self.cb_suche.currentText()).strip()
        if not text or not self.ctx.connected:
            return
        try:
            erg = fsu.suche(self.ctx.repo, text)
        except Exception as exc:  # noqa: BLE001
            self._hinweis(f"Suche fehlgeschlagen: {esc(exc)}")
            return
        self._verlauf_laden(merke_suche(text))
        self.cb_suche.setEditText(text)
        if not erg.treffer:
            self._trefferliste_zeigen(False)
            self._hinweis(f"Kein aktuelles Flurstück gefunden für „{esc(text)}“.")
            return
        self._treffer = erg.treffer
        hinweise = []
        if erg.nicht_gefunden:
            hinweise.append("Nicht gefunden: " + esc(", ".join(erg.nicht_gefunden)))
        if erg.begrenzt:
            hinweise.append(f"Mehr als {fsu.MAX_TREFFER} Treffer – bitte genauer suchen.")
        if erg.eindeutig or len(erg.treffer) == 1:
            self._trefferliste_zeigen(False)
            self._auswaehlen(erg.treffer, hinweise)
            return
        self.tbl_treffer.set_rows(
            [[t["flurstuecksnummer_kurz"], t["gemarkung_name"], t["flurnummer"],
              fmt_num(float(t["amtlicheflaeche"] or 0) / 10000.0, 4), t["eigentuemer_alkis"]] for t in erg.treffer],
            payloads=erg.treffer,
        )
        self._trefferliste_zeigen(True)
        self._listen_hinweis = " · ".join(
            [f"<b>{len(erg.treffer)} Treffer</b> – Flurstück anklicken oder alle auswählen"] + hinweise)
        self._hinweis(self._listen_hinweis)

    def _treffer_gewaehlt(self, _index):
        t = self.tbl_treffer.selected_payload()
        if t:
            self._auswaehlen([t])

    def _auswaehlen(self, treffer: list[dict], hinweise: list[str] | None = None):
        """Flurstücke im ALKIS-Layer auswählen, hinzoomen und die zugehörigen Verträge zeigen."""
        if not treffer:
            return
        hinweise = list(hinweise or [])
        gml_ids = [t["gml_id"] for t in treffer]
        nummern = ", ".join(t["flurstuecksnummer_kurz"] for t in treffer[:8]) + (" …" if len(treffer) > 8 else "")
        self.lbl_flst.setText(self._flurstueck_info(treffer[0]) if len(treffer) == 1
                              else f"<b>{len(treffer)} Flurstücke</b>: {esc(nummern)}")

        self._verbinde_auswahl()
        lyr = self._auswahl_layer
        # vor der Auswahl setzen: die Auswahländerung gehört zum Suchergebnis
        self._suche = set(gml_ids)
        self._such_quelle = f"Suche: {len(treffer)} Flurstück(e) ({nummern})"
        if lyr is not None:
            liste = ",".join("'" + str(g).replace("'", "''") + "'" for g in gml_ids)
            lyr.selectByExpression(f'"gml_id" IN ({liste})')
            verdeckt = len(gml_ids) - lyr.selectedFeatureCount()
            if verdeckt > 0:
                hinweise.append(f"{verdeckt} Flurstück(e) durch den Kartenfilter ausgeblendet – in der Karte nicht "
                                "sichtbar; die Verträge werden trotzdem angezeigt.")
        else:
            hinweise.append("ALKIS-Layer nicht geladen – Auswahl in der Karte nicht möglich.")
        self._zoomen(treffer)
        self._hinweis(self._listen_hinweis, *hinweise)
        self._timer.stop()
        self._aktualisiere_vertraege()

    def _zoomen(self, treffer: list[dict]):
        iface = getattr(self.ctx, "iface", None)
        if iface is None or iface.mapCanvas() is None:
            return
        rect = QgsRectangle(min(float(t["xmin"]) for t in treffer), min(float(t["ymin"]) for t in treffer),
                            max(float(t["xmax"]) for t in treffer), max(float(t["ymax"]) for t in treffer))
        rand = max(rect.width(), rect.height(), 20.0) * 0.15
        iface.mapCanvas().setExtent(rect.buffered(rand))
        iface.mapCanvas().refresh()
