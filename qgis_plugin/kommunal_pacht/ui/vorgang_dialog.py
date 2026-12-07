# -*- coding: utf-8 -*-
"""
Vorgangsakte: alle Aktionen eines Vorgangs (Vertrag, Pächter, Flurstück) chronologisch – wahlweise nur fachlich,
fachlich mit Bearbeitungen, komplett oder nur technisch; Suche, Details je Eintrag (mit allen Einträgen desselben
Geschäftsvorfalls), verknüpfte Vorgänge und Export als CSV.

- VorgangWidget: die Akte (für Dialog und Detail-Tab)
- VorgangDialog: eigenes Fenster (Pächter, Flurstücke, verknüpfte Vorgänge)
- VorgangPanel: Detail-Tab „Vorgang“ zum gewählten Vertrag
"""

import json
from pathlib import Path

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from pachtkern import vorgang as vg
from ..core import vorgang_anker
from ..core.richtext import esc
from .framework import BasePanel
from .hilfe_fenster import hilfe_einbauen

EBENE_FARBE = {vg.FACHLICH: QColor("#1a5276"), vg.BEARBEITUNG: QColor("#555555"), vg.TECHNISCH: QColor("#999999")}


def _zeit(z) -> str:
    return f"{z:%d.%m.%Y %H:%M:%S}" if z else ""


