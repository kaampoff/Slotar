"""SlX: полноэкранный редактор выделения в стиле ShareX (без отдельных окон)."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QImage, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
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


def _slx_tool_icon(kind: str, color: str = "#f2f2f5", size: int = 18) -> QIcon:
    """Рисует простые векторные иконки для компактной панели SlX."""
    dpr = 2.0
    px = int(size * dpr)
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.transparent)
    pixmap.setDevicePixelRatio(dpr)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    c = QColor(color)
    pen = QPen(c, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    if kind == "blur":
        path = QPainterPath()
        path.moveTo(9, 2.5)
        path.cubicTo(6.2, 6.4, 4.4, 8.6, 4.4, 11.2)
        path.cubicTo(4.4, 13.7, 6.4, 15.6, 9, 15.6)
        path.cubicTo(11.6, 15.6, 13.6, 13.7, 13.6, 11.2)
        path.cubicTo(13.6, 8.6, 11.8, 6.4, 9, 2.5)
        painter.drawPath(path)
    elif kind == "pixelate":
        painter.setPen(Qt.NoPen)
        painter.setBrush(c)
        for x, y in ((3, 3), (8.3, 3), (3, 8.3), (8.3, 8.3), (5.65, 5.65)):
            painter.drawRect(QRectF(x, y, 3.0, 3.0))
    elif kind == "text":
        painter.setPen(QPen(c, 2.2, Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin))
        painter.drawLine(QPointF(4.5, 4.5), QPointF(13.5, 4.5))
        painter.drawLine(QPointF(9, 4.5), QPointF(9, 14))
    elif kind == "emoji":
        painter.drawEllipse(QPointF(9, 9), 6.0, 6.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(c)
        painter.drawEllipse(QPointF(7.0, 7.6), 0.9, 0.9)
        painter.drawEllipse(QPointF(11.0, 7.6), 0.9, 0.9)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(c, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawArc(QRectF(5.8, 7.2, 6.4, 6.0), 200 * 16, 140 * 16)
    elif kind == "circle":
        painter.drawEllipse(QPointF(9, 9), 5.8, 5.8)
    elif kind == "arrow":
        painter.drawLine(QPointF(4, 14), QPointF(13.4, 4.6))
        painter.drawLine(QPointF(13.4, 4.6), QPointF(8.4, 4.8))
        painter.drawLine(QPointF(13.4, 4.6), QPointF(13.2, 9.6))
    elif kind == "pen":
        path = QPainterPath()
        path.moveTo(3.2, 14.8)
        path.lineTo(4.3, 10.6)
        path.lineTo(11.2, 3.7)
        path.lineTo(14.3, 6.8)
        path.lineTo(7.4, 13.7)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(10.2, 4.7), QPointF(13.3, 7.8))
    elif kind == "region":
        # Уголки рамки выделения области.
        for start, corner, end in (
            ((3.0, 8.0), (3.0, 3.0), (8.0, 3.0)),
            ((10.0, 3.0), (15.0, 3.0), (15.0, 8.0)),
            ((15.0, 10.0), (15.0, 15.0), (10.0, 15.0)),
            ((8.0, 15.0), (3.0, 15.0), (3.0, 10.0)),
        ):
            painter.drawLine(QPointF(*start), QPointF(*corner))
            painter.drawLine(QPointF(*corner), QPointF(*end))
    elif kind == "undo":
        path = QPainterPath()
        path.moveTo(6.2, 5.2)
        path.lineTo(2.8, 8.4)
        path.lineTo(6.4, 11.6)
        painter.drawPath(path)
        painter.drawLine(QPointF(3.0, 8.4), QPointF(10.0, 8.4))
        tail = QPainterPath()
        tail.moveTo(9.5, 8.4)
        tail.cubicTo(12.6, 8.4, 14.4, 10.0, 14.6, 13.0)
        painter.drawPath(tail)
    elif kind == "close":
        painter.drawLine(QPointF(4.5, 4.5), QPointF(13.5, 13.5))
        painter.drawLine(QPointF(13.5, 4.5), QPointF(4.5, 13.5))
    painter.end()
    return QIcon(pixmap)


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
        self._cursor_widget = QPointF()
        self._cursor_inside = False
        self._full_canvas = False
        self.setGeometry(self._virtual)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._toolbar = self._build_toolbar()
        self._tool_buttons: dict[str, QPushButton] = getattr(self, "_tool_buttons_map", {})
        self._toolbar.show()
        self._position_toolbar()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    # ---------- встроенная панель ----------
    @staticmethod
    def _icon_color() -> str:
        app = QApplication.instance()
        if app is not None:
            color = app.palette().color(QPalette.WindowText)
            if color.isValid():
                return color.name()
        return "#f2f2f5"

    def _icon_button(self, parent: QWidget, kind: str, tooltip: str) -> QPushButton:
        button = QPushButton(parent)
        button.setObjectName("Chip")
        button.setProperty("_qss_dynamic", True)
        button.setFixedSize(34, 34)
        button.setIconSize(QSize(18, 18))
        button.setIcon(_slx_tool_icon(kind, self._icon_color()))
        button.setStyleSheet("padding: 0px;")
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tooltip)
        return button

    def _build_toolbar(self) -> QFrame:
        toolbar = QFrame(self)
        toolbar.setObjectName("QuickSettingsPanel")
        toolbar.setProperty("_qss_dynamic", True)
        layout = QHBoxLayout(toolbar)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        self._region_btn = self._icon_button(toolbar, "region", tr("Выбрать зону скриншота заново"))
        self._region_btn.clicked.connect(self.start_region_selection)
        layout.addWidget(self._region_btn)
        buttons: dict[str, QPushButton] = {}
        for key, title, tip in TOOLS:
            button = self._icon_button(toolbar, key, f"{tr(title)}: {tr(tip)}")
            button.setCheckable(True)
            button.clicked.connect(lambda _=False, k=key: self._on_tool_button(k))
            layout.addWidget(button)
            buttons[key] = button
        self._tool_buttons_map = buttons
        self._color_button = ColorPickerButton(self._color, toolbar)
        self._color_button.colorChanged.connect(self._on_color_picked)
        layout.addWidget(self._color_button, 0, Qt.AlignVCenter)
        self._undo_btn = self._icon_button(toolbar, "undo", tr("Отменить (Ctrl+Z)"))
        self._undo_btn.clicked.connect(self.undo)
        layout.addWidget(self._undo_btn)
        cancel_btn = self._icon_button(toolbar, "close", tr("Отмена (Esc)"))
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
    def _paint_backdrop(self, painter: QPainter, hole: QRectF | None) -> None:
        if hole is not None and hole.width() > 0 and hole.height() > 0:
            dim = QPainterPath()
            dim.addRect(QRectF(self.rect()))
            dim.addRect(hole)
            dim.setFillRule(Qt.OddEvenFill)
            painter.fillPath(dim, QColor(0, 0, 0, 120))
            return
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))

    def _paint_crosshair(self, painter: QPainter) -> None:
        if not self._cursor_inside:
            return
        pos = self._cursor_widget
        pen = QPen(QColor(255, 255, 255, 120), 1.0)
        painter.setPen(pen)
        painter.drawLine(QPointF(0, pos.y()), QPointF(self.width(), pos.y()))
        painter.drawLine(QPointF(pos.x(), 0), QPointF(pos.x(), self.height()))

    def _image_coords_text(self, image_point: QPoint) -> str:
        gx = self._virtual.x() + image_point.x()
        gy = self._virtual.y() + image_point.y()
        return tr("X: {x}  Y: {y}").format(x=gx, y=gy)

    def _selection_info_text(self, image_rect: QRect) -> str:
        gx = self._virtual.x() + image_rect.x()
        gy = self._virtual.y() + image_rect.y()
        return (
            f"{tr('X: {x}  Y: {y}').format(x=gx, y=gy)}"
            f"   {tr('Ш: {w}  В: {h}').format(w=image_rect.width(), h=image_rect.height())}"
        )

    def _paint_info_box(self, painter: QPainter, rect_widget: QRectF, image_rect: QRect) -> None:
        text = self._selection_info_text(image_rect)
        font = QFont()
        font.setPixelSize(12)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        text_w = metrics.horizontalAdvance(text) + 14
        text_h = metrics.height() + 6
        lx = rect_widget.left()
        ly = rect_widget.top() - text_h - 6
        if ly < 4:
            ly = rect_widget.top() + 6
        lx = max(4.0, min(float(self.width()) - text_w - 4.0, float(lx)))
        ly = max(4.0, min(float(self.height()) - text_h - 4.0, float(ly)))
        box = QRectF(lx, ly, text_w, text_h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(18, 18, 22, 200))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QColor(235, 235, 240))
        painter.drawText(box, int(Qt.AlignCenter), text)

    def _paint_magnifier(self, painter: QPainter) -> None:
        if not self._cursor_inside:
            return
        image_point = self._widget_to_image(self._cursor_widget)
        px, py = image_point.x(), image_point.y()
        cell = 8
        radius_cells = 6
        grid = radius_cells * 2 + 1
        inner_size = grid * cell
        pad = 16
        total = inner_size + pad * 2
        center_x = int(self._cursor_widget.x())
        center_y = int(self._cursor_widget.y()) + 90
        if center_x - total // 2 < 8:
            center_x = 8 + total // 2
        if center_x + total // 2 > self.width() - 8:
            center_x = self.width() - 8 - total // 2
        if center_y + total // 2 > self.height() - 8:
            center_y = int(self._cursor_widget.y()) - 90
        center_y = max(8 + total // 2, min(self.height() - 8 - total // 2, center_y))
        cx, cy = float(center_x), float(center_y)
        outer_r = total / 2.0
        inner_r = inner_size / 2.0
        src_x = px - radius_cells
        src_y = py - radius_cells

        painter.save()
        clip = QPainterPath()
        clip.addEllipse(QPointF(cx, cy), inner_r, inner_r)
        painter.setClipPath(clip)
        painter.setPen(Qt.NoPen)
        painter.fillRect(QRectF(cx - outer_r, cy - outer_r, total, total), QColor(0, 0, 0, 210))
        for row in range(grid):
            for col in range(grid):
                sx = src_x + col
                sy = src_y + row
                if 0 <= sx < self._image.width() and 0 <= sy < self._image.height():
                    color = self._image.pixelColor(sx, sy)
                else:
                    color = QColor(20, 20, 24)
                left = cx - inner_r + col * cell
                top = cy - inner_r + row * cell
                painter.fillRect(QRectF(left, top, cell, cell), color)
        grid_pen = QPen(QColor(0, 0, 0, 70), 1.0)
        painter.setPen(grid_pen)
        for i in range(grid + 1):
            offset = -inner_r + i * cell
            painter.drawLine(QPointF(cx + offset, cy - inner_r), QPointF(cx + offset, cy + inner_r))
            painter.drawLine(QPointF(cx - inner_r, cy + offset), QPointF(cx + inner_r, cy + offset))
        cross_pen = QPen(QColor(235, 235, 240, 220), 1.0)
        painter.setPen(cross_pen)
        painter.drawLine(QPointF(cx - inner_r, cy), QPointF(cx + inner_r, cy))
        painter.drawLine(QPointF(cx, cy - inner_r), QPointF(cx, cy + inner_r))
        center_pen = QPen(QColor(255, 255, 255, 235), 1.4)
        painter.setPen(center_pen)
        painter.setBrush(QColor(0, 0, 0, 160))
        half = cell / 2.0 + 1.0
        painter.drawRect(QRectF(cx - half, cy - half, half * 2, half * 2))
        painter.restore()

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 235), 1.4))
        painter.drawEllipse(QPointF(cx, cy), outer_r, outer_r)
        painter.setPen(QPen(QColor(0, 0, 0, 200), 3.2))
        painter.drawEllipse(QPointF(cx, cy), outer_r + 2.0, outer_r + 2.0)
        painter.setPen(QPen(QColor(255, 255, 255, 235), 1.4))
        painter.drawEllipse(QPointF(cx, cy), outer_r + 2.0, outer_r + 2.0)

        coords = self._image_coords_text(image_point)
        font = QFont()
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        text_w = metrics.horizontalAdvance(coords) + 12
        text_h = metrics.height() + 4
        ty = min(self.height() - text_h - 4, center_y + total // 2 + 6)
        tx = max(4, min(self.width() - text_w - 4, center_x - text_w // 2))
        box = QRectF(tx, ty, text_w, text_h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(18, 18, 22, 200))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QColor(235, 235, 240))
        painter.drawText(box, int(Qt.AlignCenter), coords)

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
            self._paint_backdrop(painter, sel_w)
            painter.drawImage(sel_w, self._result)
            if not self._full_canvas:
                self._paint_border(painter, sel_w)
            self._paint_preview(painter)
        elif dragging_select:
            clipped = current_rect.intersected(QRectF(self.rect()))
            self._paint_backdrop(painter, clipped if clipped.width() > 1 and clipped.height() > 1 else None)
            if clipped.width() > 1 and clipped.height() > 1:
                source = QRectF(
                    clipped.left() * self._scale_x(),
                    clipped.top() * self._scale_y(),
                    clipped.width() * self._scale_x(),
                    clipped.height() * self._scale_y(),
                )
                painter.drawImage(clipped, self._image, source)
                self._paint_border(painter, clipped)
                self._paint_info_box(painter, clipped, self._widget_rect_to_image(clipped))
        else:
            self._paint_backdrop(painter, None)
            self._paint_crosshair(painter)
        if not has_selection:
            self._paint_magnifier(painter)
        self._paint_hint(painter, has_selection)
        painter.end()

    def _paint_border(self, painter: QPainter, rect: QRectF) -> None:
        painter.setBrush(Qt.NoBrush)
        pen = QPen(QColor(255, 255, 255, 230), 1.0, Qt.CustomDashLine)
        pen.setDashPattern([5.0, 4.0])
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawRect(rect)

    def _primary_widget_rect(self) -> QRect:
        """Геометрия основного монитора в координатах оверлея."""
        app = QApplication.instance()
        screen = app.primaryScreen() if app is not None else None
        if screen is not None:
            try:
                geometry = screen.geometry()
            except Exception:
                geometry = QRect()
            if geometry.width() > 0 and geometry.height() > 0:
                rect = geometry.translated(-self._virtual.topLeft()).intersected(
                    QRect(0, 0, self.width(), self.height())
                )
                if rect.width() > 0 and rect.height() > 0:
                    return rect
        return QRect(0, 0, self.width(), self.height())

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
        area = self._primary_widget_rect()
        x = area.center().x() - text_w / 2.0
        if area.width() >= text_w + 16:
            x = max(area.left() + 8, min(area.right() + 1 - text_w - 8, x))
        else:
            x = max(0, x)
        if self._toolbar.isVisible():
            top = self._toolbar.y() + self._toolbar.height() + 10
        else:
            top = area.top() + 20
        box = QRectF(x, top, text_w, metrics.height() + 14)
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
            button.setChecked(key == self._tool)
            if key == "emoji":
                button.setToolTip(
                    f"{tr('Смайлик')}: {EMOJIS[self._emoji_index]} - "
                    f"{tr('Нажмите на снимок, чтобы поставить смайлик')}"
                )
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
        area = self._primary_widget_rect()
        x = int(area.center().x() - tb_w / 2)
        y = int(area.top() + 16)
        if area.width() >= tb_w + 16:
            x = max(area.left() + 8, min(area.right() + 1 - tb_w - 8, x))
        else:
            x = max(0, x)
        if y + tb_h > area.bottom() + 1 - 8:
            y = max(area.top() + 8, area.bottom() + 1 - tb_h - 8)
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
        if tool != "none" and self._selection.isNull():
            self._selection = self._image.rect()
            self._result = self._image.copy().convertToFormat(QImage.Format_ARGB32)
            self._undo.clear()
            self._full_canvas = True
        self._tool = tool
        self._pen_points = []
        self._drag_kind = None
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
        self._full_canvas = False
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
        self._full_canvas = False
        self._toolbar.show()
        self._sync_toolbar()
        self._position_toolbar()

    def select_full(self) -> None:
        self._set_selection(self._image.rect())
        self._full_canvas = True
        self._position_toolbar()
        self.update()

    def start_region_selection(self) -> None:
        """Вернуть выбор зоны, сохранив уже нанесённые пометки на их местах."""
        if self._finished:
            return
        if self._text_edit is not None:
            self._commit_text()
        result = self._result
        selection = QRect(self._selection)
        if result is not None and not result.isNull() and not selection.isNull():
            canvas = self._image.copy().convertToFormat(QImage.Format_ARGB32)
            painter = QPainter(canvas)
            painter.drawImage(selection, result)
            painter.end()
            self._image = canvas
        self._selection = QRect()
        self._result = None
        self._undo.clear()
        self._tool = "none"
        self._drag_kind = None
        self._drag_start_widget = QPointF()
        self._drag_current_widget = QPointF()
        self._pen_points = []
        self._pen_last_result = None
        self._full_canvas = False
        self.setCursor(Qt.CrossCursor)
        self._toolbar.show()
        self._sync_toolbar()
        self._position_toolbar()
        self.update()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)

    # ---------- события ----------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        local = self.mapFromGlobal(QCursor.pos())
        self._cursor_widget = QPointF(local)
        self._cursor_inside = self.rect().contains(local)
        self._toolbar.show()
        self._position_toolbar()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._cursor_inside = False
        self.update()
        super().leaveEvent(event)

    def _filter_installed(self) -> bool:
        return True

    def show_overlay(self) -> None:
        self._toolbar.show()
        self._position_toolbar()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)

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
        self._cursor_widget = pos
        self._cursor_inside = True
        tool = self._tool
        if self._selection.isNull() and tool in ("text", "emoji", "blur", "pixelate", "circle", "arrow", "pen"):
            self.set_tool(tool)
        if self._selection.isNull():
            self._drag_kind = "select"
            self._drag_start_widget = pos
            self._drag_current_widget = pos
            self.update()
            event.accept()
            return
        wrect = self._selection_widget_rect()
        if not wrect.contains(pos) and not self._full_canvas:
            self._drag_kind = "select"
            self._drag_start_widget = pos
            self._drag_current_widget = pos
            self._clear_selection()
            self.update()
            event.accept()
            return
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
        self._cursor_widget = pos
        self._cursor_inside = self.rect().contains(pos.toPoint())
        if self._drag_kind is not None:
            previous = self._drag_current_widget
            self._drag_current_widget = pos
            if self._drag_kind == "tool" and self._tool == "pen":
                self._pen_points.append(pos)
                self._draw_pen_step(previous, pos)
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
                image_rect = self._widget_rect_to_image(wrect)
                if image_rect.width() >= 2 and image_rect.height() >= 2:
                    self._set_selection(image_rect)
                    if not self._finished:
                        self.finish()
                    return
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
