"""Темы оформления Slotar: 10 встроенных пресетов и работа с пользовательскими темами."""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from core.paths import themes_dir

COLOR_KEYS = [
    "bg",
    "panel",
    "panel_alt",
    "border",
    "text",
    "text_muted",
    "accent",
    "accent_2",
    "accent_text",
    "success",
    "danger",
    "warning",
]

COLOR_LABELS = {
    "bg": "Фон окна",
    "panel": "Панели и карточки",
    "panel_alt": "Второй уровень панелей",
    "border": "Границы",
    "text": "Основной текст",
    "text_muted": "Второстепенный текст",
    "accent": "Главный акцент",
    "accent_2": "Дополнительный акцент",
    "accent_text": "Текст на акценте",
    "success": "Успех",
    "danger": "Ошибка",
    "warning": "Предупреждение",
}

_HEX_RE = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def _preset(
    theme_id: str,
    name: str,
    dark: bool,
    colors: dict[str, str],
    radius: int = 18,
) -> dict[str, Any]:
    return {
        "id": theme_id,
        "name": name,
        "dark": dark,
        "radius": radius,
        "colors": dict(colors),
        "custom": False,
    }


BUILTIN_THEMES: list[dict[str, Any]] = [
    _preset(
        "slotar-neon",
        "Slotar Neon",
        True,
        {
            "bg": "#0b0c11", "panel": "#12141c", "panel_alt": "#1a1d28",
            "border": "#262b3a", "text": "#f4f6fb", "text_muted": "#8d96ad",
            "accent": "#ff4d3d", "accent_2": "#ff9f43", "accent_text": "#17070a",
            "success": "#2ee6a6", "danger": "#ff5c7a", "warning": "#ffd166",
        },
        radius=18,
    ),
    _preset(
        "midnight-wave",
        "Midnight Wave",
        True,
        {
            "bg": "#08111f", "panel": "#0e1a2e", "panel_alt": "#15243d",
            "border": "#223756", "text": "#eef5ff", "text_muted": "#8ca3c4",
            "accent": "#38bdf8", "accent_2": "#818cf8", "accent_text": "#04121f",
            "success": "#34d399", "danger": "#fb7185", "warning": "#fbbf24",
        },
        radius=18,
    ),
    _preset(
        "crimson-void",
        "Crimson Void",
        True,
        {
            "bg": "#09090b", "panel": "#121216", "panel_alt": "#1a191f",
            "border": "#2b2730", "text": "#f7f3f4", "text_muted": "#a0959c",
            "accent": "#ff2e4d", "accent_2": "#ff7a59", "accent_text": "#1c0307",
            "success": "#3ddc97", "danger": "#ff4d6d", "warning": "#ffc857",
        },
        radius=16,
    ),
    _preset(
        "aurora",
        "Aurora",
        True,
        {
            "bg": "#0c0a1c", "panel": "#15122b", "panel_alt": "#1e1a3a",
            "border": "#302a58", "text": "#f2efff", "text_muted": "#9d95c2",
            "accent": "#5eead4", "accent_2": "#a78bfa", "accent_text": "#071b17",
            "success": "#4ade80", "danger": "#fb7185", "warning": "#fcd34d",
        },
        radius=20,
    ),
    _preset(
        "graphite",
        "Graphite Pro",
        True,
        {
            "bg": "#08080a", "panel": "#111114", "panel_alt": "#18181c",
            "border": "#232329", "text": "#f4f4f6", "text_muted": "#8e8e98",
            "accent": "#ff2d62", "accent_2": "#ff7a59", "accent_text": "#ffffff",
            "success": "#3ddc97", "danger": "#ff4d6d", "warning": "#f5b942",
        },
        radius=18,
    ),
    _preset(
        "nord-frost",
        "Nord Frost",
        True,
        {
            "bg": "#1b2029", "panel": "#252b36", "panel_alt": "#2f3644",
            "border": "#3f495b", "text": "#eceff4", "text_muted": "#9aa7bd",
            "accent": "#88c0d0", "accent_2": "#81a1c1", "accent_text": "#10202a",
            "success": "#a3be8c", "danger": "#bf616a", "warning": "#ebcb8b",
        },
        radius=16,
    ),
    _preset(
        "sunset-drive",
        "Sunset Drive",
        True,
        {
            "bg": "#120a1f", "panel": "#1c1030", "panel_alt": "#271744",
            "border": "#3f2a65", "text": "#fdf0ff", "text_muted": "#b09ac9",
            "accent": "#ff6b9d", "accent_2": "#ffb86b", "accent_text": "#240817",
            "success": "#5eead4", "danger": "#ff5470", "warning": "#ffd166",
        },
        radius=20,
    ),
    _preset(
        "emerald-night",
        "Emerald Night",
        True,
        {
            "bg": "#06120e", "panel": "#0c1d17", "panel_alt": "#122922",
            "border": "#1e4035", "text": "#effbf5", "text_muted": "#86aa9b",
            "accent": "#22e08a", "accent_2": "#a3e635", "accent_text": "#032014",
            "success": "#34d399", "danger": "#fb7185", "warning": "#fde047",
        },
        radius=16,
    ),
    _preset(
        "porcelain",
        "Porcelain Light",
        False,
        {
            "bg": "#f4f1ec", "panel": "#fffdf9", "panel_alt": "#efeae2",
            "border": "#d9d1c5", "text": "#211d18", "text_muted": "#7a7166",
            "accent": "#d9482b", "accent_2": "#e88a3c", "accent_text": "#ffffff",
            "success": "#1f9d6b", "danger": "#d43f55", "warning": "#b7791f",
        },
        radius=18,
    ),
    _preset(
        "paper-blue",
        "Paper Blue",
        False,
        {
            "bg": "#eef3fa", "panel": "#ffffff", "panel_alt": "#e3ebf6",
            "border": "#c9d6e8", "text": "#172033", "text_muted": "#62708a",
            "accent": "#2563eb", "accent_2": "#06b6d4", "accent_text": "#ffffff",
            "success": "#0f9d76", "danger": "#dc3545", "warning": "#b7791f",
        },
        radius=18,
    ),
    _preset(
        "obsidian-cyan",
        "Black Cyan",
        True,
        {
            "bg": "#04070a", "panel": "#0a1014", "panel_alt": "#111a20",
            "border": "#1b2a33", "text": "#f2fbff", "text_muted": "#86a3b0",
            "accent": "#00e5ff", "accent_2": "#008cff", "accent_text": "#001217",
            "success": "#2ee6a6", "danger": "#ff5c7a", "warning": "#ffd166",
        },
        radius=16,
    ),
    _preset(
        "obsidian-violet",
        "Black Violet",
        True,
        {
            "bg": "#06050b", "panel": "#0e0c17", "panel_alt": "#171423",
            "border": "#272140", "text": "#f5f2ff", "text_muted": "#9d94b8",
            "accent": "#a78bfa", "accent_2": "#7c3aed", "accent_text": "#130a2a",
            "success": "#4ade80", "danger": "#fb7185", "warning": "#fcd34d",
        },
        radius=18,
    ),
    _preset(
        "obsidian-amber",
        "Black Amber",
        True,
        {
            "bg": "#080604", "panel": "#120e09", "panel_alt": "#1c160e",
            "border": "#302516", "text": "#fff9ef", "text_muted": "#b09c80",
            "accent": "#ffb020", "accent_2": "#ff6a00", "accent_text": "#201202",
            "success": "#7ddc6b", "danger": "#ff5c5c", "warning": "#ffe082",
        },
        radius=16,
    ),
    _preset(
        "obsidian-lime",
        "Black Lime",
        True,
        {
            "bg": "#050705", "panel": "#0b110a", "panel_alt": "#131b11",
            "border": "#22311e", "text": "#f6fff2", "text_muted": "#93ad88",
            "accent": "#a3e635", "accent_2": "#65a30d", "accent_text": "#101d02",
            "success": "#34d399", "danger": "#ff5c7a", "warning": "#fde047",
        },
        radius=16,
    ),
    _preset(
        "obsidian-rose",
        "Black Rose",
        True,
        {
            "bg": "#090509", "panel": "#140c13", "panel_alt": "#1e121c",
            "border": "#33202f", "text": "#fff5fb", "text_muted": "#b394aa",
            "accent": "#ff5c8a", "accent_2": "#c026d3", "accent_text": "#22030f",
            "success": "#5eead4", "danger": "#ff4d6d", "warning": "#ffd166",
        },
        radius=18,
    ),
    _preset(
        "obsidian-gold",
        "Black Gold",
        True,
        {
            "bg": "#070605", "panel": "#11100c", "panel_alt": "#1a1812",
            "border": "#2f2a1d", "text": "#fffdf5", "text_muted": "#afa68d",
            "accent": "#f5c451", "accent_2": "#b8860b", "accent_text": "#1f1603",
            "success": "#6ee7b7", "danger": "#ff6b6b", "warning": "#ffe08a",
        },
        radius=14,
    ),
    _preset(
        "obsidian-ice",
        "Black Ice",
        True,
        {
            "bg": "#040609", "panel": "#0a1018", "panel_alt": "#111a26",
            "border": "#1f2e41", "text": "#f4faff", "text_muted": "#8aa1ba",
            "accent": "#bfe9ff", "accent_2": "#5ab0ff", "accent_text": "#06141f",
            "success": "#67e8f9", "danger": "#fb7185", "warning": "#fde68a",
        },
        radius=16,
    ),
    _preset(
        "obsidian-crimson",
        "Black Crimson",
        True,
        {
            "bg": "#080404", "panel": "#130a0a", "panel_alt": "#1d1010",
            "border": "#351b1b", "text": "#fff5f5", "text_muted": "#b38888",
            "accent": "#ff3b4e", "accent_2": "#ff7a18", "accent_text": "#210307",
            "success": "#4ade80", "danger": "#ff5c7a", "warning": "#ffd166",
        },
        radius=16,
    ),
    _preset(
        "obsidian-teal",
        "Black Teal",
        True,
        {
            "bg": "#030807", "panel": "#081412", "panel_alt": "#0f201d",
            "border": "#1b3833", "text": "#f0fffb", "text_muted": "#86aba4",
            "accent": "#14f1c8", "accent_2": "#00a8e8", "accent_text": "#001612",
            "success": "#4ade80", "danger": "#ff5c7a", "warning": "#ffd166",
        },
        radius=16,
    ),
]


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    raw = str(value or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return (128, 128, 128)
    try:
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    except ValueError:
        return (128, 128, 128)


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(round(v)))) for v in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def normalize_hex(value: str, fallback: str = "#808080") -> str:
    text = str(value or "").strip()
    if _HEX_RE.match(text):
        if len(text) == 4:
            text = "#" + "".join(ch * 2 for ch in text[1:])
        return text.lower()
    return fallback


