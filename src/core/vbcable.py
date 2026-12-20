"""Локальная установка VB-Audio Virtual Cable из встроенной папки native/vbcable."""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def vbcable_dir() -> Path | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "native" / "vbcable")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend(
            [
                exe_dir / "native" / "vbcable",
                exe_dir / "_internal" / "native" / "vbcable",
            ]
        )
    candidates.append(Path(__file__).resolve().parents[2] / "native" / "vbcable")
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    return None


def vbcable_setup_path() -> Path | None:
    folder = vbcable_dir()
    if folder is None:
        return None
    for name in ("VBCABLE_Setup_x64.exe", "VBCABLE_Setup.exe"):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def _cable_present() -> bool:
    try:
        from audio.audio_devices import cable_input_present

        return bool(cable_input_present())
    except Exception:
        return False


def install_vbcable(*, timeout: float = 180.0, logger: Any = None) -> bool:
    setup = vbcable_setup_path()
    if setup is None:
        if logger is not None:
            try:
                logger.error("Установщик VB-Cable не найден в native/vbcable")
            except Exception:
                pass
        return False
    if logger is not None:
        try:
            logger.info("Тихая установка VB-Cable: %s -i -h", setup)
        except Exception:
            pass
    try:
        result = subprocess.run(
            [str(setup), "-i", "-h"],
            cwd=str(setup.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        returncode = int(getattr(result, "returncode", 0) or 0)
        if logger is not None:
            try:
                logger.info("Установщик VB-Cable завершён с кодом %s", returncode)
            except Exception:
                pass
        if returncode == 0:
            time.sleep(1.0)
            return True
    except Exception as exc:
        if logger is not None:
            try:
                logger.error("Не удалось установить VB-Cable: %s", exc)
            except Exception:
                pass
    return False


def ensure_vbcable(*, install: bool = True, logger: Any = None) -> bool:
    if _cable_present():
        return True
    if not install:
        return False
    install_vbcable(logger=logger)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if _cable_present():
            return True
        time.sleep(0.5)
    return _cable_present()
