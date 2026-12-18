"""Synthetic WebView packets and in-memory transfer peers only."""
import json
import time
import unittest
from unittest.mock import patch

from test_android import AndroidBridge, Device
from test_transfer import Link


INVITATION = ":".join(("FOLDMAIL1", "192.168.9.2", "54321", "send", "a" * 64, "b" * 64))


class AndroidTransferTest(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.device.transferVisible = self.device.readerVisible
        self.addCleanup(self.device.cache.cleanup)
        self.bridge = AndroidBridge(self.device)
        self.addCleanup(self.bridge.close)

    def request(self, method, data, scanned=None, *, reject=False):
        packet = json.dumps(dict(id=3, method=method, data=data))
        key, result, error = json.loads(self.bridge.reply(packet, scanned))
        self.assertEqual(3, key)
        if reject:
            self.assertIsNone(result)
            self.assertTrue(error)
            self.assertNotIn("secret", error)
            return error
        self.assertIsNone(error)
        return result

    def test_scan_only_accepts_the_native_result_on_the_foreground_page(self):
        for source in ("camera", "image"):
            self.assertEqual({"invitation": INVITATION},
                             self.request("transferScan", {"source": source}, INVITATION))
        for data in ({"source": "uri"}, {"source": ["camera"]}, {},
                     {"source": "image", "invitation": INVITATION}):
            self.request("transferScan", data, INVITATION, reject=True)
        self.request("transferScan", {"source": "image"}, reject=True)
        self.request("transferInfo", {}, INVITATION, reject=True)
        self.device.visible = False
        self.request("transferScan", {"source": "image"}, INVITATION, reject=True)
        self.request("transferStart", {"direction": "receive", "invitation": INVITATION}, reject=True)
        self.assertEqual([], self.device.urls)

    def test_rejected_scans_do_not_return_the_qr_or_navigate(self):
        for code in ("https://example.invalid/secret", "secret", INVITATION + ":secret",
                     INVITATION.replace("192.168.9.2", "127.0.0.1"),
                     INVITATION.replace("54321", "99999"), INVITATION[:-1], INVITATION + "\n"):
            self.request("transferScan", {"source": "image"}, code, reject=True)
        error = self.request("transferScan", {"source": "camera"}, "denied", reject=True)
        self.assertIn("图片", error)
        self.assertEqual([], self.device.urls)

    def test_can_join_but_never_host_and_hide_closes_the_connection(self):
        self.assertEqual({"interfaces": [], "canSend": False}, self.request("transferInfo", {}))
        self.request("transferStart", {"direction": "receive", "address": "192.168.9.1"}, reject=True)
        for method in ("transferNetworks", "bindTransferSocket", "hide", "transferUnknown"):
            self.request(method, {}, reject=True)
        link = Link()
        link.peer = Link()
        with patch("desktop.transfer.Transport", return_value=link):
            joined = self.request("transferStart", {"direction": "receive", "invitation": INVITATION})
        data = {"session": joined["session"]}
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = self.request("transferStatus", data)
            if status["phase"] == "verify":
                break
            time.sleep(0.01)
        self.assertEqual("001234", status["code"])
        self.bridge.hide()
        self.assertTrue(link.closed)
        status = self.request("transferStatus", data)
        self.assertEqual("error", status["phase"])
        self.assertNotIn("code", status)
        self.assertEqual({}, self.request("transferCancel", data))
