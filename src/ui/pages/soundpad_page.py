"""Саундпад внутри раздела «Приложения»: плитки звуков и воспроизведение в один клик."""
from __future__ import annotations

import os
import subprocess
import threading
import urllib.request
import zipfile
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

from core.paths import data_dir
from core.soundpad import (
    AUDIO_EXTENSIONS,
    adjacent_sound_id,
    is_virtual_audio_name,
    make_sound,
    matching_virtual_output,
    normalize_sounds,
)
from ui.widgets import ToggleSwitch, confirm

VBCABLE_URL = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip"
VBCABLE_SITE = "https://vb-audio.com/Cable/"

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
    _setup_finished = Signal(bool, str)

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
        self._mic_player: Any = None
        self._mic_audio: Any = None
        self._mic_devices: list[Any] = []
        self._setup_running = False
        self._setup_finished.connect(self._on_setup_finished)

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

        mic_card = QFrame(host)
        mic_card.setObjectName("CardFlat")
        mic_card.setProperty("_qss_dynamic", True)
        mic_layout = QVBoxLayout(mic_card)
        mic_layout.setContentsMargins(16, 12, 16, 14)
        mic_layout.setSpacing(8)
        mic_top = QHBoxLayout()
        mic_top.setSpacing(12)
        mic_title = QLabel("Дублировать в микрофон", mic_card)
        mic_title.setStyleSheet("font-weight: 600;")
        mic_top.addWidget(mic_title, 1)
        self._mic_switch = ToggleSwitch(mic_card)
        self._mic_switch.toggled.connect(self._on_mic_toggled)
        mic_top.addWidget(self._mic_switch, 0, Qt.AlignVCenter)
        mic_layout.addLayout(mic_top)
        mic_hint = QLabel(
            "Включите, чтобы слышать звук в динамиках или наушниках и одновременно отправлять его в Discord или игру как с микрофона. Выберите виртуальный микрофон CABLE Output.",
            mic_card,
        )
        mic_hint.setObjectName("Small")
        mic_hint.setWordWrap(True)
        mic_layout.addWidget(mic_hint)
        mic_row = QHBoxLayout()
        mic_row.setSpacing(10)
        mic_device_label = QLabel("Устройство ввода (микрофон)", mic_card)
        mic_device_label.setObjectName("Small")
        mic_row.addWidget(mic_device_label, 0, Qt.AlignVCenter)
        self._mic_device_combo = QComboBox(mic_card)
        self._mic_device_combo.setMinimumWidth(260)
        self._mic_device_combo.setEnabled(False)
        self._mic_device_combo.currentIndexChanged.connect(self._update_mic_status)
        mic_row.addWidget(self._mic_device_combo, 1)
        refresh_btn = QPushButton("Обновить", mic_card)
        refresh_btn.setObjectName("Ghost")
        refresh_btn.setCursor(Qt.PointingHandCursor)
        refresh_btn.clicked.connect(self._reload_mic_devices)
        mic_row.addWidget(refresh_btn, 0)
        mic_layout.addLayout(mic_row)
        self._mic_status_label = QLabel("", mic_card)
        self._mic_status_label.setObjectName("Small")
        self._mic_status_label.setWordWrap(True)
        mic_layout.addWidget(self._mic_status_label)
        install_row = QHBoxLayout()
        install_row.setSpacing(8)
        install_row.addStretch(1)
        site_btn = QPushButton("Сайт VB-Audio", mic_card)
        site_btn.setObjectName("Ghost")
        site_btn.setCursor(Qt.PointingHandCursor)
        site_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(VBCABLE_SITE)))
        install_row.addWidget(site_btn)
        self._install_cable_btn = QPushButton("Установить виртуальный кабель", mic_card)
        self._install_cable_btn.setObjectName("Secondary")
        self._install_cable_btn.setCursor(Qt.PointingHandCursor)
        self._install_cable_btn.clicked.connect(self._install_virtual_cable)
        install_row.addWidget(self._install_cable_btn)
        mic_layout.addLayout(install_row)
        layout.addWidget(mic_card)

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
        self._reload_mic_devices()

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

    @staticmethod
    def _is_virtual_name(description: str) -> bool:
        return is_virtual_audio_name(description)

    def _selected_mic_device(self) -> Any:
        index = self._mic_device_combo.currentIndex()
        if 0 <= index < len(self._mic_devices):
            return self._mic_devices[index]
        return None

    def _selected_mic_output_device(self) -> Any:
        input_device = self._selected_mic_device()
        if input_device is None or QMediaDevices is None:
            return None
        try:
            outputs = list(QMediaDevices.audioOutputs())
        except Exception:
            outputs = []
        paired = matching_virtual_output(
            str(input_device.description() or ""),
            [str(item.description() or "") for item in outputs],
        )
        if not paired:
            return None
        for output in outputs:
            if str(output.description() or "") == paired:
                return output
        return None

    def _update_mic_status(self, *_: Any) -> None:
        if not hasattr(self, "_mic_status_label"):
            return
        if not _HAS_MULTIMEDIA:
            self._mic_status_label.setText("Модуль QtMultimedia недоступен - дублирование в микрофон не работает.")
            return
        if not self._mic_devices:
            self._mic_status_label.setText(
                "Устройства ввода не найдены. Установите VB-Audio Virtual Cable и нажмите «Обновить»."
            )
            return
        device = self._selected_mic_device()
        description = str(device.description() or "") if device is not None else ""
        is_virtual = self._is_virtual_name(description)
        paired_output = self._selected_mic_output_device()
        checked = bool(self._mic_switch.isChecked())
        if device is None:
            self._mic_status_label.setText("Не выбрано устройство ввода (микрофон).")
        elif is_virtual and paired_output is not None:
            output_description = str(paired_output.description() or "")
            if checked:
                self._mic_status_label.setText(
                    f"Звук идёт в динамики и в виртуальный микрофон «{description}» (вывод «{output_description}»). В Discord или игре выберите «{description}» как микрофон."
                )
            else:
                self._mic_status_label.setText(
                    f"Выбран виртуальный микрофон «{description}». При включении дублирования звук пойдёт в парное устройство «{output_description}»; в Discord или игре выберите «{description}» как микрофон."
                )
        elif is_virtual:
            self._mic_status_label.setText(
                f"Выбран виртуальный микрофон «{description}», но не найдено парное устройство вывода (например, CABLE Input). Переустановите виртуальный кабель и нажмите «Обновить»."
            )
        elif checked:
            self._mic_status_label.setText(
                f"Выбран физический микрофон «{description}». Он не является виртуальным кабелем, поэтому звук в него не дублируется. Установите виртуальный кабель и выберите CABLE Output."
            )
        else:
            self._mic_status_label.setText(
                f"Выбран физический микрофон «{description}». Для дублирования звука в Discord или игру установите виртуальный кабель и выберите CABLE Output (VB-Audio Virtual Cable)."
            )

    def _reload_mic_devices(self) -> None:
        previous_description = ""
        device = self._selected_mic_device()
        if device is not None:
            previous_description = str(device.description() or "")
        self._mic_devices = []
        self._mic_device_combo.blockSignals(True)
        self._mic_device_combo.clear()
        if not _HAS_MULTIMEDIA or QMediaDevices is None:
            self._mic_device_combo.addItem("QtMultimedia недоступен")
            self._mic_device_combo.blockSignals(False)
            self._mic_device_combo.setEnabled(False)
            self._update_mic_status()
            return
        try:
            devices = list(QMediaDevices.audioInputs())
        except Exception:
            devices = []
        self._mic_devices = devices
        if not devices:
            self._mic_device_combo.addItem("Устройства ввода не найдены")
            self._mic_device_combo.blockSignals(False)
            self._mic_device_combo.setEnabled(False)
            self._update_mic_status()
            return
        preferred = 0
        virtual_index = -1
        previous_index = -1
        default_index = -1
        for index, item in enumerate(devices):
            description = str(item.description() or "Микрофон")
            if bool(getattr(item, "isDefault", lambda: False)()):
                description += " (по умолчанию)"
            self._mic_device_combo.addItem(description, item)
            if previous_description and description.startswith(previous_description):
                previous_index = index
            if bool(getattr(item, "isDefault", lambda: False)()) and default_index < 0:
                default_index = index
            if virtual_index < 0 and self._is_virtual_name(str(item.description() or "")):
                virtual_index = index
        if virtual_index >= 0:
            preferred = virtual_index
        elif previous_index >= 0:
            preferred = previous_index
        elif default_index >= 0:
            preferred = default_index
        self._mic_device_combo.setCurrentIndex(preferred)
        self._mic_device_combo.blockSignals(False)
        self._mic_device_combo.setEnabled(bool(self._mic_switch.isChecked()) and bool(self._mic_devices))
        self._update_mic_status()

    def _on_mic_toggled(self, checked: bool) -> None:
        if not self._mic_devices:
            self._reload_mic_devices()
        self._mic_device_combo.setEnabled(bool(checked) and bool(self._mic_devices))
        if checked:
            device = self._selected_mic_device()
            description = str(device.description() or "") if device is not None else ""
            if device is None or not self._is_virtual_name(description):
                self.notify.emit(
                    "Выберите виртуальный микрофон CABLE Output: установите виртуальный кабель и нажмите «Обновить».",
                    "warning",
                )
            elif self._selected_mic_output_device() is None:
                self.notify.emit(
                    "Не найдено парное устройство вывода виртуального кабеля (CABLE Input). Переустановите виртуальный кабель.",
                    "warning",
                )
            elif self._current_id and self._is_player_active():
                self._start_mic_for_current(paused=self._paused)
        if not checked and self._mic_player is not None:
            try:
                self._mic_player.stop()
            except Exception:
                pass
        self._update_mic_status()

    def _install_virtual_cable(self) -> None:
        if self._setup_running:
            return
        if not confirm(
            self,
            "Установить виртуальный кабель?",
            "Будет скачан и установлен официальный VB-Audio Virtual Cable. Он нужен, чтобы Discord и игры слышали звук саундпада как микрофон. Продолжить?",
            confirm_text="Установить",
        ):
            return
        self._setup_running = True
        self._install_cable_btn.setEnabled(False)
        self._install_cable_btn.setText("Установка…")

        def worker() -> None:
            try:
                folder = data_dir() / "drivers" / "vbcable"
                folder.mkdir(parents=True, exist_ok=True)
                archive = folder / "VBCABLE_Driver_Pack43.zip"
                request = urllib.request.Request(VBCABLE_URL, headers={"User-Agent": "Slotar-Soundpad/1.0"})
                with urllib.request.urlopen(request, timeout=60) as response:
                    archive.write_bytes(response.read())
                with zipfile.ZipFile(archive) as zipped:
                    zipped.extractall(folder)
                candidates = [folder / "VBCABLE_Setup_x64.exe", folder / "VBCABLE_Setup.exe"]
                setup = next((path for path in candidates if path.exists()), None)
                if setup is None:
                    raise RuntimeError("В архиве не найден установщик VB-Cable")
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                result = subprocess.run(
                    [str(setup), "-i", "-h"],
                    cwd=str(folder),
                    capture_output=True,
                    text=True,
                    timeout=240,
                    creationflags=creationflags,
                )
                if result.returncode != 0:
                    raise RuntimeError(f"Установщик завершился с кодом {result.returncode}")
                self._setup_finished.emit(True, "Виртуальный кабель установлен. Нажмите «Обновить» в устройстве ввода (микрофон) и выберите CABLE Output. Если устройство не появилось, перезапустите Slotar или ПК.")
            except Exception as exc:
                self._setup_finished.emit(False, f"Не удалось установить виртуальный кабель: {exc}")

        threading.Thread(target=worker, name="slotar-vbcable", daemon=True).start()

    def _on_setup_finished(self, ok: bool, message: str) -> None:
        self._setup_running = False
        self._install_cable_btn.setEnabled(True)
        self._install_cable_btn.setText("Установить виртуальный кабель")
        self.notify.emit(message, "success" if ok else "error")
        if ok:
            self._reload_mic_devices()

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

    def _ensure_mic_player(self) -> bool:
        if not _HAS_MULTIMEDIA:
            return False
        if self._player is None and not self._ensure_player():
            return False
        if self._mic_player is None:
            self._mic_audio = QAudioOutput(self)
            self._mic_audio.setVolume(self._volume_slider.value() / 100.0)
            self._mic_player = QMediaPlayer(self)
            self._mic_player.setAudioOutput(self._mic_audio)
        return True

    def _is_player_active(self) -> bool:
        if self._player is None:
            return False
        try:
            return self._player.playbackState() != QMediaPlayer.PlaybackState.StoppedState
        except Exception:
            return False

    def _start_mic_for_current(self, paused: bool = False) -> bool:
        if not self._current_id:
            return False
        sound = next((s for s in self._sounds if str(s.get("id") or "") == self._current_id), None)
        if sound is None:
            return False
        path = Path(str(sound.get("path") or ""))
        if not path.exists():
            return False
        output_device = self._selected_mic_output_device()
        if output_device is None:
            if self._mic_player is not None:
                try:
                    self._mic_player.stop()
                except Exception:
                    pass
            return False
        if not self._ensure_mic_player():
            return False
        volume = self._volume_slider.value() / 100.0
        self._mic_audio.setDevice(output_device)
        self._mic_audio.setVolume(volume)
        try:
            self._mic_player.stop()
            self._mic_player.setSource(QUrl.fromLocalFile(str(path)))
            self._mic_player.play()
            if paused:
                self._mic_player.pause()
        except Exception:
            return False
        return True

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
            if self._mic_player is not None:
                try:
                    self._mic_player.play()
                except Exception:
                    pass
            self._paused = False
        else:
            self._player.pause()
            if self._mic_player is not None:
                try:
                    self._mic_player.pause()
                except Exception:
                    pass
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
        self._current_id = sound_id
        self._paused = False
        volume = self._volume_slider.value() / 100.0
        self._audio_output.setVolume(volume)
        self._player.stop()
        if self._mic_player is not None:
            try:
                self._mic_player.stop()
            except Exception:
                pass
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()
        if self._mic_switch.isChecked():
            self._start_mic_for_current(paused=False)
        self._update_media_bar()

    def stop_all(self) -> None:
        for player in (self._player, self._mic_player):
            if player is not None:
                try:
                    player.stop()
                except Exception:
                    pass
        self._current_id = ""
        self._paused = False
        self._update_media_bar()

    def _on_volume_changed(self, value: int) -> None:
        self._volume_label.setText(f"{int(value)}%")
        if hasattr(self, "_media_volume_label"):
            self._media_volume_label.setText(f"{int(value)}%")
        for output in (self._audio_output, self._mic_audio):
            if output is not None:
                output.setVolume(int(value) / 100.0)
