.PHONY: up down reset-db logs psql db-update test kern-test install-plugin uninstall-plugin uninstall simulate-fortfuehrung vendor-ocr package release pruefen handbuch lageplan-referenz

CONTAINER_ENGINE ?= $(shell command -v docker 2>/dev/null || command -v podman 2>/dev/null || echo docker)
DB_CONTAINER = pacht_postgis
DB_USER ?= pacht_admin
DB_NAME ?= kommunal_pacht
QGIS_PLUGIN_DIR ?= $(HOME)/.local/share/QGIS/QGIS3/profiles/default/python/plugins
DATEN_VOLUME = pachtvertragapp_postgis_data
#: Image der temporären Demo-Container (wie docker-compose.yml)
DB_IMAGE = postgis/postgis:16-3.4@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5

# Zugangsdaten des Containers (#448): .env beim ersten Aufruf aus .env.example anlegen (scripts/env_anlegen.py) –
# neues Volume mit Zufallspasswort, bestehendes mit dem bisherigen Vorgabe-Passwort, mit dem es angelegt wurde.
.env:
	@python3 scripts/env_anlegen.py $$($(CONTAINER_ENGINE) volume inspect $(DATEN_VOLUME) >/dev/null 2>&1 && echo --bestand)

# Ziele, die Daten löschen oder verändern (#448), laufen nur mit dem Demobestand „Musterstadt“ im Container
# (Prüfung wie scripts/generate_manual.py). Läuft der Container nicht oder enthält er anderes, bricht das Ziel ab;
# bewusst trotzdem: ECHTDATEN=ja. Löschen braucht außerdem CONFIRM=ja.
define nur_demobestand
	@demo=$$($(CONTAINER_ENGINE) exec $(DB_CONTAINER) psql -U $(DB_USER) -d $(DB_NAME) -tAc "SELECT count(*) > 0 \
		AND count(*) = count(*) FILTER (WHERE bezeichnung ILIKE '%Musterstadt%') FROM public.ax_gemarkung" 2>/dev/null); \
	if [ "$$demo" != "t" ] && [ "$(ECHTDATEN)" != "ja" ]; then \
		echo "Abbruch: $(DB_CONTAINER) läuft nicht oder enthält nicht nur den Demobestand „Musterstadt“."; \
		echo "Wirklich ausführen: make $@ ECHTDATEN=ja$(if $(1), CONFIRM=ja)"; exit 1; fi
endef
define bestaetigt
	@if [ "$(CONFIRM)" != "ja" ]; then echo "Abbruch: $(1)"; echo "Bestätigen mit: make $@ CONFIRM=ja"; exit 1; fi
endef

up: .env
	$(CONTAINER_ENGINE) compose up -d postgis

up-all: .env
	$(CONTAINER_ENGINE) compose --profile tools up -d

down: .env
	$(CONTAINER_ENGINE) compose down

reset-db: .env
	$(call bestaetigt,reset-db löscht das Datenbank-Volume $(DATEN_VOLUME) mit allen Daten.)
	$(call nur_demobestand,1)
	$(CONTAINER_ENGINE) compose down -v
	$(CONTAINER_ENGINE) compose up -d postgis

logs: .env
	$(CONTAINER_ENGINE) compose logs -f postgis

psql:
	$(CONTAINER_ENGINE) exec -it $(DB_CONTAINER) psql -U $(DB_USER) -d $(DB_NAME)

# Schemaänderungen und Rechte der Arbeitsplätze einspielen (als Eigentümer, Issue #49).
# Verbindung aus der Umgebung bzw. .env (POSTGRES_HOST, POSTGRES_PORT, POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD).
db-update:
	@set -a; [ -f .env ] && . ./.env; set +a; PYTHONPATH=$(CURDIR)/kern python3 -m pachtkern.schema $(ARGS)

simulate-fortfuehrung:
	$(call nur_demobestand)
	$(CONTAINER_ENGINE) exec -i $(DB_CONTAINER) psql -U $(DB_USER) -d $(DB_NAME) -f /queries/simulate_alkis_fortfuehrung.sql

install-plugin:
	mkdir -p $(QGIS_PLUGIN_DIR)
	ln -sfn $(CURDIR)/qgis_plugin/kommunal_pacht $(QGIS_PLUGIN_DIR)/kommunal_pacht
	@echo "Plugin 'kommunal_pacht' wurde nach $(QGIS_PLUGIN_DIR)/kommunal_pacht verlinkt."

uninstall-plugin:
	rm -rf $(QGIS_PLUGIN_DIR)/kommunal_pacht
	@echo "Plugin 'kommunal_pacht' wurde aus $(QGIS_PLUGIN_DIR) entfernt."

uninstall: .env
	$(call bestaetigt,uninstall löscht Container und das Datenbank-Volume $(DATEN_VOLUME) mit allen Daten.)
	$(call nur_demobestand,1)
	$(CONTAINER_ENGINE) compose --profile tools down -v --remove-orphans
	rm -rf $(QGIS_PLUGIN_DIR)/kommunal_pacht
	@echo "Container, Datenbank-Volumes und QGIS-Plugin-Verknüpfung wurden vollständig entfernt."

test:
	@set -a; [ -f .env ] && . ./.env; set +a; PYTHONPATH=$(CURDIR)/kern python3 -m unittest discover -s tests -v

