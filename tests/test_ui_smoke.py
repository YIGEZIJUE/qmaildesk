from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication, QDialog

from qmaildesk.config import AppConfig
from qmaildesk.models import (
    Account,
    DEFAULT_IMAP,
    DEFAULT_SMTP,
    ParsedMessage,
)
from qmaildesk.store import MailStore
from qmaildesk.theme import apply_theme
from qmaildesk.widgets.composer import ComposeWindow
from qmaildesk.widgets.login_dialog import LoginDialog
from qmaildesk.widgets.main_window import MainWindow
from qmaildesk.widgets.portable_dialogs import PortableSetupDialog


class _NoBootWindow(MainWindow):
    def _boot(self) -> None:
        pass


def ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        app.setStyle("Fusion")
        apply_theme(app)
    return app


def account() -> Account:
    return Account(
        email="test@qq.com",
        display_name="轻舟",
        imap=DEFAULT_IMAP,
        smtp=DEFAULT_SMTP,
        signature="轻舟\n祝好。",
    )


def sample_content() -> ParsedMessage:
    return ParsedMessage(
        uid=5,
        subject="原邮件主题",
        from_name="山野计划",
        from_addr="hello@example.com",
        reply_to="hello@example.com",
        reply_to_name="山野计划",
        to_display="轻舟 <me@example.com>",
        to_recipients=[("轻舟", "me@example.com"), ("B", "b@example.com")],
        cc_display="C <c@example.com>",
        cc_recipients=[("C", "c@example.com")],
        date_ts=time.time(),
        html="<p>正文</p>",
        text="正文",
        message_id="<id-5@example.com>",
        references="",
    )


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config = AppConfig.load(Path(self.temp.name) / "config.json")
        self.store = MailStore(Path(self.temp.name) / "mail.db")

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        self.temp.cleanup()

    def test_login_dialog_constructs(self):
        dialog = LoginDialog(self.config)
        self.assertIsNotNone(dialog._email_edit)
        self.assertIsNotNone(dialog._secret_edit)
        self.assertFalse(dialog._advanced_widget.isVisible())
        dialog.reject()
        dialog.deleteLater()
        self.app.processEvents()

    def test_portable_login_uses_vault_notice(self):
        config = AppConfig.load(
            Path(self.temp.name) / "portable-config.json", portable=True
        )
        config.create_portable_vault("portable password")
        dialog = LoginDialog(config)
        self.assertTrue(dialog.portable)
        self.assertTrue(dialog._remember_check.isHidden())
        self.assertIn("保险库", dialog._remember_note.text())
        dialog.reject()
        dialog.deleteLater()
        self.app.processEvents()

    def test_portable_setup_dialog_creates_vault(self):
        config = AppConfig.load(
            Path(self.temp.name) / "portable-setup.json", portable=True
        )
        dialog = PortableSetupDialog(config)
        dialog._password.setText("portable password")
        dialog._confirm.setText("portable password")
        dialog._submit()
        self.assertTrue(config.has_portable_vault())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        dialog.deleteLater()
        self.app.processEvents()

    def test_reply_all_populates_cc(self):
        content = sample_content()
        composer = ComposeWindow(
            account(), original=content, mode="reply", reply_all=True
        )
        self.assertIn("hello@example.com", composer._to_edit.text())
        self.assertIn("b@example.com", composer._cc_edit.text())
        self.assertIn("c@example.com", composer._cc_edit.text())
        self.assertIn("Re:", composer._subject_edit.text())
        self.assertIn("原邮件主题", composer._body.toPlainText())
        composer._sent = True
        composer.close()

    def test_composer_address_validation(self):
        composer = ComposeWindow(account(), mode="new")
        composer.show()
        self.app.processEvents()
        composer._to_edit.setText("bad address")
        composer._on_send()
        self.app.processEvents()
        self.assertTrue(composer._error_host.isVisible())
        composer._sent = True
        composer.close()

    def test_main_window_constructs_and_closes(self):
        window = _NoBootWindow(self.config, self.store)
        self.assertEqual(window._pages.count(), 2)
        self.assertIsNotNone(window.worker)
        window.show()
        self.app.processEvents()
        window._welcome.show_connecting("test@qq.com", "测试")
        self.app.processEvents()
        window.close()
        self.app.processEvents()

    def test_settings_dialog_constructs(self):
        from qmaildesk.widgets.settings_dialog import SettingsDialog

        dialog = SettingsDialog(self.config, account(), self.store)
        self.assertEqual(dialog._tabs.count(), 4)
        dialog.reject()

    def test_settings_result(self):
        from qmaildesk.widgets.settings_dialog import SettingsDialog

        dialog = SettingsDialog(self.config, account(), self.store)
        dialog._display_name.setText("新名字")
        dialog._mark_read.setChecked(False)
        dialog._page_size.setCurrentIndex(2)  # 50
        dialog._save()
        self.assertIsNotNone(dialog.result_account)
        self.assertEqual(dialog.result_account.display_name, "新名字")
        self.assertFalse(dialog.result_preferences["mark_read_on_open"])
        self.assertEqual(dialog.result_preferences["page_size"], 50)


if __name__ == "__main__":
    unittest.main()
