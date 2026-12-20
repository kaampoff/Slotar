"""Снимок нагрузок компьютера для страницы «Мониторинг» (кэшируется, чтобы не грузить систему)."""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import time
from typing import Any

import psutil


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _fast_memory() -> dict[str, float]:
    """Быстрый снимок RAM и подкачки через WinAPI (psutil.swap_memory на Windows очень медленный)."""
    try:
        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            total = float(status.ullTotalPhys)
            avail = float(status.ullAvailPhys)
            used = max(0.0, total - avail)
            percent = (used / total * 100.0) if total > 0 else 0.0
            used_phys = used
            page_total = float(status.ullTotalPageFile)
            page_avail = float(status.ullAvailPageFile)
            swap_total = max(0.0, page_total - total)
            swap_used = max(0.0, (page_total - page_avail) - used_phys)
            swap_percent = (swap_used / swap_total * 100.0) if swap_total > 0 else 0.0
            return {
                "ram_total": total,
                "ram_used": used,
                "ram_available": avail,
                "ram_percent": percent,
                "swap_total": swap_total,
                "swap_used": swap_used,
                "swap_percent": swap_percent,
            }
    except Exception:
        pass
    try:
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        return {
            "ram_total": float(mem.total),
            "ram_used": float(mem.used),
            "ram_available": float(mem.available),
            "ram_percent": float(mem.percent),
            "swap_total": float(swap.total),
            "swap_used": float(swap.used),
            "swap_percent": float(swap.percent),
        }
    except Exception:
        return {
            "ram_total": 0.0,
            "ram_used": 0.0,
            "ram_available": 0.0,
            "ram_percent": 0.0,
            "swap_total": 0.0,
            "swap_used": 0.0,
            "swap_percent": 0.0,
        }

_SNAPSHOT: dict[str, Any] = {"ts": 0.0, "data": {}}
_DISKS: dict[str, Any] = {"ts": 0.0, "data": []}
_NET: dict[str, Any] = {"ts": 0.0, "sent": None, "recv": None, "sent_ps": 0.0, "recv_ps": 0.0}
_SNAPSHOT_TTL = 0.8
_DISKS_TTL = 5.0
_DISK_FSTYPES = {"NTFS", "FAT32", "exFAT", "ReFS", "UDF", "ext4", "ext3", "btrfs", "xfs"}


def _network_speed(now: float) -> tuple[float, float]:
    """Скорость сети (байт/с): отдача и приём, по разнице счётчиков psutil."""
    try:
        counters = psutil.net_io_counters()
    except Exception:
        return 0.0, 0.0
    sent = float(getattr(counters, "bytes_sent", 0.0))
    recv = float(getattr(counters, "bytes_recv", 0.0))
    last_ts = float(_NET["ts"] or 0.0)
    last_sent = _NET["sent"]
    last_recv = _NET["recv"]
    _NET["ts"] = now
    _NET["sent"] = sent
    _NET["recv"] = recv
    if last_sent is None or last_recv is None or now - last_ts <= 0.05:
        return float(_NET["sent_ps"]), float(_NET["recv_ps"])
    dt = max(0.05, now - last_ts)
    sent_ps = max(0.0, (sent - float(last_sent)) / dt)
    recv_ps = max(0.0, (recv - float(last_recv)) / dt)
    _NET["sent_ps"] = sent_ps
    _NET["recv_ps"] = recv_ps
    return sent_ps, recv_ps


def _disk_list() -> list[dict[str, Any]]:
    now = time.time()
    if _DISKS["data"] and now - _DISKS["ts"] < _DISKS_TTL:
        return _DISKS["data"]
    disks: list[dict[str, Any]] = []
    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:
        partitions = []
    for part in partitions:
        try:
            fstype = str(part.fstype or "")
            opts = str(part.opts or "").lower()
            if "cdrom" in opts and not fstype:
                continue
            if fstype and fstype not in _DISK_FSTYPES:
                continue
            usage = psutil.disk_usage(part.mountpoint)
            disks.append(
                {
                    "device": part.device,
                    "mount": part.mountpoint,
                    "fstype": fstype,
                    "total": int(usage.total),
                    "used": int(usage.used),
                    "free": int(usage.free),
                    "percent": float(usage.percent),
                }
            )
        except (OSError, PermissionError):
            continue
    _DISKS["ts"] = now
    _DISKS["data"] = disks
    return disks


