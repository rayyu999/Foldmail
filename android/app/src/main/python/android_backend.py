"""Android adapter. All account and mail operations stay inside the app process."""
import json
import os
import re

import app
import providers
from desktop import updates
from desktop.service import DesktopService

RECORD = re.compile(r"[A-Za-z0-9_-]{22}")
METHODS = {"session", "cached", "connect", "inbox", "send", "patch", "disconnect",
           "autoReceive", "external", "openMailLink", "oauth", "updateSettings",
           "setUpdateChannel", "checkUpdates", "downloadUpdate", "openReleases"}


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
                                      save_update=self.save_update, android_google=AndroidGoogle(device))

    def save_update(self, asset, cancelled):
        if not self.device.downloadsSupported():
            try:
                self.device.openUrl(asset.url)
            except Exception:
                raise app.RequestError("无法打开浏览器，请检查系统浏览器。") from None
            return {"status": "browser", "filename": asset.name, "location": ""}
        path = None
        try:
            path = self.device.newUpdateFile()
            with open(path, "wb") as stream:
                updates.download(asset, stream, cancelled)
            filename = self.device.publishUpdate(path, asset.name)
            if not isinstance(filename, str) or not filename:
                raise ValueError
        except updates.UpdateError:
            raise
        except Exception:
            raise app.RequestError("更新下载未完成，请检查网络和设备存储空间后重试。") from None
        finally:
            if path is not None:
                try:
                    os.remove(path)
                except OSError:
                    pass
        return {"status": "saved", "filename": filename, "location": "系统下载目录"}

    def reply(self, raw):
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
            if method == "badge":
                result = {}
            else:
                app.require(method in METHODS)
                result = self.service.request(method, data)
        except (app.RequestError, providers.ProviderError) as exc:
            error = str(exc)
        except Exception:
            error = "操作未完成，请检查网络、浏览器和设备存储空间。"
        return json.dumps([key, result, error], ensure_ascii=False, separators=(",", ":"))

    def close(self):
        self.service.close()
