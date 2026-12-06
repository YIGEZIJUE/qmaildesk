"""Small parsing/formatting helpers shared by the mail and UI layers."""

from __future__ import annotations

import html
import os
import re
import unicodedata
from datetime import datetime
from email.header import decode_header
from email.headerregistry import Address
from email.utils import formataddr, getaddresses, parsedate_to_datetime
from pathlib import Path
from urllib.parse import unquote

_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_ILLEGAL_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_EMAIL_BAD = re.compile(r"[\s\r\n,;<>]+")


class AddressError(ValueError):
    pass


def normalise_cid(value: str) -> str:
    text = (value or "").strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1]
    return text.strip()


def repair_surrogates(value: str) -> str:
    """Repair raw 8-bit headers that email.parser exposed as surrogates.

    Senders occasionally put raw UTF-8 or GBK in a display name instead of an
    RFC 2047 encoded word.  Python's address parser represents those bytes as
    ``\\udcXX`` surrogates; reconstructing and decoding them is lossless in the
    common cases and keeps QQ Mail's Chinese sender names readable.
    """
    if not value or not any("\udc80" <= char <= "\udcff" for char in value):
        return value
    try:
        raw = value.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        return value
    for encoding in ("utf-8", "gb18030", "big5"):
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("latin-1", "replace")


def decode_header_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        chunks = decode_header(str(value))
    except Exception:
        return str(value)
    out: list[str] = []
    for chunk, charset in chunks:
        if isinstance(chunk, bytes):
            for encoding in (charset, "utf-8", "gb18030", "latin-1"):
                if not encoding:
                    continue
                try:
                    out.append(chunk.decode(encoding))
                    break
                except (LookupError, UnicodeDecodeError):
                    continue
            else:
                out.append(chunk.decode("utf-8", "replace"))
        else:
            out.append(chunk)
    return "".join(out)


def header_text(message, name: str) -> str:
    try:
        value = message[name]
    except (KeyError, ValueError):
        return ""
    return repair_surrogates(str(value)) if value is not None else ""


def header_addresses(message, name: str) -> list[tuple[str, str]]:
    try:
        header = message[name]
    except (KeyError, ValueError):
        return []
    if header is None:
        return []
    addresses = getattr(header, "addresses", None)
    if addresses is not None:
        out = []
        for address in addresses:
            addr = (address.addr_spec or "").strip()
            if addr:
                name_text = repair_surrogates((address.display_name or "").strip())
                out.append((name_text, addr))
        if out:
            return out
    try:
        pairs = getaddresses([str(header)])
    except Exception:
        pairs = []
    return [
        (repair_surrogates(name_text.strip()), addr.strip())
        for name_text, addr in pairs
        if addr.strip()
    ]


def address_summary(message, name: str, limit: int = 0) -> str:
    pairs = header_addresses(message, name)
    rendered = [display_address(display, addr) for display, addr in pairs]
    if limit and len(rendered) > limit:
        shown = rendered[:limit]
        return "、".join(shown) + f" 等 {len(rendered)} 人"
    return "、".join(rendered)


def display_address(name: str, address: str) -> str:
    name = (name or "").strip()
    if name and name.casefold() != (address or "").casefold():
        return f"{name} <{address}>"
    return address


def first_address(message, name: str) -> tuple[str, str]:
    pairs = header_addresses(message, name)
    return pairs[0] if pairs else ("", "")


def reply_target(message) -> tuple[str, str]:
    reply_to = first_address(message, "Reply-To")
    if reply_to[1]:
        return reply_to
    return first_address(message, "From")


def parse_message_date(message, fallback: float = 0.0) -> float:
    try:
        header = message["Date"]
    except (KeyError, ValueError):
        header = None
    if header is not None:
        dt = getattr(header, "datetime", None)
        if dt is None:
            try:
                dt = parsedate_to_datetime(str(header))
            except (TypeError, ValueError, OverflowError):
                dt = None
        if dt is not None:
            try:
                stamp = dt.timestamp()
                if stamp > 0:
                    return stamp
            except (OSError, OverflowError, ValueError):
                pass
    try:
        return float(fallback or 0.0)
    except (TypeError, ValueError):
        return 0.0


