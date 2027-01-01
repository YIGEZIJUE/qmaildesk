"""Serialized IMAP/SMTP worker thread.

One persistent IMAP connection handles every mailbox command in order.  This
matters for every provider: QQ Mail limits concurrent connections, Gmail and
Outlook throttle aggressive clients, and interleaving commands on a shared
imaplib object would corrupt state.  Sending is also done here, which keeps
credentials out of UI objects.
"""

from __future__ import annotations

import logging
import queue
import threading
import traceback
from typing import Optional

from PySide6.QtCore import QThread, Signal

from .folders import STARRED_FOLDER_NAME, find_role, find_trash
from .imap_session import (
    PARTIAL_SIZE_THRESHOLD,
    MailError,
    MailSession,
    PartialContent,
)
from .mail_utils import AddressError
from .mime_parser import parse_partial_message, parse_raw_message
from .models import (
    Account,
    ComposeRequest,
    Folder,
    MessageHeader,
    normalise_flags,
)
from .outgoing import BuiltMessage, OutgoingError, build_message
from .smtp_session import SmtpSession
from .store import MailStore

LOG = logging.getLogger(__name__)

MAX_SEARCH_RESULTS = 200


def _friendly(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, MailError):
        return str(exc), exc.kind
    if isinstance(exc, AddressError):
        return str(exc), "address"
    if isinstance(exc, OutgoingError):
        return str(exc), "compose"
    if isinstance(exc, TimeoutError):
        return "操作超时，请检查网络后重试。", "network"
    return f"操作失败：{exc}", "generic"


