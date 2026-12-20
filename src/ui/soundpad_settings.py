"""Окно настроек саундпада: параметры звука и глобальные горячие клавиши."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from audio.soundpad_mixer import GAIN_DB_PRESETS, format_db, nearest_db_preset
from ui.hotkey_capture import HotkeyCaptureButton
from ui.widgets import enable_dark_titlebar, fade_in_window

CONTROL_HOTKEY_ACTIONS: tuple[tuple[str, str], ...] = (
    ("play", "Воспроизвести выбранный звук"),
    ("pause", "Пауза / продолжить"),
    ("stop", "Остановить воспроизведение"),
    ("prev", "Предыдущий звук"),
    ("next", "Следующий звук"),
)


class SoundpadSettingsDialog(QDialog):
    """Модальное окно с двумя вкладками: «Настройки» и «Горячие клавиши»."""

    def __init__(self, page: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent if parent is not None else page)
        self.page = page
        self._dark = True
        self.setWindowTitle("Настройки саундпада")
        self.setModal(True)
        self.setMinimumWidth(620)
        self.resize(640, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        title = QLabel("Настройки саундпада", self)
        title.setObjectName("DialogTitle")
        root.addWidget(title)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("SoundpadSettingsTabs")
        self.tabs.addTab(self._build_audio_tab(), "Настройки")
        self.tabs.addTab(self._build_hotkeys_tab(), "Горячие клавиши")
        root.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        hint = QLabel("Изменения сохраняются сразу", self)
        hint.setObjectName("FieldHint")
        footer.addWidget(hint, 1)
        close_btn = QPushButton("Готово", self)
        close_btn.setObjectName("Primary")
        close_btn.setDefault(True)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            enable_dark_titlebar(self, self._dark)
        except Exception:
            pass
        try:
            fade_in_window(self)
        except Exception:
            pass

    def _build_audio_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        section = QLabel("Устройства и громкость", tab)
        section.setStyleSheet("font-size: 15px; font-weight: 700;")
        layout.addWidget(section)

        hint = QLabel(
            "Громкость выбирается готовыми значениями в децибелах: 0 дБ — исходный уровень, "
            "отрицательные значения делают звук тише, положительные — громче.",
            tab,
        )
        hint.setObjectName("FieldHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)

        def add_label(text: str, row: int) -> None:
            label = QLabel(text, tab)
            label.setObjectName("FieldLabel")
            grid.addWidget(label, row, 0, Qt.AlignVCenter)

        add_label("Физический микрофон", 0)
        self.mic_device_combo = QComboBox(tab)
        for device in list(getattr(self.page, "_mic_devices", [])):
            self.mic_device_combo.addItem(str(getattr(device, "name", "") or "Устройство"))
        source_mic = getattr(self.page, "_mic_device_combo", None)
        if source_mic is not None and source_mic.count() > 0:
            if self.mic_device_combo.count() == source_mic.count():
                self.mic_device_combo.setCurrentIndex(source_mic.currentIndex())
        if self.mic_device_combo.count() == 0:
            self.mic_device_combo.addItem("Микрофоны не найдены")
            self.mic_device_combo.setEnabled(False)
        self.mic_device_combo.currentIndexChanged.connect(self._on_mic_device_changed)
        grid.addWidget(self.mic_device_combo, 0, 1)

        add_label("Наушники (куда слышу я)", 1)
        self.headphone_device_combo = QComboBox(tab)
        for device in list(getattr(self.page, "_hp_devices", [])):
            self.headphone_device_combo.addItem(str(getattr(device, "name", "") or "Устройство"))
        source_hp = getattr(self.page, "_headphone_device_combo", None)
        if source_hp is not None and source_hp.count() > 0:
            if self.headphone_device_combo.count() == source_hp.count():
                self.headphone_device_combo.setCurrentIndex(source_hp.currentIndex())
        if self.headphone_device_combo.count() == 0:
            self.headphone_device_combo.addItem("Устройства прослушивания не найдены")
            self.headphone_device_combo.setEnabled(False)
        self.headphone_device_combo.currentIndexChanged.connect(self._on_headphone_device_changed)
        grid.addWidget(self.headphone_device_combo, 1, 1)

        add_label("Звук в микрофон", 2)
        self.mic_db_combo = self._make_db_combo(tab, self.page.current_mic_db())
        self.mic_db_combo.currentIndexChanged.connect(self._on_mic_db_changed)
        grid.addWidget(self.mic_db_combo, 2, 1)

        add_label("Громкость для себя", 3)
        self.self_db_combo = self._make_db_combo(tab, self.page.current_self_db())
        self.self_db_combo.currentIndexChanged.connect(self._on_self_db_changed)
        grid.addWidget(self.self_db_combo, 3, 1)

        layout.addLayout(grid)

        tip = QLabel(
            "Если Discord глушит звуки саундпада, отключите в нём шумоподавление, эхоподавление "
            "и автоматическую регулировку усиления, а громкость в микрофон поднимите до +6…+18 дБ.",
            tab,
        )
        tip.setObjectName("FieldHint")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addStretch(1)
        return tab

    @staticmethod
    def _make_db_combo(parent: QWidget, current_db: int) -> QComboBox:
        combo = QComboBox(parent)
        for db in GAIN_DB_PRESETS:
            combo.addItem(format_db(db), db)
        index = combo.findData(nearest_db_preset(current_db))
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.setMaximumWidth(180)
        return combo

    def _build_hotkeys_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        section = QLabel("Глобальные горячие клавиши", tab)
        section.setStyleSheet("font-size: 15px; font-weight: 700;")
        layout.addWidget(section)

        hint = QLabel(
            "Клавиши работают даже когда окно Slotar свёрнуто или открыта игра. "
            "Нажмите на кнопку и просто нажмите нужную клавишу, например Insert. "
            "Backspace очищает бинд, Esc отменяет выбор.",
            tab,
        )
        hint.setObjectName("FieldHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        card = QFrame(tab)
        card.setObjectName("CardFlat")
        card.setProperty("_qss_dynamic", True)
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 1)

        self.hotkey_buttons: dict[str, HotkeyCaptureButton] = {}
        for row, (action, label_text) in enumerate(CONTROL_HOTKEY_ACTIONS):
            action_label = QLabel(label_text, card)
            grid.addWidget(action_label, row, 0)
            button = HotkeyCaptureButton(self.page.control_hotkey_value(action), card)
            button.setMaximumWidth(200)
            button.hotkeyCaptured.connect(
                lambda text, action=action: self._on_hotkey_captured(action, text)
            )
            grid.addWidget(button, row, 1)
            self.hotkey_buttons[action] = button
        layout.addWidget(card)

        note = QLabel(
            "Клавиши для отдельных звуков можно изменить на их карточках в саундпаде.",
            tab,
        )
        note.setObjectName("FieldHint")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        return tab

    def _on_mic_device_changed(self, index: int) -> None:
        self.page.set_microphone_device_index(index)

    def _on_headphone_device_changed(self, index: int) -> None:
        self.page.set_headphone_device_index(index)

    def _on_mic_db_changed(self, index: int) -> None:
        value = self.mic_db_combo.itemData(index)
        if value is not None:
            self.page.set_mic_db(int(value))

    def _on_self_db_changed(self, index: int) -> None:
        value = self.self_db_combo.itemData(index)
        if value is not None:
            self.page.set_self_db(int(value))

    def _on_hotkey_captured(self, action: str, text: str) -> None:
        saved = self.page.set_control_hotkey(action, text)
        button = self.hotkey_buttons.get(action)
        if button is not None and button.hotkey_text() != saved:
            button.set_hotkey(saved)
