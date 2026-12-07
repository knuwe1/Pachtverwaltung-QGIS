# -*- coding: utf-8 -*-
"""
Kriterien-Baukasten (Issue #177, Teil 4): Bedingungen für Verträge, Pächter oder Pachtlose zusammenstellen, Treffer
in der Vorschau prüfen und daraus eine Aufgabe anlegen. Die Abfrage wird an der Aufgabe gespeichert und bei einer
Wiederholung neu ermittelt.
"""

from datetime import date

from qgis.PyQt.QtCore import QDate, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pachtkern import aufgaben as au
from pachtkern import aufgaben_abfrage as aa
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen

OBJEKTARTEN = [(au.VERTRAG, "Verträge"), (au.PAECHTER, "Pächter"), (au.PACHTLOS, "Pachtlose")]
VORSCHAU_MAX = 500


class MehrfachAuswahl(QToolButton):
    """Knopf mit abhakbarem Menü; Text fasst die Auswahl zusammen."""

    geaendert = pyqtSignal()

    def __init__(self, werte: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self.setPopupMode(QToolButton.InstantPopup)
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.setMinimumWidth(160)
        self.menue = QMenu(self)
        self.aktionen = []
        for code, text in werte:
            a = self.menue.addAction(text)
            a.setCheckable(True)
            a.setData(code)
            a.toggled.connect(lambda _c=False: self._text())
            self.aktionen.append(a)
        self.setMenu(self.menue)
        self._text()

    def werte(self) -> list[str]:
        return [a.data() for a in self.aktionen if a.isChecked()]

    def setzen(self, codes):
        codes = {str(c) for c in (codes or [])}
        for a in self.aktionen:
            a.setChecked(a.data() in codes)
        self._text()

    def _text(self):
        gewaehlt = [a.text() for a in self.aktionen if a.isChecked()]
        self.setText(", ".join(gewaehlt) if gewaehlt else "(bitte wählen) ▾")
        self.setToolTip("\n".join(gewaehlt))
        self.geaendert.emit()


class BedingungZeile(QWidget):
    """Eine Bedingung: Feld, Vergleich, Wert, entfernen."""

    geaendert = pyqtSignal()
    entfernen = pyqtSignal(object)

    def __init__(self, objekt: str, auswahlwerte, parent=None):
        super().__init__(parent)
        self.objekt = objekt
        self.auswahlwerte = auswahlwerte  # Funktion(quelle) -> [(code, text)]
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.cb_feld = QComboBox()
        for f in aa.FELDER[objekt].felder:
            self.cb_feld.addItem(f.titel, f.code)
            if f.hinweis:
                self.cb_feld.setItemData(self.cb_feld.count() - 1, f.hinweis, Qt.ToolTipRole)
        self.cb_op = QComboBox()
        self.stapel = QStackedWidget()
        self.leer = QLabel("")
        self.sp_zahl = QDoubleSpinBox()
        self.sp_zahl.setRange(0, 1e9)
        self.sp_zahl.setDecimals(2)
        self.sp_monate = QSpinBox()
        self.sp_monate.setRange(1, 600)
        self.sp_monate.setValue(2)
        self.sp_monate.setSuffix(" Monate")
        self.de_datum = QDateEdit()
        self.de_datum.setCalendarPopup(True)
        self.de_datum.setDisplayFormat("dd.MM.yyyy")
        d = date.today()
        self.de_datum.setDate(QDate(d.year, d.month, d.day))
        self.ed_text = QLineEdit()
        self.auswahl: MehrfachAuswahl | None = None
        for w in (self.leer, self.sp_zahl, self.sp_monate, self.de_datum, self.ed_text):
            self.stapel.addWidget(w)
        self.btn_weg = QToolButton()
        self.btn_weg.setText("✕")
        self.btn_weg.setToolTip("Bedingung entfernen")
        self.btn_weg.clicked.connect(lambda _c=False: self.entfernen.emit(self))
        lay.addWidget(self.cb_feld, 2)
        lay.addWidget(self.cb_op, 2)
        lay.addWidget(self.stapel, 3)
        lay.addWidget(self.btn_weg)
        self.cb_feld.currentIndexChanged.connect(lambda _i: self._feld_gewechselt())
        self.cb_op.currentIndexChanged.connect(lambda _i: self._op_gewechselt())
        self.sp_zahl.valueChanged.connect(lambda _v: self.geaendert.emit())
        self.sp_monate.valueChanged.connect(lambda _v: self.geaendert.emit())
        self.de_datum.dateChanged.connect(lambda _d: self.geaendert.emit())
        self.ed_text.textChanged.connect(lambda _t: self.geaendert.emit())
        self._feld_gewechselt()

    @property
    def feld(self) -> aa.Feld:
        return aa.feld(self.objekt, self.cb_feld.currentData())

    def _feld_gewechselt(self):
        f = self.feld
        self.cb_feld.setToolTip(f.hinweis)
        self.cb_op.blockSignals(True)
        self.cb_op.clear()
        for code, text in aa.OPS[f.typ].items():
            self.cb_op.addItem(text, code)
        self.cb_op.blockSignals(False)
        if self.auswahl is not None:
            self.stapel.removeWidget(self.auswahl)
            self.auswahl.deleteLater()
            self.auswahl = None
        if f.typ == aa.AUSWAHL:
            self.auswahl = MehrfachAuswahl(self.auswahlwerte(f.auswahl))
            self.auswahl.geaendert.connect(self.geaendert.emit)
            self.stapel.addWidget(self.auswahl)
        self._op_gewechselt()

    def _op_gewechselt(self):
        f, op = self.feld, self.cb_op.currentData()
        if op in aa.OHNE_WERT:
            w = self.leer
        elif f.typ == aa.AUSWAHL:
            w = self.auswahl
        elif f.typ == aa.ZAHL:
            w = self.sp_zahl
        elif f.typ == aa.TEXT:
            w = self.ed_text
        else:
            w = self.sp_monate if op in ("in_monaten", "vor_monaten") else self.de_datum
        self.stapel.setCurrentWidget(w)
        self.geaendert.emit()

    def wert(self) -> dict:
        f, op = self.feld, self.cb_op.currentData()
        b = {"feld": f.code, "op": op}
        if op in aa.OHNE_WERT:
            return b
        if f.typ == aa.AUSWAHL:
            b["wert"] = self.auswahl.werte()
        elif f.typ == aa.ZAHL:
            b["wert"] = self.sp_zahl.value()
        elif f.typ == aa.TEXT:
            b["wert"] = self.ed_text.text().strip()
        elif op in ("in_monaten", "vor_monaten"):
            b["wert"] = self.sp_monate.value()
        else:
            q = self.de_datum.date()
            b["wert"] = date(q.year(), q.month(), q.day()).isoformat()
        return b

    def setzen(self, b: dict):
        self.cb_feld.setCurrentIndex(max(0, self.cb_feld.findData(b.get("feld"))))
        self.cb_op.setCurrentIndex(max(0, self.cb_op.findData(b.get("op"))))
        wert, f = b.get("wert"), self.feld
        if wert is None:
            return
        if f.typ == aa.AUSWAHL:
            self.auswahl.setzen(wert if isinstance(wert, list) else [wert])
        elif f.typ == aa.ZAHL:
            self.sp_zahl.setValue(float(wert))
        elif f.typ == aa.TEXT:
            self.ed_text.setText(str(wert))
        elif b.get("op") in ("in_monaten", "vor_monaten"):
            self.sp_monate.setValue(int(wert))
        else:
            d = aa._datum(wert)
            self.de_datum.setDate(QDate(d.year, d.month, d.day))


class KriterienDialog(QDialog):
    """Abfrage zusammenstellen; `abfrage()` und `treffer` nach „Übernehmen“."""

    def __init__(self, ctx, abfrage: dict | None = None, parent=None, knopf_text: str = "Aufgabe anlegen …",
                 titel: str = "Aufgabe aus Kriterien", hinweis: str | None = None, leer_nachfragen: bool = True):
        """`titel`, `hinweis`, `leer_nachfragen`: für andere Verwendungen des Baukastens (Statistik, Issue #202)."""
        super().__init__(parent)
        self.ctx = ctx
        self.db = ctx.db
        self.treffer: list[int] = []
        self._auswahl_cache: dict[str, list] = {}
        self.leer_nachfragen = leer_nachfragen
        self.setWindowTitle(titel)
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        hinweis = QLabel(hinweis or "Stellen Sie die Bedingungen zusammen, z. B. Verträge mit Pachtende in den nächsten 2 Monaten, "
                         "Hauptnutzung Grünland und Fläche größer als 3 ha. Relative Angaben gelten ab dem Tag der "
                         "Ermittlung – bei einer wiederkehrenden Aufgabe ab ihrer nächsten Fälligkeit.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        kopf = QHBoxLayout()
        kopf.addWidget(QLabel("Gesucht:"))
        self.cb_objekt = QComboBox()
        for code, text in OBJEKTARTEN:
            self.cb_objekt.addItem(text, code)
        kopf.addWidget(self.cb_objekt)
        kopf.addWidget(QLabel("die"))
        self.cb_verknuepfung = QComboBox()
        self.cb_verknuepfung.addItem("alle Bedingungen erfüllen", aa.UND)
        self.cb_verknuepfung.addItem("mindestens eine Bedingung erfüllen", aa.ODER)
        kopf.addWidget(self.cb_verknuepfung)
        kopf.addStretch(1)
        lay.addLayout(kopf)

        self.zeilen_widget = QWidget()
        self.zeilen_lay = QVBoxLayout(self.zeilen_widget)
        self.zeilen_lay.setContentsMargins(0, 0, 0, 0)
        self.zeilen_lay.addStretch(1)
        rollen = QScrollArea()
        rollen.setWidgetResizable(True)
        rollen.setWidget(self.zeilen_widget)
        rollen.setMinimumHeight(150)
        lay.addWidget(rollen, 2)
        self.btn_plus = QPushButton("+ Bedingung")
        self.btn_plus.setAutoDefault(False)
        self.btn_plus.clicked.connect(lambda _c=False: self.bedingung_hinzufuegen())
        zeile = QHBoxLayout()
        zeile.addWidget(self.btn_plus)
        zeile.addStretch(1)
        lay.addLayout(zeile)

        self.lbl_text = QLabel()
        self.lbl_text.setTextFormat(Qt.PlainText)  # Kriterien enthalten Namen aus der Datenbank
        self.lbl_text.setWordWrap(True)
        self.lbl_text.setStyleSheet("color: #555;")
        lay.addWidget(self.lbl_text)
        self.lbl_treffer = QLabel()
        lay.addWidget(self.lbl_treffer)
        self.lst_treffer = QListWidget()
        lay.addWidget(self.lst_treffer, 3)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText(knopf_text)
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self._uebernehmen)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self.vorschau)
        self.cb_objekt.currentIndexChanged.connect(lambda _i: self._objekt_gewechselt())
        self.cb_verknuepfung.currentIndexChanged.connect(lambda _i: self._geaendert())
        self.zeilen: list[BedingungZeile] = []
        if abfrage:
            self.setzen(abfrage)
        else:
            self._objekt_gewechselt()
        hilfe_einbauen(self, "aufgabe-kriterien")

    # ------------------------------------------------------------------
    @property
    def objekt(self) -> str:
        return self.cb_objekt.currentData()

    def _auswahlwerte(self, quelle: str):
        if quelle not in self._auswahl_cache:
            try:
                self._auswahl_cache[quelle] = aa.auswahlwerte(self.db, quelle)
            except Exception:  # noqa: BLE001 – Katalog nicht erreichbar
                self._auswahl_cache[quelle] = []
        return self._auswahl_cache[quelle]

    def _namen(self, quelle: str, code: str) -> str:
        return dict(self._auswahlwerte(quelle)).get(code, code)

    def bedingung_hinzufuegen(self, b: dict | None = None) -> BedingungZeile:
        z = BedingungZeile(self.objekt, self._auswahlwerte, self.zeilen_widget)
        if b:
            z.setzen(b)
        z.geaendert.connect(self._geaendert)
        z.entfernen.connect(self._entfernen)
        self.zeilen_lay.insertWidget(len(self.zeilen), z)
        self.zeilen.append(z)
        self._geaendert()
        return z

    def _entfernen(self, z: BedingungZeile):
        self.zeilen.remove(z)
        z.setParent(None)
        z.deleteLater()
        self._geaendert()

    def _objekt_gewechselt(self):
        for z in list(self.zeilen):
            self._entfernen(z)
        self.bedingung_hinzufuegen()

    def setzen(self, abfrage: dict):
        self.cb_objekt.blockSignals(True)
        self.cb_objekt.setCurrentIndex(max(0, self.cb_objekt.findData(abfrage.get("objekt", au.VERTRAG))))
        self.cb_objekt.blockSignals(False)
        self.cb_verknuepfung.setCurrentIndex(max(0, self.cb_verknuepfung.findData(abfrage.get("verknuepfung", aa.UND))))
        for z in list(self.zeilen):
            self._entfernen(z)
        for b in abfrage.get("bedingungen") or []:
            self.bedingung_hinzufuegen(b)
        self.vorschau()

    def abfrage(self) -> dict:
        return {"objekt": self.objekt, "verknuepfung": self.cb_verknuepfung.currentData(),
                "bedingungen": [z.wert() for z in self.zeilen]}

    def _geaendert(self):
        self._timer.start()

    def vorschau(self) -> list[int] | None:
        """Treffer ermitteln und anzeigen; None bei unvollständiger Bedingung (Hinweis statt Liste)."""
        self._timer.stop()
        abfrage = self.abfrage()
        self.lst_treffer.clear()
        try:
            self.lbl_text.setText(aa.abfrage_text(abfrage, self._namen))
            ids = aa.ermitteln(self.db, abfrage)
        except ValueError as exc:
            self.treffer = []
            self.lbl_treffer.setText(f"<span style='color:#b03a2e;'>{esc(exc)}</span>")
            self.buttons.button(QDialogButtonBox.Ok).setEnabled(False)
            return None
        self.treffer = ids
        for _i, text in self.ctx.aufgaben.objekt_vorschau(self.objekt, ids[:VORSCHAU_MAX]):
            self.lst_treffer.addItem(text)
        mehr = f" – die ersten {VORSCHAU_MAX} angezeigt" if len(ids) > VORSCHAU_MAX else ""
        self.lbl_treffer.setText(f"<b>{au.objekte_text(self.objekt, len(ids))}</b> erfüllen die Bedingungen heute"
                                 f"{mehr}.")
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(True)
        return ids

    def _uebernehmen(self):
        if self.vorschau() is None:
            return
        if self.leer_nachfragen and not self.treffer and QMessageBox.question(
                self, "Aufgabe aus Kriterien", "Heute erfüllt kein Objekt die Bedingungen. Trotzdem übernehmen? "
                "(Sinnvoll bei einer wiederkehrenden Aufgabe – die Liste wird bei jeder Fälligkeit neu ermittelt.)"
        ) != QMessageBox.Yes:
            return
        self.accept()


def aufgabe_aus_kriterien_anlegen(parent, ctx) -> int | None:
    """Kriterien zusammenstellen und daraus eine Aufgabe mit Liste und gespeicherter Abfrage anlegen."""
    from .aufgabe_dialog import AufgabeDialog

    dienst = getattr(ctx, "aufgaben", None)
    if not dienst or not ctx.connected:
        return None
    kd = KriterienDialog(ctx, parent=parent)
    if kd.exec_() != QDialog.Accepted:
        return None
    abfrage = kd.abfrage()
    text = aa.abfrage_text(abfrage, kd._namen)
    dlg = AufgabeDialog(dienst, parent=parent, objekte=(abfrage["objekt"], kd.treffer),
                        titel_vorschlag=f"Prüfung {text}"[:250], abfrage=abfrage, ctx=ctx)
    if dlg.exec_() != QDialog.Accepted:
        return None
    a = dienst.get(dlg.aufgabe_id)
    ctx.data_changed.emit()
    ctx.message("Aufgabe angelegt", f"„{a['titel']}“ mit {au.objekte_text(abfrage['objekt'], a['objekte_anzahl'])} – "
                "siehe Tab Aufgaben.", "success")
    return dlg.aufgabe_id

