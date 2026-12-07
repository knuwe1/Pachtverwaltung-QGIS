# -*- coding: utf-8 -*-
"""
Lageplan-Erzeugung für Pachtverträge (Issue #17).

1. Ermittelt die Pachtflächen (aktive Lose) bzw. – Einstellung „lageplan.inhalt“ – die aktuell zugeordneten
   ALKIS-Flurstücke eines Vertrags. Ihr Umriss wird rot gedruckt; der Textblock nennt je Pachtfläche die
   Los-Bezeichnung und ihre Fläche bzw. je Flurstück Nummer und Anteil an der Pachtfläche.
2. Plant die Blätter (Hoch-/Querformat, gerundeter Maßstab, ggf. mehrere Blätter; lageplan_blatt.py).
3. Rendert je Blatt ein DIN-A4-Layout mit Blattrand und weißem Schriftfeld unten rechts und
   exportiert es als SVG. Kartenebenen (oben zuerst):
   - Pachtflächen (mit Los-Bezeichnung) bzw. Flurstücke des Vertrags mit dickem rotem Rand
   - nur bei Flurstücken: Gliederung geteilter Vertragsflurstücke (Issue #90) – alle Teilflächen mit Bezeichnung,
     die dieses Vertrags rot hinterlegt
   - Zusatzlayer aus den Stammdaten (Vektor) – Einstellung „lageplan.zusatzlayer“
   - ALKIS-Flurstücke, immer und ungefiltert (Stil des Projekt-Layers, falls geladen)
   - Zusatzlayer aus den Stammdaten (Raster, z. B. Luftbild)
4. Speichert die Blätter als Dokumentart LAGEPLAN am Vertrag (ersetzt vorhandene Lagepläne).

Logo (Issue #132): Ist in den Stammdaten ein Logo hinterlegt (Einstellung „lageplan.logo“, Datei in der
Datenbank), wird das Schriftfeld um eine Logozeile erhöht; das Logo – Hoch- oder Querformat – wird mit
gleichem Seitenverhältnis so groß wie möglich in diese Zeile eingepasst.

Übersichtsfenster (Issue #261): Unten links im Kartenrahmen zeigt ein kleines Fenster ohne jeden Text den Umriss der
Gemarkung(en) des Vertrags – gebildet aus deren ALKIS-Flurstücken – und rote Marker an der Lage der Pachtflächen
bzw. Flurstücke des Blatts. Die Blattplanung weicht dem Fenster wie dem Schriftfeld aus. Einstellung
„lageplan.uebersicht“ (Standard: ein).
"""

import base64
from datetime import date, datetime
import json
from pathlib import Path
import tempfile
from typing import Any

from qgis.PyQt.QtCore import QByteArray
from qgis.PyQt.QtGui import QColor, QFont, QImage
from qgis.PyQt.QtSvg import QSvgRenderer
from qgis.core import (
    Qgis,
    QgsRuleBasedRenderer,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemMap,
    QgsLayoutItemPage,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutItemShape,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsPrintLayout,
    QgsRasterLayer,
    QgsRectangle,
    QgsSingleSymbolRenderer,
    QgsTextFormat,
    QgsUnitTypes,
    QgsFillSymbol,
    QgsLayoutItem,
    QgsMarkerSymbol,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)

from .db import DatabaseManager, mit_quelle
from pachtkern.dokumente import DokumentService, safe_filename
from pachtkern.gliederung import GliederungService
from .layer_manager import PachtLayerManager
from pachtkern.lageplan_blatt import (
    A4_KURZ_MM, A4_LANG_MM, HOCH, RAND_MM, Bbox, Blatt, kartenmitte, kartenrahmen_mm, plane_blaetter,
)

# QGIS-freie Teile (Einstellungen, Daten, Texte) – gemeinsam mit dem Renderer der Web-Anwendung (#339)
from pachtkern.lageplan_daten import (  # noqa: F401 – Teil der bisherigen Schnittstelle dieses Moduls
    DOKUMENT_ART, FLURSTUECKE, INHALT_TEXT, KEY_INHALT, KEY_LOGO, KEY_UEBERSICHT, KEY_ZUSATZLAYER, LOGO_ENDUNGEN,
    LOGO_LUFT_MM, LOGO_MAX_BYTES, LOGO_ZEILE_MM, MAX_FLST_ZEILEN, PACHTFLAECHEN, RAHMEN_BREITE_MM, RAHMEN_FARBE,
    SCHRIFTFELD_B_MM, SCHRIFTFELD_H_MM, UEBERSICHT_MAX_MM, UEBERSICHT_MIN_MM, UEBERSICHT_PAD_MM,
    UEBERSICHT_TOLERANZ_M, eintraege_text, flurstueck_nr, flurstuecke_text, fmt_flaeche_m2, fmt_massstab,
    gemarkungen_text, gemarkungsnummern, lade_flurstuecke, lade_gemarkung_ausdehnung, lade_gemarkung_umrisse,
    lade_pachtflaechen, lese_inhalt, lese_uebersicht, lese_zusatzlayer, pachtflaechen_text, speichere_inhalt,
    speichere_uebersicht, speichere_zusatzlayer, uebersicht_groesse,
)

