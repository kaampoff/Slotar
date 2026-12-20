"""Саундпад: нормализация списка звуков пользователя."""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

AUDIO_EXTENSIONS = (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus")
VIRTUAL_AUDIO_KEYWORDS = (
    "cable input",
    "cable output",
    "cable",
    "soundpad",
    "virtual",
    "voicemeeter",
    "vb-audio",
    "vb cable",
)


def is_virtual_audio_name(description: str) -> bool:
    lowered = str(description or "").lower()
    return any(word in lowered for word in VIRTUAL_AUDIO_KEYWORDS)


def matching_virtual_output(input_description: str, output_descriptions: list[str]) -> str | None:
    """Находит парное устройство вывода для виртуального микрофона (CABLE Output -> CABLE Input)."""
    source = str(input_description or "").strip()
    if not source or not is_virtual_audio_name(source):
        return None
    outputs = [str(item or "").strip() for item in output_descriptions if str(item or "").strip()]
    lowered = source.lower()
    if "output" in lowered:
        paired_lower = re.sub(r"\boutput\b", "input", lowered)
        for output in outputs:
            if output.lower() == paired_lower:
                return output
    base = lowered.split("(", 1)[0].replace("output", "").strip()
    matches = [
        output
        for output in outputs
        if is_virtual_audio_name(output) and "input" in output.lower() and base and base in output.lower()
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def adjacent_sound_id(sounds: list[dict[str, str]], current_id: str, step: int) -> str:
    if not sounds:
        return ""
    ids = [str(item.get("id") or "") for item in sounds]
    if not any(ids):
        return ""
    try:
        index = ids.index(str(current_id or ""))
    except ValueError:
        index = -1 if step >= 0 else 0
    direction = 1 if step >= 0 else -1
    target = (index + direction) % len(ids)
    return ids[target]


def normalize_sounds(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or "").strip()
        if not path:
            continue
        sound_id = str(raw.get("id") or "").strip() or f"sound-{uuid.uuid4().hex[:8]}"
        if sound_id in seen:
            continue
        seen.add(sound_id)
        name = str(raw.get("name") or "").strip() or Path(path).stem
        hotkey = str(raw.get("hotkey") or "").strip()[:64]
        item = {"id": sound_id, "name": name[:64], "path": path}
        if hotkey:
            item["hotkey"] = hotkey
        result.append(item)
    return result


def make_sound(path: str, name: str = "", hotkey: str = "") -> dict[str, str]:
    clean_path = str(path or "").strip()
    item = {
        "id": f"sound-{uuid.uuid4().hex[:8]}",
        "name": (str(name or "").strip() or Path(clean_path).stem)[:64],
        "path": clean_path,
    }
    clean_hotkey = str(hotkey or "").strip()[:64]
    if clean_hotkey:
        item["hotkey"] = clean_hotkey
    return item
