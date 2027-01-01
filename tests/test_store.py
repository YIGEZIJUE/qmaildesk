from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from qmaildesk.models import Folder, MessageHeader
from qmaildesk.store import MailStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = MailStore(Path(self.temp.name) / "cache" / "mail.db")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_headers_roundtrip_and_preview_preserved(self):
        folder = Folder("INBOX", role="inbox")
        self.store.save_folders("A@qq.com", [folder])
        self.store.note_uidvalidity("A@qq.com", "INBOX", "inbox", 42)
        headers = [
            MessageHeader(
                uid=1,
                subject="你好",
                from_name="张三",
                from_addr="z@qq.com",
                date_ts=time.time(),
                flags={"\\Seen"},
            ),
            MessageHeader(
                uid=2,
                subject="Second",
                from_name="Li",
                from_addr="li@qq.com",
                date_ts=time.time() - 10,
                flags=set(),
            ),
        ]
        self.store.cache_headers("a@QQ.com", "INBOX", 42, headers)
        self.store.update_preview("a@qq.com", "INBOX", 42, 1, "预览内容", True)
        page, total, uidvalidity = self.store.get_cached_page(
            "a@qq.com", "INBOX", 30, 0
        )
        self.assertEqual(total, 2)
        self.assertEqual(uidvalidity, 42)
        by_uid = {item.uid: item for item in page}
        self.assertEqual(by_uid[1].snippet, "预览内容")
        self.assertTrue(by_uid[1].has_attachments)
        self.assertTrue(by_uid[1].is_unread is False)

        # Re-fetching headers must not erase the locally derived preview.
        self.store.cache_headers("a@qq.com", "INBOX", 42, headers)
        page, _, _ = self.store.get_cached_page("a@qq.com", "INBOX", 30, 0)
        by_uid = {item.uid: item for item in page}
        self.assertEqual(by_uid[1].snippet, "预览内容")

    def test_uidvalidity_change_invalidates_cache(self):
        self.store.save_folders("a@qq.com", [Folder("INBOX", role="inbox")])
        self.store.note_uidvalidity("a@qq.com", "INBOX", "inbox", 10)
        self.store.cache_headers(
            "a@qq.com",
            "INBOX",
            10,
            [MessageHeader(uid=5, subject="old", date_ts=1)],
        )
        self.store.cache_body("a@qq.com", "INBOX", 10, 5, b"old body")
        changed = self.store.note_uidvalidity("a@qq.com", "INBOX", "inbox", 11)
        self.assertTrue(changed)
        messages, total, uidvalidity = self.store.get_cached_page(
            "a@qq.com", "INBOX", 30, 0
        )
        self.assertEqual(messages, [])
        self.assertEqual(total, 0)
        self.assertEqual(uidvalidity, 11)
        self.assertIsNone(self.store.get_body("a@qq.com", "INBOX", 10, 5))

    def test_body_compression_and_flags(self):
        self.store.save_folders("a@qq.com", [Folder("INBOX", role="inbox")])
        self.store.note_uidvalidity("a@qq.com", "INBOX", "inbox", 1)
        self.store.cache_headers(
            "a@qq.com",
            "INBOX",
            1,
            [MessageHeader(uid=1, subject="x", flags={"\\Seen"})],
        )
        raw = (b"header\r\n\r\n" + "中文 body ".encode("utf-8") * 1000)
        self.store.cache_body("a@qq.com", "INBOX", 1, 1, raw)
        self.assertEqual(self.store.get_body("a@qq.com", "INBOX", 1, 1), raw)
        flags = self.store.apply_flag(
            "a@qq.com", "INBOX", 1, 1, "\\Flagged", True
        )
        self.assertIn("\\FLAGGED", flags)
        self.assertIn("\\SEEN", flags)
        flags = self.store.apply_flag(
            "a@qq.com", "INBOX", 1, 1, "\\Seen", False
        )
        self.assertNotIn("\\SEEN", flags)
        stats = self.store.cache_stats("a@qq.com")
        self.assertEqual(stats["body_count"], 1)
        self.assertGreaterEqual(stats["raw_bytes"], len(raw))

    def test_body_cache_is_trimmed_to_budget(self):
        self.store.save_folders("a@qq.com", [Folder("INBOX", role="inbox")])
        self.store.note_uidvalidity("a@qq.com", "INBOX", "inbox", 1)
        self.store.cache_body("a@qq.com", "INBOX", 1, 1, b"a" * 100)
        time.sleep(0.02)
        self.store.cache_body("a@qq.com", "INBOX", 1, 2, b"b" * 200)
        removed = self.store.prune_bodies_by_budget(250)
        self.assertEqual(removed, 1)
        self.assertIsNone(self.store.get_body("a@qq.com", "INBOX", 1, 1))
        self.assertEqual(
            self.store.get_body("a@qq.com", "INBOX", 1, 2), b"b" * 200
        )

    def test_headers_are_capped_per_folder(self):
        self.store.save_folders("a@qq.com", [Folder("INBOX", role="inbox")])
        self.store.note_uidvalidity("a@qq.com", "INBOX", "inbox", 1)
        headers = [
            MessageHeader(uid=uid, subject=str(uid), date_ts=float(uid))
            for uid in range(1, 6)
        ]
        with mock.patch("qmaildesk.store.HEADERS_PER_FOLDER_MAX", 3):
            self.store.cache_headers("a@qq.com", "INBOX", 1, headers)
        page, total, _ = self.store.get_cached_page("a@qq.com", "INBOX", 30, 0)
        self.assertEqual(total, 3)
        self.assertEqual([item.uid for item in page], [5, 4, 3])

    def test_clear_cache(self):
        self.store.save_folders("a@qq.com", [Folder("INBOX", role="inbox")])
        self.store.note_uidvalidity("a@qq.com", "INBOX", "inbox", 1)
        self.store.cache_headers(
            "a@qq.com", "INBOX", 1, [MessageHeader(uid=1, subject="x")]
        )
        self.store.cache_body("a@qq.com", "INBOX", 1, 1, b"x")
        self.store.clear_cache("a@qq.com")
        self.assertEqual(
            self.store.get_cached_page("a@qq.com", "INBOX", 30, 0)[1], 0
        )
        self.assertEqual(self.store.cache_stats("a@qq.com")["body_count"], 0)


if __name__ == "__main__":
    unittest.main()
