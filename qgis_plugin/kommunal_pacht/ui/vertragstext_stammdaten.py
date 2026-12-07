# -*- coding: utf-8 -*-
"""
Stammdaten des Vertragsgenerators (Issue #152, Teil 2): Seiten „Vertragsvorlagen“ (mit den Angaben zum Verpächter)
und „Textbausteine“ samt Bearbeitungsdialogen. Änderungen an Vorlagen und Bausteinen gelten sofort; die Angaben
zum Verpächter werden mit „OK“ des Stammdaten-Dialogs gespeichert.
"""

import getpass
from pathlib import Path

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pachtkern import vertragstext as vt
from ..core import vertragstext_satz as vs
from ..core.lageplan import lese_logo
from pachtkern.vertragsarten import VertragsartService
from .hilfe_fenster import hilfe_einbauen
from .stammdaten_dialog import StammdatenSeite, VertragsartenSeite, register_stammdaten_seite
from .texteditor import TextEditor, png_aus_bild


def logo_png(stammdaten) -> bytes | None:
    """Logo aus den Stammdaten als PNG (SVG wird gerastert) – für Kopfzeile und Editor."""
    try:
        logo = lese_logo(stammdaten)
    except Exception:  # noqa: BLE001
        return None
    if not logo:
        return None
    from qgis.PyQt.QtCore import QByteArray
    from qgis.PyQt.QtGui import QImage, QPainter
    if logo["endung"] == "svg":
        from qgis.PyQt.QtSvg import QSvgRenderer
        r = QSvgRenderer(QByteArray(logo["daten"]))
        hoehe = 240
        breite = max(1, round(hoehe * float(logo["breite"]) / float(logo["hoehe"] or 1)))
        bild = QImage(breite, hoehe, QImage.Format_ARGB32)
        bild.fill(Qt.transparent)
        maler = QPainter(bild)
        r.render(maler)
        maler.end()
    else:
        bild = QImage.fromData(logo["daten"])
    return png_aus_bild(bild) if not bild.isNull() else None


def pdf_oeffnen(daten: bytes, name: str) -> Path:
    """PDF in eine temporäre Datei schreiben und mit dem Standardprogramm öffnen (Vorschau)."""
    from ..core import datei_oeffnen

    ziel = datei_oeffnen.temp_kopie(f"{name}.pdf", daten)  # bereinigter Name, eigenes Verzeichnis (Issue #443)
    datei_oeffnen.mit_standardprogramm_oeffnen(ziel)
    return ziel


