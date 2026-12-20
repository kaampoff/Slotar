"""Разделы «Приложения» (крупные карточки инструментов) и «ХАБ» (приложения пользователя)."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.pages.main_menu_page import SectionCard


class ApplicationsPage(QWidget):
    """Меню инструментов раздела «Приложения»: Автокликер и Саундпад."""

    def __init__(
        self,
        autoclicker_page: QWidget,
        soundpad_page: QWidget,
        slx_page: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.autoclicker_page = autoclicker_page
        self.soundpad_page = soundpad_page
        self.slx_page = slx_page
        self._theme: dict[str, Any] = {}
        self._cards: list[SectionCard] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._back_bar = QWidget(self)
        self._back_bar.setObjectName("Transparent")
        back_layout = QHBoxLayout(self._back_bar)
        back_layout.setContentsMargins(26, 14, 26, 0)
        back_layout.setSpacing(8)
        back_btn = QPushButton("← Приложения", self._back_bar)
        back_btn.setObjectName("Ghost")
        back_btn.setCursor(Qt.PointingHandCursor)
        back_btn.clicked.connect(self.show_menu)
        back_layout.addWidget(back_btn)
        back_layout.addStretch(1)
        self._back_bar.setVisible(False)
        root.addWidget(self._back_bar)

        self.stack = QStackedWidget(self)
        self.stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        root.addWidget(self.stack, 1)

        self._menu_page = self._build_menu()
        self.stack.addWidget(self._menu_page)
        self.stack.addWidget(autoclicker_page)
        self.stack.addWidget(soundpad_page)
        if slx_page is not None:
            self.stack.addWidget(slx_page)
        self.stack.setCurrentIndex(0)

    def _build_menu(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("Page")
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)

        host = QWidget()
        host.setObjectName("PageBody")
        scroll.setWidget(host)
        host_row = QHBoxLayout(host)
        host_row.setContentsMargins(40, 28, 40, 28)
        host_row.setSpacing(0)

        content = QWidget(host)
        content.setObjectName("Transparent")
        content.setMaximumWidth(860)
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        host_row.addWidget(content, 1, Qt.AlignHCenter)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)
        title = QLabel("Приложения", content)
        title.setObjectName("H1")
        layout.addWidget(title)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(28)
        cards = [
            ("autoclicker", "Автокликер", "clock", "accent_2"),
            ("soundpad", "Саундпад", "headphone", "accent"),
            ("slx", "SlX", "video", "success"),
        ]
        for index, (key, card_title, icon_name, accent_key) in enumerate(cards):
            card = SectionCard(key, card_title, icon_name, accent_key, content)
            card.setMinimumSize(240, 280)
            card.clicked.connect(self._on_card_clicked)
            grid.addWidget(card, 0, index)
            grid.setColumnStretch(index, 1)
            self._cards.append(card)
        layout.addLayout(grid)
        layout.addStretch(1)
        return page

    def _on_card_clicked(self, key: str) -> None:
        if key == "autoclicker":
            self.show_autoclicker()
        elif key == "soundpad":
            self.show_soundpad()
        elif key == "slx":
            self.show_slx()

    def show_menu(self) -> None:
        self._back_bar.setVisible(False)
        self.stack.setCurrentIndex(0)

    def show_apps(self) -> None:
        self.show_menu()

    def show_autoclicker(self) -> None:
        self._back_bar.setVisible(True)
        self.stack.setCurrentIndex(1)

    def show_soundpad(self) -> None:
        self._back_bar.setVisible(True)
        self.stack.setCurrentIndex(2)

    def show_slx(self) -> None:
        if self.slx_page is None:
            return
        self._back_bar.setVisible(True)
        self.stack.setCurrentIndex(3)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        for card in self._cards:
            card.apply_theme(self._theme)


class HubPage(QWidget):
    """ХАБ: плитки приложений, которые пользователь сам добавил, и библиотека."""

    def __init__(
        self,
        home_page: QWidget,
        library_page: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.home_page = home_page
        self.library_page = library_page

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._back_bar = QWidget(self)
        self._back_bar.setObjectName("Transparent")
        back_layout = QHBoxLayout(self._back_bar)
        back_layout.setContentsMargins(26, 14, 26, 0)
        back_layout.setSpacing(8)
        back_btn = QPushButton("← ХАБ", self._back_bar)
        back_btn.setObjectName("Ghost")
        back_btn.setCursor(Qt.PointingHandCursor)
        back_btn.clicked.connect(self.show_home)
        back_layout.addWidget(back_btn)
        back_layout.addStretch(1)
        self._back_bar.setVisible(False)
        root.addWidget(self._back_bar)

        self.stack = QStackedWidget(self)
        self.stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        root.addWidget(self.stack, 1)
        self.stack.addWidget(home_page)
        self.stack.addWidget(library_page)
        self.stack.setCurrentIndex(0)

    def show_home(self) -> None:
        self._back_bar.setVisible(False)
        self.stack.setCurrentIndex(0)

    def show_catalog(self) -> None:
        self.show_home()

    def show_library(self) -> None:
        self._back_bar.setVisible(True)
        self.stack.setCurrentIndex(1)
        ensure = getattr(self.library_page, "ensure_loaded", None)
        if callable(ensure):
            ensure()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
