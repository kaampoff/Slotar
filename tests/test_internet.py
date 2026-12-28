"""Тесты раздела «Интернет»: zapret (парсер bat, кэш стратегий, списки) и TgWsProxy."""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLOTAR_DATA_DIR", tempfile.mkdtemp(prefix="slotar-internet-tests-"))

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

from core import tgwsproxy, zapret  # noqa: E402

SAMPLE_BAT = """@echo off
chcp 65001 > nul
call service.bat load_game_filter
set "BIN=%~dp0bin\\"
set "LISTS=%~dp0lists\\"
cd /d %BIN%
start "zapret: %~n0" /min "%BIN%winws.exe" --wf-tcp=80,443,%GameFilterTCP% --wf-udp=443,%GameFilterUDP% ^
--filter-tcp=80 --hostlist="%LISTS%list-general.txt" --dpi-desync=fake,fakedsplit --dpi-desync-fakedsplit-pattern=0x00 --dpi-desync-fake-tls="%BIN%tls.bin" ^
--filter-tcp=443 --hostlist="%LISTS%list-general.txt" --dpi-desync=fake --dpi-desync-fake-tls=^! --new ^
--filter-udp=443 --dpi-desync=fake --dpi-desync-fake-quic=0x00000000
"""


def make_package(tmp: Path, *, bat_text: str = SAMPLE_BAT) -> Path:
    pkg = tmp / "zapret"
    (pkg / "bin").mkdir(parents=True)
    (pkg / "bin" / "winws.exe").write_bytes(b"")
    (pkg / "bin" / "tls.bin").write_bytes(b"tls")
    (pkg / "lists").mkdir()
    (pkg / "lists" / "list-general.txt").write_text("discord.com\n", encoding="utf-8")
    (pkg / "lists" / "list-google.txt").write_text("google.com\n", encoding="utf-8")
    (pkg / "lists" / "ipset-all.txt").write_text("203.0.113.113/32\n", encoding="utf-8")
    (pkg / "lists" / "ipset-all.txt.backup").write_text("198.51.100.0/24\n", encoding="utf-8")
    (pkg / "utils").mkdir()
    (pkg / "utils" / "targets.txt").write_text(
        'DiscordMain = "https://discord.com"\n'
        'DiscordGateway = "https://gateway.discord.gg/api/"\n'
        'CloudflareDNS1111 = "PING:1.1.1.1"\n'
        '# comment = "https://ignored.example"\n',
        encoding="utf-8",
    )
    (pkg / "general.bat").write_text(bat_text, encoding="utf-8")
    (pkg / "general (ALT2).bat").write_text(bat_text, encoding="utf-8")
    (pkg / "general (ALT10).bat").write_text(bat_text, encoding="utf-8")
    return pkg


