"""Встроенный локальный MTProto-прокси для Telegram (TgWsProxy, MIT).

Используется ядро Flowseal/tg-ws-proxy v1.12.0 (``vendor/tgwsproxy/tgws_core``).
Прокси запускается внутри процесса Slotar в отдельном потоке с asyncio-циклом:
без второго трея, без окон первого запуска и без проверки обновлений.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

from core.logger import get_logger

log = get_logger("tgwsproxy")

UPSTREAM_VERSION = "1.12.0"
RUNTIME_LOGGER = "tg-mtproto-proxy"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 1443
DEFAULT_DC_IP = ["2:149.154.167.220", "4:149.154.167.220"]
DEFAULT_BUF_KB = 256
DEFAULT_POOL_SIZE = 4
READY_TIMEOUT_SECONDS = 3.0

_vendor_dir: Path | None = None
_core_lock = threading.Lock()
_logging_configured = False


def vendor_dir(*, explicit: Path | None = None) -> Path | None:
    """Возвращает каталог vendor/tgwsproxy (рядом с исходниками или в сборке)."""
    global _vendor_dir
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(Path(explicit))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "vendor" / "tgwsproxy")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend(
            [
                exe_dir / "vendor" / "tgwsproxy",
                exe_dir / "_internal" / "vendor" / "tgwsproxy",
            ]
        )
    candidates.append(Path(__file__).resolve().parents[2] / "vendor" / "tgwsproxy")
    for candidate in candidates:
        try:
            if (candidate / "tgws_core" / "__init__.py").is_file():
                _vendor_dir = candidate
                return candidate
        except OSError:
            continue
    return None


def _ensure_vendor_path() -> Path | None:
    folder = vendor_dir()
    if folder is not None and str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    return folder


class _SlotarLogHandler(logging.Handler):
    """Переводит логи ядра прокси в лог Slotar (slotar.tgwsproxy)."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info:
                message += "\n" + logging.Formatter().formatException(record.exc_info)
            log.log(record.levelno, "%s", message)
        except Exception:
            pass


