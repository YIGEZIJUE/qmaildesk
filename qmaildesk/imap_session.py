"""A small synchronous IMAP client that works across mail providers."""

from __future__ import annotations

import imaplib
import logging
import re
import socket
import ssl
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Iterable, Optional

from . import __version__, bodystructure, providers
from .folders import find_role, parse_list_response, sort_folders
from .imap_utf7 import quote as quote_mailbox
from .mime_parser import parse_header_blob
from .models import Account, Folder, MessageHeader
from .oauth import (
    OAuthError,
    XOAuth2Authenticator,
    token_and_bundle,
)

LOG = logging.getLogger(__name__)

_HEADER_FIELDS = (
    "DATE FROM TO CC SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES REPLY-TO CONTENT-TYPE"
)
_UID_RE = re.compile(rb"\bUID\s+(\d+)")
_FLAGS_RE = re.compile(rb"\bFLAGS\s+\(([^)]*)\)")
_SIZE_RE = re.compile(rb"\bRFC822\.SIZE\s+(\d+)")
_INTERNALDATE_RE = re.compile(rb'\bINTERNALDATE\s+"([^"]+)"')
_STATUS_UNSEEN_RE = re.compile(rb"\bUNSEEN\s+(\d+)", re.IGNORECASE)
_SECTION_RE = re.compile(rb"BODY\[([^\]]*)\](?:<(\d+)>)?", re.IGNORECASE)

#: Messages larger than this are opened with a body-only partial fetch.
PARTIAL_SIZE_THRESHOLD = 2 * 1024 * 1024
#: Maximum bytes downloaded for the HTML body of a partial message.
PARTIAL_HTML_LIMIT = 2 * 1024 * 1024
#: Maximum bytes downloaded for the plain-text alternative.
PARTIAL_TEXT_LIMIT = 512 * 1024
#: Total budget for inline images needed to render the HTML body.
PARTIAL_INLINE_LIMIT = 2 * 1024 * 1024
#: Protect against pathological structures with hundreds of image parts.
MAX_PARTIAL_SECTIONS = 16

# imaplib only knows the base RFC commands.  ID (RFC 2971) is optional and we
# check the capability before using it, but the command must be registered so
# imaplib's state checks allow it.
imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))
imaplib.Commands.setdefault("MOVE", ("SELECTED",))
imaplib.Commands.setdefault("EXPUNGE", ("SELECTED",))


class MailError(RuntimeError):
    def __init__(self, message: str, kind: str = "generic"):
        super().__init__(message)
        self.kind = kind


@dataclass
class PartialContent:
    """Result of a body-only fetch for a large message."""

    header: bytes
    sections: dict[str, bytes] = field(default_factory=dict)
    structure: Optional[bodystructure.BodyPart] = None
    flags: set[str] = field(default_factory=set)
    size: int = 0
    truncated: set[str] = field(default_factory=set)
    skipped_inline: int = 0


def _response_text(exc: BaseException) -> str:
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], bytes):
        text = args[0].decode("utf-8", "replace")
    else:
        text = str(exc)
    text = text.strip()
    text = re.sub(r"^b[\"']|[\"']$", "", text)
    text = re.sub(r"\s+", " ", text)
    return text[:500]


