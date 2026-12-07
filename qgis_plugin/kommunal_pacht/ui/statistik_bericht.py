# -*- coding: utf-8 -*-
"""
Statistik-Bericht als PDF (Issue #202, Teil 2): Kopf mit Logo und Name der Gemeinde, die Kennzahlen des Überblicks
und je gewählter Auswertung Diagramm, Tabelle und Summenzeile; Fußzeile mit „Seite x von y“.
Gesetzt wird wie im Vertragsgenerator mit QTextDocument (96 dpi Layout, 300 dpi PDF).

`BerichtDialog` wählt aus, was in den Bericht kommt.
"""

from datetime import datetime

from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, QMarginsF, QRectF, QSizeF, Qt
from qgis.PyQt.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from pachtkern import statistik as st
from ..core import vertragstext_satz as vs
from ..core.richtext import esc
from .diagramm import Diagramm
from .hilfe_fenster import hilfe_einbauen

#: Seitenränder des Berichts (A4 hoch) in mm
RAND_MM = {"links": 20.0, "rechts": 15.0, "oben": 15.0, "unten": 12.0, "fuss": 8.0}
LAYOUT = {"schrift": "Sans Serif", "schriftgroesse": 9.5}
#: So viele Tabellenzeilen je Auswertung druckt der Bericht (der Rest steht im Excel-/CSV-Export)
MAX_ZEILEN = 60
NUMERISCH = (st.ZAHL, st.HA, st.EURO, st.EURO_HA, st.PROZENT)
ROLLE_CODE = Qt.UserRole + 1
UEBERBLICK = "__ueberblick__"
#: Vorauswahl im Dialog
STANDARD = ["flaeche_nutzungsart", "pacht_nutzungsart", "vertraege_ende_jahr", "paechter_flaeche", "verlauf_vertraege"]


def _png(bild) -> bytes:
    puffer = QByteArray()
    io = QBuffer(puffer)
    io.open(QIODevice.WriteOnly)
    bild.save(io, "PNG")
    io.close()
    return bytes(puffer)


def diagramm_png(ergebnis: st.Ergebnis, breite: int = 1150, hoehe: int = 460) -> bytes | None:
    """Diagramm der Auswertung (Vorgabe der Auswertung) als PNG; None, wenn sie keines hat oder es leer wäre."""
    a = ergebnis.auswertung
    if not a.diagramm or not a.x or not a.y:
        return None
    labels, reihen = ergebnis.diagramm_daten()
    d = Diagramm()
    d.setzen(a.diagramm, labels, reihen, a.spalte(a.y[0]).typ)
    if d.leer():
        return None
    return _png(d.bild(breite, hoehe))


_esc = esc  # zentral (#449)


def _tabelle_html(ergebnis: st.Ergebnis, max_zeilen: int = MAX_ZEILEN) -> str:
    a = ergebnis.auswertung
    kopf = "".join(
        f'<th align="{"right" if s.typ in NUMERISCH else "left"}" bgcolor="#e8eef0">{_esc(s.titel)}</th>'
        for s in a.spalten)
    zeilen = []
    for i, z in enumerate(ergebnis.zeilen[:max_zeilen]):
        farbe = ' bgcolor="#f6f8f9"' if i % 2 else ""
        zeilen.append("<tr>" + "".join(
            f'<td align="{"right" if s.typ in NUMERISCH else "left"}"{farbe}>{_esc(st.wert_text(z.get(s.name), s.typ))}</td>'
            for s in a.spalten) + "</tr>")
    summen = ergebnis.summen()
    if summen:
        zellen = []
        for i, s in enumerate(a.spalten):
            text = st.wert_text(summen[s.name], s.typ) if s.name in summen else ("Summe" if i == 0 else "")
            zellen.append(f'<td align="{"right" if s.typ in NUMERISCH else "left"}" bgcolor="#e8eef0"><b>{_esc(text)}</b></td>')
        zeilen.append("<tr>" + "".join(zellen) + "</tr>")
    rest = len(ergebnis.zeilen) - max_zeilen
    hinweis = (f'<p style="color:#666; font-size:8pt;">… {rest} weitere Zeile(n) – vollständig im Excel- bzw. '
               "CSV-Export. Die Summe umfasst alle Zeilen.</p>") if rest > 0 else ""
    return (f'<table width="100%" cellspacing="0" cellpadding="3" style="font-size:8.5pt;"><tr>{kopf}</tr>'
            + "".join(zeilen) + f"</table>{hinweis}")


