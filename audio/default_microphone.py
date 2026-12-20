"""Переключение микрофона Windows по умолчанию на CABLE Output и возврат обратно."""
from __future__ import annotations

import atexit
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from core.paths import data_dir

try:
    from pycaw.constants import ERole
    from pycaw.utils import AudioUtilities
except Exception:  # pragma: no cover
    ERole = None  # type: ignore[assignment]
    AudioUtilities = None  # type: ignore[assignment]


class DefaultMicrophoneError(RuntimeError):
    pass


def _set_default_capture(endpoint_id: str) -> None:
    if not endpoint_id:
        raise DefaultMicrophoneError("Не задан идентификатор микрофона")
    if AudioUtilities is None or ERole is None:
        raise DefaultMicrophoneError("pycaw недоступен для переключения микрофона Windows")
    roles = [ERole.eConsole, ERole.eMultimedia, ERole.eCommunications]
    try:
        AudioUtilities.SetDefaultDevice(endpoint_id, roles=roles)
    except Exception as exc:
        raise DefaultMicrophoneError(f"Не удалось переключить микрофон по умолчанию: {exc}") from exc


def _get_default_capture() -> str:
    try:
        from audio.audio_devices import default_endpoint_id

        return default_endpoint_id("capture")
    except Exception:
        return ""


def _find_cable_output() -> str:
    try:
        from audio.audio_devices import find_cable_output_endpoint

        endpoint = find_cable_output_endpoint()
        if endpoint is not None:
            return endpoint.id
    except Exception:
        pass
    return ""


class DefaultMicrophoneRouter:
    """Хранит исходный физический микрофон и восстанавливает его при выключении/выходе."""

    def __init__(
        self,
        state_path: str | Path | None = None,
        *,
        logger: Any = None,
        get_default_fn: Callable[[], str] | None = None,
        set_default_fn: Callable[[str], None] | None = None,
        find_cable_fn: Callable[[], str] | None = None,
    ) -> None:
        self.state_path = Path(state_path) if state_path else data_dir() / "soundpad_default_mic.json"
        self.logger = logger
        self._get_default = get_default_fn or _get_default_capture
        self._set_default = set_default_fn or _set_default_capture
        self._find_cable = find_cable_fn or _find_cable_output
        self._lock = threading.RLock()
        self._active = False
        self._original_id = ""
        self._cable_id = ""
        self._atexit_registered = False
        atexit.register(self.restore)
        self._atexit_registered = True
        self._recover_if_needed()

    def _log(self, level: str, message: str, *args: Any) -> None:
        if self.logger is None:
            return
        try:
            getattr(self.logger, level)(message, *args)
        except Exception:
            pass

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def original_endpoint_id(self) -> str:
        with self._lock:
            return self._original_id

    @property
    def cable_endpoint_id(self) -> str:
        with self._lock:
            return self._cable_id

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.state_path.with_suffix(".json.tmp")
            temp.write_text(
                json.dumps(
                    {
                        "original_id": self._original_id,
                        "cable_id": self._cable_id,
                        "switched_at": time.time(),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            os.replace(temp, self.state_path)
        except Exception as exc:
            self._log("warning", "Не удалось сохранить состояние микрофона саундпада: %s", exc)

    def _clear_state(self) -> None:
        try:
            self.state_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _recover_if_needed(self) -> None:
        with self._lock:
            state = self._load_state()
            original = str(state.get("original_id") or "").strip()
            if not original:
                return
            try:
                current = self._get_default()
            except Exception:
                current = ""
            if current and current == original:
                self._clear_state()
                return
            try:
                self._set_default(original)
                self._log("info", "Восстановлен исходный микрофон после аварийного завершения: %s", original)
                self._clear_state()
            except Exception as exc:
                self._log(
                    "warning",
                    "Не удалось восстановить исходный микрофон после аварийного завершения: %s",
                    exc,
                )

    def activate(
        self,
        cable_output_id: str | None = None,
        *,
        fallback_original_id: str = "",
    ) -> str:
        with self._lock:
            if self._active and self._original_id:
                return self._original_id
            cable_id = str(cable_output_id or "").strip() or self._find_cable()
            if not cable_id:
                raise DefaultMicrophoneError(
                    "CABLE Output не найден. Установите виртуальный аудиокабель VB-Audio Virtual Cable."
                )
            try:
                current = self._get_default()
            except Exception:
                current = ""
            original = current if current and current != cable_id else ""
            if not original:
                original = str(fallback_original_id or "").strip()
                if original == cable_id:
                    original = ""
            if not original:
                raise DefaultMicrophoneError(
                    "Не удалось определить исходный физический микрофон для возврата."
                )
            self._original_id = original
            self._cable_id = cable_id
            self._save_state()
            try:
                self._set_default(cable_id)
            except Exception:
                self._original_id = ""
                self._cable_id = ""
                self._clear_state()
                raise
            self._active = True
            self._log(
                "info",
                "Микрофон по умолчанию переключён на CABLE Output: %s (исходный: %s)",
                cable_id,
                original,
            )
            return original

    def restore(self) -> bool:
        with self._lock:
            original = self._original_id
            if not original:
                state = self._load_state()
                original = str(state.get("original_id") or "").strip()
            if not original:
                self._active = False
                return True
            try:
                self._set_default(original)
            except Exception as exc:
                self._log(
                    "error",
                    "Не удалось вернуть исходный микрофон %s: %s",
                    original,
                    exc,
                )
                return False
            self._active = False
            self._original_id = ""
            self._cable_id = ""
            self._clear_state()
            self._log("info", "Возвращён исходный микрофон по умолчанию: %s", original)
            return True

    def shutdown(self) -> None:
        self.restore()
        if self._atexit_registered:
            try:
                atexit.unregister(self.restore)
            except Exception:
                pass
            self._atexit_registered = False
