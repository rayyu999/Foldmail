"""Verify and bind the OS route for a synthetic IPv4 destination. No DNS or shell."""
import ctypes
import re
import socket
import struct
import subprocess
import sys


def _mac_route(address):
    result = subprocess.run(
        ["/sbin/route", "-n", "get", "-inet", address], check=True, timeout=1,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"})
    match = re.search(rb"^\s*interface:\s*([a-zA-Z0-9]+)\s*$", result.stdout, re.MULTILINE)
    if not match:
        raise OSError
    name = match[1].decode("ascii")
    return socket.if_nametoindex(name), name


def _windows_route(address):
    from ctypes import wintypes
    dword = wintypes.DWORD

    class InterfaceRow(ctypes.Structure):
        # IP Helper MIB_IFROW. Only the type and driver description are used.
        _fields_ = [("name", wintypes.WCHAR * 256), ("index", dword), ("kind", dword),
                    ("mtu", dword), ("speed", dword), ("physical_size", dword),
                    ("physical", ctypes.c_ubyte * 8), ("status_and_counters", dword * 15),
                    ("description_size", dword), ("description", ctypes.c_char * 256)]

    api = ctypes.WinDLL("iphlpapi.dll")
    best = api.GetBestInterface
    best.argtypes, best.restype = (dword, ctypes.POINTER(dword)), dword
    get = api.GetIfEntry
    get.argtypes, get.restype = (ctypes.POINTER(InterfaceRow),), dword
    index = dword()
    if best(int.from_bytes(socket.inet_aton(address), "little"), ctypes.byref(index)):
        raise OSError
    row = InterfaceRow(index=index.value)
    if get(ctypes.byref(row)):
        raise OSError
    return row.index, row.kind, row.description.decode("ascii", "ignore")


def tunnel(address):
    if sys.platform == "darwin":
        index, name = _mac_route(address)
        if re.fullmatch(r"(?:utun|tun|ipsec)[0-9]+", name):
            return index
    elif sys.platform == "win32":
        index, kind, driver = _windows_route(address)
        # IF_TYPE_TUNNEL, or a known tunnel driver reporting IF_TYPE_PROP_VIRTUAL.
        if kind == 131 or (kind == 53 and re.match(r"(?:Wintun|WireGuard)\b", driver, re.I)):
            return index
    return None


def bind(tcp, address, index):
    if not index or tunnel(address) != index:
        return False
    if sys.platform == "darwin":
        option = 25  # IP_BOUND_IF
        value = index
    elif sys.platform == "win32":
        option = 31  # IP_UNICAST_IF takes network byte order, getsockopt returns a host integer.
        value = struct.pack("!I", index)
    else:
        return False
    tcp.setsockopt(socket.IPPROTO_IP, option, value)
    return tcp.getsockopt(socket.IPPROTO_IP, option) == index and tunnel(address) == index
