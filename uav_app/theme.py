"""Application theming: colour palettes and the generated Qt stylesheet.

A single accent-driven palette is defined per theme; the stylesheet is built
from it so colours only ever need changing in one place.
"""

import os
import tempfile
from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QSettings, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QPixmap

ORG_NAME = "UAVDesign"
APP_NAME = "UAVDesignOrganizer"


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str          # window background
    surface: str     # panels, group boxes
    surface_alt: str # inputs, list rows
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_text: str
    success: str
    warning: str
    danger: str


DARK = Palette(
    name="dark",
    bg="#1b1f26",
    surface="#232830",
    surface_alt="#2b313b",
    border="#39414d",
    text="#e6e9ee",
    muted="#98a2b0",
    accent="#4a90e2",
    accent_hover="#5ea1ef",
    accent_text="#ffffff",
    success="#41b957",
    warning="#d9a323",
    danger="#e5534b",
)

LIGHT = Palette(
    name="light",
    bg="#f4f6f9",
    surface="#ffffff",
    surface_alt="#eef1f5",
    border="#d3d9e0",
    text="#1f2328",
    muted="#5f6b7a",
    accent="#2f6fd0",
    accent_hover="#3d7fe0",
    accent_text="#ffffff",
    success="#1f8b3a",
    warning="#9a6700",
    danger="#c0392b",
)

THEMES = {"dark": DARK, "light": LIGHT}


def _draw_icons(p: Palette) -> str:
    """Draw the arrows and tick the stylesheet needs; returns their folder.

    A stylesheet can only take these from files, and drawing them keeps the
    colours in the palette above. Returns "" if they cannot be written.
    """
    shapes = {
        f"down-{p.name}.png": (p.muted, [(4, 11), (16, 23), (28, 11)]),
        f"up-{p.name}.png": (p.muted, [(4, 21), (16, 9), (28, 21)]),
        "check.png": ("#ffffff", [(7, 17), (13, 23), (25, 9)]),
    }
    folder = os.path.join(tempfile.gettempdir(), "uav_design_organizer_icons")
    try:
        os.makedirs(folder, exist_ok=True)
        for name, (colour, points) in shapes.items():
            pixmap = QPixmap(32, 32)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(colour), 4, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline([QPointF(x, y) for x, y in points])
            painter.end()
            pixmap.save(os.path.join(folder, name))
    except OSError:
        pass
    return folder.replace("\\", "/")


def qt_palette(p: Palette) -> QPalette:
    """Colours for everything the stylesheet does not name explicitly."""
    palette = QPalette()
    role = QPalette.ColorRole
    for key, colour in ((role.Window, p.bg), (role.WindowText, p.text), (role.Base, p.surface),
                        (role.AlternateBase, p.surface_alt), (role.Text, p.text),
                        (role.Button, p.surface_alt), (role.ButtonText, p.text),
                        (role.BrightText, p.danger), (role.Highlight, p.accent),
                        (role.HighlightedText, p.accent_text), (role.Link, p.accent),
                        (role.PlaceholderText, p.muted), (role.ToolTipBase, p.surface),
                        (role.ToolTipText, p.text), (role.Mid, p.border), (role.Dark, p.border),
                        (role.Light, p.surface_alt), (role.Midlight, p.surface_alt)):
        palette.setColor(key, QColor(colour))
    for key in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, key, QColor(p.muted))
    return palette