NORDPFEIL_SVG = ":/images/north_arrows/layout_default_north_arrow.svg"



def finde_layer(project, namen: list[str]) -> tuple[list, list[str]]:
    """Layer des Projekts zu den Namen -> (gefundene Layer, fehlende Namen)."""
    gefunden, fehlend = [], []
    for name in namen:
        treffer = [l for l in project.mapLayersByName(name) if l.isValid()]
        if treffer:
            gefunden.append(treffer[0])
        else:
            fehlend.append(name)
    return gefunden, fehlend


def logo_pixelgroesse(daten: bytes, endung: str) -> tuple[float, float] | None:
    """(Breite, Höhe) des Logos in Pixeln bzw. SVG-Einheiten – None, wenn es sich nicht lesen lässt."""
    if endung == "svg":
        renderer = QSvgRenderer(QByteArray(daten))
        if not renderer.isValid():
            return None
        box = renderer.viewBoxF()
        b, h = (box.width(), box.height()) if not box.isEmpty() else (renderer.defaultSize().width(),
                                                                         renderer.defaultSize().height())
    else:
        bild = QImage.fromData(daten)
        if bild.isNull():
            return None
        b, h = bild.width(), bild.height()
    return (float(b), float(h)) if b > 0 and h > 0 else None


def logo_ausrichtung(breite: float, hoehe: float) -> str:
    if abs(breite - hoehe) <= 0.02 * max(breite, hoehe):
        return "quadratisch"
    return "Hochformat" if hoehe > breite else "Querformat"


def logo_aus_datei(pfad: str | Path) -> dict[str, Any]:
    """Logo-Datei prüfen und laden -> {name, endung, daten, breite, hoehe}; ValueError mit lesbarer Meldung."""
    pfad = Path(pfad)
    endung = pfad.suffix.lower().lstrip(".")
    if endung not in LOGO_ENDUNGEN:
        raise ValueError(f"„{pfad.name}“: Als Logo gehen PNG-, JPG- und SVG-Dateien.")
    daten = pfad.read_bytes()
    if len(daten) > LOGO_MAX_BYTES:
        raise ValueError(f"„{pfad.name}“ ist {len(daten) / 1024 / 1024:.1f} MB groß; erlaubt sind höchstens "
                         f"{LOGO_MAX_BYTES // 1024 // 1024} MB.")
    groesse = logo_pixelgroesse(daten, "jpg" if endung == "jpeg" else endung)
    if not groesse:
        raise ValueError(f"„{pfad.name}“ lässt sich nicht als Bild lesen.")
    return {"name": pfad.name, "endung": "jpg" if endung == "jpeg" else endung, "daten": daten,
            "breite": groesse[0], "hoehe": groesse[1]}


def logo_endung(endung: Any) -> str | None:
    """Zulässige Endung eines Logos (jpeg -> jpg) oder None. Der Wert kommt aus der Datenbank und wird Teil eines
    Dateinamens: nur Endungen aus LOGO_ENDUNGEN, sonst wäre z. B. „..\\..\\x.bat“ ein Pfad (#447)."""
    if not isinstance(endung, str):
        return None
    endung = endung.strip().lower()
    if endung not in LOGO_ENDUNGEN:
        return None
    return "jpg" if endung == "jpeg" else endung


