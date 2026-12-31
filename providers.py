"""Foldmail 服务商适配器（仅 Python 标准库）。

支持 Google Gmail API、Microsoft Graph OAuth 接入，以及 QQ、网易 163、iCloud
的固定服务器授权码接入。所有凭据只保存在调用方提供的内存字典中。
"""

import base64
import codecs
import hashlib
import http.client
import imaplib
import json
import os
import re
import smtplib
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from email import policy
from email.header import decode_header
from email.headerregistry import Address
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from mail_content import MAX_BODY_CHARS, extract_html, valid_attachments, valid_blocks

OAUTH_PROVIDERS = ("gmail", "outlook")
OAUTH_CONFIG_LOCK = threading.Lock()
PASSWORD_PROVIDERS = ("qq", "163", "icloud")
ALL_PROVIDERS = OAUTH_PROVIDERS + PASSWORD_PROVIDERS
REMOTE_FOLDERS = ("inbox", "sent", "spam")
MESSAGE_ACTIONS = ("not_spam", "mark_spam", "trash")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
MICROSOFT_AUTH_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
MICROSOFT_TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
FOLDMAIL_MICROSOFT_CLIENT_ID = "932cd398-ea7a-4a1d-aac4-fa1d9491e903"
FOLDMAIL_GOOGLE_CLIENT_ID = (
    "729164748811-d0cjkgcdfdgjpegtjqfa2sf549kla9gq.apps.googleusercontent.com"
)

GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.modify "
    "https://www.googleapis.com/auth/gmail.send"
)
GOOGLE_SCOPES = "openid email " + GMAIL_SCOPES
MICROSOFT_SCOPES = (
    "offline_access openid email "
    "https://graph.microsoft.com/Mail.ReadWrite "
    "https://graph.microsoft.com/Mail.Send"
)

GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"

AUTH_URLS = {"gmail": GOOGLE_AUTH_URL, "outlook": MICROSOFT_AUTH_URL}
TOKEN_URLS = {"gmail": GOOGLE_TOKEN_URL, "outlook": MICROSOFT_TOKEN_URL}
SCOPES = {"gmail": GOOGLE_SCOPES, "outlook": MICROSOFT_SCOPES}
USERINFO_URLS = {
    "gmail": "https://openidconnect.googleapis.com/v1/userinfo",
    "outlook": "https://graph.microsoft.com/oidc/userinfo",
}

# 固定服务器，绝不读取账号中的主机字段。
IMAP_SERVERS = {
    "gmail": ("imap.gmail.com", 993),
    "qq": ("imap.qq.com", 993),
    "163": ("imap.163.com", 993),
    "icloud": ("imap.mail.me.com", 993),
}
SMTP_SERVERS = {
    "gmail": ("smtp.gmail.com", 465, "ssl"),
    "qq": ("smtp.qq.com", 465, "ssl"),
    "163": ("smtp.163.com", 465, "ssl"),
    "icloud": ("smtp.mail.me.com", 587, "starttls"),
}

HTTP_TIMEOUT = 20
IMAP_TIMEOUT = 20
SMTP_TIMEOUT = 20

MAX_FETCH_BYTES = 256 * 1024
MAX_HTTP_BYTES = 8 * 1024 * 1024
MAX_MESSAGE_HTTP_BYTES = 2 * 1024 * 1024
TOKEN_MAX_BYTES = 256 * 1024

_EMAIL_RE = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)


class ProviderError(Exception):
    """只携带可安全公开的短中文提示。"""


class InboxPage(list):
    """List-compatible page. Its continuation stays in the backend."""

    def __init__(self, messages, cursor=None, *, source="", warning="", received=None):
        super().__init__(messages)
        self.cursor = cursor
        self.source = source
        self.warning = warning
        self.received = received


def _continuation(value, previous):
    if value is None:
        return None
    if not isinstance(value, str) or not 0 < len(value) <= 16384 or value == previous:
        raise ProviderError("分页信息无效，请刷新收件箱。")
    return value


class _Unauthorized(Exception):
    pass


class _TooLarge(Exception):
    pass


class _OversizedMessage(ProviderError):
    pass


class _Forbidden(ProviderError):
    pass


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def is_valid_email(value):
    if not isinstance(value, str):
        return False
    if not value or len(value) > 254 or not value.isascii():
        return False
    if not _EMAIL_RE.fullmatch(value):
        return False
    local = value.split("@", 1)[0]
    if len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    return True


def _clean_header(value):
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\r?\n[ \t]*", " ", value)
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    return " ".join(text.split())


