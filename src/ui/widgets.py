"""Общие элементы интерфейса Slotar: переключатели, тосты, навигация, карточки статистики."""
from __future__ import annotations

import ctypes
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QEventLoop,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.themes import mix, resolve_colors
from ui.icons import Glyph, IconButton, glyph_pixmap, tone_color
from ui.theme_manager import init_fonts, repolish


def blend(color_a: str, color_b: str, amount: float) -> QColor:
    return QColor(mix(color_a, color_b, amount))


def transitions_enabled() -> bool:
    """Главный переключатель плавных переходов (устанавливается главным окном)."""
    try:
        app = QApplication.instance()
        if app is not None:
            flag = app.property("slotar_transitions_enabled")
            if flag is not None:
                return bool(flag)
    except Exception:
        pass
    return True


def _finish_window_fade(window: QWidget) -> None:
    try:
        window.setWindowOpacity(1.0)
    except Exception:
        pass


def fade_in_window(window: QWidget, duration: int = 150) -> None:
    """Плавное появление отдельного окна/диалога (windowOpacity)."""
    if window is None or not transitions_enabled():
        return
    try:
        window.setWindowOpacity(0.0)
        animation = QPropertyAnimation(window, b"windowOpacity", window)
        animation.setDuration(int(duration))
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        animation.finished.connect(lambda w=window: _finish_window_fade(w))
        window._slotar_fade_anim = animation
        animation.start()
    except Exception:
        try:
            window.setWindowOpacity(1.0)
        except Exception:
            pass


def fade_in_overlay(overlay: QWidget, duration: int = 140) -> None:
    """Плавное появление оверлея внутри главного окна (без отдельного окна Windows)."""
    if overlay is None or not transitions_enabled():
        return
    try:
        previous = getattr(overlay, "_slotar_fade_anim", None)
        if previous is not None:
            try:
                previous.stop()
            except Exception:
                pass
        effect = QGraphicsOpacityEffect(overlay)
        effect.setOpacity(0.0)
        overlay.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", overlay)
        animation.setDuration(int(duration))
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)

        def finish(o: QWidget = overlay, a: QPropertyAnimation = animation) -> None:
            try:
                if getattr(o, "_slotar_fade_anim", None) is a:
                    o.setGraphicsEffect(None)
                    o._slotar_fade_anim = None
            except Exception:
                pass

        animation.finished.connect(finish)
        overlay._slotar_fade_anim = animation
        animation.start()
    except Exception:
        try:
            overlay.setGraphicsEffect(None)
        except Exception:
            pass


def enable_dark_titlebar(widget: QWidget, dark: bool = True) -> None:
    """Тёмная системная рамка окна в Windows 10/11 (если поддерживается)."""
    try:
        hwnd = int(widget.winId())
        value = ctypes.c_int(1 if dark else 0)
        dwmapi = ctypes.windll.dwmapi
        for attr in (20, 19):
            if dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


class ToggleSwitch(QAbstractButton):
    """Анимированный переключатель в стиле «выключателя света»."""

    def __init__(self, parent: QWidget | None = None, width: int = 46, height: int = 26) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._w = width
        self._h = height
        self.setFixedSize(width, height)
        self._theme: dict[str, Any] | None = None
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(170)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.toggled.connect(self._on_toggled)

    def _on_anim(self, value: Any) -> None:
        try:
            self._pos = float(value)
        except (TypeError, ValueError):
            self._pos = 0.0
        self.update()

    def _on_toggled(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def set_checked_silent(self, checked: bool) -> None:
        self.blockSignals(True)
        self.setChecked(bool(checked))
        self.blockSignals(False)
        self._anim.stop()
        self._pos = 1.0 if checked else 0.0
        self.update()

    def apply_theme(self, theme: dict[str, Any] | None) -> None:
        self._theme = theme
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self._w, self._h)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        c = resolve_colors(self._theme or {})
        w, h = float(self.width()), float(self.height())
        t = max(0.0, min(1.0, self._pos))
        enabled = self.isEnabled()

        off_track = QColor(c["panel_alt"])
        border_off = QColor(c["border_strong"])
        on_track = QColor(c["accent"])
        track = QColor(
            int(off_track.red() + (on_track.red() - off_track.red()) * t),
            int(off_track.green() + (on_track.green() - off_track.green()) * t),
            int(off_track.blue() + (on_track.blue() - off_track.blue()) * t),
        )
        border = QColor(
            int(border_off.red() + (on_track.red() - border_off.red()) * t),
            int(border_off.green() + (on_track.green() - border_off.green()) * t),
            int(border_off.blue() + (on_track.blue() - border_off.blue()) * t),
        )
        if not enabled:
            track.setAlpha(120)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(track)
        radius = h / 2.0
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)

        margin = 3.0
        knob_d = h - margin * 2
        knob_x = margin + (w - margin * 2 - knob_d) * t
        knob_color = QColor("#ffffff") if not enabled else QColor(mix("#ffffff", c["accent_text"], 0.08 * t))
        painter.setPen(QPen(QColor(0, 0, 0, 36), 1.0))
        painter.setBrush(knob_color)
        painter.drawEllipse(QRectF(knob_x, margin, knob_d, knob_d))

        if self.hasFocus():
            painter.setPen(QPen(QColor(c["accent"]), 1.4))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(-3.0, -3.0, w + 6.0, h + 6.0), radius + 3.0, radius + 3.0)
        painter.end()


