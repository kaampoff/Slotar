"""Запуск и остановка приложений, отслеживание процессов и системные метрики."""
from __future__ import annotations

import ctypes
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil
import win32con
import win32gui
import win32process

from core.config import split_processes
from core.logger import get_logger
from core.paths import runtime_file

log = get_logger("processes")

_SNAPSHOT_TTL = 0.9
_DETAIL_TTL = 2.5
_MARK_TTL = 20.0
_MARKER_SCAN_TTL = 20.0
_snapshot_cache: dict[str, Any] = {"ts": 0.0, "data": {}}
_detail_cache: dict[int, tuple[float, float, int]] = {}
_stats_cache: dict[str, Any] = {"ts": 0.0, "data": {}}
_own_pid = os.getpid()
_OWN_NAMES = {"slotar.exe"}

SE_ERRORS = {
    0: "Операция выполнена успешно",
    2: "Файл не найден",
    3: "Путь не найден",
    5: "Доступ запрещён",
    8: "Недостаточно памяти",
    11: "Некорректный формат файла",
    26: "Ошибка совместного доступа",
    27: "Неполная ассоциация файла",
    28: "Истекло время ожидания операции",
    29: "Не удалось запустить DDE-транзакцию",
    30: "DDE-транзакция всё ещё выполняется",
    31: "Не найдена ассоциация для файла",
    32: "Не найдена DLL библиотеки",
}


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def allow_nonadmin() -> bool:
    return os.getenv("SLOTAR_ALLOW_NONADMIN", "") == "1"


def no_elevate() -> bool:
    return os.getenv("SLOTAR_NO_ELEVATE", "") == "1" or allow_nonadmin()


def clean_path(raw: str) -> str:
    return str(raw or "").strip().strip('"').strip("'").strip()


def _is_launcher_process(pid: int, name: str) -> bool:
    return pid == _own_pid or (name or "").lower() in _OWN_NAMES


def _alive(proc: psutil.Process) -> bool:
    try:
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def _safe_children(proc: psutil.Process) -> list[psutil.Process]:
    try:
        return proc.children(recursive=True)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return []


