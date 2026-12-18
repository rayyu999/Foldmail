"""HTTP boundary checks. No connections to mail providers."""
import http.client
import json
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import app


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.server = app.make_server(0)
        self.port = self.server.server_port
        self.origin = f"http://localhost:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        code, _, self.cookie = self.request("/api/session")
        self.assertEqual(code, 200)

    def request(self, path, data=None, cookie=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        base = {"Host": f"localhost:{self.port}", "X-Foldmail": "1"}
        if cookie:
            base["Cookie"] = cookie
        if data is not None:
            base.update({"Origin": self.origin, "Content-Type": "application/json"})
        base.update(headers)
        conn.request("GET" if data is None else "POST", path,
                     None if data is None else json.dumps(data), base)
        response = conn.getresponse()
        body = response.read()
        if response.getheader("Content-Type", "").startswith("application/json"):
            body = json.loads(body)
        cookie = response.getheader("Set-Cookie", "").split(";")[0]
        conn.close()
        return response.status, body, cookie

    def test_loopback_entry_canonicalizes_only_the_home_page(self):
        host = f"127.0.0.1:{self.port}"
        self.assertEqual(self.request("/", Host=host)[0], 303)
        self.assertEqual(self.request("/api/session", Host=host)[0], 403)

    def test_local_origin_only(self):
        self.assertEqual(self.request("/api/session", Host="other.example")[0], 403)
        self.assertEqual(self.request("/api/send", {}, self.cookie, Origin="null")[0], 403)
        self.assertEqual(self.request("/api/send", {}, self.cookie, Origin="https://untrusted.test")[0], 403)
        self.assertEqual(self.request("/api/session", **{"X-Foldmail": ""})[0], 403)
        for path in ["/.env", "/%2e%2e/.env", "/app.py", "/../app.py"]:
            self.assertNotEqual(self.request(path)[0], 200)

    def test_private_account(self):
        data = {"provider": "qq", "email": "a@qq.com", "password": "unused-test-secret"}
        with patch.object(app.providers, "connect_password", return_value=data.copy()):
            status, result, _ = self.request("/api/connect", data, self.cookie)
            self.assertEqual(status, 200)
        self.assertNotIn(data["password"], json.dumps(result))
        account_id = result["account"]["id"]
        _, other, cookie = self.request("/api/session")
        self.assertEqual(other["accounts"], [])
        with patch.object(app.providers, "send_mail") as send:
            payload = {"accountId": account_id, "to": "b@example.com", "subject": "hi", "body": "Hello"}
            self.assertEqual(self.request("/api/send", payload, cookie)[0], 404)
            self.assertEqual(self.request("/api/send", {**payload, "to": "b@example.com,c@example.com"}, self.cookie)[0], 400)
            send.assert_not_called()
            self.assertEqual(self.request("/api/send", payload, self.cookie)[0], 200)
            send.assert_called_once()
        self.request("/api/disconnect", {"accountId": account_id}, self.cookie)
        self.assertEqual(self.request("/api/inbox", {"accountId": account_id}, self.cookie)[0], 404)

    @patch.dict("os.environ", GOOGLE_CLIENT_ID="client", GOOGLE_CLIENT_SECRET="secret")
    @patch.object(app.providers, "exchange", return_value={"provider": "gmail", "email": "me@gmail.com"})
    def test_callback_is_bound_to_session_and_single_use(self, exchange):
        _, data, _ = self.request("/api/oauth", {"provider": "gmail"}, self.cookie)
        state = parse_qs(urlsplit(data["url"]).query)["state"][0]
        path = f"/oauth/callback?state={state}&code=fake"
        status, body, _ = self.request(path, cookie=self.request("/api/session")[2])
        self.assertEqual((status, body), (303, b""))
        self.request("/oauth/callback?state=invalid&code=fake", cookie=self.cookie)
        exchange.assert_not_called()
        self.request(path, cookie=self.cookie)
        self.request(path, cookie=self.cookie)
        exchange.assert_called_once()
        self.assertEqual(exchange.call_args.args[2], "fake")
        self.assertEqual(len(self.request("/api/session", cookie=self.cookie)[1]["accounts"]), 1)

    def test_history_keeps_provider_cursor_private(self):
        profile = {"provider": "qq", "email": "one@qq.com", "password": "fake"}
        with patch.object(app.providers, "connect_password", return_value=profile.copy()):
            _, response, _ = self.request("/api/connect", profile, self.cookie)
        data = {"accountId": response["account"]["id"]}
        with patch.object(app.providers, "fetch_inbox", side_effect=[
                app.providers.InboxPage([{"id": "a"}], "private-next"), app.providers.InboxPage([{"id": "b"}], None)
        ]) as fetch:
            _, result, _ = self.request("/api/inbox", data, self.cookie)
            self.assertTrue(result["hasMore"])
            self.assertNotIn("private-next", json.dumps(result))
            _, result, _ = self.request("/api/inbox", dict(data, more=True), self.cookie)
            self.assertEqual(fetch.call_args.kwargs["cursor"], "private-next")
            self.assertFalse(result["hasMore"])
            self.assertEqual(result["messages"][0]["id"], "b")

    def test_two_views_of_one_browser_account_advance_independently(self):
        profile = {"provider": "qq", "email": "one@qq.com", "password": "fake"}
        with patch.object(app.providers, "connect_password", return_value=profile.copy()):
            _, result, _ = self.request("/api/connect", profile, self.cookie)
        key = result["account"]["id"]
        first, second = [{"accountId": key, "viewId": self.request("/api/session", cookie=self.cookie)[1]["viewId"]}
                         for _ in range(2)]
        self.assertNotEqual(first, second)
        page = app.providers.InboxPage
        with patch.object(app.providers, "fetch_inbox", side_effect=[
                page([{"id": "a"}], "next1"), page([{"id": "b"}], "tail"),
                page([{"id": "a"}], "next2"), page([{"id": "b"}]), page([{"id": "c"}])]) as fetch:
            for data in (first, dict(first, more=True), second, dict(second, more=True), dict(first, more=True)):
                self.assertEqual(self.request("/api/inbox", data, self.cookie)[0], 200)
            self.assertEqual([c.kwargs["cursor"] for c in fetch.call_args_list], [None, "next1", None, "next2", "tail"])

    def test_disconnect_during_refresh_discards_incoming_data(self):
        profile = {"provider": "qq", "email": "one@qq.com", "password": "fake"}
        with patch.object(app.providers, "connect_password", return_value=profile.copy()):
            _, response, _ = self.request("/api/connect", profile, self.cookie)
        data = {"accountId": response["account"]["id"]}

        def receive(*args, **kwargs):
            self.request("/api/disconnect", data, self.cookie)
            return [{"subject": "private"}]

        with patch.object(app.providers, "fetch_inbox", side_effect=receive):
            status, body, _ = self.request("/api/inbox", data, self.cookie)
        self.assertEqual(status, 404)
        self.assertNotIn("private", json.dumps(body))

    def test_secret_is_never_returned_on_unexpected_failure(self):
        with patch.object(app.providers, "connect_password", side_effect=RuntimeError("private phrase")):
            status, data, _ = self.request("/api/connect", {
                "provider": "qq", "email": "a@qq.com", "password": "unused"
            }, self.cookie)
        self.assertGreaterEqual(status, 400)
        self.assertNotIn("private phrase", json.dumps(data))
