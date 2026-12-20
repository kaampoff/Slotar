"""Проверка страницы саундпада в offscreen-режиме без реального показа окна."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLOTAR_DATA_DIR", tempfile.mkdtemp(prefix="slotar-soundpad-ui-"))

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtMultimedia import QMediaDevices
    from PySide6.QtWidgets import QApplication
except Exception:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]
    QMediaDevices = None  # type: ignore[assignment]


class FakeConfig:
    def __init__(self):
        self.data = {"soundpad": []}

    def settings(self):
        return self.data

    def update_settings(self, **kwargs):
        self.data.update(kwargs)


@unittest.skipIf(QApplication is None, "PySide6 QtMultimedia недоступен")
class SoundpadPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_device_combo_lists_audio_inputs_and_media_controls(self):
        from ui.pages.soundpad_page import SoundpadPage

        page = SoundpadPage(FakeConfig())
        self.assertFalse(hasattr(page, "_mic_device_combo"))
        self.assertFalse(hasattr(page, "_mic_switch"))
        self.assertFalse(hasattr(page, "_install_cable_btn"))
        self.assertFalse(hasattr(page, "_setup_finished"))
        self.assertTrue(hasattr(page, "_media_prev_btn"))
        self.assertTrue(hasattr(page, "_media_pause_btn"))
        self.assertTrue(hasattr(page, "_media_next_btn"))
        self.assertEqual(page._media_title.text(), "Ничего не воспроизводится")
        self.assertEqual(page._apo_configure_btn.text(), "Настроить саундпад в микрофон")
        self.assertEqual(page._apo_disconnect_btn.text(), "Отключить саундпад из микрофона")
        self.assertEqual(page._apo_check_btn.text(), "Проверить настройку")
        self.assertEqual(page._apo_reapply_btn.text(), "Переприменить настройку")
        self.assertEqual(page._apo_diag_btn.text(), "Собрать диагностику")
        self.assertTrue(page._apo_status_label.text().strip())
        self.assertGreaterEqual(page._apo_device_combo.count(), 1)
        start_volume = page._volume_slider.value()
        page._adjust_volume(-5)
        self.assertEqual(page._volume_slider.value(), max(0, start_volume - 5))
        self.assertEqual(page._media_volume_label.text(), f"{max(0, start_volume - 5)}%")
        page._adjust_volume(10)
        self.assertEqual(page._volume_slider.value(), min(100, max(0, start_volume - 5) + 10))
        page.close()

    def test_apo_card_shows_devices_and_status_from_manager(self):
        from core.equalizer_apo import (
            CaptureDevice,
            EqualizerApoStatus,
            SetupCheck,
            SetupReport,
        )
        from ui.pages.soundpad_page import SoundpadPage

        class FakeManager:
            def list_devices(self):
                return [CaptureDevice("{D5C58BBD-BEE8-4DD7-B18F-2EA23C511249}", "Микрофон", "ME6S")]

            def status(self, guid="", name=""):
                return EqualizerApoStatus(True, True, guid, name, f"Настроено для: {name}")

            def check_setup(self, guid="", name=""):
                return SetupReport(
                    ok=True,
                    checks=[SetupCheck("EqualizerAPO установлен", True, "config.txt: есть, Editor.exe: есть")],
                    hint="",
                )

        page = SoundpadPage(FakeConfig())
        page._apo_manager = FakeManager()
        page._reload_apo_devices()
        self.assertEqual(page._apo_device_combo.count(), 1)
        self.assertEqual(page._apo_device_combo.itemText(0), "Микрофон (ME6S)")
        self.assertEqual(page._apo_status_label.text(), "Настроено для: Микрофон (ME6S)")
        page._check_soundpad_microphone()
        check_text = page._apo_status_label.text()
        self.assertIn("Проверка настройки:", check_text)
        self.assertIn("OK - EqualizerAPO установлен", check_text)
        page.close()


if __name__ == "__main__":
    unittest.main()
