# -*- coding: utf-8 -*-
"""
Vorgangsauszug als PDF (Plugin): der Inhalt kommt aus core/vorgang_auszug.py (gemeinsam mit der Web-Anwendung,
#312), gesetzt wie der Statistik-Bericht (statistik_bericht).
"""

from pachtkern.vorgang_auszug import auszug_csv, auszug_html  # noqa: F401 – Schnittstelle für den Vorgangsdialog
from . import statistik_bericht as sb


def auszug_pdf(rumpf_html: str, v, gemeinde: str = "") -> bytes:
    fuss = f"Vorgangsauszug {v.vorgangsnummer}" + (f" – {gemeinde}" if gemeinde else "")
    return sb.bericht_pdf(rumpf_html, fuss)
