"""Хранилище настроек, приложений и сценариев в %APPDATA%\\Slotar\\config.json."""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from core.paths import config_file, data_dir, ensure_dirs

APP_CATEGORIES = ["Игры", "Работа", "Общение", "Браузеры", "Медиа", "Утилиты", "Другое"]
CLOSE_MODES = ("soft", "force")
SCENARIO_ACTIONS = ("launch", "close")
PAGE_IDS = ["main", "applications", "presets", "monitoring", "customization", "hub", "settings"]
PAGE_BINDING_DEFAULTS = {
    "main": "Ctrl+1",
    "applications": "Ctrl+2",
    "presets": "Ctrl+3",
    "monitoring": "Ctrl+4",
    "customization": "Ctrl+5",
    "hub": "Ctrl+6",
    "settings": "Ctrl+7",
}
SIDEBAR_POSITIONS = ("left", "right", "top", "bottom")
TILE_STYLES = ("solid", "glass", "blur")

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "graphite",
    "minimize_to_tray": True,
    "run_at_startup": False,
    "tray_notifications": True,
    "check_updates": True,
    "soft_close": True,
    "window": {"x": None, "y": None, "w": 1320, "h": 840, "maximized": False},
    "dismissed_update_version": "",
    "last_update_check": 0,
    "animation_enabled": False,
    "animation_preset": "static",
    "animation_intensity": 60,
    "animation_speed": 100,
    "animation_snow": False,
    "animation_garland": False,
    "animation_transitions": True,
    "autoclicker_hotkey": "F6",
    "autoclicker": {"interval": 100, "button": "left", "mode": "cursor", "point": None},
    "page_bindings": dict(PAGE_BINDING_DEFAULTS),
    "scenario_hotkeys": {},
    "soundpad": [],
    "soundpad_mic_device": "",
    "soundpad_headphone_device": "",
    "soundpad_mic_volume": 100,
    "soundpad_self_volume": 80,
    "soundpad_mic_db": None,
    "soundpad_self_db": None,
    "soundpad_control_hotkeys": {},
    "soundpad_to_mic": True,
    "soundpad_to_headphones": True,
    "slx_hotkey_full": "Ctrl+Shift+S",
    "slx_hotkey_bar": "Ctrl+Shift+X",
    "slx_save_dir": "",
    "internet": {
        "zapret_autostart": True,
        "zapret_recheck_days": 7,
        "tgwsproxy_autostart": False,
        "tgwsproxy": {
            "host": "127.0.0.1",
            "port": 1443,
            "secret": "",
            "dc_ip": ["2:149.154.167.220", "4:149.154.167.220"],
            "cfproxy": True,
            "h2": True,
            "buf_kb": 256,
            "pool_size": 4,
        },
    },
    "language": "ru",
    "tile_style": "solid",
    "tile_opacity": 100,
    "themes_hidden": [],
    "display_custom_width": 1920,
    "display_custom_height": 1080,
    "display_custom_refresh": 60,
    "ui_scale": 100,
    "compact_mode": False,
    "sidebar_position": "left",
    "sidebar_width": 224,
    "sidebar_order": list(PAGE_IDS),
    "sidebar_show_discord": True,
    "sidebar_show_version": True,
}

DEFAULT_CONFIG: dict[str, Any] = {
    "schema": 1,
    "apps": [],
    "scenarios": [],
    "settings": DEFAULT_SETTINGS,
    "stats": {"date": "", "launches_today": 0, "total_launches": 0},
}


