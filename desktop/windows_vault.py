"""Encrypted per-account vault backed by Windows DPAPI for the current user."""
import ctypes
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading

_SUFFIX = ".vault"
_TMP_PREFIX = ".foldmail-tmp-"
_ID = re.compile(r"[A-Za-z0-9_-]{22}\Z")
_AAD_PREFIX = b"foldmail-windows-vault-v1\0"
# Omit CRYPTPROTECT_LOCAL_MACHINE so blobs stay bound to the current user.
_CRYPTPROTECT_UI_FORBIDDEN = 0x01

_INVALID_HANDLE_VALUE = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_READ_ATTRIBUTES = 0x00000080
_DELETE = 0x00010000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_FILE_SHARE_DELETE = 0x00000004
_OPEN_EXISTING = 3
_CREATE_NEW = 1
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_FILE_ATTRIBUTE_NORMAL = 0x00000080
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_TYPE_DISK = 1
_FILE_DISPOSITION_INFO_CLASS = 4
_ERROR_FILE_NOT_FOUND = 2
_ERROR_PATH_NOT_FOUND = 3

_RECORD_INVALID = "记录格式无效。"
_RECORD_DATA_INVALID = "记录包含无法保存的数据。"
_ID_INVALID = "记录编号无效。"
_DIR_CREATE = "无法创建存储目录。"
_DIR_ACCESS = "无法访问存储目录。"
_DIR_READ = "无法读取存储目录。"
_RECORD_BROKEN = "已保存的记录无法解密。"
_RECORD_INVALID_FILE = "已保存的记录无效。"
_SAVE_FAILED = "无法保存记录。"
_REMOVE_FAILED = "无法删除记录。"
_CRYPTO_UNAVAILABLE = "无法访问系统加密服务。"
_UNSUPPORTED = "当前系统不支持此存储。"


class VaultError(Exception):
    """A fixed, short, user-presentable storage error without sensitive details."""


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


class _FileTime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _ByHandleFileInformation(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", ctypes.c_uint32),
        ("ftCreationTime", _FileTime),
        ("ftLastAccessTime", _FileTime),
        ("ftLastWriteTime", _FileTime),
        ("dwVolumeSerialNumber", ctypes.c_uint32),
        ("nFileSizeHigh", ctypes.c_uint32),
        ("nFileSizeLow", ctypes.c_uint32),
        ("nNumberOfLinks", ctypes.c_uint32),
        ("nFileIndexHigh", ctypes.c_uint32),
        ("nFileIndexLow", ctypes.c_uint32),
    ]


class _FileDispositionInfo(ctypes.Structure):
    _fields_ = [("DeleteFile", ctypes.c_ubyte)]


_KERNEL32 = None
_CRYPT32 = None


def _api():
    global _KERNEL32, _CRYPT32
    if sys.platform != "win32":
        raise VaultError(_UNSUPPORTED)
    if _KERNEL32 is None or _CRYPT32 is None:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
            kernel32.CreateFileW.argtypes = [
                ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
            ]
            kernel32.CreateFileW.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            kernel32.ReadFile.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
            ]
            kernel32.ReadFile.restype = ctypes.c_int
            kernel32.WriteFile.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
            ]
            kernel32.WriteFile.restype = ctypes.c_int
            kernel32.FlushFileBuffers.argtypes = [ctypes.c_void_p]
            kernel32.FlushFileBuffers.restype = ctypes.c_int
            kernel32.GetFileInformationByHandle.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(_ByHandleFileInformation),
            ]
            kernel32.GetFileInformationByHandle.restype = ctypes.c_int
            kernel32.GetFileType.argtypes = [ctypes.c_void_p]
            kernel32.GetFileType.restype = ctypes.c_uint32
            kernel32.SetFileInformationByHandle.argtypes = [
                ctypes.c_void_p, ctypes.c_int,
                ctypes.POINTER(_FileDispositionInfo), ctypes.c_uint32,
            ]
            kernel32.SetFileInformationByHandle.restype = ctypes.c_int
            kernel32.DeleteFileW.argtypes = [ctypes.c_wchar_p]
            kernel32.DeleteFileW.restype = ctypes.c_int
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            crypt32.CryptProtectData.argtypes = [
                ctypes.POINTER(_DataBlob), ctypes.c_wchar_p, ctypes.POINTER(_DataBlob),
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                ctypes.POINTER(_DataBlob),
            ]
            crypt32.CryptProtectData.restype = ctypes.c_int
            crypt32.CryptUnprotectData.argtypes = [
                ctypes.POINTER(_DataBlob), ctypes.POINTER(ctypes.c_wchar_p),
                ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.POINTER(_DataBlob),
            ]
            crypt32.CryptUnprotectData.restype = ctypes.c_int
        except (OSError, AttributeError):
            raise VaultError(_CRYPTO_UNAVAILABLE) from None
        _KERNEL32, _CRYPT32 = kernel32, crypt32
    return _KERNEL32, _CRYPT32


def _record_id(name):
    if name.endswith(_SUFFIX):
        candidate = name[:-len(_SUFFIX)]
        if _ID.fullmatch(candidate):
            return candidate
    return None


