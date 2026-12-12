from __future__ import annotations

import unittest

from qmaildesk.folders import parse_list_line, parse_list_response, sort_folders
from qmaildesk.imap_utf7 import decode, encode, quote


class ImapUtf7Tests(unittest.TestCase):
    def test_rfc_example(self):
        original = "~peter/mail/台北/日本語"
        encoded = encode(original)
        self.assertEqual(encoded, "~peter/mail/&U,BTFw-/&ZeVnLIqe-")
        self.assertEqual(decode(encoded), original)

    def test_ampersand_round_trip(self):
        value = "R&D / 研发 & 设计"
        encoded = encode(value)
        self.assertIn("&-", encoded)
        self.assertEqual(decode(encoded), value)

    def test_chinese_folder(self):
        for name in ("已发送", "已删除邮件", "订阅邮件", "其他文件夹/项目 A"):
            self.assertEqual(decode(encode(name)), name)

    def test_quote_escapes(self):
        self.assertEqual(quote("Sent Messages"), b'"Sent Messages"')
        self.assertEqual(quote('a"b'), b'"a\\"b"')

    def test_dangling_reference_is_preserved(self):
        self.assertIn("&", decode("broken&value"))


class FolderParsingTests(unittest.TestCase):
    def test_sent_folder_with_space(self):
        folder = parse_list_line(b'(\\HasNoChildren \\Sent) "/" "Sent Messages"')
        self.assertIsNotNone(folder)
        self.assertEqual(folder.name, "Sent Messages")
        self.assertEqual(folder.role, "sent")
        self.assertIn("\\SENT", folder.flags)

    def test_encoded_chinese_folder(self):
        encoded = encode("已发送")
        line = f'(\\HasNoChildren) "/" "{encoded}"'.encode("ascii")
        folder = parse_list_line(line)
        self.assertIsNotNone(folder)
        self.assertEqual(folder.name, "已发送")
        self.assertEqual(folder.role, "sent")

    def test_noselect_skipped(self):
        lines = [
            b'(\\Noselect \\HasChildren) "/" "Parent"',
            b'(\\HasNoChildren) "/" "Parent/Child"',
        ]
        folders = parse_list_response(lines)
        self.assertEqual([f.name for f in folders], ["Parent/Child"])

    def test_sort_order(self):
        lines = [
            b'(\\HasNoChildren) "/" "Zeta"',
            b'(\\HasNoChildren) "/" "Deleted Messages"',
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren) "/" "Drafts"',
        ]
        folders = sort_folders(parse_list_response(lines))
        self.assertEqual(
            [f.role for f in folders], ["inbox", "drafts", "trash", "other"]
        )


if __name__ == "__main__":
    unittest.main()
