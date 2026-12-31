import base64
import hashlib
import io
import json
import os
import smtplib
import socket
import ssl
import sys
import time
import unittest
from email import policy
from email.parser import BytesParser
from email.message import EmailMessage
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import providers
from gmail_transport import mail_server


REDIRECT_URI = "http://127.0.0.1:8765/oauth/callback"
VERIFIER = "v" * 64


def _b64u(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _jwt(claims):
    return (
        _b64u(b'{"alg":"none"}')
        + "."
        + _b64u(json.dumps(claims).encode("utf-8"))
        + "."
    )


def _raw_mail(
    subject="主题",
    from_header="王小明 <wang@example.com>",
    to_header="alice@example.com",
    date_header="Wed, 17 Dec 2026 10:00:00 +0800",
    body=None,
    html=None,
    attachments=False,
):
    msg = EmailMessage(policy=policy.default)
    msg["From"] = from_header
    msg["To"] = to_header
    msg["Subject"] = subject
    msg["Date"] = date_header
    if body is not None and html is not None:
        msg.set_content(body)
        msg.add_alternative(html, subtype="html")
    elif body is not None:
        msg.set_content(body)
    elif html is not None:
        msg.set_content(html, subtype="html")
    if attachments:
        msg.add_attachment(
            b"BINARY-ATTACHMENT-DATA",
            maintype="application",
            subtype="octet-stream",
            filename="report.bin",
        )
        msg.add_attachment(
            "机密附件内容".encode("utf-8"),
            maintype="text",
            subtype="plain",
            filename="note.txt",
        )
    return msg.as_bytes()


class FakeResponse:
    def __init__(self, payload=b""):
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload).encode("utf-8")
        elif isinstance(payload, str):
            payload = payload.encode("utf-8")
        self._data = payload

    def read(self, n=-1):
        if n is None or n < 0:
            data, self._data = self._data, b""
            return data
        data = self._data[:n]
        self._data = self._data[n:]
        return data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _gmail_message(
    mid,
    subject="Gmail 主题",
    body="Gmail 正文",
    labels=("INBOX",),
    date_header="Wed, 17 Dec 2026 10:00:00 +0800",
):
    return {
        "id": mid,
        "labelIds": list(labels),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": "王小明 <wang@example.com>"},
                {"name": "To", "value": "alice@example.com"},
                {"name": "Date", "value": date_header},
            ],
            "body": {"data": _b64u(body.encode("utf-8"))},
        },
    }


class FakeIMAP:
    instances = []
    fail_login = False

    def __init__(self, host="", port=0, ssl_context=None, timeout=None):
        self.host = host
        self.port = port
        self.ssl_context = ssl_context
        self.timeout = timeout
        self.commands = []
        self.fetch_specs = []
        self.search_data = b""
        self.search_response = None
        self.fetch_responses = {}
        self.omit_flags = False
        self.uidvalidity = None
        self.messages = {}
        self.logged_out = False
        FakeIMAP.instances.append(self)

    def login(self, email, password):
        self.commands.append(("LOGIN", email, password))
        if self.fail_login:
            raise providers.imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        return ("OK", [b"LOGIN completed"])

    def select(self, mailbox="INBOX", readonly=False):
        self.commands.append(("EXAMINE" if readonly else "SELECT", mailbox, readonly))
        return ("OK", [b"1"])

    def response(self, code):
        self.commands.append(("RESPONSE", code))
        if code == "UIDVALIDITY" and self.uidvalidity is not None:
            return ("UIDVALIDITY", [self.uidvalidity])
        return (code, [None])

    def status(self, mailbox, names):
        self.commands.append(("STATUS", mailbox, names))
        if self.uidvalidity is not None:
            value = self.uidvalidity
            if isinstance(value, bytes):
                value = value.decode("ascii")
            return ("OK", [("INBOX (UIDVALIDITY %s)" % value).encode("ascii")])
        return ("OK", [b"INBOX ()"])

    def uid(self, command, *args):
        self.commands.append(("UID", command) + args)
        if command == "SEARCH":
            if self.search_response is not None:
                return self.search_response
            return ("OK", [self.search_data])
        if command == "FETCH":
            uid = args[0]
            key = uid.decode("ascii") if isinstance(uid, bytes) else str(uid)
            spec = args[1] if len(args) > 1 else ""
            if key in self.fetch_responses:
                return self.fetch_responses[key]
            if key not in self.messages:
                return ("OK", [None])
            raw, flags = self.messages[key]
            self.fetch_specs.append(spec)
            if "BODY.PEEK" not in spec:
                if self.omit_flags:
                    return ("OK", [("1 (UID %s)" % key).encode("utf-8")])
                return (
                    "OK",
                    [("1 (UID %s FLAGS (%s))" % (key, flags)).encode("utf-8")],
                )
            if self.omit_flags:
                head = ("1 (UID %s BODY[]<0> {%d}" % (key, len(raw))).encode("utf-8")
            else:
                head = (
                    "1 (UID %s FLAGS (%s) BODY[]<0> {%d}" % (key, flags, len(raw))
                ).encode("utf-8")
            return ("OK", [(head, raw), b")"])
        return ("OK", [None])

    def xatom(self, *args):
        self.commands.append(("XATOM",) + args)
        return ("OK", [b"ID"])

    def logout(self):
        self.logged_out = True
        self.commands.append(("LOGOUT",))
        return ("BYE", [b""])


class FakeSMTPSSL:
    instances = []
    fail_login = False

    def __init__(self, host="", port=0, context=None, timeout=None, **kwargs):
        self.host = host
        self.port = port
        self.context = context
        self.timeout = timeout
        self.events = []
        self.sent = []
        FakeSMTPSSL.instances.append(self)

    def login(self, user, password):
        self.events.append(("login", user, password))
        if self.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"Authentication failed")
        return ("OK", [b"ok"])

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.events.append(("send_message", from_addr, to_addrs))
        self.sent.append((msg, from_addr, to_addrs))
        return {}

    def quit(self):
        self.events.append(("quit",))
        return ("OK", [b"bye"])


class FakeSMTPPlain:
    instances = []
    fail_login = False

    def __init__(self, host="", port=0, timeout=None, **kwargs):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.events = []
        self.sent = []
        FakeSMTPPlain.instances.append(self)

    def ehlo(self, *args):
        self.events.append(("ehlo",))
        return (250, b"ok")

    def starttls(self, context=None):
        self.events.append(("starttls", context))
        return (220, b"ready")

    def login(self, user, password):
        self.events.append(("login", user, password))
        if self.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"Authentication failed")
        return ("OK", [b"ok"])

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.events.append(("send_message", from_addr, to_addrs))
        self.sent.append((msg, from_addr, to_addrs))
        return {}

    def quit(self):
        self.events.append(("quit",))
        return ("OK", [b"bye"])


