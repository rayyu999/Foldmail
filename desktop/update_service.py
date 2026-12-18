"""Native update requests. The web view never supplies paths, URLs or digests."""
import os
from pathlib import Path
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


def save_desktop(asset, cancelled):
    try:
        folder = _downloads()
        folder.mkdir(exist_ok=True)
        name = Path(asset.name)
        if name.name != asset.name or name.suffix not in (".dmg", ".zip", ".exe"):
            raise updates.UpdateError("更新文件名无效。")
        with tempfile.TemporaryDirectory(dir=folder, prefix=".foldmail-") as work:
            partial = Path(work) / "package.part"
            with partial.open("xb") as stream:
                updates.download(asset, stream, cancelled)
                os.fsync(stream.fileno())
            _mark_download(partial, asset.url)
            for index in range(1000):
                if cancelled():
                    raise updates.UpdateError("已取消下载。")
                dest = folder / (name if not index else f"{name.stem} ({index}){name.suffix}")
                try:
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


class UpdateService:
    METHODS = frozenset(("updateSettings", "setUpdateChannel", "checkUpdates",
                         "downloadUpdate", "openReleases"))

    def __init__(self, platform, preferences, open_url, save, cancelled):
        self.platform = platform or ("windows" if sys.platform == "win32" else "macos")
        self.preferences = preferences
        self.open_url = open_url
        self.save = save or save_desktop
        self.cancelled = cancelled
        self.lock = threading.Lock()
        self.preview = False
        self.release = None

    def settings(self):
        preview = (self.preferences.boolForKey_("PreviewUpdates")
                   if self.preferences is not None else self.preview)
        return {"version": VERSION, "prerelease": "-" in VERSION.split("+")[0],
                "channel": "preview" if preview else "stable"}

    def request(self, method, data):
        if method == "updateSettings":
            app.require(not data)
            return self.settings()
        app.require(self.lock.acquire(blocking=False), "正在检查或下载更新，请稍候。")
        try:
            if method == "setUpdateChannel":
                app.require(set(data) == {"channel"} and data["channel"] in updates.CHANNELS)
                preview = data["channel"] == "preview"
                if self.preferences is not None:
                    self.preferences.setBool_forKey_(preview, "PreviewUpdates")
                self.preview = preview
                self.release = None
                return self.settings()
            if method == "downloadUpdate":
                release = self.release
                app.require(set(data) == {"version"} and release and release.newer and release.asset
                            and data["version"] == release.version, "请重新检查更新。")
                result = self.save(release.asset, self.cancelled)
                if result["status"] == "saved":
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
