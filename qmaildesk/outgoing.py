"""Build standards-compliant outbound messages for any IMAP/SMTP provider."""

from __future__ import annotations

import mimetypes
import re
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from . import __version__, providers
from .mail_utils import (
    AddressError,
    clean_header_value,
    format_header_address,
    parse_address_list,
    sanitize_filename,
)
from .models import Account, ComposeRequest, MAX_ATTACHMENT_BYTES
from .sanitizer import MAX_HTML_CHARS, html_to_text

#: Hard ceiling even if a provider claims to allow more.  The actual raw MIME
#: message (attachments are base64 encoded) is what counts, so check it too.
MAX_RAW_MESSAGE_BYTES = 50 * 1024 * 1024

_EMAIL_CSS = """
body { font-family: "Microsoft YaHei UI", "Segoe UI", Arial, sans-serif;
       font-size: 10.5pt; color: #253442; line-height: 1.6; }
p { margin: 0 0 9px 0; }
a { color: #0f7bd1; }
blockquote { border-left: 3px solid #d8e1eb; margin-left: 0;
             padding-left: 12px; color: #5b6b7b; }
img { max-width: 100%; }
"""


class OutgoingError(RuntimeError):
    pass


@dataclass
class BuiltMessage:
    message: EmailMessage
    raw: bytes
    from_addr: str
    recipients: list[str]


def _ensure_html_document(body_html: str) -> str:
    html = body_html or ""
    if len(html) > MAX_HTML_CHARS * 2:
        html = html[: MAX_HTML_CHARS * 2]
    style = f"<style>{_EMAIL_CSS}</style>"
    if re.search(r"<html[\s>]", html, re.IGNORECASE):
        if re.search(r"</head\s*>", html, re.IGNORECASE):
            return re.sub(
                r"</head\s*>", style + "</head>", html, count=1, flags=re.IGNORECASE
            )
        return re.sub(
            r"(<html[^>]*>)", r"\1<head>" + style + "</head>", html, count=1,
            flags=re.IGNORECASE,
        )
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"{style}</head><body>{html}</body></html>"
    )


def _recipients_for_request(request: ComposeRequest):
    try:
        to_pairs = parse_address_list(request.to)
        cc_pairs = parse_address_list(request.cc) if request.cc.strip() else []
        bcc_pairs = parse_address_list(request.bcc) if request.bcc.strip() else []
    except AddressError:
        raise
    if not (to_pairs or cc_pairs or bcc_pairs):
        raise OutgoingError("请至少填写一个收件人")
    return to_pairs, cc_pairs, bcc_pairs


def _header_line(pairs: list[tuple[str, str]]) -> str:
    return ", ".join(format_header_address(name, addr) for name, addr in pairs)


def _sanitize_header_reference(value: str) -> str:
    return clean_header_value(value)


def build_message(account: Account, request: ComposeRequest) -> BuiltMessage:
    to_pairs, cc_pairs, bcc_pairs = _recipients_for_request(request)
    provider = providers.describe_account(account)
    limit = min(provider.max_attachment_bytes, MAX_ATTACHMENT_BYTES)
    limit_mb = max(1, limit // (1024 * 1024))
    known_attachment_size = sum(a.known_size() for a in request.attachments)
    if known_attachment_size > limit:
        raise OutgoingError(
            f"附件总大小超过 {limit_mb} MB。{provider.name} 无法接收过大的邮件，"
            "请减小附件或改用该服务商提供的超大附件 / 云盘链接。"
        )

    plain = request.body_text or ""
    html_body = request.body_html or ""
    if not plain.strip() and html_body:
        plain = html_to_text(html_body)
    if not html_body.strip():
        from .sanitizer import plain_to_html

        html_body = plain_to_html(plain)
    html_document = _ensure_html_document(html_body)

    message = EmailMessage(policy=policy.SMTP)
    message["From"] = format_header_address(
        account.display_name or account.human_name, account.email
    )
    if to_pairs:
        message["To"] = _header_line(to_pairs)
    elif not cc_pairs:
        # RFC 5322 permits an empty Bcc-only message, but some servers reject a
        # message with no destination header.  Keep the Bcc private.
        message["To"] = "undisclosed-recipients:;"
    if cc_pairs:
        message["Cc"] = _header_line(cc_pairs)
    # Bcc is intentionally not added to the message headers: it belongs only in
    # the SMTP envelope.
    message["Subject"] = clean_header_value(request.subject)
    message["Date"] = formatdate(localtime=True)
    domain = account.domain or "qmaildesk.local"
    message["Message-ID"] = make_msgid(domain=domain)
    message["X-Mailer"] = f"QMailDesk/{__version__}"
    in_reply_to = _sanitize_header_reference(request.in_reply_to)
    references = _sanitize_header_reference(request.references)
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        if in_reply_to not in references:
            references = f"{references} {in_reply_to}".strip()
    if references:
        message["References"] = references

    plain_text = plain.strip("\n")
    # base64 keeps the payload 7-bit clean, so SMTP servers without 8BITMIME
    # (and older forwarding hops) cannot corrupt Chinese text.
    message.set_content(plain_text, subtype="plain", charset="utf-8", cte="base64")
    message.add_alternative(
        html_document, subtype="html", charset="utf-8", cte="base64"
    )

    actual_attachment_size = 0
    for attachment in request.attachments:
        try:
            data = attachment.read_bytes()
        except OSError as exc:
            raise OutgoingError(f"无法读取附件“{attachment.filename}”：{exc}") from exc
        actual_attachment_size += len(data)
        if actual_attachment_size > limit:
            raise OutgoingError(
                f"附件总大小超过 {limit_mb} MB，请减小附件后再发送。"
            )
        filename = sanitize_filename(attachment.filename, "attachment")
        content_type = attachment.content_type or mimetypes.guess_type(filename)[0] or ""
        if "/" in content_type:
            maintype, subtype = content_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        maintype = re.sub(r"[^A-Za-z0-9.+_-]", "", maintype) or "application"
        subtype = re.sub(r"[^A-Za-z0-9.+_-]", "", subtype) or "octet-stream"
        message.add_attachment(
            data,
            maintype=maintype,
            subtype=subtype,
            filename=filename,
        )

    try:
        raw = message.as_bytes(policy=policy.SMTP)
    except (UnicodeEncodeError, ValueError) as exc:
        raise OutgoingError(f"邮件内容编码失败：{exc}") from exc
    raw_limit = min(limit, MAX_RAW_MESSAGE_BYTES)
    if len(raw) > raw_limit:
        raise OutgoingError(
            f"编码后的整封邮件超过 {max(1, raw_limit // (1024 * 1024))} MB 限制，"
            "请减小附件后再试。"
        )

    recipients: list[str] = []
    seen: set[str] = set()
    for _name, addr in (*to_pairs, *cc_pairs, *bcc_pairs):
        key = addr.casefold()
        if key not in seen:
            seen.add(key)
            recipients.append(addr)
    return BuiltMessage(
        message=message,
        raw=raw,
        from_addr=account.email,
        recipients=recipients,
    )


def attachment_from_path(path: str | Path):
    from .models import OutgoingAttachment

    target = Path(path)
    try:
        stat = target.stat()
    except OSError as exc:
        raise OutgoingError(f"无法读取附件“{target.name}”：{exc}") from exc
    guessed = mimetypes.guess_type(target.name)[0] or ""
    return OutgoingAttachment(
        filename=target.name,
        path=str(target),
        data=None,
        content_type=guessed,
    )
