"""Modern minimalist light Windows desktop theme (QPalette + QSS) for Postcard Print Studio.

Explicitly constructs a complete Light QPalette and forces Light color scheme so
Windows 10/11 Dark Mode never leaks dark dialog/menu/popup backgrounds under dark text.
Uses bundled SVG vector icons for checkboxes, combo chevrons, and spinbox arrows.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def _icons_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "resources" / "icons"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent / "resources" / "icons"


def _qss_icon_url(filename: str) -> str:
    return (_icons_dir() / filename).resolve().as_posix()


def build_light_palette() -> QPalette:
    """Create an explicit, complete Light Fusion QPalette immune to OS Dark Mode."""
    pal = QPalette()

    window_bg = QColor("#F1F5F9")
    base_bg = QColor("#FFFFFF")
    alt_bg = QColor("#F8FAFC")
    text_primary = QColor("#0F172A")
    text_secondary = QColor("#475569")
    text_disabled = QColor("#94A3B8")
    button_bg = QColor("#FFFFFF")
    highlight = QColor("#2563EB")
    highlight_text = QColor("#FFFFFF")
    mid = QColor("#CBD5E1")
    dark = QColor("#94A3B8")
    light = QColor("#FFFFFF")
    link = QColor("#2563EB")

    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        pal.setColor(group, QPalette.ColorRole.Window, window_bg)
        pal.setColor(group, QPalette.ColorRole.WindowText, text_primary)
        pal.setColor(group, QPalette.ColorRole.Base, base_bg)
        pal.setColor(group, QPalette.ColorRole.AlternateBase, alt_bg)
        pal.setColor(group, QPalette.ColorRole.ToolTipBase, QColor("#1E293B"))
        pal.setColor(group, QPalette.ColorRole.ToolTipText, QColor("#FFFFFF"))
        pal.setColor(group, QPalette.ColorRole.Text, text_primary)
        pal.setColor(group, QPalette.ColorRole.Button, button_bg)
        pal.setColor(group, QPalette.ColorRole.ButtonText, text_primary)
        pal.setColor(group, QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
        pal.setColor(group, QPalette.ColorRole.Link, link)
        pal.setColor(group, QPalette.ColorRole.Highlight, highlight)
        pal.setColor(group, QPalette.ColorRole.HighlightedText, highlight_text)
        pal.setColor(group, QPalette.ColorRole.Light, light)
        pal.setColor(group, QPalette.ColorRole.Midlight, QColor("#E2E8F0"))
        pal.setColor(group, QPalette.ColorRole.Mid, mid)
        pal.setColor(group, QPalette.ColorRole.Dark, dark)
        pal.setColor(group, QPalette.ColorRole.Shadow, QColor("#64748B"))
        pal.setColor(group, QPalette.ColorRole.PlaceholderText, text_secondary)

    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Window, window_bg)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, text_disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, alt_bg)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, text_disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, alt_bg)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, text_disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor("#CBD5E1"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.HighlightedText, QColor("#64748B"))

    return pal


def build_stylesheet() -> str:
    check_icon = _qss_icon_url("check_white.svg")
    down_icon = _qss_icon_url("chevron_down.svg")
    up_icon = _qss_icon_url("chevron_up.svg")
    return _STYLESHEET_TEMPLATE.replace("__CHECK_ICON__", check_icon).replace(
        "__DOWN_ICON__", down_icon
    ).replace("__UP_ICON__", up_icon)


def apply_light_theme(app: QApplication) -> None:
    """Lock Qt into explicit Light Mode (immune to Windows 11 Dark Mode) and apply QSS."""
    app.setStyle("Fusion")
    try:
        hints = app.styleHints()
        if hasattr(hints, "setColorScheme"):
            hints.setColorScheme(Qt.ColorScheme.Light)
    except Exception:
        pass
    app.setPalette(build_light_palette())
    app.setStyleSheet(build_stylesheet())


_STYLESHEET_TEMPLATE = """
QWidget {
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 9.5pt;
    color: #0F172A;
}

QMainWindow {
    background-color: #F1F5F9;
}

QDialog, QMessageBox {
    background-color: #F8FAFC;
    color: #0F172A;
}

QDialog QWidget#qt_msgbox_label, QMessageBox QLabel {
    color: #0F172A;
    background-color: transparent;
}

QLabel {
    color: #0F172A;
    background-color: transparent;
}