def _aad(name):
    return _AAD_PREFIX + name.encode("ascii")


def _protect_data(entropy, plaintext):
    kernel32, crypt32 = _api()
    data_buffer = ctypes.create_string_buffer(plaintext)
    entropy_buffer = ctypes.create_string_buffer(entropy)
    input_blob = _DataBlob(len(plaintext), ctypes.addressof(data_buffer))
    entropy_blob = _DataBlob(len(entropy), ctypes.addressof(entropy_buffer))
    output_blob = _DataBlob()
    try:
        ok = crypt32.CryptProtectData(
            ctypes.byref(input_blob), None, ctypes.byref(entropy_blob),
            None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output_blob),
        )
        if not ok or not output_blob.pbData or output_blob.cbData == 0:
            raise VaultError(_SAVE_FAILED)
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        if len(plaintext):
            ctypes.memset(data_buffer, 0, len(plaintext))
        if output_blob.pbData:
            kernel32.LocalFree(output_blob.pbData)


def _unprotect_data(entropy, blob):
    kernel32, crypt32 = _api()
    data_buffer = ctypes.create_string_buffer(blob)
    entropy_buffer = ctypes.create_string_buffer(entropy)
    input_blob = _DataBlob(len(blob), ctypes.addressof(data_buffer))
    entropy_blob = _DataBlob(len(entropy), ctypes.addressof(entropy_buffer))
    output_blob = _DataBlob()
    try:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(input_blob), None, ctypes.byref(entropy_blob),
            None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output_blob),
        )
        if not ok or not output_blob.pbData or output_blob.cbData == 0:
            raise VaultError(_RECORD_BROKEN)
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        if output_blob.pbData:
            if output_blob.cbData:
                ctypes.memset(output_blob.pbData, 0, output_blob.cbData)
            kernel32.LocalFree(output_blob.pbData)


def _seal(name, plaintext):
    try:
        return _protect_data(_aad(name), plaintext)
    except VaultError:
        raise
    except Exception:
        raise VaultError(_SAVE_FAILED) from None


def _unseal(name, blob):
    try:
        return _unprotect_data(_aad(name), blob)
    except VaultError:
        raise
    except Exception:
        raise VaultError(_RECORD_BROKEN) from None


def _file_info(handle):
    kernel32, _ = _api()
    info = _ByHandleFileInformation()
    if not kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise OSError()
    return info


def _check_regular(info):
    attrs = info.dwFileAttributes
    if (attrs & (_FILE_ATTRIBUTE_REPARSE_POINT | _FILE_ATTRIBUTE_DIRECTORY)
            or info.nNumberOfLinks != 1):
        raise VaultError(_RECORD_INVALID_FILE)


def _open_directory(path, create):
    kernel32, _ = _api()
    text = os.fspath(path)
    if create:
        try:
            os.makedirs(text, exist_ok=True)
        except OSError:
            raise VaultError(_DIR_CREATE) from None
    handle = kernel32.CreateFileW(
        text, _GENERIC_READ,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE,
        None, _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle is None or handle == _INVALID_HANDLE_VALUE:
        code = ctypes.get_last_error()
        if not create and code in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND):
            return None
        raise VaultError(_DIR_ACCESS)
    try:
        try:
            info = _file_info(handle)
        except OSError:
            raise VaultError(_DIR_ACCESS) from None
        attrs = info.dwFileAttributes
        if not attrs & _FILE_ATTRIBUTE_DIRECTORY or attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise VaultError(_DIR_ACCESS)
    finally:
        kernel32.CloseHandle(handle)
    return text


def _read_record_file(directory, name):
    kernel32, _ = _api()
    path = os.path.join(directory, name)
    handle = kernel32.CreateFileW(
        path, _GENERIC_READ, _FILE_SHARE_READ | _FILE_SHARE_DELETE,
        None, _OPEN_EXISTING, _FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle is None or handle == _INVALID_HANDLE_VALUE:
        code = ctypes.get_last_error()
        if code in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND):
            raise FileNotFoundError
        raise VaultError(_RECORD_INVALID_FILE)
    try:
        try:
            info = _file_info(handle)
        except OSError:
            raise VaultError(_RECORD_INVALID_FILE) from None
        _check_regular(info)
        if kernel32.GetFileType(handle) != _FILE_TYPE_DISK:
            raise VaultError(_RECORD_INVALID_FILE)
        chunks = []
        buffer = ctypes.create_string_buffer(65536)
        buffer_ptr = ctypes.cast(buffer, ctypes.c_void_p)
        while True:
            read = ctypes.c_uint32(0)
            if not kernel32.ReadFile(handle, buffer_ptr, 65536, ctypes.byref(read), None):
                raise VaultError(_RECORD_INVALID_FILE)
            if read.value == 0:
                break
            chunks.append(buffer.raw[:read.value])
        return b"".join(chunks)
    finally:
        kernel32.CloseHandle(handle)


