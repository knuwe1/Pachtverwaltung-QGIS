# -*- coding: utf-8 -*-
"""
Fenster „Statistik“ (Issue #202): links die Auswertungen nach Gruppen, rechts der Überblick (Kennzahlen als Kacheln
mit Änderung seit dem letzten Stichtag und vier Diagramme) bzw. die gewählte Auswertung mit Diagramm, Tabelle,
Summenzeile und Export (Excel, CSV, Diagramm als Bild). Unter dem Baum lassen sich eigene Auswertungen anlegen, bearbeiten und löschen. „Bericht (PDF) …“ fasst Überblick und gewählte Auswertungen
zusammen; „Stichtag speichern“ hält die Kennzahlen von heute für den Verlauf fest.
Unter „Karte“ stehen die thematischen Layer (Teil 3): Legende mit Flächen je Klasse, „In Karte anzeigen“, Export als
GeoPackage. Nicht modal – bleibt neben der Karte offen.
"""

from datetime import date, datetime
from pathlib import Path

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pachtkern import statistik as st
from pachtkern import statistik_eigene as se
from pachtkern import statistik_export as sx
from ..core.richtext import esc
from ..core import statistik_karte as sk
from .diagramm import Diagramm
from .hilfe_fenster import hilfe_einbauen
from . import statistik_bericht as sb
from .statistik_eigene_dialog import EigeneAuswertungDialog

UEBERBLICK = "__ueberblick__"
#: Vorsatz der Codes der Kartenthemen im Baum
KARTE = "karte:"
#: Diagramme im Überblick (Codes eingebauter Auswertungen)
UEBERBLICK_DIAGRAMME = ["flaeche_nutzungsart", "pacht_nutzungsart", "vertraege_ende_jahr", "paechter_flaeche"]
ROLLE_CODE = Qt.UserRole + 1
NUMERISCH = (st.ZAHL, st.HA, st.EURO, st.EURO_HA, st.PROZENT)


class _Zelle(QTableWidgetItem):
    """Tabellenzelle, die nach dem Wert sortiert (Zahlen numerisch), nicht nach dem Text."""

    def __init__(self, text: str, wert):
        super().__init__(text)
        self.wert = wert

    def __lt__(self, other):
        a, b = self.wert, getattr(other, "wert", None)
        if a is None or b is None:
            return b is not None if a is None else False
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


