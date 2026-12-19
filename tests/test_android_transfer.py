"""Synthetic WebView packets, isolated loopback TLS and in-memory peers."""
import json
import time
import unittest
from unittest.mock import patch

import providers
from desktop import transfer_transport as lan
from desktop.service import DesktopService
from test_android import AndroidBridge, Device
from test_transfer import Link, Vault, selected


INVITATION = ":".join(("FOLDMAIL1", "192.168.9.2", "54321", "send", "a" * 64, "b" * 64))


class AndroidTransferTest(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.device.transferVisible = self.device.readerVisible
        self.device.transferUnlocked = lambda: True
        self.device.cancelTransferLogin = lambda: setattr(self.device, "cancelled", True)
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
        self.assertNotIn("synthetic-secret", str(result))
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

    def test_phone_and_desktop_exchange_over_tls_then_restore_only_remembered_accounts(self):
        # Only the network selection is synthetic. Exercise both real service adapters,
        # the native scan validation and the framed, pinned TLS protocol in both roles.
        loopback = "127.0.0.1"
        self.device.transferNetworks = lambda: json.dumps([loopback + "/8"])
        self.device.bindTransferSocket = lambda fd, ip: ip == loopback and fd >= 0
        self.enterContext(patch.object(lan, "_desktop_networks", return_value=[(loopback + "/8", 1)]))
        self.enterContext(patch.object(lan, "_private", side_effect=lambda ip: ip.is_loopback))
        self.enterContext(patch.object(lan, "_peer", side_effect=lambda local, ip, networks: ip.is_loopback))
        self.enterContext(patch.object(lan, "_bind_interface"))
        profile = dict(provider="qq", email="synthetic@qq.com", password="synthetic-secret")
        validate = self.enterContext(patch.object(providers, "connect_password", return_value=profile))
        original = DesktopService(self.fail, vault=Vault())
        self.addCleanup(original.close)
        original.session.connect(profile, {"remember": True})

        def exchange(desktop, phone_sends):
            host = desktop.request("transferStart", dict(address=loopback,
                direction="receive" if phone_sends else "send"))
            scan = self.request("transferScan", {"source": "image"}, host["invitation"])
            client = self.request("transferStart", dict(**scan, direction="send" if phone_sends else "receive"))

            def phone(method, **fields):
                return self.request("transfer" + method, dict(session=client["session"], **fields))

            def computer(method, **fields):
                return desktop.request("transfer" + method, dict(session=host["session"], **fields))

            def wait(call, phase):
                end = time.monotonic() + 5
                while True:
                    state = call("Status")
                    if state["phase"] == phase:
                        return state
                    if state["phase"] == "error" or time.monotonic() >= end:
                        self.fail(f"expected {phase}, got {state['phase']}")
                    time.sleep(0.01)

            self.assertEqual(wait(phone, "verify")["code"], wait(computer, "verify")["code"])
            phone("Confirm")
            computer("Confirm")
            source, dest = (phone, computer) if phone_sends else (computer, phone)
            choice = selected(wait(source, "choose")["items"], profile["email"])
            source("Offer", items=choice)
            preview = wait(dest, "preview")
            self.assertEqual(choice, selected(preview["items"], profile["email"]))
            dest("Accept", items=choice, remember=not phone_sends)
            row, = wait(dest, "results")["items"]
            self.assertEqual(row["status"], "connected")
            self.assertEqual(row["account"]["remembered"], not phone_sends)
            wait(source, "sent")
            phone("Cancel")
            computer("Cancel")
            return row["account"]

        imported = exchange(original, False)
        self.bridge.close()
        self.bridge = AndroidBridge(self.device)
        self.addCleanup(self.bridge.close)
        self.assertEqual(self.request("session", {})["accounts"], [imported])
        target = DesktopService(self.fail, vault=Vault())
        self.addCleanup(target.close)
        temporary = exchange(target, True)
        self.assertNotEqual(temporary["id"], imported["id"])
        self.assertEqual(self.request("session", {})["accounts"], [imported])
        self.assertEqual(validate.call_count, 2)
        self.assertFalse(target.session.vault.files)
        target.close()
        reopened = DesktopService(self.fail, vault=target.session.vault)
        self.addCleanup(reopened.close)
        self.assertFalse(reopened.request("session", {})["accounts"])