def _decode_bytes(data, charset=None):
    if not data:
        return ""
    if isinstance(charset, str) and charset:
        try:
            name = codecs.lookup(charset).name
            # Many Chinese mail clients label GBK body text as GB2312.
            if name in {"gb2312", "gbk"}:
                name = "gb18030"
            return data.decode(name)
        except (LookupError, TypeError, UnicodeError, ValueError):
            pass
    for enc in ("utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _decode_rfc2047(value):
    if not isinstance(value, str) or not value:
        return ""
    if "=?" not in value:
        return value
    try:
        parts = decode_header(value)
    except Exception:
        return value
    chunks = []
    for data, charset in parts:
        if isinstance(data, bytes):
            chunks.append(_decode_bytes(data, charset if isinstance(charset, str) else None))
        elif isinstance(data, str):
            chunks.append(data)
    return "".join(chunks)


def _iso_utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _parse_date_header(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = parsedate_to_datetime(value)
    except Exception:
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return dt.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None


def _parse_iso_datetime(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_addresses(value):
    if not isinstance(value, str) or not value.strip():
        return []
    try:
        pairs = getaddresses([value])
    except Exception:
        return []
    result = []
    for name, addr in pairs:
        name = _clean_header(name)
        addr = _clean_header(addr)
        if name or addr:
            result.append((name, addr))
    return result


def _parse_from_value(value):
    pairs = _parse_addresses(value)
    if pairs:
        return pairs[0]
    return "", _clean_header(value)


def _format_address_list(pairs):
    items = []
    for name, addr in pairs:
        if name and addr and name.casefold() != addr.casefold():
            items.append(f"{name} <{addr}>")
        elif addr:
            items.append(addr)
        elif name:
            items.append(name)
    return ", ".join(items)


def _parse_to_value(value):
    pairs = _parse_addresses(value)
    if pairs:
        return _format_address_list(pairs)
    return _clean_header(value)


def _clean_plain_text(value):
    if not isinstance(value, str):
        return ""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()


def _pick_body(plain_parts, html_parts):
    plain = "\n\n".join(t for t in (_clean_plain_text(p) for p in plain_parts) if t)
    if plain:
        return plain[:MAX_BODY_CHARS], []
    return extract_html("\n<br>\n".join(html_parts))


def _attachment_entry(name, ctype="", size=0):
    cleaned = _clean_header(_decode_rfc2047(name)) if isinstance(name, str) else ""
    cleaned = cleaned.strip()[:255]
    if not cleaned:
        return None
    mime = _clean_header(ctype).lower()[:128] if isinstance(ctype, str) else ""
    try:
        byte_size = int(size) if size is not None and not isinstance(size, bool) else 0
    except (TypeError, ValueError):
        byte_size = 0
    if byte_size < 0 or byte_size > 2 * 1024 * 1024 * 1024:
        byte_size = 0
    return {"name": cleaned, "type": mime or "application/octet-stream", "size": byte_size}


def _message_record(account_id, msg_id, from_name, from_email, to, subject,
                    body, dt, unread, starred, blocks=None, folder="inbox", attachments=None):
    return {
        "id": str(msg_id),
        "accountId": str(account_id),
        "fromName": from_name,
        "fromEmail": from_email,
        "to": to,
        "subject": subject,
        "body": body,
        **({"bodyBlocks": blocks} if blocks else {}),
        **({"attachments": attachments} if attachments else {}),
        "date": _iso_utc(dt),
        "unread": bool(unread),
        "starred": bool(starred),
        "folder": folder,
    }


_PUBLIC_FIELDS = (
    "id", "accountId", "fromName", "fromEmail", "to", "date", "body",
    "subject", "unread", "starred", "folder",
)
_PUBLIC_FIELD_SET = frozenset(_PUBLIC_FIELDS)


def _account_id(account):
    value = account.get("id")
    return "" if value is None or value == "" else str(value)


def _valid_cached_record(item, account_id, folder="inbox"):
    if not isinstance(item, dict) or item.keys() - {"bodyBlocks", "attachments"} != _PUBLIC_FIELD_SET:
        return False
    if "bodyBlocks" in item and not valid_blocks(item["bodyBlocks"]):
        return False
    if "attachments" in item and not valid_attachments(item["attachments"]):
        return False
    for key in (
        "id", "accountId", "fromName", "fromEmail", "to", "date", "body",
        "subject", "folder",
    ):
        if not isinstance(item.get(key), str):
            return False
    if not isinstance(item.get("unread"), bool) or not isinstance(item.get("starred"), bool):
        return False
    if not account_id or item["accountId"] != account_id or item["folder"] != folder:
        return False
    if not item["id"]:
        return False
    try:
        if _parse_iso_datetime(item["date"]) is None:
            return False
    except Exception:
        return False
    return True


def _cached_records(cached, account_id, folder="inbox"):
    records = {}
    if not isinstance(cached, (list, tuple)) or not account_id:
        return records
    for item in cached:
        if not _valid_cached_record(item, account_id, folder):
            continue
        if item["id"] not in records:
            records[item["id"]] = item
    return records


def _reuse_cached_record(item, unread, starred):
    record = {key: item[key] for key in _PUBLIC_FIELDS}
    if "bodyBlocks" in item:
        record["bodyBlocks"] = item["bodyBlocks"]
    if "attachments" in item:
        record["attachments"] = item["attachments"]
    record["unread"] = bool(unread)
    record["starred"] = bool(starred)
    return record


# ---------------------------------------------------------------------------
# HTTP 与 OAuth
# ---------------------------------------------------------------------------

def _http_status_message(code):
    if code == 401:
        return "授权已过期，请重新连接邮箱"
    if code == 403:
        return "邮箱服务拒绝了本次请求，请检查授权权限"
    if code == 404:
        return "未找到相关邮件"
    if code == 429:
        return "请求过于频繁，请稍后重试"
    if code >= 500:
        return "邮件服务暂时不可用，请稍后重试"
    return "邮件服务请求失败，请稍后重试"


def _read_limited(resp, max_bytes):
    chunks = []
    total = 0
    while True:
        want = min(65536, max_bytes + 1 - total)
        if want <= 0:
            break
        chunk = resp.read(want)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            raise _TooLarge()
    return b"".join(chunks)


def _http_json(url, *, data=None, headers=None, method=None, max_bytes=MAX_HTTP_BYTES, reader=None):
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = Request(url, data=data, headers=hdrs, method=method)
    try:
        if reader is not None:
            raw = reader.read(req, max_bytes)
        else:
            with urlopen(req, timeout=HTTP_TIMEOUT) as resp:
                raw = _read_limited(resp, max_bytes)
    except HTTPError as exc:
        code = getattr(exc, "code", 0)
        try:
            exc.close()
        except Exception:
            pass
        if code == 401:
            raise _Unauthorized() from None
        if code == 403:
            raise _Forbidden(_http_status_message(code)) from None
        raise ProviderError(_http_status_message(code)) from None
    except ssl.SSLError:
        raise ProviderError("安全连接失败，请稍后重试") from None
    except (URLError, TimeoutError, OSError, http.client.HTTPException):
        raise ProviderError("无法连接邮件服务，请检查网络") from None
    if not raw:
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ProviderError("邮件服务返回了无法解析的数据") from None
    if not isinstance(parsed, dict):
        raise ProviderError("邮件服务返回了无法解析的数据")
    return parsed


def _oauth_client(provider, google_desktop=False):
    if provider not in OAUTH_PROVIDERS:
        raise ProviderError("该邮箱服务不支持 OAuth 登录")
    if google_desktop:
        if provider != "gmail":
            raise ProviderError("该邮箱服务不支持内置登录")
        return FOLDMAIL_GOOGLE_CLIENT_ID, ""
    prefix = "GOOGLE" if provider == "gmail" else "MICROSOFT"
    # A background refresh must see the ID and secret from the same revision.
    with OAUTH_CONFIG_LOCK:
        client_id = os.environ.get(prefix + "_CLIENT_ID", "").strip()
        client_secret = os.environ.get(prefix + "_CLIENT_SECRET", "").strip()
    # Foldmail is a public PKCE client. Never attach a leftover Web client secret.
    if provider == "outlook" and (not client_id or client_id.lower() == FOLDMAIL_MICROSOFT_CLIENT_ID):
        return FOLDMAIL_MICROSOFT_CLIENT_ID, ""
    # The built-in desktop ID is not a Web client; never pair it with an env secret.
    if provider == "gmail" and client_id.lower() == FOLDMAIL_GOOGLE_CLIENT_ID:
        raise ProviderError("尚未配置 OAuth 应用")
    if not client_id or (provider == "gmail" and not client_secret):
        raise ProviderError("尚未配置 OAuth 应用")
    return client_id, client_secret


def configured(provider):
    if not isinstance(provider, str):
        return False
    if provider in PASSWORD_PROVIDERS:
        return True
    try:
        _oauth_client(provider)
        return True
    except ProviderError:
        return False


def _validate_redirect_uri(redirect_uri):
    if not isinstance(redirect_uri, str) or not redirect_uri or len(redirect_uri) > 2048:
        raise ProviderError("回调地址无效")
    if any(c in redirect_uri for c in "\r\n\x00"):
        raise ProviderError("回调地址无效")
    try:
        parts = urlsplit(redirect_uri)
        host = parts.hostname
    except ValueError:
        raise ProviderError("回调地址无效") from None
    if parts.scheme not in ("http", "https") or host not in ("127.0.0.1", "localhost", "::1"):
        raise ProviderError("回调地址无效")
    if parts.username or parts.password or parts.fragment:
        raise ProviderError("回调地址无效")


def _validate_state(state):
    if not isinstance(state, str) or not state or len(state) > 256:
        raise ProviderError("登录请求无效")
    if any(ord(c) < 33 or ord(c) > 126 for c in state):
        raise ProviderError("登录请求无效")


def _validate_verifier(verifier):
    if not isinstance(verifier, str) or not (43 <= len(verifier) <= 128):
        raise ProviderError("登录请求无效")
    if not re.fullmatch(r"[A-Za-z0-9\-._~]+", verifier):
        raise ProviderError("登录请求无效")


def _pkce_challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def auth_url(provider, redirect_uri, state, verifier, google_desktop=False):
    if provider not in OAUTH_PROVIDERS:
        raise ProviderError("该邮箱服务不支持 OAuth 登录")
    client_id, _ = _oauth_client(provider, google_desktop)
    _validate_redirect_uri(redirect_uri)
    _validate_state(state)
    _validate_verifier(verifier)
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GMAIL_SCOPES if google_desktop else SCOPES[provider],
        "state": state,
        "code_challenge": _pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    if provider == "gmail":
        params["access_type"] = "offline"
        params["prompt"] = "consent"
    else:
        params["response_mode"] = "query"
    return AUTH_URLS[provider] + "?" + urlencode(params)


def _token_request(provider, form, error_message):
    data = urlencode(form).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        return _http_json(
            TOKEN_URLS[provider],
            data=data,
            headers=headers,
            method="POST",
            max_bytes=TOKEN_MAX_BYTES,
        )
    except (ProviderError, _Unauthorized, _TooLarge):
        raise ProviderError(error_message) from None


def _jwt_claims(token):
    if not isinstance(token, str):
        return {}
    try:
        parts = token.split(".")
        if len(parts) < 2 or not parts[1]:
            return {}
        seg = parts[1].replace("-", "+").replace("_", "/")
        seg += "=" * (-len(seg) % 4)
        raw = base64.b64decode(seg)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _id_token_email(token):
    claims = _jwt_claims(token)
    for key in ("email", "preferred_username", "upn"):
        value = claims.get(key)
        if isinstance(value, str):
            value = value.strip()
            if is_valid_email(value):
                return value
    return ""


def _fetch_userinfo_email(provider, access_token):
    url = USERINFO_URLS.get(provider)
    if not url or not access_token:
        return ""
    try:
        data = _http_json(
            url,
            headers={"Authorization": "Bearer " + access_token},
            method="GET",
            max_bytes=TOKEN_MAX_BYTES,
        )
    except (ProviderError, _Unauthorized, _TooLarge):
        return ""
    for key in ("email", "preferred_username", "upn", "mail"):
        value = data.get(key)
        if isinstance(value, str):
            value = value.strip()
            if is_valid_email(value):
                return value
    return ""


def _to_int(value, default):
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def exchange(provider, redirect_uri, code, verifier, google_desktop=False):
    if provider not in OAUTH_PROVIDERS:
        raise ProviderError("该邮箱服务不支持 OAuth 登录")
    client_id, client_secret = _oauth_client(provider, google_desktop)
    _validate_redirect_uri(redirect_uri)
    _validate_verifier(verifier)
    if not isinstance(code, str) or not code or len(code) > 4096:
        raise ProviderError("登录授权失败，请重新连接邮箱")
    if any(c in code for c in "\r\n\x00"):
        raise ProviderError("登录授权失败，请重新连接邮箱")
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    payload = _token_request(provider, form, "登录授权失败，请重新连接邮箱")
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise ProviderError("登录授权失败，请重新连接邮箱")
    refresh_token = payload.get("refresh_token")
    if not isinstance(refresh_token, str):
        refresh_token = ""
    if google_desktop:
        # An omitted scope denotes the originally requested grant (RFC 6749 §5.1).
        granted = payload.get("scope", GMAIL_SCOPES)
        if not isinstance(granted, str) or not set(GMAIL_SCOPES.split()).issubset(granted.split()):
            raise ProviderError("请在 Google 授权页允许读取和发送邮件，然后重试。")
        try:
            email = _gmail_profile_email(access_token)
        except _Unauthorized:
            raise ProviderError("授权已过期，请重新连接邮箱") from None
    else:
        email = _id_token_email(payload.get("id_token"))
        if not email:
            email = _fetch_userinfo_email(provider, access_token)
    if not is_valid_email(email):
        raise ProviderError("无法获取邮箱地址，请重新连接邮箱")
    token_type = payload.get("token_type")
    profile = {
        "provider": provider,
        "email": email,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": time.time() + max(_to_int(payload.get("expires_in"), 3600), 0),
        "token_type": token_type if isinstance(token_type, str) and token_type else "Bearer",
    }
    if google_desktop:
        profile["google_auth"] = "desktop"
    return profile


def _google_token_valid(token):
    return (
        isinstance(token, str)
        and 0 < len(token) <= 8192
        and all(33 <= ord(c) <= 126 for c in token)
    )


def _gmail_profile_email(token):
    if not _google_token_valid(token):
        raise ProviderError("登录授权失败，请重新连接邮箱")
    try:
        data = _http_json(
            GMAIL_API_BASE + "/profile",
            headers={"Authorization": "Bearer " + token},
            method="GET",
            max_bytes=TOKEN_MAX_BYTES,
        )
    except _TooLarge:
        raise ProviderError("邮件服务返回了无法解析的数据") from None
    email = data.get("emailAddress")
    if not isinstance(email, str) or not is_valid_email(email.strip()):
        raise ProviderError("邮件服务返回了无法解析的数据")
    return email.strip()


def _verified_android_profile(token, expected_email):
    if not isinstance(expected_email, str) or not is_valid_email(expected_email.strip()):
        raise ProviderError("邮箱地址格式不正确")
    email = _gmail_profile_email(token)
    if email.lower() != expected_email.strip().lower():
        raise ProviderError("Google 账号与当前邮箱不一致，请重新连接邮箱")
    return {
        "provider": "gmail",
        "email": email,
        "access_token": token,
        "expires_at": time.time() + 3600,
        "token_type": "Bearer",
        "google_auth": "android",
    }


def google_android_profile(token, expected_email):
    try:
        return _verified_android_profile(token, expected_email)
    except _Unauthorized:
        raise ProviderError("授权已过期，请重新连接邮箱") from None


def _android_request_token(account, email, stale):
    callback = account.get("_google_token")
    if not callable(callback):
        raise ProviderError("授权已过期，请重新连接邮箱")
    try:
        token = callback(email, stale)
    except ProviderError:
        raise
    except Exception:
        raise ProviderError("授权已过期，请重新连接邮箱") from None
    if not _google_token_valid(token):
        raise ProviderError("授权已过期，请重新连接邮箱")
    return token


def _android_access_token(account, force):
    email = account.get("email")
    if not isinstance(email, str) or not is_valid_email(email):
        raise ProviderError("账号凭据不完整，请重新连接邮箱")
    token = account.get("access_token")
    if not force and isinstance(token, str) and token:
        expires_at = account.get("expires_at")
        try:
            exp = float(expires_at)
        except (TypeError, ValueError):
            exp = 0.0
        if exp > 0 and time.time() < exp - 60:
            return token
    stale = token if force and isinstance(token, str) and token else ""
    if force:
        account.pop("access_token", None)
        account["expires_at"] = 0
    retry = not force
    while True:
        new_token = _android_request_token(account, email, stale)
        try:
            profile = _verified_android_profile(new_token, email)
        except _Unauthorized:
            if not retry:
                raise ProviderError("授权已过期，请重新连接邮箱") from None
            retry = False
            # Clear this exact rejected token from the Play services cache.
            stale = new_token
            account.pop("access_token", None)
            account["expires_at"] = 0
            continue
        account["access_token"] = new_token
        account["expires_at"] = profile["expires_at"]
        return new_token


def _get_access_token(account, force=False):
    provider = account.get("provider")
    if provider not in OAUTH_PROVIDERS:
        raise ProviderError("不支持的邮箱服务")
    if provider == "gmail" and account.get("google_auth") == "android":
        return _android_access_token(account, force)
    token = account.get("access_token")
    if not force and isinstance(token, str) and token:
        expires_at = account.get("expires_at")
        try:
            exp = float(expires_at)
        except (TypeError, ValueError):
            exp = 0.0
        if exp <= 0 or time.time() < exp - 60:
            return token
    refresh_token = account.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise ProviderError("授权已过期，请重新连接邮箱")
    google_desktop = provider == "gmail" and account.get("google_auth") == "desktop"
    client_id, client_secret = _oauth_client(provider, google_desktop)
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
    }
    if client_secret:
        form["client_secret"] = client_secret
    payload = _token_request(provider, form, "授权已过期，请重新连接邮箱")
    new_token = payload.get("access_token")
    if not isinstance(new_token, str) or not new_token:
        raise ProviderError("授权已过期，请重新连接邮箱")
    account["access_token"] = new_token
    account["expires_at"] = time.time() + max(_to_int(payload.get("expires_in"), 3600), 0)
    new_refresh = payload.get("refresh_token")
    if isinstance(new_refresh, str) and new_refresh:
        account["refresh_token"] = new_refresh
    return new_token


def _api(account, method, url, payload=None, headers=None, max_bytes=MAX_HTTP_BYTES, *, reader=None):
    for attempt in (0, 1):
        token = _get_access_token(account, force=bool(attempt))
        hdrs = {"Authorization": "Bearer " + token}
        if headers:
            hdrs.update(headers)
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            hdrs["Content-Type"] = "application/json; charset=utf-8"
        try:
            return _http_json(
                url, data=data, headers=hdrs, method=method, max_bytes=max_bytes, reader=reader
            )
        except _Unauthorized:
            if attempt:
                raise ProviderError("授权已过期，请重新连接邮箱") from None
        except _TooLarge:
            raise _OversizedMessage("单封邮件内容过大") from None
    raise ProviderError("授权已过期，请重新连接邮箱")


# ---------------------------------------------------------------------------
# 密码 / 授权码接入（IMAP + SMTP，固定主机与 TLS）
# ---------------------------------------------------------------------------

def _password_credentials(account):
    email = account.get("email")
    password = account.get("password")
    if not isinstance(email, str) or not is_valid_email(email):
        raise ProviderError("账号凭据不完整，请重新连接邮箱")
    if not isinstance(password, str) or not password:
        raise ProviderError("账号凭据不完整，请重新连接邮箱")
    return email, password


def _imap_close(imap):
    try:
        imap.logout()
    except Exception:
        pass


def _imap_send_id(imap):
    try:
        imap.xatom(
            "ID", '("name" "Foldmail" "version" "1.0" "vendor" "Foldmail")'
        )
    except imaplib.IMAP4.error:
        # Some servers decline the optional RFC 2971 extension.
        pass


def _imap_login(provider, email, password):
    host, port = IMAP_SERVERS[provider]
    try:
        imap = imaplib.IMAP4_SSL(
            host, port, ssl_context=ssl.create_default_context(), timeout=IMAP_TIMEOUT
        )
    except (imaplib.IMAP4.error, ssl.SSLError, OSError, ValueError):
        raise ProviderError("无法连接邮箱服务，请检查网络") from None
    try:
        typ, _ = imap.login(email, password)
        if typ != "OK":
            raise imaplib.IMAP4.error("login failed")
        if provider == "163":
            _imap_send_id(imap)
        return imap
    except imaplib.IMAP4.error:
        _imap_close(imap)
        raise ProviderError("邮箱地址或授权码不正确") from None
    except (ssl.SSLError, OSError):
        _imap_close(imap)
        raise ProviderError("邮箱服务连接中断，请稍后重试") from None


def _smtp_close(smtp):
    try:
        smtp.quit()
    except Exception:
        pass


def _smtp_open(provider):
    host, port, mode = SMTP_SERVERS[provider]
    ctx = ssl.create_default_context()
    try:
        if mode == "ssl":
            return smtplib.SMTP_SSL(host, port, context=ctx, timeout=SMTP_TIMEOUT)
        smtp = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT)
        try:
            smtp.ehlo()
            smtp.starttls(context=ctx)
            smtp.ehlo()
        except (smtplib.SMTPException, ssl.SSLError, OSError):
            _smtp_close(smtp)
            raise
        return smtp
    except (smtplib.SMTPException, ssl.SSLError, OSError, ValueError):
        raise ProviderError("无法连接邮件发送服务，请检查网络") from None


def _smtp_login(provider, email, password):
    smtp = _smtp_open(provider)
    try:
        try:
            smtp.login(email, password)
        except smtplib.SMTPAuthenticationError:
            raise ProviderError("邮箱地址或授权码不正确") from None
        except (smtplib.SMTPException, ssl.SSLError, OSError):
            raise ProviderError("邮件发送服务登录失败，请稍后重试") from None
    except BaseException:
        _smtp_close(smtp)
        raise
    return smtp


def connect_password(provider, email, password):
    if provider == "gmail":
        if not isinstance(password, str) or not re.fullmatch(r"[a-zA-Z]{16}", password.replace(" ", "")):
            raise ProviderError("请使用 Google 生成的 16 位应用专用密码")
        password = password.replace(" ", "")
    elif provider not in PASSWORD_PROVIDERS:
        raise ProviderError("该邮箱服务不支持授权码登录")
    if not isinstance(email, str):
        raise ProviderError("邮箱地址格式不正确")
    email = email.strip()
    if not is_valid_email(email):
        raise ProviderError("邮箱地址格式不正确")
    if (
        not isinstance(password, str)
        or not password
        or len(password) > 512
        or any(c in password for c in "\r\n\x00")
    ):
        raise ProviderError("授权码或应用专用密码格式不正确")
    imap = _imap_login(provider, email, password)
    _imap_close(imap)
    # 部分授权码账号不能登录 SMTP；收信只需 IMAP，首次发信时再验证 SMTP。
    return {"provider": provider, "email": email, "password": password}


# ---------------------------------------------------------------------------
# IMAP 读取与 MIME 解析
# ---------------------------------------------------------------------------

def _part_bytes(part):
    try:
        data = part.get_payload(decode=True)
    except Exception:
        data = None
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    try:
        raw = part.get_payload()
    except Exception:
        return b""
    if isinstance(raw, str):
        try:
            cte = (part.get("Content-Transfer-Encoding") or "").strip().lower()
        except Exception:
            cte = ""
        if cte == "base64":
            cleaned = re.sub(r"[^A-Za-z0-9+/=]", "", raw).rstrip("=")
            try:
                return base64.b64decode(cleaned + "=" * (-len(cleaned) % 4))
            except Exception:
                return b""
        return raw.encode("utf-8", "replace")
    return b""


def _part_text(part):
    charset = None
    try:
        charset = part.get_content_charset()
    except Exception:
        charset = None
    return _decode_bytes(_part_bytes(part), charset)


def _header_text(msg, name):
    try:
        raw = msg.get(name)
    except Exception:
        return ""
    if raw is None:
        return ""
    try:
        text = str(raw)
    except Exception:
        return ""
    return _clean_header(_decode_rfc2047(text))


def _content_id(value):
    return value.strip().strip("<>").casefold() if isinstance(value, str) else ""


def _parse_raw_message(raw, msg_id, account_id, flags, sources=None, folder="inbox", truncated=False):
    msg = None
    for pol in (policy.default, policy.compat32):
        try:
            msg = BytesParser(policy=pol).parsebytes(raw)
            break
        except Exception:
            msg = None
    if msg is None:
        now = datetime.now(timezone.utc)
        return _message_record(
            account_id, msg_id, "", "", "", "", "", now, True, False, folder=folder
        )
    subject = _header_text(msg, "Subject")
    from_name, from_email = _parse_from_value(_header_text(msg, "From"))
    to_text = _parse_to_value(_header_text(msg, "To"))
    dt = _parse_date_header(_header_text(msg, "Date")) or datetime.now(timezone.utc)
    plain_parts = []
    html_parts = []
    inline = {}
    attachments = []
    try:
        parts = list(msg.walk())
    except Exception:
        parts = [msg]
    for part in parts:
        try:
            if part.is_multipart():
                continue
            try:
                disp = (part.get_content_disposition() or "").lower()
            except Exception:
                disp = ""
            try:
                filename = part.get_filename()
            except Exception:
                filename = None
            cid = _content_id(_header_text(part, "Content-ID"))
            if sources is not None and part.get_content_maintype() == "image" and len(inline) < 64:
                if cid:
                    inline[cid] = base64.b64encode(_part_bytes(part)).decode("ascii")
            is_inline_cid = part.get_content_maintype() == "image" and bool(cid) and disp != "attachment"
            if disp == "attachment" or filename:
                if not is_inline_cid and len(attachments) < 64:
                    try:
                        ctype = (part.get_content_type() or "application/octet-stream").lower()
                    except Exception:
                        ctype = "application/octet-stream"
                    size = 0 if truncated else len(_part_bytes(part))
                    entry = _attachment_entry(filename or "未命名附件", ctype, size)
                    if entry:
                        attachments.append(entry)
                continue
            try:
                ctype = (part.get_content_type() or "").lower()
            except Exception:
                ctype = ""
            if ctype == "text/plain":
                plain_parts.append(_part_text(part))
            elif ctype == "text/html":
                html_parts.append(_part_text(part))
        except Exception:
            continue
    body, blocks = _pick_body(plain_parts, html_parts)
    if sources is not None:
        source_entry = {"html": "\n<br>\n".join(html_parts), "inline": inline}
        if attachments:
            source_entry["attachmentsMeta"] = attachments
        sources[msg_id] = source_entry
    unread = b"\\seen" not in flags
    starred = b"\\flagged" in flags
    return _message_record(
        account_id, msg_id, from_name, from_email, to_text, subject, body,
        dt, unread, starred, blocks, folder=folder, attachments=attachments,
    )


_IMAP_FLAGS_RE = re.compile(rb"FLAGS \(([^)]*)\)", re.I)
_UIDVALIDITY_RE = re.compile(r"UIDVALIDITY\s+(\d+)", re.I)
_IMAP_LIST_RE = re.compile(r'^\(([^)]*)\)\s+(?:"((?:\\.|[^"\\])*)"|NIL)\s+(.*)$', re.I)
_IMAP_SIMPLE_ATOM_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_IMAP_SPECIAL_USE = {"sent": "\\sent", "spam": "\\junk", "trash": "\\trash"}
_IMAP_FOLDER_NAMES = {
    "sent": ("sent", "sent messages", "sent items", "sent mail", "[gmail]/sent mail", "已发送", "已发邮件"),
    "spam": ("junk", "spam", "junk e-mail", "junk email", "bulk mail", "[gmail]/spam", "垃圾邮件", "垃圾箱"),
    "trash": ("trash", "deleted", "deleted items", "deleted messages", "bin", "[gmail]/trash", "[gmail]/bin", "已删除", "已删除邮件", "废纸篓", "回收站"),
}


def _decode_imap_utf7(value):
    if not isinstance(value, str) or "&" not in value:
        return value if isinstance(value, str) else ""
    out = []
    i = 0
    length = len(value)
    while i < length:
        if value[i] != "&":
            out.append(value[i])
            i += 1
            continue
        end = value.find("-", i + 1)
        if end < 0:
            out.append(value[i:])
            break
        if end == i + 1:
            out.append("&")
        else:
            chunk = value[i + 1:end].replace(",", "/")
            chunk += "=" * (-len(chunk) % 4)
            try:
                out.append(base64.b64decode(chunk, validate=True).decode("utf-16-be"))
            except Exception:
                out.append(value[i:end + 1])
        i = end + 1
    return "".join(out)


def _imap_quote_mailbox(name):
    if not isinstance(name, str) or not name or len(name) > 512 or any(ch in name for ch in ("\r", "\n", "\x00")):
        return None
    if _IMAP_SIMPLE_ATOM_RE.fullmatch(name):
        return name
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _parse_imap_list_entry(item):
    literal = None
    if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[0], (bytes, bytearray)) and isinstance(item[1], (bytes, bytearray)):
        head = bytes(item[0]).decode("latin-1", "ignore")
        literal = bytes(item[1]).decode("latin-1", "ignore")
    elif isinstance(item, (bytes, bytearray)):
        head = bytes(item).decode("latin-1", "ignore")
    else:
        return None
    match = _IMAP_LIST_RE.match(head.strip())
    if not match:
        return None
    flags = {token.lower() for token in match.group(1).split()}
    if "\\noselect" in flags or "\\nonexistent" in flags:
        return None
    delimiter = match.group(2)
    if delimiter is not None:
        delimiter = re.sub(r"\\(.)", r"\1", delimiter)
    if literal is not None:
        raw_name = literal
    else:
        token = match.group(3).strip()
        if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
            raw_name = re.sub(r"\\(.)", r"\1", token[1:-1])
        else:
            raw_name = token
    quoted = _imap_quote_mailbox(raw_name)
    if not quoted:
        return None
    return flags, delimiter, raw_name, quoted


