"""In-process mailbox API. OAuth and explicit LAN transfers use separate listeners."""
from contextlib import contextmanager
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import url2pathname

import app
import providers
from desktop.mailbox import Mailboxes
from desktop.receiving import Receiving
from desktop.update_service import UpdateService
from desktop.transfer import Transfer
from mail_content import MAX_LINK_CHARS, contains_link
from mail_reader import Reader

SUPPORT = Path.home() / "Library" / "Application Support" / "Foldmail"
CONFIG = SUPPORT / "settings.env"
HELP = frozenset((
    "https://mail.qq.com/", "https://mail.163.com/", "https://account.apple.com/",
    "https://myaccount.google.com/apppasswords", "https://console.cloud.google.com/apis/credentials",
))


def trusted_page(main_frame, url):
    parsed = urlsplit(url)
    return (main_frame and parsed.scheme == "file" and not parsed.netloc
            and Path(url2pathname(parsed.path)).resolve() == app.PUBLIC / "index.html")


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def do_GET(self):
        try:
            target = urlsplit(self.path)
            params = parse_qs(target.query, keep_blank_values=True, max_num_fields=32)
        except ValueError:
            self.send_error(400)
            return
        valid = (self.headers.get_all("Host") == [self.server.callback.netloc]
                 and not target.scheme and not target.netloc and not target.fragment
                 and target.path == (self.server.callback.path or "/") and len(params.get("state", [])) == 1
                 and secrets.compare_digest(params["state"][0].encode(), self.server.state.encode())
                 and time.monotonic() <= self.server.deadline)
        if valid:
            codes = params.get("code", [])
            self.server.code = codes[0] if len(codes) == 1 and "error" not in params else ""
            message = "授权请求已返回 Foldmail。请切回应用查看结果，可以关闭这个标签页。"
        else:
            message = "授权请求无效。请在 Foldmail 中重新发起登录。"
        body = message.encode()
        self.send_response(200 if valid else 400)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class DesktopImages:
    """The desktop hosts set visibility without accepting network information from the page."""

    def __init__(self, preferences):
        self.preferences = preferences
        self.visible = True
        self.enabled = True

    def readerVisible(self):
        return self.visible

    def autoImages(self):
        if self.preferences is None:
            return self.enabled
        return not self.preferences.boolForKey_("BlockRemoteImages")

    def setAutoImages(self, enabled):
        if self.preferences is not None:
            self.preferences.setBool_forKey_(not enabled, "BlockRemoteImages")
        self.enabled = enabled

    def imageVpn(self):
        return None

    def imageTunnel(self, address):
        from desktop.image_network import tunnel
        return tunnel(address)

    def bindImageTunnel(self, tcp, address, index):
        from desktop.image_network import bind
        return bind(tcp, address, index)


