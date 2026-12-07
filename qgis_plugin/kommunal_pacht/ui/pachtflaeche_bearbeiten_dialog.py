# -*- coding: utf-8 -*-
"""
Pachtfläche bearbeiten (Issue #59, Teil B; Issue #110):
- Umriss nachjustieren oder aus dem Flurstück neu abschneiden bzw. ausschneiden,
- Los-Bezeichnung, Nutzungsart und Auflagen ändern (bei Pachtzinsberechnung wird der Standardpreis angeboten),
- das Los einem anderen Vertrag zuordnen (Fehlzuordnung korrigieren oder weiterverpachten zum Datum),
- als unverpachtet markieren (öffnet „Beenden“, Issue #75).
Jede Änderung wird mit Grund und Bearbeiter im Revisions-Log protokolliert.
"""

from datetime import date
import getpass

from qgis.PyQt.QtCore import QDate, Qt
from qgis.PyQt.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)
from qgis.core import QgsGeometry, QgsPointXY

from ..core.richtext import esc
from ..core import teilflaeche_geometrie as tg
from pachtkern.dokumente import pachtzins_berechnet
from pachtkern.flaechen_protokoll import FlaechenProtokollService
from ..core.layer_manager import PachtLayerManager
from pachtkern.pachtflaeche_status import BEENDEN, PachtflaecheStatusService
from pachtkern.repository import PachtRepository
from .hilfe_fenster import hilfe_einbauen
from .jahrespacht import jahrespacht_abfragen
from .pachtflaeche_status_dialog import PachtflaecheStatusDialog
from .teilflaeche_werkzeug import ABSCHNEIDEN, AUSSCHNEIDEN, FREI, ZeichenSitzung


def umriss_punkte(geom: QgsGeometry) -> list[QgsPointXY] | None:
    """Punkte des Außenrings ohne Schlusspunkt – nur für einteilige Flächen ohne Löcher, sonst None."""
    polygone = geom.asMultiPolygon() if geom.isMultipart() else [geom.asPolygon()]
    if len(polygone) != 1 or len(polygone[0]) != 1:
        return None
    ring = polygone[0][0]
    return [QgsPointXY(p) for p in ring[:-1]]