def _imap_resolve_folder(imap, folder):
    if folder == "inbox":
        return "INBOX"
    special = _IMAP_SPECIAL_USE.get(folder)
    names = _IMAP_FOLDER_NAMES.get(folder)
    if not special or not names:
        raise ProviderError("不支持的邮件文件夹")
    try:
        typ, listing = imap.list()
    except Exception:
        return None
    if typ != "OK" or not isinstance(listing, (list, tuple)):
        return None
    fallback = None
    for item in listing:
        parsed = _parse_imap_list_entry(item)
        if not parsed:
            continue
        flags, delimiter, raw_name, quoted = parsed
        if raw_name.upper() == "INBOX":
            continue
        if special in flags:
            return quoted
        decoded = _decode_imap_utf7(raw_name).strip().casefold()
        candidates = [decoded]
        if delimiter and delimiter in decoded:
            candidates.append(decoded.rsplit(delimiter, 1)[-1].strip())
        for rank, expected in enumerate(names):
            if expected in candidates:
                if fallback is None or rank < fallback[0]:
                    fallback = (rank, quoted)
                break
    return fallback[1] if fallback is not None else None


def _uidvalidity_from(raw):
    if isinstance(raw, bytes):
        text = raw.decode("ascii", "ignore")
    elif isinstance(raw, str):
        text = raw
    else:
        return None
    match = _UIDVALIDITY_RE.search(text)
    if match is None:
        match = re.match(r"\s*(\d+)", text)
    digits = match.group(1) if match else ""
    if not digits.isdigit() or not digits.strip("0") or len(digits) > 10:
        return None
    return digits


