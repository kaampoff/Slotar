"""Тесты интеграции EqualizerAPO для саундпада (без реальной установки и записи в HKLM)."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core import equalizer_apo as eq  # noqa: E402

TARGET_ID = "{D5C58BBD-BEE8-4DD7-B18F-2EA23C511249}"
OTHER_ID = "{F8B8C4B8-DE59-44BA-BECF-DBA91939697D}"
VIRTUAL_ID = "{66666666-7777-4888-8999-AAAAAAAAAAAA}"
DISABLED_ID = "{11111111-2222-4333-8444-555555555555}"
VENDOR_SFX = "{12345678-1234-4234-8234-1234567890AB}"
VENDOR_EXTRA_NAME = "{9e6136e0-57ab-4949-b57a-3627be142855},100"
VENDOR_EXTRA_VALUE = r"SWD\DRIVERENUM\VENDOR#TEST&0"
TARGET_FX = f"{eq.MM_CAPTURE}\\{TARGET_ID}\\FxProperties"
TARGET_CHILD = f"{eq.CHILD_APOS_PATH}\\{TARGET_ID}"


class NullLogger:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def _add(self, level: str, message: str, *args: Any) -> None:
        try:
            text = message % args if args else message
        except Exception:
            text = message
        self.lines.append(f"{level}: {text}")

    def info(self, message: str, *args: Any) -> None:
        self._add("info", message, *args)

    def warning(self, message: str, *args: Any) -> None:
        self._add("warning", message, *args)

    def error(self, message: str, *args: Any) -> None:
        self._add("error", message, *args)

    def debug(self, message: str, *args: Any) -> None:
        self._add("debug", message, *args)


def seed_registry() -> eq.MemoryRegistryBackend:
    registry = eq.MemoryRegistryBackend()

    def add_device(
        guid: str,
        state: int,
        connection: str,
        device: str,
        *,
        fx_values: dict[str, Any] | None = None,
    ) -> None:
        base = f"{eq.MM_CAPTURE}\\{guid}"
        registry.create_key(base)
        registry.set_value(base, "DeviceState", state, eq.REG_DWORD)
        props = base + r"\Properties"
        registry.set_value(props, eq.PROP_CONNECTION_NAME, connection, eq.REG_SZ)
        registry.set_value(props, eq.PROP_DEVICE_DESC, device, eq.REG_SZ)
        if fx_values is not None:
            fx_path = base + r"\FxProperties"
            for name, value in fx_values.items():
                value_type = eq.REG_DWORD if isinstance(value, int) else eq.REG_SZ
                registry.set_value(fx_path, name, value, value_type)

    add_device(
        TARGET_ID,
        1,
        "Микрофон",
        "ME6S",
        fx_values={
            eq.FX_SFX: VENDOR_SFX,
            eq.FX_DISABLE_ENHANCEMENTS: 1,
            VENDOR_EXTRA_NAME: VENDOR_EXTRA_VALUE,
        },
    )
    add_device(
        OTHER_ID,
        1,
        "Микрофон",
        "2- Temple",
        fx_values={eq.FX_LFX: VENDOR_SFX},
    )
    add_device(DISABLED_ID, 8, "Микрофон", "Realtek Audio")
    add_device(
        VIRTUAL_ID,
        1,
        "CABLE Output",
        "VB-Audio Virtual Cable",
        fx_values={eq.FX_LFX: VENDOR_SFX},
    )
    return registry


def make_dll(path: Path, data: bytes = b"MZfake-slotar-mixer-dll") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def make_config(program_dir: Path, text: str) -> Path:
    config_path = program_dir / "config" / "config.txt"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(text, encoding="utf-8")
    return config_path


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "application/octet-stream") -> None:
        self._body = body
        self._offset = 0
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body))}

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            data = self._body[self._offset:]
            self._offset = len(self._body)
            return data
        data = self._body[self._offset:self._offset + size]
        self._offset += len(data)
        return data


class FakeUrlOpen:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls = 0
        self.urls: list[str] = []

    def __call__(self, request: Any, timeout: int = 0) -> FakeResponse:
        self.calls += 1
        self.urls.append(str(getattr(request, "full_url", request)))
        if not self.responses:
            raise OSError("нет ответа")
        return self.responses.pop(0)


class FailingRegistry:
    def __init__(self, inner: eq.RegistryBackend, fail_name: str) -> None:
        self.inner = inner
        self.fail_name = fail_name
        self.failed = False

    def key_exists(self, path: str) -> bool:
        return self.inner.key_exists(path)

    def value_exists(self, path: str, name: str) -> bool:
        return self.inner.value_exists(path, name)

    def get_value(self, path: str, name: str) -> tuple[Any, int]:
        return self.inner.get_value(path, name)

    def set_value(self, path: str, name: str, value: Any, value_type: int) -> None:
        if not self.failed and name == self.fail_name and path.lower().endswith("\\fxproperties"):
            self.failed = True
            raise OSError("injected registry failure")
        self.inner.set_value(path, name, value, value_type)

    def delete_value(self, path: str, name: str) -> None:
        self.inner.delete_value(path, name)

    def create_key(self, path: str) -> None:
        self.inner.create_key(path)

    def delete_key(self, path: str) -> None:
        self.inner.delete_key(path)

    def delete_tree(self, path: str) -> None:
        self.inner.delete_tree(path)

    def enum_subkeys(self, path: str) -> list[str]:
        return self.inner.enum_subkeys(path)

    def enum_values(self, path: str) -> list[str]:
        return self.inner.enum_values(path)


class EqualizerApoConfigTests(unittest.TestCase):
    def test_list_capture_devices_filters_virtual_and_inactive(self):
        devices = eq.list_capture_devices(seed_registry())
        self.assertEqual([device.endpoint_id for device in devices], [OTHER_ID, TARGET_ID])
        self.assertEqual(devices[0].display_name, "Микрофон (2- Temple)")
        self.assertEqual(devices[1].display_name, "Микрофон (ME6S)")

    def test_build_device_block_format(self):
        block = eq.build_device_block(TARGET_ID.lower(), r"C:\Program Files\EqualizerAPO\config\SlotarMicMixer.dll")
        lines = block.splitlines()
        self.assertEqual(lines[0], eq.BLOCK_BEGIN)
        self.assertEqual(lines[1], f"Device: {TARGET_ID}")
        self.assertEqual(
            lines[2],
            r'VSTPlugin: Library "C:\Program Files\EqualizerAPO\config\SlotarMicMixer.dll"',
        )
        self.assertEqual(lines[3], eq.BLOCK_END)

    def test_upsert_and_remove_preserve_other_sections(self):
        original = (
            "Preamp: -3 dB\n"
            "Device: all\n"
            "GraphicEQ: 100 0; 1000 0\n"
            "\n"
            f"Device: {OTHER_ID}\n"
            "Preamp: -1 dB\n"
        )
        text, removed = eq.upsert_device_block(original, TARGET_ID, r"C:\Program Files\EqualizerAPO\config\SlotarMicMixer.dll")
        self.assertEqual(removed, 0)
        self.assertIn("Preamp: -3 dB", text)
        self.assertIn("Device: all", text)
        self.assertIn("GraphicEQ: 100 0; 1000 0", text)
        self.assertIn(f"Device: {OTHER_ID}", text)
        self.assertIn("Preamp: -1 dB", text)
        self.assertIn(f"Device: {TARGET_ID}", text)
        self.assertIn('VSTPlugin: Library "C:\\Program Files\\EqualizerAPO\\config\\SlotarMicMixer.dll"', text)
        self.assertEqual(text.index("Device: all") < text.index(eq.BLOCK_BEGIN), True)

        text2, removed2 = eq.upsert_device_block(text, TARGET_ID, r"C:\Program Files\EqualizerAPO\config\SlotarMicMixer.dll")
        self.assertEqual(removed2, 1)
        self.assertEqual(text2.count(eq.BLOCK_BEGIN), 1)
        self.assertEqual(text2.count(f"Device: {TARGET_ID}"), 1)

        cleaned, removed3 = eq.remove_device_block(text2, TARGET_ID)
        self.assertEqual(removed3, 1)
        for fragment in ("Preamp: -3 dB", "Device: all", "GraphicEQ: 100 0; 1000 0", f"Device: {OTHER_ID}", "Preamp: -1 dB"):
            self.assertIn(fragment, cleaned)
        self.assertNotIn("SlotarMicMixer.dll", cleaned)

    def test_remove_specific_block_and_legacy_plain_block(self):
        text = (
            f"Device: all\nPreamp: -2 dB\n\n"
            f"{eq.BLOCK_BEGIN}\nDevice: {TARGET_ID}\nVSTPlugin: Library \"C:\\x\\SlotarMicMixer.dll\"\n{eq.BLOCK_END}\n\n"
            f"{eq.BLOCK_BEGIN}\nDevice: {OTHER_ID}\nVSTPlugin: Library \"C:\\x\\SlotarMicMixer.dll\"\n{eq.BLOCK_END}\n"
            f"\nDevice: {TARGET_ID}\nVSTPlugin: Library \"C:\\x\\SlotarMicMixer.dll\"\n"
        )
        cleaned, removed = eq.remove_device_block(text, TARGET_ID)
        self.assertEqual(removed, 2)
        self.assertNotIn(f"Device: {TARGET_ID}", cleaned)
        self.assertIn(f"Device: {OTHER_ID}", cleaned)
        self.assertIn("Preamp: -2 dB", cleaned)


class InstallDiscoveryTests(unittest.TestCase):
    def _make_install(
        self,
        folder: Path,
        *,
        editor: bool = True,
        config: bool = True,
        dll: bool = True,
    ) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        if editor:
            (folder / "Editor.exe").write_bytes(b"MZeditor")
        if config:
            make_config(folder, "Preamp: -3 dB\n")
        if dll:
            (folder / "EqualizerAPO.dll").write_bytes(b"MZdll")
        return folder

    def test_find_via_registry_installpath_custom_drive_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = self._make_install(root / "D" / "ardor temple")
            registry = eq.MemoryRegistryBackend()
            registry.set_value(r"SOFTWARE\EqualizerAPO", "InstallPath", str(custom), eq.REG_SZ)
            registry.set_value(
                r"SOFTWARE\EqualizerAPO", "ConfigPath", str(custom / "config"), eq.REG_SZ
            )

            discovery = eq.find_equalizerapo_install(
                registry=registry,
                shortcut_roots=[],
                drives=[],
                program_files_dirs=[],
                create_config=False,
            )

            self.assertEqual(discovery.program_dir, custom)
            self.assertEqual(discovery.config_path, custom / "config" / "config.txt")
            self.assertIn(r"HKLM\SOFTWARE\EqualizerAPO", discovery.source)
            self.assertIn("InstallPath", discovery.source)
            self.assertIn(r"реестр HKLM\SOFTWARE\EqualizerAPO", discovery.checked)
            self.assertEqual(discovery.sources[0].kind, "реестр")
            self.assertTrue(discovery.sources[0].exists)
            self.assertTrue(discovery.sources[0].has_editor)
            self.assertTrue(discovery.sources[0].has_config)
            self.assertTrue(discovery.sources[0].has_dll)
            self.assertEqual(discovery.sources[0].path, str(custom))

    def test_find_via_registry_prefers_install_over_other_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry_install = self._make_install(root / "D" / "ardor temple")
            pf_base = root / "PF"
            self._make_install(pf_base / "EqualizerAPO")
            registry = eq.MemoryRegistryBackend()
            registry.set_value(
                r"SOFTWARE\EqualizerAPO", "InstallPath", str(registry_install), eq.REG_SZ
            )

            discovery = eq.find_equalizerapo_install(
                registry=registry,
                shortcut_roots=[],
                drives=[root / "D"],
                program_files_dirs=[pf_base],
                create_config=False,
            )

            self.assertEqual(discovery.program_dir, registry_install)
            self.assertIn(r"HKLM\SOFTWARE\EqualizerAPO", discovery.source)
            self.assertEqual(discovery.sources[0].kind, "реестр")

    def test_find_via_registry_uninstall_string_with_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = self._make_install(root / "Custom Drive" / "ardor temple")
            registry = eq.MemoryRegistryBackend()
            uninstall_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\EqualizerAPO"
            registry.set_value(uninstall_key, "DisplayName", "Equalizer APO", eq.REG_SZ)
            registry.set_value(
                uninstall_key,
                "UninstallString",
                f'"{custom / "Uninstall.exe"}" /S',
                eq.REG_SZ,
            )

            discovery = eq.find_equalizerapo_install(
                registry=registry,
                shortcut_roots=[],
                drives=[],
                program_files_dirs=[],
                create_config=False,
            )

            self.assertEqual(discovery.program_dir, custom)
            self.assertIn("UninstallString", discovery.source)
            self.assertIn("Uninstall\\EqualizerAPO", discovery.source)

    def test_find_via_start_menu_shortcut(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = self._make_install(root / "Shortcut Install")
            start_root = root / "Start Menu" / "Programs"
            folder = start_root / "Equalizer APO 1.4.2"
            folder.mkdir(parents=True)
            lnk = folder / "Equalizer APO Configuration Editor.lnk"
            lnk.write_bytes(b"fake-lnk")
            registry = eq.MemoryRegistryBackend()
            seen: list[Path] = []

            def reader(path: Path) -> str:
                seen.append(path)
                return f'"{custom / "Editor.exe"}"'

            discovery = eq.find_equalizerapo_install(
                registry=registry,
                shortcut_roots=[start_root],
                shortcut_reader=reader,
                drives=[],
                program_files_dirs=[],
                create_config=False,
            )

            self.assertEqual(seen, [lnk])
            self.assertEqual(discovery.program_dir, custom)
            self.assertIn(lnk.name, discovery.source)
            self.assertTrue(any(source.kind == "ярлык" for source in discovery.sources))

    def test_find_via_typical_program_files_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pf_base = root / "Program Files"
            custom = self._make_install(pf_base / "EqualizerAPO")

            discovery = eq.find_equalizerapo_install(
                registry=eq.MemoryRegistryBackend(),
                shortcut_roots=[],
                drives=[],
                program_files_dirs=[pf_base],
                create_config=False,
            )

            self.assertEqual(discovery.program_dir, custom)
            self.assertIn("типовая папка", discovery.source)
            self.assertIn(f"поиск: {custom}", discovery.checked)

    def test_find_via_fixed_drive_search_and_creates_missing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            drive = root / "Drive D"
            custom = drive / "ardor temple"
            self._make_install(custom, editor=True, config=False, dll=True)

            discovery = eq.find_equalizerapo_install(
                registry=eq.MemoryRegistryBackend(),
                shortcut_roots=[],
                drives=[drive],
                program_files_dirs=[],
                create_config=True,
            )

            self.assertEqual(discovery.program_dir, custom)
            self.assertEqual(discovery.config_path, custom / "config" / "config.txt")
            self.assertTrue((custom / "config" / "config.txt").is_file())
            self.assertEqual((custom / "config" / "config.txt").read_text(encoding="utf-8"), "")
            self.assertTrue(discovery.config_created)
            self.assertIn("поиск на диске", discovery.source)
            self.assertTrue(
                any(f"поиск на диске {drive}" in item for item in discovery.checked)
            )

    def test_find_missing_reports_all_checked_places(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            start_root = root / "Start Menu"
            drive = root / "Drive D"
            pf_base = root / "Program Files"

            discovery = eq.find_equalizerapo_install(
                registry=eq.MemoryRegistryBackend(),
                shortcut_roots=[start_root],
                drives=[drive],
                program_files_dirs=[pf_base],
                create_config=False,
            )

            self.assertIsNone(discovery.program_dir)
            self.assertIsNone(discovery.config_path)
            checked = "\n".join(discovery.checked)
            self.assertIn(r"реестр HKLM\SOFTWARE\EqualizerAPO", checked)
            self.assertIn(f"ярлыки: {start_root}", checked)
            self.assertIn(f"поиск: {pf_base / 'EqualizerAPO'}", checked)
            self.assertIn(f"поиск на диске {drive}", checked)


class FakeInstallerProcess:
    def __init__(self, returncode: int = 0, exit_when=None) -> None:
        self.returncode = returncode
        self.exit_when = exit_when
        self.killed = False
        self.polls = 0

    def poll(self):
        self.polls += 1
        if self.exit_when is not None and not self.exit_when():
            return None
        return self.returncode

    def kill(self) -> None:
        self.killed = True


class EqualizerApoDownloadTests(unittest.TestCase):
    def test_download_uses_pinned_direct_url_and_sha256(self):
        payload = b"MZ" + b"\x00" * 30
        expected_hash = hashlib.sha256(payload).hexdigest()
        opener = FakeUrlOpen([FakeResponse(payload, "application/octet-stream")])
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(eq, "EQUALIZERAPO_INSTALLER_SIZE", len(payload)), mock.patch.object(
                eq, "EQUALIZERAPO_INSTALLER_SHA256", expected_hash
            ):
                installer = eq.download_installer(tmp, urlopen=opener)
            self.assertTrue(installer.is_file())
            self.assertEqual(installer.name, eq.EQUALIZERAPO_INSTALLER_NAME)
            self.assertEqual(installer.read_bytes(), payload)
            self.assertEqual(opener.calls, 1)
            self.assertEqual(opener.urls[0], eq.EQUALIZERAPO_INSTALLER_URL)
            self.assertNotIn("/projects/equalizerapo/files/", opener.urls[0])

    def test_download_reuses_cached_valid_installer(self):
        payload = b"MZ" + b"cached"
        expected_hash = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(eq, "EQUALIZERAPO_INSTALLER_SIZE", len(payload)), mock.patch.object(
                eq, "EQUALIZERAPO_INSTALLER_SHA256", expected_hash
            ):
                first = eq.download_installer(
                    tmp, urlopen=FakeUrlOpen([FakeResponse(payload, "application/octet-stream")])
                )
                second_opener = FakeUrlOpen([])
                second = eq.download_installer(tmp, urlopen=second_opener)
            self.assertEqual(first, second)
            self.assertEqual(second_opener.calls, 0)

    def test_download_rejects_html_empty_non_exe_and_hash_mismatch(self):
        payload = b"MZ" + b"different"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(eq.EqualizerApoError):
                eq.download_installer(tmp, urlopen=FakeUrlOpen([FakeResponse(b"<html>no link</html>", "text/html")]))
            with self.assertRaises(eq.EqualizerApoError):
                eq.download_installer(tmp, urlopen=FakeUrlOpen([FakeResponse(b"", "application/octet-stream")]))
            with self.assertRaises(eq.EqualizerApoError):
                eq.download_installer(tmp, urlopen=FakeUrlOpen([FakeResponse(b"<html>challenge</html>", "application/octet-stream")]))
            with mock.patch.object(eq, "EQUALIZERAPO_INSTALLER_SIZE", len(payload)), mock.patch.object(
                eq, "EQUALIZERAPO_INSTALLER_SHA256", "0" * 64
            ):
                with self.assertRaises(eq.EqualizerApoError) as ctx:
                    eq.download_installer(
                        tmp, urlopen=FakeUrlOpen([FakeResponse(payload, "application/octet-stream")])
                    )
            self.assertIn("Контрольная сумма", str(ctx.exception))
            self.assertFalse((Path(tmp) / eq.EQUALIZERAPO_INSTALLER_NAME).exists())

    def test_run_installer_closes_and_terminates_device_selector_and_waits(self):
        with tempfile.TemporaryDirectory() as tmp:
            installer = Path(tmp) / eq.EQUALIZERAPO_INSTALLER_NAME
            installer.write_bytes(b"MZfake")
            program_dir = Path(tmp) / "EqualizerAPO"
            events: list[tuple[str, Any]] = []
            state = {"pids": [4242], "force": False, "now": 0.0}

            title_closes = {"count": 0}

            def fake_popen(command, **kwargs):
                events.append(("popen", list(command)))
                config = program_dir / "config" / "config.txt"
                config.parent.mkdir(parents=True, exist_ok=True)
                config.write_text("Preamp: 0 dB\n", encoding="utf-8")
                (program_dir / "Editor.exe").write_bytes(b"MZeditor")
                return process

            def find_selector(dir_arg, **kwargs):
                return list(state["pids"])

            def close_selector(pid):
                events.append(("close", pid))
                return True

            def force_close_selector(pid):
                events.append(("force", pid))
                state["force"] = True
                state["pids"] = []
                return True

            def close_titles():
                title_closes["count"] += 1
                events.append(("titles", title_closes["count"]))
                return True

            def fake_sleep(delay):
                state["now"] += delay

            process = FakeInstallerProcess(exit_when=lambda: state["force"])
            eq.run_installer_silent(
                installer,
                popen=fake_popen,
                find_device_selector=find_selector,
                close_device_selector=close_selector,
                force_close_device_selector=force_close_selector,
                close_title_windows=close_titles,
                program_dir=program_dir,
                poll_interval=0.5,
                close_grace=1.0,
                clock=lambda: state["now"],
                sleep=fake_sleep,
            )
            self.assertEqual(events[0], ("popen", [str(installer), "/S"]))
            names = [name for name, _value in events]
            self.assertIn("close", names)
            self.assertIn("force", names)
            self.assertIn("titles", names)
            self.assertLess(names.index("close"), names.index("force"))
            self.assertFalse(process.killed)
            self.assertTrue((program_dir / "config" / "config.txt").is_file())
            self.assertTrue((program_dir / "Editor.exe").is_file())
            self.assertGreaterEqual(title_closes["count"], 2)

    def test_run_installer_monitors_late_device_selector_and_testing_apo_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            installer = Path(tmp) / eq.EQUALIZERAPO_INSTALLER_NAME
            installer.write_bytes(b"MZfake")
            events: list[tuple[str, Any]] = []
            state = {"now": 0.0, "pids": [], "force": False}

            def find_selector(dir_arg, **kwargs):
                return list(state["pids"]) if state["now"] >= 0.4 else []

            def fake_sleep(delay):
                state["now"] += delay
                if state["now"] >= 0.4 and not state["pids"] and not state["force"]:
                    state["pids"] = [5555]

            def close_title():
                events.append(("title", state["now"]))
                return True

            def close_pid(pid):
                events.append(("close", pid))
                return True

            def force_pid(pid):
                events.append(("force", pid))
                state["force"] = True
                state["pids"] = []
                return True

            process = FakeInstallerProcess(exit_when=lambda: state["force"])
            eq.run_installer_silent(
                installer,
                popen=lambda *a, **k: process,
                find_device_selector=find_selector,
                close_device_selector=close_pid,
                force_close_device_selector=force_pid,
                close_title_windows=close_title,
                poll_interval=0.2,
                close_grace=0.4,
                clock=lambda: state["now"],
                sleep=fake_sleep,
            )
            names = [name for name, _value in events]
            self.assertIn("title", names)
            self.assertIn("close", names)
            self.assertIn("force", names)
            self.assertFalse(process.killed)

    def test_run_installer_reports_exit_code_and_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            installer = Path(tmp) / eq.EQUALIZERAPO_INSTALLER_NAME
            installer.write_bytes(b"MZfake")
            with self.assertRaises(eq.EqualizerApoError) as ctx:
                eq.run_installer_silent(
                    installer,
                    popen=lambda *a, **k: FakeInstallerProcess(returncode=2),
                    find_device_selector=lambda *a, **k: [],
                    close_title_windows=lambda: False,
                    clock=lambda: 0.0,
                    sleep=lambda _delay: None,
                )
            self.assertIn("кодом ошибки 2", str(ctx.exception))

            clock_state = {"now": 0.0}

            def fake_sleep(delay):
                clock_state["now"] += max(delay, 20.0)

            process = FakeInstallerProcess(exit_when=lambda: False)
            with self.assertRaises(eq.EqualizerApoError) as timeout_ctx:
                eq.run_installer_silent(
                    installer,
                    popen=lambda *a, **k: process,
                    find_device_selector=lambda *a, **k: [],
                    close_title_windows=lambda: False,
                    timeout=10.0,
                    clock=lambda: clock_state["now"],
                    sleep=fake_sleep,
                )
            self.assertIn("не завершился", str(timeout_ctx.exception))
            self.assertTrue(process.killed)

    def test_close_installer_titles_and_find_device_selector_any_install_path(self):
        with mock.patch.object(eq, "close_device_selector_windows", return_value=True) as closer:
            self.assertTrue(eq.close_installer_title_windows())
        closer.assert_called_once_with(None, eq.INSTALLER_HELPER_WINDOW_TITLES)
        titles = [title.lower() for title in eq.INSTALLER_HELPER_WINDOW_TITLES]
        self.assertIn("testing apo installation on devices", titles)
        self.assertIn("device selector", titles)

        entries = [
            {
                "pid": 10,
                "name": "DeviceSelector.exe",
                "create_time": 100.0,
                "exe": r"D:\ardor temple\DeviceSelector.exe",
            },
            {
                "pid": 11,
                "name": "DeviceSelector.exe",
                "create_time": 1.0,
                "exe": r"D:\ardor temple\DeviceSelector.exe",
            },
            {
                "pid": 12,
                "name": "Editor.exe",
                "create_time": 100.0,
                "exe": r"D:\ardor temple\Editor.exe",
            },
        ]
        pids = eq.find_device_selector_pids(
            r"C:\Program Files\EqualizerAPO",
            started_after=100.0,
            process_iter=lambda attrs=None: entries,
        )
        self.assertEqual(pids, [10])


class EqualizerApoManagerTests(unittest.TestCase):
    def _manager(
        self,
        tmp: Path,
        *,
        installed: bool = True,
        registry: eq.RegistryBackend | None = None,
        dll_source: Path | None = None,
        admin_check=None,
        downloader=None,
        installer_runner=None,
        service_restarter=None,
        plugin_log_path: Path | None = None,
    ) -> eq.EqualizerApoManager:
        program_dir = tmp / "EqualizerAPO"
        config_path = program_dir / "config" / "config.txt"
        if installed and not config_path.exists():
            make_config(program_dir, "Preamp: -3 dB\nDevice: all\nGraphicEQ: 100 0; 1000 0\n")
        if installed and not (program_dir / "Editor.exe").exists():
            (program_dir / "Editor.exe").write_bytes(b"MZfake-editor")
        if dll_source is None:
            dll_source = make_dll(tmp / "source" / eq.DLL_TARGET_NAME)
        return eq.EqualizerApoManager(
            program_dir=program_dir,
            config_path=config_path,
            dll_source=dll_source,
            data_dir_path=tmp / "data",
            plugin_log_path=plugin_log_path or (tmp / "SlotarMicMixer_load.log"),
            registry=registry or seed_registry(),
            admin_check=admin_check or (lambda: True),
            downloader=downloader or (lambda folder: (_ for _ in ()).throw(AssertionError("downloader called"))),
            installer_runner=installer_runner or (lambda path: (_ for _ in ()).throw(AssertionError("installer called"))),
            service_restarter=service_restarter or (lambda: True),
            logger=NullLogger(),
        )

    def test_status_not_installed_and_installed_not_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = self._manager(root, installed=False)
            status = manager.status()
            self.assertFalse(status.installed)
            self.assertEqual(status.message, "EqualizerAPO не найден")

            manager2 = self._manager(root, installed=True)
            status2 = manager2.status()
            self.assertTrue(status2.installed)
            self.assertFalse(status2.configured)
            self.assertEqual(status2.message, "EqualizerAPO установлен, настройка не выполнена")

    def test_configure_binds_registry_config_and_disconnect_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            original_registry = {
                TARGET_FX.lower(): eq.snapshot_key(registry, TARGET_FX),
                TARGET_CHILD.lower(): eq.snapshot_key(registry, TARGET_CHILD),
            }
            manager = self._manager(root, registry=registry)
            original_config = manager.config_path.read_text(encoding="utf-8")
            device = next(d for d in manager.list_devices() if d.endpoint_id == TARGET_ID)

            result = manager.configure(device)
            self.assertEqual(result.message, eq.SUCCESS_MESSAGE)
            self.assertFalse(result.reboot_required)
            self.assertEqual(manager.target_dll_path.read_bytes(), (root / "source" / eq.DLL_TARGET_NAME).read_bytes())

            config_text = manager.config_path.read_text(encoding="utf-8")
            self.assertIn("Preamp: -3 dB", config_text)
            self.assertIn("Device: all", config_text)
            self.assertIn("GraphicEQ: 100 0; 1000 0", config_text)
            self.assertIn(f"Device: {TARGET_ID}", config_text)
            self.assertIn('VSTPlugin: Library "', config_text)
            self.assertIn("SlotarMicMixer.dll", config_text)

            lfx, lfx_type = registry.get_value(TARGET_FX, eq.FX_LFX)
            self.assertEqual((lfx, lfx_type), (eq.EQ_PRE_MIX_GUID, eq.REG_SZ))
            self.assertFalse(registry.value_exists(TARGET_FX, eq.FX_SFX))
            self.assertFalse(registry.value_exists(TARGET_FX, eq.FX_DISABLE_ENHANCEMENTS))
            self.assertEqual(
                registry.get_value(TARGET_FX, VENDOR_EXTRA_NAME),
                (VENDOR_EXTRA_VALUE, eq.REG_SZ),
            )
            self.assertEqual(registry.get_value(TARGET_CHILD, eq.FX_SFX), (VENDOR_SFX, eq.REG_SZ))
            self.assertEqual(registry.get_value(TARGET_CHILD, "PreMixChild"), (VENDOR_SFX, eq.REG_SZ))
            self.assertEqual(registry.get_value(TARGET_CHILD, "PostMixChild"), ("", eq.REG_SZ))
            self.assertEqual(registry.get_value(TARGET_CHILD, "Version"), ("2", eq.REG_SZ))
            self.assertEqual(registry.get_value(TARGET_CHILD, "AllowSilentBufferModification"), ("false", eq.REG_SZ))

            backup = json.loads((root / "data" / "equalizer_apo_backup.json").read_text(encoding="utf-8"))
            self.assertIn(TARGET_ID, backup["devices"])

            status = manager.status(TARGET_ID, device.display_name)
            self.assertTrue(status.configured)
            self.assertEqual(status.message, "Настроено для: Микрофон (ME6S)")

            # Повторная настройка не создаёт дублей.
            manager.configure(device)
            self.assertEqual(manager.config_path.read_text(encoding="utf-8").count(eq.BLOCK_BEGIN), 1)

            disconnect = manager.disconnect()
            self.assertEqual(disconnect.message, "Отключено")
            self.assertEqual(disconnect.removed_blocks, 1)
            self.assertFalse(manager.status(TARGET_ID, device.display_name).configured)
            self.assertEqual(manager.config_path.read_text(encoding="utf-8"), original_config)
            self.assertEqual(eq.snapshot_key(registry, TARGET_FX), original_registry[TARGET_FX.lower()])
            self.assertEqual(eq.snapshot_key(registry, TARGET_CHILD), original_registry[TARGET_CHILD.lower()])
            self.assertFalse((root / "data" / "equalizer_apo_backup.json").exists())

    def test_disconnect_does_not_touch_other_device_bound_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            other_fx = f"{eq.MM_CAPTURE}\\{OTHER_ID}\\FxProperties"
            registry.set_value(other_fx, eq.FX_LFX, eq.EQ_PRE_MIX_GUID, eq.REG_SZ)
            manager = self._manager(root, registry=registry)
            config_text = manager.config_path.read_text(encoding="utf-8")
            config_text += f"\nDevice: {OTHER_ID}\nPreamp: -2 dB\n"
            manager.config_path.write_text(config_text, encoding="utf-8")
            device = eq.CaptureDevice(TARGET_ID, "Микрофон", "ME6S")
            manager.configure(device)
            manager.disconnect()
            self.assertEqual(registry.get_value(other_fx, eq.FX_LFX)[0], eq.EQ_PRE_MIX_GUID)
            self.assertIn(f"Device: {OTHER_ID}", manager.config_path.read_text(encoding="utf-8"))
            self.assertIn("Preamp: -2 dB", manager.config_path.read_text(encoding="utf-8"))

    def test_configure_requires_admin_without_side_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            manager = self._manager(root, registry=registry, admin_check=lambda: False)
            original = eq.snapshot_key(registry, TARGET_FX)
            device = eq.CaptureDevice(TARGET_ID, "Микрофон", "ME6S")
            with self.assertRaises(eq.EqualizerApoError) as ctx:
                manager.configure(device)
            self.assertIn("Запустите Slotar от имени администратора", str(ctx.exception))
            self.assertEqual(eq.snapshot_key(registry, TARGET_FX), original)
            self.assertNotIn(f"Device: {TARGET_ID}", manager.config_path.read_text(encoding="utf-8"))
            self.assertFalse(manager.target_dll_path.exists())

    def test_configure_download_and_install_errors_do_not_touch_system(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            original = eq.snapshot_key(registry, TARGET_FX)
            device = eq.CaptureDevice(TARGET_ID, "Микрофон", "ME6S")

            def failing_download(folder):
                raise eq.EqualizerApoError("Не удалось скачать установщик EqualizerAPO: нет сети")

            manager = self._manager(root, installed=False, registry=registry, downloader=failing_download)
            with self.assertRaises(eq.EqualizerApoError) as ctx:
                manager.configure(device)
            self.assertIn("Не удалось скачать", str(ctx.exception))
            self.assertFalse(manager.config_path.exists())
            self.assertEqual(eq.snapshot_key(registry, TARGET_FX), original)
            self.assertFalse(manager.target_dll_path.exists())

            def empty_download(folder):
                path = Path(folder) / eq.EQUALIZERAPO_INSTALLER_NAME
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"")
                return path

            installer_called = []
            manager_empty = self._manager(
                root,
                installed=False,
                registry=registry,
                downloader=empty_download,
                installer_runner=lambda path: installer_called.append(path),
            )
            with self.assertRaises(eq.EqualizerApoError):
                manager_empty.configure(device)
            self.assertEqual(installer_called, [])
            self.assertFalse(manager_empty.config_path.exists())

            def fake_download(folder):
                path = Path(folder) / eq.EQUALIZERAPO_INSTALLER_NAME
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"MZfake")
                return path

            def failing_installer(path):
                raise eq.EqualizerApoError("Не удалось установить EqualizerAPO: установщик вернул 2")

            manager_install = self._manager(
                root,
                installed=False,
                registry=registry,
                downloader=fake_download,
                installer_runner=failing_installer,
            )
            with self.assertRaises(eq.EqualizerApoError):
                manager_install.configure(device)
            self.assertFalse(manager_install.config_path.exists())
            self.assertEqual(eq.snapshot_key(registry, TARGET_FX), original)
            self.assertFalse(manager_install.target_dll_path.exists())

    def test_configure_runs_download_and_silent_install_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            program_dir = root / "EqualizerAPO"

            def fake_download(folder):
                path = Path(folder) / eq.EQUALIZERAPO_INSTALLER_NAME
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"MZfake-installer")
                return path

            def fake_installer(path):
                config = program_dir / "config" / "config.txt"
                config.parent.mkdir(parents=True, exist_ok=True)
                config.write_text("Preamp: 0 dB\n", encoding="utf-8")
                (program_dir / "Editor.exe").write_bytes(b"MZeditor")

            manager = eq.EqualizerApoManager(
                program_dir=program_dir,
                config_path=program_dir / "config" / "config.txt",
                dll_source=make_dll(root / "source" / eq.DLL_TARGET_NAME),
                data_dir_path=root / "data",
                plugin_log_path=root / "SlotarMicMixer_load.log",
                registry=registry,
                admin_check=lambda: True,
                downloader=fake_download,
                installer_runner=fake_installer,
                service_restarter=lambda: False,
                logger=NullLogger(),
            )
            device = eq.CaptureDevice(TARGET_ID, "Микрофон", "ME6S")
            result = manager.configure(device)
            self.assertTrue(result.reboot_required)
            self.assertEqual(result.message, eq.SUCCESS_MESSAGE)
            self.assertIn(f"Device: {TARGET_ID}", manager.config_path.read_text(encoding="utf-8"))
            self.assertEqual(registry.get_value(TARGET_FX, eq.FX_LFX)[0], eq.EQ_PRE_MIX_GUID)

    def test_registry_failure_rolls_back_config_dll_and_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inner = seed_registry()
            before = {
                TARGET_FX.lower(): eq.snapshot_key(inner, TARGET_FX),
                TARGET_CHILD.lower(): eq.snapshot_key(inner, TARGET_CHILD),
            }
            failing = FailingRegistry(inner, eq.FX_LFX)
            manager = self._manager(root, registry=failing)
            original_config = manager.config_path.read_text(encoding="utf-8")
            device = eq.CaptureDevice(TARGET_ID, "Микрофон", "ME6S")
            with self.assertRaises(eq.EqualizerApoError):
                manager.configure(device)
            self.assertTrue(failing.failed)
            self.assertEqual(manager.config_path.read_text(encoding="utf-8"), original_config)
            self.assertFalse(manager.target_dll_path.exists())
            self.assertEqual(eq.snapshot_key(inner, TARGET_FX), before[TARGET_FX.lower()])
            self.assertEqual(eq.snapshot_key(inner, TARGET_CHILD), before[TARGET_CHILD.lower()])

    def test_check_setup_all_ok_and_each_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            manager = self._manager(root, registry=registry)
            device = next(d for d in manager.list_devices() if d.endpoint_id == TARGET_ID)
            manager.configure(device)
            log_path = manager.plugin_log_path
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(
                "mapping opened\neffMainsChanged active=0 frames_mixed=480 frames_bypass=0\n",
                encoding="utf-8",
            )

            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertTrue(report.ok)
            self.assertEqual([check.ok for check in report.checks], [True, True, True, True, True])
            self.assertEqual(len(report.checks), 5)
            self.assertEqual(report.hint, "")
            lines = report.as_lines()
            self.assertEqual(len(lines), 5)
            for line in lines:
                self.assertTrue(line.startswith("OK - "), line)

            # 1. Нет Editor.exe.
            editor = manager.program_dir / "Editor.exe"
            editor_backup = editor.read_bytes()
            editor.unlink()
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.ok)
            self.assertFalse(report.checks[0].ok)
            self.assertTrue(report.checks[1].ok)
            editor.write_bytes(editor_backup)

            # 2. Нет SlotarMicMixer.dll в config.
            manager.target_dll_path.unlink()
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[1].ok)
            manager.target_dll_path.write_bytes(manager.dll_source.read_bytes())

            # 3. Нет блока Device/VSTPlugin.
            config_text = manager.config_path.read_text(encoding="utf-8")
            manager.config_path.write_text("Preamp: -3 dB\n", encoding="utf-8")
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[2].ok)
            manager.config_path.write_text(config_text, encoding="utf-8")

            # 4. Нет ключей APO в реестре.
            registry.delete_value(TARGET_FX, eq.FX_LFX)
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[3].ok)
            registry.set_value(TARGET_FX, eq.FX_LFX, eq.EQ_PRE_MIX_GUID, eq.REG_SZ)

            # 5. Лог плагина: отсутствует, frames_mixed=0, нет mapping opened.
            log_backup = log_path.read_text(encoding="utf-8")
            log_path.unlink()
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[4].ok)
            self.assertIn("Перезапустите Audiosrv", report.hint)

            log_path.write_text("mapping opened\nframes_mixed=0\n", encoding="utf-8")
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[4].ok)
            self.assertIn("frames_mixed=0", report.checks[4].detail)

            log_path.write_text("effClose frames_mixed=100\n", encoding="utf-8")
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[4].ok)
            self.assertIn("mapping opened: нет", report.checks[4].detail)

            log_path.write_text(log_backup, encoding="utf-8")
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertTrue(report.ok)

    def test_reapply_recopies_dll_fixes_config_and_restarts_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            restarts: list[str] = []
            manager = self._manager(
                root, service_restarter=lambda: (restarts.append("restart") or True)
            )
            device = next(d for d in manager.list_devices() if d.endpoint_id == TARGET_ID)
            manager.configure(device)
            self.assertEqual(len(restarts), 1)
            source_bytes = manager.dll_source.read_bytes()

            manager.target_dll_path.write_bytes(b"broken-dll")
            manager.config_path.write_text("Preamp: -1 dB\n", encoding="utf-8")

            result = manager.reapply(device)
            self.assertEqual(result.message, eq.SUCCESS_MESSAGE)
            self.assertEqual(manager.target_dll_path.read_bytes(), source_bytes)
            text = manager.config_path.read_text(encoding="utf-8")
            self.assertIn("Preamp: -1 dB", text)
            self.assertIn(f"Device: {TARGET_ID}", text)
            self.assertEqual(text.count(eq.BLOCK_BEGIN), 1)
            self.assertEqual(len(restarts), 2)
            self.assertTrue(manager.status(TARGET_ID, device.display_name).configured)

            not_installed = self._manager(root / "none", installed=False)
            with self.assertRaises(eq.EqualizerApoError):
                not_installed.reapply(device)

    def test_custom_discovered_path_used_for_all_operations_and_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            custom = root / "D" / "ardor temple"
            custom.mkdir(parents=True)
            (custom / "Editor.exe").write_bytes(b"MZeditor")
            (custom / "EqualizerAPO.dll").write_bytes(b"MZdll")
            registry.set_value(r"SOFTWARE\EqualizerAPO", "InstallPath", str(custom), eq.REG_SZ)
            restarts: list[str] = []
            source_dll = make_dll(root / "source" / eq.DLL_TARGET_NAME)
            manager = eq.EqualizerApoManager(
                program_dir=None,
                config_path=None,
                dll_source=source_dll,
                data_dir_path=root / "data",
                plugin_log_path=root / "SlotarMicMixer_load.log",
                registry=registry,
                admin_check=lambda: True,
                service_restarter=lambda: (restarts.append("restart") or True),
                logger=NullLogger(),
            )
            device = next(d for d in manager.list_devices() if d.endpoint_id == TARGET_ID)
            expected_config = custom / "config" / "config.txt"
            expected_dll = expected_config.parent / eq.DLL_TARGET_NAME

            with mock.patch.object(eq, "_start_menu_roots", return_value=[]), mock.patch.object(
                eq, "_fixed_drive_roots", return_value=[]
            ):
                self.assertTrue(manager.is_installed())
                self.assertEqual(manager.program_dir, custom)
                self.assertEqual(manager.config_path, expected_config)
                self.assertTrue(expected_config.is_file())
                self.assertEqual(expected_config.read_text(encoding="utf-8"), "")
                self.assertEqual(manager.target_dll_path, expected_dll)
                self.assertTrue(manager._discovery.config_created)
                self.assertIn(r"HKLM\SOFTWARE\EqualizerAPO", manager._discovery.source)
                self.assertEqual(manager._discovery.sources[0].kind, "реестр")

                status = manager.status(TARGET_ID, device.display_name)
                self.assertTrue(status.installed)
                self.assertFalse(status.configured)

                result = manager.configure(device)
                self.assertEqual(result.message, eq.SUCCESS_MESSAGE)
                self.assertTrue(expected_dll.is_file())
                self.assertEqual(expected_dll.read_bytes(), source_dll.read_bytes())
                config_text = expected_config.read_text(encoding="utf-8")
                self.assertIn(f"Device: {TARGET_ID}", config_text)
                self.assertIn(f'VSTPlugin: Library "{expected_dll}"', config_text)
                self.assertEqual(restarts, ["restart"])
                self.assertTrue(manager.status(TARGET_ID, device.display_name).configured)

                expected_dll.write_bytes(b"broken-dll")
                expected_config.write_text("Preamp: -1 dB\n", encoding="utf-8")
                manager.reapply(device)
                self.assertEqual(expected_dll.read_bytes(), source_dll.read_bytes())
                config_text = expected_config.read_text(encoding="utf-8")
                self.assertIn("Preamp: -1 dB", config_text)
                self.assertIn(f"Device: {TARGET_ID}", config_text)
                self.assertEqual(config_text.count(eq.BLOCK_BEGIN), 1)
                self.assertEqual(restarts, ["restart", "restart"])

                log_path = manager.plugin_log_path
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text(
                    f"{eq.LOG_SESSION_MARKER_PREFIX}test\n"
                    "mapping opened\n"
                    "effClose process_calls=5 frames_mixed=480\n",
                    encoding="utf-8",
                )
                setup = manager.check_setup(TARGET_ID, device.display_name)
                self.assertTrue(setup.ok)
                self.assertEqual(len(setup.checks), 5)
                self.assertTrue(all(check.ok for check in setup.checks))

                logs = root / "logs"
                logs.mkdir()
                (logs / "slotar.log").write_text("diag line\n", encoding="utf-8")

                class RunnerResult:
                    returncode = 0
                    stdout = "Audiosrv|Running|Automatic\nAudioEndpointBuilder|Running|Automatic\n"
                    stderr = ""

                with mock.patch.object(eq, "logs_dir", return_value=logs):
                    archive = manager.collect_diagnostics(
                        TARGET_ID,
                        device.display_name,
                        output_dir=root / "diagnostics",
                        runner=lambda *args, **kwargs: RunnerResult(),
                        process_iter=lambda attrs=None: [],
                    )
                with zipfile.ZipFile(archive) as zipped:
                    report = zipped.read("report.txt").decode("utf-8")
                self.assertIn("== Поиск EqualizerAPO ==", report)
                self.assertIn(f"Использованный путь: {custom}", report)
                self.assertIn("Editor.exe=есть", report)
                self.assertIn("config.txt=есть", report)
                self.assertIn("EqualizerAPO.dll=есть", report)
                self.assertIn(r"реестр HKLM\SOFTWARE\EqualizerAPO", report)
                self.assertIn("InstallPath", report)
                self.assertIn("== Ключи установки EqualizerAPO в реестре ==", report)
                self.assertIn(str(custom), report)

                disconnect = manager.disconnect()
                self.assertEqual(disconnect.message, "Отключено")
                self.assertEqual(expected_config.read_text(encoding="utf-8"), "Preamp: -1 dB\n")
                self.assertFalse(manager.status(TARGET_ID, device.display_name).configured)

    def test_missing_equalizerapo_message_lists_checked_places(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            discovery = eq.InstallDiscovery(
                checked=[
                    r"реестр HKLM\SOFTWARE\EqualizerAPO",
                    r"ярлыки: C:\ProgramData\Microsoft\Windows\Start Menu\Programs",
                    r"поиск на диске D:\ (типовые папки и верхний уровень)",
                ]
            )
            manager = eq.EqualizerApoManager(
                program_dir=None,
                config_path=None,
                dll_source=make_dll(root / "source" / eq.DLL_TARGET_NAME),
                data_dir_path=root / "data",
                plugin_log_path=root / "SlotarMicMixer_load.log",
                registry=eq.MemoryRegistryBackend(),
                admin_check=lambda: True,
                service_restarter=lambda: True,
                logger=NullLogger(),
            )
            device = eq.CaptureDevice(TARGET_ID, "Микрофон", "ME6S")

            with mock.patch.object(eq, "find_equalizerapo_install", return_value=discovery):
                self.assertFalse(manager.is_installed())
                status = manager.status(TARGET_ID, device.display_name)
                self.assertFalse(status.installed)
                self.assertEqual(status.message, "EqualizerAPO не найден")

                with self.assertRaises(eq.EqualizerApoError) as ctx:
                    manager.reapply(device)
                message = str(ctx.exception)
                self.assertIn("EqualizerAPO не найден", message)
                self.assertIn(r"HKLM\SOFTWARE\EqualizerAPO", message)
                self.assertIn("ярлыки:", message)
                self.assertIn(r"поиск на диске D:", message)

                setup = manager.check_setup(TARGET_ID, device.display_name)
                self.assertFalse(setup.ok)
                self.assertFalse(setup.checks[0].ok)
                self.assertIn("EqualizerAPO не найден", setup.checks[0].detail)
                self.assertIn(r"HKLM\SOFTWARE\EqualizerAPO", setup.checks[0].detail)
                self.assertEqual(setup.checks[1].detail, "EqualizerAPO не найден")
                self.assertEqual(setup.checks[2].detail, "EqualizerAPO не найден")

    def test_found_path_is_cached_and_researched_after_disappearing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = root / "cached install"
            custom.mkdir()
            make_config(custom, "Preamp: 0 dB\n")
            (custom / "Editor.exe").write_bytes(b"MZeditor")
            discovery = eq.InstallDiscovery(
                program_dir=custom,
                config_path=custom / "config" / "config.txt",
                source=r"HKLM\SOFTWARE\EqualizerAPO :: InstallPath = " + str(custom),
                checked=[r"реестр HKLM\SOFTWARE\EqualizerAPO"],
                sources=[
                    eq._inspect_install_dir(
                        "реестр",
                        r"HKLM\SOFTWARE\EqualizerAPO :: InstallPath",
                        custom,
                    )
                ],
            )
            empty = eq.InstallDiscovery(checked=[r"реестр HKLM\SOFTWARE\EqualizerAPO"])
            manager = eq.EqualizerApoManager(
                program_dir=None,
                config_path=None,
                dll_source=make_dll(root / "source" / eq.DLL_TARGET_NAME),
                data_dir_path=root / "data",
                plugin_log_path=root / "SlotarMicMixer_load.log",
                registry=eq.MemoryRegistryBackend(),
                admin_check=lambda: True,
                service_restarter=lambda: True,
                logger=NullLogger(),
            )

            with mock.patch.object(
                eq, "find_equalizerapo_install", side_effect=[discovery, empty]
            ) as finder:
                self.assertTrue(manager.is_installed())
                self.assertEqual(finder.call_count, 1)
                self.assertTrue(manager.is_installed())
                self.assertEqual(finder.call_count, 1)
                shutil.rmtree(custom)
                self.assertFalse(manager.is_installed())
                self.assertEqual(finder.call_count, 2)

    def test_plugin_log_session_rotation_and_freshness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = self._manager(root)
            device = next(d for d in manager.list_devices() if d.endpoint_id == TARGET_ID)
            manager.configure(device)
            log_path = manager.plugin_log_path
            self.assertTrue(log_path.is_file())

            log_path.write_text(
                "mapping opened\n"
                "effClose process_calls=999 frames_mixed=999 frames_bypass=0\n"
                f"{eq.LOG_SESSION_MARKER_PREFIX}2026-01-01T00:00:00\n"
                "mapping opened\n"
                "effMainsChanged active=1 process_calls=0 frames_mixed=0 frames_bypass=0\n",
                encoding="utf-8",
            )
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[4].ok)
            self.assertIn("лог есть, но нет вызовов processReplacing", report.checks[4].detail)

            with log_path.open("a", encoding="utf-8") as stream:
                stream.write("effClose process_calls=12 frames_mixed=480 frames_bypass=0\n")
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertTrue(report.checks[4].ok)
            self.assertIn("плагин работает", report.checks[4].detail)

            log_path.write_text("old session data\n", encoding="utf-8")
            marker_path = manager.prepare_plugin_log_session(rotate=True)
            self.assertEqual(marker_path, log_path)
            old_files = list(log_path.parent.glob(log_path.name + ".*.old"))
            self.assertEqual(len(old_files), 1)
            self.assertIn("old session data", old_files[0].read_text(encoding="utf-8"))
            new_content = log_path.read_text(encoding="utf-8")
            self.assertTrue(new_content.startswith(eq.LOG_SESSION_MARKER_PREFIX))
            report = manager.check_setup(TARGET_ID, device.display_name)
            self.assertFalse(report.checks[4].ok)
            self.assertIn("нет вызовов processReplacing", report.checks[4].detail)

            # Если свежий маркер уже есть, тестовое воспроизведение не ротирует лог.
            fresh_content = log_path.read_text(encoding="utf-8")
            old_count = len(list(log_path.parent.glob(log_path.name + ".*.old")))
            self.assertEqual(manager.ensure_playback_log_session(), log_path)
            self.assertEqual(log_path.read_text(encoding="utf-8"), fresh_content)
            self.assertEqual(
                len(list(log_path.parent.glob(log_path.name + ".*.old"))), old_count
            )

            # Старый лог без маркера ротируется перед тестовым воспроизведением.
            log_path.write_text("legacy session without marker\n", encoding="utf-8")
            self.assertEqual(manager.ensure_playback_log_session(), log_path)
            self.assertEqual(
                len(list(log_path.parent.glob(log_path.name + ".*.old"))), old_count + 1
            )
            self.assertTrue(
                log_path.read_text(encoding="utf-8").startswith(eq.LOG_SESSION_MARKER_PREFIX)
            )

    def test_collect_diagnostics_archive_contains_required_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = seed_registry()
            manager = self._manager(root, registry=registry)
            device = next(d for d in manager.list_devices() if d.endpoint_id == TARGET_ID)
            manager.configure(device)
            with manager.plugin_log_path.open("a", encoding="utf-8") as stream:
                stream.write("mapping opened\neffClose process_calls=5 frames_mixed=480\n")
            logs = root / "logs"
            logs.mkdir()
            (logs / "slotar.log").write_text("slotar line 1\nslotar line 2\n", encoding="utf-8")

            class RunnerResult:
                returncode = 0
                stdout = "Audiosrv|Running|Automatic\nAudioEndpointBuilder|Running|Automatic\n"
                stderr = ""

            def runner(args, **kwargs):
                return RunnerResult()

            def process_iter(attrs=None):
                return [
                    {"pid": 111, "name": "audiodg.exe", "exe": r"C:\Windows\System32\audiodg.exe"},
                    {
                        "pid": 222,
                        "name": "DeviceSelector.exe",
                        "exe": r"C:\Program Files\EqualizerAPO\DeviceSelector.exe",
                    },
                    {"pid": 333, "name": "explorer.exe", "exe": r"C:\Windows\explorer.exe"},
                ]

            with mock.patch.object(eq, "logs_dir", return_value=logs):
                archive = manager.collect_diagnostics(
                    TARGET_ID,
                    device.display_name,
                    output_dir=root / "diagnostics",
                    runner=runner,
                    process_iter=process_iter,
                )
            self.assertTrue(archive.is_file())
            self.assertTrue(archive.name.startswith("slotar_diag_"))
            self.assertEqual(archive.suffix, ".zip")
            with zipfile.ZipFile(archive) as zipped:
                self.assertIn("report.txt", zipped.namelist())
                report = zipped.read("report.txt").decode("utf-8")

            self.assertIn("Slotar diagnostic report", report)
            self.assertIn("platform.platform():", report)
            self.assertIn("architecture:", report)
            self.assertIn(f"Slotar version: {eq.SLOTAR_VERSION}", report)
            self.assertIn(f"SHA-256: {eq._sha256_file(manager.target_dll_path)}", report)
            self.assertIn(f"GUID: {TARGET_ID}", report)
            self.assertIn(device.display_name, report)
            self.assertIn(f"Device: {TARGET_ID}", report)
            self.assertIn("FxProperties", report)
            self.assertIn("Child APOs", report)
            self.assertIn("Audiosrv: State=Running, StartType=Automatic", report)
            self.assertIn("AudioEndpointBuilder: State=Running, StartType=Automatic", report)
            self.assertIn("slotar line 1", report)
            self.assertIn("audiodg.exe: PID=111", report)
            self.assertIn("DeviceSelector.exe: PID=222", report)
            self.assertNotIn("explorer.exe", report)
            self.assertIn(manager.plugin_log_path.name, report)

    def test_collect_diagnostics_tolerates_missing_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = self._manager(
                root,
                installed=False,
                registry=eq.MemoryRegistryBackend(),
                plugin_log_path=root / "missing_plugin.log",
            )

            def failing_runner(args, **kwargs):
                raise OSError("service query unavailable")

            def failing_process_iter(attrs=None):
                raise RuntimeError("process list unavailable")

            with mock.patch.object(eq, "logs_dir", return_value=root / "no_logs"):
                archive = manager.collect_diagnostics(
                    TARGET_ID,
                    "Микрофон (ME6S)",
                    output_dir=root / "diagnostics",
                    runner=failing_runner,
                    process_iter=failing_process_iter,
                )
            self.assertTrue(archive.is_file())
            with zipfile.ZipFile(archive) as zipped:
                report = zipped.read("report.txt").decode("utf-8")
            self.assertIn("Slotar diagnostic report", report)
            self.assertIn("config.txt не найден", report)
            self.assertIn("ключ отсутствует", report)
            self.assertIn("ошибка получения статуса служб", report)
            self.assertIn("ошибка перечисления процессов", report)
            self.assertIn("файл не найден", report)

    def test_ensure_programdata_log_dir_sets_acl_and_handles_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "Slotar"
            calls: list[list[str]] = []

            class Result:
                returncode = 0
                stdout = ""
                stderr = ""

            def runner(args, **kwargs):
                calls.append(list(args))
                return Result()

            ok = eq.ensure_programdata_log_dir(folder, runner=runner, logger=NullLogger())
            self.assertTrue(ok)
            self.assertTrue(folder.is_dir())
            self.assertEqual(calls[0][0], "icacls")
            joined = " ".join(calls[0])
            for sid in ("*S-1-5-19", "*S-1-5-18", "*S-1-5-32-544", "*S-1-5-32-545"):
                self.assertIn(sid, joined)

            def failing_runner(args, **kwargs):
                raise OSError("icacls not available")

            ok2 = eq.ensure_programdata_log_dir(
                root / "Slotar2", runner=failing_runner, logger=NullLogger()
            )
            self.assertFalse(ok2)

    def test_default_plugin_log_paths_prefers_programdata(self):
        paths = eq.default_plugin_log_paths()
        self.assertEqual(paths[0], eq.programdata_slotar_dir() / eq.PLUGIN_LOG_FILENAME)
        self.assertGreaterEqual(len(paths), 2)


class ServiceRestartTests(unittest.TestCase):
    def test_restart_quick_success_terminates_audiodg(self):
        calls: list[list[str]] = []

        class Result:
            returncode = 0
            stdout = ""
            stderr = ""

        def runner(args, **kwargs):
            calls.append(list(args))
            return Result()

        class Proc:
            info = {"pid": 77, "name": "audiodg.exe"}
            terminated = False

            def terminate(self):
                self.terminated = True

        process = Proc()
        ok = eq.restart_audio_service(
            runner=runner,
            process_iter=lambda attrs=None: [process],
            logger=NullLogger(),
        )
        self.assertTrue(ok)
        self.assertTrue(process.terminated)
        self.assertIn("Restart-Service -Name Audiosrv", " ".join(calls[0]))

    def test_restart_fallback_steps_audiosrv_and_audio_endpoint_builder(self):
        state = {"Audiosrv": "RUNNING", "AudioEndpointBuilder": "RUNNING"}
        calls: list[list[str]] = []

        class Result:
            def __init__(self, returncode=0, stdout="", stderr=""):
                self.returncode = returncode
                self.stdout = stdout
                self.stderr = stderr

        def runner(args, **kwargs):
            calls.append(list(args))
            if len(args) >= 2 and args[0] == "sc.exe":
                if args[1] == "query":
                    service = args[2]
                    return Result(stdout=f"STATE : 4 {state[service]}")
                if args[1] in ("stop", "start"):
                    service = args[2]
                    state[service] = "STOPPED" if args[1] == "stop" else "RUNNING"
                    return Result()
            if args[0] == "powershell" and "Restart-Service -Name Audiosrv" in args[-1]:
                return Result(returncode=1, stderr="failed")
            return Result(returncode=1)

        clock_state = {"now": 0.0}

        def fake_sleep(delay):
            clock_state["now"] += max(delay, 0.6)

        ok = eq.restart_audio_service(
            runner=runner,
            process_iter=lambda attrs=None: [],
            sleep=fake_sleep,
            clock=lambda: clock_state["now"],
            timeout=2.0,
            logger=NullLogger(),
        )
        self.assertTrue(ok)
        flat = [" ".join(call) for call in calls]
        self.assertTrue(any("sc.exe stop Audiosrv" in item for item in flat))
        self.assertTrue(any("sc.exe stop AudioEndpointBuilder" in item for item in flat))
        self.assertTrue(any("sc.exe start AudioEndpointBuilder" in item for item in flat))
        self.assertTrue(any("sc.exe start Audiosrv" in item for item in flat))

    def test_restart_failure_returns_false_and_mentions_reboot(self):
        calls: list[list[str]] = []

        class Result:
            returncode = 1
            stdout = "STATE : 4 RUNNING"
            stderr = "error"

        def runner(args, **kwargs):
            calls.append(list(args))
            return Result()

        clock_state = {"now": 0.0}

        def fake_sleep(delay):
            clock_state["now"] += max(delay, 1.0)

        logger = NullLogger()
        ok = eq.restart_audio_service(
            runner=runner,
            process_iter=lambda attrs=None: [],
            sleep=fake_sleep,
            clock=lambda: clock_state["now"],
            timeout=1.0,
            logger=logger,
        )
        self.assertFalse(ok)
        self.assertTrue(any("перезагруз" in line.lower() for line in logger.lines))


if __name__ == "__main__":
    unittest.main()
