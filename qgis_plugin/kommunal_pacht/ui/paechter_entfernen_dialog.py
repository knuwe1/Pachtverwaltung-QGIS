# -*- coding: utf-8 -*-
"""
Pächter ohne Vertrag löschen oder deaktivieren (Issue #259): zeigt die markierten Pächter mit ihren Bezügen
(Verträge, Bewirtschafter, Aufgabenlisten), sperrt Pächter mit Vertrag, fragt Löschen oder Deaktivieren und die
Begründung ab. Dazu reaktivieren() für deaktivierte Pächter.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pachtkern import paechter_entfernen as pe
from pachtkern.aufgaben import anmeldename
from .begruendung import NUR_VERWALTUNG, begruendung_einholen, darf_loeschen
from .hilfe_fenster import hilfe_einbauen


def _liste(werte: list[str], n: int = 4) -> str:
    return ", ".join(werte[:n]) + (f" … (+{len(werte) - n})" if len(werte) > n else "")


class PaechterEntfernenDialog(QDialog):
    SPALTEN = ["Pächter", "Nr.", "Verträge", "Bewirtschafter von", "Aufgabenlisten"]

    def __init__(self, ctx, partei_ids: list[int], parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst = ctx.paechter_entfernen
        self.ergebnis = None
        self.setWindowTitle("Pächter löschen oder deaktivieren")
        self.resize(820, 440)
        self.bezuege = self.dienst.bezuege(partei_ids)
        self.frei = [i for i, b in self.bezuege.items() if not b["vertraege"]]
        self.gesperrt = [i for i, b in self.bezuege.items() if b["vertraege"]]

        lay = QVBoxLayout(self)
        info = QLabel("Löschen oder deaktivieren lassen sich nur Pächter, die <b>keinem Vertrag</b> zugeordnet sind "
                      "(auch keinem beendeten). Vorgänge und Protokolle behalten den Pächter mit allen Angaben.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.tbl = QTableWidget(len(self.bezuege), len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        self.tbl.verticalHeader().setVisible(False)
        for r, b in enumerate(self.bezuege.values()):
            werte = [b["name"] + ("" if b["aktiv"] else " (inaktiv)"), b["partei_nr"] or "",
                     _liste(b["vertraege"]) or "–", _liste(b["bewirtschafter"]) or "–", _liste(b["aufgaben"]) or "–"]
            for c, w in enumerate(werte):
                item = QTableWidgetItem(w)
                item.setToolTip(w)
                if b["vertraege"]:
                    item.setForeground(Qt.darkRed)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self.tbl, 1)

        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)

        self.rb_loeschen = QRadioButton("Löschen – der Pächter wird entfernt; sein Vorgang bleibt und wird abgeschlossen")
        self.rb_deaktivieren = QRadioButton("Deaktivieren – der Pächter bleibt erhalten, wird aber nicht mehr zur "
                                            "Auswahl angeboten (jederzeit reaktivierbar)")
        self.gruppe = QButtonGroup(self)
        for rb in (self.rb_loeschen, self.rb_deaktivieren):
            self.gruppe.addButton(rb)
            lay.addWidget(rb)
        self.rb_deaktivieren.setChecked(True)
        if not darf_loeschen(ctx.db):  # Core #9: löschen nur die Verwaltung, deaktivieren jeder Arbeitsplatz
            self.rb_loeschen.setEnabled(False)
            self.rb_loeschen.setToolTip(NUR_VERWALTUNG)
        self.lbl_grund = QLabel()
        lay.addWidget(self.lbl_grund)
        self.ed_grund = QPlainTextEdit()
        self.ed_grund.setFixedHeight(56)
        self.ed_grund.textChanged.connect(self._knoepfe)
        lay.addWidget(self.ed_grund)

        knoepfe = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.btn_ok = knoepfe.addButton("Ausführen", QDialogButtonBox.AcceptRole)
        self.btn_ok.clicked.connect(lambda: self.ausfuehren())
        knoepfe.rejected.connect(self.reject)
        lay.addWidget(knoepfe)
        self.gruppe.buttonToggled.connect(lambda *_: self._knoepfe())
        hilfe_einbauen(self, "paechter-loeschen")
        self._hinweis()
        self._knoepfe()

    def _hinweis(self):
        teile = []
        if self.gesperrt:
            teile.append(f"<span style='color:#b03a2e;'>{len(self.gesperrt)} Pächter mit Vertrag bleiben "
                         "unverändert.</span>")
        bew = sum(len(self.bezuege[i]["bewirtschafter"]) for i in self.frei)
        auf = sum(len(self.bezuege[i]["aufgaben"]) for i in self.frei)
        if bew:
            teile.append(f"Beim Löschen wird der Bewirtschafter von {bew} Pachtfläche(n) geleert.")
        if auf:
            teile.append(f"Beim Löschen entfallen {auf} Eintrag/Einträge in Aufgabenlisten; jede Aufgabe erhält "
                         "dazu eine Notiz.")
        teile.append(f"<b>{len(self.frei)} Pächter</b> werden bearbeitet." if self.frei
                     else "<b>Keiner der markierten Pächter lässt sich löschen oder deaktivieren.</b>")
        self.lbl.setText("<br>".join(teile))

    def aktion(self) -> str:
        return pe.LOESCHEN if self.rb_loeschen.isChecked() else pe.DEAKTIVIEREN

    def _knoepfe(self):
        pflicht = self.dienst.grund_pflicht(self.aktion())
        self.lbl_grund.setText("Begründung (Pflicht):" if pflicht else "Begründung (optional):")
        self.btn_ok.setText("Löschen" if self.aktion() == pe.LOESCHEN else "Deaktivieren")
        self.btn_ok.setEnabled(bool(self.frei) and (not pflicht or bool(self.ed_grund.toPlainText().strip())))

    def ausfuehren(self, nachfragen: bool = True):
        if not self.frei:
            return None
        loeschen = self.aktion() == pe.LOESCHEN
        if nachfragen and loeschen and QMessageBox.question(
                self, "Pächter löschen",
                f"{len(self.frei)} Pächter endgültig löschen?\n\n"
                + "\n".join(f"• {self.bezuege[i]['name']}" for i in self.frei[:15])
                + ("\n…" if len(self.frei) > 15 else "")) != QMessageBox.Yes:
            return None
        grund = self.ed_grund.toPlainText().strip()
        try:
            if loeschen:
                self.ergebnis = self.dienst.loeschen(self.frei, grund, anmeldename())
                text = f"{len(self.ergebnis['namen'])} Pächter gelöscht"
            else:
                n = self.dienst.deaktivieren(self.frei, grund, anmeldename())
                self.ergebnis = {"deaktiviert": n}
                text = f"{n} Pächter deaktiviert"
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Pächter löschen oder deaktivieren", str(exc))
            return None
        self.ctx.message("Pächter", text, "success")
        self.ctx.data_changed.emit()
        self.accept()
        return self.ergebnis


def entfernen_starten(ctx, partei_ids: list[int], parent=None):
    if not partei_ids:
        return None
    dlg = PaechterEntfernenDialog(ctx, partei_ids, parent)
    return dlg.ergebnis if dlg.exec_() == QDialog.Accepted else None


def reaktivieren(ctx, partei_ids: list[int], parent=None) -> int:
    """Deaktivierte Pächter wieder aktivieren (Begründung, falls der Aktionskatalog sie vorschreibt)."""
    if not partei_ids:
        return 0
    grund = begruendung_einholen(parent, ctx.db, [pe.AKTION_AKTIV], "Pächter reaktivieren")
    if grund is None:
        return 0
    try:
        n = ctx.paechter_entfernen.reaktivieren(partei_ids, grund, anmeldename())
    except Exception as exc:  # noqa: BLE001
        QMessageBox.warning(parent, "Pächter reaktivieren", str(exc))
        return 0
    ctx.message("Pächter", f"{n} Pächter reaktiviert", "success")
    ctx.data_changed.emit()
    return n