def _imap_uidvalidity(imap, mailbox="INBOX"):
    try:
        typ, data = imap.response("UIDVALIDITY")
    except Exception:
        typ, data = None, None
    if typ == "UIDVALIDITY" and data:
        value = _uidvalidity_from(data[0])
        if value is not None:
            return value
    try:
        typ, data = imap.status(mailbox, "(UIDVALIDITY)")
    except Exception:
        return None
    if typ != "OK" or not data:
        return None
    for chunk in data:
        value = _uidvalidity_from(chunk)
        if value is not None:
            return value
    return None


def _imap_fetch_one(imap, uid, with_body=True, limit=MAX_FETCH_BYTES):
    if with_body:
        spec = "(FLAGS BODY.PEEK[]<0.%d>)" % limit
    else:
        spec = "(FLAGS)"
    typ, data = imap.uid("FETCH", uid, spec)
    if typ != "OK" or not data:
        raise ProviderError("读取邮件失败，请稍后重试")
    raw = b""
    flags = set()
    flags_seen = False
    for item in data:
        head = None
        body = None
        if isinstance(item, tuple) and len(item) >= 2:
            head, body = item[0], item[1]
        elif isinstance(item, (bytes, bytearray)):
            head = item
        if isinstance(head, (bytes, bytearray)):
            match = _IMAP_FLAGS_RE.search(bytes(head))
            if match:
                flags_seen = True
                flags.update(token.lower() for token in match.group(1).split())
        if with_body and isinstance(body, (bytes, bytearray)):
            raw += bytes(body)
    if not flags_seen:
        raise ProviderError("读取邮件失败，请稍后重试")
    if with_body and not raw:
        raise ProviderError("读取邮件失败，请稍后重试")
    return (raw if with_body else None), flags


