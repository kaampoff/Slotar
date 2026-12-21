"""Анимированные фоны, снег, гирлянда и плавные переходы (включаются в настройках)."""
from __future__ import annotations

import math
import random
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QWidget

from core.themes import resolve_colors

BACKGROUND_PRESETS: list[tuple[str, str]] = [
    ("static", "Статичный (без анимации)"),
    ("bubbles", "Пузырьки"),
    ("stars", "Звёзды"),
    ("dust", "Пыль"),
    ("rain", "Дождь"),
    ("comets", "Кометы"),
    ("matrix", "Матрица"),
    ("aurora", "Аврора"),
    ("waves", "Волны"),
    ("grid", "Сетка"),
    ("geometry", "Геометрия"),
    ("fireflies", "Светлячки"),
    ("leaves", "Листья"),
    ("orbit", "Орбиты"),
    ("particles", "Частицы"),
    ("nebula", "Туманность"),
    ("laser", "Лазеры"),
    ("diagonal", "Диагонали"),
    ("confetti", "Конфетти"),
    ("pulse", "Пульс"),
    ("bokeh", "Боке"),
    ("constellation", "Созвездия"),
    ("glitch", "Глитч"),
    ("ripples", "Круги на воде"),
    ("snowfield", "Ледяные искры"),
    ("petals", "Лепестки"),
    ("embers", "Угольки"),
    ("ribbons", "Ленты"),
    ("hexagons", "Гексагоны"),
    ("spiral", "Спираль"),
    ("rays", "Лучи"),
    ("mosaic", "Мозаика"),
    ("topography", "Топография"),
    ("blobs", "Цветные пятна"),
    ("meteor_shower", "Метеорный поток"),
]
PRESET_IDS = {pid for pid, _ in BACKGROUND_PRESETS}


def _color(value: str, alpha: int = 255) -> QColor:
    c = QColor(str(value or "#ff4d3d"))
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


