# -*- coding: utf-8 -*-
"""
Dialog „Eigene Auswertung“ (Issue #202, Teil 4): Titel, Beschreibung, Diagramm und die Definition – entweder aus dem
Baukasten (Kriterien wie bei den Aufgaben, dazu „Gruppieren nach“ und der Wert im Diagramm) oder als SQL-Abfrage
(nur für die Administration). „Vorschau“ rechnet die Auswertung und zeigt die ersten Zeilen.
"""

from qgis.PyQt.QtGui import QFontDatabase
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pachtkern import aufgaben_abfrage as aa
from pachtkern import statistik as st
from pachtkern import statistik_eigene as se
from pachtkern.aufgaben import anmeldename
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen
from .kriterien_dialog import KriterienDialog

VORSCHAU_ZEILEN = 50
SQL_HINWEIS = (
    "Eine einzelne SELECT-Abfrage; sie läuft nur lesend. Die erste Spalte beschriftet das Diagramm, die erste "
    "Zahlenspalte liefert den Wert. Spalten, die auf _ha, _eur, _eur_ha oder _prozent enden, erhalten die Einheit; "
    "Hektar- und Euro-Spalten werden summiert.")


class EigeneAuswertungDialog(QDialog):
    def __init__(self, ctx, daten: dict | None = None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: st.StatistikService = ctx.statistik
        self.id = (daten or {}).get("id")
        self.definition: dict = dict((daten or {}).get("definition") or {})
        self.darf_sql = self.dienst.darf_sql()
        self._namen = aa.namen_aus_db(ctx.db)
        self.setWindowTitle("Eigene Auswertung")
        self.resize(820, 640)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_titel = QLineEdit((daten or {}).get("titel") or "")
        self.ed_titel.setMaxLength(150)
        self.ed_beschreibung = QLineEdit((daten or {}).get("beschreibung") or "")
        self.ed_beschreibung.setPlaceholderText("erscheint unter dem Titel und im Bericht (bleibt sie leer: die Kriterien)")
        self.cb_art = QComboBox()
        self.cb_art.addItem("Baukasten (Kriterien und Gruppierung)", se.BAUKASTEN)
        self.cb_art.addItem("SQL-Abfrage (Administration)", se.SQL)
        self.cb_diagramm = QComboBox()
        for code in (st.BALKEN_QUER, st.BALKEN, st.KREIS, st.LINIE, st.OHNE):
            self.cb_diagramm.addItem(st.DIAGRAMM_TEXT[code], code)
        form.addRow("Titel:", self.ed_titel)
        form.addRow("Beschreibung:", self.ed_beschreibung)
        form.addRow("Art:", self.cb_art)
        form.addRow("Diagramm:", self.cb_diagramm)
        lay.addLayout(form)

        self.seiten = QStackedWidget()
        # Baukasten
        bau = QWidget()
        bl = QFormLayout(bau)
        bl.setContentsMargins(0, 0, 0, 0)
        zeile = QHBoxLayout()
        self.lbl_kriterien = QLabel()
        self.lbl_kriterien.setWordWrap(True)
        zeile.addWidget(self.lbl_kriterien, 1)
        self.btn_kriterien = QPushButton("Kriterien …")
        self.btn_kriterien.setAutoDefault(False)
        self.btn_kriterien.clicked.connect(lambda _c=False: self.kriterien_waehlen())
        zeile.addWidget(self.btn_kriterien)
        bl.addRow("Kriterien:", zeile)
        self.cb_gruppe = QComboBox()
        self.cb_gruppe.setToolTip("Mit Gruppe: Anzahl und Summen je Gruppe. Ohne: Liste der Treffer.")
        self.cb_wert = QComboBox()
        self.cb_wert.setToolTip("Welche Spalte das Diagramm zeigt")
        bl.addRow("Gruppieren nach:", self.cb_gruppe)
        bl.addRow("Wert im Diagramm:", self.cb_wert)
        self.seiten.addWidget(bau)
        # SQL
        sql = QWidget()
        sl = QVBoxLayout(sql)
        sl.setContentsMargins(0, 0, 0, 0)
        self.ed_sql = QPlainTextEdit((daten or {}).get("sql_text") or "")
        self.ed_sql.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.ed_sql.setPlaceholderText("SELECT v.status, COUNT(*) AS vertraege\nFROM pacht.vertrag v\nGROUP BY 1 ORDER BY 2 DESC")
        hinweis = QLabel(SQL_HINWEIS)
        hinweis.setWordWrap(True)
        hinweis.setStyleSheet("color: #555;")
        sl.addWidget(self.ed_sql, 1)
        sl.addWidget(hinweis)
        self.seiten.addWidget(sql)
        lay.addWidget(self.seiten, 1)

        zeile = QHBoxLayout()
        self.btn_vorschau = QPushButton("Vorschau")
        self.btn_vorschau.setAutoDefault(False)
        self.btn_vorschau.clicked.connect(lambda _c=False: self.vorschau())
        zeile.addWidget(self.btn_vorschau)
        self.lbl_vorschau = QLabel()
        self.lbl_vorschau.setWordWrap(True)
        zeile.addWidget(self.lbl_vorschau, 1)
        lay.addLayout(zeile)
        self.tbl = QTableWidget()
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        lay.addWidget(self.tbl, 2)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("Speichern")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self.speichern)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        art = (daten or {}).get("art") or se.BAUKASTEN
        self.cb_art.setCurrentIndex(self.cb_art.findData(art))
        diagramm = (daten.get("diagramm") or st.OHNE) if daten else st.BALKEN_QUER
        self.cb_diagramm.setCurrentIndex(max(0, self.cb_diagramm.findData(diagramm)))
        if not self.darf_sql:
            # ohne Administrationsrechte: SQL weder wählbar noch änderbar (eine vorhandene bleibt lesbar)
            self.cb_art.model().item(1).setEnabled(False)
            self.cb_art.setItemData(1, "Nur für die Administration (Eigentümer der Datenbank)", 3)  # Qt.ToolTipRole
            if art == se.SQL:
                self.ed_sql.setReadOnly(True)
                self.buttons.button(QDialogButtonBox.Save).setEnabled(False)
        self.cb_art.currentIndexChanged.connect(lambda _i: self._art_gewechselt())
        self._art_gewechselt()
        self._kriterien_zeigen()
        hilfe_einbauen(self, "statistik-eigene")

    # ------------------------------------------------------------------
    @property
    def art(self) -> str:
        return self.cb_art.currentData()

    def _art_gewechselt(self):
        self.seiten.setCurrentIndex(1 if self.art == se.SQL else 0)
        # der Baukasten braucht nur drei Zeilen – den Platz bekommt dann die Vorschau
        self.seiten.setMaximumHeight(16777215 if self.art == se.SQL else self.seiten.widget(0).sizeHint().height())

    def _kriterien_zeigen(self):
        """Text der Kriterien und die dazu passenden Auswahlen für Gruppe und Wert."""
        objekt = (self.definition.get("abfrage") or {}).get("objekt")
        self.lbl_kriterien.setText(aa.abfrage_text(self.definition.get("abfrage"), self._namen) if objekt in aa.FELDER
                                   else "<span style='color:#b03a2e;'>noch nicht festgelegt</span>")
        gruppe, wert = self.definition.get("gruppe") or "", self.definition.get("wert") or se.ANZAHL
        self.cb_gruppe.clear()
        self.cb_wert.clear()
        self.cb_gruppe.addItem("– keine: Liste der Treffer –", "")
        if objekt in aa.FELDER:
            for f in se.gruppenfelder(objekt):
                self.cb_gruppe.addItem(f.titel, f.code)
            for code, titel in se.wertfelder(objekt):
                self.cb_wert.addItem(titel, code)
        self.cb_gruppe.setCurrentIndex(max(0, self.cb_gruppe.findData(gruppe)))
        self.cb_wert.setCurrentIndex(max(0, self.cb_wert.findData(wert)))

    def kriterien_waehlen(self, abfrage: dict | None = None) -> bool:
        """Kriterien im Baukasten der Aufgaben zusammenstellen (`abfrage` übergibt sie direkt, z. B. im Test)."""
        if abfrage is None:
            dlg = KriterienDialog(
                self.ctx, self.definition.get("abfrage"), self, knopf_text="Übernehmen",
                titel="Kriterien der Auswertung", leer_nachfragen=False,
                hinweis="Stellen Sie zusammen, welche Verträge, Pächter oder Pachtlose die Auswertung umfasst. Ohne "
                        "Bedingung zählen alle. Relative Angaben („in den nächsten … Monaten“) gelten jeweils ab heute.")
            if dlg.exec_() != QDialog.Accepted:
                return False
            abfrage = dlg.abfrage()
        if abfrage.get("objekt") != (self.definition.get("abfrage") or {}).get("objekt"):
            self.definition.pop("gruppe", None)
            self.definition.pop("wert", None)
        else:
            self.definition.update(gruppe=self.cb_gruppe.currentData() or "", wert=self.cb_wert.currentData())
        self.definition["abfrage"] = abfrage
        self._kriterien_zeigen()
        return True

    def daten(self) -> dict:
        d = {"id": self.id, "titel": self.ed_titel.text().strip(), "beschreibung": self.ed_beschreibung.text().strip(),
             "art": self.art, "diagramm": self.cb_diagramm.currentData() or ""}
        if self.art == se.SQL:
            d["sql_text"] = self.ed_sql.toPlainText()
        else:
            d["definition"] = {**self.definition, "gruppe": self.cb_gruppe.currentData() or "",
                               "wert": self.cb_wert.currentData() or se.ANZAHL}
        return d

    def vorschau(self) -> st.Ergebnis | None:
        """Auswertung rechnen und die ersten Zeilen zeigen; None bei einem Fehler (Meldung statt Tabelle)."""
        self.tbl.setRowCount(0)
        self.tbl.setColumnCount(0)
        try:
            d = self.daten()
            e = self.dienst.ausfuehren(self.dienst.eigene_auswertung({**d, "titel": d["titel"] or "Vorschau"}))
        except Exception as exc:  # noqa: BLE001 – Fehler der Definition bzw. der Abfrage anzeigen
            self.lbl_vorschau.setText(f"<span style='color:#b03a2e;'>{esc(str(exc).strip())}</span>")
            return None
        a = e.auswertung
        self.tbl.setColumnCount(len(a.spalten))
        self.tbl.setHorizontalHeaderLabels([s.titel for s in a.spalten])
        self.tbl.setRowCount(min(len(e.zeilen), VORSCHAU_ZEILEN))
        for r, z in enumerate(e.zeilen[:VORSCHAU_ZEILEN]):
            for c, s in enumerate(a.spalten):
                self.tbl.setItem(r, c, QTableWidgetItem(st.wert_text(z.get(s.name), s.typ)))
        self.tbl.resizeColumnsToContents()
        mehr = f" – die ersten {VORSCHAU_ZEILEN} angezeigt" if len(e.zeilen) > VORSCHAU_ZEILEN else ""
        self.lbl_vorschau.setText(f"<b>{len(e.zeilen)} Zeile(n)</b>{mehr}")
        return e

    def speichern(self) -> int | None:
        try:
            self.id = self.dienst.eigene_speichern(self.daten(), anmeldename())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Eigene Auswertung", str(exc).strip())
            return None
        self.accept()
        return self.id
