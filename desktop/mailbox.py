"""Desktop account lifecycle. No credentials or provider objects cross the UI bridge."""
import json
import secrets
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

import app
import providers
if sys.platform == "win32":
    from desktop.windows_vault import VaultError
    STORAGE_ACCESS = "Windows 账户和目录权限"
elif sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
    # The phone adapter translates Android Keystore and file failures to OSError.
    VaultError = OSError
    STORAGE_ACCESS = "Android 密钥库"
else:
    from desktop.vault import VaultError
    STORAGE_ACCESS = "钥匙串权限"

LOCAL_LIMIT = 100
READER_BYTES = 5 * 1024 * 1024
STORAGE_ERROR = f"无法保存本机数据，请检查{STORAGE_ACCESS}和磁盘空间。也可取消勾选记住账号后临时连接。"
REMOVED = "该账号已断开或已重新连接。"


def now():
    return datetime.now(timezone.utc).isoformat()


def durable_credentials(profile, google_token):
    mode = profile.get("google_auth")
    if mode is None:
        return bool(profile.get("password") or profile.get("refresh_token"))
    if profile.get("provider") != "gmail" or "password" in profile:
        return False
    if mode == "android":
        return callable(google_token) and "refresh_token" not in profile
    return mode == "desktop" and bool(profile.get("refresh_token"))


@dataclass
class FolderStore:
    remote: dict = field(default_factory=dict)
    changes: dict = field(default_factory=dict)
    progress: app.InboxProgress = field(default_factory=app.InboxProgress)


def _sent_recipient(value):
    pairs = providers._parse_addresses(value or "")
    for _, addr in pairs:
        if addr:
            return addr.casefold()
    return str(value or "").strip().casefold()


