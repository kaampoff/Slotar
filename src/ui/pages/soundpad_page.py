"""Саундпад внутри раздела «Приложения»: плитки звуков и воспроизведение в один клик."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtWidgets import (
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

from core.soundpad import AUDIO_EXTENSIONS, make_sound, normalize_sounds

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

    _HAS_MULTIMEDIA = True
except Exception:
    QAudioOutput = None  # type: ignore[assignment]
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

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._sounds: list[dict[str, str]] = []
        self._cards: list[SoundCard] = []
        self._current_id = ""
        self._player: Any = None
        self._audio_output: Any = None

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

    def _ensure_player(self) -> bool:
        if not _HAS_MULTIMEDIA:
            return False
        if self._player is None:
            self._audio_output = QAudioOutput(self)
            self._audio_output.setVolume(self._volume_slider.value() / 100.0)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_output)
        return True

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
        self._audio_output.setVolume(self._volume_slider.value() / 100.0)
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()

    def stop_all(self) -> None:
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
        self._current_id = ""

    def _on_volume_changed(self, value: int) -> None:
        self._volume_label.setText(f"{int(value)}%")
        if self._audio_output is not None:
            self._audio_output.setVolume(int(value) / 100.0)
