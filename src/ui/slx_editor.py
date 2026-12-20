"""SlX: окно редактора снимка экрана: размытие, пикселизация, текст, смайлики, круг, стрелка, фото с экрана."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from core.i18n import tr
from core.icons import app_icon
from core.slx import SlxError, blur_region, capture_virtual_screen, pixelate_region, save_image, slx_dir
from ui.slx_colors import ColorPickerButton
from ui.slx_region import RegionSelector

EMOJIS: tuple[str, ...] = (
    "😀", "😃", "😄", "😁", "😆", "😅", "😂", "🤣",
    "🙂", "😉", "😊", "😍", "🥰", "😘", "😎", "🤩",
    "🥳", "🤔", "🤨", "😴", "😢", "😭", "😡", "🤬",
    "😱", "🤯", "🤢", "🤮", "🤠", "🤡", "👻", "💀",
    "👽", "🤖", "👍", "👎", "👌", "👏", "🙏", "💪",
    "❤️", "🧡", "💛", "💚", "💙", "💜", "🔥", "✨",
    "🎉", "💯", "🚀", "👀",
)

TOOLS: tuple[tuple[str, str, str], ...] = (
    ("blur", "Размытие", "Проведите мышью по области, чтобы размыть её"),
    ("pixelate", "Пикселизация", "Проведите мышью по области, чтобы замазать её пикселями"),
    ("text", "Текст", "Нажмите на снимок и введите текст"),
    ("emoji", "Смайлики", "Выберите смайлик и нажмите на снимок"),
    ("circle", "Круг", "Проведите мышью, чтобы нарисовать круг или овал"),
    ("arrow", "Стрелка", "Проведите мышью от начала к концу стрелки"),
)


def _draw_arrow(painter: QPainter, start: QPointF, end: QPointF, color: QColor, width: float) -> None:
    painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawLine(start, end)
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    length = math.hypot(dx, dy)
    if length < 1.0:
        return
    angle = math.atan2(dy, dx)
    head = max(width * 3.2, min(width * 6.0, length * 0.35))
    spread = math.radians(26.0)
    left = QPointF(
        end.x() - head * math.cos(angle - spread),
        end.y() - head * math.sin(angle - spread),
    )
    right = QPointF(
        end.x() - head * math.cos(angle + spread),
        end.y() - head * math.sin(angle + spread),
    )
    painter.drawLine(end, left)
    painter.drawLine(end, right)


class SlxCanvas(QWidget):
    """Область просмотра и редактирования изображения."""

    def __init__(self, editor: "SlxEditor") -> None:
        super().__init__(editor)
        self.editor = editor
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(480, 320)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self._drag_start: QPointF | None = None
        self._drag_end: QPointF | None = None
        self._hover: QPoint | None = None

    # ---------- геометрия ----------
    def _display_rect(self) -> QRectF:
        image = self.editor.image
        if image is None or image.isNull():
            return QRectF()
        pad = 14.0
        available_w = max(1.0, self.width() - pad * 2)
        available_h = max(1.0, self.height() - pad * 2)
        scale = min(available_w / image.width(), available_h / image.height())
        scale = max(0.02, min(scale, 4.0))
        width = image.width() * scale
        height = image.height() * scale
        return QRectF((self.width() - width) / 2.0, (self.height() - height) / 2.0, width, height)

    def _scale(self) -> float:
        image = self.editor.image
        rect = self._display_rect()
        if image is None or image.isNull() or rect.width() <= 0:
            return 1.0
        return rect.width() / float(image.width())

    def _to_image(self, pos: QPointF) -> QPoint:
        image = self.editor.image
        rect = self._display_rect()
        if image is None or image.isNull() or rect.width() <= 0:
            return QPoint(0, 0)
        scale = self._scale()
        x = int(round((pos.x() - rect.left()) / scale))
        y = int(round((pos.y() - rect.top()) / scale))
        return QPoint(max(0, min(image.width() - 1, x)), max(0, min(image.height() - 1, y)))

    def _to_widget(self, point: QPointF) -> QPointF:
        rect = self._display_rect()
        scale = self._scale()
        return QPointF(rect.left() + point.x() * scale, rect.top() + point.y() * scale)

    def _to_widget_rect(self, img_rect: QRect) -> QRectF:
        rect = self._display_rect()
        scale = self._scale()
        return QRectF(
            rect.left() + img_rect.x() * scale,
            rect.top() + img_rect.y() * scale,
            img_rect.width() * scale,
            img_rect.height() * scale,
        )

    # ---------- отрисовка ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        image = self.editor.image
        if image is None or image.isNull():
            painter.end()
            return
        target = self._display_rect()
        painter.drawImage(target, image)
        painter.setPen(QPen(QColor("#3a3a44"), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(target.adjusted(-0.5, -0.5, 0.5, 0.5))

        tool = self.editor.current_tool
        if self._drag_start is not None and self._drag_end is not None:
            if tool in ("blur", "pixelate"):
                img_rect = QRect(self._to_image(self._drag_start), self._to_image(self._drag_end)).normalized()
                widget_rect = self._to_widget_rect(img_rect)
                tint = QColor("#ff3b6b" if tool == "blur" else "#ffd166")
                tint.setAlpha(60)
                painter.fillRect(widget_rect, tint)
                painter.setPen(QPen(QColor("#ffffff"), 1.5, Qt.DashLine))
                painter.drawRect(widget_rect)
                label = tr("Размытие") if tool == "blur" else tr("Пикселизация")
                font = QFont()
                font.setPixelSize(12)
                painter.setFont(font)
                painter.setPen(QColor("#ffffff"))
                painter.drawText(widget_rect.adjusted(4, 2, -2, -2), int(Qt.AlignLeft | Qt.AlignTop), label)
            elif tool == "circle":
                start = self._to_widget(self._drag_start)
                end = self._to_widget(self._drag_end)
                rect = QRectF(start, end).normalized()
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(self.editor.current_color), 2.0))
                painter.drawEllipse(rect)
            elif tool == "arrow":
                start = self._to_widget(self._drag_start)
                end = self._to_widget(self._drag_end)
                _draw_arrow(painter, start, end, QColor(self.editor.current_color), 2.0)

        if self._hover is not None and tool == "emoji" and self.editor.current_emoji:
            scale = self._scale()
            widget_point = self._to_widget(QPointF(self._hover))
            size = max(24, int(self.editor.current_font_size * 2 * scale))
            font = QFont("Segoe UI Emoji")
            font.setPixelSize(size)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                QRectF(widget_point.x() - size / 2, widget_point.y() - size / 2, size, size),
                int(Qt.AlignCenter),
                self.editor.current_emoji,
            )

        pending = self.editor.pending_image
        if self._hover is not None and tool == "place" and pending is not None and not pending.isNull():
            scale = self._scale()
            widget_point = self._to_widget(QPointF(self._hover))
            w = pending.width() * scale
            h = pending.height() * scale
            target_rect = QRectF(widget_point.x() - w / 2, widget_point.y() - h / 2, w, h)
            painter.fillRect(target_rect, QColor(0, 0, 0, 70))
            painter.drawImage(target_rect, pending)
            painter.setPen(QPen(QColor("#ffffff"), 1.5, Qt.DashLine))
            painter.drawRect(target_rect)
        painter.end()

    # ---------- события ----------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.RightButton:
            self.editor.set_tool("none")
            event.accept()
            return
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        point = self._to_image(pos)
        tool = self.editor.current_tool
        if tool in ("blur", "pixelate", "circle", "arrow"):
            self._drag_start = pos
            self._drag_end = pos
            self.update()
        elif tool == "text":
            self.editor.request_text_at(point)
        elif tool == "emoji":
            self.editor.place_emoji_at(point)
        elif tool == "place":
            self.editor.place_pending_at(point)
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if self._drag_start is not None:
            self._drag_end = pos
            self.update()
        else:
            tool = self.editor.current_tool
            if tool in ("emoji", "place"):
                self._hover = self._to_image(pos)
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._drag_start is not None:
            start_pos = self._drag_start
            end_pos = event.position()
            start = self._to_image(QPointF(start_pos))
            end = self._to_image(end_pos)
            tool = self.editor.current_tool
            self._drag_start = None
            self._drag_end = None
            if tool in ("blur", "pixelate"):
                rect = QRect(start, end).normalized().intersected(QRect(0, 0, self.editor.image.width(), self.editor.image.height()))
                if rect.width() >= 3 and rect.height() >= 3:
                    self.editor.apply_region_tool(rect)
            elif tool == "circle":
                rect = QRect(start, end).normalized()
                if rect.width() >= 4 and rect.height() >= 4:
                    self.editor.apply_circle(rect)
            elif tool == "arrow":
                if abs(end.x() - start.x()) + abs(end.y() - start.y()) >= 4:
                    self.editor.apply_arrow(start, end)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self.update()
        super().leaveEvent(event)


class SlxEditor(QWidget):
    """Окно редактора снимка SlX."""

    saved = Signal(str)
    color_changed = Signal(str)

    def __init__(
        self,
        config: Any,
        image: QImage,
        parent: QWidget | None = None,
        file_path: str | Path | None = None,
        initial_tool: str = "none",
        initial_color: str = "#ff3b6b",
    ) -> None:
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("SlX — " + tr("Редактор снимков"))
        try:
            self.setWindowIcon(app_icon())
        except Exception:
            pass
        self.config = config
        self.image = image.convertToFormat(QImage.Format_ARGB32)
        self._path: Path | None = Path(file_path) if file_path else None
        self._undo: list[QImage] = []
        self._tool = "none"
        self._emoji = EMOJIS[0]
        self._pending: QImage | None = None
        self._pending_photo: QImage | None = None
        self._picker: RegionSelector | None = None
        self._color = ColorPickerButton.normalize(initial_color)
        self._font_size = 28
        self._tool_buttons: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        toolbar = QFrame(self)
        toolbar.setObjectName("CardFlat")
        toolbar.setProperty("_qss_dynamic", True)
        tool_layout = QHBoxLayout(toolbar)
        tool_layout.setContentsMargins(10, 8, 10, 8)
        tool_layout.setSpacing(8)

        for key, title, tip in TOOLS:
            btn = QPushButton(tr(title), toolbar)
            btn.setObjectName("Chip")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(tr(tip))
            btn.toggled.connect(lambda checked, k=key: self._on_tool_toggled(k, checked))
            tool_layout.addWidget(btn)
            self._tool_buttons[key] = btn

        emoji_btn = QPushButton(tr("Выбрать смайлик"), toolbar)
        emoji_btn.setObjectName("Ghost")
        emoji_btn.setCursor(Qt.PointingHandCursor)
        emoji_btn.setToolTip(tr("Открыть набор смайликов"))
        emoji_btn.clicked.connect(lambda: self._open_emoji_picker(emoji_btn))
        tool_layout.addWidget(emoji_btn)

        photo_btn = QPushButton(tr("Фото с экрана"), toolbar)
        photo_btn.setObjectName("Secondary")
        photo_btn.setCursor(Qt.PointingHandCursor)
        photo_btn.setToolTip(tr("Сделать снимок области экрана и вставить его на снимок"))
        photo_btn.clicked.connect(self._start_screen_photo)
        tool_layout.addWidget(photo_btn)

        tool_layout.addSpacing(4)
        self._color_button = ColorPickerButton(self._color, toolbar)
        self._color_button.colorChanged.connect(self._on_color_changed)
        tool_layout.addWidget(self._color_button)

        self._size_combo = QComboBox(toolbar)
        self._size_combo.setMinimumWidth(86)
        self._size_combo.setToolTip(tr("Размер текста и смайликов"))
        for size in (18, 24, 32, 44, 60):
            self._size_combo.addItem(f"{size} px", size)
        self._size_combo.setCurrentIndex(2)
        self._size_combo.currentIndexChanged.connect(self._on_size_changed)
        tool_layout.addWidget(self._size_combo)

        tool_layout.addStretch(1)
        undo_btn = QPushButton(tr("Отменить"), toolbar)
        undo_btn.setObjectName("Ghost")
        undo_btn.setCursor(Qt.PointingHandCursor)
        undo_btn.setToolTip(tr("Отменить последнее действие (Ctrl+Z)"))
        undo_btn.clicked.connect(self.undo)
        tool_layout.addWidget(undo_btn)
        copy_btn = QPushButton(tr("Копировать"), toolbar)
        copy_btn.setObjectName("Secondary")
        copy_btn.setCursor(Qt.PointingHandCursor)
        copy_btn.setToolTip(tr("Скопировать снимок в буфер обмена (Ctrl+C)"))
        copy_btn.clicked.connect(self.copy_to_clipboard)
        tool_layout.addWidget(copy_btn)
        save_btn = QPushButton(tr("Сохранить"), toolbar)
        save_btn.setObjectName("Primary")
        save_btn.setCursor(Qt.PointingHandCursor)
        save_btn.setToolTip(tr("Сохранить снимок в папку SlX (Ctrl+S)"))
        save_btn.clicked.connect(self.save)
        tool_layout.addWidget(save_btn)
        close_btn = QPushButton(tr("Закрыть"), toolbar)
        close_btn.setObjectName("Ghost")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        tool_layout.addWidget(close_btn)
        root.addWidget(toolbar)

        self.canvas = SlxCanvas(self)
        root.addWidget(self.canvas, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self._hint = QLabel(tr("Выберите инструмент и работайте на снимке."), self)
        self._hint.setObjectName("Small")
        self._hint.setWordWrap(True)
        footer.addWidget(self._hint, 1)
        self._status = QLabel("", self)
        self._status.setObjectName("Small")
        footer.addWidget(self._status, 0)
        root.addLayout(footer)

        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self.undo)
        QShortcut(QKeySequence("Ctrl+C"), self, activated=self.copy_to_clipboard)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.cancel_tool)

        self._set_tool(initial_tool if initial_tool in dict((k, 1) for k, _, _ in TOOLS) or initial_tool in ("none", "emoji", "place") else "none")
        width = min(1500, max(900, self.image.width() + 60))
        height = min(950, max(600, self.image.height() + 160))
        self.resize(width, height)
        self.canvas.setFocus(Qt.OtherFocusReason)
        self._sync_clipboard()

    # ---------- свойства ----------
    @property
    def current_tool(self) -> str:
        return self._tool

    @property
    def current_emoji(self) -> str:
        return self._emoji

    @property
    def current_font_size(self) -> int:
        return self._font_size

    @property
    def current_color(self) -> str:
        return self._color

    @property
    def pending_image(self) -> QImage | None:
        return self._pending

    @property
    def file_path(self) -> Path | None:
        return self._path

    # ---------- инструменты ----------
    def _set_tool(self, tool: str) -> None:
        self._tool = tool
        self.canvas._drag_start = None
        self.canvas._drag_end = None
        if tool not in ("emoji", "place"):
            self.canvas._hover = None
        for key, button in self._tool_buttons.items():
            button.blockSignals(True)
            button.setChecked(key == tool)
            button.blockSignals(False)
        hints = {
            "none": tr("Выберите инструмент и работайте на снимке."),
            "blur": tr("Проведите мышью по области, которую нужно размыть."),
            "pixelate": tr("Проведите мышью по области, которую нужно замазать пикселями."),
            "text": tr("Нажмите на снимок — затем введите текст."),
            "emoji": tr("Нажмите на снимок, чтобы поставить смайлик.") + f" {self._emoji}",
            "circle": tr("Проведите мышью, чтобы нарисовать круг или овал."),
            "arrow": tr("Проведите мышью от начала к концу стрелки."),
            "place": tr("Нажмите на снимок, чтобы вставить фрагмент экрана."),
        }
        self._hint.setText(hints.get(tool, hints["none"]))
        self._status.setText(tr("Готово") if tool == "none" else "")
        self.canvas.update()

    def cancel_tool(self) -> None:
        """Esc: снять выбранный режим и недорисованную область."""
        self._pending = None
        self.canvas._drag_start = None
        self.canvas._drag_end = None
        if self._tool != "none":
            self._set_tool("none")
            self._status.setText(tr("Режим отменён"))

    def _on_tool_toggled(self, key: str, checked: bool) -> None:
        if checked:
            if self._tool != key:
                self._set_tool(key)
        elif self._tool == key:
            self._set_tool("none")

    def _on_color_changed(self, color: str) -> None:
        self._color = ColorPickerButton.normalize(color)
        self.color_changed.emit(self._color)
        self.canvas.update()

    def _on_size_changed(self, *_args: Any) -> None:
        try:
            self._font_size = int(self._size_combo.currentData() or 28)
        except (TypeError, ValueError):
            self._font_size = 28
        self.canvas.update()

    def _open_emoji_picker(self, anchor: QWidget) -> None:
        menu = QMenu(self)
        host = QWidget(menu)
        grid = QGridLayout(host)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(2)
        columns = 8
        for index, emoji in enumerate(EMOJIS):
            btn = QToolButton(host)
            btn.setText(emoji)
            btn.setFixedSize(36, 36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet("QToolButton { font-size: 19px; border: none; border-radius: 6px; } QToolButton:hover { background-color: rgba(255,255,255,0.12); }")
            btn.clicked.connect(lambda _=False, e=emoji, m=menu: self._choose_emoji(e, m))
            grid.addWidget(btn, index // columns, index % columns)
        action = QWidgetAction(menu)
        action.setDefaultWidget(host)
        menu.addAction(action)
        menu.popup(anchor.mapToGlobal(QPoint(0, anchor.height() + 4)))

    def _choose_emoji(self, emoji: str, menu: QMenu) -> None:
        self._emoji = emoji
        menu.close()
        self._set_tool("emoji")

    # ---------- правки ----------
    def _push_undo(self) -> None:
        self._undo.append(self.image.copy())
        if len(self._undo) > 25:
            del self._undo[: len(self._undo) - 25]

    def _sync_clipboard(self) -> None:
        """Последний вариант снимка всегда лежит в буфере обмена: Ctrl+V сразу вставляет его."""
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None and not self.image.isNull():
                clipboard.setImage(self.image)
        except Exception:
            pass

    def _stroke_width(self) -> float:
        return max(4.0, min(self.image.width(), self.image.height()) / 150.0)

    def undo(self) -> None:
        if not self._undo:
            self._status.setText(tr("Отменять нечего"))
            return
        self.image = self._undo.pop()
        self._status.setText(tr("Действие отменено"))
        self._sync_clipboard()
        self.canvas.update()

    def apply_region_tool(self, rect: QRect) -> None:
        tool = self._tool
        try:
            if tool == "blur":
                updated = blur_region(self.image, rect)
            elif tool == "pixelate":
                updated = pixelate_region(self.image, rect)
            else:
                return
        except SlxError as exc:
            self._status.setText(str(exc))
            return
        except Exception as exc:
            self._status.setText(f"{tr('Ошибка обработки')}: {exc}")
            return
        self._push_undo()
        self.image = updated
        self._status.setText(tr("Готово"))
        self._sync_clipboard()
        self.canvas.update()

    def apply_circle(self, rect: QRect) -> None:
        self._push_undo()
        painter = QPainter(self.image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(self._color), self._stroke_width()))
        painter.drawEllipse(rect)
        painter.end()
        self._status.setText(tr("Круг добавлен"))
        self._sync_clipboard()
        self.canvas.update()

    def apply_arrow(self, start: QPoint, end: QPoint) -> None:
        self._push_undo()
        painter = QPainter(self.image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        _draw_arrow(painter, QPointF(start), QPointF(end), QColor(self._color), self._stroke_width())
        painter.end()
        self._status.setText(tr("Стрелка добавлена"))
        self._sync_clipboard()
        self.canvas.update()

    def request_text_at(self, point: QPoint) -> None:
        text, ok = QInputDialog.getText(self, tr("Текст"), tr("Введите текст:"))
        if not ok:
            return
        text = str(text or "").strip()
        if not text:
            return
        self._push_undo()
        painter = QPainter(self.image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont("Segoe UI")
        font.setPixelSize(int(self._font_size))
        font.setBold(True)
        painter.setFont(font)
        rect = QRect(point.x(), point.y(), max(50, self.image.width() - point.x()), self.image.height() - point.y())
        painter.setPen(QColor(0, 0, 0, 160))
        painter.drawText(rect.translated(2, 2), int(Qt.AlignLeft | Qt.AlignTop), text)
        painter.setPen(QColor(self._color))
        painter.drawText(rect, int(Qt.AlignLeft | Qt.AlignTop), text)
        painter.end()
        self._status.setText(tr("Текст добавлен"))
        self._sync_clipboard()
        self.canvas.update()

    def place_emoji_at(self, point: QPoint) -> None:
        emoji = self._emoji
        size = max(24, int(self._font_size * 2))
        self._push_undo()
        painter = QPainter(self.image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont("Segoe UI Emoji")
        font.setPixelSize(size)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        target = QRect(point.x() - size // 2, point.y() - size // 2, size, size)
        painter.drawText(target, int(Qt.AlignCenter), emoji)
        painter.end()
        self._status.setText(tr("Смайлик добавлен"))
        self._sync_clipboard()
        self.canvas.update()

    def place_pending_at(self, point: QPoint) -> None:
        pending = self._pending
        if pending is None or pending.isNull():
            self._set_tool("none")
            return
        self._push_undo()
        painter = QPainter(self.image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        x = point.x() - pending.width() // 2
        y = point.y() - pending.height() // 2
        painter.drawImage(x, y, pending)
        painter.end()
        self._pending = None
        self._status.setText(tr("Фото с экрана вставлено"))
        self._set_tool("none")
        self._sync_clipboard()

    # ---------- вставка фото с экрана ----------
    def _start_screen_photo(self) -> None:
        self._status.setText(tr("Выделите область на экране…"))
        self.hide()
        QTimer.singleShot(280, self._capture_for_photo)

    def _capture_for_photo(self) -> None:
        try:
            image, geometry = capture_virtual_screen()
        except Exception as exc:
            self._status.setText(f"{tr('Не удалось сделать снимок экрана')}: {exc}")
            self._restore_editor()
            return
        self._pending_photo = image
        picker = RegionSelector(image, geometry, self)
        picker.selected.connect(self._on_photo_selected)
        picker.cancelled.connect(self._on_photo_cancelled)
        self._picker = picker
        picker.show_overlay()

    def _on_photo_selected(self, rect: QRect) -> None:
        source = self._pending_photo
        self._picker = None
        if source is not None and not source.isNull():
            crop = source.copy(rect.intersected(QRect(0, 0, source.width(), source.height())))
            if not crop.isNull() and crop.width() > 1 and crop.height() > 1:
                self._pending = crop
                self._restore_editor()
                self._set_tool("place")
                return
        self._pending_photo = None
        self._restore_editor()

    def _on_photo_cancelled(self) -> None:
        self._picker = None
        self._pending_photo = None
        self._restore_editor()
        self._status.setText(tr("Вставка отменена"))

    def _restore_editor(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.canvas.update()

    # ---------- сохранение и буфер ----------
    def save(self) -> Path | None:
        try:
            if self._path is not None and self._path.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp"):
                self._path.parent.mkdir(parents=True, exist_ok=True)
                fmt = "PNG" if self._path.suffix.lower() == ".png" else "JPEG" if self._path.suffix.lower() in (".jpg", ".jpeg") else "BMP"
                if not self.image.save(str(self._path), fmt):
                    raise SlxError(tr("Не удалось сохранить файл"))
                target = self._path
            else:
                target = save_image(self.image, slx_dir())
                self._path = target
        except Exception as exc:
            self._status.setText(f"{tr('Ошибка сохранения')}: {exc}")
            return None
        self._status.setText(f"{tr('Сохранено')}: {target.name}")
        self.saved.emit(str(target))
        return target

    def copy_to_clipboard(self) -> None:
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setImage(self.image)
                self._status.setText(tr("Скопировано в буфер обмена"))
        except Exception as exc:
            self._status.setText(f"{tr('Не удалось скопировать')}: {exc}")

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            if self._tool != "none" or self._pending is not None:
                self.cancel_tool()
                event.accept()
                return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._picker is not None:
            try:
                self._picker.close()
            except Exception:
                pass
            self._picker = None
        super().closeEvent(event)
