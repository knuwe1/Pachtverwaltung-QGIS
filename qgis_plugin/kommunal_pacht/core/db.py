# -*- coding: utf-8 -*-
"""
Datenbankverbindung im QGIS-Plugin: der Verbindungsmanager des Kerns (pachtkern.db), ergänzt um die Einstellungen
aus dem QGIS-Profil (QSettings) und die QgsDataSourceUri zum Laden von PostGIS-Layern.

Zugangsdaten (#446): Benutzer und Passwort liegen verschlüsselt in der Authentifizierungsdatenbank von QGIS
(Methode „Basic“); im Profil steht nur deren Kennung (``kommunal_pacht/db_authcfg``). Layer-Quellen verweisen mit
``authcfg`` darauf und enthalten kein Passwort – auch nicht in gespeicherten Projektdateien. Ein Passwort aus älteren
Versionen (``kommunal_pacht/db_password``) wird beim Laden dorthin übernommen und aus dem Profil gelöscht. Ist die
Authentifizierungsdatenbank nicht nutzbar (z. B. Master-Passwort abgebrochen), gilt das Passwort nur für die Sitzung.

TLS: ``sslmode`` und ``sslrootcert`` aus dem Profil; ohne Angabe für entfernte Server ``require``. Ein CA-Zertifikat
wird zusätzlich in den Zertifikatsspeicher von QGIS übernommen, damit auch die Layer den Server prüfen können.
"""

from dataclasses import dataclass

import pachtkern.db as _kern

# alle Namen des Kern-Moduls, auch die mit Unterstrich (der Plugin-Code nutzt einzelne davon)
globals().update({_k: _v for _k, _v in vars(_kern).items() if not _k.startswith("__")})
from pachtkern.db import DatabaseManager as _KernDatabaseManager
from pachtkern.db import DbConfig as _KernDbConfig

try:
    from qgis.PyQt.QtCore import QSettings
    from qgis.core import QgsApplication, QgsAuthCertUtils, QgsAuthMethodConfig, QgsDataSourceUri
except ImportError:
    QSettings = None
    QgsApplication = QgsAuthCertUtils = QgsAuthMethodConfig = QgsDataSourceUri = None


#: Markierung im QGIS-Profil: Übergangsregel 5432 -> 55432 wurde angewendet bzw. ist nicht mehr nötig (Issue #48)
S_PORT_MIGRIERT = "kommunal_pacht/db_port_migriert"
#: Kennung der Zugangsdaten in der Authentifizierungsdatenbank von QGIS (#446)
S_AUTHCFG = "kommunal_pacht/db_authcfg"
#: Passwort im Klartext aus Versionen vor #446 – wird übernommen und gelöscht
S_PASSWORT_ALT = "kommunal_pacht/db_password"
S_SSLMODE = "kommunal_pacht/db_sslmode"
S_SSLROOTCERT = "kommunal_pacht/db_sslrootcert"
#: Name des Eintrags in der Authentifizierungsdatenbank
AUTH_NAME = "Kommunale Pachtverwaltung"
#: TLS-Stufen von libpq (Reihenfolge wie im Verbindungsdialog)
SSLMODI = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")
#: ohne Angabe: entfernte Server mindestens verschlüsselt, der lokale Container wie bisher (libpq: prefer)
SSLMODE_ENTFERNT = "require"
LOKALE_HOSTS = ("localhost", "127.0.0.1", "::1", "")


def ist_lokal(host: str) -> bool:
    """Datenbank auf diesem Rechner (oder über einen Unix-Socket)?"""
    return (host or "").strip().lower() in LOKALE_HOSTS or (host or "").startswith("/")


def _auth_manager():
    """Authentifizierungsdatenbank von QGIS, entsperrt (fragt ggf. nach dem Master-Passwort) – oder None."""
    if QgsApplication is None or QgsApplication.instance() is None:  # ohne laufendes QGIS (Skripte, Tests)
        return None
    am = QgsApplication.authManager()
    if am is None or am.isDisabled():
        return None
    if not am.masterPasswordIsSet() and not am.setMasterPassword(True):
        return None
    return am


