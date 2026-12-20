"""Страница «Мониторинг»: загрузка всего ПК, сеть, видеокарта, процессы, ядра, память и диски."""
from __future__ import annotations

import os
import threading
from typing import Any

from PySide6.QtCore import QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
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

from core.monitor import (
    format_bytes,
    format_speed,
    get_monitor_snapshot,
    read_gpu_info,
    read_temperatures,
    read_top_processes,
)
from core.processes import format_uptime
from core.themes import resolve_colors
from ui.widgets import StatCard, hline

HISTORY_POINTS = 60


class _TempBridge(QObject):
    ready = Signal(list)


class _DataBridge(QObject):
    ready = Signal(object)


class LineChart(QWidget):
    """Простой линейный график с заливкой под первым рядом."""

    def __init__(self, parent: QWidget | None = None, points: int = HISTORY_POINTS) -> None:
        super().__init__(parent)
        self._points = max(2, int(points))
        self._series: list[tuple[list[float], QColor]] = []
        self._maximum = 100.0
        self._grid = QColor("#2a2a31")
        self.setMinimumHeight(118)
        self.setMaximumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        colors = resolve_colors(theme or {})
        self._grid = QColor(colors.get("border", "#232329"))
        self.update()

    def set_series(self, series: list[tuple[list[float], QColor | str]], maximum: float | None = None) -> None:
        self._series = [(list(values), QColor(color)) for values, color in series]
        peak = max((max(values) if values else 0.0 for values, _ in self._series), default=0.0)
        if maximum is not None:
            self._maximum = max(1e-6, float(maximum))
        else:
            self._maximum = max(peak * 1.15, 1.0)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        width = max(2, self.width())
        height = max(2, self.height())
        pad_l, pad_r, pad_t, pad_b = 6.0, 6.0, 8.0, 8.0
        pen = QPen(self._grid)
        pen.setWidthF(1.0)
        for index in range(1, 4):
            y = pad_t + (height - pad_t - pad_b) * index / 4.0
            painter.setPen(pen)
            painter.drawLine(QPointF(pad_l, y), QPointF(width - pad_r, y))
        plot_w = width - pad_l - pad_r
        plot_h = height - pad_t - pad_b
        for series_index, (values, color) in enumerate(self._series):
            if not values:
                continue
            count = len(values)
            offset = self._points - count
            points: list[QPointF] = []
            for index, value in enumerate(values):
                x = pad_l + plot_w * ((offset + index) / max(1, self._points - 1))
                ratio = max(0.0, min(1.0, float(value) / self._maximum))
                y = height - pad_b - plot_h * ratio
                points.append(QPointF(x, y))
            if series_index == 0 and len(points) >= 2:
                fill_path = QPainterPath()
                fill_path.moveTo(points[0].x(), height - pad_b)
                for point in points:
                    fill_path.lineTo(point)
                fill_path.lineTo(points[-1].x(), height - pad_b)
                fill_path.closeSubpath()
                fill = QColor(color)
                fill.setAlpha(42)
                painter.fillPath(fill_path, fill)
            line_color = QColor(color)
            painter.setPen(QPen(line_color, 1.8))
            painter.setBrush(Qt.NoBrush)
            if len(points) == 1:
                painter.drawPoint(points[0])
            else:
                path = QPainterPath()
                path.moveTo(points[0])
                for point in points[1:]:
                    path.lineTo(point)
                painter.drawPath(path)
        painter.end()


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
        self._gpu_timer = QTimer(self)
        self._gpu_timer.setInterval(4000)
        self._gpu_timer.timeout.connect(self._request_gpu)
        self._procs_timer = QTimer(self)
        self._procs_timer.setInterval(2500)
        self._procs_timer.timeout.connect(self._request_processes)
        self._temperature_loading = False
        self._gpu_loading = False
        self._procs_loading = False
        self._temp_bridge = _TempBridge(self)
        self._temp_bridge.ready.connect(self._update_temperatures)
        self._gpu_bridge = _DataBridge(self)
        self._gpu_bridge.ready.connect(self._update_gpu)
        self._procs_bridge = _DataBridge(self)
        self._procs_bridge.ready.connect(self._update_processes)
        self._last_snapshot: dict[str, Any] = {}
        self._history_cpu: list[float] = []
        self._history_ram: list[float] = []
        self._history_down: list[float] = []
        self._history_up: list[float] = []
        self._gpu_info: dict[str, Any] | None = None
        self._processes: list[dict[str, Any]] = []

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
        layout.setContentsMargins(26, 22, 26, 24)
        layout.setSpacing(14)
        layout.setAlignment(Qt.AlignTop)

        title = QLabel("Мониторинг", host)
        title.setObjectName("H1")
        layout.addWidget(title)

        self._build_summary(layout, host)
        self._build_load_history(layout, host)
        self._build_network(layout, host)
        self._build_gpu(layout, host)
        self._build_processes(layout, host)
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
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self._card_cpu = StatCard("Процессор", parent)
        self._card_ram = StatCard("Оперативная память", parent)
        self._card_gpu = StatCard("Видеокарта", parent)
        self._card_net = StatCard("Сеть", parent)
        self._card_uptime = StatCard("ПК работает", parent)
        self._card_processes = StatCard("Процессов", parent)
        cards = (
            self._card_cpu,
            self._card_ram,
            self._card_gpu,
            self._card_net,
            self._card_uptime,
            self._card_processes,
        )
        for index, card in enumerate(cards):
            row, col = divmod(index, 3)
            grid.addWidget(card, row, col)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        layout.addLayout(grid)

    def _build_load_history(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Нагрузка за последнюю минуту")
        self._load_chart = LineChart(card)
        box.addWidget(self._load_chart)
        legend = QHBoxLayout()
        legend.setSpacing(18)
        self._legend_cpu = QLabel("CPU 0%", card)
        self._legend_cpu.setObjectName("Small")
        self._legend_ram = QLabel("Память 0%", card)
        self._legend_ram.setObjectName("Small")
        legend.addWidget(self._legend_cpu)
        legend.addWidget(self._legend_ram)
        legend.addStretch(1)
        box.addLayout(legend)
        layout.addWidget(card)

    def _build_network(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Сеть")
        row = QHBoxLayout()
        row.setSpacing(18)
        self._net_down_label = QLabel("↓ 0 Б/с", card)
        self._net_down_label.setStyleSheet("font-size: 16px; font-weight: 700;")
        self._net_up_label = QLabel("↑ 0 Б/с", card)
        self._net_up_label.setStyleSheet("font-size: 16px; font-weight: 700;")
        row.addWidget(self._net_down_label)
        row.addWidget(self._net_up_label)
        row.addStretch(1)
        hint = QLabel("60 секунд", card)
        hint.setObjectName("Small")
        row.addWidget(hint)
        box.addLayout(row)
        self._net_chart = LineChart(card)
        box.addWidget(self._net_chart)
        layout.addWidget(card)

    def _build_gpu(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Видеокарта")
        self._gpu_empty = QLabel("Данные о видеокарте пока не получены", card)
        self._gpu_empty.setObjectName("Small")
        self._gpu_empty.setWordWrap(True)
        box.addWidget(self._gpu_empty)
        self._gpu_host = QWidget(card)
        self._gpu_host.setObjectName("Transparent")
        gpu_layout = QVBoxLayout(self._gpu_host)
        gpu_layout.setContentsMargins(0, 0, 0, 0)
        gpu_layout.setSpacing(6)
        self._gpu_name_label = QLabel("", self._gpu_host)
        self._gpu_name_label.setStyleSheet("font-weight: 600;")
        gpu_layout.addWidget(self._gpu_name_label)
        self._gpu_rows: dict[str, QLabel] = {}
        for key, title in (
            ("temp", "Температура"),
            ("utilization", "Нагрузка GPU"),
            ("memory", "Видеопамять"),
            ("clock", "Частота ядра"),
        ):
            row_widget = QWidget(self._gpu_host)
            row_widget.setObjectName("Transparent")
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            name = QLabel(title, row_widget)
            name.setObjectName("Small")
            row.addWidget(name, 1)
            value = QLabel("—", row_widget)
            value.setStyleSheet("font-weight: 600;")
            row.addWidget(value)
            gpu_layout.addWidget(row_widget)
            self._gpu_rows[key] = value
        self._gpu_host.setVisible(False)
        box.addWidget(self._gpu_host)
        layout.addWidget(card)

    def _build_processes(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Процессы")
        hint = QLabel("Самые нагруженные процессы: загрузка процессора и потребление памяти.", card)
        hint.setObjectName("Small")
        hint.setWordWrap(True)
        box.addWidget(hint)
        self._proc_empty = QLabel("Данные о процессах пока не получены", card)
        self._proc_empty.setObjectName("Small")
        box.addWidget(self._proc_empty)
        self._proc_host = QWidget(card)
        self._proc_host.setObjectName("Transparent")
        columns = QHBoxLayout(self._proc_host)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(22)
        self._proc_cpu_layout = QVBoxLayout()
        self._proc_cpu_layout.setSpacing(6)
        self._proc_mem_layout = QVBoxLayout()
        self._proc_mem_layout.setSpacing(6)
        columns.addLayout(self._proc_cpu_layout, 1)
        columns.addLayout(self._proc_mem_layout, 1)
        box.addWidget(self._proc_host)
        layout.addWidget(card)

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
        for timer in (self._timer, self._temps_timer, self._gpu_timer, self._procs_timer):
            if not timer.isActive():
                timer.start()
        self._request_temperatures()
        self._request_gpu()
        self._request_processes()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        for timer in (self._timer, self._temps_timer, self._gpu_timer, self._procs_timer):
            timer.stop()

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

    def _request_gpu(self) -> None:
        if self._gpu_loading:
            return

        def worker() -> None:
            try:
                info = read_gpu_info()
            except Exception:
                info = None
            self._gpu_bridge.ready.emit(info)

        self._gpu_loading = True
        threading.Thread(target=worker, name="slotar-gpu", daemon=True).start()

    def _update_gpu(self, info: Any) -> None:
        self._gpu_loading = False
        self._gpu_info = info if isinstance(info, dict) else None
        self._render_gpu()

    def _render_gpu(self) -> None:
        info = self._gpu_info
        if not info:
            self._gpu_host.setVisible(False)
            self._gpu_empty.setText(
                "Видеокарта NVIDIA не найдена или nvidia-smi недоступен. "
                "Установите драйвер NVIDIA, чтобы видеть температуру, загрузку и частоту GPU."
            )
            self._gpu_empty.setVisible(True)
            self._card_gpu.set_value("—")
            self._card_gpu.set_sub("нет данных GPU")
            return
        self._gpu_empty.setVisible(False)
        self._gpu_host.setVisible(True)
        self._gpu_name_label.setText(str(info.get("name") or "GPU"))
        temp = float(info.get("temp") or 0.0)
        util = float(info.get("utilization") or 0.0)
        used = float(info.get("memory_used") or 0.0)
        total = float(info.get("memory_total") or 0.0)
        clock = float(info.get("clock") or 0.0)
        clock_max = float(info.get("clock_max") or 0.0)
        self._gpu_rows["temp"].setText(f"{temp:.0f} °C" if temp else "—")
        self._gpu_rows["utilization"].setText(f"{util:.0f}%")
        self._gpu_rows["memory"].setText(
            f"{format_bytes(used)} из {format_bytes(total)}" if total else format_bytes(used)
        )
        clock_text = f"{clock:.0f} МГц"
        if clock_max:
            clock_text += f" из {clock_max:.0f} МГц"
        self._gpu_rows["clock"].setText(clock_text)
        self._card_gpu.set_value(f"{util:.0f}%")
        self._card_gpu.set_sub(f"{temp:.0f} °C · {format_bytes(used)}" if temp else format_bytes(used))

    def _request_processes(self) -> None:
        if self._procs_loading:
            return

        def worker() -> None:
            try:
                rows = read_top_processes(12)
            except Exception:
                rows = []
            self._procs_bridge.ready.emit(rows)

        self._procs_loading = True
        threading.Thread(target=worker, name="slotar-processes", daemon=True).start()

    def _update_processes(self, rows: Any) -> None:
        self._procs_loading = False
        self._processes = [row for row in (rows or []) if isinstance(row, dict)]
        self._render_processes()

    @staticmethod
    def _clear_layout(layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _render_processes(self) -> None:
        self._clear_layout(self._proc_cpu_layout)
        self._clear_layout(self._proc_mem_layout)
        if not self._processes:
            self._proc_host.setVisible(False)
            self._proc_empty.setVisible(True)
            return
        self._proc_empty.setVisible(False)
        self._proc_host.setVisible(True)
        for layout, title, key, formatter in (
            (self._proc_cpu_layout, "Больше всего грузят CPU", "cpu", lambda row: f"{float(row.get('cpu') or 0.0):.1f}%"),
            (self._proc_mem_layout, "Больше всего занимают памяти", "memory", lambda row: format_bytes(float(row.get("memory") or 0.0))),
        ):
            heading = QLabel(title, self._proc_host)
            heading.setObjectName("Small")
            layout.addWidget(heading)
            ordered = sorted(
                self._processes,
                key=lambda row: (-float(row.get(key) or 0.0), str(row.get("name") or "").lower()),
            )[:5]
            for row in ordered:
                line = QWidget(self._proc_host)
                line.setObjectName("Transparent")
                line_layout = QHBoxLayout(line)
                line_layout.setContentsMargins(0, 0, 0, 0)
                line_layout.setSpacing(8)
                name = QLabel(str(row.get("name") or "Процесс"), line)
                name.setStyleSheet("font-weight: 600;")
                name.setToolTip(f"PID {row.get('pid')}")
                line_layout.addWidget(name, 1)
                value = QLabel(formatter(row), line)
                value.setObjectName("Small")
                line_layout.addWidget(value)
                layout.addWidget(line)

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
        net_down = float(snapshot.get("net_recv") or 0.0)
        net_up = float(snapshot.get("net_sent") or 0.0)
        self._card_cpu.set_value(f"{cpu_total:.0f}%")
        self._card_cpu.set_sub(f"{cpu_count} логических ядер")
        self._card_ram.set_value(f"{ram_percent:.0f}%")
        self._card_ram.set_sub(f"{format_bytes(ram_used)} из {format_bytes(ram_total)}")
        self._card_uptime.set_value(format_uptime(uptime, compact=True))
        self._card_uptime.set_sub("с момента включения")
        self._card_processes.set_value(str(int(snapshot.get("process_count") or 0)))
        self._card_processes.set_sub("активных процессов")
        self._card_net.set_value(f"↓ {format_speed(net_down)}")
        self._card_net.set_sub(f"↑ {format_speed(net_up)}")

        for history, value in (
            (self._history_cpu, cpu_total),
            (self._history_ram, ram_percent),
            (self._history_down, net_down),
            (self._history_up, net_up),
        ):
            history.append(float(value))
            if len(history) > HISTORY_POINTS:
                del history[: len(history) - HISTORY_POINTS]

        colors = resolve_colors(self._theme or {})
        self._load_chart.set_series(
            [
                (self._history_cpu, colors.get("accent", "#ff3b6b")),
                (self._history_ram, colors.get("warning", "#f5c84b")),
            ],
            maximum=100.0,
        )
        self._net_chart.set_series(
            [
                (self._history_down, colors.get("success", "#3ddc97")),
                (self._history_up, colors.get("accent_2", "#ff8a3d")),
            ]
        )
        self._legend_cpu.setText(f"CPU {cpu_total:.0f}%")
        self._legend_ram.setText(f"Память {ram_percent:.0f}%")
        self._net_down_label.setText(f"↓ {format_speed(net_down)}")
        self._net_up_label.setText(f"↑ {format_speed(net_up)}")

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
        for attr in (
            "_card_cpu",
            "_card_ram",
            "_card_gpu",
            "_card_net",
            "_card_uptime",
            "_card_processes",
        ):
            card = getattr(self, attr, None)
            if card is not None and self._theme:
                try:
                    card.apply_theme(self._theme)
                except Exception:
                    pass
        for chart in (getattr(self, "_load_chart", None), getattr(self, "_net_chart", None)):
            if chart is not None and self._theme:
                try:
                    chart.apply_theme(self._theme)
                except Exception:
                    pass
