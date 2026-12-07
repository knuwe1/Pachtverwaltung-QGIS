"""Testkopie der Datenbank (Issue #256).

Die Live-Tests laufen nie gegen die echte Datenbank, sondern gegen eine Kopie ``<name>_testlauf`` auf demselben
Server. Die Kopie entsteht zu Beginn des Testlaufs neu und wird am Ende wieder entfernt. So bleiben IDs,
Zeitstempel und Inhalte der echten Datenbank unberührt, auch bei Tests, die eine GeoPackage-Sicherung
wiederherstellen oder zusammenführen.

Kopiert wird
1. per ``CREATE DATABASE … TEMPLATE`` (schnell; nur möglich, solange niemand mit der Quelle verbunden ist), sonst
2. per ``pg_dump | psql`` auf dem Server (``COPY … TO PROGRAM``, Superuser bzw. ``pg_execute_server_program``).

Gelingt keines davon, zeigt ``POSTGRES_DB`` trotzdem auf den (dann fehlenden) Kopienamen: Die Live-Tests werden
übersprungen, statt auf die echte Datenbank auszuweichen.
"""
from __future__ import annotations

import atexit
import os
import shlex
import sys

ENV_KOPIE = "KOMMUNAL_PACHT_TESTKOPIE"
ENDUNG = "_testlauf"

# pg_dump leert den search_path; PostGIS-Operatoren in WHEN-Bedingungen von Triggern (geom IS DISTINCT FROM …)
# würden beim Einspielen dann nicht gefunden.
_SED = "s/set_config('search_path', '', false)/set_config('search_path', 'public, pg_catalog', false)/"


def _verbinden(cfg, dbname: str):
    import psycopg2

    con = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=dbname, user=cfg.user, password=cfg.password,
                           connect_timeout=5)
    con.autocommit = True
    return con


def _entfernen(cfg, kopie: str) -> None:
    try:
        con = _verbinden(cfg, "postgres")
    except Exception:  # noqa: BLE001
        return
    try:
        from psycopg2 import sql

        with con.cursor() as cur:
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE);").format(sql.Identifier(kopie)))
    except Exception as exc:  # noqa: BLE001
        print(f"Testkopie {kopie} konnte nicht entfernt werden: {exc}", file=sys.stderr)
    finally:
        con.close()


# Eigener Testbestand in der Kopie (#434): Der Demobestand des Kerns hat nur fünf Flurstücke, alle verpachtet. Viele
# Tests brauchen freie, große und aneinandergrenzende Flurstücke. Sie entstehen hier – nur in der Testkopie, nie in der
# Quelle – als Raster 4 × 3 in Flur 9 von Musterstadt-Nord, nördlich des Demobestands (je 120 m × 100 m = 12.000 m²).
TESTFLUR = 9
FERNES_FLURSTUECK = "DEALKSTEST000999"  # frei, 2 km östlich des Rasters, privater Eigentümer
_SPALTEN, _ZEILEN, _BREITE, _HOEHE, _X0, _Y0 = 4, 3, 120, 100, 405000, 5755400


def testflurstuecke() -> list[tuple[str, str]]:
    """(gml_id, WKT) der Flurstücke des Testbestands."""
    erg = []
    for z in range(_ZEILEN):
        for s in range(_SPALTEN):
            n = 901 + z * _SPALTEN + s
            x, y = _X0 + s * _BREITE, _Y0 + z * _HOEHE
            erg.append((f"DEALKSTEST000{n}", f"POLYGON(({x} {y}, {x + _BREITE} {y}, {x + _BREITE} {y + _HOEHE}, "
                                              f"{x} {y + _HOEHE}, {x} {y}))"))
    # ein einzelnes, weit entferntes Flurstück (Tests mit „außerhalb des Ausschnitts“)
    x, y = _X0 + 2000, _Y0
    erg.append((FERNES_FLURSTUECK, f"POLYGON(({x} {y}, {x + _BREITE} {y}, {x + _BREITE} {y + _HOEHE}, "
                                     f"{x} {y + _HOEHE}, {x} {y}))"))
    return erg


