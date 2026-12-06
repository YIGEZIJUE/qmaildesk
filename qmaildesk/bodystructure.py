"""Parser for IMAP ``BODYSTRUCTURE`` responses.

Large mails are dominated by attachments.  Instead of downloading the whole
RFC 822 message just to read the body, the client asks the server for the
structure, then fetches only the text parts (and a few small inline images).
This module turns the wire format into a small tree so the session layer can
pick those parts.

The grammar is the one from RFC 3501 section 7.4.2 with the RFC 2231
extensions used by real servers.  Only the fields the client needs are kept.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from email.header import decode_header
from typing import Optional
from urllib.parse import unquote

_NIL = {"nil", "none"}


@dataclass
class BodyPart:
    """One MIME part of a message as described by BODYSTRUCTURE."""

    path: str
    maintype: str = ""
    subtype: str = ""
    params: dict[str, str] = field(default_factory=dict)
    encoding: str = "7BIT"
    size: int = 0
    disposition: str = ""
    disposition_params: dict[str, str] = field(default_factory=dict)
    filename: str = ""
    content_id: str = ""
    is_multipart: bool = False
    is_message: bool = False
    children: list["BodyPart"] = field(default_factory=list)

    @property
    def content_type(self) -> str:
        if not self.maintype:
            return "application/octet-stream"
        return f"{self.maintype.lower()}/{self.subtype.lower() or 'octet-stream'}"

    @property
    def charset(self) -> str:
        return self.params.get("charset", "") or self.params.get("CHARSET", "")

    @property
    def is_text(self) -> bool:
        return self.maintype == "TEXT" and self.subtype in {"PLAIN", "HTML"}

    @property
    def is_attachment(self) -> bool:
        if self.disposition == "attachment":
            return True
        if self.maintype == "MESSAGE" and self.subtype == "RFC822":
            return True
        # A Content-ID means the part is embedded in the body; only an explicit
        # attachment disposition (handled above) makes it a downloadable file.
        if self.content_id:
            return False
        return bool(self.filename)

    @property
    def is_inline_image(self) -> bool:
        if self.maintype != "IMAGE" or self.is_attachment:
            return False
        return bool(self.content_id) or self.disposition == "inline"

    def leaves(self) -> list["BodyPart"]:
        if not self.children:
            return [self] if not self.is_multipart else []
        found: list[BodyPart] = []
        for child in self.children:
            found.extend(child.leaves())
        return found


class BodyStructureError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# S-expression tokenizer
# --------------------------------------------------------------------------- #
def _parse_value(data: bytes, index: int):
    length = len(data)
    while index < length and data[index] in b" \t\r\n":
        index += 1
    if index >= length:
        raise BodyStructureError("unexpected end of BODYSTRUCTURE")
    char = data[index]
    if char == 0x28:  # (
        index += 1
        items = []
        while True:
            while index < length and data[index] in b" \t\r\n":
                index += 1
            if index >= length:
                raise BodyStructureError("unclosed BODYSTRUCTURE list")
            if data[index] == 0x29:  # )
                return items, index + 1
            value, index = _parse_value(data, index)
            items.append(value)
    if char == 0x22:  # "
        index += 1
        buffer = bytearray()
        while index < length:
            byte = data[index]
            if byte == 0x5C and index + 1 < length:  # backslash escape
                buffer.append(data[index + 1])
                index += 2
                continue
            if byte == 0x22:
                return buffer.decode("utf-8", "replace"), index + 1
            buffer.append(byte)
            index += 1
        raise BodyStructureError("unclosed BODYSTRUCTURE string")
    if char == 0x7B:  # literal {n}
        close = data.find(b"}", index)
        if close < 0:
            raise BodyStructureError("bad BODYSTRUCTURE literal")
        try:
            size = int(data[index + 1 : close])
        except ValueError as exc:
            raise BodyStructureError("bad BODYSTRUCTURE literal size") from exc
        start = close + 1
        if data[start : start + 2] == b"\r\n":
            start += 2
        elif data[start : start + 1] == b"\n":
            start += 1
        end = start + size
        if end > length:
            raise BodyStructureError("short BODYSTRUCTURE literal")
        return data[start:end].decode("utf-8", "replace"), end
    start = index
    while index < length and data[index] not in b" \t\r\n()":
        index += 1
    if index == start:
        raise BodyStructureError("empty BODYSTRUCTURE atom")
    return data[start:index].decode("utf-8", "replace"), index


def extract_from_meta(meta: bytes) -> Optional[list]:
    """Extract the BODYSTRUCTURE value from one FETCH response line."""
    if not meta:
        return None
    upper = meta.upper()
    marker = upper.find(b"BODYSTRUCTURE")
    if marker < 0:
        return None
    start = meta.find(b"(", marker)
    if start < 0:
        return None
    try:
        value, _ = _parse_value(meta, start)
    except BodyStructureError:
        return None
    return value


# --------------------------------------------------------------------------- #
# Structure builder
# --------------------------------------------------------------------------- #
def _pairs(value) -> dict[str, str]:
    result: dict[str, str] = {}
    if not isinstance(value, list):
        return result
    index = 0
    while index + 1 < len(value):
        key = value[index]
        item = value[index + 1]
        if isinstance(key, str) and isinstance(item, str):
            key = key.casefold()
            if key not in result:
                result[key] = _decode_param(item)
        index += 2
    return result


def _decode_param(value: str) -> str:
    text = (value or "").strip()
    if "''" in text:
        charset, _, rest = text.partition("''")
        try:
            return unquote(rest, encoding=charset or "utf-8", errors="replace")
        except LookupError:
            return unquote(rest)
    if "=?" in text:
        try:
            chunks = decode_header(text)
        except Exception:
            return text
        decoded: list[str] = []
        for chunk, charset in chunks:
            if isinstance(chunk, bytes):
                try:
                    decoded.append(chunk.decode(charset or "utf-8", "replace"))
                except LookupError:
                    decoded.append(chunk.decode("utf-8", "replace"))
            else:
                decoded.append(chunk)
        return "".join(decoded)
    return text


def _find_disposition(node: list) -> tuple[str, dict[str, str]]:
    # disposition (RFC 2180) can sit after the optional MD5 field.  Language
    # and location are also lists, so only accept known disposition names.
    for item in node[7:]:
        if not isinstance(item, list) or not item:
            continue
        name = item[0]
        if isinstance(name, str) and name.casefold() in {"inline", "attachment"}:
            params = _pairs(item[1]) if len(item) > 1 else {}
            return name.casefold(), params
    return "", {}


def _leaf(node: list, path: str) -> BodyPart:
    if len(node) < 7 or not isinstance(node[0], str) or not isinstance(node[1], str):
        raise BodyStructureError("unsupported BODYSTRUCTURE part")
    params = _pairs(node[2]) if len(node) > 2 else {}
    disposition, disposition_params = _find_disposition(node)
    try:
        size = int(node[6])
    except (TypeError, ValueError):
        size = 0
    filename = (
        disposition_params.get("filename")
        or params.get("filename")
        or params.get("name")
        or ""
    )
    content_id = node[3] if len(node) > 3 and isinstance(node[3], str) else ""
    if content_id.casefold() in _NIL:
        content_id = ""
    content_id = content_id.strip().strip("<>")
    encoding = node[5] if isinstance(node[5], str) else "7BIT"
    return BodyPart(
        path=path,
        maintype=node[0].upper(),
        subtype=node[1].upper(),
        params=params,
        encoding=encoding.upper(),
        size=size,
        disposition=disposition,
        disposition_params=disposition_params,
        filename=filename,
        content_id=content_id,
    )


def _is_multipart(node) -> bool:
    return isinstance(node, list) and bool(node) and isinstance(node[0], list)


def _build_child(node, path: str) -> BodyPart:
    if _is_multipart(node):
        return _multipart(node, path)
    return _leaf(node, path)


def _multipart(node: list, path: str) -> BodyPart:
    child_nodes = []
    index = 0
    while index < len(node) and isinstance(node[index], list):
        child_nodes.append(node[index])
        index += 1
    subtype = ""
    if index < len(node) and isinstance(node[index], str):
        subtype = node[index].upper()
    children = []
    for position, child in enumerate(child_nodes, start=1):
        child_path = f"{path}.{position}" if path else str(position)
        children.append(_build_child(child, child_path))
    part = BodyPart(
        path=path,
        maintype="MULTIPART",
        subtype=subtype,
        is_multipart=True,
        children=children,
    )
    return part


def parse(value) -> Optional[BodyPart]:
    """Turn an extracted BODYSTRUCTURE value into a :class:`BodyPart` tree."""
    if not isinstance(value, list) or not value:
        return None
    try:
        if _is_multipart(value):
            return _multipart(value, "")
        return _leaf(value, "1")
    except (BodyStructureError, IndexError, TypeError):
        return None


def select_body_parts(root: Optional[BodyPart]) -> tuple[Optional[BodyPart], Optional[BodyPart]]:
    """Pick the HTML and plain-text body parts, ignoring attachments."""
    if root is None:
        return None, None
    html = None
    plain = None
    for part in root.leaves():
        if part.is_multipart or part.is_attachment:
            continue
        if part.maintype != "TEXT":
            continue
        if part.subtype == "HTML" and html is None:
            html = part
        elif part.subtype == "PLAIN" and plain is None:
            plain = part
    return html, plain


def inline_image_parts(root: Optional[BodyPart]) -> list[BodyPart]:
    if root is None:
        return []
    return [part for part in root.leaves() if part.is_inline_image]


def attachment_parts(root: Optional[BodyPart]) -> list[BodyPart]:
    if root is None:
        return []
    found: list[BodyPart] = []
    for part in root.leaves():
        if part.is_attachment:
            found.append(part)
        elif part.is_inline_image:
            continue
        elif part.content_type in {"text/calendar", "application/ics"}:
            found.append(part)
        elif part.maintype in {"IMAGE", "AUDIO", "VIDEO"}:
            # Matches the full-message parser: binary media without a
            # Content-ID are attachments even when the disposition is empty.
            found.append(part)
    return found


__all__ = [
    "BodyPart",
    "BodyStructureError",
    "attachment_parts",
    "extract_from_meta",
    "inline_image_parts",
    "parse",
    "select_body_parts",
]
