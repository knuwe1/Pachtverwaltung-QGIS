# -*- coding: utf-8 -*-
"""
Erzeugt standardisierte PostGIS-Layer in einer eigenen Layer-Gruppe
"Kommunale Pachtverwaltung (EPSG:25832)" im aktuellen QGIS-Projekt:
1. ALKIS-Fortführungs-Konflikte (untergegangene Flurstücke in aktiven Verträgen) - ROT
2. Pachtflächen / Teilflächen (pacht.pacht_flaeche, direkt in QGIS editierbar!) - GRÜN/GELB
3. Verschnittene Flurstücks-Anteile (pacht.pacht_flurstueck_ref) - BLAU GESTRICHELT
4. ALKIS Flurstücke aktuell (public.v_alkis_flurstuecke_aktuell) - SCHWARZ/GRAU
5. Teilflächen (Gliederung) geteilter Flurstücke (pacht.v_teilflaeche, Issue #90) - Umrisse, unverpachtet gestrichelt
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFillSymbol,
    QgsPalLayerSettings,
    QgsProject,
    QgsRuleBasedRenderer,
    QgsSingleSymbolRenderer,
    QgsSnappingConfig,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsTolerance,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from .db import DatabaseManager


class PachtLayerManager:
    """Lädt, stylt und verwaltet die Fachschalen-Layer in QGIS."""

    GROUP_NAME = "Kommunale Pachtverwaltung (EPSG:25832)"
    LAYER_ALKIS_AKTUELL = "ALKIS Flurstücke (aktuell)"
    LAYER_PACHT_FLAECHEN = "Pachtflächen / Schläge (editierbar)"
    LAYER_FORTFUEHRUNG = "WARNUNG: ALKIS-Fortführung (Altbestand untergegangen)"
    LAYER_DOPPELVERPACHTUNG = "WARNUNG: Doppelverpachtung / Überlappung"
    LAYER_TEILFLAECHEN = "Teilflächen (Gliederung)"
    #: beendete Pachtflächen (Issue #75) erscheinen nicht in der Karte
    PACHT_FLAECHEN_FILTER = '"aktiv" = true'

    def __init__(self, iface, db: DatabaseManager):
        self.iface = iface
        self.db = db
        self._zeichenansicht = None  # gesicherte Darstellung während des Zeichnens (Issue #59)
        self.pachtzins_berechnet = False  # Beschriftung mit berechnetem Pachtzins nur bei Berechnung (Issue #91)
        #: Einschränkungen der Pachtflächen in der Karte: passend zum Kartenfilter (SQL auf pacht.pacht_flaeche)
        #: und zu den Verträgen der Vertragsliste (None = alle)
        self._pacht_kartenfilter = ""
        self._pacht_vertraege: list[int] | None = None

    def load_all_layers(self) -> tuple[bool, str]:
        """Lädt alle benötigten PostGIS-Layer in das aktuelle QGIS-Projekt und richtet Snapping ein."""
        project = QgsProject.instance()
        project.setCrs(QgsCoordinateReferenceSystem("EPSG:25832"))

        root = project.layerTreeRoot()
        group = root.findGroup(self.GROUP_NAME)
        if group is None:
            group = root.insertGroup(0, self.GROUP_NAME)

        specs = [
            (
                self.LAYER_FORTFUEHRUNG,
                self.db.config.schema_pacht,
                "v_alkis_fortfuehrung_konflikte",
                "alt_flurstueck_geom",
                "ref_id",
                self._style_fortfuehrung_layer,
            ),
            (
                self.LAYER_DOPPELVERPACHTUNG,
                self.db.config.schema_pacht,
                "v_doppelverpachtung_warnung",
                "geom",
                "konflikt_id",
                self._style_doppelverpachtung_layer,
            ),
            (
                self.LAYER_PACHT_FLAECHEN,
                self.db.config.schema_pacht,
                "pacht_flaeche",
                "geom",
                "id",
                self._style_pacht_flaechen_layer,
            ),
            (
                self.LAYER_TEILFLAECHEN,
                self.db.config.schema_pacht,
                "v_teilflaeche",
                "geom",
                "id",
                self._style_teilflaechen_layer,
            ),
            (
                self.LAYER_ALKIS_AKTUELL,
                self.db.config.schema_alkis,
                "v_alkis_flurstuecke_aktuell",
                "wkb_geometry",
                "ogc_fid",
                self._style_alkis_layer,
            ),
        ]

        loaded_layers = []
        for layer_name, schema, table, geom_col, key_col, style_fn in specs:
            uri = self.db.build_qgis_uri(schema, table, geom_col, key_col)
            existing = project.mapLayersByName(layer_name)
            if existing:
                lyr = existing[0]
                current_subset = lyr.subsetString() if layer_name == self.LAYER_ALKIS_AKTUELL else ""
                # Falls sich die DB-Verbindung (z.B. Port 5432 -> 55432) geändert hat, Datenquelle aktualisieren!
                if lyr.source() != uri.uri(False) or not lyr.isValid():
                    lyr.setDataSource(uri.uri(False), layer_name, "postgres")
                if current_subset:
                    lyr.setSubsetString(current_subset)
                if layer_name == self.LAYER_PACHT_FLAECHEN:
                    lyr.setSubsetString(self.pacht_subset())
                style_fn(lyr)
                lyr.triggerRepaint()
                loaded_layers.append(lyr)
                continue

            lyr = QgsVectorLayer(uri.uri(False), layer_name, "postgres")
            if not lyr.isValid():
                return (
                    False,
                    f"Layer '{layer_name}' ({schema}.{table}) konnte nicht geladen werden.\n"
                    f"Bitte prüfen Sie, ob der PostGIS-Container läuft.",
                )

            if layer_name == self.LAYER_PACHT_FLAECHEN:
                lyr.setSubsetString(self.pacht_subset())
            style_fn(lyr)
            project.addMapLayer(lyr, False)
            group.addLayer(lyr)
            loaded_layers.append(lyr)

        # Snapping auf ALKIS-Flurstücke und Pachtflächen aktivieren (Stützpunkt + Segment, 12 px)
        self._enable_snapping()

        # Auf den ALKIS-Bestand zoomen
        alkis_layer = self.get_layer(self.LAYER_ALKIS_AKTUELL)
        if alkis_layer and alkis_layer.featureCount() > 0:
            self.iface.mapCanvas().setExtent(alkis_layer.extent())
            self.iface.mapCanvas().refresh()

        return True, f"{len(loaded_layers)} Fachschalen-Layer (EPSG:25832) erfolgreich geladen."

    def pacht_subset(self) -> str:
        """Filter des Pachtflächen-Layers: aktive Lose (Issue #75), dazu Kartenfilter und Vertragsliste."""
        teile = [self.PACHT_FLAECHEN_FILTER]
        if self._pacht_kartenfilter:
            teile.append(f"({self._pacht_kartenfilter})")
        if self._pacht_vertraege is not None:
            ids = ",".join(str(int(i)) for i in self._pacht_vertraege)
            teile.append(f'"vertrag_id" IN ({ids})' if ids else "FALSE")
        return " AND ".join(teile)

    def pacht_eingeschraenkt(self) -> list[str]:
        """Wodurch die Pachtflächen in der Karte gerade eingeschränkt sind (für Hinweise)."""
        gruende = []
        if self._pacht_kartenfilter:
            gruende.append("Kartenfilter")
        if self._pacht_vertraege is not None:
            gruende.append("Vertragsliste")
        return gruende

    def pacht_flaechen_filter_sicherstellen(self) -> bool:
        """
        Pachtflächen-Filter setzen bzw. auffrischen – beendete Lose ausblenden (Issue #75, auch in älteren
        QGIS-Projekten ohne Filter), Kartenfilter und Vertragsliste berücksichtigen. Nicht während einer
        Bearbeitung des Layers. True, wenn der Filter geändert wurde.
        """
        lyr = self.get_layer(self.LAYER_PACHT_FLAECHEN)
        soll = self.pacht_subset()
        if lyr is None or lyr.isEditable() or lyr.subsetString() == soll:
            return False
        ok = lyr.setSubsetString(soll)
        lyr.triggerRepaint()
        return ok

    def set_vertrag_filter(self, vertrag_ids) -> bool:
        """Nur die Pachtflächen dieser Verträge zeigen (None = alle) – folgt der Vertragsliste im Navigator."""
        neu = None if vertrag_ids is None else sorted({int(i) for i in vertrag_ids})
        if neu == self._pacht_vertraege:
            return False
        self._pacht_vertraege = neu
        return self.pacht_flaechen_filter_sicherstellen()

    def get_layer(self, name: str):
        layers = QgsProject.instance().mapLayersByName(name)
        return layers[0] if layers else None

    def apply_alkis_filter(self, sql_subset: str = "", zoom_to_filtered: bool = False,
                           pacht_sql: str | None = None) -> tuple[bool, str]:
        """
        Wendet einen SQL-Filterausdruck (Subset-String) auf den Layer 'ALKIS Flurstücke (aktuell)'
        an, um nicht zutreffende Flurstücke in der Kartendarstellung auszublenden (Issue #2).
        Ein leerer String setzt den Filter zurück und blendet wieder alle Flurstücke ein.
        Die Pachtflächen folgen: `pacht_sql` (Filter auf pacht.pacht_flaeche, aus den Regeln abgeleitet), sonst die
        Pachtflächen auf den eingeblendeten Flurstücken.
        """
        lyr = self.get_layer(self.LAYER_ALKIS_AKTUELL)
        if not lyr:
            return (
                False,
                f"Der Layer '{self.LAYER_ALKIS_AKTUELL}' ist noch nicht im Projekt geladen.\n"
                "Bitte klicken Sie zuerst auf 'GIS-Layer laden (EPSG:25832)'.",
            )

        clean_sql = (sql_subset or "").strip()
        ok = lyr.setSubsetString(clean_sql)
        if not ok:
            return (
                False,
                f"Der Filterausdruck konnte von QGIS/PostGIS nicht angewendet werden:\n{clean_sql}",
            )
        if pacht_sql is None:
            # Filter aus Regeln, im Kern geprüft (Core #5); wirkt nur als Subset-String des eigenen Layers
            pacht_sql = (
                '"id" IN (SELECT r.pacht_flaeche_id FROM pacht.pacht_flurstueck_ref r '  # nosec B608
                "WHERE r.status_zuordnung = 'AKTIV' AND r.alkis_gml_id IN "
                f"(SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell WHERE {clean_sql}))"
            ) if clean_sql else ""
        self._pacht_kartenfilter = (pacht_sql or "").strip()
        self.pacht_flaechen_filter_sicherstellen()

        lyr.reload()
        lyr.triggerRepaint()
        if self.iface and self.iface.mapCanvas():
            if zoom_to_filtered and lyr.featureCount() > 0:
                self.iface.mapCanvas().setExtent(lyr.extent())
            self.iface.mapCanvas().refresh()

        count = lyr.featureCount()
        if clean_sql:
            return True, f"ALKIS-Filter aktiv: {count} Flurstück(e) in der Karte eingeblendet."
        return True, f"ALKIS-Filter zurückgesetzt: Alle {count} Flurstücke werden angezeigt."

    def get_current_alkis_filter(self) -> str:
        """Gibt den aktuell auf dem ALKIS-Layer gesetzten SQL-Subset-Filter zurück."""
        lyr = self.get_layer(self.LAYER_ALKIS_AKTUELL)
        if not lyr:
            return ""
        return (lyr.subsetString() or "").strip()

    def refresh_all_layers(self):
        for name in (
            self.LAYER_FORTFUEHRUNG,
            self.LAYER_DOPPELVERPACHTUNG,
            self.LAYER_PACHT_FLAECHEN,
            self.LAYER_TEILFLAECHEN,
            self.LAYER_ALKIS_AKTUELL,
        ):
            lyr = self.get_layer(name)
            if lyr:
                lyr.reload()
                lyr.triggerRepaint()
        if self.iface and self.iface.mapCanvas():
            self.iface.mapCanvas().refresh()

    def zoom_to_vertrag(self, vertrag_id: int):
        """Zoomt auf alle Pachtflächen eines Vertrags und hebt sie hervor."""
        lyr = self.get_layer(self.LAYER_PACHT_FLAECHEN)
        if not lyr:
            return
        lyr.selectByExpression(f'"vertrag_id" = {int(vertrag_id)}')
        if lyr.selectedFeatureCount() > 0:
            self.iface.mapCanvas().zoomToSelected(lyr)
            self.iface.mapCanvas().refresh()

    def zoom_to_pacht_flaeche(self, pacht_flaeche_id: int):
        """Zoomt auf ein einzelnes Pachtlos (Teilfläche oder Vollfläche)."""
        lyr = self.get_layer(self.LAYER_PACHT_FLAECHEN)
        if not lyr:
            return
        lyr.selectByIds([int(pacht_flaeche_id)])
        if lyr.selectedFeatureCount() > 0:
            self.iface.mapCanvas().zoomToSelected(lyr)
            self.iface.mapCanvas().refresh()

    # ------------------------------------------------------------------
    # Zeichenansicht (Issue #59): Orthofoto beim Zeichnen sichtbar halten
    # ------------------------------------------------------------------
    @property
    def zeichenansicht_aktiv(self) -> bool:
        return self._zeichenansicht is not None

    def zeichenansicht_aktivieren(self) -> None:
        """
        Blendet die Füllungen der Fachschalen-Layer und die QGIS-Auswahlfarbe aus; Umrisse und
        Beschriftungen bleiben. So bleibt ein Orthofoto aus dem QGIS-Projekt beim Zeichnen sichtbar.
        """
        if self._zeichenansicht is not None:
            return
        canvas = self.iface.mapCanvas()
        gesichert = {"auswahlfarbe": QColor(canvas.selectionColor()), "renderer": {}}
        for name in (self.LAYER_FORTFUEHRUNG, self.LAYER_DOPPELVERPACHTUNG, self.LAYER_PACHT_FLAECHEN,
                     self.LAYER_TEILFLAECHEN, self.LAYER_ALKIS_AKTUELL):
            lyr = self.get_layer(name)
            if not lyr or not lyr.renderer():
                continue
            gesichert["renderer"][lyr.id()] = lyr.renderer().clone()
            renderer = lyr.renderer().clone()
            for symbol in self._renderer_symbole(renderer):
                self._ohne_fuellung(symbol)
            lyr.setRenderer(renderer)
            lyr.triggerRepaint()
        canvas.setSelectionColor(QColor(0, 0, 0, 0))
        self._zeichenansicht = gesichert
        canvas.refresh()

    def zeichenansicht_beenden(self) -> None:
        """Stellt die vor dem Zeichnen gesicherte Darstellung wieder her."""
        if self._zeichenansicht is None:
            return
        gesichert, self._zeichenansicht = self._zeichenansicht, None
        canvas = self.iface.mapCanvas()
        for layer_id, renderer in gesichert["renderer"].items():
            lyr = QgsProject.instance().mapLayer(layer_id)
            if lyr:  # Layer kann inzwischen entfernt worden sein
                lyr.setRenderer(renderer)
                lyr.triggerRepaint()
        canvas.setSelectionColor(gesichert["auswahlfarbe"])
        canvas.refresh()

    @staticmethod
    def _renderer_symbole(renderer) -> list:
        if isinstance(renderer, QgsSingleSymbolRenderer):
            return [renderer.symbol()]
        if isinstance(renderer, QgsRuleBasedRenderer):
            return [r.symbol() for r in renderer.rootRule().descendants() if r.symbol()]
        return []

    @staticmethod
    def _ohne_fuellung(symbol) -> None:
        for i in range(symbol.symbolLayerCount()):
            sl = symbol.symbolLayer(i)
            if hasattr(sl, "setBrushStyle"):
                sl.setBrushStyle(Qt.NoBrush)

    def _enable_snapping(self):
        project = QgsProject.instance()
        snap_cfg = project.snappingConfig()
        snap_cfg.setEnabled(True)
        snap_cfg.setMode(QgsSnappingConfig.AllLayers)
        snap_cfg.setType(QgsSnappingConfig.VertexAndSegment)
        snap_cfg.setTolerance(12.0)
        snap_cfg.setUnits(QgsTolerance.Pixels)
        project.setSnappingConfig(snap_cfg)

    def _style_alkis_layer(self, layer: QgsVectorLayer):
        symbol = QgsFillSymbol.createSimple(
            {
                "color": "245,245,242,70",
                "outline_color": "60,60,60,255",
                "outline_width": "0.45",
                "outline_style": "solid",
            }
        )
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        self._apply_label(
            layer,
            "concat('Flst. ', \"flurstuecksnummer_kurz\", '\\n', round(\"amtlicheflaeche\" / 10000.0, 2), ' ha')",
            QColor(40, 40, 40),
            size=8.5,
        )

    def _style_teilflaechen_layer(self, layer: QgsVectorLayer):
        """Gliederung geteilter Flurstücke (Issue #90): unverpachtete Teilflächen gestrichelt mit Bezeichnung."""
        root_rule = QgsRuleBasedRenderer.Rule(None)
        for ausdruck, farbe, stil, beschriftung in (
            ("\"status\" = 'UNVERPACHTET'", "110,80,40,255", "dash", "Teilfläche unverpachtet"),
            ("ELSE", "15,70,35,160", "solid", "Teilfläche verpachtet"),
        ):
            symbol = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": farbe,
                                                 "outline_width": "0.5", "outline_style": stil})
            regel = QgsRuleBasedRenderer.Rule(symbol)
            if ausdruck == "ELSE":
                regel.setIsElse(True)
            else:
                regel.setFilterExpression(ausdruck)
            regel.setLabel(beschriftung)
            root_rule.appendChild(regel)
        layer.setRenderer(QgsRuleBasedRenderer(root_rule))
        self._apply_label(layer, "if(\"status\" = 'UNVERPACHTET', \"bezeichnung\", '')", QColor(110, 80, 40), size=8.0)

    def _style_pacht_flaechen_layer(self, layer: QgsVectorLayer):
        root_rule = QgsRuleBasedRenderer.Rule(None)

        # Regel 1: Teilfläche (Schlag schneidet Flurstück) -> Kräftiges Orange/Gelb-Grün mit gestrichelter Innenkante
        sym_teil = QgsFillSymbol.createSimple(
            {
                "color": "243,156,18,120",
                "outline_color": "211,84,0,255",
                "outline_width": "0.85",
                "outline_style": "dash",
            }
        )
        rule_teil = QgsRuleBasedRenderer.Rule(sym_teil)
        rule_teil.setFilterExpression('"ist_teilflaeche" = true')
        rule_teil.setLabel("Pacht-Teilfläche (Teilstück eines ALKIS-Flurstücks)")
        root_rule.appendChild(rule_teil)

        # Regel 2: Vollfläche (Ganzes ALKIS-Flurstück) -> Sattes Kommunal-Grün
        sym_voll = QgsFillSymbol.createSimple(
            {
                "color": "39,174,96,115",
                "outline_color": "20,90,50,255",
                "outline_width": "0.80",
                "outline_style": "solid",
            }
        )
        rule_voll = QgsRuleBasedRenderer.Rule(sym_voll)
        rule_voll.setFilterExpression('"ist_teilflaeche" = false OR "ist_teilflaeche" IS NULL')
        rule_voll.setLabel("Pachtfläche (Ganzes ALKIS-Flurstück)")
        root_rule.appendChild(rule_voll)

        layer.setRenderer(QgsRuleBasedRenderer(root_rule))
        self._beschrifte_pacht_flaechen(layer)

    def _beschrifte_pacht_flaechen(self, layer: QgsVectorLayer):
        ausdruck = "concat(\"los_bezeichnung\", '\\n', round(\"flaeche_gis_m2\" / 10000.0, 2), ' ha'"
        if self.pachtzins_berechnet:
            ausdruck += ", ' (', \"pachtzins_berechnet_eur\", ' €)'"
        self._apply_label(layer, ausdruck + ")", QColor(15, 70, 35), size=9.0, bold=True)

    def set_pachtzins_berechnet(self, berechnet: bool):
        """Stammdaten-Einstellung „Pachtzinsberechnung“ (Issue #91) auf die Beschriftung der Pachtflächen anwenden."""
        if berechnet == self.pachtzins_berechnet:
            return
        self.pachtzins_berechnet = berechnet
        layer = self.get_layer(self.LAYER_PACHT_FLAECHEN)
        if layer is not None:
            self._beschrifte_pacht_flaechen(layer)
            layer.triggerRepaint()

    def _style_fortfuehrung_layer(self, layer: QgsVectorLayer):
        symbol = QgsFillSymbol.createSimple(
            {
                "color": "231,76,60,90",
                "style": "b_diagonal",
                "outline_color": "192,57,43,255",
                "outline_width": "1.1",
                "outline_style": "dash",
            }
        )
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        self._apply_label(
            layer,
            "concat('FORTFÜHRUNG! Alt: ', \"alt_flurstueck_nr\", '\\nNeu: ', \"vorgeschlagene_nachfolger\")",
            QColor(160, 20, 20),
            size=9.0,
            bold=True,
        )

    def _style_doppelverpachtung_layer(self, layer: QgsVectorLayer):
        symbol = QgsFillSymbol.createSimple(
            {
                "color": "155,89,182,160",
                "outline_color": "142,68,173,255",
                "outline_width": "1.2",
            }
        )
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))

    def _apply_label(
        self,
        layer: QgsVectorLayer,
        expression: str,
        color: QColor,
        size: float = 8.5,
        bold: bool = False,
    ):
        settings = QgsPalLayerSettings()
        settings.fieldName = expression
        settings.isExpression = True

        text_format = QgsTextFormat()
        font = QFont("Sans Serif", int(size))
        font.setBold(bold)
        text_format.setFont(font)
        text_format.setSize(size)
        text_format.setColor(color)

        buffer = QgsTextBufferSettings()
        buffer.setEnabled(True)
        buffer.setSize(1.0)
        buffer.setColor(QColor(255, 255, 255))
        text_format.setBuffer(buffer)

        settings.setFormat(text_format)
        layer.setLabelsEnabled(True)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))

