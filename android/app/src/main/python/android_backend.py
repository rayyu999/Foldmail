"""Android adapter. All account and mail operations stay inside the app process."""
import json
import re

import app
import providers
from desktop.service import DesktopService

RECORD = re.compile(r"[A-Za-z0-9_-]{22}")
METHODS = {"session", "cached", "connect", "inbox", "send", "patch", "disconnect",
           "autoReceive", "external", "openMailLink", "oauth", "cancelLogin"}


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
        return not self.device.autoReceive()

    def setBool_forKey_(self, paused, key):
        self.device.setAutoReceive(not paused)


class AndroidBridge:
    def __init__(self, device):
        storage = PhoneStorage(device)
        self.service = DesktopService(device.openUrl, vault=storage, preferences=storage,
                                      cancelled=device.isLoginCancelled)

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
                if method == "oauth":
                    app.require(data.get("provider") == "outlook")
                result = self.service.request(method, data)
        except (app.RequestError, providers.ProviderError) as exc:
            error = str(exc)
        except Exception:
            error = "操作未完成，请检查网络、浏览器和设备存储空间。"
        return json.dumps([key, result, error], ensure_ascii=False, separators=(",", ":"))

    def close(self):
        self.service.close()
