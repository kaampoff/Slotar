"""Стартовый экран Slotar: карточки разделов, пресеты, частые приложения и версия."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.icons import app_pixmap
from core.themes import resolve_colors
from core.version import DISCORD_URL
from ui.icons import discord_pixmap, glyph_pixmap
from ui.theme_manager import init_fonts
from ui.widgets import Pill


def _mix(first: QColor, second: QColor, amount: float) -> QColor:
    t = max(0.0, min(1.0, float(amount)))
    return QColor(
        int(first.red() + (second.red() - first.red()) * t),
        int(first.green() + (second.green() - first.green()) * t),
        int(first.blue() + (second.blue() - first.blue()) * t),
        int(first.alpha() + (second.alpha() - first.alpha()) * t),
    )


class SectionCard(QWidget):
    clicked = Signal(str)

    def __init__(
        self,
        key: str,
        title: str,
        icon_name: str,
        accent_key: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self._title = title
        self._icon = icon_name
        self._accent_key = accent_key
        self._theme: dict[str, Any] = {}
        self._hovered = False
        self.setObjectName("SectionCard")
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumSize(190, 210)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(300, 300)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self.update()

    def _accent(self, colors: dict[str, str]) -> QColor:
        palette = {
            "accent": "#ff3b6b",
            "accent_2": "#ff8a3d",
            "warning": "#f5c84b",
            "success": "#3ddc97",
            "danger": "#9b7bff",
            "muted": "#4da3ff",
            "cyan": "#22d3ee",
        }
        return QColor(palette.get(self._accent_key, "#ff3b6b"))

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        colors = resolve_colors(self._theme or {})
        accent = self._accent(colors)
        panel = QColor(colors.get("panel", "#111114"))
        panel_alt = QColor(colors.get("panel_alt", "#18181c"))
        border = QColor(colors.get("border", "#232329"))
        text = QColor(colors.get("text", "#f4f4f6"))
        muted = QColor(colors.get("text_muted", "#8e8e98"))

        width = float(self.width())
        height = float(self.height())
        rect = QRectF(1.0, 1.0, width - 2.0, height - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 18.0, 18.0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        background = QLinearGradient(0.0, 0.0, 0.0, height)
        background.setColorAt(0.0, _mix(panel, accent, 0.15 if self._hovered else 0.08))
        background.setColorAt(0.58, panel)
        background.setColorAt(1.0, panel)
        painter.fillPath(path, background)

        wide = width >= height * 4.5
        center = QPointF(height * 0.5, height * 0.5) if wide else QPointF(width / 2.0, height * 0.40)
        glow = QRadialGradient(center, max(width, height) * 0.62)
        glow_inner = QColor(accent)
        glow_inner.setAlpha(108 if self._hovered else 68)
        glow_outer = QColor(accent)
        glow_outer.setAlpha(0)
        glow.setColorAt(0.0, glow_inner)
        glow.setColorAt(1.0, glow_outer)
        painter.fillPath(path, glow)

        radius = min(44.0, height * 0.26) if wide else min(42.0, width * 0.17)
        circle = QRectF(center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0)
        circle_fill = QColor(accent)
        circle_fill.setAlpha(44 if self._hovered else 34)
        circle_border = QColor(accent)
        circle_border.setAlpha(125 if self._hovered else 85)
        painter.setBrush(circle_fill)
        painter.setPen(QPen(circle_border, 1.0))
        painter.drawEllipse(circle)

        icon_size = radius * 0.86
        icon_color = _mix(accent, QColor("#ffffff"), 0.18 if self._hovered else 0.0)
        pixmap = glyph_pixmap(self._icon, icon_color.name(), int(round(icon_size)), dpr=2.0)
        painter.setPen(Qt.NoPen)
        painter.drawPixmap(
            QRectF(center.x() - icon_size / 2.0, center.y() - icon_size / 2.0, icon_size, icon_size),
            pixmap,
            QRectF(0.0, 0.0, float(pixmap.width()), float(pixmap.height())),
        )

        arrow_center = QPointF(width - 27.0, 27.0)
        arrow_radius = 12.0
        arrow_fill = QColor(panel_alt)
        arrow_border = QColor(accent if self._hovered else border)
        arrow_border.setAlpha(150 if self._hovered else 255)
        painter.setBrush(arrow_fill)
        painter.setPen(QPen(arrow_border, 1.0))
        painter.drawEllipse(arrow_center, arrow_radius, arrow_radius)
        arrow_color = accent.name() if self._hovered else muted.name()
        arrow_pixmap = glyph_pixmap("chevron_right", arrow_color, 11, dpr=2.0)
        painter.drawPixmap(
            QRectF(arrow_center.x() - 5.5, arrow_center.y() - 5.5, 11.0, 11.0),
            arrow_pixmap,
            QRectF(0.0, 0.0, float(arrow_pixmap.width()), float(arrow_pixmap.height())),
        )

        border_color = QColor(accent if self._hovered else border)
        if self._hovered:
            border_color.setAlpha(170)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_color, 1.2))
        painter.drawPath(path)

        fonts = init_fonts()
        font = QFont(fonts.get("display") or fonts.get("text") or "Segoe UI")
        font.setBold(True)
        font.setPixelSize(22 if wide else (19 if width >= 260.0 else 16))
        painter.setFont(font)
        painter.setPen(text)
        if wide:
            text_left = center.x() + radius + 28.0
            title_rect = QRectF(text_left, 0.0, max(10.0, width - text_left - 64.0), height)
            painter.drawText(title_rect, int(Qt.AlignVCenter | Qt.AlignLeft), tr(self._title))
        else:
            title_rect = QRectF(14.0, height - 52.0, width - 28.0, 32.0)
            painter.drawText(title_rect, int(Qt.AlignHCenter | Qt.AlignVCenter), tr(self._title))
        painter.end()


class ScenarioMiniCard(QFrame):
    run_requested = Signal(str)
    stop_requested = Signal(str)

    def __init__(self, scenario: dict[str, Any], state: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardFlat")
        self.setProperty("_qss_dynamic", True)
        self.scenario_id = str(scenario.get("id") or "")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 8, 8)
        layout.setSpacing(8)
        name = QLabel(str(scenario.get("name") or "Пресет"), self)
        name.setStyleSheet("font-weight: 600;")
        name.setWordWrap(True)
        layout.addWidget(name, 1)
        running = state in ("running", "stopping", "active")
        btn = QPushButton("Остановить" if state == "active" else ("Выполняется…" if running else "Запустить"), self)
        btn.setObjectName("Danger" if state == "active" else ("Secondary" if running else "Primary"))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setEnabled(state not in ("running", "stopping"))
        if state == "active":
            btn.clicked.connect(lambda: self.stop_requested.emit(self.scenario_id))
        elif not running:
            btn.clicked.connect(lambda: self.run_requested.emit(self.scenario_id))
        layout.addWidget(btn, 0, Qt.AlignVCenter)


class PopularAppRow(QFrame):
    clicked = Signal(str)

    def __init__(self, app: dict[str, Any], launches: int, running: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app_id = str(app.get("id") or "")
        self.setObjectName("LibraryRow")
        self.setProperty("_qss_dynamic", True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(42)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 4, 9, 4)
        layout.setSpacing(9)
        icon = QLabel(self)
        icon.setFixedSize(24, 24)
        icon.setAlignment(Qt.AlignCenter)
        icon.setPixmap(app_pixmap(str(app.get("path") or ""), str(app.get("name") or "?"), 22))
        layout.addWidget(icon)
        name = QLabel(str(app.get("name") or "Приложение"), self)
        name.setStyleSheet("font-weight: 600;")
        layout.addWidget(name, 1)
        if launches:
            count = QLabel(str(launches), self)
            count.setObjectName("Small")
            layout.addWidget(count)
        layout.addWidget(Pill("Вкл" if running else "Выкл", "on" if running else "off", self))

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
    internet_toggle_requested = Signal(str)
    update_install_requested = Signal()
    update_dismiss_requested = Signal()

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._cards: list[SectionCard] = []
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
        host_row = QHBoxLayout(host)
        host_row.setContentsMargins(18, 14, 18, 18)
        host_row.setSpacing(0)
        content = QWidget(host)
        content.setObjectName("Transparent")
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        host_row.addWidget(content, 1)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        # Плашка обновления на главном экране.
        self._update_banner = QFrame(host)
        self._update_banner.setObjectName("UpdateBanner")
        self._update_banner.setVisible(False)
        ub = QHBoxLayout(self._update_banner)
        ub.setContentsMargins(16, 12, 12, 12)
        ub.setSpacing(12)
        ub_text = QVBoxLayout()
        ub_text.setSpacing(1)
        self._update_title = QLabel("", self._update_banner)
        self._update_title.setStyleSheet("font-weight: 700; font-size: 14px;")
        self._update_notes = QLabel("", self._update_banner)
        self._update_notes.setObjectName("Muted")
        ub_text.addWidget(self._update_title)
        ub_text.addWidget(self._update_notes)
        ub.addLayout(ub_text, 1)
        install_btn = QPushButton("Обновить", self._update_banner)
        install_btn.setObjectName("Primary")
        install_btn.setCursor(Qt.PointingHandCursor)
        install_btn.clicked.connect(self.update_install_requested.emit)
        later_btn = QPushButton("Позже", self._update_banner)
        later_btn.setObjectName("Ghost")
        later_btn.setCursor(Qt.PointingHandCursor)
        later_btn.clicked.connect(self.update_dismiss_requested.emit)
        ub.addWidget(install_btn)
        ub.addWidget(later_btn)
        outer.addWidget(self._update_banner)

        header_row = QHBoxLayout()
        header_row.setSpacing(16)
        self.discord_btn = QPushButton(host)
        self.discord_btn.setObjectName("DiscordCorner")
        self.discord_btn.setFixedSize(50, 50)
        self.discord_btn.setCursor(Qt.PointingHandCursor)
        self.discord_btn.setIcon(QIcon(discord_pixmap("#e6e9ff", 24, 2.0)))
        self.discord_btn.setIconSize(QSize(24, 24))
        self.discord_btn.setToolTip("Открыть Discord-сообщество Slotar")
        self.discord_btn.setAccessibleName("Discord")
        self.discord_btn.setStyleSheet(
            "QPushButton#DiscordCorner {"
            " background: rgba(88, 101, 242, 0.16);"
            " border: 1px solid rgba(88, 101, 242, 0.55);"
            " border-radius: 15px;"
            " padding: 0px;"
            "}"
            "QPushButton#DiscordCorner:hover {"
            " background: rgba(88, 101, 242, 0.42);"
            " border-color: rgba(120, 132, 255, 0.95);"
            "}"
            "QPushButton#DiscordCorner:pressed {"
            " background: rgba(88, 101, 242, 0.60);"
            "}"
        )
        self.discord_btn.clicked.connect(self._open_discord)
        header_row.addWidget(self.discord_btn, 0, Qt.AlignVCenter)
        discord_text = QVBoxLayout()
        discord_text.setSpacing(1)
        self.discord_title_label = QLabel("Сообщество", host)
        self.discord_title_label.setStyleSheet("font-size: 13px; font-weight: 700;")
        self.discord_title_label.setCursor(Qt.PointingHandCursor)
        self.discord_title_label.setToolTip("Открыть Discord-сообщество Slotar")
        self.discord_title_label.installEventFilter(self)
        discord_text.addWidget(self.discord_title_label)
        self.discord_hint_label = QLabel("Присоединяйся к нам", host)
        self.discord_hint_label.setObjectName("Small")
        self.discord_hint_label.setCursor(Qt.PointingHandCursor)
        self.discord_hint_label.setToolTip("Открыть Discord-сообщество Slotar")
        self.discord_hint_label.installEventFilter(self)
        discord_text.addWidget(self.discord_hint_label)
        header_row.addLayout(discord_text)
        header_row.addSpacing(14)
        header = QVBoxLayout()
        header.setSpacing(3)
        title = QLabel("Выбери раздел", host)
        title.setStyleSheet("font-size: 26px; font-weight: 800;")
        subtitle = QLabel("Запускай приложения, открывай пресеты и заходи в нужные разделы", host)
        subtitle.setObjectName("Small")
        header.addWidget(title)
        header.addWidget(subtitle)
        header_row.addLayout(header, 1)
        outer.addLayout(header_row)

        columns = QHBoxLayout()
        columns.setSpacing(26)
        outer.addLayout(columns, 1)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(26)
        grid.setVerticalSpacing(26)
        columns.addLayout(grid, 1)

        cards = [
            ("applications", "Приложения", "apps", "accent"),
            ("presets", "Пресеты", "bolt", "accent_2"),
            ("hub", "ХАБ", "library", "warning"),
            ("monitoring", "Мониторинг", "cpu", "success"),
            ("customization", "Кастомизация", "palette", "danger"),
            ("settings", "Настройки", "settings", "muted"),
            ("internet", "Интернет", "globe", "cyan"),
        ]
        # Сетка 2–3–2 без пустых ячеек: «Интернет» по центру среднего ряда.
        positions = {
            "applications": (0, 0, 1, 3),
            "presets": (0, 3, 1, 3),
            "hub": (1, 0, 1, 2),
            "internet": (1, 2, 1, 2),
            "monitoring": (1, 4, 1, 2),
            "customization": (2, 0, 1, 3),
            "settings": (2, 3, 1, 3),
        }
        for column in range(6):
            grid.setColumnStretch(column, 1)
        for row in range(3):
            grid.setRowStretch(row, 1)
        for key, card_title, icon_name, accent_key in cards:
            card = SectionCard(key, card_title, icon_name, accent_key, host)
            card.clicked.connect(self.navigate_requested.emit)
            row, column, row_span, column_span = positions[key]
            grid.addWidget(card, row, column, row_span, column_span)
            self._cards.append(card)

        side = QVBoxLayout()
        side.setSpacing(16)
        columns.addLayout(side, 0)
        side_host = QWidget(host)
        side_host.setObjectName("Transparent")
        side_host.setMinimumWidth(320)
        side_host.setMaximumWidth(380)
        side_host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        side_col = QVBoxLayout(side_host)
        side_col.setContentsMargins(0, 0, 0, 0)
        side_col.setSpacing(16)
        side.addWidget(side_host, 1)

        preset_panel = QFrame(side_host)
        preset_panel.setObjectName("Card")
        preset_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        preset_layout = QVBoxLayout(preset_panel)
        preset_layout.setContentsMargins(14, 12, 14, 14)
        preset_layout.setSpacing(8)
        preset_title = QLabel("Готовые пресеты", preset_panel)
        preset_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        preset_layout.addWidget(preset_title)
        self._scenarios_box = QVBoxLayout()
        self._scenarios_box.setSpacing(7)
        preset_layout.addLayout(self._scenarios_box)
        self._scenarios_empty = QLabel("Пресетов пока нет - создайте их в разделе «Пресеты»", preset_panel)
        self._scenarios_empty.setObjectName("Small")
        self._scenarios_empty.setWordWrap(True)
        preset_layout.addWidget(self._scenarios_empty)
        preset_layout.addStretch(1)
        side_col.addWidget(preset_panel, 1)
        side_col.addWidget(self._build_internet_panel(side_host))

        popular_panel = QFrame(side_host)
        popular_panel.setObjectName("Card")
        popular_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        popular_layout = QVBoxLayout(popular_panel)
        popular_layout.setContentsMargins(14, 12, 14, 14)
        popular_layout.setSpacing(8)
        popular_title = QLabel("Частые приложения", popular_panel)
        popular_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        popular_layout.addWidget(popular_title)
        self._popular_box = QVBoxLayout()
        self._popular_box.setSpacing(6)
        popular_layout.addLayout(self._popular_box)
        self._popular_empty = QLabel("Пока нет приложений - добавьте их в разделе «Приложения»", popular_panel)
        self._popular_empty.setObjectName("Small")
        self._popular_empty.setWordWrap(True)
        popular_layout.addWidget(self._popular_empty)
        popular_layout.addStretch(1)
        side_col.addWidget(popular_panel, 1)

    def _build_internet_panel(self, parent: QWidget) -> QFrame:
        panel = QFrame(parent)
        panel.setObjectName("Card")
        panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        box = QVBoxLayout(panel)
        box.setContentsMargins(14, 12, 14, 14)
        box.setSpacing(8)
        title = QLabel("Интернет", panel)
        title.setStyleSheet("font-size: 14px; font-weight: 700;")
        box.addWidget(title)
        self._internet_zapret_pill, self._internet_zapret_btn = self._make_internet_tool_row(
            panel, box, "zapret", "zapret"
        )
        self._internet_proxy_pill, self._internet_proxy_btn = self._make_internet_tool_row(
            panel, box, "proxy", "TgWsProxy"
        )
        return panel

    def _make_internet_tool_row(
        self, panel: QFrame, box: QVBoxLayout, key: str, title: str
    ) -> tuple[Pill, QPushButton]:
        row = QFrame(panel)
        row.setObjectName("LibraryRow")
        row.setFixedHeight(44)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(10, 4, 6, 4)
        row_layout.setSpacing(8)
        name = QLabel(title, row)
        name.setStyleSheet("font-weight: 600;")
        row_layout.addWidget(name, 1)
        pill = Pill("Выкл", "off", row)
        pill.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        row_layout.addWidget(pill, 0, Qt.AlignVCenter)
        button = QPushButton("Включить", row)
        button.setObjectName("Secondary")
        button.setCursor(Qt.PointingHandCursor)
        button.setMinimumWidth(96)
        button.clicked.connect(lambda _checked=False, tool=key: self.internet_toggle_requested.emit(tool))
        row_layout.addWidget(button, 0, Qt.AlignVCenter)
        box.addWidget(row)
        return pill, button

    def set_internet_state(self, state: dict[str, Any] | None) -> None:
        data = dict(state or {})
        self._apply_internet_tool_state(
            self._internet_zapret_pill, self._internet_zapret_btn, data.get("zapret") or {}
        )
        self._apply_internet_tool_state(
            self._internet_proxy_pill, self._internet_proxy_btn, data.get("proxy") or {}
        )

    @staticmethod
    def _apply_internet_tool_state(pill: Pill, button: QPushButton, state: dict[str, Any]) -> None:
        running = bool(state.get("running"))
        busy = bool(state.get("busy"))
        available = bool(state.get("available", True))
        if busy:
            label = str(state.get("busy_label") or ("Остановка…" if running else "Запуск…"))
            pill.setText(label)
            pill.set_tone("busy")
            button.setText(label)
            button.setEnabled(False)
            return
        if not available:
            pill.setText("Нет")
            pill.set_tone("off")
            button.setText("Включить")
            button.setEnabled(False)
            button.setToolTip("Компоненты недоступны")
            return
        button.setToolTip("")
        button.setEnabled(True)
        if running:
            pill.setText("Вкл")
            pill.set_tone("on")
            button.setText("Выключить")
        else:
            pill.setText("Выкл")
            pill.set_tone("off")
            button.setText("Включить")

    def _open_discord(self) -> None:
        try:
            QDesktopServices.openUrl(QUrl(DISCORD_URL))
        except Exception:
            pass

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched in (getattr(self, "discord_title_label", None), getattr(self, "discord_hint_label", None)):
            if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                self._open_discord()
                return True
        return super().eventFilter(watched, event)

    def show_update(self, info: dict[str, Any]) -> None:
        version = str(info.get("version") or "")
        self._update_title.setText(f"Доступно обновление Slotar {version}".strip())
        notes = str(info.get("notes") or "").strip()
        first_line = ""
        for line in notes.splitlines():
            clean = line.strip().lstrip("#").strip()
            if clean and "sha256" not in clean.lower():
                first_line = clean[:140]
                break
        self._update_notes.setText(first_line)
        self._update_notes.setVisible(bool(first_line))
        self._update_banner.setVisible(True)

    def hide_update(self) -> None:
        self._update_banner.setVisible(False)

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
                scenario_states.get(str(s.get("id") or ""), "idle"),
            )
            for s in scenarios[:4]
        )
        if scen_sig != self._scenario_signature:
            self._scenario_signature = scen_sig
            self._clear_layout(self._scenarios_box)
            for scenario in scenarios[:4]:
                sid = str(scenario.get("id") or "")
                card = ScenarioMiniCard(scenario, scenario_states.get(sid, "idle"), self)
                card.run_requested.connect(self.run_scenario_requested.emit)
                card.stop_requested.connect(self.stop_scenario_requested.emit)
                self._scenarios_box.addWidget(card)
            self._scenarios_empty.setVisible(not scenarios)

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
        for card in self._cards:
            card.apply_theme(self._theme)