class VorgangWidget(QWidget):
    """Akte eines Vorgangs. `oeffnen(art, schluessel)` zeigt einen Vorgang; `vorgang_gewaehlt` meldet Doppelklicks
    auf verknüpfte Vorgänge (art, schluessel)."""

    vorgang_gewaehlt = pyqtSignal(str, str)
    SPALTEN = ["Zeitpunkt", "Ebene", "Aktion", "Beschreibung", "Begründung", "Akteur", "Quelle"]

    def __init__(self, ctx, parent=None, sicht: str = "fachlich"):
        super().__init__(parent)
        self.ctx = ctx
        self.vorgang: vg.Vorgang | None = None
        self.eintraege: list[dict] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.lbl_kopf = QLabel()
        self.lbl_kopf.setTextFormat(Qt.RichText)  # Werte maskiert (#449)
        self.lbl_kopf.setWordWrap(True)
        self.lbl_kopf.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lbl_kopf)
        zeile = QHBoxLayout()
        zeile.addWidget(QLabel("Sicht:"))
        self.cb_sicht = QComboBox()
        for code, text in vg.SICHT_TEXT.items():
            self.cb_sicht.addItem(text, code)
        self.cb_sicht.setCurrentIndex(max(0, self.cb_sicht.findData(sicht)))
        self.cb_sicht.setToolTip("fachlich: Prozessschritte · Bearbeitung: Änderungen alt → neu · technisch: jede "
                                 "Datenbankänderung")
        self.cb_sicht.currentIndexChanged.connect(lambda _i: self.laden())
        zeile.addWidget(self.cb_sicht)
        self.ed_suche = QLineEdit()
        self.ed_suche.setPlaceholderText("Suchen in Aktion, Beschreibung, Begründung, Akteur …")
        self.ed_suche.setClearButtonEnabled(True)
        self.ed_suche.textChanged.connect(lambda _t: self.laden())
        zeile.addWidget(self.ed_suche, 1)
        self.btn_csv = QPushButton("CSV …")
        self.btn_csv.setToolTip("Angezeigte Einträge als CSV speichern")
        self.btn_csv.clicked.connect(lambda _c=False: self.exportieren())
        zeile.addWidget(self.btn_csv)
        self.btn_pdf = QPushButton("Auszug (PDF) …")
        self.btn_pdf.setToolTip("Vorgangsauszug der angezeigten Sicht als PDF – z. B. für die Akte oder eine Auskunft; "
                                "beim Vertrag auf Wunsch auch als Dokument am Vertrag")
        self.btn_pdf.clicked.connect(lambda _c=False: self.auszug_speichern())
        zeile.addWidget(self.btn_pdf)
        lay.addLayout(zeile)

        teiler = QSplitter(Qt.Vertical)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setWordWrap(True)
        self.tbl.itemSelectionChanged.connect(self._details)
        teiler.addWidget(self.tbl)
        unten = QWidget()
        ulay = QHBoxLayout(unten)
        ulay.setContentsMargins(0, 0, 0, 0)
        self.txt_details = QTextBrowser()
        self.txt_details.setOpenLinks(False)
        ulay.addWidget(self.txt_details, 3)
        rechts = QVBoxLayout()
        rechts.addWidget(QLabel("Verknüpfte Vorgänge (Doppelklick öffnet):"))
        self.lst_verknuepft = QListWidget()
        self.lst_verknuepft.itemDoubleClicked.connect(self._verknuepft_oeffnen)
        rechts.addWidget(self.lst_verknuepft, 1)
        ulay.addLayout(rechts, 2)
        teiler.addWidget(unten)
        teiler.setStretchFactor(0, 3)
        teiler.setStretchFactor(1, 1)
        lay.addWidget(teiler, 1)
        self._leer("Kein Objekt gewählt.")

    @property
    def dienst(self) -> vg.VorgangService:
        return self.ctx.vorgaenge

    def _leer(self, text: str):
        self.vorgang = None
        self.eintraege = []
        self.lbl_kopf.setText(text)
        self.tbl.setRowCount(0)
        self.txt_details.clear()
        self.lst_verknuepft.clear()
        self.btn_csv.setEnabled(False)
        self.btn_pdf.setEnabled(False)

    def oeffnen(self, objekt_art: str, schluessel) -> vg.Vorgang | None:
        """Vorgang des Objekts zeigen. Ein Vorgang entsteht mit der ersten Aktion; ohne Aktionen (z. B. ein nie
        verpachtetes Flurstück) zeigt die Akte das und die verknüpften Vorgänge."""
        if schluessel in (None, ""):
            self._leer("Kein Objekt gewählt.")
            return None
        try:
            self.vorgang = self.dienst.vorgang(objekt_art, schluessel)
        except Exception as exc:  # noqa: BLE001 – z. B. Datenbank-Update steht aus
            self._leer(f"<span style='color:#b03a2e;'>Vorgang nicht verfügbar: {esc(exc)}</span>")
            return None
        if self.vorgang is None:
            self._leer(f"{esc(vg.OBJEKT_TEXT.get(objekt_art, objekt_art))} {esc(schluessel)}: noch kein Vorgang – es wurde "
                       "bisher keine Aktion erfasst.")
            bezug = vg.Vorgang(0, "", objekt_art, str(schluessel).strip(), "", None)
        else:
            self.laden()
            bezug = self.vorgang
        self.lst_verknuepft.clear()
        try:
            for x in self.dienst.verknuepfte(bezug):
                item = QListWidgetItem(f"{x['beziehung']}: {x['bezeichnung'] or x['schluessel']}")
                item.setData(Qt.UserRole, (x["objekt_art"], x["schluessel"]))
                self.lst_verknuepft.addItem(item)
        except Exception:  # noqa: BLE001
            pass
        return self.vorgang

    def sicht(self) -> str:
        return self.cb_sicht.currentData()

    def laden(self):
        v = self.vorgang
        if v is None:
            return
        try:
            self.eintraege = self.dienst.aktionen(v.id, vg.SICHTEN[self.sicht()], self.ed_suche.text().strip())
            anzahl = self.dienst.anzahl_je_ebene(v.id)
        except Exception as exc:  # noqa: BLE001
            self._leer(f"<span style='color:#b03a2e;'>{esc(exc)}</span>")
            return
        status = (f"abgeschlossen am {v.abgeschlossen_am:%d.%m.%Y}" + (f" – {esc(v.abschlussgrund)}" if v.abschlussgrund
                                                                         else "")) if v.abgeschlossen_am else "offen"
        self.lbl_kopf.setText(
            f"<b>{esc(v.vorgangsnummer)}</b> · {vg.OBJEKT_TEXT[v.objekt_art]} <b>{esc(v.bezeichnung or v.objekt_schluessel)}</b>"
            f" · eröffnet am {v.eroeffnet_am:%d.%m.%Y} · {status}<br>"
            f"<span style='color:#555;'>{anzahl.get(vg.FACHLICH, 0)} fachliche, {anzahl.get(vg.BEARBEITUNG, 0)} "
            f"Bearbeitungs- und {anzahl.get(vg.TECHNISCH, 0)} technische Einträge – angezeigt: "
            f"{len(self.eintraege)}</span>")
        self.tbl.setRowCount(len(self.eintraege))
        for r, e in enumerate(self.eintraege):
            akteur = e["akteur_name"] or e["akteur"]
            werte = [_zeit(e["zeitpunkt"]), vg.EBENE_TEXT.get(e["ebene"], e["ebene"]), e["aktion_text"],
                     e["text"] or "", e["grund"] or "", akteur, e["quelle"] or ""]
            for c, w in enumerate(werte):
                item = QTableWidgetItem(w)
                item.setToolTip(w)
                if c in (1, 2):
                    item.setForeground(EBENE_FARBE.get(e["ebene"], QColor("black")))
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        kopf = self.tbl.horizontalHeader()
        for c, breite in ((2, 220), (3, 420), (4, 220), (5, 160), (6, 160)):
            kopf.resizeSection(c, min(kopf.sectionSize(c), breite))
        kopf.setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl.resizeRowsToContents()
        if self.eintraege:
            self.tbl.selectRow(len(self.eintraege) - 1)  # jüngster Eintrag
        else:
            self.txt_details.setHtml("<i>Keine Einträge in dieser Sicht.</i>")
        self.btn_csv.setEnabled(bool(self.eintraege))
        self.btn_pdf.setEnabled(True)

    def markiert(self) -> dict | None:
        r = self.tbl.currentRow()
        return self.eintraege[r] if 0 <= r < len(self.eintraege) and self.tbl.selectedItems() else None

    def _details(self):
        e = self.markiert()
        if e is None:
            return
        zeilen = [f"<b>{esc(e['aktion_text'])}</b> ({esc(vg.EBENE_TEXT.get(e['ebene'], e['ebene']))}) – "
                  f"{_zeit(e['zeitpunkt'])}",
                  f"Akteur: {esc(e['akteur_name'] or e['akteur'])} (Anmeldung {esc(e['akteur'])}, "
                  f"Datenbank {esc(e['db_benutzer'])})",
                  f"Quelle: {esc(e['quelle'] or '–')} · Geschäftsvorfall {esc(e['geschaeftsvorfall'])}"]
        if e["text"]:
            zeilen.append(f"Beschreibung: {esc(e['text'])}")
        if e["grund"]:
            zeilen.append(f"Begründung: {esc(e['grund'])}")
        html = "<br>".join(zeilen)
        if e["details"]:
            html += "<pre style='font-size:9pt;'>" + esc(json.dumps(e["details"], ensure_ascii=False, indent=2,
                                                                    default=str)[:6000]) + "</pre>"
        try:
            fall = [x for x in self.dienst.geschaeftsvorfall(e["geschaeftsvorfall"]) if x["id"] != e["id"]]
        except Exception:  # noqa: BLE001
            fall = []
        fall = [x for x in fall if x["ebene"] != vg.TECHNISCH or self.sicht() in ("komplett", "technisch")]
        if fall:
            html += "<b>Im selben Geschäftsvorfall:</b><ul>" + "".join(
                f"<li>{esc(x['vorgangsnummer'])} ({vg.OBJEKT_TEXT[x['objekt_art']]} {esc(x['bezeichnung'] or '')}): "
                f"{esc(x['text'] or x['aktion'])}</li>" for x in fall[:30]) + "</ul>"
        self.txt_details.setHtml(html)

    def _verknuepft_oeffnen(self, item: QListWidgetItem):
        art, schluessel = item.data(Qt.UserRole)
        self.vorgang_gewaehlt.emit(art, schluessel)

    def auszug_speichern(self, pfad: str | None = None, ablegen: bool | None = None) -> Path | None:
        """Vorgangsauszug der angezeigten Sicht als PDF; beim Vertrag auf Wunsch (`ablegen`, sonst Rückfrage) auch als
        sonstiges Dokument am Vertrag."""
        from datetime import date

        from qgis.PyQt.QtWidgets import QMessageBox

        from . import vorgang_auszug as va

        v = self.vorgang
        if v is None:
            return None
        if not isinstance(pfad, str):
            pfad, _ = QFileDialog.getSaveFileName(self, "Vorgangsauszug speichern",
                                                  f"Vorgangsauszug_{v.vorgangsnummer}.pdf", "PDF (*.pdf)")
            if not pfad:
                return None
        ziel = Path(pfad).with_suffix(".pdf")
        gemeinde, logo = "", None
        try:
            gemeinde = self.ctx.vertragstext.verpaechter().get("name") or ""
            from .vertragstext_stammdaten import logo_png
            logo = logo_png(self.ctx.stammdaten)
        except Exception:  # noqa: BLE001 – ohne Kopfangaben weiter
            pass
        try:
            integritaet = vorgang_anker.pruefen(self.dienst, self.dienst.db.config)  # mit Anker (#463)
        except Exception:  # noqa: BLE001
            integritaet = None
        verknuepft = []
        try:
            verknuepft = self.dienst.verknuepfte(v)
        except Exception:  # noqa: BLE001
            pass
        rumpf = va.auszug_html(v, self.eintraege, self.sicht(), verknuepft, gemeinde, logo, integritaet)
        ziel.write_bytes(va.auszug_pdf(rumpf, v, gemeinde))
        if v.objekt_art == vg.VERTRAG and not v.abgeschlossen_am:
            if ablegen is None:
                ablegen = QMessageBox.question(
                    self, "Vorgangsauszug", f"Auszug gespeichert: {ziel}\n\nAuch als Dokument am Vertrag "
                    f"{v.bezeichnung} ablegen?") == QMessageBox.Yes
            if ablegen:
                self.ctx.dokumente.add_sonstiges(int(v.objekt_schluessel), ziel, f"Vorgangsauszug {v.vorgangsnummer}",
                                                 date.today(), f"Sicht: {vg.SICHT_TEXT.get(self.sicht(), '')}")
                self.ctx.data_changed.emit()
        self.ctx.message("Vorgang", f"Vorgangsauszug gespeichert: {ziel}", "success")
        return ziel

    def exportieren(self, pfad: str | None = None) -> Path | None:
        if not self.vorgang or not self.eintraege:
            return None
        if not isinstance(pfad, str):
            pfad, _ = QFileDialog.getSaveFileName(self, "Vorgang speichern", f"{self.vorgang.vorgangsnummer}.csv",
                                                  "CSV (*.csv)")
            if not pfad:
                return None
        ziel = Path(pfad).with_suffix(".csv")
        from pachtkern.vorgang_auszug import auszug_csv  # gemeinsam mit der Web-Anwendung (#312)

        # auszug_csv beginnt mit einem BOM – „utf-8“ schreibt ihn genau einmal (wie früher „utf-8-sig“)
        ziel.write_text(auszug_csv(self.vorgang, self.eintraege), encoding="utf-8", newline="")
        return ziel


