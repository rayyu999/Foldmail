"""Synthetic accounts and in-memory peers. No real provider calls."""
import json
import queue
import threading
import time
import unittest
from unittest.mock import patch
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor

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

    def send(self, frame, guard=nullcontext):
        with guard():
            self._write(frame)

    def _write(self, frame):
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

    def finish_receive(self):
        self.send({"type": "received"})
        self.close()
        self.importing = True

    def check(self):
        if self.closed and not getattr(self, "importing", False):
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
        if name == "Login" and "attempt" not in opts:
            opts["attempt"] = self.action(svc).get("attempt", "")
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

    def test_incomplete_transfer_denies_unexpected_secrets_and_over_capacity(self):
        self.account()
        self.account("two@qq.com")
        for i in range(11):
            self.account(f"local{i}@qq.com", target=self.dest)
        preview = self.offer(self.pair())
        self.assertEqual(self.action(self.dest)["capacity"], 1)
        for choice in ([], selected(preview), selected(preview[:1], "one@qq.com"),
                       selected(preview[:1]) * 2, [{"id": "x" * 22, "credential": False}]):
            with self.assertRaises(app.RequestError):
                self.action(self.dest, "Accept", items=choice, remember=False)
        original = self.link._write

        def tamper(frame):
            if frame["type"] == "data":
                frame["credentials"][preview[0]["id"]] = "unrequested"
            original(frame)

        self.link._write = tamper
        self.action(self.dest, "Accept", items=selected(preview[:1]), remember=False)
        self.wait(self.dest, "error")
        self.password.assert_not_called()
        self.assertNotIn("unrequested", str(self.responses))

    def test_partial_import_and_retry_without_remembering_secrets(self):
        self.account()
        self.account("two@qq.com", "second")
        preview = self.offer(self.pair(), "one@qq.com", "two@qq.com")
        self.password.side_effect = [
            providers.ProviderError("private-error"),
            dict(provider="qq", email="two@qq.com", password="second"),
            dict(provider="qq", email="one@qq.com", password="new-secret"),
        ]
        self.action(self.dest, "Accept", items=selected(preview, "one@qq.com", "two@qq.com"), remember=False)
        rows = self.wait(self.dest, "results")["items"]
        self.assertEqual([r["status"] for r in rows], ["failed", "connected"])
        with self.assertRaises(app.RequestError):
            self.action(self.dest, "Login", id=rows[1]["id"], password="replace")
        done = self.action(self.dest, "Login", id=rows[0]["id"], password="new-secret")
        self.assertEqual([r["status"] for r in done["items"]], ["connected", "connected"])
        self.assertFalse(self.dest.session.vault.files)
        self.assertNotIn("private-error", str(self.responses))
        self.assertNotIn("new-secret", str(self.responses))

    def test_hide_or_cancel_during_validation_does_not_commit_late_results(self):
        self.account()
        preview = self.offer(self.pair(), "one@qq.com")
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def delay(provider, email, password):
            entered.set()
            release.wait(timeout=3)
            finished.set()
            return dict(provider=provider, email=email, password=password)

        self.password.side_effect = delay
        self.action(self.dest, "Accept", items=selected(preview, "one@qq.com"), remember=True)
        self.assertTrue(entered.wait(timeout=3))
        self.dest.transfer.hide()
        self.assertTrue(self.other.closed)
        release.set()
        self.assertTrue(finished.wait(timeout=2))
        self.wait(self.dest, "error")
        self.assertFalse(self.dest.session.accounts)
        self.assertFalse(self.dest.session.vault.files)

    def test_cancel_waiting_verification_discards_remaining_credentials(self):
        self.account()
        self.account("two@qq.com", "do-not-keep")
        codes = ("one@qq.com", "two@qq.com")
        rows = self.offer(self.pair(), *codes)
        run = self.dest.transfer.current
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def delay(provider, email, password):
            started.set()
            release.wait(timeout=4)
            return dict(provider=provider, email=email, password=password)

        self.password.side_effect = delay
        self.action(self.dest, "Accept", items=selected(rows, *codes), remember=True)
        self.assertTrue(started.wait(3))
        self.assertEqual(list(run.pending.values()), ["do-not-keep"])
        self.action(self.dest, "Cancel")
        self.assertFalse(run.pending)
        release.set()
        run.worker.join(timeout=3)
        self.assertFalse(run.worker.is_alive())
        self.assertFalse(self.dest.session.accounts)
        self.password.assert_called_once()

    def test_locked_retry_cannot_write_or_start_another_transfer(self):
        self.account()
        preview = self.offer(self.pair())
        self.action(self.dest, "Accept", items=selected(preview), remember=True)
        state = self.wait(self.dest, "results")
        with ThreadPoolExecutor(max_workers=1) as pool:
            entered, release = threading.Event(), threading.Event()

            def delay(provider, email, password):
                entered.set()
                release.wait(timeout=3)
                return dict(provider=provider, email=email, password=password)

            self.password.side_effect = delay
            pending = pool.submit(self.action, self.dest, "Login", id=state["items"][0]["id"], password="retry")
            self.assertTrue(entered.wait(2))
            self.dest.transfer.screen_locked(True)
            release.set()
            with self.assertRaises(app.RequestError):
                pending.result(timeout=2)
            with patch("desktop.transfer.Transport") as create, self.assertRaises(app.RequestError):
                self.dest.request("transferStart", dict(direction="receive", invitation="unused"))
            create.assert_not_called()
        self.dest.transfer.screen_locked(False)
        self.assertFalse(self.dest.session.accounts)
        self.assertFalse(self.dest.session.vault.files)

    def test_oauth_cancel_before_start_and_before_commit_is_scoped_and_retryable(self):
        self.account("one!test@gmail.com", None)
        rows = self.offer(self.pair())
        self.action(self.dest, "Accept", items=selected(rows), remember=False)
        state = self.wait(self.dest, "results")
        key = state["items"][0]["id"]
        first = state["attempt"]
        with patch.object(self.dest, "login") as start:
            self.action(self.dest, "CancelLogin", attempt=first)
            state = self.action(self.dest, "Login", id=key, attempt=first)
            start.assert_not_called()
        self.assertEqual(state["items"][0]["status"], "login")
        second = state["attempt"]
        self.assertNotEqual(first, second)
        run = self.dest.transfer.current
        save = run._save

        def cancel_then_save(*args):
            self.action(self.dest, "CancelLogin", attempt=second)
            return save(*args)

        profile = dict(provider="gmail", email="one!test@gmail.com", access_token="private")
        with patch.object(self.dest, "login", return_value=profile):
            with patch.object(run, "_save", side_effect=cancel_then_save):
                state = self.action(self.dest, "Login", id=key, attempt=second)
            self.assertEqual(state["items"][0]["status"], "login")
            self.assertFalse(self.dest.session.accounts)
            self.assertFalse(self.dest.cancel_login.is_set())
            self.dest.transfer.hide()
            self.assertEqual(self.dest.request("transferInfo", {})["resume"], state)
            self.action(self.dest, "CancelLogin", attempt=second)
            self.assertEqual(self.action(self.dest, "Login", id=key)["items"][0]["status"], "connected")
        self.action(self.dest, "Cancel")
        self.assertNotIn("resume", self.dest.request("transferInfo", {}))

    def test_disconnect_between_export_and_nonblocking_write_rejects_stale_secret(self):
        key = self.account()
        rows = self.offer(self.pair(), "one@qq.com")
        send = self.link.send

        def disconnect(frame, *args, **kwargs):
            if frame["type"] == "data":
                self.source.request("disconnect", {"accountId": key})
            send(frame, *args, **kwargs)

        self.link.send = disconnect
        self.action(self.dest, "Accept", items=selected(rows, "one@qq.com"), remember=True)
        self.assertIn("变更", self.wait(self.source, "error")["message"])
        self.assertNotIn("fixture-code", str(self.link.frames))
        self.wait(self.dest, "error")
        self.password.assert_not_called()

    def test_network_notification_stops_even_if_interface_address_is_unchanged(self):
        self.account()
        self.pair()
        self.source.transfer.network_changed()
        self.assertTrue(self.link.closed)
        self.assertIn("局域网", self.wait(self.source, "error")["message"])

    def test_cancel_does_not_queue_behind_a_busy_mailbox_before_save(self):
        self.account()
        rows = self.offer(self.pair())
        self.action(self.dest, "Accept", items=selected(rows), remember=True)
        result = self.wait(self.dest, "results")
        run = self.dest.transfer.current
        start, resume, saving = threading.Event(), threading.Event(), threading.Event()
        save = run._save

        def delayed(*args):
            start.set()
            resume.wait(3)
            with run.condition:
                saving.set()
                save(*args)

        with patch.object(run, "_save", side_effect=delayed), ThreadPoolExecutor(max_workers=2) as pool:
            login = pool.submit(self.action, self.dest, "Login", id=rows[0]["id"], password="new",
                                attempt=result["attempt"])
            self.assertTrue(start.wait(2))
            with self.dest.session.lock:
                resume.set()
                self.assertTrue(saving.wait(2))
                cancel = pool.submit(self.action, self.dest, "Cancel")
                self.assertTrue(run.revoked.wait(2))
            cancel.result(timeout=2)
            with self.assertRaises(app.RequestError):
                login.result(timeout=2)
        self.assertFalse(self.dest.session.accounts)
        self.assertFalse(self.dest.session.vault.files)

    def test_screen_lock_does_not_queue_behind_account_check_before_send(self):
        self.account()
        rows = self.offer(self.pair(), "one@qq.com")
        run = self.source.transfer.current
        send = self.link.send
        ready, release, checking = threading.Event(), threading.Event(), threading.Event()

        def delayed(frame, **kwargs):
            if frame["type"] == "data":
                ready.set()
                release.wait(3)
                with run.condition:
                    checking.set()
                    return send(frame, **kwargs)
            return send(frame, **kwargs)

        self.link.send = delayed
        self.action(self.dest, "Accept", items=selected(rows, "one@qq.com"), remember=True)
        self.assertTrue(ready.wait(2))
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.source.session.lock:
                release.set()
                self.assertTrue(checking.wait(2))
                lock = pool.submit(self.source.transfer.screen_locked, True)
                self.assertTrue(run.revoked.wait(2))
            lock.result(timeout=2)
        run.worker.join(timeout=2)
        self.assertFalse(run.worker.is_alive())
        self.assertNotIn("fixture-code", str(self.link.frames))
        self.password.assert_not_called()

    def test_invalid_network_on_receipt_never_imports(self):
        self.account()
        rows = self.offer(self.pair(), "one@qq.com")
        with patch.object(self.other, "send", side_effect=(
                lambda frame: self.other._write(frame) if frame["type"] == "accept"
                else self._raise_changed_network())):
            self.action(self.dest, "Accept", items=selected(rows, "one@qq.com"), remember=True)
            self.wait(self.dest, "error")
        self.password.assert_not_called()
        self.assertFalse(self.dest.session.vault.files)

    @staticmethod
    def _raise_changed_network():
        from desktop.transfer_transport import TransportError
        raise TransportError("局域网已变化，请重新扫码。")

    def test_network_switch_during_import_drops_secrets_before_validation_returns(self):
        self.account()
        self.account("two@qq.com", "second")
        emails = ("one@qq.com", "two@qq.com")
        rows = self.offer(self.pair(), *emails)
        run = self.dest.transfer.current
        entered, resume = threading.Event(), threading.Event()
        self.addCleanup(resume.set)

        def delay(provider, email, password):
            entered.set()
            resume.wait(4)
            return dict(provider=provider, email=email, password=password)

        self.password.side_effect = delay
        self.action(self.dest, "Accept", items=selected(rows, *emails), remember=True)
        self.assertTrue(entered.wait(2))
        self.other.check = self._raise_changed_network
        self.wait(self.dest, "error")
        self.assertFalse(run.pending)
        resume.set()
        run.worker.join(timeout=2)
        self.assertFalse(run.worker.is_alive())
        self.assertFalse(self.dest.session.accounts)
        self.assertFalse(self.dest.session.vault.files)
        self.password.assert_called_once()

    def test_untrusted_manifest_injected_host_or_oauth_credential_is_rejected(self):
        from desktop.transfer import _manifest
        item = dict(id="a" * 22, provider="gmail", email="one@gmail.com", method="oauth", credential=False)
        for bad in [dict(item, host="user.invalid"), dict(item, credential=True),
                    dict(item, email="bad\ninput"), dict(item, method="other"),
                    dict(item, method="password", provider="outlook"), dict(item, id="1"),
                    dict(item, credential=1), dict(item, refresh_token="never")]:
            with self.assertRaises(app.RequestError):
                _manifest([bad])
        self.assertEqual(_manifest([item, dict(item, id="b" * 22, email="ONE@gmail.com")]), [item])

    def test_real_tls_and_session_exchange_in_both_directions(self):
        # Test-only adapters keep all traffic on loopback. Production rejects loopback.
        from desktop import transfer_transport as lan
        self.enterContext(patch.object(lan, "_desktop_networks", return_value=[("127.0.0.1/8", 1)]))
        self.enterContext(patch.object(lan, "_private", return_value=True))
        self.enterContext(patch.object(lan, "_peer", return_value=True))
        self.enterContext(patch.object(lan, "_bind_interface"))
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                email = f"source{int(reverse)}@qq.com"
                self.account(email)
                first, second = (self.dest, self.source) if reverse else (self.source, self.dest)
                host = first.request("transferStart", dict(direction="receive" if reverse else "send",
                                                          address="127.0.0.1"))
                self.states[first] = host["session"]
                join = second.request("transferStart", dict(direction="send" if reverse else "receive",
                                                           invitation=host["invitation"]))
                self.states[second] = join["session"]
                code = self.wait(first, "verify")["code"]
                self.assertEqual(code, self.wait(second, "verify")["code"])
                for svc in (first, second):
                    self.action(svc, "Confirm")
                rows = self.wait(self.source, "choose")["items"]
                preview = self.offer([r for r in rows if r["email"] == email], email)
                self.action(self.dest, "Accept", items=selected(preview, email), remember=True)
                imported, = self.wait(self.dest, "results")["items"]
                self.assertEqual((imported["status"], imported["account"]["email"]), ("connected", email))
                self.wait(self.source, "sent")
                for svc in (first, second):
                    self.action(svc, "Cancel")
