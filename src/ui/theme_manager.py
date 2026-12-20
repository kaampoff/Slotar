"""Генерация QSS из темы и применение темы ко всему приложению."""
from __future__ import annotations

from pathlib import Path
from string import Template
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from core.paths import cache_dir
from core.themes import alpha_color, resolve_colors

_FONTS: dict[str, str] = {}


def init_fonts() -> dict[str, str]:
    if _FONTS:
        return _FONTS
    try:
        families = set(QFontDatabase.families())
    except Exception:
        families = set()
    text = next((f for f in ("Segoe UI Variable Text", "Segoe UI", "Tahoma") if f in families), "Segoe UI")
    display = next((f for f in ("Segoe UI Variable Display", "Segoe UI", text) if f in families), text)
    mono = next((f for f in ("Cascadia Mono", "Consolas", "Courier New") if f in families), "Consolas")
    _FONTS.update({"text": text, "display": display, "mono": mono})
    return _FONTS


def ensure_combo_arrow(color: str) -> str:
    """Рисует стрелку для QComboBox и возвращает путь для QSS (с прямыми слешами)."""
    folder = cache_dir() / "ui"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "chevron-down.png"
    pm = QPixmap(28, 28)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(2.4)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.drawLine(8, 11, 14, 17)
    painter.drawLine(14, 17, 20, 11)
    painter.end()
    try:
        pm.save(str(target), "PNG")
    except Exception:
        pass
    return target.as_posix()


