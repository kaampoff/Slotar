"""Пути приложения.

Все пользовательские данные (конфиг, темы, кэш, логи, загрузки) лежат в
%APPDATA%\\Slotar. Переменная окружения SLOTAR_DATA_DIR позволяет подменить
папку данных - это удобно для тестов и Portable-запуска.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from core.version import APP_NAME


def _roaming_appdata() -> Path:
    raw = os.getenv("APPDATA")
    if raw:
        return Path(raw)
    return Path.home() / "AppData" / "Roaming"


def data_dir() -> Path:
    override = os.getenv("SLOTAR_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return _roaming_appdata() / APP_NAME


def config_file() -> Path:
    return data_dir() / "config.json"


def themes_dir() -> Path:
    return data_dir() / "themes"


def cache_dir() -> Path:
    return data_dir() / "cache"


def logs_dir() -> Path:
    return data_dir() / "logs"


def updates_dir() -> Path:
    return data_dir() / "updates"


def runtime_file() -> Path:
    return data_dir() / "runtime.json"


def resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(getattr(sys, "_MEIPASS")) / "resources"
        if candidate.exists():
            return candidate
        return Path(sys.executable).resolve().parent / "resources"
    return Path(__file__).resolve().parents[1] / "resources"


def resource(name: str) -> Path:
    return resource_dir() / name


def ensure_dirs() -> None:
    for path in (data_dir(), themes_dir(), cache_dir(), logs_dir(), updates_dir()):
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
