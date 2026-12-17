"""Encrypted per-account vault backed by a macOS keychain master key."""
import ctypes
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_SUFFIX = ".vault"
_TMP_PREFIX = ".foldmail-tmp-"
_ID = re.compile(r"[A-Za-z0-9_-]{22}\Z")
_MAGIC = b"FMV1"
_NONCE_SIZE = 12
_TAG_SIZE = 16
_KEY_SIZE = 32
_AAD_PREFIX = b"foldmail-vault-v1\0"
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | _CLOEXEC
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | _CLOEXEC
_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | _CLOEXEC

_SECURITY_PATH = "/System/Library/Frameworks/Security.framework/Security"
_KEYCHAIN_SERVICE = b"com.foldmail.desktop"
_KEYCHAIN_ACCOUNT = b"vault-master-key"
_ERR_SEC_ITEM_NOT_FOUND = -25300
_ERR_SEC_DUPLICATE_ITEM = -25299

_RECORD_INVALID = "记录格式无效。"
_RECORD_DATA_INVALID = "记录包含无法保存的数据。"
_ID_INVALID = "记录编号无效。"
_KEY_MISSING = "找不到加密密钥。"
_KEY_ACCESS = "无法访问系统钥匙串。"
_KEY_INVALID = "加密密钥无效。"
_KEY_CREATE = "无法创建加密密钥。"
_DIR_CREATE = "无法创建存储目录。"
_DIR_ACCESS = "无法访问存储目录。"
_DIR_PERMISSIONS = "无法设置存储目录权限。"
_DIR_READ = "无法读取存储目录。"
_RECORD_BROKEN = "已保存的记录无法解密。"
_RECORD_INVALID_FILE = "已保存的记录无效。"
_SAVE_FAILED = "无法保存记录。"
_REMOVE_FAILED = "无法删除记录。"


class VaultError(Exception):
    """A fixed, short, user-presentable storage error without sensitive details."""


def _record_id(name):
    if name.endswith(_SUFFIX):
        candidate = name[:-len(_SUFFIX)]
        if _ID.fullmatch(candidate):
            return candidate
    return None


def _is_artifact(name):
    return name.startswith(_TMP_PREFIX) or _record_id(name) is not None


def _aad(name):
    return _AAD_PREFIX + name.encode("ascii")


def _sync_directory(dir_fd):
    try:
        os.fsync(dir_fd)
    except OSError:
        # shortcut: directory fsync is best-effort; tighten if power-loss metadata durability is required.
        pass


def _open_directory(path, create):
    if create:
        try:
            os.makedirs(path, mode=0o700, exist_ok=True)
        except OSError:
            raise VaultError(_DIR_CREATE) from None
    try:
        dir_fd = os.open(path, _DIR_FLAGS)
    except FileNotFoundError:
        if not create:
            return None
        raise VaultError(_DIR_ACCESS) from None
    except OSError:
        raise VaultError(_DIR_ACCESS) from None
    try:
        os.fchmod(dir_fd, 0o700)
    except OSError:
        os.close(dir_fd)
        raise VaultError(_DIR_PERMISSIONS) from None
    return dir_fd


def _read_record_file(dir_fd, name):
    info = os.lstat(name, dir_fd=dir_fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise VaultError(_RECORD_INVALID_FILE)
    file_fd = os.open(name, _READ_FLAGS, dir_fd=dir_fd)
    try:
        opened = os.fstat(file_fd)
        if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                or opened.st_dev != info.st_dev or opened.st_ino != info.st_ino):
            raise VaultError(_RECORD_INVALID_FILE)
        chunks = []
        while True:
            chunk = os.read(file_fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(file_fd)


def _write_atomic(dir_fd, name, blob):
    temporary = _TMP_PREFIX + secrets.token_urlsafe(16)
    file_fd = None
    created = False
    try:
        file_fd = os.open(temporary, _WRITE_FLAGS, 0o600, dir_fd=dir_fd)
        created = True
        os.fchmod(file_fd, 0o600)
        view = memoryview(blob)
        while view:
            written = os.write(file_fd, view)
            if written <= 0:
                raise OSError("short write")
            view = view[written:]
        os.fsync(file_fd)
        os.close(file_fd)
        file_fd = None
        os.replace(temporary, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except Exception:
        if file_fd is not None:
            try:
                os.close(file_fd)
            except OSError:
                pass
        if created:
            try:
                os.unlink(temporary, dir_fd=dir_fd)
            except OSError:
                pass
        raise VaultError(_SAVE_FAILED) from None
    _sync_directory(dir_fd)


def _decrypt_record(key, name, rid, blob):
    header = len(_MAGIC)
    if len(blob) < header + _NONCE_SIZE + _TAG_SIZE or not blob.startswith(_MAGIC):
        raise VaultError(_RECORD_BROKEN)
    nonce = blob[header:header + _NONCE_SIZE]
    ciphertext = blob[header + _NONCE_SIZE:]
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, _aad(name))
    record = json.loads(plaintext.decode("utf-8"))
    if not isinstance(record, dict) or record.get("id") != rid:
        raise VaultError(_RECORD_BROKEN)
    return record


def _security_functions():
    if sys.platform != "darwin":
        raise VaultError(_KEY_ACCESS)
    try:
        security = ctypes.CDLL(_SECURITY_PATH)
        find = security.SecKeychainFindGenericPassword
        find.restype = ctypes.c_int32
        find.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
            ctypes.c_uint32, ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ]
        add = security.SecKeychainAddGenericPassword
        add.restype = ctypes.c_int32
        add.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
            ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_void_p,
        ]
        free = security.SecKeychainItemFreeContent
        free.restype = ctypes.c_int32
        free.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    except (OSError, AttributeError):
        raise VaultError(_KEY_ACCESS) from None
    return find, add, free