class ProcessTracker:
    """Хранит PID процессов, запущенных скрыто (.bat/.cmd/.ps1), в runtime.json."""

    MARKER_ENV = "SLOTAR_APP_ID"

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else runtime_file()
        self._tracked: dict[str, int] = {}
        self._mark_cache: dict[str, tuple[float, list[int]]] = {}
        self._mark_requests: set[str] = set()
        self._marker_scan_cache: dict[str, list[int]] | None = None
        self._marker_scan_ts = 0.0
        self._scan_thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._scan_lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, value in raw.items():
                    try:
                        pid = int(value)
                    except (TypeError, ValueError):
                        continue
                    if pid > 0 and psutil.pid_exists(pid):
                        self._tracked[str(key)] = pid
        except Exception:
            self._tracked = {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._tracked, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def set(self, app_id: str, pid: int) -> None:
        with self._lock:
            self._tracked[app_id] = int(pid)
            self._mark_cache.pop(app_id, None)
            self._save()

    def clear(self, app_id: str) -> None:
        with self._lock:
            if self._tracked.pop(app_id, None) is not None:
                self._save()
            self._mark_cache[app_id] = (time.time(), [])
            self._mark_requests.add(app_id)
        self._schedule_marker_scan()

    def tracked_pid(self, app_id: str) -> int | None:
        with self._lock:
            pid = self._tracked.get(app_id)
            if pid and psutil.pid_exists(pid):
                return pid
            if pid:
                self._tracked.pop(app_id, None)
                self._save()
            return None

    def tree(self, app_id: str, use_marker: bool = True) -> list[psutil.Process]:
        pid = self.tracked_pid(app_id)
        roots: list[psutil.Process] = []
        if pid:
            try:
                roots.append(psutil.Process(pid))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                roots = []
        if not roots and use_marker:
            for marker_pid in self.marked_pids(app_id):
                try:
                    roots.append(psutil.Process(marker_pid))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        result: list[psutil.Process] = []
        seen: set[int] = set()
        for root in roots:
            for proc in [root] + _safe_children(root):
                if proc.pid not in seen and not _is_launcher_process(proc.pid, _proc_name(proc)):
                    seen.add(proc.pid)
                    result.append(proc)
        return result

    def prefetch_marks(self, app_ids: list[str]) -> None:
        ids = [str(a) for a in app_ids if a]
        if not ids:
            return
        now = time.time()
        with self._lock:
            for app_id in ids:
                self._mark_requests.add(app_id)
                if app_id not in self._mark_cache:
                    self._mark_cache[app_id] = (now, [])
        self._schedule_marker_scan()

    def marked_pids(self, app_id: str) -> list[int]:
        now = time.time()
        with self._lock:
            self._mark_requests.add(app_id)
            cached = self._mark_cache.get(app_id)
        if cached and now - cached[0] < _MARK_TTL:
            return list(cached[1])
        if cached is not None:
            self._schedule_marker_scan()
            return list(cached[1])
        scan = self._scan_markers(force=True)
        ts = time.time()
        with self._lock:
            for aid in list(self._mark_requests):
                self._mark_cache[aid] = (ts, list(scan.get(aid, [])))
            return list(self._mark_cache.get(app_id, (ts, []))[1])

    def _scan_markers(self, force: bool = False) -> dict[str, list[int]]:
        """Один проход по процессам: которые из них несут маркер скрытого запуска."""
        with self._scan_lock:
            now = time.time()
            if not force and self._marker_scan_cache is not None and now - self._marker_scan_ts < _MARKER_SCAN_TTL:
                return self._marker_scan_cache
            found: dict[str, list[int]] = {}
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    info = proc.info
                    pid = int(info.get("pid") or 0)
                    name = info.get("name") or ""
                    if not pid or _is_launcher_process(pid, name):
                        continue
                    marker = proc.environ().get(self.MARKER_ENV)
                    if marker:
                        found.setdefault(marker, []).append(pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                    continue
            self._marker_scan_cache = found
            self._marker_scan_ts = time.time()
            return found

    def _schedule_marker_scan(self) -> None:
        with self._lock:
            if self._scan_thread is not None and self._scan_thread.is_alive():
                return
            thread = threading.Thread(target=self._background_marker_scan, name="slotar-marker-scan", daemon=True)
            self._scan_thread = thread
            thread.start()

    def _background_marker_scan(self) -> None:
        try:
            scan = self._scan_markers(force=True)
            ts = time.time()
            with self._lock:
                for aid in list(self._mark_requests):
                    self._mark_cache[aid] = (ts, list(scan.get(aid, [])))
        except Exception:
            log.exception("Не удалось обновить маркеры скрытых приложений")
        finally:
            with self._lock:
                self._scan_thread = None


def _proc_name(proc: psutil.Process) -> str:
    try:
        return (proc.name() or "").lower()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return ""


def _pid_details(pid: int, now: float) -> tuple[float, int] | None:
    cached = _detail_cache.get(pid)
    if cached and now - cached[0] < _DETAIL_TTL:
        return cached[1], cached[2]
    try:
        proc = psutil.Process(pid)
        created = float(proc.create_time())
        rss = int(proc.memory_info().rss)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
        _detail_cache.pop(pid, None)
        return None
    if created <= 0:
        created = now
    _detail_cache[pid] = (now, created, rss)
    return created, rss


def get_snapshot(force: bool = False) -> dict[str, dict[str, Any]]:
    """Дешёвый снимок процессов по имени: только pid и имя (без памяти и времени старта)."""
    now = time.time()
    if not force and now - _snapshot_cache["ts"] < _SNAPSHOT_TTL:
        return _snapshot_cache["data"]

    result: dict[str, dict[str, Any]] = {}
    alive: set[int] = set()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            info = proc.info
            pid = int(info.get("pid") or 0)
            name = (info.get("name") or "").lower()
            if not name or not pid or pid == _own_pid:
                continue
            entry = result.get(name)
            if entry is None:
                entry = {"pids": [], "since": 0.0, "rss": 0}
                result[name] = entry
            entry["pids"].append(pid)
            alive.add(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    for pid in list(_detail_cache):
        if pid not in alive:
            _detail_cache.pop(pid, None)
    _snapshot_cache["ts"] = time.time()
    _snapshot_cache["data"] = result
    return result


def invalidate_snapshot() -> None:
    _snapshot_cache["ts"] = 0.0
    _detail_cache.clear()


def app_state(app: dict[str, Any], tracker: ProcessTracker | None = None, use_marker: bool = True) -> dict[str, Any]:
    """Возвращает состояние приложения: работает ли, с какого времени, сколько памяти."""
    names = [n for n in split_processes(app.get("process") or "") if n not in _OWN_NAMES]
    snapshot = get_snapshot()
    now = time.time()
    pids: list[int] = []
    since = 0.0
    rss = 0
    for name in names:
        entry = snapshot.get(name)
        if not entry:
            continue
        for pid in entry["pids"]:
            details = _pid_details(pid, now)
            if details is None:
                continue
            created, mem_rss = details
            pids.append(pid)
            since = created if not since else min(since, created)
            rss += int(mem_rss)
    if pids:
        return {"running": True, "since": since, "rss_mb": rss / (1024 * 1024), "pids": pids, "tracked": False}

    if not names and tracker is not None:
        procs = tracker.tree(app.get("id") or "", use_marker=use_marker)
        if procs:
            since = 0.0
            rss = 0
            for proc in procs:
                try:
                    created = proc.create_time()
                    since = created if not since else min(since, created)
                    rss += int(proc.memory_info().rss)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            return {
                "running": True,
                "since": since or time.time(),
                "rss_mb": rss / (1024 * 1024),
                "pids": [p.pid for p in procs],
                "tracked": True,
            }
    return {"running": False, "since": 0.0, "rss_mb": 0.0, "pids": [], "tracked": False}


def _split_args(args: str) -> list[str]:
    text = str(args or "").strip()
    if not text:
        return []
    try:
        parts = shlex.split(text, posix=False)
    except ValueError:
        parts = text.split()
    cleaned: list[str] = []
    for part in parts:
        if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'":
            part = part[1:-1]
        cleaned.append(part)
    return cleaned


def _resolve_launch_target(app: dict[str, Any]) -> tuple[str, str, Path]:
    """Возвращает (что запускаем, аргументы, рабочая папка)."""
    path = Path(clean_path(app.get("path", "")))
    if not path.exists():
        raise FileNotFoundError(f"Файл не найден: {path}")
    suffix = path.suffix.lower()
    args = str(app.get("args") or "").strip()
    cwd = Path(clean_path(app.get("working_dir", "")) or path.parent)
    if not cwd.exists() or not cwd.is_dir():
        cwd = path.parent

    if suffix == ".lnk":
        try:
            from core.app_scanner import resolve_shortcut

            target, lnk_args, target_cwd = resolve_shortcut(path)
            if target and Path(target).exists() and Path(target).suffix.lower() == ".exe":
                combined = " ".join(x for x in (lnk_args.strip(), args.strip()) if x)
                work = Path(target_cwd) if target_cwd and Path(target_cwd).exists() else cwd
                return target, combined, work
        except Exception:
            pass
    return str(path), args, cwd


def launch_app(app: dict[str, Any], tracker: ProcessTracker | None = None) -> dict[str, Any]:
    """Запускает приложение. В установленной версии лаунчер уже работает от админа,
    поэтому дочерние процессы наследуют повышенные права. В режиме разработки без прав
    администратора используется ShellExecuteW с verb='runas' (появится запрос UAC)."""
    app = dict(app)
    path = Path(clean_path(app.get("path", "")))
    if not str(app.get("path") or "").strip():
        raise ValueError("Не указан путь к приложению")
    if not path.exists():
        raise FileNotFoundError(f"Файл не найден: {path}")

    suffix = path.suffix.lower()
    cwd = Path(clean_path(app.get("working_dir", "")) or path.parent)
    if not cwd.exists() or not cwd.is_dir():
        cwd = path.parent
    args = _split_args(str(app.get("args") or ""))
    app_id = str(app.get("id") or "")

    # .bat/.cmd/.ps1 запускаем скрыто и помечаем окружением, чтобы точно найти процесс при выключении.
    if suffix in (".bat", ".cmd", ".ps1"):
        if suffix == ".ps1":
            exe = "powershell.exe"
            prefix = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)]
            display = "powershell.exe"
        else:
            exe = os.environ.get("COMSPEC") or "cmd.exe"
            prefix = ["/d", "/c", str(path)]
            display = "cmd.exe"
        use_popen = is_admin() or allow_nonadmin() or not getattr(sys, "frozen", False) or no_elevate()
        if use_popen:
            env = os.environ.copy()
            env[ProcessTracker.MARKER_ENV] = app_id
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            flags = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            proc = subprocess.Popen(
                [exe, *prefix, *args],
                cwd=str(cwd),
                env=env,
                startupinfo=si,
                creationflags=flags,
                close_fds=True,
            )
            if tracker is not None and app_id:
                tracker.set(app_id, proc.pid)
            return {"ok": True, "mode": "tracked", "pid": proc.pid, "executable": display}
        params = " ".join(f'"{a}"' if " " in a else a for a in ["/d", "/c", str(path), *args])
        res = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(cwd), 0)
        if res <= 32:
            raise RuntimeError(f"Не удалось запустить {path.name}: {SE_ERRORS.get(res, f'код {res}')}")
        return {"ok": True, "mode": "shell", "pid": None, "executable": display}

    target, params, work_dir = _resolve_launch_target(app)
    verb = "open" if (is_admin() or no_elevate()) else "runas"
    show = 1
    log.info(
        "Запуск «%s»: %s %s (cwd=%s, verb=%s)",
        app.get("name"),
        target,
        params or "",
        work_dir,
        verb,
    )
    res = ctypes.windll.shell32.ShellExecuteW(None, verb, target, params or None, str(work_dir), show)
    if res <= 32:
        message = f"Не удалось запустить {Path(target).name}: {SE_ERRORS.get(res, f'код {res}')}"
        log.error("%s (ShellExecuteW=%s)", message, res)
        raise RuntimeError(message)
    log.info("ShellExecuteW принял запуск «%s» (код %s)", app.get("name"), res)
    return {"ok": True, "mode": "shell", "pid": None, "executable": target}


