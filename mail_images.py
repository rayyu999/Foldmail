"""Bounded bitmap data URLs and anonymous, public HTTPS image requests."""
import base64
import http.client
import ipaddress
import re
import socket
import ssl
import struct
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from urllib.parse import quote, urljoin, urlsplit


_MAX_BYTES = 3 * 1024 * 1024
_MAX_PIXELS = 16_000_000
_MAX_REDIRECTS = 3
_TIMEOUT = 10
_DNS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="image-dns")
_FAKE_IP = ipaddress.ip_network("198.18.0.0/15")
_LOCAL_SUFFIXES = (".localhost", ".local", ".localdomain", ".internal", ".lan", ".home",
                   ".corp", ".arpa", ".onion", ".test", ".invalid", ".example")
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")
_PNG = b"\x89PNG\r\n\x1a\n"


def _require(valid):
    if not valid:
        raise ValueError


def _png_size(raw):
    _require(raw[8:16] == b"\0\0\0\rIHDR")
    width, height, depth, color, compression, filters, interlace = struct.unpack_from(">IIBBBBB", raw, 16)
    depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    _require(depth in depths.get(color, ()) and compression == filters == 0 and interlace <= 1)
    pos = 8
    pixels = False
    view = memoryview(raw)
    while pos < len(raw):
        length, kind = struct.unpack_from(">I4s", raw, pos)
        end = pos + 8 + length
        _require(end + 4 <= len(raw) and zlib.crc32(view[pos + 4:end]) == struct.unpack_from(">I", raw, end)[0])
        _require(kind != b"IHDR" or pos == 8)
        # APNG frame dimensions are independent of the main image.
        _require(kind not in (b"acTL", b"fcTL", b"fdAT"))
        if kind == b"IDAT" and length:
            pixels = True
        if kind == b"IEND":
            _require(pixels and length == 0 and end + 4 == len(raw))
            return width, height
        pos = end + 4
    raise ValueError


def _jpeg_size(raw):
    _require(raw.endswith(b"\xff\xd9"))
    pos = 2
    size = None
    while pos < len(raw):
        _require(raw[pos] == 0xff)
        while raw[pos] == 0xff:
            pos += 1
        marker = raw[pos]
        length = struct.unpack_from(">H", raw, pos + 1)[0]
        end = pos + 1 + length
        _require(length >= 2 and end < len(raw) - 2)
        if marker in (0xc0, 0xc1, 0xc2):
            depth, height, width, components = struct.unpack_from(">BHHB", raw, pos + 3)
            _require(size is None and depth == 8 and components in (1, 3, 4) and length == 8 + 3 * components)
            size = width, height
        elif marker == 0xda:  # Start of scan. Never interpret entropy-coded bytes as segment lengths.
            _require(size and length == 6 + 2 * raw[pos + 3])
            return size
        else:
            _require(marker in (0xc4, 0xdb, 0xdd, 0xfe) or 0xe0 <= marker <= 0xef)
        pos = end
    raise ValueError


def _palette_bytes(flags):
    return 3 * (2 << (flags & 7)) if flags & 0x80 else 0


def _gif_size(raw):
    width, height = struct.unpack_from("<HH", raw, 6)
    pos = 13 + _palette_bytes(raw[10])
    pixels = 0
    while pos < len(raw):
        marker = raw[pos]
        if marker == 0x3b:  # Trailer
            _require(pixels and pos + 1 == len(raw))
            return width, height
        if marker == 0x2c:  # Image descriptor and optional local color table
            x, y, w, h, flags = struct.unpack_from("<HHHHB", raw, pos + 1)
            pixels += w * h
            _require(w and h and x + w <= width and y + h <= height and pixels <= _MAX_PIXELS)
            pos += 10 + _palette_bytes(flags)
            _require(2 <= raw[pos] <= 8 and raw[pos + 1] != 0)
            pos += 1
        elif marker == 0x21:  # Extension label
            pos += 2
        else:
            raise ValueError
        while raw[pos]:
            pos += 1 + raw[pos]
        pos += 1
    raise ValueError


