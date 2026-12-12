from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from qmaildesk import credentials
from qmaildesk.config import AppConfig
from qmaildesk.models import Account, DEFAULT_IMAP, DEFAULT_SMTP


class CredentialTests(unittest.TestCase):
    @unittest.skipUnless(credentials.available(), "Windows DPAPI only")
    def test_dpapi_roundtrip(self):
        token = credentials.protect("abcdef123456")
        self.assertIsNotNone(token)
        self.assertTrue(token.startswith("dpapi:"))
        self.assertNotIn("abcdef123456", token)
        self.assertEqual(credentials.unprotect(token), "abcdef123456")

    @unittest.skipUnless(credentials.available(), "Windows DPAPI only")
    def test_bad_token_returns_none(self):
        self.assertIsNone(credentials.unprotect("dpapi:not-base64"))


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "config.json"
        self.config = AppConfig.load(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_accounts_and_active_fallback(self):
        a = Account(email="a@qq.com", display_name="A", imap=DEFAULT_IMAP, smtp=DEFAULT_SMTP)
        b = Account(email="b@qq.com", display_name="B", imap=DEFAULT_IMAP, smtp=DEFAULT_SMTP)
        self.config.upsert_account(a)
        self.config.upsert_account(b)
        self.assertEqual(self.config.active_email, "b@qq.com")
        self.config.set_active("a@qq.com")
        self.assertEqual(self.config.active_email, "a@qq.com")
        self.config.remove_account("a@qq.com")
        self.assertEqual(self.config.active_email, "b@qq.com")
        self.assertEqual(len(self.config.accounts), 1)

    def test_preferences_are_normalised(self):
        self.config.set_preferences(
            {
                "mark_read_on_open": False,
                "page_size": 999,
                "unknown": "ignored",
            }
        )
        prefs = self.config.preferences
        self.assertFalse(prefs["mark_read_on_open"])
        self.assertEqual(prefs["page_size"], 100)
        self.assertNotIn("unknown", prefs)

    def test_automation_preferences_are_clamped(self):
        self.config.set_preferences(
            {"auto_refresh_minutes": -5, "auto_lock_minutes": 999}
        )
        prefs = self.config.preferences
        self.assertEqual(prefs["auto_refresh_minutes"], 0)
        self.assertEqual(prefs["auto_lock_minutes"], 120)

    @unittest.skipUnless(credentials.available(), "Windows DPAPI only")
    def test_secret_never_plaintext_on_disk(self):
        account = Account(
            email="a@qq.com",
            display_name="A",
            imap=DEFAULT_IMAP,
            smtp=DEFAULT_SMTP,
        )
        stored = self.config.upsert_account(
            account, secret="my-secret-auth-code", remember=True
        )
        self.assertTrue(stored)
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("my-secret-auth-code", raw)
        self.assertEqual(self.config.get_secret("a@qq.com"), "my-secret-auth-code")
        data = json.loads(raw)
        self.assertIn("secret_blob", data["accounts"][0])

    @unittest.skipUnless(credentials.available(), "Windows DPAPI only")
    def test_remember_false_clears_secret(self):
        account = Account(email="a@qq.com", imap=DEFAULT_IMAP, smtp=DEFAULT_SMTP)
        self.config.upsert_account(account, secret="secret", remember=True)
        account.remember_secret = False
        stored = self.config.upsert_account(account, secret=None, remember=False)
        self.assertFalse(stored)
        self.assertIsNone(self.config.get_secret("a@qq.com"))

    def test_corrupt_config_is_backed_up(self):
        self.path.write_text("{not valid json", encoding="utf-8")
        config = AppConfig.load(self.path)
        self.assertEqual(config.accounts, [])
        broken = self.path.with_name(self.path.name + ".broken")
        self.assertTrue(broken.exists())

    def test_account_provider_fields_round_trip(self):
        account = Account(
            email="user@gmail.com",
            display_name="G",
            imap=DEFAULT_IMAP,
            smtp=DEFAULT_SMTP,
            provider="gmail",
            auth_method="oauth2",
            oauth_client_id="client-123",
            send_copy=False,
        )
        self.config.upsert_account(account)
        loaded = AppConfig.load(self.path).account_for("user@gmail.com")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.provider, "gmail")
        self.assertEqual(loaded.auth_method, "oauth2")
        self.assertEqual(loaded.oauth_client_id, "client-123")
        self.assertFalse(loaded.send_copy)
        self.assertTrue(loaded.uses_oauth)

    def test_legacy_account_entry_gets_defaults(self):
        legacy = {
            "accounts": [
                {
                    "email": "old@qq.com",
                    "display_name": "Old",
                    "imap": {"host": "imap.qq.com", "port": 993, "security": "ssl"},
                    "smtp": {"host": "smtp.qq.com", "port": 465, "security": "ssl"},
                }
            ],
            "active_account": "old@qq.com",
        }
        self.path.write_text(json.dumps(legacy), encoding="utf-8")
        config = AppConfig.load(self.path)
        account = config.account_for("old@qq.com")
        self.assertEqual(account.auth_method, "password")
        self.assertEqual(account.provider, "")
        self.assertTrue(account.send_copy)

    @unittest.skipUnless(credentials.available(), "Windows DPAPI only")
    def test_update_secret_keeps_active_account(self):
        a = Account(email="a@qq.com", imap=DEFAULT_IMAP, smtp=DEFAULT_SMTP)
        b = Account(email="b@qq.com", imap=DEFAULT_IMAP, smtp=DEFAULT_SMTP)
        self.config.upsert_account(a, secret="one", remember=True)
        self.config.upsert_account(b, secret="two", remember=True)
        self.config.set_active("a@qq.com")
        self.assertTrue(self.config.update_secret("b@qq.com", "rotated"))
        self.assertEqual(self.config.active_email, "a@qq.com")
        self.assertEqual(self.config.get_secret("b@qq.com"), "rotated")
        self.assertFalse(self.config.update_secret("missing@qq.com", "x"))


if __name__ == "__main__":
    unittest.main()
