"""Раздел «Кастомизация»: темы, оформление, анимации, плитки и сайдбар."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import PAGE_IDS
from ui.effects import BACKGROUND_PRESETS
from ui.pages.themes_page import ThemesPage
from ui.widgets import ToggleSwitch, hline


class CustomizationPage(QWidget):
    apply_requested = Signal(str)
    notify = Signal(str, str)
    effects_changed = Signal()
    tile_appearance_changed = Signal()
    sidebar_changed = Signal()

    def __init__(self, config: Any, theme_id: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._refreshing = False
        self._sidebar_order: list[str] = list(PAGE_IDS)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar = QWidget(self)
        bar.setObjectName("Transparent")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(26, 14, 26, 0)
        bar_layout.setSpacing(8)
        self._tabs: list[QPushButton] = []
        for index, title in enumerate(("Темы", "Интерфейс и эффекты")):
            btn = QPushButton(title, bar)
            btn.setObjectName("Chip")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=index: self.show_tab(i))
            self._tabs.append(btn)
            bar_layout.addWidget(btn)
        bar_layout.addStretch(1)
        root.addWidget(bar)
        self._tabs[0].setChecked(True)

        self.stack = QStackedWidget(self)
        self.stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        root.addWidget(self.stack, 1)

        self.themes_page = ThemesPage(theme_id, self.stack)
        self.themes_page.apply_requested.connect(self.apply_requested.emit)
        self.themes_page.notify.connect(self.notify.emit)
        self.stack.addWidget(self.themes_page)

        self._appearance_page = self._build_appearance_page()
        self.stack.addWidget(self._appearance_page)

    def show_tab(self, index: int) -> None:
        index = max(0, min(1, int(index)))
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self._tabs):
            btn.setChecked(i == index)

    def set_active_theme(self, theme_id: str) -> None:
        self.themes_page.set_active_theme(theme_id)

    # ---------- построение карточек ----------
    @staticmethod
    def _make_card(parent: QWidget, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 15, 18, 16)
        layout.setSpacing(10)
        label = QLabel(title, card)
        label.setStyleSheet("font-size: 15px; font-weight: 700;")
        layout.addWidget(label)
        layout.addWidget(hline(card))
        return card, layout

    @staticmethod
    def _switch_row(parent: QWidget, title: str, hint: str, switch: ToggleSwitch) -> QWidget:
        row = QWidget(parent)
        row.setObjectName("Transparent")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        title_label = QLabel(title, row)
        title_label.setStyleSheet("font-weight: 600;")
        hint_label = QLabel(hint, row)
        hint_label.setObjectName("Small")
        hint_label.setWordWrap(True)
        text_col.addWidget(title_label)
        text_col.addWidget(hint_label)
        layout.addLayout(text_col, 1)
        layout.addWidget(switch, 0, Qt.AlignVCenter)
        return row

    def _build_appearance_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("Page")
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)
        host = QWidget()
        host.setObjectName("PageBody")
        scroll.setWidget(host)
        outer = QVBoxLayout(host)
        outer.setContentsMargins(26, 18, 26, 30)
        outer.setSpacing(14)
        outer.setAlignment(Qt.AlignTop)
        content = QWidget(host)
        content.setObjectName("Transparent")
        content.setMaximumWidth(980)
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(14)
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(content, 100)
        center.addStretch(1)
        outer.addLayout(center)
        self._build_effects_card(content)
        self._build_tile_card(content)
        self._build_sidebar_card(content)
        self._content_layout.addStretch(1)
        return page

    def _build_effects_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Анимации и эффекты")
        desc = QLabel(
            "Анимированный фон, снег, гирлянда и плавные переходы между разделами. "
            "Всё отключается главным переключателем; по умолчанию анимации выключены.",
            card,
        )
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        self._animations_switch = ToggleSwitch(card)
        self._animations_switch.toggled.connect(self._on_effects_changed)
        layout.addWidget(self._switch_row(card, "Анимации и эффекты", "Главный переключатель фона, снега, гирлянды и переходов.", self._animations_switch))
        layout.addWidget(hline(card))
        preset_row = QWidget(card)
        preset_row.setObjectName("Transparent")
        preset_layout = QHBoxLayout(preset_row)
        preset_layout.setContentsMargins(0, 0, 0, 0)
        preset_layout.setSpacing(14)
        preset_title = QLabel("Фон окна", preset_row)
        preset_title.setStyleSheet("font-weight: 600;")
        preset_layout.addWidget(preset_title, 1)
        self._preset_combo = QComboBox(preset_row)
        self._preset_combo.setMinimumWidth(250)
        for preset_id, preset_name in BACKGROUND_PRESETS:
            self._preset_combo.addItem(preset_name, preset_id)
        self._preset_combo.currentIndexChanged.connect(self._on_effects_changed)
        preset_layout.addWidget(self._preset_combo, 0, Qt.AlignVCenter)
        layout.addWidget(preset_row)
        intensity_row = QWidget(card)
        intensity_row.setObjectName("Transparent")
        intensity_layout = QHBoxLayout(intensity_row)
        intensity_layout.setContentsMargins(0, 0, 0, 0)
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
        layout.addWidget(self._switch_row(card, "Гирлянда", "Работающие лампочки по верхнему краю в цветах темы.", self._garland_switch))
        self._transitions_switch = ToggleSwitch(card)
        self._transitions_switch.toggled.connect(self._on_effects_changed)
        layout.addWidget(self._switch_row(card, "Плавные переходы", "Плавное появление разделов при переключении.", self._transitions_switch))
        self._content_layout.addWidget(card)

    def _build_tile_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Плитки приложений")
        desc = QLabel("Стиль карточек приложений: обычные, полупрозрачные или blur-стекло.", card)
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        style_row = QWidget(card)
        style_row.setObjectName("Transparent")
        style_layout = QHBoxLayout(style_row)
        style_layout.setContentsMargins(0, 0, 0, 0)
        style_layout.setSpacing(14)
        title = QLabel("Стиль плиток", style_row)
        title.setStyleSheet("font-weight: 600;")
        style_layout.addWidget(title, 1)
        self._tile_style_combo = QComboBox(style_row)
        self._tile_style_combo.setMinimumWidth(210)
        for key, label in (("solid", "Обычные"), ("glass", "Прозрачные"), ("blur", "Blur-стекло")):
            self._tile_style_combo.addItem(label, key)
        self._tile_style_combo.currentIndexChanged.connect(self._on_tile_changed)
        style_layout.addWidget(self._tile_style_combo, 0, Qt.AlignVCenter)
        layout.addWidget(style_row)
        opacity_row = QWidget(card)
        opacity_row.setObjectName("Transparent")
        opacity_layout = QHBoxLayout(opacity_row)
        opacity_layout.setContentsMargins(0, 0, 0, 0)
        opacity_layout.setSpacing(14)
        title = QLabel("Прозрачность", opacity_row)
        title.setStyleSheet("font-weight: 600;")
        opacity_layout.addWidget(title, 1)
        self._tile_opacity_slider = QSlider(Qt.Horizontal, opacity_row)
        self._tile_opacity_slider.setRange(20, 100)
        self._tile_opacity_slider.setSingleStep(5)
        self._tile_opacity_slider.setMinimumWidth(190)
        self._tile_opacity_slider.valueChanged.connect(self._on_tile_changed)
        opacity_layout.addWidget(self._tile_opacity_slider, 0, Qt.AlignVCenter)
        self._tile_opacity_label = QLabel("100%", opacity_row)
        self._tile_opacity_label.setObjectName("Small")
        self._tile_opacity_label.setMinimumWidth(42)
        self._tile_opacity_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        opacity_layout.addWidget(self._tile_opacity_label)
        layout.addWidget(opacity_row)
        self._content_layout.addWidget(card)

    def _build_sidebar_card(self, parent: QWidget) -> None:
        card, layout = self._make_card(parent, "Сайдбар")
        desc = QLabel("Положение, ширина, порядок кнопок, видимость Discord и подписи версии.", card)
        desc.setObjectName("Small")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        pos_row = QWidget(card)
        pos_row.setObjectName("Transparent")
        pos_layout = QHBoxLayout(pos_row)
        pos_layout.setContentsMargins(0, 0, 0, 0)
        pos_layout.setSpacing(14)
        title = QLabel("Расположение", pos_row)
        title.setStyleSheet("font-weight: 600;")
        pos_layout.addWidget(title, 1)
        self._sidebar_pos_combo = QComboBox(pos_row)
        self._sidebar_pos_combo.setMinimumWidth(210)
        for key, label in (("left", "Слева"), ("right", "Справа"), ("top", "Сверху"), ("bottom", "Снизу")):
            self._sidebar_pos_combo.addItem(label, key)
        self._sidebar_pos_combo.currentIndexChanged.connect(self._on_sidebar_changed)
        pos_layout.addWidget(self._sidebar_pos_combo, 0, Qt.AlignVCenter)
        layout.addWidget(pos_row)
        width_row = QWidget(card)
        width_row.setObjectName("Transparent")
        width_layout = QHBoxLayout(width_row)
        width_layout.setContentsMargins(0, 0, 0, 0)
        width_layout.setSpacing(14)
        title = QLabel("Ширина панели", width_row)
        title.setStyleSheet("font-weight: 600;")
        width_layout.addWidget(title, 1)
        self._sidebar_width_slider = QSlider(Qt.Horizontal, width_row)
        self._sidebar_width_slider.setRange(180, 320)
        self._sidebar_width_slider.setSingleStep(4)
        self._sidebar_width_slider.setMinimumWidth(190)
        self._sidebar_width_slider.valueChanged.connect(self._on_sidebar_changed)
        width_layout.addWidget(self._sidebar_width_slider, 0, Qt.AlignVCenter)
        self._sidebar_width_label = QLabel("224 px", width_row)
        self._sidebar_width_label.setObjectName("Small")
        self._sidebar_width_label.setMinimumWidth(54)
        self._sidebar_width_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        width_layout.addWidget(self._sidebar_width_label)
        layout.addWidget(width_row)
        layout.addWidget(hline(card))
        self._sidebar_discord_switch = ToggleSwitch(card)
        self._sidebar_discord_switch.toggled.connect(self._on_sidebar_changed)
        layout.addWidget(self._switch_row(card, "Кнопка Discord", "Показывать кнопку сообщества в сайдбаре.", self._sidebar_discord_switch))
        self._sidebar_version_switch = ToggleSwitch(card)
        self._sidebar_version_switch.toggled.connect(self._on_sidebar_changed)
        layout.addWidget(self._switch_row(card, "Подпись версии", "Показывать версию Slotar внизу сайдбара.", self._sidebar_version_switch))
        layout.addWidget(hline(card))
        order_title = QLabel("Порядок разделов", card)
        order_title.setStyleSheet("font-weight: 600;")
        layout.addWidget(order_title)
        self._sidebar_order_host = QWidget(card)
        self._sidebar_order_host.setObjectName("Transparent")
        self._sidebar_order_layout = QVBoxLayout(self._sidebar_order_host)
        self._sidebar_order_layout.setContentsMargins(0, 0, 0, 0)
        self._sidebar_order_layout.setSpacing(6)
        layout.addWidget(self._sidebar_order_host)
        self._content_layout.addWidget(card)

    # ---------- обработчики ----------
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

    def _on_tile_changed(self, *_: Any) -> None:
        self._tile_opacity_label.setText(f"{int(self._tile_opacity_slider.value())}%")
        if self._refreshing:
            return
        self.config.update_settings(
            tile_style=str(self._tile_style_combo.currentData() or "solid"),
            tile_opacity=int(self._tile_opacity_slider.value()),
        )
        self.tile_appearance_changed.emit()

    def _on_sidebar_changed(self, *_: Any) -> None:
        self._sidebar_width_label.setText(f"{int(self._sidebar_width_slider.value())} px")
        pos = str(self._sidebar_pos_combo.currentData() or "left")
        self._sidebar_width_slider.setEnabled(pos in ("left", "right"))
        if self._refreshing:
            return
        self.config.update_settings(
            sidebar_position=pos,
            sidebar_width=int(self._sidebar_width_slider.value()),
            sidebar_show_discord=bool(self._sidebar_discord_switch.isChecked()),
            sidebar_show_version=bool(self._sidebar_version_switch.isChecked()),
            sidebar_order=list(self._sidebar_order),
        )
        self.sidebar_changed.emit()

    def _rebuild_sidebar_order_rows(self) -> None:
        while self._sidebar_order_layout.count():
            item = self._sidebar_order_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        titles = {
            "main": "Главная",
            "applications": "Приложения",
            "monitoring": "Мониторинг",
            "customization": "Кастомизация",
            "hub": "ХАБ",
            "settings": "Настройки",
        }
        total = len(self._sidebar_order)
        for index, pid in enumerate(self._sidebar_order):
            row_widget = QWidget(self._sidebar_order_host)
            row_widget.setObjectName("Transparent")
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            label = QLabel(titles.get(pid, pid), row_widget)
            row.addWidget(label, 1)
            up_btn = QPushButton("↑", row_widget)
            up_btn.setObjectName("Secondary")
            up_btn.setFixedWidth(36)
            up_btn.setEnabled(index > 0)
            up_btn.clicked.connect(lambda _=False, p=pid: self._move_sidebar_order(p, -1))
            row.addWidget(up_btn)
            down_btn = QPushButton("↓", row_widget)
            down_btn.setObjectName("Secondary")
            down_btn.setFixedWidth(36)
            down_btn.setEnabled(index < total - 1)
            down_btn.clicked.connect(lambda _=False, p=pid: self._move_sidebar_order(p, 1))
            row.addWidget(down_btn)
            self._sidebar_order_layout.addWidget(row_widget)

    def _move_sidebar_order(self, pid: str, delta: int) -> None:
        if pid not in self._sidebar_order:
            return
        index = self._sidebar_order.index(pid)
        target = index + delta
        if target < 0 or target >= len(self._sidebar_order):
            return
        self._sidebar_order[index], self._sidebar_order[target] = self._sidebar_order[target], self._sidebar_order[index]
        self._rebuild_sidebar_order_rows()
        self._on_sidebar_changed()

    # ---------- обновление из конфига ----------
    def refresh_from_config(self) -> None:
        s = self.config.settings()
        self._refreshing = True
        try:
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
                intensity = max(0, min(100, int(s.get("animation_intensity") or 60)))
            except (TypeError, ValueError):
                intensity = 60
            self._intensity_slider.blockSignals(True)
            self._intensity_slider.setValue(intensity)
            self._intensity_slider.blockSignals(False)
            self._intensity_label.setText(f"{intensity}%")

            style = str(s.get("tile_style") or "solid")
            idx = self._tile_style_combo.findData(style)
            self._tile_style_combo.blockSignals(True)
            self._tile_style_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._tile_style_combo.blockSignals(False)
            try:
                opacity = max(20, min(100, int(s.get("tile_opacity") or 100)))
            except (TypeError, ValueError):
                opacity = 100
            self._tile_opacity_slider.blockSignals(True)
            self._tile_opacity_slider.setValue(opacity)
            self._tile_opacity_slider.blockSignals(False)
            self._tile_opacity_label.setText(f"{opacity}%")

            pos = str(s.get("sidebar_position") or "left")
            idx = self._sidebar_pos_combo.findData(pos)
            self._sidebar_pos_combo.blockSignals(True)
            self._sidebar_pos_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._sidebar_pos_combo.blockSignals(False)
            try:
                width = max(180, min(320, int(s.get("sidebar_width") or 224)))
            except (TypeError, ValueError):
                width = 224
            self._sidebar_width_slider.blockSignals(True)
            self._sidebar_width_slider.setValue(width)
            self._sidebar_width_slider.blockSignals(False)
            self._sidebar_width_label.setText(f"{width} px")
            self._sidebar_width_slider.setEnabled(pos in ("left", "right"))
            self._sidebar_discord_switch.set_checked_silent(bool(s.get("sidebar_show_discord", True)))
            self._sidebar_version_switch.set_checked_silent(bool(s.get("sidebar_show_version", True)))
            raw_order = s.get("sidebar_order")
            order = [str(x) for x in raw_order] if isinstance(raw_order, list) else []
            if set(order) != set(PAGE_IDS) or len(order) != len(PAGE_IDS):
                order = list(PAGE_IDS)
            self._sidebar_order = order
            self._rebuild_sidebar_order_rows()
        finally:
            self._refreshing = False

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
