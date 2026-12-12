from __future__ import annotations

import unittest
from email import policy
from email.parser import BytesParser

from qmaildesk.imap_session import MailError, MailSession
from qmaildesk.models import Account, ComposeRequest, ServerSettings
from qmaildesk.outgoing import build_message
from qmaildesk.smtp_session import SmtpSession

from tests.fake_servers import FakeIMAPServer, FakeSMTPServer


class FakeImapIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeIMAPServer().start()
        self.account = Account(
            email="test@qq.com",
            display_name="测试账户",
            username="test@qq.com",
            imap=ServerSettings("127.0.0.1", self.server.port, "none"),
            smtp=ServerSettings("127.0.0.1", 1, "none"),
        )
        self.session = MailSession(self.account, "auth-code", timeout=5)

    def tearDown(self):
        try:
            self.session.close()
        finally:
            self.server.stop()

    def test_login_and_folder_list(self):
        self.session.connect()
        folders = self.session.list_folders()
        names = {folder.name: folder for folder in folders}
        self.assertIn("INBOX", names)
        self.assertIn("Sent Messages", names)
        self.assertIn("台北", names)
        self.assertNotIn("Parent", [f.name for f in folders])
        self.assertEqual(names["Sent Messages"].role, "sent")
        self.assertEqual(self.server.logins[0][0], "test@qq.com")
        self.assertEqual(self.server.logins[0][1], "auth-code")
        self.assertTrue(any(" ID " in cmd for cmd in self.server.commands))

    def test_select_search_fetch_headers_and_body(self):
        self.session.connect()
        self.session.list_folders()
        total, uidvalidity = self.session.select("INBOX")
        self.assertEqual(total, 3)
        self.assertEqual(uidvalidity, 4242)
        uids = self.session.search_all()
        self.assertEqual(uids, [101, 102, 103])
        headers = self.session.fetch_headers([103, 101])
        self.assertEqual([h.uid for h in headers], [103, 101])
        self.assertEqual(headers[0].subject, "Test message three")
        self.assertIn("山野计划", headers[1].from_name)
        self.assertIn("测试邮件一", headers[1].subject)
        self.assertGreater(headers[0].date_ts, 0)
        raw, flags, size = self.session.fetch_raw(103)
        parsed = BytesParser(policy=policy.default).parsebytes(raw)
        self.assertEqual(str(parsed["Subject"]), "Test message three")
        self.assertGreater(size, 0)
        self.assertEqual(flags, set())
        self.assertIn("第 103", raw.decode("utf-8", "replace"))

    def test_selected_sent_folder_quoted(self):
        self.session.connect()
        self.session.list_folders()
        total, _ = self.session.select("Sent Messages")
        self.assertEqual(total, 0)
        self.assertEqual(self.server.selected_mailbox, "Sent Messages")

    def test_search_matches_subject_and_body(self):
        self.session.connect()
        self.session.select("INBOX")
        self.assertEqual(self.session.search("Test message"), [103])
        self.assertEqual(self.session.search("测试邮件二"), [102])
        self.assertEqual(self.session.search("Hello IMAP"), [101, 102, 103])
        self.assertEqual(self.session.search("does-not-exist"), [])

    def test_flags_and_status(self):
        self.session.connect()
        self.session.list_folders()
        self.session.select("INBOX")
        self.session.set_flag(103, "\\Seen", True)
        message = next(m for m in self.server.messages if m["uid"] == 103)
        self.assertIn("\\Seen", message["flags"])
        self.session.set_flag(102, "\\Flagged", False)
        message = next(m for m in self.server.messages if m["uid"] == 102)
        self.assertNotIn("\\Flagged", message["flags"])
        unseen = self.session.unread_count("INBOX")
        self.assertIsNotNone(unseen)

    def test_append_to_sent(self):
        self.session.connect()
        self.session.list_folders()
        self.session.append("Sent Messages", b"Subject: test\r\n\r\nbody\r\n", seen=True)
        self.assertEqual(self.server.appended_folder, "Sent Messages")
        self.assertEqual(len(self.server.appended), 1)
        self.assertIn(b"Subject: test", self.server.appended[0])

    def test_move(self):
        self.session.connect()
        self.session.list_folders()
        self.session.select("INBOX")
        self.session.move(101, "Deleted Messages")
        self.assertTrue(any("UID MOVE" in cmd or "MOVE" in cmd for cmd in self.server.commands))

    def test_login_failure_is_not_silent(self):
        self.session.close()
        bad = Account(
            email="test@qq.com",
            username="test@qq.com",
            imap=ServerSettings("127.0.0.1", 1, "none"),
            smtp=ServerSettings("127.0.0.1", 1, "none"),
        )
        failing = MailSession(bad, "x", timeout=2)
        with self.assertRaises(MailError):
            failing.connect()


class FakeSmtpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeSMTPServer(
            username="123456@qq.com", password="test-auth-code"
        ).start()
        self.account = Account(
            email="123456@qq.com",
            display_name="轻舟",
            imap=ServerSettings("127.0.0.1", 1, "none"),
            smtp=ServerSettings("127.0.0.1", self.server.port, "none"),
        )

    def tearDown(self):
        self.server.stop()

    def test_send_message(self):
        request = ComposeRequest(
            to="Recipient <to@example.com>",
            cc="cc@example.com",
            bcc="bcc@example.com",
            subject="测试 SMTP 发送",
            body_text="你好，这是通过测试 SMTP 发送的邮件。",
            body_html="<p>你好，这是通过测试 SMTP 发送的邮件。</p>",
        )
        built = build_message(self.account, request)
        smtp = SmtpSession(self.account, "test-auth-code", timeout=5)
        try:
            smtp.connect()
            smtp.send(built.raw, built.from_addr, built.recipients)
        finally:
            smtp.close()
        self.assertEqual(len(self.server.messages), 1)
        envelope_from, recipients = self.server.envelopes[0]
        self.assertEqual(envelope_from, "123456@qq.com")
        self.assertEqual(
            set(recipients),
            {"to@example.com", "cc@example.com", "bcc@example.com"},
        )
        parsed = BytesParser(policy=policy.default).parsebytes(self.server.messages[0])
        self.assertIn("测试 SMTP 发送", str(parsed["Subject"]))
        self.assertEqual(parsed["From"].addresses[0].addr_spec, "123456@qq.com")

    def test_smtp_auth_failure(self):
        smtp = SmtpSession(self.account, "wrong-code", timeout=5)
        with self.assertRaises(MailError) as context:
            smtp.connect()
        self.assertEqual(context.exception.kind, "auth")
        smtp.close()


if __name__ == "__main__":
    unittest.main()
