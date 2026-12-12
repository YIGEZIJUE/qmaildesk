"""Parsing of IMAP LIST replies and system-folder role detection.

Every provider names its special folders differently: QQ Mail uses
``Sent Messages`` / ``已发送``, Outlook uses ``Sent Items``, Gmail exposes
``[Gmail]/Sent Mail`` together with SPECIAL-USE flags, and localized servers
translate everything.  Roles are resolved in this order:

1. the mailbox is ``INBOX``;
2. a SPECIAL-USE flag (RFC 6154) says what it is;
3. the leaf name matches a known English/localized name.

Unknown folders simply get the ``other`` role and are shown as-is.
"""

from __future__ import annotations

import re
from typing import Optional

from .imap_utf7 import decode as decode_utf7
from .models import Folder

#: Names used when a server does not send SPECIAL-USE flags.  Keys are the
#: canonical role, values are case-folded leaf names.  Keep this table
#: conservative: a wrong guess is worse than an extra folder in the sidebar.
_ROLE_NAMES: dict[str, set[str]] = {
    "sent": {
        "sent",
        "sent messages",
        "sent items",
        "sent mail",
        "sent folder",
        "sent-mail",
        "已发送",
        "已发送邮件",
        "已发邮件",
        "发送",
        "送信済み",
        "送信済みメール",
        "送信済みアイテム",
        "보낸메일함",
        "보낸 편지함",
        "gesendet",
        "gesendete objekte",
        "gesendete elemente",
        "elements envoyés",
        "éléments envoyés",
        "élément envoyé",
        "envoyés",
        "envoyes",
        "enviados",
        "elementos enviados",
        "itens enviados",
        "отправленные",
        "отправлено",
        "inviati",
        "posta inviata",
        "elementi inviati",
        "verzonden",
        "verzonden items",
        "wysłane",
        "wyslane",
        "elementy wysłane",
        "gönderilmiş öğeler",
        "gönderilenler",
        "gönderilmiş",
    },
    "drafts": {
        "drafts",
        "draft",
        "草稿",
        "草稿箱",
        "下書き",
        "下書き保存",
        "임시보관함",
        "임시 보관함",
        "entwürfe",
        "entwuerfe",
        "brouillons",
        "borradores",
        "rascunhos",
        "черновики",
        "bozze",
        "concepten",
        "wersje robocze",
        "taslaklar",
    },
    "trash": {
        "trash",
        "deleted",
        "deleted messages",
        "deleted items",
        "bin",
        "recycle bin",
        "已删除",
        "已删除邮件",
        "垃圾箱",
        "回收站",
        "ゴミ箱",
        "削除済み",
        "削除済みアイテム",
        "휴지통",
        "삭제된 편지함",
        "papierkorb",
        "gelöscht",
        "geloescht",
        "gelöschte elemente",
        "gelöschte objekte",
        "corbeille",
        "éléments supprimés",
        "papelera",
        "elementos eliminados",
        "itens excluídos",
        "itens excluidos",
        "lixeira",
        "корзина",
        "удаленные",
        "удалённые",
        "cestino",
        "posta eliminata",
        "elementi eliminati",
        "prullenbak",
        "verwijderde items",
        "kosz",
        "elementy usunięte",
        "çöp kutusu",
        "cop kutusu",
    },
    "junk": {
        "junk",
        "junk e-mail",
        "junk email",
        "junk mail",
        "junk-e-mail",
        "spam",
        "bulk mail",
        "垃圾邮件",
        "广告邮件",
        "不明邮件",
        "迷惑メール",
        "迷惑メールフォルダ",
        "스팸",
        "스팸함",
        "정크 메일",
        "spamverdacht",
        "unerwünschte e-mail",
        "unwuenschte e-mail",
        "indésirables",
        "indesirables",
        "courrier indésirable",
        "correo no deseado",
        "lixo eletrônico",
        "lixo eletronico",
        "спам",
        "posta indesiderata",
        "ongewenste e-mail",
        "gereksiz e-posta",
    },
    "archive": {
        "archive",
        "archives",
        "archived",
        "归档",
        "归档邮件",
        "存档",
        "アーカイブ",
        "보관",
        "보관함",
        "archiv",
        "archiviert",
        "archivo",
        "arquivo",
        "архив",
        "archivio",
        "archief",
        "archiwum",
        "arşiv",
    },
    "flagged": {
        "starred",
        "flagged",
        "flagged mail",
        "important",
        "星标",
        "星标邮件",
        "已加星标",
        "重要邮件",
        "スター付き",
        "별표",
        "별표 편지함",
        "markiert",
        "suivis",
        "destacados",
        "помеченные",
        "preferiti",
        "sterren",
        "oznaczone",
        "yıldızlı",
    },
    "all": {
        "all mail",
        "all messages",
        "all",
        "所有邮件",
        "全部邮件",
        "すべてのメール",
        "모든메일",
        "모든 메일",
        "alle nachrichten",
        "tous les messages",
        "todos",
        "todos os e-mails",
        "все сообщения",
        "tutti i messaggi",
        "alle berichten",
        "wszystkie wiadomości",
        "tüm postalar",
    },
}

