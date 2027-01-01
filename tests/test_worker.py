from __future__ import annotations

import os
import sys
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

from PySide6.QtWidgets import QApplication

from qmaildesk.models import Account, ComposeRequest, ServerSettings
from qmaildesk.store import MailStore
from qmaildesk.worker import MailWorker
from tests.fake_servers import FakeIMAPServer, FakeSMTPServer, _header_blob, _make_raw


def ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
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


class WorkerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.imap = FakeIMAPServer().start()
        self.smtp = FakeSMTPServer(
            username="test@qq.com", password="auth-code"
        ).start()
        self.temp = tempfile.TemporaryDirectory()
        self.store = MailStore(Path(self.temp.name) / "mail.db")
        self.account = Account(
            email="test@qq.com",
            display_name="测试账户",
            username="test@qq.com",
            imap=ServerSettings("127.0.0.1", self.imap.port, "none"),
            smtp=ServerSettings("127.0.0.1", self.smtp.port, "none"),
        )
        self.worker = MailWorker(self.store)
        self.events: list[dict] = []
        self.worker.event.connect(self.events.append)
        self.worker.start()

    def tearDown(self):
        try:
            self.worker.shutdown(5000)
        finally:
            self.worker.wait(1000)
            self.store.close()
            self.imap.stop()
            self.smtp.stop()
            self.temp.cleanup()

    def _wait_event(self, kind: str, timeout: float = 30.0) -> dict:
        def predicate():
            return any(event.get("type") == kind for event in self.events)

        if not wait_for(self.app, predicate, timeout):
            self.fail(f"did not receive {kind}; events={[e.get('type') for e in self.events]}")
        return next(event for event in self.events if event.get("type") == kind)

    def _connect(self):
        self.worker.connect_account(1, self.account, "auth-code")
        event = self._wait_event("connected")
        self.assertEqual(event["gen"], 1)
        self.assertTrue(event["folders"])

    def test_connect_open_message_flags_and_delete(self):
        self._connect()
        self.worker.open_folder(1, "folder-op", "INBOX", 30)
        page = self._wait_event("page")
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["uidvalidity"], 4242)
        self.assertEqual(page["offset"], 0)
        self.assertEqual(len(page["messages"]), 3)
        uids = [message["uid"] for message in page["messages"]]
        self.assertIn(101, uids)

        self.worker.load_message(
            1,
            "message-op",
            "INBOX",
            101,
            {"\\Seen"},
            4242,
            False,
            True,
        )
        message_event = self._wait_event("message")
        content = message_event["content"]
        self.assertEqual(content.uid, 101)
        self.assertIn("测试邮件一", content.subject)
        self.assertTrue(content.attachments)

        self.worker.set_flag(1, "INBOX", 103, "\\Seen", True, 4242)
        flags_event = self._wait_event("flags")
        self.assertEqual(flags_event["uid"], 103)
        message = next(m for m in self.imap.messages if m["uid"] == 103)
        self.assertIn("\\Seen", message["flags"])

        self.worker.delete_message(1, "INBOX", 102, 4242)
        action = self._wait_event("action_ok")
        self.assertEqual(action["action"], "moved_to_trash")
        self.assertEqual(action["uid"], 102)

    def test_reconnects_after_session_loss(self):
        self._connect()
        # Simulate a dropped connection: the next command should transparently
        # restore the session instead of failing with "not connected".
        self.worker._close_session()
        self.worker.open_folder(1, "after-loss", "INBOX", 30)
        reconnected = self._wait_event("reconnected")
        self.assertTrue(reconnected["folders"])
        page = self._wait_event("page")
        self.assertEqual(page["op"], "after-loss")
        self.assertEqual(page["total"], 3)

    def test_search_folder_uses_server_results(self):
        self._connect()
        self.worker.open_folder(1, "folder-op", "INBOX", 30)
        self._wait_event("page")
        self.worker.search_folder(1, "search-op", "INBOX", "Test message", 200)
        result = self._wait_event("search_page")
        self.assertEqual(result["op"], "search-op")
        self.assertEqual(result["query"], "Test message")
        self.assertEqual(result["total"], 1)
        self.assertEqual([message["uid"] for message in result["messages"]], [103])
        self.events.clear()
        self.worker.search_folder(1, "search-empty", "INBOX", "does-not-exist", 200)
        empty = self._wait_event("search_page")
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["messages"], [])

    def test_open_starred_aggregates_folders(self):
        self._connect()
        sent_raw = (
            b"Subject: Sent starred\r\nFrom: Sender <s@example.com>\r\n"
            b"To: me@example.com\r\n\r\nSent body\r\n"
        )
        self.imap.messages.append(
            {
                "uid": 201,
                "raw": sent_raw,
                "header": _header_blob(sent_raw),
                "flags": {"\\FLAGGED", "\\SEEN"},
                "mailbox": "Sent Messages",
            }
        )
        self.worker.open_starred(1, "star-op", 200)
        result = self._wait_event("starred_page")
        self.assertEqual(result["op"], "star-op")
        self.assertEqual(result["total"], 2)
        folders = {message["folder"] for message in result["messages"]}
        self.assertEqual(folders, {"INBOX", "Sent Messages"})
        self.assertTrue(all("\\FLAGGED" in message["flags"] for message in result["messages"]))

    def test_superseded_view_commands_are_coalesced(self):
        pending = MailWorker(self.store)
        try:
            pending.open_folder(1, "a", "INBOX", 30)
            pending.open_folder(1, "b", "Sent Messages", 30)
            self.assertEqual(pending._queue.qsize(), 2)
            self.assertEqual(len(pending._superseded), 1)

            pending.load_message(1, "m1", "INBOX", 10, set(), 0, False, True)
            pending.load_message(1, "m2", "INBOX", 11, set(), 0, False, True)
            self.assertEqual(pending._queue.qsize(), 4)
            # The earlier folder view and earlier message view are superseded.
            self.assertEqual(len(pending._superseded), 2)
            self.assertIn(("message_view",), pending._latest_by_key)
        finally:
            pending._close_session()

    def test_large_message_uses_partial_body_then_full_load(self):
        message = EmailMessage(policy=policy.default)
        message["Subject"] = "大邮件测试"
        message["From"] = "Big Sender <big@example.com>"
        message["To"] = "Receiver <me@example.com>"
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = "<big-501@example.com>"
        message.set_content("big body text")
        message.add_alternative("<html><body><p>big body html</p></body></html>", subtype="html")
        message.add_attachment(
            os.urandom(3 * 1024 * 1024),
            maintype="application",
            subtype="octet-stream",
            filename="big.bin",
        )
        raw = message.as_bytes()
        self.imap.messages.append(
            {
                "uid": 501,
                "raw": raw,
                "header": _header_blob(raw),
                "flags": set(),
                "mailbox": "INBOX",
            }
        )
        self._connect()
        self.worker.open_folder(1, "page-big", "INBOX", 30)
        page = self._wait_event("page")
        summary = next(m for m in page["messages"] if m["uid"] == 501)
        self.assertGreater(summary["size"], 2 * 1024 * 1024)

        self.worker.load_message(
            1,
            "big-op",
            "INBOX",
            501,
            summary["flags"],
            page["uidvalidity"],
            False,
            False,
            size=summary["size"],
        )
        event = self._wait_event("message")
        self.assertTrue(event["partial"])
        content = event["content"]
        self.assertTrue(content.partial)
        self.assertIn("big body html", content.html)
        self.assertEqual(len(content.attachments), 1)
        attachment = content.attachments[0]
        self.assertEqual(attachment.filename, "big.bin")
        self.assertTrue(attachment.lazy)
        self.assertEqual(attachment.data, b"")
        self.assertGreater(attachment.size, 2 * 1024 * 1024)
        # The opening fetch must not download the whole message.
        self.assertFalse(any("BODY.PEEK[]" in command for command in self.imap.commands))

        self.worker.load_full_message(
            1, "full-op", "INBOX", 501, summary["flags"], page["uidvalidity"]
        )
        deadline = time.monotonic() + 15
        full_event = None
        while time.monotonic() < deadline:
            self.app.processEvents()
            full_event = next(
                (
                    event
                    for event in self.events
                    if event.get("type") == "message"
                    and event.get("op") == "full-op"
                ),
                None,
            )
            if full_event is not None:
                break
            time.sleep(0.02)
        self.assertIsNotNone(full_event, [e.get("type") for e in self.events])
        full_content = full_event["content"]
        self.assertFalse(full_content.partial)
        self.assertTrue(full_content.attachments[0].data)
        self.assertTrue(
            any("BODY.PEEK[]" in command for command in self.imap.commands)
        )

    def test_send_and_save_copy(self):
        self._connect()
        request = ComposeRequest(
            to="Recipient <to@example.com>",
            subject="Worker send test",
            body_text="Hello from the worker.",
            body_html="<p>Hello from the worker.</p>",
        )
        self.worker.send_mail("send-op", self.account, "auth-code", request, True)
        event = self._wait_event("send_finished", timeout=45)
        self.assertTrue(event["ok"], event)
        self.assertTrue(event["copy_saved"], event)
        self.assertEqual(len(self.smtp.messages), 1)
        self.assertIn(b"Worker send test", self.smtp.messages[0])
        self.assertTrue(self.imap.appended)
        self.assertEqual(self.imap.appended_folder, "Sent Messages")

    def test_load_more_pagination(self):
        for uid in range(104, 130):
            raw = _make_raw(f"分页测试 {uid}", "Many <many@example.com>", uid)
            self.imap.messages.append(
                {
                    "uid": uid,
                    "raw": raw,
                    "header": _header_blob(raw),
                    "flags": set(),
                    "mailbox": "INBOX",
                }
            )
        self._connect()
        self.worker.open_folder(1, "page-1", "INBOX", 10)
        first = self._wait_event("page")
        self.assertEqual(first["offset"], 0)
        self.assertTrue(first["has_more"])
        self.assertEqual(len(first["messages"]), 10)
        oldest = self.imap.messages[0]["uid"]
        self.worker.load_more(1, "page-1", "INBOX", 10, 10, 4242)
        deadline = time.monotonic() + 8
        more = None
        while time.monotonic() < deadline:
            self.app.processEvents()
            more = next(
                (
                    event
                    for event in self.events
                    if event.get("type") == "page" and event.get("offset") == 10
                ),
                None,
            )
            if more:
                break
            time.sleep(0.02)
        self.assertIsNotNone(more, [e.get("type") for e in self.events])
        self.assertEqual(len(more["messages"]), 10)
        self.assertTrue(more["has_more"])
        all_uids = [message["uid"] for message in first["messages"] + more["messages"]]
        self.assertEqual(len(set(all_uids)), 20)
        self.assertIn(oldest, {m["uid"] for m in self.imap.messages})


if __name__ == "__main__":
    unittest.main()
