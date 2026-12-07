# -*- coding: utf-8 -*-
"""Kartenfilter im QGIS-Plugin: Regeln aus dem Kern (pachtkern.kartenfilter), dazu Gebiete aus QgsGeometry."""

import pachtkern.kartenfilter as _kern

# alle Namen des Kern-Moduls, auch die mit Unterstrich (der Plugin-Code nutzt einzelne davon)
globals().update({_k: _v for _k, _v in vars(_kern).items() if not _k.startswith("__")})


def gebiete_wkt(geometrien: list, modus: str = SCHNEIDET, max_zeichen: int = 400_000) -> str:
    """Gebiete (QgsGeometry, EPSG:25832) zu einer WKT vereinigen – bei „liegt ganz in“ um TOLERANZ_M gepuffert,
    bei Bedarf vereinfacht, bis die WKT höchstens `max_zeichen` lang ist."""
    from qgis.core import QgsGeometry

    geos = [g for g in geometrien if g is not None and not g.isEmpty()]
    if not geos:
        return ""
    g = QgsGeometry.unaryUnion(geos) if len(geos) > 1 else QgsGeometry(geos[0])
    if modus == VOLLSTAENDIG:
        g = g.buffer(TOLERANZ_M, 8)
    wkt = g.asWkt(2)
    toleranz = 0.5
    while len(wkt) > max_zeichen and toleranz <= 64:
        wkt = g.simplify(toleranz).asWkt(2)
        toleranz *= 2
    return wkt
