"""Сборка Slotar: PyInstaller (onedir, GUI, права администратора) + установщик Inno Setup.

Запуск:  .venv\\Scripts\\python.exe build.py
Результат:
    dist\\Slotar\\Slotar.exe
    installer\\Output\\SlotarSetup.exe
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "src" / "core" / "version.py"
RESOURCES = ROOT / "src" / "resources"
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build"
APP_NAME = "Slotar"
VBCABLE_URL = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip"
VBCABLE_FALLBACK_URL = "https://raw.githubusercontent.com/rvabrady/VBAudioCable/master/VBCABLE_Driver_Pack43.zip"
VBCABLE_SHA256 = "66fd0a4d9f4896ff41632b7e3d53892c085c4561f53e8ae8d0f0bc10eedd1cdd"
VBCABLE_CACHE = BUILD_DIR / "vbcable" / "VBCABLE_Driver_Pack43.zip"


def log(message: str) -> None:
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        print(message.encode("ascii", errors="replace").decode("ascii"), flush=True)


def _file_sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_vbcable_archive(path: Path, *, verify_hash: bool = True) -> bool:
    if not path.is_file() or path.stat().st_size < 100_000:
        return False
    if verify_hash and _file_sha256(path) != VBCABLE_SHA256:
        return False
    try:
        with zipfile.ZipFile(path) as zipped:
            names = {name.lower() for name in zipped.namelist()}
    except (OSError, zipfile.BadZipFile):
        return False
    return "vbcable_setup_x64.exe" in names


def prepare_vbcable_archive() -> Path | None:
    """Скачивает официальный архив VB-Cable при сборке, чтобы установщик не зависел от сети."""
    if _valid_vbcable_archive(VBCABLE_CACHE):
        log(f"Архив VB-Cable уже подготовлен: {VBCABLE_CACHE}")
        return VBCABLE_CACHE
    VBCABLE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    temp = VBCABLE_CACHE.with_suffix(".zip.part")
    try:
        if temp.exists():
            temp.unlink()
    except OSError:
        pass

    urls = [VBCABLE_URL, VBCABLE_FALLBACK_URL]
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if curl:
        for url in urls:
            log(f"Скачиваю VB-Audio Virtual Cable для установщика (curl): {url}")
            if temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass
            result = subprocess.run(
                [
                    curl, "-L", "--fail", "--connect-timeout", "10", "--max-time", "30",
                    "-A", "Slotar-Setup/1.0", "-o", str(temp), url,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode == 0 and _valid_vbcable_archive(temp):
                temp.replace(VBCABLE_CACHE)
                log(f"VB-Cable скачан: {VBCABLE_CACHE} ({VBCABLE_CACHE.stat().st_size} байт)")
                return VBCABLE_CACHE
            log(f"Не удалось скачать с {url}: {(result.stderr or result.stdout or '').strip()[:200]}")

    log("Скачиваю VB-Audio Virtual Cable для установщика (Python)...")
    for url in urls:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Slotar-Setup/1.0"})
            with urllib.request.urlopen(request, timeout=30) as response, temp.open("wb") as handle:
                shutil.copyfileobj(response, handle)
            if _valid_vbcable_archive(temp):
                temp.replace(VBCABLE_CACHE)
                log(f"VB-Cable скачан: {VBCABLE_CACHE} ({VBCABLE_CACHE.stat().st_size} байт)")
                return VBCABLE_CACHE
            log(f"Архив VB-Cable с {url} не прошёл проверку SHA-256 или структуры")
        except Exception as exc:
            log(f"Не удалось скачать VB-Cable с {url}: {exc}")
    try:
        if temp.exists():
            temp.unlink()
    except OSError:
        pass
    log("Не удалось скачать VB-Cable: установщик будет собран без автоматической установки кабеля.")
    return None


def read_version() -> str:
    text = VERSION_FILE.read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise RuntimeError("В src/core/version.py не найдена строка __version__ = \"...\"")
    return match.group(1)


def find_iscc() -> str | None:
    candidates: list[str] = []
    which = shutil.which("iscc")
    if which:
        candidates.append(which)
    local = Path(os.getenv("LOCALAPPDATA", ""))
    pf = Path(os.getenv("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    for base in (local / "Programs", pf, pf86):
        if not base.exists():
            continue
        for version in ("Inno Setup 7", "Inno Setup 6", "Inno Setup 5"):
            candidates.append(str(base / version / "ISCC.exe"))
        for exe in base.glob("Inno Setup*/ISCC.exe"):
            candidates.append(str(exe))
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    parts = [int(x) for x in re.findall(r"\d+", version)[:4]]
    while len(parts) < 4:
        parts.append(0)
    return parts[0], parts[1], parts[2], parts[3]


def make_version_file(version: str, target: Path) -> Path:
    v = _version_tuple(version)
    content = f'''# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={v},
    prodvers={v},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [StringStruct('CompanyName', 'kaampoff'),
         StringStruct('FileDescription', 'Slotar - app hub for Windows'),
         StringStruct('FileVersion', '{version}'),
         StringStruct('InternalName', 'Slotar'),
         StringStruct('LegalCopyright', 'MIT License'),
         StringStruct('OriginalFilename', 'Slotar.exe'),
         StringStruct('ProductName', 'Slotar'),
         StringStruct('ProductVersion', '{version}')])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
'''
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def _prepare_dist_root() -> Path:
    """Выбирает папку для сборки. Если dist\\Slotar занята запущенным Slotar, собирает в dist\\Slotar_new."""
    primary = DIST_DIR / APP_NAME
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    if primary.exists():
        probe = DIST_DIR / f".{APP_NAME}-unlock-test"
        try:
            if probe.exists():
                shutil.rmtree(probe, ignore_errors=True)
            primary.rename(probe)
            probe.rename(primary)
        except OSError:
            alt_root = DIST_DIR / f"{APP_NAME}_new"
            log(
                f"Папка dist\\{APP_NAME} занята запущенным приложением - собираю в dist\\{APP_NAME}_new. "
                "Закройте Slotar и запустите build.bat ещё раз, чтобы обновить основную папку."
            )
            return alt_root
    return DIST_DIR


def build_app(version: str, dist_root: Path | None = None) -> Path:
    if not (RESOURCES / "app.ico").exists():
        log("Иконка не найдена - генерирую из фото...")
        subprocess.check_call([sys.executable, str(ROOT / "tools" / "make_icon.py")], cwd=ROOT)

    dist_root = Path(dist_root) if dist_root else DIST_DIR
    # Чистим только результаты предыдущей сборки приложения.
    for path in (dist_root / APP_NAME, BUILD_DIR):
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
    dist_root.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    version_file = make_version_file(version, BUILD_DIR / "version_info.txt")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name", APP_NAME,
        "--icon", str(RESOURCES / "app.ico"),
        "--manifest", str(RESOURCES / "app.manifest"),
        "--uac-admin",
        "--version-file", str(version_file),
        "--add-data", f"{RESOURCES};resources",
        "--paths", str(ROOT / "src"),
        "--hidden-import", "pythoncom",
        "--hidden-import", "pywintypes",
        "--hidden-import", "win32timezone",
        "--hidden-import", "win32com",
        "--hidden-import", "win32com.client",
        "--hidden-import", "win32com.client.dynamic",
        "--specpath", str(BUILD_DIR),
        "--workpath", str(BUILD_DIR / "work"),
        "--distpath", str(dist_root),
        str(ROOT / "src" / "main.py"),
    ]
    log("Сборка Slotar через PyInstaller...")
    subprocess.check_call(cmd, cwd=ROOT)
    exe = dist_root / APP_NAME / f"{APP_NAME}.exe"
    if not exe.exists():
        raise RuntimeError(f"PyInstaller не создал {exe}")
    log(f"Приложение собрано: {exe}")
    return exe


def build_installer(version: str, app_dir: Path | None = None) -> Path | None:
    iscc = find_iscc()
    if not iscc:
        log("Inno Setup (ISCC.exe) не найден - установщик не собран. Установите Inno Setup 6 и повторите build.py.")
        return None
    iss = ROOT / "installer" / "Slotar.iss"
    if not iss.exists():
        raise RuntimeError(f"Не найден файл установщика: {iss}")
    source_dir = Path(app_dir) if app_dir else (DIST_DIR / APP_NAME)
    vbcable_zip = prepare_vbcable_archive()
    log(f"Сборка установщика Inno Setup ({iscc})...")
    cmd = [iscc, f"/DMyAppVersion={version}", f"/DMyAppDir={source_dir}"]
    if vbcable_zip is not None:
        cmd.append(f"/DVBCableZip={vbcable_zip}")
    cmd.append(str(iss))
    subprocess.check_call(cmd, cwd=ROOT)
    setup = ROOT / "installer" / "Output" / "SlotarSetup.exe"
    if not setup.exists():
        raise RuntimeError(f"Inno Setup не создал {setup}")
    log(f"Установщик собран: {setup}")
    return setup


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    version = read_version()
    log(f"=== Сборка Slotar {version} ===")
    dist_root = _prepare_dist_root()
    exe = build_app(version, dist_root)
    setup = build_installer(version, exe.parent)
    log("=== Готово ===")
    log(f"Запуск без установки: {exe}")
    if setup:
        log(f"Установщик: {setup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