def _arten(stammdaten) -> list[dict]:
    try:
        return VertragsartService(stammdaten.db).liste()
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------------------
# Textbausteine
# ---------------------------------------------------------------------------
class BausteinDialog(QDialog):
    """Textbaustein anlegen bzw. ändern; ein geänderter Text wird eine neue Version."""

    def __init__(self, dienst: vt.VertragstextService, stammdaten, baustein_id: int | None = None,
                 vorlage: dict | None = None, parent=None):
        super().__init__(parent)
        self.dienst = dienst
        self.baustein_id = baustein_id
        self.gespeichert_id: int | None = None
        b = dienst.baustein(baustein_id) if baustein_id else (vorlage or {})
        self.setWindowTitle(f"Textbaustein bearbeiten – {b.get('bezeichnung')}" if baustein_id else "Neuer Textbaustein")
        self.resize(900, 680)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_bezeichnung = QLineEdit(b.get("bezeichnung") or "")
        self.ed_bezeichnung.setPlaceholderText("z. B. „Pachtzins – pauschal, jährlich im Voraus“")
        form.addRow("Bezeichnung:*", self.ed_bezeichnung)
        self.cb_typ = QComboBox()
        for code, titel in vt.ABSCHNITT_TYPEN:
            self.cb_typ.addItem(titel, code)
        self.cb_typ.setCurrentIndex(max(0, self.cb_typ.findData(b.get("abschnitt_typ") or "PACHTZINS")))
        form.addRow("Abschnitt:", self.cb_typ)
        self.lst_arten = QListWidget()
        self.lst_arten.setMaximumHeight(90)
        self.lst_arten.setToolTip("Keine Vertragsart angehakt: der Baustein gilt für alle Vertragsarten")
        gewaehlt = set(b.get("vertragsarten") or [])
        for a in _arten(stammdaten):
            item = QListWidgetItem(a["bezeichnung"])
            item.setData(Qt.UserRole, a["code"])
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            item.setCheckState(Qt.Checked if a["code"] in gewaehlt else Qt.Unchecked)
            self.lst_arten.addItem(item)
        form.addRow("Vertragsarten:", self.lst_arten)
        self.chk_aktiv = QCheckBox("aktiv (im Editor wählbar)")
        self.chk_aktiv.setChecked(bool(b.get("aktiv", True)))
        form.addRow("", self.chk_aktiv)
        self.cb_version = QComboBox()
        self.cb_version.setToolTip("Ältere Fassung laden – beim Speichern wird sie eine neue Version")
        self._versionen = dienst.versionen(baustein_id) if baustein_id else []
        for v in self._versionen:
            self.cb_version.addItem(f"Version {v['version']} – {v['erstellt_am']:%d.%m.%Y %H:%M} – "
                                    f"{v['bearbeiter'] or ''}", v["version"])
        self.cb_version.setEnabled(len(self._versionen) > 1)
        self.cb_version.activated.connect(self._version_laden)
        form.addRow("Version:", self.cb_version)
        lay.addLayout(form)
        self.editor = TextEditor(self, logo_quelle=lambda: logo_png(stammdaten), beispiel_werte=vs.MUSTERWERTE)
        self.editor.set_html(b.get("inhalt_html") or "")
        lay.addWidget(self.editor, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("Speichern")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self._speichern)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        hilfe_einbauen(self, "textbausteine")

    def vertragsarten(self) -> list[str]:
        return [self.lst_arten.item(i).data(Qt.UserRole) for i in range(self.lst_arten.count())
                if self.lst_arten.item(i).checkState() == Qt.Checked]

    def _version_laden(self, _i=None):
        nr = self.cb_version.currentData()
        v = next((x for x in self._versionen if x["version"] == nr), None)
        if v:
            self.editor.set_html(v["inhalt_html"])
            self.editor.edit.document().setModified(True)

    def _speichern(self):
        try:
            self.gespeichert_id = self.dienst.baustein_speichern(
                self.baustein_id, self.ed_bezeichnung.text(), self.cb_typ.currentData(), self.editor.html(),
                self.vertragsarten(), self.chk_aktiv.isChecked(), bearbeiter=getpass.getuser())
        except ValueError as exc:
            QMessageBox.warning(self, "Textbaustein", str(exc))
            return
        self.accept()


def _nur_web(dienst: vt.VertragstextService) -> bool:
    """Werden Vertragstexte nur noch im Web bearbeitet (#310)? Dann zeigen diese Seiten nur an."""
    try:
        return dienst.nur_im_web()
    except Exception:  # noqa: BLE001 – Datenbank-Update erforderlich: die Seite meldet das selbst
        return False


def _web_hinweis() -> QLabel:
    hinweis = QLabel(f"<b>{vt.NUR_WEB_HINWEIS}</b>")
    hinweis.setWordWrap(True)
    hinweis.setObjectName("nur_web_hinweis")
    hinweis.setStyleSheet("background:#fff4e5; border:1px solid #e0b060; padding:6px;")
    return hinweis


