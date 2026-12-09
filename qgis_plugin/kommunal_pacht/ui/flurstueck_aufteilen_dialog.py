# -*- coding: utf-8 -*-
"""
Assistent „Flurstück aufteilen“ (Issue #135): Ein Flurstück wird in einem Durchgang in Teile zerlegt und jedes
Teil genau einem Los zugeordnet – einem vorhandenen (das Los *wird* dieses Teil), einem neuen oder keinem
(unverpachtet).

1. Übersicht: alle aktiven Lose aller Verträge auf dem Flurstück, Doppelverpachtung, überlagernde Lose.
2. Schnittlinien: beliebig viele Linien über das ganze Flurstück (aufteilung_werkzeug.py); vorhandene
   Teilflächenkanten gelten mit. Ohne Linien sind die Teile die vorhandenen Teilflächen.
3. Zuordnung je Teil mit Vorgabe (unverändertes Los bzw. unverpachtete Teilfläche); ein Los = ein Teil.
4. Zusammenfassung je Vertrag, Rückfrage, Jahrespacht, Speichern in einer Transaktion
   (core/gliederung.py: GliederungService.aufteilen).
"""

import getpass

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from qgis.core import QgsGeometry, QgsPointXY, QgsWkbTypes
from qgis.gui import QgsRubberBand

from pachtkern import gliederung as gl
from ..core.richtext import esc
from ..core import teilflaeche_geometrie as tg
from pachtkern.nutzungsarten import NutzungsartService
from .aufteilung_werkzeug import AufteilungSitzung
from .framework import ColumnDef, ConfigurableTable
from .framework.table_utils import fmt_num
from .hilfe_fenster import hilfe_einbauen
from .jahrespacht import jahrespacht_abfragen

SPALTE_TEIL, SPALTE_FLAECHE, SPALTE_ANTEIL, SPALTE_BISHER, SPALTE_ZIEL, SPALTE_NAME = range(6)
FARBE_MARKIERT = QColor(0, 120, 255, 90)


def _ha(m2) -> str:
    return f"{fmt_num(float(m2) / 10000, 4)} ha"


def _warnung_ohne_pachtflaeche(vorschau: dict) -> str:
    """Warnung für Verträge, die nach dem Aufteilen keine aktive Pachtfläche mehr haben (HTML)."""
    ohne = vorschau["vertraege_ohne_pachtflaeche"]
    liste = ", ".join(f"{esc(v['vertragsnummer'])} ({esc(v['paechter_name'])})" for v in ohne)
    return (f"⚠ {'Diese Verträge haben' if len(ohne) > 1 else 'Dieser Vertrag hat'} danach keine aktive "
            f"Pachtfläche mehr: {liste}. Für {'sie' if len(ohne) > 1 else 'ihn'} lässt sich z. B. kein Lageplan "
            f"mehr erzeugen. Bitte prüfen, ob ein Teil einem Los {'dieser Verträge' if len(ohne) > 1 else 'dieses Vertrags'} "
            "zugeordnet werden soll.")

