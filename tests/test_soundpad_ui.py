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
        inputs = [str(device.description() or "") for device in QMediaDevices.audioInputs()]
        combo_items = [page._mic_device_combo.itemText(i) for i in range(page._mic_device_combo.count())]
        if inputs:
            for index, expected in enumerate(inputs):
                self.assertTrue(combo_items[index].startswith(expected), (combo_items, inputs))
            self.assertEqual(len(combo_items), len(inputs))
        else:
            self.assertEqual(combo_items, ["Устройства ввода не найдены"])
        self.assertTrue(hasattr(page, "_media_prev_btn"))
        self.assertTrue(hasattr(page, "_media_pause_btn"))
        self.assertTrue(hasattr(page, "_media_next_btn"))
        self.assertEqual(page._media_title.text(), "Ничего не воспроизводится")
        start_volume = page._volume_slider.value()
        page._adjust_volume(-5)
        self.assertEqual(page._volume_slider.value(), max(0, start_volume - 5))
        self.assertEqual(page._media_volume_label.text(), f"{max(0, start_volume - 5)}%")
        page._adjust_volume(10)
        self.assertEqual(page._volume_slider.value(), min(100, max(0, start_volume - 5) + 10))
        page.close()


if __name__ == "__main__":
    unittest.main()
