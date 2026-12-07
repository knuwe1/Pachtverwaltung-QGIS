# -*- coding: utf-8 -*-
"""Statistik in der Karte im QGIS-Plugin: Themen und Legenden aus dem Kern (pachtkern.statistik_karte), dazu die
QGIS-Layer (Abfragelayer, Layerbaum, GeoPackage-Export)."""

from pathlib import Path

import pachtkern.statistik_karte as _kern

# alle Namen des Kern-Moduls, auch die mit Unterstrich (der Plugin-Code nutzt einzelne davon)
globals().update({_k: _v for _k, _v in vars(_kern).items() if not _k.startswith("__")})
from pachtkern.statistik_karte import StatistikKarteService as _KernStatistikKarteService


class StatistikKarteService(_KernStatistikKarteService):
    def _renderer(self, t: Kartenthema, legende: list[dict]):
        from qgis.core import QgsCategorizedSymbolRenderer, QgsFillSymbol, QgsRendererCategory

        kategorien = []
        for k in legende:
            symbol = QgsFillSymbol.createSimple({"color": k["farbe"], "outline_color": "#555555", "outline_width": "0.2"})
            kategorien.append(QgsRendererCategory(None if k["klasse"] == "(ohne)" else k["klasse"], symbol,
                                                  f"{k['klasse']} ({k['anzahl']})"))
        return QgsCategorizedSymbolRenderer("klasse", kategorien)

    def layer(self, t: Kartenthema | str):
        """Neuer, gestalteter Abfragelayer zum Thema (noch nicht im Projekt)."""
        from qgis.core import QgsDataSourceUri, QgsVectorLayer, QgsWkbTypes

        t = thema(t) if isinstance(t, str) else t
        cfg = self.db.config
        uri = QgsDataSourceUri()
        self.db.verbindung_setzen(uri)  # mit authcfg statt Passwort (#446)
        uri.setDataSource("", "(" + " ".join(self.sql(t).split()) + ")", "geom", "", "id")
        uri.setSrid(str(cfg.srid))
        uri.setWkbType(QgsWkbTypes.MultiPolygon)
        lyr = QgsVectorLayer(uri.uri(False), self.layername(t), "postgres")
        if not lyr.isValid():
            raise RuntimeError(f"Der Layer „{t.titel}“ ließ sich nicht laden.")
        lyr.setRenderer(self._renderer(t, self.legende(t)))
        lyr.setOpacity(t.deckkraft)
        lyr.setReadOnly(True)
        return lyr

    def in_karte(self, t: Kartenthema | str):
        """Thema als Layer in die Gruppe „Statistik“ legen (ein vorhandener Layer des Themas wird ersetzt)."""
        from qgis.core import QgsProject

        t = thema(t) if isinstance(t, str) else t
        lyr = self.layer(t)
        self.aus_karte(t)
        projekt = QgsProject.instance()
        wurzel = projekt.layerTreeRoot()
        gruppe = wurzel.findGroup(GRUPPE) or wurzel.insertGroup(0, GRUPPE)
        projekt.addMapLayer(lyr, False)
        gruppe.insertLayer(0, lyr)
        return lyr

    def in_karte_vorhanden(self, t: Kartenthema | str) -> bool:
        from qgis.core import QgsProject

        return bool(QgsProject.instance().mapLayersByName(self.layername(t)))

    def aus_karte(self, t: Kartenthema | str | None = None) -> int:
        """Layer des Themas (None: alle Statistik-Layer) aus dem Projekt nehmen; leere Gruppe entfernen."""
        from qgis.core import QgsProject

        projekt = QgsProject.instance()
        namen = [self.layername(t)] if t is not None else [self.layername(x) for x in THEMEN]
        ids = [lyr.id() for n in namen for lyr in projekt.mapLayersByName(n)]
        if ids:
            projekt.removeMapLayers(ids)
        gruppe = projekt.layerTreeRoot().findGroup(GRUPPE)
        if gruppe is not None and not gruppe.children():
            projekt.layerTreeRoot().removeChildNode(gruppe)
        return len(ids)

    def export_gpkg(self, themen: list[Kartenthema | str], pfad: str | Path) -> dict[str, int]:
        """Themen als Layer in ein GeoPackage schreiben (mit Darstellung als Standardstil); Anzahl Flächen je Thema."""
        from qgis.core import QgsProject, QgsVectorFileWriter, QgsVectorLayer

        pfad = Path(pfad)
        if pfad.exists():
            pfad.unlink()
        ergebnis = {}
        for t in themen:
            t = thema(t) if isinstance(t, str) else t
            quelle = self.layer(t)
            optionen = QgsVectorFileWriter.SaveVectorOptions()
            optionen.driverName = "GPKG"
            optionen.layerName = t.code
            optionen.fileEncoding = "UTF-8"
            optionen.actionOnExistingFile = (QgsVectorFileWriter.CreateOrOverwriteLayer if pfad.exists()
                                             else QgsVectorFileWriter.CreateOrOverwriteFile)
            fehler = QgsVectorFileWriter.writeAsVectorFormatV3(quelle, str(pfad), QgsProject.instance().transformContext(),
                                                               optionen)
            if fehler[0] != QgsVectorFileWriter.NoError:
                raise RuntimeError(f"„{t.titel}“ ließ sich nicht schreiben: {fehler[1]}")
            ergebnis[t.code] = quelle.featureCount()
            ziel = QgsVectorLayer(f"{pfad}|layername={t.code}", t.titel, "ogr")
            ziel.setRenderer(quelle.renderer().clone())
            ziel.setOpacity(t.deckkraft)
            # Darstellung als Standardstil ins GeoPackage (neuere QGIS-Versionen kennen dafür …V2)
            speichern = getattr(ziel, "saveStyleToDatabaseV2", None) or ziel.saveStyleToDatabase
            speichern(t.code, t.titel, True, "")
            del ziel, quelle  # Datei freigeben, bevor der nächste Layer geschrieben wird
        return ergebnis