class TextbausteineSeite(StammdatenSeite):
    """Textbausteine für die Abschnitte der Vertragsvorlagen (Issue #152)."""

    titel = "Textbausteine"
    HEADERS = ["Bezeichnung", "Abschnitt", "Vertragsarten", "Version", "Geändert", "Aktiv"]

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self.dienst = vt.VertragstextService(stammdaten.db)
        self.nur_lesen = _nur_web(self.dienst)
        self._rows: list[dict] = []
        lay = QVBoxLayout(self)
        if self.nur_lesen:
            lay.addWidget(_web_hinweis())
        hint = QLabel("Textbausteine füllen die Abschnitte der Vertragsvorlagen. Platzhalter wie «Pächter.Name» werden "
                      "aus dem Vertrag gefüllt. Jede Änderung am Text wird eine neue Version; Verträge behalten ihre "
                      "Kopie.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        filt = QHBoxLayout()
        self.cb_typ = QComboBox()
        self.cb_typ.addItem("alle Abschnitte", None)
        for code, titel in vt.ABSCHNITT_TYPEN:
            self.cb_typ.addItem(titel, code)
        self.cb_art = QComboBox()
        self.cb_art.addItem("alle Vertragsarten", None)
        for a in _arten(stammdaten):
            self.cb_art.addItem(a["bezeichnung"], a["code"])
        self.chk_inaktive = QCheckBox("inaktive anzeigen")
        for w in (self.cb_typ, self.cb_art):
            w.currentIndexChanged.connect(lambda _i: self.laden())
        self.chk_inaktive.toggled.connect(lambda _c: self.laden())
        filt.addWidget(self.cb_typ)
        filt.addWidget(self.cb_art)
        filt.addWidget(self.chk_inaktive)
        filt.addStretch(1)
        lay.addLayout(filt)
        self.tbl = QTableWidget(0, len(self.HEADERS))
        self.tbl.setHorizontalHeaderLabels(self.HEADERS)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl.doubleClicked.connect(lambda _i: self.bearbeiten())
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        lay.addWidget(self.tbl, 1)
        row = QHBoxLayout()
        self.btn_neu = QPushButton("Neu …")
        self.btn_bearbeiten = QPushButton("Bearbeiten …")
        self.btn_kopieren = QPushButton("Kopieren …")
        self.btn_aktiv = QPushButton("Deaktivieren")
        for b, slot in ((self.btn_neu, self.neu), (self.btn_bearbeiten, self.bearbeiten),
                        (self.btn_kopieren, self.kopieren), (self.btn_aktiv, self.aktiv_umschalten)):
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._knoepfe()

    def laden(self, markiert: int | None = None):
        markiert = markiert or (self.ausgewaehlt() or {}).get("id")
        try:
            self._rows = self.dienst.liste_bausteine(self.cb_typ.currentData(), self.cb_art.currentData(),
                                                     nur_aktive=not self.chk_inaktive.isChecked())
        except Exception as exc:  # noqa: BLE001 – Datenbank-Update erforderlich
            self.setToolTip(str(exc))
            self.setEnabled(False)
            return
        namen = {a["code"]: a["bezeichnung"] for a in _arten(self.stammdaten)}
        self.tbl.setRowCount(len(self._rows))
        for r, b in enumerate(self._rows):
            arten = ", ".join(namen.get(c, c) for c in b["vertragsarten"]) or "alle"
            werte = [b["bezeichnung"], vt.TYP_TITEL.get(b["abschnitt_typ"], b["abschnitt_typ"]), arten, str(b["version"]),
                     f"{b['geaendert_am']:%d.%m.%Y} {b['bearbeiter'] or ''}", "✔" if b["aktiv"] else "–"]
            for c, wert in enumerate(werte):
                item = QTableWidgetItem(wert)
                if not b["aktiv"]:
                    item.setForeground(Qt.gray)
                self.tbl.setItem(r, c, item)
        zeile = next((r for r, b in enumerate(self._rows) if b["id"] == markiert), -1)
        if zeile >= 0:
            self.tbl.selectRow(zeile)
        self._knoepfe()

    def ausgewaehlt(self) -> dict | None:
        if not self.tbl.selectionModel() or not self.tbl.selectionModel().selectedRows():
            return None
        r = self.tbl.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def markieren(self, baustein_id: int):
        zeile = next((r for r, b in enumerate(self._rows) if b["id"] == baustein_id), -1)
        if zeile >= 0:
            self.tbl.selectRow(zeile)

    def _knoepfe(self):
        b = self.ausgewaehlt()
        for w in (self.btn_bearbeiten, self.btn_kopieren, self.btn_aktiv):
            w.setEnabled(bool(b))
        self.btn_aktiv.setText("Aktivieren" if b and not b["aktiv"] else "Deaktivieren")
        if self.nur_lesen:  # ansehen ja, ändern nein (#310)
            self.btn_bearbeiten.setText("Ansehen …")
            for w in (self.btn_neu, self.btn_kopieren, self.btn_aktiv):
                w.setEnabled(False)

    def _dialog(self, baustein_id=None, vorlage=None) -> BausteinDialog:
        return BausteinDialog(self.dienst, self.stammdaten, baustein_id, vorlage, self)

    def neu(self):
        dlg = self._dialog(vorlage={"abschnitt_typ": self.cb_typ.currentData() or "PACHTZINS",
                                    "vertragsarten": [self.cb_art.currentData()] if self.cb_art.currentData() else []})
        if dlg.exec_() == QDialog.Accepted:
            self.laden(dlg.gespeichert_id)

    def bearbeiten(self):
        b = self.ausgewaehlt()
        if b:
            dlg = self._dialog(b["id"])
            if dlg.exec_() == QDialog.Accepted:
                self.laden(b["id"])

    def kopieren(self):
        b = self.ausgewaehlt()
        if b:
            dlg = self._dialog(vorlage=dict(b, bezeichnung=f"{b['bezeichnung']} (Kopie)"))
            if dlg.exec_() == QDialog.Accepted:
                self.laden(dlg.gespeichert_id)

    def aktiv_umschalten(self):
        b = self.ausgewaehlt()
        if b:
            self.dienst.baustein_speichern(b["id"], b["bezeichnung"], b["abschnitt_typ"], b["inhalt_html"],
                                           b["vertragsarten"], not b["aktiv"], bearbeiter=getpass.getuser())
            if b["aktiv"] and not self.chk_inaktive.isChecked():
                self.chk_inaktive.setChecked(True)
            self.laden(b["id"])


# ---------------------------------------------------------------------------
# Vertragsvorlagen
# ---------------------------------------------------------------------------
SP_TITEL, SP_TYP, SP_BAUSTEIN, SP_PFLICHT, SP_NUMMER = range(5)


class VorlageDialog(QDialog):
    """Vertragsvorlage: Abschnitte (mit Standard-Baustein) und Seitenlayout; Vorschau als PDF mit Musterwerten."""

    def __init__(self, dienst: vt.VertragstextService, stammdaten, vorlage_id: int | None = None,
                 kopie_von: int | None = None, parent=None):
        super().__init__(parent)
        self.dienst = dienst
        self.stammdaten = stammdaten
        quelle = dienst.vorlage(vorlage_id or kopie_von) if (vorlage_id or kopie_von) else {
            "bezeichnung": "", "vertragsart_code": None, "titel": "", "aktiv": True,
            "layout": vs.standard_layout(), "abschnitte": []}
        self.vorlage_id = vorlage_id
        self.gespeichert_id: int | None = None
        if kopie_von:
            quelle = dict(quelle, bezeichnung=f"{quelle['bezeichnung']} (Kopie)")
        self.setWindowTitle(f"Vertragsvorlage bearbeiten – {quelle['bezeichnung']}" if vorlage_id
                            else "Neue Vertragsvorlage")
        self.resize(980, 720)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_bezeichnung = QLineEdit(quelle["bezeichnung"])
        form.addRow("Bezeichnung:*", self.ed_bezeichnung)
        self.cb_art = QComboBox()
        self.cb_art.addItem("alle Vertragsarten", None)
        for a in _arten(stammdaten):
            self.cb_art.addItem(a["bezeichnung"], a["code"])
        self.cb_art.setCurrentIndex(max(0, self.cb_art.findData(quelle["vertragsart_code"])))
        self.cb_art.currentIndexChanged.connect(lambda _i: self._bausteine_neu())
        form.addRow("Vertragsart:", self.cb_art)
        self.ed_titel = QLineEdit(quelle.get("titel") or "")
        self.ed_titel.setPlaceholderText("Überschrift des Vertrags, z. B. „Landpachtvertrag“")
        form.addRow("Titel:", self.ed_titel)
        self.chk_aktiv = QCheckBox("aktiv (im Editor wählbar)")
        self.chk_aktiv.setChecked(bool(quelle.get("aktiv", True)))
        form.addRow("", self.chk_aktiv)
        lay.addLayout(form)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._abschnitte_tab(quelle["abschnitte"]), "Abschnitte")
        self.tabs.addTab(self._layout_tab(quelle["layout"]), "Seitenlayout")
        lay.addWidget(self.tabs, 1)

        zeile = QHBoxLayout()
        self.btn_vorschau = QPushButton("Vorschau (PDF) …")
        self.btn_vorschau.setToolTip("Vertrag aus den Standard-Bausteinen mit Musterwerten als PDF anzeigen")
        self.btn_vorschau.clicked.connect(self.vorschau)
        zeile.addWidget(self.btn_vorschau)
        zeile.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("Speichern")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self._speichern)
        self.buttons.rejected.connect(self.reject)
        zeile.addWidget(self.buttons)
        lay.addLayout(zeile)
        hilfe_einbauen(self, "vertragsvorlagen")

    # --- Abschnitte ----------------------------------------------------
    def _abschnitte_tab(self, abschnitte: list[dict]) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(["Titel", "Abschnitt", "Standard-Baustein", "Pflicht", "§-Nummer"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        kopf = self.tbl.horizontalHeader()
        kopf.setSectionResizeMode(SP_TITEL, QHeaderView.Stretch)
        kopf.setSectionResizeMode(SP_BAUSTEIN, QHeaderView.Stretch)
        lay.addWidget(self.tbl, 1)
        for a in abschnitte:
            self.abschnitt_hinzufuegen(a)
        row = QHBoxLayout()
        for text, slot in (("Abschnitt hinzufügen", lambda: self.abschnitt_hinzufuegen()),
                           ("Entfernen", self.abschnitt_entfernen), ("▲", lambda: self.verschieben(-1)),
                           ("▼", lambda: self.verschieben(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    def abschnitt_hinzufuegen(self, a: dict | None = None):
        a = a or {"titel": "", "abschnitt_typ": "SONSTIGES", "pflicht": True, "nummeriert": True,
                  "standard_baustein_id": None}
        r = self.tbl.rowCount()
        self.tbl.insertRow(r)
        self.tbl.setItem(r, SP_TITEL, QTableWidgetItem(a["titel"]))
        cb_typ = QComboBox()
        for code, titel in vt.ABSCHNITT_TYPEN:
            cb_typ.addItem(titel, code)
        cb_typ.setCurrentIndex(max(0, cb_typ.findData(a["abschnitt_typ"])))
        self.tbl.setCellWidget(r, SP_TYP, cb_typ)
        cb_b = QComboBox()
        self.tbl.setCellWidget(r, SP_BAUSTEIN, cb_b)
        self._bausteine_fuellen(cb_b, a["abschnitt_typ"], a.get("standard_baustein_id"))
        cb_typ.currentIndexChanged.connect(lambda _i, t=cb_typ, b=cb_b: self._typ_geaendert(t, b))
        for spalte, wert in ((SP_PFLICHT, a.get("pflicht", True)), (SP_NUMMER, a.get("nummeriert", True))):
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            item.setCheckState(Qt.Checked if wert else Qt.Unchecked)
            self.tbl.setItem(r, spalte, item)
        if not a["titel"]:
            self.tbl.setCurrentCell(r, SP_TITEL)
        return r

    def _typ_geaendert(self, cb_typ: QComboBox, cb_b: QComboBox):
        r = next(i for i in range(self.tbl.rowCount()) if self.tbl.cellWidget(i, SP_TYP) is cb_typ)
        titel = self.tbl.item(r, SP_TITEL)
        if titel is not None and not titel.text().strip():
            titel.setText(cb_typ.currentText())
        self._bausteine_fuellen(cb_b, cb_typ.currentData(), None)

    def _bausteine_fuellen(self, cb: QComboBox, typ: str, gewaehlt: int | None):
        cb.clear()
        cb.addItem("– leer –", None)
        for b in self.dienst.liste_bausteine(typ, self.cb_art.currentData()):
            cb.addItem(b["bezeichnung"], b["id"])
        if gewaehlt and cb.findData(gewaehlt) < 0:  # z. B. inaktiv oder andere Vertragsart: bleibt wählbar
            try:
                cb.addItem(self.dienst.baustein(gewaehlt)["bezeichnung"] + " (nicht passend)", gewaehlt)
            except ValueError:
                gewaehlt = None
        cb.setCurrentIndex(max(0, cb.findData(gewaehlt)))

    def _bausteine_neu(self):
        for r in range(self.tbl.rowCount()):
            self._bausteine_fuellen(self.tbl.cellWidget(r, SP_BAUSTEIN), self.tbl.cellWidget(r, SP_TYP).currentData(),
                                    self.tbl.cellWidget(r, SP_BAUSTEIN).currentData())

    def abschnitte(self) -> list[dict]:
        return [{"titel": (self.tbl.item(r, SP_TITEL).text() if self.tbl.item(r, SP_TITEL) else "").strip(),
                 "abschnitt_typ": self.tbl.cellWidget(r, SP_TYP).currentData(),
                 "standard_baustein_id": self.tbl.cellWidget(r, SP_BAUSTEIN).currentData(),
                 "pflicht": self.tbl.item(r, SP_PFLICHT).checkState() == Qt.Checked,
                 "nummeriert": self.tbl.item(r, SP_NUMMER).checkState() == Qt.Checked}
                for r in range(self.tbl.rowCount())]

    def abschnitt_entfernen(self):
        r = self.tbl.currentRow()
        if r >= 0:
            self.tbl.removeRow(r)

    def verschieben(self, schritt: int):
        r = self.tbl.currentRow()
        ziel = r + schritt
        if r < 0 or not 0 <= ziel < self.tbl.rowCount():
            return
        alle = self.abschnitte()
        alle[r], alle[ziel] = alle[ziel], alle[r]
        self.tbl.setRowCount(0)
        for a in alle:
            self.abschnitt_hinzufuegen(a)
        self.tbl.selectRow(ziel)

    # --- Layout --------------------------------------------------------
    def _layout_tab(self, layout: dict) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        links = QFormLayout()
        self.sp = {}
        for schluessel, text in (("rand_links_mm", "Rand links"), ("rand_rechts_mm", "Rand rechts"),
                                 ("rand_oben_mm", "Rand oben"), ("rand_unten_mm", "Rand unten"),
                                 ("kopf_hoehe_mm", "Höhe Kopfzeile"), ("fuss_hoehe_mm", "Höhe Fußzeile")):
            sp = QDoubleSpinBox()
            sp.setRange(0, 80)
            sp.setDecimals(1)
            sp.setSuffix(" mm")
            sp.setValue(float(layout.get(schluessel, 0)))
            self.sp[schluessel] = sp
            links.addRow(f"{text}:", sp)
        self.cb_schrift = QFontComboBox()
        self.cb_schrift.setCurrentFont(QFont(layout.get("schrift") or "Sans Serif"))
        links.addRow("Schrift:", self.cb_schrift)
        self.sp_groesse = QDoubleSpinBox()
        self.sp_groesse.setRange(6, 20)
        self.sp_groesse.setDecimals(1)
        self.sp_groesse.setSingleStep(0.5)
        self.sp_groesse.setSuffix(" pt")
        self.sp_groesse.setValue(float(layout.get("schriftgroesse") or 10.5))
        links.addRow("Schriftgröße:", self.sp_groesse)
        self.chk_unterschrift = QCheckBox("Unterschriftenblock am Ende")
        self.chk_unterschrift.setChecked(bool(layout.get("unterschrift")))
        self.chk_anlagen = QCheckBox("Anlagenverzeichnis am Ende")
        self.chk_anlagen.setChecked(bool(layout.get("anlagenverzeichnis")))
        self.chk_briefbogen = QCheckBox("Erste Seite mit eigenem Kopf (Briefbogen)")
        self.chk_briefbogen.setChecked(bool(layout.get("briefbogen")))
        for c in (self.chk_unterschrift, self.chk_anlagen, self.chk_briefbogen):
            links.addRow("", c)
        lay.addLayout(links)
        rechts = QVBoxLayout()
        logo = lambda: logo_png(self.stammdaten)  # noqa: E731
        self.ed_kopf = TextEditor(self, logo_quelle=logo, kompakt=True, bereich=vs.BEREICH_KOPF_FUSS,
                                  beispiel_werte=vs.MUSTERWERTE)
        self.ed_kopf.set_html(layout.get("kopf_html") or "")
        self.ed_fuss = TextEditor(self, logo_quelle=logo, kompakt=True, bereich=vs.BEREICH_KOPF_FUSS,
                                  beispiel_werte=vs.MUSTERWERTE)
        self.ed_fuss.set_html(layout.get("fuss_html") or "")
        self.ed_kopf1 = TextEditor(self, logo_quelle=logo, kompakt=True, bereich=vs.BEREICH_KOPF_FUSS,
                                   beispiel_werte=vs.MUSTERWERTE)
        self.ed_kopf1.set_html(layout.get("kopf_erste_seite_html") or "")
        for titel, ed in (("Kopfzeile (jede Seite)", self.ed_kopf), ("Fußzeile (jede Seite)", self.ed_fuss),
                          ("Kopf der ersten Seite (Briefbogen)", self.ed_kopf1)):
            grp = QGroupBox(titel)
            gl = QVBoxLayout(grp)
            gl.addWidget(ed)
            rechts.addWidget(grp)
        self.ed_kopf1.setEnabled(self.chk_briefbogen.isChecked())
        self.chk_briefbogen.toggled.connect(self.ed_kopf1.setEnabled)
        lay.addLayout(rechts, 1)
        return w

    def layout_werte(self) -> dict:
        werte = {k: sp.value() for k, sp in self.sp.items()}
        werte.update({
            "schrift": self.cb_schrift.currentFont().family(), "schriftgroesse": self.sp_groesse.value(),
            "kopf_html": vs.rumpf(self.ed_kopf.html()), "fuss_html": vs.rumpf(self.ed_fuss.html()),
            "kopf_erste_seite_html": vs.rumpf(self.ed_kopf1.html()), "briefbogen": self.chk_briefbogen.isChecked(),
            "unterschrift": self.chk_unterschrift.isChecked(), "anlagenverzeichnis": self.chk_anlagen.isChecked(),
        })
        return werte

    def daten(self) -> dict:
        return {"id": self.vorlage_id, "bezeichnung": self.ed_bezeichnung.text(),
                "vertragsart_code": self.cb_art.currentData(), "titel": self.ed_titel.text(),
                "aktiv": self.chk_aktiv.isChecked(), "layout": self.layout_werte(), "abschnitte": self.abschnitte()}

    # --- Vorschau und Speichern ---------------------------------------
    def vorschau_pdf(self) -> bytes:
        d = self.daten()
        abschnitte = []
        for a in d["abschnitte"]:
            inhalt = self.dienst.baustein(a["standard_baustein_id"])["inhalt_html"] if a["standard_baustein_id"] else ""
            abschnitte.append(vs.Abschnitt(a["titel"], inhalt, a["nummeriert"]))
        werte = dict(vs.MUSTERWERTE)
        png = logo_png(self.stammdaten)
        werte["Bild.Logo"] = vs.bild_html(png, hoehe_mm=12) if png else None
        satz = vs.zusammensetzen(abschnitte, d["layout"], werte, titel=d["titel"], anlagen=["Lageplan"])
        return vs.pdf(satz)

    def vorschau(self):
        try:
            pdf_oeffnen(self.vorschau_pdf(), "Vorschau_Vertragsvorlage")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Vorschau", f"Die Vorschau konnte nicht erzeugt werden:\n{exc}")

    def _speichern(self):
        try:
            self.gespeichert_id = self.dienst.vorlage_speichern(self.daten())
        except ValueError as exc:
            QMessageBox.warning(self, "Vertragsvorlage", str(exc))
            return
        self.accept()


class VertragsvorlagenSeite(StammdatenSeite):
    """Vertragsvorlagen je Vertragsart und Angaben zum Verpächter (Issue #152)."""

    titel = "Vertragsvorlagen"
    HEADERS = ["Bezeichnung", "Vertragsart", "Abschnitte", "Aktiv"]

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self.dienst = vt.VertragstextService(stammdaten.db)
        self.nur_lesen = _nur_web(self.dienst)
        self._rows: list[dict] = []
        lay = QVBoxLayout(self)
        if self.nur_lesen:
            lay.addWidget(_web_hinweis())
        grp = QGroupBox("Verpächter (für «Verpächter.Name», «Verpächter.Anschrift» …)")
        form = QFormLayout(grp)
        self.ed_vp = {}
        for feld, text, tip in (("name", "Name", "z. B. Gemeinde Musterstadt"),
                                ("anschrift", "Anschrift", "z. B. Rathausplatz 1, 12345 Musterstadt"),
                                ("ort", "Ort", "für „Ort, den …“ im Unterschriftenblock"),
                                ("vertreten", "Vertreten durch", "z. B. vertreten durch den Bürgermeister")):
            ed = QLineEdit()
            ed.setPlaceholderText(tip)
            ed.setReadOnly(self.nur_lesen)
            self.ed_vp[feld] = ed
            form.addRow(f"{text}:", ed)
        lay.addWidget(grp)
        self.tbl = QTableWidget(0, len(self.HEADERS))
        self.tbl.setHorizontalHeaderLabels(self.HEADERS)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl.doubleClicked.connect(lambda _i: self.bearbeiten())
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        lay.addWidget(self.tbl, 1)
        row = QHBoxLayout()
        self.btn_neu = QPushButton("Neu …")
        self.btn_bearbeiten = QPushButton("Bearbeiten …")
        self.btn_kopieren = QPushButton("Kopieren …")
        self.btn_loeschen = QPushButton("Löschen")
        self.btn_grund = QPushButton("Fehlende Grundgerüste anlegen")
        self.btn_grund.setToolTip("Für jede Vertragsart ohne Vorlage ein Grundgerüst mit den üblichen Abschnitten")
        for b, slot in ((self.btn_neu, self.neu), (self.btn_bearbeiten, self.bearbeiten),
                        (self.btn_kopieren, self.kopieren), (self.btn_loeschen, self.loeschen),
                        (self.btn_grund, self.grundgerueste)):
            b.clicked.connect(lambda _c=False, s=slot: s())  # clicked(bool) nicht als Parameter übergeben
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._knoepfe()

    def laden(self, markiert: int | None = None):
        markiert = markiert or (self.ausgewaehlt() or {}).get("id")
        try:
            self._rows = self.dienst.liste_vorlagen(nur_aktive=False)
            vp = self.dienst.verpaechter()
        except Exception as exc:  # noqa: BLE001 – Datenbank-Update erforderlich
            self.setToolTip(str(exc))
            self.setEnabled(False)
            return
        for feld, ed in self.ed_vp.items():
            if not ed.isModified():
                ed.setText(vp.get(feld, ""))
        self.tbl.setRowCount(len(self._rows))
        for r, v in enumerate(self._rows):
            for c, wert in enumerate([v["bezeichnung"], v["vertragsart"] or "alle", str(v["anzahl_abschnitte"]),
                                      "✔" if v["aktiv"] else "–"]):
                item = QTableWidgetItem(wert)
                if not v["aktiv"]:
                    item.setForeground(Qt.gray)
                self.tbl.setItem(r, c, item)
        zeile = next((r for r, v in enumerate(self._rows) if v["id"] == markiert), -1)
        if zeile >= 0:
            self.tbl.selectRow(zeile)
        self._knoepfe()

    def erste_nutzung(self) -> int:
        """Gibt es noch weder Vorlagen noch Bausteine, die Grundgerüste anlegen (beim ersten Anzeigen der Seite)."""
        if not self.isEnabled() or self._rows:
            return 0
        try:
            if self.dienst.liste_bausteine(nur_aktive=False):
                return 0
            n = self.dienst.grundgerueste_anlegen(bearbeiter=getpass.getuser())
        except Exception:  # noqa: BLE001
            return 0
        self.laden()
        return n

    def showEvent(self, event):
        super().showEvent(event)
        self.erste_nutzung()

    def ausgewaehlt(self) -> dict | None:
        if not self.tbl.selectionModel() or not self.tbl.selectionModel().selectedRows():
            return None
        r = self.tbl.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def markieren(self, vorlage_id: int):
        zeile = next((r for r, v in enumerate(self._rows) if v["id"] == vorlage_id), -1)
        if zeile >= 0:
            self.tbl.selectRow(zeile)

    def _knoepfe(self):
        v = self.ausgewaehlt()
        for b in (self.btn_bearbeiten, self.btn_kopieren, self.btn_loeschen):
            b.setEnabled(bool(v))
        if self.nur_lesen:  # ansehen ja, ändern nein (#310)
            self.btn_bearbeiten.setText("Ansehen …")
            for b in (self.btn_neu, self.btn_kopieren, self.btn_loeschen, self.btn_grund):
                b.setEnabled(False)

    def _dialog(self, vorlage_id=None, kopie_von=None) -> VorlageDialog:
        return VorlageDialog(self.dienst, self.stammdaten, vorlage_id, kopie_von, self)

    def neu(self):
        dlg = self._dialog()
        if dlg.exec_() == QDialog.Accepted:
            self.laden(dlg.gespeichert_id)

    def bearbeiten(self):
        v = self.ausgewaehlt()
        if v:
            dlg = self._dialog(v["id"])
            if dlg.exec_() == QDialog.Accepted:
                self.laden(v["id"])

    def kopieren(self):
        v = self.ausgewaehlt()
        if v:
            dlg = self._dialog(kopie_von=v["id"])
            if dlg.exec_() == QDialog.Accepted:
                self.laden(dlg.gespeichert_id)

    def loeschen(self, nachfragen: bool = True) -> bool:
        v = self.ausgewaehlt()
        if not v:
            return False
        if nachfragen and QMessageBox.question(
                self, "Vertragsvorlage löschen",
                f"Vorlage „{v['bezeichnung']}“ löschen?\nVorhandene Vertragstexte und Textbausteine bleiben erhalten."
        ) != QMessageBox.Yes:
            return False
        self.dienst.vorlage_loeschen(v["id"])
        self.laden()
        return True

    def grundgerueste(self) -> int:
        n = self.dienst.grundgerueste_anlegen(bearbeiter=getpass.getuser())
        self.laden()
        QMessageBox.information(self, "Grundgerüste", f"{n} Grundgerüst(e) angelegt." if n else
                                "Für jede Vertragsart gibt es bereits eine Vorlage.")
        return n

    def speichern(self) -> bool:
        if self.nur_lesen or not self.isEnabled() or not any(ed.isModified() for ed in self.ed_vp.values()):
            return True  # nur geänderte Angaben speichern
        try:
            self.dienst.set_verpaechter({f: ed.text() for f, ed in self.ed_vp.items()})
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Vertragsvorlagen", str(exc))
            return False
        return True


register_stammdaten_seite(VertragsvorlagenSeite, nach=VertragsartenSeite)
register_stammdaten_seite(TextbausteineSeite, nach=VertragsvorlagenSeite)
