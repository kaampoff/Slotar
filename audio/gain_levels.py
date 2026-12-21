"""Лёгкие расчёты громкости саундпада без импорта numpy и аудиодвижка."""
from __future__ import annotations

import math

MIN_GAIN_DB = -48
MAX_GAIN_DB = 42
GAIN_DB_PRESETS = (-48, -42, -36, -30, -24, -18, -15, -12, -9, -6, -3, 0, 3, 6, 9, 12, 18, 24, 30, 36, 42)


def db_to_gain(db: float) -> float:
    """Переводит децибелы в линейный коэффициент усиления."""
    return float(10.0 ** (float(db) / 20.0))


def gain_to_db(gain: float) -> float:
    value = max(float(gain), 1e-6)
    return 20.0 * math.log10(value)


def percent_to_db(percent: float) -> int:
    """Переводит старую настройку 0..100% в целые децибелы."""
    value = max(0.0, float(percent))
    if value <= 0.0:
        return MIN_GAIN_DB
    db = gain_to_db(value / 100.0)
    return max(MIN_GAIN_DB, min(MAX_GAIN_DB, int(round(db))))


def clamp_db(db: float) -> int:
    return max(MIN_GAIN_DB, min(MAX_GAIN_DB, int(round(float(db)))))


def nearest_db_preset(db: float) -> int:
    """Подбирает ближайшее популярное значение громкости из списка пресетов."""
    value = float(db)
    return min(GAIN_DB_PRESETS, key=lambda item: (abs(item - value), abs(item)))


def format_db(db: float) -> str:
    value = clamp_db(db)
    if value > 0:
        return f"+{value} дБ"
    return f"{value} дБ"
