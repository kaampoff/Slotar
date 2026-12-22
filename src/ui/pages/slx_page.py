"""Страница «SlX»: горячие клавиши скриншотера, папка сохранения и последние снимки."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.autoclicker import GlobalHotkey
from core.i18n import tr
from core.slx import (
    capture_virtual_screen,
    default_slx_dir,
    full_screen_copy,
    list_recent_files,
    save_image,
    set_save_directory,
    slx_dir,
)
from ui.hotkey_capture import HotkeyCaptureButton
from ui.slx_colors import ColorPickerButton
from ui.slx_region import SlxCaptureOverlay
from ui.widgets import hline

THUMB_W = 196
THUMB_H = 116
DEFAULT_FULL_HOTKEY = "Ctrl+Shift+S"
DEFAULT_BAR_HOTKEY = "Ctrl+Shift+X"


class SlxPage(QWidget):
    notify = Signal(str, str)
    _full_hotkey_fired = Signal()
    _bar_hotkey_fired = Signal()

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        try:
            set_save_directory(self.config.settings().get("slx_save_dir") or "")
        except Exception:
            set_save_directory("")
        self._overlay: SlxCaptureOverlay | None = None
        self._draw_color = "#ff3b6b"
        self._hotkey_full = GlobalHotkey()
        self._hotkey_bar = GlobalHotkey()
        self._full_hotkey_fired.connect(self.screenshot_full_instant)
        self._bar_hotkey_fired.connect(self.open_capture_bar)
        self._thumbs: list[QToolButton] = []
        self._hotkey_ok = {"full": False, "bar": False}
        self._hotkey_messages = {"full": "", "bar": ""}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)

        host = QWidget()
        host.setObjectName("PageBody")
        scroll.setWidget(host)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(26, 20, 26, 28)
        layout.setSpacing(14)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("SlX", host)
        title.setObjectName("H1")
        subtitle = QLabel(
            tr("Скриншотер работает по горячим клавишам: снимок всего экрана и выделение области с инструментами поверх всех окон."),
            host,
        )
        subtitle.setObjectName("Small")
        subtitle.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        layout.addLayout(title_col)

        self._build_hotkeys_card(layout, host)
        self._build_recent_card(layout, host)
        layout.addStretch(1)

        self._register_hotkeys()
        self.refresh_recent()

    # ---------- построение ----------
    @staticmethod
    def _make_card(parent: QWidget, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("Card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 15, 18, 16)
        box.setSpacing(10)
        label = QLabel(tr(title), card)
        label.setStyleSheet("font-size: 15px; font-weight: 700;")
        box.addWidget(label)
        box.addWidget(hline(card))
        return card, box

    def _build_hotkeys_card(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Горячие клавиши")
        self._hotkey_full_button = self._hotkey_row(
            box,
            card,
            "Скриншот всего экрана",
            "Нажмите кнопку и нажмите нужную клавишу: скриншот всего экрана сразу копируется в буфер обмена",
            self._setting("slx_hotkey_full", DEFAULT_FULL_HOTKEY),
            lambda text: self._set_hotkey("slx_hotkey_full", text),
        )
        self._hotkey_bar_button = self._hotkey_row(
            box,
            card,
            "Панель SlX",
            "Нажмите кнопку и нажмите нужную клавишу: выделение области, инструменты и сохранение снимка без лишних окон",
            self._setting("slx_hotkey_bar", DEFAULT_BAR_HOTKEY),
            lambda text: self._set_hotkey("slx_hotkey_bar", text),
        )
        layout.addWidget(card)

    @staticmethod
    def _hotkey_row(
        box: QVBoxLayout,
        card: QWidget,
        title: str,
        tooltip: str,
        current: str,
        on_changed: Any,
    ) -> HotkeyCaptureButton:
        row = QWidget(card)
        row.setObjectName("Transparent")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 2, 0, 2)
        row_layout.setSpacing(14)
        label = QLabel(tr(title), row)
        label.setStyleSheet("font-weight: 600;")
        label.setWordWrap(True)
        row_layout.addWidget(label, 1)
        button = HotkeyCaptureButton(current, row)
        button.setMinimumWidth(220)
        button.setMaximumWidth(260)
        button.setToolTip(tr(tooltip))
        button.hotkeyCaptured.connect(on_changed)
        row_layout.addWidget(button, 0, Qt.AlignVCenter)
        box.addWidget(row)
        return button

    def _build_recent_card(self, layout: QVBoxLayout, parent: QWidget) -> None:
        card, box = self._make_card(parent, "Последние снимки")
        folder_row = QHBoxLayout()
        folder_row.setSpacing(10)
        self._recent_path_label = QLabel("", card)
        self._recent_path_label.setObjectName("Small")
        self._recent_path_label.setWordWrap(True)
        self._recent_path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        folder_row.addWidget(self._recent_path_label, 1)
        choose_folder = QPushButton(tr("Выбрать папку…"), card)
        choose_folder.setObjectName("Secondary")
        choose_folder.setCursor(Qt.PointingHandCursor)
        choose_folder.setToolTip(tr("Выбрать папку для сохранения снимков"))
        choose_folder.clicked.connect(self.choose_folder)
        folder_row.addWidget(choose_folder, 0, Qt.AlignTop)
        reset_folder = QPushButton(tr("По умолчанию"), card)
        reset_folder.setObjectName("Ghost")
        reset_folder.setCursor(Qt.PointingHandCursor)
        reset_folder.setToolTip(tr("Вернуть папку Документы\\SlX"))
        reset_folder.clicked.connect(self.reset_folder)
        folder_row.addWidget(reset_folder, 0, Qt.AlignTop)
        open_folder = QPushButton(tr("Открыть папку"), card)
        open_folder.setObjectName("Secondary")
        open_folder.setCursor(Qt.PointingHandCursor)
        open_folder.clicked.connect(self.open_folder)
        folder_row.addWidget(open_folder, 0, Qt.AlignTop)
        box.addLayout(folder_row)
        self._recent_empty = QLabel(tr("Снимков пока нет. Нажмите горячую клавишу скриншота — снимок появится здесь."), card)
        self._recent_empty.setObjectName("Small")
        self._recent_empty.setWordWrap(True)
        box.addWidget(self._recent_empty)
        self._thumbs_host = QWidget(card)
        self._thumbs_host.setObjectName("Transparent")
        self._thumbs_grid = QGridLayout(self._thumbs_host)
        self._thumbs_grid.setContentsMargins(0, 4, 0, 0)
        self._thumbs_grid.setHorizontalSpacing(12)
        self._thumbs_grid.setVerticalSpacing(12)
        box.addWidget(self._thumbs_host)
        layout.addWidget(card)

    # ---------- настройки ----------
    def _setting(self, key: str, default: str) -> str:
        try:
            value = self.config.settings().get(key)
        except Exception:
            value = None
        return str(default if value is None else value).strip()

    @property
    def draw_color(self) -> str:
        return self._draw_color

    def set_draw_color(self, color: str) -> None:
        self._draw_color = ColorPickerButton.normalize(color)
        if self._overlay is not None:
            self._overlay.set_color(self._draw_color)

    def _on_overlay_color(self, color: str) -> None:
        self._draw_color = ColorPickerButton.normalize(color)

    # ---------- папка сохранения ----------
    def _update_folder_label(self) -> None:
        try:
            path = slx_dir()
        except Exception:
            path = default_slx_dir()
        self._recent_path_label.setText(f"{tr('Папка')}: {path} · {tr('по месяцам')}")

    def choose_folder(self) -> None:
        try:
            start = str(slx_dir())
        except Exception:
            start = str(default_slx_dir())
        selected = QFileDialog.getExistingDirectory(self, tr("Выберите папку для снимков"), start)
        if not selected:
            return
        set_save_directory(selected)
        try:
            self.config.update_settings(slx_save_dir=str(selected))
        except Exception:
            pass
        self._update_folder_label()
        self.refresh_recent()
        self.notify.emit(f"SlX: {tr('Папка сохранения изменена')} — {selected}", "info")

    def reset_folder(self) -> None:
        default = default_slx_dir()
        set_save_directory("")
        try:
            self.config.update_settings(slx_save_dir="")
        except Exception:
            pass
        self._update_folder_label()
        self.refresh_recent()
        self.notify.emit(f"SlX: {tr('Папка сохранения')} — {default}", "info")

    def open_folder(self) -> None:
        try:
            folder = slx_dir()
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось открыть папку')}: {exc}", "warning")

    # ---------- горячие клавиши ----------
    def _set_hotkey(self, key: str, text: str) -> None:
        clean = str(text or "").strip()
        try:
            self.config.update_settings(**{key: clean})
        except Exception:
            pass
        self._register_hotkeys()
        slot = "full" if "full" in key else "bar"
        if clean:
            ok = self._hotkey_ok.get(slot, False)
            message = self._hotkey_messages.get(slot, "")
            self.notify.emit(f"SlX: {message}", "info" if ok else "warning")

    def _register_one(self, hotkey_obj: GlobalHotkey, value: str, callback: Any, ok_key: str) -> None:
        if not value:
            try:
                hotkey_obj.unregister()
            except Exception:
                pass
            self._hotkey_ok[ok_key] = False
            self._hotkey_messages[ok_key] = tr("Горячая клавиша не назначена")
            return
        ok, error = hotkey_obj.register(value, callback)
        self._hotkey_ok[ok_key] = bool(ok)
        if ok:
            self._hotkey_messages[ok_key] = f"{tr('Клавиша активна')}: {value}"
        else:
            self._hotkey_messages[ok_key] = f"{tr('Не удалось назначить клавишу')}: {error}"

    def _register_hotkeys(self) -> None:
        self._register_one(
            self._hotkey_full,
            self._setting("slx_hotkey_full", DEFAULT_FULL_HOTKEY),
            self._full_hotkey_fired.emit,
            "full",
        )
        self._register_one(
            self._hotkey_bar,
            self._setting("slx_hotkey_bar", DEFAULT_BAR_HOTKEY),
            self._bar_hotkey_fired.emit,
            "bar",
        )

    # ---------- снимки ----------
    def _copy_image(self, image: QImage) -> None:
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None and image is not None and not image.isNull():
                clipboard.setImage(image)
        except Exception:
            pass

    def screenshot_full_instant(self) -> None:
        """Горячая клавиша 1: снимок всего экрана сразу в буфер обмена и в папку SlX, без окон."""
        try:
            image = full_screen_copy()
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось сделать снимок экрана')}: {exc}", "warning")
            return
        self._copy_image(image)
        try:
            path = save_image(image, slx_dir())
        except Exception as exc:
            self.notify.emit(f"{tr('Снимок экрана скопирован в буфер обмена, но не сохранён')}: {exc}", "warning")
            self.refresh_recent()
            return
        self.notify.emit(f"{tr('Снимок экрана скопирован в буфер обмена и сохранён')}: {path.name}", "success")
        self.refresh_recent()

    def capture_full(self) -> None:
        self.screenshot_full_instant()

    def close_overlay(self) -> None:
        overlay = self._overlay
        self._overlay = None
        if overlay is not None:
            try:
                overlay.cancel()
            except Exception:
                pass

    def capture_region(self) -> None:
        app = QApplication.instance()
        if app is not None and app.activeModalWidget() is not None:
            self.notify.emit(tr("Сначала закройте открытое окно, затем повторите снимок"), "warning")
            return
        self.close_overlay()
        try:
            image, geometry = capture_virtual_screen()
        except Exception as exc:
            self.notify.emit(f"{tr('Не удалось сделать снимок экрана')}: {exc}", "warning")
            return
        overlay = SlxCaptureOverlay(image, geometry, initial_color=self._draw_color)
        overlay.finished.connect(self._on_overlay_finished)
        overlay.cancelled.connect(self._on_overlay_cancelled)
        overlay.color_changed.connect(self._on_overlay_color)
        self._overlay = overlay
        overlay.show_overlay()

    def _on_overlay_finished(self, image: Any) -> None:
        self._overlay = None
        if image is None or image.isNull():
            return
        self._copy_image(image)
        try:
            path = save_image(image, slx_dir())
        except Exception as exc:
            self.notify.emit(f"{tr('Снимок экрана скопирован в буфер обмена, но не сохранён')}: {exc}", "warning")
            self.refresh_recent()
            return
        self.notify.emit(f"{tr('Снимок экрана скопирован в буфер обмена и сохранён')}: {path.name}", "success")
        self.refresh_recent()

    def _on_overlay_cancelled(self) -> None:
        self._overlay = None

    def open_tool(self, tool: str) -> None:
        self.capture_region()
        overlay = self._overlay
        if overlay is not None and tool not in ("", "none"):
            overlay.select_full()
            overlay.set_tool(tool)

    def open_capture_bar(self) -> None:
        if self._overlay is not None:
            self.close_overlay()
            return
        self.capture_region()

    def refresh_recent(self) -> None:
        self._update_folder_label()
        while self._thumbs_grid.count():
            item = self._thumbs_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._thumbs.clear()
        files = list_recent_files(12)
        self._recent_empty.setVisible(not files)
        self._thumbs_host.setVisible(bool(files))
        if not files:
            return
        columns = 4
        for index, path in enumerate(files):
            tile = QToolButton(self._thumbs_host)
            tile.setObjectName("AppCardButton")
            tile.setProperty("_qss_dynamic", True)
            tile.setCursor(Qt.PointingHandCursor)
            tile.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            tile.setIconSize(QSize(THUMB_W, THUMB_H))
            tile.setFixedSize(THUMB_W + 22, THUMB_H + 42)
            tile.setToolTip(str(path))
            pixmap = QPixmap()
            img = QImage(str(path))
            if not img.isNull():
                pixmap = QPixmap.fromImage(img.scaled(THUMB_W, THUMB_H, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            if not pixmap.isNull():
                tile.setIcon(QIcon(pixmap))
            name = path.name
            if len(name) > 24:
                name = name[:10] + "…" + name[-11:]
            tile.setText(name)
            tile.clicked.connect(lambda _=False, p=str(path): self._open_recent(p))
            self._thumbs_grid.addWidget(tile, index // columns, index % columns)
            self._thumbs.append(tile)

    def _open_recent(self, file_path: str) -> None:
        path = Path(file_path)
        if not path.exists():
            self.refresh_recent()
            return
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception:
            pass

    # ---------- служебное ----------
    def reload_from_config(self) -> None:
        try:
            set_save_directory(self.config.settings().get("slx_save_dir") or "")
        except Exception:
            set_save_directory("")
        full = self._setting("slx_hotkey_full", DEFAULT_FULL_HOTKEY)
        bar = self._setting("slx_hotkey_bar", DEFAULT_BAR_HOTKEY)
        if self._hotkey_full_button.hotkey_text() != full:
            self._hotkey_full_button.set_hotkey(full)
        if self._hotkey_bar_button.hotkey_text() != bar:
            self._hotkey_bar_button.set_hotkey(bar)
        self._register_hotkeys()
        self.refresh_recent()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        return

    def shutdown(self) -> None:
        for hotkey in (self._hotkey_full, self._hotkey_bar):
            try:
                hotkey.unregister()
            except Exception:
                pass
        self.close_overlay()
