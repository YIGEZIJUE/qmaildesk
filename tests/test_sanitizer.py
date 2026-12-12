from __future__ import annotations

import unittest

from qmaildesk.sanitizer import (
    html_to_text,
    plain_to_html,
    sanitize_email_html,
    sanitize_css,
)


class SanitizerTests(unittest.TestCase):
    def test_script_and_handlers_removed(self):
        raw = (
            '<p onclick="steal()">Hello &amp; welcome</p>'
            "<script>alert('x')</script>"
            '<img src="cid:logo@example" onerror="alert(1)">'
            '<a href="javascript:alert(2)">click</a>'
        )
        result = sanitize_email_html(raw)
        self.assertNotIn("<script", result.html)
        self.assertNotIn("onclick", result.html)
        self.assertNotIn("onerror", result.html)
        self.assertNotIn("javascript:", result.html)
        self.assertIn("Hello &amp; welcome", result.html)
        self.assertIn("cid:logo@example", result.html)

    def test_remote_images_blocked_by_default(self):
        raw = '<p>x</p><img src="https://tracker.example/pixel.gif" width="1">'
        result = sanitize_email_html(raw)
        self.assertEqual(result.blocked_images, 1)
        self.assertTrue(
            any("tracker.example" in url for url in result.remote_images)
        )
        self.assertNotIn('src="https://tracker.example', result.html)
        self.assertIn("blocked-image", result.html)

    def test_remote_images_can_be_allowed(self):
        raw = '<img src="https://cdn.example/picture.png">'
        result = sanitize_email_html(raw, allow_remote=True)
        self.assertEqual(result.blocked_images, 0)
        self.assertIn('src="https://cdn.example/picture.png"', result.html)

    def test_css_is_restricted(self):
        css = "p { color: red; background: url(https://evil.example/x); } @import 'x';"
        cleaned = sanitize_css(css)
        self.assertNotIn("url(", cleaned.lower())
        self.assertNotIn("@import", cleaned.lower())
        raw = '<style>body{background:url(https://evil.example/x)}</style><p>ok</p>'
        result = sanitize_email_html(raw)
        self.assertNotIn("evil.example", result.html)

    def test_unsafe_schemes_removed(self):
        raw = (
            '<a href="file:///C:/Windows/win.ini">file</a>'
            '<img src="data:image/png;base64,AAAA">'
            '<img src="//example.com/x.png">'
        )
        result = sanitize_email_html(raw)
        self.assertNotIn("file:", result.html)
        self.assertNotIn("data:image", result.html)
        self.assertNotIn("//example.com", result.html)

    def test_head_styles_and_tables_are_kept(self):
        raw = (
            "<html><head><style>p{color:#333}</style></head>"
            "<body><table><tr><td>A</td></tr></table></body></html>"
        )
        result = sanitize_email_html(raw)
        self.assertIn("p{color:#333}", result.html)
        self.assertIn("<table>", result.html)

    def test_html_to_text(self):
        raw = "<p>Hello <b>world</b></p><p>Second&nbsp;line</p><script>x</script>"
        text = html_to_text(raw)
        self.assertIn("Hello world", text)
        self.assertIn("Second", text)
        self.assertNotIn("x", text)

    def test_plain_to_html_escapes(self):
        self.assertIn("&lt;b&gt;", plain_to_html("<b>x</b>"))
        self.assertIn("<br>", plain_to_html("a\nb"))


if __name__ == "__main__":
    unittest.main()