def describe_imap_error(
    exc: BaseException, account: Optional[Account] = None
) -> MailError:
    """Translate a protocol/network failure into actionable Chinese text.

    ``account`` is optional so call sites without an account (self-tests, unit
    tests) still get a sensible message.
    """
    if isinstance(exc, MailError):
        return exc
    provider = providers.describe_account(account) if account is not None else None
    server = provider.name if provider is not None else "邮件服务器"
    if isinstance(exc, OAuthError):
        return MailError(str(exc), "auth")
    if isinstance(exc, ssl.SSLCertVerificationError):
        return MailError(
            f"无法验证 {server} 的 TLS 证书。请检查系统时间、网络代理，"
            "或确认服务器地址填写正确。",
            "tls",
        )
    if isinstance(exc, ssl.SSLError):
        return MailError(f"与 {server} 建立加密连接失败，请检查端口与加密方式。", "tls")
    if isinstance(exc, socket.gaierror):
        return MailError(
            "无法解析邮件服务器地址。请检查网络连接、DNS 或代理设置。", "network"
        )
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return MailError(
            f"连接 {server} 超时。请检查网络、防火墙或代理，稍后再试。", "network"
        )
    if isinstance(exc, ConnectionRefusedError):
        return MailError("邮件服务器拒绝了连接，请检查端口和网络设置。", "network")
    if isinstance(exc, (ConnectionResetError, BrokenPipeError, imaplib.IMAP4.abort)):
        return MailError("与邮件服务器的连接已断开，请刷新重试。", "network")

    text = _response_text(exc)
    lowered = text.lower()
    if any(
        marker in lowered
        for marker in (
            "authenticationfailed",
            "authentication failed",
            "invalid credentials",
            "invalid login",
            "login fail",
            "login failed",
            "auth failed",
            "authorization failed",
            "invalid username or password",
            "password",
            "unsafe login",
        )
    ):
        detail = (
            f"登录失败：{server} 拒绝了用户名或密码。"
            if provider is not None
            else "登录失败：邮件服务器拒绝了用户名或密码。"
        )
        if provider is not None and provider.note:
            return MailError(detail + provider.note, "auth")
        return MailError(
            detail
            + "请确认使用的是密码或客户端授权码（而不是网页登录密码），"
            "并已在服务商网页版开启 IMAP 服务。",
            "auth",
        )
    if "too many" in lowered or ("exceed" in lowered and "connection" in lowered):
        return MailError(
            "服务商限制连接数或请求频率，请关闭其他邮件客户端后稍等片刻再试。",
            "rate_limit",
        )
    if "read-only" in lowered:
        return MailError("该文件夹当前为只读，无法执行此操作。", "read_only")
    if "no such" in lowered and "mailbox" in lowered:
        return MailError("服务器上找不到这个文件夹，可能已被重命名。", "not_found")
    if text:
        return MailError(f"邮件服务器返回错误：{text}", "server")
    return MailError("邮件服务器操作失败，请稍后重试。", "server")


def _parse_internaldate(raw: bytes) -> float:
    try:
        text = raw.decode("ascii", "replace").strip()
        dt = parsedate_to_datetime(text)
        if dt is not None:
            return float(dt.timestamp())
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return 0.0


def _connect_ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


