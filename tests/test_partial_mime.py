from __future__ import annotations

import base64
import unittest

from qmaildesk import bodystructure
from qmaildesk.mime_parser import parse_partial_message

PLAIN = '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 12 1 NIL NIL NIL NIL)'
HTML = (
    '("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "BASE64" 40 2 '
    "NIL NIL NIL NIL)"
)
PDF = (
    '("APPLICATION" "PDF" ("NAME" "报告.pdf") NIL NIL "BASE64" 1000 NIL '
    '("ATTACHMENT" ("FILENAME" "报告.pdf")) NIL NIL)'
)
LOGO = (
    '("IMAGE" "PNG" ("NAME" "logo.png") "<logo@example>" NIL "BASE64" 100 NIL '
    '("INLINE" ("FILENAME" "logo.png")) NIL NIL)'
)

HEADER = (
    b"Subject: =?UTF-8?B?5aSn6YKu5Lu25rWL6K+V?=\r\n"
    b"From: Sender <sender@example.com>\r\n"
    b"To: Receiver <me@example.com>\r\n"
    b"Cc: cc@example.com\r\n"
    b"Date: Fri, 05 Dec 2026 10:00:00 +0800\r\n"
    b"Message-ID: <big-1@example.com>\r\n"
    b"Content-Type: multipart/mixed; boundary=\"mix\"\r\n\r\n"
)

HTML_BYTES = "<html><body><p>正文内容</p></body></html>".encode("utf-8")


def parse_struct(text: str):
    value, _ = bodystructure._parse_value(text.encode("utf-8"), 0)
    root = bodystructure.parse(value)
    assert root is not None
    return root


class PartialMessageTests(unittest.TestCase):
    def test_body_and_lazy_attachment(self):
        structure = "(" + PLAIN + HTML + " " + PDF + ' "MIXED" ("BOUNDARY" "mix") NIL NIL NIL)'
        root = parse_struct(structure)
        parsed = parse_partial_message(
            HEADER,
            {"2": base64.b64encode(HTML_BYTES)},
            root,
            set(),
            uid=42,
            size=5000,
        )
        self.assertIn("正文内容", parsed.html)
        self.assertEqual(parsed.subject, "大邮件测试")
        self.assertEqual(parsed.from_addr, "sender@example.com")
        self.assertEqual(parsed.to_display, "Receiver <me@example.com>")
        self.assertEqual(parsed.message_id, "<big-1@example.com>")
        self.assertTrue(parsed.partial)
        self.assertFalse(parsed.body_truncated)
        self.assertEqual(len(parsed.attachments), 1)
        attachment = parsed.attachments[0]
        self.assertEqual(attachment.filename, "报告.pdf")
        self.assertEqual(attachment.content_type, "application/pdf")
        self.assertTrue(attachment.lazy)
        self.assertEqual(attachment.part, "3")
        self.assertEqual(attachment.size, 1000)
        self.assertEqual(attachment.data, b"")

    def test_inline_image_is_decoded(self):
        structure = "(" + HTML + LOGO + ' "RELATED" ("BOUNDARY" "rel") NIL NIL NIL)'
        # HTML is part 1, image part 2.
        root = parse_struct(structure)
        image_bytes = b"\x89PNG\r\n\x1a\nfake"
        parsed = parse_partial_message(
            HEADER,
            {
                "1": base64.b64encode(HTML_BYTES),
                "2": base64.b64encode(image_bytes),
            },
            root,
            set(),
            uid=43,
        )
        self.assertIn("logo@example", parsed.inline_images)
        self.assertEqual(parsed.inline_images["logo@example"], image_bytes)
        self.assertEqual(parsed.attachments, [])
        self.assertFalse(parsed.partial)

    def test_truncated_body_marks_partial(self):
        structure = "(" + HTML + ' "MIXED" ("BOUNDARY" "mix") NIL NIL NIL)'
        root = parse_struct(structure)
        partial_html = HTML_BYTES[:20]
        parsed = parse_partial_message(
            HEADER,
            {"1": base64.b64encode(partial_html)},
            root,
            {"1"},
            uid=44,
            size=9000,
        )
        self.assertTrue(parsed.body_truncated)
        self.assertTrue(parsed.partial)

    def test_plain_only_body(self):
        structure = "(" + PLAIN + ' "MIXED" ("BOUNDARY" "mix") NIL NIL NIL)'
        root = parse_struct(structure)
        parsed = parse_partial_message(
            HEADER,
            {"1": b"plain body text"},
            root,
            set(),
            uid=45,
        )
        self.assertIn("plain body text", parsed.text)
        self.assertIn("plain body text", parsed.html)
        self.assertFalse(parsed.partial)


if __name__ == "__main__":
    unittest.main()
