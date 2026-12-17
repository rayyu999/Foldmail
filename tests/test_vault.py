"""Vault tests use only temporary directories and injected keys, never the system keychain."""
import os
import re
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop.vault import Vault, VaultError

ID_PATTERN = re.compile(r"\A[A-Za-z0-9_-]{22}\Z")
SUFFIX = ".vault"


class FakeKeys:
    """In-memory key source that records whether it was asked to create a key."""

    def __init__(self, key=None, created=b"K" * 32):
        self.key = key
        self.created = created
        self.calls = []

    def __call__(self, create):
        self.calls.append(create)
        if self.key is None:
            if not create:
                raise VaultError("找不到加密密钥。")
            self.key = self.created
        return self.key


class LostKeys:
    def __init__(self):
        self.calls = []

    def __call__(self, create):
        self.calls.append(create)
        if create:
            raise AssertionError("key creation must not be attempted")
        raise VaultError("找不到加密密钥。")


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dir = self.root / "vault"

    def path_for(self, record_id):
        return self.dir / (record_id + SUFFIX)

    def test_empty_or_missing_directory_does_not_read_keys(self):
        keys = FakeKeys()
        self.assertEqual(Vault(self.dir, key_source=keys).load_all(), ([], 0))
        self.assertEqual(keys.calls, [])
        self.assertFalse(self.dir.exists())

        self.dir.mkdir(mode=0o700)
        self.assertEqual(Vault(str(self.dir), key_source=keys).load_all(), ([], 0))
        self.assertEqual(keys.calls, [])

    def test_unrelated_files_are_ignored_and_do_not_block_first_key(self):
        self.dir.mkdir(mode=0o700)
        note = self.dir / "settings.env"
        note.write_text("not a vault record", encoding="utf-8")
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        self.assertEqual(vault.load_all(), ([], 0))
        self.assertEqual(keys.calls, [])

        saved = vault.save({"value": "kept"})
        self.assertEqual(keys.calls, [True])
        self.assertEqual(vault.load_all(), ([saved], 0))
        self.assertEqual(note.read_text(encoding="utf-8"), "not a vault record")

    def test_round_trip_opaque_fields_id_and_file_security(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        record = {
            "provider": "qq",
            "email": "member@example.org",
            "password": "plain-secret-password",
            "messages": [{"id": "m1", "body": "机密正文", "flags": [True, None, 3, 2.5]}],
        }
        saved = vault.save(record)

        self.assertNotIn("id", record)
        self.assertEqual(set(saved), set(record) | {"id"})
        self.assertRegex(saved["id"], ID_PATTERN)
        self.assertEqual({key: saved[key] for key in record}, record)
        self.assertEqual(keys.calls, [True])
        self.assertEqual(vault.load_all(), ([saved], 0))
        self.assertEqual(keys.calls, [True])

        restart_keys = FakeKeys(key=keys.key)
        restarted = Vault(self.dir, key_source=restart_keys)
        self.assertEqual(restarted.load_all(), ([saved], 0))
        self.assertEqual(restarted.load_all(), ([saved], 0))
        self.assertEqual(restart_keys.calls, [False])

        files = list(self.dir.iterdir())
        self.assertEqual([path.name for path in files], [saved["id"] + SUFFIX])
        path = files[0]
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        raw = path.read_bytes()
        for secret in ("plain-secret-password", "member@example.org", "机密正文"):
            self.assertNotIn(secret.encode("utf-8"), raw)

    def test_same_id_updates_one_file_and_uses_fresh_nonce(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        first = vault.save({"stage": "one"})
        path = self.path_for(first["id"])
        blob_one = path.read_bytes()

        second = vault.save({"id": first["id"], "stage": "two"})
        self.assertEqual(second, {"id": first["id"], "stage": "two"})
        blob_two = path.read_bytes()
        self.assertEqual(len(list(self.dir.iterdir())), 1)
        self.assertNotEqual(blob_one, blob_two)

        third = vault.save({"id": first["id"], "stage": "two"})
        self.assertEqual(third, second)
        blob_three = path.read_bytes()
        self.assertNotEqual(blob_two, blob_three)
        self.assertEqual(keys.calls, [True])
        self.assertEqual(vault.load_all(), ([second], 0))

        other = vault.save({"stage": "other"})
        self.assertNotEqual(other["id"], first["id"])
        self.assertEqual(keys.calls, [True])

    def test_invalid_records_ids_and_data_are_rejected_before_storage(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        for bad in (None, [], "record", 3):
            with self.assertRaises(VaultError) as caught:
                vault.save(bad)
            self.assertEqual(str(caught.exception), "记录格式无效。")

        bad_ids = (
            "../escape", "short", "A" * 21, "A" * 23, "A" * 21 + "/",
            "A" * 20 + "\n1", "A" * 21 + ".", "", None, 7, "é" * 22,
        )
        for bad_id in bad_ids:
            with self.assertRaises(VaultError) as caught:
                vault.save({"id": bad_id, "value": 1})
            self.assertEqual(str(caught.exception), "记录编号无效。")

        circular = {}
        circular["self"] = circular
        bad_data = (
            {"value": object()}, {"value": {1, 2}}, {"value": b"bytes"},
            {"value": float("nan")}, {"value": float("inf")}, circular,
        )
        for bad in bad_data:
            with self.assertRaises(VaultError) as caught:
                vault.save(bad)
            self.assertEqual(str(caught.exception), "记录包含无法保存的数据。")

        self.assertEqual(keys.calls, [])
        self.assertFalse(self.dir.exists())

    def test_invalid_key_is_not_cached_or_used(self):
        keys = FakeKeys(key=b"x" * 31)
        vault = Vault(self.dir, key_source=keys)
        with self.assertRaises(VaultError) as caught:
            vault.save({"value": "first"})
        self.assertEqual(str(caught.exception), "加密密钥无效。")
        self.assertEqual(keys.calls, [True])
        self.assertEqual(list(self.dir.iterdir()), [])

        keys.key = b"K" * 32
        saved = vault.save({"value": "second"})
        self.assertEqual(keys.calls, [True, True])
        self.assertEqual(vault.load_all(), ([saved], 0))
        self.assertEqual(keys.calls, [True, True])

    def test_key_source_denial_is_fixed_and_never_falls_back(self):
        keys = FakeKeys()
        saved = Vault(self.dir, key_source=keys).save({"value": "original"})
        path = self.path_for(saved["id"])
        original = path.read_bytes()
        calls = []

        def denied(create):
            calls.append(create)
            raise PermissionError("sensitive keychain detail")

        fresh = Vault(self.dir, key_source=denied)
        actions = (
            fresh.load_all,
            lambda: fresh.save({"value": "new"}),
            lambda: fresh.save({"id": saved["id"], "value": "changed"}),
        )
        for action in actions:
            with self.assertRaises(VaultError) as caught:
                action()
            self.assertEqual(str(caught.exception), "无法访问系统钥匙串。")
            self.assertNotIn("sensitive", str(caught.exception))
        self.assertEqual(calls, [False, False, False])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.dir.iterdir()), [path])

        empty = self.root / "empty"
        create_calls = []

        def denied_create(create):
            create_calls.append(create)
            raise OSError("locked keychain detail")

        with self.assertRaises(VaultError) as caught:
            Vault(empty, key_source=denied_create).save({"value": 1})
        self.assertEqual(str(caught.exception), "无法访问系统钥匙串。")
        self.assertEqual(create_calls, [True])
        self.assertEqual(list(empty.iterdir()), [])

    def test_missing_key_never_creates_a_replacement_or_overwrites(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        saved = vault.save({"email": "a@example.org", "secret": "original"})
        path = self.path_for(saved["id"])
        original = path.read_bytes()

        lost = LostKeys()
        restarted = Vault(self.dir, key_source=lost)
        with self.assertRaises(VaultError) as caught:
            restarted.load_all()
        self.assertEqual(str(caught.exception), "找不到加密密钥。")
        self.assertEqual(lost.calls, [False])

        for record in ({"value": "new-account"}, {"id": saved["id"], "secret": "changed"}):
            with self.assertRaises(VaultError) as caught:
                restarted.save(record)
            self.assertEqual(str(caught.exception), "找不到加密密钥。")
        self.assertEqual(lost.calls, [False, False, False])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.dir.iterdir()), [path])

    def test_existing_unreadable_data_prevents_key_creation(self):
        self.dir.mkdir(mode=0o700)
        path = self.dir / ("A" * 22 + SUFFIX)
        path.write_bytes(b"not decryptable")
        lost = LostKeys()
        vault = Vault(self.dir, key_source=lost)
        with self.assertRaises(VaultError) as caught:
            vault.load_all()
        self.assertEqual(str(caught.exception), "找不到加密密钥。")
        with self.assertRaises(VaultError):
            vault.save({"value": "new"})
        self.assertEqual(lost.calls, [False, False])
        self.assertEqual(path.read_bytes(), b"not decryptable")

    def test_wrong_key_cannot_read_or_replace_saved_record(self):
        keys = FakeKeys()
        saved = Vault(self.dir, key_source=keys).save({"value": "original"})
        path = self.path_for(saved["id"])
        original = path.read_bytes()

        wrong = Vault(self.dir, key_source=FakeKeys(key=b"W" * 32))
        self.assertEqual(wrong.load_all(), ([], 1))
        with self.assertRaises(VaultError) as caught:
            wrong.save({"id": saved["id"], "value": "replacement"})
        self.assertEqual(str(caught.exception), "已保存的记录无法解密。")
        self.assertEqual(path.read_bytes(), original)

    def test_tampering_one_file_is_isolated_and_detectable(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        good = vault.save({"name": "good", "body": "keep"})
        target = vault.save({"name": "target", "body": "tamper"})
        path = self.path_for(target["id"])
        original = path.read_bytes()

        for offset in (0, len(original) // 2, len(original) - 1):
            data = bytearray(original)
            data[offset] ^= 0x01
            path.write_bytes(bytes(data))
            self.assertEqual(vault.load_all(), ([good], 1))

        for broken in (b"", original[:3], original[:-1], b"not the vault format" * 4):
            path.write_bytes(broken)
            self.assertEqual(vault.load_all(), ([good], 1))

        path.write_bytes(original)
        records, failed = vault.load_all()
        self.assertEqual(failed, 0)
        self.assertCountEqual(records, [good, target])

    def test_swapped_or_renamed_files_fail_filename_binding(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        first = vault.save({"name": "first"})
        second = vault.save({"name": "second"})
        path_first = self.path_for(first["id"])
        path_second = self.path_for(second["id"])
        blob_first = path_first.read_bytes()
        blob_second = path_second.read_bytes()

        path_second.write_bytes(blob_first)
        self.assertEqual(vault.load_all(), ([first], 1))

        path_first.write_bytes(blob_second)
        path_second.write_bytes(blob_first)
        self.assertEqual(vault.load_all(), ([], 2))

        with self.assertRaises(VaultError) as caught:
            vault.save({"id": first["id"], "name": "overwrite"})
        self.assertEqual(str(caught.exception), "已保存的记录无法解密。")
        self.assertEqual(path_first.read_bytes(), blob_second)

        renamed = path_second.with_name("Z" * 22 + path_second.suffix)
        path_second.rename(renamed)
        self.assertEqual(vault.load_all(), ([], 2))

    def test_unreadable_record_is_not_overwritten_and_can_be_removed(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        saved = vault.save({"stage": "original"})
        path = self.path_for(saved["id"])
        broken = bytearray(path.read_bytes())
        broken[-1] ^= 0x80
        path.write_bytes(bytes(broken))

        with self.assertRaises(VaultError) as caught:
            vault.save({"id": saved["id"], "stage": "replacement"})
        self.assertEqual(str(caught.exception), "已保存的记录无法解密。")
        self.assertEqual(path.read_bytes(), bytes(broken))

        other = vault.save({"stage": "other"})
        self.assertEqual(vault.load_all(), ([other], 1))
        vault.remove(saved["id"])
        self.assertFalse(path.exists())
        self.assertEqual(vault.load_all(), ([other], 0))

        recreated = vault.save({"id": saved["id"], "stage": "recreated"})
        self.assertEqual(recreated, {"id": saved["id"], "stage": "recreated"})
        records, failed = vault.load_all()
        self.assertEqual(failed, 0)
        self.assertCountEqual(records, [other, recreated])
        self.assertEqual(keys.calls, [True])

    def test_record_ids_cannot_escape_the_vault_directory(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        outside = self.root / "outside.txt"
        outside.write_text("untouched", encoding="utf-8")
        bad_ids = (
            "../outside", "../outside.txt", "..", ".", "", "a/b", "a\\b",
            "/tmp/outside", "A" * 21 + "/", "A" * 21 + "\0", "A" * 21 + ".",
        )
        for bad_id in bad_ids:
            with self.assertRaises(VaultError) as caught:
                vault.remove(bad_id)
            self.assertEqual(str(caught.exception), "记录编号无效。")
            with self.assertRaises(VaultError) as caught:
                vault.save({"id": bad_id, "value": 1})
            self.assertEqual(str(caught.exception), "记录编号无效。")

        self.assertEqual(outside.read_text(encoding="utf-8"), "untouched")
        self.assertEqual(keys.calls, [])
        self.assertFalse(self.dir.exists())
        self.assertEqual([path.name for path in self.root.iterdir()], ["outside.txt"])

    def test_symlinks_are_not_followed(self):
        self.dir.mkdir(mode=0o700)
        keys = FakeKeys(key=b"K" * 32)
        vault = Vault(self.dir, key_source=keys)
        outside = self.root / "outside.txt"
        outside.write_text("sentinel", encoding="utf-8")
        record_id = "A" * 22
        link = self.path_for(record_id)
        link.symlink_to(outside)

        self.assertEqual(vault.load_all(), ([], 1))
        self.assertEqual(keys.calls, [False])
        with self.assertRaises(VaultError):
            vault.save({"id": record_id, "value": "overwrite"})
        with self.assertRaises(VaultError):
            vault.remove(record_id)
        self.assertTrue(link.is_symlink())
        self.assertEqual(outside.read_text(encoding="utf-8"), "sentinel")
        self.assertEqual(keys.calls, [False])

        real = self.root / "real"
        real.mkdir(mode=0o700)
        linked = self.root / "linked"
        linked.symlink_to(real, target_is_directory=True)
        with self.assertRaises(VaultError):
            Vault(linked, key_source=FakeKeys()).load_all()
        with self.assertRaises(VaultError):
            Vault(linked, key_source=FakeKeys()).save({"value": 1})
        self.assertEqual(list(real.iterdir()), [])

    def test_remove_handles_one_record_is_idempotent_and_needs_no_key(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        first = vault.save({"name": "first"})
        second = vault.save({"name": "second"})

        lost = LostKeys()
        restarted = Vault(self.dir, key_source=lost)
        restarted.remove(first["id"])
        restarted.remove(first["id"])
        restarted.remove("B" * 22)
        self.assertEqual(lost.calls, [])
        self.assertEqual(vault.load_all(), ([second], 0))

        restarted.remove(second["id"])
        self.assertEqual(list(self.dir.iterdir()), [])
        fresh_keys = FakeKeys()
        self.assertEqual(Vault(self.dir, key_source=fresh_keys).load_all(), ([], 0))
        self.assertEqual(fresh_keys.calls, [])

        Vault(self.root / "missing", key_source=LostKeys()).remove("C" * 22)
        self.assertFalse((self.root / "missing").exists())

    def test_directory_and_file_permissions_are_tightened(self):
        self.dir.mkdir()
        os.chmod(self.dir, 0o755)
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        saved = vault.save({"value": "one"})
        path = self.path_for(saved["id"])
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

        os.chmod(path, 0o644)
        vault.save({"id": saved["id"], "value": "two"})
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_failed_atomic_replace_preserves_record_and_cleans_temp_file(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        saved = vault.save({"value": "original"})
        path = self.path_for(saved["id"])
        original = path.read_bytes()

        with patch("desktop.vault.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(VaultError) as caught:
                vault.save({"id": saved["id"], "value": "changed"})
            self.assertEqual(str(caught.exception), "无法保存记录。")
            with self.assertRaises(VaultError) as caught:
                vault.save({"value": "new-record"})
            self.assertEqual(str(caught.exception), "无法保存记录。")

        self.assertEqual([entry.name for entry in self.dir.iterdir()], [path.name])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(vault.load_all(), ([saved], 0))
        updated = vault.save({"id": saved["id"], "value": "changed"})
        self.assertEqual(vault.load_all(), ([updated], 0))
        self.assertEqual(keys.calls, [True])

    def test_concurrent_access_uses_one_key_and_writes_whole_records(self):
        keys = FakeKeys()
        vault = Vault(self.dir, key_source=keys)
        workers = 8
        barrier = threading.Barrier(workers)
        guard = threading.Lock()
        saved = []
        failures = []

        def work(index):
            try:
                barrier.wait(timeout=10)
                for turn in range(3):
                    record = vault.save({"worker": index, "turn": turn})
                    with guard:
                        saved.append(record)
                    if turn == 1:
                        _, failed = vault.load_all()
                        if failed:
                            with guard:
                                failures.append(AssertionError(f"load failed: {failed}"))
            except Exception as exc:
                with guard:
                    failures.append(exc)

        threads = [threading.Thread(target=work, args=(index,)) for index in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(failures, [])
        self.assertEqual(len(saved), workers * 3)
        self.assertEqual(len({record["id"] for record in saved}), workers * 3)

        records, failed = vault.load_all()
        self.assertEqual(failed, 0)
        self.assertCountEqual(records, saved)
        self.assertEqual(keys.calls, [True])
        self.assertTrue(all(path.name.endswith(SUFFIX) for path in self.dir.iterdir()))


if __name__ == "__main__":
    unittest.main()
