# -*- coding: utf-8 -*-
"""
ConfigurableTable: kompakte, lesbare Tabelle für schmale Docks.

- Spalten haben eine Priorität: im Kartenmodus nur „Kernspalten“, im Datenmodus alle.
- Rechtsklick auf den Tabellenkopf blendet beliebige Spalten ein/aus (persistiert in QgsSettings).
- Breiten: an Inhalt angepasst, letzte sichtbare Spalte füllt den Rest; Volltext im Tooltip.
- Optional sortierbar (Klick auf den Spaltenkopf); Zahlen und Datumsangaben werden als solche sortiert.
"""

from dataclasses import dataclass
import re

from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtGui import QPainter
from qgis.PyQt.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QTableWidget, QTableWidgetItem

SETTINGS_PREFIX = "kommunal_pacht/ui/columns/"
_DATUM = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
_ZAHL = re.compile(r"^(-?[\d.]+(?:,\d+)?)\s*(?:%|€|ha|m²|ar|a)?$")


def sort_key(text: str):
    """Sortierschlüssel: Datum (TT.MM.JJJJ) und deutsche Zahlen (auch mit %, €, ha …) numerisch, sonst Text; Leeres zuletzt."""
    t = (text or "").strip()
    if not t:
        return (2, 0, "")
    m = _DATUM.match(t)
    if m:
        return (0, int(m.group(3) + m.group(2) + m.group(1)), "")
    z = _ZAHL.match(t)
    if z:
        try:
            return (0, float(z.group(1).replace(".", "").replace(",", ".")), "")
        except ValueError:
            pass
    return (1, 0, t.lower())


def zeichne_leer_text(ansicht: QAbstractItemView, text: str) -> None:
    """Hinweis in einer leeren Liste („leerer Zustand“, Issue #121): grau, umbrochen, oben mittig im Inhalt."""
    if not text:
        return
    maler = QPainter(ansicht.viewport())
    maler.setPen(ansicht.palette().color(ansicht.palette().Disabled, ansicht.palette().Text))
    rect = ansicht.viewport().rect().adjusted(12, 10, -12, -10)
    maler.drawText(rect, int(Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap), text)
    maler.end()


#: optionaler Sortierschlüssel einer Zelle (z. B. Bytes statt „1,2 MB“, Zeitstempel statt Text)
SORT_ROLLE = Qt.UserRole + 1


class _SortItem(QTableWidgetItem):
    def __lt__(self, other):
        a, b = self.data(SORT_ROLLE), other.data(SORT_ROLLE)
        if a is not None and b is not None:
            return a < b
        return sort_key(self.text()) < sort_key(other.text())


@dataclass
class ColumnDef:
    key: str
    title: str
    #: True = auch im (schmalen) Kartenmodus sichtbar
    core: bool = False
    #: rechtsbündig (Zahlen)
    numeric: bool = False
    #: füllt den verfügbaren Restplatz (Text wird mit … gekürzt, Volltext im Tooltip)
    stretch: bool = False