def get_monitor_snapshot(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and _SNAPSHOT["data"] and now - _SNAPSHOT["ts"] < _SNAPSHOT_TTL:
        return _SNAPSHOT["data"]
    try:
        percpu = [float(x) for x in psutil.cpu_percent(interval=None, percpu=True)]
    except Exception:
        percpu = []
    cpu_total = (sum(percpu) / len(percpu)) if percpu else float(psutil.cpu_percent(interval=None))
    memory = _fast_memory()
    try:
        boot = float(psutil.boot_time())
        uptime = max(0.0, time.time() - boot)
    except Exception:
        uptime = 0.0
    try:
        process_count = len(psutil.pids())
    except Exception:
        process_count = 0
    net_sent_ps, net_recv_ps = _network_speed(now)
    data = {
        "ts": now,
        "net_sent": net_sent_ps,
        "net_recv": net_recv_ps,
        "cpu_total": max(0.0, min(100.0, cpu_total)),
        "cpu_per_core": [max(0.0, min(100.0, x)) for x in percpu],
        "cpu_count": psutil.cpu_count(logical=True) or len(percpu) or 1,
        "ram_total": int(memory["ram_total"]),
        "ram_used": int(memory["ram_used"]),
        "ram_available": int(memory["ram_available"]),
        "ram_percent": float(memory["ram_percent"]),
        "swap_total": int(memory["swap_total"]),
        "swap_used": int(memory["swap_used"]),
        "swap_percent": float(memory["swap_percent"]),
        "uptime": uptime,
        "process_count": process_count,
        "disks": _disk_list(),
    }
    _SNAPSHOT["ts"] = now
    _SNAPSHOT["data"] = data
    return data


def read_temperatures() -> list[dict[str, Any]]:
    """Best-effort чтение температур CPU/GPU; выполнять в фоновом потоке."""
    result: list[dict[str, Any]] = []
    try:
        sensors = psutil.sensors_temperatures()
    except Exception:
        sensors = {}
    if isinstance(sensors, dict):
        for chip, entries in sensors.items():
            best = None
            for entry in entries or []:
                current = getattr(entry, "current", None)
                if current is None and isinstance(entry, (tuple, list)) and entry:
                    current = entry[1] if len(entry) > 1 else None
                if current is not None and (best is None or float(current) > float(best)):
                    best = current
            if best is not None:
                result.append({"name": str(chip), "temp": round(float(best), 1)})
    if os.name == "nt":
        if not any("gpu" in item["name"].lower() for item in result):
            nvidia = shutil.which("nvidia-smi")
            if nvidia:
                try:
                    out = subprocess.run(
                        [nvidia, "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                        capture_output=True,
                        text=True,
                        timeout=1.5,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if out.returncode == 0:
                        temps = []
                        for line in out.stdout.splitlines():
                            line = line.strip()
                            if line:
                                try:
                                    temps.append(float(line.replace(",", ".")))
                                except ValueError:
                                    continue
                        if temps:
                            result.append({"name": "GPU (NVIDIA)", "temp": round(max(temps), 1)})
                except Exception:
                    pass
        if not any("cpu" in item["name"].lower() or "acpi" in item["name"].lower() or "thermal" in item["name"].lower() for item in result):
            try:
                out = subprocess.run(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-Command",
                        "(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue | "
                        "Select-Object -ExpandProperty CurrentTemperature) -join ','",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if out.returncode == 0 and out.stdout.strip():
                    for index, raw in enumerate(out.stdout.strip().split(",")):
                        raw = raw.strip()
                        if not raw:
                            continue
                        try:
                            celsius = float(raw) / 10.0 - 273.15
                        except ValueError:
                            continue
                        if -20 <= celsius <= 150:
                            result.append({"name": f"CPU (ACPI {index + 1})", "temp": round(celsius, 1)})
            except Exception:
                pass
    return result


def read_gpu_info() -> dict[str, Any] | None:
    """Сведения о видеокарте NVIDIA через nvidia-smi (температура, загрузка, память, частота)."""
    nvidia = shutil.which("nvidia-smi")
    if not nvidia:
        return None
    query = (
        "name,temperature.gpu,utilization.gpu,memory.used,memory.total,"
        "clocks.current.graphics,clocks.max.graphics"
    )
    try:
        out = subprocess.run(
            [nvidia, f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return None
    if out.returncode != 0:
        return None
    line = next((item.strip() for item in out.stdout.splitlines() if item.strip()), "")
    if not line:
        return None
    parts = [chunk.strip() for chunk in line.split(",")]
    if len(parts) < 7:
        return None

    def num(index: int) -> float:
        try:
            return float(parts[index].replace(",", "."))
        except (ValueError, IndexError):
            return 0.0

    return {
        "name": parts[0],
        "temp": num(1),
        "utilization": num(2),
        "memory_used": num(3) * 1024.0 * 1024.0,
        "memory_total": num(4) * 1024.0 * 1024.0,
        "clock": num(5),
        "clock_max": num(6),
    }


_PROC_CACHE: dict[int, Any] = {}


def read_top_processes(limit: int = 8) -> list[dict[str, Any]]:
    """Список процессов с загрузкой CPU и памятью; вызывать в фоновом потоке."""
    try:
        pids = psutil.pids()
    except Exception:
        return []
    alive = set(int(pid) for pid in pids)
    for pid in list(_PROC_CACHE):
        if pid not in alive:
            _PROC_CACHE.pop(pid, None)
    cpu_count = max(1, int(psutil.cpu_count(logical=True) or 1))
    rows: list[dict[str, Any]] = []
    for pid in alive:
        proc = _PROC_CACHE.get(pid)
        if proc is None:
            try:
                proc = psutil.Process(pid)
            except Exception:
                continue
            _PROC_CACHE[pid] = proc
        try:
            with proc.oneshot():
                name = proc.name()
                cpu = float(proc.cpu_percent(interval=None))
                memory = int(proc.memory_info().rss)
        except Exception:
            _PROC_CACHE.pop(pid, None)
            continue
        rows.append(
            {
                "pid": pid,
                "name": str(name or f"PID {pid}"),
                "cpu": max(0.0, min(100.0, cpu / float(cpu_count))),
                "memory": memory,
            }
        )
    if len(_PROC_CACHE) > 2000:
        _PROC_CACHE.clear()
    rows.sort(key=lambda item: (-item["memory"], item["name"].lower()))
    return rows[: max(1, int(limit))]


def _byte_units() -> tuple[str, str, str, str, str]:
    try:
        from core import i18n

        if i18n.get_language() == "en":
            return ("B", "KB", "MB", "GB", "TB")
    except Exception:
        pass
    return ("Б", "КБ", "МБ", "ГБ", "ТБ")


def format_bytes(value: float, precision: int = 1) -> str:
    units = _byte_units()
    size = float(value or 0.0)
    for unit in units:
        if abs(size) < 1024.0 or unit == units[-1]:
            if unit == units[0]:
                return f"{int(size)} {unit}"
            return f"{size:.{precision}f} {unit}"
        size /= 1024.0
    return f"{size:.1f} {units[-1]}"


def format_speed(bytes_per_second: float) -> str:
    suffix = "/s"
    try:
        from core import i18n

        if i18n.get_language() != "en":
            suffix = "/с"
    except Exception:
        suffix = "/с"
    return f"{format_bytes(max(0.0, float(bytes_per_second or 0.0)))}{suffix}"
