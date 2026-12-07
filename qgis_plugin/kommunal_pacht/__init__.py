# -*- coding: utf-8 -*-
"""
Kommunale Pachtverwaltung (ALKIS / PostNAS) - PyQGIS Plugin
"""
from pathlib import Path as _Path
import sys as _sys

_HIER = _Path(__file__).resolve().parent


def _kern_einbinden() -> None:
    """Kern-Paket pachtkern (#426) auffindbar machen: im Plugin-ZIP unter _kern/, in der Entwicklung (Plugin aus dem
    Repository verlinkt, `make install-plugin`) aus kern/ des Repositorys."""
    for kandidat in (_HIER / "_kern", _HIER.parents[1] / "kern"):
        if (kandidat / "pachtkern" / "__init__.py").is_file():
            if str(kandidat) not in _sys.path:
                _sys.path.insert(0, str(kandidat))
            break
    from pachtkern import pdf_lesen

    pdf_lesen.VENDOR_DIR = _HIER / "vendor"  # mitgelieferte OCR-Komponenten (scripts/vendor_ocr.py)


_kern_einbinden()


def classFactory(iface):
    """Lädt die Plugin-Klasse KommunalPachtPlugin in QGIS."""
    from .plugin import KommunalPachtPlugin
    return KommunalPachtPlugin(iface)
