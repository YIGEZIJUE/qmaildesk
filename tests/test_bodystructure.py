from __future__ import annotations

import unittest

from qmaildesk import bodystructure


PLAIN = (
    '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 12 1 '
    "NIL NIL NIL NIL)"
)
HTML = (
    '("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 40 2 '
    "NIL NIL NIL NIL)"
)
PDF = (
    '("APPLICATION" "PDF" ("NAME" "report.pdf") NIL NIL "BASE64" 1000 NIL '
    '("ATTACHMENT" ("FILENAME" "report.pdf")) NIL NIL)'
)
LOGO = (
    '("IMAGE" "PNG" ("NAME" "logo.png") "<logo@example>" NIL "BASE64" 100 NIL '
    '("INLINE" ("FILENAME" "logo.png")) NIL NIL)'
)

ALTERNATIVE = (
    "(" + PLAIN + HTML + ' "ALTERNATIVE" ("BOUNDARY" "alt-boundary") NIL NIL NIL)'
)
MIXED_WITH_PDF = (
    "(" + ALTERNATIVE + PDF + ' "MIXED" ("BOUNDARY" "mix-boundary") NIL NIL NIL)'
)
RELATED_INLINE = (
    "(" + HTML + LOGO + ' "RELATED" ("BOUNDARY" "rel-boundary") NIL NIL NIL)'
)


def parse_struct(text: str):
    value, _ = bodystructure._parse_value(text.encode("ascii"), 0)
    root = bodystructure.parse(value)
    assert root is not None
    return root


class BodyStructureTests(unittest.TestCase):
    def test_extract_from_meta(self):
        meta = (
            b"1 (UID 7 FLAGS (\\Seen) RFC822.SIZE 9000 BODYSTRUCTURE "
            + ALTERNATIVE.encode("ascii")
            + b")"
        )
        value = bodystructure.extract_from_meta(meta)
        self.assertIsNotNone(value)
        root = bodystructure.parse(value)
        self.assertIsNotNone(root)
        self.assertEqual(root.maintype, "MULTIPART")

    def test_missing_or_broken_structure(self):
        self.assertIsNone(bodystructure.extract_from_meta(b"1 (UID 1 FLAGS ())"))
        self.assertIsNone(
            bodystructure.extract_from_meta(b'1 (BODYSTRUCTURE (("TEXT"')
        )
        self.assertIsNone(bodystructure.parse("not a list"))

    def test_alternative_paths_and_body_choice(self):
        root = parse_struct(ALTERNATIVE)
        html, plain = bodystructure.select_body_parts(root)
        self.assertEqual(plain.path, "1")
        self.assertEqual(html.path, "2")
        self.assertEqual(html.encoding, "QUOTED-PRINTABLE")
        self.assertEqual(html.charset, "UTF-8")
        self.assertEqual(html.size, 40)

    def test_nested_alternative_and_attachment(self):
        root = parse_struct(MIXED_WITH_PDF)
        html, plain = bodystructure.select_body_parts(root)
        self.assertEqual(plain.path, "1.1")
        self.assertEqual(html.path, "1.2")
        attachments = bodystructure.attachment_parts(root)
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].path, "2")
        self.assertEqual(attachments[0].filename, "report.pdf")
        self.assertEqual(attachments[0].content_type, "application/pdf")
        self.assertEqual(attachments[0].size, 1000)
        self.assertTrue(attachments[0].is_attachment)

    def test_inline_image_is_not_attachment(self):
        root = parse_struct(RELATED_INLINE)
        images = bodystructure.inline_image_parts(root)
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0].path, "2")
        self.assertEqual(images[0].content_id, "logo@example")
        self.assertEqual(bodystructure.attachment_parts(root), [])

    def test_image_without_cid_is_attachment(self):
        image = (
            '("IMAGE" "JPEG" ("NAME" "photo.jpg") NIL NIL "BASE64" 500 NIL '
            "NIL NIL NIL)"
        )
        structure = "(" + HTML + image + ' "MIXED" ("BOUNDARY" "b") NIL NIL NIL)'
        root = parse_struct(structure)
        self.assertEqual(bodystructure.inline_image_parts(root), [])
        attachments = bodystructure.attachment_parts(root)
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].filename, "photo.jpg")

    def test_message_rfc822_is_attachment(self):
        embedded = (
            '("MESSAGE" "RFC822" NIL NIL NIL "7BIT" 500 NIL NIL NIL NIL)'
        )
        structure = "(" + PLAIN + embedded + ' "MIXED" ("BOUNDARY" "b") NIL NIL NIL)'
        root = parse_struct(structure)
        attachments = bodystructure.attachment_parts(root)
        self.assertEqual(len(attachments), 1)
        self.assertTrue(attachments[0].is_attachment)
        self.assertEqual(attachments[0].path, "2")


if __name__ == "__main__":
    unittest.main()
