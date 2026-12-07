"""
Plugin-Paket (Issue #451): nur versionierte Dateien, kein Demobestand, mitgelieferte Komponenten nur laut
Prüfsummenliste, Prüfsumme des ZIPs. Ohne QGIS und ohne Datenbank.
"""
import hashlib
import importlib.util
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _lade(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


pp = _lade("package_plugin")
vo = _lade("vendor_ocr")


class VendorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pacht_paket_"))
        self.komp = self.tmp / "python" / "linux_x86_64"
        (self.komp / "pypdfium2").mkdir(parents=True)
        (self.komp / "pypdfium2" / "__init__.py").write_text("x = 1\n")
        vo.manifest_schreiben(self.komp)
        patcher = mock.patch.object(pp, "VENDOR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nur_dateien_der_pruefsummenliste(self):
        (self.komp / "fremd.py").write_text("print('nicht im Paket')\n")  # erst nach der Liste hinzugekommen
        self.assertEqual(pp.vendor_dateien(), [Path("python/linux_x86_64/pypdfium2/__init__.py"),
                                               Path("python/linux_x86_64/SHA256SUMS")])

    def test_veraendert_oder_fehlend_bricht_ab(self):
        (self.komp / "pypdfium2" / "__init__.py").write_text("x = 2\n")
        with self.assertRaises(SystemExit):
            pp.vendor_dateien()
        (self.komp / "pypdfium2" / "__init__.py").unlink()
        with self.assertRaises(SystemExit):
            pp.vendor_dateien()

    def test_ohne_liste_oder_mit_pfad_nach_aussen_bricht_ab(self):
        liste = self.komp / "SHA256SUMS"
        liste.write_text(f"{hashlib.sha256(b'').hexdigest()}  ../../aussen.py\n")
        with self.assertRaises(SystemExit):
            pp.vendor_dateien()
        liste.unlink()
        with self.assertRaises(SystemExit):
            pp.vendor_dateien()

    def test_anforderungen_fuer_pip_audit(self):
        aus = subprocess.run([sys.executable, str(ROOT / "scripts" / "vendor_ocr.py"), "--anforderungen"],
                             capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(aus[0], f"pypdfium2=={vo.PYPDFIUM2_VERSION}")
        self.assertEqual(sorted(aus[1:]), sorted(f"--hash=sha256:{s}" for _, s in vo.PYPDFIUM2_WHEELS.values()))


class PaketTest(unittest.TestCase):
    def test_inhalt_und_pruefsumme(self):
        ziel = Path(tempfile.mkdtemp(prefix="pacht_dist_"))
        with mock.patch("builtins.print"):
            zip_pfad = pp.main(ziel)
        namen = set(zipfile.ZipFile(zip_pfad).namelist())
        versioniert = {f"kommunal_pacht/{d.as_posix()}" for d in pp.versionierte_dateien(pp.PLUGIN)}
        self.assertTrue(versioniert <= namen)
        self.assertIn("kommunal_pacht/_kern/pachtkern/schema/init/03_schema_pacht.sql", namen)
        self.assertFalse([n for n in namen if "06_seed_demo_data" in n or "schema/demo/" in n or "__pycache__" in n])
        # außerhalb von vendor/, hilfe/ und den Lizenzdateien nur versionierte Dateien des Plugins und des Kerns
        kern = {f"kommunal_pacht/_kern/pachtkern/{d.as_posix()}" for d in pp.versionierte_dateien(pp.KERN)}
        rest = {n for n in namen - versioniert - kern
                if not n.startswith(("kommunal_pacht/vendor/", "kommunal_pacht/hilfe/"))}
        self.assertEqual(rest, {f"kommunal_pacht/{z.as_posix()}" for _, z in pp.RECHTLICHES})
        soll, name = (zip_pfad.parent / f"{zip_pfad.name}.sha256").read_text().split()
        self.assertEqual(name, zip_pfad.name)
        self.assertEqual(soll, hashlib.sha256(zip_pfad.read_bytes()).hexdigest())

    def test_release_nur_auf_dem_tag(self):
        with mock.patch.object(pp, "_git", side_effect=lambda repo, *a: "" if a[0] == "status" else "v1.0.0\n"):
            with self.assertRaises(SystemExit):
                pp.release_pruefen("1.1.1")
            pp.release_pruefen("1.0.0")
        with mock.patch.object(pp, "_git", side_effect=lambda repo, *a: " M x.py\n" if a[0] == "status" else "v1.1.1"):
            with self.assertRaises(SystemExit):
                pp.release_pruefen("1.1.1")


if __name__ == "__main__":
    unittest.main()
