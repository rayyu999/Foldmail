"""Android adapter. All account and mail operations stay inside the app process."""
import json
import os
import re

import app
import providers
from desktop import transfer_transport, updates
from desktop.service import DesktopService
from desktop.transfer import Transfer

RECORD = re.compile(r"[A-Za-z0-9_-]{22}")
METHODS = {"session", "cached", "connect", "inbox", "send", "patch", "moveMessage", "disconnect",
           "mailContent", "mailImage", "closeMailContent", "imageSettings", "setImageSettings",
           "autoReceive", "receiveSettings", "setReceiveSettings",
           "external", "openMailLink", "oauth", "updateSettings",
           "setUpdateChannel", "checkUpdates", "downloadUpdate", "openReleases", "installUpdate"} | Transfer.METHODS


class PhoneStorage:
    def __init__(self, device):
        self.device = device

    def load_all(self):
        records = []
        damaged = 0
        try:
            keys = self.device.listRecords()
        except Exception:
            raise OSError from None
        for key in keys:
            try:
                if not RECORD.fullmatch(key):
                    raise ValueError
                record = json.loads(self.device.readRecord(key))
                if record["id"] != key:
                    raise ValueError
                records.append(record)
            except Exception:
                damaged += 1
        return records, damaged

    def save(self, record):
        try:
            self.device.saveRecord(record["id"], json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        except Exception:
            raise OSError from None

    def remove(self, key):
        try:
            self.device.removeRecord(key)
        except Exception:
            raise OSError from None

    def stringForKey_(self, key):
        if key != "Receiving":
            return None
        try:
            return self.device.receiveSettings()
        except Exception:
            raise OSError from None

    def setObject_forKey_(self, value, key):
        if key != "Receiving":
            raise KeyError(key)
        try:
            self.device.setReceiveSettings(value)
        except Exception:
            raise OSError from None

    def boolForKey_(self, key):
        if key == "PreviewUpdates":
            return self.device.previewUpdates()
        return not self.device.autoReceive()

    def setBool_forKey_(self, paused, key):
        if key == "PreviewUpdates":
            self.device.setPreviewUpdates(paused)
        else:
            self.device.setAutoReceive(not paused)


class AndroidGoogle:
    """Play services tokens stay on the native side of the WebView bridge."""

    ERRORS = {
        "cancelled": "已取消 Google 授权。",
        "unavailable": "此设备无法使用 Google Play 服务。请更新服务或改用应用专用密码。",
        "reauthorize": "Google 授权已失效，请在管理邮箱中重新授权。",
        "timeout": "Google 授权超时，请重试。",
    }
    FAILED = "Google 授权未完成，请重试或改用应用专用密码。"

    def __init__(self, device):
        self.device = device

    def _request(self, email, stale, interactive):
        try:
            reply = json.loads(self.device.googleToken(email, stale, interactive))
        except Exception:
            raise providers.ProviderError(self.FAILED) from None
        if interactive and self.device.isLoginCancelled():
            raise providers.ProviderError(self.ERRORS["cancelled"])
        if not isinstance(reply, dict):
            raise providers.ProviderError(self.FAILED)
        if "error" in reply:
            code = reply["error"]
            raise providers.ProviderError(self.ERRORS.get(code, self.FAILED) if isinstance(code, str) else self.FAILED)
        selected = reply.get("email")
        if not isinstance(selected, str) or not selected or not isinstance(reply.get("token"), str):
            raise providers.ProviderError(self.FAILED)
        if email and email.casefold() != selected.casefold():
            raise providers.ProviderError("请使用原来的 Google 邮箱重新授权。")
        return selected, reply["token"]

    def login(self, email):
        selected, token = self._request(email, "", True)
        return providers.google_android_profile(token, selected)

    def refresh(self, email, stale):
        return self._request(email, stale, False)[1]


class AndroidBridge:
    def __init__(self, device):
        self.device = device
        storage = PhoneStorage(device)
        self.service = DesktopService(device.openUrl, vault=storage, preferences=storage,
                                      cancelled=device.isLoginCancelled, platform="android",
                                      save_update=self.save_update, android_google=AndroidGoogle(device),
                                      reader_device=device)
        self.service.receiving.bind(notify=device.notifyMail, changed=device.inboxChanged,
                                    permission=device.requestNotifications, settings_changed=self.schedule)
        # A force-stop can remove persisted jobs. Reconcile on startup without resetting an existing timer.
        try:
            self.schedule(self.service.receiving.settings())
        except OSError:
            # A scheduler failure must not prevent access to the local inbox.
            pass

    def schedule(self, settings):
        try:
            self.device.scheduleReceiving(settings["background"], settings["interval"])
        except Exception:
            raise OSError from None

    def poll(self):
        # This entry point is for JobService only. It isn't part of the WebView API.
        return self.service.receiving.poll(allowed=self.device.pollAllowed)

    def save_update(self, asset, cancelled):
        path = None
        try:
            path = self.device.newUpdateFile()
            with open(path, "wb") as stream:
                updates.download(asset, stream, cancelled)
            if cancelled():
                raise updates.UpdateError(updates.DOWNLOAD_CANCELLED)
            # Only a verified app-private copy is ever passed to the installer.
            self.device.stageUpdate(path, asset.name, asset.sha256, asset.size)
            filename, location = asset.name, "Foldmail"
            if self.device.downloadsSupported() and not cancelled():
                try:
                    published = self.device.publishUpdate(path, asset.name)
                    if isinstance(published, str) and published:
                        filename, location = published, "系统下载目录"
                except Exception:
                    # The public copy is optional. Don't make the user download twice.
                    pass
        except updates.UpdateError:
            raise
        except Exception:
            raise app.RequestError("无法准备更新，请检查存储空间、安装包版本和签名后重试。") from None
        finally:
            if path is not None:
                try:
                    os.remove(path)
                except OSError:
                    pass
        return {"status": "saved", "filename": filename, "location": location, "installable": True}

    def install_update(self, data):
        app.require(not data and not self.service.closed.is_set())
        lock = self.service.updates.lock
        app.require(lock.acquire(blocking=False), "正在处理更新，请稍候。")
        try:
            status = self.device.installUpdate()
            if status in ("opened", "ready", "invalid", "unavailable"):
                return {"status": status}
        except Exception:
            pass
        finally:
            lock.release()
        return {"status": "unavailable"}

    def hide(self):
        self.service.transfer.hide()

    def screen_off(self):
        # New requests must pass Device.transferVisible(), including the keyguard check.
        self.service.transfer.close()

    def transfer_scan(self, data, scanned):
        # Only the native callback can supply a result. Never echo arbitrary QR text to the page.
        app.require(data.keys() == {"source"} and data["source"] in ("camera", "image"))
        app.require(not self.service.closed.is_set() and self.device.transferVisible(), "请在应用前台重新扫码。")
        if scanned == "denied":
            raise app.RequestError("未授予相机权限，请选择本机二维码图片。")
        if scanned == "unavailable":
            raise app.RequestError("相机不可用，请选择本机二维码图片。")
        if scanned == "cancelled":
            raise app.RequestError("已取消扫码。")
        invalid = "未识别到 Foldmail 邀请。请重试或选择清晰、完整的二维码图片。"
        try:
            transfer_transport.parse_invitation(scanned)
        except transfer_transport.TransportError:
            raise app.RequestError(invalid) from None
        return {"invitation": scanned}

    def reply(self, raw, scanned=None):
        if not isinstance(raw, str) or len(raw) > 512 * 1024:
            return None
        try:
            request = json.loads(raw)
            key, method, data = request["id"], request["method"], request["data"]
            if (type(key) is not int or not 0 < key < 2**53
                    or not isinstance(method, str) or not isinstance(data, dict)):
                return None
        except (KeyError, TypeError, ValueError, RecursionError):
            return None

        result = error = None
        try:
            app.require(scanned is None or method == "transferScan")
            if method == "transferScan":
                result = self.transfer_scan(data, scanned)
            elif method == "badge":
                result = {}
            elif method == "installUpdate":
                result = self.install_update(data)
            else:
                app.require(method in METHODS)
                if method in Transfer.METHODS and method not in ("transferCancel", "transferCancelLogin", "transferStatus"):
                    app.require(self.device.transferVisible(), "请在应用前台继续迁移。")
                result = self.service.request(method, data)
                if method in ("updateSettings", "setUpdateChannel"):
                    name = self.device.pendingUpdate()
                    if name:
                        result["pendingInstall"] = name
        except (app.RequestError, providers.ProviderError) as exc:
            error = str(exc)
        except Exception:
            error = "操作未完成，请检查网络、浏览器和设备存储空间。"
        return json.dumps([key, result, error], ensure_ascii=False, separators=(",", ":"))

    def close(self):
        self.service.close()
