"""Тесты новых настроек: разрешение экрана, прокрутка оверлеев, темы и фоны."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLOTAR_DATA_DIR", tempfile.mkdtemp(prefix="slotar-new-tests-"))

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


class FakeConfig:
    def __init__(self, **data):
        self.data = dict(data)

    def settings(self):
        return self.data

    def update_settings(self, **kwargs):
        self.data.update(kwargs)

    def set_setting(self, key, value):
        self.data[key] = value


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class DisplayControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _mock_display(self):
        displays = [
            {"device": r"\\.\DISPLAY1", "name": "Основной монитор", "primary": True, "current": {"width": 1280, "height": 960, "refresh": 144, "bpp": 32}},
            {"device": r"\\.\DISPLAY2", "name": "Второй монитор", "primary": False, "current": {"width": 1920, "height": 1080, "refresh": 60, "bpp": 32}},
        ]

        def current_mode(device=""):
            if str(device).endswith("DISPLAY2"):
                return {"width": 1920, "height": 1080, "refresh": 60, "bpp": 32}
            return {"width": 1280, "height": 960, "refresh": 144, "bpp": 32}

        def resolutions(device=""):
            if str(device).endswith("DISPLAY2"):
                return [(1280, 720), (1920, 1080)]
            return [(1024, 768), (1280, 960), (1920, 1080)]

        def refresh_rates(width, height, device=""):
            if int(width) == 1920 and int(height) == 1080:
                return [60, 120]
            if int(width) == 1280 and int(height) == 960:
                return [60, 120, 144]
            return [60]

        return displays, current_mode, resolutions, refresh_rates

    def test_panel_shows_actual_current_resolution_and_refresh_rate(self):
        from ui import display_controls as dc
        from ui.display_controls import DisplaySettingsPanel

        displays, current_mode, resolutions, rates = self._mock_display()
        cfg = FakeConfig()
        with mock.patch.object(dc.display_settings, "list_displays", return_value=displays), \
                mock.patch.object(dc.display_settings, "current_mode", side_effect=current_mode), \
                mock.patch.object(dc.display_settings, "resolutions", side_effect=resolutions), \
                mock.patch.object(dc.display_settings, "refresh_rates", side_effect=rates):
            panel = DisplaySettingsPanel(cfg)
            self.assertIn("1280×960", panel._current_label.text())
            self.assertIn("144", panel._current_label.text())
            self.assertIn("сейчас", panel._res_combo.currentText())
            self.assertIn("1280 × 960", panel._res_combo.currentText())
            self.assertEqual(panel._rate_combo.currentData(), 144)
            self.assertIn("сейчас", panel._rate_combo.currentText())
            monitors = [panel._monitor_combo.itemText(i) for i in range(panel._monitor_combo.count())]
            self.assertTrue(any("1280×960" in item and "144 Гц" in item and "Основной монитор" in item for item in monitors))
            self.assertTrue(any("1920×1080" in item and "60 Гц" in item and "Второй монитор" in item for item in monitors))
            # Переключаем монитор — показывается его фактическое разрешение 1920×1080
            panel._monitor_combo.setCurrentIndex(panel._monitor_combo.findData(r"\\.\DISPLAY2"))
            self.app.processEvents()
            self.assertIn("1920×1080", panel._current_label.text())
            self.assertIn("60", panel._current_label.text())
            self.assertEqual(panel._res_combo.currentData(), (1920, 1080))

    def test_custom_resolution_and_apply(self):
        from ui import display_controls as dc
        from ui.display_controls import DisplaySettingsPanel

        displays, current_mode, resolutions, rates = self._mock_display()
        cfg = FakeConfig()
        applied = []
        with mock.patch.object(dc.display_settings, "list_displays", return_value=displays), \
                mock.patch.object(dc.display_settings, "current_mode", side_effect=current_mode), \
                mock.patch.object(dc.display_settings, "resolutions", side_effect=resolutions), \
                mock.patch.object(dc.display_settings, "refresh_rates", side_effect=rates), \
                mock.patch.object(dc.display_settings, "apply_mode", return_value=(True, "1600×900, 75 Гц")) as apply_mock:
            panel = DisplaySettingsPanel(cfg)
            panel.applied.connect(applied.append)
            custom_index = panel._res_combo.findData(None)
            panel._res_combo.setCurrentIndex(custom_index)
            self.app.processEvents()
            self.assertFalse(panel._custom_widget.isHidden())
            self.assertTrue(panel._rate_row.isHidden())
            panel._custom_w_spin.setValue(1600)
            panel._custom_h_spin.setValue(900)
            panel._custom_hz_spin.setValue(75)
            panel.apply_selected()
            apply_mock.assert_called_once()
            args = apply_mock.call_args[0]
            self.assertEqual(args[:3], (1600, 900, 75))
            self.assertEqual(cfg.data["display_custom_width"], 1600)
            self.assertEqual(cfg.data["display_custom_height"], 900)
            self.assertEqual(cfg.data["display_custom_refresh"], 75)
            self.assertEqual(len(applied), 1)

    def test_known_resolution_apply_and_error(self):
        from ui import display_controls as dc
        from ui.display_controls import DisplaySettingsPanel

        displays, current_mode, resolutions, rates = self._mock_display()
        cfg = FakeConfig()
        messages = []
        with mock.patch.object(dc.display_settings, "list_displays", return_value=displays), \
                mock.patch.object(dc.display_settings, "current_mode", side_effect=current_mode), \
                mock.patch.object(dc.display_settings, "resolutions", side_effect=resolutions), \
                mock.patch.object(dc.display_settings, "refresh_rates", side_effect=rates), \
                mock.patch.object(dc.display_settings, "apply_mode", return_value=(False, "Режим не поддерживается")) as apply_mock:
            panel = DisplaySettingsPanel(cfg)
            panel.notify.connect(lambda text, tone: messages.append((text, tone)))
            idx = panel._res_combo.findData((1920, 1080))
            panel._res_combo.setCurrentIndex(idx)
            self.app.processEvents()
            rate_idx = panel._rate_combo.findData(120)
            panel._rate_combo.setCurrentIndex(rate_idx)
            panel.apply_selected()
            apply_mock.assert_called_once()
            self.assertTrue(messages)
            self.assertIn("Режим не поддерживается", messages[-1][0])
            self.assertEqual(messages[-1][1], "warning")


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class ScrollOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_section_picker_scrolls_on_small_height(self):
        from PySide6.QtWidgets import QWidget

        from ui.section_picker import SectionPickerOverlay

        parent = QWidget()
        parent.resize(1024, 600)
        parent.show()
        self.app.processEvents()
        picker = SectionPickerOverlay(parent)
        picker.open_overlay({})
        self.app.processEvents()
        self.assertGreater(picker._scroll.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(picker._panel.height(), 600)
        picker.close_overlay()
        parent.hide()

    def test_quick_settings_scrolls_and_shows_display(self):
        from PySide6.QtWidgets import QWidget

        from ui import display_controls as dc
        from ui.quick_settings import QuickSettingsOverlay

        displays = [{"device": r"\\.\DISPLAY1", "name": "Монитор", "primary": True, "current": {"width": 1280, "height": 960, "refresh": 144, "bpp": 32}}]
        cfg = FakeConfig(theme="graphite", animation_enabled=False)
        parent = QWidget()
        parent.resize(1024, 620)
        parent.show()
        self.app.processEvents()
        with mock.patch.object(dc.display_settings, "list_displays", return_value=displays), \
                mock.patch.object(dc.display_settings, "current_mode", return_value={"width": 1280, "height": 960, "refresh": 144, "bpp": 32}), \
                mock.patch.object(dc.display_settings, "resolutions", return_value=[(1280, 960), (1920, 1080)]), \
                mock.patch.object(dc.display_settings, "refresh_rates", return_value=[60, 144]):
            overlay = QuickSettingsOverlay(cfg, "graphite", parent)
            overlay.open_overlay("graphite")
            self.app.processEvents()
            self.assertIn("1280×960", overlay._display_panel._current_label.text())
            self.assertGreater(overlay._scroll.verticalScrollBar().maximum(), 0)
            self.assertLessEqual(overlay._panel.height(), 620)
            overlay.close_overlay()
        parent.hide()


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class ThemesAndBackgroundsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        from core import themes as theme_lib

        theme_lib.restore_builtin_themes()

    def test_hide_and_restore_builtin_themes(self):
        from core import themes as theme_lib

        theme_lib.restore_builtin_themes()
        before = {t["id"] for t in theme_lib.all_themes()}
        self.assertIn("graphite", before)
        self.assertTrue(theme_lib.hide_builtin_theme("graphite"))
        after = {t["id"] for t in theme_lib.all_themes()}
        self.assertNotIn("graphite", after)
        self.assertIn("graphite", theme_lib.hidden_builtins())
        theme_lib.set_hidden_builtins(["graphite", "unknown-theme"])
        self.assertEqual(theme_lib.hidden_builtins(), ["graphite"])
        theme_lib.restore_builtin_themes()
        restored = {t["id"] for t in theme_lib.all_themes()}
        self.assertIn("graphite", restored)

    def test_themes_page_hides_builtin_theme_and_emits_signal(self):
        import ui.pages.themes_page as themes_page_module
        from core import themes as theme_lib
        from ui.pages.themes_page import ThemesPage

        theme_lib.restore_builtin_themes()
        page = ThemesPage("graphite")
        self.addCleanup(page.deleteLater)
        page._select("graphite")
        changed = []
        page.themes_changed.connect(lambda: changed.append(True))
        with mock.patch.object(themes_page_module, "confirm", return_value=True):
            page._delete_selected()
        self.assertEqual(changed, [True])
        self.assertIn("graphite", theme_lib.hidden_builtins())
        self.assertNotIn("graphite", page._cards)
        self.assertFalse(page._restore_builtins_btn.isHidden())
        page._restore_builtin_themes()
        self.assertIn("graphite", page._cards)
        self.assertEqual(len(changed), 2)

    def test_backgrounds_include_new_presets_and_speed(self):
        from PySide6.QtGui import QColor, QImage, QPainter

        from ui.effects import BACKGROUND_PRESETS, AnimatedBackground

        self.assertGreaterEqual(len(BACKGROUND_PRESETS), 34)
        ids = {pid for pid, _ in BACKGROUND_PRESETS}
        for expected in ("petals", "embers", "ribbons", "hexagons", "spiral", "rays", "mosaic", "topography", "blobs", "meteor_shower"):
            self.assertIn(expected, ids)
        bg = AnimatedBackground()
        self.addCleanup(bg.deleteLater)
        for pid in ("petals", "embers", "ribbons", "hexagons", "spiral", "rays", "mosaic", "topography", "blobs", "meteor_shower"):
            bg.apply_settings(True, pid, 60, 150)
            self.assertAlmostEqual(bg._speed, 1.5)
            image = QImage(420, 260, QImage.Format_ARGB32)
            image.fill(QColor(18, 20, 28))
            painter = QPainter(image)
            draw = getattr(bg, f"_draw_{pid}")
            draw(painter, 420, 260, 1.7)
            painter.end()
        bg.apply_settings(True, "static", 60, 100)
        self.assertEqual(bg._speed, 1.0)

    def test_confirm_overlay_inside_slotar_window(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QWidget

        from ui import widgets

        host = QWidget()
        host.resize(900, 650)
        host.show()
        self.app.processEvents()
        overlay = widgets.ConfirmOverlay(host, "Убрать встроенную тему?", "Тема будет убрана из списка.", confirm_text="Убрать", danger=True)
        overlay.show_overlay()
        self.app.processEvents()
        self.assertFalse(overlay.isWindow())
        self.assertEqual(overlay.parentWidget(), host)
        results = []
        overlay.closed_overlay.connect(results.append)
        overlay._ok_btn.click()
        self.assertEqual(results, [True])

        overlay2 = widgets.ConfirmOverlay(host, "Убрать встроенную тему?", "Тема будет убрана из списка.", confirm_text="Убрать", danger=True)
        overlay2.show_overlay()
        self.app.processEvents()
        results2 = []
        overlay2.closed_overlay.connect(results2.append)
        overlay2._cancel_btn.click()
        self.assertEqual(results2, [False])

    def test_tagline_and_fullscreen_primary_only(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QWidget

        from core import slx
        from core.version import APP_TAGLINE

        self.assertEqual(APP_TAGLINE, "Полезный инструмент для повседневного пользования.")

        class FakeScreen:
            def geometry(self):
                return QRect(0, 0, 1920, 1080)

            def grabWindow(self, _wid=0):
                pixmap = QPixmap(1920, 1080)
                pixmap.fill()
                return pixmap

        fake_app = SimpleNamespace(primaryScreen=lambda: FakeScreen(), screens=lambda: [FakeScreen(), FakeScreen()])
        with mock.patch.object(slx.QGuiApplication, "instance", return_value=fake_app):
            image = slx.full_screen_copy()
        self.assertEqual((image.width(), image.height()), (1920, 1080))


if __name__ == "__main__":
    unittest.main()
