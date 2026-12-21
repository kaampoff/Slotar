"""Страница «Автокликер»: настройка интервала, кнопки мыши, точки и запуск по горячей клавише."""
from __future__ import annotations

import random
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.autoclicker import BUTTON_LABELS, MODE_LABELS, Autoclicker, GlobalHotkey
from core.i18n import tr
from core.themes import resolve_colors
from ui.theme_manager import repolish
from ui.widgets import Pill, ToggleSwitch, hline


class ClickSandbox(QWidget):
    """Безопасная область для проверки автокликера без реальных кликов мышью."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._theme: dict[str, Any] = {}
        self._colors = resolve_colors({})
        self._markers: list[dict[str, Any]] = []
        self._count = 0
        self._last_button = ""
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self._colors = resolve_colors(self._theme)
        self.update()

    def clear(self) -> None:
        self._markers.clear()
        self._count = 0
        self._last_button = ""
        self._timer.stop()
        self.update()

    def add_click(self, button: str = "left", manual: bool = False) -> None:
        self._count += 1
        self._last_button = button
        rng = random.Random(self._count * 7919 + sum(ord(ch) for ch in button))
        x = 0.12 + rng.random() * 0.76
        y = 0.30 + rng.random() * 0.52
        self._markers.append({"x": x, "y": y, "button": button, "t": time.perf_counter(), "manual": manual})
        self._markers = [m for m in self._markers if time.perf_counter() - m["t"] < 1.0][-40:]
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.add_click("left", manual=True)
        elif event.button() == Qt.RightButton:
            self.add_click("right", manual=True)
        elif event.button() == Qt.MiddleButton:
            self.add_click("middle", manual=True)
        event.accept()

    def _tick(self) -> None:
        now = time.perf_counter()
        self._markers = [m for m in self._markers if now - m["t"] < 1.0]
        if self._markers:
            self.update()
        else:
            self._timer.stop()
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        c = self._colors
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg = QColor(c.get("panel_alt", "#1a1d28"))
        bg.setAlpha(190)
        p.setPen(QPen(QColor(c.get("border", "#262b3a")), 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(rect, 10, 10)

        p.setPen(QPen(QColor(c.get("border", "#262b3a")), 1.0))
        step = 28
        for x in range(14, self.width() - 8, step):
            for y in range(14, self.height() - 8, step):
                p.drawPoint(x, y)

        now = time.perf_counter()
        for marker in self._markers:
            age = max(0.0, now - marker["t"])
            phase = min(1.0, age / 0.9)
            cx = marker["x"] * self.width()
            cy = marker["y"] * self.height()
            color = QColor(
                c.get("success", "#2ee6a6") if marker["button"] == "left" else
                c.get("warning", "#ffd166") if marker["button"] == "right" else
                c.get("accent_2", "#4da3ff")
            )
            ring = QColor(color)
            ring.setAlpha(int(220 * (1.0 - phase)))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ring, 2.0))
            radius = 6 + phase * 38
            p.drawEllipse(QPointF(cx, cy), radius, radius)
            dot = QColor(color)
            dot.setAlpha(220)
            p.setPen(Qt.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QPointF(cx, cy), 3.2, 3.2)

        p.setPen(QPen(QColor(c.get("text_muted", "#8d96ad")), 1.0))
        font = p.font()
        font.setPixelSize(12)
        p.setFont(font)
        p.drawText(16, 24, tr("Песочница · кликов: ") + str(self._count))
        if self._last_button:
            label = BUTTON_LABELS.get(self._last_button, self._last_button)
            p.drawText(QRectF(0, 8, self.width() - 16, 22), int(Qt.AlignRight | Qt.AlignVCenter), tr("Последняя кнопка: ") + tr(str(label)))
        if self._count == 0:
            p.drawText(rect, int(Qt.AlignCenter), tr("Нажмите «Запустить» или горячую клавишу - здесь появятся отметки кликов"))
        elif self._last_button:
            p.drawText(rect.adjusted(0, 36, 0, 0), int(Qt.AlignCenter), tr("Реальные клики мышью в этом режиме не отправляются"))
        p.end()


class AutoclickerPage(QWidget):
    notify = Signal(str, str)
    open_settings_requested = Signal()
    hotkey_triggered = Signal()
    sandbox_clicked = Signal(str)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._clicker = Autoclicker()
        self._sandbox_clicker = Autoclicker(click_func=self._sandbox_click, move_func=lambda x, y: None)
        self._hotkey = GlobalHotkey()
        self._hotkey_ok = False
        self._hotkey_error = ""
        self._hotkey_text = ""
        self._point: tuple[int, int] | None = None
        self._last_status_signature: tuple[Any, ...] | None = None
        self._capture_remaining = 0
        self._capture_timer = QTimer(self)
        self._capture_timer.setInterval(1000)
        self._capture_timer.timeout.connect(self._capture_tick)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(200)
        self._refresh_timer.timeout.connect(self._refresh_status)
        self.hotkey_triggered.connect(self._toggle_clicking)
        self.sandbox_clicked.connect(self._on_sandbox_click)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)

        host = QWidget()
        host.setObjectName("PageBody")
        scroll.setWidget(host)
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(26, 22, 26, 30)
        host_layout.setSpacing(14)
        host_layout.setAlignment(Qt.AlignTop)

        content = QWidget(host)
        content.setObjectName("Transparent")
        content.setMaximumWidth(920)
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(14)
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(content, 100)
        center.addStretch(1)
        host_layout.addLayout(center)

        title = QLabel("Автокликер", content)
        title.setObjectName("H1")
        self._content_layout.addWidget(title)

        self._build_control_card(content)
        self._build_settings_card(content)
        self._build_sandbox_card(content)
        self._content_layout.addStretch(1)

        self._load_settings()
        self.apply_hotkey()
        self._refresh_status()

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    # ---------- построение ----------
    def _make_card(self, parent: QWidget, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 15, 18, 16)
        layout.setSpacing(11)
        title_label = QLabel(title, card)
        title_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        layout.addWidget(title_label)
        layout.addWidget(hline(card))
        return card, layout

    @staticmethod
    def _field_row(parent: QWidget, label: str, widget: QWidget, hint: str = "") -> QWidget:
        row = QWidget(parent)
        row.setObjectName("Transparent")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        title_label = QLabel(label, row)
        title_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(title_label)
        layout.addWidget(widget)
        if hint:
            hint_label = QLabel(hint, row)
            hint_label.setObjectName("Small")
            hint_label.setWordWrap(True)
            layout.addWidget(hint_label)
        return row

    def _build_control_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Управление")
        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self._status_pill = Pill("Остановлен", "off", card)
        status_row.addWidget(self._status_pill)
        self._count_label = QLabel("Кликов: 0", card)
        self._count_label.setObjectName("Small")
        status_row.addWidget(self._count_label)
        status_row.addStretch(1)
        self._toggle_btn = QPushButton("Запустить", card)
        self._toggle_btn.setObjectName("Primary")
        self._toggle_btn.setCursor(Qt.PointingHandCursor)
        self._toggle_btn.setMinimumWidth(140)
        self._toggle_btn.clicked.connect(self._toggle_clicking)
        status_row.addWidget(self._toggle_btn)
        layout.addLayout(status_row)
        hint = QLabel(
            "Клики выполняются в фоне. Запуск и остановка доступны кнопкой или глобальной горячей клавишей.",
            card,
        )
        hint.setObjectName("Small")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(hline(card))
        self._hotkey_info = QLabel("", card)
        self._hotkey_info.setObjectName("Small")
        self._hotkey_info.setWordWrap(True)
        layout.addWidget(self._hotkey_info)
        self._hotkey_note = QLabel("", card)
        self._hotkey_note.setObjectName("Small")
        self._hotkey_note.setWordWrap(True)
        self._hotkey_note.setVisible(False)
        layout.addWidget(self._hotkey_note)
        open_settings = QPushButton("Настроить горячую клавишу", card)
        open_settings.setObjectName("Secondary")
        open_settings.setCursor(Qt.PointingHandCursor)
        open_settings.clicked.connect(self.open_settings_requested.emit)
        row = QHBoxLayout()
        row.addWidget(open_settings)
        row.addStretch(1)
        layout.addLayout(row)
        self._content_layout.addWidget(card)

    def _build_settings_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Параметры кликов")
        self._interval_spin = QSpinBox(card)
        self._interval_spin.setRange(10, 60000)
        self._interval_spin.setSingleStep(10)
        self._interval_spin.setSuffix(" мс")
        self._interval_spin.setMinimumWidth(160)
        self._interval_spin.valueChanged.connect(self._save_settings)
        layout.addWidget(
            self._field_row(card, "Интервал между кликами", self._interval_spin, "Минимум 10 мс (100 кликов в секунду).")
        )
        layout.addWidget(hline(card))

        self._button_combo = QComboBox(card)
        for key in ("left", "right", "middle"):
            self._button_combo.addItem(BUTTON_LABELS[key], key)
        self._button_combo.setMinimumWidth(220)
        self._button_combo.currentIndexChanged.connect(self._save_settings)
        layout.addWidget(self._field_row(card, "Кнопка мыши", self._button_combo))
        layout.addWidget(hline(card))

        self._mode_combo = QComboBox(card)
        for key in ("cursor", "point"):
            self._mode_combo.addItem(MODE_LABELS[key], key)
        self._mode_combo.setMinimumWidth(260)
        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        layout.addWidget(
            self._field_row(
                card,
                "Режим",
                self._mode_combo,
                "«В позиции курсора» кликает там, где сейчас мышь. «По выбранной точке» - в заданных координатах.",
            )
        )
        point_row = QHBoxLayout()
        point_row.setSpacing(10)
        self._point_label = QLabel("Точка: не выбрана", card)
        self._point_label.setObjectName("Small")
        point_row.addWidget(self._point_label, 1)
        self._point_btn = QPushButton("Выбрать точку", card)
        self._point_btn.setObjectName("Secondary")
        self._point_btn.setCursor(Qt.PointingHandCursor)
        self._point_btn.clicked.connect(self._start_capture)
        point_row.addWidget(self._point_btn)
        layout.addLayout(point_row)
        self._content_layout.addWidget(card)

    def _build_sandbox_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Песочница")
        desc = QLabel(
            "Безопасная проверка: включите песочницу и нажмите «Запустить» или горячую клавишу. "
            "Клики не уходят в систему и не двигают мышь - отметки появятся в области ниже.",
            card,
        )
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        switch_row = QWidget(card)
        switch_row.setObjectName("Transparent")
        sr = QHBoxLayout(switch_row)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        title = QLabel("Режим песочницы (без реальных кликов)", switch_row)
        title.setStyleSheet("font-weight: 600;")
        text_col.addWidget(title)
        hint = QLabel("Отключите переключатель, чтобы автокликер снова кликал по-настоящему.", switch_row)
        hint.setObjectName("Small")
        text_col.addWidget(hint)
        sr.addLayout(text_col, 1)
        self._sandbox_switch = ToggleSwitch(switch_row)
        self._sandbox_switch.toggled.connect(self._on_sandbox_toggled)
        sr.addWidget(self._sandbox_switch, 0, Qt.AlignVCenter)
        layout.addWidget(switch_row)
        self._sandbox = ClickSandbox(card)
        layout.addWidget(self._sandbox)
        row = QHBoxLayout()
        row.addStretch(1)
        clear_btn = QPushButton("Очистить песочницу", card)
        clear_btn.setObjectName("Secondary")
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.clicked.connect(self._clear_sandbox)
        row.addWidget(clear_btn)
        layout.addLayout(row)
        self._content_layout.addWidget(card)

    # ---------- данные ----------
    def _settings(self) -> dict[str, Any]:
        raw = self.config.settings().get("autoclicker")
        base = {"interval": 100, "button": "left", "mode": "cursor", "point": None}
        if isinstance(raw, dict):
            base.update(raw)
        return base

    def _load_settings(self) -> None:
        data = self._settings()
        try:
            interval = int(data.get("interval") or 100)
        except (TypeError, ValueError):
            interval = 100
        point = data.get("point")
        if isinstance(point, (list, tuple)) and len(point) == 2:
            try:
                self._point = (int(point[0]), int(point[1]))
            except (TypeError, ValueError):
                self._point = None
        else:
            self._point = None
        button = str(data.get("button") or "left")
        mode = str(data.get("mode") or "cursor")
        self._interval_spin.blockSignals(True)
        self._interval_spin.setValue(max(10, min(60000, interval)))
        self._interval_spin.blockSignals(False)
        idx = self._button_combo.findData(button)
        self._button_combo.blockSignals(True)
        self._button_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._button_combo.blockSignals(False)
        idx = self._mode_combo.findData(mode)
        self._mode_combo.blockSignals(True)
        self._mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._mode_combo.blockSignals(False)
        self._update_point_label()

    def _save_settings(self, *_: Any) -> None:
        data = {
            "interval": int(self._interval_spin.value()),
            "button": str(self._button_combo.currentData() or "left"),
            "mode": str(self._mode_combo.currentData() or "cursor"),
            "point": list(self._point) if self._point else None,
        }
        self.config.update_settings(autoclicker=data)
        self._refresh_status()

    def _update_point_label(self) -> None:
        if self._point:
            self._point_label.setText(f"Точка: X {self._point[0]}, Y {self._point[1]}")
        else:
            self._point_label.setText("Точка: не выбрана")

    def _on_mode_changed(self, *_: Any) -> None:
        if self._mode_combo.currentData() == "point" and not self._point:
            self._start_capture()
            return
        self._save_settings()

    def _active_clicker(self) -> Autoclicker:
        return self._sandbox_clicker if self._sandbox_switch.isChecked() else self._clicker

    def _on_sandbox_toggled(self, checked: bool) -> None:
        self._active_clicker().stop()
        if checked:
            self._clicker.stop()
        else:
            self._sandbox_clicker.stop()
        self._last_status_signature = None
        self._refresh_status()
        self.notify.emit(
            "Песочница включена: реальные клики мышью отключены" if checked else "Песочница выключена: клики снова реальные",
            "info",
        )

    def _clear_sandbox(self) -> None:
        self._sandbox.clear()
        self._last_status_signature = None
        self._refresh_status()

    def _sandbox_click(self, flags: int) -> None:
        mapping = {
            0x0002: "left",
            0x0008: "right",
            0x0020: "middle",
        }
        button = mapping.get(int(flags))
        if button:
            self.sandbox_clicked.emit(button)

    def _on_sandbox_click(self, button: str) -> None:
        self._sandbox.add_click(button)
        self._last_status_signature = None
        self._refresh_status()

    def _start_capture(self) -> None:
        if self._clicker.running or self._sandbox_clicker.running:
            self.notify.emit("Сначала остановите автокликер", "info")
            return
        self._capture_remaining = 3
        self._point_btn.setEnabled(False)
        self._point_label.setText("Наведите курсор на нужное место: 3…")
        self._capture_timer.start()

    def _capture_tick(self) -> None:
        self._capture_remaining -= 1
        if self._capture_remaining > 0:
            self._point_label.setText(f"Наведите курсор на нужное место: {self._capture_remaining}…")
            return
        self._capture_timer.stop()
        pos = QCursor.pos()
        self._point = (int(pos.x()), int(pos.y()))
        self._point_btn.setEnabled(True)
        idx = self._mode_combo.findData("point")
        self._mode_combo.blockSignals(True)
        self._mode_combo.setCurrentIndex(idx if idx >= 0 else 1)
        self._mode_combo.blockSignals(False)
        self._update_point_label()
        self._save_settings()
        self.notify.emit(f"Точка выбрана: X {pos.x()}, Y {pos.y()}", "success")

    # ---------- горячая клавиша и управление ----------
    def apply_hotkey(self) -> tuple[bool, str]:
        hotkey = str(self.config.settings().get("autoclicker_hotkey") or "").strip()
        self._hotkey_text = hotkey
        if not hotkey:
            self._hotkey.unregister()
            self._hotkey_ok = False
            self._hotkey_error = ""
            self._hotkey_info.setText("Горячая клавиша не назначена - задайте её в настройках.")
            self._hotkey_note.setVisible(False)
            return False, "Горячая клавиша не назначена"
        ok, error = self._hotkey.register(hotkey, lambda: self.hotkey_triggered.emit())
        self._hotkey_ok = ok
        self._hotkey_error = error if not ok else ""
        if ok:
            self._hotkey_info.setText(f"Горячая клавиша: {hotkey}")
            self._hotkey_note.setVisible(False)
        else:
            self._hotkey_info.setText(f"Горячая клавиша: {hotkey} (недоступна)")
            self._hotkey_note.setText(f"Не удалось назначить {hotkey}: {error}. Выберите другое сочетание в настройках.")
            self._hotkey_note.setVisible(True)
        return ok, error

    def _toggle_clicking(self) -> None:
        active = self._active_clicker()
        if active.running:
            self._stop_clicking()
            return
        interval = int(self._interval_spin.value())
        button = str(self._button_combo.currentData() or "left")
        mode = str(self._mode_combo.currentData() or "cursor")
        sandbox = self._sandbox_switch.isChecked()
        if not sandbox and mode == "point" and not self._point:
            self.notify.emit("Сначала выберите точку для кликов", "warning")
            return
        try:
            if sandbox:
                self._sandbox.clear()
                self._sandbox_clicker.start(interval_ms=interval, button=button, mode="cursor", point=None)
            else:
                self._clicker.start(interval_ms=interval, button=button, mode=mode, point=self._point)
        except Exception as exc:
            self.notify.emit(f"Не удалось запустить автокликер: {exc}", "error")
            return
        self._last_status_signature = None
        self._refresh_status()

    def _stop_clicking(self) -> None:
        self._sandbox_clicker.stop()
        self._clicker.stop()
        self._refresh_status()

    def _refresh_status(self) -> None:
        active = self._active_clicker()
        running = active.running
        count = active.count
        sandbox = self._sandbox_switch.isChecked()
        signature = (running, count, sandbox)
        if signature == self._last_status_signature:
            return
        self._last_status_signature = signature
        if running and sandbox:
            self._status_pill.setText("Работает · песочница")
        else:
            self._status_pill.setText("Работает" if running else "Остановлен")
        self._status_pill.set_tone("on" if running else "off")
        count_text = f"Кликов: {count}"
        if self._count_label.text() != count_text:
            self._count_label.setText(count_text)
        text = "Остановить" if running else "Запустить"
        desired_object = "Danger" if running else "Primary"
        if self._toggle_btn.text() != text:
            self._toggle_btn.setText(text)
        if self._toggle_btn.objectName() != desired_object:
            self._toggle_btn.setObjectName(desired_object)
            repolish(self._toggle_btn)

    def reload_from_config(self) -> None:
        self._load_settings()
        self.apply_hotkey()
        self._refresh_status()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._refresh_status()
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._refresh_timer.stop()
        super().hideEvent(event)

    def shutdown(self) -> None:
        self._capture_timer.stop()
        self._refresh_timer.stop()
        self._clicker.stop()
        self._sandbox_clicker.stop()
        self._hotkey.unregister()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self._sandbox.set_theme(self._theme)
