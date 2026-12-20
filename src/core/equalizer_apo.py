"""Интеграция саундпада Slotar в физический микрофон через EqualizerAPO.

Модуль проверяет и при необходимости устанавливает EqualizerAPO, копирует
VST-плагин SlotarMicMixer в config, добавляет блок Device/VSTPlugin в config.txt
и привязывает EqualizerAPO к выбранному capture-устройству через реестр по
формату DeviceAPOInfo.cpp из исходников EqualizerAPO 1.4.2.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from core.logger import get_logger
from core.paths import data_dir, logs_dir, resource
from core.version import __version__ as SLOTAR_VERSION

try:
    import winreg
except ImportError:  # pragma: no cover - не Windows
    winreg = None  # type: ignore[assignment]

REG_SZ = getattr(winreg, "REG_SZ", 1)
REG_DWORD = getattr(winreg, "REG_DWORD", 4)
REG_MULTI_SZ = getattr(winreg, "REG_MULTI_SZ", 7)
REG_EXPAND_SZ = getattr(winreg, "REG_EXPAND_SZ", 2)

EQUALIZERAPO_VERSION = "1.4.2"
EQUALIZERAPO_INSTALLER_NAME = "EqualizerAPO-x64-1.4.2.exe"
EQUALIZERAPO_INSTALLER_URL = (
    "https://downloads.sourceforge.net/project/equalizerapo/1.4.2/"
    "EqualizerAPO-x64-1.4.2.exe"
)
EQUALIZERAPO_INSTALLER_SIZE = 11980366
EQUALIZERAPO_INSTALLER_SHA256 = (
    "7403be7427bbe1936a40dded082829b6e217fc4f5990fee5cba501f0ae055afa"
)
DEVICE_SELECTOR_PROCESS_NAME = "DeviceSelector.exe"
INSTALLER_HELPER_WINDOW_TITLES = (
    "Testing APO installation on devices",
    "Device Selector",
)
PLUGIN_LOG_FILENAME = "SlotarMicMixer_load.log"
LOG_SESSION_MARKER_PREFIX = "# Slotar session start "
REGISTRY_INSTALL_KEYS = (
    r"SOFTWARE\EqualizerAPO",
    r"SOFTWARE\WOW6432Node\EqualizerAPO",
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\EqualizerAPO",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\EqualizerAPO",
)
UNINSTALL_BASE_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
)
DLL_TARGET_NAME = "SlotarMicMixer.dll"
BLOCK_BEGIN = "# Slotar Soundpad begin"
BLOCK_END = "# Slotar Soundpad end"
BACKUP_SCHEMA = 1

MM_CAPTURE = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
CHILD_APOS_PATH = r"SOFTWARE\EqualizerAPO\Child APOs"

# Значения подтверждены по исходникам EqualizerAPO 1.4.2:
# DeviceAPOInfo.cpp, RegistryHelper.h (mirror/equalizerapo).
EQ_PRE_MIX_GUID = "{EACD2258-FCAC-4FF4-B36D-419E924A6D79}"
EQ_POST_MIX_GUID = "{EC1CC9CE-FAED-4822-828A-82A81A6F018F}"
FX_LFX = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},1"
FX_GFX = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},2"
FX_SFX = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5"
FX_MFX = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6"
FX_EFX = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},7"
FX_GUID_NAMES = (FX_LFX, FX_GFX, FX_SFX, FX_MFX, FX_EFX)
FX_TITLE_NAME = "{b725f130-47ef-101a-a5f1-02608c9eebac},10"
FX_DISABLE_ENHANCEMENTS = "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},5"
PROP_CONNECTION_NAME = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"
PROP_DEVICE_DESC = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
CHILD_APO_VERSION = "2"
APO_GUID_KEY = "!KEY"
APO_GUID_VALUE = "!VALUE"

VIRTUAL_KEYWORDS = (
    "virtual",
    "cable",
    "vb-audio",
    "vb audio",
    "voicemeeter",
    "soundpad",
    "stereo mix",
    "стерео микшер",
    "what u hear",
    "wave link",
)

SUCCESS_MESSAGE = "Готово. Перезапустите Discord — микрофон менять не нужно"


class EqualizerApoError(RuntimeError):
    """Понятная пользователю ошибка интеграции EqualizerAPO."""


@dataclass(frozen=True)
class CaptureDevice:
    endpoint_id: str
    connection_name: str
    device_name: str

    @property
    def display_name(self) -> str:
        if self.connection_name and self.device_name:
            return f"{self.connection_name} ({self.device_name})"
        return self.device_name or self.connection_name or self.endpoint_id


@dataclass(frozen=True)
class EqualizerApoStatus:
    installed: bool
    configured: bool
    device_guid: str
    device_name: str
    message: str


@dataclass(frozen=True)
class ConfigureResult:
    message: str
    reboot_required: bool
    device: CaptureDevice


@dataclass(frozen=True)
class DisconnectResult:
    message: str
    reboot_required: bool
    removed_blocks: int


@dataclass(frozen=True)
class InstallSource:
    kind: str
    origin: str
    path: str
    exists: bool = False
    has_editor: bool = False
    has_config: bool = False
    has_dll: bool = False


@dataclass
class InstallDiscovery:
    program_dir: Path | None = None
    config_path: Path | None = None
    source: str = ""
    checked: list[str] = field(default_factory=list)
    sources: list[InstallSource] = field(default_factory=list)
    config_created: bool = False
    config_error: str = ""

    def checked_text(self) -> str:
        if not self.checked:
            return "реестр, ярлыки меню Пуск, Program Files и фиксированные диски"
        return "; ".join(self.checked)


@dataclass(frozen=True)
class SetupCheck:
    title: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class SetupReport:
    ok: bool
    checks: list[SetupCheck]
    hint: str = ""

    def as_lines(self) -> list[str]:
        lines = [
            f"{'OK' if check.ok else 'Ошибка'} - {check.title}: {check.detail}"
            for check in self.checks
        ]
        if self.hint:
            lines.append(self.hint)
        return lines


class RegistryBackend(Protocol):
    def key_exists(self, path: str) -> bool: ...
    def value_exists(self, path: str, name: str) -> bool: ...
    def get_value(self, path: str, name: str) -> tuple[Any, int]: ...
    def set_value(self, path: str, name: str, value: Any, value_type: int) -> None: ...
    def delete_value(self, path: str, name: str) -> None: ...
    def create_key(self, path: str) -> None: ...
    def delete_key(self, path: str) -> None: ...
    def delete_tree(self, path: str) -> None: ...
    def enum_subkeys(self, path: str) -> list[str]: ...
    def enum_values(self, path: str) -> list[str]: ...


class WinRegistryBackend:
    """Реестр HKLM в 64-битном представлении."""

    def __init__(self) -> None:
        if winreg is None:
            raise EqualizerApoError("Реестр Windows доступен только в Windows")
        self._winreg = winreg
        self._read = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        self._write = winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY

    @staticmethod
    def _split(path: str) -> str:
        text = str(path).strip().strip("\\")
        if not text:
            raise EqualizerApoError("Пустой путь реестра")
        return text

    def key_exists(self, path: str) -> bool:
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._read
            ):
                return True
        except FileNotFoundError:
            return False
        except OSError:
            return False

    def value_exists(self, path: str, name: str) -> bool:
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._read
            ) as key:
                self._winreg.QueryValueEx(key, name)
                return True
        except FileNotFoundError:
            return False
        except OSError:
            return False

    def get_value(self, path: str, name: str) -> tuple[Any, int]:
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._read
            ) as key:
                return self._winreg.QueryValueEx(key, name)
        except FileNotFoundError as exc:
            raise EqualizerApoError(f"Значение не найдено: {path} :: {name}") from exc

    def set_value(self, path: str, name: str, value: Any, value_type: int) -> None:
        self.create_key(path)
        with self._winreg.OpenKey(
            self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._write
        ) as key:
            self._winreg.SetValueEx(key, name, 0, int(value_type), value)

    def delete_value(self, path: str, name: str) -> None:
        if not self.key_exists(path):
            return
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._write
            ) as key:
                self._winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return

    def create_key(self, path: str) -> None:
        with self._winreg.CreateKeyEx(
            self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._write
        ):
            return

    def delete_key(self, path: str) -> None:
        try:
            self._winreg.DeleteKeyEx(
                self._winreg.HKEY_LOCAL_MACHINE,
                self._split(path),
                self._winreg.KEY_WOW64_64KEY,
                0,
            )
        except FileNotFoundError:
            return

    def delete_tree(self, path: str) -> None:
        if not self.key_exists(path):
            return
        for sub in self.enum_subkeys(path):
            self.delete_tree(path.rstrip("\\") + "\\" + sub)
        self.delete_key(path)

    def enum_subkeys(self, path: str) -> list[str]:
        result: list[str] = []
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._read
            ) as key:
                index = 0
                while True:
                    try:
                        result.append(self._winreg.EnumKey(key, index))
                    except OSError:
                        break
                    index += 1
        except FileNotFoundError:
            return []
        return result

    def enum_values(self, path: str) -> list[str]:
        result: list[str] = []
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_LOCAL_MACHINE, self._split(path), 0, self._read
            ) as key:
                index = 0
                while True:
                    try:
                        result.append(self._winreg.EnumValue(key, index)[0])
                    except OSError:
                        break
                    index += 1
        except FileNotFoundError:
            return []
        return result


class MemoryRegistryBackend:
    """Реестр в памяти для тестов без изменения системы."""

    def __init__(self) -> None:
        self._keys: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _norm(path: str) -> str:
        return str(path).replace("/", "\\").strip("\\").lower()

    def _ensure(self, path: str) -> dict[str, Any]:
        norm = self._norm(path)
        parts = norm.split("\\")
        for index in range(1, len(parts) + 1):
            node_path = "\\".join(parts[:index])
            node = self._keys.get(node_path)
            if node is None:
                node = {"name": parts[index - 1], "values": {}, "subkeys": {}}
                self._keys[node_path] = node
            if index > 1:
                parent_path = "\\".join(parts[: index - 1])
                parent = self._keys[parent_path]
                parent["subkeys"][parts[index - 1]] = node["name"]
        return self._keys[norm]

    def key_exists(self, path: str) -> bool:
        return self._norm(path) in self._keys

    def value_exists(self, path: str, name: str) -> bool:
        node = self._keys.get(self._norm(path))
        return bool(node and name.lower() in node["values"])

    def get_value(self, path: str, name: str) -> tuple[Any, int]:
        node = self._keys.get(self._norm(path))
        if not node or name.lower() not in node["values"]:
            raise EqualizerApoError(f"Значение не найдено: {path} :: {name}")
        _original_name, value, value_type = node["values"][name.lower()]
        return value, value_type

    def set_value(self, path: str, name: str, value: Any, value_type: int) -> None:
        node = self._ensure(path)
        node["values"][name.lower()] = (name, value, int(value_type))

    def delete_value(self, path: str, name: str) -> None:
        node = self._keys.get(self._norm(path))
        if node:
            node["values"].pop(name.lower(), None)

    def create_key(self, path: str) -> None:
        self._ensure(path)

    def delete_key(self, path: str) -> None:
        norm = self._norm(path)
        self._keys.pop(norm, None)
        if "\\" in norm:
            parent_path, child = norm.rsplit("\\", 1)
            parent = self._keys.get(parent_path)
            if parent:
                parent["subkeys"].pop(child, None)

    def delete_tree(self, path: str) -> None:
        norm = self._norm(path)
        prefix = norm + "\\"
        for key in [item for item in self._keys if item == norm or item.startswith(prefix)]:
            self._keys.pop(key, None)
        if "\\" in norm:
            parent_path, child = norm.rsplit("\\", 1)
            parent = self._keys.get(parent_path)
            if parent:
                parent["subkeys"].pop(child, None)

    def enum_subkeys(self, path: str) -> list[str]:
        node = self._keys.get(self._norm(path))
        return sorted(node["subkeys"].values(), key=str.lower) if node else []

    def enum_values(self, path: str) -> list[str]:
        node = self._keys.get(self._norm(path))
        if not node:
            return []
        return [entry[0] for entry in node["values"].values()]


def normalize_guid(guid: str) -> str:
    text = str(guid or "").strip()
    if not text:
        raise EqualizerApoError("Не указан GUID микрофона")
    text = text.strip("{}").upper()
    if not re.fullmatch(r"[0-9A-F-]{36}", text):
        raise EqualizerApoError(f"Некорректный GUID микрофона: {guid}")
    return "{" + text + "}"


def _is_virtual_name(*values: str) -> bool:
    text = " ".join(values).lower()
    return any(keyword in text for keyword in VIRTUAL_KEYWORDS)


def list_capture_devices(registry: RegistryBackend | None = None) -> list[CaptureDevice]:
    backend = registry or WinRegistryBackend()
    devices: list[CaptureDevice] = []
    try:
        subkeys = backend.enum_subkeys(MM_CAPTURE)
    except Exception as exc:
        raise EqualizerApoError(f"Не удалось прочитать список микрофонов: {exc}") from exc
    for subkey in subkeys:
        if not re.fullmatch(r"\{[0-9a-fA-F-]{36}\}", subkey):
            continue
        endpoint_id = normalize_guid(subkey)
        base = f"{MM_CAPTURE}\\{endpoint_id}"
        try:
            state, _ = backend.get_value(base, "DeviceState")
            state_value = int(state)
        except Exception:
            continue
        if state_value != 1:
            continue
        connection = ""
        device_name = ""
        props = base + r"\Properties"
        if backend.key_exists(props):
            if backend.value_exists(props, PROP_CONNECTION_NAME):
                value, _ = backend.get_value(props, PROP_CONNECTION_NAME)
                if isinstance(value, str):
                    connection = value.strip()
            if backend.value_exists(props, PROP_DEVICE_DESC):
                value, _ = backend.get_value(props, PROP_DEVICE_DESC)
                if isinstance(value, str):
                    device_name = value.strip()
        if _is_virtual_name(connection, device_name):
            continue
        if not connection and not device_name:
            connection = "Микрофон"
            device_name = endpoint_id
        devices.append(
            CaptureDevice(
                endpoint_id=endpoint_id,
                connection_name=connection or "Микрофон",
                device_name=device_name,
            )
        )
    devices.sort(key=lambda item: (item.display_name.lower(), item.endpoint_id))
    return devices


def build_device_block(guid: str, dll_path: str | Path) -> str:
    endpoint = normalize_guid(guid)
    library = str(Path(dll_path))
    return "\n".join(
        [
            BLOCK_BEGIN,
            f"Device: {endpoint}",
            f'VSTPlugin: Library "{library}"',
            BLOCK_END,
        ]
    )


def _device_line_matches(line: str, guid: str) -> bool:
    match = re.match(r"^\s*Device\s*:\s*(.*?)\s*$", line, re.IGNORECASE)
    if not match:
        return False
    target = normalize_guid(guid).strip("{}").lower()
    for pattern in match.group(1).split(";"):
        if target in pattern.strip().strip("{}").lower():
            return True
    return False


def _is_slotar_vst_line(line: str) -> bool:
    match = re.match(r"^\s*VSTPlugin\s*:\s*(.*?)\s*$", line, re.IGNORECASE)
    if not match:
        return False
    return "slotarmicmixer.dll" in match.group(1).replace("/", "\\").lower()


def _extract_guid_from_device_line(line: str) -> str:
    match = re.match(r"^\s*Device\s*:\s*(.*?)\s*$", line, re.IGNORECASE)
    if not match:
        return ""
    found = re.search(r"\{[0-9A-Fa-f-]{36}\}", match.group(1))
    if not found:
        return ""
    try:
        return normalize_guid(found.group(0))
    except EqualizerApoError:
        return ""


def find_slotar_block_guids(text: str) -> list[str]:
    """Возвращает GUID устройств только из блоков Slotar в config.txt."""
    lines = text.splitlines()
    found: list[str] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == BLOCK_BEGIN:
            end = index + 1
            while end < len(lines) and lines[end].strip() != BLOCK_END:
                end += 1
            block_end = end + 1 if end < len(lines) else end
            for line in lines[index:block_end]:
                guid = _extract_guid_from_device_line(line)
                if guid and guid not in found:
                    found.append(guid)
            index = block_end
            continue
        if stripped.lower().startswith("device:") and index + 1 < len(lines):
            if _is_slotar_vst_line(lines[index + 1]):
                guid = _extract_guid_from_device_line(stripped)
                if guid and guid not in found:
                    found.append(guid)
        index += 1
    return found


def _contains_slotar_block(text: str, guid: str | None = None) -> bool:
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == BLOCK_BEGIN:
            end = index + 1
            while end < len(lines) and lines[end].strip() != BLOCK_END:
                end += 1
            block = lines[index:end]
            if guid is None or any(_device_line_matches(line, guid) for line in block):
                return True
            index = end + 1
            continue
        if stripped.lower().startswith("device:"):
            if (guid is None or _device_line_matches(stripped, guid)) and index + 1 < len(lines):
                if _is_slotar_vst_line(lines[index + 1]):
                    return True
        index += 1
    return False


def remove_device_block(text: str, guid: str | None = None, *, all_devices: bool = False) -> tuple[str, int]:
    """Удаляет блок(и) Slotar из config.txt, не изменяя чужие секции."""
    newline = "\r\n" if "\r\n" in text else "\n"
    target = None if (guid is None or all_devices) else normalize_guid(guid)
    lines = text.splitlines()
    result: list[str] = []
    removed = 0
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == BLOCK_BEGIN:
            end = index + 1
            while end < len(lines) and lines[end].strip() != BLOCK_END:
                end += 1
            block_end = end + 1 if end < len(lines) else end
            block = lines[index:block_end]
            matches = target is None or any(_device_line_matches(line, target) for line in block)
            if matches:
                removed += 1
                index = block_end
                if result and result[-1].strip() == "" and index < len(lines) and lines[index].strip() == "":
                    index += 1
                continue
            result.extend(block)
            index = block_end
            continue
        if stripped.lower().startswith("device:") and index + 1 < len(lines):
            matches = target is None or _device_line_matches(stripped, target)
            if matches and _is_slotar_vst_line(lines[index + 1]):
                removed += 1
                index += 2
                if result and result[-1].strip() == "" and index < len(lines) and lines[index].strip() == "":
                    index += 1
                continue
        result.append(lines[index])
        index += 1
    while result and result[-1].strip() == "":
        result.pop()
    if not result:
        return "", removed
    return newline.join(result) + newline, removed


def upsert_device_block(text: str, guid: str, dll_path: str | Path) -> tuple[str, int]:
    cleaned, removed = remove_device_block(text, None, all_devices=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = cleaned.splitlines()
    while lines and lines[-1].strip() == "":
        lines.pop()
    if lines:
        lines.append("")
    lines.extend(build_device_block(guid, dll_path).splitlines())
    return newline.join(lines) + newline, removed


def _read_text_exact(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        return handle.read()


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            try:
                os.remove(temp_name)
            except OSError:
                pass


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            try:
                os.remove(temp_name)
            except OSError:
                pass


def _encode_registry_value(value: Any, value_type: int) -> dict[str, Any]:
    if isinstance(value, (bytes, bytearray)):
        return {
            "type": int(value_type),
            "encoding": "base64",
            "value": base64.b64encode(bytes(value)).decode("ascii"),
        }
    if isinstance(value, (list, tuple)):
        return {"type": int(value_type), "value": [str(item) for item in value]}
    if isinstance(value, int):
        return {"type": int(value_type), "value": int(value)}
    return {"type": int(value_type), "value": str(value)}


def _decode_registry_value(entry: dict[str, Any]) -> tuple[Any, int]:
    value_type = int(entry.get("type", REG_SZ))
    if entry.get("encoding") == "base64":
        return base64.b64decode(entry.get("value", "")), value_type
    return entry.get("value", ""), value_type


def snapshot_key(registry: RegistryBackend, path: str) -> dict[str, Any]:
    if not registry.key_exists(path):
        return {"exists": False}
    values: dict[str, Any] = {}
    for name in registry.enum_values(path):
        value, value_type = registry.get_value(path, name)
        values[name] = _encode_registry_value(value, value_type)
    return {"exists": True, "values": values}


def restore_key(registry: RegistryBackend, path: str, snapshot: dict[str, Any]) -> None:
    if not snapshot.get("exists"):
        if registry.key_exists(path):
            registry.delete_tree(path)
        return
    registry.create_key(path)
    values = snapshot.get("values", {})
    wanted = {name.lower() for name in values}
    for name in list(registry.enum_values(path)):
        if name.lower() not in wanted:
            registry.delete_value(path, name)
    for name, entry in values.items():
        value, value_type = _decode_registry_value(entry)
        registry.set_value(path, name, value, value_type)


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_equalizerapo_installed(program_dir: Path | None = None) -> bool:
    if program_dir is not None:
        base = Path(program_dir)
        return (base / "Editor.exe").is_file() or (base / "config" / "config.txt").is_file()
    return find_equalizerapo_install(create_config=True).program_dir is not None


def _inspect_install_dir(kind: str, origin: str, path: Path) -> InstallSource:
    path_obj = Path(path)
    exists = False
    has_editor = False
    has_config = False
    has_dll = False
    try:
        exists = path_obj.is_dir()
    except OSError:
        exists = False
    if exists:
        try:
            has_editor = (path_obj / "Editor.exe").is_file()
        except OSError:
            has_editor = False
        try:
            has_config = (path_obj / "config" / "config.txt").is_file()
        except OSError:
            has_config = False
        try:
            has_dll = (path_obj / "EqualizerAPO.dll").is_file()
        except OSError:
            has_dll = False
    return InstallSource(
        kind=kind,
        origin=origin,
        path=str(path_obj),
        exists=exists,
        has_editor=has_editor,
        has_config=has_config,
        has_dll=has_dll,
    )


def _registry_install_keys(registry: RegistryBackend) -> list[str]:
    keys = list(REGISTRY_INSTALL_KEYS)
    for base in UNINSTALL_BASE_KEYS:
        try:
            subkeys = registry.enum_subkeys(base)
        except Exception:
            continue
        for subkey in subkeys:
            if "equalizer" in subkey.lower():
                key = base.rstrip("\\") + "\\" + subkey
                if key not in keys:
                    keys.append(key)
    return keys


def _extract_path_from_registry_value(value: Any, value_name: str = "") -> Path | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.startswith('"'):
        end = raw.find('"', 1)
        candidate = raw[1:end] if end > 1 else raw.strip('"')
    else:
        candidate = raw
        match = re.match(
            r"^([A-Za-z]:[\\/].*?\.(?:exe|dll|txt))(?:\s+.*)?$",
            candidate,
            re.IGNORECASE,
        )
        if match:
            candidate = match.group(1)
    if "," in candidate and candidate.lower().rsplit(",", 1)[-1].strip().lstrip("-").isdigit():
        candidate = candidate.rsplit(",", 1)[0]
    candidate = candidate.strip().strip('"')
    if not candidate:
        return None
    try:
        candidate = os.path.expandvars(candidate)
    except Exception:
        pass
    path = Path(candidate)
    if not path.is_absolute():
        return None
    lower_name = path.name.lower()
    suffix = path.suffix.lower()
    if suffix == ".txt" or lower_name.endswith("config.txt"):
        return path.parent.parent if path.parent.name.lower() == "config" else path.parent
    if lower_name == "config":
        return path.parent
    if suffix in (".exe", ".dll", ".ico", ".url"):
        return path.parent
    if value_name.lower() == "configpath":
        return path
    return path


def _read_lnk_target(path: Path) -> str:
    try:
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortcut(str(path))
        target = str(getattr(shortcut, "TargetPath", "") or "").strip()
        if target:
            return target
    except Exception:
        pass
    try:
        data = Path(path).read_bytes()
        candidates: list[str] = []
        for text in (
            data.decode("utf-16le", errors="ignore"),
            data.decode("latin-1", errors="ignore"),
        ):
            for match in re.finditer(
                r"[A-Za-z]:\\[^\x00\r\n\"<>|?*]{1,240}?\.exe",
                text,
                re.IGNORECASE,
            ):
                candidates.append(match.group(0).strip())
        for candidate in candidates:
            try:
                if Path(candidate).is_file():
                    return candidate
            except OSError:
                continue
        for candidate in candidates:
            if "editor.exe" in candidate.lower():
                return candidate
        return candidates[0] if candidates else ""
    except Exception:
        return ""


def _start_menu_roots() -> list[Path]:
    roots: list[Path] = []
    for env_key in ("ProgramData", "APPDATA"):
        base = os.environ.get(env_key)
        if not base:
            continue
        root = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if root not in roots:
            roots.append(root)
    return roots


def _fixed_drive_roots() -> list[Path]:
    if sys.platform != "win32":
        return []
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        mask = int(kernel32.GetLogicalDrives())
        roots: list[Path] = []
        for index in range(26):
            if not (mask & (1 << index)):
                continue
            root = f"{chr(65 + index)}:\\"
            if int(kernel32.GetDriveTypeW(root)) == 3:  # DRIVE_FIXED
                roots.append(Path(root))
        return roots
    except Exception:
        return []


def ensure_equalizerapo_config(
    program_dir: Path,
    logger: Any = None,
) -> tuple[Path, bool, str]:
    config_path = Path(program_dir) / "config" / "config.txt"
    if config_path.is_file():
        return config_path, False, ""
    try:
        if not (Path(program_dir) / "Editor.exe").is_file():
            return config_path, False, ""
        config_path.parent.mkdir(parents=True, exist_ok=True)
        if not config_path.exists():
            _write_text_atomic(config_path, "")
            _log_to(logger, "info", "Создан пустой config.txt EqualizerAPO: %s", config_path)
            return config_path, True, ""
    except Exception as exc:
        _log_to(logger, "warning", "Не удалось создать config.txt EqualizerAPO: %s", exc)
        return config_path, False, str(exc)
    return config_path, False, ""


def find_equalizerapo_install(
    *,
    registry: RegistryBackend | None = None,
    shortcut_roots: list[Path] | None = None,
    shortcut_reader: Callable[[Path], str] | None = None,
    drives: list[Path] | None = None,
    program_files_dirs: list[Path] | None = None,
    create_config: bool = True,
    logger: Any = None,
) -> InstallDiscovery:
    backend = registry if registry is not None else WinRegistryBackend()
    reader = shortcut_reader or _read_lnk_target
    discovery = InstallDiscovery()

    def add_source(kind: str, origin: str, path: Path) -> InstallSource:
        source = _inspect_install_dir(kind, origin, path)
        discovery.sources.append(source)
        return source

    for key in _registry_install_keys(backend):
        discovery.checked.append(f"реестр HKLM\\{key}")
        try:
            if not backend.key_exists(key):
                continue
            for value_name in (
                "InstallPath",
                "InstallLocation",
                "InstallDir",
                "ConfigPath",
                "UninstallString",
                "DisplayIcon",
                "EditorPath",
            ):
                if not backend.value_exists(key, value_name):
                    continue
                value, _value_type = backend.get_value(key, value_name)
                path = _extract_path_from_registry_value(value, value_name)
                if path is not None:
                    add_source("реестр", f"HKLM\\{key} :: {value_name} = {value}", path)
        except Exception as exc:
            discovery.checked.append(f"реестр HKLM\\{key}: ошибка {exc}")

    roots = shortcut_roots if shortcut_roots is not None else _start_menu_roots()
    for root in roots:
        root = Path(root)
        discovery.checked.append(f"ярлыки: {root}")
        try:
            if not root.is_dir():
                continue
            matches = [
                item
                for item in sorted(root.iterdir(), key=lambda p: p.name.lower())
                if "equalizer apo" in item.name.lower()
            ]
        except Exception as exc:
            discovery.checked.append(f"ярлыки {root}: ошибка {exc}")
            continue
        for item in matches:
            lnk_files: list[Path] = []
            try:
                if item.is_dir():
                    lnk_files = [
                        sub
                        for sub in sorted(item.iterdir(), key=lambda p: p.name.lower())
                        if sub.is_file() and sub.suffix.lower() == ".lnk"
                    ]
                elif item.is_file() and item.suffix.lower() == ".lnk":
                    lnk_files = [item]
            except Exception as exc:
                discovery.checked.append(f"ярлык {item}: ошибка {exc}")
                continue
            for lnk in lnk_files:
                try:
                    target = reader(lnk)
                except Exception as exc:
                    discovery.checked.append(f"ярлык {lnk}: ошибка {exc}")
                    continue
                target_text = str(target or "").strip().strip('"')
                if not target_text:
                    discovery.checked.append(f"ярлык {lnk}: цель не определена")
                    continue
                target_path = Path(target_text)
                if target_path.suffix.lower() in (".exe", ".dll", ".ico"):
                    program_dir = target_path.parent
                else:
                    program_dir = target_path
                add_source("ярлык", f"{lnk} -> {target_text}", program_dir)

    typical_dirs: list[Path] = []
    if program_files_dirs is not None:
        for base in program_files_dirs:
            typical_dirs.append(Path(base) / "EqualizerAPO")
    else:
        for env_name in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
            value = os.environ.get(env_name)
            if value:
                typical_dirs.append(Path(value) / "EqualizerAPO")
        typical_dirs.append(Path(r"C:\Program Files\EqualizerAPO"))
        typical_dirs.append(Path(r"C:\Program Files (x86)\EqualizerAPO"))
    seen_typical: set[str] = set()
    for path in typical_dirs:
        key = str(path).lower()
        if key in seen_typical:
            continue
        seen_typical.add(key)
        discovery.checked.append(f"поиск: {path}")
        add_source("поиск", f"типовая папка {path}", path)

    drive_roots = [Path(drive) for drive in drives] if drives is not None else _fixed_drive_roots()
    search_seen: set[str] = set()
    for root in drive_roots:
        discovery.checked.append(
            f"поиск на диске {root} (типовые папки и верхний уровень)"
        )
        candidate_dirs: list[Path] = []
        for folder_name in ("Program Files", "Program Files (x86)"):
            base = root / folder_name
            candidate_dirs.append(base / "EqualizerAPO")
            try:
                if base.is_dir():
                    candidate_dirs.extend(
                        child for child in base.iterdir() if child.is_dir()
                    )
            except OSError:
                pass
        candidate_dirs.append(root / "EqualizerAPO")
        try:
            if root.is_dir():
                candidate_dirs.extend(child for child in root.iterdir() if child.is_dir())
        except OSError:
            pass
        for candidate in candidate_dirs:
            key = str(candidate).lower()
            if key in search_seen:
                continue
            search_seen.add(key)
            source = _inspect_install_dir(
                "поиск", f"поиск на диске {root}: {candidate}", candidate
            )
            if source.exists and (source.has_editor or source.has_config or source.has_dll):
                discovery.sources.append(source)

    chosen: InstallSource | None = None
    for source in discovery.sources:
        if source.exists and (source.has_editor or source.has_config):
            chosen = source
            break
    if chosen is None:
        return discovery

    program_dir = Path(chosen.path)
    config_path = program_dir / "config" / "config.txt"
    discovery.program_dir = program_dir
    discovery.config_path = config_path
    discovery.source = chosen.origin
    if create_config and chosen.has_editor and not config_path.is_file():
        config_path, created, error = ensure_equalizerapo_config(program_dir, logger)
        discovery.config_path = config_path
        discovery.config_created = created
        discovery.config_error = error
    return discovery


def programdata_slotar_dir() -> Path:
    root = os.environ.get("ProgramData") or r"C:\ProgramData"
    return Path(root) / "Slotar"


def default_plugin_log_paths() -> list[Path]:
    paths = [programdata_slotar_dir() / PLUGIN_LOG_FILENAME]
    paths.append(Path(tempfile.gettempdir()) / PLUGIN_LOG_FILENAME)
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    paths.append(system_root / "Temp" / PLUGIN_LOG_FILENAME)
    result: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            result.append(path)
    return result


def ensure_programdata_log_dir(
    folder: str | Path | None = None,
    *,
    runner: Callable[..., Any] = subprocess.run,
    logger: Any = None,
) -> bool:
    """Создаёт C:\\ProgramData\\Slotar с правом записи для SYSTEM/Administrators/Users/LocalService."""
    target = Path(folder) if folder is not None else programdata_slotar_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        if logger is not None:
            try:
                logger.warning("Не удалось создать папку для лога плагина %s: %s", target, exc)
            except Exception:
                pass
        return False
    try:
        result = runner(
            [
                "icacls",
                str(target),
                "/grant",
                "*S-1-5-19:(OI)(CI)M",
                "/grant",
                "*S-1-5-18:(OI)(CI)F",
                "/grant",
                "*S-1-5-32-544:(OI)(CI)F",
                "/grant",
                "*S-1-5-32-545:(OI)(CI)M",
                "/T",
                "/Q",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        returncode = int(getattr(result, "returncode", 0) or 0)
        if returncode != 0 and logger is not None:
            try:
                logger.warning(
                    "icacls для %s завершился с кодом %s: %s",
                    target,
                    returncode,
                    (getattr(result, "stderr", "") or getattr(result, "stdout", "") or "")[:200],
                )
            except Exception:
                pass
        return returncode == 0
    except Exception as exc:
        if logger is not None:
            try:
                logger.warning("Не удалось выдать права на папку лога плагина %s: %s", target, exc)
            except Exception:
                pass
        return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_installer(
    destination_dir: str | Path,
    *,
    urlopen: Callable[..., Any] | None = None,
) -> Path:
    """Скачивает официальный установщик EqualizerAPO по прямому URL с проверкой SHA-256."""
    open_func = urlopen or urllib.request.urlopen
    folder = Path(destination_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / EQUALIZERAPO_INSTALLER_NAME
    if target.is_file():
        try:
            if (
                target.stat().st_size == EQUALIZERAPO_INSTALLER_SIZE
                and _sha256_file(target).lower() == EQUALIZERAPO_INSTALLER_SHA256.lower()
            ):
                return target
        except OSError:
            pass
        try:
            target.unlink()
        except OSError:
            pass
    temp = target.with_suffix(target.suffix + ".part")
    headers = {"User-Agent": "Slotar-Soundpad/1.0"}
    try:
        request = urllib.request.Request(EQUALIZERAPO_INSTALLER_URL, headers=headers)
        with open_func(request, timeout=180) as response:
            response_headers = getattr(response, "headers", None)
            content_type = ""
            if response_headers is not None:
                content_type = str(response_headers.get("Content-Type", "")).lower()
            if "html" in content_type or content_type.startswith("text/"):
                raise EqualizerApoError(
                    "SourceForge вернул HTML-страницу вместо прямого установщика EqualizerAPO"
                )
            with temp.open("wb") as handle:
                shutil.copyfileobj(response, handle)
        if not temp.is_file():
            raise EqualizerApoError("Установщик EqualizerAPO не был сохранён")
        with temp.open("rb") as handle:
            magic = handle.read(2)
        if magic != b"MZ":
            raise EqualizerApoError(
                "Скачанный файл не является установщиком Windows (EqualizerAPO)"
            )
        size = temp.stat().st_size
        if size <= 0:
            raise EqualizerApoError("Скачанный установщик EqualizerAPO пустой")
        if size != EQUALIZERAPO_INSTALLER_SIZE:
            raise EqualizerApoError(
                "Размер скачанного установщика EqualizerAPO "
                f"({size}) не совпадает с ожидаемым ({EQUALIZERAPO_INSTALLER_SIZE})"
            )
        actual_sha = _sha256_file(temp).lower()
        expected_sha = EQUALIZERAPO_INSTALLER_SHA256.lower()
        if actual_sha != expected_sha:
            raise EqualizerApoError(
                "Контрольная сумма скачанного установщика EqualizerAPO не совпадает с ожидаемой"
            )
        os.replace(temp, target)
        return target
    except EqualizerApoError:
        raise
    except Exception as exc:
        raise EqualizerApoError(f"Не удалось скачать установщик EqualizerAPO: {exc}") from exc
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def find_device_selector_pids(
    program_dir: str | Path | None = None,
    *,
    started_after: float = 0.0,
    process_iter: Callable[..., Any] | None = None,
) -> list[int]:
    try:
        import psutil
    except Exception:
        return []
    iterator = process_iter or psutil.process_iter
    try:
        entries = iterator(["pid", "name", "create_time", "exe"])
    except Exception:
        try:
            entries = iterator()
        except Exception:
            return []
    pids: list[int] = []
    for entry in entries:
        try:
            info = getattr(entry, "info", None)
            if info is None:
                if isinstance(entry, dict):
                    info = entry
                else:
                    info = {
                        "pid": getattr(entry, "pid", 0),
                        "name": getattr(entry, "name", lambda: "")(),
                        "create_time": getattr(entry, "create_time", lambda: 0.0)(),
                        "exe": getattr(entry, "exe", lambda: "")(),
                    }
            name = str(info.get("name") or "").lower()
            if name != DEVICE_SELECTOR_PROCESS_NAME.lower():
                continue
            pid = int(info.get("pid") or 0)
            if pid <= 0:
                continue
            created = float(info.get("create_time") or 0.0)
            if started_after and created and created < started_after - 1.0:
                continue
            pids.append(pid)
        except Exception:
            continue
    return sorted(set(pids))


def close_device_selector_windows(
    pid: int | None = None,
    title_substrings: tuple[str, ...] = (),
) -> bool:
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.EnumWindows.argtypes = [enum_proc, ctypes.c_void_p]
        user32.EnumWindows.restype = ctypes.c_bool
        user32.GetWindowThreadProcessId.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.PostMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        user32.PostMessageW.restype = ctypes.c_bool
        found = {"value": False}
        target_pid = int(pid) if pid is not None and int(pid) > 0 else 0
        lowered_titles = tuple(item.lower() for item in title_substrings if item)

        def callback(hwnd: Any, _lparam: Any) -> bool:
            process_id = ctypes.c_uint32()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
            matched = bool(target_pid and process_id.value == target_pid)
            if not matched and lowered_titles:
                buffer = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, buffer, 512)
                title = buffer.value.lower()
                matched = any(fragment in title for fragment in lowered_titles)
            if matched:
                user32.PostMessageW(hwnd, 0x0010, None, None)  # WM_CLOSE
                found["value"] = True
            return True

        user32.EnumWindows(enum_proc(callback), None)
        return bool(found["value"])
    except Exception:
        return False


def close_installer_title_windows() -> bool:
    return close_device_selector_windows(None, INSTALLER_HELPER_WINDOW_TITLES)


def terminate_device_selector_process(pid: int) -> bool:
    try:
        import psutil

        process = psutil.Process(int(pid))
        process.terminate()
        try:
            process.wait(timeout=2.0)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass
        return True
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.TerminateProcess.restype = ctypes.c_bool
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            handle = kernel32.OpenProcess(0x0001, False, int(pid))
            if handle:
                try:
                    return bool(kernel32.TerminateProcess(handle, 1))
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            return False
    return False


def run_installer_silent(
    installer_path: str | Path,
    *,
    popen: Callable[..., Any] = subprocess.Popen,
    find_device_selector: Callable[..., list[int]] = find_device_selector_pids,
    close_device_selector: Callable[[int], Any] = close_device_selector_windows,
    force_close_device_selector: Callable[[int], Any] = terminate_device_selector_process,
    close_title_windows: Callable[[], Any] = close_installer_title_windows,
    program_dir: str | Path | None = None,
    poll_interval: float = 0.2,
    close_grace: float = 1.5,
    timeout: float = 600.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Запускает установщик с /S и автоматически убирает окна DeviceSelector и Testing APO.

    В NSIS-скрипте EqualizerAPO 1.4.2 нет ключа, отключающего DeviceSelector.exe /i
    при /S. Установка файлов и regsvr32 выполняются до запуска DeviceSelector,
    а его ненулевой код возврата лишь выставляет флаг перезагрузки, не отменяя
    установку. Поэтому все окна DeviceSelector/Testing APO закрываются через WM_CLOSE
    на протяжении всей установки, а при появлении модальных окон процесс helper
    принудительно завершается после close_grace.
    """
    installer = Path(installer_path)
    if not installer.is_file() or installer.stat().st_size <= 0:
        raise EqualizerApoError(f"Установщик EqualizerAPO не найден: {installer}")
    try:
        process = popen(
            [str(installer), "/S"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        raise EqualizerApoError(f"Не удалось запустить установщик EqualizerAPO: {exc}") from exc

    started_wall = time.time()
    started = clock()
    seen: dict[int, float] = {}
    forced: set[int] = set()
    rc: int | None = None
    try:
        while True:
            now = clock()
            try:
                pids = list(find_device_selector(program_dir, started_after=started_wall))
            except TypeError:
                try:
                    pids = list(find_device_selector(program_dir))
                except Exception:
                    pids = []
            except Exception:
                pids = []
            try:
                close_title_windows()
            except Exception:
                pass
            for pid in pids:
                if pid not in seen:
                    seen[pid] = now
                try:
                    close_device_selector(pid)
                except Exception:
                    pass
                if pid not in forced and now - seen[pid] >= close_grace:
                    try:
                        force_close_device_selector(pid)
                    except Exception:
                        pass
                    forced.add(pid)
            rc = process.poll()
            if rc is not None:
                for pid in pids:
                    if pid not in forced:
                        try:
                            force_close_device_selector(pid)
                        except Exception:
                            pass
                        forced.add(pid)
                try:
                    close_title_windows()
                except Exception:
                    pass
                break
            if now - started >= timeout:
                try:
                    process.kill()
                except Exception:
                    pass
                raise EqualizerApoError(
                    "Установщик EqualizerAPO не завершился за отведённое время"
                )
            sleep(poll_interval)
    except EqualizerApoError:
        raise
    except Exception as exc:
        try:
            process.kill()
        except Exception:
            pass
        raise EqualizerApoError(f"Ошибка во время установки EqualizerAPO: {exc}") from exc
    returncode = int(rc or 0)
    if returncode != 0:
        raise EqualizerApoError(
            f"Установщик EqualizerAPO завершился с кодом ошибки {returncode}"
        )


def _log_to(logger: Any, level: str, message: str, *args: Any) -> None:
    if logger is None:
        return
    try:
        getattr(logger, level)(message, *args)
    except Exception:
        pass


def _run_service_command(
    runner: Callable[..., Any],
    args: list[str],
    timeout: float,
    logger: Any = None,
) -> tuple[int, str]:
    command_text = " ".join(str(item) for item in args)
    try:
        result = runner(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        returncode = int(getattr(result, "returncode", 0) or 0)
        output = (
            str(getattr(result, "stdout", "") or "")
            + " "
            + str(getattr(result, "stderr", "") or "")
        ).strip()
        _log_to(
            logger,
            "info",
            "Команда службы %s: код возврата %s%s",
            command_text,
            returncode,
            f", вывод: {output[:200]}" if output else "",
        )
        return returncode, output
    except Exception as exc:
        _log_to(logger, "warning", "Команда службы %s не выполнена: %s", command_text, exc)
        return -1, str(exc)


def _query_service_state(
    service: str,
    runner: Callable[..., Any],
    logger: Any = None,
) -> str:
    returncode, output = _run_service_command(
        runner, ["sc.exe", "query", service], timeout=10.0, logger=logger
    )
    if returncode != 0:
        return ""
    upper = output.upper()
    for state in ("RUNNING", "STOPPED", "START_PENDING", "STOP_PENDING", "PAUSED"):
        if state in upper:
            return state
    match = re.search(r"STATE\s*:\s*\d+\s+(\w+)", output, re.IGNORECASE)
    return match.group(1).upper() if match else ""


def _wait_service_state(
    service: str,
    desired: str,
    timeout: float,
    *,
    runner: Callable[..., Any],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    logger: Any = None,
) -> bool:
    deadline = clock() + max(0.1, timeout)
    while True:
        state = _query_service_state(service, runner, logger)
        if state == desired:
            return True
        if clock() >= deadline:
            _log_to(
                logger,
                "warning",
                "Служба %s не достигла состояния %s за %.1f с (текущее: %s)",
                service,
                desired,
                timeout,
                state or "неизвестно",
            )
            return False
        sleep(0.5)


def _restart_audiodg_processes(
    process_iter: Callable[..., Any] | None = None,
    logger: Any = None,
) -> int:
    try:
        import psutil
    except Exception:
        return 0
    iterator = process_iter or psutil.process_iter
    try:
        entries = iterator(["pid", "name"])
    except Exception:
        try:
            entries = iterator()
        except Exception:
            return 0
    terminated = 0
    for entry in entries:
        try:
            info = getattr(entry, "info", None)
            if info is None:
                if isinstance(entry, dict):
                    info = entry
                else:
                    info = {
                        "pid": getattr(entry, "pid", 0),
                        "name": getattr(entry, "name", lambda: "")(),
                    }
            name = str(info.get("name") or "").lower()
            if name != "audiodg.exe":
                continue
            pid = int(info.get("pid") or 0)
            if hasattr(entry, "terminate"):
                entry.terminate()
            elif pid > 0:
                psutil.Process(pid).terminate()
            else:
                continue
            terminated += 1
            _log_to(logger, "info", "Процесс audiodg.exe (PID %s) завершён", pid)
        except Exception as exc:
            _log_to(logger, "warning", "Не удалось завершить audiodg.exe: %s", exc)
    return terminated


def restart_audio_service(
    *,
    runner: Callable[..., Any] = subprocess.run,
    process_iter: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    timeout: float = 20.0,
    logger: Any = None,
) -> bool:
    """Устойчиво перезапускает Audiosrv с участием AudioEndpointBuilder и audiodg.exe."""
    _log_to(logger, "info", "Перезапуск службы Audiosrv")
    quick_rc, _quick_output = _run_service_command(
        runner,
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "Restart-Service -Name Audiosrv -Force -ErrorAction Stop",
        ],
        timeout=max(timeout, 10.0),
        logger=logger,
    )
    success = quick_rc == 0
    if not success:
        _log_to(
            logger,
            "warning",
            "Restart-Service Audiosrv завершился с кодом %s, перехожу к пошаговому перезапуску",
            quick_rc,
        )
        _run_service_command(
            runner, ["sc.exe", "stop", "Audiosrv"], timeout=timeout, logger=logger
        )
        if not _wait_service_state(
            "Audiosrv",
            "STOPPED",
            timeout,
            runner=runner,
            sleep=sleep,
            clock=clock,
            logger=logger,
        ):
            _run_service_command(
                runner,
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    "Stop-Service -Name Audiosrv -Force -ErrorAction SilentlyContinue",
                ],
                timeout=max(timeout, 10.0),
                logger=logger,
            )
            if not _wait_service_state(
                "Audiosrv",
                "STOPPED",
                timeout,
                runner=runner,
                sleep=sleep,
                clock=clock,
                logger=logger,
            ):
                success = False
            else:
                success = True
        else:
            success = True

        if success:
            _run_service_command(
                runner,
                ["sc.exe", "stop", "AudioEndpointBuilder"],
                timeout=timeout,
                logger=logger,
            )
            if not _wait_service_state(
                "AudioEndpointBuilder",
                "STOPPED",
                timeout,
                runner=runner,
                sleep=sleep,
                clock=clock,
                logger=logger,
            ):
                restart_rc, _restart_output = _run_service_command(
                    runner,
                    [
                        "powershell",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-Command",
                        "Restart-Service -Name AudioEndpointBuilder -Force -ErrorAction Stop",
                    ],
                    timeout=max(timeout, 10.0),
                    logger=logger,
                )
                if restart_rc != 0:
                    _log_to(
                        logger,
                        "warning",
                        "Перезапуск AudioEndpointBuilder завершился с кодом %s",
                        restart_rc,
                    )

        if success:
            _run_service_command(
                runner,
                ["sc.exe", "start", "AudioEndpointBuilder"],
                timeout=timeout,
                logger=logger,
            )
            if not _wait_service_state(
                "AudioEndpointBuilder",
                "RUNNING",
                timeout,
                runner=runner,
                sleep=sleep,
                clock=clock,
                logger=logger,
            ):
                start_rc, _start_output = _run_service_command(
                    runner,
                    [
                        "powershell",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-Command",
                        "Start-Service -Name AudioEndpointBuilder -ErrorAction Stop",
                    ],
                    timeout=max(timeout, 10.0),
                    logger=logger,
                )
                if start_rc != 0 or not _wait_service_state(
                    "AudioEndpointBuilder",
                    "RUNNING",
                    timeout,
                    runner=runner,
                    sleep=sleep,
                    clock=clock,
                    logger=logger,
                ):
                    success = False

        if success:
            _run_service_command(
                runner, ["sc.exe", "start", "Audiosrv"], timeout=timeout, logger=logger
            )
            if not _wait_service_state(
                "Audiosrv",
                "RUNNING",
                timeout,
                runner=runner,
                sleep=sleep,
                clock=clock,
                logger=logger,
            ):
                start_rc, _start_output = _run_service_command(
                    runner,
                    [
                        "powershell",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-Command",
                        "Start-Service -Name Audiosrv -ErrorAction Stop",
                    ],
                    timeout=max(timeout, 10.0),
                    logger=logger,
                )
                if start_rc != 0 or not _wait_service_state(
                    "Audiosrv",
                    "RUNNING",
                    timeout,
                    runner=runner,
                    sleep=sleep,
                    clock=clock,
                    logger=logger,
                ):
                    success = False

    if not success:
        _log_to(
            logger,
            "warning",
            "Не удалось перезапустить Audiosrv/AudioEndpointBuilder. Требуется перезагрузка компьютера.",
        )
        return False

    terminated = _restart_audiodg_processes(process_iter, logger)
    _log_to(
        logger,
        "info",
        "Службы Audiosrv/AudioEndpointBuilder перезапущены, audiodg.exe завершено: %s",
        terminated,
    )
    return True


def _tail_text(path: Path, max_lines: int = 200) -> str:
    try:
        if not path.is_file():
            return f"[файл не найден: {path}]"
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            lines = stream.readlines()
        tail = lines[-max_lines:]
        prefix = (
            f"[показаны последние {len(tail)} из {len(lines)} строк]\n"
            if len(lines) > max_lines
            else ""
        )
        return prefix + "".join(tail).rstrip("\n")
    except Exception as exc:
        return f"[ошибка чтения {path}: {exc}]"


def _registry_type_name(value_type: int) -> str:
    names = {
        REG_SZ: "REG_SZ",
        REG_DWORD: "REG_DWORD",
        REG_MULTI_SZ: "REG_MULTI_SZ",
        REG_EXPAND_SZ: "REG_EXPAND_SZ",
    }
    return names.get(int(value_type), f"type={int(value_type)}")


def _format_registry_value(value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        encoded = base64.b64encode(bytes(value)).decode("ascii")
        return f"<bytes {len(value)}: {encoded[:120]}>"
    if isinstance(value, (list, tuple)):
        return repr(list(value))
    return str(value)


def _dump_registry_key(registry: RegistryBackend, path: str, indent: str = "") -> str:
    lines = [f"{indent}{path}"]
    try:
        if not registry.key_exists(path):
            lines.append(f"{indent}  [ключ отсутствует]")
            return "\n".join(lines)
        values = sorted(registry.enum_values(path), key=str.lower)
        if not values:
            lines.append(f"{indent}  [значений нет]")
        for name in values:
            try:
                value, value_type = registry.get_value(path, name)
                lines.append(
                    f"{indent}  {name} ({_registry_type_name(value_type)}) = "
                    f"{_format_registry_value(value)}"
                )
            except Exception as exc:
                lines.append(f"{indent}  {name}: [ошибка чтения: {exc}]")
        for subkey in sorted(registry.enum_subkeys(path), key=str.lower):
            lines.append(
                _dump_registry_key(
                    registry, path.rstrip("\\") + "\\" + subkey, indent + "  "
                )
            )
    except Exception as exc:
        lines.append(f"{indent}  [ошибка чтения ключа: {exc}]")
    return "\n".join(lines)


def _collect_services_diagnostics(
    runner: Callable[..., Any] = subprocess.run,
    timeout: float = 10.0,
) -> str:
    command = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        "Get-Service -Name Audiosrv,AudioEndpointBuilder -ErrorAction SilentlyContinue | "
        "ForEach-Object { \"$($_.Name)|$($_.Status)|$($_.StartType)\" }",
    ]
    try:
        result = runner(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        returncode = int(getattr(result, "returncode", 0) or 0)
        stdout = str(getattr(result, "stdout", "") or "")
        stderr = str(getattr(result, "stderr", "") or "")
        parsed: dict[str, tuple[str, str]] = {}
        for line in stdout.splitlines():
            parts = [part.strip() for part in line.split("|")]
            if len(parts) >= 3:
                parsed[parts[0].lower()] = (parts[1], parts[2])
        lines = [f"Код возврата команды Get-Service: {returncode}"]
        for name in ("Audiosrv", "AudioEndpointBuilder"):
            entry = parsed.get(name.lower())
            if entry is not None:
                lines.append(f"{name}: State={entry[0]}, StartType={entry[1]}")
            else:
                lines.append(f"{name}: [не удалось получить статус]")
        if stderr.strip():
            lines.append(f"stderr: {stderr.strip()[:500]}")
        return "\n".join(lines)
    except Exception as exc:
        return f"[ошибка получения статуса служб: {exc}]"


def _collect_processes_diagnostics(process_iter: Callable[..., Any] | None = None) -> str:
    target_names = {DEVICE_SELECTOR_PROCESS_NAME.lower(), "audiodg.exe"}
    try:
        import psutil
    except Exception as exc:
        return f"[psutil недоступен: {exc}]"
    iterator = process_iter or psutil.process_iter
    try:
        entries = iterator(["pid", "name", "exe"])
    except Exception:
        try:
            entries = iterator()
        except Exception as exc:
            return f"[ошибка перечисления процессов: {exc}]"
    lines: list[str] = []
    for entry in entries:
        try:
            info = getattr(entry, "info", None)
            if info is None:
                if isinstance(entry, dict):
                    info = entry
                else:
                    info = {
                        "pid": getattr(entry, "pid", 0),
                        "name": getattr(entry, "name", lambda: "")(),
                        "exe": getattr(entry, "exe", lambda: "")(),
                    }
            name = str(info.get("name") or "")
            if name.lower() not in target_names:
                continue
            lines.append(
                f"{name}: PID={info.get('pid')}, EXE={info.get('exe') or '[недоступно]'}"
            )
        except Exception as exc:
            lines.append(f"[ошибка чтения процесса: {exc}]")
    return "\n".join(lines) if lines else "Процессы audiodg.exe / DeviceSelector.exe не найдены."


class EqualizerApoManager:
    def __init__(
        self,
        *,
        program_dir: str | Path | None = None,
        config_path: str | Path | None = None,
        dll_source: str | Path | None = None,
        data_dir_path: str | Path | None = None,
        plugin_log_path: str | Path | None = None,
        registry: RegistryBackend | None = None,
        admin_check: Callable[[], bool] | None = None,
        downloader: Callable[[Path], Path] | None = None,
        installer_runner: Callable[[Path], Any] | None = None,
        service_restarter: Callable[[], bool] | None = None,
        logger: Any = None,
    ) -> None:
        explicit_program_dir = Path(program_dir) if program_dir is not None else None
        explicit_config_path = Path(config_path) if config_path is not None else None
        if explicit_program_dir is None and explicit_config_path is not None:
            explicit_program_dir = explicit_config_path.parent.parent
        self._explicit_program_dir: Path | None = explicit_program_dir
        self._explicit_config_path: Path | None = explicit_config_path
        self.program_dir: Path | None = explicit_program_dir
        self.config_path: Path | None = (
            explicit_config_path
            if explicit_config_path is not None
            else (
                explicit_program_dir / "config" / "config.txt"
                if explicit_program_dir is not None
                else None
            )
        )
        self._cached_program_dir: Path | None = explicit_program_dir
        self._discovery: InstallDiscovery | None = None
        self.dll_source = Path(dll_source) if dll_source is not None else resource(DLL_TARGET_NAME)
        self.data_dir = Path(data_dir_path) if data_dir_path is not None else data_dir()
        self.backup_path = self.data_dir / "equalizer_apo_backup.json"
        if plugin_log_path is not None:
            self.plugin_log_path = Path(plugin_log_path)
            self._extra_plugin_log_paths: list[Path] = []
        else:
            paths = default_plugin_log_paths()
            self.plugin_log_path = paths[0]
            self._extra_plugin_log_paths = paths[1:]
        self.registry = registry if registry is not None else WinRegistryBackend()
        self.admin_check = admin_check or is_admin
        self.downloader = downloader or download_installer
        if installer_runner is None:
            self.installer_runner = lambda path: run_installer_silent(path)
        else:
            self.installer_runner = installer_runner
        self.service_restarter = service_restarter or restart_audio_service
        self.logger = logger or get_logger("equalizer_apo")

    @property
    def target_dll_path(self) -> Path | None:
        if self.config_path is None:
            return None
        return self.config_path.parent / DLL_TARGET_NAME

    @property
    def downloads_dir(self) -> Path:
        return self.data_dir / "downloads"

    def _checked_summary(self) -> str:
        if self._discovery is not None and self._discovery.checked:
            return self._discovery.checked_text()
        if self._explicit_program_dir is not None:
            return f"заданный путь {self._explicit_program_dir}"
        return "реестр, ярлыки меню Пуск, Program Files и фиксированные диски"

    def _not_found_message(self) -> str:
        return f"EqualizerAPO не найден. Проверены места: {self._checked_summary()}"

    def _resolve_explicit(self, create_config: bool) -> bool:
        program_dir = self._explicit_program_dir
        if program_dir is None:
            return False
        config_path = self._explicit_config_path or program_dir / "config" / "config.txt"
        self.program_dir = program_dir
        self.config_path = config_path
        self._cached_program_dir = program_dir
        source = _inspect_install_dir("путь", "Явно заданный путь", program_dir)
        config_created = False
        config_error = ""
        if create_config and source.has_editor and not config_path.is_file():
            config_path, config_created, config_error = ensure_equalizerapo_config(
                program_dir, self.logger
            )
            self.config_path = config_path
            source = _inspect_install_dir("путь", "Явно заданный путь", program_dir)
        installed = source.has_editor or config_path.is_file() or source.has_config
        self._discovery = InstallDiscovery(
            program_dir=program_dir if installed else None,
            config_path=config_path if installed else None,
            source="Явно заданный путь",
            checked=[f"путь: {program_dir}"],
            sources=[source],
            config_created=config_created,
            config_error=config_error,
        )
        return installed

    def resolve_install(self, *, refresh: bool = False, create_config: bool = True) -> bool:
        """Находит реальный путь EqualizerAPO и обновляет program_dir/config_path."""
        if self._explicit_program_dir is not None:
            return self._resolve_explicit(create_config)
        if not refresh and self._cached_program_dir is not None:
            cached = self._cached_program_dir
            config_path = cached / "config" / "config.txt"
            if cached.is_dir() and (
                (cached / "Editor.exe").is_file() or config_path.is_file()
            ):
                self.program_dir = cached
                self.config_path = config_path
                if create_config and (cached / "Editor.exe").is_file() and not config_path.is_file():
                    config_path, created, error = ensure_equalizerapo_config(
                        cached, self.logger
                    )
                    self.config_path = config_path
                    if self._discovery is not None:
                        self._discovery.config_path = config_path
                        self._discovery.config_created = created
                        self._discovery.config_error = error
                return True
            self._cached_program_dir = None
        discovery = find_equalizerapo_install(
            registry=self.registry,
            create_config=create_config,
            logger=self.logger,
        )
        self._discovery = discovery
        if discovery.program_dir is not None:
            self.program_dir = discovery.program_dir
            self.config_path = (
                discovery.config_path
                or discovery.program_dir / "config" / "config.txt"
            )
            self._cached_program_dir = discovery.program_dir
            self._log(
                "info",
                "EqualizerAPO найден: %s (источник: %s)",
                self.program_dir,
                discovery.source,
            )
            if discovery.config_created:
                self._log("info", "Создан пустой config.txt: %s", self.config_path)
            if discovery.config_error:
                self._log(
                    "warning",
                    "Не удалось создать config.txt EqualizerAPO: %s",
                    discovery.config_error,
                )
            return self.config_path.is_file() or (self.program_dir / "Editor.exe").is_file()
        self.program_dir = None
        self.config_path = None
        self._cached_program_dir = None
        self._log("warning", self._not_found_message())
        return False

    def is_installed(self) -> bool:
        return self.resolve_install(create_config=True)

    def list_devices(self) -> list[CaptureDevice]:
        return list_capture_devices(self.registry)

    def _require_admin(self) -> None:
        if not self.admin_check():
            raise EqualizerApoError(
                "Для настройки саундпада в микрофон нужны права администратора. "
                "Запустите Slotar от имени администратора."
            )

    def _log(self, level: str, message: str, *args: Any) -> None:
        try:
            getattr(self.logger, level)(message, *args)
        except Exception:
            pass

    def _plugin_log_paths(self) -> list[Path]:
        return [self.plugin_log_path, *self._extra_plugin_log_paths]

    def ensure_plugin_log_dir(self) -> bool:
        primary = self.plugin_log_path
        if self._extra_plugin_log_paths:
            # Основной путь по умолчанию: C:\ProgramData\Slotar\SlotarMicMixer_load.log
            ok = ensure_programdata_log_dir(primary.parent, logger=self.logger)
            if not ok:
                self._log(
                    "warning",
                    "Не удалось подготовить папку %s; плагин сможет писать лог в TEMP",
                    primary.parent,
                )
            return ok
        try:
            primary.parent.mkdir(parents=True, exist_ok=True)
            return True
        except OSError as exc:
            self._log("warning", "Не удалось создать папку лога плагина %s: %s", primary.parent, exc)
            return False

    def _rotate_plugin_logs(self) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for path in self._plugin_log_paths():
            if not path.is_file():
                continue
            old_path = path.with_name(f"{path.name}.{stamp}.old")
            counter = 1
            while old_path.exists():
                old_path = path.with_name(f"{path.name}.{stamp}-{counter}.old")
                counter += 1
            try:
                os.replace(path, old_path)
                self._log("info", "Старый лог плагина переименован: %s", old_path)
            except OSError as exc:
                self._log(
                    "warning",
                    "Не удалось переименовать старый лог плагина %s: %s",
                    path,
                    exc,
                )

    def _write_plugin_session_marker(self) -> Path | None:
        timestamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        marker = f"{LOG_SESSION_MARKER_PREFIX}{timestamp}\n"
        for path in self._plugin_log_paths():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(marker)
                return path
            except OSError as exc:
                self._log("warning", "Не удалось записать маркер сессии в %s: %s", path, exc)
        return None

    def prepare_plugin_log_session(self, *, rotate: bool = True) -> Path | None:
        """Готовит свежий лог плагина перед настройкой или тестовым воспроизведением."""
        if rotate:
            self.ensure_plugin_log_dir()
            self._rotate_plugin_logs()
        marker_path = self._write_plugin_session_marker()
        if marker_path is not None:
            self._log("info", "Маркер сессии плагина записан в %s", marker_path)
        return marker_path

    def ensure_playback_log_session(self) -> Path | None:
        """Перед тестовым воспроизведением: если маркера сессии нет, ротирует старый лог."""
        for path in self._plugin_log_paths():
            if not path.is_file():
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if LOG_SESSION_MARKER_PREFIX in content:
                return path
        return self.prepare_plugin_log_session(rotate=True)

    def _fx_path(self, guid: str) -> str:
        return f"{MM_CAPTURE}\\{normalize_guid(guid)}\\FxProperties"

    def _child_path(self, guid: str) -> str:
        return f"{CHILD_APOS_PATH}\\{normalize_guid(guid)}"

    def _snapshot_endpoint(self, guid: str) -> dict[str, Any]:
        return {
            "fx": snapshot_key(self.registry, self._fx_path(guid)),
            "child": snapshot_key(self.registry, self._child_path(guid)),
        }

    def _restore_endpoint(self, guid: str, snapshot: dict[str, Any]) -> None:
        restore_key(self.registry, self._fx_path(guid), snapshot.get("fx", {"exists": False}))
        restore_key(
            self.registry, self._child_path(guid), snapshot.get("child", {"exists": False})
        )

    def _load_backup(self) -> dict[str, Any]:
        if not self.backup_path.is_file():
            return {"schema": BACKUP_SCHEMA, "devices": {}}
        try:
            data = json.loads(self.backup_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("schema") != BACKUP_SCHEMA:
                raise ValueError("неизвестный формат")
            devices = data.get("devices")
            if not isinstance(devices, dict):
                devices = {}
            return {"schema": BACKUP_SCHEMA, "devices": devices}
        except Exception as exc:
            self._log("warning", "Не удалось прочитать резервную копию EqualizerAPO: %s", exc)
            return {"schema": BACKUP_SCHEMA, "devices": {}}

    def _save_backup(self, data: dict[str, Any]) -> None:
        self.backup_path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(
            prefix=self.backup_path.name + ".", suffix=".tmp", dir=str(self.backup_path.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
            os.replace(temp_name, self.backup_path)
        finally:
            if os.path.exists(temp_name):
                try:
                    os.remove(temp_name)
                except OSError:
                    pass

    def _device_names(self, guid: str) -> tuple[str, str]:
        try:
            for device in self.list_devices():
                if device.endpoint_id == normalize_guid(guid):
                    return device.endpoint_id, device.display_name
        except Exception:
            pass
        return normalize_guid(guid), normalize_guid(guid)

    def _is_registry_bound(self, guid: str) -> bool:
        try:
            path = self._fx_path(guid)
            if not self.registry.value_exists(path, FX_LFX):
                return False
            value, _ = self.registry.get_value(path, FX_LFX)
            return isinstance(value, str) and value.strip().upper() == EQ_PRE_MIX_GUID.upper()
        except Exception:
            return False

    def status(self, device_guid: str = "", device_name: str = "") -> EqualizerApoStatus:
        installed = self.is_installed()
        guid = ""
        if device_guid:
            try:
                guid = normalize_guid(device_guid)
            except EqualizerApoError:
                guid = ""
        name = device_name
        if guid and not name:
            _guid, detected_name = self._device_names(guid)
            name = detected_name
        if not installed:
            return EqualizerApoStatus(
                installed=False,
                configured=False,
                device_guid=guid,
                device_name=name,
                message="EqualizerAPO не найден",
            )
        configured = False
        if guid:
            try:
                configured = _contains_slotar_block(_read_text_exact(self.config_path), guid) and self._is_registry_bound(guid)
            except Exception as exc:
                return EqualizerApoStatus(
                    installed=True,
                    configured=False,
                    device_guid=guid,
                    device_name=name,
                    message=f"Ошибка: {exc}",
                )
        if configured:
            return EqualizerApoStatus(
                installed=True,
                configured=True,
                device_guid=guid,
                device_name=name,
                message=f"Настроено для: {name or guid}",
            )
        return EqualizerApoStatus(
            installed=True,
            configured=False,
            device_guid=guid,
            device_name=name,
            message="EqualizerAPO установлен, настройка не выполнена",
        )

    def check_setup(self, device_guid: str, device_name: str = "") -> SetupReport:
        endpoint = normalize_guid(device_guid)
        checks: list[SetupCheck] = []
        installed = self.resolve_install(create_config=True)
        config_exists = bool(self.config_path is not None and self.config_path.is_file())
        editor_exists = bool(
            self.program_dir is not None and (self.program_dir / "Editor.exe").is_file()
        )
        if installed:
            install_detail = (
                f"config.txt: {'есть' if config_exists else 'нет'}, "
                f"Editor.exe: {'есть' if editor_exists else 'нет'}"
            )
        else:
            install_detail = (
                f"EqualizerAPO не найден; проверены: {self._checked_summary()}"
            )
        checks.append(
            SetupCheck(
                title="EqualizerAPO установлен",
                ok=installed and config_exists and editor_exists,
                detail=install_detail,
            )
        )

        dll_exists = False
        target_dll = self.target_dll_path
        if target_dll is None:
            dll_detail = "EqualizerAPO не найден"
        else:
            dll_detail = f"не найден: {target_dll}"
            try:
                dll_exists = target_dll.is_file() and target_dll.stat().st_size > 0
                if dll_exists:
                    dll_detail = f"{target_dll} ({target_dll.stat().st_size} байт)"
            except OSError as exc:
                dll_detail = f"ошибка доступа: {exc}"
        checks.append(
            SetupCheck(
                title="SlotarMicMixer.dll в config",
                ok=dll_exists,
                detail=dll_detail,
            )
        )

        block_ok = False
        if self.config_path is None:
            block_detail = "EqualizerAPO не найден"
        else:
            try:
                text = _read_text_exact(self.config_path)
                block_ok = _contains_slotar_block(text, endpoint)
                block_detail = (
                    f"блок Device: {endpoint} и VSTPlugin найден"
                    if block_ok
                    else f"блок для {endpoint} не найден в config.txt"
                )
            except Exception as exc:
                block_detail = f"ошибка чтения config.txt: {exc}"
        checks.append(
            SetupCheck(
                title="Блок Device/VSTPlugin в config.txt",
                ok=block_ok,
                detail=block_detail,
            )
        )

        registry_ok = False
        try:
            bound = self._is_registry_bound(endpoint)
            child_exists = self.registry.key_exists(self._child_path(endpoint))
            registry_ok = bound and child_exists
            registry_detail = (
                f"{FX_LFX} = {EQ_PRE_MIX_GUID}"
                if bound
                else f"{FX_LFX} не привязан к EqualizerAPO"
            )
            registry_detail += ", Child APOs есть" if child_exists else ", Child APOs отсутствует"
        except Exception as exc:
            registry_detail = f"ошибка чтения реестра: {exc}"
        checks.append(
            SetupCheck(
                title="Ключи APO в реестре",
                ok=registry_ok,
                detail=registry_detail,
            )
        )

        plugin_ok = False
        log_candidates = self._plugin_log_paths()
        log_path = next((path for path in log_candidates if path.is_file()), log_candidates[0])
        mapping_opened = False
        max_frames_mixed = 0
        max_process_calls = 0
        try:
            if not log_path.is_file():
                plugin_detail = f"лог отсутствует: {log_path}"
            else:
                content = log_path.read_text(encoding="utf-8", errors="replace")
                lines = content.splitlines()
                last_marker = -1
                for index, line in enumerate(lines):
                    if line.startswith(LOG_SESSION_MARKER_PREFIX):
                        last_marker = index
                fresh_lines = lines[last_marker + 1:] if last_marker >= 0 else lines
                fresh_text = "\n".join(fresh_lines)
                mapping_opened = "mapping opened" in fresh_text
                frame_values = [
                    int(value) for value in re.findall(r"frames_mixed=(\d+)", fresh_text)
                ]
                max_frames_mixed = max(frame_values) if frame_values else 0
                call_values = [
                    int(value) for value in re.findall(r"process_calls=(\d+)", fresh_text)
                ]
                max_process_calls = max(call_values) if call_values else 0
                plugin_ok = mapping_opened and max_frames_mixed > 0
                suffix = (
                    f"mapping opened: {'да' if mapping_opened else 'нет'}, "
                    f"frames_mixed={max_frames_mixed}, process_calls={max_process_calls} "
                    f"({log_path})"
                )
                if plugin_ok:
                    plugin_detail = f"плагин работает: {suffix}"
                elif max_process_calls == 0 and max_frames_mixed == 0:
                    plugin_detail = f"лог есть, но нет вызовов processReplacing: {suffix}"
                else:
                    plugin_detail = f"лог есть, но плагин не обработал звук: {suffix}"
        except Exception as exc:
            plugin_detail = f"лог есть, но ошибка чтения лога: {exc}"
        checks.append(
            SetupCheck(
                title="Плагин SlotarMicMixer загружен и обработал звук",
                ok=plugin_ok,
                detail=plugin_detail,
            )
        )

        all_ok = all(check.ok for check in checks)
        hint = ""
        if not plugin_ok:
            hint = (
                "Перезапустите Audiosrv или компьютер, проверьте, что микрофон выбран в EqualizerAPO."
            )
        elif not all_ok:
            hint = "Нажмите «Переприменить настройку» или повторите настройку."
        self._log(
            "info",
            "Проверка настройки %s: %s",
            endpoint,
            "OK" if all_ok else "есть ошибки",
        )
        return SetupReport(ok=all_ok, checks=checks, hint=hint)

    def reapply(self, device: CaptureDevice) -> ConfigureResult:
        self._log(
            "info",
            "Повторное применение настройки саундпада в микрофон: %s",
            device.display_name,
        )
        if not self.is_installed():
            raise EqualizerApoError(self._not_found_message())
        return self.configure(device)

    def _diagnostics_report_text(
        self,
        device_guid: str = "",
        device_name: str = "",
        *,
        runner: Callable[..., Any] | None = None,
        process_iter: Callable[..., Any] | None = None,
    ) -> str:
        lines: list[str] = []
        lines.append("Slotar diagnostic report")
        try:
            lines.append(f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}")
        except Exception as exc:
            lines.append(f"Generated: [ошибка: {exc}]")
        lines.append("")

        lines.append("== Windows ==")
        for title, getter in (
            ("platform.platform()", lambda: platform.platform()),
            ("platform.version()", lambda: platform.version()),
            ("architecture", lambda: f"{platform.machine()} / {platform.architecture()[0]}"),
            ("Slotar version", lambda: SLOTAR_VERSION),
        ):
            try:
                lines.append(f"{title}: {getter()}")
            except Exception as exc:
                lines.append(f"{title}: [ошибка: {exc}]")
        lines.append("")

        lines.append("== SlotarMicMixer.dll ==")
        for label, path in (
            ("Установленная DLL", self.target_dll_path),
            ("Исходная DLL Slotar", self.dll_source),
        ):
            try:
                if path is None:
                    lines.append(f"{label}: [EqualizerAPO не найден]")
                    continue
                if path.is_file():
                    size = path.stat().st_size
                    sha = _sha256_file(path)
                    lines.append(f"{label}: {path}")
                    lines.append(f"  размер: {size} байт")
                    lines.append(f"  SHA-256: {sha}")
                else:
                    lines.append(f"{label}: [файл не найден: {path}]")
            except Exception as exc:
                lines.append(f"{label}: [ошибка чтения {path}: {exc}]")
        lines.append("")

        lines.append("== Микрофон ==")
        try:
            guid = normalize_guid(device_guid) if device_guid else "(не выбран)"
            lines.append(f"GUID: {guid}")
            lines.append(f"Имя: {device_name or '(не указано)'}")
        except Exception as exc:
            lines.append(f"GUID: [ошибка: {exc}]")
            lines.append(f"Имя: {device_name or '(не указано)'}")
        lines.append("")

        lines.append("== Поиск EqualizerAPO ==")
        discovery = self._discovery
        if self.program_dir is not None:
            editor_ok = (self.program_dir / "Editor.exe").is_file()
            config_ok = bool(self.config_path is not None and self.config_path.is_file())
            dll_ok = (self.program_dir / "EqualizerAPO.dll").is_file()
            lines.append(f"Использованный путь: {self.program_dir}")
            lines.append(f"Источник: {discovery.source if discovery else 'кэш/заданный путь'}")
            lines.append(
                "Компоненты: "
                f"Editor.exe={'есть' if editor_ok else 'нет'}, "
                f"config.txt={'есть' if config_ok else 'нет'}, "
                f"EqualizerAPO.dll={'есть' if dll_ok else 'нет'}"
            )
        else:
            lines.append("Использованный путь: [EqualizerAPO не найден]")
        if discovery is not None:
            lines.append("Проверенные места:")
            for place in discovery.checked:
                lines.append(f"  - {place}")
            if discovery.sources:
                lines.append("Найденные пути-кандидаты:")
                for source in discovery.sources:
                    lines.append(
                        f"  - [{source.kind}] {source.path} "
                        f"(exists={source.exists}, Editor.exe={source.has_editor}, "
                        f"config.txt={source.has_config}, EqualizerAPO.dll={source.has_dll}); "
                        f"{source.origin}"
                    )
        lines.append("")

        lines.append("== Ключи установки EqualizerAPO в реестре ==")
        try:
            for key in _registry_install_keys(self.registry):
                lines.append(_dump_registry_key(self.registry, key))
                lines.append("")
        except Exception as exc:
            lines.append(f"[ошибка чтения ключей установки: {exc}]")
        lines.append("")

        lines.append("== Конфигурация EqualizerAPO ==")
        try:
            if self.config_path is None:
                lines.append("[EqualizerAPO не найден]")
            else:
                lines.append(f"Путь: {self.config_path}")
                if self.config_path.is_file():
                    lines.append(_read_text_exact(self.config_path).rstrip("\n"))
                else:
                    lines.append("[config.txt не найден]")
        except Exception as exc:
            lines.append(f"[ошибка чтения config.txt: {exc}]")
        lines.append("")

        lines.append("== Реестр ==")
        if device_guid:
            try:
                endpoint = normalize_guid(device_guid)
            except Exception as exc:
                endpoint = ""
                lines.append(f"[ошибка GUID: {exc}]")
            if endpoint:
                try:
                    lines.append(_dump_registry_key(self.registry, self._fx_path(endpoint)))
                except Exception as exc:
                    lines.append(f"[ошибка чтения FxProperties: {exc}]")
                lines.append("")
                try:
                    lines.append(_dump_registry_key(self.registry, self._child_path(endpoint)))
                except Exception as exc:
                    lines.append(f"[ошибка чтения Child APOs: {exc}]")
        else:
            lines.append("[микрофон не выбран, ветки реестра не запрашивались]")
        lines.append("")

        lines.append("== Службы Windows Audio ==")
        try:
            lines.append(
                _collect_services_diagnostics(runner or subprocess.run)
            )
        except Exception as exc:
            lines.append(f"[ошибка получения статуса служб: {exc}]")
        lines.append("")

        lines.append("== Процессы audiodg.exe / DeviceSelector.exe ==")
        try:
            lines.append(_collect_processes_diagnostics(process_iter))
        except Exception as exc:
            lines.append(f"[ошибка перечисления процессов: {exc}]")
        lines.append("")

        lines.append("== slotar.log (последние 200 строк) ==")
        try:
            lines.append(_tail_text(logs_dir() / "slotar.log", 200))
        except Exception as exc:
            lines.append(f"[ошибка чтения slotar.log: {exc}]")
        lines.append("")

        lines.append("== Логи плагина SlotarMicMixer ==")
        for path in self._plugin_log_paths():
            lines.append(f"--- {path} ---")
            try:
                lines.append(_tail_text(path, 200))
            except Exception as exc:
                lines.append(f"[ошибка чтения {path}: {exc}]")
            lines.append("")
        return "\n".join(lines)

    def collect_diagnostics(
        self,
        device_guid: str = "",
        device_name: str = "",
        *,
        output_dir: str | Path | None = None,
        runner: Callable[..., Any] | None = None,
        process_iter: Callable[..., Any] | None = None,
    ) -> Path:
        self.resolve_install(create_config=False)
        directory = Path(output_dir) if output_dir is not None else self.data_dir / "diagnostics"
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise EqualizerApoError(f"Не удалось создать папку диагностики {directory}: {exc}") from exc
        stamp = time.strftime("%Y%m%d-%H%M%S")
        archive = directory / f"slotar_diag_{stamp}.zip"
        counter = 1
        while archive.exists():
            archive = directory / f"slotar_diag_{stamp}-{counter}.zip"
            counter += 1
        report = self._diagnostics_report_text(
            device_guid, device_name, runner=runner, process_iter=process_iter
        )
        try:
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
                zipped.writestr("report.txt", report)
        except Exception as exc:
            try:
                if archive.exists():
                    archive.unlink()
            except OSError:
                pass
            raise EqualizerApoError(f"Не удалось сохранить диагностический архив: {exc}") from exc
        self._log("info", "Диагностический архив сохранён: %s", archive)
        return archive

    def _bind_registry(self, guid: str) -> None:
        endpoint = normalize_guid(guid)
        fx_path = self._fx_path(endpoint)
        child_path = self._child_path(endpoint)
        registry = self.registry

        fx_existed = registry.key_exists(fx_path)
        if not fx_existed:
            original_guids = {name: APO_GUID_KEY for name in FX_GUID_NAMES}
        else:
            original_guids = {}
            for name in FX_GUID_NAMES:
                if not registry.value_exists(fx_path, name):
                    original_guids[name] = APO_GUID_VALUE
                    continue
                value, _ = registry.get_value(fx_path, name)
                if not isinstance(value, str) or not value.strip():
                    original_guids[name] = APO_GUID_VALUE
                elif value.strip().upper() in (EQ_PRE_MIX_GUID.upper(), EQ_POST_MIX_GUID.upper()):
                    original_guids[name] = APO_GUID_VALUE
                else:
                    original_guids[name] = value.strip()

        pre_mix = original_guids.get(FX_LFX, APO_GUID_VALUE)
        if pre_mix == APO_GUID_VALUE and original_guids.get(FX_GFX, APO_GUID_VALUE) == APO_GUID_VALUE:
            pre_mix = original_guids.get(FX_SFX, APO_GUID_VALUE)
        if pre_mix in (APO_GUID_KEY, APO_GUID_VALUE):
            pre_mix = ""

        post_mix = original_guids.get(FX_GFX, APO_GUID_VALUE)
        if (
            original_guids.get(FX_LFX, APO_GUID_VALUE) == APO_GUID_VALUE
            and post_mix == APO_GUID_VALUE
        ):
            post_mix = original_guids.get(FX_MFX, APO_GUID_VALUE)
        if post_mix in (APO_GUID_KEY, APO_GUID_VALUE):
            post_mix = ""

        if not fx_existed:
            registry.create_key(fx_path)
            registry.set_value(fx_path, FX_TITLE_NAME, "Equalizer APO", REG_SZ)

        registry.create_key(child_path)
        for name in FX_GUID_NAMES:
            registry.set_value(child_path, name, original_guids[name], REG_SZ)
        registry.set_value(child_path, "PreMixChild", pre_mix, REG_SZ)
        registry.set_value(child_path, "PostMixChild", post_mix, REG_SZ)
        registry.set_value(child_path, "AllowSilentBufferModification", "false", REG_SZ)
        registry.set_value(child_path, "Version", CHILD_APO_VERSION, REG_SZ)

        registry.set_value(fx_path, FX_LFX, EQ_PRE_MIX_GUID, REG_SZ)
        for name in (FX_SFX, FX_MFX, FX_EFX):
            if registry.value_exists(fx_path, name):
                registry.delete_value(fx_path, name)
        if registry.value_exists(fx_path, FX_DISABLE_ENHANCEMENTS):
            registry.delete_value(fx_path, FX_DISABLE_ENHANCEMENTS)

        if not self._is_registry_bound(endpoint):
            raise EqualizerApoError("Не удалось проверить привязку EqualizerAPO в реестре")

    def configure(self, device: CaptureDevice) -> ConfigureResult:
        endpoint = normalize_guid(device.endpoint_id)
        self._log("info", "Настройка саундпада в микрофон: %s (%s)", device.display_name, endpoint)
        self._require_admin()
        if not self.dll_source.is_file():
            raise EqualizerApoError(f"Не найден плагин SlotarMicMixer: {self.dll_source}")

        self.prepare_plugin_log_session(rotate=True)
        reboot_required = False
        installed = self.resolve_install(create_config=True)
        if not installed:
            self._log("info", "EqualizerAPO не найден, скачивание установщика")
            try:
                installer = Path(self.downloader(self.downloads_dir))
            except EqualizerApoError:
                raise
            except Exception as exc:
                raise EqualizerApoError(
                    f"Не удалось скачать установщик EqualizerAPO: {exc}"
                ) from exc
            if not installer.is_file() or installer.stat().st_size <= 0:
                raise EqualizerApoError("Скачанный установщик EqualizerAPO пустой или не найден")
            self._log("info", "Запуск установщика EqualizerAPO: %s", installer)
            try:
                self.installer_runner(installer)
            except EqualizerApoError:
                raise
            except Exception as exc:
                raise EqualizerApoError(
                    f"Не удалось установить EqualizerAPO: {exc}"
                ) from exc
            if not self.resolve_install(refresh=True, create_config=True):
                raise EqualizerApoError(
                    f"{self._not_found_message()}. "
                    "После установки Editor.exe и config.txt не найдены."
                )
            reboot_required = True

        if not self.resolve_install(refresh=False, create_config=True):
            raise EqualizerApoError(self._not_found_message())
        config_path = self.config_path
        program_dir = self.program_dir
        target_dll = self.target_dll_path
        if config_path is None or program_dir is None or target_dll is None:
            raise EqualizerApoError(self._not_found_message())
        if not (program_dir / "Editor.exe").is_file() or not config_path.is_file():
            raise EqualizerApoError(
                f"EqualizerAPO установлен, но Editor.exe/config.txt не найдены в {program_dir}. "
                f"Проверены места: {self._checked_summary()}"
            )
        self._log("info", "Используется путь EqualizerAPO: %s", program_dir)

        config_original: bytes | None = None
        config_text = ""
        if config_path.is_file():
            try:
                config_original = config_path.read_bytes()
            except OSError as exc:
                raise EqualizerApoError(f"Не удалось прочитать config.txt: {exc}") from exc
            config_text = _read_text_exact(config_path)

        dll_original: bytes | None = None
        if target_dll.is_file():
            try:
                dll_original = target_dll.read_bytes()
            except OSError as exc:
                raise EqualizerApoError(f"Не удалось прочитать текущий плагин: {exc}") from exc

        backups = self._load_backup()
        existing_backup = backups.get("devices", {}).get(endpoint)
        registry_snapshot = self._snapshot_endpoint(endpoint)
        new_config, _removed = upsert_device_block(config_text, endpoint, target_dll)
        config_written = False
        dll_written = False
        registry_changed = False
        try:
            self._log("info", "Копирование SlotarMicMixer.dll в %s", target_dll)
            _write_bytes_atomic(target_dll, self.dll_source.read_bytes())
            dll_written = True

            self._log("info", "Обновление config.txt: блок Device %s", endpoint)
            _write_text_atomic(config_path, new_config)
            config_written = True

            self._log("info", "Привязка EqualizerAPO к устройству %s", endpoint)
            self._bind_registry(endpoint)
            registry_changed = True

            if not _contains_slotar_block(_read_text_exact(config_path), endpoint):
                raise EqualizerApoError("Блок Slotar не найден в config.txt после записи")
        except Exception as exc:
            self._log("error", "Ошибка настройки EqualizerAPO: %s", exc)
            if registry_changed or self.registry.key_exists(self._child_path(endpoint)):
                try:
                    self._restore_endpoint(endpoint, registry_snapshot)
                except Exception:
                    self._log("error", "Не удалось откатить изменения реестра EqualizerAPO")
            if config_written:
                try:
                    if config_original is None:
                        config_path.unlink(missing_ok=True)
                    else:
                        _write_bytes_atomic(config_path, config_original)
                except Exception:
                    self._log("error", "Не удалось откатить config.txt")
            if dll_written:
                try:
                    if dll_original is None:
                        target_dll.unlink(missing_ok=True)
                    else:
                        _write_bytes_atomic(target_dll, dll_original)
                except Exception:
                    self._log("error", "Не удалось откатить SlotarMicMixer.dll")
            if isinstance(exc, EqualizerApoError):
                raise
            raise EqualizerApoError(
                f"Не удалось настроить саундпад в микрофон: {exc}"
            ) from exc

        if existing_backup is None:
            backups["devices"][endpoint] = {
                "device_name": device.display_name,
                "fx": registry_snapshot.get("fx", {"exists": False}),
                "child": registry_snapshot.get("child", {"exists": False}),
            }
        else:
            existing_backup["device_name"] = device.display_name
            backups["devices"][endpoint] = existing_backup
        try:
            self._save_backup(backups)
        except Exception as exc:
            self._log("warning", "Не удалось сохранить резервную копию EqualizerAPO: %s", exc)

        service_ok = False
        try:
            self._log("info", "Перезапуск службы Audiosrv")
            service_ok = bool(self.service_restarter())
        except Exception as exc:
            self._log("warning", "Не удалось перезапустить Audiosrv: %s", exc)
            service_ok = False
        if not service_ok:
            reboot_required = True
            self._log("warning", "Audiosrv не перезапущена, потребуется перезагрузка")
        self._log("info", "Настройка саундпада в микрофон завершена")
        return ConfigureResult(
            message=SUCCESS_MESSAGE,
            reboot_required=reboot_required,
            device=device,
        )

    def _default_unbind(self, guid: str) -> None:
        endpoint = normalize_guid(guid)
        fx_path = self._fx_path(endpoint)
        if self.registry.value_exists(fx_path, FX_LFX):
            value, _ = self.registry.get_value(fx_path, FX_LFX)
            if isinstance(value, str) and value.strip().upper() == EQ_PRE_MIX_GUID.upper():
                self.registry.delete_value(fx_path, FX_LFX)
        if self.registry.key_exists(self._child_path(endpoint)):
            self.registry.delete_tree(self._child_path(endpoint))

    def disconnect(self, device_guid: str | None = None) -> DisconnectResult:
        self._log("info", "Отключение саундпада из микрофона")
        self._require_admin()
        self.resolve_install(create_config=False)
        config_path = self.config_path
        config_original: bytes | None = None
        config_text = ""
        if config_path is not None and config_path.is_file():
            config_original = config_path.read_bytes()
            config_text = _read_text_exact(config_path)
        target_guid = normalize_guid(device_guid) if device_guid else None
        new_config, removed = remove_device_block(
            config_text, target_guid, all_devices=target_guid is None
        )
        backups = self._load_backup()
        backup_devices: dict[str, Any] = backups.get("devices", {})
        if target_guid is not None:
            guids_to_restore = [target_guid]
        else:
            guids_to_restore = list(backup_devices.keys())
            for candidate in find_slotar_block_guids(config_text):
                if candidate not in guids_to_restore:
                    guids_to_restore.append(candidate)
        if config_path is None and not backup_devices and not guids_to_restore:
            raise EqualizerApoError(self._not_found_message())
        current_snapshots = {
            guid: self._snapshot_endpoint(guid) for guid in guids_to_restore
        }
        config_written = False
        registry_restored = False
        try:
            if config_path is not None and (config_path.is_file() or new_config):
                _write_text_atomic(config_path, new_config)
                config_written = True
            for guid in guids_to_restore:
                snapshot = backup_devices.get(guid)
                if snapshot is not None:
                    self._restore_endpoint(
                        guid,
                        {
                            "fx": snapshot.get("fx", {"exists": False}),
                            "child": snapshot.get("child", {"exists": False}),
                        },
                    )
                else:
                    self._default_unbind(guid)
                backup_devices.pop(guid, None)
            registry_restored = True
        except Exception as exc:
            self._log("error", "Ошибка отключения EqualizerAPO: %s", exc)
            if registry_restored or guids_to_restore:
                for guid, snapshot in current_snapshots.items():
                    try:
                        self._restore_endpoint(guid, snapshot)
                    except Exception:
                        pass
            if config_written and config_path is not None:
                try:
                    if config_original is None:
                        config_path.unlink(missing_ok=True)
                    else:
                        _write_bytes_atomic(config_path, config_original)
                except Exception:
                    pass
            raise EqualizerApoError(f"Не удалось отключить саундпад из микрофона: {exc}") from exc

        backups["devices"] = backup_devices
        try:
            if backup_devices:
                self._save_backup(backups)
            elif self.backup_path.exists():
                self.backup_path.unlink()
        except Exception as exc:
            self._log("warning", "Не удалось обновить резервную копию EqualizerAPO: %s", exc)

        service_ok = False
        try:
            self._log("info", "Перезапуск службы Audiosrv")
            service_ok = bool(self.service_restarter())
        except Exception as exc:
            self._log("warning", "Не удалось перезапустить Audiosrv: %s", exc)
        reboot_required = not service_ok
        if reboot_required:
            self._log("warning", "Audiosrv не перезапущена, потребуется перезагрузка")
        self._log("info", "Саундпад отключён из микрофона")
        return DisconnectResult(
            message="Отключено",
            reboot_required=reboot_required,
            removed_blocks=removed,
        )
