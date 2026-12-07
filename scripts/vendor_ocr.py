#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stellt die mitgelieferten Komponenten für den Vertragsscan (Issue #22) bereit:

  --pypdfium2            lädt pypdfium2 (Apache-2.0/BSD-3) für Windows x64 und Linux x86_64 von PyPI,
                         prüft die SHA-256-Prüfsumme und entpackt nach
                         qgis_plugin/kommunal_pacht/vendor/python/<plattform>/
  --tesseract-win DIR    übernimmt eine Tesseract-Installation für Windows (z. B. „C:\\Program Files\\
                         Tesseract-OCR“ der UB Mannheim, Apache-2.0) nach vendor/tesseract/win64/.
                         Das Verzeichnis muss tesseract.exe und tessdata/deu.traineddata enthalten.

Die Dateien sind nicht im Git-Repository; sie werden vor dem Paketieren (make package) erzeugt. Jedes Zielverzeichnis
erhält eine Prüfsummenliste (SHA256SUMS, #451); make package nimmt nur Dateien daraus ins Paket und bricht ab, wenn
eine fehlt oder verändert ist.

pypdfium2 verarbeitet fremde PDF-Scans: bei jedem Plugin-Release die aktuelle Version von PyPI prüfen und
PYPDFIUM2_VERSION samt Prüfsummen (https://pypi.org/pypi/pypdfium2/json) anheben. Tesseract für Windows nur aus
dem Installer der UB Mannheim übernehmen (https://github.com/UB-Mannheim/tesseract/wiki), dessen Prüfsumme vor der
Installation abgleichen und die Version im Release vermerken; das Skript gibt die Prüfsumme von tesseract.exe aus.
"""

import argparse
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "qgis_plugin" / "kommunal_pacht" / "vendor"

PYPDFIUM2_VERSION = "5.15.2"
PYPDFIUM2_WHEELS = {
    "win_amd64": (
        "https://files.pythonhosted.org/packages/fe/7f/8aa446529fa14523e5c18f89e823afc95526689f76a75efe68a82a10d850/"
        "pypdfium2-5.15.2-py3-none-win_amd64.whl",
        "74d1bace34fb01c660d0b64344d5a4b7d276942b7c6623c88ab59ea21c5acfbd",
    ),
    "linux_x86_64": (
        "https://files.pythonhosted.org/packages/c8/e5/2e668bc1bc6fe22f9006694b5571a2dd2c9b874d6a21d16ee839c8f7f6ea/"
        "pypdfium2-5.15.2-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
        "dc31aea5b0fb9fefc9b537a65f4113980b2c40798445736a7e6565bc85161e37",
    ),
}
#: Prüfsummenliste in jedem Zielverzeichnis (Format von sha256sum)
MANIFEST = "SHA256SUMS"
#: Sprachmodelle, die aus einer Windows-Installation übernommen werden
TESSDATA = ("deu.traineddata", "eng.traineddata", "osd.traineddata")


def sha256(datei: Path) -> str:
    h = hashlib.sha256()
    with datei.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def manifest_schreiben(verzeichnis: Path) -> int:
    """SHA256SUMS über alle Dateien des Verzeichnisses (relative Pfade mit /); liefert die Anzahl."""
    dateien = sorted(d for d in verzeichnis.rglob("*") if d.is_file() and d.name != MANIFEST)
    zeilen = [f"{sha256(d)}  {d.relative_to(verzeichnis).as_posix()}" for d in dateien]
    (verzeichnis / MANIFEST).write_text("\n".join(zeilen) + "\n", encoding="utf-8")
    return len(zeilen)


def vendor_pypdfium2() -> None:
    for tag, (url, soll) in PYPDFIUM2_WHEELS.items():
        ziel = VENDOR / "python" / tag
        with tempfile.TemporaryDirectory() as tmp:
            whl = Path(tmp) / url.rsplit("/", 1)[-1]
            print(f"Lade {whl.name} …")
            urllib.request.urlretrieve(url, whl)  # noqa: S310 – feste https-URL, Prüfsumme folgt  # nosec B310
            ist = sha256(whl)
            if ist != soll:
                sys.exit(f"Prüfsumme stimmt nicht für {whl.name}: {ist}")
            if ziel.exists():
                shutil.rmtree(ziel)
            ziel.mkdir(parents=True)
            with zipfile.ZipFile(whl) as zf:
                for name in zf.namelist():
                    if name.startswith(("pypdfium2/", "pypdfium2_raw/", "pypdfium2_cfg/", "pypdfium2-")):  # ohne _cli
                        zf.extract(name, ziel)
        print(f"  -> {ziel.relative_to(ROOT)} ({manifest_schreiben(ziel)} Dateien in {MANIFEST})")


def vendor_tesseract_win(quelle: Path) -> None:
    exe = quelle / "tesseract.exe"
    tessdata = quelle / "tessdata"
    if not exe.is_file() or not (tessdata / "deu.traineddata").is_file():
        sys.exit(f"{quelle} enthält nicht tesseract.exe und tessdata/deu.traineddata.")
    ziel = VENDOR / "tesseract" / "win64"
    if ziel.exists():
        shutil.rmtree(ziel)
    ziel.mkdir(parents=True)
    # Programm + DLLs + Lizenzen (ohne Deinstallationsprogramm, Dokumentation und Trainingswerkzeuge)
    for datei in quelle.iterdir():
        if datei.is_file() and datei.suffix.lower() in (".exe", ".dll", ".txt", ".md", "") \
                and not datei.name.lower().startswith(("unins", "winpath")) \
                and (datei.suffix.lower() != ".exe" or datei.name.lower() == "tesseract.exe"):
            shutil.copy2(datei, ziel / datei.name)
    (ziel / "tessdata").mkdir()
    for name in TESSDATA:
        if (tessdata / name).is_file():
            shutil.copy2(tessdata / name, ziel / "tessdata" / name)
    if (tessdata / "configs").is_dir():
        shutil.copytree(tessdata / "configs", ziel / "tessdata" / "configs")
    anzahl = manifest_schreiben(ziel)
    groesse = sum(f.stat().st_size for f in ziel.rglob("*") if f.is_file()) / 1024 / 1024
    print(f"Tesseract übernommen -> {ziel.relative_to(ROOT)} ({groesse:.0f} MB, {anzahl} Dateien in {MANIFEST})")
    print(f"  tesseract.exe SHA-256: {sha256(ziel / 'tesseract.exe')} – mit der Version im Release vermerken")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pypdfium2", action="store_true", help=f"pypdfium2 {PYPDFIUM2_VERSION} bereitstellen")
    parser.add_argument("--tesseract-win", type=Path, metavar="DIR", help="Tesseract-Installation für Windows übernehmen")
    parser.add_argument("--anforderungen", action="store_true",
                        help="mitgelieferte Python-Pakete als Anforderungsdatei mit Prüfsummen ausgeben (für pip-audit)")
    args = parser.parse_args()
    if args.anforderungen:
        hashes = " ".join(f"--hash=sha256:{soll}" for _, soll in PYPDFIUM2_WHEELS.values())
        print(f"pypdfium2=={PYPDFIUM2_VERSION} {hashes}")
        return
    if not (args.pypdfium2 or args.tesseract_win):
        parser.print_help()
        return
    if args.pypdfium2:
        vendor_pypdfium2()
    if args.tesseract_win:
        vendor_tesseract_win(args.tesseract_win)


if __name__ == "__main__":
    main()
