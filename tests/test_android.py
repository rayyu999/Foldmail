"""Synthetic device storage, account records and OAuth callbacks only."""
import base64
import json
import os
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import app
import providers
from gmail_transport import mail_server
from test_mail_images import address, server
from desktop import updates

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android/app/src/main/python"))
from android_backend import AndroidBridge, PhoneStorage


@dataclass(frozen=True)
class Asset:
    url: str
    name: str
    size: int
    sha256: str


class Device:
    def __init__(self):
        self.records = {}
        self.paused = False
        self.receiving = None
        self.schedule = None
        self.permission = False
        self.permission_requests = 0
        self.notifications = []
        self.changes = 0
        self.poll_active = True
        self.images = True
        self.visible = True
        self.urls = []
        self.cancelled = False
        self.preview = False
        self.downloads_supported = True
        self.downloads = {}
        self.publish_failure = None
        self.stage_failure = None
        self.staged = None
        self.installs = 0
        self.install_status = "opened"
        self.temps = []
        self.cache = tempfile.TemporaryDirectory()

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

    def imageVpn(self):
        return None

    def autoImages(self):
        return self.images

    def setAutoImages(self, enabled):
        self.images = enabled

    def readerVisible(self):
        return self.visible

    def autoReceive(self):
        return not self.paused

    def setAutoReceive(self, enabled):
        self.paused = not enabled

    def receiveSettings(self):
        return self.receiving

    def setReceiveSettings(self, value):
        self.receiving = value

    def scheduleReceiving(self, enabled, interval):
        self.schedule = interval if enabled else None

    def requestNotifications(self):
        self.permission_requests += 1
        return self.permission

    def notifyMail(self, count):
        self.notifications.append(count)

    def inboxChanged(self):
        self.changes += 1

    def pollAllowed(self):
        return self.poll_active

    def previewUpdates(self):
        return self.preview

    def setPreviewUpdates(self, enabled):
        self.preview = enabled

    def downloadsSupported(self):
        return self.downloads_supported

    def newUpdateFile(self):
        handle, path = tempfile.mkstemp(dir=self.cache.name, suffix=".tmp")
        os.close(handle)
        self.temps.append(path)
        return path

    def stageUpdate(self, path, name, digest, size):
        if self.stage_failure:
            raise self.stage_failure
        self.staged = (name, digest, size, self.preview, Path(path).read_bytes())

    def pendingUpdate(self):
        return self.staged[0] if self.staged and self.staged[3] == self.preview else ""

    def installUpdate(self):
        if not self.pendingUpdate():
            return "invalid"
        self.installs += 1
        return self.install_status

    def publishUpdate(self, path, name):
        if self.publish_failure is not None:
            raise self.publish_failure
        with open(path, "rb") as stream:
            data = stream.read()
        base, extension = os.path.splitext(name)
        actual = name
        index = 1
        while actual in self.downloads:
            actual = f"{base} ({index}){extension}"
            index += 1
        self.downloads[actual] = data
        return actual