class MailWorker(QThread):
    event = Signal(object)

    #: Queued read-only jobs that can be superseded by a newer request for the
    #: same view.  Mutating jobs (flags, delete, send) are always kept in order.
    _VIEW_KEYS = frozenset({"session", "folder_view", "message_view", "counts"})

    def __init__(self, store: MailStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._queue: "queue.Queue[tuple[str, dict, Optional[int]]]" = queue.Queue()
        self._closing = False
        self._lock = threading.Lock()
        self._token_seq = 0
        self._superseded: set[int] = set()
        self._latest_by_key: dict[tuple, int] = {}
        self._active_token: Optional[int] = None
        self._session: Optional[MailSession] = None
        self._account: Optional[Account] = None
        self._secret = ""
        self._folders: list[Folder] = []
        self._gen = 0
        self._selected_folder: Optional[str] = None
        self._selected_uidvalidity = 0

    # ------------------------------------------------------------ public queue
    def connect_account(self, gen: int, account: Account, secret: str) -> None:
        self._submit("connect", gen=gen, account=account, secret=secret)

    def open_folder(self, gen: int, op: str, folder: str, page_size: int) -> None:
        self._submit(
            "open_folder", gen=gen, op=op, folder=folder, page_size=page_size
        )

    def open_starred(self, gen: int, op: str, limit: int = 200) -> None:
        """Collect flagged messages from every mail folder in the account."""
        self._submit("open_starred", gen=gen, op=op, limit=limit)

    def search_folder(
        self, gen: int, op: str, folder: str, query: str, limit: int = MAX_SEARCH_RESULTS
    ) -> None:
        """Search the whole folder on the server (not only loaded headers)."""
        self._submit(
            "search_folder",
            gen=gen,
            op=op,
            folder=folder,
            query=query,
            limit=limit,
        )

    def load_more(
        self,
        gen: int,
        op: str,
        folder: str,
        offset: int,
        page_size: int,
        uidvalidity: int,
    ) -> None:
        self._submit(
            "load_more",
            gen=gen,
            op=op,
            folder=folder,
            offset=offset,
            page_size=page_size,
            uidvalidity=uidvalidity,
        )

    def load_message(
        self,
        gen: int,
        op: str,
        folder: str,
        uid: int,
        flags,
        uidvalidity: int,
        mark_seen: bool,
        use_cache: bool,
        size: int = 0,
    ) -> None:
        self._submit(
            "load_message",
            gen=gen,
            op=op,
            folder=folder,
            uid=uid,
            flags=set(flags or ()),
            uidvalidity=uidvalidity,
            mark_seen=mark_seen,
            use_cache=use_cache,
            size=int(size or 0),
            force_full=False,
        )

    def load_full_message(
        self,
        gen: int,
        op: str,
        folder: str,
        uid: int,
        flags,
        uidvalidity: int,
        use_cache: bool = True,
    ) -> None:
        """Download and parse the complete message after a partial preview."""
        self._submit(
            "load_message",
            gen=gen,
            op=op,
            folder=folder,
            uid=uid,
            flags=set(flags or ()),
            uidvalidity=uidvalidity,
            mark_seen=False,
            use_cache=use_cache,
            size=0,
            force_full=True,
        )

    def set_flag(
        self,
        gen: int,
        folder: str,
        uid: int,
        flag: str,
        enabled: bool,
        uidvalidity: int,
    ) -> None:
        self._submit(
            "set_flag",
            gen=gen,
            folder=folder,
            uid=uid,
            flag=flag,
            enabled=enabled,
            uidvalidity=uidvalidity,
        )

    def delete_message(
        self, gen: int, folder: str, uid: int, uidvalidity: int
    ) -> None:
        self._submit(
            "delete_message",
            gen=gen,
            folder=folder,
            uid=uid,
            uidvalidity=uidvalidity,
        )

    def send_mail(
        self,
        op: str,
        account: Account,
        secret: str,
        request: ComposeRequest,
        save_copy: bool = True,
    ) -> None:
        self._submit(
            "send",
            op=op,
            account=account,
            secret=secret,
            request=request,
            save_copy=save_copy,
        )

    def refresh_counts(self, gen: int) -> None:
        self._submit("refresh_counts", gen=gen)

    def disconnect_account(self, gen: int) -> None:
        self._submit("disconnect", gen=gen)

    def shutdown(self, wait_ms: int = 8000) -> None:
        if self._closing:
            if self.isRunning():
                self.wait(wait_ms)
            return
        self._closing = True
        self._queue.put(("__stop__", {}, None))
        if self.isRunning():
            if not self.wait(wait_ms):
                LOG.warning("IMAP worker did not stop in time; terminating")
                self.terminate()
                self.wait(1500)

    # -------------------------------------------------------------------- thread
    def run(self) -> None:  # noqa: D401
        self.setPriority(QThread.Priority.NormalPriority)
        while True:
            command, kwargs, token = self._queue.get()
            if command == "__stop__":
                break
            if token is not None and token in self._superseded:
                continue
            handler = getattr(self, f"_cmd_{command}", None)
            if handler is None:
                LOG.error("unknown worker command: %s", command)
                continue
            self._active_token = token
            try:
                handler(**kwargs)
            except Exception as exc:  # noqa: BLE001 - one bad command must not kill the worker
                if self._can_retry_after_disconnect(command, exc):
                    if self._reconnect_session():
                        try:
                            handler(**kwargs)
                            continue
                        except Exception as second:  # noqa: BLE001
                            self._handle_error(command, kwargs, second)
                            continue
                self._handle_error(command, kwargs, exc)
        self._close_session()

    def _can_retry_after_disconnect(self, command: str, exc: BaseException) -> bool:
        if command not in {
            "open_folder",
            "load_more",
            "open_starred",
            "search_folder",
            "load_message",
            "set_flag",
            "refresh_counts",
        }:
            return False
        return isinstance(exc, MailError) and exc.kind in {"network", "not_connected"}

    def _reconnect_session(self) -> bool:
        if self._account is None or not self._secret:
            return False
        LOG.info("IMAP connection lost; attempting a quiet reconnect")
        try:
            if self._session is not None:
                self._session.close()
        except Exception:
            pass
        session = MailSession(self._account, self._secret)
        try:
            session.connect()
            folders = session.list_folders()
        except Exception as exc:
            try:
                session.close()
            except Exception:
                pass
            LOG.warning("quiet reconnect failed: %s", exc)
            self._session = None
            self._selected_folder = None
            self._selected_uidvalidity = 0
            return False
        self._session = session
        self._folders = folders
        self._selected_folder = None
        self._selected_uidvalidity = 0
        self._remember_secret(self._account, session.current_secret, self._gen)
        try:
            self.store.save_folders(self._account.email, folders)
        except Exception:
            LOG.debug("could not cache refreshed folder list", exc_info=True)
        self._emit(
            type="reconnected",
            gen=self._gen,
            folders=[folder.to_dict() for folder in folders],
        )
        return True

    def _submit(self, command: str, **kwargs) -> None:
        if self._closing:
            return
        key = self._coalesce_key(command, kwargs)
        with self._lock:
            self._token_seq += 1
            token = self._token_seq
            if key is not None:
                previous = self._latest_by_key.get(key)
                if previous is not None:
                    self._superseded.add(previous)
                self._latest_by_key[key] = token
            self._queue.put((command, kwargs, token))

    @staticmethod
    def _coalesce_key(command: str, kwargs: dict) -> Optional[tuple]:
        if command in {"connect", "disconnect"}:
            return ("session",)
        if command in {"open_folder", "open_starred", "search_folder", "load_more"}:
            return ("folder_view",)
        if command == "load_message":
            return ("message_view",)
        if command == "refresh_counts":
            return ("counts",)
        return None

    def _drop_pending_views(self) -> None:
        """Cancel every queued read-only job (used when switching session)."""
        with self._lock:
            for key in tuple(self._latest_by_key):
                if key in self._VIEW_KEYS:
                    self._superseded.add(self._latest_by_key.pop(key))

    def _is_superseded(self, token: Optional[int]) -> bool:
        if token is None:
            return False
        with self._lock:
            return token in self._superseded

    @property
    def connected(self) -> bool:
        return self._session is not None

    @property
    def account(self) -> Optional[Account]:
        return self._account

    @property
    def folders(self) -> list[Folder]:
        return list(self._folders)

    # ------------------------------------------------------------------ commands
    def _cmd_connect(self, gen: int, account: Account, secret: str) -> None:
        self._drop_pending_views()
        self._close_session()
        self._gen = gen
        self._account = account
        self._secret = secret
        self._folders = []
        session = MailSession(account, secret)
        try:
            session.connect()
            folders = session.list_folders()
            if not folders:
                raise MailError("没有读取到任何邮箱文件夹，请确认 IMAP 服务已开启。", "server")
        except Exception:
            session.close()
            raise
        self._session = session
        self._folders = folders
        self._selected_folder = None
        self._selected_uidvalidity = 0
        self._remember_secret(account, session.current_secret, gen)
        try:
            self.store.save_folders(account.email, folders)
        except Exception:
            LOG.warning("could not cache folder list", exc_info=True)
        self._emit(
            type="connected",
            gen=gen,
            account=account,
            folders=[f.to_dict() for f in folders],
        )
        counts: dict[str, int] = {}
        for folder in folders:
            if folder.role not in {"inbox", "sent", "drafts", "trash", "junk"}:
                continue
            try:
                count = session.unread_count(folder.name)
            except Exception:
                LOG.debug("unread count failed for %s", folder.name, exc_info=True)
                continue
            if count is not None:
                counts[folder.name] = count
        self._emit(type="folder_counts", gen=gen, counts=counts)

    def _cmd_open_folder(
        self, gen: int, op: str, folder: str, page_size: int
    ) -> None:
        if not self._session_for(gen):
            return
        page_size = max(10, min(100, int(page_size or 30)))
        session = self._session
        assert session is not None and self._account is not None
        total, uidvalidity = session.select(folder)
        self._selected_folder = folder
        self._selected_uidvalidity = uidvalidity
        role = self._role_for(folder)
        try:
            self.store.note_uidvalidity(
                self._account.email, folder, role, uidvalidity
            )
        except Exception:
            LOG.warning("could not record UIDVALIDITY", exc_info=True)
        uids = session.search_all()
        total = len(uids) if uids else total
        newest = uids[-page_size:][::-1] if uids else []
        headers = session.fetch_headers(newest) if newest else []
        for header in headers:
            header.folder = folder
        self._cache_and_enrich(folder, uidvalidity, headers)
        has_more = len(uids) > len(newest)
        self._emit(
            type="page",
            gen=gen,
            op=op,
            folder=folder,
            uidvalidity=uidvalidity,
            total=total,
            offset=0,
            page_size=page_size,
            messages=[h.to_dict() for h in headers],
            has_more=has_more,
        )

    def _cmd_search_folder(
        self,
        gen: int,
        op: str,
        folder: str,
        query: str,
        limit: int = MAX_SEARCH_RESULTS,
    ) -> None:
        if not self._session_for(gen):
            return
        session = self._session
        assert session is not None and self._account is not None
        total, uidvalidity = session.select(folder)
        self._selected_folder = folder
        self._selected_uidvalidity = uidvalidity
        uids = session.search(query)
        total = len(uids)
        limit = max(10, min(MAX_SEARCH_RESULTS, int(limit or MAX_SEARCH_RESULTS)))
        newest = uids[-limit:][::-1] if uids else []
        headers = session.fetch_headers(newest) if newest else []
        for header in headers:
            header.folder = folder
        self._cache_and_enrich(folder, uidvalidity, headers)
        self._emit(
            type="search_page",
            gen=gen,
            op=op,
            folder=folder,
            query=query,
            uidvalidity=uidvalidity,
            total=total,
            messages=[h.to_dict() for h in headers],
            truncated=total > len(newest),
        )

    def _cmd_open_starred(
        self, gen: int, op: str, limit: int = MAX_SEARCH_RESULTS
    ) -> None:
        if not self._session_for(gen):
            return
        session = self._session
        assert session is not None and self._account is not None
        limit = max(10, min(MAX_SEARCH_RESULTS, int(limit or MAX_SEARCH_RESULTS)))
        folders = self._folders or session.list_folders()
        wanted = [
            folder
            for folder in folders
            if folder.selectable
            and folder.name != STARRED_FOLDER_NAME
            and folder.role not in {"trash", "junk", "drafts"}
        ]
        collected: list[MessageHeader] = []
        for folder in wanted:
            if self._is_superseded(self._active_token):
                return
            try:
                _, uidvalidity = session.select(folder.name)
                uids = session.search_flagged()
                newest = uids[-limit:][::-1] if uids else []
                headers = session.fetch_headers(newest) if newest else []
                for header in headers:
                    header.folder = folder.name
                self._cache_and_enrich(folder.name, uidvalidity, headers)
                collected.extend(headers)
            except Exception as exc:  # one odd folder must not hide the rest
                LOG.info("could not scan %s for starred mail: %s", folder.name, exc)
        unique: list[MessageHeader] = []
        seen_ids: set[str] = set()
        for header in collected:
            key = header.message_id or f"{header.folder}|{header.uid}"
            if key in seen_ids:
                continue
            seen_ids.add(key)
            unique.append(header)
        collected = unique
        collected.sort(key=lambda item: (item.date_ts, item.uid), reverse=True)
        collected = collected[:limit]
        self._selected_folder = None
        self._selected_uidvalidity = 0
        self._emit(
            type="starred_page",
            gen=gen,
            op=op,
            folder=STARRED_FOLDER_NAME,
            uidvalidity=0,
            total=len(collected),
            offset=0,
            page_size=limit,
            messages=[header.to_dict() for header in collected],
            has_more=False,
        )

    def _cmd_load_more(
        self,
        gen: int,
        op: str,
        folder: str,
        offset: int,
        page_size: int,
        uidvalidity: int,
    ) -> None:
        if not self._session_for(gen):
            return
        session = self._session
        assert session is not None and self._account is not None
        page_size = max(10, min(100, int(page_size or 30)))
        _, current_uidvalidity = session.select(folder)
        self._selected_folder = folder
        self._selected_uidvalidity = current_uidvalidity
        if uidvalidity and current_uidvalidity and int(uidvalidity) != int(
            current_uidvalidity
        ):
            raise MailError("邮箱内容已更新，请刷新邮件列表。", "uidvalidity")
        uids = session.search_all()
        uids_desc = uids[::-1]
        offset = max(0, int(offset))
        batch = uids_desc[offset : offset + page_size]
        headers = session.fetch_headers(batch) if batch else []
        for header in headers:
            header.folder = folder
        self._cache_and_enrich(folder, current_uidvalidity, headers)
        self._emit(
            type="page",
            gen=gen,
            op=op,
            folder=folder,
            uidvalidity=current_uidvalidity,
            total=len(uids),
            offset=offset,
            page_size=page_size,
            messages=[h.to_dict() for h in headers],
            has_more=len(uids_desc) > offset + len(batch),
        )

    def _cmd_load_message(
        self,
        gen: int,
        op: str,
        folder: str,
        uid: int,
        flags,
        uidvalidity: int,
        mark_seen: bool,
        use_cache: bool,
        size: int = 0,
        force_full: bool = False,
    ) -> None:
        if not self._session_for(gen):
            return
        session = self._session
        assert session is not None and self._account is not None
        self._ensure_selected(folder, uidvalidity)
        current_flags = normalise_flags(flags or ())
        warning = ""
        raw: Optional[bytes] = None
        from_cache = False
        if use_cache:
            try:
                raw = self.store.get_body(
                    self._account.email, folder, self._selected_uidvalidity, uid
                )
                from_cache = raw is not None
            except Exception:
                LOG.warning("cache read failed for uid %s", uid, exc_info=True)

        if (
            raw is None
            and not force_full
            and int(size or 0) > PARTIAL_SIZE_THRESHOLD
        ):
            partial: Optional[PartialContent] = session.fetch_partial(uid)
            if partial is not None and partial.structure is not None:
                current_flags = normalise_flags(partial.flags or current_flags)
                parsed = parse_partial_message(
                    partial.header,
                    partial.sections,
                    partial.structure,
                    partial.truncated,
                    uid=uid,
                    flags=current_flags,
                    size=partial.size,
                )
                if partial.skipped_inline and not parsed.partial:
                    # Some inline images were left on the server; the reader
                    # offers a full download to render them.
                    parsed.partial = True
                if mark_seen:
                    warning = self._mark_seen(
                        session, folder, uid, current_flags
                    )
                self._cache_preview(folder, parsed)
                LOG.info(
                    "partially loaded uid=%s size=%s attachments=%s",
                    uid,
                    partial.size,
                    len(parsed.attachments),
                )
                self._emit(
                    type="message",
                    gen=gen,
                    op=op,
                    folder=folder,
                    uid=uid,
                    uidvalidity=self._selected_uidvalidity,
                    content=parsed,
                    flags=sorted(current_flags),
                    from_cache=False,
                    partial=True,
                    full=False,
                    warning=warning,
                )
                return
            LOG.info(
                "partial fetch unavailable for uid=%s size=%s; falling back to full download",
                uid,
                size,
            )

        if raw is None:
            raw, server_flags, _size = session.fetch_raw(uid)
            current_flags = normalise_flags(server_flags or current_flags)
            if use_cache:
                try:
                    self.store.cache_body(
                        self._account.email,
                        folder,
                        self._selected_uidvalidity,
                        uid,
                        raw,
                    )
                except Exception:
                    LOG.warning("cache write failed for uid %s", uid, exc_info=True)
        if mark_seen:
            warning = self._mark_seen(session, folder, uid, current_flags)
        parsed = parse_raw_message(
            raw,
            uid=uid,
            fallback_ts=0.0,
            flags=current_flags,
        )
        self._cache_preview(folder, parsed)
        self._emit(
            type="message",
            gen=gen,
            op=op,
            folder=folder,
            uid=uid,
            uidvalidity=self._selected_uidvalidity,
            content=parsed,
            flags=sorted(current_flags),
            from_cache=from_cache,
            partial=False,
            full=True,
            warning=warning,
        )

    def _mark_seen(
        self, session: MailSession, folder: str, uid: int, current_flags: set[str]
    ) -> str:
        assert self._account is not None
        try:
            session.mark_seen(uid)
            current_flags.add("\\SEEN")
            try:
                self.store.apply_flag(
                    self._account.email,
                    folder,
                    self._selected_uidvalidity,
                    uid,
                    "\\Seen",
                    True,
                )
            except Exception:
                LOG.debug("could not cache seen flag", exc_info=True)
        except Exception as exc:
            LOG.info("mark seen failed: %s", exc)
            return f"邮件已打开，但未能同步“已读”状态：{_friendly(exc)[0]}"
        return ""

    def _cache_preview(self, folder: str, parsed) -> None:
        if self._account is None:
            return
        try:
            self.store.update_preview(
                self._account.email,
                folder,
                self._selected_uidvalidity,
                parsed.uid,
                parsed.snippet,
                parsed.has_attachments,
            )
        except Exception:
            LOG.debug("could not cache preview", exc_info=True)

    def _cmd_set_flag(
        self,
        gen: int,
        folder: str,
        uid: int,
        flag: str,
        enabled: bool,
        uidvalidity: int,
    ) -> None:
        if not self._session_for(gen):
            return
        session = self._session
        assert session is not None and self._account is not None
        self._ensure_selected(folder, uidvalidity)
        session.set_flag(uid, flag, enabled)
        flags: set[str] = set()
        try:
            flags = self.store.apply_flag(
                self._account.email,
                folder,
                self._selected_uidvalidity,
                uid,
                flag,
                enabled,
            )
        except Exception:
            LOG.debug("could not update cached flags", exc_info=True)
        self._emit(
            type="flags",
            gen=gen,
            folder=folder,
            uid=uid,
            flag=flag,
            enabled=enabled,
            flags=sorted(flags or ()),
        )

    def _cmd_delete_message(
        self, gen: int, folder: str, uid: int, uidvalidity: int
    ) -> None:
        if not self._session_for(gen):
            return
        session = self._session
        assert session is not None and self._account is not None
        self._ensure_selected(folder, uidvalidity)
        source_role = self._role_for(folder)
        if source_role == "trash":
            session.delete_permanent(uid)
            action = "deleted_permanently"
            destination = ""
        else:
            trash = find_trash(self._folders)
            if not trash:
                raise MailError(
                    "服务器上没有找到“已删除”文件夹，无法移动这封邮件。", "server"
                )
            session.move(uid, trash.name)
            action = "moved_to_trash"
            destination = trash.display_name
        self._remove_cached_message(folder, uid)
        self._emit(
            type="action_ok",
            gen=gen,
            action=action,
            folder=folder,
            uid=uid,
            destination=destination,
        )

    def _cmd_send(
        self,
        op: str,
        account: Account,
        secret: str,
        request: ComposeRequest,
        save_copy: bool,
    ) -> None:
        built: Optional[BuiltMessage] = None
        smtp = SmtpSession(account, secret)
        try:
            built = build_message(account, request)
            smtp.connect()
            self._remember_secret(account, smtp.current_secret, self._gen)
            smtp.send(built.raw, built.from_addr, built.recipients)
        except Exception as exc:
            message, kind = _friendly(exc)
            LOG.info("send failed (%s): %s", kind, message)
            self._emit(
                type="send_finished",
                op=op,
                ok=False,
                error=message,
                kind=kind,
                copy_saved=False,
                copy_note="",
            )
            return
        finally:
            smtp.close()

        copy_saved = False
        copy_note = ""
        if save_copy and not account.send_copy:
            # The provider files the copy itself; a second APPEND would
            # duplicate the message in "Sent".
            save_copy = False
        if save_copy and built is not None:
            try:
                self._append_sent_copy(account, secret, built.raw)
                copy_saved = True
            except Exception as exc:
                copy_note = _friendly(exc)[0]
                LOG.info("sent copy could not be saved: %s", copy_note)
        self._emit(
            type="send_finished",
            op=op,
            ok=True,
            error="",
            kind="",
            copy_saved=copy_saved,
            copy_note=copy_note,
        )

    def _cmd_refresh_counts(self, gen: int) -> None:
        if not self._session_for(gen):
            return
        session = self._session
        if session is None:
            return
        counts: dict[str, int] = {}
        for folder in self._folders:
            if folder.role not in {"inbox", "sent", "drafts", "trash", "junk"}:
                continue
            try:
                count = session.unread_count(folder.name)
            except Exception:
                continue
            if count is not None:
                counts[folder.name] = count
        self._emit(type="folder_counts", gen=gen, counts=counts)

    def _cmd_disconnect(self, gen: int) -> None:
        if gen != self._gen:
            return
        self._drop_pending_views()
        account_email = self._account.email if self._account is not None else ""
        self._close_session()
        self._folders = []
        self._account = None
        self._secret = ""
        if account_email:
            try:
                self.store.clear_cache(account_email)
            except Exception:
                LOG.debug("could not clear cache while disconnecting", exc_info=True)
        self._emit(type="disconnected", gen=gen)

    # ------------------------------------------------------------------ helpers
    def _session_for(self, gen: int) -> bool:
        if gen != self._gen:
            return False
        if self._session is None:
            # A previous reconnect may have failed while the network was down.
            # Try again before telling the UI the session is gone; the
            # "reconnected" event restores the folder list and counts.
            if self._account is not None and self._secret and self._reconnect_session():
                return True
            self._emit(
                type="not_connected",
                gen=gen,
                message="尚未连接邮件服务器，请重新登录。",
            )
            return False
        return True

    def _ensure_selected(self, folder: str, expected_uidvalidity: int = 0) -> None:
        session = self._session
        if session is None:
            raise MailError("尚未连接邮件服务器。", "not_connected")
        if (
            self._selected_folder == folder
            and self._selected_uidvalidity
            and (
                not expected_uidvalidity
                or int(expected_uidvalidity) == int(self._selected_uidvalidity)
            )
        ):
            return
        _total, uidvalidity = session.select(folder)
        self._selected_folder = folder
        self._selected_uidvalidity = uidvalidity
        if expected_uidvalidity and uidvalidity and int(expected_uidvalidity) != int(
            uidvalidity
        ):
            raise MailError("邮箱内容已更新，请刷新邮件列表。", "uidvalidity")

    def _role_for(self, folder_name: str) -> str:
        for folder in self._folders:
            if folder.name == folder_name:
                return folder.role
        return "other"

    def _cache_and_enrich(
        self, folder: str, uidvalidity: int, headers: list[MessageHeader]
    ) -> None:
        if self._account is None or not headers:
            return
        try:
            self.store.cache_headers(
                self._account.email, folder, uidvalidity, headers
            )
        except Exception:
            LOG.warning("could not cache headers", exc_info=True)
            return
        try:
            previews = self.store.get_preview_map(
                self._account.email,
                folder,
                uidvalidity,
                [header.uid for header in headers],
            )
        except Exception:
            LOG.debug("could not load previews", exc_info=True)
            return
        for header in headers:
            preview = previews.get(header.uid)
            if preview:
                header.snippet, header.has_attachments = preview

    def _remove_cached_message(self, folder: str, uid: int) -> None:
        if self._account is None:
            return
        try:
            self.store.remove_message(
                self._account.email, folder, self._selected_uidvalidity, uid
            )
        except Exception:
            LOG.debug("could not remove cached message", exc_info=True)

    def _append_sent_copy(
        self, account: Account, secret: str, raw: bytes
    ) -> None:
        current_matches = (
            self._session is not None
            and self._account is not None
            and self._account.email.casefold() == account.email.casefold()
        )
        if current_matches:
            sent = find_role(self._folders, "sent")
            if sent:
                assert self._session is not None
                self._session.append(sent.name, raw, seen=True)
                return
        # A different account may have been activated while composing, or the
        # folder list may not include \Sent.  Open a temporary session rather
        # than silently dropping the copy.
        temp = MailSession(account, secret)
        try:
            temp.connect()
            self._remember_secret(account, temp.current_secret, self._gen)
            folders = self._folders if current_matches else temp.list_folders()
            sent = find_role(folders, "sent")
            if sent is None:
                raise MailError(
                    "未找到“已发送”文件夹，邮件已发送，但未能保存副本。", "server"
                )
            temp.append(sent.name, raw, seen=True)
        finally:
            temp.close()

    def _remember_secret(self, account: Account, secret: str, gen: int) -> None:
        """Persist a rotated OAuth access token through an event.

        The worker never touches the config file itself; the window owns that
        and stores the refreshed bundle in the encrypted slot.
        """
        if not secret or not account:
            return
        if secret == self._secret:
            return
        if (
            self._account is not None
            and self._account.email.casefold() == account.email.casefold()
        ):
            self._secret = secret
        self._emit(
            type="secret_updated",
            gen=gen,
            email=account.email,
            secret=secret,
        )

    def _close_session(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                LOG.debug("error while closing IMAP session", exc_info=True)
        self._session = None
        self._selected_folder = None
        self._selected_uidvalidity = 0

    def _emit(self, **payload) -> None:
        try:
            self.event.emit(payload)
        except RuntimeError:
            # The window was destroyed during application shutdown.
            pass

    def _handle_error(
        self, command: str, kwargs: dict, exc: BaseException
    ) -> None:
        message, kind = _friendly(exc)
        if kind == "generic":
            LOG.error(
                "worker command %s failed: %s\n%s",
                command,
                exc,
                traceback.format_exc(),
            )
        else:
            LOG.info("worker command %s failed (%s): %s", command, kind, message)
        gen = kwargs.get("gen", self._gen)
        if command == "connect":
            self._close_session()
            self._emit(
                type="connect_failed",
                gen=gen,
                message=message,
                kind=kind,
            )
        elif command in {"open_folder", "load_more"}:
            self._emit(
                type="page_failed",
                gen=gen,
                op=kwargs.get("op", ""),
                folder=kwargs.get("folder", ""),
                message=message,
                kind=kind,
            )
        elif command == "search_folder":
            self._emit(
                type="search_failed",
                gen=gen,
                op=kwargs.get("op", ""),
                folder=kwargs.get("folder", ""),
                query=kwargs.get("query", ""),
                message=message,
                kind=kind,
            )
        elif command == "open_starred":
            self._emit(
                type="starred_failed",
                gen=gen,
                op=kwargs.get("op", ""),
                message=message,
                kind=kind,
            )
        elif command == "load_message":
            self._emit(
                type="message_failed",
                gen=gen,
                op=kwargs.get("op", ""),
                folder=kwargs.get("folder", ""),
                uid=kwargs.get("uid", 0),
                message=message,
                kind=kind,
            )
        elif command == "set_flag":
            self._emit(
                type="action_failed",
                gen=gen,
                action="flag",
                folder=kwargs.get("folder", ""),
                uid=kwargs.get("uid", 0),
                flag=kwargs.get("flag", ""),
                enabled=kwargs.get("enabled", False),
                message=message,
                kind=kind,
            )
        elif command == "delete_message":
            self._emit(
                type="action_failed",
                gen=gen,
                action="delete",
                folder=kwargs.get("folder", ""),
                uid=kwargs.get("uid", 0),
                message=message,
                kind=kind,
            )
        elif command == "send":
            self._emit(
                type="send_finished",
                op=kwargs.get("op", ""),
                ok=False,
                error=message,
                kind=kind,
                copy_saved=False,
                copy_note="",
            )
        elif command == "refresh_counts":
            LOG.debug("count refresh failed: %s", message)
