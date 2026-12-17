from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QGraphicsOpacityEffect, QSizePolicy,
)

from database import Entry
from favicon import FaviconLoader, fallback_icon
from password_generator import strength_label
from theme import strength_color

_favicon_loader = None


def _get_favicon_loader() -> FaviconLoader:
    # Lazily constructed: QNetworkAccessManager must not be created before
    # a QApplication instance exists, but this module can be imported first.
    global _favicon_loader
    if _favicon_loader is None:
        _favicon_loader = FaviconLoader()
    return _favicon_loader


class SidebarButton(QPushButton):
    def __init__(self, key: str, label: str, icon_char: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("SidebarButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._icon_char = icon_char
        self._label = label
        self.set_expanded(True)
        self.setProperty("active", False)

    def set_expanded(self, expanded: bool) -> None:
        self.setText(f"  {self._icon_char}   {self._label}" if expanded else self._icon_char)
        self.setToolTip(self._label if not expanded else "")

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class FilterChip(QPushButton):
    def __init__(self, key: str, label: str, parent=None):
        super().__init__(label, parent)
        self.key = key
        self.setObjectName("FilterChip")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_active(self, active: bool) -> None:
        self.setChecked(active)
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class Toast(QLabel):
    """Small self-dismissing 'Copied!' style notification."""

    def __init__(self, parent, text: str):
        super().__init__(text, parent)
        self.setObjectName("Toast")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.adjustSize()
        self._position()
        self.show()
        self.raise_()
        QTimer.singleShot(1400, self._fade_out)

    def _position(self):
        parent = self.parentWidget()
        if parent:
            x = parent.width() - self.width() - 24
            y = parent.height() - self.height() - 24
            self.move(max(x, 8), max(y, 8))

    def _fade_out(self):
        effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(effect)
        from PyQt6.QtCore import QPropertyAnimation
        self._anim = QPropertyAnimation(effect, b"opacity")
        self._anim.setDuration(300)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.finished.connect(self.deleteLater)
        self._anim.start()


class EntryCard(QFrame):
    copy_username = pyqtSignal(int)
    copy_password_sig = pyqtSignal(int)
    edit_requested = pyqtSignal(int)
    delete_requested = pyqtSignal(int)
    favorite_toggled = pyqtSignal(int, bool)

    def __init__(self, entry: Entry, theme: str, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.theme = theme
        self.setObjectName("EntryCard")
        self.setFixedSize(264, 190)
        self.setMouseTracking(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(8)

        top = QHBoxLayout()
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(36, 36)
        self.icon_label.setPixmap(fallback_icon(entry.site, 36))
        top.addWidget(self.icon_label)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        site_label = QLabel(entry.site)
        site_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        user_label = QLabel(entry.username or entry.email or "—")
        user_label.setStyleSheet("color: gray; font-size: 11px;")
        title_box.addWidget(site_label)
        title_box.addWidget(user_label)
        top.addLayout(title_box, 1)

        fav_btn = QPushButton("★" if entry.favorite else "☆")
        fav_btn.setFlat(True)
        fav_btn.setFixedSize(24, 24)
        entry_id = entry.id
        fav_btn.clicked.connect(
            lambda: entry_id is not None and self.favorite_toggled.emit(entry_id, not entry.favorite)
        )
        top.addWidget(fav_btn)
        outer.addLayout(top)

        # Category / notes strip -- fills the middle instead of leaving it
        # empty, and gives a hint of what's in the entry without opening it.
        meta_parts = [entry.category] if entry.category else []
        if entry.notes:
            snippet = entry.notes.strip().splitlines()[0][:40]
            if snippet:
                meta_parts.append(snippet)
        meta_label = QLabel(" · ".join(meta_parts) if meta_parts else " ")
        meta_label.setStyleSheet("color: gray; font-size: 11px;")
        meta_label.setWordWrap(True)
        outer.addWidget(meta_label, 1)

        label, _ = strength_label(entry.strength_score)
        strength_row = QHBoxLayout()
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {strength_color(theme, entry.strength_score)}; font-size: 14px;")
        strength_row.addWidget(dot)
        strength_row.addWidget(QLabel(label))
        strength_row.addStretch()
        outer.addLayout(strength_row)

        self.hover_row = QHBoxLayout()
        self.hover_row.setSpacing(6)
        copy_user_btn = QPushButton("Copy User")
        copy_user_btn.setToolTip("Copy username")
        copy_user_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        copy_user_btn.clicked.connect(
            lambda: entry_id is not None and self.copy_username.emit(entry_id)
        )
        copy_pass_btn = QPushButton("Copy Pass")
        copy_pass_btn.setToolTip("Copy password")
        copy_pass_btn.setObjectName("PrimaryButton")
        copy_pass_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        copy_pass_btn.clicked.connect(
            lambda: entry_id is not None and self.copy_password_sig.emit(entry_id)
        )
        edit_btn = QPushButton("✎")
        edit_btn.setToolTip("Edit entry")
        edit_btn.setFixedWidth(36)
        edit_btn.clicked.connect(
            lambda: entry_id is not None and self.edit_requested.emit(entry_id)
        )
        del_btn = QPushButton("🗑")
        del_btn.setToolTip("Move to Trash")
        del_btn.setFixedWidth(36)
        del_btn.clicked.connect(
            lambda: entry_id is not None and self.delete_requested.emit(entry_id)
        )
        for w in (copy_user_btn, copy_pass_btn, edit_btn, del_btn):
            self.hover_row.addWidget(w)
        outer.addLayout(self.hover_row)

        _get_favicon_loader().load(entry.site, 36, self._set_icon)

    def _set_icon(self, pixmap):
        self.icon_label.setPixmap(pixmap)
