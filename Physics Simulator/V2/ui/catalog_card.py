"""
catalog_card.py - one clickable object entry in the catalog grid:
custom-drawn icon on top, name + material underneath.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout
from physics.catalog import CatalogObject
from ui.icons import icon_pixmap
from ui.widgets import make_label


class CatalogCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, entry: CatalogObject, parent=None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("catalogCard")
        self.setFixedSize(132, 108)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(2)
        icon_label = QLabel()
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setPixmap(icon_pixmap(entry.icon, 46))
        layout.addWidget(icon_label)
        name = make_label(entry.name, "cardName")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(name)
        sub = make_label(entry.material, "cardSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(sub)
        layout.addStretch(1)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.entry.id)
        super().mousePressEvent(event)
