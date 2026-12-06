from __future__ import annotations

import os
import tempfile
import time
import unittest
from email import policy
from email.message import EmailMessage
from email.utils import formatdate
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from qmaildesk.config import AppConfig
from qmaildesk.models import Account, Attachment, ParsedMessage, ServerSettings
from qmaildesk.store import MailStore
from qmaildesk.theme import apply_theme
from qmaildesk.widgets.main_window import MainWindow
from qmaildesk.widgets.reader import ReaderPane
from tests.fake_servers import FakeIMAPServer, FakeSMTPServer, _header_blob


def ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        app.setStyle("Fusion")
        apply_theme(app)
    return app


def wait_for(app: QApplication, predicate, timeout: float = 12.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


def append_big_message(server: FakeIMAPServer, uid: int = 501) -> None:
    message = EmailMessage(policy=policy.default)
    message["Subject"] = "界面大邮件"
    message["From"] = "Big Sender <big@example.com>"
    message["To"] = "Receiver <me@example.com>"
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = f"<big-{uid}@example.com>"
    message.set_content("big body text")
    message.add_alternative(
        "<html><body><p>big body html</p></body></html>", subtype="html"
    )
    message.add_attachment(
        os.urandom(3 * 1024 * 1024),
        maintype="application",
        subtype="octet-stream",
        filename="big.bin",
    )
    raw = message.as_bytes()
    server.messages.append(
        {
            "uid": uid,
            "raw": raw,
            "header": _header_blob(raw),
            "flags": set(),
            "mailbox": "INBOX",
        }
    )


class DirectConnectWindow(MainWindow):
    """Skip credential storage so the test also runs on non-Windows hosts."""

    def _boot(self) -> None:
        account = self.config.active_account
        if account is not None:
            self._begin_connect(account, "auth-code")


class UiRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.imap = FakeIMAPServer().start()
        self.smtp = FakeSMTPServer(username="test@qq.com", password="auth-code").start()
        self.temp = tempfile.TemporaryDirectory()
        self.config = AppConfig.load(Path(self.temp.name) / "config.json")
        self.account = Account(
            email="test@qq.com",
            display_name="回归测试",
            username="test@qq.com",
            imap=ServerSettings("127.0.0.1", self.imap.port, "none"),
            smtp=ServerSettings("127.0.0.1", self.smtp.port, "none"),
            provider="qq",
        )
        self.config.upsert_account(self.account)
        self.store = MailStore(Path(self.temp.name) / "mail.db")
        self.window = DirectConnectWindow(self.config, self.store)
        self.window.show()
        self.assertTrue(
            wait_for(self.app, lambda: self.window._message_model.rowCount() > 0),
            "initial page did not load",
        )

    def tearDown(self):
        try:
            self.window.close()
        except Exception:
            pass
        self.app.processEvents()
        self.imap.stop()
        self.smtp.stop()
        self.temp.cleanup()

    def _unread_count(self, name: str = "INBOX") -> int:
        folder_list = self.window._folder_list
        for row in range(folder_list.count()):
            item = folder_list.item(row)
            folder = item.data(Qt.ItemDataRole.UserRole)
            if folder is not None and folder.name == name:
                return int(item.data(Qt.ItemDataRole.UserRole + 1) or 0)
        return -1

    def test_empty_folder_shows_empty_page(self):
        drafts = next(folder for folder in self.window._folders if folder.name == "Drafts")
        self.window._select_folder(drafts)
        self.assertTrue(wait_for(self.app, lambda: not self.window._page_loading))
        self.app.processEvents()
        # The loading spinner must not be left running for an empty mailbox.
        self.assertIs(self.window._list_stack.currentWidget(), self.window._list_empty)
        self.assertEqual(self.window._list_stack.currentIndex(), 2)

    def test_search_without_match_shows_empty_page(self):
        self.window._search.setText("一定不存在的关键字")
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._message_model.visible_count == 0
                and not self.window._page_loading,
            )
        )
        self.app.processEvents()
        self.assertIs(self.window._list_stack.currentWidget(), self.window._list_empty)

    def test_refresh_keeps_no_match_page(self):
        self.window._search.setText("一定不存在的关键字")
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._message_model.visible_count == 0
                and self.window._list_stack.currentIndex() == 2,
            )
        )
        self.window._refresh_current_folder()
        self.assertTrue(wait_for(self.app, lambda: not self.window._page_loading))
        self.app.processEvents()
        self.assertIs(self.window._list_stack.currentWidget(), self.window._list_empty)

    def test_reader_read_toggle_updates_badge(self):
        self.window.config.set_preferences({"mark_read_on_open": False})
        self.window._prefs = self.window.config.preferences
        header = next(
            self.window._message_model.header_at(index)
            for index in range(self.window._message_model.rowCount())
            if self.window._message_model.header_at(index).is_unread
        )
        self.window._open_message(header)
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._current_content is not None
                and self.window._current_content.uid == header.uid,
            )
        )
        before = self._unread_count()
        self.window._set_read_state(True)
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._message_model.header_for_uid(header.uid).is_unread
                is False,
            )
        )
        self.assertEqual(self._unread_count(), before - 1)
        self.window._set_read_state(False)
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._message_model.header_for_uid(header.uid).is_unread
                is True,
            )
        )
        self.assertEqual(self._unread_count(), before)

    def test_refresh_keeps_open_message(self):
        header = self.window._message_model.header_at(0)
        self.window._open_message(header)
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._current_content is not None
                and self.window._current_content.uid == header.uid,
            )
        )
        self.window._refresh_current_folder()
        self.assertTrue(
            wait_for(
                self.app,
                lambda: not self.window._page_loading
                and self.window._current_content is not None
                and self.window._current_content.uid == header.uid,
            ),
            "refresh did not restore the open message",
        )
        self.assertEqual(self.window._selected_uid, header.uid)
        self.assertEqual(self.window._list_stack.currentIndex(), 0)

    def test_large_message_opens_partial_then_full(self):
        append_big_message(self.imap)
        self.window._refresh_current_folder()
        self.assertTrue(
            wait_for(self.app, lambda: self.window._message_model.rowCount() == 4),
            "big message did not appear after refresh",
        )
        header = next(
            self.window._message_model.header_at(index)
            for index in range(self.window._message_model.rowCount())
            if self.window._message_model.header_at(index).uid == 501
        )
        self.window._open_message(header)
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._current_content is not None
                and self.window._current_content.uid == 501
                and self.window._current_content.partial,
            ),
            "large message did not open in partial mode",
        )
        self.assertTrue(self.window.reader._partial_banner.isVisibleTo(self.window.reader))
        self.assertTrue(self.window._current_content.attachments[0].lazy)
        self.window.reader._partial_button.click()
        self.assertTrue(
            wait_for(
                self.app,
                lambda: self.window._current_content is not None
                and self.window._current_content.uid == 501
                and not self.window._current_content.partial,
                20,
            ),
            "full message was not loaded",
        )
        self.assertTrue(self.window._current_content.attachments[0].data)
        self.assertFalse(
            self.window.reader._partial_banner.isVisibleTo(self.window.reader)
        )

    def test_inline_images_are_not_listed_as_attachments(self):
        reader = ReaderPane()
        try:
            content = ParsedMessage(
                uid=7,
                subject="内嵌图片",
                from_name="Sender",
                from_addr="sender@example.com",
                html='<p>hi <img src="cid:inline-1"></p>',
                attachments=[
                    Attachment(
                        filename="inline.png",
                        content_type="image/png",
                        data=b"image-bytes",
                        content_id="inline-1",
                        inline=True,
                    ),
                    Attachment(
                        filename="report.pdf",
                        content_type="application/pdf",
                        data=b"pdf-bytes",
                    ),
                ],
                inline_images={"inline-1": b"image-bytes"},
            )
            reader.show_message(content, set(), block_remote_images=True)
            self.app.processEvents()
            self.assertEqual(reader._attachment_layout.count(), 1)
            self.assertIn("1", reader._attachment_title.text())
        finally:
            reader.deleteLater()
            self.app.processEvents()

    def test_partial_banner_requests_full_load(self):
        reader = ReaderPane()
        try:
            content = ParsedMessage(
                uid=8,
                subject="大邮件",
                from_name="Sender",
                from_addr="sender@example.com",
                html="<p>preview</p>",
                attachments=[
                    Attachment(
                        filename="big.bin",
                        content_type="application/octet-stream",
                        size_hint=20_000_000,
                        part="2",
                        lazy=True,
                    )
                ],
                partial=True,
            )
            reader.show_message(content, set(), block_remote_images=True)
            self.app.processEvents()
            self.assertTrue(reader._partial_banner.isVisibleTo(reader))
            self.assertIn("1", reader._partial_text.text())
            requested = []
            reader.fullLoadRequested.connect(lambda: requested.append(True))
            reader._partial_button.click()
            self.assertEqual(requested, [True])
            # A complete message hides the banner again.
            full = ParsedMessage(uid=8, subject="大邮件", html="<p>full</p>")
            reader.show_message(full, set(), block_remote_images=True)
            self.app.processEvents()
            self.assertFalse(reader._partial_banner.isVisibleTo(reader))
        finally:
            reader.deleteLater()
            self.app.processEvents()

    def test_lazy_attachment_save_resumes_after_full_load(self):
        reader = ReaderPane()
        target = Path(self.temp.name) / "saved.bin"
        try:
            reader._pending_save = ("big.bin", 12, str(target))
            full = ParsedMessage(
                uid=9,
                subject="大邮件",
                html="<p>full</p>",
                attachments=[
                    Attachment(
                        filename="big.bin",
                        content_type="application/octet-stream",
                        data=b"hello world!",
                    )
                ],
            )
            reader.show_message(full, set(), block_remote_images=True)
            self.app.processEvents()
            self.assertEqual(target.read_bytes(), b"hello world!")
            self.assertIsNone(reader._pending_save)
        finally:
            reader.deleteLater()
            self.app.processEvents()

    def test_forward_partial_message_loads_complete_mail(self):
        header = self.window._message_model.header_at(0)
        self.window._selected_uid = header.uid
        self.window._selected_header = header
        self.window._current_content = ParsedMessage(
            uid=header.uid,
            subject=header.subject,
            from_name=header.from_name,
            from_addr=header.from_addr,
            html="<p>partial</p>",
            partial=True,
        )
        self.window._forward()
        self.assertTrue(
            wait_for(self.app, lambda: len(self.window._composers) == 1),
            "forward composer did not open after the full load",
        )
        composer = next(iter(self.window._composers))
        self.assertTrue(composer._attachments)
        self.assertTrue(composer._attachments[0].data)
        composer._sent = True
        composer.close()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
