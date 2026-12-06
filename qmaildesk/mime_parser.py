"""Turn raw RFC 822 messages into safe, UI-friendly objects."""

from __future__ import annotations

import base64
import logging
import mimetypes
import quopri
from email import policy
from email.message import Message
from email.parser import BytesHeaderParser, BytesParser
from typing import Iterable, Optional

from .bodystructure import (
    BodyPart,
    attachment_parts,
    inline_image_parts,
    select_body_parts,
)
from .mail_utils import (
    address_summary,
    clean_header_value,
    first_address,
    format_size,
    header_addresses,
    header_text,
    normalise_cid,
    parse_message_date,
    reply_target,
    subject_or_placeholder,
)
from .models import Attachment, MessageHeader, ParsedMessage, normalise_flags
from .sanitizer import html_to_text, plain_to_html

LOG = logging.getLogger(__name__)


def _safe_header(message: Message, name: str) -> str:
    try:
        return header_text(message, name)
    except Exception:
        return ""


def _safe_from(message: Message):
    try:
        return first_address(message, "From")
    except Exception:
        return ("", "")


def _safe_summary(message: Message, name: str, limit: int = 0) -> str:
    try:
        return address_summary(message, name, limit=limit)
    except Exception:
        return ""


def _safe_pairs(message: Message, name: str) -> list[tuple[str, str]]:
    try:
        return header_addresses(message, name)
    except Exception:
        return []


def parse_header_blob(
    header_bytes: bytes,
    uid: int,
    fallback_ts: float = 0.0,
    size: int = 0,
    flags: Optional[Iterable[str]] = None,
) -> MessageHeader:
    """Parse the subset of headers fetched for message lists."""
    try:
        message = BytesHeaderParser(policy=policy.default).parsebytes(
            header_bytes or b""
        )
    except Exception:
        message = Message()
    from_name, from_addr = _safe_from(message)
    try:
        date_ts = parse_message_date(message, fallback_ts)
    except Exception:
        date_ts = float(fallback_ts or 0.0)
    subject = _safe_header(message, "Subject").strip()
    return MessageHeader(
        uid=int(uid),
        subject=subject,
        from_name=from_name.strip(),
        from_addr=from_addr.strip(),
        to_display=_safe_summary(message, "To", 4),
        cc_display=_safe_summary(message, "Cc", 4),
        reply_to=_safe_summary(message, "Reply-To", 1),
        date_ts=date_ts,
        size=int(size or 0),
        flags=normalise_flags(flags or []),
        message_id=clean_header_value(_safe_header(message, "Message-ID")),
    )


def _get_body_part(message: Message, subtype: str) -> Optional[Message]:
    try:
        return message.get_body(preferencelist=(subtype,))
    except Exception:
        return None


def _decode_text_part(part: Message) -> str:
    if part is None:
        return ""
    try:
        content = part.get_content()
        if isinstance(content, str):
            return content.replace("\x00", "")
        if isinstance(content, bytes):
            payload = content
        else:
            payload = b""
    except (LookupError, UnicodeDecodeError, ValueError, AssertionError):
        payload = part.get_payload(decode=True) or b""
    if not isinstance(payload, bytes):
        try:
            payload = str(payload).encode("utf-8", "replace")
        except Exception:
            payload = b""
    charsets: list[str] = []
    try:
        declared = part.get_content_charset()
        if declared:
            charsets.append(declared)
    except Exception:
        pass
    charsets.extend(["utf-8", "gb18030", "big5", "latin-1"])
    seen = set()
    for charset in charsets:
        key = (charset or "").lower()
        if not key or key in seen:
            continue
        seen.add(key)
        try:
            return payload.decode(charset, "replace").replace("\x00", "")
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace").replace("\x00", "")


def _part_payload(part: Message) -> bytes:
    try:
        payload = part.get_payload(decode=True)
    except Exception:
        payload = None
    if isinstance(payload, bytes):
        return payload
    if part.get_content_maintype() == "message":
        inner = part.get_payload()
        if isinstance(inner, Message):
            try:
                return inner.as_bytes(policy=policy.default)
            except Exception:
                return b""
    raw = part.get_payload()
    if isinstance(raw, str):
        try:
            return raw.encode("utf-8", "replace")
        except Exception:
            return b""
    return b""


def _attachment_name(part: Message, index: int) -> str:
    try:
        name = part.get_filename()
    except Exception:
        name = None
    if name:
        return str(name).strip()
    cid = normalise_cid(part.get("Content-ID") or "")
    if cid:
        base = cid.split("@", 1)[0].strip("<> ") or f"inline-{index}"
        extension = mimetypes.guess_extension(part.get_content_type()) or ""
        return f"{base}{extension}"
    content_type = part.get_content_type()
    extension = mimetypes.guess_extension(content_type) or ""
    if content_type == "message/rfc822":
        extension = ".eml"
    if content_type == "text/calendar":
        extension = ".ics"
    return f"attachment-{index}{extension}"


