# -*- coding: utf-8 -*-
"""Dialog zum Konfigurieren der PostGIS-Verbindung: Server, Anmeldung (in der Authentifizierungsdatenbank von QGIS,
#446) und TLS."""

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..core.db import SSLMODE_ENTFERNT, SSLMODI, DatabaseManager, DbConfig, ist_lokal
from .hilfe_fenster import hilfe_einbauen


class DbConnectionDialog(QDialog):
    """Dialog zum Konfigurieren der PostGIS-Container-Verbindung."""

    def __init__(self, db_manager: DatabaseManager, parent=None):
        super().__init__(parent)
        self.db_manager = db_manager
        self.setWindowTitle("PostGIS-Container Verbindung konfigurieren")
        self.resize(480, 340)
        self._build_ui()
        hilfe_einbauen(self, "db-verbindung")

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        cfg = self.db_manager.config

        self.ed_host = QLineEdit(cfg.host)
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65535)
        self.sp_port.setValue(cfg.port)
        self.ed_db = QLineEdit(cfg.database)
        self.ed_user = QLineEdit(cfg.user)
        self.ed_pw = QLineEdit(cfg.password)
        self.ed_pw.setEchoMode(QLineEdit.Password)

        form.addRow("Host:", self.ed_host)
        form.addRow("Port:", self.sp_port)
        form.addRow("Datenbank:", self.ed_db)
        form.addRow("Benutzer:", self.ed_user)
        form.addRow("Passwort:", self.ed_pw)

        # TLS (#446): libpq-Stufen; ohne Angabe für entfernte Server „require“
        self.cb_ssl = QComboBox()
        for modus in SSLMODI:
            self.cb_ssl.addItem(modus, modus)
        modus = cfg.sslmode or ("prefer" if ist_lokal(cfg.host) else SSLMODE_ENTFERNT)
        self.cb_ssl.setCurrentIndex(max(0, self.cb_ssl.findData(modus)))
        self.cb_ssl.setToolTip("verify-full: verschlüsselt und prüft Zertifikat und Servernamen (empfohlen im Betrieb)\n"
                               "require: verschlüsselt, ohne Prüfung des Zertifikats\n"
                               "prefer: verschlüsselt, wenn der Server es anbietet (lokaler Container)")
        form.addRow("TLS (sslmode):", self.cb_ssl)
        ca = QHBoxLayout()
        self.ed_ca = QLineEdit(cfg.sslrootcert)
        self.ed_ca.setPlaceholderText("CA-Zertifikat (PEM) für verify-ca / verify-full")
        btn_ca = QPushButton("…")
        btn_ca.setToolTip("CA-Zertifikat wählen")
        btn_ca.clicked.connect(self._ca_waehlen)
        ca.addWidget(self.ed_ca, 1)
        ca.addWidget(btn_ca)
        form.addRow("CA-Zertifikat:", ca)
        layout.addLayout(form)

        self.lbl_speicher = QLabel("Benutzer und Passwort werden verschlüsselt in der Authentifizierungsdatenbank von "
                                   "QGIS gespeichert (ggf. fragt QGIS nach dem Master-Passwort), nicht im Klartext "
                                   "im Profil oder in Projektdateien.")
        self.lbl_speicher.setWordWrap(True)
        layout.addWidget(self.lbl_speicher)

        row = QHBoxLayout()
        btn_test = QPushButton("Verbindung testen")
        btn_test.clicked.connect(self._on_test)
        btn_save = QPushButton("Speichern & Verbinden")
        btn_save.clicked.connect(self._on_save)
        row.addWidget(btn_test)
        row.addWidget(btn_save)
        layout.addLayout(row)

    def _apply_to_config(self):
        self.db_manager.config = DbConfig(
            host=self.ed_host.text().strip(),
            port=self.sp_port.value(),
            database=self.ed_db.text().strip(),
            user=self.ed_user.text().strip(),
            password=self.ed_pw.text(),
            sslmode=self.cb_ssl.currentData() or "",
            sslrootcert=self.ed_ca.text().strip(),
        )

    def _ca_waehlen(self):
        pfad, _ = QFileDialog.getOpenFileName(self, "CA-Zertifikat wählen", self.ed_ca.text(),
                                              "Zertifikate (*.pem *.crt *.cer);;Alle Dateien (*)")
        if pfad:
            self.ed_ca.setText(pfad)

    def _on_test(self):
        self._apply_to_config()
        ok, msg = self.db_manager.test_connection()
        if ok:
            QMessageBox.information(self, "Verbindung erfolgreich", msg)
        else:
            QMessageBox.warning(self, "Verbindung fehlgeschlagen", msg)

    def _on_save(self):
        self._apply_to_config()
        if not self.db_manager.config.save_to_qsettings():
            QMessageBox.warning(self, "Passwort nicht gespeichert",
                                "Die Authentifizierungsdatenbank von QGIS ist nicht nutzbar (z. B. Master-Passwort "
                                "abgebrochen). Das Passwort gilt nur bis zum Beenden von QGIS und wird nicht "
                                "gespeichert.")
        self.accept()
