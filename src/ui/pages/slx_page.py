"""Страница «SlX»: горячие клавиши скриншотера, настройки записи и последние снимки (без кнопок запуска)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.autoclicker import GlobalHotkey
from core.i18n import tr
from core.slx import (
    ScreenRecorder,
    capture_virtual_screen,
    default_slx_dir,
    full_screen_copy,
    list_recent_files,
    save_image,
    set_save_directory,
    slx_dir,
)
from ui.hotkey_capture import HotkeyCaptureButton
from ui.slx_bar import SlxCaptureBar
from ui.slx_colors import ColorPickerButton
from ui.slx_editor import SlxEditor
from ui.slx_region import RegionSelector
from ui.theme_manager import repolish
from ui.widgets import hline

THUMB_W = 196
THUMB_H = 116
DEFAULT_FULL_HOTKEY = "Ctrl+Shift+S"
DEFAULT_BAR_HOTKEY = "Ctrl+Shift+X"
DEFAULT_RECORD_HOTKEY = "Ctrl+Shift+R"


class RecordingBar(QWidget):
    """Небольшая панель поверх экрана во время записи."""

    stop_requested = Signal()
    mic_toggled = Signal(bool)
    system_toggled = Signal(bool)

    def __init__(self) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setObjectName("QuickSettingsPanel")
        panel.setProperty("_qss_dynamic", True)
        panel_layout = QHBoxLayout(panel)
        panel_layout.setContentsMargins(14, 8, 8, 8)
        panel_layout.setSpacing(10)
        self._dot = QLabel("●", panel)
        self._dot.setStyleSheet("color: #ff3b6b; font-size: 16px;")
        panel_layout.addWidget(self._dot)
        self._label = QLabel("00:00", panel)
        self._label.setStyleSheet("font-weight: 700; font-size: 14px;")
        panel_layout.addWidget(self._label)
        self._mic_btn = QPushButton(tr("Микрофон"), panel)
        self._mic_btn.setObjectName("Chip")
        self._mic_btn.setCheckable(True)
        self._mic_btn.setChecked(True)
        self._mic_btn.setCursor(Qt.PointingHandCursor)
        self._mic_btn.setToolTip(tr("Включить или выключить микрофон во время записи"))
        self._mic_btn.setFixedHeight(28)
        self._mic_btn.toggled.connect(self.mic_toggled.emit)
        panel_layout.addWidget(self._mic_btn)
        self._system_btn = QPushButton(tr("Звук системы"), panel)
        self._system_btn.setObjectName("Chip")
        self._system_btn.setCheckable(True)
        self._system_btn.setChecked(True)
        self._system_btn.setCursor(Qt.PointingHandCursor)
        self._system_btn.setToolTip(tr("Включить или выключить звук Windows во время записи"))
        self._system_btn.setFixedHeight(28)
        self._system_btn.toggled.connect(self.system_toggled.emit)
        panel_layout.addWidget(self._system_btn)
        stop_btn = QPushButton(tr("Стоп"), panel)
        stop_btn.setObjectName("Danger")
        stop_btn.setCursor(Qt.PointingHandCursor)
        stop_btn.setFixedHeight(28)
        stop_btn.clicked.connect(self.stop_requested.emit)
        panel_layout.addWidget(stop_btn)
        layout.addWidget(panel)
        self._blink = True
        self._timer = QTimer(self)
        self._timer.setInterval(600)
        self._timer.timeout.connect(self._tick_blink)

    def set_elapsed(self, seconds: float) -> None:
        total = max(0, int(seconds))
        self._label.setText(f"{total // 60:02d}:{total % 60:02d}")

    def set_audio_states(self, microphone: bool, system_audio: bool) -> None:
        for button, value in ((self._mic_btn, microphone), (self._system_btn, system_audio)):
            button.blockSignals(True)
            button.setChecked(bool(value))
            button.blockSignals(False)

    def set_microphone_state(self, enabled: bool) -> None:
        self._mic_btn.blockSignals(True)
        self._mic_btn.setChecked(bool(enabled))
        self._mic_btn.blockSignals(False)

    def set_system_state(self, enabled: bool) -> None:
        self._system_btn.blockSignals(True)
        self._system_btn.setChecked(bool(enabled))
        self._system_btn.blockSignals(False)

    def _tick_blink(self) -> None:
        self._blink = not self._blink
        self._dot.setStyleSheet("color: #ff3b6b; font-size: 16px;" if self._blink else "color: rgba(255, 59, 107, 0.25); font-size: 16px;")

    def show_bar(self) -> None:
        self.adjustSize()
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(max(0, area.right() - self.width() - 24), area.top() + 24)
        self.show()
        self.raise_()
        self._timer.start()

    def hide_bar(self) -> None:
        self._timer.stop()
        self.hide()


class SlxPage(QWidget):
    notify = Signal(str, str)
    _full_hotkey_fired = Signal()
    _bar_hotkey_fired = Signal()
    _record_hotkey_fired = Signal()

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        try:
            set_save_directory(self.config.settings().get("slx_save_dir") or "")
        except Exception:
            set_save_directory("")
        try:
            fps = int(self.config.settings().get("slx_fps") or 15)
        except (TypeError, ValueError, AttributeError):
            fps = 15
        self._recorder = ScreenRecorder(fps=max(1, min(60, fps)))
        self._editor_list: list[SlxEditor] = []
        self._picker: RegionSelector | None = None
        self._capture_bar: SlxCaptureBar | None = None
        self._draw_color = "#ff3b6b"
        self._hotkey_full = GlobalHotkey()
        self._hotkey_bar = GlobalHotkey()
        self._hotkey_record = GlobalHotkey()
        self._full_hotkey_fired.connect(self.screenshot_full_instant)
        self._bar_hotkey_fired.connect(self.open_capture_bar)
        self._record_hotkey_fired.connect(self.toggle_recording)
        self._rec_timer = QTimer(self)
        self._rec_timer.setTimerType(Qt.PreciseTimer)
        self._rec_timer.timeout.connect(self._record_tick)
        self._rec_ui_timer = QTimer(self)
        self._rec_ui_timer.setInterval(250)
        self._rec_ui_timer.timeout.connect(self._update_record_ui)
        self._bar = RecordingBar()
        self._bar.stop_requested.connect(self.stop_recording)
        self._bar.mic_toggled.connect(self._set_microphone_enabled)
        self._bar.system_toggled.connect(self._set_system_audio_enabled)
        self._thumbs: list[QToolButton] = []
        self._hotkey_ok = {"full": False, "bar": False, "record": False}
        self._hotkey_messages = {"full": "", "bar": "", "record": ""}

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

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("SlX", host)
        title.setObjectName("H1")
        subtitle = QLabel(tr("Скриншотер работает по горячим клавишам: снимок экрана, панель инструментов поверх всех окон и запись экрана."), host)
        subtitle.setObjectName("Small")
        subtitle.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        layout.addLayout(title_col)

        self._build_hotkeys_card(layout, host)
        self._build_record_card(layout, host)
        self._build_recent_card(layout, host)
        layout.addStretch(1)

        self._register_hotkeys()
        self.refresh_recent()

    # ---------- построение ----------
    @staticmethod
    def _make_card(parent: QWidget, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("Card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 15, 18, 16)
        box.setSpacing(10)
        label = QLabel(tr(title), card)
        label.setStyleSheet("font-size: 15px; font-weight: 700;")
        box.addWidget(label)
        box.addWidget(hline(card))
        return card, box

    def _build_hotkeys_card(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Горячие клавиши")
        self._hotkey_full_button = self._hotkey_row(
            box,
            card,
            "Скриншот всего экрана",
            "Нажмите кнопку и нажмите нужную клавишу: скриншот всего экрана сразу копируется в буфер обмена",
            self._setting("slx_hotkey_full", DEFAULT_FULL_HOTKEY),
            lambda text: self._set_hotkey("slx_hotkey_full", text),
        )
        self._hotkey_bar_button = self._hotkey_row(
            box,
            card,
            "Панель SlX",
            "Нажмите кнопку и нажмите нужную клавишу: панель инструментов поверх всех окон",
            self._setting("slx_hotkey_bar", DEFAULT_BAR_HOTKEY),
            lambda text: self._set_hotkey("slx_hotkey_bar", text),
        )
        self._hotkey_record_button = self._hotkey_row(
            box,
            card,
            "Запись экрана",
            "Нажмите кнопку и нажмите нужную клавишу: начать или остановить запись экрана",
            self._setting("slx_hotkey_record", DEFAULT_RECORD_HOTKEY),
            lambda text: self._set_hotkey("slx_hotkey_record", text),
        )
        layout.addWidget(card)

    @staticmethod
    def _hotkey_row(
        box: QVBoxLayout,
        card: QWidget,
        title: str,
        tooltip: str,
        current: str,
        on_changed: Any,
    ) -> HotkeyCaptureButton:
        row = QWidget(card)
        row.setObjectName("Transparent")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 2, 0, 2)
        row_layout.setSpacing(14)
        label = QLabel(tr(title), row)
        label.setStyleSheet("font-weight: 600;")
        label.setWordWrap(True)
        row_layout.addWidget(label, 1)
        button = HotkeyCaptureButton(current, row)
        button.setMinimumWidth(220)
        button.setMaximumWidth(260)
        button.setToolTip(tr(tooltip))
        button.hotkeyCaptured.connect(on_changed)
        row_layout.addWidget(button, 0, Qt.AlignVCenter)
        box.addWidget(row)
        return button

    def _build_record_card(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Запись экрана")
        desc = QLabel(
            tr("Запись запускается кнопкой «Запись» на панели SlX (или по горячей клавише, или остановить на плавающей панели «Стоп»). Видео сохраняется в MP4 (H.264)."),
            card,
        )
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        box.addWidget(desc)
        row = QHBoxLayout()
        row.setSpacing(12)
        fps_label = QLabel(tr("Кадров в секунду"), card)
        fps_label.setObjectName("Small")
        row.addWidget(fps_label)
        self._fps_combo = QComboBox(card)
        self._fps_combo.setMinimumWidth(84)
        for value in (10, 15, 24, 30, 60):
            self._fps_combo.addItem(f"{value}", value)
        index = self._fps_combo.findData(int(self._recorder.fps))
        self._fps_combo.setCurrentIndex(index if index >= 0 else 1)
        self._fps_combo.currentIndexChanged.connect(self._on_fps_changed)
        row.addWidget(self._fps_combo)
        self._record_timer_label = QLabel("00:00", card)
        self._record_timer_label.setStyleSheet("font-size: 16px; font-weight: 700;")
        row.addWidget(self._record_timer_label)
        row.addSpacing(8)
        self._mic_toggle = self._audio_toggle(
            card,
            "Микрофон",
            "Записывать звук с микрофона. Можно включать и выключать во время записи.",
            self._setting_bool("slx_record_mic", True),
            self._set_microphone_enabled,
        )
        row.addWidget(self._mic_toggle)
        self._system_toggle = self._audio_toggle(
            card,
            "Звук системы",
            "Записывать звук Windows (то, что слышно в наушниках или динамиках). Можно переключать во время записи.",
            self._setting_bool("slx_record_system", True),
            self._set_system_audio_enabled,
        )
        row.addWidget(self._system_toggle)
        row.addStretch(1)
        open_folder = QPushButton(tr("Открыть папку"), card)
        open_folder.setObjectName("Secondary")
        open_folder.setCursor(Qt.PointingHandCursor)
        open_folder.clicked.connect(self.open_folder)
        row.addWidget(open_folder)
        box.addLayout(row)
        self._record_status = QLabel("", card)
        self._record_status.setObjectName("Small")
        self._record_status.setWordWrap(True)
        box.addWidget(self._record_status)
        layout.addWidget(card)

    @staticmethod
    def _audio_toggle(card: QWidget, title: str, tooltip: str, checked: bool, callback: Any) -> QPushButton:
        button = QPushButton(tr(title), card)
        button.setObjectName("Chip")
        button.setCheckable(True)
        button.setChecked(bool(checked))
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tr(tooltip))
        button.setMinimumHeight(30)
        button.toggled.connect(callback)
        return button

    def _build_recent_card(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Последние снимки и записи")
        folder_row = QHBoxLayout()
        folder_row.setSpacing(10)
        self._recent_path_label = QLabel("", card)
        self._recent_path_label.setObjectName("Small")
        self._recent_path_label.setWordWrap(True)
        self._recent_path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        folder_row.addWidget(self._recent_path_label, 1)
        choose_folder = QPushButton(tr("Выбрать папку…"), card)
        choose_folder.setObjectName("Secondary")
        choose_folder.setCursor(Qt.PointingHandCursor)
        choose_folder.setToolTip(tr("Выбрать папку для сохранения снимков и видео"))
        choose_folder.clicked.connect(self.choose_folder)
        folder_row.addWidget(choose_folder, 0, Qt.AlignTop)
        reset_folder = QPushButton(tr("По умолчанию"), card)
        reset_folder.setObjectName("Ghost")
        reset_folder.setCursor(Qt.PointingHandCursor)
        reset_folder.setToolTip(tr("Вернуть папку Документы\\SlX"))
        reset_folder.clicked.connect(self.reset_folder)
        folder_row.addWidget(reset_folder, 0, Qt.AlignTop)
        box.addLayout(folder_row)
        self._recent_empty = QLabel(tr("Снимков пока нет. Нажмите горячую клавишу скриншота — снимок появится здесь."), card)
        self._recent_empty.setObjectName("Small")
        self._recent_empty.setWordWrap(True)
        box.addWidget(self._recent_empty)
        self._thumbs_host = QWidget(card)
        self._thumbs_host.setObjectName("Transparent")
        self._thumbs_grid = QGridLayout(self._thumbs_host)
        self._thumbs_grid.setContentsMargins(0, 4, 0, 0)
        self._thumbs_grid.setHorizontalSpacing(12)
        self._thumbs_grid.setVerticalSpacing(12)
        box.addWidget(self._thumbs_host)
        layout.addWidget(card)

    # ---------- настройки ----------
    def _setting(self, key: str, default: str) -> str:
        try:
            value = self.config.settings().get(key)
        except Exception:
            value = None
        return str(default if value is None else value).strip()

    def _setting_bool(self, key: str, default: bool) -> bool:
        try:
            value = self.config.settings().get(key, default)
        except Exception:
            value = default
        if isinstance(value, str):
            return value.strip().lower() not in ("", "0", "false", "no", "off")
        return bool(value)

    # ---------- звук записи ----------
    def _set_microphone_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._recorder.set_microphone_enabled(enabled)
        if hasattr(self, "_mic_toggle"):
            self._mic_toggle.blockSignals(True)
            self._mic_toggle.setChecked(enabled)
            self._mic_toggle.blockSignals(False)
        self._bar.set_microphone_state(enabled)
        try:
            self.config.update_settings(slx_record_mic=enabled)
        except Exception:
            pass
        if self._recorder.recording:
            self._record_status.setText(
                f"{tr('Идёт запись')}: {self._recorder.path.name if self._recorder.path else ''} · "
                + (tr("микрофон включён") if enabled else tr("микрофон выключен"))
            )

    def _set_system_audio_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._recorder.set_system_audio_enabled(enabled)
        if hasattr(self, "_system_toggle"):
            self._system_toggle.blockSignals(True)
            self._system_toggle.setChecked(enabled)
            self._system_toggle.blockSignals(False)
        self._bar.set_system_state(enabled)
        try:
            self.config.update_settings(slx_record_system=enabled)
        except Exception:
            pass
        if self._recorder.recording:
            self._record_status.setText(
                f"{tr('Идёт запись')}: {self._recorder.path.name if self._recorder.path else ''} · "
                + (tr("звук системы включён") if enabled else tr("звук системы выключен"))
            )

    # ---------- папка сохранения ----------
    def _update_folder_label(self) -> None:
        try:
            path = slx_dir()
        except Exception:
            path = default_slx_dir()
        self._recent_path_label.setText(f"{tr('Папка')}: {path}")

    def choose_folder(self) -> None:
        try:
            start = str(slx_dir())
        except Exception:
            start = str(default_slx_dir())
        selected = QFileDialog.getExistingDirectory(self, tr("Выберите папку для снимков и записей"), start)
        if not selected:
            return
        set_save_directory(selected)
        try:
            self.config.update_settings(slx_save_dir=str(selected))
        except Exception:
            pass
        self._update_folder_label()
        self.refresh_recent()
        self.notify.emit(f"SlX: {tr('Папка сохранения изменена')} — {selected}", "info")

    def reset_folder(self) -> None:
        default = default_slx_dir()
        set_save_directory("")
        try:
            self.config.update_settings(slx_save_dir="")
        except Exception:
            pass
        self._update_folder_label()
        self.refresh_recent()
        self.notify.emit(f"SlX: {tr('Папка сохранения')} — {default}", "info")

    @property
    def draw_color(self) -> str:
        return self._draw_color

    def set_draw_color(self, color: str) -> None:
        self._draw_color = ColorPickerButton.normalize(color)
        if self._capture_bar is not None:
            self._capture_bar.set_color(self._draw_color)

    def _on_editor_color(self, color: str) -> None:
        self._draw_color = ColorPickerButton.normalize(color)
        if self._capture_bar is not None:
            self._capture_bar.set_color(self._draw_color)

    # ---------- горячие клавиши ----------
    def _set_hotkey(self, key: str, text: str) -> None:
        clean = str(text or "").strip()
        try:
            self.config.update_settings(**{key: clean})
        except Exception:
            pass
        self._register_hotkeys()
        slot = "full" if "full" in key else ("record" if "record" in key else "bar")
        if clean:
            ok = self._hotkey_ok.get(slot, False)
            message = self._hotkey_messages.get(slot, "")
            self.notify.emit(f"SlX: {message}", "info" if ok else "warning")

    def _register_one(self, hotkey_obj: GlobalHotkey, value: str, callback: Any, ok_key: str) -> None:
        if not value:
            try:
                hotkey_obj.unregister()
            except Exception:
                pass
            self._hotkey_ok[ok_key] = False
            self._hotkey_messages[ok_key] = tr("Горячая клавиша не назначена")
            return
        ok, error = hotkey_obj.register(value, callback)
        self._hotkey_ok[ok_key] = bool(ok)
        if ok:
            self._hotkey_messages[ok_key] = f"{tr('Клавиша активна')}: {value}"
        else:
            self._hotkey_messages[ok_key] = f"{tr('Не удалось назначить клавишу')}: {error}"

    def _register_hotkeys(self) -> None:
        self._register_one(
            self._hotkey_full,
            self._setting("slx_hotkey_full", DEFAULT_FULL_HOTKEY),
            self._full_hotkey_fired.emit,
            "full",
        )
        self._register_one(
            self._hotkey_bar,
            self._setting("slx_hotkey_bar", DEFAULT_BAR_HOTKEY),
            self._bar_hotkey_fired.emit,
            "bar",
        )
        self._register_one(
            self._hotkey_record,
            self._setting("slx_hotkey_record", DEFAULT_RECORD_HOTKEY),
            self._record_hotkey_fired.emit,
            "record",
        )

    # ---------- снимки ----------
    def _copy_image(self, image: QImage) -> None:
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None and image is not None and not image.isNull():
                clipboard.setImage(image)
        except Exception:
            pass

    def screenshot_full_instant(self) -> None:
        """Горячая клавиша 1: снимок всего экрана сразу в буфер обмена и в папку SlX, без окон."""
        try:
            image = full_screen_copy()
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось сделать снимок экрана')}: {exc}", "warning")
            return
        self._copy_image(image)
        try:
            path = save_image(image, slx_dir())
        except Exception as exc:
            self.notify.emit(f"{tr('Снимок экрана скопирован в буфер обмена, но не сохранён')}: {exc}", "warning")
            self.refresh_recent()
            return
        self.notify.emit(f"{tr('Снимок экрана скопирован в буфер обмена и сохранён')}: {path.name}", "success")
        self.refresh_recent()

    def capture_full(self) -> None:
        try:
            image = full_screen_copy()
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось сделать снимок экрана')}: {exc}", "warning")
            return
        self._open_editor(image)

    def capture_region(self) -> None:
        if self._picker is not None:
            try:
                self._picker.close()
            except Exception:
                pass
            self._picker = None
        try:
            image, geometry = capture_virtual_screen()
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось сделать снимок экрана')}: {exc}", "warning")
            return
        self._region_image = image
        picker = RegionSelector(image, geometry, self)
        picker.selected.connect(self._on_region_selected)
        picker.cancelled.connect(self._on_region_cancelled)
        self._picker = picker
        picker.show_overlay()
        try:
            QApplication.processEvents()
            picker.raise_()
            picker.activateWindow()
            picker.setFocus(Qt.ActiveWindowFocusReason)
        except Exception:
            pass

    def _on_region_selected(self, rect: Any) -> None:
        self._picker = None
        image = getattr(self, "_region_image", None)
        self._region_image = None
        if image is None or image.isNull():
            self.notify.emit(tr("Не удалось сделать снимок области"), "warning")
            return
        crop = image.copy(rect.intersected(image.rect()))
        if crop.isNull() or crop.width() < 2 or crop.height() < 2:
            self.notify.emit(tr("Не удалось сделать снимок области"), "warning")
            return
        try:
            self._open_editor(crop)
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось открыть редактор')}: {exc}", "warning")

    def _on_region_cancelled(self) -> None:
        self._picker = None
        self._region_image = None

    def open_tool(self, tool: str) -> None:
        try:
            image = full_screen_copy()
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось сделать снимок экрана')}: {exc}", "warning")
            return
        if tool == "photo":
            editor = self._open_editor(image)
            QTimer.singleShot(200, editor._start_screen_photo)
            return
        self._open_editor(image, initial_tool=tool)

    def _open_editor(
        self,
        image: QImage,
        file_path: str | Path | None = None,
        initial_tool: str = "none",
    ) -> SlxEditor:
        self._copy_image(image)
        if self._capture_bar is not None and self._capture_bar.isVisible():
            self._capture_bar.hide()
        editor = SlxEditor(
            self.config,
            image,
            parent=None,
            file_path=file_path,
            initial_tool=initial_tool,
            initial_color=self._draw_color,
        )
        editor.saved.connect(self._on_editor_saved)
        editor.color_changed.connect(self._on_editor_color)
        editor.setAttribute(Qt.WA_DeleteOnClose, True)
        self._editor_list.append(editor)
        try:
            editor.show()
            editor.raise_()
            editor.activateWindow()
        except Exception:
            pass
        return editor

    def open_capture_bar(self) -> None:
        if self._capture_bar is not None and self._capture_bar.isVisible():
            self._capture_bar.hide()
            return
        if self._capture_bar is None:
            self._capture_bar = SlxCaptureBar(self)
        self._capture_bar.open_bar()

    def _on_editor_saved(self, *_args: Any) -> None:
        self.refresh_recent()

    def open_folder(self) -> None:
        try:
            folder = slx_dir()
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось открыть папку')}: {exc}", "warning")

    def refresh_recent(self) -> None:
        self._update_folder_label()
        while self._thumbs_grid.count():
            item = self._thumbs_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._thumbs.clear()
        files = list_recent_files(12)
        self._recent_empty.setVisible(not files)
        self._thumbs_host.setVisible(bool(files))
        if not files:
            return
        columns = 4
        for index, path in enumerate(files):
            tile = QToolButton(self._thumbs_host)
            tile.setObjectName("AppCardButton")
            tile.setProperty("_qss_dynamic", True)
            tile.setCursor(Qt.PointingHandCursor)
            tile.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            tile.setIconSize(QSize(THUMB_W, THUMB_H))
            tile.setFixedSize(THUMB_W + 22, THUMB_H + 42)
            tile.setToolTip(str(path))
            pixmap = QPixmap()
            if path.suffix.lower() in (".avi", ".mp4"):
                pixmap = QPixmap(THUMB_W, THUMB_H)
                pixmap.fill(Qt.transparent)
                pixmap = self._video_placeholder(pixmap)
            else:
                img = QImage(str(path))
                if not img.isNull():
                    pixmap = QPixmap.fromImage(img.scaled(THUMB_W, THUMB_H, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            if not pixmap.isNull():
                tile.setIcon(QIcon(pixmap))
            name = path.name
            if len(name) > 24:
                name = name[:10] + "…" + name[-11:]
            tile.setText(name)
            tile.clicked.connect(lambda _=False, p=str(path): self._open_recent(p))
            self._thumbs_grid.addWidget(tile, index // columns, index % columns)
            self._thumbs.append(tile)

    @staticmethod
    def _video_placeholder(pixmap: QPixmap) -> QPixmap:
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor, QPainter

        painter = QPainter(pixmap)
        painter.fillRect(pixmap.rect(), QColor(30, 32, 40))
        painter.setPen(QColor("#f2f2f5"))
        font = painter.font()
        font.setPixelSize(20)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), int(Qt.AlignCenter), "▶ MP4")
        painter.end()
        return pixmap

    def _open_recent(self, file_path: str) -> None:
        path = Path(file_path)
        if not path.exists():
            self.refresh_recent()
            return
        if path.suffix.lower() in (".avi", ".mp4"):
            try:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            except Exception:
                pass
            return
        image = QImage(str(path))
        if image.isNull():
            self.notify.emit(tr("Не удалось открыть файл"), "warning")
            return
        self._open_editor(image, file_path=path)

    # ---------- запись ----------
    def recording_active(self) -> bool:
        return self._recorder.recording

    def toggle_recording(self) -> None:
        """Горячая клавиша записи: начать запись или остановить текущую."""
        if self._recorder.recording:
            self.stop_recording()
        else:
            self.start_recording()

    def _on_fps_changed(self, *_args: Any) -> None:
        try:
            fps = int(self._fps_combo.currentData() or 15)
        except (TypeError, ValueError):
            fps = 15
        self._recorder.fps = float(max(1, min(60, fps)))
        try:
            self.config.update_settings(slx_fps=fps)
        except Exception:
            pass

    def start_recording(self) -> None:
        if self._recorder.recording:
            return
        try:
            fps = int(self._fps_combo.currentData() or 15)
        except (TypeError, ValueError):
            fps = 15
        microphone = self._mic_toggle.isChecked()
        system_audio = self._system_toggle.isChecked()
        self._recorder.set_microphone_enabled(microphone)
        self._recorder.set_system_audio_enabled(system_audio)
        self._bar.set_audio_states(microphone, system_audio)
        try:
            target = self._recorder.start(
                directory=slx_dir(),
                fps=fps,
                system_audio=system_audio,
                microphone=microphone,
            )
        except Exception as exc:
            self._record_status.setText(f"{tr('Не удалось начать запись')}: {exc}")
            self.notify.emit(f"SlX: {tr('Не удалось начать запись')}: {exc}", "warning")
            return
        interval = max(1, int(round(1000.0 / max(1, fps))))
        self._rec_timer.setInterval(interval)
        self._rec_timer.start()
        self._rec_ui_timer.start()
        self._record_status.setText(f"{tr('Идёт запись')}: {target.name}")
        self._update_record_ui()
        self._bar.show_bar()
        if self._capture_bar is not None:
            self._capture_bar.sync_from_page()
        self.notify.emit(tr("SlX: запись экрана началась"), "info")

    def _record_tick(self) -> None:
        try:
            self._recorder.capture_frame()
        except Exception as exc:
            self._record_status.setText(f"{tr('Ошибка записи')}: {exc}")
            self.stop_recording()

    def _update_record_ui(self) -> None:
        elapsed = self._recorder.elapsed_seconds() if self._recorder.recording else 0.0
        total = max(0, int(elapsed))
        self._record_timer_label.setText(f"{total // 60:02d}:{total % 60:02d}")
        if self._recorder.recording:
            self._bar.set_elapsed(elapsed)

    def stop_recording(self) -> None:
        was_recording = self._recorder.recording
        self._rec_timer.stop()
        self._rec_ui_timer.stop()
        try:
            path = self._recorder.stop()
        except Exception as exc:
            path = None
            self._record_status.setText(f"{tr('Ошибка записи')}: {exc}")
        self._bar.hide_bar()
        self._record_timer_label.setText("00:00")
        if path is not None:
            self._record_status.setText(f"{tr('Запись сохранена')}: {path.name}")
            if was_recording:
                self.notify.emit(f"SlX: {tr('запись сохранена')} — {path.name}", "success")
        if self._capture_bar is not None:
            self._capture_bar.sync_from_page()
        self.refresh_recent()

    # ---------- служебное ----------
    def reload_from_config(self) -> None:
        try:
            set_save_directory(self.config.settings().get("slx_save_dir") or "")
        except Exception:
            set_save_directory("")
        try:
            fps = int(self.config.settings().get("slx_fps") or 15)
        except (TypeError, ValueError):
            fps = 15
        index = self._fps_combo.findData(fps)
        if index >= 0:
            self._fps_combo.blockSignals(True)
            self._fps_combo.setCurrentIndex(index)
            self._fps_combo.blockSignals(False)
        microphone = self._setting_bool("slx_record_mic", True)
        system_audio = self._setting_bool("slx_record_system", True)
        self._mic_toggle.blockSignals(True)
        self._mic_toggle.setChecked(microphone)
        self._mic_toggle.blockSignals(False)
        self._system_toggle.blockSignals(True)
        self._system_toggle.setChecked(system_audio)
        self._system_toggle.blockSignals(False)
        self._recorder.set_microphone_enabled(microphone)
        self._recorder.set_system_audio_enabled(system_audio)
        full = self._setting("slx_hotkey_full", DEFAULT_FULL_HOTKEY)
        bar = self._setting("slx_hotkey_bar", DEFAULT_BAR_HOTKEY)
        record = self._setting("slx_hotkey_record", DEFAULT_RECORD_HOTKEY)
        if self._hotkey_full_button.hotkey_text() != full:
            self._hotkey_full_button.set_hotkey(full)
        if self._hotkey_bar_button.hotkey_text() != bar:
            self._hotkey_bar_button.set_hotkey(bar)
        if self._hotkey_record_button.hotkey_text() != record:
            self._hotkey_record_button.set_hotkey(record)
        self._register_hotkeys()
        self.refresh_recent()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        return

    def shutdown(self) -> None:
        try:
            if self._recorder.recording:
                self.stop_recording()
        except Exception:
            pass
        for hotkey in (self._hotkey_full, self._hotkey_bar, self._hotkey_record):
            try:
                hotkey.unregister()
            except Exception:
                pass
        try:
            self._bar.hide_bar()
            self._bar.close()
        except Exception:
            pass
        if self._capture_bar is not None:
            try:
                self._capture_bar.hide()
                self._capture_bar.close()
            except Exception:
                pass
            self._capture_bar = None
        for editor in list(self._editor_list):
            try:
                editor.close()
            except Exception:
                pass
        self._editor_list.clear()
