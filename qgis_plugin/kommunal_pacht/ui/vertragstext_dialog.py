# -*- coding: utf-8 -*-
"""
Vertragstext bearbeiten (Issue #152, Teil 3): am Vertrag aus einer Vorlage und Textbausteinen einen Entwurf
zusammenstellen und frei bearbeiten.

- Ohne Entwurf: Vorlage wählen (passend zur Vertragsart), je Abschnitt einen Baustein, optionale Abschnitte
  abwählen -> „Entwurf erstellen“ (Kopie der Bausteine mit Herkunft).
- Mit Entwurf: links die Gliederung (§-Nummern, Abschnitte ein-/ausblenden, Reihenfolge, Abschnitt hinzufügen bzw.
  entfernen, anderen Baustein übernehmen), rechts Titel und Text des gewählten Abschnitts im Editor. Platzhalter
  bleiben Felder; per Kontextmenü lässt sich ein Feld durch seinen Wert ersetzen.
- Vorschau als PDF mit den aktuellen Vertragsdaten, Export als ODT, Entwurf speichern bzw. verwerfen. Die
  Endfassung (PDF in der Dokumentverwaltung) folgt in Teil 4.
"""

import copy
import getpass
from pathlib import Path

from qgis.PyQt.QtCore import QByteArray, Qt
from qgis.PyQt.QtGui import QImage, QPainter
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pachtkern import vertragstext as vt
from ..core.richtext import esc
from ..core import vertragstext_satz as vs
from pachtkern.dokumente import safe_filename
from ..core.lageplan import DOKUMENT_ART as LAGEPLAN
from .hilfe_fenster import hilfe_einbauen
from .texteditor import TextEditor, png_aus_bild
from .vertragstext_stammdaten import logo_png, pdf_oeffnen

ANLAGE_LAGEPLAN = "Lageplan"


def lageplan_png(dokumente, vertrag_id: int, breite_px: int = 1600) -> bytes | None:
    """Erstes Blatt des aktiven Lageplans als PNG (SVG gerastert) – oder None, wenn es keinen gibt."""
    try:
        blaetter = [d for d in dokumente.list_dokumente(vertrag_id)
                    if d["dokument_art_code"] == LAGEPLAN and d["ist_aktiv"]]
    except Exception:  # noqa: BLE001
        return None
    if not blaetter:
        return None
    blatt = min(blaetter, key=lambda d: d.get("blatt_nr") or 1)
    daten = dokumente.read_inhalt(blatt["id"])
    if "svg" in (blatt.get("mime_type") or "") or blatt["dateiname"].lower().endswith(".svg"):
        from qgis.PyQt.QtSvg import QSvgRenderer
        r = QSvgRenderer(QByteArray(daten))
        if not r.isValid():
            return None
        groesse = r.defaultSize()
        hoehe = max(1, round(breite_px * groesse.height() / max(1, groesse.width())))
        bild = QImage(breite_px, hoehe, QImage.Format_RGB32)
        bild.fill(Qt.white)
        maler = QPainter(bild)
        r.render(maler)
        maler.end()
    else:
        bild = QImage.fromData(daten)
    return png_aus_bild(bild, breite_px) if not bild.isNull() else None


