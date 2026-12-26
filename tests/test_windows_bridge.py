"""Bridge tests use a disposable Windows profile and no remote mail services."""
import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows bridge")
class WindowsBridgeTests(unittest.TestCase):
    def setUp(self):
        from desktop import windows_main
        self.impl = windows_main
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "收信 目录"
        self.opened = []
        self.events = []
        self.make_bridge()

    def make_bridge(self):
        self.bridge = self.impl.Bridge(self.root, launch=self.opened.append, control=self.events.append)
        self.addCleanup(self.bridge.service.close)

    def packet(self, method, data=None, ident=1):
        return json.dumps(dict(id=ident, method=method, data=data or {}), ensure_ascii=False)

    def call(self, *args, **kw):
        return self.bridge.reply(self.packet(*args, **kw))

    def test_receiving_settings_survive_restart_without_changing_foreground_mail(self):
        settings = {"background": True, "interval": 30, "notifications": False}
        self.assertEqual(self.call("receiveSettings")[1],
                         {"background": False, "interval": 15, "notifications": False})
        with patch.object(self.impl, "notifications_available", side_effect=AssertionError("unexpected prompt")):
            self.assertIsNone(self.call("setReceiveSettings", settings)[2])
        self.bridge.service.close()
        self.make_bridge()
        self.assertEqual(self.call("receiveSettings"), [1, settings, None])
        self.assertTrue(self.call("session")[1]["autoReceive"])
        with patch.object(self.impl, "notifications_available", return_value=False):
            denied = self.call("setReceiveSettings", {**settings, "notifications": True})
            self.assertIn("通知权限", denied[2])
        self.assertEqual(self.call("receiveSettings"), [1, settings, None])
        with patch.object(self.impl, "notifications_available", return_value=True):
            self.assertIsNone(self.call("setReceiveSettings", {**settings, "notifications": True})[2])
        self.bridge.service.close()
        self.make_bridge()
        self.assertTrue(self.call("receiveSettings")[1]["notifications"])
        self.assertFalse(any(event.startswith("#notify:") for event in self.events))
        self.events.clear()
        self.bridge.notify(1)
        self.assertIsNone(self.call("setReceiveSettings", settings)[2])
        self.assertEqual(self.events, ["#notify:1", "#notifications:off"])

    def test_only_native_counts_and_cache_changes_reach_the_host(self):
        for value in (0, -1, True, 1.5, "1\n#activate", {"subject": "private"}):
            self.bridge.notify(value)
        self.assertTrue(self.call("notify", {"count": 2, "subject": "private"})[2])
        self.bridge.notify(3)
        self.bridge.inbox_changed()
        self.bridge.service.close()
        self.bridge.notify(5)
        self.bridge.inbox_changed()
        self.assertEqual(self.events, ["#notify:3", "#inbox:changed"])

    def test_minimizing_and_restoring_the_host_update_background_visibility(self):
        device = self.bridge.service.reader.device

        def packets():
            yield b"#window:hidden\n"
            self.assertFalse(device.visible)
            yield b"#window:visible\n"
            self.assertTrue(device.visible)
            yield b""

        source = packets()

        class Input:
            def readline(self, limit):
                return next(source)

        self.impl.serve(self.bridge, Input(), BytesIO())
        self.assertTrue(self.bridge.service.closed.is_set())

    def test_external_image_choice_survives_restart(self):
        self.assertEqual(self.call("imageSettings"), [1, {"autoImages": True}, None])
        self.assertTrue(self.call("setImageSettings", {"autoImages": 1})[2])
        self.assertEqual(self.call("setImageSettings", {"autoImages": False}), [1, {"autoImages": False}, None])
        self.bridge.service.close()
        self.make_bridge()
        self.assertEqual(self.call("imageSettings"), [1, {"autoImages": False}, None])
        self.assertTrue(self.call("session")[1]["autoReceive"])
        self.assertEqual(self.call("updateSettings")[1]["channel"], "stable")

    def test_update_channel_is_independent_and_persists(self):
        self.assertEqual(self.call("updateSettings")[1]["channel"], "stable")
        self.assertEqual(self.call("setUpdateChannel", {"channel": "preview"})[1]["channel"], "preview")
        self.bridge.service.close()
        self.make_bridge()
        self.assertEqual(self.call("updateSettings")[1]["channel"], "preview")
        self.assertTrue(self.call("session")[1]["autoReceive"])
        self.call("autoReceive", {"enabled": False})
        self.call("setUpdateChannel", {"channel": "stable"})
        self.assertFalse(self.call("session")[1]["autoReceive"])

    def test_session_and_preferences_survive_restart_without_mailbox_files(self):
        self.assertEqual(self.call("session")[1]["accounts"], [])
        self.assertEqual(self.call("autoReceive", {"enabled": False}), [1, {}, None])
        self.bridge.service.close()
        self.make_bridge()
        self.assertFalse(self.call("session")[1]["autoReceive"])
        self.assertFalse((self.root / "Mailboxes").exists())
        self.assertEqual(self.call("badge", {"count": 6}), [1, {}, None])
        self.assertEqual(self.events, ["#badge:6"])
        self.assertTrue(self.call("badge", {"count": -1})[2])

    @patch.dict("os.environ", {"MICROSOFT_CLIENT_ID": "", "MICROSOFT_CLIENT_SECRET": ""})
    def test_configuration_and_external_allowlist(self):
        self.root.mkdir(exist_ok=True, parents=True)
        config = self.root / "settings.env"
        config.write_text("MICROSOFT_CLIENT_ID=private-value\n", encoding="utf-8")
        reply = self.call("reloadConfiguration")
        self.assertTrue(reply[1]["oauth"]["outlook"])
        self.assertNotIn("private-value", str(reply))
        with patch.object(self.impl.subprocess, "Popen") as editor:
            self.assertEqual(self.call("editConfiguration"), [1, {}, None])
            self.assertEqual(Path(editor.call_args.args[0][-1]), config)
        self.assertIn("private-value", config.read_text(encoding="utf-8"))
        self.assertTrue(self.call("external", {"url": "file:///C:/Windows/win.ini"})[2])
        self.assertEqual(self.opened, [])
        self.assertEqual(self.call("external", {"url": "https://mail.qq.com/"}), [1, {}, None])
        self.assertEqual(self.opened, ["https://mail.qq.com/"])

    def test_protocol_rejects_invalid_and_oversized_packets_and_hides_errors(self):
        for raw in ("{", "[]", '{"method":"session"}', self.packet("session", ident=True),
                    self.packet("session", ["a"]), self.packet("session", {"value": "A" * 524288})):
            self.assertIsNone(self.bridge.reply(raw))
        with patch.object(self.bridge.service, "request", side_effect=OSError("private-token")):
            result = self.call("session", ident=45)
            self.assertEqual(result[:2], [45, None])
            self.assertTrue(result[2])
            self.assertNotIn("private-token", str(result))
        self.assertTrue(self.call("unknownMethod")[2])

    def test_only_host_can_confirm_install_or_reveal_for_the_original_request(self):
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / "Foldmail-1.0.0-Windows-x64-Setup (1).exe"
        path.write_bytes(b"fixture")
        digest = hashlib.sha256(b"fixture").hexdigest()
        self.bridge.service.updates.saved = dict(path=path, size=7, sha256=digest)
        encoded = base64.b64encode(str(path).encode("utf-8")).decode("ascii")
        for key, method, action in [(2**32, "installUpdate", "install"), (7, "revealUpdate", "reveal")]:
            self.assertIsNone(self.call(method, ident=key), "worker must not report premature success")
            self.assertEqual(self.events.pop(), f"#{action}:{key}:{digest}:{encoded}")
            self.assertTrue(self.call(method, {"path": str(path)})[2])
        self.assertEqual(self.events, [])
        self.bridge.control = None
        self.assertEqual(self.call("installUpdate"), [1, {"status": "unavailable"}, None])
        self.bridge.control = self.events.append
        path.write_bytes(b"changed")
        self.assertEqual(self.call("revealUpdate"), [1, {"status": "invalid"}, None])
        self.assertEqual(self.call("installUpdate"), [1, {"status": "unavailable"}, None])
        self.assertEqual(self.events, [])

    def test_pipe_returns_utf8_and_cancels_blocked_login_before_shutdown(self):
        import queue
        arrived = threading.Event()
        packets = queue.Queue()
        replies = queue.Queue()
        service = self.bridge.service
        def fake_login(name):
            arrived.set()
            if not service.cancel_login.wait(5):
                raise RuntimeError("timeout")
            raise self.impl.app.RequestError("已取消授权。")
        class Input:
            def readline(self, limit):
                return packets.get(timeout=6)
        class Output(BytesIO):
            def write(self, data):
                replies.put(json.loads(data.decode("utf-8")))
                return len(data)
        with patch.object(self.impl.providers, "configured", return_value=True), patch.object(service, "login", fake_login):
            thread = threading.Thread(target=self.impl.serve, args=(self.bridge, Input(), Output()), daemon=True)
            thread.start()
            packets.put((self.packet("oauth", {"provider":"outlook"}) + "\n").encode())
            self.assertTrue(arrived.wait(4))
            packets.put((self.packet("cancelLogin", ident=2) + "\n").encode())
            results = {i: (result, error) for i, result, error in (replies.get(timeout=4), replies.get(timeout=4))}
            self.assertIn("取消", results[1][1])
            self.assertEqual(results[2], ({}, None))
            packets.put(b"")
            thread.join(timeout=4)
            self.assertFalse(thread.is_alive())
            self.assertTrue(service.closed.is_set())
