# -*- coding: utf-8 -*-
"""
Dialog „Kartenkopie“: die durch den Kartenfilter bzw. eine Filtervorlage ausgewählten Pachtflächen und/oder
Flurstücke auf einer Karte (DIN A4 oder A3, Ausrichtung und Maßstab automatisch), rot umrandet – einzeln oder als
Umriss aneinanderliegender Objekte –, mit Textblock unten rechts (Stammdaten → Kartenkopie); Vorschau und Export als
PDF, SVG bzw. PNG.
"""

from datetime import date
from pathlib import Path

from qgis.PyQt.QtCore import QStandardPaths, Qt, QTimer
from qgis.PyQt.QtGui import QPixmap
from qgis.PyQt.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.richtext import esc
from ..core import kartenkopie as kk
from ..core.lageplan import finde_layer, lese_logo, lese_zusatzlayer
from ..core.layer_manager import PachtLayerManager
from . import alkis_filter_service as afs
from .hilfe_fenster import hilfe_einbauen

AKTUELL = "__aktuell__"


class KartenkopieDialog(QDialog):
    def __init__(self, ctx, project, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.project = project
        self.lm = ctx.layer_manager
        self.einstellungen = kk.lese_einstellungen(ctx.stammdaten)
        try:
            logo = lese_logo(ctx.stammdaten)
        except Exception:  # noqa: BLE001 – ohne Logo weiter
            logo = None
        zusatz, _fehlend = finde_layer(project, lese_zusatzlayer(ctx.stammdaten))
        self.generator = kk.KartenkopieGenerator(ctx.db, project, zusatz, logo, self.einstellungen)
        self.auswahl = kk.Auswahl()
        self.kopie: kk.Kartenkopie | None = None
        self.layout = None
        self.gespeichert: list[Path] = []
        self._gruppen = 0
        self.setWindowTitle("Kartenkopie")
        self.resize(1180, 760)

        haupt = QHBoxLayout(self)
        # Einstellungen links in einem Bildlaufbereich: bei kleinen Fenstern wird nichts zusammengedrückt
        links_widget = QWidget()
        links = QVBoxLayout(links_widget)
        links.setContentsMargins(0, 0, 6, 0)
        links_scroll = QScrollArea()
        links_scroll.setWidget(links_widget)
        links_scroll.setWidgetResizable(True)
        links_scroll.setFrameShape(QScrollArea.NoFrame)
        links_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        haupt.addWidget(links_scroll, 0)

        grp = QGroupBox("Auswahl")
        form = QFormLayout(grp)
        self.cb_quelle = QComboBox()
        self.cb_quelle.addItem("aktueller Kartenfilter (wie in der Karte)", AKTUELL)
        for p in afs.list_presets(ctx):
            self.cb_quelle.addItem(f"Vorlage: {p['name']}", p)
        self.cb_quelle.setToolTip("Welche Objekte dargestellt werden: wie in der Karte gefiltert oder nach einer "
                                  "gespeicherten Filtervorlage (Regel-Baukasten)")
        form.addRow("Filter:", self.cb_quelle)
        zeile = QHBoxLayout()
        self.chk_pacht = QCheckBox("Pachtflächen")
        self.chk_flst = QCheckBox("Flurstücke")
        zeile.addWidget(self.chk_pacht)
        zeile.addWidget(self.chk_flst)
        zeile.addStretch(1)
        form.addRow("Darstellen:", zeile)
        self.lbl_anzahl = QLabel()
        self.lbl_anzahl.setWordWrap(True)
        form.addRow("", self.lbl_anzahl)
        links.addWidget(grp)

        grp2 = QGroupBox("Darstellung")
        f2 = QFormLayout(grp2)
        self.rb_einzeln = QRadioButton(kk.UMRISS_TEXT[kk.EINZELN])
        self.rb_zusammen = QRadioButton(kk.UMRISS_TEXT[kk.ZUSAMMEN])
        self.grp_umriss = QButtonGroup(self)
        for rb in (self.rb_einzeln, self.rb_zusammen):
            self.grp_umriss.addButton(rb)
        (self.rb_zusammen if self.einstellungen["umriss"] == kk.ZUSAMMEN else self.rb_einzeln).setChecked(True)
        box = QVBoxLayout()
        box.addWidget(self.rb_einzeln)
        box.addWidget(self.rb_zusammen)
        self.lbl_umriss = QLabel()
        self.lbl_umriss.setWordWrap(True)
        self.lbl_umriss.setStyleSheet("color: #555;")
        box.addWidget(self.lbl_umriss)
        f2.addRow("Rot umranden:", box)
        papier = QHBoxLayout()
        self.rb_a4 = QRadioButton("DIN A4")
        self.rb_a3 = QRadioButton("DIN A3")
        self.grp_papier = QButtonGroup(self)
        for rb in (self.rb_a4, self.rb_a3):
            self.grp_papier.addButton(rb)
            papier.addWidget(rb)
        papier.addStretch(1)
        (self.rb_a3 if self.einstellungen["papier"] == kk.A3 else self.rb_a4).setChecked(True)
        f2.addRow("Papier:", papier)
        self.lbl_blatt = QLabel()
        self.lbl_blatt.setStyleSheet("color: #1a5276;")
        f2.addRow("", self.lbl_blatt)
        self.chk_beschriften = QCheckBox(f"Pachtflächen beschriften (bis {kk.fmt_massstab(kk.MAX_LOS_BESCHRIFTUNG)})")
        self.chk_beschriften.setToolTip("Los-Bezeichnung der Pachtflächen; in kleineren Maßstäben entfällt sie")
        self.chk_beschriften.setChecked(True)
        f2.addRow("", self.chk_beschriften)
        links.addWidget(grp2)

        grp3 = QGroupBox("Textblock unten rechts")
        f3 = QFormLayout(grp3)
        self.ed_titel = QLineEdit(next((e.get("text") or "" for e in self.einstellungen["elemente"]
                                        if e["typ"] == kk.TITEL), ""))
        self.ed_titel.setToolTip("Titel dieser Kartenkopie; Platzhalter wie {datum} oder {filter} sind möglich")
        f3.addRow("Titel:", self.ed_titel)
        self.cb_ersteller = QComboBox()
        self.cb_ersteller.addItem("–", "")
        try:
            for e in ctx.stammdaten.list_ersteller():
                text = ", ".join(x for x in (e.get("name"), e.get("dienststelle")) if x)
                self.cb_ersteller.addItem(text, text)
        except Exception:  # noqa: BLE001
            pass
        if self.cb_ersteller.count() > 1:
            self.cb_ersteller.setCurrentIndex(1)
        f3.addRow("Ersteller:", self.cb_ersteller)
        hinweis = QLabel("Welche Angaben der Textblock enthält, legen Sie unter <i>Stammdaten → Kartenkopie</i> fest.")
        hinweis.setWordWrap(True)
        hinweis.setStyleSheet("color: #555;")
        f3.addRow(hinweis)
        links.addWidget(grp3)

        grp4 = QGroupBox("Speichern als")
        f4 = QHBoxLayout(grp4)
        self.chk_formate = {}
        for art, text in ((kk.PDF, "PDF"), (kk.SVG, "SVG"), (kk.PNG, f"PNG ({self.einstellungen['png_dpi']} dpi)")):
            self.chk_formate[art] = QCheckBox(text)
            f4.addWidget(self.chk_formate[art])
        self.chk_formate[kk.PDF].setChecked(True)
        f4.addStretch(1)
        links.addWidget(grp4)
        links.addStretch(1)
        # so breit wie der Inhalt (plus Platz für die senkrechte Bildlaufleiste)
        links_scroll.setMinimumWidth(links_widget.sizeHint().width()
                                     + links_scroll.verticalScrollBar().sizeHint().width() + 4)

        knoepfe = QDialogButtonBox()
        self.btn_speichern = knoepfe.addButton("Speichern …", QDialogButtonBox.AcceptRole)
        self.btn_speichern.clicked.connect(lambda _c=False: self.speichern())
        schliessen = knoepfe.addButton("Schließen", QDialogButtonBox.RejectRole)
        schliessen.clicked.connect(self.reject)

        rechts = QVBoxLayout()
        self.vorschau = QLabel("Vorschau")
        self.vorschau.setAlignment(Qt.AlignCenter)
        self.vorschau.setStyleSheet("background: #888;")
        scroll = QScrollArea()
        scroll.setWidget(self.vorschau)
        scroll.setWidgetResizable(True)
        rechts.addWidget(scroll, 1)
        rechts.addWidget(knoepfe)
        haupt.addLayout(rechts, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self.aktualisieren)
        self.cb_quelle.currentIndexChanged.connect(lambda _i: self.auswahl_laden(vorgaben=True))
        for w in (self.chk_pacht, self.chk_flst):
            w.toggled.connect(lambda _a: self.auswahl_laden())
        for w in (self.rb_einzeln, self.rb_zusammen, self.rb_a4, self.rb_a3, self.chk_beschriften):
            w.toggled.connect(lambda _a: self._timer.start())
        self.ed_titel.textChanged.connect(lambda _t: self._timer.start())
        self.cb_ersteller.currentIndexChanged.connect(lambda _i: self._timer.start())
        hilfe_einbauen(self, "kartenkopie")
        self.auswahl_laden(vorgaben=True)

    # ------------------------------------------------------------------
    # Auswahl
    # ------------------------------------------------------------------
    def filter_sql(self) -> tuple[str, str, str]:
        """(SQL Flurstücke, SQL Pachtflächen, Beschreibung) der gewählten Quelle."""
        quelle = self.cb_quelle.currentData()
        if quelle == AKTUELL:
            flst_sql = afs.current_sql(self.ctx)
            pacht_sql = self.lm.pacht_subset()
            presets = afs.list_presets(self.ctx)
            aktiv = afs.active_preset_id(self.ctx, presets)
            if aktiv is None:
                text = "alle (kein Kartenfilter)"
            elif aktiv == "custom":
                text = "eigener Kartenfilter"
            else:
                text = next((p["name"] for p in presets if p.get("id") == aktiv), "Kartenfilter")
            if "Vertragsliste" in self.lm.pacht_eingeschraenkt():
                text += " – Pachtflächen der Vertragsliste"
            return flst_sql, pacht_sql, text
        pacht = afs.pacht_sql(quelle)
        pacht_sql = PachtLayerManager.PACHT_FLAECHEN_FILTER + (f" AND ({pacht})" if pacht else "")
        return (quelle.get("sql_subset") or "").strip(), pacht_sql, quelle["name"]

    def auswahl_laden(self, vorgaben: bool = False) -> kk.Auswahl:
        flst_sql, pacht_sql, self.filter_text = self.filter_sql()
        if vorgaben:  # Flurstücke nur vorschlagen, wenn sie gefiltert sind (sonst wären es alle)
            for w, an in ((self.chk_pacht, True), (self.chk_flst, bool(flst_sql))):
                w.blockSignals(True)
                w.setChecked(an)
                w.blockSignals(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.auswahl = kk.lade_auswahl(self.ctx.db, flst_sql if self.chk_flst.isChecked() else None,
                                           pacht_sql if self.chk_pacht.isChecked() else None)
            n = self.auswahl.anzahl
            self._gruppen = kk.anzahl_gruppen(self.auswahl.alle) if 0 < n <= kk.VIELE_OBJEKTE else n
        except Exception as exc:  # noqa: BLE001
            self.auswahl, self._gruppen = kk.Auswahl(), 0
            self.lbl_anzahl.setText(f"<span style='color:#b03a2e;'>Auswahl nicht möglich: {esc(exc)}</span>")
            self._knoepfe()
            return self.auswahl
        finally:
            QApplication.restoreOverrideCursor()
        text = kk.inhalt_text(self.auswahl)
        if self.auswahl.anzahl > kk.VIELE_OBJEKTE:
            text += f" – <span style='color:#b03a2e;'>sehr viele Objekte, Vorschau und Export dauern</span>"
        self.lbl_anzahl.setText(text)
        aneinander = 0 < self._gruppen < self.auswahl.anzahl
        self.rb_zusammen.setEnabled(aneinander)
        if not aneinander:
            self.rb_einzeln.setChecked(True)
        self.lbl_umriss.setText(
            f"{self.auswahl.anzahl} Objekte bilden {self._gruppen} zusammenhängende Gruppe(n)." if aneinander
            else ("Keine Objekte liegen direkt aneinander." if self.auswahl.anzahl > 1 else ""))
        self._timer.start()
        return self.auswahl

    # ------------------------------------------------------------------
    # Vorschau
    # ------------------------------------------------------------------
    def papier(self) -> str:
        return kk.A3 if self.rb_a3.isChecked() else kk.A4

    def umriss(self) -> str:
        return kk.ZUSAMMEN if self.rb_zusammen.isChecked() and self.rb_zusammen.isEnabled() else kk.EINZELN

    def planen(self) -> kk.Kartenkopie | None:
        if not self.auswahl.anzahl:
            self.kopie = None
            return None
        self.kopie = self.generator.planen(
            self.auswahl, self.papier(), self.umriss(), self.filter_text, self.cb_ersteller.currentData() or "",
            date.today(), self.ed_titel.text(), self.chk_beschriften.isChecked())
        return self.kopie

    def aktualisieren(self):
        """Blatt planen, Layout bauen und die Vorschau zeigen."""
        self._timer.stop()
        try:
            kopie = self.planen()
        except Exception as exc:  # noqa: BLE001
            kopie = None
            self.lbl_blatt.setText(f"<span style='color:#b03a2e;'>{esc(exc)}</span>")
        if kopie is None:
            self.layout = None
            self.vorschau.setPixmap(QPixmap())
            self.vorschau.setText("Keine Objekte ausgewählt." if not self.auswahl.anzahl else "")
            if not self.auswahl.anzahl:
                self.lbl_blatt.setText("")
            self._knoepfe()
            return
        b = kopie.blatt
        self.lbl_blatt.setText(f"→ {b.format_text}, Maßstab {kk.fmt_massstab(b.massstab)}")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.layout = self.generator.build_layout(kopie)
            bild = self.generator.vorschau(self.layout, 45.0 if b.papier == kk.A4 else 32.0)
            self.vorschau.setPixmap(QPixmap.fromImage(bild))
        except Exception as exc:  # noqa: BLE001
            self.layout = None
            self.vorschau.setText(f"Vorschau nicht möglich: {exc}")
        finally:
            QApplication.restoreOverrideCursor()
        self._knoepfe()

    def _knoepfe(self):
        self.btn_speichern.setEnabled(self.layout is not None and any(c.isChecked() for c in self.chk_formate.values()))

    # ------------------------------------------------------------------
    # Speichern
    # ------------------------------------------------------------------
    def formate(self) -> list[str]:
        return [art for art, c in self.chk_formate.items() if c.isChecked()]

    def speichern(self, pfad: str | None = None) -> list[Path]:
        """Kartenkopie in den gewählten Formaten speichern (gleicher Name, je Format die Endung)."""
        if self._timer.isActive() or self.layout is None:
            self.aktualisieren()
        if self.layout is None:
            return []
        formate = self.formate()
        if not formate:
            QMessageBox.information(self, "Kartenkopie", "Bitte mindestens ein Format wählen.")
            return []
        if not isinstance(pfad, str):
            ordner = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
            vorschlag = str(Path(ordner) / f"Kartenkopie_{date.today():%Y-%m-%d}.{formate[0]}")
            pfad, _ = QFileDialog.getSaveFileName(self, "Kartenkopie speichern", vorschlag,
                                                  ";;".join(f"{a.upper()} (*.{a})" for a in formate))
            if not pfad:
                return []
        basis = Path(pfad)
        if basis.suffix.lower().lstrip(".") in (kk.PDF, kk.SVG, kk.PNG):
            basis = basis.with_suffix("")
        ergebnis = []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for art in formate:
                ergebnis.append(self.generator.exportieren(self.layout, basis.with_suffix(f".{art}"), art,
                                                           self.einstellungen["png_dpi"]))
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Kartenkopie", str(exc))
            return ergebnis
        QApplication.restoreOverrideCursor()
        self.gespeichert = ergebnis
        self.ctx.message("Kartenkopie gespeichert", ", ".join(p.name for p in ergebnis) + f" in {basis.parent}",
                         "success")
        return ergebnis
