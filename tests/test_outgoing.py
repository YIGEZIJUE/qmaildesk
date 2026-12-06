from __future__ import annotations

import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path

from qmaildesk.mail_utils import AddressError, parse_address_list
from qmaildesk.models import (
    Account,
    ComposeRequest,
    DEFAULT_IMAP,
    DEFAULT_SMTP,
    OutgoingAttachment,
)
from qmaildesk.outgoing import OutgoingError, attachment_from_path, build_message


def account() -> Account:
    return Account(
        email="123456@qq.com",
        display_name="轻舟",
        imap=DEFAULT_IMAP,
        smtp=DEFAULT_SMTP,
    )


class OutgoingTests(unittest.TestCase):
    def test_build_message_headers_and_envelope(self):
        request = ComposeRequest(
            to="山野计划 <hello@example.com>; second@example.com",
            cc="cc@example.com",
            bcc="secret@example.com",
            subject="测试主题：你好 QQ 邮箱",
            body_text="你好！这是正文。",
            body_html="<p>你好！这是正文。</p>",
            in_reply_to="<parent@example.com>",
            references="<grand@example.com>",
            attachments=[
                OutgoingAttachment(
                    filename="清单.txt",
                    data="附件内容".encode("utf-8"),
                    content_type="text/plain",
                )
            ],
        )
        built = build_message(account(), request)
        self.assertEqual(built.from_addr, "123456@qq.com")
        self.assertEqual(len(built.recipients), 4)
        self.assertIn("secret@example.com", built.recipients)
        parsed = BytesParser(policy=policy.default).parsebytes(built.raw)
        self.assertIsNone(parsed["Bcc"])
        self.assertEqual(parsed["In-Reply-To"], "<parent@example.com>")
        self.assertIn("<parent@example.com>", parsed["References"])
        self.assertIn("123456@qq.com", parsed["From"])
        self.assertIn("测试主题", str(parsed["Subject"]))
        text_parts = list(parsed.walk())
        self.assertTrue(
            any(part.get_content_type() == "text/plain" for part in text_parts)
        )
        self.assertTrue(
            any(part.get_content_type() == "text/html" for part in text_parts)
        )
        attachments = [
            part
            for part in text_parts
            if part.get_content_disposition() == "attachment"
        ]
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].get_filename(), "清单.txt")
        self.assertEqual(attachments[0].get_payload(decode=True), "附件内容".encode())
        self.assertIn(b"base64", built.raw.lower())

    def test_bcc_only_gets_undisclosed_to(self):
        request = ComposeRequest(
            to="",
            bcc="hidden@example.com",
            subject="only bcc",
            body_text="hi",
        )
        built = build_message(account(), request)
        parsed = BytesParser(policy=policy.default).parsebytes(built.raw)
        self.assertEqual(parsed["To"], "undisclosed-recipients:;")
        self.assertIsNone(parsed["Bcc"])
        self.assertEqual(built.recipients, ["hidden@example.com"])

    def test_invalid_recipient(self):
        with self.assertRaises(AddressError):
            parse_address_list("not-an-address")
        with self.assertRaises(AddressError):
            build_message(
                account(),
                ComposeRequest(
                    to="bad address",
                    subject="x",
                    body_text="x",
                ),
            )

    def test_attachment_from_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "发票.pdf"
            path.write_bytes(b"%PDF-1.4 test")
            attachment = attachment_from_path(path)
            built = build_message(
                account(),
                ComposeRequest(
                    to="a@example.com",
                    subject="file",
                    body_text="see attachment",
                    attachments=[attachment],
                ),
            )
            parsed = BytesParser(policy=policy.default).parsebytes(built.raw)
            found = [
                part
                for part in parsed.walk()
                if part.get_content_disposition() == "attachment"
            ]
            self.assertEqual(found[0].get_payload(decode=True), b"%PDF-1.4 test")

    def test_empty_recipients(self):
        with self.assertRaises(OutgoingError):
            build_message(account(), ComposeRequest(subject="x", body_text="x"))

    def test_provider_specific_attachment_limit(self):
        gmail = Account(
            email="someone@gmail.com",
            imap=DEFAULT_IMAP,
            smtp=DEFAULT_SMTP,
            provider="gmail",
        )
        request = ComposeRequest(
            to="a@example.com",
            subject="too big",
            body_text="x",
            attachments=[
                OutgoingAttachment(
                    filename="big.bin",
                    data=b"x" * (26 * 1024 * 1024),
                    content_type="application/octet-stream",
                )
            ],
        )
        with self.assertRaises(OutgoingError) as caught:
            build_message(gmail, request)
        self.assertIn("25 MB", str(caught.exception))
        self.assertIn("Gmail", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
