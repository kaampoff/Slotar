"""Публикация обновления Slotar на GitHub в одно действие (release.bat).

Что делает скрипт:
  1. Проверяет git, GitHub CLI (gh), вход в аккаунт и Inno Setup.
  2. Определяет версию: если текущая уже выпущена - увеличивает патч (или minor/major из аргумента).
  3. Собирает Slotar.exe и установщик SlotarSetup.exe.
  4. Считает SHA-256 установщика и добавляет его в описание релиза (нужно для автообновления).
  5. Делает коммит, пуш, тег, создаёт (или обновляет) GitHub Release с вложением SlotarSetup.exe.
  6. Обновляет fallback-версию, дату и размер установщика в index.html сайта (локально или через gh api).

Использование:
    release.bat                - выпустить патч-обновление (1.0.0 → 1.0.1)
    release.bat minor          - минорное обновление (1.0.1 → 1.1.0)
    release.bat major          - мажорное обновление
    release.bat 1.5.0          - выпустить конкретную версию
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "src" / "core" / "version.py"
NOTES_FILE = ROOT / "RELEASE_NOTES.md"
STATE_FILE = ROOT / ".release_state.json"
INSTALLER = ROOT / "installer" / "Output" / "SlotarSetup.exe"
APP_NAME = "Slotar"

NOTES_PLACEHOLDER_MARKERS = ("<!-- notes -->",)
SITE_REPO = "slotarapp/slotarapp.github.io"
SITE_BRANCH = "main"
SITE_FALLBACK_RE = re.compile(
    r'(<([a-zA-Z0-9]+)\b[^>]*\bdata-slotar-([a-z-]+)\b[^>]*>)(.*?)(</\2>)',
    re.DOTALL,
)


class ReleaseError(RuntimeError):
    pass


def log(message: str) -> None:
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        print(message.encode("ascii", errors="replace").decode("ascii"), flush=True)


def run(
    cmd: list[str],
    check: bool = True,
    capture: bool = False,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess:
    full_env = None
    if env:
        import os

        full_env = os.environ.copy()
        full_env.update(env)
        full_env["PYTHONIOENCODING"] = "utf-8"
    log("> " + " ".join(cmd))
    result = subprocess.run(
        cmd,
        cwd=str(cwd or ROOT),
        capture_output=capture,
        text=True,
        encoding="utf-8" if capture else None,
        errors="replace" if capture else None,
        input=input_text,
        env=full_env,
    )
    if check and result.returncode != 0:
        detail = ""
        if capture:
            detail = (result.stderr or result.stdout or "").strip()
        raise ReleaseError(f"Команда завершилась с ошибкой (код {result.returncode}): {' '.join(cmd)}\n{detail}".strip())
    return result


def run_capture(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    result = run(cmd, check=False, capture=True, cwd=cwd)
    output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
    return result.returncode, output


# ---------------------------------------------------------------------------
# Версия и репозиторий
# ---------------------------------------------------------------------------
def read_version_file() -> tuple[str, str]:
    text = VERSION_FILE.read_text(encoding="utf-8")
    ver = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    repo = re.search(r'GITHUB_REPO\s*=\s*"([^"]*)"', text)
    if not ver:
        raise ReleaseError("В src/core/version.py не найдена строка __version__ = \"...\"")
    return ver.group(1), (repo.group(1) if repo else "")


def write_version_file(version: str, repo: str | None = None) -> None:
    text = VERSION_FILE.read_text(encoding="utf-8")
    text = re.sub(r'(__version__\s*=\s*)"[^"]+"', rf'\1"{version}"', text, count=1)
    if repo:
        text = re.sub(r'(GITHUB_REPO\s*=\s*)"[^"]*"', rf'\1"{repo}"', text, count=1)
    VERSION_FILE.write_text(text, encoding="utf-8")


def bump_version(current: str, kind: str) -> str:
    parts = [int(x) for x in re.findall(r"\d+", current)]
    while len(parts) < 3:
        parts.append(0)
    major, minor, patch = parts[:3]
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def version_key(value: str) -> tuple[int, ...]:
    parts = [int(x) for x in re.findall(r"\d+", value)][:3]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def parse_github_slug(url: str) -> str:
    match = re.search(r"github\.com[:/]([^/]+)/([^/\s]+?)(?:\.git)?/?$", url.strip(), re.IGNORECASE)
    if not match:
        return ""
    return f"{match.group(1)}/{match.group(2)}"


def find_gh() -> str:
    gh = shutil.which("gh")
    if not gh:
        raise ReleaseError("GitHub CLI (gh) не найден. Установите его: https://cli.github.com/ и выполните «gh auth login».")
    return gh


def find_git() -> str:
    git = shutil.which("git")
    if not git:
        raise ReleaseError("Git не найден. Установите Git for Windows.")
    return git


def gh_auth_login(gh: str) -> str:
    code, output = run_capture([gh, "api", "user", "--jq", ".login"])
    if code != 0 or not output.strip():
        raise ReleaseError("GitHub CLI не авторизован. Выполните в терминале: gh auth login")
    return output.strip().splitlines()[-1].strip()


def repo_exists(gh: str, slug: str) -> bool:
    code, _ = run_capture([gh, "repo", "view", slug, "--json", "name"])
    return code == 0


def create_repo(gh: str, slug: str) -> None:
    log(f"Репозиторий {slug} не найден - создаю публичный репозиторий на GitHub...")
    run(
        [
            gh, "repo", "create", slug,
            "--public",
            "--description", "Slotar — полезный инструмент для повседневного пользования",
        ]
    )
    log(f"Репозиторий создан: https://github.com/{slug}")


def remote_release_exists(gh: str, slug: str, tag: str) -> bool:
    code, _ = run_capture([gh, "release", "view", tag, "--repo", slug])
    return code == 0


def local_tag_exists(git: str, tag: str) -> bool:
    code, _ = run_capture([git, "rev-parse", "-q", "--verify", f"refs/tags/{tag}"])
    return code == 0


# ---------------------------------------------------------------------------
# Fallback-значения на сайте Slotar
# ---------------------------------------------------------------------------
def build_site_values(version: str, size_bytes: int, published_at: datetime | None = None) -> dict[str, str]:
    published = published_at or datetime.now()
    size_mb = f"{int(size_bytes) / (1024 * 1024):.1f}".replace(".", ",") + " МБ"
    size_bytes_text = f"{int(size_bytes):,}".replace(",", " ")
    months = ("янв.", "февр.", "мар.", "апр.", "мая", "июн.", "июл.", "авг.", "сент.", "окт.", "нояб.", "дек.")
    date_text = f"{published.day} {months[published.month - 1]} {published.year}"
    return {
        "version": str(version).strip().lstrip("vV"),
        "size": size_mb,
        "size-bytes": size_bytes_text,
        "date": date_text,
    }


def replace_site_fallbacks(text: str, values: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        value = values.get(match.group(3))
        if value is None:
            return match.group(0)
        return match.group(1) + value + match.group(5)

    return SITE_FALLBACK_RE.sub(repl, text)


def find_site_repo() -> Path | None:
    import os

    candidates: list[Path] = []
    env_dir = os.environ.get("SLOTAR_SITE_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    for name in ("slotarapp-site", "slotarapp.github.io", "slotarapp"):
        candidates.append(ROOT.parent / name)
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            key = candidate.resolve()
        except OSError:
            key = candidate
        if key in seen:
            continue
        seen.add(key)
        if (candidate / ".git").exists() and (candidate / "index.html").exists():
            return candidate
    return None


def update_site_html_files(site_dir: Path, values: dict[str, str]) -> list[Path]:
    changed: list[Path] = []
    for path in sorted(site_dir.glob("*.html")):
        try:
            with path.open("r", encoding="utf-8", newline="") as handle:
                text = handle.read()
        except OSError:
            continue
        updated = replace_site_fallbacks(text, values)
        if updated == text:
            continue
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(updated)
        changed.append(path)
    return changed


def update_site_fallback_local(git: str, site_dir: Path, values: dict[str, str], version: str) -> bool:
    changed = update_site_html_files(site_dir, values)
    if not changed:
        log("Fallback на сайте уже актуален - изменения не нужны.")
        return True
    names = [path.name for path in changed]
    log("Обновлены fallback-значения на сайте: " + ", ".join(names))
    run([git, "-C", str(site_dir), "add", "--", *names], cwd=site_dir)
    commit = run(
        [git, "-C", str(site_dir), "commit", "-m", f"site: update fallback for {APP_NAME} {version}"],
        check=False,
        cwd=site_dir,
    )
    if commit.returncode != 0:
        log("Не удалось закоммитить изменения сайта.")
        return False
    push = run([git, "-C", str(site_dir), "push", "origin", "HEAD"], check=False, cwd=site_dir)
    if push.returncode != 0:
        log("Не удалось запушить изменения сайта.")
        return False
    return True


def gh_api_json(gh: str, args: list[str]) -> Any:
    result = run([gh, "api", *args], check=False, capture=True)
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return None


def update_site_fallback_remote(gh: str, values: dict[str, str], version: str) -> bool:
    meta = gh_api_json(gh, [f"repos/{SITE_REPO}/contents/index.html"])
    if not isinstance(meta, dict) or not meta.get("content"):
        log("Не удалось прочитать index.html сайта через GitHub API.")
        return False
    try:
        raw = base64.b64decode(meta["content"]).decode("utf-8")
    except Exception:
        log("Не удалось декодировать index.html сайта.")
        return False
    updated = replace_site_fallbacks(raw, values)
    if updated == raw:
        log("Fallback в index.html на GitHub уже актуален.")
        return True
    payload: dict[str, Any] = {
        "message": f"site: update fallback for {APP_NAME} {version}",
        "content": base64.b64encode(updated.encode("utf-8")).decode("ascii"),
        "branch": str(meta.get("branch") or SITE_BRANCH) or SITE_BRANCH,
    }
    if meta.get("sha"):
        payload["sha"] = meta["sha"]
    result = run(
        [gh, "api", "--method", "PUT", f"repos/{SITE_REPO}/contents/index.html", "--input", "-"],
        check=False,
        capture=True,
        input_text=json.dumps(payload, ensure_ascii=False),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        log("Не удалось обновить index.html на GitHub: " + detail)
        return False
    log("Fallback в index.html на GitHub обновлён.")
    return True


def update_site_fallback(gh: str, git: str, version: str, installer_path: Path) -> None:
    try:
        if not installer_path.exists():
            log("Установщик не найден - fallback сайта не обновлён.")
            return
        values = build_site_values(version, installer_path.stat().st_size, datetime.now())
        site_dir = find_site_repo()
        if site_dir is not None:
            log(f"Обновляю fallback на локальном сайте: {site_dir}")
            if update_site_fallback_local(git, site_dir, values, version):
                return
            log("Локальное обновление сайта не удалось - пробую через GitHub API.")
        else:
            log("Локальный репозиторий сайта не найден - обновляю index.html через GitHub API.")
        if not update_site_fallback_remote(gh, values, version):
            log("ВНИМАНИЕ: не удалось обновить запасную версию на сайте.")
    except Exception as exc:
        log(f"ВНИМАНИЕ: ошибка обновления запасной версии на сайте: {exc}")


# ---------------------------------------------------------------------------
# Git и заметки
# ---------------------------------------------------------------------------
def ensure_git_repo(git: str, gh: str) -> None:
    if not (ROOT / ".git").exists():
        log("Инициализирую git-репозиторий...")
        run([git, "init", "-b", "main"])
    code, name = run_capture([git, "config", "user.name"])
    if code != 0 or not name.strip():
        login = gh_auth_login(gh)
        run([git, "config", "user.name", login])
    code, email = run_capture([git, "config", "user.email"])
    if code != 0 or not email.strip():
        login = gh_auth_login(gh)
        run([git, "config", "user.email", f"{login}@users.noreply.github.com"])


def current_branch(git: str) -> str:
    code, out = run_capture([git, "symbolic-ref", "--short", "HEAD"])
    branch = out.strip().splitlines()[-1].strip() if code == 0 and out.strip() else ""
    return branch or "main"


def ensure_origin(git: str, slug: str) -> None:
    code, out = run_capture([git, "remote", "get-url", "origin"])
    if code == 0 and out.strip():
        return
    run([git, "remote", "add", "origin", f"https://github.com/{slug}.git"])


def push_with_retry(git: str, gh: str, args: list[str]) -> None:
    result = run([git, *args], check=False)
    if result.returncode == 0:
        return
    log("Пуш не удался - пробую настроить git для gh и повторить...")
    run([gh, "auth", "setup-git"], check=False)
    run([git, *args])


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict[str, Any]) -> None:
    try:
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def collect_auto_notes(git: str, new_version: str) -> str:
    code, out = run_capture([git, "describe", "--tags", "--abbrev=0"])
    prev_tag = out.strip().splitlines()[-1].strip() if code == 0 and out.strip() else ""
    range_spec = f"{prev_tag}..HEAD" if prev_tag else "HEAD"
    code, log_text = run_capture([git, "log", range_spec, "--no-merges", "--pretty=format:- %s"])
    lines: list[str] = []
    if code == 0:
        for line in log_text.splitlines():
            clean = line.strip()
            if not clean.startswith("- "):
                continue
            msg = clean[2:].strip()
            low = msg.lower()
            if low.startswith(("release:", "chore: prepare release")):
                continue
            if msg not in [l[2:] for l in lines]:
                lines.append(clean)
    if not lines:
        lines = ["- Обновление приложения и установщика."]
    if len(lines) > 25:
        lines = lines[:25] + ["- …и другие улучшения."]
    return f"## Что нового в Slotar {new_version}\n\n" + "\n".join(lines)


def resolve_notes(git: str, new_version: str, state: dict[str, Any]) -> str:
    raw = NOTES_FILE.read_text(encoding="utf-8").strip() if NOTES_FILE.exists() else ""
    is_placeholder = (not raw) or any(marker in raw for marker in NOTES_PLACEHOLDER_MARKERS)
    same_as_last = raw and raw == str(state.get("last_notes_input") or "")
    if raw and not is_placeholder and not same_as_last:
        notes = raw
    else:
        notes = collect_auto_notes(git, new_version)
    # Убираем служебные HTML-комментарии и не даём продублировать SHA-256 из прошлой заметки.
    notes = re.sub(r"<!--.*?-->", "", notes, flags=re.DOTALL)
    notes = re.sub(r"\n*---\s*\n?SHA256:\s*[a-fA-F0-9]{64}\s*$", "", notes).strip()
    return notes


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Основной сценарий
# ---------------------------------------------------------------------------
def release() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    args = [a.strip() for a in sys.argv[1:] if a.strip()]
    kind = "patch"
    explicit: str | None = None
    dry_run = False
    for arg in args:
        low = arg.lower()
        if low == "--dry-run":
            dry_run = True
        elif low in ("major", "minor", "patch"):
            kind = low
        elif re.fullmatch(r"\d+(\.\d+){1,2}", arg):
            explicit = arg
        else:
            raise ReleaseError(f"Неизвестный аргумент: {arg}. Используйте: patch | minor | major | 1.2.3 | --dry-run")

    gh = find_gh()
    git = find_git()
    gh_auth_login(gh)

    script_dir = ROOT / "build.py"
    if not script_dir.exists():
        raise ReleaseError("Не найден build.py")
    try:
        sys.path.insert(0, str(ROOT))
        import build as build_module  # type: ignore

        if not build_module.find_iscc():
            raise ReleaseError("Inno Setup 6 (ISCC.exe) не найден. Установите Inno Setup 6 и повторите запуск.")
    except ImportError:
        pass

    ensure_git_repo(git, gh)

    # Определяем репозиторий: приоритет у remote origin, иначе - GITHUB_REPO из version.py.
    code, out = run_capture([git, "remote", "get-url", "origin"])
    configured_version, configured_repo = read_version_file()
    if code == 0 and out.strip():
        slug = parse_github_slug(out.strip().splitlines()[-1].strip())
        if not slug:
            raise ReleaseError(f"Не удалось разобрать адрес origin: {out.strip()}")
    else:
        slug = configured_repo.strip()
        if "/" not in slug or any(x in slug.lower() for x in ("your", "username", "example")):
            login = gh_auth_login(gh)
            slug = f"{login}/{APP_NAME}"
    if configured_repo != slug:
        log(f"GITHUB_REPO в version.py обновлён: {configured_repo or '-'} → {slug}")
        write_version_file(configured_version, repo=slug)

    repo_exists_flag = repo_exists(gh, slug)
    current, _ = read_version_file()
    tag_current = f"v{current}"
    already_released = remote_release_exists(gh, slug, tag_current) if repo_exists_flag else local_tag_exists(git, tag_current)

    if explicit:
        new_version = explicit
    elif already_released:
        new_version = bump_version(current, kind)
    else:
        new_version = current
    tag = f"v{new_version}"
    if version_key(new_version) < version_key(current):
        raise ReleaseError(f"Новая версия {new_version} меньше текущей {current}")
    log(f"Версия: {current} → {new_version} (тег {tag})")
    write_version_file(new_version)

    log("=== Шаг 1/5: сборка приложения и установщика ===")
    if INSTALLER.exists():
        try:
            INSTALLER.unlink()
        except OSError:
            pass
    run([sys.executable, str(ROOT / "build.py")])
    if not INSTALLER.exists():
        raise ReleaseError("Установщик installer/Output/SlotarSetup.exe не был создан")
    if not (ROOT / "dist" / APP_NAME / f"{APP_NAME}.exe").exists():
        raise ReleaseError("Не найден dist/Slotar/Slotar.exe")
    digest = sha256_file(INSTALLER)
    log(f"SHA-256 установщика: {digest}")

    if dry_run:
        state = load_state()
        notes = resolve_notes(git, new_version, state)
        log("=== РЕЖИМ --dry-run: сборка готова, публикация не выполняется ===")
        log(f"Будут опубликованы: {tag} в {slug}, установщик {INSTALLER.name} ({INSTALLER.stat().st_size / (1024 * 1024):.1f} МБ)")
        log("Заметки релиза:\n" + notes)
        return 0

    log("=== Шаг 2/5: git-коммит, пуш и тег ===")
    state = load_state()
    branch = current_branch(git)
    run([git, "add", "-A"])
    commit = run([git, "commit", "-m", f"release: {APP_NAME} {new_version}"], check=False)
    if commit.returncode != 0:
        log("Новых изменений для коммита нет - публикую текущий HEAD.")
    # Заметки собираем после коммита, чтобы в авто-заметки попали и изменения этого релиза.
    notes = resolve_notes(git, new_version, state)

    if not repo_exists_flag:
        create_repo(gh, slug)
        repo_exists_flag = True
    ensure_origin(git, slug)
    push_with_retry(git, gh, ["push", "-u", "origin", "HEAD"])

    # Если в remote уже есть тег этого релиза, не перезаписываем его молча.
    existing_release = remote_release_exists(gh, slug, tag)
    if not existing_release:
        if local_tag_exists(git, tag):
            run([git, "tag", "-d", tag], check=False)
        run([git, "tag", "-a", tag, "-m", f"{APP_NAME} {new_version}"])
        push_with_retry(git, gh, ["push", "origin", f"refs/tags/{tag}"])

    log("=== Шаг 3/5: публикация GitHub Release ===")
    body = f"{notes.rstrip()}\n\n---\nSHA256: {digest}\n"
    notes_path = ROOT / "build" / f"release_notes_{tag}.md"
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    notes_path.write_text(body, encoding="utf-8")

    if existing_release:
        log(f"Релиз {tag} уже существует - обновляю описание и перезаливая установщик.")
        run([gh, "release", "upload", tag, str(INSTALLER), "--repo", slug, "--clobber"])
        run([gh, "release", "edit", tag, "--repo", slug, "--title", f"{APP_NAME} {new_version}", "--notes-file", str(notes_path)])
    else:
        run(
            [
                gh, "release", "create", tag, str(INSTALLER),
                "--repo", slug,
                "--title", f"{APP_NAME} {new_version}",
                "--notes-file", str(notes_path),
                "--target", branch,
            ]
        )

    log("=== Шаг 4/5: обновление fallback на сайте ===")
    update_site_fallback(gh, git, new_version, INSTALLER)

    log("=== Шаг 5/5: готово ===")
    state.update(
        {
            "last_tag": tag,
            "last_version": new_version,
            "last_notes_input": raw_notes_input(),
            "published_at": int(time.time()),
        }
    )
    save_state(state)
    url = f"https://github.com/{slug}/releases/tag/{tag}"
    log(f"Релиз опубликован: {url}")
    log(f"Установщик: https://github.com/{slug}/releases/download/{tag}/SlotarSetup.exe")
    log("Пользователи со старыми версиями увидят обновление автоматически при следующей проверке.")
    return 0


def raw_notes_input() -> str:
    try:
        return NOTES_FILE.read_text(encoding="utf-8").strip() if NOTES_FILE.exists() else ""
    except OSError:
        return ""


def main() -> int:
    try:
        return release()
    except ReleaseError as exc:
        log("")
        log("ОШИБКА: " + str(exc))
        return 1
    except KeyboardInterrupt:
        log("Отменено пользователем.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