_FLAG_ROLES = {
    "\\INBOX": "inbox",
    "\\SENT": "sent",
    "\\DRAFTS": "drafts",
    "\\TRASH": "trash",
    "\\JUNK": "junk",
    "\\SPAM": "junk",
    "\\ARCHIVE": "archive",
    "\\ALL": "all",
    "\\ALLMAIL": "all",
    "\\FLAGGED": "flagged",
    "\\STARRED": "flagged",
}

_LIST_RE = re.compile(
    rb"^\((?P<flags>[^)]*)\)\s+(?P<delimiter>NIL|\"(?:[^\"\\]|\\.)*\")\s+(?P<name>.+)$",
    re.IGNORECASE,
)
_LEAF_SPLIT = re.compile(r"[\\./]")


def _unquote(value: bytes) -> str:
    text = value.decode("utf-8", "replace")
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        text = text[1:-1]
        text = re.sub(r"\\(.)", r"\1", text)
    return text


def _leaf_name(name: str) -> str:
    """Last path component, without a Gmail-style ``[Gmail]`` prefix."""
    text = name.strip()
    for prefix in ("[gmail]", "[google mail]", "[gmail]/", "[google mail]/"):
        if text.casefold().startswith(prefix):
            text = text[len(prefix) :].lstrip("/")
            break
    leaf = _LEAF_SPLIT.split(text)[-1].strip()
    return leaf.casefold()


def _role_from_name(name: str, flags: set[str]) -> str:
    if name.upper() == "INBOX":
        return "inbox"
    for flag, role in _FLAG_ROLES.items():
        if flag in flags:
            return role
    leaf = _leaf_name(name)
    for role, names in _ROLE_NAMES.items():
        if leaf in names:
            return role
    return "other"


def parse_list_line(line: bytes) -> Optional[Folder]:
    """Parse one untagged LIST response, or return None if it is unusable."""
    if not isinstance(line, (bytes, bytearray)):
        return None
    match = _LIST_RE.match(bytes(line).strip())
    if not match:
        return None
    flags = {
        token.decode("ascii", "ignore").upper()
        for token in match.group("flags").split()
        if token.startswith(b"\\") or token.startswith(b"$")
    }
    delimiter = _unquote(match.group("delimiter"))
    if delimiter.upper() == "NIL":
        delimiter = ""
    raw_name = match.group("name").strip()
    if raw_name.startswith(b"{"):
        # Literal mailbox names are rare and hard to reconstruct from the
        # imaplib response without the original parser state.  Skip instead of
        # showing a corrupt folder.
        return None
    encoded_name = _unquote(raw_name)
    if not encoded_name:
        return None
    name = decode_utf7(encoded_name)
    selectable = not ({"\\NOSELECT", "\\NONEXISTENT"} & flags)
    return Folder(
        name=name,
        delimiter=delimiter,
        flags=flags,
        role=_role_from_name(name, flags),
        selectable=selectable,
    )


def parse_list_response(lines) -> list[Folder]:
    folders: list[Folder] = []
    seen: set[str] = set()
    for line in lines or []:
        if not line:
            continue
        if isinstance(line, tuple):
            line = b" ".join(part for part in line if isinstance(part, bytes))
        folder = parse_list_line(line)
        if not folder or not folder.selectable or folder.name in seen:
            continue
        seen.add(folder.name)
        folders.append(folder)
    return folders


_ROLE_ORDER = {
    "inbox": 0,
    "flagged": 1,
    "sent": 2,
    "drafts": 3,
    "archive": 4,
    "junk": 5,
    "trash": 6,
    "all": 7,
    "other": 20,
}

#: Name of the synthetic, cross-folder Starred mailbox in the sidebar.
STARRED_FOLDER_NAME = "__qmaildesk_starred__"


def make_starred_folder() -> Folder:
    return Folder(name=STARRED_FOLDER_NAME, role="flagged", selectable=True)


def sort_folders(folders: list[Folder]) -> list[Folder]:
    def key(folder: Folder):
        return (_ROLE_ORDER.get(folder.role, 20), folder.name.casefold())

    return sorted(folders, key=key)


def find_role(folders: list[Folder], role: str) -> Optional[Folder]:
    for folder in folders:
        if folder.role == role:
            return folder
    return None


def find_trash(folders: list[Folder]) -> Optional[Folder]:
    """Prefer the trash role, then a folder named like trash."""
    folder = find_role(folders, "trash")
    if folder is not None:
        return folder
    for candidate in folders:
        leaf = _leaf_name(candidate.name)
        if leaf in _ROLE_NAMES["trash"]:
            return candidate
    return None
