"""Windows DPAPI vault tests. Use only temporary directories and synthetic data."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop import windows_vault
from desktop.windows_vault import VaultError, WindowsVault

ID_PATTERN = re.compile(r"\A[A-Za-z0-9_-]{22}\Z")
SUFFIX = ".vault"


@unittest.skipUnless(sys.platform == "win32", "Windows DPAPI storage tests")
class WindowsVaultTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dir = self.root / "vault"

    def path_for(self, record_id):
        return self.dir / (record_id + SUFFIX)

    def make_junction(self, link, target):
        result = subprocess.run(
            [os.environ.get("COMSPEC", "cmd.exe"), "/c", "mklink", "/J", str(link), str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            self.skipTest("could not create a directory junction")

        def cleanup():
            try:
                os.rmdir(link)
            except OSError:
                pass

        self.addCleanup(cleanup)

    def test_empty_or_missing_directory_does_not_create_files(self):
        self.assertEqual(WindowsVault(self.dir).load_all(), ([], 0))
        self.assertFalse(self.dir.exists())

        self.dir.mkdir()
        self.assertEqual(WindowsVault(str(self.dir)).load_all(), ([], 0))
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_unrelated_files_are_ignored_and_are_not_touched(self):
        self.dir.mkdir()
        note = self.dir / "settings.env"
        note.write_text("not a vault record", encoding="utf-8")
        vault = WindowsVault(self.dir)
        self.assertEqual(vault.load_all(), ([], 0))

        saved = vault.save({"value": "kept"})
        self.assertEqual(
            sorted(path.name for path in self.dir.iterdir()),
            sorted(["settings.env", saved["id"] + SUFFIX]),
        )
        self.assertEqual(note.read_text(encoding="utf-8"), "not a vault record")
        self.assertEqual(vault.load_all(), ([saved], 0))

    def test_round_trip_opaque_fields_id_and_no_plaintext(self):
        vault = WindowsVault(self.dir)
        record = {
            "provider": "qq",
            "email": "member@example.org",
            "password": "plain-secret-password",
            "messages": [{"id": "m1", "body": "机密正文", "flags": [True, None, 3, 2.5]}],
        }
        saved = vault.save(record)

        self.assertNotIn("id", record)
        self.assertIsNot(saved, record)
        self.assertEqual(set(saved), set(record) | {"id"})
        self.assertRegex(saved["id"], ID_PATTERN)
        self.assertEqual(len(saved["id"]), 22)
        self.assertEqual({key: saved[key] for key in record}, record)
        expected = dict(record, id=saved["id"])

        files = list(self.dir.iterdir())
        self.assertEqual([path.name for path in files], [saved["id"] + SUFFIX])
        raw = files[0].read_bytes()
        for secret in ("plain-secret-password", "member@example.org", "机密正文"):
            self.assertNotIn(secret.encode("utf-8"), raw)

        self.assertEqual(vault.load_all(), ([expected], 0))
        restarted = WindowsVault(str(self.dir))
        self.assertEqual(restarted.load_all(), ([expected], 0))

        saved["messages"][0]["body"] = "changed"
        self.assertEqual(record["messages"][0]["body"], "机密正文")
        self.assertEqual(restarted.load_all(), ([expected], 0))

    def test_same_id_updates_one_file(self):
        vault = WindowsVault(self.dir)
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
        self.assertEqual(len(list(self.dir.iterdir())), 1)
        self.assertEqual(vault.load_all(), ([second], 0))

        other = vault.save({"stage": "other"})
        self.assertNotEqual(other["id"], first["id"])
        self.assertEqual(
            sorted(path.name for path in self.dir.iterdir()),
            sorted([first["id"] + SUFFIX, other["id"] + SUFFIX]),
        )
        records, failed = vault.load_all()
        self.assertEqual(failed, 0)
        self.assertCountEqual(records, [second, other])

    def test_invalid_records_ids_and_data_are_rejected_before_storage(self):
        vault = WindowsVault(self.dir)
        for bad in (None, [], "record", 3):
            with self.assertRaises(VaultError) as caught:
                vault.save(bad)
            self.assertEqual(str(caught.exception), "记录格式无效。")

        bad_ids = (
            "../escape", "..\\escape", "short", "A" * 21, "A" * 23, "A" * 21 + "/",
            "A" * 21 + "\\", "A" * 21 + ":", "A" * 21 + "\0", "A" * 20 + "\n1",
            "A" * 21 + ".", "", None, 7, "é" * 22,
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

        self.assertFalse(self.dir.exists())

    def test_record_ids_cannot_escape_the_vault_directory(self):
        outside = self.root / "outside.txt"
        outside.write_text("untouched", encoding="utf-8")
        bad_ids = (
            "../outside", "../outside.txt", "..\\outside", "..\\outside.txt",
            "..", ".", "", "a/b", "a\\b", "C:\\outside", "A" * 21 + "/",
            "A" * 21 + "\\", "A" * 21 + "\0", "A" * 21 + ".",
        )
        for bad_id in bad_ids:
            with self.assertRaises(VaultError) as caught:
                WindowsVault(self.dir).remove(bad_id)
            self.assertEqual(str(caught.exception), "记录编号无效。")
            with self.assertRaises(VaultError) as caught:
                WindowsVault(self.dir).save({"id": bad_id, "value": 1})
            self.assertEqual(str(caught.exception), "记录编号无效。")

        self.assertEqual(outside.read_text(encoding="utf-8"), "untouched")
        self.assertFalse(self.dir.exists())
        self.assertEqual([path.name for path in self.root.iterdir()], ["outside.txt"])

    def test_tampering_one_file_is_isolated(self):
        vault = WindowsVault(self.dir)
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
        vault = WindowsVault(self.dir)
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

    def test_version_binding_rejects_other_format_version(self):
        vault = WindowsVault(self.dir)
        saved = vault.save({"value": "original"})
        path = self.path_for(saved["id"])
        original = path.read_bytes()

        with patch.object(windows_vault, "_AAD_PREFIX", b"foldmail-windows-vault-v2\0"):
            self.assertEqual(vault.load_all(), ([], 1))
            with self.assertRaises(VaultError) as caught:
                vault.save({"id": saved["id"], "value": "replacement"})
            self.assertEqual(str(caught.exception), "已保存的记录无法解密。")

        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(vault.load_all(), ([saved], 0))

    def test_corrupted_record_is_not_overwritten_and_can_be_removed(self):
        vault = WindowsVault(self.dir)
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

    def test_hard_link_is_rejected_and_outside_file_is_untouched(self):
        self.dir.mkdir()
        outside = self.root / "outside.txt"
        outside.write_text("sentinel", encoding="utf-8")
        rid = "A" * 22
        target = self.path_for(rid)
        try:
            os.link(outside, target)
        except OSError:
            self.skipTest("hard links are not supported on this filesystem")
        vault = WindowsVault(self.dir)

        self.assertEqual(vault.load_all(), ([], 1))
        with self.assertRaises(VaultError):
            vault.save({"id": rid, "value": "overwrite"})
        with self.assertRaises(VaultError):
            vault.remove(rid)
        self.assertEqual(outside.read_text(encoding="utf-8"), "sentinel")
        self.assertEqual(target.read_text(encoding="utf-8"), "sentinel")

        other = vault.save({"value": "new"})
        self.assertEqual(vault.load_all(), ([other], 1))

    def test_symlink_file_is_not_followed(self):
        self.dir.mkdir()
        outside = self.root / "outside.txt"
        outside.write_text("sentinel", encoding="utf-8")
        rid = "B" * 22
        link = self.path_for(rid)
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("creating symbolic links is not permitted")

        def cleanup():
            try:
                os.unlink(link)
            except OSError:
                pass

        self.addCleanup(cleanup)
        vault = WindowsVault(self.dir)
        self.assertEqual(vault.load_all(), ([], 1))
        with self.assertRaises(VaultError):
            vault.save({"id": rid, "value": "overwrite"})
        with self.assertRaises(VaultError):
            vault.remove(rid)
        self.assertTrue(link.is_symlink())
        self.assertEqual(outside.read_text(encoding="utf-8"), "sentinel")

    def test_reparse_directory_is_rejected(self):
        real = self.root / "real"
        real.mkdir()
        linked = self.root / "linked"
        self.make_junction(linked, real)

        with self.assertRaises(VaultError):
            WindowsVault(linked).load_all()
        with self.assertRaises(VaultError):
            WindowsVault(linked).save({"value": 1})
        self.assertEqual(list(real.iterdir()), [])

    def test_remove_is_idempotent_and_does_not_decrypt(self):
        vault = WindowsVault(self.dir)
        first = vault.save({"name": "first"})
        second = vault.save({"name": "second"})

        vault.remove(first["id"])
        vault.remove(first["id"])
        vault.remove("B" * 22)
        self.assertEqual(vault.load_all(), ([second], 0))

        with patch.object(windows_vault, "_unprotect_data", side_effect=AssertionError("must not decrypt")):
            vault.remove(second["id"])
        self.assertEqual(list(self.dir.iterdir()), [])
        self.assertEqual(vault.load_all(), ([], 0))

        missing = self.root / "missing"
        WindowsVault(missing).remove("C" * 22)
        self.assertFalse(missing.exists())

    def test_failed_atomic_replace_preserves_record_and_cleans_temp(self):
        vault = WindowsVault(self.dir)
        saved = vault.save({"value": "original"})
        path = self.path_for(saved["id"])
        original = path.read_bytes()

        with patch("desktop.windows_vault.os.replace", side_effect=OSError("disk full")):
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

    def test_protection_failure_is_sanitized_and_preserves_record(self):
        vault = WindowsVault(self.dir)
        saved = vault.save({"value": "original", "email": "member@example.org"})
        path = self.path_for(saved["id"])
        original = path.read_bytes()

        with patch.object(windows_vault, "_protect_data", side_effect=OSError("sensitive detail")):
            with self.assertRaises(VaultError) as caught:
                vault.save({"id": saved["id"], "value": "changed"})
            self.assertEqual(str(caught.exception), "无法保存记录。")
            self.assertNotIn("sensitive", str(caught.exception))
            with self.assertRaises(VaultError) as caught:
                vault.save({"value": "new-record"})
            self.assertEqual(str(caught.exception), "无法保存记录。")

        self.assertEqual([entry.name for entry in self.dir.iterdir()], [path.name])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(vault.load_all(), ([saved], 0))

    def test_invalid_directory_errors_are_fixed(self):
        self.dir.write_text("not a directory", encoding="utf-8")
        with self.assertRaises(VaultError) as caught:
            WindowsVault(self.dir).load_all()
        self.assertEqual(str(caught.exception), "无法访问存储目录。")
        with self.assertRaises(VaultError) as caught:
            WindowsVault(self.dir).save({"value": 1})
        self.assertEqual(str(caught.exception), "无法创建存储目录。")
        self.assertEqual(self.dir.read_text(encoding="utf-8"), "not a directory")


if __name__ == "__main__":
    unittest.main()
