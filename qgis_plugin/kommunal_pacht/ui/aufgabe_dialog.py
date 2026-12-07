# -*- coding: utf-8 -*-
"""
Aufgaben (Issue #177, früher Erinnerungen #84): Dialog zum Anlegen/Bearbeiten sowie die gemeinsamen Schritte
„Erledigt“, „Verwerfen“ und „Wiedervorlage“ für den Detail-Tab am Vertrag und den Tab Aufgaben.
"""

from datetime import date, timedelta
import json

from qgis.PyQt.QtCore import QDate, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pachtkern import aufgaben as au
from ..core.richtext import esc
from .framework.table_utils import fmt_date
from .hilfe_fenster import hilfe_einbauen


def _qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def _pydate(q: QDate) -> date:
    return date(q.year(), q.month(), q.day())


def _auswahl_combo(werte: list[str], aktuell: str | None, editierbar: bool = True, leer: bool = True) -> QComboBox:
    cb = QComboBox()
    cb.setEditable(editierbar)
    if editierbar:
        cb.setInsertPolicy(QComboBox.NoInsert)
    eintraege = ([""] if leer else []) + [w for w in werte if w]
    if aktuell and aktuell not in eintraege:
        eintraege.append(aktuell)
    cb.addItems(eintraege)
    cb.setCurrentText(aktuell or "")
    return cb


