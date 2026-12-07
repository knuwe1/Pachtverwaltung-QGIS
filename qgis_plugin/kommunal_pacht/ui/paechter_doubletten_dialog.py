# -*- coding: utf-8 -*-
"""
Pächter-Doubletten (Issue #254):
- DoublettenSuchlaufDialog: automatischer Suchlauf (Ähnlichkeit, Gründe), „Vereinigen …“, „Keine Doublette“,
  „Pächter zeigen“;
- VereinigenDialog: Ziel-Pächter festlegen (Pflicht), Angaben je Feld wählen, Vorschau, Quell-Pächter löschen oder
  deaktivieren, Begründung – dann in einer Transaktion vereinigen.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import paechter_doubletten as pd
from pachtkern.aufgaben import anmeldename
from ..core.richtext import esc
from .begruendung import NUR_VERWALTUNG, darf_loeschen
from .hilfe_fenster import hilfe_einbauen


def _kurz(p: dict) -> str:
    teile = [p["name"]]
    if p.get("partei_nr"):
        teile.append(f"({p['partei_nr']})")
    ort = " ".join(x for x in (p.get("plz"), p.get("ort")) if x)
    if ort:
        teile.append(f"– {ort}")
    return " ".join(teile)


class VereinigenDialog(QDialog):
    def __init__(self, ctx, partei_ids: list[int], parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: pd.PaechterDoublettenService = ctx.paechter_doubletten
        self.parteien = self.dienst.parteien(sorted({int(i) for i in partei_ids}))
        if len(self.parteien) < 2:
            raise ValueError("Zum Vereinigen sind mindestens zwei Pächter nötig.")
        self.ergebnis: dict | None = None
        self.setWindowTitle("Pächter vereinigen")
        self.resize(900, 720)
        lay = QVBoxLayout(self)
        info = QLabel("Die Pächter werden zu <b>einem</b> Pächter zusammengeführt: Seine Verträge, Bewirtschafter-"
                      "Zuordnungen und Einträge in Aufgabenlisten übernimmt der <b>Ziel-Pächter</b>. Legen Sie fest, "
                      "welcher das ist, und welche Angaben er danach hat.")
        info.setWordWrap(True)
        lay.addWidget(info)

        grp = QGroupBox("1. Ziel-Pächter (bleibt bestehen)")
        gl = QVBoxLayout(grp)
        self.gruppe_ziel = QButtonGroup(self)
        vorschlag = self.dienst.vorschlag_ziel(self.parteien)
        self.rb_ziel: dict[int, QRadioButton] = {}
        for p in self.parteien:
            rb = QRadioButton(f"{_kurz(p)} – {p['vertraege']} Vertrag/Verträge"
                              + ("" if p.get("aktiv", True) else " (deaktiviert)"))
            self.gruppe_ziel.addButton(rb)
            self.rb_ziel[p["id"]] = rb
            gl.addWidget(rb)
            rb.toggled.connect(lambda an, _p=p["id"]: an and self._ziel_gewechselt())
        hinweis = QLabel("Vorschlag: der Pächter mit den meisten Verträgen bzw. den vollständigsten Angaben.")
        hinweis.setStyleSheet("color:#555;")
        gl.addWidget(hinweis)
        lay.addWidget(grp)

        grp2 = QGroupBox("2. Angaben des Ziel-Pächters nach der Vereinigung")
        g2 = QVBoxLayout(grp2)
        self.tbl = QTableWidget(len(pd.FELDER), 2)
        self.tbl.setHorizontalHeaderLabels(["Angabe", "Wert"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        for r, (k, titel) in enumerate(pd.FELDER):
            it = QTableWidgetItem(titel)
            it.setFlags(Qt.ItemIsEnabled)
            self.tbl.setItem(r, 0, it)
        g2.addWidget(self.tbl)
        g2.addWidget(QLabel("Je Angabe wählbar (oder frei eintragen); die Pächter-Nr. bleibt die des Ziel-Pächters."))
        lay.addWidget(grp2, 1)

        grp3 = QGroupBox("3. Vorschau und Quell-Pächter")
        g3 = QVBoxLayout(grp3)
        self.lbl_vorschau = QLabel()
        self.lbl_vorschau.setWordWrap(True)
        g3.addWidget(self.lbl_vorschau)
        zeile = QHBoxLayout()
        self.rb_loeschen = QRadioButton("Quell-Pächter löschen (Vorgang bleibt, abgeschlossen mit Verweis)")
        self.rb_deaktivieren = QRadioButton("nur deaktivieren")
        self.gruppe_q = QButtonGroup(self)
        for rb in (self.rb_loeschen, self.rb_deaktivieren):
            self.gruppe_q.addButton(rb)
            zeile.addWidget(rb)
        zeile.addStretch(1)
        self.rb_loeschen.setChecked(True)
        if not darf_loeschen(ctx.db):  # Core #9: Quell-Pächter löschen nur die Verwaltung
            self.rb_loeschen.setEnabled(False)
            self.rb_loeschen.setToolTip(NUR_VERWALTUNG)
            self.rb_deaktivieren.setChecked(True)
        g3.addLayout(zeile)
        lay.addWidget(grp3)

        form = QFormLayout()
        self.ed_grund = QPlainTextEdit()
        self.ed_grund.setPlaceholderText("z. B. „doppelt erfasst beim Excel-Import“, „Hofübergabe, identische Betriebsnummer“")
        self.ed_grund.setFixedHeight(54)
        self.ed_grund.textChanged.connect(self._knoepfe)
        form.addRow("4. Begründung:", self.ed_grund)
        lay.addLayout(form)

        knoepfe = QDialogButtonBox(QDialogButtonBox.Cancel)
        knoepfe.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.btn_ok = knoepfe.addButton("Vereinigen", QDialogButtonBox.AcceptRole)
        self.btn_ok.clicked.connect(lambda _c=False: self.ausfuehren())
        knoepfe.rejected.connect(self.reject)
        lay.addWidget(knoepfe)
        hilfe_einbauen(self, "paechter-doubletten")
        self.pflicht = self.dienst._grund_pflicht()
        self.rb_ziel[vorschlag].setChecked(True)

    def ziel_id(self) -> int | None:
        return next((pid for pid, rb in self.rb_ziel.items() if rb.isChecked()), None)

    def quell_ids(self) -> list[int]:
        return [p["id"] for p in self.parteien if p["id"] != self.ziel_id()]

    def _ziel_gewechselt(self):
        ziel = next(p for p in self.parteien if p["id"] == self.ziel_id())
        quellen = [p for p in self.parteien if p["id"] != ziel["id"]]
        vorschlag = self.dienst.werte_vorschlag(ziel, quellen)
        for r, (k, _t) in enumerate(pd.FELDER):
            cb = QComboBox()
            cb.setEditable(True)
            werte = []
            for p in [ziel] + quellen:
                w = str(p.get(k) or "").strip()
                if w and w not in werte:
                    werte.append(w)
            if vorschlag[k] and vorschlag[k] not in werte:
                werte.insert(0, vorschlag[k])
            cb.addItems(werte + ([""] if k != "nachname_oder_firma" else []))
            cb.setCurrentText(vorschlag[k])
            if len(werte) > 1:
                cb.setStyleSheet("QComboBox { background: #fff6dd; }")  # unterschiedliche Angaben
                cb.setToolTip("Die Pächter haben hier unterschiedliche Angaben")
            self.tbl.setCellWidget(r, 1, cb)
        self.tbl.resizeRowsToContents()
        v = self.dienst.vorschau(ziel["id"], [q["id"] for q in quellen])
        teile = [f"<b>{len(v['vertraege'])} Vertrag/Verträge</b> gehen auf <b>{esc(ziel['name'])}</b> über"
                 + (": " + ", ".join(esc(x["vertragsnummer"]) for x in v["vertraege"][:15])
                    + (" …" if len(v["vertraege"]) > 15 else "") if v["vertraege"] else ""),
                 f"Bewirtschafter von {v['bewirtschafter']} Pachtfläche(n)" if v["bewirtschafter"] else "",
                 f"{v['aufgaben']} Eintrag/Einträge in Aufgabenlisten" if v["aufgaben"] else ""]
        text = " · ".join(x for x in teile if x)
        if v["hinweise"]:
            text += "<br><span style='color:#b03a2e;'>Hinweis: " + esc("; ".join(v["hinweise"])) + "</span>"
        self.lbl_vorschau.setText(text)
        self._knoepfe()

    def werte(self) -> dict[str, str]:
        return {k: self.tbl.cellWidget(r, 1).currentText().strip() for r, (k, _t) in enumerate(pd.FELDER)}

    def _knoepfe(self):
        self.btn_ok.setEnabled(self.ziel_id() is not None and (not self.pflicht or bool(self.ed_grund.toPlainText().strip())))

    def ausfuehren(self, nachfragen: bool = True) -> dict | None:
        ziel = next(p for p in self.parteien if p["id"] == self.ziel_id())
        quellen = [p for p in self.parteien if p["id"] != ziel["id"]]
        loeschen = self.rb_loeschen.isChecked()
        if nachfragen and QMessageBox.question(
                self, "Pächter vereinigen",
                f"{len(quellen)} Pächter in „{ziel['name']}“ vereinigen?\n\n"
                + "\n".join(f"• {_kurz(q)}" for q in quellen)
                + ("\n\nDie Quell-Pächter werden danach gelöscht." if loeschen else "\n\nDie Quell-Pächter werden deaktiviert.")
        ) != QMessageBox.Yes:
            return None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.ergebnis = self.dienst.vereinigen(ziel["id"], [q["id"] for q in quellen], self.werte(),
                                                   pd.LOESCHEN if loeschen else pd.DEAKTIVIEREN,
                                                   self.ed_grund.toPlainText().strip(), anmeldename())
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Pächter vereinigen", str(exc))
            return None
        QApplication.restoreOverrideCursor()
        e = self.ergebnis
        self.ctx.message("Pächter vereinigt", f"{', '.join(e['quellen'])} → {e['ziel']}: {len(e['vertraege'])} Vertrag/"
                         "Verträge übertragen", "success")
        self.ctx.data_changed.emit()
        self.accept()
        return e


class PaechterWahlDialog(QDialog):
    """Einen weiteren Pächter zum Vereinigen wählen (mit Suche)."""

    def __init__(self, ctx, ausser: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mit anderem Pächter vereinigen")
        self.resize(560, 130)
        form = QFormLayout(self)
        self.cb = QComboBox()
        self.cb.setEditable(True)
        self.cb.setInsertPolicy(QComboBox.NoInsert)
        for p in ctx.paechter_doubletten.parteien():
            if p["id"] != ausser:
                self.cb.addItem(f"{_kurz(p)} – {p['vertraege']} Vertrag/Verträge", p["id"])
        vervollst = QCompleter(self.cb.model(), self.cb)
        vervollst.setFilterMode(Qt.MatchContains)
        vervollst.setCaseSensitivity(Qt.CaseInsensitive)
        self.cb.setCompleter(vervollst)
        self.cb.setCurrentIndex(-1)
        form.addRow("Pächter:", self.cb)
        knoepfe = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        knoepfe.button(QDialogButtonBox.Ok).setText("Weiter …")
        knoepfe.accepted.connect(self.accept)
        knoepfe.rejected.connect(self.reject)
        form.addRow(knoepfe)
        hilfe_einbauen(self, "paechter-doubletten")

    def partei_id(self) -> int | None:
        i = self.cb.findText(self.cb.currentText())
        return self.cb.itemData(i) if i >= 0 else None


def vereinigen_starten(ctx, partei_ids: list[int], parent=None) -> dict | None:
    """Vereinigung für die markierten Pächter; bei nur einem zuerst den zweiten wählen."""
    ids = [int(i) for i in partei_ids if i is not None]
    if len(ids) == 1:
        wahl = PaechterWahlDialog(ctx, ids[0], parent)
        if wahl.exec_() != QDialog.Accepted or wahl.partei_id() is None:
            return None
        ids.append(wahl.partei_id())
    if len(ids) < 2:
        QMessageBox.information(parent, "Pächter vereinigen", "Bitte mindestens zwei Pächter markieren.")
        return None
    dlg = VereinigenDialog(ctx, ids, parent)
    return dlg.ergebnis if dlg.exec_() == QDialog.Accepted else None


class DoublettenSuchlaufDialog(QDialog):
    SPALTEN = ["Ähnlichkeit", "Pächter A", "Verträge", "Pächter B", "Verträge", "Gründe"]

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: pd.PaechterDoublettenService = ctx.paechter_doubletten
        self.kandidaten: list[pd.Kandidat] = []
        self.setWindowTitle("Pächter-Doubletten suchen")
        self.resize(1100, 620)
        lay = QVBoxLayout(self)
        info = QLabel("Der Suchlauf vergleicht alle Pächter nach <b>Name</b> (ohne Rechtsform, Anrede und Füllwörter, "
                      "unabhängig von Umlautschreibweise und Reihenfolge) und nach <b>Betriebsnummer, IBAN, E-Mail, "
                      "Telefon und Anschrift</b>. Er schlägt nur vor – vereinigt wird erst nach Ihrer Festlegung.")
        info.setWordWrap(True)
        lay.addWidget(info)
        zeile = QHBoxLayout()
        zeile.addWidget(QLabel("Ähnlichkeit ab"))
        self.sp_schwelle = QDoubleSpinBox()
        self.sp_schwelle.setRange(50, 100)
        self.sp_schwelle.setDecimals(0)
        self.sp_schwelle.setSuffix(" %")
        self.sp_schwelle.setValue(pd.SCHWELLE * 100)
        zeile.addWidget(self.sp_schwelle)
        self.btn_suchen = QPushButton("Suchen")
        self.btn_suchen.setAutoDefault(False)
        self.btn_suchen.clicked.connect(lambda _c=False: self.suchen())
        zeile.addWidget(self.btn_suchen)
        zeile.addStretch(1)
        lay.addLayout(zeile)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        self.tbl.doubleClicked.connect(lambda _i: self.vereinigen())
        lay.addWidget(self.tbl, 1)
        self.lbl = QLabel()
        lay.addWidget(self.lbl)
        unten = QHBoxLayout()
        self.btn_vereinigen = QPushButton("Vereinigen …")
        self.btn_vereinigen.clicked.connect(lambda _c=False: self.vereinigen())
        self.btn_keine = QPushButton("Keine Doublette")
        self.btn_keine.setToolTip("Dieses Paar künftig nicht mehr vorschlagen")
        self.btn_keine.clicked.connect(lambda _c=False: self.keine_doublette())
        self.btn_zeigen = QPushButton("Pächter A zeigen")
        self.btn_zeigen.clicked.connect(lambda _c=False: self.zeigen())
        for b in (self.btn_vereinigen, self.btn_keine, self.btn_zeigen):
            b.setAutoDefault(False)
            unten.addWidget(b)
        unten.addStretch(1)
        knoepfe = QDialogButtonBox(QDialogButtonBox.Close)
        knoepfe.button(QDialogButtonBox.Close).setText("Schließen")
        knoepfe.rejected.connect(self.reject)
        unten.addWidget(knoepfe)
        lay.addLayout(unten)
        hilfe_einbauen(self, "paechter-doubletten")
        self.suchen()

    def suchen(self) -> list[pd.Kandidat]:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.kandidaten = self.dienst.suchen(self.sp_schwelle.value() / 100.0)
        except Exception as exc:  # noqa: BLE001
            self.kandidaten = []
            self.lbl.setText(f"<span style='color:#b03a2e;'>{esc(exc)}</span>")
        finally:
            QApplication.restoreOverrideCursor()
        self.tbl.setRowCount(len(self.kandidaten))
        for r, k in enumerate(self.kandidaten):
            werte = [f"{k.aehnlichkeit:.0%}", _kurz(k.a), str(k.a["vertraege"]), _kurz(k.b), str(k.b["vertraege"]),
                     "; ".join(k.gruende)]
            for c, w in enumerate(werte):
                item = QTableWidgetItem(w)
                item.setToolTip(w)
                if c == 0 and k.sicher:
                    item.setForeground(Qt.darkRed)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.lbl.setText(f"{len(self.kandidaten)} mögliche Doublette(n)." if self.kandidaten
                         else "Keine möglichen Doubletten bei dieser Schwelle.")
        self._knoepfe()
        return self.kandidaten

    def markiert(self) -> pd.Kandidat | None:
        r = self.tbl.currentRow()
        return self.kandidaten[r] if 0 <= r < len(self.kandidaten) and self.tbl.selectedItems() else None

    def _knoepfe(self):
        an = self.markiert() is not None
        for b in (self.btn_vereinigen, self.btn_keine, self.btn_zeigen):
            b.setEnabled(an)

    def vereinigen(self):
        k = self.markiert()
        if k is None:
            return None
        e = vereinigen_starten(self.ctx, [k.a["id"], k.b["id"]], self)
        if e:
            self.suchen()
        return e

    def keine_doublette(self) -> bool:
        k = self.markiert()
        if k is None:
            return False
        try:
            self.dienst.keine_doublette(k.a["id"], k.b["id"], anmeldename())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Pächter-Doubletten", str(exc))
            return False
        self.suchen()
        return True

    def zeigen(self):
        k = self.markiert()
        if k is not None and hasattr(self.ctx, "partei_requested"):
            self.ctx.partei_requested.emit(int(k.a["id"]))
