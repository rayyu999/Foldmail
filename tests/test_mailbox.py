"""All identities, responses, keys, and encrypted records are test fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app
import providers
from desktop.service import DesktopService
from desktop.vault import Vault


class MemoryVault:
    def __init__(self):
        self.files = {}
        self.deny = False

    def load_all(self):
        return deepcopy(list(self.files.values())), 0

    def save(self, record):
        if self.deny:
            raise OSError("test disk full")
        self.files[record["id"]] = deepcopy(record)

    def remove(self, key):
        if self.deny:
            raise OSError("test disk full")
        self.files.pop(key, None)


class MailboxTest(unittest.TestCase):
    def setUp(self):
        self.vault = MemoryVault()
        self.start()
        self.addCleanup(lambda: self.service.close())

    def start(self):
        if hasattr(self, "service"):
            self.service.close()
        self.service = DesktopService(self.fail, vault=self.vault)
        self.request = self.service.request
        return self.request("session", {})

    def connect(self, email="a@qq.com", remember=True, **options):
        profile = {"provider": "qq", "email": email, "password": "test-authorisation-code"}
        with patch.object(providers, "connect_password", return_value=profile.copy()):
            result = self.request("connect", dict(profile, remember=remember, **options))
        self.assertNotIn("test-authorisation-code", json.dumps(result))
        return result["account"]["id"]

    def refresh(self, key, ids=("one",)):
        messages = [{"id": mid, "subject": "private letter", "body": mid, "unread": True,
                     "date": "2026-12-01T10:00:00Z", "password": "private token"} for mid in ids]
        with patch.object(providers, "fetch_inbox", return_value=messages):
            box = self.request("inbox", {"accountId": key})
        self.assertNotIn("private token", json.dumps(box))
        return box

    def test_offline_restore_and_sign_out(self):
        key = self.connect()
        temporary = self.connect("b@qq.com", remember=False)
        self.refresh(temporary)
        self.refresh(key)
        req = {"accountId": key}
        self.request("patch", dict(req, id="one", fields={"unread": False, "starred": True, "folder": "archive"}))
        self.refresh(key)
        self.refresh(key, ("two",))
        session = self.start()
        self.assertEqual([a["id"] for a in session["accounts"]], [key])
        self.assertTrue(session["accounts"][0]["lastSync"])
        self.assertNotIn("test-authorisation-code", json.dumps(session))
        with patch.object(providers, "fetch_inbox", side_effect=providers.ProviderError("offline")):
            with self.assertRaises(providers.ProviderError):
                self.request("inbox", req)
        by_id = {m["id"]: m for m in self.request("cached", req)["messages"]}
        self.assertTrue(by_id["one"]["starred"])
        self.assertFalse(by_id["one"]["unread"])
        self.assertEqual(by_id["one"]["folder"], "archive")
        self.assertEqual(by_id["two"]["folder"], "inbox")
        self.request("disconnect", req)
        self.assertEqual(self.start()["accounts"], [])

    def test_history_survives_refresh_failure_overlap_and_restart(self):
        req = {"accountId": self.connect()}
        def page(ids, cursor):
            return providers.InboxPage([{"id": str(i), "body": str(i)} for i in ids], cursor)
        with patch.object(providers, "fetch_inbox", side_effect=[
                page(range(60, 30, -1), "private-next"), page(range(31, 1, -1), "private-tail"),
                page(range(61, 31, -1), "new-head"), providers.ProviderError("offline"), page([1], None),
        ]) as fetch:
            head = self.request("inbox", req)
            self.assertTrue(head["hasMore"])
            self.assertNotIn("private-next", json.dumps(head))
            self.request("inbox", dict(req, more=True))
            self.assertEqual(fetch.call_args.kwargs["cursor"], "private-next")
            self.request("patch", dict(req, id="5", fields={"starred": True, "unread": False}))
            self.request("inbox", req)
            self.start()
            cached = self.request("cached", req)
            self.assertTrue(cached["hasMore"])
            self.assertEqual(len(cached["messages"]), 60)
            with self.assertRaises(providers.ProviderError):
                self.request("inbox", dict(req, more=True))
            self.assertEqual(self.request("cached", req), cached)
            self.assertFalse(self.request("inbox", dict(req, more=True))["hasMore"])
            self.assertEqual(fetch.call_args.kwargs["cursor"], "private-tail")
            by_id = {m["id"]: m for m in self.request("cached", req)["messages"]}
            self.assertEqual(len(by_id), 61)
            self.assertTrue(by_id["5"]["starred"])
            with self.assertRaises(app.RequestError):
                self.request("inbox", dict(req, more=True))
            self.assertEqual(fetch.call_count, 5)

    def test_new_imap_epoch_replaces_obsolete_ids_but_keeps_local_archive(self):
        req = {"accountId": self.connect()}
        with patch.object(providers, "fetch_inbox", side_effect=[
            providers.InboxPage([{"id": "5:2"}, {"id": "5:1"}], "5:1:1", source="imap:5"),
            providers.InboxPage([{"id": "6:2"}], "6:2:1", source="imap:6"),
        ]):
            self.request("inbox", req)
            self.request("patch", dict(req, id="5:1", fields={"folder": "archive"}))
            self.start()
            refreshed = self.request("inbox", req)
            self.assertFalse(refreshed["partial"])
            self.assertTrue(refreshed["hasMore"])
            self.assertEqual({m["id"] for m in refreshed["messages"]}, {"5:1", "6:2"})

    def test_only_confirmed_web_links_in_this_message_can_be_opened(self):
        req = {"accountId": self.connect(), "id": "one"}
        url = "https://shop.example/go?t=123"
        record, _ = providers._parse_graph_message({"id": "one", "body": {
            "contentType": "html", "content": '<p><a href="' + url + '">打开</a></p>'}}, req["accountId"])
        with patch.object(providers, "fetch_inbox", return_value=[record]):
            self.request("inbox", req)
        self.start()
        opened = []
        self.service.open_url = opened.append
        self.assertEqual(self.request("cached", req)["messages"][0]["bodyBlocks"], record["bodyBlocks"])
        for bad in ("file:///tmp/a", "javascript:alert(1)", "https://shop.example/go", "https://other.example"):
            with self.assertRaises(app.RequestError):
                self.request("openMailLink", dict(req, url=bad))
        with self.assertRaises(app.RequestError):
            self.request("external", {"url": url})
        self.request("openMailLink", dict(req, url=url))
        self.assertEqual(opened, [url])

    def test_end_to_end_encrypted_storage_and_corrupt_account_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "Mailboxes"

            def reopen():
                self.vault = Vault(directory, key_source=lambda create: b"Q" * 32)
                return self.start()

            self.assertEqual(reopen()["accounts"], [])
            self.assertFalse(directory.exists())
            key, other = self.connect(), self.connect("b@qq.com")
            self.refresh(key)
            self.refresh(other)
            path = directory / (key + ".vault")
            raw = path.read_bytes()
            for private in (b"private letter", b"test-authorisation-code", b"a@qq.com"):
                self.assertNotIn(private, raw)
            self.assertEqual(len(reopen()["accounts"]), 2)
            self.assertEqual(self.request("cached", {"accountId": key})["messages"][0]["body"], "one")
            path.write_bytes(raw[:-3])
            session = reopen()
            self.assertTrue(session["storageWarning"])
            self.assertEqual([a["id"] for a in session["accounts"]], [other])
            self.assertEqual(self.connect("b@qq.com", reconnectId=other), other)
            self.assertEqual(path.read_bytes(), raw[:-3])

    def test_cannot_silently_save_without_long_term_oauth_grant(self):
        profile = {"provider": "gmail", "email": "demo@example.org", "access_token": "temporary"}
        with patch.object(providers, "configured", return_value=True), patch.object(
                self.service, "login", return_value=profile):
            with self.assertRaises(app.RequestError):
                self.request("oauth", {"provider": "gmail", "remember": True})
            result = self.request("oauth", {"provider": "gmail", "remember": False})
        self.assertFalse(result["account"]["remembered"])
        self.assertEqual(self.vault.files, {})

    def test_builtin_and_previous_web_google_profiles_keep_their_own_refresh_identity(self):
        accounts = []
        for mode in ("desktop", "web"):
            profile = dict(provider="gmail", email=mode + "@example.org",
                           refresh_token=mode + "-refresh", access_token="private-access")
            if mode == "desktop":
                profile["google_auth"] = "desktop"
            with patch.object(self.service, "login", return_value=profile):
                public = self.request("oauth", {"provider": "gmail", "remember": True})["account"]
            self.assertNotIn("google_auth", public)
            accounts.append(public["id"])
        self.assertNotIn("private-access", json.dumps(self.vault.files))
        self.start()
        with patch.dict("os.environ", GOOGLE_CLIENT_ID="own-web", GOOGLE_CLIENT_SECRET="own-secret"), patch.object(
                providers, "_token_request", return_value={"access_token": "new-access"}) as refresh:
            for key in accounts:
                providers._get_access_token(self.service.session.accounts[key].profile)
        desktop, web = [call.args[1] for call in refresh.call_args_list]
        self.assertEqual(desktop["client_id"], providers.FOLDMAIL_GOOGLE_CLIENT_ID)
        self.assertNotIn("client_secret", desktop)
        self.assertEqual(web["client_id"], "own-web")
        self.assertEqual(web["client_secret"], "own-secret")

    def test_desktop_does_not_accept_android_grant_without_system_broker(self):
        key = self.connect()
        profile = self.vault.files[key]["profile"]
        profile.update(provider="gmail", google_auth="android")
        profile.pop("password")
        session = self.start()
        self.assertEqual(session["accounts"], [])
        self.assertTrue(session["storageWarning"])

    def test_no_stale_sync_after_removal(self):
        key = self.connect()
        req = {"accountId": key}

        def during(*args, **kwargs):
            self.request("disconnect", req)
            return [{"id": "late", "body": "private"}]

        with patch.object(providers, "fetch_inbox", side_effect=during):
            with self.assertRaises(app.RequestError):
                self.request("inbox", req)
        self.assertEqual(self.vault.files, {})

    def test_reconnect_only_same_account_and_keep_cache(self):
        key = self.connect()
        self.refresh(key)
        with self.assertRaises(app.RequestError):
            self.connect("wrong@qq.com", reconnectId=key)
        self.assertEqual(self.connect(reconnectId=key), key)
        self.start()
        self.assertEqual(self.request("cached", {"accountId": key})["messages"][0]["body"], "one")

    def test_local_write_failure_never_retries_a_successful_send(self):
        key = self.connect()
        self.vault.deny = True
        req = {"accountId": key, "to": "test@example.org", "subject": "subject", "body": "body"}
        with patch.object(providers, "send_mail") as send:
            result = self.request("send", req)
            self.assertIn("已发送", result["warning"])
            send.assert_called_once()
        self.assertEqual(result["message"]["folder"], "sent")
        with self.assertRaises(app.RequestError):
            self.request("disconnect", {"accountId": key})
        self.assertEqual(len(self.request("session", {})["accounts"]), 1)

    def test_successful_send_survives_relaunch_and_refresh(self):
        key = self.connect()
        req = {"accountId": key, "to": "test@example.org", "subject": "subject", "body": "body"}
        with patch.object(providers, "send_mail"):
            reply = self.request("send", req)["message"]
        self.start()
        self.assertIn(reply, self.refresh(key)["messages"])

    def test_failed_persistence_is_explicit_and_temporary_still_works(self):
        self.vault.deny = True
        with self.assertRaises(app.RequestError):
            self.connect()
        self.assertEqual(self.request("session", {})["accounts"], [])
        self.connect(remember=False)
        self.assertEqual(self.vault.files, {})

    def test_rotated_token_is_saved_after_failed_request(self):
        profile = {"email": "demo@example.org", "provider": "outlook", "refresh_token": "old",
                   "access_token": "private", "expires_at": 1}
        with patch.object(providers, "configured", return_value=True), patch.object(
                self.service, "login", return_value=profile):
            account = self.request("oauth", {"provider": "outlook", "remember": True})["account"]
        key = account["id"]

        def rotated(data, **kwargs):
            data.update(refresh_token="rotated", access_token="no-leak")
            raise providers.ProviderError("offline")

        with patch.object(providers, "fetch_inbox", side_effect=rotated):
            with self.assertRaises(providers.ProviderError):
                self.request("inbox", {"accountId": key})
        self.assertIn("rotated", json.dumps(self.vault.files))
        self.assertNotIn("no-leak", json.dumps(self.vault.files))
        self.assertNotIn("rotated", json.dumps(self.start()))

    def test_hostile_fields_cannot_alter_message_or_other_mailbox(self):
        first, other = self.connect(), self.connect("b@qq.com")
        self.refresh(first)
        self.refresh(other)
        for fields in ({"body": "tamper"}, {"folder": "sent"}, {"unread": 1}):
            with self.assertRaises(app.RequestError):
                self.request("patch", {"accountId": first, "id": "one", "fields": fields})
        self.request("patch", {"accountId": first, "id": "one", "fields": {"starred": True}})
        self.start()
        self.assertFalse(self.request("cached", {"accountId": other})["messages"][0]["starred"])

    def test_sent_and_spam_folders_sync_persist_dedupe_and_block_spam_auto_images(self):
        key = self.connect()
        # Same provider ID "m1" in inbox AND sent must never collide.
        self.refresh(key, ("m1",))
        with patch.object(providers, "send_mail"):
            local_sent = self.request("send", {
                "accountId": key, "to": "bob@example.org", "subject": "周报", "body": "正文"
            })["message"]
        self.request("patch", {"accountId": key, "id": local_sent["id"], "fields": {"starred": True}})

        sent_page1 = providers.InboxPage([
            {"id": "m1", "fromName": "我", "fromEmail": "a@qq.com", "to": "Bob <bob@example.org>",
             "subject": "周报", "body": "正文", "date": local_sent["date"], "unread": False, "starred": False, "folder": "sent"},
        ], "sent-cursor-2", source="imap:sent:9")
        sent_page2 = providers.InboxPage([
            {"id": "m2", "fromName": "我", "fromEmail": "a@qq.com", "to": "carol@example.org",
             "subject": "旧发件", "body": "历史", "date": "2026-12-01T08:00:00Z", "unread": False, "starred": False, "folder": "sent"},
        ], None, source="imap:sent:9")

        spam_html = '<p>可疑广告 <a href="https://spam.example/go">点这里</a><img src="https://tracker.example/p.png" alt="追踪"></p>'
        def fetch_spam(profile, folder, **kwargs):
            self.assertEqual(folder, "spam")
            if "_reader_sources" in profile:
                profile["_reader_sources"]["s1"] = {"html": spam_html, "inline": {}}
            return providers.InboxPage([
                {"id": "s1", "fromName": "未知", "fromEmail": "x@spam.example", "to": "a@qq.com",
                 "subject": "中奖通知", "body": "可疑广告", "date": "2026-12-20T10:00:00Z", "unread": True, "starred": False, "folder": "spam"},
            ], None, source="imap:spam:10")

        notified = []
        self.service.receiving.bind(notify=notified.append)
        with patch.object(providers, "fetch_folder", side_effect=[sent_page1, sent_page2]):
            first_sent = self.request("inbox", {"accountId": key, "folder": "sent"})
            self.assertTrue(first_sent["hasMore"])
            self.assertEqual(first_sent["removed"], [local_sent["id"]])
            self.assertEqual(first_sent["messages"][0]["id"], "remote-sent:m1")
            self.assertTrue(first_sent["messages"][0]["starred"])
            second_sent = self.request("inbox", {"accountId": key, "folder": "sent", "more": True})
            self.assertFalse(second_sent["hasMore"])
            self.assertEqual(second_sent["messages"][0]["id"], "remote-sent:m2")

        with patch.object(providers, "fetch_folder", side_effect=fetch_spam):
            spam_res = self.request("inbox", {"accountId": key, "folder": "spam"})
        self.assertEqual(spam_res["folder"], "spam")
        self.assertEqual(spam_res["messages"][0]["id"], "remote-spam:s1")
        self.assertEqual(notified, [])

        # Spam cannot be locally archived, but star/unread flags persist across restart.
        with self.assertRaises(app.RequestError):
            self.request("patch", {"accountId": key, "id": "remote-spam:s1", "fields": {"folder": "archive"}})
        self.request("patch", {"accountId": key, "id": "remote-spam:s1", "fields": {"starred": True}})

        # Restart and confirm inbox, remote sent (2), and spam (1) all restore cleanly without colliding.
        self.start()
        cached = self.request("cached", {"accountId": key})
        by_id = {m["id"]: m for m in cached["messages"]}
        self.assertEqual(set(by_id), {"m1", "remote-sent:m1", "remote-sent:m2", "remote-spam:s1"})
        self.assertEqual(by_id["m1"]["folder"], "inbox")
        self.assertEqual(by_id["remote-sent:m1"]["folder"], "sent")
        self.assertTrue(by_id["remote-sent:m1"]["starred"])
        self.assertTrue(by_id["remote-spam:s1"]["starred"])

        # Spam reader ALWAYS disables autoImages even when global autoImages is enabled.
        self.service.reader.device.setAutoImages(True)
        opened = self.request("mailContent", {"accountId": key, "id": "remote-spam:s1"})
        self.assertTrue(opened["rich"])
        self.assertFalse(opened["autoImages"])
        auto_img = self.request("mailImage", {
            "accountId": key, "id": "remote-spam:s1", "view": opened["view"], "ref": 0, "manual": False
        })
        self.assertEqual(auto_img, {"dataUrl": ""})

    def test_move_message_and_attachments_persist_across_restart(self):
        key = self.connect()
        inbox_att = [{"name": "合同.pdf", "type": "application/pdf", "size": 20480}]
        spam_att = [{"name": "宣传单.png", "type": "image/png", "size": 4096}]
        with patch.object(providers, "fetch_inbox", return_value=providers.InboxPage([
            {"id": "i1", "fromName": "Alice", "fromEmail": "a@example.org", "to": "a@qq.com",
             "subject": "带附件来信", "body": "正文", "date": "2026-12-28T10:00:00Z",
             "unread": True, "starred": False, "folder": "inbox", "attachments": inbox_att},
        ], None)):
            self.request("inbox", {"accountId": key})

        def fetch_spam(profile, folder, **kwargs):
            if "_reader_sources" in profile:
                profile["_reader_sources"]["s1"] = {"html": "<p>误判邮件</p>", "inline": {}}
            return providers.InboxPage([
                {"id": "s1", "fromName": "误判发件人", "fromEmail": "good@example.org", "to": "a@qq.com",
                 "subject": "不是垃圾", "body": "正文", "date": "2026-12-28T09:00:00Z",
                 "unread": True, "starred": False, "folder": "spam", "attachments": spam_att},
            ], None)

        with patch.object(providers, "fetch_folder", side_effect=fetch_spam):
            self.request("inbox", {"accountId": key, "folder": "spam"})

        # Invalid transitions are rejected before touching provider.
        with self.assertRaises(app.RequestError):
            self.request("moveMessage", {"accountId": key, "id": "i1", "action": "not_spam"})
        with self.assertRaises(app.RequestError):
            self.request("moveMessage", {"accountId": key, "id": "remote-spam:s1", "action": "mark_spam"})

        # Move spam -> inbox with provider returning a new ID (Outlook/Gmail style).
        with patch.object(providers, "move_message", return_value="moved-1") as move:
            res = self.request("moveMessage", {"accountId": key, "id": "remote-spam:s1", "action": "not_spam"})
        move.assert_called_once_with(self.service.session.accounts[key].profile, "s1", "spam", "not_spam")
        self.assertEqual(res["removed"], "remote-spam:s1")
        self.assertEqual(res["targetFolder"], "inbox")
        self.assertFalse(res["refreshTarget"])
        self.assertEqual(res["message"]["id"], "moved-1")
        self.assertEqual(res["message"]["folder"], "inbox")
        self.assertEqual(res["message"]["attachments"], spam_att)

        # Restart and verify attachments + moved message + preserved reader_source survive.
        self.start()
        cached = {m["id"]: m for m in self.request("cached", {"accountId": key})["messages"]}
        self.assertEqual(set(cached), {"i1", "moved-1"})
        self.assertEqual(cached["i1"]["attachments"], inbox_att)
        self.assertEqual(cached["moved-1"]["attachments"], spam_att)
        opened = self.request("mailContent", {"accountId": key, "id": "moved-1"})
        self.assertTrue(opened["rich"])

        # IMAP-style mark_spam returning None sets refreshTarget=True.
        with patch.object(providers, "move_message", return_value=None):
            res_spam = self.request("moveMessage", {"accountId": key, "id": "moved-1", "action": "mark_spam"})
        self.assertEqual(res_spam["targetFolder"], "spam")
        self.assertIsNone(res_spam["message"])
        self.assertTrue(res_spam["refreshTarget"])

        # Trash removes message with no target refresh.
        with patch.object(providers, "move_message", return_value=None):
            res_trash = self.request("moveMessage", {"accountId": key, "id": "i1", "action": "trash"})
        self.assertIsNone(res_trash["targetFolder"])
        self.assertFalse(res_trash["refreshTarget"])
        self.assertEqual(self.request("cached", {"accountId": key})["messages"], [])