class ConfigurableTable(QTableWidget):
    """QTableWidget mit Spaltenauswahl, Modus-Abhängigkeit und Persistenz."""

    def __init__(self, table_id: str, columns: list[ColumnDef], parent=None):
        super().__init__(0, len(columns), parent)
        self.table_id = table_id
        self.columns = columns
        self.data_mode = False
        self._ausgeblendet: set[str] = set()  # fachlich nicht zutreffende Spalten (z. B. Pachtzins, #91)
        self._leer_text = ""  # Hinweis, solange die Liste leer ist (Issue #121)
        self.setHorizontalHeaderLabels([c.title for c in columns])
        self._sortierbar = False
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 8)
        self.setSortingEnabled(False)

        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(False)
        header.setHighlightSections(False)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._on_header_menu)
        header.setToolTip("Rechtsklick: Spalten ein-/ausblenden")
        self.apply_visibility()

    # --- Sichtbarkeit -----------------------------------------------------
    def _settings_key(self) -> str:
        return f"{SETTINGS_PREFIX}{self.table_id}/{'daten' if self.data_mode else 'karte'}"

    def _visible_keys(self) -> set[str]:
        stored = QSettings().value(self._settings_key(), None)
        if stored:
            if isinstance(stored, str):
                stored = [s for s in stored.split(",") if s]
            return set(stored)
        if self.data_mode:
            return {c.key for c in self.columns}
        return {c.key for c in self.columns if c.core}

    def set_data_mode(self, data_mode: bool):
        self.data_mode = data_mode
        self.apply_visibility()

    def apply_visibility(self):
        visible = self._visible_keys() - self._ausgeblendet
        for idx, col in enumerate(self.columns):
            self.setColumnHidden(idx, col.key not in visible and idx != 0)
        self.resize_columns()

    def set_ausgeblendet(self, keys: set[str]):
        """Spalten unabhängig von Daten-/Kartenmodus und Benutzerauswahl ausblenden."""
        if set(keys) != self._ausgeblendet:
            self._ausgeblendet = set(keys)
            self.apply_visibility()

    def resize_columns(self):
        """Kompakte Spalten an Inhalt, die `stretch`-Spalte (bzw. letzte sichtbare) füllt den Rest."""
        header = self.horizontalHeader()
        visible = [i for i in range(self.columnCount()) if not self.isColumnHidden(i)]
        if not visible:
            return
        stretch_idx = next((i for i in visible if self.columns[i].stretch), visible[-1])
        header.setStretchLastSection(False)
        others = 0
        for idx in visible:
            header.setSectionResizeMode(idx, QHeaderView.Interactive)
            self.resizeColumnToContents(idx)
            if self.columnWidth(idx) > 220:
                self.setColumnWidth(idx, 220)
            if idx != stretch_idx:
                others += self.columnWidth(idx)
        # Füllspalte nimmt den Restplatz (Text ggf. mit … gekürzt, Volltext im Tooltip).
        # Nur wenn dafür weniger als 90 px blieben: feste Breite + horizontales Scrollen.
        remaining = self.viewport().width() - others
        if remaining >= 90:
            header.setSectionResizeMode(stretch_idx, QHeaderView.Stretch)
        self._stretch_idx = stretch_idx

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.resize_columns()

    def _on_header_menu(self, pos):
        menu = QMenu(self)
        visible = self._visible_keys()
        for idx, col in enumerate(self.columns):
            act = menu.addAction(col.title)
            act.setCheckable(True)
            act.setChecked(not self.isColumnHidden(idx))
            act.setEnabled(idx != 0)
            act.setData(col.key)
        menu.addSeparator()
        act_reset = menu.addAction("Standardspalten wiederherstellen")
        chosen = menu.exec_(self.horizontalHeader().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_reset:
            QSettings().remove(self._settings_key())
        else:
            key = chosen.data()
            if chosen.isChecked():
                visible.add(key)
            else:
                visible.discard(key)
            QSettings().setValue(self._settings_key(), ",".join(sorted(visible)))
        self.apply_visibility()

    def set_leer_text(self, text: str) -> None:
        """Hinweis für den leeren Zustand, z. B. der nächste Schritt („Noch keine Pachtfläche – …“)."""
        if text != self._leer_text:
            self._leer_text = text
            self.viewport().update()

    def leer_text(self) -> str:
        return self._leer_text

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.rowCount() == 0:
            zeichne_leer_text(self, self._leer_text)

    def set_sortable(self, sortierbar: bool = True):
        """Sortieren per Klick auf den Spaltenkopf (Zahlen/Datum werden numerisch sortiert)."""
        self._sortierbar = sortierbar
        self.setSortingEnabled(sortierbar)
        if sortierbar:
            self.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)  # zunächst Reihenfolge der Daten

    # --- Befüllen ---------------------------------------------------------
    def set_rows(self, rows: list[list], payloads: list | None = None, highlight=None, dim=None,
                 sort_keys: list[list] | None = None):
        """
        rows:       Liste von Zeilen (Werte in Spaltenreihenfolge)
        payloads:   Objekt je Zeile, wird in Spalte 0 als UserRole abgelegt
        sort_keys:  optional je Zeile eine Liste von Sortierschlüsseln (None = nach dem Text sortieren)
        highlight:  optionale Funktion(index)->bool für Warn-Hervorhebung
        dim:        optionale Funktion(index)->bool für ausgegraute (historische) Zeilen
        """
        from qgis.PyQt.QtGui import QBrush, QColor, QFont

        self.setUpdatesEnabled(False)
        self.setSortingEnabled(False)  # beim Befüllen nicht umsortieren (Zeilenindex == Datenindex)
        self.clearContents()
        self.setRowCount(len(rows))
        warn_brush = QBrush(QColor(231, 76, 60, 60))  # halbtransparent -> hell & dunkel lesbar
        for r, values in enumerate(rows):
            is_warn = bool(highlight and highlight(r))
            is_dim = bool(dim and dim(r))
            for c, val in enumerate(values):
                text = "" if val is None else str(val)
                item = _SortItem(text)
                item.setToolTip(text)
                if self.columns[c].numeric:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c == 0 and payloads is not None:
                    item.setData(Qt.UserRole, payloads[r])
                if sort_keys is not None and c < len(sort_keys[r]) and sort_keys[r][c] is not None:
                    item.setData(SORT_ROLLE, sort_keys[r][c])
                if is_warn:
                    item.setBackground(warn_brush)
                    if c == 0:
                        f = QFont(item.font())
                        f.setBold(True)
                        item.setFont(f)
                if is_dim:
                    item.setForeground(self.palette().brush(self.palette().Disabled, self.palette().Text))
                self.setItem(r, c, item)
        if self._sortierbar:
            self.setSortingEnabled(True)  # wendet eine gewählte Sortierung erneut an
        self.setUpdatesEnabled(True)
        self.resize_columns()

    def selected_payload(self):
        row = self.currentRow()
        if row < 0:
            return None
        item = self.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def selected_payloads(self) -> list:
        """Payloads aller markierten Zeilen (Mehrfachauswahl) in Tabellenreihenfolge."""
        zeilen = sorted({i.row() for i in self.selectionModel().selectedRows()})
        return [self.item(r, 0).data(Qt.UserRole) for r in zeilen if self.item(r, 0)]

    def find_row(self, predicate) -> int:
        for r in range(self.rowCount()):
            item = self.item(r, 0)
            if item and predicate(item.data(Qt.UserRole)):
                return r
        return -1

    def select_and_show(self, row: int):
        if row < 0:
            return
        self.selectRow(row)
        item = self.item(row, 0)
        if item:
            self.scrollToItem(item, QAbstractItemView.PositionAtCenter)


def fmt_num(value, decimals: int = 2) -> str:
    """Deutsche Zahlendarstellung (1.234,56)."""
    try:
        s = f"{float(value or 0):,.{decimals}f}"
    except (TypeError, ValueError):
        return ""
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_betrag(value, decimals: int = 2) -> str:
    """Wie fmt_num, aber leer statt „0,00“, wenn kein Betrag erfasst ist (z. B. Jahrespacht, Issue #91)."""
    return "" if value is None else fmt_num(value, decimals)


def fmt_date(value) -> str:
    if not value:
        return ""
    try:
        return value.strftime("%d.%m.%Y")
    except AttributeError:
        return str(value)