def build_stylesheet(p: Palette, icons: str = "") -> str:
    return f"""
/* Backgrounds come from the palette (see qt_palette). Setting one on QWidget
   would paint a patch of the window colour behind every label inside a panel. */
QWidget {{ font-size: 13px; }}

QMainWindow, QDialog {{ background-color: {p.bg}; }}

/* ---------- Menus & status ---------- */
QMenuBar {{
    background-color: {p.surface};
    border-bottom: 1px solid {p.border};
    padding: 2px;
}}
QMenuBar::item {{ padding: 6px 12px; border-radius: 4px; }}
QMenuBar::item:selected {{ background-color: {p.surface_alt}; }}
QMenu {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    padding: 4px;
}}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background-color: {p.accent}; color: {p.accent_text}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px 8px; }}

QStatusBar {{
    background-color: {p.surface};
    border-top: 1px solid {p.border};
    color: {p.muted};
}}
QStatusBar::item {{ border: none; }}

/* ---------- Buttons ---------- */
QPushButton {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 7px 14px;
    color: {p.text};
}}
QPushButton:hover, QPushButton:focus {{ border-color: {p.accent}; }}
QPushButton:pressed {{ background-color: {p.border}; }}
QPushButton:disabled {{ color: {p.muted}; border-color: {p.border}; }}
QPushButton[accent="true"] {{
    background-color: {p.accent};
    border: 1px solid {p.accent};
    color: {p.accent_text};
    font-weight: 600;
}}
QPushButton[accent="true"]:hover {{ background-color: {p.accent_hover}; }}
QPushButton[accent="true"]:focus {{ border-color: {p.text}; }}
QPushButton[accent="true"]:disabled {{
    background-color: {p.surface_alt};
    border-color: {p.border};
    color: {p.muted};
}}
QPushButton[danger="true"]:hover {{ border-color: {p.danger}; color: {p.danger}; }}

QToolButton {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 7px 22px 7px 12px;
}}
QToolButton:hover, QToolButton:focus {{ border-color: {p.accent}; }}
QToolButton::menu-indicator {{
    image: url("{icons}/down-{p.name}.png");
    width: 10px; height: 10px;
    subcontrol-origin: padding; subcontrol-position: center right; right: 7px;
}}

/* ---------- Inputs ---------- */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: {p.accent};
    selection-color: {p.accent_text};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border-color: {p.accent};
}}
QLineEdit:read-only {{ color: {p.muted}; background-color: {p.surface}; }}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {{ color: {p.muted}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url("{icons}/down-{p.name}.png"); width: 10px; height: 10px; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: none; width: 18px; background: transparent; }}
QSpinBox::up-arrow {{ image: url("{icons}/up-{p.name}.png"); width: 9px; height: 9px; }}
QSpinBox::down-arrow {{ image: url("{icons}/down-{p.name}.png"); width: 9px; height: 9px; }}
QComboBox QAbstractItemView {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    selection-background-color: {p.accent};
    selection-color: {p.accent_text};
}}

/* ---------- Containers ---------- */
QGroupBox {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: 8px;
    margin-top: 14px;
    padding: 10px 8px 8px 8px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: {p.muted};
}}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

QSplitter::handle {{ background-color: {p.border}; }}
QSplitter::handle:horizontal {{ width: 3px; }}
QSplitter::handle:vertical {{ height: 3px; }}

QFrame[frameShape="4"], QFrame[frameShape="5"] {{ color: {p.border}; }}

/* ---------- Lists ---------- */
QListWidget, QTreeWidget {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: 6px;
    outline: none;
}}
QListWidget::item, QTreeWidget::item {{
    padding: 6px 8px;
    border-radius: 4px;
}}
QListWidget::item:hover, QTreeWidget::item:hover {{ background-color: {p.surface_alt}; }}
QListWidget::item:selected, QTreeWidget::item:selected {{
    background-color: {p.accent};
    color: {p.accent_text};
}}
QListWidget#sidebar {{
    background-color: {p.surface};
    font-size: 14px;
    padding: 6px;
}}
QListWidget#sidebar:focus {{ border-color: {p.border}; }}
QListWidget#sidebar::item {{ padding: 11px 10px; margin: 2px 0; }}
QTableWidget, QTableView {{
    background-color: {p.surface};
    alternate-background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    gridline-color: {p.border};
    selection-background-color: {p.accent};
    selection-color: {p.accent_text};
}}
QTableWidget:focus, QListWidget:focus, QTreeWidget:focus {{ border-color: {p.accent}; }}
QTableWidget QLineEdit, QTableWidget QComboBox {{ border-radius: 0; padding: 1px 4px; }}
QTableCornerButton::section {{ background-color: {p.surface_alt}; border: none; }}
QHeaderView {{ background-color: {p.surface_alt}; }}
QHeaderView::section {{
    background-color: {p.surface_alt};
    border: none;
    border-bottom: 1px solid {p.border};
    padding: 6px;
    color: {p.muted};
}}

/* ---------- Tabs ---------- */
QTabWidget::pane {{
    border: 1px solid {p.border};
    border-radius: 6px;
    top: -1px;
}}
QTabBar::tab {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 14px;
    margin-right: 2px;
    color: {p.muted};
}}
QTabBar::tab:selected {{
    background-color: {p.surface_alt};
    color: {p.text};
    border-bottom: 2px solid {p.accent};
}}
QTabBar::tab:hover {{ color: {p.text}; }}

/* ---------- Dock ---------- */
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 7px;
    text-align: left;
}}

/* ---------- Check boxes ---------- */
QCheckBox {{ spacing: 8px; padding: 2px; }}
QCheckBox::indicator, QTreeWidget::indicator, QTableWidget::indicator {{
    width: 16px; height: 16px;
    border: 1px solid {p.border};
    border-radius: 4px;
    background-color: {p.surface_alt};
}}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ border-color: {p.accent}; }}
QTreeWidget::indicator:indeterminate {{ background-color: {p.muted}; }}
QCheckBox::indicator:checked, QTreeWidget::indicator:checked, QTableWidget::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    image: url("{icons}/check.png");
}}
QCheckBox::indicator:checked:disabled {{ background-color: {p.muted}; border-color: {p.muted}; }}

/* ---------- Progress ---------- */
QProgressBar {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    text-align: center;
    min-height: 16px;
}}
QProgressBar::chunk {{ background-color: {p.accent}; border-radius: 5px; }}
QCheckBox:disabled {{ color: {p.muted}; }}

/* ---------- Scrollbars ---------- */
QScrollBar:vertical {{
    background: transparent; width: 11px; margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {p.border}; border-radius: 5px; min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{ background: {p.muted}; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle:horizontal {{
    background: {p.border}; border-radius: 5px; min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{ background: {p.muted}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* ---------- Semantic labels ---------- */
QLabel[role="title"] {{ font-size: 22px; font-weight: 700; }}
QLabel[role="heading"] {{ font-size: 17px; font-weight: 700; }}
QLabel[role="subtle"] {{ color: {p.muted}; }}
QLabel[role="required"] {{ color: {p.text}; font-weight: 600; }}
QLabel[role="warning"] {{
    color: {p.text};
    background-color: {p.surface_alt};
    border: 1px solid {p.warning};
    border-left: 4px solid {p.warning};
    border-radius: 6px;
    padding: 8px 10px;
}}
QLabel[role="dropzone"] {{
    color: {p.muted};
    border: 1px dashed {p.border};
    border-radius: 8px;
    padding: 18px;
}}

QToolTip {{
    background-color: {p.surface};
    color: {p.text};
    border: 1px solid {p.border};
    padding: 4px 6px;
}}
"""


def app_settings() -> QSettings:
    """Per-user settings. UAV_DESIGN_SETTINGS names a file to use instead (tests do this)."""
    path = os.environ.get("UAV_DESIGN_SETTINGS")
    if path:
        return QSettings(path, QSettings.Format.IniFormat)
    return QSettings(ORG_NAME, APP_NAME)


def load_theme_name() -> str:
    """Theme chosen on a previous run, defaulting to dark."""
    settings = app_settings()
    name = settings.value("theme", "dark")
    return name if name in THEMES else "dark"


def save_theme_name(name: str) -> None:
    app_settings().setValue("theme", name)


def apply_theme(app, name: str) -> Palette:
    """Apply a named theme to the QApplication and remember the choice."""
    palette = THEMES.get(name, DARK)
    app.setStyle("Fusion")
    app.setPalette(qt_palette(palette))
    app.setStyleSheet(build_stylesheet(palette, _draw_icons(palette)))
    save_theme_name(palette.name)
    return palette


def monospace_font(point_size: int = 10) -> QFont:
    font = QFont("Consolas")
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(point_size)
    return font
