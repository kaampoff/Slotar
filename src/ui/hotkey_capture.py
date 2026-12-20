"""Кнопка-захватчик горячей клавиши: нажал — выбрал сочетание — готово."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QPushButton, QWidget

from core.autoclicker import parse_hotkey


class HotkeyCaptureButton(QPushButton):
    """Кнопка бинда: клик переводит её в режим «Выберите клавишу…»."""

    hotkeyCaptured = Signal(str)

    def __init__(
        self,
        hotkey: str = "",
        parent: QWidget | None = None,
        placeholder: str = "Назначить клавишу",
    ) -> None:
        super().__init__(parent)
        self._hotkey = str(hotkey or "").strip()
        self._placeholder = placeholder
        self._capturing = False
        self.setObjectName("Secondary")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(170)
        self.setToolTip(
            "Нажмите, чтобы назначить клавишу. "
            "В режиме выбора нажмите нужное сочетание; Backspace — очистить, Esc — отмена."
        )
        self.clicked.connect(self._on_clicked)
        self._refresh()

    def hotkey_text(self) -> str:
        return self._hotkey

    def is_capturing(self) -> bool:
        return self._capturing

    def set_hotkey(self, text: str) -> None:
        self._hotkey = str(text or "").strip()
        self._capturing = False
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        self._refresh()

    def _refresh(self) -> None:
        if self._capturing:
            self.setText("Выберите клавишу…")
        elif self._hotkey:
            self.setText(self._hotkey)
        else:
            self.setText(self._placeholder)

    def _on_clicked(self) -> None:
        if self._capturing:
            self._cancel()
            return
        self._start_capture()

    def _start_capture(self) -> None:
        self._capturing = True
        self._refresh()
        self.setFocus(Qt.OtherFocusReason)
        try:
            self.grabKeyboard()
        except Exception:
            pass

    def _cancel(self) -> None:
        self._capturing = False
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        self._refresh()

    def _finish(self, text: str) -> None:
        self._capturing = False
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        clean = str(text or "").strip()
        self._hotkey = clean
        self._refresh()
        self.hotkeyCaptured.emit(clean)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not self._capturing:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key_Escape:
            self._cancel()
            event.accept()
            return
        if key == Qt.Key_Backspace:
            self._finish("")
            event.accept()
            return
        if key in (
            Qt.Key_Control,
            Qt.Key_Shift,
            Qt.Key_Alt,
            Qt.Key_Meta,
            Qt.Key_unknown,
        ):
            event.accept()
            return
        try:
            sequence = QKeySequence(event.keyCombination())
            text = sequence.toString(QKeySequence.SequenceFormat.PortableText).strip()
        except Exception:
            text = ""
        if not text:
            event.accept()
            return
        try:
            parse_hotkey(text)
        except ValueError:
            event.accept()
            return
        self._finish(text)
        event.accept()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        if self._capturing:
            self._cancel()
        super().focusOutEvent(event)
