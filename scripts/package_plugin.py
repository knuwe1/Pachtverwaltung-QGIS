#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Erzeugt das Plugin-Paket für die interne Verteilung: dist/kommunal_pacht-<version>.zip
(inkl. des Kern-Pakets pachtkern unter _kern/ (#426), der mitgelieferten Komponenten unter vendor/, siehe
scripts/vendor_ocr.py, und der Hilfe unter hilfe/: Handbuch aus kern/docs, eingebundene Bilder und Changelog)
sowie Lizenz und Hinweise: LICENSE, NOTICE und THIRD-PARTY-NOTICES.md im Plugin-Ordner, LICENSE und NOTICE des
Kerns unter _kern/ (GPL-3.0 § 4–6 und Apache-2.0 § 4 verlangen sie bei jeder Weitergabe).
Installation in QGIS: Erweiterungen -> Erweiterungen verwalten -> „Aus ZIP installieren“.

Inhalt (#451): nur Dateien, die in Git versioniert sind (Plugin und Kern; lokale, unversionierte Dateien bleiben
draußen), ohne den Demobestand des Kerns; mitgelieferte Komponenten unter vendor/ nur, wie sie in ihrer
Prüfsummenliste (SHA256SUMS, scripts/vendor_ocr.py) stehen – fehlt eine Datei oder ist sie verändert, bricht das
Skript ab. Neben dem ZIP entsteht <zip>.sha256.

    python3 scripts/package_plugin.py             # Entwicklungsstand
    python3 scripts/package_plugin.py --release   # nur sauberer Arbeitsstand auf dem Tag v<version> (make release)
"""

import argparse
import configparser
import hashlib
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "qgis_plugin" / "kommunal_pacht"
KERN = ROOT / "kern" / "pachtkern"
#: Lizenz und Hinweise: (Quelle im Repository, Ziel im Paket)
RECHTLICHES = [
    (Path("LICENSE"), Path("LICENSE")),
    (Path("NOTICE"), Path("NOTICE")),
    (Path("THIRD-PARTY-NOTICES.md"), Path("THIRD-PARTY-NOTICES.md")),
    (Path("kern/LICENSE"), Path("_kern/LICENSE")),
    (Path("kern/NOTICE"), Path("_kern/NOTICE")),
]
#: nie ins Paket: Demobestand „Musterstadt“ (nur für Demo-Umgebungen, pachtkern.schema.DEMO, Core #15)
AUSGESCHLOSSEN_ORDNER = Path("schema/demo")
VENDOR = PLUGIN / "vendor"
#: Komponenten-Verzeichnisse mit eigener Prüfsummenliste (scripts/vendor_ocr.py)
VENDOR_KOMPONENTEN = (Path("python/win_amd64"), Path("python/linux_x86_64"), Path("tesseract/win64"))
MANIFEST = "SHA256SUMS"
sys.path.insert(0, str(ROOT))

from qgis_plugin.kommunal_pacht.core import hilfe  # noqa: E402  (ohne Qt, nur Textverarbeitung)


def hilfe_dateien() -> list[Path]:
    """Dateien der Hilfe relativ zum Repository: Handbuch, Changelog und alle im Handbuch eingebundenen Bilder
    (Bildpfade sind relativ zum Verzeichnis des Handbuchs)."""
    handbuch = Path(hilfe.HANDBUCH)
    text = (ROOT / handbuch).read_text(encoding="utf-8")
    bilder = [handbuch.parent / p for p in dict.fromkeys(hilfe.bildpfade(text))]
    dateien = [handbuch, Path(hilfe.CHANGELOG)] + bilder
    fehlend = [str(d) for d in dateien if not (ROOT / d).is_file()]
    if fehlend:
        raise SystemExit(f"Hilfe unvollständig, Dateien fehlen: {', '.join(fehlend)}")
    return dateien


def rechtliches() -> list[tuple[Path, Path]]:
    """Lizenz- und Hinweisdateien; ohne sie wird kein Paket gebaut."""
    fehlend = [str(q) for q, _ in RECHTLICHES if not (ROOT / q).is_file()]
    if fehlend:
        raise SystemExit(f"Lizenzdateien fehlen: {', '.join(fehlend)} (Kern-Submodul aktuell? git submodule update)")
    return RECHTLICHES


def _git(repo: Path, *args: str) -> str:
    try:
        # safe.directory: in Containern (CI) gehört der eigene Checkout oft einem anderen Benutzer
        return subprocess.run(["git", "-c", "safe.directory=*", "-C", str(repo), *args],
                              capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"git {' '.join(args)} in {repo} fehlgeschlagen: {exc}") from exc


def versionierte_dateien(wurzel: Path) -> list[Path]:
    """In Git versionierte Dateien unter `wurzel` (relativ dazu); abgebrochen, wenn eine davon fehlt."""
    dateien = [Path(n) for n in _git(wurzel, "ls-files", "-z", "--", ".").split("\0") if n]
    fehlend = [str(d) for d in dateien if not (wurzel / d).is_file()]
    if fehlend:
        raise SystemExit(f"Versionierte Dateien fehlen in {wurzel}: {', '.join(fehlend[:10])}")
    return sorted(d for d in dateien if "__pycache__" not in d.parts and d.suffix not in (".pyc", ".pyo"))


def _sha256(datei: Path) -> str:
    h = hashlib.sha256()
    with datei.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _anzeige(pfad: Path) -> Path:
    return pfad.relative_to(ROOT) if pfad.is_relative_to(ROOT) else pfad


def vendor_dateien() -> list[Path]:
    """Mitgelieferte Komponenten (relativ zu vendor/) laut ihren Prüfsummenlisten, jede Datei geprüft. Dateien, die
    nicht in der Liste stehen, bleiben draußen."""
    dateien = []
    for komponente in VENDOR_KOMPONENTEN:
        verzeichnis = VENDOR / komponente
        if not verzeichnis.is_dir():
            continue
        liste = verzeichnis / MANIFEST
        if not liste.is_file():
            raise SystemExit(f"{_anzeige(liste)} fehlt – Komponente neu bereitstellen (make vendor-ocr).")
        for zeile in liste.read_text(encoding="utf-8").splitlines():
            if not zeile.strip():
                continue
            soll, _, name = zeile.partition("  ")
            rel = Path(name)
            if rel.is_absolute() or ".." in rel.parts:
                raise SystemExit(f"Ungültiger Eintrag in {_anzeige(liste)}: {name}")
            datei = verzeichnis / rel
            if not datei.is_file() or _sha256(datei) != soll:
                raise SystemExit(f"{_anzeige(datei)} fehlt oder ist verändert (Prüfsumme) – "
                                 "Komponente neu bereitstellen (make vendor-ocr).")
            dateien.append(komponente / rel)
        dateien.append(komponente / MANIFEST)
    return dateien


def release_pruefen(version: str) -> None:
    """Release nur aus einem sauberen Arbeitsstand, der genau auf dem Tag v<version> steht (Plugin und Kern)."""
    for repo in (ROOT, ROOT / "kern"):
        if _git(repo, "status", "--porcelain", "--untracked-files=no").strip():
            raise SystemExit(f"Release abgebrochen: nicht eingecheckte Änderungen in {repo}.")
    tags = _git(ROOT, "tag", "--points-at", "HEAD").split()
    if f"v{version}" not in tags:
        raise SystemExit(f"Release abgebrochen: HEAD steht nicht auf dem Tag v{version} (gefunden: {tags or 'keiner'}).")


def main(ziel_dir: Path = ROOT / "dist", release: bool = False) -> Path:
    meta = configparser.ConfigParser()
    meta.read(PLUGIN / "metadata.txt", encoding="utf-8")
    version = meta["general"]["version"]
    if release:
        release_pruefen(version)
    ziel = Path(ziel_dir) / f"kommunal_pacht-{version}.zip"
    ziel.parent.mkdir(exist_ok=True)
    hilfe_liste = hilfe_dateien()
    lizenzen = rechtliches()
    plugin_dateien = versionierte_dateien(PLUGIN)
    kern_dateien = [d for d in versionierte_dateien(KERN) if AUSGESCHLOSSEN_ORDNER not in d.parents]
    komponenten = vendor_dateien()
    with zipfile.ZipFile(ziel, "w", zipfile.ZIP_DEFLATED) as zf:
        for datei in plugin_dateien:
            zf.write(PLUGIN / datei, Path("kommunal_pacht") / datei)
        for datei in komponenten:
            zf.write(VENDOR / datei, Path("kommunal_pacht") / "vendor" / datei)
        for datei in kern_dateien:
            zf.write(KERN / datei, Path("kommunal_pacht") / "_kern" / "pachtkern" / datei)
        for datei in hilfe_liste:
            zf.write(ROOT / datei, Path("kommunal_pacht") / "hilfe" / datei)
        for quelle, ziel_name in lizenzen:
            zf.write(ROOT / quelle, Path("kommunal_pacht") / ziel_name)
    pruefsumme = _sha256(ziel)
    ziel.with_name(ziel.name + ".sha256").write_text(f"{pruefsumme}  {ziel.name}\n", encoding="utf-8")
    hat_pdfium = any(d.parts[0] == "python" for d in komponenten)
    hat_tesseract = Path("tesseract/win64/tesseract.exe") in komponenten
    anzeige = ziel.relative_to(ROOT) if ziel.is_relative_to(ROOT) else ziel
    print(f"{anzeige} ({ziel.stat().st_size / 1024 / 1024:.1f} MB)")
    print(f"  SHA-256: {pruefsumme} ({ziel.name}.sha256)")
    print(f"  pypdfium2: {'enthalten' if hat_pdfium else 'FEHLT (make vendor-ocr)'}")
    print(f"  Tesseract für Windows: {'enthalten' if hat_tesseract else 'FEHLT (make vendor-ocr TESSERACT_WIN=…)'}")
    import pachtkern

    print(f"  Kern: pachtkern {pachtkern.__version__}")
    print(f"  Lizenz: {', '.join(str(z) for _, z in lizenzen)}")
    print(f"  Hilfe: {len(hilfe_liste)} Dateien (Handbuch, Changelog, {len(hilfe_liste) - 2} Bilder)")
    return ziel


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Plugin-Paket bauen (dist/kommunal_pacht-<version>.zip)")
    parser.add_argument("--release", action="store_true",
                        help="nur aus sauberem Arbeitsstand auf dem Tag v<version> (Plugin und Kern)")
    main(release=parser.parse_args().release)
