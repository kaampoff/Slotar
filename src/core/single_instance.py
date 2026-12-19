"""Защита от второго экземпляра через локальный сокет Qt."""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def server_name() -> str:
    return os.getenv("SLOTAR_SERVER_NAME", "Slotar.SingleInstance.v1")


class SingleInstance(QObject):
    message_received = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server: QLocalServer | None = None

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
