from __future__ import annotations

import unittest
import urllib.error
import urllib.request

from qmaildesk.preview_server import PreviewServer


class PreviewServerTests(unittest.TestCase):
    def test_serves_sanitized_html_from_loopback_memory(self):
        server = PreviewServer(
            "<!DOCTYPE html><html><body><p>preview body</p></body></html>",
            ttl_seconds=30,
        ).start()
        try:
            self.assertTrue(server.url.startswith("http://127.0.0.1:"))
            with urllib.request.urlopen(server.url, timeout=5) as response:
                body = response.read().decode("utf-8")
                self.assertIn("preview body", body)
                self.assertIn("no-store", response.headers["Cache-Control"])
                self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])
                self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
            wrong = f"http://127.0.0.1:{server.port}/preview/wrong-token/"
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(wrong, timeout=5)
            self.assertEqual(caught.exception.code, 404)
        finally:
            server.stop()

    def test_stopped_server_is_no_longer_reachable(self):
        server = PreviewServer("<html><body>temporary</body></html>", ttl_seconds=30).start()
        url = server.url
        server.stop()
        with self.assertRaises((urllib.error.URLError, ConnectionError, TimeoutError)):
            urllib.request.urlopen(url, timeout=1)


if __name__ == "__main__":
    unittest.main()
