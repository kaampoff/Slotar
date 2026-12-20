"""Определение аудиоустройств Windows для встроенного саундпада."""
from __future__ import annotations

import os
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.soundpad import is_virtual_audio_name

SAMPLE_RATE = 48000
CHANNELS = 2
BLOCKSIZE = 512

try:
    import sounddevice as sd
except Exception:  # pragma: no cover - зависит от окружения
    sd = None  # type: ignore[assignment]

try:
    from pycaw.constants import EDataFlow
    from pycaw.utils import AudioUtilities
except Exception:  # pragma: no cover
    EDataFlow = None  # type: ignore[assignment]
    AudioUtilities = None  # type: ignore[assignment]


class AudioDeviceError(RuntimeError):
    pass


@dataclass(frozen=True)
class AudioDeviceInfo:
    index: int
    name: str
    kind: str
    hostapi: str
    max_channels: int
    default_samplerate: float
    endpoint_id: str = ""
    is_default: bool = False


@dataclass(frozen=True)
class AudioEndpointInfo:
    id: str
    name: str
    flow: str


@dataclass(frozen=True)
class CableStatus:
    input_present: bool
    output_present: bool
    input_device_index: int | None
    output_device_index: int | None
    input_endpoint_id: str = ""
    output_endpoint_id: str = ""

    @property
    def installed(self) -> bool:
        return bool(self.input_present and self.output_present)

    @property
    def driver_ready(self) -> bool:
        return bool(self.input_present and self.output_present)


def _normalize_name(value: str) -> str:
    text = str(value or "").strip().lower()
    text = text.replace("ё", "е")
    return " ".join(text.split())


def _is_mapper_name(name: str) -> bool:
    lowered = _normalize_name(name)
    return any(
        marker in lowered
        for marker in (
            "переназначение звуковых",
            "primary sound",
            "microsoft sound mapper",
            "первичный драйвер",
            "первичный звуковой",
        )
    )


def _active_endpoints(flow: str) -> list[AudioEndpointInfo]:
    if AudioUtilities is None or EDataFlow is None:
        return []
    try:
        data_flow = EDataFlow.eCapture.value if flow == "capture" else EDataFlow.eRender.value
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            devices = AudioUtilities.GetAllDevices(data_flow=data_flow, device_state=1)
        result: list[AudioEndpointInfo] = []
        for device in devices:
            name = str(getattr(device, "FriendlyName", "") or "").strip()
            endpoint_id = str(getattr(device, "id", "") or "").strip()
            if endpoint_id and name:
                result.append(AudioEndpointInfo(endpoint_id, name, flow))
        return result
    except Exception:
        return []


def list_endpoints(flow: str) -> list[AudioEndpointInfo]:
    return _active_endpoints("capture" if flow == "capture" else "render")


def _default_endpoint(flow: str) -> AudioEndpointInfo | None:
    if AudioUtilities is None:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if flow == "capture":
                raw = AudioUtilities.GetMicrophone()
                device = AudioUtilities.CreateDevice(raw)
            else:
                device = AudioUtilities.GetSpeakers()
        endpoint_id = str(getattr(device, "id", "") or "").strip()
        name = str(getattr(device, "FriendlyName", "") or "").strip()
        if endpoint_id:
            return AudioEndpointInfo(endpoint_id, name, flow)
    except Exception:
        return None
    return None


def default_endpoint_id(flow: str) -> str:
    endpoint = _default_endpoint(flow)
    return endpoint.id if endpoint is not None else ""


