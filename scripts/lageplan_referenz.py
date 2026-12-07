#!/usr/bin/env python3
"""
Referenzbilder für den Bildvergleich Lageplan Plugin ↔ Web (#339): Lagepläne des Demobestands Musterstadt, gesetzt mit
dem QGIS-Layout des Plugins (core/lageplan.py) und als PNG (100 dpi) gerendert.

    make lageplan-referenz     # temporärer Demo-Container (Port 55433), schreibt <Pachtverwaltung-Web>/server/tests/referenz/lageplan_*.png

Läuft nur gegen den Demobestand (bricht sonst ab) und liest nur. Braucht die QGIS-Python-Bindungen (wie `make test`).
Der Servertest tests/test_lageplan_bildvergleich.py setzt dieselben Lagepläne mit dem Renderer der Web-Anwendung und
vergleicht Format, Maßstab, Seitenbild und die Lage der roten Umrisse.
"""
import json
import os
import sys
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "qgis_plugin"))

from qgis.core import QgsApplication, QgsLayoutExporter, QgsProject  # noqa: E402
from qgis.PyQt.QtCore import QSize  # noqa: E402

#: Fälle: Vertrag und Inhalt (Einstellung „lageplan.inhalt“) – dieselben im Servertest
FAELLE = [("PV-2024-001", "PACHTFLAECHEN"), ("PV-2025-002", "PACHTFLAECHEN"), ("PV-2023-003", "PACHTFLAECHEN"),
          ("PV-2024-001", "FLURSTUECKE")]
ERSTELLER = "Maria Muster, Liegenschaften"
STICHTAG = date(2026, 11, 28)
DPI = 100
DEMO_GEMARKUNG = "Musterstadt"


def dateiname(nummer: str, inhalt: str, blatt: int) -> str:
    return f"lageplan_{nummer}_{inhalt}_{blatt}.png"


def main() -> None:
    if "POSTGRES_PORT" not in os.environ:
        raise SystemExit("Bitte über `make lageplan-referenz` aufrufen (temporärer Demo-Container).")
    app = QgsApplication([], False)
    app.initQgis()
    from kommunal_pacht.core import lageplan as lp
    from kommunal_pacht.core.db import DatabaseManager

    db = DatabaseManager()
    with db.get_cursor() as cur:
        cur.execute("SELECT COUNT(*) FILTER (WHERE bezeichnung ILIKE %s) AS demo, COUNT(*) AS alle "
                    "FROM public.ax_gemarkung;", (f"%{DEMO_GEMARKUNG}%",))
        r = cur.fetchone()
    if not r["demo"] or r["demo"] != r["alle"]:
        raise SystemExit("Abbruch: nicht der Demobestand Musterstadt – Referenzen nur aus Demodaten.")

    # Referenzen gehören der Web-Anwendung: Klon von Pachtverwaltung-Web (PACHT_WEB_REPO, Vorgabe daneben)
    ziel = Path(os.environ.get("PACHT_WEB_REPO", REPO.parent / "Pachtverwaltung-Web")) / "server" / "tests" / "referenz"
    ziel.mkdir(parents=True, exist_ok=True)
    angaben = {}
    for nummer, inhalt in FAELLE:
        with db.get_cursor() as cur:
            cur.execute("""SELECT v.id, v.vertragsnummer,
                                  p.nachname_oder_firma || COALESCE(', ' || p.vorname, '') AS paechter_name
                           FROM pacht.vertrag v LEFT JOIN pacht.partei p ON p.id = v.paechter_id
                           WHERE v.vertragsnummer = %s;""", (nummer,))
            vertrag = dict(cur.fetchone())
        gen = lp.LageplanGenerator(db, None, QgsProject.instance(), logo=None, inhalt=inhalt, uebersicht=True)
        flst, blaetter = gen.plane(vertrag["id"])
        gen.layers = gen.druck_layer(flst, vertrag["id"])
        for nr, blatt in enumerate(blaetter, start=1):
            layout = gen.build_layout(vertrag, blatt, [flst[i] for i in blatt.indizes], ERSTELLER, STICHTAG, nr,
                                      len(blaetter))
            breite, hoehe = (210, 297) if blatt.format == lp.HOCH else (297, 210)
            bild = QgsLayoutExporter(layout).renderPageToImage(0, QSize(round(breite / 25.4 * DPI),
                                                                        round(hoehe / 25.4 * DPI)))
            name = dateiname(nummer, inhalt, nr)
            bild.save(str(ziel / name), "PNG")
            angaben[name] = {"format": blatt.format, "massstab": blatt.massstab, "blaetter": len(blaetter)}
            print(name, angaben[name])
    (ziel / "lageplan.json").write_text(json.dumps(angaben, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    app.exitQgis()


if __name__ == "__main__":
    main()
