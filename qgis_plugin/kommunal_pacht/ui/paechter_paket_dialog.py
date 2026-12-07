# -*- coding: utf-8 -*-
"""
Dialog „Pächter-Pakete erzeugen“: je gewähltem Pächter eine verschlüsselte HTML-Datei mit seinen Verträgen,
Pachtflächen (Karte), Auswertungen und Dokumenten (core/paechter_paket.py). Passwort je Pächter zufällig erzeugt
(Passwortliste für den getrennten Versand, z. B. per Brief) oder ein eigenes für alle.
"""

from datetime import date
from pathlib import Path

from qgis.PyQt.QtCore import QSettings, QStandardPaths, Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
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

from pachtkern import csv_sicher
from pachtkern import paechter_paket as pp
from pachtkern.aufgaben import anmeldename
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen

KEY_ORDNER = "kommunal_pacht/paechter_paket/ordner"
#: Ablage der Passwortliste – getrennt vom Paketordner (#452)
KEY_LISTE = "kommunal_pacht/paechter_paket/passwortliste"


class PaechterPaketDialog(QDialog):
    SPALTEN = ["", "Pächter", "Pächter-Nr.", "Ort", "Verträge"]

    def __init__(self, ctx, vorauswahl: list[int] | None = None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst = pp.PaechterPaketService(ctx.db, ctx.dokumente)
        self.ergebnisse: list[dict] = []
        self.setWindowTitle("Pächter-Pakete erzeugen")
        self.resize(820, 640)
        lay = QVBoxLayout(self)
        info = QLabel(
            "Je Pächter entsteht <b>eine HTML-Datei</b> mit seinen Verträgen, Pachtflächen (Karte), Auswertungen und "
            "Dokumenten (Vertragsscan, Lageplan, Vertragstext; sonstige Dokumente nur, wenn sie für den Pächter "
            "freigegeben sind). Sie öffnet sich in jedem Browser – am PC und auf dem Handy – und ist mit einem "
            "<b>Passwort</b> verschlüsselt. Nachbarflurstücke erscheinen nur mit Nummer, ohne Eigentümer.")
        info.setWordWrap(True)
        lay.addWidget(info)
        zeile = QHBoxLayout()
        self.ed_suche = QLineEdit()
        self.ed_suche.setPlaceholderText("Pächter suchen …")
        self.ed_suche.setClearButtonEnabled(True)
        self.ed_suche.textChanged.connect(self._filtern)
        zeile.addWidget(self.ed_suche, 1)
        for text, an in (("alle", True), ("keine", False)):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, a=an: self.alle(a))
            zeile.addWidget(b)
        lay.addLayout(zeile)
        self.tbl = QTableWidget(0, len(self.SPALTEN))
        self.tbl.setHorizontalHeaderLabels(self.SPALTEN)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.itemChanged.connect(lambda _i: self._knoepfe())
        lay.addWidget(self.tbl, 1)
        self._fuellen(set(vorauswahl or []))

        form = QFormLayout()
        self.rb_zufall = QRadioButton("je Pächter ein eigenes, zufälliges Passwort (Passwortliste für den Versand)")
        self.rb_eigen = QRadioButton("ein Passwort für alle:")
        gruppe = QButtonGroup(self)
        for rb in (self.rb_zufall, self.rb_eigen):
            gruppe.addButton(rb)
        self.rb_zufall.setChecked(True)
        self.ed_passwort = QLineEdit()
        self.ed_passwort.setEchoMode(QLineEdit.Password)
        self.ed_passwort.setPlaceholderText(f"mindestens {pp.PASSWORT_MIN} Zeichen")
        self.ed_passwort.textChanged.connect(lambda _t: self._knoepfe())
        eigen = QHBoxLayout()
        eigen.addWidget(self.rb_eigen)
        eigen.addWidget(self.ed_passwort, 1)
        pw = QVBoxLayout()
        pw.addWidget(self.rb_zufall)
        pw.addLayout(eigen)
        form.addRow("Passwort:", pw)
        for rb in (self.rb_zufall, self.rb_eigen):
            rb.toggled.connect(lambda _a: self._knoepfe())
        ordner = QHBoxLayout()
        standard = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        self.ed_ordner = QLineEdit(QSettings().value(KEY_ORDNER, standard) or standard)
        btn = QPushButton("Wählen …")
        btn.setAutoDefault(False)
        btn.clicked.connect(lambda _c=False: self._ordner_waehlen())
        ordner.addWidget(self.ed_ordner, 1)
        ordner.addWidget(btn)
        form.addRow("Zielordner:", ordner)
        # Passwortliste nie im Paketordner (#452): eigener Ablageort, z. B. ein persönlicher Ordner
        liste = QHBoxLayout()
        self.ed_liste = QLineEdit(QSettings().value(KEY_LISTE, "") or "")
        self.ed_liste.setPlaceholderText("eigener Ordner, nicht im Zielordner der Pakete")
        self.ed_liste.textChanged.connect(lambda _t: self._knoepfe())
        self.ed_ordner.textChanged.connect(lambda _t: self._knoepfe())
        btn_liste = QPushButton("Wählen …")
        btn_liste.setAutoDefault(False)
        btn_liste.clicked.connect(lambda _c=False: self._liste_waehlen())
        liste.addWidget(self.ed_liste, 1)
        liste.addWidget(btn_liste)
        form.addRow("Passwortliste:", liste)
        lay.addLayout(form)
        self.balken = QProgressBar()
        self.balken.setVisible(False)
        lay.addWidget(self.balken)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)

        knoepfe = QDialogButtonBox()
        self.btn_erzeugen = knoepfe.addButton("Erzeugen", QDialogButtonBox.AcceptRole)
        self.btn_erzeugen.clicked.connect(lambda _c=False: self.erzeugen())
        schliessen = knoepfe.addButton("Schließen", QDialogButtonBox.RejectRole)
        schliessen.clicked.connect(self.reject)
        lay.addWidget(knoepfe)
        hilfe_einbauen(self, "paechter-paket")
        self._knoepfe()

    # ------------------------------------------------------------------
    def _fuellen(self, vorauswahl: set[int]):
        try:
            liste = self.dienst.paechter_liste()
        except Exception as exc:  # noqa: BLE001
            liste = []
            QMessageBox.warning(self, "Pächter-Pakete", str(exc))
        self.tbl.blockSignals(True)
        self.tbl.setRowCount(len(liste))
        for r, p in enumerate(liste):
            haken = QTableWidgetItem()
            haken.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            haken.setCheckState(Qt.Checked if p["id"] in vorauswahl else Qt.Unchecked)
            haken.setData(Qt.UserRole, p["id"])
            self.tbl.setItem(r, 0, haken)
            for c, w in enumerate((p["name"], p["partei_nr"] or "", p["ort"] or "", str(p["vertraege"])), start=1):
                self.tbl.setItem(r, c, QTableWidgetItem(w))
        self.tbl.blockSignals(False)
        self.tbl.resizeColumnsToContents()
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)

    def _filtern(self, text: str):
        text = text.strip().lower()
        for r in range(self.tbl.rowCount()):
            zeile = " ".join(self.tbl.item(r, c).text().lower() for c in range(1, 4))
            self.tbl.setRowHidden(r, bool(text) and text not in zeile)

    def alle(self, an: bool):
        self.tbl.blockSignals(True)
        for r in range(self.tbl.rowCount()):
            if not self.tbl.isRowHidden(r):
                self.tbl.item(r, 0).setCheckState(Qt.Checked if an else Qt.Unchecked)
        self.tbl.blockSignals(False)
        self._knoepfe()

    def gewaehlt(self) -> list[int]:
        return [self.tbl.item(r, 0).data(Qt.UserRole) for r in range(self.tbl.rowCount())
                if self.tbl.item(r, 0).checkState() == Qt.Checked]

    def _ordner_waehlen(self):
        pfad = QFileDialog.getExistingDirectory(self, "Zielordner", self.ed_ordner.text())
        if pfad:
            self.ed_ordner.setText(pfad)

    def _liste_waehlen(self):
        pfad = QFileDialog.getExistingDirectory(self, "Ablage der Passwortliste", self.ed_liste.text())
        if pfad:
            self.ed_liste.setText(pfad)

    def liste_pruefen(self, ordner: str, liste: str) -> str | None:
        """Hinweis, wenn der Ablageort der Passwortliste fehlt oder mit dem Paketordner zusammenfällt (#452)."""
        if not self.rb_zufall.isChecked():
            return None  # eigenes Passwort: keine Liste
        if not liste.strip():
            return "Ablageort der Passwortliste wählen (nicht im Zielordner der Pakete)."
        a, b = Path(ordner.strip() or ".").expanduser().resolve(), Path(liste.strip()).expanduser().resolve()
        if a == b or a.is_relative_to(b) or b.is_relative_to(a):
            return "Die Passwortliste darf nicht im Zielordner der Pakete liegen (und umgekehrt)."
        return None

    def _knoepfe(self):
        self.ed_passwort.setEnabled(self.rb_eigen.isChecked())
        self.ed_liste.setEnabled(self.rb_zufall.isChecked())
        liste_hinweis = self.liste_pruefen(self.ed_ordner.text(), self.ed_liste.text())
        ok = bool(self.gewaehlt()) and not liste_hinweis and (
            self.rb_zufall.isChecked() or not pp.passwort_pruefen(self.ed_passwort.text()))
        self.btn_erzeugen.setEnabled(ok)
        n = len(self.gewaehlt())
        hinweis = (pp.passwort_pruefen(self.ed_passwort.text()) if self.rb_eigen.isChecked() else None) or liste_hinweis
        self.lbl.setText(f"{n} Pächter gewählt." + (f" <span style='color:#b03a2e;'>{esc(hinweis)}</span>" if hinweis else ""))

    # ------------------------------------------------------------------
    def erzeugen(self, ordner: str | None = None, liste_ordner: str | None = None) -> list[dict]:
        ordner = Path(ordner if isinstance(ordner, str) else self.ed_ordner.text().strip())
        liste_text = liste_ordner if isinstance(liste_ordner, str) else self.ed_liste.text().strip()
        hinweis = self.liste_pruefen(str(ordner), liste_text)
        if hinweis:
            QMessageBox.warning(self, "Pächter-Pakete", hinweis)
            return []
        try:
            ordner.mkdir(parents=True, exist_ok=True)
            if self.rb_zufall.isChecked():
                Path(liste_text).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Pächter-Pakete", f"Der Zielordner ist nicht nutzbar: {exc}")
            return []
        QSettings().setValue(KEY_ORDNER, str(ordner))
        if self.rb_zufall.isChecked():
            QSettings().setValue(KEY_LISTE, liste_text)
        ids = self.gewaehlt()
        self.ergebnisse = []
        fehler = []
        self.balken.setVisible(True)
        self.balken.setRange(0, len(ids))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i, pid in enumerate(ids):
                self.balken.setValue(i)
                QApplication.processEvents()
                passwort = pp.passwort_erzeugen() if self.rb_zufall.isChecked() else self.ed_passwort.text()
                try:
                    e = self.dienst.erzeugen(pid, passwort, ordner, anmeldename())
                    e["passwort"] = passwort
                    self.ergebnisse.append(e)
                except Exception as exc:  # noqa: BLE001 – z. B. Pächter ohne Verträge
                    fehler.append(str(exc))
        finally:
            QApplication.restoreOverrideCursor()
            self.balken.setVisible(False)
        liste = None
        if self.ergebnisse and self.rb_zufall.isChecked():
            liste = self.passwortliste_speichern(Path(liste_text))
        text = f"{len(self.ergebnisse)} Paket(e) in {ordner} gespeichert."
        if liste:
            text += (f"\n\nDie Passwörter stehen in {liste}. Bitte getrennt von den Paketen übermitteln (z. B. per "
                     "Brief) und die Liste danach sicher verwahren bzw. löschen.")
        if fehler:
            text += "\n\nNicht erzeugt:\n" + "\n".join(fehler[:10])
        self.lbl.setText(text.replace("\n", "<br>"))
        self.ctx.message("Pächter-Pakete", f"{len(self.ergebnisse)} Paket(e) gespeichert", "success")
        if self.ergebnisse:
            self.ctx.data_changed.emit()
        return self.ergebnisse

    def passwortliste_speichern(self, ziel_dir: Path) -> Path:
        """Passwortliste (CSV) im eigenen Ablageort, getrennt vom Paketordner (#452); nur für den eigenen Benutzer
        lesbar, soweit das Dateisystem das kennt."""
        ziel = ziel_dir / f"Passwortliste_{date.today():%Y-%m-%d}.csv"
        neu = not ziel.exists()
        if neu:
            ziel.touch(mode=0o600)
        with ziel.open("a", encoding="utf-8-sig", newline="") as f:
            w = csv_sicher.writer(f, delimiter=";")
            if neu:
                w.writerow(["Pächter", "Datei", "Passwort"])
            for e in self.ergebnisse:
                w.writerow([e["paechter"], e["pfad"].name, e["passwort"]])
        return ziel
