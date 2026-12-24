"""Device-local inbox polling. Native callbacks receive only counts or cache invalidations."""
import json
import threading

import app


class Receiving:
    def __init__(self, service):
        self.service = service
        self._state = threading.Condition()
        self._save = threading.Lock()
        self._poll = threading.Lock()
        self._thread = None
        self._notification_generation = 0
        self._schedule = 0
        self.bind()
        try:
            settings = json.loads(service.preferences.stringForKey_("Receiving"))
            self._validate(settings)
        except (AttributeError, TypeError, ValueError, OSError, RecursionError, app.RequestError):
            settings = dict(background=False, interval=15, notifications=False)
        self._settings = settings

    def bind(self, *, notify=None, changed=None, permission=None, settings_changed=None):
        self._notify = notify
        self._changed = changed
        self._permission = permission
        self._settings_changed = settings_changed

    def _validate(self, data):
        intervals = (15, 30, 60) if self.service.android else (5, 15, 30, 60)
        app.require(isinstance(data, dict) and data.keys() == {"background", "interval", "notifications"}
                    and type(data["background"]) is bool and type(data["notifications"]) is bool
                    and type(data["interval"]) is int and data["interval"] in intervals)

    def settings(self):
        with self._state:
            return self._settings.copy()

    def _persist(self, settings):
        try:
            self.service.preferences.setObject_forKey_(json.dumps(settings), "Receiving")
        except Exception:
            raise app.RequestError("无法保存收信设置，请稍后重试。") from None

    def configure(self, data):
        self._validate(data)
        # A system permission dialog can stay open. Never hold the timer or
        # mailbox lock while waiting for the user.
        with self._save:
            previous = self.settings()
            if data == previous:
                return previous
            if data["notifications"] and not previous["notifications"]:
                try:
                    granted = self._permission and self._permission()
                except Exception:
                    granted = False
                app.require(granted, "未获系统通知权限，请在系统设置中允许通知。")
            with self._state:
                app.require(not self.service.closed.is_set())
                self._persist(data)
                reschedule = any(data[key] != previous[key] for key in ("background", "interval"))
                if self._settings_changed:
                    try:
                        self._settings_changed(data.copy())
                    except Exception:
                        self._persist(previous)
                        self._try(self._settings_changed, previous.copy())
                        raise app.RequestError("无法更新后台收信任务，请稍后重试。") from None
                self._settings = data.copy()
                if data["notifications"] != previous["notifications"]:
                    self._notification_generation += 1
                if reschedule:
                    self._schedule += 1
                    self._state.notify_all()
                return data.copy()

    @staticmethod
    def _try(callback, *args):
        # A native shell may already be gone. Never fail a mail operation or
        # relay a platform exception to the page.
        try:
            if callback:
                return callback(*args)
        except Exception:
            return None

    def _publish(self, arrivals, generation, allowed):
        session = self.service.session
        # Final job check, mailbox identity and native submission share the
        # same boundary as disconnect and settings changes. No provider I/O.
        with session.lock, self._state:
            if self.service.closed.is_set() or generation != self._notification_generation or not allowed():
                return 0
            count = 0
            for box, ids in arrivals:
                if session.accounts.get(box.id) is not box:
                    continue
                for mid in ids:
                    item = box.remote.get(mid)
                    flags = box.changes.get(mid, {})
                    if item and flags.get("unread", item["unread"]) and flags.get("folder", "inbox") == "inbox":
                        count += 1
            if count and self._settings["notifications"]:
                self._try(self._notify, count)
        return count

    def inbox(self, data):
        with self._state:
            generation = self._notification_generation
        arrivals = []
        result = self.service.session.request("inbox", data, arrivals=arrivals)
        self.service._drop_stale_reader()
        if arrivals:
            self._publish(arrivals, generation, lambda: True)
        return result

    def poll(self, allowed=lambda: True):
        if not self._poll.acquire(blocking=False):
            return 0
        try:
            with self._state:
                generation = self._notification_generation
                schedule = self._schedule

            def active():
                with self._state:
                    return (self._settings["background"] and self._schedule == schedule
                            and not self.service.closed.is_set() and self._try(allowed))

            if not active():
                return 0
            session = self.service.session
            try:
                session.load()
            except app.RequestError:
                return 0
            with session.lock:
                boxes = [box for box in session.accounts.values() if box.remembered]
            arrivals = []
            updated = False
            for box in boxes:
                if not active():
                    break
                try:
                    session.request("inbox", {"accountId": box.id}, expected=box, allowed=active, arrivals=arrivals)
                except Exception:
                    # Each account has its own network and authorization state.
                    continue
                updated = True
            if updated and not self.service.closed.is_set():
                self.service._drop_stale_reader()
                self._try(self._changed)
            return self._publish(arrivals, generation, active)
        finally:
            self._poll.release()

    def start_desktop(self):
        with self._state:
            if self.service.android or self._thread or self.service.closed.is_set():
                return
            self._thread = threading.Thread(target=self._run, name="Foldmail inbox", daemon=True)
            self._thread.start()

    def _run(self):
        while not self.service.closed.is_set():
            with self._state:
                if self.service.closed.is_set():
                    return
                schedule = self._schedule
                timeout = self._settings["interval"] * 60 if self._settings["background"] else None
                if self._state.wait_for(lambda: self.service.closed.is_set() or schedule != self._schedule,
                                        timeout=timeout):
                    continue
            self.poll(allowed=lambda: not self.service.reader.device.visible and self._schedule == schedule)

    def close(self):
        with self._state:
            self._state.notify_all()
