"""Защита от второго экземпляра: именованный мьютекс Windows + локальный сокет Qt."""
from __future__ import annotations

import ctypes
import os
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def server_name() -> str:
    return os.getenv("SLOTAR_SERVER_NAME", "Slotar.SingleInstance.v1")


def mutex_name() -> str:
    return os.getenv("SLOTAR_MUTEX_NAME", "Local\\Slotar.SingleInstance.Mutex.v1")


class SingleInstance(QObject):
    message_received = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server: QLocalServer | None = None
        self._mutex: Any = None
        self._primary = False

    @property
    def is_primary(self) -> bool:
        return self._primary

    def acquire(self) -> bool:
        """Занимает системный мьютекс. False означает, что Slotar уже запущен."""
        if self._primary:
            return True
        if os.name != "nt":
            self._primary = True
            return True
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            create = kernel32.CreateMutexW
            create.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            create.restype = ctypes.c_void_p
            handle = create(None, False, mutex_name())
            last_error = ctypes.get_last_error()
            if not handle:
                self._primary = True
                return True
            if last_error == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(ctypes.c_void_p(handle))
                return False
            self._mutex = handle
            self._primary = True
            return True
        except Exception:
            self._primary = True
            return True

    def release(self) -> None:
        if self._mutex and os.name == "nt":
            try:
                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(ctypes.c_void_p(int(self._mutex)))
            except Exception:
                pass
        self._mutex = None
        self._primary = False

    def notify_existing(self, message: str = "show", timeout_ms: int = 450) -> bool:
        socket = QLocalSocket()
        socket.connectToServer(server_name())
        if not socket.waitForConnected(timeout_ms):
            return False
        try:
            socket.write(message.encode("utf-8"))
            socket.flush()
            socket.waitForBytesWritten(timeout_ms)
        finally:
            socket.disconnectFromServer()
        return True

    def listen(self) -> bool:
        name = server_name()
        QLocalServer.removeServer(name)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        self._server.newConnection.connect(self._on_new_connection)
        return self._server.listen(name)

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        socket = self._server.nextPendingConnection()
        if socket is None:
            return
        if socket.bytesAvailable() == 0:
            socket.waitForReadyRead(150)
        data = bytes(socket.readAll()).decode("utf-8", errors="ignore").strip()
        socket.disconnectFromServer()
        socket.deleteLater()
        if data:
            self.message_received.emit(data)