def _imap_page(imap, selected, validity, limit, cursor):
    # Bound SEARCH responses even on very large folders. Sequence numbers locate a
    # window, the UID boundary stays stable if new mail arrives or a message vanishes.
    try:
        end = int(selected[0])
        before = 2**32
        if cursor:
            epoch, uid, position = cursor.split(":")
            if epoch != (validity or ""):
                raise ValueError
            before, end = int(uid), min(end, int(position))
    except (ValueError, TypeError, IndexError):
        raise ProviderError("邮箱列表已变化，请刷新收件箱。") from None
    uids = []
    while end > 0 and len(uids) <= limit:
        start = max(1, end - max(2 * limit, 64) + 1)
        typ, data = imap.uid("SEARCH", None, f"{start}:{end}")
        if typ != "OK" or not isinstance(data, (list, tuple)) or not data:
            raise ProviderError("读取邮件失败，请稍后重试")
        window = []
        for chunk in data:
            if not isinstance(chunk, (bytes, bytearray)):
                raise ProviderError("读取邮件失败，请稍后重试")
            for token in bytes(chunk).split():
                if not token.isdigit() or len(token) > 10:
                    raise ProviderError("邮件标识无效，请刷新收件箱。")
                if 0 < int(token) < before:
                    window.append(token)
        uids = window + uids
        end = start - 1
    older = end + len(uids) - limit
    next_cursor = f"{validity or ''}:{uids[-limit].decode('ascii')}:{older}" if older > 0 else None
    return uids[-limit:], next_cursor


def _fetch_imap(account, limit, provider, cached=None, cursor=None, folder="inbox"):
    email, password = _password_credentials(account)
    account_id = _account_id(account)
    imap = _imap_login(provider, email, password)
    try:
        mailbox = _imap_resolve_folder(imap, folder)
        if mailbox is None:
            return InboxPage([], None, source=f"imap:{folder}:none")
        typ, selected = imap.select(mailbox, readonly=True)
        if typ != "OK":
            label = {"inbox": "收件箱", "sent": "已发送", "spam": "垃圾邮件"}.get(folder, "邮件夹")
            raise ProviderError(f"无法打开{label}")
        uidvalidity = _imap_uidvalidity(imap, mailbox)
        uids, next_cursor = _imap_page(imap, selected, uidvalidity, limit, cursor)
        cached_map = _cached_records(cached, account_id, folder) if uidvalidity else {}
        entries = []
        for uid in reversed(uids):
            uid_text = uid.decode("ascii", "replace")
            msg_id = "%s:%s" % (uidvalidity, uid_text) if uidvalidity else uid_text
            cached_record = cached_map.get(msg_id) if uidvalidity else None
            if cached_record is not None:
                _, flags = _imap_fetch_one(imap, uid, with_body=False)
                record = _reuse_cached_record(
                    cached_record,
                    b"\\seen" not in flags,
                    b"\\flagged" in flags,
                )
            else:
                raw, flags = _imap_fetch_one(imap, uid, with_body=True)
                sources = account.get("_reader_sources")
                truncated = len(raw) >= MAX_FETCH_BYTES
                record = _parse_raw_message(raw, msg_id, account_id, flags, sources, folder=folder, truncated=truncated)
                if sources is not None and truncated and msg_id in sources:
                    sources[msg_id]["partial"] = True
            dt = _parse_iso_datetime(record["date"]) or datetime.now(timezone.utc)
            try:
                uid_num = int(uid)
            except (TypeError, ValueError):
                uid_num = 0
            entries.append((dt, uid_num, record))
        entries.sort(key=lambda item: (item[0], item[1]), reverse=True)
        source = "imap:" + (uidvalidity or "") if folder == "inbox" else f"imap:{folder}:{uidvalidity or ''}"
        return InboxPage((item[2] for item in entries), next_cursor, source=source)
    except ProviderError:
        raise
    except (imaplib.IMAP4.error, ssl.SSLError, OSError):
        raise ProviderError("读取邮件失败，请稍后重试") from None
    finally:
        _imap_close(imap)


# ---------------------------------------------------------------------------
# Gmail API
# ---------------------------------------------------------------------------

def _b64url_decode(value):
    if not isinstance(value, str) or not value:
        return b""
    try:
        text = value.strip().replace("-", "+").replace("_", "/")
        text += "=" * (-len(text) % 4)
        return base64.b64decode(text, validate=False)
    except Exception:
        return b""


def _gmail_headers(payload):
    headers = {}
    if not isinstance(payload, dict):
        return headers
    for item in payload.get("headers") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if isinstance(name, str) and isinstance(value, str):
            key = name.strip().lower()
            if key and key not in headers:
                headers[key] = value
    return headers


def _gmail_header(headers, name):
    return _clean_header(_decode_rfc2047(headers.get(name, "")))


def _part_charset_from_headers(part):
    if not isinstance(part, dict):
        return None
    for item in part.get("headers") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if isinstance(name, str) and name.strip().lower() == "content-type" and isinstance(value, str):
            match = re.search(r'charset\s*=\s*"?([A-Za-z0-9._-]+)', value, re.I)
            if match:
                return match.group(1)
    return None


def _gmail_walk(part, plain_parts, html_parts, source=None, attachments=None):
    if not isinstance(part, dict):
        return
    mime = str(part.get("mimeType") or "").lower()
    body = part.get("body") if isinstance(part.get("body"), dict) else {}
    attachment = body.get("attachmentId")
    headers = _gmail_headers(part)
    cid = _content_id(headers.get("content-id"))
    disp = headers.get("content-disposition", "").lower()
    if source is not None and mime.startswith("image/"):
        if cid and len(source["inline"]) + len(source["attachments"]) < 64:
            if isinstance(attachment, str) and attachment:
                source["attachments"][cid] = attachment
            elif isinstance(body.get("data"), str):
                source["inline"][cid] = body["data"]
    filename = part.get("filename")
    is_inline_cid = mime.startswith("image/") and bool(cid) and not disp.startswith("attachment")
    if filename or disp.startswith("attachment"):
        if attachments is not None and not is_inline_cid and len(attachments) < 64:
            entry = _attachment_entry(filename or "未命名附件", mime, body.get("size"))
            if entry:
                attachments.append(entry)
        return
    if attachment:
        if (source is not None and mime == "text/html" and isinstance(attachment, str)
                and not disp.startswith("attachment")):
            source["htmlAttachment"] = attachment
            source["charset"] = _part_charset_from_headers(part)
        return
    children = part.get("parts")
    if isinstance(children, list) and children:
        for child in children:
            _gmail_walk(child, plain_parts, html_parts, source, attachments)
        return
    if mime not in ("text/plain", "text/html"):
        return
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, str) or not data:
        return
    text = _decode_bytes(_b64url_decode(data), _part_charset_from_headers(part))
    if mime == "text/plain":
        plain_parts.append(text)
    else:
        html_parts.append(text)


