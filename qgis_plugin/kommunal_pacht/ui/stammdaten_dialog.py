# -*- coding: utf-8 -*-
"""
Stammdatenverwaltung der Fachschale (Issue #17).

Jede Stammdaten-Art ist eine eigene Seite (Tab). Weitere Seiten können über
`register_stammdaten_seite(...)` ergänzt werden, ohne den Dialog zu ändern.
"""

from qgis.PyQt.QtCore import QByteArray, QRectF, Qt
from qgis.PyQt.QtGui import QImage, QPainter, QPixmap
from qgis.PyQt.QtSvg import QSvgRenderer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qgis.core import QgsProject, QgsRasterLayer

from pachtkern import pdf_lesen, rechte
from pachtkern.db import ist_rechtefehler
from pachtkern.dokumente import (
    ABLAGE_DATEISYSTEM,
    ABLAGE_DB,
    LEERE_LOSE_BEENDEN,
    LEERE_LOSE_LOESCHEN,
    SONSTIGE_ENDUNGEN_STANDARD,
    StammdatenService,
)
from pachtkern.aufgaben import AufgabenService
from pachtkern.nutzungsarten import NutzungsartService
from pachtkern.vertragsarten import VertragsartService
from ..core.richtext import esc
from ..core import lageplan as lp_inhalt
from ..core.lageplan import (
    LOGO_LUFT_MM,
    LOGO_MAX_BYTES,
    LOGO_ZEILE_MM,
    SCHRIFTFELD_B_MM,
    finde_layer,
    lese_logo,
    lese_zusatzlayer,
    logo_aus_datei,
    logo_ausrichtung,
    speichere_logo,
    speichere_zusatzlayer,
)
from ..core.layer_manager import PachtLayerManager
from .hilfe_fenster import hilfe_einbauen


class StammdatenSeite(QWidget):
    """Basisklasse einer Stammdaten-Seite."""

    titel = ""

    def __init__(self, stammdaten: StammdatenService, parent=None):
        super().__init__(parent)
        self.stammdaten = stammdaten

    def laden(self):
        """Daten aus der Datenbank anzeigen."""

    def speichern(self) -> bool:
        """Beim Bestätigen des Dialogs aufgerufen; False bricht das Schließen ab."""
        return True


#: Hinweis, wenn die Datenbank eine Änderung mangels Rolle ablehnt (Core #9)
OHNE_VERWALTUNG = ("Dafür fehlt die Berechtigung. Ersteller, Dokumentablage, zugelassene Dateitypen und das Logo "
                   "pflegt die Verwaltung (Datenbankrolle pacht_verwaltung); bitte die Administration fragen.")


def rechtefehler_melden(parent, exc: Exception) -> bool:
    """Lehnt die Datenbank eine Änderung mangels Rechten ab, verständlich melden (True); sonst False."""
    if not ist_rechtefehler(exc):
        return False
    text = getattr(getattr(exc, "diag", None), "message_primary", "") or ""
    QMessageBox.warning(parent, "Stammdaten", text if text.startswith("Die Einstellung") else OHNE_VERWALTUNG)
    return True


_SEITEN: list[type[StammdatenSeite]] = []


def register_stammdaten_seite(cls: type[StammdatenSeite], nach: type[StammdatenSeite] | None = None):
    """Seite anhängen bzw. direkt hinter `nach` einreihen."""
    if cls in _SEITEN:
        return
    if nach in _SEITEN:
        _SEITEN.insert(_SEITEN.index(nach) + 1, cls)
    else:
        _SEITEN.append(cls)


