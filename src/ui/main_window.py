"""Главное окно Slotar: оболочка, навигация, трей, фоновые операции и обновления."""
from __future__ import annotations

import ctypes
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizeGrip,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from core import autostart as autostart_lib
from core import logger as loglib
from core import scenarios as scenario_core
from core import themes as theme_lib
from core import updater
from core.autoclicker import GlobalHotkey
from core.config import PAGE_BINDING_DEFAULTS, PAGE_IDS, ConfigStore
from core.icons import app_icon
from core.logger import get_logger
from core.paths import updates_dir
from core.processes import (
    ProcessTracker,
    app_state,
    close_app,
    invalidate_snapshot,
    launch_app,
)
from core.themes import resolve_colors
from core.version import APP_NAME, DISCORD_URL, GITHUB_REPO, __version__
from ui.dialogs import AppEditorDialog, ScenarioEditorDialog
from ui.effects import AnimatedBackground, EffectsOverlay
from ui.pages.applications_page import ApplicationsPage, HubPage
from ui.pages.autoclicker_page import AutoclickerPage
from ui.pages.catalog_page import CatalogPage
from ui.pages.customization_page import CustomizationPage
from ui.pages.home_page import HomePage
from ui.pages.library_page import LibraryPage, guess_category
from ui.pages.main_menu_page import MainMenuPage
from ui.pages.monitoring_page import MonitoringPage
from ui.pages.scenarios_page import ScenariosPage
from ui.pages.settings_page import SettingsPage
from ui.tab_bar import BrowserTabBar
from ui.theme_manager import apply_theme_to_app, apply_theme_tree, init_fonts, repolish
from ui.title_bar import AppTitleBar
from ui.update_manager import UpdateManager
from ui.widgets import ConfirmDialog, NavButton, Toast, confirm

log = get_logger("main_window")


class SysMeter(QWidget):
    """Маленький индикатор в боковой панели."""

    def __init__(self, label: str, color_key: str = "accent", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._label = label
        self._color_key = color_key
        self._value = 0.0
        self._text = "0%"
        self._theme: dict[str, Any] = {}
        self.setFixedHeight(32)

    def set_value(self, value: float, text: str) -> None:
        self._value = max(0.0, min(100.0, float(value)))
        self._text = str(text)
        self.update()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        c = resolve_colors(self._theme or {})
        fonts = init_fonts()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont(fonts["text"])
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(QPen(QColor(c.get("text_muted", "#8d96ad"))))
        painter.drawText(QRectF(0, 0, self.width() - 44, 16), int(Qt.AlignVCenter | Qt.AlignLeft), self._label)
        accent = c.get(self._color_key, c.get("accent", "#ff4d3d"))
        painter.setPen(QPen(QColor(accent)))
        painter.drawText(QRectF(self.width() - 48, 0, 48, 16), int(Qt.AlignVCenter | Qt.AlignRight), self._text)
        track = QRectF(0, 22, self.width(), 4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c.get("panel", "#12141c")))
        painter.drawRoundedRect(track, 2, 2)
        fill = QRectF(0, 22, self.width() * self._value / 100.0, 4)
        painter.setBrush(QColor(accent))
        painter.drawRoundedRect(fill, 2, 2)
        painter.end()


