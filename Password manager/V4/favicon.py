"""
Best-effort favicon fetching for entry cards, with an on-disk cache and a
generated initial-letter fallback icon when offline or the site has none.
"""
from __future__ import annotations

import hashlib
import os
import re

from PyQt6.QtCore import QUrl
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap, QPainter, QColor, QFont
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from constants import APP_DATA_DIR

CACHE_DIR = os.path.join(APP_DATA_DIR, "favicon_cache")
os.makedirs(CACHE_DIR, exist_ok=True)

_PALETTE = ["#7c6bff", "#4CAF50", "#FF9800", "#2196F3", "#f44336", "#9C27B0", "#009688"]


def _domain_from_site(site: str) -> str:
    site = site.strip().lower()
    site = re.sub(r"^https?://", "", site)
    site = site.split("/")[0]
    if "." not in site:
        site = f"{site}.com"
    return site


def _cache_path(domain: str) -> str:
    h = hashlib.sha256(domain.encode()).hexdigest()[:16]
    return os.path.join(CACHE_DIR, f"{h}.png")


def fallback_icon(site: str, size: int = 40) -> QPixmap:
    letter = (site.strip()[:1] or "?").upper()
    color = QColor(_PALETTE[sum(map(ord, site)) % len(_PALETTE)])
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(color)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(0, 0, size, size, size // 4, size // 4)
    painter.setPen(QColor("white"))
    font = QFont("Segoe UI", int(size * 0.45), QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, letter)
    painter.end()
    return pix


class FaviconLoader:
    """Fetches favicons asynchronously via QNetworkAccessManager and invokes
    a callback with a QPixmap once ready. Falls back silently on any error;
    the caller should already be showing `fallback_icon` while waiting."""

    def __init__(self):
        self._manager = QNetworkAccessManager()
        self._replies = []

    def load(self, site: str, size: int, on_ready) -> None:
        domain = _domain_from_site(site)
        cache_file = _cache_path(domain)
        if os.path.exists(cache_file):
            pix = QPixmap(cache_file)
            if not pix.isNull():
                on_ready(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation))
                return

        url = f"https://www.google.com/s2/favicons?sz={size * 2}&domain={domain}"
        request = QNetworkRequest(QUrl(url))
        reply = self._manager.get(request)
        self._replies.append(reply)

        def _finished():
            try:
                data = reply.readAll()
                pix = QPixmap()
                if reply.error().value == 0 and pix.loadFromData(data.data()):
                    pix.save(cache_file, "PNG")
                    on_ready(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
                else:
                    on_ready(fallback_icon(site, size))
            except (OSError, RuntimeError):
                on_ready(fallback_icon(site, size))
            finally:
                self._replies.remove(reply)
                reply.deleteLater()

        reply.finished.connect(_finished)
