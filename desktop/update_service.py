"""Native update requests. The web view never supplies paths, URLs or digests."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time

import app
from desktop import updates
from desktop.version import VERSION


def _downloads():
    if sys.platform != "win32":
        return Path.home() / "Downloads"
    # FOLDERID_Downloads may have been moved to another disk.
    import ctypes
    from ctypes import wintypes
    import uuid

    folder = (ctypes.c_byte * 16).from_buffer_copy(
        uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le)
    get_path = ctypes.windll.shell32.SHGetKnownFolderPath
    get_path.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(wintypes.LPWSTR)]
    get_path.restype = ctypes.c_long
    free = ctypes.windll.ole32.CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    buffer = wintypes.LPWSTR()
    try:
        if get_path(folder, 0, None, ctypes.byref(buffer)) != 0 or not buffer.value:
            raise OSError
        return Path(buffer.value)
    finally:
        free(buffer)


def _mark_download(path, url):
    # Preserve Gatekeeper / SmartScreen checks when users open the package.
    if sys.platform == "darwin":
        value = f"0081;{int(time.time()):x};Foldmail;"
        result = subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine", value, str(path)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise OSError
    elif sys.platform == "win32":
        with open(str(path) + ":Zone.Identifier", "w", encoding="ascii", newline="\r\n") as metadata:
            metadata.write(f"[ZoneTransfer]\nZoneId=3\nHostUrl={url}\n")


def save_desktop(asset, cancelled, job=None):
    try:
        folder = _downloads()
        folder.mkdir(exist_ok=True)
        name = Path(asset.name)
        if name.name != asset.name or name.suffix not in (".dmg", ".zip", ".exe"):
            raise updates.UpdateError("更新文件名无效。")
        with tempfile.TemporaryDirectory(dir=folder, prefix=".foldmail-") as work:
            partial = Path(work) / "package.part"
            with partial.open("xb") as stream:
                if job is None:
                    updates.download(asset, stream, cancelled)
                else:
                    updates.download(asset, stream, cancelled, progress=job.progress)
                os.fsync(stream.fileno())
            if cancelled():
                raise updates.UpdateError(updates.DOWNLOAD_CANCELLED)
            _mark_download(partial, asset.url)
            for index in range(1000):
                if cancelled():
                    raise updates.UpdateError("已取消下载。")
                dest = folder / (name if not index else f"{name.stem} ({index}){name.suffix}")
                try:
                    if job is not None:
                        job.begin_publish()
                    # Neither operation replaces an existing file, including symlinks.
                    if sys.platform == "win32":
                        os.rename(partial, dest)
                    else:
                        os.link(partial, dest)
                except FileExistsError:
                    continue
                return {"status": "saved", "filename": dest.name, "location": str(dest)}
            raise OSError
    except OSError:
        raise updates.UpdateError("无法写入下载目录，请检查存储空间和访问权限。") from None


class WindowsDownload(threading.Thread):
    """Keep status and cancellation independent of blocked network and filesystem calls."""
    IDLE_LIMIT = 30

    def __init__(self, number, asset, closed, slots):
        super().__init__(daemon=True)
        self.number = number
        self.asset = asset
        self.closed = closed
        self.slots = slots
        self.lock = threading.Lock()
        self.started_at = self.last_progress = time.monotonic()
        self.received = 0
        self.publishing = False
        self.result = None

    def _check(self, cancel=False):
        if self.result is not None:
            return
        now = time.monotonic()
        if now - self.last_progress >= self.IDLE_LIMIT or now - self.started_at >= updates.DOWNLOAD_LIMIT:
            message = "保存超时，请先检查下载目录。" if self.publishing else updates.DOWNLOAD_TIMEOUT
            self.result = {"status": "failed", "message": message}
        elif not self.publishing and (cancel or self.closed()):
            self.result = {"status": "cancelled"}

    def snapshot(self, cancel=False):
        with self.lock:
            self._check(cancel)
            return self.result or {"status": "downloading", "id": self.number, "received": self.received}

    def cancelled(self):
        with self.lock:
            self._check()
            return self.result is not None

    def progress(self, received):
        with self.lock:
            self._check()
            if self.result is None:
                self.received = received
                self.last_progress = time.monotonic()

    def begin_publish(self):
        # The final same-volume rename cannot be recalled once submitted to Windows.
        with self.lock:
            self._check()
            if self.result is not None:
                raise updates.UpdateError(updates.DOWNLOAD_CANCELLED)
            self.publishing = True

    def run(self):
        try:
            try:
                result = save_desktop(self.asset, self.cancelled, self)
            except updates.UpdateError as exc:
                result = {"status": "failed", "message": str(exc)}
            except Exception:
                result = {"status": "failed", "message": updates.DOWNLOAD_FAILED}
            with self.lock:
                if self.result is None:
                    self.result = result
        finally:
            self.slots.release()


@dataclass(frozen=True)
class VerifiedInstaller:
    """Native handoff only. The Windows host, not the worker, replies to the page."""
    path: Path
    sha256: str


class UpdateService:
    METHODS = frozenset(("updateSettings", "setUpdateChannel", "checkUpdates",
                         "downloadUpdate", "downloadStatus", "cancelDownload", "openReleases",
                         "installUpdate", "revealUpdate"))

    def __init__(self, platform, preferences, open_url, save, cancelled):
        self.platform = platform or ("windows" if sys.platform == "win32" else "macos")
        self.preferences = preferences
        self.open_url = open_url
        self.save = save or save_desktop
        self.cancelled = cancelled
        self.lock = threading.Lock()
        self.preview = False
        self.release = None
        self.job = None
        self.saved = None
        self.sequence = 0
        # One active attempt plus one cancelled native call that has not returned yet.
        self.slots = threading.BoundedSemaphore(2)

    def settings(self):
        preview = (self.preferences.boolForKey_("PreviewUpdates")
                   if self.preferences is not None else self.preview)
        return {"version": VERSION, "prerelease": "-" in VERSION.split("+")[0],
                "channel": "preview" if preview else "stable"}

    def _remember(self, asset, state):
        location = state.get("location") if isinstance(state, dict) else None
        if self.platform != "windows" or not isinstance(location, str) or not location:
            return
        self.saved = {"path": Path(location), "size": asset.size, "sha256": asset.sha256.lower()}

    def _verify_saved(self):
        if self.platform != "windows" or self.saved is None:
            return {"status": "unavailable"}
        saved = self.saved
        path = saved["path"]
        try:
            # is_file() can hide access errors. Only forget a missing or mismatched package.
            info = path.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and info.st_size == saved["size"]:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest == saved["sha256"]:
                    return VerifiedInstaller(path, digest)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            pass
        except OSError as exc:
            result = {"status": "unavailable"}
            if getattr(exc, "winerror", None):
                result["code"] = exc.winerror
            return result
        self.saved = None
        return {"status": "invalid"}

    def request(self, method, data):
        if method == "updateSettings":
            app.require(not data)
            return self.settings()
        if method == "openReleases" and self.platform == "windows":
            app.require(not data)
            self.open_url(updates.release_url(self.release))
            return {}
        app.require(self.lock.acquire(blocking=False), "正在检查或下载更新，请稍候。")
        try:
            control = method in ("downloadStatus", "cancelDownload")
            if control:
                app.require(self.job and set(data) == {"id"} and type(data["id"]) is int
                            and data["id"] == self.job.number, "下载任务已失效。")
            if self.job:
                state = self.job.snapshot(cancel=method == "cancelDownload")
                if state["status"] == "saved":
                    self._remember(self.job.asset, state)
                    self.release = None
                if control:
                    if state["status"] == "failed":
                        raise app.RequestError(state["message"])
                    return state
                app.require(state["status"] != "downloading", "正在下载更新，请稍候。")
                self.job = None
            if method == "setUpdateChannel":
                app.require(set(data) == {"channel"} and data["channel"] in updates.CHANNELS)
                preview = data["channel"] == "preview"
                if self.preferences is not None:
                    self.preferences.setBool_forKey_(preview, "PreviewUpdates")
                self.preview = preview
                self.release = None
                self.saved = None
                return self.settings()
            if method in ("installUpdate", "revealUpdate"):
                app.require(not data)
                return self._verify_saved()
            if method == "downloadUpdate":
                release = self.release
                app.require(set(data) == {"version"} and release and release.newer and release.asset
                            and data["version"] == release.version, "请重新检查更新。")
                if self.platform == "windows" and self.save is save_desktop:
                    app.require(self.slots.acquire(blocking=False), "上次下载仍在清理，请稍后重试或前往发布页。")
                    self.sequence += 1
                    job = WindowsDownload(self.sequence, release.asset, self.cancelled, self.slots)
                    try:
                        job.start()
                    except RuntimeError:
                        self.slots.release()
                        raise app.RequestError(updates.DOWNLOAD_FAILED) from None
                    self.job = job
                    return {"status": "downloading", "id": job.number, "received": 0}
                result = self.save(release.asset, self.cancelled)
                if result["status"] == "saved":
                    self._remember(release.asset, result)
                    self.release = None
                return result
            app.require(not data)
            if method == "openReleases":
                self.open_url(updates.release_url(self.release))
                return {}
            app.require(method == "checkUpdates")
            self.release = None
            release = updates.check(self.settings()["channel"], self.platform)
            app.require(not self.cancelled(), "已停止检查更新。")
            self.release = release
            asset = release.asset if release else None
            if not release:
                status = "empty"
            elif not release.newer:
                status = "current"
            else:
                status = "available" if asset else "unavailable"
            return {"status": status, "version": release.version if release else "",
                    "prerelease": bool(release and release.prerelease),
                    "filename": asset.name if asset else "", "size": asset.size if asset else 0}
        except updates.UpdateError as exc:
            raise app.RequestError(str(exc)) from None
        finally:
            self.lock.release()
