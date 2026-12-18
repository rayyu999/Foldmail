"""Check and download Foldmail updates from the fixed GitHub repository only."""
import hashlib
import http.client
import json
import re
import ssl
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote, unquote, urljoin, urlsplit

from desktop.version import REPOSITORY, VERSION
from desktop import release_page

API_HOST = "api.github.com"
ASSET_HOSTS = frozenset((
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
))
CHANNELS = ("stable", "preview")
PLATFORMS = ("macos", "windows", "android")
REDIRECT_STATUSES = frozenset((301, 302, 303, 307, 308))
SOCKET_TIMEOUT = 15
CHECK_LIMIT = 20
DOWNLOAD_LIMIT = 600
MAX_REDIRECTS = 5
MAX_API_BYTES = 4 * 1024 * 1024
MAX_ASSET_BYTES = 1024 * 1024 * 1024
CHUNK_SIZE = 64 * 1024
MAX_URL_CHARS = 4096

INVALID_ARGS = "更新参数无效。"
CHECK_FAILED = "检查更新失败，请检查网络后重试。"
CHECK_TIMEOUT = "检查更新超时，请稍后重试。"
BAD_RESPONSE = "更新服务返回了无效的数据。"
UNSAFE_URL = "已拒绝不安全的更新地址。"
VERSION_INVALID = "无法确定当前版本。"
DOWNLOAD_FAILED = "下载更新失败，请检查网络后重试。"
DOWNLOAD_TIMEOUT = "下载超时，请重试。"
DOWNLOAD_CANCELLED = "已取消下载。"
DOWNLOAD_BAD_INFO = "更新文件信息无效。"
DOWNLOAD_SIZE = "更新文件大小不符，请重新下载。"
DOWNLOAD_HASH = "更新文件校验失败，请重新下载。"
SAVE_FAILED = "无法保存更新文件，请检查磁盘空间后重试。"

_SEMVER = re.compile(
    r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
)
_HEX64 = re.compile(r"[0-9A-Fa-f]{64}")
_DIGITS = re.compile(r"[0-9]+")


class UpdateError(Exception):
    """Fixed Chinese message shown by the update UI."""


class _RateLimit(UpdateError):
    pass


@dataclass(frozen=True)
class Asset:
    name: str
    size: int
    url: str
    sha256: str


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    prerelease: bool
    newer: bool
    asset: Optional[Asset] = None


def check(channel, platform):
    if channel not in CHANNELS or platform not in PLATFORMS:
        raise UpdateError(INVALID_ARGS)
    current = _parse_version(VERSION)
    if current is None:
        raise UpdateError(VERSION_INVALID)
    deadline = time.monotonic() + CHECK_LIMIT
    from_page = False
    try:
        data = json.loads(_fetch_releases(deadline).decode("utf-8"))
    except _RateLimit as reason:
        try:
            page = release_page.ReleaseList()
            page.feed(_read_page(release_url(), deadline))
            page.close()
            # Only GitHub's explicit Latest label can establish a stable release
            # when the JSON prerelease field isn't available.
            data = [row for row in page.entries if row["latest"] or channel == "preview"]
            if not data:
                raise UpdateError(BAD_RESPONSE)
            from_page = True
        except (UpdateError, ValueError, AssertionError):
            raise reason from None
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise UpdateError(BAD_RESPONSE) from None
    if not isinstance(data, list):
        raise UpdateError(BAD_RESPONSE)
    best = None
    for entry in data:
        if (not isinstance(entry, dict) or entry.get("draft") is not False
                or type(entry.get("prerelease")) is not bool):
            continue
        tag = entry.get("tag_name")
        parsed = _parse_version(tag) if isinstance(tag, str) else None
        if parsed is None:
            continue
        prerelease = parsed[3] is not None or entry.get("prerelease") is True
        if channel == "stable" and prerelease:
            continue
        if best is None or _compare(parsed, best[0]) > 0:
            best = (parsed, tag, prerelease, entry)
    if best is None:
        return None
    parsed, tag, prerelease, entry = best
    version, core = _version_text(parsed)
    if from_page:
        try:
            asset = _page_asset(tag, version, core, platform, deadline)
        except (UpdateError, ValueError, AssertionError):
            asset = None
    else:
        asset = _find_asset(entry, version, core, platform)
    return Release(
        version=version,
        tag=tag,
        prerelease=prerelease,
        newer=_compare(parsed, current) > 0,
        asset=asset,
    )


