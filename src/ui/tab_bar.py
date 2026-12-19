"""Браузерная полоса вкладок Slotar: переключение разделов, закрытие и кнопка «+»."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget


class BrowserTab(QFrame):
    selected = Signal(str)
    closed = Signal(str)

    def __init__(self, key: str, title: str, active: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName("BrowserTab")
        self.setProperty("_qss_dynamic", True)
        self.setProperty("active", "true" if active else "false")
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 4, 0)
        layout.setSpacing(4)
        self._label = QLabel(title, self)
        self._label.setObjectName("BrowserTabLabel")
        self._label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._label)
        self._close = QPushButton("×", self)
        self._close.setObjectName("BrowserTabClose")
        self._close.setCursor(Qt.PointingHandCursor)
        self._close.setFixedSize(22, 22)
        self._close.setToolTip("Закрыть вкладку")
        self._close.clicked.connect(lambda: self.closed.emit(self.key))
        layout.addWidget(self._close)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.selected.emit(self.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class BrowserTabBar(QWidget):
    tab_selected = Signal(str)
    tab_closed = Signal(str)
    add_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BrowserTabBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(42)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(12, 6, 12, 0)
        self._layout.setSpacing(5)
        self._tabs: list[BrowserTab] = []
        self._plus = QPushButton("+", self)
        self._plus.setObjectName("BrowserTabPlus")
        self._plus.setCursor(Qt.PointingHandCursor)
        self._plus.setFixedSize(32, 32)
        self._plus.setToolTip("Открыть раздел в новой вкладке")
        self._plus.clicked.connect(self.add_requested.emit)
        self._layout.addWidget(self._plus, 0, Qt.AlignBottom)
        self._layout.addStretch(1)

    def plus_global_pos(self) -> QPoint:
        return self._plus.mapToGlobal(QPoint(0, self._plus.height()))

    def set_tabs(self, keys: list[str], active_key: str, titles: dict[str, str]) -> None:
        for tab in self._tabs:
            tab.setParent(None)
            tab.deleteLater()
        self._tabs.clear()
        self._layout.removeWidget(self._plus)
        index = 0
        for key in keys:
            tab = BrowserTab(key, titles.get(key, key), key == active_key, self)
            tab.selected.connect(self.tab_selected.emit)
            tab.closed.connect(self.tab_closed.emit)
            self._layout.insertWidget(index, tab, 0, Qt.AlignBottom)
            self._tabs.append(tab)
            index += 1
        self._layout.insertWidget(index, self._plus, 0, Qt.AlignBottom)
        self._plus.raise_()
