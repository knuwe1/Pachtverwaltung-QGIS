# -*- coding: utf-8 -*-
"""
Dialog „Vertragsscan einlesen“ (Issue #22).

Links: Seitenvorschau und erkannter Text. Rechts: Prüfformular – Ziel (neuer Vertrag im Status
ENTWURF oder bestehender Vertrag), Pächter (Vorschläge oder neu), Vertragsdaten, Flurstücke
(ALKIS-Abgleich), Unterschriften und bei bestehenden Verträgen die Abweichungen.
Jedes erkannte Feld zeigt seine Sicherheit (✔ erkannt, ? unsicher, – nicht gefunden) und die
Fundstelle im Tooltip. Übernommen wird ausschließlich, was der Nutzer bestätigt.
"""

from datetime import date

from qgis.PyQt.QtCore import QDate, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QImage, QPixmap
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pachtkern import pdf_lesen
from pachtkern.vertragsscan import GEFUNDEN, MEHRDEUTIG, Analyse, VertragsscanService
from pachtkern.vertragsscan_extraktion import ERKANNT, FEHLT, UNSICHER, Feld, Partei
from pachtkern.vertragsarten import STANDARD, VertragsartService, eintraege_fuer_auswahl
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen

ZAHLUNGSWEISEN = ["JAEHRLICH", "HALBJAEHRLICH", "QUARTALSWEISE", "MONATLICH"]
ZINS_BEZUG = [("JAHR", "€ pro Jahr (pauschal)"), ("HA", "€ je ha"), ("AR", "€ je Ar"), ("QM", "€ je m²")]
MARKER = {ERKANNT: ("✔", "#27ae60"), UNSICHER: ("?", "#e67e22"), FEHLT: ("–", "#95a5a6")}


def _qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


