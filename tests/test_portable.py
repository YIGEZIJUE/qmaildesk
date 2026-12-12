from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from qmaildesk import portable_vault
from qmaildesk.config import AppConfig, is_portable_mode
from qmaildesk.models import Account, DEFAULT_IMAP, DEFAULT_SMTP
from qmaildesk.portable_vault import (
    PortableVault,
    VaultAuthError,
    VaultCorruptError,
    VaultLockedError,
)
from qmaildesk.store import MailStore


def account(email: str = "portable@qq.com") -> Account:
    return Account(
        email=email,
        display_name="便携用户",
        imap=DEFAULT_IMAP,
        smtp=DEFAULT_SMTP,
    )


class PortableVaultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "secrets.vault"
        self.password = "correct horse battery"

    def tearDown(self):
        self.temp.cleanup()

    def test_create_roundtrip_and_no_plaintext(self):
        vault = PortableVault.create(self.path, self.password, {"a@qq.com": "SECRET-A"})
        vault.set_secret("b@qq.com", "SECRET-B")
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("SECRET-A", raw)
        self.assertNotIn("b@qq.com", raw)
        vault.lock()
        with self.assertRaises(VaultLockedError):
            vault.get_secret("a@qq.com")
        reopened = PortableVault.open(self.path, self.password)
        self.assertEqual(reopened.get_secret("A@QQ.COM"), "SECRET-A")
        self.assertEqual(reopened.get_secret("b@qq.com"), "SECRET-B")
        self.assertEqual(reopened.count(), 2)

    def test_wrong_password_and_corruption(self):
        PortableVault.create(self.path, self.password, {"a@qq.com": "SECRET"})
        with self.assertRaises(VaultAuthError):
            PortableVault.open(self.path, "wrong password")
        text = self.path.read_text(encoding="utf-8")
        # Flip a ciphertext character while keeping valid base64.
        marker = '"ciphertext": "'
        index = text.index(marker) + len(marker)
        replacement = "A" if text[index] != "A" else "B"
        tampered = text[:index] + replacement + text[index + 1 :]
        self.path.write_text(tampered, encoding="utf-8")
        with self.assertRaises((VaultAuthError, VaultCorruptError)):
            PortableVault.open(self.path, self.password)

    def test_change_password_and_reset(self):
        vault = PortableVault.create(self.path, self.password, {"a@qq.com": "SECRET"})
        vault.change_password("new password 123")
        vault.lock()
        with self.assertRaises(VaultAuthError):
            PortableVault.open(self.path, self.password)
        reopened = PortableVault.open(self.path, "new password 123")
        self.assertEqual(reopened.get_secret("a@qq.com"), "SECRET")
        portable_vault.reset_vault_file(self.path)
        self.assertFalse(self.path.exists())

    def test_rejects_short_password(self):
        with self.assertRaises(ValueError):
            PortableVault.create(self.path, "short")


class PortableConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / "stick"
        self.base.mkdir()
        self.config = AppConfig.load(self.base / "config.json", portable=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_credentials_are_portable_and_not_in_config(self):
        self.config.create_portable_vault("portable password")
        acct = account()
        self.assertTrue(
            self.config.upsert_account(acct, secret="AUTH-CODE", remember=True)
        )
        self.assertEqual(self.config.get_secret(acct.email), "AUTH-CODE")
        config_text = (self.base / "config.json").read_text(encoding="utf-8")
        vault_text = (self.base / "secrets.vault").read_text(encoding="utf-8")
        self.assertNotIn("AUTH-CODE", config_text)
        self.assertNotIn("AUTH-CODE", vault_text)
        self.assertIsNone(self.config._data["accounts"][0].get("secret_blob"))

        # Move the data directory (simulating another computer) and reopen.
        moved = Path(self.temp.name) / "other-stick"
        shutil.copytree(self.base, moved)
        self.config.lock_portable_vault()
        moved_config = AppConfig.load(moved / "config.json", portable=True)
        self.assertFalse(moved_config.vault_unlocked)
        self.assertIsNone(moved_config.get_secret(acct.email))
        self.assertTrue(moved_config.unlock_portable_vault("portable password"))
        self.assertEqual(moved_config.get_secret(acct.email), "AUTH-CODE")

    def test_account_requires_unlocked_vault(self):
        self.config.create_portable_vault("portable password")
        self.config.lock_portable_vault()
        with self.assertRaises(Exception):
            self.config.upsert_account(account(), secret="AUTH", remember=True)

    def test_removing_account_removes_vault_secret(self):
        self.config.create_portable_vault("portable password")
        self.config.upsert_account(account(), secret="AUTH", remember=True)
        self.config.remove_account("portable@qq.com")
        self.assertEqual(self.config.accounts, [])
        self.config.lock_portable_vault()
        self.assertTrue(self.config.unlock_portable_vault("portable password"))
        self.assertFalse(self.config.has_secret("portable@qq.com"))
        self.assertIsNone(self.config.get_secret("portable@qq.com"))

    def test_change_and_reset_vault(self):
        self.config.create_portable_vault("portable password")
        self.config.upsert_account(account(), secret="AUTH", remember=True)
        self.assertTrue(
            self.config.change_portable_password(
                "portable password", "another password"
            )
        )
        self.config.lock_portable_vault()
        self.assertFalse(self.config.unlock_portable_vault("portable password"))
        self.assertTrue(self.config.unlock_portable_vault("another password"))
        self.assertEqual(self.config.get_secret("portable@qq.com"), "AUTH")
        self.config.reset_portable_vault()
        self.assertFalse(self.config.has_portable_vault())
        self.assertFalse(self.config.has_secret("portable@qq.com"))

    def test_portable_mode_marker_detection(self):
        marker_dir = Path(self.temp.name) / "marker"
        marker_dir.mkdir()
        (marker_dir / "portable.flag").write_text("", encoding="utf-8")
        with mock.patch("qmaildesk.config.application_dir", return_value=marker_dir):
            with mock.patch.dict(os.environ, {"QMAILDESK_PORTABLE": ""}):
                self.assertTrue(is_portable_mode())
        plain_dir = Path(self.temp.name) / "plain"
        plain_dir.mkdir()
        with mock.patch("qmaildesk.config.application_dir", return_value=plain_dir):
            with mock.patch("qmaildesk.config._is_removable_drive", return_value=False):
                with mock.patch.dict(os.environ, {"QMAILDESK_PORTABLE": ""}):
                    self.assertFalse(is_portable_mode())


class MemoryStoreTests(unittest.TestCase):
    def test_memory_store(self):
        store = MailStore(":memory:")
        try:
            self.assertTrue(store.is_memory)
            store.cache_headers(
                "a@qq.com",
                "INBOX",
                42,
                [],
            )
            stats = store.cache_stats("a@qq.com")
            self.assertEqual(stats["db_bytes"], 0)
            store.clear_cache()
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
