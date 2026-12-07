# -*- coding: utf-8 -*-
"""
Parallelbetrieb mit der Web-Anwendung (Issue #273, Konzept im Repository Pachtverwaltung-Web: docs/konzept/qgis-freie-version.md Kap. 5 und 14).

Sobald die Web-Anwendung das Schema einer Datenbank pflegt (Tabelle pacht_migration.angewendet vorhanden), ändert das
Plugin das Schema nicht mehr selbst – auch nicht mit Eigentümerrechten. Es prüft nur noch lesend, ob der Stand zu
dieser Plugin-Version passt (Versionsmarken der Fachdienste):

- passt alles: normale Arbeit, Hinweis auf den Parallelbetrieb,
- passt etwas nicht, oder steht in den Einstellungen plugin.modus = nur_lesen (Ablösung, Phase 6): **nur lesen**.
  Die Datenbanksitzungen des Plugins werden dann schreibgeschützt (default_transaction_read_only), sodass auch ein
  übersehener Schreibweg nichts ändern kann.

Unabhängig davon: Hat die Anmeldung nur Leserechte (Datenbankrolle pacht_lesen, Core #9), arbeitet das Plugin ebenfalls
nur lesend – durchgesetzt hat das dann schon die Datenbank.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable

#: Einstellung in pacht.einstellung: „nur_lesen“ schaltet das Plugin ausdrücklich auf nur lesen
KEY_MODUS = "plugin.modus"
NUR_LESEN = "nur_lesen"


@dataclass
class Zustand:
    parallel: bool = False
    nur_lesen: bool = False
    #: Fachdienste, deren Schema-Stand nicht zu dieser Plugin-Version passt
    abweichend: list[str] = field(default_factory=list)
    ausdruecklich: bool = False
    #: Anmeldung nur mit Leserechten (Rolle pacht_lesen, Core #9)
    leserechte: bool = False

    def meldung(self) -> str:
        if self.leserechte:
            return ("Nur lesen: Diese Anmeldung hat nur Leserechte (Datenbankrolle pacht_lesen). Das Plugin zeigt die "
                    "Daten an, ändert aber nichts. Für Änderungen eine Anmeldung der Rolle pacht_arbeitsplatz verwenden.")
        if not self.parallel:
            return ""
        if not self.nur_lesen:
            return ("Parallelbetrieb mit der Web-Anwendung: Das Datenbankschema wird zentral gepflegt; "
                    "das Plugin ändert es nicht (Bedienungsanleitung Kap. 10.3).")
        if self.ausdruecklich:
            return ("Nur lesen: Diese Datenbank wird inzwischen mit der Web-Anwendung bearbeitet. "
                    "Das Plugin zeigt die Daten weiter an, ändert aber nichts (Bedienungsanleitung Kap. 10.3).")
        return ("Nur lesen: Der Stand der Datenbank passt nicht zu dieser Plugin-Version ("
                + ", ".join(self.abweichend) + "). Bitte die Administration bitten, die Migrationen der "
                "Web-Anwendung einzuspielen bzw. die passende Plugin-Version zu installieren (Bedienungsanleitung Kap. 10.3).")

    def kurztext(self) -> str:
        if self.leserechte:
            return "nur lesen"
        return "" if not self.parallel else ("nur lesen" if self.nur_lesen else "Parallelbetrieb")


def pruefen(db, dienste: Iterable[tuple[str, Callable[[], bool]]]) -> Zustand:
    """Betriebsart ermitteln – nur lesende Abfragen. `dienste`: (Bezeichnung, schema_aktuell) je Fachdienst."""
    with db.get_cursor() as cur:
        cur.execute("SELECT to_regclass('pacht_migration.angewendet') IS NOT NULL AS parallel, "
                    "to_regclass('pacht.einstellung') IS NOT NULL AS einstellung, "
                    "to_regclass('pacht.vertrag') IS NOT NULL "
                    "AND NOT has_table_privilege('pacht.vertrag', 'UPDATE') AS leserechte;")
        r = cur.fetchone()
        leserechte = bool(r["leserechte"])
        if not r["parallel"]:
            return Zustand(nur_lesen=leserechte, leserechte=leserechte)
        modus = ""
        if r["einstellung"]:
            cur.execute("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", (KEY_MODUS,))
            m = cur.fetchone()
            modus = (m["wert"] if m else "") or ""
    abweichend = []
    for name, aktuell in dienste:
        try:
            if not aktuell():
                abweichend.append(name)
        except Exception:  # noqa: BLE001 – nicht prüfbar zählt als abweichend
            abweichend.append(name)
    ausdruecklich = modus == NUR_LESEN
    return Zustand(parallel=True, nur_lesen=bool(abweichend) or ausdruecklich or leserechte, abweichend=abweichend,
                   ausdruecklich=ausdruecklich, leserechte=leserechte)
