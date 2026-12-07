#!/usr/bin/env python3
"""
Referenz-PDFs für den Bildvergleich Plugin ↔ Web (#310): die Grundgerüste aller Vertragsarten mit den Musterwerten
(Demobestand Musterstadt), gesetzt mit dem Qt-Satz des Plugins (core/vertragstext_satz.pdf).

    python3 scripts/vertragstext_referenz.py      # schreibt <Pachtverwaltung-Web>/server/tests/referenz/vertragstext_<ART>.pdf

Braucht die QGIS-Python-Bindungen (wie `make test`). Der Servertest tests/test_vertragstext_bildvergleich.py setzt
dieselben Inhalte mit WeasyPrint und vergleicht Seitenzahl, Text und Seitenbild.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "qgis_plugin"))
sys.path.insert(0, str(REPO / "server" / "tests"))

from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from vertragstext_muster import ARTEN, satz  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
from kommunal_pacht.core import vertragstext_satz as vs  # noqa: E402

# Referenzen gehören der Web-Anwendung: Klon von Pachtverwaltung-Web (PACHT_WEB_REPO, Vorgabe daneben)
ziel = Path(os.environ.get("PACHT_WEB_REPO", REPO.parent / "Pachtverwaltung-Web")) / "server" / "tests" / "referenz"
ziel.mkdir(parents=True, exist_ok=True)
for art in ARTEN:
    (ziel / f"vertragstext_{art}.pdf").write_bytes(vs.pdf(satz(art)))
    print(f"vertragstext_{art}.pdf")
