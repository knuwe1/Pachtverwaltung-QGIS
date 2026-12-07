# Komponenten Dritter – Pachtverwaltung-QGIS

Hier steht, welche Komponenten Dritter das Plugin-Paket (`make package`, `dist/kommunal_pacht-<version>.zip`) enthält oder voraussetzt und wo ihre Lizenztexte liegen. Diese Datei liegt im Plugin-Paket unter `kommunal_pacht/THIRD-PARTY-NOTICES.md`. Lizenz und Urheber des Plugins selbst stehen in [LICENSE](LICENSE) (GPL-3.0-or-later) und [NOTICE](NOTICE).

## Mitgeliefert

| Komponente | Pfad im Plugin-Paket | Lizenz | Lizenztexte |
| --- | --- | --- | --- |
| Pachtverwaltung-Core (Kern) | `_kern/pachtkern/` | Apache-2.0 | `_kern/LICENSE`, `_kern/NOTICE` |
| Leaflet 1.9.4 (im Kern, für das Pächter-Paket) | `_kern/pachtkern/web/leaflet/` | BSD-2-Clause | `_kern/pachtkern/web/leaflet/LICENSE` |
| pypdfium2 5.15.2 (Vertragsscan, Seiten als Bild) | `vendor/python/<plattform>/` | (Apache-2.0 OR BSD-3-Clause) AND Lizenzen der Bibliotheken in PDFium; Datendateien CC-BY-4.0 | `vendor/python/<plattform>/pypdfium2-5.15.2.dist-info/licenses/` |
| Tesseract OCR für Windows (Vertragsscan, Texterkennung) | `vendor/tesseract/win64/` | Tesseract: Apache-2.0; mitgelieferte DLLs: [UNKLAR: Lizenz manuell prüfen] | Lizenzdateien der Installation in `vendor/tesseract/win64/` |

Die Lizenzangabe von pypdfium2 stammt aus den Metadaten des Pakets (`METADATA`, `REUSE.toml`). `licenses/LICENSES/` enthält die Lizenzen von pypdfium2 selbst, `licenses/BUILD_LICENSES/` die der in PDFium enthaltenen Bibliotheken, darunter FreeType, HarfBuzz, ICU, Little CMS, libjpeg-turbo, libpng, libtiff, OpenJPEG und zlib.

pypdfium2 und Tesseract liegen nur im Paket, wenn sie vor dem Paketbau mit `make vendor-ocr` bereitgestellt wurden. `scripts/vendor_ocr.py` übernimmt von Tesseract das Programm, die DLLs, die Text- und Lizenzdateien der Installation und die Sprachdaten. Welche Bibliotheken die DLLs enthalten und unter welchen Lizenzen sie stehen, ist für die konkret verwendete Windows-Installation noch zu prüfen.

## Vorausgesetzt, nicht mitgeliefert

| Komponente | Lizenz | Hinweis |
| --- | --- | --- |
| QGIS | GPL-2.0-or-later | Laufzeitumgebung des Plugins |
| PyQt5 / Qt | PyQt5: GPL-3.0; Qt: LGPL-3.0 oder GPL-2.0-or-later | stellt die QGIS-Installation bereit |
| psycopg2 | LGPL-3.0-or-later mit Ausnahme für OpenSSL | stellt die QGIS-Installation bereit |
| PostgreSQL / PostGIS | PostgreSQL License / GPL-2.0-or-later | Datenbankserver, eigene Installation |

Weil das Plugin im QGIS-Prozess läuft und PyQt5 (GPL-3.0) einbindet, steht es unter der GPL-3.0-or-later.
