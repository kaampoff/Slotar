"""Резервная копия настроек Slotar: приложения, сценарии, настройки и пользовательские темы."""
from __future__ import annotations

import copy
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from core import themes as theme_lib
from core.config import ConfigStore
from core.logger import get_logger
from core.paths import data_dir, ensure_dirs
from core.version import APP_NAME, __version__

log = get_logger("backup")

BACKUP_FORMAT = "slotar-backup"
BACKUP_VERSION = 1


class BackupError(RuntimeError):
    pass


def export_backup(target: str | Path, config: ConfigStore) -> Path:
    path = Path(target)
    if not path.suffix:
        path = path.with_suffix(".json")
    payload = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "app": APP_NAME,
        "app_version": __version__,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "config": copy.deepcopy(config.data),
        "themes": [
            {k: v for k, v in dict(theme).items() if k not in ("custom", "file")}
            for theme in theme_lib.load_custom_themes()
        ],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        raise BackupError(f"Не удалось сохранить файл: {exc}") from exc
    log.info("Резервная копия сохранена: %s (приложений %s, тем %s)", path, len(config.apps()), len(payload["themes"]))
    return path


def import_backup(source: str | Path, config: ConfigStore) -> dict[str, Any]:
    path = Path(source)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError(f"Не удалось прочитать файл резервной копии: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("format") != BACKUP_FORMAT:
        raise BackupError("Это не резервная копия Slotar")
    try:
        version = int(raw.get("version") or 1)
    except (TypeError, ValueError):
        version = 0
    if version < 1 or version > BACKUP_VERSION:
        raise BackupError("Файл создан несовместимой версией Slotar")
    raw_config = raw.get("config")
    if not isinstance(raw_config, dict):
        raise BackupError("В резервной копии отсутствует конфигурация")
    if raw_config.get("apps") is not None and not isinstance(raw_config.get("apps"), list):
        raise BackupError("Повреждён список приложений в резервной копии")
    if raw_config.get("scenarios") is not None and not isinstance(raw_config.get("scenarios"), list):
        raise BackupError("Повреждён список сценариев в резервной копии")

    ensure_dirs()
    backups_dir = data_dir() / "backups"
    try:
        backups_dir.mkdir(parents=True, exist_ok=True)
        auto_backup = backups_dir / f"config-before-import-{int(time.time())}.json"
        auto_backup.write_text(
            json.dumps(copy.deepcopy(config.data), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        auto_backup = None

    previous = copy.deepcopy(config.data)
    try:
        config.replace_from_import(raw_config, preserve_window=True)
    except Exception as exc:
        try:
            config.data = previous
            config.save()
        except Exception:
            pass
        raise BackupError(f"Конфигурация в файле повреждена: {exc}") from exc

    imported_themes = 0
    raw_themes = raw.get("themes")
    if isinstance(raw_themes, list):
        for item in raw_themes:
            if not isinstance(item, dict):
                continue
            try:
                theme = theme_lib.normalize_theme(item)
            except ValueError:
                continue
            if not str(theme.get("id") or "").startswith("custom-"):
                theme["id"] = theme_lib.slugify_theme_id(str(theme.get("name") or "theme"))
            theme_lib.save_custom_theme(theme)
            imported_themes += 1

    result = {
        "apps": len(config.apps()),
        "scenarios": len(config.scenarios()),
        "themes": imported_themes,
        "auto_backup": str(auto_backup) if auto_backup else "",
    }
    log.info(
        "Импортирована резервная копия: приложений %s, сценариев %s, тем %s (текущий конфиг: %s)",
        result["apps"],
        result["scenarios"],
        result["themes"],
        result["auto_backup"],
    )
    return result
