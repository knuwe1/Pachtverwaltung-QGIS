# -*- coding: utf-8 -*-
"""
Aufgabenliste im Navigator-Tab „Aufgaben“ (Issue #177, Teil 2): fällige, alle laufenden oder abgeschlossene Aufgaben,
gefiltert nach Zuständig („meine“), Kategorie und Priorität; anlegen, bearbeiten, erledigen, wieder vorlegen,
verwerfen, wieder öffnen, löschen. Die Filter werden je Benutzer gespeichert.
"""

from qgis.PyQt.QtCore import QSettings, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QAction,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pachtkern import aufgaben as au
from .aufgabe_dialog import AufgabeDialog, erledigen, faellig_text, status_text, verwerfen, wiedervorlage_menue
from .framework import ColumnDef, ConfigurableTable
from .framework.actions import build_panel_toolbar, theme_icon

FAELLIG, LAUFEND, ABGESCHLOSSEN = "faellig", "laufend", "abgeschlossen"
ANSICHTEN = [(FAELLIG, "Fällige"), (LAUFEND, "Alle laufenden"), (ABGESCHLOSSEN, "Abgeschlossene")]
#: Filterwerte „Zuständig“ neben den Namen
ALLE, MEINE, OHNE = "*alle*", "*meine*", "*ohne*"
S_FILTER = "kommunal_pacht/ui/aufgaben_liste/"


