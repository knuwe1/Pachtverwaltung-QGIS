# -*- coding: utf-8 -*-
"""
Hilfefenster (Issue #121): zeigt Abschnitte der Bedienungsanleitung mit Screenshots in einem eigenen, nicht
modalen Fenster. Es bleibt bei der Arbeit offen; Links im Text springen zu anderen Abschnitten.

Aufruf: `zeige_hilfe(parent, hilfe_id)` (Abschnitt mit Marker), `zeige_handbuch(parent)` (Inhaltsverzeichnis),
`zeige_neuigkeiten(parent)` (Changelog der installierten Version). Dialoge erhalten über
`hilfe_einbauen(dialog, hilfe_id)` einen Knopf „Hilfe“ und die Taste F1. Nach einem Update weist
`neuigkeiten_hinweis(bar, parent)` einmal je Version in der QGIS-Meldungsleiste auf „Was ist neu“ hin.
"""

import weakref

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QSettings, QTimer, QUrl, Qt
from qgis.PyQt.QtGui import QDesktopServices, QImage, QKeySequence, QTextCursor
from qgis.PyQt.QtWidgets import (
    QApplication,
    QBoxLayout,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QShortcut,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from qgis.core import Qgis
from qgis.gui import QgsMessageBarItem

from ..core import hilfe

TITEL = "Hilfe – Kommunale Pachtverwaltung"
S_VERSION_GESEHEN = "kommunal_pacht/hilfe/version_gesehen"


class HilfeFenster(QWidget):
    """Eigenes Fenster mit Zurück/Vor/Inhalt; Inhalt aus dem Handbuch (hilfe.HANDBUCH) bzw. dem Changelog."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(TITEL)
        self.resize(820, 760)
        self.basis = hilfe.hilfe_verzeichnis()
        self.bilder = hilfe.handbuch_verzeichnis()  # Bildpfade im Handbuch sind relativ dazu
        self._handbuch = self._lesen(hilfe.HANDBUCH)
        self._verlauf: list[tuple[str, str]] = []  # (art, schlüssel): art = marker | slug | inhalt | neu
        self._pos = -1

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        zeile = QHBoxLayout()
        self.btn_zurueck = QPushButton("◀ Zurück")
        self.btn_vor = QPushButton("Vor ▶")
        self.btn_inhalt = QPushButton("Inhalt")
        self.btn_inhalt.setToolTip("Inhaltsverzeichnis der Bedienungsanleitung")
        self.btn_zurueck.clicked.connect(lambda: self._gehe(-1))
        self.btn_vor.clicked.connect(lambda: self._gehe(1))
        self.btn_inhalt.clicked.connect(self.zeige_inhalt)
        for b in (self.btn_zurueck, self.btn_vor, self.btn_inhalt):
            zeile.addWidget(b)
        zeile.addStretch(1)
        lay.addLayout(zeile)
        self.text = QTextBrowser()
        self.text.setOpenLinks(False)
        self.text.anchorClicked.connect(self._link)
        if self.bilder:
            self.text.setSearchPaths([str(self.bilder)])
            self.text.document().setBaseUrl(QUrl.fromLocalFile(str(self.bilder) + "/"))
        lay.addWidget(self.text, 1)
        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)
        self._skalieren = QTimer(self)
        self._skalieren.setSingleShot(True)
        self._skalieren.setInterval(150)
        self._skalieren.timeout.connect(self._bilder_anpassen)
        self._knoepfe()

    # ------------------------------------------------------------------
    def _lesen(self, name: str) -> str:
        datei = self.basis / name if self.basis else None
        return datei.read_text(encoding="utf-8") if datei and datei.is_file() else ""

    def _inhalt_zu(self, art: str, schluessel: str) -> str | None:
        if art == "marker":
            return hilfe.abschnitt(self._handbuch, schluessel)
        if art == "slug":
            return hilfe.abschnitt_zu_slug(self._handbuch, schluessel)
        if art == "neu":
            return hilfe.neuigkeiten(self._lesen(hilfe.CHANGELOG), schluessel)
        # Inhalt: Verzeichnis der Abschnitte vor dem ganzen Handbuch
        return (hilfe.inhaltsverzeichnis(self._handbuch) + "\n" + self._handbuch) if self._handbuch else None

    def zeige(self, art: str, schluessel: str = "", verlauf: bool = True) -> bool:
        """Abschnitt anzeigen; False, wenn es ihn nicht gibt (Hinweis im Fenster)."""
        markdown = self._inhalt_zu(art, schluessel)
        if not markdown:
            self.lbl_status.setText("Dieser Hilfeabschnitt ist nicht vorhanden." if self._handbuch
                                    else "Die Bedienungsanleitung ist in dieser Installation nicht enthalten.")
            return False
        self.lbl_status.setText("")
        self.text.setMarkdown(markdown)
        self._bilder_anpassen()
        self.text.moveCursor(QTextCursor.Start)
        if verlauf:
            del self._verlauf[self._pos + 1:]
            self._verlauf.append((art, schluessel))
            self._pos = len(self._verlauf) - 1
        self._knoepfe()
        self.show()
        self.raise_()
        self.activateWindow()
        return True

    def zeige_inhalt(self):
        self.zeige("inhalt")

    def _gehe(self, schritt: int):
        neu = self._pos + schritt
        if 0 <= neu < len(self._verlauf):
            self._pos = neu
            self.zeige(*self._verlauf[neu], verlauf=False)

    def _knoepfe(self):
        self.btn_zurueck.setEnabled(self._pos > 0)
        self.btn_vor.setEnabled(0 <= self._pos < len(self._verlauf) - 1)

    def _link(self, url: QUrl):
        if url.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
        elif url.hasFragment() and not url.path():
            self.zeige("slug", url.fragment())
        else:
            self.lbl_status.setText(f"„{url.toString()}“ gehört zur Entwickler-Dokumentation im Repository und ist "
                                    "in der Hilfe nicht enthalten.")

    # ------------------------------------------------------------------
    def _bilder_anpassen(self):
        """Screenshots höchstens so breit wie das Fenster (nie vergrößern)."""
        if not self.bilder:
            return
        doc = self.text.document()
        max_b = max(200, self.text.viewport().width() - 24)
        cursor = QTextCursor(doc)
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                fmt = frag.charFormat()
                if fmt.isImageFormat():
                    bild_fmt = fmt.toImageFormat()
                    bild = QImage(str(self.bilder / QUrl(bild_fmt.name()).path()))
                    if not bild.isNull():
                        breite = min(max_b, bild.width())
                        bild_fmt.setWidth(breite)
                        bild_fmt.setHeight(breite * bild.height() / bild.width())
                        cursor.setPosition(frag.position())
                        cursor.setPosition(frag.position() + frag.length(), QTextCursor.KeepAnchor)
                        cursor.setCharFormat(bild_fmt)
                it += 1
            block = block.next()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._skalieren.start()


_fenster: HilfeFenster | None = None


def hilfe_fenster(parent=None) -> HilfeFenster:
    """Ein gemeinsames Hilfefenster je Sitzung."""
    global _fenster
    try:
        if _fenster is not None:
            _fenster.isVisible()  # wirft, wenn das Qt-Objekt schon gelöscht ist
            return _fenster
    except RuntimeError:
        pass
    _fenster = HilfeFenster(parent)
    return _fenster


def schliesse_hilfe():
    """Beim Entladen des Plugins: Hilfefenster schließen und den Hinweis „Was ist neu“ entfernen."""
    global _fenster
    hinweis_entfernen()
    try:
        if _fenster is not None:
            _fenster.close()
            _fenster.deleteLater()
    except RuntimeError:
        pass
    _fenster = None


def _hauptfenster(parent):
    """Oberstes Fenster über `parent`, aber nie ein (kurzlebiger) Dialog – sonst schlösse die Hilfe mit ihm."""
    while parent is not None and parent.parentWidget() is not None:
        parent = parent.parentWidget()
    return None if isinstance(parent, QDialog) else parent


def _aufhaengen(fenster: HilfeFenster, ausser=None) -> None:
    """
    Hilfefenster bedienbar halten: Ein modaler Dialog sperrt alle anderen Fenster außer seinen eigenen – auch die
    Hilfe am Hauptfenster (sie ließe sich nicht einmal schließen). Solange einer offen ist, hängt die Hilfe darum
    an ihm; schließt er, kommt sie zurück ans Hauptfenster und bleibt offen.
    """
    modal = QApplication.activeModalWidget()
    if modal is fenster or modal is ausser:
        modal = None
    ziel = modal if modal is not None else getattr(fenster, "hauptfenster", None)
    if fenster.parentWidget() is ziel:
        return
    geometrie, sichtbar = fenster.geometry(), fenster.isVisible()
    fenster.setParent(ziel, fenster.windowFlags())
    fenster.setGeometry(geometrie)
    if sichtbar:
        fenster.show()
    if isinstance(modal, QDialog):
        dialog_ref, fenster_ref = weakref.ref(modal), weakref.ref(fenster)

        def zurueck(*_):
            dialog, f = dialog_ref(), fenster_ref()
            if dialog is not None:
                try:
                    dialog.finished.disconnect(zurueck)
                except (TypeError, RuntimeError):
                    pass
            try:
                if f is not None and f.parentWidget() is dialog:
                    _aufhaengen(f, ausser=dialog)
            except RuntimeError:  # Fenster schon gelöscht
                pass

        modal.finished.connect(zurueck)


def _fenster_fuer(parent) -> HilfeFenster:
    basis = _hauptfenster(parent)
    fenster = hilfe_fenster(basis)
    if basis is not None or not hasattr(fenster, "hauptfenster"):
        fenster.hauptfenster = basis
    _aufhaengen(fenster)
    return fenster


def zeige_hilfe(parent, hilfe_id: str) -> bool:
    return _fenster_fuer(parent).zeige("marker", hilfe_id)


def hilfe_einbauen(dialog, hilfe_id: str) -> QPushButton:
    """
    Knopf „Hilfe“ (in der Knopfleiste des Dialogs, sonst unten rechts) und Taste F1 öffnen den Hilfeabschnitt.
    Der Dialog bleibt dabei offen; das Hilfefenster ist nicht modal.
    """
    # nur schwach auf den Dialog verweisen: eine Funktion am Knopf, die den Dialog festhält, bildet einen
    # Zyklus über Qt, den Python nicht freigibt – der Dialog lebte dann bis zum Programmende
    dialog_ref = weakref.ref(dialog)

    def oeffnen():
        zeige_hilfe(dialog_ref(), hilfe_id)

    knopf = None
    leisten = [b for b in dialog.findChildren(QDialogButtonBox) if b.window() is dialog]
    if leisten:
        knopf = leisten[-1].addButton(QDialogButtonBox.Help)
        knopf.setText("Hilfe")
    else:
        knopf = QPushButton("Hilfe")
        lay = dialog.layout()
        if isinstance(lay, QBoxLayout):
            zeile = QHBoxLayout()
            zeile.addStretch(1)
            zeile.addWidget(knopf)
            lay.addLayout(zeile)
        elif isinstance(lay, QGridLayout):
            lay.addWidget(knopf, lay.rowCount(), 0, 1, max(1, lay.columnCount()), Qt.AlignRight)
    knopf.setToolTip("Hilfe zu diesem Dialog (F1) – öffnet die Bedienungsanleitung an der passenden Stelle")
    knopf.setAutoDefault(False)
    knopf.setDefault(False)
    knopf.clicked.connect(oeffnen)
    kurz = QShortcut(QKeySequence(Qt.Key_F1), dialog)
    kurz.setContext(Qt.WindowShortcut)
    kurz.activated.connect(oeffnen)
    dialog.hilfe_knopf = knopf
    return knopf


def zeige_handbuch(parent=None) -> bool:
    return _fenster_fuer(parent).zeige("inhalt")


def zeige_neuigkeiten(parent=None) -> bool:
    return _fenster_fuer(parent).zeige("neu", hilfe.plugin_version())


def neuigkeiten_hinweis(bar, parent=None, version: str | None = None):
    """Einmal je installierter Version: Hinweis in der Meldungsleiste mit den Knöpfen „Was ist neu“ und „Handbuch“.

    Die gesehene Version steht in den QGIS-Einstellungen; der Hinweis erscheint auch bei der ersten Installation.
    Gibt das Meldungs-Element zurück oder None (schon gesehen, keine Version, keine Meldungsleiste).
    """
    version = hilfe.plugin_version() if version is None else version
    einstellungen = QSettings()
    vorher = str(einstellungen.value(S_VERSION_GESEHEN, "") or "")
    if not version or vorher == version or bar is None or not hasattr(bar, "pushItem"):
        return None
    einstellungen.setValue(S_VERSION_GESEHEN, version)

    basis = hilfe.hilfe_verzeichnis()
    changelog = (basis / hilfe.CHANGELOG) if basis else None
    hat_neues = bool(changelog and changelog.is_file()
                     and hilfe.neuigkeiten(changelog.read_text(encoding="utf-8"), version))
    text = (f"aktualisiert auf Version {version}." if vorher else f"Version {version} ist bereit.")
    hinweis_entfernen()
    knoepfe = QWidget()
    zeile = QHBoxLayout(knoepfe)
    zeile.setContentsMargins(0, 0, 0, 0)
    item = QgsMessageBarItem("Kommunale Pachtverwaltung", text, knoepfe, Qgis.Info, 0)
    knoepfe.setParent(item)  # sonst gibt Python das Widget am Funktionsende frei (Absturz)
    # Element, Leiste und Knopf-Funktionen modulweit festhalten: Hielte nur die Verbindung die Funktionen, gäbe
    # Python sie in QGIS frei, sobald der Aufrufer das Ergebnis verwirft – der Klick lief dann ins Leere (Absturz)
    _hinweis.update(bar=bar, item=item, parent=parent, slots=[])

    def knopf(beschriftung: str, art: str):
        slot = lambda: _hinweis_oeffnen(art)  # noqa: E731
        _hinweis["slots"].append(slot)
        b = QPushButton(beschriftung)
        b.clicked.connect(slot)
        zeile.addWidget(b)

    if hat_neues:
        knopf("Was ist neu …", "neu")
    knopf("Handbuch …", "handbuch")
    knoepfe.setToolTip("Beides finden Sie jederzeit im Menü Pachtverwaltung.")
    bar.pushItem(item)
    return item


#: der Hinweis „Was ist neu“ in der Meldungsleiste: bar, item, parent und die Knopf-Funktionen
_hinweis: dict = {}


def _hinweis_oeffnen(art: str):
    """Knopf im Hinweis: Hilfe öffnen; den Hinweis erst nach dem Klick entfernen (der Knopf gehört zu ihm)."""
    parent = _hinweis.get("parent")
    if art == "neu":
        zeige_neuigkeiten(parent)
    else:
        zeige_handbuch(parent)
    QTimer.singleShot(0, hinweis_entfernen)


def hinweis_entfernen():
    """Hinweis aus der Meldungsleiste nehmen (falls noch da) und die Verweise freigeben."""
    bar, item = _hinweis.get("bar"), _hinweis.get("item")
    _hinweis.clear()
    if bar is None or item is None:
        return
    try:
        if not sip.isdeleted(item) and not sip.isdeleted(bar) and item in bar.items():
            bar.popWidget(item)
    except RuntimeError:  # Qt-Objekt schon gelöscht
        pass