def _deep_merge(defaults: dict[str, Any], values: Any) -> dict[str, Any]:
    result = copy.deepcopy(defaults)
    if not isinstance(values, dict):
        return result
    for key, val in values.items():
        if key in result and isinstance(result[key], dict) and isinstance(val, dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


def split_processes(raw: str) -> list[str]:
    names: list[str] = []
    for chunk in re.split(r"[,;\n]+", str(raw or "")):
        name = chunk.strip().strip('"').strip("'").lower()
        if not name:
            continue
        if "." not in name.rsplit("\\", 1)[-1]:
            name += ".exe"
        if name not in names:
            names.append(name)
    return names


def default_process_for_path(path: str) -> str:
    suffix = Path(str(path or "")).suffix.lower()
    if suffix in (".bat", ".cmd", ".ps1", ".lnk"):
        return ""
    name = Path(str(path or "")).name.lower()
    if not name:
        return ""
    return name if "." in name else f"{name}.exe"


def prettify_name(path: str) -> str:
    stem = Path(str(path or "")).stem
    stem = re.sub(r"[_\-]+", " ", stem).strip()
    if not stem:
        return "Приложение"
    return stem[:1].upper() + stem[1:]


def normalize_app(data: dict[str, Any]) -> dict[str, Any]:
    path = str(data.get("path") or "").strip().strip('"')
    name = str(data.get("name") or "").strip() or prettify_name(path)
    raw_process = data.get("process")
    if raw_process is None or str(raw_process).strip() == "":
        process = default_process_for_path(path) if data.get("process_auto", True) else ""
    else:
        process = ", ".join(split_processes(str(raw_process)))
    close_mode = str(data.get("close_mode") or "soft").lower()
    if close_mode not in CLOSE_MODES:
        close_mode = "soft"
    category = str(data.get("category") or "Другое").strip() or "Другое"
    return {
        "id": str(data.get("id") or uuid.uuid4().hex[:10]),
        "name": name[:64],
        "path": path,
        "args": str(data.get("args") or "").strip()[:500],
        "process": process[:200],
        "category": category[:32],
        "working_dir": str(data.get("working_dir") or "").strip().strip('"')[:400],
        "close_mode": close_mode,
        "autostart": bool(data.get("autostart", False)),
        "pinned": bool(data.get("pinned", False)),
        "source": str(data.get("source") or "manual"),
        "added_at": float(data.get("added_at") or time.time()),
    }


def normalize_scenario(data: dict[str, Any]) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    for raw in data.get("actions") or []:
        if not isinstance(raw, dict):
            continue
        app_id = str(raw.get("app_id") or "").strip()
        if not app_id:
            continue
        action = str(raw.get("action") or "launch").lower()
        if action not in SCENARIO_ACTIONS:
            action = "launch"
        try:
            delay = float(raw.get("delay") or 0.0)
        except (TypeError, ValueError):
            delay = 0.0
        actions.append({"app_id": app_id, "action": action, "delay": max(0.0, min(60.0, delay))})
    return {
        "id": str(data.get("id") or uuid.uuid4().hex[:10]),
        "name": (str(data.get("name") or "").strip() or "Новый сценарий")[:64],
        "description": str(data.get("description") or "").strip()[:200],
        "icon": str(data.get("icon") or "bolt")[:24],
        "actions": actions,
        "auto_close": bool(data.get("auto_close", True)),
        "minimize_after": bool(data.get("minimize_after", False)),
        "autostart": bool(data.get("autostart", False)),
        "created_at": float(data.get("created_at") or time.time()),
    }


class ConfigStore:
    def __init__(self, path: Path | None = None) -> None:
        ensure_dirs()
        self.path = Path(path) if path else config_file()
        self._lock = threading.RLock()
        self.data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        raw: Any = None
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                try:
                    backup = self.path.with_name(f"config.broken-{int(time.time())}.json")
                    self.path.replace(backup)
                except OSError:
                    pass
                raw = None
        return self._normalize(raw or {})

    def _normalize(self, raw: Any) -> dict[str, Any]:
        merged = _deep_merge(DEFAULT_CONFIG, raw if isinstance(raw, dict) else {})
        merged["schema"] = 1
        apps: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in merged.get("apps") or []:
            if not isinstance(item, dict):
                continue
            norm = normalize_app(item)
            if norm["id"] in seen_ids:
                norm["id"] = uuid.uuid4().hex[:10]
            seen_ids.add(norm["id"])
            apps.append(norm)
        merged["apps"] = apps
        scenarios: list[dict[str, Any]] = []
        for item in merged.get("scenarios") or []:
            if isinstance(item, dict):
                scenarios.append(normalize_scenario(item))
        merged["scenarios"] = scenarios
        stats = merged.get("stats") if isinstance(merged.get("stats"), dict) else {}
        today = date.today().isoformat()
        app_launches = stats.get("app_launches") if isinstance(stats.get("app_launches"), dict) else {}
        if stats.get("date") != today:
            stats = {
                "date": today,
                "launches_today": 0,
                "total_launches": int(stats.get("total_launches") or 0),
                "app_launches": app_launches,
            }
        else:
            stats["app_launches"] = app_launches
        merged["stats"] = stats
        return merged

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    # ---------- приложения ----------
    def apps(self) -> list[dict[str, Any]]:
        return self.data.setdefault("apps", [])

    def get_app(self, app_id: str) -> dict[str, Any] | None:
        for app in self.apps():
            if app.get("id") == app_id:
                return app
        return None

    def add_app(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            app = normalize_app(data)
            existing_ids = {a["id"] for a in self.apps()}
            while app["id"] in existing_ids:
                app["id"] = uuid.uuid4().hex[:10]
            self.apps().append(app)
            self.save()
            return app

    def update_app(self, app_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            for index, app in enumerate(self.apps()):
                if app.get("id") == app_id:
                    merged = dict(app)
                    merged.update(updates)
                    merged["id"] = app_id
                    merged["added_at"] = app.get("added_at") or time.time()
                    new_app = normalize_app(merged)
                    self.apps()[index] = new_app
                    self.save()
                    return new_app
        return None

    def set_pinned(self, app_id: str, pinned: bool) -> dict[str, Any] | None:
        with self._lock:
            apps = self.apps()
            target = None
            for app in apps:
                if app.get("id") == app_id:
                    target = app
                    break
            if target is None:
                return None
            target["pinned"] = bool(pinned)
            pinned_apps = [a for a in apps if a.get("pinned")]
            others = [a for a in apps if not a.get("pinned")]
            self.data["apps"] = pinned_apps + others
            self.save()
            return target

    def reorder_apps(self, ordered_ids: list[str]) -> bool:
        with self._lock:
            apps = self.apps()
            by_id = {str(a.get("id") or ""): a for a in apps}
            ids = [str(x) for x in ordered_ids]
            if len(ids) != len(apps) or set(ids) != set(by_id):
                return False
            ordered = [by_id[app_id] for app_id in ids]
            pinned_apps = [a for a in ordered if a.get("pinned")]
            others = [a for a in ordered if not a.get("pinned")]
            self.data["apps"] = pinned_apps + others
            self.save()
            return True

    def replace_from_import(self, raw: dict[str, Any], preserve_window: bool = True) -> None:
        with self._lock:
            current_window = copy.deepcopy(self.settings().get("window")) if preserve_window else None
            normalized = self._normalize(raw)
            if preserve_window and isinstance(current_window, dict):
                normalized.setdefault("settings", {})["window"] = current_window
            self.data = normalized
            self.save()

    def remove_app(self, app_id: str) -> bool:
        with self._lock:
            before = len(self.apps())
            self.data["apps"] = [a for a in self.apps() if a.get("id") != app_id]
            if len(self.apps()) == before:
                return False
            valid_ids = {a.get("id") for a in self.apps()}
            for scenario in self.data.get("scenarios", []):
                scenario["actions"] = [a for a in scenario.get("actions", []) if a.get("app_id") in valid_ids]
            self.save()
            return True

    def find_app_by_path(self, path: str) -> dict[str, Any] | None:
        target = str(path or "").strip().lower()
        for app in self.apps():
            if (app.get("path") or "").strip().lower() == target:
                return app
        return None

    # ---------- сценарии ----------
    def scenarios(self) -> list[dict[str, Any]]:
        return self.data.setdefault("scenarios", [])

    def get_scenario(self, scenario_id: str) -> dict[str, Any] | None:
        for scenario in self.scenarios():
            if scenario.get("id") == scenario_id:
                return scenario
        return None

    def add_scenario(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            scenario = normalize_scenario(data)
            existing_ids = {s["id"] for s in self.scenarios()}
            while scenario["id"] in existing_ids:
                scenario["id"] = uuid.uuid4().hex[:10]
            self.scenarios().append(scenario)
            self.save()
            return scenario

    def update_scenario(self, scenario_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            for index, scenario in enumerate(self.scenarios()):
                if scenario.get("id") == scenario_id:
                    merged = dict(scenario)
                    merged.update(updates)
                    merged["id"] = scenario_id
                    merged["created_at"] = scenario.get("created_at") or time.time()
                    new_scenario = normalize_scenario(merged)
                    self.scenarios()[index] = new_scenario
                    self.save()
                    return new_scenario
        return None

    def remove_scenario(self, scenario_id: str) -> bool:
        with self._lock:
            before = len(self.scenarios())
            self.data["scenarios"] = [s for s in self.scenarios() if s.get("id") != scenario_id]
            if len(self.scenarios()) == before:
                return False
            hotkeys = self.settings().get("scenario_hotkeys")
            if isinstance(hotkeys, dict):
                hotkeys.pop(scenario_id, None)
            self.save()
            return True

    # ---------- настройки ----------
    def settings(self) -> dict[str, Any]:
        return self.data.setdefault("settings", copy.deepcopy(DEFAULT_SETTINGS))

    def update_settings(self, **kwargs: Any) -> None:
        with self._lock:
            self.settings().update(kwargs)
            self.save()

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self.settings()[key] = value
            self.save()

    # ---------- статистика ----------
    def register_launches(self, count: int = 1, app_ids: list[str] | None = None) -> None:
        if count <= 0:
            return
        with self._lock:
            stats = self.data.setdefault(
                "stats", {"date": date.today().isoformat(), "launches_today": 0, "total_launches": 0, "app_launches": {}}
            )
            today = date.today().isoformat()
            if stats.get("date") != today:
                stats["date"] = today
                stats["launches_today"] = 0
            stats["launches_today"] = int(stats.get("launches_today") or 0) + count
            stats["total_launches"] = int(stats.get("total_launches") or 0) + count
            if app_ids:
                per_app = stats.get("app_launches")
                if not isinstance(per_app, dict):
                    per_app = {}
                for app_id in app_ids:
                    key = str(app_id or "")
                    if key:
                        per_app[key] = int(per_app.get(key) or 0) + 1
                stats["app_launches"] = per_app
            self.save()

    def stats(self) -> dict[str, Any]:
        stats = self.data.setdefault(
            "stats", {"date": date.today().isoformat(), "launches_today": 0, "total_launches": 0, "app_launches": {}}
        )
        if not isinstance(stats.get("app_launches"), dict):
            stats["app_launches"] = {}
        return stats

    def data_dir(self) -> Path:
        return data_dir()
