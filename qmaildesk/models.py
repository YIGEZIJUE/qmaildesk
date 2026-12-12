"""Plain data objects shared by the protocol layer and the UI."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Iterable, Optional

#: Fallback limit for one message.  Providers carry their own, smaller value.
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
#: A polite threshold above which the UI warns before opening a message.
LARGE_MESSAGE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class ServerSettings:
    host: str
    port: int
    security: str = "ssl"  # ssl | starttls | none

    def normalised(self) -> "ServerSettings":
        security = (self.security or "ssl").strip().lower()
        if security not in {"ssl", "starttls", "none"}:
            security = "ssl"
        try:
            port = int(self.port)
        except (TypeError, ValueError):
            port = 465 if security == "ssl" else 587
        return ServerSettings(self.host.strip(), port, security)

    def to_dict(self) -> dict:
        return {"host": self.host, "port": self.port, "security": self.security}

    @classmethod
    def from_dict(cls, data: dict, fallback: "ServerSettings") -> "ServerSettings":
        if not isinstance(data, dict):
            return fallback
        return cls(
            host=str(data.get("host") or fallback.host),
            port=data.get("port", fallback.port),
            security=str(data.get("security") or fallback.security),
        ).normalised()


DEFAULT_IMAP = ServerSettings("imap.qq.com", 993, "ssl")
DEFAULT_SMTP = ServerSettings("smtp.qq.com", 465, "ssl")

#: Authentication modes understood by the session layer.
AUTH_PASSWORD = "password"
AUTH_OAUTH2 = "oauth2"


@dataclass
class Account:
    """An account profile. The credential is *never* stored here.

    ``provider`` is the id from :mod:`qmaildesk.providers`; it is only a hint
    for the UI and for the defaults offered when the account is edited, the
    servers stored on the account always win at connection time.
    """

    email: str
    display_name: str = ""
    username: str = ""
    imap: ServerSettings = field(default_factory=lambda: DEFAULT_IMAP)
    smtp: ServerSettings = field(default_factory=lambda: DEFAULT_SMTP)
    signature: str = ""
    remember_secret: bool = True
    provider: str = ""
    auth_method: str = AUTH_PASSWORD
    #: Public OAuth client id (safe to keep in the profile; secrets do not).
    oauth_client_id: str = ""
    #: APPEND a copy to the Sent folder after a successful SMTP submission.
    #: False for providers that file the copy themselves (Gmail, Outlook, …).
    send_copy: bool = True

    def __post_init__(self) -> None:
        self.email = (self.email or "").strip()
        self.display_name = (self.display_name or "").strip()
        self.username = (self.username or self.email).strip()
        self.provider = (self.provider or "").strip().lower()
        self.oauth_client_id = (self.oauth_client_id or "").strip()
        method = (self.auth_method or AUTH_PASSWORD).strip().lower()
        self.auth_method = method if method in {AUTH_PASSWORD, AUTH_OAUTH2} else AUTH_PASSWORD
        self.imap = self.imap.normalised()
        self.smtp = self.smtp.normalised()

    @property
    def address(self) -> str:
        return self.email

    @property
    def domain(self) -> str:
        return self.email.rsplit("@", 1)[-1].lower() if "@" in self.email else ""

    @property
    def human_name(self) -> str:
        return self.display_name or self.email.split("@", 1)[0]

    @property
    def is_qq_mail(self) -> bool:
        return self.domain in {"qq.com", "foxmail.com", "vip.qq.com"}

    @property
    def uses_oauth(self) -> bool:
        return self.auth_method == AUTH_OAUTH2

    def to_dict(self, include_secret: bool = False) -> dict:
        data = {
            "email": self.email,
            "display_name": self.display_name,
            "username": self.username,
            "imap": self.imap.to_dict(),
            "smtp": self.smtp.to_dict(),
            "signature": self.signature,
            "remember_secret": bool(self.remember_secret),
            "provider": self.provider,
            "auth_method": self.auth_method,
            "oauth_client_id": self.oauth_client_id,
            "send_copy": bool(self.send_copy),
        }
        if include_secret:
            # Only here to make the intent explicit: secrets live outside Account.
            data["secret"] = None
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Account":
        if not isinstance(data, dict):
            raise ValueError("account entry is not an object")
        email = str(data.get("email") or "").strip()
        if not email or "@" not in email:
            raise ValueError("account entry has no valid e-mail address")
        return cls(
            email=email,
            display_name=str(data.get("display_name") or ""),
            username=str(data.get("username") or email),
            imap=ServerSettings.from_dict(data.get("imap") or {}, DEFAULT_IMAP),
            smtp=ServerSettings.from_dict(data.get("smtp") or {}, DEFAULT_SMTP),
            signature=str(data.get("signature") or ""),
            remember_secret=bool(data.get("remember_secret", True)),
            provider=str(data.get("provider") or ""),
            auth_method=str(data.get("auth_method") or AUTH_PASSWORD),
            oauth_client_id=str(data.get("oauth_client_id") or ""),
            send_copy=bool(data.get("send_copy", True)),
        )


ROLE_LABELS = {
    "inbox": "收件箱",
    "sent": "已发送",
    "drafts": "草稿箱",
    "trash": "已删除",
    "junk": "垃圾邮件",
    "archive": "归档",
    "flagged": "星标邮件",
    "all": "全部邮件",
    "other": "",
}


@dataclass
class Folder:
    name: str
    delimiter: str = "/"
    flags: set[str] = field(default_factory=set)
    role: str = "other"
    selectable: bool = True

    @property
    def display_name(self) -> str:
        label = ROLE_LABELS.get(self.role, "")
        if label:
            return label
        return self.name

    @property
    def is_system(self) -> bool:
        return self.role in ROLE_LABELS and self.role != "other"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "delimiter": self.delimiter,
            "flags": sorted(self.flags),
            "role": self.role,
            "selectable": self.selectable,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Folder":
        return cls(
            name=str(data["name"]),
            delimiter=str(data.get("delimiter") or "/"),
            flags=set(data.get("flags") or []),
            role=str(data.get("role") or "other"),
            selectable=bool(data.get("selectable", True)),
        )


def normalise_flags(flags: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for flag in flags:
        if not flag:
            continue
        text = str(flag).strip()
        if not text:
            continue
        out.add(text if text.startswith("$") else text.upper())
    return out


@dataclass
class MessageHeader:
    uid: int
    subject: str = ""
    from_name: str = ""
    from_addr: str = ""
    to_display: str = ""
    cc_display: str = ""
    reply_to: str = ""
    date_ts: float = 0.0
    size: int = 0
    flags: set[str] = field(default_factory=set)
    snippet: str = ""
    has_attachments: bool = False
    message_id: str = ""
    #: Real mailbox name.  Usually identical to the open folder, but the
    #: synthetic "Starred" view aggregates messages from several mailboxes.
    folder: str = ""

    @property
    def sender_name(self) -> str:
        return self.from_name.strip() or self.from_addr.strip() or "未知发件人"

    @property
    def is_unread(self) -> bool:
        return "\\SEEN" not in normalise_flags(self.flags)

    @property
    def is_flagged(self) -> bool:
        return "\\FLAGGED" in normalise_flags(self.flags)

    @property
    def preview(self) -> str:
        text = " ".join((self.snippet or "").split())
        if text:
            return text
        from .mail_utils import format_size

        return f"{format_size(self.size)} · 打开邮件查看完整内容"

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "subject": self.subject,
            "from_name": self.from_name,
            "from_addr": self.from_addr,
            "to_display": self.to_display,
            "cc_display": self.cc_display,
            "reply_to": self.reply_to,
            "date_ts": self.date_ts,
            "size": self.size,
            "flags": sorted(self.flags),
            "snippet": self.snippet,
            "has_attachments": self.has_attachments,
            "message_id": self.message_id,
            "folder": self.folder,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MessageHeader":
        return cls(
            uid=int(data["uid"]),
            subject=str(data.get("subject") or ""),
            from_name=str(data.get("from_name") or ""),
            from_addr=str(data.get("from_addr") or ""),
            to_display=str(data.get("to_display") or ""),
            cc_display=str(data.get("cc_display") or ""),
            reply_to=str(data.get("reply_to") or ""),
            date_ts=float(data.get("date_ts") or 0.0),
            size=int(data.get("size") or 0),
            flags=normalise_flags(data.get("flags") or []),
            snippet=str(data.get("snippet") or ""),
            has_attachments=bool(data.get("has_attachments")),
            message_id=str(data.get("message_id") or ""),
            folder=str(data.get("folder") or ""),
        )


@dataclass
class Attachment:
    filename: str
    content_type: str
    data: bytes = field(repr=False, default=b"")
    content_id: str = ""
    inline: bool = False
    #: Size reported by IMAP for attachments that have not been downloaded.
    size_hint: int = 0
    #: MIME part path (``1.2``) used to fetch a lazy attachment later.
    part: str = ""
    #: True when only the metadata was fetched (large-message partial load).
    lazy: bool = False

    @property
    def size(self) -> int:
        if self.data:
            return len(self.data)
        return int(self.size_hint or 0)


@dataclass
class ParsedMessage:
    uid: int
    subject: str = ""
    from_name: str = ""
    from_addr: str = ""
    reply_to: str = ""
    reply_to_name: str = ""
    to_display: str = ""
    cc_display: str = ""
    to_recipients: list[tuple[str, str]] = field(default_factory=list)
    cc_recipients: list[tuple[str, str]] = field(default_factory=list)
    date_ts: float = 0.0
    html: str = ""
    text: str = ""
    attachments: list[Attachment] = field(default_factory=list)
    inline_images: dict[str, bytes] = field(default_factory=dict)
    message_id: str = ""
    references: str = ""
    size: int = 0
    flags: set[str] = field(default_factory=set)
    #: True when the body was fetched without downloading every attachment.
    partial: bool = False
    #: True when a body part exceeded the partial-fetch size cap.
    body_truncated: bool = False

    @property
    def snippet(self) -> str:
        raw = " ".join((self.text or "").split())
        return raw[:160]

    @property
    def has_attachments(self) -> bool:
        return any(not a.inline for a in self.attachments)

    @property
    def sender_name(self) -> str:
        return self.from_name.strip() or self.from_addr.strip() or "未知发件人"


@dataclass
class FolderPage:
    folder: str
    uidvalidity: int
    total: int
    offset: int
    messages: list[MessageHeader]
    has_more: bool


@dataclass
class OutgoingAttachment:
    filename: str
    path: Optional[str] = None
    data: Optional[bytes] = field(default=None, repr=False)
    content_type: str = ""

    def read_bytes(self) -> bytes:
        if self.data is not None:
            return self.data
        if not self.path:
            return b""
        with open(self.path, "rb") as handle:
            return handle.read()

    def known_size(self) -> int:
        if self.data is not None:
            return len(self.data)
        if self.path:
            try:
                return os.path.getsize(self.path)
            except OSError:
                return 0
        return 0


@dataclass
class ComposeRequest:
    to: str = ""
    cc: str = ""
    bcc: str = ""
    subject: str = ""
    body_text: str = ""
    body_html: str = ""
    attachments: list[OutgoingAttachment] = field(default_factory=list)
    in_reply_to: str = ""
    references: str = ""

    def attachment_bytes(self) -> int:
        return sum(a.known_size() for a in self.attachments)


@dataclass
class SendOutcome:
    ok: bool
    message: str = ""
    copy_saved: bool = False
    copy_note: str = ""