class VorgangDialog(QDialog):
    """Vorgangsakte in einem eigenen Fenster; verknüpfte Vorgänge öffnen sich darin (mit „Zurück“)."""

    def __init__(self, ctx, objekt_art: str, schluessel, parent=None, sicht: str = "fachlich"):
        super().__init__(parent)
        self.setWindowTitle("Vorgang")
        self.resize(1100, 680)
        self._verlauf: list[tuple[str, str]] = []
        lay = QVBoxLayout(self)
        self.akte = VorgangWidget(ctx, self, sicht)
        self.akte.vorgang_gewaehlt.connect(self.wechseln)
        lay.addWidget(self.akte, 1)
        knoepfe = QDialogButtonBox(QDialogButtonBox.Close)
        knoepfe.button(QDialogButtonBox.Close).setText("Schließen")
        self.btn_zurueck = knoepfe.addButton("◀ Zurück", QDialogButtonBox.ActionRole)
        self.btn_zurueck.clicked.connect(lambda _c=False: self.zurueck())
        knoepfe.rejected.connect(self.reject)
        lay.addWidget(knoepfe)
        hilfe_einbauen(self, "vorgang")
        self.wechseln(objekt_art, str(schluessel), merken=False)

    def wechseln(self, objekt_art: str, schluessel: str, merken: bool = True):
        if merken and getattr(self, "_aktuell", None):
            self._verlauf.append(self._aktuell)
        v = self.akte.oeffnen(objekt_art, schluessel)
        self.setWindowTitle(f"Vorgang {v.titel}" if v else "Vorgang")
        self._aktuell = (objekt_art, str(schluessel))
        self.btn_zurueck.setEnabled(bool(self._verlauf))

    def zurueck(self):
        if self._verlauf:
            art, schluessel = self._verlauf.pop()
            self.wechseln(art, schluessel, merken=False)


