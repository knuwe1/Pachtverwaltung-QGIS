# -*- coding: utf-8 -*-
"""
Detail-Tab „Aufgaben“ (Issue #177, früher „Erinnerungen“ #84): Aufgaben am ausgewählten Vertrag und Aufgaben,
in deren Liste der Vertrag, sein Pächter oder eines seiner Pachtlose steht – anlegen, bearbeiten, erledigen.
"""

from datetime import date

from qgis.PyQt.QtCore import QSettings
from qgis.PyQt.QtWidgets import QAction, QCheckBox, QLabel, QMessageBox, QToolButton, QVBoxLayout

from pachtkern import aufgaben as au
from ..aufgabe_dialog import AufgabeDialog, erledigen, faellig_text, status_text, verwerfen, wiedervorlage_menue
from ..framework import BasePanel, ColumnDef, ConfigurableTable
from ..framework.actions import build_panel_toolbar, theme_icon

S_ERLEDIGTE = "kommunal_pacht/ui/vertrag_aufgaben/erledigte_anzeigen"


class VertragAufgabenPanel(BasePanel):
    panel_id = "vertrag_aufgaben"
    hilfe_id = "aufgaben-vertrag"
    title = "Aufgaben"
    tooltip = "Aufgaben zum Vertrag – fällige erscheinen im Navigator-Tab Aufgaben"
    icon_name = "tab_erinnerungen"
    order = 35

    COLUMNS = [
        ColumnDef("faellig", "Fällig am", core=True),
        ColumnDef("titel", "Titel", core=True, stretch=True),
        ColumnDef("status", "Status", core=True),
        ColumnDef("zustaendig", "Zuständig", core=True),
        ColumnDef("prioritaet", "Priorität"),
        ColumnDef("kategorie", "Kategorie"),
        ColumnDef("wiederholung", "Wiederholung"),
        ColumnDef("bezug", "Bezug"),
        ColumnDef("beschreibung", "Beschreibung"),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)

        self.act_neu = QAction(theme_icon("erinnerung_neu"), "Neu …", self)
        self.act_neu.setToolTip("Neue Aufgabe zu diesem Vertrag, z. B. „Pachtzins prüfen“")
        self.act_neu.triggered.connect(lambda _c=False: self.neu())
        self.act_bearbeiten = QAction(theme_icon("erinnerung_bearbeiten"), "Bearbeiten …", self)
        self.act_bearbeiten.triggered.connect(lambda _c=False: self.bearbeiten())
        self.act_erledigt = QAction(theme_icon("erinnerung_erledigt"), "Erledigt …", self)
        self.act_erledigt.setToolTip("Als erledigt markieren; bei Wiederholung wird die nächste Aufgabe angelegt")
        self.act_erledigt.triggered.connect(lambda _c=False: self.erledigen())
        self.act_verwerfen = QAction("Verwerfen …", self)
        self.act_verwerfen.setToolTip("Ohne Erledigung abschließen (z. B. hinfällig); eine Wiederholung endet")
        self.act_verwerfen.triggered.connect(lambda _c=False: self.verwerfen())
        self.act_loeschen = QAction(theme_icon("dok_loeschen"), "Löschen", self)
        self.act_loeschen.triggered.connect(lambda _c=False: self.loeschen())

        tb = build_panel_toolbar(ctx.actions, [], self)
        tb.addAction(self.act_neu)
        tb.addAction(self.act_bearbeiten)
        tb.addAction(self.act_erledigt)
        self.btn_wiedervorlage = QToolButton(self)
        self.btn_wiedervorlage.setIcon(theme_icon("erinnerung_wiedervorlage"))
        self.btn_wiedervorlage.setText("Wiedervorlage")
        self.btn_wiedervorlage.setToolButtonStyle(2)  # Text neben Symbol
        self.btn_wiedervorlage.setAutoRaise(True)
        self.btn_wiedervorlage.setPopupMode(QToolButton.InstantPopup)
        self.btn_wiedervorlage.setMenu(wiedervorlage_menue(self, self._dienst(), self.tbl_auswahl, self._geaendert)
                                       if self._dienst() else None)
        tb.addWidget(self.btn_wiedervorlage)
        tb.addAction(self.act_verwerfen)
        tb.addAction(self.act_loeschen)
        tb.addSeparator()
        self.chk_erledigte = QCheckBox("Abgeschlossene anzeigen")
        self.chk_erledigte.setChecked(str(QSettings().value(S_ERLEDIGTE, "false")).lower() == "true")
        self.chk_erledigte.toggled.connect(self._erledigte_umschalten)
        tb.addWidget(self.chk_erledigte)
        lay.addWidget(tb)

        self.lbl = QLabel()
        self.lbl.setEnabled(False)
        lay.addWidget(self.lbl)
        self.tbl = ConfigurableTable("vertrag_aufgaben", self.COLUMNS, self)
        self.tbl.doubleClicked.connect(lambda _i: self.bearbeiten())
        self.tbl.itemSelectionChanged.connect(self._update_actions)
        lay.addWidget(self.tbl, 1)
        ctx.vertrag_selected.connect(lambda _v: self.refresh())
        self._update_actions()

    def _dienst(self) -> au.AufgabenService | None:
        return getattr(self.ctx, "aufgaben", None)

    def tbl_auswahl(self):
        return self.tbl.selected_payload()

    def set_data_mode(self, data_mode: bool):
        self.tbl.set_data_mode(data_mode)

    def _erledigte_umschalten(self, checked: bool):
        QSettings().setValue(S_ERLEDIGTE, checked)
        self.refresh()

    def refresh(self):
        v = self.ctx.current_vertrag
        eintraege = []
        if v and self.ctx.connected and self._dienst():
            try:
                eintraege = self._dienst().list_fuer_vertrag(v["id"], mit_erledigten=self.chk_erledigte.isChecked())
            except Exception:  # noqa: BLE001 – Schema fehlt noch (Datenbank-Update)
                eintraege = []
        heute = date.today()
        self.tbl.set_leer_text(
            "Keine Aufgabe – „Neu …“ legt eine an, z. B. „Pachtzins prüfen“ oder „Vertragsende vorbereiten“."
            if v else "Kein Vertrag ausgewählt.")

        def bezug(a):
            if a.get("vertrag_id") == (v or {}).get("id"):
                return "am Vertrag" + (f", Liste {au.fortschritt_text(a)}" if a.get("objekte_anzahl") else "")
            return f"in der Liste ({au.fortschritt_text(a)})"

        self.tbl.set_rows(
            [
                [
                    faellig_text(a),
                    a["titel"],
                    status_text(a),
                    a.get("zustaendig") or "",
                    au.PRIORITAET_TEXT.get(a.get("prioritaet"), ""),
                    a.get("kategorie") or "",
                    au.wiederholung_text(a),
                    bezug(a),
                    a.get("beschreibung") or "",
                ]
                for a in eintraege
            ],
            payloads=eintraege,
            highlight=lambda i: not eintraege[i].get("erledigt_am") and bool(eintraege[i].get("faellig"))
            and eintraege[i]["faellig"] < heute,
            dim=lambda i: bool(eintraege[i].get("erledigt_am")),
        )
        offen = sum(1 for a in eintraege if not a.get("erledigt_am"))
        self.lbl.setText(f"{offen} offene Aufgabe(n)" if offen else
                         ("Keine offenen Aufgaben." if v else "Kein Vertrag ausgewählt."))
        self.badge_changed.emit(f"{self.title} ({offen})" if offen else self.title)
        self._update_actions()

    def _update_actions(self):
        a = self.tbl.selected_payload()
        offen = bool(a and not a.get("erledigt_am"))
        self.act_neu.setEnabled(self.ctx.current_vertrag is not None and self._dienst() is not None)
        self.act_bearbeiten.setEnabled(a is not None)
        self.act_erledigt.setEnabled(offen)
        self.act_verwerfen.setEnabled(offen)
        self.btn_wiedervorlage.setEnabled(offen)
        self.act_loeschen.setEnabled(a is not None)

    def _geaendert(self):
        self.ctx.data_changed.emit()  # Aufgaben, Vertragsliste (🔔) und dieser Tab

    def neu(self):
        v = self.ctx.current_vertrag
        if not v or not self._dienst():
            return
        if AufgabeDialog(self._dienst(), vertrag=v, parent=self).exec_():
            self._geaendert()

    def bearbeiten(self):
        a = self.tbl.selected_payload()
        if not a:
            return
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

    def loeschen(self):
        a = self.tbl.selected_payload()
        if not a:
            return
        if QMessageBox.question(self, "Aufgabe löschen", f"Aufgabe „{a['titel']}“ löschen?") != QMessageBox.Yes:
            return
        self._dienst().loeschen(a["id"])
        self._geaendert()
