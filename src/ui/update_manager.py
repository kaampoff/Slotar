"""Фоновый менеджер обновлений: проверка, загрузка, проверка SHA-256 и запуск установщика."""
from __future__ import annotations

import os
import threading
from typing import Any

from PySide6.QtCore import QObject, Signal

from core import updater
from core.logger import get_logger
from core.paths import updates_dir
from core.version import GITHUB_REPO, __version__

log = get_logger("updater")


class UpdateManager(QObject):
    state_changed = Signal(str, object)
    installer_launched = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._busy = False
        self._info: dict[str, Any] | None = None
        self._state = "idle"

    @property
    def state(self) -> str:
        return self._state

    @property
    def info(self) -> dict[str, Any] | None:
        return dict(self._info) if self._info else None

    def _set_state(self, state: str, payload: Any = None) -> None:
        self._state = state
        self.state_changed.emit(state, payload if payload is not None else {})

    def check(self, manual: bool = False) -> None:
        if self._busy:
            return
        self._busy = True
        self._set_state("checking", {"manual": manual})

        def worker() -> None:
            info = None
            error = ""
            try:
                info = updater.check_for_update(GITHUB_REPO, __version__, timeout=8.0)
            except updater.UpdateError as exc:
                error = str(exc)
            except Exception as exc:  # pragma: no cover
                error = f"Неизвестная ошибка: {exc}"
            self._busy = False
            if error:
                log.info("Проверка обновлений: %s", error)
                self._set_state("error", {"message": error, "manual": manual, "info": None})
                return
            if info is None:
                log.info("Обновлений нет (версия %s актуальна)", __version__)
                self._set_state("uptodate", {"manual": manual})
                return
            self._info = info
            log.info("Доступно обновление %s", info.get("version"))
            self._set_state("available", info)

        threading.Thread(target=worker, name="slotar-update-check", daemon=True).start()

    def install(self) -> None:
        info = self._info
        if self._busy or not info:
            return
        self._busy = True
        self._set_state(
            "downloading",
            {"downloaded": 0, "total": int(info.get("size") or 0), "info": info},
        )

        def progress(downloaded: int, total: int) -> None:
            self._set_state("downloading", {"downloaded": downloaded, "total": total, "info": info})

        def worker() -> None:
            try:
                path = updater.download_update(info, updates_dir(), progress_cb=progress)
                self._set_state("installing", {"info": info, "path": str(path)})
                if os.getenv("SLOTAR_SKIP_UPDATE_INSTALL", "") == "1":
                    self._busy = False
                    self._set_state("available", info)
                    return
                updater.launch_installer(path, restart=True)
                log.info("Установщик обновления запущен: %s", path)
                self.installer_launched.emit()
            except updater.UpdateError as exc:
                self._busy = False
                log.warning("Ошибка обновления: %s", exc)
                self._set_state("error", {"message": str(exc), "info": info, "phase": "download"})
            except Exception as exc:  # pragma: no cover
                self._busy = False
                log.exception("Неожиданная ошибка обновления")
                self._set_state("error", {"message": f"Не удалось установить обновление: {exc}", "info": info, "phase": "download"})

        threading.Thread(target=worker, name="slotar-update-download", daemon=True).start()
