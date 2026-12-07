# -*- coding: utf-8 -*-
"""
Detail-Tab „Dokumente“: Dokumente des ausgewählten Vertrags anzeigen, öffnen, speichern, löschen
(Issue #17); Versionen versionierter Dokumentarten wie des Vertragsscans (Issue #22); sonstige
Dokumente mit frei wählbarer Bezeichnung hinzufügen und ihre Angaben ändern (Issue #69).
"""

from pathlib import Path

from qgis.PyQt.QtCore import QSettings
from qgis.PyQt.QtWidgets import QAction, QCheckBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QVBoxLayout

from pachtkern.dokumente import ABLAGE_DATEISYSTEM
from pachtkern.vertragstext import DOKUMENT_ART as VERTRAGSTEXT
from ...core import datei_oeffnen
from ..framework import BasePanel, ColumnDef, ConfigurableTable
from ..framework.actions import build_panel_toolbar, theme_icon
from ..framework.table_utils import fmt_date, fmt_num
from ..sonstiges_dokument_dialog import SonstigesDokumentDialog

S_ALLE_VERSIONEN = "kommunal_pacht/ui/dokumente/alle_versionen"


def fmt_groesse(n) -> str:
    n = int(n or 0)
    return f"{fmt_num(n / 1024 / 1024, 1)} MB" if n >= 1024 * 1024 else f"{fmt_num(n / 1024, 0)} KB"


def fmt_version(d: dict) -> str:
    if d.get("version") is None:
        return ""
    return f"{d['version']} – aktiv" if d["ist_aktiv"] else str(d["version"])


