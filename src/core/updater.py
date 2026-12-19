"""Автообновление Slotar из GitHub Releases.

Релиз должен содержать установщик SlotarSetup.exe и его контрольную сумму SHA-256
(в тексте релиза строкой «SHA256: ...» или в поле digest ассета).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from core.version import GITHUB_REPO, __version__

USER_AGENT = f"Slotar-Updater/{__version__}"
_SHA_RE = re.compile(r"(?:SHA[- ]?256)\s*[:\-]?\s*([a-fA-F0-9]{64})", re.IGNORECASE)


class UpdateError(RuntimeError):
    """Ошибка проверки или установки обновления (с понятным пользователю текстом)."""


class UpdateCancelled(Exception):
    pass


def releases_page_url(repo: str = GITHUB_REPO) -> str:
    return f"https://github.com/{repo}/releases"


def release_page_url(version: str, repo: str = GITHUB_REPO) -> str:
    return f"https://github.com/{repo}/releases/tag/v{version.lstrip('vV')}"


def parse_version(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(value or "").strip().lstrip("vV").split("."):
        num = ""
        for ch in chunk:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    return tuple(parts) if parts else (0,)


def is_newer(remote: str, local: str) -> bool:
    a, b = parse_version(remote), parse_version(local)
    length = max(len(a), len(b))
    a += (0,) * (length - len(a))
    b += (0,) * (length - len(b))
    return a > b


def parse_sha256(notes: str, asset: dict[str, Any] | None = None) -> str:
    if asset:
        digest = str(asset.get("digest") or "").strip().lower()
        if digest.startswith("sha256:") and len(digest) == 71:
            return digest.split(":", 1)[1]
    match = _SHA_RE.search(notes or "")
    return match.group(1).lower() if match else ""


def pick_installer_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not assets:
        return None
    for asset in assets:
        if str(asset.get("name") or "").lower() == "slotarsetup.exe":
            return asset
    for asset in assets:
        name = str(asset.get("name") or "").lower()
        if name.endswith("setup.exe") or (name.endswith(".exe") and "setup" in name):
            return asset
    for asset in assets:
        if str(asset.get("name") or "").lower().endswith(".exe"):
            return asset
    return None


def get_latest_release(repo: str = GITHUB_REPO, timeout: float = 8.0) -> dict[str, Any]:
    if not repo or "/" not in repo:
        raise UpdateError("В version.py не указан репозиторий GitHub (GITHUB_REPO)")
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("Релизы ещё не опубликованы на GitHub") from exc
        if exc.code == 403:
            raise UpdateError("GitHub временно ограничил запросы. Попробуйте позже") from exc
        raise UpdateError(f"GitHub ответил ошибкой {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise UpdateError("Нет соединения с GitHub") from exc
    except TimeoutError as exc:
        raise UpdateError("GitHub не ответил вовремя") from exc
    except Exception as exc:
        raise UpdateError(f"Не удалось проверить обновления: {exc}") from exc


def check_for_update(
    repo: str = GITHUB_REPO,
    current: str = __version__,
    timeout: float = 8.0,
) -> dict[str, Any] | None:
    """Возвращает описание обновления или None, если версия актуальна."""
    data = get_latest_release(repo, timeout=timeout)
    remote_version = str(data.get("tag_name") or "").strip().lstrip("vV")
    if not remote_version:
        raise UpdateError("В последнем релизе не указана версия")
    if not is_newer(remote_version, current):
        return None
    notes = str(data.get("body") or "").strip()
    asset = pick_installer_asset(data.get("assets") or [])
    if not asset or not asset.get("browser_download_url"):
        raise UpdateError("В последнем релизе нет установщика SlotarSetup.exe")
    sha256 = parse_sha256(notes, asset)
    return {
        "version": remote_version,
        "notes": notes,
        "url": str(asset.get("browser_download_url")),
        "name": str(asset.get("name") or "SlotarSetup.exe"),
        "size": int(asset.get("size") or 0),
        "sha256": sha256,
        "html_url": str(data.get("html_url") or release_page_url(remote_version, repo)),
        "published_at": str(data.get("published_at") or ""),
        "repo": repo,
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cleanup_updates(dest_dir: Path, keep_file: Path | None = None) -> int:
    """Удаляет накопившиеся установщики обновлений и временные файлы загрузки.

    keep_file позволяет оставить один файл (например, только что скачанный установщик).
    Занятые системой файлы пропускаются без ошибки — их удалит следующий запуск.
    """
    folder = Path(dest_dir)
    if not folder.exists():
        return 0
    keep = None
    if keep_file is not None:
        try:
            keep = Path(keep_file).resolve()
        except OSError:
            keep = None
    removed = 0
    try:
        candidates = list(folder.iterdir())
    except OSError:
        return 0
    for path in candidates:
        try:
            if not path.is_file():
                continue
            name = path.name.lower()
            is_setup_file = name.startswith("slotarsetup") and (name.endswith(".exe") or name.endswith(".part"))
            is_stale_meta = name == "last_download.json"
            if not (is_setup_file or is_stale_meta):
                continue
            if keep is not None and path.resolve() == keep:
                continue
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def download_update(
    info: dict[str, Any],
    dest_dir: Path,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 60.0,
) -> Path:
    expected = str(info.get("sha256") or "").lower()
    if not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise UpdateError("В релизе нет контрольной суммы SHA-256 — автоустановка отключена для безопасности")
    dest_dir.mkdir(parents=True, exist_ok=True)
    cleanup_updates(dest_dir)
    filename = f"SlotarSetup-{re.sub(r'[^0-9A-Za-z._-]', '', str(info.get('version') or 'update'))}.exe"
    target = dest_dir / filename
    temp = target.with_suffix(".exe.part")
    req = urllib.request.Request(str(info["url"]), headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or info.get("size") or 0)
            downloaded = 0
            last_report = 0.0
            with open(temp, "wb") as handle:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCancelled()
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    downloaded += len(chunk)
                    now = time.time()
                    if progress_cb and (now - last_report > 0.08 or (total and downloaded >= total)):
                        progress_cb(downloaded, total)
                        last_report = now
            if progress_cb:
                progress_cb(downloaded, total or downloaded)
    except UpdateCancelled:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except urllib.error.URLError as exc:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise UpdateError("Не удалось скачать обновление: нет соединения с GitHub") from exc
    except UpdateError:
        raise
    except Exception as exc:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise UpdateError(f"Не удалось скачать обновление: {exc}") from exc

    actual = sha256_file(temp)
    if actual != expected:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise UpdateError("Контрольная сумма установщика не совпала. Загрузка отклонена")
    temp.replace(target)
    return target


def installer_command(installer_path: Path, restart: bool = True) -> list[str]:
    cmd = [
        str(installer_path),
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        "/FORCECLOSEAPPLICATIONS",
    ]
    if restart:
        cmd.append("/RESTART=1")
    return cmd


def launch_installer(installer_path: Path, restart: bool = True) -> None:
    if not Path(installer_path).exists():
        raise UpdateError("Установщик обновления не найден")
    try:
        subprocess.Popen(installer_command(Path(installer_path), restart=restart), close_fds=True)
    except OSError as exc:
        raise UpdateError(f"Не удалось запустить установщик: {exc}") from exc