def _looks_like_attachment(part: Message, cid: str, disposition: str) -> bool:
    if disposition == "attachment":
        return True
    filename = None
    try:
        filename = part.get_filename()
    except Exception:
        pass
    if cid:
        # Inline Content-ID parts are rendered inside the body.  They are not
        # repeated in the attachment strip unless the sender explicitly marked
        # them as attachments.
        return False
    if filename:
        return True
    content_type = part.get_content_type()
    if content_type in {"text/calendar", "message/rfc822", "application/ics"}:
        return True
    if content_type.startswith(("image/", "audio/", "video/")) and not cid:
        return True
    return False


def parse_raw_message(
    raw: bytes,
    uid: int,
    fallback_ts: float = 0.0,
    flags: Optional[Iterable[str]] = None,
) -> ParsedMessage:
    message = BytesParser(policy=policy.default).parsebytes(raw or b"")
    subject = _safe_header(message, "Subject").strip()
    from_name, from_addr = _safe_from(message)
    try:
        reply_name, reply_addr = reply_target(message)
    except Exception:
        reply_name, reply_addr = from_name, from_addr
    to_display = _safe_summary(message, "To", 12)
    cc_display = _safe_summary(message, "Cc", 12)
    to_recipients = _safe_pairs(message, "To")
    cc_recipients = _safe_pairs(message, "Cc")
    try:
        date_ts = parse_message_date(message, fallback_ts)
    except Exception:
        date_ts = float(fallback_ts or 0.0)

    html_part = _get_body_part(message, "html")
    plain_part = _get_body_part(message, "plain")
    if html_part is not None and html_part.get_content_disposition() == "attachment":
        html_part = None
    if plain_part is not None and plain_part.get_content_disposition() == "attachment":
        plain_part = None
    body_ids = {id(part) for part in (html_part, plain_part) if part is not None}

    html_body = _decode_text_part(html_part) if html_part is not None else ""
    text_body = _decode_text_part(plain_part) if plain_part is not None else ""
    if not text_body and html_body:
        text_body = html_to_text(html_body)
    if not html_body and text_body:
        html_body = plain_to_html(text_body)
    if not html_body:
        html_body = (
            '<p style="color:#7b8a9b;">（这封邮件没有可显示的正文）</p>'
        )

    attachments: list[Attachment] = []
    inline_images: dict[str, bytes] = {}
    index = 0
    for part in message.walk():
        if part.is_multipart():
            continue
        if id(part) in body_ids:
            continue
        content_type = part.get_content_type()
        try:
            disposition = (part.get_content_disposition() or "").lower()
        except Exception:
            disposition = ""
        cid = normalise_cid(part.get("Content-ID") or "")
        payload = _part_payload(part)
        if cid and content_type.startswith("image/") and payload:
            inline_images[cid] = payload
        index += 1
        if not _looks_like_attachment(part, cid, disposition):
            continue
        if not payload and not _attachment_name(part, index):
            continue
        attachments.append(
            Attachment(
                filename=_attachment_name(part, index),
                content_type=content_type,
                data=payload,
                content_id=cid,
                inline=bool(cid) and disposition != "attachment",
            )
        )

    message_id = clean_header_value(_safe_header(message, "Message-ID"))
    references = clean_header_value(_safe_header(message, "References"))
    if not references:
        references = clean_header_value(_safe_header(message, "In-Reply-To"))
    snippet_text = " ".join((text_body or "").split())
    if not snippet_text:
        snippet_text = subject_or_placeholder(subject)

    LOG.debug(
        "parsed message uid=%s size=%s attachments=%s inline=%s",
        uid,
        format_size(len(raw or b"")),
        len(attachments),
        len(inline_images),
    )
    return ParsedMessage(
        uid=int(uid),
        subject=subject,
        from_name=from_name.strip(),
        from_addr=from_addr.strip(),
        reply_to=reply_addr.strip(),
        reply_to_name=reply_name.strip(),
        to_display=to_display,
        cc_display=cc_display,
        to_recipients=to_recipients,
        cc_recipients=cc_recipients,
        date_ts=date_ts,
        html=html_body,
        text=text_body,
        attachments=attachments,
        inline_images=inline_images,
        message_id=message_id,
        references=references,
        size=len(raw or b""),
        flags=normalise_flags(flags or []),
    )


def inline_image_for(images: dict[str, bytes], cid: str) -> Optional[bytes]:
    wanted = normalise_cid(cid)
    if wanted in images:
        return images[wanted]
    for key, value in images.items():
        if key.casefold() == wanted.casefold():
            return value
    return None


# --------------------------------------------------------------------------- #
# Partial (large message) loading
# --------------------------------------------------------------------------- #
def _decode_transfer(raw: bytes, encoding: str) -> bytes:
    enc = (encoding or "").upper()
    try:
        if enc == "BASE64":
            data = raw.strip()
            data += b"=" * ((4 - len(data) % 4) % 4)
            return base64.b64decode(data, validate=False)
        if enc == "QUOTED-PRINTABLE":
            return quopri.decodestring(raw)
    except (ValueError, TypeError):
        return raw
    return raw


