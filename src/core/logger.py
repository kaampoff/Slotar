"""Простое логирование в %APPDATA%\\Slotar\\logs\\slotar.log."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from core.paths import ensure_dirs, logs_dir


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    ensure_dirs()
    logger = logging.getLogger("slotar")
    if logger.handlers:
        return logger
    logger.setLevel(level)
    try:
        handler = RotatingFileHandler(
            logs_dir() / "slotar.log",
            maxBytes=1_500_000,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(handler)
    except OSError:
        pass
    return logger


def get_logger(name: str = "slotar") -> logging.Logger:
    return logging.getLogger(name if name.startswith("slotar") else f"slotar.{name}")
