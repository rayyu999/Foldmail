"""One connection, two explicit confirmations, and a separately approved credential subset."""
import math
import re
import secrets
import threading
import time
import weakref
from copy import deepcopy

import app
from desktop.transfer_transport import Transport, interfaces

INTERRUPTED = "迁移已中断。请检查两台设备的局域网、VPN 和防火墙设置，再重新扫码。"
CHANGED = "发送端的邮箱已变更，请重新扫码并选择邮箱。"
EXPIRED = "本次迁移已结束，请重新扫码。"
TERMINAL = {"results", "sent", "error"}
ROW_KEYS = {"id", "provider", "email", "method", "credential"}


class _Changed(Exception):
    pass


def _rows(value):
    app.require(isinstance(value, list) and 1 <= len(value) <= 12)
    ids = set()
    for item in value:
        app.require(isinstance(item, dict) and isinstance(item.get("id"), str)
                    and re.fullmatch(r"[a-zA-Z0-9_-]{22}", item["id"]) and item["id"] not in ids
                    and type(item.get("credential")) is bool)
        ids.add(item["id"])
        yield item


def _manifest(items):
    rows = []
    seen = set()
    for item in _rows(items):
        app.require(item.keys() == ROW_KEYS)
        address = app.address(item, "email")
        app.require(address == item["email"])
        if item["method"] == "oauth":
            app.require(item["provider"] in app.OAUTH and not item["credential"])
        else:
            app.require(item["method"] == "password" and item["provider"] in app.PASSWORD)
        if address.casefold() not in seen:
            rows.append(item.copy())
            seen.add(address.casefold())
    return rows


def _choices(items, options):
    """Validate UI selections and untrusted peer requests against the last offer."""
    allowed = {r["id"]: r for r in options if r.get("status") != "skipped"}
    chosen = {}
    for item in _rows(items):
        app.require(item.keys() == {"id", "credential"})
        key = item["id"]
        app.require(key in allowed and (not item["credential"] or allowed[key]["credential"]))
        chosen[key] = item["credential"]
    return chosen


class Transfer:
    METHODS = frozenset(("transferInfo", "transferStart", "transferStatus", "transferConfirm",
                         "transferOffer", "transferAccept", "transferLogin", "transferCancel"))

    def __init__(self, service, device=None):
        self.service = service
        self.device = device
        self.lock = threading.RLock()
        self.current = None

    def hide(self):
        with self.lock:
            if self.current and self.current.phase not in TERMINAL:
                self.current.stop("迁移已暂停。请回到迁移页重新扫码。")

    def close(self):
        with self.lock:
            if self.current:
                self.current.stop(EXPIRED)
                self.current = None

    def request(self, method, data):
        if method == "transferInfo":
            app.require(not data)
            try:
                available = interfaces(self.device)
            except OSError:
                available = []
            with self.service.session.lock:
                return dict(interfaces=available, canSend=bool(self.service.session.accounts))
        with self.lock:
            app.require(not self.service.closed.is_set())
            if method == "transferStart":
                app.require(self.current is None or self.current.phase in TERMINAL,
                            "请先结束当前迁移。")
                app.require(self.service.reader.device.readerVisible(), "请在应用前台开始迁移。")
                app.require(data.keys() in ({"direction", "address"}, {"direction", "invitation"}))
                direction = data["direction"]
                app.require(direction in ("send", "receive"))
                if direction == "send":
                    with self.service.session.lock:
                        app.require(self.service.session.accounts, "请先连接要发送的邮箱。")
                if self.current:
                    self.close()
                run = _Session(self, direction)
                self.current = run
                try:
                    if "address" in data:
                        app.require(not self.service.android)
                        run.invitation = run.link.host(app.text(data, "address", 15, trim=False), direction)
                        run.phase = "inviting"
                        join = None
                    else:
                        join = app.text(data, "invitation", 1024, trim=False)
                    threading.Thread(target=run.exchange, args=(join,), daemon=True).start()
                    return run.snapshot()
                except Exception:
                    self.close()
                    raise app.RequestError(INTERRUPTED) from None
            run = self.current
            app.require(run and data.get("session") == run.key, EXPIRED)
            if method == "transferCancel":
                self.close()
                return {}
            if method != "transferLogin":
                return run.action(method, data)
        # OAuth and IMAP can take minutes. Neither holds a session or UI lock.
        return run.login(data)


