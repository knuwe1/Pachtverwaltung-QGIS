# -*- coding: utf-8 -*-
"""
Kartenwerkzeug „Flurstück aufteilen“ (Issue #135): beliebig viele Schnittlinien über das ganze Flurstück; die
entstehenden Teile werden laufend angezeigt (core/teilflaeche_geometrie.py: teile_aus_linien).

Bedienung:
- Linksklick setzt einen Punkt (rastet an Flurstücken, Teilflächen und Pachtflächen ein). Rechtsklick oder Enter
  beendet die Linie; endet sie nahe ihrem Anfang, wird sie geschlossen (Ausschnitt).
- Ohne begonnene Linie: Punkt ziehen, Strg+Klick auf eine Linie fügt einen Punkt ein, Umschalt+Klick löscht
  einen Punkt (bleibt nur einer, die ganze Linie). Rücktaste nimmt den letzten Punkt zurück, ohne begonnene
  Linie die letzte Linie.
- Rechtsklick oder Enter ohne begonnene Linie übernimmt alle Linien; Esc bricht ab.
- Zoomen und Verschieben, ohne das Zeichnen zu unterbrechen: Mausrad, mittlere Maustaste bzw. Leertaste gedrückt
  halten, Pfeiltasten. Ein anderes Kartenwerkzeug (z. B. Verschieben/Zoomen aus der QGIS-Werkzeugleiste) pausiert
  das Zeichnen nur: Linien – auch eine begonnene – bleiben stehen; „Weiterzeichnen“ in der Meldungsleiste setzt fort.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QHBoxLayout, QPushButton, QWidget
from qgis.core import Qgis, QgsGeometry, QgsPointXY, QgsSnappingConfig, QgsTolerance, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsMessageBarItem, QgsRubberBand, QgsVertexMarker

from ..core import teilflaeche_geometrie as tg
from .teilflaeche_werkzeug import FANG_PX, FARBE_LINIE, FARBE_TEIL_RAND, ZeichenSitzung

#: Füllfarben der Teile (abwechselnd), damit benachbarte Teile unterscheidbar sind
FARBEN_TEILE = [QColor(243, 156, 18, 70), QColor(52, 152, 219, 60), QColor(46, 204, 113, 60), QColor(155, 89, 182, 60)]


class LinienMapTool(QgsMapTool):
    """Zeichnet Schnittlinien; Ergebnis über ``on_fertig(linien)`` (Listen von QgsPointXY), Abbruch über ``on_abbruch()``."""

    def __init__(self, canvas, flurstueck: QgsGeometry, on_fertig, on_abbruch, on_status=None, einrasten: bool = True,
                 linien: list[list[QgsPointXY]] | None = None, kanten: list[QgsGeometry] | None = None,
                 on_pause=None):
        super().__init__(canvas)
        #: Werkzeugwechsel pausiert nur (Linien bleiben), wenn gesetzt; sonst Abbruch
        self.on_pause = on_pause
        self.pausiert = False
        self.canvas = canvas
        self.flurstueck = flurstueck
        self.kanten = [k for k in kanten or [] if k is not None and not k.isEmpty()]
        self.on_fertig = on_fertig
        self.on_abbruch = on_abbruch
        self.on_status = on_status or (lambda text: None)
        self.einrasten = einrasten
        self.linien: list[list[QgsPointXY]] = [[QgsPointXY(p) for p in linie] for linie in linien or []]
        self.aktuell: list[QgsPointXY] = []
        self.teile: list[QgsGeometry] = []
        self.wird_gewechselt = False
        self._beendet = False
        self._aufgeraeumt = False
        self._ziehen: tuple[int, int] | None = None
        self._maus = None
        self._snap_config_vorher = None

        self.band_linien = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry)
        self.band_linien.setStrokeColor(FARBE_LINIE)
        self.band_linien.setWidth(3)
        self.band_aktuell = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry)
        self.band_aktuell.setStrokeColor(FARBE_LINIE)
        self.band_aktuell.setLineStyle(Qt.DashLine)
        self.band_aktuell.setWidth(2)
        self.teil_baender: list[QgsRubberBand] = []
        self.marker: list[QgsVertexMarker] = []
        self.snap_marker = QgsVertexMarker(canvas)
        self.snap_marker.setIconType(QgsVertexMarker.ICON_BOX)
        self.snap_marker.setColor(QColor(255, 0, 255))
        self.snap_marker.setPenWidth(2)
        self.snap_marker.hide()
        self.setCursor(Qt.CrossCursor)

    # ------------------------------------------------------------------
    def activate(self):
        super().activate()
        self.pausiert = False
        utils = self.canvas.snappingUtils()
        self._snap_config_vorher = QgsSnappingConfig(utils.config())
        cfg = QgsSnappingConfig(utils.config())
        cfg.setEnabled(self.einrasten)
        cfg.setMode(Qgis.SnappingMode.AllLayers)
        cfg.setTypeFlag(Qgis.SnappingTypes(Qgis.SnappingType.Vertex | Qgis.SnappingType.Segment))
        cfg.setTolerance(12.0)
        cfg.setUnits(QgsTolerance.Pixels)
        utils.setConfig(cfg)
        self._aktualisieren()

    def deactivate(self):
        if not self._beendet and self.on_pause is not None:
            # anderes Kartenwerkzeug (z. B. Verschieben/Zoomen): pausieren – Linien und Darstellung bleiben
            self.pausiert = True
            self._maus = None
            self._fang_aus()
            self._aktualisieren(nur_linie=True)
            super().deactivate()
            self.on_pause()
            return
        if not self._beendet:
            self.wird_gewechselt = True
            self.abbrechen()
        self._aufraeumen()
        super().deactivate()

    def _fang_aus(self):
        """Einrast-Einstellung zurückgeben und Fangmarke ausblenden (beim Pausieren und Aufräumen)."""
        try:
            if self._snap_config_vorher is not None:
                self.canvas.snappingUtils().setConfig(self._snap_config_vorher)
            self.snap_marker.hide()
        except RuntimeError:
            pass
        self._snap_config_vorher = None

    def _aufraeumen(self):
        if self._aufgeraeumt:
            return
        self._aufgeraeumt = True
        try:
            if self._snap_config_vorher is not None:
                self.canvas.snappingUtils().setConfig(self._snap_config_vorher)
            scene = self.canvas.scene()
            for item in [self.band_linien, self.band_aktuell, self.snap_marker] + self.teil_baender + self.marker:
                if item.scene() is scene:
                    scene.removeItem(item)
        except RuntimeError:
            pass
        self._snap_config_vorher = None
        self.teil_baender, self.marker = [], []

    # ------------------------------------------------------------------
    # Logik (auch direkt testbar)
    # ------------------------------------------------------------------
    @property
    def zeichnet(self) -> bool:
        return bool(self.aktuell)

    def punkt_setzen(self, pt: QgsPointXY):
        self.aktuell.append(QgsPointXY(pt))
        self._aktualisieren()

    def letzten_punkt_zuruecknehmen(self):
        if self.aktuell:
            self.aktuell.pop()
        elif self.linien:
            self.linien.pop()
        self._aktualisieren()

    def linie_beenden(self) -> bool:
        """Begonnene Linie abschließen (mindestens zwei Punkte); nahe am Anfang endend wird sie geschlossen."""
        if len(self.aktuell) < 2:
            self.on_status("Eine Linie braucht mindestens zwei Punkte.")
            return False
        if len(self.aktuell) >= 3 and self.aktuell[0].distance(self.aktuell[-1]) <= self._fang_m():
            self.aktuell[-1] = QgsPointXY(self.aktuell[0])
        self.linien.append(self.aktuell)
        self.aktuell = []
        self._maus = None
        self._aktualisieren()
        return True

    def punkt_verschieben(self, linie: int, index: int, pt: QgsPointXY):
        self.linien[linie][index] = QgsPointXY(pt)
        self._aktualisieren()

    def punkt_einfuegen(self, linie: int, nach_index: int, pt: QgsPointXY):
        self.linien[linie].insert(nach_index + 1, QgsPointXY(pt))
        self._aktualisieren()

    def punkt_loeschen(self, linie: int, index: int):
        del self.linien[linie][index]
        if len(self.linien[linie]) < 2:
            del self.linien[linie]
        self._aktualisieren()

    def linie_loeschen(self, linie: int):
        del self.linien[linie]
        self._aktualisieren()

    def uebernehmen(self) -> bool:
        if self.aktuell:
            self.linie_beenden()
            return False
        self._berechnen()
        if len(self.teile) < 2:
            self.on_status("Noch kein Teil: Bitte mindestens eine Linie ganz durch das Flurstück ziehen "
                           "(Rechtsklick/Enter beendet die Linie).")
            return False
        self._beendet = True
        if self.pausiert:
            self._aufraeumen()  # kein deactivate mehr: Darstellung selbst entfernen
        self.on_fertig([list(linie) for linie in self.linien])
        return True

    def abbrechen(self):
        if self._beendet:
            return
        self._beendet = True
        if self.pausiert:
            self._aufraeumen()
        self.on_abbruch()

    def _berechnen(self):
        try:
            self.teile = tg.teile_aus_linien(self.flurstueck, self.linien, self.kanten)
        except Exception:  # noqa: BLE001 – ungültige Zwischenstände beim Ziehen
            self.teile = []

    # ------------------------------------------------------------------
    # Darstellung
    # ------------------------------------------------------------------
    def _aktualisieren(self, nur_linie: bool = False):
        punkte = list(self.aktuell)
        if punkte and self._maus is not None:
            punkte.append(self._maus)
        self.band_aktuell.reset(QgsWkbTypes.LineGeometry)
        for pt in punkte:
            self.band_aktuell.addPoint(pt, False)
        self.band_aktuell.updatePosition()
        self.band_aktuell.update()
        if nur_linie:
            return

        self.band_linien.reset(QgsWkbTypes.LineGeometry)
        for linie in self.linien:
            self.band_linien.addGeometry(QgsGeometry.fromPolylineXY(linie), None)
        for m in self.marker:
            self.canvas.scene().removeItem(m)
        self.marker = []
        for linie in self.linien + ([self.aktuell] if self.aktuell else []):
            for pt in linie:
                m = QgsVertexMarker(self.canvas)
                m.setCenter(pt)
                m.setIconType(QgsVertexMarker.ICON_CIRCLE)
                m.setColor(FARBE_LINIE)
                m.setIconSize(8)
                m.setPenWidth(2)
                self.marker.append(m)

        for b in self.teil_baender:
            self.canvas.scene().removeItem(b)
        self.teil_baender = []
        self._berechnen()
        if len(self.teile) >= 2:
            for i, teil in enumerate(self.teile):
                band = QgsRubberBand(self.canvas, QgsWkbTypes.PolygonGeometry)
                band.setToGeometry(teil, None)
                band.setFillColor(FARBEN_TEILE[i % len(FARBEN_TEILE)])
                band.setStrokeColor(FARBE_TEIL_RAND)
                band.setLineStyle(Qt.DashLine)
                band.setWidth(1)
                self.teil_baender.append(band)
        self._status()

    NAVIGATION = "Mausrad: zoomen · mittlere Maustaste/Leertaste: verschieben"

    def _status(self):
        if self.aktuell:
            self.on_status(f"Linie mit {len(self.aktuell)} Punkt(en): weiter klicken · Rücktaste: Punkt zurück · "
                           f"Rechtsklick/Enter: Linie beenden · {self.NAVIGATION} · Esc: abbrechen")
            return
        n = len(self.teile) if len(self.teile) >= 2 else 0
        self.on_status(f"{len(self.linien)} Linie(n), {n} Teile. Klick: neue Linie beginnen · Punkte ziehen · "
                       "Strg+Klick: Punkt einfügen · Umschalt+Klick: Punkt löschen · Rücktaste: letzte Linie zurück · "
                       f"Rechtsklick/Enter: übernehmen · {self.NAVIGATION} · Esc: abbrechen")

    # ------------------------------------------------------------------
    # Ereignisse
    # ------------------------------------------------------------------
    def _kartenpunkt(self, event) -> QgsPointXY:
        if self.einrasten:
            treffer = self.canvas.snappingUtils().snapToMap(event.pos())
            if treffer.isValid():
                self.snap_marker.setCenter(treffer.point())
                self.snap_marker.show()
                return QgsPointXY(treffer.point())
        self.snap_marker.hide()
        return self.toMapCoordinates(event.pos())

    def _fang_m(self) -> float:
        return FANG_PX * self.canvas.mapUnitsPerPixel()

    def _punkt_bei(self, pt: QgsPointXY) -> tuple[int, int] | None:
        treffer = [(pt.distance(p), li, pi) for li, linie in enumerate(self.linien) for pi, p in enumerate(linie)]
        if treffer:
            d, li, pi = min(treffer)
            if d <= self._fang_m():
                return li, pi
        return None

    def _segment_bei(self, pt: QgsPointXY) -> tuple[int, int] | None:
        punkt = QgsGeometry.fromPointXY(pt)
        bester = None
        for li, linie in enumerate(self.linien):
            for si, (a, b) in enumerate(zip(linie, linie[1:])):
                d = QgsGeometry.fromPolylineXY([a, b]).distance(punkt)
                if d <= self._fang_m() and (bester is None or d < bester[0]):
                    bester = (d, li, si)
        return (bester[1], bester[2]) if bester else None

    def canvasMoveEvent(self, event):
        pt = self._kartenpunkt(event)
        if self.aktuell:
            self._maus = pt
            self._aktualisieren(nur_linie=True)
        elif self._ziehen is not None:
            self.punkt_verschieben(self._ziehen[0], self._ziehen[1], pt)

    def canvasPressEvent(self, event):
        pt = self._kartenpunkt(event)
        if event.button() == Qt.RightButton:
            if self.aktuell:
                self.linie_beenden()
            else:
                self.uebernehmen()
            return
        if event.button() != Qt.LeftButton:
            return
        if self.aktuell:
            self.punkt_setzen(pt)
            return
        roh = self.toMapCoordinates(event.pos())
        treffer = self._punkt_bei(roh)
        if treffer is not None and event.modifiers() & Qt.ShiftModifier:
            self.punkt_loeschen(*treffer)
        elif treffer is not None:
            self._ziehen = treffer
        elif event.modifiers() & Qt.ControlModifier:
            segment = self._segment_bei(roh)
            if segment is not None:
                self.punkt_einfuegen(segment[0], segment[1], pt)
        else:
            self.punkt_setzen(pt)

    def canvasReleaseEvent(self, event):
        self._ziehen = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.abbrechen()
        elif event.key() == Qt.Key_Backspace:
            self.letzten_punkt_zuruecknehmen()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.aktuell:
                self.linie_beenden()
            else:
                self.uebernehmen()
        else:
            event.ignore()  # Leertaste (verschieben), Pfeiltasten, Bild auf/ab usw. bearbeitet die Karte


class AufteilungSitzung(ZeichenSitzung):
    """
    Schnittlinien aus dem Dialog „Flurstück aufteilen“ heraus zeichnen (Zeichenansicht, Dialog verborgen). Ein
    anderes Kartenwerkzeug pausiert: Die Meldungsleiste bietet „Weiterzeichnen“, „Übernehmen“ und „Abbrechen“.
    """

    pause_meldung = None

    def starten(self, flurstueck: QgsGeometry, linien: list[list[QgsPointXY]], on_fertig, einrasten: bool = True,
                kanten: list[QgsGeometry] | None = None):  # noqa: D102 – andere Signatur als die Basisklasse
        canvas = self.vorbereiten(flurstueck, on_fertig)
        self.werkzeug = LinienMapTool(canvas, flurstueck, self._fertig_linien, self.beenden, on_status=self.status,
                                      einrasten=einrasten, linien=linien, kanten=kanten, on_pause=self._pausiert)
        canvas.setMapTool(self.werkzeug)
        self.dialog.hide()

    @property
    def pausiert(self) -> bool:
        return bool(self.werkzeug is not None and getattr(self.werkzeug, "pausiert", False))

    def _bar(self):
        try:
            bar = self.iface.messageBar() if self.iface else None
        except Exception:  # noqa: BLE001
            return None
        return bar if bar is not None and hasattr(bar, "pushItem") else None

    def _pausiert(self):
        w = self.werkzeug
        n = len(w.linien) + (1 if w.aktuell else 0)
        self.status(f"Linien zeichnen pausiert ({n} Linie(n)) – „Weiterzeichnen“ in der Meldungsleiste setzt fort.")
        bar = self._bar()
        if bar is None or self.pause_meldung is not None:
            return
        knoepfe = QWidget()
        zeile = QHBoxLayout(knoepfe)
        zeile.setContentsMargins(0, 0, 0, 0)
        for text, slot in (("Weiterzeichnen", self.weiterzeichnen), ("Übernehmen", self.pause_uebernehmen),
                           ("Abbrechen", self.pause_abbrechen)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            zeile.addWidget(b)
        item = QgsMessageBarItem("Flurstück aufteilen", f"Linien zeichnen pausiert – {n} Linie(n) bleiben erhalten.",
                                 knoepfe, Qgis.Info, 0)
        knoepfe.setParent(item)
        bar.pushItem(item)
        self.pause_meldung = item

    def _meldung_weg(self):
        if self.pause_meldung is not None:
            bar = self._bar()
            try:
                if bar is not None:
                    bar.popWidget(self.pause_meldung)
            except RuntimeError:
                pass
            self.pause_meldung = None

    def weiterzeichnen(self):
        """Pausiertes Zeichnen fortsetzen (Linien und begonnene Linie bleiben)."""
        self._meldung_weg()
        if self.werkzeug is not None and self.iface and self.iface.mapCanvas():
            self.iface.mapCanvas().setMapTool(self.werkzeug)

    def pause_uebernehmen(self) -> bool:
        if self.werkzeug is None:
            return False
        if self.werkzeug.aktuell:
            self.werkzeug.linie_beenden()
        if not self.werkzeug.uebernehmen():
            return False  # z. B. noch keine Teile: Meldung bleibt
        self._meldung_weg()
        return True

    def pause_abbrechen(self):
        self._meldung_weg()
        if self.werkzeug is not None:
            self.werkzeug.abbrechen()

    def ansicht_aufraeumen(self):
        self._meldung_weg()
        if self.pausiert and self.werkzeug is not None:
            self.werkzeug._beendet = True
            self.werkzeug._aufraeumen()
        super().ansicht_aufraeumen()

    def _fertig_linien(self, linien: list[list[QgsPointXY]]):
        self.beenden()
        self._on_fertig(linien)