class Toast(QFrame):
    """Всплывающее уведомление внутри окна."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setProperty("_qss_dynamic", True)
        self.setVisible(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 11, 18, 11)
        layout.setSpacing(10)
        self._icon = Glyph("info", "accent", 18, self)
        self._label = QLabel("", self)
        self._label.setObjectName("ToastText")
        self._label.setWordWrap(False)
        layout.addWidget(self._icon)
        layout.addWidget(self._label)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_anim_finished)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._closing = False
        self._kind = "info"

    def show_message(self, text: str, kind: str = "info", timeout_ms: int = 3200) -> None:
        mapping = {
            "success": ("check", "success"),
            "error": ("warning", "danger"),
            "warning": ("warning", "warning"),
            "info": ("info", "accent"),
        }
        glyph, tone = mapping.get(kind, mapping["info"])
        self._kind = kind
        self._icon.set_glyph(glyph)
        self._icon.set_tone(tone)
        self._label.setText(str(text))
        self.setProperty("kind", kind)
        repolish(self)
        self.adjustSize()
        self._reposition()
        self._closing = False
        self._timer.stop()
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except Exception:
            pass
        self._anim.finished.connect(self._on_anim_finished)
        self.setVisible(True)
        self.raise_()
        self._effect.setOpacity(0.0)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._timer.start(max(1200, timeout_ms))

    def _fade_out(self) -> None:
        self._closing = True
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except Exception:
            pass
        self._anim.finished.connect(self._on_anim_finished)
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _on_anim_finished(self) -> None:
        if self._closing:
            self.setVisible(False)
            self._closing = False

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        width = min(max(self.sizeHint().width(), 220), max(260, parent.width() - 80))
        self.setFixedWidth(width)
        self.adjustSize()
        x = (parent.width() - self.width()) // 2
        y = parent.height() - self.height() - 26
        self.move(max(16, x), max(16, y))

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._icon.apply_theme(theme)


class NavButton(QAbstractButton):
    """Пункт бокового меню с иконкой, подписью и счётчиком."""

    def __init__(self, icon_name: str, text: str, shortcut_hint: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._theme: dict[str, Any] | None = None
        self._badge = ""
        self.setText(text)
        self.setToolTip(f"{text}  ({shortcut_hint})" if shortcut_hint else text)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover, True)

    def set_badge(self, text: str) -> None:
        value = str(text or "")
        if value == self._badge:
            return
        self._badge = value
        self.update()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(190, 44)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        c = resolve_colors(self._theme or {})
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        active = self.isChecked()
        hovered = self.underMouse()
        if active:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(mix(c["panel"], c["accent"], 0.24)))
            painter.drawRoundedRect(rect, 11, 11)
            painter.setBrush(QColor(c["accent"]))
            painter.drawRoundedRect(QRectF(0.0, 11.0, 3.5, self.height() - 22.0), 1.75, 1.75)
        elif hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(mix(c["bg_soft"], c["text"], 0.07)))
            painter.drawRoundedRect(rect, 11, 11)
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c["accent"]), 1.2))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)

        icon_color = c["accent"] if active else c["text_muted"]
        pm = glyph_pixmap(self._icon_name, icon_color, 18)
        painter.drawPixmap(14, (self.height() - 18) // 2, pm)

        fonts = init_fonts()
        font = QFont(fonts["text"])
        font.setPixelSize(14)
        font.setWeight(QFont.DemiBold if active else QFont.Medium)
        painter.setFont(font)
        painter.setPen(QColor(c["text"] if active else c["text_muted"]))
        text_rect = QRectF(44, 0, self.width() - 44 - (44 if self._badge else 12), self.height())
        elided = painter.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, int(Qt.AlignVCenter | Qt.AlignLeft), elided)

        if self._badge:
            badge_font = QFont(fonts["text"])
            badge_font.setPixelSize(11)
            badge_font.setWeight(QFont.Bold)
            painter.setFont(badge_font)
            metrics = painter.fontMetrics()
            bw = max(22, metrics.horizontalAdvance(self._badge) + 12)
            bh = 20
            badge_rect = QRectF(self.width() - bw - 12, (self.height() - bh) / 2.0, bw, bh)
            if active:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(c["accent"]))
                painter.setPen(QColor(c["accent_text"]))
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(c["panel_alt"]))
                painter.setPen(QColor(c["text_muted"]))
            painter.drawRoundedRect(badge_rect, 10, 10)
            painter.drawText(badge_rect, int(Qt.AlignCenter), self._badge)
        painter.end()


class Pill(QLabel):
    def __init__(self, text: str = "", tone: str = "info", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Badge")
        self.setProperty("_qss_dynamic", True)
        self.setAlignment(Qt.AlignCenter)
        self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
        if self.property("tone") == tone:
            return
        self.setProperty("tone", tone)
        repolish(self)


class StatCard(QFrame):
    """Карточка показателя: подпись, значение и короткий поясняющий текст."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatCard")
        self.setMinimumHeight(76)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 11, 16, 12)
        layout.setSpacing(2)
        self._title = QLabel(title, self)
        self._title.setObjectName("StatLabel")
        layout.addWidget(self._title)
        self._value = QLabel("-", self)
        layout.addWidget(self._value)
        self._sub = QLabel("", self)
        self._sub.setObjectName("Small")
        layout.addWidget(self._sub)

    def set_value(self, text: str) -> None:
        if self._value.text() != text:
            self._value.setText(text)

    def set_sub(self, text: str) -> None:
        if self._sub.text() != text:
            self._sub.setText(text)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        c = resolve_colors(theme)
        self._value.setStyleSheet(f"font-size: 21px; font-weight: 700; color: {c['text']}; background: transparent;")