def lese_logo(stammdaten) -> dict[str, Any] | None:
    """Logo aus den Stammdaten -> {name, endung, daten, breite, hoehe} oder None (keins, unlesbar oder unzulässige
    Endung)."""
    try:
        roh = json.loads(stammdaten.get_einstellung(KEY_LOGO, "") or "null")
        if not roh:
            return None
        daten = base64.b64decode(roh["daten"])
        endung = logo_endung(roh["endung"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if endung is None:
        return None
    groesse = logo_pixelgroesse(daten, endung)
    if not groesse:
        return None
    return {"name": roh.get("name") or f"logo.{endung}", "endung": endung, "daten": daten,
            "breite": groesse[0], "hoehe": groesse[1]}


def speichere_logo(stammdaten, logo: dict[str, Any] | None) -> None:
    """Logo in den Stammdaten ablegen (None entfernt es)."""
    wert = "" if not logo else json.dumps(
        {"name": logo["name"], "endung": logo["endung"], "daten": base64.b64encode(logo["daten"]).decode("ascii")})
    stammdaten.set_einstellung(KEY_LOGO, wert)


class LageplanGenerator:
    """Erzeugt Lagepläne und legt sie als Dokumente ab."""

    def __init__(self, db: DatabaseManager, dokumente: DokumentService, project, zusatz_layer: list | None = None,
                 logo: dict[str, Any] | None = None, inhalt: str | None = None, uebersicht: bool | None = None):
        self.db = db
        #: Übersichtsfenster unten links (ohne Angabe aus den Stammdaten), Issue #261
        self.uebersicht = lese_uebersicht(db) if uebersicht is None else uebersicht
        #: von plane() ermittelt: Gemarkungsnummern, ihre Ausdehnung und die Fenstergröße (None = kein Fenster)
        self._gemarkungen: list[str] = []
        self._gemarkung_bbox: Bbox | None = None
        self._uebersicht_mm: tuple[float, float] | None = None
        self._umriss_layer: QgsVectorLayer | None = None
        self._umriss_fuer: list[str] | None = None
        #: PACHTFLAECHEN oder FLURSTUECKE (ohne Angabe aus den Stammdaten)
        self.inhalt = inhalt or lese_inhalt(db)
        self.dokumente = dokumente
        self.project = project
        #: Zusatzlayer aus den Stammdaten (siehe finde_layer)
        self.zusatz_layer = list(zusatz_layer or [])
        self.layers: list = []
        self._temp_layer: list = []
        self.logo_pfad = ""
        self._logo_tmp = None
        self.setze_logo(logo)

    def setze_logo(self, logo: dict[str, Any] | None) -> None:
        """Logo aus den Stammdaten (siehe lese_logo); das Layout liest es aus einer temporären Datei."""
        if self._logo_tmp is not None:
            self._logo_tmp.cleanup()
        self.logo_pfad, self._logo_tmp = "", None
        endung = logo_endung(logo["endung"]) if logo else None
        if endung:
            # Dateiname nur aus einer zulässigen Endung, nie aus dem Wert selbst (#447)
            self._logo_tmp = tempfile.TemporaryDirectory(prefix="lageplan_logo_")
            ziel = Path(self._logo_tmp.name) / f"logo.{endung}"
            ziel.write_bytes(logo["daten"])
            self.logo_pfad = str(ziel)

    # ------------------------------------------------------------------
    # Kartenebenen
    # ------------------------------------------------------------------
    def alkis_layer(self) -> QgsVectorLayer:
        """ALKIS-Flurstücke ohne Kartenfilter: Kopie des Projekt-Layers (Stil, Beschriftung) oder neu aus der DB."""
        name = PachtLayerManager.LAYER_ALKIS_AKTUELL
        vorhanden = [l for l in self.project.mapLayersByName(name) if l.isValid()]
        if vorhanden:
            lyr = vorhanden[0].clone()
            lyr.setSubsetString("")
        else:
            uri = self.db.build_qgis_uri(self.db.config.schema_alkis, "v_alkis_flurstuecke_aktuell", "wkb_geometry", "ogc_fid")
            lyr = QgsVectorLayer(uri.uri(False), name, "postgres")
            if not lyr.isValid():
                raise RuntimeError("Der Layer der ALKIS-Flurstücke konnte nicht geladen werden (Datenbankverbindung?).")
            PachtLayerManager(None, self.db)._style_alkis_layer(lyr)
        return lyr

    @staticmethod
    def rahmen_layer(flst: list[dict]) -> QgsVectorLayer:
        """Pachtflächen (beschriftet mit der Los-Bezeichnung) bzw. Flurstücke des Vertrags mit dickem rotem Rand."""
        lose = bool(flst) and "los" in flst[0]
        name = "Pachtflächen des Pachtvertrags" if lose else "Flurstücke des Pachtvertrags"
        lyr = QgsVectorLayer("MultiPolygon?crs=EPSG:25832&field=bezeichnung:string", name, "memory")
        feats = []
        for f in flst:
            if f.get("wkt"):
                feat = QgsFeature(lyr.fields())
                feat.setGeometry(QgsGeometry.fromWkt(f["wkt"]))
                feat["bezeichnung"] = f.get("los") or ""
                feats.append(feat)
        lyr.dataProvider().addFeatures(feats)
        lyr.updateExtents()
        lyr.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({
            "style": "no", "outline_color": RAHMEN_FARBE, "outline_width": RAHMEN_BREITE_MM,
            "outline_width_unit": "MM", "joinstyle": "round",
        })))
        if lose:
            PachtLayerManager(None, None)._apply_label(lyr, '"bezeichnung"', QColor(170, 15, 15), size=8.0, bold=True)
            # Los-Bezeichnung hat Vorrang vor der Flurstücksbeschriftung darunter und wird immer gezeigt
            einst = lyr.labeling().settings()
            einst.priority = 10
            einst.displayAll = True
            lyr.setLabeling(QgsVectorLayerSimpleLabeling(einst))
        return lyr

    @staticmethod
    def gliederung_layer(teilflaechen: list[dict]) -> QgsVectorLayer | None:
        """Teilflächen der Vertragsflurstücke: eigene (an diesen Vertrag verpachtet) rot hinterlegt, alle beschriftet."""
        if not teilflaechen:
            return None
        lyr = QgsVectorLayer("MultiPolygon?crs=EPSG:25832&field=bezeichnung:string&field=eigen:integer",
                             "Gliederung der Vertragsflurstücke", "memory")
        prov = lyr.dataProvider()
        feats = []
        for t in teilflaechen:
            feat = QgsFeature(lyr.fields())
            feat.setGeometry(QgsGeometry.fromWkt(t["wkt"]))
            feat["bezeichnung"] = t["bezeichnung"]
            feat["eigen"] = 1 if t["eigen"] else 0
            feats.append(feat)
        prov.addFeatures(feats)
        lyr.updateExtents()
        wurzel = QgsRuleBasedRenderer.Rule(None)
        for ausdruck, stil in (
            ('"eigen" = 1', {"color": "220,20,20,45", "outline_color": "220,20,20,255", "outline_width": "0.35"}),
            ("ELSE", {"style": "no", "outline_color": "90,90,90,255", "outline_width": "0.25",
                      "outline_style": "dash"}),
        ):
            regel = QgsRuleBasedRenderer.Rule(QgsFillSymbol.createSimple(dict(stil, outline_width_unit="MM")))
            if ausdruck == "ELSE":
                regel.setIsElse(True)
            else:
                regel.setFilterExpression(ausdruck)
            wurzel.appendChild(regel)
        lyr.setRenderer(QgsRuleBasedRenderer(wurzel))
        PachtLayerManager(None, None)._apply_label(lyr, '"bezeichnung"', QColor(60, 60, 60), size=7.0)
        return lyr

    def druck_layer(self, flst: list[dict], vertrag_id: int | None = None) -> list:
        """Kartenebenen in Zeichenreihenfolge (oben zuerst)."""
        rahmen, alkis = self.rahmen_layer(flst), self.alkis_layer()
        gliederung = None
        if vertrag_id is not None and self.inhalt == FLURSTUECKE:  # bei Pachtflächen zeigt der Umriss die Lose
            try:
                gliederung = self.gliederung_layer(GliederungService(self.db).lageplan_teilflaechen(vertrag_id))
            except Exception:  # noqa: BLE001 – ohne Gliederung (z. B. Datenbank-Update fehlt) weiter wie bisher
                gliederung = None
        self._temp_layer = [l for l in (rahmen, gliederung, alkis) if l is not None]  # Referenzen halten
        vektor = [l for l in self.zusatz_layer if not isinstance(l, QgsRasterLayer) and l.name() != alkis.name()]
        # Pachtflächen wie die Flurstücke ohne die Filter der Karte (Kartenfilter, Vertragsliste): alle aktiven Lose
        for i, lyr in enumerate(vektor):
            if lyr.name() == PachtLayerManager.LAYER_PACHT_FLAECHEN and lyr.subsetString() != \
                    PachtLayerManager.PACHT_FLAECHEN_FILTER:
                kopie = lyr.clone()
                kopie.setSubsetString(PachtLayerManager.PACHT_FLAECHEN_FILTER)
                self._temp_layer.append(kopie)
                vektor[i] = kopie
        raster = [l for l in self.zusatz_layer if isinstance(l, QgsRasterLayer)]
        return [rahmen] + ([gliederung] if gliederung else []) + vektor + [alkis] + raster

    def schriftfeld_mm(self) -> tuple[float, float]:
        """Breite und Höhe des Schriftfelds (mm) – mit Logo um die Logozeile höher (Issue #132)."""
        return SCHRIFTFELD_B_MM, SCHRIFTFELD_H_MM + (LOGO_ZEILE_MM if self.logo_pfad else 0.0)

    def plane(self, vertrag_id: int) -> tuple[list[dict], list[Blatt]]:
        """Pachtflächen bzw. Flurstücke (je nach `inhalt`) und die Blätter."""
        flst = (lade_pachtflaechen if self.inhalt == PACHTFLAECHEN else lade_flurstuecke)(self.db, vertrag_id)
        self._gemarkungen = gemarkungsnummern(flst) if self.uebersicht else []
        try:
            self._gemarkung_bbox = lade_gemarkung_ausdehnung(self.db, self._gemarkungen)
        except Exception:  # noqa: BLE001 – ohne ALKIS-Flurstücke kein Übersichtsfenster
            self._gemarkung_bbox = None
        self._uebersicht_mm = uebersicht_groesse(self._gemarkung_bbox) if self._gemarkung_bbox else None
        # Maßstab so, dass Schriftfeld (mit Logozeile) und Übersichtsfenster keine Flächen verdecken
        blaetter = plane_blaetter([Bbox(f["xmin"], f["ymin"], f["xmax"], f["ymax"]) for f in flst],
                                  schriftfeld_mm=self.schriftfeld_mm(), uebersicht_mm=self._uebersicht_mm)
        return flst, blaetter

    @mit_quelle("Lageplan")
    def erzeuge(self, vertrag: dict, ersteller: dict | None, stichtag: date | None = None) -> list[dict]:
        """Rendert alle Blätter und speichert sie als Lageplan-Dokumente. Liefert die Dokument-Dicts."""
        flst, blaetter = self.plane(vertrag["id"])
        if not flst:
            raise RuntimeError(
                f"Der Vertrag {vertrag['vertragsnummer']} hat keine aktiven Pachtflächen." if self.inhalt == PACHTFLAECHEN
                else f"Dem Vertrag {vertrag['vertragsnummer']} sind keine aktuellen ALKIS-Flurstücke zugeordnet."
            )
        self.layers = self.druck_layer(flst, vertrag["id"])
        stichtag = stichtag or date.today()
        zeitstempel = datetime.now().strftime("%Y%m%d-%H%M%S")
        ersteller_text = self.ersteller_text(ersteller)
        docs = []
        for nr, blatt in enumerate(blaetter, start=1):
            blatt_flst = [flst[i] for i in blatt.indizes]
            svg = self.render_svg(vertrag, blatt, blatt_flst, ersteller_text, stichtag, nr, len(blaetter))
            suffix = f"_Blatt{nr}" if len(blaetter) > 1 else ""
            docs.append(
                {
                    "titel": f"Lageplan {vertrag['vertragsnummer']}"
                    + (f" – Blatt {nr} von {len(blaetter)}" if len(blaetter) > 1 else ""),
                    "dateiname": f"Lageplan_{safe_filename(vertrag['vertragsnummer'])}{suffix}_{zeitstempel}.svg",
                    "mime_type": "image/svg+xml",
                    "inhalt": svg,
                    "blatt_nr": nr,
                    "blatt_anzahl": len(blaetter),
                    "ersteller": ersteller_text,
                    "metadaten": {
                        "format": blatt.format,
                        "massstab": blatt.massstab,
                        "inhalt": self.inhalt,
                        **({"pachtflaechen": [f["id"] for f in blatt_flst]} if self.inhalt == PACHTFLAECHEN
                           else {"flurstuecke": [f["flurstueckskennzeichen"] for f in blatt_flst]}),
                        "layer": [l.name() for l in self.layers],
                    },
                }
            )
        self.dokumente.replace_dokumente(vertrag["id"], DOKUMENT_ART, docs)
        return docs

    @staticmethod
    def ersteller_text(ersteller: dict | None) -> str:
        if not ersteller:
            return ""
        return ", ".join(x for x in (ersteller.get("name"), ersteller.get("dienststelle")) if x)

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def build_layout(self, vertrag: dict, blatt: Blatt, flst: list[dict], ersteller_text: str,
                     stichtag: date, blatt_nr: int, blatt_anzahl: int) -> QgsPrintLayout:
        layout = QgsPrintLayout(self.project)
        layout.initializeDefaults()
        layout.setName(f"Lageplan {vertrag['vertragsnummer']}")
        page = layout.pageCollection().page(0)
        hoch = blatt.format == HOCH
        page.setPageSize("A4", QgsLayoutItemPage.Portrait if hoch else QgsLayoutItemPage.Landscape)
        page_b, page_h = (A4_KURZ_MM, A4_LANG_MM) if hoch else (A4_LANG_MM, A4_KURZ_MM)
        rahmen_b, rahmen_h = kartenrahmen_mm(blatt.format)

        # Karte
        karte = QgsLayoutItemMap(layout)
        karte.attemptMove(QgsLayoutPoint(RAND_MM, RAND_MM))
        karte.attemptResize(QgsLayoutSize(rahmen_b, rahmen_h))
        karte.setCrs(QgsCoordinateReferenceSystem("EPSG:25832"))
        karte.setLayers(self.layers)
        karte.setKeepLayerSet(True)
        logo_h = LOGO_ZEILE_MM if self.logo_pfad else 0.0
        feld_h = self.schriftfeld_mm()[1]  # Karte weicht dem ganzen Schriftfeld aus
        cx, cy = kartenmitte(blatt, (SCHRIFTFELD_B_MM, feld_h), uebersicht_mm=self._uebersicht_mm)
        half_w = rahmen_b * blatt.massstab / 1000.0 / 2.0
        half_h = rahmen_h * blatt.massstab / 1000.0 / 2.0
        karte.setExtent(QgsRectangle(cx - half_w, cy - half_h, cx + half_w, cy + half_h))
        karte.setScale(blatt.massstab)
        layout.addLayoutItem(karte)

        # Blattrand: weiße Maske außerhalb des Kartenrahmens (manche SVG-Betrachter ignorieren
        # Clip-Pfade) und darüber der Rahmen selbst
        weiss = {"color": "255,255,255,255", "outline_style": "no"}
        ue = 0.2  # Überlappung unter den Rahmen, vermeidet Kantenglättungs-Säume
        for x, y, b, h in (
            (0, 0, page_b, RAND_MM + ue),
            (0, page_h - RAND_MM - ue, page_b, RAND_MM + ue),
            (0, 0, RAND_MM + ue, page_h),
            (page_b - RAND_MM - ue, 0, RAND_MM + ue, page_h),
        ):
            self._rechteck(layout, x, y, b, h, weiss)
        self._rechteck(layout, RAND_MM, RAND_MM, rahmen_b, rahmen_h,
                       {"style": "no", "outline_color": "0,0,0,255", "outline_width": "0.5"})
        self._uebersicht(layout, flst, page_h)

        # Schriftfeld unten rechts (weiß hinterlegt, bündig im Kartenrahmen), ggf. mit Logozeile darüber
        sx = page_b - RAND_MM - SCHRIFTFELD_B_MM
        sy = page_h - RAND_MM - SCHRIFTFELD_H_MM
        rand = {"color": "255,255,255,255", "outline_color": "0,0,0,255", "outline_width": "0.4"}
        self._rechteck(layout, sx, sy - logo_h, SCHRIFTFELD_B_MM, feld_h, rand)

        pad = 3.0
        if self.logo_pfad:
            self._rechteck(layout, sx, sy - logo_h, SCHRIFTFELD_B_MM, logo_h, rand)  # Trennlinie zur Logozeile
            self._logo(layout, sx + pad, sy - logo_h + LOGO_LUFT_MM, SCHRIFTFELD_B_MM - 2 * pad,
                       logo_h - 2 * LOGO_LUFT_MM)
        # Nordpfeil links oben im Schriftfeld (folgt einer evtl. Kartenrotation)
        nord = QgsLayoutItemPicture(layout)
        nord.setPicturePath(NORDPFEIL_SVG)
        nord.setLinkedMap(karte)
        nord.setNorthMode(QgsLayoutItemPicture.GridNorth)
        nord.attemptMove(QgsLayoutPoint(sx + pad, sy + pad))
        nord.attemptResize(QgsLayoutSize(11.0, 16.0))
        layout.addLayoutItem(nord)

        # Titel + Maßstab rechts neben dem Nordpfeil
        text_x = sx + pad + 14.0
        text_b = SCHRIFTFELD_B_MM - (text_x - sx) - pad
        titel = f"Lageplan zum Pachtvertrag {vertrag['vertragsnummer']}"
        self._label(layout, titel, text_x, sy + pad, text_b, 9.0, 9.0, bold=True)
        self._label(layout, f"Maßstab {fmt_massstab(blatt.massstab)}", text_x, sy + pad + 9.0, text_b, 5.0, 8.0)

        # Maßstabsleiste
        leiste = QgsLayoutItemScaleBar(layout)
        leiste.setStyle("Single Box")
        leiste.setLinkedMap(karte)
        leiste.setUnits(QgsUnitTypes.DistanceMeters)
        leiste.setUnitLabel("m")
        leiste.setNumberOfSegmentsLeft(0)
        leiste.setNumberOfSegments(2)
        leiste.setUnitsPerSegment(self._segment_laenge(blatt.massstab))
        leiste.setHeight(1.5)
        fmt = QgsTextFormat()
        fmt.setFont(QFont("Sans Serif"))
        fmt.setSize(6.5)
        leiste.setTextFormat(fmt)
        leiste.attemptMove(QgsLayoutPoint(text_x, sy + pad + 14.0))
        layout.addLayoutItem(leiste)
        leiste.update()

        # Angaben
        zeilen = [
            f"Gemarkung: {gemarkungen_text(flst)}",
            eintraege_text(flst),
            f"Pachtvertrag: {vertrag['vertragsnummer']}"
            + (f" ({vertrag['paechter_name']})" if vertrag.get("paechter_name") else ""),
            f"Ersteller: {ersteller_text or '–'}",
            f"Datum: {stichtag.strftime('%d.%m.%Y')}"
            + (f"    Blatt {blatt_nr} von {blatt_anzahl}" if blatt_anzahl > 1 else ""),
        ]
        info_y = sy + pad + 22.0
        self._label(layout, "\n".join(zeilen), sx + pad, info_y, SCHRIFTFELD_B_MM - 2 * pad,
                    SCHRIFTFELD_H_MM - (info_y - sy) - pad, 7.0)
        return layout

    def render_svg(self, vertrag: dict, blatt: Blatt, flst: list[dict], ersteller_text: str,
                   stichtag: date, blatt_nr: int, blatt_anzahl: int) -> bytes:
        layout = self.build_layout(vertrag, blatt, flst, ersteller_text, stichtag, blatt_nr, blatt_anzahl)
        settings = QgsLayoutExporter.SvgExportSettings()
        settings.forceVectorOutput = True
        settings.exportMetadata = False
        # Beschriftungen als echter (durchsuchbarer) SVG-Text statt Kurvenpfaden
        settings.textRenderFormat = Qgis.TextRenderFormat.AlwaysText
        with tempfile.TemporaryDirectory(prefix="lageplan_") as tmp:
            ziel = Path(tmp) / "lageplan.svg"
            result = QgsLayoutExporter(layout).exportToSvg(str(ziel), settings)
            if result != QgsLayoutExporter.Success or not ziel.exists():
                raise RuntimeError(f"SVG-Export des Lageplans fehlgeschlagen (Code {result}).")
            return ziel.read_bytes()

    def umriss_layer(self) -> QgsVectorLayer | None:
        """Gemarkungsumriss(e) für das Übersichtsfenster – je Gemarkungsauswahl nur einmal aus der DB gebildet."""
        if self._umriss_fuer != self._gemarkungen:
            self._umriss_fuer = list(self._gemarkungen)
            self._umriss_layer = None
            try:
                umrisse = lade_gemarkung_umrisse(self.db, self._gemarkungen)
            except Exception:  # noqa: BLE001
                umrisse = []
            if umrisse:
                lyr = QgsVectorLayer("MultiPolygon?crs=EPSG:25832", "Gemarkung (Übersicht)", "memory")
                feats = []
                for wkt in umrisse:
                    feat = QgsFeature(lyr.fields())
                    feat.setGeometry(QgsGeometry.fromWkt(wkt))
                    feats.append(feat)
                lyr.dataProvider().addFeatures(feats)
                lyr.updateExtents()
                lyr.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({
                    "color": "245,245,245,255", "outline_color": "60,60,60,255", "outline_width": "0.3",
                    "outline_width_unit": "MM", "joinstyle": "round"})))
                self._umriss_layer = lyr
        return self._umriss_layer

    @staticmethod
    def marker_layer(flst: list[dict]) -> QgsVectorLayer:
        """Rote Marker an der Lage der Pachtflächen bzw. Flurstücke (Punkt auf der Fläche)."""
        lyr = QgsVectorLayer("Point?crs=EPSG:25832", "Lage (Übersicht)", "memory")
        feats = []
        for f in flst:
            if f.get("wkt"):
                punkt = QgsGeometry.fromWkt(f["wkt"]).pointOnSurface()
                if not punkt.isEmpty():
                    feat = QgsFeature(lyr.fields())
                    feat.setGeometry(punkt)
                    feats.append(feat)
        lyr.dataProvider().addFeatures(feats)
        lyr.updateExtents()
        lyr.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple({
            "name": "circle", "color": RAHMEN_FARBE, "size": "2.4", "size_unit": "MM",
            "outline_color": "255,255,255,255", "outline_width": "0.3", "outline_width_unit": "MM"})))
        return lyr

    def _uebersicht(self, layout, flst: list[dict], page_h: float):
        """Übersichtsfenster unten links im Kartenrahmen (Issue #261): Gemarkungsumriss und rote Marker, ohne Text."""
        if not self._uebersicht_mm or not self._gemarkung_bbox:
            return None
        umriss = self.umriss_layer()
        if umriss is None:
            return None
        marker = self.marker_layer(flst)
        self._temp_layer += [umriss, marker]  # Referenzen halten, bis exportiert ist
        b, h = self._uebersicht_mm
        x, y = RAND_MM, page_h - RAND_MM - h
        self._rechteck(layout, x, y, b, h,
                       {"color": "255,255,255,255", "outline_color": "0,0,0,255", "outline_width": "0.4"})
        karte = QgsLayoutItemMap(layout)
        karte.setId("uebersicht")
        karte.attemptMove(QgsLayoutPoint(x + UEBERSICHT_PAD_MM, y + UEBERSICHT_PAD_MM))
        karte.attemptResize(QgsLayoutSize(b - 2 * UEBERSICHT_PAD_MM, h - 2 * UEBERSICHT_PAD_MM))
        karte.setCrs(QgsCoordinateReferenceSystem("EPSG:25832"))
        karte.setLayers([marker, umriss])
        karte.setKeepLayerSet(True)
        karte.setFrameEnabled(False)
        karte.setBackgroundEnabled(False)
        bb = self._gemarkung_bbox
        karte.zoomToExtent(QgsRectangle(bb.xmin, bb.ymin, bb.xmax, bb.ymax))
        layout.addLayoutItem(karte)
        return karte

    def _logo(self, layout, x: float, y: float, b: float, h: float):
        """Logo in den Rahmen einpassen: so groß wie möglich, Seitenverhältnis bleibt, mittig."""
        bild = QgsLayoutItemPicture(layout)
        bild.setId("logo")
        bild.setResizeMode(QgsLayoutItemPicture.Zoom)
        bild.setPictureAnchor(QgsLayoutItem.Middle)
        bild.setPicturePath(self.logo_pfad, QgsLayoutItemPicture.FormatSVG if self.logo_pfad.endswith(".svg")
                            else QgsLayoutItemPicture.FormatRaster)
        bild.attemptMove(QgsLayoutPoint(x, y))
        bild.attemptResize(QgsLayoutSize(b, h))
        layout.addLayoutItem(bild)
        return bild

    @staticmethod
    def _segment_laenge(massstab: int) -> float:
        """Runde Segmentlänge, sodass die Leiste mit 2 Segmenten etwa 30–40 mm lang ist."""
        ziel_m = massstab * 0.018  # ~18 mm je Segment
        kandidaten = sorted(s * z for s in (1, 2, 2.5, 5) for z in (1, 10, 100, 1000, 10000))
        return float(next((k for k in kandidaten if k >= ziel_m), kandidaten[-1]))

    @staticmethod
    def _rechteck(layout, x: float, y: float, b: float, h: float, symbol: dict):
        shape = QgsLayoutItemShape(layout)
        shape.setShapeType(QgsLayoutItemShape.Rectangle)
        shape.setSymbol(QgsFillSymbol.createSimple(symbol))
        shape.attemptMove(QgsLayoutPoint(x, y))
        shape.attemptResize(QgsLayoutSize(b, h))
        layout.addLayoutItem(shape)
        return shape

    @staticmethod
    def _label(layout, text: str, x: float, y: float, b: float, h: float, size: float, bold: bool = False):
        lbl = QgsLayoutItemLabel(layout)
        lbl.setText(text)
        fmt = QgsTextFormat()
        font = QFont("Sans Serif")
        font.setBold(bold)
        fmt.setFont(font)
        fmt.setSize(size)
        fmt.setColor(QColor(0, 0, 0))
        lbl.setTextFormat(fmt)
        lbl.setMargin(0)
        lbl.attemptMove(QgsLayoutPoint(x, y))
        lbl.attemptResize(QgsLayoutSize(b, h))
        layout.addLayoutItem(lbl)
        return lbl