def _kennzahlen_html(kennzahlen: list[dict], vergleich=None, spalten: int = 4) -> str:
    tag, alt = vergleich or (None, {})
    zellen = []
    for k in kennzahlen:
        farbe = "#b03a2e" if k.get("warnung") else "#1b5e20"
        aenderung = st.aenderung_text(k, alt.get(k["code"]))
        zusatz = (f'<br><span style="color:#666; font-size:7.5pt;">{_esc(aenderung)} seit {tag:%d.%m.%Y}</span>'
                  if tag and aenderung else "")
        zellen.append(f'<td width="{100 // spalten}%" bgcolor="#f6f8f9"><span style="color:#546e7a; font-size:8pt;">'
                      f'{_esc(k["titel"])}</span><br><span style="font-size:13pt; color:{farbe};"><b>{_esc(k["text"])}'
                      f"</b></span>{zusatz}</td>")
    reihen = ["<tr>" + "".join(zellen[i:i + spalten]) + "</tr>" for i in range(0, len(zellen), spalten)]
    return '<table width="100%" cellspacing="4" cellpadding="6">' + "".join(reihen) + "</table>"


def bericht_html(ergebnisse: list[st.Ergebnis], kennzahlen: list[dict] | None = None, gemeinde: str = "",
                 logo_png: bytes | None = None, stand: datetime | None = None, vergleich=None, tabellen: bool = True,
                 diagramme: bool = True) -> str:
    """Rumpf des Berichts als HTML für QTextDocument. `kennzahlen` None lässt den Überblick weg."""
    stand = stand or datetime.now()
    logo = f'<td width="1%" valign="middle">{vs.bild_html(logo_png, hoehe_mm=16)}&nbsp;&nbsp;</td>' if logo_png else ""
    teile = [
        f'<table width="100%" cellspacing="0" cellpadding="0"><tr>{logo}<td valign="middle">'
        '<span style="font-size:17pt;"><b>Statistik der Pachtverwaltung</b></span><br>'
        f'<span style="font-size:10.5pt; color:#444;">{_esc(gemeinde)}{" · " if gemeinde else ""}'
        f"Stand {stand:%d.%m.%Y %H:%M}</span></td></tr></table><hr>"
    ]
    if kennzahlen is not None:
        teile.append('<h2 style="font-size:13pt;">Überblick</h2>' + _kennzahlen_html(kennzahlen, vergleich))
        for k in kennzahlen:
            if k.get("warnung") and k.get("hinweis"):
                teile.append(f'<p style="font-size:8.5pt; color:#444;"><b>{_esc(k["titel"])}:</b> {_esc(k["hinweis"])}</p>')
    for i, e in enumerate(ergebnisse):
        a = e.auswertung
        umbruch = " page-break-before:always;" if i else ""  # die erste folgt auf den Überblick
        teile.append(f'<h2 style="font-size:13pt;{umbruch}">{_esc(a.gruppe)}: {_esc(a.titel)}</h2>')
        if a.beschreibung:
            teile.append(f'<p style="color:#444;">{_esc(a.beschreibung)}</p>')
        if not e.zeilen:
            teile.append('<p style="color:#666;">Keine Daten für diese Auswertung.</p>')
            continue
        png = diagramm_png(e) if diagramme else None
        if png:
            teile.append(f"<p>{vs.bild_html(png, breite_mm=175, hoehe_mm=70)}</p>")
        if tabellen or not png:
            teile.append(_tabelle_html(e))
    return "".join(teile)


