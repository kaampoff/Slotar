"""Встроенный саундпад Slotar: виртуальный кабель, два потока и глобальные бинды."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.autoclicker import GlobalHotkey, parse_hotkey
from core.logger import get_logger
from core.soundpad import AUDIO_EXTENSIONS, adjacent_sound_id, make_sound, normalize_sounds
from core.themes import resolve_colors
from core.vbcable import ensure_vbcable
from audio.gain_levels import (
    GAIN_DB_PRESETS,
    db_to_gain,
    format_db,
    nearest_db_preset,
    percent_to_db,
)
from ui.hotkey_capture import HotkeyCaptureButton
from ui.soundpad_settings import CONTROL_HOTKEY_ACTIONS


def _minimal_icon(kind: str, color: str = "#FFFFFF", size: int = 18) -> QIcon:
    """Рисует простые минималистичные иконки без эмодзи и шрифтовых символов."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    if kind == "play":
        painter.drawPolygon(QPolygonF([QPointF(5, 3), QPointF(15, 9), QPointF(5, 15)]))
    elif kind == "pause":
        painter.drawRoundedRect(QRectF(4, 4, 3.2, 10), 1.2, 1.2)
        painter.drawRoundedRect(QRectF(10.8, 4, 3.2, 10), 1.2, 1.2)
    elif kind == "prev":
        painter.drawRoundedRect(QRectF(4, 4, 2, 10), 1.0, 1.0)
        painter.drawPolygon(QPolygonF([QPointF(14, 4), QPointF(6.5, 9), QPointF(14, 14)]))
    elif kind == "next":
        painter.drawRoundedRect(QRectF(12, 4, 2, 10), 1.0, 1.0)
        painter.drawPolygon(QPolygonF([QPointF(4, 4), QPointF(11.5, 9), QPointF(4, 14)]))
    elif kind == "minus":
        painter.drawRoundedRect(QRectF(4, 7.5, 10, 2), 1.0, 1.0)
    elif kind == "plus":
        painter.drawRoundedRect(QRectF(4, 7.5, 10, 2), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(7.5, 4, 2, 10), 1.0, 1.0)
    elif kind == "gear":
        painter.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        center = size / 2.0
        painter.drawEllipse(QPointF(center, center), 4.6, 4.6)
        painter.drawEllipse(QPointF(center, center), 1.7, 1.7)
        for index in range(8):
            painter.save()
            painter.translate(center, center)
            painter.rotate(index * 45.0)
            painter.drawLine(QPointF(0, -5.4), QPointF(0, -7.4))
            painter.restore()
    painter.end()
    return QIcon(pixmap)


def _format_time(seconds: float) -> str:
    total = max(0, int(float(seconds or 0.0)))
    return f"{total // 60}:{total % 60:02d}"