def _post_close_to_windows(pids: list[int]) -> bool:
    closed = False
    pid_set = set(pids)

    def callback(hwnd, _):
        nonlocal closed
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            _, win_pid = win32process.GetWindowThreadProcessId(hwnd)
            if win_pid in pid_set:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                closed = True
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(callback, None)
    except Exception:
        pass
    return closed


def _wait_dead(procs: list[psutil.Process], timeout: float) -> list[psutil.Process]:
    deadline = time.time() + timeout
    alive = list(procs)
    while time.time() < deadline:
        alive = [p for p in alive if _alive(p)]
        if not alive:
            return []
        time.sleep(0.12)
    return [p for p in alive if _alive(p)]


def _elevated_taskkill(pids: list[int]) -> bool:
    if not pids or no_elevate():
        return False
    params = " ".join(f"/PID {int(pid)}" for pid in pids) + " /T /F"
    try:
        res = ctypes.windll.shell32.ShellExecuteW(None, "runas", "taskkill.exe", params, None, 0)
    except Exception:
        return False
    if res <= 32:
        return False
    deadline = time.time() + 8.0
    while time.time() < deadline:
        if not any(psutil.pid_exists(pid) for pid in pids):
            return True
        time.sleep(0.2)
    return not any(psutil.pid_exists(pid) for pid in pids)


