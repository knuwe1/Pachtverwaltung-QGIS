"""
Rich-Text maskieren (Issue #449): `esc` und eine Quelltextprüfung, dass Datenwerte in HTML-f-Strings der
Oberfläche nur maskiert stehen. Ohne QGIS und ohne Datenbank; das Laden von Bildern prüft test_ui_smoke.
"""
import ast
import re
import unittest
from pathlib import Path

from qgis_plugin.kommunal_pacht.core.richtext import esc

UI = Path(__file__).resolve().parent.parent / "qgis_plugin" / "kommunal_pacht" / "ui"
TAG = re.compile(r"</?(b|i|span|br|p|h[1-6]|table|tr|td|th|a|img|li|ul|small|code|pre)\b[^>]*>", re.I)
#: Namen, die auf Werte aus Datenbank, Dateien oder Fehlermeldungen hindeuten
DATEN = re.compile(r"\b(exc|fehler|paechter_name|vertragsnummer|los_bezeichnung|eigentuemer_alkis|bezeichnung|titel|"
                   r"name|text|grund|anlass|quelle|gemarkung_name|flurstuecksnummer_kurz|nachname_oder_firma)\b")


class EscTest(unittest.TestCase):
    def test_maskiert_html(self):
        self.assertEqual(esc('<img src="\\\\server\\x.png">'), "&lt;img src=&quot;\\\\server\\x.png&quot;&gt;")
        self.assertEqual(esc("Müller & Söhne <GbR>"), "Müller &amp; Söhne &lt;GbR&gt;")
        self.assertEqual(esc("O'Brien"), "O&#x27;Brien")

    def test_none_und_zahlen(self):
        self.assertEqual(esc(None), "")
        self.assertEqual(esc(12.5), "12.5")
        self.assertEqual(esc(ValueError("a<b")), "a&lt;b")


class QuelltextTest(unittest.TestCase):
    def test_datenwerte_in_html_f_strings_maskiert(self):
        """Regression: in f-Strings mit HTML-Tags stehen Datenwerte nur als esc(…)."""
        funde = []
        for p in sorted(UI.rglob("*.py")):
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if not isinstance(n, ast.JoinedStr):
                    continue
                konst = "".join(v.value for v in n.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
                if not TAG.search(konst):
                    continue
                for v in n.values:
                    if not isinstance(v, ast.FormattedValue):
                        continue
                    ausdruck = ast.unparse(v.value)
                    if DATEN.search(ausdruck) and not re.match(r"_?esc\(", ausdruck):
                        funde.append(f"{p.relative_to(UI)}:{n.lineno}: {ausdruck}")
        self.assertEqual(funde, [])


if __name__ == "__main__":
    unittest.main()