# Kern (Submodul kern/, Repository Pachtverwaltung-Core): dessen Tests ohne QGIS
kern-test:
	$(MAKE) -C kern test

# Vertragsscan (Issue #22): pypdfium2 bereitstellen, optional Tesseract für Windows übernehmen
#   make vendor-ocr TESSERACT_WIN="/pfad/zu/Tesseract-OCR"
vendor-ocr:
	python3 scripts/vendor_ocr.py --pypdfium2 $(if $(TESSERACT_WIN),--tesseract-win "$(TESSERACT_WIN)")

# Plugin-ZIP für die interne Verteilung (inkl. vendor/) und dist/<zip>.sha256; nur versionierte Dateien (#451)
package:
	python3 scripts/package_plugin.py

# Release-Paket: nur aus sauberem Arbeitsstand auf dem Tag v<version> (Plugin und Kern), sonst Abbruch (#451)
release:
	python3 scripts/package_plugin.py --release

# Sicherheitsprüfungen wie in der CI (#451): pip-audit der mitgelieferten Pakete, bandit, gitleaks (Git-Historie)
GITLEAKS_IMAGE = ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
PRUEF_IMAGE = python:3.12-slim
pruefen:
	$(CONTAINER_ENGINE) run --rm -v $(CURDIR):/r:ro $(PRUEF_IMAGE) sh -c "pip install -q --root-user-action=ignore \
		pip-audit==2.10.1 bandit==1.9.4 && cd /tmp && python3 /r/scripts/vendor_ocr.py --anforderungen > anf.txt \
		&& pip-audit --require-hashes --disable-pip --no-deps -r anf.txt \
		&& bandit -q -r /r/qgis_plugin/kommunal_pacht /r/scripts -x /r/qgis_plugin/kommunal_pacht/vendor -ll"
	$(CONTAINER_ENGINE) run --rm -v $(CURDIR):/repo:ro -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory \
		-e GIT_CONFIG_VALUE_0=/repo $(GITLEAKS_IMAGE) git /repo --no-banner --redact --exit-code 1

# Bedienungsanleitung: Screenshots (nur aus dem anonymisierten Demobestand Musterstadt).
# Startet dafür einen temporären Demo-Container auf Port 55433 und entfernt ihn danach wieder;
# die Arbeitsdatenbank (Port 55432) bleibt unberührt.
DEMO_CONTAINER = pacht_postgis_demo
# Basisschema und Demobestand (getrennte Verzeichnisse im Kern, Core #15) über das Init-Skript des Kerns
DEMO_INIT = -v $(CURDIR)/kern/pachtkern/schema/init:/pacht/init:ro -v $(CURDIR)/kern/pachtkern/schema/demo:/pacht/demo:ro \
	-v $(CURDIR)/kern/pachtkern/schema/demo/initdb.sh:/docker-entrypoint-initdb.d/pacht.sh:ro
handbuch:
	-$(CONTAINER_ENGINE) rm -f $(DEMO_CONTAINER) >/dev/null 2>&1
	$(CONTAINER_ENGINE) run -d --name $(DEMO_CONTAINER) -e POSTGRES_DB=$(DB_NAME) -e POSTGRES_USER=$(DB_USER) \
		-e POSTGRES_PASSWORD=pacht_geheim -p 127.0.0.1:55433:5432 $(DEMO_INIT) $(DB_IMAGE)
	for i in $$(seq 1 90); do $(CONTAINER_ENGINE) logs $(DEMO_CONTAINER) 2>&1 | grep -q "init process complete" && \
		$(CONTAINER_ENGINE) exec $(DEMO_CONTAINER) pg_isready -q -U $(DB_USER) -d $(DB_NAME) && break; sleep 2; done
	POSTGRES_PORT=55433 POSTGRES_PASSWORD=pacht_geheim python3 scripts/generate_manual.py; status=$$?; \
		$(CONTAINER_ENGINE) rm -f $(DEMO_CONTAINER) >/dev/null; exit $$status

# Referenzbilder für den Bildvergleich Lageplan Plugin ↔ Web (#339) – nur aus dem Demobestand, im selben temporären
# Demo-Container wie `make handbuch`; die Arbeitsdatenbank bleibt unberührt. Ziel: server/tests/referenz im Klon von
# Pachtverwaltung-Web (PACHT_WEB_REPO, Vorgabe ../Pachtverwaltung-Web)
lageplan-referenz:
	-$(CONTAINER_ENGINE) rm -f $(DEMO_CONTAINER) >/dev/null 2>&1
	$(CONTAINER_ENGINE) run -d --name $(DEMO_CONTAINER) -e POSTGRES_DB=$(DB_NAME) -e POSTGRES_USER=$(DB_USER) \
		-e POSTGRES_PASSWORD=pacht_geheim -p 127.0.0.1:55433:5432 $(DEMO_INIT) $(DB_IMAGE)
	for i in $$(seq 1 90); do $(CONTAINER_ENGINE) logs $(DEMO_CONTAINER) 2>&1 | grep -q "init process complete" && \
		$(CONTAINER_ENGINE) exec $(DEMO_CONTAINER) pg_isready -q -U $(DB_USER) -d $(DB_NAME) && break; sleep 2; done
	POSTGRES_PORT=55433 POSTGRES_PASSWORD=pacht_geheim python3 scripts/lageplan_referenz.py; status=$$?; \
		$(CONTAINER_ENGINE) rm -f $(DEMO_CONTAINER) >/dev/null; exit $$status