class SearchEdit(QLineEdit):
    """Поле поиска со встроенной иконкой и кнопкой очистки."""

    def __init__(self, placeholder: str = "Поиск…", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Search")
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(False)
        self.setMinimumHeight(40)
        self._glyph = Glyph("search", "muted", 16, self)
        self._clear_btn = IconButton("cancel", "muted", 24, 12, "Очистить", self)
        self._clear_btn.setVisible(False)
        self._clear_btn.clicked.connect(self.clear)
        self.textChanged.connect(self._on_text)

    def _on_text(self, text: str) -> None:
        self._clear_btn.setVisible(bool(text))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._glyph.move(13, (self.height() - 16) // 2)
        self._clear_btn.move(self.width() - 32, (self.height() - 24) // 2)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._glyph.apply_theme(theme)
        self._clear_btn.apply_theme(theme)


class ConfirmOverlay(QWidget):
    """Подтверждение поверх окна Slotar — без отдельного окна Windows."""

    closed_overlay = Signal(bool)

    def __init__(
        self,
        parent: QWidget,
        title: str,
        message: str,
        confirm_text: str = "Подтвердить",
        cancel_text: str = "Отмена",
        danger: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ConfirmOverlay")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.StrongFocus)
        self._panel = QFrame(self)
        self._panel.setObjectName("QuickSettingsPanel")
        self._panel.setProperty("_qss_dynamic", True)
        self._panel.setFixedWidth(460)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setAlignment(Qt.AlignCenter)
        root.addWidget(self._panel)
        layout = QVBoxLayout(self._panel)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.setSpacing(8)
        title_label = QLabel(title, self._panel)
        title_label.setStyleSheet("font-size: 18px; font-weight: 800;")
        title_label.setWordWrap(True)
        header.addWidget(title_label, 1)
        close_btn = QPushButton("×", self._panel)
        close_btn.setObjectName("Ghost")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(30, 30)
        close_btn.setStyleSheet("font-size: 18px; font-weight: 600;")
        close_btn.setToolTip("Отмена")
        close_btn.clicked.connect(self.cancel)
        header.addWidget(close_btn, 0, Qt.AlignTop)
        layout.addLayout(header)
        message_label = QLabel(message, self._panel)
        message_label.setObjectName("Muted")
        message_label.setWordWrap(True)
        layout.addWidget(message_label)
        layout.addSpacing(6)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self._cancel_btn = QPushButton(cancel_text, self._panel)
        self._cancel_btn.setObjectName("Secondary")
        self._cancel_btn.setCursor(Qt.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.cancel)
        buttons.addWidget(self._cancel_btn)
        self._ok_btn = QPushButton(confirm_text, self._panel)
        self._ok_btn.setObjectName("Danger" if danger else "Primary")
        self._ok_btn.setCursor(Qt.PointingHandCursor)
        self._ok_btn.clicked.connect(self.confirm)
        buttons.addWidget(self._ok_btn)
        layout.addLayout(buttons)
        self._result = False

    def confirm(self) -> None:
        if self._result:
            return
        self._result = True
        self.hide()
        self.closed_overlay.emit(True)

    def cancel(self) -> None:
        self._result = False
        self.hide()
        self.closed_overlay.emit(False)

    def show_overlay(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        elif self.window() is not None:
            self.setGeometry(self.window().rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        try:
            fade_in_overlay(self)
        except Exception:
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        parent = self.parentWidget()
        if parent is not None and self.geometry() != parent.rect():
            self.setGeometry(parent.rect())

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 150))
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        panel_rect = self._panel.geometry()
        if not panel_rect.contains(event.position().toPoint()):
            self.cancel()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.cancel()
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.confirm()
            event.accept()
            return
        super().keyPressEvent(event)


class ConfirmDialog(QDialog):
    """Отдельный диалог (используется только вне главного окна)."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        message: str,
        confirm_text: str = "Подтвердить",
        cancel_text: str = "Отмена",
        danger: bool = False,
        dark: bool = True,
    ) -> None:
        super().__init__(parent)
        self._dark = dark
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        title_label = QLabel(title, self)
        title_label.setObjectName("DialogTitle")
        title_label.setWordWrap(True)
        message_label = QLabel(message, self)
        message_label.setObjectName("Muted")
        message_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(message_label)
        layout.addSpacing(8)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(cancel_text, self)
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        ok = QPushButton(confirm_text, self)
        ok.setObjectName("Danger" if danger else "Primary")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        layout.addLayout(buttons)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        enable_dark_titlebar(self, self._dark)
        fade_in_window(self)


def _overlay_host(parent: QWidget | None) -> QWidget | None:
    """Окно Slotar, в которое встраивается подтверждение вместо отдельного окна."""
    if parent is None:
        return None
    try:
        from ui.main_window import MainWindow

        current = parent
        while current is not None:
            if isinstance(current, MainWindow):
                host = current._root if hasattr(current, "_root") and current._root is not None else current
                return host
            current = current.parentWidget()
    except Exception:
        pass
    return None


def confirm(
    parent: QWidget | None,
    title: str,
    message: str,
    confirm_text: str = "Подтвердить",
    danger: bool = False,
) -> bool:
    host = _overlay_host(parent)
    if host is not None and host.isVisible():
        overlay = ConfirmOverlay(host, title, message, confirm_text=confirm_text, danger=danger)
        loop = QEventLoop()
        overlay.closed_overlay.connect(loop.quit)
        overlay.show_overlay()
        loop.exec()
        result = bool(overlay._result)
        try:
            overlay.hide()
            overlay.deleteLater()
        except Exception:
            pass
        return result
    dark = True
    window = parent.window() if parent is not None else None
    if window is not None and hasattr(window, "theme"):
        try:
            dark = bool(window.theme.get("dark", True))
        except Exception:
            pass
    dialog = ConfirmDialog(parent, title, message, confirm_text=confirm_text, danger=danger, dark=dark)
    return dialog.exec() == QDialog.Accepted


def make_divider(parent: QWidget | None = None) -> QFrame:
    line = QFrame(parent)
    line.setObjectName("Separator")
    line.setFixedHeight(1)
    return line


def hline(parent: QWidget | None = None) -> QFrame:
    line = QFrame(parent)
    line.setObjectName("Divider")
    line.setFixedHeight(1)
    return line


def open_folder(path: str) -> None:
    import os
    import subprocess

    from core.processes import clean_path

    target = clean_path(path)
    if not target:
        return
    try:
        if os.path.isdir(target):
            os.startfile(target)  # type: ignore[attr-defined]
        elif os.path.exists(target):
            subprocess.Popen(["explorer", "/select,", target])
    except Exception:
        pass
