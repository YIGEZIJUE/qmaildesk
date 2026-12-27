"""HTML compatibility helpers for the reading pane.

Qt's rich-text engine implements a useful subset of HTML4/CSS2.1, but modern
newsletters often rely on flexbox, grid, media queries and fixed pixel widths.
The helpers in this module:

* strip or downgrade CSS constructs Qt cannot render, so the remaining content
  is visible instead of being squeezed into one column;
* clamp very wide tables/images for the reading pane;
* build a standalone, self-contained document for "open in browser", where the
  real browser engine can render the original layout at full fidelity.
"""

from __future__ import annotations

import base64
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote

from .mail_utils import normalise_cid

_BLOCKED_IMAGE = "blocked-image://remote"
_TRANSPARENT_GIF = (
    "data:image/gif;base64,"
    "R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="
)

# Properties that Qt either ignores or which actively break its layout engine.
_DROP_PROPERTIES = {
    "position",
    "top",
    "right",
    "bottom",
    "left",
    "z-index",
    "transform",
    "transform-origin",
    "transition",
    "transition-property",
    "transition-duration",
    "transition-delay",
    "animation",
    "animation-name",
    "animation-duration",
    "animation-delay",
    "animation-iteration-count",
    "box-shadow",
    "border-radius",
    "border-top-left-radius",
    "border-top-right-radius",
    "border-bottom-left-radius",
    "border-bottom-right-radius",
    "background-image",
    "background-size",
    "background-position",
    "background-repeat",
    "background-attachment",
    "filter",
    "backdrop-filter",
    "clip-path",
    "object-fit",
    "object-position",
    "aspect-ratio",
    "gap",
    "row-gap",
    "column-gap",
    "grid",
    "grid-template",
    "grid-template-columns",
    "grid-template-rows",
    "grid-column",
    "grid-row",
    "grid-area",
    "flex",
    "flex-basis",
    "flex-direction",
    "flex-flow",
    "flex-grow",
    "flex-shrink",
    "flex-wrap",
    "justify-content",
    "justify-items",
    "align-content",
    "align-items",
    "align-self",
    "order",
    "inset",
}

_FLEX_VALUES = {"flex", "inline-flex", "grid", "inline-grid"}
_MAX_QT_WIDTH = 760

_QT_CSS = """
html, body { background: #ffffff; color: #263442; }
body {
    overflow-wrap: break-word;
    word-wrap: break-word;
}
img { max-width: 100% !important; height: auto !important; }
table { max-width: 100% !important; }
td, th { word-break: break-word; }
pre, code { white-space: pre-wrap; }
"""

_BROWSER_CSS = """
html { background: #eef1f5; color-scheme: light; }
body {
    box-sizing: border-box;
    max-width: 980px;
    margin: 0 auto;
    padding: 26px 30px;
    background: #ffffff;
    color: #222222;
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    line-height: 1.55;
    overflow-wrap: break-word;
    word-wrap: break-word;
}
img { max-width: 100%; height: auto; }
table { max-width: 100%; }
td, th { word-break: break-word; }
a { color: #0b63b6; }
pre, code { white-space: pre-wrap; }
"""


