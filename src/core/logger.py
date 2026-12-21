"""Система логирования Slotar.

Вывод: %APPDATA%\\Slotar\\logs\\slotar.log (с ротацией), ошибки - в slotar-errors.log.
Если интерфейс завис, watchdog дописывает в лог журнал зависания с описанием:
время, текущая операция, состояние процесса (потоки, память, CPU), последние записи.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from core.paths import ensure_dirs, logs_dir
from core.version import __version__

_RECENT: collections.deque[str] = collections.deque(maxlen=200)
_RECENT_LOCK = threading.Lock()
_ACTIVITY: dict[str, Any] = {"operation": "", "app": "", "action": "", "started": 0.0, "detail": ""}
_ACTIVITY_LOCK = threading.Lock()
_LAST_BEAT = {"ts": time.time(), "stage": "старт"}
_WATCHDOG: dict[str, Any] = {"thread": None, "stop": None, "ui_gap": 0.0}
_START_TS = time.time()
_REPORT_DIR: dict[str, Any] = {"path": None}
_FAULTHANDLER: dict[str, Any] = {"file": None, "path": None, "timeout": 10.0}


class _RecentHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            with _RECENT_LOCK:
                _RECENT.append(line)
        except Exception:
            pass


class _UIFilter(logging.Filter):
    """Оставляет в slotar-errors.log только ошибки интерфейса и исключения."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR:
            return True
        msg = str(record.getMessage() or "")
        return "необработанное исключение" in msg.lower()


