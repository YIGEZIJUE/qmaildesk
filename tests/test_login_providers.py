from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication

from qmaildesk import credentials
from qmaildesk.config import AppConfig
from qmaildesk.models import AUTH_OAUTH2, AUTH_PASSWORD, Account, ServerSettings
from qmaildesk.theme import apply_theme
from qmaildesk.widgets.login_dialog import LoginDialog


def ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        app.setStyle("Fusion")
        apply_theme(app)
    return app


class LoginProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config = AppConfig.load(Path(self.temp.name) / "config.json")
        self.dialog = LoginDialog(self.config)
        self.dialog.show()
        self.app.processEvents()

    def tearDown(self):
        self.dialog.reject()
        self.app.processEvents()
        self.dialog.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def _type(self, address: str) -> None:
        self.dialog._email_edit.setText(address)
        self.dialog._on_email_edited()
        self.app.processEvents()

    def _validated(self, secret: str = "auth-code") -> Account:
        self.dialog._secret_edit.setText(secret)
        return self.dialog._validate()

    def test_qq_detection_prefills_servers(self):
        self._type("123456@qq.com")
        self.assertEqual(self.dialog._provider.id, "qq")
        self.assertEqual(self.dialog._imap_host.text(), "imap.qq.com")
        self.assertEqual(self.dialog._smtp_host.text(), "smtp.qq.com")
        self.assertIn("QQ", self.dialog._provider_badge.text())
        self.assertFalse(self.dialog._auth_combo.isVisible())
        account = self._validated()
        self.assertEqual(account.provider, "qq")
        self.assertEqual(account.auth_method, AUTH_PASSWORD)
        self.assertTrue(account.send_copy)
        # Non-Windows has no DPAPI, so the dialog correctly disables
        # "remember this credential".
        self.assertEqual(account.remember_secret, credentials.available())

    def test_gmail_offers_both_login_methods(self):
        self._type("user@gmail.com")
        self.assertEqual(self.dialog._provider.id, "gmail")
        self.assertEqual(self.dialog._imap_host.text(), "imap.gmail.com")
        self.assertEqual(self.dialog._smtp_host.text(), "smtp.gmail.com")
        self.assertTrue(self.dialog._auth_combo.isVisible())
        self.assertEqual(self.dialog._auth_combo.count(), 2)
        index = self.dialog._auth_combo.findData(AUTH_OAUTH2)
        self.dialog._auth_combo.setCurrentIndex(index)
        self.app.processEvents()
        self.assertTrue(self.dialog._oauth_box.isVisibleTo(self.dialog))
        self.assertFalse(self.dialog._password_box.isVisible())
        self.assertEqual(self.dialog._login_btn.text(), "浏览器登录并连接")
        self.assertFalse(self._validated().send_copy)

    def test_outlook_is_oauth_only(self):
        self._type("user@outlook.com")
        self.assertEqual(self.dialog._provider.id, "outlook")
        self.assertEqual(self.dialog._current_auth_method(), AUTH_OAUTH2)
        self.assertFalse(self.dialog._auth_combo.isVisible())
        self.assertTrue(self.dialog._password_box.isHidden())
        self.assertEqual(self.dialog._smtp_port.value(), 587)
        self.assertEqual(self.dialog._smtp_security.currentData(), "starttls")

    def test_unknown_domain_guess_and_advanced(self):
        self._type("user@company.example")
        self.assertEqual(self.dialog._provider.id, "custom")
        self.assertEqual(self.dialog._imap_host.text(), "imap.company.example")
        self.assertTrue(self.dialog._advanced_widget.isVisible())
        self.assertTrue(self.dialog._discover_btn.isVisible())

    def test_advanced_collapses_when_domain_becomes_known(self):
        # While typing, an intermediate address such as "user@qq.c" looks like
        # an unknown provider and opens the server fields; finishing the
        # address as "@qq.com" must close them again.
        self.dialog._email_edit.setText("2394690461@qq.c")
        self.dialog._on_email_edited()
        self.app.processEvents()
        self.assertTrue(self.dialog._advanced_widget.isVisible())
        self.dialog._email_edit.setText("2394690461@qq.com")
        self.dialog._on_email_edited()
        self.app.processEvents()
        self.assertFalse(self.dialog._advanced_widget.isVisible())
        self.assertEqual(self.dialog._provider.id, "qq")

    def test_manually_opened_advanced_stays_open(self):
        self.dialog._email_edit.setText("user@qq.com")
        self.dialog._on_email_edited()
        self.app.processEvents()
        self.dialog._toggle_advanced()
        self.assertTrue(self.dialog._advanced_widget.isVisible())
        self.dialog._email_edit.setText("user@other.example")
        self.dialog._on_email_edited()
        self.app.processEvents()
        self.dialog._email_edit.setText("user@qq.com")
        self.dialog._on_email_edited()
        self.app.processEvents()
        self.assertTrue(self.dialog._advanced_widget.isVisible())

    def test_provider_override_for_custom_domain(self):
        self._type("ceo@company.example")
        index = self.dialog._service_combo.findData("google_workspace")
        self.assertGreaterEqual(index, 0)
        self.dialog._service_combo.setCurrentIndex(index)
        self.app.processEvents()
        self.assertEqual(self.dialog._provider.id, "google_workspace")
        self.assertEqual(self.dialog._imap_host.text(), "imap.gmail.com")

    def test_user_edited_servers_are_kept(self):
        self._type("user@company.example")
        self.dialog._imap_host.setText("mail.company.example")
        self.dialog._mark_servers_touched()
        self.dialog._email_edit.setText("other@company.example")
        self.dialog._on_email_edited()
        self.assertEqual(self.dialog._imap_host.text(), "mail.company.example")

    def test_invalid_address_blocks_validation(self):
        self._type("not-an-address")
        self.dialog._secret_edit.setText("x")
        self.assertIsNone(self.dialog._validate())
        self.assertIn("邮箱地址", self.dialog._error_label.text())

    def test_empty_password_blocks_validation(self):
        self._type("user@qq.com")
        self.dialog._secret_edit.setText("")
        self.assertIsNone(self.dialog._validate())
        self.assertIn("授权码", self.dialog._error_label.text())


class ExistingAccountLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def test_existing_account_prefill(self):
        temp = tempfile.TemporaryDirectory()
        try:
            config = AppConfig.load(Path(temp.name) / "config.json")
            existing = Account(
                email="me@company.example",
                display_name="Me",
                username="me@company.example",
                imap=ServerSettings("imap.company.example", 993, "ssl"),
                smtp=ServerSettings("smtp.company.example", 465, "ssl"),
                provider="custom",
                auth_method=AUTH_PASSWORD,
                send_copy=False,
            )
            dialog = LoginDialog(config, account=existing)
            dialog.show()
            self.app.processEvents()
            try:
                self.assertTrue(dialog._email_edit.isReadOnly())
                self.assertEqual(dialog._email_edit.text(), "me@company.example")
                self.assertEqual(dialog._imap_host.text(), "imap.company.example")
                self.assertEqual(dialog._name_edit.text(), "Me")
                dialog._secret_edit.setText("new-secret")
                account = dialog._validate()
                self.assertFalse(account.send_copy)
                self.assertEqual(account.username, "me@company.example")
            finally:
                dialog.reject()
                dialog.deleteLater()
                self.app.processEvents()
        finally:
            temp.cleanup()


if __name__ == "__main__":
    unittest.main()