def _write_atomic(directory, name, blob):
    kernel32, _ = _api()
    temp = os.path.join(directory, _TMP_PREFIX + secrets.token_urlsafe(16))
    target = os.path.join(directory, name)
    handle = None
    created = False
    try:
        handle = kernel32.CreateFileW(
            temp, _GENERIC_WRITE | _FILE_READ_ATTRIBUTES, 0, None, _CREATE_NEW,
            _FILE_ATTRIBUTE_NORMAL | _FILE_FLAG_OPEN_REPARSE_POINT, None,
        )
        if handle is None or handle == _INVALID_HANDLE_VALUE:
            handle = None
            raise OSError()
        created = True
        _check_regular(_file_info(handle))
        if kernel32.GetFileType(handle) != _FILE_TYPE_DISK:
            raise OSError()
        buffer = ctypes.create_string_buffer(blob)
        offset = 0
        while offset < len(blob):
            written = ctypes.c_uint32(0)
            ok = kernel32.WriteFile(
                handle, ctypes.c_void_p(ctypes.addressof(buffer) + offset),
                len(blob) - offset, ctypes.byref(written), None,
            )
            if not ok or written.value == 0:
                raise OSError()
            offset += written.value
        if not kernel32.FlushFileBuffers(handle):
            raise OSError()
        closed = kernel32.CloseHandle(handle)
        handle = None
        if not closed:
            raise OSError()
        os.replace(temp, target)
    except Exception:
        if handle is not None:
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass
        if created:
            try:
                kernel32.DeleteFileW(temp)
            except Exception:
                pass
        raise VaultError(_SAVE_FAILED) from None


def _delete_regular_file(path):
    kernel32, _ = _api()
    handle = kernel32.CreateFileW(
        path, _DELETE | _FILE_READ_ATTRIBUTES, _FILE_SHARE_READ | _FILE_SHARE_DELETE,
        None, _OPEN_EXISTING, _FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle is None or handle == _INVALID_HANDLE_VALUE:
        if ctypes.get_last_error() in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND):
            return
        raise VaultError(_REMOVE_FAILED)
    try:
        try:
            info = _file_info(handle)
        except OSError:
            raise VaultError(_REMOVE_FAILED) from None
        _check_regular(info)
        if kernel32.GetFileType(handle) != _FILE_TYPE_DISK:
            raise VaultError(_RECORD_INVALID_FILE)
        disposition = _FileDispositionInfo(1)
        if not kernel32.SetFileInformationByHandle(
            handle, _FILE_DISPOSITION_INFO_CLASS,
            ctypes.byref(disposition), ctypes.sizeof(disposition),
        ):
            raise VaultError(_REMOVE_FAILED)
    finally:
        kernel32.CloseHandle(handle)


def _decrypt_record(name, rid, blob):
    try:
        plaintext = _unseal(name, blob)
        record = json.loads(plaintext.decode("utf-8"))
    except VaultError:
        raise
    except Exception:
        raise VaultError(_RECORD_BROKEN) from None
    if not isinstance(record, dict) or record.get("id") != rid:
        raise VaultError(_RECORD_BROKEN)
    return record


class WindowsVault:
    """Stores one DPAPI-encrypted file per account record in a private directory."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self._lock = threading.Lock()

    def load_all(self):
        with self._lock:
            directory = _open_directory(self.directory, create=False)
            if directory is None:
                return [], 0
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                raise VaultError(_DIR_READ) from None
            records, failed = [], 0
            for name in names:
                rid = _record_id(name)
                if rid is None:
                    continue
                try:
                    blob = _read_record_file(directory, name)
                    record = _decrypt_record(name, rid, blob)
                except Exception:
                    failed += 1
                else:
                    records.append(record)
            return records, failed

    def save(self, record):
        if not isinstance(record, dict):
            raise VaultError(_RECORD_INVALID)
        payload = dict(record)
        if "id" in payload:
            rid = payload["id"]
        else:
            rid = secrets.token_urlsafe(16)
            payload["id"] = rid
        if not isinstance(rid, str) or _ID.fullmatch(rid) is None:
            raise VaultError(_ID_INVALID)
        try:
            plaintext = json.dumps(
                payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
            saved = json.loads(plaintext.decode("utf-8"))
        except Exception:
            raise VaultError(_RECORD_DATA_INVALID) from None

        with self._lock:
            directory = _open_directory(self.directory, create=True)
            target = rid + _SUFFIX
            try:
                existing = _read_record_file(directory, target)
            except FileNotFoundError:
                existing = None
            except Exception:
                raise VaultError(_RECORD_BROKEN) from None
            if existing is not None:
                try:
                    _decrypt_record(target, rid, existing)
                except Exception:
                    raise VaultError(_RECORD_BROKEN) from None
            sealed = _seal(target, plaintext)
            # shortcut: check and os.replace are path-based; move to handle-based rename if local writers are untrusted.
            _write_atomic(directory, target, sealed)
        return saved

    def remove(self, account_id):
        if not isinstance(account_id, str) or _ID.fullmatch(account_id) is None:
            raise VaultError(_ID_INVALID)
        with self._lock:
            directory = _open_directory(self.directory, create=False)
            if directory is None:
                return
            _delete_regular_file(os.path.join(directory, account_id + _SUFFIX))
