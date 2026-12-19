"""Стили плиток: обычные, прозрачные и blur-стекло."""
from __future__ import annotations

from typing import Any

from PySide6.QtGui import QColor

from core.themes import alpha_color, mix, resolve_colors


def tile_stylesheet(theme: dict[str, Any], style: str = "solid", opacity: int = 100) -> str:
    c = resolve_colors(theme or {})
    style = style if style in ("solid", "glass", "blur") else "solid"
    try:
        op = max(20, min(100, int(opacity))) / 100.0
    except (TypeError, ValueError):
        op = 1.0
    radius = max(8, int((theme or {}).get("radius") or 18))

    def rgba(color_hex: str, alpha: float) -> str:
        col = QColor(color_hex)
        return f"rgba({col.red()}, {col.green()}, {col.blue()}, {max(0, min(255, int(alpha)))})"

    base_alpha = 255.0 * op
    if style == "glass":
        bg_alpha = base_alpha * 0.72
        border = alpha_color(c["border"], 165)
    elif style == "blur":
        bg_alpha = base_alpha * 0.52
        border = alpha_color(mix(c["border"], c["text"], 0.18), 140)
    else:
        bg_alpha = base_alpha
        border = c["border"]
    hover = mix(c["panel_alt"], c["accent"], 0.10)
    hover_alpha = min(255.0, bg_alpha + 26.0)
    running_border = alpha_color(c["accent"], 150)
    busy_border = alpha_color(c["warning"], 150)
    missing_bg = alpha_color(c["warning"], 22)
    missing_border = alpha_color(c["warning"], 130)

    parts = [
        f"QFrame#AppTile {{ background-color: {rgba(c['panel'], bg_alpha)}; "
        f"border: 1px solid {border}; border-radius: {radius}px; }}",
        f"QFrame#AppTile:hover {{ background-color: {rgba(hover, hover_alpha)}; border-color: {c['border_strong']}; }}",
        f"QFrame#AppTile[state=\"running\"] {{ border-color: {running_border}; }}",
        f"QFrame#AppTile[state=\"busy\"] {{ border-color: {busy_border}; }}",
        f"QFrame#AppTile[state=\"missing\"] {{ border-color: {missing_border}; background-color: {missing_bg}; }}",
    ]
    return "\n".join(parts)
