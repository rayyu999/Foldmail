"""Local inbox deltas and native timer policy, with no real mail or platform notifications."""
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import Mock, patch

import app
import providers
from desktop.service import DesktopService


class Prefs(dict):
    def stringForKey_(self, key):
        return self.get(key)

    def setObject_forKey_(self, value, key):
        self[key] = value

    def boolForKey_(self, key):
        return bool(self.get(key))


class Vault(dict):
    def load_all(self):
        return deepcopy(list(self.values())), 0

    def save(self, record):
        self[record["id"]] = deepcopy(record)

    def remove(self, key):
        del self[key]


def page(*ids, source="gmail", cursor=None, warning=""):
    return providers.InboxPage([dict(id=mid, subject="private", body="private",
                                     date=f"2026-12-23T15:{int(mid.split(':')[-1]):02d}:00Z",
                                     unread=mid != "4") for mid in ids], cursor, source=source, warning=warning)


class ReceivingTests(unittest.TestCase):
    def setUp(self):
        self.prefs, self.vault, self.notifications = Prefs(), Vault(), []
        self.changed = Mock()
        self.permission = Mock(return_value=True)
        self.reschedule = Mock()
        self.start()
        self.addCleanup(lambda: self.service.close())

    def start(self, platform="windows"):
        if hasattr(self, "service"):
            self.service.close()
        self.service = DesktopService(self.fail, vault=self.vault, preferences=self.prefs, platform=platform)
        self.req = self.service.request
        self.receiving = self.service.receiving
        self.receiving.bind(notify=self.notifications.append, changed=self.changed,
                            permission=self.permission, settings_changed=self.reschedule)

    def configure(self, background=True, interval=15, notifications=True):
        return self.req("setReceiveSettings", dict(background=background, interval=interval,
                                                   notifications=notifications))

    def connect(self, local="me", remember=True):
        self.req("session", {})
        profile = {"provider": "gmail", "email": local + "@example.org", "refresh_token": "private"}
        return self.service.session.connect(profile, {"remember": remember})["account"]["id"]

    def inbox(self, key, messages, more=False):
        with patch.object(providers, "fetch_inbox", return_value=messages):
            return self.req("inbox", {"accountId": key, "more": more})

    def test_settings_persist_and_reject_invalid_or_untrusted_values(self):
        default = dict(background=False, interval=15, notifications=False)
        self.assertEqual(self.req("receiveSettings", {}), default)
        for invalid in (dict(default, interval=1), dict(default, interval=True), dict(default, interval=30.0),
                        dict(default, background=1), dict(default, notifications="true"), {"background": True},
                        dict(default, subject="private")):
            with self.assertRaises(app.RequestError):
                self.req("setReceiveSettings", invalid)
        with self.assertRaises(app.RequestError):
            self.req("receiveSettings", {"notify": 1})
        self.permission.assert_not_called()
        enabled = self.configure(interval=5)
        self.permission.assert_called_once_with()
        self.reschedule.assert_called_with(enabled)
        kept = self.configure(background=False, interval=30)
        self.start()
        self.assertEqual(self.req("receiveSettings", {}), kept)
        self.assertTrue(kept["notifications"])
        self.assertFalse(kept["background"])
        self.permission.assert_called_once_with()
        self.start("android")
        with self.assertRaises(app.RequestError):
            self.configure(interval=5)
        self.assertEqual(self.configure(interval=60)["interval"], 60)
        self.prefs["Receiving"] = '{"background":true}'
        self.start()
        self.assertEqual(self.req("receiveSettings", {}), default)

    def test_denial_storage_and_scheduling_errors_keep_previous_settings(self):
        prev = self.configure(notifications=False)
        self.permission.return_value = False
        with self.assertRaisesRegex(app.RequestError, "通知权限"):
            self.configure()
        with patch.object(self.prefs, "setObject_forKey_", side_effect=OSError("private")):
            with self.assertRaisesRegex(app.RequestError, "保存"):
                self.configure(interval=60, notifications=False)
        self.reschedule.side_effect = OSError("private")
        with self.assertRaisesRegex(app.RequestError, "后台"):
            self.configure(interval=30, notifications=False)
        self.assertEqual(self.receiving.settings(), prev)
        self.assertEqual(json.loads(self.prefs["Receiving"]), prev)

    def test_only_new_unread_heads_alert_across_restart_and_source_change(self):
        self.configure(background=False)
        key = self.connect()
        self.inbox(key, page("3", "2", cursor="tail"))
        self.inbox(key, page("1"), more=True)
        self.req("patch", dict(accountId=key, id="3", fields={"unread": True}))
        self.inbox(key, page("3", "2", "1"))
        self.assertFalse(self.notifications)
        self.inbox(key, page("6", "5", "4", "3"))
        self.assertEqual(self.notifications, [2])
        self.start()
        self.inbox(key, page("6", "5", "4", "3"))
        self.inbox(key, page("5", "4", "3", "2"))
        self.inbox(key, page("6", "5", "4"))
        self.inbox(key, page("7:8", source="imap:7"))
        self.inbox(key, page("8:9", source="imap:8"))
        self.assertEqual(self.notifications, [2])
        self.inbox(key, page("8:10", "8:9", source="imap:8"))
        self.assertEqual(self.notifications, [2, 1])

    def test_empty_first_page_then_a_new_message_and_no_alert_from_partial_initial_sync(self):
        self.configure()
        a, b = self.connect(), self.connect("other")
        self.inbox(a, page())
        self.inbox(b, page("1", warning="offline"))
        self.inbox(b, page("2", "1"))
        self.assertFalse(self.notifications)
        self.inbox(a, page("1"))
        self.assertEqual(self.notifications, [1])

    def test_background_is_opt_in_filters_temporary_and_notifies_one_total(self):
        a, b = self.connect(), self.connect("other")
        self.connect("temp", remember=False)
        with patch.object(providers, "fetch_inbox", return_value=page("1")) as fetch:
            self.assertEqual(self.receiving.poll(), 0)
            fetch.assert_not_called()
            self.configure()
            self.receiving.poll()
            self.assertEqual(fetch.call_count, 2)
            self.assertFalse(self.notifications)
            fetch.return_value = page("2", "1")
            self.assertEqual(self.receiving.poll(), 2)
            self.assertEqual(self.notifications, [2])
            self.assertEqual(self.changed.call_count, 2)
            self.assertEqual({row.args[0]["id"] for row in fetch.call_args_list}, {a, b})
            self.configure(notifications=False)
            fetch.return_value = page("3", "2")
            self.receiving.poll()
            self.assertEqual(self.notifications, [2])
            self.assertEqual(self.changed.call_count, 3)

    def test_offline_account_does_not_block_next_and_disabled_job_never_starts(self):
        self.configure()
        self.connect()
        key = self.connect("ok")
        self.inbox(key, page("1"))
        with patch.object(providers, "fetch_inbox", side_effect=[providers.ProviderError("offline"), page("2")]) as fetch:
            self.assertEqual(self.receiving.poll(allowed=lambda: False), 0)
            fetch.assert_not_called()
            self.receiving.poll()
            self.assertEqual(self.notifications, [1])

    def test_disabling_during_fetch_suppresses_late_notification_and_stops_next_account(self):
        self.configure()
        self.inbox(self.connect(), page("1"))
        self.connect("other")
        entered, resume = threading.Event(), threading.Event()

        def pending(*args, **kwargs):
            entered.set()
            resume.wait(5)
            return page("2")

        with patch.object(providers, "fetch_inbox", side_effect=pending) as fetch:
            worker = threading.Thread(target=self.receiving.poll)
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.receiving.poll(), 0)
                self.configure(background=False)
            finally:
                resume.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(self.notifications, [])

    def test_disconnect_and_cancel_during_fetch_do_not_notify(self):
        self.configure()
        key = self.connect()
        self.inbox(key, page("1"))

        def disconnect(*args, **kwargs):
            self.req("disconnect", {"accountId": key})
            return page("2")

        with patch.object(providers, "fetch_inbox", side_effect=disconnect):
            self.assertEqual(self.receiving.poll(), 0)
        self.assertFalse(self.notifications)
        self.assertFalse(self.vault)

    def test_notification_switch_does_not_interrupt_other_accounts_or_replay_mail(self):
        self.configure()
        a, b = self.connect(), self.connect("other")
        for key in (a, b):
            self.inbox(key, page("1"))

        def receive(*args, **kwargs):
            self.configure(notifications=False)
            return page("2", "1")

        with patch.object(providers, "fetch_inbox", side_effect=receive) as fetch:
            self.receiving.poll()
            self.assertEqual(fetch.call_count, 2)
        self.configure()
        with patch.object(providers, "fetch_inbox", return_value=page("2", "1")):
            self.receiving.poll()
        self.assertFalse(self.notifications)

    def test_only_persisted_arrivals_can_notify_and_native_failure_does_not_undo_sync(self):
        self.configure()
        key = self.connect()
        self.inbox(key, page("1"))
        with patch.object(self.vault, "save", side_effect=OSError("private")):
            self.assertIn("保存失败", self.inbox(key, page("2"))["warning"])
        self.assertFalse(self.notifications)
        notify = Mock(side_effect=OSError("private"))
        self.receiving.bind(notify=notify, changed=Mock(side_effect=OSError("private")))
        with patch.object(providers, "fetch_inbox", return_value=page("3", "2")):
            self.assertEqual(self.receiving.poll(), 1)
        notify.assert_called_once_with(1)
        self.assertIn("3", self.vault[key]["remote"])

    def test_desktop_timer_sleeps_when_off_reschedules_and_only_polls_hidden(self):
        from queue import Queue
        waits = Queue()
        original = self.receiving._state.wait_for
        device = self.service.reader.device
        self.connect()

        def wait_for(predicate, timeout=None):
            waits.put(timeout)
            # Expire a visible timer then a hidden one. All other waits are
            # woken by real settings changes or shutdown, without wall-clock sleeps.
            if timeout == 300 and not expired[0]:
                expired[0] = True
                return False
            if timeout == 1800 and not expired[1]:
                expired[1] = True
                return False
            return original(predicate, timeout)

        expired = [False, False]
        with patch.object(self.receiving._state, "wait_for", side_effect=wait_for), \
                patch.object(providers, "fetch_inbox", return_value=page("1")) as fetch:
            self.receiving.start_desktop()
            self.receiving.start_desktop()
            try:
                self.assertIsNone(waits.get(timeout=3))
                self.configure(interval=5)
                self.assertEqual(waits.get(timeout=3), 300)
                self.assertEqual(waits.get(timeout=3), 300)
                fetch.assert_not_called()
                device.visible = False
                self.configure(interval=30)
                self.assertEqual(waits.get(timeout=3), 1800)
                self.assertEqual(waits.get(timeout=3), 1800)
                fetch.assert_called_once()
                self.configure(background=False)
                self.assertIsNone(waits.get(timeout=3))
            finally:
                self.service.close()
                self.receiving._thread.join(3)
            self.assertFalse(self.receiving._thread.is_alive())

    def test_gmail_uses_server_receipt_time_even_when_sender_date_is_in_the_future(self):
        self.configure()
        key = self.connect()

        def sync(mid, received_ms, sent_year):
            message = dict(id=mid, labelIds=["INBOX", "UNREAD"], internalDate=str(received_ms),
                           payload={"mimeType": "text/plain", "headers": [
                               {"name": "Date", "value": f"17 Dec {sent_year} 12:00:00 +0000"}]})
            with patch.object(providers, "_api", side_effect=[{"messages": [{"id": mid}]}, message]):
                result = self.req("inbox", {"accountId": key})
            self.assertTrue(result["messages"][0]["date"].startswith(str(sent_year)))
            self.assertNotIn("internalDate", str(result))

        sync("first", 1797500000000, 2099)
        self.start()
        sync("new", 1797500001000, 2026)
        self.assertEqual(self.notifications, [1])
        sync("history", 1797499999000, 2100)
        self.assertEqual(self.notifications, [1])

    def test_partial_refresh_after_baseline_notifies_each_delivered_message_once(self):
        self.configure()
        key = self.connect()
        self.inbox(key, page("1"))
        self.inbox(key, page("3", warning="offline"))
        self.inbox(key, page("3", "2", "1"))
        self.assertEqual(self.notifications, [1, 1])

    def test_replanning_background_keeps_foreground_notification(self):
        self.configure()
        key = self.connect()
        self.inbox(key, page("1"))

        def reschedule(*args, **kwargs):
            self.configure(interval=60)
            return page("2")

        with patch.object(providers, "fetch_inbox", side_effect=reschedule):
            self.req("inbox", {"accountId": key})
        self.assertEqual(self.notifications, [1])

    def test_disconnect_during_final_job_check_suppresses_notification(self):
        self.configure()
        key = self.connect()
        self.inbox(key, page("1"))

        def check():
            if self.changed.called and key in self.service.session.accounts:
                self.req("disconnect", {"accountId": key})
            return True

        with patch.object(providers, "fetch_inbox", return_value=page("2")):
            self.assertEqual(self.receiving.poll(allowed=check), 0)
        self.assertFalse(self.notifications)
