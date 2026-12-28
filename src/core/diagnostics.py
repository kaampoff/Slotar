"""Диагностический отчёт «Собрать лог»: система, состояние Slotar, журналы и отчёты о зависаниях."""
from __future__ import annotations

import ctypes
import json
import os
import platform
import sys
import threading
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil

from core import logger as loglib
from core.logger import get_logger
from core.paths import data_dir, ensure_dirs, logs_dir
from core.version import APP_NAME, __version__

log = get_logger("diagnostics")


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _thread_stacks() -> str:
    names = {t.ident: t.name for t in threading.enumerate()}
    frames = sys._current_frames()
    chunks = []
    for ident, frame in frames.items():
        chunks.append(f"--- Поток {names.get(ident, ident)} ({ident}) ---")
        try:
            chunks.append("".join(traceback.format_list(traceback.extract_stack(frame, limit=25))).rstrip())
        except Exception as exc:
            chunks.append(f"(не удалось получить стек: {exc})")
    return "\n".join(chunks)


def _system_info() -> str:
    lines = []
    lines.append(f"ОС: {platform.platform()}")
    try:
        ver = sys.getwindowsversion()
        lines.append(f"Windows: {ver.major}.{ver.minor}.{ver.build}")
    except Exception:
        pass
    lines.append(f"Архитектура: {platform.machine()}")
    lines.append(f"Администратор: {_is_admin()}")
    lines.append(f"CPU: {psutil.cpu_count(logical=True)} логических, загрузка {psutil.cpu_percent(interval=None):.0f}%")
    mem = psutil.virtual_memory()
    lines.append(f"RAM: {mem.total / (1024**3):.1f} ГБ, используется {mem.percent:.0f}%")
    try:
        lines.append(f"ПК работает: {int(time.time() - psutil.boot_time())} с")
    except Exception:
        pass
    snap = loglib._process_snapshot()
    lines.append(f"Процесс Slotar: PID {snap.get('pid')}, потоков {snap.get('threads')}, RSS {snap.get('rss_mb')} МБ")
    return "\n".join(lines)


def _config_summary(config: Any) -> str:
    if config is None:
        return "Конфигурация недоступна"
    lines = []
    try:
        apps = list(config.apps())
        scenes = list(config.scenarios())
        settings = dict(config.settings())
        lines.append(f"Приложений: {len(apps)}")
        for app in apps:
            lines.append(
                f"  - {app.get('name')} | {app.get('path')} | процесс={app.get('process') or '-'} | "
                f"закреплено={bool(app.get('pinned'))} | автозапуск={bool(app.get('autostart'))} | "
                f"закрытие={app.get('close_mode')}"
            )
        lines.append(f"Сценариев: {len(scenes)}")
        for sc in scenes:
            actions = len(sc.get("actions") or [])
            lines.append(f"  - {sc.get('name')} | действий={actions} | автозапуск={bool(sc.get('autostart'))}")
        lines.append(f"Тема: {settings.get('theme')}")
        lines.append(f"Мягкое закрытие: {settings.get('soft_close')}")
        lines.append(f"Сворачивать в трей: {settings.get('minimize_to_tray')}")
        internet = settings.get("internet")
        if isinstance(internet, dict):
            proxy = internet.get("tgwsproxy") if isinstance(internet.get("tgwsproxy"), dict) else {}
            lines.append(
                "Интернет: "
                f"zapret_autostart={bool(internet.get('zapret_autostart', True))} | "
                f"recheck_days={internet.get('zapret_recheck_days', 7)} | "
                f"tgwsproxy_autostart={bool(internet.get('tgwsproxy_autostart', False))} | "
                f"tgwsproxy={proxy.get('host', '127.0.0.1')}:{proxy.get('port', 1443)}"
            )
    except Exception as exc:
        lines.append(f"Ошибка чтения конфига: {exc}")
    return "\n".join(lines)


def _tail_text(path: Path, lines: int = 500) -> str:
    try:
        data = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(data[-lines:])


def _prune_reports(folder: Path, keep: int = 5) -> None:
    try:
        reports = sorted(folder.glob("Slotar-diagnostics-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in reports[keep:]:
            try:
                old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def collect_report(config: Any = None) -> Path:
    """Собирает ZIP с отчётом и логами; возвращает путь к архиву."""
    ensure_dirs()
    folder = logs_dir()
    now = datetime.now()
    target = folder / f"Slotar-diagnostics-{now.strftime('%Y%m%d-%H%M%S')}.zip"
    report_parts = [
        f"{APP_NAME} {__version__} - диагностический отчёт",
        f"Создан: {now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Каталог данных: {data_dir()}",
        "",
        "== Система и процесс ==",
        _system_info(),
        "",
        "== Текущая операция ==",
        json.dumps(loglib.get_activity(), ensure_ascii=False, indent=2),
        "",
        "== Приложения и сценарии ==",
        _config_summary(config),
        "",
        "== Журналы ==",
        json.dumps(loglib.logs_summary(), ensure_ascii=False, indent=2),
        "",
        "== Последние записи slotar.log ==",
        _tail_text(folder / "slotar.log", 200) or "(журнал пуст)",
        "",
        "== Последние ошибки интерфейса ==",
        _tail_text(folder / "slotar-errors.log", 100) or "(ошибок нет)",
        "",
        "== Отчёты о зависаниях ==",
    ]
    hang_files = sorted(folder.glob("hang-*.json"))[-5:] if folder.exists() else []
    if hang_files:
        for hang_path in hang_files:
            report_parts.append(f"--- {hang_path.name} ---")
            report_parts.append(hang_path.read_text(encoding="utf-8", errors="replace")[:6000])
    else:
        report_parts.append("(зависаний не зафиксировано)")
    report_parts.extend(
        [
            "",
            "== Стеки при зависании (hang-stacks.log) ==",
            _tail_text(folder / "hang-stacks.log", 150) or "(нет)",
            "",
            "== Стеки потоков на момент сбора ==",
            _thread_stacks(),
        ]
    )
    report_text = "\n".join(report_parts)
    tmp = target.with_suffix(".zip.tmp")
    files_to_add: list[Path] = []
    if folder.exists():
        for pattern in ("slotar.log*", "slotar-errors.log*", "hang-*.json", "hang-stacks.log*"):
            for path in sorted(folder.glob(pattern)):
                if path.is_file() and path != target:
                    files_to_add.append(path)
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("report.txt", report_text.encode("utf-8"))
            for path in files_to_add:
                try:
                    archive.write(path, arcname=path.name)
                except OSError:
                    continue
        os.replace(tmp, target)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise RuntimeError(f"Не удалось сохранить отчёт: {exc}") from exc
    _prune_reports(folder)
    log.info("Диагностический отчёт собран: %s", target)
    return target
