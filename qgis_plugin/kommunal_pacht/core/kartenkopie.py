# -*- coding: utf-8 -*-
"""
Kartenkopie im QGIS-Plugin: Planung aus dem Kern (pachtkern.kartenkopie), dazu die Umrisse mit QgsGeometry und das
Layout mit QGIS (KartenkopieGenerator). Die Web-Anwendung zeichnet selbst (server/pachtserver/kartenkopie.py).
"""
from datetime import date
from pathlib import Path
from typing import Any

import pachtkern.kartenkopie as _kern

# alle Namen des Kern-Moduls, auch die mit Unterstrich (der Plugin-Code nutzt einzelne davon)
globals().update({_k: _v for _k, _v in vars(_kern).items() if not _k.startswith("__")})


# --- Umrisse -----------------------------------------------------------------------------------------------------
def umrisse(objekte: list[dict[str, Any]], modus: str = EINZELN) -> list[dict[str, Any]]:
    """Zu umrandende Flächen: je Objekt (mit Los-Bezeichnung als Beschriftung) bzw. die Umrisse zusammenhängender
    Gruppen (Objekte mit höchstens TOLERANZ_M Abstand werden vereinigt)."""
    if modus == EINZELN:
        return [{"wkt": o["wkt"], "los": o.get("los") or ""} for o in objekte if o.get("wkt")]
    return [{"wkt": g.asWkt(2), "los": ""} for g in gruppen(objekte)]


def gruppen(objekte: list[dict[str, Any]]) -> list:
    """Zusammenhängende Gruppen als Polygone (QgsGeometry)."""
    from qgis.core import QgsGeometry

    geos = []
    for o in objekte:
        g = QgsGeometry.fromWkt(o.get("wkt") or "")
        if g is not None and not g.isEmpty():
            geos.append(g.buffer(TOLERANZ_M / 2.0, 2))
    if not geos:
        return []
    vereinigt = QgsGeometry.unaryUnion(geos)
    teile = [QgsGeometry(p) for p in vereinigt.asGeometryCollection()] if vereinigt.isMultipart() else [vereinigt]
    return [t.buffer(-TOLERANZ_M / 2.0, 2) for t in teile]


def anzahl_gruppen(objekte: list[dict[str, Any]]) -> int:
    return len(gruppen(objekte))


# --- Blattplanung ------------------------------------------------------------------------------------------------