@dataclass
class Mailbox:
    profile: dict
    remembered: bool
    last_sync: str = ""
    remote: dict = field(default_factory=dict)
    changes: dict = field(default_factory=dict)
    sent: list = field(default_factory=list)
    progress: app.InboxProgress = field(default_factory=app.InboxProgress)
    folders: dict = field(default_factory=dict)
    network: threading.Lock = field(default_factory=threading.Lock)
    reader_sources: dict = field(default_factory=dict)
    reader_sizes: dict = field(default_factory=dict)
    recent_ids: list = field(default_factory=list)
    newest: str = ""

    def folder_store(self, folder):
        app.require(folder in ("sent", "spam"))
        store = self.folders.get(folder)
        if store is None:
            store = self.folders[folder] = FolderStore()
        return store

    def has_remote(self, mid):
        return mid in self.remote or any(mid in store.remote for store in self.folders.values())

    def find_remote(self, mid):
        if mid in self.remote:
            return "inbox", mid, self.remote[mid]
        for folder, store in self.folders.items():
            if mid in store.remote:
                _, raw_id = app.parse_folder_message_id(mid)
                return folder, raw_id, store.remote[mid]
        return None

    def find_message(self, mid):
        found = self.find_remote(mid)
        if found is not None:
            return found[2]
        return next((m for m in self.sent if m["id"] == mid), None)

    def cache_reader(self, mid, source):
        # Separate from public messages. This data is covered by the existing vault encryption.
        if not self.has_remote(mid) or not isinstance(source, dict) or not isinstance(source.get("html"), str):
            return
        size = len(json.dumps(source, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))
        self.reader_sources.pop(mid, None)
        self.reader_sizes.pop(mid, None)
        if size > READER_BYTES:
            return
        self.reader_sources[mid] = source
        self.reader_sizes[mid] = size
        while len(self.reader_sources) > LOCAL_LIMIT or sum(self.reader_sizes.values()) > READER_BYTES:
            first = next(iter(self.reader_sources))
            del self.reader_sources[first], self.reader_sizes[first]

    @property
    def id(self):
        return self.profile["id"]

    def public(self):
        return dict(app.public_account(self.profile), remembered=self.remembered, lastSync=self.last_sync)

    def snapshot(self, keys=None, folder="inbox", all_folders=False):
        if all_folders:
            messages = [dict(self.remote[key], **self.changes.get(key, {})) for key in self.remote]
            for name in ("sent", "spam"):
                store = self.folders.get(name)
                if store:
                    messages.extend(dict(store.remote[key], **store.changes.get(key, {})) for key in store.remote)
            messages.extend(self.sent)
            folder_has_more = {
                "inbox": bool(self.progress.cursor),
                "sent": bool(self.folders["sent"].progress.cursor) if "sent" in self.folders else False,
                "spam": bool(self.folders["spam"].progress.cursor) if "spam" in self.folders else False,
            }
            return {"messages": messages, "lastSync": self.last_sync,
                    "hasMore": bool(self.progress.cursor), "folderHasMore": folder_has_more, "partial": False}
        partial = keys is not None
        if folder != "inbox":
            store = self.folder_store(folder)
            messages = [dict(store.remote[key], **store.changes.get(key, {}))
                        for key in (keys if partial else store.remote) if key in store.remote]
            if folder == "sent" and not partial:
                messages.extend(self.sent)
            return {"folder": folder, "messages": messages,
                    "hasMore": bool(store.progress.cursor), "partial": partial}
        messages = [dict(self.remote[key], **self.changes.get(key, {}))
                    for key in (keys if partial else self.remote) if key in self.remote]
        if not partial:
            messages.extend(self.sent)
        return {"messages": messages, "lastSync": self.last_sync,
                "hasMore": bool(self.progress.cursor), "partial": partial}

    def record(self):
        # A short-lived access token never needs to be written to disk.
        identity = app.public_account(self.profile)
        for name in ("google_auth", "password", "refresh_token"):
            if name in self.profile:
                identity[name] = self.profile[name]
        folders = {
            name: {"remote": store.remote, "changes": store.changes, "progress": store.progress.record()}
            for name, store in self.folders.items()
            if name in ("sent", "spam") and (store.remote or store.progress.cursor)
        }
        return {"version": 1, "id": self.id, "profile": identity, "lastSync": self.last_sync,
                "recentIds": self.recent_ids, "newest": self.newest,
                **({"readerSources": self.reader_sources} if self.reader_sources else {}),
                **({"folders": folders} if folders else {}),
                "remote": self.remote, "changes": self.changes, "sent": self.sent, "progress": self.progress.record()}

    @classmethod
    def restore(cls, record, google_token=None):
        profile = record["profile"]
        key = record["id"]
        if (record["version"] != 1 or profile["id"] != key or not isinstance(key, str)
                or profile["provider"] not in providers.ALL_PROVIDERS or not isinstance(profile["email"], str)
                or not durable_credentials(profile, google_token)
                or "access_token" in profile or "_google_token" in profile
                or not isinstance(record["lastSync"], str) or not isinstance(record["changes"], dict)
                or not isinstance(record["remote"], dict) or not isinstance(record["sent"], list)):
            raise ValueError
        for message in [*record["remote"].values(), *record["sent"]]:
            if message["accountId"] != key or not isinstance(message["id"], str):
                raise ValueError
            if "bodyBlocks" in message and not app.valid_blocks(message["bodyBlocks"]):
                del message["bodyBlocks"]
            if "attachments" in message and not app.valid_attachments(message["attachments"]):
                del message["attachments"]
        folders = {}
        raw_folders = record.get("folders")
        if isinstance(raw_folders, dict):
            for name, entry in raw_folders.items():
                if name not in ("sent", "spam") or not isinstance(entry, dict):
                    continue
                remote = entry.get("remote")
                changes = entry.get("changes")
                if not isinstance(remote, dict) or not isinstance(changes, dict):
                    raise ValueError
                for mid, message in remote.items():
                    if (not isinstance(mid, str) or not isinstance(message, dict)
                            or message.get("accountId") != key or message.get("id") != mid
                            or message.get("folder") != name):
                        raise ValueError
                    if "bodyBlocks" in message and not app.valid_blocks(message["bodyBlocks"]):
                        del message["bodyBlocks"]
                    if "attachments" in message and not app.valid_attachments(message["attachments"]):
                        del message["attachments"]
                folders[name] = FolderStore(remote, changes, app.InboxProgress.restore(entry.get("progress")))
        progress = app.InboxProgress.restore(record.get("progress"))
        if not progress.source and record["remote"]:
            # Infer the identity scheme of a pre-pagination cache.
            if "password" in profile:
                first_id = next(iter(record["remote"]))
                progress.source = "imap:" + (first_id.partition(":")[0] if ":" in first_id else "")
            else:
                progress.source = profile["provider"]
        box = cls(profile, True, record["lastSync"], record["remote"], record["changes"], record["sent"], progress, folders)
        recent = record.get("recentIds")
        if isinstance(recent, list):
            box.recent_ids = [mid for mid in recent[:4 * app.PAGE_SIZE] if isinstance(mid, str)]
        if isinstance(record.get("newest"), str):
            box.newest = record["newest"]
        sources = record.get("readerSources")
        if isinstance(sources, dict):
            for mid, source in sources.items():
                box.cache_reader(mid, source)
        return box

    def _arrivals(self, latest, incoming):
        # A refresh may fill the bottom of a page after deletions. Compare IMAP
        # UIDs within their epoch, or the UTC dates returned by the API providers.
        source = getattr(incoming, "source", "")
        received = getattr(incoming, "received", None)
        reset = bool(self.progress.source and source and source != self.progress.source)
        imap = source.startswith("imap:")

        def position(mid, item):
            if received is not None:
                return received.get(mid, "")
            if not imap:
                return item.get("date", "")
            uid = mid.rsplit(":", 1)[-1]
            return uid.zfill(10) if uid.isdecimal() else ""

        if reset:
            self.recent_ids = []
            self.newest = ""
        elif self.last_sync and not self.newest:
            # Upgrade an older encrypted mailbox in place.
            self.newest = max((position(k, m) for k, m in self.remote.items()), default="")
        known = set(self.recent_ids)
        arrivals = []
        newest = self.newest
        for mid, item in latest.items():
            current = position(mid, item)
            if (self.last_sync and not reset and mid not in known and mid not in self.remote
                    and item["unread"] and (current > self.newest if imap else current >= self.newest)):
                arrivals.append(mid)
            newest = max(newest, current)
        # Don't advance past an undelivered detail. A retry may return a new
        # message between the previous boundary and this incomplete page.
        if not getattr(incoming, "warning", ""):
            self.newest = newest
        self.recent_ids = list(dict.fromkeys([*latest, *self.recent_ids]))[:4 * app.PAGE_SIZE]
        return arrivals

    def _dedupe_local_sent(self):
        store = self.folders.get("sent")
        if not store or not store.remote or not self.sent:
            return []
        remote_entries = []
        for mid, item in store.remote.items():
            dt = providers._parse_iso_datetime(item.get("date", ""))
            remote_entries.append((mid, item.get("subject", "").strip(), _sent_recipient(item.get("to")),
                                   dt.timestamp() if dt else None))
        kept = []
        removed = []
        for local in self.sent:
            l_subj = local.get("subject", "").strip()
            l_to = _sent_recipient(local.get("to"))
            l_dt = providers._parse_iso_datetime(local.get("date", ""))
            l_ts = l_dt.timestamp() if l_dt else None
            match = None
            for mid, r_subj, r_to, r_ts in remote_entries:
                if r_subj == l_subj and r_to and r_to == l_to and (
                        l_ts is None or r_ts is None or abs(r_ts - l_ts) <= 600):
                    match = mid
                    break
            if match is not None:
                if local.get("starred"):
                    store.changes.setdefault(match, {})["starred"] = True
                removed.append(local["id"])
            else:
                kept.append(local)
        self.sent = kept
        return removed

    def merge(self, incoming, more, sources=None, arrivals=None, folder="inbox"):
        app.require(folder in app.REMOTE_FOLDERS)
        if folder != "inbox":
            store = self.folder_store(folder)
            latest = {}
            raw_to_id = {}
            for msg in incoming:
                raw_id = str(msg.get("id") or "")
                item = app.public_message(msg, self.id, folder=folder)
                app.require(item["id"], "邮件缺少标识，已保留本机缓存。")
                latest[item["id"]] = item
                if raw_id:
                    raw_to_id[raw_id] = item["id"]
            warning = getattr(incoming, "warning", "")
            partial = bool(warning) or store.progress.accept(incoming, more)
            if not partial:
                store.remote = {}
            store.remote.update(latest)
            removed = self._dedupe_local_sent() if folder == "sent" else []
            self.trim()
            if sources:
                for raw_id, mid in reversed(list(raw_to_id.items())):
                    if raw_id in sources:
                        self.cache_reader(mid, sources[raw_id])
            result = self.snapshot(latest if partial else None, folder=folder)
            if warning:
                result.update(warning=warning, incomplete=True)
            if removed:
                result["removed"] = removed
            return result
        latest = {}
        for msg in incoming:
            item = app.public_message(msg, self.id)
            app.require(item["id"], "邮件缺少标识，已保留本机收件箱。")
            latest[item["id"]] = item
        # A failed detail leaves a gap even on the final page. Keep the original
        # cursor, head and last successful refresh until that page is complete.
        warning = getattr(incoming, "warning", "")
        if not more and (not warning or self.last_sync):
            ids = self._arrivals(latest, incoming)
            if arrivals is not None:
                arrivals.extend(ids)
        partial = bool(warning) or self.progress.accept(incoming, more)
        if not partial:
            # A complete inbox can evict vanished messages. Local archives survive.
            self.remote = {k: m for k, m in self.remote.items()
                           if self.changes.get(k, {}).get("folder") == "archive"}
        self.remote.update(latest)
        removed = self.trim()
        if sources:
            for mid in reversed(latest):
                if mid in sources:
                    self.cache_reader(mid, sources[mid])
        if not more and not warning:
            self.last_sync = now()
        result = self.snapshot(latest if partial else None)
        if warning:
            result.update(warning=warning, incomplete=True)
        if removed:
            result["removed"] = removed
        return result

    def trim(self):
        archived = [key for key in self.remote if self.changes.get(key, {}).get("folder") == "archive"]
        removed = sorted(archived, key=lambda k: self.remote[k]["date"], reverse=True)[LOCAL_LIMIT:]
        for key in removed:
            del self.remote[key]
        known = set(self.remote)
        for store in self.folders.values():
            store.changes = {key: flags for key, flags in store.changes.items() if key in store.remote}
            known.update(store.remote)
        for mid in self.reader_sources.keys() - known:
            del self.reader_sources[mid]
            self.reader_sizes.pop(mid, None)
        self.changes = {key: flags for key, flags in self.changes.items() if key in self.remote}
        return removed

    def patch(self, data):
        key = app.text(data, "id", 2048)
        fields = data.get("fields")
        app.require(isinstance(fields, dict) and fields and fields.keys() <= {"unread", "starred", "folder"})
        for name, value in fields.items():
            app.require(value in ("inbox", "archive") if name == "folder" else type(value) is bool)
        if key in self.remote:
            self.changes.setdefault(key, {}).update(fields)
            self.trim()
            return
        for store in self.folders.values():
            if key in store.remote:
                app.require("folder" not in fields)
                store.changes.setdefault(key, {}).update(fields)
                return
        for sent in self.sent:
            if sent["id"] == key:
                app.require("folder" not in fields)
                sent.update(fields)
                return
        raise app.RequestError("这封邮件已不在本机收件箱中。")


