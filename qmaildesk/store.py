"""SQLite cache for message headers and bodies.

The cache is intentionally separate from the configuration file: it holds mail
content, never credentials.  One connection guarded by an RLock is shared by
the UI and the IMAP worker; WAL mode keeps reads cheap.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import zlib
from pathlib import Path
from typing import Iterable, Optional

from .models import Folder, MessageHeader, normalise_flags

LOG = logging.getLogger(__name__)

#: Default upper bound for uncompressed message bodies kept in SQLite.  The
#: cache is trimmed oldest-first after each write so a long-running profile can
#: not grow without limit.
BODY_CACHE_MAX_BYTES = 256 * 1024 * 1024
#: Upper bound on cached headers kept per folder (newest retained).
HEADERS_PER_FOLDER_MAX = 2000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    account TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'other',
    flags TEXT NOT NULL DEFAULT '[]',
    delimiter TEXT NOT NULL DEFAULT '/',
    uidvalidity INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (account, name)
);
CREATE TABLE IF NOT EXISTS headers (
    account TEXT NOT NULL,
    folder TEXT NOT NULL,
    uidvalidity INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    from_name TEXT NOT NULL DEFAULT '',
    from_addr TEXT NOT NULL DEFAULT '',
    to_display TEXT NOT NULL DEFAULT '',
    cc_display TEXT NOT NULL DEFAULT '',
    reply_to TEXT NOT NULL DEFAULT '',
    date_ts REAL NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    flags TEXT NOT NULL DEFAULT '[]',
    snippet TEXT NOT NULL DEFAULT '',
    has_attachments INTEGER NOT NULL DEFAULT 0,
    message_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (account, folder, uidvalidity, uid)
);
CREATE INDEX IF NOT EXISTS idx_headers_page
    ON headers(account, folder, uidvalidity, date_ts DESC, uid DESC);
CREATE TABLE IF NOT EXISTS bodies (
    account TEXT NOT NULL,
    folder TEXT NOT NULL,
    uidvalidity INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    raw BLOB NOT NULL,
    raw_size INTEGER NOT NULL DEFAULT 0,
    cached_at REAL NOT NULL DEFAULT 0,
    last_access REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (account, folder, uidvalidity, uid)
);
"""


def _account_key(email: str) -> str:
    return (email or "").casefold()


def _flags_json(flags: Iterable[str]) -> str:
    return json.dumps(sorted(normalise_flags(flags)), ensure_ascii=False)


def _flags_from_json(value: str) -> set[str]:
    try:
        data = json.loads(value or "[]")
        if isinstance(data, list):
            return normalise_flags(data)
    except (TypeError, ValueError):
        pass
    return set()


