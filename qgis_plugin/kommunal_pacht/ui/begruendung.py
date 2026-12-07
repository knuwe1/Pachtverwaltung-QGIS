# -*- coding: utf-8 -*-
"""
Einheitliche Begründung für Aktionen der Vorgänge: Ob eine Begründung nötig ist, steht im Aktionskatalog
(Stammdaten → Vorgänge, pacht.vorgang_aktionsart). Ist sie für eine der Aktionen **Pflicht**, fragt
`begruendung_einholen` danach; sonst wird nicht gefragt. Die Begründung gelangt über `db.sitzung(grund=…)` in alle
Vorgangseinträge, die beim Speichern entstehen.

Beispiel::

    grund = begruendung_einholen(self, db, ["VERTRAG_STATUS"], "Vertrag PV-1 speichern")
    if grund is None:      # abgebrochen
        return
    with db.sitzung(grund=grund):
        repo.save_vertrag(daten)
"""

from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from pachtkern import vorgang as vg
from ..core.richtext import esc
from .hilfe_fenster import hilfe_einbauen


class BegruendungDialog(QDialog):
    def __init__(self, aktionen: list[str], anlass: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Begründung")
        self.resize(520, 220)
        lay = QVBoxLayout(self)
        text = (f"<b>{esc(anlass)}</b><br>" if anlass else "") + "Für diese Aktion ist eine <b>Begründung</b> vorgeschrieben " \
            "(Stammdaten → Vorgänge): " + ", ".join(esc(a) for a in aktionen) + ". Sie steht im Vorgang."
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        self.ed = QPlainTextEdit()
        self.ed.setPlaceholderText("z. B. „Schreiben des Pächters vom …“, „Beschluss des Gemeinderats vom …“")
        self.ed.textChanged.connect(self._knoepfe)
        lay.addWidget(self.ed, 1)
        self.knoepfe = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.knoepfe.button(QDialogButtonBox.Ok).setText("Speichern")
        self.knoepfe.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.knoepfe.accepted.connect(self.accept)
        self.knoepfe.rejected.connect(self.reject)
        lay.addWidget(self.knoepfe)
        hilfe_einbauen(self, "vorgang")
        self._knoepfe()

    def _knoepfe(self):
        self.knoepfe.button(QDialogButtonBox.Ok).setEnabled(bool(self.text()))

    def text(self) -> str:
        return self.ed.toPlainText().strip()


def begruendung_einholen(parent, db, codes, anlass: str = "") -> str | None:
    """Begründung, falls der Katalog sie für eine der Aktionen vorschreibt: der Text; "" ohne Pflicht (bzw. wenn der
    Katalog nicht verfügbar ist); None, wenn abgebrochen."""
    try:
        stufe, namen = vg.VorgangService(db).begruendung(codes)
    except Exception:  # noqa: BLE001 – ohne Vorgänge (Datenbank-Update steht aus) keine Pflicht
        return ""
    if stufe != vg.PFLICHT:
        return ""
    dlg = BegruendungDialog(namen, anlass, parent)
    return dlg.text() if dlg.exec_() == QDialog.Accepted else None


#: Hinweis für gesperrte Löschfunktionen (Core #9)
NUR_VERWALTUNG = "Verträge und Pächter endgültig löschen darf nur die Verwaltung (Datenbankrolle pacht_verwaltung)."


def darf_loeschen(db) -> bool:
    """Darf die Anmeldung Verträge und Pächter endgültig löschen (Core #9)? Im Zweifel ja – entschieden wird in der
    Datenbank."""
    try:
        from pachtkern import rechte
        return rechte.darf_loeschen(db)
    except Exception:  # noqa: BLE001 – ältere Kerne ohne darf_loeschen bzw. keine Verbindung
        return True
