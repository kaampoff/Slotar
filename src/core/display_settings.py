"""Управление разрешением и частотой обновления экрана Windows (ChangeDisplaySettingsEx)."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Any

try:
    _user32 = ctypes.windll.user32 if sys.platform == "win32" else None
except Exception:  # pragma: no cover
    _user32 = None

CDS_UPDATEREGISTRY = 0x00000001
CDS_TEST = 0x00000002
CDS_FULLSCREEN = 0x00000004
DISP_CHANGE_SUCCESSFUL = 0
DISP_CHANGE_RESTART = 1
ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
DM_BITSPERPEL = 0x00040000

DISPLAY_DEVICE_ACTIVE = 0x00000001
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x00000004

COMMON_REFRESH_RATES = (59, 60, 75, 100, 120, 144, 165, 170, 180, 200, 240, 360)


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", wintypes.LONG),
        ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT),
        ("dmDuplex", wintypes.SHORT),
        ("dmYResolution", wintypes.SHORT),
        ("dmTTOption", wintypes.SHORT),
        ("dmCollate", wintypes.SHORT),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


def _available() -> bool:
    return _user32 is not None and hasattr(_user32, "EnumDisplaySettingsW")


def _new_devmode() -> DEVMODEW:
    mode = DEVMODEW()
    mode.dmSize = ctypes.sizeof(DEVMODEW)
    return mode


def primary_device_name() -> str:
    """Имя первичного устройства отображения (например, \\\\.\\DISPLAY1)."""
    if not _available():
        return ""
    index = 0
    fallback = ""
    while True:
        device = DISPLAY_DEVICEW()
        device.cb = ctypes.sizeof(DISPLAY_DEVICEW)
        if not _user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
            break
        index += 1
        if not (device.StateFlags & DISPLAY_DEVICE_ACTIVE):
            continue
        if not fallback:
            fallback = str(device.DeviceName)
        if device.StateFlags & DISPLAY_DEVICE_PRIMARY_DEVICE:
            return str(device.DeviceName)
    return fallback


def _device_name(name: str = "") -> str:
    return name or primary_device_name()


def _monitor_model_from_device_id(device_id: str) -> str:
    """Достаёт модель монитора из реестра Windows (FriendlyName), например MSI MP241X."""
    text = str(device_id or "").strip()
    if not text:
        return ""
    try:
        import re
        import winreg
    except Exception:
        return ""
    normalized = text.replace("\\\\?\\", "").replace("\\", "#")
    parts = [part for part in normalized.split("#") if part]
    if len(parts) >= 3 and parts[0].upper() == "DISPLAY":
        subkey = f"SYSTEM\\CurrentControlSet\\Enum\\DISPLAY\\{parts[1]}\\{parts[2]}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, "FriendlyName")
        except OSError:
            value = ""
        if isinstance(value, str) and value.strip():
            tail = value.split(";")[-1]
            matches = re.findall(r"\(([^()]*)\)", tail)
            if matches:
                model = matches[-1].strip()
                if model and model.lower() not in ("generic pnp monitor", "generic monitor", "%1"):
                    return model
    return ""


def list_displays() -> list[dict[str, Any]]:
    """Список активных экранов Windows: device, name, primary, current."""
    if _available() and hasattr(_user32, "EnumDisplayDevicesW"):
        result: list[dict[str, Any]] = []
        index = 0
        screen_number = 0
        while True:
            device = DISPLAY_DEVICEW()
            device.cb = ctypes.sizeof(DISPLAY_DEVICEW)
            if not _user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
                break
            index += 1
            if not (device.StateFlags & DISPLAY_DEVICE_ACTIVE):
                continue
            screen_number += 1
            name = str(device.DeviceName)
            monitor_name = ""
            monitor_id = ""
            try:
                monitor = DISPLAY_DEVICEW()
                monitor.cb = ctypes.sizeof(DISPLAY_DEVICEW)
                if _user32.EnumDisplayDevicesW(name, 0, ctypes.byref(monitor), 1):
                    monitor_name = str(monitor.DeviceString or "").strip()
                    monitor_id = str(monitor.DeviceID or "").strip()
                if not monitor_id:
                    monitor = DISPLAY_DEVICEW()
                    monitor.cb = ctypes.sizeof(DISPLAY_DEVICEW)
                    if _user32.EnumDisplayDevicesW(name, 0, ctypes.byref(monitor), 0):
                        monitor_name = monitor_name or str(monitor.DeviceString or "").strip()
                        monitor_id = str(monitor.DeviceID or "").strip()
            except Exception:
                monitor_name = ""
            adapter_name = str(device.DeviceString or "").strip()
            model = _monitor_model_from_device_id(monitor_id)
            generic = {"generic pnp monitor", "generic monitor"}
            if model:
                title = model
            elif monitor_name and monitor_name.lower() not in generic:
                title = monitor_name
            elif adapter_name:
                title = adapter_name
            else:
                title = f"Экран {screen_number}"
            result.append(
                {
                    "device": name,
                    "name": title,
                    "monitor_name": monitor_name,
                    "adapter": adapter_name,
                    "primary": bool(device.StateFlags & DISPLAY_DEVICE_PRIMARY_DEVICE),
                    "current": current_mode(name),
                }
            )
        if result:
            result.sort(key=lambda item: (not item["primary"], item["device"]))
            return result
    primary = primary_device_name()
    if not primary:
        return []
    return [{"device": primary, "name": "Экран 1", "primary": True, "current": current_mode(primary)}]


def current_mode(device: str = "") -> dict[str, int] | None:
    """Текущий режим экрана: width, height, refresh, bpp."""
    if not _available():
        return None
    target = _device_name(device)
    if not target:
        return None
    mode = _new_devmode()
    result = _user32.EnumDisplaySettingsW(target, ENUM_CURRENT_SETTINGS, ctypes.byref(mode))
    if not result:
        return None
    return {
        "width": int(mode.dmPelsWidth),
        "height": int(mode.dmPelsHeight),
        "refresh": int(mode.dmDisplayFrequency),
        "bpp": int(mode.dmBitsPerPel),
    }


def available_modes(device: str = "") -> list[dict[str, int]]:
    """Все режимы экрана: список {width, height, refresh, bpp}, отсортированный по разрешению и герцовке."""
    if not _available():
        return []
    target = _device_name(device)
    if not target:
        return []
    seen: set[tuple[int, int, int, int]] = set()
    modes: list[dict[str, int]] = []
    index = 0
    while True:
        mode = _new_devmode()
        if not _user32.EnumDisplaySettingsW(target, index, ctypes.byref(mode)):
            break
        index += 1
        width = int(mode.dmPelsWidth)
        height = int(mode.dmPelsHeight)
        refresh = int(mode.dmDisplayFrequency)
        bpp = int(mode.dmBitsPerPel)
        if width < 640 or height < 480 or bpp < 16:
            continue
        if refresh <= 1 or refresh > 1000:
            refresh = 60
        key = (width, height, refresh, bpp)
        if key in seen:
            continue
        seen.add(key)
        modes.append({"width": width, "height": height, "refresh": refresh, "bpp": bpp})
    modes.sort(key=lambda item: (item["width"] * item["height"], item["width"], item["refresh"]))
    return modes


def resolutions(device: str = "") -> list[tuple[int, int]]:
    """Уникальные разрешения доступного режима."""
    seen: set[tuple[int, int]] = set()
    result: list[tuple[int, int]] = []
    for mode in available_modes(device):
        pair = (mode["width"], mode["height"])
        if pair not in seen:
            seen.add(pair)
            result.append(pair)
    result.sort(key=lambda pair: (pair[0] * pair[1], pair[0]))
    return result


def refresh_rates(width: int, height: int, device: str = "") -> list[int]:
    """Доступные герцовки для выбранного разрешения."""
    rates: set[int] = set()
    for mode in available_modes(device):
        if mode["width"] == int(width) and mode["height"] == int(height):
            rates.add(int(mode["refresh"]))
    if not rates:
        rates.update(COMMON_REFRESH_RATES)
    return sorted(rates)


def apply_mode(width: int, height: int, refresh: int, device: str = "") -> tuple[bool, str]:
    """Меняет разрешение и герцовку. Возвращает (успех, сообщение)."""
    if not _available():
        return False, "Смена режима экрана доступна только в Windows"
    target = _device_name(device)
    if not target:
        return False, "Экран не найден"
    width = int(width)
    height = int(height)
    refresh = int(refresh or 60)
    if width < 640 or height < 480:
        return False, "Слишком маленькое разрешение"
    mode = _new_devmode()
    if not _user32.EnumDisplaySettingsW(target, ENUM_CURRENT_SETTINGS, ctypes.byref(mode)):
        mode = _new_devmode()
        mode.dmBitsPerPel = 32
    mode.dmPelsWidth = width
    mode.dmPelsHeight = height
    mode.dmDisplayFrequency = refresh
    if not mode.dmBitsPerPel:
        mode.dmBitsPerPel = 32
    mode.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY | DM_BITSPERPEL
    test = _user32.ChangeDisplaySettingsExW(target, ctypes.byref(mode), None, CDS_TEST, None)
    if test == DISP_CHANGE_RESTART:
        return False, "Windows требует перезагрузку для этого режима"
    if test != DISP_CHANGE_SUCCESSFUL:
        return False, f"Режим {width}×{height} {refresh} Гц не поддерживается (код {test})"
    result = _user32.ChangeDisplaySettingsExW(target, ctypes.byref(mode), None, CDS_UPDATEREGISTRY, None)
    if result == DISP_CHANGE_SUCCESSFUL:
        return True, f"{width}×{height}, {refresh} Гц"
    if result == DISP_CHANGE_RESTART:
        return True, f"{width}×{height}, {refresh} Гц (перезагрузите ПК для применения)"
    return False, f"Windows не смогла применить режим (код {result})"


def info() -> dict[str, Any]:
    """Сведения об экране для интерфейса."""
    modes = available_modes()
    return {
        "device": primary_device_name(),
        "current": current_mode(),
        "resolutions": resolutions(),
        "rates": refresh_rates((current_mode() or {}).get("width", 0), (current_mode() or {}).get("height", 0)) if modes else list(COMMON_REFRESH_RATES),
        "modes_count": len(modes),
    }
