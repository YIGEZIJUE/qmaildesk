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

from qmaildesk import credentials
from qmaildesk.config import AppConfig
from qmaildesk.models import Account, ServerSettings
from qmaildesk.store import MailStore
from qmaildesk.theme import apply_theme
from qmaildesk.widgets.main_window import MainWindow
from tests.fake_servers import FakeIMAPServer, FakeSMTPServer


def ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        app.setStyle("Fusion")
        apply_theme(app)
    return app


def wait_for(app: QApplication, predicate, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


@unittest.skipUnless(credentials.available(), "requires Windows DPAPI credentials")
class UiFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def test_connect_read_filter_delete(self):
        imap = FakeIMAPServer().start()
        smtp = FakeSMTPServer(username="test@qq.com", password="auth-code").start()
        temp = tempfile.TemporaryDirectory()
        window = None
        try:
            config = AppConfig.load(Path(temp.name) / "config.json")
            config.set_preferences(
                {"confirm_delete": False, "mark_read_on_open": True}
            )
            account = Account(
                email="test@qq.com",
                display_name="UI 测试",
                username="test@qq.com",
                imap=ServerSettings("127.0.0.1", imap.port, "none"),
                smtp=ServerSettings("127.0.0.1", smtp.port, "none"),
            )
            self.assertTrue(
                config.upsert_account(account, secret="auth-code", remember=True)
            )
            store = MailStore(Path(temp.name) / "mail.db")
            window = MainWindow(config, store)
            window.show()
            self.assertTrue(
                wait_for(self.app, lambda: window._message_model.rowCount() > 0),
                "folder page did not load",
            )
            self.assertEqual(window._current_folder.name, "INBOX")
            headers = [
                window._message_model.header_at(i)
                for i in range(window._message_model.rowCount())
            ]
            target = headers[0]
            window._open_message(target)
            self.assertTrue(
                wait_for(
                    self.app,
                    lambda: window.reader.current_content() is not None
                    and window.reader.current_content().uid == target.uid,
                ),
                "message body did not load",
            )
            self.assertEqual(window.reader._stack.currentIndex(), 3)

            window._search.setText("项目")
            self.assertTrue(
                wait_for(
                    self.app,
                    lambda: not window._search_op
                    and window._message_model.visible_count == 1,
                    timeout=10,
                ),
                "server-side search did not return the expected message",
            )
            window._search.clear()
            self.assertTrue(
                wait_for(
                    self.app,
                    lambda: window._message_model.visible_count == 3,
                    timeout=10,
                )
            )

            window._delete_header(target)
            self.assertTrue(
                wait_for(
                    self.app,
                    lambda: window._message_model.row_for_uid(target.uid) == -1,
                ),
                "message was not removed from the list",
            )
            self.assertEqual(window._message_model.rowCount(), 2)
            self.assertGreaterEqual(window.reader._stack.currentIndex(), 0)
            self.assertTrue(any("MOVE" in command for command in imap.commands))

            window._compose_new()
            composer = next(iter(window._composers))
            composer._to_edit.setText("recipient@example.com")
            composer._subject_edit.setText("UI flow send test")
            composer._body.setPlainText("Hello from the UI flow test.")
            composer._on_send()
            self.assertTrue(
                wait_for(
                    self.app,
                    lambda: len(smtp.messages) == 1 and not composer.isVisible(),
                    timeout=15,
                ),
                "composer did not complete sending",
            )
            self.assertIn(b"UI flow send test", smtp.messages[0])
            self.assertTrue(imap.appended)
            self.assertEqual(imap.appended_folder, "Sent Messages")
        finally:
            if window is not None:
                try:
                    window.close()
                except Exception:
                    pass
            self.app.processEvents()
            imap.stop()
            smtp.stop()
            temp.cleanup()


class PortableUiFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def test_portable_lock_and_unlock(self):
        imap = FakeIMAPServer().start()
        smtp = FakeSMTPServer(username="test@qq.com", password="auth-code").start()
        temp = tempfile.TemporaryDirectory()
        window = None
        password = "portable password"
        try:
            config_path = Path(temp.name) / "QMailDeskData" / "config.json"
            config = AppConfig.load(config_path, portable=True)
            config.create_portable_vault(password)
            account = Account(
                email="test@qq.com",
                display_name="便携 UI 测试",
                username="test@qq.com",
                imap=ServerSettings("127.0.0.1", imap.port, "none"),
                smtp=ServerSettings("127.0.0.1", smtp.port, "none"),
            )
            self.assertTrue(
                config.upsert_account(account, secret="auth-code", remember=True)
            )
            self.assertFalse(
                "auth-code" in config_path.read_text(encoding="utf-8")
            )
            self.assertTrue((Path(temp.name) / "QMailDeskData" / "secrets.vault").exists())

            class PortableWindow(MainWindow):
                def _boot(self):
                    self.config.unlock_portable_vault(password)
                    self._portable_locked = False
                    self._on_portable_unlocked()

                def _prompt_unlock_portable(self):
                    # Keep the automated flow free of modal dialogs.
                    return

            window = PortableWindow(config, MailStore(":memory:"))
            window.show()
            self.assertTrue(
                wait_for(self.app, lambda: window._message_model.rowCount() > 0),
                "portable main window did not connect",
            )
            self.assertFalse(window._portable_locked)
            self.assertTrue(window._lock_btn.isVisible())

            window._lock_client()
            self.assertTrue(window._portable_locked)
            self.assertFalse(config.vault_unlocked)
            self.assertEqual(window._message_model.rowCount(), 0)
            self.assertIs(window._pages.currentWidget(), window._welcome)
            self.assertTrue(window._welcome._locked_mode)
            self.assertIn("锁定", window.windowTitle())

            self.assertTrue(config.unlock_portable_vault(password))
            window._portable_locked = False
            window._on_portable_unlocked()
            self.assertTrue(
                wait_for(self.app, lambda: window._message_model.rowCount() > 0),
                "portable main window did not reconnect after unlock",
            )
            self.assertIs(window._pages.currentWidget(), window._workspace)
        finally:
            if window is not None:
                try:
                    window.close()
                except Exception:
                    pass
            self.app.processEvents()
            imap.stop()
            smtp.stop()
            temp.cleanup()


if __name__ == "__main__":
    unittest.main()
