from __future__ import annotations

import unittest
from unittest import mock

from qmaildesk import autoconfig

SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<clientConfig version="1.1">
  <emailProvider id="example.com">
    <domain>example.com</domain>
    <displayName>Example Mail</displayName>
    <incomingServer type="imap">
      <hostname>imap.example.com</hostname>
      <port>993</port>
      <socketType>SSL</socketType>
      <username>%EMAILADDRESS%</username>
      <authentication>password-cleartext</authentication>
    </incomingServer>
    <outgoingServer type="smtp">
      <hostname>smtp.example.com</hostname>
      <port>587</port>
      <socketType>STARTTLS</socketType>
      <username>%EMAILLOCALPART%</username>
      <authentication>password-cleartext</authentication>
    </outgoingServer>
  </emailProvider>
</clientConfig>
"""


class AutoconfigTests(unittest.TestCase):
    def test_parse_sample(self):
        found = autoconfig._parse_document(SAMPLE, "user@example.com", "test")
        self.assertIsNotNone(found)
        self.assertEqual(found.imap.host, "imap.example.com")
        self.assertEqual(found.imap.port, 993)
        self.assertEqual(found.imap.security, "ssl")
        self.assertEqual(found.smtp.host, "smtp.example.com")
        self.assertEqual(found.smtp.port, 587)
        self.assertEqual(found.smtp.security, "starttls")
        self.assertEqual(found.username, "user@example.com")
        self.assertEqual(found.provider_name, "Example Mail")

    def test_local_part_substitution(self):
        xml = SAMPLE.replace(b"%EMAILADDRESS%", b"%EMAILLOCALPART%")
        found = autoconfig._parse_document(xml, "alice@example.com", "test")
        self.assertEqual(found.username, "alice")

    def test_invalid_xml(self):
        self.assertIsNone(
            autoconfig._parse_document(b"<not xml", "a@b.com", "test")
        )
        self.assertIsNone(
            autoconfig._parse_document(b"<html></html>", "a@b.com", "test")
        )

    def test_missing_smtp(self):
        xml = SAMPLE[: SAMPLE.index(b"<outgoingServer")] + b"</emailProvider></clientConfig>"
        self.assertIsNone(
            autoconfig._parse_document(xml, "a@example.com", "test")
        )

    def test_candidate_urls_order(self):
        urls = autoconfig.candidate_urls("user@example.com")
        self.assertEqual(len(urls), 3)
        self.assertTrue(urls[0].startswith("https://autoconfig.example.com/"))
        self.assertIn(".well-known/autoconfig", urls[1])
        self.assertTrue(urls[2].startswith("https://autoconfig.thunderbird.net/"))
        self.assertIn("user%40example.com", urls[0])

    def test_discover_tries_until_success(self):
        calls = []

        def fake_fetch(url, deadline):
            calls.append(url)
            if "well-known" in url:
                return SAMPLE
            return None

        with mock.patch.object(autoconfig, "_fetch", side_effect=fake_fetch):
            found = autoconfig.discover("user@example.com", timeout=2)
        self.assertIsNotNone(found)
        self.assertIn(".well-known", found.source)
        self.assertEqual(len(calls), 2)

    def test_discover_gives_up(self):
        with mock.patch.object(autoconfig, "_fetch", return_value=None):
            self.assertIsNone(autoconfig.discover("user@example.com", timeout=2))
        self.assertIsNone(autoconfig.discover("not-an-address"))


if __name__ == "__main__":
    unittest.main()
