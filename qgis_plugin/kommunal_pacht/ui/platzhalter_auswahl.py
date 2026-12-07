# -*- coding: utf-8 -*-
"""
Platzhalter komfortabel einfügen (Vertragsgenerator):

- **Platzhalter-Fenster**: alle Platzhalter nach Gruppe mit Bedeutung und Wert (Vertrag bzw. Beispiel), Suche;
  Doppelklick/Enter fügt an der Cursorstelle des Editors ein, Ziehen legt den Platzhalter an der Ablagestelle ab.
  Das Fenster bleibt offen, solange man schreibt.
- **Vorschlagsliste** im Text: „«“, „<<“ oder Strg+Leertaste öffnet eine Liste, die beim Weitertippen filtert.
- Platzhalter, die an dieser Stelle keinen Wert bekommen (z. B. «Seite.Nummer» im Vertragstext), sind ausgegraut.
"""

from typing import Any, Callable

from qgis.PyQt.QtCore import QMimeData, QModelIndex, Qt
from qgis.PyQt.QtGui import QStandardItem, QStandardItemModel, QTextCursor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from ..core import vertragstext_satz as vs
from .hilfe_fenster import hilfe_einbauen

ROLLE_SCHLUESSEL = Qt.UserRole + 1
MAX_WERT_ZEICHEN = 80


def wert_anzeige(schluessel: str, werte: dict[str, Any] | None) -> str:
    """Kurzer, lesbarer Wert für Liste und Tooltip (Bilder und Tabelle als Beschreibung, nie als HTML)."""
    werte = werte or {}
    if schluessel in vs.NUR_KOPF_FUSS:
        return "(Seitenzahl beim Drucken)"
    if schluessel == "Flurstücke.Tabelle":
        n = len(werte.get("_flurstuecke") or [])
        return f"(Tabelle mit {n} Flurstück{'en' if n != 1 else ''})" if n else ""
    wert = werte.get(schluessel)
    if wert in (None, ""):
        return ""
    if schluessel.startswith("Bild."):
        return "(Bild vorhanden)"
    text = " ".join(str(wert).split())
    return text if len(text) <= MAX_WERT_ZEICHEN else text[:MAX_WERT_ZEICHEN - 1] + "…"


def tooltip(schluessel: str, bereich: str, werte: dict[str, Any] | None, wert_titel: str = "Wert") -> str:
    problem = vs.problem(schluessel, bereich)
    if problem:
        return problem
    wert = wert_anzeige(schluessel, werte) if werte is not None else ""
    zeilen = [f"«{schluessel}»", vs.beschreibung(schluessel) or ""]
    if werte is not None:
        zeilen.append(f"{wert_titel}: {wert or vs.FEHLT + ' (keine Angabe)'}")
    return "\n".join(z for z in zeilen if z)