def mix(color_a: str, color_b: str, amount: float) -> str:
    a = hex_to_rgb(color_a)
    b = hex_to_rgb(color_b)
    t = max(0.0, min(1.0, amount))
    return rgb_to_hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


def alpha_color(value: str, alpha: int | float) -> str:
    """Возвращает QSS-строку rgba(...). alpha - от 0 до 255 или 0..1."""
    if isinstance(alpha, float) and 0.0 <= alpha <= 1.0:
        alpha = round(alpha * 255)
    r, g, b = hex_to_rgb(value)
    return f"rgba({r}, {g}, {b}, {int(max(0, min(255, alpha)))})"


def luminance(value: str) -> float:
    r, g, b = (v / 255.0 for v in hex_to_rgb(value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def resolve_colors(theme: dict[str, Any]) -> dict[str, str]:
    """Дополняет базовые цвета производными оттенками."""
    colors = {k: normalize_hex(v) for k, v in (theme.get("colors") or {}).items()}
    base = {k: colors.get(k, "#808080") for k in COLOR_KEYS}
    dark = bool(theme.get("dark", True))
    base["bg_soft"] = mix(base["bg"], base["panel"], 0.55)
    base["panel_hover"] = mix(base["panel_alt"], base["accent"], 0.10)
    base["border_strong"] = mix(base["border"], base["text"], 0.22)
    base["text_dim"] = mix(base["text_muted"], base["bg"], 0.42)
    base["shadow"] = "#000000" if dark else "#1a2233"
    base["accent_hover"] = (
        mix(base["accent"], "#ffffff", 0.16) if dark else mix(base["accent"], "#000000", 0.12)
    )
    base["accent_pressed"] = (
        mix(base["accent"], "#000000", 0.14) if dark else mix(base["accent"], "#000000", 0.22)
    )
    base["on_accent_muted"] = mix(base["accent_text"], base["accent"], 0.35)
    return base


def normalize_theme(data: dict[str, Any], builtin: bool = False) -> dict[str, Any]:
    """Приводит тему к единой схеме; бросает ValueError при явно битых данных."""
    if not isinstance(data, dict):
        raise ValueError("Тема должна быть объектом JSON")
    name = str(data.get("name") or "").strip() or "Без названия"
    raw_colors = data.get("colors")
    if not isinstance(raw_colors, dict):
        raise ValueError("В теме отсутствует раздел colors")
    colors: dict[str, str] = {}
    for key in COLOR_KEYS:
        value = raw_colors.get(key)
        if not isinstance(value, str) or not _HEX_RE.match(value.strip()):
            raise ValueError(f"Некорректный цвет «{key}»: {value!r}")
        colors[key] = normalize_hex(value)
    theme_id = str(data.get("id") or "").strip()
    if not theme_id:
        theme_id = f"custom-{uuid.uuid4().hex[:10]}"
    return {
        "id": theme_id,
        "name": name[:48],
        "dark": bool(data.get("dark", True)),
        "radius": int(max(8, min(28, int(data.get("radius", 18) or 18)))),
        "colors": colors,
        "custom": False if builtin else True,
        "created_at": float(data.get("created_at") or time.time()),
    }


def slugify_theme_id(name: str) -> str:
    translit = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
        "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
        "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c",
        "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    lowered = name.lower()
    out = "".join(translit.get(ch, ch) for ch in lowered)
    slug = re.sub(r"[^a-z0-9]+", "-", out).strip("-")[:32] or "theme"
    return f"custom-{slug}-{uuid.uuid4().hex[:6]}"


def load_custom_themes() -> list[dict[str, Any]]:
    themes: list[dict[str, Any]] = []
    folder = themes_dir()
    if not folder.exists():
        return themes
    for path in sorted(folder.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            theme = normalize_theme(raw)
            theme["custom"] = True
            theme["file"] = str(path)
            themes.append(theme)
        except Exception:
            continue
    return themes


_HIDDEN_BUILTINS: set[str] = set()
BUILTIN_THEME_IDS = {str(t.get("id")) for t in BUILTIN_THEMES}


def set_hidden_builtins(ids: Any) -> None:
    """Запоминает скрытые пользователем встроенные темы."""
    global _HIDDEN_BUILTINS
    if isinstance(ids, (list, tuple, set)):
        _HIDDEN_BUILTINS = {str(item) for item in ids if str(item) in BUILTIN_THEME_IDS}
    else:
        _HIDDEN_BUILTINS = set()


def hidden_builtins() -> list[str]:
    return sorted(_HIDDEN_BUILTINS)


def is_builtin_theme(theme_id: str) -> bool:
    return str(theme_id) in BUILTIN_THEME_IDS


def hide_builtin_theme(theme_id: str) -> bool:
    theme_id = str(theme_id)
    if theme_id in BUILTIN_THEME_IDS:
        _HIDDEN_BUILTINS.add(theme_id)
        return True
    return False


def restore_builtin_themes() -> None:
    _HIDDEN_BUILTINS.clear()


def all_themes() -> list[dict[str, Any]]:
    custom = load_custom_themes()
    custom.sort(key=lambda t: float(t.get("created_at") or 0), reverse=True)
    builtin = [dict(t) for t in BUILTIN_THEMES if str(t.get("id")) not in _HIDDEN_BUILTINS]
    return custom + builtin


def get_theme(theme_id: str) -> dict[str, Any] | None:
    for theme in all_themes():
        if theme["id"] == theme_id:
            return theme
    return None


def save_custom_theme(data: dict[str, Any]) -> dict[str, Any]:
    theme = normalize_theme(data)
    theme["custom"] = True
    theme["created_at"] = float(data.get("created_at") or time.time())
    existing_ids = {t["id"] for t in BUILTIN_THEMES}
    if not str(data.get("id") or "").startswith("custom-") or theme["id"] in existing_ids:
        theme["id"] = slugify_theme_id(theme["name"])
    folder = themes_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{theme['id']}.json"
    payload = {k: v for k, v in theme.items() if k not in ("custom", "file")}
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    theme["file"] = str(target)
    return theme


def delete_custom_theme(theme_id: str) -> bool:
    if not theme_id.startswith("custom-"):
        return False
    target = themes_dir() / f"{theme_id}.json"
    try:
        if target.exists():
            target.unlink()
            return True
    except OSError:
        pass
    return False


def make_custom_copy(source: dict[str, Any], new_name: str | None = None) -> dict[str, Any]:
    copy = {
        "id": slugify_theme_id(new_name or f"{source.get('name', 'Theme')} copy"),
        "name": (new_name or f"{source.get('name', 'Тема')} - копия")[:48],
        "dark": source.get("dark", True),
        "radius": source.get("radius", 18),
        "colors": dict(source.get("colors") or {}),
        "created_at": time.time(),
    }
    return normalize_theme(copy)


def export_theme(theme: dict[str, Any], path: str | Path) -> None:
    payload = {
        "schema": 2,
        "name": theme.get("name"),
        "dark": bool(theme.get("dark", True)),
        "radius": theme.get("radius", 18),
        "colors": dict(theme.get("colors") or {}),
    }
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def import_theme(path: str | Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    raw.pop("id", None)
    raw["id"] = slugify_theme_id(str(raw.get("name") or "theme"))
    return normalize_theme(raw)