class ProviderTestCase(unittest.TestCase):
    def setUp(self):
        FakeIMAP.instances = []
        FakeIMAP.fail_login = False
        FakeSMTPSSL.instances = []
        FakeSMTPSSL.fail_login = False
        FakeSMTPPlain.instances = []
        FakeSMTPPlain.fail_login = False

    def _gmail_account(self, token="tok-g", expires_in=3600):
        return {
            "id": "acct-g",
            "provider": "gmail",
            "email": "me@gmail.com",
            "access_token": token,
            "refresh_token": "rt-g",
            "expires_at": time.time() + expires_in,
        }

    def _outlook_account(self, token="tok-o", expires_in=3600):
        return {
            "id": "acct-o",
            "provider": "outlook",
            "email": "me@outlook.com",
            "access_token": token,
            "refresh_token": "rt-o",
            "expires_at": time.time() + expires_in,
        }

    def _android_account(self, callback, token=None, expires_in=3600):
        account = {
            "id": "acct-a",
            "provider": "gmail",
            "email": "me@example.org",
            "google_auth": "android",
            "_google_token": callback,
        }
        if token is not None:
            account["access_token"] = token
            account["expires_at"] = time.time() + expires_in
        return account

    # -- 配置与 OAuth 授权地址 ------------------------------------------------

    def test_outlook_public_desktop_client_uses_pkce_without_client_secret(self):
        builtin = "932cd398-ea7a-4a1d-aac4-fa1d9491e903"
        redirect = "http://localhost:8765/oauth/callback"
        for env, expected in (
            ({}, builtin),
            ({"MICROSOFT_CLIENT_ID": "  ", "MICROSOFT_CLIENT_SECRET": "stale"}, builtin),
            ({"MICROSOFT_CLIENT_ID": builtin.upper(), "MICROSOFT_CLIENT_SECRET": "stale"}, builtin),
            ({"MICROSOFT_CLIENT_ID": "public-id"}, "public-id"),
        ):
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                self.assertTrue(providers.configured("outlook"))
                url = providers.auth_url("outlook", redirect, "state", VERIFIER)
                query = parse_qs(urlsplit(url).query)
                self.assertEqual(query["client_id"], [expected])
                self.assertEqual(query["redirect_uri"], [redirect])
                self.assertEqual(query["code_challenge_method"], ["S256"])
                self.assertNotIn("client_secret", query)
                responses = [
                    {"access_token": "one", "refresh_token": "refresh",
                     "id_token": _jwt({"email": "a@example.org"})},
                    {"access_token": "two"},
                ]
                with mock.patch.object(providers, "_http_json", side_effect=responses) as token:
                    account = providers.exchange("outlook", redirect, "code", VERIFIER)
                    self.assertEqual(providers._get_access_token(account, force=True), "two")
                for call in token.call_args_list:
                    params = parse_qs(call.kwargs["data"].decode(), keep_blank_values=True)
                    self.assertEqual(params["client_id"], [expected])
                    self.assertNotIn("client_secret", params)

    def test_configured_and_google_auth_url(self):
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ):
            self.assertTrue(providers.configured("gmail"))
            self.assertTrue(providers.configured("outlook"))
            self.assertTrue(providers.configured("qq"))
            self.assertTrue(providers.configured("163"))
            self.assertTrue(providers.configured("icloud"))
            self.assertFalse(providers.configured("unknown"))
            url = providers.auth_url("gmail", REDIRECT_URI, "state-1", VERIFIER)
        self.assertNotIn("gsec", url)
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "accounts.google.com")
        self.assertEqual(parsed.path, "/o/oauth2/v2/auth")
        self.assertEqual(query["client_id"], ["gid"])
        self.assertEqual(query["redirect_uri"], [REDIRECT_URI])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["state"], ["state-1"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertEqual(query["prompt"], ["consent"])
        scope = query["scope"][0].split()
        self.assertIn("openid", scope)
        self.assertIn("email", scope)
        self.assertIn("https://www.googleapis.com/auth/gmail.modify", scope)
        self.assertIn("https://www.googleapis.com/auth/gmail.send", scope)
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        self.assertEqual(query["code_challenge"], [expected])

    def test_microsoft_auth_url_and_validation_errors(self):
        with mock.patch.dict(
            os.environ,
            {"MICROSOFT_CLIENT_ID": "mid", "MICROSOFT_CLIENT_SECRET": "msec"},
            clear=True,
        ):
            self.assertTrue(providers.configured("outlook"))
            self.assertFalse(providers.configured("gmail"))
            url = providers.auth_url("outlook", "http://localhost:9000/cb", "st", VERIFIER)
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.netloc, "login.microsoftonline.com")
        self.assertEqual(parsed.path, "/common/oauth2/v2.0/authorize")
        self.assertEqual(query["client_id"], ["mid"])
        self.assertEqual(query["response_mode"], ["query"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        scope = query["scope"][0].split()
        self.assertIn("offline_access", scope)
        self.assertIn("openid", scope)
        self.assertIn("email", scope)
        self.assertIn("https://graph.microsoft.com/Mail.ReadWrite", scope)
        self.assertIn("https://graph.microsoft.com/Mail.Send", scope)
        self.assertNotIn("msec", url)
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        self.assertEqual(query["code_challenge"], [expected])

        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(providers.ProviderError):
                providers.auth_url("gmail", REDIRECT_URI, "st", VERIFIER)
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ):
            with self.assertRaises(providers.ProviderError):
                providers.auth_url("qq", REDIRECT_URI, "st", VERIFIER)
            with self.assertRaises(providers.ProviderError):
                providers.auth_url("gmail", "https://evil.example/cb", "st", VERIFIER)
            with self.assertRaises(providers.ProviderError):
                providers.auth_url("gmail", REDIRECT_URI, "st", "short")

    # -- OAuth 换取与刷新 ----------------------------------------------------

    def test_exchange_google_pkce_and_result(self):
        calls = []

        def router(req, timeout=None):
            calls.append((req, timeout))
            return FakeResponse(
                {
                    "access_token": "at-1",
                    "refresh_token": "rt-1",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "id_token": _jwt({"email": "me@gmail.com"}),
                }
            )

        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ), mock.patch.object(providers, "urlopen", side_effect=router):
            account = providers.exchange("gmail", REDIRECT_URI, "auth-code", VERIFIER)
        self.assertEqual(len(calls), 1)
        req, timeout = calls[0]
        self.assertEqual(req.full_url, providers.GOOGLE_TOKEN_URL)
        self.assertEqual(req.get_method(), "POST")
        self.assertIsNotNone(timeout)
        self.assertTrue(
            req.get_header("Content-type").startswith("application/x-www-form-urlencoded")
        )
        form = parse_qs(req.data.decode("utf-8"))
        self.assertEqual(form["grant_type"], ["authorization_code"])
        self.assertEqual(form["code"], ["auth-code"])
        self.assertEqual(form["redirect_uri"], [REDIRECT_URI])
        self.assertEqual(form["client_id"], ["gid"])
        self.assertEqual(form["client_secret"], ["gsec"])
        self.assertEqual(form["code_verifier"], [VERIFIER])
        self.assertEqual(account["provider"], "gmail")
        self.assertEqual(account["email"], "me@gmail.com")
        self.assertEqual(account["access_token"], "at-1")
        self.assertEqual(account["refresh_token"], "rt-1")
        self.assertGreater(account["expires_at"], time.time())
        self.assertEqual(account["token_type"], "Bearer")
        self.assertNotIn("google_auth", account)

    def test_google_desktop_auth_url_and_exchange_ignore_web_env(self):
        desktop_redirect = "http://127.0.0.1:54321/"
        web_env = {"GOOGLE_CLIENT_ID": "web-id", "GOOGLE_CLIENT_SECRET": "web-secret"}
        for env in (
            {},
            web_env,
            {
                "GOOGLE_CLIENT_ID": providers.FOLDMAIL_GOOGLE_CLIENT_ID,
                "GOOGLE_CLIENT_SECRET": "orphan",
            },
        ):
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                url = providers.auth_url(
                    "gmail", desktop_redirect, "desk-state", VERIFIER, google_desktop=True
                )
                for provider in ("outlook", "qq"):
                    with self.assertRaises(providers.ProviderError):
                        providers.auth_url(
                            provider, desktop_redirect, "desk-state", VERIFIER,
                            google_desktop=True,
                        )
            parsed = urlsplit(url)
            query = parse_qs(parsed.query)
            self.assertEqual(parsed.netloc, "accounts.google.com")
            self.assertEqual(query["client_id"], [providers.FOLDMAIL_GOOGLE_CLIENT_ID])
            self.assertEqual(query["redirect_uri"], [desktop_redirect])
            self.assertEqual(query["response_type"], ["code"])
            self.assertEqual(query["state"], ["desk-state"])
            self.assertEqual(query["code_challenge_method"], ["S256"])
            self.assertEqual(query["access_type"], ["offline"])
            self.assertEqual(query["prompt"], ["consent"])
            expected = (
                base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode("ascii")).digest())
                .rstrip(b"=")
                .decode("ascii")
            )
            self.assertEqual(query["code_challenge"], [expected])
            self.assertEqual(
                set(query["scope"][0].split()),
                {
                    "https://www.googleapis.com/auth/gmail.modify",
                    "https://www.googleapis.com/auth/gmail.send",
                },
            )
            self.assertNotIn("client_secret", query)
            self.assertNotIn("web-id", url)
            self.assertNotIn("web-secret", url)
            self.assertNotIn("orphan", url)

        calls = []

        def router(req, timeout=None):
            calls.append(req)
            if req.full_url == providers.GMAIL_API_BASE + "/profile":
                return FakeResponse({"emailAddress": "me@gmail.com"})
            return FakeResponse(
                {
                    "access_token": "desk-at",
                    "refresh_token": "desk-rt",
                    "expires_in": 3600,
                    "scope": providers.GMAIL_SCOPES,
                }
            )

        for env in (
            {},
            web_env,
            {
                "GOOGLE_CLIENT_ID": providers.FOLDMAIL_GOOGLE_CLIENT_ID,
                "GOOGLE_CLIENT_SECRET": "orphan",
            },
        ):
            calls.clear()
            with self.subTest(exchange_env=env), \
                    mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(providers, "urlopen", side_effect=router):
                account = providers.exchange(
                    "gmail", desktop_redirect, "desk-code", VERIFIER, google_desktop=True
                )
                for provider in ("outlook", "qq"):
                    with self.assertRaises(providers.ProviderError):
                        providers.exchange(
                            provider, desktop_redirect, "desk-code", VERIFIER,
                            google_desktop=True,
                        )
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1].get_header("Authorization"), "Bearer desk-at")
            req = calls[0]
            self.assertEqual(req.full_url, providers.GOOGLE_TOKEN_URL)
            form = parse_qs(req.data.decode("utf-8"))
            self.assertEqual(form["grant_type"], ["authorization_code"])
            self.assertEqual(form["code"], ["desk-code"])
            self.assertEqual(form["redirect_uri"], [desktop_redirect])
            self.assertEqual(form["code_verifier"], [VERIFIER])
            self.assertEqual(form["client_id"], [providers.FOLDMAIL_GOOGLE_CLIENT_ID])
            self.assertNotIn("client_secret", form)
            self.assertNotIn(b"web-secret", req.data)
            self.assertNotIn(b"orphan", req.data)
            self.assertEqual(account["provider"], "gmail")
            self.assertEqual(account["email"], "me@gmail.com")
            self.assertEqual(account["access_token"], "desk-at")
            self.assertEqual(account["refresh_token"], "desk-rt")
            self.assertEqual(account["google_auth"], "desktop")
            self.assertEqual(account["token_type"], "Bearer")

    def test_builtin_google_rejects_incomplete_gmail_permissions(self):
        for scope in ("openid email", "https://www.googleapis.com/auth/gmail.readonly", "", []):
            with self.subTest(scope=scope), mock.patch.object(
                    providers, "_token_request", return_value={"access_token": "private", "scope": scope}
            ), mock.patch.object(providers, "_http_json") as http:
                with self.assertRaisesRegex(providers.ProviderError, "读取和发送"):
                    providers.exchange("gmail", "http://127.0.0.1:49152", "code", VERIFIER, google_desktop=True)
                http.assert_not_called()

    def test_configured_gmail_treats_builtin_id_as_unconfigured_web_client(self):
        builtin = providers.FOLDMAIL_GOOGLE_CLIENT_ID
        for env in (
            {"GOOGLE_CLIENT_ID": builtin, "GOOGLE_CLIENT_SECRET": "web-secret"},
            {"GOOGLE_CLIENT_ID": builtin.upper(), "GOOGLE_CLIENT_SECRET": "web-secret"},
            {"GOOGLE_CLIENT_ID": "gid"},
            {},
        ):
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                self.assertFalse(providers.configured("gmail"))
                with self.assertRaises(providers.ProviderError):
                    providers.auth_url("gmail", REDIRECT_URI, "st", VERIFIER)
                with self.assertRaises(providers.ProviderError):
                    providers.exchange("gmail", REDIRECT_URI, "code", VERIFIER)
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "web-id", "GOOGLE_CLIENT_SECRET": "web-secret"},
            clear=True,
        ):
            self.assertTrue(providers.configured("gmail"))
            url = providers.auth_url("gmail", REDIRECT_URI, "st", VERIFIER)
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(query["client_id"], ["web-id"])
            self.assertNotIn("client_secret", query)

    def test_desktop_refresh_uses_builtin_client_and_legacy_web_stays_custom(self):
        forms = []

        def router(req, timeout=None):
            forms.append(parse_qs(req.data.decode("utf-8")))
            return FakeResponse({"access_token": "fresh", "expires_in": 3600})

        desktop = {
            "id": "acct-d",
            "provider": "gmail",
            "email": "me@gmail.com",
            "access_token": "old",
            "refresh_token": "rt-d",
            "expires_at": time.time() - 100,
            "google_auth": "desktop",
        }
        for env in (
            {},
            {"GOOGLE_CLIENT_ID": "web-id", "GOOGLE_CLIENT_SECRET": "web-secret"},
            {
                "GOOGLE_CLIENT_ID": providers.FOLDMAIL_GOOGLE_CLIENT_ID,
                "GOOGLE_CLIENT_SECRET": "orphan",
            },
        ):
            forms.clear()
            desktop["access_token"] = "old"
            desktop["expires_at"] = time.time() - 100
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(providers, "urlopen", side_effect=router):
                self.assertEqual(providers._get_access_token(desktop), "fresh")
            self.assertEqual(forms[0]["grant_type"], ["refresh_token"])
            self.assertEqual(forms[0]["refresh_token"], ["rt-d"])
            self.assertEqual(forms[0]["client_id"], [providers.FOLDMAIL_GOOGLE_CLIENT_ID])
            self.assertNotIn("client_secret", forms[0])
        self.assertEqual(desktop["access_token"], "fresh")

        legacy = self._gmail_account(token="old", expires_in=-100)
        forms.clear()
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "web-id", "GOOGLE_CLIENT_SECRET": "web-secret"},
            clear=True,
        ), mock.patch.object(providers, "urlopen", side_effect=router):
            self.assertEqual(providers._get_access_token(legacy), "fresh")
        self.assertEqual(forms[0]["client_id"], ["web-id"])
        self.assertEqual(forms[0]["client_secret"], ["web-secret"])

    def test_google_android_profile_validates_email_and_omits_refresh_token(self):
        profile_url = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
        self.assertEqual(providers.GMAIL_API_BASE + "/profile", profile_url)
        with mock.patch.object(
            providers, "_http_json", return_value={"emailAddress": "Me@Example.org"}
        ) as request:
            profile = providers.google_android_profile("tok-android", "me@example.org")
        request.assert_called_once_with(
            profile_url,
            headers={"Authorization": "Bearer tok-android"},
            method="GET",
            max_bytes=providers.TOKEN_MAX_BYTES,
        )
        self.assertEqual(profile["provider"], "gmail")
        self.assertEqual(profile["email"], "Me@Example.org")
        self.assertEqual(profile["access_token"], "tok-android")
        self.assertEqual(profile["google_auth"], "android")
        self.assertGreater(profile["expires_at"], time.time())
        self.assertNotIn("refresh_token", profile)

        with mock.patch.object(
            providers, "_http_json", return_value={"emailAddress": "other@example.org"}
        ) as request:
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.google_android_profile("tok-secret", "me@example.org")
        request.assert_called_once()
        message = str(ctx.exception)
        self.assertNotIn("tok-secret", message)
        self.assertNotIn("other@example.org", message)
        self.assertNotIn("me@example.org", message)

        for payload in (
            {"emailAddress": ""},
            {"emailAddress": "not-an-email"},
            {"emailAddress": 123},
            {},
        ):
            with self.subTest(payload=payload), mock.patch.object(
                providers, "_http_json", return_value=payload
            ):
                with self.assertRaises(providers.ProviderError):
                    providers.google_android_profile("tok-android", "me@example.org")

        for token in ("", None, "tok-android\r\nX-Injected: 1", "tok android", 123):
            with self.subTest(token=token):
                with mock.patch.object(providers, "_http_json") as request:
                    with self.assertRaises(providers.ProviderError):
                        providers.google_android_profile(token, "me@example.org")
                request.assert_not_called()
        for expected in ("", None, "not-an-email", "a@b"):
            with self.subTest(expected=expected):
                with mock.patch.object(providers, "_http_json") as request:
                    with self.assertRaises(providers.ProviderError):
                        providers.google_android_profile("tok-android", expected)
                request.assert_not_called()

        with mock.patch.object(
            providers, "_http_json", side_effect=providers._Unauthorized()
        ):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.google_android_profile("tok-secret", "me@example.org")
        self.assertEqual(str(ctx.exception), "授权已过期，请重新连接邮箱")

        def failing(req, timeout=None):
            raise HTTPError(
                req.full_url, 500, "Server Error", None, io.BytesIO(b"tok-secret")
            )

        with mock.patch.object(providers, "urlopen", side_effect=failing):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.google_android_profile("tok-secret", "me@example.org")
        self.assertNotIn("tok-secret", str(ctx.exception))
        self.assertTrue(str(ctx.exception))

    def test_android_token_renews_silently_caches_and_verifies_profile(self):
        calls = []
        tokens = iter(["short-1", "short-2", "short-3"])

        def google_token(email, stale):
            calls.append((email, stale))
            return next(tokens)

        account = self._android_account(google_token)
        with mock.patch.object(
            providers, "_http_json", return_value={"emailAddress": "ME@example.org"}
        ) as request:
            self.assertEqual(providers._get_access_token(account), "short-1")
            self.assertEqual(providers._get_access_token(account), "short-1")
            self.assertEqual(request.call_count, 1)
            self.assertEqual(calls, [("me@example.org", "")])
            request.assert_called_once_with(
                providers.GMAIL_API_BASE + "/profile",
                headers={"Authorization": "Bearer short-1"},
                method="GET",
                max_bytes=providers.TOKEN_MAX_BYTES,
            )
            self.assertEqual(account["access_token"], "short-1")
            self.assertGreater(account["expires_at"], time.time())
            self.assertNotIn("refresh_token", account)

            account["expires_at"] = time.time() - 10
            self.assertEqual(providers._get_access_token(account), "short-2")
            self.assertEqual(calls[-1], ("me@example.org", ""))
            self.assertEqual(account["access_token"], "short-2")

            self.assertEqual(providers._get_access_token(account, force=True), "short-3")
            self.assertEqual(calls[-1], ("me@example.org", "short-2"))
            self.assertEqual(account["access_token"], "short-3")
        self.assertEqual(len(calls), 3)

        mismatched = self._android_account(lambda email, stale: "bad-token")
        with mock.patch.object(
            providers, "_http_json", return_value={"emailAddress": "other@example.org"}
        ):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers._get_access_token(mismatched)
        self.assertNotIn("bad-token", str(ctx.exception))
        self.assertNotIn("other@example.org", str(ctx.exception))
        self.assertNotIn("access_token", mismatched)

    def test_android_silent_token_profile_401_retries_once(self):
        calls = []
        tokens = iter(["silent-1", "silent-2"])

        def google_token(email, stale):
            calls.append((email, stale))
            return next(tokens)

        account = self._android_account(google_token)
        with mock.patch.object(
            providers,
            "_http_json",
            side_effect=[providers._Unauthorized(), {"emailAddress": "me@example.org"}],
        ) as request:
            self.assertEqual(providers._get_access_token(account), "silent-2")
        self.assertEqual(calls, [("me@example.org", ""), ("me@example.org", "silent-1")])
        self.assertEqual(request.call_count, 2)
        self.assertEqual(
            request.call_args_list[0].kwargs["headers"],
            {"Authorization": "Bearer silent-1"},
        )
        self.assertEqual(
            request.call_args_list[1].kwargs["headers"],
            {"Authorization": "Bearer silent-2"},
        )
        self.assertEqual(account["access_token"], "silent-2")

        repeated = []
        repeated_tokens = iter(["try-1", "try-2"])

        def google_token_again(email, stale):
            repeated.append((email, stale))
            return next(repeated_tokens)

        account2 = self._android_account(google_token_again)
        with mock.patch.object(
            providers,
            "_http_json",
            side_effect=[providers._Unauthorized(), providers._Unauthorized()],
        ) as request:
            with self.assertRaises(providers.ProviderError) as ctx:
                providers._get_access_token(account2)
        self.assertEqual(str(ctx.exception), "授权已过期，请重新连接邮箱")
        self.assertEqual(repeated, [("me@example.org", ""), ("me@example.org", "try-1")])
        self.assertEqual(request.call_count, 2)
        self.assertNotIn("access_token", account2)

    def test_android_force_refresh_does_not_retry_profile_401_or_use_web(self):
        calls = []
        urls = []

        def google_token(email, stale):
            calls.append((email, stale))
            return "forced-new"

        def unauthorized(url, **kwargs):
            urls.append(url)
            raise providers._Unauthorized()

        account = self._android_account(google_token, token="old-token")
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ), mock.patch.object(providers, "_http_json", side_effect=unauthorized):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers._get_access_token(account, force=True)
        self.assertEqual(str(ctx.exception), "授权已过期，请重新连接邮箱")
        self.assertEqual(calls, [("me@example.org", "old-token")])
        self.assertEqual(urls, [providers.GMAIL_API_BASE + "/profile"])
        self.assertNotIn("access_token", account)
        self.assertNotIn("forced-new", str(ctx.exception))
        self.assertNotIn("old-token", str(ctx.exception))

    def test_android_token_errors_are_sanitized_and_trusted_errors_kept(self):
        no_callback = {
            "id": "acct-a",
            "provider": "gmail",
            "email": "me@example.org",
            "google_auth": "android",
            "refresh_token": "web-rt",
            "access_token": "expired",
            "expires_at": time.time() - 10,
        }
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ), mock.patch.object(providers, "_http_json") as request:
            with self.assertRaises(providers.ProviderError):
                providers._get_access_token(no_callback)
        request.assert_not_called()

        def failing(email, stale):
            raise RuntimeError("native-sdk-secret-detail")

        account = self._android_account(failing)
        with mock.patch.object(providers, "_http_json") as request:
            with self.assertRaises(providers.ProviderError) as ctx:
                providers._get_access_token(account)
        request.assert_not_called()
        self.assertNotIn("native-sdk-secret-detail", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)

        def denied(email, stale):
            raise providers.ProviderError("请先登录 Google 账号。")

        account = self._android_account(denied)
        with self.assertRaises(providers.ProviderError) as ctx:
            providers._get_access_token(account)
        self.assertEqual(str(ctx.exception), "请先登录 Google 账号。")

        for bad_token in ("", None, "tok\ninjected", "tok with space", 123):
            with self.subTest(token=bad_token), mock.patch.object(
                providers, "_http_json"
            ) as request:
                account = self._android_account(lambda e, s, t=bad_token: t)
                with self.assertRaises(providers.ProviderError):
                    providers._get_access_token(account)
                request.assert_not_called()

    def test_android_gmail_api_verifies_new_token_and_401_passes_stale_once(self):
        calls = []
        tokens = iter(["tok-new"])
        profile_auth = []
        inbox_auth = []

        def google_token(email, stale):
            calls.append((email, stale))
            return next(tokens)

        def route(path, auth):
            if path.endswith("/profile"):
                profile_auth.append(auth)
                return {"emailAddress": "me@example.org"}
            inbox_auth.append(auth)
            return 401 if len(inbox_auth) == 1 else {"messages": []}

        account = self._android_account(google_token, token="tok-old")
        with mail_server(route):
            self.assertEqual(providers.fetch_inbox(account), [])
        self.assertEqual(calls, [("me@example.org", "tok-old")])
        self.assertEqual(profile_auth, ["Bearer tok-new"])
        self.assertEqual(inbox_auth, ["Bearer tok-old", "Bearer tok-new"])
        self.assertEqual(account["access_token"], "tok-new")

        for action in (
            lambda a: providers.fetch_inbox(a),
            lambda a: providers.send_mail(a, "to@example.org", "主题", "正文"),
        ):
            urls = []

            def mismatch_router(req, timeout=None):
                urls.append((req.full_url, req.get_header("Authorization")))
                if req.full_url == providers.GMAIL_API_BASE + "/profile":
                    return FakeResponse({"emailAddress": "other@example.org"})
                raise AssertionError("mail must not be accessed with a mismatched token")

            mismatched = self._android_account(lambda e, s: "tok-bad", token="tok-expired",
                                               expires_in=-10)
            with mock.patch.object(providers, "urlopen", side_effect=mismatch_router):
                with self.assertRaises(providers.ProviderError) as ctx:
                    action(mismatched)
            self.assertTrue(urls)
            for url, auth in urls:
                self.assertEqual(url, providers.GMAIL_API_BASE + "/profile")
                self.assertEqual(auth, "Bearer tok-bad")
            self.assertNotIn("tok-bad", str(ctx.exception))

    def test_android_gmail_reuses_connection_and_recovers_dropped_detail(self):
        account = self._android_account(None, token="private-token")
        failures = [ConnectionResetError("private-address")]
        def route(path, auth):
            self.assertEqual(auth, "Bearer private-token")
            if "/messages?" in path:
                return {"messages": [{"id": mid} for mid in ("a", "b", "c")]}
            mid = urlsplit(path).path.rsplit("/", 1)[1]
            if mid == "b" and failures:
                raise failures.pop()
            return _gmail_message(mid)

        with mail_server(route) as (requests, connections):
            page = providers.fetch_inbox(account)
        self.assertEqual({m["id"] for m in page}, {"a", "b", "c"})
        self.assertEqual(len(requests), 5)
        self.assertEqual(requests[2], requests[3])
        self.assertEqual(len(connections), 2)
        self.assertTrue(all(c.closed for c in connections))

    def test_android_gmail_reports_read_stage_and_limits_retries(self):
        account = self._android_account(None, token="secret-token")
        for failure, text, attempts in [
            (TimeoutError("private-address"), "超时", 2),
            (socket.gaierror("private-address"), "解析", 2),
            (ssl.SSLCertVerificationError("private-address"), "证书", 1),
            (302, "请求", 1), (403, "权限", 1), (429, "频繁", 1),
            (503, "暂时", 2),
        ]:
            def route(path, auth):
                if isinstance(failure, int):
                    return failure
                raise failure
            with self.subTest(text=text), mail_server(route) as (requests, _):
                with self.assertRaises(providers.ProviderError) as ctx:
                    providers.fetch_inbox(account)
                message = str(ctx.exception)
                self.assertIn(text, message)
                if attempts == 2:
                    self.assertIn("列表", message)
                self.assertNotIn("private", message)
                self.assertNotIn("secret", message)
                self.assertEqual(len(requests), attempts)

    def test_android_gmail_stops_after_two_failed_messages_and_never_replays_send(self):
        account = self._android_account(None, token="private-token")
        def route(path, auth):
            if "/messages?" in path:
                return {"messages": [{"id": str(i)} for i in range(30)]}
            raise TimeoutError("private-address")
        with mail_server(route) as (requests, connections):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.fetch_inbox(account)
            self.assertIn("详情", str(ctx.exception))
            self.assertNotIn("private", str(ctx.exception))
            self.assertEqual(len(requests), 5)
            self.assertTrue(all(c.closed for c in connections))
        with mock.patch.object(providers, "urlopen", side_effect=TimeoutError("private")) as send:
            with self.assertRaises(providers.ProviderError):
                providers.send_mail(account, "to@example.org", "模拟", "模拟")
            self.assertEqual(send.call_count, 1)

    def test_android_gmail_retries_listing_and_skips_only_failed_detail(self):
        account = self._android_account(None, token="private-token")
        replies = iter([503, {"messages": [{"id": "bad"}, {"id": "ok"}]},
                        502, 502, _gmail_message("ok")])
        with mail_server(lambda path, auth: next(replies)) as (requests, _):
            page = providers.fetch_inbox(account)
        self.assertEqual([m["id"] for m in page], ["ok"])
        self.assertIn("详情", page.warning)
        self.assertEqual(len(requests), 5)

    def test_android_gmail_throttling_or_vanished_message_keeps_earlier_results(self):
        account = self._android_account(None, token="private-token")
        for status, prompt in [(429, "频繁"), (404, "找不到")]:
            def route(path, auth):
                if "/messages?" in path:
                    return {"messages": [{"id": mid} for mid in ("ok", "gone", "another")],
                            "nextPageToken": "skip"}
                if "/messages/gone?" in path:
                    return status
                return _gmail_message(urlsplit(path).path.rsplit("/", 1)[1])
            with self.subTest(status=status), mail_server(route) as (requests, _):
                page = providers.fetch_inbox(account, cursor="old")
                self.assertEqual(page.cursor, "old")
                self.assertIn(prompt, page.warning)
                self.assertIn("ok", [m["id"] for m in page])
                self.assertEqual(sum("/gone?" in path for path, _ in requests), 1)
                if status == 429:
                    self.assertEqual(len(requests), 3)
                else:
                    self.assertIn("another", [m["id"] for m in page])

    def test_exchange_microsoft_claim_and_userinfo_fallback(self):
        calls = []

        def router(req, timeout=None):
            calls.append(req)
            if req.full_url == providers.MICROSOFT_TOKEN_URL:
                return FakeResponse(
                    {
                        "access_token": "at-ms",
                        "refresh_token": "rt-ms",
                        "expires_in": 3600,
                        "id_token": _jwt({"preferred_username": "me@outlook.com"}),
                    }
                )
            return FakeResponse({"email": "fallback@gmail.com"})

        with mock.patch.dict(
            os.environ,
            {"MICROSOFT_CLIENT_ID": "mid", "MICROSOFT_CLIENT_SECRET": "msec"},
            clear=True,
        ), mock.patch.object(providers, "urlopen", side_effect=router):
            ms_account = providers.exchange("outlook", REDIRECT_URI, "code-ms", VERIFIER)
            providers._get_access_token(ms_account, force=True)
        self.assertEqual(ms_account["email"], "me@outlook.com")
        self.assertEqual(len(calls), 2)
        for request, grant in zip(calls, ("authorization_code", "refresh_token")):
            self.assertEqual(request.full_url, providers.MICROSOFT_TOKEN_URL)
            form = parse_qs(request.data.decode())
            self.assertEqual(form["grant_type"], [grant])
            self.assertEqual(form["client_id"], ["mid"])
            self.assertEqual(form["client_secret"], ["msec"])

        calls.clear()

        def google_router(req, timeout=None):
            calls.append(req)
            if req.full_url == providers.GOOGLE_TOKEN_URL:
                return FakeResponse(
                    {
                        "access_token": "at-2",
                        "refresh_token": "rt-2",
                        "expires_in": 3600,
                    }
                )
            return FakeResponse({"email": "fallback@gmail.com"})

        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ), mock.patch.object(providers, "urlopen", side_effect=google_router):
            account = providers.exchange("gmail", REDIRECT_URI, "code-g", VERIFIER)
        self.assertEqual(account["email"], "fallback@gmail.com")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1].full_url, providers.USERINFO_URLS["gmail"])
        self.assertEqual(calls[1].get_header("Authorization"), "Bearer at-2")

    def test_exchange_error_is_sanitized(self):
        url = providers.GOOGLE_TOKEN_URL

        def failing(req, timeout=None):
            raise HTTPError(url, 400, "Bad Request", None, io.BytesIO(b"secret-body"))

        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ), mock.patch.object(providers, "urlopen", side_effect=failing):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.exchange("gmail", REDIRECT_URI, "auth-code", VERIFIER)
        message = str(ctx.exception)
        self.assertTrue(message)
        for secret in ("gsec", "auth-code", VERIFIER, "secret-body"):
            self.assertNotIn(secret, message)

    # -- Gmail API -----------------------------------------------------------

    def test_gmail_fetch_parses_mime_chinese_and_cleans_html(self):
        chinese_subject = "=?UTF-8?B?" + base64.b64encode("中文主题".encode("utf-8")).decode("ascii") + "?="
        chinese_from = "=?UTF-8?B?" + base64.b64encode("王小明".encode("utf-8")).decode("ascii") + "?= <wang@example.com>"
        msg1 = {
            "id": "g1",
            "labelIds": ["INBOX", "UNREAD"],
            "payload": {
                "mimeType": "multipart/mixed",
                "headers": [
                    {"name": "Subject", "value": chinese_subject},
                    {"name": "From", "value": chinese_from},
                    {"name": "To", "value": "a@example.com, b@example.com"},
                    {"name": "Date", "value": "Wed, 17 Dec 2026 10:00:00 +0800"},
                ],
                "parts": [
                    {
                        "mimeType": "multipart/alternative",
                        "parts": [
                            {
                                "mimeType": "text/plain",
                                "body": {"data": _b64u("Gmail 纯文本正文".encode("utf-8"))},
                            },
                            {
                                "mimeType": "text/html",
                                "body": {"data": _b64u("<p>HTML 不应出现</p>".encode("utf-8"))},
                            },
                        ],
                    },
                    {
                        "mimeType": "text/plain",
                        "filename": "note.txt",
                        "body": {"attachmentId": "att-1", "data": _b64u("附件文本".encode("utf-8"))},
                    },
                    {
                        "mimeType": "application/pdf",
                        "filename": "doc.pdf",
                        "body": {"attachmentId": "att-2"},
                    },
                ],
            },
        }
        msg2 = {
            "id": "g2",
            "labelIds": ["INBOX"],
            "payload": {
                "mimeType": "text/html",
                "headers": [
                    {"name": "Subject", "value": "第二封"},
                    {"name": "From", "value": "李四 <li@example.com>"},
                    {"name": "To", "value": "bob@example.com"},
                    {"name": "Date", "value": "Thu, 18 Dec 2026 08:00:00 +0000"},
                ],
                "body": {
                    "data": _b64u(
                        "<div>第二封正文</div><script>bad()</script><img src='http://tracker/p.png'>".encode("utf-8")
                    )
                },
            },
        }
        calls = []

        def router(req, timeout=None):
            calls.append(req)
            url = req.full_url
            if "/messages?" in url:
                return FakeResponse({"messages": [{"id": "g1"}, {"id": "g2"}]})
            if "/messages/g1?" in url:
                return FakeResponse(msg1)
            if "/messages/g2?" in url:
                return FakeResponse(msg2)
            raise AssertionError(url)

        account = self._gmail_account()
        with mock.patch.object(providers, "urlopen", side_effect=router):
            messages = providers.fetch_inbox(account, limit=30)
        self.assertEqual(len(calls), 3)
        list_query = parse_qs(urlsplit(calls[0].full_url).query)
        self.assertEqual(list_query["labelIds"], ["INBOX"])
        self.assertEqual(list_query["maxResults"], ["30"])
        for req in calls:
            self.assertEqual(req.get_header("Authorization"), "Bearer tok-g")
        self.assertEqual([m["id"] for m in messages], ["g2", "g1"])
        m2, m1 = messages
        self.assertEqual(m1["accountId"], "acct-g")
        self.assertEqual(m1["subject"], "中文主题")
        self.assertEqual(m1["fromName"], "王小明")
        self.assertEqual(m1["fromEmail"], "wang@example.com")
        self.assertIn("a@example.com", m1["to"])
        self.assertIn("b@example.com", m1["to"])
        self.assertEqual(m1["body"], "Gmail 纯文本正文")
        self.assertNotIn("附件文本", m1["body"])
        self.assertNotIn("HTML 不应出现", m1["body"])
        self.assertEqual(m1["date"], "2026-12-17T02:00:00+00:00")
        self.assertTrue(m1["unread"])
        self.assertFalse(m1["starred"])
        self.assertEqual(m1["folder"], "inbox")
        self.assertEqual(m2["fromName"], "李四")
        self.assertIn("第二封正文", m2["body"])
        self.assertNotIn("bad()", m2["body"])
        self.assertNotIn("tracker", m2["body"])
        self.assertNotIn("<div", m2["body"])
        self.assertFalse(m2["unread"])
        self.assertEqual(m2["folder"], "inbox")
        for message in messages:
            for key in ("id", "accountId", "fromName", "fromEmail", "to", "subject", "body", "date", "folder"):
                self.assertIsInstance(message[key], str)
            self.assertIsInstance(message["unread"], bool)
            self.assertIsInstance(message["starred"], bool)

    def test_gmail_refresh_expired_token_before_request(self):
        calls = []

        def router(req, timeout=None):
            calls.append(req)
            if req.full_url == providers.GOOGLE_TOKEN_URL:
                return FakeResponse({"access_token": "fresh", "expires_in": 3600})
            return FakeResponse({"messages": []})

        account = self._gmail_account(token="old", expires_in=-100)
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ), mock.patch.object(providers, "urlopen", side_effect=router):
            result = providers.fetch_inbox(account)
        self.assertEqual(result, [])
        self.assertEqual(account["access_token"], "fresh")
        self.assertGreater(account["expires_at"], time.time())
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].full_url, providers.GOOGLE_TOKEN_URL)
        form = parse_qs(calls[0].data.decode("utf-8"))
        self.assertEqual(form["grant_type"], ["refresh_token"])
        self.assertEqual(form["refresh_token"], ["rt-g"])
        self.assertEqual(form["client_id"], ["gid"])
        self.assertEqual(form["client_secret"], ["gsec"])
        self.assertEqual(calls[1].get_header("Authorization"), "Bearer fresh")

    def test_gmail_401_forces_refresh_and_retries(self):
        calls = []
        gmail_calls = []

        def router(req, timeout=None):
            calls.append(req.full_url)
            if req.full_url == providers.GOOGLE_TOKEN_URL:
                return FakeResponse({"access_token": "new", "expires_in": 3600})
            gmail_calls.append(req)
            if len(gmail_calls) == 1:
                raise HTTPError(req.full_url, 401, "Unauthorized", None, io.BytesIO(b""))
            self.assertEqual(req.get_header("Authorization"), "Bearer new")
            return FakeResponse({"messages": []})

        account = self._gmail_account(token="old")
        with mock.patch.dict(
            os.environ,
            {"GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "gsec"},
            clear=True,
        ), mock.patch.object(providers, "urlopen", side_effect=router):
            result = providers.fetch_inbox(account)
        self.assertEqual(result, [])
        self.assertEqual(account["access_token"], "new")
        self.assertEqual(len(gmail_calls), 2)
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[0].startswith(providers.GMAIL_API_BASE))
        self.assertEqual(calls[1], providers.GOOGLE_TOKEN_URL)
        self.assertTrue(calls[2].startswith(providers.GMAIL_API_BASE))

    def test_gmail_send_raw_message_and_error_sanitized(self):
        calls = []

        def router(req, timeout=None):
            calls.append(req)
            return FakeResponse({"id": "sent-1", "labelIds": ["SENT"]})

        account = self._gmail_account()
        with mock.patch.object(providers, "urlopen", side_effect=router):
            result = providers.send_mail(account, "to@example.com", "中文主题", "你好\n第二行")
        self.assertIsNone(result)
        self.assertEqual(len(calls), 1)
        req = calls[0]
        self.assertEqual(req.full_url, providers.GMAIL_API_BASE + "/messages/send")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Authorization"), "Bearer tok-g")
        payload = json.loads(req.data.decode("utf-8"))
        raw = base64.urlsafe_b64decode(payload["raw"] + "=" * (-len(payload["raw"]) % 4))
        parsed = BytesParser(policy=policy.default).parsebytes(raw)
        self.assertEqual(str(parsed["Subject"]), "中文主题")
        self.assertEqual(str(parsed["From"]), "me@gmail.com")
        self.assertEqual(providers._parse_to_value(str(parsed["To"])), "to@example.com")
        content = parsed.get_content()
        self.assertIn("你好", content)
        self.assertIn("第二行", content)

        def failing(req, timeout=None):
            raise HTTPError(req.full_url, 500, "Server Error", None, io.BytesIO(b""))

        account2 = self._gmail_account(token="tok-secret")
        with mock.patch.object(providers, "urlopen", side_effect=failing):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.send_mail(account2, "to@example.com", "主题", "正文")
        self.assertNotIn("tok-secret", str(ctx.exception))

    def test_gmail_cache_uses_minimal_labels_and_reuses_same_account_body(self):
        msg1 = _gmail_message(
            "g1",
            subject="第一封",
            body="第一封正文",
            labels=("INBOX", "UNREAD"),
            date_header="Thu, 18 Dec 2026 08:00:00 +0000",
        )
        msg2 = _gmail_message(
            "g2",
            subject="第二封",
            body="第二封正文",
            labels=("INBOX",),
            date_header="Wed, 17 Dec 2026 10:00:00 +0800",
        )
        account = self._gmail_account()

        def first_router(req, timeout=None):
            url = req.full_url
            if "/messages?" in url:
                return FakeResponse({"messages": [{"id": "g1"}, {"id": "g2"}]})
            if url.endswith("/messages/g1?format=full"):
                return FakeResponse(msg1)
            if url.endswith("/messages/g2?format=full"):
                return FakeResponse(msg2)
            raise AssertionError(url)

        with mock.patch.object(providers, "urlopen", side_effect=first_router):
            cached = providers.fetch_inbox(account, limit=30)
        self.assertEqual([m["id"] for m in cached], ["g1", "g2"])

        second_calls = []

        def second_router(req, timeout=None):
            second_calls.append(req.full_url)
            url = req.full_url
            if "/messages?" in url:
                return FakeResponse({"messages": [{"id": "g1"}, {"id": "g2"}]})
            if url.endswith("/messages/g1?format=minimal"):
                return FakeResponse({"id": "g1", "labelIds": ["INBOX", "STARRED"]})
            if url.endswith("/messages/g2?format=minimal"):
                return FakeResponse({"id": "g2", "labelIds": ["INBOX", "UNREAD"]})
            raise AssertionError(url)

        with mock.patch.object(providers, "urlopen", side_effect=second_router):
            refreshed = providers.fetch_inbox(account, limit=30, cached=cached)
        self.assertEqual(len(second_calls), 3)
        self.assertTrue(second_calls[1].endswith("/messages/g1?format=minimal"))
        self.assertTrue(second_calls[2].endswith("/messages/g2?format=minimal"))
        self.assertEqual([m["id"] for m in refreshed], ["g1", "g2"])
        g1, g2 = refreshed
        self.assertEqual(g1["body"], "第一封正文")
        self.assertEqual(g1["subject"], "第一封")
        self.assertEqual(g1["accountId"], "acct-g")
        self.assertFalse(g1["unread"])
        self.assertTrue(g1["starred"])
        self.assertEqual(g2["body"], "第二封正文")
        self.assertTrue(g2["unread"])
        self.assertFalse(g2["starred"])

    def test_cache_rejects_other_account_and_mismatched_remote_id(self):
        account = self._gmail_account()
        cached = [
            {
                "id": "g1",
                "accountId": "acct-g",
                "fromName": "旧",
                "fromEmail": "old@example.com",
                "to": "me@gmail.com",
                "date": "2026-12-17T02:00:00+00:00",
                "body": "旧正文",
                "subject": "旧主题",
                "unread": True,
                "starred": False,
                "folder": "inbox",
            }
        ]
        fresh = _gmail_message(
            "g1",
            subject="新主题",
            body="新正文",
            labels=("INBOX",),
            date_header="Wed, 17 Dec 2026 10:00:00 +0800",
        )
        for variant in (
            [dict(cached[0], accountId="someone-else")],
            [dict(cached[0], id="other-id")],
            [dict(cached[0], extraField=True)],
        ):
            calls = []

            def router(req, timeout=None, calls=calls):
                calls.append(req.full_url)
                if "/messages?" in req.full_url:
                    return FakeResponse({"messages": [{"id": "g1"}]})
                if req.full_url.endswith("/messages/g1?format=full"):
                    return FakeResponse(fresh)
                raise AssertionError(req.full_url)

            with mock.patch.object(providers, "urlopen", side_effect=router):
                messages = providers.fetch_inbox(account, limit=30, cached=variant)
            self.assertEqual(len(calls), 2)
            self.assertEqual(messages[0]["body"], "新正文")
            self.assertEqual(messages[0]["subject"], "新主题")
            self.assertFalse(messages[0]["unread"])
            self.assertFalse(messages[0]["starred"])

    def test_gmail_incomplete_responses_fail_instead_of_empty(self):
        account = self._gmail_account()

        def missing_list(req, timeout=None):
            return FakeResponse({})

        with mock.patch.object(providers, "urlopen", side_effect=missing_list):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account)

        def malformed_list(req, timeout=None):
            if "/messages?" in req.full_url:
                return FakeResponse({"messages": [{"noId": "x"}]})
            raise AssertionError(req.full_url)

        with mock.patch.object(providers, "urlopen", side_effect=malformed_list):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account)

        def incomplete_message(req, timeout=None):
            url = req.full_url
            if "/messages?" in url:
                return FakeResponse({"messages": [{"id": "g1"}]})
            if url.endswith("/messages/g1?format=full"):
                return FakeResponse({"id": "g1", "labelIds": ["INBOX"]})
            raise AssertionError(url)

        with mock.patch.object(providers, "urlopen", side_effect=incomplete_message):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account)

        cached = [
            {
                "id": "g1",
                "accountId": "acct-g",
                "fromName": "缓存",
                "fromEmail": "cache@example.com",
                "to": "me@gmail.com",
                "date": "2026-12-17T02:00:00+00:00",
                "body": "缓存正文",
                "subject": "缓存主题",
                "unread": True,
                "starred": False,
                "folder": "inbox",
            }
        ]

        def missing_labels(req, timeout=None):
            url = req.full_url
            if "/messages?" in url:
                return FakeResponse({"messages": [{"id": "g1"}]})
            if url.endswith("/messages/g1?format=minimal"):
                return FakeResponse({"id": "g1"})
            raise AssertionError(url)

        with mock.patch.object(providers, "urlopen", side_effect=missing_labels):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=30, cached=cached)

        def network_failure(req, timeout=None):
            raise OSError("socket secret")

        with mock.patch.object(providers, "urlopen", side_effect=network_failure):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.fetch_inbox(account, limit=30, cached=cached)
        self.assertNotIn("socket secret", str(ctx.exception))

    # -- Microsoft Graph -----------------------------------------------------

    def test_graph_fetch_and_send(self):
        calls = []

        graph_messages = {
            "value": [
                {
                    "id": "gm1",
                    "subject": "Graph 主题",
                    "from": {"emailAddress": {"name": "李四", "address": "li@example.com"}},
                    "toRecipients": [
                        {"emailAddress": {"name": "甲", "address": "a@example.com"}},
                        {"emailAddress": {"address": "b@example.com"}},
                    ],
                    "receivedDateTime": "2026-12-18T08:00:00Z",
                    "body": {
                        "contentType": "html",
                        "content": "<div>第一段</div><script>bad()</script><p>第二段</p><img src='x'>",
                    },
                    "isRead": False,
                    "flag": {"flagStatus": "flagged"},
                },
                {
                    "id": "gm2",
                    "subject": "纯文本",
                    "from": {"emailAddress": {"name": "", "address": "z@example.com"}},
                    "toRecipients": [{"emailAddress": {"address": "c@example.com"}}],
                    "receivedDateTime": "2026-12-17T08:00:00Z",
                    "body": {"contentType": "text", "content": "纯文本内容"},
                    "isRead": True,
                    "flag": {"flagStatus": "notFlagged"},
                },
            ]
        }

        def fetch_router(req, timeout=None):
            calls.append(req)
            return FakeResponse(graph_messages)

        account = self._outlook_account()
        with mock.patch.object(providers, "urlopen", side_effect=fetch_router):
            messages = providers.fetch_inbox(account, limit=30)
        self.assertEqual(len(calls), 1)
        req = calls[0]
        parsed = urlsplit(req.full_url)
        self.assertEqual(parsed.netloc, "graph.microsoft.com")
        self.assertEqual(parsed.path, "/v1.0/me/mailFolders/inbox/messages")
        query = parse_qs(parsed.query)
        self.assertEqual(query["$top"], ["30"])
        self.assertEqual(query["$orderby"], ["receivedDateTime desc"])
        self.assertIn("body", query["$select"][0])
        self.assertIn("toRecipients", query["$select"][0])
        self.assertEqual(req.get_header("Prefer"), 'outlook.body-content-type="html"')
        self.assertEqual(req.get_header("Authorization"), "Bearer tok-o")
        self.assertEqual([m["id"] for m in messages], ["gm1", "gm2"])
        m1, m2 = messages
        self.assertEqual(m1["accountId"], "acct-o")
        self.assertEqual(m1["fromName"], "李四")
        self.assertEqual(m1["fromEmail"], "li@example.com")
        self.assertIn("a@example.com", m1["to"])
        self.assertIn("b@example.com", m1["to"])
        self.assertIn("第一段", m1["body"])
        self.assertIn("第二段", m1["body"])
        self.assertNotIn("bad()", m1["body"])
        self.assertNotIn("<div", m1["body"])
        self.assertEqual(m1["date"], "2026-12-18T08:00:00+00:00")
        self.assertTrue(m1["unread"])
        self.assertTrue(m1["starred"])
        self.assertEqual(m1["folder"], "inbox")
        self.assertEqual(m2["body"], "纯文本内容")
        self.assertEqual(m2["date"], "2026-12-17T08:00:00+00:00")
        self.assertFalse(m2["unread"])
        self.assertFalse(m2["starred"])

        calls.clear()

        def send_router(req, timeout=None):
            calls.append(req)
            return FakeResponse(b"")

        with mock.patch.object(providers, "urlopen", side_effect=send_router):
            result = providers.send_mail(
                self._outlook_account(), "张三 <zhang@example.com>", "发送主题", "正文第一行\n第二行"
            )
        self.assertIsNone(result)
        self.assertEqual(len(calls), 1)
        req = calls[0]
        self.assertEqual(req.full_url, "https://graph.microsoft.com/v1.0/me/sendMail")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Authorization"), "Bearer tok-o")
        payload = json.loads(req.data.decode("utf-8"))
        message = payload["message"]
        self.assertEqual(message["subject"], "发送主题")
        self.assertEqual(message["body"]["contentType"], "Text")
        self.assertEqual(message["body"]["content"], "正文第一行\n第二行")
        self.assertEqual(
            message["toRecipients"][0]["emailAddress"],
            {"address": "zhang@example.com", "name": "张三"},
        )
        self.assertTrue(payload["saveToSentItems"])

    def test_html_layout_is_safe_readable_and_cacheable(self):
        url = "https://shop.example/go?t=" + "x" * 900
        html = (
            '<head><title>hidden</title></head><div style="display: none!important">hidden</div>'
            '<table><tr><td><h1>今日推荐</h1><p>查看 <strong>特价</strong> 商品</p>'
            '<a href="' + url + '"><img src="https://tracker.example/1" alt="打开商店"></a>'
            '<br><a href="' + url + '">打开商店</a></td></tr></table>'
            '<img width="1" height="1" alt="hidden" src="https://tracker.example/pixel">'
            '<ul><li>第一项</li></ul><blockquote><p>引用</p></blockquote>'
            '<script>hidden</script><a href="javascript:alert(1)">普通文字</a>'
            '<a href="https://name:pw@example.org/">危险</a><pre>  code  1</pre>')
        record, _ = providers._parse_graph_message({
            "id": "g", "body": {"contentType": "HTML", "content": html},
            "toRecipients": [{"emailAddress": {"name": "A@EXAMPLE.ORG", "address": "a@example.org"}}],
        }, "account")
        self.assertEqual(record["to"], "a@example.org")
        self.assertEqual(record["body"].count("打开商店"), 1)
        self.assertIn("查看 特价 商品", record["body"])
        self.assertNotIn("https://", record["body"])
        self.assertNotRegex(json.dumps(record), "hidden|javascript|tracker|name:pw")
        blocks = record["bodyBlocks"]
        self.assertTrue({"heading", "item", "quote", "pre"} <= {b["kind"] for b in blocks})
        self.assertEqual([r["href"] for b in blocks for r in b["runs"] if "href" in r], [url])
        self.assertEqual(providers._reuse_cached_record(record, False, True)["bodyBlocks"], blocks)
        self.assertTrue(providers._valid_cached_record(record, "account"))
        broken = dict(record, bodyBlocks=[{"kind": "script", "runs": []}])
        self.assertFalse(providers._valid_cached_record(broken, "account"))
        self.assertNotIn("bodyBlocks", providers._parse_graph_message({
            "id": "plain", "body": {"contentType": "text", "content": "<p>literal</p>"}}, "account")[0])
        self.assertLessEqual(len(providers._parse_graph_message({
            "id": "big", "body": {"contentType": "html", "content": "<p>" + "x"*120000}}, "account")[0]["body"]),
            providers.MAX_BODY_CHARS)

    def test_graph_and_gmail_continue_only_on_provider_endpoints(self):
        url = providers.GRAPH_BASE + "/me/mailFolders/inbox/messages?$skip=30&$top=30"
        with mock.patch.object(providers, "_api", side_effect=[
            {"value": [{"id": "a"}], "@odata.nextLink": url}, {"value": [{"id": "b"}]},
        ]) as call:
            first = providers.fetch_inbox(self._outlook_account())
            page = providers.fetch_inbox(self._outlook_account(), cursor=first.cursor)
            self.assertEqual(call.call_args.args[2], url)
            self.assertEqual(page[0]["id"], "b")
            self.assertFalse(page.cursor)
        for bad in ("https://graph.microsoft.com.evil.org/v1.0/me", "file:///tmp/a",
                    "https://graph.microsoft.com@evil.org/v1.0/me"):
            with mock.patch.object(providers, "_api") as call:
                with self.assertRaises(providers.ProviderError):
                    providers.fetch_inbox(self._outlook_account(), cursor=bad)
                call.assert_not_called()
        with mock.patch.object(providers, "_api", side_effect=[
            {"messages": [{"id": "a"}], "nextPageToken": "a+/="}, _gmail_message("a"),
            {"messages": [{"id": "b"}]}, _gmail_message("b"),
        ]) as call:
            first = providers.fetch_inbox(self._gmail_account())
            page = providers.fetch_inbox(self._gmail_account(), cursor=first.cursor)
            self.assertEqual(parse_qs(urlsplit(call.call_args_list[2].args[2]).query)["pageToken"], ["a+/="])
            self.assertFalse(page.cursor)
            self.assertEqual(page[0]["id"], "b")

    def test_graph_numeric_offset_does_not_skip_after_deletion_and_preserves_ties(self):
        endpoint = providers.GRAPH_BASE + "/me/mailFolders/inbox/messages?"
        def entry(n):
            return {"id": str(n), "receivedDateTime": f"2026-12-18T08:00:{n:02d}Z"}
        with mock.patch.object(providers, "_api", side_effect=[
            {"value": [entry(4), entry(3)], "@odata.nextLink": endpoint + "$skip=2"},
            {"value": [entry(3), dict(entry(3), id="tied")], "@odata.nextLink": endpoint + "$skip=2&tie=1"},
            {"value": [entry(2), entry(1)]}
        ]) as call:
            first = providers.fetch_inbox(self._outlook_account(), limit=2)
            tied = providers.fetch_inbox(self._outlook_account(), limit=2, cursor=first.cursor)
            query = parse_qs(urlsplit(call.call_args.args[2]).query)
            self.assertEqual(query["$filter"], ["receivedDateTime le 2026-12-18T08:00:03Z"])
            self.assertNotIn("$skip", query)
            last = providers.fetch_inbox(self._outlook_account(), limit=2, cursor=tied.cursor)
            self.assertEqual(call.call_args.args[2], endpoint + "$skip=2&tie=1")
            self.assertEqual([m["id"] for m in last], ["2", "1"])

    def test_graph_large_html_response_reduces_page_size_then_uses_single_preview(self):
        error = providers._OversizedMessage("too large")
        with mock.patch.object(providers, "_api", side_effect=[error, error, {
                "value": [{"id": "large", "bodyPreview": "可读预览"}]}]) as call:
            page = providers.fetch_inbox(self._outlook_account(), limit=2)
            queries = [parse_qs(urlsplit(c.args[2]).query) for c in call.call_args_list]
            self.assertEqual([q["$top"][0] for q in queries], ["2", "1", "1"])
            self.assertNotIn("body", queries[-1]["$select"][0].split(","))
            self.assertEqual(page[0]["body"], "可读预览")

    def test_imap_history_precedes_uid_even_when_new_mail_arrives(self):
        imap = FakeIMAP()
        imap.uidvalidity = b"55"
        imap.search_data = b"7 42 100 105"
        imap.messages = {str(i): (_raw_mail(body="body"), "") for i in (7, 42, 100, 105)}
        account = dict(id="a", provider="qq", email="a@qq.com", password="fake")
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=imap):
            head = providers.fetch_inbox(account, limit=2)
            imap.search_data += b" 106"
            tail = providers.fetch_inbox(account, limit=2, cursor=head.cursor)
            self.assertEqual({m["id"] for m in tail}, {"55:7", "55:42"})
            self.assertFalse(tail.cursor)
            imap.uidvalidity = b"56"
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=2, cursor=head.cursor)

    def test_graph_ignores_cached_and_rejects_incomplete_response(self):
        account = self._outlook_account()
        graph_messages = {
            "value": [
                {
                    "id": "gm-cache",
                    "subject": "远端主题",
                    "from": {"emailAddress": {"name": "李四", "address": "li@example.com"}},
                    "toRecipients": [{"emailAddress": {"address": "me@outlook.com"}}],
                    "receivedDateTime": "2026-12-18T08:00:00Z",
                    "body": {"contentType": "text", "content": "远端正文"},
                    "isRead": False,
                    "flag": {"flagStatus": "flagged"},
                }
            ]
        }
        cached = [
            {
                "id": "gm-cache",
                "accountId": "acct-o",
                "fromName": "缓存",
                "fromEmail": "old@example.com",
                "to": "me@outlook.com",
                "date": "2026-12-17T02:00:00+00:00",
                "body": "缓存正文",
                "subject": "缓存主题",
                "unread": False,
                "starred": False,
                "folder": "inbox",
            }
        ]
        calls = []

        def router(req, timeout=None):
            calls.append(req)
            return FakeResponse(graph_messages)

        with mock.patch.object(providers, "urlopen", side_effect=router):
            messages = providers.fetch_inbox(account, limit=30, cached=cached)
        self.assertEqual(len(calls), 1)
        query = parse_qs(urlsplit(calls[0].full_url).query)
        self.assertIn("body", query["$select"][0])
        self.assertEqual(messages[0]["id"], "gm-cache")
        self.assertEqual(messages[0]["body"], "远端正文")
        self.assertEqual(messages[0]["subject"], "远端主题")
        self.assertTrue(messages[0]["unread"])
        self.assertTrue(messages[0]["starred"])

        def incomplete(req, timeout=None):
            return FakeResponse({})

        with mock.patch.object(providers, "urlopen", side_effect=incomplete):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=30, cached=cached)

        def malformed_item(req, timeout=None):
            return FakeResponse({"value": [{"subject": "缺少 id"}]})

        with mock.patch.object(providers, "urlopen", side_effect=malformed_item):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=30)

    # -- 密码 / 授权码接入 ---------------------------------------------------

    def test_connect_password_fixed_servers_and_tls(self):
        def patches():
            return (
                mock.patch.object(providers.imaplib, "IMAP4_SSL", FakeIMAP),
                mock.patch.object(providers.smtplib, "SMTP_SSL", FakeSMTPSSL),
                mock.patch.object(providers.smtplib, "SMTP", FakeSMTPPlain),
            )

        p1, p2, p3 = patches()
        with p1, p2, p3:
            account = providers.connect_password("qq", " user@qq.com ", "auth-code")
            self.assertEqual(
                account, {"provider": "qq", "email": "user@qq.com", "password": "auth-code"}
            )
            imap = FakeIMAP.instances[0]
            self.assertEqual((imap.host, imap.port), ("imap.qq.com", 993))
            self.assertIsNotNone(imap.ssl_context)
            self.assertEqual(imap.timeout, providers.IMAP_TIMEOUT)
            self.assertTrue(imap.logged_out)
            self.assertEqual(FakeSMTPSSL.instances, [])
            self.assertEqual(FakeSMTPPlain.instances, [])
            providers.send_mail(account, "to@example.com", "主题", "正文")
        smtp_ssl = FakeSMTPSSL.instances[0]
        self.assertEqual((smtp_ssl.host, smtp_ssl.port), ("smtp.qq.com", 465))
        self.assertIsNotNone(smtp_ssl.context)
        self.assertEqual(smtp_ssl.timeout, providers.SMTP_TIMEOUT)
        self.assertEqual(FakeSMTPPlain.instances, [])
        self.assertEqual(smtp_ssl.events[-1][0], "quit")

        self.setUp()
        p1, p2, p3 = patches()
        with p1, p2, p3:
            account = providers.connect_password("163", "u@163.com", "code-163")
            imap = FakeIMAP.instances[0]
            self.assertEqual((imap.host, imap.port), ("imap.163.com", 993))
            self.assertTrue(
                any(cmd[0] == "XATOM" and cmd[1] == "ID" for cmd in imap.commands)
            )
            self.assertEqual(FakeSMTPSSL.instances, [])
            providers.send_mail(account, "to@example.com", "主题", "正文")
        smtp_ssl = FakeSMTPSSL.instances[0]
        self.assertEqual((smtp_ssl.host, smtp_ssl.port), ("smtp.163.com", 465))
        self.assertIsNotNone(smtp_ssl.context)
        self.assertEqual(smtp_ssl.timeout, providers.SMTP_TIMEOUT)

        self.setUp()
        p1, p2, p3 = patches()
        with p1, p2, p3:
            account = providers.connect_password("icloud", "u@icloud.com", "abcd-efgh-ijkl-mnop")
            imap = FakeIMAP.instances[0]
            self.assertEqual((imap.host, imap.port), ("imap.mail.me.com", 993))
            self.assertEqual(FakeSMTPPlain.instances, [])
            self.assertEqual(FakeSMTPSSL.instances, [])
            providers.send_mail(account, "to@example.com", "主题", "正文")
        smtp = FakeSMTPPlain.instances[0]
        self.assertEqual((smtp.host, smtp.port), ("smtp.mail.me.com", 587))
        self.assertEqual(FakeSMTPSSL.instances, [])
        names = [event[0] for event in smtp.events]
        self.assertEqual(names[:3], ["ehlo", "starttls", "ehlo"])
        self.assertLess(names.index("starttls"), names.index("login"))
        self.assertIsNotNone(smtp.events[names.index("starttls")][1])

    def test_gb2312_label_with_gbk_extension_characters(self):
        text = "來信與回覆"
        self.assertEqual(providers._decode_bytes(text.encode("gbk"), "gb2312"), text)

    def test_gmail_app_password_uses_only_preset_tls_servers(self):
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", FakeIMAP), mock.patch.object(
            providers.smtplib, "SMTP_SSL", FakeSMTPSSL
        ), mock.patch.object(providers, "urlopen", side_effect=AssertionError("unexpected OAuth")):
            account = providers.connect_password("gmail", "me@gmail.com", "abcd efgh ijkl mnop")
            account["id"] = "personal"
            self.assertEqual(account["password"], "abcdefghijklmnop")
            self.assertEqual(providers.fetch_inbox(account), [])
            providers.send_mail(account, "to@example.com", "hello", "world")
        self.assertEqual(FakeIMAP.instances[-1].host, "imap.gmail.com")
        self.assertEqual(FakeSMTPSSL.instances[-1].host, "smtp.gmail.com")
        self.assertEqual(len(FakeSMTPSSL.instances[-1].sent), 1)

    def test_connect_password_rejects_bad_input_and_sanitizes_errors(self):
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", FakeIMAP), mock.patch.object(
            providers.smtplib, "SMTP_SSL", FakeSMTPSSL
        ), mock.patch.object(providers.smtplib, "SMTP", FakeSMTPPlain):
            with self.assertRaises(providers.ProviderError):
                providers.connect_password("gmail", "u@gmail.com", "x")
            with self.assertRaises(providers.ProviderError):
                providers.connect_password("yahoo", "u@yahoo.com", "x")
            with self.assertRaises(providers.ProviderError):
                providers.connect_password("qq", "bad-email", "x")
            with self.assertRaises(providers.ProviderError):
                providers.connect_password("qq", "u@qq.com", "")
            with self.assertRaises(providers.ProviderError):
                providers.connect_password("qq", "u@qq.com", "line\r\nbreak")
            self.assertEqual(FakeIMAP.instances, [])
            self.assertEqual(FakeSMTPSSL.instances, [])

            with mock.patch.object(FakeIMAP, "fail_login", True):
                with self.assertRaises(providers.ProviderError) as ctx:
                    providers.connect_password("qq", "u@qq.com", "secret-auth-code")
            message = str(ctx.exception)
            self.assertTrue(message)
            self.assertNotIn("secret-auth-code", message)
            self.assertNotIn("u@qq.com", message)
            self.assertEqual(FakeSMTPSSL.instances, [])
            self.assertTrue(FakeIMAP.instances[0].logged_out)

            FakeIMAP.instances = []
            with mock.patch.object(FakeSMTPSSL, "fail_login", True):
                account = providers.connect_password("qq", "u@qq.com", "secret-auth-code")
            self.assertEqual(account["provider"], "qq")
            self.assertEqual(FakeSMTPSSL.instances, [])
            self.assertTrue(FakeIMAP.instances[0].logged_out)
            with mock.patch.object(FakeSMTPSSL, "fail_login", True):
                with self.assertRaises(providers.ProviderError) as ctx:
                    providers.send_mail(account, "to@example.com", "主题", "正文")
            message = str(ctx.exception)
            self.assertTrue(message)
            self.assertNotIn("secret-auth-code", message)
            self.assertNotIn("u@qq.com", message)
            self.assertEqual(FakeSMTPSSL.instances[0].events[-1][0], "quit")

    # -- IMAP 读取 -----------------------------------------------------------

    def test_imap_fetch_mime_parsing_readonly_and_single_connection(self):
        raw_old = _raw_mail(
            subject="中文标题：周末计划",
            from_header="王小明 <wang@example.com>",
            to_header="Alice <alice@example.com>, 张三 <zhang@example.com>, bob@example.com",
            date_header="Wed, 17 Dec 2026 10:00:00 +0800",
            body="正文内容：纯文本优先",
            html="<p>HTML 版本不应出现</p>",
            attachments=True,
        )
        raw_new = _raw_mail(
            subject="纯 HTML 邮件",
            from_header="李四 <li@example.com>",
            to_header="bob@example.com",
            date_header="Thu, 18 Dec 2026 08:00:00 +0000",
            html=(
                "<html><head><style>p{color:red}</style>"
                "<script>alert('x')</script></head><body>"
                "<p>你好 &amp; 世界</p>"
                "<img src='http://tracker.example/px.png'>"
                "<p>第二段</p></body></html>"
            ),
        )
        self.assertIn(b"=?utf-8?", raw_old.lower())

        imap = FakeIMAP()
        imap.search_data = b"101 102"
        imap.messages = {
            "101": (raw_old, "\\Seen \\Flagged"),
            "102": (raw_new, ""),
        }
        account = {
            "id": "acct-1",
            "provider": "qq",
            "email": "u@qq.com",
            "password": "auth-code",
        }
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=imap) as factory:
            messages = providers.fetch_inbox(account, limit=30)
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(len(FakeIMAP.instances), 1)
        self.assertIn(("EXAMINE", "INBOX", True), imap.commands)
        for command in imap.commands:
            self.assertNotIn("STORE", repr(command).upper())
        self.assertTrue(imap.logged_out)
        self.assertTrue(imap.fetch_specs)
        for spec in imap.fetch_specs:
            self.assertIn("BODY.PEEK[]<0.%d>" % providers.MAX_FETCH_BYTES, spec)
            self.assertNotIn("BODY[]", spec)
        fetched_uids = {
            args[0]
            for cmd in imap.commands
            if cmd[:2] == ("UID", "FETCH")
            for args in [cmd[2:]]
        }
        self.assertEqual(fetched_uids, {b"101", b"102"})

        self.assertEqual([m["id"] for m in messages], ["102", "101"])
        new, old = messages
        self.assertEqual(old["accountId"], "acct-1")
        self.assertEqual(old["subject"], "中文标题：周末计划")
        self.assertEqual(old["fromName"], "王小明")
        self.assertEqual(old["fromEmail"], "wang@example.com")
        self.assertIn("alice@example.com", old["to"])
        self.assertIn("zhang@example.com", old["to"])
        self.assertIn("bob@example.com", old["to"])
        self.assertEqual(old["body"], "正文内容：纯文本优先")
        self.assertNotIn("HTML 版本不应出现", old["body"])
        self.assertNotIn("机密附件内容", old["body"])
        self.assertNotIn("BINARY-ATTACHMENT-DATA", old["body"])
        self.assertFalse(old["unread"])
        self.assertTrue(old["starred"])
        self.assertEqual(old["date"], "2026-12-17T02:00:00+00:00")
        self.assertEqual(old["folder"], "inbox")
        self.assertEqual(new["subject"], "纯 HTML 邮件")
        self.assertEqual(new["fromName"], "李四")
        self.assertIn("你好 & 世界", new["body"])
        self.assertIn("第二段", new["body"])
        self.assertNotIn("alert", new["body"])
        self.assertNotIn("color", new["body"])
        self.assertNotIn("tracker", new["body"])
        self.assertNotIn("<p>", new["body"])
        self.assertTrue(new["unread"])
        self.assertFalse(new["starred"])
        self.assertEqual(new["date"], "2026-12-18T08:00:00+00:00")
        self.assertEqual(new["folder"], "inbox")

    def test_imap_fetch_applies_limit_and_single_connection(self):
        raw = _raw_mail(body="批量邮件正文")
        imap = FakeIMAP()
        imap.search_data = b"201 202 203 204 205"
        imap.messages = {
            "204": (raw, ""),
            "205": (raw, ""),
        }
        account = {
            "id": "acct-2",
            "provider": "163",
            "email": "u@163.com",
            "password": "auth-code",
        }
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=imap) as factory:
            messages = providers.fetch_inbox(account, limit=2)
        self.assertEqual(factory.call_count, 1)
        fetched_uids = [
            cmd[2].decode("ascii")
            for cmd in imap.commands
            if cmd[:2] == ("UID", "FETCH")
        ]
        self.assertEqual(sorted(fetched_uids), ["204", "205"])
        self.assertEqual(len(messages), 2)
        self.assertTrue(all(m["accountId"] == "acct-2" for m in messages))

    def test_imap_cache_reuses_body_and_refreshes_flags(self):
        raw_one = _raw_mail(
            subject="缓存一封",
            date_header="Wed, 17 Dec 2026 10:00:00 +0800",
            body="第一封正文",
        )
        raw_two = _raw_mail(
            subject="缓存二封",
            date_header="Thu, 18 Dec 2026 08:00:00 +0000",
            body="第二封正文",
        )
        account = {
            "id": "acct-cache",
            "provider": "qq",
            "email": "u@qq.com",
            "password": "auth-code",
        }
        first = FakeIMAP()
        first.uidvalidity = b"777"
        first.search_data = b"101 102"
        first.messages = {
            "101": (raw_one, "\\Seen \\Flagged"),
            "102": (raw_two, ""),
        }
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=first):
            fetched = providers.fetch_inbox(account, limit=30)
        self.assertEqual([m["id"] for m in fetched], ["777:102", "777:101"])
        self.assertEqual(
            set(fetched[0]),
            {
                "id", "accountId", "fromName", "fromEmail", "to", "date",
                "body", "subject", "unread", "starred", "folder",
            },
        )
        cached = [dict(item) for item in fetched]

        second = FakeIMAP()
        second.uidvalidity = "777"
        second.search_data = b"101 102"
        second.messages = {
            "101": (raw_one, ""),
            "102": (raw_two, "\\Seen \\Flagged"),
        }
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=second):
            refreshed = providers.fetch_inbox(account, limit=30, cached=cached)
        self.assertEqual(second.fetch_specs, ["(FLAGS)", "(FLAGS)"])
        self.assertIn(("EXAMINE", "INBOX", True), second.commands)
        self.assertEqual([m["id"] for m in refreshed], ["777:102", "777:101"])
        by_id = {m["id"]: m for m in refreshed}
        self.assertEqual(by_id["777:101"]["body"], "第一封正文")
        self.assertTrue(by_id["777:101"]["unread"])
        self.assertFalse(by_id["777:101"]["starred"])
        self.assertEqual(by_id["777:102"]["body"], "第二封正文")
        self.assertFalse(by_id["777:102"]["unread"])
        self.assertTrue(by_id["777:102"]["starred"])

        raw_server = _raw_mail(subject="服务器版本", body="服务器正文")
        foreign_cached = [dict(item, accountId="other-account") for item in cached]
        foreign = FakeIMAP()
        foreign.uidvalidity = b"777"
        foreign.search_data = b"101"
        foreign.messages = {"101": (raw_server, "")}
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=foreign):
            foreign_result = providers.fetch_inbox(account, limit=30, cached=foreign_cached)
        self.assertEqual(foreign_result[0]["body"], "服务器正文")
        self.assertTrue(any("BODY.PEEK" in spec for spec in foreign.fetch_specs))

        wrong_id = [
            dict(item, id="776:" + item["id"].split(":")[1]) for item in cached
        ]
        stale = FakeIMAP()
        stale.uidvalidity = b"777"
        stale.search_data = b"101"
        stale.messages = {"101": (raw_server, "")}
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=stale):
            stale_result = providers.fetch_inbox(account, limit=30, cached=wrong_id)
        self.assertEqual(stale_result[0]["body"], "服务器正文")
        self.assertTrue(any("BODY.PEEK" in spec for spec in stale.fetch_specs))

    def test_imap_uidvalidity_change_and_missing_disable_cache(self):
        account = {
            "id": "acct-uid",
            "provider": "qq",
            "email": "u@qq.com",
            "password": "auth-code",
        }
        cached = [
            {
                "id": "100:101",
                "accountId": "acct-uid",
                "fromName": "缓存",
                "fromEmail": "cache@example.com",
                "to": "me@example.com",
                "date": "2026-12-17T02:00:00+00:00",
                "body": "缓存正文",
                "subject": "缓存主题",
                "unread": False,
                "starred": True,
                "folder": "inbox",
            }
        ]
        raw = _raw_mail(subject="服务器主题", body="服务器正文")

        changed = FakeIMAP()
        changed.uidvalidity = b"200"
        changed.search_data = b"101"
        changed.messages = {"101": (raw, "")}
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=changed):
            result = providers.fetch_inbox(account, limit=30, cached=cached)
        self.assertEqual([m["id"] for m in result], ["200:101"])
        self.assertEqual(result[0]["body"], "服务器正文")
        self.assertEqual(result[0]["subject"], "服务器主题")
        self.assertTrue(result[0]["unread"])
        self.assertFalse(result[0]["starred"])
        self.assertTrue(any("BODY.PEEK" in spec for spec in changed.fetch_specs))

        plain_cached = [dict(cached[0], id="101")]
        missing = FakeIMAP()
        missing.uidvalidity = None
        missing.search_data = b"101"
        missing.messages = {"101": (raw, "")}
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=missing):
            plain_result = providers.fetch_inbox(account, limit=30, cached=plain_cached)
        self.assertEqual([m["id"] for m in plain_result], ["101"])
        self.assertEqual(plain_result[0]["body"], "服务器正文")
        self.assertTrue(any("BODY.PEEK" in spec for spec in missing.fetch_specs))
        self.assertNotIn("(FLAGS)", missing.fetch_specs)

    def test_imap_incomplete_responses_and_flag_failure_raise(self):
        account = {
            "id": "acct-bad",
            "provider": "qq",
            "email": "u@qq.com",
            "password": "auth-code",
        }
        raw = _raw_mail(body="正文")
        cached = [
            {
                "id": "5:101",
                "accountId": "acct-bad",
                "fromName": "缓存",
                "fromEmail": "cache@example.com",
                "to": "me@example.com",
                "date": "2026-12-17T02:00:00+00:00",
                "body": "缓存正文",
                "subject": "缓存主题",
                "unread": True,
                "starred": False,
                "folder": "inbox",
            }
        ]

        bad_search = FakeIMAP()
        bad_search.uidvalidity = b"5"
        bad_search.search_response = ("OK", [None])
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=bad_search):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=30)
        self.assertTrue(bad_search.logged_out)

        flags_missing = FakeIMAP()
        flags_missing.uidvalidity = b"5"
        flags_missing.search_data = b"101"
        flags_missing.messages = {"101": (raw, "\\Seen")}
        flags_missing.omit_flags = True
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", return_value=flags_missing):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=30, cached=cached)
        self.assertEqual(flags_missing.fetch_specs, ["(FLAGS)"])
        self.assertTrue(flags_missing.logged_out)

        incomplete_fetch = FakeIMAP()
        incomplete_fetch.uidvalidity = b"5"
        incomplete_fetch.search_data = b"101"
        incomplete_fetch.fetch_responses["101"] = ("OK", [None])
        with mock.patch.object(
            providers.imaplib, "IMAP4_SSL", return_value=incomplete_fetch
        ):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=30)

        full_flags_missing = FakeIMAP()
        full_flags_missing.uidvalidity = b"5"
        full_flags_missing.search_data = b"101"
        full_flags_missing.messages = {"101": (raw, "")}
        full_flags_missing.omit_flags = True
        with mock.patch.object(
            providers.imaplib, "IMAP4_SSL", return_value=full_flags_missing
        ):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(account, limit=30)

    def test_fetch_inbox_validates_provider_and_limit(self):
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", FakeIMAP):
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox({"id": "1", "provider": "unknown"})
            with self.assertRaises(providers.ProviderError):
                providers.fetch_inbox(
                    {"id": "1", "provider": "qq", "email": "u@qq.com", "password": "x"},
                    limit=0,
                )
            self.assertEqual(FakeIMAP.instances, [])

    # -- 发送 ----------------------------------------------------------------

    def test_send_rejects_header_injection_and_multiple_recipients(self):
        account = self._gmail_account()
        with mock.patch.object(providers, "urlopen") as mock_urlopen:
            for bad_to in (
                "a@example.com\r\nBcc: evil@example.com",
                "a@example.com\nBcc: evil@example.com",
                "a@example.com, b@example.com",
                "not-an-email",
                "",
            ):
                with self.assertRaises(providers.ProviderError):
                    providers.send_mail(account, bad_to, "主题", "正文")
            for bad_subject in (
                "主题\r\nBcc: evil@example.com",
                "主题\nX-Injected: 1",
                "主题\x00",
            ):
                with self.assertRaises(providers.ProviderError):
                    providers.send_mail(account, "a@example.com", bad_subject, "正文")
            mock_urlopen.assert_not_called()

        password_account = {
            "id": "acct-p",
            "provider": "qq",
            "email": "u@qq.com",
            "password": "auth-code",
        }
        with mock.patch.object(providers.imaplib, "IMAP4_SSL", FakeIMAP), mock.patch.object(
            providers.smtplib, "SMTP_SSL", FakeSMTPSSL
        ), mock.patch.object(providers.smtplib, "SMTP", FakeSMTPPlain):
            with self.assertRaises(providers.ProviderError):
                providers.send_mail(
                    password_account, "a@example.com\r\nBcc: x@example.com", "主题", "正文"
                )
            with self.assertRaises(providers.ProviderError):
                providers.send_mail(
                    password_account, "a@example.com", "主题\r\nBcc: x@example.com", "正文"
                )
            self.assertEqual(FakeSMTPSSL.instances, [])
            self.assertEqual(FakeSMTPPlain.instances, [])

    def test_smtp_send_qq_ssl_and_icloud_starttls(self):
        account = {
            "id": "acct-p",
            "provider": "qq",
            "email": "u@qq.com",
            "password": "auth-code",
        }
        with mock.patch.object(providers.smtplib, "SMTP_SSL", FakeSMTPSSL), mock.patch.object(
            providers.smtplib, "SMTP", FakeSMTPPlain
        ):
            result = providers.send_mail(
                account, "张三 <zhang@example.com>", "发送主题", "正文第一行\n第二行"
            )
        self.assertIsNone(result)
        smtp = FakeSMTPSSL.instances[0]
        self.assertEqual((smtp.host, smtp.port), ("smtp.qq.com", 465))
        self.assertIsNotNone(smtp.context)
        self.assertEqual(smtp.timeout, providers.SMTP_TIMEOUT)
        self.assertEqual(FakeSMTPPlain.instances, [])
        self.assertEqual(smtp.events[0], ("login", "u@qq.com", "auth-code"))
        self.assertEqual(smtp.events[1], ("send_message", "u@qq.com", ["zhang@example.com"]))
        self.assertEqual(smtp.events[-1][0], "quit")
        msg, from_addr, to_addrs = smtp.sent[0]
        self.assertEqual(from_addr, "u@qq.com")
        self.assertEqual(to_addrs, ["zhang@example.com"])
        parsed = BytesParser(policy=policy.default).parsebytes(msg.as_bytes())
        self.assertEqual(str(parsed["Subject"]), "发送主题")
        self.assertEqual(providers._parse_to_value(str(parsed["To"])), "张三 <zhang@example.com>")
        content = parsed.get_content()
        self.assertIn("正文第一行", content)
        self.assertIn("第二行", content)

        self.setUp()
        icloud = {
            "id": "acct-i",
            "provider": "icloud",
            "email": "u@icloud.com",
            "password": "abcd-efgh-ijkl-mnop",
        }
        with mock.patch.object(providers.smtplib, "SMTP_SSL", FakeSMTPSSL), mock.patch.object(
            providers.smtplib, "SMTP", FakeSMTPPlain
        ):
            providers.send_mail(icloud, "bob@example.com", "hi", "hello")
        smtp = FakeSMTPPlain.instances[0]
        self.assertEqual((smtp.host, smtp.port), ("smtp.mail.me.com", 587))
        self.assertEqual(FakeSMTPSSL.instances, [])
        names = [event[0] for event in smtp.events]
        self.assertEqual(names[:3], ["ehlo", "starttls", "ehlo"])
        self.assertLess(names.index("starttls"), names.index("login"))
        self.assertIsNotNone(smtp.events[names.index("starttls")][1])


