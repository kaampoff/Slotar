"""Саундпад внутри раздела «Приложения»: плитки звуков и воспроизведение в один клик."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.equalizer_apo import EqualizerApoError, EqualizerApoManager
from core.soundpad import (
    AUDIO_EXTENSIONS,
    adjacent_sound_id,
    make_sound,
    normalize_sounds,
)
from ui.widgets import confirm

try:
    from audio.soundpad_pcm import SoundpadPcmWriter
except Exception:
    SoundpadPcmWriter = None  # type: ignore[assignment]

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

    _HAS_MULTIMEDIA = True
except Exception:
    QAudioOutput = None  # type: ignore[assignment]
    QMediaDevices = None  # type: ignore[assignment]
    QMediaPlayer = None  # type: ignore[assignment]
    _HAS_MULTIMEDIA = False


class SoundCard(QFrame):
    play_requested = Signal(str)
    remove_requested = Signal(str)

    def __init__(self, sound: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sound = dict(sound)
        self.setObjectName("SoundCard")
        self.setProperty("_qss_dynamic", True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(78)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 10, 12)
        layout.setSpacing(12)

        self._play_btn = QPushButton("▶", self)
        self._play_btn.setObjectName("Primary")
        self._play_btn.setCursor(Qt.PointingHandCursor)
        self._play_btn.setFixedSize(42, 42)
        self._play_btn.setToolTip("Воспроизвести звук")
        self._play_btn.clicked.connect(lambda: self.play_requested.emit(str(self.sound.get("id") or "")))
        layout.addWidget(self._play_btn, 0, Qt.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        name = QLabel(str(self.sound.get("name") or "Звук"), self)
        name.setStyleSheet("font-size: 14px; font-weight: 700;")
        path_text = str(self.sound.get("path") or "")
        path_label = QLabel(Path(path_text).name if path_text else "", self)
        path_label.setObjectName("Small")
        path_label.setToolTip(path_text)
        text_col.addWidget(name)
        text_col.addWidget(path_label)
        layout.addLayout(text_col, 1)

        remove_btn = QPushButton("×", self)
        remove_btn.setObjectName("Ghost")
        remove_btn.setCursor(Qt.PointingHandCursor)
        remove_btn.setFixedSize(30, 30)
        remove_btn.setToolTip("Удалить звук")
        remove_btn.clicked.connect(lambda: self.remove_requested.emit(str(self.sound.get("id") or "")))
        layout.addWidget(remove_btn, 0, Qt.AlignVCenter)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.play_requested.emit(str(self.sound.get("id") or ""))
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SoundpadPage(QWidget):
    notify = Signal(str, str)
    _apo_action_finished = Signal(bool, str, bool)
    _apo_diag_finished = Signal(bool, str)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._sounds: list[dict[str, str]] = []
        self._cards: list[SoundCard] = []
        self._current_id = ""
        self._paused = False
        self._player: Any = None
        self._audio_output: Any = None
        self._pcm_writer: Any = None
        self._apo_running = False
        self._apo_devices: list[Any] = []
        try:
            self._apo_manager: Any = EqualizerApoManager()
        except Exception:
            self._apo_manager = None
        self._apo_action_finished.connect(self._on_apo_action_finished)
        self._apo_diag_finished.connect(self._on_apo_diag_finished)
        self._apo_diag_running = False
        self._ensure_pcm_writer()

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
        subtitle = QLabel("Звуки для быстрого запуска: нажмите на карточку, чтобы воспроизвести.", host)
        subtitle.setObjectName("Small")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col, 1)

        self._stop_btn = QPushButton("Остановить", host)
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

        volume_card = QFrame(host)
        volume_card.setObjectName("CardFlat")
        volume_card.setProperty("_qss_dynamic", True)
        volume_layout = QHBoxLayout(volume_card)
        volume_layout.setContentsMargins(16, 10, 16, 10)
        volume_layout.setSpacing(14)
        volume_title = QLabel("Громкость", volume_card)
        volume_title.setStyleSheet("font-weight: 600;")
        volume_layout.addWidget(volume_title, 1)
        self._volume_slider = QSlider(Qt.Horizontal, volume_card)
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setValue(80)
        self._volume_slider.setMinimumWidth(220)
        self._volume_slider.valueChanged.connect(self._on_volume_changed)
        volume_layout.addWidget(self._volume_slider, 0, Qt.AlignVCenter)
        self._volume_label = QLabel("80%", volume_card)
        self._volume_label.setObjectName("Small")
        self._volume_label.setMinimumWidth(44)
        self._volume_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        volume_layout.addWidget(self._volume_label)
        layout.addWidget(volume_card)

        apo_card = QFrame(host)
        apo_card.setObjectName("CardFlat")
        apo_card.setProperty("_qss_dynamic", True)
        apo_layout = QVBoxLayout(apo_card)
        apo_layout.setContentsMargins(16, 12, 16, 14)
        apo_layout.setSpacing(8)
        apo_title = QLabel("Саундпад в физический микрофон (EqualizerAPO)", apo_card)
        apo_title.setStyleSheet("font-weight: 600;")
        apo_layout.addWidget(apo_title)
        apo_hint = QLabel(
            "Один раз настройте EqualizerAPO для выбранного микрофона: голос с физического микрофона "
            "и звуки саундпада пойдут в Discord и игры без смены микрофона и без дополнительных драйверов.",
            apo_card,
        )
        apo_hint.setObjectName("Small")
        apo_hint.setWordWrap(True)
        apo_layout.addWidget(apo_hint)
        apo_row = QHBoxLayout()
        apo_row.setSpacing(10)
        apo_device_label = QLabel("Микрофон", apo_card)
        apo_device_label.setObjectName("Small")
        apo_row.addWidget(apo_device_label, 0, Qt.AlignVCenter)
        self._apo_device_combo = QComboBox(apo_card)
        self._apo_device_combo.setMinimumWidth(260)
        self._apo_device_combo.currentIndexChanged.connect(self._on_apo_device_changed)
        apo_row.addWidget(self._apo_device_combo, 1)
        apo_refresh_btn = QPushButton("Обновить", apo_card)
        apo_refresh_btn.setObjectName("Ghost")
        apo_refresh_btn.setCursor(Qt.PointingHandCursor)
        apo_refresh_btn.clicked.connect(self._reload_apo_devices)
        apo_row.addWidget(apo_refresh_btn, 0)
        apo_layout.addLayout(apo_row)
        self._apo_status_label = QLabel("", apo_card)
        self._apo_status_label.setObjectName("Small")
        self._apo_status_label.setWordWrap(True)
        apo_layout.addWidget(self._apo_status_label)
        apo_buttons = QHBoxLayout()
        apo_buttons.setSpacing(8)
        apo_buttons.addStretch(1)
        self._apo_check_btn = QPushButton("Проверить настройку", apo_card)
        self._apo_check_btn.setObjectName("Secondary")
        self._apo_check_btn.setCursor(Qt.PointingHandCursor)
        self._apo_check_btn.clicked.connect(self._check_soundpad_microphone)
        apo_buttons.addWidget(self._apo_check_btn)
        self._apo_reapply_btn = QPushButton("Переприменить настройку", apo_card)
        self._apo_reapply_btn.setObjectName("Secondary")
        self._apo_reapply_btn.setCursor(Qt.PointingHandCursor)
        self._apo_reapply_btn.clicked.connect(self._reapply_soundpad_microphone)
        apo_buttons.addWidget(self._apo_reapply_btn)
        self._apo_diag_btn = QPushButton("Собрать диагностику", apo_card)
        self._apo_diag_btn.setObjectName("Secondary")
        self._apo_diag_btn.setCursor(Qt.PointingHandCursor)
        self._apo_diag_btn.clicked.connect(self._collect_soundpad_diagnostics)
        apo_buttons.addWidget(self._apo_diag_btn)
        apo_layout.addLayout(apo_buttons)
        apo_buttons_main = QHBoxLayout()
        apo_buttons_main.setSpacing(8)
        apo_buttons_main.addStretch(1)
        self._apo_configure_btn = QPushButton("Настроить саундпад в микрофон", apo_card)
        self._apo_configure_btn.setObjectName("Primary")
        self._apo_configure_btn.setCursor(Qt.PointingHandCursor)
        self._apo_configure_btn.clicked.connect(self._configure_soundpad_microphone)
        apo_buttons_main.addWidget(self._apo_configure_btn)
        self._apo_disconnect_btn = QPushButton("Отключить саундпад из микрофона", apo_card)
        self._apo_disconnect_btn.setObjectName("Secondary")
        self._apo_disconnect_btn.setCursor(Qt.PointingHandCursor)
        self._apo_disconnect_btn.clicked.connect(self._disconnect_soundpad_microphone)
        apo_buttons_main.addWidget(self._apo_disconnect_btn)
        apo_layout.addLayout(apo_buttons_main)
        layout.addWidget(apo_card)

        media_bar = QFrame(host)
        media_bar.setObjectName("CardFlat")
        media_bar.setProperty("_qss_dynamic", True)
        media_layout = QHBoxLayout(media_bar)
        media_layout.setContentsMargins(16, 10, 16, 10)
        media_layout.setSpacing(8)
        self._media_title = QLabel("Ничего не воспроизводится", media_bar)
        self._media_title.setObjectName("Small")
        media_layout.addWidget(self._media_title, 1)
        self._media_prev_btn = QPushButton("⏮", media_bar)
        self._media_prev_btn.setObjectName("Secondary")
        self._media_prev_btn.setCursor(Qt.PointingHandCursor)
        self._media_prev_btn.setFixedSize(38, 38)
        self._media_prev_btn.setToolTip("Предыдущий звук")
        self._media_prev_btn.clicked.connect(self._play_previous)
        media_layout.addWidget(self._media_prev_btn)
        self._media_pause_btn = QPushButton("⏸", media_bar)
        self._media_pause_btn.setObjectName("Primary")
        self._media_pause_btn.setCursor(Qt.PointingHandCursor)
        self._media_pause_btn.setFixedSize(42, 42)
        self._media_pause_btn.setToolTip("Пауза")
        self._media_pause_btn.clicked.connect(self._toggle_pause)
        media_layout.addWidget(self._media_pause_btn)
        self._media_next_btn = QPushButton("⏭", media_bar)
        self._media_next_btn.setObjectName("Secondary")
        self._media_next_btn.setCursor(Qt.PointingHandCursor)
        self._media_next_btn.setFixedSize(38, 38)
        self._media_next_btn.setToolTip("Следующий звук")
        self._media_next_btn.clicked.connect(self._play_next)
        media_layout.addWidget(self._media_next_btn)
        media_layout.addSpacing(10)
        self._media_volume_down_btn = QPushButton("−", media_bar)
        self._media_volume_down_btn.setObjectName("Secondary")
        self._media_volume_down_btn.setCursor(Qt.PointingHandCursor)
        self._media_volume_down_btn.setFixedSize(38, 38)
        self._media_volume_down_btn.setToolTip("Тише")
        self._media_volume_down_btn.clicked.connect(lambda: self._adjust_volume(-5))
        media_layout.addWidget(self._media_volume_down_btn)
        self._media_volume_label = QLabel("80%", media_bar)
        self._media_volume_label.setObjectName("Small")
        self._media_volume_label.setMinimumWidth(40)
        self._media_volume_label.setAlignment(Qt.AlignCenter)
        media_layout.addWidget(self._media_volume_label)
        self._media_volume_up_btn = QPushButton("+", media_bar)
        self._media_volume_up_btn.setObjectName("Secondary")
        self._media_volume_up_btn.setCursor(Qt.PointingHandCursor)
        self._media_volume_up_btn.setFixedSize(38, 38)
        self._media_volume_up_btn.setToolTip("Громче")
        self._media_volume_up_btn.clicked.connect(lambda: self._adjust_volume(5))
        media_layout.addWidget(self._media_volume_up_btn)
        layout.addWidget(media_bar)
        self._reload_apo_devices()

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
            "Нажмите «Добавить звук» и выберите WAV, MP3 или OGG файл. Он появится здесь как кнопка для быстрого запуска.",
            self._empty,
        )
        empty_hint.setObjectName("Small")
        empty_hint.setWordWrap(True)
        empty_layout.addWidget(empty_title)
        empty_layout.addWidget(empty_hint)
        layout.addWidget(self._empty)
        layout.addStretch(1)

        self.reload_from_config()

    def reload_from_config(self) -> None:
        settings = self.config.settings()
        self._sounds = normalize_sounds(settings.get("soundpad"))
        self._rebuild_cards()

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
            card.play_requested.connect(self.play_sound)
            card.remove_requested.connect(self.remove_sound)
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
            self._sounds.append(make_sound(path))
            existing.add(str(path).lower())
            added += 1
        if added:
            self._save()
            self._rebuild_cards()
            self.notify.emit(f"Добавлено звуков: {added}", "success")

    def remove_sound(self, sound_id: str) -> None:
        if sound_id == self._current_id:
            self.stop_all()
        before = len(self._sounds)
        self._sounds = [s for s in self._sounds if str(s.get("id") or "") != sound_id]
        if len(self._sounds) != before:
            self._save()
            self._rebuild_cards()

    def _selected_apo_device(self) -> Any:
        index = self._apo_device_combo.currentIndex()
        if 0 <= index < len(self._apo_devices):
            return self._apo_devices[index]
        return None

    def _reload_apo_devices(self) -> None:
        previous_guid = ""
        device = self._selected_apo_device()
        if device is not None:
            previous_guid = str(getattr(device, "endpoint_id", "") or "")
        if not previous_guid:
            try:
                previous_guid = str(self.config.settings().get("soundpad_apo_guid") or "")
            except Exception:
                previous_guid = ""
        self._apo_devices = []
        self._apo_device_combo.blockSignals(True)
        self._apo_device_combo.clear()
        if self._apo_manager is None:
            self._apo_device_combo.addItem("EqualizerAPO недоступен")
            self._apo_device_combo.setEnabled(False)
            self._apo_device_combo.blockSignals(False)
            self._refresh_apo_status("Ошибка: модуль EqualizerAPO недоступен")
            return
        try:
            devices = list(self._apo_manager.list_devices())
        except Exception as exc:
            self._apo_devices = []
            self._apo_device_combo.addItem("Микрофоны не найдены")
            self._apo_device_combo.setEnabled(False)
            self._apo_device_combo.blockSignals(False)
            self._refresh_apo_status(f"Ошибка: {exc}")
            return
        self._apo_devices = devices
        if not devices:
            self._apo_device_combo.addItem("Физические микрофоны не найдены")
            self._apo_device_combo.setEnabled(False)
            self._apo_device_combo.blockSignals(False)
            self._refresh_apo_status()
            return
        selected_index = 0
        for index, item in enumerate(devices):
            self._apo_device_combo.addItem(item.display_name, item.endpoint_id)
            if previous_guid and str(item.endpoint_id).upper() == previous_guid.upper():
                selected_index = index
        self._apo_device_combo.setCurrentIndex(selected_index)
        self._apo_device_combo.setEnabled(True)
        self._apo_device_combo.blockSignals(False)
        self._refresh_apo_status()

    def _on_apo_device_changed(self, *_: Any) -> None:
        device = self._selected_apo_device()
        if device is not None:
            try:
                self.config.update_settings(soundpad_apo_guid=str(device.endpoint_id))
            except Exception:
                pass
        self._refresh_apo_status()

    def _refresh_apo_status(self, override: str | None = None) -> None:
        if not hasattr(self, "_apo_status_label"):
            return
        if override is not None:
            self._apo_status_label.setText(override)
            return
        if self._apo_manager is None:
            self._apo_status_label.setText("Ошибка: модуль EqualizerAPO недоступен")
            return
        device = self._selected_apo_device()
        guid = str(getattr(device, "endpoint_id", "") or "") if device is not None else ""
        name = str(getattr(device, "display_name", "") or "") if device is not None else ""
        try:
            status = self._apo_manager.status(guid, name)
        except Exception as exc:
            self._apo_status_label.setText(f"Ошибка: {exc}")
            return
        self._apo_status_label.setText(status.message)

    def _set_apo_busy(self, busy: bool, status_text: str = "") -> None:
        self._apo_running = busy
        for button in (
            self._apo_check_btn,
            self._apo_reapply_btn,
            self._apo_diag_btn,
            self._apo_configure_btn,
            self._apo_disconnect_btn,
        ):
            button.setEnabled(not busy and not getattr(self, "_apo_diag_running", False))
        if status_text:
            self._apo_status_label.setText(status_text)

    def _check_soundpad_microphone(self) -> None:
        if self._apo_manager is None:
            self._refresh_apo_status("Ошибка: модуль EqualizerAPO недоступен")
            return
        device = self._selected_apo_device()
        if device is None:
            self._refresh_apo_status("Ошибка: выберите физический микрофон")
            self.notify.emit("Выберите физический микрофон из списка", "warning")
            return
        try:
            report = self._apo_manager.check_setup(
                str(getattr(device, "endpoint_id", "") or ""),
                str(getattr(device, "display_name", "") or ""),
            )
            lines = ["Проверка настройки:"]
            lines.extend(report.as_lines())
            self._apo_status_label.setText("\n".join(lines))
            if report.ok:
                self.notify.emit("Проверка настройки: всё OK", "success")
            else:
                self.notify.emit("Проверка настройки: есть ошибки", "warning")
        except Exception as exc:
            text = f"Ошибка: {exc}"
            self._apo_status_label.setText(text)
            self.notify.emit(text, "error")

    def _reapply_soundpad_microphone(self) -> None:
        if self._apo_running or self._apo_manager is None:
            return
        device = self._selected_apo_device()
        if device is None:
            self._refresh_apo_status("Ошибка: выберите физический микрофон")
            self.notify.emit("Выберите физический микрофон из списка", "warning")
            return
        manager = self._apo_manager
        self._set_apo_busy(True, "Повторное применение настройки...")

        def worker() -> None:
            try:
                result = manager.reapply(device)
                message = str(getattr(result, "message", "") or "Готово")
                self._apo_action_finished.emit(
                    True, message, bool(getattr(result, "reboot_required", False))
                )
            except Exception as exc:
                self._apo_action_finished.emit(False, str(exc), False)

        threading.Thread(target=worker, name="slotar-apo-reapply", daemon=True).start()

    def _collect_soundpad_diagnostics(self) -> None:
        if self._apo_diag_running or self._apo_manager is None:
            return
        device = self._selected_apo_device()
        guid = str(getattr(device, "endpoint_id", "") or "") if device is not None else ""
        name = str(getattr(device, "display_name", "") or "") if device is not None else ""
        manager = self._apo_manager
        self._apo_diag_running = True
        self._apo_diag_btn.setEnabled(False)
        self._apo_status_label.setText("Сбор диагностики...")

        def worker() -> None:
            try:
                archive = manager.collect_diagnostics(guid, name)
                self._apo_diag_finished.emit(True, str(archive))
            except Exception as exc:
                self._apo_diag_finished.emit(False, str(exc))

        threading.Thread(target=worker, name="slotar-apo-diagnostics", daemon=True).start()

    def _on_apo_diag_finished(self, ok: bool, message: str) -> None:
        self._apo_diag_running = False
        self._apo_diag_btn.setEnabled(True)
        if ok:
            self._apo_status_label.setText(f"Диагностика сохранена: {message}")
            self.notify.emit(f"Диагностика сохранена: {message}", "success")
            try:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(message).parent)))
            except Exception:
                pass
        else:
            text = f"Ошибка: {message}" if not message.lower().startswith("ошибка") else message
            self._apo_status_label.setText(text)
            self.notify.emit(text, "error")

    def _configure_soundpad_microphone(self) -> None:
        if self._apo_running or self._apo_manager is None:
            return
        device = self._selected_apo_device()
        if device is None:
            self._refresh_apo_status("Ошибка: выберите физический микрофон")
            self.notify.emit("Выберите физический микрофон из списка", "warning")
            return
        if not confirm(
            self,
            "Настроить саундпад в микрофон?",
            "Slotar настроит EqualizerAPO для выбранного микрофона. Если EqualizerAPO не установлен, "
            "он будет скачан и установлен. Продолжить?",
            confirm_text="Настроить",
        ):
            return
        manager = self._apo_manager
        self._set_apo_busy(True, "Настройка саундпада в микрофон...")

        def worker() -> None:
            try:
                result = manager.configure(device)
                message = str(getattr(result, "message", "") or "Готово")
                self._apo_action_finished.emit(
                    True, message, bool(getattr(result, "reboot_required", False))
                )
            except Exception as exc:
                self._apo_action_finished.emit(False, str(exc), False)

        threading.Thread(target=worker, name="slotar-apo-configure", daemon=True).start()

    def _disconnect_soundpad_microphone(self) -> None:
        if self._apo_running or self._apo_manager is None:
            return
        if not confirm(
            self,
            "Отключить саундпад из микрофона?",
            "Блок Slotar будет удалён из config.txt EqualizerAPO, привязка микрофона будет восстановлена.",
            confirm_text="Отключить",
        ):
            return
        manager = self._apo_manager
        self._set_apo_busy(True, "Отключение саундпада из микрофона...")

        def worker() -> None:
            try:
                result = manager.disconnect(None)
                message = str(getattr(result, "message", "") or "Отключено")
                self._apo_action_finished.emit(
                    True, message, bool(getattr(result, "reboot_required", False))
                )
            except Exception as exc:
                self._apo_action_finished.emit(False, str(exc), False)

        threading.Thread(target=worker, name="slotar-apo-disconnect", daemon=True).start()

    def _on_apo_action_finished(self, ok: bool, message: str, reboot_required: bool = False) -> None:
        self._apo_running = False
        for button in (
            self._apo_check_btn,
            self._apo_reapply_btn,
            self._apo_diag_btn,
            self._apo_configure_btn,
            self._apo_disconnect_btn,
        ):
            button.setEnabled(True)
        if ok:
            self._refresh_apo_status()
            if message == "Отключено":
                self._apo_status_label.setText("Отключено")
            self.notify.emit(message, "success")
            if reboot_required:
                self.notify.emit(
                    "Если звук не появился, перезагрузите компьютер.", "warning"
                )
        else:
            text = f"Ошибка: {message}" if not message.lower().startswith("ошибка") else message
            self._apo_status_label.setText(text)
            self.notify.emit(text, "error")

    def _ensure_pcm_writer(self) -> Any:
        if self._pcm_writer is None and SoundpadPcmWriter is not None:
            try:
                self._pcm_writer = SoundpadPcmWriter()
            except Exception:
                self._pcm_writer = None
        return self._pcm_writer

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self.stop_all()
        if self._pcm_writer is not None:
            try:
                self._pcm_writer.close()
            except Exception:
                pass
            self._pcm_writer = None
        super().closeEvent(event)

    def _ensure_player(self) -> bool:
        if not _HAS_MULTIMEDIA:
            return False
        if self._player is None:
            self._audio_output = QAudioOutput(self)
            self._audio_output.setVolume(self._volume_slider.value() / 100.0)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_output)
            try:
                self._player.playbackStateChanged.connect(lambda *_: self._update_media_bar())
            except Exception:
                pass
        if QMediaDevices is not None:
            try:
                default_output = QMediaDevices.defaultAudioOutput()
                if not default_output.isNull():
                    self._audio_output.setDevice(default_output)
            except Exception:
                pass
        return True

    def _is_player_active(self) -> bool:
        if self._player is None:
            return False
        try:
            return self._player.playbackState() != QMediaPlayer.PlaybackState.StoppedState
        except Exception:
            return False

    def _update_media_bar(self) -> None:
        if not hasattr(self, "_media_title"):
            return
        sound = next((s for s in self._sounds if str(s.get("id") or "") == self._current_id), None)
        if sound is None or not self._current_id:
            title = "Ничего не воспроизводится"
        else:
            name = str(sound.get("name") or "Звук")
            if self._paused:
                title = f"Пауза: {name}"
            elif self._is_player_active():
                title = f"Сейчас: {name}"
            else:
                title = f"Выбран: {name}"
        self._media_title.setText(title)
        has_sounds = bool(self._sounds)
        self._media_prev_btn.setEnabled(has_sounds)
        self._media_next_btn.setEnabled(has_sounds)
        pause_enabled = bool(
            sound is not None
            and self._current_id
            and self._player is not None
            and (self._paused or self._is_player_active())
        )
        self._media_pause_btn.setEnabled(pause_enabled)
        self._media_pause_btn.setText("▶" if self._paused else "⏸")
        self._media_pause_btn.setToolTip("Продолжить" if self._paused else "Пауза")
        self._media_volume_label.setText(f"{self._volume_slider.value()}%")

    def _toggle_pause(self) -> None:
        if not self._current_id or self._player is None:
            return
        if not self._is_player_active() and not self._paused:
            return
        if self._paused:
            self._player.play()
            if self._pcm_writer is not None:
                self._pcm_writer.resume()
            self._paused = False
        else:
            self._player.pause()
            if self._pcm_writer is not None:
                self._pcm_writer.pause()
            self._paused = True
        self._update_media_bar()

    def _play_previous(self) -> None:
        sound_id = adjacent_sound_id(self._sounds, self._current_id, -1)
        if sound_id:
            self.play_sound(sound_id)

    def _play_next(self) -> None:
        sound_id = adjacent_sound_id(self._sounds, self._current_id, 1)
        if sound_id:
            self.play_sound(sound_id)

    def _adjust_volume(self, delta: int) -> None:
        value = max(0, min(100, int(self._volume_slider.value()) + int(delta)))
        self._volume_slider.setValue(value)
        self._on_volume_changed(self._volume_slider.value())

    def play_sound(self, sound_id: str) -> None:
        sound = next((s for s in self._sounds if str(s.get("id") or "") == sound_id), None)
        if sound is None:
            return
        path = Path(str(sound.get("path") or ""))
        if not path.exists():
            self.notify.emit(f"Файл звука не найден: {path.name}", "warning")
            return
        if not self._ensure_player():
            self.notify.emit("Для воспроизведения звуков нужен модуль QtMultimedia", "warning")
            return
        if self._apo_manager is not None:
            try:
                self._apo_manager.ensure_playback_log_session()
            except Exception:
                pass
        self._current_id = sound_id
        self._paused = False
        volume = self._volume_slider.value() / 100.0
        self._audio_output.setVolume(volume)
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()
        writer = self._ensure_pcm_writer()
        if writer is not None:
            try:
                writer.start_file(path)
            except Exception as exc:
                self.notify.emit(f"Не удалось записать PCM саундпада: {exc}", "warning")
        self._update_media_bar()

    def stop_all(self) -> None:
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
        if self._pcm_writer is not None:
            self._pcm_writer.stop()
        self._current_id = ""
        self._paused = False
        self._update_media_bar()

    def _on_volume_changed(self, value: int) -> None:
        self._volume_label.setText(f"{int(value)}%")
        if hasattr(self, "_media_volume_label"):
            self._media_volume_label.setText(f"{int(value)}%")
        if self._audio_output is not None:
            self._audio_output.setVolume(int(value) / 100.0)