def _registry_audio_names(flow: str) -> list[str]:
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except Exception:
        return []
    base = (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
        if flow == "capture"
        else r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
    )
    names: list[str] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        with root:
            index = 0
            while True:
                try:
                    subkey_name = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(
                        root,
                        subkey_name + r"\Properties",
                        0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
                    ) as props:
                        for value_name in (
                            "{a45c254e-df1c-4efd-8020-67d146a850e0},2",
                            "{b3f8fa53-0004-438e-9003-51a46e139bfc},6",
                            "{b3f8fa53-0004-438e-9003-51a46e139bfc},2",
                        ):
                            try:
                                value, _kind = winreg.QueryValueEx(props, value_name)
                            except OSError:
                                continue
                            if isinstance(value, str) and value.strip():
                                names.append(value.strip())
                except OSError:
                    continue
    except OSError:
        return []
    return names


def _find_endpoint_for_name(name: str, flow: str, endpoints: list[AudioEndpointInfo] | None = None) -> str:
    target = _normalize_name(name)
    if not target:
        return ""
    for endpoint in endpoints if endpoints is not None else _active_endpoints(flow):
        if _normalize_name(endpoint.name) == target:
            return endpoint.id
    return ""


def _find_cable_endpoint(flow: str, marker: str) -> AudioEndpointInfo | None:
    marker_norm = marker.lower()
    for endpoint in _active_endpoints(flow):
        if marker_norm in _normalize_name(endpoint.name):
            return endpoint
    return None


def find_cable_input_endpoint() -> AudioEndpointInfo | None:
    return _find_cable_endpoint("render", "cable input")


def find_cable_output_endpoint() -> AudioEndpointInfo | None:
    return _find_cable_endpoint("capture", "cable output")


def _hostapi_priority(hostapi_name: str) -> int:
    lowered = str(hostapi_name or "").lower()
    if "wasapi" in lowered:
        return 0
    if "directsound" in lowered:
        return 1
    if "mme" in lowered:
        return 2
    if "wdm" in lowered or "kernel" in lowered:
        return 9
    return 5


def _list_sounddevice(kind: str) -> list[AudioDeviceInfo]:
    if sd is None:
        return []
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception:
        return []
    default_input, default_output = getattr(sd.default, "device", (-1, -1))
    default_index = default_input if kind == "input" else default_output
    candidates: dict[str, tuple[int, AudioDeviceInfo]] = {}
    for index, raw in enumerate(devices):
        max_channels = int(raw.get("max_input_channels" if kind == "input" else "max_output_channels", 0) or 0)
        if max_channels <= 0:
            continue
        name = str(raw.get("name") or "").strip()
        if not name or _is_mapper_name(name) or is_virtual_audio_name(name):
            continue
        host_index = int(raw.get("hostapi", 0) or 0)
        hostapi_name = ""
        if 0 <= host_index < len(hostapis):
            hostapi_name = str(hostapis[host_index].get("name") or "")
        priority = _hostapi_priority(hostapi_name)
        if priority >= 9:
            continue
        key = _normalize_name(name)
        existing = candidates.get(key)
        info = AudioDeviceInfo(
            index=index,
            name=name,
            kind=kind,
            hostapi=hostapi_name,
            max_channels=max_channels,
            default_samplerate=float(raw.get("default_samplerate", SAMPLE_RATE) or SAMPLE_RATE),
            is_default=(index == default_index),
        )
        if existing is None or priority < existing[0]:
            candidates[key] = (priority, info)
    if not candidates:
        return []
    best_priority = min(item[0] for item in candidates.values())
    result = [item[1] for item in candidates.values() if item[0] == best_priority]
    result.sort(key=lambda device: (not device.is_default, device.name.lower()))
    return result


def _attach_endpoint_ids(devices: list[AudioDeviceInfo], flow: str) -> list[AudioDeviceInfo]:
    endpoints = _active_endpoints(flow)
    default_id = default_endpoint_id(flow)
    result: list[AudioDeviceInfo] = []
    for device in devices:
        endpoint_id = _find_endpoint_for_name(device.name, flow, endpoints)
        is_default = bool(device.is_default or (default_id and endpoint_id == default_id))
        result.append(
            AudioDeviceInfo(
                index=device.index,
                name=device.name,
                kind=device.kind,
                hostapi=device.hostapi,
                max_channels=device.max_channels,
                default_samplerate=device.default_samplerate,
                endpoint_id=endpoint_id,
                is_default=is_default,
            )
        )
    result.sort(key=lambda device: (not device.is_default, device.name.lower()))
    return result


