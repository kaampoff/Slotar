"""Приложения: плитки, поиск и короткая сводка."""
from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.config import APP_CATEGORIES
from core.themes import resolve_colors
from ui.app_tile import AppTile
from ui.widgets import SearchEdit, StatCard


def _first_line(text: str, limit: int = 110) -> str:
    for line in str(text or "").splitlines():
        clean = line.strip().lstrip("#").strip()
        if clean and "sha256" not in clean.lower():
            return clean[:limit] + ("…" if len(clean) > limit else "")
    return ""


class HomePage(QWidget):
    add_app_requested = Signal()
    open_library_requested = Signal()
    toggle_app_requested = Signal(str)
    edit_app_requested = Signal(str)
    remove_app_requested = Signal(str)
    autostart_requested = Signal(str, bool)
    pin_requested = Signal(str, bool)
    reorder_requested = Signal(list)
    open_folder_requested = Signal(str)
    stop_all_requested = Signal()
    update_install_requested = Signal()
    update_dismiss_requested = Signal()

    def __init__(self, config: Any, parent: QWidget | None = None, title: str = "Приложения") -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._tiles: dict[str, AppTile] = {}
        self._busy: dict[str, str] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._apps: list[dict[str, Any]] = []
        self._haystacks: dict[str, str] = {}
        self._category = "Все"
        self._search = ""
        try:
            self._tile_style = str(self.config.settings().get("tile_style") or "solid")
            self._tile_opacity = int(self.config.settings().get("tile_opacity") or 100)
        except (TypeError, ValueError, AttributeError):
            self._tile_style, self._tile_opacity = "solid", 100
        self._update_info: dict[str, Any] | None = None
        self._running_count = 0
        self._stats_signature: tuple[int, int, int, int] | None = None
        self._total_count = 0
        self._last_grid_width = -1
        self._relayout_queued = False
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(110)
        self._search_timer.timeout.connect(self._apply_filter_now)
        self._filter_active = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(self._scroll)

        self._body = QWidget()
        self._body.setObjectName("PageBody")
        self._scroll.setWidget(self._body)
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(26, 22, 26, 28)
        layout.setSpacing(14)

        # Заголовок и действия.
        header = QHBoxLayout()
        header.setSpacing(10)
        self._title = QLabel(title, self._body)
        self._title.setObjectName("H1")
        header.addWidget(self._title)
        header.addStretch(1)
        self._stop_all_btn = QPushButton("Выключить всё", self._body)
        self._stop_all_btn.setObjectName("Secondary")
        self._stop_all_btn.setCursor(Qt.PointingHandCursor)
        self._stop_all_btn.clicked.connect(self.stop_all_requested.emit)
        self._stop_all_btn.setVisible(False)
        header.addWidget(self._stop_all_btn)
        self._library_btn = QPushButton("Библиотека", self._body)
        self._library_btn.setObjectName("Secondary")
        self._library_btn.setCursor(Qt.PointingHandCursor)
        self._library_btn.clicked.connect(self.open_library_requested.emit)
        header.addWidget(self._library_btn)
        self._add_btn = QPushButton("Добавить приложение", self._body)
        self._add_btn.setObjectName("Primary")
        self._add_btn.setCursor(Qt.PointingHandCursor)
        self._add_btn.clicked.connect(self.add_app_requested.emit)
        header.addWidget(self._add_btn)
        layout.addLayout(header)

        # Плашка обновления.
        self._update_banner = QFrame(self._body)
        self._update_banner.setObjectName("UpdateBanner")
        self._update_banner.setVisible(False)
        ub = QHBoxLayout(self._update_banner)
        ub.setContentsMargins(16, 12, 12, 12)
        ub.setSpacing(12)
        ub_text = QVBoxLayout()
        ub_text.setSpacing(1)
        self._update_title = QLabel("", self._update_banner)
        self._update_title.setStyleSheet("font-weight: 700; font-size: 14px;")
        self._update_notes = QLabel("", self._update_banner)
        self._update_notes.setObjectName("Muted")
        ub_text.addWidget(self._update_title)
        ub_text.addWidget(self._update_notes)
        ub.addLayout(ub_text, 1)
        self._update_install_btn = QPushButton("Обновить", self._update_banner)
        self._update_install_btn.setObjectName("Primary")
        self._update_install_btn.setCursor(Qt.PointingHandCursor)
        self._update_install_btn.clicked.connect(self.update_install_requested.emit)
        self._update_later_btn = QPushButton("Позже", self._update_banner)
        self._update_later_btn.setObjectName("Ghost")
        self._update_later_btn.setCursor(Qt.PointingHandCursor)
        self._update_later_btn.clicked.connect(self.update_dismiss_requested.emit)
        ub.addWidget(self._update_install_btn)
        ub.addWidget(self._update_later_btn)
        layout.addWidget(self._update_banner)

        # Сводка: только активные приложения и запуски, без дублей системных метрик.
        self._stats_host = QWidget(self._body)
        self._stats_host.setObjectName("Transparent")
        stats_row = QHBoxLayout(self._stats_host)
        stats_row.setContentsMargins(0, 0, 0, 0)
        stats_row.setSpacing(12)
        self._stat_running = StatCard("Активные приложения", self._stats_host)
        self._stat_launches = StatCard("Запусков сегодня", self._stats_host)
        stats_row.addWidget(self._stat_running, 1)
        stats_row.addWidget(self._stat_launches, 1)
        self._stats_host.setVisible(False)
        layout.addWidget(self._stats_host)

        # Поиск и категории.
        self._filter_box = QWidget(self._body)
        self._filter_box.setObjectName("Transparent")
        filter_layout = QVBoxLayout(self._filter_box)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        filter_layout.setSpacing(10)
        search_row = QHBoxLayout()
        search_row.setSpacing(12)
        self._search_edit = SearchEdit("Поиск приложений…", self._filter_box)
        self._search_edit.textChanged.connect(self._on_search_changed)
        search_row.addWidget(self._search_edit, 1)
        self._count_label = QLabel("", self._filter_box)
        self._count_label.setObjectName("Small")
        search_row.addWidget(self._count_label, 0)
        filter_layout.addLayout(search_row)

        self._chips_host = QWidget(self._filter_box)
        self._chips_host.setObjectName("Transparent")
        self._chips_layout = QHBoxLayout(self._chips_host)
        self._chips_layout.setContentsMargins(0, 0, 0, 0)
        self._chips_layout.setSpacing(8)
        self._chips_layout.addStretch(1)
        self._chip_group = QButtonGroup(self)
        self._chip_group.setExclusive(True)
        self._chips: dict[str, QPushButton] = {}
        filter_layout.addWidget(self._chips_host)
        layout.addWidget(self._filter_box)

        # Сетка плиток.
        self._tiles_host = QWidget(self._body)
        self._tiles_host.setObjectName("Transparent")
        self._tiles_host.setAcceptDrops(True)
        self._tiles_host.installEventFilter(self)
        self._grid = QGridLayout(self._tiles_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(20)
        self._grid.setVerticalSpacing(20)
        layout.addWidget(self._tiles_host)

        # Пустое состояние: одна строка и одна кнопка.
        self._empty = QFrame(self._body)
        self._empty.setObjectName("EmptyState")
        empty_layout = QHBoxLayout(self._empty)
        empty_layout.setContentsMargins(18, 14, 14, 14)
        empty_layout.setSpacing(14)
        self._empty_label = QLabel("Добавьте приложение, чтобы запускать его одним кликом", self._empty)
        self._empty_label.setObjectName("EmptyText")
        self._empty_label.setWordWrap(True)
        empty_layout.addWidget(self._empty_label, 1)
        self._empty_library_btn = QPushButton("Добавить приложение", self._empty)
        self._empty_library_btn.setObjectName("Primary")
        self._empty_library_btn.setCursor(Qt.PointingHandCursor)
        self._empty_library_btn.clicked.connect(self.add_app_requested.emit)
        empty_layout.addWidget(self._empty_library_btn)
        layout.addWidget(self._empty)

        # Ничего не найдено по фильтру.
        self._no_results = QFrame(self._body)
        self._no_results.setObjectName("EmptyState")
        self._no_results.setVisible(False)
        nr_layout = QHBoxLayout(self._no_results)
        nr_layout.setContentsMargins(18, 14, 14, 14)
        nr_layout.setSpacing(14)
        self._no_results_label = QLabel("Ничего не найдено", self._no_results)
        self._no_results_label.setObjectName("EmptyText")
        nr_layout.addWidget(self._no_results_label, 1)
        self._reset_filter_btn = QPushButton("Сбросить фильтр", self._no_results)
        self._reset_filter_btn.setObjectName("Secondary")
        self._reset_filter_btn.setCursor(Qt.PointingHandCursor)
        self._reset_filter_btn.clicked.connect(self.reset_filter)
        nr_layout.addWidget(self._reset_filter_btn)
        layout.addWidget(self._no_results)

        layout.addStretch(1)
        self.refresh_apps()

    # ---------- построение ----------
    def refresh_apps(self) -> None:
        self._apps = [dict(a) for a in self.config.apps()]
        self._haystacks = {}
        for app in self._apps:
            app_id = str(app.get("id") or "")
            self._haystacks[app_id] = " ".join(
                str(app.get(k) or "") for k in ("name", "category", "process", "path", "args")
            ).lower()
            if app_id in self._tiles:
                self._tiles[app_id].set_app(app)
        categories = {"Все"}
        for app in self._apps:
            categories.add(str(app.get("category") or "Другое"))
        if self._category not in categories:
            self._category = "Все"
        self._rebuild_chips(categories)
        self._ensure_tiles()
        self._apply_filter()

    def _rebuild_chips(self, categories: set[str]) -> None:
        ordered = ["Все"] + [c for c in APP_CATEGORIES if c in categories and c != "Все"]
        ordered += sorted(c for c in categories if c not in ordered)
        if list(self._chips.keys()) == ordered:
            for name, btn in self._chips.items():
                btn.setChecked(name == self._category)
            return
        while self._chips_layout.count():
            item = self._chips_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._chips.clear()
        for btn in list(self._chip_group.buttons()):
            self._chip_group.removeButton(btn)
        for name in ordered:
            btn = QPushButton(name, self._chips_host)
            btn.setObjectName("Chip")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setChecked(name == self._category)
            btn.clicked.connect(lambda _=False, n=name: self._on_chip_clicked(n))
            self._chip_group.addButton(btn)
            self._chips[name] = btn
            self._chips_layout.addWidget(btn)
        self._chips_layout.addStretch(1)

    def _on_chip_clicked(self, name: str) -> None:
        self._category = name
        self._search_timer.stop()
        self._apply_filter()

    def _on_search_changed(self, text: str) -> None:
        query = text.strip().lower()
        if query == self._search:
            return
        self._search = query
        self._search_timer.start()

    def _apply_filter_now(self) -> None:
        self._apply_filter()

    def reset_filter(self) -> None:
        self._search_edit.blockSignals(True)
        self._search_edit.clear()
        self._search_edit.blockSignals(False)
        self._search_timer.stop()
        self._search = ""
        self._category = "Все"
        for name, btn in self._chips.items():
            btn.setChecked(name == "Все")
        self._apply_filter()

    def focus_search(self) -> None:
        self._search_edit.setFocus()
        self._search_edit.selectAll()

    def _filtered_apps(self) -> list[dict[str, Any]]:
        result = []
        for app in self._apps:
            if self._category != "Все" and str(app.get("category") or "Другое") != self._category:
                continue
            if self._search:
                app_id = str(app.get("id") or "")
                haystack = self._haystacks.get(app_id)
                if haystack is None:
                    haystack = " ".join(
                        str(app.get(k) or "") for k in ("name", "category", "process", "path", "args")
                    ).lower()
                    self._haystacks[app_id] = haystack
                if self._search not in haystack:
                    continue
            result.append(app)
        return result

    def _ensure_tiles(self) -> None:
        """Создаёт плитки один раз и переиспользует их при любых изменениях списка и фильтра."""
        apps = self._apps
        current_set = {str(app.get("id") or "") for app in apps}
        for app_id in list(self._tiles):
            if app_id not in current_set:
                tile = self._tiles.pop(app_id)
                try:
                    tile.toggle_requested.disconnect()
                    tile.edit_requested.disconnect()
                    tile.remove_requested.disconnect()
                    tile.autostart_requested.disconnect()
                    tile.pin_requested.disconnect()
                    tile.open_folder_requested.disconnect()
                    tile.drop_requested.disconnect()
                except (RuntimeError, TypeError):
                    pass
                tile.setParent(None)
                tile.deleteLater()
        created = False
        for app in apps:
            app_id = str(app.get("id") or "")
            if app_id in self._tiles:
                continue
            created = True
            tile = AppTile(app, self._tiles_host)
            tile.apply_appearance(self._tile_style, self._tile_opacity)
            tile.toggle_requested.connect(self.toggle_app_requested.emit)
            tile.edit_requested.connect(self.edit_app_requested.emit)
            tile.remove_requested.connect(self.remove_app_requested.emit)
            tile.autostart_requested.connect(self.autostart_requested.emit)
            tile.pin_requested.connect(self.pin_requested.emit)
            tile.open_folder_requested.connect(self.open_folder_requested.emit)
            tile.drop_requested.connect(self._perform_drop)
            if self._theme:
                tile.apply_theme(self._theme)
            tile.hide()
            state = self._states.get(app_id)
            if state is not None:
                tile.update_state(app, state, self._busy.get(app_id), force=True)
            elif app_id in self._busy:
                tile.set_busy(self._busy[app_id])
            self._tiles[app_id] = tile
        if created:
            for tile in self._tiles.values():
                tile.hide()

    def _apply_filter(self) -> None:
        self._filter_active = bool(self._search)
        visible = self._filtered_apps()
        visible_ids = {str(app.get("id") or "") for app in visible}
        shown = 0
        for app_id, tile in self._tiles.items():
            should_show = app_id in visible_ids
            if tile.isVisible() != should_show:
                tile.setVisible(should_show)
            if should_show:
                shown += 1
        if shown:
            self._layout_visible_tiles(visible)
        else:
            while self._grid.count():
                self._grid.takeAt(0)

        has_apps = bool(self._apps)
        self._empty.setVisible(not has_apps)
        self._no_results.setVisible(has_apps and not visible)
        self._tiles_host.setVisible(bool(visible))
        self._filter_box.setVisible(has_apps)
        if not has_apps:
            self._count_label.setText("")
        elif self._search or self._category != "Все":
            self._count_label.setText(f"Найдено: {len(visible)} из {len(self._apps)}")
        else:
            self._count_label.setText(f"Приложений: {len(self._apps)}")

    def _layout_tiles(self, force: bool = False) -> None:
        width = max(300, self.width() - 52)
        if not force and width == self._last_grid_width:
            return
        self._last_grid_width = width
        self._layout_visible_tiles(self._filtered_apps())

    def _layout_visible_tiles(self, visible: list[dict[str, Any]]) -> None:
        width = max(300, self.width() - 52)
        columns = max(1, min(4, (width + 14) // 300))
        visible_tiles = [self._tiles[str(app.get("id") or "")] for app in visible if str(app.get("id") or "") in self._tiles]
        while self._grid.count():
            self._grid.takeAt(0)
        for index, tile in enumerate(visible_tiles):
            row, col = divmod(index, columns)
            self._grid.addWidget(tile, row, col)
        for col in range(4):
            self._grid.setColumnStretch(col, 1 if col < columns else 0)
        self._grid.setRowStretch(self._grid.rowCount(), 1)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if abs(event.size().width() - event.oldSize().width()) > 2 or event.oldSize().width() < 0:
            if not self._relayout_queued:
                self._relayout_queued = True
                QTimer.singleShot(30, self._deferred_relayout)

    def _deferred_relayout(self) -> None:
        self._relayout_queued = False
        self._layout_tiles()

    # ---------- обновление данных ----------
    def update_states(self, states: dict[str, dict[str, Any]], now: float | None = None) -> None:
        self._states = states
        self._running_count = sum(1 for st in states.values() if st.get("running"))
        for app in self._apps:
            app_id = str(app["id"])
            tile = self._tiles.get(app_id)
            if tile is None:
                continue
            tile.update_state(app, states.get(app_id, {"running": False}), self._busy.get(app_id))

    def set_tile_busy(self, app_id: str, mode: str | None) -> None:
        if mode:
            self._busy[app_id] = mode
        else:
            self._busy.pop(app_id, None)
        tile = self._tiles.get(app_id)
        app = next((a for a in self._apps if a["id"] == app_id), None)
        if tile is not None and app is not None:
            tile.update_state(app, self._states.get(app_id, {"running": False}), mode, force=True)

    def update_stats(self, total: int, launches_today: int, total_launches: int) -> None:
        self._total_count = total
        running = self._running_count
        signature = (total, launches_today, total_launches, running)
        if signature == self._stats_signature:
            return
        self._stats_signature = signature
        self._stats_host.setVisible(total > 0 or total_launches > 0)
        self._stat_running.set_value(f"{running} из {total}")
        if total == 0:
            running_sub = "нет приложений"
        elif running == 0:
            running_sub = "всё выключено"
        else:
            running_sub = "работают сейчас"
        self._stat_running.set_sub(running_sub)
        self._stat_launches.set_value(str(launches_today))
        self._stat_launches.set_sub(f"всего: {total_launches}")
        self._stop_all_btn.setVisible(running > 0)
        stop_text = f"Выключить всё ({running})"
        if self._stop_all_btn.text() != stop_text:
            self._stop_all_btn.setText(stop_text)

    # ---------- обновления ----------
    def show_update(self, info: dict[str, Any]) -> None:
        self._update_info = dict(info)
        version = info.get("version", "")
        self._update_title.setText(f"Доступно обновление {version}")
        notes = _first_line(str(info.get("notes") or ""), 120) or "Новая версия готова к установке"
        self._update_notes.setText(notes)
        self._update_banner.setVisible(True)

    def hide_update(self) -> None:
        self._update_banner.setVisible(False)

    def apply_appearance_settings(self, style: str, opacity: int) -> None:
        self._tile_style = style if style in ("solid", "glass", "blur") else "solid"
        try:
            self._tile_opacity = max(20, min(100, int(opacity)))
        except (TypeError, ValueError):
            self._tile_opacity = 100
        for tile in self._tiles.values():
            tile.apply_appearance(self._tile_style, self._tile_opacity)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self._stat_running.apply_theme(theme)
        self._stat_launches.apply_theme(theme)
        for tile in self._tiles.values():
            tile.apply_theme(theme)

    def _can_reorder(self) -> bool:
        return not self._search and self._category == "Все"

    def _tile_order(self) -> list[AppTile]:
        return [self._tiles[str(app.get("id") or "")] for app in self._apps if str(app.get("id") or "") in self._tiles]

    def _drop_index(self, pos: QPoint, tiles: list[AppTile]) -> int:
        for index, tile in enumerate(tiles):
            rect = QRect(tile.pos(), tile.size())
            if pos.y() < rect.top():
                return index
            if pos.y() <= rect.bottom() and pos.x() < rect.center().x():
                return index
        return len(tiles)

    def _mime_app_id(self, mime: Any) -> str:
        if mime is None or not mime.hasFormat(AppTile.MIME_TYPE):
            return ""
        try:
            return bytes(mime.data(AppTile.MIME_TYPE)).decode("utf-8").strip()
        except Exception:
            return ""

    def _perform_drop(self, app_id: str, pos: QPoint) -> bool:
        if not self._can_reorder() or app_id not in self._tiles:
            return False
        tiles = self._tile_order()
        ids = [tile.app_id for tile in tiles]
        if app_id not in ids:
            return False
        source = ids.index(app_id)
        insertion = self._drop_index(pos, tiles)
        new_ids = list(ids)
        new_ids.pop(source)
        if insertion > source:
            insertion -= 1
        insertion = max(0, min(len(new_ids), insertion))
        if insertion != source:
            new_ids.insert(insertion, app_id)
            self.reorder_requested.emit(new_ids)
        return True

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._tiles_host:
            etype = event.type()
            if etype in (QEvent.DragEnter, QEvent.DragMove):
                app_id = self._mime_app_id(event.mimeData())
                if app_id and self._can_reorder() and app_id in self._tiles:
                    event.acceptProposedAction()
                else:
                    event.ignore()
                return True
            if etype == QEvent.Drop:
                app_id = self._mime_app_id(event.mimeData())
                if app_id and self._perform_drop(app_id, event.position().toPoint()):
                    event.acceptProposedAction()
                else:
                    event.ignore()
                return True
        return super().eventFilter(watched, event)