def _decode_bytes(payload: bytes, charset: str = "") -> str:
    candidates = [charset] if charset else []
    candidates.extend(["utf-8", "gb18030", "big5", "latin-1"])
    seen: set[str] = set()
    for encoding in candidates:
        key = (encoding or "").lower()
        if not key or key in seen:
            continue
        seen.add(key)
        try:
            return payload.decode(encoding, "replace").replace("\x00", "")
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace").replace("\x00", "")


def _part_name(part: BodyPart, index: int) -> str:
    if part.filename:
        return part.filename
    base = part.content_id.split("@", 1)[0].strip("<> ") or f"attachment-{index}"
    if part.content_type == "text/calendar":
        extension = ".ics"
    elif part.content_type == "message/rfc822":
        extension = ".eml"
    else:
        extension = mimetypes.guess_extension(part.content_type) or ""
    return f"{base}{extension}"


def parse_partial_message(
    header_bytes: bytes,
    sections: dict[str, bytes],
    root: BodyPart,
    truncated: set[str],
    uid: int,
    fallback_ts: float = 0.0,
    flags: Optional[Iterable[str]] = None,
    size: int = 0,
) -> ParsedMessage:
    """Build a :class:`ParsedMessage` from a body-only partial fetch.

    Attachments are represented by metadata with ``lazy=True``; their bytes are
    fetched on demand through the full-message reload path.
    """
    try:
        message = BytesHeaderParser(policy=policy.default).parsebytes(
            header_bytes or b""
        )
    except Exception:
        message = Message()
    subject = _safe_header(message, "Subject").strip()
    from_name, from_addr = _safe_from(message)
    try:
        reply_name, reply_addr = reply_target(message)
    except Exception:
        reply_name, reply_addr = from_name, from_addr
    try:
        date_ts = parse_message_date(message, fallback_ts)
    except Exception:
        date_ts = float(fallback_ts or 0.0)

    html_part, plain_part = select_body_parts(root)

    def decode_text(part: Optional[BodyPart]) -> str:
        if part is None:
            return ""
        raw = sections.get(part.path)
        if not raw:
            return ""
        payload = _decode_transfer(raw, part.encoding)
        return _decode_bytes(payload, part.charset)

    html_body = decode_text(html_part)
    text_body = decode_text(plain_part)
    body_truncated = any(
        part is not None and part.path in truncated for part in (html_part, plain_part)
    )
    if not text_body and html_body:
        text_body = html_to_text(html_body)
    if not html_body and text_body:
        html_body = plain_to_html(text_body)
    if not html_body:
        html_body = '<p style="color:#7b8a9b;">（这封邮件没有可显示的正文）</p>'

    inline_images: dict[str, bytes] = {}
    for part in inline_image_parts(root):
        raw = sections.get(part.path)
        if not raw or not part.content_id:
            continue
        data = _decode_transfer(raw, part.encoding)
        if data:
            inline_images[part.content_id] = data

    attachments: list[Attachment] = []
    body_paths = {
        part.path for part in (html_part, plain_part) if part is not None
    }
    for index, part in enumerate(attachment_parts(root), start=1):
        if part.path in body_paths:
            continue
        attachments.append(
            Attachment(
                filename=_part_name(part, index),
                content_type=part.content_type,
                data=b"",
                content_id=part.content_id,
                inline=part.disposition == "inline",
                size_hint=part.size,
                part=part.path,
                lazy=True,
            )
        )

    message_id = clean_header_value(_safe_header(message, "Message-ID"))
    references = clean_header_value(_safe_header(message, "References"))
    if not references:
        references = clean_header_value(_safe_header(message, "In-Reply-To"))
    snippet_text = " ".join((text_body or "").split())
    if not snippet_text:
        snippet_text = subject_or_placeholder(subject)

    LOG.debug(
        "partially parsed uid=%s size=%s body=%s attachments=%s truncated=%s",
        uid,
        format_size(size),
        (html_part.path if html_part else plain_part.path if plain_part else "-"),
        len(attachments),
        body_truncated,
    )
    return ParsedMessage(
        uid=int(uid),
        subject=subject,
        from_name=from_name.strip(),
        from_addr=from_addr.strip(),
        reply_to=reply_addr.strip(),
        reply_to_name=reply_name.strip(),
        to_display=_safe_summary(message, "To", 12),
        cc_display=_safe_summary(message, "Cc", 12),
        to_recipients=_safe_pairs(message, "To"),
        cc_recipients=_safe_pairs(message, "Cc"),
        date_ts=date_ts,
        html=html_body,
        text=text_body,
        attachments=attachments,
        inline_images=inline_images,
        message_id=message_id,
        references=references,
        size=int(size or len(header_bytes or b"")),
        flags=normalise_flags(flags or []),
        partial=bool(attachments) or body_truncated,
        body_truncated=body_truncated,
    )
