"""Страница сценариев: цепочки запуска и остановки приложений одним нажатием."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.themes import resolve_colors
from ui.icons import Glyph, IconButton
from ui.theme_manager import repolish
from ui.widgets import Pill


class ScenarioCard(QFrame):
    run_requested = Signal(str)
    stop_requested = Signal(str)
    edit_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, scenario: dict[str, Any], app_names: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ScenarioCard")
        self.setProperty("_qss_dynamic", True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setMinimumHeight(184)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._scenario = dict(scenario)
        self._app_names = dict(app_names)
        self._theme: dict[str, Any] = {}
        self._state = "idle"
        self._detail = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(11)
        self._icon_frame = QFrame(self)
        self._icon_frame.setObjectName("TileIcon")
        self._icon_frame.setFixedSize(44, 44)
        icon_layout = QVBoxLayout(self._icon_frame)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        icon_layout.setAlignment(Qt.AlignCenter)
        self._icon = Glyph(str(scenario.get("icon") or "bolt"), "accent", 19, self._icon_frame)
        icon_layout.addWidget(self._icon, 0, Qt.AlignCenter)
        top.addWidget(self._icon_frame)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._name = QLabel(str(scenario.get("name") or "Сценарий"), self)
        self._name.setObjectName("TileName")
        self._description = QLabel("", self)
        self._description.setObjectName("TileMeta")
        self._description.setWordWrap(False)
        text_col.addWidget(self._name)
        text_col.addWidget(self._description)
        top.addLayout(text_col, 1)

        self._pill = Pill("Готов", "info", self)
        top.addWidget(self._pill, 0, Qt.AlignTop)

        self._edit_btn = IconButton("edit", "muted", 28, 14, "Изменить", self)
        self._edit_btn.clicked.connect(lambda: self.edit_requested.emit(str(self._scenario.get("id"))))
        top.addWidget(self._edit_btn, 0, Qt.AlignTop)
        self._more_btn = IconButton("more", "muted", 28, 14, "Действия", self)
        self._more_btn.clicked.connect(self._show_menu)
        top.addWidget(self._more_btn, 0, Qt.AlignTop)
        layout.addLayout(top)

        self._summary = QLabel("", self)
        self._summary.setObjectName("Small")
        self._summary.setWordWrap(True)
        self._summary.setMinimumHeight(34)
        layout.addWidget(self._summary)

        layout.addStretch(1)
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self._detail_label = QLabel("", self)
        self._detail_label.setObjectName("FieldHint")
        bottom.addWidget(self._detail_label, 1)
        self._run_btn = QPushButton("Запустить", self)
        self._run_btn.setObjectName("Primary")
        self._run_btn.setCursor(Qt.PointingHandCursor)
        self._run_btn.setMinimumWidth(124)
        self._run_btn.clicked.connect(self._on_run_clicked)
        bottom.addWidget(self._run_btn)
        layout.addLayout(bottom)

        self.refresh(scenario, app_names)

    @property
    def scenario_id(self) -> str:
        return str(self._scenario.get("id") or "")

    def refresh(self, scenario: dict[str, Any], app_names: dict[str, str]) -> None:
        self._scenario = dict(scenario)
        self._app_names = dict(app_names)
        self._name.setText(str(scenario.get("name") or "Сценарий"))
        self._name.setToolTip(str(scenario.get("name") or ""))
        desc = str(scenario.get("description") or "").strip()
        self._description.setVisible(bool(desc))
        if desc:
            self._description.setText(self._description.fontMetrics().elidedText(desc, Qt.ElideRight, 280))
            self._description.setToolTip(desc)
        self._icon.set_glyph(str(scenario.get("icon") or "bolt"))
        self._summary.setText(self._build_summary())
        self.update_state(self._state, self._detail)

    def _build_summary(self) -> str:
        actions = self._scenario.get("actions") or []
        if not actions:
            return "Нет действий — откройте редактирование."
        parts: list[str] = []
        for action in actions:
            name = self._app_names.get(action.get("app_id"), "удалённое приложение")
            verb = "вкл." if action.get("action") == "launch" else "выкл."
            delay = float(action.get("delay") or 0.0)
            piece = f"{name} ({verb}"
            if delay > 0:
                piece += f", через {delay:g} с"
            piece += ")"
            parts.append(piece)
        text = "  →  ".join(parts)
        return text if len(text) <= 150 else text[:147] + "…"

    @staticmethod
    def _actions_word(count: int) -> str:
        if count % 10 == 1 and count % 100 != 11:
            return "действие"
        if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
            return "действия"
        return "действий"

    def _meta_text(self) -> str:
        count = len(self._scenario.get("actions") or [])
        flags = [f"{count} {self._actions_word(count)}"]
        if self._scenario.get("auto_close"):
            flags.append("автозакрытие")
        if self._scenario.get("autostart"):
            flags.append("автозапуск")
        if self._scenario.get("minimize_after"):
            flags.append("в трей")
        return "  ·  ".join(flags)

    def _show_menu(self) -> None:
        menu = QMenu(self)
        edit = QAction("Изменить…", menu)
        edit.triggered.connect(lambda: self.edit_requested.emit(self.scenario_id))
        menu.addAction(edit)
        delete = QAction("Удалить", menu)
        delete.triggered.connect(lambda: self.delete_requested.emit(self.scenario_id))
        menu.addAction(delete)
        menu.exec(self._more_btn.mapToGlobal(QPoint(0, self._more_btn.height())))

    def _on_run_clicked(self) -> None:
        if self._state == "active":
            self.stop_requested.emit(self.scenario_id)
        elif self._state != "running":
            self.run_requested.emit(self.scenario_id)

    def update_state(self, state: str, detail: str = "") -> None:
        self._state = state or "idle"
        self._detail = detail
        has_actions = bool(self._scenario.get("actions"))
        if not has_actions:
            self._pill.setText("Нет действий")
            self._pill.set_tone("error")
            self._run_btn.setText("Недоступен")
            self._run_btn.setEnabled(False)
            self._run_btn.setObjectName("Secondary")
            self._detail_label.setText("")
            prop = "empty"
        elif self._state == "running":
            self._pill.setText("Выполняется")
            self._pill.set_tone("busy")
            self._run_btn.setText("Выполняется…")
            self._run_btn.setEnabled(False)
            self._run_btn.setObjectName("Secondary")
            self._detail_label.setText(detail or self._meta_text())
            prop = "running"
        elif self._state == "active":
            self._pill.setText("Активен")
            self._pill.set_tone("on")
            self._run_btn.setText("Остановить")
            self._run_btn.setEnabled(True)
            self._run_btn.setObjectName("Secondary")
            self._detail_label.setText(detail or "Нажмите, чтобы выключить запущенное")
            prop = "active"
        else:
            self._pill.setText("Готов")
            self._pill.set_tone("info")
            self._run_btn.setText("Запустить")
            self._run_btn.setEnabled(True)
            self._run_btn.setObjectName("Primary")
            self._detail_label.setText(self._meta_text())
            prop = "idle"
        self.setProperty("active", "true" if prop == "active" else "false")
        self.setProperty("state", prop)
        repolish(self)
        style = self._run_btn.style()
        style.unpolish(self._run_btn)
        style.polish(self._run_btn)
        self._refresh_theme()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self._refresh_theme()
        self._icon.apply_theme(theme)
        self._edit_btn.apply_theme(theme)
        self._more_btn.apply_theme(theme)

    def _refresh_theme(self) -> None:
        if not self._theme:
            return
        c = resolve_colors(self._theme)
        if self._state == "active":
            color = c["success"]
        elif self._state == "running":
            color = c["warning"]
        elif not self._scenario.get("actions"):
            color = c["danger"]
        else:
            color = c["text_muted"]
        self._detail_label.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 600; background: transparent;")


class ScenariosPage(QWidget):
    create_requested = Signal()
    run_requested = Signal(str)
    stop_requested = Signal(str)
    edit_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._cards: dict[str, ScenarioCard] = {}
        self._states: dict[str, tuple[str, str]] = {}
        self._last_width = -1
        self._relayout_queued = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)

        body = QWidget()
        body.setObjectName("PageBody")
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(26, 22, 26, 28)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("Сценарии", body)
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        self._new_btn = QPushButton("Новый сценарий", body)
        self._new_btn.setObjectName("Primary")
        self._new_btn.setCursor(Qt.PointingHandCursor)
        self._new_btn.clicked.connect(self.create_requested.emit)
        header.addWidget(self._new_btn)
        layout.addLayout(header)

        self._cards_host = QWidget(body)
        self._cards_host.setObjectName("Transparent")
        self._grid = QGridLayout(self._cards_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(14)
        layout.addWidget(self._cards_host)

        self._empty = QFrame(body)
        self._empty.setObjectName("EmptyState")
        empty_layout = QHBoxLayout(self._empty)
        empty_layout.setContentsMargins(18, 14, 14, 14)
        empty_layout.setSpacing(14)
        empty_label = QLabel("Сценариев пока нет", self._empty)
        empty_label.setObjectName("EmptyText")
        empty_layout.addWidget(empty_label, 1)
        empty_btn = QPushButton("Новый сценарий", self._empty)
        empty_btn.setObjectName("Primary")
        empty_btn.setCursor(Qt.PointingHandCursor)
        empty_btn.clicked.connect(self.create_requested.emit)
        empty_layout.addWidget(empty_btn)
        layout.addWidget(self._empty)

        layout.addStretch(1)
        self.refresh()

    def _app_names(self) -> dict[str, str]:
        return {str(a["id"]): str(a.get("name") or "Приложение") for a in self.config.apps()}

    def refresh(self) -> None:
        scenarios = [dict(s) for s in self.config.scenarios()]
        app_names = self._app_names()
        for card in self._cards.values():
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()
        for scenario in scenarios:
            sid = str(scenario["id"])
            card = ScenarioCard(scenario, app_names, self._cards_host)
            card.run_requested.connect(self.run_requested.emit)
            card.stop_requested.connect(self.stop_requested.emit)
            card.edit_requested.connect(self.edit_requested.emit)
            card.delete_requested.connect(self.delete_requested.emit)
            if self._theme:
                card.apply_theme(self._theme)
            if sid in self._states:
                card.update_state(*self._states[sid])
            self._cards[sid] = card
        self._empty.setVisible(not scenarios)
        self._cards_host.setVisible(bool(scenarios))
        self._new_btn.setVisible(bool(scenarios))
        self._layout_cards(force=True)

    def _layout_cards(self, force: bool = False) -> None:
        width = max(400, self.width() - 52)
        if not force and abs(width - self._last_width) < 8:
            return
        self._last_width = width
        columns = 2 if width >= 820 else 1
        cards = list(self._cards.values())
        while self._grid.count():
            self._grid.takeAt(0)
        for index, card in enumerate(cards):
            row, col = divmod(index, columns)
            self._grid.addWidget(card, row, col)
        for col in range(2):
            self._grid.setColumnStretch(col, 1 if col < columns else 0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if abs(event.size().width() - event.oldSize().width()) > 2 or event.oldSize().width() < 0:
            if not self._relayout_queued:
                self._relayout_queued = True
                QTimer.singleShot(30, self._deferred_relayout)

    def _deferred_relayout(self) -> None:
        self._relayout_queued = False
        self._layout_cards()

    def set_scenario_state(self, scenario_id: str, state: str, detail: str = "") -> None:
        self._states[scenario_id] = (state, detail)
        card = self._cards.get(scenario_id)
        if card is not None:
            card.update_state(state, detail)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
