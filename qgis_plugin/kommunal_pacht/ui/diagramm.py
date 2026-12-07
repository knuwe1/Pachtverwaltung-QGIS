# -*- coding: utf-8 -*-
"""
Diagramme der Statistik (Issue #202), selbst gezeichnet mit QPainter – ohne Zusatzbibliothek: Balken, Balken quer,
Kreis (Ring mit Legende) und Linie. Dieselbe Zeichenroutine dient der Anzeige (`Diagramm`-Widget) und dem Export als
Bild (`bild`), SVG (`svg_speichern`) bzw. im PDF-Bericht (`zeichnen` auf einen beliebigen QPainter).
"""

import math

from qgis.PyQt.QtCore import QPointF, QRectF, QSize, Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from qgis.PyQt.QtWidgets import QSizePolicy, QWidget

from pachtkern import statistik as st

#: Farben der Reihen bzw. Kreissegmente (gut unterscheidbar, auch im Druck)
FARBEN = ["#2e7d32", "#f39c12", "#2980b9", "#8e44ad", "#c0392b", "#16a085", "#7f8c8d", "#d35400", "#27ae60",
          "#34495e", "#e67e22", "#1abc9c", "#9b59b6", "#95a5a6", "#b7950b"]
ACHSE = QColor("#555555")
GITTER = QColor("#dddddd")
TEXT = QColor("#222222")


def schoene_schritte(maximum: float, ziel: int = 5) -> tuple[float, float]:
    """(Obergrenze, Schrittweite) für eine Achse von 0 bis mindestens `maximum` mit etwa `ziel` Schritten."""
    if maximum <= 0:
        return 1.0, 1.0
    roh = maximum / ziel
    potenz = 10 ** math.floor(math.log10(roh))
    schritt = next(f * potenz for f in (1, 2, 2.5, 5, 10) if f * potenz >= roh)
    return math.ceil(maximum / schritt) * schritt, schritt


def kurz(wert: float, typ: str) -> str:
    """Achsen- und Balkenbeschriftung: ohne unnötige Nachkommastellen, mit Einheit."""
    if typ == st.ZAHL:
        return st.zahl_text(wert, 0 if wert == int(wert) else 1)
    stellen = 0 if abs(wert) >= 100 or wert == int(wert) else (1 if abs(wert) >= 10 else 2)
    return st.zahl_text(wert, stellen) + (f" {st.EINHEIT[typ]}" if typ in st.EINHEIT else "")


