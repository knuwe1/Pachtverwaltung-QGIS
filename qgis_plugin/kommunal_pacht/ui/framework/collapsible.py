# -*- coding: utf-8 -*-
"""Einklappbarer Abschnitt (Progressive Disclosure) mit persistiertem Zustand."""

from qgis.PyQt.QtCore import QSettings, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QSizePolicy, QToolButton, QVBoxLayout, QWidget

SETTINGS_PREFIX = "kommunal_pacht/ui/sections/"


class CollapsibleSection(QWidget):
    """Überschrift mit ▸/▾-Pfeil; Inhalt wird bei Bedarf eingeblendet."""

    toggled = pyqtSignal(bool)

    def __init__(self, section_id: str, title: str, content: QWidget, expanded: bool = False, parent=None):
        super().__init__(parent)
        self.section_id = section_id
        self.content = content
        stored = QSettings().value(SETTINGS_PREFIX + section_id, None)
        if stored is not None:
            expanded = str(stored).lower() in ("true", "1")

        self.btn = QToolButton()
        self.btn.setText(title)
        self.btn.setCheckable(True)
        self.btn.setChecked(expanded)
        self.btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.btn.setAutoRaise(True)
        self.btn.setStyleSheet("QToolButton { font-weight: bold; border: none; }")
        self.btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn.toggled.connect(self._on_toggled)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(self.btn)
        lay.addWidget(content)
        content.setVisible(expanded)

    def set_title(self, title: str):
        self.btn.setText(title)

    def is_expanded(self) -> bool:
        return self.btn.isChecked()

    def set_expanded(self, expanded: bool):
        self.btn.setChecked(expanded)

    def _on_toggled(self, checked: bool):
        self.btn.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
        self.content.setVisible(checked)
        QSettings().setValue(SETTINGS_PREFIX + self.section_id, checked)
        self.toggled.emit(checked)