class _Session:
    def __init__(self, owner, direction):
        self.owner = owner
        self.service = owner.service
        self.boxes = owner.service.session
        self.condition = threading.Condition(owner.lock)
        self.link = Transport(owner.device)
        self.key = secrets.token_urlsafe(18)
        self.direction = direction
        self.phase = "connecting"
        self.deadline = time.monotonic() + 120
        self.invitation = self.code = self.message = ""
        self.rows = []
        self.accounts = {}
        self.selection = None
        self.remember = False
        self.logging_in = False
        self.stopped = False

    def stop(self, reason):
        self.stopped = True
        self.phase, self.message = "error", reason
        self.rows.clear()
        self.accounts.clear()
        self.invitation = self.code = ""
        self.condition.notify_all()
        self.link.close()

    def _live(self):
        app.require(not self.stopped and not self.service.closed.is_set(), EXPIRED)

    def snapshot(self):
        result = dict(session=self.key, direction=self.direction, phase=self.phase)
        if self.phase not in TERMINAL and self.phase != "importing":
            result["remaining"] = max(0, math.ceil(self.deadline - time.monotonic()))
        if self.phase == "inviting":
            result["invitation"] = self.invitation
        if self.phase == "verify":
            result["code"] = self.code
        if self.phase in ("choose", "preview", "importing", "results"):
            result["items"] = deepcopy(self.rows)
        if self.phase == "preview":
            with self.boxes.lock:
                result["capacity"] = 12 - len(self.boxes.accounts)
        if self.message:
            result["message"] = self.message
        return result

    def action(self, method, data):
        if method == "transferStatus":
            return self.snapshot()
        self._live()
        app.require(time.monotonic() < self.deadline, EXPIRED)
        if method == "transferConfirm":
            app.require(self.phase == "verify" and data.keys() == {"session"})
            self.selection = True
        elif method == "transferOffer":
            app.require(self.phase == "choose" and data.keys() == {"session", "items"})
            self.selection = _choices(data["items"], self.rows)
        else:
            app.require(method == "transferAccept" and self.phase == "preview"
                        and data.keys() == {"session", "items", "remember"} and type(data["remember"]) is bool)
            chosen = _choices(data["items"], self.rows)
            with self.boxes.lock:
                app.require(len(chosen) + len(self.boxes.accounts) <= 12, "最多连接 12 个邮箱，请减少选择。")
                known = self._known()
                app.require(all(r["email"].casefold() not in known for r in self.rows if r["id"] in chosen),
                            "邮箱列表已变化，请重新扫码。")
            self.selection = chosen
            self.remember = data["remember"]
        self.phase = "waiting"
        self.condition.notify_all()
        return self.snapshot()

    def _known(self):
        return {box.profile["email"].casefold() for box in self.boxes.accounts.values()}

    def _wait_for(self, phase):
        with self.condition:
            self._live()
            self.phase = phase
            self.selection = None
            while self.selection is None:
                self._live()
                self.condition.wait(timeout=0.5)
                self._live()
                self.link.check()
            return self.selection

    def _receive(self, kind, *fields):
        frame = self.link.recv()
        app.require(isinstance(frame, dict) and frame.keys() == {"type", *fields} and frame["type"] == kind)
        return frame

    def exchange(self, invitation):
        receipt = False
        try:
            code = self.link.accept() if invitation is None else self.link.join(invitation, self.direction)
            with self.condition:
                self._live()
                self.invitation = ""
                self.code = code
                self.deadline = time.monotonic() + 300
            self._wait_for("verify")
            self.link.send({"type": "confirm"})
            self._receive("confirm")
            if self.direction == "send":
                self._send()
                receipt = True
                self._receive("received")
                with self.condition:
                    self._live()
                    self.phase = "sent"
                    self.rows.clear()
                    self.accounts.clear()
            else:
                self._import()
        except Exception as exc:
            with self.condition:
                if not self.stopped:
                    if receipt:
                        reason = "未收到回执，请先在新设备检查导入结果。"
                    elif isinstance(exc, _Changed):
                        reason = CHANGED
                    elif time.monotonic() >= self.deadline:
                        reason = "迁移超时，请重新扫码。"
                    else:
                        reason = INTERRUPTED
                    self.stop(reason)
        finally:
            self.link.close()

    def _send(self):
        with self.condition, self.boxes.lock:
            self._live()
            for box in self.boxes.accounts.values():
                profile = box.profile
                key = secrets.token_urlsafe(16)
                password = "password" in profile
                self.rows.append(dict(id=key, provider=profile["provider"], email=profile["email"],
                                      method="password" if password else "oauth",
                                      credential=bool(password and box.remembered)))
                self.accounts[key] = weakref.ref(box)
            if not self.rows:
                raise _Changed
        chosen = self._wait_for("choose")
        offered = [dict(row, credential=chosen[row["id"]]) for row in self.rows if row["id"] in chosen]
        self._export(offered, {})
        self.link.send({"type": "offer", "items": offered})
        accepted = _choices(self._receive("accept", "items")["items"], offered)
        secrets_by_id = self._export(offered, accepted)
        self.link.send({"type": "data", "credentials": secrets_by_id})

    def _export(self, rows, accepted):
        values = {}
        with self.condition, self.boxes.lock:
            self._live()
            for row in rows:
                key = row["id"]
                box = self.accounts[key]()
                if box is None or self.boxes.accounts.get(box.id) is not box:
                    raise _Changed
                profile = box.profile
                if (row["provider"] != profile["provider"] or row["email"] != profile["email"]
                        or (row["method"] == "password") != ("password" in profile)):
                    raise _Changed
                if accepted.get(key):
                    app.require(row["credential"] and box.remembered and row["method"] == "password")
                    values[key] = profile["password"]
        return values

    def _import(self):
        rows = _manifest(self._receive("offer", "items")["items"])
        with self.condition, self.boxes.lock:
            self._live()
            known = self._known()
            for row in rows:
                if row["email"].casefold() in known:
                    row.update(status="skipped", credential=False, message="本机已连接")
            self.rows = rows
        chosen = self._wait_for("preview")
        self.link.send({"type": "accept", "items": [dict(id=k, credential=v) for k, v in chosen.items()]})
        values = self._receive("data", "credentials")["credentials"]
        app.require(isinstance(values, dict) and values.keys() == {k for k, v in chosen.items() if v})
        for value in values.values():
            app.require(isinstance(value, str) and 0 < len(value) <= 512
                        and value.strip() and not any(c in value for c in "\r\n\0"))
        with self.condition:
            self._live()
            self.phase = "importing"
            for row in rows:
                if row["id"] not in chosen:
                    row.setdefault("status", "skipped")
                elif row["id"] not in values:
                    row["status"] = "login"
                row["credential"] = False
        try:
            self.link.send({"type": "received"})
        except OSError:
            pass  # All requested data arrived. Only the sender may be missing its receipt.
        finally:
            self.link.close()
        for row in rows:
            if row["id"] in values:
                self._connect(row, values.pop(row["id"]))
        with self.condition:
            self._live()
            self.phase = "results"

    def login(self, data):
        with self.condition:
            self._live()
            app.require(self.phase == "results" and not self.logging_in)
            row = next((r for r in self.rows if r["id"] == data.get("id")), None)
            app.require(row and row.get("status") in ("login", "failed"))
            password = None
            if row["method"] == "password":
                password = app.text(data, "password", 512)
            else:
                app.require("password" not in data)
            self.logging_in = True
        try:
            self._connect(row, password)
            with self.condition:
                self._live()
                return self.snapshot()
        finally:
            with self.condition:
                self.logging_in = False

    def _connect(self, row, password):
        with self.condition, self.boxes.lock:
            self._live()
            if row["email"].casefold() in self._known():
                row.update(status="skipped", message="本机已连接")
                return
        try:
            if row["method"] == "password":
                profile = app.password_profile(dict(provider=row["provider"], email=row["email"], password=password))
                self._save(row, profile)
            else:
                with self.service.authorization(row["provider"], row["email"]) as profile:
                    self._save(row, profile)
        except Exception:
            with self.condition:
                self._live()
                row.update(status="failed", message="未能连接，请检查授权和网络后重试。")

    def _save(self, row, profile):
        with self.condition, self.boxes.lock:
            self._live()
            if row["provider"] != profile["provider"] or row["email"].casefold() != profile["email"].casefold():
                row.update(status="failed", message="请选择清单中的原邮箱。")
                return
            if row["email"].casefold() in self._known():
                row.update(status="skipped", message="本机已连接")
                return
            result = self.boxes.connect(profile, {"remember": self.remember})
            row.update(status="connected", account=result["account"])
            row.pop("message", None)
