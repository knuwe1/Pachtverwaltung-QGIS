# -*- coding: utf-8 -*-
"""Vertragstext im QGIS-Plugin: Satz aus dem Kern (pachtkern.vertragstext_satz), PDF und ODT mit dem Qt-Satz.
Die Web-Anwendung setzt das PDF mit WeasyPrint (server/pachtserver/vertragstext.py)."""

import pachtkern.vertragstext_satz as _kern

from .richtext import sicheres_dokument

# alle Namen des Kern-Moduls, auch die mit Unterstrich (der Plugin-Code nutzt einzelne davon)
globals().update({_k: _v for _k, _v in vars(_kern).items() if not _k.startswith("__")})


def _dokument(html_text: str, lay: dict, breite: float) -> "QTextDocument":
    from qgis.PyQt.QtGui import QFont, QImage

    doc = sicheres_dokument()  # Vorlagen aus der Datenbank: nur eingebettete Bilder (#449)
    geraet = QImage(1, 1, QImage.Format_RGB32)  # feste 96 dpi, unabhängig vom Bildschirm
    geraet.setDotsPerMeterX(round(LAYOUT_DPI / 0.0254))
    geraet.setDotsPerMeterY(round(LAYOUT_DPI / 0.0254))
    doc.documentLayout().setPaintDevice(geraet)
    doc._geraet = geraet  # Referenz halten
    font = QFont(lay.get("schrift") or "Sans Serif")
    font.setPointSizeF(float(lay.get("schriftgroesse") or 10.5))
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    doc.setHtml(html_text)
    doc.setTextWidth(breite)
    return doc


def pdf(satz: Satz) -> bytes:
    """PDF (A4) mit Kopf- und Fußzeile je Seite, „Seite x von y“, Briefbogen-Kopf auf Seite 1."""
    from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, QMarginsF, QRectF, QSizeF
    from qgis.PyQt.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter

    lay = satz.layout
    breite_mm = 210.0 - lay["rand_links_mm"] - lay["rand_rechts_mm"]
    hoehe_mm = 297.0 - lay["rand_oben_mm"] - lay["rand_unten_mm"] - lay["kopf_hoehe_mm"] - lay["fuss_hoehe_mm"]
    breite, hoehe = _mm(breite_mm), _mm(hoehe_mm)
    stil = f"font-family:'{lay['schrift']}'; font-size:{lay['schriftgroesse']}pt;"
    rumpf_doc = _dokument(f'<html><body style="{stil}">{satz.rumpf_html}</body></html>', lay, breite)
    rumpf_doc.setPageSize(QSizeF(breite, hoehe))
    seiten = max(1, rumpf_doc.pageCount())

    puffer = QByteArray()
    io = QBuffer(puffer)
    io.open(QIODevice.WriteOnly)
    writer = QPdfWriter(io)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    writer.setResolution(300)
    writer.setCreator("Kommunale Pachtverwaltung")
    maler = QPainter(writer)
    faktor = writer.resolution() / LAYOUT_DPI
    maler.scale(faktor, faktor)
    x0 = _mm(lay["rand_links_mm"])
    y_kopf = _mm(lay["rand_oben_mm"])
    y_rumpf = y_kopf + _mm(lay["kopf_hoehe_mm"])
    y_fuss = y_rumpf + hoehe
    for s in range(seiten):
        if s:
            writer.newPage()
        kopf = lay.get("kopf_erste_seite_html") if s == 0 and lay.get("briefbogen") and lay.get(
            "kopf_erste_seite_html") else lay.get("kopf_html")
        for vorlage, y, h in ((kopf, y_kopf, _mm(lay["kopf_hoehe_mm"])), (lay.get("fuss_html"), y_fuss,
                                                                            _mm(lay["fuss_hoehe_mm"]))):
            if not vorlage:
                continue
            d = _dokument(f'<html><body style="{stil}">{ersetzen(vorlage, satz.werte, [], (s + 1, seiten))}'
                          "</body></html>", lay, breite)
            maler.save()
            maler.translate(x0, y)
            d.drawContents(maler, QRectF(0, 0, breite, h))
            maler.restore()
        maler.save()
        maler.translate(x0, y_rumpf - s * hoehe)
        rumpf_doc.drawContents(maler, QRectF(0, s * hoehe, breite, hoehe))
        maler.restore()
    maler.end()
    io.close()
    return bytes(puffer)


def odt(satz: Satz) -> bytes:
    """ODT des Rumpfs mit dem Kopf der ersten Seite (Kopf-/Fußzeilen je Seite übernimmt ODT nicht)."""
    from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice
    from qgis.PyQt.QtGui import QTextDocumentWriter

    lay = satz.layout
    doc = _dokument(html_dokument(satz), lay, _mm(210.0 - lay["rand_links_mm"] - lay["rand_rechts_mm"]))
    puffer = QByteArray()
    io = QBuffer(puffer)
    io.open(QIODevice.WriteOnly)
    if not QTextDocumentWriter(io, b"ODF").write(doc):
        raise RuntimeError("ODT konnte nicht erzeugt werden.")
    io.close()
    return bytes(puffer)
