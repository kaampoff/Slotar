"""Поиск установленных в Windows программ для вкладки «Библиотека»."""
from __future__ import annotations

import json
import os
import time
import winreg
from pathlib import Path
from typing import Any

from core.config import default_process_for_path
from core.paths import cache_dir

try:
    import pythoncom
    import win32com.client

    HAS_WIN32COM = True
except Exception:  # pragma: no cover
    HAS_WIN32COM = False

BAD_NAMES = {
    "unins000.exe", "unins001.exe", "unins002.exe", "update.exe", "updater.exe",
    "crashpad_handler.exe", "crashreporter.exe", "setup.exe", "install.exe",
    "vcredist.exe", "vc_redist.x64.exe", "vc_redist.x86.exe", "python.exe",
    "pythonw.exe", "node.exe", "msiexec.exe", "rundll32.exe", "cmd.exe",
    "powershell.exe", "conhost.exe", "slotar.exe",
}

BAD_PATH_PARTS = (
    "\\windows\\system32", "\\windows\\syswow64", "\\windows\\winsxs",
    "\\$windows.~bt", "\\windows\\installer", "\\temp\\", "\\node_modules\\",
    "\\appdata\\local\\programs\\slotar\\",
)

BAD_NAME_PREFIXES = ("unins", "setup", "install", "update", "vcredist", "dotnet")

# Служебные процессы и вспомогательные утилиты, которые не стоит предлагать как приложения.
BAD_NAME_PARTS = (
    "crashreport", "crashpad", "repair", "service", "prestage", "ccxprocess",
    "telemetry", "uninstall", "updater", "update-", "vcredist", "setup",
    "emulator-check", "javacpl", "coresync", "ahk2exe",
)

CACHE_TTL = 7 * 24 * 3600


def resolve_shortcut(lnk_path: Path) -> tuple[str, str, str]:
    """Возвращает (target, arguments, working_dir) для .lnk."""
    if not HAS_WIN32COM:
        return "", "", ""
    shell = None
    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortcut(str(lnk_path))
        target = str(shortcut.Targetpath or "")
        args = str(shortcut.Arguments or "")
        cwd = str(shortcut.WorkingDirectory or "")
        return target, args, cwd
    except Exception:
        return "", "", ""
    # CoUninitialize намеренно не вызываем: pywin32 в некоторых сборках Python
    # печатает «Win32 exception occurred releasing IUnknown» при освобождении
    # объектов WScript.Shell. Поток завершится - COM освободится сам.


def _is_valid_exe(path: Path) -> bool:
    if not path.exists() or not path.is_file():
        return False
    name = path.name.lower()
    if name in BAD_NAMES or any(name.startswith(prefix) for prefix in BAD_NAME_PREFIXES):
        return False
    if any(part in name for part in BAD_NAME_PARTS):
        return False
    low = str(path).lower()
    if "/appdata/local/programs/." in low.replace("\\", "/") or "\\appdata\\local\\programs\\.update-" in low:
        return False
    return not any(bad in low for bad in BAD_PATH_PARTS)


def _entry(name: str, path: str, args: str = "", source: str = "library") -> dict[str, Any] | None:
    exe = Path(str(path or "").strip().strip('"'))
    if exe.suffix.lower() != ".exe" or not _is_valid_exe(exe):
        return None
    clean_name = " ".join(str(name or "").replace("&", "").split()).strip()
    if not clean_name:
        clean_name = exe.stem
    return {
        "name": clean_name[:64],
        "path": str(exe),
        "process": default_process_for_path(str(exe)),
        "args": str(args or "").strip()[:300],
        "source": source,
    }