class FlurstueckAufteilenDialog(QDialog):
    LOSE_COLUMNS = [
        ColumnDef("los", "Pachtlos", core=True),
        ColumnDef("vertrag", "Vertrag", core=True),
        ColumnDef("paechter", "Pächter", core=True, stretch=True),
        ColumnDef("nutzung", "Nutzungsart", core=True),
        ColumnDef("ha", "Fläche hier (ha)", core=True, numeric=True),
        ColumnDef("anteil", "Anteil (%)", core=True, numeric=True),
        ColumnDef("umfang", "Umfang", core=True),
    ]

    def __init__(self, ctx, gml_id, parent=None, vertrag_vorgabe: dict | None = None):
        """`gml_id`: ein Flurstück oder mehrere aneinandergrenzende (Liste) – dann wird das Gebiet aufgeteilt."""
        super().__init__(parent)
        self.ctx = ctx
        self.gml_ids = gl.gml_liste(gml_id)
        self.gebiet = len(self.gml_ids) > 1
        self.gml_id = self.gml_ids if self.gebiet else self.gml_ids[0]
        self._kanten_cache: dict[tuple, list[QgsGeometry]] = {}
        self.dienst: gl.GliederungService = ctx.gliederung
        self.repo = ctx.repo
        self.iface = ctx.iface
        self.layer_manager = ctx.layer_manager
        self.vertrag_vorgabe = vertrag_vorgabe
        self.geaendert = False
        self.ergebnis: dict | None = None
        self.linien: list[list[QgsPointXY]] = []
        self.teile: list[dict] = []
        self.info: dict = {}
        self._markierung: QgsRubberBand | None = None
        self._vertraege: list[dict] | None = None
        self.sitzung = AufteilungSitzung(self, self.iface, self.layer_manager)
        self.resize(960, 760)
        self._build_ui()
        self.laden()
        hilfe_einbauen(self, "flurstueck-aufteilen")

    # ------------------------------------------------------------------
    def _build_ui(self):
        lay = QVBoxLayout(self)
        self.lbl_kopf = QLabel()
        self.lbl_kopf.setWordWrap(True)
        lay.addWidget(self.lbl_kopf)

        self.tbl_lose = ConfigurableTable("aufteilung_lose", self.LOSE_COLUMNS, self)
        self.tbl_lose.setMaximumHeight(170)
        self.tbl_lose.setToolTip("Aktive Pachtlose aller Verträge auf diesem Flurstück")
        lay.addWidget(self.tbl_lose)
        self.lbl_ueberlagernd = QLabel()
        self.lbl_ueberlagernd.setWordWrap(True)
        self.lbl_ueberlagernd.setVisible(False)
        lay.addWidget(self.lbl_ueberlagernd)

        grp_z = QGroupBox("Schnittlinien")
        zl = QVBoxLayout(grp_z)
        hint = QLabel(("Alle Linien auf einmal über das ganze Gebiet zeichnen – auch über die Flurstücksgrenzen "
                       "hinweg; ein Teil kann mehrere Flurstücke umfassen. Jede Linie" if self.gebiet else
                       "Alle Linien auf einmal über das ganze Flurstück zeichnen – jede Linie")
                      + " ganz hindurch, über den Rand hinaus oder bis an eine andere Linie. Ein Ausschnitt entsteht, "
                        "wenn eine Linie an ihrem Anfang endet. Die Teile werden beim Zeichnen angezeigt.")
        hint.setWordWrap(True)
        zl.addWidget(hint)
        zeile = QHBoxLayout()
        self.btn_zeichnen = QPushButton("Linien zeichnen …")
        self.btn_zeichnen.clicked.connect(self.start_zeichnen)
        self.btn_verwerfen = QPushButton("Linien verwerfen")
        self.btn_verwerfen.clicked.connect(self.linien_verwerfen)
        self.chk_kanten = QCheckBox("Vorhandene Grenzen der Lose und Teilflächen gelten mit" if self.gebiet
                                    else "Vorhandene Teilflächenkanten gelten mit")
        self.chk_kanten.setToolTip("Die Kanten der bisherigen Gliederung bleiben Schnittlinien; abgewählt wird das "
                                   "Flurstück bzw. Gebiet neu gegliedert")
        self.chk_kanten.toggled.connect(lambda _c: self.teile_laden())
        self.chk_grenzen = QCheckBox("Flurstücksgrenzen teilen mit")
        self.chk_grenzen.setToolTip("Auch an den Grenzen zwischen den gewählten Flurstücken teilen; abgewählt reicht "
                                    "ein Teil – und sein Pachtlos – über mehrere Flurstücke")
        self.chk_grenzen.setVisible(self.gebiet)
        self.chk_grenzen.toggled.connect(lambda _c: self.teile_laden())
        self.chk_einrasten = QCheckBox("Einrasten")
        self.chk_einrasten.setChecked(True)
        self.chk_einrasten.setToolTip("An Flurstücks-, Teilflächen- und Pachtflächengrenzen einrasten")
        zeile.addWidget(self.btn_zeichnen)
        zeile.addWidget(self.btn_verwerfen)
        zeile.addWidget(self.chk_kanten)
        zeile.addWidget(self.chk_grenzen)
        zeile.addWidget(self.chk_einrasten)
        zeile.addStretch(1)
        self.lbl_linien = QLabel()
        zeile.addWidget(self.lbl_linien)
        zl.addLayout(zeile)
        lay.addWidget(grp_z)

        grp_t = QGroupBox("Teile zuordnen – jedes Teil gehört genau einem Los oder ist unverpachtet")
        tl = QVBoxLayout(grp_t)
        self.tbl_teile = QTableWidget(0, 6)
        self.tbl_teile.setHorizontalHeaderLabels(["Teil", "Fläche", "Anteil", "Bisher", "Zuordnung", "Bezeichnung"])
        self.tbl_teile.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_teile.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_teile.setEditTriggers(QAbstractItemView.NoEditTriggers)
        kopf = self.tbl_teile.horizontalHeader()
        kopf.setSectionResizeMode(QHeaderView.ResizeToContents)
        kopf.setSectionResizeMode(SPALTE_BISHER, QHeaderView.Stretch)
        kopf.setSectionResizeMode(SPALTE_ZIEL, QHeaderView.Stretch)
        self.tbl_teile.setToolTip("Markiertes Teil ist in der Karte blau hervorgehoben · Zuordnung: vorhandenes Los "
                                  "(wird dieses Teil), neues Pachtlos oder unverpachtet")
        self.tbl_teile.itemSelectionChanged.connect(self._teil_markieren)
        tl.addWidget(self.tbl_teile, 1)
        lay.addWidget(grp_t, 1)

        grp_n = QGroupBox("Neue Pachtlose")
        nf = QFormLayout(grp_n)
        self.cb_nutzungsart = QComboBox()
        for n in self.repo.list_nutzungsarten():
            self.cb_nutzungsart.addItem(f"{n['bezeichnung']} ({n['code']})", n)
        self.cb_nutzungsart.currentIndexChanged.connect(self._nutzungsart_geaendert)
        nf.addRow("Nutzungsart:", self.cb_nutzungsart)
        self.sp_preis = QDoubleSpinBox()
        self.sp_preis.setRange(0, 100000)
        self.sp_preis.setDecimals(2)
        self.sp_preis.setSuffix(" €/ha")
        self.lbl_preis = QLabel("Hektarpreis:")
        nf.addRow(self.lbl_preis, self.sp_preis)
        self.lbl_vorschlag = QLabel()
        self.lbl_vorschlag.setStyleSheet("color: #666;")
        nf.addRow("", self.lbl_vorschlag)
        self._nutzungsart_geaendert(0)
        self.nutzung_vorschlagen()
        berechnet = bool(getattr(self.ctx, "pachtzins_berechnet", False))
        self.sp_preis.setVisible(berechnet)
        self.lbl_preis.setVisible(berechnet)
        lay.addWidget(grp_n)

        self.lbl_zusammenfassung = QLabel()
        self.lbl_zusammenfassung.setWordWrap(True)
        lay.addWidget(self.lbl_zusammenfassung)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Aufteilen")
        self.buttons.accepted.connect(self._on_save)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

    def nutzung_vorschlagen(self) -> str | None:
        """Nutzungsart neuer Lose aus ALKIS vorschlagen (größter Anteil des Flurstücks; Issue #165)."""
        try:
            code = NutzungsartService(self.repo.db).vorschlag(gml_ids=self.gml_ids)
        except Exception:  # noqa: BLE001
            code = None
        idx = next((i for i in range(self.cb_nutzungsart.count())
                    if (self.cb_nutzungsart.itemData(i) or {}).get("code") == code), -1) if code else -1
        if idx < 0:
            return None
        self.cb_nutzungsart.setCurrentIndex(idx)
        self.lbl_vorschlag.setText(f"Vorschlag aus ALKIS: {self.cb_nutzungsart.itemData(idx)['bezeichnung']}")
        return code

    def _nutzungsart_geaendert(self, _idx: int):
        n = self.cb_nutzungsart.currentData()
        if n:
            self.sp_preis.setValue(float(n.get("standard_preis_ha") or 0))

    # ------------------------------------------------------------------
    # Laden
    # ------------------------------------------------------------------
    def laden(self):
        self.info = self.dienst.uebersicht(self.gml_id)
        f = self.info["flurstueck"]
        nr = f["flurstueck_nr"]
        self.setWindowTitle(f"{self._wort()} {nr} aufteilen")
        lose = self.info["lose"]
        vertraege = {lo["vertrag_id"] for lo in lose}
        if self.gebiet:
            text = (f"<b>Flurstücke {esc(nr)}</b> ({len(self.gml_ids)} aneinandergrenzende Flurstücke, "
                    f"{_ha(f['flaeche_m2'])}): ")
        else:
            text = f"<b>Flurstück {esc(nr)}</b> (Flur {esc(f['flurnummer'])}, {_ha(f['flaeche_m2'])}): "
        if not lose:
            text += "kein Pachtlos."
        else:
            text += f"{len(lose)} Pachtlos(e) in {len(vertraege)} Vertrag/Verträgen."
        if self.info["doppelt_m2"] >= 1:
            text += (f" <span style='color:#b03a2e;'><b>Doppelt verpachtet: {_ha(self.info['doppelt_m2'])}</b> – "
                     "beim Aufteilen bekommt jedes Teil genau ein Los.</span>")
        self.lbl_kopf.setText(text)
        self.tbl_lose.set_rows(
            [[lo["los_bezeichnung"], lo["vertragsnummer"], lo["paechter_name"], lo["nutzungsart"],
              fmt_num(float(lo["im_flurstueck_m2"]) / 10000, 4), fmt_num(float(lo["anteil_prozent"]), 1),
              (("ganzes Gebiet" if self.gebiet else "ganzes Flurstück") if lo["ganz"] else
               ("Teil des Gebiets" if self.gebiet else "Teilfläche"))
              + (" + andere Flurstücke" if lo["andere_flurstuecke"] else "")]
             for lo in lose],
            payloads=lose,
        )
        ueber = self.info["ueberlagernd"]
        self.lbl_ueberlagernd.setVisible(bool(ueber))
        if ueber:
            self.lbl_ueberlagernd.setText(
                "Überlagernde Nutzung (bleibt unberührt): "
                + ", ".join(f"{lo['los_bezeichnung']} – Vertrag {lo['vertragsnummer']} ({lo['nutzungsart']})" for lo in ueber))
        gegliedert = bool(self.info["teilflaechen"]) or (self.gebiet and bool(lose))
        self._kanten_cache.clear()
        self.chk_kanten.blockSignals(True)
        self.chk_kanten.setChecked(gegliedert)
        self.chk_kanten.setEnabled(gegliedert)
        self.chk_kanten.blockSignals(False)
        self.teile_laden()

    def flurstueck_geometrie(self) -> QgsGeometry:
        return QgsGeometry.fromWkt(self.info["flurstueck"]["wkt"])

    def linien_wkt(self) -> list[str]:
        kanten = self._kanten_aktiv()
        return [g.asWkt() for g in tg.linien_einrasten(self.flurstueck_geometrie(), self.linien, kanten)]

    def _wort(self) -> str:
        return "Flurstücke" if self.gebiet else "Flurstück"

    def _kanten(self) -> list[QgsGeometry]:
        """Flächen, deren Ränder als Kanten gelten (Vorschau beim Zeichnen, Einrasten): beim einzelnen Flurstück die
        Teilflächen, beim Gebiet die Teile ohne neue Linien (Lose, unverpachtete Flächen, ggf. Flurstücke)."""
        if not self.gebiet:
            return [QgsGeometry.fromWkt(t["wkt"]) for t in self.info.get("teilflaechen", [])]
        schluessel = (self.chk_kanten.isChecked(), self.chk_grenzen.isChecked())
        if schluessel not in self._kanten_cache:
            try:
                teile = self.dienst.teile_bilden(self.gml_ids, [], mit_gliederung=schluessel[0],
                                                 flurstuecksgrenzen=schluessel[1])
            except ValueError:
                teile = []
            self._kanten_cache[schluessel] = [QgsGeometry.fromWkt(t["wkt"]) for t in teile] if len(teile) > 1 else []
        return self._kanten_cache[schluessel]

    def _kanten_aktiv(self) -> list[QgsGeometry]:
        if self.gebiet:
            return self._kanten() if (self.chk_kanten.isChecked() or self.chk_grenzen.isChecked()) else []
        return self._kanten() if self.chk_kanten.isChecked() else []

    def teile_laden(self):
        """Teile aus Linien und Gliederung in der Datenbank bilden (maßgeblich für das Speichern)."""
        try:
            self.teile = self.dienst.teile_bilden(self.gml_id, self.linien_wkt(), mit_gliederung=self.chk_kanten.isChecked(),
                                                  flurstuecksgrenzen=self.gebiet and self.chk_grenzen.isChecked())
        except ValueError as exc:
            self.teile = []
            self.lbl_zusammenfassung.setText(f"<span style='color:#b03a2e;'>{esc(exc)}</span>")
        self.lbl_linien.setText(f"{len(self.linien)} Linie(n) · {len(self.teile)} Teil(e)")
        self.btn_verwerfen.setEnabled(bool(self.linien))
        self._teile_anzeigen()

    # ------------------------------------------------------------------
    # Zeichnen
    # ------------------------------------------------------------------
    def start_zeichnen(self):
        if not self.iface or not self.iface.mapCanvas():
            return
        kanten = self._kanten_aktiv()
        self._markierung_entfernen()
        self.sitzung.starten(self.flurstueck_geometrie(), self.linien, self._on_linien_fertig,
                             einrasten=self.chk_einrasten.isChecked(), kanten=kanten)

    def _on_linien_fertig(self, linien: list[list[QgsPointXY]]):
        self.linien = linien
        self.teile_laden()

    def linien_verwerfen(self):
        self.linien = []
        self.teile_laden()

    # ------------------------------------------------------------------
    # Zuordnung
    # ------------------------------------------------------------------
    def _vertragsliste(self) -> list[dict]:
        if self._vertraege is None:
            alle = [v for v in self.repo.list_vertraege() if v.get("ist_aktuelle_version", True)]
            vorgabe = (self.vertrag_vorgabe or {}).get("id")
            self._vertraege = sorted(alle, key=lambda v: v["id"] != vorgabe)  # sonst wie in den Stammdaten
        return self._vertraege

    def _optionen(self) -> list[tuple[str, tuple | None]]:
        """(Text, (ziel, id)): vorhandene Lose, unverpachtet, neues Pachtlos je Vertrag."""
        optionen: list[tuple[str, tuple | None]] = [("– bitte wählen –", None)]
        for lo in self.info["lose"]:
            optionen.append((f"{lo['los_bezeichnung']} – Vertrag {lo['vertragsnummer']} ({lo['paechter_name']})",
                             (gl.LOS, lo["id"])))
        optionen.append(("unverpachtet", (gl.NICHT_VERPACHTET, None)))
        for v in self._vertragsliste():
            optionen.append((f"neues Pachtlos in Vertrag {v['auswahl_text']}",
                             (gl.NEUES_LOS, v["id"])))
        return optionen

    def _teile_anzeigen(self):
        optionen = self._optionen()
        self.tbl_teile.blockSignals(True)
        # alte Zellen-Widgets sofort entfernen (deleteLater greift ohne laufende Ereignisschleife nicht, z. B. im Bild)
        for r in range(self.tbl_teile.rowCount()):
            for c in (SPALTE_ZIEL, SPALTE_NAME):
                w = self.tbl_teile.cellWidget(r, c)
                if w is not None:
                    self.tbl_teile.removeCellWidget(r, c)
                    w.hide()
                    w.setParent(None)
        self.tbl_teile.setRowCount(0)
        self.tbl_teile.setRowCount(len(self.teile))
        for i, teil in enumerate(self.teile):
            self.tbl_teile.setItem(i, SPALTE_TEIL, QTableWidgetItem(f"Teil {teil['nr']}"))
            for spalte, text in ((SPALTE_FLAECHE, _ha(teil["flaeche_m2"])), (SPALTE_ANTEIL, f"{fmt_num(teil['anteil_prozent'], 1)} %")):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl_teile.setItem(i, spalte, item)
            bisher = ", ".join(f"{lo['los_bezeichnung']} ({lo['vertragsnummer']}) {fmt_num(lo['anteil_prozent'], 0)} %"
                               for lo in teil["lose"]) or "unverpachtet"
            item = QTableWidgetItem(bisher)
            item.setToolTip(bisher)
            if len([lo for lo in teil["lose"] if lo["anteil_prozent"] >= 1]) > 1:
                item.setForeground(QColor(176, 58, 46))
            self.tbl_teile.setItem(i, SPALTE_BISHER, item)
            cb = QComboBox()
            for text, daten in optionen:
                cb.addItem(text, daten)
            vs = teil.get("vorschlag")
            if vs:
                ziel = (vs["ziel"], vs.get("los_id"))
                cb.setCurrentIndex(next((k for k, (_, d) in enumerate(optionen) if d == ziel), 0))
            cb.currentIndexChanged.connect(lambda _k, zeile=i: self._zuordnung_geaendert(zeile))
            self.tbl_teile.setCellWidget(i, SPALTE_ZIEL, cb)
            name = QLineEdit()
            name.setPlaceholderText("Los- bzw. Teilflächen-Bezeichnung (leer: automatisch)")
            if vs and vs.get("bezeichnung"):
                name.setText(vs["bezeichnung"])
            self.tbl_teile.setCellWidget(i, SPALTE_NAME, name)
        self.tbl_teile.blockSignals(False)
        if self.teile:
            self.tbl_teile.selectRow(0)
        self._zusammenfassung()

    def _zuordnung_geaendert(self, zeile: int):
        """Ein Los = ein Teil: dasselbe Los in einer anderen Zeile wird dort zurückgesetzt."""
        daten = self.tbl_teile.cellWidget(zeile, SPALTE_ZIEL).currentData()
        if daten and daten[0] == gl.LOS:
            for r in range(self.tbl_teile.rowCount()):
                cb = self.tbl_teile.cellWidget(r, SPALTE_ZIEL)
                if r != zeile and cb.currentData() == daten:
                    cb.blockSignals(True)
                    cb.setCurrentIndex(0)
                    cb.blockSignals(False)
        self._zusammenfassung()

    def teil_zuordnen(self, zeile: int, ziel: str, kennung: int | None = None, bezeichnung: str | None = None):
        """Zuordnung setzen (wie in der Tabelle; auch für Tests): kennung = Los-ID (LOS) bzw. Vertrags-ID (NEUES_LOS)."""
        cb = self.tbl_teile.cellWidget(zeile, SPALTE_ZIEL)
        gesucht = (ziel, kennung if ziel != gl.NICHT_VERPACHTET else None)
        for k in range(cb.count()):
            if cb.itemData(k) == gesucht:
                cb.setCurrentIndex(k)
                break
        else:
            raise ValueError(f"Zuordnung {gesucht} nicht möglich")
        if bezeichnung is not None:
            self.tbl_teile.cellWidget(zeile, SPALTE_NAME).setText(bezeichnung)

    def teile_zuordnung(self) -> list[dict]:
        """Teile mit Zuordnung für GliederungService.aufteilen(); ValueError, wenn eine Zuordnung fehlt."""
        ergebnis = []
        for i, teil in enumerate(self.teile):
            daten = self.tbl_teile.cellWidget(i, SPALTE_ZIEL).currentData()
            if not daten:
                raise ValueError(f"Teil {teil['nr']}: bitte eine Zuordnung wählen.")
            ziel, kennung = daten
            name = self.tbl_teile.cellWidget(i, SPALTE_NAME).text().strip()
            eintrag = {"wkt": teil["wkt"], "flaeche_m2": teil["flaeche_m2"], "ziel": ziel, "bezeichnung": name}
            if ziel == gl.LOS:
                eintrag["los_id"] = kennung
            elif ziel == gl.NEUES_LOS:
                eintrag["vertrag_id"] = kennung
                if not name:
                    eintrag["bezeichnung"] = (f"Los Flst. {self.info['flurstueck']['flurstueck_nr']} – "
                                              f"Teil {teil['nr']}")[:100]
            ergebnis.append(eintrag)
        return ergebnis

    def _zusammenfassung(self):
        if not self.teile:
            return
        try:
            teile = self.teile_zuordnung()
            vorschau = self.dienst.aufteilen_vorschau(self.gml_id, teile)
        except ValueError as exc:
            self.lbl_zusammenfassung.setText(f"<span style='color:#7f6000;'>{esc(exc)}</span>")
            return
        zeilen = []
        for v in vorschau["vertraege"]:
            lose = "; ".join(
                f"{esc(lo['los_bezeichnung'])} "
                + {"bleibt": "bleibt", "geaendert": f"{_ha(lo['vorher_m2'])} → {_ha(lo['nachher_m2'])}",
                   "neu": f"neu {_ha(lo['nachher_m2'])}", "leer": "<b>geht leer aus</b>"}[lo["art"]]
                for lo in v["lose"])
            zeilen.append(f"• Vertrag {esc(v['vertragsnummer'])} ({esc(v['paechter_name'])}): {_ha(v['vorher_m2'])} → "
                          f"<b>{_ha(v['nachher_m2'])}</b> – {lose}")
        if vorschau["unverpachtet_m2"]:
            zeilen.append(f"• unverpachtet: {_ha(vorschau['unverpachtet_m2'])}")
        if vorschau["leere_lose"]:
            aktion = self._leere_lose_aktion()
            zeilen.append(f"Leer ausgehende Lose werden <b>{'gelöscht' if aktion == gl.LEERE_LOSE_LOESCHEN else 'beendet'}</b> "
                          "(Stammdaten → Pachtflächen).")
        if vorschau.get("vertraege_ohne_pachtflaeche"):
            zeilen.append(f"<span style='color:#b00000;'>{_warnung_ohne_pachtflaeche(vorschau)}</span>")
        self.lbl_zusammenfassung.setText("<br>".join(zeilen))
        self._vorschau = vorschau

    def _leere_lose_aktion(self) -> str:
        sd = getattr(self.ctx, "stammdaten", None)
        try:
            return sd.leere_lose_aktion() if sd else gl.LEERE_LOSE_BEENDEN
        except Exception:  # noqa: BLE001
            return gl.LEERE_LOSE_BEENDEN

    # ------------------------------------------------------------------
    # Karte
    # ------------------------------------------------------------------
    def _teil_markieren(self):
        self._markierung_entfernen()
        zeilen = self.tbl_teile.selectionModel().selectedRows() if self.tbl_teile.selectionModel() else []
        if not zeilen or not self.iface or not self.iface.mapCanvas() or zeilen[0].row() >= len(self.teile):
            return
        self._markierung = QgsRubberBand(self.iface.mapCanvas(), QgsWkbTypes.PolygonGeometry)
        self._markierung.setToGeometry(QgsGeometry.fromWkt(self.teile[zeilen[0].row()]["wkt"]), None)
        self._markierung.setFillColor(FARBE_MARKIERT)
        self._markierung.setStrokeColor(QColor(0, 90, 200))
        self._markierung.setWidth(2)

    def _markierung_entfernen(self):
        if self._markierung is not None:
            canvas = self.iface.mapCanvas() if self.iface else None
            self._markierung.reset(QgsWkbTypes.PolygonGeometry)
            if canvas:
                canvas.scene().removeItem(self._markierung)
            self._markierung = None

    def done(self, result):
        if self.sitzung.aktiv:
            self.sitzung.ansicht_aufraeumen()
        self._markierung_entfernen()
        super().done(result)

    # ------------------------------------------------------------------
    # Speichern
    # ------------------------------------------------------------------
    def _on_save(self):
        if len(self.teile) < 2 and not self.linien:
            QMessageBox.information(self, f"{self._wort()} aufteilen",
                                    "Bitte zuerst Schnittlinien zeichnen – oder die Zuordnung der vorhandenen Teile ändern.")
            if len(self.teile) < 2:
                return
        try:
            teile = self.teile_zuordnung()
            vorschau = self.dienst.aufteilen_vorschau(self.gml_id, teile)
        except ValueError as exc:
            QMessageBox.warning(self, "Flurstück aufteilen", str(exc))
            return
        aktion = self._leere_lose_aktion()
        zeilen = []
        for v in vorschau["vertraege"]:
            for lo in v["lose"]:
                if lo["art"] == "geaendert":
                    zeilen.append(f"• {esc(lo['los_bezeichnung'])} (Vertrag {esc(v['vertragsnummer'])}): {_ha(lo['vorher_m2'])} → "
                                  f"<b>{_ha(lo['nachher_m2'])}</b>")
                elif lo["art"] == "neu":
                    zeilen.append(f"• {esc(lo['los_bezeichnung'])} (Vertrag {esc(v['vertragsnummer'])}): <b>neu</b>, {_ha(lo['nachher_m2'])}")
                elif lo["art"] == "leer":
                    zeilen.append(f"• {esc(lo['los_bezeichnung'])} (Vertrag {esc(v['vertragsnummer'])}): "
                                  f"<b>wird {'gelöscht' if aktion == gl.LEERE_LOSE_LOESCHEN else 'beendet'}</b>")
        text = (f"{self._wort()} {esc(self.info['flurstueck']['flurstueck_nr'])} "
                f"{'werden' if self.gebiet else 'wird'} in {len(teile)} Teile aufgeteilt:<br>" + "<br>".join(zeilen))
        if vorschau.get("vertraege_ohne_pachtflaeche"):
            # Warnung mit „Nein“ als Vorgabe: ohne aktive Pachtfläche z. B. kein Lageplan mehr
            text += f"<br><br><b style='color:#b00000;'>{_warnung_ohne_pachtflaeche(vorschau)}</b>"
            antwort = QMessageBox.warning(self, f"{self._wort()} aufteilen",
                                          text + "<br><br>Alle Änderungen stehen im Revisions-Log der Verträge. "
                                                 "Trotzdem fortfahren?",
                                          QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        else:
            antwort = QMessageBox.question(self, f"{self._wort()} aufteilen",
                                           text + "<br><br>Alle Änderungen stehen im Revisions-Log der Verträge. "
                                                  "Fortfahren?")
        if antwort != QMessageBox.Yes:
            return
        betroffen = [v for v in vorschau["vertraege"] if abs(v["nachher_m2"] - v["vorher_m2"]) >= 0.5]
        pacht_neu = jahrespacht_abfragen(self, betroffen, bool(getattr(self.ctx, "pachtzins_berechnet", False)),
                                         "Die Pachtfläche ändert sich durch das Aufteilen "
                                         f"{'der Flurstücke' if self.gebiet else 'des Flurstücks'}.") if betroffen else {}
        nutzung = self.cb_nutzungsart.currentData() or {}
        try:
            self.ergebnis = self.dienst.aufteilen(
                self.gml_id, teile,
                {"nutzungsart_code": nutzung.get("code") or "ACKER", "preis_pro_einheit_eur": self.sp_preis.value()},
                leere_lose=aktion, bearbeiter=getpass.getuser(),
                grund=f"{self._wort()} {self.info['flurstueck']['flurstueck_nr']} aufgeteilt", pacht_neu=pacht_neu,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Flurstück aufteilen", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Fehler beim Aufteilen", str(exc))
            return
        self.geaendert = True
        if self.layer_manager:
            self.layer_manager.refresh_all_layers()
        self.accept()