class RootFrame(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Root")
        self.setAttribute(Qt.WA_StyledBackground, True)


class MainWindow(QMainWindow):
    app_op_finished = Signal(str, str, bool, str)
    scenario_run_finished = Signal(str, object)
    scenario_stop_finished = Signal(str, object)
    stop_all_finished = Signal(object)
    autostart_finished = Signal(object)
    scenario_hotkey_triggered = Signal(str)

    def __init__(
        self,
        config: ConfigStore,
        instance: Any = None,
        start_minimized: bool = False,
    ) -> None:
        super().__init__()
        self.config = config
        self._instance = instance
        self._start_minimized = start_minimized
        self._force_quit = False
        self._close_notice_shown = False
        self._was_maximized = False
        self._autostart_started = False
        self._stop_all_running = False
        self._update_notified_version = ""
        self._update_auto_checked = False

        self._tracker = ProcessTracker()
        self._tracker.prefetch_marks([str(a.get("id") or "") for a in self.config.apps()])
        self._busy: dict[str, str] = {}
        self._awaiting: dict[str, dict[str, Any]] = {}
        self._op_started: dict[str, float] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._scenario_active: dict[str, list[str]] = {}
        self._scenario_running: set[str] = set()
        self._scenario_stopping: set[str] = set()
        self._running_count = 0
        self._initialized = False
        self._tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_open_action: QAction | None = None
        self._tray_scenarios_menu: QMenu | None = None
        self._tray_stop_all_action: QAction | None = None
        self._tray_autostart_action: QAction | None = None
        self._last_update_info: dict[str, Any] | None = None
        self._animations_enabled = False
        self._transitions_enabled = False
        self._transition_anim: QPropertyAnimation | None = None
        self._page_shortcuts: list[QShortcut] = []
        self._scenario_hotkeys: dict[str, GlobalHotkey] = {}
        self._page_titles = {
            "main": "Главная",
            "applications": "Приложения",
            "monitoring": "Мониторинг",
            "customization": "Кастомизация",
            "hub": "ХАБ",
            "settings": "Настройки",
        }
        self._page_index = {pid: index for index, pid in enumerate(PAGE_IDS)}
        self._open_tabs: list[str] = []
        self._active_tab_key = ""

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(1020, 660)

        active_theme_id = str(config.settings().get("theme") or "graphite")
        self.theme: dict[str, Any] = theme_lib.get_theme(active_theme_id) or dict(theme_lib.BUILTIN_THEMES[0])

        self._build_ui()
        self._build_shortcuts()
        self._setup_tray()
        self._setup_updates()
        self._wire_signals()
        self._restore_geometry()

        self._apply_theme(self.theme, persist=False)
        self._apply_sidebar_settings()
        self._apply_tile_appearance()
        self._apply_effects_settings()
        self._apply_scenario_hotkeys()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._unregister_scenario_hotkeys)
        self._refresh_views()
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start()
        self._refresh_states()
        self._tick()
        self._initialized = True

    # ======================================================================
    # Построение интерфейса
    # ======================================================================
    def _build_ui(self) -> None:
        self._root = RootFrame(self)
        self.setCentralWidget(self._root)
        root_layout = QVBoxLayout(self._root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._bg_effects = AnimatedBackground(self._root)
        self._bg_effects.setGeometry(self._root.rect())
        self._bg_effects.lower()

        self._titlebar = AppTitleBar(self._root)
        root_layout.addWidget(self._titlebar)

        body = QWidget(self._root)
        body.setObjectName("Transparent")
        self._body_grid = QGridLayout(body)
        self._body_grid.setContentsMargins(0, 0, 0, 0)
        self._body_grid.setSpacing(0)
        root_layout.addWidget(body, 1)

        # ---------- Боковая панель (положение и порядок кнопок настраиваются) ----------
        self._sidebar = QFrame(body)
        self._sidebar.setObjectName("Sidebar")
        self._sidebar.setProperty("_qss_dynamic", True)
        self._sidebar.setProperty("side", "left")
        self._sidebar.setAttribute(Qt.WA_StyledBackground, True)
        self._sidebar.setFixedWidth(224)
        self._side_layout = QBoxLayout(QBoxLayout.TopToBottom, self._sidebar)
        self._side_layout.setContentsMargins(14, 16, 14, 14)
        self._side_layout.setSpacing(6)

        self._nav_caption = QLabel("Разделы", self._sidebar)
        self._nav_caption.setObjectName("Caption")
        self._side_layout.addWidget(self._nav_caption)
        self._side_layout.addSpacing(2)

        self._content_host = QWidget(body)
        self._content_host.setObjectName("Transparent")
        self._content_layout = QVBoxLayout(self._content_host)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(0)
        self._tab_bar = BrowserTabBar(self._content_host)
        self._content_layout.addWidget(self._tab_bar)

        self._stack = QStackedWidget(self._content_host)
        self._stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        self._content_layout.addWidget(self._stack, 1)

        self.home_page = HomePage(self.config)
        self.scenarios_page = ScenariosPage(self.config)
        self.library_page = LibraryPage(self.config, autoload=False)
        self.autoclicker_page = AutoclickerPage(self.config)
        self.monitoring_page = MonitoringPage(self.config)
        self.settings_page = SettingsPage(self.config)
        self.main_menu_page = MainMenuPage(self.config)
        self.applications_page = ApplicationsPage(self.home_page, self.autoclicker_page)
        self.customization_page = CustomizationPage(self.config, self.theme["id"])
        self.catalog_page = CatalogPage(self.config)
        self.themes_page = self.customization_page.themes_page
        self.hub_page = HubPage(self.scenarios_page, self.library_page, self.catalog_page)
        self._pages = [
            self.main_menu_page,
            self.applications_page,
            self.monitoring_page,
            self.customization_page,
            self.hub_page,
            self.settings_page,
        ]
        for page in self._pages:
            self._stack.addWidget(page)

        self._nav_host = QWidget(self._sidebar)
        self._nav_host.setObjectName("Transparent")
        self._nav_layout = QBoxLayout(QBoxLayout.TopToBottom, self._nav_host)
        self._nav_layout.setContentsMargins(0, 0, 0, 0)
        self._nav_layout.setSpacing(6)
        self._side_layout.addWidget(self._nav_host)

        self._nav_buttons: list[NavButton] = []
        self._nav_map: dict[str, NavButton] = {}
        nav_defs = [
            ("main", "Главная", "Ctrl+1", "home"),
            ("applications", "Приложения", "Ctrl+2", "apps"),
            ("monitoring", "Мониторинг", "Ctrl+3", "cpu"),
            ("customization", "Кастомизация", "Ctrl+4", "palette"),
            ("hub", "ХАБ", "Ctrl+5", "bolt"),
            ("settings", "Настройки", "Ctrl+6", "settings"),
        ]
        for index, (key, text, hint, icon_name) in enumerate(nav_defs):
            btn = NavButton(icon_name, text, hint, self._nav_host)
            btn.clicked.connect(lambda _=False, i=index: self.go_to(i))
            self._nav_layout.addWidget(btn)
            self._nav_buttons.append(btn)
            self._nav_map[key] = btn
        self._nav_buttons[0].setChecked(True)
        self._tab_bar.set_tabs(list(self._open_tabs), self._active_tab_key, self._page_titles)
        self._tab_bar.setVisible(False)
        self._sidebar.setVisible(False)
        self._side_layout.addStretch(1)

        self._discord_btn = QPushButton("Discord", self._sidebar)
        self._discord_btn.setObjectName("Secondary")
        self._discord_btn.setCursor(Qt.PointingHandCursor)
        self._discord_btn.setToolTip(DISCORD_URL)
        self._discord_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(DISCORD_URL)))
        self._side_layout.addWidget(self._discord_btn)
        self._side_footer = QLabel(f"Slotar v{__version__}", self._sidebar)
        self._side_footer.setObjectName("FieldHint")
        self._side_footer.setAlignment(Qt.AlignCenter)
        self._side_layout.addWidget(self._side_footer)

        self._body = body

        # ---------- Тосты и ручка изменения размера ----------
        self._toast = Toast(self._root)
        self._grip = QSizeGrip(self._root)
        self._grip.setFixedSize(16, 16)
        self._grip.setStyleSheet("background: transparent; width: 16px; height: 16px;")
        self._grip.setToolTip("Потяните, чтобы изменить размер окна")
        self._grip.raise_()
        self._overlay_effects = EffectsOverlay(self._root)
        self._overlay_effects.setGeometry(self._root.rect())
        self._overlay_effects.raise_()

    def _wire_signals(self) -> None:
        self._titlebar.minimize_requested.connect(self.showMinimized)
        self._titlebar.maximize_requested.connect(self._toggle_maximize)
        self._titlebar.close_requested.connect(self.close)
        self._titlebar.settings_clicked.connect(self._open_settings)
        self._titlebar.update_clicked.connect(self._open_settings)
        self._titlebar.home_requested.connect(self._on_home_requested)

        self._tab_bar.tab_selected.connect(self._select_tab)
        self._tab_bar.tab_closed.connect(self._close_tab)
        self._tab_bar.add_requested.connect(self._show_add_tab_menu)

        self.main_menu_page.navigate_requested.connect(self._on_landing_navigate)
        self.main_menu_page.run_scenario_requested.connect(self._run_scenario)
        self.main_menu_page.stop_scenario_requested.connect(self._stop_scenario)
        self.main_menu_page.toggle_app_requested.connect(self._on_toggle_app)

        self.home_page.add_app_requested.connect(self._on_add_app)
        self.home_page.open_library_requested.connect(self._on_open_library)
        self.home_page.toggle_app_requested.connect(self._on_toggle_app)
        self.home_page.edit_app_requested.connect(self._on_edit_app)
        self.home_page.remove_app_requested.connect(self._on_remove_app)
        self.home_page.autostart_requested.connect(self._on_autostart_requested)
        self.home_page.pin_requested.connect(self._on_pin_requested)
        self.home_page.reorder_requested.connect(self._on_reorder_requested)
        self.home_page.open_folder_requested.connect(self._on_open_folder)
        self.home_page.stop_all_requested.connect(self._on_stop_all)
        self.home_page.update_install_requested.connect(self._on_update_install)
        self.home_page.update_dismiss_requested.connect(self._on_update_dismiss)

        self.scenarios_page.create_requested.connect(self._on_create_scenario)
        self.scenarios_page.run_requested.connect(self._run_scenario)
        self.scenarios_page.stop_requested.connect(self._stop_scenario)
        self.scenarios_page.edit_requested.connect(self._on_edit_scenario)
        self.scenarios_page.delete_requested.connect(self._on_delete_scenario)

        self.library_page.add_requested.connect(self._on_library_add)
        self.library_page.manual_add_requested.connect(self._on_add_app)

        self.catalog_page.search_requested.connect(self._on_catalog_search)
        self.catalog_page.notify.connect(self.show_toast)

        self.customization_page.apply_requested.connect(self._apply_theme_by_id)
        self.customization_page.notify.connect(self.show_toast)
        self.customization_page.effects_changed.connect(self._apply_effects_settings)
        self.customization_page.tile_appearance_changed.connect(self._apply_tile_appearance)
        self.customization_page.sidebar_changed.connect(self._apply_sidebar_settings)

        self.settings_page.update_check_requested.connect(self._on_manual_update_check)
        self.settings_page.update_install_requested.connect(self._on_update_install)
        self.settings_page.backup_imported.connect(self._on_backup_imported)
        self.settings_page.autoclicker_hotkey_changed.connect(self._on_autoclicker_hotkey_changed)
        self.settings_page.page_bindings_changed.connect(self._on_page_bindings_changed)
        self.settings_page.scenario_hotkeys_changed.connect(self._on_scenario_hotkeys_changed)
        self.settings_page.notify.connect(self.show_toast)

        self.autoclicker_page.notify.connect(self.show_toast)
        self.autoclicker_page.open_settings_requested.connect(self._open_settings)
        self.scenario_hotkey_triggered.connect(self._run_scenario)

        self.app_op_finished.connect(self._on_app_op_finished)
        self.scenario_run_finished.connect(self._on_scenario_run_finished)
        self.scenario_stop_finished.connect(self._on_scenario_stop_finished)
        self.stop_all_finished.connect(self._on_stop_all_finished)
        self.autostart_finished.connect(self._on_autostart_finished)

    def _build_shortcuts(self) -> None:
        self._apply_page_bindings()
        self._fixed_shortcuts = [
            QShortcut(QKeySequence("Ctrl+N"), self, activated=self._on_add_app),
            QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_home_search),
            QShortcut(QKeySequence("Ctrl+K"), self, activated=self._focus_library_search),
            QShortcut(QKeySequence("Ctrl+,"), self, activated=self._open_settings),
            QShortcut(QKeySequence("F5"), self, activated=self._on_f5),
            QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._on_escape),
        ]

    def _apply_page_bindings(self) -> None:
        for shortcut in self._page_shortcuts:
            try:
                shortcut.setEnabled(False)
                shortcut.deleteLater()
            except Exception:
                pass
        self._page_shortcuts.clear()
        settings = self.config.settings()
        bindings = dict(PAGE_BINDING_DEFAULTS)
        raw = settings.get("page_bindings")
        if isinstance(raw, dict):
            bindings.update({str(k): str(v) for k, v in raw.items()})
        for index, pid in enumerate(PAGE_IDS):
            text = str(bindings.get(pid) or "").strip()
            if not text:
                continue
            sequence = QKeySequence(text)
            if sequence.isEmpty():
                continue
            shortcut = QShortcut(sequence, self)
            shortcut.activated.connect(lambda i=index: self.go_to(i))
            self._page_shortcuts.append(shortcut)

    def _on_page_bindings_changed(self) -> None:
        self._apply_page_bindings()
        self.show_toast("Бинды разделов обновлены", "success")

    def _apply_scenario_hotkeys(self) -> list[str]:
        self._unregister_scenario_hotkeys()
        settings = self.config.settings()
        raw = settings.get("scenario_hotkeys")
        mapping = {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
        errors: list[str] = []
        for scenario in self.config.scenarios():
            sid = str(scenario.get("id") or "")
            text = mapping.get(sid, "").strip()
            if not sid or not text:
                continue
            hotkey = GlobalHotkey()
            ok, error = hotkey.register(text, lambda s=sid: self.scenario_hotkey_triggered.emit(s))
            if ok:
                self._scenario_hotkeys[sid] = hotkey
            else:
                errors.append(f"«{scenario.get('name') or sid}»: {error}")
                log.warning("Не удалось назначить бинд сценария «%s» (%s): %s", scenario.get("name"), text, error)
        return errors

    def _unregister_scenario_hotkeys(self) -> None:
        for hotkey in list(self._scenario_hotkeys.values()):
            try:
                hotkey.unregister()
            except Exception:
                pass
        self._scenario_hotkeys.clear()

    def _on_scenario_hotkeys_changed(self) -> None:
        errors = self._apply_scenario_hotkeys()
        if errors:
            self.show_toast(f"Не удалось назначить бинд: {errors[0]}", "warning", 5200)
        else:
            self.show_toast("Бинды сценариев обновлены", "success")

    # ======================================================================
    # Навигация
    # ======================================================================
    def go_to(self, index: int) -> None:
        index = max(0, min(len(self._pages) - 1, int(index)))
        key = PAGE_IDS[index] if index < len(PAGE_IDS) else "main"
        self._open_page_by_key(key)

    def _open_page_by_key(self, key: str) -> None:
        key = str(key or "main")
        if key not in self._page_index:
            key = "main"
        index = self._page_index[key]
        previous = self._stack.currentWidget()
        if key == "main":
            self._active_tab_key = "main"
            self._stack.setCurrentIndex(index)
            page = self._pages[index]
            if previous is not None and previous is not page:
                self._animate_page(page)
            self._sidebar.setVisible(False)
            self._tab_bar.setVisible(False)
            self._titlebar.set_back_visible(False)
            for btn in self._nav_buttons:
                btn.setChecked(False)
            return
        if key not in self._open_tabs:
            self._open_tabs.append(key)
        self._active_tab_key = key
        self._tab_bar.set_tabs(list(self._open_tabs), key, self._page_titles)
        self._sidebar.setVisible(True)
        self._tab_bar.setVisible(True)
        self._titlebar.set_back_visible(True)
        self._stack.setCurrentIndex(index)
        page = self._pages[index]
        if previous is not None and previous is not page:
            self._animate_page(page)
        for i, btn in enumerate(self._nav_buttons):
            btn.setChecked(i == index)
        if page is self.settings_page:
            self.settings_page.refresh_from_config()
        elif page is self.customization_page:
            self.customization_page.refresh_from_config()
            self.customization_page.set_active_theme(self.theme["id"])
        elif page is self.main_menu_page:
            self._refresh_main_menu()

    def _on_home_requested(self) -> None:
        self._open_page_by_key("main")

    def _on_landing_navigate(self, key: str) -> None:
        key = str(key or "applications")
        if key == "applications":
            self._open_page_by_key("applications")
            self.applications_page.show_apps()
        elif key == "presets":
            self._open_page_by_key("hub")
            self.hub_page.show_scenarios()
        elif key == "new":
            self._open_page_by_key("hub")
            self.hub_page.show_catalog()
        else:
            self._open_page_by_key(key)

    def _select_tab(self, key: str) -> None:
        if key in self._open_tabs and key != self._active_tab_key:
            self._open_page_by_key(key)

    def _close_tab(self, key: str) -> None:
        if key not in self._open_tabs:
            return
        index = self._open_tabs.index(key)
        was_active = key == self._active_tab_key
        self._open_tabs.pop(index)
        if not was_active:
            self._tab_bar.set_tabs(list(self._open_tabs), self._active_tab_key, self._page_titles)
            return
        if not self._open_tabs:
            self._open_page_by_key("main")
            return
        next_index = min(index, len(self._open_tabs) - 1)
        self._open_page_by_key(self._open_tabs[next_index])

    def _show_add_tab_menu(self) -> None:
        menu = QMenu(self)
        for key in PAGE_IDS:
            if key == "main":
                continue
            title = self._page_titles.get(key, key)
            if key in self._open_tabs:
                title = f"• {title}"
            action = QAction(title, menu)
            action.triggered.connect(lambda _=False, k=key: self._open_page_by_key(k))
            menu.addAction(action)
        menu.exec(self._tab_bar.plus_global_pos())

    def _open_settings(self) -> None:
        self._open_page_by_key("settings")

    def _on_open_library(self) -> None:
        self._open_page_by_key("hub")
        self.hub_page.show_library()
        self.library_page.ensure_loaded()
        self.library_page.on_library_changed()

    def _on_catalog_search(self, query: str) -> None:
        self._open_page_by_key("hub")
        self.hub_page.show_library()
        self.library_page.ensure_loaded()
        self.library_page.search_for(query)

    def _focus_home_search(self) -> None:
        self._open_page_by_key("applications")
        self.applications_page.show_apps()
        self.home_page.focus_search()

    def _focus_library_search(self) -> None:
        self._on_open_library()
        self.library_page.focus_search()

    def _on_f5(self) -> None:
        self._open_settings()
        self.update_manager.check(manual=True)

    def _on_escape(self) -> None:
        if self._stack.currentWidget() is self.applications_page and self.applications_page.stack.currentWidget() is self.home_page:
            self.home_page.reset_filter()

    # ======================================================================
    # Трей
    # ======================================================================
    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("Системный трей недоступен")
            self._tray = None
            return
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip(f"{APP_NAME} - {__version__}")
        menu = QMenu(self)

        open_action = QAction("Открыть Slotar", menu)
        open_action.triggered.connect(self.show_window)
        menu.addAction(open_action)
        menu.setDefaultAction(open_action)
        self._tray_open_action = open_action

        scenarios_menu = QMenu("Сценарии", menu)
        scenarios_menu.aboutToShow.connect(self._rebuild_tray_scenarios)
        menu.addMenu(scenarios_menu)
        self._tray_scenarios_menu = scenarios_menu

        stop_action = QAction("Выключить все приложения", menu)
        stop_action.setEnabled(False)
        stop_action.triggered.connect(self._on_stop_all)
        menu.addAction(stop_action)
        self._tray_stop_all_action = stop_action

        menu.addSeparator()
        auto_action = QAction("Запускать при входе в Windows", menu)
        auto_action.setCheckable(True)
        auto_action.setChecked(autostart_lib.is_autostart_enabled())
        auto_action.triggered.connect(self._on_tray_autostart_toggled)
        menu.addAction(auto_action)
        self._tray_autostart_action = auto_action

        check_action = QAction("Проверить обновления", menu)
        check_action.triggered.connect(self._on_tray_check_updates)
        menu.addAction(check_action)

        menu.addSeparator()
        exit_action = QAction("Выход", menu)
        exit_action.triggered.connect(self.quit_application)
        menu.addAction(exit_action)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray
        self._tray_menu = menu

    def _rebuild_tray_scenarios(self) -> None:
        submenu = self._tray_scenarios_menu
        if submenu is None:
            return
        submenu.clear()
        scenarios = self.config.scenarios()
        if not scenarios:
            empty = submenu.addAction("Сценариев пока нет")
            empty.setEnabled(False)
            return
        for scenario in scenarios:
            sid = str(scenario.get("id") or "")
            name = str(scenario.get("name") or "Сценарий")
            if sid in self._scenario_active:
                name += "  (активен)"
            action = submenu.addAction(name)
            action.setEnabled(sid not in self._scenario_running and sid not in self._scenario_stopping and bool(scenario.get("actions")))
            action.triggered.connect(lambda _=False, s=sid: self._run_scenario(s))

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def _on_tray_autostart_toggled(self, checked: bool) -> None:
        if checked:
            ok, message = autostart_lib.enable_autostart()
        else:
            ok, message = autostart_lib.disable_autostart()
        if ok:
            self.config.update_settings(run_at_startup=bool(checked))
            self.settings_page.refresh_autostart_state()
            if self.isVisible():
                self.show_toast(message, "success")
        else:
            if self._tray_autostart_action is not None:
                self._tray_autostart_action.setChecked(not checked)
            self.show_toast(f"Не удалось изменить автозапуск: {message}", "error", 5000)

    def _on_tray_check_updates(self) -> None:
        self._open_settings()
        self.show_window()
        self.update_manager.check(manual=True)

    def _update_tray(self) -> None:
        if self._tray is None:
            return
        running = self._running_count
        if self._tray_stop_all_action is not None:
            self._tray_stop_all_action.setEnabled(running > 0 and not self._stop_all_running)
            self._tray_stop_all_action.setText(f"Выключить все приложения ({running})" if running else "Выключить все приложения")
        self._tray.setToolTip(f"{APP_NAME} {__version__}  ·  активно приложений: {running}")

    # ======================================================================
    # Обновления
    # ======================================================================
    def _setup_updates(self) -> None:
        self.update_manager = UpdateManager(self)
        self.update_manager.state_changed.connect(self._on_update_state)
        self.update_manager.installer_launched.connect(self._quit_for_update)
        self._auto_check_timer = QTimer(self)
        self._auto_check_timer.setSingleShot(True)
        self._auto_check_timer.setInterval(3200)
        self._auto_check_timer.timeout.connect(self._auto_check_updates)

    def _auto_check_updates(self) -> None:
        if self._update_auto_checked:
            return
        self._update_auto_checked = True
        if self.config.settings().get("check_updates", True) and self.update_manager.state in ("idle",):
            self.update_manager.check(manual=False)

    def _on_manual_update_check(self) -> None:
        self.update_manager.check(manual=True)

    def _on_update_install(self) -> None:
        self._open_settings()
        info = self.update_manager.info or self._last_update_info
        if self.update_manager.state == "available" or (self.update_manager.state == "error" and info):
            self.update_manager.install()

    def _on_update_dismiss(self) -> None:
        info = self._last_update_info or {}
        version = str(info.get("version") or "")
        if version:
            self.config.update_settings(dismissed_update_version=version)
        self.home_page.hide_update()
        self.show_toast("Напоминание об обновлении осталось в разделе «Настройки»", "info")

    def _on_update_state(self, state: str, payload: Any) -> None:
        payload = dict(payload or {}) if isinstance(payload, dict) else {}
        self.settings_page.set_update_state(state, payload)
        if state == "available":
            info = payload
            self._last_update_info = info
            version = str(info.get("version") or "")
            dismissed = str(self.config.settings().get("dismissed_update_version") or "")
            if version and version != dismissed:
                self.home_page.show_update(info)
            else:
                self.home_page.hide_update()
            self._titlebar.set_update_available(version)
            if version and version != self._update_notified_version:
                self._update_notified_version = version
                if self._tray is not None and not self.isVisible() and self.config.settings().get("tray_notifications", True):
                    self._tray.showMessage(
                        "Доступно обновление Slotar",
                        f"Версия {version} уже готова. Откройте Slotar → Настройки → Обновления.",
                        QSystemTrayIcon.Information,
                        6000,
                    )
        elif state == "uptodate":
            self.home_page.hide_update()
            self._titlebar.set_update_available("")
            if payload.get("manual"):
                self.show_toast(f"У вас последняя версия Slotar ({__version__})", "success")
        elif state == "error":
            self.home_page.hide_update()
            self._titlebar.set_update_available("")
            if payload.get("manual"):
                self.show_toast(f"Не удалось проверить обновления: {payload.get('message') or 'неизвестная ошибка'}", "error", 5200)
        elif state == "idle":
            self.home_page.hide_update()
            self._titlebar.set_update_available("")
        elif state in ("downloading", "installing"):
            self.home_page.hide_update()
            self._titlebar.set_update_available("")

    def _quit_for_update(self) -> None:
        log.info("Завершение работы для установки обновления")
        self._save_geometry()
        self._force_quit = True
        self._tick_timer.stop()
        try:
            if self._tray is not None:
                self._tray.hide()
        except Exception:
            pass
        QApplication.instance().quit()

    # ======================================================================
    # Тема и фон
    # ======================================================================
    def _apply_theme_by_id(self, theme_id: str) -> None:
        theme = theme_lib.get_theme(theme_id)
        if theme is None:
            log.warning("Тема не найдена: %s", theme_id)
            return
        log.info("Применена тема: %s (%s)", theme.get("name"), theme_id)
        self._apply_theme(theme, persist=True)

    def _apply_theme(self, theme: dict[str, Any], persist: bool = True) -> None:
        app = QApplication.instance()
        if app is None:
            return
        self.theme = dict(theme)
        if persist:
            self.config.set_setting("theme", self.theme["id"])
        init_fonts()
        apply_theme_to_app(app, self.theme)
        self._titlebar.apply_theme(self.theme)
        apply_theme_tree(self._root, self.theme)
        self.themes_page.set_active_theme(self.theme["id"])
        self.main_menu_page.apply_theme(self.theme)
        repolish(self._tab_bar)
        self._position_overlays()
        if hasattr(self, "_bg_effects"):
            self._bg_effects.set_theme(self.theme)
        if hasattr(self, "_overlay_effects"):
            self._overlay_effects.set_theme(self.theme)

    def _on_backup_imported(self) -> None:
        log.info("Применяем импортированные настройки и темы")
        self._scenario_active.clear()
        self._scenario_running.clear()
        self._scenario_stopping.clear()
        self._busy.clear()
        self._awaiting.clear()
        theme_id = str(self.config.settings().get("theme") or "graphite")
        theme = theme_lib.get_theme(theme_id)
        if theme is None:
            theme = dict(theme_lib.BUILTIN_THEMES[0])
            self.config.set_setting("theme", theme["id"])
        self.themes_page.reload(theme["id"])
        self._apply_theme(theme, persist=False)
        self._apply_sidebar_settings()
        self._apply_tile_appearance()
        self._apply_effects_settings()
        self._apply_page_bindings()
        self._refresh_views()
        self.settings_page.refresh_from_config()
        self.customization_page.refresh_from_config()
        self.autoclicker_page.reload_from_config()
        self._apply_scenario_hotkeys()
        self._tick()

    # ======================================================================
    # Системные метрики и фоновое обновление состояния
    # ======================================================================
    def _tick(self) -> None:
        started = time.perf_counter()
        loglib.heartbeat("ui-выполняется")
        try:
            self._refresh_states()
            stats = self.config.stats()
            total = len(self.config.apps())
            self.home_page.update_stats(
                total,
                int(stats.get("launches_today") or 0),
                int(stats.get("total_launches") or 0),
            )

            self._nav_buttons[self._page_index["main"]].set_badge("")
            self._nav_buttons[self._page_index["applications"]].set_badge(
                str(self._running_count) if self._running_count else ""
            )
            scenario_badge = len(self._scenario_active) + len(self._scenario_running)
            self._nav_buttons[self._page_index["hub"]].set_badge(str(scenario_badge) if scenario_badge else "")
            self._update_tray()
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if elapsed_ms > 800.0:
                log.warning("Медленное обновление интерфейса: %.0f мс", elapsed_ms)
                loglib.note_ui_gap(elapsed_ms / 1000.0)
            loglib.heartbeat("работа")

    def _refresh_states(self) -> None:
        apps = self.config.apps()
        states: dict[str, dict[str, Any]] = {}
        for app in apps:
            app_id = str(app.get("id") or "")
            try:
                states[app_id] = app_state(app, self._tracker, use_marker=True)
            except Exception:
                states[app_id] = {"running": False, "since": 0.0, "rss_mb": 0.0, "pids": [], "tracked": False}

        # Приложения, запуск которых ещё подтверждается опросом процессов.
        now = time.time()
        for app_id, meta in list(self._awaiting.items()):
            st = states.get(app_id) or {}
            if st.get("running"):
                self._awaiting.pop(app_id, None)
                self._busy.pop(app_id, None)
                self.home_page.set_tile_busy(app_id, None)
            elif now >= float(meta.get("until") or 0):
                self._awaiting.pop(app_id, None)
                self._busy.pop(app_id, None)
                self.home_page.set_tile_busy(app_id, None)
                app = self.config.get_app(app_id)
                if meta.get("mode") == "launch" and app is not None:
                    log.warning(
                        "Приложение «%s» запущено, но процесс «%s» не найден за 7 с",
                        app.get("name"),
                        app.get("process") or "-",
                    )
                    self.show_toast(
                        f"«{app.get('name')}» запущен, но процесс не найден. Проверьте имя процесса в настройках плитки.",
                        "warning",
                        5600,
                    )

        self._states = states
        self.home_page.update_states(states)
        self._running_count = sum(1 for st in states.values() if st.get("running"))
        self._refresh_main_menu()

    def _refresh_main_menu(self) -> None:
        scenarios = self.config.scenarios()
        apps = self.config.apps()
        stats = self.config.stats()
        raw_launches = stats.get("app_launches")
        app_launches = raw_launches if isinstance(raw_launches, dict) else {}
        scenario_states: dict[str, str] = {}
        for scenario in scenarios:
            sid = str(scenario.get("id") or "")
            if sid in self._scenario_active:
                scenario_states[sid] = "active"
            elif sid in self._scenario_stopping:
                scenario_states[sid] = "stopping"
            elif sid in self._scenario_running:
                scenario_states[sid] = "running"
            else:
                scenario_states[sid] = "idle"
        self.main_menu_page.refresh(scenarios, scenario_states, apps, app_launches, self._states)

    # ======================================================================
    # Приложения: добавление, изменение, удаление, ВКЛ/ВЫКЛ
    # ======================================================================
    def _refresh_views(self) -> None:
        self.home_page.refresh_apps()
        self.scenarios_page.refresh()
        for sid, launched in list(self._scenario_active.items()):
            if self.config.get_scenario(sid) is None:
                self._scenario_active.pop(sid, None)
                continue
            self.scenarios_page.set_scenario_state(
                sid, "active", f"Запущено приложений: {len(launched)} · нажмите, чтобы выключить"
            )
        for sid in list(self._scenario_running):
            if self.config.get_scenario(sid) is not None:
                self.scenarios_page.set_scenario_state(sid, "running", "Выполняем действия…")
        self.library_page.on_library_changed()
        invalidate_snapshot()
        self._tick()

    def _on_add_app(self) -> None:
        dialog = AppEditorDialog(self, app=None, dark=bool(self.theme.get("dark", True)), theme=self.theme)
        if dialog.exec() != AppEditorDialog.Accepted:
            return
        data = dialog.result_data()
        existing = self.config.find_app_by_path(data["path"])
        if existing is not None:
            self.show_toast(f"«{existing.get('name')}» уже есть в приложениях", "info")
            return
        name = data.pop("name", "Приложение")
        data["name"] = name
        data.pop("id", None)
        app = self.config.add_app(data)
        self._refresh_views()
        self._open_page_by_key("applications")
        self.applications_page.show_apps()
        self.show_toast(f"«{app['name']}» добавлен в приложения", "success")

    def _on_library_add(self, entry: dict[str, Any]) -> None:
        path = str(entry.get("path") or "")
        existing = self.config.find_app_by_path(path)
        if existing is not None:
            self.show_toast(f"«{existing.get('name')}» уже есть в приложениях", "info")
            self.library_page.on_library_changed()
            return
        data = {
            "name": entry.get("name"),
            "path": path,
            "args": entry.get("args") or "",
            "process": entry.get("process") or "",
            "category": guess_category(str(entry.get("name") or "")),
            "source": "library",
            "close_mode": "soft",
            "autostart": False,
        }
        app = self.config.add_app(data)
        self._refresh_views()
        self.show_toast(f"«{app['name']}» добавлен в приложения", "success")

    def _on_edit_app(self, app_id: str) -> None:
        if app_id in self._busy or app_id in self._awaiting:
            self.show_toast("Дождитесь завершения операции с приложением", "info")
            return
        app = self.config.get_app(app_id)
        if app is None:
            return
        dialog = AppEditorDialog(self, app=app, dark=bool(self.theme.get("dark", True)), theme=self.theme)
        if dialog.exec() != AppEditorDialog.Accepted:
            return
        data = dialog.result_data()
        updated = self.config.update_app(app_id, data)
        if updated is not None:
            invalidate_snapshot()
            self._refresh_views()
            self.show_toast(f"«{updated['name']}»: изменения сохранены", "success")

    def _on_remove_app(self, app_id: str) -> None:
        if app_id in self._busy or app_id in self._awaiting:
            self.show_toast("Дождитесь завершения операции с приложением", "info")
            return
        app = self.config.get_app(app_id)
        if app is None:
            return
        used = sum(1 for s in self.config.scenarios() if any(a.get("app_id") == app_id for a in s.get("actions", [])))
        message = f"Плитка «{app.get('name')}» будет удалена из приложений."
        if used:
            message += f"\nОна также исчезнет из действий сценариев (затронуто сценариев: {used}). Сами сценарии останутся."
        if not confirm(self, "Удалить плитку?", message, confirm_text="Удалить плитку", danger=True):
            return
        for sid, launched in list(self._scenario_active.items()):
            if app_id in launched:
                launched.remove(app_id)
                if not launched:
                    self._scenario_active.pop(sid, None)
        if self.config.remove_app(app_id):
            self._busy.pop(app_id, None)
            self._awaiting.pop(app_id, None)
            self._refresh_views()
            self.show_toast(f"«{app.get('name')}» удалён из приложений", "info")

    def _on_open_folder(self, app_id: str) -> None:
        app = self.config.get_app(app_id)
        if app is None:
            return
        from ui.widgets import open_folder

        open_folder(str(app.get("path") or ""))

    def _ensure_windows_autostart(self) -> bool:
        if autostart_lib.is_autostart_enabled():
            return True
        ok, message = autostart_lib.enable_autostart()
        if ok:
            self.config.update_settings(run_at_startup=True)
            self.settings_page.refresh_autostart_state()
            return True
        self.show_toast(f"Не удалось включить автозапуск Slotar: {message}", "error", 5600)
        return False

    def _on_autostart_requested(self, app_id: str, checked: bool) -> None:
        app = self.config.get_app(app_id)
        if app is None:
            return
        if checked and not self._ensure_windows_autostart():
            self.home_page.refresh_apps()
            return
        updated = self.config.update_app(app_id, {"autostart": bool(checked)})
        self.home_page.refresh_apps()
        if updated is not None:
            if checked:
                self.show_toast(f"«{updated['name']}» будет открываться при входе в Windows", "success")
            else:
                self.show_toast(f"«{updated['name']}» больше не открывается при входе в Windows", "info")

    def _on_autoclicker_hotkey_changed(self, hotkey: str) -> None:
        ok, error = self.autoclicker_page.apply_hotkey()
        if ok:
            self.show_toast(f"Горячая клавиша автокликера: {hotkey}", "success")
        elif hotkey:
            self.show_toast(f"Не удалось назначить {hotkey}: {error}", "warning", 5200)

    def _animate_page(self, page: QWidget) -> None:
        if not (self._animations_enabled and self._transitions_enabled):
            return
        try:
            effect = QGraphicsOpacityEffect(page)
            effect.setOpacity(0.0)
            page.setGraphicsEffect(effect)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setDuration(180)
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)
            animation.setEasingCurve(QEasingCurve.OutCubic)
            animation.finished.connect(lambda p=page: p.setGraphicsEffect(None))
            self._transition_anim = animation
            animation.start()
        except Exception:
            try:
                page.setGraphicsEffect(None)
            except Exception:
                pass

    def _apply_effects_settings(self) -> None:
        settings = self.config.settings()
        enabled = bool(settings.get("animation_enabled", False))
        preset = str(settings.get("animation_preset") or "static")
        try:
            intensity = int(settings.get("animation_intensity") or 60)
        except (TypeError, ValueError):
            intensity = 60
        self._animations_enabled = enabled
        self._transitions_enabled = enabled and bool(settings.get("animation_transitions", True))
        if not hasattr(self, "_bg_effects") or not hasattr(self, "_overlay_effects"):
            return
        self._bg_effects.set_theme(self.theme)
        self._overlay_effects.set_theme(self.theme)
        self._bg_effects.apply_settings(enabled, preset, intensity)
        self._overlay_effects.apply_settings(
            enabled,
            bool(settings.get("animation_snow", False)),
            bool(settings.get("animation_garland", False)),
            intensity,
        )
        visible = self.isVisible() and not self.isMinimized()
        self._bg_effects.set_window_visible(visible)
        self._overlay_effects.set_window_visible(visible)

    def _set_effects_visible(self, visible: bool) -> None:
        if hasattr(self, "_bg_effects"):
            self._bg_effects.set_window_visible(visible)
        if hasattr(self, "_overlay_effects"):
            self._overlay_effects.set_window_visible(visible)

    def _apply_tile_appearance(self) -> None:
        settings = self.config.settings()
        style = str(settings.get("tile_style") or "solid")
        try:
            opacity = int(settings.get("tile_opacity") or 100)
        except (TypeError, ValueError):
            opacity = 100
        if hasattr(self, "home_page"):
            self.home_page.apply_appearance_settings(style, opacity)

    def _apply_sidebar_settings(self) -> None:
        if not hasattr(self, "_sidebar"):
            return
        settings = self.config.settings()
        pos = str(settings.get("sidebar_position") or "left").lower()
        if pos not in ("left", "right", "top", "bottom"):
            pos = "left"
        try:
            width = max(180, min(320, int(settings.get("sidebar_width") or 224)))
        except (TypeError, ValueError):
            width = 224
        show_discord = bool(settings.get("sidebar_show_discord", True))
        show_version = bool(settings.get("sidebar_show_version", True))
        raw_order = settings.get("sidebar_order")
        order = [str(x) for x in raw_order] if isinstance(raw_order, list) else []
        order = [pid for pid in order if pid in self._nav_map]
        for pid in PAGE_IDS:
            if pid not in order:
                order.append(pid)

        vertical = pos in ("left", "right")
        if vertical:
            self._sidebar.setFixedWidth(width)
            self._sidebar.setMinimumHeight(0)
            self._sidebar.setMaximumHeight(16777215)
            self._side_layout.setDirection(QBoxLayout.TopToBottom)
            self._side_layout.setContentsMargins(14, 16, 14, 14)
            self._nav_layout.setDirection(QBoxLayout.TopToBottom)
            self._nav_caption.setVisible(True)
            self._discord_btn.setVisible(show_discord)
            self._side_footer.setVisible(show_version)
            for btn in self._nav_buttons:
                btn.setMinimumWidth(0)
                btn.setMaximumWidth(16777215)
        else:
            self._sidebar.setFixedHeight(66)
            self._sidebar.setMinimumWidth(0)
            self._sidebar.setMaximumWidth(16777215)
            self._side_layout.setDirection(QBoxLayout.LeftToRight)
            self._side_layout.setContentsMargins(12, 10, 12, 10)
            self._nav_layout.setDirection(QBoxLayout.LeftToRight)
            self._nav_caption.setVisible(False)
            self._discord_btn.setVisible(False)
            self._side_footer.setVisible(False)
            for btn in self._nav_buttons:
                btn.setMinimumWidth(0)
                btn.setMaximumWidth(128)

        while self._nav_layout.count():
            self._nav_layout.takeAt(0)
        for pid in order:
            btn = self._nav_map.get(pid)
            if btn is not None:
                self._nav_layout.addWidget(btn)
                btn.show()

        if hasattr(self, "_body_grid"):
            while self._body_grid.count():
                self._body_grid.takeAt(0)
            for col in range(2):
                self._body_grid.setColumnStretch(col, 0)
            for row in range(2):
                self._body_grid.setRowStretch(row, 0)
            if pos == "left":
                self._body_grid.addWidget(self._sidebar, 0, 0)
                self._body_grid.addWidget(self._content_host, 0, 1)
                self._body_grid.setColumnStretch(1, 1)
                self._body_grid.setRowStretch(0, 1)
            elif pos == "right":
                self._body_grid.addWidget(self._content_host, 0, 0)
                self._body_grid.addWidget(self._sidebar, 0, 1)
                self._body_grid.setColumnStretch(0, 1)
                self._body_grid.setRowStretch(0, 1)
            elif pos == "top":
                self._body_grid.addWidget(self._sidebar, 0, 0)
                self._body_grid.addWidget(self._content_host, 1, 0)
                self._body_grid.setColumnStretch(0, 1)
                self._body_grid.setRowStretch(1, 1)
            else:
                self._body_grid.addWidget(self._content_host, 0, 0)
                self._body_grid.addWidget(self._sidebar, 1, 0)
                self._body_grid.setColumnStretch(0, 1)
                self._body_grid.setRowStretch(0, 1)
        self._sidebar.setProperty("side", pos)
        repolish(self._sidebar)
        self._position_overlays()

    def _on_pin_requested(self, app_id: str, pinned: bool) -> None:
        updated = self.config.set_pinned(app_id, bool(pinned))
        if updated is None:
            return
        self.home_page.refresh_apps()
        log.info("Плитка «%s»: закреплена=%s", updated.get("name"), bool(pinned))
        self.show_toast(
            f"«{updated['name']}» закреплена в начале списка" if pinned else f"«{updated['name']}» откреплена",
            "info",
        )

    def _on_reorder_requested(self, ordered_ids: Any) -> None:
        if self.config.reorder_apps([str(x) for x in ordered_ids or []]):
            self.home_page.refresh_apps()
            log.info("Порядок плиток изменён")

    def _on_toggle_app(self, app_id: str) -> None:
        if app_id in self._busy or app_id in self._awaiting:
            return
        app = self.config.get_app(app_id)
        if app is None:
            return
        path = str(app.get("path") or "").strip()
        if not path or not Path(path).exists():
            self.show_toast(f"Файл «{app.get('name')}» не найден. Нажмите на плитку, чтобы изменить путь.", "error", 5000)
            self._on_edit_app(app_id)
            return
        state = self._states.get(app_id) or app_state(app, self._tracker, use_marker=False)
        action = "close" if state.get("running") else "launch"
        self._busy[app_id] = action
        self._op_started[app_id] = time.perf_counter()
        self.home_page.set_tile_busy(app_id, action)
        soft = bool(self.config.settings().get("soft_close", True))
        name = str(app.get("name") or "Приложение")
        log.info(
            "Действие с приложением: %s «%s» (process=%s, soft=%s)",
            "закрытие" if action == "close" else "запуск",
            name,
            app.get("process") or "-",
            soft,
        )
        loglib.set_activity(
            operation="закрытие приложения" if action == "close" else "запуск приложения",
            app=name,
            action=action,
            detail=str(app.get("path") or ""),
        )

        def worker() -> None:
            started = time.perf_counter()
            try:
                if action == "close":
                    close_app(app, self._tracker, soft=soft)
                else:
                    launch_app(app, self._tracker)
                log.info(
                    "Фоновая операция завершена: %s «%s» за %.0f мс",
                    action,
                    name,
                    (time.perf_counter() - started) * 1000.0,
                )
                self.app_op_finished.emit(app_id, action, True, "")
            except Exception as exc:
                log.exception("Фоновая операция не удалась: %s «%s» за %.0f мс", action, name, (time.perf_counter() - started) * 1000.0)
                self.app_op_finished.emit(app_id, action, False, str(exc))

        threading.Thread(target=worker, name=f"slotar-app-{app_id}", daemon=True).start()

    def _on_app_op_finished(self, app_id: str, action: str, ok: bool, message: str) -> None:
        app = self.config.get_app(app_id)
        name = str(app.get("name") if app else "Приложение")
        started = self._op_started.pop(app_id, None)
        elapsed_ms = (time.perf_counter() - started) * 1000.0 if started is not None else 0.0
        loglib.clear_activity()
        if ok:
            log.info("%s «%s»: готово (%.0f мс)", "Закрытие" if action == "close" else "Запуск", name, elapsed_ms)
        else:
            log.error("%s «%s»: ошибка (%.0f мс): %s", "Закрытие" if action == "close" else "Запуск", name, elapsed_ms, message)
        if action == "launch":
            if ok:
                self.config.register_launches(1, app_ids=[app_id])
                self._awaiting[app_id] = {"mode": "launch", "until": time.time() + 7.0}
                self.show_toast(f"«{name}» запускается…", "success")
            else:
                self._busy.pop(app_id, None)
                self.home_page.set_tile_busy(app_id, None)
                self.show_toast(f"Не удалось запустить «{name}»: {message}", "error", 5600)
        else:
            self._busy.pop(app_id, None)
            self.home_page.set_tile_busy(app_id, None)
            if ok:
                self.show_toast(f"«{name}» выключен", "success")
            else:
                self.show_toast(f"Не удалось выключить «{name}»: {message}", "error", 5600)
        invalidate_snapshot()
        self._refresh_states()

    # ======================================================================
    # «Выключить всё»
    # ======================================================================
    def _on_stop_all(self) -> None:
        if self._stop_all_running:
            return
        running_apps = [a for a in self.config.apps() if (self._states.get(str(a["id"])) or {}).get("running")]
        if not running_apps:
            self.show_toast("Сейчас нет запущенных приложений", "info")
            return
        if len(running_apps) > 1 or self.isVisible():
            if not confirm(
                self,
                "Выключить все приложения?",
                f"Будет выполнено закрытие приложений: {len(running_apps)}. Приложения получат сигнал мягкого закрытия, чтобы успеть сохранить данные.",
                confirm_text="Выключить всё",
                danger=True,
            ):
                return
        self._stop_all_running = True
        total = len(running_apps)
        for app in running_apps:
            app_id = str(app["id"])
            if app_id not in self._busy and app_id not in self._awaiting:
                self._busy[app_id] = "close"
                self.home_page.set_tile_busy(app_id, "close")
        soft = bool(self.config.settings().get("soft_close", True))
        log.info("Выключить всё: приложений %s, мягкое=%s", total, soft)
        loglib.set_activity(operation="выключение всех приложений", detail=f"{total} приложений")

        def worker() -> None:
            errors: list[str] = []
            closed = 0
            for app in running_apps:
                try:
                    close_app(app, self._tracker, soft=soft)
                    closed += 1
                except Exception as exc:
                    log.exception("Выключить всё: ошибка для «%s»", app.get("name"))
                    errors.append(f"{app.get('name')}: {exc}")
            log.info("Выключить всё: закрыто %s из %s", closed, total)
            self.stop_all_finished.emit({"total": total, "closed": closed, "errors": errors})

        threading.Thread(target=worker, name="slotar-stop-all", daemon=True).start()

    def _on_stop_all_finished(self, payload: Any) -> None:
        self._stop_all_running = False
        loglib.clear_activity()
        data = dict(payload or {})
        for app in self.config.apps():
            app_id = str(app["id"])
            if self._busy.get(app_id) == "close":
                self._busy.pop(app_id, None)
                self.home_page.set_tile_busy(app_id, None)
        errors = data.get("errors") or []
        if errors:
            self.show_toast(f"Выключено приложений: {data.get('closed', 0)}. Ошибки: {errors[0]}", "warning", 5600)
        else:
            self.show_toast(f"Все приложения выключены ({data.get('closed', 0)})", "success")
        invalidate_snapshot()
        self._refresh_states()

    # ======================================================================
    # Сценарии
    # ======================================================================
    def _on_create_scenario(self) -> None:
        if not self.config.apps():
            self.show_toast("Сначала добавьте хотя бы одно приложение в раздел «Приложения» - затем создадим сценарий", "info", 4600)
            return
        dialog = ScenarioEditorDialog(
            self, self.config.apps(), scenario=None, dark=bool(self.theme.get("dark", True)), theme=self.theme
        )
        if dialog.exec() != ScenarioEditorDialog.Accepted:
            return
        data = dialog.result_data()
        data.pop("id", None)
        if data.get("autostart") and not self._ensure_windows_autostart():
            data["autostart"] = False
        scenario = self.config.add_scenario(data)
        self._refresh_views()
        self._open_page_by_key("hub")
        self.hub_page.show_scenarios()
        self.show_toast(f"Сценарий «{scenario['name']}» создан", "success")

    def _on_edit_scenario(self, scenario_id: str) -> None:
        if scenario_id in self._scenario_running or scenario_id in self._scenario_stopping:
            self.show_toast("Дождитесь завершения выполнения сценария", "info")
            return
        scenario = self.config.get_scenario(scenario_id)
        if scenario is None:
            return
        if not self.config.apps():
            self.show_toast("В разделе «Приложения» нет приложений - добавьте их, чтобы наполнить сценарий", "info")
            return
        dialog = ScenarioEditorDialog(
            self, self.config.apps(), scenario=scenario, dark=bool(self.theme.get("dark", True)), theme=self.theme
        )
        if dialog.exec() != ScenarioEditorDialog.Accepted:
            return
        data = dialog.result_data()
        if data.get("autostart") and not self._ensure_windows_autostart():
            data["autostart"] = False
        updated = self.config.update_scenario(scenario_id, data)
        self._refresh_views()
        if updated is not None:
            self.show_toast(f"Сценарий «{updated['name']}» сохранён", "success")

    def _on_delete_scenario(self, scenario_id: str) -> None:
        if scenario_id in self._scenario_running or scenario_id in self._scenario_stopping:
            self.show_toast("Нельзя удалить сценарий, пока он выполняется", "info")
            return
        scenario = self.config.get_scenario(scenario_id)
        if scenario is None:
            return
        if not confirm(
            self,
            "Удалить сценарий?",
            f"Сценарий «{scenario.get('name')}» будет удалён. Приложения в разделе «Приложения» останутся на месте.",
            confirm_text="Удалить сценарий",
            danger=True,
        ):
            return
        self.config.remove_scenario(scenario_id)
        self._scenario_active.pop(scenario_id, None)
        self._apply_scenario_hotkeys()
        self._refresh_views()
        self.settings_page.refresh_from_config()
        self.show_toast(f"Сценарий «{scenario.get('name')}» удалён", "info")

    def _run_scenario(self, scenario_id: str) -> None:
        if scenario_id in self._scenario_running or scenario_id in self._scenario_stopping:
            return
        scenario = self.config.get_scenario(scenario_id)
        if scenario is None:
            return
        if not scenario.get("actions"):
            self.show_toast("В сценарии нет действий - отредактируйте его", "warning")
            return
        apps_by_id = {str(a["id"]): dict(a) for a in self.config.apps()}
        self._scenario_running.add(scenario_id)
        scenario_name = str(scenario.get("name") or "Сценарий")
        log.info("Сценарий «%s»: запуск (%s действий)", scenario_name, len(scenario.get("actions") or []))
        loglib.set_activity(operation="выполнение сценария", app=scenario_name, detail=f"{len(scenario.get('actions') or [])} действий")
        self.scenarios_page.set_scenario_state(scenario_id, "running", "Выполняем действия…")

        def worker() -> None:
            started = time.perf_counter()
            try:
                result = scenario_core.execute_scenario_actions(scenario, apps_by_id, self._tracker)
                log.info("Сценарий «%s»: выполнен за %.0f мс", scenario_name, (time.perf_counter() - started) * 1000.0)
            except Exception:
                log.exception("Сценарий «%s»: исключение", scenario_name)
                result = {"launched": [], "errors": ["Внутренняя ошибка сценария"], "executed": 0}
            self.scenario_run_finished.emit(scenario_id, result)

        threading.Thread(target=worker, name=f"slotar-scenario-{scenario_id}", daemon=True).start()

    def _on_scenario_run_finished(self, scenario_id: str, result: Any) -> None:
        self._scenario_running.discard(scenario_id)
        loglib.clear_activity()
        data = dict(result or {})
        scenario = self.config.get_scenario(scenario_id)
        launched = [str(x) for x in (data.get("launched") or [])]
        errors = list(data.get("errors") or [])
        if errors:
            log.warning("Сценарий «%s»: замечания: %s", (scenario or {}).get("name") or scenario_id, errors)
        if launched:
            self.config.register_launches(len(launched), app_ids=launched)
        if scenario is None:
            self.scenarios_page.set_scenario_state(scenario_id, "idle")
            self._refresh_states()
            return
        name = str(scenario.get("name") or "Сценарий")
        if not errors:
            if launched:
                self.show_toast(f"Сценарий «{name}» выполнен: запущено приложений - {len(launched)}", "success")
            else:
                self.show_toast(f"Сценарий «{name}» выполнен", "success")
        elif launched:
            self.show_toast(f"Сценарий «{name}» выполнен с замечаниями: {errors[0]}", "warning", 5600)
        else:
            self.show_toast(f"Сценарий «{name}» не выполнен: {errors[0]}", "error", 6000)

        if bool(scenario.get("auto_close")) and launched:
            self._scenario_active[scenario_id] = launched
            self.scenarios_page.set_scenario_state(
                scenario_id, "active", f"Запущено приложений: {len(launched)} · нажмите, чтобы выключить"
            )
        else:
            self.scenarios_page.set_scenario_state(scenario_id, "idle")
        invalidate_snapshot()
        self._refresh_states()
        if bool(scenario.get("minimize_after")) and not errors:
            QTimer.singleShot(700, self.hide_to_tray)

    def _stop_scenario(self, scenario_id: str) -> None:
        if scenario_id in self._scenario_running or scenario_id in self._scenario_stopping:
            return
        launched_ids = list(self._scenario_active.get(scenario_id) or [])
        scenario = self.config.get_scenario(scenario_id) or {"id": scenario_id, "name": "Сценарий"}
        if not launched_ids:
            self._scenario_active.pop(scenario_id, None)
            self.scenarios_page.set_scenario_state(scenario_id, "idle")
            return
        self._scenario_stopping.add(scenario_id)
        self.scenarios_page.set_scenario_state(scenario_id, "running", "Останавливаем запущенные приложения…")
        apps_by_id = {str(a["id"]): dict(a) for a in self.config.apps()}
        soft = bool(self.config.settings().get("soft_close", True))
        scenario_name = str(scenario.get("name") or "Сценарий")
        log.info("Сценарий «%s»: остановка (%s приложений)", scenario_name, len(launched_ids))
        loglib.set_activity(operation="остановка сценария", app=scenario_name, detail=f"{len(launched_ids)} приложений")

        def worker() -> None:
            errors: list[str] = []
            closed = 0
            for app_id in launched_ids:
                app = apps_by_id.get(app_id)
                if app is None:
                    continue
                try:
                    close_app(app, self._tracker, soft=soft)
                    closed += 1
                except Exception as exc:
                    log.exception("Сценарий «%s»: не удалось закрыть «%s»", scenario_name, app.get("name"))
                    errors.append(f"{app.get('name')}: {exc}")
            log.info("Сценарий «%s»: остановлен, закрыто %s", scenario_name, closed)
            self.scenario_stop_finished.emit(scenario_id, {"errors": errors, "closed": closed})

        threading.Thread(target=worker, name=f"slotar-scenario-stop-{scenario_id}", daemon=True).start()

    def _on_scenario_stop_finished(self, scenario_id: str, result: Any) -> None:
        self._scenario_stopping.discard(scenario_id)
        loglib.clear_activity()
        self._scenario_active.pop(scenario_id, None)
        self.scenarios_page.set_scenario_state(scenario_id, "idle")
        scenario = self.config.get_scenario(scenario_id)
        name = str(scenario.get("name") if scenario else "Сценарий")
        errors = list((result or {}).get("errors") or [])
        if errors:
            self.show_toast(f"Сценарий «{name}» остановлен с замечаниями: {errors[0]}", "warning", 5600)
        else:
            self.show_toast(f"Сценарий «{name}» остановлен: приложения выключены", "success")
        invalidate_snapshot()
        self._refresh_states()

    # ======================================================================
    # Автозапуск приложений и сценариев при входе в Windows
    # ======================================================================
    def run_autostart_tasks(self) -> None:
        if self._autostart_started:
            return
        self._autostart_started = True
        apps = [dict(a) for a in self.config.apps() if a.get("autostart")]
        scenarios = [
            dict(s) for s in self.config.scenarios() if s.get("autostart") and s.get("actions")
        ]
        if not apps and not scenarios:
            return
        log.info("Автозапуск: приложений %s, сценариев %s", len(apps), len(scenarios))

        def worker() -> None:
            launched_apps = 0
            launched_ids: list[str] = []
            errors: list[str] = []
            for app in apps:
                try:
                    if not app_state(app, self._tracker, use_marker=False).get("running"):
                        launch_app(app, self._tracker)
                        launched_apps += 1
                        launched_ids.append(str(app.get("id") or ""))
                except Exception as exc:
                    errors.append(f"{app.get('name')}: {exc}")
                time.sleep(0.45)
            apps_by_id = {str(a["id"]): dict(a) for a in self.config.apps()}
            scenario_results: list[dict[str, Any]] = []
            for scenario in scenarios:
                res = scenario_core.execute_scenario_actions(scenario, apps_by_id, self._tracker)
                scenario_results.append({"id": str(scenario["id"]), "name": scenario.get("name", ""), "res": res})
            self.autostart_finished.emit(
                {
                    "launched_apps": launched_apps,
                    "launched_ids": launched_ids,
                    "scenario_results": scenario_results,
                    "errors": errors,
                }
            )

        threading.Thread(target=worker, name="slotar-autostart", daemon=True).start()

    def _on_autostart_finished(self, payload: Any) -> None:
        data = dict(payload or {})
        total_launched = int(data.get("launched_apps") or 0)
        launched_ids = [str(x) for x in (data.get("launched_ids") or []) if x]
        errors: list[str] = list(data.get("errors") or [])
        for item in data.get("scenario_results") or []:
            sid = str(item.get("id") or "")
            res = dict(item.get("res") or {})
            scenario = self.config.get_scenario(sid)
            launched = [str(x) for x in (res.get("launched") or [])]
            total_launched += len(launched)
            launched_ids.extend(launched)
            errors.extend(res.get("errors") or [])
            if scenario is not None and scenario.get("auto_close") and launched:
                self._scenario_active[sid] = launched
                self.scenarios_page.set_scenario_state(
                    sid, "active", f"Запущено приложений: {len(launched)} · нажмите, чтобы выключить"
                )
        if total_launched:
            self.config.register_launches(total_launched, app_ids=launched_ids)
        invalidate_snapshot()
        self._refresh_states()
        self._tick()
        if errors:
            log.warning("Автозапуск завершён с замечаниями: %s", errors[0])
            if self.isVisible():
                self.show_toast(f"Автозапуск завершён с замечаниями: {errors[0]}", "warning", 5600)
            elif self._tray is not None and self.config.settings().get("tray_notifications", True):
                self._tray.showMessage("Slotar: автозапуск", f"Есть замечания: {errors[0]}", QSystemTrayIcon.Warning, 6000)
        else:
            log.info("Автозапуск выполнен, запущено приложений: %s", total_launched)
            if not self.isVisible() and total_launched and self._tray is not None and self.config.settings().get("tray_notifications", True):
                self._tray.showMessage(
                    "Slotar: автозапуск выполнен",
                    f"Запущено приложений: {total_launched}",
                    QSystemTrayIcon.Information,
                    4500,
                )

    # ======================================================================
    # Всплывающие сообщения
    # ======================================================================
    def show_toast(self, text: str, kind: str = "info", timeout_ms: int = 3200) -> None:
        self._toast.show_message(str(text), kind, timeout_ms)
        self._toast.raise_()

    # ======================================================================
    # Окно: геометрия, без рамки, трей, закрытие
    # ======================================================================
    def _restore_geometry(self) -> None:
        try:
            win = dict(self.config.settings().get("window") or {})
        except Exception:
            win = {}
        app = QApplication.instance()
        screen = app.primaryScreen() if app is not None else None
        avail = screen.availableGeometry() if screen is not None else None
        width = int(win.get("w") or 1320)
        height = int(win.get("h") or 840)
        if avail is not None:
            width = min(width, max(1020, avail.width() - 30))
            height = min(height, max(660, avail.height() - 30))
        width = max(1020, width)
        height = max(660, height)
        self._normal_size = QSize(width, height)
        x = win.get("x")
        y = win.get("y")
        visible = False
        if x is not None and y is not None and avail is not None:
            rect_x, rect_y = int(x), int(y)
            candidate = avail.adjusted(-80, -40, 80, 40)
            visible = candidate.intersects(QRectF(rect_x, rect_y, width, height).toRect())
        if not visible:
            if avail is not None:
                rect_x = avail.x() + max(0, (avail.width() - width) // 2)
                rect_y = avail.y() + max(0, (avail.height() - height) // 2)
            else:
                rect_x, rect_y = 80, 60
        self._was_maximized = bool(win.get("maximized", False))
        self.setGeometry(int(rect_x), int(rect_y), int(width), int(height))

    def _save_geometry(self) -> None:
        if not self._initialized:
            return
        try:
            maximized = self.isMaximized() or (not self.isVisible() and self._was_maximized)
            if self.isMaximized():
                normal = self.normalGeometry()
                x, y, w, h = normal.x(), normal.y(), normal.width(), normal.height()
            elif not self.isVisible():
                geo = self.geometry()
                x, y, w, h = geo.x(), geo.y(), geo.width(), geo.height()
            else:
                geo = self.geometry()
                x, y, w, h = geo.x(), geo.y(), geo.width(), geo.height()
            if w < 400 or h < 300:
                return
            self.config.update_settings(window={"x": int(x), "y": int(y), "w": int(w), "h": int(h), "maximized": bool(maximized)})
        except Exception:
            pass

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            if self.isMinimized():
                self.showNormal()
            self.showMaximized()
        QTimer.singleShot(0, self._sync_maximized)

    def _sync_maximized(self) -> None:
        maximized = self.isMaximized()
        if self.isVisible():
            self._was_maximized = maximized
        for widget in (self._root, self._titlebar, self._sidebar):
            widget.setProperty("maximized", "true" if maximized else "false")
            repolish(widget)
        self._titlebar.set_maximized(maximized)
        QTimer.singleShot(0, self._position_overlays)

    def _position_overlays(self) -> None:
        rect = self._root.rect()
        inner = rect.adjusted(1, 1, -1, -1)
        if hasattr(self, "_bg_effects"):
            self._bg_effects.setGeometry(inner)
        if hasattr(self, "_overlay_effects"):
            self._overlay_effects.setGeometry(inner)
            self._overlay_effects.raise_()
        self._grip.move(max(0, rect.width() - self._grip.width() - 4), max(0, rect.height() - self._grip.height() - 4))
        self._grip.raise_()
        if self._toast.isVisible():
            self._toast._reposition()
            self._toast.raise_()

    def _frameless_hit_test(self, message: int) -> int:
        """Вычисляет зону изменения размера безрамного окна по сообщению WM_NCHITTEST."""
        if self.isMaximized():
            return 0
        import ctypes.wintypes as wintypes

        msg = wintypes.MSG.from_address(int(message))
        if msg.message != 0x0084:  # WM_NCHITTEST
            return 0
        gx = int(ctypes.c_short(msg.lParam & 0xFFFF).value)
        gy = int(ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value)
        pos = self.mapFromGlobal(QPoint(gx, gy))
        border = 6
        left = pos.x() < border
        right = pos.x() > self.width() - border
        top = pos.y() < border
        bottom = pos.y() > self.height() - border
        if left and top:
            return 13  # HTTOPLEFT
        if right and top:
            return 14  # HTTOPRIGHT
        if left and bottom:
            return 16  # HTBOTTOMLEFT
        if right and bottom:
            return 17  # HTBOTTOMRIGHT
        if left:
            return 10  # HTLEFT
        if right:
            return 11  # HTRIGHT
        if top:
            return 12  # HTTOP
        if bottom:
            return 15  # HTBOTTOM
        return 0

    def nativeEvent(self, eventType, message):  # noqa: N802
        """Возвращает стандартные зоны изменения размера безрамного окна (края и углы)."""
        try:
            raw = eventType.data() if hasattr(eventType, "data") else eventType
            if isinstance(raw, memoryview):
                raw = raw.tobytes()
            if raw == b"windows_generic_MSG":
                hit = self._frameless_hit_test(message)
                if hit:
                    return True, hit
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(0, self._position_overlays)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            QTimer.singleShot(0, self._sync_maximized)
            self._set_effects_visible(self.isVisible() and not self.isMinimized())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._set_effects_visible(not self.isMinimized())
        QTimer.singleShot(0, self._sync_maximized)

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._set_effects_visible(False)

    def show_window(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            if self._was_maximized:
                self.showMaximized()
            else:
                self.show()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self._sync_maximized)

    def hide_to_tray(self) -> None:
        if self._tray is None:
            self.showMinimized()
            return
        self._was_maximized = self.isMaximized()
        self._save_geometry()
        self.hide()

    def handle_instance_message(self, message: str) -> None:
        message = str(message or "").strip().lower()
        if message == "autostart":
            self.run_autostart_tasks()
        elif message in ("show", ""):
            self.show_window()
        elif message == "ping":
            pass

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._force_quit:
            self._save_geometry()
            event.accept()
            return
        self._save_geometry()
        if self.config.settings().get("minimize_to_tray", True) and self._tray is not None:
            event.ignore()
            self._was_maximized = self.isMaximized()
            self.hide()
            if not self._close_notice_shown and self.config.settings().get("tray_notifications", True):
                self._close_notice_shown = True
                self._tray.showMessage(
                    "Slotar свёрнут в трей",
                    "Приложения продолжают работать. Нажмите на иконку в трее, чтобы открыть пульт; выход - через её меню.",
                    QSystemTrayIcon.Information,
                    4200,
                )
            return
        event.accept()
        QApplication.instance().quit()

    def quit_application(self) -> None:
        self._force_quit = True
        self._save_geometry()
        self._tick_timer.stop()
        if self._tray is not None:
            self._tray.hide()
        self.close()
        QApplication.instance().quit()

    def _cleanup_update_files(self) -> None:
        try:
            removed = updater.cleanup_updates(updates_dir())
            if removed:
                log.info("Очищено старых файлов обновлений: %s", removed)
        except Exception:
            log.exception("Не удалось очистить файлы обновлений")

    # ======================================================================
    # Запуск окна
    # ======================================================================
    def begin(self, start_minimized: bool = False) -> None:
        if start_minimized and self._tray is not None:
            self._was_maximized = bool(self._was_maximized)
            self.hide()
            QTimer.singleShot(1800, self.run_autostart_tasks)
        else:
            if self._was_maximized:
                self.showMaximized()
            else:
                self.show()
            QTimer.singleShot(0, self._sync_maximized)
        self._cleanup_update_files()
        QTimer.singleShot(15000, self._cleanup_update_files)
        QTimer.singleShot(60000, self._cleanup_update_files)
        self._auto_check_timer.start()
