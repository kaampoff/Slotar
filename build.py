"""Сборка Slotar: PyInstaller (onedir, GUI, права администратора) + установщик Inno Setup.

Запуск:  .venv\\Scripts\\python.exe build.py
Результат:
    dist\\Slotar\\Slotar.exe
    installer\\Output\\SlotarSetup.exe
"""
from __future__ import annotations

import hashlib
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
VBCABLE_DIR = ROOT / "native" / "vbcable"
VBCABLE_URL = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip"
VBCABLE_SHA256 = "66fd0a4d9f4896ff41632b7e3d53892c085c4561f53e8ae8d0f0bc10eedd1cdd"
FFMPEG_DIR = ROOT / "native" / "ffmpeg"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _vbcable_ready(folder: Path | None = None) -> bool:
    folder = folder or VBCABLE_DIR
    return (folder / "VBCABLE_Setup_x64.exe").is_file() and any(
        item.is_file() and item.name.lower().endswith(".sys") for item in folder.iterdir()
    ) if folder.is_dir() else False


def _archive_looks_valid(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as zipped:
            names = [item.filename.replace("\\", "/").lower() for item in zipped.infolist()]
    except Exception:
        return False
    has_setup = any(name.endswith("vbcable_setup_x64.exe") for name in names)
    has_driver = any(name.endswith(".sys") for name in names)
    return bool(has_setup and has_driver)


def _download_ok(url: str, target: Path) -> bool:
    if not target.is_file() or not _archive_looks_valid(target):
        return False
    digest = _file_sha256(target)
    if digest == VBCABLE_SHA256:
        return True
    if url.startswith(VBCABLE_URL):
        log(
            "Архив VB-Cable с официального сайта имеет новый SHA-256 "
            f"({digest}); проверяю только структуру архива"
        )
        return True
    log(f"Архив VB-Cable с {url} не прошёл проверку SHA-256")
    return False


def _download_file(url: str, target: Path) -> bool:
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Slotar-Setup/1.0"})
        with urllib.request.urlopen(request, timeout=30) as response, target.open("wb") as handle:
            shutil.copyfileobj(response, handle)
        if _download_ok(url, target):
            return True
    except Exception as exc:
        log(f"Не удалось скачать VB-Cable с {url}: {exc}")
    return False


def _curl_download(url: str, target: Path) -> bool:
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        return False
    try:
        result = subprocess.run(
            [
                curl,
                "-L",
                "--fail",
                "--connect-timeout",
                "15",
                "--max-time",
                "90",
                "-A",
                "Slotar-Setup/1.0",
                "-o",
                str(target),
                url,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == 0 and _download_ok(url, target):
            return True
        log(f"curl не скачал VB-Cable с {url}: {(result.stderr or result.stdout or '').strip()[:200]}")
    except Exception as exc:
        log(f"Ошибка curl при загрузке VB-Cable с {url}: {exc}")
    return False


def prepare_vbcable_files() -> Path:
    """Скачивает и распаковывает официальный VB-Cable в native/vbcable при сборке."""
    if _vbcable_ready():
        return VBCABLE_DIR
    VBCABLE_DIR.mkdir(parents=True, exist_ok=True)
    WORK = BUILD_DIR / "vbcable_download"
    WORK.mkdir(parents=True, exist_ok=True)
    archive = WORK / "VBCABLE_Driver_Pack43.zip"
    partial = archive.with_suffix(".zip.part")
    try:
        if partial.exists():
            partial.unlink()
    except OSError:
        pass
    log(f"Скачиваю VB-Cable: {VBCABLE_URL}")
    downloaded = _curl_download(VBCABLE_URL, partial) or _download_file(VBCABLE_URL, partial)
    if downloaded:
        partial.replace(archive)
    if not downloaded:
        try:
            if partial.exists():
                partial.unlink()
        except OSError:
            pass
        raise RuntimeError(
            "Не удалось автоматически скачать VB-Cable. "
            f"Проверьте интернет или положите файлы драйвера в {VBCABLE_DIR}"
        )
    log(f"Распаковываю VB-Cable в {VBCABLE_DIR}")
    extract_dir = WORK / "extract"
    if extract_dir.exists():
        shutil.rmtree(extract_dir, ignore_errors=True)
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(extract_dir)
    candidates = list(extract_dir.rglob("VBCABLE_Setup_x64.exe"))
    if not candidates:
        raise RuntimeError("В архиве VB-Cable не найден VBCABLE_Setup_x64.exe")
    source_root = candidates[0].parent
    for item in source_root.iterdir():
        dest = VBCABLE_DIR / item.name
        if item.is_dir():
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(item, dest)
        else:
            shutil.copy2(item, dest)
    if not _vbcable_ready():
        raise RuntimeError(
            f"После распаковки VB-Cable в {VBCABLE_DIR} не найдены VBCABLE_Setup_x64.exe и .sys"
        )
    log(f"VB-Cable готов: {VBCABLE_DIR}")
    return VBCABLE_DIR


def _ffmpeg_ready(folder: Path | None = None) -> bool:
    folder = folder or FFMPEG_DIR
    candidate = folder / "ffmpeg.exe"
    try:
        return candidate.is_file() and candidate.stat().st_size > 1_000_000
    except OSError:
        return False


def _ffmpeg_archive_ok(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as zipped:
            names = [item.filename.replace("\\", "/").lower() for item in zipped.infolist()]
    except Exception:
        return False
    return any(name.endswith("bin/ffmpeg.exe") or name == "ffmpeg.exe" for name in names)


def _ffmpeg_download_ok(target: Path) -> bool:
    return target.is_file() and _ffmpeg_archive_ok(target)


def _ffmpeg_download_file(url: str, target: Path) -> bool:
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Slotar-Setup/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as handle:
            shutil.copyfileobj(response, handle)
        if _ffmpeg_download_ok(target):
            return True
    except Exception as exc:
        log(f"Не удалось скачать ffmpeg с {url}: {exc}")
    return False


def _ffmpeg_curl_download(url: str, target: Path) -> bool:
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        return False
    try:
        result = subprocess.run(
            [
                curl,
                "-L",
                "--fail",
                "--connect-timeout",
                "15",
                "--max-time",
                "300",
                "-A",
                "Slotar-Setup/1.0",
                "-o",
                str(target),
                url,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == 0 and _ffmpeg_download_ok(target):
            return True
        log(f"curl не скачал ffmpeg с {url}: {(result.stderr or result.stdout or '').strip()[:200]}")
    except Exception as exc:
        log(f"Ошибка curl при загрузке ffmpeg с {url}: {exc}")
    return False


def prepare_ffmpeg_files() -> Path:
    """Скачивает статический ffmpeg для записи MP4 в native/ffmpeg при сборке."""
    if _ffmpeg_ready():
        return FFMPEG_DIR
    FFMPEG_DIR.mkdir(parents=True, exist_ok=True)
    work = BUILD_DIR / "ffmpeg_download"
    work.mkdir(parents=True, exist_ok=True)
    archive = work / "ffmpeg-release-essentials.zip"
    partial = work / "ffmpeg-release-essentials.zip.part"
    try:
        if partial.exists():
            partial.unlink()
    except OSError:
        pass
    if _ffmpeg_archive_ok(archive) or not _ffmpeg_download_ok(partial):
        if not _ffmpeg_archive_ok(archive):
            log(f"Скачиваю ffmpeg: {FFMPEG_URL}")
            downloaded = _ffmpeg_curl_download(FFMPEG_URL, partial) or _ffmpeg_download_file(FFMPEG_URL, partial)
            if downloaded:
                partial.replace(archive)
            else:
                try:
                    if partial.exists():
                        partial.unlink()
                except OSError:
                    pass
                raise RuntimeError(
                    "Не удалось автоматически скачать ffmpeg. "
                    f"Проверьте интернет или положите ffmpeg.exe в {FFMPEG_DIR}"
                )
    log(f"Распаковываю ffmpeg в {FFMPEG_DIR}")
    extract_dir = work / "extract"
    if extract_dir.exists():
        shutil.rmtree(extract_dir, ignore_errors=True)
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zipped:
        for member in zipped.infolist():
            name = member.filename.replace("\\", "/").lower()
            if name.endswith("bin/ffmpeg.exe") or name == "ffmpeg.exe":
                target = FFMPEG_DIR / "ffmpeg.exe"
                with zipped.open(member) as source, target.open("wb") as handle:
                    shutil.copyfileobj(source, handle)
                break
    if not _ffmpeg_ready():
        raise RuntimeError(f"После распаковки ffmpeg в {FFMPEG_DIR} не найден ffmpeg.exe")
    log(f"ffmpeg готов: {FFMPEG_DIR}")
    return FFMPEG_DIR


def log(message: str) -> None:
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        print(message.encode("ascii", errors="replace").decode("ascii"), flush=True)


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
    vbcable_dir = prepare_vbcable_files()
    ffmpeg_dir = prepare_ffmpeg_files()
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
        "--add-data", f"{vbcable_dir};native/vbcable",
        "--add-data", f"{ffmpeg_dir};native/ffmpeg",
        "--collect-all", "sounddevice",
        "--collect-all", "soundfile",
        "--collect-all", "soundcard",
        "--collect-all", "cffi",
        "--hidden-import", "_cffi_backend",
        "--paths", str(ROOT / "src"),
        "--paths", str(ROOT),
        "--hidden-import", "numpy",
        "--hidden-import", "pythoncom",
        "--hidden-import", "pywintypes",
        "--hidden-import", "win32timezone",
        "--hidden-import", "win32com",
        "--hidden-import", "win32com.client",
        "--hidden-import", "win32com.client.dynamic",
        "--hidden-import", "comtypes",
        "--hidden-import", "pycaw",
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
    portable_vb = exe.parent / "native" / "vbcable"
    if portable_vb.exists():
        shutil.rmtree(portable_vb, ignore_errors=True)
    portable_vb.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(vbcable_dir, portable_vb, dirs_exist_ok=True)
    portable_ffmpeg = exe.parent / "native" / "ffmpeg"
    if portable_ffmpeg.exists():
        shutil.rmtree(portable_ffmpeg, ignore_errors=True)
    portable_ffmpeg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ffmpeg_dir, portable_ffmpeg, dirs_exist_ok=True)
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
    log(f"Сборка установщика Inno Setup ({iscc})...")
    cmd = [iscc, f"/DMyAppVersion={version}", f"/DMyAppDir={source_dir}"]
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
    prepare_vbcable_files()
    prepare_ffmpeg_files()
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
