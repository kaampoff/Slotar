"""Библиотека установленных программ: поиск и добавление на главную."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.app_scanner import load_library_cache, save_library_cache, scan_installed_apps
from core.icons import app_pixmap
from core.themes import resolve_colors
from ui.app_tile import ElidedLabel
from ui.theme_manager import repolish
from ui.widgets import SearchEdit

PAGE_SIZE = 80


def guess_category(name: str) -> str:
    low = (name or "").lower()
    rules = [
        ("Браузеры", ("chrome", "firefox", "edge", "opera", "browser", "yandex", "brave", "vivaldi")),
        ("Игры", ("steam", "epic games", "riot", "battle.net", "gog galaxy", "game", "игр", "roblox", "minecraft", "faceit")),
        ("Общение", ("discord", "telegram", "whatsapp", "skype", "zoom", "teams", "slack", "viber", "signal")),
        ("Медиа", ("vlc", "spotify", "media", "player", "obs studio", "audacity", "music", "фото", "photo")),
        ("Работа", ("word", "excel", "powerpoint", "office", "notion", "obsidian", "visual studio", "code", "figma", "paint", "блокнот", "notepad")),
    ]
    for category, words in rules:
        if any(word in low for word in words):
            return category
    return "Утилиты"


class _ScanBridge(QObject):
    finished = Signal(object, str)


class LibraryPage(QWidget):
    add_requested = Signal(dict)
    manual_add_requested = Signal()

    def __init__(self, config: Any, parent: QWidget | None = None, autoload: bool = True) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._loaded = False
        self._theme: dict[str, Any] = {}
        self._all: list[dict[str, Any]] = []
        self._rows: list[dict[str, Any]] = []
        self._row_pool: dict[tuple[str, str], dict[str, Any]] = {}
        self._row_widget_ids: set[int] = set()
        self._query = ""
        self._limit = PAGE_SIZE
        self._scanning = False
        self._scan_token = 0
        self._search_query = ""
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(110)
        self._search_timer.timeout.connect(self._apply_search_now)
        self._filtered_cache: list[dict[str, Any]] | None = None
        self._filtered_query = ""
        self._added_paths: set[str] = set()
        self._row_widget_count = 0
        self._bridge = _ScanBridge(self)
        self._bridge.finished.connect(self._on_scan_finished)

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Библиотека", self)
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        self._manual_btn = QPushButton("Добавить вручную", self)
        self._manual_btn.setObjectName("Secondary")
        self._manual_btn.setCursor(Qt.PointingHandCursor)
        self._manual_btn.clicked.connect(self.manual_add_requested.emit)
        header.addWidget(self._manual_btn)
        root.addLayout(header)

        search_row = QHBoxLayout()
        search_row.setSpacing(10)
        self._search = SearchEdit("Поиск программ", self)
        self._search.textChanged.connect(self._on_search_changed)
        search_row.addWidget(self._search, 1)
        self._refresh_btn = QPushButton("Обновить список", self)
        self._refresh_btn.setObjectName("Secondary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.clicked.connect(lambda: self.start_scan(force=True))
        search_row.addWidget(self._refresh_btn)
        root.addLayout(search_row)

        self._count = QLabel("", self)
        self._count.setObjectName("Small")
        root.addWidget(self._count)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._host = QWidget()
        self._host.setObjectName("Transparent")
        self._list_layout = QVBoxLayout(self._host)
        self._list_layout.setContentsMargins(0, 2, 6, 10)
        self._list_layout.setSpacing(6)
        self._list_layout.setAlignment(Qt.AlignTop)
        self._scroll.setWidget(self._host)
        root.addWidget(self._scroll, 1)

        self._placeholder = QFrame(self)
        self._placeholder.setObjectName("EmptyState")
        ph_layout = QHBoxLayout(self._placeholder)
        ph_layout.setContentsMargins(18, 14, 14, 14)
        ph_layout.setSpacing(14)
        self._ph_label = QLabel("", self._placeholder)
        self._ph_label.setObjectName("EmptyText")
        self._ph_label.setWordWrap(True)
        ph_layout.addWidget(self._ph_label, 1)
        self._ph_btn = QPushButton("", self._placeholder)
        self._ph_btn.setCursor(Qt.PointingHandCursor)
        self._ph_btn.setVisible(False)
        ph_layout.addWidget(self._ph_btn)
        root.addWidget(self._placeholder)
        self._placeholder.setVisible(False)
        self._ph_action: Any = None
        self._ph_action_connected = False

        if autoload:
            self.ensure_loaded()

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        cached = load_library_cache()
        if cached:
            self._all = cached
            self._render()
        else:
            self._show_placeholder("Сканируем установленные программы…", None, "", primary=False)
        self.start_scan(force=not bool(cached))

    # ---------- сканирование ----------
    def start_scan(self, force: bool = False) -> None:
        if self._scanning and not force:
            return
        self._scanning = True
        self._scan_token += 1
        token = self._scan_token
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("Сканирую…")
        if not self._all:
            self._show_placeholder("Сканируем установленные программы…", None, "", primary=False)
        else:
            self._count.setText("Обновляем список…")

        def worker() -> None:
            error = ""
            apps: list[dict[str, Any]] = []
            try:
                apps = scan_installed_apps()
                save_library_cache(apps)
            except Exception as exc:  # pragma: no cover
                error = str(exc)
            self._bridge.finished.emit((token, apps), error)

        threading.Thread(target=worker, name="slotar-library-scan", daemon=True).start()

    def _on_scan_finished(self, payload: Any, error: str) -> None:
        try:
            token, apps = payload
        except Exception:
            token, apps = self._scan_token, payload if isinstance(payload, list) else []
        if token != self._scan_token:
            return
        self._scanning = False
        self._refresh_btn.setEnabled(True)
        self._refresh_btn.setText("Обновить список")
        if error and not apps:
            if not self._all:
                self._show_placeholder("Не удалось получить список программ", "Повторить", self.start_scan, primary=True)
            else:
                self._count.setText("Не удалось обновить список")
            return
        self._all = apps or []
        self._filtered_cache = None
        self._filtered_query = ""
        self._limit = PAGE_SIZE
        self._clear_row_pool()
        self._render()

    # ---------- отображение ----------
    def _show_placeholder(self, text: str, button_text: str | None, action: Any, primary: bool = True) -> None:
        self._ph_label.setText(text)
        self._ph_btn.setVisible(bool(button_text))
        if button_text:
            self._ph_btn.setText(button_text)
            self._ph_btn.setObjectName("Primary" if primary else "Secondary")
            repolish(self._ph_btn)
            if self._ph_action_connected:
                try:
                    self._ph_btn.clicked.disconnect()
                except (RuntimeError, TypeError):
                    pass
            self._ph_btn.clicked.connect(action)
            self._ph_action_connected = True
        self._placeholder.setVisible(True)
        self._scroll.setVisible(False)
        self._count.setText("")

    def _on_search_changed(self, text: str) -> None:
        query = text.strip().lower()
        if query == self._search_query:
            return
        self._search_query = query
        self._search_timer.start()

    def _apply_search_now(self) -> None:
        self._query = self._search_query
        self._limit = PAGE_SIZE
        self._render()

    def focus_search(self) -> None:
        self._search.setFocus()
        self._search.selectAll()

    def search_for(self, query: str) -> None:
        text = str(query or "").strip()
        self._search.setText(text)
        self._search_query = text.lower()
        self._query = self._search_query
        self._limit = PAGE_SIZE
        self._apply_search_now()
        self.focus_search()

    def _filtered(self) -> list[dict[str, Any]]:
        if not self._query:
            return list(self._all)
        if self._filtered_cache is not None and self._filtered_query == self._query:
            return self._filtered_cache
        q = self._query
        scored: list[tuple[int, str, dict[str, Any]]] = []
        for app in self._all:
            name = str(app.get("name") or "").lower()
            path = str(app.get("path") or "").lower()
            if name == q:
                score = 0
            elif name.startswith(q):
                score = 1
            elif any(word.startswith(q) for word in name.replace("-", " ").split()):
                score = 2
            elif q in name:
                score = 3
            elif q in path:
                score = 4
            else:
                continue
            scored.append((score, name, app))
        scored.sort(key=lambda item: (item[0], item[1]))
        result = [item[2] for item in scored]
        self._filtered_cache = result
        self._filtered_query = self._query
        return result

    def _clear_rows(self) -> None:
        for row in self._rows:
            row["widget"].hide()
        self._rows.clear()
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None and id(widget) not in self._row_widget_ids:
                widget.setParent(None)
                widget.deleteLater()

    def _render(self) -> None:
        self._clear_rows()
        if not self._all:
            self._show_placeholder("Установленные программы не найдены", "Добавить вручную", self.manual_add_requested.emit, primary=True)
            return
        filtered = self._filtered()
        if not filtered:
            self._show_placeholder("Ничего не найдено", "Добавить вручную", self.manual_add_requested.emit, primary=False)
            return
        self._scroll.setVisible(True)
        self._placeholder.setVisible(False)
        self._added_paths = {str(a.get("path") or "").lower() for a in self.config.apps()}
        shown = filtered[: self._limit]
        for entry in shown:
            row = self._row_for(entry)
            self._list_layout.addWidget(row["widget"])
            self._rows.append(row)
        if len(filtered) > len(shown):
            more = QPushButton(f"Показать ещё ({len(filtered) - len(shown)})", self._host)
            more.setObjectName("Secondary")
            more.setCursor(Qt.PointingHandCursor)
            more.clicked.connect(self._show_more)
            holder = QWidget(self._host)
            holder.setObjectName("Transparent")
            wrap = QHBoxLayout(holder)
            wrap.setContentsMargins(0, 4, 0, 4)
            wrap.addStretch(1)
            wrap.addWidget(more)
            wrap.addStretch(1)
            self._list_layout.addWidget(holder)
        self._list_layout.addStretch(1)
        total = len(self._all)
        self._count.setText(f"Найдено: {len(filtered)} из {total}" if self._query else f"Программ: {total}")

    def _row_for(self, entry: dict[str, Any]) -> dict[str, Any]:
        path = str(entry.get("path") or "").lower()
        name = str(entry.get("name") or "")
        key = (path, name)
        row = self._row_pool.get(key)
        if row is None:
            row = self._build_row(entry, path in self._added_paths)
            self._row_pool[key] = row
            self._row_widget_ids.add(id(row["widget"]))
        added = path in self._added_paths
        if bool(row.get("added")) != added:
            self._style_row_button(row, added)
        return row

    def _show_more(self) -> None:
        self._limit += PAGE_SIZE
        self._render()

    def _build_row(self, entry: dict[str, Any], added: bool) -> dict[str, Any]:
        widget = QFrame(self._host)
        widget.setObjectName("LibraryRow")
        widget.setAttribute(Qt.WA_Hover, True)
        widget.setFixedHeight(52)
        full_path = str(entry.get("path") or "")
        widget.setToolTip(full_path)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(10, 6, 8, 6)
        layout.setSpacing(10)

        icon_label = QLabel(widget)
        icon_label.setFixedSize(30, 30)
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setPixmap(app_pixmap(full_path, str(entry.get("name") or "?"), 28))
        layout.addWidget(icon_label)

        name = ElidedLabel(str(entry.get("name") or "Программа"), widget)
        name.setStyleSheet("font-weight: 600; font-size: 13px;")
        name.setToolTip(full_path)
        layout.addWidget(name, 1)

        btn = QPushButton(widget)
        btn.setFixedWidth(106)
        btn.setCursor(Qt.PointingHandCursor)
        row = {"widget": widget, "entry": entry, "button": btn, "path": full_path.lower(), "added": None}
        btn.clicked.connect(lambda _=False, e=dict(entry): self.add_requested.emit(e))
        layout.addWidget(btn)
        self._style_row_button(row, added)
        return row

    def _style_row_button(self, row: dict[str, Any], added: bool) -> None:
        if row.get("added") is added:
            return
        row["added"] = added
        btn: QPushButton = row["button"]
        if added:
            btn.setText("Добавлено")
            btn.setObjectName("Secondary")
            btn.setEnabled(False)
        else:
            btn.setText("Добавить")
            btn.setObjectName("Primary")
            btn.setEnabled(True)
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def on_library_changed(self) -> None:
        added_paths = {str(a.get("path") or "").lower() for a in self.config.apps()}
        for row in self._row_pool.values():
            self._style_row_button(row, row["path"] in added_paths)

    def _clear_row_pool(self) -> None:
        self._clear_rows()
        for row in self._row_pool.values():
            row["widget"].setParent(None)
            row["widget"].deleteLater()
        self._row_pool.clear()
        self._row_widget_ids.clear()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
