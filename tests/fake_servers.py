"""Tiny in-process IMAP/SMTP servers used by the integration tests.

They are intentionally small, but speak enough of the wire protocol to exercise
the real imaplib/smtplib client code (including literals, quoted mailbox names,
UID operations, APPEND and SMTP AUTH).
"""

from __future__ import annotations

import base64
import re
import socket
import socketserver
import threading
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate


def _quote(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _body_structure(raw: bytes) -> tuple[str, dict[str, bytes]]:
    """Build a BODYSTRUCTURE value and its section payloads for a message."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    sections: dict[str, bytes] = {}

    def payload_bytes(part) -> bytes:
        payload = part.get_payload(decode=False)
        if isinstance(payload, list):
            return b""
        if isinstance(payload, str):
            return payload.encode("utf-8", "surrogateescape")
        return bytes(payload or b"")

    def params_text(part) -> str:
        pairs: list[str] = []
        keys: set[str] = set()
        for key, value in (part.get_params() or [])[1:]:
            pairs.append(f"{_quote(key)} {_quote(str(value))}")
            keys.add(str(key).casefold())
        charset = part.get_content_charset()
        if charset and "charset" not in keys:
            pairs.append(f'"CHARSET" {_quote(charset)}')
        return "(" + " ".join(pairs) + ")" if pairs else "NIL"

    def disposition_text(part) -> str:
        disposition = part.get_content_disposition()
        if not disposition and not part.get_filename():
            return "NIL"
        kind = disposition or "attachment"
        filename = part.get_filename() or ""
        if filename:
            return f"({_quote(kind)} (\"FILENAME\" {_quote(filename)}))"
        return f"({_quote(kind)} NIL)"

    def node(part, path: str) -> str:
        if part.is_multipart():
            children = list(part.iter_parts())
            nodes = []
            for index, child in enumerate(children, start=1):
                child_path = f"{path}.{index}" if path else str(index)
                nodes.append(node(child, child_path))
            subtype = (part.get_content_subtype() or "mixed").upper()
            return (
                "("
                + "".join(nodes)
                + f" {_quote(subtype)} NIL NIL NIL NIL)"
            )
        payload = payload_bytes(part)
        sections[path or "1"] = payload
        maintype = (part.get_content_maintype() or "application").upper()
        subtype = (part.get_content_subtype() or "octet-stream").upper()
        content_id = part.get("Content-ID") or "NIL"
        if content_id != "NIL":
            content_id = _quote(str(content_id).strip())
        encoding = (part.get("Content-Transfer-Encoding") or "7BIT").upper()
        return (
            "("
            f"{_quote(maintype)} {_quote(subtype)} {params_text(part)} "
            f"{content_id} NIL {_quote(encoding)} {len(payload)} NIL "
            f"{disposition_text(part)} NIL NIL)"
        )

    root_path = "" if message.is_multipart() else "1"
    return node(message, root_path), sections



def _make_raw(subject: str, sender: str, uid: int) -> bytes:
    message = EmailMessage(policy=policy.default)
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = "Receiver <me@example.com>"
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = f"<message-{uid}@example.com>"
    message.set_content(f"这是第 {uid} 封测试邮件的正文。\nHello IMAP.")
    message.add_alternative(
        f"<html><body><p>这是第 {uid} 封测试邮件的 <b>HTML</b> 正文。</p></body></html>",
        subtype="html",
    )
    message.add_attachment(
        b"attachment-bytes",
        maintype="application",
        subtype="octet-stream",
        filename=f"file-{uid}.bin",
    )
    return message.as_bytes()


def _header_blob(raw: bytes) -> bytes:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    fields = (
        "Date",
        "From",
        "To",
        "Cc",
        "Subject",
        "Message-ID",
        "In-Reply-To",
        "References",
        "Reply-To",
        "Content-Type",
    )
    lines = []
    for field in fields:
        if message[field] is not None:
            lines.append(f"{field}: {message[field]}\r\n".encode("utf-8", "replace"))
    return b"".join(lines) + b"\r\n"


class _ThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class FakeIMAPServer:
    def __init__(self):
        self.uidvalidity = 4242
        self.messages = []
        for uid, subject, sender, flags in (
            (101, "测试邮件一：你好", "山野计划 <hello@example.com>", {"\\Seen"}),
            (102, "测试邮件二：项目进度", "周雨 <yu@example.com>", {"\\Flagged"}),
            (103, "Test message three", "Sender <s@example.com>", set()),
        ):
            raw = _make_raw(subject, sender, uid)
            self.messages.append(
                {
                    "uid": uid,
                    "raw": raw,
                    "header": _header_blob(raw),
                    "flags": set(flags),
                    "mailbox": "INBOX",
                }
            )
        self.logins: list[tuple[str, str]] = []
        self.commands: list[str] = []
        self.appended: list[bytes] = []
        self.selected_mailbox = "INBOX"
        self.appended_folder = ""
        handler = self._handler_class()
        self.server = _ThreadingServer(("127.0.0.1", 0), handler)
        self.server.fake = self
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def host(self):
        return "127.0.0.1"

    @property
    def port(self):
        return self.server.server_address[1]

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def messages_for(self, mailbox: str):
        return [m for m in self.messages if m["mailbox"] == mailbox]

    def _handler_class(self):
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    self._loop()
                except (ConnectionError, OSError):
                    pass

            def _loop(self):
                server = outer
                self.wfile.write(b"* OK QMailDesk fake IMAP ready\r\n")
                while True:
                    line = self.rfile.readline()
                    if not line:
                        return
                    stripped = line.rstrip(b"\r\n")
                    if not stripped:
                        continue
                    parts = stripped.split(b" ", 2)
                    if len(parts) < 2:
                        continue
                    tag = parts[0]
                    command = parts[1].upper()
                    rest = parts[2] if len(parts) > 2 else b""
                    server.commands.append(stripped.decode("utf-8", "replace"))
                    if command == b"CAPABILITY":
                        self.wfile.write(
                            b"* CAPABILITY IMAP4rev1 ID MOVE UIDPLUS\r\n"
                            + tag
                            + b" OK CAPABILITY completed\r\n"
                        )
                    elif command == b"LOGIN":
                        match = re.match(
                            rb'(\S+|"(?:\\.|[^"])*")\s+("(?:\\.|[^"])*")', rest
                        )
                        if match:
                            user = match.group(1).strip(b'"').decode("utf-8", "replace")
                            password = match.group(2).strip(b'"').decode("utf-8", "replace")
                            server.logins.append((user, password))
                        self.wfile.write(tag + b" OK LOGIN completed\r\n")
                    elif command == b"ID":
                        self.wfile.write(
                            b'* ID ("name" "QMailDesk" "version" "test")\r\n'
                            + tag
                            + b" OK ID completed\r\n"
                        )
                    elif command == b"LIST":
                        lines = [
                            b'* LIST (\\HasNoChildren) "/" "INBOX"',
                            b'* LIST (\\HasNoChildren \\Sent) "/" "Sent Messages"',
                            b'* LIST (\\HasNoChildren \\Drafts) "/" "Drafts"',
                            b'* LIST (\\HasNoChildren \\Trash) "/" "Deleted Messages"',
                            b'* LIST (\\HasNoChildren \\Junk) "/" "Junk"',
                            b'* LIST (\\HasNoChildren) "/" "&U,BTFw-"',
                            b'* LIST (\\Noselect \\HasChildren) "/" "Parent"',
                        ]
                        for item in lines:
                            self.wfile.write(item + b"\r\n")
                        self.wfile.write(tag + b" OK LIST completed\r\n")
                    elif command == b"SELECT":
                        match = re.search(rb'"((?:\\.|[^"])*)"', rest)
                        mailbox = (
                            match.group(1).decode("utf-8", "replace")
                            if match
                            else "INBOX"
                        )
                        server.selected_mailbox = mailbox
                        msgs = server.messages_for(mailbox)
                        self.wfile.write(b"* FLAGS (\\Seen \\Answered \\Flagged \\Deleted \\Draft)\r\n")
                        self.wfile.write(f"* {len(msgs)} EXISTS\r\n".encode())
                        self.wfile.write(b"* 0 RECENT\r\n")
                        self.wfile.write(
                            f"* OK [UIDVALIDITY {server.uidvalidity}] UIDs valid\r\n".encode()
                        )
                        self.wfile.write(b"* OK [UIDNEXT 200] Predicted next UID\r\n")
                        self.wfile.write(tag + b" OK [READ-WRITE] SELECT completed\r\n")
                    elif command == b"STATUS":
                        match = re.search(rb'"((?:\\.|[^"])*)"', rest)
                        mailbox = match.group(1).decode("utf-8", "replace") if match else "INBOX"
                        msgs = server.messages_for(mailbox)
                        unseen = sum(1 for m in msgs if "\\Seen" not in m["flags"])
                        self.wfile.write(
                            f'* STATUS "{mailbox}" (MESSAGES {len(msgs)} UNSEEN {unseen})\r\n'.encode()
                        )
                        self.wfile.write(tag + b" OK STATUS completed\r\n")
                    elif command == b"UID":
                        self._uid(tag, rest)
                    elif command == b"NOOP":
                        self.wfile.write(tag + b" OK NOOP completed\r\n")
                    elif command == b"APPEND":
                        self._append(tag, rest)
                    elif command == b"LOGOUT":
                        self.wfile.write(b"* BYE logging out\r\n")
                        self.wfile.write(tag + b" OK LOGOUT completed\r\n")
                        return
                    else:
                        self.wfile.write(tag + b" OK command completed\r\n")

            def _uid(self, tag: bytes, rest: bytes):
                server = outer
                sub = rest.split(b" ", 1)
                subcommand = sub[0].upper()
                args = sub[1] if len(sub) > 1 else b""
                if subcommand == b"SEARCH":
                    messages = server.messages_for(server.selected_mailbox)
                    if b"FLAGGED" in args.upper():
                        messages = [
                            m
                            for m in messages
                            if any(flag.upper() == "\\FLAGGED" for flag in m["flags"])
                        ]
                    match = re.search(rb'"((?:\\.|[^"])*)"', args)
                    if match and b"ALL" not in args.upper():
                        needle = (
                            match.group(1)
                            .decode("utf-8", "replace")
                            .replace('\\"', '"')
                            .lower()
                        )

                        def matches(record) -> bool:
                            parsed = BytesParser(policy=policy.default).parsebytes(
                                record["raw"]
                            )
                            haystack = " ".join(
                                str(parsed.get(name, ""))
                                for name in ("Subject", "From", "To", "Cc")
                            )
                            body = parsed.get_body(preferencelist=("plain", "html"))
                            if body is not None:
                                haystack += "\n" + str(body.get_content())
                            return needle in haystack.lower()

                        messages = [m for m in messages if matches(m)]
                    uids = [m["uid"] for m in messages]
                    self.wfile.write(
                        b"* SEARCH " + b" ".join(str(uid).encode() for uid in uids) + b"\r\n"
                    )
                    self.wfile.write(tag + b" OK SEARCH completed\r\n")
                elif subcommand == b"FETCH":
                    self._fetch(tag, args)
                elif subcommand == b"STORE":
                    match = re.match(
                        rb"(\d+)\s+([+-])FLAGS(?:\.SILENT)?\s+\(([^)]*)\)",
                        args,
                        re.IGNORECASE,
                    )
                    if not match:
                        self.wfile.write(tag + b" BAD STORE syntax\r\n")
                        return
                    uid = int(match.group(1))
                    operation = match.group(2)
                    flags = {
                        item.decode("ascii", "replace")
                        for item in match.group(3).split()
                    }
                    for message in server.messages:
                        if message["uid"] == uid and message["mailbox"] == server.selected_mailbox:
                            if operation == b"+":
                                message["flags"].update(flags)
                            else:
                                message["flags"].difference_update(flags)
                            flag_text = " ".join(sorted(message["flags"]))
                            self.wfile.write(
                                f"* 1 FETCH (UID {uid} FLAGS ({flag_text}))\r\n".encode()
                            )
                            break
                    self.wfile.write(tag + b" OK STORE completed\r\n")
                elif subcommand in {b"MOVE", b"COPY"}:
                    self.wfile.write(tag + b" OK UID " + subcommand + b" completed\r\n")
                elif subcommand == b"EXPUNGE":
                    self.wfile.write(tag + b" OK UID EXPUNGE completed\r\n")
                else:
                    self.wfile.write(tag + b" OK UID command completed\r\n")

            def _fetch(self, tag: bytes, args: bytes):
                server = outer
                match = re.match(rb"([\d,]+)\s+(.+)$", args, re.DOTALL)
                if not match:
                    self.wfile.write(tag + b" BAD FETCH syntax\r\n")
                    return
                uids = [int(item) for item in match.group(1).split(b",")]
                query = match.group(2)
                wanted = [
                    message
                    for message in server.messages_for(server.selected_mailbox)
                    if message["uid"] in uids
                ]
                if b"BODYSTRUCTURE" in query and b"BODY.PEEK[" not in query:
                    for index, message in enumerate(wanted, start=1):
                        if "_structure" not in message:
                            structure, sections = _body_structure(message["raw"])
                            message["_structure"] = structure
                            message["_sections"] = sections
                        flags = " ".join(sorted(message["flags"]))
                        line = (
                            f"* {index} FETCH (UID {message['uid']} FLAGS ({flags}) "
                            f"RFC822.SIZE {len(message['raw'])} BODYSTRUCTURE "
                            f"{message['_structure']})\r\n"
                        )
                        self.wfile.write(line.encode("utf-8", "replace"))
                    self.wfile.write(tag + b" OK FETCH completed\r\n")
                    return
                if (
                    b"BODY.PEEK[" in query
                    and b"BODY.PEEK[]" not in query
                    and b"HEADER.FIELDS" not in query
                ):
                    sections_re = re.compile(
                        rb"BODY\.PEEK\[([^\]]+)\](?:<0\.(\d+)>)?", re.I
                    )
                    for index, message in enumerate(wanted, start=1):
                        if "_sections" not in message:
                            structure, sections = _body_structure(message["raw"])
                            message["_structure"] = structure
                            message["_sections"] = sections
                        available = message["_sections"]
                        flags = " ".join(sorted(message["flags"]))
                        for section, limit in sections_re.findall(query):
                            name = section.decode("ascii", "replace")
                            if name.upper() == "HEADER":
                                payload = message["header"]
                            else:
                                payload = available.get(name)
                            meta = (
                                f"* {index} FETCH (UID {message['uid']} "
                                f"FLAGS ({flags}) BODY[{name}]"
                            )
                            if limit:
                                meta = (
                                    f"* {index} FETCH (UID {message['uid']} "
                                    f"FLAGS ({flags}) BODY[{name}]<0>"
                                )
                                payload = (payload or b"")[: int(limit)]
                            if payload is None:
                                self.wfile.write(
                                    (meta + " NIL)\r\n").encode()
                                )
                                continue
                            self.wfile.write(
                                (meta + f" {{{len(payload)}}}\r\n").encode()
                            )
                            self.wfile.write(payload)
                            self.wfile.write(b")\r\n")
                    self.wfile.write(tag + b" OK FETCH completed\r\n")
                    return
                for index, message in enumerate(wanted, start=1):
                    flags = " ".join(sorted(message["flags"]))
                    common = (
                        f"* {index} FETCH (UID {message['uid']} FLAGS ({flags}) "
                        f'INTERNALDATE "04-Dec-2026 07:00:00 +0800" '
                        f"RFC822.SIZE {len(message['raw'])} "
                    ).encode()
                    if b"BODY.PEEK[]" in query or b"BODY[]" in query:
                        payload = message["raw"]
                        field = b"BODY[]"
                    else:
                        payload = message["header"]
                        field = b"BODY[HEADER.FIELDS (DATE FROM TO CC SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES REPLY-TO CONTENT-TYPE)]"
                    self.wfile.write(
                        common + field + f" {{{len(payload)}}}\r\n".encode()
                    )
                    self.wfile.write(payload)
                    self.wfile.write(b")\r\n")
                self.wfile.write(tag + b" OK FETCH completed\r\n")

            def _append(self, tag: bytes, rest: bytes):
                server = outer
                match = re.search(rb"\{(\d+)\}\s*$", rest)
                folder_match = re.search(rb'"((?:\\.|[^"])*)"', rest)
                server.appended_folder = (
                    folder_match.group(1).decode("utf-8", "replace")
                    if folder_match
                    else ""
                )
                if not match:
                    self.wfile.write(tag + b" BAD APPEND requires literal\r\n")
                    return
                length = int(match.group(1))
                self.wfile.write(b"+ Ready for literal data\r\n")
                payload = self.rfile.read(length)
                self.rfile.readline()
                server.appended.append(payload)
                self.wfile.write(tag + b" OK [APPENDUID 4242 999] APPEND completed\r\n")

        return Handler


class FakeSMTPServer:
    def __init__(self, username="123456@qq.com", password="test-auth-code"):
        self.username = username
        self.password = password
        self.messages: list[bytes] = []
        self.envelopes: list[tuple[str, list[str]]] = []
        self.auth_attempts: list[str] = []
        handler = self._handler_class()
        self.server = _ThreadingServer(("127.0.0.1", 0), handler)
        self.server.fake = self
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def host(self):
        return "127.0.0.1"

    @property
    def port(self):
        return self.server.server_address[1]

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _handler_class(self):
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    self._loop()
                except (ConnectionError, OSError):
                    pass

            def _loop(self):
                server = outer
                self.wfile.write(b"220 fake SMTP ready\r\n")
                mail_from = ""
                recipients: list[str] = []
                while True:
                    line = self.rfile.readline()
                    if not line:
                        return
                    text = line.decode("utf-8", "replace").rstrip("\r\n")
                    upper = text.upper()
                    if upper.startswith("EHLO"):
                        self.wfile.write(
                            b"250-fake.smtp\r\n"
                            b"250-SIZE 52428800\r\n"
                            b"250-8BITMIME\r\n"
                            b"250 AUTH PLAIN LOGIN\r\n"
                        )
                    elif upper.startswith("HELO"):
                        self.wfile.write(b"250 fake\r\n")
                    elif upper.startswith("AUTH PLAIN"):
                        parts = text.split()
                        if len(parts) >= 3:
                            token = parts[2]
                        else:
                            self.wfile.write(b"334 \r\n")
                            token = self.rfile.readline().decode("ascii", "replace").strip()
                        try:
                            decoded = base64.b64decode(token).decode("utf-8", "replace")
                        except Exception:
                            decoded = ""
                        server.auth_attempts.append(decoded)
                        pieces = decoded.split("\x00")
                        password = pieces[-1] if pieces else ""
                        if password == server.password and (len(pieces) < 2 or pieces[-2] == server.username):
                            self.wfile.write(b"235 2.7.0 Authentication successful\r\n")
                        else:
                            self.wfile.write(b"535 5.7.8 Authentication failed\r\n")
                    elif upper.startswith("AUTH LOGIN"):
                        self.wfile.write(b"334 VXNlcm5hbWU6\r\n")
                        user_b64 = self.rfile.readline().strip()
                        self.wfile.write(b"334 UGFzc3dvcmQ6\r\n")
                        password_b64 = self.rfile.readline().strip()
                        try:
                            user = base64.b64decode(user_b64).decode("utf-8", "replace")
                            password = base64.b64decode(password_b64).decode("utf-8", "replace")
                        except Exception:
                            user = password = ""
                        server.auth_attempts.append(f"{user}\x00{user}\x00{password}")
                        if user == server.username and password == server.password:
                            self.wfile.write(b"235 2.7.0 Authentication successful\r\n")
                        else:
                            self.wfile.write(b"535 5.7.8 Authentication failed\r\n")
                    elif upper.startswith("MAIL FROM:"):
                        match = re.search(r"<([^>]*)>", text)
                        mail_from = match.group(1) if match else ""
                        self.wfile.write(b"250 2.1.0 OK\r\n")
                    elif upper.startswith("RCPT TO:"):
                        match = re.search(r"<([^>]*)>", text)
                        recipients.append(match.group(1) if match else "")
                        self.wfile.write(b"250 2.1.5 OK\r\n")
                    elif upper == "DATA":
                        self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                        chunks = []
                        while True:
                            data_line = self.rfile.readline()
                            if not data_line:
                                return
                            if data_line in (b".\r\n", b".\n"):
                                break
                            if data_line.startswith(b".."):
                                data_line = data_line[1:]
                            chunks.append(data_line)
                        payload = b"".join(chunks)
                        server.messages.append(payload)
                        server.envelopes.append((mail_from, list(recipients)))
                        self.wfile.write(b"250 2.0.0 Message accepted\r\n")
                        mail_from = ""
                        recipients = []
                    elif upper.startswith("RSET"):
                        self.wfile.write(b"250 OK\r\n")
                    elif upper.startswith("NOOP"):
                        self.wfile.write(b"250 OK\r\n")
                    elif upper.startswith("QUIT"):
                        self.wfile.write(b"221 Bye\r\n")
                        return
                    else:
                        self.wfile.write(b"250 OK\r\n")

        return Handler
