"""The native update bridge takes no URLs, file paths or mailbox credentials."""
import hashlib
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
from desktop import updates, update_service
from desktop.service import DesktopService
from desktop.version import REPOSITORY, VERSION


class WindowsDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.started = threading.Event()
        self.resume = threading.Event()
        self.closed = threading.Event()
        self.opened = []
        self.jobs = []
        self.service = update_service.UpdateService("windows", None, self.opened.append, None, self.closed.is_set)
        self.request = self.service.request
        self.name = "Foldmail-1.0.0-Windows-x64-Setup.exe"
        url = f"https://github.com/{REPOSITORY}/releases/download/v1.0.0/{self.name}"
        self.asset = updates.Asset(self.name, 6, url, hashlib.sha256(b"abcdef").hexdigest())
        self.release = updates.Release("1.0.0", "v1.0.0", False, True, self.asset)
        with patch.object(updates, "check", return_value=self.release):
            self.request("checkUpdates", {})
        self.attempt = 0
        for target, attr, kwargs in [
                (update_service, "_downloads", dict(return_value=self.folder)),
                (update_service, "_mark_download", {}),
                (updates, "_send", dict(side_effect=self.send))]:
            patcher = patch.object(target, attr, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.drain)

    def send(self, *args):
        self.attempt += 1
        response = Mock(status=200)
        response.getheader.return_value = "6"
        response.read.side_effect = [b"abcdef", b""]

        def chunks():
            yield b"ab"
            self.started.set()
            if not self.resume.wait(5):
                raise TimeoutError()
            yield b"cdef"
            yield b""

        response.read1.side_effect = chunks() if self.attempt == 1 else [b"abcdef", b""]
        return Mock(), response

    def drain(self):
        self.resume.set()
        for job in self.jobs:
            job.join(5)
            self.assertFalse(job.is_alive())

    def start(self):
        info = self.request("downloadUpdate", {"version": "1.0.0"})
        self.assertEqual(info["status"], "downloading")
        self.jobs.append(self.service.job)
        return {"id": info["id"]}

    def test_progress_cancel_retry_and_late_completion_are_isolated(self):
        first = self.start()
        self.assertTrue(self.started.wait(3))
        self.assertEqual(self.request("downloadStatus", first)["received"], 2)
        self.request("openReleases", {})
        self.assertEqual(self.opened, [f"https://github.com/{REPOSITORY}/releases/tag/v1.0.0"])
        for method, data in [("downloadUpdate", {"version": "1.0.0"}), ("checkUpdates", {}),
                             ("setUpdateChannel", {"channel": "preview"}), ("cancelDownload", {"id": True}),
                             ("downloadStatus", dict(first, url="https://example.invalid"))]:
            with self.assertRaises(app.RequestError):
                self.request(method, data)
        self.assertEqual(self.request("cancelDownload", first)["status"], "cancelled")
        second = self.start()
        self.assertNotEqual(first, second)
        with self.assertRaises(app.RequestError):
            self.request("cancelDownload", first)
        self.drain()
        self.assertEqual(self.request("downloadStatus", second)["status"], "saved")
        self.assertEqual(list(self.folder.iterdir()), [self.folder / self.name])
        self.assertEqual((self.folder / self.name).read_bytes(), b"abcdef")
        with self.assertRaises(app.RequestError):
            self.request("downloadUpdate", {"version": "1.0.0"})

    def save(self):
        first = self.start()
        self.drain()
        state = self.request("downloadStatus", first)
        self.assertEqual(state["status"], "saved")
        return Path(state["location"])

    def test_verify_again_on_each_install_or_reveal_without_claiming_success(self):
        for method in ("installUpdate", "revealUpdate"):
            self.assertEqual(self.request(method, {}), {"status": "unavailable"})
        path = self.save()
        for method in ("installUpdate", "revealUpdate", "installUpdate"):
            for data in ({"path": str(path)}, {"version": "1.0.0"}, {"sha256": self.asset.sha256}):
                with self.assertRaises(app.RequestError):
                    self.request(method, data)
            verified = self.request(method, {})
            self.assertEqual(verified.path, path)
            self.assertEqual(verified.sha256, self.asset.sha256)
        path.write_bytes(b"abcdef" + b"g")
        self.assertEqual(self.request("revealUpdate", {}), {"status": "invalid"})
        self.assertEqual(self.request("installUpdate", {}), {"status": "unavailable"})

    def test_tampered_or_missing_package_is_invalid_and_forgotten(self):
        path = self.save()
        path.write_bytes(b"abcdeg")
        self.assertEqual(self.request("installUpdate", {}), {"status": "invalid"})
        self.assertEqual(self.request("installUpdate", {}), {"status": "unavailable"})
        with patch.object(updates, "check", return_value=self.release):
            self.request("checkUpdates", {})
        path = self.save()
        path.unlink()
        self.assertEqual(self.request("installUpdate", {}), {"status": "invalid"})

    def test_package_replaced_by_directory_is_invalid(self):
        path = self.save()
        path.unlink()
        path.mkdir()
        self.assertEqual(self.request("revealUpdate", {}), {"status": "invalid"})
        self.assertEqual(self.request("installUpdate", {}), {"status": "unavailable"})

    def test_temporary_read_error_keeps_package_for_reverification(self):
        path = self.save()
        busy = PermissionError("sharing violation")
        busy.winerror = 32
        with patch.object(Path, "open", side_effect=busy):
            for method in ("installUpdate", "revealUpdate"):
                self.assertEqual(self.request(method, {}), {"status": "unavailable", "code": 32})
        self.assertEqual(self.request("installUpdate", {}), update_service.VerifiedInstaller(path, self.asset.sha256))
        with patch.object(Path, "stat", side_effect=PermissionError()):
            self.assertEqual(self.request("revealUpdate", {}), {"status": "unavailable"})
        path.write_bytes(b"abcdeg")
        self.assertEqual(self.request("installUpdate", {}), {"status": "invalid"})

    @unittest.skipUnless(sys.platform == "win32", "Windows file sharing")
    def test_retry_after_exclusive_windows_handle_is_closed(self):
        import ctypes
        from ctypes import wintypes

        path = self.save()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.restype = wintypes.HANDLE
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        handle = create(str(path), 0x80000000, 0, None, 3, 0, None)  # GENERIC_READ, no sharing, OPEN_EXISTING
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            self.assertEqual(self.request("installUpdate", {})["status"], "unavailable")
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
        self.assertEqual(self.request("installUpdate", {}), update_service.VerifiedInstaller(path, self.asset.sha256))

    def test_channel_change_drops_saved_package(self):
        self.save()
        self.request("setUpdateChannel", {"channel": "preview"})
        self.assertEqual(self.request("installUpdate", {}), {"status": "unavailable"})
        self.assertEqual(self.request("revealUpdate", {}), {"status": "unavailable"})

    def test_no_progress_times_out_even_while_read_is_blocked(self):
        with patch.object(update_service.time, "monotonic", return_value=10) as clock:
            first = self.start()
            self.assertTrue(self.started.wait(3))
            clock.return_value = 41
            with self.assertRaisesRegex(app.RequestError, "超时"):
                self.request("downloadStatus", first)
            self.drain()
        self.assertEqual(list(self.folder.iterdir()), [])
        second = self.start()
        self.drain()
        self.assertEqual(self.request("downloadStatus", second)["status"], "saved")

    def test_closing_application_cannot_publish_a_late_download(self):
        self.start()
        self.assertTrue(self.started.wait(3))
        self.closed.set()
        self.drain()
        self.assertEqual(list(self.folder.iterdir()), [])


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
        self.assertEqual(self.request("installUpdate", {}), {"status": "unavailable"})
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
