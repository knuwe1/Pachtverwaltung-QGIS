<!-- corporate-design:kopf -->
<div align="center">

<img src=".github/assets/banner/banner-qgis.svg" width="100%" alt="Pachtverwaltung-QGIS">

<img src=".github/assets/badges/version-qgis.svg" alt="Version 1.3.0"> <img src=".github/assets/badges/qgis-min.svg" alt="QGIS ab 3.28"> <img src=".github/assets/badges/postgis.svg" alt="PostgreSQL 16 / PostGIS 3.4">

</div>

<table align="center"><tr>
<td align="center" width="33%"><a href="https://github.com/knuwe1/Pachtverwaltung-Core"><img src=".github/assets/logos/core.svg" width="28" height="28" alt=""><br>Pachtverwaltung-Core</a><br><sub>&nbsp;</sub></td>
<td align="center" width="33%"><a href="https://github.com/knuwe1/Pachtverwaltung-Web"><img src=".github/assets/logos/web.svg" width="28" height="28" alt=""><br>Pachtverwaltung-Web</a><br><sub>&nbsp;</sub></td>
<td align="center" width="33%"><img src=".github/assets/logos/qgis.svg" width="28" height="28" alt=""><br><b>Pachtverwaltung-QGIS</b><br><sub>hier</sub></td>
</tr></table>
<!-- /corporate-design:kopf -->

# Pachtverwaltung-QGIS

QGIS-Plugin „Kommunale Pachtverwaltung (ALKIS / PostNAS)“: Fachschale zur Verwaltung kommunaler Pachtverträge auf PostgreSQL/PostGIS (EPSG:25832). Die Fachdienste, das Datenbankschema und die Dokumentation kommen aus dem Repository **Pachtverwaltung-Core** (Git-Submodul `kern/`); die Web-Anwendung liegt in **Pachtverwaltung-Web**.

**Dokumentation:** [kern/docs/README.md](https://github.com/knuwe1/Pachtverwaltung-Core/blob/main/docs/README.md) – Handbuch des Plugins in Kapitel 5, Technik in Kapitel 6, Installation und Betrieb in Kapitel 7. Änderungen je Version: [CHANGELOG.md](CHANGELOG.md).

```bash
git clone --recurse-submodules git@github.com:knuwe1/Pachtverwaltung-QGIS.git
make up        # Entwicklungs-Datenbank mit dem Demobestand „Musterstadt“
make test      # Tests
make package   # Plugin-ZIP unter dist/
```

Branches: `dev` (Entwicklung, Pull Requests), `test`, `main`. Keine echten Daten im Repository, nur der Demobestand „Musterstadt“.

## Lizenz

Copyright 2026 Knut Wehr und Jens Rieso. Das Plugin ist freie Software unter der [GNU General Public License, Version 3 oder später](LICENSE) (GPL-3.0-or-later), mit den Zusatzbestimmungen nach § 7 in [NOTICE](NOTICE): Urhebervermerke erhalten, veränderte Fassungen kennzeichnen, keine Rechte an den Namen „Pachtverwaltung“ und „Kommunale Pachtverwaltung“. Die GPL ist nötig, weil das Plugin im QGIS-Prozess läuft und PyQt5 (GPL-3.0) einbindet.

Der Kern `kern/` steht unter der Apache License 2.0 (eigene LICENSE und NOTICE). Die mitgelieferten Komponenten Dritter und ihre Lizenzen stehen in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). `make package` legt `LICENSE`, `NOTICE` und `THIRD-PARTY-NOTICES.md` sowie LICENSE und NOTICE des Kerns ins Plugin-Paket; im Plugin verweist *Hilfe → Über die Pachtverwaltung* darauf.
