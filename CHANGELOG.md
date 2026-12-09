# Changelog

Funktionsänderungen des QGIS-Plugins je Version; Einzelheiten in den verlinkten Issues und Pull Requests. Versionsnummer: `qgis_plugin/kommunal_pacht/metadata.txt`. Release-Ablauf: Kapitel 7.11 der [Dokumentation](https://github.com/knuwe1/Pachtverwaltung-Core/blob/main/docs/README.md).

## 1.3.0 – 09.12.2026

Warnung beim Aufteilen von Flurstücken, wenn ein Vertrag dabei seine letzte aktive Pachtfläche verliert. Kern 1.3.0. Keine Schemaänderung, kein `make db-update` nötig.

### Neu

- **Warnung beim Aufteilen, wenn ein Vertrag keine aktive Pachtfläche behält** (#9): Verliert ein Vertrag beim Aufteilen eines Flurstücks sein letztes Los, nennt die Zusammenfassung ihn in Rot (danach z. B. kein Lageplan), und die Rückfrage beim Speichern wird zur Warnung mit „Nein“ als Vorgabe. Kern mit Core #8

## 1.2.1 – 07.12.2026

Erstes Release der öffentlichen Repositories. Inhaltlich wie 1.2.0; Beispielnamen und Testdaten sind erfunden, die CI holt den Kern ohne eigenes Token. Issue- und PR-Nummern in den Abschnitten darunter beziehen sich auf die nicht öffentlichen Archiv-Repositories (Kapitel 1, Abschnitt 1.6 der Dokumentation). Kern 1.2.1.

## 1.2.0 – 07.12.2026

Erstes Release nach der Trennung in drei Repositories: Das Plugin nutzt den gemeinsamen Kern 1.2.0. Vorgangsprotokoll und Personendaten sind besser geschützt, gelöschte Pächter lassen sich nach einer Frist pseudonymisieren, die Datenbankrollen sind abgestuft und die Punkte der Sicherheitsprüfung umgesetzt.

### Beim Update beachten

- **`make db-update` erforderlich** (als Eigentümer der Datenbank): neue Versionsmarken, die Rechte werden neu gesetzt.
- Einmalig `make db-update ARGS=--vorgaenge-bereinigen`: entfernt Bankverbindung und Kontaktdaten aus älteren Vorgangseinträgen.
- Einmal im Jahr `make db-update ARGS="--pseudonymisieren --probelauf"`, danach `make db-update ARGS=--pseudonymisieren`.
- Arbeitsplätze brauchen persönliche Datenbank-Anmeldungen in der passenden Rolle (`pacht_lesen`, `pacht_arbeitsplatz` oder `pacht_verwaltung`). Benutzer und Passwort liegen jetzt in der Authentifizierungsdatenbank von QGIS.

### Geändert

- **Gelöschte Pächter pseudonymisieren** (Core #11): Nach Ablauf einer Frist ersetzt `make db-update ARGS=--pseudonymisieren` Name und Anschrift gelöschter Pächter in Vorgängen, Aufgabennotizen und Löschprotokoll durch „<Partei-Nr.> (gelöscht)“; `--probelauf` listet nur, `--pseudonym-frist <Jahre>` ändert die Frist. Die Frist steht in der geschützten Einstellung `datenschutz.pseudonymisieren_jahre`, Vorgabe 10 Jahre ab der Löschung. Die Prüfkette bleibt gültig
- **Fachdaten leeren löscht auch die Dateien der Dokumentablage** (Core #11): Der Tabellenimport mit *Ersetzen* fragt vorher, dass die Dokumente mitgehen, bei einer Ablage im Dateisystem auch die Dateien. Die Erfolgsmeldung nennt gelöschte und nicht löschbare Dateien
- **Pächter-Paket gehärtet** (Core #13): Ein gemeinsames Passwort hat mindestens 14 Zeichen; der Dateiname nennt die Pächter-Nr. statt des Namens
- **Bankverbindung und Kontaktdaten nicht mehr im Vorgangsprotokoll** (Core #11): IBAN, SEPA-Mandat, Kassenzeichen, Telefon und E-Mail der Pächter stehen in neuen Vorgangseinträgen nur noch als „(alter Wert) → (neuer Wert)“ bzw. „(erfasst)“, damit sie nach dem Löschen eines Pächters nicht in den Vorgängen bleiben. Ältere Einträge bereinigt einmalig `make db-update ARGS=--vorgaenge-bereinigen` (als Eigentümer); die Prüfkette bleibt gültig, je Vorgang entsteht ein Vermerk „Personendaten im Protokoll bereinigt“. Die Integritätsprüfung meldet zusätzlich veränderte bereinigte Einträge. **`make db-update` erforderlich** (neue Versionsmarke `schema.vorgang`)
- **Pächter-Paket als Auskunft nach Art. 15 DSGVO** (Core #29): Das Paket hat eine neue Seite *Gespeicherte Angaben* mit Kontaktdaten, Bankverbindung, SEPA-Mandat, Kassenzeichen, Bemerkung und den Vorgängen zum Pächter und zu seinen Verträgen (ohne Namen der Bearbeiter).
- **XML-Dateien ohne DTD** (Core #29): Excel-/ODS-Tabellen und NAS-Dateien mit Dokumenttyp-Deklaration oder Entitäten werden beim Import abgewiesen (Schutz vor Entitäten-Expansion, unabhängig von der expat-Version).
- **Wiederherstellung einer Sicherung** übernimmt `vorgang.altbestand` nicht mehr aus der Datei (wie schon die Versionsmarken `schema.*`). **`make db-update` erforderlich** (Rechte werden neu gesetzt).
- **Endgültig löschen nur Verwaltung** (Core #9): *Vertrag löschen*, *Verträge zusammenführen* und das Löschen von Pächtern (auch bei Pächter-Doubletten) dürfen nur noch Anmeldungen mit der Rolle `pacht_verwaltung`, wie die Fachadministration in der Web-Anwendung. An den übrigen Arbeitsplätzen sind diese Menüpunkte gesperrt; Pächter lassen sich dort weiterhin deaktivieren. Die Datenbank setzt das selbst durch. Pachtflächen und Dokumente löscht weiterhin jeder Arbeitsplatz. **`make db-update` erforderlich** (Rechte werden neu gesetzt).
- **Begründungspflicht in der Datenbank** (#463): Schreibt der Aktionskatalog eine Begründung vor, lehnt jetzt auch die Datenbank Änderungen aus dem Plugin ohne Grund ab; nichts wird gespeichert, und das Plugin meldet „Für „…“ ist eine Begründung vorgeschrieben“. Die Dialoge fragen wie bisher vorab. Ausgenommen sind die Bearbeitung der Geometrie (auch direkt in der Karte), die ALKIS-Fortführung, Importe und Skripte mit eigener Verbindung. *Verträge zusammenführen* fragt jetzt nach der Begründung, weil dabei die Quellverträge gelöscht werden. **`make db-update` erforderlich** (neue Versionsmarke `schema.vorgang`)
- **Lizenz:** Das Plugin steht unter der GPL-3.0-or-later mit Zusatzbestimmungen nach § 7 (`LICENSE`, `NOTICE` mit Urhebern und Ursprung, `THIRD-PARTY-NOTICES.md`). *Über die Pachtverwaltung* hat einen Abschnitt *Lizenz*: Copyright, Lizenz, keine Gewährleistung und Links auf die drei Dateien. Das Plugin-Paket enthält sie, dazu LICENSE und NOTICE des Kerns unter `_kern/`; fehlt eine, bricht `make package` ab.
- **Eine Dokumentation für alle drei Repositories:** Die Dokumentation liegt im Kern (`kern/docs/`, Einstieg `kern/docs/README.md`). Das Handbuch des Plugins ist dort Kapitel 5; die Hilfe im Plugin und das Plugin-Paket lesen es von dort, die Bilder liegen unter `kern/docs/bilder/`. Die bisherige `BEDIENUNGSANLEITUNG.md` und das Verzeichnis `docs/` entfallen. Dieser Changelog liegt jetzt als `CHANGELOG.md` im Wurzelverzeichnis; `generate_manual.py` und die Icon-Sets liegen unter `scripts/`
- **Grenzen für fremde Dateien** (Kern #14): Der Tabellenimport (XLSX, ODS, CSV) nimmt höchstens 50 MB je Datei bzw. entpacktem Teil an, dazu bis 100.000 Zeilen und 1.000 Spalten. GeoPackages werden nur lesend geöffnet, eigene Funktionen der Datei laufen nicht. PDFs werden höchstens bis Seite 500 gelesen. Beim Ordnerimport bleiben Verknüpfungen auf Dateien außerhalb unberücksichtigt.
- **Warnung bei Superuser- oder Eigentümer-Anmeldung** (#444): Meldet sich das Plugin als Superuser oder als Eigentümer des Schemas `pacht` an, weist es einmal je Sitzung darauf hin, dass dieses Konto für Installation und Datenbank-Update gedacht ist, nicht für die Tagesarbeit. Ist keine Anmeldung eingetragen, nennt die Meldung den Weg zum Verbindungsdialog. Installationsanleitung und README: Variante A und die Zugangsdaten des Containers nur für Entwicklung und Test; Arbeitsplätze melden sich persönlich an
- **Dokumente sicher öffnen** (#443): „Öffnen“ startet nur noch Dateitypen aus einer festen Liste (PDF, Bilder, Office-Dokumente ohne Makros, Text/CSV); andere wie `.hta`, `.bat`, `.lnk` oder `.exe` nur über „Speichern unter“. Geöffnet wird immer eine Kopie mit bereinigtem Namen in einem eigenen temporären Verzeichnis (beim Beenden von QGIS entfernt), nie die Datei der Ablage. Pfade außerhalb der Dokumentablage, auch fremde Netzwerkfreigaben, werden ohne Zugriff abgewiesen. Gilt für den Reiter *Dokumente*, die Dokumentprüfung und die PDF-Vorschau der Vertragstexte
- **Dateinamen der Dokumente ohne Pfad** (Kern #7): Die Datenbank weist Dateinamen mit `/`, `\`, `.` oder `..` ab; der Kern speichert nur bereinigte Namen. **`make db-update` erforderlich** (Versionsmarke `schema.dokumente`)
- **Eigene SQL-Auswertungen abgesichert** (Kern #6): Sie laufen schreibgeschützt mit den Rechten der Rolle `pacht_lesen`, auch wenn der Eigentümer die Statistik öffnet; ob es genau eine Abfrage ist, prüft die Datenbank. Anlegen, Ändern und Löschen nur mit `pacht_verwaltung`. Beim GeoPackage-Zusammenführen werden keine SQL-Auswertungen mehr übernommen. **`make db-update` erforderlich** (Versionsmarke `schema.statistik`)
- **Abgestufte Datenbankrollen** (Kern #9): `pacht_lesen` (nur lesen), `pacht_arbeitsplatz` (Fachdaten bearbeiten) und `pacht_verwaltung` (zusätzlich Ersteller, Aktionsarten, Dokumentablage, zugelassene Dateitypen, Logo, `plugin.modus`). Die Datenbank setzt das durch, nicht das Plugin: Eine Anmeldung nur in `pacht_lesen` schaltet das Plugin auf „nur lesen“, geschützte Einstellungen ohne `pacht_verwaltung` lehnt der Stammdaten-Dialog mit Hinweis ab. **Wer bisher mit `pacht_arbeitsplatz` Ersteller, Dokumentablage oder Logo gepflegt hat, braucht `GRANT pacht_verwaltung TO …`.** **`make db-update` erforderlich** (neue Versionsmarke `schema.vorgang`)
- **Vorgangsprotokoll gegen Abschalten und Fälschen gesichert** (Kern #8, #9): `KOMMUNAL_PACHT_VORGANG=aus` bzw. `pacht.vorgang`/`pacht.protokoll = 'aus'` wirken nur noch für den Eigentümer der Datenbank. Arbeitsplätze schreiben Einträge nur über die Datenbankfunktion; Datenbankbenutzer und Zeitpunkt setzt die Datenbank, maßgeblich ist der Datenbankbenutzer – deshalb persönliche Logins je Arbeitsplatz. Historie und Löschprotokoll sind nur anfügbar, Funktionen nicht mehr für alle Datenbankbenutzer ausführbar. **`make db-update` erforderlich** (neue Versionsmarken `schema.vorgang`, `schema.pachtflaeche_status`)
- **CSV-Exporte ohne Formeln** (Kern #12): Räumliche Abfrage, Vorgangsjournal, Dokumentprüfung, Passwortliste der Pächter-Pakete sowie Statistik, Vorgangsauszug und Nacharbeitsliste aus dem Kern stellen Zellen mit führendem `=`, `+`, `-`, `@`, Tab oder Wagenrücklauf ein `'` voran, damit Excel und LibreOffice sie nicht als Formel ausführen. Zahlen bleiben Zahlen
- **Kern 1.1.0, Kartenfilter-Vorlagen nur aus Regeln** (Sicherheitsprüfung 12/2026, Core #5): Eine Vorlage speichert nur noch das aus ihren Regeln erzeugte SQL. Ein von Hand geänderter Filterausdruck lässt sich mit *Nur auf Karte anwenden* nutzen; beim Speichern fragt der Dialog, ob stattdessen die Regeln gespeichert werden sollen. Ausdrücke mit `;`, Kommentaren oder Dollar-Quotes werden abgelehnt, Prüfabfragen laufen schreibgeschützt. Ältere Vorlagen nur mit freiem SQL erscheinen im Filterdialog als *[ungültig]* und lassen sich aus Regeln neu anlegen oder löschen; im Menü, im Reiter *Flurstücke* und in der Kartenkopie stehen sie nicht mehr zur Wahl. Beim GeoPackage-Import werden solche Vorlagen übergangen
- **Kein Standardkonto für die Datenbank** (Kern 1.1.0, Core #10): Ohne Benutzer und Passwort im Verbindungsdialog bzw. in `POSTGRES_USER`/`POSTGRES_PASSWORD` meldet sich das Plugin nicht mehr still als `pacht_admin` an, sondern zeigt *Keine Verbindung*. Neu: `POSTGRES_PASSWORD_FILE`, `POSTGRES_SSLMODE`, `POSTGRES_SSLROOTCERT`
- **Kern-Paket `pachtkern`** (#426): Die Fachdienste ohne QGIS, das Basisschema und das Datenbank-Update liegen jetzt im Paket `kern/pachtkern`, das Plugin und Web-Anwendung gemeinsam nutzen. Im Plugin bleiben die QGIS-Teile (Layer, Lageplan- und Kartenkopie-Layout, Statistik-Layer, PDF/ODT des Vertragstexts, Verbindung aus dem QGIS-Profil). Das Plugin-ZIP bringt den Kern unter `_kern/` mit. Init-Skripte jetzt unter `kern/pachtkern/schema/init/`; `make db-update` ruft `python -m pachtkern.schema` auf (bisher `scripts/db_update.py`). Schema und Versionsmarken bleiben unverändert. Die Einträge zur Web-Anwendung stehen künftig im Repository Pachtverwaltung-Web (`client/CHANGELOG.md`)
- **Getrennte Datenbanken** (#426): Plugin und Web-Anwendung arbeiten nicht mehr parallel auf derselben Datenbank; wechselt eine Kommune ins Web, übernimmt der Betrieb den Bestand einmalig (Anleitung im Repository Pachtverwaltung-Web). Bedienungsanleitung Kap. 10.3 entsprechend angepasst; der Schutz des Plugins für Datenbanken der Web-Anwendung bleibt
- **Repository heißt Pachtverwaltung-QGIS**: neuer Name des Plugin-Repositories (vorher *PachtvertragApp*), passend zu Pachtverwaltung-Web und Pachtverwaltung-Core. Alte Links und Git-Adressen leiten um; im eigenen Klon `git remote set-url origin git@github.com:knuwe1/Pachtverwaltung-QGIS.git`. Die Datenbank des Plugins hängt nicht mehr vom Ordnernamen ab (fester Compose-Projektname, #439)
- **Drei Repositories** (#426): Dieses Repository enthält nur noch das Plugin. Die Web-Anwendung liegt in *Pachtverwaltung-Web*, der Kern in *Pachtverwaltung-Core* und ist hier als Git-Submodul `kern/` (Tag `v1.0.0`) eingebunden – Klonen mit `--recurse-submodules`. `make lageplan-referenz` und `scripts/vertragstext_referenz.py` schreiben die Referenzen in den Klon der Web-Anwendung (`PACHT_WEB_REPO`, Vorgabe `../Pachtverwaltung-Web`); `make kern-test` ruft die Tests des Kerns auf. Stand vor der Trennung: Tag `v1.1.1-vor-trennung`

### Behoben

- **Passwortliste der Pächter-Pakete an eigenem Ablageort** (#452): Die Liste liegt nicht mehr in einem Unterordner des Paketordners, sondern an einem Ort, den der Dialog unter *Passwortliste* abfragt. Liegt er im Zielordner der Pakete (oder umgekehrt), bleibt *Erzeugen* gesperrt. Unter Linux und macOS ist die Datei nur für den eigenen Benutzer lesbar.
- **Integritätsprüfung mit Anker** (#463): Vorgangsjournal und Vorgangsauszug merken sich im QGIS-Profil den Stand der letzten unauffälligen Prüfung je Datenbank und geben ihn der nächsten Prüfung mit. So fällt auch ein gekürztes Ende der Prüfsummen-Kette auf.
- **CI und Plugin-Paket gehärtet** (#451): Das Paket enthält nur noch in Git versionierte Dateien von Plugin und Kern, ohne den Demobestand. Die mitgelieferten Komponenten (pypdfium2, Tesseract) übernimmt es nur nach ihrer Prüfsummenliste (`SHA256SUMS`, von `make vendor-ocr` angelegt); fehlt eine Datei oder ist sie verändert, bricht `make package` ab. Neben dem ZIP entsteht `<zip>.sha256`; `make release` baut nur aus einem sauberen Stand auf dem Tag `v<version>`. pypdfium2 jetzt 5.15.2 (vorher 4.30.0); **vor dem nächsten Paket `make vendor-ocr` ausführen**. Die Texterkennung sucht Tesseract, `pdftotext` und `pdfinfo` nur in absoluten Verzeichnissen von PATH, nie im Arbeitsverzeichnis (Kern). CI: Rechte nur lesend, `KERN_TOKEN` bleibt nicht im Arbeitsverzeichnis, Actions per Commit-SHA, Images per Digest, Dependabot; neuer Job `pruefung` mit pip-audit und Stückliste (SBOM), bandit und gitleaks, lokal `make pruefen`.
- **Datenbankwerte in Dialogen nur noch als Text** (#449): Namen, Vertragsnummern, Losbezeichnungen, Titel, Begründungen, ALKIS-Eigentümer, Inhalte importierter GeoPackages und Fehlermeldungen werden in formatierten Texten maskiert (zentral `core/richtext.py`). Enthält ein Wert HTML wie `<b>` oder `<img>`, erscheint er wörtlich und kann Sicherheitsdialoge (Löschen, Zusammenführen) oder das Vorgangsprotokoll nicht mehr verfälschen. Vertragstext, Statistikbericht und der Texteditor laden Bilder nur noch eingebettet, nicht mehr aus lokalen Dateien oder Netzpfaden (`\\server\…`).
- **Temporäre Dokumentkopien werden gelöscht** (#450): Geöffnete Dokumente und Vertragstext-Vorschauen liegen seit #443 je in einem eigenen, nur für den Benutzer lesbaren temporären Verzeichnis. Diese werden jetzt auch beim Entladen des Plugins gelöscht, nicht erst beim Beenden von QGIS. Beim Start entfernt das Plugin Reste, die älter als einen Tag sind (nach einem Absturz), und das Verzeichnis `kommunal_pacht_dokumente` älterer Versionen.
- **Datenbank-Passwort nicht mehr im Klartext, TLS einstellbar** (#446): Benutzer und Passwort liegen verschlüsselt in der Authentifizierungsdatenbank von QGIS; das Profil enthält nur deren Kennung. Die Layer-Quellen verweisen mit `authcfg` darauf und enthalten kein Passwort mehr, auch nicht in gespeicherten Projekten. Ein bisher gespeichertes Passwort wird beim ersten Start übernommen und aus dem Profil gelöscht; dabei fragt QGIS einmal nach dem Master-Passwort bzw. lässt eines festlegen. Der Verbindungsdialog stellt die TLS-Stufe (`sslmode`) und ein CA-Zertifikat ein; ohne Angabe gilt für entfernte Server `require`. Fachdienste und Layer nutzen dieselbe Stufe.
- **Datenbank-Container der Entwicklung gehärtet** (#448): Datenbank (55432) und pgAdmin (8080) sind nur noch von diesem Rechner aus erreichbar; ins Netz öffnen sie `POSTGRES_BIND`/`PGADMIN_BIND=0.0.0.0`. `docker-compose.yml` hat kein Vorgabe-Passwort mehr: `make up` legt beim ersten Aufruf `.env` an, für ein neues Volume mit Zufallspasswort, für ein bestehendes mit dem bisherigen Passwort. pgAdmin läuft mit Anmeldung (Server-Modus) und fester Version, beide Images mit Digest. `make reset-db` und `make uninstall` verlangen `CONFIRM=ja`; sie und `make simulate-fortfuehrung` laufen nur, wenn der Container ausschließlich den Demobestand „Musterstadt“ enthält (sonst bewusst mit `ECHTDATEN=ja`). Die temporären Demo-Container von `make handbuch` und `make lageplan-referenz` sind ebenfalls nur lokal erreichbar.
- **Logo im Lageplan: Endung aus der Datenbank geprüft** (#447): Die Endung des Logos wird jetzt auch beim Lesen aus den Stammdaten gegen PNG, JPG und SVG geprüft, nicht nur beim Hochladen. Der Name der temporären Logo-Datei entsteht nur aus einer zulässigen Endung. Ein in der Datenbank veränderter Wert wie `..\..\a.bat` kann so keine Datei außerhalb des temporären Verzeichnisses mehr anlegen; das Logo entfällt dann.
- **Tabellenimport ohne feste Vorgaben der Pilotkommune** (#436): ALKIS-Präfix, Vertrags- und Pächter-Präfix sowie der Ort neuer Pächter kommen aus den Vorgaben der Kommune (`pacht.einstellung`, `import.*` – dieselben wie in der Web-Anwendung) und lassen sich im Dialog ändern; nach dem Import werden sie gemerkt. Ohne Eintrag gelten neutrale Vorgaben (häufigstes ALKIS-Präfix des Bestands, `IMP-<Jahr>`, `P-`, kein Ort). Testvorlagen, Tests und Beispiele nutzen nur noch Musterstadt; ein Test verhindert neue Ortsangaben der Pilotkommune. Kern 1.0.1
- **Plugin-Tests mit frischen Demodaten** (#434): Die Testkopie bekommt einen eigenen Testbestand (freie Flurstücke in Flur 9 von Musterstadt-Nord), einige Tests prüfen nicht mehr Werte des gewachsenen Arbeitsbestands. Alle 163 Tests laufen jetzt auch gegen eine frisch aus dem Basisschema aufgebaute Datenbank und deshalb in der Plugin-CI (Job `tests`). Dabei behoben: Ein Port 5432 aus der Umgebung (`POSTGRES_PORT`) wurde wie ein alter gespeicherter Port auf 55432 umgestellt

## 1.1.1 – 30.11.2026

Phase 5 des Konzepts ist abgenommen: Die Web-Anwendung arbeitet auf iPad, Android- und Windows-Tablets im Außendienst, auch ohne Netz – Pakete für Begehungen, Feststellungen mit Fotos, Flächenvorschläge, Abgleich und Übernahme im Büro. Dazu in der Hilfe „Über die Pachtverwaltung“ und „Was ist neu“.

## 1.1.0 – 29.11.2026

Die Pachtverwaltung läuft jetzt auch als Web-Anwendung ohne QGIS – parallel zum Plugin auf derselben Datenbank (Phasen 0 bis 4 des Konzepts: Auskunft, Sachdaten, Geometrie und Druck, Massenverarbeitung und Verwaltung). Im Plugin neu: Pächter-Doubletten, Pächter löschen oder deaktivieren, Übersichtsfenster im Lageplan.

### Neu

- **Pächter-Doubletten finden und vereinigen** (*Daten → Pächter-Doubletten suchen …*, Tab *Pächter* per Rechtsklick, #254): Der Suchlauf vergleicht alle Pächter nach Name (ohne Rechtsform und Anrede, Umlaute gleichgesetzt, Reihenfolge von Vor- und Nachname egal) sowie Betriebsnummer, IBAN, E-Mail, Telefon und Anschrift und listet mögliche Doubletten mit Ähnlichkeit und Grund; Paare lassen sich als **„keine Doublette“** markieren. Bei der Vereinigung wählt der Benutzer den Ziel-Pächter und dessen Angaben je Feld; Verträge, Bewirtschafter-Angaben der Pachtflächen und Aufgabenlisten gehen auf das Ziel über, die Quell-Pächter werden gelöscht (Standard) oder deaktiviert. Begründung Pflicht (einstellbar), Eintrag „Pächter vereinigt“ in den Vorgängen aller Beteiligten. Neue Tabelle `pacht.partei_keine_doublette` (Init-Skript `24_paechter_doubletten.sql`), in der GeoPackage-Sicherung enthalten (Schema 1.13.0)
- **Pächter löschen oder deaktivieren** (Tab *Pächter*, Leiste oder Rechtsklick, #259): Pächter ohne Vertrag (auch ohne abgelaufenen) lassen sich deaktivieren, reaktivieren oder löschen, auch mehrere auf einmal. Der Dialog nennt vorher die Bezüge: Pächter mit Vertrag bleiben, Bewirtschafter-Angaben werden beim Löschen geleert, Einträge in Aufgabenlisten entfallen mit einer Notiz an der Aufgabe. Begründung nach Aktionskatalog. Der Vorgang des Pächters bleibt mit einer Momentaufnahme aller Angaben erhalten und wird mit dem Grund abgeschlossen; wegen der Aufbewahrungspflicht wird nichts geschwärzt. Neuer Filter im Tab *Pächter*: aktive, aktive ohne Vertrag, inaktive (ausgegraut), alle
- **Lageplan mit Übersichtsfenster** (#261): Unten links im Kartenrahmen zeigt ein kleines Fenster ohne Text den Umriss der Gemarkung (aus den ALKIS-Flurstücken gebildet) und rote Marker an der Lage der Pachtflächen bzw. Flurstücke des Blatts. Die Blattplanung weicht dem Fenster wie dem Schriftfeld aus. Abschaltbar in den Stammdaten, Seite *Lageplan* (Einstellung `lageplan.uebersicht`)

### Geändert

- **NAS-Import ohne GDAL nutzbar und sparsamer** (#369): Ist GDAL nicht vorhanden, wandelt `core/gml_geometrie.py` die GML-Flächen um, mit demselben Ergebnis wie GDAL. Das Lesen gibt gelesene Objekte frei: Eine 341-MB-Datei braucht unter 400 MB Speicher statt 1,7 GB. Die Tabellen werden ohne Eigentümerrechte an den Sequenzen geleert. Die Kommandozeile bleibt unverändert.
- **Excel-Import im Plugin:** „Ersetzen“ braucht keine Eigentümerrechte an den Sequenzen mehr; der Hinweis zu Teilflächen nennt den Weg ohne QGIS („Umriss der Pachtfläche zuschneiden“). Präfix und Ort neuer Pächter sind Parameter des Fachdienstes; im Plugin bleiben die bisherigen Werte voreingestellt (#368).
- **GeoPackage-Wiederherstellung ohne Eigentümerrechte an Sequenzen** (#367): Das Leeren beim Ersetzen nutzt kein `RESTART IDENTITY` mehr. Die Sequenzen aller geleerten Tabellen, auch der per CASCADE mitgeleerten, stehen danach auf dem höchsten eingespielten Wert. Bisher standen mitgeleerte Tabellen auf 1, auch wenn höhere IDs eingespielt wurden. Die Schutzfunktion der Vorgänge lässt den Pflegemodus zusätzlich der Rolle `pacht_bestand` zu (Versionsmarke `schema.vorgang` neu). Die Begründungspflicht der Web-Quellen gilt im Pflegemodus nicht für die zurückgeschriebene Geschichte (Migration 0013).
- **Behoben – Losangaben ändern ohne Grund im Vorgang:** Beim Ändern der Losangaben im Plugin fehlten Grund und Bearbeiter im Vorgangseintrag. Beim Umriss, Beenden und Verschmelzen waren sie vorhanden. Gefunden im Paralleltest der Abnahme Phase 3 (#343).
- **Behoben – Pachtlose verschmelzen scheiterte mit Datenbankfehler:** Liefen die Vorgänge mit (Normalfall), brach das Verschmelzen mit „type of parameter … does not match that when preparing the plan“ ab – im Plugin und im Web. Der Trigger für die Vorgänge der Flurstücke las die Angaben eines bestehenden und eines gelöschten Loses mit unterschiedlichen Typen. `pacht.fn_vorgang_flurstueck` liest jetzt feste Typen (`22_vorgang.sql`, Migration 0011 der Web-Anwendung, #336)
- **Behoben – Speichern scheiterte bei Werten wie einem Datum:** Eine Telefonnummer wie „0000-16-26“ hielt die Vorgangsprotokollierung für ein Datum; das Speichern brach mit einem Datenbankfehler ab (Plugin und Web). `pacht.fn_vorgang_wert` wandelt jetzt nur gültige Datumsangaben um (`22_vorgang.sql`, Migration 0010 der Web-Anwendung, #313)
- **Kartenfilter-Regeln ohne Qt:** Die SQL-Bausteine des Kartenfilters liegen jetzt in `core/kartenfilter_regeln.py` statt im Filterdialog, damit Plugin und Web-Anwendung dieselben Regeln nutzen (#285)
- **Parallelbetrieb mit der Web-Anwendung** (#273): Betreut die Web-Anwendung eine Datenbank (Tabelle `pacht_migration.angewendet`), ändert das Plugin das Schema nicht mehr selbst und weist in Meldungsleiste und Statuszeile darauf hin. Passt der Stand nicht zur Plugin-Version oder ist `plugin.modus = nur_lesen` gesetzt, arbeitet es **nur lesend**: Datenbanksitzungen sind schreibgeschützt, der Pachtflächen-Layer gesperrt (Bedienungsanleitung Kap. 10.3)
- **Vertragstext ohne QGIS ladbar:** `core/vertragstext_satz.py` lädt Qt erst beim Erzeugen von PDF und ODT. Platzhalter und Layout sind so auch ohne QGIS nutzbar, etwa für Schemapflege und Web-Anwendung (#271)
- **Behoben – Prüfsummen nach dem Wiederherstellen:** Die Sicherung schrieb die Details der Vorgangseinträge über Python-Objekte, dabei wurden z. B. aus `0.00` `0.0`. Nach dem Wiederherstellen meldete die Integritätsprüfung solche Einträge als verändert. Die Details werden jetzt unverändert gesichert. Bereits erstellte Sicherungen mit solchen Einträgen behalten den Befund
- **GeoPackage-Wiederherstellung erhält Zeitstempel:** Pächter, Verträge und Pachtflächen behalten ihr `erstellt_am`, Pächter und Verträge auch ihr `aktualisiert_am` aus der Sicherung, statt den Zeitpunkt der Wiederherstellung zu bekommen (#256)
- **Tests gegen eine Kopie der Datenbank:** Die Live-Tests laufen gegen eine temporäre Kopie `kommunal_pacht_testlauf` und verändern die Arbeitsdatenbank nicht mehr (#256)

### Hinweise zum Update

- **Datenbank-Update erforderlich:** neues Init-Skript `24_paechter_doubletten.sql`, geändertes `22_vorgang.sql` (Funktionen `fn_vorgang_wert` und `fn_vorgang_flurstueck`, Versionsmarke `schema.vorgang`). Bestehende Datenbanken mit `make db-update` aktualisieren; mit Eigentümerrechten spielt das Plugin die Änderung beim Verbinden selbst ein.

## 1.0.0 – 21.11.2026

Erste Hauptversion: Mit den Vorgängen ist jede Aktion an Verträgen, Pächtern und Flurstücken lückenlos und prüfbar dokumentiert.

### Neu

- **Pächter-Paket** (*Daten → Pächter-Pakete erzeugen …*, Tab *Pächter*): je Pächter eine **passwortverschlüsselte HTML-Datei**, die ohne Installation in jedem Browser läuft (Windows, Linux, Android): Übersicht mit Fristen, **Karte** der eigenen Pachtflächen über den Flurstücksgrenzen (online mit basemap.de, offline nur Flurstücksgrenzen; Nachbarn ohne Eigentümer), Verträge, Flächenliste mit Export (CSV, GeoJSON), **Dokumente** (Vertragsscan, Lageplan, Vertragstext; sonstige Dokumente mit Freigabe „im Pächter-Paket mitgeben“) und Auswertungen. Passwort je Pächter zufällig (Passwortliste für den getrennten Versand) oder eines für alle; AES-256 mit PBKDF2, Entschlüsseln im Browser. Jede Erzeugung steht im Vorgang des Pächters. Neue Spalte `pacht.dokument.fuer_paechter` (Init-Skript `23_paechter_paket.sql`)
- **Vorgänge, Etappe 3 – Journal, Auszug, Integrität, Auswertungen:** **Vorgangsjournal** (*System → Vorgangsjournal …*) über alle Vorgänge mit Filtern nach Zeitraum, Objekt, Sicht, Aktion, Akteur, Quelle und Text, CSV-Export. **Vorgangsauszug als PDF** aus jeder Vorgangsakte (beim Vertrag wahlweise als Dokument abgelegt). **Prüfsummen-Kette:** Einträge werden versiegelt (laufende Nummer, SHA-256 über Inhalt und Vorgänger); *Integrität prüfen* meldet veränderte, entfernte oder eingeschobene Einträge. Statistik-Gruppe **Vorgänge** mit sechs Auswertungen (u. a. Aktionen je Bearbeiter, Schritte ohne Begründung, ruhende Verträge)
- **Vorgänge, Etappe 2 – einheitliche Begründungen:** Der Aktionskatalog (*Stammdaten → Vorgänge*) legt je Aktion fest, ob beim Speichern eine Begründung **Pflicht** ist; dann fragt der Dialog danach (Vertrag speichern bei Status-, Pächterwechsel oder geänderten Angaben, Pächter bzw. Pachtfläche anlegen, Dokument ändern oder löschen, Dokumentprüfung) und die Begründung steht bei allen Einträgen dieses Speicherns. Die Vorgänge nennen die **Quelle** einer Änderung (Excel-Import, Dokumentenordner, Vertragsscan, Kopie, Zusammenführung, ALKIS-Fortführung, Aufteilen, Lageplan …). Kopien und deren Prüfung sowie Aufgaben am Vertrag (angelegt, erledigt mit Notiz, verworfen, wieder geöffnet) stehen im Vorgang. Akteur ist überall der Anmeldename (statt „Sachbearbeitung (QGIS)“)
- **Vorgänge – lückenlose Dokumentation:** Jeder Vertrag, jeder Pächter und jedes Flurstück hat genau einen Vorgang (Nummer VG-V/P/F-…) für seinen ganzen Lebenszyklus. Darin stehen chronologisch alle Aktionen mit Zeitpunkt, Akteur (Anmeldename, Name aus den Stammdaten), Aktion, Begründung, alten und neuen Werten und Quelle – auf drei Ebenen: **fachlich** (Prozessschritte), **Bearbeitung** (Änderungen alt → neu) und **technisch** (jede Datenbankänderung). Erfasst wird in der Datenbank selbst, auch bei Bearbeitung direkt in QGIS und bei Importen. Einträge lassen sich nicht ändern oder löschen; ein Vorgang überdauert sein Objekt. Ansicht als **Vorgangsakte** mit wählbarer Sicht (fachlich, mit Bearbeitung, komplett, technisch), Suche, Details, Geschäftsvorfall, verknüpften Vorgängen und CSV-Export – Tab *Vorgang* in den Vertragsdetails, Pächter-Tab, Flurstücke-Tab und Menü. Die bisherige Historie, das Löschprotokoll und der Altbestand werden übernommen. Neue Tabellen `pacht.vorgang`, `vorgang_aktion`, `vorgang_aktionsart`, `vorgang_feld` (Init-Skript `22_vorgang.sql`), in der GeoPackage-Sicherung enthalten (Schema 1.12.0)
- **Kartenkopie** (Tab *Flurstücke* und Menü *Pachtverwaltung → Karte*): die durch den Kartenfilter bzw. eine Filtervorlage ausgewählten Pachtflächen und/oder Flurstücke auf einer Karte – dick rot umrandet, jedes Objekt einzeln oder als Umriss aneinanderliegender Objekte. Papier DIN A4 oder A3, Hoch-/Querformat und Maßstab automatisch, Blattrand und Textblock unten rechts; Vorschau im Dialog, Speichern als PDF, SVG und/oder PNG. Der Textblock ist unter *Stammdaten → Kartenkopie* frei einstellbar: Logo, Titel, Nordpfeil mit Maßstab, eigene Texte mit Platzhaltern ({datum}, {massstab}, {filter}, {inhalt} …) und eine Liste der dargestellten Objekte

### Geändert

- **Tab „Historie“ → „Vorgang“:** Die Vertragsdetails zeigen statt der Historie die Vorgangsakte; sie enthält alle bisherigen Historieneinträge (Fortführungen, Flächenbearbeitungen, Beenden, Löschen, Vertragswechsel, Zusammenführungen) und alle weiteren Aktionen. Der Zuschnitt einer Pachtfläche zählt zur fachlichen Sicht

### Hinweise zum Update

- **Datenbank-Update erforderlich:** neue Init-Skripte `22_vorgang.sql` (Vorgänge) und `23_paechter_paket.sql` (Freigabe von Dokumenten für das Pächter-Paket). Bestehende Datenbanken mit `make db-update` aktualisieren; mit Eigentümerrechten spielt das Plugin die Änderung beim Verbinden selbst ein und übernimmt dabei einmalig den Altbestand (Verträge, Pächter, Flurstücksbezüge, Historie, Löschprotokoll, Kopien).
- **Rechte:** Die Rolle `pacht_arbeitsplatz` darf Vorgänge lesen und Einträge anfügen, aber nicht ändern oder löschen.
- **GeoPackage:** Sicherungen haben das Schema 1.12.0 und enthalten die Vorgänge; beim Wiederherstellen werden sie aus der Sicherung übernommen, beim Zusammenführen wird der Import selbst protokolliert.

## 0.9.9 – 21.11.2026

### Neu

- **Kartenfilter mit Pachtdaten und Lage:** Die Filterregeln für Flurstücke (*Regeln …* im Tab *Flurstücke*) kennen neben ALKIS-Merkmalen jetzt auch **Pachtdaten** – Merkmale von Vertrag (Status, Vertragsart, Pachtende, Kündigungsfrist, Hauptnutzung, Fläche, Jahrespacht, Pächter, Aktenzeichen, Dokumente), Pachtlos (Nutzungsart, Fläche, Bezeichnung, Teilfläche) und Pächter (Ort, Anzahl Verträge, Fläche) sowie *verpachtet ja/nein* – und **räumliche Regeln**: Lage zu Objekten eines beliebigen Layers (liegt darin, liegt ganz darin, höchstens n m entfernt). Die Pachtflächen folgen je Pachtlos; Vorlagen speichern die Gebiete mit und gelten auch ohne den Layer
- **Namenserkennung mit Regelwerk:** Beim Einlesen von Vertragsscans und Dokumentenordnern bestimmt ein Regelwerk den Pächter – Artikel, Anreden und Füllwörter sind kein Name („der Firma“ leitet nur die nächste Zeile ein), Firmen werden an der Rechtsform erkannt (GmbH, AG, GbR, KG …), Vereine an „e. V.“ oder ihrer Bezeichnung, dazu öffentliche Einrichtungen (Freiwillige Feuerwehr, Kirchengemeinde, Zweckverband …) und Betriebe (Hof, Gärtnerei …); hinter „Ansprechpartner“, „vertreten durch“ oder „z. Hd.“ steht der Ansprechpartner, nicht der Pächter. Die eingebauten Listen lassen sich unter *Stammdaten → Namenserkennung* um eigene Einträge ergänzen und dort ausprobieren. Der Abgleich mit dem Bestand ignoriert Rechtsform und Anrede
- **Dokumente der Verträge prüfen** (Menü *Pachtverwaltung → Daten*): liest die abgelegten Vertragsscans und sonstigen Dokumente erneut, erkennt Dokumentart, Pächter und Flurstück und vergleicht sie mit dem Vertrag. Die Auswertungsliste bewertet jedes Dokument (stimmt, Abweichung, unklar, nicht prüfbar) und macht Vorschläge; Dokumente lassen sich daraus **neu zuordnen** oder in ihrer **Art ändern**, außerdem lässt sich der **Pächter des Vertrags ändern** (auf einen Pächter des Bestands oder einen aus dem Dokument neu angelegten); Einträge lassen sich abhaken und mit Notiz versehen; Export als CSV
- **Prüfliste als Aufgabe:** Der Stand einer Dokumentprüfung (Erkanntes, Haken, Notizen, Bearbeitungen) lässt sich als Aufgabe speichern und später – aus der Aufgabe oder über „Gespeicherte Prüfliste laden …“ – wieder öffnen, um daran weiterzuarbeiten; beim Laden wird gegen den aktuellen Stand neu bewertet, ohne die Dokumente erneut zu lesen. Neue Tabelle `pacht.aufgabe_pruefliste` (Init-Skript `21_dokumentpruefung.sql`), in der GeoPackage-Sicherung enthalten (beim Wiederherstellen)
- **Dokumentenordner verarbeiten** (Menü *Pachtverwaltung → Daten*): durchsucht einen Ordner mit Unterordnern nach PDF-Dokumenten und klassifiziert jedes – Dokumentart (Pachtvertrag oder sonstiges), Flurstück und Pächter. Eindeutig klassifizierte Dokumente werden am passenden Vertrag abgelegt (Pachtvertrag als Vertragsscan, sonstiges als sonstiges Dokument); gibt es zu einem Pachtvertrag noch keinen Vertrag, entsteht er als Entwurf – bei Bedarf mit neuem Pächter. Abgelegte Dateien wandern nach „Pachtverwaltung - bearbeitete Dokumente“ – je Vertrag in einen Unterordner mit der Vertragsnummer –, alles andere bleibt liegen. Der Vorgang läuft **zuerst als Prüfung** ohne Änderungen (Start mit „Prüfen“, Fortschrittsbalken, jederzeit abbrechbar), zeigt eine Zusammenfassung und wird erst nach Rückfrage ausgeführt; jeder Schritt steht in einem Protokoll im Zielordner

### Geändert

- **Menü „Pachtverwaltung“ gegliedert:** statt einer langen Liste zwei Ebenen – oben die Anzeige-Schalter und *Statistik …*, darunter die Untermenüs *Verträge*, *Pachtflächen*, *Karte*, *Aufgaben*, *Kataster (ALKIS)*, *Daten*, *System* und *Hilfe*

### Behoben

- Dokumentenordner: Aus „der Firma“ mit dem Namen in der nächsten Zeile entstand ein Pächter namens „der“. Solche Angaben gelten nicht mehr als Name; die Firma wird erkannt, der Ansprechpartner festgehalten
- Dokumentenordner und Dokumentprüfung lesen PDFs mit Textebene ohne Texterkennung (die Unterschriftsprüfung entfällt dort) – deutlich schneller bei vielen Dokumenten

### Hinweise zum Update

- **Datenbank-Update erforderlich:** neues Init-Skript `21_dokumentpruefung.sql` (Prüflisten der Dokumentprüfung). Bestehende Datenbanken mit `make db-update` aktualisieren; mit Eigentümerrechten spielt das Plugin die Änderung beim Verbinden selbst ein.
- **Menü:** Das Menü *Pachtverwaltung* ist in Untermenüs gegliedert; die ALKIS-Filterregeln heißen jetzt *Kataster (ALKIS) → Filterregeln für Flurstücke …*.
- **Namenserkennung:** Eigene Einträge des Regelwerks pflegen Sie unter *Stammdaten → Namenserkennung*; ohne eigene Einträge gilt das eingebaute Regelwerk.
- **Kartenfilter:** Vorhandene Filtervorlagen gelten unverändert weiter.
- **GeoPackage:** Sicherungen haben das Schema 1.11.0 und enthalten zusätzlich die Prüflisten der Dokumentprüfung (eingespielt beim Wiederherstellen); ältere Sicherungen lassen sich weiter einspielen.

## 0.9.8 – 19.11.2026

### Neu

- **Verträge nach Pächter sortieren:** Auswahllisten von Verträgen – Vertragsliste im Navigator, Vertragsauswahl in den Dialogen und beim Klick in die Karte – sind nach dem Pächter sortiert (Nachname bzw. Firma oder Hofname, dann Vorname; ä wie a) und zeigen „Pächter – Vertragsnummer“. Einstellbar unter *Stammdaten → Verträge* (nach Pächter oder nach Vertragsnummer); die Seite heißt jetzt „Verträge“ und enthält auch die Vorgaben für das Kopieren
- **Vertrag kopieren:** Beim Erstellen eines einzelnen neuen Vertrags lassen sich **Dokumente übertragen** – je Dokumentart mit allen Versionen; sie wechseln zum neuen Vertrag und existieren danach nur dort
- **Vertrag löschen** (Rechtsklick im Tab *Verträge*, Menü *Pachtverwaltung*): löscht markierte Verträge – nur, wenn ihnen keine Pachtflächen (auch keine beendeten Lose) und keine Dokumente (auch keine älteren Versionen) mehr zugeordnet sind und sie nicht Vorgänger eines Nachtrags sind. Der Dialog prüft jeden Vertrag, nennt, was mit ihm entfällt (Aufgaben, Historie, Entwurf des Vertragstexts), und verlangt einen Grund. Jede Löschung steht im **Löschprotokoll**. Neue Tabelle `pacht.vertrag_loeschung` (Init-Skript `20_vertrag_loeschen.sql`), in der GeoPackage-Sicherung enthalten
- **Vertrag kopieren / vervielfältigen** (Tab *Verträge* und Menü *Pachtverwaltung*): aus einem Vertrag **einen neuen Vertrag** für denselben oder einen anderen Pächter – die Pachtflächen wahlweise **umhängen** (Folgevertrag: Lose wechseln zum Stichtag, der bisherige Vertrag endet am Vortag), **kopieren** oder nicht übernehmen – oder **beliebig viele Verträge** mit je eigenem Pächter (ohne Flächen). Welche Angaben übernommen werden, steht in den Stammdaten (*Verträge*) und lässt sich je Vorgang ändern. Vertragsnummern werden als Ursprung + Zähler vorgeschlagen. Neue Verträge tragen das Kennzeichen **Ⓚ „Klon – noch zu prüfen“** mit eigenem Filter in der Vertragsliste; „Klon geprüft“ bzw. der Haken im Vertragsdialog entfernt es. Neue Tabelle `pacht.vertrag_kopie` (Init-Skript `19_vertrag_kopie.sql`), in der GeoPackage-Sicherung enthalten
- **Statistik (Teil 1: Grundlagen)**: Fenster *Pachtverwaltung → Statistik …* mit einem **Überblick** (zwölf Kennzahlen als Kacheln, vier Diagramme) und 24 **Auswertungen** in den Gruppen Flächen, Pacht, Verträge, Pächter, Vollständigkeit und Aufgaben – darunter Fläche und Jahrespacht nach Nutzungsart, Pachtpreisspiegel, Pachtende je Jahr, größte Pächter. Jede Auswertung mit Diagramm (Balken, Balken quer, Kreis, Linie; Art und Wert wählbar), sortierbarer Tabelle und Summen; **Export als Excel und CSV**. Alle Abfragen laufen nur lesend – #202
- **Statistik (Teil 2: Bericht und Verlauf)**: **Bericht (PDF) …** mit Logo und Name der Gemeinde, den Kennzahlen und frei wählbaren Auswertungen samt Diagramm, Tabelle und Summen; **Bild …** speichert ein Diagramm als PNG oder SVG. Neue Gruppe **Verlauf**: *Verträge über die Jahre* (laufende Verträge, Zugänge, Abgänge – abgeleitet aus Pachtbeginn und Pachtende) und *Stichtagswerte*. Die Kennzahlen werden dafür **einmal im Monat von selbst gespeichert** („Stichtag speichern“ zusätzlich von Hand); die Kacheln im Überblick zeigen die Änderung seit dem letzten Stichtag. Neue Tabelle `pacht.statistik_stichtag` (Init-Skript `18_statistik.sql`), in der GeoPackage-Sicherung enthalten (Schema 1.10.0) – #202
- **Statistik (Teil 3: Karte)**: thematische Layer **Pachtflächen nach Nutzungsart**, **nach Pachtpreis** (€/ha), **nach Restlaufzeit** und **Flurstücke der Kommune: verpachtet oder nicht** (erkannt am Eigentümer aus ALKIS, einmalig einzustellen). Je Thema Legende mit Anzahl und Fläche, **In Karte anzeigen** (eigene Layergruppe, immer aktueller Stand) und **Export als GeoPackage** mit Darstellung – #202
- **Statistik (Teil 4: eigene Auswertungen)**: **Neu …** unter der Liste legt eigene Auswertungen an – aus dem **Baukasten** (Kriterien wie bei den Aufgaben, „Gruppieren nach“, Wert im Diagramm; ohne Gruppe eine Liste der Treffer) oder für die Administration als **SQL-Abfrage** (eine SELECT-Abfrage, läuft nur lesend). Mit Vorschau; eigene Auswertungen stehen allen Arbeitsplätzen zur Verfügung, lassen sich exportieren und in den Bericht aufnehmen. Neue Tabelle `pacht.statistik_auswertung` (in `18_statistik.sql`), in der GeoPackage-Sicherung enthalten – #202

### Geändert

- **Lageplan:** rot umrandet werden jetzt die **Pachtflächen** des Vertrags (beschriftet mit der Los-Bezeichnung) statt der Flurstücke; der Textblock nennt je Pachtfläche Los-Bezeichnung und Fläche in m². Die bisherige Darstellung nach Flurstücken lässt sich unter *Stammdaten → Lageplan* wählen

### Behoben

- **Vertrag löschen** aus dem Kontextmenü bzw. Menü meldete „Bitte wählen Sie zuerst einen Pachtvertrag aus“, obwohl einer gewählt war

### Hinweise zum Update

- **Datenbank-Update erforderlich:** neue Init-Skripte `18_statistik.sql` (Stichtagswerte und eigene Auswertungen der Statistik), `19_vertrag_kopie.sql` (Kennzeichen kopierter Verträge) und `20_vertrag_loeschen.sql` (Löschprotokoll). Bestehende Datenbanken mit `make db-update` aktualisieren; mit Eigentümerrechten spielt das Plugin die Änderungen beim Verbinden selbst ein.
- **Lageplan:** Neu erzeugte Lagepläne umranden die Pachtflächen statt der Flurstücke; vorhandene Lagepläne bleiben unverändert. Die bisherige Darstellung lässt sich unter *Stammdaten → Lageplan* wählen.
- **Vertragsauswahl:** Verträge sind jetzt nach Pächter sortiert; die Sortierung nach Vertragsnummer lässt sich unter *Stammdaten → Verträge* wieder einstellen.
- **Statistik:** Die Verläufe von Fläche und Pacht beginnen mit dem ersten gespeicherten Monat nach dem Update. Für das Kartenthema „Flurstücke der Kommune“ einmalig den Eigentümer laut ALKIS wählen. SQL-Auswertungen kann nur das Eigentümerkonto der Datenbank anlegen.
- **GeoPackage:** Sicherungen haben das Schema 1.10.0 und enthalten zusätzlich Stichtagswerte, eigene Auswertungen, das Kennzeichen kopierter Verträge und das Löschprotokoll; ältere Sicherungen lassen sich weiter einspielen.

## 0.9.7 – 18.11.2026

### Neu

- **Lageplan**: Im Schriftfeld steht hinter jeder Flurstücksnummer „Fläche: … m²“ – der Anteil des Flurstücks an der Pachtfläche des Vertrags (alle aktiven Lose; volle Quadratmeter ohne Nachkommastellen und ohne Tausenderpunkt)
- **Mehrere Flurstücke gemeinsam aufteilen**: Sind mehrere aneinandergrenzende Flurstücke ausgewählt (bzw. liegt das markierte Pachtlos auf mehreren), teilt „Flurstück aufteilen …“ sie als ein Gebiet auf – Linien und geschlossene Linien laufen über die Flurstücksgrenzen hinweg, ein Teil und sein Pachtlos können mehrere Flurstücke umfassen. Vorhandene Grenzen der Lose bleiben Kanten; „Flurstücksgrenzen teilen mit“ teilt zusätzlich an den Flurstücksgrenzen. Die Gliederung wird danach je Flurstück geführt; höchstens 30 Flurstücke je Vorgang
- **Gliederung prüfen und reparieren** (Menü *Pachtverwaltung*): findet Gliederungen geteilter Flurstücke, die nicht stimmen – übrig gebliebene Teilflächen ohne Pachtlos, untergegangene Flurstücke, Lücken und Überlappungen, Abweichungen vom Pachtlos, fehlende Gliederungen – und repariert die markierten (auflösen, neu abgleichen, neu aufbauen); Bericht zum Kopieren. Im Dialog *Gliederung des Flurstücks* neu: **Auflösen …** (ohne verpachtete Teilfläche) und **Neu aufbauen …**, dazu der Befund unter der Liste

### Geändert

- **„Flurstück aufteilen …“ mit mehreren ausgewählten Flurstücken** nimmt jetzt alle gemeinsam (bisher nur das erste). Liegt das markierte Pachtlos auf mehreren Flurstücken, steht „alle … Flurstücke gemeinsam“ an erster Stelle der Auswahl

### Behoben

- Übrig gebliebene unverpachtete Teilflächen ließen sich nicht entfernen: Zuordnen und Löschen des neuen Loses ließ sie stehen. Jetzt „Auflösen …“ im Dialog *Gliederung des Flurstücks* bzw. die Reparatur
- Flurstück aufteilen: Änderte sich die Fläche eines Loses auf einem bereits gegliederten Flurstück, konnte das Speichern mit einer Datenbank-Fehlermeldung abbrechen

### Hinweise zum Update

- **Kein Datenbank-Update nötig** – gegenüber 0.9.6 haben sich weder Init-Skripte noch Datenbankfunktionen geändert.
- Übrig gebliebene Teilflächen aus früheren Versionen findet *Pachtverwaltung → Gliederung prüfen und reparieren …*; „Bericht kopieren“ hilft bei Rückfragen.
- Lagepläne zeigen die Fläche je Flurstück erst, wenn sie neu erzeugt werden; vorhandene Lagepläne bleiben unverändert.

## 0.9.6 – 14.11.2026

### Neu

- **Aufgaben** – die Erinnerungen werden zu Aufgaben und lassen sich frei, am Vertrag oder für viele Objekte anlegen – #177:
  - **Angaben:** Titel, Beschreibung, Kategorie, Priorität, Status (offen, in Arbeit, zurückgestellt, erledigt, verworfen), Zuständig aus der Bearbeiterliste, Fälligkeit (fest, relativ zu Pachtende bzw. Kündigungsfrist oder ohne Termin), Vorlauf, Wiederholung, **Notizen** mit Datum und Bearbeiter.
  - **Freie Aufgaben** über „Neu …“ im Tab *Aufgaben* oder *Pachtverwaltung → Neue Aufgabe …*; Aufgaben am Vertrag im Detail-Tab *Aufgaben* (bisher *Erinnerungen*).
  - **Aufgabenliste** im Tab *Aufgaben*: fällige, alle laufenden oder abgeschlossene, gefiltert nach Zuständig (auch „Meine“ über den Anmeldenamen), Kategorie und Priorität; Erledigen, Wiedervorlage, Verwerfen, Wieder öffnen.
  - **Aufgaben aus einer Auswahl:** markierte Verträge, Pächter oder Pachtlose (Navigator, Tab *Pachtflächen*, Karte) und das Ergebnis der räumlichen Abfrage werden zur **Checkliste**, die sich je Objekt abhaken lässt (mit Notiz, „Vertrag öffnen“).
  - **Aufgabe aus Kriterien:** Baukasten für Bedingungen, z. B. Verträge mit Pachtende in den nächsten 2 Monaten, Hauptnutzung Grünland, Fläche über 3 ha. Die Kriterien bleiben an der Aufgabe gespeichert; bei einer wiederkehrenden Aufgabe wird die Liste zur neuen Fälligkeit neu ermittelt.
  - **Stammdaten:** Seite *Aufgaben* (Vorschläge für Titel, Kategorien, Vorlauf); auf der Seite *Ersteller* der **Anmeldename** der Bearbeiter.
- **Vertragsgenerator** – Vertragstexte aus Vorlagen und Textbausteinen – #152:
  - **Stammdaten:** Seiten *Vertragsvorlagen* (Verpächter-Angaben; Abschnitte mit Standard-Baustein; Seitenlayout mit Rändern, Schrift, Kopf- und Fußzeile, Briefbogen, Unterschriftenblock, Anlagenverzeichnis; Grundgerüste je Vertragsart) und *Textbausteine* (versioniert mit Datum und Bearbeiter).
  - **„Vertragstext …“ am Vertrag:** Vorlage und Bausteine wählen, Gliederung mit §-Nummern, Editor mit Schrift- und Absatzformaten, Listen, Tabellen, Bildern, Logo, Lageplan, Suchen/Ersetzen; Vorschau als PDF mit Hinweis auf fehlende Angaben, Export als ODT.
  - **Platzhalter** wie «Pächter.Name» oder «Flurstücke.Tabelle» zeigen die aktuellen Vertragsdaten: Fenster „Platzhalter“ mit Bedeutung, Wert und Suche, Einfügen per Doppelklick oder Ziehen, Vorschlagsliste beim Schreiben („«“, „<<“, Strg+Leertaste), unbekannte Platzhalter rot markiert.
  - **Endfassung** als PDF mit eingefrorenen Werten, abgelegt als Dokumentart *Vertragstext* (📝 in der Vertragsliste, Filter „ohne Vertragstext“).
- **Räumliche Abfrage**: Pachtflächen ganz oder teilweise in, vollständig in oder bis … m an Objekten eines beliebigen Layers (z. B. Wasserschutzgebiete); Liste mit Fläche im Gebiet und Anteil, Auswahl in der Karte, **Vertragsliste filtern**, **Export als Excel oder CSV**, **Als Aufgabe** – #168
- **Nutzungsarten pflegen**: Stammdaten-Seite *Nutzungsarten* mit Standard aus ALKIS (Landwirtschaft und übrige Vegetationsflächen) und eigenen Einträgen; „Fläche hinzufügen“ und „Flurstück aufteilen“ schlagen die Nutzungsart aus ALKIS vor – #165
- **Über die Pachtverwaltung**: *Pachtverwaltung → Über die Pachtverwaltung …* mit Version, Mitwirkenden (Knut Wehr – Software Engineer, Jens Rieso – Product Owner) und Systemangaben zum Kopieren

### Geändert

- **Flurstück aufteilen – Zoomen und Verschieben beim Linienzeichnen**: Mausrad, mittlere Maustaste, Leertaste und Pfeiltasten bewegen die Karte, ohne das Zeichnen zu unterbrechen; ein anderes Kartenwerkzeug pausiert nur (Linien bleiben, „Weiterzeichnen“/„Übernehmen“/„Abbrechen“ in der Meldungsleiste) statt abzubrechen. Auch beim Zeichnen in „Pachtfläche bearbeiten“ gehen Leertaste und Pfeiltasten an die Karte – #135

### Behoben

- Karte: Ein Kartenfilter (z. B. Eigentümer „Gemeinde“ und Nutzungsart „Ackerland“) blendete nur Flurstücke aus; Pachtflächen anderer Nutzungsarten blieben sichtbar. Jetzt **folgen die Pachtflächen dem Kartenfilter** – für die Nutzungsart zählt das einzelne Pachtlos (ALKIS-Begriffe wie „Grasland“ finden „Grünland“), neu ist das Merkmal „Nutzungsart der Pachtfläche“ – **und der Vertragsliste**: Ist sie durch Suche oder Filter eingeschränkt, zeigt die Karte nur deren Pachtflächen. Lagepläne zeigen weiterhin alle Pachtflächen
- Hinweis nach einem Update: Die Knöpfe „Was ist neu …“ und „Handbuch …“ im Hinweisbalken über der Karte brachten QGIS zum Absturz. Der Hinweis hält seine Knöpfe jetzt fest, schließt sich erst nach dem Klick und verschwindet beim Entladen des Plugins – #121
- Lageplan: Das Schriftfeld – besonders mit Logozeile – verdeckte teilweise die Flurstücke. Maßstab und Format berücksichtigen jetzt das Schriftfeld, die Flurstücke liegen immer darüber oder links daneben – #132
- Stammdaten → Vertragsarten: „Neu …“ und „Umbenennen …“ öffneten kein Eingabefenster; „Löschen“ (Vertragsarten, Vertragsvorlagen), „Als Entwurf übernehmen …“ und „Entfernen“ im Vertragstext fragten nicht nach; im Editor öffnete „Bild …“ keine Dateiauswahl und „Bildgröße …“ setzte die Breite auf 0. Ein Test verhindert dieses Muster künftig – #143, #152

### Hinweise zum Update

- **Datenbank-Update erforderlich:** neue Init-Skripte `15_vertragstext.sql` (Vertragsgenerator), `16_nutzungsarten.sql` (Nutzungsarten aus ALKIS) und `17_aufgaben.sql` (Aufgaben). Bestehende Datenbanken mit `make db-update` aktualisieren; mit Eigentümerrechten spielt das Plugin die Änderungen beim Verbinden selbst ein.
- **Erinnerungen werden Aufgaben:** Vorhandene Erinnerungen, ihre Vorschläge und der Vorlauf werden beim Update übernommen; die alte Tabelle bleibt unverändert stehen. **Alle Arbeitsplätze** auf 0.9.6 bringen – ältere Versionen legen sonst weiter Erinnerungen an, die in den Aufgaben nicht erscheinen.
- Für „Meine Aufgaben“ den **Anmeldenamen** der Bearbeiter unter *Stammdaten → Ersteller* eintragen.
- **Nutzungsarten:** Die bisherigen Kürzel (ACKER, GRUENLAND, GARTEN, OBSTBAU) sind den ALKIS-Einträgen zugeordnet; kein Pachtlos ändert sich.
- **Vertragsgenerator:** Vor dem ersten Vertragstext unter *Stammdaten → Vertragsvorlagen* die Angaben zum Verpächter ergänzen; die Grundgerüste enthalten nur Hinweistexte, die rechtlich verbindlichen Formulierungen hinterlegt die Verwaltung.
- **Karte:** Kartenfilter und eingeschränkte Vertragsliste blenden jetzt auch Pachtflächen aus („Karte: nur diese Verträge“ unter der Liste).
- **GeoPackage:** Sicherungen haben das Schema 1.9.0 und enthalten die Aufgaben; ältere Sicherungen mit Erinnerungen werden als Aufgaben eingespielt.

## 0.9.5 – 13.11.2026

### Neu

- **Flurstück aufteilen**: Ein Flurstück wird in einem Durchgang in Teile zerlegt und jedes Teil genau einem Los zugeordnet – einem vorhandenen (das Los *wird* dieses Teil, es bleibt kein Rest), einem neuen in einem beliebigen Vertrag oder keinem (unverpachtet). Damit lassen sich Flurstücke mit mehreren Verträgen (nach dem Import oft je ein Los „ganzes Flurstück“) ohne Doppelverpachtung aufteilen. Der Assistent zeigt alle Lose auf dem Flurstück, nimmt alle Schnittlinien auf einmal entgegen (Vorschau der Teile, Einrasten an Rand, Kanten und anderen Linien) und fasst die Änderungen je Vertrag zusammen. Einstiege: Tab *Flurstücke*, Tab *Pachtflächen*, Tab *Aufgaben* (neuer Abschnitt „Doppelt verpachtete Flurstücke“), Dialog *Gliederung des Flurstücks*, Assistent „Fläche hinzufügen“ – #135
- **Stammdaten-Seite „Pachtflächen“**: Lose, die beim Aufteilen leer ausgehen, werden **beendet** oder **gelöscht**; Nutzungsarten lassen sich als **überlagernd** kennzeichnen (z. B. Jagd) – ihre Lose nehmen an Gliederung, Aufteilung und Doppelverpachtungs-Warnung nicht teil – #135
- **Pachtlose verschmelzen**: Im Tab *Pachtflächen* mehrere angrenzende Lose eines Vertrags markieren → „Verschmelzen“. Das führende Los behält Nutzungsart, Preis und Auflagen und bekommt die Gesamtfläche, die übrigen werden gelöscht; Teilflächen-Grenzen entfallen, Revisions-Log mit Grund – #146
- **Vertragsarten verwalten**: Stammdaten-Seite „Vertragsarten“ – anlegen, umbenennen, Reihenfolge, deaktivieren (für neue Verträge nicht mehr wählbar), löschen nur ohne Verträge. Vertrags- und Vertragsscan-Dialog sowie die Übersicht zeigen die Bezeichnung statt des Kürzels – #143
- **Hilfe im Plugin**: Menü *Pachtverwaltung → Handbuch …* zeigt die Bedienungsanleitung mit Screenshots in einem eigenen Fenster (Inhaltsverzeichnis, Zurück/Vor, ohne Internet); *Was ist neu in …* zeigt die Neuerungen der installierten Version. Knopf „Hilfe“ und **F1** in allen Dialogen sowie **„?“** in den Tab-Leisten öffnen den passenden Abschnitt. Leere Listen sagen, was als Nächstes zu tun ist. Nach einem Update erscheint einmal ein Hinweis mit „Was ist neu …“ und „Handbuch …“ – #121
- **Logo im Lageplan**: In den Stammdaten (Seite „Lageplan“) lässt sich ein Logo hinterlegen (PNG, JPG oder SVG). Es erscheint in einer eigenen Zeile über dem Schriftfeld, im Hoch- oder Querformat automatisch eingepasst, ohne Verzerrung – #132

### Geändert

- **„Fläche hinzufügen“**: Bei *Teilfläche eines Flurstücks* führt der Assistent direkt zu „Flurstück aufteilen“; der frühere Einzelschnitt in einer Ausgangsfläche ist entfallen. Das Zeichenwerkzeug bleibt für „Pachtfläche bearbeiten“ – #135
- Kurzhinweise in den Dialogen Excel-Import, Katasterfortführungen und GeoPackage vereinheitlicht: kurz, ohne Fachbegriffe der Datenbank, mit Verweis auf die Hilfe (F1) – #121
- Das PDF-Handbuch entfällt (ersetzt durch die Hilfe im Plugin); `make handbuch` erzeugt nur noch die Screenshots, `make handbuch-pdf` gibt es nicht mehr – #121

### Behoben

- Hilfe aus einem Dialog geöffnet ließ sich nicht bedienen und nicht schließen, solange der Dialog offen war – #121

### Hinweise zum Update

- **Datenbank-Update erforderlich:** neues Init-Skript `14_vertragsarten.sql` (Katalog der Vertragsarten statt fester CHECK-Regel), geändertes `13_flurstuecksgliederung.sql` (überlagernde Nutzungsarten, Doppelverpachtungs-Warnung). Bestehende Datenbanken mit `make db-update` aktualisieren; mit Eigentümerrechten spielt das Plugin die Änderungen beim Verbinden auch selbst ein.
- **Doppelverpachtungen nach dem Import** stehen jetzt im Tab *Aufgaben* („Doppelt verpachtete Flurstücke“) und lassen sich dort mit „Aufteilen“ auflösen. Vorher in den Stammdaten (Seite *Pachtflächen*) festlegen, ob leer ausgehende Lose beendet (Standard) oder gelöscht werden.
- Eigene Vertragsarten werden in GeoPackage-Sicherungen mit ihrem Kürzel übertragen; fehlt eine Art in der Zieldatenbank, wird sie dort angelegt (Bezeichnung aus dem Kürzel, in den Stammdaten anpassbar).
- Ältere QGIS-Projekte: Die neuen Funktionen brauchen keine neuen Layer.

## 0.9.0 – 11.11.2026

### Neu

- **Erinnerungen an Pachtverträgen**: neuer Detail-Tab *Erinnerungen* (fest oder relativ zu Pachtende/Kündigungsfrist, Vorlauf, Wiederholung, Zuständig); fällige Erinnerungen im Tab *Aufgaben* mit *Erledigt* und *Wiedervorlage*, 🔔 und Filter in der Vertragsliste, Hinweis beim Verbinden, Stammdaten-Seite – #84
- **Pachtzinsberechnung in den Stammdaten einstellbar**: Standard ist jetzt *keine Berechnung* – es gilt die am Vertrag erfasste Jahrespacht; Hektarpreis, berechneter Pachtzins und €-Beschriftung der Pachtflächen erscheinen nur bei eingeschalteter Berechnung aus den Pachtlosen – #91
- **Flurstücksgliederung – Datenmodell (Teil 1)**: geteilte Flurstücke bestehen aus dauerhaften Teilflächen („TF 1“, „TF 2“ …), verpachtet oder unverpachtet; die Datenbank hält sie nach jeder Änderung an Pachtflächen lückenlos und überlappungsfrei (auch beim Bearbeiten in QGIS), Beenden oder Löschen eines Loses hinterlässt eine unverpachtete Teilfläche; vorhandene Teil-Pachtflächen werden beim Update übernommen; GeoPackage-Sicherung enthält die Gliederung – #90
- **Flurstücksgliederung – Assistent (Teil 2)**: Im Teilflächen-Assistenten zuerst die Ausgangsfläche wählen (ganzes ungeteiltes Flurstück oder eine Teilfläche, auch per Klick in die Karte); Abschneiden, Ausschneiden und Frei zeichnen wirken nur darin. Danach wird jedes Teil zugeordnet: neues Pachtlos in diesem oder einem anderen Vertrag, beim bisherigen Los bleiben oder unverpachtet mit Bezeichnung (z. B. „Weg“). Schneiden in einer verpachteten Teilfläche verkleinert das Los nach Rückfrage, mit Revisions-Log und Angebot, die Jahrespacht anzupassen. Neuer Kartenlayer „Teilflächen (Gliederung)“; die Auswahl „Restfläche“ entfällt – #90
- **Flurstücksgliederung – Übersicht (Teil 3)**: Dialog „Gliederung des Flurstücks …“ (Tab *Flurstücke*, Menü) mit allen Teilflächen, Anteil und Zuordnung sowie Prüfung auf Lücken/Überlappungen; Teilflächen umbenennen (mit Bemerkung), unverpachtete einem Vertrag zuordnen, benachbarte zusammenlegen (ein verpachtetes Los wird dabei nach Rückfrage größer, mit Revisions-Log); der Lageplan zeigt die Gliederung der Vertragsflurstücke – #90
- **Auswahl aufheben**: neues Symbol in der Werkzeugleiste und im Menü (`Strg+Umschalt+X`) hebt die Kartenauswahl in allen Layern und die Markierungen im Navigator auf; der gewählte Vertrag bleibt. **Suchfelder** im Navigator werden beim Verlassen eines Tabs geleert (nicht bei Sprüngen der Anwendung) – #102
- **Pachtfläche bearbeiten – Angaben und Zuordnung**: Los-Bezeichnung, Nutzungsart und Auflagen ändern (bei Pachtzinsberechnung wird der Standardpreis angeboten); Los einem anderen Vertrag zuordnen – als Korrektur oder als Weiterverpachten zum Datum (neues Los, Teilfläche der Gliederung geht mit); „Als unverpachtet markieren“ öffnet Beenden; jeweils mit Grund und Revisions-Log, Jahrespacht beider Verträge anpassbar – #110
- **Tab *Pächter*: Flurstücke je Vertrag** – die Verträge des Pächters stehen in einer aufklappbaren Baumtabelle; unter jedem Vertrag seine Flurstücke (Nummer, Tooltip mit Gemarkung und Flur). Sortieren per Spaltenkopf hält sie beim Vertrag, Doppelklick öffnet den Vertrag
- **Detail-Tab *Dokumente* sortierbar**: Klick auf den Spaltenkopf sortiert wie in den Navigator-Tabellen; Größe nach Bytes (KB/MB gemischt), „Erstellt am“ mit Uhrzeit, Version als Zahl

### Behoben

- Karte: In QGIS-Projekten, die vor #75 gespeichert wurden, fehlte am Layer *Pachtflächen / Schläge* der Filter für beendete Lose – beendete Pachtflächen blieben sichtbar. Die Anwendung setzt den Filter jetzt beim Verbinden bzw. Aktualisieren selbst (#75)
- Tab *Flurstücke*: Die Verträge zu den Flurstücken stehen je Vertrag und Pächter nur noch einmal in der Liste; mehrere Pachtlose bzw. Flurstücke desselben Vertrags (z. B. nach dem Teilen) werden in einer Zeile zusammengefasst
- GeoPackage-Wiederherstellung: Das Erstellungsdatum der Teilflächen (Flurstücksgliederung) bleibt erhalten
- Flurstücksgliederung: Wurden mehrere Pachtlose eines gegliederten Flurstücks in einem Schritt ersetzt (GeoPackage „Zusammenführen“, Excel-Import „Bestand ersetzen“), brach der Vorgang mit einem Datenbankfehler ab. Außerdem erhielten neu angelegte Lose mit unveränderter Fläche neue Teilflächen-Nummern; jetzt behalten die Teilflächen Nummer, Bezeichnung und Bemerkung – #90
- Teilflächen-Assistent: War in der Karte eine Pachtfläche bzw. Teilfläche statt des Flurstücks ausgewählt, wurde kein Flurstück übernommen und das Abschneiden war nicht möglich; jetzt werden Flurstück und Ausgangsfläche daraus übernommen – #90
- Abschneiden: Aus dem freien Rest eines bereits geteilten Flurstücks ließ sich kein weiteres Stück abschneiden; Abschneiden, Ausschneiden und Frei zeichnen arbeiten jetzt auf der freien Fläche (ohne aktive Pachtflächen) und erzeugen keine Überlappungen – #87

### Hinweise zum Update

- **Datenbank-Update erforderlich:** neue Init-Skripte `12_erinnerungen.sql` und `13_flurstuecksgliederung.sql`, geändertes `11_pachtflaeche_beenden.sql` (neue Ereignisarten im Revisions-Log, #110) und geänderte Funktion der Flurstücksgliederung. Bestehende Datenbanken mit `make db-update` aktualisieren; dabei werden vorhandene Teil-Pachtflächen in die Flurstücksgliederung übernommen. Mit Eigentümerrechten spielt das Plugin die Änderungen beim Verbinden auch selbst ein.
- GeoPackage-Sicherungen haben jetzt Schema 1.8.0 (Erinnerungen, Flurstücksgliederung); ältere lassen sich weiterhin einspielen – die Gliederung wird dann aus den Pachtlosen aufgebaut.
- Ältere QGIS-Projekte: einmal **„GIS-Layer laden“** klicken und das Projekt speichern – so kommt auch der neue Layer *Teilflächen (Gliederung)* ins Projekt.
- Pachtzins: Ohne Eintrag gilt *keine Pachtzinsberechnung* – Verträge ohne erfasste Jahrespacht zeigen dann keinen Betrag mehr. Wer weiter aus den Pachtlosen rechnen möchte, stellt in den Stammdaten (Seite *Pachtzins*) „Pachtzins aus den Pachtlosen berechnen“ ein.

## 0.8.0 – 01.11.2026

Die Versionsnummer 0.7 wurde übersprungen.

### Neu

- **Vertragsliste – Doppelklick je Spalte**: Vertrag-Nr. wählt die erste aktive Pachtfläche in der Karte aus und zeigt sie, Pächter wechselt in den Tab *Pächter* mit diesem Pächter – #78
- **Pachtflächen beenden, wieder aktivieren oder endgültig löschen**: ein oder mehrere Lose; Grund, Beendet-Datum, Anpassung der Pauschalpacht, Hinweis bei der letzten Fläche; „Beendete anzeigen“ im Tab *Pachtflächen*; jeder Vorgang – auch Löschen mit den QGIS-Werkzeugen – im Revisions-Log, das das Löschen jetzt überlebt – #75
- **Bearbeitung von Pachtflächen sichtbar**: Hinweis im Dialog und Meldung nach dem Speichern (auch beim Speichern mit den QGIS-Werkzeugen, danach automatische Aktualisierung); Tab *Pachtflächen* mit Spalte „Zuletzt bearbeitet“ und Abschnitt „Bearbeitungen“ je Pachtlos – #72
- **Sonstige Dokumente**: beliebig viele weitere Unterlagen je Vertrag mit frei wählbarer Bezeichnung (Vorschläge aus den Stammdaten), Dokumentdatum und Bemerkung, nicht versioniert; zugelassene Dateitypen und Höchstgröße in den Stammdaten; Vertragsliste (📎), Zusammenführen und GeoPackage-Sicherung berücksichtigen sie – #69
- **Flurstückssuche im Tab Flurstücke**: Nummer (auch mit Gemarkung/Flur), mehrere Nummern, Kennzeichen oder Eigentümer in einem Feld; Auswahl in der Karte, Zoom, Verträge und Pächter; Trefferliste bei Mehrdeutigkeit; Verlauf der letzten 10 Suchen – #66
- **Teilfläche zeichnen mit sichtbarem Orthofoto**: Füllungen und Auswahlmarkierung werden beim Zeichnen ausgeblendet, das Flurstück ist kräftig umrandet; Abbruch mit Esc oder Werkzeugwechsel – #59 (Teil C)
- **Teilflächen abschneiden und ausschneiden**: Schnittlinie durch das Flurstück mit Wahl der Teilfläche oder geschlossene Fläche im Flurstück; Einrasten an Flurstücksgrenzen und Pachtflächen, letzten Punkt zurücknehmen, Punkte nachjustieren, laufende Flächenanzeige; Restfläche optional als weiteres Pachtlos – #59 (Teil A)
- **Pachtfläche bearbeiten**: Umriss nachjustieren oder neu abschneiden/ausschneiden, mit Grund der Änderung – #59 (Teil B)
- **Protokoll der Flächenbearbeitung**: Jede Geometrieänderung einer Pachtfläche – auch direkt mit den QGIS-Werkzeugen – steht im Revisions-Log (Tab *Historie*: „Fläche bearbeitet“) mit Bearbeiter, Fläche vorher/nachher, Grund und alter Geometrie – #59
- **Teilflächen-Assistent**: Art der Pachtfläche oben wählen; bei Teilflächen wird das Flurstück angeklickt statt angehakt – #59

### Behoben

- Löschen einer Pachtfläche (mit den QGIS-Werkzeugen) löschte auch ihre Einträge im Revisions-Log – #75
- GeoPackage-Wiederherstellung setzte den Zeitpunkt aller Revisions-Log-Einträge auf den Zeitpunkt der Wiederherstellung; Historie bei gleichem Zeitpunkt jetzt stabil sortiert – #75
- Ablage im Verzeichnis: Gleichnamige Dateien eines Vertrags (z. B. zwei Vertragsscan-Versionen derselben Quelldatei am selben Tag) überschrieben sich; sie erhalten jetzt den Zusatz `_2`, `_3` … – #69
- Teilflächen-Assistent: In der Karte ausgewählte Flurstücke wurden nicht erkannt, wenn sie in einem anderen ALKIS-Layer lagen oder außerhalb des Gemeinde-Filters; die Kartenauswahl wird jetzt beim Zeichnen und Speichern übernommen – #59
- Nach einem abgebrochenen Zeichnen blieb der Teilflächen-Assistent verborgen – #59
- Handbuch: Snapping beim Zeichnen beschrieben, das nicht umgesetzt war – #59

### Hinweise zum Update

- Neues Init-Skript `11_pachtflaeche_beenden.sql`; bestehende Datenbanken mit `make db-update` aktualisieren.
- GeoPackage-Sicherungen haben jetzt Schema 1.6.0 (sonstige Dokumente, beendete Pachtflächen); ältere Sicherungen lassen sich weiterhin einspielen.
- Sonstige Dokumente ergänzen `07_dokumente_stammdaten.sql`; bestehende Datenbanken erhalten sie mit `make db-update`.
- Neues Init-Skript `10_flaechen_protokoll.sql`. Bestehende Datenbanken einmal mit `make db-update` als Eigentümer aktualisieren; bis dahin meldet das Plugin auf Arbeitsplätzen mit reinen Datenrechten „Datenbank-Update erforderlich“.

## 0.6.0 – 31.10.2026

Erstes Release auf `main`; enthält die Grundfunktionen und alle seither entwickelten Erweiterungen.

### Neu

- **Kennzahlen je Pächter**: Statusfilter und Flächen je Nutzungsart mit Anteil an der Gesamtfläche – #14, PR #15
- **Dokumentenverwaltung, Lageplan (SVG) und Stammdaten** (Ersteller, Dokumentablage) – #17, PR #18
- **Dokumente in der GeoPackage-Sicherung** – #19, PR #20
- **Vertragsscan**: PDF einlesen, Vertragsdaten lokal erkennen (Textebene/Tesseract), Prüfdialog, neuer Vertrag oder Zuordnung, Versionen – #22, PR #23
- **Eigenes Icon-Set „Feldlinie“** – PR #25
- **Verträge zusammenführen** (gleicher Pächter, Quellverträge werden gelöscht) – #27, PR #28
- **Lageplan**: Schriftfeld ohne Kennzeichen, ALKIS-Flurstücke immer und ungefiltert, Zusatzlayer per Stammdaten, Vertragsflurstücke rot umrandet – #30, PR #31
- **Vertragsliste zeigt Dokumente** (Spalte, Filter), Arbeitsliste „Aktive Verträge ohne Vertragsscan“ – #33, PR #34
- **Tab Flurstücke**: Verträge zur Auswahl bzw. zum Kartenfilter – PR #36
- **Sortierbare Tabellen** im Navigator – PR #38
- **Rollenmodell**: Arbeitsplätze mit reinen Datenrechten (Rolle `pacht_arbeitsplatz`), Schemaänderungen nur noch per `make db-update` als Eigentümer, Meldung „Datenbank-Update erforderlich“ – #49
- **Dokumentation** nach Zielgruppen, Handbuch für die neue Oberfläche, PDF aus Markdown, `make handbuch` – #40, PRs #41, #43, #45

### Behoben

- Filtervorlagen wurden beim GeoPackage-Import nur mit Dokumenten übernommen – PR #23
- Vertragsscan: Textebene aus pypdfium2 (Windows-Zeilenenden) wurde unvollständig erkannt – PR #43
- Tests konnten vorhandene Lagepläne der Sachbearbeitung überschreiben – PR #38
- Datenbankport 5432 wurde bei jedem Start auf 55432 umgestellt; die Übergangsregel greift jetzt nur noch einmal – #48

### Geändert

- **NAS-Import behält die Fachdaten standardmäßig**; Löschen nur mit `--fachdaten-loeschen` bzw. `--demo-vertraege` und Bestätigung (`LÖSCHEN` bzw. `--ja`); `--keep-contracts` ist überflüssig – #47

### Hinweise zum Update

- Skripte, die den NAS-Import ohne Option für einen **Neuaufbau** nutzen, müssen jetzt `--fachdaten-loeschen --ja` angeben.
- Neue Init-Skripte `07_dokumente_stammdaten.sql`, `08_vertrag_zusammenfuehrung.sql` und `09_rechte_arbeitsplatz.sql`. Bestehende Datenbanken einmal mit `make db-update` als Eigentümer aktualisieren; danach können die Arbeitsplätze mit einem Benutzer der Rolle `pacht_arbeitsplatz` arbeiten.
- Lageplan: Zusatzlayer (z. B. Luftbild) jetzt unter *Stammdaten → Lageplan* festlegen; die sichtbare Karte wird nicht mehr übernommen.
- Vertragsscan auf Windows-Arbeitsplätzen: Plugin-Paket mit `make vendor-ocr TESSERACT_WIN=…` bauen.

### Grundfunktionen

- PostGIS-Datenmodell mit Teilflächen-Verpachtung, automatischem Flurstücksverschnitt, Pachtzinsberechnung, Fortführungserkennung und Historisierung – #10
- ALKIS-Kartenfilter mit Regel-Baukasten und Vorlagen – #2
- Import aus Excel/ODS/CSV mit Prüflauf und Nacharbeitsliste – #4
- GeoPackage-Sicherung und -Transfer – #6
- Vertrags-Picker per Kartenklick und Kartenauswahl – #7
- Neue Oberfläche: Werkzeugleiste, Navigator, Vertragsdetails, erweiterbares Panel-Framework – #12
