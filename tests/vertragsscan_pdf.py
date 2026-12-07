# -*- coding: utf-8 -*-
"""
Erzeugt Test-PDFs für den Vertragsscan (Issue #22) mit Qt:
- mit Textebene (wie ein am PC erstellter oder vom Scanner bereits erkannter Vertrag)
- als reiner Scan (Seitenbild ohne Textebene)
Optional mit „handschriftlicher“ Unterschrift über der Rollenbezeichnung (Pächter / Verpächter).
Erfordert eine laufende Q(gs)Application.
"""

from pathlib import Path

from qgis.PyQt.QtCore import QMarginsF, QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter, QPen

DPI_SCAN = 200
A4_MM = (210, 297)


def _zeichne(painter: QPainter, text: str, dpi: int, unterschriften: set[str]):
    mm = dpi / 25.4
    font = QFont("DejaVu Sans")
    font.setPixelSize(int(3.6 * mm))
    painter.setFont(font)
    painter.setPen(QColor("black"))
    zeilenhoehe = 5.4 * mm
    y = 20 * mm
    for zeile in text.splitlines():
        painter.drawText(QPointF(20 * mm, y), zeile)
        if "(Verpächter)" in zeile and "(Pächter)" in zeile:
            fm = painter.fontMetrics()
            spalten = {"verpaechter": zeile.index("(Verpächter)"), "paechter": zeile.index("(Pächter)")}
            for rolle, idx in spalten.items():
                if rolle in unterschriften:
                    x = 20 * mm + fm.horizontalAdvance(zeile[:idx])
                    _unterschrift(painter, QPointF(x + 2 * mm, y - 9 * mm), mm)
        y += zeilenhoehe


def _unterschrift(painter: QPainter, start: QPointF, mm: float):
    pfad = QPainterPath(start)
    x, y = start.x(), start.y()
    for i in range(1, 9):
        pfad.cubicTo(QPointF(x + (i - 0.6) * 4 * mm, y - 6 * mm), QPointF(x + (i - 0.3) * 4 * mm, y + 5 * mm),
                     QPointF(x + i * 4 * mm, y - (i % 3) * mm))
    painter.save()
    painter.setPen(QPen(QColor(20, 30, 120), 0.5 * mm, Qt.SolidLine, Qt.RoundCap))
    painter.drawPath(pfad)
    painter.restore()


def erzeuge_pdf(pfad: str | Path, seiten: list[str], als_scan: bool = False,
                unterschriften: set[str] = frozenset({"paechter", "verpaechter"})) -> Path:
    pfad = Path(pfad)
    writer = QPdfWriter(str(pfad))
    writer.setResolution(DPI_SCAN if als_scan else 300)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    painter = QPainter(writer)
    for i, text in enumerate(seiten):
        if i:
            writer.newPage()
        if als_scan:
            mm = DPI_SCAN / 25.4
            bild = QImage(int(A4_MM[0] * mm), int(A4_MM[1] * mm), QImage.Format_RGB32)
            bild.fill(QColor("white"))
            p = QPainter(bild)
            p.setRenderHint(QPainter.Antialiasing)
            _zeichne(p, text, DPI_SCAN, unterschriften)
            p.end()
            painter.drawImage(QRectF(0, 0, writer.width(), writer.height()), bild)
        else:
            _zeichne(painter, text, writer.resolution(), unterschriften)
    painter.end()
    return pfad
