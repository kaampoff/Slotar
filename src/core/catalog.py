"""Витрина «Новинки»: каталог приложений Slotar с обновлением из репозитория."""
from __future__ import annotations

import json
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from core.paths import cache_dir
from core.version import GITHUB_REPO, __version__

CATALOG_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/catalog.json"
NEW_DAYS = 30

BUILTIN_CATALOG: dict[str, Any] = {
    "updated": "2026-12-20",
    "items": [
        {
            "id": "obs-studio",
            "name": "OBS Studio",
            "category": "Медиа",
            "description": "Бесплатная запись экрана и стриминг: сцены, источники, микшер звука.",
            "keywords": ["OBS Studio", "obs64"],
            "url": "https://obsproject.com",
            "added": "2026-12-18",
        },
        {
            "id": "sharex",
            "name": "ShareX",
            "category": "Инструменты",
            "description": "Скриншоты, запись экрана и быстрая отправка файлов одной горячей клавишей.",
            "keywords": ["ShareX"],
            "url": "https://getsharex.com",
            "added": "2026-12-16",
        },
        {
            "id": "telegram-desktop",
            "name": "Telegram Desktop",
            "category": "Общение",
            "description": "Мессенджер для Windows: чаты, каналы, файлы и звонки.",
            "keywords": ["Telegram"],
            "url": "https://desktop.telegram.org",
            "added": "2026-12-14",
        },
        {
            "id": "blender",
            "name": "Blender",
            "category": "Творчество",
            "description": "3D-моделирование, анимация, рендеринг и видеомонтаж.",
            "keywords": ["Blender"],
            "url": "https://www.blender.org",
            "added": "2026-12-10",
        },
        {
            "id": "qbittorrent",
            "name": "qBittorrent",
            "category": "Интернет",
            "description": "Лёгкий торрент-клиент без рекламы с очередями и поиском.",
            "keywords": ["qBittorrent"],
            "url": "https://www.qbittorrent.org",
            "added": "2026-12-05",
        },
        {
            "id": "vscode",
            "name": "Visual Studio Code",
            "category": "Разработка",
            "description": "Редактор кода с расширениями, терминалом и поддержкой множества языков.",
            "keywords": ["Visual Studio Code", "Code"],
            "url": "https://code.visualstudio.com",
            "added": "2026-11-22",
        },
        {
            "id": "spotify",
            "name": "Spotify",
            "category": "Музыка",
            "description": "Музыка и подкасты: плейлисты, рекомендации и прослушивание онлайн.",
            "keywords": ["Spotify"],
            "url": "https://www.spotify.com",
            "added": "2026-11-15",
        },
        {
            "id": "discord",
            "name": "Discord",
            "category": "Общение",
            "description": "Голосовые чаты, серверы и сообщества для игр и учёбы.",
            "keywords": ["Discord"],
            "url": "https://discord.com",
            "added": "2026-11-02",
        },
        {
            "id": "vlc",
            "name": "VLC media player",
            "category": "Медиа",
            "description": "Универсальный видеоплеер, который открывает почти любой формат.",
            "keywords": ["VLC"],
            "url": "https://www.videolan.org",
            "added": "2026-10-20",
        },
        {
            "id": "7zip",
            "name": "7-Zip",
            "category": "Инструменты",
            "description": "Архиватор с поддержкой 7z, ZIP, RAR и других форматов.",
            "keywords": ["7-Zip", "7zFM"],
            "url": "https://www.7-zip.org",
            "added": "2026-10-12",
        },
        {
            "id": "gimp",
            "name": "GIMP",
            "category": "Творчество",
            "description": "Редактор изображений и фотографий со слоями и плагинами.",
            "keywords": ["GIMP"],
            "url": "https://www.gimp.org",
            "added": "2026-09-28",
        },
        {
            "id": "firefox",
            "name": "Mozilla Firefox",
            "category": "Интернет",
            "description": "Браузер с вкладками, расширениями и защитой от трекеров.",
            "keywords": ["Firefox"],
            "url": "https://www.mozilla.org/firefox/",
            "added": "2026-09-10",
        },
    ],
}


def catalog_cache_file() -> Path:
    return cache_dir() / "catalog.json"


def normalize_catalog(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {"updated": "", "items": []}
    raw_items = data.get("items")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(raw_items, list):
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            item_id = str(raw.get("id") or name).strip().lower().replace(" ", "-")
            if not item_id or item_id in seen:
                continue
            seen.add(item_id)
            url = str(raw.get("url") or "").strip()
            if not url.startswith(("https://", "http://")):
                url = ""
            keywords_raw = raw.get("keywords")
            keywords = [str(k).strip() for k in keywords_raw if str(k).strip()] if isinstance(keywords_raw, list) else []
            if not keywords:
                keywords = [name]
            items.append(
                {
                    "id": item_id,
                    "name": name,
                    "category": str(raw.get("category") or "Приложения").strip() or "Приложения",
                    "description": str(raw.get("description") or "").strip(),
                    "keywords": keywords,
                    "url": url,
                    "added": str(raw.get("added") or "").strip(),
                }
            )
    return {"updated": str(data.get("updated") or "").strip(), "items": items}


def load_cached_catalog() -> dict[str, Any]:
    path = catalog_cache_file()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            catalog = normalize_catalog(data)
            if catalog.get("items"):
                return catalog
    except Exception:
        pass
    return normalize_catalog(BUILTIN_CATALOG)


def fetch_catalog(
    timeout: float = 6.0,
    url: str = CATALOG_URL,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"Slotar/{__version__}",
            "Accept": "application/json",
        },
    )
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    catalog = normalize_catalog(payload)
    if not catalog.get("items"):
        raise ValueError("Каталог пуст или имеет неверный формат")
    cache_payload = {
        "updated": catalog.get("updated") or date.today().isoformat(),
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "items": catalog["items"],
    }
    path = catalog_cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return catalog


def is_new_item(item: dict[str, Any], today: date | None = None) -> bool:
    raw = str(item.get("added") or "").strip()
    if not raw:
        return False
    try:
        added = date.fromisoformat(raw)
    except ValueError:
        return False
    current = today or date.today()
    return 0 <= (current - added).days <= NEW_DAYS


def format_added(raw: str) -> str:
    try:
        added = date.fromisoformat(str(raw or "").strip())
    except ValueError:
        return ""
    months = (
        "янв", "фев", "мар", "апр", "мая", "июн",
        "июл", "авг", "сен", "окт", "ноя", "дек",
    )
    return f"{added.day} {months[added.month - 1]} {added.year}"
