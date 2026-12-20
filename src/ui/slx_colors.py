"""SlX: выбор любого цвета — готовая палитра и свой цвет через системный диалог."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QFrame,
    QGridLayout,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from core.i18n import tr

PALETTE: tuple[str, ...] = (
    "#ff1744", "#ff3b6b", "#ff5252", "#ff8a3d", "#ffa726", "#ffd166", "#ffeb3b", "#cddc39",
    "#8bc34a", "#4caf50", "#2ee6a6", "#00bfa5", "#00bcd4", "#4da3ff", "#2196f3", "#3f51b5",
    "#5c6bc0", "#7c4dff", "#9c27b0", "#e91e63", "#f06292", "#ff80ab", "#ffccbc", "#ffab91",
    "#ffffff", "#e0e0e0", "#bdbdbd", "#9e9e9e", "#757575", "#616161", "#424242", "#212121",
    "#000000", "#5d4037", "#795548", "#8d6e63", "#a1887f", "#bcaaa4", "#d7ccc8", "#efebe9",
    "#ff7043", "#f4511e", "#d84315", "#6a1b9a", "#4a148c", "#0d47a1", "#01579b", "#004d40",
)


class ColorPaletteWidget(QFrame):
    """Палитра из готовых цветов и кнопка «Свой цвет…»."""

    colorSelected = Signal(str)

    def __init__(self, current: str = "#ff3b6b", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardFlat")
        self.setProperty("_qss_dynamic", True)
        self._current = ColorPickerButton.normalize(current)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        for index, color in enumerate(PALETTE):
            button = QPushButton(self)
            button.setFixedSize(22, 22)
            button.setCursor(Qt.PointingHandCursor)
            selected = color.lower() == self._current.lower()
            border = "2px solid #ffffff" if selected else "1px solid #3a3a44"
            button.setStyleSheet(
                f"QPushButton {{ background: {color}; border: {border}; border-radius: 5px; padding: 0; }}"
                "QPushButton:hover { border: 2px solid #ffffff; }"
            )
            button.setToolTip(color)
            button.clicked.connect(lambda _=False, value=color: self.colorSelected.emit(value))
            grid.addWidget(button, index // 8, index % 8)
        layout.addLayout(grid)
        custom = QPushButton(tr("Свой цвет…"), self)
        custom.setObjectName("Secondary")
        custom.setCursor(Qt.PointingHandCursor)
        custom.clicked.connect(self._pick_custom)
        layout.addWidget(custom)

    def _pick_custom(self) -> None:
        color = QColorDialog.getColor(QColor(self._current), self, tr("Выберите цвет"))
        if color.isValid():
            self.colorSelected.emit(color.name())


class ColorPickerButton(QPushButton):
    """Круглая кнопка текущего цвета: открывает палитру и выбор любого цвета."""

    colorChanged = Signal(str)

    def __init__(self, color: str = "#ff3b6b", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = self.normalize(color)
        self._menu: QMenu | None = None
        self.setFixedSize(26, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("Цвет: нажмите, чтобы выбрать любой цвет"))
        self.clicked.connect(self.open_picker)
        self._refresh()

    @staticmethod
    def normalize(value: str) -> str:
        color = QColor(str(value or ""))
        return color.name() if color.isValid() else "#ff3b6b"

    @property
    def color(self) -> str:
        return self._color

    def set_color(self, color: str, emit: bool = True) -> None:
        clean = self.normalize(color)
        changed = clean != self._color
        self._color = clean
        self._refresh()
        if emit and changed:
            self.colorChanged.emit(clean)

    def _refresh(self) -> None:
        self.setStyleSheet(
            f"QPushButton {{ background: {self._color}; border: 2px solid #ffffff; border-radius: 13px; padding: 0; }}"
            "QPushButton:hover { border-color: #ffd166; }"
        )

    def open_picker(self) -> None:
        menu = QMenu(self)
        host = ColorPaletteWidget(self._color, menu)
        host.colorSelected.connect(lambda color: self._choose(color, menu))
        action = QWidgetAction(menu)
        action.setDefaultWidget(host)
        menu.addAction(action)
        self._menu = menu
        menu.popup(self.mapToGlobal(QPoint(0, self.height() + 6)))

    def _choose(self, color: str, menu: QMenu) -> None:
        self.set_color(color)
        menu.close()
