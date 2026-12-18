"""One short-lived, pinned TLS connection between two Foldmail devices.

The session worker owns all I/O. Other threads may call close() at any time.
Only the desktop hosting an invitation needs the certificate generator.
"""
from contextlib import nullcontext, suppress
from datetime import datetime, timedelta, timezone
import errno
from functools import wraps
import hashlib
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
import math
from pathlib import Path
import re
import secrets
import select
import socket
import ssl
import struct
import sys
import tempfile
import threading
import time


_PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_DIRECTIONS = {"send": "receive", "receive": "send"}
_INVITATION = re.compile(
    r"FOLDMAIL1:([0-9.]{7,15}):([1-9][0-9]{3,4}):(send|receive):([a-f0-9]{64}):([a-f0-9]{64})")
_FRAME_LIMIT = 65536
_NETWORK_ERROR = "请检查两台设备是否连接同一局域网，并检查防火墙、访客网络隔离和 VPN 设置。"
_INVALID = "迁移数据无效，请重新扫码。"


class TransportError(OSError):
    """Safe to display. Never include invitation, frame or library error text."""


def _mac_networks():
    import ctypes as ct

    class IfAddr(ct.Structure):
        pass

    pointer = ct.POINTER(IfAddr)
    # Prefix of Darwin's struct ifaddrs. The sockaddr_in address starts at byte 4.
    IfAddr._fields_ = [("next", pointer), ("name", ct.c_char_p), ("flags", ct.c_uint),
                       ("address", ct.c_void_p), ("mask", ct.c_void_p)]
    libc = ct.CDLL(None)
    libc.getifaddrs.argtypes = [ct.POINTER(pointer)]
    libc.freeifaddrs.argtypes = [pointer]
    head = pointer()
    if libc.getifaddrs(ct.byref(head)):
        raise OSError(_NETWORK_ERROR)
    try:
        current = head
        while current:
            item = current.contents
            current = item.next
            if not (item.address and item.mask and re.fullmatch(rb"en[0-9]+", item.name)):
                continue
            if item.flags & 0x41 != 0x41 or ct.string_at(item.address, 2)[1] != socket.AF_INET:
                continue  # IFF_UP | IFF_RUNNING
            address = socket.inet_ntoa(ct.string_at(item.address + 4, 4))
            mask = socket.inet_ntoa(ct.string_at(item.mask + 4, 4))
            yield f"{address}/{mask}", socket.if_nametoindex(item.name.decode("ascii"))
    finally:
        libc.freeifaddrs(head)


class _MacNetworkWatch:
    """Observe Wi-Fi changes even when both routers assign identical addresses."""

    def __init__(self):
        import ctypes as ct

        self.lib = ct.CDLL(None)
        self.token = ct.c_int()
        self.flag = ct.c_int()
        if self.lib.notify_register_check(b"com.apple.system.config.network_change", ct.byref(self.token)):
            raise TransportError(_NETWORK_ERROR)
        self.changed()  # The first check initializes the notification counter.

    def changed(self):
        import ctypes as ct

        return self.lib.notify_check(self.token, ct.byref(self.flag)) != 0 or self.flag.value != 0

    def close(self):
        self.lib.notify_cancel(self.token)


def _windows_networks():
    import ctypes as ct

    class Unicast(ct.Structure):
        pass

    class Adapter(ct.Structure):
        pass

    # IP_ADAPTER_UNICAST_ADDRESS_LH and IP_ADAPTER_ADDRESSES_LH through
    # OnLinkPrefixLength and OperStatus. The desktop runtime is Windows x64.
    uint = ct.c_uint32
    ptr = ct.c_void_p
    Unicast._fields_ = [
        ("length", uint), ("flags", uint), ("next", ct.POINTER(Unicast)),
        ("address", ptr), ("address_length", ct.c_int), ("padding", uint),
        ("prefix_origin", uint), ("suffix_origin", uint), ("dad_state", uint),
        ("valid", uint), ("preferred", uint), ("lease", uint), ("prefix", ct.c_ubyte)]
    Adapter._fields_ = [
        ("length", uint), ("index", uint), ("next", ct.POINTER(Adapter)),
        ("name", ptr), ("unicast", ct.POINTER(Unicast)), ("other_addresses_and_names", ptr * 6),
        ("physical", ct.c_ubyte * 8), ("physical_length", uint), ("flags", uint),
        ("mtu", uint), ("kind", uint), ("status", uint)]
    get = ct.WinDLL("iphlpapi.dll").GetAdaptersAddresses
    get.argtypes, get.restype = (uint, uint, ptr, ptr, ct.POINTER(uint)), uint
    size = uint(15000)
    for _ in range(3):
        buffer = ct.create_string_buffer(size.value)
        result = get(socket.AF_INET, 0, None, buffer, ct.byref(size))
        if result != 111:  # ERROR_BUFFER_OVERFLOW
            break
    if result == 232:  # ERROR_NO_DATA
        return
    if result:
        raise OSError(_NETWORK_ERROR)
    current = ct.cast(buffer, ct.POINTER(Adapter))
    while current:
        adapter = current.contents
        current = adapter.next
        if adapter.status != 1 or adapter.kind not in (6, 71):  # Ethernet or Wi-Fi
            continue
        entry = adapter.unicast
        while entry:
            item = entry.contents
            entry = item.next
            if item.dad_state != 4 or not item.address or item.address_length < 16:
                continue  # IpDadStatePreferred
            address = socket.inet_ntoa(ct.string_at(item.address + 4, 4))
            yield f"{address}/{item.prefix}", adapter.index


