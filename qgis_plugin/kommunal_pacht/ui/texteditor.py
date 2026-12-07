# -*- coding: utf-8 -*-
"""
Formatierbarer Texteditor des Vertragsgenerators (Issue #152, Teil 2/3) – für Textbausteine, Kopf-/Fußzeilen und
den Vertragstext.

- Bearbeiten: Rückgängig/Wiederholen, Ausschneiden/Kopieren/Einfügen, Suchen und Ersetzen (Strg+F / Strg+H).
- Zeichen: Schriftart, Größe, fett, kursiv, unterstrichen, Farbe.
- Absatz: Absatzformat (Text, Überschrift 1–3), Ausrichtung, Aufzählung, Nummerierung, Einzug, Seitenumbruch.
- Einfügen: Tabelle, Bild (Datei, als eingebettetes PNG), Logo aus den Stammdaten, Platzhalter «Gruppe.Feld».
- Platzhalter werden farbig hervorgehoben; Bildgröße über das Kontextmenü.
"""

from qgis.PyQt.QtCore import QBuffer, QByteArray, QEvent, QIODevice, Qt, pyqtSignal
from qgis.PyQt.QtGui import (
    QColor,
    QFont,
    QImage,
    QKeySequence,
    QSyntaxHighlighter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextImageFormat,
    QTextListFormat,
    QTextTableFormat,
)
from qgis.PyQt.QtWidgets import (
    QAction,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSpinBox,
    QTextEdit,
    QToolTip,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import vertragstext_satz as vs
from ..core.richtext import sicheres_dokument
from .framework.actions import theme_icon
from .hilfe_fenster import hilfe_einbauen
from .platzhalter_auswahl import ROLLE_SCHLUESSEL, PlatzhalterFenster, PlatzhalterVorschlag, tooltip

#: maximale Bildbreite beim Einfügen (mm, Textbreite A4 bei Standardrändern)
BILD_MAX_MM = 160.0
ABSATZFORMATE = [("Text", 0), ("Überschrift 1", 1), ("Überschrift 2", 2), ("Überschrift 3", 3)]
AUSRICHTUNGEN = [("Links", Qt.AlignLeft), ("Zentriert", Qt.AlignHCenter), ("Rechts", Qt.AlignRight),
                 ("Blocksatz", Qt.AlignJustify)]


class PlatzhalterHervorhebung(QSyntaxHighlighter):
    """«Gruppe.Feld» blau hinterlegt – damit Felder im Text erkennbar bleiben; unbekannte bzw. an dieser Stelle
    unpassende Platzhalter rot mit Wellenlinie."""

    def __init__(self, document, bereich: str = vs.BEREICH_TEXT):
        super().__init__(document)
        self.bereich = bereich
        self.format = QTextCharFormat()
        self.format.setBackground(QColor(214, 234, 248))
        self.format.setForeground(QColor(21, 67, 96))
        self.format_fehler = QTextCharFormat()
        self.format_fehler.setBackground(QColor(250, 219, 216))
        self.format_fehler.setForeground(QColor(146, 43, 33))
        self.format_fehler.setUnderlineStyle(QTextCharFormat.WaveUnderline)
        self.format_fehler.setUnderlineColor(QColor(192, 57, 43))

    def highlightBlock(self, text):
        for m in vs.PLATZHALTER_RE.finditer(text):
            schluessel = f"{m.group(1)}.{m.group(2)}"
            fmt = self.format_fehler if vs.problem(schluessel, self.bereich) else self.format
            self.setFormat(m.start(), m.end() - m.start(), fmt)


class PlatzhalterEdit(QTextEdit):
    """QTextEdit mit Vorschlagsliste für Platzhalter („«“, „<<“, Strg+Leertaste) und Tooltip über Platzhaltern."""

    def __init__(self, editor: "TextEditor"):
        super().__init__(editor)
        self.setDocument(sicheres_dokument(self))  # Vorlagen aus der Datenbank: nur eingebettete Bilder (#449)
        self.editor = editor
        self.vorschlag = PlatzhalterVorschlag(self, lambda: self.editor.bereich)

    def keyPressEvent(self, e):
        v = self.vorschlag
        if v.sichtbar() and e.key() in (Qt.Key_Enter, Qt.Key_Return, Qt.Key_Tab, Qt.Key_Backtab):
            v.einsetzen(v.completer.popup().currentIndex().data(ROLLE_SCHLUESSEL))
            return
        if v.aktiv and e.key() == Qt.Key_Escape:
            v.beenden()
            return
        if e.key() == Qt.Key_Space and e.modifiers() & Qt.ControlModifier:
            v.starten(mit_klammer=False)
            return
        vorher = self._zeichen_davor()
        super().keyPressEvent(e)
        if e.text() == "«":
            v.starten(mit_klammer=True)
        elif e.text() == "<" and vorher == "<":
            c = self.textCursor()
            c.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, 2)
            if c.selectedText() == "<<":
                c.insertText("«")
                self.setTextCursor(c)
                v.starten(mit_klammer=True)
        elif v.aktiv:
            v.aktualisieren()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if self.vorschlag.aktiv and not self.vorschlag.sichtbar():
            self.vorschlag.beenden()

    def _zeichen_davor(self) -> str:
        c = self.textCursor()
        if c.hasSelection() or c.positionInBlock() == 0:
            return ""
        return c.block().text()[c.positionInBlock() - 1]

    def platzhalter_an(self, pos) -> str | None:
        cursor = self.cursorForPosition(pos)
        block = cursor.block()
        p = cursor.position() - block.position()
        for m in vs.PLATZHALTER_RE.finditer(block.text()):
            if m.start() <= p <= m.end():
                return f"{m.group(1)}.{m.group(2)}"
        return None

    def viewportEvent(self, e):
        if e.type() == QEvent.ToolTip:
            schluessel = self.platzhalter_an(e.pos())
            if schluessel:
                werte, titel = self.editor.anzeige_werte()
                QToolTip.showText(e.globalPos(), tooltip(schluessel, self.editor.bereich, werte, titel), self)
            else:
                QToolTip.hideText()
                e.ignore()
            return True
        return super().viewportEvent(e)


