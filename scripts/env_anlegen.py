#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Legt .env für den Datenbank-Container der Entwicklung an (#448), wenn sie fehlt; `make up` ruft es auf.

docker-compose.yml hat kein Vorgabe-Passwort mehr. Die Werte kommen aus .env.example, die Passwörter so:
- POSTGRES_PASSWORD: bei neuem Daten-Volume ein Zufallswert; gibt es das Volume schon (--bestand), das bisherige
  Vorgabe-Passwort, mit dem es angelegt wurde – sonst passte die .env nicht zur vorhandenen Datenbank.
- PGADMIN_PASSWORD: immer ein Zufallswert.
Die Datei ist nur für den eigenen Benutzer lesbar. Eine vorhandene .env bleibt unverändert.
"""

import argparse
import os
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parent.parent
#: Vorgabe bis #448; damit wurden bestehende Volumes angelegt (öffentlich bekannt, nur für Entwicklung und Test)
BISHERIGES_PASSWORT = "pacht_geheim"


def inhalt(vorlage: str, bestand: bool) -> str:
    werte = {"POSTGRES_PASSWORD": BISHERIGES_PASSWORT if bestand else secrets.token_urlsafe(18),
             "PGADMIN_PASSWORD": secrets.token_urlsafe(18)}
    zeilen = []
    for zeile in vorlage.splitlines():
        schluessel = zeile.split("=", 1)[0].strip()
        zeilen.append(f"{schluessel}={werte[schluessel]}" if schluessel in werte and "=" in zeile else zeile)
    return "\n".join(zeilen) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bestand", action="store_true", help="das Daten-Volume gibt es schon")
    args = parser.parse_args()
    ziel = ROOT / ".env"
    if ziel.exists():
        return
    text = inhalt((ROOT / ".env.example").read_text(encoding="utf-8"), args.bestand)
    fd = os.open(ziel, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    if args.bestand:
        print(".env angelegt: vorhandene Datenbank, POSTGRES_PASSWORD ist das bisherige Vorgabe-Passwort. "
              "Ein eigenes Passwort: in der Datenbank ändern (ALTER ROLE) und in .env eintragen.")
    else:
        print(".env angelegt mit Zufallspasswörtern (nur für diesen Benutzer lesbar).")


if __name__ == "__main__":
    main()