def bericht_pdf(rumpf_html: str, fuss: str = "Statistik der Pachtverwaltung") -> bytes:
    """PDF (A4 hoch) aus dem Rumpf; Fußzeile links `fuss`, rechts „Seite x von y“."""
    breite = vs._mm(210.0 - RAND_MM["links"] - RAND_MM["rechts"])
    hoehe = vs._mm(297.0 - RAND_MM["oben"] - RAND_MM["unten"] - RAND_MM["fuss"])
    stil = f"font-family:'{LAYOUT['schrift']}'; font-size:{LAYOUT['schriftgroesse']}pt;"
    rumpf = vs._dokument(f'<html><body style="{stil}">{rumpf_html}</body></html>', LAYOUT, breite)
    rumpf.setPageSize(QSizeF(breite, hoehe))
    seiten = max(1, rumpf.pageCount())

    puffer = QByteArray()
    io = QBuffer(puffer)
    io.open(QIODevice.WriteOnly)
    writer = QPdfWriter(io)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    writer.setResolution(300)
    writer.setCreator("Kommunale Pachtverwaltung")
    writer.setTitle(fuss)
    maler = QPainter(writer)
    faktor = writer.resolution() / vs.LAYOUT_DPI
    maler.scale(faktor, faktor)
    x0, y0 = vs._mm(RAND_MM["links"]), vs._mm(RAND_MM["oben"])
    for s in range(seiten):
        if s:
            writer.newPage()
        maler.save()
        maler.translate(x0, y0 - s * hoehe)
        rumpf.drawContents(maler, QRectF(0, s * hoehe, breite, hoehe))
        maler.restore()
        zeile = vs._dokument(
            f'<html><body style="{stil}"><table width="100%" style="font-size:8pt; color:#666;"><tr>'
            f'<td>{_esc(fuss)}</td><td align="right">Seite {s + 1} von {seiten}</td></tr></table></body></html>',
            LAYOUT, breite)
        maler.save()
        maler.translate(x0, y0 + hoehe + vs._mm(2))
        zeile.drawContents(maler, QRectF(0, 0, breite, vs._mm(RAND_MM["fuss"])))
        maler.restore()
    maler.end()
    io.close()
    return bytes(puffer)


class BerichtDialog(QDialog):
    """Auswahl für den PDF-Bericht: Überblick und Auswertungen (nach Gruppen), mit oder ohne Tabellen."""

    def __init__(self, auswertungen: list[st.Auswertung], vorauswahl: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Statistik-Bericht (PDF)")
        self.resize(460, 620)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Was soll in den Bericht? Jede weitere Auswertung beginnt auf einer neuen Seite."))
        self.baum = QTreeWidget()
        self.baum.setHeaderHidden(True)
        lay.addWidget(self.baum, 1)
        vorauswahl = STANDARD if vorauswahl is None else vorauswahl
        self.it_ueberblick = QTreeWidgetItem(self.baum, ["Überblick (Kennzahlen)"])
        self.it_ueberblick.setData(0, ROLLE_CODE, UEBERBLICK)
        self.it_ueberblick.setCheckState(0, Qt.Checked)
        self.eintraege: list[QTreeWidgetItem] = []
        for gruppe, liste in st.nach_gruppen(auswertungen):
            g = QTreeWidgetItem(self.baum, [gruppe])
            g.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            for a in liste:
                it = QTreeWidgetItem(g, [a.titel])
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
                it.setData(0, ROLLE_CODE, a.code)
                it.setCheckState(0, Qt.Checked if a.code in vorauswahl else Qt.Unchecked)
                it.setToolTip(0, a.beschreibung)
                self.eintraege.append(it)
        self.baum.expandAll()
        zeile = QHBoxLayout()
        btn_alle = QPushButton("Alle")
        btn_alle.clicked.connect(lambda _c=False: self.alle(True))
        btn_keine = QPushButton("Keine")
        btn_keine.clicked.connect(lambda _c=False: self.alle(False))
        for b in (btn_alle, btn_keine):
            b.setAutoDefault(False)
            zeile.addWidget(b)
        zeile.addStretch(1)
        lay.addLayout(zeile)
        self.chk_tabellen = QCheckBox("Tabellen mit ausgeben")
        self.chk_tabellen.setChecked(True)
        self.chk_tabellen.setToolTip(f"Ohne Haken nur die Diagramme. Lange Tabellen enden nach {MAX_ZEILEN} Zeilen.")
        lay.addWidget(self.chk_tabellen)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("PDF speichern …")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.baum.itemChanged.connect(lambda _i, _c: self._knoepfe())
        hilfe_einbauen(self, "statistik-bericht")
        self._knoepfe()

    def alle(self, an: bool):
        for it in self.eintraege:
            it.setCheckState(0, Qt.Checked if an else Qt.Unchecked)

    def ueberblick(self) -> bool:
        return self.it_ueberblick.checkState(0) == Qt.Checked

    def codes(self) -> list[str]:
        return [it.data(0, ROLLE_CODE) for it in self.eintraege if it.checkState(0) == Qt.Checked]

    def _knoepfe(self):
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(self.ueberblick() or bool(self.codes()))