def close_app(
    app: dict[str, Any],
    tracker: ProcessTracker | None = None,
    timeout: float = 4.0,
    soft: bool = True,
) -> dict[str, Any]:
    """Мягко закрывает окна приложения (WM_CLOSE), затем добивает оставшиеся процессы."""
    elapsed = 0.0
    started_close_at = time.perf_counter()
    app_id = str(app.get("id") or "")
    names = [n for n in split_processes(app.get("process") or "") if n not in _OWN_NAMES]
    roots: list[psutil.Process] = []

    if names:
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                info = proc.info
                if (info.get("name") or "").lower() in names and not _is_launcher_process(info.get("pid", 0), info.get("name") or ""):
                    roots.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    elif tracker is not None and app_id:
        roots = tracker.tree(app_id, use_marker=True)
        soft = False

    if not roots:
        if tracker is not None and app_id:
            tracker.clear(app_id)
        invalidate_snapshot()
        return {"ok": True, "already_stopped": True, "closed": 0}

    children_map: dict[int, psutil.Process] = {}
    for root in roots:
        for child in _safe_children(root):
            if not _is_launcher_process(child.pid, _proc_name(child)):
                children_map[child.pid] = child
    all_procs = list(children_map.values()) + [r for r in roots if not _is_launcher_process(r.pid, _proc_name(r))]

    suffix = Path(clean_path(app.get("path", ""))).suffix.lower()
    can_soft = soft and suffix not in (".bat", ".cmd", ".ps1")
    log.info(
        "Закрытие «%s»: процессов %s, мягкое=%s, таймаут %.1f с",
        app.get("name"),
        len(all_procs),
        can_soft,
        timeout,
    )

    if can_soft:
        pids = [p.pid for p in all_procs]
        signaled = _post_close_to_windows(pids)
        if signaled:
            leftover_roots = _wait_dead(roots, timeout)
            if not leftover_roots:
                alive_children = [p for p in children_map.values() if _alive(p)]
                if not alive_children:
                    if tracker is not None and app_id:
                        tracker.clear(app_id)
                    invalidate_snapshot()
                    elapsed = time.perf_counter() - started_close_at
                    log.info("«%s» закрыто мягко за %.0f мс", app.get("name"), elapsed * 1000.0)
                    return {"ok": True, "closed": len(pids)}
        # Дожидаемся: часть приложений закрывает окна чуть дольше.
        roots = _wait_dead(roots, 0.35 if signaled else 0.0)
        log.warning(
            "«%s» не закрылось мягко за %.1f с (окна получили WM_CLOSE: %s) - завершаем принудительно",
            app.get("name"),
            timeout,
            signaled,
        )

    # Жёсткая фаза: сначала дочерние, затем корневые.
    alive_now: list[psutil.Process] = []
    seen: set[int] = set()
    for proc in [*children_map.values(), *roots]:
        if proc.pid in seen:
            continue
        seen.add(proc.pid)
        if _alive(proc):
            alive_now.append(proc)
    alive_now.sort(key=lambda p: 0 if p.pid in children_map else 1)

    denied: list[int] = []
    for proc in alive_now:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess,):
            continue
        except psutil.AccessDenied:
            denied.append(proc.pid)

    remaining = _wait_dead(alive_now, 1.4)
    for proc in remaining:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            if proc.pid not in denied:
                denied.append(proc.pid)

    if denied:
        _elevated_taskkill([pid for pid in denied if psutil.pid_exists(pid)])
        remaining = _wait_dead(remaining, 0.4)
    else:
        remaining = _wait_dead(remaining, 0.5)

    # Иногда дочерние процессы создаются уже в процессе закрытия - добиваем ещё раз.
    if remaining:
        for proc in remaining:
            try:
                proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        remaining = _wait_dead(remaining, 0.5)

    invalidate_snapshot()
    if remaining:
        names_left = ", ".join(sorted({_proc_name(p) for p in remaining if _proc_name(p)}))
        raise RuntimeError(f"Не удалось закрыть процесс: {names_left or 'неизвестный процесс'}. Запустите Slotar от администратора.")

    if tracker is not None and app_id:
        tracker.clear(app_id)
    elapsed = time.perf_counter() - started_close_at
    log.info("Закрыто приложение «%s» (%s процессов) за %.0f мс", app.get("name"), len(all_procs), elapsed * 1000.0)
    return {"ok": True, "closed": len(all_procs)}


