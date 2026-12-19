"""Плитка приложения с переключателем ВКЛ/ВЫКЛ."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QDrag, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.config import split_processes
from core.icons import app_pixmap
from core.processes import format_uptime
from core.themes import resolve_colors
from ui.appearance import tile_stylesheet
from ui.icons import IconButton
from ui.theme_manager import repolish
from ui.widgets import Pill, ToggleSwitch


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(20)
        self.setFullText(text)

    def setFullText(self, text: str) -> None:  # noqa: N802
        self._full = str(text or "")
        self.setToolTip(self._full)
        self._update_text()

    def fullText(self) -> str:  # noqa: N802
        return self._full

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self) -> None:
        width = max(20, self.width() - 2)
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, width))


class AppTile(QFrame):
    toggle_requested = Signal(str)
    edit_requested = Signal(str)
    remove_requested = Signal(str)
    autostart_requested = Signal(str, bool)
    pin_requested = Signal(str, bool)
    open_folder_requested = Signal(str)
    drop_requested = Signal(str, QPoint)
    MIME_TYPE = "application/x-slotar-app"

    def __init__(self, app: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AppTile")
        self.setProperty("_qss_dynamic", True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(168)
        self.setMaximumHeight(168)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setContextMenuPolicy(Qt.DefaultContextMenu)
        self.setAcceptDrops(True)

        self._app: dict[str, Any] = dict(app)
        self._theme: dict[str, Any] = {}
        self._visual_state = ""
        self._busy_mode: str | None = None
        self._info: dict[str, Any] = {"running": False}
        self._icon_key = ""
        self._state_signature: tuple[Any, ...] | None = None
        self._press_pos: QPoint | None = None
        self._dragging = False
        self._tile_style = "solid"
        self._tile_opacity = 100

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 13)
        layout.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(11)
        self._icon_frame = QFrame(self)
        self._icon_frame.setObjectName("TileIcon")
        self._icon_frame.setFixedSize(48, 48)
        icon_layout = QVBoxLayout(self._icon_frame)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        icon_layout.setAlignment(Qt.AlignCenter)
        self._icon_label = QLabel(self._icon_frame)
        self._icon_label.setFixedSize(30, 30)
        self._icon_label.setAlignment(Qt.AlignCenter)
        icon_layout.addWidget(self._icon_label, 0, Qt.AlignCenter)
        top.addWidget(self._icon_frame)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._name = ElidedLabel(str(app.get("name") or "Приложение"), self)
        self._name.setObjectName("TileName")
        self._meta = ElidedLabel("", self)
        self._meta.setObjectName("TileMeta")
        text_col.addWidget(self._name)
        text_col.addWidget(self._meta)
        top.addLayout(text_col, 1)

        self._pin_mark = QLabel("Закреплено", self)
        self._pin_mark.setObjectName("FieldHint")
        self._pin_mark.setVisible(False)
        top.addWidget(self._pin_mark, 0, Qt.AlignTop)
        self._more = IconButton("more", "muted", 28, 14, "Действия", self, "TileMore")
        self._more.clicked.connect(self._show_menu_from_button)
        top.addWidget(self._more, 0, Qt.AlignTop)
        layout.addLayout(top)

        layout.addStretch(1)

        state_row = QHBoxLayout()
        state_row.setSpacing(8)
        self._pill = Pill("Выключено", "off", self)
        self._detail = ElidedLabel("", self)
        self._detail.setObjectName("TileMeta")
        self._detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        state_row.addWidget(self._pill, 0, Qt.AlignLeft)
        state_row.addWidget(self._detail, 1)
        layout.addLayout(state_row)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self._power_label = QLabel("Включить", self)
        self._power_label.setObjectName("TilePower")
        bottom.addWidget(self._power_label)
        bottom.addStretch(1)
        self._switch = ToggleSwitch(self, 44, 24)
        self._switch.setFocusPolicy(Qt.NoFocus)
        self._switch.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        bottom.addWidget(self._switch)
        layout.addLayout(bottom)

        self._refresh_static()
        self.update_state(app, self._info, None)

    # ---------- данные ----------
    @property
    def app_id(self) -> str:
        return str(self._app.get("id") or "")

    @property
    def app(self) -> dict[str, Any]:
        return dict(self._app)

    def set_app(self, app: dict[str, Any]) -> None:
        self._app = dict(app)
        self._refresh_static()
        self.update_state(app, self._info, self._busy_mode, force=True)

    def _refresh_static(self) -> None:
        name = str(self._app.get("name") or "Приложение")
        self._name.setFullText(name)
        path = str(self._app.get("path") or "")
        process_names = split_processes(self._app.get("process") or "")
        if process_names:
            process_text = process_names[0] + (f" +{len(process_names) - 1}" if len(process_names) > 1 else "")
        elif Path(path).suffix.lower() in (".bat", ".cmd", ".ps1"):
            process_text = "скрытый запуск"
        else:
            process_text = "процесс не указан"
        category = str(self._app.get("category") or "Другое")
        self._meta.setFullText(f"{category}  ·  {process_text}")
        self._pin_mark.setVisible(bool(self._app.get("pinned")))
        tooltip = path
        if self._app.get("args"):
            tooltip += f"\nАргументы: {self._app.get('args')}"
        tooltip += "\nПеретащите плитку, чтобы изменить порядок."
        self.setToolTip(tooltip)
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        key = f"{self._app.get('path')}|{self._app.get('name')}|30"
        if key == self._icon_key:
            return
        self._icon_key = key
        pm = app_pixmap(str(self._app.get("path") or ""), str(self._app.get("name") or "?"), 30)
        self._icon_label.setPixmap(pm)

    def set_busy(self, mode: str | None) -> None:
        self._busy_mode = mode
        self.update_state(self._app, self._info, mode, force=True)

    def update_state(self, app: dict[str, Any], info: dict[str, Any], busy: str | None = None, force: bool = False) -> None:
        app_changed = (
            app.get("id") != self._app.get("id")
            or app.get("name") != self._app.get("name")
            or app.get("path") != self._app.get("path")
            or app.get("process") != self._app.get("process")
            or app.get("category") != self._app.get("category")
            or app.get("args") != self._app.get("args")
            or app.get("autostart") != self._app.get("autostart")
            or app.get("pinned") != self._app.get("pinned")
        )
        if app_changed:
            self._app = dict(app)
            self._refresh_static()
        self._info = dict(info or {"running": False})
        self._busy_mode = busy
        path = str(self._app.get("path") or "").strip()
        missing = not path or not Path(path).exists()
        running = bool(self._info.get("running"))
        now = time.time()

        if busy:
            visual = "busy"
            pill_text = "Запуск…" if busy == "launch" else "Выключение…"
            pill_tone = "busy"
            power_text = "Запускаем…" if busy == "launch" else "Выключаем…"
            detail = ""
            checked = running if busy == "launch" else True
            enabled = False
        elif missing:
            visual = "missing"
            pill_text = "Нет файла"
            pill_tone = "error"
            power_text = "Изменить путь"
            detail = "Файл не найден"
            checked = running
            enabled = True
        elif running:
            visual = "running"
            pill_text = "Работает"
            pill_tone = "on"
            power_text = "Выключить"
            since = float(self._info.get("since") or now)
            uptime = format_uptime(max(0.0, now - since))
            rss = float(self._info.get("rss_mb") or 0.0)
            detail = f"{uptime}  ·  {rss:.0f} МБ" if rss >= 1 else uptime
            checked = True
            enabled = True
        else:
            visual = "off"
            pill_text = "Выключено"
            pill_tone = "off"
            power_text = "Включить"
            detail = "Автозапуск" if self._app.get("autostart") else ""
            checked = False
            enabled = True

        signature = (visual, pill_text, pill_tone, detail, power_text, checked, enabled, missing)
        if not force and signature == self._state_signature:
            return
        self._state_signature = signature

        if self._pill.text() != pill_text:
            self._pill.setText(pill_text)
        self._pill.set_tone(pill_tone)
        if self._detail.fullText() != detail:
            self._detail.setFullText(detail)
        if self._power_label.text() != power_text:
            self._power_label.setText(power_text)
        if self._switch.isEnabled() != enabled:
            self._switch.setEnabled(enabled)
        if self._switch.isChecked() != checked:
            self._switch.setChecked(checked)
        elif force:
            self._switch.set_checked_silent(checked)

        state_changed = visual != self._visual_state or force
        if state_changed:
            self._visual_state = visual
            self.setProperty("state", visual)
            repolish(self)
        if state_changed or not self._power_label.styleSheet():
            self._refresh_theme_dependent()

    # ---------- тема ----------
    def apply_appearance(self, style: str, opacity: int) -> None:
        self._tile_style = style if style in ("solid", "glass", "blur") else "solid"
        try:
            self._tile_opacity = max(20, min(100, int(opacity)))
        except (TypeError, ValueError):
            self._tile_opacity = 100
        if self._theme:
            self.setStyleSheet(tile_stylesheet(self._theme, self._tile_style, self._tile_opacity))

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self._refresh_theme_dependent()
        self._switch.apply_theme(theme)
        self.setStyleSheet(tile_stylesheet(self._theme, self._tile_style, self._tile_opacity))

    def _color_for_visual(self) -> str:
        c = resolve_colors(self._theme)
        if self._visual_state in ("missing", "busy"):
            return c["warning"]
        if self._visual_state == "running":
            return c["accent"]
        return c["text"]

    def _refresh_theme_dependent(self) -> None:
        if not self._theme:
            return
        color = self._color_for_visual()
        style = f"font-size: 13px; font-weight: 600; color: {color}; background: transparent;"
        if self._power_label.styleSheet() != style:
            self._power_label.setStyleSheet(style)

    # ---------- события ----------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (
            self._press_pos is not None
            and event.buttons() & Qt.LeftButton
            and not self._dragging
            and (event.position().toPoint() - self._press_pos).manhattanLength() >= QApplication.startDragDistance()
        ):
            self._dragging = True
            self._start_drag()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if (
            event.button() == Qt.LeftButton
            and not self._dragging
            and self.rect().contains(event.position().toPoint())
        ):
            self.toggle_requested.emit(self.app_id)
            event.accept()
            self._press_pos = None
            return
        self._press_pos = None
        super().mouseReleaseEvent(event)

    def _start_drag(self) -> None:
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(self.MIME_TYPE, self.app_id.encode("utf-8"))
        drag.setMimeData(mime)
        pixmap = self.grab().scaledToWidth(150, Qt.SmoothTransformation)
        drag.setPixmap(pixmap)
        drag.setHotSpot(QPoint(pixmap.width() // 2, pixmap.height() // 2))
        drag.exec(Qt.MoveAction)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData() is not None and event.mimeData().hasFormat(self.MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData() is not None and event.mimeData().hasFormat(self.MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime is None or not mime.hasFormat(self.MIME_TYPE):
            event.ignore()
            return
        try:
            app_id = bytes(mime.data(self.MIME_TYPE)).decode("utf-8").strip()
        except Exception:
            event.ignore()
            return
        parent = self.parentWidget()
        pos = self.mapTo(parent, event.position().toPoint()) if parent is not None else event.position().toPoint()
        self.drop_requested.emit(app_id, pos)
        event.acceptProposedAction()

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self._popup_menu(event.globalPos())

    def _show_menu_from_button(self) -> None:
        self._popup_menu(self._more.mapToGlobal(QPoint(0, self._more.height())))

    def _popup_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        missing = not Path(str(self._app.get("path") or "")).exists()
        running = bool(self._info.get("running"))

        toggle_action = QAction("Выключить" if running else "Включить", menu)
        toggle_action.setEnabled(not missing and not self._busy_mode)
        toggle_action.triggered.connect(lambda: self.toggle_requested.emit(self.app_id))
        menu.addAction(toggle_action)

        edit_action = QAction("Изменить…", menu)
        edit_action.triggered.connect(lambda: self.edit_requested.emit(self.app_id))
        menu.addAction(edit_action)

        folder_action = QAction("Открыть папку", menu)
        folder_action.setEnabled(not missing)
        folder_action.triggered.connect(lambda: self.open_folder_requested.emit(self.app_id))
        menu.addAction(folder_action)

        menu.addSeparator()

        auto_action = QAction("Открывать при входе в Windows", menu)
        auto_action.setCheckable(True)
        auto_action.setChecked(bool(self._app.get("autostart")))
        auto_action.triggered.connect(lambda checked: self.autostart_requested.emit(self.app_id, bool(checked)))
        menu.addAction(auto_action)

        pinned = bool(self._app.get("pinned"))
        pin_action = QAction("Открепить плитку" if pinned else "Закрепить плитку", menu)
        pin_action.triggered.connect(lambda: self.pin_requested.emit(self.app_id, not pinned))
        menu.addAction(pin_action)

        menu.addSeparator()
        remove_action = QAction("Удалить плитку", menu)
        remove_action.triggered.connect(lambda: self.remove_requested.emit(self.app_id))
        menu.addAction(remove_action)

        menu.exec(global_pos)

    def sizeHint(self) -> QSize:
        return QSize(300, 168)
