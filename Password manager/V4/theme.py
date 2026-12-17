"""
Light / dark theming for the whole application, expressed as one QSS
stylesheet per theme plus a small palette dict the card widgets pull colors
from directly (for things QSS can't easily target, like strength dots).
"""

PALETTES = {
    "dark": {
        "bg": "#1e1f26",
        "surface": "#2a2b36",
        "surface_alt": "#33343f",
        "border": "#3d3e4a",
        "text": "#eceef2",
        "text_muted": "#9a9caa",
        "accent": "#7c6bff",
        "accent_hover": "#6a58f5",
        "danger": "#f44336",
        "success": "#4CAF50",
        "warning": "#FF9800",
    },
    "light": {
        "bg": "#f5f6fa",
        "surface": "#ffffff",
        "surface_alt": "#eef0f5",
        "border": "#dcdfe6",
        "text": "#1c1d22",
        "text_muted": "#6b6d78",
        "accent": "#5b45ff",
        "accent_hover": "#4c38e6",
        "danger": "#d32f2f",
        "success": "#2e7d32",
        "warning": "#ef6c00",
    },
}


def build_stylesheet(theme: str) -> str:
    p = PALETTES[theme]
    return f"""
    QWidget {{
        background-color: {p['bg']};
        color: {p['text']};
        font-family: 'Segoe UI', 'Inter', sans-serif;
        font-size: 13px;
    }}
    QDialog, QMainWindow {{ background-color: {p['bg']}; }}

    #Sidebar {{
        background-color: {p['surface']};
        border-right: 1px solid {p['border']};
    }}
    #SidebarButton {{
        text-align: left;
        padding: 10px 14px;
        border-radius: 8px;
        border: none;
        background: transparent;
        color: {p['text']};
    }}
    #SidebarButton:hover {{ background-color: {p['surface_alt']}; }}
    #SidebarButton[active="true"] {{
        background-color: {p['accent']};
        color: white;
        font-weight: 600;
    }}

    #EntryCard {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 12px;
    }}
    #EntryCard:hover {{ border: 1px solid {p['accent']}; }}

    QLineEdit, QTextEdit, QComboBox, QSpinBox {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 8px 10px;
        color: {p['text']};
    }}
    QLineEdit:focus, QTextEdit:focus, QComboBox:focus {{
        border: 1px solid {p['accent']};
    }}

    QPushButton {{
        background-color: {p['surface_alt']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 8px 14px;
        color: {p['text']};
    }}
    QPushButton:hover {{ background-color: {p['border']}; }}
    QPushButton#PrimaryButton {{
        background-color: {p['accent']};
        color: white;
        border: none;
        font-weight: 600;
    }}
    QPushButton#PrimaryButton:hover {{ background-color: {p['accent_hover']}; }}
    QPushButton#DangerButton {{
        background-color: {p['danger']};
        color: white;
        border: none;
    }}

    QToolTip {{
        background-color: {p['surface_alt']};
        color: {p['text']};
        border: 1px solid {p['border']};
    }}

    #Toast {{
        background-color: {p['accent']};
        color: white;
        border-radius: 8px;
        padding: 8px 16px;
        font-weight: 600;
    }}

    QScrollArea {{ border: none; }}
    QGroupBox {{
        border: 1px solid {p['border']};
        border-radius: 10px;
        margin-top: 10px;
        padding-top: 14px;
        font-weight: 600;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 4px;
    }}

    #FilterChip {{
        border-radius: 14px;
        padding: 6px 14px;
        background-color: {p['surface_alt']};
        border: 1px solid {p['border']};
    }}
    #FilterChip[active="true"] {{
        background-color: {p['accent']};
        color: white;
    }}
    """


def strength_color(theme: str, score: int) -> str:
    p = PALETTES[theme]
    if score < 25:
        return p["danger"]
    if score < 50:
        return p["warning"]
    if score < 75:
        return "#FFC107"
    return p["success"]