def _testbestand_ergaenzen(cfg, kopie: str) -> None:
    """Freie Flurstücke der Kommune (Musterstadt) und ihre Nutzung in die Testkopie schreiben."""
    con = _verbinden(cfg, kopie)
    try:
        with con.cursor() as cur:
            cur.execute("""
                INSERT INTO public.ax_gemarkung (gml_id, beginnt, land, gemarkungsnummer, bezeichnung)
                VALUES ('DE_GEM_05_001245', '2015-01-01T00:00:00Z', '05', '1245', 'Musterstadt-Nord') ON CONFLICT DO NOTHING;
                INSERT INTO public.ax_person (gml_id, beginnt, nachnameoderfirma, vorname)
                VALUES ('DE_PER_KOMMUNE01', '2015-01-01T00:00:00Z', 'Stadt Musterstadt (Liegenschaftsamt)', NULL)
                ON CONFLICT DO NOTHING;
                INSERT INTO public.ax_buchungsblatt (gml_id, beginnt, buchungsblattkennzeichen, blattart)
                VALUES ('DE_BBL_051245001', '2015-01-01T00:00:00Z', '051245-000123', 1000) ON CONFLICT DO NOTHING;
                INSERT INTO public.ax_namensnummer (gml_id, beginnt, istbestandteilvon, benennt, laufendenummernachdin1421)
                VALUES ('DE_NNR_051245001', '2015-01-01T00:00:00Z', 'DE_BBL_051245001', 'DE_PER_KOMMUNE01', '0001')
                ON CONFLICT DO NOTHING;
                INSERT INTO public.ax_buchungsstelle (gml_id, beginnt, buchungsart, laufendenummer, istbestandteilvon)
                VALUES ('DE_BST_051245001', '2015-01-01T00:00:00Z', 1100, '0001', 'DE_BBL_051245001') ON CONFLICT DO NOTHING;
                -- privater Eigentümer (erfunden) für das ferne Flurstück: Tests mit Flurstücken außerhalb der Kommune
                INSERT INTO public.ax_person (gml_id, beginnt, nachnameoderfirma, vorname)
                VALUES ('DETEST_PER_PRIV1', '2015-01-01T00:00:00Z', 'Mustermann', 'Erika') ON CONFLICT DO NOTHING;
                INSERT INTO public.ax_buchungsblatt (gml_id, beginnt, buchungsblattkennzeichen, blattart)
                VALUES ('DETEST_BBL_PRIV1', '2015-01-01T00:00:00Z', '051245-000999', 1000) ON CONFLICT DO NOTHING;
                INSERT INTO public.ax_namensnummer (gml_id, beginnt, istbestandteilvon, benennt, laufendenummernachdin1421)
                VALUES ('DETEST_NNR_PRIV1', '2015-01-01T00:00:00Z', 'DETEST_BBL_PRIV1', 'DETEST_PER_PRIV1', '0001')
                ON CONFLICT DO NOTHING;
                INSERT INTO public.ax_buchungsstelle (gml_id, beginnt, buchungsart, laufendenummer, istbestandteilvon)
                VALUES ('DETEST_BST_PRIV1', '2015-01-01T00:00:00Z', 1100, '0001', 'DETEST_BBL_PRIV1') ON CONFLICT DO NOTHING;""")
            for gml, wkt in testflurstuecke():
                n = int(gml[-3:])
                cur.execute("""
                    INSERT INTO public.ax_flurstueck (gml_id, beginnt, endet, land, gemarkungsnummer, flurnummer, zaehler,
                        nenner, flurstueckskennzeichen, amtlicheflaeche, zeitpunktderentstehung, istgebucht, wkb_geometry)
                    SELECT %s, '2018-01-01T00:00:00Z', NULL, '05', '1245', %s, %s, NULL, %s, %s, '2018-01-01',
                           %s, ST_Multi(ST_GeomFromText(%s, 25832))
                    WHERE NOT EXISTS (SELECT 1 FROM public.ax_flurstueck WHERE gml_id = %s);""",
                            (gml, TESTFLUR, n, f"0512450{TESTFLUR:02d}00{n}______", float(_BREITE * _HOEHE),
                             "DETEST_BST_PRIV1" if n == 999 else "DE_BST_051245001", wkt, gml))
            x1, y1 = _X0 + _SPALTEN * _BREITE, _Y0 + _ZEILEN * _HOEHE
            cur.execute("""
                INSERT INTO public.ax_landwirtschaft (gml_id, vegetationsmerkmal, name, wkb_geometry)
                SELECT 'DEALKSTEST_LW001', 1010, 'Ackerland Testflur', ST_Multi(ST_GeomFromText(%s, 25832))
                WHERE NOT EXISTS (SELECT 1 FROM public.ax_landwirtschaft WHERE gml_id = 'DEALKSTEST_LW001');""",
                        (f"POLYGON(({_X0} {_Y0}, {x1} {_Y0}, {x1} {y1}, {_X0} {y1}, {_X0} {_Y0}))",))
    finally:
        con.close()


