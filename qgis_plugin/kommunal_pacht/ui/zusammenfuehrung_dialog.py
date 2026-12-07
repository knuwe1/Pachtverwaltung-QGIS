# -*- coding: utf-8 -*-
"""
Dialog „Verträge zusammenführen“ (Issue #27).

Zeigt die aktuellen Verträge des Pächters; der Nutzer bestimmt den Zielvertrag, kreuzt die
einzubeziehenden Verträge an und wählt die Pauschalpacht. Fehler verhindern das
Zusammenführen, Warnungen werden angezeigt. Die Quellverträge werden nach Rückfrage gelöscht.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pachtkern.dokumente import pachtzins_berechnet
from pachtkern.zusammenfuehrung import ZusammenfuehrungService
from ..core.richtext import esc
from .begruendung import begruendung_einholen
from .framework.table_utils import fmt_date, fmt_num
from .hilfe_fenster import hilfe_einbauen

SPALTEN = ["Einbeziehen", "Ziel", "Vertrag", "Status", "Laufzeit", "Lose", "Fläche (ha)", "Pauschalpacht", "Dokumente"]


class ZusammenfuehrungDialog(QDialog):
    def __init__(self, service: ZusammenfuehrungService, start_vertrag: dict, parent=None):
        super().__init__(parent)
        self.service = service
        self.start = start_vertrag
        self.pachtzins_berechnet = pachtzins_berechnet(service.db)  # Issue #91: sonst „Jahrespacht“
        self.ergebnis: dict | None = None
        self.setWindowTitle("Verträge zusammenführen")
        self.resize(1060, 620)
        self.vertraege = service.kandidaten(start_vertrag["paechter_id"])

        lay = QVBoxLayout(self)
        kopf = QLabel(
            f"<b>Pächter:</b> {esc(start_vertrag.get('paechter_name') or '')}<br>"
            "Zielvertrag wählen und die Verträge ankreuzen, die in ihn übernommen werden sollen. Pachtflächen, "
            "Historie und Dokumente wechseln zum Zielvertrag; die übrigen Verträge werden anschließend "
            "<b>gelöscht</b>. Vertragsdaten (Nummer, Laufzeit, Status, Fristen) bleiben die des Zielvertrags."
        )
        kopf.setWordWrap(True)
        lay.addWidget(kopf)

        self.tbl = QTableWidget(len(self.vertraege), len(SPALTEN))
        self.tbl.setHorizontalHeaderLabels(
            SPALTEN if self.pachtzins_berechnet else [("Jahrespacht" if t == "Pauschalpacht" else t) for t in SPALTEN]
        )
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setFocusPolicy(Qt.NoFocus)
        self.grp_ziel = QButtonGroup(self)
        for r, v in enumerate(self.vertraege):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if v["id"] == start_vertrag["id"] else Qt.Unchecked)
            self.tbl.setItem(r, 0, chk)
            rb = QRadioButton()
            rb.setChecked(v["id"] == start_vertrag["id"])
            self.grp_ziel.addButton(rb, r)
            zelle = QWidget()
            zl = QHBoxLayout(zelle)
            zl.setContentsMargins(0, 0, 0, 0)
            zl.setAlignment(Qt.AlignCenter)
            zl.addWidget(rb)
            self.tbl.setCellWidget(r, 1, zelle)
            laufzeit = f"{fmt_date(v['pachtbeginn'])} – {fmt_date(v['pachtende']) if v['pachtende'] else 'unbefristet'}"
            werte = [v["vertragsnummer"], v["status"], laufzeit, str(v["lose"]), fmt_num(float(v["flaeche_m2"]) / 10000, 4),
                     _eur(v["pachtzins_pauschal_eur"]) if v["pachtzins_pauschal_eur"] else "–", str(v["dokumente"])]
            for c, text in enumerate(werte, start=2):
                item = QTableWidgetItem(text)
                if c in (5, 6, 7, 8):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl.setItem(r, c, item)
        header = self.tbl.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.tbl, 1)
        auswahl = QHBoxLayout()
        for text, wert in (("Alle einbeziehen", True), ("Nur Zielvertrag", False)):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _c=False, w=wert: self._alle(w))
            auswahl.addWidget(btn)
        auswahl.addStretch(1)
        lay.addLayout(auswahl)

        form = QFormLayout()
        self.cb_pauschal = QComboBox()
        form.addRow("Pauschalpacht des Zielvertrags:" if self.pachtzins_berechnet else "Jahrespacht des Zielvertrags:",
                    self.cb_pauschal)
        lay.addLayout(form)
        self.lbl_pruefung = QLabel()
        self.lbl_pruefung.setWordWrap(True)
        self.lbl_pruefung.setTextFormat(Qt.RichText)
        lay.addWidget(self.lbl_pruefung)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Zusammenführen …")
        self.buttons.accepted.connect(self._zusammenfuehren)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self.tbl.itemChanged.connect(lambda _i: self._aktualisieren())
        self.grp_ziel.buttonClicked.connect(self._ziel_gewaehlt)
        self._aktualisieren()
        hilfe_einbauen(self, "vertraege-zusammenfuehren")

    # ------------------------------------------------------------------
    def ziel(self) -> dict | None:
        r = self.grp_ziel.checkedId()
        return self.vertraege[r] if r >= 0 else None

    def quellen(self) -> list[dict]:
        ziel = self.ziel()
        return [v for r, v in enumerate(self.vertraege)
                if self.tbl.item(r, 0).checkState() == Qt.Checked and (not ziel or v["id"] != ziel["id"])]

    def setze_auswahl(self, ziel_id: int, quell_ids: list[int]):
        """Für Tests und Vorbelegung: Ziel und Quellverträge setzen."""
        self.tbl.blockSignals(True)
        for r, v in enumerate(self.vertraege):
            self.grp_ziel.button(r).setChecked(v["id"] == ziel_id)
            self.tbl.item(r, 0).setCheckState(Qt.Checked if v["id"] in quell_ids or v["id"] == ziel_id else Qt.Unchecked)
        self.tbl.blockSignals(False)
        self._aktualisieren()

    def _alle(self, einbeziehen: bool):
        ziel = self.ziel()
        self.setze_auswahl(ziel["id"] if ziel else self.start["id"],
                           [v["id"] for v in self.vertraege] if einbeziehen else [])

    def _ziel_gewaehlt(self, *_):
        r = self.grp_ziel.checkedId()
        if r >= 0 and self.tbl.item(r, 0).checkState() != Qt.Checked:
            self.tbl.item(r, 0).setCheckState(Qt.Checked)  # löst _aktualisieren aus
        else:
            self._aktualisieren()

    def _aktualisieren(self):
        ziel, quellen = self.ziel(), self.quellen()
        beteiligte = ([ziel] if ziel else []) + quellen
        bisher = self.cb_pauschal.currentData()
        self.cb_pauschal.clear()
        for text, wert in self.service.pauschal_optionen(beteiligte, self.pachtzins_berechnet):
            self.cb_pauschal.addItem(text, wert)
        vorgabe = bisher if bisher is not None else (ziel or {}).get("pachtzins_pauschal_eur")
        idx = next((i for i in range(self.cb_pauschal.count()) if self.cb_pauschal.itemData(i) == vorgabe), 0)
        self.cb_pauschal.setCurrentIndex(idx)

        if not ziel:
            self._zeige(["Bitte einen Zielvertrag wählen."], [], "")
            return
        pruefung = self.service.pruefe(ziel["id"], [q["id"] for q in quellen])
        zusammenfassung = ""
        if pruefung.ok:
            lose = sum(int(q["lose"]) for q in quellen)
            docs = sum(int(q["dokumente"]) for q in quellen)
            zusammenfassung = (f"In <b>{esc(ziel['vertragsnummer'])}</b> werden {lose} Pachtlos(e) und {docs} Dokument(e) "
                               f"übernommen; gelöscht werden: <b>{esc(_liste(quellen))}</b>. "
                               "Lagepläne der gelöschten Verträge entfallen.")
        self._zeige(pruefung.fehler, pruefung.warnungen, zusammenfassung)

    def _zeige(self, fehler: list[str], warnungen: list[str], zusammenfassung: str):
        teile = [f"<span style='color:#c0392b'>✘ {esc(f)}</span>" for f in fehler]
        teile += [f"<span style='color:#d35400'>⚠ {esc(w)}</span>" for w in warnungen]
        if zusammenfassung:
            teile.append(zusammenfassung)
        self.lbl_pruefung.setText("<br>".join(teile))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not fehler)

    def _zusammenfuehren(self, bestaetigt: bool = False):
        ziel, quellen = self.ziel(), self.quellen()
        if not ziel or not quellen:
            return
        if not bestaetigt and QMessageBox.question(
            self, "Verträge zusammenführen",
            f"{len(quellen)} Vertrag/Verträge ({_liste(quellen)}) werden in "
            f"{ziel['vertragsnummer']} überführt und anschließend gelöscht.\n\nDies kann nicht rückgängig gemacht "
            "werden. Fortfahren?",
        ) != QMessageBox.Yes:
            return
        # die Quellverträge werden gelöscht: „Vertrag gelöscht“ verlangt laut Katalog ggf. eine Begründung (#463)
        grund = begruendung_einholen(self, self.service.db, ["VERTRAG_ZUSAMMENGEFUEHRT", "VERTRAG_GELOESCHT"],
                                     f"Verträge in {ziel['vertragsnummer']} zusammenführen")
        if grund is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            with self.service.db.sitzung(grund=grund):
                self.ergebnis = self.service.fuehre_zusammen(ziel["id"], [q["id"] for q in quellen],
                                                             self.cb_pauschal.currentData())
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Verträge zusammenführen", f"Das Zusammenführen ist fehlgeschlagen:\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        self.ergebnis["ziel_id"] = ziel["id"]
        self.accept()


def _liste(vertraege: list[dict], max_anzahl: int = 6) -> str:
    nummern = [v["vertragsnummer"] for v in vertraege]
    if len(nummern) <= max_anzahl:
        return ", ".join(nummern)
    return ", ".join(nummern[:max_anzahl]) + f" … und {len(nummern) - max_anzahl} weitere"


def _eur(wert) -> str:
    return f"{float(wert):,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
