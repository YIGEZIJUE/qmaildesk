"""IMAP modified UTF-7 (RFC 3501, section 5.1.3).

Standard UTF-7 uses ``+`` as its shift character.  IMAP instead uses ``&`` and
replaces ``/`` with ``,`` while dropping padding.  QQ Mail stores localized
folder names (for example ``已发送``) using this encoding; Python's imaplib
does not encode mailbox names for us, so we do it explicitly.
"""

from __future__ import annotations

import base64
import binascii

__all__ = ["encode", "decode", "quote"]


def encode(value: str) -> str:
    if not value:
        return ""
    out: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if not pending:
            return
        raw = "".join(pending).encode("utf-16-be")
        encoded = base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")
        out.append("&" + encoded + "-")
        pending.clear()

    for char in value:
        codepoint = ord(char)
        if 0x20 <= codepoint <= 0x7E:
            flush()
            out.append("&-" if char == "&" else char)
        else:
            pending.append(char)
    flush()
    return "".join(out)


def decode(value: str) -> str:
    if not value:
        return ""
    out: list[str] = []
    index = 0
    length = len(value)
    while index < length:
        char = value[index]
        if char != "&":
            out.append(char)
            index += 1
            continue
        end = value.find("-", index + 1)
        if end == -1:
            # A dangling shift character is malformed; rendering it literally
            # is friendlier than losing every following character.
            out.append(char)
            index += 1
            continue
        chunk = value[index + 1 : end]
        if not chunk:
            out.append("&")
        else:
            b64 = chunk.replace(",", "/")
            b64 += "=" * ((4 - len(b64) % 4) % 4)
            try:
                raw = base64.b64decode(b64, validate=True)
                out.append(raw.decode("utf-16-be"))
            except (binascii.Error, UnicodeDecodeError, ValueError):
                # Show the original instead of swallowing a folder the user
                # might still be able to select.
                out.append(value[index : end + 1])
        index = end + 1
    return "".join(out)


def quote(value: str) -> bytes:
    """Encode and quote an IMAP mailbox name for SELECT/LIST/APPEND."""
    encoded = encode(value).replace("\\", "\\\\").replace('"', '\\"')
    return b'"' + encoded.encode("ascii") + b'"'
