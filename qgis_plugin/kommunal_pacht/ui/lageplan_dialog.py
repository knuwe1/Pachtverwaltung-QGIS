# -*- coding: utf-8 -*-
"""Dialog „Lageplan erzeugen“ (Issue #17): Vorschau der Blattplanung, Wahl des Erstellers, Erzeugung."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..core.richtext import esc
from ..core.lageplan import (DOKUMENT_ART, PACHTFLAECHEN, LageplanGenerator, finde_layer, fmt_massstab, lese_inhalt,
                             lese_logo, lese_uebersicht, lese_zusatzlayer)
from pachtkern.lageplan_blatt import HOCH
from .hilfe_fenster import hilfe_einbauen
from .stammdaten_dialog import StammdatenDialog


class LageplanDialog(QDialog):
    def __init__(self, ctx, vertrag: dict, project, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.vertrag = vertrag
        zusatz, self.fehlende_layer = finde_layer(project, lese_zusatzlayer(ctx.stammdaten))
        self.generator = LageplanGenerator(ctx.db, ctx.dokumente, project, zusatz)
        self.erzeugt: list[dict] = []
        self.setWindowTitle(f"Lageplan erzeugen – {vertrag['vertragsnummer']}")
        self.resize(520, 300)

        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("Pachtvertrag:", QLabel(f"<b>{esc(vertrag['vertragsnummer'])}</b> – {esc(vertrag.get('paechter_name') or '')}"))
        self.lbl_flst = QLabel()
        self.lbl_flst.setTextFormat(Qt.RichText)  # Werte maskiert (#449)
        self.lbl_flst.setWordWrap(True)
        self.lbl_art = QLabel("Pachtflächen:")
        self.lbl_art.setToolTip("Was der Lageplan umrandet und aufführt – einstellbar in den Stammdaten, Seite „Lageplan“")
        form.addRow(self.lbl_art, self.lbl_flst)
        self.lbl_blaetter = QLabel()
        self.lbl_blaetter.setWordWrap(True)
        form.addRow("Blätter (DIN A4):", self.lbl_blaetter)
        karte = "ALKIS-Flurstücke, Vertragsflurstücke rot umrandet"
        if zusatz:
            karte += " + " + ", ".join(l.name() for l in zusatz)
        lbl_karte = QLabel(karte)
        lbl_karte.setWordWrap(True)
        lbl_karte.setToolTip("Zusatzlayer werden in den Stammdaten (Seite „Lageplan“) festgelegt.")
        form.addRow("Kartendarstellung:", lbl_karte)
        self.lbl_logo = QLabel()
        self.lbl_logo.setWordWrap(True)
        self.lbl_logo.setToolTip("Das Logo wird in den Stammdaten (Seite „Lageplan“) festgelegt.")
        form.addRow("Logo:", self.lbl_logo)

        row = QHBoxLayout()
        self.cb_ersteller = QComboBox()
        self.cb_ersteller.currentIndexChanged.connect(lambda _i: self._update_ok())
        btn = QPushButton("Verwalten …")
        btn.setToolTip("Ersteller in den Stammdaten pflegen")
        btn.clicked.connect(self._stammdaten)
        row.addWidget(self.cb_ersteller, 1)
        row.addWidget(btn)
        form.addRow("Ersteller:", row)
        lay.addLayout(form)

        self.lbl_hinweis = QLabel()
        self.lbl_hinweis.setWordWrap(True)
        lay.addWidget(self.lbl_hinweis)
        lay.addStretch(1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Lageplan erzeugen")
        self.buttons.accepted.connect(self._erzeugen)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self._lade_ersteller()
        self._lade_logo()
        self._plane()
        hilfe_einbauen(self, "lageplan")

    def _plane(self):
        flst, blaetter = self.generator.plane(self.vertrag["id"])
        self._flst_ok = bool(flst)
        lose = self.generator.inhalt == PACHTFLAECHEN
        self.lbl_art.setText("Pachtflächen:" if lose else "Flurstücke:")
        if flst:
            namen = esc(", ".join(
                (f["los"] if lose else f"{f['zaehler']}" + (f"/{f['nenner']}" if f.get("nenner") else ""))
                for f in flst[:12]) + (" …" if len(flst) > 12 else ""))
            self.lbl_flst.setText(f"{len(flst)} – {namen}" if lose else f"{len(flst)} – Flst. {namen}")
            self.lbl_blaetter.setText("; ".join(
                f"Blatt {i}: {'Hochformat' if b.format == HOCH else 'Querformat'}, {fmt_massstab(b.massstab)}, "
                f"{len(b.indizes)} {'Pachtfl.' if lose else 'Flst.'}"
                for i, b in enumerate(blaetter, start=1)
            ))
        else:
            self.lbl_flst.setText("<span style='color:#c0392b'>"
                                  + ("Keine aktiven Pachtflächen." if lose else "Keine aktuellen ALKIS-Flurstücke zugeordnet.")
                                  + "</span>")
            self.lbl_blaetter.setText("–")
        hinweise = []
        if self.fehlende_layer:
            hinweise.append("Diese Zusatzlayer aus den Stammdaten fehlen im Projekt und werden nicht gedruckt: "
                            + ", ".join(self.fehlende_layer))
        try:
            vorhanden = [d for d in self.ctx.dokumente.list_dokumente(self.vertrag["id"])
                         if d["dokument_art_code"] == DOKUMENT_ART]
        except Exception:  # noqa: BLE001
            vorhanden = []
        if vorhanden:
            hinweise.append(f"Der vorhandene Lageplan ({len(vorhanden)} Blatt) wird ersetzt.")
        self.lbl_hinweis.setText("\n".join(hinweise))
        self._update_ok()

    def _lade_ersteller(self):
        self.cb_ersteller.clear()
        for e in self.ctx.stammdaten.list_ersteller():
            text = e["name"] + (f" ({e['dienststelle']})" if e.get("dienststelle") else "")
            self.cb_ersteller.addItem(text, e)
        if not self.cb_ersteller.count():
            self.cb_ersteller.addItem("– bitte zuerst einen Ersteller anlegen –", None)
        self._update_ok()

    def _update_ok(self):
        ok = getattr(self, "_flst_ok", False) and self.cb_ersteller.currentData() is not None
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)

    def _stammdaten(self):
        StammdatenDialog(self.ctx.stammdaten, self, start_seite="Ersteller").exec_()
        self._lade_ersteller()
        self._lade_logo()
        inhalt = lese_inhalt(self.ctx.db)  # Pachtflächen oder Flurstücke – ggf. eben umgestellt
        uebersicht = lese_uebersicht(self.ctx.db)
        if (inhalt, uebersicht) != (self.generator.inhalt, self.generator.uebersicht):
            self.generator.inhalt, self.generator.uebersicht = inhalt, uebersicht
            self._plane()

    def _lade_logo(self):
        """Logo aus den Stammdaten (Issue #132) – im Schriftfeld über den Angaben."""
        try:
            logo = lese_logo(self.ctx.stammdaten)
        except Exception:  # noqa: BLE001 – ohne Logo weiter
            logo = None
        self.generator.setze_logo(logo)
        self.lbl_logo.setText(logo["name"] if logo else "keins (Stammdaten → Lageplan)")

    def _erzeugen(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.erzeugt = self.generator.erzeuge(self.vertrag, self.cb_ersteller.currentData())
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Lageplan", f"Der Lageplan konnte nicht erzeugt werden:\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        self.accept()
