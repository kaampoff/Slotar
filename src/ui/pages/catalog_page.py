"""Витрина «Новинки»: обновляемый каталог приложений в ХАБе Slotar."""
from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core import catalog as catalog_core
from ui.icons import Glyph
from ui.widgets import Pill


class CatalogCard(QFrame):
    search_requested = Signal(str)

    def __init__(self, item: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CatalogCard")
        self.setProperty("_qss_dynamic", True)
        self.item = dict(item)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)

        icon = Glyph("apps", "accent", 22, self)
        layout.addWidget(icon, 0, Qt.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        name = QLabel(str(item.get("name") or "Приложение"), self)
        name.setStyleSheet("font-size: 15px; font-weight: 700;")
        title_row.addWidget(name)
        if catalog_core.is_new_item(item):
            title_row.addWidget(Pill("Новинка", "accent", self))
        category = str(item.get("category") or "Приложения")
        title_row.addWidget(Pill(category, "info", self))
        title_row.addStretch(1)
        text_col.addLayout(title_row)

        description = str(item.get("description") or "").strip()
        if description:
            desc = QLabel(description, self)
            desc.setObjectName("Small")
            desc.setWordWrap(True)
            text_col.addWidget(desc)

        added = catalog_core.format_added(str(item.get("added") or ""))
        if added:
            added_label = QLabel(f"Добавлено: {added}", self)
            added_label.setObjectName("Caption")
            text_col.addWidget(added_label)
        layout.addLayout(text_col, 1)

        actions = QVBoxLayout()
        actions.setSpacing(8)
        find_btn = QPushButton("Найти в библиотеке", self)
        find_btn.setObjectName("Secondary")
        find_btn.setCursor(Qt.PointingHandCursor)
        find_btn.clicked.connect(self._on_find)
        actions.addWidget(find_btn)
        url = str(item.get("url") or "").strip()
        if url:
            site_btn = QPushButton("Скачать ↗", self)
            site_btn.setObjectName("Primary")
            site_btn.setCursor(Qt.PointingHandCursor)
            site_btn.setToolTip(url)
            site_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
            actions.addWidget(site_btn)
        actions.addStretch(1)
        layout.addLayout(actions, 0)

    def _on_find(self) -> None:
        keywords = self.item.get("keywords") or []
        query = str(keywords[0] if keywords else self.item.get("name") or "")
        self.search_requested.emit(query)


class CatalogPage(QWidget):
    search_requested = Signal(str)
    notify = Signal(str, str)
    _fetch_finished = Signal(object, bool, str)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._loaded = False
        self._refreshing = False
        self._manual_refresh = False
        self._catalog: dict[str, Any] = catalog_core.load_cached_catalog()
        self._filter = "Все"
        self._filter_buttons: list[QPushButton] = []
        self._cards: list[CatalogCard] = []
        self._fetch_finished.connect(self._on_fetch_finished)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)
        host = QWidget()
        host.setObjectName("PageBody")
        scroll.setWidget(host)
        outer = QVBoxLayout(host)
        outer.setContentsMargins(26, 18, 26, 30)
        outer.setSpacing(12)
        outer.setAlignment(Qt.AlignTop)

        content = QWidget(host)
        content.setObjectName("Transparent")
        content.setMaximumWidth(1040)
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(12)
        outer.addWidget(content)

        header = QHBoxLayout()
        header.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel("Витрина новинок", content)
        title.setObjectName("H1")
        subtitle = QLabel(
            "Новые приложения и полезные программы ХАБа Slotar. Каталог обновляется из репозитория - "
            "новинки появляются здесь без обновления программы.",
            content,
        )
        subtitle.setObjectName("Small")
        subtitle.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col, 1)
        self._refresh_btn = QPushButton("Обновить каталог", content)
        self._refresh_btn.setObjectName("Secondary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.setMinimumWidth(170)
        self._refresh_btn.clicked.connect(lambda: self._refresh_remote(manual=True))
        header.addWidget(self._refresh_btn, 0, Qt.AlignTop)
        self._content_layout.addLayout(header)

        self._updated_label = QLabel("", content)
        self._updated_label.setObjectName("Caption")
        self._content_layout.addWidget(self._updated_label)

        self._filters_box = QHBoxLayout()
        self._filters_box.setSpacing(8)
        self._content_layout.addLayout(self._filters_box)

        self._list_box = QVBoxLayout()
        self._list_box.setSpacing(10)
        self._content_layout.addLayout(self._list_box)

        self._empty_label = QLabel("В этой категории пока нет приложений", content)
        self._empty_label.setObjectName("Small")
        self._empty_label.setVisible(False)
        self._content_layout.addWidget(self._empty_label)

        self._render(self._catalog)

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        self._refresh_remote(manual=False)

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_filters(self) -> None:
        while self._filters_box.count():
            item = self._filters_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._filter_buttons.clear()
        categories = sorted({str(i.get("category") or "Приложения") for i in self._catalog.get("items") or []})
        labels = ["Все", "Новинки", *categories]
        if self._filter not in labels:
            self._filter = "Все"
        for label in labels:
            btn = QPushButton(label, self)
            btn.setObjectName("Chip")
            btn.setCheckable(True)
            btn.setChecked(label == self._filter)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, value=label: self._set_filter(value))
            self._filters_box.addWidget(btn)
            self._filter_buttons.append(btn)
        self._filters_box.addStretch(1)

    def _set_filter(self, value: str) -> None:
        self._filter = value
        for btn in self._filter_buttons:
            btn.setChecked(btn.text() == value)
        self._render_cards()

    def _render(self, catalog: dict[str, Any]) -> None:
        self._catalog = catalog
        updated = catalog_core.format_added(str(catalog.get("updated") or ""))
        items = catalog.get("items") or []
        if updated:
            self._updated_label.setText(f"Каталог обновлён: {updated} · приложений: {len(items)}")
        else:
            self._updated_label.setText(f"Приложений в каталоге: {len(items)}")
        self._rebuild_filters()
        self._render_cards()

    def _render_cards(self) -> None:
        self._clear_layout(self._list_box)
        self._cards.clear()
        items = list(self._catalog.get("items") or [])
        if self._filter == "Новинки":
            items = [item for item in items if catalog_core.is_new_item(item)]
        elif self._filter != "Все":
            items = [item for item in items if str(item.get("category") or "Приложения") == self._filter]
        for item in items:
            card = CatalogCard(item, self)
            card.search_requested.connect(self.search_requested.emit)
            self._list_box.addWidget(card)
            self._cards.append(card)
        self._empty_label.setVisible(not items)

    def _refresh_remote(self, manual: bool) -> None:
        if self._refreshing:
            if manual:
                self.notify.emit("Каталог уже обновляется…", "info")
            return
        self._refreshing = True
        self._manual_refresh = manual
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("Обновляем…")

        def worker() -> None:
            try:
                catalog = catalog_core.fetch_catalog()
                self._fetch_finished.emit(catalog, True, "")
            except Exception as exc:
                self._fetch_finished.emit(None, False, str(exc))

        threading.Thread(target=worker, name="slotar-catalog", daemon=True).start()

    def _on_fetch_finished(self, catalog: Any, ok: bool, error: str) -> None:
        self._refreshing = False
        self._refresh_btn.setEnabled(True)
        self._refresh_btn.setText("Обновить каталог")
        manual = self._manual_refresh
        self._manual_refresh = False
        if ok and isinstance(catalog, dict) and catalog.get("items"):
            self._render(catalog)
            if manual:
                self.notify.emit("Каталог новинок обновлён", "success")
        elif manual:
            self.notify.emit(f"Не удалось обновить каталог: {error or 'нет соединения'}", "warning")
