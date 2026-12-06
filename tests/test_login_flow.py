from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication

from qmaildesk.config import AppConfig
from qmaildesk.theme import apply_theme
from qmaildesk.widgets.login_dialog import LoginDialog
from tests.fake_servers import FakeIMAPServer, FakeSMTPServer


def ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        app.setStyle("Fusion")
        apply_theme(app)
    return app


def wait_for(app: QApplication, predicate, timeout: float = 40.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


class LoginFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.imap = FakeIMAPServer().start()
        self.smtp = FakeSMTPServer(
            username="test@qq.com", password="auth-code"
        ).start()
        self.temp = tempfile.TemporaryDirectory()
        self.config = AppConfig.load(Path(self.temp.name) / "config.json")

    def tearDown(self):
        self.imap.stop()
        self.smtp.stop()
        self.temp.cleanup()

    def _prepare(self, password: str) -> LoginDialog:
        dialog = LoginDialog(self.config)
        dialog._email_edit.setText("test@qq.com")
        dialog._name_edit.setText("登录测试")
        dialog._secret_edit.setText(password)
        dialog._imap_host.setText(self.imap.host)
        dialog._imap_port.setValue(self.imap.port)
        dialog._imap_security.setCurrentIndex(dialog._imap_security.findData("none"))
        dialog._smtp_host.setText(self.smtp.host)
        dialog._smtp_port.setValue(self.smtp.port)
        dialog._smtp_security.setCurrentIndex(dialog._smtp_security.findData("none"))
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_successful_login_test(self):
        dialog = self._prepare("auth-code")
        dialog._on_login()
        self.assertTrue(
            wait_for(
                self.app,
                lambda: dialog.account is not None and not dialog._testing,
            ),
            dialog._error_label.text(),
        )
        self.assertEqual(dialog.account.email, "test@qq.com")
        self.assertEqual(dialog.account.display_name, "登录测试")
        self.assertEqual(dialog.account.imap.port, self.imap.port)
        self.assertEqual(dialog.secret, "auth-code")
        self.assertTrue(self.smtp.auth_attempts)
        self.app.processEvents()
        dialog.deleteLater()
        self.app.processEvents()

    def test_failed_login_stays_open(self):
        dialog = self._prepare("wrong-code")
        dialog._on_login()
        self.assertTrue(
            wait_for(
                self.app,
                lambda: not dialog._testing and bool(dialog._error_label.text()),
            ),
            "login failure was not shown",
        )
        self.assertIsNone(dialog.account)
        self.assertTrue(dialog._error_host.isVisible())
        dialog.reject()
        self.app.processEvents()
        dialog.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
