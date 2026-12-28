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
            self.assertRegex(first.parent.name, r"^\d{4}-\d{2}$")
            self.assertEqual(first.parent.parent, Path(folder))
            self.assertEqual(second.parent, first.parent)
            recent = slx.list_recent_files(10)
            self.assertEqual(len(recent), 2)
            self.assertIn(first, recent)
            self.assertTrue(all(p.suffix == ".png" for p in recent))
            self.assertFalse(hasattr(slx, "ScreenRecorder"))
            self.assertFalse(hasattr(slx, "FfmpegMp4Writer"))

    def test_recent_files_include_month_folders_and_legacy_root_files(self):
        from PySide6.QtGui import QColor, QImage

        from core import slx

        folder = tempfile.mkdtemp(prefix="slx-dir-", dir=tempfile.gettempdir())
        image = QImage(32, 24, QImage.Format_ARGB32)
        image.fill(QColor(90, 20, 40))
        with mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": folder}):
            saved = slx.save_image(image)
            legacy = Path(folder) / "SlX_legacy.png"
            image.save(str(legacy), "PNG")
            recent = slx.list_recent_files(10)
            self.assertIn(saved, recent)
            self.assertIn(legacy, recent)
            self.assertEqual(saved.parent.name, slx.month_folder_name())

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

    def test_toolbar_is_centered_on_primary_monitor(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QApplication

        from ui.slx_region import SlxCaptureOverlay

        class FakeScreen:
            def geometry(self):
                return QRect(0, 0, 800, 600)

        image = QImage(1600, 600, QImage.Format_ARGB32)
        image.fill(QColor(30, 40, 60))
        with mock.patch.object(QApplication, "primaryScreen", return_value=FakeScreen()):
            overlay = SlxCaptureOverlay(image, QRect(-800, 0, 1600, 600))
            self.addCleanup(overlay.cancel)
            self.assertEqual(overlay._primary_widget_rect(), QRect(800, 0, 800, 600))
            toolbar = overlay._toolbar
            center_x = toolbar.x() + toolbar.width() / 2
            self.assertGreaterEqual(toolbar.x(), 800)
            self.assertLessEqual(toolbar.x() + toolbar.width(), 1600)
            self.assertAlmostEqual(center_x, 1200, delta=2)
            self.assertLess(toolbar.y(), 50)

    def test_toolbar_icons_only_and_region_finishes_immediately(self):
        from PySide6.QtCore import QPoint, QPointF, QRect, QSize
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QPushButton

        from ui.slx_region import SlxCaptureOverlay

        image = QImage(300, 200, QImage.Format_ARGB32)
        image.fill(QColor(30, 40, 60))
        overlay = SlxCaptureOverlay(image, QRect(0, 0, 300, 200), initial_color="#00ff00")
        self.addCleanup(overlay.cancel)
        self.assertFalse(overlay._toolbar.isHidden())
        texts = [button.text() for button in overlay._toolbar.findChildren(QPushButton)]
        self.assertTrue(all(text == "" for text in texts), texts)
        self.assertNotIn("Готово", texts)
        for key, button in overlay._tool_buttons.items():
            self.assertFalse(button.icon().isNull(), key)
            self.assertTrue(button.toolTip(), key)
        self.assertFalse(overlay._undo_btn.icon().isNull())
        finished = []
        overlay.finished.connect(finished.append)
        overlay._drag_kind = "select"
        overlay._drag_start_widget = QPointF(10, 20)
        overlay._finish_drag(QPointF(overlay.mapToGlobal(QPoint(110, 100))))
        self.assertEqual(overlay._selection, QRect(10, 20, 100, 80))
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0].size(), QSize(100, 80))
        self.assertTrue(overlay._toolbar.isHidden())
        overlay2 = SlxCaptureOverlay(image, QRect(0, 0, 300, 200))
        self.addCleanup(overlay2.cancel)
        cancelled = []
        overlay2.cancelled.connect(lambda: cancelled.append(True))
        overlay2.cancel()
        self.assertEqual(cancelled, [True])

    def test_tools_draw_without_selection_on_full_canvas(self):
        from PySide6.QtCore import QPointF, QRect, QRectF, QSize
        from PySide6.QtGui import QColor, QImage

        from ui.slx_region import SlxCaptureOverlay

        image = QImage(300, 200, QImage.Format_ARGB32)
        image.fill(QColor(30, 40, 60))
        overlay = SlxCaptureOverlay(image, QRect(0, 0, 300, 200), initial_color="#00ff00")
        self.addCleanup(overlay.cancel)
        overlay.set_tool("pen")
        self.assertEqual(overlay.current_tool, "pen")
        self.assertEqual(overlay._selection, image.rect())
        self.assertTrue(overlay._full_canvas)
        self.assertEqual((overlay._result.width(), overlay._result.height()), (300, 200))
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
        self.assertEqual(finished[0].size(), QSize(300, 200))

    def test_region_button_preserves_drawn_arrow_when_selecting_zone(self):
        from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize
        from PySide6.QtGui import QColor, QImage

        from ui.slx_region import SlxCaptureOverlay

        image = QImage(300, 200, QImage.Format_ARGB32)
        image.fill(QColor(20, 30, 60))
        overlay = SlxCaptureOverlay(image, QRect(0, 0, 300, 200), initial_color="#00ff00")
        self.addCleanup(overlay.cancel)
        self.assertFalse(overlay._region_btn.icon().isNull())
        self.assertTrue(overlay._region_btn.toolTip())
        overlay.set_tool("arrow")
        self.assertTrue(overlay._full_canvas)
        overlay._drag_start_widget = QPointF(40, 50)
        overlay._drag_current_widget = QPointF(140, 50)
        overlay._apply_shape("arrow", QRectF(40, 50, 100, 1))
        arrow_before = overlay._result.pixelColor(90, 50)
        self.assertGreater(arrow_before.green(), arrow_before.blue())

        finished = []
        overlay.finished.connect(finished.append)
        overlay._region_btn.click()
        self.assertTrue(overlay._selection.isNull())
        self.assertIsNone(overlay._result)
        self.assertEqual(overlay.current_tool, "none")
        self.assertFalse(overlay._full_canvas)
        self.assertFalse(overlay._finished)
        baked = overlay._image.pixelColor(90, 50)
        self.assertGreater(baked.green(), baked.blue())

        overlay._drag_kind = "select"
        overlay._drag_start_widget = QPointF(30, 30)
        overlay._finish_drag(QPointF(overlay.mapToGlobal(QPoint(130, 90))))
        self.assertEqual(len(finished), 1)
        shot = finished[0]
        self.assertEqual(shot.size(), QSize(100, 60))
        arrow_after = shot.pixelColor(60, 20)
        self.assertGreater(arrow_after.green(), arrow_after.blue())

    def test_selection_overlay_has_thin_border_info_box_and_magnifier(self):
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtCore import QPoint, QPointF, QRect, Qt
        from PySide6.QtWidgets import QApplication

        from ui.slx_region import SlxCaptureOverlay

        app = QApplication.instance() or QApplication([])
        image = QImage(800, 600, QImage.Format_ARGB32)
        image.fill(QColor(30, 90, 170))
        painter = QPainter(image)
        painter.fillRect(220, 120, 160, 120, QColor(230, 60, 60))
        painter.end()
        overlay = SlxCaptureOverlay(image, QRect(11, 22, 800, 600))
        self.addCleanup(overlay.cancel)
        overlay.setGeometry(QRect(0, 0, 800, 600))
        overlay._cursor_widget = QPointF(300, 200)
        overlay._cursor_inside = True
        self.assertEqual(overlay._image_coords_text(QPoint(300, 200)), "X: 311  Y: 222")
        self.assertEqual(
            overlay._selection_info_text(QRect(10, 20, 100, 80)),
            "X: 21  Y: 42   Ш: 100  В: 80",
        )
        overlay._drag_kind = "select"
        overlay._drag_start_widget = QPointF(40, 40)
        overlay._drag_current_widget = QPointF(440, 340)
        pix = overlay.grab().toImage()
        self.assertGreater(pix.pixelColor(260, 160).red(), 200)
        self.assertLess(pix.pixelColor(10, 10).blue(), 150)
        bright_rows = [
            y
            for y in range(35, 46)
            if pix.pixelColor(100, y).lightness() > 210
        ]
        self.assertLessEqual(len(bright_rows), 2)
        overlay._cursor_inside = False
        without_loupe = overlay.grab().toImage()
        self.assertNotEqual(pix.pixelColor(300, 290), without_loupe.pixelColor(300, 290))
        app.processEvents()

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
        overlay._tool_buttons["pen"].click()
        QApplication.processEvents()
        self.assertEqual(overlay.current_tool, "pen")
        self.assertFalse(overlay._finished)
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
            self.assertEqual(len(list(Path(folder).rglob("SlX_*.png"))), 1)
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
            saved_files = list(Path(folder).rglob("SlX_*.png"))
            self.assertEqual(len(saved_files), 1)
            self.assertRegex(saved_files[0].parent.name, r"^\d{4}-\d{2}$")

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
            self.assertFalse(overlay._toolbar.isHidden())
            from PySide6.QtWidgets import QPushButton as _QPushButton

            texts = [button.text() for button in overlay._toolbar.findChildren(_QPushButton)]
            self.assertTrue(all(text == "" for text in texts), texts)
            self.assertFalse(any(button.icon().isNull() for button in overlay._tool_buttons.values()))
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
