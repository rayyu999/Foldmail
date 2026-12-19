"""One connection, two explicit confirmations, and a separately approved credential subset."""
import math
import re
import secrets
import threading
import time
import weakref
from contextlib import contextmanager
from copy import deepcopy

import app
import providers
from desktop.transfer_transport import Transport, TransportError, interfaces

INTERRUPTED = "迁移已中断。请检查两台设备的局域网、VPN 和防火墙设置，再重新扫码。"
CHANGED = "发送端的邮箱已变更，请重新扫码并选择邮箱。"
EXPIRED = "本次迁移已结束，请重新扫码。"
TERMINAL = {"results", "sent", "error"}
ROW_KEYS = {"id", "provider", "email", "method", "credential"}


class _Changed(TransportError):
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
        address = item["email"]
        app.require(providers.is_valid_email(address))
        if item["method"] == "oauth":
            app.require(item["provider"] in app.OAUTH and not item["credential"])
        else:
            app.require(item["method"] == "password" and item["provider"] in app.PASSWORD
                        and address == app.address(item, "email"))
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
                         "transferOffer", "transferAccept", "transferLogin", "transferCancelLogin", "transferCancel"))

    def __init__(self, service, device=None):
        self.service = service
        self.device = device
        self.lock = threading.RLock()
        self.current = None
        self.locked = False

    def _interrupt(self, run, reason, *, clear=False):
        # Signal before waiting for the state lock. The worker may already hold it
        # while waiting for an inbox write to release the separate mailbox lock.
        run.revoked.set()
        with self.lock:
            if self.current is run:
                run.stop(reason)
                if clear:
                    self.current = None

    def screen_locked(self, locked):
        self.locked = locked
        run = self.current
        if locked and run:
            self._interrupt(run, "设备已锁定，请重新扫码。")

    def network_changed(self):
        run = self.current
        if run and run.phase not in TERMINAL:
            self._interrupt(run, "局域网已变化，请重新扫码。")

    def hide(self):
        run = self.current
        if run and (run.phase not in TERMINAL or (run.logging_in and not run.oauth)):
            self._interrupt(run, "迁移已暂停。请回到迁移页重新扫码。")

    def close(self):
        run = self.current
        if run:
            self._interrupt(run, EXPIRED, clear=True)

    def request(self, method, data):
        if method in ("transferCancel", "transferCancelLogin"):
            run = self.current
            app.require(run and data.get("session") == run.key, EXPIRED)
            if method == "transferCancel":
                self._interrupt(run, EXPIRED, clear=True)
            else:
                app.require(data.keys() == {"session", "attempt"})
                attempt, event = run.login_slot
                if run.phase == "results" and data["attempt"] == attempt:
                    event.set()
                    with self.lock:
                        if self.current is run and run.cancelled is event:
                            run.cancel_attempt()
            return {}
        if method == "transferInfo":
            app.require(not data)
            try:
                available = interfaces(self.device)
            except OSError:
                available = []
            with self.lock, self.service.session.lock:
                info = dict(interfaces=available, canSend=bool(self.service.session.accounts))
                if self.current and self.current.phase == "results" and not self.locked:
                    info["resume"] = self.current.snapshot()
                return info
        with self.lock:
            app.require(not self.service.closed.is_set())
            if method != "transferStatus":
                app.require(not self.locked and self.service.reader.device.readerVisible(),
                            "请在应用前台继续迁移。")
            if method == "transferStart":
                app.require(self.current is None or self.current.phase in TERMINAL,
                            "请先结束当前迁移。")
                app.require(data.keys() in ({"direction", "address"}, {"direction", "invitation"},
                                            {"direction", "invitation", "localAddress"}))
                local = None
                if "localAddress" in data:
                    app.require(not self.service.android)
                    local = app.text(data, "localAddress", 15, trim=False)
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
                    run._live()
                    app.require(self.service.reader.device.readerVisible())
                    if "address" in data:
                        app.require(not self.service.android)
                        run.invitation = run.link.host(app.text(data, "address", 15, trim=False), direction)
                        run.phase = "inviting"
                        join = None
                    else:
                        join = app.text(data, "invitation", 1024, trim=False)
                    run._live()
                    run.worker = threading.Thread(target=run.exchange, args=(join, local), daemon=True)
                    run.worker.start()
                    return run.snapshot()
                except Exception as exc:
                    self.close()
                    raise app.RequestError(str(exc) if isinstance(exc, TransportError) else INTERRUPTED) from None
            run = self.current
            app.require(run and data.get("session") == run.key, EXPIRED)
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
        self.pending = {}
        self.logging_in = self.oauth = False
        self.login_slot = (secrets.token_urlsafe(16), threading.Event())
        self.revoked = threading.Event()
        self.stopped = False

    @property
    def cancelled(self):
        return self.login_slot[1]

    def cancel_attempt(self):
        self.cancelled.set()
        if self.logging_in and self.owner.device is not None:
            self.owner.device.cancelTransferLogin()

    def stop(self, reason):
        self.revoked.set()
        self.stopped = True
        self.cancel_attempt()
        self.pending.clear()
        self.phase, self.message = "error", reason
        self.rows.clear()
        self.accounts.clear()
        self.invitation = self.code = ""
        self.condition.notify_all()
        self.link.close()

    def _live(self):
        app.require(not self.revoked.is_set() and not self.owner.locked and not self.service.closed.is_set(), EXPIRED)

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
        if self.phase == "results":
            result["attempt"] = self.login_slot[0]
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

    def exchange(self, invitation, local):
        receipt = False
        try:
            self._live()
            if invitation is None:
                code = self.link.accept()
            elif local is None:
                code = self.link.join(invitation, self.direction)
            else:
                code = self.link.join(invitation, self.direction, local)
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
                    elif isinstance(exc, TransportError):
                        reason = str(exc)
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

        @contextmanager
        def guard():
            with self.condition, self.boxes.lock:
                self._export(offered, {})
                self._live()
                yield

        self.link.send({"type": "offer", "items": offered}, guard=guard)
        accepted = _choices(self._receive("accept", "items")["items"], offered)
        secrets_by_id = self._export(offered, accepted)
        try:
            self.link.send({"type": "data", "credentials": secrets_by_id}, guard=guard)
        finally:
            secrets_by_id.clear()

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
        app.require(all(isinstance(value, str) and 0 < len(value) <= 512
                        and value.strip() and not any(c in value for c in "\r\n\0") for value in values.values()))
        with self.condition:
            self._live()
            self.pending = values
            self.phase = "importing"
            for row in rows:
                if row["id"] not in chosen:
                    row.setdefault("status", "skipped")
                elif row["id"] not in values:
                    row["status"] = "login"
                row["credential"] = False
        del values
        self.link.finish_receive()
        with self.condition:
            self._live()
            if self.pending:
                threading.Thread(target=self._monitor_import, daemon=True).start()
        for row in rows:
            with self.condition:
                self._live()
                password = self.pending.pop(row["id"], None)
            if password is not None:
                self._connect(row, password)
                del password
        with self.condition:
            self._live()
            self.phase = "results"
            self.condition.notify_all()

    def _monitor_import(self):
        # Provider verification can block for several seconds. Drop pending secrets
        # if the selected interface disappears while the provider is responding.
        with self.condition:
            while self.phase == "importing":
                self.condition.wait(timeout=0.5)
                if self.phase != "importing":
                    break
                try:
                    self.link.check()
                except OSError:
                    self.stop("局域网已变化或迁移已超时，请重新扫码。")

    def login(self, data):
        with self.condition:
            self._live()
            app.require(self.phase == "results" and not self.logging_in
                        and data.get("attempt") == self.login_slot[0])
            row = next((r for r in self.rows if r["id"] == data.get("id")), None)
            app.require(row and row.get("status") in ("login", "failed"))
            password = None
            if row["method"] == "password":
                password = app.text(data, "password", 512)
            else:
                app.require("password" not in data)
            self.logging_in = True
            self.oauth = row["method"] == "oauth"
            self.message = ""
        try:
            self._connect(row, password)
        finally:
            with self.condition:
                self.logging_in = self.oauth = False
                self.login_slot = (secrets.token_urlsafe(16), threading.Event())
        with self.condition:
            self._live()
            return self.snapshot()

    def _cancelled(self):
        if not self.logging_in:
            return False
        return self.cancelled.is_set() or (self.service.device_cancelled and self.service.device_cancelled())

    def _connect(self, row, password):
        with self.condition, self.boxes.lock:
            self._live()
            if self.phase == "importing":
                self.link.check()
            if row["email"].casefold() in self._known():
                row.update(status="skipped", message="本机已连接")
                return
        try:
            app.require(not self._cancelled())
            if row["method"] == "password":
                profile = app.password_profile(dict(provider=row["provider"], email=row["email"], password=password))
                self._save(row, profile)
            else:
                with self.service.authorization(row["provider"], row["email"], self.cancelled) as profile:
                    self._save(row, profile)
        except TransportError:
            raise
        except Exception:
            with self.condition:
                self._live()
                if self._cancelled():
                    self.message = "已取消授权。"
                    return
                row.update(status="failed", message="未能连接，请检查授权和网络后重试。")

    def _save(self, row, profile):
        with self.condition, self.boxes.lock:
            self._live()
            app.require(not self._cancelled() and not self.owner.locked)
            if not self.oauth:
                app.require(self.service.reader.device.readerVisible())
            if self.owner.device is not None:
                app.require(self.owner.device.transferUnlocked())
            if self.phase == "importing":
                self.link.check()
            if row["provider"] != profile["provider"] or row["email"].casefold() != profile["email"].casefold():
                row.update(status="failed", message="请选择清单中的原邮箱。")
                return
            if row["email"].casefold() in self._known():
                row.update(status="skipped", message="本机已连接")
                return
            self._live()
            app.require(not self._cancelled())
            try:
                result = self.boxes.connect(profile, {"remember": self.remember})
            except app.RequestError as exc:
                row.update(status="failed", message=str(exc))
                return
            row.update(status="connected", account=result["account"])
            row.pop("message", None)
