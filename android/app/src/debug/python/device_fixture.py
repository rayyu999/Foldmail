"""Debug APK only. The release asset check rejects this module."""
import hashlib
import base64
import threading
import http.client
import json
import ssl
from urllib.parse import urlsplit, parse_qs, urlencode

import providers
import mail_images

SAMPLE = ("https://raw.githubusercontent.com/rayyu999/Foldmail/"
          "1f0a0fb19c93b41b4e17cb56d6124b392936d461/public/assets/chen.jpg")

IMAGE = ("iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAIAAABvFaqvAAAAH0lEQVR4nGNQbrxLFcQwatCoQaMGjRo0atCoQQNvEABE"
         "9WJut8E4qgAAAABJRU5ErkJggg==")
HTML = ('<style>td { background-color: #14532d; color: white; }</style>'
        '<table><tr><td><h1>设备上的邮件</h1><img alt="测试图片" width="24" height="24" '
        'src="data:image/png;base64,' + IMAGE + '"><p>示例正文</p></td></tr></table>')

challenge = None
waiting = threading.Event()
state = None


def simulate_login(url):
    global challenge, state
    auth = urlsplit(url)
    query = parse_qs(auth.query)
    assert auth.hostname == "login.microsoftonline.com"
    assert query["client_id"] == [providers.FOLDMAIL_MICROSOFT_CLIENT_ID]
    assert query["redirect_uri"] == ["http://localhost:8765/oauth/callback"]
    assert query["code_challenge_method"] == ["S256"]
    challenge = query["code_challenge"][0]

    state = query["state"][0]
    waiting.set()


def browser_opened():
    assert waiting.wait(10)
    waiting.clear()


def approve():
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=8)
    params = urlencode({"code": "fake-code", "state": state})
    conn.request("GET", "/oauth/callback?" + params, headers={"Host": "localhost:8765"})
    assert conn.getresponse().status == 200
    conn.close()


def send(profile, to, subject, body):
    assert profile["email"] == "fixture@example.org"
    assert (to, subject, body) == ("test@example.org", "测试发送", "模拟正文")


def exchange(provider, redirect, code, verifier):
    assert code == "fake-code"
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().strip("=") == challenge
    return dict(provider=provider, email="fixture@example.org", refresh_token="fixture-refresh-secret")


def inbox(profile, limit, cursor=None, **kwargs):
    assert limit == 30 and cursor in (None, "fixture-next")
    item = {"id": "earlier" if cursor else "recent",
            "receivedDateTime": "2026-12-01T09:00:00Z" if cursor else "2026-12-18T09:00:00Z",
            "subject": "历史邮件" if cursor else "模拟来信",
            "body": {"contentType": "html", "content": HTML}}
    message, _ = providers._parse_graph_message(item, profile["id"], profile.get("_reader_sources"))
    return providers.InboxPage([message], None if cursor else "fixture-next", source="outlook")


def offline(*args, **kwargs):
    raise providers.ProviderError("模拟离线")


def install(bridge):
    assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0
    waiting.clear()
    bridge.service.open_url = simulate_login
    providers.exchange = exchange
    providers.fetch_inbox = inbox
    providers.send_mail = send
    providers.urlopen = offline


def disconnect_network():
    providers.fetch_inbox = offline


def install_transfer(invitation):
    """Keep the Android scanner and session real. Substitute the other device before any socket opens."""
    from desktop import transfer
    previous = transfer.Transport
    closed = threading.Event()

    class Peer:
        def __init__(self, device):
            assert device is not None

        def join(self, value, direction):
            assert value == invitation and direction == "receive"
            return "001234"

        def check(self):
            assert not closed.is_set()

        def close(self):
            closed.set()

    def restore():
        transfer.Transport = previous
        return closed.wait(3)

    transfer.Transport = Peer
    return restore


def install_update(path):
    """Simulate GitHub only. The APK, WebView, storage and installer are real."""
    from desktop import updates
    from pathlib import Path
    body = Path(path).read_bytes()
    name = "Foldmail-0.3.9-Android.apk"
    asset = updates.Asset(name, len(body), "https://example.invalid/" + name, hashlib.sha256(body).hexdigest())
    previous_check, previous_download = updates.check, updates.download

    def check(channel, platform):
        assert platform == "android"
        return updates.Release("0.3.9", "v0.3.9", False, True, asset)

    def download(target, stream, cancelled):
        assert target == asset and not cancelled()
        stream.write(body)

    def restore():
        updates.check, updates.download = previous_check, previous_download

    updates.check, updates.download = check, download
    return restore


def check_bound_image(device):
    raw, reason = mail_images.download(SAMPLE, device)
    assert mail_images.image_data(raw).startswith("data:image/jpeg;base64,"), reason


def install_google():
    """Gmail stays local. The only external resource is a fixed JPEG from this repository."""
    body = HTML + f'<img width="108" height="108" alt="远程示例" src="{SAMPLE}">'
    previous_http, previous_fetch = providers._http_json, providers.fetch_inbox
    previous_read = providers._GmailReader._read_once
    failures = 2

    def google(url, *, headers, **kwargs):
        assert headers["Authorization"] == "Bearer fixture-google-token"
        assert url.startswith(providers.GMAIL_API_BASE + "/")
        if url.endswith("/profile"):
            return {"emailAddress": "chosen@example.org"}
        assert kwargs.get("reader") is not None
        return previous_http(url, headers=headers, **kwargs)

    def read_once(self, request, limit):
        nonlocal failures
        path = urlsplit(request.full_url).path
        if path.endswith("/messages"):
            return b'{"messages":[{"id":"first"},{"id":"second"}]}'
        mid = path.rsplit("/", 1)[1]
        assert mid in ("first", "second")
        if mid == "second" and failures:
            failures -= 1
            raise ConnectionResetError("fixture-private")
        message = {"id": mid, "labelIds": ["INBOX"], "internalDate": "1797573600000",
                   "payload": {"mimeType": "multipart/alternative", "parts": [
                       {"mimeType": "text/plain", "body": {"data": "SGVsbG8"}},
                       {"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}],
                               "headers": [{"name": "Subject", "value": "Gmail 模拟来信"}]}}
        return json.dumps(message).encode()

    def restore():
        providers._GmailReader._read_once = previous_read
        providers._http_json, providers.fetch_inbox = previous_http, previous_fetch

    providers._GmailReader._read_once = read_once
    providers._http_json, providers.fetch_inbox = google, providers._fetch_gmail
    return restore