def _desktop_networks():
    if sys.platform == "darwin":
        return _mac_networks()
    if sys.platform == "win32":
        return _windows_networks()
    return ()


def _private(ip):
    return any(ip in block for block in _PRIVATE)


def parse_invitation(value):
    """Validate fixed fields before consulting any local network or opening a socket."""
    match = _INVITATION.fullmatch(value) if isinstance(value, str) and len(value) <= 180 else None
    if not match:
        raise TransportError(_INVALID)
    address, port, remote, pin, token = match.groups()
    try:
        ip = IPv4Address(address)
    except ValueError:
        raise TransportError(_INVALID) from None
    if not _private(ip) or not 1024 <= int(port) <= 65535:
        raise TransportError(_INVALID)
    return ip, int(port), remote, pin, token


def _networks(device):
    if device is None:
        candidates = _desktop_networks()
    else:
        addresses = json.loads(str(device.transferNetworks()))
        if not isinstance(addresses, list):
            raise OSError(_NETWORK_ERROR)
        candidates = ((address, None) for address in addresses)
    result = []
    for address, index in candidates:
        if not isinstance(address, str):
            continue
        try:
            local = IPv4Interface(address)
        except ValueError:
            continue
        network = local.network
        if (_private(network.network_address) and _private(network.broadcast_address)
                and local.ip not in (network.network_address, network.broadcast_address)):
            result.append((local, index))
    return list(dict.fromkeys(result))


def interfaces(device=None):
    if device is not None:
        return []
    try:
        return list(dict.fromkeys(str(local.ip) for local, _ in _networks(None)))
    except OSError:
        return []


def _peer(local, ip, networks):
    network = local.network
    return (ip in network and ip not in (network.network_address, network.broadcast_address)
            and all(ip != other.ip for other, _ in networks))


def _bind_interface(tcp, index):
    if sys.platform == "darwin":
        option, value = 25, index  # IP_BOUND_IF
    elif sys.platform == "win32":
        option, value = 31, struct.pack("!I", index)  # IP_UNICAST_IF
    else:
        raise OSError(_NETWORK_ERROR)
    tcp.setsockopt(socket.IPPROTO_IP, option, value)
    if tcp.getsockopt(socket.IPPROTO_IP, option) != index:
        raise OSError(_NETWORK_ERROR)


