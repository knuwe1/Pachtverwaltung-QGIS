# -*- coding: utf-8 -*-
"""
Kartenwerkzeug für Teilflächen eines Flurstücks (Issue #59).

Arten:
- ABSCHNEIDEN: Linie von außen durch das Flurstück nach außen; danach Teil(e) per Klick wählen.
- AUSSCHNEIDEN: geschlossene Fläche, beginnt innerhalb des Flurstücks.
- FREI: geschlossene Fläche ohne Vorgabe für den Startpunkt.

Bedienung:
- Zeichnen: Linksklick setzt einen Punkt (rastet an Flurstücken und Pachtflächen ein),
  Rücktaste nimmt den letzten Punkt zurück, Rechtsklick oder Enter beendet das Zeichnen.
- Nachjustieren: Punkt mit der Maus ziehen, Strg+Klick auf die Linie fügt einen Punkt ein,
  Umschalt+Klick auf einen Punkt löscht ihn; beim Abschneiden wählt ein Klick in einen Teil
  diesen aus bzw. ab. Rechtsklick oder Enter übernimmt.
- Esc oder Wechsel des Werkzeugs bricht ab.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.core import (
    Qgis,
    QgsGeometry,
    QgsPointXY,
    QgsSnappingConfig,
    QgsTolerance,
    QgsWkbTypes,
)
from qgis.gui import QgsMapTool, QgsRubberBand, QgsVertexMarker

from ..core import teilflaeche_geometrie as tg

ABSCHNEIDEN, AUSSCHNEIDEN, FREI = "abschneiden", "ausschneiden", "frei"
ZEICHNEN, NACHJUSTIEREN = "zeichnen", "nachjustieren"

#: Fangradius für Punkte in Pixeln (Ziehen, Löschen, Einfügen)
FANG_PX = 10

FARBE_LINIE = QColor(211, 84, 0, 255)
FARBE_GEWAEHLT = QColor(243, 156, 18, 110)
FARBE_TEIL_RAND = QColor(255, 255, 255, 230)


class TeilflaecheMapTool(QgsMapTool):
    """
    Zeichnet eine Teilfläche des Flurstücks. Ergebnis über ``on_fertig(teilflaeche, rest)``
    (QgsGeometry; rest nur beim Abschneiden, sonst None), Abbruch über ``on_abbruch()``.
    Hinweise und laufende Flächenangaben gehen an ``on_status(text)``.
    """

    def __init__(self, canvas, flurstueck: QgsGeometry, modus: str, on_fertig, on_abbruch,
                 on_status=None, einrasten: bool = True, punkte: list[QgsPointXY] | None = None,
                 frei: QgsGeometry | None = None):
        super().__init__(canvas)
        self.canvas = canvas
        self.flurstueck = flurstueck
        # geschnitten wird nur in der Ausgangsfläche (Issue #87, #90); ohne Angabe im ganzen Flurstück
        self.frei = frei if frei is not None and not frei.isEmpty() else flurstueck
        self.modus = modus
        self.on_fertig = on_fertig
        self.on_abbruch = on_abbruch
        self.on_status = on_status or (lambda text: None)
        self.einrasten = einrasten
        # mit vorhandenen Punkten (Umriss einer Pachtfläche) beginnt das Werkzeug im Nachjustieren
        self.phase = NACHJUSTIEREN if punkte else ZEICHNEN
        self.punkte: list[QgsPointXY] = [QgsPointXY(p) for p in punkte or []]
        self.wird_gewechselt = False  # Abbruch durch Werkzeugwechsel: kein Zurückschalten
        self.klickpunkte: list[QgsPointXY] = []  # Wahl der Teile beim Abschneiden
        self.teile: list[QgsGeometry] = []
        self.fehler = ""
        self._beendet = False
        self._aufgeraeumt = False
        self._ziehen = None  # Index des gezogenen Punkts
        self._maus = None
        self._snap_config_vorher = None

        self.linie = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry if modus == ABSCHNEIDEN
                                   else QgsWkbTypes.PolygonGeometry)
        self.linie.setStrokeColor(FARBE_LINIE)
        self.linie.setFillColor(QColor(243, 156, 18, 45))
        self.linie.setWidth(3)
        self.teil_baender: list[QgsRubberBand] = []
        self.marker: list[QgsVertexMarker] = []
        self.snap_marker = QgsVertexMarker(canvas)
        self.snap_marker.setIconType(QgsVertexMarker.ICON_BOX)
        self.snap_marker.setColor(QColor(255, 0, 255))
        self.snap_marker.setPenWidth(2)
        self.snap_marker.hide()
        self.setCursor(Qt.CrossCursor)

    # ------------------------------------------------------------------
    # Werkzeug-Lebenszyklus
    # ------------------------------------------------------------------
    def activate(self):
        super().activate()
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
        # Werkzeugwechsel während des Zeichnens gilt als Abbruch – sonst bliebe der Assistent verborgen
        if not self._beendet:
            self.wird_gewechselt = True
            self.abbrechen()
        self._aufraeumen()
        super().deactivate()

    def _aufraeumen(self):
        if self._aufgeraeumt:
            return
        self._aufgeraeumt = True
        try:
            if self._snap_config_vorher is not None:
                self.canvas.snappingUtils().setConfig(self._snap_config_vorher)
            scene = self.canvas.scene()
            for item in [self.linie, self.snap_marker] + self.teil_baender + self.marker:
                if item.scene() is scene:
                    scene.removeItem(item)
        except RuntimeError:
            pass  # Karte wird gerade geschlossen (QGIS beendet)
        self._snap_config_vorher = None
        self.teil_baender, self.marker = [], []

    # ------------------------------------------------------------------
    # Logik (von den Maus-/Tastenereignissen aufgerufen, auch direkt testbar)
    # ------------------------------------------------------------------
    def punkt_setzen(self, pt: QgsPointXY):
        if self.phase != ZEICHNEN:
            return
        self.punkte.append(QgsPointXY(pt))
        self._aktualisieren()

    def letzten_punkt_zuruecknehmen(self):
        if self.phase == ZEICHNEN and self.punkte:
            self.punkte.pop()
            self._aktualisieren()

    def zeichnen_beenden(self) -> bool:
        """Wechselt zum Nachjustieren, wenn Linie bzw. Fläche gültig ist."""
        if self.phase != ZEICHNEN:
            return False
        self._berechnen()
        if self.fehler:
            self.on_status(self.fehler)
            return False
        self.phase = NACHJUSTIEREN
        self._aktualisieren()
        return True

    def punkt_verschieben(self, index: int, pt: QgsPointXY):
        self.punkte[index] = QgsPointXY(pt)
        self._aktualisieren()

    def punkt_einfuegen(self, nach_index: int, pt: QgsPointXY):
        self.punkte.insert(nach_index + 1, QgsPointXY(pt))
        self._aktualisieren()

    def punkt_loeschen(self, index: int):
        minimum = 2 if self.modus == ABSCHNEIDEN else 3
        if len(self.punkte) > minimum:
            del self.punkte[index]
            self._aktualisieren()

    def teil_umschalten(self, pt: QgsPointXY):
        if self.modus == ABSCHNEIDEN and self.phase == NACHJUSTIEREN:
            self.klickpunkte.append(QgsPointXY(pt))
            self._aktualisieren()

    def ergebnis(self) -> tuple[QgsGeometry | None, QgsGeometry | None]:
        """Aktuelle Teilfläche und (nur beim Abschneiden) Restfläche."""
        self._berechnen()
        if self.fehler:
            return None, None
        if self.modus != ABSCHNEIDEN:
            return self.teile[0], None
        gewaehlt, uebrig = tg.teile_waehlen(self.teile, self.klickpunkte)
        if not gewaehlt:
            return None, None
        return (tg.vereinigen([self.teile[i] for i in gewaehlt]),
                tg.vereinigen([self.teile[i] for i in uebrig]))

    def uebernehmen(self) -> bool:
        if self.phase == ZEICHNEN:
            self.zeichnen_beenden()
            return False
        teilflaeche, rest = self.ergebnis()
        if teilflaeche is None:
            self.on_status(self.fehler or "Bitte die zu verpachtende Teilfläche anklicken.")
            return False
        self._beendet = True
        self.on_fertig(teilflaeche, rest)
        return True

    def abbrechen(self):
        if self._beendet:
            return
        self._beendet = True
        self.on_abbruch()

    def _berechnen(self):
        self.fehler, self.teile = "", []
        try:
            if self.modus == ABSCHNEIDEN:
                self.teile = tg.teile_mit_linie(self.frei, self.punkte)
            else:
                self.teile = [tg.flaeche_ausschneiden(self.frei, self.punkte,
                                                      innen_beginnen=self.modus == AUSSCHNEIDEN)]
        except tg.TeilflaechenFehler as exc:
            self.fehler = str(exc)

    # ------------------------------------------------------------------
    # Darstellung
    # ------------------------------------------------------------------
    def _aktualisieren(self, nur_linie: bool = False):
        punkte = list(self.punkte)
        if self.phase == ZEICHNEN and self._maus is not None:
            punkte.append(self._maus)  # Vorschau bis zur Mausposition
        geom_typ = QgsWkbTypes.LineGeometry if self.modus == ABSCHNEIDEN else QgsWkbTypes.PolygonGeometry
        self.linie.reset(geom_typ)
        for pt in punkte:
            self.linie.addPoint(pt, False)
        self.linie.updatePosition()
        self.linie.update()
        if nur_linie:
            return

        for m in self.marker:
            self.canvas.scene().removeItem(m)
        self.marker = []
        for pt in self.punkte:
            m = QgsVertexMarker(self.canvas)
            m.setCenter(pt)
            m.setIconType(QgsVertexMarker.ICON_CIRCLE)
            m.setColor(FARBE_LINIE)
            m.setIconSize(10 if self.phase == NACHJUSTIEREN else 7)
            m.setPenWidth(2)
            self.marker.append(m)

        for b in self.teil_baender:
            self.canvas.scene().removeItem(b)
        self.teil_baender = []
        if self.phase == NACHJUSTIEREN:
            self._berechnen()
            if self.modus == ABSCHNEIDEN and self.teile:
                gewaehlt, _ = tg.teile_waehlen(self.teile, self.klickpunkte)
                for i, teil in enumerate(self.teile):
                    band = QgsRubberBand(self.canvas, QgsWkbTypes.PolygonGeometry)
                    band.setToGeometry(teil, None)
                    band.setFillColor(FARBE_GEWAEHLT if i in gewaehlt else QColor(0, 0, 0, 0))
                    band.setStrokeColor(FARBE_TEIL_RAND)
                    band.setLineStyle(Qt.DashLine)
                    band.setWidth(1)
                    self.teil_baender.append(band)
        self._status()

    def _status(self):
        if self.phase == ZEICHNEN:
            texte = {
                ABSCHNEIDEN: "Abschneiden: Linie außerhalb der Ausgangsfläche beginnen (außen oder in einer "
                             "anderen Teilfläche), hindurchführen und wieder außerhalb beenden.",
                AUSSCHNEIDEN: "Ausschneiden: Fläche innerhalb der Ausgangsfläche beginnen.",
                FREI: "Frei zeichnen: Fläche zeichnen; sie wird auf die Ausgangsfläche zugeschnitten.",
            }
            self.on_status(f"{texte[self.modus]} Rücktaste: letzten Punkt zurücknehmen · "
                           "Rechtsklick/Enter: fertig · Esc: abbrechen")
            return
        if self.fehler:
            self.on_status(self.fehler)
            return
        teilflaeche, _ = self.ergebnis()
        if teilflaeche is None:
            info = "Bitte das gewünschte Teil anklicken (erneuter Klick hebt die Wahl auf)."
        else:
            info = (f"Teilfläche {teilflaeche.area() / 10000:.4f} ha "
                    f"({tg.anteil_prozent(teilflaeche, self.flurstueck):.1f} % des Flurstücks).")
        self.on_status(f"{info} Punkte ziehen · Strg+Klick: Punkt einfügen · Umschalt+Klick: Punkt löschen · "
                       "Rechtsklick/Enter: übernehmen · Esc: abbrechen")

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

    def _punkt_bei(self, pt: QgsPointXY) -> int | None:
        abstaende = [(pt.distance(p), i) for i, p in enumerate(self.punkte)]
        if abstaende:
            d, i = min(abstaende)
            if d <= self._fang_m():
                return i
        return None

    def _segment_bei(self, pt: QgsPointXY) -> int | None:
        paare = list(zip(range(len(self.punkte)), self.punkte, self.punkte[1:]))
        if self.modus != ABSCHNEIDEN and len(self.punkte) >= 3:
            paare.append((len(self.punkte) - 1, self.punkte[-1], self.punkte[0]))
        bester = None
        for i, a, b in paare:
            d = QgsGeometry.fromPolylineXY([a, b]).distance(QgsGeometry.fromPointXY(pt))
            if d <= self._fang_m() and (bester is None or d < bester[0]):
                bester = (d, i)
        return bester[1] if bester else None

    def canvasMoveEvent(self, event):
        pt = self._kartenpunkt(event)
        if self.phase == ZEICHNEN:
            self._maus = pt
            self._aktualisieren(nur_linie=True)
        elif self._ziehen is not None:
            self.punkt_verschieben(self._ziehen, pt)

    def canvasPressEvent(self, event):
        pt = self._kartenpunkt(event)
        if event.button() == Qt.RightButton:
            if self.phase == ZEICHNEN:
                self._maus = None
                self.zeichnen_beenden()
            else:
                self.uebernehmen()
            return
        if event.button() != Qt.LeftButton:
            return
        if self.phase == ZEICHNEN:
            self.punkt_setzen(pt)
            return
        roh = self.toMapCoordinates(event.pos())
        index = self._punkt_bei(roh)
        if index is not None and event.modifiers() & Qt.ShiftModifier:
            self.punkt_loeschen(index)
        elif index is not None:
            self._ziehen = index
        elif event.modifiers() & Qt.ControlModifier:
            segment = self._segment_bei(roh)
            if segment is not None:
                self.punkt_einfuegen(segment, pt)
        else:
            self.teil_umschalten(roh)

    def canvasReleaseEvent(self, event):
        self._ziehen = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.abbrechen()
        elif event.key() == Qt.Key_Backspace:
            self.letzten_punkt_zuruecknehmen()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.phase == ZEICHNEN:
                self._maus = None
                self.zeichnen_beenden()
            else:
                self.uebernehmen()
        else:
            event.ignore()  # Leertaste (verschieben), Pfeiltasten usw. bearbeitet die Karte


class ZeichenSitzung:
    """
    Zeichnen in der Karte aus einem Dialog heraus: Zeichenansicht (Orthofoto sichtbar), Umrandung des
    Flurstücks, Kartenwerkzeug; der Dialog wird währenddessen verborgen und danach wieder gezeigt.
    """

    def __init__(self, dialog, iface, layer_manager):
        self.dialog = dialog
        self.iface = iface
        self.layer_manager = layer_manager
        self.werkzeug: TeilflaecheMapTool | None = None
        self.umriss_baender: list[QgsRubberBand] = []
        self.letzter_status = ""
        self._vorheriges = None
        self._on_fertig = None

    @property
    def aktiv(self) -> bool:
        return bool(self.umriss_baender) or self.layer_manager.zeichenansicht_aktiv

    def starten(self, flurstueck: QgsGeometry, modus: str, on_fertig, einrasten: bool = True,
                punkte: list[QgsPointXY] | None = None, frei: QgsGeometry | None = None):
        canvas = self.vorbereiten(flurstueck, on_fertig)
        self.werkzeug = TeilflaecheMapTool(canvas, flurstueck, modus, self._fertig, self.beenden,
                                           on_status=self.status, einrasten=einrasten, punkte=punkte, frei=frei)
        canvas.setMapTool(self.werkzeug)
        self.dialog.hide()

    def vorbereiten(self, flurstueck: QgsGeometry, on_fertig):
        """Zeichenansicht einschalten und das Flurstück umranden; liefert die Karte."""
        canvas = self.iface.mapCanvas()
        self._vorheriges = canvas.mapTool()
        self._on_fertig = on_fertig
        self.layer_manager.zeichenansicht_aktivieren()
        # dunkler Rand unter heller Linie: auf hellem wie dunklem Luftbild erkennbar
        for farbe, breite in ((QColor(0, 0, 0, 220), 6), (QColor(255, 221, 0, 255), 3)):
            band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
            band.setFillColor(QColor(0, 0, 0, 0))
            band.setStrokeColor(farbe)
            band.setWidth(breite)
            band.addGeometry(flurstueck, None)
            band.show()
            self.umriss_baender.append(band)
        return canvas

    def status(self, text: str):
        self.letzter_status = text
        mw = self.iface.mainWindow() if self.iface else None
        if mw is not None and hasattr(mw, "statusBar"):
            mw.statusBar().showMessage(text)

    def ansicht_aufraeumen(self):
        canvas = self.iface.mapCanvas() if self.iface else None
        for band in self.umriss_baender:
            band.reset(QgsWkbTypes.PolygonGeometry)
            if canvas:
                canvas.scene().removeItem(band)
        self.umriss_baender = []
        self.layer_manager.zeichenansicht_beenden()

    def beenden(self):
        """Ansicht wiederherstellen, vorheriges Werkzeug (außer bei Werkzeugwechsel) und Dialog zeigen."""
        self.ansicht_aufraeumen()
        gewechselt = self.werkzeug is not None and self.werkzeug.wird_gewechselt
        if self._vorheriges and not gewechselt and self.iface and self.iface.mapCanvas():
            self.iface.mapCanvas().setMapTool(self._vorheriges)
        self.status("")
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _fertig(self, teilflaeche: QgsGeometry, rest: QgsGeometry | None):
        self.beenden()
        self._on_fertig(teilflaeche, rest)
