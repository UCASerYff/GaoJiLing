#!/usr/bin/env python3
"""Regression checks for install-time data preservation and manual backups."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("gaojiling_release_safety", ROOT / "Scripts/release-safety.py")
safety = importlib.util.module_from_spec(SPEC)
# The non-macOS guard tests supply manifests directly and never open Darwin FDs.
with patch.object(os, "O_DIRECTORY", getattr(os, "O_DIRECTORY", 0), create=True):
    SPEC.loader.exec_module(safety)


class AutomaticBackupRemovalTests(unittest.TestCase):
    def test_restore_does_not_create_a_recovery_backup(self):
        source = (ROOT / "Sources/MonitorStore.swift").read_text(encoding="utf-8")
        restore = source.split("func restoreFullBackup()", 1)[1].split("func clearSavedData", 1)[0]
        self.assertNotIn("exportBackup", restore)
        self.assertNotIn("恢复前安全备份", restore)
        self.assertNotIn("recoveryFile", restore)
        self.assertIn("restoreBackup(backup)", restore)

    def test_manual_export_remains_available(self):
        source = (ROOT / "Sources/MonitorStore.swift").read_text(encoding="utf-8")
        export = source.split("func exportFullBackup()", 1)[1].split("func restoreFullBackup", 1)[0]
        self.assertIn("exportBackup", export)
        self.assertIn("NSSavePanel", export)

    def test_installer_has_no_automatic_backup_or_rollback_archive(self):
        installer = (ROOT / "Scripts/install.sh").read_text(encoding="utf-8")
        for forbidden in ("backup-data.py", "GaoJiLing-Backups", "ProgramRollback", " archive ", "restore-original"):
            self.assertNotIn(forbidden, installer)
        self.assertFalse((ROOT / "Scripts/backup-data.py").exists())

    def test_installer_unregisters_the_old_path_only_after_moving_it(self):
        installer = (ROOT / "Scripts/install.sh").read_text(encoding="utf-8")
        replacement = installer.split('OLD_IDENTITY="$(python3', 1)[1].split(
            'python3 "$SAFETY" move-app --app "$NEW_APP"', 1
        )[0]
        self.assertNotIn('unregister_exact "$DESTINATION"', replacement)
        self.assertIn(
            'python3 "$SAFETY" move-app --app "$DESTINATION" --output "$OLD_APP"',
            replacement,
        )
        self.assertIn('unregister-exact --app "$OLD_APP"', installer)

    def test_settings_do_not_promise_an_automatic_backup(self):
        settings = (ROOT / "Sources/SettingsView.swift").read_text(encoding="utf-8")
        self.assertNotIn("并先自动备份当前数据", settings)
        self.assertIn("不会自动备份当前数据", settings)
        self.assertIn("导出完整备份", settings)

    def test_installer_requires_data_before_moving_existing_app(self):
        installer = (ROOT / "Scripts/install.sh").read_text(encoding="utf-8")
        after_stop = installer.split("stop_product || exit 1", 1)[1]
        before_replacement = after_stop.split("REPLACEMENT_STARTED=true", 1)[0]
        self.assertIn('if [[ -e "$DESTINATION" || -L "$DESTINATION" ]]; then', before_replacement)
        self.assertIn('OLD_IDENTITY="$(python3 "$SAFETY" identity --app "$DESTINATION")"', before_replacement)
        self.assertIn("user_data_options=(--require-database)", before_replacement)
        self.assertIn('record-user-data --output "$INSTALL_RECORD/user-data-before.json" "${user_data_options[@]}" || exit 1', before_replacement)


class UpgradeDataGuardTests(unittest.TestCase):
    def test_existing_app_rejects_missing_directory_or_invalid_database(self):
        directory = {"type": "directory"}
        empty_file = {"type": "file", "sha256": hashlib.sha256(b"").hexdigest()}
        cases = [
            ({"exists": False}, "原用户资料目录"),
            ({"exists": True, "tree": {"": empty_file}}, "原用户资料目录"),
            ({"exists": True, "tree": {"": directory}}, "monitor.sqlite"),
            ({"exists": True, "tree": {"": directory, "monitor.sqlite": directory}}, "monitor.sqlite"),
            ({"exists": True, "tree": {"": directory, "monitor.sqlite": empty_file}}, "monitor.sqlite"),
        ]
        for data, message in cases:
            with self.subTest(data=data), patch.object(safety, "user_data_state", return_value={"data": data}), \
                    patch.object(safety, "write_json") as write:
                with self.assertRaisesRegex(RuntimeError, message):
                    safety.record_user_data(Path("before.json"), require_database=True)
                write.assert_not_called()

    def test_valid_database_and_fresh_install_allow_absent_preferences(self):
        database = {"type": "file", "sha256": hashlib.sha256(b"synthetic database").hexdigest()}
        candidates = [
            (True, {"exists": True, "tree": {"": {"type": "directory"}, "monitor.sqlite": database}}),
            (False, {"exists": False}),
        ]
        output = Path("before.json")
        for upgrading, data in candidates:
            state = {"data": data, "preferences": {"exists": False}}
            with self.subTest(upgrading=upgrading), patch.object(safety, "user_data_state", return_value=state), \
                    patch.object(safety, "write_json") as write:
                safety.record_user_data(output, require_database=upgrading)
                write.assert_called_once_with(output, state)

    def test_cli_passes_through_upgrade_mode(self):
        for upgrading in (False, True):
            arguments = ["release-safety.py", "record-user-data", "--output", "before.json"]
            if upgrading:
                arguments.append("--require-database")
            with self.subTest(upgrading=upgrading), patch.object(sys, "argv", arguments), \
                    patch.object(safety, "record_user_data") as record:
                self.assertEqual(safety.main(), 0)
                record.assert_called_once_with(Path("before.json"), require_database=upgrading)

    @unittest.skipUnless(sys.platform == "darwin", "requires the native macOS nofollow file reader")
    def test_native_guard_reads_only_its_synthetic_fixture(self):
        with tempfile.TemporaryDirectory(prefix="gaojiling-guard-", suffix=".noindex", dir="/private/tmp") as work:
            root = Path(work)
            data = root / "Data"
            output = root / "before.json"
            with patch.object(safety, "DATA", data), patch.object(safety, "PREFERENCES", root / "absent.plist"):
                for missing in ("原用户资料目录", "monitor.sqlite"):
                    with self.assertRaisesRegex(RuntimeError, missing):
                        safety.record_user_data(output, require_database=True)
                    self.assertFalse(output.exists())
                    data.mkdir(exist_ok=True)
                database = data / "monitor.sqlite"
                database.write_bytes(b"")
                with self.assertRaisesRegex(RuntimeError, "monitor.sqlite"):
                    safety.record_user_data(output, require_database=True)
                self.assertFalse(output.exists())
                database.write_bytes(b"synthetic database")
                safety.record_user_data(output, require_database=True)
                safety.verify_user_data(output)
                self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["preferences"], {"exists": False})
                self.assertEqual(database.read_bytes(), b"synthetic database")


if __name__ == "__main__":
    unittest.main()