class ErstellerDialog(QDialog):
    """Anlegen/Bearbeiten eines Erstellers."""

    def __init__(self, data: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ersteller bearbeiten" if data else "Neuer Ersteller")
        self.data = dict(data or {})
        form = QFormLayout(self)
        self.ed_name = QLineEdit(self.data.get("name") or "")
        self.ed_name.setPlaceholderText("Pflichtfeld, z. B. Max Mustermann")
        self.ed_dienststelle = QLineEdit(self.data.get("dienststelle") or "")
        self.ed_dienststelle.setPlaceholderText("z. B. Liegenschaftsamt")
        self.ed_telefon = QLineEdit(self.data.get("telefon") or "")
        self.ed_email = QLineEdit(self.data.get("email") or "")
        self.ed_anmeldename = QLineEdit(self.data.get("anmeldename") or "")
        self.ed_anmeldename.setPlaceholderText("Windows- bzw. Linux-Anmeldename, z. B. mmustermann")
        self.ed_anmeldename.setToolTip("Damit erkennt die Anwendung „meine Aufgaben“ am angemeldeten Benutzer")
        self.chk_standard = QCheckBox("Beim Erzeugen von Dokumenten vorauswählen")
        self.chk_standard.setChecked(bool(self.data.get("ist_standard")))
        form.addRow("Name:", self.ed_name)
        form.addRow("Dienststelle:", self.ed_dienststelle)
        form.addRow("Telefon:", self.ed_telefon)
        form.addRow("E-Mail:", self.ed_email)
        form.addRow("Anmeldename:", self.ed_anmeldename)
        form.addRow("Standard:", self.chk_standard)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        hilfe_einbauen(self, "stammdaten")

    def _accept(self):
        if not self.ed_name.text().strip():
            QMessageBox.warning(self, "Name fehlt", "Bitte einen Namen eingeben.")
            return
        self.data.update(
            name=self.ed_name.text().strip(),
            dienststelle=self.ed_dienststelle.text().strip(),
            telefon=self.ed_telefon.text().strip(),
            email=self.ed_email.text().strip(),
            anmeldename=self.ed_anmeldename.text().strip(),
            ist_standard=self.chk_standard.isChecked(),
        )
        self.accept()


class ErstellerSeite(StammdatenSeite):
    """Ersteller von Dokumenten (z. B. im Schriftfeld des Lageplans). Änderungen gelten sofort."""

    titel = "Ersteller"
    HEADERS = ["Name", "Dienststelle", "Telefon", "E-Mail", "Anmeldename", "Standard"]

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self._rows: list[dict] = []
        lay = QVBoxLayout(self)
        hint = QLabel("Ersteller erscheinen auf erzeugten Dokumenten und werden beim Erzeugen ausgewählt. Als "
                      "Bearbeiter sind sie für Aufgaben zuständig; der Anmeldename ordnet „meine Aufgaben“ zu.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.tbl = QTableWidget(0, len(self.HEADERS))
        self.tbl.setHorizontalHeaderLabels(self.HEADERS)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.doubleClicked.connect(lambda _i: self._bearbeiten())
        lay.addWidget(self.tbl, 1)
        row = QHBoxLayout()
        self._knoepfe = []
        for text, slot in (("Neu …", self._neu), ("Bearbeiten …", self._bearbeiten), ("Entfernen", self._entfernen)):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _c=False, f=slot: self._mit_rechten(f))
            row.addWidget(btn)
            self._knoepfe.append(btn)
        row.addStretch(1)
        lay.addLayout(row)

    def _mit_rechten(self, aktion):
        try:
            aktion()
        except Exception as exc:  # noqa: BLE001 – nur Rechtefehler werden hier gemeldet
            if not rechtefehler_melden(self, exc):
                raise

    def laden(self):
        try:
            verwalten = rechte.darf_verwalten(self.stammdaten.db)
        except Exception:  # noqa: BLE001 – im Zweifel entscheidet die Datenbank beim Speichern
            verwalten = True
        for btn in self._knoepfe:
            btn.setEnabled(verwalten)
            btn.setToolTip("" if verwalten else OHNE_VERWALTUNG)
        self._rows = self.stammdaten.list_ersteller()
        self.tbl.setRowCount(len(self._rows))
        for r, e in enumerate(self._rows):
            values = [e["name"], e["dienststelle"], e["telefon"], e["email"], e.get("anmeldename"),
                      "✔" if e["ist_standard"] else ""]
            for c, val in enumerate(values):
                self.tbl.setItem(r, c, QTableWidgetItem(val or ""))
        self.tbl.resizeColumnsToContents()

    def _selected(self) -> dict | None:
        r = self.tbl.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def _neu(self):
        dlg = ErstellerDialog(parent=self)
        if dlg.exec_() == QDialog.Accepted:
            self.stammdaten.save_ersteller(dlg.data)
            self.laden()

    def _bearbeiten(self):
        e = self._selected()
        if not e:
            return
        dlg = ErstellerDialog(e, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            self.stammdaten.save_ersteller(dlg.data)
            self.laden()

    def _entfernen(self):
        e = self._selected()
        if not e:
            return
        if QMessageBox.question(
            self, "Ersteller entfernen",
            f"Ersteller „{e['name']}“ entfernen?\nBereits erzeugte Dokumente bleiben unverändert.",
        ) == QMessageBox.Yes:
            self.stammdaten.deactivate_ersteller(e["id"])
            self.laden()


class DokumentablageSeite(StammdatenSeite):
    """Ablageort für neu erzeugte Dokumente."""

    titel = "Dokumentablage"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        self.rb_db = QRadioButton("In der Datenbank (empfohlen – gesichert und an allen Arbeitsplätzen verfügbar)")
        self.rb_fs = QRadioButton("Im Dateisystem / auf einem Netzlaufwerk (Verweis in der Datenbank)")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_db)
        grp.addButton(self.rb_fs)
        lay.addWidget(self.rb_db)
        lay.addWidget(self.rb_fs)
        row = QHBoxLayout()
        self.ed_pfad = QLineEdit()
        self.ed_pfad.setPlaceholderText("Basisverzeichnis, z. B. //server/liegenschaften/pachtvertraege")
        self.btn_pfad = QPushButton("Durchsuchen …")
        self.btn_pfad.clicked.connect(self._waehle_pfad)
        row.addWidget(self.ed_pfad, 1)
        row.addWidget(self.btn_pfad)
        lay.addLayout(row)
        hint = QLabel(
            "Je Vertrag wird ein Unterordner mit der Vertragsnummer angelegt. Die Einstellung gilt für neu "
            "erzeugte Dokumente; vorhandene Dokumente bleiben an ihrem bisherigen Ablageort."
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)
        self.rb_fs.toggled.connect(self._update_enabled)

    def _update_enabled(self, *_):
        self.ed_pfad.setEnabled(self.rb_fs.isChecked())
        self.btn_pfad.setEnabled(self.rb_fs.isChecked())

    def _waehle_pfad(self):
        pfad = QFileDialog.getExistingDirectory(self, "Ablageverzeichnis wählen", self.ed_pfad.text())
        if pfad:
            self.ed_pfad.setText(pfad)

    def laden(self):
        art, pfad = self.stammdaten.dokument_ablage()
        (self.rb_fs if art == ABLAGE_DATEISYSTEM else self.rb_db).setChecked(True)
        self.ed_pfad.setText(pfad)
        self._update_enabled()

    def speichern(self) -> bool:
        art = ABLAGE_DATEISYSTEM if self.rb_fs.isChecked() else ABLAGE_DB
        try:
            self.stammdaten.set_dokument_ablage(art, self.ed_pfad.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Dokumentablage", str(exc))
            return False
        return True


class VorschlagsListe(QWidget):
    """Bearbeitbare Liste von Vorschlägen: hinzufügen, per Doppelklick ändern, entfernen, sortieren."""

    def __init__(self, parent=None):
        super().__init__(parent)
        zeile = QHBoxLayout(self)
        zeile.setContentsMargins(0, 0, 0, 0)
        self.liste = QListWidget()
        self.liste.setToolTip("Doppelklick ändert einen Vorschlag")
        zeile.addWidget(self.liste, 1)
        knoepfe = QVBoxLayout()
        for text, fn in (("Hinzufügen", self._neu), ("Entfernen", self._entfernen),
                         ("Nach oben", lambda: self._verschieben(-1)), ("Nach unten", lambda: self._verschieben(1))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            knoepfe.addWidget(b)
        knoepfe.addStretch(1)
        zeile.addLayout(knoepfe)

    def eintrag(self, text: str) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        return item

    def setzen(self, vorschlaege: list[str]):
        self.liste.clear()
        for v in vorschlaege:
            self.liste.addItem(self.eintrag(v))

    def vorschlaege(self) -> list[str]:
        return [self.liste.item(i).text() for i in range(self.liste.count())]

    def _neu(self):
        item = self.eintrag("Neuer Vorschlag")
        self.liste.addItem(item)
        self.liste.setCurrentItem(item)
        self.liste.editItem(item)

    def _entfernen(self):
        row = self.liste.currentRow()
        if row >= 0:
            self.liste.takeItem(row)

    def _verschieben(self, richtung: int):
        row = self.liste.currentRow()
        ziel = row + richtung
        if row < 0 or not 0 <= ziel < self.liste.count():
            return
        item = self.liste.takeItem(row)
        self.liste.insertItem(ziel, item)
        self.liste.setCurrentRow(ziel)


class SonstigeDokumenteSeite(StammdatenSeite):
    """Zugelassene Dateitypen, Höchstgröße und Vorschläge für Bezeichnungen sonstiger Dokumente (Issue #69)."""

    titel = "Sonstige Dokumente"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        zeile = QHBoxLayout()
        self.ed_endungen = QLineEdit()
        self.ed_endungen.setToolTip("Dateiendungen, durch Komma getrennt, z. B. pdf, jpg, docx")
        btn_standard = QPushButton("Vorbelegung")
        btn_standard.setToolTip("Zugelassene Dateitypen auf die Vorbelegung zurücksetzen")
        btn_standard.clicked.connect(lambda: self.ed_endungen.setText(SONSTIGE_ENDUNGEN_STANDARD))
        zeile.addWidget(self.ed_endungen, 1)
        zeile.addWidget(btn_standard)
        form.addRow("Zugelassene Dateitypen:", zeile)
        self.sp_max = QDoubleSpinBox()
        self.sp_max.setRange(0.1, 2000.0)
        self.sp_max.setDecimals(1)
        self.sp_max.setSuffix(" MB")
        form.addRow("Höchstgröße je Datei:", self.sp_max)
        lay.addLayout(form)

        lay.addWidget(QLabel("Vorschläge für Bezeichnungen (im Dialog „Dokument hinzufügen“ frei ergänzbar):"))
        self.vorschlag_liste = VorschlagsListe(self)
        self.liste = self.vorschlag_liste.liste
        lay.addWidget(self.vorschlag_liste, 1)

    def _eintrag(self, text: str) -> QListWidgetItem:
        return self.vorschlag_liste.eintrag(text)

    def vorschlaege(self) -> list[str]:
        return self.vorschlag_liste.vorschlaege()

    def laden(self):
        regeln = self.stammdaten.sonstige_einstellungen()
        self.ed_endungen.setText(", ".join(regeln["endungen"]))
        self.sp_max.setValue(regeln["max_mb"])
        self.vorschlag_liste.setzen(regeln["vorschlaege"])

    def speichern(self) -> bool:
        try:
            self.stammdaten.set_sonstige_einstellungen(self.ed_endungen.text(), self.sp_max.value(), self.vorschlaege())
        except ValueError as exc:
            QMessageBox.warning(self, "Sonstige Dokumente", str(exc))
            return False
        return True


class AufgabenSeite(StammdatenSeite):
    """Vorschläge für Titel, Kategorien und Standard-Vorlauf der Aufgaben (Issue #177, früher Erinnerungen #84)."""

    titel = "Aufgaben"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self.dienst = AufgabenService(stammdaten.db)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.sp_vorlauf = QSpinBox()
        self.sp_vorlauf.setRange(0, 365)
        self.sp_vorlauf.setSuffix(" Tage")
        self.sp_vorlauf.setToolTip("Vorgabe für neue Aufgaben: so viele Tage vor der Fälligkeit erscheinen sie "
                                   "im Tab Aufgaben")
        form.addRow("Standard-Vorlauf:", self.sp_vorlauf)
        lay.addLayout(form)
        hinweis = QLabel("Zuständige wählen Sie aus den Bearbeitern der Seite „Ersteller“; dort hinterlegt der "
                         "Anmeldename, wessen Aufgaben „meine“ sind.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        lay.addWidget(QLabel("Vorschläge für Titel (im Dialog „Aufgabe“ frei ergänzbar):"))
        self.vorschlag_liste = VorschlagsListe(self)
        lay.addWidget(self.vorschlag_liste, 1)
        lay.addWidget(QLabel("Kategorien (im Dialog „Aufgabe“ frei ergänzbar):"))
        self.kategorie_liste = VorschlagsListe(self)
        lay.addWidget(self.kategorie_liste, 1)

    def laden(self):
        try:
            regeln = self.dienst.einstellungen()
        except Exception:  # noqa: BLE001 – Aufgaben noch nicht eingerichtet (Datenbank-Update)
            self.setEnabled(False)
            return
        self.sp_vorlauf.setValue(regeln["vorlauf_tage"])
        self.vorschlag_liste.setzen(regeln["vorschlaege"])
        self.kategorie_liste.setzen(regeln["kategorien"])

    def speichern(self) -> bool:
        if not self.isEnabled():
            return True
        try:
            self.dienst.set_einstellungen(self.vorschlag_liste.vorschlaege(), self.sp_vorlauf.value(),
                                          self.kategorie_liste.vorschlaege())
        except ValueError as exc:
            QMessageBox.warning(self, "Aufgaben", str(exc))
            return False
        return True


class PachtzinsSeite(StammdatenSeite):
    """Pachtzinsberechnung (Issue #91): Jahrespacht wie am Vertrag erfasst oder aus den Pachtlosen berechnet."""

    titel = "Pachtzins"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        self.rb_vertrag = QRadioButton("Keine Pachtzinsberechnung – es gilt die am Vertrag erfasste Jahrespacht")
        self.rb_pachtlose = QRadioButton(
            "Pachtzins aus den Pachtlosen berechnen (Fläche × Hektarpreis); eine Pauschalpacht am Vertrag hat Vorrang"
        )
        self.gruppe = QButtonGroup(self)
        for rb in (self.rb_vertrag, self.rb_pachtlose):
            self.gruppe.addButton(rb)
            lay.addWidget(rb)
        hint = QLabel(
            "Ohne Berechnung werden Hektarpreise und berechnete Pachtzinsen der Pachtflächen nicht angezeigt; "
            "Listen, Übersicht und Kartenabfrage zeigen die Jahrespacht des Vertrags. "
            "Mit Berechnung ergibt sich die Jahrespacht aus der Summe der Pachtlose, sofern am Vertrag keine "
            "Pauschalpacht eingetragen ist."
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)

    def laden(self):
        (self.rb_pachtlose if self.stammdaten.pachtzins_berechnet() else self.rb_vertrag).setChecked(True)

    def speichern(self) -> bool:
        if self.rb_pachtlose.isChecked() != self.stammdaten.pachtzins_berechnet():
            self.stammdaten.set_pachtzins_berechnet(self.rb_pachtlose.isChecked())
        return True


class VertragsartenSeite(StammdatenSeite):
    """Vertragsarten (Issue #143): anlegen, umbenennen, Reihenfolge, aktiv/inaktiv, löschen. Änderungen gelten sofort."""

    titel = "Vertragsarten"
    HEADERS = ["Bezeichnung", "Kürzel", "Verträge", "Aktiv"]

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self.dienst = VertragsartService(stammdaten.db)
        self._rows: list[dict] = []
        lay = QVBoxLayout(self)
        hint = QLabel("Die Vertragsart wird im Vertrag gewählt. Inaktive Arten sind für neue Verträge nicht mehr "
                      "wählbar; bestehende Verträge behalten sie. Löschen geht nur, solange kein Vertrag die Art "
                      "verwendet. Das Kürzel ist nach dem Anlegen fest.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.tbl = QTableWidget(0, len(self.HEADERS))
        self.tbl.setHorizontalHeaderLabels(self.HEADERS)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.doubleClicked.connect(lambda _i: self.umbenennen())
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        lay.addWidget(self.tbl, 1)
        row = QHBoxLayout()
        self.btn_neu = QPushButton("Neu …")
        self.btn_umbenennen = QPushButton("Umbenennen …")
        self.btn_aktiv = QPushButton("Deaktivieren")
        self.btn_hoch = QPushButton("▲")
        self.btn_hoch.setToolTip("Nach oben (Reihenfolge in der Auswahl)")
        self.btn_runter = QPushButton("▼")
        self.btn_runter.setToolTip("Nach unten")
        self.btn_loeschen = QPushButton("Löschen")
        for btn, slot in ((self.btn_neu, self.neu), (self.btn_umbenennen, self.umbenennen),
                          (self.btn_aktiv, self.aktiv_umschalten), (self.btn_hoch, lambda: self.verschieben(-1)),
                          (self.btn_runter, lambda: self.verschieben(1)), (self.btn_loeschen, self.loeschen)):
            btn.clicked.connect(lambda _c=False, s=slot: s())  # clicked(bool) nicht als Parameter übergeben
            row.addWidget(btn)
        row.addStretch(1)
        lay.addLayout(row)

    def laden(self, markiert: str | None = None):
        try:
            self._rows = self.dienst.liste(mit_anzahl=True)
        except Exception as exc:  # noqa: BLE001 – Datenbank-Update erforderlich
            self.setToolTip(str(exc))
            self.setEnabled(False)
            return
        markiert = markiert or (self.ausgewaehlt() or {}).get("code")
        self.tbl.setRowCount(len(self._rows))
        for r, a in enumerate(self._rows):
            for c, val in enumerate([a["bezeichnung"], a["code"], str(a["anzahl_vertraege"]), "✔" if a["aktiv"] else "–"]):
                item = QTableWidgetItem(val)
                if not a["aktiv"]:
                    item.setForeground(Qt.gray)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        zeile = next((r for r, a in enumerate(self._rows) if a["code"] == markiert), -1)
        if zeile >= 0:
            self.tbl.selectRow(zeile)
        self._knoepfe()

    def ausgewaehlt(self) -> dict | None:
        r = self.tbl.currentRow()
        if not self.tbl.selectionModel() or not self.tbl.selectionModel().selectedRows():
            return None
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def markieren(self, code: str):
        zeile = next((r for r, a in enumerate(self._rows) if a["code"] == code), -1)
        if zeile >= 0:
            self.tbl.selectRow(zeile)

    def _knoepfe(self):
        a = self.ausgewaehlt()
        r = self.tbl.currentRow() if a else -1
        for b in (self.btn_umbenennen, self.btn_aktiv):
            b.setEnabled(bool(a))
        self.btn_aktiv.setText("Aktivieren" if a and not a["aktiv"] else "Deaktivieren")
        self.btn_loeschen.setEnabled(bool(a) and not (a or {}).get("anzahl_vertraege"))
        self.btn_loeschen.setToolTip("Nur Vertragsarten ohne Verträge lassen sich löschen – sonst deaktivieren")
        self.btn_hoch.setEnabled(bool(a) and r > 0)
        self.btn_runter.setEnabled(bool(a) and 0 <= r < len(self._rows) - 1)

    def _fehler(self, exc: Exception):
        QMessageBox.warning(self, "Vertragsarten", str(exc))

    def neu(self, bezeichnung: str | None = None) -> str | None:
        if bezeichnung is None:
            bezeichnung, ok = QInputDialog.getText(self, "Neue Vertragsart", "Bezeichnung (z. B. „Fischereipacht“):")
            if not ok:
                return None
        try:
            code = self.dienst.anlegen(bezeichnung)
        except ValueError as exc:
            self._fehler(exc)
            return None
        self.laden(code)
        return code

    def umbenennen(self, bezeichnung: str | None = None) -> bool:
        a = self.ausgewaehlt()
        if not a:
            return False
        if bezeichnung is None:
            bezeichnung, ok = QInputDialog.getText(self, "Vertragsart umbenennen", f"Bezeichnung für {a['code']}:",
                                                   text=a["bezeichnung"])
            if not ok:
                return False
        try:
            self.dienst.aendern(a["code"], bezeichnung, a["aktiv"])
        except ValueError as exc:
            self._fehler(exc)
            return False
        self.laden(a["code"])
        return True

    def aktiv_umschalten(self) -> bool:
        a = self.ausgewaehlt()
        if not a:
            return False
        try:
            self.dienst.aendern(a["code"], a["bezeichnung"], not a["aktiv"])
        except ValueError as exc:
            self._fehler(exc)
            return False
        self.laden(a["code"])
        return True

    def verschieben(self, schritt: int):
        a = self.ausgewaehlt()
        if not a:
            return
        codes = [x["code"] for x in self._rows]
        i = codes.index(a["code"])
        j = i + schritt
        if 0 <= j < len(codes):
            codes[i], codes[j] = codes[j], codes[i]
            self.dienst.reihenfolge(codes)
            self.laden(a["code"])

    def loeschen(self, nachfragen: bool = True) -> bool:
        a = self.ausgewaehlt()
        if not a:
            return False
        if nachfragen and QMessageBox.question(self, "Vertragsart löschen",
                                               f"Vertragsart „{a['bezeichnung']}“ ({a['code']}) löschen?") != QMessageBox.Yes:
            return False
        try:
            self.dienst.loeschen(a["code"])
        except ValueError as exc:
            self._fehler(exc)
            return False
        self.laden()
        return True


class PachtflaechenSeite(StammdatenSeite):
    """Flurstück aufteilen (Issue #135): leer ausgehende Lose. Überlagernde Nutzungsarten: Seite „Nutzungsarten“."""

    titel = "Pachtflächen"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        grp = QGroupBox("Lose, die beim Aufteilen eines Flurstücks leer ausgehen")
        gl_ = QVBoxLayout(grp)
        self.rb_beenden = QRadioButton("Beenden – das Los bleibt mit Beendet-Datum erhalten (Teilrückgabe, Revisions-Log)")
        self.rb_loeschen = QRadioButton("Löschen – das Los wird entfernt (Korrektur, z. B. nach dem Import; wird protokolliert)")
        self.gruppe = QButtonGroup(self)
        for rb in (self.rb_beenden, self.rb_loeschen):
            self.gruppe.addButton(rb)
            gl_.addWidget(rb)
        lay.addWidget(grp)
        hint = QLabel("Welche Nutzungsarten andere Lose überlagern dürfen (z. B. Jagd), legen Sie auf der Seite "
                      "„Nutzungsarten“ fest.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)

    def laden(self):
        try:
            (self.rb_loeschen if self.stammdaten.leere_lose_aktion() == LEERE_LOSE_LOESCHEN else self.rb_beenden).setChecked(True)
        except Exception as exc:  # noqa: BLE001 – Datenbank-Update erforderlich
            self.setToolTip(str(exc))
            self.setEnabled(False)

    def speichern(self) -> bool:
        if not self.isEnabled():
            return True
        self.stammdaten.set_leere_lose_aktion(LEERE_LOSE_LOESCHEN if self.rb_loeschen.isChecked() else LEERE_LOSE_BEENDEN)
        return True


class NutzungsartDialog(QDialog):
    """Nutzungsart anlegen bzw. ändern (Bezeichnung, Standardpreis, überlagernd, aktiv, Beschreibung)."""

    def __init__(self, n: dict | None = None, parent=None):
        super().__init__(parent)
        self.n = dict(n or {})
        self.setWindowTitle(f"Nutzungsart bearbeiten – {self.n.get('code')}" if n else "Neue Nutzungsart")
        form = QFormLayout(self)
        self.ed_bezeichnung = QLineEdit(self.n.get("bezeichnung") or "")
        self.ed_bezeichnung.setPlaceholderText("z. B. Jagd, Blühstreifen, Ausgleichsfläche")
        form.addRow("Bezeichnung:*", self.ed_bezeichnung)
        self.ed_code = QLineEdit(self.n.get("code") or "")
        self.ed_code.setPlaceholderText("leer: aus der Bezeichnung")
        self.ed_code.setEnabled(not n)
        form.addRow("Kürzel:", self.ed_code)
        form.addRow("Herkunft:", QLabel(NutzungsartService.herkunft(self.n) if n else "eigene"))
        self.sp_preis = QDoubleSpinBox()
        self.sp_preis.setRange(0, 100000)
        self.sp_preis.setDecimals(2)
        self.sp_preis.setSuffix(" €/ha")
        self.sp_preis.setValue(float(self.n.get("standard_preis_ha") or 0))
        self.sp_preis.setToolTip("Vorschlag für den Hektarpreis neuer Lose (nur bei Pachtzinsberechnung)")
        form.addRow("Standardpreis:", self.sp_preis)
        self.chk_ueberlagernd = QCheckBox("darf andere Pachtlose überlagern (z. B. Jagd)")
        self.chk_ueberlagernd.setToolTip("Lose dieser Nutzungsart nehmen an Gliederung, Aufteilung und "
                                         "Doppelverpachtungs-Warnung nicht teil")
        self.chk_ueberlagernd.setChecked(bool(self.n.get("ueberlagernd")))
        form.addRow("", self.chk_ueberlagernd)
        self.chk_aktiv = QCheckBox("aktiv (für neue Pachtlose wählbar)")
        self.chk_aktiv.setChecked(bool(self.n.get("aktiv", True)))
        form.addRow("", self.chk_aktiv)
        self.ed_beschreibung = QLineEdit(self.n.get("beschreibung") or "")
        form.addRow("Beschreibung:", self.ed_beschreibung)
        knoepfe = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        knoepfe.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        knoepfe.accepted.connect(self._ok)
        knoepfe.rejected.connect(self.reject)
        form.addRow(knoepfe)
        hilfe_einbauen(self, "stammdaten")

    def werte(self) -> dict:
        return {"bezeichnung": self.ed_bezeichnung.text().strip(), "code": self.ed_code.text().strip(),
                "standard_preis_ha": self.sp_preis.value(), "ueberlagernd": self.chk_ueberlagernd.isChecked(),
                "aktiv": self.chk_aktiv.isChecked(), "beschreibung": self.ed_beschreibung.text().strip()}

    def _ok(self):
        if not self.ed_bezeichnung.text().strip():
            QMessageBox.warning(self, "Nutzungsart", "Bitte eine Bezeichnung angeben.")
            return
        self.accept()


class NutzungsartenSeite(StammdatenSeite):
    """Nutzungsarten (Issue #165): Standard aus ALKIS, eigene ergänzen. Änderungen gelten sofort."""

    titel = "Nutzungsarten"
    HEADERS = ["Bezeichnung", "Kürzel", "Herkunft", "Standardpreis", "Überlagernd", "Pachtlose", "Aktiv"]

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self.dienst = NutzungsartService(stammdaten.db)
        self._rows: list[dict] = []
        lay = QVBoxLayout(self)
        hint = QLabel("Standard sind die Nutzungsarten aus ALKIS (Landwirtschaft und Vegetationsflächen); eigene lassen "
                      "sich ergänzen. Beim Anlegen einer Pachtfläche wird die Nutzungsart aus ALKIS vorgeschlagen. "
                      "Inaktive Nutzungsarten sind für neue Lose nicht wählbar; bestehende Lose behalten sie.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.chk_inaktive = QCheckBox("inaktive anzeigen")
        self.chk_inaktive.setChecked(True)
        self.chk_inaktive.toggled.connect(lambda _c: self.laden())
        lay.addWidget(self.chk_inaktive)
        self.tbl = QTableWidget(0, len(self.HEADERS))
        self.tbl.setHorizontalHeaderLabels(self.HEADERS)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.doubleClicked.connect(lambda _i: self.bearbeiten())
        self.tbl.itemSelectionChanged.connect(self._knoepfe)
        lay.addWidget(self.tbl, 1)
        row = QHBoxLayout()
        self.btn_neu = QPushButton("Neu …")
        self.btn_bearbeiten = QPushButton("Bearbeiten …")
        self.btn_aktiv = QPushButton("Deaktivieren")
        self.btn_loeschen = QPushButton("Löschen")
        for btn, slot in ((self.btn_neu, self.neu), (self.btn_bearbeiten, self.bearbeiten),
                          (self.btn_aktiv, self.aktiv_umschalten), (self.btn_loeschen, self.loeschen)):
            btn.clicked.connect(lambda _c=False, s=slot: s())  # clicked(bool) nicht als Parameter übergeben
            row.addWidget(btn)
        row.addStretch(1)
        lay.addLayout(row)

    def laden(self, markiert: str | None = None):
        markiert = markiert or (self.ausgewaehlt() or {}).get("code")
        try:
            self._rows = self.dienst.liste(nur_aktive=not self.chk_inaktive.isChecked(), mit_anzahl=True)
        except Exception as exc:  # noqa: BLE001 – Datenbank-Update erforderlich
            self.setToolTip(str(exc))
            self.setEnabled(False)
            return
        self.tbl.setRowCount(len(self._rows))
        for r, n in enumerate(self._rows):
            werte = [n["bezeichnung"], n["code"], NutzungsartService.herkunft(n),
                     f"{float(n['standard_preis_ha'] or 0):.2f} €/ha".replace(".", ","), "✔" if n["ueberlagernd"] else "",
                     str(n["anzahl_lose"]), "✔" if n["aktiv"] else "–"]
            for c, wert in enumerate(werte):
                item = QTableWidgetItem(wert)
                if not n["aktiv"]:
                    item.setForeground(Qt.gray)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        self.markieren(markiert)
        self._knoepfe()

    def ausgewaehlt(self) -> dict | None:
        if not self.tbl.selectionModel() or not self.tbl.selectionModel().selectedRows():
            return None
        r = self.tbl.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def markieren(self, code: str | None):
        zeile = next((r for r, n in enumerate(self._rows) if n["code"] == code), -1)
        if zeile >= 0:
            self.tbl.selectRow(zeile)

    def _knoepfe(self):
        n = self.ausgewaehlt()
        self.btn_bearbeiten.setEnabled(bool(n))
        self.btn_aktiv.setEnabled(bool(n))
        self.btn_aktiv.setText("Aktivieren" if n and not n["aktiv"] else "Deaktivieren")
        self.btn_loeschen.setEnabled(bool(n) and n["quelle"] != "ALKIS" and not n["anzahl_lose"])
        self.btn_loeschen.setToolTip("Nur eigene Nutzungsarten ohne Pachtlose lassen sich löschen – sonst deaktivieren")

    def _fehler(self, exc: Exception):
        QMessageBox.warning(self, "Nutzungsarten", str(exc))

    def _dialog(self, n: dict | None = None) -> NutzungsartDialog:
        return NutzungsartDialog(n, self)

    def neu(self) -> str | None:
        dlg = self._dialog()
        if dlg.exec_() != QDialog.Accepted:
            return None
        w = dlg.werte()
        try:
            code = self.dienst.anlegen(w["bezeichnung"], w["standard_preis_ha"], w["ueberlagernd"], w["beschreibung"],
                                       w["code"])
            if not w["aktiv"]:
                self.dienst.aendern(code, w["bezeichnung"], w["standard_preis_ha"], w["ueberlagernd"], False,
                                    w["beschreibung"])
        except ValueError as exc:
            self._fehler(exc)
            return None
        self.laden(code)
        return code

    def bearbeiten(self) -> bool:
        n = self.ausgewaehlt()
        if not n:
            return False
        dlg = self._dialog(n)
        if dlg.exec_() != QDialog.Accepted:
            return False
        w = dlg.werte()
        try:
            self.dienst.aendern(n["code"], w["bezeichnung"], w["standard_preis_ha"], w["ueberlagernd"], w["aktiv"],
                                w["beschreibung"])
        except ValueError as exc:
            self._fehler(exc)
            return False
        self.laden(n["code"])
        return True

    def aktiv_umschalten(self) -> bool:
        n = self.ausgewaehlt()
        if not n:
            return False
        try:
            self.dienst.aendern(n["code"], n["bezeichnung"], n["standard_preis_ha"], n["ueberlagernd"], not n["aktiv"],
                                n.get("beschreibung") or "")
        except ValueError as exc:
            self._fehler(exc)
            return False
        self.laden(n["code"])
        return True

    def loeschen(self, nachfragen: bool = True) -> bool:
        n = self.ausgewaehlt()
        if not n:
            return False
        if nachfragen and QMessageBox.question(
                self, "Nutzungsart löschen", f"Nutzungsart „{n['bezeichnung']}“ ({n['code']}) löschen?") != QMessageBox.Yes:
            return False
        try:
            self.dienst.loeschen(n["code"])
        except ValueError as exc:
            self._fehler(exc)
            return False
        self.laden()
        return True


class LageplanSeite(StammdatenSeite):
    """Zusatzlayer für den Lageplan-Druck; die ALKIS-Flurstücke werden immer gedruckt."""

    titel = "Lageplan"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        grp_inhalt = QGroupBox("Inhalt des Lageplans")
        ilay = QVBoxLayout(grp_inhalt)
        self.rb_inhalt: dict[str, QRadioButton] = {}
        for code in (lp_inhalt.PACHTFLAECHEN, lp_inhalt.FLURSTUECKE):
            rb = QRadioButton(lp_inhalt.INHALT_TEXT[code])
            self.rb_inhalt[code] = rb
            ilay.addWidget(rb)
        self.chk_uebersicht = QCheckBox("Übersichtsfenster unten links: Umriss der Gemarkung mit rotem Marker an der "
                                        "Lage der Pachtflächen (ohne Text)")
        ilay.addWidget(self.chk_uebersicht)
        lay.addWidget(grp_inhalt)
        hint = QLabel(
            "Der Lageplan zeigt immer die <b>ALKIS-Flurstücke</b> (ohne Kartenfilter). Zusätzlich gedruckt werden die "
            "hier angekreuzten Layer des Projekts – Rasterlayer (z. B. Luftbild) unter den Flurstücken, Vektorlayer "
            "darüber."
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.liste = QListWidget()
        lay.addWidget(self.liste, 1)
        self.lbl_fehlend = QLabel()
        self.lbl_fehlend.setWordWrap(True)
        lay.addWidget(self.lbl_fehlend)

        # Logo im Schriftfeld (Issue #132)
        grp = QGroupBox("Logo im Schriftfeld")
        glay = QVBoxLayout(grp)
        info = QLabel("Erscheint in einer eigenen Zeile über dem Schriftfeld, so groß wie möglich und mit gleichem "
                      "Seitenverhältnis – Hoch- und Querformat gehen. PNG, JPG oder SVG, höchstens "
                      f"{LOGO_MAX_BYTES // 1024 // 1024} MB.")
        info.setWordWrap(True)
        glay.addWidget(info)
        zeile = QHBoxLayout()
        self.lbl_logo = QLabel()
        self.lbl_logo.setFrameShape(QFrame.Box)
        self.lbl_logo.setAlignment(Qt.AlignCenter)
        self.lbl_logo.setFixedSize(*self.VORSCHAU_PX)
        self.lbl_logo.setToolTip("Vorschau der Logozeile im Lageplan (Maßstab wie im Druck)")
        self.lbl_logo.setStyleSheet("background: white;")
        zeile.addWidget(self.lbl_logo)
        knoepfe = QVBoxLayout()
        self.btn_logo = QPushButton("Logo wählen …")
        self.btn_logo.clicked.connect(self.logo_waehlen)
        self.btn_logo_weg = QPushButton("Entfernen")
        self.btn_logo_weg.clicked.connect(lambda: self.setze_logo(None))
        knoepfe.addWidget(self.btn_logo)
        knoepfe.addWidget(self.btn_logo_weg)
        knoepfe.addStretch(1)
        zeile.addLayout(knoepfe)
        zeile.addStretch(1)
        glay.addLayout(zeile)
        self.lbl_logo_info = QLabel()
        self.lbl_logo_info.setWordWrap(True)
        glay.addWidget(self.lbl_logo_info)
        lay.addWidget(grp)
        self._logo = None
        self._logo_geaendert = False

    #: Vorschau der Logozeile: 4 px je mm, wie im Druck (Breite × Höhe der ganzen Zeile)
    VORSCHAU_PX = (int(SCHRIFTFELD_B_MM * 4), int(LOGO_ZEILE_MM * 4))

    def logo_waehlen(self):
        pfad, _ = QFileDialog.getOpenFileName(self, "Logo wählen", "", "Bilder (*.png *.jpg *.jpeg *.svg)")
        if not pfad:
            return False
        try:
            self.setze_logo(logo_aus_datei(pfad))
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Logo", str(exc))
            return False
        return True

    def setze_logo(self, logo: dict | None, geaendert: bool = True):
        self._logo = logo
        self._logo_geaendert = self._logo_geaendert or geaendert
        self.btn_logo_weg.setEnabled(bool(logo))
        if not logo:
            self.lbl_logo.setPixmap(QPixmap())
            self.lbl_logo.setText("kein Logo")
            self.lbl_logo_info.setText("Ohne Logo hat das Schriftfeld keine Logozeile.")
            return
        self.lbl_logo.setText("")
        self.lbl_logo.setPixmap(logo_vorschau(logo, *self.VORSCHAU_PX))
        self.lbl_logo_info.setText(
            f"{logo['name']} · {logo_ausrichtung(logo['breite'], logo['hoehe'])} "
            f"({logo['breite']:.0f} × {logo['hoehe']:.0f}) · {_dateigroesse(len(logo['daten']))}")

    def logo(self) -> dict | None:
        return self._logo

    def laden(self):
        self._logo_geaendert = False
        self._inhalt = lp_inhalt.lese_inhalt(self.stammdaten.db)
        self.rb_inhalt[self._inhalt].setChecked(True)
        self._uebersicht = lp_inhalt.lese_uebersicht(self.stammdaten.db)
        self.chk_uebersicht.setChecked(self._uebersicht)
        try:
            self.setze_logo(lese_logo(self.stammdaten), geaendert=False)
        except Exception:  # noqa: BLE001 – Logo darf das Laden der Seite nicht verhindern
            self.setze_logo(None, geaendert=False)
        gespeichert = lese_zusatzlayer(self.stammdaten)
        project = QgsProject.instance()
        self.liste.clear()
        namen = []
        for layer in project.layerTreeRoot().layerOrder():
            if layer.name() == PachtLayerManager.LAYER_ALKIS_AKTUELL or layer.name() in namen:
                continue
            namen.append(layer.name())
            art = "Raster" if isinstance(layer, QgsRasterLayer) else "Vektor"
            item = QListWidgetItem(f"{layer.name()}  ({art})")
            item.setData(Qt.UserRole, layer.name())
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            item.setCheckState(Qt.Checked if layer.name() in gespeichert else Qt.Unchecked)
            self.liste.addItem(item)
        _, fehlend = finde_layer(project, gespeichert)
        self._fehlend = fehlend
        self.lbl_fehlend.setText(
            ("Festgelegt, aber im aktuellen Projekt nicht vorhanden (bleibt gespeichert): " + ", ".join(fehlend))
            if fehlend else ("Im Projekt sind keine weiteren Layer geladen." if not namen else "")
        )

    def ausgewaehlt(self) -> list[str]:
        gewaehlt = [self.liste.item(i).data(Qt.UserRole) for i in range(self.liste.count())
                    if self.liste.item(i).checkState() == Qt.Checked]
        return gewaehlt + [n for n in getattr(self, "_fehlend", []) if n not in gewaehlt]

    def inhalt(self) -> str:
        return next(c for c, rb in self.rb_inhalt.items() if rb.isChecked())

    def speichern(self) -> bool:
        speichere_zusatzlayer(self.stammdaten, self.ausgewaehlt())
        if self.inhalt() != getattr(self, "_inhalt", None):  # nur Änderungen speichern
            lp_inhalt.speichere_inhalt(self.stammdaten, self.inhalt())
            self._inhalt = self.inhalt()
        if self.chk_uebersicht.isChecked() != getattr(self, "_uebersicht", None):
            lp_inhalt.speichere_uebersicht(self.stammdaten, self.chk_uebersicht.isChecked())
            self._uebersicht = self.chk_uebersicht.isChecked()
        if self._logo_geaendert:
            speichere_logo(self.stammdaten, self._logo)
            self._logo_geaendert = False
        return True


def _dateigroesse(n: int) -> str:
    if n < 1024:
        return f"{n} Byte"
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB".replace(".", ",")


def logo_vorschau(logo: dict, breite_px: int, hoehe_px: int) -> QPixmap:
    """Logozeile wie im Lageplan: Logo mit Luft oben/unten, eingepasst bei gleichem Seitenverhältnis, mittig."""
    bild = QImage(breite_px, hoehe_px, QImage.Format_ARGB32)
    bild.fill(Qt.white)
    px_je_mm = hoehe_px / LOGO_ZEILE_MM
    rb, rh = breite_px - 2 * 3.0 * px_je_mm, hoehe_px - 2 * LOGO_LUFT_MM * px_je_mm
    faktor = min(rb / logo["breite"], rh / logo["hoehe"])
    b, h = logo["breite"] * faktor, logo["hoehe"] * faktor
    ziel = QRectF((breite_px - b) / 2, (hoehe_px - h) / 2, b, h)
    maler = QPainter(bild)
    maler.setRenderHint(QPainter.SmoothPixmapTransform)
    if logo["endung"] == "svg":
        QSvgRenderer(QByteArray(logo["daten"])).render(maler, ziel)
    else:
        maler.drawImage(ziel, QImage.fromData(logo["daten"]))
    maler.end()
    return QPixmap.fromImage(bild)


class TexterkennungSeite(StammdatenSeite):
    """Status der lokalen Texterkennung für den Vertragsscan (Issue #22) – nur Anzeige."""

    titel = "Texterkennung"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        self.lbl.setTextFormat(Qt.RichText)
        lay.addWidget(self.lbl)
        btn = QPushButton("Erneut prüfen")
        btn.clicked.connect(self.laden)
        row = QHBoxLayout()
        row.addWidget(btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)

    def laden(self):
        st = pdf_lesen.ocr_status()

        def zeile(ok, text):
            return f"<tr><td>{'✔' if ok else '✘'}</td><td>{esc(text)}</td></tr>"

        rows = [
            zeile(st["pdfium"], f"PDF-Bibliothek pypdfium2 {st['pdfium_version']}" if st["pdfium"]
                  else "PDF-Bibliothek pypdfium2 nicht mitgeliefert (optional)"),
            zeile(st["gdal_pdf"], "GDAL-PDF-Treiber (Seitenbilder, Ersatz für pypdfium2)"),
            zeile(bool(st["pdftotext"]) or st["pdfium"], "Textebene lesen (pypdfium2 oder pdftotext)"),
            zeile(bool(st["tesseract"]), f"Tesseract: {st['tesseract_version']} – {st['tesseract']}" if st["tesseract"]
                  else "Tesseract nicht gefunden"),
            zeile(st["deutsch"], "Deutsches Sprachpaket (deu)" if st["deutsch"]
                  else f"Deutsches Sprachpaket fehlt (vorhanden: {', '.join(st['sprachen']) or '–'})"),
        ]
        if st["kann_ocr"]:
            fazit = "<b>Eingescannte Verträge können eingelesen und automatisch ausgelesen werden.</b>"
        elif st["kann_lesen"]:
            fazit = ("<b>PDF-Dateien können eingelesen werden; die Texterkennung für reine Scans ist nicht verfügbar.</b> "
                     "Unter Linux: <code>sudo apt install tesseract-ocr tesseract-ocr-deu</code>. Unter Windows "
                     "gehört Tesseract zum Plugin-Paket (siehe vendor/README.md).")
        else:
            fazit = "<b>Es ist kein Werkzeug zum Lesen von PDF-Dateien verfügbar.</b>"
        self.lbl.setText(
            "Die Texterkennung läuft ausschließlich lokal auf diesem Arbeitsplatz; es werden keine Daten "
            f"übertragen.<br><br><table cellspacing='4'>{''.join(rows)}</table><br>{fazit}"
        )


register_stammdaten_seite(ErstellerSeite)
register_stammdaten_seite(DokumentablageSeite)
register_stammdaten_seite(SonstigeDokumenteSeite)
register_stammdaten_seite(AufgabenSeite)
register_stammdaten_seite(VertragsartenSeite)
register_stammdaten_seite(PachtzinsSeite)
register_stammdaten_seite(NutzungsartenSeite)
register_stammdaten_seite(PachtflaechenSeite)
register_stammdaten_seite(LageplanSeite)
register_stammdaten_seite(TexterkennungSeite)

# Vertragsgenerator (Issue #152): Seiten „Vertragsvorlagen“ und „Textbausteine“ hinter „Vertragsarten“
from . import vertragstext_stammdaten  # noqa: E402,F401  (registriert die Seiten)
from . import vertrag_kopieren_dialog  # noqa: E402,F401  (registriert „Verträge kopieren“)
from . import namensregeln_seite  # noqa: E402,F401  (registriert „Namenserkennung“)
from . import kartenkopie_seite  # noqa: E402,F401  (registriert „Kartenkopie“ hinter „Lageplan“)
from . import vorgang_seite  # noqa: E402,F401  (registriert „Vorgänge“ hinter „Kartenkopie“)


class StammdatenDialog(QDialog):
    def __init__(self, stammdaten: StammdatenService, parent=None, start_seite: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Stammdaten – Kommunale Pachtverwaltung")
        self.resize(1000, 460)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.seiten: list[StammdatenSeite] = []
        for cls in _SEITEN:
            seite = cls(stammdaten, self)
            seite.laden()
            self.tabs.addTab(seite, seite.titel)
            self.seiten.append(seite)
            if seite.titel == start_seite:
                self.tabs.setCurrentWidget(seite)
        lay.addWidget(self.tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        hilfe_einbauen(self, "stammdaten")

    def seite(self, titel: str) -> StammdatenSeite | None:
        return next((s for s in self.seiten if s.titel == titel), None)

    def _accept(self):
        for s in self.seiten:
            try:
                ok = s.speichern()
            except Exception as exc:  # noqa: BLE001 – geschützte Einstellung ohne Rolle pacht_verwaltung (Core #9)
                if not rechtefehler_melden(self, exc):
                    raise
                ok = False
            if not ok:
                self.tabs.setCurrentWidget(s)
                return
        self.accept()