def zugangsdaten_laden(authcfg: str) -> tuple[str, str] | None:
    """(Benutzer, Passwort) aus der Authentifizierungsdatenbank oder None."""
    am = _auth_manager() if authcfg else None
    if am is None or authcfg not in am.configIds():
        return None
    cfg = QgsAuthMethodConfig()
    if not _ok(am.loadAuthenticationConfig(authcfg, cfg, True)):
        return None
    return cfg.config("username"), cfg.config("password")


def zugangsdaten_speichern(authcfg: str, user: str, password: str) -> str:
    """Benutzer und Passwort in der Authentifizierungsdatenbank ablegen (vorhandenen Eintrag aktualisieren);
    liefert die Kennung oder "" (Datenbank nicht nutzbar)."""
    am = _auth_manager()
    if am is None:
        return ""
    cfg = QgsAuthMethodConfig()
    vorhanden = bool(authcfg) and authcfg in am.configIds() and _ok(am.loadAuthenticationConfig(authcfg, cfg, True))
    if not vorhanden:
        cfg = QgsAuthMethodConfig()
    cfg.setName(AUTH_NAME)
    cfg.setMethod("Basic")
    cfg.setConfig("username", user)
    cfg.setConfig("password", password)
    ok = am.updateAuthenticationConfig(cfg) if vorhanden else am.storeAuthenticationConfig(cfg)
    return cfg.id() if _ok(ok) else ""


def ca_uebernehmen(pfad: str) -> int:
    """CA-Zertifikat(e) aus der Datei in den Zertifikatsspeicher von QGIS übernehmen (für die TLS-Prüfung der
    Layer); liefert die Anzahl."""
    am = _auth_manager() if pfad else None
    if am is None:
        return 0
    zertifikate = QgsAuthCertUtils.certsFromFile(pfad)
    if not zertifikate or not am.storeCertAuthorities(zertifikate):
        return 0
    am.rebuildCaCertsCache()
    am.rebuildTrustedCaCertsCache()
    return len(zertifikate)


def _ok(ergebnis) -> bool:
    """Rückgabe der Auth-API: je nach QGIS-Version bool oder (bool, …)."""
    return bool(ergebnis[0] if isinstance(ergebnis, tuple) else ergebnis)


