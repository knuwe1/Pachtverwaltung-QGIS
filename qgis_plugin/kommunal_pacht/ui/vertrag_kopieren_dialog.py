# -*- coding: utf-8 -*-
"""
Dialog „Vertrag kopieren / vervielfältigen“: aus dem gewählten Vertrag genau einen neuen Vertrag (für denselben oder
einen anderen Pächter, Pachtflächen umhängen, kopieren oder nicht übernehmen) oder beliebig viele neue Verträge mit
je eigenem Pächter. Welche Angaben übernommen werden, kommt aus den Stammdaten und lässt sich hier ändern.

Außerdem die Stammdaten-Seite „Verträge kopieren“ mit dieser Vorgabe.
"""

from datetime import date

from qgis.PyQt.QtCore import QDate, Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pachtkern import vertrag_kopie as vk
from pachtkern import vertrag_sortierung as vs
from pachtkern.aufgaben import anmeldename
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen
from .stammdaten_dialog import StammdatenSeite, register_stammdaten_seite
from .vertrag_dialog import ParteiDialog

#: Anzahl, mit der die Vervielfältigung beginnt
START_ANZAHL = 3
STATUS_TEXT = {"ENTWURF": "Entwurf", "AKTIV": "Aktiv"}


def _qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def _parteien(repo) -> list[tuple[str, int]]:
    liste = []
    for p in repo.list_parteien():
        text = p["nachname_oder_firma"] + (f", {p['vorname']}" if p.get("vorname") else "")
        liste.append((f"{text} ({p['partei_nr']})", p["id"]))
    return liste


