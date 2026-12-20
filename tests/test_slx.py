"""Тесты SlX (скриншоты, редактор, запись) и локализации интерфейса."""
from __future__ import annotations

import os
import struct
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

    def test_english_formats_units_for_monitoring(self):
        from core import i18n
        from core.monitor import format_bytes, format_speed
        from core.processes import format_uptime

        old = i18n.get_language()
        try:
            i18n.set_language("en")
            self.assertIn("KB", format_bytes(4096))
            self.assertTrue(format_speed(1024).endswith("/s"))
            self.assertEqual(format_uptime(90061, compact=True), "1d 1h")
            self.assertEqual(i18n.tr(f"Используется {format_bytes(1024 ** 3)} из {format_bytes(2 * 1024 ** 3)} (50%)"), "Used 1.0 GB of 2.0 GB (50%)")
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
        # вне области не меняется
        self.assertEqual(blurred.pixelColor(2, 2), image.pixelColor(2, 2))
        pixelated = pixelate_region(image, rect, block=10)
        self.assertEqual(pixelated.pixelColor(21, 21), pixelated.pixelColor(25, 25))

    def test_mjpeg_avi_writer_creates_valid_container(self):
        from PySide6.QtGui import QColor, QImage

        from core.slx import MjpegAviWriter

        folder = Path(tempfile.mkdtemp(prefix="slx-avi-", dir=tempfile.gettempdir()))
        target = folder / "rec.avi"
        writer = MjpegAviWriter(target, 160, 120, 10)
        writer.open()
        for index in range(3):
            frame = QImage(160, 120, QImage.Format_RGB32)
            frame.fill(QColor(20 * index, 80, 160))
            writer.add_frame(frame)
        writer.close()
        data = target.read_bytes()
        self.assertTrue(data.startswith(b"RIFF"))
        self.assertEqual(data[8:12], b"AVI ")
        self.assertIn(b"MJPG", data)
        self.assertIn(b"movi", data)
        self.assertIn(b"idx1", data)
        self.assertEqual(struct.unpack_from("<I", data, 4)[0], len(data) - 8)
        idx_pos = data.find(b"idx1")
        self.assertEqual(struct.unpack_from("<I", data, idx_pos + 4)[0], 3 * 16)


