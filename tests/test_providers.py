from __future__ import annotations

import unittest

from qmaildesk import providers

class ProviderDetectionTests(unittest.TestCase):
    def test_qq_and_foxmail(self):
        for address in ("123456@qq.com", "me@foxmail.com", "vip@vip.qq.com"):
            provider = providers.provider_for(address)
            self.assertEqual(provider.id, "qq")
            self.assertEqual(provider.imap.host, "imap.qq.com")
            self.assertEqual(provider.smtp.host, "smtp.qq.com")
            self.assertEqual(provider.max_attachment_mb, 50)
            self.assertFalse(provider.saves_sent_copy)

    def test_exact_domain_beats_parent(self):
        provider = providers.provider_for("someone@exmail.qq.com")
        self.assertEqual(provider.id, "exmail")
        self.assertEqual(provider.imap.host, "imap.exmail.qq.com")

    def test_global_providers(self):
        cases = {
            "a@gmail.com": "gmail",
            "a@googlemail.com": "gmail",
            "a@outlook.com": "outlook",
            "a@hotmail.co.uk": "outlook",
            "a@live.com.au": "outlook",
            "a@outlook.de": "outlook",
            "a@icloud.com": "icloud",
            "a@me.com": "icloud",
            "a@yahoo.co.uk": "yahoo",
            "a@ymail.com": "yahoo",
            "a@zoho.eu": "zoho_eu",
            "a@zoho.com.cn": "zoho_cn",
            "a@zoho.com": "zoho",
            "a@yandex.ru": "yandex",
            "a@bk.ru": "mailru",
            "a@gmx.de": "gmx",
            "a@gmx.com": "gmx_com",
            "a@web.de": "webde",
            "a@fastmail.com": "fastmail",
            "a@posteo.de": "posteo",
            "a@mailbox.org": "mailboxorg",
            "a@proton.me": "custom",
        }
        for address, expected in cases.items():
            with self.subTest(address=address):
                self.assertEqual(providers.provider_for(address).id, expected)

    def test_chinese_providers(self):
        cases = {
            "a@163.com": ("163", "imap.163.com", "smtp.163.com"),
            "a@vip.163.com": ("163", "imap.163.com", "smtp.163.com"),
            "a@126.com": ("126", "imap.126.com", "smtp.126.com"),
            "a@188.com": ("188", "imap.188.com", "smtp.188.com"),
            "a@yeah.net": ("yeah", "imap.yeah.net", "smtp.yeah.net"),
            "a@sina.com": ("sina", "imap.sina.com", "smtp.sina.com"),
            "a@sohu.com": ("sohu", "imap.sohu.com", "smtp.sohu.com"),
            "a@139.com": ("139", "imap.139.com", "smtp.139.com"),
            "a@189.cn": ("189", "imap.189.cn", "smtp.189.cn"),
            "a@aliyun.com": ("aliyun", "imap.aliyun.com", "smtp.aliyun.com"),
        }
        for address, (expected, imap, smtp) in cases.items():
            with self.subTest(address=address):
                provider = providers.provider_for(address)
                self.assertEqual(provider.id, expected)
                self.assertEqual(provider.imap.host, imap)
                self.assertEqual(provider.smtp.host, smtp)

    def test_unknown_domain_is_guessed(self):
        provider = providers.provider_for("someone@example.org")
        self.assertEqual(provider.id, "custom")
        self.assertEqual(provider.imap.host, "imap.example.org")
        self.assertEqual(provider.smtp.host, "smtp.example.org")
        self.assertEqual(provider.imap.port, 993)
        self.assertEqual(provider.smtp.port, 465)
        self.assertIn("猜测", provider.name + provider.note)

    def test_forced_provider_for_custom_domain(self):
        provider = providers.provider_for("ceo@company.com", "google_workspace")
        self.assertEqual(provider.id, "google_workspace")
        self.assertEqual(provider.imap.host, "imap.gmail.com")
        self.assertTrue(provider.supports_oauth)

    def test_custom_provider_keeps_placeholder(self):
        provider = providers.provider_by_id("custom")
        self.assertEqual(provider.id, "custom")
        self.assertEqual(provider.imap.host, "")
        self.assertEqual(provider.smtp.host, "")
        self.assertFalse(provider.supports_oauth)

    def test_auth_capabilities(self):
        gmail = providers.provider_for("a@gmail.com")
        self.assertTrue(gmail.supports_password)
        self.assertTrue(gmail.supports_oauth)
        self.assertEqual(gmail.default_auth_method, "password")

        outlook = providers.provider_for("a@outlook.com")
        self.assertFalse(outlook.supports_password)
        self.assertTrue(outlook.supports_oauth)
        self.assertEqual(outlook.default_auth_method, "oauth2")
        self.assertTrue(outlook.saves_sent_copy)

        qq = providers.provider_for("a@qq.com")
        self.assertFalse(qq.supports_oauth)
        self.assertEqual(qq.default_auth_method, "password")

    def test_send_copy_default_follows_provider(self):
        self.assertTrue(
            providers.send_copy_default(providers.provider_for("a@qq.com"))
        )
        self.assertFalse(
            providers.send_copy_default(providers.provider_for("a@gmail.com"))
        )
        self.assertFalse(
            providers.send_copy_default(providers.provider_for("a@outlook.com"))
        )

    def test_provider_ids_and_choices(self):
        self.assertEqual(providers.provider_by_id("qq").name, "QQ 邮箱")
        self.assertIsNone(providers.provider_by_id("nope"))
        choices = providers.provider_choices()
        self.assertEqual(choices[-1][0], "custom")
        ids = [choice[0] for choice in choices]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("gmail", ids)
        self.assertNotIn("custom", [p.id for p in providers.known_providers()])

    def test_email_domain(self):
        self.assertEqual(providers.email_domain(" A@QQ.COM "), "qq.com")
        self.assertEqual(providers.email_domain("no-at-sign"), "")
        self.assertEqual(providers.email_domain(""), "")

    def test_merge_detected_fills_hosts(self):
        provider = providers.provider_for("a@company.com", "custom")
        merged = providers.merge_detected(provider, "a@company.com")
        self.assertEqual(merged.imap.host, "imap.company.com")
        self.assertEqual(merged.smtp.host, "smtp.company.com")

    def test_with_servers_replaces_endpoints(self):
        from qmaildesk.models import ServerSettings

        provider = providers.provider_for("a@qq.com")
        changed = providers.with_servers(
            provider,
            ServerSettings("mail.example.com", 143, "starttls"),
            ServerSettings("mail.example.com", 587, "starttls"),
        )
        self.assertEqual(changed.imap.host, "mail.example.com")
        self.assertEqual(changed.id, "qq")


