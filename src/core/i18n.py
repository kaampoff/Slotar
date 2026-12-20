"""Локализация Slotar: русский (по умолчанию) и английский языки интерфейса.

Перевод выполняется в момент создания/обновления текстов виджетов: функции Qt
оборачиваются один раз при вызове install_ui_translator(). Исходный текст в коде
остаётся на русском и служит ключом для словаря core/i18n_en.py.
"""
from __future__ import annotations

import re
from typing import Any

_LANG = "ru"
_INSTALLED = False
_PATTERNS: list[tuple[re.Pattern[str], str]] = []

try:
    from core.i18n_en import PATTERNS as _RAW_PATTERNS
    from core.i18n_en import TRANSLATIONS as _EN
except Exception:  # pragma: no cover
    _EN = {}
    _RAW_PATTERNS = []


def _compile_patterns() -> None:
    global _PATTERNS
    if _PATTERNS or not _RAW_PATTERNS:
        return
    compiled: list[tuple[re.Pattern[str], str]] = []
    # Сначала более длинные (специфичные) шаблоны, затем общие.
    for source, target in sorted(_RAW_PATTERNS, key=lambda item: len(item[0]), reverse=True):
        try:
            compiled.append((re.compile(source), target))
        except re.error:
            continue
    _PATTERNS = compiled


_compile_patterns()


def set_language(language: str) -> None:
    global _LANG
    value = str(language or "ru").strip().lower()
    _LANG = "en" if value.startswith("en") else "ru"


def get_language() -> str:
    return _LANG


def tr(text: Any) -> Any:
    """Переводит строку интерфейса на текущий язык (если перевод неизвестен — возвращает исходную)."""
    if not isinstance(text, str) or _LANG == "ru" or not text:
        return text
    exact = _EN.get(text)
    if exact is not None:
        return exact
    stripped = text.strip()
    if stripped != text and stripped in _EN:
        left = text[: len(text) - len(text.lstrip())]
        right = text[len(text.rstrip()):]
        return f"{left}{_EN[stripped]}{right}"
    if _PATTERNS:
        for pattern, replacement in _PATTERNS:
            try:
                if pattern.search(text):
                    return pattern.sub(replacement, text)
            except Exception:
                continue
    return text


def _translate_arg(args: list[Any], index: int, kwargs: dict[str, Any], key: str | None = None) -> None:
    if len(args) > index and isinstance(args[index], str):
        args[index] = tr(args[index])
    if key is None:
        key = "text"
    if key in kwargs and isinstance(kwargs[key], str):
        kwargs[key] = tr(kwargs[key])


def install_ui_translator() -> None:
    """Оборачивает PySide6-методы, чтобы все тексты интерфейса переводились автоматически."""
    global _INSTALLED
    if _INSTALLED:
        return
    try:
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import (
            QAbstractButton,
            QComboBox,
            QLabel,
            QLineEdit,
            QMenu,
            QPushButton,
            QTabWidget,
            QToolButton,
            QWidget,
        )
    except Exception:  # pragma: no cover
        return

    def wrap(cls: Any, method_name: str, arg_index: int, kw_name: str | None = None) -> None:
        try:
            original = getattr(cls, method_name)
        except Exception:
            return

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            items = list(args)
            try:
                _translate_arg(items, arg_index, kwargs, kw_name)
            except Exception:
                pass
            return original(*items, **kwargs)

        try:
            setattr(cls, method_name, wrapper)
        except Exception:  # pragma: no cover
            pass

    # Надписи и подсказки
    wrap(QLabel, "__init__", 1, "text")
    wrap(QLabel, "setText", 1, "text")
    wrap(QAbstractButton, "setText", 1, "text")
    wrap(QPushButton, "__init__", 1)
    wrap(QToolButton, "__init__", 1)
    wrap(QWidget, "setWindowTitle", 1, "title")
    wrap(QWidget, "setToolTip", 1, "text")
    wrap(QWidget, "setAccessibleName", 1, "name")
    wrap(QLineEdit, "setPlaceholderText", 1, "text")
    wrap(QComboBox, "addItem", 1, "text")
    wrap(QComboBox, "setItemText", 2, "text")
    wrap(QAction, "__init__", 1, "text")
    wrap(QAction, "setText", 1, "text")
    wrap(QTabWidget, "addTab", 2, "label")
    wrap(QTabWidget, "setTabText", 2, "label")

    # QComboBox.addItems — список строк
    try:
        original_add_items = QComboBox.addItems

        def add_items_wrapper(self: Any, texts: Any) -> Any:
            try:
                texts = [tr(item) if isinstance(item, str) else item for item in texts]
            except Exception:
                pass
            return original_add_items(self, texts)

        QComboBox.addItems = add_items_wrapper
    except Exception:  # pragma: no cover
        pass

    # QMenu.addAction: поддерживает addAction(text) и addAction(icon, text)
    try:
        original_add_action = QMenu.addAction

        def add_action_wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            items = list(args)
            if len(items) >= 2 and isinstance(items[1], str):
                items[1] = tr(items[1])
            elif items and isinstance(items[0], str):
                items[0] = tr(items[0])
            if "text" in kwargs and isinstance(kwargs["text"], str):
                kwargs["text"] = tr(kwargs["text"])
            return original_add_action(self, *items, **kwargs)

        QMenu.addAction = add_action_wrapper
    except Exception:  # pragma: no cover
        pass

    _INSTALLED = True
