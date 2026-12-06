from __future__ import annotations

import unittest
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate

from qmaildesk.mime_parser import parse_header_blob, parse_raw_message


def build_sample() -> bytes:
    message = EmailMessage(policy=policy.default)
    message["Subject"] = "测试邮件：山野计划"
    message["From"] = "山野计划 <hello@example.com>"
    message["To"] = "轻舟 <me@example.com>, other@example.com"
    message["Cc"] = "抄送人 <cc@example.com>"
    message["Reply-To"] = "reply@example.com"
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = "<abc123@example.com>"
    message["References"] = "<older@example.com>"
    message.set_content("你好，这是纯文本正文。\n第二行。")
    message.add_alternative(
        "<html><body><p>你好，这是 <b>HTML</b> 正文。</p>"
        '<img src="cid:inline-image@example.com" alt="inline"></body></html>',
        subtype="html",
    )
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    message.add_attachment(
        png,
        maintype="image",
        subtype="png",
        filename="inline.png",
        cid="<inline-image@example.com>",
        disposition="inline",
    )
    message.add_attachment(
        b"%PDF-1.4 sample",
        maintype="application",
        subtype="pdf",
        filename="行程单.pdf",
    )
    return message.as_bytes()


class MimeParserTests(unittest.TestCase):
    def test_parse_full_message(self):
        parsed = parse_raw_message(build_sample(), uid=77)
        self.assertEqual(parsed.uid, 77)
        self.assertIn("测试邮件", parsed.subject)
        self.assertEqual(parsed.from_name, "山野计划")
        self.assertEqual(parsed.from_addr, "hello@example.com")
        self.assertEqual(parsed.reply_to, "reply@example.com")
        self.assertIn("me@example.com", parsed.to_display)
        self.assertEqual(parsed.to_recipients[0][1], "me@example.com")
        self.assertEqual(parsed.cc_recipients[0][1], "cc@example.com")
        self.assertIn("纯文本正文", parsed.text)
        self.assertIn("<b>HTML</b>", parsed.html)
        self.assertIn("inline-image@example.com", parsed.inline_images)
        self.assertEqual(len(parsed.attachments), 1)
        self.assertEqual(parsed.attachments[0].filename, "行程单.pdf")
        self.assertTrue(parsed.has_attachments)
        self.assertIn("纯文本正文", parsed.snippet)
        self.assertEqual(parsed.message_id, "<abc123@example.com>")
        self.assertIn("older@example.com", parsed.references)

    def test_parse_header_blob(self):
        message = (
            b"Subject: =?utf-8?b?5L2g5aW9?=\r\n"
            b"From: Sender <s@example.com>\r\n"
            b"To: A <a@example.com>\r\n"
            b"Date: Fri, 04 Dec 2026 07:00:00 +0800\r\n"
            b"Message-ID: <h1@example.com>\r\n\r\n"
        )
        header = parse_header_blob(header_bytes=message, uid=9, size=100, flags=["\\Seen"])
        self.assertEqual(header.uid, 9)
        self.assertEqual(header.subject, "你好")
        self.assertEqual(header.from_addr, "s@example.com")
        self.assertEqual(header.size, 100)
        self.assertFalse(header.is_unread)
        self.assertGreater(header.date_ts, 0)

    def test_plain_only_message_gets_html(self):
        message = EmailMessage()
        message["Subject"] = "plain"
        message["From"] = "a@example.com"
        message.set_content("line one\nline two")
        parsed = parse_raw_message(message.as_bytes(), uid=1)
        self.assertIn("line one", parsed.text)
        self.assertIn("line one", parsed.html)
        self.assertIn("<br>", parsed.html)


if __name__ == "__main__":
    unittest.main()