class Mailboxes:
    """Serialize provider access per account. Service state is locked only for local work."""

    def __init__(self, vault, closed, google_token=None, *, rich_mail=False):
        self.rich_mail = rich_mail
        self.vault = vault
        self.closed = closed
        self.google_token = google_token
        self.lock = threading.RLock()
        self.accounts = {}
        self.loaded = False
        self.warning = ""
        self.storage_locked = False

    def load(self):
        with self.lock:
            app.require(not self.closed.is_set())
            if self.loaded or self.vault is None:
                return
            self.loaded = True
            try:
                records, damaged = self.vault.load_all()
            except (VaultError, OSError):
                self.storage_locked = True
                self.warning = f"无法读取保存的邮箱。请检查{STORAGE_ACCESS}后重新打开 Foldmail。原记录已保留。"
                return
            for record in records:
                try:
                    box = Mailbox.restore(record, self.google_token)
                    self.accounts[box.id] = box
                except (KeyError, TypeError, ValueError, AttributeError):
                    damaged += 1
            if damaged:
                self.storage_locked = not self.accounts
                self.warning = f"有 {damaged} 个邮箱的本机记录无法读取。原记录已保留，请检查{STORAGE_ACCESS}后重启。"

    def persist(self, box):
        if not box.remembered:
            return
        try:
            self.vault.save(box.record())
        except (VaultError, OSError):
            raise app.RequestError(STORAGE_ERROR) from None

    def connect(self, profile, data):
        with self.lock:
            app.require(not self.closed.is_set())
            reconnect = data.get("reconnectId")
            remember = data.get("remember", False)
            app.require(type(remember) is bool)
            email = profile["email"].casefold()
            if reconnect:
                old = self.accounts.get(app.text(data, "reconnectId", 128))
                app.require(old, REMOVED)
                app.require(old.profile["provider"] == profile["provider"]
                            and email == old.profile["email"].casefold(), "请使用原来的邮箱地址重新授权。")
                app.require(not old.network.locked(), "该账号正在收发邮件，请等操作结束后重试。")
                box = replace(old, profile=dict(profile, id=old.id))
            else:
                app.require(all(a.profile["email"].casefold() != email for a in self.accounts.values()),
                            "这个邮箱已连接。请在管理邮箱中重新授权。")
                app.require(len(self.accounts) < 12, "最多同时连接 12 个邮箱。")
                box = Mailbox(dict(profile, id=secrets.token_urlsafe(16)), remember)
            if box.remembered:
                app.require(self.vault is not None and not self.storage_locked,
                            f"本机存储不可用，请检查{STORAGE_ACCESS}或使用临时连接。")
                app.require(durable_credentials(profile, self.google_token),
                            "未获得长期授权。请重新授权或取消勾选记住账号。")
                self.persist(box)
            self.accounts[box.id] = box
            return {"account": box.public()}

    @contextmanager
    def provider(self, box):
        """Hold the account network lock. Never keep callbacks or captured mail in its profile."""
        with box.network:
            with self.lock:
                app.require(self.accounts.get(box.id) is box and not self.closed.is_set(), REMOVED, 404)
                profile = box.profile.copy()
                if profile.get("google_auth") == "android":
                    profile["_google_token"] = self.google_token
            try:
                yield profile
            finally:
                profile.pop("_google_token", None)
                profile.pop("_reader_sources", None)
                with self.lock:
                    if self.accounts.get(box.id) is box and not self.closed.is_set():
                        rotated = profile.get("refresh_token") != box.profile.get("refresh_token")
                        box.profile = profile
                        if rotated:
                            self.persist(box)

    def request(self, method, data, *, arrivals=None, expected=None, allowed=None):
        key = app.text(data, "accountId", 128)
        with self.lock:
            box = self.accounts.get(key)
            app.require(box and not self.closed.is_set(), REMOVED, 404)
            if expected is not None:
                app.require(box is expected and box.remembered, REMOVED, 404)
            if method == "disconnect":
                if box.remembered:
                    try:
                        self.vault.remove(key)
                    except (OSError, VaultError):
                        raise app.RequestError("无法清除本机记录，账号仍保留。请检查目录权限。") from None
                del self.accounts[key]
                return {}
            if method == "cached":
                return box.snapshot(all_folders=True)
            if method == "patch":
                box.patch(data)
                self.persist(box)
                return {}
        app.require(method in ("inbox", "send", "moveMessage"))
        folder = data.get("folder", "inbox") if method == "inbox" else "inbox"
        app.require(folder in app.REMOTE_FOLDERS)
        move_mid = move_action = move_source = move_raw_id = None
        if method == "moveMessage":
            move_mid = app.text(data, "id", 2048)
            move_action = app.text(data, "action", 32)
            app.require(move_action in providers.MESSAGE_ACTIONS)
        with box.network:
            with self.lock:
                app.require(self.accounts.get(key) is box and not self.closed.is_set(), REMOVED, 404)
                profile = box.profile.copy()
                if profile.get("google_auth") == "android":
                    profile["_google_token"] = self.google_token
                sources = {}
                if method == "inbox" and self.rich_mail:
                    profile["_reader_sources"] = sources
                more = data.get("more", False)
                if method == "inbox":
                    if folder == "inbox":
                        progress = box.progress
                        cached = list(box.remote.values())
                    else:
                        store = box.folder_store(folder)
                        progress = store.progress
                        cached = [dict(item, id=app.parse_folder_message_id(mid)[1])
                                  for mid, item in store.remote.items()]
                elif method == "moveMessage":
                    found = box.find_remote(move_mid)
                    app.require(found is not None, "这封邮件已不在本机缓存中，请刷新后重试。")
                    move_source, move_raw_id, _ = found
                    if move_action == "not_spam":
                        app.require(move_source == "spam", "只能对垃圾邮件执行此操作。")
                    elif move_action == "mark_spam":
                        app.require(move_source == "inbox", "只能将收件箱邮件移至垃圾邮件。")
                    else:
                        app.require(move_source in ("inbox", "spam"), "暂不支持删除此文件夹中的邮件。")
                    progress = None
                    cached = None
                else:
                    progress = None
                    cached = None
            try:
                if method == "inbox":
                    if allowed is not None:
                        app.require(allowed())
                    incoming = progress.fetch(profile, more, cached, folder=folder)
                elif method == "moveMessage":
                    new_raw_id = providers.move_message(profile, move_raw_id, move_source, move_action)
                else:
                    to, subject, body = app.envelope(data)
                    providers.send_mail(profile, to, subject, body)
            except Exception:
                # A provider may rotate a refresh token before a subsequent API call fails.
                with self.lock:
                    if (self.accounts.get(key) is box and not self.closed.is_set()
                            and profile.get("refresh_token") != box.profile.get("refresh_token")):
                        box.profile = profile
                        self.persist(box)
                raise
            finally:
                profile.pop("_google_token", None)
                profile.pop("_reader_sources", None)
            with self.lock:
                if self.accounts.get(key) is not box or self.closed.is_set():
                    if method == "send":
                        return {"warning": "邮件已发送，账号已断开。"}
                    raise app.RequestError(REMOVED, 404)
                box.profile = profile
                if method == "inbox":
                    ids = []
                    result = box.merge(incoming, more, sources, ids if folder == "inbox" else None, folder=folder)
                elif method == "moveMessage":
                    target_folder = {"not_spam": "inbox", "mark_spam": "spam", "trash": None}[move_action]
                    if move_source == "inbox":
                        old_msg = box.remote.pop(move_mid, None)
                        old_flags = box.changes.pop(move_mid, {})
                    else:
                        src_store = box.folder_store(move_source)
                        old_msg = src_store.remote.pop(move_mid, None)
                        old_flags = src_store.changes.pop(move_mid, {})
                    reader_source = box.reader_sources.pop(move_mid, None)
                    box.reader_sizes.pop(move_mid, None)
                    moved_msg = None
                    if target_folder and new_raw_id and old_msg is not None:
                        new_mid = app.folder_message_id(target_folder, new_raw_id)
                        moved_msg = dict(old_msg, **old_flags, id=new_mid, folder=target_folder)
                        if target_folder == "inbox":
                            box.remote[new_mid] = moved_msg
                            box.changes.pop(new_mid, None)
                        else:
                            dst_store = box.folder_store(target_folder)
                            dst_store.remote[new_mid] = moved_msg
                            dst_store.changes.pop(new_mid, None)
                        if reader_source is not None:
                            box.cache_reader(new_mid, reader_source)
                    result = {
                        "removed": move_mid,
                        "action": move_action,
                        "sourceFolder": move_source,
                        "targetFolder": target_folder,
                        "message": moved_msg,
                        "refreshTarget": bool(target_folder and moved_msg is None),
                    }
                else:
                    message = {"id": "sent-" + secrets.token_urlsafe(16), "accountId": key, "folder": "sent",
                               "date": now(), "fromName": "我", "fromEmail": profile["email"], "to": to,
                               "subject": subject, "body": body, "unread": False, "starred": False}
                    box.sent = [message, *box.sent[:LOCAL_LIMIT - 1]]
                    result = {"message": message}
                try:
                    self.persist(box)
                except app.RequestError:
                    if method == "send":
                        result["warning"] = "邮件已发送，本机记录保存失败，请勿重复发送。"
                    elif method == "moveMessage":
                        result["warning"] = f"已在服务端处理该邮件，但本机缓存保存失败。请检查磁盘空间和{STORAGE_ACCESS}。"
                    else:
                        status = result.get("warning", "收信成功。")
                        result["warning"] = f"{status}本机记录保存失败。请检查磁盘空间和{STORAGE_ACCESS}。"
                else:
                    if method == "inbox" and folder == "inbox" and arrivals is not None and ids:
                        arrivals.append((box, ids))
                return result