class AndroidTest(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.addCleanup(self.device.cache.cleanup)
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

    png = "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAIAAABvFaqvAAAAH0lEQVR4nGNQbrxLFcQwatCoQaMGjRo0atCoQQNvEABE9WJut8E4qgAAAABJRU5ErkJggg=="

    def rich_gmail(self):
        self.device.googleToken = lambda *args: json.dumps({"email": "me@example.org", "token": "private-auth"})
        html = ('<table><tr><td style="background-color:#af531d"><h2>图文周刊</h2>'
                '<a href="https://shop.example.org/view">阅读原文</a>'
                '<img src="cid:logo" alt="商标"><img src="https://img.example.org/photo.png">'
                '<img width="1" height="1" src="https://img.example.org/beacon"></td></tr></table>')
        encoded = base64.urlsafe_b64encode(html.encode()).decode()
        def route(path, auth):
            if path.endswith("/profile"):
                return {"emailAddress": "me@example.org"}
            if "/messages?" in path:
                return {"messages": [{"id": "mail-a"}]}
            if "/attachments/" in path:
                self.assertTrue(path.endswith("/messages/mail-a/attachments/asset-id"))
                self.assertEqual(auth, "Bearer private-auth")
                return {"data": self.png, "size": len(base64.urlsafe_b64decode(self.png))}
            return {"id": "mail-a", "labelIds": ["INBOX"], "internalDate": "1797573600000",
                    "payload": {"mimeType": "multipart/related", "parts": [
                        {"mimeType": "text/plain", "body": {"data": "SGVsbG8="}},
                        {"mimeType": "text/html", "body": {"data": encoded}},
                        {"mimeType": "image/png", "filename": "logo.png",
                         "headers": [{"name": "Content-ID", "value": "<logo>"}],
                         "body": {"attachmentId": "asset-id"}}]}}
        with mail_server(route) as (requests, _):
            key = self.call("oauth", provider="gmail", remember=True)["account"]["id"]
            inbox = self.call("inbox", accountId=key)
            self.assertEqual(inbox["messages"][0]["body"], "Hello")
            self.assertNotIn("img.example.org", str(inbox))
            self.assertFalse(any("/attachments/" in p for p, _ in requests))
        return {"accountId": key, "id": "mail-a"}, route

    def test_open_rich_gmail_offline_with_bound_images_and_links(self):
        args, route = self.rich_gmail()
        self.reopen()
        with patch.object(providers, "_api", side_effect=AssertionError("use protected cache")):
            rich = self.call("mailContent", **args)
        self.assertTrue(rich["rich"] and rich["autoImages"])
        self.assertIn("图文周刊", str(rich["nodes"]))
        for private in ("asset-id", "private-auth", "img.example.org", "beacon"):
            self.assertNotIn(private, str(rich))
        self.call("openMailLink", **args, url="https://shop.example.org/view")
        self.assertEqual(self.device.urls, ["https://shop.example.org/view"])
        with mail_server(route):
            image = self.call("mailImage", **args, view=rich["view"], ref=0, manual=False)
        self.assertTrue(image["dataUrl"].startswith("data:image/png;base64,"))
        self.assertNotIn("private-auth", str(self.device.records))

    def test_external_image_policy_blocks_forged_stale_and_background_requests(self):
        args, _ = self.rich_gmail()
        self.assertTrue(self.call("imageSettings")["autoImages"])
        self.call("setImageSettings", autoImages=False)
        self.reopen()
        first = self.call("mailContent", **args)
        second = self.call("mailContent", **args)
        self.assertFalse(second["autoImages"])
        photo = dict(args, view=second["view"], ref=1, manual=False)
        with patch("mail_images.download", return_value=(base64.urlsafe_b64decode(self.png), "")) as fetch:
            self.assertFalse(self.call("mailImage", **photo)["dataUrl"])
            for extra in ({"ref": -1}, {"ref": True}, {"ref": 2}, {"url": "https://evil.example"},
                          {"id": "other"}, {"view": first["view"]}, {"accountId": "other"}):
                data = dict(photo, manual=True)
                data.update(extra)
                packet = dict(id=11, method="mailImage", data=data)
                _, result, error = json.loads(self.bridge.reply(json.dumps(packet)))
                self.assertTrue(error or not result.get("dataUrl"))
            self.device.visible = False
            self.assertFalse(self.call("mailImage", **dict(photo, manual=True))["dataUrl"])
            self.device.visible = True
            fetch.assert_not_called()
            self.assertTrue(self.call("mailImage", **dict(photo, manual=True))["dataUrl"])
            fetch.assert_called_once_with("https://img.example.org/photo.png", self.device, allowed=ANY)
            self.call("disconnect", accountId=args["accountId"])
            reply = self.bridge.reply(json.dumps(dict(id=1, method="mailImage", data=dict(photo, manual=True))))
            self.assertNotIn("data:image", reply)

    def test_android_image_uses_the_active_fake_ip_vpn_and_checks_tls(self):
        args, _ = self.rich_gmail()
        photo = dict(args, view=self.call("mailContent", **args)["view"], ref=1, manual=False)
        vpn = Mock()
        self.device.imageVpn = Mock(return_value=vpn)
        self.device.bindImageVpn = Mock(return_value=True)
        def answer(host):
            result = Mock()
            result.getHostAddress.return_value = "198.18.0.42" if host == "img.example.org" else "198.18.0.9"
            return [result]
        vpn.getAllByName.side_effect = answer
        with patch("socket.getaddrinfo", return_value=[address("198.18.0.42")]) as dns, \
                patch("socket.socket") as tcp, patch("ssl.SSLContext.wrap_socket", autospec=True) as wrap:
            tcp.return_value.__enter__.return_value = tcp.return_value
            wrap.return_value = server(base64.b64decode(self.png))
            result = self.call("mailImage", **photo)
            self.assertTrue(result["dataUrl"].startswith("data:image/png;base64,"))
            self.device.bindImageVpn.assert_called_once_with(vpn, tcp.return_value.fileno.return_value)
            tcp.return_value.connect.assert_called_once_with(("198.18.0.42", 443))
            self.assertEqual(wrap.call_args.kwargs["server_hostname"], "img.example.org")
            self.assertTrue(wrap.call_args.args[0].check_hostname)
            dns.assert_not_called()

    def test_leaving_during_dns_or_redirect_stops_the_next_connection(self):
        args, _ = self.rich_gmail()
        for stage in ("dns", "redirect"):
            self.device.visible = True
            photo = dict(args, view=self.call("mailContent", **args)["view"], ref=1, manual=False)

            def lookup(*args, **kwargs):
                if stage == "dns":
                    self.device.visible = False
                return [address("93.184.216.34")]

            def redirect(*args, **kwargs):
                reply = server(status=302, headers="Location: https://cdn.example.org/next.png\r\n")
                reply.sendall.side_effect = lambda _: self.call("closeMailContent", view=photo["view"])
                return reply

            with self.subTest(stage=stage), patch("socket.getaddrinfo", side_effect=lookup) as dns, \
                    patch("socket.socket") as tcp, patch("ssl.SSLContext.wrap_socket", side_effect=redirect):
                tcp.return_value.__enter__.return_value = tcp.return_value
                self.assertEqual(self.call("mailImage", **photo), {"dataUrl": ""})
                self.assertEqual(dns.call_count, 1)
                self.assertEqual(tcp.return_value.connect.call_count, int(stage == "redirect"))

    def test_android_image_failures_are_categorized_without_network_details(self):
        args, _ = self.rich_gmail()
        photo = dict(args, view=self.call("mailContent", **args)["view"], ref=1, manual=False)
        for addresses, code in (([address("198.18.0.42")], "address"),
                                ([address("10.0.0.5")], "address")):
            with patch("socket.getaddrinfo", return_value=addresses), patch("socket.socket") as tcp:
                self.assertEqual(self.call("mailImage", **photo), {"dataUrl": "", "reason": code})
                tcp.assert_not_called()
        with patch("socket.getaddrinfo", side_effect=OSError("private network detail")):
            self.assertEqual(self.call("mailImage", **photo), {"dataUrl": "", "reason": "network"})

    def test_legacy_mail_refetches_only_selected_gmail_then_uses_cache(self):
        args, route = self.rich_gmail()
        key = args["accountId"]
        legacy = json.loads(self.device.records[key])
        legacy.pop("readerSources", None)
        self.device.records[key] = json.dumps(legacy)
        self.reopen()
        with patch.object(providers, "_api", side_effect=providers.ProviderError("offline")):
            self.assertFalse(self.call("mailContent", **args)["rich"])
            self.assertEqual(self.call("cached", accountId=key)["messages"][0]["body"], "Hello")
        with mail_server(route) as (requests, _):
            self.assertEqual(self.call("cached", accountId=key)["messages"][0]["body"], "Hello")
            self.assertEqual(len(requests), 0)
            self.assertTrue(self.call("mailContent", **args)["rich"])
            self.assertEqual(sum("/messages/mail-a?format=full" in p for p, _ in requests), 1)
            self.reopen()
            self.assertTrue(self.call("mailContent", **args)["rich"])
            self.assertEqual(sum("/messages/mail-a?format=full" in p for p, _ in requests), 1)

    def test_imap_rich_alternative_keeps_cid_and_checks_epoch_on_upgrade(self):
        from email.message import EmailMessage
        from unittest.mock import Mock
        mail = EmailMessage()
        mail.set_content("plain")
        mail.add_alternative('<table><tr><td>发票<img src="cid:receipt"></td></tr></table>', subtype="html")
        mail.get_payload()[1].add_related(base64.b64decode(self.png), maintype="image", subtype="png",
                                         cid="<receipt>", filename="invoice.png")
        key = self.connect(True)
        imap = Mock()
        imap.select.return_value = ("OK", [b"1"])
        imap.response.return_value = ("UIDVALIDITY", [b"45"])
        imap.uid.return_value = ("OK", [(b"1 (FLAGS ()", mail.as_bytes())])
        with patch.object(providers, "_imap_login", return_value=imap), \
                patch.object(providers, "_imap_page", return_value=([b"21"], None)):
            self.call("inbox", accountId=key)
            args = dict(accountId=key, id="45:21")
            rich = self.call("mailContent", **args)
            self.assertIn("发票", str(rich["nodes"]))
            self.assertTrue(self.call("mailImage", **args, view=rich["view"], ref=0, manual=False)["dataUrl"])
            self.bridge.service.session.accounts[key].reader_sources.clear()
            imap.response.return_value = ("UIDVALIDITY", [b"46"])
            self.assertFalse(self.call("mailContent", **args)["rich"])
            self.assertEqual(imap.uid.call_count, 1)
            imap.response.return_value = ("UIDVALIDITY", [b"45"])
            self.assertTrue(self.call("mailContent", **args)["rich"])
            self.assertIn("BODY.PEEK", imap.uid.call_args.args[2])

    def test_graph_rich_content_uses_only_own_inline_attachment(self):
        profile = dict(provider="outlook", email="me@example.org", refresh_token="secret")
        key = self.bridge.service.session.connect(profile, {})["account"]["id"]
        args = dict(accountId=key, id="msg/1")
        item = dict(id="msg/1", body={"contentType": "html", "content": '<h1>账单</h1><img src="cid:invoice">'})
        with patch.object(providers, "_api", return_value={"value": [item]}) as api:
            self.call("inbox", accountId=key)
            rich = self.call("mailContent", **args)
            self.assertEqual(api.call_count, 1)
            self.assertIn("账单", str(rich["nodes"]))
            api.return_value = {"value": [{"contentId": "invoice", "isInline": True,
                                           "contentType": "image/png", "contentBytes": self.png}]}
            self.assertTrue(self.call("mailImage", **args, view=rich["view"], ref=0, manual=False)["dataUrl"])
            self.assertIn("/me/messages/msg%2F1/attachments", api.call_args.args[2])

    def test_reader_rechecks_ownership_after_loading_and_drops_evicted_sources(self):
        args, _ = self.rich_gmail()
        key = args["accountId"]
        rich = self.call("mailContent", **args)
        def switch(_, device, *, allowed):
            self.call("mailContent", **args)
            return base64.b64decode(self.png), ""
        with patch("mail_images.download", side_effect=switch):
            self.assertFalse(self.call("mailImage", **args, view=rich["view"], ref=1, manual=False)["dataUrl"])
        box = self.bridge.service.session.accounts[key]
        self.assertIn("mail-a", box.reader_sources)
        box.merge(providers.InboxPage([], None, source="gmail"), False)
        self.assertFalse(box.reader_sources)

    def test_old_view_is_invalid_after_close_or_reauthorization(self):
        args, route = self.rich_gmail()
        with patch("mail_images.download") as fetch:
            for action in ("close", "authorize"):
                view = self.call("mailContent", **args)["view"]
                if action == "close":
                    self.call("closeMailContent", view=view)
                else:
                    with mail_server(route):
                        self.call("oauth", provider="gmail", reconnectId=args["accountId"])
                self.assertEqual(self.call("mailImage", **args, view=view, ref=1, manual=True)["dataUrl"], "")
            fetch.assert_not_called()

    def test_plain_mail_is_not_refetched_on_each_open(self):
        profile = dict(provider="outlook", email="me@example.org", refresh_token="secret")
        key = self.bridge.service.session.connect(profile, {})["account"]["id"]
        item = dict(id="plain", body={"contentType": "text", "content": "Only text"})
        with patch.object(providers, "_api", return_value={"value": [item]}) as api:
            self.call("inbox", accountId=key)
            for _ in range(2):
                self.assertFalse(self.call("mailContent", accountId=key, id="plain")["rich"])
            self.assertEqual(api.call_count, 1)

    def test_google_native_login_and_silent_restore(self):
        self.assertTrue(self.call("session")["oauth"]["gmail"])
        calls = []

        def google_token(email, stale, interactive):
            calls.append((email, stale, interactive))
            return json.dumps({"email": "me@example.org", "token": "private-access"})

        self.device.googleToken = google_token
        with patch.object(providers, "_http_json", return_value={"emailAddress": "me@example.org"}):
            result = self.call("oauth", provider="gmail", remember=True)
            key = result["account"]["id"]
            self.assertNotIn("private-access", json.dumps(result))
            stored = json.loads(self.device.records[key])["profile"]
            self.assertEqual(stored, dict(id=key, provider="gmail", email="me@example.org", google_auth="android"))
            self.assertEqual(self.reopen()["accounts"][0]["id"], key)
            with patch.object(providers, "fetch_inbox") as fetch:
                def inbox(profile, *args, **kwargs):
                    self.assertEqual(providers._get_access_token(profile), "private-access")
                    return providers.InboxPage([], source="gmail")
                fetch.side_effect = inbox
                self.call("inbox", accountId=key)
        self.assertEqual(calls, [("", "", True), ("me@example.org", "", False)])
        self.assertEqual(self.device.urls, [])

    def test_partial_gmail_retains_cached_flags_and_retries_original_history(self):
        self.device.googleToken = lambda *args: json.dumps({"email": "me@example.org", "token": "test-private"})
        ids, cursor, unavailable = ["old"], "history-1", set()
        def route(path, auth):
            if path.endswith("/profile"):
                return {"emailAddress": "me@example.org"}
            if "/messages?" in path:
                result = {"messages": [{"id": mid} for mid in ids]}
                if cursor:
                    result["nextPageToken"] = cursor
                return result
            mid = path.split("?")[0].rsplit("/", 1)[1]
            if mid in unavailable:
                raise ConnectionResetError("sensitive-socket")
            return {"id": mid, "labelIds": ["INBOX"], "internalDate": "1797573600000",
                    "payload": {"mimeType": "text/plain", "body": {"data": "SGVsbG8"}}}

        with mail_server(route) as (requests, _):
            key = self.call("oauth", provider="gmail", remember=True)["account"]["id"]
            first = self.call("inbox", accountId=key)
            self.call("patch", accountId=key, id="old", fields={"starred": True})
            ids, cursor, unavailable = ["recent", "lost"], None, {"lost"}
            partial = self.call("inbox", accountId=key)
            self.assertTrue(partial["partial"])
            self.assertTrue(partial["incomplete"])
            self.assertEqual([m["id"] for m in partial["messages"]], ["recent"])
            self.assertEqual(partial["lastSync"], first["lastSync"])
            self.assertIn("重试", partial["warning"])
            self.assertNotIn("sensitive", str(partial))
            self.reopen()
            cached = self.call("cached", accountId=key)
            self.assertEqual({m["id"] for m in cached["messages"]}, {"recent", "old"})
            self.assertTrue(next(m for m in cached["messages"] if m["id"] == "old")["starred"])
            ids, cursor, unavailable = ["recent", "lost", "old"], "history-1", set()
            self.assertNotIn("warning", self.call("inbox", accountId=key))
            ids, cursor, unavailable = ["older", "last"], "history-2", {"last"}
            history = self.call("inbox", accountId=key, more=True)
            self.assertTrue(history["incomplete"])
            self.assertTrue(history["hasMore"])
            self.reopen()
            unavailable.clear()
            retry = self.call("inbox", accountId=key, more=True)
            self.assertNotIn("warning", retry)
            self.assertEqual([path.split("pageToken=")[1] for path, _ in requests if "pageToken=" in path],
                             ["history-1", "history-1"])
            self.assertNotIn("test-private", self.device.records[key])
            self.assertEqual(len(self.call("cached", accountId=key)["messages"]), 5)

    def test_gmail_all_details_too_large_is_not_an_empty_inbox(self):
        self.device.googleToken = lambda *args: json.dumps({"email": "me@example.org", "token": "fixture"})
        ids = ["cached"]
        def route(path, auth):
            if path.endswith("/profile"):
                return {"emailAddress": "me@example.org"}
            if "/messages?" in path:
                return {"messages": [{"id": mid} for mid in ids]}
            if "/messages/large" in path:
                return {"body": "a" * (2 * 1024 * 1024)}
            return {"id": "cached", "labelIds": ["INBOX"], "internalDate": "1797573600000",
                    "payload": {"mimeType": "text/plain", "body": {"data": "SGVsbG8"}}}

        with mail_server(route):
            key = self.call("oauth", provider="gmail", remember=True)["account"]["id"]
            first = self.call("inbox", accountId=key)
            self.call("patch", accountId=key, id="cached", fields={"starred": True})
            ids[:] = ["large-1", "large-2"]
            packet = json.dumps(dict(id=7, method="inbox", data=dict(accountId=key)))
            _, result, error = json.loads(self.bridge.reply(packet))
            self.assertIsNone(result)
            self.assertIn("2 MiB", error)
            self.reopen()
            saved = self.call("cached", accountId=key)
            self.assertTrue(saved["messages"][0]["starred"])
            self.assertEqual(first["lastSync"], saved["lastSync"])
            ids.clear()
            self.assertEqual(self.call("inbox", accountId=key)["messages"], [])

    def test_gmail_partial_sync_and_storage_failure_report_both(self):
        self.device.googleToken = lambda *args: json.dumps({"email": "me@example.org", "token": "fixture"})
        with patch.object(providers, "_http_json", return_value={"emailAddress": "me@example.org"}):
            key = self.call("oauth", provider="gmail", remember=True)["account"]["id"]
        partial = providers.InboxPage([{"id": "recent"}], source="gmail", warning="邮件详情读取超时，请重试。")
        with patch.object(providers, "fetch_inbox", return_value=partial), patch.object(
                self.device, "saveRecord", side_effect=OSError("private")):
            result = self.call("inbox", accountId=key)
        self.assertIn("详情", result["warning"])
        self.assertIn("保存失败", result["warning"])
        self.assertNotIn("收信成功", result["warning"])
        self.assertNotIn("private", str(result))

    def test_google_reconnect_pins_account_and_ignores_untrusted_bridge_fields(self):
        calls = []
        def token(email, stale, interactive):
            calls.append((email, stale, interactive))
            return json.dumps({"email": email or "first@example.org", "token": "first-token"})

        self.device.googleToken = token
        with patch.object(providers, "_http_json", return_value={"emailAddress": "first@example.org"}):
            key = self.call("oauth", provider="gmail", email="other@example.org", remember=True,
                            access_token="forged", google_auth="desktop")["account"]["id"]
            account = self.call("oauth", provider="gmail", reconnectId=key, remember=False)["account"]
            self.assertTrue(account["remembered"])
            self.assertEqual(account["id"], key)
        self.assertEqual(calls, [("", "", True), ("first@example.org", "", True)])
        old = dict(self.device.records)
        self.device.googleToken = lambda *args: json.dumps({"email":"other@example.org", "token":"other-token"})
        packet = dict(id=9, method="oauth", data=dict(provider="gmail", reconnectId=key))
        with patch.object(providers, "_http_json") as http:
            result = json.loads(self.bridge.reply(json.dumps(packet)))
            self.assertTrue(result[2])
            http.assert_not_called()
        self.assertEqual(old, self.device.records)
        self.assertNotIn("other-token", str(result))

    def test_google_native_failure_cancel_and_missing_play_services(self):
        packet = json.dumps(dict(id=9, method="oauth", data=dict(provider="gmail", remember=True)))
        for code, message in (("unavailable", "Google Play"), ("cancelled", "取消"),
                              ("reauthorize", "重新授权"), ("timeout", "超时"), ("private", "授权")):
            with self.subTest(code=code):
                self.device.googleToken = lambda *args: json.dumps({"error": code, "token": "private"})
                reply = self.bridge.reply(packet)
                self.assertIn(message, json.loads(reply)[2])
                self.assertNotIn("private", reply)
        def cancelled(*args):
            self.device.cancelled = True
            return json.dumps({"email": "cancel@example.org", "token": "private"})
        self.device.googleToken = cancelled
        with patch.object(providers, "_http_json") as http:
            self.assertIn("取消", json.loads(self.bridge.reply(packet))[2])
            http.assert_not_called()
        self.assertFalse(self.device.records)
        self.assertEqual(self.device.urls, [])

    def test_google_two_accounts_silent_reauth_does_not_prompt_or_mix_accounts(self):
        responses = ["a@example.org", "b@example.org"]
        def authorize(email, stale, interactive):
            self.assertTrue(interactive)
            return json.dumps({"email": responses.pop(0), "token": "ephemeral"})
        self.device.googleToken = authorize
        with patch.object(providers, "_http_json", side_effect=[
                {"emailAddress": "a@example.org"}, {"emailAddress": "b@example.org"}]):
            ids = [self.call("oauth", provider="gmail", remember=True)["account"]["id"] for i in range(2)]
        self.reopen()
        lookups = []
        def renew(email, stale, interactive):
            lookups.append((email, interactive))
            if email == "a@example.org":
                return json.dumps({"error": "reauthorize"})
            return json.dumps({"email": email, "token": "second"})
        self.device.googleToken = renew
        def inbox(profile, **kwargs):
            self.assertEqual(providers._get_access_token(profile), "second")
            return providers.InboxPage([{"id": "message", "body": "second mail"}], source="gmail")
        with patch.object(providers, "fetch_inbox", side_effect=inbox), patch.object(
                providers, "_http_json", return_value={"emailAddress": "b@example.org"}):
            pkt = dict(id=8, method="inbox", data=dict(accountId=ids[0]))
            self.assertIn("重新授权", json.loads(self.bridge.reply(json.dumps(pkt)))[2])
            self.assertEqual(self.call("inbox", accountId=ids[1])["messages"][0]["body"], "second mail")
        self.assertEqual(lookups, [("a@example.org", False), ("b@example.org", False)])
        self.assertEqual(self.call("cached", accountId=ids[0])["messages"], [])
        self.assertEqual(self.device.urls, [])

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
            packet = dict(id=2, method=method, data={"url": "file:///data", "provider": "unknown"})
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

    def test_receiving_preferences_schedule_and_denial_are_independent(self):
        initial = dict(background=False, interval=15, notifications=False)
        self.assertEqual(self.call("receiveSettings"), initial)
        self.assertIsNone(self.device.schedule)
        self.assertEqual(self.device.permission_requests, 0)
        settings = dict(initial, background=True, interval=30)
        self.call("setReceiveSettings", **settings)
        self.assertEqual(json.loads(PhoneStorage(self.device).stringForKey_("Receiving")), settings)
        self.assertEqual(self.device.schedule, 30)
        self.assertEqual(self.device.permission_requests, 0)
        packet = dict(id=7, method="setReceiveSettings", data=dict(settings, notifications=True))
        self.assertIn("通知权限", json.loads(self.bridge.reply(json.dumps(packet)))[2])
        self.assertEqual(self.device.permission_requests, 1)
        self.assertFalse(self.call("receiveSettings")["notifications"])
        self.assertEqual(self.device.schedule, 30)
        self.device.schedule = None
        self.reopen()
        self.assertEqual(self.device.schedule, 30)
        self.assertEqual(self.device.permission_requests, 1)
        self.assertTrue(self.device.autoReceive())
        self.call("setReceiveSettings", **dict(settings, background=False))
        self.assertIsNone(self.device.schedule)
        self.assertEqual(self.call("receiveSettings")["interval"], 30)
        self.assertFalse(self.device.records)

    def test_damaged_receiving_preference_does_not_block_the_local_inbox(self):
        key = self.connect(True)
        with patch.object(self.device, "receiveSettings", side_effect=RuntimeError("private")):
            self.assertEqual(self.reopen()["accounts"][0]["id"], key)
        self.assertEqual(self.call("receiveSettings"), dict(background=False, interval=15, notifications=False))
        self.assertIsNone(self.device.schedule)

    def test_page_cannot_start_a_job_supply_notification_text_or_set_a_short_interval(self):
        for method, data in (("poll", {}), ("notifyMail", {"count": 1, "subject": "untrusted"}),
                             ("setReceiveSettings", dict(background=True, interval=5, notifications=True))):
            packet = json.dumps(dict(id=7, method=method, data=data))
            self.assertTrue(json.loads(self.bridge.reply(packet))[2])
        self.assertIsNone(self.device.schedule)
        self.assertEqual(self.device.permission_requests, 0)
        self.assertFalse(self.device.notifications)

    def test_headless_job_restores_the_vault_and_only_reports_new_mail_counts(self):
        key = self.connect(True)
        self.device.permission = True
        self.call("setReceiveSettings", background=True, interval=60, notifications=True)
        self.bridge.close()
        self.device.visible = False
        self.bridge = AndroidBridge(self.device)
        old = {"id": "3:1", "unread": True, "body": "private body", "date": "2026-12-01T08:00:00Z"}
        new = dict(old, id="3:2", date="2026-12-02T08:00:00Z")
        with patch.object(providers, "fetch_inbox", side_effect=[
                providers.InboxPage([old], source="imap:3"), providers.InboxPage([new, old], source="imap:3")]):
            self.bridge.poll()
            self.assertEqual(self.device.notifications, [])
            self.bridge.poll()
        self.assertEqual(self.device.notifications, [1])
        self.assertEqual(type(self.device.notifications[0]), int)
        self.assertGreater(self.device.changes, 0)
        self.assertEqual(self.device.permission_requests, 1)
        self.assertFalse(self.device.urls)
        self.reopen()
        self.assertEqual({m["id"] for m in self.call("cached", accountId=key)["messages"]}, {"3:1", "3:2"})

    def test_headless_google_refresh_uses_only_the_saved_identity_and_never_prompts(self):
        email = "me@example.org"
        self.device.googleToken = Mock(return_value=json.dumps({"email": email, "token": "short-lived"}))
        with patch.object(providers, "_http_json", return_value={"emailAddress": email}):
            key = self.call("oauth", provider="gmail", remember=True)["account"]["id"]
        self.call("setReceiveSettings", background=True, interval=15, notifications=False)
        self.bridge.close()
        self.device.googleToken.reset_mock()
        self.device.visible = False
        self.bridge = AndroidBridge(self.device)

        def fetch(profile, **kwargs):
            token = providers._get_access_token(profile)
            return providers.InboxPage([{"id": "1", "body": "synced" if token == "short-lived" else ""}],
                                       source="gmail")

        with patch.object(providers, "_http_json", return_value={"emailAddress": email}), patch.object(
                providers, "fetch_inbox", side_effect=fetch):
            self.bridge.poll()
        self.device.googleToken.assert_called_once_with(email, "", False)
        self.assertEqual(self.call("cached", accountId=key)["messages"][0]["body"], "synced")
        self.assertNotIn("short-lived", self.device.records[key])
        self.assertFalse(self.device.urls)

    def test_job_stopped_while_waiting_for_the_provider_cannot_notify(self):
        key = self.connect(True)
        self.device.permission = True
        self.call("setReceiveSettings", background=True, interval=15, notifications=True)
        first = {"id": "3:1", "unread": True, "date": "2026-12-01T08:00:00Z"}
        with patch.object(providers, "fetch_inbox", return_value=providers.InboxPage([first], source="imap:3")):
            self.call("inbox", accountId=key)
        self.device.visible = False

        def stopped(*args, **kwargs):
            self.device.poll_active = False
            return providers.InboxPage([dict(first, id="3:2", date="2026-12-02T08:00:00Z"), first], source="imap:3")

        with patch.object(providers, "fetch_inbox", side_effect=stopped) as fetch:
            self.bridge.poll()
            fetch.assert_called_once()
            self.bridge.poll()
            fetch.assert_called_once()
        self.assertFalse(self.device.notifications)

    def test_update_preferences_default_persist_and_stay_independent(self):
        storage = PhoneStorage(self.device)
        self.assertFalse(storage.boolForKey_("PreviewUpdates"))
        storage.setBool_forKey_(True, "PreviewUpdates")
        self.assertTrue(storage.boolForKey_("PreviewUpdates"))
        storage.setBool_forKey_(True, "PauseAutoReceive")
        self.assertTrue(storage.boolForKey_("PauseAutoReceive"))
        self.assertFalse(self.call("session")["autoReceive"])
        self.assertTrue(storage.boolForKey_("PreviewUpdates"))
        storage.setBool_forKey_(False, "PauseAutoReceive")
        self.assertFalse(storage.boolForKey_("PauseAutoReceive"))
        self.assertTrue(storage.boolForKey_("PreviewUpdates"))
        self.assertTrue(self.reopen()["autoReceive"])
        self.call("autoReceive", enabled=False)
        self.assertFalse(self.call("session")["autoReceive"])
        self.assertTrue(PhoneStorage(self.device).boolForKey_("PreviewUpdates"))

    def test_update_methods_route_through_service(self):
        def echo(method, data):
            return {"method": method, "data": data}

        with patch.object(self.bridge.service, "request", side_effect=echo):
            self.assertEqual(self.call("updateSettings"),
                             {"method": "updateSettings", "data": {}})
            self.assertEqual(self.call("setUpdateChannel", channel="preview"),
                             {"method": "setUpdateChannel", "data": {"channel": "preview"}})
            self.assertEqual(self.call("checkUpdates"),
                             {"method": "checkUpdates", "data": {}})
            self.assertEqual(self.call("downloadUpdate", version="0.3.4-beta.2"),
                             {"method": "downloadUpdate", "data": {"version": "0.3.4-beta.2"}})
            self.assertEqual(self.call("openReleases"),
                             {"method": "openReleases", "data": {}})

    def test_download_update_publishes_new_file_without_overwriting(self):
        asset = Asset("https://github.com/foldmail/foldmail/releases/download/v0.3.4/Foldmail-0.3.4.apk",
                      "Foldmail-0.3.4.apk", 7, "a" * 64)
        self.device.downloads["Foldmail-0.3.4.apk"] = b"user-file"
        seen = {}

        def fake_download(target, stream, cancelled):
            seen["asset"] = target
            seen["writable"] = stream.writable()
            seen["cancelled"] = cancelled()
            stream.write(b"apkdata")

        with patch.object(updates, "download", side_effect=fake_download):
            result = self.bridge.save_update(asset, self.device.isLoginCancelled)
        self.assertEqual(result, {"status": "saved", "filename": "Foldmail-0.3.4 (1).apk",
                                  "location": "系统下载目录", "installable": True})
        self.assertIs(seen["asset"], asset)
        self.assertTrue(seen["writable"])
        self.assertFalse(seen["cancelled"])
        self.assertEqual(self.device.downloads["Foldmail-0.3.4.apk"], b"user-file")
        self.assertEqual(self.device.downloads["Foldmail-0.3.4 (1).apk"], b"apkdata")
        self.assertTrue(self.device.temps)
        self.assertTrue(all(not os.path.exists(path) for path in self.device.temps))

    def test_android_installs_from_verified_copy_and_survives_restart(self):
        asset = updates.Asset("Foldmail-1.0.0-Android.apk", 7,
                              "https://github.com/rayyu999/Foldmail/releases/download/v1.0.0/Foldmail-1.0.0-Android.apk",
                              "a" * 64)
        release = updates.Release("1.0.0", "v1.0.0", False, True, asset)
        with patch.object(updates, "check", return_value=release), patch.object(
                updates, "download", side_effect=lambda a, s, c: s.write(b"apkdata")) as download:
            with patch.object(self.bridge.service.session, "load", side_effect=AssertionError):
                self.assertEqual(self.call("installUpdate"), {"status": "invalid"})
                self.call("checkUpdates")
                saved = self.call("downloadUpdate", version="1.0.0")
                self.assertTrue(saved["installable"])
                self.assertEqual(self.device.staged, (asset.name, asset.sha256, 7, False, b"apkdata"))
                self.assertEqual(self.device.installs, 0)
                self.assertEqual(self.call("installUpdate"), {"status": "opened"})
            self.device.downloads.clear()
            self.reopen()
            self.assertEqual(self.call("updateSettings")["pendingInstall"], asset.name)
            for status in ("ready", "unavailable", "opened"):
                self.device.install_status = status
                self.assertEqual(self.call("installUpdate"), {"status": status})
            self.assertFalse(self.call("setUpdateChannel", channel="preview").get("pendingInstall"))
            self.assertEqual(self.call("installUpdate"), {"status": "invalid"})
            self.assertEqual(self.call("setUpdateChannel", channel="stable")["pendingInstall"], asset.name)
            self.assertEqual(download.call_count, 1)
        self.assertFalse(self.device.urls)
        self.assertTrue(all(not os.path.exists(path) for path in self.device.temps))

    def test_install_rejects_page_supplied_targets_and_overlapping_work(self):
        with patch.object(self.device, "installUpdate") as install:
            for key in ("uri", "url", "path", "filename", "version", "sha256"):
                pkt = dict(id=5, method="installUpdate", data={key: "file:///other.apk"})
                self.assertTrue(json.loads(self.bridge.reply(json.dumps(pkt)))[2])
            packet = json.dumps(dict(id=5, method="installUpdate", data={}))
            with self.bridge.service.updates.lock:
                self.assertTrue(json.loads(self.bridge.reply(packet))[2])
            install.assert_not_called()
            install.side_effect = RuntimeError("private path")
            self.assertEqual(self.call("installUpdate"), {"status": "unavailable"})

    def test_android_8_and_9_install_in_app_without_storage_permission(self):
        self.device.downloads_supported = False
        asset = Asset("https://github.com/rayyu999/Foldmail/releases/download/v1.0.0/Foldmail-1.0.0-Android.apk",
                      "Foldmail-1.0.0-Android.apk", 7, "a" * 64)
        with patch.object(updates, "download", side_effect=lambda a, s, c: s.write(b"apkdata")):
            result = self.bridge.save_update(asset, lambda: False)
        self.assertTrue(result["installable"])
        self.assertEqual(result["status"], "saved")
        self.assertEqual(self.call("installUpdate"), {"status": "opened"})
        self.assertFalse(self.device.urls)
        self.assertFalse(self.device.downloads)

    def test_download_update_cleans_temp_and_translates_failures(self):
        asset = Asset("https://github.com/foldmail/foldmail/releases/download/v0.3.4/Foldmail-0.3.4.apk",
                      "Foldmail-0.3.4.apk", 7, "a" * 64)

        def corrupted(target, stream, cancelled):
            stream.write(b"partial")
            raise updates.UpdateError("安装包校验失败。")

        with patch.object(updates, "download", side_effect=corrupted):
            with self.assertRaises(updates.UpdateError) as raised:
                self.bridge.save_update(asset, lambda: False)
        self.assertEqual(str(raised.exception), "安装包校验失败。")
        self.assertTrue(self.device.temps)
        self.assertTrue(all(not os.path.exists(path) for path in self.device.temps))
        self.assertFalse(self.device.downloads)

        with patch.object(updates, "download", side_effect=RuntimeError("private path")):
            with self.assertRaises(app.RequestError) as failed:
                self.bridge.save_update(asset, lambda: False)
        self.assertNotIn("private", str(failed.exception))
        self.assertTrue(all(not os.path.exists(path) for path in self.device.temps))
        self.assertFalse(self.device.downloads)

        self.device.stage_failure = RuntimeError("private storage")
        with patch.object(updates, "download", side_effect=lambda a, s, c: s.write(b"apkdata")):
            with self.assertRaises(app.RequestError) as failed:
                self.bridge.save_update(asset, lambda: False)
        self.assertNotIn("private", str(failed.exception))
        self.assertTrue(all(not os.path.exists(path) for path in self.device.temps))
        self.assertFalse(self.device.downloads)

        self.assertIsNone(self.device.staged)
        self.device.stage_failure = None
        self.device.publish_failure = RuntimeError("public copy unavailable")
        with patch.object(updates, "download", side_effect=lambda a, s, c: s.write(b"apkdata")):
            result = self.bridge.save_update(asset, lambda: False)
        self.assertTrue(result["installable"])
        self.assertEqual(self.call("installUpdate"), {"status": "opened"})
        self.assertFalse(self.device.downloads)
