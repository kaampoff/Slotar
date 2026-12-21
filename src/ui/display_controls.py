"""Панель выбора разрешения, герцовки и своего режима экрана."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core import display_settings
from ui.widgets import hline


class DisplaySettingsPanel(QWidget):
    notify = Signal(str, str)
    applied = Signal(dict)

    def __init__(self, config: Any, parent: QWidget | None = None, compact: bool = False) -> None:
        super().__init__(parent)
        self.config = config
        self._compact = compact
        self._loading = False
        self._displays: list[dict[str, Any]] = []
        self.setObjectName("Transparent")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8 if compact else 10)

        self._current_label = QLabel("", self)
        self._current_label.setObjectName("Caption")
        self._current_label.setWordWrap(True)
        self._current_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._current_label.setStyleSheet("font-weight: 700;")
        layout.addWidget(self._current_label)

        monitor_row = QHBoxLayout()
        monitor_row.setSpacing(12)
        monitor_label = QLabel("Экран", self)
        monitor_label.setStyleSheet("font-weight: 600;")
        monitor_row.addWidget(monitor_label, 1)
        self._monitor_combo = QComboBox(self)
        self._monitor_combo.setMinimumWidth(250)
        self._monitor_combo.setToolTip("Выберите монитор, для которого меняется разрешение")
        self._monitor_combo.currentIndexChanged.connect(self._on_monitor_changed)
        monitor_row.addWidget(self._monitor_combo, 0, Qt.AlignVCenter)
        layout.addLayout(monitor_row)

        resolution_row = QHBoxLayout()
        resolution_row.setSpacing(12)
        resolution_label = QLabel("Разрешение", self)
        resolution_label.setStyleSheet("font-weight: 600;")
        resolution_row.addWidget(resolution_label, 1)
        self._res_combo = QComboBox(self)
        self._res_combo.setMinimumWidth(250)
        self._res_combo.setToolTip("Выберите разрешение; в списке отмечено фактическое текущее")
        self._res_combo.currentIndexChanged.connect(self._on_resolution_changed)
        resolution_row.addWidget(self._res_combo, 0, Qt.AlignVCenter)
        layout.addLayout(resolution_row)

        self._rate_row = QWidget(self)
        self._rate_row.setObjectName("Transparent")
        rate_row = QHBoxLayout(self._rate_row)
        rate_row.setContentsMargins(0, 0, 0, 0)
        rate_row.setSpacing(12)
        rate_label = QLabel("Частота обновления", self._rate_row)
        rate_label.setStyleSheet("font-weight: 600;")
        rate_row.addWidget(rate_label, 1)
        self._rate_combo = QComboBox(self._rate_row)
        self._rate_combo.setMinimumWidth(250)
        self._rate_combo.setToolTip("Частота обновления выбранного разрешения (герцовка)")
        rate_row.addWidget(self._rate_combo, 0, Qt.AlignVCenter)
        layout.addWidget(self._rate_row)

        self._custom_widget = QWidget(self)
        self._custom_widget.setObjectName("Transparent")
        custom_row = QHBoxLayout(self._custom_widget)
        custom_row.setContentsMargins(0, 0, 0, 0)
        custom_row.setSpacing(8)
        custom_label = QLabel("Своё разрешение", self._custom_widget)
        custom_label.setStyleSheet("font-weight: 600;")
        custom_row.addWidget(custom_label, 1)
        self._custom_w_spin = QSpinBox(self._custom_widget)
        self._custom_w_spin.setRange(640, 7680)
        self._custom_w_spin.setValue(1920)
        self._custom_w_spin.setToolTip("Ширина, пикселей")
        custom_row.addWidget(self._custom_w_spin)
        times = QLabel("×", self._custom_widget)
        custom_row.addWidget(times)
        self._custom_h_spin = QSpinBox(self._custom_widget)
        self._custom_h_spin.setRange(480, 4320)
        self._custom_h_spin.setValue(1080)
        self._custom_h_spin.setToolTip("Высота, пикселей")
        custom_row.addWidget(self._custom_h_spin)
        at = QLabel("@", self._custom_widget)
        custom_row.addWidget(at)
        self._custom_hz_spin = QSpinBox(self._custom_widget)
        self._custom_hz_spin.setRange(24, 360)
        self._custom_hz_spin.setValue(60)
        self._custom_hz_spin.setSuffix(" Гц")
        self._custom_hz_spin.setToolTip("Частота обновления, Гц")
        custom_row.addWidget(self._custom_hz_spin)
        self._custom_widget.setVisible(False)
        layout.addWidget(self._custom_widget)

        layout.addWidget(hline(self))

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self._status = QLabel("", self)
        self._status.setObjectName("Small")
        self._status.setWordWrap(True)
        footer.addWidget(self._status, 1)
        self._refresh_btn = QPushButton("Обновить", self)
        self._refresh_btn.setObjectName("Ghost")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.setToolTip("Перечитать доступные режимы экрана")
        self._refresh_btn.clicked.connect(self.reload_from_config)
        footer.addWidget(self._refresh_btn, 0, Qt.AlignVCenter)
        self._apply_btn = QPushButton("Применить", self)
        self._apply_btn.setObjectName("Primary")
        self._apply_btn.setCursor(Qt.PointingHandCursor)
        self._apply_btn.clicked.connect(self.apply_selected)
        footer.addWidget(self._apply_btn, 0, Qt.AlignVCenter)
        layout.addLayout(footer)

        self.reload_from_config()

    # ---------- данные ----------
    def _setting_int(self, key: str, default: int) -> int:
        try:
            return int(self.config.settings().get(key, default))
        except (TypeError, ValueError, AttributeError):
            return int(default)

    def _selected_device(self) -> str:
        data = self._monitor_combo.currentData()
        if data:
            return str(data)
        return display_settings.primary_device_name()

    def _current_mode(self, device: str) -> dict[str, int] | None:
        try:
            return display_settings.current_mode(device)
        except Exception:
            return None

    def reload_from_config(self) -> None:
        self._loading = True
        try:
            try:
                displays = display_settings.list_displays()
            except Exception:
                displays = []
            self._displays = displays
            previous = str(self._monitor_combo.currentData() or "")
            self._monitor_combo.blockSignals(True)
            self._monitor_combo.clear()
            for item in displays:
                title = str(item.get("name") or item.get("device") or "Экран")
                device_title = str(item.get("device") or "")
                current = item.get("current") or {}
                if current.get("width") and current.get("height"):
                    title += f" · {current.get('width')}×{current.get('height')}"
                    if current.get("refresh"):
                        title += f", {current.get('refresh')} Гц"
                if item.get("primary"):
                    title += " (основной)"
                self._monitor_combo.addItem(title, device_title)
            if not displays:
                self._monitor_combo.addItem("Экран не найден", "")
            select_index = self._monitor_combo.findData(previous) if previous else -1
            if select_index < 0:
                select_index = next((i for i, item in enumerate(displays) if item.get("primary")), 0) if displays else 0
            self._monitor_combo.setCurrentIndex(max(0, select_index))
            self._monitor_combo.blockSignals(False)
            custom_w = self._setting_int("display_custom_width", 0)
            custom_h = self._setting_int("display_custom_height", 0)
            custom_hz = self._setting_int("display_custom_refresh", 0)
            current = self._current_mode(self._selected_device()) or {}
            if custom_w >= 640:
                self._custom_w_spin.setValue(min(7680, custom_w))
            elif current.get("width"):
                self._custom_w_spin.setValue(int(current["width"]))
            if custom_h >= 480:
                self._custom_h_spin.setValue(min(4320, custom_h))
            elif current.get("height"):
                self._custom_h_spin.setValue(int(current["height"]))
            if custom_hz >= 24:
                self._custom_hz_spin.setValue(min(360, custom_hz))
            elif current.get("refresh"):
                self._custom_hz_spin.setValue(max(24, min(360, int(current["refresh"]))))
        finally:
            self._loading = False
        self._populate_resolutions(preserve=True)

    def refresh_from_config(self) -> None:
        self.reload_from_config()

    def _populate_resolutions(self, preserve: bool = True) -> None:
        device = self._selected_device()
        current = self._current_mode(device) or {}
        selected_res: tuple[int, int] | None = None
        if preserve:
            data = self._res_combo.currentData()
            if isinstance(data, (tuple, list)) and len(data) == 2:
                selected_res = (int(data[0]), int(data[1]))
        previous_loading = self._loading
        self._loading = True
        try:
            try:
                modes = display_settings.resolutions(device)
            except Exception:
                modes = []
            self._res_combo.blockSignals(True)
            self._res_combo.clear()
            current_pair = (int(current.get("width", 0)), int(current.get("height", 0)))
            all_pairs = list(modes)
            if current_pair[0] >= 640 and current_pair[1] >= 480 and current_pair not in all_pairs:
                all_pairs.append(current_pair)
            all_pairs.sort(key=lambda pair: (pair[0] * pair[1], pair[0]))
            for width, height in all_pairs:
                text = f"{width} × {height}"
                if current_pair == (width, height):
                    text += " · сейчас"
                self._res_combo.addItem(text, (width, height))
            self._res_combo.addItem("Своё разрешение…", None)
            target = selected_res or (current_pair if current_pair[0] >= 640 else None)
            index = -1
            if target is not None:
                for i in range(self._res_combo.count()):
                    if self._res_combo.itemData(i) == target:
                        index = i
                        break
            if index < 0 and all_pairs:
                index = 0
            self._res_combo.setCurrentIndex(max(0, index))
            self._res_combo.blockSignals(False)
        finally:
            self._loading = previous_loading
        self._on_resolution_changed()

    def _on_monitor_changed(self, *_args: Any) -> None:
        if self._loading:
            return
        self._populate_resolutions(preserve=False)
        self._update_status()

    def _on_resolution_changed(self, *_args: Any) -> None:
        if self._loading:
            return
        result = self._res_combo.currentData()
        if isinstance(result, (tuple, list)) and len(result) == 2:
            width, height = int(result[0]), int(result[1])
            self._custom_widget.setVisible(False)
            self._rate_row.setVisible(True)
            self._populate_rates(width, height)
        else:
            self._rate_row.setVisible(False)
            self._custom_widget.setVisible(True)
            current = self._current_mode(self._selected_device()) or {}
            if current.get("width"):
                self._custom_w_spin.setValue(max(640, min(7680, int(current["width"]))))
            if current.get("height"):
                self._custom_h_spin.setValue(max(480, min(4320, int(current["height"]))))
            if current.get("refresh"):
                self._custom_hz_spin.setValue(max(24, min(360, int(current["refresh"]))))
        self._update_status()

    def _populate_rates(self, width: int, height: int) -> None:
        device = self._selected_device()
        current = self._current_mode(device) or {}
        previous = self._rate_combo.currentData()
        loading = self._loading
        self._loading = True
        try:
            try:
                rates = display_settings.refresh_rates(width, height, device)
            except Exception:
                rates = list(display_settings.COMMON_REFRESH_RATES)
            current_rate = int(current.get("refresh", 60) or 60)
            if rates and current_rate not in rates and width == int(current.get("width", 0)) and height == int(current.get("height", 0)):
                rates = sorted(set(rates) | {current_rate})
            self._rate_combo.blockSignals(True)
            self._rate_combo.clear()
            is_current_resolution = width == int(current.get("width", 0)) and height == int(current.get("height", 0))
            for rate in rates:
                text = f"{rate} Гц"
                if is_current_resolution and rate == current_rate:
                    text += " · сейчас"
                self._rate_combo.addItem(text, int(rate))
            target = previous if isinstance(previous, int) else current_rate
            if target not in rates and rates:
                target = min(rates, key=lambda value: abs(int(value) - int(target or 60)))
            index = self._rate_combo.findData(int(target))
            self._rate_combo.setCurrentIndex(index if index >= 0 else 0)
            self._rate_combo.blockSignals(False)
        finally:
            self._loading = loading

    def _update_status(self) -> None:
        current = self._current_mode(self._selected_device())
        if current:
            text = f"Сейчас: {current.get('width')}×{current.get('height')}, {current.get('refresh')} Гц"
            self._current_label.setText(f"Текущее разрешение: {current.get('width')}×{current.get('height')} · {current.get('refresh')} Гц")
            self._status.setText(text)
        else:
            self._current_label.setText("Текущее разрешение: недоступно")
            self._status.setText("Режим экрана недоступен")

    # ---------- применение ----------
    def apply_selected(self) -> None:
        device = self._selected_device()
        result = self._res_combo.currentData()
        if isinstance(result, (tuple, list)) and len(result) == 2:
            width, height = int(result[0]), int(result[1])
            try:
                refresh = int(self._rate_combo.currentData() or 60)
            except (TypeError, ValueError):
                refresh = 60
            custom = False
        else:
            width = int(self._custom_w_spin.value())
            height = int(self._custom_h_spin.value())
            refresh = int(self._custom_hz_spin.value())
            custom = True
        try:
            ok, result_message = display_settings.apply_mode(width, height, refresh, device)
        except Exception as exc:
            ok, result_message = False, f"Ошибка смены режима: {exc}"
        if ok:
            actual = self._current_mode(device)
            if actual:
                message = f"{actual.get('width')}×{actual.get('height')}, {actual.get('refresh')} Гц"
            else:
                message = result_message
            if custom:
                try:
                    self.config.update_settings(
                        display_custom_width=width,
                        display_custom_height=height,
                        display_custom_refresh=refresh,
                    )
                except Exception:
                    pass
            self._status.setText(f"Применено: {message}")
            self.notify.emit(f"Экран: {message}", "success")
            self.applied.emit({"device": device, "width": width, "height": height, "refresh": refresh})
            self.reload_from_config()
        else:
            self._status.setText(result_message)
            self.notify.emit(f"Экран: {result_message}", "warning")