class FolderRoleTests(unittest.TestCase):
    def test_special_use_flags(self):
        from qmaildesk.folders import parse_list_response

        lines = [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
            b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"',
            b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"',
            b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
            b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"',
            b'(\\Noselect \\HasChildren) "/" "[Gmail]"',
        ]
        folders = parse_list_response(lines)
        roles = {folder.name: folder.role for folder in folders}
        self.assertEqual(roles["INBOX"], "inbox")
        self.assertEqual(roles["[Gmail]/Sent Mail"], "sent")
        self.assertEqual(roles["[Gmail]/Drafts"], "drafts")
        self.assertEqual(roles["[Gmail]/Trash"], "trash")
        self.assertEqual(roles["[Gmail]/Spam"], "junk")
        self.assertEqual(roles["[Gmail]/All Mail"], "all")
        self.assertNotIn("[Gmail]", roles)

    def test_names_without_flags(self):
        from qmaildesk.folders import parse_list_response

        lines = [
            b'() "/" "INBOX"',
            b'() "/" "Sent Items"',
            b'() "/" "Deleted Items"',
            b'() "/" "Junk Email"',
            b'() "/" "Drafts"',
            b'() "/" "Archive"',
            b'() "/" "Outbox"',
        ]
        roles = {f.name: f.role for f in parse_list_response(lines)}
        self.assertEqual(roles["Sent Items"], "sent")
        self.assertEqual(roles["Deleted Items"], "trash")
        self.assertEqual(roles["Junk Email"], "junk")
        self.assertEqual(roles["Archive"], "archive")
        self.assertEqual(roles["Outbox"], "other")

    def test_more_localized_names(self):
        from qmaildesk.folders import parse_list_response

        lines = [
            b'() "/" "Gesendete Elemente"',
            b'() "/" "Gel\xc3\xb6schte Elemente"',
            b'() "/" "Junk-E-Mail"',
            b'() "/" "\xc3\x89l\xc3\xa9ments envoy\xc3\xa9s"',
            b'() "/" "Correo no deseado"',
            b'() "/" "Posta eliminata"',
            b'() "/" "Verzonden items"',
        ]
        roles = {f.name: f.role for f in parse_list_response(lines)}
        self.assertEqual(roles["Gesendete Elemente"], "sent")
        self.assertEqual(roles["Gelöschte Elemente"], "trash")
        self.assertEqual(roles["Junk-E-Mail"], "junk")
        self.assertEqual(roles["Éléments envoyés"], "sent")
        self.assertEqual(roles["Correo no deseado"], "junk")
        self.assertEqual(roles["Posta eliminata"], "trash")
        self.assertEqual(roles["Verzonden items"], "sent")

    def test_localized_names(self):
        from qmaildesk.folders import parse_list_response
        from qmaildesk.imap_utf7 import encode

        names = ["已发送", "草稿箱", "已删除", "垃圾邮件", "星标邮件"]
        lines = [b'() "/" "INBOX"'] + [
            b'() "/" "' + encode(name).encode("ascii") + b'"' for name in names
        ]
        roles = {f.name: f.role for f in parse_list_response(lines)}
        self.assertIn("已发送", roles)
        self.assertEqual(roles["已发送"], "sent")
        self.assertEqual(roles["草稿箱"], "drafts")
        self.assertEqual(roles["已删除"], "trash")
        self.assertEqual(roles["垃圾邮件"], "junk")
        self.assertEqual(roles["星标邮件"], "flagged")

    def test_flag_wins_over_name(self):
        from qmaildesk.folders import parse_list_response

        folders = parse_list_response([b'(\\Sent) "/" "Whatever"'])
        self.assertEqual(folders[0].role, "sent")

    def test_find_trash_falls_back_to_name(self):
        from qmaildesk.folders import find_trash, parse_list_response

        folders = parse_list_response(
            [b'() "/" "INBOX"', b'() "/" "Papierkorb"']
        )
        trash = find_trash(folders)
        self.assertIsNotNone(trash)
        self.assertEqual(trash.name, "Papierkorb")

    def test_delimiter_nil_and_bad_literal(self):
        from qmaildesk.folders import parse_list_line

        folder = parse_list_line(b'(\\HasNoChildren) NIL "INBOX"')
        self.assertIsNotNone(folder)
        self.assertEqual(folder.delimiter, "")
        self.assertIsNone(parse_list_line(b'(\\HasNoChildren) "/" {12}'))
        self.assertIsNone(parse_list_line(b"garbage"))


if __name__ == "__main__":
    unittest.main()