def list_physical_microphones() -> list[AudioDeviceInfo]:
    return _attach_endpoint_ids(_list_sounddevice("input"), "capture")


def list_headphones() -> list[AudioDeviceInfo]:
    return _attach_endpoint_ids(_list_sounddevice("output"), "render")


def find_sounddevice_index(name_marker: str, kind: str) -> int | None:
    marker = _normalize_name(name_marker)
    devices = list_physical_microphones() if kind == "input" else list_headphones()
    for device in devices:
        if marker in _normalize_name(device.name):
            return device.index
    # Виртуальные устройства исключены из списков — ищем через sounddevice,
    # выбирая тот же host API, что и у физических устройств (обычно WASAPI).
    if sd is not None:
        try:
            raw_devices = sd.query_devices()
            hostapis = sd.query_hostapis()
            matches: list[tuple[int, int]] = []
            for index, raw in enumerate(raw_devices):
                channels = int(raw.get("max_input_channels" if kind == "input" else "max_output_channels", 0) or 0)
                if channels <= 0 or marker not in _normalize_name(str(raw.get("name") or "")):
                    continue
                host_index = int(raw.get("hostapi", 0) or 0)
                hostapi_name = ""
                if 0 <= host_index < len(hostapis):
                    hostapi_name = str(hostapis[host_index].get("name") or "")
                priority = _hostapi_priority(hostapi_name)
                if priority >= 9:
                    continue
                matches.append((priority, index))
            if matches:
                matches.sort()
                return matches[0][1]
        except Exception:
            pass
    return None


def find_cable_output_device() -> tuple[int | None, str]:
    endpoint = find_cable_output_endpoint()
    index = find_sounddevice_index("cable output", "input")
    return index, endpoint.id if endpoint is not None else ""


def find_cable_input_device() -> tuple[int | None, str]:
    endpoint = find_cable_input_endpoint()
    index = find_sounddevice_index("cable input", "output")
    return index, endpoint.id if endpoint is not None else ""


def cable_input_present() -> bool:
    if find_cable_input_endpoint() is not None:
        return True
    if find_sounddevice_index("cable input", "output") is not None:
        return True
    names = _registry_audio_names("render")
    return any("cable input" in _normalize_name(name) for name in names)


def cable_output_present() -> bool:
    if find_cable_output_endpoint() is not None:
        return True
    if find_sounddevice_index("cable output", "input") is not None:
        return True
    names = _registry_audio_names("capture")
    return any("cable output" in _normalize_name(name) for name in names)


def cable_status() -> CableStatus:
    input_index, input_endpoint_id = find_cable_input_device()
    output_index, output_endpoint_id = find_cable_output_device()
    input_present = bool(input_index is not None or input_endpoint_id or cable_input_present())
    output_present = bool(output_index is not None or output_endpoint_id or cable_output_present())
    return CableStatus(
        input_present=input_present,
        output_present=output_present,
        input_device_index=input_index,
        output_device_index=output_index,
        input_endpoint_id=input_endpoint_id,
        output_endpoint_id=output_endpoint_id,
    )


def default_microphone() -> AudioDeviceInfo | None:
    devices = list_physical_microphones()
    if not devices:
        return None
    default_id = default_endpoint_id("capture")
    for device in devices:
        if default_id and device.endpoint_id == default_id:
            return device
    for device in devices:
        if device.is_default:
            return device
    return devices[0]


def default_headphones() -> AudioDeviceInfo | None:
    devices = list_headphones()
    if not devices:
        return None
    default_id = default_endpoint_id("render")
    for device in devices:
        if default_id and device.endpoint_id == default_id:
            return device
    for device in devices:
        if device.is_default:
            return device
    return devices[0]
