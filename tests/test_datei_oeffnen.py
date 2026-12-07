"""
Dokumente sicher öffnen (Issue #443): nur erlaubte Dateitypen, Kopie mit bereinigtem Namen in einem frischen
temporären Verzeichnis, Pfade der Dateisystem-Ablage zuerst nur als Text gegen das Basisverzeichnis geprüft.
Ohne Datenbank und ohne Dateisystemzugriff auf fremde Pfade.
"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from qgis_plugin.kommunal_pacht.core import datei_oeffnen as do


class _Dokumente:
    def __init__(self):
        self.gelesen = []

    def read_inhalt(self, dokument_id):
        self.gelesen.append(dokument_id)
        return b"%PDF-1.4"


class _Stammdaten:
    def __init__(self, basis):
        self.basis = basis

    def dokument_ablage(self):
        return "DATEISYSTEM", self.basis


class DateiOeffnenTest(unittest.TestCase):
    def test_nur_erlaubte_dateitypen(self):
        for name in ("Vertrag.pdf", "scan.JPG", "liste.xlsx", "brief.odt"):
            self.assertTrue(do.oeffnen_erlaubt(name), name)
        for name in ("Vertrag.pdf.hta", "start.bat", "x.js", "verknuepfung.lnk", "prog.exe", "makro.xlsm", "ohne", ""):
            self.assertFalse(do.oeffnen_erlaubt(name), name)

    def test_unter_basis_nur_text(self):
        self.assertTrue(do.unter_basis("/srv/ablage/V-1/a.pdf", "/srv/ablage"))
        self.assertTrue(do.unter_basis(r"Z:\Pacht\V-1\a.pdf", r"z:\pacht"))
        self.assertTrue(do.unter_basis(r"\\server\pacht\V-1\a.pdf", r"\\server\pacht"))
        for pfad, basis in (("/srv/ablage-alt/a.pdf", "/srv/ablage"), ("/srv/ablage/../etc/passwd", "/srv/ablage"),
                            (r"\\fremd\freigabe\x.exe", r"Z:\Pacht"), (r"\\fremd\freigabe\x.pdf", r"\\server\pacht"),
                            ("/etc/passwd", "/srv/ablage"), ("/srv/ablage", "/srv/ablage"), ("/srv/ablage/a.pdf", ""),
                            (r"Z:\Pacht\..\Windows\x.pdf", r"Z:\Pacht")):
            self.assertFalse(do.unter_basis(pfad, basis), (pfad, basis))

    def test_kopie_bleibt_im_eigenen_verzeichnis(self):
        temp = Path(tempfile.gettempdir()).resolve()
        for name in ("../../Autostart/boese.pdf", "/etc/cron.d/x.pdf", r"..\..\Startup\x.pdf", "..", "normal.pdf"):
            ziel = do.temp_kopie(name, b"x").resolve()
            self.assertEqual(ziel.parent.parent, temp, name)
            self.assertTrue(ziel.parent.name.startswith("kommunal_pacht_"), name)
            self.assertNotIn("/", ziel.name)
            self.assertNotIn("\\", ziel.name)
        a, b = do.temp_kopie("gleich.pdf", b"1"), do.temp_kopie("gleich.pdf", b"2")
        self.assertNotEqual(a.parent, b.parent, "jedes Öffnen in einem frischen Verzeichnis")

    def test_dokument_kopie(self):
        dokumente = _Dokumente()
        stamm = _Stammdaten(r"\\server\pacht")
        with mock.patch("pathlib.Path.exists", side_effect=AssertionError("kein Dateisystemzugriff")):
            with self.assertRaisesRegex(ValueError, "Speichern unter"):
                do.dokument_kopie(dokumente, stamm, {"id": 1, "dateiname": "Vertrag.pdf.hta", "ablage": "DB"})
            with self.assertRaisesRegex(ValueError, "außerhalb"):
                do.dokument_kopie(dokumente, stamm, {"id": 2, "dateiname": "x.pdf", "ablage": "DATEISYSTEM",
                                                     "dateipfad": r"\\angreifer\freigabe\x.pdf"})
        self.assertEqual(dokumente.gelesen, [], "nichts gelesen, bevor die Prüfungen bestanden sind")
        pfad = do.dokument_kopie(dokumente, stamm, {"id": 3, "dateiname": "../Vertrag.pdf", "ablage": "DATEISYSTEM",
                                                    "dateipfad": r"\\server\pacht\V-1\Vertrag.pdf"})
        self.assertEqual((pfad.read_bytes(), dokumente.gelesen), (b"%PDF-1.4", [3]))
        self.assertTrue(pfad.parent.name.startswith("kommunal_pacht_"))


class TestTemporaereKopienIssue450(unittest.TestCase):
    """Temporäre Kopien mit personenbezogenen Daten bleiben nicht liegen (#450)."""

    def test_aufraeumen_loescht_kopien_der_sitzung(self):
        a = do.temp_kopie("Vertrag A.pdf", b"a")
        b = do.temp_kopie("Vertrag A.pdf", b"b")  # gleicher Name: eigenes Verzeichnis, nichts überschrieben
        self.assertNotEqual(a.parent, b.parent)
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"a", b"b"))
        if hasattr(os, "getuid"):
            self.assertEqual(a.parent.stat().st_mode & 0o777, 0o700)
        do.aufraeumen()
        self.assertFalse(a.parent.exists() or b.parent.exists())
        do.aufraeumen()  # zweimal ohne Fehler (Entladen und Beenden)

    def test_altlasten_nur_alte_eigene_verzeichnisse(self):
        with tempfile.TemporaryDirectory() as basis:
            basis = Path(basis)
            jetzt = time.time()

            def anlegen(name, alter_s):
                v = basis / name
                v.mkdir()
                (v / "Vertrag.pdf").write_bytes(b"%PDF")
                os.utime(v, (jetzt - alter_s, jetzt - alter_s))
                return v

            alt = anlegen("kommunal_pacht_abc123", 2 * do.ALTLAST_SEKUNDEN)
            frueher = anlegen("kommunal_pacht_dokumente", 3 * do.ALTLAST_SEKUNDEN)  # Verzeichnis älterer Versionen
            frisch = anlegen("kommunal_pacht_xyz789", 60)  # evtl. von einem zweiten laufenden QGIS
            fremd = anlegen("anderes_programm", 2 * do.ALTLAST_SEKUNDEN)
            ziel = anlegen("ziel_eines_links", 2 * do.ALTLAST_SEKUNDEN)
            link = basis / "kommunal_pacht_link"
            link.symlink_to(ziel, target_is_directory=True)

            self.assertEqual(do.altlasten_entfernen(basis, jetzt), 2)
            self.assertFalse(alt.exists() or frueher.exists())
            self.assertTrue(frisch.exists() and fremd.exists() and (ziel / "Vertrag.pdf").exists())
            self.assertTrue(link.is_symlink())

            with mock.patch.object(do, "_eigenes", return_value=False):  # fremder Benutzer: nie löschen
                self.assertEqual(do.altlasten_entfernen(basis, jetzt + 10 * do.ALTLAST_SEKUNDEN), 0)
            self.assertTrue(frisch.exists())


if __name__ == "__main__":
    unittest.main()