def _scan_start_menu(shell: Any) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not HAS_WIN32COM or shell is None:
        return results
    roots = [
        Path(os.getenv("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for root in roots:
        if not root.exists():
            continue
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                depth = len(Path(dirpath).relative_to(root).parts)
                if depth > 3:
                    dirnames[:] = []
                    continue
                for fname in filenames:
                    if not fname.lower().endswith(".lnk"):
                        continue
                    lnk = Path(dirpath) / fname
                    try:
                        shortcut = shell.CreateShortcut(str(lnk))
                        target = str(shortcut.Targetpath or "")
                        args = str(shortcut.Arguments or "")
                    except Exception:
                        continue
                    item = _entry(lnk.stem, target, args, "start-menu")
                    if item:
                        results.append(item)
        except OSError:
            continue
    return results


def _scan_registry() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    app_paths_roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
    ]
    for hive, subkey in app_paths_roots:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name) as sub:
                            try:
                                val, _ = winreg.QueryValueEx(sub, "")
                            except FileNotFoundError:
                                continue
                            item = _entry(Path(name).stem, str(val).strip().strip('"'), "", "registry")
                            if item:
                                results.append(item)
                    except OSError:
                        continue
        except OSError:
            continue

    uninstall_roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey in uninstall_roots:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name) as sub:
                            def get_val(vname: str) -> Any:
                                try:
                                    return winreg.QueryValueEx(sub, vname)[0]
                                except FileNotFoundError:
                                    return None

                            display_name = get_val("DisplayName")
                            if not display_name:
                                continue
                            icon = get_val("DisplayIcon")
                            exe_path = ""
                            if icon:
                                exe_path = str(icon).split(",")[0].strip().strip('"')
                            if not exe_path or not exe_path.lower().endswith(".exe"):
                                install_loc = get_val("InstallLocation")
                                if install_loc:
                                    loc = Path(str(install_loc).strip().strip('"'))
                                    candidate = loc / f"{display_name}.exe"
                                    if candidate.exists():
                                        exe_path = str(candidate)
                            item = _entry(str(display_name), exe_path, "", "uninstall")
                            if item:
                                results.append(item)
                    except OSError:
                        continue
        except OSError:
            continue
    return results


def _find_matching_exe(folder: Path, base_name: str, max_depth: int = 2) -> Path | None:
    best: Path | None = None
    best_score = -1

    def walk(cur: Path, depth: int) -> None:
        nonlocal best, best_score
        if depth > max_depth:
            return
        try:
            children = list(cur.iterdir())
        except OSError:
            return
        for child in children:
            if child.is_dir():
                if child.name.lower() in ("locales", "resources", "node_modules", "__pycache__"):
                    continue
                walk(child, depth + 1)
            elif child.suffix.lower() == ".exe" and _is_valid_exe(child):
                stem = child.stem.lower()
                score = 0
                if stem == base_name:
                    score = 3
                elif base_name in stem or stem in base_name:
                    score = 2
                elif depth == 0:
                    score = 1
                if score > best_score:
                    best_score = score
                    best = child

    walk(folder, 0)
    return best


def _scan_dirs() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    roots: list[Path] = []
    for env_name in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        val = os.getenv(env_name)
        if val:
            root = Path(val)
            if env_name == "LOCALAPPDATA":
                root = root / "Programs"
            roots.append(root)
    skip_dirs = {
        "microsoft", "windows", "common files", "temp", "packages", "modifiablewindowsapps",
        "programs", "python", "dotnet", "windowsapps", "git", "nodejs", "inno setup 6",
    }
    for root in roots:
        if not root.exists():
            continue
        try:
            for entry in root.iterdir():
                low_name = entry.name.lower()
                if not entry.is_dir() or low_name in skip_dirs or low_name.startswith(".") or ".update-" in low_name or "prestage" in low_name:
                    continue
                found = _find_matching_exe(entry, entry.name.lower(), max_depth=2)
                if found:
                    item = _entry(entry.name, str(found), "", "folder")
                    if item:
                        results.append(item)
        except OSError:
            continue
    return results


def scan_installed_apps() -> list[dict[str, Any]]:
    raw: list[dict[str, Any]] = []
    initialized = False
    shell = None
    if HAS_WIN32COM:
        try:
            pythoncom.CoInitialize()
            initialized = True
            shell = win32com.client.Dispatch("WScript.Shell")
        except Exception:
            shell = None
    try:
        raw.extend(_scan_start_menu(shell))
        raw.extend(_scan_registry())
        raw.extend(_scan_dirs())
    finally:
        # См. комментарий в resolve_shortcut: не вызываем CoUninitialize вручную.
        shell = None

    seen: dict[str, dict[str, Any]] = {}
    for item in raw:
        # Один и тот же exe может встречаться в меню «Пуск», реестре и папках установки -
        # оставляем первое (обычно самое «человеческое») название.
        key = item["path"].lower()
        if key in seen:
            continue
        seen[key] = item
    apps = list(seen.values())
    apps.sort(key=lambda a: a["name"].casefold())
    return apps


def library_cache_file() -> Path:
    return cache_dir() / "library.json"


def load_library_cache() -> list[dict[str, Any]] | None:
    path = library_cache_file()
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        if time.time() - float(raw.get("ts") or 0) > CACHE_TTL:
            return None
        apps = raw.get("apps")
        return apps if isinstance(apps, list) else None
    except Exception:
        return None


def save_library_cache(apps: list[dict[str, Any]]) -> None:
    path = library_cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"ts": time.time(), "apps": apps}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass
