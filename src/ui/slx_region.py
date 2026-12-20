"""SlX: полноэкранное выделение области на замороженном снимке экрана."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from core.i18n import tr


class RegionSelector(QWidget):
    """Оверлей на все мониторы: пользователь тянет рамку и получает QRect в координатах изображения."""

    selected = Signal(object)
    cancelled = Signal()

    def __init__(self, image: QImage, geometry_rect: QRect, parent: QWidget | None = None) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._image = image
        self._virtual = QRect(geometry_rect)
        self._origin = QPoint()
        self._current = QPoint()
        self._dragging = False
        self._finished = False
        self._selection = QRect()
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(self._virtual)
        self.setFocusPolicy(Qt.StrongFocus)

    # ---------- отрисовка ----------
    def _current_rect(self) -> QRect:
        if not self._dragging:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self._image.isNull():
            painter.drawImage(self.rect(), self._image)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
        selection = self._current_rect()
        if not selection.isNull() and selection.width() > 0 and selection.height() > 0:
            painter.drawImage(selection, self._image, selection)
            pen = QPen(QColor("#ff3b6b"), 2.0)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(selection.adjusted(0, 0, -1, -1))
            label = f"{selection.width()} × {selection.height()}"
            font = QFont()
            font.setPixelSize(13)
            font.setBold(True)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            text_w = metrics.horizontalAdvance(label) + 16
            text_h = metrics.height() + 8
            lx = selection.left()
            ly = selection.top() - text_h - 6
            if ly < 4:
                ly = selection.top() + 6
            if lx + text_w > self.width():
                lx = self.width() - text_w - 4
            box = QRect(lx, ly, text_w, text_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(20, 20, 24, 220))
            painter.drawRoundedRect(box, 6, 6)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(box, int(Qt.AlignCenter), label)
        else:
            # крестик-прицел под курсором
            pos = self.mapFromGlobal(self.cursor().pos())
            pen = QPen(QColor(255, 255, 255, 110), 1.0)
            painter.setPen(pen)
            painter.drawLine(0, pos.y(), self.width(), pos.y())
            painter.drawLine(pos.x(), 0, pos.x(), self.height())
        # подсказка сверху
        hint = tr("Выделите область мышью · Enter — весь экран · Esc — отмена")
        font = QFont()
        font.setPixelSize(13)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        text_w = metrics.horizontalAdvance(hint) + 28
        box = QRect((self.width() - text_w) // 2, 22, text_w, metrics.height() + 14)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(20, 20, 24, 225))
        painter.drawRoundedRect(box, 10, 10)
        painter.setPen(QColor("#f2f2f5"))
        painter.drawText(box, int(Qt.AlignCenter), hint)
        painter.end()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self._cancel()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._finish(QRect(0, 0, self._image.width(), self._image.height()))
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self._dragging = True
            self.update()
            event.accept()
            return
        if event.button() == Qt.RightButton:
            self._cancel()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._current = event.position().toPoint()
            self.update()
        else:
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._current = event.position().toPoint()
            rect = self._current_rect().intersected(QRect(0, 0, self.width(), self.height()))
            if rect.width() >= 4 and rect.height() >= 4:
                self._finish(rect)
            else:
                self._selection = QRect()
                self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._finish(self._current_rect().normalized().intersected(self.rect()))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)
        try:
            self.grabKeyboard()
        except Exception:
            pass

    def _map_to_image(self, rect: QRect) -> QRect:
        """Переводит прямоугольник из координат оверлея в координаты снимка экрана."""
        image = self._image
        if image is None or image.isNull():
            return QRect()
        widget_w = max(1, self.width())
        widget_h = max(1, self.height())
        left = rect.left() * image.width() / widget_w
        top = rect.top() * image.height() / widget_h
        width = rect.width() * image.width() / widget_w
        height = rect.height() * image.height() / widget_h
        mapped = QRect(
            int(round(left)),
            int(round(top)),
            max(1, int(round(width))),
            max(1, int(round(height))),
        )
        return mapped.normalized().intersected(QRect(0, 0, image.width(), image.height()))

    def _finish(self, rect: QRect) -> None:
        if self._finished:
            return
        self._finished = True
        mapped = self._map_to_image(rect)
        self._selection = mapped
        try:
            self.hide()
        except Exception:
            pass
        self.selected.emit(mapped)
        self.close()

    def _cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.cancelled.emit()
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        if not self._finished:
            self._finished = True
            self.cancelled.emit()
        super().closeEvent(event)

    def show_overlay(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)
        try:
            self.grabKeyboard()
        except Exception:
            pass
