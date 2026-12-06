from __future__ import annotations

import unittest

from qmaildesk.imap_session import MailSession
from qmaildesk.models import Account, ServerSettings

HTML_STRUCTURE = (
    '("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "BASE64" 40 2 '
    "NIL NIL NIL NIL)"
)
HTML_STRUCTURE_BIG = (
    '("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "BASE64" 5000000 2 '
    "NIL NIL NIL NIL)"
)


class FakeIMAP:
    def __init__(self, structure: str, include_structure: bool = True):
        self.structure = structure
        self.include_structure = include_structure
        self.commands: list[tuple[str, tuple]] = []

    def uid(self, command, *args):
        self.commands.append((command, args))
        query = args[-1] if args else ""
        if "BODYSTRUCTURE" in query and "BODY.PEEK" not in query:
            line = (
                b"1 (UID 5 FLAGS (\\Seen) RFC822.SIZE 5000000 "
                + (
                    b"BODYSTRUCTURE " + self.structure.encode("utf-8")
                    if self.include_structure
                    else b"RFC822.SIZE 5000000"
                )
                + b")"
            )
            return "OK", [line]
        header = b"Subject: partial test\r\nFrom: a@example.com\r\n\r\n"
        html = b"PGh0bWw+PGJvZHk+cGFydGlhbDwvYm9keT48L2h0bWw+"
        truncated = "<0." in query
        section_meta = b"1 (UID 5 BODY[1]<0> {40}" if truncated else b"1 (UID 5 BODY[1] {40}"
        return "OK", [
            (b"1 (UID 5 BODY[HEADER] {43}", header),
            (section_meta, html),
        ]


def make_session(fake: FakeIMAP) -> MailSession:
    account = Account(
        email="test@example.com",
        imap=ServerSettings("imap.example.com", 993, "ssl"),
        smtp=ServerSettings("smtp.example.com", 465, "ssl"),
    )
    session = MailSession(account, "secret")
    session._imap = fake  # type: ignore[assignment]
    return session


class PartialFetchTests(unittest.TestCase):
    def test_fetches_header_and_body_only(self):
        fake = FakeIMAP(HTML_STRUCTURE)
        session = make_session(fake)
        result = session.fetch_partial(5)
        self.assertIsNotNone(result)
        self.assertEqual(result.header, b"Subject: partial test\r\nFrom: a@example.com\r\n\r\n")
        self.assertIn("1", result.sections)
        self.assertIn("\\Seen", result.flags)
        self.assertEqual(result.size, 5000000)
        self.assertEqual(result.truncated, set())
        section_command = str(fake.commands[-1][1][-1])
        self.assertIn("BODY.PEEK[HEADER]", section_command)
        self.assertIn("BODY.PEEK[1]", section_command)

    def test_truncates_large_body(self):
        fake = FakeIMAP(HTML_STRUCTURE_BIG)
        session = make_session(fake)
        result = session.fetch_partial(5)
        self.assertIsNotNone(result)
        self.assertIn("1", result.truncated)
        section_command = str(fake.commands[-1][1][-1])
        self.assertIn("<0.2097152>", section_command)

    def test_falls_back_without_bodystructure(self):
        fake = FakeIMAP(HTML_STRUCTURE, include_structure=False)
        session = make_session(fake)
        self.assertIsNone(session.fetch_partial(5))
        # Only the structure query was attempted.
        self.assertEqual(len(fake.commands), 1)

    def test_falls_back_when_section_missing(self):
        class Missing(FakeIMAP):
            def uid(self, command, *args):
                query = args[-1] if args else ""
                if "BODYSTRUCTURE" in query and "BODY.PEEK" not in query:
                    return "OK", [
                        b"1 (UID 5 RFC822.SIZE 500 BODYSTRUCTURE "
                        + HTML_STRUCTURE.encode("utf-8")
                        + b")"
                    ]
                return "OK", [(b"1 (UID 5 BODY[HEADER] {5}", b"a: b\n")]

        session = make_session(Missing(HTML_STRUCTURE))
        self.assertIsNone(session.fetch_partial(5))


if __name__ == "__main__":
    unittest.main()