@dataclass
class DbConfig(_KernDbConfig):
    #: Kennung der Zugangsdaten in der Authentifizierungsdatenbank von QGIS ("" = nur Benutzer/Passwort im Speicher)
    authcfg: str = ""

    @classmethod
    def from_qsettings_or_env(cls) -> "DbConfig":
        """Lädt die Verbindungsdaten aus QSettings (QGIS) oder Umgebungsvariablen."""
        cfg = cls(**vars(_KernDbConfig.from_env()))
        if QSettings is not None:
            s = QSettings()
            cfg.host = s.value("kommunal_pacht/db_host", cfg.host, type=str)
            saved_port = s.value("kommunal_pacht/db_port", cfg.port, type=int)
            # Übergangsregel aus dem Wechsel der Testumgebung auf Port 55432: ein aus älteren Versionen
            # gespeicherter Port 5432 wird EINMALIG umgestellt. Danach (oder nach ausdrücklichem Speichern
            # im Dialog) bleibt jeder Port – auch 5432 für einen Server auf dem Standardport – erhalten.
            # Nur ein tatsächlich gespeicherter Port zählt, nicht 5432 aus der Umgebung (POSTGRES_PORT, z. B. in der CI).
            if (saved_port == 5432 and s.contains("kommunal_pacht/db_port")
                    and not s.value(S_PORT_MIGRIERT, False, type=bool)):
                saved_port = 55432
                s.setValue("kommunal_pacht/db_port", 55432)
            s.setValue(S_PORT_MIGRIERT, True)
            cfg.port = saved_port
            cfg.database = s.value("kommunal_pacht/db_name", cfg.database, type=str)
            cfg.user = s.value("kommunal_pacht/db_user", cfg.user, type=str)
            cfg.sslmode = s.value(S_SSLMODE, cfg.sslmode, type=str)
            cfg.sslrootcert = s.value(S_SSLROOTCERT, cfg.sslrootcert, type=str)
            authcfg = s.value(S_AUTHCFG, "", type=str)
            if authcfg:
                daten = zugangsdaten_laden(authcfg)
                if daten:
                    cfg.user, cfg.password = daten
                    cfg.authcfg = authcfg
            elif s.contains(S_PASSWORT_ALT):
                # Passwort im Klartext aus einer älteren Version: in die Authentifizierungsdatenbank übernehmen
                cfg.password = s.value(S_PASSWORT_ALT, cfg.password, type=str)
                if cfg.user and cfg.password:
                    neu = zugangsdaten_speichern("", cfg.user, cfg.password)
                    if neu:
                        s.setValue(S_AUTHCFG, neu)
                        s.remove(S_PASSWORT_ALT)
                        cfg.authcfg = neu
        if not cfg.sslmode and not ist_lokal(cfg.host):
            cfg.sslmode = SSLMODE_ENTFERNT
        return cfg

    def save_to_qsettings(self) -> bool:
        """Speichert die Verbindungsdaten im QGIS-Profil, Benutzer und Passwort in der Authentifizierungsdatenbank.
        False: diese ist nicht nutzbar – das Passwort gilt dann nur für die laufende Sitzung."""
        if QSettings is None:
            return False
        s = QSettings()
        s.setValue("kommunal_pacht/db_host", self.host)
        s.setValue("kommunal_pacht/db_port", self.port)
        s.setValue("kommunal_pacht/db_name", self.database)
        s.setValue("kommunal_pacht/db_user", self.user)
        s.setValue(S_SSLMODE, self.sslmode)
        s.setValue(S_SSLROOTCERT, self.sslrootcert)
        s.setValue(S_PORT_MIGRIERT, True)  # ausdrücklich gespeicherter Port ist gewollt
        s.remove(S_PASSWORT_ALT)  # nie wieder im Klartext
        authcfg = zugangsdaten_speichern(self.authcfg or s.value(S_AUTHCFG, "", type=str), self.user, self.password)
        if authcfg:
            s.setValue(S_AUTHCFG, authcfg)
        else:
            s.remove(S_AUTHCFG)
        self.authcfg = authcfg
        if self.sslrootcert and self.sslmode in ("verify-ca", "verify-full"):
            ca_uebernehmen(self.sslrootcert)
        return bool(authcfg)


class DatabaseManager(_KernDatabaseManager):
    """Verbindungsmanager des Kerns mit den Verbindungsdaten aus dem QGIS-Profil und QGIS-Layer-URIs."""

    @staticmethod
    def standard_config() -> DbConfig:
        return DbConfig.from_qsettings_or_env()

    def verbindung_setzen(self, uri: "QgsDataSourceUri") -> None:
        """Verbindung einer Layer-Quelle: mit authcfg ohne Benutzer und Passwort (#446), TLS wie konfiguriert."""
        c = self.config
        ssl = {"disable": QgsDataSourceUri.SslDisable, "allow": QgsDataSourceUri.SslAllow,
               "prefer": QgsDataSourceUri.SslPrefer, "require": QgsDataSourceUri.SslRequire,
               "verify-ca": QgsDataSourceUri.SslVerifyCa, "verify-full": QgsDataSourceUri.SslVerifyFull,
               }.get(c.sslmode, QgsDataSourceUri.SslPrefer)
        authcfg = getattr(c, "authcfg", "")
        if authcfg:
            uri.setConnection(c.host, str(c.port), c.database, "", "", ssl, authcfg)
        else:
            uri.setConnection(c.host, str(c.port), c.database, c.user, c.password, ssl)

    def build_qgis_uri(
        self,
        schema: str,
        table: str,
        geom_column: str,
        key_column: str = "id",
        sql_filter: str = "",
    ) -> "QgsDataSourceUri":
        """Erstellt eine QgsDataSourceUri zum Laden eines PostGIS-Layers in QGIS."""
        uri = QgsDataSourceUri()
        self.verbindung_setzen(uri)
        uri.setDataSource(schema, table, geom_column, sql_filter, key_column)
        uri.setSrid(str(self.config.srid))
        return uri