def _webp_size(raw):
    _require(struct.unpack_from("<I", raw, 4)[0] == len(raw) - 8)
    pos = 12
    canvas = size = None
    while pos < len(raw):
        kind, length = struct.unpack_from("<4sI", raw, pos)
        start = pos + 8
        pos = start + length + (length & 1)
        _require(pos <= len(raw) and kind not in (b"ANIM", b"ANMF"))
        if kind == b"VP8X":
            _require(start == 20 and length == 10 and not raw[start] & 2)
            canvas = (1 + int.from_bytes(raw[start + 4:start + 7], "little"),
                      1 + int.from_bytes(raw[start + 7:start + 10], "little"))
        elif kind == b"VP8L":
            _require(size is None and length > 5 and raw[start] == 0x2f)
            bits = struct.unpack_from("<I", raw, start + 1)[0]
            _require(bits >> 29 == 0)
            size = (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1
        elif kind == b"VP8 ":
            _require(size is None and length > 10 and not raw[start] & 1)
            _require(raw[start + 3:start + 6] == b"\x9d\x01\x2a")
            width, height = struct.unpack_from("<HH", raw, start + 6)
            size = width & 0x3fff, height & 0x3fff
    _require(size and (canvas is None or canvas == size))
    return size


def _bmp_size(raw):
    # Only uncompressed Windows bitmaps. Other BMP variants can wrap a JPEG or PNG.
    length, offset, dib, width, height, planes, depth, encoding = struct.unpack_from("<I4xIIiiHHI", raw, 2)
    _require(length == len(raw) and dib == 40 and offset >= 54 and width > 0)
    _require(planes == 1 and depth in (24, 32) and encoding == 0)
    row = ((width * depth + 31) // 32) * 4
    _require(offset + row * abs(height) == length)
    return width, abs(height)


def _bitmap_type(raw):
    _require(isinstance(raw, bytes) and 0 < len(raw) <= _MAX_BYTES)
    if raw.startswith(_PNG):
        mime, size = "image/png", _png_size(raw)
    elif raw.startswith(b"\xff\xd8"):
        mime, size = "image/jpeg", _jpeg_size(raw)
    elif raw.startswith((b"GIF87a", b"GIF89a")):
        mime, size = "image/gif", _gif_size(raw)
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime, size = "image/webp", _webp_size(raw)
    elif raw.startswith(b"BM"):
        mime, size = "image/bmp", _bmp_size(raw)
    else:
        raise ValueError
    width, height = size
    _require(min(width, height) > 2 and width * height <= _MAX_PIXELS)
    return mime


def image_data(raw: bytes) -> str:
    """Check embedded and remote images by content before exposing them to the page."""
    try:
        mime = _bitmap_type(raw)
        return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    except (ValueError, IndexError, struct.error):
        return ""


def _public_ip(ip):
    _require(ip.is_global and not ip.is_multicast and not ip.is_reserved)
    if ip.version == 6:
        # Exclude scoped, mapped and transition addresses, including NAT64 and 6to4.
        _require(ip.scope_id is None and ip in _GLOBAL_V6 and not ip.sixtofour and not ip.teredo)
    return str(ip)


def _check_url(value):
    _require(isinstance(value, str) and 0 < len(value) <= 8192
             and not re.search(r'[\s\x00-\x1f\x7f\\<>"\u202a-\u202e\u2066-\u2069]', value))


def _target(url):
    _check_url(url)
    parts = urlsplit(url)
    host = parts.hostname
    _require(parts.scheme == "https" and host and parts.username is None and "%" not in parts.netloc)
    authority = f"[{host}]" if ":" in host else host
    _require(parts.netloc.lower() in (authority, authority + ":443"))
    host = host.encode("idna").decode("ascii")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        _require("." in host and len(host) <= 253 and all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")
        ))
        # Exclude special-use names and legacy numeric forms (e.g. 0177.1 or 0x7f.1).
        _require(not host.endswith(_LOCAL_SUFFIXES) and re.search("[a-z]", host.rsplit(".", 1)[1])
                 and not re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:[.](?:0x[0-9a-f]+|[0-9]+))*", host))
    else:
        _public_ip(literal)
    safe = "/%:@!$&'()*+,;="
    target = quote(parts.path or "/", safe=safe)
    if parts.query:
        target += "?" + quote(parts.query, safe=safe + "?")
    return host, target


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _lookup(host, vpn):
    if vpn is not None:
        return [ipaddress.ip_address(str(record.getHostAddress())) for record in vpn.getAllByName(host)]
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    ips = []
    for family, _, _, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        _require(family == (socket.AF_INET if ip.version == 4 else socket.AF_INET6))
        _require(len(address) == 2 or address[3] == 0)
        ips.append(ip)
    return ips


def _synthetic(ips):
    # Do not dial the subnet base, common gateway/DNS slots or broadcast address.
    return (len(ips) == 1 and ips[0] in _FAKE_IP
            and _FAKE_IP[3] < ips[0] < _FAKE_IP.broadcast_address)


def _resolve(host, vpn, device):
    ips = _lookup(host, vpn)
    if not ips:
        raise OSError
    if _synthetic(ips):
        # A VPN alone is insufficient. Confirm distinct synthetic mappings on this
        # very network, without sending the sender's host to any other resolver.
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError
        interface = None
        if vpn is None:
            # Desktop DNS uses the system resolver. Both addresses must route
            # through the same verified tunnel, and the socket is bound to it.
            tunnel = getattr(device, "imageTunnel", None)
            _require(tunnel is not None)
            interface = tunnel(str(ips[0]))
            _require(interface)
        probe = "github.com" if host != "github.com" else "raw.githubusercontent.com"
        check = _lookup(probe, vpn)
        _require(_synthetic(check) and check != ips)
        if interface is not None:
            _require(tunnel(str(check[0])) == interface)
        return [(socket.AF_INET, str(ips[0]), interface)]
    # A single unsafe or mixed result rejects the entire set before any connect.
    return [(socket.AF_INET if ip.version == 4 else socket.AF_INET6, _public_ip(ip), None) for ip in ips]


class _Route:
    """Keep the network selected at the start, but recheck reading permission at each step."""

    def __init__(self, device, allowed):
        self.device = device
        self.vpn = device.imageVpn() if device is not None else None
        self.allowed = allowed

    def check(self):
        if self.allowed is not None and not self.allowed():
            raise OSError

    def addresses(self, host, deadline):
        self.check()
        timeout = _remaining(deadline)
        lookup = _DNS.submit(_resolve, host, self.vpn, self.device)
        try:
            return lookup.result(timeout=timeout)
        finally:
            lookup.cancel()

    def bind(self, tcp, ip, interface):
        self.check()
        if interface is not None and not self.device.bindImageTunnel(tcp, ip, interface):
            raise OSError
        if self.vpn is not None and not self.device.bindImageVpn(self.vpn, tcp.fileno()):
            raise OSError


class _ImageConnection(http.client.HTTPSConnection):
    def __init__(self, host, deadline, route):
        super().__init__(host, 443, timeout=_remaining(deadline), context=ssl.create_default_context())
        self.deadline = deadline
        self.route = route

    def connect(self):
        for family, ip, interface in self.route.addresses(self.host, self.deadline):
            with socket.socket(family, socket.SOCK_STREAM) as tcp:
                self.route.bind(tcp, ip, interface)
                tcp.settimeout(min(4, _remaining(self.deadline)))
                try:
                    tcp.connect((ip, 443))
                except OSError:
                    continue
                tcp.settimeout(_remaining(self.deadline))
                self.sock = self._context.wrap_socket(tcp, server_hostname=self.host)
                return
        raise OSError


def _body(response):
    _require(response.status == 200 and response.getheader("Content-Encoding", "identity").lower() == "identity")
    mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
    length = response.getheader("Content-Length")
    transfer = response.getheader("Transfer-Encoding")
    _require(transfer is None or (transfer.lower() == "chunked" and length is None))
    if length is not None:
        _require(re.fullmatch(r"[0-9]+", length) and 0 < int(length) <= _MAX_BYTES)
    raw = bytearray()
    while len(raw) <= _MAX_BYTES:
        block = response.read1(min(64 * 1024, _MAX_BYTES + 1 - len(raw)))
        if not block:
            break
        raw.extend(block)
    _require(len(raw) <= _MAX_BYTES and (length is None or len(raw) == int(length)))
    data = bytes(raw)
    actual = _bitmap_type(data)
    _require(mime in ("", "application/octet-stream", actual))
    return data


def _expire(sock):
    # A peer can send one byte at a time without triggering an inactivity timeout.
    with suppress(OSError):
        socket.socket.shutdown(sock, socket.SHUT_RDWR)


@contextmanager
def _request(host, target, deadline, route):
    with closing(_ImageConnection(host, deadline, route)) as connection:
        connection.connect()
        route.check()
        timer = threading.Timer(_remaining(deadline), _expire, (connection.sock,))
        timer.daemon = True
        timer.start()
        try:
            connection.request("GET", target, headers={"Connection": "close"})
            with connection.getresponse() as response:
                yield response
        finally:
            timer.cancel()


def download(url, device=None, *, allowed=None):
    """Return bytes and a fixed status. Pin one VPN across DNS, sockets and redirects."""
    deadline = time.monotonic() + _TIMEOUT
    try:
        route = _Route(device, allowed)
        for hop in range(_MAX_REDIRECTS + 1):
            host, target = _target(url)
            with _request(host, target, deadline, route) as response:
                if response.status == 200:
                    try:
                        raw = _body(response)
                    except (ValueError, IndexError, struct.error):
                        return b"", "bitmap"
                    _remaining(deadline)
                    return raw, ""
                if response.status not in (301, 302, 303, 307, 308) or hop >= _MAX_REDIRECTS:
                    return b"", "server"
                location = response.getheader("Location")
                _check_url(location)
                url = urljoin(url, location)
    except ssl.SSLCertVerificationError:
        return b"", "certificate"
    except ValueError:
        return b"", "address"
    except Exception:
        # Transport and parser errors can include private URLs or server-controlled text.
        return b"", "network"


def fetch_remote(url: str) -> bytes:
    """Anonymous public HTTPS fetch without an Android VPN context."""
    return download(url)[0]