class MailStore:
    def __init__(self, path: Path | str):
        self._memory = str(path).strip() == ":memory:"
        self.path = Path(path)
        if not self._memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            ":memory:" if self._memory else str(self.path),
            timeout=15,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=OFF")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
    @property
    def is_memory(self) -> bool:
        return self._memory

    # ------------------------------------------------------------------ folders
    def save_folders(self, account_email: str, folders: list[Folder]) -> None:
        account = _account_key(account_email)
        now = time.time()
        rows = [
            (
                account,
                folder.name,
                folder.role,
                json.dumps(sorted(folder.flags), ensure_ascii=False),
                folder.delimiter,
                now,
            )
            for folder in folders
        ]
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO folders(account, name, role, flags, delimiter, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(account, name) DO UPDATE SET
                    role=excluded.role,
                    flags=excluded.flags,
                    delimiter=excluded.delimiter,
                    updated_at=excluded.updated_at
                """,
                rows,
            )
            self._conn.commit()

    def note_uidvalidity(
        self,
        account_email: str,
        folder_name: str,
        role: str,
        uidvalidity: int,
    ) -> bool:
        """Record UIDVALIDITY, discarding stale cached content when it changes."""
        account = _account_key(account_email)
        changed = False
        with self._lock:
            row = self._conn.execute(
                "SELECT uidvalidity FROM folders WHERE account=? AND name=?",
                (account, folder_name),
            ).fetchone()
            previous = int(row["uidvalidity"]) if row else 0
            if previous and uidvalidity and previous != int(uidvalidity):
                self._conn.execute(
                    "DELETE FROM headers WHERE account=? AND folder=?",
                    (account, folder_name),
                )
                self._conn.execute(
                    "DELETE FROM bodies WHERE account=? AND folder=?",
                    (account, folder_name),
                )
                changed = True
            self._conn.execute(
                """
                INSERT INTO folders(account, name, role, uidvalidity, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(account, name) DO UPDATE SET
                    role=excluded.role,
                    uidvalidity=excluded.uidvalidity,
                    updated_at=excluded.updated_at
                """,
                (account, folder_name, role, int(uidvalidity or 0), time.time()),
            )
            self._conn.commit()
        return changed

    def get_cached_uidvalidity(self, account_email: str, folder_name: str) -> int:
        account = _account_key(account_email)
        with self._lock:
            row = self._conn.execute(
                "SELECT uidvalidity FROM folders WHERE account=? AND name=?",
                (account, folder_name),
            ).fetchone()
            return int(row["uidvalidity"]) if row else 0

    # ------------------------------------------------------------------ headers
    def cache_headers(
        self,
        account_email: str,
        folder_name: str,
        uidvalidity: int,
        headers: list[MessageHeader],
    ) -> None:
        account = _account_key(account_email)
        if not headers:
            return
        rows = [
            (
                account,
                folder_name,
                int(uidvalidity or 0),
                int(header.uid),
                header.subject,
                header.from_name,
                header.from_addr,
                header.to_display,
                header.cc_display,
                header.reply_to,
                float(header.date_ts or 0.0),
                int(header.size or 0),
                _flags_json(header.flags),
                header.snippet,
                1 if header.has_attachments else 0,
                header.message_id,
            )
            for header in headers
        ]
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO headers(
                    account, folder, uidvalidity, uid, subject, from_name,
                    from_addr, to_display, cc_display, reply_to, date_ts, size,
                    flags, snippet, has_attachments, message_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account, folder, uidvalidity, uid) DO UPDATE SET
                    subject=excluded.subject,
                    from_name=excluded.from_name,
                    from_addr=excluded.from_addr,
                    to_display=excluded.to_display,
                    cc_display=excluded.cc_display,
                    reply_to=excluded.reply_to,
                    date_ts=CASE WHEN excluded.date_ts > 0
                                 THEN excluded.date_ts ELSE headers.date_ts END,
                    size=CASE WHEN excluded.size > 0
                              THEN excluded.size ELSE headers.size END,
                    flags=excluded.flags,
                    message_id=CASE WHEN excluded.message_id != ''
                                    THEN excluded.message_id
                                    ELSE headers.message_id END
                """,
                rows,
            )
            self._prune_headers(
                account, folder_name, int(uidvalidity or 0), HEADERS_PER_FOLDER_MAX
            )
            self._conn.commit()

    def _prune_headers(
        self, account: str, folder_name: str, uidvalidity: int, keep: int
    ) -> None:
        self._conn.execute(
            """
            DELETE FROM headers
            WHERE rowid IN (
                SELECT rowid FROM headers
                WHERE account=? AND folder=? AND uidvalidity=?
                ORDER BY date_ts DESC, uid DESC
                LIMIT -1 OFFSET ?
            )
            """,
            (account, folder_name, int(uidvalidity), max(0, int(keep))),
        )

    def get_cached_page(
        self,
        account_email: str,
        folder_name: str,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[MessageHeader], int, int]:
        """Return (headers newest-first, total cached, uidvalidity)."""
        account = _account_key(account_email)
        with self._lock:
            row = self._conn.execute(
                "SELECT uidvalidity FROM folders WHERE account=? AND name=?",
                (account, folder_name),
            ).fetchone()
            if row:
                uidvalidity = int(row["uidvalidity"])
            else:
                fallback = self._conn.execute(
                    "SELECT MAX(uidvalidity) AS v FROM headers WHERE account=? AND folder=?",
                    (account, folder_name),
                ).fetchone()
                uidvalidity = int(fallback["v"] or 0) if fallback else 0
            if uidvalidity <= 0:
                return [], 0, 0
            total_row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM headers "
                "WHERE account=? AND folder=? AND uidvalidity=?",
                (account, folder_name, uidvalidity),
            ).fetchone()
            total = int(total_row["c"] or 0) if total_row else 0
            rows = self._conn.execute(
                """
                SELECT uid, subject, from_name, from_addr, to_display, cc_display,
                       reply_to, date_ts, size, flags, snippet, has_attachments,
                       message_id
                FROM headers
                WHERE account=? AND folder=? AND uidvalidity=?
                ORDER BY date_ts DESC, uid DESC
                LIMIT ? OFFSET ?
                """,
                (account, folder_name, uidvalidity, int(limit), int(offset)),
            ).fetchall()
        return [self._row_to_header(row) for row in rows], total, uidvalidity

    def get_preview_map(
        self,
        account_email: str,
        folder_name: str,
        uidvalidity: int,
        uids: Iterable[int],
    ) -> dict[int, tuple[str, bool]]:
        account = _account_key(account_email)
        wanted = [int(uid) for uid in uids]
        if not wanted:
            return {}
        output: dict[int, tuple[str, bool]] = {}
        with self._lock:
            for start in range(0, len(wanted), 400):
                chunk = wanted[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = self._conn.execute(
                    "SELECT uid, snippet, has_attachments FROM headers "
                    "WHERE account=? AND folder=? AND uidvalidity=? "
                    f"AND uid IN ({placeholders})",
                    (account, folder_name, int(uidvalidity), *chunk),
                ).fetchall()
                for row in rows:
                    output[int(row["uid"])] = (
                        str(row["snippet"] or ""),
                        bool(row["has_attachments"]),
                    )
        return output

    def update_preview(
        self,
        account_email: str,
        folder_name: str,
        uidvalidity: int,
        uid: int,
        snippet: str,
        has_attachments: bool,
    ) -> None:
        account = _account_key(account_email)
        with self._lock:
            self._conn.execute(
                "UPDATE headers SET snippet=?, has_attachments=? "
                "WHERE account=? AND folder=? AND uidvalidity=? AND uid=?",
                (
                    str(snippet or ""),
                    1 if has_attachments else 0,
                    account,
                    folder_name,
                    int(uidvalidity),
                    int(uid),
                ),
            )
            self._conn.commit()

    def apply_flag(
        self,
        account_email: str,
        folder_name: str,
        uidvalidity: int,
        uid: int,
        flag: str,
        enabled: bool,
    ) -> set[str]:
        account = _account_key(account_email)
        normalized = normalise_flags([flag])
        if not normalized:
            return set()
        wanted = next(iter(normalized))
        with self._lock:
            row = self._conn.execute(
                "SELECT flags FROM headers WHERE account=? AND folder=? "
                "AND uidvalidity=? AND uid=?",
                (account, folder_name, int(uidvalidity), int(uid)),
            ).fetchone()
            flags = _flags_from_json(row["flags"]) if row else set()
            if enabled:
                flags.add(wanted)
            else:
                flags.discard(wanted)
            if row:
                self._conn.execute(
                    "UPDATE headers SET flags=? WHERE account=? AND folder=? "
                    "AND uidvalidity=? AND uid=?",
                    (
                        _flags_json(flags),
                        account,
                        folder_name,
                        int(uidvalidity),
                        int(uid),
                    ),
                )
                self._conn.commit()
        return flags

    def remove_message(
        self,
        account_email: str,
        folder_name: str,
        uidvalidity: int,
        uid: int,
    ) -> None:
        account = _account_key(account_email)
        with self._lock:
            self._conn.execute(
                "DELETE FROM headers WHERE account=? AND folder=? "
                "AND uidvalidity=? AND uid=?",
                (account, folder_name, int(uidvalidity), int(uid)),
            )
            self._conn.execute(
                "DELETE FROM bodies WHERE account=? AND folder=? "
                "AND uidvalidity=? AND uid=?",
                (account, folder_name, int(uidvalidity), int(uid)),
            )
            self._conn.commit()

    # -------------------------------------------------------------------- bodies
    def cache_body(
        self,
        account_email: str,
        folder_name: str,
        uidvalidity: int,
        uid: int,
        raw: bytes,
    ) -> None:
        account = _account_key(account_email)
        if not raw:
            return
        now = time.time()
        try:
            compressed = zlib.compress(raw, 6)
        except zlib.error:
            return
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO bodies(account, folder, uidvalidity, uid, raw,
                                   raw_size, cached_at, last_access)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account, folder, uidvalidity, uid) DO UPDATE SET
                    raw=excluded.raw,
                    raw_size=excluded.raw_size,
                    cached_at=excluded.cached_at,
                    last_access=excluded.last_access
                """,
                (
                    account,
                    folder_name,
                    int(uidvalidity),
                    int(uid),
                    compressed,
                    len(raw),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            if not self._memory:
                self._prune_bodies_by_budget(account, BODY_CACHE_MAX_BYTES)

    def _prune_bodies_by_budget(self, account: str, max_bytes: int) -> int:
        """Delete oldest bodies for ``account`` until the total is under budget."""
        rows = self._conn.execute(
            "SELECT uid, folder, uidvalidity, raw_size FROM bodies "
            "WHERE account=? ORDER BY last_access DESC, uid DESC",
            (account,),
        ).fetchall()
        total = sum(int(row["raw_size"] or 0) for row in rows)
        overflow = total - max(0, int(max_bytes))
        removed = 0
        for row in reversed(rows):
            if overflow <= 0:
                break
            self._conn.execute(
                "DELETE FROM bodies WHERE account=? AND folder=? AND "
                "uidvalidity=? AND uid=?",
                (
                    account,
                    row["folder"],
                    int(row["uidvalidity"]),
                    int(row["uid"]),
                ),
            )
            overflow -= int(row["raw_size"] or 0)
            removed += 1
        if removed:
            self._conn.commit()
        return removed

    def prune_bodies_by_budget(self, max_bytes: int = BODY_CACHE_MAX_BYTES) -> int:
        """Public entry point for settings or maintenance; returns rows removed."""
        removed = 0
        with self._lock:
            for (account,) in self._conn.execute(
                "SELECT DISTINCT account FROM bodies"
            ).fetchall():
                removed += self._prune_bodies_by_budget(account, max_bytes)
        return removed

    def get_body(
        self,
        account_email: str,
        folder_name: str,
        uidvalidity: int,
        uid: int,
    ) -> Optional[bytes]:
        account = _account_key(account_email)
        with self._lock:
            row = self._conn.execute(
                "SELECT raw FROM bodies WHERE account=? AND folder=? "
                "AND uidvalidity=? AND uid=?",
                (account, folder_name, int(uidvalidity), int(uid)),
            ).fetchone()
            if not row:
                return None
            try:
                raw = zlib.decompress(row["raw"])
            except (zlib.error, TypeError):
                self._conn.execute(
                    "DELETE FROM bodies WHERE account=? AND folder=? "
                    "AND uidvalidity=? AND uid=?",
                    (account, folder_name, int(uidvalidity), int(uid)),
                )
                self._conn.commit()
                return None
            self._conn.execute(
                "UPDATE bodies SET last_access=? WHERE account=? AND folder=? "
                "AND uidvalidity=? AND uid=?",
                (
                    time.time(),
                    account,
                    folder_name,
                    int(uidvalidity),
                    int(uid),
                ),
            )
            self._conn.commit()
            return raw

    # ------------------------------------------------------------------- cache
    def clear_cache(self, account_email: Optional[str] = None) -> None:
        with self._lock:
            if account_email:
                account = _account_key(account_email)
                self._conn.execute("DELETE FROM headers WHERE account=?", (account,))
                self._conn.execute("DELETE FROM bodies WHERE account=?", (account,))
                self._conn.execute("DELETE FROM folders WHERE account=?", (account,))
            else:
                self._conn.execute("DELETE FROM headers")
                self._conn.execute("DELETE FROM bodies")
                self._conn.execute("DELETE FROM folders")
            self._conn.commit()

    def cache_stats(self, account_email: Optional[str] = None) -> dict:
        with self._lock:
            if account_email:
                account = _account_key(account_email)
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n, COALESCE(SUM(raw_size),0) AS s "
                    "FROM bodies WHERE account=?",
                    (account,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n, COALESCE(SUM(raw_size),0) AS s FROM bodies"
                ).fetchone()
            body_count = int(row["n"] or 0) if row else 0
            raw_bytes = int(row["s"] or 0) if row else 0
        file_size = 0
        try:
            file_size = self.path.stat().st_size
        except OSError:
            pass
        return {
            "body_count": body_count,
            "raw_bytes": raw_bytes,
            "db_bytes": file_size,
        }

    def prune_bodies(self, older_than_days: int = 60) -> int:
        cutoff = time.time() - max(1, int(older_than_days)) * 86400
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM bodies WHERE last_access < ?", (cutoff,)
            )
            self._conn.commit()
            return int(cursor.rowcount or 0)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _row_to_header(row: sqlite3.Row) -> MessageHeader:
        return MessageHeader(
            uid=int(row["uid"]),
            subject=str(row["subject"] or ""),
            from_name=str(row["from_name"] or ""),
            from_addr=str(row["from_addr"] or ""),
            to_display=str(row["to_display"] or ""),
            cc_display=str(row["cc_display"] or ""),
            reply_to=str(row["reply_to"] or ""),
            date_ts=float(row["date_ts"] or 0.0),
            size=int(row["size"] or 0),
            flags=_flags_from_json(row["flags"]),
            snippet=str(row["snippet"] or ""),
            has_attachments=bool(row["has_attachments"]),
            message_id=str(row["message_id"] or ""),
        )
