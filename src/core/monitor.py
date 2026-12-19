"""Снимок нагрузок компьютера для страницы «Мониторинг» (кэшируется, чтобы не грузить систему)."""
from __future__ import annotations

import ctypes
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
_SNAPSHOT_TTL = 0.8
_DISKS_TTL = 5.0
_DISK_FSTYPES = {"NTFS", "FAT32", "exFAT", "ReFS", "UDF", "ext4", "ext3", "btrfs", "xfs"}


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
    data = {
        "ts": now,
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


def format_bytes(value: float, precision: int = 1) -> str:
    size = float(value or 0.0)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if abs(size) < 1024.0 or unit == "ТБ":
            if unit == "Б":
                return f"{int(size)} {unit}"
            return f"{size:.{precision}f} {unit}"
        size /= 1024.0
    return f"{size:.1f} ТБ"