def _rechte_erneuern(cfg, kopie: str) -> None:
    """Rollen und Rechte wie nach ``make db-update`` (09_rechte_arbeitsplatz.sql) – nur in der Kopie; die Gruppenrollen
    ohne Anmeldung (pacht_lesen, pacht_verwaltung, Core #9) entstehen dabei auf dem Server."""
    from pachtkern.schema import RECHTE_SQL

    con = _verbinden(cfg, kopie)
    try:
        with con.cursor() as cur:
            cur.execute(RECHTE_SQL.read_text(encoding="utf-8"))
    finally:
        con.close()


def bereitstellen() -> str:
    """Testkopie anlegen (einmal je Prozess) und ``POSTGRES_DB`` darauf zeigen lassen; liefert den Kopienamen."""
    if os.environ.get(ENV_KOPIE):
        return os.environ[ENV_KOPIE]
    from qgis_plugin.kommunal_pacht.core.db import DbConfig

    cfg = DbConfig(host=os.environ.get("POSTGRES_HOST", "localhost"),
                   port=int(os.environ.get("POSTGRES_PORT", "55432")),
                   database=os.environ.get("POSTGRES_DB", "kommunal_pacht"),
                   user=os.environ.get("POSTGRES_USER", "pacht_admin"),
                   password=os.environ.get("POSTGRES_PASSWORD", "pacht_geheim"))
    # der Kern hat kein Vorgabe-Konto mehr (Core #10): Testzugangsdaten auch für den Plugin-Code in der Umgebung
    os.environ.setdefault("POSTGRES_USER", cfg.user)
    os.environ.setdefault("POSTGRES_PASSWORD", cfg.password)
    quelle = cfg.database
    kopie = quelle if quelle.endswith(ENDUNG) else quelle + ENDUNG
    os.environ[ENV_KOPIE] = kopie
    os.environ["POSTGRES_DB"] = kopie  # auch bei Fehlschlag: nie auf die echte Datenbank ausweichen
    if kopie == quelle:
        return kopie
    try:
        con = _verbinden(cfg, "postgres")
    except Exception:  # noqa: BLE001 – Server nicht erreichbar: Live-Tests werden übersprungen
        return kopie
    from psycopg2 import sql

    try:
        with con.cursor() as cur:
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE);").format(sql.Identifier(kopie)))
            try:
                cur.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {};").format(sql.Identifier(kopie),
                                                                              sql.Identifier(quelle)))
            except Exception:  # noqa: BLE001 – Quelle in Benutzung (z. B. QGIS): auf dem Server kopieren
                cur.execute("SHOW port;")
                port = cur.fetchone()[0]
                cur.execute("SHOW unix_socket_directories;")
                socket = (cur.fetchone()[0] or "/var/run/postgresql").split(",")[0].strip()
                cur.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0;").format(sql.Identifier(kopie)))
                # über den Unix-Socket des Servers ohne Passwort (#452: kein PGPASSWORD in Befehl, Server-Log und
                # Prozessliste); setzt lokale Anmeldung mit trust/peer voraus wie im Image postgis/postgis
                anmeldung = f"-h {shlex.quote(socket)} -p {port} -U {shlex.quote(cfg.user)}"
                befehl = (f"pg_dump {anmeldung} {shlex.quote(quelle)} | sed {shlex.quote(_SED)} "
                          f"| psql -q -v ON_ERROR_STOP=1 {anmeldung} {shlex.quote(kopie)} > /dev/null")
                cur.execute(sql.SQL("COPY (SELECT 1) TO PROGRAM {};").format(sql.Literal(befehl)))
        atexit.register(_entfernen, cfg, kopie)
        _testbestand_ergaenzen(cfg, kopie)
        _rechte_erneuern(cfg, kopie)
    except Exception as exc:  # noqa: BLE001
        print(f"\nTestkopie {kopie} der Datenbank {quelle} konnte nicht angelegt werden ({exc}). "
              "Die Live-Tests werden übersprungen.", file=sys.stderr)
        _entfernen(cfg, kopie)
    finally:
        con.close()
    return kopie


def pruefen(db) -> None:
    """Abbruch (Skip), falls eine Verbindung nicht auf die Testkopie zeigt – Schutz der echten Datenbank."""
    import unittest

    kopie = os.environ.get(ENV_KOPIE)
    if not kopie or db.config.database != kopie:
        raise unittest.SkipTest(f"Verbindung zeigt auf „{db.config.database}“ statt auf die Testkopie „{kopie}“ – "
                                "Live-Tests übersprungen, um die echte Datenbank zu schützen.")