class FolderFetchTests(unittest.TestCase):
    def test_decode_imap_utf7_chinese_folders(self):
        self.assertEqual(providers._decode_imap_utf7("&XfJT0ZAB-"), "已发送")
        self.assertEqual(providers._decode_imap_utf7("&V4NXPpCuTvY-"), "垃圾邮件")
        self.assertEqual(providers._decode_imap_utf7("A&-B"), "A&B")

    def test_imap_fetch_folder_resolves_special_use_utf7_and_reader_source(self):
        raw_spam = _raw_mail(subject="垃圾广告", body="请勿轻信", html="<p>广告 <img src='https://evil.example/a.png'></p>")
        raw_sent = _raw_mail(subject="发出的信", to_header="bob@example.com", body="已发正文")

        class FolderIMAP:
            def __init__(self, listing, mailboxes):
                self.listing = listing
                self.mailboxes = mailboxes
                self.selected = None
                self.selected_calls = []

            def list(self):
                return "OK", self.listing

            def select(self, mailbox, readonly=True):
                self.selected = mailbox
                self.selected_calls.append(mailbox)
                if mailbox not in self.mailboxes:
                    return "NO", [b"missing"]
                return "OK", [str(len(self.mailboxes[mailbox]["messages"])).encode("ascii")]

            def response(self, code):
                if code == "UIDVALIDITY" and self.selected in self.mailboxes:
                    return "UIDVALIDITY", [self.mailboxes[self.selected]["uidvalidity"].encode("ascii")]
                return code, [None]

            def uid(self, cmd, *args):
                box = self.mailboxes[self.selected]
                if cmd == "SEARCH":
                    return "OK", [b" ".join(box["messages"].keys())]
                if cmd == "FETCH":
                    uid = args[0]
                    raw = box["messages"][uid]
                    if "BODY.PEEK" in args[1]:
                        return "OK", [(b"1 (UID " + uid + b" FLAGS (\\Seen))", raw)]
                    return "OK", [b"1 (UID " + uid + b" FLAGS (\\Seen))"]
                return "NO", []

            def logout(self):
                return "BYE", []

        account = {"id": "acc-163", "provider": "163", "email": "u@163.com", "password": "secret"}

        # 1) Special-use \Sent + \Junk, skipping \Noselect entry
        imap_special = FolderIMAP(
            [
                b'(\\Noselect \\Junk) "/" "IgnoreJunk"',
                b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
                b'(\\HasNoChildren \\Junk) "/" Junk',
            ],
            {
                '"[Gmail]/Sent Mail"': {"uidvalidity": "701", "messages": {b"11": raw_sent}},
                "Junk": {"uidvalidity": "702", "messages": {b"22": raw_spam}},
            },
        )
        with mock.patch.object(providers, "_imap_login", return_value=imap_special):
            sent_page = providers.fetch_folder(account, "sent", limit=10)
        self.assertEqual(len(sent_page), 1)
        self.assertEqual(sent_page[0]["folder"], "sent")
        self.assertEqual(sent_page[0]["id"], "701:11")
        self.assertEqual(imap_special.selected_calls, ['"[Gmail]/Sent Mail"'])

        with mock.patch.object(providers, "_imap_login", return_value=imap_special):
            spam_page = providers.fetch_folder(account, "spam", limit=10)
        self.assertEqual(len(spam_page), 1)
        self.assertEqual(spam_page[0]["folder"], "spam")
        self.assertEqual(spam_page[0]["id"], "702:22")

        with mock.patch.object(providers, "_imap_login", return_value=imap_special):
            source = providers.fetch_reader_source(account, "702:22", folder="spam")
        self.assertIn("evil.example/a.png", source["html"])

        # 2) Chinese modified UTF-7 fallback without RFC 6154 flags
        imap_utf7 = FolderIMAP(
            [
                b'(\\HasNoChildren) "/" "&XfJT0ZAB-"',
                b'(\\HasNoChildren) "/" "&V4NXPpCuTvY-"',
            ],
            {
                '"&XfJT0ZAB-"': {"uidvalidity": "801", "messages": {b"5": raw_sent}},
                '"&V4NXPpCuTvY-"': {"uidvalidity": "802", "messages": {b"6": raw_spam}},
            },
        )
        with mock.patch.object(providers, "_imap_login", return_value=imap_utf7):
            utf7_spam = providers.fetch_folder(account, "spam", limit=10)
        self.assertEqual(utf7_spam[0]["id"], "802:6")
        self.assertEqual(utf7_spam[0]["folder"], "spam")

        # 3) Missing spam folder returns empty page instead of raising
        imap_missing = FolderIMAP([b'(\\HasNoChildren) "/" INBOX'], {})
        with mock.patch.object(providers, "_imap_login", return_value=imap_missing):
            empty = providers.fetch_folder(account, "spam", limit=10)
        self.assertEqual(list(empty), [])
        self.assertIsNone(empty.cursor)

    def test_gmail_and_outlook_fetch_sent_and_spam(self):
        gmail = {"id": "g1", "provider": "gmail", "email": "me@gmail.com", "access_token": "tok", "expires_at": time.time() + 3600}
        seen_urls = []

        def fake_gmail_api(account, method, url, **kwargs):
            seen_urls.append(url)
            if "/messages?" in url:
                return {"messages": [{"id": "m1"}]}
            return _gmail_message("m1", subject="垃圾测试", labels=("SPAM", "UNREAD"))

        with mock.patch.object(providers, "_api", side_effect=fake_gmail_api):
            spam = providers.fetch_folder(gmail, "spam", limit=10)
        self.assertEqual(spam[0]["folder"], "spam")
        query = parse_qs(urlsplit(seen_urls[0]).query)
        self.assertEqual(query["labelIds"], ["SPAM"])
        self.assertEqual(query["includeSpamTrash"], ["true"])

        seen_urls.clear()
        with mock.patch.object(providers, "_api", side_effect=fake_gmail_api):
            sent = providers.fetch_folder(gmail, "sent", limit=10)
        self.assertEqual(sent[0]["folder"], "sent")
        query = parse_qs(urlsplit(seen_urls[0]).query)
        self.assertEqual(query["labelIds"], ["SENT"])
        self.assertNotIn("includeSpamTrash", query)

        outlook = {"id": "o1", "provider": "outlook", "email": "me@outlook.com", "access_token": "tok", "expires_at": time.time() + 3600}
        seen_urls.clear()

        def fake_graph_api(account, method, url, **kwargs):
            seen_urls.append(url)
            return {
                "value": [{
                    "id": "g-msg-1",
                    "subject": "Outlook 文件夹测试",
                    "from": {"emailAddress": {"name": "发件人", "address": "a@example.com"}},
                    "toRecipients": [{"emailAddress": {"address": "b@example.com"}}],
                    "receivedDateTime": "2026-12-28T09:00:00Z",
                    "body": {"contentType": "text", "content": "正文"},
                    "isRead": True,
                    "flag": {"flagStatus": "notFlagged"},
                }]
            }

        with mock.patch.object(providers, "_api", side_effect=fake_graph_api):
            o_sent = providers.fetch_folder(outlook, "sent", limit=10)
            o_spam = providers.fetch_folder(outlook, "spam", limit=10)
        self.assertEqual(o_sent[0]["folder"], "sent")
        self.assertEqual(o_spam[0]["folder"], "spam")
        self.assertEqual(urlsplit(seen_urls[0]).path, "/v1.0/me/mailFolders/sentitems/messages")
        self.assertEqual(urlsplit(seen_urls[1]).path, "/v1.0/me/mailFolders/junkemail/messages")

    def test_attachment_metadata_extraction_for_imap_gmail_and_outlook(self):
        # 1) IMAP multipart: real attachment kept, inline CID image excluded, body excludes attachment payload
        raw_msg = EmailMessage()
        raw_msg["From"] = "Alice <alice@example.org>"
        raw_msg["To"] = "me@example.org"
        raw_msg["Subject"] = "含附件邮件"
        raw_msg["Date"] = "Mon, 28 Dec 2026 10:00:00 +0000"
        raw_msg.set_content("请查看附件。")
        raw_msg.add_alternative('<p>请查看附件。<img src="cid:logo1"></p>', subtype="html")
        raw_msg.add_attachment(b"PNGDATA", maintype="image", subtype="png", cid="<logo1>", filename="logo.png", disposition="inline")
        raw_msg.add_attachment(b"PDF-SECRET-PAYLOAD-1234", maintype="application", subtype="pdf", filename="评审清单.pdf")
        raw_bytes = raw_msg.as_bytes()

        sources = {}
        parsed = providers._parse_raw_message(raw_bytes, "9:1", "acc-1", set(), sources=sources)
        self.assertEqual(parsed["attachments"], [{"name": "评审清单.pdf", "type": "application/pdf", "size": 23}])
        self.assertNotIn("PDF-SECRET-PAYLOAD", parsed["body"])
        self.assertEqual(sources["9:1"]["attachmentsMeta"], parsed["attachments"])

        truncated = providers._parse_raw_message(raw_bytes, "9:2", "acc-1", set(), truncated=True)
        self.assertEqual(truncated["attachments"], [{"name": "评审清单.pdf", "type": "application/pdf", "size": 0}])

        # 2) Gmail payload: non-inline attachment metadata extracted, inline CID skipped
        gmail_payload = {
            "id": "gm-att",
            "labelIds": ["INBOX"],
            "payload": {
                "mimeType": "multipart/mixed",
                "headers": [
                    {"name": "From", "value": "Bob <bob@example.org>"},
                    {"name": "To", "value": "me@gmail.com"},
                    {"name": "Subject", "value": "Gmail 附件"},
                    {"name": "Date", "value": "Mon, 28 Dec 2026 10:00:00 +0000"},
                ],
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64u("正文内容".encode("utf-8"))}},
                    {
                        "mimeType": "image/png",
                        "filename": "cid-logo.png",
                        "headers": [
                            {"name": "Content-ID", "value": "<cid-1>"},
                            {"name": "Content-Disposition", "value": "inline; filename=\"cid-logo.png\""},
                        ],
                        "body": {"attachmentId": "a-inline", "size": 100},
                    },
                    {
                        "mimeType": "application/pdf",
                        "filename": "report.pdf",
                        "headers": [{"name": "Content-Disposition", "value": "attachment; filename=\"report.pdf\""}],
                        "body": {"attachmentId": "a-pdf", "size": 12345},
                    },
                ],
            },
        }
        g_sources = {}
        g_parsed, _ = providers._parse_gmail_message(gmail_payload, "g1", "gm-att", sources=g_sources)
        self.assertEqual(g_parsed["attachments"], [{"name": "report.pdf", "type": "application/pdf", "size": 12345}])
        self.assertEqual(g_sources["gm-att"]["attachmentsMeta"], g_parsed["attachments"])

        # 3) Outlook Graph: fetches attachment metadata only when hasAttachments is True and skips inline
        outlook = {"id": "o1", "provider": "outlook", "email": "me@outlook.com", "access_token": "tok", "expires_at": time.time() + 3600}
        seen = []

        def fake_graph(account, method, url, **kwargs):
            seen.append(url)
            if "/attachments?" in url:
                return {
                    "value": [
                        {"id": "1", "name": "inline.png", "contentType": "image/png", "size": 50, "isInline": True},
                        {"id": "2", "name": "slides.pptx", "contentType": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "size": 40960, "isInline": False},
                    ]
                }
            return {
                "value": [
                    {
                        "id": "g-with-att",
                        "subject": "有附件",
                        "from": {"emailAddress": {"name": "发件人", "address": "a@example.com"}},
                        "toRecipients": [{"emailAddress": {"address": "me@outlook.com"}}],
                        "receivedDateTime": "2026-12-28T09:00:00Z",
                        "body": {"contentType": "text", "content": "正文"},
                        "isRead": True,
                        "flag": {"flagStatus": "notFlagged"},
                        "hasAttachments": True,
                    },
                    {
                        "id": "g-no-att",
                        "subject": "无附件",
                        "from": {"emailAddress": {"name": "发件人", "address": "a@example.com"}},
                        "toRecipients": [{"emailAddress": {"address": "me@outlook.com"}}],
                        "receivedDateTime": "2026-12-28T08:00:00Z",
                        "body": {"contentType": "text", "content": "正文"},
                        "isRead": True,
                        "flag": {"flagStatus": "notFlagged"},
                        "hasAttachments": False,
                    },
                ]
            }

        with mock.patch.object(providers, "_api", side_effect=fake_graph):
            page = providers.fetch_inbox(outlook, limit=10)
        self.assertEqual(len(seen), 2)
        self.assertIn("/messages/g-with-att/attachments?", seen[1])
        self.assertEqual(page[0]["attachments"], [{
            "name": "slides.pptx",
            "type": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "size": 40960,
        }])
        self.assertNotIn("attachments", page[1])

    def test_move_message_for_gmail_outlook_and_imap(self):
        # 1) Gmail
        gmail = {"id": "g1", "provider": "gmail", "email": "me@gmail.com", "access_token": "tok", "expires_at": time.time() + 3600}
        calls = []

        def fake_gmail(account, method, url, payload=None, **kwargs):
            calls.append((method, url, payload))
            return {"id": "m1"}

        with mock.patch.object(providers, "_api", side_effect=fake_gmail):
            self.assertEqual(providers.move_message(gmail, "m1", "spam", "not_spam"), "m1")
            self.assertEqual(providers.move_message(gmail, "m1", "inbox", "mark_spam"), "m1")
            self.assertIsNone(providers.move_message(gmail, "m1", "spam", "trash"))
        self.assertEqual(calls[0], ("POST", providers.GMAIL_API_BASE + "/messages/m1/modify", {"addLabelIds": ["INBOX"], "removeLabelIds": ["SPAM"]}))
        self.assertEqual(calls[1], ("POST", providers.GMAIL_API_BASE + "/messages/m1/modify", {"addLabelIds": ["SPAM"], "removeLabelIds": ["INBOX"]}))
        self.assertEqual(calls[2], ("POST", providers.GMAIL_API_BASE + "/messages/m1/trash", {}))

        with mock.patch.object(providers, "_api", side_effect=providers._Forbidden("403")):
            with self.assertRaisesRegex(providers.ProviderError, "重新授权"):
                providers.move_message(gmail, "m1", "spam", "not_spam")

        # 2) Outlook
        outlook = {"id": "o1", "provider": "outlook", "email": "me@outlook.com", "access_token": "tok", "expires_at": time.time() + 3600}
        calls.clear()

        def fake_outlook(account, method, url, payload=None, **kwargs):
            calls.append((method, url, payload))
            return {"id": "o1-moved"}

        with mock.patch.object(providers, "_api", side_effect=fake_outlook):
            self.assertEqual(providers.move_message(outlook, "o1", "spam", "not_spam"), "o1-moved")
            self.assertEqual(providers.move_message(outlook, "o1", "inbox", "mark_spam"), "o1-moved")
            self.assertIsNone(providers.move_message(outlook, "o1", "inbox", "trash"))
        self.assertEqual(calls[0][2], {"destinationId": "inbox"})
        self.assertEqual(calls[1][2], {"destinationId": "junkemail"})
        self.assertEqual(calls[2][2], {"destinationId": "deleteditems"})

        with mock.patch.object(providers, "_api", side_effect=providers._Forbidden("403")):
            with self.assertRaisesRegex(providers.ProviderError, "重新授权"):
                providers.move_message(outlook, "o1", "inbox", "trash")

        # 3) IMAP: UID MOVE when supported, fallback COPY+STORE+UID EXPUNGE when unsupported
        class MoveIMAP:
            def __init__(self, caps, listing):
                self.capabilities = caps
                self.listing = listing
                self.ops = []
                self.selected = None

            def list(self):
                return "OK", self.listing

            def select(self, mailbox, readonly=True):
                self.selected = mailbox
                self.ops.append(("SELECT", mailbox, readonly))
                return "OK", [b"1"]

            def response(self, code):
                if code == "UIDVALIDITY":
                    return "UIDVALIDITY", [b"702"]
                return code, [None]

            def uid(self, cmd, *args):
                self.ops.append(("UID", cmd, *args))
                return "OK", [b"done"]

            def expunge(self):
                self.ops.append(("EXPUNGE",))
                return "OK", [b"1"]

            def logout(self):
                return "BYE", []

        imap_acc = {"id": "i1", "provider": "163", "email": "u@163.com", "password": "secret"}
        listing = [
            b'(\\HasNoChildren) "/" INBOX',
            b'(\\HasNoChildren \\Junk) "/" Junk',
            b'(\\HasNoChildren \\Trash) "/" Trash',
        ]
        imap_move = MoveIMAP(("IMAP4REV1", "MOVE"), listing)
        with mock.patch.object(providers, "_imap_login", return_value=imap_move):
            self.assertIsNone(providers.move_message(imap_acc, "702:22", "spam", "not_spam"))
        self.assertEqual(imap_move.ops, [("SELECT", "Junk", False), ("UID", "MOVE", "22", "INBOX")])

        imap_copy = MoveIMAP(("IMAP4REV1", "UIDPLUS"), listing)
        with mock.patch.object(providers, "_imap_login", return_value=imap_copy):
            self.assertIsNone(providers.move_message(imap_acc, "702:22", "inbox", "trash"))
        self.assertEqual(imap_copy.ops, [
            ("SELECT", "INBOX", False),
            ("UID", "COPY", "22", "Trash"),
            ("UID", "STORE", "22", "+FLAGS.SILENT", r"(\Deleted)"),
            ("UID", "EXPUNGE", "22"),
        ])

        imap_no_trash = MoveIMAP(("IMAP4REV1", "MOVE"), [b'(\\HasNoChildren) "/" INBOX'])
        with mock.patch.object(providers, "_imap_login", return_value=imap_no_trash):
            with self.assertRaisesRegex(providers.ProviderError, "废纸篓"):
                providers.move_message(imap_acc, "702:22", "inbox", "trash")


if __name__ == "__main__":
    unittest.main()
