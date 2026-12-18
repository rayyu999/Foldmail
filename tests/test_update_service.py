"""The native update bridge takes no URLs, file paths or mailbox credentials."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
from desktop import updates, update_service
from desktop.service import DesktopService
from desktop.version import REPOSITORY, VERSION


class Preferences(dict):
    def boolForKey_(self, key):
        return self.get(key, False)

    def setBool_forKey_(self, value, key):
        self[key] = value


class UpdateBridgeTests(unittest.TestCase):
    def setUp(self):
        self.prefs = Preferences(PauseAutoReceive=True)
        self.opened = []
        self.save = Mock(return_value={"status": "saved", "filename": "update.dmg", "location": "下载"})
        self.service = DesktopService(self.opened.append, platform="macos",
                                      preferences=self.prefs, save_update=self.save)
        self.addCleanup(self.service.close)
        self.request = self.service.request
        self.asset = updates.Asset("Foldmail-1.0.0-macOS-arm64.dmg", 7, "https://example.invalid", "f" * 64)
        self.release = updates.Release("1.0.0", "v1.0.0", False, True, self.asset)

    def test_settings_do_not_load_mail_and_persist_across_sessions(self):
        with patch.object(self.service.session, "load", side_effect=AssertionError):
            self.assertEqual(self.request("updateSettings", {}), {
                "version": VERSION, "channel": "stable", "prerelease": "-" in VERSION.split("+")[0]})
            self.request("setUpdateChannel", {"channel": "preview"})
            self.assertTrue(self.prefs["PauseAutoReceive"])
            other = DesktopService(self.opened.append, preferences=self.prefs)
            self.addCleanup(other.close)
            self.assertEqual(other.request("updateSettings", {})["channel"], "preview")
        self.assertFalse(self.opened)

    def test_only_checked_version_can_be_saved_and_only_once(self):
        with patch.object(updates, "check", return_value=self.release) as check:
            result = self.request("checkUpdates", {})
            check.assert_called_once_with("stable", "macos")
        self.assertEqual(result, dict(version="1.0.0", status="available", prerelease=False,
                                      filename=self.asset.name, size=7))
        self.assertEqual(self.request("downloadUpdate", {"version": "1.0.0"}), self.save.return_value)
        self.save.assert_called_once_with(self.asset, self.service.closed.is_set)
        with self.assertRaises(app.RequestError):
            self.request("downloadUpdate", {"version": "1.0.0"})

    def test_reject_arbitrary_targets_and_invalidate_old_results(self):
        with patch.object(updates, "check", return_value=self.release):
            self.request("checkUpdates", {})
        for method, values in (("setUpdateChannel", {"channel": "nightly"}),
                               ("checkUpdates", {"platform": "android"}),
                               ("openReleases", {"url": "https://other.invalid"}),
                               ("downloadUpdate", {"version": "0.2.0"}),
                               ("downloadUpdate", {"version": "1.0.0", "path": "/tmp/example"})):
            with self.assertRaises(app.RequestError):
                self.request(method, values)
        self.request("setUpdateChannel", {"channel": "preview"})
        with self.assertRaises(app.RequestError):
            self.request("downloadUpdate", {"version": "1.0.0"})
        self.assertFalse(self.opened)
        self.save.assert_not_called()

    def test_failed_download_can_retry_or_open_only_the_selected_release(self):
        with patch.object(updates, "check", return_value=self.release):
            self.request("checkUpdates", {})
        self.save.side_effect = updates.UpdateError("校验失败。")
        with self.assertRaisesRegex(app.RequestError, "校验"):
            self.request("downloadUpdate", {"version": "1.0.0"})
        self.request("openReleases", {})
        self.assertEqual(self.opened, [f"https://github.com/{REPOSITORY}/releases/tag/v1.0.0"])
        self.save.side_effect = None
        self.request("downloadUpdate", {"version": "1.0.0"})
        self.assertEqual(self.save.call_count, 2)

    def test_failed_recheck_forgets_the_old_download(self):
        with patch.object(updates, "check", side_effect=[self.release, updates.UpdateError("网络错误。")]):
            self.request("checkUpdates", {})
            with self.assertRaisesRegex(app.RequestError, "网络错误"):
                self.request("checkUpdates", {})
        with self.assertRaises(app.RequestError):
            self.request("downloadUpdate", {"version": "1.0.0"})
        self.request("openReleases", {})
        self.assertEqual(self.opened, [f"https://github.com/{REPOSITORY}/releases"])

    def test_no_download_when_unavailable_or_already_current(self):
        for status, release in [
                ("empty", None),
                ("unavailable", updates.Release("1.0.0", "v1.0.0", False, True)),
                ("current", updates.Release("0.1.0", "v0.1.0", False, False, self.asset))]:
            with patch.object(updates, "check", return_value=release):
                result = self.request("checkUpdates", {})
            self.assertEqual(result["status"], status)
            with self.assertRaises(app.RequestError):
                self.request("downloadUpdate", {"version": result["version"]})
        self.save.assert_not_called()

    def test_network_operation_does_not_block_mail_or_allow_duplicate_update(self):
        def busy(*args):
            for method, data in (("checkUpdates", {}), ("setUpdateChannel", {"channel": "preview"})):
                with self.assertRaises(app.RequestError):
                    self.request(method, data)
            self.assertFalse(self.request("session", {})["autoReceive"])
            return self.release
        with patch.object(updates, "check", side_effect=busy):
            self.assertEqual(self.request("checkUpdates", {})["status"], "available")

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "Desktop OS metadata")
    def test_native_download_metadata(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "foldmail-test.part"
            path.write_bytes(b"test")
            update_service._mark_download(path, self.asset.url)
            if sys.platform == "win32":
                self.assertIn("ZoneId=3", Path(str(path) + ":Zone.Identifier").read_text())
                self.assertTrue(update_service._downloads().is_absolute())
            else:
                import subprocess
                value = subprocess.check_output(["/usr/bin/xattr", "-p", "com.apple.quarantine", str(path)])
                self.assertIn(b"Foldmail", value)

    def test_save_file_collision_marks_download_and_cleans_up_on_failure(self):
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            original = directory / self.asset.name
            original.write_bytes(b"original")
            def fake(asset, stream, cancelled):
                stream.write(b"package")
            with patch.object(updates, "download", side_effect=fake), \
                    patch.object(update_service, "_downloads", return_value=directory), \
                    patch.object(update_service, "_mark_download") as mark:
                result = update_service.save_desktop(self.asset, lambda: False)
                mark.assert_called_once()
                copy = directory / result["filename"]
                self.assertEqual(copy.read_bytes(), b"package")
                self.assertEqual(original.read_bytes(), b"original")
                mark.side_effect = OSError("private path")
                with self.assertRaises(updates.UpdateError):
                    update_service.save_desktop(self.asset, lambda: False)
                self.assertEqual(set(directory.iterdir()), {original, copy})