def png_aus_bild(bild: QImage, max_breite_px: int = 1600) -> bytes:
    if bild.width() > max_breite_px:
        bild = bild.scaledToWidth(max_breite_px, Qt.SmoothTransformation)
    ba = QByteArray()
    puffer = QBuffer(ba)
    puffer.open(QIODevice.WriteOnly)
    bild.save(puffer, "PNG")
    return bytes(ba)


class SuchenDialog(QDialog):
    """Suchen und Ersetzen im Editor (nicht modal)."""

    def __init__(self, editor: "TextEditor"):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle("Suchen und Ersetzen")
        form = QFormLayout(self)
        self.ed_suchen = QLineEdit()
        self.ed_ersetzen = QLineEdit()
        self.chk_gross = QCheckBox("Groß-/Kleinschreibung beachten")
        form.addRow("Suchen:", self.ed_suchen)
        form.addRow("Ersetzen durch:", self.ed_ersetzen)
        form.addRow(self.chk_gross)
        zeile = QHBoxLayout()
        for text, slot in (("Weitersuchen", self.weiter), ("Ersetzen", self.ersetzen), ("Alle ersetzen", self.alle)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            zeile.addWidget(b)
        form.addRow(zeile)
        self.lbl = QLabel()
        form.addRow(self.lbl)
        hilfe_einbauen(self, "vertragstext-editor")

    def _flags(self):
        return QTextDocument.FindCaseSensitively if self.chk_gross.isChecked() else QTextDocument.FindFlags()

    def weiter(self) -> bool:
        text = self.ed_suchen.text()
        if not text:
            return False
        edit = self.editor.edit
        if edit.find(text, self._flags()):
            self.lbl.setText("")
            return True
        cursor = edit.textCursor()
        cursor.movePosition(QTextCursor.Start)
        edit.setTextCursor(cursor)
        gefunden = edit.find(text, self._flags())
        self.lbl.setText("" if gefunden else "Nicht gefunden.")
        return gefunden

    def ersetzen(self):
        edit = self.editor.edit
        cursor = edit.textCursor()
        gleich = (cursor.selectedText() == self.ed_suchen.text() if self.chk_gross.isChecked()
                  else cursor.selectedText().lower() == self.ed_suchen.text().lower())
        if cursor.hasSelection() and gleich:
            cursor.insertText(self.ed_ersetzen.text())
        self.weiter()

    def alle(self) -> int:
        text = self.ed_suchen.text()
        if not text:
            return 0
        doc = self.editor.edit.document()
        cursor = QTextCursor(doc)
        anzahl = 0
        cursor.beginEditBlock()
        while True:
            cursor = doc.find(text, cursor, self._flags())
            if cursor.isNull():
                break
            cursor.insertText(self.ed_ersetzen.text())
            anzahl += 1
        cursor.endEditBlock()
        self.lbl.setText(f"{anzahl} ersetzt.")
        return anzahl


class TextEditor(QWidget):
    """
    QTextEdit mit Werkzeugleiste. `logo_quelle` bzw. `lageplan_quelle`: Funktion -> PNG-Bytes (oder None);
    `werte_quelle`: Funktion -> Platzhalter-Werte (Kontextmenü „durch den Wert ersetzen“, Anzeige der Werte);
    `beispiel_werte`: nur zur Anzeige im Platzhalter-Fenster, wenn es (noch) keinen Vertrag gibt;
    `bereich`: vs.BEREICH_TEXT bzw. vs.BEREICH_KOPF_FUSS – welche Platzhalter hier einen Wert bekommen.
    """

    geaendert = pyqtSignal()

    def __init__(self, parent=None, logo_quelle=None, kompakt: bool = False, lageplan_quelle=None, werte_quelle=None,
                 bereich: str = vs.BEREICH_TEXT, beispiel_werte: dict | None = None):
        super().__init__(parent)
        self.logo_quelle = logo_quelle
        self.lageplan_quelle = lageplan_quelle
        self.werte_quelle = werte_quelle
        self.beispiel_werte = beispiel_werte
        self.bereich = bereich
        self._fenster: PlatzhalterFenster | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.edit = PlatzhalterEdit(self)
        self.edit.setAcceptRichText(True)
        self.edit.setTabChangesFocus(False)
        self.edit.textChanged.connect(self.geaendert.emit)
        self.edit.currentCharFormatChanged.connect(self._format_zeigen)
        self.edit.cursorPositionChanged.connect(self._absatz_zeigen)
        self.edit.setContextMenuPolicy(Qt.CustomContextMenu)
        self.edit.customContextMenuRequested.connect(self._kontextmenue)
        self.hervorhebung = PlatzhalterHervorhebung(self.edit.document(), bereich)
        self._baue_leisten(kompakt)
        lay.addWidget(self.leiste1)
        if not kompakt:
            lay.addWidget(self.leiste2)
        lay.addWidget(self.edit, 1)
        self._suchen: SuchenDialog | None = None
        for taste, slot in ((QKeySequence.Find, self.suchen), (QKeySequence.Replace, self.suchen)):
            kurz = QShortcut(taste, self.edit)
            kurz.setContext(Qt.WidgetWithChildrenShortcut)
            kurz.activated.connect(slot)

    # ------------------------------------------------------------------
    # Werkzeugleisten
    # ------------------------------------------------------------------
    def _aktion(self, leiste, text, slot, icon="", kurz=None, pruefbar=False, tip=""):
        a = QAction(theme_icon(icon) if icon else QIcon_leer(), text, self)
        if kurz:
            a.setShortcut(kurz)
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.edit.addAction(a)
        a.setCheckable(pruefbar)
        a.setToolTip(tip or text)
        a.triggered.connect(lambda _c=False, s=slot: s())  # triggered(bool) nicht als Parameter übergeben
        leiste.addAction(a)
        return a

    def _baue_leisten(self, kompakt: bool):
        e = self.edit
        l1 = self.leiste1 = QToolBar()
        l1.setIconSize(l1.iconSize() * 0.8)
        self.act_undo = self._aktion(l1, "Rückgängig", e.undo, "mActionUndo.svg", tip="Rückgängig (Strg+Z)")
        self.act_redo = self._aktion(l1, "Wiederholen", e.redo, "mActionRedo.svg", tip="Wiederholen (Strg+Y)")
        if not kompakt:
            self._aktion(l1, "Ausschneiden", e.cut, "mActionEditCut.svg", tip="Ausschneiden (Strg+X)")
            self._aktion(l1, "Kopieren", e.copy, "mActionEditCopy.svg", tip="Kopieren (Strg+C)")
            self._aktion(l1, "Einfügen", e.paste, "mActionEditPaste.svg", tip="Einfügen (Strg+V)")
            self._aktion(l1, "Suchen …", self.suchen, tip="Suchen und Ersetzen (Strg+F)")
        l1.addSeparator()
        self.cb_schrift = QFontComboBox()
        self.cb_schrift.setMaximumWidth(170)
        self.cb_schrift.setToolTip("Schriftart")
        self.cb_schrift.currentFontChanged.connect(lambda f: self._zeichen(lambda fmt: fmt.setFontFamily(f.family())))
        l1.addWidget(self.cb_schrift)
        self.sp_groesse = QDoubleSpinBox()
        self.sp_groesse.setRange(5, 48)
        self.sp_groesse.setDecimals(1)
        self.sp_groesse.setSingleStep(0.5)
        self.sp_groesse.setSuffix(" pt")
        self.sp_groesse.setToolTip("Schriftgröße")
        self.sp_groesse.setValue(self.edit.font().pointSizeF() if self.edit.font().pointSizeF() > 0 else 10.5)
        self.sp_groesse.editingFinished.connect(
            lambda: self._zeichen(lambda fmt: fmt.setFontPointSize(self.sp_groesse.value())))
        l1.addWidget(self.sp_groesse)
        self.act_fett = self._aktion(l1, "F", self.fett, kurz=QKeySequence.Bold, pruefbar=True, tip="Fett (Strg+B)")
        self.act_kursiv = self._aktion(l1, "K", self.kursiv, kurz=QKeySequence.Italic, pruefbar=True,
                                       tip="Kursiv (Strg+I)")
        self.act_unter = self._aktion(l1, "U", self.unterstrichen, kurz=QKeySequence.Underline, pruefbar=True,
                                      tip="Unterstrichen (Strg+U)")
        for a, attr in ((self.act_fett, "setBold"), (self.act_kursiv, "setItalic"), (self.act_unter, "setUnderline")):
            f = QFont()
            getattr(f, attr)(True)
            l1.widgetForAction(a).setFont(f)
        self._aktion(l1, "Farbe …", self.farbe, tip="Schriftfarbe")
        l1.addSeparator()
        self.cb_ausrichtung = QComboBox()
        for text, wert in AUSRICHTUNGEN:
            self.cb_ausrichtung.addItem(text, int(wert))
        self.cb_ausrichtung.setToolTip("Ausrichtung des Absatzes")
        self.cb_ausrichtung.activated.connect(lambda _i: self.ausrichten(Qt.Alignment(self.cb_ausrichtung.currentData())))
        l1.addWidget(self.cb_ausrichtung)
        self.btn_platzhalter = QToolButton()
        self.btn_platzhalter.setText("«Platzhalter»")
        self.btn_platzhalter.setToolTip("Datenfeld einfügen – wird aus dem Vertrag gefüllt. Klick: alle Platzhalter "
                                        "mit Suche und Werten; Pfeil: Schnellauswahl. Im Text: „«“, „<<“ oder "
                                        "Strg+Leertaste")
        self.btn_platzhalter.setPopupMode(QToolButton.MenuButtonPopup)
        self.btn_platzhalter.clicked.connect(lambda _c=False: self.platzhalter_fenster())
        menue = QMenu(self.btn_platzhalter)
        menue.addAction("Alle Platzhalter …", lambda: self.platzhalter_fenster())
        menue.addSeparator()
        for gruppe, eintraege in vs.gruppen():
            untermenue = menue.addMenu(gruppe)
            for schluessel, text in eintraege:
                act = untermenue.addAction(f"{schluessel} – {text}")
                act.setEnabled(vs.zulaessig(schluessel, self.bereich))
                act.triggered.connect(lambda _c=False, s=schluessel: self.platzhalter_einfuegen(s))
        self.btn_platzhalter.setMenu(menue)

        l2 = self.leiste2 = QToolBar()
        l2.setIconSize(l1.iconSize())
        (l1 if kompakt else l2).addWidget(self.btn_platzhalter)
        if not kompakt:
            l2.addSeparator()
        self.cb_absatz = QComboBox()
        for text, ebene in ABSATZFORMATE:
            self.cb_absatz.addItem(text, ebene)
        self.cb_absatz.setToolTip("Absatzformat")
        self.cb_absatz.activated.connect(lambda _i: self.absatzformat(self.cb_absatz.currentData()))
        l2.addWidget(self.cb_absatz)
        self._aktion(l2, "• Liste", lambda: self.liste(QTextListFormat.ListDisc), tip="Aufzählung")
        self._aktion(l2, "1. Liste", lambda: self.liste(QTextListFormat.ListDecimal), tip="Nummerierung")
        self._aktion(l2, "⇤", lambda: self.einzug(-1), tip="Einzug verkleinern")
        self._aktion(l2, "⇥", lambda: self.einzug(1), tip="Einzug vergrößern")
        l2.addSeparator()
        self._aktion(l2, "Tabelle …", self.tabelle_einfuegen, tip="Tabelle einfügen")
        self._aktion(l2, "Bild …", self.bild_einfuegen, "mActionAddImage.svg", tip="Bilddatei einfügen")
        self.act_logo = self._aktion(l2, "Logo", self.logo_einfuegen, tip="Logo aus den Stammdaten einfügen")
        self.act_lageplan = self._aktion(l2, "Lageplan", self.lageplan_einfuegen,
                                         tip="Lageplan des Vertrags (erstes Blatt) als Bild einfügen")
        self.act_lageplan.setVisible(self.lageplan_quelle is not None)
        self._aktion(l2, "Seitenumbruch", self.seitenumbruch, tip="Neue Seite vor dem aktuellen Absatz")

    # ------------------------------------------------------------------
    # Inhalt
    # ------------------------------------------------------------------
    def html(self) -> str:
        return self.edit.toHtml()

    def nur_lesen(self) -> None:
        """Nur ansehen (Vertragstexte werden im Web bearbeitet, #310): kein Schreiben, keine Werkzeugleisten."""
        self.edit.setReadOnly(True)
        for leiste in (getattr(self, "leiste1", None), getattr(self, "leiste2", None)):
            if leiste is not None:
                leiste.setEnabled(False)

    def set_html(self, text: str):
        self.edit.setHtml(text or "")
        self.edit.document().setModified(False)

    def ist_geaendert(self) -> bool:
        return self.edit.document().isModified()

    # ------------------------------------------------------------------
    # Zeichen und Absatz
    # ------------------------------------------------------------------
    def _zeichen(self, aendern):
        fmt = QTextCharFormat()
        aendern(fmt)
        cursor = self.edit.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        self.edit.mergeCurrentCharFormat(fmt)
        self.edit.setFocus()

    def fett(self):
        self._zeichen(lambda f: f.setFontWeight(QFont.Bold if self.act_fett.isChecked() else QFont.Normal))

    def kursiv(self):
        self._zeichen(lambda f: f.setFontItalic(self.act_kursiv.isChecked()))

    def unterstrichen(self):
        self._zeichen(lambda f: f.setFontUnderline(self.act_unter.isChecked()))

    def farbe(self, farbe: QColor | None = None):
        farbe = farbe if isinstance(farbe, QColor) else QColorDialog.getColor(self.edit.textColor(), self, "Schriftfarbe")
        if farbe.isValid():
            self._zeichen(lambda f: f.setForeground(farbe))

    def ausrichten(self, ausrichtung):
        self.edit.setAlignment(ausrichtung)

    def absatzformat(self, ebene: int):
        """0: Text, 1–3: Überschrift (Größe und Fett wie im Satz)."""
        cursor = self.edit.textCursor()
        cursor.beginEditBlock()
        bf = QTextBlockFormat()
        bf.setHeadingLevel(ebene)
        cursor.mergeBlockFormat(bf)
        cf = QTextCharFormat()
        cf.setFontWeight(QFont.Bold if ebene else QFont.Normal)
        cf.setProperty(QTextCharFormat.FontSizeAdjustment, {0: 0, 1: 3, 2: 2, 3: 1}[ebene])
        cursor.select(QTextCursor.BlockUnderCursor)
        cursor.mergeCharFormat(cf)
        cursor.endEditBlock()
        self.edit.mergeCurrentCharFormat(cf)

    def liste(self, stil):
        cursor = self.edit.textCursor()
        liste = cursor.currentList()
        if liste is not None and liste.format().style() == stil:
            liste.remove(cursor.block())
            cursor.setBlockFormat(QTextBlockFormat())
            return
        fmt = QTextListFormat()
        fmt.setStyle(stil)
        cursor.createList(fmt)

    def einzug(self, schritt: int):
        cursor = self.edit.textCursor()
        bf = cursor.blockFormat()
        bf.setIndent(max(0, bf.indent() + schritt))
        cursor.setBlockFormat(bf)

    def seitenumbruch(self):
        cursor = self.edit.textCursor()
        bf = cursor.blockFormat()
        bf.setPageBreakPolicy(QTextBlockFormat.PageBreak_AlwaysBefore)
        cursor.setBlockFormat(bf)

    def _format_zeigen(self, fmt: QTextCharFormat):
        for w, wert in ((self.act_fett, fmt.fontWeight() >= QFont.Bold), (self.act_kursiv, fmt.fontItalic()),
                        (self.act_unter, fmt.fontUnderline())):
            w.setChecked(bool(wert))
        if fmt.fontFamily():
            self.cb_schrift.blockSignals(True)
            self.cb_schrift.setCurrentFont(QFont(fmt.fontFamily()))
            self.cb_schrift.blockSignals(False)
        groesse = fmt.fontPointSize() if fmt.fontPointSize() > 0 else self.edit.document().defaultFont().pointSizeF()
        if groesse > 0:
            self.sp_groesse.blockSignals(True)
            self.sp_groesse.setValue(groesse)
            self.sp_groesse.blockSignals(False)

    def _absatz_zeigen(self):
        ausrichtung = int(self.edit.alignment() & Qt.AlignHorizontal_Mask)
        idx = self.cb_ausrichtung.findData(ausrichtung)
        self.cb_ausrichtung.setCurrentIndex(max(0, idx))
        self.cb_absatz.setCurrentIndex(max(0, self.cb_absatz.findData(self.edit.textCursor().blockFormat().headingLevel())))

    # ------------------------------------------------------------------
    # Einfügen
    # ------------------------------------------------------------------
    def platzhalter_einfuegen(self, schluessel: str):
        self.edit.textCursor().insertText(f"«{schluessel}»")
        self.edit.setFocus()

    def anzeige_werte(self) -> tuple[dict | None, str]:
        """Werte zur Anzeige (Platzhalter-Fenster, Tooltip) und Spaltentitel."""
        if self.werte_quelle:
            try:
                return self.werte_quelle() or {}, "Wert im Vertrag"
            except Exception:  # noqa: BLE001 – Anzeige darf das Bearbeiten nicht stören
                return {}, "Wert im Vertrag"
        if self.beispiel_werte is not None:
            return self.beispiel_werte, "Beispiel"
        return None, "Wert"

    def platzhalter_fenster(self) -> PlatzhalterFenster:
        """Fenster mit allen Platzhaltern öffnen (bzw. nach vorn holen)."""
        if self._fenster is None:
            self._fenster = PlatzhalterFenster(self)
        else:
            self._fenster.aktualisieren()
        self._fenster.show()
        self._fenster.raise_()
        self._fenster.activateWindow()
        self._fenster.ed_suche.setFocus()
        return self._fenster

    def tabelle_einfuegen(self, zeilen: int | None = None, spalten: int | None = None):
        if not isinstance(zeilen, int) or isinstance(zeilen, bool) or not isinstance(spalten, int):
            dlg = QDialog(self)
            dlg.setWindowTitle("Tabelle einfügen")
            form = QFormLayout(dlg)
            sp_z, sp_s = QSpinBox(), QSpinBox()
            sp_z.setRange(1, 100)
            sp_z.setValue(3)
            sp_s.setRange(1, 20)
            sp_s.setValue(3)
            form.addRow("Zeilen:", sp_z)
            form.addRow("Spalten:", sp_s)
            knoepfe = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            knoepfe.accepted.connect(dlg.accept)
            knoepfe.rejected.connect(dlg.reject)
            form.addRow(knoepfe)
            if dlg.exec_() != QDialog.Accepted:
                return None
            zeilen, spalten = sp_z.value(), sp_s.value()
        fmt = QTextTableFormat()
        fmt.setBorder(0.5)
        fmt.setCellPadding(3)
        fmt.setCellSpacing(0)
        fmt.setBorderStyle(QTextTableFormat.BorderStyle_Solid)
        return self.edit.textCursor().insertTable(zeilen, spalten, fmt)

    def bild_html_einfuegen(self, png: bytes, breite_mm: float | None = None):
        bild = QImage.fromData(png)
        if breite_mm is None and not bild.isNull():
            breite_mm = min(BILD_MAX_MM, bild.width() / 96 * 25.4)
        self.edit.textCursor().insertHtml(vs.bild_html(png, breite_mm=breite_mm))
        self.edit.setFocus()

    def bild_einfuegen(self, pfad: str | None = None) -> bool:
        if not isinstance(pfad, str):
            pfad, _ = QFileDialog.getOpenFileName(self, "Bild einfügen", "", "Bilder (*.png *.jpg *.jpeg *.gif *.bmp)")
            if not pfad:
                return False
        bild = QImage(pfad)
        if bild.isNull():
            QMessageBox.warning(self, "Bild einfügen", "Die Datei lässt sich nicht als Bild lesen.")
            return False
        self.bild_html_einfuegen(png_aus_bild(bild))
        return True

    def logo_einfuegen(self) -> bool:
        png = self.logo_quelle() if self.logo_quelle else None
        if not png:
            QMessageBox.information(self, "Logo", "In den Stammdaten (Seite „Lageplan“) ist kein Logo hinterlegt.")
            return False
        self.bild_html_einfuegen(png, breite_mm=40)
        return True

    def lageplan_einfuegen(self) -> bool:
        png = self.lageplan_quelle() if self.lageplan_quelle else None
        if not png:
            QMessageBox.information(self, "Lageplan", "Zu diesem Vertrag gibt es noch keinen Lageplan – bitte zuerst "
                                    "„Lageplan erzeugen“ (Tab Dokumente).")
            return False
        self.bild_html_einfuegen(png, breite_mm=BILD_MAX_MM)
        return True

    def platzhalter_unter_cursor(self) -> tuple[QTextCursor, str] | None:
        """Platzhalter «…» an der Cursorposition: (Cursor mit dem Platzhalter markiert, Schlüssel)."""
        cursor = self.edit.textCursor()
        block = cursor.block()
        pos = cursor.position() - block.position()
        for m in vs.PLATZHALTER_RE.finditer(block.text()):
            if m.start() <= pos <= m.end():
                c = QTextCursor(block)
                c.setPosition(block.position() + m.start())
                c.setPosition(block.position() + m.end(), QTextCursor.KeepAnchor)
                return c, f"{m.group(1)}.{m.group(2)}"
        return None

    def platzhalter_durch_wert(self) -> bool:
        """Platzhalter an der Cursorposition durch seinen aktuellen Wert ersetzen (danach normaler Text)."""
        treffer = self.platzhalter_unter_cursor()
        if not treffer or not self.werte_quelle:
            return False
        cursor, schluessel = treffer
        if schluessel.startswith(("Bild.", "Seite.")) or schluessel == "Flurstücke.Tabelle":
            QMessageBox.information(self, "Platzhalter", f"«{schluessel}» lässt sich nicht in Text umwandeln.")
            return False
        wert = self.werte_quelle().get(schluessel)
        if wert in (None, ""):
            QMessageBox.information(self, "Platzhalter", f"Für «{schluessel}» gibt es im Vertrag keinen Wert.")
            return False
        cursor.insertText(str(wert))
        return True

    def _bild_unter_cursor(self) -> QTextCursor | None:
        cursor = self.edit.textCursor()
        for c in (cursor, QTextCursor(cursor)):
            fmt = c.charFormat()
            if fmt.isImageFormat():
                return c
        c = QTextCursor(cursor)
        c.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)
        return c if c.charFormat().isImageFormat() else None

    def bildgroesse(self, breite_mm: float | None = None) -> bool:
        cursor = self._bild_unter_cursor()
        if cursor is None:
            return False
        fmt = QTextImageFormat(cursor.charFormat().toImageFormat())
        bild = self.edit.document().resource(QTextDocument.ImageResource, __import__(
            "qgis.PyQt.QtCore", fromlist=["QUrl"]).QUrl(fmt.name()))
        if breite_mm is None or isinstance(breite_mm, bool):
            jetzt = (fmt.width() or (bild.width() if bild is not None else 100)) / 96 * 25.4
            breite_mm, ok = QInputDialog.getDouble(self, "Bildgröße", "Breite (mm):", round(jetzt, 1), 5, 180, 1)
            if not ok:
                return False
        verhaeltnis = (bild.height() / bild.width()) if bild is not None and bild.width() else 0
        fmt.setWidth(breite_mm / 25.4 * 96)
        if verhaeltnis:
            fmt.setHeight(breite_mm / 25.4 * 96 * verhaeltnis)
        if not cursor.hasSelection():
            cursor.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)
        cursor.setCharFormat(fmt)
        return True

    def _kontextmenue(self, pos):
        menue = self.edit.createStandardContextMenu(pos)
        self.edit.setTextCursor(self.edit.cursorForPosition(pos))
        if self._bild_unter_cursor() is not None:
            menue.addSeparator()
            menue.addAction("Bildgröße …", lambda: self.bildgroesse())
        treffer = self.platzhalter_unter_cursor()
        if treffer and self.werte_quelle:
            menue.addSeparator()
            menue.addAction(f"«{treffer[1]}» durch den Wert ersetzen", lambda: self.platzhalter_durch_wert())
        menue.exec_(self.edit.viewport().mapToGlobal(pos))

    def suchen(self):
        if self._suchen is None:
            self._suchen = SuchenDialog(self)
        sel = self.edit.textCursor().selectedText()
        if sel:
            self._suchen.ed_suchen.setText(sel)
        self._suchen.show()
        self._suchen.raise_()
        return self._suchen


def QIcon_leer():
    from qgis.PyQt.QtGui import QIcon
    return QIcon()