_QSS_TEMPLATE = Template(
    r"""
* { outline: 0; }
QWidget { color: $text; font-family: "$font"; font-size: 13px; }
QWidget#Root { background-color: $bg; border: 1px solid $border; border-radius: 12px; }
QWidget#Root[maximized="true"] { border: 0px; border-radius: 0px; }

QFrame#TitleBar { background-color: $bg_soft; border: none; border-bottom: 1px solid $border; border-top-left-radius: 12px; border-top-right-radius: 12px; }
QFrame#TitleBar[maximized="true"] { border-radius: 0px; }
QPushButton#TitleBarBack { background: transparent; border: none; color: $text_muted; font-size: 12px; font-weight: 600; padding: 5px 8px; border-radius: 7px; }
QPushButton#TitleBarBack:hover { color: $text; background-color: $text_a08; }
QWidget#BrowserTabBar { background-color: $bg; border-bottom: 1px solid $border; }
QFrame#BrowserTab { background-color: $panel; border: 1px solid transparent; border-bottom: none; border-top-left-radius: 9px; border-top-right-radius: 9px; }
QFrame#BrowserTab:hover { background-color: $panel_hover; }
QFrame#BrowserTab[active="true"] { background-color: $accent_a16; border-color: $accent_a48; }
QLabel#BrowserTabLabel { color: $text_muted; font-size: 12px; font-weight: 600; }
QFrame#BrowserTab[active="true"] QLabel#BrowserTabLabel { color: $accent; }
QPushButton#BrowserTabClose { background: transparent; border: none; border-radius: 6px; color: $text_dim; padding: 0px; font-size: 15px; }
QPushButton#BrowserTabClose:hover { background-color: $danger_a24; color: $danger; }
QPushButton#BrowserTabPlus { background-color: $panel; border: 1px solid $border; border-radius: 8px; color: $text_muted; font-size: 18px; font-weight: 600; padding: 0px; }
QPushButton#BrowserTabPlus:hover { background-color: $panel_hover; border-color: $border_strong; color: $text; }
QPushButton#BrowserTabPlus:disabled { color: $text_dim; }
QFrame#Sidebar { background-color: $bg_soft; border: none; }
QFrame#Sidebar[side="left"] { border-right: 1px solid $border; border-bottom-left-radius: 12px; }
QFrame#Sidebar[side="left"][maximized="true"] { border-bottom-left-radius: 0px; }
QFrame#Sidebar[side="right"] { border-left: 1px solid $border; border-bottom-right-radius: 12px; }
QFrame#Sidebar[side="right"][maximized="true"] { border-bottom-right-radius: 0px; }
QFrame#Sidebar[side="top"] { border-bottom: 1px solid $border; border-radius: 0px; }
QFrame#Sidebar[side="bottom"] { border-top: 1px solid $border; border-radius: 0px; }
QFrame#Divider { background-color: $border; border: none; min-height: 1px; max-height: 1px; }
QFrame#VDivider { background-color: $border; border: none; min-width: 1px; max-width: 1px; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QWidget#Page, QWidget#PageBody, QWidget#Transparent { background: transparent; }
QLabel { background: transparent; }
QLabel#H1 { font-family: "$font_display"; font-size: 27px; font-weight: 700; color: $text; }
QLabel#H2 { font-family: "$font_display"; font-size: 18px; font-weight: 700; color: $text; }
QLabel#H3 { font-family: "$font_display"; font-size: 15px; font-weight: 700; color: $text; }
QLabel#H1[compact="true"] { font-size: 22px; }
QLabel#H2[compact="true"] { font-size: 16px; }
QLabel#H3[compact="true"] { font-size: 13px; }
QLabel#Muted { color: $text_muted; font-size: 13px; }
QLabel#Caption { color: $text_muted; font-size: 12px; font-weight: 500; }
QLabel#Small { color: $text_muted; font-size: 12px; }
QLabel#Brand { font-family: "$font_display"; font-size: 18px; font-weight: 800; letter-spacing: 2px; color: $text; }
QLabel#VerPill { background-color: $panel_alt; color: $text_muted; border: 1px solid $border; border-radius: 6px; padding: 2px 6px; font-size: 10px; font-weight: 600; }
QLabel#Badge { border-radius: 6px; padding: 3px 8px; font-size: 11px; font-weight: 600; }
QLabel#StatLabel { color: $text_muted; font-size: 12px; font-weight: 500; }
QLabel#EmptyText { color: $text; font-size: 14px; }
QLabel#Badge[tone="on"] { background-color: $success_a16; color: $success; border: 1px solid $success_a32; }
QLabel#Badge[tone="off"] { background-color: $text_a08; color: $text_muted; border: 1px solid $border; }
QLabel#Badge[tone="busy"] { background-color: $warning_a16; color: $warning; border: 1px solid $warning_a32; }
QLabel#Badge[tone="error"] { background-color: $danger_a16; color: $danger; border: 1px solid $danger_a32; }
QLabel#Badge[tone="accent"] { background-color: $accent_a16; color: $accent; border: 1px solid $accent_a32; }
QLabel#Badge[tone="info"] { background-color: $panel_alt; color: $text_muted; border: 1px solid $border; }

QFrame#Card { background-color: $panel; border: 1px solid $border; border-radius: $radius; }
QFrame#CardFlat { background-color: $panel_alt; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#QuickSettingsPanel { background-color: $panel_alt; border: 1px solid $border_strong; border-radius: 16px; }
QFrame#SoundCard { background-color: $panel; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#SoundCard:hover { border-color: $border_strong; background-color: $panel_hover; }
QFrame#StatCard { background-color: $panel; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#UpdateBanner { background-color: $panel; border: 1px solid $accent_a48; border-radius: $radius_sm; }
QFrame#EmptyState { background-color: $panel; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#TileIcon { background-color: $panel_alt; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#AppTile { background-color: $panel; border: 1px solid $border; border-radius: $radius; }
QFrame#AppTile:hover { border-color: $border_strong; background-color: $panel_hover; }
QFrame#AppTile[state="running"] { border-color: $accent_a48; }
QFrame#AppTile[state="busy"] { border-color: $warning_a48; }
QFrame#AppTile[state="missing"] { border-color: $warning_a48; background-color: $warning_a08; }
QFrame#ScenarioCard { background-color: $panel; border: 1px solid $border; border-radius: $radius; }
QFrame#ScenarioCard:hover { border-color: $border_strong; }
QFrame#ScenarioCard[active="true"] { border-color: $success_a48; }
QFrame#ThemeCard { background-color: $panel; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#ThemeCard:hover { border-color: $border_strong; }
QFrame#ThemeCard[selected="true"] { border: 2px solid $accent; background-color: $panel_hover; }
QFrame#MainMenuButton { background-color: $panel; border: 1px solid $border; border-radius: 16px; }
QFrame#MainMenuButton:hover { background-color: $panel_hover; border-color: $accent_a48; }
QFrame#CatalogCard { background-color: $panel; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#CatalogCard:hover { border-color: $border_strong; background-color: $panel_hover; }
QFrame#LibraryRow { background-color: $panel; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#LibraryRow:hover { border-color: $border_strong; background-color: $panel_hover; }
QFrame#ActionRow { background-color: $panel_alt; border: 1px solid $border; border-radius: $radius_sm; }

QPushButton { background-color: $panel_alt; color: $text; border: 1px solid $border; border-radius: 10px; padding: 8px 14px; font-weight: 600; }
QPushButton:hover { border-color: $border_strong; background-color: $panel_hover; }
QPushButton:pressed { background-color: $panel_alt; }
QPushButton:disabled { color: $text_dim; background-color: $panel; border-color: $border; }
QPushButton#Primary { background-color: $accent; color: $accent_text; border: 1px solid $accent; padding: 9px 16px; font-weight: 700; }
QPushButton#Primary:hover { background-color: $accent_hover; border-color: $accent_hover; }
QPushButton#Primary:pressed { background-color: $accent_pressed; border-color: $accent_pressed; }
QPushButton#Primary:disabled { background-color: $panel_alt; color: $text_dim; border-color: $border; }
QPushButton#Secondary { background-color: $panel_alt; color: $text; border: 1px solid $border; padding: 8px 14px; font-weight: 600; }
QPushButton#Secondary:hover { background-color: $panel_hover; border-color: $border_strong; }
QPushButton#Ghost { background-color: transparent; color: $text_muted; border: 1px solid transparent; padding: 8px 12px; font-weight: 600; }
QPushButton#Ghost:hover { color: $text; background-color: $text_a08; }
QPushButton#Danger { background-color: $danger_a12; color: $danger; border: 1px solid $danger_a32; padding: 8px 14px; font-weight: 600; }
QPushButton#Danger:hover { background-color: $danger_a24; border-color: $danger; }
QPushButton#Discord { background-color: #5865f2; color: #ffffff; border: 1px solid #5865f2; padding: 9px 14px; font-weight: 700; }
QPushButton#Discord:hover { background-color: #4752c4; border-color: #4752c4; }
QPushButton#Link { background-color: transparent; color: $accent; border: none; padding: 4px 2px; font-weight: 600; text-align: left; }
QPushButton#Link:hover { color: $accent_hover; background-color: transparent; text-decoration: underline; }
QPushButton#Chip { background-color: $panel; color: $text_muted; border: 1px solid $border; border-radius: 14px; padding: 5px 12px; font-size: 12px; font-weight: 600; }
QPushButton#Chip:hover { color: $text; border-color: $border_strong; }
QPushButton#Chip:checked { background-color: $accent_a16; color: $accent; border-color: $accent_a48; }
QPushButton#AppCardButton { background-color: $panel; color: $text; border: 1px solid $border; border-radius: $radius_sm; padding: 8px 10px; text-align: left; }
QPushButton#AppCardButton:hover { border-color: $border_strong; background-color: $panel_hover; }

QToolButton { background-color: transparent; border: none; border-radius: 8px; padding: 6px; }
QToolButton:hover { background-color: $text_a08; }
QToolButton:pressed { background-color: $text_a12; }
QToolButton#WinBtn { border-radius: 8px; }
QToolButton#WinBtn:hover { background-color: $text_a12; }
QToolButton#WinClose { border-radius: 8px; }
QToolButton#WinClose:hover { background-color: #e81123; }
QToolButton#NavButton { border-radius: 11px; }
QToolButton#IconChoice { background-color: $panel_alt; border: 1px solid $border; border-radius: 9px; padding: 6px; }
QToolButton#IconChoice:hover { background-color: $panel_hover; border-color: $border_strong; }
QToolButton#IconChoice:checked { background-color: $accent_a24; border: 1px solid $accent; }

QSlider::groove:horizontal { height: 4px; background-color: $panel; border: 1px solid $border; border-radius: 3px; }
QSlider::sub-page:horizontal { background-color: $accent; border-radius: 2px; }
QSlider::add-page:horizontal { background-color: $panel; border-radius: 2px; }
QSlider::handle:horizontal { width: 16px; height: 16px; margin: -6px 0px; border-radius: 8px; background-color: #ffffff; border: 2px solid $accent; }
QSlider::handle:horizontal:hover { background-color: $accent_hover; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: $panel_alt; color: $text; border: 1px solid $border; border-radius: 10px;
    padding: 8px 11px; selection-background-color: $accent; selection-color: $accent_text;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QTextEdit:hover { border-color: $border_strong; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus { border: 1px solid $accent; background-color: $panel_alt; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { color: $text_dim; background-color: $panel; }
QLineEdit#Search { padding-left: 36px; padding-right: 34px; border-radius: 10px; background-color: $panel; min-height: 20px; }
QLineEdit#Search:focus { background-color: $panel_alt; border: 1px solid $accent; }
QLineEdit#HexEdit { font-family: "$font_mono"; font-size: 12px; padding: 5px 8px; text-transform: uppercase; }
QLineEdit#PathEdit { font-size: 12px; }
QComboBox { padding-right: 28px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 28px; border: none; background: transparent; }
QComboBox::down-arrow { image: url($combo_arrow); width: 13px; height: 13px; }
QComboBox QAbstractItemView { background-color: $panel_alt; color: $text; border: 1px solid $border_strong; selection-background-color: $accent_a24; selection-color: $text; outline: 0; padding: 4px; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0px; border: none; }
QTextEdit { padding: 8px 10px; }

QMenu { background-color: $panel_alt; color: $text; border: 1px solid $border_strong; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 8px 26px 8px 12px; border-radius: 7px; color: $text; background: transparent; }
QMenu::item:selected { background-color: $accent_a16; color: $text; }
QMenu::item:disabled { color: $text_dim; }
QMenu::separator { height: 1px; background-color: $border; margin: 5px 8px; }
QMenu::indicator { width: 14px; height: 14px; }
QToolTip { background-color: $panel_alt; color: $text; border: 1px solid $border_strong; padding: 6px 8px; border-radius: 6px; font-size: 12px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 4px 2px 4px 2px; }
QScrollBar::handle:vertical { background: $text_a16; min-height: 32px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: $text_a32; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; background: transparent; border: none; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px 4px 2px 4px; }
QScrollBar::handle:horizontal { background: $text_a16; min-width: 32px; border-radius: 4px; }
QScrollBar::handle:horizontal:hover { background: $text_a32; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; background: transparent; border: none; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

QProgressBar { background-color: $panel_alt; border: none; border-radius: 4px; min-height: 8px; max-height: 8px; text-align: center; color: transparent; }
QProgressBar::chunk { background-color: $accent; border-radius: 4px; }

QFrame#Toast { background-color: $panel_alt; border: 1px solid $border_strong; border-radius: 12px; }
QFrame#Toast[kind="success"] { border-left: 3px solid $success; }
QFrame#Toast[kind="error"] { border-left: 3px solid $danger; }
QFrame#Toast[kind="warning"] { border-left: 3px solid $warning; }
QFrame#Toast[kind="info"] { border-left: 3px solid $accent; }
QLabel#ToastText { color: $text; font-size: 13px; font-weight: 600; }

QFrame#PreviewPanel { background-color: $panel; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#ServerCard { background-color: $panel_alt; border: 1px solid $border; border-radius: $radius_sm; }
QFrame#DiskRow { background-color: $panel; border: 1px solid $border; border-radius: 10px; }
QDialog { background-color: $bg; }
QWidget#DialogBody { background-color: $bg; }
QTabWidget::pane { border: 1px solid $border; border-radius: 12px; background-color: $panel; top: -1px; }
QTabBar::tab { background: transparent; color: $text_muted; padding: 8px 16px; border: 1px solid transparent; border-top-left-radius: 10px; border-top-right-radius: 10px; font-weight: 600; }
QTabBar::tab:selected { background-color: $panel; color: $text; border-color: $border; }
QTabBar::tab:hover { color: $text; }
QLabel#DialogTitle { font-family: "$font_display"; font-size: 20px; font-weight: 700; color: $text; }
QLabel#ThemeActive { color: $accent; font-size: 12px; font-weight: 600; }
QLabel#FieldLabel { color: $text_muted; font-size: 12px; font-weight: 500; }
QLabel#FieldHint { color: $text_dim; font-size: 11px; }
QFrame#Separator { background-color: $border; min-height: 1px; max-height: 1px; border: none; }
"""
)