class SlxMp4Tests(unittest.TestCase):
    def test_ffmpeg_mp4_writer_creates_playable_mp4(self):
        import subprocess

        from PySide6.QtGui import QColor, QImage

        from core import slx

        ffmpeg = slx.ffmpeg_executable()
        if ffmpeg is None:
            self.skipTest("ffmpeg не найден")
        folder = Path(tempfile.mkdtemp(prefix="slx-mp4-", dir=tempfile.gettempdir()))
        target = folder / "rec.mp4"
        writer = slx.FfmpegMp4Writer(target, 160, 120, 10, ffmpeg=ffmpeg)
        writer.open()
        for index in range(4):
            frame = QImage(160, 120, QImage.Format_ARGB32)
            frame.fill(QColor(20 * index, 80, 160))
            writer.add_frame(frame)
        out = writer.close()
        self.assertEqual(out, target)
        self.assertTrue(target.exists())
        self.assertGreater(target.stat().st_size, 200)
        data = target.read_bytes()
        self.assertIn(b"ftyp", data[:32])
        self.assertIn(b"moov", data)
        probe = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-i", str(target), "-frames:v", "1", "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)

    def test_screen_recorder_saves_mp4_when_ffmpeg_available(self):
        from PySide6.QtGui import QColor, QImage

        from core import slx

        if slx.ffmpeg_executable() is None:
            self.skipTest("ffmpeg не найден")
        folder = Path(tempfile.mkdtemp(prefix="slx-rec-", dir=tempfile.gettempdir()))
        recorder = slx.ScreenRecorder(fps=10, audio=False)
        target = recorder.start(directory=folder)
        self.assertEqual(target.suffix, ".mp4")
        frame = QImage(recorder._writer.width, recorder._writer.height, QImage.Format_ARGB32)
        frame.fill(QColor(40, 60, 90))
        recorder._writer.add_frame(frame)
        recorder._writer.add_frame(frame)
        recorder._frames = 2
        out = recorder.stop()
        self.assertIsNotNone(out)
        self.assertTrue(out.exists())
        self.assertEqual(out.suffix, ".mp4")
        self.assertGreater(out.stat().st_size, 100)

    def test_audio_mix_and_mux_into_mp4(self):
        import subprocess

        import numpy as np

        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor, QImage

        from core import slx

        ffmpeg = slx.ffmpeg_executable()
        if ffmpeg is None:
            self.skipTest("ffmpeg не найден")
        folder = Path(tempfile.mkdtemp(prefix="slx-audio-", dir=tempfile.gettempdir()))
        system_pcm = folder / "system.pcm"
        mic_pcm = folder / "mic.pcm"
        frames = 48000
        system_data = np.full(frames * 2, 1000, dtype=np.int16)
        mic_data = np.full(frames * 2, -300, dtype=np.int16)
        system_pcm.write_bytes(system_data.tobytes())
        mic_pcm.write_bytes(mic_data.tobytes())
        wav = folder / "mix.wav"
        self.assertTrue(slx._mix_pcm_tracks([system_pcm, mic_pcm], wav))
        self.assertTrue(wav.exists())
        video = folder / "video.mp4"
        writer = slx.FfmpegMp4Writer(video, 160, 120, 10, ffmpeg=ffmpeg)
        writer.open()
        for index in range(3):
            frame = QImage(160, 120, QImage.Format_ARGB32)
            frame.fill(QColor(20 * index, 80, 160))
            writer.add_frame(frame)
        writer.close()
        output = folder / "final.mp4"
        self.assertTrue(slx.mux_audio_into_video(video, wav, output))
        self.assertTrue(output.exists() and output.stat().st_size > 200)
        probe = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-i", str(output)],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertIn("Audio:", probe.stderr)
        self.assertIn("aac", probe.stderr.lower())

    def test_ffmpeg_archive_helpers(self):
        import build

        folder = Path(tempfile.mkdtemp(prefix="slx-build-", dir=tempfile.gettempdir()))
        bad = folder / "bad.zip"
        bad.write_bytes(b"not a zip")
        self.assertFalse(build._ffmpeg_archive_ok(bad))
        good = folder / "good.zip"
        import zipfile

        with zipfile.ZipFile(good, "w") as zipped:
            zipped.writestr("ffmpeg-7.0/bin/ffmpeg.exe", b"MZ" + b"\x00" * 32)
        self.assertTrue(build._ffmpeg_archive_ok(good))
        self.assertFalse(build._ffmpeg_ready(folder))


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class SlxUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_editor_blur_pixelate_emoji_place_undo_and_save(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtGui import QColor, QImage, QPainter

        from core import slx
        from ui.slx_editor import SlxEditor

        folder = tempfile.mkdtemp(prefix="slx-editor-", dir=tempfile.gettempdir())
        config = SimpleNamespace(settings=lambda: {})
        image = QImage(400, 300, QImage.Format_ARGB32)
        image.fill(QColor(30, 40, 60))
        painter = QPainter(image)
        painter.fillRect(40, 40, 200, 80, QColor(200, 30, 30))
        painter.end()
        editor = SlxEditor(config, image)
        self.addCleanup(editor.close)
        original = editor.image.copy()
        editor._set_tool("blur")
        editor.apply_region_tool(QRect(30, 30, 220, 100))
        self.assertNotEqual(editor.image, original)
        editor._set_tool("pixelate")
        editor.apply_region_tool(QRect(30, 30, 220, 100))
        before_circle = editor.image.copy()
        editor._set_tool("circle")
        editor.apply_circle(QRect(150, 150, 120, 80))
        self.assertNotEqual(editor.image, before_circle)
        before_arrow = editor.image.copy()
        editor._set_tool("arrow")
        editor.apply_arrow(QPoint(60, 260), QPoint(260, 200))
        self.assertNotEqual(editor.image, before_arrow)
        editor.place_emoji_at(QPoint(300, 200))
        fragment = QImage(60, 40, QImage.Format_ARGB32)
        fragment.fill(QColor(10, 200, 10))
        editor._pending = fragment
        editor._set_tool("place")
        editor.place_pending_at(QPoint(100, 220))
        self.assertEqual(editor.current_tool, "none")
        clipboard_image = QApplication.clipboard().image()
        self.assertFalse(clipboard_image.isNull())
        self.assertEqual(clipboard_image.size(), editor.image.size())
        steps = len(editor._undo)
        editor.undo()
        self.assertEqual(len(editor._undo), steps - 1)
        with mock.patch.dict(os.environ, {"SLOTAR_SLX_DIR": folder}):
            saved = editor.save()
        self.assertIsNotNone(saved)
        self.assertTrue(saved.exists())
        editor.copy_to_clipboard()
        self.assertIn("Скопировано", editor._status.text())

    def test_editor_accepts_initial_tool_and_color_and_color_picker(self):
        from PySide6.QtGui import QColor, QImage

        from ui.slx_colors import PALETTE, ColorPickerButton, ColorPaletteWidget
        from ui.slx_editor import SlxEditor

        self.assertGreaterEqual(len(PALETTE), 40)
        config = SimpleNamespace(settings=lambda: {})
        image = QImage(120, 80, QImage.Format_ARGB32)
        image.fill(QColor(20, 20, 20))
        editor = SlxEditor(config, image, initial_tool="arrow", initial_color="#00bcd4")
        self.addCleanup(editor.close)
        self.assertEqual(editor.current_tool, "arrow")
        self.assertEqual(editor.current_color, "#00bcd4")
        self.assertEqual(editor._color_button.color, "#00bcd4")
        changes = []
        editor.color_changed.connect(changes.append)
        editor._color_button.set_color("#7c4dff")
        self.assertEqual(editor.current_color, "#7c4dff")
        self.assertEqual(changes[-1], "#7c4dff")
        picker = ColorPickerButton("#112233")
        chosen = []
        picker.colorChanged.connect(chosen.append)
        picker.set_color("#ffd166")
        self.assertEqual(chosen, ["#ffd166"])
        self.assertTrue(hasattr(ColorPaletteWidget, "_pick_custom"))

    def test_capture_overlay_selects_edits_with_pen_and_finishes(self):
        from PySide6.QtCore import QPoint, QPointF, QRect, QSize
        from PySide6.QtGui import QColor, QImage

        from ui.slx_region import SlxCaptureOverlay

        image = QImage(300, 200, QImage.Format_ARGB32)
        image.fill(QColor(30, 40, 60))
        overlay = SlxCaptureOverlay(image, QRect(0, 0, 300, 200), initial_color="#00ff00")
        self.addCleanup(overlay.cancel)
        self.assertTrue(overlay._toolbar.isHidden())
        overlay._drag_kind = "select"
        overlay._drag_start_widget = QPointF(10, 20)
        global_end = QPointF(overlay.mapToGlobal(QPoint(110, 100)))
        overlay._finish_drag(global_end)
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
        overlay._drag_start_widget = QPointF(30, 40)
        overlay._apply_shape("pixelate", QRectF(20, 30, 30, 20) if False else __import__("PySide6.QtCore", fromlist=["QRectF"]).QRectF(20, 30, 30, 20))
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

    def test_editor_pixelate_mode_and_escape_clears_mode(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtTest import QTest

        from ui.slx_editor import SlxEditor

        config = SimpleNamespace(settings=lambda: {})
        image = QImage(200, 150, QImage.Format_ARGB32)
        image.fill(QColor(20, 20, 20))
        editor = SlxEditor(config, image, initial_tool="pixelate")
        self.addCleanup(editor.close)
        editor.show()
        QApplication.processEvents()
        self.assertEqual(editor.current_tool, "pixelate")
        self.assertTrue(editor._tool_buttons["pixelate"].isChecked())
        self.assertIn("пикселями", editor._hint.text())
        editor._tool_buttons["pixelate"].setFocus()
        QTest.keyClick(editor._tool_buttons["pixelate"], Qt.Key_Escape)
        QApplication.processEvents()
        self.assertEqual(editor.current_tool, "none")
        self.assertFalse(editor._tool_buttons["pixelate"].isChecked())
        editor._tool_buttons["blur"].click()
        self.assertEqual(editor.current_tool, "blur")
        editor._tool_buttons["pixelate"].click()
        self.assertEqual(editor.current_tool, "pixelate")
        self.assertFalse(editor._tool_buttons["blur"].isChecked())
        self.assertTrue(editor._tool_buttons["pixelate"].isChecked())

    def test_slx_page_hotkey_and_region_capture(self):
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
                    "slx_hotkey_record": "Ctrl+Shift+R",
                    "slx_fps": 15,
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
            self.assertEqual(registered[:3], ["Ctrl+Shift+S", "Ctrl+Shift+X", "Ctrl+Shift+R"])
            self.assertEqual(page._hotkey_full_button.hotkey_text(), "Ctrl+Shift+S")
            self.assertEqual(page._hotkey_bar_button.hotkey_text(), "Ctrl+Shift+X")
            self.assertEqual(page._hotkey_record_button.hotkey_text(), "Ctrl+Shift+R")
            # На странице нет кнопок запуска скриншота
            self.assertFalse(hasattr(page, "_full_btn"))
            self.assertFalse(hasattr(page, "_region_btn"))
            # Выделение зоны: подменяем захват экрана
            frame = QImage(200, 150, QImage.Format_ARGB32)
            frame.fill(0)
            from PySide6.QtCore import QRect

            with mock.patch.object(slx_page_module, "capture_virtual_screen", return_value=(frame, QRect(0, 0, 200, 150))):
                page.capture_region()
            overlay = page._overlay
            self.assertIsNotNone(overlay)
            from PySide6.QtCore import QPoint, QPointF

            overlay._drag_kind = "select"
            overlay._drag_start_widget = QPointF(20, 20)
            overlay._finish_drag(QPointF(overlay.mapToGlobal(QPoint(100, 80))))
            self.assertEqual((overlay._selection.width(), overlay._selection.height()), (80, 60))
            overlay.finish()
            self.assertIsNone(page._overlay)
            clipboard_image = QApplication.clipboard().image()
            self.assertEqual((clipboard_image.width(), clipboard_image.height()), (80, 60))
            self.assertEqual(len(list(Path(folder).glob("SlX_*.png"))), 1)
            # 60 к/с доступно в списке кадров
            fps_values = [page._fps_combo.itemData(i) for i in range(page._fps_combo.count())]
            self.assertIn(60, fps_values)
            page._fps_combo.setCurrentIndex(page._fps_combo.findData(60))
            self.assertEqual(page._recorder.fps, 60.0)
            # Микрофон и звук системы переключаются и сохраняются
            page._mic_toggle.setChecked(False)
            self.assertFalse(page._recorder.microphone_enabled)
            self.assertFalse(config.data["slx_record_mic"])
            page._mic_toggle.setChecked(True)
            self.assertTrue(page._recorder.microphone_enabled)
            page._system_toggle.setChecked(False)
            self.assertFalse(page._recorder.system_audio_enabled)
            self.assertFalse(config.data["slx_record_system"])
            page._system_toggle.setChecked(True)
            # Кнопки на панели записи синхронизированы
            page._bar._mic_btn.setChecked(False)
            self.assertFalse(page._recorder.microphone_enabled)
            self.assertFalse(page._mic_toggle.isChecked())
            page._bar._mic_btn.setChecked(True)
            # Выбор папки сохранения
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
            self.assertEqual(FakeHotkey.instances[-3].registered, "Ctrl+Alt+X")
            page._hotkey_bar_button.hotkeyCaptured.emit("Ctrl+Alt+B")
            self.assertEqual(config.data["slx_hotkey_bar"], "Ctrl+Alt+B")
            self.assertEqual(FakeHotkey.instances[-2].registered, "Ctrl+Alt+B")
            page._hotkey_record_button.hotkeyCaptured.emit("Ctrl+Alt+R")
            self.assertEqual(config.data["slx_hotkey_record"], "Ctrl+Alt+R")
            self.assertEqual(FakeHotkey.instances[-1].registered, "Ctrl+Alt+R")
            # Горячая клавиша записи переключает запись
            calls = []
            page.start_recording = lambda: calls.append("start")
            page.stop_recording = lambda: calls.append("stop")
            page.toggle_recording()
            self.assertEqual(calls, ["start"])
            page._recorder._writer = object()
            page.toggle_recording()
            self.assertEqual(calls, ["start", "stop"])
            page._recorder._writer = None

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
                self.data = {"slx_hotkey_full": "", "slx_hotkey_bar": "", "slx_fps": 15}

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
            opened = []
            page._open_editor = lambda *a, **k: opened.append(True)
            page.screenshot_full_instant()
            self.assertEqual(opened, [])
            clipboard_image = QApplication.clipboard().image()
            self.assertFalse(clipboard_image.isNull())
            self.assertEqual((clipboard_image.width(), clipboard_image.height()), (160, 100))
            saved_files = list(Path(folder).glob("SlX_*.png"))
            self.assertEqual(len(saved_files), 1)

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
                self.data = {"slx_hotkey_full": "", "slx_hotkey_bar": "", "slx_fps": 15}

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

    def test_applications_page_has_slx_card(self):
        from PySide6.QtWidgets import QWidget

        from ui.pages.applications_page import ApplicationsPage

        page = ApplicationsPage(QWidget(), QWidget(), QWidget())
        keys = [getattr(card, "key", None) or getattr(card, "_key", None) for card in page._cards]
        self.assertEqual(len(page._cards), 3)
        page.show_slx()
        self.assertEqual(page.stack.currentIndex(), 3)
        page.show_menu()
        self.assertEqual(page.stack.currentIndex(), 0)


if __name__ == "__main__":
    unittest.main()
