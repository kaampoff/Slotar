"""Встроенный обход DPI (zapret 1.10.4, сборка Flowseal).

Скрипты ``general*.bat`` не исполняются: из bat-файла извлекается команда
``winws.exe``, переменные раскрываются на наши пути, и процесс запускается
напрямую без консольного окна. Проверка обновлений Flowseal не выполняется
(``NO_UPDATE_CHECK=1`` и отсутствующий ``check_updates.enabled``), поэтому
браузер и посторонние окна не открываются.

Изменяемые данные (списки, кэш выбранной стратегии) лежат в
``%APPDATA%\\Slotar\\internet\\zapret``, неизменяемая часть пакета — в
``native/zapret`` рядом с Slotar.
"""
from __future__ import annotations

import concurrent.futures
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import psutil

from core import paths as core_paths
from core.logger import get_logger

log = get_logger("zapret")

PACKAGE_VERSION = "1.10.4"
DEFAULT_STRATEGY = "general (ALT13).bat"
IPSET_URL = (
    "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/"
    "refs/heads/main/.service/ipset-service.txt"
)
CACHE_VERSION = 1

TARGET_TIMEOUT_SECONDS = 4.0
CONNECT_TIMEOUT_SECONDS = 2
PING_TIMEOUT_MS = 1000
MAX_WORKERS = 16
READY_CHECK_SECONDS = 4.0
READY_STABLE_SECONDS = 0.5

FILE_OPTIONS = frozenset(
    {
        "--hostlist",
        "--hostlist-exclude",
        "--ipset",
        "--ipset-exclude",
        "--dpi-desync-fake-discord",
        "--dpi-desync-fake-http",
        "--dpi-desync-fake-quic",
        "--dpi-desync-fake-stun",
        "--dpi-desync-fake-tls",
        "--dpi-desync-fake-unknown",
        "--dpi-desync-fake-unknown-udp",
        "--dpi-desync-fakedsplit-pattern",
        "--dpi-desync-split-seqovl-pattern",
    }
)

USER_LIST_DEFAULTS = {
    "ipset-exclude-user.txt": "203.0.113.113/32\n",
    "list-general-user.txt": "# Never leave this file empty\ndomain.example.abc\n",
    "list-exclude-user.txt": "domain.example.abc\n",
}

TEST_PROFILES: tuple[tuple[str, list[str]], ...] = (
    ("HTTP", ["--http1.1"]),
    ("TLS1.2", ["--tlsv1.2", "--tls-max", "1.2"]),
    ("TLS1.3", ["--tlsv1.3", "--tls-max", "1.3"]),
)

_SSL_MARKERS = (
    "could not resolve host",
    "certificate",
    "self signed",
    "self-signed",
    "unable to get local issuer certificate",
)
_UNSUP_MARKERS = (
    "does not support",
    "not supported",
    "unsupported protocol",
    "unsupported option",
    "unsupported feature",
    "schannel",
    "unrecognized option",
    "unknown option",
)

_VAR_RE = re.compile(r"%([^%]+)%")
_START_RE = re.compile(r'^\s*start\s+"[^"]*"\s+(?:/\w+\s+)*"([^"]+)"\s*(.*)$', re.IGNORECASE | re.DOTALL)
_TARGET_RE = re.compile(r'^\s*([A-Za-z0-9_]+)\s*=\s*"([^"]+)"\s*$')
_RANGE_RE = re.compile(r"^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$")
_CIDR_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?$")


class ZapretError(RuntimeError):
    """Ошибка разбора стратегии или запуска zapret."""


# ---------------------------------------------------------------------------
# Разбор стратегий (general*.bat) и целей теста
# ---------------------------------------------------------------------------
def _with_sep(path: str | Path) -> str:
    text = str(path)
    return text if text.endswith(("\\", "/")) else text + os.sep


def extract_winws_command(bat_text: str) -> str:
    """Возвращает склеенную команду ``start ... winws.exe ...`` из bat-файла."""
    lines = bat_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start_index = None
    for index, line in enumerate(lines):
        if re.match(r"\s*start\b", line, re.IGNORECASE) and "winws.exe" in line.lower():
            start_index = index
            break
    if start_index is None:
        raise ZapretError("В стратегии не найдена команда запуска winws.exe")
    parts: list[str] = []
    for line in lines[start_index:]:
        stripped = line.rstrip()
        if stripped.endswith("^"):
            parts.append(stripped[:-1] + " ")
            continue
        parts.append(stripped)
        break
    return "".join(parts).strip()


