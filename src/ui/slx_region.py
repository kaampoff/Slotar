"""SlX: полноэкранный редактор выделения в стиле ShareX (без отдельных окон)."""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

from core.i18n import tr
from core.slx import blur_region, pixelate_region
from ui.slx_colors import ColorPickerButton

EMOJIS: tuple[str, ...] = (
    "😀", "😃", "😄", "😁", "😆", "😅", "😂", "🤣",
    "🙂", "😉", "😊", "😍", "🥰", "😘", "😎", "🤩",
    "🥳", "🤔", "😢", "😭", "😡", "😎", "👍", "👎",
    "❤️", "🔥", "✨", "🎉", "💯", "🚀", "👀", "💀",
)

TOOLS: tuple[tuple[str, str, str], ...] = (
    ("blur", "Размытие", "Проведите мышью по области, чтобы размыть её"),
    ("pixelate", "Пиксели", "Проведите мышью по области, чтобы замазать её пикселями"),
    ("text", "Текст", "Нажмите на снимок и введите текст"),
    ("emoji", "Смайлик", "Нажмите на снимок, чтобы поставить смайлик"),
    ("circle", "Круг", "Проведите мышью, чтобы нарисовать круг или овал"),
    ("arrow", "Стрелка", "Проведите мышью от начала к концу стрелки"),
    ("pen", "Ручка", "Рисуйте от руки выбранным цветом"),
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
    left = QPointF(end.x() - head * math.cos(angle - spread), end.y() - head * math.sin(angle - spread))
    right = QPointF(end.x() - head * math.cos(angle + spread), end.y() - head * math.sin(angle + spread))
    painter.drawLine(end, left)
    painter.drawLine(end, right)


class SlxCaptureOverlay(QWidget):
    """Единое окно выделения и редактирования: рамка, встроенная панель инструментов, готово/отмена."""

    finished = Signal(object)
    cancelled = Signal()
    color_changed = Signal(str)

    def __init__(
        self,
        image: QImage,
        geometry_rect: QRect,
        initial_color: str = "#ff3b6b",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self._image = image.convertToFormat(QImage.Format_ARGB32)
        self._virtual = QRect(geometry_rect)
        self._selection = QRect()
        self._result: QImage | None = None
        self._undo: list[QImage] = []
        self._tool = "none"
        self._color = ColorPickerButton.normalize(initial_color)
        self._emoji_index = 0
        self._drag_kind: str | None = None
        self._drag_start_widget = QPointF()
        self._drag_current_widget = QPointF()
        self._pen_points: list[QPointF] = []
        self._pen_last_result: QPoint | None = None
        self._text_edit: QLineEdit | None = None
        self._text_pos: QPoint | None = None
        self._finished = False
        self._closed_done = False
        self.setGeometry(self._virtual)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._toolbar = self._build_toolbar()
        self._toolbar.hide()
        self._tool_buttons: dict[str, QPushButton] = getattr(self, "_tool_buttons_map", {})
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    # ---------- встроенная панель ----------
    def _build_toolbar(self) -> QFrame:
        toolbar = QFrame(self)
        toolbar.setObjectName("QuickSettingsPanel")
        toolbar.setProperty("_qss_dynamic", True)
        layout = QHBoxLayout(toolbar)
        layout.setContentsMargins(10, 6, 8, 6)
        layout.setSpacing(6)
        brand = QLabel("SlX", toolbar)
        brand.setStyleSheet("font-size: 14px; font-weight: 800; color: #ff3b6b;")
        layout.addWidget(brand)
        buttons: dict[str, QPushButton] = {}
        for key, title, tip in TOOLS:
            button = QPushButton(tr(title), toolbar)
            button.setObjectName("Chip")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(tr(tip))
            button.clicked.connect(lambda _=False, k=key: self._on_tool_button(k))
            layout.addWidget(button)
            buttons[key] = button
        self._tool_buttons_map = buttons
        self._color_button = ColorPickerButton(self._color, toolbar)
        self._color_button.colorChanged.connect(self._on_color_picked)
        layout.addWidget(self._color_button, 0, Qt.AlignVCenter)
        self._undo_btn = QPushButton(tr("Отменить"), toolbar)
        self._undo_btn.setObjectName("Ghost")
        self._undo_btn.setCursor(Qt.PointingHandCursor)
        self._undo_btn.setToolTip(tr("Отменить (Ctrl+Z)"))
        self._undo_btn.clicked.connect(self.undo)
        layout.addWidget(self._undo_btn)
        done_btn = QPushButton(tr("Готово"), toolbar)
        done_btn.setObjectName("Primary")
        done_btn.setCursor(Qt.PointingHandCursor)
        done_btn.setToolTip(tr("Готово (Enter) — скопировать и сохранить"))
        done_btn.clicked.connect(self.finish)
        layout.addWidget(done_btn)
        cancel_btn = QPushButton("×", toolbar)
        cancel_btn.setObjectName("Ghost")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setFixedSize(30, 30)
        cancel_btn.setStyleSheet("font-size: 17px; font-weight: 600;")
        cancel_btn.setToolTip(tr("Отмена (Esc)"))
        cancel_btn.clicked.connect(self.cancel)
        layout.addWidget(cancel_btn)
        toolbar.adjustSize()
        return toolbar

    def _on_color_picked(self, color: str) -> None:
        self._color = ColorPickerButton.normalize(color)
        self.color_changed.emit(self._color)
        self.update()

    def set_color(self, color: str) -> None:
        self._color = ColorPickerButton.normalize(color)
        self._color_button.blockSignals(True)
        self._color_button.set_color(self._color, emit=False)
        self._color_button.blockSignals(False)
        self.update()

    @property
    def current_color(self) -> str:
        return self._color

    @property
    def current_tool(self) -> str:
        return self._tool

    # ---------- геометрия ----------
    def _scale_x(self) -> float:
        return self._image.width() / max(1, self.width())

    def _scale_y(self) -> float:
        return self._image.height() / max(1, self.height())

    def _widget_to_image(self, point: QPointF) -> QPoint:
        x = int(round(point.x() * self._scale_x()))
        y = int(round(point.y() * self._scale_y()))
        return QPoint(
            max(0, min(self._image.width() - 1, x)),
            max(0, min(self._image.height() - 1, y)),
        )

    def _widget_rect_to_image(self, rect: QRectF) -> QRect:
        sx, sy = self._scale_x(), self._scale_y()
        mapped = QRect(
            int(round(rect.left() * sx)),
            int(round(rect.top() * sy)),
            max(1, int(round(rect.width() * sx))),
            max(1, int(round(rect.height() * sy))),
        )
        return mapped.normalized().intersected(self._image.rect())

    def _image_rect_to_widget(self, rect: QRect) -> QRectF:
        sx = self.width() / max(1, self._image.width())
        sy = self.height() / max(1, self._image.height())
        return QRectF(rect.x() * sx, rect.y() * sy, rect.width() * sx, rect.height() * sy)

    def _selection_widget_rect(self) -> QRectF:
        if self._selection.isNull():
            return QRectF()
        return self._image_rect_to_widget(self._selection)

    def _result_point(self, widget_point: QPointF) -> QPoint | None:
        result = self._result
        wrect = self._selection_widget_rect()
        if result is None or result.isNull() or wrect.width() <= 0 or wrect.height() <= 0:
            return None
        if (
            widget_point.x() < wrect.left() - 1.5
            or widget_point.x() > wrect.right() + 1.5
            or widget_point.y() < wrect.top() - 1.5
            or widget_point.y() > wrect.bottom() + 1.5
        ):
            return None
        px = min(max(widget_point.x(), wrect.left()), wrect.right())
        py = min(max(widget_point.y(), wrect.top()), wrect.bottom())
        x = int(round((px - wrect.left()) * result.width() / wrect.width()))
        y = int(round((py - wrect.top()) * result.height() / wrect.height()))
        return QPoint(
            max(0, min(result.width() - 1, x)),
            max(0, min(result.height() - 1, y)),
        )

    def _result_rect_from_widget(self, widget_rect: QRectF) -> QRect | None:
        result = self._result
        wrect = self._selection_widget_rect()
        if result is None or result.isNull() or wrect.width() <= 0 or wrect.height() <= 0:
            return None
        clipped = widget_rect.intersected(wrect)
        if clipped.width() < 1 or clipped.height() < 1:
            return None
        x1 = int(round((clipped.left() - wrect.left()) * result.width() / wrect.width()))
        y1 = int(round((clipped.top() - wrect.top()) * result.height() / wrect.height()))
        x2 = int(round((clipped.right() - wrect.left()) * result.width() / wrect.width()))
        y2 = int(round((clipped.bottom() - wrect.top()) * result.height() / wrect.height()))
        rect = QRect(QPoint(x1, y1), QPoint(x2, y2)).normalized().intersected(result.rect())
        if rect.width() < 2 or rect.height() < 2:
            return None
        return rect

    # ---------- отрисовка ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self._image.isNull():
            painter.end()
            return
        painter.drawImage(self.rect(), self._image)
        dragging_select = self._drag_kind == "select"
        current_rect = QRectF(self._drag_start_widget, self._drag_current_widget).normalized() if dragging_select else QRectF()
        has_selection = not self._selection.isNull() and self._result is not None

        if has_selection:
            sel_w = self._selection_widget_rect()
            painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
            # затемняем всё, кроме выделения
            dim = QPainterPath()
            dim.addRect(QRectF(self.rect()))
            dim.addRect(sel_w)
            dim.setFillRule(Qt.OddEvenFill)
            painter.fillPath(dim, QColor(0, 0, 0, 120))
            painter.drawImage(sel_w, self._result)
            self._paint_border(painter, sel_w)
            self._paint_preview(painter)
        elif dragging_select:
            painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
            clipped = current_rect.intersected(QRectF(self.rect()))
            if clipped.width() > 1 and clipped.height() > 1:
                source = QRectF(
                    clipped.left() * self._scale_x(),
                    clipped.top() * self._scale_y(),
                    clipped.width() * self._scale_x(),
                    clipped.height() * self._scale_y(),
                )
                painter.drawImage(clipped, self._image, source)
                self._paint_border(painter, clipped)
                self._paint_size_label(painter, clipped, self._widget_rect_to_image(clipped).size())
        else:
            painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
            pos = self.mapFromGlobal(self.cursor().pos())
            pen = QPen(QColor(255, 255, 255, 110), 1.0)
            painter.setPen(pen)
            painter.drawLine(0, pos.y(), self.width(), pos.y())
            painter.drawLine(pos.x(), 0, pos.x(), self.height())
        self._paint_hint(painter, has_selection)
        painter.end()

    def _paint_border(self, painter: QPainter, rect: QRectF) -> None:
        painter.setPen(QPen(QColor(0, 0, 0, 140), 4.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(rect)
        painter.setPen(QPen(QColor(self._color), 2.0))
        painter.drawRect(rect)
        handle = 6.0
        painter.setPen(QPen(QColor(255, 255, 255), 1.0))
        painter.setBrush(QColor(self._color))
        for point in (
            rect.topLeft(),
            QPointF(rect.right(), rect.top()),
            QPointF(rect.left(), rect.bottom()),
            rect.bottomRight(),
            QPointF(rect.center().x(), rect.top()),
            QPointF(rect.center().x(), rect.bottom()),
            QPointF(rect.left(), rect.center().y()),
            QPointF(rect.right(), rect.center().y()),
        ):
            painter.drawRect(QRectF(point.x() - handle / 2, point.y() - handle / 2, handle, handle))

    def _paint_size_label(self, painter: QPainter, rect: QRectF, size: Any) -> None:
        label = f"{size.width()} × {size.height()}"
        font = QFont()
        font.setPixelSize(13)
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        text_w = metrics.horizontalAdvance(label) + 16
        text_h = metrics.height() + 8
        lx = rect.left()
        ly = rect.top() - text_h - 6
        if ly < 4:
            ly = rect.top() + 6
        if lx + text_w > self.width():
            lx = self.width() - text_w - 4
        box = QRectF(lx, ly, text_w, text_h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(20, 20, 24, 225))
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(box, int(Qt.AlignCenter), label)

    def _paint_hint(self, painter: QPainter, has_selection: bool) -> None:
        if self._text_edit is not None:
            hint = tr("Введите текст и нажмите Enter · Esc — отмена")
        elif not has_selection:
            hint = tr("Выделите область мышью · Enter — весь экран · Esc — отмена")
        elif self._tool == "none":
            hint = tr("Выберите инструмент на панели · Enter или двойной клик — готово · Esc — отмена")
        elif self._tool == "text":
            hint = tr("Нажмите на выделенную область и введите текст")
        elif self._tool == "emoji":
            hint = tr("Нажмите на снимок, чтобы поставить смайлик")
        else:
            hint = tr("Проведите мышью внутри выделения · Enter — готово · Esc — отмена")
        font = QFont()
        font.setPixelSize(13)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        text_w = metrics.horizontalAdvance(hint) + 28
        box = QRectF((self.width() - text_w) / 2.0, 20, text_w, metrics.height() + 14)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(20, 20, 24, 228))
        painter.drawRoundedRect(box, 10, 10)
        painter.setPen(QColor("#f2f2f5"))
        painter.drawText(box, int(Qt.AlignCenter), hint)

    def _paint_preview(self, painter: QPainter) -> None:
        if self._drag_kind != "tool" or self._result is None:
            return
        tool = self._tool
        wrect = self._selection_widget_rect()
        if tool in ("blur", "pixelate"):
            rect = QRectF(self._drag_start_widget, self._drag_current_widget).normalized().intersected(wrect)
            if rect.width() < 1 or rect.height() < 1:
                return
            tint = QColor("#ff3b6b" if tool == "blur" else "#ffd166")
            tint.setAlpha(55)
            painter.fillRect(rect, tint)
            painter.setPen(QPen(QColor("#ffffff"), 1.5, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)
        elif tool == "circle":
            rect = QRectF(self._drag_start_widget, self._drag_current_widget).normalized().intersected(wrect)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(self._color), 2.0))
            painter.drawEllipse(rect)
        elif tool == "arrow":
            start = self._drag_start_widget
            end = self._drag_current_widget
            start = QPointF(max(wrect.left(), min(wrect.right(), start.x())), max(wrect.top(), min(wrect.bottom(), start.y())))
            end = QPointF(max(wrect.left(), min(wrect.right(), end.x())), max(wrect.top(), min(wrect.bottom(), end.y())))
            _draw_arrow(painter, start, end, QColor(self._color), 2.0)
        elif tool == "pen":
            if len(self._pen_points) >= 2:
                path = QPainterPath()
                clipped_points = [
                    QPointF(max(wrect.left(), min(wrect.right(), p.x())), max(wrect.top(), min(wrect.bottom(), p.y())))
                    for p in self._pen_points
                ]
                path.moveTo(clipped_points[0])
                for point in clipped_points[1:]:
                    path.lineTo(point)
                painter.setPen(QPen(QColor(self._color), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path)

    # ---------- инструменты ----------
    def _sync_toolbar(self) -> None:
        for key, button in self._tool_buttons.items():
            button.blockSignals(True)
            if key == "emoji":
                button.setText(f"{tr('Смайлик')} {EMOJIS[self._emoji_index]}")
            button.setChecked(key == self._tool)
            button.blockSignals(False)
        if self._tool not in ("blur", "pixelate", "circle", "arrow", "pen"):
            self._drag_kind = None
            self._pen_points = []
        self.update()

    def _position_toolbar(self) -> None:
        if self._toolbar.isHidden():
            return
        self._toolbar.adjustSize()
        tb_w = self._toolbar.width()
        tb_h = self._toolbar.height()
        wrect = self._selection_widget_rect()
        x = int(wrect.center().x() - tb_w / 2)
        y = int(wrect.bottom() + 10)
        if y + tb_h > self.height() - 8:
            y = int(wrect.top() - tb_h - 10)
        if y < 8:
            y = 8
        x = max(8, min(self.width() - tb_w - 8, x))
        self._toolbar.move(x, y)
        self._toolbar.raise_()

    def _on_tool_button(self, key: str) -> None:
        if self._text_edit is not None:
            self._commit_text()
        if key == "emoji" and self._tool == "emoji":
            self._emoji_index = (self._emoji_index + 1) % len(EMOJIS)
            self._sync_toolbar()
            return
        if self._tool == key:
            self.set_tool("none")
        else:
            self.set_tool(key)

    def set_tool(self, tool: str) -> None:
        valid = {key for key, _, _ in TOOLS}
        if tool not in valid and tool != "none":
            tool = "none"
        self._tool = tool
        self._pen_points = []
        self._drag_kind = None
        if self._selection.isNull():
            self._tool = "none"
        self._sync_toolbar()
        if self._tool == "text":
            self.setCursor(Qt.IBeamCursor)
        elif self._tool == "none":
            self.setCursor(Qt.CrossCursor)
        else:
            self.setCursor(Qt.CrossCursor)
        self._position_toolbar()

    def _push_undo(self) -> None:
        if self._result is None:
            return
        self._undo.append(self._result.copy())
        if len(self._undo) > 25:
            del self._undo[: len(self._undo) - 25]
        self._sync_toolbar()

    def undo(self) -> None:
        if not self._undo or self._result is None:
            return
        self._result = self._undo.pop()
        self._sync_toolbar()
        self._position_toolbar()

    def _pen_width(self) -> float:
        if self._result is None:
            return 4.0
        return max(4.0, min(self._result.width(), self._result.height()) / 120.0)

    def _apply_pen(self, points: list[QPointF], push_undo: bool = True) -> None:
        result = self._result
        if result is None or not points:
            return
        mapped: list[QPoint] = []
        for point in points:
            local = self._result_point(point)
            if local is not None:
                mapped.append(local)
        if not mapped:
            return
        if push_undo:
            self._push_undo()
        painter = QPainter(result)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(self._color), self._pen_width(), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        if len(mapped) == 1:
            painter.drawPoint(mapped[0])
        else:
            path = QPainterPath()
            path.moveTo(QPointF(mapped[0]))
            for point in mapped[1:]:
                path.lineTo(QPointF(point))
            painter.drawPath(path)
        painter.end()
        self.update()

    def _draw_pen_step(self, start_widget: QPointF, end_widget: QPointF) -> None:
        if self._result is None:
            return
        start = self._result_point(start_widget)
        end = self._result_point(end_widget)
        if start is None and end is None:
            return
        painter = QPainter(self._result)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(self._color), self._pen_width(), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        if start is None:
            start = end
        if end is None:
            end = start
        if start == end:
            painter.drawPoint(start)
        else:
            painter.drawLine(start, end)
        painter.end()
        self._pen_last_result = end
        self.update()

    def _apply_shape(self, tool: str, widget_rect: QRectF) -> None:
        rect = self._result_rect_from_widget(widget_rect)
        if rect is None or self._result is None:
            return
        if tool in ("blur", "pixelate"):
            self._push_undo()
            try:
                if tool == "blur":
                    self._result = blur_region(self._result, rect)
                else:
                    self._result = pixelate_region(self._result, rect)
            except Exception:
                pass
        elif tool == "circle":
            self._push_undo()
            painter = QPainter(self._result)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setBrush(Qt.NoBrush)
            width = max(3.0, min(self._result.width(), self._result.height()) / 160.0)
            painter.setPen(QPen(QColor(self._color), width))
            painter.drawEllipse(rect)
            painter.end()
        elif tool == "arrow":
            start = self._result_point(
                QPointF(
                    max(self._selection_widget_rect().left(), min(self._selection_widget_rect().right(), self._drag_start_widget.x())),
                    max(self._selection_widget_rect().top(), min(self._selection_widget_rect().bottom(), self._drag_start_widget.y())),
                )
            )
            end = self._result_point(
                QPointF(
                    max(self._selection_widget_rect().left(), min(self._selection_widget_rect().right(), self._drag_current_widget.x())),
                    max(self._selection_widget_rect().top(), min(self._selection_widget_rect().bottom(), self._drag_current_widget.y())),
                )
            )
            if start is None or end is None:
                return
            if abs(end.x() - start.x()) + abs(end.y() - start.y()) < 3:
                return
            self._push_undo()
            painter = QPainter(self._result)
            painter.setRenderHint(QPainter.Antialiasing, True)
            width = max(3.0, min(self._result.width(), self._result.height()) / 160.0)
            _draw_arrow(painter, QPointF(start), QPointF(end), QColor(self._color), width)
            painter.end()
        self.update()

    def _begin_text(self, widget_pos: QPointF) -> None:
        point = self._result_point(widget_pos)
        if point is None:
            return
        if self._text_edit is not None:
            self._commit_text()
        self._text_pos = point
        edit = QLineEdit(self)
        edit.setPlaceholderText(tr("Текст…"))
        edit.setStyleSheet(
            "QLineEdit { background-color: rgba(20, 20, 24, 235); color: #f2f2f5; "
            "border: 1px solid #ff3b6b; border-radius: 6px; padding: 4px 8px; font-size: 14px; }"
        )
        edit.setMinimumWidth(220)
        edit.move(int(widget_pos.x()), int(widget_pos.y()))
        edit.returnPressed.connect(self._commit_text)
        edit.show()
        edit.raise_()
        edit.setFocus()
        self._text_edit = edit
        self.update()

    def _discard_text(self) -> None:
        edit = self._text_edit
        self._text_edit = None
        self._text_pos = None
        if edit is not None:
            try:
                edit.hide()
                edit.deleteLater()
            except Exception:
                pass
        self.setFocus()
        self.update()

    def _commit_text(self) -> None:
        edit = self._text_edit
        point = self._text_pos
        if edit is None or point is None:
            return
        text = str(edit.text() or "").strip()
        self._text_edit = None
        self._text_pos = None
        try:
            edit.hide()
            edit.deleteLater()
        except Exception:
            pass
        if not text or self._result is None:
            self.setFocus()
            self.update()
            return
        self._push_undo()
        painter = QPainter(self._result)
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont("Segoe UI")
        font.setPixelSize(28)
        font.setBold(True)
        painter.setFont(font)
        rect = QRect(point.x(), point.y(), max(40, self._result.width() - point.x()), self._result.height() - point.y())
        painter.setPen(QColor(0, 0, 0, 160))
        painter.drawText(rect.translated(2, 2), int(Qt.AlignLeft | Qt.AlignTop), text)
        painter.setPen(QColor(self._color))
        painter.drawText(rect, int(Qt.AlignLeft | Qt.AlignTop), text)
        painter.end()
        self.setFocus()
        self.update()

    def _place_emoji(self, widget_pos: QPointF) -> None:
        point = self._result_point(widget_pos)
        if point is None or self._result is None:
            return
        self._push_undo()
        painter = QPainter(self._result)
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont("Segoe UI Emoji")
        font.setPixelSize(56)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        target = QRect(point.x() - 28, point.y() - 28, 56, 56)
        painter.drawText(target, int(Qt.AlignCenter), EMOJIS[self._emoji_index])
        painter.end()
        self.update()

    # ---------- выделение ----------
    def _set_selection(self, image_rect: QRect) -> None:
        rect = image_rect.normalized().intersected(self._image.rect())
        if rect.width() < 2 or rect.height() < 2:
            return
        self._selection = rect
        self._result = self._image.copy(rect).convertToFormat(QImage.Format_ARGB32)
        self._undo.clear()
        self._tool = "none"
        self._drag_kind = None
        self._pen_points = []
        self._toolbar.show()
        self._sync_toolbar()
        self._position_toolbar()
        self.update()

    def _clear_selection(self) -> None:
        self._selection = QRect()
        self._result = None
        self._undo.clear()
        self._tool = "none"
        self._drag_kind = None
        self._pen_points = []
        self._toolbar.hide()
        self._sync_toolbar()

    def select_full(self) -> None:
        self._set_selection(self._image.rect())
        self._position_toolbar()

    # ---------- события ----------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        app = QApplication.instance()
        if app is not None and not self._filter_installed():
            app.installEventFilter(self)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)
        try:
            self.grabKeyboard()
        except Exception:
            pass

    def _filter_installed(self) -> bool:
        return True

    def show_overlay(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)
        try:
            self.grabKeyboard()
        except Exception:
            pass

    def _cleanup(self) -> None:
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        if self._text_edit is not None:
            try:
                self._text_edit.hide()
                self._text_edit.deleteLater()
            except Exception:
                pass
            self._text_edit = None
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        self._toolbar.hide()
        self._drag_kind = None

    def finish(self) -> None:
        if self._finished:
            return
        if self._text_edit is not None:
            self._commit_text()
        result = self._result
        if result is None or result.isNull():
            result = self._image.copy().convertToFormat(QImage.Format_ARGB32)
        self._finished = True
        self._cleanup()
        self.hide()
        self.finished.emit(result)
        self.close()

    def cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self._cleanup()
        self.hide()
        self.cancelled.emit()
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._finished:
            self._finished = True
            self._cleanup()
            self.cancelled.emit()
        super().closeEvent(event)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if not self.isVisible() or self._finished:
            return False
        et = event.type()
        if et == QEvent.KeyPress:
            key = event.key()
            modifiers = event.modifiers()
            if self._text_edit is not None:
                if key == Qt.Key_Escape:
                    self._discard_text()
                    return True
                if key in (Qt.Key_Return, Qt.Key_Enter):
                    self._commit_text()
                    return True
                return False
            if key == Qt.Key_Escape:
                self.cancel()
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.finish()
                return True
            if key == Qt.Key_Z and modifiers & Qt.ControlModifier:
                self.undo()
                return True
            if key in (Qt.Key_C, Qt.Key_S) and modifiers & Qt.ControlModifier:
                self.finish()
                return True
        elif et == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._drag_kind is not None:
            try:
                global_pos = event.globalPosition()
            except Exception:
                global_pos = QPointF(self.mapToGlobal(event.position().toPoint()))
            self._finish_drag(global_pos)
            return True
        return False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.RightButton:
            if self._tool != "none":
                self.set_tool("none")
            elif not self._selection.isNull():
                self._clear_selection()
            else:
                self.cancel()
            event.accept()
            return
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        if self._selection.isNull():
            self._drag_kind = "select"
            self._drag_start_widget = pos
            self._drag_current_widget = pos
            self.update()
            event.accept()
            return
        wrect = self._selection_widget_rect()
        if not wrect.contains(pos):
            self._drag_kind = "select"
            self._drag_start_widget = pos
            self._drag_current_widget = pos
            self._clear_selection()
            self.update()
            event.accept()
            return
        tool = self._tool
        if tool == "none":
            self._drag_kind = "select"
            self._drag_start_widget = pos
            self._drag_current_widget = pos
            self.update()
        elif tool == "text":
            self._begin_text(pos)
        elif tool == "emoji":
            self._place_emoji(pos)
        elif tool in ("blur", "pixelate", "circle", "arrow", "pen"):
            self._drag_kind = "tool"
            self._drag_start_widget = pos
            self._drag_current_widget = pos
            self._pen_points = [pos] if tool == "pen" else []
            self._pen_last_result = None
            if tool == "pen":
                self._push_undo()
                self._draw_pen_step(pos, pos)
            self.update()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if self._drag_kind is not None:
            previous = self._drag_current_widget
            self._drag_current_widget = pos
            if self._drag_kind == "tool" and self._tool == "pen":
                self._pen_points.append(pos)
                self._draw_pen_step(previous, pos)
            self.update()
        elif self._selection.isNull():
            self.update()
        event.accept()

    def _finish_drag(self, global_pos: QPointF) -> None:
        kind = self._drag_kind
        if kind is None:
            return
        local = QPointF(self.mapFromGlobal(global_pos.toPoint()))
        self._drag_current_widget = local
        if kind == "select":
            wrect = QRectF(self._drag_start_widget, local).normalized().intersected(QRectF(self.rect()))
            self._drag_kind = None
            if wrect.width() >= 4 and wrect.height() >= 4:
                self._set_selection(self._widget_rect_to_image(wrect))
            else:
                self.update()
            return
        if kind == "tool":
            tool = self._tool
            local = QPointF(
                max(self._selection_widget_rect().left(), min(self._selection_widget_rect().right(), local.x())),
                max(self._selection_widget_rect().top(), min(self._selection_widget_rect().bottom(), local.y())),
            )
            self._drag_current_widget = local
            self._drag_kind = None
            if tool == "pen":
                previous = self._drag_current_widget
                self._pen_points.append(local)
                if previous != local:
                    self._draw_pen_step(previous, local)
                self._pen_points = []
                self._pen_last_result = None
            else:
                self._apply_shape(tool, QRectF(self._drag_start_widget, local).normalized())
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._drag_kind is not None:
            self._finish_drag(event.globalPosition())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and not self._selection.isNull() and self._tool == "none":
            self.finish()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
