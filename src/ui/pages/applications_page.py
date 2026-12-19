"""Разделы «Приложения» и «ХАБ»: самостоятельные страницы с собственными вкладками."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QStackedWidget, QVBoxLayout, QWidget


class _TabbedSection(QWidget):
    def __init__(self, parent: QWidget | None, titles: list[str]) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        bar = QWidget(self)
        bar.setObjectName("Transparent")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(26, 14, 26, 0)
        bar_layout.setSpacing(8)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._tabs: list[QPushButton] = []
        for index, title in enumerate(titles):
            btn = QPushButton(title, bar)
            btn.setObjectName("Chip")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=index: self.show_tab(i))
            self._group.addButton(btn)
            self._tabs.append(btn)
            bar_layout.addWidget(btn)
        bar_layout.addStretch(1)
        root.addWidget(bar)
        self.stack = QStackedWidget(self)
        self.stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        root.addWidget(self.stack, 1)
        if self._tabs:
            self._tabs[0].setChecked(True)

    def show_tab(self, index: int) -> None:
        index = max(0, min(self.stack.count() - 1, int(index)))
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self._tabs):
            btn.setChecked(i == index)
        self._on_tab_changed(index)

    def _on_tab_changed(self, index: int) -> None:
        pass

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme


class ApplicationsPage(_TabbedSection):
    def __init__(
        self,
        home_page: QWidget,
        autoclicker_page: QWidget,
        soundpad_page: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        titles = ["Приложения", "Автокликер"]
        if soundpad_page is not None:
            titles.append("Саундпад")
        super().__init__(parent, titles)
        self.home_page = home_page
        self.autoclicker_page = autoclicker_page
        self.soundpad_page = soundpad_page
        self.stack.addWidget(home_page)
        self.stack.addWidget(autoclicker_page)
        if soundpad_page is not None:
            self.stack.addWidget(soundpad_page)

    def show_apps(self) -> None:
        self.show_tab(0)

    def show_autoclicker(self) -> None:
        self.show_tab(1)

    def show_soundpad(self) -> None:
        self.show_tab(2)


class HubPage(_TabbedSection):
    def __init__(
        self,
        catalog_page: QWidget,
        library_page: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, ["Каталог", "Библиотека"])
        self.catalog_page = catalog_page
        self.library_page = library_page
        self.stack.addWidget(catalog_page)
        self.stack.addWidget(library_page)

    def _on_tab_changed(self, index: int) -> None:
        target = self.catalog_page if index == 0 else self.library_page
        ensure = getattr(target, "ensure_loaded", None)
        if callable(ensure):
            ensure()

    def show_catalog(self) -> None:
        self.show_tab(0)
        ensure = getattr(self.catalog_page, "ensure_loaded", None)
        if callable(ensure):
            ensure()

    def show_library(self) -> None:
        self.show_tab(1)
        ensure = getattr(self.library_page, "ensure_loaded", None)
        if callable(ensure):
            ensure()