def parse_address_list(raw: str) -> list[tuple[str, str]]:
    """Parse and validate a user-entered recipient list.

    Semicolons are accepted as a convenience because Windows users often type
    them, then addresses are checked strictly enough to avoid malformed SMTP
    envelopes and header injection.
    """
    text = (raw or "").strip()
    if not text:
        return []
    text = text.replace(";", ",")
    try:
        pairs = getaddresses([text])
    except Exception as exc:
        raise AddressError("收件人地址格式不正确") from exc
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name, addr in pairs:
        addr = (addr or "").strip()
        name = (name or "").strip()
        if not addr:
            continue
        if any(ch in addr for ch in "\r\n\t") or _EMAIL_BAD.search(addr):
            raise AddressError(f"邮箱地址“{addr}”包含非法字符")
        if addr.count("@") != 1 or addr.startswith("@") or addr.endswith("@"):
            raise AddressError(f"邮箱地址“{addr}”不完整")
        if any(ord(ch) > 127 for ch in addr):
            raise AddressError("暂不支持包含非 ASCII 字符的国际邮箱地址")
        try:
            Address(display_name=name, addr_spec=addr)
        except Exception as exc:
            raise AddressError(f"邮箱地址“{addr}”格式不正确") from exc
        key = addr.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append((name, addr))
    if not result:
        raise AddressError("请填写至少一个有效的收件人地址")
    return result


def format_header_address(name: str, addr: str) -> str:
    name = re.sub(r"[\r\n]+", " ", name or "").strip()
    addr = re.sub(r"[\r\n]+", " ", addr or "").strip()
    try:
        return formataddr((name, addr))
    except Exception:
        return addr


def clean_header_value(value: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()


def format_date_short(timestamp: float) -> str:
    if not timestamp or timestamp <= 0:
        return "未知时间"
    try:
        dt = datetime.fromtimestamp(timestamp)
    except (OSError, OverflowError, ValueError):
        return "未知时间"
    now = datetime.now()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    if dt.year == now.year:
        return f"{dt.month}月{dt.day}日"
    return f"{dt.year}/{dt.month}/{dt.day}"


def format_date_full(timestamp: float) -> str:
    if not timestamp or timestamp <= 0:
        return "未知时间"
    try:
        dt = datetime.fromtimestamp(timestamp)
    except (OSError, OverflowError, ValueError):
        return "未知时间"
    return (
        f"{dt.year}年{dt.month}月{dt.day}日 {_WEEKDAYS[dt.weekday()]} "
        f"{dt.strftime('%H:%M')}"
    )


def format_size(size: int) -> str:
    try:
        value = float(size)
    except (TypeError, ValueError):
        return "0 B"
    if value < 1024:
        return f"{int(value)} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value / (1024 * 1024):.1f} MB"


def sanitize_filename(name: str, fallback: str = "attachment") -> str:
    text = unicodedata.normalize("NFC", str(name or "")).strip()
    text = _ILLEGAL_FILENAME.sub("_", text)
    text = text.strip(" .")
    if not text:
        text = fallback
    if len(text) > 180:
        stem, dot, suffix = text.rpartition(".")
        if dot and len(suffix) <= 10:
            text = stem[: 175] + "." + suffix
        else:
            text = text[:180]
    return text


def unique_path(directory: Path | str, filename: str) -> Path:
    directory = Path(directory)
    target = directory / filename
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    for index in range(1, 1000):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    return directory / f"{stem} ({os.getpid()}){suffix}"


def format_addresses_ui(pairs: list[tuple[str, str]]) -> str:
    return "、".join(display_address(name, addr) for name, addr in pairs)


def subject_or_placeholder(subject: str) -> str:
    text = " ".join((subject or "").split())
    return text or "（无主题）"


def clean_quote_text(text: str, max_chars: int = 20000) -> str:
    value = (text or "").strip()
    if len(value) > max_chars:
        value = value[:max_chars] + "\n\n……（引用内容过长，已截断）"
    return html.escape(value)


def cid_candidates(value: str) -> list[str]:
    raw = normalise_cid(value)
    candidates = [raw]
    decoded = unquote(raw)
    if decoded not in candidates:
        candidates.append(decoded)
    for item in list(candidates):
        if item.lower().startswith("cid:"):
            candidates.append(item[4:])
    return candidates