class DokumentePanel(BasePanel):
    panel_id = "dokumente"
    hilfe_id = "dokumente"
    title = "Dokumente"
    tooltip = "Dokumente zum Vertrag (Lagepläne, Vertragsscans, sonstige Dokumente)"
    icon_name = "tab_dokumente"
    order = 25

    COLUMNS = [
        ColumnDef("art", "Dokumentart", core=True),
        ColumnDef("titel", "Titel / Bezeichnung", core=True, stretch=True),
        ColumnDef("datum", "Dokumentdatum", core=True),
        ColumnDef("version", "Version", core=True),
        ColumnDef("bemerkung", "Bemerkung"),
        ColumnDef("erstellt", "Erstellt am", core=True),
        ColumnDef("ersteller", "Ersteller"),
        ColumnDef("groesse", "Größe", numeric=True),
        ColumnDef("ablage", "Ablage"),
        ColumnDef("datei", "Dateiname"),
    ]

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)

        self.act_open = QAction(theme_icon("dok_oeffnen"), "Öffnen", self)
        self.act_open.triggered.connect(self.open_selected)
        self.act_save = QAction(theme_icon("dok_speichern"), "Speichern unter …", self)
        self.act_save.triggered.connect(self.save_selected)
        self.act_delete = QAction(theme_icon("dok_loeschen"), "Löschen", self)
        self.act_delete.triggered.connect(self.delete_selected)
        self.act_aktiv = QAction(theme_icon("dok_aktiv"), "Als aktive Version setzen", self)
        self.act_aktiv.setToolTip("Diese (ältere) Version zur aktiven Version des Vertragsscans machen")
        self.act_aktiv.triggered.connect(self.activate_selected)
        self.act_angaben = QAction(theme_icon("dok_bearbeiten"), "Angaben ändern …", self)
        self.act_angaben.setToolTip("Bezeichnung, Dokumentdatum und Bemerkung eines sonstigen Dokuments ändern")
        self.act_angaben.triggered.connect(self.edit_selected)
        self.act_entwurf = QAction(theme_icon("vertragstext"), "Als Entwurf übernehmen …", self)
        self.act_entwurf.setToolTip("Diese Fassung des Vertragstexts als Entwurf übernehmen und weiterbearbeiten")
        self.act_entwurf.triggered.connect(lambda _c=False: self.als_entwurf())
        tb = build_panel_toolbar(ctx.actions, ["lageplan", "vertragstext", "vertragsscan", "dokument_neu"], self)
        tb.addSeparator()
        for act in (self.act_open, self.act_save, self.act_angaben, self.act_delete, self.act_aktiv, self.act_entwurf):
            tb.addAction(act)
        lay.addWidget(tb)

        row = QHBoxLayout()
        self.lbl = QLabel()
        self.lbl.setEnabled(False)
        row.addWidget(self.lbl, 1)
        self.chk_versionen = QCheckBox("Ältere Versionen anzeigen")
        self.chk_versionen.setToolTip("Auch inaktive Versionen versionierter Dokumente (z. B. Vertragsscan) anzeigen")
        self.chk_versionen.setChecked(str(QSettings().value(S_ALLE_VERSIONEN, "false")).lower() == "true")
        self.chk_versionen.toggled.connect(self._versionen_umschalten)
        row.addWidget(self.chk_versionen)
        lay.addLayout(row)
        self.tbl = ConfigurableTable("dokumente", self.COLUMNS, self)
        self.tbl.set_sortable(True)
        self.tbl.setToolTip("Doppelklick öffnet das Dokument · Klick auf den Spaltenkopf sortiert")
        self.tbl.doubleClicked.connect(lambda _i: self.open_selected())
        self.tbl.itemSelectionChanged.connect(self._update_actions)
        lay.addWidget(self.tbl, 1)
        ctx.vertrag_selected.connect(lambda _v: self.refresh())
        self._update_actions()

    def set_data_mode(self, data_mode: bool):
        self.tbl.set_data_mode(data_mode)

    def _versionen_umschalten(self, checked: bool):
        QSettings().setValue(S_ALLE_VERSIONEN, checked)
        self.refresh()

    def refresh(self):
        v = self.ctx.current_vertrag
        alle = []
        if v and self.ctx.connected and self.ctx.dokumente:
            try:
                alle = self.ctx.dokumente.list_dokumente(v["id"])
            except Exception:  # noqa: BLE001
                alle = []
        self._alle = alle
        inaktiv = sum(1 for d in alle if not d["ist_aktiv"])
        docs = alle if self.chk_versionen.isChecked() else [d for d in alle if d["ist_aktiv"]]
        self.tbl.set_leer_text(
            "Noch keine Dokumente. „Lageplan“ erzeugt einen Lageplan, „Vertragsscan“ liest einen gescannten "
            "Vertrag ein, „Dokument hinzufügen“ legt eine beliebige Datei ab." if v else "Kein Vertrag ausgewählt.")
        self.tbl.set_rows(
            [
                [
                    d["dokument_art"],
                    d["titel"],
                    fmt_date(d.get("dokument_datum")),
                    fmt_version(d),
                    d.get("bemerkung") or "",
                    d["erstellt_am"].strftime("%d.%m.%Y %H:%M") if d["erstellt_am"] else "",
                    d["ersteller"],
                    fmt_groesse(d["groesse_bytes"]),
                    "Dateisystem" if d["ablage"] == ABLAGE_DATEISYSTEM else "Datenbank",
                    d["dateiname"],
                ]
                for d in docs
            ],
            payloads=docs,
            dim=lambda r: not docs[r]["ist_aktiv"],
            # Größe nach Bytes, Erstellt am mit Uhrzeit, Version als Zahl – Text („1,2 MB“, „2 – aktiv“) sortiert falsch
            sort_keys=[
                [None, None, None, d["version"] if d.get("version") is not None else -1, None,
                 d["erstellt_am"].isoformat() if d["erstellt_am"] else "", None, int(d["groesse_bytes"] or 0),
                 None, None]
                for d in docs
            ],
        )
        if docs:
            text = f"{len(docs)} Dokumente"
            if inaktiv and not self.chk_versionen.isChecked():
                text += f" ({inaktiv} ältere Version{'en' if inaktiv > 1 else ''} ausgeblendet)"
        else:
            text = "Keine Dokumente zu diesem Vertrag."
        self.lbl.setText(text)
        aktive = sum(1 for d in alle if d["ist_aktiv"])
        self.badge_changed.emit(f"{self.title} ({aktive})" if aktive else self.title)
        self._update_actions()

    def _update_actions(self):
        d = self.tbl.selected_payload()
        for act in (self.act_open, self.act_save, self.act_delete):
            act.setEnabled(d is not None)
        self.act_aktiv.setEnabled(bool(d and d.get("version") is not None and not d["ist_aktiv"]))
        self.act_angaben.setEnabled(bool(d and d.get("einzeln")))
        self.act_entwurf.setEnabled(bool(d and d.get("dokument_art_code") == VERTRAGSTEXT
                                         and (d.get("metadaten") or {}).get("quelle")))

    def _inhalt(self, d: dict) -> bytes | None:
        try:
            return self.ctx.dokumente.read_inhalt(d["id"])
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Dokument", f"Das Dokument konnte nicht gelesen werden:\n{exc}")
            return None

    def open_selected(self):
        """Kopie in einem frischen temporären Verzeichnis öffnen, nur erlaubte Dateitypen (Issue #443)."""
        d = self.tbl.selected_payload()
        if not d:
            return
        try:
            pfad = datei_oeffnen.dokument_kopie(self.ctx.dokumente, self.ctx.stammdaten, d)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Dokument", f"Das Dokument wird nicht geöffnet:\n{exc}")
            return
        datei_oeffnen.mit_standardprogramm_oeffnen(pfad)

    def save_selected(self):
        d = self.tbl.selected_payload()
        if not d:
            return
        ziel, _ = QFileDialog.getSaveFileName(self, "Dokument speichern unter", d["dateiname"])
        if not ziel:
            return
        inhalt = self._inhalt(d)
        if inhalt is not None:
            Path(ziel).write_bytes(inhalt)
            self.ctx.message("Dokument gespeichert", ziel, "success")

    def delete_selected(self):
        d = self.tbl.selected_payload()
        if not d:
            return
        titel = f"{d['titel']} (Version {d['version']})" if d.get("version") is not None else d["titel"]
        if QMessageBox.question(self, "Dokument löschen", f"„{titel}“ endgültig löschen?") != QMessageBox.Yes:
            return
        neue_aktive = None
        andere = [x for x in getattr(self, "_alle", [])
                  if x["id"] != d["id"] and x["dokument_art_code"] == d["dokument_art_code"] and x.get("version") is not None]
        if d.get("version") is not None and d["ist_aktiv"] and andere:
            andere.sort(key=lambda x: -x["version"])
            texte = [f"Version {x['version']} – {x['erstellt_am']:%d.%m.%Y %H:%M} – {x['dateiname']}" for x in andere]
            wahl, ok = QInputDialog.getItem(self, "Aktive Version wählen",
                                            "Die aktive Version wird gelöscht. Welche Version soll aktiv werden?",
                                            texte, 0, False)
            if not ok:
                return
            neue_aktive = andere[texte.index(wahl)]["id"]
        from ..begruendung import begruendung_einholen

        grund = begruendung_einholen(self, self.ctx.db, ["DOKUMENT_ENTFERNT"], f"„{titel}“ löschen")
        if grund is None:
            return
        with self.ctx.db.sitzung(grund=grund):
            self.ctx.dokumente.delete_dokument(d["id"], neue_aktive)
        self.ctx.data_changed.emit()  # Vertragsliste/Aufgaben zeigen die Dokumente an (Issue #33)

    def edit_selected(self):
        d = self.tbl.selected_payload()
        if not d or not d.get("einzeln") or not self.ctx.current_vertrag:
            return
        dlg = SonstigesDokumentDialog(self.ctx.dokumente, self.ctx.current_vertrag, dokument=d, parent=self)
        if dlg.exec_() == SonstigesDokumentDialog.Accepted:
            self.ctx.data_changed.emit()

    def als_entwurf(self, nachfragen: bool = True) -> bool:
        """Fassung eines Vertragstexts als Entwurf übernehmen (ersetzt einen vorhandenen Entwurf; Issue #152)."""
        d = self.tbl.selected_payload()
        dienst = getattr(self.ctx, "vertragstext", None)
        if not d or d.get("dokument_art_code") != VERTRAGSTEXT or dienst is None:
            return False
        if nachfragen and dienst.entwurf(d["vertrag_id"]) and QMessageBox.question(
                self, "Als Entwurf übernehmen",
                f"Version {d.get('version')} als Entwurf übernehmen? Der bisherige Entwurf wird dabei ersetzt.") \
                != QMessageBox.Yes:
            return False
        try:
            dienst.entwurf_aus_dokument(d["vertrag_id"], d.get("metadaten") or {})
        except ValueError as exc:
            QMessageBox.information(self, "Als Entwurf übernehmen", str(exc))
            return False
        self.ctx.message("Vertragstext", f"Version {d.get('version')} ist jetzt der Entwurf – bearbeiten über "
                         "„Vertragstext …“.", "success")
        return True

    def activate_selected(self):
        d = self.tbl.selected_payload()
        if not d or d.get("version") is None:
            return
        self.ctx.dokumente.set_aktiv(d["id"])
        self.ctx.message("Aktive Version", f"{d['dokument_art']}: Version {d['version']} ist jetzt aktiv.", "success")
        self.ctx.data_changed.emit()