class Diagramm(QWidget):
    """Zeigt ein Diagramm; `setzen()` übergibt Art, Beschriftungen und Reihen."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.art = st.OHNE
        self.labels: list[str] = []
        self.reihen: list[tuple[str, list[float]]] = []
        self.typ = st.ZAHL
        self.titel = ""
        self.farben: list[str] | None = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(180)

    def setzen(self, art: str, labels: list[str], reihen: list[tuple[str, list[float]]], typ: str = st.ZAHL,
               titel: str = "", farben: list[str] | None = None):
        """`farben`: eigene Farbe je Beschriftung (Kreissegment bzw. Balken bei einer Reihe), z. B. Kartenklassen."""
        self.art, self.labels, self.reihen, self.typ, self.titel = art, list(labels), list(reihen), typ, titel
        self.farben = list(farben) if farben else None
        self.update()

    def _farbe(self, i: int, j: int | None = None) -> QColor:
        """Farbe für Eintrag i (Kreis) bzw. Reihe j (Balken, Linie); eigene Farben gelten je Eintrag."""
        if self.farben and (j is None or len(self.reihen) == 1):
            return QColor(self.farben[i % len(self.farben)])
        return QColor(FARBEN[(i if j is None else j) % len(FARBEN)])

    def leer(self) -> bool:
        return not self.art or not self.labels or not self.reihen or not any(any(w) for _t, w in self.reihen)

    def sizeHint(self) -> QSize:
        return QSize(520, 300)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.white)
        self.zeichnen(p, QRectF(self.rect()))
        p.end()

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------
    def bild(self, breite: int = 1200, hoehe: int = 700) -> QImage:
        img = QImage(breite, hoehe, QImage.Format_ARGB32)
        img.fill(Qt.white)
        p = QPainter(img)
        self.zeichnen(p, QRectF(0, 0, breite, hoehe), schrift_pt=max(9.0, breite / 110))
        p.end()
        return img

    def svg_speichern(self, pfad: str, breite: int = 900, hoehe: int = 520) -> None:
        from qgis.PyQt.QtSvg import QSvgGenerator

        gen = QSvgGenerator()
        gen.setFileName(pfad)
        gen.setSize(QSize(breite, hoehe))
        gen.setViewBox(QRectF(0, 0, breite, hoehe))
        gen.setTitle(self.titel or "Diagramm")
        p = QPainter(gen)
        self.zeichnen(p, QRectF(0, 0, breite, hoehe))
        p.end()

    # ------------------------------------------------------------------
    # Zeichnen
    # ------------------------------------------------------------------
    def zeichnen(self, p: QPainter, flaeche: QRectF, schrift_pt: float | None = None):
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        schrift = QFont(self.font())
        if schrift_pt:
            schrift.setPointSizeF(schrift_pt)
        p.setFont(schrift)
        fm = QFontMetricsF(schrift, p.device())
        rand = fm.height() * 0.6
        r = flaeche.adjusted(rand, rand, -rand, -rand)
        if self.titel:
            fett = QFont(schrift)
            fett.setBold(True)
            p.setFont(fett)
            p.setPen(TEXT)
            p.drawText(QRectF(r.left(), r.top(), r.width(), fm.height() * 1.3), Qt.AlignLeft | Qt.AlignVCenter, self.titel)
            p.setFont(schrift)
            r.setTop(r.top() + fm.height() * 1.6)
        if self.leer():
            p.setPen(QColor("#888888"))
            p.drawText(r, Qt.AlignCenter, "Keine Daten für ein Diagramm")
            p.restore()
            return
        if self.art != st.KREIS and len(self.reihen) > 1:
            r = self._legende_oben(p, fm, r)
        {st.BALKEN: self._balken, st.BALKEN_QUER: self._balken_quer, st.KREIS: self._kreis,
         st.LINIE: self._linie}.get(self.art, self._balken)(p, fm, r)
        p.restore()

    def _legende_oben(self, p, fm, r: QRectF) -> QRectF:
        x, y, h = r.left(), r.top(), fm.height()
        for i, (titel, _w) in enumerate(self.reihen):
            b = fm.horizontalAdvance(titel) + h * 1.8
            if x + b > r.right() and x > r.left():
                x, y = r.left(), y + h * 1.4
            p.fillRect(QRectF(x, y + h * 0.15, h * 0.7, h * 0.7), QColor(FARBEN[i % len(FARBEN)]))
            p.setPen(TEXT)
            p.drawText(QRectF(x + h, y, b, h), Qt.AlignLeft | Qt.AlignVCenter, titel)
            x += b
        return QRectF(r.left(), y + h * 1.6, r.width(), r.bottom() - y - h * 1.6)

    def _maximum(self) -> float:
        return max((max(w) for _t, w in self.reihen if w), default=0.0)

    def _achse_y(self, p, fm, r: QRectF, oben: float, schritt: float) -> QRectF:
        """Gitter und Beschriftung der Werteachse (links); liefert die Zeichenfläche."""
        breite = max(fm.horizontalAdvance(kurz(oben, self.typ)), fm.horizontalAdvance(kurz(schritt, self.typ))) + 8
        f = QRectF(r.left() + breite, r.top() + fm.height() * 0.6, r.width() - breite, r.height())
        n = max(1, round(oben / schritt))
        for i in range(n + 1):
            y = f.bottom() - f.height() * i / n
            p.setPen(QPen(GITTER if i else ACHSE, 1))
            p.drawLine(QPointF(f.left(), y), QPointF(f.right(), y))
            p.setPen(TEXT)
            p.drawText(QRectF(r.left(), y - fm.height() / 2, breite - 6, fm.height()), Qt.AlignRight | Qt.AlignVCenter,
                       kurz(schritt * i, self.typ))
        return f

    def _labels_x(self, p, fm, f: QRectF, schraeg: bool, hoehe: float):
        n = len(self.labels)
        platz = f.width() / n
        p.setPen(TEXT)
        for i, text in enumerate(self.labels):
            mitte = f.left() + platz * (i + 0.5)
            if schraeg:
                p.save()
                p.translate(mitte + fm.height() * 0.3, f.bottom() + 6)
                p.rotate(-38)
                t = fm.elidedText(text, Qt.ElideRight, hoehe * 1.25)
                p.drawText(QRectF(-hoehe * 1.25, 0, hoehe * 1.25, fm.height()), Qt.AlignRight | Qt.AlignVCenter, t)
                p.restore()
            else:
                t = fm.elidedText(text, Qt.ElideRight, platz - 4)
                p.drawText(QRectF(mitte - platz / 2, f.bottom() + 4, platz, fm.height()), Qt.AlignCenter, t)

    def _x_raum(self, fm, r: QRectF) -> tuple[bool, float]:
        """Brauchen die Beschriftungen der x-Achse Schrägstellung – und wie viel Höhe?"""
        n = len(self.labels)
        breiteste = max((fm.horizontalAdvance(t) for t in self.labels), default=0)
        schraeg = breiteste > (r.width() - 60) / max(1, n) - 4
        hoehe = min(breiteste, r.height() * 0.3) * 0.75 + fm.height() if schraeg else fm.height() * 1.4
        return schraeg, hoehe

    def _balken(self, p, fm, r: QRectF):
        schraeg, unten = self._x_raum(fm, r)
        oben, schritt = schoene_schritte(self._maximum())
        f = self._achse_y(p, fm, QRectF(r.left(), r.top(), r.width(), r.height() - unten - fm.height() * 0.6), oben, schritt)
        n, k = len(self.labels), len(self.reihen)
        platz = f.width() / n
        breite = min(platz * 0.75 / k, 70.0)
        for i in range(n):
            x0 = f.left() + platz * (i + 0.5) - breite * k / 2
            for j, (_t, werte) in enumerate(self.reihen):
                h = f.height() * werte[i] / oben if oben else 0
                balken = QRectF(x0 + breite * j, f.bottom() - h, breite - (1 if k > 1 else 0), h)
                p.fillRect(balken, self._farbe(i, j))
                text = kurz(werte[i], self.typ)
                if werte[i] and fm.horizontalAdvance(text) <= breite * (1.6 if k == 1 else 1.0):
                    p.setPen(TEXT)
                    p.drawText(QRectF(balken.center().x() - breite, balken.top() - fm.height(), breite * 2, fm.height()),
                               Qt.AlignCenter, text)
        self._labels_x(p, fm, f, schraeg, unten)

    def _balken_quer(self, p, fm, r: QRectF):
        k = len(self.reihen)
        # nur so viele Zeilen, wie ohne Überlappung Platz haben (die größten stehen oben)
        n = min(len(self.labels), max(1, int(r.height() / (fm.height() * 1.2 * max(1.0, k * 0.8)))))
        links = min(max(fm.horizontalAdvance(t) for t in self.labels[:n]) + 10, r.width() * 0.42)
        wert_breite = max(fm.horizontalAdvance(kurz(w, self.typ)) for _t, werte in self.reihen for w in werte) + 10
        f = QRectF(r.left() + links, r.top(), r.width() - links - wert_breite, r.height())
        oben = self._maximum() or 1.0
        zeile = min(f.height() / n, fm.height() * 2.6 * max(1, k * 0.7))
        hoehe = min(zeile * 0.72 / k, fm.height() * 1.5)
        p.setPen(QPen(ACHSE, 1))
        p.drawLine(QPointF(f.left(), f.top()), QPointF(f.left(), f.top() + zeile * n))
        for i, text in enumerate(self.labels[:n]):
            y0 = f.top() + zeile * i + (zeile - hoehe * k) / 2
            p.setPen(TEXT)
            p.drawText(QRectF(r.left(), f.top() + zeile * i, links - 8, zeile), Qt.AlignRight | Qt.AlignVCenter,
                       fm.elidedText(text, Qt.ElideRight, links - 10))
            for j, (_t, werte) in enumerate(self.reihen):
                b = f.width() * werte[i] / oben
                p.fillRect(QRectF(f.left(), y0 + hoehe * j, b, hoehe - (1 if k > 1 else 0)), self._farbe(i, j))
                p.setPen(TEXT)
                p.drawText(QRectF(f.left() + b + 5, y0 + hoehe * j, wert_breite, hoehe), Qt.AlignLeft | Qt.AlignVCenter,
                           kurz(werte[i], self.typ))

    def _kreis(self, p, fm, r: QRectF):
        werte = [max(0.0, w) for w in self.reihen[0][1]]
        summe = sum(werte) or 1.0
        h = fm.height() * 1.45
        bedarf = (max(fm.horizontalAdvance(t) for t in self.labels)
                  + fm.horizontalAdvance("  " + kurz(max(werte), self.typ) + "   100,0 %") + fm.height() * 1.8)
        legende_b = min(r.width() * 0.58, bedarf)
        neben = r.width() - legende_b - 16 >= min(r.height(), 100)  # Legende rechts, sonst darunter
        if neben:
            d = min(r.width() - legende_b - 16, r.height())
            kreis = QRectF(r.left() + 4, r.top() + (r.height() - d) / 2, d, d)
        else:
            legende_h = min(h * len(werte), r.height() * 0.45)
            d = max(40.0, min(r.width(), r.height() - legende_h - 8))
            kreis = QRectF(r.left() + (r.width() - d) / 2, r.top(), d, d)
        winkel = 90.0
        for i, w in enumerate(werte):
            spanne = -360.0 * w / summe
            pfad = QPainterPath()
            pfad.moveTo(kreis.center())
            pfad.arcTo(kreis, winkel, spanne)
            pfad.closeSubpath()
            p.setPen(QPen(Qt.white, 1.5))
            p.setBrush(self._farbe(i))
            p.drawPath(pfad)
            winkel += spanne
        p.setBrush(Qt.white)
        p.setPen(Qt.NoPen)
        innen = d * 0.5
        p.drawEllipse(QRectF(kreis.center().x() - innen / 2, kreis.center().y() - innen / 2, innen, innen))
        fett = QFont(p.font())
        fett.setBold(True)
        p.setFont(fett)
        p.setPen(TEXT)
        gesamt = kurz(sum(werte), self.typ)
        if QFontMetricsF(fett, p.device()).horizontalAdvance(gesamt) <= innen * 0.92:  # sonst steht sie in der Tabelle
            p.drawText(QRectF(kreis.center().x() - innen / 2, kreis.center().y() - fm.height(), innen, fm.height() * 2),
                       Qt.AlignCenter, gesamt)
        fett.setBold(False)
        p.setFont(fett)
        # Legende rechts neben (bzw. unter) dem Kreis
        if neben:
            x = kreis.right() + 16
            y = max(r.top(), r.top() + (r.height() - h * len(werte)) / 2)
            breite = r.right() - x
        else:
            x, y, breite = r.left(), kreis.bottom() + 8, r.width()
        for i, (text, w) in enumerate(zip(self.labels, werte)):
            if y + h > r.bottom() + 1:
                break
            p.fillRect(QRectF(x, y + h * 0.2, fm.height() * 0.75, fm.height() * 0.75), self._farbe(i))
            rechts = f"{kurz(w, self.typ)}   {st.zahl_text(100.0 * w / summe, 1)} %"
            rb = fm.horizontalAdvance(rechts)
            p.setPen(TEXT)
            p.drawText(QRectF(x + fm.height() * 1.1, y, breite - fm.height() * 1.1 - rb - 8, h),
                       Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(text, Qt.ElideRight, breite - fm.height() * 1.1 - rb - 8))
            p.drawText(QRectF(x + breite - rb, y, rb, h), Qt.AlignRight | Qt.AlignVCenter, rechts)
            y += h

    def _linie(self, p, fm, r: QRectF):
        schraeg, unten = self._x_raum(fm, r)
        oben, schritt = schoene_schritte(self._maximum())
        f = self._achse_y(p, fm, QRectF(r.left(), r.top(), r.width(), r.height() - unten - fm.height() * 0.6), oben, schritt)
        n = len(self.labels)
        platz = f.width() / n
        for j, (_t, werte) in enumerate(self.reihen):
            farbe = QColor(FARBEN[j % len(FARBEN)])
            punkte = [QPointF(f.left() + platz * (i + 0.5), f.bottom() - (f.height() * w / oben if oben else 0))
                      for i, w in enumerate(werte)]
            p.setPen(QPen(farbe, 2.2))
            for a, b in zip(punkte, punkte[1:]):
                p.drawLine(a, b)
            p.setBrush(farbe)
            for pt in punkte:
                p.drawEllipse(pt, 3.2, 3.2)
        # bei vielen Punkten nur jede k-te Beschriftung
        if not schraeg or n <= 14:
            self._labels_x(p, fm, f, schraeg, unten)
        else:
            alle, k = self.labels, math.ceil(n / 12)
            self.labels = [t if i % k == 0 else "" for i, t in enumerate(alle)]
            self._labels_x(p, fm, f, schraeg, unten)
            self.labels = alle