def _expand_vars(text: str, variables: dict[str, str]) -> str:
    lowered = {key.lower(): value for key, value in variables.items()}

    def repl(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        if key in lowered:
            return lowered[key]
        raise ZapretError(f"Неизвестная переменная %{match.group(1)}% в стратегии")

    return _VAR_RE.sub(repl, text)


def _tokenize_args(text: str) -> list[str]:
    """Разбивает аргументы как cmd.exe: кавычки группируют, ``^`` экранирует символ вне кавычек."""
    tokens: list[str] = []
    buf: list[str] = []
    in_quote = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "^" and not in_quote and index + 1 < length:
            # Например, --dpi-desync-fake-tls=^! в bat превращается в --dpi-desync-fake-tls=!
            buf.append(text[index + 1])
            index += 2
            continue
        if char == '"':
            in_quote = not in_quote
            index += 1
            continue
        if char.isspace() and not in_quote:
            if buf:
                tokens.append("".join(buf))
                buf = []
            index += 1
            continue
        buf.append(char)
        index += 1
    if in_quote:
        raise ZapretError("Незакрытая кавычка в команде стратегии")
    if buf:
        tokens.append("".join(buf))
    return tokens


def parse_bat_strategy(
    bat_text: str,
    *,
    bin_dir: str | Path,
    lists_dir: str | Path,
    game_filter_tcp: str = "12",
    game_filter_udp: str = "12",
) -> list[str]:
    """Извлекает аргументы ``winws.exe`` из текста ``general*.bat``."""
    command = extract_winws_command(bat_text)
    match = _START_RE.match(command)
    if not match:
        raise ZapretError("Не удалось разобрать команду запуска winws.exe")
    args_text = _expand_vars(
        match.group(2),
        {
            "BIN": _with_sep(bin_dir),
            "LISTS": _with_sep(lists_dir),
            "GameFilterTCP": str(game_filter_tcp),
            "GameFilterUDP": str(game_filter_udp),
        },
    )
    args = _tokenize_args(args_text)
    if not args:
        raise ZapretError("В стратегии нет аргументов winws.exe")
    return args


# Эти опции winws принимает и как файл, и как встроенные данные:
# ``[+ofs]@<файл>``, ``0xHEX`` (а fake-tls ещё и ``![+offset]``).
DATA_OPTIONS = frozenset(
    {
        "--dpi-desync-fake-http",
        "--dpi-desync-fake-tls",
        "--dpi-desync-fake-unknown",
        "--dpi-desync-fake-unknown-udp",
        "--dpi-desync-fake-quic",
        "--dpi-desync-fake-discord",
        "--dpi-desync-fake-stun",
        "--dpi-desync-fakedsplit-pattern",
        "--dpi-desync-split-seqovl-pattern",
    }
)
_HEX_PATTERN_RE = re.compile(r"^0x[0-9a-f]+(?:,0x[0-9a-f]+)*$", re.IGNORECASE)


def _is_inline_data(opt: str, value: str) -> bool:
    """True, если значение опции — не путь к файлу, а hex-паттерн или ``!``-шаблон."""
    text = value.strip()
    if _HEX_PATTERN_RE.match(text):
        return True
    if opt == "--dpi-desync-fake-tls" and text.startswith("!"):
        return True
    return False


def validate_strategy_args(args: list[str]) -> None:
    """Проверяет, что все файлы, на которые ссылается стратегия, существуют."""
    for token in args:
        if not token.startswith("--") or "=" not in token:
            continue
        opt, value = token.split("=", 1)
        if not value or opt not in FILE_OPTIONS:
            continue
        if opt in DATA_OPTIONS and _is_inline_data(opt, value):
            continue
        path = value.split("@", 1)[1] if opt in DATA_OPTIONS and "@" in value else value
        if not Path(path).is_file():
            raise ZapretError(f"Не найден файл для {opt}: {value}")


def read_game_filter(data_root: Path | None, package_dir: Path | None) -> tuple[str, str]:
    """Возвращает (GameFilterTCP, GameFilterUDP) по ``utils/game_filter.enabled``."""
    text = ""
    for base in (data_root, package_dir):
        if base is None:
            continue
        flag = Path(base) / "utils" / "game_filter.enabled"
        if flag.is_file():
            try:
                text = flag.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            break
    if not text.strip():
        return "12", "12"
    mode = ""
    tcp_candidate = ""
    udp_candidate = ""
    for raw in text.splitlines():
        if "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "mode":
            mode = value.lower()
        elif key == "all":
            mode = "all"
        elif key == "udp":
            if value:
                udp_candidate = value.replace(" ", "")
            else:
                mode = "udp"
        elif key == "tcp":
            if value:
                tcp_candidate = value.replace(" ", "")
            else:
                mode = "tcp"
    tcp_range = tcp_candidate if tcp_candidate and _RANGE_RE.match(tcp_candidate) else "1024-65535"
    udp_range = udp_candidate if udp_candidate and _RANGE_RE.match(udp_candidate) else "1024-65535"
    if mode == "all":
        return tcp_range, udp_range
    if mode == "tcp":
        return tcp_range, "12"
    if mode == "udp":
        return "12", udp_range
    return "12", "12"


@dataclass(frozen=True)
class Target:
    name: str
    url: str = ""
    ping: str = ""


def parse_targets(path: Path) -> list[Target]:
    targets: list[Target] = []
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return targets
    for line in text.splitlines():
        match = _TARGET_RE.match(line)
        if not match:
            continue
        name, value = match.group(1), match.group(2).strip()
        if value.upper().startswith("PING:"):
            targets.append(Target(name=name, ping=value.split(":", 1)[1].strip()))
        else:
            host = re.sub(r"^https?://", "", value, flags=re.IGNORECASE).split("/", 1)[0]
            targets.append(Target(name=name, url=value, ping=host))
    return targets


def strategy_sort_key(name: str) -> tuple[str, str]:
    """Порядок как в test zapret.ps1: числа в имени дополняются нулями."""
    return (re.sub(r"(\d+)", lambda m: m.group(1).zfill(8), name.lower()), name.lower())


# ---------------------------------------------------------------------------
# Скоринг и кэш
# ---------------------------------------------------------------------------
@dataclass
class StrategyResult:
    name: str
    started: bool = False
    ok: int = 0
    errors: int = 0
    unsup: int = 0
    ping_ok: int = 0
    ping_fail: int = 0
    error: str = ""

    def merge(self, other: "StrategyResult") -> None:
        self.ok += other.ok
        self.errors += other.errors
        self.unsup += other.unsup
        self.ping_ok += other.ping_ok
        self.ping_fail += other.ping_fail

    def score(self) -> tuple[int, int]:
        return (self.ok, self.ping_ok)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StrategyResult":
        return cls(
            name=str(data.get("name") or ""),
            started=bool(data.get("started")),
            ok=int(data.get("ok") or 0),
            errors=int(data.get("errors") or 0),
            unsup=int(data.get("unsup") or 0),
            ping_ok=int(data.get("ping_ok") or 0),
            ping_fail=int(data.get("ping_fail") or 0),
            error=str(data.get("error") or ""),
        )


def select_best(results: list[StrategyResult]) -> StrategyResult | None:
    """Победитель: больше всего OK, при равенстве — больше Ping OK (как в Flowseal)."""
    best: StrategyResult | None = None
    for res in results:
        if not res.started:
            continue
        if best is None or res.score() > best.score():
            best = res
    return best


def parse_cache(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return parse_cache({})
    results: list[StrategyResult] = []
    for item in raw.get("results") or []:
        if isinstance(item, dict) and item.get("name"):
            results.append(StrategyResult.from_dict(item))
    try:
        updated_at = float(raw.get("updated_at") or 0.0)
    except (TypeError, ValueError):
        updated_at = 0.0
    return {
        "version": CACHE_VERSION,
        "package_version": str(raw.get("package_version") or ""),
        "updated_at": updated_at,
        "best": str(raw.get("best") or ""),
        "results": [res.to_dict() for res in results],
        "targets_ok": int(raw.get("targets_ok") or 0),
    }


def build_cache(results: list[StrategyResult], *, package_version: str = PACKAGE_VERSION, now: float | None = None) -> dict[str, Any]:
    best = select_best(results)
    return parse_cache(
        {
            "version": CACHE_VERSION,
            "package_version": package_version,
            "updated_at": time.time() if now is None else now,
            "best": best.name if best else "",
            "results": [res.to_dict() for res in results],
            "targets_ok": sum(1 for res in results if res.started),
        }
    )


def choose_strategy(cache: dict[str, Any], available: list[str], default: str = DEFAULT_STRATEGY) -> str:
    best = str(cache.get("best") or "")
    if best and best in available:
        return best
    if default in available:
        return default
    return available[0] if available else ""


def cache_is_stale(cache: dict[str, Any], days: int, *, now: float | None = None) -> bool:
    """Пора ли перепроверять стратегию: ``days <= 0`` — никогда."""
    days = int(days or 0)
    if days <= 0:
        return False
    updated_at = float(cache.get("updated_at") or 0.0)
    if updated_at <= 0.0:
        return True
    current = time.time() if now is None else now
    return (current - updated_at) >= days * 86400.0


# ---------------------------------------------------------------------------
# Процессы winws.exe
# ---------------------------------------------------------------------------
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _same_path(first: str | Path, second: str | Path) -> bool:
    try:
        a = os.path.normcase(os.path.abspath(str(first)))
        b = os.path.normcase(os.path.abspath(str(second)))
        return a == b
    except Exception:
        return False


def list_winws_processes() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            info = proc.info or {}
            if str(info.get("name") or "").lower() != "winws.exe":
                continue
            items.append({"pid": int(info.get("pid") or 0), "exe": str(info.get("exe") or "")})
        except Exception:
            continue
    return items


def split_winws_processes(processes: list[dict[str, Any]], our_exe: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Делит процессы winws.exe на наши (из native/zapret/bin) и чужие."""
    ours: list[dict[str, Any]] = []
    foreign: list[dict[str, Any]] = []
    for item in processes:
        exe = str(item.get("exe") or "")
        if exe and _same_path(exe, our_exe):
            ours.append(item)
        else:
            foreign.append(item)
    return ours, foreign


def _spawn_winws(exe: Path, args: list[str], *, cwd: Path | None = None) -> subprocess.Popen:
    env = os.environ.copy()
    env["NO_UPDATE_CHECK"] = "1"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        [str(exe), *args],
        cwd=str(cwd or exe.parent),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def _stop_proc(proc: subprocess.Popen | None, timeout: float = 2.0) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=timeout)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=timeout)
            except Exception:
                pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass


def _kill_pid(pid: int, timeout: float = 2.0) -> None:
    try:
        proc = psutil.Process(int(pid))
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except psutil.TimeoutExpired:
            proc.kill()
    except Exception:
        pass


def _wait_winws_ready(proc: subprocess.Popen, timeout: float = READY_CHECK_SECONDS) -> bool:
    """Ждёт, пока winws проработает достаточно долго, чтобы не упасть на старте."""
    started = time.monotonic()
    while True:
        if proc.poll() is not None:
            return False
        elapsed = time.monotonic() - started
        if elapsed >= READY_STABLE_SECONDS:
            return True
        if elapsed >= timeout:
            return proc.poll() is None
        time.sleep(0.05)


def _curl_executable() -> str:
    if os.name == "nt":
        system_curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
        if system_curl.is_file():
            return str(system_curl)
    return shutil.which("curl.exe") or shutil.which("curl") or "curl"


def _run_capture(
    cmd: list[str],
    *,
    timeout: float,
    cancel_event: threading.Event | None = None,
) -> tuple[int, str, str] | None:
    """Запускает процесс без окна и умеет прерывать его по cancel_event/timeout.

    Возвращает ``(returncode, stdout, stderr)`` либо ``None`` при отмене/ошибке запуска.
    """
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return None
    deadline = time.monotonic() + max(0.1, timeout)
    cancelled = False
    while True:
        code = proc.poll()
        if code is not None:
            break
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass
        try:
            proc.communicate(timeout=0.5)
        except Exception:
            pass
        return None
    try:
        stdout, stderr = proc.communicate(timeout=1.0)
    except Exception:
        stdout, stderr = b"", b""
    if cancelled:
        return None
    return (
        int(proc.returncode if proc.returncode is not None else -1),
        (stdout or b"").decode("utf-8", errors="replace"),
        (stderr or b"").decode("utf-8", errors="replace"),
    )


def _ping_ok(host: str, cancel_event: threading.Event | None = None) -> bool:
    if not host:
        return False
    result = _run_capture(
        ["ping", "-n", "1", "-w", str(PING_TIMEOUT_MS), host],
        timeout=4.0,
        cancel_event=cancel_event,
    )
    return bool(result is not None and result[0] == 0)


def check_url_target(
    curl: str,
    url: str,
    *,
    timeout: float = TARGET_TIMEOUT_SECONDS,
    cancel_event: threading.Event | None = None,
) -> StrategyResult:
    """Три проверки curl (HTTP/1.1, TLS 1.2, TLS 1.3) — логика как в test zapret.ps1."""
    result = StrategyResult(name="")
    if not url:
        return result
    base_args = [
        "-I",
        "-s",
        "-m",
        str(int(timeout)),
        "--connect-timeout",
        str(min(CONNECT_TIMEOUT_SECONDS, int(timeout))),
        "-o",
        "NUL",
        "-w",
        "%{http_code}",
        "--show-error",
    ]
    for _label, profile_args in TEST_PROFILES:
        if cancel_event is not None and cancel_event.is_set():
            break
        completed = _run_capture(
            [curl, *base_args, *profile_args, url],
            timeout=timeout + 3.0,
            cancel_event=cancel_event,
        )
        if completed is None:
            if cancel_event is not None and cancel_event.is_set():
                break
            result.errors += 1
            continue
        code, _stdout, stderr_raw = completed
        stderr = (stderr_raw or "").lower()
        if any(marker in stderr for marker in _SSL_MARKERS):
            result.errors += 1
        elif code == 35 or any(marker in stderr for marker in _UNSUP_MARKERS):
            result.unsup += 1
        elif code == 0:
            result.ok += 1
        else:
            result.errors += 1
    return result


def _check_target(
    curl: str,
    target: Target,
    *,
    timeout: float = TARGET_TIMEOUT_SECONDS,
    cancel_event: threading.Event | None = None,
) -> StrategyResult:
    res = StrategyResult(name=target.name)
    if target.url:
        res.merge(check_url_target(curl, target.url, timeout=timeout, cancel_event=cancel_event))
    if target.ping and not (cancel_event is not None and cancel_event.is_set()):
        if _ping_ok(target.ping, cancel_event):
            res.ping_ok += 1
        else:
            res.ping_fail += 1
    return res


def run_target_checks(
    targets: list[Target],
    *,
    timeout: float = TARGET_TIMEOUT_SECONDS,
    max_workers: int | None = None,
    cancel_event: threading.Event | None = None,
) -> StrategyResult:
    """Параллельно проверяет цели и суммирует результаты."""
    total = StrategyResult(name="")
    if not targets or (cancel_event is not None and cancel_event.is_set()):
        return total
    curl = _curl_executable()
    workers = max_workers or min(MAX_WORKERS, max(4, (os.cpu_count() or 4) * 2))
    workers = max(1, min(workers, len(targets)))
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="zapret-check")
    try:
        futures = [
            pool.submit(_check_target, curl, target, timeout=timeout, cancel_event=cancel_event)
            for target in targets
        ]
        for future in concurrent.futures.as_completed(futures):
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                total.merge(future.result())
            except Exception as exc:  # pragma: no cover - защита от неожиданных ошибок curl
                log.debug("Ошибка проверки цели zapret: %s", exc)
                total.errors += 1
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return total


def discover_strategies(package_dir: Path) -> list[str]:
    try:
        names = [item.name for item in Path(package_dir).glob("general*.bat") if item.is_file()]
    except OSError:
        return []
    return sorted(names, key=strategy_sort_key)


def run_test_sync(
    *,
    package_dir: Path,
    lists_dir: Path,
    data_root: Path,
    targets: list[Target],
    progress_cb: Callable[[int, int, str, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    ready_timeout: float = READY_CHECK_SECONDS,
) -> dict[str, Any]:
    """Перебирает все стратегии: запускает winws, проверяет цели, останавливает.

    Возвращает ``{"cancelled": bool, "best": str, "results": [StrategyResult, ...]}``.
    """
    exe = Path(package_dir) / "bin" / "winws.exe"
    bin_dir = exe.parent
    strategies = discover_strategies(package_dir)
    game_filter_tcp, game_filter_udp = read_game_filter(data_root, package_dir)
    results: list[StrategyResult] = []
    cancelled = False
    total = len(strategies)
    log.info("Проверка стратегий zapret: %s шт., целей %s", total, len(targets))
    for index, name in enumerate(strategies):
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        current = StrategyResult(name=name)
        if progress_cb is not None:
            progress_cb(index, total, name, select_best(results).name if select_best(results) else "")
        proc: subprocess.Popen | None = None
        try:
            bat_text = (Path(package_dir) / name).read_text(encoding="utf-8-sig", errors="replace")
            args = parse_bat_strategy(
                bat_text,
                bin_dir=bin_dir,
                lists_dir=lists_dir,
                game_filter_tcp=game_filter_tcp,
                game_filter_udp=game_filter_udp,
            )
            validate_strategy_args(args)
            proc = _spawn_winws(exe, args, cwd=bin_dir)
            if _wait_winws_ready(proc, timeout=ready_timeout):
                current.started = True
                current.merge(run_target_checks(targets, cancel_event=cancel_event))
            else:
                current.started = False
                current.error = "winws.exe завершился при запуске"
        except ZapretError as exc:
            current.error = str(exc)
            log.warning("Стратегия %s пропущена: %s", name, exc)
        except Exception as exc:
            current.error = str(exc)
            log.exception("Ошибка проверки стратегии %s", name)
        finally:
            _stop_proc(proc)
            time.sleep(0.15)
        results.append(current)
        best = select_best(results)
        if progress_cb is not None:
            progress_cb(index + 1, total, name, best.name if best else "")
    best = select_best(results)
    summary = {
        "cancelled": cancelled,
        "best": best.name if best else "",
        "results": results,
    }
    log.info(
        "Проверка стратегий завершена: %s, лучшая — %s",
        "отменена" if cancelled else "успешно",
        summary["best"] or "не выбрана",
    )
    return summary


# ---------------------------------------------------------------------------
# Контроллер для UI
# ---------------------------------------------------------------------------
def _int_value(value: Any, default: int, minimum: int = 0, maximum: int = 100000) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


class ZapretController:
    """Управляет запуском winws.exe, проверкой стратегий и обновлением списков."""

    def __init__(self, package_dir: Path | None = None, data_root: Path | None = None) -> None:
        self._package = Path(package_dir) if package_dir is not None else None
        self._data_root = Path(data_root) if data_root is not None else None
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._active = ""
        self._started_at = 0.0
        self._lists_prepared = False
        self._test_thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._test_running = False
        self._test_restart = False
        self._test_progress: dict[str, Any] = {}
        self._test_result: dict[str, Any] | None = None
        self._last_message = ""
        self._last_error = ""

    # ---------- пути ----------
    def package_dir(self) -> Path | None:
        if self._package is not None:
            return self._package
        candidates: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "native" / "zapret")
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            candidates.extend(
                [
                    exe_dir / "native" / "zapret",
                    exe_dir / "_internal" / "native" / "zapret",
                ]
            )
        candidates.append(Path(__file__).resolve().parents[2] / "native" / "zapret")
        for candidate in candidates:
            try:
                if (candidate / "bin" / "winws.exe").is_file() and (candidate / "lists").is_dir():
                    return candidate
            except OSError:
                continue
        return None

    def data_root(self) -> Path:
        root = self._data_root if self._data_root is not None else core_paths.data_dir() / "internet" / "zapret"
        root.mkdir(parents=True, exist_ok=True)
        return root

    def lists_dir(self) -> Path:
        return self.data_root() / "lists"

    def cache_file(self) -> Path:
        return self.data_root() / "strategy.json"

    def available(self) -> bool:
        package = self.package_dir()
        return bool(package and (package / "bin" / "winws.exe").is_file() and self.strategies())

    def strategies(self) -> list[str]:
        package = self.package_dir()
        return discover_strategies(package) if package else []

    def targets(self) -> list[Target]:
        package = self.package_dir()
        if package is None:
            return []
        return parse_targets(package / "utils" / "targets.txt")

    # ---------- списки ----------
    def ensure_lists(self) -> Path:
        """Готовит рабочие списки в данных: статические — из пакета, пользовательские — не трогает."""
        package = self.package_dir()
        if package is None:
            raise ZapretError("Компоненты zapret не найдены")
        target = self.lists_dir()
        existed = target.is_dir()
        target.mkdir(parents=True, exist_ok=True)
        source = package / "lists"
        if not existed:
            # Каталог удалили (или чистый профиль) — статические списки копируем заново.
            self._lists_prepared = False
        if not self._lists_prepared:
            if source.is_dir():
                for item in source.iterdir():
                    if not item.is_file():
                        continue
                    name = item.name
                    dest = target / name
                    if name.endswith("-user.txt") or name == "ipset-all.txt":
                        if not dest.exists():
                            shutil.copy2(item, dest)
                        continue
                    shutil.copy2(item, dest)
            self._lists_prepared = True
        for name, content in USER_LIST_DEFAULTS.items():
            dest = target / name
            if not dest.exists():
                try:
                    dest.write_text(content, encoding="utf-8")
                except OSError:
                    pass
        return target

    # ---------- кэш ----------
    def load_cache(self) -> dict[str, Any]:
        path = self.cache_file()
        if not path.is_file():
            return parse_cache({})
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            log.warning("Не удалось прочитать кэш стратегий zapret: %s", exc)
            return parse_cache({})
        return parse_cache(raw)

    def save_cache(self, cache: dict[str, Any]) -> None:
        path = self.cache_file()
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("Не удалось сохранить кэш стратегий zapret: %s", exc)

    def best_strategy(self) -> str:
        return choose_strategy(self.load_cache(), self.strategies())

    def recheck_due(self, days: int) -> bool:
        return cache_is_stale(self.load_cache(), days)

    # ---------- процессы ----------
    def our_exe(self) -> Path | None:
        package = self.package_dir()
        return package / "bin" / "winws.exe" if package else None

    def foreign_processes(self) -> list[dict[str, Any]]:
        exe = self.our_exe()
        if exe is None:
            return []
        _ours, foreign = split_winws_processes(list_winws_processes(), exe)
        return foreign

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            pid = getattr(proc, "pid", "?")
            _stop_proc(proc)
            log.info("zapret остановлен (PID %s)", pid)
        self._active = ""
        self._started_at = 0.0
        exe = self.our_exe()
        if exe is not None:
            ours, _foreign = split_winws_processes(list_winws_processes(), exe)
            for item in ours:
                log.info("Завершаю оставшийся процесс winws.exe (PID %s)", item.get("pid"))
                _kill_pid(int(item.get("pid") or 0))

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def active_strategy(self) -> str:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self._active
            return ""

    def start(self, strategy: str | None = None) -> tuple[bool, str]:
        with self._lock:
            if self._test_running:
                return False, "Идёт проверка стратегий — дождитесь завершения или отмените её"
            package = self.package_dir()
            if package is None or not (package / "bin" / "winws.exe").is_file():
                return False, "Компоненты zapret не найдены (native/zapret)"
            if not is_admin():
                return False, "Для запуска zapret нужны права администратора"
            self._stop_locked()
            foreign = self.foreign_processes()
            if foreign:
                pids = ", ".join(str(item.get("pid")) for item in foreign[:3])
                return False, f"Обнаружен другой winws.exe (PID {pids}). Отключите службу zapret, чтобы использовать встроенный"
            available = self.strategies()
            if not available:
                return False, "В native/zapret не найдено ни одной стратегии general*.bat"
            name = str(strategy or "").strip() or self.best_strategy()
            if name not in available:
                name = choose_strategy({}, available)
            exe = package / "bin" / "winws.exe"
            try:
                lists = self.ensure_lists()
                game_filter_tcp, game_filter_udp = read_game_filter(self.data_root(), package)
                bat_text = (package / name).read_text(encoding="utf-8-sig", errors="replace")
                args = parse_bat_strategy(
                    bat_text,
                    bin_dir=exe.parent,
                    lists_dir=lists,
                    game_filter_tcp=game_filter_tcp,
                    game_filter_udp=game_filter_udp,
                )
                validate_strategy_args(args)
                proc = _spawn_winws(exe, args, cwd=exe.parent)
            except ZapretError as exc:
                return False, str(exc)
            except OSError as exc:
                return False, f"Не удалось запустить winws.exe: {exc}"
            if not _wait_winws_ready(proc):
                code = proc.poll()
                _stop_proc(proc)
                return False, f"Стратегия «{name}» не запустилась (код winws.exe: {code})"
            self._proc = proc
            self._active = name
            self._started_at = time.time()
            log.info("zapret запущен: %s (PID %s)", name, proc.pid)
            return True, f"zapret запущен: {name}"

    def stop(self) -> None:
        with self._lock:
            if self._test_running:
                self._cancel.set()
                self._test_restart = False
            was = self._proc is not None or self._active
            self._stop_locked()
            if was:
                log.info("zapret выключен")

    def restart(self, strategy: str | None = None) -> tuple[bool, str]:
        with self._lock:
            self._stop_locked()
        return self.start(strategy)

    # ---------- проверка стратегий ----------
    def is_testing(self) -> bool:
        with self._lock:
            return self._test_running

    def test_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._test_running,
                "progress": dict(self._test_progress),
                "result": self._test_result,
            }

    def start_test(
        self,
        *,
        restart_after: bool = True,
        reason: str = "manual",
        progress_cb: Callable[[dict[str, Any]], None] | None = None,
        done_cb: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[bool, str]:
        with self._lock:
            if self._test_running or (self._test_thread is not None and self._test_thread.is_alive()):
                return False, "Проверка стратегий уже идёт"
            package = self.package_dir()
            if package is None or not self.available():
                return False, "Компоненты zapret не найдены (native/zapret)"
            if not is_admin():
                return False, "Для проверки стратегий нужны права администратора"
            foreign = self.foreign_processes()
            if foreign:
                pids = ", ".join(str(item.get("pid")) for item in foreign[:3])
                return False, f"Обнаружен другой winws.exe (PID {pids}). Отключите службу zapret, чтобы проверить встроенные стратегии"
            self._cancel.clear()
            self._test_running = True
            self._test_result = None
            self._test_restart = bool(restart_after)
            previous = self.active_strategy() or self.best_strategy()
            self._test_progress = {"done": 0, "total": len(self.strategies()), "current": "", "best": ""}
            self._stop_locked()
            thread = threading.Thread(
                target=self._test_worker,
                args=(previous, reason, progress_cb, done_cb),
                name="slotar-zapret-test",
                daemon=True,
            )
            self._test_thread = thread
            thread.start()
            return True, "Проверка стратегий запущена"

    def _test_worker(
        self,
        previous: str,
        reason: str,
        progress_cb: Callable[[dict[str, Any]], None] | None,
        done_cb: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        package = self.package_dir()
        result: dict[str, Any] = {"cancelled": True, "best": "", "results": [], "reason": reason, "previous": previous}
        try:
            if package is not None:
                lists = self.ensure_lists()
                targets = self.targets()

                def on_progress(done: int, total: int, current: str, best: str) -> None:
                    with self._lock:
                        self._test_progress = {"done": done, "total": total, "current": current, "best": best}
                        payload = dict(self._test_progress)
                    if progress_cb is not None:
                        try:
                            progress_cb(payload)
                        except Exception:
                            pass

                raw = run_test_sync(
                    package_dir=package,
                    lists_dir=lists,
                    data_root=self.data_root(),
                    targets=targets,
                    progress_cb=on_progress,
                    cancel_event=self._cancel,
                )
                results: list[StrategyResult] = list(raw.get("results") or [])
                result = {
                    "cancelled": bool(raw.get("cancelled")),
                    "best": str(raw.get("best") or ""),
                    "results": [res.to_dict() for res in results],
                    "reason": reason,
                    "previous": previous,
                }
                if results and not result["cancelled"]:
                    cache = build_cache(results)
                    self.save_cache(cache)
                    if not result["best"]:
                        result["best"] = cache.get("best") or ""
        except Exception as exc:
            log.exception("Проверка стратегий zapret завершилась ошибкой")
            result["error"] = str(exc)
        with self._lock:
            self._test_running = False
            self._test_progress = {**self._test_progress, "done": self._test_progress.get("total", 0), "current": ""}
        restart = False
        with self._lock:
            restart = self._test_restart
        restart_message = ""
        if restart:
            target = previous if result.get("cancelled") else (result.get("best") or previous)
            if target:
                ok, message = self.start(target)
                restart_message = message
                result["restarted"] = ok
                if not ok and previous and target != previous:
                    ok_prev, message_prev = self.start(previous)
                    result["restarted"] = ok_prev
                    restart_message = message_prev
        result["message"] = restart_message
        with self._lock:
            self._test_result = result
        log.info(
            "Проверка стратегий zapret: причина=%s, отменена=%s, лучшая=%s, %s",
            reason,
            result.get("cancelled"),
            result.get("best") or "-",
            restart_message or "без перезапуска",
        )
        if done_cb is not None:
            try:
                done_cb(result)
            except Exception:
                pass

    def cancel_test(self) -> None:
        with self._lock:
            if self._test_running:
                # _test_restart не сбрасываем: при отмене вернём прежнюю запущенную стратегию.
                self._cancel.set()

    # ---------- обновление списков ----------
    def update_lists(self, *, timeout: float = 60.0) -> tuple[bool, str]:
        with self._lock:
            if self._test_running:
                return False, "Идёт проверка стратегий — дождитесь завершения или отмените её"
            running = self._proc is not None and self._proc.poll() is None
            active = (self._active or "") if running else ""
            if running:
                # winws.exe держит файлы списков открытыми — останавливаем перед заменой.
                self._stop_locked()
        try:
            lists = self.ensure_lists()
        except ZapretError as exc:
            if running and active:
                self.start(active)
            return False, str(exc)

        def restore() -> str:
            if not (running and active):
                return ""
            ok_restart, restart_message = self.start(active)
            if ok_restart:
                return "; " + restart_message
            return f"; перезапуск не удался: {restart_message}"

        target = lists / "ipset-all.txt"
        tmp = lists / "ipset-all.download.txt"
        lines: list[str] = []
        success = False
        message = ""
        try:
            ok = _download_file(IPSET_URL, tmp, timeout=timeout)
            if not ok:
                message = "Не удалось скачать список ipset"
            else:
                text = tmp.read_text(encoding="utf-8", errors="replace")
                lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
                valid = sum(1 for line in lines[:200] if _CIDR_RE.match(line))
                if len(lines) < 50 or valid < min(50, len(lines[:200])) or any("<html" in line.lower() for line in lines[:20]):
                    message = "Скачанный список ipset выглядит повреждённым"
                else:
                    os.replace(tmp, target)
                    success = True
        except OSError as exc:
            message = f"Не удалось обновить список: {exc}"
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        if not success:
            message += restore()
            return False, message
        log.info("Список ipset обновлён: %s адресов", len(lines))
        message = f"Список ipset обновлён: {len(lines)} адресов" + restore()
        return True, message

    # ---------- завершение ----------
    def shutdown(self) -> None:
        with self._lock:
            if self._test_running:
                self._cancel.set()
                self._test_restart = False
        thread = self._test_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        with self._lock:
            if thread is None or not thread.is_alive():
                self._test_running = False
            self._stop_locked()


def _download_file(url: str, target: Path, *, timeout: float = 60.0) -> bool:
    curl = _curl_executable()
    if curl:
        try:
            completed = subprocess.run(
                [
                    curl,
                    "-L",
                    "-f",
                    "-s",
                    "--connect-timeout",
                    "15",
                    "--max-time",
                    str(int(timeout)),
                    "-A",
                    "Slotar",
                    "-o",
                    str(target),
                    url,
                ],
                capture_output=True,
                timeout=timeout + 10.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if completed.returncode == 0 and target.is_file() and target.stat().st_size > 0:
                return True
        except Exception as exc:
            log.warning("curl не скачал список (%s), пробую напрямую", exc)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Slotar"})
        with urllib.request.urlopen(request, timeout=timeout) as response, target.open("wb") as handle:
            shutil.copyfileobj(response, handle)
        return target.is_file() and target.stat().st_size > 0
    except Exception as exc:
        log.warning("Не удалось скачать %s: %s", url, exc)
        return False
