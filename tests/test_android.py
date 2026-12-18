"""Synthetic device storage, account records and OAuth callbacks only."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import providers

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android/app/src/main/python"))
from android_backend import AndroidBridge


class Device:
    def __init__(self):
        self.records = {}
        self.paused = False
        self.urls = []
        self.cancelled = False

    def isLoginCancelled(self):
        return self.cancelled

    def listRecords(self):
        return list(self.records)

    def readRecord(self, key):
        return self.records[key]

    def saveRecord(self, key, raw):
        self.records[key] = raw

    def removeRecord(self, key):
        del self.records[key]

    def openUrl(self, url):
        self.urls.append(url)

    def autoReceive(self):
        return not self.paused

    def setAutoReceive(self, enabled):
        self.paused = not enabled


class AndroidTest(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.bridge = AndroidBridge(self.device)
        self.addCleanup(lambda: self.bridge.close())

    def call(self, method, **data):
        packet = json.dumps(dict(id=7, method=method, data=data))
        key, result, error = json.loads(self.bridge.reply(packet))
        self.assertEqual(key, 7)
        self.assertIsNone(error)
        self.assertNotIn("test-password", json.dumps(result))
        return result

    def connect(self, remember):
        with patch.object(providers, "connect_password", side_effect=lambda p, e, pw: dict(provider=p, email=e, password=pw)):
            return self.call("connect", provider="qq", email="test@qq.com", password="test-password",
                             remember=remember)["account"]["id"]

    def reopen(self):
        self.bridge.close()
        self.bridge = AndroidBridge(self.device)
        return self.call("session")

    def test_offline_paging_flags_and_disconnect(self):
        self.assertTrue(self.call("session")["oauth"]["outlook"])
        self.call("autoReceive", enabled=False)
        key = self.connect(True)
        first = providers.InboxPage([{"id": "5:2", "body": "第一页"}], "5:2:1", source="imap:5")
        last = providers.InboxPage([{"id": "5:1", "body": "更早的信"}], source="imap:5")
        with patch.object(providers, "fetch_inbox", side_effect=[first, last]) as fetch:
            self.assertTrue(self.call("inbox", accountId=key)["hasMore"])
            self.assertFalse(self.reopen()["autoReceive"])
            self.assertFalse(self.call("inbox", accountId=key, more=True)["hasMore"])
            self.assertEqual(fetch.call_args.kwargs["cursor"], "5:2:1")
        self.call("patch", id="5:1", accountId=key, fields={"starred": True})
        self.reopen()
        self.assertTrue(any(m["starred"] and m["body"] == "更早的信"
                            for m in self.call("cached", accountId=key)["messages"]))
        self.call("disconnect", accountId=key)
        self.assertFalse(self.device.records)

    def test_temporary_account_and_corrupt_storage_are_isolated(self):
        self.connect(False)
        self.assertFalse(self.device.records)
        self.assertEqual(self.reopen()["accounts"], [])
        key = self.connect(True)
        wrong = "c" * 22
        self.device.records[wrong] = self.device.records[key]
        session = self.reopen()
        self.assertTrue(session["storageWarning"])
        self.assertEqual([a["id"] for a in session["accounts"]], [key])
        self.assertIn(wrong, self.device.records)

    def test_cancel_during_authorization_cannot_commit_a_login(self):
        def exchange(provider):
            self.device.cancelled = True
            return dict(provider=provider, email="fake@example.org", refresh_token="test-token")

        with patch.object(self.bridge.service, "login", side_effect=exchange):
            response = self.bridge.reply(json.dumps(dict(id=9, method="oauth",
                data={"provider": "outlook", "remember": True})))
        self.assertIn("已取消", json.loads(response)[2])
        self.assertEqual(self.call("session")["accounts"], [])
        self.assertFalse(self.device.records)

    def test_rejects_forbidden_methods_and_redacts_exception_details(self):
        for method in ("editConfiguration", "reloadConfiguration", "external", "openMailLink", "oauth"):
            packet = dict(id=2, method=method, data={"url": "file:///data", "provider": "gmail"})
            self.assertTrue(json.loads(self.bridge.reply(json.dumps(packet)))[2])
        self.assertEqual(self.device.urls, [])
        with patch.object(providers, "connect_password", side_effect=RuntimeError("private info")):
            reply = self.bridge.reply(json.dumps(dict(id=2, method="connect", data={
                "provider": "qq", "email": "a@qq.com", "password": "test-password"})))
            self.assertNotIn("private info", reply)
            self.assertNotIn("test-password", reply)
            self.assertTrue(json.loads(reply)[2])
        for raw in ("[]", "bad", '{"id":true,"method":"session","data":{}}', "x" * 530000):
            self.assertIsNone(self.bridge.reply(raw))
