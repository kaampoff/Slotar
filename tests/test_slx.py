"""Тесты SlX (скриншоты, оверлей выделения) и локализации интерфейса."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLOTAR_DATA_DIR", tempfile.mkdtemp(prefix="slotar-slx-tests-"))

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in os.sys.path:
    os.sys.path.insert(0, str(SRC))
if str(ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtWidgets import QApplication
except Exception:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


class I18nTests(unittest.TestCase):
    def test_english_translation_and_fallback(self):
        from core import i18n

        old = i18n.get_language()
        try:
            i18n.set_language("ru")
            self.assertEqual(i18n.tr("Настройки"), "Настройки")
            i18n.set_language("en")
            self.assertEqual(i18n.tr("Настройки"), "Settings")
            self.assertEqual(i18n.tr("← Главная"), "← Home")
            self.assertEqual(i18n.tr("Совсем незнакомая строка"), "Совсем незнакомая строка")
        finally:
            i18n.set_language(old)

    def test_runtime_widget_translation(self):
        if QApplication is None:
            self.skipTest("PySide6 недоступен")
        from PySide6.QtWidgets import QLabel, QPushButton

        from core import i18n

        app = QApplication.instance() or QApplication([])
        old = i18n.get_language()
        old_installed = i18n._INSTALLED
        try:
            i18n.set_language("en")
            i18n.install_ui_translator()
            label = QLabel("Настройки")
            button = QPushButton("Закрыть")
            self.assertEqual(label.text(), "Settings")
            self.assertEqual(button.text(), "Close")
        finally:
            i18n.set_language(old)
            if not old_installed:
                i18n._INSTALLED = old_installed
            try:
                app.processEvents()
            except Exception:
                pass


class SlxCoreTests(unittest.TestCase):
    def test_save_image_and_recent_list(self):
        from PySide6.QtGui import QColor, QImage

        from core import slx

        folder = tempfile.mkdtemp(prefix="slx-dir-", dir=tempfile.gettempdir())
        image = QImage(64, 40, QImage.Format_ARGB32)
        image.fill(QColor(10, 20, 30))
        with mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": folder}):
            first = slx.save_image(image)
            second = slx.save_image(image)
            self.assertTrue(first.exists() and second.exists())
            self.assertNotEqual(first.name, second.name)
            recent = slx.list_recent_files(10)
            self.assertEqual(len(recent), 2)
            self.assertIn(first, recent)
            self.assertTrue(all(p.suffix == ".png" for p in recent))
            self.assertFalse(hasattr(slx, "ScreenRecorder"))
            self.assertFalse(hasattr(slx, "FfmpegMp4Writer"))

    def test_blur_and_pixelate_change_only_selected_region(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor, QImage, QPainter

        from core.slx import blur_region, pixelate_region

        image = QImage(120, 80, QImage.Format_ARGB32)
        image.fill(QColor(40, 40, 40))
        painter = QPainter(image)
        for x in range(0, 120, 4):
            painter.setPen(QColor(255, 255, 255) if (x // 4) % 2 else QColor(0, 0, 0))
            painter.drawLine(x, 0, x, 80)
        painter.end()
        rect = QRect(20, 20, 60, 40)
        blurred = blur_region(image, rect)
        self.assertNotEqual(blurred.pixelColor(20, 20), QColor(40, 40, 40))
        self.assertEqual(blurred.pixelColor(2, 2), image.pixelColor(2, 2))
        pixelated = pixelate_region(image, rect, block=10)
        self.assertEqual(pixelated.pixelColor(21, 21), pixelated.pixelColor(25, 25))


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class SlxUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_capture_overlay_selects_edits_with_pen_and_finishes(self):
        from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize
        from PySide6.QtGui import QColor, QImage

        from ui.slx_region import SlxCaptureOverlay

        image = QImage(300, 200, QImage.Format_ARGB32)
        image.fill(QColor(30, 40, 60))
        overlay = SlxCaptureOverlay(image, QRect(0, 0, 300, 200), initial_color="#00ff00")
        self.addCleanup(overlay.cancel)
        self.assertTrue(overlay._toolbar.isHidden())
        overlay._drag_kind = "select"
        overlay._drag_start_widget = QPointF(10, 20)
        overlay._finish_drag(QPointF(overlay.mapToGlobal(QPoint(110, 100))))
        self.assertEqual(overlay._selection, QRect(10, 20, 100, 80))
        self.assertEqual((overlay._result.width(), overlay._result.height()), (100, 80))
        self.assertFalse(overlay._toolbar.isHidden())
        overlay.set_tool("pen")
        self.assertEqual(overlay.current_tool, "pen")
        before = overlay._result.copy()
        overlay._apply_pen([QPointF(20, 30), QPointF(60, 30), QPointF(80, 50)])
        self.assertNotEqual(overlay._result, before)
        changed = overlay._result.pixelColor(30, 10)
        self.assertGreater(changed.green(), changed.red())
        overlay.undo()
        self.assertEqual(overlay._result, before)
        overlay.set_tool("pixelate")
        overlay._apply_shape("pixelate", QRectF(20, 30, 30, 20))
        self.assertNotEqual(overlay._result, before)
        finished = []
        overlay.finished.connect(finished.append)
        overlay.finish()
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0].size(), QSize(100, 80))
        overlay2 = SlxCaptureOverlay(image, QRect(0, 0, 300, 200))
        self.addCleanup(overlay2.cancel)
        cancelled = []
        overlay2.cancelled.connect(lambda: cancelled.append(True))
        overlay2.cancel()
        self.assertEqual(cancelled, [True])

    def test_pen_draws_with_mouse_and_escape_cancels(self):
        from PySide6.QtCore import QPoint, QPointF, QRect, Qt
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtTest import QTest

        from ui.slx_region import SlxCaptureOverlay

        image = QImage(400, 300, QImage.Format_ARGB32)
        image.fill(QColor(20, 20, 20))
        overlay = SlxCaptureOverlay(image, QRect(0, 0, 400, 300), initial_color="#00ff00")
        self.addCleanup(overlay.cancel)
        overlay.show()
        QApplication.processEvents()
        overlay._drag_kind = "select"
        overlay._drag_start_widget = QPointF(20, 20)
        overlay._finish_drag(QPointF(overlay.mapToGlobal(QPoint(320, 220))))
        overlay._tool_buttons["pen"].click()
        QApplication.processEvents()
        QTest.mousePress(overlay, Qt.LeftButton, pos=QPoint(60, 60))
        for x in range(70, 180, 10):
            QTest.mouseMove(overlay, QPoint(x, 60 + (x % 3) * 5))
        QTest.mouseRelease(overlay, Qt.LeftButton, pos=QPoint(180, 62))
        QApplication.processEvents()
        self.assertEqual(len(overlay._undo), 1)
        green = 0
        for y in range(overlay._result.height()):
            for x in range(overlay._result.width()):
                color = overlay._result.pixelColor(x, y)
                if color.green() > 100 and color.red() < 100:
                    green += 1
        self.assertGreater(green, 50)
        cancelled = []
        overlay.cancelled.connect(lambda: cancelled.append(True))
        QTest.keyClick(overlay, Qt.Key_Escape)
        QApplication.processEvents()
        self.assertEqual(cancelled, [True])

    def test_slx_page_hotkeys_folder_and_region_capture(self):
        from PySide6.QtCore import QPoint, QPointF, QRect
        from PySide6.QtGui import QImage

        import ui.pages.slx_page as slx_page_module
        from ui.pages.slx_page import SlxPage

        class FakeHotkey:
            instances = []

            def __init__(self):
                self.registered = None
                self.unregistered = 0
                FakeHotkey.instances.append(self)

            def register(self, hotkey, callback):
                self.registered = hotkey
                return True, ""

            def unregister(self):
                self.unregistered += 1

        class FakeConfig:
            def __init__(self, **data):
                self.data = {
                    "slx_hotkey_full": "Ctrl+Shift+S",
                    "slx_hotkey_bar": "Ctrl+Shift+X",
                }
                self.data.update(data)

            def settings(self):
                return self.data

            def update_settings(self, **kwargs):
                self.data.update(kwargs)

        folder = tempfile.mkdtemp(prefix="slx-page-", dir=tempfile.gettempdir())
        config = FakeConfig()
        with mock.patch.object(slx_page_module, "GlobalHotkey", FakeHotkey), \
                mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": folder}):
            page = SlxPage(config)
            self.addCleanup(page.shutdown)
            registered = [item.registered for item in FakeHotkey.instances]
            self.assertEqual(registered[:2], ["Ctrl+Shift+S", "Ctrl+Shift+X"])
            self.assertEqual(page._hotkey_full_button.hotkey_text(), "Ctrl+Shift+S")
            self.assertEqual(page._hotkey_bar_button.hotkey_text(), "Ctrl+Shift+X")
            self.assertFalse(hasattr(page, "_hotkey_record_button"))
            self.assertFalse(hasattr(page, "_recorder"))
            self.assertFalse(hasattr(page, "_bar"))
            frame = QImage(200, 150, QImage.Format_ARGB32)
            frame.fill(0)
            with mock.patch.object(slx_page_module, "capture_virtual_screen", return_value=(frame, QRect(0, 0, 200, 150))):
                page.capture_region()
            overlay = page._overlay
            self.assertIsNotNone(overlay)
            overlay._drag_kind = "select"
            overlay._drag_start_widget = QPointF(20, 20)
            overlay._finish_drag(QPointF(overlay.mapToGlobal(QPoint(100, 80))))
            self.assertEqual((overlay._selection.width(), overlay._selection.height()), (80, 60))
            overlay.finish()
            self.assertIsNone(page._overlay)
            clipboard_image = QApplication.clipboard().image()
            self.assertEqual((clipboard_image.width(), clipboard_image.height()), (80, 60))
            self.assertEqual(len(list(Path(folder).glob("SlX_*.png"))), 1)
            chosen = tempfile.mkdtemp(prefix="slx-save-dir-", dir=tempfile.gettempdir())
            with mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": ""}), \
                    mock.patch.object(slx_page_module.QFileDialog, "getExistingDirectory", return_value=chosen):
                page.choose_folder()
            self.assertEqual(config.data["slx_save_dir"], chosen)
            self.assertIn(chosen, page._recent_path_label.text())
            with mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": ""}):
                page.reset_folder()
            self.assertEqual(config.data["slx_save_dir"], "")
            page._hotkey_full_button.hotkeyCaptured.emit("Ctrl+Alt+X")
            self.assertEqual(config.data["slx_hotkey_full"], "Ctrl+Alt+X")
            self.assertEqual(FakeHotkey.instances[-2].registered, "Ctrl+Alt+X")
            page._hotkey_bar_button.hotkeyCaptured.emit("Ctrl+Alt+B")
            self.assertEqual(config.data["slx_hotkey_bar"], "Ctrl+Alt+B")
            self.assertEqual(FakeHotkey.instances[-1].registered, "Ctrl+Alt+B")

    def test_full_hotkey_copies_to_clipboard_and_saves_without_editor(self):
        from PySide6.QtGui import QColor, QImage

        import ui.pages.slx_page as slx_page_module
        from ui.pages.slx_page import SlxPage

        class FakeHotkey:
            def register(self, hotkey, callback):
                return True, ""

            def unregister(self):
                return None

        class FakeConfig:
            def __init__(self):
                self.data = {"slx_hotkey_full": "", "slx_hotkey_bar": ""}

            def settings(self):
                return self.data

            def update_settings(self, **kwargs):
                self.data.update(kwargs)

        folder = tempfile.mkdtemp(prefix="slx-page-full-", dir=tempfile.gettempdir())
        frame = QImage(160, 100, QImage.Format_ARGB32)
        frame.fill(QColor(80, 30, 120))
        with mock.patch.object(slx_page_module, "GlobalHotkey", FakeHotkey), \
                mock.patch.object(slx_page_module, "full_screen_copy", return_value=frame), \
                mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": folder}):
            page = SlxPage(FakeConfig())
            self.addCleanup(page.shutdown)
            page.screenshot_full_instant()
            clipboard_image = QApplication.clipboard().image()
            self.assertFalse(clipboard_image.isNull())
            self.assertEqual((clipboard_image.width(), clipboard_image.height()), (160, 100))
            saved_files = list(Path(folder).glob("SlX_*.png"))
            self.assertEqual(len(saved_files), 1)

    def test_capture_region_does_not_start_over_modal_dialog(self):
        import ui.pages.slx_page as slx_page_module
        from ui.pages.slx_page import SlxPage

        class FakeHotkey:
            def register(self, hotkey, callback):
                return True, ""

            def unregister(self):
                return None

        class FakeConfig:
            def __init__(self):
                self.data = {"slx_hotkey_full": "", "slx_hotkey_bar": ""}

            def settings(self):
                return self.data

            def update_settings(self, **kwargs):
                self.data.update(kwargs)

        folder = tempfile.mkdtemp(prefix="slx-modal-", dir=tempfile.gettempdir())
        with mock.patch.object(slx_page_module, "GlobalHotkey", FakeHotkey), \
                mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": folder}):
            page = SlxPage(FakeConfig())
            self.addCleanup(page.shutdown)
            messages = []
            page.notify.connect(lambda text, tone: messages.append((text, tone)))
            with mock.patch.object(QApplication, "activeModalWidget", return_value=object()), \
                    mock.patch.object(slx_page_module, "capture_virtual_screen") as capture_mock:
                page.capture_region()
            self.assertIsNone(page._overlay)
            capture_mock.assert_not_called()
            self.assertTrue(messages)
            self.assertEqual(messages[-1][1], "warning")

    def test_panel_hotkey_opens_sharex_overlay_with_tools(self):
        from PySide6.QtCore import QPoint, QPointF, QRect
        from PySide6.QtGui import QImage

        import ui.pages.slx_page as slx_page_module
        from ui.pages.slx_page import SlxPage
        from ui.slx_region import SlxCaptureOverlay

        class FakeHotkey:
            def register(self, hotkey, callback):
                return True, ""

            def unregister(self):
                return None

        class FakeConfig:
            def __init__(self):
                self.data = {"slx_hotkey_full": "", "slx_hotkey_bar": ""}

            def settings(self):
                return self.data

            def update_settings(self, **kwargs):
                self.data.update(kwargs)

        folder = tempfile.mkdtemp(prefix="slx-page-bar-", dir=tempfile.gettempdir())
        frame = QImage(200, 120, QImage.Format_ARGB32)
        frame.fill(0)
        with mock.patch.object(slx_page_module, "GlobalHotkey", FakeHotkey), \
                mock.patch.object(slx_page_module, "capture_virtual_screen", return_value=(frame, QRect(0, 0, 200, 120))), \
                mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": folder}):
            page = SlxPage(FakeConfig())
            self.addCleanup(page.shutdown)
            page.open_capture_bar()
            overlay = page._overlay
            self.assertIsInstance(overlay, SlxCaptureOverlay)
            self.assertTrue(overlay._toolbar.isHidden())
            overlay._drag_kind = "select"
            overlay._drag_start_widget = QPointF(10, 10)
            overlay._finish_drag(QPointF(overlay.mapToGlobal(QPoint(120, 90))))
            self.assertFalse(overlay._toolbar.isHidden())
            texts = [button.text() for button in overlay._tool_buttons.values()]
            for expected in ("Размытие", "Пиксели", "Текст", "Смайлик", "Круг", "Стрелка", "Ручка"):
                self.assertTrue(any(text.startswith(expected) for text in texts), (expected, texts))
            overlay._tool_buttons["pen"].click()
            self.assertEqual(overlay.current_tool, "pen")
            page.set_draw_color("#00bcd4")
            self.assertEqual(overlay.current_color, "#00bcd4")
            page.open_capture_bar()
            self.assertIsNone(page._overlay)

    def test_applications_page_cards_request_separate_tool_tabs(self):
        from ui.pages.applications_page import ApplicationsPage

        page = ApplicationsPage()
        keys = [getattr(card, "key", None) or getattr(card, "_key", None) for card in page._cards]
        self.assertEqual(keys, ["autoclicker", "soundpad", "slx"])
        requested = []
        page.tool_requested.connect(requested.append)
        page.show_autoclicker()
        page.show_soundpad()
        page.show_slx()
        self.assertEqual(requested, ["autoclicker", "soundpad", "slx"])


if __name__ == "__main__":
    unittest.main()