class AufgabenListe(QWidget):
    """Filterzeile, Werkzeugleiste und Tabelle der Aufgaben; `geaendert` nach jeder Änderung an einer Aufgabe."""

    geaendert = pyqtSignal()

    COLUMNS = [
        ColumnDef("faellig", "Fällig am", core=True),
        ColumnDef("titel", "Titel", core=True, stretch=True),
        ColumnDef("bezug", "Bezug", core=True),
        ColumnDef("zustaendig", "Zuständig"),
        ColumnDef("prioritaet", "Priorität"),
        ColumnDef("status", "Status"),
        ColumnDef("kategorie", "Kategorie"),
        ColumnDef("paechter", "Pächter"),
        ColumnDef("tage", "Resttage", numeric=True),
    ]

    def __init__(self, ctx, parent=None, oeffnen=None):
        super().__init__(parent)
        self.ctx = ctx
        self.oeffnen_vertrag = oeffnen  # Funktion(aufgabe): Vertrag einer Aufgabe öffnen
        self.eintraege: list[dict] = []
        self._ich: str | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        filter_ = QHBoxLayout()
        self.cb_ansicht = QComboBox()
        for code, text in ANSICHTEN:
            self.cb_ansicht.addItem(text, code)
        self.cb_ansicht.setToolTip("Fällige: ab „Fällig am − Vorlauf“ bzw. ohne Termin. Alle laufenden: auch künftige. "
                                   "Abgeschlossene: erledigte und verworfene, zuletzt abgeschlossene zuerst.")
        self.cb_zustaendig = QComboBox()
        self.cb_zustaendig.setToolTip("Zuständig – „meine“ über den Anmeldenamen in den Stammdaten (Seite Ersteller)")
        self.cb_kategorie = QComboBox()
        self.cb_kategorie.setToolTip("Kategorie")
        self.cb_prioritaet = QComboBox()
        self.cb_prioritaet.addItem("Priorität: alle", "")
        for code, text in au.PRIORITAET_TEXT.items():
            self.cb_prioritaet.addItem(f"Priorität: {text}", code)
        for cb in (self.cb_ansicht, self.cb_zustaendig, self.cb_kategorie, self.cb_prioritaet):
            filter_.addWidget(cb)
            cb.activated.connect(lambda _i: self._filter_geaendert())
        filter_.addStretch(1)
        lay.addLayout(filter_)

        tb = build_panel_toolbar(ctx.actions, [], self)
        self.act_neu = QAction(theme_icon("erinnerung_neu"), "Neu …", self)
        self.act_neu.setToolTip("Neue freie Aufgabe (ohne Bezug auf einen Vertrag); Pfeil: aus Kriterien")
        self.act_neu.triggered.connect(lambda _c=False: self.neu())
        self.act_kriterien = QAction("Aus Kriterien …", self)
        self.act_kriterien.setToolTip("Aufgabe mit einer Liste aller Verträge, Pächter oder Pachtlose, die Bedingungen "
                                      "erfüllen – z. B. Pachtende in 2 Monaten, Grünland, mehr als 3 ha")
        self.act_kriterien.triggered.connect(lambda _c=False: self.aus_kriterien())
        neu_menue = QMenu(self)
        neu_menue.addAction("Freie Aufgabe …", lambda: self.neu())
        neu_menue.addAction(self.act_kriterien)
        self.act_neu.setMenu(neu_menue)
        self.act_bearbeiten = QAction(theme_icon("erinnerung_bearbeiten"), "Bearbeiten …", self)
        self.act_bearbeiten.setToolTip("Angaben und Notizen der Aufgabe")
        self.act_bearbeiten.triggered.connect(lambda _c=False: self.bearbeiten())
        self.act_erledigt = QAction(theme_icon("erinnerung_erledigt"), "Erledigt …", self)
        self.act_erledigt.setToolTip("Als erledigt markieren; bei Wiederholung wird die nächste Aufgabe angelegt")
        self.act_erledigt.triggered.connect(lambda _c=False: self.erledigen())
        self.btn_wiedervorlage = QToolButton(self)
        self.btn_wiedervorlage.setIcon(theme_icon("erinnerung_wiedervorlage"))
        self.btn_wiedervorlage.setText("Wiedervorlage")
        self.btn_wiedervorlage.setToolButtonStyle(2)
        self.btn_wiedervorlage.setAutoRaise(True)
        self.btn_wiedervorlage.setPopupMode(QToolButton.InstantPopup)
        if getattr(ctx, "aufgaben", None):
            self.btn_wiedervorlage.setMenu(wiedervorlage_menue(self, ctx.aufgaben, self.tbl_auswahl, self._geaendert))
        self.act_verwerfen = QAction("Verwerfen …", self)
        self.act_verwerfen.setToolTip("Ohne Erledigung abschließen (z. B. hinfällig); eine Wiederholung endet")
        self.act_verwerfen.triggered.connect(lambda _c=False: self.verwerfen())
        self.act_oeffnen = QAction("Wieder öffnen", self)
        self.act_oeffnen.setToolTip("Abgeschlossene Aufgabe wieder auf „offen“ setzen")
        self.act_oeffnen.triggered.connect(lambda _c=False: self.wieder_oeffnen())
        self.act_loeschen = QAction(theme_icon("dok_loeschen"), "Löschen", self)
        self.act_loeschen.triggered.connect(lambda _c=False: self.loeschen())
        tb.addAction(self.act_neu)
        knopf = tb.widgetForAction(self.act_neu)
        if knopf is not None:
            knopf.setPopupMode(QToolButton.MenuButtonPopup)
        tb.addAction(self.act_bearbeiten)
        tb.addAction(self.act_erledigt)
        tb.addWidget(self.btn_wiedervorlage)
        tb.addAction(self.act_verwerfen)
        tb.addAction(self.act_oeffnen)
        tb.addAction(self.act_loeschen)
        lay.addWidget(tb)

        self.lbl_info = QLabel()
        self.lbl_info.setEnabled(False)
        self.lbl_info.setVisible(False)
        lay.addWidget(self.lbl_info)
        self.tbl = ConfigurableTable("aufgaben_faellig", self.COLUMNS, self)
        self.tbl.set_sortable(True)
        self.tbl.setToolTip("Doppelklick: Aufgabe am Vertrag öffnet den Vertrag, sonst die Aufgabe")
        self.tbl.doubleClicked.connect(lambda _i: self._doppelklick())
        self.tbl.itemSelectionChanged.connect(self._update_actions)
        lay.addWidget(self.tbl)
        self._filter_laden()
        self._update_actions()

    # ------------------------------------------------------------------
    def _dienst(self) -> au.AufgabenService | None:
        return getattr(self.ctx, "aufgaben", None)

    def tbl_auswahl(self):
        return self.tbl.selected_payload()

    def set_data_mode(self, data_mode: bool):
        self.tbl.set_data_mode(data_mode)

    @property
    def ansicht(self) -> str:
        return self.cb_ansicht.currentData() or FAELLIG

    def _filter_laden(self):
        einst = QSettings()
        self.cb_ansicht.setCurrentIndex(max(0, self.cb_ansicht.findData(einst.value(S_FILTER + "ansicht", FAELLIG))))
        self.cb_prioritaet.setCurrentIndex(max(0, self.cb_prioritaet.findData(einst.value(S_FILTER + "prioritaet", ""))))
        self._gemerkt = {"zustaendig": str(einst.value(S_FILTER + "zustaendig", ALLE) or ALLE),
                         "kategorie": str(einst.value(S_FILTER + "kategorie", ALLE) or ALLE)}

    def _filter_geaendert(self):
        einst = QSettings()
        einst.setValue(S_FILTER + "ansicht", self.ansicht)
        einst.setValue(S_FILTER + "prioritaet", self.cb_prioritaet.currentData() or "")
        self._gemerkt = {"zustaendig": self.cb_zustaendig.currentData() or ALLE,
                         "kategorie": self.cb_kategorie.currentData() or ALLE}
        einst.setValue(S_FILTER + "zustaendig", self._gemerkt["zustaendig"])
        einst.setValue(S_FILTER + "kategorie", self._gemerkt["kategorie"])
        self.refresh()

    def filter_setzen(self, ansicht: str | None = None, zustaendig: str | None = None, kategorie: str | None = None,
                      prioritaet: str | None = None):
        """Filter von außen setzen (z. B. Tests, „meine Aufgaben“); None lässt den Wert unverändert."""
        if ansicht is not None:
            self.cb_ansicht.setCurrentIndex(max(0, self.cb_ansicht.findData(ansicht)))
        if prioritaet is not None:
            self.cb_prioritaet.setCurrentIndex(max(0, self.cb_prioritaet.findData(prioritaet)))
        if zustaendig is not None:
            self._gemerkt["zustaendig"] = zustaendig
        if kategorie is not None:
            self._gemerkt["kategorie"] = kategorie
        self._auswahllisten_fuellen()
        self._filter_geaendert()

    def _auswahllisten_fuellen(self):
        """Zuständige (meine, alle Bearbeiter und verwendete Namen, ohne) und Kategorien neu füllen."""
        dienst = self._dienst()
        ich = namen = kategorien = None
        try:
            ich = dienst.ich()
            namen = sorted({b["name"] for b in dienst.bearbeiter()} | set(dienst.zustaendige()), key=str.casefold)
            kategorien = dienst.einstellungen()["kategorien"]
        except Exception:  # noqa: BLE001 – keine Verbindung bzw. Schema fehlt
            namen, kategorien = [], []
        for cb, eintraege, gemerkt in (
            (self.cb_zustaendig,
             [("Zuständig: alle", ALLE)] + ([(f"Meine ({ich})", MEINE)] if ich else [])
             + [(n, n) for n in namen] + [("ohne Zuständige", OHNE)],
             self._gemerkt["zustaendig"]),
            (self.cb_kategorie,
             [("Kategorie: alle", ALLE)] + [(k, k) for k in kategorien] + [("ohne Kategorie", OHNE)],
             self._gemerkt["kategorie"]),
        ):
            cb.blockSignals(True)
            cb.clear()
            for text, wert in eintraege:
                cb.addItem(text, wert)
            if cb.findData(gemerkt) < 0 and gemerkt not in (ALLE, MEINE, OHNE):
                cb.addItem(gemerkt, gemerkt)  # Name/Kategorie nur in alten Aufgaben
            cb.setCurrentIndex(max(0, cb.findData(gemerkt)))
            cb.blockSignals(False)
        self._ich = ich

    # ------------------------------------------------------------------
    def laden(self) -> list[dict]:
        """Aufgaben der gewählten Ansicht und Filter."""
        dienst = self._dienst()
        if not dienst or not self.ctx.connected:
            return []
        z = self.cb_zustaendig.currentData() or ALLE
        zustaendig = None if z == ALLE else ("" if z == OHNE else (self._ich if z == MEINE else z))
        k = self.cb_kategorie.currentData() or ALLE
        kategorie = None if k == ALLE else ("" if k == OHNE else k)
        prioritaet = self.cb_prioritaet.currentData() or None
        if self.ansicht == FAELLIG:
            eintraege = dienst.list_faellig()
            return [a for a in eintraege
                    if (zustaendig is None or (a.get("zustaendig") or "") == zustaendig)
                    and (kategorie is None or (a.get("kategorie") or "") == kategorie)
                    and (prioritaet is None or a.get("prioritaet") == prioritaet)]
        return dienst.liste(zustaendig=zustaendig, kategorie=kategorie, prioritaet=prioritaet,
                            nur_abgeschlossene=self.ansicht == ABGESCHLOSSEN)

    def refresh(self):
        self._auswahllisten_fuellen()
        try:
            eintraege = self.laden()
        except Exception:  # noqa: BLE001 – Aufgaben noch nicht eingerichtet (Datenbank-Update)
            eintraege = []
        self.eintraege = eintraege
        abgeschlossen = self.ansicht == ABGESCHLOSSEN
        self.tbl.set_rows(
            [[faellig_text(a), a["titel"], au.bezug_kurz(a) or "frei", a.get("zustaendig") or "",
              au.PRIORITAET_TEXT.get(a.get("prioritaet"), ""), status_text(a), a.get("kategorie") or "",
              a.get("paechter_name") or "", a["rest_tage"] if a.get("rest_tage") is not None and not abgeschlossen
              else ""]
             for a in eintraege],
            payloads=eintraege,
            sort_keys=[[a["faellig"].toordinal() if a.get("faellig") else 10 ** 7, None, None, None,
                        {au.HOCH: 0, au.NORMAL: 1, au.NIEDRIG: 2}.get(a.get("prioritaet"), 1), None, None, None,
                        a["rest_tage"] if a.get("rest_tage") is not None else 99999] for a in eintraege],
            highlight=lambda i: not abgeschlossen and (eintraege[i].get("rest_tage") or 0) < 0,
            dim=lambda i: abgeschlossen,
        )
        self.tbl.set_leer_text({
            FAELLIG: "Keine fälligen Aufgaben – „Neu …“ legt eine freie Aufgabe an.",
            LAUFEND: "Keine laufenden Aufgaben zu diesem Filter.",
            ABGESCHLOSSEN: "Keine abgeschlossenen Aufgaben zu diesem Filter.",
        }[self.ansicht])
        self._update_actions()
        return eintraege

    def _update_actions(self):
        a = self.tbl.selected_payload()
        laufend = bool(a and not a.get("erledigt_am"))
        self.act_neu.setEnabled(bool(self.ctx.connected and self._dienst()))
        self.act_bearbeiten.setEnabled(a is not None)
        self.act_erledigt.setEnabled(laufend)
        self.btn_wiedervorlage.setEnabled(laufend)
        self.act_verwerfen.setEnabled(laufend)
        self.act_oeffnen.setEnabled(bool(a and a.get("erledigt_am")))
        self.act_loeschen.setEnabled(a is not None)
        self.act_oeffnen.setVisible(self.ansicht == ABGESCHLOSSEN)

    def _geaendert(self):
        self.geaendert.emit()

    # ------------------------------------------------------------------
    def neu(self):
        """Freie Aufgabe (ohne Vertrag) anlegen."""
        if not self._dienst() or not self.ctx.connected:
            return
        if AufgabeDialog(self._dienst(), parent=self).exec_():
            self._geaendert()

    def aus_kriterien(self):
        from .kriterien_dialog import aufgabe_aus_kriterien_anlegen

        aufgabe_aus_kriterien_anlegen(self, self.ctx)

    def bearbeiten(self):
        a = self.tbl.selected_payload()
        if a:
            AufgabeDialog(self._dienst(), aufgabe=a, parent=self, ctx=self.ctx).exec_()
            self._geaendert()  # auch ohne Speichern: Notizen werden sofort gespeichert

    def erledigen(self):
        a = self.tbl.selected_payload()
        if a and not a.get("erledigt_am") and erledigen(self, self._dienst(), a):
            self._geaendert()

    def verwerfen(self):
        a = self.tbl.selected_payload()
        if a and not a.get("erledigt_am") and verwerfen(self, self._dienst(), a):
            self._geaendert()

    def wieder_oeffnen(self):
        a = self.tbl.selected_payload()
        if not a or not a.get("erledigt_am"):
            return
        try:
            self._dienst().wieder_oeffnen(a["id"], bearbeiter=au.anmeldename())
        except ValueError as exc:
            QMessageBox.warning(self, "Aufgabe", str(exc))
            return
        self._geaendert()

    def loeschen(self):
        a = self.tbl.selected_payload()
        if not a:
            return
        if QMessageBox.question(self, "Aufgabe löschen",
                                f"Aufgabe „{a['titel']}“ mit Notizen und Liste endgültig löschen?") != QMessageBox.Yes:
            return
        self._dienst().loeschen(a["id"])
        self._geaendert()

    def _doppelklick(self):
        a = self.tbl.selected_payload()
        if not a:
            return
        if a.get("vertrag_id") and self.oeffnen_vertrag:
            self.oeffnen_vertrag(a)
        else:
            self.bearbeiten()
