# -*- coding: utf-8 -*-
"""
Dialoge zum Anlegen/Bearbeiten von Pachtverträgen und Pächtern (Stammdaten).
"""

from datetime import date
from qgis.PyQt.QtCore import QDate
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
)
from pachtkern.dokumente import pachtzins_berechnet
from pachtkern.repository import PachtRepository
from pachtkern.vertragsarten import STANDARD, VertragsartService, eintraege_fuer_auswahl
from .begruendung import begruendung_einholen
from .hilfe_fenster import hilfe_einbauen


class ParteiDialog(QDialog):
    """Dialog zur Neuanlage eines Pächters / Bewirtschafters."""

    def __init__(self, repo: PachtRepository, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.created_partei_id = None
        self.setWindowTitle("Neuen Pächter / Vertragspartei anlegen")
        self.resize(480, 420)
        self._build_ui()
        hilfe_einbauen(self, "paechter-anlegen")

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.ed_nr = QLineEdit(f"P-{date.today().year}-")
        self.cb_rolle = QComboBox()
        self.cb_rolle.addItems(["PAECHTER", "BEWIRTSCHAFTER", "VERPAECHTER"])

        self.ed_anrede = QLineEdit("Herr / Frau / Betrieb")
        self.ed_nachname = QLineEdit()
        self.ed_nachname.setPlaceholderText("Pflichtfeld: Nachname oder Hof-/Firmenname")
        self.ed_vorname = QLineEdit()
        self.ed_betriebsnr = QLineEdit()
        self.ed_betriebsnr.setPlaceholderText("z.B. 276-05-112233")
        self.ed_strasse = QLineEdit()
        self.ed_plz = QLineEdit()
        self.ed_ort = QLineEdit("Musterstadt")
        self.ed_telefon = QLineEdit()
        self.ed_email = QLineEdit()
        self.ed_iban = QLineEdit()
        self.ed_kassenzeichen = QLineEdit()
        self.ed_kassenzeichen.setPlaceholderText("HKR-Kassenzeichen (Stadtkasse)")

        form.addRow("Partei-Nr. / Debitor:*", self.ed_nr)
        form.addRow("Rolle:", self.cb_rolle)
        form.addRow("Anrede:", self.ed_anrede)
        form.addRow("Nachname / Hofname:*", self.ed_nachname)
        form.addRow("Vorname:", self.ed_vorname)
        form.addRow("LW-Betriebsnummer:", self.ed_betriebsnr)
        form.addRow("Straße & Hausnr.:", self.ed_strasse)
        form.addRow("PLZ:", self.ed_plz)
        form.addRow("Ort:", self.ed_ort)
        form.addRow("Telefon:", self.ed_telefon)
        form.addRow("E-Mail:", self.ed_email)
        form.addRow("IBAN:", self.ed_iban)
        form.addRow("HKR-Kassenzeichen:", self.ed_kassenzeichen)

        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _on_save(self):
        if not self.ed_nr.text().strip() or not self.ed_nachname.text().strip():
            QMessageBox.warning(self, "Pflichtfelder", "Bitte Partei-Nr. und Nachname/Hofname ausfüllen.")
            return
        grund = begruendung_einholen(self, self.repo.db, ["PAECHTER_ANGELEGT"],
                                     f"Pächter {self.ed_nachname.text().strip()} anlegen")
        if grund is None:
            return
        try:
            with self.repo.db.sitzung(grund=grund):
                self.created_partei_id = self._partei_anlegen()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Fehler beim Speichern", str(exc))
            return
        self.accept()

    def _partei_anlegen(self) -> int:
        return self.repo.create_partei(
            {
                "partei_nr": self.ed_nr.text().strip(),
                "rolle": self.cb_rolle.currentText(),
                "anrede": self.ed_anrede.text().strip() or None,
                "nachname_oder_firma": self.ed_nachname.text().strip(),
                "vorname": self.ed_vorname.text().strip() or None,
                "betriebsnummer_lw": self.ed_betriebsnr.text().strip() or None,
                "strasse_hausnr": self.ed_strasse.text().strip() or None,
                "plz": self.ed_plz.text().strip() or None,
                "ort": self.ed_ort.text().strip() or None,
                "telefon": self.ed_telefon.text().strip() or None,
                "email": self.ed_email.text().strip() or None,
                "iban": self.ed_iban.text().strip() or None,
                "kassenzeichen_hkr": self.ed_kassenzeichen.text().strip() or None,
            }
        )


class VertragDialog(QDialog):
    """Dialog zum Anlegen oder Bearbeiten eines kommunalen Pachtvertrags."""

    def __init__(self, repo: PachtRepository, vertrag_data: dict = None, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.vertrag_data = vertrag_data or {}
        self.saved_vertrag_id = None
        self.setWindowTitle(
            f"Pachtvertrag bearbeiten: {self.vertrag_data.get('vertragsnummer')}"
            if self.vertrag_data.get("id")
            else "Neuen Pachtvertrag anlegen"
        )
        self.resize(540, 480)
        self._build_ui()
        self._populate_parteien()
        if self.vertrag_data.get("id"):
            self._load_existing()
        hilfe_einbauen(self, "vertrag-anlegen")

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.ed_vertragsnr = QLineEdit(f"PV-{date.today().year}-")
        self.cb_paechter = QComboBox()
        btn_new_paechter = QPushButton("+ Neuer Pächter")
        btn_new_paechter.clicked.connect(self._on_new_paechter)

        paechter_row = QHBoxLayout()
        paechter_row.addWidget(self.cb_paechter, stretch=1)
        paechter_row.addWidget(btn_new_paechter)

        self.cb_art = QComboBox()
        self.cb_art.setToolTip("Vertragsarten werden in den Stammdaten (Seite „Vertragsarten“) verwaltet")
        self._arten_fuellen(self.vertrag_data.get("vertragsart") or STANDARD)

        self.cb_status = QComboBox()
        self.cb_status.addItems(["AKTIV", "ENTWURF", "GEKUENDIGT", "ABGELAUFEN", "RUHEND"])

        self.dt_beginn = QDateEdit(QDate(date.today().year, 10, 1))
        self.dt_beginn.setCalendarPopup(True)
        self.dt_beginn.setDisplayFormat("dd.MM.yyyy")

        self.dt_ende = QDateEdit(QDate(date.today().year + 6, 9, 30))
        self.dt_ende.setCalendarPopup(True)
        self.dt_ende.setDisplayFormat("dd.MM.yyyy")

        self.sp_kuendigung = QSpinBox()
        self.sp_kuendigung.setRange(0, 60)
        self.sp_kuendigung.setValue(6)
        self.sp_kuendigung.setSuffix(" Monate")

        self.sp_verlaengerung = QSpinBox()
        self.sp_verlaengerung.setRange(0, 20)
        self.sp_verlaengerung.setValue(1)
        self.sp_verlaengerung.setSuffix(" Jahr(e)")

        self.cb_zahlungsweise = QComboBox()
        self.cb_zahlungsweise.addItems(["JAEHRLICH", "HALBJAEHRLICH", "QUARTALSWEISE", "MONATLICH"])

        self.sp_pauschal = QDoubleSpinBox()
        self.sp_pauschal.setRange(0.0, 500000.0)
        self.sp_pauschal.setDecimals(2)
        # Issue #91: ohne Pachtzinsberechnung ist dies die Jahrespacht des Vertrags
        self.pachtzins_berechnet = pachtzins_berechnet(self.repo.db)
        self.sp_pauschal.setSuffix(" €")
        self.sp_pauschal.setSpecialValueText(
            "Automatisch aus Pachtflächen summieren (0,00 €)" if self.pachtzins_berechnet else "keine Angabe"
        )
        self.sp_pauschal.setValue(0.0)

        self.ed_aktenzeichen = QLineEdit()
        self.ed_aktenzeichen.setPlaceholderText("z.B. AZ-23.4-2026-...")

        self.txt_vereinbarungen = QTextEdit()
        self.txt_vereinbarungen.setPlaceholderText(
            "Besondere Bewirtschaftungsauflagen, Knickpflege, Gewässerrandstreifen, Pflugtausch-Hinweise..."
        )

        form.addRow("Vertragsnummer:*", self.ed_vertragsnr)
        # kopierte Verträge: Kennzeichen „Klon – noch zu prüfen“ (Ⓚ in der Vertragsliste)
        self.chk_klon = QCheckBox("Ⓚ Klon – noch zu prüfen")
        self.chk_klon.setToolTip("Nach dem Durchsehen den Haken entfernen – dann verschwindet das Ⓚ in der Vertragsliste")
        self.klon = self._klon_kennzeichen()
        if self.klon:
            self.chk_klon.setChecked(bool(self.klon["pruefen"]))
            form.addRow(f"Kopie von {self.klon['ursprung_nummer'] or '–'}:", self.chk_klon)
        form.addRow("Pächter:*", paechter_row)
        form.addRow("Vertragsart:", self.cb_art)
        form.addRow("Status:", self.cb_status)
        form.addRow("Pachtbeginn:*", self.dt_beginn)
        form.addRow("Pachtende:", self.dt_ende)
        form.addRow("Kündigungsfrist:", self.sp_kuendigung)
        form.addRow("Auto-Verlängerung:", self.sp_verlaengerung)
        form.addRow("Zahlungsweise:", self.cb_zahlungsweise)
        form.addRow("Pauschalpacht (optional):" if self.pachtzins_berechnet else "Jahrespacht:", self.sp_pauschal)
        form.addRow("Aktenzeichen (DMS):", self.ed_aktenzeichen)
        form.addRow(QLabel("Besondere Vereinbarungen / Auflagen:"))
        form.addRow(self.txt_vereinbarungen)

        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _klon_kennzeichen(self) -> dict | None:
        """Herkunft, falls der Vertrag kopiert wurde (None sonst bzw. ohne Tabelle)."""
        vid = self.vertrag_data.get("id")
        if not vid:
            return None
        try:
            from pachtkern.vertrag_kopie import VertragKopieService

            return VertragKopieService(self.repo.db).kennzeichen().get(int(vid))
        except Exception:  # noqa: BLE001 – Datenbank-Update steht aus
            return None

    def _populate_parteien(self, select_id: int = None):
        self.cb_paechter.clear()
        for p in self.repo.list_parteien():
            label = f"{p['nachname_oder_firma']}"
            if p.get("vorname"):
                label += f", {p['vorname']}"
            label += f" ({p['partei_nr']})"
            self.cb_paechter.addItem(label, p["id"])
        if select_id is not None:
            idx = self.cb_paechter.findData(select_id)
            if idx >= 0:
                self.cb_paechter.setCurrentIndex(idx)

    def _arten_fuellen(self, aktuell: str):
        """Aktive Vertragsarten aus dem Katalog (Issue #143); die des Vertrags bleibt wählbar, auch wenn inaktiv."""
        try:
            arten = VertragsartService(self.repo.db).liste()
        except Exception:  # noqa: BLE001 – Datenbank vor dem Update: feste Arten
            arten = [{"code": c, "bezeichnung": c.capitalize(), "aktiv": True}
                     for c in ("LANDPACHT", "KLEINGARTEN", "JAGDPACHT", "GESTATTUNG", "SONSTIGES")]
        self.cb_art.clear()
        for text, code in eintraege_fuer_auswahl(arten, aktuell):
            self.cb_art.addItem(text, code)
        idx = self.cb_art.findData(aktuell)
        self.cb_art.setCurrentIndex(idx if idx >= 0 else 0)

    def _load_existing(self):
        v = self.vertrag_data
        self.ed_vertragsnr.setText(v.get("vertragsnummer", ""))
        idx_p = self.cb_paechter.findData(v.get("paechter_id"))
        if idx_p >= 0:
            self.cb_paechter.setCurrentIndex(idx_p)
        self._arten_fuellen(v.get("vertragsart") or STANDARD)
        self.cb_status.setCurrentText(v.get("status", "AKTIV"))
        if v.get("pachtbeginn"):
            b = v["pachtbeginn"]
            self.dt_beginn.setDate(QDate(b.year, b.month, b.day))
        if v.get("pachtende"):
            e = v["pachtende"]
            self.dt_ende.setDate(QDate(e.year, e.month, e.day))
        self.sp_kuendigung.setValue(int(v.get("kuendigungsfrist_monate") or 6))
        self.sp_verlaengerung.setValue(int(v.get("auto_verlaengerung_jahre") or 1))
        self.cb_zahlungsweise.setCurrentText(v.get("zahlungsweise", "JAEHRLICH"))
        self.sp_pauschal.setValue(float(v.get("pachtzins_pauschal_eur") or 0.0))
        self.ed_aktenzeichen.setText(v.get("aktenzeichen") or "")
        self.txt_vereinbarungen.setPlainText(v.get("besondere_vereinbarungen") or "")

    def _on_new_paechter(self):
        dlg = ParteiDialog(self.repo, self)
        if dlg.exec_() == QDialog.Accepted and dlg.created_partei_id:
            self._populate_parteien(select_id=dlg.created_partei_id)

    def aktionen(self, payload: dict) -> list[str]:
        """Aktionen der Vorgänge, die das Speichern auslöst (für die Begründungspflicht)."""
        alt = self.vertrag_data
        if not alt.get("id"):
            return ["VERTRAG_ANGELEGT"]
        codes = []
        if str(payload.get("status") or "") != str(alt.get("status") or payload.get("status") or ""):
            codes.append("VERTRAG_STATUS")
        if alt.get("paechter_id") is not None and payload.get("paechter_id") != alt.get("paechter_id"):
            codes.append("PAECHTERWECHSEL")

        def gleich(a, b) -> bool:
            return (a in (None, "") and b in (None, "")) or str(a)[:10] == str(b)[:10] or (
                isinstance(a, (int, float)) and isinstance(b, (int, float)) and float(a) == float(b))
        if any(k in alt and not gleich(payload.get(k), alt.get(k)) for k in payload
               if k not in ("id", "status", "paechter_id")):
            codes.append("VERTRAG_GEAENDERT")
        return codes

    def _on_save(self):
        if not self.ed_vertragsnr.text().strip() or self.cb_paechter.currentData() is None:
            QMessageBox.warning(self, "Pflichtfelder", "Bitte Vertragsnummer und Pächter angeben.")
            return
        pauschal_val = self.sp_pauschal.value()
        payload = {
            "id": self.vertrag_data.get("id"),
            "vertragsnummer": self.ed_vertragsnr.text().strip(),
            "paechter_id": self.cb_paechter.currentData(),
            "vertragsart": self.cb_art.currentData() or STANDARD,
            "status": self.cb_status.currentText(),
            "pachtbeginn": self.dt_beginn.date().toPyDate(),
            "pachtende": self.dt_ende.date().toPyDate(),
            "kuendigungsfrist_monate": self.sp_kuendigung.value(),
            "auto_verlaengerung_jahre": self.sp_verlaengerung.value(),
            "zahlungsweise": self.cb_zahlungsweise.currentText(),
            "pachtzins_pauschal_eur": pauschal_val if pauschal_val > 0 else None,
            "aktenzeichen": self.ed_aktenzeichen.text().strip() or None,
            "besondere_vereinbarungen": self.txt_vereinbarungen.toPlainText().strip() or None,
        }
        aktionen = self.aktionen(payload)
        grund = begruendung_einholen(self, self.repo.db, aktionen, f"Vertrag {payload['vertragsnummer']} speichern")
        if grund is None:
            return
        try:
            with self.repo.db.sitzung(grund=grund):
                self.saved_vertrag_id = self.repo.save_vertrag(payload)
            if self.klon and self.chk_klon.isChecked() != bool(self.klon["pruefen"]):
                from pachtkern.aufgaben import anmeldename
                from pachtkern.vertrag_kopie import VertragKopieService

                dienst = VertragKopieService(self.repo.db)
                if self.chk_klon.isChecked():
                    dienst.als_klon_markieren(self.saved_vertrag_id)
                else:
                    dienst.pruefung_abschliessen([self.saved_vertrag_id], anmeldename())
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Fehler beim Speichern", str(exc))

