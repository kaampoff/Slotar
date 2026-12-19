"""Страница «Автокликер»: настройка интервала, кнопки мыши, точки и запуск по горячей клавише."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor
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
from ui.theme_manager import repolish
from ui.widgets import Pill, hline


class AutoclickerPage(QWidget):
    notify = Signal(str, str)
    open_settings_requested = Signal()
    hotkey_triggered = Signal()

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._clicker = Autoclicker()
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
        self._refresh_timer.start()
        self.hotkey_triggered.connect(self._toggle_clicking)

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
                "«В позиции курсора» кликает там, где сейчас мышь. «По выбранной точке» — в заданных координатах.",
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

    def _start_capture(self) -> None:
        if self._clicker.running:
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
            self._hotkey_info.setText("Горячая клавиша не назначена — задайте её в настройках.")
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
        if self._clicker.running:
            self._stop_clicking()
            return
        interval = int(self._interval_spin.value())
        button = str(self._button_combo.currentData() or "left")
        mode = str(self._mode_combo.currentData() or "cursor")
        if mode == "point" and not self._point:
            self.notify.emit("Сначала выберите точку для кликов", "warning")
            return
        try:
            self._clicker.start(interval_ms=interval, button=button, mode=mode, point=self._point)
        except Exception as exc:
            self.notify.emit(f"Не удалось запустить автокликер: {exc}", "error")
            return
        self._refresh_status()

    def _stop_clicking(self) -> None:
        self._clicker.stop()
        self._refresh_status()

    def _refresh_status(self) -> None:
        running = self._clicker.running
        count = self._clicker.count
        signature = (running, count)
        if signature == self._last_status_signature:
            return
        self._last_status_signature = signature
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

    def shutdown(self) -> None:
        self._capture_timer.stop()
        self._refresh_timer.stop()
        self._clicker.stop()
        self._hotkey.unregister()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