def release_url(release=None):
    base = f"https://github.com/{REPOSITORY}/releases"
    tag = getattr(release, "tag", None) if release is not None else None
    if isinstance(tag, str) and _parse_version(tag) is not None:
        return f"{base}/tag/{quote(tag, safe='')}"
    return base


def download(asset, stream, cancelled, *, progress=None):
    if not callable(cancelled):
        raise UpdateError(INVALID_ARGS)
    name = getattr(asset, "name", None)
    size = getattr(asset, "size", None)
    sha256 = getattr(asset, "sha256", None)
    url = getattr(asset, "url", None)
    if not isinstance(name, str) or not name:
        raise UpdateError(DOWNLOAD_BAD_INFO)
    if type(size) is not int or not 0 < size <= MAX_ASSET_BYTES:
        raise UpdateError(DOWNLOAD_BAD_INFO)
    if not isinstance(sha256, str) or _HEX64.fullmatch(sha256) is None:
        raise UpdateError(DOWNLOAD_BAD_INFO)
    if not isinstance(url, str) or not _is_download_url(url, allow_github=True):
        raise UpdateError(UNSAFE_URL)
    if stream is None or not callable(getattr(stream, "write", None)):
        raise UpdateError(SAVE_FAILED)
    _transfer(url, time.monotonic() + DOWNLOAD_LIMIT, cancelled, stream, size, sha256.lower(), progress)


def _transfer(url, deadline, cancelled, stream=None, size=None, expected_hash=None, progress=None):
    headers = {"Accept": "*/*", "User-Agent": "Foldmail"}
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if cancelled():
            raise UpdateError(DOWNLOAD_CANCELLED)
        if time.monotonic() >= deadline:
            raise UpdateError(DOWNLOAD_TIMEOUT)
        try:
            method = "HEAD" if stream is None else "GET"
            connection, response = _send(current, headers, _timeout(deadline), method)
        except TimeoutError:
            raise UpdateError(DOWNLOAD_TIMEOUT) from None
        except (OSError, http.client.HTTPException, ValueError):
            raise UpdateError(DOWNLOAD_FAILED) from None
        try:
            if response.status in REDIRECT_STATUSES:
                target = _redirect_target(current, response.getheader("Location"))
                if target is None or not _is_download_url(target, allow_github=False):
                    raise UpdateError(UNSAFE_URL)
                current = target
                continue
            if response.status != 200:
                raise UpdateError(DOWNLOAD_FAILED)
            if stream is None:
                return _content_length(response)
            _receive(response, stream, size, expected_hash, deadline, cancelled, progress)
            return None
        finally:
            response.close()
            connection.close()
    raise UpdateError(UNSAFE_URL)


def _connect(host, timeout):
    return http.client.HTTPSConnection(host, timeout=timeout, context=ssl.create_default_context())


def _send(url, headers, timeout, method="GET"):
    parsed = urlsplit(url)
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    connection = _connect(parsed.hostname, timeout)
    try:
        connection.request(method, target, headers=headers)
        response = connection.getresponse()
    except BaseException:
        connection.close()
        raise
    return connection, response


def _timeout(deadline):
    return min(SOCKET_TIMEOUT, max(0.1, deadline - time.monotonic()))


def _fetch_releases(deadline):
    url = f"https://{API_HOST}/repos/{REPOSITORY}/releases?per_page=100"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Foldmail",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    for _ in range(MAX_REDIRECTS + 1):
        if time.monotonic() >= deadline:
            raise UpdateError(CHECK_TIMEOUT)
        try:
            connection, response = _send(url, headers, _timeout(deadline))
        except TimeoutError:
            raise UpdateError(CHECK_TIMEOUT) from None
        except (OSError, http.client.HTTPException, ValueError):
            raise UpdateError(CHECK_FAILED) from None
        try:
            if response.status in REDIRECT_STATUSES:
                target = _redirect_target(url, response.getheader("Location"))
                if target is None or not _is_api_url(target):
                    raise UpdateError(UNSAFE_URL)
                url = target
                continue
            if response.status == 429 or (response.status == 403 and
                                          response.getheader("X-RateLimit-Remaining") == "0"):
                raise _RateLimit("此网络的 GitHub 请求次数已达上限。请稍后重试，或到发布页下载。")
            if response.status != 200:
                raise UpdateError(CHECK_FAILED)
            return _read_api(response, deadline)
        finally:
            response.close()
            connection.close()
    raise UpdateError(UNSAFE_URL)


