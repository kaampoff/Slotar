"""Главное меню запуска Slotar: крупные разделы и правая панель со сценариями и популярными приложениями."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.icons import app_pixmap
from core.themes import resolve_colors
from ui.icons import Glyph
from ui.widgets import Pill


def _with_alpha(color: str, alpha: int) -> QColor:
    result = QColor(color)
    result.setAlpha(max(0, min(255, int(alpha))))
    return result


class MenuButton(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, title: str, subtitle: str, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self._theme: dict[str, Any] = {}
        self.setObjectName("MainMenuButton")
        self.setProperty("_qss_dynamic", True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(94)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(22, 14, 20, 14)
        layout.setSpacing(16)
        self._icon = Glyph(icon_name, "accent", 30, self)
        layout.addWidget(self._icon, 0, Qt.AlignVCenter)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title_label = QLabel(title, self)
        title_label.setObjectName("H2")
        subtitle_label = QLabel(subtitle, self)
        subtitle_label.setObjectName("Small")
        subtitle_label.setWordWrap(True)
        text_col.addWidget(title_label)
        text_col.addWidget(subtitle_label)
        layout.addLayout(text_col, 1)
        self._arrow = Glyph("chevron_right", "muted", 18, self)
        layout.addWidget(self._arrow, 0, Qt.AlignVCenter)
        self._glow = QGraphicsDropShadowEffect(self)
        self._glow.setBlurRadius(28)
        self._glow.setOffset(0, 0)
        self._glow.setColor(QColor(255, 77, 61, 70))
        self.setGraphicsEffect(self._glow)

    def set_glow(self, alpha: int, blur: int) -> None:
        self._glow.setBlurRadius(blur)
        self._glow.setColor(_with_alpha(self._accent_color, alpha))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self.set_glow(150, 42)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.set_glow(70, 28)
        super().leaveEvent(event)

    @property
    def _accent_color(self) -> str:
        return resolve_colors(self._theme or {}).get("accent", "#ff4d3d")

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self.set_glow(70, 28)


class ScenarioMiniCard(QFrame):
    run_requested = Signal(str)
    stop_requested = Signal(str)

    def __init__(self, scenario: dict[str, Any], state: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardFlat")
        self.setProperty("_qss_dynamic", True)
        self.scenario_id = str(scenario.get("id") or "")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 9, 10, 9)
        layout.setSpacing(10)
        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        name = QLabel(str(scenario.get("name") or "Сценарий"), self)
        name.setStyleSheet("font-weight: 600;")
        desc = QLabel(str(scenario.get("description") or "").strip() or f"Действий: {len(scenario.get('actions') or [])}", self)
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        text_col.addWidget(name)
        text_col.addWidget(desc)
        layout.addLayout(text_col, 1)
        running = state in ("running", "stopping", "active")
        self._btn = QPushButton("Остановить" if state == "active" else ("Выполняется…" if running else "Запустить"), self)
        self._btn.setObjectName("Danger" if state == "active" else ("Secondary" if running else "Primary"))
        self._btn.setCursor(Qt.PointingHandCursor)
        self._btn.setEnabled(state not in ("running", "stopping"))
        if state == "active":
            self._btn.clicked.connect(lambda: self.stop_requested.emit(self.scenario_id))
        elif not running:
            self._btn.clicked.connect(lambda: self.run_requested.emit(self.scenario_id))
        layout.addWidget(self._btn, 0, Qt.AlignVCenter)


class PopularAppRow(QFrame):
    clicked = Signal(str)

    def __init__(self, app: dict[str, Any], launches: int, running: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app_id = str(app.get("id") or "")
        self.setObjectName("LibraryRow")
        self.setProperty("_qss_dynamic", True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(46)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(10)
        icon = QLabel(self)
        icon.setFixedSize(26, 26)
        icon.setAlignment(Qt.AlignCenter)
        icon.setPixmap(app_pixmap(str(app.get("path") or ""), str(app.get("name") or "?"), 24))
        layout.addWidget(icon)
        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        name = QLabel(str(app.get("name") or "Приложение"), self)
        name.setStyleSheet("font-weight: 600;")
        sub = QLabel(f"Запусков: {launches}" if launches else "Готово к запуску", self)
        sub.setObjectName("Small")
        text_col.addWidget(name)
        text_col.addWidget(sub)
        layout.addLayout(text_col, 1)
        pill = Pill("Работает" if running else "Выкл", "on" if running else "off", self)
        layout.addWidget(pill, 0, Qt.AlignVCenter)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.app_id)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class MainMenuPage(QWidget):
    navigate_requested = Signal(str)
    run_scenario_requested = Signal(str)
    stop_scenario_requested = Signal(str)
    toggle_app_requested = Signal(str)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._scenario_signature: tuple[Any, ...] | None = None
        self._popular_signature: tuple[Any, ...] | None = None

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
        outer = QVBoxLayout(host)
        outer.setContentsMargins(26, 22, 26, 26)
        outer.setSpacing(14)
        title = QLabel("Главная", host)
        title.setObjectName("H1")
        outer.addWidget(title)

        columns = QHBoxLayout()
        columns.setSpacing(18)
        outer.addLayout(columns, 1)

        self._menu_col = QVBoxLayout()
        self._menu_col.setSpacing(12)
        menu_defs = [
            ("applications", "Приложения", "Запуск приложений, добавление своих и автокликер", "apps"),
            ("monitoring", "Мониторинг", "Процессор, ядра, память, температуры и диски", "cpu"),
            ("customization", "Кастомизация", "Темы, анимации, снег, гирлянды и внешний вид окна", "palette"),
            ("hub", "ХАБ", "Сценарии, библиотека и витрина новых приложений", "bolt"),
            ("settings", "Настройки", "Обновления, бинды, резервная копия и диагностика", "settings"),
        ]
        self._buttons: dict[str, MenuButton] = {}
        for key, label, subtitle, icon_name in menu_defs:
            btn = MenuButton(key, label, subtitle, icon_name, host)
            btn.clicked.connect(self.navigate_requested.emit)
            self._buttons[key] = btn
            self._menu_col.addWidget(btn)
        self._menu_col.addStretch(1)
        columns.addLayout(self._menu_col, 3)

        side_scroll = QScrollArea(host)
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QFrame.NoFrame)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side_scroll.setMinimumWidth(368)
        side_scroll.setMaximumWidth(380)
        side_host = QWidget()
        side_host.setObjectName("Transparent")
        side_layout = QVBoxLayout(side_host)
        side_layout.setContentsMargins(0, 0, 4, 0)
        side_layout.setSpacing(10)
        side_scroll.setWidget(side_host)
        columns.addWidget(side_scroll, 1)

        cap_scen = QLabel("Готовые сценарии", side_host)
        cap_scen.setObjectName("Caption")
        side_layout.addWidget(cap_scen)
        self._scenarios_box = QVBoxLayout()
        self._scenarios_box.setSpacing(8)
        side_layout.addLayout(self._scenarios_box)
        self._scenarios_empty = QLabel("Сценариев пока нет - создайте их в ХАБе", side_host)
        self._scenarios_empty.setObjectName("Small")
        self._scenarios_empty.setWordWrap(True)
        side_layout.addWidget(self._scenarios_empty)

        side_layout.addSpacing(6)
        cap_apps = QLabel("Популярные приложения", side_host)
        cap_apps.setObjectName("Caption")
        side_layout.addWidget(cap_apps)
        self._popular_box = QVBoxLayout()
        self._popular_box.setSpacing(8)
        side_layout.addLayout(self._popular_box)
        self._popular_empty = QLabel("Пока нет запусков - запустите приложение, и оно появится здесь", side_host)
        self._popular_empty.setObjectName("Small")
        self._popular_empty.setWordWrap(True)
        side_layout.addWidget(self._popular_empty)
        side_layout.addStretch(1)

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def refresh(
        self,
        scenarios: list[dict[str, Any]],
        scenario_states: dict[str, str],
        apps: list[dict[str, Any]],
        app_launches: dict[str, Any],
        app_states: dict[str, dict[str, Any]],
    ) -> None:
        scen_sig = tuple(
            (
                str(s.get("id") or ""),
                str(s.get("name") or ""),
                str(s.get("description") or ""),
                len(s.get("actions") or []),
                scenario_states.get(str(s.get("id") or ""), "idle"),
            )
            for s in scenarios
        )
        if scen_sig != self._scenario_signature:
            self._scenario_signature = scen_sig
            self._clear_layout(self._scenarios_box)
            for scenario in scenarios[:6]:
                sid = str(scenario.get("id") or "")
                card = ScenarioMiniCard(scenario, scenario_states.get(sid, "idle"), self)
                card.run_requested.connect(self.run_scenario_requested.emit)
                card.stop_requested.connect(self.stop_scenario_requested.emit)
                self._scenarios_box.addWidget(card)
            self._scenarios_empty.setVisible(not scenarios)
            if len(scenarios) > 6:
                more = QPushButton(f"Ещё сценариев: {len(scenarios) - 6} - открыть ХАБ", self)
                more.setObjectName("Ghost")
                more.setCursor(Qt.PointingHandCursor)
                more.clicked.connect(lambda: self.navigate_requested.emit("hub"))
                self._scenarios_box.addWidget(more)

        ranked: list[tuple[int, int, dict[str, Any]]] = []
        for index, app in enumerate(apps):
            aid = str(app.get("id") or "")
            try:
                count = int(app_launches.get(aid) or 0)
            except (TypeError, ValueError):
                count = 0
            ranked.append((count, index, app))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        top = ranked[:5]
        pop_sig = tuple(
            (
                str(app.get("id") or ""),
                str(app.get("name") or ""),
                count,
                bool((app_states.get(str(app.get("id") or "")) or {}).get("running")),
            )
            for count, _, app in top
        )
        if pop_sig != self._popular_signature:
            self._popular_signature = pop_sig
            self._clear_layout(self._popular_box)
            for count, _, app in top:
                aid = str(app.get("id") or "")
                running = bool((app_states.get(aid) or {}).get("running"))
                row = PopularAppRow(app, count, running, self)
                row.clicked.connect(self.toggle_app_requested.emit)
                self._popular_box.addWidget(row)
            self._popular_empty.setVisible(not top)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        for btn in self._buttons.values():
            btn.apply_theme(self._theme)
