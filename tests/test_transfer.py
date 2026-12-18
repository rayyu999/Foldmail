"""Synthetic accounts and in-memory peers. No real provider calls."""
import json
import queue
import threading
import time
import unittest
from unittest.mock import patch

import app
import providers
from desktop.service import DesktopService


class Vault:
    def __init__(self):
        self.files = {}

    def load_all(self):
        return list(self.files.values()), 0

    def save(self, record):
        self.files[record["id"]] = record

    def remove(self, key):
        self.files.pop(key, None)


class Link:
    """Record exactly what crossed the TLS boundary."""
    def __init__(self):
        self.inbox = queue.Queue()
        self.frames = []
        self.closed = False

    def host(self, address, direction):
        return "test-invitation"

    def accept(self):
        return "001234"

    def join(self, invitation, direction):
        return "001234"

    def send(self, frame):
        if self.closed:
            raise OSError
        raw = json.dumps(frame)
        self.frames.append(raw)
        self.peer.inbox.put(json.loads(raw))

    def recv(self):
        message = self.inbox.get(timeout=4)
        if message is None:
            raise OSError
        return message

    def check(self):
        if self.closed:
            raise OSError

    def close(self):
        if not self.closed:
            self.closed = True
            self.inbox.put(None)
            self.peer.inbox.put(None)


def selected(rows, *with_code):
    return [{"id": row["id"], "credential": row["email"] in with_code}
            for row in rows if row.get("status") != "skipped"]


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.source, self.dest = (DesktopService(self.fail, vault=Vault()) for _ in range(2))
        for svc in (self.source, self.dest):
            self.addCleanup(svc.close)
            svc.request("session", {})
        self.link, self.other = Link(), Link()
        self.link.peer = self.other
        self.other.peer = self.link
        self.states = {}
        self.responses = []
        self.password = self.enterContext(patch.object(providers, "connect_password",
            side_effect=lambda provider, email, password: dict(provider=provider, email=email, password=password)))

    def account(self, email="one@qq.com", secret="fixture-code", *, remember=True, target=None):
        svc = target or self.source
        if secret:
            profile = dict(provider="qq", email=email, password=secret)
        else:
            profile = dict(provider="gmail", email=email, refresh_token="never-move-this", google_auth="desktop")
        return svc.session.connect(profile, dict(remember=remember))["account"]["id"]

    def action(self, svc, name="Status", **opts):
        data = dict(session=self.states[svc], **opts)
        result = svc.request("transfer" + name, data)
        self.responses.append(json.dumps(result))
        return result

    def wait(self, svc, phase):
        deadline = time.monotonic() + 3
        while True:
            state = self.action(svc)
            if state["phase"] == phase:
                return state
            if state["phase"] == "error" or time.monotonic() >= deadline:
                self.fail(f"expected {phase}, got {state}")
            time.sleep(0.01)

    def pair(self, reverse=False):
        first, second = (self.dest, self.source) if reverse else (self.source, self.dest)
        with patch("desktop.transfer.Transport", side_effect=[self.link, self.other]):
            invite = first.request("transferStart", dict(address="192.168.1.5",
                                     direction="receive" if reverse else "send"))
            self.states[first] = invite["session"]
            joined = second.request("transferStart", dict(invitation=invite["invitation"],
                                     direction="send" if reverse else "receive"))
            self.states[second] = joined["session"]
        for svc in (self.source, self.dest):
            self.assertEqual(self.wait(svc, "verify")["code"], "001234")
        self.action(self.source, "Confirm")
        self.assertNotIn("qq.com", str(self.link.frames + self.other.frames))
        self.action(self.dest, "Confirm")
        return self.wait(self.source, "choose")["items"]

    def offer(self, rows, *codes):
        self.action(self.source, "Offer", items=selected(rows, *codes))
        return self.wait(self.dest, "preview")["items"]

    def test_empty_device_can_receive_without_a_logged_in_user(self):
        info = self.dest.request("transferInfo", {})
        self.assertFalse(info["canSend"])
        self.assertIsInstance(info["interfaces"], list)
        with self.assertRaises(app.RequestError):
            self.dest.request("transferStart", dict(direction="send", address="192.168.1.5"))

    def test_only_mutually_selected_credentials_move_and_no_cache_or_tokens(self):
        key = self.account()
        self.source.session.accounts[key].remote["m"] = {"subject": "private-subject"}
        self.account("two@qq.com", "declined-secret")
        self.account("three@qq.com", "temporary-secret", remember=False)
        self.account("test@gmail.com", None)
        rows = self.pair()
        self.assertEqual([r["credential"] for r in rows], [True, True, False, False])
        with self.assertRaises(app.RequestError):
            self.action(self.source, "Offer", items=selected(rows, "test@gmail.com"))
        preview = self.offer(rows, "one@qq.com", "two@qq.com")
        self.assertNotIn("fixture-code", str(self.link.frames))
        self.action(self.dest, "Accept", items=selected(preview, "one@qq.com"), remember=True)
        result = self.wait(self.dest, "results")
        self.wait(self.source, "sent")
        self.assertEqual([r["status"] for r in result["items"]], ["connected", "login", "login", "login"])
        self.assertNotEqual(result["items"][0]["account"]["id"], key)
        self.password.assert_called_once_with("qq", "one@qq.com", "fixture-code")
        self.assertEqual(len(self.dest.session.vault.files), 1)
        self.assertEqual(len(self.source.session.accounts), 4)
        self.assertTrue(self.link.closed and self.other.closed)
        wire = str(self.link.frames + self.other.frames)
        self.assertNotIn("fixture-code", str(self.responses))
        for secret in ["private-subject", "declined-secret", "temporary-secret", "never-move-this"]:
            self.assertNotIn(secret, wire + str(self.responses))

    def test_reverse_direction_duplicate_and_oauth_identity_guard(self):
        self.account()
        self.account("test@gmail.com", None)
        self.account("ONE@qq.com", "existing", target=self.dest)
        preview = self.offer(self.pair(reverse=True), "one@qq.com")
        self.assertEqual(preview[0]["status"], "skipped")
        self.action(self.dest, "Accept", items=selected(preview), remember=False)
        result = self.wait(self.dest, "results")
        login = result["items"][-1]["id"]
        for email, status in (("wrong@gmail.com", "failed"), ("TEST@gmail.com", "connected")):
            with patch.object(self.dest, "login", return_value=dict(provider="gmail", email=email, access_token="private")):
                item = self.action(self.dest, "Login", id=login)["items"][-1]
                self.assertEqual(item["status"], status)
        self.assertEqual(len(self.dest.session.accounts), 2)
        self.assertEqual(len(self.dest.session.vault.files), 1)
        self.assertNotIn("private", str(self.responses))
        self.password.assert_not_called()

    def test_reauthorization_and_stale_actions_cannot_export_replacement_password(self):
        key = self.account()
        preview = self.offer(self.pair(), "one@qq.com")
        self.source.session.connect(dict(provider="qq", email="one@qq.com", password="replacement"),
                                    {"reconnectId": key})
        self.action(self.dest, "Accept", items=selected(preview, "one@qq.com"), remember=False)
        self.wait(self.source, "error")
        self.wait(self.dest, "error")
        self.assertNotIn("replacement", str(self.link.frames))
        self.password.assert_not_called()
        self.action(self.source, "Cancel")
        with self.assertRaises(app.RequestError):
            self.action(self.source, "Confirm")