def _read_page(url, deadline):
    if time.monotonic() >= deadline:
        raise UpdateError(CHECK_TIMEOUT)
    try:
        connection, response = _send(url, {"User-Agent": "Foldmail", "Accept": "text/html"}, _timeout(deadline))
        try:
            if response.status != 200:
                raise UpdateError(CHECK_FAILED)
            return _read_api(response, deadline).decode("utf-8")
        finally:
            response.close()
            connection.close()
    except (OSError, http.client.HTTPException, ValueError):
        raise UpdateError(CHECK_FAILED) from None


def _page_asset(tag, version, core, platform, deadline):
    encoded = quote(tag, safe="")
    rows = release_page.AssetList()
    rows.feed(_read_page(f"{release_url()}/expanded_assets/{encoded}", deadline))
    rows.close()
    for name in _asset_names(version, core, platform):
        path = f"{release_page.PREFIX}download/{encoded}/{name}"
        digest = rows.digests.get(path)
        if not digest or not _HEX64.fullmatch(digest):
            continue
        url = "https://github.com" + path
        # GitHub displays a rounded size. HEAD reads the exact length without downloading the file.
        size = _transfer(url, deadline, lambda: False)
        if size and 0 < size <= MAX_ASSET_BYTES:
            return Asset(name, size, url, digest.lower())
    return None


def _read_api(response, deadline):
    declared = _content_length(response)
    if declared is not None and (declared < 0 or declared > MAX_API_BYTES):
        raise UpdateError(BAD_RESPONSE)
    chunks = []
    total = 0
    while True:
        if time.monotonic() >= deadline:
            raise UpdateError(CHECK_TIMEOUT)
        try:
            chunk = response.read(CHUNK_SIZE)
        except TimeoutError:
            raise UpdateError(CHECK_TIMEOUT) from None
        except (OSError, http.client.HTTPException, ValueError):
            raise UpdateError(CHECK_FAILED) from None
        if not chunk:
            break
        if not isinstance(chunk, (bytes, bytearray)):
            raise UpdateError(BAD_RESPONSE)
        total += len(chunk)
        if total > MAX_API_BYTES:
            raise UpdateError(BAD_RESPONSE)
        chunks.append(bytes(chunk))
    if declared is not None and total != declared:
        raise UpdateError(BAD_RESPONSE)
    return b"".join(chunks)


def _receive(response, stream, size, expected_hash, deadline, cancelled, progress):
    declared = _content_length(response)
    if declared is not None:
        if declared < 0:
            raise UpdateError(DOWNLOAD_FAILED)
        if declared != size:
            raise UpdateError(DOWNLOAD_SIZE)
    digest = hashlib.sha256()
    received = 0
    # read(n) may wait for n bytes indefinitely while a slow peer keeps sending data.
    read = response.read1 if progress is not None else response.read
    while True:
        if cancelled():
            raise UpdateError(DOWNLOAD_CANCELLED)
        if time.monotonic() >= deadline:
            raise UpdateError(DOWNLOAD_TIMEOUT)
        try:
            chunk = read(CHUNK_SIZE)
        except TimeoutError:
            raise UpdateError(DOWNLOAD_TIMEOUT) from None
        except (OSError, http.client.HTTPException, ValueError):
            raise UpdateError(DOWNLOAD_FAILED) from None
        if cancelled():
            raise UpdateError(DOWNLOAD_CANCELLED)
        if time.monotonic() >= deadline:
            raise UpdateError(DOWNLOAD_TIMEOUT)
        if not chunk:
            break
        if not isinstance(chunk, (bytes, bytearray)):
            raise UpdateError(DOWNLOAD_FAILED)
        received += len(chunk)
        if received > size:
            raise UpdateError(DOWNLOAD_SIZE)
        digest.update(chunk)
        try:
            written = stream.write(chunk)
            if written is not None and written != len(chunk):
                raise UpdateError(SAVE_FAILED)
        except (OSError, ValueError):
            raise UpdateError(SAVE_FAILED) from None
        if progress is not None:
            progress(received)
    if received != size:
        raise UpdateError(DOWNLOAD_SIZE)
    if digest.hexdigest() != expected_hash:
        raise UpdateError(DOWNLOAD_HASH)
    flush = getattr(stream, "flush", None)
    if callable(flush):
        try:
            flush()
        except (OSError, ValueError):
            raise UpdateError(SAVE_FAILED) from None


def _content_length(response):
    value = response.getheader("Content-Length")
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 20 or _DIGITS.fullmatch(value) is None:
        return -1
    return int(value)