class MailSession:
    """One IMAP connection.  All methods are blocking and thread-confined."""

    def __init__(self, account: Account, secret: str, timeout: int = 25):
        self.account = account
        self._secret = secret
        #: Secret rewritten in place when an OAuth access token was refreshed.
        self.current_secret = secret
        self.timeout = timeout
        self._imap: Optional[imaplib.IMAP4] = None
        self._capabilities: set[str] = set()
        self._folders: list[Folder] = []
        self._selected: Optional[str] = None

    # -------------------------------------------------------------- lifecycle
    def connect(self) -> None:
        self.close()
        imap_settings = self.account.imap
        context = _connect_ssl_context()
        try:
            if imap_settings.security == "ssl":
                self._imap = imaplib.IMAP4_SSL(
                    imap_settings.host,
                    imap_settings.port,
                    ssl_context=context,
                    timeout=self.timeout,
                )
            else:
                self._imap = imaplib.IMAP4(
                    imap_settings.host,
                    imap_settings.port,
                    timeout=self.timeout,
                )
                if imap_settings.security == "starttls":
                    self._imap.starttls(ssl_context=context)
            if self.account.uses_oauth:
                token, bundle = token_and_bundle(self._secret or "")
                self.current_secret = bundle
                self._login_oauth(token)
            else:
                self._login_password()
            if getattr(self._imap, "state", "") not in {"AUTH", "SELECTED"}:
                raise MailError("登录失败，请检查账户设置。", "auth")
            try:
                self._capabilities = {
                    str(cap).upper() for cap in (self._imap.capabilities or ())
                }
            except Exception:
                self._capabilities = set()
            self._send_client_id()
        except Exception as exc:
            self._force_close()
            raise describe_imap_error(exc, self.account) from exc

    def _login_password(self) -> None:
        assert self._imap is not None
        user = self.account.username or self.account.email
        try:
            typ, _ = self._imap.login(user, self._secret or "")
        except imaplib.IMAP4.error as exc:
            # A few servers disable the LOGIN command (LOGINDISABLED) and only
            # offer SASL.  PLAIN over an established TLS channel is the
            # standard fallback and is what other desktop clients use.
            text = str(exc).lower()
            if not any(
                marker in text
                for marker in ("logindisabled", "login disabled", "authenticate")
            ):
                raise
            payload = f"\0{user}\0{self._secret or ''}".encode("utf-8")
            typ, _ = self._imap.authenticate("PLAIN", lambda _challenge: payload)
        if typ != "OK":
            raise MailError("登录失败，请确认密码或授权码以及服务器设置。", "auth")

    def _login_oauth(self, access_token: str) -> None:
        assert self._imap is not None
        authenticator = XOAuth2Authenticator(
            self.account.username or self.account.email, access_token
        )
        try:
            typ, data = self._imap.authenticate("XOAUTH2", authenticator)
        except imaplib.IMAP4.error as exc:
            # A failed XOAUTH2 exchange often arrives as a base64 JSON payload.
            detail = _response_text(exc)
            raise MailError(
                "OAuth 登录被邮件服务器拒绝"
                + (f"：{detail}" if detail else "，请重新使用浏览器登录。"),
                "auth",
            ) from exc
        if typ != "OK":
            raise MailError("OAuth 登录失败，请重新使用浏览器登录。", "auth")

    def _send_client_id(self) -> None:
        """Send RFC 2971 ID information when the server advertises ID."""
        if "ID" not in self._capabilities or self._imap is None:
            return
        payload = (
            f'("name" "QMailDesk" "version" "{__version__}" '
            f'"vendor" "QMailDesk")'
        ).encode("ascii")
        try:
            self._imap._simple_command("ID", payload)
            LOG.debug("IMAP ID accepted by %s", self.account.imap.host)
        except Exception:
            # ID is advisory.  A broken ID response must not break login.
            LOG.debug("IMAP ID rejected; continuing", exc_info=True)

    def close(self) -> None:
        if self._imap is not None:
            try:
                self._imap.logout()
            except Exception:
                self._force_close()
        self._imap = None
        self._capabilities = set()
        self._selected = None

    def _force_close(self) -> None:
        if self._imap is not None:
            try:
                self._imap.shutdown()
            except Exception:
                pass
        self._imap = None
        self._selected = None

    def noop(self) -> None:
        self._require()
        try:
            self._imap.noop()
        except Exception as exc:
            raise describe_imap_error(exc) from exc

    @property
    def folders(self) -> list[Folder]:
        return list(self._folders)

    def has_capability(self, name: str) -> bool:
        return name.upper() in self._capabilities

    def find_folder(self, role: str) -> Optional[Folder]:
        return find_role(self._folders, role)

    # ----------------------------------------------------------------- folders
    def list_folders(self) -> list[Folder]:
        self._require()
        try:
            typ, data = self._imap.list('""', '"*"')
            if typ != "OK":
                raise MailError("无法读取邮箱文件夹。", "server")
        except MailError:
            raise
        except Exception as exc:
            raise describe_imap_error(exc) from exc
        folders = sort_folders(parse_list_response(data))
        if not folders:
            # A few servers require a quoted wildcard pattern.
            try:
                typ, data = self._imap.list('""', "*")
                folders = sort_folders(parse_list_response(data))
            except Exception as exc:
                raise describe_imap_error(exc) from exc
        self._folders = folders
        return folders

    def select(self, folder_name: str) -> tuple[int, int]:
        self._require()
        try:
            typ, data = self._imap.select(quote_mailbox(folder_name), readonly=False)
        except Exception as exc:
            raise describe_imap_error(exc) from exc
        if typ != "OK":
            raise MailError(f"无法打开文件夹“{folder_name}”。", "server")
        total = 0
        if data:
            try:
                total = int(data[0])
            except (TypeError, ValueError, IndexError):
                total = 0
        uidvalidity = 0
        untagged = getattr(self._imap, "untagged_responses", {}) or {}
        for item in untagged.get("UIDVALIDITY", []) or []:
            try:
                uidvalidity = int(item)
                break
            except (TypeError, ValueError):
                continue
        self._selected = folder_name
        return total, uidvalidity

    def unread_count(self, folder_name: str) -> Optional[int]:
        self._require()
        try:
            typ, data = self._imap.status(quote_mailbox(folder_name), "(MESSAGES UNSEEN)")
            if typ != "OK":
                return None
            blob = b" ".join(
                item if isinstance(item, bytes) else bytes(item)
                for item in (data or [])
                if item is not None
            )
            match = _STATUS_UNSEEN_RE.search(blob)
            return int(match.group(1)) if match else None
        except Exception:
            LOG.debug("STATUS UNSEEN failed for %s", folder_name, exc_info=True)
            return None

    # ---------------------------------------------------------------- messages
    @staticmethod
    def _parse_search_uids(data) -> list[int]:
        uids: set[int] = set()
        for chunk in data or []:
            if chunk is None:
                continue
            if isinstance(chunk, str):
                chunk = chunk.encode("ascii", "ignore")
            if not isinstance(chunk, (bytes, bytearray)):
                continue
            for token in bytes(chunk).split():
                try:
                    uid = int(token)
                except ValueError:
                    continue
                if uid > 0:
                    uids.add(uid)
        return sorted(uids)

    def search_all(self) -> list[int]:
        self._require()
        try:
            typ, data = self._imap.uid("SEARCH", None, "ALL")
        except Exception as exc:
            raise describe_imap_error(exc) from exc
        if typ != "OK":
            raise MailError("无法搜索当前文件夹中的邮件。", "server")
        return self._parse_search_uids(data)

    def search(self, query: str) -> list[int]:
        """Search the selected folder on the server.

        Matches subject, sender and body text.  UTF-8 searches are tried with
        ``CHARSET UTF-8`` first and without it as a fallback for servers that
        reject the charset argument.
        """
        self._require()
        text = " ".join((query or "").split())[:200]
        if not text:
            return []
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        criteria = (
            f'(OR OR SUBJECT "{escaped}" FROM "{escaped}" TEXT "{escaped}")'
        )
        if text.isascii():
            attempts = [(criteria,)]
        else:
            # imaplib encodes str arguments as ASCII.  Passing UTF-8 bytes
            # sends the quoted search term unchanged, which is what IMAP
            # servers expect for CHARSET UTF-8 searches.
            encoded = criteria.encode("utf-8")
            attempts = [("CHARSET", "UTF-8", encoded), (encoded,)]
        last_error: Exception | None = None
        for args in attempts:
            try:
                typ, data = self._imap.uid("SEARCH", *args)
            except Exception as exc:  # noqa: BLE001 - try the next dialect
                last_error = exc
                continue
            if typ == "OK":
                return self._parse_search_uids(data)
            last_error = MailError("服务器拒绝了搜索请求。", "server")
        if isinstance(last_error, MailError):
            raise last_error
        if last_error is not None:
            raise describe_imap_error(last_error) from last_error
        raise MailError("搜索失败，请稍后重试。", "server")

    def search_flagged(self) -> list[int]:
        """Return UIDs of flagged messages in the currently selected folder."""
        self._require()
        try:
            typ, data = self._imap.uid("SEARCH", None, "FLAGGED")
        except Exception as exc:
            raise describe_imap_error(exc) from exc
        if typ != "OK":
            raise MailError("无法读取星标邮件。", "server")
        return self._parse_search_uids(data)

    def fetch_headers(self, uids: Iterable[int]) -> list[MessageHeader]:
        self._require()
        wanted = [int(uid) for uid in uids if int(uid) > 0]
        if not wanted:
            return []
        found: dict[int, MessageHeader] = {}
        chunk_size = 20
        for start in range(0, len(wanted), chunk_size):
            chunk = wanted[start : start + chunk_size]
            seq = ",".join(str(uid) for uid in chunk)
            command = (
                "(UID FLAGS INTERNALDATE RFC822.SIZE "
                f"BODY.PEEK[HEADER.FIELDS ({_HEADER_FIELDS})])"
            )
            try:
                typ, data = self._imap.uid("FETCH", seq, command)
            except Exception as exc:
                raise describe_imap_error(exc) from exc
            if typ != "OK":
                raise MailError("读取邮件列表失败。", "server")
            for item in data or []:
                meta = b""
                header_blob = b""
                if isinstance(item, tuple):
                    if item and isinstance(item[0], bytes):
                        meta = item[0]
                    if len(item) > 1 and isinstance(item[1], bytes):
                        header_blob = item[1]
                    elif len(item) > 1 and isinstance(item[1], bytearray):
                        header_blob = bytes(item[1])
                elif isinstance(item, (bytes, bytearray)):
                    meta = bytes(item)
                if not meta:
                    continue
                uid_match = _UID_RE.search(meta)
                if not uid_match:
                    continue
                uid = int(uid_match.group(1))
                if uid not in chunk or uid in found:
                    continue
                if not header_blob:
                    LOG.debug("no header literal for uid %s", uid)
                    continue
                flags: list[str] = []
                flags_match = _FLAGS_RE.search(meta)
                if flags_match:
                    flags = [
                        token.decode("utf-8", "replace")
                        for token in flags_match.group(1).split()
                    ]
                size = 0
                size_match = _SIZE_RE.search(meta)
                if size_match:
                    try:
                        size = int(size_match.group(1))
                    except ValueError:
                        size = 0
                internal_ts = 0.0
                internal_match = _INTERNALDATE_RE.search(meta)
                if internal_match:
                    internal_ts = _parse_internaldate(internal_match.group(1))
                try:
                    header = parse_header_blob(
                        header_blob,
                        uid=uid,
                        fallback_ts=internal_ts,
                        size=size,
                        flags=flags,
                    )
                except Exception:
                    LOG.warning("could not parse headers for uid %s", uid, exc_info=True)
                    continue
                found[uid] = header
        return [found[uid] for uid in wanted if uid in found]

    def fetch_raw(self, uid: int) -> tuple[bytes, set[str], int]:
        self._require()
        try:
            typ, data = self._imap.uid(
                "FETCH", str(int(uid)), "(UID FLAGS RFC822.SIZE BODY.PEEK[])"
            )
        except Exception as exc:
            raise describe_imap_error(exc) from exc
        if typ != "OK":
            raise MailError("无法下载邮件正文，请稍后重试。", "server")
        raw = b""
        flags: set[str] = set()
        size = 0
        for item in data or []:
            meta = b""
            payload = b""
            if isinstance(item, tuple):
                if item and isinstance(item[0], bytes):
                    meta = item[0]
                if len(item) > 1 and isinstance(item[1], (bytes, bytearray)):
                    payload = bytes(item[1])
                elif len(item) > 1 and isinstance(item[1], str):
                    payload = item[1].encode("utf-8", "replace")
            elif isinstance(item, (bytes, bytearray)):
                meta = bytes(item)
            if meta:
                flags_match = _FLAGS_RE.search(meta)
                if flags_match:
                    flags = {
                        token.decode("utf-8", "replace")
                        for token in flags_match.group(1).split()
                    }
                size_match = _SIZE_RE.search(meta)
                if size_match:
                    try:
                        size = int(size_match.group(1))
                    except ValueError:
                        size = 0
            if len(payload) > len(raw):
                raw = payload
        if not raw:
            raise MailError("邮件正文为空或已被服务器删除。", "not_found")
        return raw, flags, size or len(raw)

    def fetch_partial(self, uid: int) -> Optional[PartialContent]:
        """Fetch only the text body and small inline images of a large mail.

        Returns ``None`` when the server does not provide a usable
        BODYSTRUCTURE or rejects the section fetch; callers then fall back to
        the full ``BODY.PEEK[]`` download.
        """
        self._require()
        assert self._imap is not None
        uid_text = str(int(uid))
        try:
            typ, data = self._imap.uid(
                "FETCH", uid_text, "(UID FLAGS RFC822.SIZE BODYSTRUCTURE)"
            )
        except Exception:
            LOG.debug("BODYSTRUCTURE fetch failed for uid %s", uid, exc_info=True)
            return None
        if typ != "OK":
            return None
        meta = b""
        for item in data or []:
            if isinstance(item, tuple):
                if item and isinstance(item[0], bytes):
                    meta += b"\r\n" + item[0]
            elif isinstance(item, (bytes, bytearray)):
                meta += b"\r\n" + bytes(item)
        if not meta:
            return None
        flags: set[str] = set()
        flags_match = _FLAGS_RE.search(meta)
        if flags_match:
            flags = {
                token.decode("utf-8", "replace")
                for token in flags_match.group(1).split()
            }
        size = 0
        size_match = _SIZE_RE.search(meta)
        if size_match:
            try:
                size = int(size_match.group(1))
            except ValueError:
                size = 0
        root = bodystructure.parse(bodystructure.extract_from_meta(meta))
        if root is None:
            LOG.debug("could not parse BODYSTRUCTURE for uid %s", uid)
            return None

        html_part, plain_part = bodystructure.select_body_parts(root)
        requests: list[tuple[str, Optional[int]]] = []
        body_paths: set[str] = set()
        if html_part is not None:
            limit = (
                PARTIAL_HTML_LIMIT
                if html_part.size > PARTIAL_HTML_LIMIT
                else None
            )
            requests.append((html_part.path, limit))
            body_paths.add(html_part.path)
        elif plain_part is not None:
            limit = (
                PARTIAL_TEXT_LIMIT
                if plain_part.size > PARTIAL_TEXT_LIMIT
                else None
            )
            requests.append((plain_part.path, limit))
            body_paths.add(plain_part.path)

        inline_budget = PARTIAL_INLINE_LIMIT
        skipped_inline = 0
        for part in bodystructure.inline_image_parts(root):
            if len(requests) >= MAX_PARTIAL_SECTIONS - 1:
                skipped_inline += 1
                continue
            cost = part.size or 0
            if cost and cost > inline_budget:
                skipped_inline += 1
                continue
            inline_budget -= cost
            requests.append((part.path, None))
            if inline_budget <= 0:
                skipped_inline += 1

        sections_cmd = ["BODY.PEEK[HEADER]"]
        for path, limit in requests:
            fragment = f"<0.{int(limit)}>" if limit else ""
            sections_cmd.append(f"BODY.PEEK[{path}]{fragment}")
        command = "(UID FLAGS RFC822.SIZE " + " ".join(sections_cmd) + ")"
        try:
            typ, data = self._imap.uid("FETCH", uid_text, command)
        except Exception:
            LOG.debug("partial fetch failed for uid %s", uid, exc_info=True)
            return None
        if typ != "OK":
            return None

        header = b""
        sections: dict[str, bytes] = {}
        truncated: set[str] = set()
        for item in data or []:
            if not isinstance(item, tuple) or len(item) < 2:
                continue
            item_meta = item[0] if isinstance(item[0], bytes) else b""
            payload = item[1]
            if isinstance(payload, bytearray):
                payload = bytes(payload)
            if not isinstance(payload, bytes):
                continue
            match = _SECTION_RE.search(item_meta)
            if not match:
                continue
            name = match.group(1).decode("ascii", "replace").upper()
            if name == "HEADER":
                header = payload
                continue
            sections[name] = payload
            if match.group(2) is not None:
                truncated.add(name)
        if not header:
            LOG.debug("partial fetch returned no header for uid %s", uid)
            return None
        expected = {path.upper() for path in body_paths}
        missing = expected - set(sections)
        if missing:
            LOG.debug("partial fetch missing sections %s for uid %s", missing, uid)
            return None
        if size <= 0:
            size = len(header) + sum(len(chunk) for chunk in sections.values())
        return PartialContent(
            header=header,
            sections=sections,
            structure=root,
            flags=flags,
            size=size,
            truncated=truncated,
            skipped_inline=skipped_inline,
        )

    # ------------------------------------------------------------------- flags
    def set_flag(self, uid: int, flag: str, enabled: bool = True) -> None:
        self._require()
        normalized = flag if flag.startswith("\\") else "\\" + flag
        operation = "+FLAGS.SILENT" if enabled else "-FLAGS.SILENT"
        try:
            typ, _ = self._imap.uid(
                "STORE", str(int(uid)), operation, f"({normalized})"
            )
        except Exception as exc:
            raise describe_imap_error(exc) from exc
        if typ != "OK":
            raise MailError("无法更新邮件状态，请稍后重试。", "server")

    def mark_seen(self, uid: int) -> None:
        self.set_flag(uid, "\\Seen", True)

    # ----------------------------------------------------------- move / delete
    def move(self, uid: int, destination: str) -> str:
        self._require()
        uid_text = str(int(uid))
        try:
            if self.has_capability("MOVE"):
                typ, _ = self._imap.uid("MOVE", uid_text, quote_mailbox(destination))
                if typ != "OK":
                    raise MailError("移动邮件失败。", "server")
                return "move"
            typ, _ = self._imap.uid("COPY", uid_text, quote_mailbox(destination))
            if typ != "OK":
                raise MailError("复制邮件到目标文件夹失败。", "server")
            self.set_flag(uid, "\\Deleted", True)
            self._expunge_uid(uid)
            return "copy-expunge"
        except MailError:
            raise
        except Exception as exc:
            raise describe_imap_error(exc) from exc

    def delete_permanent(self, uid: int) -> None:
        self._require()
        self.set_flag(uid, "\\Deleted", True)
        self._expunge_uid(uid)

    def _expunge_uid(self, uid: int) -> None:
        if self._imap is None:
            return
        try:
            if self.has_capability("UIDPLUS"):
                self._imap.uid("EXPUNGE", str(int(uid)))
            else:
                # Without UIDPLUS, EXPUNGE removes every \Deleted message in the
                # selected mailbox.  This is the standard fallback used by many
                # clients; QQ Mail advertises UIDPLUS in practice.
                self._imap.expunge()
        except Exception as exc:
            raise MailError(
                "邮件已标记删除，但服务器未能立即清理，请稍后刷新。", "server"
            ) from exc

    # ------------------------------------------------------------------ append
    def append(self, folder_name: str, raw: bytes, seen: bool = True) -> None:
        self._require()
        flags = "(\\Seen)" if seen else None
        try:
            typ, data = self._imap.append(
                quote_mailbox(folder_name), flags, None, raw
            )
        except Exception as exc:
            raise describe_imap_error(exc) from exc
        if typ != "OK":
            text = _response_text(data[0]) if data else ""
            raise MailError(f"写入“{folder_name}”文件夹失败：{text}", "server")

    # ------------------------------------------------------------------ status
    @property
    def selected(self) -> Optional[str]:
        return self._selected

    def _require(self) -> None:
        if self._imap is None:
            raise MailError("尚未连接邮件服务器。", "not_connected")
