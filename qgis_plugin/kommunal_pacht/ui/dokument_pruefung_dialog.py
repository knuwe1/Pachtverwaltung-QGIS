# -*- coding: utf-8 -*-
"""
Dialog „Dokumente der Verträge prüfen“: liest die an den Verträgen abgelegten Vertragsscans und sonstigen Dokumente
noch einmal, zeigt je Dokument, was erkannt wurde (Art, Pächter, Flurstück), und bewertet, ob es zum Vertrag passt.
Aus der Liste heraus lässt sich jedes Dokument einem anderen Vertrag zuordnen, in seiner Art ändern oder der Pächter
seines Vertrags ändern; der Vorschlag der Prüfung lässt sich mit einem Klick übernehmen. Einträge lassen sich abhaken
und mit einer Notiz versehen. Die Prüfung selbst ändert nichts und lässt sich abbrechen.

Der Stand der Liste lässt sich als **Aufgabe speichern** und später wieder laden (aus der Aufgabe heraus oder über
„Gespeicherte Prüfliste laden …“); beim Laden wird das gespeicherte Erkannte gegen den aktuellen Stand neu bewertet,
ohne die Dokumente noch einmal zu lesen.
"""

from datetime import datetime
from pathlib import Path

from qgis.PyQt.QtCore import QTimer, Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import aufgaben as au
from pachtkern import csv_sicher
from pachtkern import dokument_pruefung as dp
from pachtkern import ordner_import as oi
from pachtkern.aufgaben import anmeldename
from ..core.richtext import esc
from ..core import datei_oeffnen
from .hilfe_fenster import hilfe_einbauen

FARBE = {dp.STIMMT: QColor("#1b5e20"), dp.ABWEICHUNG: QColor("#b03a2e"), dp.UNKLAR: QColor("#b7950b"),
         dp.NICHT_PRUEFBAR: QColor("#666666")}
#: Filter der Anzeige: Status bzw. OFFEN (noch nicht abgehakt)
OFFEN = "OFFEN"
FILTER = [("alle Dokumente", None), ("nur nicht abgehakte", OFFEN), ("nur Abweichungen", dp.ABWEICHUNG),
          ("nur unklare", dp.UNKLAR), ("nur nicht prüfbare", dp.NICHT_PRUEFBAR), ("nur stimmige", dp.STIMMT)]


