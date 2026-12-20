"""Автокликер: фоновый поток кликов мышью и глобальная горячая клавиша Windows."""
from __future__ import annotations

import ctypes
import threading
import time
from typing import Any, Callable

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040

BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}
BUTTON_LABELS = {"left": "Левая", "right": "Правая", "middle": "Средняя"}
MODE_LABELS = {"cursor": "В позиции курсора", "point": "По выбранной точке"}

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000


def parse_hotkey(text: str) -> tuple[int, int]:
    """Разбирает строку вида 'Ctrl+Shift+F6' в (модификаторы, виртуальный код)."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("Горячая клавиша не задана")
    parts = [p.strip() for p in raw.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Горячая клавиша не задана")
    mods = 0
    key = ""
    for part in parts:
        low = part.lower()
        if low in ("ctrl", "control", "контрол", "leftctrl", "rightctrl"):
            mods |= MOD_CONTROL
        elif low in ("alt", "модификатор"):
            mods |= MOD_ALT
        elif low in ("shift", "shift+", "сдвиг"):
            mods |= MOD_SHIFT
        elif low in ("win", "meta", "windows", "super"):
            mods |= MOD_WIN
        else:
            key = part.upper()
    vk = _key_to_vk(key)
    if vk <= 0:
        raise ValueError(f"Клавиша «{key or raw}» не поддерживается")
    return mods, vk


def _key_to_vk(key: str) -> int:
    if not key:
        return 0
    if key.startswith("F") and key[1:].isdigit():
        num = int(key[1:])
        if 1 <= num <= 24:
            return 0x70 + num - 1
    if len(key) == 1:
        ch = key.upper()
        if "A" <= ch <= "Z":
            return ord(ch)
        if "0" <= ch <= "9":
            return ord(ch)
    special = {
        "SPACE": 0x20,
        "TAB": 0x09,
        "ENTER": 0x0D,
        "RETURN": 0x0D,
        "ESC": 0x1B,
        "ESCAPE": 0x1B,
        "BACKSPACE": 0x08,
        "INSERT": 0x2D,
        "INS": 0x2D,
        "DELETE": 0x2E,
        "DEL": 0x2E,
        "HOME": 0x24,
        "END": 0x23,
        "PAGEUP": 0x21,
        "PGUP": 0x21,
        "PAGEDOWN": 0x22,
        "PGDOWN": 0x22,
        "UP": 0x26,
        "DOWN": 0x28,
        "LEFT": 0x25,
        "RIGHT": 0x27,
        "PAUSE": 0x13,
        "CAPSLOCK": 0x14,
    }
    return special.get(key.upper(), 0)


def _mouse_event(flags: int) -> None:
    user32.mouse_event(flags, 0, 0, 0, 0)


class Autoclicker:
    """Потокобезопасный автокликер без UI-зависимостей."""

    def __init__(self, click_func: Callable[[int], None] | None = None, move_func: Callable[[int, int], None] | None = None) -> None:
        self._click_func = click_func or _mouse_event
        self._move_func = move_func or (lambda x, y: user32.SetCursorPos(int(x), int(y)))
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._running = False
        self._count = 0
        self._interval_ms = 100
        self._button = "left"
        self._mode = "cursor"
        self._point: tuple[int, int] | None = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def count(self) -> int:
        with self._lock:
            return self._count

    def start(
        self,
        interval_ms: int = 100,
        button: str = "left",
        mode: str = "cursor",
        point: tuple[int, int] | None = None,
    ) -> None:
        with self._lock:
            if self._running:
                return
            self._interval_ms = max(10, min(60000, int(interval_ms or 100)))
            self._button = button if button in BUTTON_FLAGS else "left"
            self._mode = "point" if mode == "point" and point else "cursor"
            self._point = (int(point[0]), int(point[1])) if point else None
            self._count = 0
            self._stop_event = threading.Event()
            self._running = True
            thread = threading.Thread(target=self._loop, name="slotar-autoclicker", daemon=True)
            self._thread = thread
            thread.start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._stop_event.set()
            thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        with self._lock:
            self._thread = None

    def toggle(self, *args: Any, **kwargs: Any) -> bool:
        if self.running:
            self.stop()
            return False
        self.start(*args, **kwargs)
        return True

    def _loop(self) -> None:
        down, up = BUTTON_FLAGS.get(self._button, BUTTON_FLAGS["left"])
        interval = self._interval_ms / 1000.0
        press_pause = min(0.008, max(0.001, interval * 0.2))
        next_time = time.perf_counter()
        while not self._stop_event.is_set():
            if self._mode == "point" and self._point is not None:
                try:
                    self._move_func(self._point[0], self._point[1])
                except Exception:
                    pass
            try:
                self._click_func(down)
                if self._stop_event.wait(press_pause):
                    try:
                        self._click_func(up)
                    except Exception:
                        pass
                    break
                self._click_func(up)
            except Exception:
                self.stop()
                break
            with self._lock:
                self._count += 1
            next_time += interval
            remaining = next_time - time.perf_counter()
            if remaining > 0:
                if self._stop_event.wait(remaining):
                    break
            else:
                # Если система не успевает, не копим долг и не грузим CPU впустую.
                next_time = time.perf_counter()


MSG_T = type("MSG", (ctypes.Structure,), {
    "_fields_": [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_uint),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
    ]
})


_HOTKEY_ID_LOCK = threading.Lock()
_NEXT_HOTKEY_ID = 0x5A01


def _allocate_hotkey_id() -> int:
    global _NEXT_HOTKEY_ID
    with _HOTKEY_ID_LOCK:
        value = _NEXT_HOTKEY_ID
        _NEXT_HOTKEY_ID += 1
        if _NEXT_HOTKEY_ID > 0xBFFF:
            _NEXT_HOTKEY_ID = 0x5A01
        return value


class GlobalHotkey:
    """Глобальная горячая клавиша через RegisterHotKey в отдельном потоке."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._ok = False
        self._error = ""
        self._hotkey = ""
        self._hotkey_id = _allocate_hotkey_id()

    def register(self, hotkey: str, callback: Callable[[], None]) -> tuple[bool, str]:
        self.unregister()
        try:
            mods, vk = parse_hotkey(hotkey)
        except ValueError as exc:
            return False, str(exc)
        with self._lock:
            self._hotkey = hotkey
            self._ok = False
            self._error = ""
            self._ready = threading.Event()
            thread = threading.Thread(
                target=self._run,
                args=(mods, vk, callback, self._hotkey_id),
                name="slotar-hotkey",
                daemon=True,
            )
            self._thread = thread
            thread.start()
        if not self._ready.wait(timeout=1.5):
            return False, "Не удалось запустить обработчик горячей клавиши"
        if self._ok:
            return True, ""
        return False, self._error or "Клавиша уже занята другой программой"

    def unregister(self) -> None:
        with self._lock:
            thread = self._thread
            tid = self._thread_id
            self._thread = None
            self._thread_id = None
        if thread is not None and thread.is_alive():
            if tid:
                try:
                    user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                except Exception:
                    pass
            thread.join(timeout=0.5)

    def _run(self, mods: int, vk: int, callback: Callable[[], None], hotkey_id: int) -> None:
        tid = kernel32.GetCurrentThreadId()
        with self._lock:
            self._thread_id = tid
        ok = bool(user32.RegisterHotKey(None, hotkey_id, mods | MOD_NOREPEAT, vk))
        with self._lock:
            self._ok = ok
            if not ok:
                err = ctypes.get_last_error()
                self._error = f"Windows не приняла сочетание (код {err})"
        self._ready.set()
        if not ok:
            return
        try:
            msg = MSG_T()
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY and int(msg.wParam) == int(hotkey_id):
                    try:
                        callback()
                    except Exception:
                        pass
        finally:
            try:
                user32.UnregisterHotKey(None, hotkey_id)
            except Exception:
                pass