class SeekSlider(QSlider):
    """Полоса перемотки как в YouTube: клик или перетаскивание сразу задают позицию."""

    seek_started = Signal()
    seek_finished = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Horizontal, parent)
        self.setRange(0, 1000)
        self.setSingleStep(10)
        self.setPageStep(100)
        self.setCursor(Qt.PointingHandCursor)

    def _set_from_x(self, x: float) -> None:
        width = max(1, self.width())
        ratio = min(1.0, max(0.0, float(x) / float(width)))
        self.setValue(int(round(ratio * 1000)))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.seek_started.emit()
            self._set_from_x(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self.isSliderDown():
            self._set_from_x(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self._set_from_x(event.position().x())
            self.setSliderDown(False)
            self.seek_finished.emit(float(self.value()) / 1000.0)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SoundCard(QFrame):
    play_requested = Signal(str)
    remove_requested = Signal(str)
    hotkey_changed = Signal(str, str)
    name_changed = Signal(str, str)

    def __init__(self, sound: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sound = dict(sound)
        self.setObjectName("SoundCard")
        self.setProperty("_qss_dynamic", True)
        self.setMinimumHeight(78)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 10, 12)
        layout.setSpacing(12)

        self._play_btn = QPushButton(self)
        self._play_btn.setObjectName("Primary")
        self._play_btn.setCursor(Qt.PointingHandCursor)
        self._play_btn.setFixedSize(42, 42)
        self._play_icon_color = "#FFFFFF"
        self._play_btn.setIconSize(QSize(18, 18))
        self._play_btn.setIcon(_minimal_icon("play", self._play_icon_color))
        self._play_btn.setToolTip("Воспроизвести звук")
        self._play_btn.clicked.connect(lambda: self.play_requested.emit(str(self.sound.get("id") or "")))
        layout.addWidget(self._play_btn, 0, Qt.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._name_edit = QLineEdit(str(self.sound.get("name") or "Звук"), self)
        self._name_edit.setMaxLength(64)
        self._name_edit.setFrame(False)
        self._name_edit.setMinimumWidth(100)
        self._name_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._name_edit.setToolTip("Нажмите, чтобы переименовать звук")
        self._name_edit.setStyleSheet(
            "QLineEdit { background: transparent; border: 1px solid transparent; border-radius: 6px; "
            "padding: 2px 4px; font-size: 14px; font-weight: 700; }"
            "QLineEdit:hover { border-color: rgba(255, 255, 255, 0.18); }"
            "QLineEdit:focus { border-color: rgba(255, 255, 255, 0.4); background: rgba(255, 255, 255, 0.05); }"
        )
        self._name_edit.editingFinished.connect(self._emit_name)
        path_text = str(self.sound.get("path") or "")
        path_label = QLabel(Path(path_text).name if path_text else "", self)
        path_label.setObjectName("Small")
        path_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        path_label.setMinimumWidth(40)
        path_label.setToolTip(path_text)
        text_col.addWidget(self._name_edit)
        text_col.addWidget(path_label)
        layout.addLayout(text_col, 1)

        hotkey_label = QLabel("Клавиша", self)
        hotkey_label.setObjectName("Small")
        layout.addWidget(hotkey_label, 0, Qt.AlignVCenter)
        self._hotkey_button = HotkeyCaptureButton(str(self.sound.get("hotkey") or ""), self)
        self._hotkey_button.setMaximumWidth(170)
        self._hotkey_button.setToolTip(
            "Нажмите и нажмите нужную клавишу для этого звука "
            "(Backspace — очистить, Esc — отмена)"
        )
        self._hotkey_button.hotkeyCaptured.connect(self._emit_hotkey)
        layout.addWidget(self._hotkey_button, 0, Qt.AlignVCenter)

        self._remove_btn = QPushButton("×", self)
        self._remove_btn.setObjectName("Ghost")
        self._remove_btn.setCursor(Qt.PointingHandCursor)
        self._remove_btn.setFixedSize(30, 30)
        self._remove_btn.setToolTip("Удалить звук")
        self._remove_btn.clicked.connect(lambda: self.remove_requested.emit(str(self.sound.get("id") or "")))
        layout.addWidget(self._remove_btn, 0, Qt.AlignVCenter)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        colors = resolve_colors(theme or {})
        color = colors.get("accent_text") or "#FFFFFF"
        if color == self._play_icon_color and not self._play_btn.icon().isNull():
            return
        self._play_icon_color = color
        self._play_btn.setIcon(_minimal_icon("play", color))

    def _emit_hotkey(self, text: str) -> None:
        self.hotkey_changed.emit(
            str(self.sound.get("id") or ""),
            str(text or "").strip(),
        )

    def _emit_name(self) -> None:
        clean = self._name_edit.text().strip()[:64]
        old = str(self.sound.get("name") or "").strip()
        if not clean:
            self._name_edit.setText(old)
            return
        if clean == old:
            return
        self.name_changed.emit(str(self.sound.get("id") or ""), clean)

    def set_name_text(self, name: str) -> None:
        self._name_edit.setText(str(name or ""))
        self.sound["name"] = str(name or "")

    def set_hotkey_text(self, text: str) -> None:
        self._hotkey_button.set_hotkey(str(text or ""))
        self.sound["hotkey"] = str(text or "")

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.play_requested.emit(str(self.sound.get("id") or ""))
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SoundpadPage(QWidget):
    notify = Signal(str, str)
    _hotkey_triggered = Signal(str)
    _control_hotkey_triggered = Signal(str)
    _driver_check_finished = Signal(bool, str)

    def __init__(
        self,
        config: Any,
        parent: QWidget | None = None,
        audio_service: Any = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self.logger = get_logger("soundpad")
        self._sounds: list[dict[str, str]] = []
        self._cards: list[SoundCard] = []
        self._current_id = ""
        self._paused = False
        self._seeking = False
        self._was_playing = False
        self._mic_devices: list[Any] = []
        self._hp_devices: list[Any] = []
        self._hotkeys: list[GlobalHotkey] = []
        self._control_hotkeys: dict[str, GlobalHotkey] = {}
        self._driver_check_running = False
        self._driver_checked = False
        self._pending_mic_enable = False
        self._shutdown_done = False
        self._theme: dict[str, Any] = {}
        self._colors: dict[str, str] = resolve_colors({})
        self._audio: Any = audio_service
        self._owns_audio = audio_service is None
        self._hotkey_triggered.connect(self.play_sound)
        self._control_hotkey_triggered.connect(self._on_control_hotkey)
        self._driver_check_finished.connect(self._on_driver_check_finished)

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
        layout = QVBoxLayout(host)
        layout.setContentsMargins(26, 20, 26, 28)
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Саундпад", host)
        title.setObjectName("H1")
        subtitle = QLabel(
            "Встроенный микшер: голос с микрофона и звуки саундпада идут в Discord, Telegram и игры.",
            host,
        )
        subtitle.setObjectName("Small")
        subtitle.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col, 1)

        self._help_btn = QPushButton("Как пользоваться", host)
        self._help_btn.setObjectName("Secondary")
        self._help_btn.setCursor(Qt.PointingHandCursor)
        self._help_btn.setToolTip("Пошаговая инструкция по установке и работе саундпада")
        self._help_btn.clicked.connect(self.open_help)
        header.addWidget(self._help_btn, 0, Qt.AlignBottom)

        self._settings_btn = QPushButton("Настройки", host)
        self._settings_btn.setObjectName("Secondary")
        self._settings_btn.setCursor(Qt.PointingHandCursor)
        self._settings_btn.setIcon(_minimal_icon("gear"))
        self._settings_btn.setIconSize(QSize(16, 16))
        self._settings_btn.setToolTip("Настройки саундпада и горячие клавиши")
        self._settings_btn.clicked.connect(self.open_settings)
        header.addWidget(self._settings_btn, 0, Qt.AlignBottom)

        self._stop_btn = QPushButton("Остановить всё", host)
        self._stop_btn.setObjectName("Secondary")
        self._stop_btn.setCursor(Qt.PointingHandCursor)
        self._stop_btn.clicked.connect(self.stop_all)
        header.addWidget(self._stop_btn, 0, Qt.AlignBottom)

        add_btn = QPushButton("Добавить звук", host)
        add_btn.setObjectName("Primary")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self._on_add)
        header.addWidget(add_btn, 0, Qt.AlignBottom)
        layout.addLayout(header)

        control_card = QFrame(host)
        control_card.setObjectName("CardFlat")
        control_card.setProperty("_qss_dynamic", True)
        control_layout = QVBoxLayout(control_card)
        control_layout.setContentsMargins(16, 12, 16, 14)
        control_layout.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)
        self._mic_switch = QPushButton("Саундпад в микрофон", control_card)
        self._mic_switch.setObjectName("Primary")
        self._mic_switch.setCheckable(True)
        self._mic_switch.setCursor(Qt.PointingHandCursor)
        self._mic_switch.toggled.connect(self._on_mic_switch_toggled)
        top_row.addWidget(self._mic_switch, 0, Qt.AlignVCenter)
        self._routing_status_label = QLabel("Статус: выключено", control_card)
        self._routing_status_label.setStyleSheet("font-weight: 600;")
        top_row.addWidget(self._routing_status_label, 1, Qt.AlignVCenter)
        self._driver_status_label = QLabel("Проверка драйвера…", control_card)
        self._driver_status_label.setObjectName("Small")
        self._driver_status_label.setWordWrap(True)
        top_row.addWidget(self._driver_status_label, 1, Qt.AlignVCenter)
        self._to_mic_btn = QPushButton("Микрофон", control_card)
        self._to_mic_btn.setObjectName("Chip")
        self._to_mic_btn.setCheckable(True)
        self._to_mic_btn.setCursor(Qt.PointingHandCursor)
        self._to_mic_btn.setToolTip(
            "Отправлять звуки саундпада в микрофон (работает при включённом переключателе "
            "«Саундпад в микрофон»)"
        )
        self._to_mic_btn.toggled.connect(self._on_to_mic_toggled)
        top_row.addWidget(self._to_mic_btn, 0, Qt.AlignVCenter)
        self._to_hp_btn = QPushButton("Наушники", control_card)
        self._to_hp_btn.setObjectName("Chip")
        self._to_hp_btn.setCheckable(True)
        self._to_hp_btn.setCursor(Qt.PointingHandCursor)
        self._to_hp_btn.setToolTip("Слышать звуки саундпада в наушниках")
        self._to_hp_btn.toggled.connect(self._on_to_hp_toggled)
        top_row.addWidget(self._to_hp_btn, 0, Qt.AlignVCenter)
        refresh_btn = QPushButton("Обновить", control_card)
        refresh_btn.setObjectName("Ghost")
        refresh_btn.setCursor(Qt.PointingHandCursor)
        refresh_btn.clicked.connect(self.refresh_devices)
        top_row.addWidget(refresh_btn, 0, Qt.AlignVCenter)
        control_layout.addLayout(top_row)

        devices_row = QHBoxLayout()
        devices_row.setSpacing(12)
        mic_label = QLabel("Физический микрофон", control_card)
        mic_label.setObjectName("Small")
        devices_row.addWidget(mic_label, 0, Qt.AlignVCenter)
        self._mic_device_combo = QComboBox(control_card)
        self._mic_device_combo.setMinimumWidth(240)
        self._mic_device_combo.currentIndexChanged.connect(self._on_mic_device_changed)
        devices_row.addWidget(self._mic_device_combo, 1)
        hp_label = QLabel("Наушники (куда слышу я)", control_card)
        hp_label.setObjectName("Small")
        devices_row.addWidget(hp_label, 0, Qt.AlignVCenter)
        self._headphone_device_combo = QComboBox(control_card)
        self._headphone_device_combo.setMinimumWidth(240)
        self._headphone_device_combo.currentIndexChanged.connect(self._on_headphone_device_changed)
        self._hp_device_combo = self._headphone_device_combo
        devices_row.addWidget(self._headphone_device_combo, 1)
        control_layout.addLayout(devices_row)

        volumes_row = QHBoxLayout()
        volumes_row.setSpacing(10)
        mic_vol_label = QLabel("Звук в микрофон", control_card)
        mic_vol_label.setObjectName("Small")
        volumes_row.addWidget(mic_vol_label, 0, Qt.AlignVCenter)
        self._mic_volume_combo = QComboBox(control_card)
        self._mic_volume_combo.setMinimumWidth(120)
        self._mic_volume_combo.setToolTip("Громкость звука саундпада в микрофоне (готовые значения в дБ)")
        for db in GAIN_DB_PRESETS:
            self._mic_volume_combo.addItem(format_db(db), db)
        self._mic_volume_combo.currentIndexChanged.connect(self._on_mic_volume_changed)
        volumes_row.addWidget(self._mic_volume_combo, 0, Qt.AlignVCenter)
        volumes_row.addSpacing(14)
        self_vol_label = QLabel("Громкость для себя", control_card)
        self_vol_label.setObjectName("Small")
        volumes_row.addWidget(self_vol_label, 0, Qt.AlignVCenter)
        self._self_volume_combo = QComboBox(control_card)
        self._self_volume_combo.setMinimumWidth(120)
        self._self_volume_combo.setToolTip("Громкость звука в наушниках (готовые значения в дБ)")
        for db in GAIN_DB_PRESETS:
            self._self_volume_combo.addItem(format_db(db), db)
        self._self_volume_combo.currentIndexChanged.connect(self._on_self_volume_changed)
        volumes_row.addWidget(self._self_volume_combo, 0, Qt.AlignVCenter)
        volumes_row.addStretch(1)
        control_layout.addLayout(volumes_row)

        volume_hint = QLabel(
            "Громкость выбирается готовыми значениями в дБ: 0 дБ — исходный уровень, "
            "отрицательные значения тише, положительные — громче. Если звук искажается, "
            "проверьте Discord: отключите шумоподавление, эхоподавление и автоматическую "
            "регулировку усиления, а слушайте себя кнопкой «Наушники» в Slotar, а не через "
            "«Проверку микрофона».",
            control_card,
        )
        volume_hint.setObjectName("Small")
        volume_hint.setWordWrap(True)
        control_layout.addWidget(volume_hint)

        self._status_label = QLabel("", control_card)
        self._status_label.setObjectName("Small")
        self._status_label.setWordWrap(True)
        control_layout.addWidget(self._status_label)
        layout.addWidget(control_card)

        media_bar = QFrame(host)
        media_bar.setObjectName("CardFlat")
        media_bar.setProperty("_qss_dynamic", True)
        media_layout = QVBoxLayout(media_bar)
        media_layout.setContentsMargins(18, 12, 18, 12)
        media_layout.setSpacing(10)

        title_row = QHBoxLayout()
        title_row.addStretch(1)
        self._media_title = QLabel("Ничего не воспроизводится", media_bar)
        self._media_title.setAlignment(Qt.AlignCenter)
        self._media_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        title_row.addWidget(self._media_title)
        title_row.addStretch(1)
        media_layout.addLayout(title_row)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        self._media_position_label = QLabel("0:00", media_bar)
        self._media_position_label.setObjectName("Small")
        self._media_position_label.setMinimumWidth(38)
        self._media_position_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        seek_row.addWidget(self._media_position_label)
        self._media_seek_slider = SeekSlider(media_bar)
        self._media_seek_slider.setToolTip("Потяните или нажмите, чтобы перейти к нужному месту звука")
        self._media_seek_slider.setEnabled(False)
        self._media_seek_slider.seek_started.connect(self._on_seek_started)
        self._media_seek_slider.seek_finished.connect(self._on_seek_finished)
        seek_row.addWidget(self._media_seek_slider, 1)
        self._media_duration_label = QLabel("0:00", media_bar)
        self._media_duration_label.setObjectName("Small")
        self._media_duration_label.setMinimumWidth(38)
        self._media_duration_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        seek_row.addWidget(self._media_duration_label)
        media_layout.addLayout(seek_row)

        controls_row = QGridLayout()
        controls_row.setContentsMargins(0, 0, 0, 0)
        controls_row.setHorizontalSpacing(12)
        controls_row.setColumnStretch(0, 1)
        controls_row.setColumnStretch(2, 1)

        self._media_self_slider = QSlider(Qt.Horizontal, media_bar)
        self._media_self_slider.setRange(0, len(GAIN_DB_PRESETS) - 1)
        self._media_self_slider.setSingleStep(1)
        self._media_self_slider.setPageStep(3)
        self._media_self_slider.setFixedWidth(170)
        self._media_self_slider.setCursor(Qt.PointingHandCursor)
        self._media_self_slider.setToolTip("Громкость звука в наушниках (для себя)")
        self._media_self_slider.setValue(GAIN_DB_PRESETS.index(0))
        self._media_self_slider.valueChanged.connect(self._on_media_self_slider_changed)
        controls_row.addWidget(self._media_self_slider, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)

        transport_row = QHBoxLayout()
        transport_row.setContentsMargins(0, 0, 0, 0)
        transport_row.setSpacing(8)
        self._media_prev_btn = QPushButton(media_bar)
        self._media_prev_btn.setObjectName("Secondary")
        self._media_prev_btn.setCursor(Qt.PointingHandCursor)
        self._media_prev_btn.setFixedSize(38, 38)
        self._media_prev_btn.setIcon(_minimal_icon("prev"))
        self._media_prev_btn.setIconSize(QSize(16, 16))
        self._media_prev_btn.setToolTip("Предыдущий звук")
        self._media_prev_btn.clicked.connect(self._play_previous)
        transport_row.addWidget(self._media_prev_btn)
        self._media_pause_btn = QPushButton(media_bar)
        self._media_pause_btn.setObjectName("Primary")
        self._media_pause_btn.setCursor(Qt.PointingHandCursor)
        self._media_pause_btn.setFixedSize(42, 42)
        self._media_pause_btn.setIcon(_minimal_icon("pause"))
        self._media_pause_btn.setIconSize(QSize(18, 18))
        self._media_pause_btn.setToolTip("Пауза")
        self._media_pause_btn.clicked.connect(self._toggle_pause)
        transport_row.addWidget(self._media_pause_btn)
        self._media_next_btn = QPushButton(media_bar)
        self._media_next_btn.setObjectName("Secondary")
        self._media_next_btn.setCursor(Qt.PointingHandCursor)
        self._media_next_btn.setFixedSize(38, 38)
        self._media_next_btn.setIcon(_minimal_icon("next"))
        self._media_next_btn.setIconSize(QSize(16, 16))
        self._media_next_btn.setToolTip("Следующий звук")
        self._media_next_btn.clicked.connect(self._play_next)
        transport_row.addWidget(self._media_next_btn)
        controls_row.addLayout(transport_row, 0, 1, Qt.AlignCenter)

        volume_row = QHBoxLayout()
        volume_row.setContentsMargins(0, 0, 0, 0)
        volume_row.setSpacing(8)
        self._media_volume_down_btn = QPushButton(media_bar)
        self._media_volume_down_btn.setObjectName("Secondary")
        self._media_volume_down_btn.setCursor(Qt.PointingHandCursor)
        self._media_volume_down_btn.setFixedSize(38, 38)
        self._media_volume_down_btn.setIcon(_minimal_icon("minus"))
        self._media_volume_down_btn.setIconSize(QSize(16, 16))
        self._media_volume_down_btn.setToolTip("Тише")
        self._media_volume_down_btn.clicked.connect(lambda: self._step_volume(-1))
        volume_row.addWidget(self._media_volume_down_btn)
        self._media_volume_label = QLabel("0 дБ", media_bar)
        self._media_volume_label.setObjectName("Small")
        self._media_volume_label.setMinimumWidth(58)
        self._media_volume_label.setAlignment(Qt.AlignCenter)
        volume_row.addWidget(self._media_volume_label)
        self._media_volume_up_btn = QPushButton(media_bar)
        self._media_volume_up_btn.setObjectName("Secondary")
        self._media_volume_up_btn.setCursor(Qt.PointingHandCursor)
        self._media_volume_up_btn.setFixedSize(38, 38)
        self._media_volume_up_btn.setIcon(_minimal_icon("plus"))
        self._media_volume_up_btn.setIconSize(QSize(16, 16))
        self._media_volume_up_btn.setToolTip("Громче")
        self._media_volume_up_btn.clicked.connect(lambda: self._step_volume(1))
        volume_row.addWidget(self._media_volume_up_btn)
        controls_row.addLayout(volume_row, 0, 2, Qt.AlignRight | Qt.AlignVCenter)
        media_layout.addLayout(controls_row)
        layout.addWidget(media_bar)

        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        layout.addLayout(self._grid)

        self._empty = QFrame(host)
        self._empty.setObjectName("EmptyState")
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.setContentsMargins(22, 26, 22, 26)
        empty_layout.setSpacing(8)
        empty_title = QLabel("Звуков пока нет", self._empty)
        empty_title.setStyleSheet("font-size: 15px; font-weight: 700;")
        empty_hint = QLabel(
            "Нажмите «Добавить звук» и выберите MP3, WAV или OGG. Файл автоматически "
            "конвертируется в 48 кГц стерео, а для каждого звука можно назначить горячую клавишу.",
            self._empty,
        )
        empty_hint.setObjectName("Small")
        empty_hint.setWordWrap(True)
        empty_layout.addWidget(empty_title)
        empty_layout.addWidget(empty_hint)
        layout.addWidget(self._empty)
        layout.addStretch(1)

        self._media_timer = QTimer(self)
        self._media_timer.setInterval(100)
        self._media_timer.timeout.connect(self._update_media_progress)

        self._load_preferences()
        self.reload_from_config()
        if self._audio is not None:
            self.refresh_devices()
            self._refresh_driver_status()
        else:
            self._mic_device_combo.addItem("Саундпад загрузится при открытии")
            self._headphone_device_combo.addItem("Саундпад загрузится при открытии")
            self._driver_status_label.setText("Саундпад загрузится при открытии раздела")

    def _ensure_audio(self) -> Any:
        if self._audio is None and self._owns_audio:
            try:
                from audio.soundpad_service import SoundpadAudioService

                self._audio = SoundpadAudioService(logger=self.logger)
                self._audio_error = ""
            except Exception as exc:
                self._audio = None
                self._audio_error = str(exc)
        return self._audio

    def _init_audio_on_open(self) -> None:
        if self._shutdown_done:
            return
        self._ensure_audio()
        if self._audio is None:
            self._driver_status_label.setText(f"Ошибка аудиодвижка: {getattr(self, '_audio_error', 'недоступен')}")
            return
        self._load_preferences()
        settings = self.config.settings()
        self._sounds = normalize_sounds(settings.get("soundpad"))
        try:
            self._audio.sync_sounds(self._sounds)
        except Exception:
            pass
        self.refresh_devices()
        self._refresh_driver_status()
        if not self._driver_checked:
            self._check_driver_and_install()

    def ensure_audio_ready(self) -> None:
        self._init_audio_on_open()

    def _log(self, level: str, message: str, *args: Any) -> None:
        try:
            getattr(self.logger, level)(message, *args)
        except Exception:
            pass

    @staticmethod
    def _select_db_combo(combo: QComboBox, db: int) -> None:
        value = nearest_db_preset(db)
        index = combo.findData(value)
        if index < 0:
            index = 0
        combo.blockSignals(True)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def _load_preferences(self) -> None:
        settings = self.config.settings()
        updates: dict[str, Any] = {}
        raw_mic_db = settings.get("soundpad_mic_db")
        raw_self_db = settings.get("soundpad_self_db")
        if raw_mic_db is None:
            mic_db = nearest_db_preset(percent_to_db(settings.get("soundpad_mic_volume", 100) or 0))
            updates["soundpad_mic_db"] = mic_db
        else:
            mic_db = nearest_db_preset(raw_mic_db)
            if mic_db != raw_mic_db:
                updates["soundpad_mic_db"] = mic_db
        if raw_self_db is None:
            self_db = nearest_db_preset(percent_to_db(settings.get("soundpad_self_volume", 80) or 0))
            updates["soundpad_self_db"] = self_db
        else:
            self_db = nearest_db_preset(raw_self_db)
            if self_db != raw_self_db:
                updates["soundpad_self_db"] = self_db
        if updates:
            try:
                self.config.update_settings(**updates)
            except Exception:
                pass
        self._select_db_combo(self._mic_volume_combo, mic_db)
        self._select_db_combo(self._self_volume_combo, self_db)
        self._sync_media_self_slider(self_db)
        to_mic = bool(settings.get("soundpad_to_mic", True))
        to_hp = bool(settings.get("soundpad_to_headphones", True))
        for button, value in ((self._to_mic_btn, to_mic), (self._to_hp_btn, to_hp)):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        if hasattr(self, "_media_volume_label"):
            self._media_volume_label.setText(format_db(self_db))
        if self._audio is not None:
            try:
                self._audio.set_mic_volume(db_to_gain(mic_db))
                self._audio.set_self_volume(db_to_gain(self_db))
                self._audio.set_sound_to_mic(to_mic)
                self._audio.set_sound_to_headphones(to_hp)
            except Exception:
                pass

    def reload_from_config(self) -> None:
        settings = self.config.settings()
        self._sounds = normalize_sounds(settings.get("soundpad"))
        if self._audio is not None:
            try:
                self._audio.sync_sounds(self._sounds)
            except Exception:
                pass
        self._load_preferences()
        self._rebuild_cards()
        self._apply_hotkeys()
        self._apply_control_hotkeys()
        if self._audio is not None:
            self._select_saved_devices()

    def _save(self) -> None:
        self.config.update_settings(soundpad=[dict(s) for s in self._sounds])

    def _clear_cards(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._cards.clear()

    def _rebuild_cards(self) -> None:
        self._clear_cards()
        for index, sound in enumerate(self._sounds):
            card = SoundCard(sound, self)
            card.apply_theme(self._theme)
            card.play_requested.connect(self.play_sound)
            card.remove_requested.connect(self.remove_sound)
            card.hotkey_changed.connect(self.set_sound_hotkey)
            card.name_changed.connect(self.rename_sound)
            self._grid.addWidget(card, index // 2, index % 2)
            self._cards.append(card)
        self._empty.setVisible(not self._sounds)
        self._update_media_bar()

    def _on_add(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in AUDIO_EXTENSIONS)
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Добавить звуки в саундпад",
            "",
            f"Аудиофайлы ({patterns});;Все файлы (*.*)",
        )
        if not files:
            return
        added = 0
        existing = {str(item.get("path") or "").lower() for item in self._sounds}
        for path in files:
            if str(path).lower() in existing:
                continue
            sound = make_sound(path)
            if self._audio is not None:
                try:
                    self._audio.preload_sound(sound["id"], path)
                except Exception as exc:
                    self.notify.emit(f"Не удалось загрузить звук {Path(path).name}: {exc}", "warning")
                    continue
            self._sounds.append(sound)
            existing.add(str(path).lower())
            added += 1
        if added:
            self._save()
            self._rebuild_cards()
            self._apply_hotkeys()
            self.notify.emit(f"Добавлено звуков: {added}", "success")

    def rename_sound(self, sound_id: str, name: str) -> None:
        target = next((item for item in self._sounds if str(item.get("id") or "") == sound_id), None)
        if target is None:
            return
        old = str(target.get("name") or "").strip()
        clean = str(name or "").strip()[:64] or old
        if clean != old:
            target["name"] = clean
            self._save()
            if sound_id == self._current_id:
                self._update_media_bar()
        for card in self._cards:
            if str(card.sound.get("id") or "") == sound_id:
                card.set_name_text(clean)
                break

    def remove_sound(self, sound_id: str) -> None:
        if sound_id == self._current_id:
            self.stop_all()
        before = len(self._sounds)
        self._sounds = [s for s in self._sounds if str(s.get("id") or "") != sound_id]
        if len(self._sounds) != before:
            if self._audio is not None:
                try:
                    self._audio.remove_sound(sound_id)
                except Exception:
                    pass
            self._save()
            self._rebuild_cards()
            self._apply_hotkeys()

    def set_sound_hotkey(self, sound_id: str, text: str) -> None:
        clean = str(text or "").strip()
        if clean:
            try:
                parse_hotkey(clean)
            except ValueError as exc:
                self.notify.emit(f"Некорректная горячая клавиша: {exc}", "warning")
                self._reset_card_hotkey(sound_id)
                return
            duplicate = any(
                str(item.get("id") or "") != sound_id
                and str(item.get("hotkey") or "").strip().lower() == clean.lower()
                for item in self._sounds
            )
            if duplicate:
                self.notify.emit("Эта горячая клавиша уже назначена другому звуку", "warning")
                self._reset_card_hotkey(sound_id)
                return
            control = self.config.settings().get("soundpad_control_hotkeys")
            if isinstance(control, dict) and any(
                str(value or "").strip().lower() == clean.lower() for value in control.values()
            ):
                self.notify.emit("Эта горячая клавиша уже назначена действию саундпада", "warning")
                self._reset_card_hotkey(sound_id)
                return
        for sound in self._sounds:
            if str(sound.get("id") or "") == sound_id:
                if clean:
                    sound["hotkey"] = clean
                else:
                    sound.pop("hotkey", None)
                break
        self._save()
        self._apply_hotkeys()
        self._reset_card_hotkey(sound_id)

    def _reset_card_hotkey(self, sound_id: str) -> None:
        sound = next((item for item in self._sounds if str(item.get("id") or "") == sound_id), None)
        if sound is None:
            return
        for card in self._cards:
            if str(card.sound.get("id") or "") == sound_id:
                card.set_hotkey_text(str(sound.get("hotkey") or ""))
                return

    def _apply_hotkeys(self) -> None:
        for hotkey in self._hotkeys:
            try:
                hotkey.unregister()
            except Exception:
                pass
        self._hotkeys.clear()
        errors: list[str] = []
        for sound in self._sounds:
            binding = str(sound.get("hotkey") or "").strip()
            if not binding:
                continue
            sound_id = str(sound.get("id") or "")
            hotkey = GlobalHotkey()
            ok, error = hotkey.register(
                binding, lambda sid=sound_id: self._hotkey_triggered.emit(sid)
            )
            if ok:
                self._hotkeys.append(hotkey)
            else:
                errors.append(f"{sound.get('name') or binding}: {error}")
        if errors:
            self.notify.emit("Не удалось назначить клавиши: " + "; ".join(errors[:3]), "warning")

    def control_hotkey_value(self, action: str) -> str:
        bindings = self.config.settings().get("soundpad_control_hotkeys")
        if isinstance(bindings, dict):
            return str(bindings.get(action) or "").strip()
        return ""

    def control_hotkey_values(self) -> dict[str, str]:
        bindings = self.config.settings().get("soundpad_control_hotkeys")
        if not isinstance(bindings, dict):
            return {}
        return {str(key): str(value or "").strip() for key, value in bindings.items() if str(value or "").strip()}

    def set_control_hotkey(self, action: str, text: str) -> str:
        known = {key for key, _label in CONTROL_HOTKEY_ACTIONS}
        if action not in known:
            return ""
        current = self.control_hotkey_values()
        old = current.get(action, "")
        clean = str(text or "").strip()[:64]
        if not clean:
            if action in current:
                current.pop(action, None)
                try:
                    self.config.update_settings(soundpad_control_hotkeys=current)
                except Exception:
                    pass
                self._apply_control_hotkeys()
            return ""
        try:
            parse_hotkey(clean)
        except ValueError as exc:
            self.notify.emit(f"Некорректная горячая клавиша: {exc}", "warning")
            return old
        for other_action, binding in current.items():
            if other_action != action and binding.lower() == clean.lower():
                self.notify.emit("Эта горячая клавиша уже назначена другому действию", "warning")
                return old
        for sound in self._sounds:
            if str(sound.get("hotkey") or "").strip().lower() == clean.lower():
                self.notify.emit(
                    f"Эта горячая клавиша уже назначена звуку «{sound.get('name') or 'Звук'}»",
                    "warning",
                )
                return old
        current[action] = clean
        try:
            self.config.update_settings(soundpad_control_hotkeys=current)
        except Exception:
            pass
        self._apply_control_hotkeys()
        return clean

    def _apply_control_hotkeys(self) -> None:
        for hotkey in self._control_hotkeys.values():
            try:
                hotkey.unregister()
            except Exception:
                pass
        self._control_hotkeys.clear()
        bindings = self.control_hotkey_values()
        errors: list[str] = []
        labels = dict(CONTROL_HOTKEY_ACTIONS)
        for action, _label in CONTROL_HOTKEY_ACTIONS:
            binding = bindings.get(action, "")
            if not binding:
                continue
            hotkey = GlobalHotkey()
            ok, error = hotkey.register(
                binding, lambda act=action: self._control_hotkey_triggered.emit(act)
            )
            if ok:
                self._control_hotkeys[action] = hotkey
            else:
                errors.append(f"{labels.get(action, action)} ({binding}): {error}")
        if errors:
            self.notify.emit("Не удалось назначить клавиши: " + "; ".join(errors[:3]), "warning")

    def _on_control_hotkey(self, action: str) -> None:
        self._ensure_audio()
        if action == "play":
            target_id = self._current_id
            if not target_id or not any(str(s.get("id") or "") == target_id for s in self._sounds):
                target_id = str(self._sounds[0].get("id") or "") if self._sounds else ""
            if target_id:
                self.play_sound(target_id)
        elif action == "pause":
            if not self._active_sound_id():
                fallback = self._sound_order_id() or (
                    str(self._sounds[0].get("id") or "") if self._sounds else ""
                )
                if fallback and any(str(item.get("id") or "") == fallback for item in self._sounds):
                    self._current_id = fallback
            self._toggle_pause()
        elif action == "stop":
            self.stop_all()
        elif action == "prev":
            self._play_previous()
        elif action == "next":
            self._play_next()

    def _create_settings_dialog(self) -> Any:
        from ui.soundpad_settings import SoundpadSettingsDialog

        return SoundpadSettingsDialog(self, parent=self)

    def open_settings(self) -> None:
        dialog = self._create_settings_dialog()
        dialog.exec()

    def _create_help_dialog(self) -> Any:
        from ui.soundpad_help import SoundpadHelpDialog

        return SoundpadHelpDialog(parent=self)

    def open_help(self) -> None:
        dialog = self._create_help_dialog()
        dialog.exec()

    def _selected_device(self, devices: list[Any], combo: QComboBox) -> Any:
        index = combo.currentIndex()
        if 0 <= index < len(devices):
            return devices[index]
        return None

    def _selected_mic_device(self) -> Any:
        return self._selected_device(self._mic_devices, self._mic_device_combo)

    def _selected_headphone_device(self) -> Any:
        return self._selected_device(self._hp_devices, self._headphone_device_combo)

    def refresh_devices(self) -> None:
        if self._audio is None:
            self._ensure_audio()
        if self._audio is None:
            self._mic_device_combo.clear()
            self._mic_device_combo.addItem("Аудиодвижок недоступен")
            self._headphone_device_combo.clear()
            self._headphone_device_combo.addItem("Аудиодвижок недоступен")
            self._status_label.setText(f"Ошибка аудиодвижка: {getattr(self, '_audio_error', 'недоступен')}")
            return
        settings = self.config.settings()
        saved_mic = str(settings.get("soundpad_mic_device") or "")
        saved_hp = str(settings.get("soundpad_headphone_device") or "")
        try:
            self._mic_devices = list(self._audio.list_microphones())
        except Exception as exc:
            self._mic_devices = []
            self._log("warning", "Не удалось получить список микрофонов: %s", exc)
        try:
            self._hp_devices = list(self._audio.list_headphones())
        except Exception as exc:
            self._hp_devices = []
            self._log("warning", "Не удалось получить список наушников: %s", exc)
        self._fill_device_combo(self._mic_device_combo, self._mic_devices, saved_mic, "Микрофоны не найдены")
        self._fill_device_combo(
            self._headphone_device_combo,
            self._hp_devices,
            saved_hp,
            "Устройства прослушивания не найдены",
        )
        self._apply_selected_devices()
        self._refresh_driver_status()

    @staticmethod
    def _fill_device_combo(combo: QComboBox, devices: list[Any], saved_name: str, empty_text: str) -> None:
        combo.blockSignals(True)
        combo.clear()
        if not devices:
            combo.addItem(empty_text)
            combo.setEnabled(False)
            combo.blockSignals(False)
            return
        selected = 0
        for index, device in enumerate(devices):
            combo.addItem(str(getattr(device, "name", "") or "Устройство"))
            if saved_name and str(getattr(device, "name", "") or "") == saved_name:
                selected = index
        if not saved_name:
            for index, device in enumerate(devices):
                if bool(getattr(device, "is_default", False)):
                    selected = index
                    break
        combo.setCurrentIndex(selected)
        combo.setEnabled(True)
        combo.blockSignals(False)

    def _apply_selected_devices(self) -> None:
        if self._audio is None:
            return
        try:
            self._audio.set_microphone_device(self._selected_mic_device())
            self._audio.set_headphone_device(self._selected_headphone_device())
        except Exception as exc:
            self._log("warning", "Не удалось применить выбранные устройства: %s", exc)

    def _select_saved_devices(self) -> None:
        settings = self.config.settings()
        saved_mic = str(settings.get("soundpad_mic_device") or "")
        saved_hp = str(settings.get("soundpad_headphone_device") or "")
        if saved_mic:
            index = self._mic_device_combo.findText(saved_mic)
            if index >= 0:
                self._mic_device_combo.blockSignals(True)
                self._mic_device_combo.setCurrentIndex(index)
                self._mic_device_combo.blockSignals(False)
        if saved_hp:
            index = self._headphone_device_combo.findText(saved_hp)
            if index >= 0:
                self._headphone_device_combo.blockSignals(True)
                self._headphone_device_combo.setCurrentIndex(index)
                self._headphone_device_combo.blockSignals(False)
        self._apply_selected_devices()

    def _on_mic_device_changed(self, *_: Any) -> None:
        device = self._selected_mic_device()
        if device is not None:
            try:
                self.config.update_settings(soundpad_mic_device=str(getattr(device, "name", "") or ""))
            except Exception:
                pass
            if self._audio is not None:
                try:
                    self._audio.set_microphone_device(device)
                except Exception as exc:
                    self.notify.emit(f"Ошибка выбора микрофона: {exc}", "error")

    def _on_headphone_device_changed(self, *_: Any) -> None:
        device = self._selected_headphone_device()
        if device is not None:
            try:
                self.config.update_settings(
                    soundpad_headphone_device=str(getattr(device, "name", "") or "")
                )
            except Exception:
                pass
            if self._audio is not None:
                try:
                    self._audio.set_headphone_device(device)
                except Exception as exc:
                    self.notify.emit(f"Ошибка выбора наушников: {exc}", "error")

    def set_microphone_device_index(self, index: int) -> None:
        if 0 <= int(index) < self._mic_device_combo.count():
            self._mic_device_combo.setCurrentIndex(int(index))

    def set_headphone_device_index(self, index: int) -> None:
        if 0 <= int(index) < self._headphone_device_combo.count():
            self._headphone_device_combo.setCurrentIndex(int(index))

    def current_mic_db(self) -> int:
        value = self._mic_volume_combo.currentData()
        return int(value) if value is not None else 0

    def current_self_db(self) -> int:
        value = self._self_volume_combo.currentData()
        return int(value) if value is not None else 0

    def set_mic_db(self, db: int) -> None:
        self._select_db_combo(self._mic_volume_combo, db)
        self._on_mic_volume_changed(self._mic_volume_combo.currentIndex())

    def set_self_db(self, db: int) -> None:
        self._select_db_combo(self._self_volume_combo, db)
        self._on_self_volume_changed(self._self_volume_combo.currentIndex())

    def _on_to_mic_toggled(self, checked: bool) -> None:
        if self._audio is not None:
            try:
                self._audio.set_sound_to_mic(bool(checked))
            except Exception:
                pass
        try:
            self.config.update_settings(soundpad_to_mic=bool(checked))
        except Exception:
            pass

    def _on_to_hp_toggled(self, checked: bool) -> None:
        if self._audio is not None:
            try:
                self._audio.set_sound_to_headphones(bool(checked))
            except Exception:
                pass
        try:
            self.config.update_settings(soundpad_to_headphones=bool(checked))
        except Exception:
            pass

    def _on_mic_volume_changed(self, index: int = -1) -> None:
        value = self._mic_volume_combo.itemData(index) if index >= 0 else None
        if value is None:
            value = self.current_mic_db()
        db = nearest_db_preset(value)
        if self._audio is not None:
            try:
                self._audio.set_mic_volume(db_to_gain(db))
            except Exception:
                pass
        try:
            self.config.update_settings(soundpad_mic_db=db)
        except Exception:
            pass

    def _on_self_volume_changed(self, index: int = -1) -> None:
        value = self._self_volume_combo.itemData(index) if index >= 0 else None
        if value is None:
            value = self.current_self_db()
        db = nearest_db_preset(value)
        if hasattr(self, "_media_volume_label"):
            self._media_volume_label.setText(format_db(db))
        self._sync_media_self_slider(db)
        if self._audio is not None:
            try:
                self._audio.set_self_volume(db_to_gain(db))
            except Exception:
                pass
        try:
            self.config.update_settings(soundpad_self_db=db)
        except Exception:
            pass

    def _sync_media_self_slider(self, db: int) -> None:
        slider = getattr(self, "_media_self_slider", None)
        if slider is None:
            return
        preset = nearest_db_preset(db)
        try:
            index = GAIN_DB_PRESETS.index(preset)
        except ValueError:
            index = GAIN_DB_PRESETS.index(0)
        if slider.value() == index:
            return
        slider.blockSignals(True)
        slider.setValue(index)
        slider.blockSignals(False)

    def _on_media_self_slider_changed(self, index: int) -> None:
        if not 0 <= int(index) < len(GAIN_DB_PRESETS):
            return
        self.set_self_db(GAIN_DB_PRESETS[int(index)])

    def _primary_icon_color(self) -> str:
        return str(self._colors.get("accent_text") or "#FFFFFF")

    def _refresh_control_icons(self) -> None:
        color = str(self._colors.get("text") or "#FFFFFF")
        if hasattr(self, "_settings_btn"):
            self._settings_btn.setIcon(_minimal_icon("gear", color))
        if hasattr(self, "_media_prev_btn"):
            self._media_prev_btn.setIcon(_minimal_icon("prev", color))
        if hasattr(self, "_media_next_btn"):
            self._media_next_btn.setIcon(_minimal_icon("next", color))
        if hasattr(self, "_media_volume_down_btn"):
            self._media_volume_down_btn.setIcon(_minimal_icon("minus", color))
        if hasattr(self, "_media_volume_up_btn"):
            self._media_volume_up_btn.setIcon(_minimal_icon("plus", color))

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self._colors = resolve_colors(self._theme)
        self._refresh_control_icons()
        if hasattr(self, "_media_title"):
            self._update_media_bar()
        for card in self._cards:
            try:
                card.apply_theme(self._theme)
            except Exception:
                pass

    def _is_audio_playing(self) -> bool:
        if self._audio is None:
            return False
        try:
            return bool(self._audio.is_playing)
        except Exception:
            return False

    def _is_audio_paused(self) -> bool:
        if self._audio is None:
            return False
        try:
            return bool(self._audio.is_paused)
        except Exception:
            return False

    def _active_sound_id(self) -> str:
        if not self._current_id:
            return ""
        if any(str(item.get("id") or "") == self._current_id for item in self._sounds):
            return self._current_id
        return ""

    def _update_media_bar(self) -> None:
        if not hasattr(self, "_media_title"):
            return
        sound = next(
            (item for item in self._sounds if str(item.get("id") or "") == self._current_id),
            None,
        )
        if self._current_id and sound is None:
            self._current_id = ""
            self._paused = False
        playing = self._is_audio_playing()
        paused = bool(self._paused or self._is_audio_paused())
        if sound is None or not self._current_id:
            title = "Ничего не воспроизводится"
        else:
            name = str(sound.get("name") or "Звук")
            if playing:
                title = f"Сейчас: {name}"
            elif paused:
                title = f"Пауза: {name}"
            else:
                title = f"Выбран: {name}"
        self._media_title.setText(title)
        has_sounds = bool(self._sounds)
        active = bool(self._current_id and has_sounds)
        self._media_prev_btn.setEnabled(has_sounds)
        self._media_next_btn.setEnabled(has_sounds)
        self._media_pause_btn.setEnabled(active)
        if active and not playing:
            icon_kind, tooltip = ("play", "Продолжить") if paused else ("play", "Воспроизвести заново")
        else:
            icon_kind, tooltip = ("pause", "Пауза")
        if active:
            pause_color = self._primary_icon_color()
        else:
            pause_color = str(self._colors.get("text_dim") or "#8e8e98")
        self._media_pause_btn.setIcon(_minimal_icon(icon_kind, pause_color))
        self._media_pause_btn.setToolTip(tooltip)
        self._media_volume_label.setText(format_db(self.current_self_db()))
        self._sync_media_self_slider(self.current_self_db())
        if hasattr(self, "_media_seek_slider"):
            self._media_seek_slider.setEnabled(bool(self._current_id and self._audio is not None))

    def _toggle_pause(self) -> None:
        target_id = self._active_sound_id()
        if not target_id or self._audio is None:
            return
        try:
            playing = self._is_audio_playing()
            paused = self._is_audio_paused()
        except Exception:
            playing = False
            paused = False
        if not playing and not paused:
            self.play_sound(target_id)
            return
        try:
            self._paused = bool(self._audio.toggle_pause())
        except Exception as exc:
            self._paused = False
            self.notify.emit(f"Не удалось поставить паузу: {exc}", "warning")
        self._update_media_bar()
        self._update_media_progress()

    def _sound_order_id(self) -> str:
        if self._current_id:
            return self._current_id
        try:
            active = self._audio.active_sound_id() if self._audio is not None else ""
        except Exception:
            active = ""
        return str(active or "")

    def _play_previous(self) -> None:
        sound_id = adjacent_sound_id(self._sounds, self._sound_order_id(), -1)
        if sound_id:
            self.play_sound(sound_id)

    def _play_next(self) -> None:
        sound_id = adjacent_sound_id(self._sounds, self._sound_order_id(), 1)
        if sound_id:
            self.play_sound(sound_id)

    def _step_volume(self, direction: int) -> None:
        current = nearest_db_preset(self.current_self_db())
        try:
            index = GAIN_DB_PRESETS.index(current)
        except ValueError:
            index = GAIN_DB_PRESETS.index(0)
        target_index = max(0, min(len(GAIN_DB_PRESETS) - 1, index + int(direction)))
        self.set_self_db(GAIN_DB_PRESETS[target_index])

    def _on_seek_started(self) -> None:
        self._seeking = True

    def _on_seek_finished(self, ratio: float) -> None:
        self._seeking = False
        if self._audio is None or not self._current_id:
            self._update_media_progress()
            return
        try:
            self._audio.seek_ratio(float(ratio))
        except Exception as exc:
            self.notify.emit(f"Не удалось перемотать звук: {exc}", "warning")
        self._update_media_progress()

    def _update_media_progress(self) -> None:
        if not hasattr(self, "_media_seek_slider"):
            return
        if not self._current_id or self._audio is None:
            self._media_seek_slider.blockSignals(True)
            self._media_seek_slider.setValue(0)
            self._media_seek_slider.blockSignals(False)
            self._media_position_label.setText("0:00")
            self._media_duration_label.setText("0:00")
            self._was_playing = False
            return
        duration = 0.0
        position = 0.0
        try:
            duration = float(getattr(self._audio, "duration_seconds", 0.0) or 0.0)
            position = float(getattr(self._audio, "position_seconds", 0.0) or 0.0)
        except Exception:
            pass
        duration = max(0.0, duration)
        position = max(0.0, min(position, duration)) if duration > 0.0 else 0.0
        if not self._seeking:
            ratio = (position / duration) if duration > 0.0 else 0.0
            self._media_seek_slider.blockSignals(True)
            self._media_seek_slider.setValue(int(max(0, min(1000, round(ratio * 1000)))))
            self._media_seek_slider.blockSignals(False)
            self._media_position_label.setText(_format_time(position))
        self._media_duration_label.setText(_format_time(duration))
        playing = self._is_audio_playing()
        if self._was_playing and not playing and not self._paused:
            self._update_media_bar()
        self._was_playing = playing

    def _refresh_driver_status(self) -> None:
        if not hasattr(self, "_driver_status_label"):
            return
        if self._audio is None:
            self._driver_status_label.setText("Драйвер недоступен")
            self._status_label.setText(f"Ошибка: {getattr(self, '_audio_error', 'аудиодвижок недоступен')}")
            return
        try:
            status = self._audio.cable_status()
        except Exception as exc:
            self._driver_status_label.setText("Драйвер: ошибка проверки")
            self._status_label.setText(f"Не удалось проверить драйвер VB-Cable: {exc}")
            return
        if status.driver_ready:
            self._driver_status_label.setText("Драйвер готов: CABLE Input и CABLE Output найдены")
        elif status.input_present:
            self._driver_status_label.setText("Драйвер не готов: не найден CABLE Output")
        elif status.output_present:
            self._driver_status_label.setText("Драйвер не готов: не найден CABLE Input")
        else:
            self._driver_status_label.setText("Драйвер не установлен: нужен VB-Audio Virtual Cable")
        self._routing_status_label.setText(
            "Статус: активно" if self._audio.microphone_enabled else "Статус: выключено"
        )

    def _check_driver_and_install(self) -> None:
        if self._driver_check_running or self._audio is None:
            return
        try:
            if self._audio.cable_status().driver_ready:
                self._driver_checked = True
                self._refresh_driver_status()
                return
        except Exception:
            pass
        self._driver_checked = True
        self._driver_check_running = True
        self._driver_status_label.setText("Устанавливаем виртуальный аудиокабель VB-Audio…")
        self._status_label.setText("Тихая установка драйвера VB-Cable из встроенной папки…")

        def worker() -> None:
            try:
                ok = ensure_vbcable(install=True, logger=self.logger)
            except Exception:
                ok = False
            self._driver_check_finished.emit(bool(ok), "")

        threading.Thread(target=worker, name="slotar-vbcable-install", daemon=True).start()

    def _on_driver_check_finished(self, ok: bool, _message: str) -> None:
        self._driver_check_running = False
        if self._audio is not None:
            try:
                self._audio.refresh_devices()
            except Exception:
                pass
        self.refresh_devices()
        if ok:
            self.notify.emit("Виртуальный аудиокабель VB-Cable готов", "success")
            if self._pending_mic_enable:
                self._pending_mic_enable = False
                self._set_switch_checked(True)
                self._set_microphone_enabled(True)
        else:
            self.notify.emit(
                "Не удалось автоматически установить VB-Cable. Переустановите Slotar или драйвер VB-Cable.",
                "error",
            )
        self._refresh_driver_status()

    def _set_switch_checked(self, checked: bool) -> None:
        self._mic_switch.blockSignals(True)
        self._mic_switch.setChecked(checked)
        self._mic_switch.blockSignals(False)

    def _on_mic_switch_toggled(self, checked: bool) -> None:
        if checked:
            self._set_microphone_enabled(True)
        else:
            self._set_microphone_enabled(False)

    def _set_microphone_enabled(self, enabled: bool) -> None:
        if enabled:
            self._ensure_audio()
        if self._audio is None:
            if enabled:
                self._set_switch_checked(False)
                self.notify.emit("Аудиодвижок саундпада недоступен", "error")
            return
        if enabled:
            try:
                status = self._audio.cable_status()
            except Exception as exc:
                self._set_switch_checked(False)
                self.notify.emit(f"Ошибка проверки VB-Cable: {exc}", "error")
                return
            if not status.driver_ready:
                self._pending_mic_enable = True
                self._set_switch_checked(False)
                self._check_driver_and_install()
                return
            try:
                self._apply_selected_devices()
                self._audio.set_microphone_enabled(True)
            except Exception as exc:
                self._set_switch_checked(False)
                self.notify.emit(f"Не удалось включить саундпад в микрофон: {exc}", "error")
                self._refresh_driver_status()
                return
            self._routing_status_label.setText("Статус: активно")
            self.notify.emit("Саундпад транслируется в микрофон", "success")
        else:
            try:
                self._audio.set_microphone_enabled(False)
            except Exception as exc:
                self.notify.emit(f"Не удалось вернуть исходный микрофон: {exc}", "warning")
            self._routing_status_label.setText("Статус: выключено")

    def play_sound(self, sound_id: str) -> None:
        sound = next((s for s in self._sounds if str(s.get("id") or "") == sound_id), None)
        if sound is None:
            return
        path_text = str(sound.get("path") or "")
        path = Path(path_text)
        if not path.is_file():
            self.notify.emit(f"Файл звука не найден: {path.name}", "warning")
            return
        if self._ensure_audio() is None:
            self.notify.emit("Аудиодвижок саундпада недоступен", "error")
            return
        try:
            self._apply_selected_devices()
            self._audio.play_sound(sound_id, path_text)
            self._current_id = sound_id
            self._paused = False
            self._seeking = False
            self._was_playing = False
            self._update_media_bar()
            self._update_media_progress()
        except Exception as exc:
            self.notify.emit(f"Не удалось воспроизвести звук: {exc}", "warning")

    def stop_all(self) -> None:
        if self._audio is not None:
            try:
                self._audio.stop_all()
            except Exception:
                pass
        self._current_id = ""
        self._paused = False
        self._seeking = False
        self._was_playing = False
        self._update_media_bar()
        self._update_media_progress()

    def _check_driver_on_open(self) -> None:
        if self._audio is not None and not self._driver_checked:
            self._check_driver_and_install()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._init_audio_on_open()
        if not self._media_timer.isActive():
            self._media_timer.start()
        self._update_media_bar()
        self._update_media_progress()

    def hideEvent(self, event) -> None:  # noqa: N802
        if hasattr(self, "_media_timer"):
            self._media_timer.stop()
        super().hideEvent(event)

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._pending_mic_enable = False
        if hasattr(self, "_media_timer"):
            self._media_timer.stop()
        for hotkey in self._hotkeys:
            try:
                hotkey.unregister()
            except Exception:
                pass
        self._hotkeys.clear()
        for hotkey in self._control_hotkeys.values():
            try:
                hotkey.unregister()
            except Exception:
                pass
        self._control_hotkeys.clear()
        self._paused = False
        self._current_id = ""
        self._set_switch_checked(False)
        self._routing_status_label.setText("Статус: выключено")
        if self._audio is not None:
            try:
                self._audio.shutdown()
            except Exception:
                pass
        self._update_media_bar()
        self._update_media_progress()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self.shutdown()
        super().closeEvent(event)
