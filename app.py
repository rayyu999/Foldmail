"""Local-only Foldmail service. Browser sessions own all their credentials."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import providers
from mail_content import valid_attachments, valid_blocks

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
OAUTH = ("gmail", "outlook")
PASSWORD = ("gmail", "qq", "163", "icloud")
SESSION_TTL = 8 * 60 * 60
OAUTH_TTL = 10 * 60
COOKIE = "foldmail_session"
MIME = {".html": "text/html", ".css": "text/css", ".js": "text/javascript",
        ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".png": "image/png",
        ".webp": "image/webp", ".ico": "image/x-icon", ".txt": "text/plain"}
ADDRESS = re.compile(r"[a-zA-Z0-9_+.%'-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+")
PUBLIC_FIELDS = ("id", "fromName", "fromEmail", "to", "subject", "body", "date")
REMOTE_FOLDERS = providers.REMOTE_FOLDERS
REMOTE_PREFIX = {"sent": "remote-sent:", "spam": "remote-spam:"}


def folder_message_id(folder, raw_id):
    if not raw_id:
        return ""
    prefix = REMOTE_PREFIX.get(folder, "")
    return prefix + raw_id if prefix else raw_id


def parse_folder_message_id(mid):
    if isinstance(mid, str):
        for folder, prefix in REMOTE_PREFIX.items():
            if mid.startswith(prefix) and len(mid) > len(prefix):
                return folder, mid[len(prefix):]
    return "inbox", mid


class RequestError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def require(condition, message="请求参数无效。", status=400):
    if not condition:
        raise RequestError(message, status)


def text(data, key, limit, *, trim=True):
    value = data.get(key)
    require(isinstance(value, str) and len(value) <= limit and "\0" not in value)
    if trim:
        value = value.strip()
    require(value.strip(), "请填完必填项。")
    return value


def address(data, key):
    value = text(data, key, 254)
    require(ADDRESS.fullmatch(value) and ".." not in value, "请输入一个完整的邮箱地址。")
    return value


def public_account(account):
    return {key: account[key] for key in ("id", "provider", "email")}


def public_message(message, account_id, folder="inbox"):
    require(folder in REMOTE_FOLDERS)
    item = {key: str(message.get(key) or "") for key in PUBLIC_FIELDS}
    item["id"] = folder_message_id(folder, item["id"])
    item.update(accountId=account_id, folder=folder, unread=bool(message.get("unread")),
                starred=bool(message.get("starred")))
    if valid_blocks(message.get("bodyBlocks")):
        item["bodyBlocks"] = message["bodyBlocks"]
    if valid_attachments(message.get("attachments")):
        item["attachments"] = message["attachments"]
    return item


PAGE_SIZE = 30


@dataclass
class InboxProgress:
    cursor: str | None = None
    head: list = field(default_factory=list)
    advanced: bool = False
    source: str = ""

    def fetch(self, profile, more, cached=None, folder="inbox"):
        require(type(more) is bool and folder in REMOTE_FOLDERS)
        require(not more or self.cursor, "没有更多邮件，请刷新列表。")
        try:
            if folder == "inbox":
                return providers.fetch_inbox(profile, limit=PAGE_SIZE, cached=cached,
                                             cursor=self.cursor if more else None)
            return providers.fetch_folder(profile, folder, limit=PAGE_SIZE, cached=cached,
                                          cursor=self.cursor if more else None)
        except providers.ProviderError:
            # Allow a retry at this position, or refresh to replace an expired token.
            if more:
                self.advanced = False
            raise

    def accept(self, page, more):
        next_cursor = getattr(page, "cursor", None)
        ids = [m["id"] for m in page]
        source = getattr(page, "source", "")
        changed = bool(self.source and source and source != self.source)
        if changed:
            self.advanced = False
        self.source = source
        partial = not changed and (more or bool(next_cursor))
        if more:
            self.advanced = True
            self.cursor = next_cursor
        else:
            # Preserve the tail only while the refreshed top still overlaps it.
            # A large burst of new mail needs a fresh continuation to fill the gap.
            if not (next_cursor and self.advanced and set(ids).intersection(self.head)):
                self.cursor = next_cursor
                self.advanced = False
            self.head = ids
        return partial

    def record(self):
        return {"cursor": self.cursor, "head": self.head, "advanced": self.advanced, "source": self.source}

    @classmethod
    def restore(cls, state):
        if isinstance(state, dict):
            cursor, head = state.get("cursor"), state.get("head")
            if ((cursor is None or isinstance(cursor, str) and 0 < len(cursor) <= 16384)
                    and isinstance(head, list) and all(isinstance(mid, str) for mid in head)):
                return cls(cursor, head, state.get("advanced") is True, str(state.get("source", "")))
        return cls()


@dataclass
class Account:
    data: dict
    views: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class Session:
    last_used: float = field(default_factory=time.monotonic)
    accounts: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def add(self, profile):
        with self.lock:
            email = profile["email"].casefold()
            require(all(a.data["email"].casefold() != email for a in self.accounts.values()),
                    "这个邮箱已连接。请在账号管理中查看。", 409)
            require(len(self.accounts) < 12, "每个会话最多连接 12 个邮箱。")
            profile["id"] = secrets.token_urlsafe(16)
            self.accounts[profile["id"]] = Account(profile)
            return public_account(profile)


def password_profile(data):
    provider = text(data, "provider", 20)
    require(provider in PASSWORD)
    return providers.connect_password(provider, address(data, "email"), text(data, "password", 512))


def envelope(data):
    to = address(data, "to")
    subject = text(data, "subject", 512)
    require("\n" not in subject and "\r" not in subject, "主题中不能含有换行符。")
    return to, subject, text(data, "body", 100_000, trim=False)


def mail_action(path, data, session):
    if path == "/api/connect":
        return {"account": session.add(password_profile(data))}

    require(path in ("/api/inbox", "/api/disconnect", "/api/send", "/api/moveMessage"), status=404)
    key = text(data, "accountId", 128)
    with session.lock:
        account = session.accounts.get(key)
        require(account, "邮箱连接已失效。请刷新页面，再次添加邮箱。", 404)
        if path == "/api/disconnect":
            del session.accounts[key]
            return {}
    # The account lock serializes token refresh without blocking other providers.
    with account.lock:
        with session.lock:
            require(key in session.accounts, "账号已断开。", 404)
        if path == "/api/moveMessage":
            mid = text(data, "id", 2048)
            action = text(data, "action", 32)
            require(action in providers.MESSAGE_ACTIONS)
            source_folder, raw_id = parse_folder_message_id(mid)
            require(
                (action == "not_spam" and source_folder == "spam")
                or (action == "mark_spam" and source_folder == "inbox")
                or (action == "trash" and source_folder in ("inbox", "spam"))
            )
            new_raw_id = providers.move_message(account.data, raw_id, source_folder, action)
            target_folder = {"not_spam": "inbox", "mark_spam": "spam", "trash": None}[action]
            return {"removed": mid, "action": action, "sourceFolder": source_folder,
                    "targetFolder": target_folder,
                    "newId": folder_message_id(target_folder, new_raw_id) if target_folder and new_raw_id else None,
                    "refreshTarget": bool(target_folder and not new_raw_id)}
        if path == "/api/inbox":
            more = data.get("more", False)
            folder = data.get("folder", "inbox")
            require(folder in REMOTE_FOLDERS)
            # A page reload loses the browser's in-memory list. Each tab must
            # therefore advance its own history, even when sharing a login cookie.
            view = text(data, "viewId", 128) if "viewId" in data else "default"
            view_key = view if folder == "inbox" else (view, folder)
            progress = account.views.get(view_key) or InboxProgress()
            mail = progress.fetch(account.data, more, folder=folder)
            messages = [public_message(m, key, folder=folder) for m in mail]
            with session.lock:
                require(session.accounts.get(key) is account, "账号已断开。", 404)
            partial = progress.accept(mail, more)
            account.views.pop(view_key, None)
            account.views[view_key] = progress
            if len(account.views) > 48:
                del account.views[next(iter(account.views))]
            return {"messages": messages, "partial": partial, "hasMore": bool(progress.cursor),
                    **({"folder": folder} if folder != "inbox" else {})}
        providers.send_mail(account.data, *envelope(data))
        return {}


class LocalServer(ThreadingHTTPServer):
    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = f"http://localhost:{self.server_port}"
        self.callback = self.origin + "/oauth/callback"
        self.sessions = {}
        self.lock = threading.Lock()
        self.last_cleanup = time.monotonic()

    def service_actions(self):
        now = time.monotonic()
        if now - self.last_cleanup < 30:
            return
        self.last_cleanup = now
        with self.lock:
            for sid, session in list(self.sessions.items()):
                if now - session.last_used > SESSION_TTL:
                    del self.sessions[sid]

    def handle_error(self, request, client_address):
        # Never print request paths, OAuth queries or third-party error text.
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, content=b"", mime="application/json", **headers):
        if isinstance(content, dict):
            content = json.dumps(content, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + ("; charset=utf-8" if not mime.startswith("image/") else ""))
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                         "form-action 'self'; frame-ancestors 'none'")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def session(self, create=False):
        cookies = SimpleCookie()
        cookies.load(self.headers.get("Cookie", ""))
        sid = cookies[COOKIE].value if COOKIE in cookies else None
        with self.server.lock:
            now = time.monotonic()
            session = self.server.sessions.get(sid)
            if session and now - session.last_used <= SESSION_TTL:
                session.last_used = now
                return session, {}
            require(create, "会话已过期。请刷新页面，重新连接邮箱。", 401)
            sid = secrets.token_urlsafe(32)
            session = self.server.sessions[sid] = Session()
            return session, {"Set-Cookie": f"{COOKIE}={sid}; Path=/; HttpOnly; SameSite=Lax"}

    def dispatch(self):
        try:
            if (self.command == "GET" and self.path == "/"
                    and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"):
                return self.respond(303, mime="text/plain", Location=self.server.origin + "/")
            require(f"http://{self.headers.get('Host')}" == self.server.origin,
                    "请使用启动时显示的 localhost 地址。", 403)
            url = urlsplit(self.path)
            require(not url.scheme and not url.netloc, status=403)
            if self.command == "GET" and url.path == "/oauth/callback":
                return self.callback(url.query)
            if url.path.startswith("/api/"):
                require(self.headers.get("X-Foldmail") == "1", status=403)
                origin = self.headers.get("Origin")
                require(origin == self.server.origin or (self.command == "GET" and origin is None), status=403)
                if self.command == "GET" and url.path == "/api/session":
                    session, headers = self.session(create=True)
                    with session.lock:
                        accounts = [public_account(a.data) for a in session.accounts.values()]
                    return self.respond(200, {"accounts": accounts, "viewId": secrets.token_urlsafe(12),
                                              "oauth": {p: providers.configured(p) for p in OAUTH}},
                                        **headers)
                require(self.command == "POST", status=405)
                require(self.headers.get_content_type() == "application/json", status=415)
                length = int(self.headers.get("Content-Length", "0"))
                require(0 < length <= 512 * 1024, "邮件或请求过大。请缩短内容。", 413)
                data = json.loads(self.rfile.read(length))
                require(isinstance(data, dict))
                session, _ = self.session()
                return self.respond(200, self.api(url.path, data, session))
            require(self.command == "GET", status=405)
            path = unquote(url.path)
            target = (PUBLIC / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
            require(target.is_relative_to(PUBLIC) and target.suffix in MIME and target.is_file(),
                    "文件不存在。", 404)
            return self.respond(200, target.read_bytes(), MIME[target.suffix])
        except RequestError as exc:
            self.respond(exc.status, {"error": str(exc)})
        except providers.ProviderError as exc:
            self.respond(502, {"error": str(exc)})
        except (ValueError, UnicodeError):
            self.respond(400, {"error": "无法识别请求内容。"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.respond(500, {"error": "操作未完成。请检查连接和授权状态。"})

    do_GET = do_POST = dispatch

    def api(self, path, data, session):
        if path == "/api/oauth":
            provider = text(data, "provider", 20)
            require(provider in OAUTH and providers.configured(provider), "请先配置此服务商的 OAuth 应用。")
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
            url = providers.auth_url(provider, self.server.callback, state, verifier)
            with session.lock:
                session.pending.clear()
                session.pending[state] = (time.monotonic(), provider, verifier)
            return {"url": url}
        return mail_action(path, data, session)

    def callback(self, query):
        result = "invalid"
        try:
            session, _ = self.session()
            params = parse_qs(query, max_num_fields=32)
            with session.lock:
                token = session.pending.pop(params.get("state", [""])[0], None)
            if token and time.monotonic() - token[0] < OAUTH_TTL:
                _, provider, verifier = token
                result = "cancelled"
                if "code" in params and "error" not in params:
                    account = providers.exchange(provider, self.server.callback, params["code"][0], verifier)
                    session.add(account)
                    result = "connected"
        except RequestError as exc:
            result = "duplicate" if exc.status == 409 else "invalid"
        except Exception:
            result = "failed"
        self.respond(303, mime="text/plain", Location="/?auth=" + result)


def make_server(port=8765):
    return LocalServer(port)


def load_config(config=ROOT / ".env", *, managed=None):
    """Parse before applying. An explicit reload replaces only file-managed values."""
    if managed is None and not config.is_file():
        return
    allowed = {"GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "MICROSOFT_CLIENT_ID", "MICROSOFT_CLIENT_SECRET"}
    values = {}
    for line in config.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        key = key.strip()
        if sep and key in allowed:
            if "\0" in value:
                raise ValueError("配置包含无效字符。")
            values[key] = value.strip().strip("\"'")
    owned = managed if managed is not None else set()
    with providers.OAUTH_CONFIG_LOCK:
        for key in owned - values.keys():
            os.environ.pop(key, None)
        owned.intersection_update(values)
        for key, value in values.items():
            if key in owned or not os.environ.get(key):
                os.environ[key] = value
                owned.add(key)


def main():
    parser = argparse.ArgumentParser(description="Foldmail 本机邮箱")
    parser.add_argument("--open", action="store_true", help="在默认浏览器中打开 Foldmail")
    args = parser.parse_args()
    load_config()
    try:
        server = make_server()
    except OSError as exc:
        raise SystemExit("无法监听本机 8765 端口。请检查 Foldmail 是否已启动。") from exc
    with server:
        print(f"Foldmail 已启动。请打开 {server.origin}/\n按 Ctrl+C 停止服务并清除本次会话。", flush=True)
        if args.open:
            import webbrowser
            webbrowser.open(server.origin + "/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
