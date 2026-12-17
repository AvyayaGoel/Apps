"""
widgets.py - reusable V2 controls: collapsible sections and spacious
labelled sliders (label + numeric box on one row, full-width slider below).

The slider is normalised to 1000 steps internally, so any range works with
the same feel; the numeric box always shows the exact value and can be typed.
"""
from __future__ import annotations

import math

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget,
)


class CollapsibleSection(QWidget):
    def __init__(self, title: str, parent=None, open_by_default: bool = True) -> None:
        super().__init__(parent)
        self._open = open_by_default
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.header = QPushButton(title)
        self.header.setObjectName("sectionHeader")
        self.header.setCheckable(True)
        self.header.setChecked(open_by_default)
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header.toggled.connect(self._on_toggled)
        layout.addWidget(self.header)
        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(2, 0, 2, 0)
        self.content_layout.setSpacing(10)
        layout.addWidget(self.content)
        self._apply()

    def _apply(self) -> None:
        self.content.setVisible(self._open)
        arrow = "▾" if self._open else "▸"
        title = self.header.text()
        # strip any existing arrow
        stripped = title[1:].strip() if title[:1] in ("▾", "▸") else title
        self.header.setText(f"{arrow}  {stripped}")

    def _on_toggled(self, checked: bool) -> None:
        self._open = checked
        self._apply()

    def set_open(self, value: bool) -> None:
        self._open = value
        self.header.setChecked(value)
        self._apply()

    def add(self, widget: QWidget) -> None:
        self.content_layout.addWidget(widget)

    def add_layout(self, layout) -> None:
        self.content_layout.addLayout(layout)

    def add_stretch(self) -> None:
        self.content_layout.addStretch(1)


class LabeledSlider(QWidget):
    value_changed = pyqtSignal(float)

    def __init__(
            self,
            label: str,
            minimum: float,
            maximum: float,
            value: float,
            step: float = 0.01,
            decimals: int = 2,
            unit: str = "",
            spin_step: float | None = None,
            logarithmic: bool = False,
            parent=None,
    ) -> None:
        super().__init__(parent)
        self._min = float(minimum)
        self._max = float(maximum)
        self._log = logarithmic
        self._syncing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.label = QLabel(label)
        row.addWidget(self.label)
        row.addStretch(1)
        self.spin = QDoubleSpinBox()
        self.spin.setRange(self._min, self._max)
        self.spin.setDecimals(decimals)
        self.spin.setSingleStep(spin_step if spin_step is not None else step)
        if unit:
            self.spin.setSuffix(f" {unit}")
        self.spin.setFixedWidth(96 if not unit else (132 if len(unit) > 3 or decimals > 2 else 118))
        self.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.spin.valueChanged.connect(self._on_spin)
        row.addWidget(self.spin)
        layout.addLayout(row)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setSingleStep(1)
        self.slider.valueChanged.connect(self._on_slider)
        layout.addWidget(self.slider)

        self.set_value(value)

    def _to_slider(self, v: float) -> int:
        if self._max == self._min:
            return 0
        if self._log:
            lo = self._min if self._min > 0 else 0.001
            if v <= lo:
                return 0
            frac = (math.log(v) - math.log(lo)) / (math.log(self._max) - math.log(lo))
        else:
            frac = (v - self._min) / (self._max - self._min)
        return max(0, min(1000, round(frac * 1000)))

    def _from_slider(self, pos: int) -> float:
        if self._log:
            if pos <= 0:
                return self._min
            lo = self._min if self._min > 0 else 0.001
            frac = pos / 1000.0
            return math.exp(math.log(lo) + frac * (math.log(self._max) - math.log(lo)))
        return self._min + (pos / 1000.0) * (self._max - self._min)

    def _on_spin(self, v: float) -> None:
        if self._syncing:
            return
        self._syncing = True
        self.slider.setValue(self._to_slider(v))
        self._syncing = False
        self.value_changed.emit(float(v))

    def _on_slider(self, pos: int) -> None:
        if self._syncing:
            return
        v = self._from_slider(pos)
        self._syncing = True
        self.spin.setValue(v)
        self._syncing = False
        self.value_changed.emit(float(v))

    def set_value(self, v: float) -> None:
        v = max(self._min, min(self._max, float(v)))
        self._syncing = True
        self.spin.setValue(v)
        self.slider.setValue(self._to_slider(v))
        self._syncing = False

    def value(self) -> float:
        return float(self.spin.value())

    def set_range(self, minimum: float, maximum: float) -> None:
        self._min, self._max = float(minimum), float(maximum)
        self.spin.setRange(self._min, self._max)
        self.set_value(self.value())


class Vector3Control(QWidget):
    values_changed = pyqtSignal(tuple)

    def __init__(
            self,
            labels: tuple[str, str, str],
            ranges: tuple[tuple[float, float], tuple[float, float], tuple[float, float]],
            values: tuple[float, float, float],
            step: float = 0.05,
            decimals: int = 2,
            unit: str = "",
            parent=None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.sliders: list[LabeledSlider] = []
        for i in range(3):
            s = LabeledSlider(labels[i], ranges[i][0], ranges[i][1], values[i], step=step, decimals=decimals, unit=unit)
            s.value_changed.connect(self._emit)
            layout.addWidget(s)
            self.sliders.append(s)

    def _emit(self) -> None:
        self.values_changed.emit(self.values())

    def values(self) -> tuple[float, float, float]:
        return (self.sliders[0].value(), self.sliders[1].value(), self.sliders[2].value())

    def set_values(self, values: tuple[float, float, float]) -> None:
        for s, v in zip(self.sliders, values):
            s.set_value(v)


def make_label(text: str, object_name: str | None = None, parent=None) -> QLabel:
    label = QLabel(text, parent)
    if object_name:
        label.setObjectName(object_name)
    label.setWordWrap(True)
    return label
