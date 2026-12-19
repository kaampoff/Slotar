"""Страница настроек: обновления, запуск, данные, горячие клавиши и информация."""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core import autostart as autostart_lib
from core import backup as backup_lib
from core import diagnostics as diagnostics_lib
from core.autoclicker import parse_hotkey
from core.paths import data_dir, logs_dir, resource
from core.themes import resolve_colors
from core.updater import releases_page_url
from core.version import APP_NAME, APP_TAGLINE, AUTHOR, DISCORD_URL, GITHUB_REPO, __version__
from ui.effects import BACKGROUND_PRESETS
from ui.widgets import ToggleSwitch, confirm, hline


def _plain_notes(notes: str, limit: int = 500) -> str:
    text = re.sub(r"<!--.*?-->", "", str(notes or ""), flags=re.DOTALL).strip()
    text = re.sub(r"(?m)^#{1,6}\s*", "", text)
    text = text.replace("**", "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class SettingsPage(QWidget):
    update_check_requested = Signal()
    update_install_requested = Signal()
    backup_imported = Signal()
    autoclicker_hotkey_changed = Signal(str)
    effects_changed = Signal()
    notify = Signal(str, str)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._update_state = "idle"
        self._update_payload: dict[str, Any] = {}
        self._update_info: dict[str, Any] | None = None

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

        title = QLabel("Настройки", content)
        title.setObjectName("H1")
        self._content_layout.addWidget(title)

        self._hotkey_timer = QTimer(self)
        self._hotkey_timer.setSingleShot(True)
        self._hotkey_timer.setInterval(450)
        self._hotkey_timer.timeout.connect(self._save_hotkey)
        self._refreshing = False

        self._build_updates_card(content)
        self._build_behavior_card(content)
        self._build_effects_card(content)
        self._build_data_card(content)
        self._build_backup_card(content)
        self._build_diagnostics_card(content)
        self._build_about_card(content)
        self._content_layout.addStretch(1)

        self.refresh_from_config()
        self.set_update_state("idle", {})

    # ---------- конструктор карточек ----------
    def _make_card(self, parent: QWidget, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 15, 18, 16)
        card_layout.setSpacing(11)
        title_label = QLabel(title, card)
        title_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        card_layout.addWidget(title_label)
        card_layout.addWidget(hline(card))
        return card, card_layout

    @staticmethod
    def _switch_row(parent: QWidget, title: str, description: str, switch: ToggleSwitch) -> QWidget:
        row = QWidget(parent)
        row.setObjectName("Transparent")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(14)
        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        title_label = QLabel(title, row)
        title_label.setStyleSheet("font-weight: 600;")
        title_label.setWordWrap(True)
        text_col.addWidget(title_label)
        if description:
            desc_label = QLabel(description, row)
            desc_label.setObjectName("Small")
            desc_label.setWordWrap(True)
            text_col.addWidget(desc_label)
        layout.addLayout(text_col, 1)
        switch.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(switch, 0, Qt.AlignVCenter)
        return row

    # ---------- обновления ----------
    def _build_updates_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Обновления")
        version_row = QHBoxLayout()
        self._version_label = QLabel(f"Версия {__version__}", card)
        self._version_label.setStyleSheet("font-weight: 600;")
        version_row.addWidget(self._version_label)
        version_row.addStretch(1)
        repo_label = QLabel(f"github.com/{GITHUB_REPO}", card)
        repo_label.setObjectName("Small")
        version_row.addWidget(repo_label)
        layout.addLayout(version_row)

        self._update_status = QLabel("", card)
        self._update_status.setWordWrap(True)
        self._update_status.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(self._update_status)
        self._update_sub = QLabel("", card)
        self._update_sub.setObjectName("Muted")
        self._update_sub.setWordWrap(True)
        layout.addWidget(self._update_sub)
        self._update_notes = QLabel("", card)
        self._update_notes.setObjectName("Small")
        self._update_notes.setWordWrap(True)
        self._update_notes.setVisible(False)
        layout.addWidget(self._update_notes)
        self._update_progress = QProgressBar(card)
        self._update_progress.setRange(0, 100)
        self._update_progress.setValue(0)
        self._update_progress.setTextVisible(False)
        self._update_progress.setVisible(False)
        layout.addWidget(self._update_progress)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._check_btn = QPushButton("Проверить обновления", card)
        self._check_btn.setObjectName("Secondary")
        self._check_btn.setCursor(Qt.PointingHandCursor)
        self._check_btn.clicked.connect(self.update_check_requested.emit)
        buttons.addWidget(self._check_btn)
        self._install_btn = QPushButton("Скачать и установить", card)
        self._install_btn.setObjectName("Primary")
        self._install_btn.setCursor(Qt.PointingHandCursor)
        self._install_btn.clicked.connect(self.update_install_requested.emit)
        self._install_btn.setVisible(False)
        buttons.addWidget(self._install_btn)
        self._release_btn = QPushButton("Открыть на GitHub", card)
        self._release_btn.setObjectName("Ghost")
        self._release_btn.setCursor(Qt.PointingHandCursor)
        self._release_btn.clicked.connect(self._open_release_page)
        buttons.addWidget(self._release_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self._auto_update_switch = ToggleSwitch(card)
        self._auto_update_switch.toggled.connect(self._on_auto_update_toggled)
        layout.addWidget(
            self._switch_row(
                card,
                "Проверять обновления при запуске",
                "Показывать плашку обновления на главной.",
                self._auto_update_switch,
            )
        )
        self._content_layout.addWidget(card)

    def _open_release_page(self) -> None:
        info = self._update_info
        url = str(info.get("html_url")) if info and info.get("html_url") else releases_page_url(GITHUB_REPO)
        QDesktopServices.openUrl(QUrl(url))

    def _on_auto_update_toggled(self, checked: bool) -> None:
        self.config.update_settings(check_updates=bool(checked))

    def set_update_state(self, state: str, payload: dict[str, Any] | None = None) -> None:
        payload = dict(payload or {})
        self._update_state = state
        self._update_payload = payload
        if state == "available":
            self._update_info = payload.get("info") or payload
        elif state == "downloading" and payload.get("info"):
            self._update_info = payload["info"]
        elif state == "idle":
            self._update_info = None

        info = self._update_info or {}
        c = resolve_colors(self._theme or {})
        accent = c.get("accent", "#ff4d3d")
        success = c.get("success", "#2ee6a6")
        danger = c.get("danger", "#ff5c7a")
        warning = c.get("warning", "#ffd166")
        text_color = c.get("text", "#ffffff")

        self._check_btn.setEnabled(True)
        self._check_btn.setText("Проверить обновления")
        self._install_btn.setVisible(False)
        self._install_btn.setEnabled(True)
        self._install_btn.setText("Скачать и установить")
        self._update_progress.setVisible(False)
        self._update_notes.setVisible(False)
        self._update_sub.setText("")
        self._update_sub.setVisible(False)

        if state == "idle":
            status = "Обновления не проверялись"
            color = text_color
            self._release_btn.setVisible(False)
        elif state == "checking":
            status = "Проверяем обновления…"
            color = accent
            self._check_btn.setEnabled(False)
            self._check_btn.setText("Проверяем…")
            self._release_btn.setVisible(False)
        elif state == "available":
            version = str(info.get("version") or "")
            status = f"Доступно обновление {version}"
            size = info.get("size") or 0
            size_text = f" · {size / (1024 * 1024):.1f} МБ" if size else ""
            self._update_sub.setText(f"Установлена версия {__version__}{size_text}.")
            self._update_sub.setVisible(True)
            color = accent
            notes = _plain_notes(str(info.get("notes") or ""))
            if notes:
                self._update_notes.setText(notes)
                self._update_notes.setVisible(True)
            self._install_btn.setVisible(True)
            self._check_btn.setText("Проверить ещё раз")
            self._release_btn.setVisible(True)
        elif state == "uptodate":
            status = f"Установлена последняя версия ({__version__})"
            color = success
            self._release_btn.setVisible(True)
        elif state == "downloading":
            downloaded = int(payload.get("downloaded") or 0)
            total = int(payload.get("total") or info.get("size") or 0)
            percent = int(downloaded * 100 / total) if total else 0
            status = f"Загрузка… {percent}%"
            color = accent
            self._update_progress.setVisible(True)
            self._update_progress.setValue(max(0, min(100, percent)))
            self._check_btn.setEnabled(False)
            self._install_btn.setVisible(True)
            self._install_btn.setEnabled(False)
            self._install_btn.setText("Загрузка…")
            self._release_btn.setVisible(False)
        elif state == "installing":
            status = "Устанавливаем обновление…"
            self._update_sub.setText("Slotar перезапустится автоматически.")
            self._update_sub.setVisible(True)
            color = warning
            self._update_progress.setVisible(True)
            self._update_progress.setValue(100)
            self._check_btn.setEnabled(False)
            self._install_btn.setVisible(True)
            self._install_btn.setEnabled(False)
            self._install_btn.setText("Установка…")
            self._release_btn.setVisible(False)
        elif state == "error":
            status = str(payload.get("message") or "Не удалось проверить обновление")
            sub = "Проверьте соединение и попробуйте ещё раз." if not payload.get("info") else "Проверьте соединение и повторите загрузку."
            self._update_sub.setText(sub)
            self._update_sub.setVisible(True)
            color = danger
            self._release_btn.setVisible(True)
            if payload.get("info"):
                self._install_btn.setVisible(True)
                self._install_btn.setText("Повторить загрузку")
        else:
            status = "Обновления не проверялись"
            color = text_color

        self._update_status.setText(status)
        self._update_status.setStyleSheet(f"font-weight: 700; font-size: 14px; color: {color};")
        self._update_notes.setStyleSheet(
            f"background-color: {c.get('panel_alt', '#1a1d28')}; color: {c.get('text_muted', '#8d96ad')}; "
            "border-radius: 8px; padding: 9px 11px; border: none;"
        )

    # ---------- запуск и поведение ----------
    def _build_behavior_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Запуск и поведение")
        self._autostart_switch = ToggleSwitch(card)
        self._autostart_switch.toggled.connect(self._on_autostart_toggled)
        layout.addWidget(
            self._switch_row(
                card,
                "Запускать Slotar при входе в Windows",
                "Отмеченные приложения и сценарии стартуют автоматически.",
                self._autostart_switch,
            )
        )
        layout.addWidget(hline(card))
        self._tray_switch = ToggleSwitch(card)
        self._tray_switch.toggled.connect(lambda checked: self.config.update_settings(minimize_to_tray=bool(checked)))
        layout.addWidget(self._switch_row(card, "Сворачивать в трей по крестику", "", self._tray_switch))
        layout.addWidget(hline(card))
        self._notify_switch = ToggleSwitch(card)
        self._notify_switch.toggled.connect(lambda checked: self.config.update_settings(tray_notifications=bool(checked)))
        layout.addWidget(self._switch_row(card, "Показывать уведомления в трее", "", self._notify_switch))
        layout.addWidget(hline(card))
        self._soft_close_switch = ToggleSwitch(card)
        self._soft_close_switch.toggled.connect(lambda checked: self.config.update_settings(soft_close=bool(checked)))
        layout.addWidget(
            self._switch_row(
                card,
                "Мягкое закрытие приложений",
                "Сначала закрывает окна, затем завершает оставшиеся процессы.",
                self._soft_close_switch,
            )
        )
        self._content_layout.addWidget(card)

    def _on_autostart_toggled(self, checked: bool) -> None:
        if checked:
            ok, message = autostart_lib.enable_autostart()
        else:
            ok, message = autostart_lib.disable_autostart()
        if ok:
            self.config.update_settings(run_at_startup=bool(checked))
            self.notify.emit(message, "success")
        else:
            self._autostart_switch.set_checked_silent(not checked)
            self.notify.emit(f"Не удалось изменить автозапуск: {message}", "error")

    # ---------- оформление и анимации ----------
    def _build_effects_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Оформление и анимации")
        desc = QLabel(
            "Анимированный фон, снег, гирлянда и плавные переходы между разделами. "
            "Всё можно включить и выключить в любой момент; по умолчанию анимации отключены.",
            card,
        )
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        self._animations_switch = ToggleSwitch(card)
        self._animations_switch.toggled.connect(self._on_effects_changed)
        layout.addWidget(
            self._switch_row(
                card,
                "Анимации и эффекты",
                "Главный переключатель для фона, снега, гирлянды и переходов.",
                self._animations_switch,
            )
        )
        layout.addWidget(hline(card))

        preset_row = QWidget(card)
        preset_row.setObjectName("Transparent")
        preset_layout = QHBoxLayout(preset_row)
        preset_layout.setContentsMargins(0, 2, 0, 2)
        preset_layout.setSpacing(14)
        preset_text = QVBoxLayout()
        preset_text.setSpacing(1)
        preset_title = QLabel("Фон окна", preset_row)
        preset_title.setStyleSheet("font-weight: 600;")
        preset_text.addWidget(preset_title)
        preset_hint = QLabel("24 анимированных пресета или спокойный статичный фон.", preset_row)
        preset_hint.setObjectName("Small")
        preset_text.addWidget(preset_hint)
        preset_layout.addLayout(preset_text, 1)
        self._preset_combo = QComboBox(preset_row)
        self._preset_combo.setMinimumWidth(250)
        for preset_id, preset_name in BACKGROUND_PRESETS:
            self._preset_combo.addItem(preset_name, preset_id)
        self._preset_combo.currentIndexChanged.connect(self._on_effects_changed)
        preset_layout.addWidget(self._preset_combo, 0, Qt.AlignVCenter)
        layout.addWidget(preset_row)
        layout.addWidget(hline(card))

        intensity_row = QWidget(card)
        intensity_row.setObjectName("Transparent")
        intensity_layout = QHBoxLayout(intensity_row)
        intensity_layout.setContentsMargins(0, 2, 0, 2)
        intensity_layout.setSpacing(14)
        intensity_title = QLabel("Интенсивность", intensity_row)
        intensity_title.setStyleSheet("font-weight: 600;")
        intensity_layout.addWidget(intensity_title, 1)
        self._intensity_slider = QSlider(Qt.Horizontal, intensity_row)
        self._intensity_slider.setRange(0, 100)
        self._intensity_slider.setSingleStep(5)
        self._intensity_slider.setMinimumWidth(190)
        self._intensity_slider.valueChanged.connect(self._on_effects_changed)
        intensity_layout.addWidget(self._intensity_slider, 0, Qt.AlignVCenter)
        self._intensity_label = QLabel("60%", intensity_row)
        self._intensity_label.setObjectName("Small")
        self._intensity_label.setMinimumWidth(42)
        self._intensity_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        intensity_layout.addWidget(self._intensity_label)
        layout.addWidget(intensity_row)

        self._snow_switch = ToggleSwitch(card)
        self._snow_switch.toggled.connect(self._on_effects_changed)
        layout.addWidget(self._switch_row(card, "Снег", "Падающие снежинки поверх окна.", self._snow_switch))
        self._garland_switch = ToggleSwitch(card)
        self._garland_switch.toggled.connect(self._on_effects_changed)
        layout.addWidget(
            self._switch_row(card, "Гирлянда", "Работающие лампочки по верхнему краю окна в цветах темы.", self._garland_switch)
        )
        self._transitions_switch = ToggleSwitch(card)
        self._transitions_switch.toggled.connect(self._on_effects_changed)
        layout.addWidget(
            self._switch_row(card, "Плавные переходы", "Плавное появление разделов при переключении.", self._transitions_switch)
        )
        self._content_layout.addWidget(card)

    def _on_effects_changed(self, *_: Any) -> None:
        if self._refreshing:
            return
        self._intensity_label.setText(f"{int(self._intensity_slider.value())}%")
        self.config.update_settings(
            animation_enabled=bool(self._animations_switch.isChecked()),
            animation_preset=str(self._preset_combo.currentData() or "static"),
            animation_intensity=int(self._intensity_slider.value()),
            animation_snow=bool(self._snow_switch.isChecked()),
            animation_garland=bool(self._garland_switch.isChecked()),
            animation_transitions=bool(self._transitions_switch.isChecked()),
        )
        self.effects_changed.emit()

    def refresh_autostart_state(self) -> None:
        actual = autostart_lib.is_autostart_enabled()
        self._autostart_switch.set_checked_silent(actual)
        if bool(self.config.settings().get("run_at_startup")) != actual:
            self.config.update_settings(run_at_startup=actual)

    def refresh_from_config(self) -> None:
        s = self.config.settings()
        self._refreshing = True
        try:
            self.refresh_autostart_state()
            self._tray_switch.set_checked_silent(bool(s.get("minimize_to_tray", True)))
            self._notify_switch.set_checked_silent(bool(s.get("tray_notifications", True)))
            self._soft_close_switch.set_checked_silent(bool(s.get("soft_close", True)))
            self._auto_update_switch.set_checked_silent(bool(s.get("check_updates", True)))
            self._animations_switch.set_checked_silent(bool(s.get("animation_enabled", False)))
            self._snow_switch.set_checked_silent(bool(s.get("animation_snow", False)))
            self._garland_switch.set_checked_silent(bool(s.get("animation_garland", False)))
            self._transitions_switch.set_checked_silent(bool(s.get("animation_transitions", True)))
            preset_id = str(s.get("animation_preset") or "static")
            idx = self._preset_combo.findData(preset_id)
            self._preset_combo.blockSignals(True)
            self._preset_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._preset_combo.blockSignals(False)
            try:
                intensity = int(s.get("animation_intensity") or 60)
            except (TypeError, ValueError):
                intensity = 60
            intensity = max(0, min(100, intensity))
            self._intensity_slider.blockSignals(True)
            self._intensity_slider.setValue(intensity)
            self._intensity_slider.blockSignals(False)
            self._intensity_label.setText(f"{intensity}%")
            self._hotkey_timer.stop()
            hotkey = str(s.get("autoclicker_hotkey") or "")
            self._hotkey_edit.blockSignals(True)
            self._hotkey_edit.setKeySequence(QKeySequence(hotkey) if hotkey else QKeySequence())
            self._hotkey_edit.blockSignals(False)
        finally:
            self._refreshing = False

    # ---------- данные и горячие клавиши ----------
    def _build_data_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Данные и горячие клавиши")
        path_row = QHBoxLayout()
        path_row.setSpacing(10)
        folder_label = QLabel("Папка данных", card)
        folder_label.setStyleSheet("font-weight: 600;")
        path_row.addWidget(folder_label)
        self._path_label = QLabel(str(data_dir()), card)
        self._path_label.setObjectName("PathEdit")
        self._path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path_row.addWidget(self._path_label, 1)
        open_btn = QPushButton("Открыть", card)
        open_btn.setObjectName("Secondary")
        open_btn.setCursor(Qt.PointingHandCursor)
        open_btn.clicked.connect(lambda: self._open_path(data_dir()))
        path_row.addWidget(open_btn)
        layout.addLayout(path_row)

        layout.addWidget(hline(card))
        shortcuts = [
            ("Ctrl + 1…6", "Разделы"),
            ("Ctrl + N", "Новое приложение"),
            ("Ctrl + F", "Поиск на главной"),
            ("Ctrl + K", "Поиск в библиотеке"),
            ("F5", "Проверить обновления"),
            ("Esc", "Сбросить фильтр"),
        ]
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(7)
        for index, (keys, action) in enumerate(shortcuts):
            key_label = QLabel(keys, card)
            key_label.setObjectName("Badge")
            key_label.setProperty("tone", "info")
            key_label.setAlignment(Qt.AlignCenter)
            key_label.setStyleSheet("font-family: Consolas, monospace; font-size: 11px; font-weight: 600; padding: 3px 8px;")
            act_label = QLabel(action, card)
            act_label.setObjectName("Small")
            grid.addWidget(key_label, index // 2, (index % 2) * 2)
            grid.addWidget(act_label, index // 2, (index % 2) * 2 + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)
        layout.addWidget(hline(card))

        hotkey_row = QWidget(card)
        hotkey_row.setObjectName("Transparent")
        hotkey_layout = QHBoxLayout(hotkey_row)
        hotkey_layout.setContentsMargins(0, 2, 0, 2)
        hotkey_layout.setSpacing(14)
        hotkey_text = QVBoxLayout()
        hotkey_text.setSpacing(1)
        hotkey_title = QLabel("Автокликер: запуск и остановка", hotkey_row)
        hotkey_title.setStyleSheet("font-weight: 600;")
        hotkey_text.addWidget(hotkey_title)
        hotkey_hint = QLabel("Нажмите сочетание клавиш (например, F6 или Ctrl+Alt+K). Пусто — без горячей клавиши.", hotkey_row)
        hotkey_hint.setObjectName("Small")
        hotkey_hint.setWordWrap(True)
        hotkey_text.addWidget(hotkey_hint)
        hotkey_layout.addLayout(hotkey_text, 1)
        self._hotkey_edit = QKeySequenceEdit(hotkey_row)
        self._hotkey_edit.setMinimumWidth(180)
        try:
            self._hotkey_edit.setMaximumSequenceLength(1)
        except Exception:
            pass
        self._hotkey_edit.keySequenceChanged.connect(self._on_hotkey_sequence_changed)
        if hasattr(self._hotkey_edit, "editingFinished"):
            self._hotkey_edit.editingFinished.connect(self._save_hotkey)
        hotkey_layout.addWidget(self._hotkey_edit, 0, Qt.AlignVCenter)
        layout.addWidget(hotkey_row)
        self._content_layout.addWidget(card)

    def _on_hotkey_sequence_changed(self, *_: Any) -> None:
        if self._refreshing:
            return
        self._hotkey_timer.start()

    def _save_hotkey(self) -> None:
        if self._refreshing:
            return
        self._hotkey_timer.stop()
        seq = self._hotkey_edit.keySequence()
        text = "" if seq.isEmpty() else seq.toString(QKeySequence.PortableText)
        current = str(self.config.settings().get("autoclicker_hotkey") or "")
        if text == current:
            return
        if text:
            try:
                parse_hotkey(text)
            except ValueError as exc:
                self.notify.emit(f"Не удалось назначить клавишу: {exc}", "warning")
                self._refreshing = True
                try:
                    self._hotkey_edit.setKeySequence(QKeySequence(current) if current else QKeySequence())
                finally:
                    self._refreshing = False
                return
        self.config.update_settings(autoclicker_hotkey=text)
        self.autoclicker_hotkey_changed.emit(text)

    def _open_path(self, path: Path) -> None:
        try:
            target = Path(path)
            if target.exists():
                os.startfile(str(target))  # type: ignore[attr-defined]
            else:
                self.notify.emit(f"Папка ещё не создана: {target}", "info")
        except Exception as exc:
            self.notify.emit(f"Не удалось открыть папку: {exc}", "error")

    # ---------- резервная копия ----------
    def _build_backup_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Резервная копия")
        desc = QLabel(
            "Приложения, сценарии, настройки и ваши темы в одном файле. "
            "Перед импортом Slotar автоматически сохраняет копию текущей конфигурации.",
            card,
        )
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        row = QHBoxLayout()
        row.setSpacing(8)
        export_btn = QPushButton("Экспортировать настройки", card)
        export_btn.setObjectName("Secondary")
        export_btn.setCursor(Qt.PointingHandCursor)
        export_btn.clicked.connect(self._export_backup)
        import_btn = QPushButton("Импортировать настройки", card)
        import_btn.setObjectName("Secondary")
        import_btn.setCursor(Qt.PointingHandCursor)
        import_btn.clicked.connect(self._import_backup)
        row.addWidget(export_btn)
        row.addWidget(import_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self._backup_status = QLabel("", card)
        self._backup_status.setObjectName("Small")
        self._backup_status.setWordWrap(True)
        self._backup_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._backup_status.setVisible(False)
        layout.addWidget(self._backup_status)
        self._content_layout.addWidget(card)

    def _set_backup_status(self, text: str, error: bool = False) -> None:
        c = resolve_colors(self._theme or {})
        color = c.get("danger", "#ff5c7a") if error else c.get("success", "#2ee6a6")
        self._backup_status.setText(text)
        self._backup_status.setStyleSheet(f"color: {color}; font-size: 12px;")
        self._backup_status.setVisible(True)

    def _documents_dir(self) -> Path:
        raw = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        path = Path(raw) if raw else Path.home()
        return path if path.exists() else Path.home()

    def _export_backup(self) -> None:
        default = self._documents_dir() / f"Slotar-backup-{datetime.now().strftime('%Y-%m-%d')}.json"
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить резервную копию",
            str(default),
            "Резервная копия Slotar (*.json);;Все файлы (*.*)",
        )
        if not filename:
            return
        try:
            path = backup_lib.export_backup(filename, self.config)
        except Exception as exc:
            self._set_backup_status(f"Не удалось сохранить копию: {exc}", error=True)
            self.notify.emit(f"Не удалось сохранить копию: {exc}", "error")
            return
        self._set_backup_status(f"Копия сохранена: {path}")
        self.notify.emit(f"Резервная копия сохранена: {path.name}", "success")

    def _import_backup(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Импортировать резервную копию",
            str(self._documents_dir()),
            "Резервная копия Slotar (*.json);;Все файлы (*.*)",
        )
        if not filename:
            return
        if not confirm(
            self,
            "Импортировать настройки?",
            "Текущие приложения, сценарии, настройки и пользовательские темы будут заменены данными из файла. "
            "Перед заменой Slotar сохранит резервную копию текущей конфигурации.",
            confirm_text="Импортировать",
        ):
            return
        try:
            result = backup_lib.import_backup(filename, self.config)
        except Exception as exc:
            self._set_backup_status(f"Не удалось импортировать копию: {exc}", error=True)
            self.notify.emit(f"Не удалось импортировать копию: {exc}", "error")
            return
        self._set_backup_status(
            f"Импортировано: приложений {result['apps']}, сценариев {result['scenarios']}, тем {result['themes']}."
        )
        self.notify.emit("Настройки и темы импортированы", "success")
        self.backup_imported.emit()

    # ---------- диагностика ----------
    def _build_diagnostics_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Диагностика")
        desc = QLabel(
            "Если Slotar завис или работает неправильно, соберите лог: сведения о системе, "
            "текущие операции, журналы и отчёты о зависаниях попадут в один архив.",
            card,
        )
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        row = QHBoxLayout()
        row.setSpacing(8)
        collect_btn = QPushButton("Собрать лог", card)
        collect_btn.setObjectName("Primary")
        collect_btn.setCursor(Qt.PointingHandCursor)
        collect_btn.clicked.connect(self._collect_log)
        open_logs_btn = QPushButton("Открыть папку логов", card)
        open_logs_btn.setObjectName("Secondary")
        open_logs_btn.setCursor(Qt.PointingHandCursor)
        open_logs_btn.clicked.connect(lambda: self._open_path(logs_dir()))
        row.addWidget(collect_btn)
        row.addWidget(open_logs_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self._diag_status = QLabel("", card)
        self._diag_status.setObjectName("Small")
        self._diag_status.setWordWrap(True)
        self._diag_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._diag_status.setVisible(False)
        layout.addWidget(self._diag_status)
        self._content_layout.addWidget(card)

    def _collect_log(self) -> None:
        try:
            path = diagnostics_lib.collect_report(self.config)
        except Exception as exc:
            self._diag_status.setText(f"Не удалось собрать лог: {exc}")
            self._diag_status.setStyleSheet(f"color: {resolve_colors(self._theme or {}).get('danger', '#ff5c7a')}; font-size: 12px;")
            self._diag_status.setVisible(True)
            self.notify.emit(f"Не удалось собрать лог: {exc}", "error")
            return
        self._diag_status.setText(f"Лог собран: {path}")
        self._diag_status.setStyleSheet(f"color: {resolve_colors(self._theme or {}).get('success', '#2ee6a6')}; font-size: 12px;")
        self._diag_status.setVisible(True)
        self.notify.emit(f"Лог собран: {path.name}", "success")

    # ---------- о программе ----------
    def _build_about_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "О программе")
        about_row = QHBoxLayout()
        about_row.setSpacing(14)
        logo = QLabel(card)
        logo.setFixedSize(56, 56)
        logo.setAlignment(Qt.AlignCenter)
        png = resource("app.png")
        if png.exists():
            from PySide6.QtGui import QPixmap

            logo.setPixmap(QPixmap(str(png)).scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        about_row.addWidget(logo)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        name_row = QHBoxLayout()
        name_label = QLabel(APP_NAME, card)
        name_label.setStyleSheet("font-size: 16px; font-weight: 800;")
        ver_label = QLabel(f"v{__version__}", card)
        ver_label.setObjectName("VerPill")
        name_row.addWidget(name_label)
        name_row.addWidget(ver_label)
        name_row.addStretch(1)
        text_col.addLayout(name_row)
        desc = QLabel(f"{APP_TAGLINE}.", card)
        desc.setObjectName("Small")
        text_col.addWidget(desc)
        author = QLabel(f"Автор: {AUTHOR}  ·  MIT", card)
        author.setObjectName("FieldHint")
        text_col.addWidget(author)
        about_row.addLayout(text_col, 1)
        layout.addLayout(about_row)

        links = QHBoxLayout()
        links.setSpacing(8)
        discord_btn = QPushButton("Discord", card)
        discord_btn.setObjectName("Secondary")
        discord_btn.setCursor(Qt.PointingHandCursor)
        discord_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(DISCORD_URL)))
        discord_btn.setToolTip(DISCORD_URL)
        links.addWidget(discord_btn)
        github_btn = QPushButton("GitHub", card)
        github_btn.setObjectName("Secondary")
        github_btn.setCursor(Qt.PointingHandCursor)
        github_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{GITHUB_REPO}")))
        github_btn.setToolTip(f"https://github.com/{GITHUB_REPO}")
        links.addWidget(github_btn)
        links.addStretch(1)
        layout.addLayout(links)
        self._content_layout.addWidget(card)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        if self._update_state:
            self.set_update_state(self._update_state, self._update_payload)