def _gmail_received(data):
    try:
        return datetime.fromtimestamp(int(data.get("internalDate")) / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _parse_gmail_message(data, account_id, fallback_id, sources=None, folder="inbox"):
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    headers = _gmail_headers(payload)
    from_name, from_email = _parse_from_value(_gmail_header(headers, "from"))
    to_text = _parse_to_value(_gmail_header(headers, "to"))
    subject = _gmail_header(headers, "subject")
    dt = _parse_date_header(_gmail_header(headers, "date"))
    if dt is None:
        dt = _gmail_received(data) or datetime.now(timezone.utc)
    plain_parts = []
    html_parts = []
    attachments = []
    source = {"inline": {}, "attachments": {}} if sources is not None else None
    _gmail_walk(payload, plain_parts, html_parts, source, attachments)
    body, blocks = _pick_body(plain_parts, html_parts)
    labels = data.get("labelIds") if isinstance(data.get("labelIds"), list) else []
    unread = "UNREAD" in labels
    starred = "STARRED" in labels
    msg_id = data.get("id") if isinstance(data.get("id"), str) and data.get("id") else fallback_id
    record = _message_record(
        account_id, msg_id, from_name, from_email, to_text, subject, body,
        dt, unread, starred, blocks, folder=folder, attachments=attachments,
    )
    if source is not None:
        source["html"] = "\n<br>\n".join(html_parts)
        if attachments:
            source["attachmentsMeta"] = attachments
        sources[msg_id] = source
    return record, dt


def _validate_gmail_message(data, mid, require_payload):
    if not isinstance(data, dict) or data.get("id") != mid:
        raise ProviderError("邮件服务返回了无法解析的数据")
    labels = data.get("labelIds")
    if not isinstance(labels, list) or any(not isinstance(label, str) for label in labels):
        raise ProviderError("邮件服务返回了无法解析的数据")
    if require_payload and (not isinstance(data.get("payload"), dict) or not data.get("payload")):
        raise ProviderError("邮件服务返回了无法解析的数据")
    return labels


class _GmailInterrupted(ProviderError):
    """A failed read which doesn't invalidate other messages on this page."""


class _GmailRateLimit(_GmailInterrupted):
    """Do not issue more requests for this page after Gmail throttles us."""


class _GmailReader:
    """One Android inbox page, one account. Never follow redirects or retry a send."""

    def __init__(self):
        self.connection = None
        self.retries = 2

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def _read_once(self, request, limit):
        if self.connection is None:
            self.connection = http.client.HTTPSConnection(
                "gmail.googleapis.com", timeout=HTTP_TIMEOUT, context=ssl.create_default_context()
            )
        self.connection.request("GET", request.selector, headers=dict(request.header_items()))
        with self.connection.getresponse() as response:
            if response.status != 200:
                raise HTTPError(request.full_url, response.status, "", None, None)
            data = _read_limited(response, limit)
            # Sized reads can end at EOF without raising IncompleteRead.
            remaining = getattr(response, "length", None)
            if remaining:
                raise http.client.IncompleteRead(b"", remaining)
            return data

    def read(self, request, limit):
        if (request.get_method() != "GET" or request.data is not None
                or not request.full_url.startswith(GMAIL_API_BASE + "/messages")):
            raise ProviderError("Gmail 收信请求无效")
        listing = request.selector.partition("?")[0].endswith("/messages")
        stage = "邮件列表" if listing else "邮件详情"
        for attempt in (0, 1):
            try:
                return self._read_once(request, limit)
            except _TooLarge:
                self.close()
                raise
            except HTTPError as exc:
                self.close()
                if exc.code == 429:
                    raise _GmailRateLimit(f"Gmail {stage}请求过于频繁，请稍后重试。") from None
                if exc.code == 404 and not listing:
                    raise _GmailInterrupted("Gmail 找不到该邮件，请重试以更新列表。") from None
                if exc.code not in (500, 502, 503, 504):
                    raise
                reason = "服务暂时不可用"
            except ssl.SSLCertVerificationError:
                raise ProviderError(f"Gmail {stage}证书验证失败，请检查设备时间和网络。") from None
            except socket.gaierror:
                reason = "域名解析失败"
            except TimeoutError:
                reason = "读取超时"
            except (OSError, http.client.HTTPException):
                reason = "连接中断"
            self.close()
            if attempt or not self.retries:
                raise _GmailInterrupted(f"Gmail {stage}{reason}，请重试。") from None
            self.retries -= 1
            time.sleep(0.25)


_GMAIL_LABELS = {"inbox": "INBOX", "sent": "SENT", "spam": "SPAM"}


def _fetch_gmail(account, limit, cached=None, cursor=None, folder="inbox"):
    reader = _GmailReader() if account.get("google_auth") == "android" else None
    try:
        return _gmail_page(account, limit, cached, cursor, reader, folder=folder)
    finally:
        if reader is not None:
            reader.close()


def _gmail_page(account, limit, cached, cursor, reader, folder="inbox"):
    account_id = _account_id(account)
    params = {"labelIds": _GMAIL_LABELS[folder], "maxResults": str(limit)}
    if folder == "spam":
        params["includeSpamTrash"] = "true"
    if cursor:
        params["pageToken"] = cursor
    listing = _api(account, "GET", GMAIL_API_BASE + "/messages?" + urlencode(params), reader=reader)
    next_cursor = _continuation(listing.get("nextPageToken"), cursor)
    source = "gmail" if folder == "inbox" else f"gmail:{folder}"
    raw_items = listing.get("messages")
    if raw_items is None:
        estimate = listing.get("resultSizeEstimate")
        if isinstance(estimate, int) and not isinstance(estimate, bool) and estimate == 0:
            return InboxPage([], next_cursor, source=source)
        raise ProviderError("邮件服务返回了无法解析的数据")
    if not isinstance(raw_items, list):
        raise ProviderError("邮件服务返回了无法解析的数据")
    ids = []
    for item in raw_items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item.get("id"):
            raise ProviderError("邮件服务返回了无法解析的数据")
        ids.append(item["id"])
    ids = ids[:limit]
    cached_map = _cached_records(cached, account_id, folder)
    entries = []
    received = {}
    failures = []
    for mid in ids:
        cached_record = cached_map.get(mid)
        mode = "minimal" if cached_record is not None else "full"
        url = GMAIL_API_BASE + "/messages/" + quote(mid, safe="") + "?format=" + mode
        try:
            data = _api(account, "GET", url, max_bytes=MAX_MESSAGE_HTTP_BYTES, reader=reader)
        except _GmailInterrupted as exc:
            if isinstance(exc, _GmailRateLimit):
                failures = [str(exc)]
                break
            failures.append(str(exc))
            if len(failures) >= 2:
                break
            continue
        except _OversizedMessage:
            if cached_record is not None:
                raise
            continue
        labels = _validate_gmail_message(data, mid, require_payload=cached_record is None)
        # Keep the sender's Date for display. Only Gmail's delivery timestamp
        # can establish the notification boundary. Minimal replies may omit it.
        delivered = _gmail_received(data)
        if delivered is not None:
            received[mid] = _iso_utc(delivered)
        if cached_record is not None:
            record = _reuse_cached_record(cached_record, "UNREAD" in labels, "STARRED" in labels)
            dt = _parse_iso_datetime(record["date"]) or datetime.now(timezone.utc)
        else:
            record, dt = _parse_gmail_message(data, account_id, mid, account.get("_reader_sources"), folder=folder)
        entries.append((dt, record))
    if failures and not entries:
        raise _GmailInterrupted(failures[0])
    if reader is not None and ids and not entries:
        # Every listed message exceeded the body limit. An empty success would
        # delete cached mail and flags when the server has no next page.
        raise ProviderError("Gmail 本页邮件详情均超过 2 MiB，已保留本机邮件。")
    entries.sort(key=lambda item: item[0], reverse=True)
    if failures:
        return InboxPage((item[1] for item in entries), cursor, source=source, received=received,
                         warning=f"已收取部分邮件。{failures[0]}")
    return InboxPage((item[1] for item in entries), next_cursor, source=source, received=received)


# ---------------------------------------------------------------------------
# Microsoft Graph
# ---------------------------------------------------------------------------

def _graph_recipient_display(recipient):
    if not isinstance(recipient, dict):
        return ""
    ea = recipient.get("emailAddress")
    if not isinstance(ea, dict):
        return ""
    name = _clean_header(ea.get("name") if isinstance(ea.get("name"), str) else "")
    addr = _clean_header(ea.get("address") if isinstance(ea.get("address"), str) else "")
    return _format_address_list([(name, addr)])


def _parse_graph_attachments(items):
    attachments = []
    if not isinstance(items, list):
        return attachments
    for att in items:
        if not isinstance(att, dict) or att.get("isInline") is True:
            continue
        entry = _attachment_entry(att.get("name"), att.get("contentType"), att.get("size"))
        if entry:
            attachments.append(entry)
            if len(attachments) >= 64:
                break
    return attachments


def _graph_attachment_list(account, mid):
    url = GRAPH_BASE + "/me/messages/" + quote(mid, safe="") + "/attachments?$select=id,name,contentType,size,isInline"
    try:
        items = _api(account, "GET", url).get("value", [])
    except Exception:
        return []
    return _parse_graph_attachments(items)


def _parse_graph_message(item, account_id, sources=None, folder="inbox"):
    msg_id = item.get("id")
    if not isinstance(msg_id, str) or not msg_id:
        return None, None
    sender = item.get("from")
    from_name = ""
    from_email = ""
    if isinstance(sender, dict):
        ea = sender.get("emailAddress")
        if isinstance(ea, dict):
            from_name = _clean_header(ea.get("name") if isinstance(ea.get("name"), str) else "")
            from_email = _clean_header(ea.get("address") if isinstance(ea.get("address"), str) else "")
    recipients = []
    for rec in item.get("toRecipients") or []:
        text = _graph_recipient_display(rec)
        if text:
            recipients.append(text)
    to_text = ", ".join(recipients)
    subject = _clean_header(item.get("subject") if isinstance(item.get("subject"), str) else "")
    body_obj = item.get("body") if isinstance(item.get("body"), dict) else {}
    content = body_obj.get("content") if isinstance(body_obj.get("content"), str) else ""
    ctype = body_obj.get("contentType") if isinstance(body_obj.get("contentType"), str) else ""
    if sources is not None and "content" in body_obj:
        sources[msg_id] = {"html": content if ctype.strip().lower() == "html" else ""}
    if not content and isinstance(item.get("bodyPreview"), str):
        content = item["bodyPreview"]
        ctype = "text"
    if ctype.strip().lower() == "html":
        body, blocks = extract_html(content)
        if not body and isinstance(item.get("bodyPreview"), str):
            body = _clean_plain_text(item["bodyPreview"])[:MAX_BODY_CHARS]
    else:
        body, blocks = _clean_plain_text(content)[:MAX_BODY_CHARS], []
    dt = _parse_iso_datetime(item.get("receivedDateTime") or item.get("sentDateTime")) or datetime.now(timezone.utc)
    unread = not bool(item.get("isRead", False))
    flag = item.get("flag") if isinstance(item.get("flag"), dict) else {}
    starred = str(flag.get("flagStatus", "")).strip().lower() == "flagged"
    attachments = _parse_graph_attachments(item.get("attachments"))
    record = _message_record(
        account_id, msg_id, from_name, from_email, to_text, subject, body,
        dt, unread, starred, blocks, folder=folder, attachments=attachments,
    )
    return record, dt


def _graph_page_url(url):
    # Never send a bearer token to a host supplied by a continuation or local cache.
    if not url.startswith(GRAPH_BASE + "/") or re.search(r"[\\\s#\x00-\x1f\x7f]", url):
        raise ProviderError("Outlook 分页地址无效，请刷新收件箱。")
    return url


_GRAPH_INBOX = GRAPH_BASE + "/me/mailFolders/inbox/messages"
_GRAPH_FOLDERS = {
    "inbox": _GRAPH_INBOX,
    "sent": GRAPH_BASE + "/me/mailFolders/sentitems/messages",
    "spam": GRAPH_BASE + "/me/mailFolders/junkemail/messages",
}
_GRAPH_FIELDS = "id,subject,from,toRecipients,receivedDateTime,sentDateTime,body,bodyPreview,isRead,flag,hasAttachments"


def _graph_query(limit, boundary=None, folder="inbox"):
    params = {"$top": limit, "$orderby": "receivedDateTime desc", "$select": _GRAPH_FIELDS}
    if boundary:
        params["$filter"] = "receivedDateTime le " + boundary
    return _GRAPH_FOLDERS[folder] + "?" + urlencode(params, safe="$,", quote_via=quote)


def _graph_resize(url, limit, preview=False):
    endpoint, _, query = url.partition("?")
    params = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True)
              if k not in ("$top", "$select")]
    fields = _GRAPH_FIELDS.replace(",body,", ",") if preview else _GRAPH_FIELDS
    params.extend([("$top", limit), ("$select", fields)])
    return endpoint + "?" + urlencode(params, safe="$,", quote_via=quote)


