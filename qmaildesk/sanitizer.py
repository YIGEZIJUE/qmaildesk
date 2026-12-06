"""A deliberately conservative HTML sanitiser for e-mail bodies.

Qt's rich-text engine does not run JavaScript, but mail HTML can still contain
remote tracking pixels, unsafe URL schemes and hostile CSS.  Everything shown
in the reading pane passes through here first.  Remote images are replaced by
a transparent resource unless the user explicitly asks to load them.
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Optional

MAX_HTML_CHARS = 4_000_000

_ALLOWED_TAGS = {
    "a",
    "abbr",
    "address",
    "article",
    "aside",
    "b",
    "blockquote",
    "br",
    "caption",
    "center",
    "cite",
    "code",
    "col",
    "colgroup",
    "dd",
    "del",
    "details",
    "dfn",
    "div",
    "dl",
    "dt",
    "em",
    "figcaption",
    "figure",
    "font",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "i",
    "img",
    "ins",
    "kbd",
    "li",
    "main",
    "mark",
    "ol",
    "p",
    "pre",
    "q",
    "s",
    "samp",
    "section",
    "small",
    "span",
    "strike",
    "strong",
    "sub",
    "summary",
    "sup",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "tt",
    "u",
    "ul",
    "var",
}

_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

_DROP_CONTENT_TAGS = {
    "script",
    "iframe",
    "object",
    "embed",
    "noscript",
    "template",
    "svg",
    "canvas",
    "video",
    "audio",
    "title",
    "applet",
}

_GLOBAL_ATTRS = {
    "title",
    "class",
    "id",
    "style",
    "dir",
    "lang",
    "align",
    "valign",
    "width",
    "height",
    "bgcolor",
    "color",
    "face",
    "size",
    "border",
    "cellpadding",
    "cellspacing",
    "colspan",
    "rowspan",
    "nowrap",
    "start",
    "type",
    "value",
    "alt",
    "hspace",
    "vspace",
}

_DIMENSION_RE = re.compile(r"^\s*(\d{1,4})(?:px)?\s*$", re.IGNORECASE)
_PERCENT_RE = re.compile(r"^\s*(\d{1,3})%\s*$")
_COLOR_RE = re.compile(r"^[#a-zA-Z0-9(),.%\s-]{1,48}$")
_SAFE_SCHEMES = ("http://", "https://", "mailto:")
_BLOCKED_SRC = "blocked-image://remote"
_MAX_CSS_CHARS = 100_000


@dataclass
class SanitizeResult:
    html: str
    blocked_images: int = 0
    remote_images: list[str] = field(default_factory=list)
    truncated: bool = False


def sanitize_css(css: str) -> str:
    if not css:
        return ""
    text = str(css)
    text = re.sub(r"(?is)@import\s+[^;]+;?", "", text)
    text = re.sub(r"(?is)@charset\s+[^;]+;?", "", text)
    text = re.sub(r"(?is)expression\s*\([^)]*\)", "", text)
    text = re.sub(r"(?is)url\s*\([^)]*\)", "none", text)
    text = re.sub(r"(?is)behavior\s*:[^;}]+", "", text)
    text = re.sub(r"(?is)-moz-binding\s*:[^;}]+", "", text)
    text = re.sub(r"(?is)position\s*:[^;}]+", "", text)
    text = re.sub(r"(?is)javascript\s*:", "", text)
    text = text.replace("</style", "< /style").replace("<", "").replace(">", "")
    return text[:_MAX_CSS_CHARS]


def _clean_url(value: str) -> str:
    return re.sub(r"[\x00-\x20\x7f]+", "", str(value or "")).strip()


def _safe_link(value: str) -> Optional[str]:
    candidate = _clean_url(value)
    lower = candidate.lower()
    if lower.startswith(_SAFE_SCHEMES):
        return candidate
    if candidate.startswith("#"):
        return candidate
    return None


def _safe_image(value: str, allow_remote: bool) -> tuple[Optional[str], bool, Optional[str]]:
    candidate = _clean_url(value)
    lower = candidate.lower()
    if lower.startswith("cid:"):
        return candidate, False, None
    if lower.startswith(("http://", "https://")):
        if allow_remote:
            return candidate, False, candidate
        return _BLOCKED_SRC, True, candidate
    return None, False, None


def _safe_dimension(value: str) -> Optional[str]:
    text = str(value).strip()
    match = _DIMENSION_RE.match(text)
    if match:
        number = int(match.group(1))
        if 0 < number <= 4096:
            return str(number)
        return None
    match = _PERCENT_RE.match(text)
    if match:
        number = int(match.group(1))
        if 0 < number <= 100:
            return f"{number}%"
    return None


def _attrs_for(tag: str, attrs, allow_remote: bool):
    result: list[tuple[str, str]] = []
    remote_seen: list[str] = []
    blocked = 0
    seen: set[str] = set()
    for raw_name, raw_value in attrs:
        name = (raw_name or "").strip().lower()
        if not name or name in seen:
            continue
        if name.startswith("on") or name in {
            "srcset",
            "background",
            "poster",
            "formaction",
            "ping",
            "xmlns",
            "href",
            "src",
        }:
            if name not in {"href", "src"}:
                continue
        value = "" if raw_value is None else str(raw_value)
        if name == "href" and tag == "a":
            safe = _safe_link(value)
            if safe:
                result.append(("href", safe))
                seen.add(name)
            continue
        if name == "src" and tag == "img":
            safe, was_blocked, remote_url = _safe_image(value, allow_remote)
            if was_blocked:
                blocked += 1
            if remote_url and remote_url not in remote_seen:
                remote_seen.append(remote_url)
            if safe:
                result.append(("src", safe))
                seen.add(name)
            continue
        if name.startswith("data-") or name.startswith("aria-"):
            continue
        if name not in _GLOBAL_ATTRS:
            continue
        if name == "style":
            cleaned = sanitize_css(value)
            if cleaned:
                result.append((name, cleaned))
                seen.add(name)
            continue
        if name in {"width", "height"}:
            cleaned = _safe_dimension(value)
            if cleaned:
                result.append((name, cleaned))
                seen.add(name)
            continue
        if name in {"colspan", "rowspan", "border", "cellpadding", "cellspacing", "start", "size", "value", "hspace", "vspace"}:
            if re.fullmatch(r"\s*\d{1,3}%?\s*", value):
                result.append((name, value.strip()))
                seen.add(name)
            continue
        if name in {"bgcolor", "color"}:
            if _COLOR_RE.fullmatch(value.strip()):
                result.append((name, value.strip()))
                seen.add(name)
            continue
        if name == "nowrap":
            result.append((name, name))
            seen.add(name)
            continue
        if name == "type" and tag in {"ol", "ul", "li"}:
            if re.fullmatch(r"[1aAiI]", value.strip()):
                result.append((name, value.strip()))
                seen.add(name)
            continue
        if name == "align" and tag in {"td", "th", "table", "p", "div", "img"}:
            if value.strip().lower() in {"left", "right", "center", "justify"}:
                result.append((name, value.strip().lower()))
                seen.add(name)
            continue
        result.append((name, value))
        seen.add(name)
    return result, blocked, remote_seen


class _Sanitizer(HTMLParser):
    def __init__(self, allow_remote: bool):
        super().__init__(convert_charrefs=True)
        self.allow_remote = allow_remote
        self.out: list[str] = []
        self.stack: list[str] = []
        self.blocked_images = 0
        self.remote_images: list[str] = []
        self._drop_tag: Optional[str] = None
        self._drop_depth = 0
        self._in_style = False
        self._style_buffer: list[str] = []

    # -------------------------------------------------------------- callbacks
    def handle_starttag(self, tag: str, attrs):
        tag = tag.lower()
        if self._drop_tag:
            if tag == self._drop_tag:
                self._drop_depth += 1
            return
        if tag in _DROP_CONTENT_TAGS:
            self._drop_tag = tag
            self._drop_depth = 1
            return
        if tag == "style":
            self._in_style = True
            self._style_buffer = []
            return
        if tag not in _ALLOWED_TAGS:
            return
        clean_attrs, blocked, remote = _attrs_for(tag, attrs, self.allow_remote)
        self.blocked_images += blocked
        for url in remote:
            if url not in self.remote_images:
                self.remote_images.append(url)
        attr_text = "".join(
            f' {name}="{html_lib.escape(value, quote=True)}"' for name, value in clean_attrs
        )
        if tag in _VOID_TAGS:
            self.out.append(f"<{tag}{attr_text}>")
            return
        self.out.append(f"<{tag}{attr_text}>")
        self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs):
        tag = tag.lower()
        if self._drop_tag:
            return
        if tag in _DROP_CONTENT_TAGS:
            return
        if tag == "style":
            return
        if tag not in _ALLOWED_TAGS:
            return
        clean_attrs, blocked, remote = _attrs_for(tag, attrs, self.allow_remote)
        self.blocked_images += blocked
        for url in remote:
            if url not in self.remote_images:
                self.remote_images.append(url)
        attr_text = "".join(
            f' {name}="{html_lib.escape(value, quote=True)}"' for name, value in clean_attrs
        )
        self.out.append(f"<{tag}{attr_text}>")

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if self._drop_tag:
            if tag == self._drop_tag:
                self._drop_depth -= 1
                if self._drop_depth <= 0:
                    self._drop_tag = None
                    self._drop_depth = 0
            return
        if tag == "style" and self._in_style:
            self._in_style = False
            css = sanitize_css("".join(self._style_buffer))
            if css.strip():
                self.out.append(f'<style type="text/css">{css}</style>')
            self._style_buffer = []
            return
        if tag not in _ALLOWED_TAGS or tag in _VOID_TAGS:
            return
        if tag not in self.stack:
            return
        while self.stack:
            open_tag = self.stack.pop()
            self.out.append(f"</{open_tag}>")
            if open_tag == tag:
                break

    def handle_data(self, data: str):
        if self._drop_tag:
            return
        if self._in_style:
            self._style_buffer.append(data)
            return
        self.out.append(html_lib.escape(data, quote=False))

    def close(self):
        super().close()
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        if self._in_style:
            css = sanitize_css("".join(self._style_buffer))
            if css.strip():
                self.out.append(f'<style type="text/css">{css}</style>')
            self._in_style = False
            self._style_buffer = []


_WRAPPER_CSS = """
html, body { margin: 0; padding: 0; }
body {
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    font-size: 10.5pt;
    color: #263442;
    line-height: 1.58;
}
p { margin-top: 0; margin-bottom: 9px; }
a { color: #0f7bd1; text-decoration: none; }
blockquote {
    margin: 10px 0;
    padding-left: 12px;
    border-left: 3px solid #d9e2ec;
    color: #5d6d7e;
}
table { border-collapse: collapse; }
td, th { vertical-align: top; }
img { max-width: 100%; }
pre, code {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 9.5pt;
    white-space: pre-wrap;
}
pre { background: #f6f8fb; padding: 10px; }
hr { border: 0; border-top: 1px solid #e3e9f0; }
"""


def _wrap(body: str) -> str:
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<style>{_WRAPPER_CSS}</style></head><body>{body}</body></html>"
    )


def sanitize_email_html(
    raw_html: str, allow_remote: bool = False, wrap: bool = True
) -> SanitizeResult:
    """Return a Qt-safe HTML document and remote-image metadata."""
    raw = raw_html or ""
    truncated = len(raw) > MAX_HTML_CHARS
    if truncated:
        raw = raw[:MAX_HTML_CHARS]
    parser = _Sanitizer(allow_remote=allow_remote)
    try:
        parser.feed(raw)
        parser.close()
    except Exception:
        # HTMLParser is very forgiving, but a malformed document must never
        # prevent the reading pane from opening.  Show what was parsed.
        try:
            parser.close()
        except Exception:
            pass
    body = "".join(parser.out).strip()
    if not body:
        body = '<p style="color:#7b8a9b;">（这封邮件没有可显示的正文）</p>'
    elif truncated:
        body += '<p style="color:#a35f00;font-size:9pt;">（邮件正文过长，已截断显示。）</p>'
    document = _wrap(body) if wrap else body
    return SanitizeResult(
        html=document,
        blocked_images=parser.blocked_images,
        remote_images=parser.remote_images,
        truncated=truncated,
    )


class _TextExtractor(HTMLParser):
    _BLOCK = {
        "address",
        "article",
        "blockquote",
        "br",
        "div",
        "dl",
        "dt",
        "dd",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "li",
        "ol",
        "p",
        "pre",
        "table",
        "tr",
        "ul",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in {"script", "style", "head", "title"}:
            self._skip += 1
            return
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"script", "style", "head", "title"}:
            self._skip = max(0, self._skip - 1)
            return
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts).replace("\r\n", "\n").replace("\r", "\n")
        lines = [re.sub(r"[ \t\f\v]+", " ", line).strip() for line in raw.split("\n")]
        output: list[str] = []
        for line in lines:
            if line:
                output.append(line)
            elif output and output[-1] != "":
                output.append("")
        return "\n".join(output).strip()


def html_to_text(raw_html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw_html or "")
        parser.close()
    except Exception:
        pass
    return parser.text()


def plain_to_html(text: str) -> str:
    escaped = html_lib.escape(text or "")
    return escaped.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>\n")


def quote_plain_text(original: str, width: int = 76) -> str:
    """Quote a plain-text message with the familiar '>' markers."""
    lines = (original or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    quoted = []
    for line in lines:
        if not line.strip():
            quoted.append(">")
        else:
            quoted.append("> " + line)
    return "\n".join(quoted)
