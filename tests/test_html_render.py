from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from qmaildesk.html_render import (
    build_preview_html,
    cleanup_preview_files,
    embed_inline_images,
    prepare_email_html,
)

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2n1cAAAAASUVORK5CYII="
)


class HtmlRenderTests(unittest.TestCase):
    def test_qt_css_is_downgraded_and_widths_clamped(self):
        source = """
        <!DOCTYPE html><html><head><style>
        @media (max-width: 600px) { .col { display: flex; } }
        .hero { display: flex; gap: 20px; position: absolute; color: #123456; }
        .wide { width: 900px; min-width: 820px; }
        </style></head><body>
        <div class="hero" style="display: grid; box-shadow: 0 0 2px #000; color: #abcdef">
          <table width="900"><tr><td>Hello</td></tr></table>
        </div>
        </body></html>
        """
        prepared = prepare_email_html(source)
        self.assertNotIn("@media", prepared)
        self.assertNotIn("display: flex", prepared)
        self.assertNotIn("display: grid", prepared)
        self.assertNotIn("position:", prepared)
        self.assertNotIn("box-shadow", prepared)
        self.assertIn("color: #abcdef", prepared)
        self.assertIn("color: #123456", prepared)
        self.assertIn('width="100%"', prepared)
        self.assertIn("qmaildesk-render-compat", prepared)
        self.assertIn("background: #ffffff", prepared)

    def test_browser_preview_has_layout_container_and_base_target(self):
        prepared = prepare_email_html(
            '<html><head><style>.hero { display: flex; box-shadow: 0 0 2px #000; }</style></head>'
            "<body>Hi</body></html>",
            for_browser=True,
        )
        self.assertIn("<base target=\"_blank\">", prepared)
        self.assertIn("max-width: 980px", prepared)
        self.assertIn("padding: 26px 30px", prepared)
        self.assertIn("display: flex", prepared)
        self.assertIn("box-shadow", prepared)

    def test_inline_cid_images_are_embedded_as_data_uris(self):
        document = embed_inline_images(
            '<html><body><img src="cid:logo@example" alt="logo"></body></html>',
            {"<logo@example>": PNG},
        )
        self.assertNotIn("cid:", document)
        self.assertIn("data:image/png;base64,", document)

    def test_blocked_remote_images_become_transparent_placeholders(self):
        document = embed_inline_images(
            '<html><body><img src="blocked-image://remote"></body></html>', {}
        )
        self.assertNotIn("blocked-image://remote", document)
        self.assertIn("data:image/gif;base64,", document)

    def test_legacy_preview_files_can_be_purged(self):
        with tempfile.TemporaryDirectory() as folder:
            root_path = Path(folder)
            first = root_path / "mail-7-1.html"
            second = root_path / "unrelated.txt"
            first.write_text("<html>legacy preview</html>", encoding="utf-8")
            second.write_text("keep me", encoding="utf-8")
            self.assertEqual(cleanup_preview_files(max_age_seconds=0, folder=root_path), 1)
            self.assertFalse(first.exists())
            self.assertTrue(second.exists())

    def test_preview_is_self_contained(self):
        document = build_preview_html(
            '<html><body><img src="cid:chart@example"></body></html>',
            {"chart@example": PNG},
        )
        self.assertIn("data:image/png;base64,", document)
        self.assertIn("max-width: 980px", document)
        self.assertNotIn("cid:chart", document)


if __name__ == "__main__":
    unittest.main()