class AnimatedBackground(QWidget):
    """Слой фоновой анимации за содержимым страниц."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._theme: dict[str, Any] = {}
        self._colors: dict[str, str] = resolve_colors({})
        self._preset = "static"
        self._intensity = 0.6
        self._speed = 1.0
        self._enabled = False
        self._window_visible = True
        self._elapsed = 0.0
        self._last_tick = time.perf_counter()
        self._seeds: list[tuple[float, ...]] = []
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.setTimerType(Qt.CoarseTimer)
        self._timer.timeout.connect(self._tick)
        self._build_seeds()

    def set_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self._colors = resolve_colors(self._theme)
        self.update()

    def apply_settings(self, enabled: bool, preset: str, intensity: int, speed: int = 100) -> None:
        self._enabled = bool(enabled)
        self._preset = preset if preset in PRESET_IDS else "static"
        self._intensity = max(0.0, min(1.0, float(intensity) / 100.0))
        try:
            self._speed = max(0.25, min(2.0, float(speed) / 100.0))
        except (TypeError, ValueError):
            self._speed = 1.0
        self._build_seeds()
        self._sync_timer()
        self.update()

    def set_window_visible(self, visible: bool) -> None:
        self._window_visible = bool(visible)
        self._last_tick = time.perf_counter()
        self._sync_timer()
        if visible:
            self.update()

    def _sync_timer(self) -> None:
        active = self._enabled and self._window_visible and self._preset != "static"
        if active and not self._timer.isActive():
            self._last_tick = time.perf_counter()
            self._timer.start()
        elif not active and self._timer.isActive():
            self._timer.stop()

    def _build_seeds(self) -> None:
        rng = random.Random(sum(ord(ch) for ch in self._preset) + 17)
        base_count = {
            "bubbles": 34,
            "stars": 80,
            "dust": 60,
            "rain": 90,
            "comets": 16,
            "matrix": 34,
            "aurora": 5,
            "waves": 5,
            "grid": 20,
            "geometry": 6,
            "fireflies": 26,
            "leaves": 26,
            "orbit": 22,
            "particles": 30,
            "nebula": 5,
            "laser": 12,
            "diagonal": 26,
            "confetti": 70,
            "pulse": 5,
            "bokeh": 20,
            "constellation": 32,
            "glitch": 28,
            "ripples": 4,
            "snowfield": 50,
            "petals": 34,
            "embers": 46,
            "ribbons": 6,
            "hexagons": 16,
            "spiral": 40,
            "rays": 8,
            "mosaic": 28,
            "topography": 6,
            "blobs": 8,
            "meteor_shower": 26,
        }.get(self._preset, 30)
        count = max(4, int(base_count * (0.45 + self._intensity * 0.95)))
        self._seeds = [
            (rng.random(), rng.random(), 0.4 + rng.random() * 0.9, rng.random() * 6.283, rng.random())
            for _ in range(count)
        ]

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.12, max(0.0, now - self._last_tick))
        self._last_tick = now
        if not (self._enabled and self._window_visible and self._preset != "static"):
            return
        self._elapsed += dt * (0.55 + self._intensity * 0.9) * self._speed
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._enabled or self._preset == "static" or not self._seeds:
            return
        w, h = self.width(), self.height()
        if w <= 4 or h <= 4:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        draw = getattr(self, f"_draw_{self._preset}", None)
        try:
            if draw is not None:
                draw(p, w, h, self._elapsed)
        finally:
            p.end()

    # ---------- пресеты ----------
    @property
    def _accent(self) -> str:
        return self._colors.get("accent", "#ff4d3d")

    @property
    def _accent2(self) -> str:
        return self._colors.get("accent_2", self._accent)

    @property
    def _success(self) -> str:
        return self._colors.get("success", "#2ee6a6")

    @property
    def _warning(self) -> str:
        return self._colors.get("warning", "#ffd166")

    def _draw_bubbles(self, p: QPainter, w: float, h: float, t: float) -> None:
        p.setBrush(Qt.NoBrush)
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + math.sin(t * 0.5 + ph) * 0.035) % 1.0
            y = 1.0 - ((sy + t * 0.045 * sp) % 1.0)
            r = 4.0 + sz * 14.0
            alpha = int(35 + 45 * (0.5 + 0.5 * math.sin(t * 1.1 + ph)))
            p.setPen(QPen(_color(self._accent, alpha), 1.3))
            p.drawEllipse(QPointF(x * w, y * h), r, r)
            p.setPen(QPen(_color("#ffffff", alpha // 2), 1.0))
            p.drawArc(QRectF(x * w - r * 0.65, y * h - r * 0.65, r * 1.3, r * 1.3), 30 * 16, 70 * 16)

    def _draw_stars(self, p: QPainter, w: float, h: float, t: float) -> None:
        for sx, sy, sp, ph, sz in self._seeds:
            x, y = sx * w, sy * h
            pulse = 0.5 + 0.5 * math.sin(t * (0.8 + sp) + ph)
            alpha = int(55 + 155 * pulse)
            r = 0.9 + sz * 1.9
            p.setBrush(_color(self._warning if sz > 0.78 else "#ffffff", alpha))
            p.drawEllipse(QPointF(x, y), r, r)
            if sz > 0.9:
                p.setPen(QPen(_color("#ffffff", alpha // 3), 1))
                p.drawLine(QPointF(x - r * 3, y), QPointF(x + r * 3, y))
                p.drawLine(QPointF(x, y - r * 3), QPointF(x, y + r * 3))

    def _draw_dust(self, p: QPainter, w: float, h: float, t: float) -> None:
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + t * 0.012 * sp) % 1.0
            y = (sy + math.sin(t * 0.4 * sp + ph) * 0.035) % 1.0
            alpha = int(30 + 55 * sz)
            p.setBrush(_color(self._accent2, alpha))
            p.drawEllipse(QPointF(x * w, y * h), 0.8 + sz * 1.4, 0.8 + sz * 1.4)

    def _draw_rain(self, p: QPainter, w: float, h: float, t: float) -> None:
        p.setPen(QPen(_color(self._accent2, 75), 1.2))
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + t * 0.015 * sp) % 1.0
            y = (sy + t * 0.42 * (0.55 + sp)) % 1.0
            length = 10 + sz * 18
            p.drawLine(QPointF(x * w, y * h), QPointF(x * w - length * 0.25, y * h + length))

    def _draw_comets(self, p: QPainter, w: float, h: float, t: float) -> None:
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + t * 0.09 * (0.5 + sp)) % 1.15 - 0.08
            y = (sy + t * 0.055 * (0.5 + sp)) % 1.15 - 0.08
            tail = 35 + sz * 55
            p.setPen(QPen(_color(self._accent, 90), 1.4))
            p.drawLine(QPointF(x * w, y * h), QPointF(x * w - tail, y * h - tail * 0.55))
            p.setPen(Qt.NoPen)
            p.setBrush(_color(self._warning, 190))
            p.drawEllipse(QPointF(x * w, y * h), 2.0 + sz * 1.4, 2.0 + sz * 1.4)

    def _draw_matrix(self, p: QPainter, w: float, h: float, t: float) -> None:
        cols = max(10, w / 64)
        step = w / cols
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            col = i % int(cols)
            x = (col + 0.5) * step
            y = ((sy + t * 0.09 * (0.6 + sp)) % 1.2 - 0.1) * h
            alpha = int(40 + 70 * sz)
            p.setPen(QPen(_color(self._success, alpha), 2.0))
            for k in range(6):
                yy = y - k * 12
                if -10 < yy < h + 10:
                    p.drawLine(QPointF(x, yy), QPointF(x, yy + 6))

    def _draw_aurora(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning, self._accent)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            path = QPainterPath()
            base_y = h * (0.2 + i * 0.13)
            path.moveTo(0, base_y)
            steps = 14
            for k in range(steps + 1):
                x = w * k / steps
                y = base_y + math.sin(k * 0.65 + t * 0.35 * sp + ph) * h * (0.06 + sz * 0.06)
                path.lineTo(x, y)
            path.lineTo(w, h)
            path.lineTo(0, h)
            path.closeSubpath()
            p.setBrush(_color(colors[i % len(colors)], 22 + int(sz * 15)))
            p.setPen(Qt.NoPen)
            p.drawPath(path)

    def _draw_waves(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning, self._accent)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            path = QPainterPath()
            base_y = h * (0.28 + i * 0.13)
            path.moveTo(0, base_y)
            steps = 24
            for k in range(steps + 1):
                x = w * k / steps
                y = base_y + math.sin(k * 0.55 + t * 0.6 * sp + ph) * (14 + sz * 16)
                path.lineTo(x, y)
            p.setPen(QPen(_color(colors[i % len(colors)], 60), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

    def _draw_grid(self, p: QPainter, w: float, h: float, t: float) -> None:
        p.setPen(QPen(_color(self._accent, 34), 1.0))
        horizon = h * 0.5
        cx = w / 2
        for i in range(-9, 10):
            p.drawLine(QPointF(cx + i * 34, horizon), QPointF(cx + i * w * 0.11, h + 10))
        for i in range(16):
            frac = ((i + (t * 0.18) % 1.0) / 16.0) ** 2.1
            y = horizon + frac * (h - horizon + 20)
            p.drawLine(QPointF(0, y), QPointF(w, y))

    def _draw_geometry(self, p: QPainter, w: float, h: float, t: float) -> None:
        p.setBrush(Qt.NoBrush)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            cx = sx * w
            cy = sy * h
            radius = 45 + sz * 95
            sides = 3 + i % 4
            angle = t * 0.25 * sp + ph
            p.save()
            p.translate(cx, cy)
            p.rotate(math.degrees(angle))
            p.setPen(QPen(_color(self._accent if i % 2 == 0 else self._accent2, 42), 1.3))
            path = QPainterPath()
            for k in range(sides):
                a = 2 * math.pi * k / sides
                point = QPointF(math.cos(a) * radius, math.sin(a) * radius)
                if k == 0:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
            path.closeSubpath()
            p.drawPath(path)
            p.restore()

    def _draw_fireflies(self, p: QPainter, w: float, h: float, t: float) -> None:
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + math.sin(t * 0.25 * sp + ph) * 0.16) % 1.0
            y = (sy + math.cos(t * 0.2 * sp + ph * 1.3) * 0.13) % 1.0
            pulse = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(t * 1.6 * sp + ph))
            c = self._warning if sz > 0.45 else self._success
            p.setPen(Qt.NoPen)
            p.setBrush(_color(c, int(25 * pulse)))
            p.drawEllipse(QPointF(x * w, y * h), 9 + sz * 7, 9 + sz * 7)
            p.setBrush(_color(c, int(170 * pulse)))
            p.drawEllipse(QPointF(x * w, y * h), 1.4 + sz * 1.2, 1.4 + sz * 1.2)

    def _draw_leaves(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._warning, self._accent, self._success, self._accent2)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            x = (sx + math.sin(t * 0.6 * sp + ph) * 0.09) % 1.0
            y = (sy + t * 0.035 * (0.6 + sp)) % 1.0
            p.save()
            p.translate(x * w, y * h)
            p.rotate(math.degrees(t * 0.8 * sp + ph))
            p.setPen(Qt.NoPen)
            p.setBrush(_color(colors[i % len(colors)], 75))
            p.drawEllipse(QRectF(-5 - sz * 4, -2.2, 10 + sz * 8, 4.4))
            p.restore()

    def _draw_orbit(self, p: QPainter, w: float, h: float, t: float) -> None:
        cx, cy = w * 0.5, h * 0.5
        p.setBrush(Qt.NoBrush)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            rx = 90 + (i % 5) * 78 + sz * 30
            ry = rx * (0.34 + sz * 0.12)
            p.setPen(QPen(_color(self._accent2, 26), 1.0))
            p.drawEllipse(QPointF(cx, cy), rx, ry)
            angle = t * 0.45 * sp + ph
            px = cx + math.cos(angle) * rx
            py = cy + math.sin(angle) * ry
            p.setPen(Qt.NoPen)
            p.setBrush(_color(self._accent if i % 2 == 0 else self._success, 140))
            p.drawEllipse(QPointF(px, py), 2.0 + sz * 1.8, 2.0 + sz * 1.8)

    def _draw_particles(self, p: QPainter, w: float, h: float, t: float) -> None:
        points: list[QPointF] = []
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + math.sin(t * 0.18 * sp + ph) * 0.06) * w
            y = (sy + math.cos(t * 0.15 * sp + ph) * 0.06) * h
            points.append(QPointF(x, y))
        p.setPen(QPen(_color(self._accent2, 24), 1.0))
        for i in range(len(points)):
            for j in range(i + 1, len(points)):
                if (points[i].x() - points[j].x()) ** 2 + (points[i].y() - points[j].y()) ** 2 < 130 * 130:
                    p.drawLine(points[i], points[j])
        p.setPen(Qt.NoPen)
        for i, point in enumerate(points):
            p.setBrush(_color(self._accent if i % 3 == 0 else self._accent2, 120))
            p.drawEllipse(point, 2.2, 2.2)

    def _draw_nebula(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning, self._accent)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            cx = (sx + math.sin(t * 0.12 * sp + ph) * 0.09) * w
            cy = (sy + math.cos(t * 0.1 * sp + ph) * 0.08) * h
            radius = (160 + sz * 190) * (1.0 + 0.08 * math.sin(t * 0.5 + ph))
            gradient = QRadialGradient(QPointF(cx, cy), radius)
            color = QColor(colors[i % len(colors)])
            inner = QColor(color)
            inner.setAlpha(34)
            outer = QColor(color)
            outer.setAlpha(0)
            gradient.setColorAt(0.0, inner)
            gradient.setColorAt(1.0, outer)
            p.setPen(Qt.NoPen)
            p.setBrush(gradient)
            p.drawEllipse(QPointF(cx, cy), radius, radius)

    def _draw_laser(self, p: QPainter, w: float, h: float, t: float) -> None:
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + t * 0.08 * sp) % 1.0 * w
            color = self._accent if sz > 0.5 else self._accent2
            p.setPen(QPen(_color(color, 22), 5.0))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
            p.setPen(QPen(_color(color, 95), 1.0))
            p.drawLine(QPointF(x, 0), QPointF(x, h))

    def _draw_diagonal(self, p: QPainter, w: float, h: float, t: float) -> None:
        spacing = 58
        offset = (t * 24) % spacing
        p.setPen(QPen(_color(self._accent2, 24), 1.0))
        x = -h - spacing + offset
        while x < w + h:
            p.drawLine(QPointF(x, 0), QPointF(x + h * 0.65, h))
            x += spacing

    def _draw_confetti(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning, "#ffffff")
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            x = (sx + math.sin(t * 0.5 * sp + ph) * 0.035) % 1.0
            y = (sy + t * 0.055 * (0.6 + sp)) % 1.0
            p.save()
            p.translate(x * w, y * h)
            p.rotate(math.degrees(t * 1.7 * sp + ph))
            p.setPen(Qt.NoPen)
            p.setBrush(_color(colors[i % len(colors)], 135))
            p.drawRect(QRectF(-1.5 - sz * 2, -1.0, 3 + sz * 4, 2 + sz * 2))
            p.restore()

    def _draw_pulse(self, p: QPainter, w: float, h: float, t: float) -> None:
        cx, cy = w * 0.5, h * 0.5
        max_r = math.hypot(w, h) * 0.62
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            phase = (t * 0.11 * sp + i / max(1, len(self._seeds))) % 1.0
            radius = phase * max_r
            alpha = int((1.0 - phase) * 50)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(_color(self._accent, alpha), 1.6))
            p.drawEllipse(QPointF(cx, cy), radius, radius)

    def _draw_bokeh(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            x = (sx + math.sin(t * 0.12 * sp + ph) * 0.05) % 1.0
            y = (sy + math.cos(t * 0.1 * sp + ph) * 0.05) % 1.0
            radius = 22 + sz * 62
            color = _color(colors[i % len(colors)], 16 if i % 3 else 26)
            p.setBrush(color)
            p.setPen(QPen(_color(colors[i % len(colors)], 28), 1.0) if sz > 0.72 else Qt.NoPen)
            p.drawEllipse(QPointF(x * w, y * h), radius, radius)

    def _draw_constellation(self, p: QPainter, w: float, h: float, t: float) -> None:
        points: list[QPointF] = []
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + math.sin(t * 0.07 * sp + ph) * 0.03) * w
            y = (sy + math.cos(t * 0.06 * sp + ph) * 0.03) * h
            points.append(QPointF(x, y))
        p.setPen(QPen(_color(self._accent2, 34), 1.0))
        for i in range(len(points) - 1):
            if i % 2 == 0:
                p.drawLine(points[i], points[i + 1])
        p.setPen(Qt.NoPen)
        for i, point in enumerate(points):
            p.setBrush(_color("#ffffff", 90 + int(100 * (0.5 + 0.5 * math.sin(t + i)))))
            p.drawEllipse(point, 1.4, 1.4)

    def _draw_glitch(self, p: QPainter, w: float, h: float, t: float) -> None:
        frame = int(t * 6.0)
        rng = random.Random(frame * 7919 + 13)
        for i in range(int(8 + self._intensity * 16)):
            y = rng.random() * h
            x = rng.random() * w
            width = (20 + rng.random() * 140) * (0.7 + self._intensity * 0.5)
            color = self._accent if i % 3 else self._accent2
            p.setPen(Qt.NoPen)
            p.setBrush(_color(color, rng.randint(20, 65)))
            p.drawRect(QRectF(x, y, width, rng.choice((1, 1, 2))))

    def _draw_ripples(self, p: QPainter, w: float, h: float, t: float) -> None:
        p.setBrush(Qt.NoBrush)
        for sx, sy, sp, ph, sz in self._seeds:
            cx, cy = sx * w, sy * h
            for ring in range(4):
                phase = (t * 0.22 * sp + ring / 4.0 + ph) % 1.0
                radius = 18 + phase * (120 + sz * 120)
                alpha = int((1.0 - phase) * 55)
                p.setPen(QPen(_color(self._accent2 if ring % 2 else self._accent, alpha), 1.3))
                p.drawEllipse(QPointF(cx, cy), radius, radius * 0.72)

    def _draw_snowfield(self, p: QPainter, w: float, h: float, t: float) -> None:
        for sx, sy, sp, ph, sz in self._seeds:
            x = (sx + math.sin(t * 0.35 * sp + ph) * 0.025) % 1.0
            y = (sy + t * 0.025 * (0.5 + sp)) % 1.0
            pulse = 0.5 + 0.5 * math.sin(t * 1.4 * sp + ph)
            alpha = int(40 + 130 * pulse)
            p.setBrush(_color("#dcecff" if sz > 0.35 else self._accent2, alpha))
            p.drawEllipse(QPointF(x * w, y * h), 0.9 + sz * 1.6, 0.9 + sz * 1.6)

    def _draw_petals(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._warning, self._success)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            x = (sx + math.sin(t * 0.45 * sp + ph) * 0.045) % 1.0
            y = (sy + t * 0.045 * (0.45 + sp)) % 1.0
            p.save()
            p.translate(x * w, y * h)
            p.rotate(math.degrees(t * 0.8 * sp + ph))
            p.setPen(Qt.NoPen)
            p.setBrush(_color(colors[i % len(colors)], int(40 + 70 * sz)))
            rx, ry = 3.0 + sz * 4.5, 1.8 + sz * 2.6
            p.drawEllipse(QPointF(-rx * 0.7, 0), rx, ry)
            p.setBrush(_color("#ffffff", 30))
            p.drawEllipse(QPointF(-rx * 0.9, -ry * 0.25), rx * 0.45, ry * 0.45)
            p.restore()

    def _draw_embers(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._warning, self._accent2)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            x = (sx + math.sin(t * 0.6 * sp + ph) * 0.03) % 1.0
            y = 1.0 - ((sy + t * 0.085 * (0.45 + sp)) % 1.0)
            fade = max(0.0, min(1.0, (1.0 - y) * 1.25))
            alpha = int((30 + 150 * sz) * fade)
            if alpha <= 2:
                continue
            color = colors[i % len(colors)]
            r = 1.1 + sz * 2.1
            p.setPen(Qt.NoPen)
            p.setBrush(_color(color, alpha // 3))
            p.drawEllipse(QPointF(x * w, y * h), r * 2.4, r * 2.4)
            p.setBrush(_color(color, alpha))
            p.drawEllipse(QPointF(x * w, y * h), r, r)

    def _draw_ribbons(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            path = QPainterPath()
            base_y = h * (0.14 + i * 0.1 + sy * 0.06)
            path.moveTo(0, base_y)
            steps = 28
            for k in range(steps + 1):
                x = w * k / steps
                y = base_y + math.sin(k * 0.42 + t * 0.5 * sp + ph) * (22 + sz * 34)
                y += math.sin(k * 0.9 - t * 0.3 * sp) * (6 + sz * 10)
                path.lineTo(x, y)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(_color(colors[i % len(colors)], int(34 + 50 * sz)), 1.4 + sz * 2.2))
            p.drawPath(path)

    def _draw_hexagons(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            cx = (sx + math.sin(t * 0.18 * sp + ph) * 0.04) * w
            cy = (sy + math.cos(t * 0.14 * sp + ph) * 0.04) * h
            radius = 14 + sz * 46
            angle = t * 0.22 * sp + ph
            polygon = QPolygonF(
                [
                    QPointF(
                        cx + math.cos(angle + k * math.pi / 3) * radius,
                        cy + math.sin(angle + k * math.pi / 3) * radius,
                    )
                    for k in range(6)
                ]
            )
            color = colors[i % len(colors)]
            p.setBrush(_color(color, 10 + int(sz * 12)))
            p.setPen(QPen(_color(color, 55), 1.3))
            p.drawPolygon(polygon)

    def _draw_spiral(self, p: QPainter, w: float, h: float, t: float) -> None:
        cx, cy = w * 0.5, h * 0.5
        colors = (self._accent, self._accent2, self._warning)
        p.setPen(Qt.NoPen)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            frac = (i + 1) / max(2, len(self._seeds))
            angle = frac * 13.0 + t * (0.35 + sp * 0.25) + ph * 0.15
            radius = (frac ** 0.85) * min(w, h) * (0.18 + sz * 0.32)
            x = cx + math.cos(angle) * radius
            y = cy + math.sin(angle) * radius * 0.78
            alpha = int(35 + 130 * (0.5 + 0.5 * math.sin(t * 1.5 + ph + frac * 6)))
            p.setBrush(_color(colors[int(frac * 3) % len(colors)], alpha))
            p.drawEllipse(QPointF(x, y), 1.1 + sz * 2.2, 1.1 + sz * 2.2)

    def _draw_rays(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._warning, self._success)
        origins = ((-0.1 * w, -0.1 * h), (1.1 * w, -0.1 * h), (-0.1 * w, 1.1 * h), (1.1 * w, 1.1 * h))
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            ox, oy = origins[i % len(origins)]
            angle = math.atan2(h * 0.5 - oy, w * 0.5 - ox) + math.sin(t * 0.12 * sp + ph) * 0.55 + (sx - 0.5) * 0.7
            length = max(w, h) * 1.25
            spread = 0.025 + sz * 0.055
            tip = QPointF(ox + math.cos(angle) * length, oy + math.sin(angle) * length)
            left = QPointF(ox + math.cos(angle - spread) * length, oy + math.sin(angle - spread) * length)
            right = QPointF(ox + math.cos(angle + spread) * length, oy + math.sin(angle + spread) * length)
            alpha = int(8 + 16 * (0.5 + 0.5 * math.sin(t * 0.4 * sp + ph)))
            p.setPen(Qt.NoPen)
            p.setBrush(_color(colors[i % len(colors)], alpha))
            p.drawPolygon(QPolygonF([QPointF(ox, oy), left, tip, right]))

    def _draw_mosaic(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            cx = (sx + math.sin(t * 0.22 * sp + ph) * 0.03) * w
            cy = (sy + math.cos(t * 0.18 * sp + ph) * 0.03) * h
            size = 18 + sz * 34
            p.save()
            p.translate(cx, cy)
            p.rotate(math.degrees(t * 0.15 * sp + ph))
            color = colors[i % len(colors)]
            p.setPen(QPen(_color(color, 42), 1.0))
            p.setBrush(_color(color, 12 + int(sz * 16)))
            p.drawRoundedRect(QRectF(-size / 2, -size / 2, size, size), 4, 4)
            p.restore()

    def _draw_topography(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning)
        p.setBrush(Qt.NoBrush)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            cx, cy = sx * w, sy * h
            color = colors[i % len(colors)]
            for ring in range(5):
                base_r = 34 + ring * 32 + sz * 22
                path = QPainterPath()
                steps = 36
                for k in range(steps + 1):
                    angle = k / steps * math.pi * 2
                    ripple = 1.0 + 0.11 * math.sin(angle * 3 + t * 0.28 * sp + ph) + 0.06 * math.sin(angle * 5 - t * 0.2)
                    r = base_r * ripple
                    x = cx + math.cos(angle) * r
                    y = cy + math.sin(angle) * r * 0.82
                    if k == 0:
                        path.moveTo(x, y)
                    else:
                        path.lineTo(x, y)
                alpha = int((48 - ring * 6) * (0.55 + 0.45 * math.sin(t * 0.3 + ph + ring)))
                p.setPen(QPen(_color(color, max(8, alpha)), 1.1))
                p.drawPath(path)

    def _draw_blobs(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._success, self._warning)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            cx = (sx + math.sin(t * 0.16 * sp + ph) * 0.12) * w
            cy = (sy + math.cos(t * 0.13 * sp + ph) * 0.12) * h
            radius = (0.16 + sz * 0.24) * min(w, h)
            color = _color(colors[i % len(colors)], 24 + int(sz * 22))
            gradient = QRadialGradient(QPointF(cx, cy), radius)
            gradient.setColorAt(0.0, color)
            transparent = QColor(color)
            transparent.setAlpha(0)
            gradient.setColorAt(1.0, transparent)
            p.setPen(Qt.NoPen)
            p.setBrush(gradient)
            p.drawEllipse(QPointF(cx, cy), radius, radius)

    def _draw_meteor_shower(self, p: QPainter, w: float, h: float, t: float) -> None:
        colors = (self._accent, self._accent2, self._warning)
        for i, (sx, sy, sp, ph, sz) in enumerate(self._seeds):
            x = (sx + t * 0.17 * (0.55 + sp)) % 1.25 - 0.15
            y = (sy + t * 0.12 * (0.55 + sp)) % 1.25 - 0.15
            tail = 28 + sz * 80
            color = colors[i % len(colors)]
            p.setPen(QPen(_color(color, 65), 1.1 + sz))
            p.drawLine(QPointF(x * w, y * h), QPointF(x * w - tail, y * h - tail * 0.5))
            p.setPen(Qt.NoPen)
            p.setBrush(_color("#ffffff", 190))
            p.drawEllipse(QPointF(x * w, y * h), 1.4 + sz * 1.2, 1.4 + sz * 1.2)


class EffectsOverlay(QWidget):
    """Верхний слой: снег по всему окну и гирлянда по верхнему краю."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._colors: dict[str, str] = resolve_colors({})
        self._enabled = False
        self._snow = False
        self._garland = False
        self._intensity = 0.6
        self._speed = 1.0
        self._window_visible = True
        self._elapsed = 0.0
        self._last_tick = time.perf_counter()
        self._flakes: list[tuple[float, ...]] = []
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.setTimerType(Qt.CoarseTimer)
        self._timer.timeout.connect(self._tick)
        self._build_flakes()

    def set_theme(self, theme: dict[str, Any]) -> None:
        self._colors = resolve_colors(dict(theme or {}))
        self.update()

    def apply_settings(self, enabled: bool, snow: bool, garland: bool, intensity: int, speed: int = 100) -> None:
        self._enabled = bool(enabled)
        self._snow = bool(snow)
        self._garland = bool(garland)
        self._intensity = max(0.0, min(1.0, float(intensity) / 100.0))
        try:
            self._speed = max(0.25, min(2.0, float(speed) / 100.0))
        except (TypeError, ValueError):
            self._speed = 1.0
        self._build_flakes()
        self._sync_timer()
        self.update()

    def set_window_visible(self, visible: bool) -> None:
        self._window_visible = bool(visible)
        self._last_tick = time.perf_counter()
        self._sync_timer()
        if visible:
            self.update()

    def _sync_timer(self) -> None:
        active = self._enabled and self._window_visible and (self._snow or self._garland)
        if active and not self._timer.isActive():
            self._last_tick = time.perf_counter()
            self._timer.start()
        elif not active and self._timer.isActive():
            self._timer.stop()

    def _build_flakes(self) -> None:
        rng = random.Random(4242)
        count = max(10, int(65 * (0.45 + self._intensity * 0.95)))
        self._flakes = [
            (rng.random(), rng.random(), 0.35 + rng.random() * 0.75, rng.random() * 6.283, 1.2 + rng.random() * 2.8)
            for _ in range(count)
        ]

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.12, max(0.0, now - self._last_tick))
        self._last_tick = now
        if not (self._enabled and self._window_visible and (self._snow or self._garland)):
            return
        self._elapsed += dt * (0.65 + self._intensity * 0.7) * self._speed
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._enabled:
            return
        w, h = self.width(), self.height()
        if w <= 4 or h <= 4:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            if self._snow:
                self._paint_snow(p, w, h, self._elapsed)
            if self._garland:
                self._paint_garland(p, w, self._elapsed)
        finally:
            p.end()

    def _paint_snow(self, p: QPainter, w: float, h: float, t: float) -> None:
        p.setPen(Qt.NoPen)
        for sx, sy, sp, ph, sz in self._flakes:
            y = (sy + t * 0.06 * sp) % 1.0
            x = (sx + math.sin(t * 0.7 + ph) * 0.02 + t * 0.004 * math.sin(ph)) % 1.0
            alpha = int(120 + 80 * (0.5 + 0.5 * math.sin(t * 1.3 + ph)))
            p.setBrush(QColor(235, 244, 255, min(255, alpha)))
            p.drawEllipse(QPointF(x * w, y * h), sz, sz)

    def _paint_garland(self, p: QPainter, w: float, t: float) -> None:
        colors = [
            self._colors.get("accent", "#ff4d3d"),
            self._colors.get("warning", "#ffd166"),
            self._colors.get("success", "#2ee6a6"),
            self._colors.get("accent_2", "#4da3ff"),
        ]
        count = max(10, min(36, int(w / 46)))
        step = w / (count - 1) if count > 1 else w
        base_y = 4.0
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_color(self._colors.get("border_strong", "#5a6070"), 170), 1.2))
        path = QPainterPath()
        path.moveTo(0, base_y)
        for i in range(count):
            x = i * step
            sag = 6.0 * abs(math.sin(math.pi * i / 6.0))
            y = base_y + sag
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        for i in range(count):
            x = i * step
            sag = 6.0 * abs(math.sin(math.pi * i / 6.0))
            y = base_y + sag + 4.5
            color_hex = colors[i % len(colors)]
            glow = 0.5 + 0.5 * math.sin(t * 2.2 + i * 0.7)
            p.setBrush(_color(color_hex, int(30 + 50 * glow)))
            p.drawEllipse(QPointF(x, y), 6.5, 6.5)
            p.setBrush(_color(color_hex, int(170 + 75 * glow)))
            p.drawEllipse(QPointF(x, y), 3.0, 3.2)
            p.setBrush(_color("#ffffff", int(90 + 100 * glow)))
            p.drawEllipse(QPointF(x - 0.9, y - 1.1), 0.9, 0.9)