class DesktopService:
    def __init__(self, open_url, port=8765, vault=None, preferences=None, config=None, cancelled=None,
                 platform=None, save_update=None, android_google=None, reader_device=None):
        self.open_url = open_url
        self.port = port
        self.login_lock = threading.Lock()
        self.cancel_login = threading.Event()
        self.authorization_cancel = self.cancel_login
        self.device_cancelled = cancelled
        self.closed = threading.Event()
        self.android = platform == "android"
        self.android_google = android_google if self.android else None
        self.session = Mailboxes(vault, self.closed,
                                 self.android_google.refresh if self.android_google else None, rich_mail=True)
        self.preferences = preferences
        self.reader = Reader(self, reader_device if reader_device is not None else DesktopImages(preferences))
        self.transfer = Transfer(self, reader_device if self.android else None)
        self.config = config
        self.config_keys = set()
        self.updates = UpdateService(platform, preferences, open_url, save_update, self.closed.is_set)
        self.receiving = Receiving(self)

    def login_cancelled(self):
        return (self.closed.is_set() or self.authorization_cancel.is_set()
                or (self.device_cancelled is not None and self.device_cancelled()))

    def oauth_options(self):
        # The browser-only server still requires an explicitly configured Web client.
        return {"gmail": not self.android or self.android_google is not None,
                "outlook": providers.configured("outlook")}

    def reload_configuration(self):
        app.require(self.config is not None)
        app.require(self.login_lock.acquire(blocking=False), "请先完成或取消当前登录。")
        try:
            app.load_config(self.config, managed=self.config_keys)
            return {"oauth": self.oauth_options()}
        except (OSError, ValueError):
            raise app.RequestError("无法读取配置。请确认已保存 UTF-8 纯文本文件。") from None
        finally:
            self.login_lock.release()

    def request(self, method, data):
        app.require(not self.closed.is_set() and isinstance(data, dict))
        if method in UpdateService.METHODS:
            return self.updates.request(method, data)
        if method == "receiveSettings":
            app.require(not data)
            return self.receiving.settings()
        if method == "setReceiveSettings":
            return self.receiving.configure(data)
        if method in ("imageSettings", "setImageSettings"):
            if method == "setImageSettings":
                app.require(type(data.get("autoImages")) is bool)
                self.reader.device.setAutoImages(data["autoImages"])
            return {"autoImages": self.reader.device.autoImages()}
        if method == "mailContent":
            return self.reader.open(data)
        if method == "mailImage":
            return self.reader.image(data)
        if method == "closeMailContent":
            self.reader.close(app.text(data, "view", 128))
            return {}
        if method == "cancelLogin":
            self.cancel_login.set()
            return {}
        if method in Transfer.METHODS:
            # A cancel must signal the worker even if a mailbox is persisting its inbox.
            if method in ("transferInfo", "transferStart"):
                self.session.load()
            return self.transfer.request(method, data)
        self.session.load()
        if method == "reloadConfiguration":
            return self.reload_configuration()
        if method == "session":
            with self.session.lock:
                accounts = [box.public() for box in self.session.accounts.values()]
            return {"accounts": accounts, "oauth": self.oauth_options(),
                    "storageWarning": self.session.warning,
                    "autoReceive": self.preferences is None or not self.preferences.boolForKey_("PauseAutoReceive")}
        if method == "autoReceive":
            app.require(type(data.get("enabled")) is bool)
            if self.preferences is not None:
                self.preferences.setBool_forKey_(not data["enabled"], "PauseAutoReceive")
            return {}
        if method == "openMailLink":
            url = app.text(data, "url", MAX_LINK_CHARS, trim=False)
            account_id = app.text(data, "accountId", 128)
            message_id = app.text(data, "id", 2048)
            with self.session.lock:
                box = self.session.accounts.get(account_id)
                app.require(box, "该账号已断开。")
                message = box.find_message(message_id)
                app.require(self.reader.allows_link(data) or (message and contains_link(message, url)),
                            "此链接不能从应用打开。")
            self.open_url(url)
            return {}
        if method == "external":
            url = app.text(data, "url", 2048)
            app.require(url in HELP, "此链接不能从应用打开。")
            self.open_url(url)
            return {}
        if method == "oauth":
            provider = app.text(data, "provider", 20)
            email = ""
            if self.android and provider == "gmail" and data.get("reconnectId"):
                with self.session.lock:
                    old = self.session.accounts.get(app.text(data, "reconnectId", 128))
                    app.require(old and old.profile["provider"] == "gmail", "原邮箱已断开。")
                    email = old.profile["email"]
            with self.authorization(provider, email) as profile:
                with self.session.lock:
                    app.require(not self.login_cancelled(), "已取消授权。")
                    return self._connect(profile, data)
        if method == "connect":
            return self._connect(app.password_profile(data), data)
        app.require(method in ("disconnect", "inbox", "send", "patch", "cached", "moveMessage"))
        if method == "inbox":
            if data.get("folder", "inbox") == "inbox":
                return self.receiving.inbox(data)
            result = self.session.request("inbox", data)
            self._drop_stale_reader()
            return result
        result = self.session.request(method, data)
        if method in ("disconnect", "moveMessage"):
            self._drop_stale_reader()
        return result

    def _drop_stale_reader(self):
        with self.session.lock:
            if self.reader.active and not self.reader.valid(self.reader.active):
                self.reader.close()

    def _connect(self, profile, data):
        result = self.session.connect(profile, data)
        self._drop_stale_reader()
        return result

    @contextmanager
    def authorization(self, provider, email, cancelled=None):
        """Keep the login slot until the caller checks identity and commits the account."""
        app.require(self.oauth_options().get(provider), "此邮箱的官方登录不可用。")
        app.require(self.login_lock.acquire(blocking=False), "请先完成或取消上一次登录。")
        try:
            if cancelled is None:
                self.cancel_login.clear()
            self.authorization_cancel = cancelled if cancelled is not None else self.cancel_login
            app.require(not self.login_cancelled(), "已取消授权。")
            if provider == "gmail" and self.android:
                profile = self.android_google.login(email)
            else:
                profile = self.login(provider)
            app.require(not self.login_cancelled(), "已取消授权。")
            yield profile
        finally:
            self.authorization_cancel = self.cancel_login
            self.login_lock.release()

    def login(self, provider):
        builtin = provider == "gmail" and not providers.configured("gmail")
        options = {"google_desktop": True} if builtin else {}
        try:
            listener = HTTPServer(("127.0.0.1", 0 if builtin else self.port), Callback)
        except OSError:
            if builtin:
                raise app.RequestError("无法打开 Google 登录回调端口，请稍后重试。") from None
            raise app.RequestError("登录回调端口 8765 正在使用。请关闭旧版 Foldmail 本机服务后重试。") from None
        with listener:
            callback = (f"http://127.0.0.1:{listener.server_port}" if builtin
                        else f"http://localhost:{listener.server_port}/oauth/callback")
            listener.callback = urlsplit(callback)
            listener.timeout = 0.25
            listener.state = secrets.token_urlsafe(32)
            listener.deadline = time.monotonic() + app.OAUTH_TTL
            listener.code = None
            verifier = secrets.token_urlsafe(64)
            self.open_url(providers.auth_url(provider, callback, listener.state, verifier, **options))
            while listener.code is None and time.monotonic() < listener.deadline:
                app.require(not self.login_cancelled(), "已取消授权。")
                listener.handle_request()
            code = listener.code
        app.require(code is not None, "登录超时。请重试。")
        app.require(code and not self.login_cancelled(), "已取消授权。")
        profile = providers.exchange(provider, callback, code, verifier, **options)
        app.require(not self.login_cancelled(), "已取消授权。")
        return profile

    def close(self):
        self.closed.set()
        self.receiving.close()
        self.cancel_login.set()
        self.transfer.close()
        with self.session.lock:
            self.reader.close()
            self.session.accounts.clear()