def _server_credentials():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Foldmail")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(minutes=10)).sign(key, hashes.SHA256()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.num_tickets = 0
    # load_cert_chain requires a path. Only an encrypted ephemeral key reaches
    # disk, and the directory is removed before the listener is created.
    password = secrets.token_hex(32).encode("ascii")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "pair.pem"
        path.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password)))
        context.load_cert_chain(str(path), password=password)
    return context, cert.fingerprint(hashes.SHA256()).hex()


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _validate(value, depth=0):
    if depth > 16:
        raise ValueError
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError
            key.encode("utf-8")
            _validate(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _validate(item, depth + 1)
    elif isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError
    elif value is not None and not isinstance(value, int):
        raise ValueError


def _encode(message):
    try:
        if not isinstance(message, dict):
            raise ValueError
        _validate(message)
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(data) > _FRAME_LIMIT:
            raise ValueError
        return struct.pack("!I", len(data)) + data
    except (ValueError, TypeError, RecursionError):
        raise TransportError(_INVALID) from None


def _decode(data):
    try:
        message = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
        if not isinstance(message, dict):
            raise ValueError
        _validate(message)
        return message
    except (ValueError, RecursionError):
        raise TransportError(_INVALID) from None


def _frame_size(header):
    size, = struct.unpack_from("!I", header)
    if not 0 < size <= _FRAME_LIMIT:
        raise TransportError(_INVALID)
    return size


def _abort_on_failure(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except TransportError:
            self.close()
            raise
        except Exception:
            # Native socket, TLS and Android bridge errors can contain private data.
            self.close()
            raise TransportError(_NETWORK_ERROR) from None
    return guarded


class Transport:
    def __init__(self, device=None):
        self._device = device
        self._lock = threading.Lock()
        self._closed = False
        self._paired = False
        self._listener = self._conn = None
        self._offer = None
        self._network = self._watch = None
        self._deadline = self._next_check = 0
        self._buffer = bytearray()

    def close(self):
        with self._lock:
            self._closed = True
            if self._watch is not None:
                self._watch.close()
                self._watch = None
            self._disconnect()

    def _disconnect(self):
        self._paired = False
        self._offer = None
        self._buffer.clear()
        for tcp in (self._listener, self._conn):
            if tcp is not None:
                with suppress(OSError):
                    tcp.shutdown(socket.SHUT_RDWR)
                with suppress(OSError):
                    tcp.close()
        self._listener = self._conn = None

    def _alive(self):
        if self._closed:
            raise TransportError("迁移连接已关闭，请重新扫码。")
        if time.monotonic() >= self._deadline:
            raise TransportError("迁移已超时，请重新扫码。")

    def _verify(self, force=False):
        self._alive()
        if force or time.monotonic() >= self._next_check:
            with self._lock:
                self._alive()
                if self._watch is not None and self._watch.changed():
                    raise TransportError("局域网已变化，请重新扫码。")
            if self._network not in _networks(self._device):
                raise TransportError("局域网已变化，请重新扫码。")
            self._next_check = time.monotonic() + 0.5
            self._alive()

    def _open(self, network, hosting):
        local, index = network
        address = str(local.ip)
        with self._lock:
            if self._closed or self._network is not None:
                raise TransportError(_INVALID)
            self._network = network
            if self._device is None and sys.platform == "darwin":
                self._watch = _MacNetworkWatch()
            self._deadline = time.monotonic() + (120 if hosting else 10)
            tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if hosting:
                self._listener = tcp
            else:
                self._conn = tcp
            tcp.setblocking(False)
            tcp.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
            if self._device is None:
                _bind_interface(tcp, index)
            elif not self._device.bindTransferSocket(tcp.fileno(), address):
                raise TransportError(_NETWORK_ERROR)
            if hosting and sys.platform == "win32":
                tcp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            tcp.bind((address, 0))
            return tcp

    def _wait(self, tcp, writing):
        # select is the only blocking socket operation. Never hold the lock
        # while waiting. Some platforms do not wake select on a concurrent close.
        while True:
            self._verify()
            ready = select.select([] if writing else [tcp], [tcp] if writing else [], [tcp], 0.25)
            if any(ready):
                return

    def _io(self, tcp, operation, *args, guard=nullcontext):
        while True:
            self._verify()
            # The mailbox version check and a single non-blocking write are atomic.
            # Release both locks before waiting for readiness or rechecking the network.
            with guard(), self._lock:
                self._alive()
                try:
                    return operation(*args)
                except (ssl.SSLWantReadError, BlockingIOError):
                    writing = False
                except ssl.SSLWantWriteError:
                    writing = True
            self._wait(tcp, writing)

    def _handshake(self, context, hosting):
        with self._lock:
            self._alive()
            tls = context.wrap_socket(self._conn, server_side=hosting, do_handshake_on_connect=False)
            self._conn = tls
        self._io(tls, tls.do_handshake)
        self._verify(force=True)
        return tls

    @_abort_on_failure
    def host(self, address, direction):
        if self._device is not None or direction not in _DIRECTIONS:
            raise TransportError(_INVALID)
        matches = [item for item in _networks(None) if str(item[0].ip) == address]
        if len(matches) != 1:
            raise TransportError(_NETWORK_ERROR)
        context, pin = _server_credentials()
        token = secrets.token_hex(32)
        listener = self._open(matches[0], True)
        self._verify(force=True)
        with self._lock:
            self._alive()
            listener.listen(1)
            port = listener.getsockname()[1]
            self._offer = context, direction, token
            return f"FOLDMAIL1:{address}:{port}:{direction}:{pin}:{token}"

    @_abort_on_failure
    def accept(self):
        listener = self._listener
        if listener is None:
            raise TransportError(_INVALID)
        raw, (address, _) = self._io(listener, listener.accept)
        with self._lock:
            if self._closed:
                raw.close()
                raise TransportError(_INVALID)
            self._conn = raw
            # A failed handshake also consumes the invitation. Never let a
            # second connection take over an existing verification session.
            listener.close()
            self._listener = None
            context, direction, token = self._offer
            self._offer = None
            self._deadline = min(self._deadline, time.monotonic() + 10)
            raw.setblocking(False)
            raw.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
        if not _peer(self._network[0], IPv4Address(address), _networks(None)):
            raise TransportError(_NETWORK_ERROR)
        self._handshake(context, True)
        hello = self._receive()
        if (set(hello) != {"type", "direction", "token"} or hello["type"] != "pair"
                or hello["direction"] != _DIRECTIONS[direction]
                or not isinstance(hello["token"], str) or not secrets.compare_digest(token, hello["token"])):
            raise TransportError(_INVALID)
        code = f"{secrets.randbelow(1000000):06d}"
        self._write({"type": "paired", "code": code})
        return self._finish(code)

    @_abort_on_failure
    def join(self, invitation, direction, local_address=None):
        ip, port, remote, pin, token = parse_invitation(invitation)
        if direction not in _DIRECTIONS or remote != _DIRECTIONS[direction]:
            raise TransportError(_INVALID)
        networks = _networks(self._device)
        matches = [item for item in networks if _peer(item[0], ip, networks)
                   and (local_address is None or str(item[0].ip) == local_address)]
        if len(matches) != 1:
            raise TransportError(_NETWORK_ERROR)
        raw = self._open(matches[0], False)
        self._verify(force=True)
        with self._lock:
            self._alive()
            result = raw.connect_ex((str(ip), port))
        if result:
            if result not in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035):
                raise TransportError(_NETWORK_ERROR)
            self._wait(raw, True)
            with self._lock:
                self._alive()
                if raw.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                    raise TransportError(_NETWORK_ERROR)
        # Only this fresh context trusts a pinned certificate. No global trust
        # store, proxy, DNS resolution or TLS key log is used for this session.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        tls = self._handshake(context, False)
        with self._lock:
            self._alive()
            fingerprint = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
        if not secrets.compare_digest(pin, fingerprint):
            raise TransportError("设备证书不匹配，请重新扫码。")
        self._write({"type": "pair", "direction": direction, "token": token})
        reply = self._receive()
        if (set(reply) != {"type", "code"} or reply["type"] != "paired"
                or not isinstance(reply["code"], str) or not re.fullmatch("[0-9]{6}", reply["code"])):
            raise TransportError(_INVALID)
        return self._finish(reply["code"])

    def _finish(self, code):
        with self._lock:
            self._alive()
            self._paired = True
            self._deadline = time.monotonic() + 300
            return code

    def _write(self, message, guard=nullcontext):
        data = memoryview(_encode(message))
        self._verify(force=True)
        tls = self._conn
        while data:
            count = self._io(tls, tls.send, data, guard=guard)
            if not count:
                raise TransportError(_NETWORK_ERROR)
            data = data[count:]

    def _read(self, count):
        tls = self._conn
        while len(self._buffer) < count:
            chunk = self._io(tls, tls.recv, count - len(self._buffer))
            if not chunk:
                raise TransportError(_NETWORK_ERROR)
            with self._lock:
                self._alive()
                self._buffer.extend(chunk)
        with self._lock:
            self._alive()
            data = self._buffer[:count]
            del self._buffer[:count]
            return data

    def _receive(self):
        data = self._read(_frame_size(self._read(4)))
        self._verify(force=True)
        return _decode(data)

    @_abort_on_failure
    def send(self, message, guard=nullcontext):
        if not self._paired:
            raise TransportError(_INVALID)
        self._write(message, guard)

    @_abort_on_failure
    def recv(self):
        if not self._paired:
            raise TransportError(_INVALID)
        return self._receive()

    @_abort_on_failure
    def finish_receive(self):
        """Release TLS and all frames. Keep only the local network watch until import ends."""
        if not self._paired:
            raise TransportError(_INVALID)
        try:
            self._write({"type": "received"})
        except TransportError:
            raise  # Timeout, network change or explicit cancellation.
        except OSError:
            # The peer can lose its receipt even though the complete data frame arrived.
            pass
        self._verify(force=True)
        with self._lock:
            self._alive()
            self._disconnect()

    @_abort_on_failure
    def check(self):
        self._verify(force=True)
        if not self._paired:
            return
        # SSLSocket has no MSG_PEEK. Keep any bytes already sent by a faster
        # peer, bounded to one frame, and detect EOF even during a UI wait.
        with self._lock:
            self._alive()
            try:
                chunk = self._conn.recv(_FRAME_LIMIT + 5 - len(self._buffer))
            except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                return
            if not chunk:
                raise TransportError(_NETWORK_ERROR)
            self._buffer.extend(chunk)
            if len(self._buffer) >= 4 and len(self._buffer) > 4 + _frame_size(self._buffer):
                raise TransportError(_INVALID)