class VertragWahlDialog(QDialog):
    """Vertrag aus der Liste wählen (mit Suche beim Tippen)."""

    def __init__(self, repo, titel: str, ausser: int | None = None, vorgabe: int | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dokument neu zuordnen")
        self.resize(560, 130)
        form = QFormLayout(self)
        form.addRow(QLabel(titel))
        self.cb = QComboBox()
        self.cb.setEditable(True)
        self.cb.setInsertPolicy(QComboBox.NoInsert)
        for v in repo.list_vertraege():
            if v["id"] != ausser:
                self.cb.addItem(f"{v['auswahl_text']} ({v['status'].capitalize()})", v["id"])
        vervollst = QCompleter(self.cb.model(), self.cb)
        vervollst.setFilterMode(Qt.MatchContains)
        vervollst.setCaseSensitivity(Qt.CaseInsensitive)
        self.cb.setCompleter(vervollst)
        self.cb.setCurrentIndex(self.cb.findData(vorgabe) if vorgabe is not None else -1)
        form.addRow("Neuer Vertrag:", self.cb)
        knoepfe = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        knoepfe.button(QDialogButtonBox.Ok).setText("Zuordnen")
        knoepfe.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        knoepfe.accepted.connect(self.accept)
        knoepfe.rejected.connect(self.reject)
        form.addRow(knoepfe)
        hilfe_einbauen(self, "dokumentpruefung")

    def vertrag_id(self) -> int | None:
        i = self.cb.findText(self.cb.currentText())
        return self.cb.itemData(i) if i >= 0 else None


class PaechterWahlDialog(QDialog):
    """Pächter des Vertrags ändern: einen Pächter des Bestands wählen (vorbelegt mit dem im Dokument erkannten) oder
    den im Dokument benannten neu anlegen."""

    FELDER = (("nachname_oder_firma", "Name / Firma:*"), ("vorname", "Vorname:"), ("anrede", "Anrede:"),
              ("strasse_hausnr", "Straße, Nr.:"), ("plz", "PLZ:"), ("ort", "Ort:"),
              ("betriebsnummer_lw", "Betriebsnummer:"), ("ansprechpartner", "Ansprechpartner:"))

    def __init__(self, dienst: dp.DokumentPruefungService, repo, b: dp.Befund, parent=None):
        super().__init__(parent)
        d = b.dokument
        self.setWindowTitle("Pächter ändern")
        self.resize(600, 300)
        lay = QVBoxLayout(self)
        info = QLabel(f"Vertrag <b>{esc(d['vertragsnummer'])}</b> gehört <b>{esc(d['paechter_name'])}</b>."
                      + (f" Im Dokument „{esc(d['titel'])}“ erkannt: <b>{esc(b.paechter_text)}</b>." if b.paechter_text else "")
                      + "<br>Der neue Pächter gilt für den ganzen Vertrag (alle Pachtflächen und Dokumente).")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.rb_bestand = QRadioButton("Pächter aus dem Bestand:")
        lay.addWidget(self.rb_bestand)
        self.cb = QComboBox()
        self.cb.setEditable(True)
        self.cb.setInsertPolicy(QComboBox.NoInsert)
        for p in repo.list_parteien():
            if p["id"] == d["paechter_id"]:
                continue
            ort = " ".join(x for x in (p.get("plz"), p.get("ort")) if x)
            self.cb.addItem(", ".join(x for x in (p["nachname_oder_firma"], p.get("vorname")) if x)
                            + f" ({p['partei_nr']})" + (f" – {ort}" if ort else ""), p["id"])
        vervollst = QCompleter(self.cb.model(), self.cb)
        vervollst.setFilterMode(Qt.MatchContains)
        vervollst.setCaseSensitivity(Qt.CaseInsensitive)
        self.cb.setCompleter(vervollst)
        vorgabe = next((k["id"] for score, k in dienst.paechter_kandidaten(b)
                        if score >= oi.UNBEKANNT and k["id"] != d["paechter_id"]), None)
        self.cb.setCurrentIndex(self.cb.findData(vorgabe) if vorgabe is not None else -1)
        lay.addWidget(self.cb)
        self.rb_neu = QRadioButton("Neuen Pächter anlegen (aus dem Dokument):")
        lay.addWidget(self.rb_neu)
        self.form = QFormLayout()
        partei = b.erkannte_partei
        quelle = dict(b.vorschlag_paechter_neu or {})
        if partei is not None:
            for k, _ in self.FELDER:
                quelle.setdefault(k, getattr(partei, k, "") or "")
        self.felder: dict[str, QLineEdit] = {}
        for k, text in self.FELDER:
            self.felder[k] = QLineEdit(quelle.get(k) or "")
            self.form.addRow(text, self.felder[k])
        lay.addLayout(self.form)
        # „neu anlegen“ nur vorwählen, wenn die Prüfung es vorschlägt (sonst droht ein Doppel des Bestands)
        neu = vorgabe is None and bool(b.vorschlag_paechter_neu)
        (self.rb_neu if neu else self.rb_bestand).setChecked(True)
        self.rb_bestand.toggled.connect(lambda _a: self._umschalten())
        knoepfe = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        knoepfe.button(QDialogButtonBox.Ok).setText("Pächter ändern")
        knoepfe.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        knoepfe.accepted.connect(self._ok)
        knoepfe.rejected.connect(self.reject)
        lay.addWidget(knoepfe)
        hilfe_einbauen(self, "dokumentpruefung")
        self._umschalten()

    def _umschalten(self):
        bestand = self.rb_bestand.isChecked()
        self.cb.setEnabled(bestand)
        for w in self.felder.values():
            w.setEnabled(not bestand)

    def paechter_id(self) -> int | None:
        if not self.rb_bestand.isChecked():
            return None
        i = self.cb.findText(self.cb.currentText())
        return self.cb.itemData(i) if i >= 0 else None

    def neuer_paechter(self) -> dict | None:
        if self.rb_bestand.isChecked():
            return None
        return {k: w.text().strip() for k, w in self.felder.items()}

    def _ok(self):
        if self.rb_bestand.isChecked() and self.paechter_id() is None:
            QMessageBox.information(self, "Pächter ändern", "Bitte einen Pächter aus der Liste wählen.")
            return
        if not self.rb_bestand.isChecked() and not self.felder["nachname_oder_firma"].text().strip():
            QMessageBox.information(self, "Pächter ändern", "Bitte den Namen des neuen Pächters angeben.")
            return
        self.accept()


class PrueflisteWahlDialog(QDialog):
    """Gespeicherte Prüfliste (Aufgabe) zum Laden wählen."""

    def __init__(self, listen: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gespeicherte Prüfliste laden")
        self.resize(720, 340)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Prüflisten, die als Aufgabe gespeichert sind (laufende Aufgaben):"))
        self.tbl = QTableWidget(len(listen), 5)
        self.tbl.setHorizontalHeaderLabels(["Aufgabe", "Umfang", "Dokumente", "offen", "gespeichert"])
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.verticalHeader().setVisible(False)
        for r, x in enumerate(listen):
            umfang = (x.get("umfang") or {}).get("vertragsnummer")
            werte = [x["titel"], f"Vertrag {umfang}" if umfang else "alle Verträge", str(x["anzahl"] or 0),
                     str(x["offen"] or 0),
                     f"{x['gespeichert_am']:%d.%m.%Y %H:%M} – {x.get('gespeichert_von') or ''}"]
            for c, w in enumerate(werte):
                item = QTableWidgetItem(w)
                if c == 0:
                    item.setData(Qt.UserRole, x["aufgabe_id"])
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        if listen:
            self.tbl.selectRow(0)
        self.tbl.doubleClicked.connect(lambda _i: self.accept())
        lay.addWidget(self.tbl, 1)
        knoepfe = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        knoepfe.button(QDialogButtonBox.Ok).setText("Laden")
        knoepfe.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        knoepfe.accepted.connect(self.accept)
        knoepfe.rejected.connect(self.reject)
        lay.addWidget(knoepfe)
        hilfe_einbauen(self, "dokumentpruefung")

    def aufgabe_id(self) -> int | None:
        r = self.tbl.currentRow()
        return self.tbl.item(r, 0).data(Qt.UserRole) if r >= 0 else None


class DokumentPruefungDialog(QDialog):
    #: Datenspalten (auch die CSV); in der Tabelle steht davor die Spalte zum Abhaken, dahinter die Bearbeitung
    SPALTEN = ["Vertrag", "Pächter (Vertrag)", "Dokument", "abgelegt als", "erkannt als", "Pächter (Dokument)",
               "Flurstück (Dokument)", "Bewertung", "Befund / Vorschlag"]
    TABELLE = ["✓"] + SPALTEN + ["Notiz / Bearbeitung"]
    SP_BEWERTUNG = 1 + SPALTEN.index("Bewertung")

    def __init__(self, ctx, vertrag: dict | None = None, parent=None, aufgabe_id: int | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: dp.DokumentPruefungService = ctx.dokument_pruefung
        self.vertrag = vertrag
        self.befunde: list[dp.Befund] = []
        self.abgebrochen = False
        self.geprueft_am: str | None = None
        self.umfang: dict | None = None
        #: Aufgabe, an der die Prüfliste gespeichert ist (geladen oder zuletzt gespeichert)
        self.aufgabe: dict | None = None
        self.geaendert = False  # Stand weicht von der gespeicherten Prüfliste ab
        self._entfallen: list[dict] = []
        self._laeuft = False
        self._abbruch = False
        self._fuellt = False
        self.setWindowTitle("Dokumente der Verträge prüfen")
        self.resize(1440, 700)
        lay = QVBoxLayout(self)
        hinweis = QLabel(
            "Die an den Verträgen abgelegten <b>Vertragsscans und sonstigen Dokumente</b> (PDF) werden noch einmal "
            "gelesen. Die Liste zeigt je Dokument, was darin erkannt wurde, und ob es zum Vertrag passt. Markierte "
            "Dokumente lassen sich <b>neu zuordnen</b>, in ihrer <b>Art ändern</b> oder der <b>Pächter</b> ihres "
            "Vertrags ändern; erledigte Einträge abhaken. Den Stand der Liste können Sie <b>als Aufgabe speichern</b> "
            "und später daran weiterarbeiten. Die Prüfung selbst ändert nichts.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        zeile = QHBoxLayout()
        self.rb_alle = QRadioButton("alle Verträge")
        self.rb_einer = QRadioButton()
        self._umfang_anzeigen()
        (self.rb_einer if vertrag else self.rb_alle).setChecked(True)
        zeile.addWidget(self.rb_alle)
        zeile.addWidget(self.rb_einer)
        self.btn_pruefen = QPushButton("Prüfen")
        self.btn_pruefen.setAutoDefault(False)
        self.btn_pruefen.clicked.connect(lambda _c=False: self.pruefen_oder_abbrechen())
        zeile.addWidget(self.btn_pruefen)
        zeile.addStretch(1)
        zeile.addWidget(QLabel("Anzeigen:"))
        self.cb_filter = QComboBox()
        for text, status in FILTER:
            self.cb_filter.addItem(text, status)
        self.cb_filter.currentIndexChanged.connect(lambda _i: self._fuellen())
        zeile.addWidget(self.cb_filter)
        lay.addLayout(zeile)
        self.balken = QProgressBar()
        self.lbl_fortschritt = QLabel()
        self.lbl_fortschritt.setStyleSheet("color: #444;")
        lay.addWidget(self.balken)
        lay.addWidget(self.lbl_fortschritt)
        self.lbl_aufgabe = QLabel()
        self.lbl_aufgabe.setWordWrap(True)
        self.lbl_aufgabe.setStyleSheet("color: #1a5276;")
        lay.addWidget(self.lbl_aufgabe)
        self.lbl = QLabel("Noch nicht geprüft – klicken Sie auf „Prüfen“ oder laden Sie eine gespeicherte Prüfliste.")
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        self.tbl = QTableWidget(0, len(self.TABELLE))
        self.tbl.setHorizontalHeaderLabels(self.TABELLE)
        self.tbl.horizontalHeaderItem(0).setToolTip("erledigt (abgehakt)")
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setTextElideMode(Qt.ElideMiddle)
        self.tbl.setWordWrap(True)
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        self.tbl.itemChanged.connect(self._haken_geaendert)
        self.tbl.doubleClicked.connect(lambda _i: self.dokument_oeffnen())
        lay.addWidget(self.tbl, 1)

        # Knöpfe für das markierte Dokument
        zeile1 = QHBoxLayout()
        self.btn_vorschlag = QPushButton("Vorschlag übernehmen")
        self.btn_vorschlag.setToolTip("Das markierte Dokument so zuordnen bzw. umstellen (bzw. den Pächter des "
                                      "Vertrags so ändern), wie es die Prüfung vorschlägt")
        self.btn_vorschlag.clicked.connect(lambda _c=False: self.vorschlag_uebernehmen())
        self.btn_zuordnen = QPushButton("Neu zuordnen …")
        self.btn_zuordnen.setToolTip("Das markierte Dokument an einen anderen Vertrag hängen")
        self.btn_zuordnen.clicked.connect(lambda _c=False: self.neu_zuordnen())
        self.btn_art = QPushButton("Art ändern …")
        self.btn_art.setToolTip("Vertragsscan in ein sonstiges Dokument umstellen bzw. umgekehrt")
        self.btn_art.clicked.connect(lambda _c=False: self.art_aendern())
        self.btn_paechter = QPushButton("Pächter ändern …")
        self.btn_paechter.setToolTip("Den Pächter des Vertrags ändern, an dem das markierte Dokument hängt – auf einen "
                                     "Pächter des Bestands oder einen aus dem Dokument neu angelegten")
        self.btn_paechter.clicked.connect(lambda _c=False: self.paechter_aendern())
        self.btn_notiz = QPushButton("Notiz …")
        self.btn_notiz.setToolTip("Notiz zum markierten Eintrag (wird mit der Prüfliste gespeichert)")
        self.btn_notiz.clicked.connect(lambda _c=False: self.notiz())
        self.btn_oeffnen = QPushButton("Dokument öffnen")
        self.btn_oeffnen.clicked.connect(lambda _c=False: self.dokument_oeffnen())
        self.btn_vertrag = QPushButton("Vertrag zeigen")
        self.btn_vertrag.clicked.connect(lambda _c=False: self.vertrag_zeigen())
        for b in (self.btn_vorschlag, self.btn_zuordnen, self.btn_art, self.btn_paechter, self.btn_notiz,
                  self.btn_oeffnen, self.btn_vertrag):
            b.setAutoDefault(False)
            zeile1.addWidget(b)
        zeile1.addStretch(1)
        lay.addLayout(zeile1)

        # Knöpfe für die ganze Liste
        unten = QHBoxLayout()
        self.btn_aufgabe = QPushButton("Als Aufgabe speichern …")
        self.btn_aufgabe.clicked.connect(lambda _c=False: self.als_aufgabe_speichern())
        self.btn_laden = QPushButton("Gespeicherte Prüfliste laden …")
        self.btn_laden.setToolTip("Eine als Aufgabe gespeicherte Prüfliste wieder öffnen und daran weiterarbeiten")
        self.btn_laden.clicked.connect(lambda _c=False: self.pruefliste_waehlen())
        self.btn_csv = QPushButton("Liste speichern (CSV) …")
        self.btn_csv.clicked.connect(lambda _c=False: self.liste_speichern())
        for b in (self.btn_aufgabe, self.btn_laden, self.btn_csv):
            b.setAutoDefault(False)
            unten.addWidget(b)
        unten.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.button(QDialogButtonBox.Close).setText("Schließen")
        self.buttons.rejected.connect(self.reject)
        unten.addWidget(self.buttons)
        lay.addLayout(unten)
        hilfe_einbauen(self, "dokumentpruefung")
        if aufgabe_id:
            self.laden(aufgabe_id)
        self._knoepfe()

    # ------------------------------------------------------------------
    # Prüfen (mit Fortschritt und Abbruch)
    # ------------------------------------------------------------------
    def _umfang_anzeigen(self):
        v = self.vertrag
        self.rb_einer.setText(f"nur Vertrag {v['vertragsnummer']}" if v else "nur der gewählte Vertrag")

    @property
    def aufgabe_abgeschlossen(self) -> bool:
        return bool(self.aufgabe and self.aufgabe.get("erledigt_am"))

    def _knoepfe(self):
        frei = not self._laeuft
        b = self.markiert()
        self.balken.setVisible(not frei)
        self.lbl_fortschritt.setVisible(not frei)
        self.btn_pruefen.setText("Prüfen" if frei else "Abbrechen")
        self.btn_pruefen.setEnabled(frei or not self._abbruch)
        for w in (self.rb_alle, self.cb_filter, self.btn_laden):
            w.setEnabled(frei)
        self.rb_einer.setEnabled(frei and self.vertrag is not None)
        self.buttons.button(QDialogButtonBox.Close).setEnabled(frei)
        self.btn_vorschlag.setEnabled(frei and bool(b and b.hat_vorschlag))
        for w in (self.btn_zuordnen, self.btn_art, self.btn_paechter, self.btn_notiz, self.btn_oeffnen,
                  self.btn_vertrag):
            w.setEnabled(frei and b is not None)
        self.btn_csv.setEnabled(frei and bool(self.befunde))
        self.btn_aufgabe.setText("In Aufgabe speichern" if self.aufgabe else "Als Aufgabe speichern …")
        self.btn_aufgabe.setToolTip(
            f"Den jetzigen Stand der Liste in der Aufgabe „{self.aufgabe['titel']}“ speichern" if self.aufgabe
            else "Den Stand der Liste als neue Aufgabe speichern, um später daran weiterzuarbeiten")
        self.btn_aufgabe.setEnabled(frei and bool(self.befunde) and not self.aufgabe_abgeschlossen)

    def _melden(self, i: int, n: int, text: str) -> bool:
        self.balken.setRange(0, max(n, 1))
        self.balken.setValue(i)
        self.balken.setFormat(f"%v von {n} Dokumenten")
        self.lbl_fortschritt.setText(text)
        QApplication.processEvents()
        return not self._abbruch

    def pruefen_oder_abbrechen(self):
        if self._laeuft:
            if not self._abbruch:
                self._abbruch = True
                self.lbl_fortschritt.setText("Wird abgebrochen …")
                self._knoepfe()
        else:
            self.pruefen()

    def reject(self):
        if self._laeuft:
            self.pruefen_oder_abbrechen()
            return
        if not self._ungespeichert_klaeren("Schließen"):
            return
        super().reject()

    def _ungespeichert_klaeren(self, anlass: str) -> bool:
        """Geänderte, aus einer Aufgabe geladene Prüfliste: speichern, verwerfen oder abbrechen? True = weiter."""
        if not (self.geaendert and self.aufgabe and not self.aufgabe_abgeschlossen):
            return True
        antwort = QMessageBox.question(
            self, anlass, f"Die Prüfliste wurde geändert. Den Stand in der Aufgabe „{self.aufgabe['titel']}“ "
            "speichern?", QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if antwort == QMessageBox.Cancel:
            return False
        if antwort == QMessageBox.Save:
            return self.als_aufgabe_speichern()
        return True

    def pruefen(self) -> list[dp.Befund]:
        """Dokumente lesen und prüfen. Haken, Notizen und Bearbeitungen bereits gelisteter Dokumente bleiben."""
        if self._laeuft:
            return self.befunde
        self._laeuft, self._abbruch = True, False
        self.balken.setRange(0, 0)
        self.lbl_fortschritt.setText("Dokumente werden gelesen …")
        self._knoepfe()
        QApplication.processEvents()
        einer = self.rb_einer.isChecked() and self.vertrag
        ids = [int(self.vertrag["id"])] if einer else None
        try:
            befunde, self.abgebrochen = self.dienst.pruefen(ids, self._melden)
        except Exception as exc:  # noqa: BLE001
            self._laeuft = False
            self._knoepfe()
            QMessageBox.warning(self, "Dokumente prüfen", str(exc).strip())
            return []
        alt = {b.dokument["id"]: b for b in self.befunde}
        for b in befunde:
            if b.dokument["id"] in alt:
                vorher = alt[b.dokument["id"]]
                b.erledigt, b.notiz, b.verlauf = vorher.erledigt, vorher.notiz, list(vorher.verlauf)
        self.befunde = befunde
        self.geprueft_am = datetime.now().isoformat(timespec="seconds")
        self.umfang = {"vertrag_id": int(self.vertrag["id"]), "vertragsnummer": self.vertrag["vertragsnummer"]} \
            if einer else None
        self._entfallen = []
        self.geaendert = True
        self._laeuft = False
        self._fuellen()
        return self.befunde

    # ------------------------------------------------------------------
    # Liste
    # ------------------------------------------------------------------
    def _zusammenfassung(self) -> str:
        n = {s: sum(1 for b in self.befunde if b.status == s) for s in dp.STATUS_TEXT}
        erledigt = sum(1 for b in self.befunde if b.erledigt)
        text = (f"<b>{len(self.befunde)} Dokument(e) geprüft:</b> "
                f"<span style='color:#1b5e20;'>{n[dp.STIMMT]} stimmen</span>, "
                f"<span style='color:#b03a2e;'><b>{n[dp.ABWEICHUNG]} mit Abweichung</b></span>, "
                f"<span style='color:#b7950b;'>{n[dp.UNKLAR]} unklar</span>, {n[dp.NICHT_PRUEFBAR]} nicht prüfbar"
                f" – {erledigt} abgehakt, {len(self.befunde) - erledigt} offen.")
        if self.abgebrochen:
            text += " <span style='color:#b03a2e;'>Die Prüfung wurde abgebrochen – die Liste ist unvollständig.</span>"
        if self._entfallen:
            text += (f" <span style='color:#666;'>{len(self._entfallen)} Dokument(e) der gespeicherten Liste gibt es "
                     "nicht mehr (gelöscht bzw. keine Vertragsdokumente mehr).</span>")
        return text

    def _aufgabe_text(self) -> str:
        if not self.aufgabe:
            return ""
        a = self.aufgabe
        text = f"Prüfliste der Aufgabe <b>„{esc(a['titel'])}“</b>"
        if a.get("gespeichert_am"):
            text += f" – gespeichert am {a['gespeichert_am']:%d.%m.%Y %H:%M} von {esc(a.get('gespeichert_von') or '–')}"
        if self.geprueft_am:
            try:
                text += f"; Dokumente gelesen am {datetime.fromisoformat(self.geprueft_am):%d.%m.%Y %H:%M}"
            except ValueError:
                pass
        if self.aufgabe_abgeschlossen:
            text += f" <span style='color:#b03a2e;'>(Aufgabe {au.STATUS_TEXT.get(a.get('status'), 'abgeschlossen')} " \
                    "– nur ansehen)</span>"
        elif self.geaendert:
            text += " <span style='color:#b03a2e;'>– geändert, noch nicht gespeichert</span>"
        return text

    @staticmethod
    def _zeile(b: dp.Befund) -> list[str]:
        d = b.dokument
        titel = d["titel"] + (f" (Version {d['version']}{', aktiv' if d['ist_aktiv'] else ''})" if d["version"] else "")
        text = "; ".join(b.abweichungen + ([f"Vorschlag: {b.vorschlag_text}"] if b.vorschlag_text else []) + b.hinweise)
        return [d["vertragsnummer"], d["paechter_name"], titel, dp.ART_NAME[d["art"]],
                oi.ART_TEXT[b.art_erkannt] if b.art_erkannt else "–", b.paechter_text, b.flurstueck_text,
                dp.STATUS_TEXT[b.status], text]

    @staticmethod
    def _bearbeitung(b: dp.Befund) -> str:
        return "\n".join(([f"Notiz: {b.notiz}"] if b.notiz else []) + b.verlauf)

    def sichtbare(self) -> list[dp.Befund]:
        status = self.cb_filter.currentData()
        if status == OFFEN:
            return [b for b in self.befunde if not b.erledigt]
        return [b for b in self.befunde if status is None or b.status == status]

    def _fuellen(self, markieren: int | None = None):
        if markieren is None and (b := self.markiert()) is not None:
            markieren = b.dokument["id"]
        zeilen = self.sichtbare()
        self._fuellt = True
        try:
            self.tbl.setRowCount(len(zeilen))
            for r, b in enumerate(zeilen):
                haken = QTableWidgetItem()
                haken.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable
                               | (Qt.NoItemFlags if self.aufgabe_abgeschlossen else Qt.ItemIsUserCheckable))
                haken.setCheckState(Qt.Checked if b.erledigt else Qt.Unchecked)
                haken.setData(Qt.UserRole, b.dokument["id"])
                self.tbl.setItem(r, 0, haken)
                for c, text in enumerate(self._zeile(b) + [self._bearbeitung(b)], start=1):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    if c == self.SP_BEWERTUNG:
                        item.setForeground(FARBE[b.status])
                    if b.erledigt:
                        item.setForeground(QColor("#888888"))
                    self.tbl.setItem(r, c, item)
        finally:
            self._fuellt = False
        self.tbl.resizeColumnsToContents()
        kopf = self.tbl.horizontalHeader()
        befund, bearbeitung = len(self.TABELLE) - 2, len(self.TABELLE) - 1
        for c, breite in ((2, 150), (3, 190), (4, 130), (5, 110), (6, 150), (7, 150), (bearbeitung, 220)):
            kopf.resizeSection(c, min(kopf.sectionSize(c), breite))
        # „Befund / Vorschlag“ nimmt den übrigen Platz, mindestens 280 Pixel
        rest = self.tbl.viewport().width() - sum(kopf.sectionSize(c) for c in range(len(self.TABELLE)) if c != befund)
        kopf.resizeSection(befund, max(280, rest))
        self.tbl.resizeRowsToContents()
        if markieren is not None:
            self.markiere(markieren)
        self.lbl.setText(self._zusammenfassung())
        self.lbl_aufgabe.setText(self._aufgabe_text())
        self.lbl_aufgabe.setVisible(bool(self.aufgabe))
        self._knoepfe()

    def _haken_geaendert(self, item: QTableWidgetItem):
        if self._fuellt or item.column() != 0:
            return
        b = self._befund(item.data(Qt.UserRole))
        if b is None:
            return
        erledigt = item.checkState() == Qt.Checked
        if b.erledigt != erledigt:
            self.abhaken(b.dokument["id"], erledigt)

    def _befund(self, dokument_id) -> dp.Befund | None:
        return next((b for b in self.befunde if b.dokument["id"] == dokument_id), None)

    def markiert(self) -> dp.Befund | None:
        r = self.tbl.currentRow()
        item = self.tbl.item(r, 0) if r >= 0 else None
        if item is None or not self.tbl.selectedItems():
            return None
        return self._befund(item.data(Qt.UserRole))

    def markiere(self, dokument_id: int) -> bool:
        for r in range(self.tbl.rowCount()):
            if self.tbl.item(r, 0).data(Qt.UserRole) == dokument_id:
                self.tbl.selectRow(r)
                return True
        return False

    def abhaken(self, dokument_id: int, erledigt: bool = True) -> bool:
        b = self._befund(dokument_id)
        if b is None or self.aufgabe_abgeschlossen:
            return False
        b.erledigt = erledigt
        self.geaendert = True
        # nicht innerhalb von itemChanged neu füllen (die Tabelle ändert sich unter dem Signal)
        QTimer.singleShot(0, lambda i=dokument_id: self._fuellen(markieren=i))
        return True

    def notiz(self, text: str | None = None) -> bool:
        """Notiz zum markierten Eintrag (leer = entfernen)."""
        b = self.markiert()
        if b is None:
            return False
        if not isinstance(text, str):
            text, ok = QInputDialog.getMultiLineText(self, "Notiz", f"Notiz zu „{b.dokument['titel']}“ "
                                                     f"(Vertrag {b.dokument['vertragsnummer']}):", b.notiz)
            if not ok:
                return False
        b.notiz = text.strip()
        self.geaendert = True
        self._fuellen(markieren=b.dokument["id"])
        return True

    # ------------------------------------------------------------------
    # Ändern
    # ------------------------------------------------------------------
    def _nach_aenderung(self, dokument_id: int, meldung: str, vermerk: str):
        """Alle Einträge gegen den neuen Stand bewerten (ohne die Dateien zu lesen) und die Änderung vermerken."""
        b = self._befund(dokument_id)
        if b is not None:
            b.vermerken(vermerk, anmeldename())
        try:
            self.befunde, weg = self.dienst.neu_bewerten(self.befunde)
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            weg = []
        self._entfallen += [{"dokument_id": x.dokument["id"]} for x in weg]
        self.geaendert = True
        self._fuellen(markieren=dokument_id)
        self.ctx.message("Dokumente prüfen", meldung, "success")
        self.ctx.data_changed.emit()

    def _fehler(self, exc: Exception):
        QMessageBox.warning(self, "Dokumente prüfen", str(exc).strip())

    def _sitzung(self, codes: list[str], anlass: str):
        """Begründung nach dem Aktionskatalog (None = abgebrochen) und Sitzung mit Quelle „Dokumentprüfung“."""
        from .begruendung import begruendung_einholen

        grund = begruendung_einholen(self, self.ctx.db, codes, anlass)
        return None if grund is None else self.ctx.db.sitzung(grund=grund, quelle="Dokumentprüfung")

    def neu_zuordnen(self, ziel_vertrag_id: int | None = None) -> bool:
        """Markiertes Dokument einem anderen Vertrag zuordnen (ohne `ziel_vertrag_id` mit Auswahl)."""
        b = self.markiert()
        if b is None:
            return False
        d = b.dokument
        if ziel_vertrag_id is None:
            dlg = VertragWahlDialog(self.ctx.repo, f"„{d['titel']}“ hängt an Vertrag {d['vertragsnummer']} "
                                    f"({d['paechter_name']}).", d["vertrag_id"], b.vorschlag_vertrag_id, self)
            if dlg.exec_() != QDialog.Accepted or dlg.vertrag_id() is None:
                return False
            ziel_vertrag_id = dlg.vertrag_id()
        sitzung = self._sitzung(["DOKUMENT_UMGEHAENGT"], f"„{d['titel']}“ neu zuordnen")
        if sitzung is None:
            return False
        try:
            with sitzung:
                e = self.dienst.neu_zuordnen(d["id"], ziel_vertrag_id, anmeldename())
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            return False
        self._nach_aenderung(d["id"], f"„{d['titel']}“ von Vertrag {e['von']} nach {e['nach']} zugeordnet.",
                             f"von Vertrag {e['von']} nach {e['nach']} zugeordnet")
        return True

    def art_aendern(self, art: str | None = None, nachfragen: bool = True) -> bool:
        """Markiertes Dokument umstellen: Vertragsscan <-> sonstiges Dokument."""
        b = self.markiert()
        if b is None:
            return False
        d = b.dokument
        art = art or next(a for a in dp.ARTEN if a != d["art"])
        if nachfragen and QMessageBox.question(
                self, "Art ändern", f"„{d['titel']}“ (Vertrag {d['vertragsnummer']}) künftig als "
                f"{dp.ART_NAME[art]} führen?") != QMessageBox.Yes:
            return False
        sitzung = self._sitzung(["DOKUMENT_GEAENDERT"], f"Art von „{d['titel']}“ ändern")
        if sitzung is None:
            return False
        try:
            with sitzung:
                e = self.dienst.art_aendern(d["id"], art, anmeldename())
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            return False
        self._nach_aenderung(d["id"], f"„{d['titel']}“ ist jetzt {e['nach']}.", f"Art: {e['von']} → {e['nach']}")
        return True

    def paechter_aendern(self, paechter_id: int | None = None, neuer_paechter: dict | None = None) -> bool:
        """Pächter des Vertrags ändern, an dem das markierte Dokument hängt (ohne Angabe mit Auswahl)."""
        b = self.markiert()
        if b is None:
            return False
        d = b.dokument
        if paechter_id is None and neuer_paechter is None:
            dlg = PaechterWahlDialog(self.dienst, self.ctx.repo, b, self)
            if dlg.exec_() != QDialog.Accepted:
                return False
            paechter_id, neuer_paechter = dlg.paechter_id(), dlg.neuer_paechter()
        sitzung = self._sitzung(["PAECHTERWECHSEL"] + (["PAECHTER_ANGELEGT"] if neuer_paechter else []),
                                f"Pächter des Vertrags {d['vertragsnummer']} ändern")
        if sitzung is None:
            return False
        try:
            with sitzung:
                e = self.dienst.paechter_aendern(d["vertrag_id"], paechter_id, neuer_paechter, anmeldename(), d["id"])
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            return False
        neu = f" (neu angelegt als {e['partei_nr']})" if e["neu"] else ""
        self._nach_aenderung(d["id"], f"Vertrag {e['vertrag']}: Pächter jetzt {e['nach']}{neu}.",
                             f"Pächter des Vertrags {e['vertrag']}: {e['von']} → {e['nach']}{neu}")
        return True

    def vorschlag_uebernehmen(self, nachfragen: bool = True) -> bool:
        """Vorschlag der Prüfung umsetzen: andere Art, anderer Vertrag bzw. anderer Pächter des Vertrags."""
        b = self.markiert()
        if b is None or not b.hat_vorschlag:
            return False
        d = b.dokument
        if nachfragen and QMessageBox.question(
                self, "Vorschlag übernehmen", f"„{d['titel']}“ (Vertrag {d['vertragsnummer']}) ändern?\n\n"
                f"{b.vorschlag_text}") != QMessageBox.Yes:
            return False
        codes = ((["DOKUMENT_GEAENDERT"] if b.vorschlag_art else [])
                 + (["DOKUMENT_UMGEHAENGT"] if b.vorschlag_vertrag_id else [])
                 + (["PAECHTERWECHSEL"] if not b.vorschlag_vertrag_id and (b.vorschlag_paechter_id
                                                                           or b.vorschlag_paechter_neu) else []))
        sitzung = self._sitzung(codes, f"Vorschlag für „{d['titel']}“ übernehmen")
        if sitzung is None:
            return False
        schritte, ok = [], True
        sitzung.__enter__()
        try:
            if b.vorschlag_art:
                e = self.dienst.art_aendern(d["id"], b.vorschlag_art, anmeldename())
                schritte.append(f"Art: {e['von']} → {e['nach']}")
            if b.vorschlag_vertrag_id:
                e = self.dienst.neu_zuordnen(d["id"], b.vorschlag_vertrag_id, anmeldename())
                schritte.append(f"von Vertrag {e['von']} nach {e['nach']} zugeordnet")
            elif b.vorschlag_paechter_id or b.vorschlag_paechter_neu:
                e = self.dienst.paechter_aendern(d["vertrag_id"], b.vorschlag_paechter_id, b.vorschlag_paechter_neu,
                                                 anmeldename(), d["id"])
                schritte.append(f"Pächter des Vertrags {e['vertrag']}: {e['von']} → {e['nach']}"
                                + (f" (neu angelegt als {e['partei_nr']})" if e["neu"] else ""))
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            ok = False
        finally:
            sitzung.__exit__(None, None, None)
        if schritte:
            self._nach_aenderung(d["id"], f"„{d['titel']}“: " + "; ".join(schritte) + ".", "; ".join(schritte))
        return ok

    # ------------------------------------------------------------------
    # Prüfliste als Aufgabe
    # ------------------------------------------------------------------
    def snapshot(self) -> dict:
        return self.dienst.snapshot(self.befunde, self.umfang, self.abgebrochen, self.geprueft_am)

    def als_aufgabe_speichern(self, aufgabe_werte: dict | None = None) -> bool:
        """Stand der Liste speichern: in der verknüpften Aufgabe bzw. als neue Aufgabe (ohne `aufgabe_werte` mit dem
        Aufgabendialog). True = gespeichert."""
        if not self.befunde or self.aufgabe_abgeschlossen:
            return False
        aufgaben = self.ctx.aufgaben
        neu_id = None
        if self.aufgabe:
            aufgabe_id = self.aufgabe["aufgabe_id"]
        else:
            n = {s: sum(1 for b in self.befunde if b.status == s) for s in dp.STATUS_TEXT}
            umfang = f"Vertrag {self.umfang['vertragsnummer']}" if self.umfang else "alle Verträge"
            vorgabe = {
                "titel": f"Dokumentprüfung vom {datetime.now():%d.%m.%Y}",
                "beschreibung": f"Prüfliste der Vertragsdokumente ({umfang}): {len(self.befunde)} Dokument(e), "
                                f"{n[dp.ABWEICHUNG]} mit Abweichung, {n[dp.UNKLAR]} unklar, "
                                f"{n[dp.NICHT_PRUEFBAR]} nicht prüfbar. Öffnen über „Prüfliste öffnen …“.",
                "bezug": au.OHNE,
            }
            try:
                if aufgabe_werte is not None:
                    aufgabe_id = aufgaben.speichern(dict(vorgabe, **aufgabe_werte), bearbeiter=anmeldename())
                else:
                    from .aufgabe_dialog import AufgabeDialog
                    dlg = AufgabeDialog(aufgaben, aufgabe=vorgabe, parent=self, ctx=self.ctx,
                                        zusatz_bezug=f"Prüfliste mit {len(self.befunde)} Dokument(en)")
                    if dlg.exec_() != QDialog.Accepted or not dlg.aufgabe_id:
                        return False
                    aufgabe_id = dlg.aufgabe_id
            except Exception as exc:  # noqa: BLE001
                self._fehler(exc)
                return False
            neu_id = aufgabe_id
        try:
            self.dienst.pruefliste_speichern(aufgabe_id, self.snapshot(), anmeldename())
        except Exception as exc:  # noqa: BLE001
            if neu_id:  # keine Aufgabe ohne Prüfliste zurücklassen
                try:
                    aufgaben.loeschen(neu_id)
                except Exception:  # noqa: BLE001
                    pass
            self._fehler(exc)
            return False
        self.aufgabe = self.dienst.pruefliste_laden(aufgabe_id)
        self.geaendert = False
        self.setWindowTitle(f"Dokumente der Verträge prüfen – Aufgabe „{self.aufgabe['titel']}“")
        self._fuellen()
        self.ctx.message("Dokumente prüfen", f"Prüfliste in der Aufgabe „{self.aufgabe['titel']}“ gespeichert"
                         + (" – siehe Tab Aufgaben." if neu_id else "."), "success")
        self.ctx.data_changed.emit()
        return True

    def laden(self, aufgabe_id: int) -> bool:
        """Gespeicherte Prüfliste der Aufgabe laden und gegen den aktuellen Stand neu bewerten."""
        try:
            info = self.dienst.pruefliste_laden(aufgabe_id)
            if info is None:
                raise ValueError("An dieser Aufgabe ist keine Prüfliste gespeichert.")
            befunde, entfallen = self.dienst.aus_snapshot(info["daten"])
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            return False
        daten = info["daten"]
        self.aufgabe = info
        self.befunde, self._entfallen = befunde, entfallen
        self.abgebrochen = bool(daten.get("abgebrochen"))
        self.geprueft_am = daten.get("geprueft_am")
        self.umfang = daten.get("umfang")
        if self.umfang:
            self.vertrag = {"id": self.umfang["vertrag_id"], "vertragsnummer": self.umfang["vertragsnummer"]}
            self._umfang_anzeigen()
        (self.rb_einer if self.umfang else self.rb_alle).setChecked(True)
        self.geaendert = False
        self.setWindowTitle(f"Dokumente der Verträge prüfen – Aufgabe „{info['titel']}“")
        self._fuellen()
        return True

    def pruefliste_waehlen(self) -> bool:
        """Gespeicherte Prüfliste auswählen und laden."""
        try:
            listen = self.dienst.prueflisten()
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            return False
        if not listen:
            QMessageBox.information(self, "Prüfliste laden", "Es ist keine Prüfliste an einer laufenden Aufgabe "
                                    "gespeichert. Prüfen Sie zuerst und speichern Sie die Liste als Aufgabe.")
            return False
        dlg = PrueflisteWahlDialog(listen, self)
        if dlg.exec_() != QDialog.Accepted or dlg.aufgabe_id() is None:
            return False
        if not self._ungespeichert_klaeren("Prüfliste laden"):
            return False
        return self.laden(dlg.aufgabe_id())

    # ------------------------------------------------------------------
    def dokument_oeffnen(self) -> Path | None:
        b = self.markiert()
        if b is None:
            return None
        d = b.dokument
        try:  # Kopie, nur erlaubte Dateitypen (Issue #443)
            pfad = datei_oeffnen.dokument_kopie(self.ctx.dokumente, self.ctx.stammdaten, d)
        except Exception as exc:  # noqa: BLE001
            self._fehler(exc)
            return None
        datei_oeffnen.mit_standardprogramm_oeffnen(pfad)
        return pfad

    def vertrag_zeigen(self):
        b = self.markiert()
        if b is not None:
            self.ctx.show_vertrag_requested.emit(int(b.dokument["vertrag_id"]), None)
            self.ctx.detail_panel_requested.emit("dokumente")

    def liste_speichern(self, pfad: str | None = None) -> Path | None:
        """Angezeigte Liste als CSV (Semikolon, UTF-8 mit BOM für Excel)."""
        if not isinstance(pfad, str):
            pfad, _ = QFileDialog.getSaveFileName(self, "Liste speichern", "Dokumentpruefung.csv", "CSV (*.csv)")
            if not pfad:
                return None
        ziel = Path(pfad)
        if ziel.suffix.lower() != ".csv":
            ziel = ziel.with_suffix(".csv")
        with ziel.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv_sicher.writer(f, delimiter=";")
            w.writerow(self.SPALTEN + ["erledigt", "Notiz / Bearbeitung"])
            for b in self.sichtbare():
                w.writerow(self._zeile(b) + ["ja" if b.erledigt else "", self._bearbeitung(b).replace("\n", "; ")])
        self.ctx.message("Dokumente prüfen", f"Liste gespeichert: {ziel}", "success")
        return ziel
