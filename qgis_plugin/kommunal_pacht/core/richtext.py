# -*- coding: utf-8 -*-
"""Rich-Text in Qt-Widgets (#449).

Labels, Meldungen und Textfelder deuten Text mit Tags als HTML. Werte aus der Datenbank, aus Dateien oder aus
Fehlermeldungen kommen deshalb nur maskiert (`esc`) in Rich-Text; sonst könnten sie die Anzeige verfälschen (etwa in
Lösch- und Zusammenführungsdialogen) oder Bilder nachladen. HTML, das das Plugin selbst erzeugt, bleibt unmaskiert.

Dokumente aus Vorlagen der Datenbank (Vertragstext) dürfen Bilder nur eingebettet enthalten (data-URI); Verweise auf
lokale Dateien oder Netzpfade (z. B. ``\\\\server\\bild.png``) lädt `sicheres_dokument` nicht.
"""

import html

#: einzige Quelle, aus der Rich-Text-Dokumente Bilder laden
ERLAUBTE_SCHEMATA = ("data",)


def esc(wert) -> str:
    """Wert als Text für Rich-Text: HTML-Sonderzeichen maskiert, None als ""."""
    return html.escape("" if wert is None else str(wert))


def ressource_erlaubt(url) -> bool:
    """Darf ein Rich-Text-Dokument diese Ressource laden? Nur eingebettete Daten (data-URI), keine Dateien und
    keine Netzpfade."""
    return url.scheme().lower() in ERLAUBTE_SCHEMATA


def _lade(basis, objekt, typ, url):
    return basis.loadResource(objekt, typ, url) if ressource_erlaubt(url) else None


_DOKUMENT = None


def sicheres_dokument(parent=None):
    """QTextDocument, das nur eingebettete Bilder lädt (auch als Dokument eines QTextEdit: dessen eigenes
    loadResource allein verhindert nicht, dass Qt lokale Dateien nachlädt)."""
    global _DOKUMENT
    if _DOKUMENT is None:
        from qgis.PyQt.QtGui import QTextDocument

        class SicheresDokument(QTextDocument):
            def loadResource(self, typ, url):
                return _lade(QTextDocument, self, typ, url)

        _DOKUMENT = SicheresDokument
    return _DOKUMENT(parent)
