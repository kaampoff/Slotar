"""Юнит-тесты ядра Slotar (без запуска реального окна и без прав администратора).

Запуск:  .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Изолируем данные от реального профиля пользователя.
_TMP = tempfile.mkdtemp(prefix="slotar-tests-")
os.environ.setdefault("SLOTAR_DATA_DIR", _TMP)

from core import autoclicker, autostart, backup, catalog as catalog_core, config as config_mod, diagnostics, logger as loglib, monitor, processes, scenarios, themes, updater  # noqa: E402
from core.config import ConfigStore, normalize_app, normalize_scenario, split_processes  # noqa: E402


class VersionAndUpdateTests(unittest.TestCase):
    def test_parse_and_compare_versions(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertFalse(updater.is_newer("1.0.0", "1.0.0"))
        self.assertTrue(updater.is_newer("1.0.1", "1.0.0"))
        self.assertTrue(updater.is_newer("1.10.0", "1.9.9"))
        self.assertFalse(updater.is_newer("1.0", "1.0.0"))
        self.assertTrue(updater.is_newer("2.0", "1.9.9"))

    def test_sha256_from_notes_and_asset_digest(self):
        digest = "a" * 64
        self.assertEqual(updater.parse_sha256(f"Notes\nSHA256: {digest}"), digest)
        self.assertEqual(updater.parse_sha256("", {"digest": f"sha256:{digest}"}), digest)
        self.assertEqual(updater.parse_sha256("no hash here"), "")

    def test_cleanup_updates_removes_installers_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            keep = folder / "SlotarSetup-1.1.0.exe"
            keep.write_bytes(b"keep")
            (folder / "SlotarSetup-1.0.0.exe").write_bytes(b"old")
            (folder / "SlotarSetup-1.2.0.exe.part").write_bytes(b"part")
            (folder / "last_download.json").write_text("{}", encoding="utf-8")
            other = folder / "custom.txt"
            other.write_text("do not touch", encoding="utf-8")
            self.assertEqual(updater.cleanup_updates(folder, keep_file=keep), 3)
            self.assertTrue(keep.exists())
            self.assertTrue(other.exists())
            self.assertFalse((folder / "SlotarSetup-1.0.0.exe").exists())
            self.assertFalse((folder / "last_download.json").exists())
            self.assertEqual(updater.cleanup_updates(folder), 1)
            self.assertFalse(keep.exists())
            self.assertTrue(other.exists())
            self.assertEqual(updater.cleanup_updates(folder / "missing"), 0)

    def test_pick_installer_asset_prefers_setup(self):
        assets = [
            {"name": "readme.txt", "browser_download_url": "x"},
            {"name": "Portable.zip", "browser_download_url": "y"},
            {"name": "SlotarSetup.exe", "browser_download_url": "z"},
        ]
        self.assertEqual(updater.pick_installer_asset(assets)["name"], "SlotarSetup.exe")
        self.assertIsNone(updater.pick_installer_asset([{"name": "readme.txt"}]))

    def test_installer_command_has_silent_restart_flags(self):
        cmd = updater.installer_command(Path("C:/Temp/SlotarSetup.exe"), restart=True)
        self.assertIn("/VERYSILENT", cmd)
        self.assertIn("/RESTART=1", cmd)
        self.assertIn("/FORCECLOSEAPPLICATIONS", cmd)

    def test_check_for_update_with_mocked_release(self):
        digest = "b" * 64
        release = {
            "tag_name": "v1.2.0",
            "body": f"## Что нового\n- Тест\n\nSHA256: {digest}",
            "html_url": "https://github.com/kaampoff/Slotar/releases/tag/v1.2.0",
            "published_at": "2026-12-19T00:00:00Z",
            "assets": [{"name": "SlotarSetup.exe", "browser_download_url": "https://example.test/SlotarSetup.exe", "size": 1234}],
        }
        with mock.patch.object(updater, "get_latest_release", return_value=release):
            info = updater.check_for_update("kaampoff/Slotar", "1.0.0")
        self.assertIsNotNone(info)
        self.assertEqual(info["version"], "1.2.0")
        self.assertEqual(info["sha256"], digest)
        with mock.patch.object(updater, "get_latest_release", return_value=release):
            self.assertIsNone(updater.check_for_update("kaampoff/Slotar", "1.2.0"))

    def test_download_rejects_bad_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "payload.bin"
            source.write_bytes(b"not an installer")
            info = {
                "version": "1.2.0",
                "url": source.as_uri(),
                "sha256": "0" * 64,
                "size": source.stat().st_size,
            }
            # urlopen не умеет file://, поэтому подменяем его минимальной обёрткой.
            class Response:
                def __init__(self, data: bytes):
                    self._data = data
                    self.headers = {"Content-Length": str(len(data))}

                def read(self, n: int = -1) -> bytes:
                    if not self._data:
                        return b""
                    chunk, self._data = self._data[:n], self._data[n:]
                    return chunk

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            with mock.patch("urllib.request.urlopen", return_value=Response(source.read_bytes())):
                with self.assertRaises(updater.UpdateError):
                    updater.download_update(info, tmp_path / "updates")
            self.assertFalse(any((tmp_path / "updates").glob("*.exe")))

    def test_download_without_sha_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(updater.UpdateError):
                updater.download_update({"version": "1.0.0", "url": "https://example.test/x.exe", "sha256": ""}, Path(tmp))


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ConfigStore(Path(self.tmp.name) / "config.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_processes_normalization(self):
        self.assertEqual(split_processes("Notepad; chrome.exe, notepad"), ["notepad.exe", "chrome.exe"])
        self.assertEqual(split_processes(""), [])

    def test_app_crud_and_scenario_cleanup(self):
        app = self.store.add_app({"name": "Блокнот", "path": r"C:\Windows\System32\notepad.exe", "process": "notepad"})
        self.assertEqual(app["process"], "notepad.exe")
        self.assertEqual(app["category"], "Другое")
        self.assertEqual(app["close_mode"], "soft")

        scenario = self.store.add_scenario(
            {
                "name": "Тест",
                "actions": [
                    {"app_id": app["id"], "action": "launch", "delay": 0.5},
                    {"app_id": "missing", "action": "close", "delay": 0},
                ],
            }
        )
        self.assertEqual(len(scenario["actions"]), 2)
        self.assertEqual(self.store.get_app(app["id"])["name"], "Блокнот")
        self.store.update_settings(scenario_hotkeys={scenario["id"]: "Ctrl+Alt+F9"})
        self.assertEqual(self.store.settings()["scenario_hotkeys"][scenario["id"]], "Ctrl+Alt+F9")

        updated = self.store.update_app(app["id"], {"autostart": True, "category": "Работа"})
        self.assertTrue(updated["autostart"])
        self.assertEqual(updated["category"], "Работа")

        self.assertTrue(self.store.remove_app(app["id"]))
        self.assertEqual(self.store.scenarios()[0]["actions"], [])
        self.assertEqual(self.store.scenarios()[0]["name"], "Тест")

        self.assertTrue(self.store.remove_scenario(scenario["id"]))
        self.assertEqual(self.store.scenarios(), [])
        self.assertNotIn(scenario["id"], self.store.settings().get("scenario_hotkeys", {}))

    def test_config_survives_reload(self):
        self.store.update_settings(theme="aurora", animation_intensity=120)
        self.store.register_launches(3)
        self.assertEqual(self.store.settings()["page_bindings"]["main"], "Ctrl+1")
        self.assertEqual(self.store.settings()["sidebar_position"], "left")
        self.store.save()
        reloaded = ConfigStore(Path(self.tmp.name) / "config.json")
        self.assertEqual(reloaded.settings()["theme"], "aurora")
        self.assertEqual(reloaded.settings()["animation_intensity"], 120)
        self.assertEqual(reloaded.stats()["launches_today"], 3)
        self.assertEqual(reloaded.stats()["total_launches"], 3)

    def test_broken_config_is_backed_up(self):
        path = Path(self.tmp.name) / "config.json"
        path.write_text("{broken json", encoding="utf-8")
        store = ConfigStore(path)
        self.assertEqual(store.apps(), [])
        backups = list(Path(self.tmp.name).glob("config.broken-*.json"))
        self.assertEqual(len(backups), 1)

    def test_batch_process_auto_empty(self):
        app = normalize_app({"name": "Скрипт", "path": r"C:\temp\run.bat"})
        self.assertEqual(app["process"], "")
        self.assertFalse(normalize_app({"name": "Без флага", "path": r"C:\x.exe"})["pinned"])
        self.assertFalse(normalize_scenario({"actions": [{"app_id": "x", "action": "invalid", "delay": -3}]})["actions"][0]["action"] == "invalid")
        self.assertEqual(normalize_scenario({"actions": [{"app_id": "x", "action": "launch", "delay": 500}]})["actions"][0]["delay"], 60.0)

    def test_pin_and_reorder_apps(self):
        a = self.store.add_app({"name": "A", "path": r"C:\a.exe", "process": "a.exe"})
        b = self.store.add_app({"name": "B", "path": r"C:\b.exe", "process": "b.exe"})
        c = self.store.add_app({"name": "C", "path": r"C:\c.exe", "process": "c.exe"})
        pinned = self.store.set_pinned(c["id"], True)
        self.assertTrue(pinned["pinned"])
        self.assertEqual([x["name"] for x in self.store.apps()], ["C", "A", "B"])
        self.assertTrue(self.store.reorder_apps([b["id"], c["id"], a["id"]]))
        self.assertEqual([x["name"] for x in self.store.apps()], ["C", "B", "A"])
        self.assertFalse(self.store.reorder_apps([a["id"], b["id"]]))
        self.assertEqual([x["name"] for x in self.store.apps()], ["C", "B", "A"])
        self.store.set_pinned(c["id"], False)
        self.assertEqual([x["name"] for x in self.store.apps()], ["C", "B", "A"])
        self.assertFalse(self.store.get_app(c["id"])["pinned"])
        reloaded = ConfigStore(Path(self.tmp.name) / "config.json")
        self.assertEqual([x["name"] for x in reloaded.apps()], ["C", "B", "A"])


class BackupAndDiagnosticsTests(unittest.TestCase):
    def test_backup_export_import_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            with mock.patch.object(backup, "data_dir", return_value=data), \
                    mock.patch.object(themes, "themes_dir", return_value=data / "themes"):
                source = ConfigStore(root / "source.json")
                app = source.add_app({"name": "OBS Studio", "path": r"C:\obs\obs64.exe", "process": "obs64.exe", "pinned": True})
                source.add_scenario({"name": "Стрим", "actions": [{"app_id": app["id"], "action": "launch", "delay": 0}]})
                source.update_settings(theme="aurora")
                theme = themes.make_custom_copy(themes.BUILTIN_THEMES[0], "Моя тема")
                themes.save_custom_theme(theme)
                archive = backup.export_backup(root / "backup.json", source)
                payload = json.loads(archive.read_text(encoding="utf-8"))
                self.assertEqual(payload["format"], backup.BACKUP_FORMAT)
                self.assertEqual(len(payload["themes"]), 1)

                target = ConfigStore(root / "target.json")
                target.add_app({"name": "Старое", "path": r"C:\old.exe", "process": "old.exe"})
                target.update_settings(theme="slotar-neon", window={"x": 11, "y": 22, "w": 1000, "h": 700, "maximized": False})
                result = backup.import_backup(archive, target)
                self.assertEqual(result["apps"], 1)
                self.assertEqual(result["scenarios"], 1)
                self.assertEqual(result["themes"], 1)
                self.assertEqual(target.apps()[0]["name"], "OBS Studio")
                self.assertTrue(target.apps()[0]["pinned"])
                self.assertEqual(target.settings()["theme"], "aurora")
                self.assertEqual(target.settings()["window"]["x"], 11)
                self.assertTrue(Path(result["auto_backup"]).exists())
                self.assertTrue(any(Path(result["auto_backup"]).parent.glob("config-before-import-*.json")))
                reloaded = ConfigStore(root / "target.json")
                self.assertEqual(reloaded.apps()[0]["name"], "OBS Studio")

                broken = root / "broken.json"
                broken.write_text('{"format": "other"}', encoding="utf-8")
                with self.assertRaises(backup.BackupError):
                    backup.import_backup(broken, target)

    def test_diagnostics_report_and_hang_dump(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp) / "logs"
            logs.mkdir(parents=True)
            (logs / "slotar.log").write_text("2026-12-19 [INFO] тестовая запись\n", encoding="utf-8")
            store = ConfigStore(Path(tmp) / "config.json")
            store.add_app({"name": "Тест", "path": r"C:\test.exe", "process": "test.exe"})
            with mock.patch.object(diagnostics, "logs_dir", return_value=logs), \
                    mock.patch.object(diagnostics, "data_dir", return_value=Path(tmp)), \
                    mock.patch.object(loglib, "logs_dir", return_value=logs):
                loglib.set_activity(operation="запуск приложения", app="Тест", detail="test.exe")
                loglib.note_ui_gap(3.5)
                hang = loglib.write_hang_report("Проверка зависания", window_title="Slotar")
                self.assertIsNotNone(hang)
                self.assertTrue(hang.exists())
                dump = json.loads(hang.read_text(encoding="utf-8"))
                self.assertEqual(dump["activity"]["operation"], "запуск приложения")
                loglib.clear_activity()
                report = diagnostics.collect_report(store)
                self.assertTrue(report.exists())
                with zipfile.ZipFile(report) as archive:
                    names = set(archive.namelist())
                    self.assertIn("report.txt", names)
                    self.assertIn("slotar.log", names)
                    self.assertTrue(any(name.startswith("hang-") for name in names))
                    text = archive.read("report.txt").decode("utf-8")
                    self.assertIn("Тест", text)
                    self.assertIn("Проверка зависания", text)
                    self.assertIn("Стеки потоков", text)


class AutoclickerAndEffectsTests(unittest.TestCase):
    def test_parse_hotkey(self):
        self.assertEqual(autoclicker.parse_hotkey("F6"), (0, 0x75))
        self.assertEqual(autoclicker.parse_hotkey("Ctrl+Shift+A"), (autoclicker.MOD_CONTROL | autoclicker.MOD_SHIFT, ord("A")))
        self.assertEqual(autoclicker.parse_hotkey("Alt+1"), (autoclicker.MOD_ALT, ord("1")))
        with self.assertRaises(ValueError):
            autoclicker.parse_hotkey("")
        with self.assertRaises(ValueError):
            autoclicker.parse_hotkey("Ctrl+F99")

    def test_autoclicker_clicks_and_stops(self):
        events: list[int] = []
        moves: list[tuple[int, int]] = []
        clicker = autoclicker.Autoclicker(click_func=events.append, move_func=lambda x, y: moves.append((x, y)))
        clicker.start(interval_ms=10, button="left", mode="point", point=(120, 240))
        time.sleep(0.12)
        self.assertTrue(clicker.running)
        clicker.stop()
        self.assertFalse(clicker.running)
        self.assertGreater(clicker.count, 2)
        self.assertIn(autoclicker.MOUSEEVENTF_LEFTDOWN, events)
        self.assertIn(autoclicker.MOUSEEVENTF_LEFTUP, events)
        self.assertGreaterEqual(len(moves), 1)
        self.assertEqual(moves[0], (120, 240))

    def test_background_presets_available(self):
        from ui import effects

        ids = [pid for pid, _ in effects.BACKGROUND_PRESETS]
        names = [name for _, name in effects.BACKGROUND_PRESETS]
        self.assertGreaterEqual(len(ids) - 1, 20)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(names), len(set(names)))
        for pid in ids:
            if pid == "static":
                continue
            self.assertTrue(hasattr(effects.AnimatedBackground, f"_draw_{pid}"), pid)

    def test_new_defaults_present(self):
        store = ConfigStore(Path(tempfile.gettempdir()) / f"slotar-defaults-{os.getpid()}.json")
        try:
            s = store.settings()
            self.assertEqual(s["autoclicker_hotkey"], "F6")
            self.assertFalse(s["animation_enabled"])
            self.assertEqual(s["animation_preset"], "static")
            self.assertFalse(s["animation_snow"])
            self.assertFalse(s["animation_garland"])
            self.assertTrue(s["animation_transitions"])
            self.assertEqual(s["autoclicker"]["interval"], 100)
            self.assertEqual(s["tile_style"], "solid")
            self.assertEqual(s["tile_opacity"], 100)
            self.assertEqual(s["sidebar_position"], "left")
            self.assertEqual(len(s["page_bindings"]), 7)
            self.assertEqual(s["page_bindings"]["monitoring"], "Ctrl+4")
            self.assertEqual(s["soundpad"], [])
        finally:
            try:
                store.path.unlink()
            except OSError:
                pass

    def test_tile_styles_and_new_black_themes(self):
        from ui import appearance

        solid = appearance.tile_stylesheet(themes.BUILTIN_THEMES[0], "solid", 100)
        blur = appearance.tile_stylesheet(themes.BUILTIN_THEMES[0], "blur", 60)
        self.assertIn("rgba(", solid)
        self.assertIn("rgba(", blur)
        self.assertNotEqual(solid, blur)
        ids = {t["id"] for t in themes.BUILTIN_THEMES}
        self.assertGreaterEqual(len(themes.BUILTIN_THEMES), 19)
        for theme_id in ("obsidian-cyan", "obsidian-violet", "obsidian-amber", "obsidian-lime", "obsidian-rose", "obsidian-gold", "obsidian-ice", "obsidian-crimson", "obsidian-teal"):
            self.assertIn(theme_id, ids)
        for theme in themes.BUILTIN_THEMES:
            self.assertEqual(set(theme["colors"].keys()), set(themes.COLOR_KEYS))
            themes.resolve_colors(theme)

    def test_monitor_snapshot_is_fast(self):
        monitor.get_monitor_snapshot.__globals__["_SNAPSHOT"]["ts"] = 0.0
        with mock.patch.object(monitor.psutil, "swap_memory", side_effect=AssertionError("swap_memory must not be called")):
            snap = monitor.get_monitor_snapshot(force=True)
        for key in ("cpu_total", "cpu_per_core", "ram_total", "ram_percent", "swap_percent", "uptime", "disks"):
            self.assertIn(key, snap)
        self.assertGreater(len(snap["cpu_per_core"]), 0)
        self.assertGreater(snap["ram_total"], 0)
        self.assertIn("МБ", monitor.format_bytes(1024 * 1024))

    def test_app_launches_are_counted_per_app(self):
        path = Path(tempfile.gettempdir()) / f"slotar-launches-{os.getpid()}.json"
        store = ConfigStore(path)
        try:
            store.register_launches(2, app_ids=["a", "b"])
            store.register_launches(1, app_ids=["a"])
            stats = store.stats()
            self.assertEqual(stats["total_launches"], 3)
            self.assertEqual(stats["app_launches"]["a"], 2)
            self.assertEqual(stats["app_launches"]["b"], 1)
        finally:
            try:
                path.unlink()
            except OSError:
                pass

    def test_read_temperatures_from_sensors(self):
        class Entry:
            def __init__(self, current):
                self.current = current

        with mock.patch.object(monitor.psutil, "sensors_temperatures", return_value={"coretemp": [Entry(48), Entry(57)]}, create=True), \
                mock.patch.object(monitor.os, "name", "posix"):
            temps = monitor.read_temperatures()
        self.assertEqual(temps, [{"name": "coretemp", "temp": 57.0}])

    def test_network_speed_uses_counter_delta(self):
        monitor._NET.update({"ts": 0.0, "sent": None, "recv": None, "sent_ps": 0.0, "recv_ps": 0.0})
        first = mock.Mock(bytes_sent=1000, bytes_recv=2000)
        second = mock.Mock(bytes_sent=1600, bytes_recv=4200)
        with mock.patch.object(monitor.psutil, "net_io_counters", return_value=first):
            self.assertEqual(monitor._network_speed(10.0), (0.0, 0.0))
        with mock.patch.object(monitor.psutil, "net_io_counters", return_value=second):
            self.assertEqual(monitor._network_speed(11.0), (600.0, 2200.0))
        self.assertIn("/с", monitor.format_speed(1536))

    def test_read_gpu_info_parses_nvidia_smi(self):
        from types import SimpleNamespace as NS

        ok = NS(
            returncode=0,
            stdout="NVIDIA GeForce RTX 3060, 52, 37, 2048, 12288, 1800, 2100\n",
        )
        with mock.patch.object(monitor.shutil, "which", return_value="nvidia-smi"), \
                mock.patch.object(monitor.subprocess, "run", return_value=ok):
            info = monitor.read_gpu_info()
        self.assertEqual(info["name"], "NVIDIA GeForce RTX 3060")
        self.assertEqual(info["temp"], 52.0)
        self.assertEqual(info["utilization"], 37.0)
        self.assertEqual(info["clock"], 1800.0)
        self.assertEqual(int(info["memory_total"]), 12288 * 1024 * 1024)
        with mock.patch.object(monitor.shutil, "which", return_value=None):
            self.assertIsNone(monitor.read_gpu_info())

    def test_read_top_processes_sorted_by_memory(self):
        import contextlib
        from types import SimpleNamespace as NS

        class FakeProc:
            def __init__(self, pid, name, cpu, rss):
                self.pid = pid
                self._name = name
                self._cpu = cpu
                self._rss = rss

            def oneshot(self):
                return contextlib.nullcontext()

            def name(self):
                return self._name

            def cpu_percent(self, interval=None):
                return self._cpu

            def memory_info(self):
                return NS(rss=self._rss)

        procs = {
            10: FakeProc(10, "small.exe", 10.0, 1024),
            20: FakeProc(20, "big.exe", 50.0, 500_000),
            30: FakeProc(30, "mid.exe", 5.0, 200_000),
        }
        monitor._PROC_CACHE.clear()
        try:
            with mock.patch.object(monitor.psutil, "pids", return_value=[10, 20, 30]), \
                    mock.patch.object(monitor.psutil, "cpu_count", return_value=4), \
                    mock.patch.object(monitor.psutil, "Process", side_effect=lambda pid: procs[pid]):
                rows = monitor.read_top_processes(2)
        finally:
            monitor._PROC_CACHE.clear()
        self.assertEqual([row["name"] for row in rows], ["big.exe", "mid.exe"])
        self.assertEqual(rows[0]["memory"], 500_000)
        self.assertAlmostEqual(rows[0]["cpu"], 50.0 / 4.0)


class ProcessMonitoringTests(unittest.TestCase):
    def setUp(self):
        processes.invalidate_snapshot()

    def tearDown(self):
        processes.invalidate_snapshot()

    def test_snapshot_is_cheap_and_cached(self):
        class FakeProc:
            def __init__(self, pid, name):
                self.info = {"pid": pid, "name": name}

        fake_iter = mock.Mock(return_value=[FakeProc(101, "Demo.EXE"), FakeProc(102, "demo.exe"), FakeProc(103, "other.exe")])
        with mock.patch.object(processes.psutil, "process_iter", fake_iter):
            snap = processes.get_snapshot(force=True)
            again = processes.get_snapshot()
        self.assertEqual(snap["demo.exe"]["pids"], [101, 102])
        self.assertEqual(snap["other.exe"]["pids"], [103])
        self.assertIs(snap, again)
        self.assertEqual(fake_iter.call_count, 1)
        self.assertEqual(fake_iter.call_args.args[0], ["pid", "name"])

    def test_app_state_sums_memory_and_earliest_start(self):
        class FakeProc:
            def __init__(self, pid, name):
                self.info = {"pid": pid, "name": name}

        class FakePsutilProc:
            def __init__(self, pid):
                self.pid = pid

            def create_time(self):
                return 100.0 if self.pid == 1 else 200.0

            def memory_info(self):
                return mock.Mock(rss=10 * 1024 * 1024 if self.pid == 1 else 5 * 1024 * 1024)

        with mock.patch.object(processes.psutil, "process_iter", return_value=[FakeProc(1, "demo.exe"), FakeProc(2, "demo.exe")]), \
                mock.patch.object(processes.psutil, "Process", side_effect=FakePsutilProc):
            state = processes.app_state({"process": "demo.exe"})
        self.assertTrue(state["running"])
        self.assertEqual(state["pids"], [1, 2])
        self.assertAlmostEqual(state["rss_mb"], 15.0, places=2)
        self.assertEqual(state["since"], 100.0)

    def test_marker_prefetch_is_non_blocking(self):
        tracker = processes.ProcessTracker(Path(_TMP) / "runtime-test.json")
        with mock.patch.object(tracker, "_scan_markers", return_value={"app-1": [42]}) as scan:
            tracker.prefetch_marks(["app-1"])
            self.assertIsNotNone(tracker._mark_cache.get("app-1"))
            for _ in range(100):
                if not (tracker._scan_thread and tracker._scan_thread.is_alive()):
                    break
                import time
                time.sleep(0.02)
            self.assertEqual(tracker.marked_pids("app-1"), [42])
            self.assertGreaterEqual(scan.call_count, 1)


class ThemeTests(unittest.TestCase):
    def test_ten_builtin_themes_with_valid_colors(self):
        self.assertGreaterEqual(len(themes.BUILTIN_THEMES), 10)
        ids = set()
        for theme in themes.BUILTIN_THEMES:
            self.assertNotIn(theme["id"], ids)
            ids.add(theme["id"])
            for key in themes.COLOR_KEYS:
                self.assertRegex(theme["colors"][key], r"^#[0-9a-f]{6}$")
            self.assertNotIn("animation", theme)
            self.assertNotIn("description", theme)
            resolved = themes.resolve_colors(theme)
            self.assertIn("accent_hover", resolved)
            self.assertIn("panel_hover", resolved)

    def test_roundtrip_custom_theme(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(themes, "themes_dir", return_value=Path(tmp)):
            source = themes.make_custom_copy(themes.BUILTIN_THEMES[0], "Моя тема")
            source["colors"]["accent"] = "#00ffaa"
            saved = themes.save_custom_theme(source)
            self.assertTrue(saved["id"].startswith("custom-"))
            loaded = themes.get_theme(saved["id"])
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["colors"]["accent"], "#00ffaa")
            self.assertEqual(loaded["name"], "Моя тема")
            self.assertTrue(themes.delete_custom_theme(saved["id"]))
            self.assertIsNone(themes.get_theme(saved["id"]))
            self.assertFalse(themes.delete_custom_theme("slotar-neon"))

    def test_custom_themes_are_listed_first(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(themes, "themes_dir", return_value=Path(tmp)):
            older = themes.make_custom_copy(themes.BUILTIN_THEMES[0], "Старая")
            older["created_at"] = 1000.0
            older = themes.save_custom_theme(older)
            newer = themes.make_custom_copy(themes.BUILTIN_THEMES[1], "Новая")
            newer["created_at"] = 2000.0
            newer = themes.save_custom_theme(newer)
            listed = themes.all_themes()
            self.assertEqual([t["id"] for t in listed[:2]], [newer["id"], older["id"]])
            custom_count = sum(1 for t in listed if t.get("custom"))
            self.assertEqual(custom_count, 2)
            self.assertTrue(all(t.get("custom") for t in listed[:custom_count]))
            self.assertTrue(all(not t.get("custom") for t in listed[custom_count:]))

    def test_export_import_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(themes, "themes_dir", return_value=Path(tmp) / "themes"):
            path = Path(tmp) / "theme.json"
            themes.export_theme(themes.BUILTIN_THEMES[3], path)
            imported = themes.import_theme(path)
            self.assertNotEqual(imported["id"], themes.BUILTIN_THEMES[3]["id"])
            saved = themes.save_custom_theme(imported)
            self.assertTrue(saved["id"].startswith("custom-"))
            with self.assertRaises(ValueError):
                themes.normalize_theme({"name": "Bad", "colors": {"bg": "red"}})

    def test_radius_limit(self):
        data = themes.make_custom_copy(themes.BUILTIN_THEMES[0], "Limits")
        data["radius"] = 999
        normalized = themes.normalize_theme(data)
        self.assertEqual(normalized["radius"], 28)
        self.assertNotIn("bg_opacity", normalized)


class ScenarioExecutionTests(unittest.TestCase):
    def test_sequence_respects_order_delays_and_skips_running(self):
        apps = {
            "a": {"id": "a", "name": "A", "path": "a.exe", "process": "a.exe"},
            "b": {"id": "b", "name": "B", "path": "b.exe", "process": "b.exe"},
        }
        scenario = {
            "actions": [
                {"app_id": "a", "action": "launch", "delay": 0.2},
                {"app_id": "missing", "action": "launch", "delay": 0},
                {"app_id": "b", "action": "close", "delay": 0},
            ]
        }
        calls: list[tuple] = []

        def fake_state(app, tracker=None, use_marker=False):
            return {"running": False}

        def fake_launch(app, tracker=None):
            calls.append(("launch", app["id"]))

        def fake_close(app, tracker=None, soft=True):
            calls.append(("close", app["id"], soft))

        with mock.patch.object(scenarios, "app_state", side_effect=fake_state), \
             mock.patch.object(scenarios, "launch_app", side_effect=fake_launch), \
             mock.patch.object(scenarios, "close_app", side_effect=fake_close), \
             mock.patch("time.sleep") as sleep:
            result = scenarios.execute_scenario_actions(scenario, apps)
        self.assertEqual(result["launched"], ["a"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("не найдено", result["errors"][0])
        self.assertEqual([c[0] for c in calls], ["launch", "close"])
        sleep.assert_called_once_with(0.2)

    def test_already_running_launch_not_duplicated(self):
        apps = {"a": {"id": "a", "name": "A", "path": "a.exe", "process": "a.exe"}}
        scenario = {"actions": [{"app_id": "a", "action": "launch", "delay": 0}]}
        with mock.patch.object(scenarios, "app_state", return_value={"running": True}), \
             mock.patch.object(scenarios, "launch_app") as launch:
            result = scenarios.execute_scenario_actions(scenario, apps)
        launch.assert_not_called()
        self.assertEqual(result["launched"], [])
        self.assertEqual(result["executed"], 1)


class SoundpadTests(unittest.TestCase):
    def test_normalize_soundpad(self):
        from core.soundpad import normalize_sounds

        items = normalize_sounds(
            [
                {"id": "a", "name": "Первый", "path": r"C:\sounds\a.wav", "hotkey": "F6"},
                {"id": "a", "name": "Дубль", "path": r"C:\sounds\b.wav"},
                {"name": "", "path": r"C:\sounds\chimes.wav"},
                {"path": ""},
                "bad",
            ]
        )
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["name"], "Первый")
        self.assertEqual(items[0]["hotkey"], "F6")
        self.assertEqual(items[1]["name"], "chimes")
        self.assertTrue(items[1]["id"].startswith("sound-"))

    def test_virtual_input_matching_and_physical_rejection(self):
        from core.soundpad import is_virtual_audio_name, matching_virtual_output

        outputs = [
            "Динамики (ME6S)",
            "Наушники (2- Temple)",
            "CABLE Input (VB-Audio Virtual Cable)",
        ]
        self.assertEqual(
            matching_virtual_output("CABLE Output (VB-Audio Virtual Cable)", outputs),
            "CABLE Input (VB-Audio Virtual Cable)",
        )
        self.assertIsNone(matching_virtual_output("Микрофон (2- Temple)", outputs))
        self.assertTrue(is_virtual_audio_name("CABLE Output (VB-Audio Virtual Cable)"))
        self.assertFalse(is_virtual_audio_name("Микрофон (2- Temple)"))

    def test_adjacent_sound_navigation(self):
        from core.soundpad import adjacent_sound_id

        sounds = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
        self.assertEqual(adjacent_sound_id(sounds, "a", 1), "b")
        self.assertEqual(adjacent_sound_id(sounds, "c", 1), "a")
        self.assertEqual(adjacent_sound_id(sounds, "a", -1), "c")
        self.assertEqual(adjacent_sound_id(sounds, "b", -1), "a")
        self.assertEqual(adjacent_sound_id(sounds, "", 1), "a")
        self.assertEqual(adjacent_sound_id(sounds, "", -1), "c")
        self.assertEqual(adjacent_sound_id([], "a", 1), "")


class CatalogTests(unittest.TestCase):
    def test_builtin_catalog_matches_repository_file(self):
        repo_data = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
        builtin = catalog_core.normalize_catalog(catalog_core.BUILTIN_CATALOG)
        remote = catalog_core.normalize_catalog(repo_data)
        self.assertEqual(remote, builtin)
        self.assertGreaterEqual(len(builtin["items"]), 10)
        ids = [item["id"] for item in builtin["items"]]
        self.assertEqual(len(ids), len(set(ids)))
        for item in builtin["items"]:
            self.assertTrue(item["name"])
            self.assertTrue(item["url"].startswith("https://"))

    def test_normalize_catalog_skips_bad_entries(self):
        result = catalog_core.normalize_catalog(
            {
                "updated": "2026-12-20",
                "items": [
                    {"name": "Good App", "url": "javascript:alert(1)", "keywords": ["Good"]},
                    {"name": "Good App", "url": "https://example.com"},
                    {"name": "", "url": "https://example.org"},
                    "bad",
                ],
            }
        )
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["url"], "")
        self.assertEqual(result["items"][0]["keywords"], ["Good"])

    def test_new_items_computed_by_date(self):
        from datetime import date

        self.assertTrue(catalog_core.is_new_item({"added": "2026-12-18"}, date(2026, 12, 20)))
        self.assertFalse(catalog_core.is_new_item({"added": "2026-09-10"}, date(2026, 12, 20)))
        self.assertFalse(catalog_core.is_new_item({"added": "invalid"}, date(2026, 12, 20)))
        self.assertFalse(catalog_core.is_new_item({}, date(2026, 12, 20)))

    def test_fetch_catalog_uses_response_and_cache(self):
        payload = json.dumps(
            {
                "updated": "2026-12-21",
                "items": [{"id": "demo", "name": "Demo", "url": "https://example.com", "added": "2026-12-20"}],
            }
        ).encode("utf-8")

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return payload

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "catalog.json"
            with mock.patch.object(catalog_core, "catalog_cache_file", return_value=cache_file):
                opened = []

                def fake_open(request, timeout=0):
                    opened.append((request.full_url, timeout))
                    return Response()

                catalog = catalog_core.fetch_catalog(timeout=3.0, opener=fake_open)
                self.assertEqual(catalog["updated"], "2026-12-21")
                self.assertEqual(catalog["items"][0]["name"], "Demo")
                self.assertEqual(opened[0][0], catalog_core.CATALOG_URL)
                self.assertEqual(opened[0][1], 3.0)
                self.assertTrue(cache_file.exists())
                with mock.patch.object(catalog_core, "cache_dir", return_value=Path(tmp)):
                    loaded = catalog_core.load_cached_catalog()
                self.assertEqual(loaded["items"][0]["name"], "Demo")


class AutostartTests(unittest.TestCase):
    def test_task_xml_contains_required_settings(self):
        xml = autostart.build_task_xml()
        self.assertIn("<LogonTrigger>", xml)
        self.assertIn("<RunLevel>HighestAvailable</RunLevel>", xml)
        self.assertIn("--autostart", xml)
        self.assertIn("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", xml)
        self.assertIn("<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>", xml)
        self.assertIn("Slotar Autostart", autostart.TASK_NAME)

    def test_target_command_has_autostart_flag(self):
        self.assertIn("--autostart", autostart.target_command())


class InstallerTests(unittest.TestCase):
    def test_postinstall_launch_keeps_admin_rights(self):
        text = (ROOT / "installer" / "Slotar.iss").read_text(encoding="utf-8")
        lines = [line.strip() for line in text.splitlines() if line.strip().startswith("Filename:")]
        launch_lines = [line for line in lines if "MyAppExeName" in line and "postinstall" in line]
        self.assertEqual(len(launch_lines), 1)
        self.assertIn("runascurrentuser", launch_lines[0])
        restart_lines = [line for line in lines if "MyAppExeName" in line and "IsUpdateRestart" in line]
        self.assertEqual(len(restart_lines), 1)
        self.assertIn("runascurrentuser", restart_lines[0])

    def test_installer_bundles_and_installs_vb_cable_silently(self):
        text = (ROOT / "installer" / "Slotar.iss").read_text(encoding="utf-8")
        self.assertIn(r"..\native\vbcable\*", text)
        self.assertIn(r"{app}\native\vbcable", text)
        self.assertIn("VBCABLE_Setup_x64.exe", text)
        self.assertIn('"-i -h"', text)
        self.assertIn("NeedsVBCable", text)
        self.assertIn("runhidden", text)
        self.assertIn("CABLE Input", text)


class BuildTests(unittest.TestCase):
    def test_build_prepares_vb_cable_and_bundles_it(self):
        import build

        self.assertIn("vb-audio.com", build.VBCABLE_URL)
        self.assertTrue(hasattr(build, "prepare_vbcable_files"))
        self.assertTrue(hasattr(build, "VBCABLE_SHA256"))
        build_text = (ROOT / "build.py").read_text(encoding="utf-8")
        self.assertIn("prepare_vbcable_files()", build_text)
        self.assertIn("native/vbcable", build_text)
        self.assertIn("--add-data", build_text)
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("native/vbcable", gitignore)


class ReleaseScriptTests(unittest.TestCase):
    def test_bump_version(self):
        import release

        self.assertEqual(release.bump_version("1.0.0", "patch"), "1.0.1")
        self.assertEqual(release.bump_version("1.0.0", "minor"), "1.1.0")
        self.assertEqual(release.bump_version("1.9.9", "major"), "2.0.0")
        self.assertEqual(release.bump_version("1.2", "patch"), "1.2.1")
        self.assertEqual(release.version_key("1.10.0"), (1, 10, 0))
        self.assertGreater(release.version_key("1.10.0"), release.version_key("1.9.9"))

    def test_parse_github_slug(self):
        import release

        self.assertEqual(release.parse_github_slug("https://github.com/kaampoff/Slotar.git"), "kaampoff/Slotar")
        self.assertEqual(release.parse_github_slug("git@github.com:kaampoff/Slotar.git"), "kaampoff/Slotar")
        self.assertEqual(release.parse_github_slug("https://github.com/kaampoff/Slotar"), "kaampoff/Slotar")
        self.assertEqual(release.parse_github_slug("not a url"), "")

    def test_release_notes_keep_manual_text_and_strip_old_hash(self):
        import release

        digest = "c" * 64
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(release, "NOTES_FILE", Path(tmp) / "RELEASE_NOTES.md"):
            notes_file = Path(tmp) / "RELEASE_NOTES.md"
            notes_file.write_text("## Что нового\n\n- Новая функция\n", encoding="utf-8")
            self.assertIn("Новая функция", release.resolve_notes("git", "2.0.0", {}))
            notes_file.write_text(f"## Что нового\n\n- Новая функция\n\n---\nSHA256: {digest}\n", encoding="utf-8")
            notes = release.resolve_notes("git", "2.0.0", {})
            self.assertNotIn(digest, notes)
            self.assertIn("Новая функция", notes)


class SingleInstanceTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Именованный мьютекс Windows")
    def test_second_instance_is_rejected_until_first_releases(self):
        import uuid

        from core.single_instance import SingleInstance

        mutex = "Local\\Slotar.Test." + uuid.uuid4().hex
        server = "Slotar.Test." + uuid.uuid4().hex
        with mock.patch.dict(os.environ, {"SLOTAR_MUTEX_NAME": mutex, "SLOTAR_SERVER_NAME": server}):
            first = SingleInstance()
            second = SingleInstance()
            self.assertTrue(first.acquire())
            try:
                self.assertFalse(second.acquire())
                self.assertTrue(first.is_primary)
                self.assertFalse(second.is_primary)
            finally:
                first.release()
            self.assertTrue(second.acquire())
            second.release()


if __name__ == "__main__":
    unittest.main()