class VertragstextDialog(QDialog):
    """Entwurf des Vertragstexts eines Vertrags erstellen und bearbeiten."""

    def __init__(self, ctx, vertrag: dict, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.vertrag = vertrag
        self.dienst: vt.VertragstextService = ctx.vertragstext or vt.VertragstextService(ctx.db)
        self.inhalt: dict | None = self.dienst.entwurf(vertrag["id"])
        #: Vertragstexte werden nur noch im Web bearbeitet (#310): ansehen, Vorschau, ODT – nichts ändern
        self.nur_lesen = self.dienst.nur_im_web()
        self.geaendert = False
        self.gespeichert = False
        self.endfassung_ergebnis: dict | None = None
        self._index = -1
        self._text_neu = False  # Text des aktuellen Abschnitts seit dem Anzeigen geändert
        self._werte: dict | None = None
        self._lageplan: bytes | None | bool = False  # False: noch nicht geladen
        self.setWindowTitle(f"Vertragstext – {vertrag['vertragsnummer']}")
        self.resize(1200, 820)
        lay = QVBoxLayout(self)
        if self.nur_lesen:
            hinweis = QLabel(f"<b>{vt.NUR_WEB_HINWEIS}</b>")
            hinweis.setWordWrap(True)
            hinweis.setObjectName("nur_web_hinweis")
            hinweis.setStyleSheet("background:#fff4e5; border:1px solid #e0b060; padding:6px;")
            lay.addWidget(hinweis)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._start_seite())
        self.stack.addWidget(self._editor_seite())
        lay.addWidget(self.stack, 1)
        if self.nur_lesen:
            for w in (self.btn_grund, self.btn_erstellen, self.btn_hoch, self.btn_runter, self.btn_neu,
                      self.btn_entfernen, self.btn_baustein, self.chk_lageplan, self.chk_nummer, self.btn_speichern,
                      self.btn_endfassung, self.btn_verwerfen):
                w.setEnabled(False)
            self.ed_titel.setReadOnly(True)
            self.ed_abschnitt.setReadOnly(True)
            self.editor.nur_lesen()
        if self.inhalt:
            self._editor_zeigen()
        else:
            self._start_laden()
        hilfe_einbauen(self, "vertragstext")

    # ------------------------------------------------------------------
    # Werte (lazy)
    # ------------------------------------------------------------------
    def lageplan(self) -> bytes | None:
        if self._lageplan is False:
            self._lageplan = lageplan_png(self.ctx.dokumente, self.vertrag["id"]) if self.ctx.dokumente else None
        return self._lageplan

    def werte(self, neu: bool = False) -> dict:
        if self._werte is None or neu:
            self._werte = self.dienst.werte(self.vertrag["id"], logo_png=logo_png(self.ctx.stammdaten),
                                            lageplan_png=self.lageplan())
        return self._werte

    # ------------------------------------------------------------------
    # Start: Vorlage und Bausteine wählen
    # ------------------------------------------------------------------
    def _start_seite(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        kopf = QLabel(f"<b>Vertragstext für {esc(self.vertrag['vertragsnummer'])}</b> – "
                      f"{esc(self.vertrag.get('paechter_name') or '')}<br>Noch kein Entwurf vorhanden. Vorlage wählen, je "
                      "Abschnitt den Textbaustein bestimmen und „Entwurf erstellen“ klicken. Danach lässt sich der Text "
                      "frei bearbeiten.")
        kopf.setWordWrap(True)
        lay.addWidget(kopf)
        form = QFormLayout()
        self.cb_vorlage = QComboBox()
        self.cb_vorlage.currentIndexChanged.connect(lambda _i: self._abschnitte_laden())
        form.addRow("Vorlage:", self.cb_vorlage)
        lay.addLayout(form)
        self.lbl_keine = QLabel()
        self.lbl_keine.setWordWrap(True)
        lay.addWidget(self.lbl_keine)
        self.tbl_start = QTableWidget(0, 3)
        self.tbl_start.setHorizontalHeaderLabels(["Abschnitt", "Textbaustein", "Übernehmen"])
        self.tbl_start.verticalHeader().setVisible(False)
        self.tbl_start.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_start.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        lay.addWidget(self.tbl_start, 1)
        zeile = QHBoxLayout()
        self.btn_grund = QPushButton("Grundgerüste anlegen")
        self.btn_grund.clicked.connect(self._grundgerueste)
        zeile.addWidget(self.btn_grund)
        zeile.addStretch(1)
        self.btn_erstellen = QPushButton("Entwurf erstellen")
        self.btn_erstellen.setDefault(True)
        self.btn_erstellen.clicked.connect(self.entwurf_erstellen)
        zeile.addWidget(self.btn_erstellen)
        btn_abbrechen = QPushButton("Abbrechen")
        btn_abbrechen.clicked.connect(self.reject)
        zeile.addWidget(btn_abbrechen)
        lay.addLayout(zeile)
        return w

    def _start_laden(self):
        self.stack.setCurrentIndex(0)
        art = self.vertrag.get("vertragsart")
        self.cb_vorlage.blockSignals(True)
        self.cb_vorlage.clear()
        for v in self.dienst.liste_vorlagen(art):
            self.cb_vorlage.addItem(f"{v['bezeichnung']} ({v['vertragsart'] or 'alle Vertragsarten'})", v["id"])
        self.cb_vorlage.blockSignals(False)
        leer = self.cb_vorlage.count() == 0
        self.lbl_keine.setText("Für diese Vertragsart gibt es noch keine Vorlage. „Grundgerüste anlegen“ legt je "
                               "Vertragsart eine an; eigene Vorlagen pflegen Sie in den Stammdaten (Seite "
                               "„Vertragsvorlagen“)." if leer else "")
        self.lbl_keine.setVisible(leer)
        self.btn_grund.setVisible(leer)
        self.btn_erstellen.setEnabled(not leer and not self.nur_lesen)
        self._abschnitte_laden()

    def _grundgerueste(self):
        self.dienst.grundgerueste_anlegen(bearbeiter=getpass.getuser())
        self._start_laden()

    def _abschnitte_laden(self):
        self.tbl_start.setRowCount(0)
        vid = self.cb_vorlage.currentData()
        if not vid:
            return
        vorlage = self.dienst.vorlage(vid)
        art = self.vertrag.get("vertragsart")
        self._start_abschnitte = vorlage["abschnitte"]
        for r, a in enumerate(vorlage["abschnitte"]):
            self.tbl_start.insertRow(r)
            self.tbl_start.setItem(r, 0, QTableWidgetItem(a["titel"]))
            cb = QComboBox()
            cb.addItem("– leer –", None)
            for b in self.dienst.liste_bausteine(a["abschnitt_typ"], art):
                cb.addItem(b["bezeichnung"], b["id"])
            if a["standard_baustein_id"] and cb.findData(a["standard_baustein_id"]) < 0:
                try:
                    cb.addItem(self.dienst.baustein(a["standard_baustein_id"])["bezeichnung"], a["standard_baustein_id"])
                except ValueError:
                    pass
            cb.setCurrentIndex(max(0, cb.findData(a["standard_baustein_id"])))
            self.tbl_start.setCellWidget(r, 1, cb)
            item = QTableWidgetItem("Pflicht" if a["pflicht"] else "")
            if a["pflicht"]:
                item.setFlags(Qt.ItemIsEnabled)
            else:
                item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                item.setCheckState(Qt.Checked)
            self.tbl_start.setItem(r, 2, item)

    def entwurf_erstellen(self):
        vid = self.cb_vorlage.currentData()
        if not vid:
            return
        auswahl = {a["id"]: self.tbl_start.cellWidget(r, 1).currentData()
                   for r, a in enumerate(self._start_abschnitte)}
        inhalt = self.dienst.entwurf_aus_vorlage(vid, auswahl)
        for r, a in enumerate(inhalt["abschnitte"]):
            item = self.tbl_start.item(r, 2)
            if not a["pflicht"] and item.checkState() != Qt.Checked:
                a["aktiv"] = False
        if self.lageplan():
            inhalt["anlagen"] = [ANLAGE_LAGEPLAN]
        self.inhalt = inhalt
        self.geaendert = True
        self._editor_zeigen()

    # ------------------------------------------------------------------
    # Editor
    # ------------------------------------------------------------------
    def _editor_seite(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        self.ed_titel = QLineEdit()
        self.ed_titel.setPlaceholderText("Überschrift des Vertrags")
        self.ed_titel.textEdited.connect(self._markiere_geaendert)
        form.addRow("Titel:", self.ed_titel)
        self.lbl_vorlage = QLabel()
        form.addRow("Vorlage:", self.lbl_vorlage)
        lay.addLayout(form)

        split = QSplitter(Qt.Horizontal)
        links = QWidget()
        ll = QVBoxLayout(links)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("<b>Gliederung</b> – Haken: Abschnitt im Vertrag"))
        self.lst = QListWidget()
        self.lst.currentRowChanged.connect(self._abschnitt_waehlen)
        self.lst.itemChanged.connect(self._aktiv_geaendert)
        ll.addWidget(self.lst, 1)
        knoepfe = QHBoxLayout()
        self.btn_hoch = QPushButton("▲")
        self.btn_runter = QPushButton("▼")
        self.btn_hoch.clicked.connect(lambda: self.verschieben(-1))
        self.btn_runter.clicked.connect(lambda: self.verschieben(1))
        knoepfe.addWidget(self.btn_hoch)
        knoepfe.addWidget(self.btn_runter)
        ll.addLayout(knoepfe)
        knoepfe2 = QHBoxLayout()
        self.btn_neu = QPushButton("Abschnitt …")
        self.btn_neu.setToolTip("Abschnitt hinzufügen")
        self.btn_neu.clicked.connect(lambda: self.abschnitt_hinzufuegen())
        self.btn_entfernen = QPushButton("Entfernen")
        self.btn_entfernen.clicked.connect(lambda _c=False: self.abschnitt_entfernen())
        knoepfe2.addWidget(self.btn_neu)
        knoepfe2.addWidget(self.btn_entfernen)
        ll.addLayout(knoepfe2)
        self.btn_baustein = QPushButton("Anderen Baustein …")
        self.btn_baustein.setToolTip("Text des Abschnitts durch einen anderen Textbaustein ersetzen")
        self.btn_baustein.clicked.connect(lambda: self.baustein_uebernehmen())
        ll.addWidget(self.btn_baustein)
        self.chk_lageplan = QCheckBox("Lageplan als Anlage")
        self.chk_lageplan.setToolTip("Erscheint im Anlagenverzeichnis (sofern die Vorlage eines vorsieht)")
        self.chk_lageplan.toggled.connect(self._anlage_geaendert)
        ll.addWidget(self.chk_lageplan)
        split.addWidget(links)

        rechts = QWidget()
        rl = QVBoxLayout(rechts)
        rl.setContentsMargins(0, 0, 0, 0)
        kopf = QHBoxLayout()
        kopf.addWidget(QLabel("Abschnitt:"))
        self.ed_abschnitt = QLineEdit()
        self.ed_abschnitt.textEdited.connect(self._abschnitt_titel_geaendert)
        kopf.addWidget(self.ed_abschnitt, 1)
        self.chk_nummer = QCheckBox("§-Nummer")
        self.chk_nummer.toggled.connect(self._nummer_geaendert)
        kopf.addWidget(self.chk_nummer)
        rl.addLayout(kopf)
        self.lbl_herkunft = QLabel()
        self.lbl_herkunft.setStyleSheet("color: #666;")
        rl.addWidget(self.lbl_herkunft)
        self.editor = TextEditor(self, logo_quelle=lambda: logo_png(self.ctx.stammdaten),
                                 lageplan_quelle=self.lageplan, werte_quelle=self.werte)
        self.editor.geaendert.connect(self._text_geaendert)
        rl.addWidget(self.editor, 1)
        split.addWidget(rechts)
        split.setStretchFactor(1, 1)
        split.setSizes([280, 900])
        lay.addWidget(split, 1)

        self.lbl_fehlend = QLabel()
        self.lbl_fehlend.setWordWrap(True)
        lay.addWidget(self.lbl_fehlend)
        zeile = QHBoxLayout()
        self.btn_vorschau = QPushButton("Vorschau (PDF) …")
        self.btn_vorschau.clicked.connect(self.vorschau)
        self.btn_odt = QPushButton("Als ODT speichern …")
        self.btn_odt.setToolTip("Zum Weiterbearbeiten in LibreOffice oder Word (ohne Kopf- und Fußzeilen je Seite)")
        self.btn_odt.clicked.connect(lambda: self.odt_speichern())
        self.btn_verwerfen = QPushButton("Entwurf verwerfen")
        self.btn_verwerfen.clicked.connect(lambda: self.verwerfen())
        for b in (self.btn_vorschau, self.btn_odt, self.btn_verwerfen):
            zeile.addWidget(b)
        zeile.addStretch(1)
        self.btn_speichern = QPushButton("Speichern")
        self.btn_speichern.clicked.connect(self.speichern)
        self.btn_endfassung = QPushButton("Endfassung erstellen …")
        self.btn_endfassung.setToolTip("PDF mit den aktuellen Werten als neue Version „Vertragstext“ am Vertrag ablegen")
        self.btn_endfassung.clicked.connect(lambda: self.endfassung())
        zeile.addWidget(self.btn_endfassung)
        btn_schliessen = QPushButton("Schließen")
        btn_schliessen.clicked.connect(self.reject)
        zeile.addWidget(self.btn_speichern)
        zeile.addWidget(btn_schliessen)
        lay.addLayout(zeile)
        return w

    def _editor_zeigen(self):
        self.stack.setCurrentIndex(1)
        self.ed_titel.setText(self.inhalt.get("titel") or "")
        self.lbl_vorlage.setText(self.inhalt.get("vorlage") or "–")
        self.chk_lageplan.blockSignals(True)
        self.chk_lageplan.setChecked(ANLAGE_LAGEPLAN in (self.inhalt.get("anlagen") or []))
        self.chk_lageplan.blockSignals(False)
        self._index = -1
        self._gliederung(0)
        self._fehlend_zeigen()

    def _gliederung(self, markiert: int = 0):
        self.lst.blockSignals(True)
        self.lst.clear()
        nr = 0
        for a in self.inhalt["abschnitte"]:
            if a.get("aktiv", True) and a.get("nummeriert", True) and a.get("titel"):
                nr += 1
                text = f"§ {nr} {a['titel']}"
            else:
                text = a.get("titel") or "(ohne Titel)"
            item = QListWidgetItem(text)
            flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
            if not a.get("pflicht") and not self.nur_lesen:
                flags |= Qt.ItemIsUserCheckable
            item.setFlags(flags)
            item.setCheckState(Qt.Checked if a.get("aktiv", True) else Qt.Unchecked)
            if not a.get("aktiv", True):
                item.setForeground(Qt.gray)
            self.lst.addItem(item)
        self.lst.blockSignals(False)
        self.lst.setCurrentRow(min(markiert, self.lst.count() - 1))
        if self.lst.currentRow() == self._index:  # gleiche Zeile: Inhalt trotzdem zeigen
            self._abschnitt_zeigen(self._index)

    def _uebernehmen(self):
        """Text des gerade bearbeiteten Abschnitts in den Inhalt übernehmen."""
        if 0 <= self._index < len(self.inhalt["abschnitte"]) and self._text_neu:
            self.inhalt["abschnitte"][self._index]["html"] = self.editor.html()
            self._text_neu = False

    def _abschnitt_waehlen(self, index: int):
        self._uebernehmen()
        self._abschnitt_zeigen(index)

    def _abschnitt_zeigen(self, index: int):
        self._index = index
        if not 0 <= index < len(self.inhalt["abschnitte"]):
            return
        a = self.inhalt["abschnitte"][index]
        self.ed_abschnitt.setText(a.get("titel") or "")
        self.chk_nummer.blockSignals(True)
        self.chk_nummer.setChecked(bool(a.get("nummeriert", True)))
        self.chk_nummer.blockSignals(False)
        h = a.get("herkunft")
        self.lbl_herkunft.setText(f"Aus Textbaustein „{h['bezeichnung']}“, Version {h['version']}" if h
                                  else "Eigener Text (ohne Baustein)")
        self.editor.blockSignals(True)
        self.editor.set_html(a.get("html") or "")
        self.editor.blockSignals(False)
        self._text_neu = False
        pflicht = bool(a.get("pflicht"))
        self.btn_entfernen.setEnabled(not pflicht and not self.nur_lesen)
        self.btn_hoch.setEnabled(index > 0 and not self.nur_lesen)
        self.btn_runter.setEnabled(index < len(self.inhalt["abschnitte"]) - 1 and not self.nur_lesen)

    def _markiere_geaendert(self, *_):
        self.geaendert = True
        if self.inhalt is not None:
            self.inhalt["titel"] = self.ed_titel.text()

    def _text_geaendert(self):
        self.geaendert = True
        self._text_neu = True

    def _abschnitt_titel_geaendert(self, text: str):
        if 0 <= self._index < len(self.inhalt["abschnitte"]):
            self.inhalt["abschnitte"][self._index]["titel"] = text
            self.geaendert = True
            self._gliederung_texte()

    def _nummer_geaendert(self, an: bool):
        if 0 <= self._index < len(self.inhalt["abschnitte"]):
            self.inhalt["abschnitte"][self._index]["nummeriert"] = an
            self.geaendert = True
            self._gliederung_texte()

    def _gliederung_texte(self):
        nr = 0
        for i, a in enumerate(self.inhalt["abschnitte"]):
            if a.get("aktiv", True) and a.get("nummeriert", True) and a.get("titel"):
                nr += 1
                text = f"§ {nr} {a['titel']}"
            else:
                text = a.get("titel") or "(ohne Titel)"
            self.lst.blockSignals(True)
            self.lst.item(i).setText(text)
            self.lst.item(i).setForeground(Qt.black if a.get("aktiv", True) else Qt.gray)
            self.lst.blockSignals(False)

    def _aktiv_geaendert(self, item: QListWidgetItem):
        i = self.lst.row(item)
        a = self.inhalt["abschnitte"][i]
        if a.get("pflicht"):
            return
        a["aktiv"] = item.checkState() == Qt.Checked
        self.geaendert = True
        self._gliederung_texte()

    def _anlage_geaendert(self, an: bool):
        anlagen = [x for x in (self.inhalt.get("anlagen") or []) if x != ANLAGE_LAGEPLAN]
        if an:
            anlagen.insert(0, ANLAGE_LAGEPLAN)
        self.inhalt["anlagen"] = anlagen
        self.geaendert = True

    def verschieben(self, schritt: int):
        i = self.lst.currentRow()
        j = i + schritt
        if i < 0 or not 0 <= j < len(self.inhalt["abschnitte"]):
            return
        self._uebernehmen()
        ab = self.inhalt["abschnitte"]
        ab[i], ab[j] = ab[j], ab[i]
        self.geaendert = True
        self._index = -1
        self._gliederung(j)

    def abschnitt_hinzufuegen(self, titel: str | None = None, typ: str = "SONSTIGES") -> bool:
        if titel is None:
            titel, ok = QInputDialog.getText(self, "Abschnitt hinzufügen", "Titel des neuen Abschnitts:")
            if not ok or not titel.strip():
                return False
        self._uebernehmen()
        pos = self.lst.currentRow() + 1 if self.lst.currentRow() >= 0 else len(self.inhalt["abschnitte"])
        self.inhalt["abschnitte"].insert(pos, {"titel": titel.strip(), "abschnitt_typ": typ, "nummeriert": True,
                                               "pflicht": False, "aktiv": True, "html": "", "herkunft": None})
        self.geaendert = True
        self._index = -1
        self._gliederung(pos)
        return True

    def abschnitt_entfernen(self, nachfragen: bool = True) -> bool:
        i = self.lst.currentRow()
        if i < 0 or self.inhalt["abschnitte"][i].get("pflicht"):
            return False
        if nachfragen and QMessageBox.question(
                self, "Abschnitt entfernen",
                f"Abschnitt „{self.inhalt['abschnitte'][i]['titel']}“ mit seinem Text entfernen?") != QMessageBox.Yes:
            return False
        del self.inhalt["abschnitte"][i]
        self.geaendert = True
        self._index = -1
        self._gliederung(max(0, i - 1))
        return True

    def baustein_uebernehmen(self, baustein_id: int | None = None, nachfragen: bool = True) -> bool:
        """Text des Abschnitts durch einen Baustein derselben Abschnittsart ersetzen."""
        i = self.lst.currentRow()
        if i < 0:
            return False
        a = self.inhalt["abschnitte"][i]
        if baustein_id is None:
            bausteine = self.dienst.liste_bausteine(a.get("abschnitt_typ"), self.vertrag.get("vertragsart"))
            if not bausteine:
                QMessageBox.information(self, "Textbaustein", "Für diesen Abschnitt gibt es keine Textbausteine.")
                return False
            namen = [b["bezeichnung"] for b in bausteine]
            name, ok = QInputDialog.getItem(self, "Textbaustein übernehmen", f"Baustein für „{a['titel']}“:",
                                            namen, 0, False)
            if not ok:
                return False
            baustein_id = bausteine[namen.index(name)]["id"]
        if nachfragen and (a.get("html") or self._text_neu) and QMessageBox.question(
                self, "Textbaustein übernehmen", "Der bisherige Text dieses Abschnitts wird ersetzt. Fortfahren?"
        ) != QMessageBox.Yes:
            return False
        b = self.dienst.baustein(baustein_id)
        a["html"] = b["inhalt_html"]
        a["herkunft"] = {"baustein_id": b["id"], "version": b["version"], "bezeichnung": b["bezeichnung"]}
        self.geaendert = True
        self._abschnitt_zeigen(i)
        return True

    # ------------------------------------------------------------------
    # Vorschau, Export, Speichern
    # ------------------------------------------------------------------
    def satz(self) -> vs.Satz:
        self._uebernehmen()
        self.inhalt["titel"] = self.ed_titel.text()
        satz = self.dienst.satz(self.inhalt, self.werte(neu=True))
        self._fehlend_zeigen(satz)
        return satz

    def _fehlend_zeigen(self, satz: vs.Satz | None = None):
        if satz is None:
            self.lbl_fehlend.setText("")
            return
        self.lbl_fehlend.setText(
            ("<span style='color:#b03a2e;'>Ohne Wert (erscheinen als „…………“): "
             + ", ".join(f"«{esc(f)}»" for f in satz.fehlend) + "</span>") if satz.fehlend else "")

    def vorschau(self):
        try:
            pdf_oeffnen(vs.pdf(self.satz()), f"Vorschau_{safe_filename(self.vertrag['vertragsnummer'])}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Vorschau", f"Die Vorschau konnte nicht erzeugt werden:\n{exc}")

    def odt_speichern(self, pfad: str | None = None) -> bool:
        if pfad is None:
            vorschlag = f"Vertragstext_{safe_filename(self.vertrag['vertragsnummer'])}.odt"
            pfad, _ = QFileDialog.getSaveFileName(self, "Als ODT speichern", vorschlag, "OpenDocument-Text (*.odt)")
            if not pfad:
                return False
        if not pfad.lower().endswith(".odt"):
            pfad += ".odt"
        try:
            Path(pfad).write_bytes(vs.odt(self.satz()))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "ODT", f"Die Datei konnte nicht gespeichert werden:\n{exc}")
            return False
        return True

    def speichern(self) -> bool:
        self._uebernehmen()
        self.inhalt["titel"] = self.ed_titel.text()
        try:
            self.dienst.entwurf_speichern(self.vertrag["id"], self.inhalt, bearbeiter=getpass.getuser())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Vertragstext", f"Der Entwurf konnte nicht gespeichert werden:\n{exc}")
            return False
        self.geaendert = False
        self.gespeichert = True
        return True

    def endfassung(self, nachfragen: bool = True) -> dict | None:
        """Endfassung als PDF in der Dokumentverwaltung ablegen (neue aktive Version); Entwurf bleibt erhalten."""
        satz = self.satz()
        if nachfragen:
            text = ("Den Vertragstext als PDF mit den aktuellen Werten am Vertrag ablegen (neue aktive Version "
                    "„Vertragstext“)?")
            if satz.fehlend:
                text += ("<br><br><b>Ohne Wert</b> (erscheinen als „…………“): " + ", ".join(f"«{esc(f)}»" for f in satz.fehlend))
            if QMessageBox.question(self, "Endfassung erstellen", text) != QMessageBox.Yes:
                return None
        try:
            erg = self.dienst.endfassung(self.vertrag["id"], self.inhalt, self.werte(), self.ctx.dokumente,
                                         bearbeiter=getpass.getuser(), pdf_erzeugen=vs.pdf)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Endfassung", f"Die Endfassung konnte nicht abgelegt werden:\n{exc}")
            return None
        self.geaendert = False
        self._text_neu = False
        self.gespeichert = True
        self.endfassung_ergebnis = erg
        if nachfragen:
            QMessageBox.information(self, "Endfassung erstellt",
                                    f"„{erg['titel']}“ ist als Version {erg['version']} im Tab Dokumente abgelegt.")
        return erg

    def verwerfen(self, nachfragen: bool = True) -> bool:
        if nachfragen and QMessageBox.question(
                self, "Entwurf verwerfen", "Den Entwurf des Vertragstexts löschen? Danach lässt sich ein neuer aus "
                "einer Vorlage erstellen.") != QMessageBox.Yes:
            return False
        self.dienst.entwurf_loeschen(self.vertrag["id"])
        self.inhalt = None
        self.geaendert = False
        self._start_laden()
        return True

    def ungespeichert(self) -> bool:
        return self.inhalt is not None and (self.geaendert or self._text_neu)

    def reject(self):
        if self.ungespeichert():
            antwort = QMessageBox.question(
                self, "Vertragstext", "Der Entwurf wurde geändert. Speichern?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if antwort == QMessageBox.Cancel:
                return
            if antwort == QMessageBox.Save and not self.speichern():
                return
        super().reject()

    def inhalt_kopie(self) -> dict:
        self._uebernehmen()
        return copy.deepcopy(self.inhalt)