class KartenkopieGenerator:
    """Plant die Kartenkopie und baut bzw. exportiert das Layout. Kartenebenen und Logo wie beim Lageplan."""

    def __init__(self, db, project, zusatz_layer: list | None = None, logo: dict | None = None,
                 einstellungen: dict | None = None):
        from .lageplan import PACHTFLAECHEN as LP_PACHTFLAECHEN, LageplanGenerator

        self.db = db
        self.project = project
        self.einstellungen = bereinigt(einstellungen)
        self.lageplan = LageplanGenerator(db, None, project, zusatz_layer, logo, inhalt=LP_PACHTFLAECHEN)
        self.layers: list = []

    @property
    def hat_logo(self) -> bool:
        return bool(self.lageplan.logo_pfad)

    def planen(self, auswahl: Auswahl, papier: str = A4, umriss: str = EINZELN, filter_text: str = "",
               ersteller: str = "", stichtag: date | None = None, titel: str | None = None,
               beschriften: bool = True) -> Kartenkopie:
        """Blatt, Textblock und Umrisse. `titel` ersetzt den Text des Titel-Elements (nur für diese Kopie)."""
        if not auswahl.anzahl or auswahl.bbox is None:
            raise ValueError("Der Filter wählt keine Pachtflächen bzw. Flurstücke aus.")
        stichtag = stichtag or date.today()
        elemente = [dict(e) for e in self.einstellungen["elemente"]]
        if titel is not None:
            for e in elemente:
                if e["typ"] == TITEL:
                    e["text"] = titel
                    break
        breite = TEXTBLOCK_B_MM[papier]

        def tb(_ausrichtung: str, blatt: Blatt | None = None) -> tuple[float, float]:
            b = textblock(elemente, werte(auswahl, blatt, filter_text, ersteller, stichtag), auswahl, breite,
                          self.hat_logo)
            return breite, textblock_hoehe(b)

        blatt = plane(auswahl.bbox, papier, tb)
        bausteine = textblock(elemente, werte(auswahl, blatt, filter_text, ersteller, stichtag), auswahl, breite,
                              self.hat_logo)
        blatt.textblock_mm = (breite, textblock_hoehe(bausteine))
        return Kartenkopie(auswahl, blatt, bausteine, umrisse(auswahl.alle, umriss), beschriften)

    def build_layout(self, kk: Kartenkopie):
        from qgis.core import (
            QgsCoordinateReferenceSystem, QgsLayoutItemMap, QgsLayoutItemPage, QgsLayoutItemPicture,
            QgsLayoutItemScaleBar, QgsLayoutPoint, QgsLayoutSize, QgsPrintLayout, QgsRectangle, QgsTextFormat,
            QgsUnitTypes,
        )
        from qgis.PyQt.QtGui import QFont

        from .lageplan import NORDPFEIL_SVG
        from .layer_manager import PachtLayerManager

        lp = self.lageplan
        blatt = kk.blatt
        beschriften = kk.beschriften and blatt.massstab <= MAX_LOS_BESCHRIFTUNG
        flst = kk.umrisse if beschriften else [dict(u, los="") for u in kk.umrisse]
        self.layers = lp.druck_layer(flst, None)
        if blatt.massstab > MAX_FLST_BESCHRIFTUNG:  # Flurstücksnummern wären in kleinen Maßstäben unlesbar
            for lyr in self.layers:
                if lyr.name() == PachtLayerManager.LAYER_ALKIS_AKTUELL and hasattr(lyr, "setLabelsEnabled"):
                    lyr.setLabelsEnabled(False)
        layout = QgsPrintLayout(self.project)
        layout.initializeDefaults()
        layout.setName("Kartenkopie")
        page = layout.pageCollection().page(0)
        page.setPageSize(blatt.papier, QgsLayoutItemPage.Portrait if blatt.ausrichtung == HOCH
                         else QgsLayoutItemPage.Landscape)
        page_b, page_h = seite_mm(blatt.papier, blatt.ausrichtung)
        rb, rh = kartenrahmen_mm(blatt.papier, blatt.ausrichtung)

        karte = QgsLayoutItemMap(layout)
        karte.attemptMove(QgsLayoutPoint(RAND_MM, RAND_MM))
        karte.attemptResize(QgsLayoutSize(rb, rh))
        karte.setCrs(QgsCoordinateReferenceSystem("EPSG:25832"))
        karte.setLayers(self.layers)
        karte.setKeepLayerSet(True)
        cx, cy = kartenmitte(blatt)
        hw, hh = rb * blatt.massstab / 2000.0, rh * blatt.massstab / 2000.0
        karte.setExtent(QgsRectangle(cx - hw, cy - hh, cx + hw, cy + hh))
        karte.setScale(blatt.massstab)
        layout.addLayoutItem(karte)

        # Blattrand (weiße Maske) und Kartenrahmen
        weiss = {"color": "255,255,255,255", "outline_style": "no"}
        ue = 0.2
        for x, y, b, h in ((0, 0, page_b, RAND_MM + ue), (0, page_h - RAND_MM - ue, page_b, RAND_MM + ue),
                           (0, 0, RAND_MM + ue, page_h), (page_b - RAND_MM - ue, 0, RAND_MM + ue, page_h)):
            lp._rechteck(layout, x, y, b, h, weiss)
        lp._rechteck(layout, RAND_MM, RAND_MM, rb, rh,
                     {"style": "no", "outline_color": "0,0,0,255", "outline_width": "0.5"})

        # Textblock unten rechts
        sb, sh = blatt.textblock_mm
        if not kk.bausteine:
            return layout
        sx, sy = page_b - RAND_MM - sb, page_h - RAND_MM - sh
        lp._rechteck(layout, sx, sy, sb, sh,
                     {"color": "255,255,255,255", "outline_color": "0,0,0,255", "outline_width": "0.4"})
        y = sy + PAD_MM
        innen = sb - 2 * PAD_MM
        for b in kk.bausteine:
            if b.typ == LOGO:
                lp._logo(layout, sx + PAD_MM, y, innen, b.hoehe_mm - 2.0)
            elif b.typ == KARTE:
                nord = QgsLayoutItemPicture(layout)
                nord.setPicturePath(NORDPFEIL_SVG)
                nord.setLinkedMap(karte)
                nord.setNorthMode(QgsLayoutItemPicture.GridNorth)
                nord.attemptMove(QgsLayoutPoint(sx + PAD_MM, y))
                nord.attemptResize(QgsLayoutSize(11.0, 16.0))
                layout.addLayoutItem(nord)
                tx = sx + PAD_MM + 14.0
                lp._label(layout, f"Maßstab {fmt_massstab(blatt.massstab)}  ·  {blatt.format_text}", tx, y,
                          sb - (tx - sx) - PAD_MM, 5.0, 8.0, bold=True)
                leiste = QgsLayoutItemScaleBar(layout)
                leiste.setStyle("Single Box")
                leiste.setLinkedMap(karte)
                leiste.setUnits(QgsUnitTypes.DistanceMeters)
                leiste.setUnitLabel("m")
                leiste.setNumberOfSegmentsLeft(0)
                leiste.setNumberOfSegments(2)
                leiste.setUnitsPerSegment(lp._segment_laenge(blatt.massstab))
                leiste.setHeight(1.5)
                fmt = QgsTextFormat()
                fmt.setFont(QFont("Sans Serif"))
                fmt.setSize(6.5)
                leiste.setTextFormat(fmt)
                leiste.attemptMove(QgsLayoutPoint(tx, y + 6.5))
                layout.addLayoutItem(leiste)
                leiste.update()
            else:
                lp._label(layout, "\n".join(b.zeilen), sx + PAD_MM, y, innen, b.hoehe_mm, b.pt,
                          bold=b.typ == TITEL)
            y += b.hoehe_mm
        return layout

    @staticmethod
    def exportieren(layout, pfad: str | Path, art: str, dpi: int = 300) -> Path:
        """Layout als PDF, SVG oder PNG speichern."""
        from qgis.core import Qgis, QgsLayoutExporter

        pfad = Path(pfad)
        exp = QgsLayoutExporter(layout)
        if art == PDF:
            s = QgsLayoutExporter.PdfExportSettings()
            s.forceVectorOutput = True
            s.textRenderFormat = Qgis.TextRenderFormat.AlwaysText
            ergebnis = exp.exportToPdf(str(pfad), s)
        elif art == SVG:
            s = QgsLayoutExporter.SvgExportSettings()
            s.forceVectorOutput = True
            s.exportMetadata = False
            s.textRenderFormat = Qgis.TextRenderFormat.AlwaysText
            ergebnis = exp.exportToSvg(str(pfad), s)
        elif art == PNG:
            s = QgsLayoutExporter.ImageExportSettings()
            s.dpi = int(dpi)
            ergebnis = exp.exportToImage(str(pfad), s)
        else:
            raise ValueError(f"Unbekanntes Format: {art}")
        if ergebnis != QgsLayoutExporter.Success or not pfad.exists():
            raise RuntimeError(f"Export als {art.upper()} fehlgeschlagen (Code {ergebnis}).")
        return pfad

    @staticmethod
    def vorschau(layout, dpi: float = 40.0):
        """Seite als QImage für die Vorschau im Dialog."""
        from qgis.core import QgsLayoutExporter
        from qgis.PyQt.QtCore import QSize

        return QgsLayoutExporter(layout).renderPageToImage(0, QSize(), dpi)
