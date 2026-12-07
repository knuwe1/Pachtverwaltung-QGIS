# -*- coding: utf-8 -*-
"""
Rückfrage „Jahrespacht anpassen“ nach Flächenänderungen (Issue #90, #91, #110): je betroffenem Vertrag den Betrag
am Vertrag anpassen – ohne Pachtzinsberechnung die Jahrespacht, sonst nur eine vorhandene Pauschalpacht.
"""

from qgis.PyQt.QtWidgets import QInputDialog


def jahrespacht_abfragen(parent, vertraege: list[dict], pachtzins_berechnet: bool, anlass: str) -> dict:
    """
    `vertraege`: dicts mit vertrag_id, vertragsnummer, pachtzins_pauschal_eur. Liefert {vertrag_id: neuer Betrag
    (None = keine Angabe)} nur für geänderte Beträge; Abbrechen lässt den Betrag unverändert.
    """
    pacht_neu = {}
    for k in {v["vertrag_id"]: v for v in vertraege}.values():
        bisher = k["pachtzins_pauschal_eur"]
        if pachtzins_berechnet and bisher is None:
            continue  # berechneter Pachtzins folgt der Fläche
        art = "Pauschalpacht" if pachtzins_berechnet else "Jahrespacht"
        betrag, ok = QInputDialog.getDouble(
            parent, f"{art} anpassen",
            f"Vertrag {k['vertragsnummer']}: {anlass}\n"
            f"{art} (bisher {float(bisher or 0):.2f} €; Abbrechen = unverändert):",
            float(bisher or 0), 0.0, 10_000_000.0, 2,
        )
        if ok and round(betrag, 2) != round(float(bisher or 0), 2):
            pacht_neu[k["vertrag_id"]] = None if betrag == 0 and not pachtzins_berechnet else round(betrag, 2)
    return pacht_neu