def _redirect_target(current, location):
    if (not isinstance(location, str) or not location
            or len(location) > MAX_URL_CHARS
            or any(ord(c) <= 0x20 or ord(c) == 0x7f for c in location)):
        return None
    try:
        return urljoin(current, location)
    except ValueError:
        return None


def _parse_https(url):
    if not isinstance(url, str) or not url.isascii() or len(url) > MAX_URL_CHARS:
        return None
    if any(ord(c) <= 0x20 or ord(c) == 0x7f for c in url):
        return None
    try:
        parsed = urlsplit(url)
        port = parsed.port
        host = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme != "https" or "@" in parsed.netloc or parsed.fragment:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if not host or port not in (None, 443):
        return None
    return parsed, host.lower()


def _is_api_url(url):
    parsed_host = _parse_https(url)
    if parsed_host is None:
        return False
    parsed, host = parsed_host
    return host == API_HOST and parsed.path == f"/repos/{REPOSITORY}/releases"


def _is_download_url(url, allow_github):
    parsed_host = _parse_https(url)
    if parsed_host is None:
        return False
    parsed, host = parsed_host
    if not parsed.path or parsed.path == "/":
        return False
    if host in ASSET_HOSTS:
        return True
    if not allow_github or host != "github.com":
        return False
    prefix = f"/{REPOSITORY}/releases/download/"
    if not parsed.path.lower().startswith(prefix.lower()) or len(parsed.path) <= len(prefix):
        return False
    decoded = unquote(parsed.path)
    parts = decoded.split("/")[1:]
    minimum = len([part for part in prefix.split("/") if part]) + 2
    if "\\" in decoded or len(parts) < minimum:
        return False
    return not any(part in ("", ".", "..") for part in parts)


def _parse_version(text):
    if not isinstance(text, str) or len(text) > 128:
        return None
    match = _SEMVER.fullmatch(text)
    if match is None:
        return None
    major, minor, patch, prerelease, _build = match.groups()
    return (
        int(major),
        int(minor),
        int(patch),
        None if prerelease is None else tuple(prerelease.split(".")),
    )


def _compare(left, right):
    if left[:3] != right[:3]:
        return -1 if left[:3] < right[:3] else 1
    left_pre, right_pre = left[3], right[3]
    if left_pre is None or right_pre is None:
        return (left_pre is None) - (right_pre is None)
    for a, b in zip(left_pre, right_pre):
        if a == b:
            continue
        a_numeric, b_numeric = a.isdigit(), b.isdigit()
        if a_numeric and b_numeric:
            return -1 if int(a) < int(b) else 1
        if a_numeric != b_numeric:
            return -1 if a_numeric else 1
        return -1 if a < b else 1
    return (len(left_pre) > len(right_pre)) - (len(left_pre) < len(right_pre))


def _version_text(parsed):
    major, minor, patch, prerelease = parsed
    core = f"{major}.{minor}.{patch}"
    if prerelease is None:
        return core, core
    return f"{core}-{'.'.join(prerelease)}", core


def _asset_names(version, core, platform):
    if platform == "macos":
        suffixes = ("macOS-arm64.dmg", "macOS-arm64.zip")
    elif platform == "windows":
        suffixes = ("Windows-x64-Setup.exe",)
    else:
        suffixes = ("Android.apk",)
    versions = (version,) if version == core else (version, core)
    return [f"Foldmail-{item}-{suffix}" for suffix in suffixes for item in versions]


def _find_asset(entry, version, core, platform):
    items = entry.get("assets")
    if not isinstance(items, list):
        return None
    by_name = {}
    for item in items:
        if isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str) and name not in by_name:
                by_name[name] = item
    for name in _asset_names(version, core, platform):
        item = by_name.get(name)
        if item is None:
            continue
        expected = (f"https://github.com/{REPOSITORY}/releases/download/"
                    f"{quote(entry['tag_name'], safe='')}/{name}")
        if item.get("browser_download_url") != expected or item.get("state", "uploaded") != "uploaded":
            continue
        asset = _asset_from(name, item)
        if asset is not None:
            return asset
    return None


def _asset_from(name, item):
    size = item.get("size")
    digest = item.get("digest")
    url = item.get("browser_download_url")
    if type(size) is not int or not 0 < size <= MAX_ASSET_BYTES:
        return None
    if not isinstance(digest, str) or digest[:7].lower() != "sha256:":
        return None
    sha256 = digest[7:]
    if _HEX64.fullmatch(sha256) is None:
        return None
    if not isinstance(url, str) or not _is_download_url(url, allow_github=True):
        return None
    return Asset(name=name, size=size, url=url, sha256=sha256.lower())
