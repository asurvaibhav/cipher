"""CIPHER dark navy and cyan visual theme tokens and Qt stylesheets."""

from __future__ import annotations

PALETTE = {
    "bg_deep": "#060D1A",
    "bg_panel": "#0B1629",
    "bg_surface": "#10203A",
    "bg_elevated": "#162A4A",
    "border": "#1E3A63",
    "border_focus": "#3CEBFF",
    "text_primary": "#EAF4FF",
    "text_secondary": "#94B0D1",
    "text_muted": "#5E7999",
    "cyan": "#3CEBFF",
    "cyan_soft": "#22B8CF",
    "cyan_dim": "#104E68",
    "user_bubble": "#143159",
    "assistant_bubble": "#0E1D36",
    "error_bg": "#3A1422",
    "error_border": "#FF5D73",
    "error_text": "#FFB3BE",
    "warning": "#F5B942",
    "success": "#38D9A9",
}

GLOBAL_STYLESHEET = f"""
QWidget {{
    color: {PALETTE['text_primary']};
    font-family: "Segoe UI", "Inter", system-ui, sans-serif;
    font-size: 13px;
}}

QMainWindow, QDialog {{
    background-color: {PALETTE['bg_deep']};
}}

QFrame#Card, QWidget#Card {{
    background-color: {PALETTE['bg_panel']};
    border: 1px solid {PALETTE['border']};
    border-radius: 12px;
}}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {{
    background-color: {PALETTE['bg_surface']};
    color: {PALETTE['text_primary']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
    padding: 6px 10px;
    selection-background-color: {PALETTE['cyan_dim']};
}}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border: 1px solid {PALETTE['border_focus']};
}}

QPushButton {{
    background-color: {PALETTE['bg_elevated']};
    color: {PALETTE['text_primary']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: #1D3761;
    border-color: {PALETTE['cyan_soft']};
}}

QPushButton:pressed {{
    background-color: #0E2340;
}}

QPushButton:disabled {{
    color: {PALETTE['text_muted']};
    border-color: #142640;
    background-color: #0B1526;
}}

QPushButton#PrimaryButton {{
    background-color: {PALETTE['cyan_soft']};
    color: #03111E;
    border: 1px solid {PALETTE['cyan']};
}}

QPushButton#PrimaryButton:hover {{
    background-color: {PALETTE['cyan']};
}}

QPushButton#DangerButton {{
    background-color: {PALETTE['error_bg']};
    color: {PALETTE['error_text']};
    border: 1px solid {PALETTE['error_border']};
}}

QPushButton#DangerButton:hover {{
    background-color: #4D192C;
}}

QCheckBox {{
    spacing: 8px;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {PALETTE['border']};
    background-color: {PALETTE['bg_surface']};
}}

QCheckBox::indicator:checked {{
    background-color: {PALETTE['cyan_soft']};
    border-color: {PALETTE['cyan']};
}}

QTabWidget::pane {{
    border: 1px solid {PALETTE['border']};
    border-radius: 10px;
    background-color: {PALETTE['bg_panel']};
    padding: 8px;
}}

QTabBar::tab {{
    background-color: {PALETTE['bg_surface']};
    color: {PALETTE['text_secondary']};
    border: 1px solid {PALETTE['border']};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 7px 14px;
    margin-right: 4px;
}}

QTabBar::tab:selected {{
    background-color: {PALETTE['bg_panel']};
    color: {PALETTE['cyan']};
    border-color: {PALETTE['cyan_soft']};
}}

QMenu {{
    background-color: {PALETTE['bg_panel']};
    color: {PALETTE['text_primary']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
    padding: 6px;
}}

QMenu::item {{
    padding: 6px 18px;
    border-radius: 5px;
}}

QMenu::item:selected {{
    background-color: {PALETTE['bg_elevated']};
    color: {PALETTE['cyan']};
}}

QMenu::separator {{
    height: 1px;
    background: {PALETTE['border']};
    margin: 4px 8px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: {PALETTE['border']};
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background: {PALETTE['cyan_soft']};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
"""