class Kachel(QFrame):
    """Eine Kennzahl: Titel klein, Wert groß; Warnwerte farbig."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet("Kachel { background: #ffffff; border: 1px solid #cfd8dc; border-radius: 4px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 8)
        lay.setSpacing(2)
        self.lbl_titel = QLabel()
        self.lbl_titel.setStyleSheet("color: #546e7a;")
        self.lbl_wert = QLabel()
        f = QFont(self.lbl_wert.font())
        f.setPointSizeF(f.pointSizeF() * 1.6)
        f.setBold(True)
        self.lbl_wert.setFont(f)
        self.lbl_aenderung = QLabel()
        self.lbl_aenderung.setStyleSheet("color: #78909c;")
        klein = QFont(self.lbl_aenderung.font())
        klein.setPointSizeF(klein.pointSizeF() * 0.85)
        self.lbl_aenderung.setFont(klein)
        lay.addWidget(self.lbl_titel)
        lay.addWidget(self.lbl_wert)
        lay.addWidget(self.lbl_aenderung)

    def setzen(self, k: dict, vergleich=None):
        """`vergleich`: (Stichtag, {Code: Wert}) – zeigt die Änderung seit diesem Stichtag."""
        self.lbl_titel.setText(k["titel"])
        self.lbl_wert.setText(k["text"])
        self.lbl_wert.setStyleSheet("color: #b03a2e;" if k.get("warnung") else "color: #1b5e20;")
        tag, alt = vergleich or (None, {})
        text = st.aenderung_text(k, alt.get(k["code"])) if tag else ""
        self.lbl_aenderung.setText(f"{text} seit {tag:%d.%m.%Y}" if text else "")
        self.setToolTip(k.get("hinweis") or "")


class StatistikFenster(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: st.StatistikService = ctx.statistik
        self.karte: sk.StatistikKarteService = ctx.statistik_karte
        self.thema: sk.Kartenthema | None = None
        self.legende: list[dict] = []
        self.ergebnis: st.Ergebnis | None = None
        self.kennzahlen: list[dict] = []
        self._eigene: list[st.Auswertung] = []
        self.vergleich = None
        self.setWindowTitle("Statistik")
        self.setModal(False)
        self.resize(1240, 800)

        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        self.baum = QTreeWidget()
        self.baum.setHeaderHidden(True)
        self.baum.setMinimumWidth(250)
        self.baum.currentItemChanged.connect(lambda _a, _b: self._auswahl())
        links = QWidget()
        ll = QVBoxLayout(links)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.baum, 1)
        zeile = QHBoxLayout()
        self.btn_neu = QPushButton("Neu …")
        self.btn_neu.setToolTip("Eigene Auswertung anlegen (Baukasten oder SQL)")
        self.btn_neu.clicked.connect(lambda _c=False: self.eigene_neu())
        self.btn_bearbeiten = QPushButton("Bearbeiten …")
        self.btn_bearbeiten.clicked.connect(lambda _c=False: self.eigene_bearbeiten())
        self.btn_loeschen = QPushButton("Löschen")
        self.btn_loeschen.clicked.connect(lambda _c=False: self.eigene_loeschen())
        for b in (self.btn_neu, self.btn_bearbeiten, self.btn_loeschen):
            b.setAutoDefault(False)
            zeile.addWidget(b)
        ll.addLayout(zeile)
        split.addWidget(links)
        self.seiten = QStackedWidget()
        self.seiten.addWidget(self._seite_ueberblick())
        self.seiten.addWidget(self._seite_auswertung())
        self.seiten.addWidget(self._seite_karte())
        split.addWidget(self.seiten)
        split.setStretchFactor(1, 1)
        split.setSizes([300, 900])
        lay.addWidget(split, 1)

        unten = QHBoxLayout()
        self.lbl_stand = QLabel()
        self.lbl_stand.setStyleSheet("color: #666;")
        unten.addWidget(self.lbl_stand, 1)
        self.btn_bericht = QPushButton("Bericht (PDF) …")
        self.btn_bericht.setToolTip("Überblick und ausgewählte Auswertungen mit Diagrammen als PDF speichern")
        self.btn_bericht.clicked.connect(lambda _c=False: self.bericht())
        unten.addWidget(self.btn_bericht)
        self.btn_aktualisieren = QPushButton("Aktualisieren")
        self.btn_aktualisieren.setToolTip("Zahlen neu aus der Datenbank lesen")
        self.btn_aktualisieren.clicked.connect(lambda _c=False: self.aktualisieren())
        unten.addWidget(self.btn_aktualisieren)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.button(QDialogButtonBox.Close).setText("Schließen")
        self.buttons.rejected.connect(self.close)
        unten.addWidget(self.buttons)
        lay.addLayout(unten)
        hilfe_einbauen(self, "statistik")
        self._baum_fuellen()

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------
    def _seite_ueberblick(self) -> QWidget:
        rollen = QScrollArea()
        rollen.setWidgetResizable(True)
        rollen.setFrameShape(QFrame.NoFrame)
        w = QWidget()
        lay = QVBoxLayout(w)
        kopf = QHBoxLayout()
        kopf.addWidget(QLabel("<h3 style='margin:0'>Überblick</h3>"), 1)
        self.btn_stichtag = QPushButton("Stichtag speichern")
        self.btn_stichtag.setToolTip("Die Kennzahlen von heute für den Verlauf festhalten (geschieht sonst einmal im "
                                     "Monat von selbst)")
        self.btn_stichtag.clicked.connect(lambda _c=False: self.stichtag_speichern())
        kopf.addWidget(self.btn_stichtag)
        lay.addLayout(kopf)
        self.kacheln_lay = QGridLayout()
        self.kacheln_lay.setSpacing(8)
        self.kacheln: dict[str, Kachel] = {}
        for i, k in enumerate(st.KENNZAHLEN):
            kachel = Kachel()
            self.kacheln[k.code] = kachel
            self.kacheln_lay.addWidget(kachel, i // 4, i % 4)
        lay.addLayout(self.kacheln_lay)
        raster = QGridLayout()
        raster.setSpacing(8)
        self.ueberblick_diagramme: dict[str, Diagramm] = {}
        for i, code in enumerate(UEBERBLICK_DIAGRAMME):
            d = Diagramm()
            d.setMinimumHeight(250)
            d.setCursor(Qt.PointingHandCursor)
            d.setToolTip("Klick öffnet die Auswertung")
            d.mouseReleaseEvent = lambda _e, c=code: self.zeige(c)
            self.ueberblick_diagramme[code] = d
            rahmen = QFrame()
            rahmen.setFrameShape(QFrame.StyledPanel)
            rahmen.setStyleSheet("QFrame { background: #ffffff; border: 1px solid #cfd8dc; border-radius: 4px; }")
            rl = QVBoxLayout(rahmen)
            rl.setContentsMargins(2, 2, 2, 2)
            rl.addWidget(d)
            raster.addWidget(rahmen, i // 2, i % 2)
        lay.addLayout(raster, 1)
        rollen.setWidget(w)
        return rollen

    def _seite_auswertung(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.lbl_titel = QLabel()
        self.lbl_beschreibung = QLabel()
        self.lbl_beschreibung.setTextFormat(Qt.PlainText)  # eigene Auswertungen (#449)
        self.lbl_beschreibung.setWordWrap(True)
        self.lbl_beschreibung.setStyleSheet("color: #444;")
        lay.addWidget(self.lbl_titel)
        lay.addWidget(self.lbl_beschreibung)

        zeile = QHBoxLayout()
        zeile.addWidget(QLabel("Diagramm:"))
        self.cb_diagramm = QComboBox()
        for code in (st.BALKEN, st.BALKEN_QUER, st.KREIS, st.LINIE, st.OHNE):
            self.cb_diagramm.addItem(st.DIAGRAMM_TEXT[code], code)
        self.cb_diagramm.activated.connect(lambda _i: self._diagramm_zeigen())
        zeile.addWidget(self.cb_diagramm)
        zeile.addWidget(QLabel("Wert:"))
        self.cb_wert = QComboBox()
        self.cb_wert.setToolTip("Welche Spalte das Diagramm zeigt")
        self.cb_wert.activated.connect(lambda _i: self._diagramm_zeigen())
        zeile.addWidget(self.cb_wert)
        zeile.addStretch(1)
        self.btn_xlsx = QPushButton("Excel …")
        self.btn_xlsx.setToolTip("Tabelle als Excel-Datei (.xlsx) speichern")
        self.btn_xlsx.clicked.connect(lambda _c=False: self.exportieren("xlsx"))
        self.btn_csv = QPushButton("CSV …")
        self.btn_csv.setToolTip("Tabelle als CSV-Datei (Semikolon, für Excel) speichern")
        self.btn_csv.clicked.connect(lambda _c=False: self.exportieren("csv"))
        self.btn_bild = QPushButton("Bild …")
        self.btn_bild.setToolTip("Diagramm als Bild (PNG) oder Vektorgrafik (SVG) speichern")
        self.btn_bild.clicked.connect(lambda _c=False: self.bild_speichern())
        zeile.addWidget(self.btn_xlsx)
        zeile.addWidget(self.btn_csv)
        zeile.addWidget(self.btn_bild)
        lay.addLayout(zeile)

        split = QSplitter(Qt.Vertical)
        self.diagramm = Diagramm()
        split.addWidget(self.diagramm)
        self.tbl = QTableWidget()
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSortingEnabled(True)
        split.addWidget(self.tbl)
        split.setSizes([330, 300])
        lay.addWidget(split, 1)
        self.lbl_summe = QLabel()
        self.lbl_summe.setWordWrap(True)
        lay.addWidget(self.lbl_summe)
        return w

    def _seite_karte(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.lbl_karte_titel = QLabel()
        self.lbl_karte_beschreibung = QLabel()
        self.lbl_karte_beschreibung.setTextFormat(Qt.PlainText)
        self.lbl_karte_beschreibung.setWordWrap(True)
        self.lbl_karte_beschreibung.setStyleSheet("color: #444;")
        lay.addWidget(self.lbl_karte_titel)
        lay.addWidget(self.lbl_karte_beschreibung)

        self.w_eigentuemer = QWidget()
        zeile = QHBoxLayout(self.w_eigentuemer)
        zeile.setContentsMargins(0, 0, 0, 0)
        zeile.addWidget(QLabel("Eigentümer laut ALKIS:"))
        self.cb_eigentuemer = QComboBox()
        self.cb_eigentuemer.setEditable(True)
        self.cb_eigentuemer.setToolTip("Name, unter dem die Kommune in ALKIS als Eigentümer geführt wird – ein Teil des "
                                       "Namens genügt, mehrere Schreibweisen mit Semikolon trennen. Die Liste zeigt die "
                                       "häufigsten Eigentümer.")
        zeile.addWidget(self.cb_eigentuemer, 1)
        self.btn_eigentuemer = QPushButton("Übernehmen")
        self.btn_eigentuemer.clicked.connect(lambda _c=False: self.eigentuemer_uebernehmen())
        zeile.addWidget(self.btn_eigentuemer)
        lay.addWidget(self.w_eigentuemer)

        split = QSplitter(Qt.Vertical)
        self.karte_diagramm = Diagramm()
        split.addWidget(self.karte_diagramm)
        self.tbl_legende = QTableWidget(0, 5)
        self.tbl_legende.setHorizontalHeaderLabels(["", "Klasse", "Flächen", "Fläche", "Anteil"])
        self.tbl_legende.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_legende.setSelectionMode(QAbstractItemView.NoSelection)
        self.tbl_legende.verticalHeader().setVisible(False)
        split.addWidget(self.tbl_legende)
        split.setSizes([300, 260])
        lay.addWidget(split, 1)
        self.lbl_karte_hinweis = QLabel()
        self.lbl_karte_hinweis.setWordWrap(True)
        lay.addWidget(self.lbl_karte_hinweis)

        zeile = QHBoxLayout()
        self.btn_karte_zeigen = QPushButton("In Karte anzeigen")
        self.btn_karte_zeigen.setToolTip("Thema als Layer in die Gruppe „Statistik“ legen (immer aktueller Stand)")
        self.btn_karte_zeigen.clicked.connect(lambda _c=False: self.karte_zeigen())
        self.btn_karte_entfernen = QPushButton("Aus Karte entfernen")
        self.btn_karte_entfernen.clicked.connect(lambda _c=False: self.karte_entfernen())
        self.btn_karte_gpkg = QPushButton("GeoPackage …")
        self.btn_karte_gpkg.setToolTip("Dieses Thema mit seiner Darstellung als GeoPackage speichern")
        self.btn_karte_gpkg.clicked.connect(lambda _c=False: self.karte_exportieren())
        self.btn_karte_gpkg_alle = QPushButton("Alle Themen als GeoPackage …")
        self.btn_karte_gpkg_alle.clicked.connect(lambda _c=False: self.karte_exportieren(alle=True))
        for b in (self.btn_karte_zeigen, self.btn_karte_entfernen):
            zeile.addWidget(b)
        zeile.addStretch(1)
        for b in (self.btn_karte_gpkg, self.btn_karte_gpkg_alle):
            zeile.addWidget(b)
        lay.addLayout(zeile)
        return w

    def auswertungen(self) -> list[st.Auswertung]:
        """Alle wählbaren Auswertungen: die eingebauten und die eigenen (Gruppe „Eigene Auswertungen“)."""
        return list(st.AUSWERTUNGEN) + self._eigene

    def _baum_fuellen(self, waehlen: str | None = None):
        try:
            self._eigene = self.dienst.eigene()
        except Exception:  # noqa: BLE001 – ohne Tabelle (Datenbank-Update steht aus) nur die eingebauten
            self._eigene = []
        self.baum.blockSignals(True)
        self.baum.clear()
        ueber = QTreeWidgetItem(self.baum, ["Überblick"])
        ueber.setData(0, ROLLE_CODE, UEBERBLICK)
        fett = QFont(ueber.font(0))
        fett.setBold(True)
        ueber.setFont(0, fett)
        for gruppe, liste in st.nach_gruppen(self.auswertungen()):
            g = QTreeWidgetItem(self.baum, [gruppe])
            g.setFlags(Qt.ItemIsEnabled)
            g.setFont(0, fett)
            for a in liste:
                it = QTreeWidgetItem(g, [a.titel])
                it.setData(0, ROLLE_CODE, a.code)
                it.setToolTip(0, a.beschreibung)
        g = QTreeWidgetItem(self.baum, ["Karte"])
        g.setFlags(Qt.ItemIsEnabled)
        g.setFont(0, fett)
        for t in sk.THEMEN:
            it = QTreeWidgetItem(g, [t.titel])
            it.setData(0, ROLLE_CODE, KARTE + t.code)
            it.setToolTip(0, t.beschreibung)
        self.baum.expandAll()
        self.baum.blockSignals(False)
        if not (waehlen and self.zeige(waehlen)):
            self.baum.setCurrentItem(ueber)

    # ------------------------------------------------------------------
    # Anzeigen
    # ------------------------------------------------------------------
    def aktueller_code(self) -> str:
        it = self.baum.currentItem()
        return (it.data(0, ROLLE_CODE) if it else None) or UEBERBLICK

    def zeige(self, code: str) -> bool:
        """Auswertung (bzw. UEBERBLICK) im Baum wählen und anzeigen."""
        treffer = [it for it in self.baum.findItems("*", Qt.MatchWildcard | Qt.MatchRecursive)
                   if it.data(0, ROLLE_CODE) == code]
        if not treffer:
            return False
        if self.baum.currentItem() is treffer[0]:
            self._auswahl()
        else:
            self.baum.setCurrentItem(treffer[0])
        return True

    def aktualisieren(self):
        self._auswahl()

    def _auswahl(self):
        code = self.aktueller_code()
        eigen = code.startswith(se.CODE_PRAEFIX)
        self.btn_bearbeiten.setEnabled(eigen)
        self.btn_loeschen.setEnabled(eigen)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if code == UEBERBLICK:
                self._ueberblick_laden()
                self.seiten.setCurrentIndex(0)
            elif code.startswith(KARTE):
                self._karte_laden(sk.thema(code[len(KARTE):]))
                self.seiten.setCurrentIndex(2)
            else:
                self._auswertung_laden(next(a for a in self.auswertungen() if a.code == code))
                self.seiten.setCurrentIndex(1)
        except Exception as exc:  # noqa: BLE001 – Fehler einer Abfrage anzeigen, Fenster bleibt bedienbar
            self.lbl_stand.setText(f"<span style='color:#b03a2e;'>Die Auswertung ließ sich nicht berechnen: {esc(exc)}</span>")
        finally:
            QApplication.restoreOverrideCursor()

    def _ueberblick_laden(self):
        self.kennzahlen = self.dienst.kennzahlen()
        try:
            self.vergleich = self.dienst.vergleich()
        except Exception:  # noqa: BLE001 – ohne Stichtagstabelle (Datenbank-Update steht aus) nur die Zahlen
            self.vergleich = None
        for k in self.kennzahlen:
            self.kacheln[k["code"]].setzen(k, self.vergleich)
        stand = None
        for code, d in self.ueberblick_diagramme.items():
            e = self.dienst.ausfuehren(code)
            labels, reihen = e.diagramm_daten()
            a = e.auswertung
            d.setzen(a.diagramm, labels, reihen, a.spalte(a.y[0]).typ, a.titel)
            stand = e.stand
        self.ergebnis = None
        self.lbl_stand.setText(f"Stand: {stand:%d.%m.%Y %H:%M}" if stand else "")

    def _auswertung_laden(self, a: st.Auswertung):
        e = self.ergebnis = self.dienst.ausfuehren(a)
        a = e.auswertung  # bei SQL-Auswertungen stehen die Spalten erst jetzt fest
        self.lbl_titel.setText(f"<h3 style='margin:0'>{esc(a.titel)}</h3>")
        self.lbl_beschreibung.setText(a.beschreibung)
        self.lbl_beschreibung.setVisible(bool(a.beschreibung))
        # Tabelle
        self.tbl.setSortingEnabled(False)
        self.tbl.clear()
        self.tbl.setColumnCount(len(a.spalten))
        self.tbl.setHorizontalHeaderLabels([s.titel for s in a.spalten])
        self.tbl.setRowCount(len(e.zeilen))
        for r, z in enumerate(e.zeilen):
            for c, s in enumerate(a.spalten):
                wert = z.get(s.name)
                item = _Zelle(st.wert_text(wert, s.typ), float(wert) if s.typ in NUMERISCH and wert is not None else wert)
                if s.typ in NUMERISCH:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl.setItem(r, c, item)
        self.tbl.resizeColumnsToContents()
        kopf = self.tbl.horizontalHeader()
        kopf.setSectionResizeMode(QHeaderView.Interactive)
        kopf.setStretchLastSection(True)
        self.tbl.setSortingEnabled(True)
        kopf.setSortIndicator(-1, Qt.AscendingOrder)
        summen = e.summen()
        self.lbl_summe.setText(
            (f"<b>{len(e.zeilen)} Zeile(n)</b>" + (" · Summe: " + " · ".join(
                f"{esc(a.spalte(n).titel)} <b>{esc(st.wert_text(w, a.spalte(n).typ))}</b>" for n, w in summen.items())
                if summen else "")) if e.zeilen else "<span style='color:#666;'>Keine Daten für diese Auswertung.</span>")
        # Diagramm-Auswahl
        self.cb_diagramm.setCurrentIndex(max(0, self.cb_diagramm.findData(a.diagramm)))
        self.cb_wert.clear()
        for s in a.spalten:
            if s.typ in NUMERISCH:
                self.cb_wert.addItem(s.titel, s.name)
        if a.y:
            self.cb_wert.setCurrentIndex(max(0, self.cb_wert.findData(a.y[0])))
        self.cb_wert.setEnabled(self.cb_wert.count() > 0 and bool(a.x or a.spalten))
        self._diagramm_zeigen(vorgabe=True)
        for b in (self.btn_xlsx, self.btn_csv):
            b.setEnabled(bool(e.zeilen))
        self.lbl_stand.setText(f"Stand: {e.stand:%d.%m.%Y %H:%M}")

    # ------------------------------------------------------------------
    # Eigene Auswertungen
    # ------------------------------------------------------------------
    def _eigene_daten(self) -> dict | None:
        code = self.aktueller_code()
        return next((a.daten for a in self._eigene if a.code == code), None)

    def eigene_neu(self, daten: dict | None = None) -> int | None:
        """Dialog „Eigene Auswertung“; `daten` legt sie ohne Dialog an."""
        if daten is None:
            dlg = EigeneAuswertungDialog(self.ctx, parent=self)
            if dlg.exec_() != QDialog.Accepted:
                return None
            neu = dlg.id
        else:
            from pachtkern.aufgaben import anmeldename

            neu = self.dienst.eigene_speichern(daten, anmeldename())
        self._baum_fuellen(f"{se.CODE_PRAEFIX}{neu}")
        return neu

    def eigene_bearbeiten(self) -> bool:
        daten = self._eigene_daten()
        if not daten:
            return False
        dlg = EigeneAuswertungDialog(self.ctx, daten, parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return False
        self._baum_fuellen(f"{se.CODE_PRAEFIX}{dlg.id}")
        return True

    def eigene_loeschen(self, nachfragen: bool = True) -> bool:
        daten = self._eigene_daten()
        if not daten:
            return False
        if daten["art"] == se.SQL and not self.dienst.darf_sql():
            QMessageBox.information(self, "Eigene Auswertung", "SQL-Auswertungen kann nur die Administration löschen.")
            return False
        if nachfragen and QMessageBox.question(
                self, "Eigene Auswertung", f"Die Auswertung „{daten['titel']}“ löschen?") != QMessageBox.Yes:
            return False
        self.dienst.eigene_loeschen(daten["id"])
        self._baum_fuellen()
        return True

    def _karte_laden(self, t: sk.Kartenthema):
        self.thema, self.ergebnis = t, None
        self.lbl_karte_titel.setText(f"<h3 style='margin:0'>{esc(t.titel)}</h3>")
        self.lbl_karte_beschreibung.setText(t.beschreibung)
        self.w_eigentuemer.setVisible(t.braucht_eigentuemer)
        if t.braucht_eigentuemer:
            aktuell = self.karte.eigentuemer()
            self.cb_eigentuemer.clear()
            for name, n in self.karte.eigentuemer_vorschlaege():
                self.cb_eigentuemer.addItem(f"{name} ({n} Flurstücke)", name)
            self.cb_eigentuemer.setCurrentIndex(-1)
            self.cb_eigentuemer.setEditText(aktuell)
        try:
            self.legende = self.karte.legende(t)
            hinweis = ""
        except sk.EigentuemerFehlt as exc:
            self.legende = []
            hinweis = f"<span style='color:#b03a2e;'>{esc(exc)}</span> Die Liste schlägt die häufigsten Eigentümer vor."
        summe = sum(k["ha"] for k in self.legende) or 1.0
        self.tbl_legende.setRowCount(len(self.legende))
        for r, k in enumerate(self.legende):
            farbe = QTableWidgetItem()
            farbe.setBackground(QColor(k["farbe"]))
            self.tbl_legende.setItem(r, 0, farbe)
            self.tbl_legende.setItem(r, 1, QTableWidgetItem(k["klasse"]))
            for c, text in ((2, st.wert_text(k["anzahl"], st.ZAHL)), (3, st.wert_text(k["ha"], st.HA)),
                            (4, st.wert_text(100.0 * k["ha"] / summe, st.PROZENT))):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl_legende.setItem(r, c, item)
        self.tbl_legende.resizeColumnsToContents()
        self.tbl_legende.setColumnWidth(0, 28)
        self.tbl_legende.horizontalHeader().setStretchLastSection(True)
        belegt = [k for k in self.legende if k["ha"] > 0]
        self.karte_diagramm.setzen(st.KREIS, [k["klasse"] for k in belegt], [("Fläche", [k["ha"] for k in belegt])],
                                   st.HA, "", [k["farbe"] for k in belegt])
        if self.legende and not hinweis:
            hinweis = (f"<b>{sum(k['anzahl'] for k in self.legende)} Fläche(n)</b> · "
                       f"<b>{st.wert_text(sum(k['ha'] for k in self.legende), st.HA)}</b>")
        self.lbl_karte_hinweis.setText(hinweis)
        self._karte_knoepfe()
        self.lbl_stand.setText(f"Stand: {datetime.now():%d.%m.%Y %H:%M}")

    def _karte_knoepfe(self):
        da = bool(self.legende)
        self.btn_karte_zeigen.setEnabled(da)
        self.btn_karte_gpkg.setEnabled(da)
        self.btn_karte_entfernen.setEnabled(self.thema is not None and self.karte.in_karte_vorhanden(self.thema))

    def eigentuemer_uebernehmen(self, text: str | None = None) -> None:
        """Einstellung „Eigentümer der Kommune“ speichern (Auswahl aus der Liste oder freier Text)."""
        if not isinstance(text, str):
            i = self.cb_eigentuemer.currentIndex()
            text = self.cb_eigentuemer.currentText().strip()
            if i >= 0 and self.cb_eigentuemer.itemText(i) == text:
                text = self.cb_eigentuemer.itemData(i)
        self.karte.set_eigentuemer(text)
        if self.thema is not None:
            self._karte_laden(self.thema)

    def karte_zeigen(self):
        """Gezeigtes Thema als Layer in die Karte legen; liefert den Layer."""
        if self.thema is None:
            return None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            lyr = self.karte.in_karte(self.thema)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Karte", str(exc))
            return None
        QApplication.restoreOverrideCursor()
        self._karte_knoepfe()
        self.ctx.message("Statistik", f"Layer „{lyr.name()}“ liegt in der Gruppe „{sk.GRUPPE}“.", "success")
        return lyr

    def karte_entfernen(self) -> int:
        n = self.karte.aus_karte(self.thema) if self.thema is not None else 0
        self._karte_knoepfe()
        return n

    def karte_exportieren(self, pfad: str | None = None, alle: bool = False) -> Path | None:
        """Gezeigtes Thema (bzw. alle, die sich berechnen lassen) als GeoPackage mit Darstellung speichern."""
        themen = [self.thema] if not alle else [
            t for t in sk.THEMEN if not t.braucht_eigentuemer or self.karte.eigentuemer().strip()]
        if not themen or themen[0] is None:
            return None
        if not isinstance(pfad, str):
            name = f"Statistik_Karte_{date.today():%Y-%m-%d}.gpkg" if alle else \
                f"Statistik_Karte_{themen[0].code}_{date.today():%Y-%m-%d}.gpkg"
            pfad, _ = QFileDialog.getSaveFileName(self, "Kartenlayer speichern", name, "GeoPackage (*.gpkg)")
            if not pfad:
                return None
        ziel = Path(pfad)
        if ziel.suffix.lower() != ".gpkg":
            ziel = ziel.with_suffix(".gpkg")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            anzahl = self.karte.export_gpkg(themen, ziel)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Export", str(exc))
            return None
        QApplication.restoreOverrideCursor()
        self.ctx.message("Statistik", f"{len(anzahl)} Kartenlayer gespeichert: {ziel}", "success")
        return ziel

    def _diagramm_zeigen(self, vorgabe: bool = False):
        """Diagramm nach Auswahl (Art, Wertspalte); mit `vorgabe` die Reihen der Auswertung (auch mehrere)."""
        e = self.ergebnis
        if e is None:
            return
        a = e.auswertung
        art = self.cb_diagramm.currentData()
        wert = self.cb_wert.currentData()
        x = a.x or (a.spalten[0].name if a.spalten else "")
        if not art or not wert or not x:
            self.diagramm.setzen(st.OHNE, [], [])
            self.diagramm.setVisible(bool(art) and bool(wert))
            self.btn_bild.setEnabled(False)
            return
        y = a.y if vorgabe and a.y and art == a.diagramm else [wert]
        anzeige = st.Auswertung(a.code, a.titel, a.gruppe, a.sql, a.spalten, a.beschreibung, art, x, y, a.max_diagramm)
        labels, reihen = st.Ergebnis(anzeige, e.zeilen, e.stand).diagramm_daten()
        self.diagramm.setVisible(True)
        self.diagramm.setzen(art, labels, reihen, a.spalte(y[0]).typ, a.titel)
        self.btn_bild.setEnabled(not self.diagramm.leer())

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------
    def exportieren(self, format_: str, pfad: str | None = None) -> Path | None:
        """Tabelle der gezeigten Auswertung als „xlsx“ oder „csv“ speichern."""
        e = self.ergebnis
        if e is None or not e.zeilen:
            return None
        if not isinstance(pfad, str):
            filter_ = "Excel (*.xlsx)" if format_ == "xlsx" else "CSV (*.csv)"
            pfad, _ = QFileDialog.getSaveFileName(self, "Auswertung speichern", f"{sx.dateiname(e)}.{format_}", filter_)
            if not pfad:
                return None
        ziel = Path(pfad)
        if ziel.suffix.lower() != f".{format_}":
            ziel = ziel.with_suffix(f".{format_}")
        try:
            ziel = sx.export_xlsx(e, ziel) if format_ == "xlsx" else sx.export_csv(e, ziel)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Export", str(exc))
            return None
        self.ctx.message("Statistik", f"„{e.auswertung.titel}“ gespeichert: {ziel}", "success")
        return ziel

    def bild_speichern(self, pfad: str | None = None) -> Path | None:
        """Gezeigtes Diagramm als PNG (1600 × 900) oder SVG speichern – die Endung bestimmt das Format."""
        e = self.ergebnis
        if e is None or self.diagramm.leer():
            return None
        if not isinstance(pfad, str):
            pfad, gewaehlt = QFileDialog.getSaveFileName(
                self, "Diagramm speichern", f"{sx.dateiname(e)}.png", "Bild (*.png);;Vektorgrafik (*.svg)")
            if not pfad:
                return None
            if not Path(pfad).suffix:
                pfad += ".svg" if "svg" in gewaehlt else ".png"
        ziel = Path(pfad)
        try:
            if ziel.suffix.lower() == ".svg":
                self.diagramm.svg_speichern(str(ziel))
            else:
                if ziel.suffix.lower() != ".png":
                    ziel = ziel.with_suffix(".png")
                if not self.diagramm.bild(1600, 900).save(str(ziel), "PNG"):
                    raise RuntimeError(f"Die Datei ließ sich nicht schreiben: {ziel}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Diagramm speichern", str(exc))
            return None
        self.ctx.message("Statistik", f"Diagramm gespeichert: {ziel}", "success")
        return ziel

    def bericht(self, pfad: str | None = None, codes: list[str] | None = None, ueberblick: bool = True,
                tabellen: bool = True) -> Path | None:
        """PDF-Bericht; ohne `pfad` mit Auswahldialog und Dateiauswahl."""
        if not isinstance(pfad, str):
            dlg = sb.BerichtDialog(self.auswertungen(), parent=self)
            if dlg.exec_() != QDialog.Accepted:
                return None
            codes, ueberblick, tabellen = dlg.codes(), dlg.ueberblick(), dlg.chk_tabellen.isChecked()
            pfad, _ = QFileDialog.getSaveFileName(self, "Bericht speichern",
                                                  f"Statistik_Bericht_{date.today():%Y-%m-%d}.pdf", "PDF (*.pdf)")
            if not pfad:
                return None
        ziel = Path(pfad)
        if ziel.suffix.lower() != ".pdf":
            ziel = ziel.with_suffix(".pdf")
        codes = sb.STANDARD if codes is None else codes
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ergebnisse = [self.dienst.ausfuehren(a) for a in self.auswertungen() if a.code in codes]
            kennzahlen = self.dienst.kennzahlen() if ueberblick else None
            try:
                vergleich = self.dienst.vergleich() if ueberblick else None
            except Exception:  # noqa: BLE001
                vergleich = None
            rumpf = sb.bericht_html(ergebnisse, kennzahlen, self._gemeinde(), self._logo(), vergleich=vergleich,
                                    tabellen=tabellen)
            fuss = "Statistik der Pachtverwaltung" + (f" – {self._gemeinde()}" if self._gemeinde() else "")
            ziel.write_bytes(sb.bericht_pdf(rumpf, fuss))
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Bericht", f"Der Bericht ließ sich nicht erstellen: {exc}")
            return None
        QApplication.restoreOverrideCursor()
        self.ctx.message("Statistik", f"Bericht gespeichert: {ziel}", "success")
        return ziel

    def _gemeinde(self) -> str:
        try:
            return self.ctx.vertragstext.verpaechter().get("name") or ""
        except Exception:  # noqa: BLE001
            return ""

    def _logo(self) -> bytes | None:
        from .vertragstext_stammdaten import logo_png

        return logo_png(self.ctx.stammdaten)

    def stichtag_speichern(self) -> bool:
        from pachtkern.aufgaben import anmeldename
        from ..core.db import DatenbankUpdateErforderlich

        try:
            self.dienst.stichtag_speichern(bearbeiter=anmeldename())
        except DatenbankUpdateErforderlich as exc:
            QMessageBox.warning(self, "Stichtag speichern", str(exc))
            return False
        self.ctx.message("Statistik", f"Kennzahlen zum {date.today():%d.%m.%Y} gespeichert.", "success")
        if self.aktueller_code() == "verlauf_stichtage":
            self._auswahl()
        return True

    def showEvent(self, event):
        super().showEvent(event)
        if not self.kennzahlen and self.aktueller_code() == UEBERBLICK:
            self._auswahl()