class FakeProc:
    def __init__(self, pid: int = 1234) -> None:
        self.pid = pid
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 1

    def wait(self, timeout=None):
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class ZapretParserTests(unittest.TestCase):
    def test_extract_command_joins_caret_lines(self):
        command = zapret.extract_winws_command(SAMPLE_BAT)
        self.assertTrue(command.startswith('start "zapret: %~n0" /min "%BIN%winws.exe"'))
        self.assertNotIn("^\n", command)
        self.assertIn("--dpi-desync-fake-quic=0x00000000", command)

    def test_parse_expands_variables_and_caret(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = make_package(Path(tmp))
            args = zapret.parse_bat_strategy(
                SAMPLE_BAT,
                bin_dir=pkg / "bin",
                lists_dir=pkg / "lists",
                game_filter_tcp="1024-65535",
                game_filter_udp="12",
            )
            self.assertIn("--wf-tcp=80,443,1024-65535", args)
            self.assertIn("--wf-udp=443,12", args)
            self.assertIn(f"--hostlist={pkg / 'lists' / 'list-general.txt'}", args)
            self.assertIn("--dpi-desync-fake-tls=!", args)
            self.assertIn("--dpi-desync-fake-quic=0x00000000", args)
            self.assertIn("--dpi-desync-fake-tls=" + str(pkg / "bin" / "tls.bin"), args)
            self.assertIn("--dpi-desync-fakedsplit-pattern=0x00", args)
            zapret.validate_strategy_args(args)

    def test_parse_errors(self):
        with self.assertRaises(zapret.ZapretError):
            zapret.extract_winws_command("@echo off\necho nothing\n")
        with self.assertRaises(zapret.ZapretError):
            zapret.parse_bat_strategy(
                'start "" "%BIN%winws.exe" --hostlist="%UNKNOWN%foo"',
                bin_dir="C:/z/bin",
                lists_dir="C:/z/lists",
            )
        with self.assertRaises(zapret.ZapretError):
            zapret.parse_bat_strategy(
                'start "" "%BIN%winws.exe" --hostlist="%BIN%x.txt',
                bin_dir="C:/z/bin",
                lists_dir="C:/z/lists",
            )
        with self.assertRaises(zapret.ZapretError):
            zapret.parse_bat_strategy(
                'start "" "%BIN%winws.exe"',
                bin_dir="C:/z/bin",
                lists_dir="C:/z/lists",
            )

    def test_validate_accepts_inline_data_and_rejects_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a.txt").write_text("x", encoding="utf-8")
            zapret.validate_strategy_args(
                [
                    f"--hostlist={folder / 'a.txt'}",
                    "--dpi-desync-fakedsplit-pattern=0x00",
                    "--dpi-desync-fake-tls=!",
                    "--dpi-desync-fake-tls=!+10",
                    "--dpi-desync-fake-http=0x00000000",
                    "--hostlist-domains=discord.media",
                ]
            )
            with self.assertRaises(zapret.ZapretError):
                zapret.validate_strategy_args([f"--hostlist={folder / 'missing.txt'}"])
            with self.assertRaises(zapret.ZapretError):
                zapret.validate_strategy_args(["--dpi-desync-fake-tls=missing.bin"])
            with self.assertRaises(zapret.ZapretError):
                zapret.validate_strategy_args(["--ipset=0x00"])

    def test_strategy_sort_key_is_numeric(self):
        names = ["general (ALT10).bat", "general.bat", "general (ALT2).bat", "general (ALT).bat"]
        ordered = sorted(names, key=zapret.strategy_sort_key)
        self.assertLess(ordered.index("general (ALT2).bat"), ordered.index("general (ALT10).bat"))
        self.assertEqual(ordered[-1], "general.bat")

    def test_read_game_filter_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            data = root / "data"
            self.assertEqual(zapret.read_game_filter(data, pkg), ("12", "12"))
            utils = data / "utils"
            utils.mkdir(parents=True)
            flag = utils / "game_filter.enabled"
            flag.write_text("mode=tcp\ntcp=1024-65535\nudp=2000-3000\n", encoding="utf-8")
            self.assertEqual(zapret.read_game_filter(data, pkg), ("1024-65535", "12"))
            flag.write_text("mode=all\ntcp=100-200\nudp= 300-400 \n", encoding="utf-8")
            self.assertEqual(zapret.read_game_filter(data, pkg), ("100-200", "300-400"))
            flag.write_text("mode=udp\nudp=1024-65535\n", encoding="utf-8")
            self.assertEqual(zapret.read_game_filter(data, pkg), ("12", "1024-65535"))
            flag.write_text("mode=all\ntcp=bad\nudp=bad\n", encoding="utf-8")
            self.assertEqual(zapret.read_game_filter(data, pkg), ("1024-65535", "1024-65535"))

    def test_parse_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "targets.txt"
            path.write_text(
                'DiscordMain = "https://discord.com"\n'
                'DiscordGateway = "https://gateway.discord.gg/api/"\n'
                'CloudflareDNS1111 = "PING:1.1.1.1"\n'
                'Empty = ""\n'
                '# comment = "https://ignored.example"\n',
                encoding="utf-8",
            )
            targets = zapret.parse_targets(path)
            by_name = {t.name: t for t in targets}
            self.assertEqual(set(by_name), {"DiscordMain", "DiscordGateway", "CloudflareDNS1111"})
            self.assertEqual(by_name["DiscordMain"].ping, "discord.com")
            self.assertEqual(by_name["DiscordGateway"].ping, "gateway.discord.gg")
            self.assertEqual(by_name["CloudflareDNS1111"].url, "")
            self.assertEqual(by_name["CloudflareDNS1111"].ping, "1.1.1.1")
            self.assertEqual(zapret.parse_targets(Path(tmp) / "none.txt"), [])


class ZapretCacheTests(unittest.TestCase):
    def test_select_best_and_cache_roundtrip(self):
        results = [
            zapret.StrategyResult(name="a.bat", started=True, ok=3, ping_ok=1, errors=2),
            zapret.StrategyResult(name="b.bat", started=True, ok=3, ping_ok=2),
            zapret.StrategyResult(name="c.bat", started=False, ok=12, ping_ok=9, error="fail"),
        ]
        best = zapret.select_best(results)
        self.assertIsNotNone(best)
        self.assertEqual(best.name, "b.bat")
        cache = zapret.build_cache(results, now=1000.0)
        self.assertEqual(cache["best"], "b.bat")
        self.assertEqual(cache["updated_at"], 1000.0)
        self.assertEqual(len(cache["results"]), 3)
        restored = zapret.parse_cache(cache)
        self.assertEqual(restored["best"], "b.bat")
        self.assertEqual(restored["results"][1]["ping_ok"], 2)
        self.assertEqual(zapret.parse_cache("garbage")["results"], [])
        self.assertIsNone(zapret.select_best([zapret.StrategyResult(name="x", started=False, ok=5)]))

    def test_choose_strategy_and_staleness(self):
        available = ["general.bat", "general (ALT13).bat"]
        self.assertEqual(zapret.choose_strategy({"best": "general.bat"}, available), "general.bat")
        self.assertEqual(zapret.choose_strategy({"best": "gone.bat"}, available), zapret.DEFAULT_STRATEGY)
        self.assertEqual(zapret.choose_strategy({}, ["general.bat"]), "general.bat")
        self.assertEqual(zapret.choose_strategy({}, []), "")
        now = 1_000_000.0
        self.assertFalse(zapret.cache_is_stale({"updated_at": now - 8 * 86400}, 0, now=now))
        self.assertFalse(zapret.cache_is_stale({"updated_at": now - 6 * 86400}, 7, now=now))
        self.assertTrue(zapret.cache_is_stale({"updated_at": now - 8 * 86400}, 7, now=now))
        self.assertTrue(zapret.cache_is_stale({}, 7, now=now))


class ZapretControllerTests(unittest.TestCase):
    def test_ensure_lists_and_user_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            lists = ctrl.ensure_lists()
            self.assertEqual(lists, root / "data" / "lists")
            self.assertTrue((lists / "list-general.txt").is_file())
            self.assertTrue((lists / "ipset-all.txt").is_file())
            self.assertTrue((lists / "ipset-all.txt.backup").is_file())
            # Пользовательские файлы и ipset-all не перезаписываются при повторном вызове.
            (lists / "list-general-user.txt").write_text("my.example\n", encoding="utf-8")
            (lists / "ipset-all.txt").write_text("192.0.2.0/24\n", encoding="utf-8")
            (lists / "list-general.txt").write_text("changed\n", encoding="utf-8")
            ctrl.ensure_lists()
            # Пока контроллер жив, статические и пользовательские списки и ipset не перезаписываются.
            self.assertEqual((lists / "list-general-user.txt").read_text(encoding="utf-8"), "my.example\n")
            self.assertEqual((lists / "ipset-all.txt").read_text(encoding="utf-8"), "192.0.2.0/24\n")
            self.assertEqual((lists / "list-general.txt").read_text(encoding="utf-8"), "changed\n")
            # При следующем запуске (новый контроллер) статические списки обновляются из пакета,
            # а пользовательские и ipset-all.txt остаются нетронутыми.
            ctrl2 = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            ctrl2.ensure_lists()
            self.assertEqual((lists / "list-general.txt").read_text(encoding="utf-8"), "discord.com\n")
            self.assertEqual((lists / "list-general-user.txt").read_text(encoding="utf-8"), "my.example\n")
            self.assertEqual((lists / "ipset-all.txt").read_text(encoding="utf-8"), "192.0.2.0/24\n")
            # Если каталог списков удалили, ensure_lists восстанавливает и статические, и ipset-all.
            import shutil

            shutil.rmtree(lists)
            ctrl.ensure_lists()
            self.assertEqual((lists / "list-general.txt").read_text(encoding="utf-8"), "discord.com\n")
            self.assertEqual((lists / "ipset-all.txt").read_text(encoding="utf-8"), "203.0.113.113/32\n")
            self.assertIn("domain.example.abc", (lists / "list-exclude-user.txt").read_text(encoding="utf-8"))

    def test_start_refuses_foreign_winws(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            with (
                mock.patch.object(zapret, "is_admin", return_value=True),
                mock.patch.object(
                    zapret,
                    "list_winws_processes",
                    return_value=[{"pid": 4321, "exe": r"C:\other\zapret\bin\winws.exe"}],
                ),
            ):
                ok, message = ctrl.start()
            self.assertFalse(ok)
            self.assertIn("Обнаружен другой winws.exe (PID 4321)", message)
            self.assertFalse(ctrl.is_running())

    def test_start_uses_best_cache_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            ctrl.save_cache({"best": "general (ALT2).bat", "updated_at": 1.0, "results": []})
            spawned: list[list[str]] = []

            def fake_spawn(exe, args, cwd=None):
                spawned.append([str(exe), *args])
                return FakeProc()

            with (
                mock.patch.object(zapret, "is_admin", return_value=True),
                mock.patch.object(zapret, "list_winws_processes", return_value=[]),
                mock.patch.object(zapret, "_spawn_winws", side_effect=fake_spawn),
                mock.patch.object(zapret, "READY_STABLE_SECONDS", 0.01),
            ):
                ok, message = ctrl.start()
                self.assertTrue(ok, message)
                self.assertEqual(ctrl.active_strategy(), "general (ALT2).bat")
                self.assertTrue(ctrl.is_running())
                self.assertEqual(len(spawned), 1)
                self.assertIn("--hostlist=" + str(ctrl.lists_dir() / "list-general.txt"), spawned[0])
                ctrl.stop()
                self.assertFalse(ctrl.is_running())
                self.assertEqual(ctrl.active_strategy(), "")

    def test_update_lists_replaces_ipset_and_restarts_strategy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            ctrl.ensure_lists()
            valid = "\n".join(f"10.{i // 256}.{i % 256}.0/24" for i in range(60)) + "\n"

            def fake_download(url, target, timeout=60.0):
                target.write_text(valid, encoding="utf-8")
                return True

            restarts: list[str] = []

            def fake_start(strategy=None):
                restarts.append(str(strategy or ""))
                return True, f"zapret запущен: {strategy}"

            proc = FakeProc()
            ctrl._proc = proc
            ctrl._active = "general (ALT2).bat"
            with (
                mock.patch.object(zapret, "_download_file", side_effect=fake_download),
                mock.patch.object(zapret, "list_winws_processes", return_value=[]),
                mock.patch.object(ctrl, "start", side_effect=fake_start),
            ):
                ok, message = ctrl.update_lists()
            self.assertTrue(ok, message)
            self.assertIn("60 адресов", message)
            self.assertIn("zapret запущен: general (ALT2).bat", message)
            self.assertEqual((ctrl.lists_dir() / "ipset-all.txt").read_text(encoding="utf-8"), valid)
            self.assertFalse((ctrl.lists_dir() / "ipset-all.download.txt").exists())
            self.assertEqual(restarts, ["general (ALT2).bat"])
            self.assertTrue(proc.terminated)

    def test_update_lists_restores_on_bad_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            ctrl.ensure_lists()
            before = (ctrl.lists_dir() / "ipset-all.txt").read_text(encoding="utf-8")
            restarts: list[str] = []

            def fake_download(url, target, timeout=60.0):
                target.write_text("<html>blocked</html>", encoding="utf-8")
                return True

            ctrl._proc = FakeProc()
            ctrl._active = "general.bat"
            with (
                mock.patch.object(zapret, "_download_file", side_effect=fake_download),
                mock.patch.object(zapret, "list_winws_processes", return_value=[]),
                mock.patch.object(
                    ctrl,
                    "start",
                    side_effect=lambda strategy=None: (restarts.append(str(strategy)), (True, "ok"))[1],
                ),
            ):
                ok, message = ctrl.update_lists()
            self.assertFalse(ok)
            self.assertIn("повреждённым", message)
            self.assertEqual((ctrl.lists_dir() / "ipset-all.txt").read_text(encoding="utf-8"), before)
            self.assertEqual(restarts, ["general.bat"])

    def test_update_lists_rejected_while_testing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            ctrl._test_running = True
            with mock.patch.object(zapret, "_download_file") as download:
                ok, message = ctrl.update_lists()
            self.assertFalse(ok)
            self.assertIn("Идёт проверка стратегий", message)
            download.assert_not_called()

    def test_cancel_keeps_restart_flag_and_stop_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            ctrl._test_running = True
            ctrl._test_restart = True
            ctrl.cancel_test()
            self.assertTrue(ctrl._cancel.is_set())
            self.assertTrue(ctrl._test_restart)
            with mock.patch.object(zapret, "list_winws_processes", return_value=[]):
                ctrl.stop()
            self.assertFalse(ctrl._test_restart)
            ctrl._cancel.clear()
            ctrl._test_running = True
            ctrl._test_restart = True
            with mock.patch.object(zapret, "list_winws_processes", return_value=[]):
                ctrl.shutdown()
            self.assertFalse(ctrl._test_restart)
            self.assertTrue(ctrl._cancel.is_set())
            self.assertFalse(ctrl.is_testing())

    def test_build_constants_are_pinned(self):
        import build

        self.assertEqual(build.ZAPRET_VERSION, "1.10.4")
        self.assertEqual(
            build.ZAPRET_SHA256,
            "291af673bd0238506f9548e0e94ca0abf244000f4c9a06960544fb01c5f97b34",
        )
        self.assertIn("utils/test zapret.ps1", build.ZAPRET_EXCLUDE)
        self.assertIn("utils/check_updates.enabled", build.ZAPRET_EXCLUDE)
        self.assertTrue(build._zapret_ready.__call__)

    def test_real_release_strategies_when_present(self):
        pkg = ROOT / "native" / "zapret"
        if not (pkg / "bin" / "winws.exe").is_file():
            self.skipTest("native/zapret не подготовлен (игнорируется git)")
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=Path(tmp) / "data")
            names = ctrl.strategies()
            self.assertGreaterEqual(len(names), 20)
            lists = ctrl.ensure_lists()
            tcp, udp = zapret.read_game_filter(ctrl.data_root(), pkg)
            for name in names:
                text = (pkg / name).read_text(encoding="utf-8-sig", errors="replace")
                args = zapret.parse_bat_strategy(
                    text, bin_dir=pkg / "bin", lists_dir=lists, game_filter_tcp=tcp, game_filter_udp=udp
                )
                zapret.validate_strategy_args(args)


class ZapretTestRunnerTests(unittest.TestCase):
    def test_run_test_sync_picks_best_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            data = root / "data"
            data.mkdir()
            targets = [zapret.Target(name="T", url="https://example.com")]
            spawned: list[FakeProc] = []
            scores = iter([5, 1, 3])
            progress: list[tuple[int, int, str, str]] = []

            def fake_spawn(exe, args, cwd=None):
                proc = FakeProc()
                spawned.append(proc)
                return proc

            def fake_checks(_targets, **_kwargs):
                return zapret.StrategyResult(name="", ok=next(scores))

            with (
                mock.patch.object(zapret, "_spawn_winws", side_effect=fake_spawn),
                mock.patch.object(zapret, "_wait_winws_ready", return_value=True),
                mock.patch.object(zapret, "run_target_checks", side_effect=fake_checks),
                mock.patch.object(zapret.time, "sleep"),
            ):
                summary = zapret.run_test_sync(
                    package_dir=pkg,
                    lists_dir=pkg / "lists",
                    data_root=data,
                    targets=targets,
                    progress_cb=lambda *args: progress.append(args),
                )
            names = [res.name for res in summary["results"]]
            self.assertEqual(names, ["general (ALT2).bat", "general (ALT10).bat", "general.bat"])
            self.assertEqual(summary["best"], "general (ALT2).bat")
            self.assertFalse(summary["cancelled"])
            self.assertEqual(len(spawned), 3)
            self.assertTrue(all(proc.terminated for proc in spawned))
            self.assertEqual(progress[-1], (3, 3, "general.bat", "general (ALT2).bat"))

    def test_run_test_sync_honours_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            cancel = threading.Event()
            cancel.set()
            with mock.patch.object(zapret, "_spawn_winws") as spawn:
                summary = zapret.run_test_sync(
                    package_dir=pkg,
                    lists_dir=pkg / "lists",
                    data_root=root,
                    targets=[],
                    cancel_event=cancel,
                )
            self.assertTrue(summary["cancelled"])
            self.assertEqual(summary["results"], [])
            spawn.assert_not_called()

    def test_start_test_saves_cache_and_cancelled_recovers_previous(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = make_package(root)
            ctrl = zapret.ZapretController(package_dir=pkg, data_root=root / "data")
            scores = iter([6, 2, 5])
            done = threading.Event()
            results: list[dict] = []

            def fake_checks(_targets, **_kwargs):
                return zapret.StrategyResult(name="", ok=next(scores))

            with (
                mock.patch.object(zapret, "is_admin", return_value=True),
                mock.patch.object(zapret, "list_winws_processes", return_value=[]),
                mock.patch.object(zapret, "_spawn_winws", side_effect=lambda *a, **k: FakeProc()),
                mock.patch.object(zapret, "_wait_winws_ready", return_value=True),
                mock.patch.object(zapret, "run_target_checks", side_effect=fake_checks),
                mock.patch.object(zapret.time, "sleep"),
            ):
                ok, message = ctrl.start_test(
                    restart_after=False,
                    done_cb=lambda res: (results.append(dict(res)), done.set()),
                )
                self.assertTrue(ok, message)
                self.assertTrue(done.wait(5.0), "проверка стратегий не завершилась")
            self.assertEqual(results[0].get("best"), "general (ALT2).bat")
            self.assertEqual(ctrl.load_cache()["best"], "general (ALT2).bat")
            self.assertFalse(ctrl.is_testing())

            # Отмена возвращает прежнюю запущенную стратегию.
            ctrl2 = zapret.ZapretController(package_dir=pkg, data_root=root / "data2")
            ctrl2._proc = FakeProc()
            ctrl2._active = "general.bat"
            started = threading.Event()
            done2 = threading.Event()
            results2: list[dict] = []
            restarted: list[str] = []

            def fake_run(**kwargs):
                started.set()
                cancel_event = kwargs["cancel_event"]
                while not cancel_event.is_set():
                    time.sleep(0.01)
                return {"cancelled": True, "best": "", "results": []}

            def fake_start(strategy=None):
                restarted.append(str(strategy or ""))
                return True, "restarted"

            with (
                mock.patch.object(zapret, "is_admin", return_value=True),
                mock.patch.object(zapret, "list_winws_processes", return_value=[]),
                mock.patch.object(zapret, "run_test_sync", side_effect=fake_run),
                mock.patch.object(ctrl2, "start", side_effect=fake_start),
            ):
                ok, message = ctrl2.start_test(
                    restart_after=True,
                    done_cb=lambda res: (results2.append(dict(res)), done2.set()),
                )
                self.assertTrue(ok, message)
                self.assertTrue(started.wait(3.0))
                ctrl2.cancel_test()
                self.assertTrue(done2.wait(5.0))
            self.assertEqual(restarted, ["general.bat"])
            self.assertTrue(results2[0]["cancelled"])
            self.assertTrue(results2[0]["restarted"])


class TgWsProxyCoreTests(unittest.TestCase):
    def test_normalize_secret_and_dc_and_config(self):
        self.assertEqual(tgwsproxy.normalize_secret("AB" * 16), "ab" * 16)
        generated = tgwsproxy.normalize_secret("not-hex")
        self.assertRegex(generated, r"^[0-9a-f]{32}$")
        self.assertEqual(tgwsproxy.normalize_dc_ip(["2: 149.154.167.220", "bad", "0:1.2.3.4", "4:1.2.3.4"]), [
            "2:149.154.167.220",
            "4:1.2.3.4",
        ])
        self.assertEqual(tgwsproxy.normalize_dc_ip([]), tgwsproxy.DEFAULT_DC_IP)
        cfg = tgwsproxy.normalize_config(
            {"host": "evil.example", "port": 99999, "secret": "abc", "buf_kb": 1, "pool_size": 999}
        )
        self.assertEqual(cfg["host"], "127.0.0.1")
        self.assertEqual(cfg["port"], 65535)
        self.assertRegex(cfg["secret"], r"^[0-9a-f]{32}$")
        self.assertEqual(cfg["buf_kb"], 4)
        self.assertEqual(cfg["pool_size"], 64)
        self.assertTrue(cfg["cfproxy"] and cfg["h2"])

    def test_proxy_url(self):
        link = tgwsproxy.proxy_url(
            {"host": "127.0.0.1", "port": 1443, "secret": "ab" * 16}
        )
        self.assertEqual(link, f"tg://proxy?server=127.0.0.1&port=1443&secret=dd{'ab' * 16}")

    def test_port_available_detects_busy_port(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            self.assertFalse(tgwsproxy.port_available("127.0.0.1", port))
        finally:
            listener.close()
        self.assertTrue(tgwsproxy.port_available("127.0.0.1", port))

    def test_core_version(self):
        self.assertEqual(tgwsproxy.core_version(), "1.12.0")

    def test_start_and_stop_in_process(self):
        if tgwsproxy.vendor_dir() is None:
            self.skipTest("vendor/tgwsproxy не найден")
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        ctrl = tgwsproxy.TgWsProxyController()
        cfg = tgwsproxy.normalize_config({"port": port, "cfproxy": False, "h2": False, "pool_size": 0})
        try:
            ok, message = ctrl.start(cfg)
            self.assertTrue(ok, message)
            self.assertTrue(ctrl.is_running())
            self.assertIn(f"port={port}", ctrl.link())
            self.assertFalse(tgwsproxy.port_available("127.0.0.1", port))
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass
        finally:
            ctrl.shutdown()
        self.assertFalse(ctrl.is_running())
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not tgwsproxy.port_available("127.0.0.1", port):
            time.sleep(0.05)
        self.assertTrue(tgwsproxy.port_available("127.0.0.1", port))


class FakeConfig:
    def __init__(self, internet: dict | None = None) -> None:
        self.data = {
            "internet": internet
            if internet is not None
            else {
                "zapret_autostart": False,
                "zapret_recheck_days": 7,
                "tgwsproxy_autostart": False,
                "tgwsproxy": {},
            }
        }

    def settings(self):
        return self.data

    def set_setting(self, key, value):
        self.data[key] = value


@unittest.skipIf(QApplication is None, "PySide6 недоступен")
class InternetUiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_internet_page_builds_and_saves_settings(self):
        from ui.pages.internet_page import InternetPage

        cfg = FakeConfig()
        page = InternetPage(cfg)
        try:
            self.assertTrue(page._proxy_link_edit.text().startswith("tg://proxy?server=127.0.0.1&port=1443&secret=dd"))
            self.assertEqual(len(page._proxy_secret_edit.text()), 32)
            self.assertEqual(page._recheck_spin.value(), 7)
            self.assertFalse(page._connect_btn.isEnabled())
            self.assertFalse(page._proxy_autostart_switch.isChecked())
            self.assertFalse(page._zapret_autostart_switch.isChecked())
            page._recheck_spin.setValue(3)
            self.assertEqual(cfg.settings()["internet"]["zapret_recheck_days"], 3)
            page._proxy_autostart_switch.setChecked(True)
            self.assertTrue(cfg.settings()["internet"]["tgwsproxy_autostart"])
            page._zapret_autostart_switch.setChecked(True)
            self.assertTrue(cfg.settings()["internet"]["zapret_autostart"])
            # apply_autostart при выключенных флагах не запускает фоновые операции.
            cfg2 = FakeConfig()
            page2 = InternetPage(cfg2)
            try:
                page2.apply_autostart()
                self.assertTrue(page2._startup_applied)
                self.assertFalse(page2._proxy_busy)
                self.assertFalse(page2._zapret_busy)
            finally:
                page2.shutdown()
        finally:
            page.shutdown()
        self.app.processEvents()

    def test_apply_autostart_starts_enabled_tools_once(self):
        from ui.pages.internet_page import InternetPage

        cfg = FakeConfig(
            {
                "zapret_autostart": True,
                "zapret_recheck_days": 0,
                "tgwsproxy_autostart": True,
                "tgwsproxy": {},
            }
        )
        page = InternetPage(cfg)
        try:
            with (
                mock.patch.object(page, "_start_zapret") as start_zapret,
                mock.patch.object(page, "_start_proxy") as start_proxy,
            ):
                page.apply_autostart()
                page.apply_autostart()
            start_zapret.assert_called_once_with(quiet=True)
            start_proxy.assert_called_once_with(quiet=True)
        finally:
            page.shutdown()
        self.app.processEvents()

    def test_internet_page_without_zapret_assets(self):
        from ui.pages.internet_page import InternetPage

        with mock.patch("core.zapret.ZapretController.available", return_value=False):
            page = InternetPage(FakeConfig())
        try:
            self.assertFalse(page._zapret_available)
            self.assertFalse(page._zapret_switch.isEnabled())
            self.assertFalse(page._test_btn.isEnabled())
            self.assertFalse(page._lists_btn.isEnabled())
        finally:
            page.shutdown()
        self.app.processEvents()

    def test_main_menu_has_internet_card(self):
        from ui.pages.main_menu_page import MainMenuPage

        menu = MainMenuPage(FakeConfig())
        try:
            keys = [card.key for card in menu._cards]
            self.assertEqual(len(keys), 7)
            self.assertIn("internet", keys)
            self.assertEqual(keys[-1], "internet")
        finally:
            menu.deleteLater()
        self.app.processEvents()

    def test_main_menu_internet_tool_buttons_emit_and_update(self):
        from ui.pages.main_menu_page import MainMenuPage

        menu = MainMenuPage(FakeConfig())
        try:
            clicked: list[str] = []
            menu.internet_toggle_requested.connect(clicked.append)
            menu._internet_zapret_btn.click()
            menu._internet_proxy_btn.click()
            self.assertEqual(clicked, ["zapret", "proxy"])

            menu.set_internet_state(
                {
                    "zapret": {"running": True, "busy": False, "available": True},
                    "proxy": {"running": False, "busy": False, "available": True},
                }
            )
            self.assertEqual(menu._internet_zapret_btn.text(), "Выключить")
            self.assertEqual(menu._internet_zapret_pill.property("tone"), "on")
            self.assertEqual(menu._internet_proxy_btn.text(), "Включить")
            self.assertTrue(menu._internet_proxy_btn.isEnabled())

            menu.set_internet_state(
                {
                    "zapret": {"running": False, "busy": False, "available": False},
                    "proxy": {"running": False, "busy": True, "available": True, "busy_label": "Запуск…"},
                }
            )
            self.assertFalse(menu._internet_zapret_btn.isEnabled())
            self.assertEqual(menu._internet_zapret_pill.text(), "Нет")
            self.assertFalse(menu._internet_proxy_btn.isEnabled())
            self.assertEqual(menu._internet_proxy_btn.text(), "Запуск…")
        finally:
            menu.deleteLater()
        self.app.processEvents()

    def test_internet_toggle_tool_starts_and_stops_both(self):
        from ui.pages.internet_page import InternetPage

        page = InternetPage(FakeConfig())
        try:
            with (
                mock.patch.object(page, "_start_proxy") as start_proxy,
                mock.patch.object(page, "_stop_proxy") as stop_proxy,
                mock.patch.object(page, "_start_zapret") as start_zapret,
                mock.patch.object(page, "_stop_zapret") as stop_zapret,
            ):
                with (
                    mock.patch.object(page._proxy, "is_running", return_value=False),
                    mock.patch.object(page._zapret, "is_running", return_value=False),
                ):
                    page.toggle_tool("zapret")
                    page.toggle_tool("proxy")
                start_zapret.assert_called_once_with(quiet=False)
                start_proxy.assert_called_once_with(quiet=False)
                with (
                    mock.patch.object(page._proxy, "is_running", return_value=True),
                    mock.patch.object(page._zapret, "is_running", return_value=True),
                ):
                    page.toggle_tool("zapret")
                    page.toggle_tool("proxy")
                stop_zapret.assert_called_once_with(quiet=False)
                stop_proxy.assert_called_once_with(quiet=False)
        finally:
            page.shutdown()
        self.app.processEvents()

    def test_english_translations_for_internet(self):
        from core import i18n

        old = i18n.get_language()
        try:
            i18n.set_language("en")
            self.assertEqual(i18n.tr("Проверить стратегии"), "Test strategies")
            self.assertEqual(i18n.tr("Обновить списки"), "Update lists")
            self.assertEqual(i18n.tr("Подключить Telegram"), "Connect Telegram")
            self.assertEqual(
                i18n.tr("Проверка завершена: 5 из 22"),
                "Check complete: 5 of 22",
            )
            self.assertEqual(
                i18n.tr("Проверка стратегий: 3 из 22 · general (ALT).bat · лучшая: general.bat"),
                "Strategy check: 3 of 22 · general (ALT).bat · best: general.bat",
            )
            self.assertEqual(
                i18n.tr("zapret запущен: general (ALT13).bat"),
                "zapret started: general (ALT13).bat",
            )
            self.assertEqual(
                i18n.tr("TgWsProxy запущен на 127.0.0.1:1443"),
                "TgWsProxy started on 127.0.0.1:1443",
            )
        finally:
            i18n.set_language(old)


if __name__ == "__main__":
    unittest.main()
