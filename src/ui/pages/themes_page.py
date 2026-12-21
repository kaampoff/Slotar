"""Галерея тем: встроенные пресеты, свои темы и предпросмотр."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core import themes as theme_lib
from core.themes import resolve_colors
from ui.dialogs import ThemeEditorDialog
from ui.theme_manager import repolish
from ui.theme_preview import ThemePreview
from ui.widgets import Pill, confirm


class SwatchBar(QWidget):
    """Компактная палитра темы."""

    def __init__(self, theme: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        c = resolve_colors(self._theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0, 0, 0, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.setClipPath(path)
        painter.fillRect(rect, QColor(c["bg"]))
        painter.fillRect(QRectF(0, 0, rect.width() * 0.26, rect.height()), QColor(c["bg_soft"]))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c["panel"]))
        painter.drawRoundedRect(QRectF(rect.width() * 0.33, 7, rect.width() * 0.36, rect.height() - 14), 5, 5)
        painter.setBrush(QColor(c["panel_alt"]))
        painter.drawRoundedRect(QRectF(rect.width() * 0.72, 7, rect.width() * 0.23, rect.height() - 14), 5, 5)
        painter.setBrush(QColor(c["accent"]))
        painter.drawEllipse(QRectF(rect.width() * 0.31, rect.height() / 2 - 8, 16, 16))
        painter.setBrush(QColor(c["accent_2"]))
        painter.drawEllipse(QRectF(rect.width() * 0.70, 6, 10, 10))
        painter.setBrush(QColor(c["success"]))
        painter.drawEllipse(QRectF(rect.width() * 0.70 + 12, 6, 7, 7))
        painter.setBrush(QColor(c["text"]))
        painter.drawRoundedRect(QRectF(rect.width() * 0.78, rect.height() - 15, rect.width() * 0.12, 4), 2, 2)
        painter.setBrush(QColor(c["accent"]))
        painter.drawRoundedRect(QRectF(rect.width() * 0.78, rect.height() - 9, rect.width() * 0.08, 4), 2, 2)
        painter.setClipping(False)
        painter.end()


class ThemeCard(QFrame):
    selected = Signal(str)
    activated = Signal(str)

    def __init__(self, theme: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ThemeCard")
        self.setProperty("_qss_dynamic", True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(92)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.theme = dict(theme)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 9)
        layout.setSpacing(7)
        self._swatch = SwatchBar(theme, self)
        layout.addWidget(self._swatch)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        self._name = QLabel(str(theme.get("name") or "Тема"), self)
        self._name.setStyleSheet("font-weight: 700; font-size: 13px;")
        name_row.addWidget(self._name, 1)
        self._active_pill = Pill("Активна", "accent", self)
        self._active_pill.setVisible(False)
        name_row.addWidget(self._active_pill, 0, Qt.AlignRight)
        layout.addLayout(name_row)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        repolish(self)

    def set_active(self, active: bool) -> None:
        self._active_pill.setVisible(active)

    def update_theme(self, theme: dict[str, Any]) -> None:
        self.theme = dict(theme)
        self._name.setText(str(theme.get("name") or "Тема"))
        self._swatch.set_theme(theme)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.selected.emit(str(self.theme.get("id") or ""))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.activated.emit(str(self.theme.get("id") or ""))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ThemesPage(QWidget):
    apply_requested = Signal(str)
    notify = Signal(str, str)
    themes_changed = Signal()

    def __init__(self, active_theme_id: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._theme: dict[str, Any] = {}
        self._active_id = active_theme_id
        self._selected_id = active_theme_id
        self._themes: list[dict[str, Any]] = []
        self._cards: dict[str, ThemeCard] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 20)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Темы", self)
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        self._import_btn = QPushButton("Импорт", self)
        self._import_btn.setObjectName("Secondary")
        self._import_btn.setCursor(Qt.PointingHandCursor)
        self._import_btn.clicked.connect(self._import_theme)
        header.addWidget(self._import_btn)
        self._create_btn = QPushButton("Создать свою", self)
        self._create_btn.setObjectName("Primary")
        self._create_btn.setCursor(Qt.PointingHandCursor)
        self._create_btn.clicked.connect(self._create_theme)
        header.addWidget(self._create_btn)
        self._restore_builtins_btn = QPushButton("Вернуть встроенные", self)
        self._restore_builtins_btn.setObjectName("Secondary")
        self._restore_builtins_btn.setCursor(Qt.PointingHandCursor)
        self._restore_builtins_btn.setToolTip("Вернуть все встроенные темы, которые вы скрыли или удалили")
        self._restore_builtins_btn.clicked.connect(self._restore_builtin_themes)
        header.addWidget(self._restore_builtins_btn)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)
        root.addLayout(body, 1)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setMinimumWidth(520)
        self._host = QWidget()
        self._host.setObjectName("Transparent")
        self._grid = QGridLayout(self._host)
        self._grid.setContentsMargins(0, 0, 8, 8)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(10)
        self._grid.setAlignment(Qt.AlignTop)
        self._scroll.setWidget(self._host)
        body.addWidget(self._scroll, 3)

        # Панель предпросмотра.
        self._panel = QFrame(self)
        self._panel.setObjectName("PreviewPanel")
        self._panel.setMinimumWidth(350)
        self._panel.setMaximumWidth(410)
        panel = QVBoxLayout(self._panel)
        panel.setContentsMargins(16, 14, 16, 16)
        panel.setSpacing(10)

        head_title = QLabel("Предпросмотр", self._panel)
        head_title.setObjectName("Caption")
        panel.addWidget(head_title)

        self._preview = ThemePreview(None, self._panel)
        self._preview.setMinimumHeight(210)
        self._preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        panel.addWidget(self._preview)

        self._name = QLabel("", self._panel)
        self._name.setObjectName("H2")
        self._name.setWordWrap(True)
        panel.addWidget(self._name)

        self._apply_btn = QPushButton("Применить", self._panel)
        self._apply_btn.setObjectName("Primary")
        self._apply_btn.setCursor(Qt.PointingHandCursor)
        self._apply_btn.setMinimumHeight(38)
        self._apply_btn.clicked.connect(lambda: self.apply_requested.emit(self._selected_id))
        panel.addWidget(self._apply_btn)

        tools = QVBoxLayout()
        tools.setSpacing(8)
        tools_row1 = QHBoxLayout()
        tools_row1.setSpacing(8)
        tools_row2 = QHBoxLayout()
        tools_row2.setSpacing(8)
        self._edit_btn = QPushButton("Редактировать", self._panel)
        self._edit_btn.setObjectName("Secondary")
        self._edit_btn.setCursor(Qt.PointingHandCursor)
        self._edit_btn.clicked.connect(self._edit_selected)
        self._dup_btn = QPushButton("Создать свою", self._panel)
        self._dup_btn.setObjectName("Secondary")
        self._dup_btn.setCursor(Qt.PointingHandCursor)
        self._dup_btn.clicked.connect(self._duplicate_selected)
        self._export_btn = QPushButton("Экспорт", self._panel)
        self._export_btn.setObjectName("Secondary")
        self._export_btn.setCursor(Qt.PointingHandCursor)
        self._export_btn.clicked.connect(self._export_selected)
        self._delete_btn = QPushButton("Удалить", self._panel)
        self._delete_btn.setObjectName("Danger")
        self._delete_btn.setCursor(Qt.PointingHandCursor)
        self._delete_btn.clicked.connect(self._delete_selected)
        tools_row1.addWidget(self._edit_btn, 1)
        tools_row1.addWidget(self._dup_btn, 1)
        tools_row2.addWidget(self._export_btn, 1)
        tools_row2.addWidget(self._delete_btn, 1)
        tools.addLayout(tools_row1)
        tools.addLayout(tools_row2)
        panel.addLayout(tools)

        body.addWidget(self._panel, 2)
        self.reload(self._selected_id)

    def _toggle_preview_actions(self, visible: bool) -> None:
        for widget in (self._apply_btn, self._edit_btn, self._dup_btn, self._export_btn, self._delete_btn):
            widget.setVisible(visible)

    # ---------- список тем ----------
    def reload(self, select_id: str | None = None) -> None:
        self._themes = theme_lib.all_themes()
        ids = {t["id"] for t in self._themes}
        if select_id and select_id in ids:
            self._selected_id = select_id
        elif self._selected_id not in ids:
            self._selected_id = self._active_id if self._active_id in ids else "graphite"
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._cards.clear()
        for index, theme in enumerate(self._themes):
            card = ThemeCard(theme, self._host)
            card.selected.connect(self._select)
            card.activated.connect(self._on_card_activated)
            card.set_active(theme["id"] == self._active_id)
            card.set_selected(theme["id"] == self._selected_id)
            self._grid.addWidget(card, index // 2, index % 2)
            self._cards[theme["id"]] = card
        self._panel.setVisible(bool(self._themes))
        if hasattr(self, "_restore_builtins_btn"):
            self._restore_builtins_btn.setVisible(bool(theme_lib.hidden_builtins()))
        self._update_preview()

    def _theme_by_id(self, theme_id: str) -> dict[str, Any] | None:
        for theme in self._themes:
            if theme["id"] == theme_id:
                return theme
        return None

    def _select(self, theme_id: str) -> None:
        if self._theme_by_id(theme_id) is None:
            return
        self._selected_id = theme_id
        for tid, card in self._cards.items():
            card.set_selected(tid == theme_id)
        self._update_preview()

    def _on_card_activated(self, theme_id: str) -> None:
        self._select(theme_id)
        self.apply_requested.emit(theme_id)

    def _update_preview(self) -> None:
        theme = self._theme_by_id(self._selected_id)
        if theme is None:
            self._toggle_preview_actions(False)
            return
        is_custom = bool(theme.get("custom"))
        is_active = theme["id"] == self._active_id
        self._preview.set_theme(theme)
        self._name.setText(str(theme.get("name") or "Тема"))
        self._toggle_preview_actions(True)
        self._apply_btn.setVisible(not is_active)
        self._edit_btn.setVisible(is_custom)
        self._delete_btn.setVisible(True)
        if is_custom:
            self._delete_btn.setText("Удалить")
            self._delete_btn.setToolTip("Удалить свою тему")
        else:
            self._delete_btn.setText("Убрать тему")
            self._delete_btn.setToolTip("Удалить встроенную тему из списка (её можно вернуть кнопкой «Вернуть встроенные»)")
        self._dup_btn.setText("Дублировать" if is_custom else "Создать свою")

    def set_active_theme(self, theme_id: str) -> None:
        self._active_id = theme_id
        for tid, card in self._cards.items():
            card.set_active(tid == theme_id)
        self._update_preview()

    # ---------- создание и редактирование ----------
    def _open_editor(self, source: dict[str, Any], preserve_id: bool, title: str) -> None:
        dialog = ThemeEditorDialog(self.window(), source, preserve_id=preserve_id, dialog_title=title)
        if dialog.exec() != ThemeEditorDialog.Accepted:
            return
        try:
            saved = theme_lib.save_custom_theme(dialog.result_data())
        except Exception as exc:
            self.notify.emit(f"Не удалось сохранить тему: {exc}", "error")
            return
        self.reload(saved["id"])
        self.apply_requested.emit(saved["id"])
        self.notify.emit(f"Тема «{saved['name']}» сохранена", "success")

    def _create_theme(self) -> None:
        base = self._theme_by_id(self._selected_id) or (self._themes[0] if self._themes else None)
        if base is None:
            return
        source = theme_lib.make_custom_copy(base, "Моя тема")
        self._open_editor(source, preserve_id=False, title="Новая тема")

    def _edit_selected(self) -> None:
        theme = self._theme_by_id(self._selected_id)
        if theme is None or not theme.get("custom"):
            return
        self._open_editor(theme, preserve_id=True, title="Изменение темы")

    def _duplicate_selected(self) -> None:
        theme = self._theme_by_id(self._selected_id)
        if theme is None:
            return
        source = theme_lib.make_custom_copy(theme)
        self._open_editor(source, preserve_id=False, title="Новая тема")

    def _delete_selected(self) -> None:
        theme = self._theme_by_id(self._selected_id)
        if theme is None:
            return
        is_custom = bool(theme.get("custom"))
        if is_custom:
            if not confirm(
                self.window(),
                "Удалить тему?",
                f"Тема «{theme.get('name')}» будет удалена.",
                confirm_text="Удалить",
                danger=True,
            ):
                return
            theme_lib.delete_custom_theme(theme["id"])
        else:
            if not confirm(
                self.window(),
                "Убрать встроенную тему?",
                f"Тема «{theme.get('name')}» будет убрана из списка. Вернуть её можно кнопкой «Вернуть встроенные».",
                confirm_text="Убрать",
                danger=True,
            ):
                return
            theme_lib.hide_builtin_theme(theme["id"])
        visible = theme_lib.all_themes()
        was_active = theme["id"] == self._active_id
        fallback = str(visible[0]["id"]) if visible else str(theme_lib.BUILTIN_THEMES[0]["id"])
        self.reload(fallback if was_active else self._active_id)
        if was_active:
            self.apply_requested.emit(fallback)
        self.themes_changed.emit()
        if is_custom:
            self.notify.emit(f"Тема «{theme.get('name')}» удалена", "info")
        else:
            self.notify.emit(f"Тема «{theme.get('name')}» убрана из списка", "info")

    def _restore_builtin_themes(self) -> None:
        if not theme_lib.hidden_builtins():
            self.notify.emit("Все встроенные темы уже на месте", "info")
            return
        theme_lib.restore_builtin_themes()
        self.reload(self._selected_id)
        self.themes_changed.emit()
        self.notify.emit("Встроенные темы возвращены", "success")

    # ---------- импорт / экспорт ----------
    def _export_selected(self) -> None:
        theme = self._theme_by_id(self._selected_id)
        if theme is None:
            return
        safe_name = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in str(theme.get("name") or "theme")).strip() or "theme"
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт темы", str(Path.home() / "Desktop" / f"{safe_name}.slotar-theme.json"), "Тема Slotar (*.json)"
        )
        if not path:
            return
        try:
            theme_lib.export_theme(theme, path)
            self.notify.emit("Тема экспортирована", "success")
        except Exception as exc:
            self.notify.emit(f"Не удалось экспортировать тему: {exc}", "error")

    def _import_theme(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт темы", str(Path.home() / "Desktop"), "Тема Slotar (*.json);;Все файлы (*.*)")
        if not path:
            return
        try:
            theme = theme_lib.import_theme(path)
            saved = theme_lib.save_custom_theme(theme)
        except Exception as exc:
            self.notify.emit(f"Не удалось импортировать тему: {exc}", "error")
            return
        self.reload(saved["id"])
        self.notify.emit(f"Тема «{saved['name']}» импортирована", "success")

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
