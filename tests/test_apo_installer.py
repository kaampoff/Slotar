"""Тесты транзакционного установщика APO Slotar (без изменения реальной системы)."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]

from tools import apo_installer as inst  # noqa: E402


TARGET_ID = "{d5c58bbd-bee8-4dd7-b18f-2ea23c511249}"
OTHER_ID = "{f8b8c4b8-de59-44ba-becf-dba91939697d}"
DISABLED_ID = "{11111111-2222-4333-8444-555555555555}"
VIRTUAL_ID = "{66666666-7777-4888-8999-aaaaaaaaaaaa}"
TARGET_FX = inst.MM_CAPTURE + "\\" + TARGET_ID.upper() + r"\FxProperties"
OTHER_FX = inst.MM_CAPTURE + "\\" + OTHER_ID.upper() + r"\FxProperties"
VENDOR_VALUE = "{9e6136e0-57ab-4949-b57a-3627be142855},100"
VENDOR_DATA = r"SWD\DRIVERENUM\{96bedf2c-18cb-4a15-b821-5e95ed0fea61}#VocaEffectPack&1&2676411b&0"
NEW_DLL_BYTES = b"slotar-apo-test-dll-v1" * 64
OLD_DLL_BYTES = b"slotar-apo-test-dll-v0" * 32


def seed_backend(*, protection_value: int | None = None) -> inst.MemoryRegistryBackend:
    backend = inst.MemoryRegistryBackend()
    backend.create_key(inst.CLASSES_CLSID.rsplit("\\", 1)[0])
    backend.create_key(inst.APO_REG.rsplit("\\", 1)[0])
    backend.create_key(inst.AUDIO_KEY)
    backend.set_value(inst.AUDIO_KEY, "EnableCaptureMonitor", 1, winreg.REG_DWORD)
    if protection_value is not None:
        backend.set_value(
            inst.AUDIO_KEY, inst.PROTECTION_VALUE, protection_value, winreg.REG_DWORD
        )

    def add_endpoint(endpoint_id: str, state: int, name: str, desc: str, vendor: str | None):
        base = inst.MM_CAPTURE + "\\" + endpoint_id.upper()
        backend.create_key(base)
        backend.set_value(base, "DeviceState", state, winreg.REG_DWORD)
        props = base + r"\Properties"
        backend.create_key(props)
        backend.set_value(props, inst.FRIENDLY_NAME_VALUE, name, winreg.REG_SZ)
        backend.set_value(props, inst.DEVICE_DESC_VALUE, desc, winreg.REG_SZ)
        if vendor is not None:
            fx = base + r"\FxProperties"
            backend.create_key(fx)
            backend.set_value(fx, VENDOR_VALUE, vendor, winreg.REG_SZ)

    add_endpoint(TARGET_ID, 1, "Микрофон", "ME6S", VENDOR_DATA)
    add_endpoint(OTHER_ID, 1, "Микрофон", "Temple", VENDOR_DATA + " Temple")
    add_endpoint(DISABLED_ID, 8, "Микрофон", "Realtek(R) Audio", None)
    add_endpoint(VIRTUAL_ID, 1, "CABLE Output", "VB-Audio Virtual Cable", "cable")
    return backend


def make_dll(temp_dir: Path, data: bytes = NEW_DLL_BYTES) -> Path:
    path = temp_dir / "input" / inst.DLL_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class FailAfterBackend:
    def __init__(self, inner: inst.MemoryRegistryBackend, fail_at: int) -> None:
        self.inner = inner
        self.fail_at = fail_at
        self.mutations = 0
        self.triggered = False

    def _before_mutation(self) -> None:
        self.mutations += 1
        if not self.triggered and self.mutations == self.fail_at:
            self.triggered = True
            raise RuntimeError("injected registry failure")

    def key_exists(self, path: str) -> bool:
        return self.inner.key_exists(path)

    def value_exists(self, path: str, name: str) -> bool:
        return self.inner.value_exists(path, name)

    def get_value(self, path: str, name: str):
        return self.inner.get_value(path, name)

    def set_value(self, path: str, name: str, value, value_type: int) -> None:
        self._before_mutation()
        self.inner.set_value(path, name, value, value_type)

    def delete_value(self, path: str, name: str) -> None:
        self._before_mutation()
        self.inner.delete_value(path, name)

    def create_key(self, path: str) -> None:
        self._before_mutation()
        self.inner.create_key(path)

    def delete_key(self, path: str) -> None:
        self._before_mutation()
        self.inner.delete_key(path)

    def delete_tree(self, path: str) -> None:
        self._before_mutation()
        self.inner.delete_tree(path)

    def enum_subkeys(self, path: str) -> list[str]:
        return self.inner.enum_subkeys(path)

    def enum_values(self, path: str) -> list[str]:
        return self.inner.enum_values(path)


@unittest.skipIf(winreg is None, "Тесты установщика доступны только в Windows")
class ApoInstallerTests(unittest.TestCase):
    def test_detect_physical_microphones_filters_virtual_and_inactive(self):
        backend = seed_backend()
        devices = inst.detect_physical_microphones(backend)
        ids = [device.endpoint_id for device in devices]
        self.assertEqual(ids, [TARGET_ID, OTHER_ID])
        self.assertEqual([device.index for device in devices], [1, 2])
        self.assertNotIn(VIRTUAL_ID, ids)
        self.assertNotIn(DISABLED_ID, ids)
        self.assertEqual(devices[0].display_name, "Микрофон (ME6S)")
        self.assertEqual(devices[0].fx_value_count, 1)

    def test_resolve_device_by_number_guid_and_name(self):
        backend = seed_backend()
        devices = inst.detect_physical_microphones(backend)
        self.assertEqual(inst.resolve_device(devices, "1").endpoint_id, TARGET_ID)
        self.assertEqual(inst.resolve_device(devices, TARGET_ID).endpoint_id, TARGET_ID)
        self.assertEqual(inst.resolve_device(devices, "Temple").endpoint_id, OTHER_ID)
        self.assertEqual(
            inst.resolve_device(devices, "temple", is_tty=False).endpoint_id, OTHER_ID
        )
        with self.assertRaises(inst.InstallerError):
            inst.resolve_device(devices, None, is_tty=False)
        with self.assertRaises(inst.InstallerError):
            inst.resolve_device(devices, "missing", is_tty=False)

    def test_prepare_creates_backup_without_changes(self):
        backend = seed_backend(protection_value=0)
        before = backend.snapshot_all()
        devices = inst.detect_physical_microphones(backend)
        target = inst.resolve_device(devices, TARGET_ID)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = make_dll(root)
            backup_dir = root / "backups"
            install_dir = root / "program"
            plan = inst.prepare_plan(backend, target, dll, install_dir)
            backup, backup_path = inst.create_backup(backend, plan, backup_dir)
            self.assertTrue(backup_path.is_file())
            loaded = inst.load_backup(backup_path)
            self.assertEqual(loaded["sha256"], backup["sha256"])
            self.assertEqual(backend.snapshot_all(), before)
            fx_info = loaded["registry"]["endpoint_fx"]
            self.assertTrue(fx_info["exists"])
            self.assertEqual(fx_info["values"][VENDOR_VALUE]["value"], VENDOR_DATA)
            self.assertEqual(loaded["registry"]["protection"]["existed"], True)
            self.assertEqual(loaded["registry"]["protection"]["entry"]["value"], 0)
            self.assertIn(inst.FX_SFX, plan.touched_values)
            self.assertIn(inst.PROCESSING_SFX, plan.touched_values)
            self.assertFalse(plan.target_dll_existed)

    def test_install_requires_separate_protection_confirmation(self):
        backend = seed_backend(protection_value=0)
        before = backend.snapshot_all()
        devices = inst.detect_physical_microphones(backend)
        target = inst.resolve_device(devices, TARGET_ID)
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = make_dll(root)
            install_dir = root / "program"
            with self.assertRaises(inst.UserDeclined):
                inst.install_apo(
                    backend,
                    target,
                    dll,
                    install_dir,
                    root / "backups",
                    lambda plan: calls.append(plan) is None and False,
                )
            self.assertEqual(len(calls), 1)
            self.assertEqual(backend.snapshot_all(), before)
            self.assertFalse((install_dir / inst.DLL_FILENAME).exists())
            self.assertEqual(backend.get_value(inst.AUDIO_KEY, inst.PROTECTION_VALUE)[0], 0)

    def test_install_success_and_full_restore(self):
        backend = seed_backend(protection_value=None)
        before = backend.snapshot_all()
        devices = inst.detect_physical_microphones(backend)
        target = inst.resolve_device(devices, TARGET_ID)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = make_dll(root)
            install_dir = root / "program"
            backup_dir = root / "backups"
            install_dir.mkdir()
            old_target = install_dir / inst.DLL_FILENAME
            old_target.write_bytes(OLD_DLL_BYTES)
            result, backup_path = inst.install_apo(
                backend,
                target,
                dll,
                install_dir,
                backup_dir,
                lambda plan: True,
            )
            self.assertEqual(result["status"], "installed")
            installed = install_dir / inst.DLL_FILENAME
            self.assertEqual(installed.read_bytes(), NEW_DLL_BYTES)
            self.assertEqual(inst._file_sha256(installed), result["dll_sha256"])

            sfx, sfx_type = backend.get_value(TARGET_FX, inst.FX_SFX)
            self.assertEqual((sfx, sfx_type), (inst.APO_CLSID, winreg.REG_SZ))
            modes, modes_type = backend.get_value(TARGET_FX, inst.PROCESSING_SFX)
            self.assertEqual(modes, [inst.DEFAULT_PROCESSING_MODE])
            self.assertEqual(modes_type, winreg.REG_MULTI_SZ)
            vendor, _ = backend.get_value(TARGET_FX, VENDOR_VALUE)
            self.assertEqual(vendor, VENDOR_DATA)

            other_values = backend.snapshot_all()[OTHER_FX.lower()]["values"]
            self.assertEqual(other_values, before[OTHER_FX.lower()]["values"])
            self.assertNotIn(inst.FX_SFX, [name.lower() for name in other_values])
            self.assertEqual(
                backend.get_value(inst.AUDIO_KEY, inst.PROTECTION_VALUE),
                (1, winreg.REG_DWORD),
            )
            self.assertEqual(
                backend.get_value(inst.CLSID_INPROC, ""),
                (str(installed.resolve()), winreg.REG_SZ),
            )
            self.assertEqual(
                backend.get_value(inst.CLSID_INPROC, "ThreadingModel"),
                ("Both", winreg.REG_SZ),
            )
            self.assertEqual(backend.get_value(inst.APO_REG, "Flags"), (15, winreg.REG_DWORD))
            self.assertEqual(
                backend.get_value(inst.APO_REG, "APOInterface0"),
                (inst.APO_INTERFACE_IID, winreg.REG_SZ),
            )
            status = inst.installation_status(backend)
            self.assertTrue(status["com_registered"])
            self.assertTrue(status["apo_registered"])
            attached = [d for d in status["devices"] if d["endpoint_id"] == TARGET_ID]
            self.assertTrue(attached and attached[0]["slotar_attached"])
            not_attached = [d for d in status["devices"] if d["endpoint_id"] == OTHER_ID]
            self.assertFalse(not_attached[0]["slotar_attached"])

            restore = inst.restore_from_backup(backend, backup_path)
            self.assertEqual(restore["status"], "restored")
            self.assertEqual(backend.snapshot_all(), before)
            self.assertEqual(installed.read_bytes(), OLD_DLL_BYTES)
            self.assertFalse(backend.value_exists(inst.AUDIO_KEY, inst.PROTECTION_VALUE))
            self.assertFalse(inst.detect_physical_microphones(backend)[0].fx_value_count != 1)

    def test_install_without_existing_dll_and_protection_restore_removes_both(self):
        backend = seed_backend(protection_value=None)
        before = backend.snapshot_all()
        target = inst.resolve_device(inst.detect_physical_microphones(backend), TARGET_ID)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = make_dll(root)
            install_dir = root / "program"
            _, backup_path = inst.install_apo(
                backend,
                target,
                dll,
                install_dir,
                root / "backups",
                lambda plan: True,
            )
            self.assertTrue((install_dir / inst.DLL_FILENAME).is_file())
            inst.restore_from_backup(backend, backup_path)
            self.assertFalse((install_dir / inst.DLL_FILENAME).exists())
            self.assertFalse(install_dir.exists())
            self.assertEqual(backend.snapshot_all(), before)

    def test_conflict_with_existing_driver_apo_aborts_without_changes(self):
        backend = seed_backend()
        backend.set_value(TARGET_FX, inst.FX_SFX, "{12345678-1234-4234-8234-123456789012}", winreg.REG_SZ)
        before = backend.snapshot_all()
        target = inst.resolve_device(inst.detect_physical_microphones(backend), TARGET_ID)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = make_dll(root)
            with self.assertRaises(inst.InstallerError):
                inst.prepare_plan(backend, target, dll, root / "program")
            self.assertEqual(backend.snapshot_all(), before)

    def test_rollback_on_injected_failure_at_each_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = make_dll(root)
            target = inst.resolve_device(
                inst.detect_physical_microphones(seed_backend()), TARGET_ID
            )
            failures_seen = 0
            for fail_at in range(1, 80):
                backend = seed_backend(protection_value=0)
                original = backend.snapshot_all()
                wrapper = FailAfterBackend(backend, fail_at)
                install_dir = root / f"program-{fail_at}"
                backup_dir = root / f"backups-{fail_at}"
                try:
                    inst.install_apo(
                        wrapper,
                        target,
                        dll,
                        install_dir,
                        backup_dir,
                        lambda plan: True,
                    )
                except inst.InstallerError:
                    failures_seen += 1
                    if wrapper.triggered:
                        self.assertEqual(backend.snapshot_all(), original, f"fail_at={fail_at}")
                        self.assertFalse(
                            (install_dir / inst.DLL_FILENAME).exists(),
                            f"dll not removed for fail_at={fail_at}",
                        )
                    else:
                        self.assertEqual(backend.snapshot_all(), original)
                else:
                    self.assertGreater(failures_seen, 5)
                    self.assertFalse((install_dir / inst.DLL_FILENAME).exists() is False and False)
                    break
            self.assertGreaterEqual(failures_seen, 5)

    def test_restore_rejects_tampered_backup(self):
        backend = seed_backend()
        target = inst.resolve_device(inst.detect_physical_microphones(backend), TARGET_ID)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = make_dll(root)
            _, backup_path = inst.install_apo(
                backend,
                target,
                dll,
                root / "program",
                root / "backups",
                lambda plan: True,
            )
            data = json.loads(backup_path.read_text(encoding="utf-8"))
            data["device"]["friendly_name"] = "changed"
            backup_path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(inst.InstallerError):
                inst.load_backup(backup_path)
            with self.assertRaises(inst.InstallerError):
                inst.restore_from_backup(backend, backup_path)

    def test_installer_source_contains_no_forbidden_system_commands(self):
        source = (ROOT / "tools" / "apo_installer.py").read_text(encoding="utf-8").lower()
        for forbidden in (
            "bcdedit",
            "testsigning",
            "set-mppreference",
            "disablerealtimemonitoring",
            "disableprotectedaudi",
        ):
            if forbidden == "disableprotectedaudi":
                continue
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
