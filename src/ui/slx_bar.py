"""SlX: плавающая панель скриншотера поверх всех окон (открывается по горячей клавише)."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.i18n import tr
from ui.slx_colors import ColorPickerButton


class SlxCaptureBar(QWidget):
    """Плавающая панель SlX: поверх всех окон, перетаскивается мышью."""

    BAR_TOOLS: tuple[tuple[str, str, str], ...] = (
        ("blur", "Размытие", "Размытие области на снимке"),
        ("pixelate", "Пиксели", "Пикселизация области на снимке"),
        ("text", "Текст", "Добавить текст на снимок"),
        ("emoji", "Смайлик", "Добавить смайлик на снимок"),
        ("circle", "Круг", "Нарисовать круг или овал"),
        ("arrow", "Стрелка", "Нарисовать стрелку"),
    )

    def __init__(self, page: Any) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.page = page
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("SlX")
        self._drag_offset: QPoint | None = None
        self._buttons: list[QPushButton] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._panel = QFrame(self)
        self._panel.setObjectName("QuickSettingsPanel")
        self._panel.setProperty("_qss_dynamic", True)
        outer.addWidget(self._panel)
        layout = QHBoxLayout(self._panel)
        layout.setContentsMargins(12, 8, 10, 8)
        layout.setSpacing(6)

        brand = QLabel("SlX", self._panel)
        brand.setStyleSheet("font-size: 15px; font-weight: 800; color: #ff3b6b;")
        brand.setToolTip(tr("Панель SlX"))
        layout.addWidget(brand)

        self._add_button(layout, tr("Экран"), tr("Скриншот всего экрана и открытие редактора"), self._do_full)
        self._add_button(layout, tr("Область"), tr("Выделить область экрана"), self._do_region)
        layout.addWidget(self._separator())
        for key, title, tip in self.BAR_TOOLS:
            self._add_button(layout, tr(title), tr(tip), lambda _=False, k=key: self._do_tool(k))
        self._add_button(layout, tr("Фото с экрана"), tr("Вставить фрагмент экрана на снимок"), self._do_photo)
        layout.addWidget(self._separator())
        self._record_btn = self._add_button(layout, tr("Запись"), tr("Начать или остановить запись экрана"), self._do_record)
        self._color_button = ColorPickerButton(getattr(page, "draw_color", "#ff3b6b"), self._panel)
        self._color_button.colorChanged.connect(self._on_color_changed)
        layout.addWidget(self._color_button, 0, Qt.AlignVCenter)
        close_btn = QPushButton("×", self._panel)
        close_btn.setObjectName("Ghost")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(30, 30)
        close_btn.setStyleSheet("font-size: 18px; font-weight: 600;")
        close_btn.setToolTip(tr("Закрыть панель"))
        close_btn.clicked.connect(self.hide)
        layout.addWidget(close_btn)

    def _add_button(self, layout: QHBoxLayout, text: str, tip: str, callback: Any) -> QPushButton:
        button = QPushButton(text, self._panel)
        button.setObjectName("Chip")
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tip)
        button.clicked.connect(callback)
        layout.addWidget(button)
        self._buttons.append(button)
        return button

    def _separator(self) -> QFrame:
        line = QFrame(self._panel)
        line.setObjectName("Separator")
        line.setFixedWidth(1)
        line.setMinimumHeight(22)
        return line

    # ---------- действия ----------
    def _run_after_hide(self, callback: Any, delay_ms: int = 140) -> None:
        """Даёт окну панели исчезнуть с экрана, чтобы она не попала на снимок."""
        self.hide()
        QTimer.singleShot(delay_ms, callback)

    def _do_full(self) -> None:
        self._run_after_hide(self.page.capture_full)

    def _do_region(self) -> None:
        self._run_after_hide(self.page.capture_region)

    def _do_tool(self, tool: str) -> None:
        self._run_after_hide(lambda value=tool: self.page.open_tool(value))

    def _do_photo(self) -> None:
        self._run_after_hide(lambda: self.page.open_tool("photo"))

    def _do_record(self) -> None:
        self.hide()
        page = self.page
        if getattr(page, "recording_active", lambda: False)():
            page.stop_recording()
        else:
            page.start_recording()

    def _on_color_changed(self, color: str) -> None:
        try:
            self.page.set_draw_color(color)
        except Exception:
            pass

    def set_color(self, color: str) -> None:
        self._color_button.blockSignals(True)
        self._color_button.set_color(color, emit=False)
        self._color_button.blockSignals(False)

    def sync_from_page(self) -> None:
        self.set_color(getattr(self.page, "draw_color", "#ff3b6b"))
        recording = bool(getattr(self.page, "recording_active", lambda: False)())
        self._record_btn.setText(tr("Остановить запись") if recording else tr("Запись"))

    # ---------- показ и перетаскивание ----------
    def open_bar(self) -> None:
        self.sync_from_page()
        self.adjustSize()
        screen = None
        try:
            from PySide6.QtWidgets import QApplication

            screen = QApplication.primaryScreen()
        except Exception:
            screen = None
        if screen is not None:
            area = screen.availableGeometry()
            x = area.center().x() - self.width() // 2
            y = area.top() + 14
            self.move(QPoint(max(area.left() + 8, x), y))
        self.show()
        self.raise_()
        self.activateWindow()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)