def _split_declarations(body: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote = ""
    parens = 0
    for char in body:
        if quote:
            current.append(char)
            if char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
            current.append(char)
        elif char == "(":
            parens += 1
            current.append(char)
        elif char == ")":
            parens = max(0, parens - 1)
            current.append(char)
        elif char == ";" and parens == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if current:
        parts.append("".join(current))
    return parts


def _clean_declarations(body: str, *, for_qt: bool) -> str:
    kept: list[str] = []
    for declaration in _split_declarations(body):
        if ":" not in declaration:
            continue
        name, value = declaration.split(":", 1)
        name = name.strip().lower()
        value = value.strip()
        if not name or not value or name.startswith("--"):
            continue
        if name in _DROP_PROPERTIES:
            continue
        if name == "display" and value.lower().replace(" ", "") in _FLEX_VALUES:
            value = "block"
        if for_qt:
            if name in {"width", "min-width"}:
                match = re.fullmatch(r"(\d{3,})px", value, re.IGNORECASE)
                if match and int(match.group(1)) > _MAX_QT_WIDTH:
                    if name == "width":
                        kept.append("max-width: 100%")
                    continue
            if name == "white-space" and value.lower() in {"nowrap", "pre"}:
                value = "normal" if value.lower() == "nowrap" else "pre-wrap"
        kept.append(f"{name}: {value}")
    return "; ".join(kept) + (";" if kept else "")


def _strip_at_rules(css: str) -> str:
    pattern = re.compile(r"@(media|supports|font-face|keyframes)\b", re.IGNORECASE)
    output: list[str] = []
    index = 0
    while True:
        match = pattern.search(css, index)
        if match is None:
            output.append(css[index:])
            break
        output.append(css[index : match.start()])
        brace = css.find("{", match.end())
        if brace < 0:
            break
        depth = 0
        quote = ""
        cursor = brace
        while cursor < len(css):
            char = css[cursor]
            if quote:
                if char == "\\":
                    cursor += 2
                    continue
                if char == quote:
                    quote = ""
            elif char in {'"', "'"}:
                quote = char
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    cursor += 1
                    break
            cursor += 1
        index = cursor
    return "".join(output)


def _clean_css(css: str, *, for_qt: bool) -> str:
    css = _strip_at_rules(css)

    def replace_rule(match: re.Match[str]) -> str:
        selector = match.group(1).strip()
        body = match.group(2)
        cleaned = _clean_declarations(body, for_qt=for_qt)
        if not cleaned:
            return ""
        return f"{selector} {{ {cleaned} }}"

    return re.sub(r"([^{}]+)\{([^{}]*)\}", replace_rule, css)


def _clean_style_attribute(value: str) -> str:
    return _clean_declarations(value, for_qt=True)


def _clean_html(html: str, *, for_qt: bool) -> str:
    def style_block(match: re.Match[str]) -> str:
        cleaned = _clean_css(match.group(2), for_qt=for_qt)
        if not cleaned.strip():
            return ""
        return f"<style{match.group(1)}>{cleaned}</style>"

    html = re.sub(
        r"(?is)<style([^>]*)>(.*?)</style>", style_block, html
    )

    def style_attr(match: re.Match[str]) -> str:
        cleaned = _clean_style_attribute(match.group(2))
        if not cleaned:
            return ""
        return f'style="{cleaned}"'

    html = re.sub(
        r'(?is)\bstyle\s*=\s*(["\'])(.*?)\1',
        style_attr,
        html,
    )

    def width_attr(match: re.Match[str]) -> str:
        if not for_qt:
            return match.group(0)
        value = int(match.group(2))
        if value > _MAX_QT_WIDTH:
            return 'width="100%"'
        return match.group(0)

    html = re.sub(
        r'(?is)\b(width)\s*=\s*["\'](\d{3,})["\']', width_attr, html
    )
    return html


def prepare_email_html(html: str, *, for_browser: bool = False) -> str:
    """Return a document with Qt-hostile CSS removed or downgraded.

    Browser previews keep the sanitized email markup untouched so the real
    engine can use flexbox/grid and other modern CSS; only the Qt reading pane
    needs the compatibility downgrades.
    """
    cleaned = (html or "") if for_browser else _clean_html(html or "", for_qt=True)
    extra = _BROWSER_CSS if for_browser else _QT_CSS
    style = f'<style id="qmaildesk-render-compat">{extra}</style>'
    if for_browser:
        style = '<base target="_blank">' + style
    if re.search(r"(?i)</head\s*>", cleaned):
        return re.sub(r"(?i)</head\s*>", style + "</head>", cleaned, count=1)
    if re.search(r"(?i)<body[^>]*>", cleaned):
        return re.sub(
            r"(?i)(<body[^>]*>)", r"\1" + style, cleaned, count=1
        )
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        + style
        + "</head><body>"
        + cleaned
        + "</body></html>"
    )


def _image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    head = data[:200].lstrip().lower()
    if head.startswith(b"<svg") or head.startswith(b"<?xml"):
        return "image/svg+xml"
    return "image/png"


def embed_inline_images(html: str, inline_images: dict[str, bytes] | None) -> str:
    """Replace ``cid:`` image sources with data URIs for standalone previews."""
    mapping = {
        normalise_cid(cid).casefold(): data
        for cid, data in (inline_images or {}).items()
        if data
    }
    if not mapping:
        return html.replace(_BLOCKED_IMAGE, _TRANSPARENT_GIF)

    def replace(match: re.Match[str]) -> str:
        cid = unquote(match.group(2)).casefold()
        data = mapping.get(cid) or mapping.get(normalise_cid(cid).casefold())
        if not data:
            return match.group(0)
        encoded = base64.b64encode(data).decode("ascii")
        return f"{match.group(1)}data:{_image_mime(data)};base64,{encoded}{match.group(3)}"

    html = re.sub(
        r'(?is)(\bsrc\s*=\s*["\'])cid:([^"\']+)(["\'])',
        replace,
        html,
    )
    return html.replace(_BLOCKED_IMAGE, _TRANSPARENT_GIF)


def build_preview_html(html: str, inline_images: dict[str, bytes] | None) -> str:
    """Return a self-contained document suitable for a real browser."""
    return embed_inline_images(
        prepare_email_html(html, for_browser=True), inline_images
    )


def preview_directory() -> Path:
    return Path(tempfile.gettempdir()) / "QMailDesk" / "previews"


def cleanup_preview_files(
    max_age_seconds: int = 24 * 60 * 60, folder: Path | None = None
) -> int:
    """Delete browser-preview HTML files, returning how many were removed."""
    target = Path(folder) if folder is not None else preview_directory()
    removed = 0
    cutoff = time.time() - max(0, int(max_age_seconds))
    try:
        for old in target.glob("mail-*.html"):
            try:
                if old.stat().st_mtime >= cutoff and max_age_seconds > 0:
                    continue
                old.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
    except OSError:
        pass
    return removed
