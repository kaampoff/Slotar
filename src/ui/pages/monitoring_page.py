"""Страница «Мониторинг»: загрузка всего ПК, ядра, память и диски."""
from __future__ import annotations

import os
import threading
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.monitor import format_bytes, get_monitor_snapshot, read_temperatures
from core.processes import format_uptime
from ui.widgets import StatCard, hline


class _TempBridge(QObject):
    ready = Signal(list)


class MonitoringPage(QWidget):
    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._core_rows: list[tuple[QLabel, QProgressBar]] = []
        self._disk_rows: dict[str, dict[str, Any]] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)
        self._temps_timer = QTimer(self)
        self._temps_timer.setInterval(15000)
        self._temps_timer.timeout.connect(self._request_temperatures)
        self._temperature_loading = False
        self._temp_bridge = _TempBridge(self)
        self._temp_bridge.ready.connect(self._update_temperatures)
        self._last_snapshot: dict[str, Any] = {}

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
        layout.setContentsMargins(26, 22, 26, 30)
        layout.setSpacing(14)
        layout.setAlignment(Qt.AlignTop)

        title = QLabel("Мониторинг", host)
        title.setObjectName("H1")
        layout.addWidget(title)

        self._build_summary(layout, host)
        self._build_cores(layout, host)
        self._build_memory(layout, host)
        self._build_temperatures(layout, host)
        self._build_disks(layout, host)
        layout.addStretch(1)
        self._apply_theme_to_widgets()

    # ---------- построение ----------
    def _make_card(self, parent: QWidget, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("Card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 15, 18, 16)
        box.setSpacing(11)
        label = QLabel(title, card)
        label.setStyleSheet("font-size: 15px; font-weight: 700;")
        box.addWidget(label)
        box.addWidget(hline(card))
        return card, box

    def _build_summary(self, layout: QVBoxLayout, parent: QWidget) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)
        self._card_cpu = StatCard("Процессор", parent)
        self._card_ram = StatCard("Оперативная память", parent)
        self._card_uptime = StatCard("ПК работает", parent)
        self._card_processes = StatCard("Процессов", parent)
        for card in (self._card_cpu, self._card_ram, self._card_uptime, self._card_processes):
            row.addWidget(card, 1)
        layout.addLayout(row)

    def _build_cores(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Ядра процессора")
        count = max(1, int(os.cpu_count() or 1))
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        columns = 2 if count > 4 else 1
        for index in range(count):
            cell = QWidget(card)
            cell.setObjectName("Transparent")
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.setSpacing(4)
            header = QHBoxLayout()
            header.setContentsMargins(0, 0, 0, 0)
            name = QLabel(f"Ядро {index + 1}", cell)
            name.setObjectName("Small")
            percent = QLabel("0%", cell)
            percent.setObjectName("Small")
            header.addWidget(name)
            header.addStretch(1)
            header.addWidget(percent)
            cell_layout.addLayout(header)
            bar = QProgressBar(cell)
            bar.setRange(0, 100)
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            cell_layout.addWidget(bar)
            row, col = divmod(index, columns)
            grid.addWidget(cell, row, col)
            self._core_rows.append((percent, bar))
        for col in range(columns):
            grid.setColumnStretch(col, 1)
        box.addLayout(grid)
        layout.addWidget(card)

    def _build_memory(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Память")
        row = QHBoxLayout()
        row.setSpacing(10)
        self._ram_label = QLabel("-", card)
        self._ram_label.setStyleSheet("font-weight: 600;")
        self._ram_free_label = QLabel("", card)
        self._ram_free_label.setObjectName("Small")
        row.addWidget(self._ram_label)
        row.addStretch(1)
        row.addWidget(self._ram_free_label)
        box.addLayout(row)
        self._ram_bar = QProgressBar(card)
        self._ram_bar.setRange(0, 100)
        self._ram_bar.setTextVisible(False)
        self._ram_bar.setFixedHeight(10)
        box.addWidget(self._ram_bar)
        swap_row = QHBoxLayout()
        swap_row.setSpacing(10)
        self._swap_label = QLabel("Подкачка: -", card)
        self._swap_label.setObjectName("Small")
        self._swap_value = QLabel("", card)
        self._swap_value.setObjectName("Small")
        swap_row.addWidget(self._swap_label)
        swap_row.addStretch(1)
        swap_row.addWidget(self._swap_value)
        box.addLayout(swap_row)
        self._swap_bar = QProgressBar(card)
        self._swap_bar.setRange(0, 100)
        self._swap_bar.setTextVisible(False)
        self._swap_bar.setFixedHeight(6)
        box.addWidget(self._swap_bar)
        layout.addWidget(card)

    def _build_temperatures(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Температуры")
        hint = QLabel(
            "Датчики температуры читаются в фоне. На Windows нужен доступ к ACPI/WMI или запущенный LibreHardwareMonitor; для видеокарт NVIDIA используется nvidia-smi.",
            card,
        )
        hint.setObjectName("Small")
        hint.setWordWrap(True)
        box.addWidget(hint)
        self._temp_empty = QLabel("Данные о температуре пока не получены", card)
        self._temp_empty.setObjectName("Small")
        box.addWidget(self._temp_empty)
        self._temps_host = QWidget(card)
        self._temps_host.setObjectName("Transparent")
        self._temps_layout = QVBoxLayout(self._temps_host)
        self._temps_layout.setContentsMargins(0, 0, 0, 0)
        self._temps_layout.setSpacing(8)
        box.addWidget(self._temps_host)
        layout.addWidget(card)

    def _build_disks(self, layout: QVBoxLayout, parent: QWidget) -> None:
        self._disks_card, box = self._make_card(parent, "Диски")
        self._disks_box = box
        self._disks_empty = QLabel("Диски не найдены", self._disks_card)
        self._disks_empty.setObjectName("Small")
        box.addWidget(self._disks_empty)
        self._disks_host = QWidget(self._disks_card)
        self._disks_host.setObjectName("Transparent")
        self._disks_layout = QVBoxLayout(self._disks_host)
        self._disks_layout.setContentsMargins(0, 0, 0, 0)
        self._disks_layout.setSpacing(12)
        box.addWidget(self._disks_host)
        layout.addWidget(self._disks_card)

    # ---------- обновление ----------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh(force=True)
        if not self._timer.isActive():
            self._timer.start()
        if not self._temps_timer.isActive():
            self._temps_timer.start()
        self._request_temperatures()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()
        self._temps_timer.stop()

    def _request_temperatures(self) -> None:
        if self._temperature_loading:
            return
        self._temperature_loading = True
        if not self._temps_host.isVisible():
            self._temp_empty.setText("Чтение датчиков температуры…")
            self._temp_empty.setVisible(True)

        def worker() -> None:
            try:
                items = read_temperatures()
            except Exception:
                items = []
            self._temp_bridge.ready.emit(items)

        threading.Thread(target=worker, name="slotar-temperatures", daemon=True).start()

    def _update_temperatures(self, items: Any) -> None:
        self._temperature_loading = False
        data = list(items or [])
        while self._temps_layout.count():
            item = self._temps_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        if not data:
            self._temps_host.setVisible(False)
            self._temp_empty.setText("Датчики температуры недоступны на этом ПК (нет доступа к ACPI/WMI или не найден nvidia-smi)")
            self._temp_empty.setVisible(True)
            return
        self._temp_empty.setVisible(False)
        self._temps_host.setVisible(True)
        for entry in data:
            name = str(entry.get("name") or "Датчик")
            try:
                temp = float(entry.get("temp") or 0.0)
            except (TypeError, ValueError):
                temp = 0.0
            row_widget = QWidget(self._temps_host)
            row_widget.setObjectName("Transparent")
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            label = QLabel(name, row_widget)
            label.setStyleSheet("font-weight: 600;")
            row.addWidget(label, 1)
            value = QLabel(f"{temp:.0f} °C", row_widget)
            value.setObjectName("Small")
            row.addWidget(value)
            self._temps_layout.addWidget(row_widget)

    def refresh(self, force: bool = False) -> None:
        snapshot = get_monitor_snapshot(force=force)
        self._last_snapshot = snapshot
        cpu_total = float(snapshot.get("cpu_total") or 0.0)
        cpu_count = int(snapshot.get("cpu_count") or 1)
        ram_percent = float(snapshot.get("ram_percent") or 0.0)
        ram_total = int(snapshot.get("ram_total") or 0)
        ram_used = int(snapshot.get("ram_used") or 0)
        ram_available = int(snapshot.get("ram_available") or 0)
        sw_total = int(snapshot.get("swap_total") or 0)
        sw_used = int(snapshot.get("swap_used") or 0)
        sw_percent = float(snapshot.get("swap_percent") or 0.0)
        uptime = float(snapshot.get("uptime") or 0.0)
        self._card_cpu.set_value(f"{cpu_total:.0f}%")
        self._card_cpu.set_sub(f"{cpu_count} логических ядер")
        self._card_ram.set_value(f"{ram_percent:.0f}%")
        self._card_ram.set_sub(f"{format_bytes(ram_used)} из {format_bytes(ram_total)}")
        self._card_uptime.set_value(format_uptime(uptime, compact=True))
        self._card_uptime.set_sub("с момента включения")
        self._card_processes.set_value(str(int(snapshot.get("process_count") or 0)))
        self._card_processes.set_sub("активных процессов")

        per_core = snapshot.get("cpu_per_core") or []
        for index, (label, bar) in enumerate(self._core_rows):
            value = float(per_core[index]) if index < len(per_core) else 0.0
            label.setText(f"{value:.0f}%")
            bar.setValue(int(round(value)))

        self._ram_label.setText(f"Используется {format_bytes(ram_used)} из {format_bytes(ram_total)} ({ram_percent:.0f}%)")
        self._ram_free_label.setText(f"Свободно: {format_bytes(ram_available)}")
        self._ram_bar.setValue(int(round(ram_percent)))
        self._swap_label.setText("Подкачка")
        self._swap_value.setText(
            f"{format_bytes(sw_used)} из {format_bytes(sw_total)} ({sw_percent:.0f}%)" if sw_total else "не используется"
        )
        self._swap_bar.setValue(int(round(sw_percent)) if sw_total else 0)

        self._update_disks(list(snapshot.get("disks") or []))

    def _update_disks(self, disks: list[dict[str, Any]]) -> None:
        active_keys: set[str] = set()
        for disk in disks:
            key = f"{disk.get('mount')}|{disk.get('device')}"
            active_keys.add(key)
            row = self._disk_rows.get(key)
            if row is None:
                widget = QWidget(self._disks_host)
                widget.setObjectName("Transparent")
                layout = QVBoxLayout(widget)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(5)
                header = QHBoxLayout()
                header.setContentsMargins(0, 0, 0, 0)
                title = QLabel("", widget)
                title.setStyleSheet("font-weight: 600;")
                info = QLabel("", widget)
                info.setObjectName("Small")
                header.addWidget(title)
                header.addStretch(1)
                header.addWidget(info)
                layout.addLayout(header)
                bar = QProgressBar(widget)
                bar.setRange(0, 100)
                bar.setTextVisible(False)
                bar.setFixedHeight(8)
                layout.addWidget(bar)
                self._disks_layout.addWidget(widget)
                row = {"widget": widget, "title": title, "info": info, "bar": bar}
                self._disk_rows[key] = row
            mount = str(disk.get("mount") or "")
            fstype = str(disk.get("fstype") or "")
            row["title"].setText(f"{mount}  ·  {disk.get('device') or ''}".strip(" ·"))
            total = int(disk.get("total") or 0)
            used = int(disk.get("used") or 0)
            free = int(disk.get("free") or 0)
            percent = float(disk.get("percent") or 0.0)
            row["info"].setText(
                f"Свободно {format_bytes(free)} из {format_bytes(total)}  ·  занято {format_bytes(used)} ({percent:.0f}%)"
                + (f"  ·  {fstype}" if fstype else "")
            )
            row["bar"].setValue(int(round(percent)))
        for key in list(self._disk_rows):
            if key not in active_keys:
                row = self._disk_rows.pop(key)
                row["widget"].setParent(None)
                row["widget"].deleteLater()
        self._disks_empty.setVisible(not disks)
        self._disks_host.setVisible(bool(disks))

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self._apply_theme_to_widgets()

    def _apply_theme_to_widgets(self) -> None:
        for attr in ("_card_cpu", "_card_ram", "_card_uptime", "_card_processes"):
            card = getattr(self, attr, None)
            if card is not None and self._theme:
                try:
                    card.apply_theme(self._theme)
                except Exception:
                    pass
