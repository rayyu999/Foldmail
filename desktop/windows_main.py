"""Foldmail mail worker. The only IPC is the two pipes owned by Foldmail.exe."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

import app
import providers
from desktop.service import DesktopService
from desktop.update_service import VerifiedInstaller
from desktop.windows_vault import WindowsVault

MAX_PACKET = 512 * 1024


class Preferences:
    """Keep app preferences separate from encrypted mail."""
    def __init__(self, root):
        self.receiving = root / "receiving.json"
        self.paths = {"PauseAutoReceive": root / "pause-auto-receive",
                      "PreviewUpdates": root / "preview-updates",
                      "BlockRemoteImages": root / "block-remote-images"}

    def boolForKey_(self, key):
        return self.paths[key].is_file()

    def setBool_forKey_(self, value, key):
        path = self.paths[key]
        try:
            if value:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            else:
                path.unlink(missing_ok=True)
        except OSError:
            raise app.RequestError("无法保存应用设置，请检查目录权限。") from None

    def stringForKey_(self, key):
        app.require(key == "Receiving")
        try:
            return self.receiving.read_text(encoding="utf-8")
        except (FileNotFoundError, UnicodeError):
            return None
        except OSError:
            raise app.RequestError("无法读取收信设置，请检查目录权限。") from None

    def setObject_forKey_(self, value, key):
        app.require(key == "Receiving" and isinstance(value, str))
        path = self.receiving
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent, prefix=".receiving-") as folder:
                temp = Path(folder) / path.name
                temp.write_text(value, encoding="utf-8")
                temp.replace(path)
        except OSError:
            raise app.RequestError("无法保存收信设置，请检查目录权限。") from None


def notifications_available():
    # NotifyIcon uses the shell and has no per-app permission prompt.
    if sys.platform != "win32":
        return False
    import ctypes
    import winreg
    try:
        if not ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None):
            return False
        for subkey, name in (("PushNotifications", "ToastEnabled"),
                             (r"Explorer\Advanced", "EnableBalloonTips")):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                    "Software\\Microsoft\\Windows\\CurrentVersion\\" + subkey) as key:
                    if winreg.QueryValueEx(key, name)[0] == 0:
                        return False
            except FileNotFoundError:
                pass  # These overrides are absent on a default profile.
        return True
    except OSError:
        return False


def open_link(url):
    # DesktopService validates help URLs and creates the provider login URLs.
    try:
        os.startfile(url)
    except OSError:
        raise app.RequestError("无法打开默认浏览器，请检查 Windows 默认应用设置。") from None


class Bridge:
    def __init__(self, root, launch=open_link, control=None):
        self.control = control
        self.config = root / "settings.env"
        self.service = DesktopService(launch, config=self.config, preferences=Preferences(root),
                                      vault=WindowsVault(root / "Mailboxes"))
        self.service.receiving.bind(notify=self.notify, changed=self.inbox_changed,
                                    permission=lambda: self.control is not None and notifications_available(),
                                    settings_changed=self.receiving_settings_changed)
        self.config_warning = ""
        if self.config.is_file():
            try:
                self.service.reload_configuration()
            except app.RequestError as exc:
                self.config_warning = str(exc)

    def notify(self, count):
        if (type(count) is int and 0 < count <= 2**31 - 1
                and self.control is not None and not self.service.closed.is_set()):
            self.control("#notify:" + str(count))

    def inbox_changed(self):
        if self.control is not None and not self.service.closed.is_set():
            self.control("#inbox:changed")

    def receiving_settings_changed(self, settings):
        if not settings["notifications"] and self.control is not None:
            self.control("#notifications:off")

    def edit_config(self):
        try:
            self.config.parent.mkdir(parents=True, exist_ok=True)
            if not self.config.exists():
                template = (app.ROOT / "settings.example").read_bytes()
                with self.config.open("xb") as stream:
                    stream.write(template)
            notepad = Path(os.environ["SystemRoot"]) / "System32" / "notepad.exe"
            subprocess.Popen([str(notepad), str(self.config)], close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, KeyError):
            raise app.RequestError("无法打开配置文件。请检查目录权限和记事本。") from None
        return {}

    def reply(self, raw):
        if len(raw) > MAX_PACKET:
            return None
        try:
            packet = json.loads(raw)
            key, method, data = packet["id"], packet["method"], packet["data"]
            if (type(key) is not int or not 0 < key < 2**53 or not isinstance(method, str)
                    or not isinstance(data, dict)):
                return None
        except (TypeError, KeyError, ValueError, RecursionError):
            return None
        try:
            if method == "editConfiguration":
                result = self.edit_config()
            elif method == "badge":
                count = data.get("count")
                app.require(type(count) is int and 0 <= count <= 10000)
                self.control("#badge:" + str(count))
                result = {}
            else:
                try:
                    result = self.service.request(method, data)
                finally:
                    if method in ("oauth", "transferLogin") and self.control is not None:
                        self.control("#activate")
                if isinstance(result, VerifiedInstaller):
                    if self.control is None:
                        return [key, {"status": "unavailable"}, None]
                    action = "install" if method == "installUpdate" else "reveal"
                    encoded = base64.b64encode(str(result.path).encode("utf-8")).decode("ascii")
                    self.control(f"#{action}:{key}:{result.sha256}:{encoded}")
                    return None  # The host owns this request until Windows accepts or rejects it.
                if method == "reloadConfiguration":
                    self.config_warning = ""
                if method == "session" and self.config_warning:
                    result["storageWarning"] = result.get("storageWarning") or self.config_warning
            return [key, result, None]
        except (app.RequestError, providers.ProviderError) as exc:
            return [key, None, str(exc)]
        except Exception:
            return [key, None, "操作未完成，请检查邮箱设置和网络连接。"]


def serve(bridge, source, output):
    write_lock = threading.Lock()
    slots = threading.BoundedSemaphore(24)

    def write(line):
        with write_lock:
            output.write((line + "\n").encode("utf-8"))
            output.flush()

    def process(raw):
        try:
            reply = bridge.reply(raw)
            if reply is not None:
                write(json.dumps(reply, ensure_ascii=True, separators=(",", ":")))
        except OSError:
            bridge.service.close()
        finally:
            slots.release()

    if bridge.control is None:
        bridge.control = write
    try:
        bridge.service.receiving.start_desktop()
        while not bridge.service.closed.is_set():
            line = source.readline(MAX_PACKET * 4 + 2)
            if not line or not line.endswith(b"\n"):
                break
            try:
                raw = line.rstrip(b"\r\n").decode("utf-8-sig")
            except UnicodeDecodeError:
                continue
            if raw == "#network:changed":
                bridge.service.transfer.network_changed()
                continue
            if raw in ("#screen:locked", "#screen:unlocked"):
                bridge.service.transfer.screen_locked(raw == "#screen:locked")
                continue
            if raw in ("#window:hidden", "#window:visible"):
                bridge.service.reader.device.visible = raw == "#window:visible"
                if raw == "#window:hidden":
                    bridge.service.transfer.hide()
                continue
            slots.acquire()
            threading.Thread(target=process, args=(raw,), daemon=True).start()
    finally:
        bridge.service.close()


def main():
    root = Path(os.environ["LOCALAPPDATA"]) / "Foldmail"
    serve(Bridge(root), sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    main()