def _formatter() -> logging.Formatter:
    return logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    ensure_dirs()
    logger = logging.getLogger("slotar")
    if logger.handlers:
        return logger
    logger.setLevel(level)
    formatter = _formatter()
    try:
        handler = RotatingFileHandler(
            logs_dir() / "slotar.log",
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    except OSError:
        pass
    try:
        errors = RotatingFileHandler(
            logs_dir() / "slotar-errors.log",
            maxBytes=1_000_000,
            backupCount=2,
            encoding="utf-8",
            delay=True,
        )
        errors.setFormatter(formatter)
        errors.setLevel(logging.ERROR)
        errors.addFilter(_UIFilter())
        logger.addHandler(errors)
    except OSError:
        pass
    recent = _RecentHandler()
    recent.setFormatter(formatter)
    logger.addHandler(recent)
    logger.propagate = False
    return logger


def get_logger(name: str = "slotar") -> logging.Logger:
    return logging.getLogger(name if name.startswith("slotar") else f"slotar.{name}")


def set_activity(operation: str = "", app: str = "", action: str = "", detail: str = "") -> None:
    with _ACTIVITY_LOCK:
        _ACTIVITY.update(
            {
                "operation": operation,
                "app": app,
                "action": action,
                "started": time.time() if operation else 0.0,
                "detail": detail,
            }
        )


def clear_activity() -> None:
    set_activity()


def get_activity() -> dict[str, Any]:
    with _ACTIVITY_LOCK:
        data = dict(_ACTIVITY)
    if data.get("started"):
        data["elapsed"] = round(max(0.0, time.time() - float(data["started"])), 2)
    else:
        data["elapsed"] = 0.0
    return data


def enable_faulthandler(timeout: float = 10.0) -> None:
    """C-level перехват зависаний: при блокировке главного потока дольше timeout сбрасывает стеки в hang-stacks.log."""
    if _FAULTHANDLER.get("file") is not None:
        return
    try:
        import faulthandler

        ensure_dirs()
        path = logs_dir() / "hang-stacks.log"
        try:
            if path.exists() and path.stat().st_size > 1_000_000:
                path.replace(path.with_suffix(".log.1"))
        except OSError:
            pass
        handle = open(path, "a", encoding="utf-8", buffering=1)
        _FAULTHANDLER["file"] = handle
        _FAULTHANDLER["path"] = str(path)
        _FAULTHANDLER["timeout"] = float(timeout)
        faulthandler.enable(file=handle, all_threads=True)
        _reset_faulthandler()
    except Exception:
        _FAULTHANDLER["file"] = None


def _reset_faulthandler() -> None:
    handle = _FAULTHANDLER.get("file")
    if handle is None:
        return
    try:
        import faulthandler

        faulthandler.cancel_dump_traceback_later()
        faulthandler.dump_traceback_later(float(_FAULTHANDLER.get("timeout") or 10.0), repeat=False, file=handle)
    except Exception:
        pass


def heartbeat(stage: str = "") -> None:
    now = time.time()
    _LAST_BEAT["ts"] = now
    if stage:
        _LAST_BEAT["stage"] = stage
    _reset_faulthandler()


def note_ui_gap(gap: float) -> None:
    if gap > _WATCHDOG.get("ui_gap", 0.0):
        _WATCHDOG["ui_gap"] = gap


def recent_lines(limit: int = 200) -> list[str]:
    with _RECENT_LOCK:
        return list(_RECENT)[-limit:]


def _process_snapshot() -> dict[str, Any]:
    snapshot: dict[str, Any] = {}
    try:
        import psutil

        proc = psutil.Process()
        snapshot["pid"] = proc.pid
        snapshot["threads"] = proc.num_threads()
        snapshot["handles"] = proc.num_handles() if hasattr(proc, "num_handles") else None
        snapshot["rss_mb"] = round(proc.memory_info().rss / (1024 * 1024), 1)
        snapshot["cpu_percent"] = psutil.cpu_percent(interval=None)
        snapshot["ram_percent"] = psutil.virtual_memory().percent
        snapshot["process_cpu_times"] = [round(x, 2) for x in proc.cpu_times()]
    except Exception as exc:  # pragma: no cover
        snapshot["error"] = str(exc)
    return snapshot


def write_hang_report(reason: str = "Интерфейс перестал отвечать", window_title: str = "") -> Path | None:
    """Записывает диагностический отчёт о зависании в logs\\hang-*.json и в slotar-errors.log."""
    ensure_dirs()
    now = time.time()
    report = {
        "reason": reason,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "timestamp": now,
        "app_version": __version__,
        "uptime_s": round(now - _START_TS, 1),
        "platform": sys.platform,
        "executable": sys.executable,
        "frozen": bool(getattr(sys, "frozen", False)),
        "window_title": window_title,
        "activity": get_activity(),
        "last_beat": dict(_LAST_BEAT),
        "process": _process_snapshot(),
        "recent_log": recent_lines(120),
    }
    filename = logs_dir() / f"hang-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}.json"
    try:
        filename.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        return None
    _REPORT_DIR["path"] = str(filename)
    logger = logging.getLogger("slotar.watchdog")
    logger.error(
        "ЗАВИСАНИЕ: %s. Операция: %s (%s), прошло %.1f с. Отчёт: %s",
        reason,
        report["activity"].get("operation") or "не указана",
        report["activity"].get("detail") or "-",
        report["activity"].get("elapsed") or 0.0,
        filename,
    )
    return filename


def ui_responsive(timeout: float = 2.0) -> bool:
    """Проверяет, отвечает ли событийный цикл Qt (вызывается из watchdog-потока)."""
    try:
        from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt

        app = QCoreApplication.instance()
        if app is None:
            return True
        flag = {"done": False}

        class _Probe(QObject):
            def event(self, event) -> bool:  # noqa: N802
                if event.type() == QEvent.User:
                    flag["done"] = True
                return True

        probe = _Probe()
        QCoreApplication.postEvent(probe, QEvent(QEvent.User))
        deadline = time.time() + timeout
        while time.time() < deadline:
            if flag["done"]:
                return True
            time.sleep(0.05)
        return flag["done"]
    except Exception:
        return True


def _window_responsive(hwnd: int, probe_fallback: Any = None) -> bool:
    """Проверяет окно Windows через SendMessageTimeoutW: поток не блокируется, если hwnd недоступен."""
    if os.name == "nt" and hwnd:
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            send = user32.SendMessageTimeoutW
            send.argtypes = [
                wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
            ]
            send.restype = ctypes.c_size_t
            result = ctypes.c_size_t(0)
            ok = send(wintypes.HWND(hwnd), 0, 0, 0, 0x0002, 1000, ctypes.byref(result))
            if ok:
                return True
            err = ctypes.get_last_error()
            return err == 1400  # ERROR_INVALID_WINDOW_HANDLE — окно уже закрыто
        except Exception:
            pass
    if probe_fallback is not None:
        return bool(probe_fallback())
    return True


def start_watchdog(
    parent_getter: Any = None,
    stall_timeout: float = 6.0,
    check_every: float = 1.0,
    window_title: str = "",
    window_getter: Any = None,
) -> None:
    """Запускает фоновый watchdog: замечает зависание UI и пишет отчёт, не блокируя главный поток."""
    if _WATCHDOG.get("thread") is not None and _WATCHDOG["thread"].is_alive():
        return
    stop = threading.Event()
    _WATCHDOG["stop"] = stop

    def loop() -> None:
        unresponsive_since: float | None = None
        reported_for: float | None = None
        while not stop.wait(check_every):
            try:
                if parent_getter is not None:
                    try:
                        parent_getter()
                    except Exception:
                        pass
                now = time.time()
                stage = str(_LAST_BEAT.get("stage") or "")
                beat_age = now - float(_LAST_BEAT.get("ts") or now)
                activity = get_activity()
                busy = bool(activity.get("operation"))
                if beat_age > stall_timeout or busy:
                    hwnd = 0
                    if window_getter is not None:
                        try:
                            hwnd = int(window_getter() or 0)
                        except Exception:
                            hwnd = 0
                    responsive = _window_responsive(hwnd)
                    if not responsive:
                        if unresponsive_since is None:
                            unresponsive_since = now
                        stalled_for = now - unresponsive_since
                        if stalled_for >= stall_timeout and (reported_for is None or now - reported_for >= 20.0):
                            reported_for = now
                            write_hang_report(
                                f"Интерфейс не отвечает {stalled_for:.1f} с (этап: {stage or 'неизвестно'})",
                                window_title=window_title,
                            )
                    else:
                        unresponsive_since = None
                        reported_for = None
                if beat_age > 30.0 and beat_age < 35.0:
                    write_hang_report("Нет сигнала от интерфейса более 30 с", window_title=window_title)
            except Exception:
                pass

    thread = threading.Thread(target=loop, name="slotar-watchdog", daemon=True)
    _WATCHDOG["thread"] = thread
    thread.start()


def stop_watchdog() -> None:
    event = _WATCHDOG.get("stop")
    if event is not None:
        event.set()


def logs_summary() -> dict[str, Any]:
    folder = logs_dir()
    files = []
    if folder.exists():
        for path in sorted(folder.glob("*")):
            if path.is_file():
                try:
                    files.append({"name": path.name, "size": path.stat().st_size, "mtime": int(path.stat().st_mtime)})
                except OSError:
                    continue
    return {"dir": str(folder), "files": files}