class PlatzhalterBaum(QTreeWidget):
    """Platzhalter nach Gruppe; ziehbar (liefert «Schlüssel» als Text)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(3)
        self.setRootIsDecorated(True)
        self.setUniformRowHeights(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.header().setSectionResizeMode(1, QHeaderView.Interactive)
        self.header().setStretchLastSection(True)
        self.setColumnWidth(1, 260)

    def mimeData(self, items):
        schluessel = [i.data(0, ROLLE_SCHLUESSEL) for i in items if i.data(0, ROLLE_SCHLUESSEL)]
        daten = QMimeData()
        daten.setText("".join(f"«{s}»" for s in schluessel))
        return daten

    def mimeTypes(self):
        return ["text/plain"]

    def fuellen(self, bereich: str, werte: dict[str, Any] | None, wert_titel: str):
        self.clear()
        self.setHeaderLabels(["Platzhalter", "Bedeutung", wert_titel])
        for gruppe, eintraege in vs.gruppen():
            g = QTreeWidgetItem(self, [gruppe])
            g.setFlags(Qt.ItemIsEnabled)
            f = g.font(0)
            f.setBold(True)
            g.setFont(0, f)
            for schluessel, text in eintraege:
                it = QTreeWidgetItem(g, [f"«{schluessel}»", text, wert_anzeige(schluessel, werte)])
                it.setData(0, ROLLE_SCHLUESSEL, schluessel)
                tip = tooltip(schluessel, bereich, werte, wert_titel)
                for spalte in range(3):
                    it.setToolTip(spalte, tip)
                if vs.zulaessig(schluessel, bereich):
                    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
                else:
                    it.setFlags(Qt.NoItemFlags)
        self.expandAll()

    def filtern(self, begriff: str) -> int:
        """Nur Platzhalter, deren Schlüssel, Bedeutung oder Wert alle Wörter enthält; liefert die Trefferzahl."""
        woerter = [w for w in (begriff or "").casefold().replace("«", " ").replace("»", " ").split() if w]
        anzahl = 0
        erster = None
        for i in range(self.topLevelItemCount()):
            g = self.topLevelItem(i)
            sichtbar = 0
            for k in range(g.childCount()):
                it = g.child(k)
                heu = " ".join(it.text(s) for s in range(3)).casefold()
                treffer = all(w in heu for w in woerter)
                it.setHidden(not treffer)
                if treffer:
                    sichtbar += 1
                    if erster is None and it.flags() & Qt.ItemIsSelectable:
                        erster = it
            g.setHidden(sichtbar == 0)
            anzahl += sichtbar
        aktuell = self.currentItem()
        if woerter and erster is not None:
            self.setCurrentItem(erster)
        elif aktuell is not None and (aktuell.isHidden() or erster is None):
            self.setCurrentItem(None)
            self.clearSelection()
        return anzahl

    def schluessel(self) -> str | None:
        it = self.currentItem()
        if it is None or not (it.flags() & Qt.ItemIsSelectable):
            return None
        return it.data(0, ROLLE_SCHLUESSEL)


class PlatzhalterFenster(QDialog):
    """Nicht modales Fenster mit allen Platzhaltern; fügt in den zugehörigen TextEditor ein."""

    def __init__(self, editor):
        super().__init__(editor.window())
        self.editor = editor
        self.setWindowTitle("Platzhalter")
        self.setModal(False)
        self.resize(720, 560)
        lay = QVBoxLayout(self)
        hinweis = QLabel("Doppelklick oder Enter fügt den Platzhalter an der Cursorstelle im Text ein; Sie können ihn "
                         "auch mit der Maus an die gewünschte Stelle ziehen. Im Text öffnen „«“, „&lt;&lt;“ oder "
                         "Strg+Leertaste eine Vorschlagsliste.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        self.ed_suche = QLineEdit()
        self.ed_suche.setPlaceholderText("Suchen – z. B. „pacht“, „ende“, „Pächter Ort“ …")
        self.ed_suche.setClearButtonEnabled(True)
        self.ed_suche.textChanged.connect(self._filtern)
        self.ed_suche.returnPressed.connect(lambda: self.einfuegen())
        lay.addWidget(self.ed_suche)
        self.baum = PlatzhalterBaum(self)
        self.baum.itemDoubleClicked.connect(lambda _it, _sp: self.einfuegen())
        self.baum.itemActivated.connect(lambda _it, _sp: self.einfuegen())
        self.baum.currentItemChanged.connect(lambda *_a: self._knoepfe())
        lay.addWidget(self.baum, 1)
        self.lbl_info = QLabel()
        self.lbl_info.setStyleSheet("color: #666;")
        self.lbl_info.setWordWrap(True)
        lay.addWidget(self.lbl_info)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.button(QDialogButtonBox.Close).setText("Schließen")
        self.btn_einfuegen = self.buttons.addButton("Einfügen", QDialogButtonBox.ActionRole)
        self.btn_einfuegen.clicked.connect(lambda: self.einfuegen())
        self.btn_einfuegen.setAutoDefault(False)
        self.buttons.rejected.connect(self.close)
        lay.addWidget(self.buttons)
        hilfe_einbauen(self, "platzhalter")
        self.aktualisieren()

    def aktualisieren(self):
        werte, titel = self.editor.anzeige_werte()
        self.baum.fuellen(self.editor.bereich, werte, titel)
        bereich = "Kopf-/Fußzeile" if self.editor.bereich == vs.BEREICH_KOPF_FUSS else "Vertragstext"
        quelle = {"Wert im Vertrag": "Werte aus dem Vertrag.",
                  "Beispiel": "Beispielwerte – im Vertrag stehen dessen Angaben."}.get(titel, "")
        self.lbl_info.setText(f"Einfügen in: {bereich}. {quelle} Ausgegraute Platzhalter bekommen hier keinen Wert.")
        self._filtern(self.ed_suche.text())

    def _filtern(self, text: str):
        self.baum.filtern(text)
        self._knoepfe()

    def _knoepfe(self):
        self.btn_einfuegen.setEnabled(self.baum.schluessel() is not None and self.editor.edit.isEnabled())

    def einfuegen(self, schluessel: str | None = None) -> bool:
        schluessel = schluessel if isinstance(schluessel, str) else self.baum.schluessel()
        if not schluessel or not vs.zulaessig(schluessel, self.editor.bereich) or not self.editor.edit.isEnabled():
            return False
        self.editor.platzhalter_einfuegen(schluessel)
        return True


class PlatzhalterVorschlag:
    """
    Vorschlagsliste an der Schreibmarke: startet mit „«“, „<<“ oder Strg+Leertaste; der getippte Text filtert
    (Wörter in Schlüssel oder Bedeutung), Enter/Tab bzw. Klick setzt «Schlüssel» ein, Esc bricht ab.
    """

    def __init__(self, edit, bereich_quelle: Callable[[], str]):
        self.edit = edit
        self.bereich_quelle = bereich_quelle
        self.anker: int | None = None  # Position direkt hinter „«“ bzw. Start der Suche
        self.mit_klammer = False
        self.modell = QStandardItemModel()
        self.completer = QCompleter(self.modell, edit)
        self.completer.setWidget(edit)
        self.completer.setCompletionMode(QCompleter.UnfilteredPopupCompletion)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setMaxVisibleItems(12)
        self.completer.activated[QModelIndex].connect(self._gewaehlt)

    @property
    def aktiv(self) -> bool:
        return self.anker is not None

    def sichtbar(self) -> bool:
        return self.completer.popup().isVisible()

    def starten(self, mit_klammer: bool):
        self.anker = self.edit.textCursor().position()
        self.mit_klammer = mit_klammer
        self.aktualisieren()

    def beenden(self):
        self.anker = None
        self.completer.popup().hide()

    def suchtext(self) -> str | None:
        """Getippter Text seit dem Start; None, wenn die Sitzung nicht mehr passt (Cursor davor, Zeilenwechsel …)."""
        if self.anker is None:
            return None
        cursor = self.edit.textCursor()
        pos = cursor.position()
        block = cursor.block()
        if pos < self.anker or self.anker < block.position() or pos - self.anker > 40:
            return None
        text = block.text()[self.anker - block.position():pos - block.position()]
        if "»" in text or "«" in text:
            return None
        if self.mit_klammer:
            vor = self.anker - block.position() - 1
            if vor < 0 or block.text()[vor:vor + 1] != "«":
                return None
        return text

    def aktualisieren(self):
        text = self.suchtext()
        if text is None:
            self.beenden()
            return
        treffer = vs.suche(text, self.bereich_quelle())
        self.modell.clear()
        for schluessel, beschreibung in treffer:
            it = QStandardItem(f"«{schluessel}»  –  {beschreibung}")
            it.setData(schluessel, ROLLE_SCHLUESSEL)
            it.setEditable(False)
            self.modell.appendRow(it)
        popup = self.completer.popup()
        if not treffer:
            popup.hide()
            return
        rect = self.edit.cursorRect()
        rect.setWidth(max(380, popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 12))
        self.completer.complete(rect)
        popup.setCurrentIndex(self.modell.index(0, 0))

    def _gewaehlt(self, index: QModelIndex):
        schluessel = index.data(ROLLE_SCHLUESSEL)
        self.einsetzen(schluessel)

    def einsetzen(self, schluessel: str | None) -> bool:
        if not schluessel or self.anker is None:
            return False
        cursor = self.edit.textCursor()
        cursor.setPosition(self.anker - (1 if self.mit_klammer else 0))
        cursor.setPosition(self.edit.textCursor().position(), QTextCursor.KeepAnchor)
        cursor.insertText(f"«{schluessel}»")
        self.edit.setTextCursor(cursor)
        self.beenden()
        return True