def format_uptime(seconds: float, compact: bool = False) -> str:
    day_s, hour_s, min_s, sec_s = "д", "ч", "м", "с"
    try:
        from core import i18n

        if i18n.get_language() == "en":
            day_s, hour_s, min_s, sec_s = "d", "h", "m", "s"
    except Exception:
        pass
    if not seconds or seconds < 0:
        return f"0{sec_s}" if compact else "00:00:00"
    total = int(seconds)
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if compact:
        if days:
            return f"{days}{day_s} {hours}{hour_s}"
        if hours:
            return f"{hours}{hour_s} {minutes}{min_s}"
        if minutes:
            return f"{minutes}{min_s}"
        return f"{secs}{sec_s}"
    if days:
        return f"{days}{day_s} {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def get_system_stats(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and now - _stats_cache["ts"] < 0.8:
        return _stats_cache["data"]
    try:
        cpu = psutil.cpu_percent(interval=None)
    except Exception:
        cpu = 0.0
    try:
        mem = psutil.virtual_memory()
        ram_percent = mem.percent
        ram_used = mem.used / (1024 ** 3)
        ram_total = mem.total / (1024 ** 3)
    except Exception:
        ram_percent, ram_used, ram_total = 0.0, 0.0, 0.0
    try:
        pc_uptime = max(0.0, now - psutil.boot_time())
    except Exception:
        pc_uptime = 0.0
    data = {
        "cpu": cpu,
        "ram_percent": ram_percent,
        "ram_used_gb": ram_used,
        "ram_total_gb": ram_total,
        "pc_uptime": pc_uptime,
    }
    _stats_cache["ts"] = now
    _stats_cache["data"] = data
    return data