def _graph_read_page(account, url, limit):
    headers = {"Prefer": 'outlook.body-content-type="html"'}
    preview = False
    while True:
        try:
            return _api(account, "GET", url, headers=headers), preview
        except _OversizedMessage:
            if preview:
                raise
            # Only change the projection or page size after the original request
            # exceeded the response budget. Keep any date/continuation parameters.
            if limit > 1:
                limit //= 2
            else:
                preview = True
            url = _graph_resize(url, limit, preview)


def _fetch_graph(account, limit, cursor=None, folder="inbox"):
    account_id = _account_id(account)
    url = _graph_page_url(cursor) if cursor else _graph_query(limit, folder=folder)
    data, preview = _graph_read_page(account, url, limit)
    next_cursor = _continuation(data.get("@odata.nextLink"), cursor)
    if next_cursor:
        _graph_page_url(next_cursor)
    value = data.get("value")
    if not isinstance(value, list):
        raise ProviderError("邮件服务返回了无法解析的数据")
    entries = []
    value = value[:limit]
    for item in value:
        if not isinstance(item, dict):
            raise ProviderError("邮件服务返回了无法解析的数据")
        record, dt = _parse_graph_message(item, account_id, account.get("_reader_sources"), folder=folder)
        if record is None:
            raise ProviderError("邮件服务返回了无法解析的数据")
        if item.get("hasAttachments") is True and "attachments" not in record:
            attachments = _graph_attachment_list(account, record["id"])
            if attachments:
                record["attachments"] = attachments
        entries.append((dt, record))
    entries.sort(key=lambda item: item[0], reverse=True)
    if next_cursor and value:
        # A numeric Graph offset can skip mail after a deletion. Seek to the
        # oldest timestamp inclusively; merge by ID so ties cannot be lost.
        # For an entire page with the same timestamp use Graph's continuation.
        oldest = value[-1].get("receivedDateTime")
        if (isinstance(oldest, str) and oldest != value[0].get("receivedDateTime")
                and _parse_iso_datetime(oldest) and "$skip" in dict(parse_qsl(urlsplit(next_cursor).query))):
            next_cursor = _graph_query(limit, oldest, folder=folder)
        elif preview:
            # A single enormous message must not force preview-only history.
            next_cursor = _graph_resize(next_cursor, limit)
    source = "outlook" if folder == "inbox" else f"outlook:{folder}"
    return InboxPage((item[1] for item in entries), next_cursor, source=source)


# ---------------------------------------------------------------------------
# 公共读取与发送
# ---------------------------------------------------------------------------

def _account_provider(account):
    if not isinstance(account, dict):
        raise ProviderError("账号信息无效")
    provider = account.get("provider")
    if provider not in ALL_PROVIDERS:
        raise ProviderError("不支持的邮箱服务")
    return provider


def _validate_limit(limit):
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ProviderError("同步数量无效")
    return min(limit, 100)


def _validate_folder(folder):
    if folder not in REMOTE_FOLDERS:
        raise ProviderError("不支持的邮件文件夹")
    return folder


def fetch_folder(account, folder, limit=30, cached=None, *, cursor=None):
    provider = _account_provider(account)
    folder = _validate_folder(folder)
    limit = _validate_limit(limit)
    _continuation(cursor, None)
    if provider == "gmail" and "password" not in account:
        return _fetch_gmail(account, limit, cached, cursor, folder=folder)
    if provider == "outlook":
        return _fetch_graph(account, limit, cursor, folder=folder)
    return _fetch_imap(account, limit, provider, cached, cursor, folder=folder)


def fetch_inbox(account, limit=30, cached=None, *, cursor=None):
    return fetch_folder(account, "inbox", limit=limit, cached=cached, cursor=cursor)


def gmail_attachment(account, mid, attachment):
    url = GMAIL_API_BASE + "/messages/" + quote(mid, safe="") + "/attachments/" + quote(attachment, safe="")
    data = _api(account, "GET", url, max_bytes=5 * 1024 * 1024)
    return _b64url_decode(data.get("data"))


def graph_inline(account, mid):
    # Never follow attachment URLs supplied by the message.
    url = GRAPH_BASE + "/me/messages/" + quote(mid, safe="") + "/attachments"
    items = _api(account, "GET", url).get("value", [])
    return {_content_id(part["contentId"]): part["contentBytes"] for part in items
            if isinstance(part, dict) and part.get("isInline") is True and _content_id(part.get("contentId"))
            and str(part.get("contentType")).lower().startswith("image/")
            and isinstance(part.get("contentBytes"), str)}


