"""Диалоги Slotar: редактирование приложения, сценария и темы."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.app_scanner import resolve_shortcut
from core.config import APP_CATEGORIES, default_process_for_path, prettify_name
from core.themes import COLOR_KEYS, COLOR_LABELS, normalize_hex, normalize_theme, resolve_colors
from ui.icons import SCENARIO_ICONS, IconButton, glyph_pixmap
from ui.theme_preview import ThemePreview
from ui.widgets import ToggleSwitch, enable_dark_titlebar, fade_in_window


class _BaseDialog(QDialog):
    def __init__(self, parent: QWidget | None, title: str, dark: bool = True, width: int = 600, height: int = 0) -> None:
        super().__init__(parent)
        self._dark = dark
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(width)
        if height:
            self.resize(width, height)
        self._error = QLabel("", self)
        self._error.setStyleSheet("color: #ff6b7f; font-size: 12px; font-weight: 600;")
        self._error.setWordWrap(True)
        self._error.setVisible(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        enable_dark_titlebar(self, self._dark)
        fade_in_window(self)

    def show_error(self, text: str) -> None:
        self._error.setText(text)
        self._error.setVisible(bool(text))

    def _footer(self, ok_text: str) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addWidget(self._error, 1)
        cancel = QPushButton("Отмена", self)
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        ok = QPushButton(ok_text, self)
        ok.setObjectName("Primary")
        ok.setDefault(True)
        ok.clicked.connect(self._try_accept)
        footer.addWidget(cancel)
        footer.addWidget(ok)
        return footer

    def _try_accept(self) -> None:
        if self.validate():
            self.accept()

    def validate(self) -> bool:  # pragma: no cover - переопределяется
        return True


class AppEditorDialog(_BaseDialog):
    def __init__(
        self,
        parent: QWidget | None,
        app: dict[str, Any] | None = None,
        dark: bool = True,
        theme: dict[str, Any] | None = None,
    ) -> None:
        editing = app is not None
        super().__init__(parent, "Изменить приложение" if editing else "Новое приложение", dark=dark, width=600)
        self._app = dict(app or {})
        self._theme = theme or {}
        self._auto_process = not editing or not self._app.get("process")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Изменить приложение" if editing else "Добавить приложение", self)
        title.setObjectName("DialogTitle")
        layout.addWidget(title)
        subtitle = QLabel("Запускается и закрывается по нажатию на плитку.", self)
        subtitle.setObjectName("Muted")
        layout.addWidget(subtitle)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)

        def label(text: str, row: int, col: int = 0) -> None:
            lbl = QLabel(text, self)
            lbl.setObjectName("FieldLabel")
            grid.addWidget(lbl, row, col)

        label("Название", 0)
        self._name = QLineEdit(self)
        self._name.setPlaceholderText("Например, Steam")
        grid.addWidget(self._name, 1, 0, 1, 3)

        label("Путь к программе", 2)
        self._path = QLineEdit(self)
        self._path.setObjectName("PathEdit")
        self._path.setPlaceholderText(r"C:\Program Files\App\app.exe")
        browse = QPushButton("Обзор…", self)
        browse.setObjectName("Secondary")
        browse.clicked.connect(self._browse_file)
        grid.addWidget(self._path, 3, 0, 1, 2)
        grid.addWidget(browse, 3, 2)

        label("Аргументы запуска", 4, 0)
        label("Имя процесса (через запятую)", 4, 1)
        self._args = QLineEdit(self)
        self._args.setPlaceholderText("Необязательно")
        self._process = QLineEdit(self)
        self._process.setPlaceholderText("app.exe")
        self._process.textEdited.connect(self._process_edited)
        grid.addWidget(self._args, 5, 0)
        grid.addWidget(self._process, 5, 1)

        label("Категория", 6, 0)
        label("Закрытие", 6, 1)
        self._category = QComboBox(self)
        self._category.setEditable(True)
        self._category.addItems(APP_CATEGORIES)
        self._close_mode = QComboBox(self)
        self._close_mode.addItem("Мягкое - рекомендуется", "soft")
        self._close_mode.addItem("Принудительное", "force")
        grid.addWidget(self._category, 7, 0)
        grid.addWidget(self._close_mode, 7, 1)

        label("Рабочая папка", 8, 0)
        self._workdir = QLineEdit(self)
        self._workdir.setObjectName("PathEdit")
        self._workdir.setPlaceholderText("Папка программы")
        browse_dir = QPushButton("Выбрать…", self)
        browse_dir.setObjectName("Secondary")
        browse_dir.clicked.connect(self._browse_dir)
        grid.addWidget(self._workdir, 9, 0)
        grid.addWidget(browse_dir, 9, 1)

        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 1)
        layout.addLayout(grid)

        hint = QLabel("Для .bat, .cmd и .ps1 консоль скрывается, имя процесса можно не указывать.", self)
        hint.setObjectName("FieldHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        auto_row = QHBoxLayout()
        self._autostart = ToggleSwitch(self)
        auto_label = QLabel("Открывать при входе в Windows", self)
        auto_label.setStyleSheet("font-weight: 600;")
        auto_row.addWidget(self._autostart)
        auto_row.addWidget(auto_label)
        auto_row.addStretch(1)
        layout.addSpacing(2)
        layout.addLayout(auto_row)

        layout.addLayout(self._footer("Сохранить" if editing else "Добавить"))

        self._name.setText(str(self._app.get("name") or ""))
        self._path.setText(str(self._app.get("path") or ""))
        self._args.setText(str(self._app.get("args") or ""))
        self._process.setText(str(self._app.get("process") or ""))
        if self._process.text():
            self._auto_process = False
        self._category.setCurrentText(str(self._app.get("category") or "Другое"))
        idx = self._close_mode.findData(str(self._app.get("close_mode") or "soft"))
        self._close_mode.setCurrentIndex(max(0, idx))
        self._workdir.setText(str(self._app.get("working_dir") or ""))
        self._autostart.set_checked_silent(bool(self._app.get("autostart", False)))
        self._autostart.apply_theme(self._theme)
        self._name.setFocus()

    def _process_edited(self, text: str) -> None:
        self._auto_process = not bool(text.strip())

    def _browse_file(self) -> None:
        start = self._path.text().strip() or str(Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Выберите программу",
            start,
            "Программы (*.exe *.bat *.cmd *.lnk *.ps1);;Все файлы (*.*)",
        )
        if not path:
            return
        path = str(Path(path))
        self._path.setText(path)
        if not self._name.text().strip():
            self._name.setText(prettify_name(path))
        defaults = default_process_for_path(path)
        if self._auto_process or not self._process.text().strip():
            self._process.setText(defaults)
            self._auto_process = True
        if path.lower().endswith(".lnk"):
            target, args, _ = resolve_shortcut(Path(path))
            if target:
                self._path.setText(target)
                if args and not self._args.text().strip():
                    self._args.setText(args)
                if self._auto_process:
                    self._process.setText(default_process_for_path(target))

    def _browse_dir(self) -> None:
        start = self._workdir.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Выберите рабочую папку", start)
        if folder:
            self._workdir.setText(folder)

    def validate(self) -> bool:
        name = self._name.text().strip()
        path = self._path.text().strip().strip('"')
        if not name:
            self.show_error("Укажите название приложения.")
            self._name.setFocus()
            return False
        if not path:
            self.show_error("Укажите путь к программе.")
            self._path.setFocus()
            return False
        if not Path(path).exists():
            self.show_error(f"Файл не найден: {path}")
            self._path.setFocus()
            return False
        workdir = self._workdir.text().strip().strip('"')
        if workdir and not Path(workdir).exists():
            self.show_error(f"Рабочая папка не найдена: {workdir}")
            self._workdir.setFocus()
            return False
        self.show_error("")
        return True

    def result_data(self) -> dict[str, Any]:
        return {
            "id": self._app.get("id") or "",
            "name": self._name.text().strip(),
            "path": self._path.text().strip().strip('"'),
            "args": self._args.text().strip(),
            "process": self._process.text().strip(),
            "category": (self._category.currentText() or "Другое").strip() or "Другое",
            "working_dir": self._workdir.text().strip().strip('"'),
            "close_mode": self._close_mode.currentData() or "soft",
            "autostart": bool(self._autostart.isChecked()),
            "source": self._app.get("source") or "manual",
            "added_at": self._app.get("added_at") or 0,
        }


class ScenarioEditorDialog(_BaseDialog):
    def __init__(
        self,
        parent: QWidget | None,
        apps: list[dict[str, Any]],
        scenario: dict[str, Any] | None = None,
        dark: bool = True,
        theme: dict[str, Any] | None = None,
    ) -> None:
        editing = scenario is not None
        super().__init__(parent, "Изменить сценарий" if editing else "Новый сценарий", dark=dark, width=680, height=660)
        self._scenario = dict(scenario or {})
        self._apps = list(apps)
        self._theme = theme or {}
        self._rows: list[dict[str, Any]] = []
        resolve_colors(self._theme)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)

        title = QLabel("Изменить сценарий" if editing else "Новый сценарий", self)
        title.setObjectName("DialogTitle")
        layout.addWidget(title)

        top = QHBoxLayout()
        top.setSpacing(14)
        name_col = QVBoxLayout()
        name_col.setSpacing(5)
        name_lbl = QLabel("Название", self)
        name_lbl.setObjectName("FieldLabel")
        self._name = QLineEdit(self)
        self._name.setPlaceholderText("Например, Игровой старт")
        desc_lbl = QLabel("Описание", self)
        desc_lbl.setObjectName("FieldLabel")
        self._description = QLineEdit(self)
        self._description.setPlaceholderText("Необязательно")
        name_col.addWidget(name_lbl)
        name_col.addWidget(self._name)
        name_col.addWidget(desc_lbl)
        name_col.addWidget(self._description)
        top.addLayout(name_col, 1)

        icon_col = QVBoxLayout()
        icon_col.setSpacing(5)
        icon_lbl = QLabel("Иконка", self)
        icon_lbl.setObjectName("FieldLabel")
        icon_col.addWidget(icon_lbl)
        icon_grid = QGridLayout()
        icon_grid.setSpacing(6)
        self._icon_buttons: dict[str, QToolButton] = {}
        for idx, (key, title_text) in enumerate(SCENARIO_ICONS):
            btn = QToolButton(self)
            btn.setObjectName("IconChoice")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setFixedSize(36, 34)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(title_text)
            btn.setIcon(QIcon(glyph_pixmap(key, "#999999", 16)))
            btn.setIconSize(QSize(16, 16))
            btn.clicked.connect(self._refresh_icon_colors)
            self._icon_buttons[key] = btn
            icon_grid.addWidget(btn, idx // 4, idx % 4)
        icon_col.addLayout(icon_grid)
        icon_col.addStretch(1)
        top.addLayout(icon_col)
        layout.addLayout(top)

        actions_head = QHBoxLayout()
        act_lbl = QLabel("Действия", self)
        act_lbl.setObjectName("FieldLabel")
        self._add_action_btn = QPushButton("Добавить действие", self)
        self._add_action_btn.setObjectName("Secondary")
        self._add_action_btn.clicked.connect(lambda: self._add_action_row())
        actions_head.addWidget(act_lbl)
        actions_head.addStretch(1)
        actions_head.addWidget(self._add_action_btn)
        layout.addLayout(actions_head)

        self._rows_host = QWidget(self)
        self._rows_layout = QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(0, 0, 4, 0)
        self._rows_layout.setSpacing(8)
        self._rows_layout.setAlignment(Qt.AlignTop)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._rows_host)
        scroll.setMinimumHeight(170)
        scroll.setMaximumHeight(230)
        scroll.setFrameShape(QFrame.NoFrame)
        layout.addWidget(scroll)
        if not self._apps:
            self._add_action_btn.setEnabled(False)
            empty_hint = QLabel("Сначала добавьте приложение на странице «Приложения».", self)
            empty_hint.setObjectName("FieldHint")
            empty_hint.setWordWrap(True)
            self._rows_layout.addWidget(empty_hint)

        options_card = QFrame(self)
        options_card.setObjectName("CardFlat")
        opt_layout = QVBoxLayout(options_card)
        opt_layout.setContentsMargins(14, 10, 14, 10)
        opt_layout.setSpacing(8)
        self._auto_close = ToggleSwitch(self)
        self._minimize_after = ToggleSwitch(self)
        self._autostart = ToggleSwitch(self)
        for switch, text in (
            (self._auto_close, "Повторное нажатие выключает запущенное сценарием"),
            (self._minimize_after, "Сворачивать Slotar в трей после запуска"),
            (self._autostart, "Запускать при входе в Windows"),
        ):
            row = QHBoxLayout()
            row.setSpacing(10)
            switch.apply_theme(self._theme)
            lbl = QLabel(text, self)
            lbl.setWordWrap(True)
            row.addWidget(switch)
            row.addWidget(lbl, 1)
            opt_layout.addLayout(row)
        layout.addWidget(options_card)
        layout.addStretch(1)
        layout.addLayout(self._footer("Сохранить" if editing else "Создать"))

        self._name.setText(str(self._scenario.get("name") or ""))
        self._description.setText(str(self._scenario.get("description") or ""))
        icon_key = str(self._scenario.get("icon") or "bolt")
        if icon_key not in self._icon_buttons:
            icon_key = "bolt"
        self._icon_buttons[icon_key].setChecked(True)
        self._auto_close.set_checked_silent(bool(self._scenario.get("auto_close", True)))
        self._minimize_after.set_checked_silent(bool(self._scenario.get("minimize_after", False)))
        self._autostart.set_checked_silent(bool(self._scenario.get("autostart", False)))
        self._refresh_icon_colors()

        app_ids = {a["id"] for a in self._apps}
        for action in self._scenario.get("actions") or []:
            if action.get("app_id") in app_ids:
                self._add_action_row(action)
        if self._apps and not self._rows:
            self._add_action_row()
        self._name.setFocus()

    def _refresh_icon_colors(self) -> None:
        c = resolve_colors(self._theme)
        for key, btn in self._icon_buttons.items():
            btn.setIcon(QIcon(glyph_pixmap(key, c.get("accent" if btn.isChecked() else "text_muted", "#999999"), 16)))

    def _add_action_row(self, action: dict[str, Any] | None = None) -> None:
        if not self._apps:
            return
        row_frame = QFrame(self._rows_host)
        row_frame.setObjectName("ActionRow")
        row_layout = QHBoxLayout(row_frame)
        row_layout.setContentsMargins(10, 8, 8, 8)
        row_layout.setSpacing(8)

        app_combo = QComboBox(row_frame)
        app_combo.setMinimumWidth(190)
        for app in self._apps:
            app_combo.addItem(f"{app.get('name')}  ·  {app.get('category', 'Другое')}", app["id"])
        if action:
            idx = app_combo.findData(action.get("app_id"))
            if idx >= 0:
                app_combo.setCurrentIndex(idx)

        action_combo = QComboBox(row_frame)
        action_combo.addItem("Включить", "launch")
        action_combo.addItem("Выключить", "close")
        if action:
            idx = action_combo.findData(action.get("action") or "launch")
            action_combo.setCurrentIndex(max(0, idx))

        delay_label = QLabel("через", row_frame)
        delay_label.setObjectName("Small")
        delay_spin = QDoubleSpinBox(row_frame)
        delay_spin.setRange(0.0, 60.0)
        delay_spin.setSingleStep(0.5)
        delay_spin.setDecimals(1)
        delay_spin.setSuffix(" с")
        delay_spin.setFixedWidth(82)
        delay_spin.setValue(float((action or {}).get("delay") or 0.0))
        delay_spin.setToolTip("Пауза перед действием")

        remove_btn = IconButton("delete", "muted", 30, 14, "Убрать действие", row_frame)
        remove_btn.apply_theme(self._theme)

        row_layout.addWidget(app_combo, 1)
        row_layout.addWidget(action_combo)
        row_layout.addWidget(delay_label)
        row_layout.addWidget(delay_spin)
        row_layout.addWidget(remove_btn)

        entry = {"widget": row_frame, "app": app_combo, "action": action_combo, "delay": delay_spin}
        remove_btn.clicked.connect(lambda _=False, e=entry: self._remove_row(e))
        self._rows.append(entry)
        self._rows_layout.addWidget(row_frame)
        app_combo.setFocus()

    def _remove_row(self, entry: dict[str, Any]) -> None:
        if entry in self._rows:
            self._rows.remove(entry)
        entry["widget"].setParent(None)
        entry["widget"].deleteLater()

    def validate(self) -> bool:
        if not self._name.text().strip():
            self.show_error("Укажите название сценария.")
            self._name.setFocus()
            return False
        if not self._rows:
            self.show_error("Добавьте хотя бы одно действие.")
            return False
        self.show_error("")
        return True

    def result_data(self) -> dict[str, Any]:
        icon = "bolt"
        for key, btn in self._icon_buttons.items():
            if btn.isChecked():
                icon = key
                break
        actions = [
            {
                "app_id": entry["app"].currentData(),
                "action": entry["action"].currentData(),
                "delay": float(entry["delay"].value()),
            }
            for entry in self._rows
        ]
        return {
            "id": self._scenario.get("id") or "",
            "name": self._name.text().strip(),
            "description": self._description.text().strip(),
            "icon": icon,
            "actions": actions,
            "auto_close": bool(self._auto_close.isChecked()),
            "minimize_after": bool(self._minimize_after.isChecked()),
            "autostart": bool(self._autostart.isChecked()),
            "created_at": self._scenario.get("created_at") or 0,
        }


class ThemeEditorDialog(_BaseDialog):
    def __init__(
        self,
        parent: QWidget | None,
        source: dict[str, Any],
        preserve_id: bool = False,
        dialog_title: str = "Новая тема",
        dark: bool = True,
    ) -> None:
        super().__init__(parent, dialog_title, dark=dark, width=1000, height=720)
        self._preserve_id = preserve_id
        self._loading = True
        self._draft = normalize_theme(dict(source), builtin=not preserve_id)
        self._draft["custom"] = True
        self._color_values: dict[str, str] = dict(self._draft["colors"])
        self._color_buttons: dict[str, QPushButton] = {}
        self._color_edits: dict[str, QLineEdit] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(10)

        title = QLabel(dialog_title, self)
        title.setObjectName("DialogTitle")
        outer.addWidget(title)

        body = QHBoxLayout()
        body.setSpacing(18)
        outer.addLayout(body, 1)

        # Левая колонка: настройки.
        left_scroll = QScrollArea(self)
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(500)
        left_host = QWidget(left_scroll)
        left = QVBoxLayout(left_host)
        left.setContentsMargins(0, 0, 10, 8)
        left.setSpacing(10)
        left_scroll.setWidget(left_host)
        body.addWidget(left_scroll, 3)

        name_lbl = QLabel("Название темы", left_host)
        name_lbl.setObjectName("FieldLabel")
        left.addWidget(name_lbl)
        self._name = QLineEdit(left_host)
        self._name.setPlaceholderText("Например, Моя ночная тема")
        self._name.textChanged.connect(self._on_meta_changed)
        left.addWidget(self._name)

        meta_card = QFrame(left_host)
        meta_card.setObjectName("CardFlat")
        meta_grid = QGridLayout(meta_card)
        meta_grid.setContentsMargins(14, 12, 14, 12)
        meta_grid.setHorizontalSpacing(14)
        meta_grid.setVerticalSpacing(10)

        dark_lbl = QLabel("Тёмная основа", meta_card)
        self._dark_switch = ToggleSwitch(meta_card)
        self._dark_switch.toggled.connect(self._on_dark_toggled)
        meta_grid.addWidget(dark_lbl, 0, 0)
        meta_grid.addWidget(self._dark_switch, 0, 1, Qt.AlignLeft)

        radius_lbl = QLabel("Скругление карточек", meta_card)
        self._radius_slider = QSlider(Qt.Horizontal, meta_card)
        self._radius_slider.setRange(8, 28)
        self._radius_value = QLabel("", meta_card)
        self._radius_value.setObjectName("Small")
        self._radius_value.setFixedWidth(42)
        self._radius_slider.valueChanged.connect(self._on_radius_changed)
        meta_grid.addWidget(radius_lbl, 1, 0)
        meta_grid.addWidget(self._radius_slider, 1, 1)
        meta_grid.addWidget(self._radius_value, 1, 2)
        meta_grid.setColumnStretch(1, 1)
        left.addWidget(meta_card)

        base_lbl = QLabel("Цвета основы", left_host)
        base_lbl.setObjectName("FieldLabel")
        left.addWidget(base_lbl)
        left.addWidget(self._build_color_group(["bg", "panel", "panel_alt", "border", "text", "text_muted"], left_host))

        accent_lbl = QLabel("Акценты и состояния", left_host)
        accent_lbl.setObjectName("FieldLabel")
        left.addWidget(accent_lbl)
        left.addWidget(self._build_color_group(["accent", "accent_2", "accent_text", "success", "danger", "warning"], left_host))
        colors_hint = QLabel("Нажмите на цвет, чтобы изменить его. Предпросмотр обновляется сразу.", left_host)
        colors_hint.setObjectName("FieldHint")
        colors_hint.setWordWrap(True)
        left.addWidget(colors_hint)
        left.addStretch(1)

        # Правая колонка: предпросмотр.
        preview_panel = QFrame(self)
        preview_panel.setObjectName("PreviewPanel")
        preview_panel.setMinimumWidth(360)
        pv = QVBoxLayout(preview_panel)
        pv.setContentsMargins(16, 14, 16, 14)
        pv.setSpacing(8)
        pv_title = QLabel("Предпросмотр", preview_panel)
        pv_title.setStyleSheet("font-weight: 700; font-size: 14px;")
        pv.addWidget(pv_title)
        self._preview = ThemePreview(self._draft, preview_panel)
        pv.addWidget(self._preview, 1)
        body.addWidget(preview_panel, 2)

        outer.addLayout(self._footer("Сохранить"))

        self._name.setText(self._draft.get("name") or "")
        self._dark_switch.set_checked_silent(bool(self._draft.get("dark", True)))
        self._dark_switch.apply_theme(self._theme_for_dialog())
        self._radius_slider.setValue(int(self._draft.get("radius") or 18))
        self._radius_value.setText(f"{self._radius_slider.value()} px")
        for key in COLOR_KEYS:
            self._refresh_color_row(key)
        self._loading = False
        self._refresh_preview()
        self._name.setFocus()

    def _theme_for_dialog(self) -> dict[str, Any]:
        parent = self.parent()
        return getattr(parent, "theme", {}) or {}

    def _build_color_group(self, keys: list[str], parent: QWidget) -> QFrame:
        card = QFrame(parent)
        card.setObjectName("CardFlat")
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        for row, key in enumerate(keys):
            label = QLabel(COLOR_LABELS.get(key, key), card)
            btn = QPushButton(card)
            btn.setFixedSize(42, 28)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip("Изменить цвет")
            btn.clicked.connect(lambda _=False, k=key: self._pick_color(k))
            edit = QLineEdit(card)
            edit.setObjectName("HexEdit")
            edit.setFixedWidth(92)
            edit.setMaxLength(7)
            edit.editingFinished.connect(lambda k=key: self._hex_finished(k))
            self._color_buttons[key] = btn
            self._color_edits[key] = edit
            grid.addWidget(label, row, 0)
            grid.addWidget(btn, row, 1)
            grid.addWidget(edit, row, 2)
        grid.setColumnStretch(0, 1)
        return card

    def _refresh_color_row(self, key: str) -> None:
        value = self._color_values[key]
        btn = self._color_buttons[key]
        btn.setStyleSheet(
            f"QPushButton {{ background-color: {value}; border: 1px solid rgba(255,255,255,0.28); border-radius: 7px; padding: 0; }}"
            "QPushButton:hover { border: 2px solid #ffffff; }"
        )
        edit = self._color_edits[key]
        if edit.text().strip().lower() != value.lower():
            edit.setText(value.upper())

    def _pick_color(self, key: str) -> None:
        current = QColor(self._color_values[key])
        chosen = QColorDialog.getColor(current, self, COLOR_LABELS.get(key, key))
        if not chosen.isValid():
            return
        self._color_values[key] = normalize_hex(chosen.name())
        self._refresh_color_row(key)
        self._refresh_preview()

    def _hex_finished(self, key: str) -> None:
        normalized = normalize_hex(self._color_edits[key].text().strip(), fallback="")
        if normalized:
            self._color_values[key] = normalized
        self._refresh_color_row(key)
        self._refresh_preview()

    def _on_meta_changed(self, *args: Any) -> None:
        self._refresh_preview()

    def _on_dark_toggled(self, checked: bool) -> None:
        self._draft["dark"] = bool(checked)
        self._refresh_preview()

    def _on_radius_changed(self, value: int) -> None:
        self._draft["radius"] = int(value)
        self._radius_value.setText(f"{value} px")
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        if getattr(self, "_loading", False):
            self._preview.set_theme(self._draft)
            return
        self._draft["name"] = self._name.text().strip() or "Без названия"
        self._draft["dark"] = bool(self._dark_switch.isChecked())
        self._draft["radius"] = int(self._radius_slider.value())
        self._draft["colors"] = {k: normalize_hex(v) for k, v in self._color_values.items()}
        self._preview.set_theme(self._draft)

    def validate(self) -> bool:
        if not self._name.text().strip():
            self.show_error("Придумайте название для темы.")
            self._name.setFocus()
            return False
        for key, value in self._color_values.items():
            if not normalize_hex(value, fallback=""):
                self.show_error(f"Некорректный цвет «{COLOR_LABELS.get(key, key)}». Используйте формат #RRGGBB.")
                return False
        self.show_error("")
        return True

    def result_data(self) -> dict[str, Any]:
        self._refresh_preview()
        data = {
            "id": self._draft.get("id") if self._preserve_id else "",
            "name": self._draft["name"],
            "dark": self._draft["dark"],
            "radius": self._draft["radius"],
            "colors": dict(self._draft["colors"]),
            "created_at": self._draft.get("created_at") or 0,
        }
        return data
