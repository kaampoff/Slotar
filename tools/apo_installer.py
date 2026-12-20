"""Транзакционный установщик локального APO Slotar (вариант A).

Скрипт не связан с интерфейсом Slotar 1.4.5 и не изменяет его файлы.
Без явного подтверждения защиты аудиоподсистемы установка не выполняется.
"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import os
import platform
import re
import sys
import tempfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

try:
    import winreg
except ImportError:  # pragma: no cover - только для не-Windows среды
    winreg = None  # type: ignore[assignment]

APO_CLSID = "{59fb4e2b-572e-41b6-a372-0dab09971c5c}"
APO_INTERFACE_IID = "{FD7F2B29-24D0-4B5C-B177-592C39F9CA10}"
APO_FRIENDLY_NAME = "Slotar Microphone APO"
DLL_FILENAME = "SlotarAPO.dll"
SCHEMA_VERSION = 1
TOOL_NAME = "slotar-apo-installer"

MM_CAPTURE = r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
AUDIO_KEY = r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio"
PROTECTION_VALUE = "DisableProtectedAudioDG"
CLASSES_CLSID = rf"HKLM\SOFTWARE\Classes\CLSID\{APO_CLSID}"
CLSID_INPROC = CLASSES_CLSID + r"\InprocServer32"
APO_REG = rf"HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects\{APO_CLSID}"

FX_PREFIX = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}"
FX_LFX = FX_PREFIX + ",1"
FX_GFX = FX_PREFIX + ",2"
FX_SFX = FX_PREFIX + ",5"
FX_MFX = FX_PREFIX + ",6"
FX_EFX = FX_PREFIX + ",7"
FX_MULTI_SFX = FX_PREFIX + ",13"
FX_MULTI_MFX = FX_PREFIX + ",14"
FX_MULTI_EFX = FX_PREFIX + ",15"
OTHER_APO_VALUES = (FX_LFX, FX_GFX, FX_SFX, FX_MFX, FX_EFX, FX_MULTI_SFX, FX_MULTI_MFX, FX_MULTI_EFX)
PROCESSING_SFX = "{d3993a3f-99c2-4402-b5ec-a92a0367664b},5"
DEFAULT_PROCESSING_MODE = "{C18E2F7E-933D-4965-B7D1-1EEF228D2AF3}"
DISABLE_SYSFX = "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},5"
FRIENDLY_NAME_VALUE = "{a45c254e-df1c-4efd-8020-67d146a850e0},14"
CONNECTION_NAME_VALUE = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"
DEVICE_DESC_VALUE = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"

VIRTUAL_KEYWORDS = (
    "virtual",
    "cable",
    "vb-audio",
    "voicemeeter",
    "soundpad",
    "stereo mix",
    "стерео микшер",
    "what u hear",
    "wave link",
)

PROTECTION_CONFIRM_PHRASE = "ИЗМЕНИТЬ ЗАЩИТУ АУДИОПОДСИСТЕМЫ"
DEFAULT_INSTALL_DIR = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "SlotarAPO"
DEFAULT_BACKUP_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "SlotarAPO-backups"


class InstallerError(RuntimeError):
    pass


class UserDeclined(InstallerError):
    pass


class RollbackError(InstallerError):
    pass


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


def _require_winreg() -> Any:
    if winreg is None:
        raise InstallerError("Установщик APO доступен только в Windows")
    return winreg


class WinRegistryBackend:
    def __init__(self, force_64: bool = True) -> None:
        self._winreg = _require_winreg()
        self._force_64 = force_64
        self._access_read = self._winreg.KEY_READ | (
            self._winreg.KEY_WOW64_64KEY if force_64 else 0
        )
        self._access_write = self._winreg.KEY_WRITE | (
            self._winreg.KEY_WOW64_64KEY if force_64 else 0
        )
        self._access_all = self._winreg.KEY_READ | self._winreg.KEY_WRITE | (
            self._winreg.KEY_WOW64_64KEY if force_64 else 0
        )

    @staticmethod
    def _split(path: str) -> tuple[int, str]:
        text = path.strip()
        parts = text.split("\\", 1)
        root_name = parts[0].upper()
        roots = {
            "HKLM": winreg.HKEY_LOCAL_MACHINE,
            "HKEY_LOCAL_MACHINE": winreg.HKEY_LOCAL_MACHINE,
            "HKCR": winreg.HKEY_CLASSES_ROOT,
            "HKEY_CLASSES_ROOT": winreg.HKEY_CLASSES_ROOT,
        }
        if root_name not in roots:
            raise InstallerError(f"Неподдерживаемый корень реестра: {path}")
        sub = parts[1] if len(parts) > 1 else ""
        return roots[root_name], sub

    def _open(self, path: str, access: int, subkey: str | None = None):
        root, sub = self._split(path)
        target = sub if subkey is None else (sub + "\\" + subkey if sub else subkey)
        return winreg.OpenKey(root, target, 0, access)

    def key_exists(self, path: str) -> bool:
        try:
            with self._open(path, self._access_read):
                return True
        except FileNotFoundError:
            return False

    def value_exists(self, path: str, name: str) -> bool:
        try:
            with self._open(path, self._access_read) as key:
                self._winreg.QueryValueEx(key, name)
                return True
        except FileNotFoundError:
            return False

    def get_value(self, path: str, name: str) -> tuple[Any, int]:
        try:
            with self._open(path, self._access_read) as key:
                return self._winreg.QueryValueEx(key, name)
        except FileNotFoundError as exc:
            raise InstallerError(f"Значение не найдено: {path} :: {name}") from exc

    def set_value(self, path: str, name: str, value: Any, value_type: int) -> None:
        self.create_key(path)
        with self._open(path, self._access_write) as key:
            self._winreg.SetValueEx(key, name, 0, value_type, value)

    def delete_value(self, path: str, name: str) -> None:
        if not self.key_exists(path):
            return
        try:
            with self._open(path, self._access_write) as key:
                self._winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return

    def create_key(self, path: str) -> None:
        root, sub = self._split(path)
        with self._winreg.CreateKeyEx(root, sub, 0, self._access_write):
            return

    def delete_key(self, path: str) -> None:
        root, sub = self._split(path)
        view = self._winreg.KEY_WOW64_64KEY if self._force_64 else 0
        try:
            self._winreg.DeleteKeyEx(root, sub, view, 0)
        except FileNotFoundError:
            return

    def delete_tree(self, path: str) -> None:
        if not self.key_exists(path):
            return
        for sub in self.enum_subkeys(path):
            self.delete_tree(path + "\\" + sub)
        self.delete_key(path)

    def enum_subkeys(self, path: str) -> list[str]:
        result: list[str] = []
        try:
            with self._open(path, self._access_read) as key:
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
            with self._open(path, self._access_read) as key:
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
    def __init__(self) -> None:
        self._nodes: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _norm(path: str) -> str:
        return path.replace("/", "\\").strip().lower()

    def _ensure_parents(self, path: str) -> None:
        norm = self._norm(path)
        parts = norm.split("\\")
        for i in range(1, len(parts) + 1):
            node = "\\".join(parts[:i])
            if node not in self._nodes:
                self._nodes[node] = {"values": {}, "subkeys": set()}
            if i > 1:
                parent = "\\".join(parts[: i - 1])
                self._nodes[parent]["subkeys"].add(parts[i - 1])

    def key_exists(self, path: str) -> bool:
        return self._norm(path) in self._nodes

    def value_exists(self, path: str, name: str) -> bool:
        node = self._nodes.get(self._norm(path))
        return bool(node and name.lower() in node["values"])

    def get_value(self, path: str, name: str) -> tuple[Any, int]:
        node = self._nodes.get(self._norm(path))
        if not node or name.lower() not in node["values"]:
            raise InstallerError(f"Значение не найдено: {path} :: {name}")
        original_name, value, value_type = node["values"][name.lower()]
        return copy.deepcopy(value), value_type

    def set_value(self, path: str, name: str, value: Any, value_type: int) -> None:
        self._ensure_parents(path)
        node = self._nodes[self._norm(path)]
        node["values"][name.lower()] = (name, copy.deepcopy(value), int(value_type))

    def delete_value(self, path: str, name: str) -> None:
        node = self._nodes.get(self._norm(path))
        if node:
            node["values"].pop(name.lower(), None)

    def create_key(self, path: str) -> None:
        self._ensure_parents(path)

    def delete_key(self, path: str) -> None:
        norm = self._norm(path)
        self._nodes.pop(norm, None)
        if "\\" in norm:
            parent, child = norm.rsplit("\\", 1)
            parent_node = self._nodes.get(parent)
            if parent_node:
                parent_node["subkeys"].discard(child)

    def delete_tree(self, path: str) -> None:
        norm = self._norm(path)
        prefix = norm + "\\"
        for key in [k for k in self._nodes if k == norm or k.startswith(prefix)]:
            self._nodes.pop(key, None)
        if "\\" in norm:
            parent, child = norm.rsplit("\\", 1)
            parent_node = self._nodes.get(parent)
            if parent_node:
                parent_node["subkeys"].discard(child)

    def enum_subkeys(self, path: str) -> list[str]:
        node = self._nodes.get(self._norm(path))
        return sorted(node["subkeys"]) if node else []

    def enum_values(self, path: str) -> list[str]:
        node = self._nodes.get(self._norm(path))
        if not node:
            return []
        return [entry[0] for entry in node["values"].values()]

    def snapshot_all(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for path, node in sorted(self._nodes.items()):
            result[path] = {
                "values": {
                    name: {"value": copy.deepcopy(value), "type": value_type}
                    for _key, (name, value, value_type) in sorted(
                        node["values"].items(), key=lambda item: item[1][0].lower()
                    )
                },
                "subkeys": sorted(node["subkeys"]),
            }
        return result


@dataclass(frozen=True)
class CaptureDevice:
    index: int
    endpoint_id: str
    friendly_name: str
    description: str
    device_state: int
    fx_value_count: int

    @property
    def display_name(self) -> str:
        if self.description:
            return f"{self.friendly_name} ({self.description})"
        return self.friendly_name


@dataclass(frozen=True)
class InstallPlan:
    device: dict[str, Any]
    fx_path: str
    fx_existed: bool
    fx_existing_values: list[str]
    touched_values: list[str]
    delete_sysfx_value: bool
    protection_path: str
    protection_name: str
    protection_existed: bool
    protection_entry: dict[str, Any] | None
    dll_path: str
    dll_sha256: str
    install_dir: str
    target_dll_path: str
    target_dll_existed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_guid_key(name: str) -> bool:
    return bool(re.fullmatch(r"\{[0-9a-fA-F-]{36}\}", name))


def _normalize_endpoint_id(endpoint_id: str) -> str:
    text = endpoint_id.strip().lower()
    if not text.startswith("{"):
        text = "{" + text
    if not text.endswith("}"):
        text = text + "}"
    return text


def _is_virtual_name(text: str) -> bool:
    low = text.lower()
    return any(keyword in low for keyword in VIRTUAL_KEYWORDS)


def detect_physical_microphones(registry: RegistryBackend | None = None) -> list[CaptureDevice]:
    backend = registry or WinRegistryBackend()
    devices: list[CaptureDevice] = []
    try:
        subkeys = backend.enum_subkeys(MM_CAPTURE)
    except Exception as exc:
        raise InstallerError(f"Не удалось прочитать устройства записи: {exc}") from exc
    for subkey in subkeys:
        if not _is_guid_key(subkey):
            continue
        endpoint_path = MM_CAPTURE + "\\" + subkey
        try:
            state, _ = backend.get_value(endpoint_path, "DeviceState")
        except InstallerError:
            continue
        try:
            state_value = int(state)
        except (TypeError, ValueError):
            continue
        if state_value != 1:
            continue
        friendly = ""
        description = ""
        props_path = endpoint_path + r"\Properties"
        if backend.key_exists(props_path):
            for name in (FRIENDLY_NAME_VALUE, CONNECTION_NAME_VALUE):
                if backend.value_exists(props_path, name):
                    value, _ = backend.get_value(props_path, name)
                    if isinstance(value, str) and value.strip():
                        friendly = value.strip()
                        break
            if backend.value_exists(props_path, DEVICE_DESC_VALUE):
                value, _ = backend.get_value(props_path, DEVICE_DESC_VALUE)
                if isinstance(value, str):
                    description = value.strip()
        if _is_virtual_name(friendly) or _is_virtual_name(description):
            continue
        fx_path = endpoint_path + r"\FxProperties"
        fx_count = len(backend.enum_values(fx_path)) if backend.key_exists(fx_path) else 0
        devices.append(
            CaptureDevice(
                index=0,
                endpoint_id=_normalize_endpoint_id(subkey),
                friendly_name=friendly or "Микрофон",
                description=description,
                device_state=state_value,
                fx_value_count=fx_count,
            )
        )
    devices.sort(key=lambda item: (item.display_name.lower(), item.endpoint_id))
    return [
        CaptureDevice(
            index=index,
            endpoint_id=item.endpoint_id,
            friendly_name=item.friendly_name,
            description=item.description,
            device_state=item.device_state,
            fx_value_count=item.fx_value_count,
        )
        for index, item in enumerate(devices, start=1)
    ]


def format_devices(devices: list[CaptureDevice]) -> str:
    if not devices:
        return "Активные физические микрофоны не найдены."
    lines = ["Найденные физические микрофоны:"]
    for device in devices:
        lines.append(
            f"  [{device.index}] {device.display_name}  "
            f"endpoint={device.endpoint_id}  fx={device.fx_value_count}"
        )
    return "\n".join(lines)


def resolve_device(
    devices: list[CaptureDevice],
    selector: str | None,
    *,
    input_func: Callable[[str], str] = input,
    is_tty: bool | None = None,
) -> CaptureDevice:
    if not devices:
        raise InstallerError("Активные физические микрофоны не найдены")
    if selector is None:
        if len(devices) == 1:
            return devices[0]
        interactive = sys.stdin.isatty() if is_tty is None else is_tty
        if not interactive:
            raise InstallerError("Найдено несколько микрофонов, укажите --device")
        print(format_devices(devices))
        answer = input_func("Выберите номер микрофона (пусто = отмена): ").strip()
        if not answer:
            raise UserDeclined("Выбор устройства отменён")
        selector = answer
    text = selector.strip()
    if text.isdigit():
        number = int(text)
        for device in devices:
            if device.index == number:
                return device
        raise InstallerError(f"Микрофон с номером {number} не найден")
    normalized = _normalize_endpoint_id(text) if text.startswith("{") else text.lower()
    for device in devices:
        if device.endpoint_id == normalized:
            return device
    matches = [
        device
        for device in devices
        if text.lower() in device.display_name.lower()
        or text.lower() in device.endpoint_id.lower()
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise InstallerError(f"Микрофон не найден: {selector}")
    raise InstallerError("Уточните устройство: найдено несколько совпадений")


def encode_registry_value(value: Any, value_type: int) -> dict[str, Any]:
    if winreg is not None and value_type in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
        return {"type": int(value_type), "value": str(value)}
    if winreg is not None and value_type == winreg.REG_MULTI_SZ:
        return {"type": int(value_type), "value": [str(item) for item in value]}
    if winreg is not None and value_type in (winreg.REG_DWORD, winreg.REG_QWORD):
        return {"type": int(value_type), "value": int(value)}
    raw = value if isinstance(value, (bytes, bytearray)) else bytes(value)
    return {
        "type": int(value_type),
        "encoding": "base64",
        "value": base64.b64encode(bytes(raw)).decode("ascii"),
    }


def decode_registry_value(entry: dict[str, Any]) -> tuple[Any, int]:
    value_type = int(entry["type"])
    if entry.get("encoding") == "base64":
        return base64.b64decode(entry["value"]), value_type
    return entry["value"], value_type


def snapshot_tree(backend: RegistryBackend, path: str) -> dict[str, Any]:
    if not backend.key_exists(path):
        return {"exists": False}
    values: dict[str, Any] = {}
    for name in backend.enum_values(path):
        value, value_type = backend.get_value(path, name)
        values[name] = encode_registry_value(value, value_type)
    subkeys = {
        sub: snapshot_tree(backend, path + "\\" + sub)
        for sub in backend.enum_subkeys(path)
    }
    return {"exists": True, "values": values, "subkeys": subkeys}


def restore_tree(backend: RegistryBackend, path: str, snapshot: dict[str, Any]) -> None:
    if not snapshot.get("exists"):
        if backend.key_exists(path):
            backend.delete_tree(path)
        return
    if backend.key_exists(path):
        backend.delete_tree(path)
    backend.create_key(path)
    for name, entry in snapshot.get("values", {}).items():
        value, value_type = decode_registry_value(entry)
        backend.set_value(path, name, value, value_type)
    for sub, child in snapshot.get("subkeys", {}).items():
        restore_tree(backend, path + "\\" + sub, child)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_admin() -> bool:
    if platform.system() != "Windows":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def prepare_plan(
    backend: RegistryBackend,
    device: CaptureDevice,
    dll_path: Path,
    install_dir: Path,
) -> InstallPlan:
    dll_path = dll_path.resolve()
    if not dll_path.is_file():
        raise InstallerError(f"Файл APO не найден: {dll_path}")
    if dll_path.name.lower() != DLL_FILENAME.lower():
        raise InstallerError(f"Ожидается файл {DLL_FILENAME}, получен {dll_path.name}")
    dll_sha = _file_sha256(dll_path)
    endpoint_id = _normalize_endpoint_id(device.endpoint_id)
    endpoint_key = endpoint_id.upper()
    fx_path = MM_CAPTURE + "\\" + endpoint_key + r"\FxProperties"
    existing_values = backend.enum_values(fx_path) if backend.key_exists(fx_path) else []
    for name in OTHER_APO_VALUES:
        if backend.value_exists(fx_path, name):
            value, _ = backend.get_value(fx_path, name)
            if isinstance(value, str) and value.strip() and value.strip().lower() != APO_CLSID.lower():
                raise InstallerError(
                    "На устройстве уже настроен другой APO в "
                    f"{name}: {value}. Установка остановлена, чтобы не менять чужие эффекты."
                )
            if isinstance(value, str) and value.strip().lower() == APO_CLSID.lower():
                raise InstallerError(
                    "Slotar APO уже подключён к этому устройству. Сначала выполните restore."
                )
    touched = [FX_SFX]
    if not backend.value_exists(fx_path, PROCESSING_SFX):
        touched.append(PROCESSING_SFX)
    delete_sysfx = backend.value_exists(fx_path, DISABLE_SYSFX)
    if delete_sysfx:
        touched.append(DISABLE_SYSFX)
    protection_entry: dict[str, Any] | None = None
    protection_existed = backend.value_exists(AUDIO_KEY, PROTECTION_VALUE)
    if protection_existed:
        value, value_type = backend.get_value(AUDIO_KEY, PROTECTION_VALUE)
        protection_entry = encode_registry_value(value, value_type)
    target_dll = (install_dir / DLL_FILENAME).resolve()
    return InstallPlan(
        device={
            "endpoint_id": endpoint_id,
            "friendly_name": device.friendly_name,
            "description": device.description,
        },
        fx_path=fx_path,
        fx_existed=backend.key_exists(fx_path),
        fx_existing_values=existing_values,
        touched_values=touched,
        delete_sysfx_value=delete_sysfx,
        protection_path=AUDIO_KEY,
        protection_name=PROTECTION_VALUE,
        protection_existed=protection_existed,
        protection_entry=protection_entry,
        dll_path=str(dll_path),
        dll_sha256=dll_sha,
        install_dir=str(install_dir.resolve()),
        target_dll_path=str(target_dll),
        target_dll_existed=target_dll.is_file(),
    )


def create_backup(
    backend: RegistryBackend,
    plan: InstallPlan,
    backup_dir: Path,
) -> tuple[dict[str, Any], Path]:
    backup_dir = backup_dir.resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    endpoint_fx_snapshot = snapshot_tree(backend, plan.fx_path)
    files_info: dict[str, Any] = {
        "install_dir": plan.install_dir,
        "dll_path": plan.target_dll_path,
        "existed": plan.target_dll_existed,
        "previous_backup": None,
        "installed_sha256": plan.dll_sha256,
    }
    target_dll = Path(plan.target_dll_path)
    if target_dll.is_file():
        previous_dir = backup_dir / "files"
        previous_dir.mkdir(parents=True, exist_ok=True)
        previous_name = f"previous-SlotarAPO-{_file_sha256(target_dll)[:16]}.dll"
        previous_path = previous_dir / previous_name
        if not previous_path.exists():
            previous_path.write_bytes(target_dll.read_bytes())
        files_info["previous_backup"] = str(previous_path.relative_to(backup_dir))
        files_info["previous_sha256"] = _file_sha256(previous_path)
    backup: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "device": plan.device,
        "plan": plan.to_dict(),
        "registry": {
            "endpoint_fx": {
                "path": plan.fx_path,
                "touched_values": plan.touched_values,
                **endpoint_fx_snapshot,
            },
            "clsid_tree": {"path": CLASSES_CLSID, **snapshot_tree(backend, CLASSES_CLSID)},
            "apo_reg_tree": {"path": APO_REG, **snapshot_tree(backend, APO_REG)},
            "protection": {
                "path": plan.protection_path,
                "name": plan.protection_name,
                "existed": plan.protection_existed,
                "entry": plan.protection_entry,
            },
        },
        "files": files_info,
    }
    backup["sha256"] = _backup_digest(backup)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    short_id = plan.device["endpoint_id"].strip("{}")[:8]
    backup_path = backup_dir / f"backup-{timestamp}-{short_id}.json"
    _write_json_atomic(backup_path, backup)
    latest_path = backup_dir / "latest.json"
    _write_json_atomic(latest_path, {"backup": backup_path.name, "sha256": backup["sha256"]})
    return backup, backup_path


def _backup_digest(backup: dict[str, Any]) -> str:
    copy_backup = {key: value for key, value in backup.items() if key != "sha256"}
    payload = json.dumps(copy_backup, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            try:
                os.remove(temp_name)
            except OSError:
                pass


def load_backup(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InstallerError(f"Не удалось прочитать резервную копию: {exc}") from exc
    if data.get("schema") != SCHEMA_VERSION or data.get("tool") != TOOL_NAME:
        raise InstallerError("Неизвестный формат резервной копии")
    expected = data.get("sha256")
    actual = _backup_digest(data)
    if not expected or expected != actual:
        raise InstallerError("Контрольная сумма резервной копии не совпадает")
    return data


def _verify_fx(backend: RegistryBackend, path: str) -> None:
    if not backend.value_exists(path, FX_SFX):
        raise InstallerError("Не записано значение SFX APO")
    value, _ = backend.get_value(path, FX_SFX)
    if not isinstance(value, str) or value.strip().lower() != APO_CLSID.lower():
        raise InstallerError("Значение SFX APO записано неверно")
    if not backend.value_exists(path, PROCESSING_SFX):
        raise InstallerError("Не записан режим обработки SFX")


def _verify_files(plan: InstallPlan) -> None:
    target = Path(plan.target_dll_path)
    if not target.is_file():
        raise InstallerError(f"APO DLL не найдена после установки: {target}")
    if _file_sha256(target) != plan.dll_sha256:
        raise InstallerError("Контрольная сумма установленной APO DLL не совпадает")


def _verify_protection(backend: RegistryBackend, plan: InstallPlan) -> None:
    if not backend.value_exists(plan.protection_path, plan.protection_name):
        raise InstallerError("Не записано значение защиты аудиоподсистемы")
    value, value_type = backend.get_value(plan.protection_path, plan.protection_name)
    if winreg is not None and value_type != winreg.REG_DWORD:
        raise InstallerError("DisableProtectedAudioDG должен иметь тип DWORD")
    if int(value) != 1:
        raise InstallerError("DisableProtectedAudioDG должен быть равен 1")


def _register_com(backend: RegistryBackend, dll_path: str) -> None:
    backend.create_key(CLASSES_CLSID)
    backend.set_value(CLASSES_CLSID, "", APO_FRIENDLY_NAME, winreg.REG_SZ)
    backend.create_key(CLSID_INPROC)
    backend.set_value(CLSID_INPROC, "", dll_path, winreg.REG_SZ)
    backend.set_value(CLSID_INPROC, "ThreadingModel", "Both", winreg.REG_SZ)
    backend.create_key(APO_REG)
    backend.set_value(APO_REG, "Flags", 15, winreg.REG_DWORD)
    backend.set_value(APO_REG, "FriendlyName", APO_FRIENDLY_NAME, winreg.REG_SZ)
    backend.set_value(APO_REG, "Copyright", "Slotar", winreg.REG_SZ)
    backend.set_value(APO_REG, "MajorVersion", 1, winreg.REG_DWORD)
    backend.set_value(APO_REG, "MinorVersion", 0, winreg.REG_DWORD)
    backend.set_value(APO_REG, "MinInputConnections", 1, winreg.REG_DWORD)
    backend.set_value(APO_REG, "MaxInputConnections", 1, winreg.REG_DWORD)
    backend.set_value(APO_REG, "MinOutputConnections", 1, winreg.REG_DWORD)
    backend.set_value(APO_REG, "MaxOutputConnections", 1, winreg.REG_DWORD)
    backend.set_value(APO_REG, "MaxInstances", 0xFFFFFFFF, winreg.REG_DWORD)
    backend.set_value(APO_REG, "NumAPOInterfaces", 1, winreg.REG_DWORD)
    backend.set_value(APO_REG, "APOInterface0", APO_INTERFACE_IID, winreg.REG_SZ)


def _copy_file_atomic(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=destination.name + ".", suffix=".tmp", dir=str(destination.parent)
    )
    os.close(handle)
    try:
        source_bytes = source.read_bytes()
        with open(temp_name, "wb") as stream:
            stream.write(source_bytes)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, destination)
    finally:
        if os.path.exists(temp_name):
            try:
                os.remove(temp_name)
            except OSError:
                pass


def restore_snapshot(
    backend: RegistryBackend,
    backup: dict[str, Any],
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    reports: list[str] = []
    registry = backup["registry"]
    fx_info = registry["endpoint_fx"]
    fx_path = fx_info["path"]
    original_values = fx_info.get("values", {}) if fx_info.get("exists") else {}
    touched = [name for name in fx_info.get("touched_values", [])]
    for name in touched:
        if not any(key.lower() == name.lower() for key in original_values):
            backend.delete_value(fx_path, name)
    for name, entry in original_values.items():
        value, value_type = decode_registry_value(entry)
        backend.set_value(fx_path, name, value, value_type)
    if not fx_info.get("exists"):
        if backend.key_exists(fx_path) and not backend.enum_values(fx_path):
            backend.delete_key(fx_path)
    reports.append("FxProperties восстановлены")

    restore_tree(backend, registry["clsid_tree"]["path"], registry["clsid_tree"])
    restore_tree(backend, registry["apo_reg_tree"]["path"], registry["apo_reg_tree"])
    reports.append("Регистрация COM/APO восстановлена")

    protection = registry["protection"]
    if protection.get("existed"):
        value, value_type = decode_registry_value(protection["entry"])
        backend.set_value(protection["path"], protection["name"], value, value_type)
    else:
        backend.delete_value(protection["path"], protection["name"])
    reports.append("Защита аудиоподсистемы восстановлена")

    files_info = backup.get("files", {})
    target = Path(files_info.get("dll_path", ""))
    if files_info.get("existed"):
        previous = files_info.get("previous_backup")
        if backup_dir is not None and previous:
            previous_path = (backup_dir / previous).resolve()
            if not previous_path.is_file():
                raise RollbackError(f"Не найдена сохранённая предыдущая DLL: {previous_path}")
            _copy_file_atomic(previous_path, target)
            reports.append("Предыдущая DLL восстановлена")
    else:
        if target.is_file():
            try:
                target.unlink()
            except OSError as exc:
                reports.append(f"Не удалось удалить установленную DLL: {exc}")
            else:
                reports.append("Установленная DLL удалена")
        install_dir = Path(files_info.get("install_dir", ""))
        if install_dir.is_dir():
            try:
                install_dir.rmdir()
            except OSError:
                pass
    _verify_restore(backend, backup)
    reports.append("Проверка восстановления пройдена")
    return {"reports": reports}


def _verify_restore(backend: RegistryBackend, backup: dict[str, Any]) -> None:
    registry = backup["registry"]
    fx_info = registry["endpoint_fx"]
    fx_path = fx_info["path"]
    original_values = fx_info.get("values", {}) if fx_info.get("exists") else {}
    for name, entry in original_values.items():
        if not backend.value_exists(fx_path, name):
            raise RollbackError(f"Не восстановлено исходное значение {name}")
        expected_value, expected_type = decode_registry_value(entry)
        actual_value, actual_type = backend.get_value(fx_path, name)
        if actual_type != expected_type or actual_value != expected_value:
            raise RollbackError(f"Значение {name} восстановлено неверно")
    for name in fx_info.get("touched_values", []):
        if not any(key.lower() == name.lower() for key in original_values):
            if backend.value_exists(fx_path, name):
                raise RollbackError(f"Не удалено добавленное значение {name}")
    if not registry["clsid_tree"]["exists"] and backend.key_exists(CLASSES_CLSID):
        raise RollbackError("Ключ CLSID APO не удалён")
    if not registry["apo_reg_tree"]["exists"] and backend.key_exists(APO_REG):
        raise RollbackError("Ключ регистрации APO не удалён")
    protection = registry["protection"]
    if protection.get("existed"):
        value, value_type = backend.get_value(protection["path"], protection["name"])
        expected_value, expected_type = decode_registry_value(protection["entry"])
        if value_type != expected_type or value != expected_value:
            raise RollbackError("Значение DisableProtectedAudioDG восстановлено неверно")
    elif backend.value_exists(protection["path"], protection["name"]):
        raise RollbackError("Значение DisableProtectedAudioDG не удалено")


def install_apo(
    backend: RegistryBackend,
    device: CaptureDevice,
    dll_path: Path,
    install_dir: Path,
    backup_dir: Path,
    confirm_protection: Callable[[InstallPlan], bool],
    *,
    backup: dict[str, Any] | None = None,
    backup_path: Path | None = None,
) -> tuple[dict[str, Any], Path]:
    plan = prepare_plan(backend, device, dll_path, install_dir)
    if backup is None or backup_path is None:
        backup, backup_path = create_backup(backend, plan, backup_dir)
    if not confirm_protection(plan):
        raise UserDeclined("Изменение защиты аудиоподсистемы не подтверждено")
    created_backup_dir = backup_path.parent
    try:
        _copy_file_atomic(Path(plan.dll_path), Path(plan.target_dll_path))
        _verify_files(plan)
        _register_com(backend, plan.target_dll_path)
        backend.create_key(plan.fx_path)
        backend.set_value(plan.fx_path, FX_SFX, APO_CLSID, winreg.REG_SZ)
        if not backend.value_exists(plan.fx_path, PROCESSING_SFX):
            backend.set_value(
                plan.fx_path,
                PROCESSING_SFX,
                [DEFAULT_PROCESSING_MODE],
                winreg.REG_MULTI_SZ,
            )
        if plan.delete_sysfx_value:
            backend.delete_value(plan.fx_path, DISABLE_SYSFX)
        _verify_fx(backend, plan.fx_path)
        backend.set_value(plan.protection_path, plan.protection_name, 1, winreg.REG_DWORD)
        _verify_protection(backend, plan)
    except Exception as exc:
        try:
            restore_snapshot(backend, backup, backup_path.parent)
        except Exception as rollback_exc:
            raise RollbackError(
                f"Ошибка установки: {exc}. Автоматическое восстановление не удалось: {rollback_exc}. "
                f"Резервная копия: {backup_path}"
            ) from rollback_exc
        raise InstallerError(
            f"Ошибка установки: {exc}. Исходная конфигурация восстановлена из {backup_path}"
        ) from exc
    result = {
        "status": "installed",
        "device": plan.device,
        "dll_path": plan.target_dll_path,
        "dll_sha256": plan.dll_sha256,
        "backup": str(backup_path),
        "backup_sha256": backup["sha256"],
        "restart_required": True,
        "protection_changed": True,
    }
    return result, backup_path


def restore_from_backup(backend: RegistryBackend, backup_path: Path) -> dict[str, Any]:
    backup = load_backup(backup_path)
    report = restore_snapshot(backend, backup, backup_path.parent)
    return {"status": "restored", "backup": str(backup_path), **report}


def installation_status(backend: RegistryBackend) -> dict[str, Any]:
    protection: dict[str, Any] = {"exists": backend.value_exists(AUDIO_KEY, PROTECTION_VALUE)}
    if protection["exists"]:
        value, value_type = backend.get_value(AUDIO_KEY, PROTECTION_VALUE)
        protection.update({"value": value, "type": value_type})
    devices: list[dict[str, Any]] = []
    for device in detect_physical_microphones(backend):
        fx_path = MM_CAPTURE + "\\" + device.endpoint_id.upper() + r"\FxProperties"
        sfx = None
        if backend.value_exists(fx_path, FX_SFX):
            sfx, _ = backend.get_value(fx_path, FX_SFX)
        devices.append(
            {
                "endpoint_id": device.endpoint_id,
                "name": device.display_name,
                "sfx": sfx,
                "slotar_attached": isinstance(sfx, str)
                and sfx.strip().lower() == APO_CLSID.lower(),
            }
        )
    return {
        "com_registered": backend.key_exists(CLASSES_CLSID)
        and backend.value_exists(CLSID_INPROC, ""),
        "apo_registered": backend.key_exists(APO_REG),
        "protection": protection,
        "devices": devices,
    }


def cli_confirm_protection(plan: InstallPlan) -> bool:
    print()
    print("ВНИМАНИЕ: требуется отдельное подтверждение изменения защиты аудиоподсистемы.")
    print(f"Устройство: {plan.device['friendly_name']} ({plan.device['description']})")
    print(f"Endpoint: {plan.device['endpoint_id']}")
    print(f"Будет установлена APO: {plan.target_dll_path}")
    print(f"В FxProperties будет добавлена привязка SFX: {FX_SFX}")
    print(
        f"Значение {plan.protection_path}\\{plan.protection_name} будет установлено в 1. "
        "Это разрешает загрузку неподписанного APO и снижает защиту аудиоподсистемы."
    )
    print("Secure Boot, антивирус и проверка подписей драйверов не изменяются.")
    print("Другие аудиоустройства и Soundpad 1.4.5 не изменяются.")
    print(f"Папка установки APO: {plan.install_dir}")
    print("Резервная копия исходной конфигурации создаётся до любых изменений.")
    if not sys.stdin.isatty():
        print("Интерактивный ввод недоступен, установка отменена.")
        return False
    answer = input(
        f"Для продолжения введите фразу без кавычек: {PROTECTION_CONFIRM_PHRASE}\n> "
    )
    return answer.strip() == PROTECTION_CONFIRM_PHRASE


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Транзакционный установщик локального APO Slotar")
    sub = parser.add_subparsers(dest="command", required=True)

    detect = sub.add_parser("detect", help="Показать активные физические микрофоны")
    detect.add_argument("--json", action="store_true", help="Вывести JSON")

    prepare = sub.add_parser(
        "prepare", help="Подготовить план и резервную копию без изменения системы"
    )
    prepare.add_argument("--device", help="Номер, endpoint GUID или часть имени микрофона")
    prepare.add_argument("--dll", default=str(Path(__file__).resolve().parents[1] / "native" / "SlotarAPO" / "build" / DLL_FILENAME))
    prepare.add_argument("--install-dir", default=str(DEFAULT_INSTALL_DIR))
    prepare.add_argument("--backup-dir", default=str(Path.cwd() / "apo-local" / "backups"))
    prepare.add_argument("--json", action="store_true")

    install = sub.add_parser("install", help="Установить APO (транзакционно, с подтверждением)")
    install.add_argument("--device", help="Номер, endpoint GUID или часть имени микрофона")
    install.add_argument("--dll", default=str(Path(__file__).resolve().parents[1] / "native" / "SlotarAPO" / "build" / DLL_FILENAME))
    install.add_argument("--install-dir", default=str(DEFAULT_INSTALL_DIR))
    install.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    install.add_argument(
        "--confirm-protection-change",
        action="store_true",
        help="Явно запросить интерактивное подтверждение изменения защиты аудиоподсистемы",
    )
    install.add_argument("--json", action="store_true")

    restore = sub.add_parser("restore", help="Полностью восстановить исходную конфигурацию")
    restore.add_argument("--backup", required=True, help="Путь к JSON резервной копии")
    restore.add_argument("--json", action="store_true")

    status = sub.add_parser("status", help="Показать состояние установки без изменений")
    status.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if platform.system() != "Windows":
        print("Установщик APO доступен только в Windows", file=sys.stderr)
        return 2
    try:
        backend: RegistryBackend = WinRegistryBackend()
        if args.command == "detect":
            devices = detect_physical_microphones(backend)
            if args.json:
                print(json.dumps([asdict(device) for device in devices], ensure_ascii=False, indent=2))
            else:
                print(format_devices(devices))
            return 0
        if args.command == "prepare":
            devices = detect_physical_microphones(backend)
            print(format_devices(devices))
            device = resolve_device(devices, args.device)
            plan = prepare_plan(
                backend,
                device,
                Path(args.dll),
                Path(args.install_dir),
            )
            backup, backup_path = create_backup(backend, plan, Path(args.backup_dir))
            result = {
                "status": "prepared",
                "plan": plan.to_dict(),
                "backup": str(backup_path),
                "backup_sha256": backup["sha256"],
                "system_changed": False,
            }
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"План подготовлен. Резервная копия: {backup_path}")
                print(f"SHA-256 резервной копии: {backup['sha256']}")
                print("Системные настройки не изменялись.")
            return 0
        if args.command == "install":
            if not _is_admin():
                raise InstallerError("Для установки APO нужны права администратора")
            if not args.confirm_protection_change:
                raise UserDeclined(
                    "Установка отменена: нужен отдельный флаг --confirm-protection-change "
                    "и интерактивное подтверждение изменения защиты аудиоподсистемы"
                )
            devices = detect_physical_microphones(backend)
            print(format_devices(devices))
            device = resolve_device(devices, args.device)
            result, _ = install_apo(
                backend,
                device,
                Path(args.dll),
                Path(args.install_dir),
                Path(args.backup_dir),
                cli_confirm_protection,
            )
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"APO установлен: {result['dll_path']}")
                print(f"Резервная копия: {result['backup']}")
                print("Для загрузки APO перезапустите Windows Audio (Audiosrv) или компьютер.")
                print("Для полного отката: python tools/apo_installer.py restore --backup <файл>")
            return 0
        if args.command == "restore":
            if not _is_admin():
                raise InstallerError("Для восстановления настроек нужны права администратора")
            result = restore_from_backup(backend, Path(args.backup))
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                for line in result["reports"]:
                    print(line)
                print("Исходная конфигурация восстановлена.")
            return 0
        if args.command == "status":
            result = installation_status(backend)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"COM зарегистрирован: {result['com_registered']}")
                print(f"APO зарегистрирован: {result['apo_registered']}")
                print(f"Защита аудиоподсистемы: {result['protection']}")
                for device in result["devices"]:
                    print(
                        f"  {device['name']} {device['endpoint_id']} "
                        f"Slotar APO: {'да' if device['slotar_attached'] else 'нет'}"
                    )
            return 0
    except UserDeclined as exc:
        print(f"Отменено: {exc}", file=sys.stderr)
        return 3
    except InstallerError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