class AufgabeDialog(QDialog):
    """
    Neue Aufgabe (`aufgabe` None) bzw. vorhandene bearbeiten. Mit `vertrag` hängt die Aufgabe am Vertrag
    (Fälligkeit auch relativ zu Pachtende/Kündigungsfrist); ohne ist sie frei.
    """

    def __init__(self, dienst: au.AufgabenService, aufgabe: dict | None = None, vertrag: dict | None = None,
                 parent=None, objekte: tuple[str, list[int]] | None = None, titel_vorschlag: str = "",
                 vertrag_oeffnen=None, abfrage: dict | None = None, ctx=None, zusatz_bezug: str = ""):
        super().__init__(parent)
        self.dienst = dienst
        self.ctx = ctx
        self.aufgabe = aufgabe or {}
        self.aufgabe_id = self.aufgabe.get("id")
        if vertrag_oeffnen is None and ctx is not None:
            vertrag_oeffnen = lambda vid: ctx.show_vertrag_requested.emit(int(vid), None)  # noqa: E731
        self.vertrag_oeffnen = vertrag_oeffnen
        #: neue Aufgabe aus dem Kriterien-Baukasten: Abfrage, die beim Speichern an der Aufgabe gespeichert wird
        self.abfrage_neu = abfrage if not self.aufgabe_id else None
        #: neue Aufgabe aus einer Auswahl: (Art, [(id, Bezeichnung), …]) – wird beim Speichern zur Liste
        self.vorschau: tuple[str, list[tuple[int, str]]] | None = None
        if objekte and not self.aufgabe_id:
            self.vorschau = (objekte[0], dienst.objekt_vorschau(objekte[0], objekte[1]))
        if vertrag is None and self.aufgabe.get("vertrag_id"):
            vertrag = dienst.vertrag_info(self.aufgabe["vertrag_id"])
        self.vertrag = vertrag
        regeln = dienst.einstellungen()
        a = self.aufgabe
        titel = "Aufgabe bearbeiten" if self.aufgabe_id else "Neue Aufgabe"
        if vertrag:
            titel += f" – Vertrag {vertrag.get('vertragsnummer', '')}"
        self.setWindowTitle(titel)
        self.resize(560, 520)

        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        angaben = QWidget()
        angaben_lay = QVBoxLayout(angaben)
        form = QFormLayout()
        self.cb_titel = _auswahl_combo(regeln["vorschlaege"], a.get("titel"), leer=False)
        self.cb_titel.setCurrentText(a.get("titel") or titel_vorschlag or "")
        self.cb_titel.lineEdit().setPlaceholderText("z. B. Pachtzins prüfen")
        form.addRow("Titel:*", self.cb_titel)

        bezug = f"Vertrag {vertrag.get('vertragsnummer', '')}" if vertrag else "keiner (freie Aufgabe)"
        if vertrag and vertrag.get("paechter_name"):
            bezug += f" – {vertrag['paechter_name']}"
        n = int(a.get("objekte_anzahl") or 0)
        if n:
            bezug += f"; Liste mit {n} Objekt{'en' if n != 1 else ''}"
        elif self.vorschau:
            bezug += f"; Liste: {au.objekte_text(self.vorschau[0], len(self.vorschau[1]))}"
        #: gespeicherte Prüfliste der Dokumentprüfung an dieser Aufgabe
        pruefung = getattr(ctx, "dokument_pruefung", None) if ctx is not None else None
        self.hat_pruefliste = False
        if pruefung is not None and self.aufgabe_id:
            try:
                self.hat_pruefliste = pruefung.hat_pruefliste(self.aufgabe_id)
            except Exception:  # noqa: BLE001 – ohne Tabelle (Datenbank-Update steht aus) gibt es keine Prüfliste
                self.hat_pruefliste = False
        if self.hat_pruefliste:
            zusatz_bezug = zusatz_bezug or "gespeicherte Prüfliste der Dokumentprüfung"
        if zusatz_bezug:
            bezug += f"; {zusatz_bezug}"
        self.lbl_bezug = QLabel(bezug)
        self.lbl_bezug.setWordWrap(True)
        form.addRow("Bezug:", self.lbl_bezug)

        self.cb_kategorie = _auswahl_combo(regeln["kategorien"], a.get("kategorie"))
        form.addRow("Kategorie:", self.cb_kategorie)

        zeile_p = QHBoxLayout()
        self.cb_prioritaet = QComboBox()
        for code, text in au.PRIORITAET_TEXT.items():
            self.cb_prioritaet.addItem(text, code)
        self.cb_prioritaet.setCurrentIndex(max(0, self.cb_prioritaet.findData(a.get("prioritaet") or au.NORMAL)))
        self.cb_status = QComboBox()
        for code in au.LAUFEND:
            self.cb_status.addItem(au.STATUS_TEXT[code], code)
        self.cb_status.setCurrentIndex(max(0, self.cb_status.findData(a.get("status") or au.OFFEN)))
        self.cb_status.setToolTip("Erledigen bzw. Verwerfen über die Knöpfe in der Liste")
        zeile_p.addWidget(self.cb_prioritaet)
        zeile_p.addWidget(QLabel("Status:"))
        zeile_p.addWidget(self.cb_status, 1)
        form.addRow("Priorität:", zeile_p)

        namen = [b["name"] for b in dienst.bearbeiter()]
        zustaendig = a.get("zustaendig") if self.aufgabe_id else (a.get("zustaendig") or dienst.ich() or "")
        self.cb_zustaendig = _auswahl_combo(namen, zustaendig)
        self.cb_zustaendig.setToolTip("Bearbeiter aus den Stammdaten (Seite „Ersteller“); freie Eingabe möglich")
        form.addRow("Zuständig:", self.cb_zustaendig)

        self.cb_bezug = QComboBox()
        codes = (au.FEST, au.PACHTENDE, au.KUENDIGUNG, au.OHNE) if vertrag else (au.FEST, au.OHNE)
        for code in codes:
            self.cb_bezug.addItem(au.BEZUG_TEXT[code], code)
        self.cb_bezug.setCurrentIndex(max(0, self.cb_bezug.findData(a.get("bezug") or au.FEST)))
        form.addRow("Fällig:", self.cb_bezug)

        self.de_faellig = QDateEdit()
        self.de_faellig.setCalendarPopup(True)
        self.de_faellig.setDisplayFormat("dd.MM.yyyy")
        self.de_faellig.setDate(_qdate(a.get("faellig_am") or date.today() + timedelta(days=30)))
        form.addRow("Fällig am:", self.de_faellig)

        zeile = QHBoxLayout()
        self.sp_versatz = QSpinBox()
        self.sp_versatz.setRange(0, 240)
        self.sp_versatz.setSuffix(" Monate vorher")
        self.sp_versatz.setValue(int(a.get("versatz_monate") or 0))
        self.lbl_berechnet = QLabel()
        zeile.addWidget(self.sp_versatz)
        zeile.addWidget(self.lbl_berechnet, 1)
        self.lbl_abstand = QLabel("Abstand:")
        form.addRow(self.lbl_abstand, zeile)
        for w in (self.lbl_abstand, self.sp_versatz, self.lbl_berechnet):
            w.setVisible(bool(vertrag))  # nur relativ zum Vertrag

        self.sp_vorlauf = QSpinBox()
        self.sp_vorlauf.setRange(0, 365)
        self.sp_vorlauf.setSuffix(" Tage")
        self.sp_vorlauf.setValue(int(a["vorlauf_tage"]) if a.get("vorlauf_tage") is not None else regeln["vorlauf_tage"])
        self.sp_vorlauf.setToolTip("So viele Tage vor der Fälligkeit erscheint die Aufgabe im Tab Aufgaben")
        form.addRow("Vorlauf:", self.sp_vorlauf)

        zeile2 = QHBoxLayout()
        self.cb_wiederholung = QComboBox()
        for code, text in au.WIEDERHOLUNG_TEXT.items():
            self.cb_wiederholung.addItem(text, code)
        self.cb_wiederholung.setCurrentIndex(max(0, self.cb_wiederholung.findData(a.get("wiederholung") or au.EINMALIG)))
        self.sp_jahre = QSpinBox()
        self.sp_jahre.setRange(1, 50)
        self.sp_jahre.setPrefix("alle ")
        self.sp_jahre.setSuffix(" Jahre")
        self.sp_jahre.setValue(int(a.get("wiederholung_jahre") or 2))
        zeile2.addWidget(self.cb_wiederholung, 1)
        zeile2.addWidget(self.sp_jahre)
        form.addRow("Wiederholung:", zeile2)

        self.ed_beschreibung = QPlainTextEdit(a.get("beschreibung") or "")
        self.ed_beschreibung.setPlaceholderText("Was ist zu tun? (optional)")
        self.ed_beschreibung.setMinimumHeight(70)
        form.addRow("Beschreibung:", self.ed_beschreibung)
        angaben_lay.addLayout(form)
        self.btn_pruefliste = None
        if self.hat_pruefliste:
            zeile_pl = QHBoxLayout()
            self.btn_pruefliste = QPushButton("Prüfliste öffnen …")
            self.btn_pruefliste.setToolTip("Die gespeicherte Prüfliste der Dokumentprüfung öffnen und daran "
                                           "weiterarbeiten")
            self.btn_pruefliste.setAutoDefault(False)
            self.btn_pruefliste.clicked.connect(lambda _c=False: self.pruefliste_oeffnen())
            zeile_pl.addWidget(self.btn_pruefliste)
            zeile_pl.addStretch(1)
            angaben_lay.addLayout(zeile_pl)

        self.lbl_hinweis = QLabel()
        self.lbl_hinweis.setWordWrap(True)
        angaben_lay.addWidget(self.lbl_hinweis)
        angaben_lay.addStretch(1)
        self.abgeschlossen = bool(a.get("erledigt_am"))
        self.tabs.addTab(angaben, "Angaben")
        self.liste = None
        abfrage_vorhanden = self.abfrage_neu or a.get("abfrage")
        if self.vorschau or int(a.get("objekte_anzahl") or 0) or abfrage_vorhanden:
            self.liste = ChecklisteSeite(dienst, self.aufgabe_id, self.vorschau, self.abgeschlossen,
                                         vertrag_oeffnen, abfrage=abfrage_vorhanden, ctx=ctx,
                                         wiederkehrend=a.get("wiederholung") not in (None, au.EINMALIG))
            self.liste.geaendert.connect(self._liste_titel)
            self.tabs.addTab(self.liste, "Liste")
            self._liste_titel()
        self.tabs.addTab(self._notizen_seite(), "Notizen")
        self._notizen_laden()

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Save).setText("Speichern")
        btns.button(QDialogButtonBox.Cancel).setText("Schließen" if self.abgeschlossen else "Abbrechen")
        btns.button(QDialogButtonBox.Save).setVisible(not self.abgeschlossen)
        btns.accepted.connect(self._speichern)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        if self.abgeschlossen:
            angaben.setEnabled(False)
            if self.btn_pruefliste is not None:  # auch abgeschlossen: ansehen
                self.btn_pruefliste.setParent(None)
                lay.insertWidget(1, self.btn_pruefliste)
            self.setWindowTitle(f"Aufgabe ({au.STATUS_TEXT.get(a.get('status'), '')}) – {a.get('titel', '')}")

        for w in (self.cb_bezug, self.cb_wiederholung):
            w.currentIndexChanged.connect(self._aktualisieren)
        self.sp_versatz.valueChanged.connect(self._aktualisieren)
        self._aktualisieren()
        hilfe_einbauen(self, "aufgabe")

    # ------------------------------------------------------------------
    # Notizen und Verlauf
    # ------------------------------------------------------------------
    def _notizen_seite(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.lst_notizen = QListWidget()
        self.lst_notizen.setWordWrap(True)
        self.lst_notizen.setAlternatingRowColors(True)
        lay.addWidget(self.lst_notizen, 1)
        self.ed_notiz = QPlainTextEdit()
        self.ed_notiz.setPlaceholderText("Neue Notiz, z. B. „Pächter angerufen, Rückruf bis Freitag“")
        self.ed_notiz.setFixedHeight(60)
        lay.addWidget(self.ed_notiz)
        zeile = QHBoxLayout()
        self.btn_notiz = QPushButton("Notiz hinzufügen")
        self.btn_notiz.setToolTip("Wird sofort gespeichert – auch ohne „Speichern“")
        self.btn_notiz.setAutoDefault(False)
        self.btn_notiz.clicked.connect(lambda _c=False: self.notiz_hinzufuegen())
        zeile.addStretch(1)
        zeile.addWidget(self.btn_notiz)
        lay.addLayout(zeile)
        self.lbl_verlauf = QLabel()
        self.lbl_verlauf.setWordWrap(True)
        self.lbl_verlauf.setStyleSheet("color: #666;")
        lay.addWidget(self.lbl_verlauf)
        if not self.aufgabe_id:
            for x in (self.ed_notiz, self.btn_notiz):
                x.setEnabled(False)
            self.ed_notiz.setPlaceholderText("Notizen sind nach dem ersten Speichern möglich.")
        return w

    def _notizen_laden(self):
        self.lst_notizen.clear()
        notizen = self.dienst.notizen(self.aufgabe_id) if self.aufgabe_id else []
        for n in notizen:
            self.lst_notizen.addItem(f"{n['erstellt_am']:%d.%m.%Y %H:%M} – {n.get('erstellt_von') or ''}\n{n['text']}")
        self.tabs.setTabText(self.tabs.count() - 1, f"Notizen ({len(notizen)})" if notizen else "Notizen")
        a = self.aufgabe
        zeilen = []
        if a.get("erstellt_am"):
            zeilen.append(f"Angelegt am {a['erstellt_am']:%d.%m.%Y} von {a.get('erstellt_von') or '–'}")
        if a.get("geaendert_am"):
            zeilen.append(f"zuletzt geändert am {a['geaendert_am']:%d.%m.%Y} von {a.get('geaendert_von') or '–'}")
        if a.get("erledigt_am"):
            zeilen.append(f"{au.STATUS_TEXT.get(a.get('status'), 'abgeschlossen')} am {a['erledigt_am']:%d.%m.%Y} "
                          f"von {a.get('erledigt_von') or '–'}"
                          + (f": {a['erledigt_notiz']}" if a.get("erledigt_notiz") else ""))
        if a.get("vorgaenger_id"):
            zeilen.append("Folgeaufgabe einer wiederkehrenden Aufgabe")
        self.lbl_verlauf.setText("; ".join(zeilen))

    def notiz_hinzufuegen(self, text: str | None = None) -> bool:
        text = text if isinstance(text, str) else self.ed_notiz.toPlainText()
        if not self.aufgabe_id:
            return False
        try:
            self.dienst.notiz_hinzufuegen(self.aufgabe_id, text, bearbeiter=au.anmeldename())
        except ValueError as exc:
            QMessageBox.information(self, "Notiz", str(exc))
            return False
        self.ed_notiz.clear()
        self._notizen_laden()
        return True

    def pruefliste_oeffnen(self):
        """Gespeicherte Prüfliste der Dokumentprüfung öffnen (Dialog mit dem gespeicherten Stand)."""
        from .dokument_pruefung_dialog import DokumentPruefungDialog
        dlg = DokumentPruefungDialog(self.ctx, parent=self, aufgabe_id=self.aufgabe_id)
        dlg.exec_()
        self._notizen_laden()  # Speichern vermerkt sich in den Notizen
        return dlg

    # ------------------------------------------------------------------
    @property
    def bezug(self) -> str:
        return self.cb_bezug.currentData()

    def berechnete_faelligkeit(self) -> date | None:
        """Vorschau für relative Aufgaben (wie die View v_aufgabe)."""
        ende = (self.vertrag or {}).get("pachtende")
        if not ende or self.bezug not in (au.PACHTENDE, au.KUENDIGUNG):
            return None
        monate = self.sp_versatz.value()
        if self.bezug == au.KUENDIGUNG:
            monate += int(self.vertrag.get("kuendigungsfrist_monate") or 0)
        return au.plus_monate(ende, -monate)

    def _aktualisieren(self, *_):
        fest, ohne = self.bezug == au.FEST, self.bezug == au.OHNE
        relativ = not fest and not ohne
        self.de_faellig.setEnabled(fest)
        self.sp_versatz.setEnabled(relativ)
        self.sp_vorlauf.setEnabled(not ohne)
        self.cb_wiederholung.setEnabled(fest)
        if not fest:
            self.cb_wiederholung.setCurrentIndex(self.cb_wiederholung.findData(au.EINMALIG))
        self.sp_jahre.setVisible(self.cb_wiederholung.currentData() == au.JAHRE)
        berechnet = self.berechnete_faelligkeit()
        self.lbl_berechnet.setText(f"→ fällig am {fmt_date(berechnet)}" if berechnet else "")
        if relativ and not (self.vertrag or {}).get("pachtende"):
            self.lbl_hinweis.setText("<span style='color:#b03a2e;'>Der Vertrag ist unbefristet (kein Pachtende) – "
                                     "bitte ein festes Datum wählen.</span>")
        elif relativ:
            self.lbl_hinweis.setText("Das Fälligkeitsdatum folgt Änderungen am Pachtende bzw. an der Kündigungsfrist.")
        elif ohne:
            self.lbl_hinweis.setText("Ohne Termin steht die Aufgabe sofort im Tab Aufgaben.")
        else:
            self.lbl_hinweis.setText("")

    def werte(self) -> dict:
        return {
            "id": self.aufgabe_id,
            "vertrag_id": (self.vertrag or {}).get("id"),
            "titel": self.cb_titel.currentText(),
            "kategorie": self.cb_kategorie.currentText(),
            "prioritaet": self.cb_prioritaet.currentData(),
            "status": self.cb_status.currentData(),
            "zustaendig": self.cb_zustaendig.currentText(),
            "bezug": self.bezug,
            "faellig_am": _pydate(self.de_faellig.date()),
            "versatz_monate": self.sp_versatz.value(),
            "vorlauf_tage": self.sp_vorlauf.value(),
            "wiederholung": self.cb_wiederholung.currentData(),
            "wiederholung_jahre": self.sp_jahre.value(),
            "beschreibung": self.ed_beschreibung.toPlainText(),
        }

    def _liste_titel(self):
        if self.liste is not None:
            self.tabs.setTabText(self.tabs.indexOf(self.liste), self.liste.reiter_text())

    def _speichern(self):
        if self.vorschau is not None and not self.liste.vorschau_ids() and not self.abfrage_neu:
            QMessageBox.warning(self, "Aufgabe", "Die Liste ist leer – bitte mindestens ein Objekt behalten.")
            return
        try:
            self.aufgabe_id = self.dienst.speichern(self.werte(), bearbeiter=au.anmeldename())
            if self.vorschau is not None:
                self.dienst.objekte_hinzufuegen(self.aufgabe_id, self.vorschau[0], self.liste.vorschau_ids())
            if self.abfrage_neu:
                self.dienst.abfrage_setzen(self.aufgabe_id, self.abfrage_neu)
        except ValueError as exc:
            QMessageBox.warning(self, "Aufgabe", str(exc))
            return
        self.accept()


class ChecklisteSeite(QWidget):
    """
    Reiter „Liste“: Bezugsobjekte der Aufgabe. Bei einer vorhandenen Aufgabe abhakbar (sofort gespeichert), mit
    Notiz je Objekt, Entfernen und „Vertrag öffnen“; bei einer neuen Aufgabe die Vorschau der Auswahl.
    """

    geaendert = pyqtSignal()
    SPALTEN = ["Erledigt", "Art", "Objekt", "Notiz", "Erledigt am"]

    def __init__(self, dienst: au.AufgabenService, aufgabe_id: int | None, vorschau=None,
                 schreibgeschuetzt: bool = False, vertrag_oeffnen=None, abfrage: dict | None = None, ctx=None,
                 wiederkehrend: bool = False):
        super().__init__()
        self.dienst = dienst
        self.ctx = ctx
        self.abfrage = abfrage if isinstance(abfrage, dict) or abfrage is None else json.loads(abfrage)
        self.wiederkehrend = wiederkehrend
        self.aufgabe_id = aufgabe_id
        self.vorschau = vorschau  # (Art, [(id, Bezeichnung), …]) bei neuer Aufgabe
        self.schreibgeschuetzt = schreibgeschuetzt
        self.vertrag_oeffnen = vertrag_oeffnen
        self.objekte: list[dict] = []
        lay = QVBoxLayout(self)
        self.lbl_abfrage = QLabel()
        self.lbl_abfrage.setWordWrap(True)
        self.lbl_abfrage.setStyleSheet("background:#eef5fb; border:1px solid #aac8e4; padding:4px;")
        self.lbl_abfrage.setVisible(bool(self.abfrage))
        lay.addWidget(self.lbl_abfrage)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl.itemChanged.connect(self._haken_geaendert)
        self.tbl.doubleClicked.connect(lambda _i: self.oeffnen())
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        lay.addWidget(self.tbl, 1)
        zeile = QHBoxLayout()
        self.btn_notiz = QPushButton("Notiz …")
        self.btn_notiz.setToolTip("Notiz zum markierten Objekt, z. B. Ergebnis der Prüfung")
        self.btn_notiz.clicked.connect(lambda _c=False: self.notiz())
        self.btn_entfernen = QPushButton("Entfernen")
        self.btn_entfernen.setToolTip("Markierte Objekte aus der Liste nehmen")
        self.btn_entfernen.clicked.connect(lambda _c=False: self.entfernen())
        self.btn_oeffnen = QPushButton("Vertrag öffnen")
        self.btn_oeffnen.setToolTip("Vertrag des markierten Objekts im Navigator und in den Vertragsdetails zeigen")
        self.btn_oeffnen.clicked.connect(lambda _c=False: self.oeffnen())
        self.btn_ermitteln = QPushButton("Neu ermitteln")
        self.btn_ermitteln.setToolTip("Objekte, die die Kriterien heute erfüllen, an die Liste hängen – vorhandene "
                                      "bleiben mit Haken und Notiz")
        self.btn_ermitteln.clicked.connect(lambda _c=False: self.neu_ermitteln())
        self.btn_kriterien = QPushButton("Kriterien ändern …")
        self.btn_kriterien.clicked.connect(lambda _c=False: self.kriterien_aendern())
        for b in (self.btn_notiz, self.btn_entfernen, self.btn_oeffnen):
            b.setAutoDefault(False)
            zeile.addWidget(b)
        zeile.addStretch(1)
        for b in (self.btn_ermitteln, self.btn_kriterien):
            b.setAutoDefault(False)
            b.setVisible(bool(self.abfrage) and self.vorschau is None and not schreibgeschuetzt)
            zeile.addWidget(b)
        self.btn_kriterien.setVisible(self.btn_kriterien.isVisible() and ctx is not None)
        lay.addLayout(zeile)
        self.btn_notiz.setVisible(self.vorschau is None)
        self.btn_oeffnen.setVisible(self.vorschau is None and vertrag_oeffnen is not None)
        self.laden()

    # ------------------------------------------------------------------
    def vorschau_ids(self) -> list[int]:
        return [i for i, _t in self.vorschau[1]] if self.vorschau else []

    def reiter_text(self) -> str:
        if self.vorschau is not None:
            return f"Liste ({len(self.vorschau[1])})"
        return f"Liste ({sum(1 for o in self.objekte if o['erledigt'])}/{len(self.objekte)})"

    def _abfrage_text(self):
        from pachtkern import aufgaben_abfrage as aa

        if not self.abfrage:
            return
        namen = aa.namen_aus_db(self.dienst.db)
        text = f"<b>Kriterien:</b> {esc(aa.abfrage_text(self.abfrage, namen))}"
        if self.wiederkehrend:
            text += "<br>Bei jeder Wiederholung wird die Liste zur neuen Fälligkeit neu ermittelt."
        self.lbl_abfrage.setText(text)

    def neu_ermitteln(self) -> int:
        try:
            neu = self.dienst.liste_ermitteln(self.aufgabe_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Liste", str(exc))
            return 0
        self.laden()
        QMessageBox.information(self, "Liste", f"{neu} Objekt(e) neu aufgenommen." if neu
                                else "Keine neuen Objekte – die Liste ist aktuell.")
        return neu

    def kriterien_aendern(self) -> bool:
        from .kriterien_dialog import KriterienDialog

        kd = KriterienDialog(self.ctx, abfrage=self.abfrage, parent=self, knopf_text="Übernehmen")
        if kd.exec_() != QDialog.Accepted:
            return False
        self.abfrage = kd.abfrage()
        self.dienst.abfrage_setzen(self.aufgabe_id, self.abfrage, ermittelt=False)
        self.dienst.liste_ermitteln(self.aufgabe_id)
        self._abfrage_text()
        self.laden()
        return True

    def laden(self):
        self._abfrage_text()
        self.tbl.blockSignals(True)
        if self.vorschau is not None:
            art = au.OBJEKT_TEXT[self.vorschau[0]]
            zeilen = [{"id": i, "art": self.vorschau[0], "bezeichnung": t, "erledigt": False} for i, t in self.vorschau[1]]
            self.lbl.setText(f"Übernommen werden {au.objekte_text(self.vorschau[0], len(zeilen))}; nach dem Speichern "
                             "lassen sie sich einzeln abhaken.")
        else:
            zeilen = self.objekte = self.dienst.objekte(self.aufgabe_id) if self.aufgabe_id else []
            art = None
            self.lbl.setText("Haken setzen, wenn ein Objekt erledigt ist – wird sofort gespeichert. Doppelklick öffnet "
                             "den Vertrag." if not self.schreibgeschuetzt else "Die Aufgabe ist abgeschlossen.")
        self.tbl.setRowCount(len(zeilen))
        for r, o in enumerate(zeilen):
            haken = QTableWidgetItem()
            if self.vorschau is None:
                haken.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable
                               | (Qt.ItemIsUserCheckable if not self.schreibgeschuetzt else Qt.NoItemFlags))
                haken.setCheckState(Qt.Checked if o["erledigt"] else Qt.Unchecked)
            haken.setData(Qt.UserRole, o)
            werte = [art or au.OBJEKT_TEXT.get(o["art"], ""), o["bezeichnung"], o.get("notiz") or "",
                     (f"{o['erledigt_am']:%d.%m.%Y} ({o.get('erledigt_von') or ''})" if o.get("erledigt_am") else "")]
            self.tbl.setItem(r, 0, haken)
            for c, w in enumerate(werte, start=1):
                item = QTableWidgetItem(w)
                item.setToolTip(w)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnToContents(0)
        self.tbl.resizeColumnToContents(1)
        self.tbl.blockSignals(False)
        self._knoepfe()
        self.geaendert.emit()

    def _markiert(self) -> list[dict]:
        zeilen = sorted({i.row() for i in self.tbl.selectionModel().selectedRows()})
        return [self.tbl.item(r, 0).data(Qt.UserRole) for r in zeilen]

    def _knoepfe(self):
        n = len(self._markiert())
        self.btn_notiz.setEnabled(n == 1 and not self.schreibgeschuetzt)
        self.btn_entfernen.setEnabled(n > 0 and not self.schreibgeschuetzt)
        self.btn_oeffnen.setEnabled(n == 1)

    def _haken_geaendert(self, item: QTableWidgetItem):
        if item.column() != 0 or self.vorschau is not None or self.schreibgeschuetzt:
            return
        o = item.data(Qt.UserRole)
        self.dienst.objekt_abhaken(o["id"], item.checkState() == Qt.Checked, bearbeiter=au.anmeldename())
        self.laden()

    def notiz(self, text: str | None = None) -> bool:
        markiert = self._markiert()
        if len(markiert) != 1 or self.vorschau is not None:
            return False
        o = markiert[0]
        if not isinstance(text, str):
            text, ok = QInputDialog.getMultiLineText(self, "Notiz", f"Notiz zu {o['bezeichnung']}:", o.get("notiz") or "")
            if not ok:
                return False
        self.dienst.objekt_notiz(o["id"], text)
        self.laden()
        return True

    def entfernen(self) -> int:
        markiert = self._markiert()
        if not markiert:
            return 0
        if self.vorschau is not None:
            weg = {o["id"] for o in markiert}
            self.vorschau = (self.vorschau[0], [(i, t) for i, t in self.vorschau[1] if i not in weg])
        else:
            if QMessageBox.question(self, "Aus der Liste entfernen",
                                    f"{len(markiert)} Objekt(e) aus der Liste nehmen?") != QMessageBox.Yes:
                return 0
            for o in markiert:
                self.dienst.objekt_entfernen(o["id"])
        self.laden()
        return len(markiert)

    def oeffnen(self):
        markiert = self._markiert()
        if len(markiert) == 1 and self.vertrag_oeffnen and markiert[0].get("oeffnen_vertrag_id"):
            self.vertrag_oeffnen(int(markiert[0]["oeffnen_vertrag_id"]))


def aufgabe_aus_auswahl(parent, dienst: au.AufgabenService, art: str, ids: list[int], titel: str = "",
                        vertrag_oeffnen=None) -> int | None:
    """Neue Aufgabe mit den gewählten Objekten als Liste; id der Aufgabe oder None (abgebrochen/keine Auswahl)."""
    ids = [int(i) for i in ids if i is not None]
    if not ids:
        mehrzahl = {au.VERTRAG: "Verträge", au.PAECHTER: "Pächter", au.PACHTLOS: "Pachtlose"}[art]
        QMessageBox.information(parent, "Aufgabe aus Auswahl", f"Bitte zuerst {mehrzahl} markieren.")
        return None
    dlg = AufgabeDialog(dienst, parent=parent, objekte=(art, ids), titel_vorschlag=titel,
                        vertrag_oeffnen=vertrag_oeffnen)
    return dlg.aufgabe_id if dlg.exec_() == QDialog.Accepted else None


# ---------------------------------------------------------------------------
# Gemeinsame Schritte für Detail-Tab und Aufgaben
# ---------------------------------------------------------------------------
def erledigen(parent, dienst: au.AufgabenService, a: dict) -> bool:
    """Fragt eine optionale Notiz ab und erledigt die Aufgabe; meldet die Folgeaufgabe einer Wiederholung."""
    notiz, ok = QInputDialog.getText(parent, "Aufgabe erledigt", f"„{a['titel']}“ – Notiz (optional):")
    if not ok:
        return False
    try:
        neu = dienst.erledigen(a["id"], notiz, bearbeiter=au.anmeldename())
    except ValueError as exc:
        QMessageBox.warning(parent, "Aufgabe", str(exc))
        return False
    folge = dienst.get(neu) if neu else None
    if folge:
        QMessageBox.information(parent, "Aufgabe",
                                f"Nächste Aufgabe „{folge['titel']}“ am {fmt_date(folge['faellig'])} angelegt.")
    return True


def verwerfen(parent, dienst: au.AufgabenService, a: dict) -> bool:
    """Aufgabe ohne Erledigung abschließen (z. B. hinfällig); eine Wiederholung endet damit."""
    zusatz = " Die Wiederholung endet damit." if a.get("wiederholung") not in (None, au.EINMALIG) else ""
    notiz, ok = QInputDialog.getText(parent, "Aufgabe verwerfen",
                                     f"„{a['titel']}“ verwerfen?{zusatz}\nGrund (optional):")
    if not ok:
        return False
    try:
        dienst.verwerfen(a["id"], notiz, bearbeiter=au.anmeldename())
    except ValueError as exc:
        QMessageBox.warning(parent, "Aufgabe", str(exc))
        return False
    return True


def wiedervorlage_menue(parent, dienst: au.AufgabenService, auswahl, nachher) -> QMenu:
    """Menü „Wiedervorlage“: in 7/14/30 Tagen oder an einem gewählten Datum. `auswahl()` liefert die Aufgabe."""
    menue = QMenu(parent)

    def verschieben(datum: date | None):
        a = auswahl()
        if not a:
            return
        if datum is None:
            vorschlag = max(a.get("faellig") or date.today(), date.today()) + timedelta(days=14)
            d = QDateEdit(_qdate(vorschlag))
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yyyy")
            dlg = QDialog(parent)
            dlg.setWindowTitle("Wiedervorlage")
            lay = QVBoxLayout(dlg)
            lay.addWidget(QLabel(f"„{a['titel']}“ wieder vorlegen am:"))
            lay.addWidget(d)
            btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btns.accepted.connect(dlg.accept)
            btns.rejected.connect(dlg.reject)
            lay.addWidget(btns)
            if dlg.exec_() != QDialog.Accepted:
                return
            datum = _pydate(d.date())
        try:
            dienst.wiedervorlage(a["id"], datum)
        except ValueError as exc:
            QMessageBox.warning(parent, "Wiedervorlage", str(exc))
            return
        nachher()

    for tage in (7, 14, 30):
        menue.addAction(f"in {tage} Tagen", lambda t=tage: verschieben(date.today() + timedelta(days=t)))
    menue.addAction("Datum wählen …", lambda: verschieben(None))
    return menue


def faellig_text(a: dict) -> str:
    """Fälligkeit für Listen: Datum (mit Bezug bei relativen) bzw. „ohne Termin“."""
    if a.get("bezug") == au.OHNE:
        return "ohne Termin"
    text = fmt_date(a.get("faellig"))
    zusatz = au.bezug_text(a)
    return f"{text} ({zusatz})" if zusatz else text


def status_text(a: dict) -> str:
    """Status für Listen; abgeschlossene mit Datum, Bearbeiter und Notiz, laufende ggf. „überfällig“."""
    if a.get("erledigt_am"):
        text = f"{au.STATUS_TEXT.get(a.get('status'), '')} {a['erledigt_am']:%d.%m.%Y} ({a.get('erledigt_von') or ''})"
        return text + (f": {a['erledigt_notiz']}" if a.get("erledigt_notiz") else "")
    text = au.STATUS_TEXT.get(a.get("status"), "offen")
    if a.get("faellig") and a["faellig"] < date.today():
        text += ", überfällig"
    return text


def aufgabe_aus_auswahl_anlegen(parent, ctx, art: str, ids: list[int], titel: str = "") -> int | None:
    """Wie aufgabe_aus_auswahl, mit „Vertrag öffnen“, Aktualisierung und Meldung über den App-Kontext."""
    dienst = getattr(ctx, "aufgaben", None)
    if not dienst or not ctx.connected:
        return None
    neu = aufgabe_aus_auswahl(parent, dienst, art, ids, titel,
                              vertrag_oeffnen=lambda vid: ctx.show_vertrag_requested.emit(int(vid), None))
    if neu:
        a = dienst.get(neu)
        ctx.data_changed.emit()
        ctx.message("Aufgabe angelegt", f"„{a['titel']}“ mit {au.objekte_text(art, a['objekte_anzahl'])} – "
                    "siehe Tab Aufgaben.", "success")
    return neu