def stylesheet_tokens(theme: dict[str, Any]) -> dict[str, str]:
    fonts = init_fonts()
    c = resolve_colors(theme)
    radius = int(theme.get("radius") or 18)
    tokens: dict[str, str] = dict(c)
    tokens.update(
        {
            "font": fonts["text"],
            "font_display": fonts["display"],
            "font_mono": fonts["mono"],
            "radius": f"{radius}px",
            "radius_sm": f"{max(8, radius - 7)}px",
            "radius_lg": f"{radius + 6}px",
            "combo_arrow": ensure_combo_arrow(c["text_muted"]),
        }
    )
    alpha_keys = ["accent", "accent_2", "text", "panel", "bg", "success", "danger", "warning", "border", "shadow", "text_muted"]
    alpha_values = {"a08": 20, "a12": 31, "a16": 41, "a24": 61, "a32": 82, "a48": 122, "a64": 163, "a80": 204}
    for key in alpha_keys:
        base = c.get(key, "#808080")
        for suffix, value in alpha_values.items():
            tokens[f"{key}_{suffix}"] = alpha_color(base, value)
    return tokens


def build_stylesheet(theme: dict[str, Any]) -> str:
    return _QSS_TEMPLATE.substitute(stylesheet_tokens(theme))


def palette_for_theme(theme: dict[str, Any]) -> QPalette:
    c = resolve_colors(theme)
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(c["bg"]))
    palette.setColor(QPalette.WindowText, QColor(c["text"]))
    palette.setColor(QPalette.Base, QColor(c["panel_alt"]))
    palette.setColor(QPalette.AlternateBase, QColor(c["panel"]))
    palette.setColor(QPalette.Text, QColor(c["text"]))
    palette.setColor(QPalette.Button, QColor(c["panel_alt"]))
    palette.setColor(QPalette.ButtonText, QColor(c["text"]))
    palette.setColor(QPalette.Highlight, QColor(c["accent"]))
    palette.setColor(QPalette.HighlightedText, QColor(c["accent_text"]))
    palette.setColor(QPalette.ToolTipBase, QColor(c["panel_alt"]))
    palette.setColor(QPalette.ToolTipText, QColor(c["text"]))
    palette.setColor(QPalette.PlaceholderText, QColor(c["text_dim"]))
    palette.setColor(QPalette.Link, QColor(c["accent"]))
    return palette


def apply_theme_to_app(app: QApplication, theme: dict[str, Any]) -> None:
    init_fonts()
    app.setPalette(palette_for_theme(theme))
    app.setStyleSheet(build_stylesheet(theme))
    font = app.font()
    font.setFamily(_FONTS["text"])
    font.setPointSize(10)
    app.setFont(font)


def apply_theme_tree(widget: QWidget | None, theme: dict[str, Any]) -> None:
    if widget is None:
        return
    targets = [widget, *widget.findChildren(QWidget)]
    for target in targets:
        method = getattr(target, "apply_theme", None)
        if callable(method):
            try:
                method(theme)
            except Exception:
                pass
        # Переполировываем виджеты с динамическими свойствами, чтобы QSS подхватил изменения.
        try:
            if target.property("_qss_dynamic"):
                style = target.style()
                style.unpolish(target)
                style.polish(target)
        except Exception:
            pass


def repolish(widget: QWidget) -> None:
    try:
        widget.setProperty("_qss_dynamic", True)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()
    except Exception:
        pass
