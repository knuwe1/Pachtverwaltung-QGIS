# -*- coding: utf-8 -*-
"""
Stammdaten-Seite „Namenserkennung“: eigene Einträge für das Regelwerk, mit dem Pächter in Dokumenten erkannt werden
(core/namensregeln.py) – je Kategorie eine Liste; die eingebauten Einträge sind zum Nachlesen aufgeführt.
„Ausprobieren“ zeigt sofort, was die Regeln aus einem Textblock machen.
"""

import json

from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget

from pachtkern import namensregeln as nr
from ..core.richtext import esc
from .stammdaten_dialog import StammdatenSeite, VorschlagsListe, register_stammdaten_seite

BEISPIEL = "der Firma\nMüller Agrar GmbH & Co. KG\nAnsprechpartner: Herr Hans Mühlmuster\nIndustriestraße 12\n12346 Beispielheim"


class NamensregelnSeite(StammdatenSeite):
    titel = "Namenserkennung"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        lay = QVBoxLayout(self)
        hinweis = QLabel(
            "Beim Einlesen von Vertragsscans und Dokumentenordnern erkennt ein <b>Regelwerk</b> den Pächter: Artikel "
            "und Anreden sind kein Name, Firmen zeigen sich an der Rechtsform (GmbH, GbR …), Vereine an „e. V.“ oder "
            "ihrer Bezeichnung, Einrichtungen und Betriebe an Wörtern wie Feuerwehr, Kirchengemeinde oder Hof; hinter "
            "„Ansprechpartner“ oder „vertreten durch“ steht nicht der Pächter. Die eingebauten Listen ergänzen Sie "
            "hier um <b>eigene Einträge</b> – etwa örtliche Vereine oder Kürzel.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        self.tabs = QTabWidget()
        self.listen: dict[str, VorschlagsListe] = {}
        for schluessel, (titel, erklaerung) in nr.KATEGORIEN.items():
            w = QWidget()
            wl = QVBoxLayout(w)
            text = QLabel(erklaerung)
            text.setWordWrap(True)
            wl.addWidget(text)
            wl.addWidget(QLabel("<b>Eigene Einträge</b> (Doppelklick ändert):"))
            liste = VorschlagsListe(w)
            liste.liste.itemChanged.connect(lambda _i: self.probieren())
            liste.liste.model().rowsRemoved.connect(lambda *_a: self.probieren())
            liste.setMinimumHeight(125)  # Platz für die vier Knöpfe
            self.listen[schluessel] = liste
            wl.addWidget(liste, 3)
            eingebaut = nr.eingebaut(schluessel)
            wl.addWidget(QLabel(f"Eingebaut ({len(eingebaut)} Einträge):"))
            anzeige = QPlainTextEdit(", ".join(eingebaut))
            anzeige.setReadOnly(True)
            anzeige.setMaximumHeight(58)
            anzeige.setStyleSheet("color: #555;")
            wl.addWidget(anzeige, 1)
            self.tabs.addTab(w, titel)
        lay.addWidget(self.tabs, 3)

        lay.addWidget(QLabel("<b>Ausprobieren</b> – Parteiblock aus einem Dokument (so, wie er zwischen „und“ und "
                             "„– Pächter genannt –“ steht):"))
        zeile = QHBoxLayout()
        self.ed_probe = QPlainTextEdit(BEISPIEL)
        self.ed_probe.setMaximumHeight(92)
        self.ed_probe.textChanged.connect(self.probieren)
        self.lbl_probe = QLabel()
        self.lbl_probe.setWordWrap(True)
        self.lbl_probe.setStyleSheet("background: #f6f8f9; border: 1px solid #cfd8dc; padding: 6px;")
        zeile.addWidget(self.ed_probe, 1)
        zeile.addWidget(self.lbl_probe, 1)
        lay.addLayout(zeile)

    # ------------------------------------------------------------------
    def eigene(self) -> dict[str, list[str]]:
        return nr.eigene_regeln({k: liste.vorschlaege() for k, liste in self.listen.items()})

    def laden(self):
        self._gespeichert = nr.eigene_regeln(self.stammdaten.get_einstellung(nr.KEY_REGELN, ""))
        for k, liste in self.listen.items():
            liste.setzen(self._gespeichert[k])
        self.probieren()

    def probieren(self) -> nr.Partei:
        """Regelwerk (eingebaut plus die Einträge dieser Seite) auf den Probetext anwenden."""
        p = nr.Regeln.aus_einstellung(self.eigene()).zerlege(self.ed_probe.toPlainText())
        if not p.nachname_oder_firma:
            self.lbl_probe.setText("<span style='color:#b03a2e;'><b>Kein Pächtername erkannt.</b></span>")
            return p
        zeilen = [f"<b>{nr.ART_TEXT[p.art]}:</b> {esc(p.nachname_oder_firma)}"
                  + (f", Vorname: {esc(p.vorname)}" if p.vorname else "") + (f" (Anrede: {esc(p.anrede)})" if p.anrede else "")]
        if p.ansprechpartner:
            zeilen.append(f"<b>Ansprechpartner:</b> {esc(p.ansprechpartner)}")
        if p.weitere_namen:
            zeilen.append(f"<b>außerdem genannt:</b> {esc('; '.join(p.weitere_namen))}")
        anschrift = ", ".join(t for t in (p.strasse_hausnr, f"{p.plz} {p.ort}".strip()) if t)
        if anschrift:
            zeilen.append(f"<b>Anschrift:</b> {esc(anschrift)}")
        self.lbl_probe.setText("<br>".join(zeilen))
        return p

    def speichern(self) -> bool:
        eigene = self.eigene()
        if eigene != getattr(self, "_gespeichert", None):  # nur Änderungen speichern
            self.stammdaten.set_einstellung(nr.KEY_REGELN, json.dumps(eigene, ensure_ascii=False))
            self._gespeichert = eigene
        return True


register_stammdaten_seite(NamensregelnSeite)
