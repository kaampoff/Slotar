"""Проверка страницы саундпада в offscreen-режиме с поддельным аудиосервисом."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLOTAR_DATA_DIR", tempfile.mkdtemp(prefix="slotar-soundpad-ui-"))

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtWidgets import QApplication
except Exception:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


class FakeConfig:
    def __init__(self, **initial):
        self.data = {
            "soundpad": [],
            "soundpad_mic_device": "",
            "soundpad_headphone_device": "",
            "soundpad_mic_volume": 100,
            "soundpad_self_volume": 80,
            "soundpad_mic_db": 0,
            "soundpad_self_db": -3,
            "soundpad_control_hotkeys": {},
            "soundpad_to_mic": True,
            "soundpad_to_headphones": True,
        }
        self.data.update(initial)

    def settings(self):
        return self.data

    def update_settings(self, **kwargs):
        self.data.update(kwargs)


class FakeCableStatus:
    def __init__(self, ready=True):
        self.driver_ready = bool(ready)
        self.installed = bool(ready)
        self.input_present = bool(ready)
        self.output_present = bool(ready)
        self.input_device_index = 30 if ready else None
        self.output_device_index = 31 if ready else None
        self.input_endpoint_id = "cable-in" if ready else ""
        self.output_endpoint_id = "cable-out" if ready else ""


class FakeDevice:
    def __init__(self, index, name, kind, is_default=False, endpoint_id=""):
        self.index = index
        self.name = name
        self.kind = kind
        self.is_default = is_default
        self.endpoint_id = endpoint_id


class FakeAudioService:
    def __init__(self):
        self.microphone_enabled = False
        self.mic_volume = 1.0
        self.self_volume = 0.8
        self.mic_device = None
        self.headphone_device = None
        self.status = FakeCableStatus(True)
        self.microphones = [
            FakeDevice(1, "Микрофон (2- Temple)", "input", True, "mic-1"),
            FakeDevice(2, "Микрофон (ME6S)", "input", False, "mic-2"),
        ]
        self.headphones = [
            FakeDevice(10, "Наушники (2- Temple)", "output", True, "hp-1"),
            FakeDevice(11, "Динамики (ME6S)", "output", False, "hp-2"),
        ]
        self.played = []
        self.removed = []
        self.preloaded = []
        self.synced = []
        self.stopped = 0
        self.shutdown_called = False
        self.enable_calls = []
        self.playing = False
        self.paused = False
        self.pause_toggles = 0
        self.duration = 12.0
        self.position = 0.0
        self.seek_calls = []
        self.sound_to_mic = True
        self.sound_to_headphones = True

    def list_microphones(self):
        return list(self.microphones)

    def list_headphones(self):
        return list(self.headphones)

    def cable_status(self):
        return self.status

    def set_microphone_device(self, device):
        self.mic_device = device

    def set_headphone_device(self, device):
        self.headphone_device = device

    def set_mic_volume(self, value):
        self.mic_volume = float(value)

    def set_self_volume(self, value):
        self.self_volume = float(value)

    def set_sound_to_mic(self, enabled):
        self.sound_to_mic = bool(enabled)

    def set_sound_to_headphones(self, enabled):
        self.sound_to_headphones = bool(enabled)

    def sync_sounds(self, sounds):
        self.synced.append(list(sounds))

    def preload_sound(self, sound_id, path):
        self.preloaded.append((sound_id, path))

    def remove_sound(self, sound_id):
        self.removed.append(sound_id)

    def play_sound(self, sound_id, path=None):
        self.played.append((sound_id, path))
        self.playing = True
        self.paused = False
        self.position = 0.0

    def stop_all(self):
        self.stopped += 1
        self.playing = False
        self.paused = False
        self.position = 0.0

    @property
    def duration_seconds(self):
        return float(self.duration)

    @property
    def position_seconds(self):
        return float(self.position)

    def seek_ratio(self, ratio):
        ratio = max(0.0, min(1.0, float(ratio)))
        self.seek_calls.append(ratio)
        if not self.playing and not self.paused:
            return False
        self.position = ratio * self.duration
        return True

    @property
    def is_playing(self):
        return bool(self.playing and not self.paused)

    @property
    def is_paused(self):
        return bool(self.paused)

    def set_paused(self, paused):
        self.paused = bool(paused) and (self.playing or self.paused)
        return self.paused

    def active_sound_id(self):
        return self.played[-1][0] if self.played else ""

    def toggle_pause(self):
        self.pause_toggles += 1
        if not self.playing and not self.paused:
            return False
        self.paused = not self.paused
        return self.paused

    def set_microphone_enabled(self, enabled):
        self.enable_calls.append(bool(enabled))
        if enabled and not self.status.driver_ready:
            raise AssertionError("нельзя включать без драйвера")
        self.microphone_enabled = bool(enabled)
        return self.microphone_enabled

    def refresh_devices(self):
        pass

    def shutdown(self):
        self.shutdown_called = True
        self.microphone_enabled = False


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class SoundpadPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self, audio=None, **config):
        from ui.pages.soundpad_page import SoundpadPage

        service = audio or FakeAudioService()
        page = SoundpadPage(FakeConfig(**config), audio_service=service)
        self.addCleanup(page.shutdown)
        return page, service

    @staticmethod
    def _press_key(widget, key):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        widget.keyPressEvent(
            QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
        )

    def test_controls_devices_and_no_legacy_apo_ui(self):
        from audio.soundpad_mixer import GAIN_DB_PRESETS

        page, audio = self._make_page()
        self.assertFalse(hasattr(page, "_apo_configure_btn"))
        self.assertFalse(hasattr(page, "_apo_status_label"))
        self.assertEqual(page._mic_switch.text(), "Саундпад в микрофон")
        self.assertEqual(page._stop_btn.text(), "Остановить всё")
        self.assertEqual(page._help_btn.text(), "Как пользоваться")
        self.assertEqual(page._settings_btn.text(), "Настройки")
        self.assertFalse(page._settings_btn.icon().isNull())
        dialog = page._create_help_dialog()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "Как пользоваться саундпадом")
        help_text = dialog.instruction_text()
        for expected in ("VB-Cable", "CABLE Output", "шумоподавление", "Горячие клавиши", "Саундпад в микрофон"):
            self.assertIn(expected, help_text)
        self.assertEqual(page._to_mic_btn.text(), "Микрофон")
        self.assertEqual(page._to_hp_btn.text(), "Наушники")
        self.assertTrue(page._to_mic_btn.isCheckable())
        self.assertTrue(page._to_hp_btn.isCheckable())
        self.assertTrue(page._to_mic_btn.isChecked())
        self.assertTrue(page._to_hp_btn.isChecked())
        self.assertEqual(page._mic_volume_combo.count(), len(GAIN_DB_PRESETS))
        self.assertEqual(page._self_volume_combo.count(), len(GAIN_DB_PRESETS))
        self.assertEqual(page.current_mic_db(), 0)
        self.assertEqual(page.current_self_db(), -3)
        self.assertEqual(page._mic_volume_combo.currentText(), "0 дБ")
        self.assertEqual(page._self_volume_combo.currentText(), "-3 дБ")
        self.assertEqual(page._mic_device_combo.count(), 2)
        self.assertEqual(page._headphone_device_combo.count(), 2)
        self.assertEqual(page._mic_device_combo.currentText(), "Микрофон (2- Temple)")
        self.assertEqual(page._headphone_device_combo.currentText(), "Наушники (2- Temple)")
        self.assertIn("Драйвер готов", page._driver_status_label.text())
        self.assertEqual(page._routing_status_label.text(), "Статус: выключено")
        self.assertIsNotNone(audio.mic_device)
        self.assertIsNotNone(audio.headphone_device)
        self.assertEqual(page._media_title.text(), "Ничего не воспроизводится")
        self.assertEqual(page._media_pause_btn.text(), "")
        self.assertFalse(page._media_prev_btn.icon().isNull())
        self.assertFalse(page._media_pause_btn.icon().isNull())
        self.assertFalse(page._media_next_btn.icon().isNull())
        self.assertFalse(page._media_volume_down_btn.icon().isNull())
        self.assertFalse(page._media_volume_up_btn.icon().isNull())
        self.assertEqual(page._media_pause_btn.toolTip(), "Пауза")
        self.assertFalse(page._media_prev_btn.isEnabled())
        self.assertFalse(page._media_next_btn.isEnabled())
        self.assertFalse(page._media_seek_slider.isEnabled())
        self.assertEqual(page._media_position_label.text(), "0:00")
        self.assertEqual(page._media_duration_label.text(), "0:00")
        self.assertEqual(page._media_volume_label.text(), "-3 дБ")

    def test_volume_combos_in_db_apply_and_persist(self):
        from audio.soundpad_mixer import db_to_gain

        page, audio = self._make_page(soundpad_mic_db=-6, soundpad_self_db=-12)
        self.assertAlmostEqual(audio.mic_volume, db_to_gain(-6))
        self.assertAlmostEqual(audio.self_volume, db_to_gain(-12))
        page.set_mic_db(6)
        page.set_self_db(-3)
        self.assertEqual(page._mic_volume_combo.currentText(), "+6 дБ")
        self.assertEqual(page._self_volume_combo.currentText(), "-3 дБ")
        self.assertAlmostEqual(audio.mic_volume, db_to_gain(6))
        self.assertAlmostEqual(audio.self_volume, db_to_gain(-3))
        self.assertEqual(page.config.settings()["soundpad_mic_db"], 6)
        self.assertEqual(page.config.settings()["soundpad_self_db"], -3)
        self.assertEqual(page._media_volume_label.text(), "-3 дБ")

    def test_old_percent_settings_are_migrated_to_db_presets(self):
        from audio.soundpad_mixer import db_to_gain

        page, audio = self._make_page(
            soundpad_mic_volume=40,
            soundpad_self_volume=5,
            soundpad_mic_db=None,
            soundpad_self_db=None,
        )
        self.assertEqual(page.current_mic_db(), -9)
        self.assertEqual(page.current_self_db(), -24)
        self.assertEqual(page._mic_volume_combo.currentText(), "-9 дБ")
        self.assertEqual(page._self_volume_combo.currentText(), "-24 дБ")
        self.assertAlmostEqual(audio.mic_volume, db_to_gain(-9))
        self.assertAlmostEqual(audio.self_volume, db_to_gain(-24))
        self.assertEqual(page.config.settings()["soundpad_mic_db"], -9)
        self.assertEqual(page.config.settings()["soundpad_self_db"], -24)

    def test_output_buttons_disable_headphones_or_microphone_independently(self):
        page, audio = self._make_page()
        page._to_hp_btn.setChecked(False)
        self.assertFalse(audio.sound_to_headphones)
        self.assertTrue(audio.sound_to_mic)
        self.assertFalse(page.config.settings()["soundpad_to_headphones"])
        self.assertTrue(page.config.settings()["soundpad_to_mic"])
        page._to_mic_btn.setChecked(False)
        self.assertFalse(audio.sound_to_mic)
        self.assertFalse(page.config.settings()["soundpad_to_mic"])
        page._to_hp_btn.setChecked(True)
        self.assertTrue(audio.sound_to_headphones)
        self.assertTrue(page.config.settings()["soundpad_to_headphones"])
        page._to_mic_btn.setChecked(True)
        self.assertTrue(audio.sound_to_mic)

    def test_device_change_saves_and_applies(self):
        page, audio = self._make_page()
        page._mic_device_combo.setCurrentIndex(1)
        page._headphone_device_combo.setCurrentIndex(1)
        self.assertEqual(page.config.settings()["soundpad_mic_device"], "Микрофон (ME6S)")
        self.assertEqual(page.config.settings()["soundpad_headphone_device"], "Динамики (ME6S)")
        self.assertEqual(audio.mic_device.name, "Микрофон (ME6S)")
        self.assertEqual(audio.headphone_device.name, "Динамики (ME6S)")

    def test_mic_switch_enables_and_disables_routing(self):
        page, audio = self._make_page()
        page._mic_switch.setChecked(True)
        self.assertTrue(audio.microphone_enabled)
        self.assertEqual(page._routing_status_label.text(), "Статус: активно")
        page._mic_switch.setChecked(False)
        self.assertFalse(audio.microphone_enabled)
        self.assertEqual(page._routing_status_label.text(), "Статус: выключено")

    def test_missing_driver_installs_and_enables_after_success(self):
        audio = FakeAudioService()
        audio.status = FakeCableStatus(False)
        page, _ = self._make_page(audio=audio)

        def fake_ensure(*, install=True, logger=None):
            audio.status = FakeCableStatus(True)
            return True

        with mock.patch("ui.pages.soundpad_page.ensure_vbcable", side_effect=fake_ensure):
            page._audio.status = FakeCableStatus(False)
            page._set_microphone_enabled(True)
            self.assertFalse(audio.microphone_enabled)
            for _ in range(100):
                self.app.processEvents()
                if not page._driver_check_running:
                    break
                import time

                time.sleep(0.01)
        self.assertFalse(page._driver_check_running)
        self.assertTrue(audio.microphone_enabled)
        self.assertEqual(page._routing_status_label.text(), "Статус: активно")

    def test_missing_driver_failure_keeps_switch_off(self):
        audio = FakeAudioService()
        audio.status = FakeCableStatus(False)
        page, _ = self._make_page(audio=audio)
        with mock.patch("ui.pages.soundpad_page.ensure_vbcable", return_value=False):
            page._audio.status = FakeCableStatus(False)
            page._set_microphone_enabled(True)
            for _ in range(100):
                self.app.processEvents()
                if not page._driver_check_running:
                    break
                import time

                time.sleep(0.01)
        self.assertFalse(page._driver_check_running)
        self.assertFalse(audio.microphone_enabled)
        self.assertFalse(page._mic_switch.isChecked())

    def test_sound_cards_hotkeys_play_and_stop(self):
        tmp = tempfile.mkdtemp(prefix="slotar-sounds-")
        sound_path = Path(tmp) / "beep.wav"
        sound_path.write_bytes(b"RIFF")
        config = FakeConfig(
            soundpad=[
                {"id": "s1", "name": "Бип", "path": str(sound_path), "hotkey": "F6"},
                {"id": "s2", "name": "Бум", "path": str(sound_path)},
            ]
        )
        audio = FakeAudioService()

        class FakeHotkey:
            registered = []

            def register(self, binding, callback):
                FakeHotkey.registered.append((binding, callback))
                return True, ""

            def unregister(self):
                pass

        with mock.patch("ui.pages.soundpad_page.GlobalHotkey", FakeHotkey):
            page, _ = self._make_page(audio=audio, soundpad=config.settings()["soundpad"])
            page.reload_from_config()
            self.assertEqual(len(page._cards), 2)
            self.assertTrue(page._empty.isHidden())
            self.assertTrue(page._media_prev_btn.isEnabled())
            self.assertTrue(page._media_next_btn.isEnabled())
            self.assertEqual(page._cards[0]._hotkey_button.hotkey_text(), "F6")
            self.assertTrue(any(binding == "F6" for binding, _ in FakeHotkey.registered))
            page._cards[0]._play_btn.click()
            self.assertEqual(audio.played[-1], ("s1", str(sound_path)))
            self.assertEqual(page._media_title.text(), "Сейчас: Бип")
            self.assertEqual(page._media_pause_btn.text(), "")
            self.assertEqual(page._media_pause_btn.toolTip(), "Пауза")
            self.assertTrue(page._media_seek_slider.isEnabled())
            self.assertEqual(page._media_duration_label.text(), "0:12")
            self.assertEqual(page._media_position_label.text(), "0:00")
            self.assertEqual(page._media_seek_slider.value(), 0)
            audio.position = 6.0
            page._update_media_progress()
            self.assertEqual(page._media_seek_slider.value(), 500)
            self.assertEqual(page._media_position_label.text(), "0:06")
            page._on_seek_started()
            page._on_seek_finished(0.5)
            self.assertEqual(audio.seek_calls, [0.5])
            self.assertEqual(page._media_seek_slider.value(), 500)
            self.assertEqual(page._media_position_label.text(), "0:06")
            page._media_pause_btn.click()
            self.assertTrue(audio.paused)
            self.assertEqual(page._media_title.text(), "Пауза: Бип")
            self.assertEqual(page._media_pause_btn.toolTip(), "Продолжить")
            page._media_pause_btn.click()
            self.assertFalse(audio.paused)
            self.assertEqual(page._media_title.text(), "Сейчас: Бип")
            self.assertEqual(page._media_pause_btn.toolTip(), "Пауза")
            page._media_next_btn.click()
            self.assertEqual(audio.played[-1][0], "s2")
            self.assertEqual(page._media_title.text(), "Сейчас: Бум")
            page._media_prev_btn.click()
            self.assertEqual(audio.played[-1][0], "s1")
            page._media_volume_down_btn.click()
            self.assertEqual(page.current_self_db(), -6)
            self.assertEqual(page._media_volume_label.text(), "-6 дБ")
            self.assertEqual(page.config.settings()["soundpad_self_db"], -6)
            page._media_volume_up_btn.click()
            self.assertEqual(page.current_self_db(), -3)
            self.assertEqual(page._media_volume_label.text(), "-3 дБ")
            page.stop_all()
            self.assertEqual(audio.stopped, 1)
            self.assertEqual(page._media_title.text(), "Ничего не воспроизводится")
            self.assertEqual(page._media_position_label.text(), "0:00")
            self.assertEqual(page._media_duration_label.text(), "0:00")
            self.assertEqual(page._media_seek_slider.value(), 0)
            page.set_sound_hotkey("s2", "F6")
            self.assertNotIn("hotkey", next(s for s in page._sounds if s["id"] == "s2"))
            page.set_sound_hotkey("s2", "Ctrl+Shift+1")
            self.assertEqual(
                next(s for s in page._sounds if s["id"] == "s2").get("hotkey"), "Ctrl+Shift+1"
            )
            page.set_sound_hotkey("s2", "не клавиша")
            self.assertEqual(
                next(s for s in page._sounds if s["id"] == "s2").get("hotkey"), "Ctrl+Shift+1"
            )
            page.remove_sound("s1")
            self.assertEqual([s["id"] for s in page._sounds], ["s2"])
            self.assertEqual(audio.removed, ["s1"])

    def test_sound_name_inline_rename_saves_and_updates_media_title(self):
        tmp = tempfile.mkdtemp(prefix="slotar-sounds-")
        sound_path = Path(tmp) / "beep.wav"
        sound_path.write_bytes(b"RIFF")
        audio = FakeAudioService()

        class FakeHotkey:
            def register(self, binding, callback):
                return True, ""

            def unregister(self):
                pass

        with mock.patch("ui.pages.soundpad_page.GlobalHotkey", FakeHotkey):
            page, _ = self._make_page(
                audio=audio,
                soundpad=[{"id": "s1", "name": "Бип", "path": str(sound_path)}],
            )
            self.assertFalse(page._cards[0]._play_btn.text())
            self.assertFalse(page._cards[0]._play_btn.icon().isNull())
            self.assertEqual(page._cards[0]._name_edit.text(), "Бип")
            page._cards[0]._play_btn.click()
            self.assertEqual(page._media_title.text(), "Сейчас: Бип")
            card = page._cards[0]
            card._name_edit.setText("Новое имя")
            card._emit_name()
            self.assertEqual(page._sounds[0]["name"], "Новое имя")
            self.assertEqual(page.config.settings()["soundpad"][0]["name"], "Новое имя")
            self.assertEqual(page._media_title.text(), "Сейчас: Новое имя")
            card._name_edit.setText("   ")
            card._emit_name()
            self.assertEqual(card._name_edit.text(), "Новое имя")
            self.assertEqual(page._sounds[0]["name"], "Новое имя")

    def test_settings_dialog_two_tabs_audio_settings_and_global_hotkeys(self):
        class FakeHotkey:
            registered = []

            def register(self, binding, callback):
                FakeHotkey.registered.append((binding, callback))
                return True, ""

            def unregister(self):
                pass

        with mock.patch("ui.pages.soundpad_page.GlobalHotkey", FakeHotkey):
            page, audio = self._make_page()
            dialog = page._create_settings_dialog()
            self.assertEqual(dialog.tabs.count(), 2)
            self.assertEqual(dialog.tabs.tabText(0), "Настройки")
            self.assertEqual(dialog.tabs.tabText(1), "Горячие клавиши")
            self.assertEqual(dialog.mic_db_combo.currentText(), "0 дБ")
            self.assertEqual(dialog.self_db_combo.currentText(), "-3 дБ")
            self.assertEqual(
                dialog.mic_db_combo.findText("+6 дБ") >= 0, True
            )
            dialog.mic_db_combo.setCurrentIndex(dialog.mic_db_combo.findData(6))
            self.assertEqual(page.current_mic_db(), 6)
            self.assertEqual(page.config.settings()["soundpad_mic_db"], 6)
            dialog.self_db_combo.setCurrentIndex(dialog.self_db_combo.findData(-6))
            self.assertEqual(page.current_self_db(), -6)
            self.assertEqual(page.config.settings()["soundpad_self_db"], -6)
            dialog.mic_device_combo.setCurrentIndex(1)
            self.assertEqual(page._mic_device_combo.currentIndex(), 1)
            self.assertEqual(page.config.settings()["soundpad_mic_device"], "Микрофон (ME6S)")

            from PySide6.QtCore import Qt

            buttons = dialog.hotkey_buttons
            self.assertEqual(set(buttons), {"play", "pause", "stop", "prev", "next"})
            self.assertEqual(buttons["pause"].text(), "Назначить клавишу")
            buttons["pause"].click()
            self.assertTrue(buttons["pause"].is_capturing())
            self.assertEqual(buttons["pause"].text(), "Выберите клавишу…")
            self._press_key(buttons["pause"], Qt.Key_Insert)
            self.assertFalse(buttons["pause"].is_capturing())
            self.assertEqual(buttons["pause"].text(), "Ins")
            self.assertEqual(page.control_hotkey_value("pause"), "Ins")
            self.assertEqual(
                page.config.settings()["soundpad_control_hotkeys"]["pause"], "Ins"
            )
            self.assertTrue(any(binding == "Ins" for binding, _ in FakeHotkey.registered))

            buttons["next"].click()
            self._press_key(buttons["next"], Qt.Key_Insert)
            self.assertEqual(page.control_hotkey_value("next"), "")
            self.assertEqual(buttons["next"].text(), "Назначить клавишу")

            buttons["prev"].click()
            self._press_key(buttons["prev"], Qt.Key_MediaPlay)
            self.assertTrue(buttons["prev"].is_capturing())
            self._press_key(buttons["prev"], Qt.Key_Escape)
            self.assertFalse(buttons["prev"].is_capturing())
            self.assertEqual(buttons["prev"].text(), "Назначить клавишу")

            buttons["pause"].click()
            self.assertEqual(buttons["pause"].text(), "Выберите клавишу…")
            self._press_key(buttons["pause"], Qt.Key_Backspace)
            self.assertEqual(page.control_hotkey_value("pause"), "")
            self.assertEqual(buttons["pause"].text(), "Назначить клавишу")
            dialog.close()

    def test_sound_card_hotkey_button_binds_by_pressing_insert(self):
        from PySide6.QtCore import Qt

        tmp = tempfile.mkdtemp(prefix="slotar-sounds-")
        sound_path = Path(tmp) / "beep.wav"
        sound_path.write_bytes(b"RIFF")
        audio = FakeAudioService()

        class FakeHotkey:
            registered = []

            def register(self, binding, callback):
                FakeHotkey.registered.append((binding, callback))
                return True, ""

            def unregister(self):
                pass

        with mock.patch("ui.pages.soundpad_page.GlobalHotkey", FakeHotkey):
            page, _ = self._make_page(
                audio=audio,
                soundpad=[{"id": "s1", "name": "Бип", "path": str(sound_path)}],
            )
            button = page._cards[0]._hotkey_button
            self.assertEqual(button.text(), "Назначить клавишу")
            button.click()
            self.assertEqual(button.text(), "Выберите клавишу…")
            self._press_key(button, Qt.Key_Insert)
            self.assertEqual(button.text(), "Ins")
            self.assertEqual(button.hotkey_text(), "Ins")
            self.assertEqual(page._sounds[0].get("hotkey"), "Ins")
            self.assertEqual(page.config.settings()["soundpad"][0].get("hotkey"), "Ins")
            self.assertTrue(any(binding == "Ins" for binding, _ in FakeHotkey.registered))

    def test_control_hotkey_actions_play_pause_next_and_stop(self):
        tmp = tempfile.mkdtemp(prefix="slotar-sounds-")
        sound_path = Path(tmp) / "beep.wav"
        sound_path.write_bytes(b"RIFF")
        audio = FakeAudioService()

        class FakeHotkey:
            def register(self, binding, callback):
                return True, ""

            def unregister(self):
                pass

        with mock.patch("ui.pages.soundpad_page.GlobalHotkey", FakeHotkey):
            page, _ = self._make_page(
                audio=audio,
                soundpad=[
                    {"id": "s1", "name": "Бип", "path": str(sound_path)},
                    {"id": "s2", "name": "Бум", "path": str(sound_path)},
                ],
                soundpad_control_hotkeys={"pause": "Ins", "next": "PgDown", "stop": "End"},
            )
            page._on_control_hotkey("play")
            self.assertEqual(audio.played[-1][0], "s1")
            page._on_control_hotkey("next")
            self.assertEqual(audio.played[-1][0], "s2")
            page._on_control_hotkey("pause")
            self.assertTrue(audio.paused)
            self.assertEqual(page._media_title.text(), "Пауза: Бум")
            page._on_control_hotkey("pause")
            self.assertFalse(audio.paused)
            page._on_control_hotkey("stop")
            self.assertEqual(audio.stopped, 1)
            self.assertEqual(page._media_title.text(), "Ничего не воспроизводится")

    def test_media_volume_slider_controls_headphone_volume(self):
        from audio.soundpad_mixer import GAIN_DB_PRESETS, db_to_gain

        page, audio = self._make_page(soundpad_self_db=-3)
        slider = page._media_self_slider
        self.assertEqual(slider.value(), GAIN_DB_PRESETS.index(-3))
        target_index = GAIN_DB_PRESETS.index(6)
        slider.setValue(target_index)
        self.assertEqual(page.current_self_db(), 6)
        self.assertEqual(page._self_volume_combo.currentText(), "+6 дБ")
        self.assertEqual(page._media_volume_label.text(), "+6 дБ")
        self.assertEqual(page.config.settings()["soundpad_self_db"], 6)
        self.assertAlmostEqual(audio.self_volume, db_to_gain(6))
        page._media_volume_down_btn.click()
        self.assertEqual(page.current_self_db(), 3)
        self.assertEqual(slider.value(), GAIN_DB_PRESETS.index(3))

    def test_pause_hotkey_restarts_finished_sound(self):
        tmp = tempfile.mkdtemp(prefix="slotar-sounds-")
        sound_path = Path(tmp) / "beep.wav"
        sound_path.write_bytes(b"RIFF")
        audio = FakeAudioService()

        class FakeHotkey:
            def register(self, binding, callback):
                return True, ""

            def unregister(self):
                pass

        with mock.patch("ui.pages.soundpad_page.GlobalHotkey", FakeHotkey):
            page, _ = self._make_page(
                audio=audio,
                soundpad=[{"id": "s1", "name": "Бип", "path": str(sound_path)}],
                soundpad_control_hotkeys={"pause": "Ins"},
            )
            page._on_control_hotkey("play")
            self.assertEqual(audio.played[-1][0], "s1")
            self.assertEqual(page._media_pause_btn.toolTip(), "Пауза")
            audio.playing = False
            page._update_media_progress()
            self.assertEqual(page._media_title.text(), "Выбран: Бип")
            self.assertEqual(page._media_pause_btn.toolTip(), "Воспроизвести заново")
            self.assertTrue(page._media_pause_btn.isEnabled())
            played_before = len(audio.played)
            page._on_control_hotkey("pause")
            self.assertEqual(len(audio.played), played_before + 1)
            self.assertEqual(audio.played[-1][0], "s1")
            self.assertTrue(audio.is_playing)
            self.assertEqual(page._media_title.text(), "Сейчас: Бип")
            self.assertEqual(page._media_pause_btn.toolTip(), "Пауза")
            page._on_control_hotkey("pause")
            self.assertTrue(audio.paused)
            self.assertEqual(page._media_title.text(), "Пауза: Бип")
            page._media_pause_btn.click()
            self.assertFalse(audio.paused)
            self.assertTrue(audio.is_playing)

    def test_play_icons_use_contrast_color_from_theme(self):
        tmp = tempfile.mkdtemp(prefix="slotar-sounds-")
        sound_path = Path(tmp) / "beep.wav"
        sound_path.write_bytes(b"RIFF")
        page, _ = self._make_page(
            soundpad=[{"id": "s1", "name": "Бип", "path": str(sound_path)}]
        )
        theme = {
            "dark": True,
            "colors": {
                "bg": "#0b0c11",
                "panel": "#12141c",
                "panel_alt": "#1a1d28",
                "border": "#262b3a",
                "text": "#f4f6fb",
                "text_muted": "#8d96ad",
                "accent": "#ffffff",
                "accent_2": "#ff9f43",
                "accent_text": "#101010",
                "success": "#2ee6a6",
                "danger": "#ff5c7a",
                "warning": "#ffd166",
            },
        }
        page.apply_theme(theme)
        self.assertEqual(len(page._cards), 1)
        self.assertEqual(page._cards[0]._play_icon_color, "#101010")
        self.assertEqual(page._primary_icon_color(), "#101010")
        self.assertFalse(page._cards[0]._play_btn.icon().isNull())

    def test_shutdown_restores_and_calls_service_once(self):
        page, audio = self._make_page()
        page._mic_switch.setChecked(True)
        page.shutdown()
        self.assertTrue(audio.shutdown_called)
        self.assertFalse(page._mic_switch.isChecked())
        page.shutdown()
        self.assertTrue(audio.shutdown_called)


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class MainMenuPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_discord_corner_button_opens_server_and_page_has_no_version_footer(self):
        from types import SimpleNamespace
        from unittest import mock as _mock

        from core.version import DISCORD_URL
        import ui.pages.main_menu_page as mm

        page = mm.MainMenuPage(SimpleNamespace(settings=lambda: {}))
        self.assertTrue(hasattr(page, "discord_btn"))
        self.assertEqual(page.discord_btn.accessibleName(), "Discord")
        self.assertIn("Discord", page.discord_btn.toolTip())
        self.assertFalse(page.discord_btn.icon().isNull())
        self.assertFalse(hasattr(page, "_version_label"))
        opened: list[str] = []
        fake_desktop = SimpleNamespace(openUrl=lambda url: opened.append(url.toString()))
        with _mock.patch.object(mm, "QDesktopServices", fake_desktop):
            page.discord_btn.click()
        self.assertEqual(opened, [DISCORD_URL])

    def test_discord_labels_explain_the_button_and_open_invite(self):
        from types import SimpleNamespace
        from unittest import mock as _mock

        from core.version import DISCORD_URL
        import ui.pages.main_menu_page as mm

        from PySide6.QtCore import Qt

        page = mm.MainMenuPage(SimpleNamespace(settings=lambda: {}))
        self.assertEqual(page.discord_title_label.text(), "Сообщество")
        self.assertIn("Присоединяйся", page.discord_hint_label.text())
        self.assertEqual(page.discord_title_label.cursor().shape(), Qt.PointingHandCursor)
        opened: list[str] = []
        fake_desktop = SimpleNamespace(openUrl=lambda url: opened.append(url.toString()))
        with _mock.patch.object(mm, "QDesktopServices", fake_desktop):
            page._open_discord()
        self.assertEqual(opened, [DISCORD_URL])

    def test_reset_page_scroll_returns_scroll_areas_to_top(self):
        from PySide6.QtWidgets import QScrollArea, QWidget, QVBoxLayout

        from ui.main_window import MainWindow

        page = QWidget()
        layout = QVBoxLayout(page)
        area = QScrollArea(page)
        inner = QWidget()
        inner.setMinimumHeight(2000)
        area.setWidget(inner)
        layout.addWidget(area)
        page.resize(300, 200)
        page.show()
        self.app.processEvents()
        bar = area.verticalScrollBar()
        bar.setValue(400)
        self.addCleanup(page.close)
        MainWindow._reset_page_scroll(page)
        self.assertEqual(bar.value(), 0)

    def test_overlay_and_window_fade_respect_transition_switch(self):
        from PySide6.QtWidgets import QWidget

        from ui.widgets import fade_in_window, transitions_enabled

        self.app.setProperty("slotar_transitions_enabled", False)
        try:
            self.assertFalse(transitions_enabled())
            widget = QWidget()
            fade_in_window(widget)
            self.assertEqual(widget.windowOpacity(), 1.0)
        finally:
            self.app.setProperty("slotar_transitions_enabled", True)
        self.assertTrue(transitions_enabled())


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class CustomizationInterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_interface_controls_save_scale_and_compact_mode(self):
        from ui.pages.customization_page import CustomizationPage

        config = FakeConfig(ui_scale=100, compact_mode=False)
        page = CustomizationPage(config, "graphite")
        self.assertEqual(page._scale_combo.count(), len(CustomizationPage.UI_SCALE_OPTIONS))
        emitted: list[bool] = []
        page.interface_changed.connect(lambda: emitted.append(True))
        page._scale_combo.setCurrentIndex(page._scale_combo.findData(125))
        page._compact_switch.setChecked(True)
        self.assertEqual(config.data["ui_scale"], 125)
        self.assertTrue(config.data["compact_mode"])
        self.assertTrue(emitted)

    def test_monitoring_page_has_charts_gpu_and_processes(self):
        from ui.pages.monitoring_page import LineChart, MonitoringPage

        page = MonitoringPage(FakeConfig())
        self.assertIsInstance(page._load_chart, LineChart)
        self.assertIsInstance(page._net_chart, LineChart)
        page._update_gpu(
            {
                "name": "RTX",
                "temp": 50,
                "utilization": 20,
                "memory_used": 1024 ** 3,
                "memory_total": 2 * 1024 ** 3,
                "clock": 1500,
                "clock_max": 1800,
            }
        )
        self.assertEqual(page._gpu_name_label.text(), "RTX")
        self.assertEqual(page._gpu_rows["temp"].text(), "50 °C")
        self.assertEqual(page._gpu_rows["utilization"].text(), "20%")
        page._update_processes(
            [
                {"pid": 1, "name": "a.exe", "cpu": 5.0, "memory": 1024 ** 2},
                {"pid": 2, "name": "b.exe", "cpu": 1.0, "memory": 0},
            ]
        )
        self.assertEqual(len(page._processes), 2)
        self.assertEqual(page._proc_cpu_layout.count(), 3)


if __name__ == "__main__":
    unittest.main()