def _keychain_find(find, free):
    length = ctypes.c_uint32(0)
    data = ctypes.c_void_p()
    status = find(
        None, len(_KEYCHAIN_SERVICE), _KEYCHAIN_SERVICE,
        len(_KEYCHAIN_ACCOUNT), _KEYCHAIN_ACCOUNT,
        ctypes.byref(length), ctypes.byref(data), None,
    )
    if status == _ERR_SEC_ITEM_NOT_FOUND:
        return None
    if status != 0:
        raise VaultError(_KEY_ACCESS)
    try:
        if data.value is None or length.value != _KEY_SIZE:
            raise VaultError(_KEY_INVALID)
        return ctypes.string_at(data.value, _KEY_SIZE)
    finally:
        if data.value is not None:
            if length.value == _KEY_SIZE:
                ctypes.memset(data.value, 0, _KEY_SIZE)
            free(None, data.value)


def _macos_key_source(create):
    find, add, free = _security_functions()
    key = _keychain_find(find, free)
    if key is not None:
        return key
    if not create:
        raise VaultError(_KEY_MISSING)
    generated = secrets.token_bytes(_KEY_SIZE)
    buffer = ctypes.create_string_buffer(generated)
    try:
        status = add(
            None, len(_KEYCHAIN_SERVICE), _KEYCHAIN_SERVICE,
            len(_KEYCHAIN_ACCOUNT), _KEYCHAIN_ACCOUNT,
            _KEY_SIZE, ctypes.cast(buffer, ctypes.c_void_p), None,
        )
    finally:
        ctypes.memset(buffer, 0, len(buffer))
    if status == _ERR_SEC_DUPLICATE_ITEM:
        existing = _keychain_find(find, free)
        if existing is None:
            raise VaultError(_KEY_ACCESS)
        return existing
    if status != 0:
        raise VaultError(_KEY_CREATE)
    return generated


class Vault:
    """Stores one encrypted file per account record in a private directory."""

    def __init__(self, directory, key_source=None):
        self.directory = Path(directory)
        self._key_source = key_source
        self._key = None
        self._lock = threading.Lock()

    def _get_key(self, create):
        if self._key is not None:
            return self._key
        source = self._key_source or _macos_key_source
        try:
            key = source(create)
        except VaultError:
            raise
        except Exception:
            raise VaultError(_KEY_ACCESS) from None
        if not isinstance(key, (bytes, bytearray, memoryview)) or len(key) != _KEY_SIZE:
            raise VaultError(_KEY_INVALID)
        self._key = bytes(key)
        return self._key

    def load_all(self):
        with self._lock:
            dir_fd = _open_directory(self.directory, create=False)
            if dir_fd is None:
                return [], 0
            try:
                try:
                    names = sorted(os.listdir(dir_fd))
                except OSError:
                    raise VaultError(_DIR_READ) from None
                if not any(_is_artifact(name) for name in names):
                    return [], 0
                key = self._get_key(create=False)
                records, failed = [], 0
                for name in names:
                    rid = _record_id(name)
                    if rid is None:
                        continue
                    try:
                        blob = _read_record_file(dir_fd, name)
                        record = _decrypt_record(key, name, rid, blob)
                    except Exception:
                        failed += 1
                    else:
                        records.append(record)
                return records, failed
            finally:
                os.close(dir_fd)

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
            dir_fd = _open_directory(self.directory, create=True)
            try:
                try:
                    names = os.listdir(dir_fd)
                except OSError:
                    raise VaultError(_DIR_READ) from None
                key = self._get_key(create=not any(_is_artifact(name) for name in names))
                target = rid + _SUFFIX
                try:
                    existing = _read_record_file(dir_fd, target)
                except FileNotFoundError:
                    existing = None
                except Exception:
                    raise VaultError(_RECORD_BROKEN) from None
                if existing is not None:
                    try:
                        _decrypt_record(key, target, rid, existing)
                    except Exception:
                        raise VaultError(_RECORD_BROKEN) from None
                try:
                    nonce = os.urandom(_NONCE_SIZE)
                    sealed = AESGCM(key).encrypt(nonce, plaintext, _aad(target))
                except Exception:
                    raise VaultError(_SAVE_FAILED) from None
                _write_atomic(dir_fd, target, _MAGIC + nonce + sealed)
            finally:
                os.close(dir_fd)
        return saved

    def remove(self, account_id):
        if not isinstance(account_id, str) or _ID.fullmatch(account_id) is None:
            raise VaultError(_ID_INVALID)
        target = account_id + _SUFFIX
        with self._lock:
            dir_fd = _open_directory(self.directory, create=False)
            if dir_fd is None:
                return
            try:
                try:
                    info = os.lstat(target, dir_fd=dir_fd)
                except FileNotFoundError:
                    return
                except OSError:
                    raise VaultError(_REMOVE_FAILED) from None
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise VaultError(_RECORD_INVALID_FILE)
                try:
                    os.unlink(target, dir_fd=dir_fd)
                except FileNotFoundError:
                    return
                except OSError:
                    raise VaultError(_REMOVE_FAILED) from None
                _sync_directory(dir_fd)
            finally:
                os.close(dir_fd)