QLabel:disabled {
    color: #94A3B8;
}

/* Menus & Menu Bar */
QMenuBar {
    background-color: #FFFFFF;
    color: #1E293B;
    border-bottom: 1px solid #E2E8F0;
    padding: 2px 6px;
}

QMenuBar::item {
    background-color: transparent;
    color: #1E293B;
    padding: 5px 10px;
    border-radius: 5px;
}

QMenuBar::item:selected {
    background-color: #EFF6FF;
    color: #1D4ED8;
}

QMenuBar::item:pressed {
    background-color: #DBEAFE;
    color: #1E40AF;
}

QMenu {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 4px;
}

QMenu::item {
    background-color: transparent;
    color: #0F172A;
    padding: 6px 24px 6px 12px;
    border-radius: 5px;
}

QMenu::item:selected {
    background-color: #EFF6FF;
    color: #1D4ED8;
}

QMenu::item:disabled {
    color: #94A3B8;
}

QMenu::separator {
    height: 1px;
    background-color: #E2E8F0;
    margin: 4px 8px;
}

/* Tooltips */
QToolTip {
    background-color: #1E293B;
    color: #FFFFFF;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 8.8pt;
}

/* Top Toolbar */
QToolBar#MainToolBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E2E8F0;
    spacing: 4px;
    padding: 6px 12px;
}

QToolBar#MainToolBar QToolButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 6px 10px;
    color: #1E293B;
    font-weight: 500;
}

QToolBar#MainToolBar QToolButton:hover {
    background-color: #F1F5F9;
    border-color: #E2E8F0;
}

QToolBar#MainToolBar QToolButton:pressed {
    background-color: #E2E8F0;
}

QToolBar#MainToolBar QToolButton:disabled {
    color: #94A3B8;
}

/* Step Navigation Bar */
QFrame#StepNavBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E2E8F0;
}

QPushButton.stepBtn {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 16px;
    padding: 6px 16px;
    color: #475569;
    font-weight: 600;
}

QPushButton.stepBtn:hover {
    background-color: #EFF6FF;
    border-color: #BFDBFE;
    color: #1D4ED8;
}

QPushButton.stepBtn[active="true"] {
    background-color: #2563EB;
    border-color: #2563EB;
    color: #FFFFFF;
}

/* Cards & Side Panels */
QFrame.card, QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
}

QGroupBox {
    font-weight: 600;
    color: #1E293B;
    margin-top: 12px;
    padding: 14px 12px 12px 12px;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    background-color: #FFFFFF;
    color: #334155;
}

QFrame#HintBanner {
    background-color: #EFF6FF;
    border: 1px solid #BFDBFE;
    border-radius: 6px;
    padding: 6px 10px;
}

QLabel#HintLabel {
    color: #1E40AF;
    font-size: 9pt;
    background-color: transparent;
}

/* Crisp Checkboxes & Radio Buttons */
QCheckBox, QRadioButton {
    color: #0F172A;
    background-color: transparent;
    spacing: 8px;
}

QCheckBox:disabled, QRadioButton:disabled {
    color: #94A3B8;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid #94A3B8;
    background-color: #FFFFFF;
}

QCheckBox::indicator:hover {
    border-color: #2563EB;
    background-color: #EFF6FF;
}

QCheckBox::indicator:checked {
    background-color: #2563EB;
    border-color: #2563EB;
    image: url("__CHECK_ICON__");
}

QCheckBox::indicator:checked:hover {
    background-color: #1D4ED8;
    border-color: #1D4ED8;
}

QCheckBox::indicator:disabled {
    background-color: #F1F5F9;
    border-color: #CBD5E1;
}

QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border-radius: 9px;
    border: 1.5px solid #94A3B8;
    background-color: #FFFFFF;
}

QRadioButton::indicator:hover {
    border-color: #2563EB;
    background-color: #EFF6FF;
}

QRadioButton::indicator:checked {
    width: 8px;
    height: 8px;
    border-radius: 9px;
    border: 5px solid #2563EB;
    background-color: #FFFFFF;
}

/* Buttons */
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 13px;
    color: #0F172A;
    font-weight: 500;
    min-height: 22px;
}

QPushButton:hover {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}

QPushButton:pressed {
    background-color: #E2E8F0;
}

QPushButton:disabled {
    background-color: #F8FAFC;
    color: #94A3B8;
    border-color: #E2E8F0;
}

