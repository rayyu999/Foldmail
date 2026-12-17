"""Desktop integration tests with an isolated callback and no real mail."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from desktop.service import DesktopService, trusted_page


class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.opened = []
        self.service = DesktopService(self.opened.append, port=0)
        self.addCleanup(self.service.close)

    def test_only_main_mail_page_can_use_the_native_bridge(self):
        path = app.PUBLIC / "index.html"
        self.assertTrue(trusted_page(True, path.as_uri()))
        self.assertFalse(trusted_page(False, path.as_uri()))
        self.assertFalse(trusted_page(True, "https://example.org/index.html"))
        self.assertFalse(trusted_page(True, (Path.home() / "index.html").as_uri()))

    def test_external_links_are_allowlisted(self):
        result = self.service.request("external", {"url": "https://mail.qq.com/"})
        self.assertEqual(result, {})
        self.assertEqual(self.opened, ["https://mail.qq.com/"])
        for url in ("file:///etc/hosts", "https://mail.qq.com.bad.example/", "https://mail.qq.com@evil.test"):
            with self.assertRaises(app.RequestError):
                self.service.request("external", {"url": url})

    @patch.dict("os.environ", GOOGLE_CLIENT_ID="example", GOOGLE_CLIENT_SECRET="example")
    @patch.object(app.providers, "exchange", return_value={
        "provider": "gmail", "email": "demo@example.org", "access_token": "private",
    })
    def test_login_callback_consumed_once(self, exchange):
        from urllib.parse import parse_qs, urlsplit
        from urllib.error import HTTPError
        from urllib.request import urlopen
        import threading
        import time
        result = []

        def login():
            result.append(self.service.request("oauth", {"provider": "gmail"}))

        task = threading.Thread(target=login, daemon=True)
        task.start()
        for _ in range(100):
            if self.opened:
                break
            time.sleep(0.02)
        query = parse_qs(urlsplit(self.opened[0]).query)
        url = query["redirect_uri"][0]
        self.assertTrue(url.startswith("http://localhost:"))
        with self.assertRaises(HTTPError) as rejected:
            urlopen(url + "?state=wrong&code=bogus", timeout=3)
        with rejected.exception as response:
            self.assertEqual(response.code, 400)
        exchange.assert_not_called()
        with urlopen(url + "?state=" + query["state"][0] + "&code=fake", timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertNotIn(b"private", response.read())
        task.join(3)
        self.assertFalse(task.is_alive())
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result[0]["account"]["email"], "demo@example.org")
        exchange.assert_called_once()
        self.assertEqual(len(self.service.request("session", {})["accounts"]), 1)

    def test_no_browser_or_mailbox_required_to_start(self):
        self.assertEqual(self.service.request("session", {})["accounts"], [])
        self.assertEqual(self.opened, [])
        with self.assertRaises(app.RequestError):
            self.service.request("send", {"accountId": "demo-only"})

    @patch.dict("os.environ", {"MICROSOFT_CLIENT_ID": ""}, clear=True)
    def test_builtin_outlook_can_be_overridden_without_returning_the_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.service.config = Path(tmp) / "example.env"
            self.assertTrue(self.service.request("session", {})["oauth"]["outlook"])
            self.service.config.write_text("MICROSOFT_CLIENT_ID=example-id\nGOOGLE_CLIENT_SECRET=private\n")
            result = self.service.request("reloadConfiguration", {})
            self.assertEqual(result, {"oauth": {"gmail": False, "outlook": True}})
            self.assertEqual(app.providers._oauth_client("outlook"), ("example-id", ""))
            self.assertNotIn("private", json.dumps(result))

    @patch.dict("os.environ", {}, clear=True)
    def test_reload_replaces_client_and_removes_missing_or_empty_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.service.config = Path(tmp) / "settings.env"
            path.write_text("GOOGLE_CLIENT_ID=wrong\nGOOGLE_CLIENT_SECRET=old\nMICROSOFT_CLIENT_ID=first\n")
            self.service.request("reloadConfiguration", {})
            path.write_text("GOOGLE_CLIENT_ID=correct\nGOOGLE_CLIENT_SECRET=new\nMICROSOFT_CLIENT_ID=\n")
            flags = self.service.request("reloadConfiguration", {})
            self.assertEqual(flags, {"oauth": {"gmail": True, "outlook": True}})
            self.assertEqual(app.providers._oauth_client("outlook"), ("932cd398-ea7a-4a1d-aac4-fa1d9491e903", ""))
            self.assertEqual(app.providers._oauth_client("gmail"), ("correct", "new"))
            path.write_text("GOOGLE_CLIENT_ID=correct\n")
            self.assertFalse(self.service.request("reloadConfiguration", {})["oauth"]["gmail"])

    @patch.dict("os.environ", {}, clear=True)
    def test_failed_read_or_active_login_keeps_last_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.service.config = Path(tmp) / "settings.env"
            path.write_text("MICROSOFT_CLIENT_ID=original\n")
            self.service.request("reloadConfiguration", {})
            path.write_text("MICROSOFT_CLIENT_ID=changed\n")
            with self.service.login_lock, self.assertRaises(app.RequestError):
                self.service.request("reloadConfiguration", {})
            for raw in (b"MICROSOFT_CLIENT_ID=bad\xff", b"MICROSOFT_CLIENT_ID=bad\0value", None):
                if raw is None:
                    path.unlink()
                else:
                    path.write_bytes(raw)
                with self.assertRaises(app.RequestError):
                    self.service.request("reloadConfiguration", {})
                self.assertEqual(app.providers._oauth_client("outlook"), ("original", ""))

    @patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "from-launcher"}, clear=True)
    def test_reload_only_changes_values_owned_by_the_settings_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.service.config = Path(tmp) / "settings.env"
            path.write_text("GOOGLE_CLIENT_ID=from-file\nGOOGLE_CLIENT_SECRET=first\n", encoding="utf-8-sig")
            self.service.reload_configuration()  # same entry point as desktop startup
            self.assertEqual(app.providers._oauth_client("gmail"), ("from-launcher", "first"))
            path.write_text("GOOGLE_CLIENT_ID=\nGOOGLE_CLIENT_SECRET=second\n")
            self.service.request("reloadConfiguration", {})
            self.assertEqual(app.providers._oauth_client("gmail"), ("from-launcher", "second"))
            path.write_text("GOOGLE_CLIENT_SECRET=third\n")
            self.service.request("reloadConfiguration", {})
            self.assertEqual(app.providers._oauth_client("gmail"), ("from-launcher", "third"))