def vorgang_zeigen(ctx, objekt_art: str, schluessel, parent=None) -> VorgangDialog:
    """Vorgangsakte nicht modal öffnen."""
    dlg = VorgangDialog(ctx, objekt_art, schluessel, parent)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    dlg.show()
    return dlg


class VorgangPanel(BasePanel):
    """Detail-Tab „Vorgang“: die Akte des gewählten Vertrags."""

    panel_id = "vorgang"
    hilfe_id = "vorgang"
    title = "Vorgang"
    tooltip = ("Lückenlose Dokumentation des Vertrags: alle Aktionen chronologisch – Flächenänderungen, Beenden und "
               "Löschen, Vertragswechsel, Fortführungen, Dokumente, Änderungen (fachlich, Bearbeitung, technisch)")
    icon_name = "tab_historie"
    order = 30

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.akte = VorgangWidget(ctx, self)
        self.akte.vorgang_gewaehlt.connect(lambda art, s: vorgang_zeigen(self.ctx, art, s, self))
        lay.addWidget(self.akte)
        ctx.vertrag_selected.connect(lambda _v: self.refresh())

    def refresh(self):
        v = self.ctx.current_vertrag
        if not v or not self.ctx.connected or getattr(self.ctx, "vorgaenge", None) is None:
            self.akte._leer("Kein Vertrag ausgewählt.")
            self.badge_changed.emit(self.title)
            return
        self.akte.oeffnen(vg.VERTRAG, v["id"])
        n = len(self.akte.eintraege)
        self.badge_changed.emit(f"{self.title} ({n})" if n else self.title)