QPushButton:checked {
    background-color: #DBEAFE;
    border-color: #2563EB;
    color: #1D4ED8;
}

QPushButton[primary="true"] {
    background-color: #2563EB;
    border: 1px solid #1D4ED8;
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton[primary="true"]:hover {
    background-color: #1D4ED8;
}

QPushButton[primary="true"]:pressed {
    background-color: #1E40AF;
}

QPushButton[primary="true"]:disabled {
    background-color: #93C5FD;
    border-color: #93C5FD;
    color: #EFF6FF;
}

QPushButton[danger="true"] {
    background-color: #FEF2F2;
    border: 1px solid #FECACA;
    color: #B91C1C;
}

QPushButton[danger="true"]:hover {
    background-color: #FEE2E2;
    border-color: #F87171;
}

QPushButton[success="true"] {
    background-color: #059669;
    border: 1px solid #047857;
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton[success="true"]:hover {
    background-color: #047857;
}

/* Inputs, Combos, and SpinBoxes */
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 8px;
    color: #0F172A;
    selection-background-color: #2563EB;
    selection-color: #FFFFFF;
}

QComboBox {
    padding-right: 26px;
}

QSpinBox, QDoubleSpinBox {
    padding-right: 22px;
}

QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover,
QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: #94A3B8;
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1.5px solid #2563EB;
}

QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}

QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    border-left: 1px solid #E2E8F0;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
    background-color: #F8FAFC;
}

QComboBox::down-arrow {
    image: url("__DOWN_ICON__");
    width: 10px;
    height: 10px;
}

QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 3px;
    selection-background-color: #DBEAFE;
    selection-color: #1E3A8A;
    outline: none;
}

QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 20px;
    background-color: #F8FAFC;
    border-left: 1px solid #E2E8F0;
    border-bottom: 1px solid #E2E8F0;
    border-top-right-radius: 5px;
}

QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    background-color: #F8FAFC;
    border-left: 1px solid #E2E8F0;
    border-bottom-right-radius: 5px;
}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background-color: #E2E8F0;
}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url("__UP_ICON__");
    width: 9px;
    height: 9px;
}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url("__DOWN_ICON__");
    width: 9px;
    height: 9px;
}

/* Sliders */
QSlider::groove:horizontal {
    height: 6px;
    background: #E2E8F0;
    border-radius: 3px;
}

QSlider::sub-page:horizontal {
    background: #2563EB;
    border-radius: 3px;
}

QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 2px solid #2563EB;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}

/* Scroll Areas & Lists */
QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollArea > QWidget > QWidget {
    background-color: transparent;
}

QListWidget {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    padding: 2px;
    outline: none;
}

QListWidget::item {
    color: #0F172A;
    padding: 5px 8px;
    border-radius: 4px;
}

QListWidget::item:selected {
    background-color: #DBEAFE;
    color: #1E3A8A;
}

QListWidget::item:hover:!selected {
    background-color: #F1F5F9;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    background-color: #FFFFFF;
}

QTabBar::tab {
    background-color: #F1F5F9;
    border: 1px solid #E2E8F0;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 14px;
    margin-right: 3px;
    color: #475569;
    font-weight: 500;
}

QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #2563EB;
    font-weight: 600;
}

/* Status Bar */
QStatusBar {
    background-color: #FFFFFF;
    border-top: 1px solid #E2E8F0;
    color: #475569;
    padding: 2px 8px;
}

QStatusBar::item {
    border: none;
}

/* Scrollbars */
QScrollBar:vertical {
    background: #F8FAFC;
    width: 10px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #CBD5E1;
    min-height: 28px;
    border-radius: 5px;
}

QScrollBar::handle:vertical:hover {
    background: #94A3B8;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar:horizontal {
    background: #F8FAFC;
    height: 10px;
    margin: 0;
}

QScrollBar::handle:horizontal {
    background: #CBD5E1;
    min-width: 28px;
    border-radius: 5px;
}

QScrollBar::handle:horizontal:hover {
    background: #94A3B8;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QProgressBar {
    border: 1px solid #CBD5E1;
    border-radius: 5px;
    background: #F1F5F9;
    color: #0F172A;
    text-align: center;
    height: 18px;
}

QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 4px;
}
"""

APP_STYLESHEET = build_stylesheet()