class PaechterAuswahl(QComboBox):
    """Pächter mit Suche beim Tippen."""

    def __init__(self, parteien: list[tuple[str, int]], auswahl: int | None = None, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.completer().setFilterMode(Qt.MatchContains)
        self.completer().setCompletionMode(self.completer().PopupCompletion)
        self.setzen(parteien, auswahl)

    def setzen(self, parteien: list[tuple[str, int]], auswahl: int | None = None):
        self.blockSignals(True)
        self.clear()
        self.addItem("– bitte wählen –", None)
        for text, pid in parteien:
            self.addItem(text, pid)
        self.setCurrentIndex(max(0, self.findData(auswahl)) if auswahl is not None else 0)
        self.blockSignals(False)

    def partei(self) -> int | None:
        i = self.findText(self.currentText())  # getippter Text muss einem Eintrag entsprechen
        return self.itemData(i) if i >= 0 else None


class VertragKopierenDialog(QDialog):
    def __init__(self, ctx, vertrag_id: int, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dienst: vk.VertragKopieService = ctx.vertrag_kopie
        self.u = self.dienst.ursprung(vertrag_id)
        self.parteien = _parteien(ctx.repo)
        self.neue_ids: list[int] = []
        self.setWindowTitle(f"Vertrag {self.u['vertragsnummer']} kopieren")
        self.resize(760, 760)
        lay = QVBoxLayout(self)
        n_lose = len(self.u["lose"])
        info = QLabel(f"<b>{esc(self.u['vertragsnummer'])}</b> – {esc(self.u['paechter_name'])} · {n_lose} aktive(s) Pachtlos(e)")
        lay.addWidget(info)

        # Modus
        zeile = QHBoxLayout()
        self.rb_kopie = QRadioButton("Einen neuen Vertrag erstellen")
        self.rb_viele = QRadioButton("Vervielfältigen auf")
        self.sp_anzahl = QSpinBox()
        self.sp_anzahl.setRange(2, vk.MAX_VERTRAEGE)
        self.sp_anzahl.setValue(START_ANZAHL)
        self.sp_anzahl.setSuffix(" Verträge")
        self.modus = QButtonGroup(self)
        for rb in (self.rb_kopie, self.rb_viele):
            self.modus.addButton(rb)
        zeile.addWidget(self.rb_kopie)
        zeile.addSpacing(16)
        zeile.addWidget(self.rb_viele)
        zeile.addWidget(self.sp_anzahl)
        zeile.addStretch(1)
        lay.addLayout(zeile)

        self.seiten = QStackedWidget()
        self.seiten.addWidget(self._seite_kopie())
        self.seiten.addWidget(self._seite_viele())
        lay.addWidget(self.seiten, 1)

        # gemeinsame Angaben
        allgemein = QGroupBox("Für die neuen Verträge")
        form = QFormLayout(allgemein)
        self.cb_status = QComboBox()
        for code in vk.STATUS:
            self.cb_status.addItem(STATUS_TEXT[code], code)
        self.dt_beginn = QDateEdit(_qdate(date.today()))
        self.dt_beginn.setCalendarPopup(True)
        self.dt_beginn.setDisplayFormat("dd.MM.yyyy")
        self.lbl_beginn = QLabel("Pachtbeginn:")
        self.chk_pruefen = QCheckBox("als „Klon – noch zu prüfen“ kennzeichnen (Ⓚ in der Vertragsliste)")
        self.chk_pruefen.setChecked(True)
        form.addRow("Status:", self.cb_status)
        form.addRow(self.lbl_beginn, self.dt_beginn)
        form.addRow("", self.chk_pruefen)
        lay.addWidget(allgemein)

        felder = QGroupBox("Aus dem Vertrag übernehmen (Vorgabe aus den Stammdaten)")
        raster = QGridLayout(felder)
        self.chk_felder: dict[str, QCheckBox] = {}
        vorgabe = set(self.dienst.felder())
        for i, f in enumerate(vk.FELDER):
            chk = QCheckBox(f.titel)
            chk.setChecked(f.code in vorgabe)
            chk.setToolTip(f.hinweis)
            if f.code == "vertragstext" and not self.u["hat_vertragstext"]:
                chk.setChecked(False)
                chk.setEnabled(False)
                chk.setToolTip("Der Vertrag hat keinen Entwurf im Vertragsgenerator.")
            chk.toggled.connect(lambda _a: self._anpassen())
            self.chk_felder[f.code] = chk
            raster.addWidget(chk, i // 2, i % 2)
        lay.addWidget(felder)

        self.lbl_hinweis = QLabel()
        self.lbl_hinweis.setWordWrap(True)
        lay.addWidget(self.lbl_hinweis)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Erstellen")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self.erstellen)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self.rb_kopie.setChecked(True)
        self.modus.buttonToggled.connect(lambda _b, an: an and self._anpassen())
        self.sp_anzahl.valueChanged.connect(lambda _n: self._zeilen_anpassen())
        self.sp_anzahl.valueChanged.connect(lambda _n: self.rb_viele.setChecked(True))
        self._zeilen_anpassen()
        self._anpassen()
        hilfe_einbauen(self, "vertrag-kopieren")

    # ------------------------------------------------------------------
    def _seite_kopie(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(0, 0, 0, 0)
        self.ed_nummer = QLineEdit(self.dienst.nummern(self.u["id"], 1)[0])
        zeile = QHBoxLayout()
        self.cb_paechter = PaechterAuswahl(self.parteien, self.u["paechter_id"])
        btn = QPushButton("+ Neuer Pächter")
        btn.setAutoDefault(False)
        btn.clicked.connect(lambda _c=False: self.neuer_paechter(self.cb_paechter))
        zeile.addWidget(self.cb_paechter, 1)
        zeile.addWidget(btn)
        form.addRow("Vertragsnummer:", self.ed_nummer)
        form.addRow("Pächter:", zeile)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        self.flaechen = QButtonGroup(self)
        self.rb_flaechen: dict[str, QRadioButton] = {}
        for code in (vk.UMGEHAENGT, vk.KOPIERT, vk.OHNE):
            rb = QRadioButton(vk.FLAECHEN_TEXT[code])
            rb.setEnabled(bool(self.u["lose"]) or code == vk.OHNE)
            self.flaechen.addButton(rb)
            self.rb_flaechen[code] = rb
            bl.addWidget(rb)
        self.rb_flaechen[vk.UMGEHAENGT if self.u["lose"] else vk.OHNE].setChecked(True)
        self.flaechen.buttonToggled.connect(lambda _b, an: an and self._anpassen())
        form.addRow("Pachtflächen:", box)
        # Dokumente übertragen (nicht kopieren): je Dokumentart, mit allen Versionen
        doks = QWidget()
        dl = QVBoxLayout(doks)
        dl.setContentsMargins(0, 0, 0, 0)
        self.chk_dokumente: dict[str, QCheckBox] = {}
        for d in self.dienst.dokumente(self.u["id"]):
            chk = QCheckBox(f"{d['bezeichnung']} ({d['anzahl']})" if d["anzahl"] > 1 else d["bezeichnung"])
            titel = [t for t in (d.get("titel") or []) if t]
            chk.setToolTip(("\n".join(titel[:10]) + "\n\n" if titel else "")
                           + "Wechselt mit allen Versionen zum neuen Vertrag.")
            chk.toggled.connect(lambda _a: self._anpassen())
            self.chk_dokumente[d["code"]] = chk
            dl.addWidget(chk)
        if not self.chk_dokumente:
            dl.addWidget(QLabel("– der Vertrag hat keine Dokumente –"))
        lbl = QLabel("Dokumente\nübertragen:")
        lbl.setToolTip("Die angehakten Dokumente wechseln zum neuen Vertrag – sie werden nicht kopiert und gehören "
                       "danach nur noch dem neuen Vertrag.")
        form.addRow(lbl, doks)
        return w

    def _seite_viele(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        hinweis = QLabel("Je Zeile ein neuer Vertrag – ohne Pachtflächen und Dokumente. Nummern und Pächter lassen sich ändern.")
        hinweis.setWordWrap(True)
        lay.addWidget(hinweis)
        self.tbl = QTableWidget(0, 2)
        self.tbl.setHorizontalHeaderLabels(["Vertragsnummer", "Pächter"])
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.verticalHeader().setVisible(True)
        lay.addWidget(self.tbl, 1)
        zeile = QHBoxLayout()
        self.btn_alle = QPushButton("Pächter der markierten Zeile für alle")
        self.btn_alle.clicked.connect(lambda _c=False: self.paechter_fuer_alle())
        self.btn_neu_paechter = QPushButton("+ Neuer Pächter für die markierte Zeile")
        self.btn_neu_paechter.clicked.connect(
            lambda _c=False: self.neuer_paechter(self.tbl.cellWidget(max(0, self.tbl.currentRow()), 1)))
        for b in (self.btn_alle, self.btn_neu_paechter):
            b.setAutoDefault(False)
            zeile.addWidget(b)
        zeile.addStretch(1)
        lay.addLayout(zeile)
        return w

    def _zeilen_anpassen(self):
        """Tabelle auf die gewählte Anzahl bringen; neue Zeilen erhalten freie Nummern."""
        alt = self.tbl.rowCount()
        n = self.sp_anzahl.value()
        if n < alt:
            self.tbl.setRowCount(n)
            return
        vergeben = self.dienst.vorhandene_nummern() | {self.tbl.item(r, 0).text() for r in range(alt)}
        neu = vk.nummern_vorschlag(self.u["vertragsnummer"], vergeben, n - alt)
        self.tbl.setRowCount(n)
        for r, nummer in zip(range(alt, n), neu):
            self.tbl.setItem(r, 0, QTableWidgetItem(nummer))
            self.tbl.setCellWidget(r, 1, PaechterAuswahl(self.parteien))

    def _anpassen(self):
        viele = self.rb_viele.isChecked()
        self.seiten.setCurrentIndex(1 if viele else 0)
        flaechen = vk.OHNE if viele else self.flaechen_wahl()
        umhaengen = flaechen == vk.UMGEHAENGT
        laufzeit = self.chk_felder["laufzeit"].isChecked()
        self.lbl_beginn.setText("Wechsel zum:" if umhaengen else "Pachtbeginn:")
        frei = umhaengen or not laufzeit
        if self.dt_beginn.isEnabled() and not frei:
            self._beginn_eigen = self.dt_beginn.date()  # eigene Angabe merken, solange die Laufzeit übernommen wird
            if self.u.get("pachtbeginn"):
                self.dt_beginn.setDate(_qdate(self.u["pachtbeginn"]))
        elif frei and not self.dt_beginn.isEnabled() and getattr(self, "_beginn_eigen", None):
            self.dt_beginn.setDate(self._beginn_eigen)
        self.dt_beginn.setEnabled(frei)
        self.dt_beginn.setToolTip("" if self.dt_beginn.isEnabled() else
                                  "Der Pachtbeginn wird aus dem Vertrag übernommen (Pachtbeginn und Pachtende).")
        if umhaengen:
            self.cb_status.setCurrentIndex(self.cb_status.findData("AKTIV"))
        elif viele:
            self.cb_status.setCurrentIndex(self.cb_status.findData("ENTWURF"))
        hinweise = []
        if umhaengen:
            hinweise.append(f"Die {len(self.u['lose'])} Pachtlos(e) enden zum Wechseltag im Vertrag "
                            f"{self.u['vertragsnummer']} und gehen ab diesem Tag an den neuen Vertrag über. "
                            f"{self.u['vertragsnummer']} endet am Vortag.")
        elif flaechen == vk.KOPIERT:
            hinweise.append("<span style='color:#b03a2e;'>Beide Verträge verpachten danach dieselben Flächen – die "
                            "Prüfung meldet eine Doppelverpachtung, bis Sie die Flächen anpassen.</span>")
        uebertragen = [] if viele else self.dokument_arten()
        if uebertragen:
            hinweise.append(f"Die angehakten Dokumente ({sum(1 for _ in uebertragen)} Dokumentart(en)) wechseln zum "
                            f"neuen Vertrag; {self.u['vertragsnummer']} behält sie nicht.")
        self.lbl_hinweis.setText(" ".join(hinweise))
        self.lbl_hinweis.setVisible(bool(hinweise))

    # ------------------------------------------------------------------
    def flaechen_wahl(self) -> str:
        return next((c for c, rb in self.rb_flaechen.items() if rb.isChecked()), vk.OHNE)

    def neuer_paechter(self, auswahl: PaechterAuswahl | None):
        dlg = ParteiDialog(self.ctx.repo, self)
        if dlg.exec_() != QDialog.Accepted or not dlg.created_partei_id:
            return
        self.parteien = _parteien(self.ctx.repo)
        kombis = [self.cb_paechter] + [self.tbl.cellWidget(r, 1) for r in range(self.tbl.rowCount())]
        for k in kombis:
            k.setzen(self.parteien, dlg.created_partei_id if k is auswahl else k.partei())

    def paechter_fuer_alle(self):
        r = self.tbl.currentRow()
        if r < 0:
            return
        pid = self.tbl.cellWidget(r, 1).partei()
        for i in range(self.tbl.rowCount()):
            self.tbl.cellWidget(i, 1).setzen(self.parteien, pid)

    def dokument_arten(self) -> list[str]:
        return [c for c, chk in getattr(self, "chk_dokumente", {}).items() if chk.isChecked()]

    def neue(self) -> list[dict]:
        if not self.rb_viele.isChecked():
            return [{"vertragsnummer": self.ed_nummer.text().strip(), "paechter_id": self.cb_paechter.partei()}]
        return [{"vertragsnummer": (self.tbl.item(r, 0).text() if self.tbl.item(r, 0) else "").strip(),
                 "paechter_id": self.tbl.cellWidget(r, 1).partei()} for r in range(self.tbl.rowCount())]

    def felder(self) -> list[str]:
        return [c for c, chk in self.chk_felder.items() if chk.isChecked() and chk.isEnabled()]

    def erstellen(self) -> list[int]:
        viele = self.rb_viele.isChecked()
        try:
            self.neue_ids = self.dienst.erstellen(
                self.u["id"], self.neue(), self.felder(), flaechen=vk.OHNE if viele else self.flaechen_wahl(),
                status=self.cb_status.currentData(), pachtbeginn=self.dt_beginn.date().toPyDate(),
                pruefen=self.chk_pruefen.isChecked(), bearbeiter=anmeldename(),
                dokument_arten=None if viele else self.dokument_arten())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Vertrag kopieren", str(exc).strip())
            return []
        self.accept()
        return self.neue_ids


class VertragKopieSeite(StammdatenSeite):
    """Stammdaten „Verträge“: Sortierung der Vertragsauswahl und welche Angaben beim Kopieren und Vervielfältigen
    aus dem Vertrag übernommen werden."""

    titel = "Verträge"

    def __init__(self, stammdaten, parent=None):
        super().__init__(stammdaten, parent)
        self.dienst = vk.VertragKopieService(stammdaten.db)
        lay = QVBoxLayout(self)
        grp = QGroupBox("Verträge in Auswahllisten sortieren")
        glay = QVBoxLayout(grp)
        self.rb_sortierung: dict[str, QRadioButton] = {}
        for code in (vs.PAECHTER, vs.NUMMER):
            rb = QRadioButton(vs.SORTIERUNG_TEXT[code])
            self.rb_sortierung[code] = rb
            glay.addWidget(rb)
        info = QLabel("Gilt für die Vertragsliste im Navigator, die Auswahl von Verträgen in den Dialogen und die "
                      "Auswahl beim Klick in die Karte.")
        info.setWordWrap(True)
        info.setStyleSheet("color: #555;")
        glay.addWidget(info)
        lay.addWidget(grp)

        grp = QGroupBox("Beim Kopieren und Vervielfältigen übernehmen")
        glay = QVBoxLayout(grp)
        hinweis = QLabel("Diese Angaben übernimmt „Vertrag kopieren …“ aus dem Ursprungsvertrag. Im Dialog lässt sich "
                         "die Auswahl je Vorgang ändern. Nicht übernommene Angaben erhalten die Vorgaben eines neuen "
                         "Vertrags (z. B. Pachtbeginn laut Dialog, unbefristet, jährliche Zahlung).")
        hinweis.setWordWrap(True)
        glay.addWidget(hinweis)
        self.chk: dict[str, QCheckBox] = {}
        for f in vk.FELDER:
            c = QCheckBox(f.titel)
            c.setToolTip(f.hinweis)
            self.chk[f.code] = c
            glay.addWidget(c)
        lay.addWidget(grp)
        lay.addStretch(1)

    def laden(self):
        self._sortierung = vs.lese_sortierung(self.stammdaten.db)
        self.rb_sortierung[self._sortierung].setChecked(True)
        try:
            self.dienst.ensure_schema()
            gewaehlt = set(self.dienst.felder())
        except Exception:  # noqa: BLE001 – Datenbank-Update steht aus
            for c in self.chk.values():
                c.setEnabled(False)
            return
        for code, c in self.chk.items():
            c.setChecked(code in gewaehlt)

    def sortierung(self) -> str:
        return next(c for c, rb in self.rb_sortierung.items() if rb.isChecked())

    def speichern(self) -> bool:
        if self.sortierung() != getattr(self, "_sortierung", None):  # nur Änderungen speichern
            vs.speichere_sortierung(self.stammdaten.db, self.sortierung())
            self._sortierung = self.sortierung()
        gewaehlt = [c for c, chk in self.chk.items() if chk.isChecked()]
        if all(c.isEnabled() for c in self.chk.values()) and gewaehlt != self.dienst.felder():
            self.dienst.set_felder(gewaehlt)
        return True


register_stammdaten_seite(VertragKopieSeite)