class VertragsscanDialog(QDialog):
    def __init__(self, ctx, service: VertragsscanService, pdf_pfad: str, auslesen: bool = True,
                 vorgabe_vertrag: dict | None = None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.service = service
        self.pdf_pfad = pdf_pfad
        self.vorgabe_vertrag = vorgabe_vertrag
        self.analyse: Analyse | None = None
        self.ergebnis_vertrag_id: int | None = None
        self.ergebnis_neu = False
        self._marker: dict[str, QLabel] = {}
        self._seite = 0
        self.setWindowTitle(f"Vertragsscan einlesen – {pdf_pfad.replace(chr(92), '/').rsplit('/', 1)[-1]}")
        self.resize(1180, 820)
        self._build_ui()
        self._lade_listen()
        self._analysieren(ocr=auslesen)
        hilfe_einbauen(self, "vertragsscan")

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------
    def _build_ui(self):
        lay = QVBoxLayout(self)
        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        split = QSplitter(Qt.Horizontal)
        lay.addWidget(split, 1)

        # links: Vorschau
        links = QTabWidget()
        vorschau = QWidget()
        vl = QVBoxLayout(vorschau)
        nav = QHBoxLayout()
        self.btn_zurueck = QPushButton("◀")
        self.btn_vor = QPushButton("▶")
        self.lbl_seite = QLabel()
        self.btn_zurueck.clicked.connect(lambda: self._zeige_seite(self._seite - 1))
        self.btn_vor.clicked.connect(lambda: self._zeige_seite(self._seite + 1))
        for w in (self.btn_zurueck, self.lbl_seite, self.btn_vor):
            nav.addWidget(w)
        nav.addStretch(1)
        vl.addLayout(nav)
        self.scroll_bild = QScrollArea()
        self.scroll_bild.setWidgetResizable(False)
        self.lbl_bild = QLabel("Keine Vorschau verfügbar.")
        self.lbl_bild.setAlignment(Qt.AlignCenter)
        self.scroll_bild.setWidget(self.lbl_bild)
        vl.addWidget(self.scroll_bild, 1)
        links.addTab(vorschau, "Seiten")
        self.txt_erkannt = QPlainTextEdit()
        self.txt_erkannt.setReadOnly(True)
        links.addTab(self.txt_erkannt, "Erkannter Text")
        split.addWidget(links)

        # rechts: Prüfformular
        rechts = self.scroll_form = QScrollArea()
        rechts.setWidgetResizable(True)
        form_w = QWidget()
        self.form = QVBoxLayout(form_w)
        rechts.setWidget(form_w)
        split.addWidget(rechts)
        split.setSizes([520, 660])

        self._build_ziel()
        self._build_paechter()
        self._build_vertrag()
        self._build_flurstuecke()
        self._build_unterschriften()
        self._build_abweichungen()
        self.form.addStretch(1)

        unten = QHBoxLayout()
        self.chk_aktiv = QCheckBox("Als aktive Version des Vertragsscans speichern")
        self.chk_aktiv.setChecked(True)
        unten.addWidget(self.chk_aktiv)
        unten.addStretch(1)
        self.btn_auslesen = QPushButton("Erneut auslesen")
        self.btn_auslesen.setToolTip("Inhalt erneut lesen (mit Texterkennung)")
        self.btn_auslesen.clicked.connect(lambda: self._analysieren(ocr=True))
        unten.addWidget(self.btn_auslesen)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        self.buttons.accepted.connect(self._uebernehmen)
        self.buttons.rejected.connect(self.reject)
        unten.addWidget(self.buttons)
        lay.addLayout(unten)

    def _gruppe(self, titel: str) -> QFormLayout:
        box = QGroupBox(titel)
        fl = QFormLayout(box)
        self.form.addWidget(box)
        return fl

    def _zeile(self, fl: QFormLayout, key: str, titel: str, widget):
        """Formularzeile mit Sicherheits-Marker vor dem Feld."""
        row = QHBoxLayout()
        m = QLabel(MARKER[FEHLT][0])
        m.setFixedWidth(16)
        self._marker[key] = m
        row.addWidget(m)
        if isinstance(widget, QHBoxLayout):
            row.addLayout(widget, 1)
        else:
            row.addWidget(widget, 1)
        fl.addRow(titel, row)

    def _build_ziel(self):
        fl = self._gruppe("Ziel")
        self.rb_neu = QRadioButton("Neuen Pachtvertrag anlegen (Status ENTWURF)")
        self.rb_bestehend = QRadioButton("Bestehendem Pachtvertrag zuordnen")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_neu)
        grp.addButton(self.rb_bestehend)
        self.cb_vertrag = QComboBox()
        self.cb_vertrag.setMinimumContentsLength(30)
        self.lbl_vertrag_hinweis = QLabel()
        self.lbl_vertrag_hinweis.setWordWrap(True)
        fl.addRow(self.rb_neu)
        fl.addRow(self.rb_bestehend)
        fl.addRow("Vertrag:", self.cb_vertrag)
        fl.addRow(self.lbl_vertrag_hinweis)
        self.rb_neu.toggled.connect(self._ziel_geaendert)
        self.cb_vertrag.currentIndexChanged.connect(lambda _i: self._ziel_geaendert())

    def _build_paechter(self):
        fl = self._gruppe("Pächter")
        self.grp_paechter = fl.parentWidget()
        self.rb_p_vorhanden = QRadioButton("Vorhandenen Pächter verwenden")
        self.rb_p_neu = QRadioButton("Neuen Pächter anlegen")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_p_vorhanden)
        grp.addButton(self.rb_p_neu)
        self.cb_paechter = QComboBox()
        self.ed_p = {k: QLineEdit() for k in ("partei_nr", "anrede", "nachname_oder_firma", "vorname", "ansprechpartner",
                                              "strasse_hausnr", "plz", "ort", "betriebsnummer_lw")}
        self.ed_p["ansprechpartner"].setToolTip("Ansprechpartner bzw. Vertreter einer Firma, eines Vereins oder einer "
                                                "Einrichtung – wird in der Bemerkung des neuen Pächters festgehalten")
        self.ed_p["nachname_oder_firma"].setPlaceholderText("Pflichtfeld")
        fl.addRow(self.rb_p_vorhanden)
        self._zeile(fl, "paechter", "Pächter:", self.cb_paechter)
        fl.addRow(self.rb_p_neu)
        for key, titel in (("partei_nr", "Partei-Nr.:*"), ("anrede", "Anrede:"), ("nachname_oder_firma", "Name/Firma:*"),
                           ("vorname", "Vorname:"), ("ansprechpartner", "Ansprechpartner:"),
                           ("strasse_hausnr", "Straße:"), ("plz", "PLZ:"), ("ort", "Ort:"),
                           ("betriebsnummer_lw", "Betriebsnummer:")):
            fl.addRow(titel, self.ed_p[key])
        self.rb_p_vorhanden.toggled.connect(self._paechter_modus)

    def _build_vertrag(self):
        fl = self._gruppe("Vertragsdaten")
        self.ed_nr = QLineEdit()
        self.ed_az = QLineEdit()
        self.cb_art = QComboBox()
        try:  # Vertragsarten aus dem Katalog (Issue #143)
            arten = VertragsartService(self.ctx.db).liste()
        except Exception:  # noqa: BLE001 – Datenbank vor dem Update
            arten = [{"code": c, "bezeichnung": c.capitalize(), "aktiv": True}
                     for c in ("LANDPACHT", "KLEINGARTEN", "JAGDPACHT", "GESTATTUNG", "SONSTIGES")]
        for text, code in eintraege_fuer_auswahl(arten):
            self.cb_art.addItem(text, code)
        self.cb_nutzung = QComboBox()
        self.dt_beginn = QDateEdit()
        self.dt_ende = QDateEdit()
        for d in (self.dt_beginn, self.dt_ende):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy")
        self.dt_beginn.setDate(QDate(date.today().year, 10, 1))
        self.dt_ende.setDate(QDate(date.today().year + 12, 9, 30))
        self.chk_unbefristet = QCheckBox("unbefristet")
        self.chk_unbefristet.toggled.connect(lambda c: self.dt_ende.setEnabled(not c))
        ende = QHBoxLayout()
        ende.addWidget(self.dt_ende, 1)
        ende.addWidget(self.chk_unbefristet)
        self.sp_kuendigung = QSpinBox()
        self.sp_kuendigung.setRange(0, 60)
        self.sp_kuendigung.setValue(6)
        self.sp_kuendigung.setSuffix(" Monate")
        self.sp_verl = QSpinBox()
        self.sp_verl.setRange(0, 20)
        self.sp_verl.setValue(1)
        self.sp_verl.setSuffix(" Jahr(e)")
        self.cb_zahlung = QComboBox()
        self.cb_zahlung.addItems(ZAHLUNGSWEISEN)
        self.ed_faellig = QLineEdit()
        self.ed_faellig.setPlaceholderText("z. B. 01.10.")
        self.sp_zins = QDoubleSpinBox()
        self.sp_zins.setRange(0, 1_000_000)
        self.sp_zins.setDecimals(2)
        self.cb_bezug = QComboBox()
        for code, text in ZINS_BEZUG:
            self.cb_bezug.addItem(text, code)
        zins = QHBoxLayout()
        zins.addWidget(self.sp_zins, 1)
        zins.addWidget(self.cb_bezug)
        self.txt_vereinbarungen = QPlainTextEdit()
        self.txt_vereinbarungen.setMaximumHeight(80)
        for key, titel, w in (
            ("vertragsnummer", "Vertragsnummer:*", self.ed_nr), ("aktenzeichen", "Aktenzeichen:", self.ed_az),
            ("vertragsart", "Vertragsart:", self.cb_art), ("nutzungsart", "Nutzungsart:", self.cb_nutzung),
            ("pachtbeginn", "Pachtbeginn:*", self.dt_beginn), ("pachtende", "Pachtende:", ende),
            ("kuendigungsfrist_monate", "Kündigungsfrist:", self.sp_kuendigung),
            ("auto_verlaengerung_jahre", "Verlängerung:", self.sp_verl),
            ("zahlungsweise", "Zahlungsweise:", self.cb_zahlung), ("faelligkeitstag", "Fälligkeit:", self.ed_faellig),
            ("pachtzins", "Pachtzins:", zins), ("besondere_vereinbarungen", "Besondere Vereinbarungen:", self.txt_vereinbarungen),
        ):
            self._zeile(fl, key, titel, w)
        self.lbl_verpaechter = QLabel("–")
        self._zeile(fl, "verpaechter", "Verpächter (lt. Vertrag):", self.lbl_verpaechter)
        self.lbl_datum = QLabel("–")
        self._zeile(fl, "vertragsdatum", "Vertragsdatum:", self.lbl_datum)

    def _build_flurstuecke(self):
        fl = self._gruppe("Flurstücke")
        self.grp_flst = fl.parentWidget()
        self.tbl_flst = QTableWidget(0, 3)
        self.tbl_flst.setHorizontalHeaderLabels(["Angabe im Vertrag", "ALKIS-Flurstück", "Hinweis"])
        self.tbl_flst.verticalHeader().setVisible(False)
        self.tbl_flst.setSelectionMode(QAbstractItemView.NoSelection)
        _spalten(self.tbl_flst, {0: QHeaderView.Stretch, 1: QHeaderView.Stretch, 2: QHeaderView.Stretch})
        self.tbl_flst.setWordWrap(True)
        self.tbl_flst.setMinimumHeight(130)
        fl.addRow(self.tbl_flst)
        row = QHBoxLayout()
        btn = QPushButton("Flurstück hinzufügen …")
        btn.clicked.connect(self._flurstueck_hinzufuegen)
        row.addWidget(btn)
        row.addStretch(1)
        fl.addRow(row)
        self.lbl_flst_info = QLabel("Je Flurstück wird ein Pachtlos aus der ALKIS-Geometrie angelegt "
                                    "(ganzes Flurstück; Teilflächen später im GIS anpassen).")
        self.lbl_flst_info.setWordWrap(True)
        self.lbl_flst_info.setEnabled(False)
        fl.addRow(self.lbl_flst_info)

    def _build_unterschriften(self):
        fl = self._gruppe("Unterschriften (Vorschlag – bitte bestätigen)")
        self.chk_u_paechter = QCheckBox("vom Pächter unterschrieben")
        self.chk_u_verpaechter = QCheckBox("vom Verpächter unterschrieben")
        self._zeile(fl, "u_paechter", "Pächter:", self.chk_u_paechter)
        self._zeile(fl, "u_verpaechter", "Verpächter:", self.chk_u_verpaechter)

    def _build_abweichungen(self):
        fl = self._gruppe("Abweichungen zum bestehenden Vertrag")
        self.grp_abw = fl.parentWidget()
        self.tbl_abw = QTableWidget(0, 4)
        self.tbl_abw.setHorizontalHeaderLabels(["Übernehmen", "Feld", "Gespeichert", "Lt. Scan"])
        self.tbl_abw.verticalHeader().setVisible(False)
        _spalten(self.tbl_abw, {0: QHeaderView.ResizeToContents, 1: QHeaderView.ResizeToContents,
                                2: QHeaderView.Stretch, 3: QHeaderView.Stretch})
        self.tbl_abw.setMinimumHeight(140)
        fl.addRow(self.tbl_abw)
        btn = QPushButton("Vergleich aktualisieren")
        btn.clicked.connect(self._vergleich)
        row = QHBoxLayout()
        row.addWidget(btn)
        row.addStretch(1)
        fl.addRow(row)
        fl.addRow(QLabel("Die Abweichungen dienen der Information; nur angehakte Werte werden übernommen."))

    # ------------------------------------------------------------------
    # Daten
    # ------------------------------------------------------------------
    def _lade_listen(self):
        self.cb_nutzung.clear()
        for n in self.ctx.repo.list_nutzungsarten():
            self.cb_nutzung.addItem(f"{n['bezeichnung']} ({n['code']})", n["code"])
        self._vertraege = [v for v in self.ctx.repo.list_vertraege() if v.get("ist_aktuelle_version", True)]
        self._parteien = self.ctx.repo.list_parteien()
        self.ed_p["partei_nr"].setText(self.service.naechste_nummer("partei", "partei_nr", f"P-{date.today().year}-"))

    def _analysieren(self, ocr: bool):
        status = pdf_lesen.ocr_status()
        ocr = ocr and status["kann_ocr"]
        fortschritt = QProgressDialog("PDF wird gelesen …", None, 0, 1, self)
        fortschritt.setWindowTitle("Vertragsscan")
        fortschritt.setWindowModality(Qt.WindowModal)
        fortschritt.setMinimumDuration(300)

        def melde(i, n, text):
            fortschritt.setMaximum(max(n, 1))
            fortschritt.setValue(i)
            fortschritt.setLabelText(text)
            QApplication.processEvents()

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.analyse = self.service.analysiere(self.pdf_pfad, ocr=ocr, fortschritt=melde)
            fehler = None
        except Exception as exc:  # noqa: BLE001 – Datei bleibt zuordenbar, auch wenn das Lesen scheitert
            self.analyse, fehler = None, str(exc)
        finally:
            QApplication.restoreOverrideCursor()
            fortschritt.close()
        self._fuelle(status, fehler)

    def _fuelle(self, status: dict, fehler: str | None):
        a = self.analyse
        hinweise = []
        if fehler:
            hinweise.append(f"<span style='color:#c0392b'>Die Datei konnte nicht ausgelesen werden: {esc(fehler)}</span> "
                            "Sie kann trotzdem einem Vertrag zugeordnet werden.")
        elif a:
            n_ocr = a.ocr_seiten
            hinweise.append(f"{len(a.seiten)} Seite(n) gelesen" + (f", davon {n_ocr} per Texterkennung." if n_ocr else "."))
            if not any(s.text.strip() for s in a.seiten):
                hinweise.append("<b>Es wurde kein Text erkannt.</b>" + (
                    "" if status["kann_ocr"] else " Die Texterkennung ist auf diesem Arbeitsplatz nicht verfügbar "
                    "(siehe Stammdaten → Texterkennung)."))
        self.btn_auslesen.setEnabled(status["kann_ocr"])
        self.lbl_status.setText(" ".join(hinweise) + " Bitte alle Angaben prüfen; ✔ erkannt, ? unsicher, – nicht gefunden.")
        self.txt_erkannt.setPlainText("\n\n".join(
            f"──── Seite {s.nr} ({'Textebene' if s.quelle == pdf_lesen.QUELLE_TEXT else 'Texterkennung' if s.quelle else 'kein Text'}) ────\n{s.text.strip()}"
            for s in (a.seiten if a else [])
        ))
        self._zeige_seite(0)
        felder = a.felder if a else {}
        f = lambda k: felder.get(k, Feld())  # noqa: E731

        # Ziel & Vertragsvorschläge
        self.cb_vertrag.blockSignals(True)
        self.cb_vertrag.clear()
        vorschlag_ids = []
        for grund, v in (a.vertrag_vorschlaege if a else []):
            text = v.get("auswahl_text") or f"{v['vertragsnummer']} – {v.get('paechter_name') or ''}"
            self.cb_vertrag.addItem(f"★ {text} ({grund})", v["id"])
            vorschlag_ids.append(v["id"])
        for v in self._vertraege:
            if v["id"] not in vorschlag_ids:
                self.cb_vertrag.addItem(f"{v['auswahl_text']} ({v['status']})", v["id"])
        self.cb_vertrag.blockSignals(False)
        # Ziel: eindeutiger Treffer (gleiche Vertragsnummer/Aktenzeichen) vor dem gerade gewählten Vertrag
        starker = next((v for g, v in (a.vertrag_vorschlaege if a else [])
                        if "Vertragsnummer" in g or "Aktenzeichen" in g), None)
        if starker or self.vorgabe_vertrag:
            ziel = starker or self.vorgabe_vertrag
            self.cb_vertrag.setCurrentIndex(max(0, self.cb_vertrag.findData(ziel["id"])))
            self.rb_bestehend.setChecked(True)
        else:
            self.rb_neu.setChecked(True)
        if vorschlag_ids:
            self.lbl_vertrag_hinweis.setText(f"★ = {len(vorschlag_ids)} passende(r) Vertrag/Verträge gefunden – "
                                             "bitte prüfen, ob der Scan zu einem davon gehört (Doppelanlage vermeiden).")

        # Pächter
        p: Partei | None = f("paechter").wert
        self.cb_paechter.clear()
        vorgeschlagen = []
        for score, k in (a.paechter_vorschlaege if a else []):
            self.cb_paechter.addItem(f"★ {k['nachname_oder_firma']}{', ' + k['vorname'] if k.get('vorname') else ''} "
                                     f"({k['partei_nr']}) – Übereinstimmung {score:.0%}", k["id"])
            vorgeschlagen.append(k["id"])
        for k in self._parteien:
            if k["id"] not in vorgeschlagen:
                self.cb_paechter.addItem(f"{k['nachname_oder_firma']}{', ' + k['vorname'] if k.get('vorname') else ''} "
                                         f"({k['partei_nr']})", k["id"])
        if p:
            for key in ("anrede", "nachname_oder_firma", "vorname", "ansprechpartner", "strasse_hausnr", "plz", "ort",
                        "betriebsnummer_lw"):
                self.ed_p[key].setText(getattr(p, key) or "")
        sicherer_treffer = bool(vorgeschlagen) and a.paechter_vorschlaege[0][0] >= 0.9
        (self.rb_p_vorhanden if sicherer_treffer or not p else self.rb_p_neu).setChecked(True)
        self._paechter_modus()
        self._setze_marker("paechter", f("paechter"))

        # Vertragsfelder
        nr = f("vertragsnummer")
        self.ed_nr.setText(nr.wert if nr.gefunden else self.service.naechste_nummer(
            "vertrag", "vertragsnummer", f"PV-{date.today().year}-"))
        self._setze_marker("vertragsnummer", nr, "" if nr.gefunden else "Keine Vertragsnummer erkannt – nächste freie Nummer vorgeschlagen.")
        self._setze_text(self.ed_az, "aktenzeichen", f("aktenzeichen"))
        self._setze_combo(self.cb_art, "vertragsart", f("vertragsart"), daten=True)
        self._setze_combo(self.cb_nutzung, "nutzungsart", f("nutzungsart"), daten=True)
        for key, widget in (("pachtbeginn", self.dt_beginn), ("pachtende", self.dt_ende)):
            fe = f(key)
            if fe.gefunden and fe.wert:
                widget.setDate(_qdate(fe.wert))
            self._setze_marker(key, fe)
        unbef = f("unbefristet")
        self.chk_unbefristet.setChecked(bool(unbef.wert) or (not f("pachtende").gefunden and bool(a)))
        if unbef.gefunden:
            self._setze_marker("pachtende", unbef, "unbefristet")
        for key, spin in (("kuendigungsfrist_monate", self.sp_kuendigung), ("auto_verlaengerung_jahre", self.sp_verl)):
            fe = f(key)
            if fe.gefunden and fe.wert is not None:
                spin.setValue(int(fe.wert))
            self._setze_marker(key, fe)
        self._setze_combo(self.cb_zahlung, "zahlungsweise", f("zahlungsweise"))
        self._setze_text(self.ed_faellig, "faelligkeitstag", f("faelligkeitstag"))
        zins = f("pachtzins")
        if zins.gefunden:
            self.sp_zins.setValue(float(zins.wert["betrag"]))
            self.cb_bezug.setCurrentIndex(max(0, self.cb_bezug.findData(zins.wert["bezug"])))
        self._setze_marker("pachtzins", zins)
        ver = f("besondere_vereinbarungen")
        if ver.gefunden:
            self.txt_vereinbarungen.setPlainText(ver.wert)
        self._setze_marker("besondere_vereinbarungen", ver)
        verp = f("verpaechter")
        self.lbl_verpaechter.setText(verp.wert or "–")
        self._setze_marker("verpaechter", verp)
        dat = f("vertragsdatum")
        self.lbl_datum.setText(dat.wert.strftime("%d.%m.%Y") if dat.gefunden and dat.wert else "–")
        self._setze_marker("vertragsdatum", dat)

        # Flurstücke
        self.tbl_flst.setRowCount(0)
        for t in (a.flurstuecke if a else []):
            self._flurstueck_zeile(t.angabe.bezeichnung, t.kandidaten, t.gml_id, t.hinweis, t.status)

        # Unterschriften
        for key, chk, rolle in (("u_paechter", self.chk_u_paechter, "paechter"),
                                ("u_verpaechter", self.chk_u_verpaechter, "verpaechter")):
            fe = a.unterschriften.get(rolle, Feld()) if a else Feld()
            chk.setChecked(bool(fe.wert))
            self._setze_marker(key, fe)
        self._ziel_geaendert()

    def _setze_marker(self, key: str, feld: Feld, extra: str = ""):
        m = self._marker.get(key)
        if not m:
            return
        zeichen, farbe = MARKER.get(feld.sicherheit, MARKER[FEHLT])
        m.setText(f"<b style='color:{farbe}'>{zeichen}</b>")
        tip = {ERKANNT: "Erkannt", UNSICHER: "Unsicher – bitte prüfen", FEHLT: "Nicht gefunden"}[feld.sicherheit]
        if feld.seite:
            tip += f" (Seite {feld.seite})"
        if feld.beleg:
            tip += f":\n„{feld.beleg}“"
        if extra:
            tip += f"\n{extra}"
        m.setToolTip(tip)

    def _setze_text(self, edit: QLineEdit, key: str, feld: Feld):
        if feld.gefunden and feld.wert:
            edit.setText(str(feld.wert))
        self._setze_marker(key, feld)

    def _setze_combo(self, combo: QComboBox, key: str, feld: Feld, daten: bool = False):
        if feld.gefunden and feld.wert:
            idx = combo.findData(feld.wert) if daten else combo.findText(feld.wert)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self._setze_marker(key, feld)

    def _flurstueck_zeile(self, angabe: str, kandidaten: list, gml_id, hinweis: str, status: str):
        r = self.tbl_flst.rowCount()
        self.tbl_flst.insertRow(r)
        self.tbl_flst.setItem(r, 0, QTableWidgetItem(angabe))
        cb = QComboBox()
        cb.addItem("– nicht übernehmen –", None)
        for k in kandidaten:
            text = f"{k.get('gemarkung_name') or k['gemarkungsnummer']}, Flur {k['flurnummer']}, Flst. {k['flurstuecksnummer_kurz']}"
            if k.get("amtlicheflaeche"):
                text += f" ({float(k['amtlicheflaeche']):,.0f} m²)".replace(",", ".")
            cb.addItem(text, k["gml_id"])
        if gml_id:
            cb.setCurrentIndex(max(0, cb.findData(gml_id)))
        verpachtet = next((k.get("verpachtet_in") for k in kandidaten if k["gml_id"] == gml_id and k.get("verpachtet_in")), "")
        if verpachtet:
            hinweis = (hinweis + " " if hinweis else "") + f"Bereits verpachtet in: {verpachtet}."
        self.tbl_flst.setCellWidget(r, 1, cb)
        item = QTableWidgetItem(hinweis or ("eindeutig gefunden" if status == GEFUNDEN else ""))
        item.setToolTip(hinweis)
        if status != GEFUNDEN or verpachtet or hinweis:
            item.setForeground(QBrush(QColor("#d35400" if status in (GEFUNDEN, MEHRDEUTIG) else "#c0392b")))
        self.tbl_flst.setItem(r, 2, item)
        self.tbl_flst.item(r, 0).setToolTip(angabe)
        self.tbl_flst.resizeRowToContents(r)

    def _flurstueck_hinzufuegen(self):
        text, ok = QInputDialog.getText(self, "Flurstück suchen", "Flurstücksnummer (z. B. 412/1) oder Kennzeichen:")
        if not ok or not text.strip():
            return
        treffer = self.service.suche_flurstuecke(text)
        if not treffer:
            QMessageBox.information(self, "Flurstück suchen", f"Kein aktuelles Flurstück zu „{text}“ gefunden.")
            return
        self._flurstueck_zeile(f"(manuell) {text.strip()}", treffer, treffer[0]["gml_id"] if len(treffer) == 1 else None,
                               "" if len(treffer) == 1 else f"{len(treffer)} Treffer – bitte auswählen.",
                               GEFUNDEN if len(treffer) == 1 else MEHRDEUTIG)

    # ------------------------------------------------------------------
    # Interaktion
    # ------------------------------------------------------------------
    def _zeige_seite(self, idx: int):
        seiten = self.analyse.seiten if self.analyse else []
        if not seiten:
            self.lbl_seite.setText("–")
            self.btn_zurueck.setEnabled(False)
            self.btn_vor.setEnabled(False)
            return
        idx = max(0, min(idx, len(seiten) - 1))
        self._seite = idx
        self.lbl_seite.setText(f"Seite {idx + 1} / {len(seiten)}")
        self.btn_zurueck.setEnabled(idx > 0)
        self.btn_vor.setEnabled(idx < len(seiten) - 1)
        bild = seiten[idx].bild
        if bild is None:
            self.lbl_bild.setText("Keine Vorschau verfügbar.")
            self.lbl_bild.adjustSize()
            return
        img = QImage.fromData(pdf_lesen.pgm_bytes(bild))
        breite = max(300, self.scroll_bild.viewport().width() - 4)
        self.lbl_bild.setPixmap(QPixmap.fromImage(img).scaledToWidth(breite, Qt.SmoothTransformation))
        self.lbl_bild.adjustSize()

    def _ziel_geaendert(self, *_):
        neu = self.rb_neu.isChecked()
        self.cb_vertrag.setEnabled(not neu)
        self.grp_paechter.setEnabled(neu)
        self.ed_nr.setEnabled(neu)
        self.lbl_flst_info.setVisible(neu)
        self.tbl_flst.setEnabled(neu)
        self.grp_abw.setVisible(not neu)
        self.buttons.button(QDialogButtonBox.Ok).setText("Vertrag anlegen" if neu else "Zuordnen")
        if not neu:
            self._vergleich()

    def _paechter_modus(self, *_):
        vorhanden = self.rb_p_vorhanden.isChecked()
        self.cb_paechter.setEnabled(vorhanden)
        for e in self.ed_p.values():
            e.setEnabled(not vorhanden)

    def werte(self) -> dict:
        """Geprüfte Vertragsfelder aus dem Formular."""
        betrag = self.sp_zins.value() or None
        bezug = self.cb_bezug.currentData()
        return {
            "vertragsnummer": self.ed_nr.text().strip(),
            "aktenzeichen": self.ed_az.text().strip() or None,
            "vertragsart": self.cb_art.currentData() or STANDARD,
            "nutzungsart_code": self.cb_nutzung.currentData(),
            "pachtbeginn": self.dt_beginn.date().toPyDate(),
            "pachtende": None if self.chk_unbefristet.isChecked() else self.dt_ende.date().toPyDate(),
            "kuendigungsfrist_monate": self.sp_kuendigung.value(),
            "auto_verlaengerung_jahre": self.sp_verl.value(),
            "zahlungsweise": self.cb_zahlung.currentText(),
            "faelligkeitstag": self.ed_faellig.text().strip() or None,
            "pachtzins_pauschal_eur": betrag if bezug == "JAHR" else None,
            "pachtzins": {"betrag": betrag, "bezug": bezug} if betrag else None,
            "besondere_vereinbarungen": self.txt_vereinbarungen.toPlainText().strip() or None,
            "unterschrift_paechter": self.chk_u_paechter.isChecked(),
            "unterschrift_verpaechter": self.chk_u_verpaechter.isChecked(),
        }

    def _vergleich(self):
        vid = self.cb_vertrag.currentData()
        self.tbl_abw.setRowCount(0)
        if vid is None:
            return
        try:
            gespeichert = self.service.lade_vertrag(vid)
        except Exception:  # noqa: BLE001
            return
        werte = self.werte() if self.analyse else {}
        # nur tatsächlich im Scan gefundene Werte vergleichen
        gefunden = {k for k, fe in (self.analyse.felder.items() if self.analyse else []) if fe.gefunden}
        gefunden |= {"pachtzins_pauschal_eur"} if "pachtzins" in gefunden else set()
        werte = {k: v for k, v in werte.items() if k in gefunden}
        for feld, titel, alt, neu in self.service.vergleiche(gespeichert, werte):
            r = self.tbl_abw.rowCount()
            self.tbl_abw.insertRow(r)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Unchecked)
            chk.setData(Qt.UserRole, feld)
            self.tbl_abw.setItem(r, 0, chk)
            for c, val in enumerate((titel, _fmt(alt), _fmt(neu)), start=1):
                item = QTableWidgetItem(val)
                item.setToolTip(val)
                self.tbl_abw.setItem(r, c, item)

    # ------------------------------------------------------------------
    # Übernahme
    # ------------------------------------------------------------------
    def _metadaten(self, werte: dict) -> dict:
        if self.analyse:
            return self.analyse.metadaten(werte)
        return {"quelle_datei": self.pdf_pfad.replace("\\", "/").rsplit("/", 1)[-1], "erkennung": None,
                "bestaetigt": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in werte.items()}}

    def _uebernehmen(self):
        werte = self.werte()
        try:
            if self.rb_neu.isChecked():
                self._neuer_vertrag(werte)
            else:
                self._zuordnen(werte)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Vertragsscan", f"Die Übernahme ist fehlgeschlagen:\n{exc}")
            return
        self.accept()

    def _neuer_vertrag(self, werte: dict):
        if not werte["vertragsnummer"]:
            raise ValueError("Bitte eine Vertragsnummer angeben.")
        if any(v["vertragsnummer"].lower() == werte["vertragsnummer"].lower() for v in self._vertraege):
            raise ValueError(f"Die Vertragsnummer {werte['vertragsnummer']} ist bereits vergeben.")
        daten = dict(werte)
        if self.rb_p_vorhanden.isChecked():
            if self.cb_paechter.currentData() is None:
                raise ValueError("Bitte einen Pächter auswählen.")
            daten["paechter_id"] = self.cb_paechter.currentData()
        else:
            neu = {k: e.text().strip() for k, e in self.ed_p.items()}
            if not neu["nachname_oder_firma"] or not neu["partei_nr"]:
                raise ValueError("Für den neuen Pächter sind Partei-Nr. und Name/Firma Pflicht.")
            daten["neuer_paechter"] = neu
        bezug = werte["pachtzins"]["bezug"] if werte["pachtzins"] else "JAHR"
        betrag = werte["pachtzins"]["betrag"] if werte["pachtzins"] else 0
        daten["preis_pro_einheit_eur"] = {"HA": betrag, "AR": betrag * 100, "QM": betrag}.get(bezug, 0)
        daten["berechnungsmodus"] = "QM_PREIS" if bezug == "QM" else "HEKTARPREIS"
        flst = []
        for r in range(self.tbl_flst.rowCount()):
            gml = self.tbl_flst.cellWidget(r, 1).currentData()
            if gml and gml not in [f["gml_id"] for f in flst]:
                text = self.tbl_flst.cellWidget(r, 1).currentText()
                flst.append({"gml_id": gml, "nutzungsart_code": werte["nutzungsart_code"],
                             "los_bezeichnung": f"Los {len(flst) + 1} – " + text.split(" (")[0]})
        daten["flurstuecke"] = flst
        if not flst and QMessageBox.question(
                self, "Ohne Flurstücke",
                "Es ist kein ALKIS-Flurstück ausgewählt. Den Vertrag trotzdem ohne Pachtflächen anlegen?") != QMessageBox.Yes:
            raise ValueError("Abgebrochen – bitte Flurstücke zuordnen.")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.ergebnis_vertrag_id = self.service.lege_vertrag_an(daten, self.pdf_pfad, self._metadaten(werte))
        finally:
            QApplication.restoreOverrideCursor()
        self.ergebnis_neu = True

    def _zuordnen(self, werte: dict):
        vid = self.cb_vertrag.currentData()
        if vid is None:
            raise ValueError("Bitte einen Vertrag auswählen.")
        uebernehmen = {}
        for r in range(self.tbl_abw.rowCount()):
            item = self.tbl_abw.item(r, 0)
            if item.checkState() == Qt.Checked:
                feld = item.data(Qt.UserRole)
                uebernehmen[feld] = werte.get(feld)
        self.service.ordne_zu(vid, self.pdf_pfad, self._metadaten(werte), aktiv=self.chk_aktiv.isChecked())
        if uebernehmen:
            self.service.uebernehme_werte(vid, uebernehmen)
        self.ergebnis_vertrag_id = vid


def _spalten(tabelle: QTableWidget, modi: dict):
    header = tabelle.horizontalHeader()
    for spalte, modus in modi.items():
        header.setSectionResizeMode(spalte, modus)


def _fmt(v) -> str:
    if v is None:
        return "–"
    if isinstance(v, date):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, float) or (hasattr(v, "as_tuple") and not isinstance(v, str)):
        return f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return str(v)

