"""
style.py - the V2 theme: floating dark-glass cards over an immersive canvas.

V2 has no permanent sidebars. Panels, the inspector, the tool dock, the
transport pill and telemetry chips are all floating cards with generous
padding (16-20px), 14px type and large hit targets. The stylesheet is the
single place that defines that look.
"""

STYLESHEET = """
QMainWindow {
    background: #0d1117;
    color: #e9eff7;
    font-family: "Segoe UI", "Inter", "Helvetica Neue", sans-serif;
    font-size: 14px;
}
QWidget {
    color: #e9eff7;
    font-family: "Segoe UI", "Inter", "Helvetica Neue", sans-serif;
    font-size: 14px;
}
QWidget#viewportCanvas { background: #0d1117; }
QLabel, QSlider, QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }

/* ---------------------------------------------------------- floating cards */
QFrame#floatingCard, QFrame#inspectorCard {
    background-color: rgba(20, 26, 38, 0.97);
    border: 1px solid #2e3a50;
    border-radius: 18px;
}
QFrame#pillBar, QFrame#brandChip, QFrame#rail, QFrame#dockBar {
    background-color: rgba(20, 26, 38, 0.94);
    border: 1px solid #2e3a50;
    border-radius: 16px;
}
QFrame#telemetryChip, QFrame#hintChip {
    background-color: rgba(16, 21, 31, 0.88);
    border: 1px solid #26334a;
    border-radius: 12px;
}
QFrame#envCardFrame {
    background-color: #1b2434;
    border: 1px solid #2b3850;
    border-radius: 14px;
}
QFrame#springSettingsCard {
    background-color: #151e2d;
    border: 1px solid #2b3850;
    border-radius: 12px;
}
QFrame#springTelemetryOverlay {
    background-color: #151e2d;
    border: 1px solid #43536b;
    border-radius: 12px;
}
QFrame#dividerV, QFrame#dividerH {
    background: #2b3850;
    border: none;
}

/* ------------------------------------------------------------------ labels */
QLabel#panelTitle { font-size: 16px; font-weight: 700; color: #f2f6fc; }
QLabel#brandTitle { font-size: 14px; font-weight: 700; color: #f2f6fc; letter-spacing: 1px; }
QLabel#brandSub { font-size: 11px; color: #8fa2bc; }
QLabel#muted { color: #93a3bb; font-size: 12px; }
QLabel#statLabel { color: #8fa2bc; font-size: 11px; }
QLabel#statValue { color: #f2f6fc; font-size: 19px; font-weight: 700; }
QLabel#chipText { color: #c9d6e8; font-size: 12px; }
QLabel#hintText { color: #a9bcd4; font-size: 12px; }
QLabel#bodyTitle { font-size: 16px; font-weight: 700; }
QFrame#catalogCard {
    background: #1b2434;
    border: 1px solid #2b3850;
    border-radius: 14px;
}
QFrame#catalogCard:hover { background: #243148; border-color: #41597d; }
QFrame#catalogCard[selected="true"] { background: #24365a; border: 2px solid #5b93f5; }
QLabel#cardName { font-size: 13px; font-weight: 700; color: #f2f6fc; background: transparent; }
QLabel#cardSub { font-size: 11px; color: #93a3bb; background: transparent; }
QLabel#statRowLabel { font-size: 12px; color: #93a3bb; background: transparent; }
QLabel#statRowValue { font-size: 13px; font-weight: 600; color: #e9eff7; background: transparent; }

/* ----------------------------------------------------------------- buttons */
QPushButton {
    background: #232e42;
    border: 1px solid #33445f;
    border-radius: 10px;
    padding: 7px 14px;
    min-height: 32px;
    color: #e9eff7;
    font-size: 13px;
}
QPushButton:hover { background: #2b3a54; border-color: #41597d; }
QPushButton:pressed { background: #1c2740; }
QPushButton:disabled { color: #64748c; background: #1a2231; border-color: #26334a; }
QPushButton:checked {
    background: #2f6fe4;
    border-color: #5b93f5;
    color: #ffffff;
}
QPushButton#playButton {
    background: #2f7cf6;
    border-color: #5b93f5;
    color: white;
    font-weight: 700;
    border-radius: 12px;
    min-width: 92px;
    min-height: 38px;
}
QPushButton#playButton:hover { background: #3c8bff; }
QPushButton#dangerButton:hover { background: #5a2b33; border-color: #8c4250; }
QPushButton#cancelButton {
    background: #5a2b33;
    border: 1px solid #8c4250;
    color: #ffd9de;
    border-radius: 10px;
    min-height: 30px;
    padding: 4px 12px;
    font-weight: 600;
}
QPushButton#cancelButton:hover { background: #6e3641; border-color: #a85464; }
QPushButton#railButton {
    min-width: 52px;
    min-height: 46px;
    padding: 4px 2px;
    font-size: 10px;
    border-radius: 12px;
    background: transparent;
    border: 1px solid transparent;
}
QPushButton#railButton:hover { background: #243148; }
QPushButton#railButton:checked { background: #2f6fe4; border-color: #5b93f5; color: white; }
QPushButton#dockButton {
    min-width: 66px;
    min-height: 50px;
    padding: 4px 6px;
    font-size: 11px;
    border-radius: 12px;
    background: transparent;
    border: 1px solid transparent;
}
QPushButton#dockButton:hover { background: #243148; }
QPushButton#dockButton:checked { background: #2f6fe4; border-color: #5b93f5; color: white; }
QPushButton#dockButton:disabled { background: transparent; border-color: transparent; color: #54657d; }
QPushButton#shapeCard {
    min-height: 92px;
    border-radius: 14px;
    font-size: 12px;
    padding: 10px 4px;
    background: #1b2434;
}
QPushButton#shapeCard:checked { background: #2f6fe4; border-color: #6ea2ff; }
QPushButton#envButton {
    text-align: left;
    min-height: 64px;
    border-radius: 14px;
    padding: 10px 14px;
    background: #1b2434;
}
QPushButton#envButton:checked { background: #24365a; border-color: #5b93f5; }
QPushButton#sectionHeader {
    text-align: left;
    background: transparent;
    border: none;
    font-weight: 700;
    font-size: 13px;
    color: #cfe0f5;
    min-height: 30px;
    padding: 2px 0px;
}
QPushButton#sectionHeader:hover { background: transparent; color: #ffffff; }
QPushButton#iconButton {
    min-width: 32px;
    min-height: 30px;
    padding: 2px 6px;
    border-radius: 9px;
    background: transparent;
    border: none;
    font-size: 13px;
}
QPushButton#iconButton:hover { background: #2b3a54; }
QPushButton#viewButton {
    min-width: 52px;
    min-height: 32px;
    padding: 4px 8px;
    font-size: 12px;
    border-radius: 10px;
    background: transparent;
    border: 1px solid transparent;
}
QPushButton#viewButton:hover { background: #243148; }
QPushButton#viewButton:checked { background: #2f6fe4; border-color: #5b93f5; color: #ffffff; }

/* ------------------------------------------------------------------ inputs */
QComboBox {
    background: #1b2434;
    border: 1px solid #33445f;
    border-radius: 10px;
    padding: 6px 10px;
    min-height: 32px;
    color: #e9eff7;
    font-size: 13px;
}
QComboBox:hover { border-color: #41597d; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: #1b2434;
    border: 1px solid #33445f;
    border-radius: 10px;
    padding: 6px;
    selection-background-color: #2f6fe4;
    outline: none;
}
QDoubleSpinBox, QSpinBox {
    background: #141b28;
    border: 1px solid #2b3850;
    border-radius: 8px;
    padding: 4px 8px;
    min-height: 28px;
    color: #e9eff7;
    font-size: 13px;
}
QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus { border-color: #5b93f5; }
QCheckBox { spacing: 8px; font-size: 13px; }
QCheckBox::indicator {
    width: 18px; height: 18px;
    border-radius: 5px;
    border: 1px solid #41597d;
    background: #141b28;
}
QCheckBox::indicator:checked { background: #2f6fe4; border-color: #5b93f5; }

QSlider::groove:horizontal {
    height: 4px;
    background: #33445f;
    border: none;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #e8f1fc;
    border: 2px solid #5b93f5;
    width: 14px;
    height: 14px;
    margin: -5px 0px;
    border-radius: 7px;
}
QSlider::handle:horizontal:hover { background: #ffffff; }
QSlider::sub-page:horizontal { background: #5b93f5; border: none; border-radius: 2px; }
QSlider::add-page:horizontal { background: #33445f; border: none; border-radius: 2px; }
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button,
QSpinBox::up-button, QSpinBox::down-button {
    width: 0px;
    border: none;
    background: transparent;
}
QDoubleSpinBox::up-arrow, QDoubleSpinBox::down-arrow,
QSpinBox::up-arrow, QSpinBox::down-arrow {
    width: 0px;
    height: 0px;
}

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 4px 2px;
}
QScrollBar::handle:vertical {
    background: #33445f;
    border-radius: 5px;
    min-height: 36px;
}
QScrollBar::handle:vertical:hover { background: #41597d; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
QScrollBar:horizontal { height: 0px; }

QStatusBar { background: transparent; border: none; }
"""
