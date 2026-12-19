"""Саундпад: нормализация списка звуков пользователя."""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

AUDIO_EXTENSIONS = (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus")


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
        result.append({"id": sound_id, "name": name[:64], "path": path})
    return result


def make_sound(path: str, name: str = "") -> dict[str, str]:
    clean_path = str(path or "").strip()
    return {
        "id": f"sound-{uuid.uuid4().hex[:8]}",
        "name": (str(name or "").strip() or Path(clean_path).stem)[:64],
        "path": clean_path,
    }