def configure_logging() -> None:
    global _logging_configured
    if _logging_configured:
        return
    proxy_logger = logging.getLogger(RUNTIME_LOGGER)
    proxy_logger.setLevel(logging.INFO)
    proxy_logger.propagate = False
    if not any(isinstance(h, _SlotarLogHandler) for h in proxy_logger.handlers):
        proxy_logger.addHandler(_SlotarLogHandler())
    folder = vendor_dir()
    if folder is not None and str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    try:
        from tgws_core.utils import DomainCensorFilter

        if not any(isinstance(f, DomainCensorFilter) for f in proxy_logger.filters):
            proxy_logger.addFilter(DomainCensorFilter())
    except Exception:
        pass
    for name in ("asyncio", "httpx", "httpcore", "h2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    _logging_configured = True


def _load_core() -> tuple[Any, Any]:
    """Импортирует vendored-ядро (лениво, чтобы не тормозить старт Slotar)."""
    configure_logging()
    with _core_lock:
        try:
            import tgws_core  # type: ignore
        except ImportError:
            folder = _ensure_vendor_path()
            if folder is None:
                raise RuntimeError("Не найдено ядро TgWsProxy (vendor/tgwsproxy/tgws_core)")
            import tgws_core  # type: ignore
        from tgws_core import config as core_config  # type: ignore
        from tgws_core import tg_ws_proxy as core_proxy  # type: ignore

        return core_config, core_proxy


def core_version() -> str:
    """Версия ядра из vendor/tgwsproxy/tgws_core/__init__.py без импорта тяжёлых модулей."""
    folder = vendor_dir()
    if folder is None:
        return ""
    try:
        text = (folder / "tgws_core" / "__init__.py").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    return match.group(1) if match else ""


# ---------------------------------------------------------------------------
# Конфигурация
# ---------------------------------------------------------------------------
def _int_value(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def normalize_secret(value: Any) -> str:
    text = str(value or "").strip().lower()
    if len(text) == 32:
        try:
            bytes.fromhex(text)
            return text
        except ValueError:
            pass
    return os.urandom(16).hex()


def normalize_dc_ip(value: Any) -> list[str]:
    if isinstance(value, str):
        items = [part.strip() for part in value.replace(";", ",").split(",")]
    elif isinstance(value, (list, tuple)):
        items = [str(part).strip() for part in value]
    else:
        items = []
    result: list[str] = []
    for item in items:
        if not item or ":" not in item:
            continue
        dc_text, ip_text = item.split(":", 1)
        try:
            dc = int(dc_text)
        except ValueError:
            continue
        ip_text = ip_text.strip()
        if dc <= 0 or not ip_text:
            continue
        result.append(f"{dc}:{ip_text}")
    return result or list(DEFAULT_DC_IP)


def normalize_config(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    host = str(data.get("host") or DEFAULT_HOST).strip() or DEFAULT_HOST
    if host not in ("127.0.0.1", "localhost", "0.0.0.0", "::1"):
        host = DEFAULT_HOST
    return {
        "host": host,
        "port": _int_value(data.get("port"), DEFAULT_PORT, 1, 65535),
        "secret": normalize_secret(data.get("secret")),
        "dc_ip": normalize_dc_ip(data.get("dc_ip")),
        "cfproxy": bool(data.get("cfproxy", True)),
        "h2": bool(data.get("h2", True)),
        "buf_kb": _int_value(data.get("buf_kb"), DEFAULT_BUF_KB, 4, 4096),
        "pool_size": _int_value(data.get("pool_size"), DEFAULT_POOL_SIZE, 0, 64),
    }


def default_config() -> dict[str, Any]:
    return normalize_config({})


def _link_host(host: str) -> str:
    if host == "0.0.0.0":
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(("8.8.8.8", 80))
                return str(sock.getsockname()[0])
        except OSError:
            return "127.0.0.1"
    return host


def proxy_url(cfg: dict[str, Any]) -> str:
    """Ссылка tg://proxy?... для Telegram Desktop."""
    normalized = normalize_config(cfg)
    link_host = _link_host(normalized["host"])
    return (
        f"tg://proxy?server={link_host}&port={normalized['port']}"
        f"&secret=dd{normalized['secret']}"
    )


# ---------------------------------------------------------------------------
# Сетевые проверки
# ---------------------------------------------------------------------------
def port_available(host: str, port: int) -> bool:
    """True, если порт можно занять (никто не слушает)."""
    family = socket.AF_INET6 if ":" in str(host) and host != "127.0.0.1" else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        bind_host = "127.0.0.1" if host == "localhost" else host
        sock.bind((bind_host, int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _describe_error(exc: BaseException, port: int) -> str:
    winerror = getattr(exc, "winerror", None)
    err_no = getattr(exc, "errno", None)
    if winerror in (10048, 10013) or err_no in (98, 48, 13):
        if winerror == 10013:
            return f"Нет доступа к порту {port} (порт зарезервирован системой)"
        return f"Порт {port} уже занят другим приложением (возможно, запущен старый TgWsProxy)"
    text = str(exc).strip()
    return text or exc.__class__.__name__


# ---------------------------------------------------------------------------
# Контроллер
# ---------------------------------------------------------------------------
class TgWsProxyController:
    """Запускает и останавливает локальный прокси внутри процесса Slotar."""

    def __init__(self, *, vendor: Path | None = None) -> None:
        self._explicit_vendor = vendor
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._async_stop: tuple[asyncio.AbstractEventLoop, asyncio.Event] | None = None
        self._stop_requested = threading.Event()
        self._lifecycle_version = 0
        self._cfg: dict[str, Any] = default_config()
        self._error = ""
        self._started_at = 0.0

    def configure(self, raw_cfg: Any) -> dict[str, Any]:
        """Запоминает нормализованный конфиг (применяется при следующем старте)."""
        cfg = normalize_config(raw_cfg)
        with self._lock:
            self._cfg = cfg
        return cfg

    def config(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._cfg)

    def link(self, raw_cfg: Any | None = None) -> str:
        cfg = normalize_config(raw_cfg) if raw_cfg is not None else self.config()
        try:
            return proxy_url(cfg)
        except Exception:
            host = cfg.get("host") or DEFAULT_HOST
            link_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
            return f"tg://proxy?server={link_host}&port={cfg['port']}&secret=dd{cfg['secret']}"

    def available(self) -> bool:
        if self._explicit_vendor is not None:
            return (self._explicit_vendor / "tgws_core" / "__init__.py").is_file()
        return vendor_dir() is not None or _core_importable()

    def is_running(self) -> bool:
        with self._lock:
            thread = self._thread
            if thread is None:
                return False
            if thread.is_alive() and not self._stop_requested.is_set():
                return True
            if not thread.is_alive():
                self._thread = None
            return False

    def last_error(self) -> str:
        with self._lock:
            return self._error

    def started_at(self) -> float:
        with self._lock:
            return self._started_at if self.is_running() else 0.0

    def _apply_to_core(self, core_config: Any, cfg: dict[str, Any]) -> None:
        try:
            dc_redirects = core_config.parse_dc_ip_list(list(cfg["dc_ip"]))
        except Exception as exc:
            raise RuntimeError(f"Некорректный список DC: {exc}") from exc
        pc = core_config.proxy_config
        pc.host = cfg["host"]
        pc.port = int(cfg["port"])
        pc.secret = cfg["secret"]
        pc.dc_redirects = dc_redirects
        pc.buffer_size = max(4, int(cfg["buf_kb"])) * 1024
        pc.pool_size = max(0, int(cfg["pool_size"]))
        pc.fallback_cfproxy = bool(cfg["cfproxy"])
        pc.cfproxy_h2_media = bool(cfg["h2"])
        pc.cfproxy_user_domains = []
        pc.cfproxy_worker_domains = []
        pc.force_test_dc = False
        pc.disable_secure = False
        pc.fake_tls_domain = ""
        pc.proxy_protocol = False

    def start(self, raw_cfg: Any | None = None) -> tuple[bool, str]:
        with self._lock:
            if raw_cfg is not None:
                self._cfg = normalize_config(raw_cfg)
            cfg = dict(self._cfg)
            if self._thread is not None and self._thread.is_alive() and not self._stop_requested.is_set():
                return True, f"Прокси уже запущен на {cfg['host']}:{cfg['port']}"
            try:
                core_config, core_proxy = _load_core_explicit(self._explicit_vendor)
            except Exception as exc:
                log.error("Не удалось загрузить ядро TgWsProxy: %s", exc)
                return False, f"Не удалось загрузить ядро TgWsProxy: {exc}"
            try:
                self._apply_to_core(core_config, cfg)
            except RuntimeError as exc:
                return False, str(exc)
            if not port_available(cfg["host"], cfg["port"]):
                message = (
                    f"Порт {cfg['port']} уже занят другим приложением "
                    "(возможно, запущен старый TgWsProxy)"
                )
                with self._lock:
                    self._error = message
                return False, message
            previous = self._thread
            self._lifecycle_version += 1
            version = self._lifecycle_version
            self._stop_requested.clear()
            self._error = ""
            thread = threading.Thread(
                target=self._worker,
                args=(core_proxy, cfg, version),
                name="slotar-tgwsproxy",
                daemon=True,
            )
            self._thread = thread
        if previous is not None and previous.is_alive():
            previous.join(timeout=3.0)
            if previous.is_alive():
                return False, "Предыдущий TgWsProxy ещё завершается — повторите попытку"
            if version != self._lifecycle_version:
                return False, "Запуск прокси отменён"
        thread.start()

        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if version != self._lifecycle_version:
                return False, "Запуск прокси отменён"
            if not thread.is_alive():
                with self._lock:
                    message = self._error or "Прокси завершился при запуске"
                return False, message
            if not port_available(cfg["host"], cfg["port"]):
                with self._lock:
                    self._started_at = time.time()
                log.info("TgWsProxy запущен на %s:%s", cfg["host"], cfg["port"])
                return True, f"TgWsProxy запущен на {cfg['host']}:{cfg['port']}"
            time.sleep(0.05)
        self._request_stop()
        message = "Прокси не начал слушать порт за отведённое время"
        with self._lock:
            self._error = message
        return False, message

    def _worker(self, core_proxy: Any, cfg: dict[str, Any], version: int) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stop_ev = asyncio.Event()
        with self._lock:
            if version != self._lifecycle_version:
                loop.close()
                return
            self._async_stop = (loop, stop_ev)
            if self._stop_requested.is_set():
                stop_ev.set()
        try:
            loop.run_until_complete(core_proxy._run(stop_event=stop_ev))
        except Exception as exc:
            message = _describe_error(exc, int(cfg.get("port") or DEFAULT_PORT))
            with self._lock:
                self._error = message
            log.error("TgWsProxy остановлен с ошибкой: %s", message)
        except BaseException as exc:  # pragma: no cover - защита потока от падения
            log.error("TgWsProxy: неожиданная ошибка потока: %r", exc)
        finally:
            try:
                pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            try:
                asyncio.set_event_loop(None)
            except Exception:
                pass
            try:
                loop.close()
            except Exception:
                pass
            with self._lock:
                if self._async_stop is not None and self._async_stop[0] is loop:
                    self._async_stop = None
                if self._thread is threading.current_thread():
                    self._thread = None
                self._started_at = 0.0

    def _request_stop(self) -> tuple[threading.Thread | None, int]:
        with self._lock:
            self._lifecycle_version += 1
            self._stop_requested.set()
            handle = self._async_stop
            thread = self._thread
            version = self._lifecycle_version
        if handle is not None:
            loop, stop_ev = handle
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(stop_ev.set)
            except RuntimeError:
                pass
        return thread, version

    def stop(self, timeout: float = 3.0) -> None:
        thread, _version = self._request_stop()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None
            if thread is not None and thread.is_alive():
                log.warning("Поток TgWsProxy не завершился за %.1f с", timeout)
            elif thread is not None:
                log.info("TgWsProxy остановлен")
            self._started_at = 0.0

    def restart(self, raw_cfg: Any | None = None) -> tuple[bool, str]:
        self.stop()
        return self.start(raw_cfg)

    def shutdown(self) -> None:
        self.stop(timeout=3.0)


def _core_importable() -> bool:
    try:
        import tgws_core  # type: ignore  # noqa: F401

        return True
    except Exception:
        return False


def _load_core_explicit(explicit: Path | None) -> tuple[Any, Any]:
    if explicit is None:
        return _load_core()
    if str(explicit) not in sys.path:
        sys.path.insert(0, str(explicit))
    configure_logging()
    with _core_lock:
        from tgws_core import config as core_config  # type: ignore
        from tgws_core import tg_ws_proxy as core_proxy  # type: ignore

        return core_config, core_proxy