def fetch_reader_source(account, mid, folder="inbox"):
    """Upgrade just the selected message. Do not advance the inbox or change read flags."""
    provider = _account_provider(account)
    folder = _validate_folder(folder)
    sources = {}
    if "password" in account:
        match = re.fullmatch(r"([0-9]{1,10}):([0-9]{1,10})", mid)
        if not match:
            return None
        imap = _imap_login(provider, *_password_credentials(account))
        try:
            mailbox = _imap_resolve_folder(imap, folder)
            if not mailbox or imap.select(mailbox, readonly=True)[0] != "OK" or _imap_uidvalidity(imap, mailbox) != match[1]:
                return None
            raw, flags = _imap_fetch_one(imap, match[2].encode("ascii"), limit=5 * 1024 * 1024)
            _parse_raw_message(raw, mid, account["id"], flags, sources, folder=folder)
        finally:
            _imap_close(imap)
    elif provider == "gmail":
        url = GMAIL_API_BASE + "/messages/" + quote(mid, safe="") + "?format=full"
        data = _api(account, "GET", url, max_bytes=MAX_MESSAGE_HTTP_BYTES)
        _validate_gmail_message(data, mid, True)
        _parse_gmail_message(data, account["id"], mid, sources, folder=folder)
    elif provider == "outlook":
        url = GRAPH_BASE + "/me/messages/" + quote(mid, safe="") + "?$select=id,body"
        data = _api(account, "GET", url, headers={"Prefer": 'outlook.body-content-type="html"'})
        if data.get("id") == mid:
            _parse_graph_message(data, account["id"], sources, folder=folder)
    return sources.get(mid)


_REAUTH_MODIFY = "当前授权缺少修改邮件权限，请在「账号 → 管理」中重新授权该邮箱后再试。"


def move_message(account, mid, source_folder, action):
    """Move a message on the mail server (not_spam, mark_spam, or trash). Returns new remote ID when known."""
    provider = _account_provider(account)
    source_folder = _validate_folder(source_folder)
    if action not in MESSAGE_ACTIONS or not isinstance(mid, str) or not mid:
        raise ProviderError("不支持的邮件操作")
    if action == "not_spam" and source_folder != "spam":
        raise ProviderError("只能对垃圾邮件执行此操作")
    if action == "mark_spam" and source_folder != "inbox":
        raise ProviderError("只能将收件箱邮件移至垃圾邮件")
    if action == "trash" and source_folder not in ("inbox", "spam"):
        raise ProviderError("暂不支持删除此文件夹中的邮件")

    if "password" in account:
        match = re.fullmatch(r"([0-9]{1,10}):([0-9]{1,10})", mid)
        if not match:
            raise ProviderError("邮件标识无效，请刷新列表后重试")
        target_folder = {"not_spam": "inbox", "mark_spam": "spam", "trash": "trash"}[action]
        imap = _imap_login(provider, *_password_credentials(account))
        try:
            src_box = _imap_resolve_folder(imap, source_folder)
            if not src_box or imap.select(src_box, readonly=False)[0] != "OK":
                raise ProviderError("无法打开源文件夹，请稍后重试")
            if _imap_uidvalidity(imap, src_box) != match[1]:
                raise ProviderError("邮箱列表已变化，请刷新后重试")
            dst_box = _imap_resolve_folder(imap, target_folder)
            if not dst_box:
                if target_folder == "trash":
                    raise ProviderError("该邮箱未找到废纸篓文件夹，请在网页版邮箱中操作")
                raise ProviderError("该邮箱未找到目标文件夹，请在网页版邮箱中操作")
            uid = match[2]
            caps = {c.decode("ascii", "ignore").upper() if isinstance(c, bytes) else str(c).upper()
                    for c in (getattr(imap, "capabilities", None) or ())}
            moved = False
            if "MOVE" in caps:
                try:
                    typ, _ = imap.uid("MOVE", uid, dst_box)
                    moved = typ == "OK"
                except imaplib.IMAP4.error:
                    moved = False
            if not moved:
                typ, _ = imap.uid("COPY", uid, dst_box)
                if typ != "OK":
                    raise ProviderError("移动邮件失败，请稍后重试")
                typ, _ = imap.uid("STORE", uid, "+FLAGS.SILENT", "(\\Deleted)")
                if typ != "OK":
                    typ, _ = imap.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
                if typ != "OK":
                    raise ProviderError("邮件已复制，但未能从原文件夹移除，请刷新检查")
                expunged = False
                if "UIDPLUS" in caps:
                    try:
                        typ, _ = imap.uid("EXPUNGE", uid)
                        expunged = typ == "OK"
                    except imaplib.IMAP4.error:
                        expunged = False
                if not expunged:
                    imap.expunge()
            return None
        except ProviderError:
            raise
        except (imaplib.IMAP4.error, ssl.SSLError, OSError):
            raise ProviderError("移动邮件失败，请稍后重试") from None
        finally:
            _imap_close(imap)

    if provider == "gmail":
        try:
            if action == "trash":
                url = GMAIL_API_BASE + "/messages/" + quote(mid, safe="") + "/trash"
                _api(account, "POST", url, payload={})
                return None
            url = GMAIL_API_BASE + "/messages/" + quote(mid, safe="") + "/modify"
            body = ({"addLabelIds": ["INBOX"], "removeLabelIds": ["SPAM"]}
                    if action == "not_spam"
                    else {"addLabelIds": ["SPAM"], "removeLabelIds": ["INBOX"]})
            _api(account, "POST", url, payload=body)
            return mid
        except _Forbidden:
            raise ProviderError(_REAUTH_MODIFY) from None

    if provider == "outlook":
        dest = {"not_spam": "inbox", "mark_spam": "junkemail", "trash": "deleteditems"}[action]
        url = GRAPH_BASE + "/me/messages/" + quote(mid, safe="") + "/move"
        try:
            data = _api(account, "POST", url, payload={"destinationId": dest})
        except _Forbidden:
            raise ProviderError(_REAUTH_MODIFY) from None
        if action == "trash":
            return None
        new_id = data.get("id") if isinstance(data, dict) else None
        return new_id if isinstance(new_id, str) and new_id else None

    raise ProviderError("不支持的邮箱服务")


def _validate_recipient(to):
    if not isinstance(to, str):
        raise ProviderError("收件地址无效")
    if len(to) > 320:
        raise ProviderError("收件地址无效")
    for ch in to:
        code = ord(ch)
        if (code < 32 and ch != "\t") or code == 127:
            raise ProviderError("收件地址无效")
    value = to.strip()
    if not value:
        raise ProviderError("收件地址无效")
    try:
        pairs = getaddresses([value])
    except Exception:
        raise ProviderError("收件地址无效") from None
    if len(pairs) != 1:
        raise ProviderError("收件地址无效")
    name, addr = pairs[0]
    name = _clean_header(name)
    addr = (addr or "").strip()
    if not is_valid_email(addr) or len(name) > 200:
        raise ProviderError("收件地址无效")
    return name, addr


def _validate_subject(subject):
    if not isinstance(subject, str):
        raise ProviderError("邮件主题无效")
    if len(subject) > 1000:
        raise ProviderError("邮件主题过长")
    for ch in subject:
        code = ord(ch)
        if (code < 32 and ch != "\t") or code == 127:
            raise ProviderError("邮件主题无效")
    return subject


def _validate_body(body):
    if not isinstance(body, str) or "\x00" in body:
        raise ProviderError("邮件正文无效")
    if len(body) > 500000:
        raise ProviderError("邮件正文过长")
    return body


def _format_recipient(name, addr):
    if not name:
        return addr
    try:
        return str(Address(display_name=name, addr_spec=addr))
    except Exception:
        raise ProviderError("收件地址无效") from None


def _build_mime(from_email, to_name, to_addr, subject, body):
    if not is_valid_email(from_email):
        raise ProviderError("发件账号无效")
    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = from_email
    msg["To"] = _format_recipient(to_name, to_addr)
    msg["Subject"] = subject
    msg.set_content(body, subtype="plain", charset="utf-8", cte="quoted-printable")
    return msg


def send_mail(account, to, subject, body):
    provider = _account_provider(account)
    to_name, to_addr = _validate_recipient(to)
    subject = _validate_subject(subject)
    body = _validate_body(body)
    if provider == "gmail" and "password" not in account:
        sender = account.get("email")
        msg = _build_mime(sender, to_name, to_addr, subject, body)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        _api(account, "POST", GMAIL_API_BASE + "/messages/send", payload={"raw": raw})
        return None
    if provider == "outlook":
        recipient = {"address": to_addr}
        if to_name:
            recipient["name"] = to_name
        payload = {
            "message": {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": recipient}],
            },
            "saveToSentItems": True,
        }
        _api(account, "POST", GRAPH_BASE + "/me/sendMail", payload=payload)
        return None
    email, password = _password_credentials(account)
    msg = _build_mime(email, to_name, to_addr, subject, body)
    smtp = _smtp_login(provider, email, password)
    try:
        try:
            smtp.send_message(msg, from_addr=email, to_addrs=[to_addr])
        except smtplib.SMTPRecipientsRefused:
            raise ProviderError("收件地址被邮件服务拒绝") from None
        except (smtplib.SMTPException, ssl.SSLError, OSError):
            raise ProviderError("邮件发送失败，请稍后重试") from None
    finally:
        _smtp_close(smtp)
    return None