class PachtflaecheBearbeitenDialog(QDialog):
    """Geometrie eines Pachtloses ändern – mit Protokoll."""

    def __init__(self, iface, db, layer_manager: PachtLayerManager, pacht_flaeche_id: int, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.layer_manager = layer_manager
        self.service = FlaechenProtokollService(db)
        self.status_dienst = PachtflaecheStatusService(db)
        self.repo = PachtRepository(db)
        self.daten = self.service.flaeche_fuer_bearbeitung(pacht_flaeche_id)
        self.angaben = self.status_dienst.los_angaben(pacht_flaeche_id)
        self.pachtzins_berechnet = pachtzins_berechnet(db)
        self._preis_neu: float | None = None  # angebotener Standardpreis der neuen Nutzungsart
        self.meldung = ""  # Ergebnis für die Meldung nach dem Schließen
        self.geom_alt = QgsGeometry.fromWkt(self.daten["wkt"])
        self.flurstueck = QgsGeometry.fromWkt(self.daten["flurstuecke_wkt"]) if self.daten["flurstuecke_wkt"] else None
        # Nachjustieren/neu zuschneiden nur in der freien Fläche – ohne andere Pachtflächen, mit dieser (Issue #87)
        frei_wkt = PachtRepository(db).freie_flaeche_wkt(self.daten["gml_ids"], ausser_flaeche_id=pacht_flaeche_id)
        self.frei = QgsGeometry.fromWkt(frei_wkt) if frei_wkt else None
        self.geom_neu: QgsGeometry | None = None
        self.differenz_m2: float | None = None  # nach dem Speichern: neue minus bisherige Fläche
        self.sitzung = ZeichenSitzung(self, iface, layer_manager)

        self.setWindowTitle(f"Pachtfläche bearbeiten – {self.daten['los_bezeichnung']}")
        self.resize(620, 560)
        self._build_ui()
        hilfe_einbauen(self, "pachtflaeche-bearbeiten")

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("Pachtlos:", QLabel(f"<b>{esc(self.daten['los_bezeichnung'])}</b>"))
        form.addRow("Fläche bisher:", QLabel(f"{float(self.daten['flaeche_m2']) / 10000:.4f} ha"))
        layout.addLayout(form)

        grp = QGroupBox("Umriss ändern")
        box = QVBoxLayout(grp)
        zeile = QHBoxLayout()
        self.btn_nachjustieren = QPushButton("Umriss nachjustieren …")
        self.btn_abschneiden = QPushButton("Neu abschneiden …")
        self.btn_ausschneiden = QPushButton("Neu ausschneiden …")
        for b in (self.btn_nachjustieren, self.btn_abschneiden, self.btn_ausschneiden):
            zeile.addWidget(b)
        box.addLayout(zeile)
        self.btn_nachjustieren.clicked.connect(self._nachjustieren)
        self.btn_abschneiden.clicked.connect(lambda: self._neu_zuschneiden(ABSCHNEIDEN))
        self.btn_ausschneiden.clicked.connect(lambda: self._neu_zuschneiden(AUSSCHNEIDEN))

        self.chk_einrasten = QCheckBox("An Flurstücksgrenzen und Pachtflächen einrasten")
        self.chk_einrasten.setChecked(True)
        box.addWidget(self.chk_einrasten)
        self.lbl_status = QLabel("Noch keine Änderung.")
        self.lbl_status.setWordWrap(True)
        box.addWidget(self.lbl_status)
        layout.addWidget(grp)

        # Angaben und Zuordnung (Issue #110)
        grp2 = QGroupBox("Angaben und Zuordnung")
        box2 = QVBoxLayout(grp2)
        form_a = QFormLayout()
        self.ed_los = QLineEdit(self.angaben["los_bezeichnung"])
        self.ed_los.setMaxLength(100)
        self.cb_nutzung = QComboBox()
        for n in self.repo.list_nutzungsarten(auch=self.angaben["nutzungsart_code"]):
            self.cb_nutzung.addItem(f"{n['bezeichnung']} ({n['code']})", n)
        self.cb_nutzung.setCurrentIndex(max(0, next((i for i in range(self.cb_nutzung.count())
                                                     if self.cb_nutzung.itemData(i)["code"] == self.angaben["nutzungsart_code"]), 0)))
        self.ed_auflagen = QLineEdit(self.angaben["auflagen"] or "")
        self.ed_auflagen.setPlaceholderText("z. B. kein Umbruch, 5 m Gewässerrandstreifen")
        form_a.addRow("Los-Bezeichnung:*", self.ed_los)
        form_a.addRow("Nutzungsart:", self.cb_nutzung)
        form_a.addRow("Auflagen:", self.ed_auflagen)
        box2.addLayout(form_a)
        zeile2 = QHBoxLayout()
        self.btn_vertrag = QPushButton("Anderem Vertrag zuordnen …")
        self.btn_vertrag.setToolTip("Fehlzuordnung korrigieren oder die Fläche zum Datum an einen anderen Vertrag "
                                    "weiterverpachten (wird in beiden Verträgen protokolliert)")
        self.btn_unverpachtet = QPushButton("Als unverpachtet markieren …")
        self.btn_unverpachtet.setToolTip("Das Los beenden; seine Teilfläche bleibt unverpachtet in der Gliederung")
        zeile2.addWidget(self.btn_vertrag)
        zeile2.addWidget(self.btn_unverpachtet)
        zeile2.addStretch(1)
        box2.addLayout(zeile2)
        layout.addWidget(grp2)
        self.btn_vertrag.clicked.connect(self._vertrag_zuordnen)
        self.btn_unverpachtet.clicked.connect(self._als_unverpachtet)
        for w in (self.ed_los, self.ed_auflagen):
            w.textChanged.connect(self._aktualisieren)
        self.cb_nutzung.currentIndexChanged.connect(self._nutzung_geaendert)
        if not self.angaben["aktiv"]:
            for b in (self.btn_vertrag, self.btn_unverpachtet):
                b.setEnabled(False)
                b.setToolTip("Das Los ist beendet.")

        self.ed_grund = QLineEdit()
        self.ed_grund.setPlaceholderText("z. B. Grenze an Feldweg angepasst (wird im Revisions-Log gespeichert)")
        form2 = QFormLayout()
        form2.addRow("Grund der Änderung:*", self.ed_grund)
        layout.addLayout(form2)
        hinweis = QLabel("Die Änderung wird mit Bearbeiter, Fläche vorher/nachher und Grund im Revisions-Log "
                         "protokolliert – nachzulesen im Tab <b>Historie</b> und im Tab <b>Pachtflächen</b> "
                         "unter „Bearbeitungen“.")
        hinweis.setWordWrap(True)
        layout.addWidget(hinweis)

        self.btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.btns.accepted.connect(self._speichern)
        self.btns.rejected.connect(self.reject)
        self.btns.button(QDialogButtonBox.Save).setEnabled(False)
        layout.addWidget(self.btns)

        # Was ist möglich? Ohne aktuelles Flurstück kein Zuschnitt; mehrteilige Flächen nur in QGIS
        if self.flurstueck is None:
            for b in (self.btn_nachjustieren, self.btn_abschneiden, self.btn_ausschneiden):
                b.setEnabled(False)
            self.lbl_status.setText("Die Pachtfläche ist keinem aktuellen ALKIS-Flurstück zugeordnet "
                                    "(Fortführungs-Assistent).")
        if umriss_punkte(self.geom_alt) is None:
            self.btn_nachjustieren.setEnabled(False)
            self.btn_nachjustieren.setToolTip("Mehrteilige Flächen oder Flächen mit Löchern bitte mit den "
                                              "QGIS-Werkzeugen bearbeiten – die Änderung wird ebenfalls protokolliert.")
        if len(self.daten["gml_ids"]) != 1:
            for b in (self.btn_abschneiden, self.btn_ausschneiden):
                b.setEnabled(False)
                b.setToolTip("Neu zuschneiden ist nur bei Pachtflächen aus genau einem Flurstück möglich.")

    # ------------------------------------------------------------------
    def _nachjustieren(self):
        self.sitzung.starten(self.flurstueck, FREI, self._fertig, einrasten=self.chk_einrasten.isChecked(),
                             punkte=umriss_punkte(self.geom_alt), frei=self.frei)

    def _neu_zuschneiden(self, modus: str):
        self.sitzung.starten(self.flurstueck, modus, self._fertig, einrasten=self.chk_einrasten.isChecked(),
                             frei=self.frei)

    def _fertig(self, teilflaeche: QgsGeometry, _rest):
        self.geom_neu = teilflaeche
        alt, neu = self.geom_alt.area(), teilflaeche.area()
        self.lbl_status.setText(
            f"<span style='color:#1e5631;'><b>Neue Fläche:</b> {neu / 10000:.4f} ha "
            f"({tg.anteil_prozent(teilflaeche, self.flurstueck):.1f} % der Flurstücke) – "
            f"vorher {alt / 10000:.4f} ha, Differenz {neu - alt:+.1f} m².</span>"
        )
        self._aktualisieren()

    # ------------------------------------------------------------------
    # Angaben (Issue #110)
    # ------------------------------------------------------------------
    def angaben_geaendert(self) -> bool:
        n = self.cb_nutzung.currentData() or {}
        return (self.ed_los.text().strip() != self.angaben["los_bezeichnung"]
                or n.get("code") != self.angaben["nutzungsart_code"]
                or (self.ed_auflagen.text().strip() or None) != self.angaben["auflagen"]
                or self._preis_neu is not None)

    def _aktualisieren(self, *_):
        self.btns.button(QDialogButtonBox.Save).setEnabled(self.geom_neu is not None or self.angaben_geaendert())

    def _nutzung_geaendert(self, *_):
        n = self.cb_nutzung.currentData() or {}
        self._preis_neu = None
        preis = n.get("standard_preis_ha")
        if (self.pachtzins_berechnet and n.get("code") != self.angaben["nutzungsart_code"] and preis is not None
                and self.angaben["berechnungsmodus"] == "HEKTARPREIS"
                and float(preis) != float(self.angaben["preis_pro_einheit_eur"])):
            if QMessageBox.question(
                self, "Hektarpreis",
                f"Standardpreis der Nutzungsart {n['bezeichnung']} übernehmen?\n"
                f"{float(self.angaben['preis_pro_einheit_eur']):.2f} € / ha → {float(preis):.2f} € / ha",
            ) == QMessageBox.Yes:
                self._preis_neu = float(preis)
        self._aktualisieren()

    def _speichern(self):
        if self.geom_neu is None and not self.angaben_geaendert():
            return
        grund = self.ed_grund.text().strip()
        if not grund:
            QMessageBox.warning(self, "Pachtfläche bearbeiten", "Bitte einen Grund der Änderung angeben.")
            return
        teile = []
        try:
            if self.geom_neu is not None:
                neu = self.service.geometrie_aendern(self.daten["id"], self.geom_neu.asWkt(),
                                                     grund=grund, bearbeiter=getpass.getuser())
                self.differenz_m2 = float(neu["neu_m2"]) - float(self.daten["flaeche_m2"])
                teile.append(f"Fläche geändert ({self.differenz_m2:+.1f} m²)".replace(".", ","))
            if self.angaben_geaendert():
                geaendert = self.status_dienst.angaben_aendern(
                    self.daten["id"], self.ed_los.text(), (self.cb_nutzung.currentData() or {}).get("code"),
                    self.ed_auflagen.text(), grund, bearbeiter=getpass.getuser(),
                    preis_pro_einheit_eur=self._preis_neu)
                if geaendert:
                    teile.append(", ".join(geaendert) + " geändert")
        except ValueError as exc:
            QMessageBox.warning(self, "Pachtfläche bearbeiten", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Fehler beim Speichern", str(exc))
            return
        self.meldung = f"{self.ed_los.text().strip()}: " + "; ".join(teile)
        self.layer_manager.refresh_all_layers()
        self.accept()

    # ------------------------------------------------------------------
    # Zuordnung (Issue #110)
    # ------------------------------------------------------------------
    def _vertrag_zuordnen(self):
        dlg = VertragWechselnDialog(self.status_dienst, self.repo, self.angaben, self.pachtzins_berechnet,
                                    self.ed_grund.text(), self)
        if dlg.exec_() != QDialog.Accepted:
            return
        self.meldung = dlg.meldung
        self.layer_manager.refresh_all_layers()
        self.accept()

    def _als_unverpachtet(self):
        try:
            dlg = PachtflaecheStatusDialog(self.status_dienst, [self.daten["id"]], BEENDEN, self)
        except ValueError as exc:
            QMessageBox.information(self, "Als unverpachtet markieren", str(exc))
            return
        if self.ed_grund.text().strip():
            dlg.ed_grund.setText(self.ed_grund.text().strip())
        if dlg.exec_() != QDialog.Accepted:
            return
        self.meldung = (f"{self.angaben['los_bezeichnung']}: beendet – die Fläche ist unverpachtet "
                        "(Teilfläche bleibt in der Gliederung).")
        self.layer_manager.refresh_all_layers()
        self.accept()

    def done(self, result):
        # Dialog schließt (auch während des Zeichnens): Zeichenansicht nie zurücklassen
        if self.sitzung.aktiv:
            self.sitzung.ansicht_aufraeumen()
        super().done(result)


class VertragWechselnDialog(QDialog):
    """Los einem anderen Vertrag zuordnen: Fehlzuordnung korrigieren oder weiterverpachten zum Datum (Issue #110)."""

    def __init__(self, dienst: PachtflaecheStatusService, repo: PachtRepository, angaben: dict,
                 berechnet: bool, grund: str = "", parent=None):
        super().__init__(parent)
        self.dienst = dienst
        self.angaben = angaben
        self.berechnet = berechnet
        self.meldung = ""
        self.ergebnis: dict | None = None
        self.setWindowTitle(f"Anderem Vertrag zuordnen – {angaben['los_bezeichnung']}")
        self.resize(560, 260)

        lay = QVBoxLayout(self)
        ha = f"{float(angaben['flaeche_gis_m2']) / 10000:.4f}".replace(".", ",")
        lay.addWidget(QLabel(f"Bisher: Vertrag <b>{esc(angaben['vertragsnummer'])}</b>, {ha} ha"))
        form = QFormLayout()
        self.cb_vertrag = QComboBox()
        self.cb_vertrag.setEditable(True)
        self.cb_vertrag.setInsertPolicy(QComboBox.NoInsert)
        for v in repo.list_vertraege():
            if v["id"] != angaben["vertrag_id"]:
                self.cb_vertrag.addItem(v["auswahl_text"], v)
        self.cb_vertrag.setCurrentIndex(-1)
        self.cb_vertrag.lineEdit().setPlaceholderText("Vertragsnummer oder Pächter eingeben …")
        vervollst = QCompleter(self.cb_vertrag.model(), self.cb_vertrag)
        vervollst.setFilterMode(Qt.MatchContains)
        vervollst.setCaseSensitivity(Qt.CaseInsensitive)
        self.cb_vertrag.setCompleter(vervollst)
        form.addRow("Neuer Vertrag:*", self.cb_vertrag)

        self.rb_weiter = QRadioButton("Weiterverpachten zum")
        self.rb_weiter.setToolTip("Das Los wird im bisherigen Vertrag zum Datum beendet und im neuen Vertrag "
                                  "als neues Los mit derselben Fläche angelegt.")
        self.de_datum = QDateEdit(QDate.currentDate())
        self.de_datum.setCalendarPopup(True)
        self.de_datum.setDisplayFormat("dd.MM.yyyy")
        self.rb_korrektur = QRadioButton("Fehlzuordnung korrigieren (rückwirkend, ohne Datum)")
        self.rb_korrektur.setToolTip("Das Los gehört schon immer zum neuen Vertrag; es wechselt den Vertrag.")
        gruppe = QButtonGroup(self)
        gruppe.addButton(self.rb_weiter)
        gruppe.addButton(self.rb_korrektur)
        self.rb_weiter.setChecked(True)
        weiter = QHBoxLayout()
        weiter.addWidget(self.rb_weiter)
        weiter.addWidget(self.de_datum)
        weiter.addStretch(1)
        form.addRow("Art:", weiter)
        form.addRow("", self.rb_korrektur)
        self.rb_weiter.toggled.connect(self.de_datum.setEnabled)

        self.ed_grund = QLineEdit(grund)
        self.ed_grund.setPlaceholderText("z. B. Pächterwechsel ab 01.10. bzw. falsch erfasst")
        form.addRow("Grund:*", self.ed_grund)
        lay.addLayout(form)
        self.btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btns.button(QDialogButtonBox.Ok).setText("Zuordnen")
        self.btns.accepted.connect(self._zuordnen)
        self.btns.rejected.connect(self.reject)
        lay.addWidget(self.btns)
        hilfe_einbauen(self, "pachtflaeche-bearbeiten")

    def ziel(self) -> dict | None:
        """Gewählter Vertrag (auch nach Eingabe der Vertragsnummer)."""
        i = self.cb_vertrag.findText(self.cb_vertrag.currentText())
        return self.cb_vertrag.itemData(i) if i >= 0 else None

    def _zuordnen(self):
        ziel = self.ziel()
        if not ziel:
            QMessageBox.warning(self, "Anderem Vertrag zuordnen", "Bitte den neuen Vertrag aus der Liste wählen.")
            return
        if not self.ed_grund.text().strip():
            QMessageBox.warning(self, "Anderem Vertrag zuordnen", "Bitte einen Grund angeben.")
            return
        q = self.de_datum.date()
        datum = date(q.year(), q.month(), q.day()) if self.rb_weiter.isChecked() else None
        bisher = {"vertrag_id": self.angaben["vertrag_id"], "vertragsnummer": self.angaben["vertragsnummer"],
                  "pachtzins_pauschal_eur": self.angaben["pachtzins_pauschal_eur"]}
        neu = {"vertrag_id": ziel["id"], "vertragsnummer": ziel["vertragsnummer"],
               "pachtzins_pauschal_eur": ziel["pachtzins_pauschal_eur"]}
        pacht_neu = jahrespacht_abfragen(self, [bisher, neu], self.berechnet,
                                         f"Das Los „{self.angaben['los_bezeichnung']}“ wechselt den Vertrag.")
        try:
            self.ergebnis = self.dienst.vertrag_wechseln(
                self.angaben["id"], ziel["id"], self.ed_grund.text(), bearbeiter=getpass.getuser(),
                weiterverpachten_zum=datum, pacht_neu=pacht_neu)
        except ValueError as exc:
            QMessageBox.warning(self, "Anderem Vertrag zuordnen", str(exc))
            return
        art = f"zum {datum:%d.%m.%Y} weiterverpachtet" if datum else "zugeordnet (Korrektur)"
        self.meldung = (f"{self.angaben['los_bezeichnung']}: von Vertrag {self.ergebnis['von']} an Vertrag "
                        f"{self.ergebnis['nach']} {art} – in beiden Verträgen protokolliert.")
        self.accept()

