"""Compose, reply and forward window."""

from __future__ import annotations

import html as html_lib
import logging
from pathlib import Path
from typing import Optional
from uuid import uuid4

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QFont,
    QFontMetrics,
    QKeySequence,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
    QTextListFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import providers
from ..icons import icon
from ..mail_utils import (
    AddressError,
    format_date_full,
    format_size,
    parse_address_list,
    sanitize_filename,
)
from ..models import (
    Account,
    ComposeRequest,
    MAX_ATTACHMENT_BYTES,
    OutgoingAttachment,
    ParsedMessage,
)
from ..sanitizer import html_to_text
from ..theme import C
from .common import Avatar, FlowLayout, IconButton

LOG = logging.getLogger(__name__)


def _display_pair(name: str, address: str) -> str:
    if not name:
        return address
    if any(ch in name for ch in ',;<>"'):
        name = '"' + name.replace('"', '\\"') + '"'
    return f"{name} <{address}>"


def _pairs_text(pairs: list[tuple[str, str]]) -> str:
    return "; ".join(_display_pair(name, address) for name, address in pairs)


def _subject_with_prefix(subject: str, prefix: str) -> str:
    cleaned = " ".join((subject or "").split())
    low = cleaned.lower()
    if prefix == "Re:" and low.startswith("re:"):
        return cleaned
    if prefix == "Fwd:" and (low.startswith("fwd:") or low.startswith("fw:")):
        return cleaned
    return f"{prefix} {cleaned}".strip()


class ComposerAttachment(QFrame):
    removeRequested = Signal(object)

    def __init__(self, attachment: OutgoingAttachment, parent=None):
        super().__init__(parent)
        self.setObjectName("AttachmentChip")
        self._attachment = attachment
        self.setFixedHeight(44)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 7, 7)
        layout.setSpacing(7)
        glyph = QLabel()
        glyph.setPixmap(icon("paperclip", C.ACCENT, 16).pixmap(16, 16))
        layout.addWidget(glyph)
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        shown = metrics.elidedText(
            sanitize_filename(attachment.filename, "attachment"),
            Qt.TextElideMode.ElideMiddle,
            180,
        )
        name = QLabel(shown)
        name.setFont(font)
        name.setStyleSheet(f"color: {C.TEXT_SOFT}; background: transparent;")
        name.setToolTip(attachment.filename)
        layout.addWidget(name)
        size = QLabel(format_size(attachment.known_size()))
        size.setStyleSheet(
            f"color: {C.SUBTLE}; font-size: 8pt; background: transparent;"
        )
        layout.addWidget(size)
        close = IconButton(
            "close", "移除附件", color=C.SUBTLE, size=12, button_size=22
        )
        close.clicked.connect(
            lambda _checked=False: self.removeRequested.emit(self._attachment)
        )
        layout.addWidget(close)


class ComposeWindow(QDialog):
    sendRequested = Signal(str, object)
    sentSuccessfully = Signal(bool, str)
    closed = Signal()

    def __init__(
        self,
        account: Account,
        parent=None,
        *,
        original: Optional[ParsedMessage] = None,
        mode: str = "new",
        reply_all: bool = False,
    ):
        super().__init__(parent)
        self.account = account
        self._original = original
        self._mode = mode if mode in {"new", "reply", "forward"} else "new"
        self._reply_all = bool(reply_all)
        self._sending = False
        self._sent = False
        self._pending_op = ""
        self._attachments: list[OutgoingAttachment] = []
        self._provider = providers.describe_account(account)
        self._attach_limit = min(
            self._provider.max_attachment_bytes, MAX_ATTACHMENT_BYTES
        )
        self._attach_limit_mb = max(1, self._attach_limit // (1024 * 1024))
        self._baseline: tuple = ()
        self._shortcuts: list[QShortcut] = []
        self._centered = False
        self._last_dir = str(Path.home())

        self.setObjectName("Composer")
        self.setWindowTitle(
            "写邮件 · QMailDesk"
            if self._mode == "new"
            else ("回复邮件 · QMailDesk" if self._mode == "reply" else "转发邮件 · QMailDesk")
        )
        self.setModal(False)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(760, 600)
        self.resize(920, 760)
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(
                min(920, max(760, available.width() - 70)),
                min(760, max(600, available.height() - 70)),
            )
        self.setStyleSheet(
            f"QDialog#Composer {{ background: {C.SURFACE}; }}"
            f"QFrame#ComposeHeader {{ background: {C.SURFACE}; "
            f"border-bottom: 1px solid {C.BORDER}; }}"
            f"QFrame#ComposeFooter {{ background: {C.SURFACE}; "
            f"border-top: 1px solid {C.BORDER}; }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._build_header(root)
        self._build_form(root)
        self._build_toolbar(root)
        self._build_body(root)
        self._build_attachments(root)
        self._build_error(root)
        self._build_footer(root)

        self._populate()
        self._install_shortcuts()
        self._baseline = self._snapshot()
        QTimer.singleShot(0, self._center_and_focus)

    # -------------------------------------------------------------------- build
    def _build_header(self, root: QVBoxLayout) -> None:
        header = QFrame()
        header.setObjectName("ComposeHeader")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(30, 18, 26, 16)
        layout.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel(
            "写邮件"
            if self._mode == "new"
            else ("回复邮件" if self._mode == "reply" else "转发邮件")
        )
        title.setStyleSheet(
            f"color: {C.TEXT}; font-size: 17pt; font-weight: 700; background: transparent;"
        )
        title_box.addWidget(title)
        subtitle = QLabel(
            f"{self.account.human_name} &lt;{self.account.email}&gt; · "
            f"通过 {providers.describe_account(self.account).name} 发送"
        )
        subtitle.setTextFormat(Qt.TextFormat.RichText)
        subtitle.setStyleSheet(
            f"color: {C.MUTED}; font-size: 8.5pt; background: transparent;"
        )
        title_box.addWidget(subtitle)
        layout.addLayout(title_box)
        layout.addStretch(1)
        lock = QLabel()
        lock.setPixmap(icon("lock", C.SUCCESS, 15).pixmap(15, 15))
        lock.setToolTip("邮件通过 SSL/TLS 加密连接发送")
        layout.addWidget(lock)
        secure = QLabel("SSL/TLS 加密")
        secure.setStyleSheet(
            f"color: {C.SUCCESS}; font-size: 8.5pt; background: transparent;"
        )
        layout.addWidget(secure)
        root.addWidget(header)

    def _build_form(self, root: QVBoxLayout) -> None:
        form_host = QWidget()
        form = QVBoxLayout(form_host)
        form.setContentsMargins(30, 16, 26, 2)
        form.setSpacing(0)
        self._form_host = form_host

        from_row = QHBoxLayout()
        from_row.setContentsMargins(0, 6, 0, 6)
        from_row.setSpacing(10)
        from_label = QLabel("发件人")
        from_label.setStyleSheet(f"color: {C.MUTED}; font-size: 9pt;")
        from_label.setFixedWidth(48)
        from_row.addWidget(from_label)
        self._avatar = Avatar(26)
        self._avatar.set_identity(self.account.human_name, self.account.email)
        from_row.addWidget(self._avatar)
        from_text = QLabel(
            f"{self.account.human_name} &lt;{self.account.email}&gt;"
        )
        from_text.setTextFormat(Qt.TextFormat.RichText)
        from_text.setStyleSheet(
            f"color: {C.TEXT_SOFT}; font-size: 9.5pt; background: transparent;"
        )
        from_row.addWidget(from_text)
        from_row.addStretch(1)
        form.addLayout(from_row)

        self._to_edit = QLineEdit()
        self._to_edit.setObjectName("ComposeField")
        self._to_edit.setPlaceholderText("name@example.com；多个地址用逗号或分号分隔")
        to_row = self._field_row("收件人", self._to_edit)
        self._cc_button = QPushButton("抄送")
        self._cc_button.setObjectName("LinkButton")
        self._cc_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cc_button.clicked.connect(lambda: self._toggle_cc())
        self._bcc_button = QPushButton("密送")
        self._bcc_button.setObjectName("LinkButton")
        self._bcc_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bcc_button.clicked.connect(lambda: self._toggle_bcc())
        to_row.addWidget(self._cc_button)
        to_row.addWidget(self._bcc_button)
        form.addLayout(to_row)

        self._cc_edit = QLineEdit()
        self._cc_edit.setObjectName("ComposeField")
        self._cc_edit.setPlaceholderText("抄送地址（选填）")
        self._cc_row = self._field_row("抄送", self._cc_edit)
        self._cc_widget = QWidget()
        self._cc_widget.setLayout(self._cc_row)
        self._cc_row.setContentsMargins(0, 0, 0, 0)
        self._cc_widget.hide()
        form.addWidget(self._cc_widget)

        self._bcc_edit = QLineEdit()
        self._bcc_edit.setObjectName("ComposeField")
        self._bcc_edit.setPlaceholderText("密送地址（不会显示在其他收件人中）")
        self._bcc_row = self._field_row("密送", self._bcc_edit)
        self._bcc_widget = QWidget()
        self._bcc_widget.setLayout(self._bcc_row)
        self._bcc_row.setContentsMargins(0, 0, 0, 0)
        self._bcc_widget.hide()
        form.addWidget(self._bcc_widget)

        self._subject_edit = QLineEdit()
        self._subject_edit.setObjectName("ComposeField")
        self._subject_edit.setPlaceholderText("邮件主题")
        subject_row = self._field_row("主题", self._subject_edit)
        form.addLayout(subject_row)
        root.addWidget(form_host)

    def _field_row(self, label_text: str, field: QLineEdit) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 7, 0, 7)
        row.setSpacing(8)
        label = QLabel(label_text)
        label.setStyleSheet(f"color: {C.MUTED}; font-size: 9pt;")
        label.setFixedWidth(48)
        row.addWidget(label)
        row.addWidget(field, 1)
        return row

    def _build_toolbar(self, root: QVBoxLayout) -> None:
        toolbar_host = QWidget()
        toolbar = QHBoxLayout(toolbar_host)
        toolbar.setContentsMargins(28, 4, 26, 3)
        toolbar.setSpacing(2)
        self._bold_btn = self._format_button("bold", "加粗 (Ctrl+B)", checkable=True)
        self._italic_btn = self._format_button("italic", "斜体 (Ctrl+I)", checkable=True)
        self._underline_btn = self._format_button(
            "underline", "下划线 (Ctrl+U)", checkable=True
        )
        self._bold_btn.clicked.connect(lambda: self._toggle_char_format("bold"))
        self._italic_btn.clicked.connect(lambda: self._toggle_char_format("italic"))
        self._underline_btn.clicked.connect(
            lambda: self._toggle_char_format("underline")
        )
        for button in (self._bold_btn, self._italic_btn, self._underline_btn):
            toolbar.addWidget(button)
        toolbar.addWidget(self._vseparator())
        self._bullet_btn = self._format_button("list-bullet", "项目符号列表")
        self._number_btn = self._format_button("list-number", "编号列表")
        self._bullet_btn.clicked.connect(lambda: self._insert_list(False))
        self._number_btn.clicked.connect(lambda: self._insert_list(True))
        toolbar.addWidget(self._bullet_btn)
        toolbar.addWidget(self._number_btn)
        toolbar.addWidget(self._vseparator())
        self._clear_format_btn = self._format_button("eraser", "清除格式")
        self._clear_format_btn.clicked.connect(lambda: self._clear_format())
        toolbar.addWidget(self._clear_format_btn)
        toolbar.addStretch(1)
        self._attach_toolbar_btn = self._format_button("paperclip", "添加附件")
        self._attach_toolbar_btn.clicked.connect(lambda: self._add_attachments())
        toolbar.addWidget(self._attach_toolbar_btn)
        root.addWidget(toolbar_host)

    def _build_body(self, root: QVBoxLayout) -> None:
        body_host = QWidget()
        layout = QVBoxLayout(body_host)
        layout.setContentsMargins(28, 2, 26, 4)
        self._body = QTextEdit()
        self._body.setObjectName("ComposeBody")
        self._body.setAcceptRichText(True)
        self._body.setMinimumHeight(170)
        body_font = QFont(self._body.font())
        body_font.setPointSizeF(10.5)
        self._body.document().setDefaultFont(body_font)
        self._body.currentCharFormatChanged.connect(self._sync_format_buttons)
        layout.addWidget(self._body, 1)
        root.addWidget(body_host, 1)

    def _build_attachments(self, root: QVBoxLayout) -> None:
        self._attachments_section = QWidget()
        section = QVBoxLayout(self._attachments_section)
        section.setContentsMargins(30, 0, 26, 4)
        section.setSpacing(5)
        title = QLabel("附件")
        title.setStyleSheet(
            f"color: {C.TEXT_SOFT}; font-size: 8.5pt; font-weight: 600;"
        )
        section.addWidget(title)
        self._attachments_scroll = QScrollArea()
        self._attachments_scroll.setWidgetResizable(True)
        self._attachments_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._attachments_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._attachments_scroll.setMaximumHeight(102)
        self._attachments_host = QWidget()
        self._attachment_layout = FlowLayout(
            self._attachments_host, margin=0, h_spacing=7, v_spacing=7
        )
        self._attachments_scroll.setWidget(self._attachments_host)
        section.addWidget(self._attachments_scroll)
        self._attachments_section.hide()
        root.addWidget(self._attachments_section)

    def _build_error(self, root: QVBoxLayout) -> None:
        self._error_frame = QFrame()
        self._error_frame.setObjectName("ErrorBanner")
        layout = QHBoxLayout(self._error_frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        glyph = QLabel()
        glyph.setPixmap(icon("warning", C.DANGER, 16).pixmap(16, 16))
        layout.addWidget(glyph)
        self._error_label = QLabel()
        self._error_label.setWordWrap(True)
        self._error_label.setStyleSheet(
            f"color: {C.DANGER}; font-size: 9pt; background: transparent;"
        )
        layout.addWidget(self._error_label, 1)
        error_host = QWidget()
        margin = QHBoxLayout(error_host)
        margin.setContentsMargins(30, 2, 26, 4)
        margin.addWidget(self._error_frame)
        self._error_host = error_host
        self._error_host.hide()
        root.addWidget(self._error_host)

    def _build_footer(self, root: QVBoxLayout) -> None:
        footer = QFrame()
        footer.setObjectName("ComposeFooter")
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(24, 12, 24, 14)
        layout.setSpacing(8)
        self._add_attach_btn = QPushButton("添加附件")
        self._add_attach_btn.setObjectName("GhostButton")
        self._add_attach_btn.setIcon(icon("paperclip", C.TEXT_SOFT, 16))
        self._add_attach_btn.setIconSize(QSize(16, 16))
        self._add_attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_attach_btn.clicked.connect(lambda: self._add_attachments())
        layout.addWidget(self._add_attach_btn)
        self._size_label = QLabel("")
        self._size_label.setStyleSheet(
            f"color: {C.SUBTLE}; font-size: 8.5pt; background: transparent;"
        )
        layout.addWidget(self._size_label)
        layout.addStretch(1)
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setObjectName("GhostButton")
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.close)
        layout.addWidget(self._cancel_btn)
        self._send_btn = QPushButton("发送")
        self._send_btn.setObjectName("PrimaryButton")
        self._send_btn.setIcon(icon("send", "#FFFFFF", 16))
        self._send_btn.setIconSize(QSize(16, 16))
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.clicked.connect(lambda: self._on_send())
        layout.addWidget(self._send_btn)
        root.addWidget(footer)

    def _format_button(self, name: str, tooltip: str, checkable: bool = False) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(icon(name, C.TEXT_SOFT, 16))
        button.setIconSize(QSize(16, 16))
        button.setToolTip(tooltip)
        button.setCheckable(checkable)
        button.setFixedSize(30, 30)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if checkable:
            button.toggled.connect(
                lambda on, b=button: b.setIcon(
                    icon(b.property("iconName") or name, C.ACCENT if on else C.TEXT_SOFT, 16)
                )
            )
        button.setProperty("iconName", name)
        return button

    def _vseparator(self) -> QFrame:
        line = QFrame()
        line.setFixedSize(1, 18)
        line.setStyleSheet(f"background: {C.BORDER};")
        return line

    # ----------------------------------------------------------------- content
    def _populate(self) -> None:
        signature = self.account.signature.strip()
        signature_html = ""
        if signature:
            escaped = html_lib.escape(signature).replace("\n", "<br>")
            signature_html = (
                f'<div style="color:#6D7E90; margin-top:14px;">{escaped}</div>'
            )

        if self._mode in {"reply", "forward"} and self._original is not None:
            original = self._original
            if self._mode == "reply":
                self._apply_reply_recipients(original)
                self._subject_edit.setText(_subject_with_prefix(original.subject, "Re:"))
                self._in_reply_to = original.message_id
                self._references = original.references
            else:
                self._subject_edit.setText(
                    _subject_with_prefix(original.subject, "Fwd:")
                )
                self._in_reply_to = ""
                self._references = ""
                for attachment in original.attachments:
                    if attachment.inline:
                        continue
                    self._attachments.append(
                        OutgoingAttachment(
                            filename=sanitize_filename(attachment.filename, "attachment"),
                            data=attachment.data,
                            content_type=attachment.content_type,
                        )
                    )
                self._refresh_attachments()
            quote = self._quote_html(original)
            body_html = signature_html + quote
            self._body.setHtml(body_html)
            cursor = self._body.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self._body.setTextCursor(cursor)
        else:
            self._in_reply_to = ""
            self._references = ""
            if signature_html:
                self._body.setHtml(signature_html)
                cursor = self._body.textCursor()
                cursor.movePosition(QTextCursor.MoveOperation.Start)
                self._body.setTextCursor(cursor)
            else:
                self._body.clear()
        self._body.document().setModified(False)

    def _apply_reply_recipients(self, content: ParsedMessage) -> None:
        self_addr = self.account.email.casefold()
        reply_name = content.reply_to_name or content.from_name
        reply_addr = content.reply_to or content.from_addr
        primary: list[tuple[str, str]] = []
        if reply_addr and reply_addr.casefold() != self_addr:
            primary.append((reply_name, reply_addr))
        if not primary:
            for name, addr in content.to_recipients:
                if addr.casefold() != self_addr:
                    primary.append((name, addr))
                    break
        if primary:
            self._to_edit.setText(_display_pair(*primary[0]))
        if self._mode == "reply":
            cc_pairs: list[tuple[str, str]] = []
            seen = {self_addr}
            if primary:
                seen.add(primary[0][1].casefold())
            for name, addr in (
                [(reply_name, reply_addr)] if reply_addr else []
            ) + content.to_recipients + content.cc_recipients:
                key = addr.casefold()
                if not addr or key in seen:
                    continue
                seen.add(key)
                cc_pairs.append((name, addr))
            if self._reply_all and cc_pairs:
                self._cc_edit.setText(_pairs_text(cc_pairs))
                self._cc_widget.show()

    def _quote_html(self, content: ParsedMessage) -> str:
        sender = content.sender_name
        date_text = format_date_full(content.date_ts)
        text = content.text.strip()
        if not text:
            text = html_to_text(content.html)
        if len(text) > 20000:
            text = text[:20000] + "\n……（引用内容过长，已截断）"
        quoted = html_lib.escape(text).replace("\n", "<br>")
        subject = html_lib.escape(content.subject or "（无主题）")
        header = (
            f'<div style="color:#7A8A9B; font-size:9pt;">'
            f"在 {html_lib.escape(date_text)}，{html_lib.escape(sender)} 写道：</div>"
            f'<div style="color:#7A8A9B; font-size:9pt; margin-top:3px;">'
            f"主题：{subject}</div>"
        )
        return (
            '<table width="100%" cellspacing="0" cellpadding="0" '
            'style="margin-top:18px;"><tr>'
            '<td width="3" bgcolor="#D8E1EB"></td>'
            '<td style="padding-left:12px; color:#53677A;">'
            f"{header}<div style=\"margin-top:8px;\">{quoted}</div>"
            "</td></tr></table>"
        )

    # -------------------------------------------------------------- attachments
    def _add_attachments(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "添加附件", self._last_dir, "所有文件 (*.*)"
        )
        if not files:
            return
        self._last_dir = str(Path(files[0]).parent)
        existing = sum(a.known_size() for a in self._attachments)
        added = 0
        limit_hit = False
        for path in files:
            try:
                size = Path(path).stat().st_size
            except OSError as exc:
                self._show_error(f"无法读取附件：{exc}")
                continue
            if existing + size > self._attach_limit:
                limit_hit = True
                break
            from ..outgoing import attachment_from_path

            try:
                attachment = attachment_from_path(path)
            except Exception as exc:
                self._show_error(str(exc))
                continue
            self._attachments.append(attachment)
            existing += size
            added += 1
        if added:
            self._clear_error()
            self._refresh_attachments()
        if limit_hit:
            self._show_error(
                f"附件总大小超过 {self._attach_limit_mb} MB（{self._provider.name} 的"
                "单封邮件上限），未添加剩余文件。"
            )

    def _refresh_attachments(self) -> None:
        while self._attachment_layout.count():
            item = self._attachment_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for attachment in self._attachments:
            chip = ComposerAttachment(attachment)
            chip.removeRequested.connect(self._remove_attachment)
            self._attachment_layout.addWidget(chip)
        count = len(self._attachments)
        total = sum(a.known_size() for a in self._attachments)
        if total > self._attach_limit:
            self._show_error(
                f"附件总大小超过 {self._attach_limit_mb} MB，请移除部分附件后再发送。"
            )
        if count:
            self._attachments_section.show()
            self._attachments_scroll.setMaximumHeight(102)
            self._size_label.setText(f"{count} 个附件 · {format_size(total)}")
        else:
            self._attachments_section.hide()
            self._size_label.setText("")
        if count:
            self._add_attach_btn.setText("继续添加")
        else:
            self._add_attach_btn.setText("添加附件")

    def _remove_attachment(self, attachment: OutgoingAttachment) -> None:
        if attachment in self._attachments:
            self._attachments.remove(attachment)
            self._refresh_attachments()

    # ------------------------------------------------------------------ editing
    def _toggle_cc(self) -> None:
        self._cc_widget.setVisible(not self._cc_widget.isVisible())
        if self._cc_widget.isVisible():
            self._cc_edit.setFocus()

    def _toggle_bcc(self) -> None:
        self._bcc_widget.setVisible(not self._bcc_widget.isVisible())
        if self._bcc_widget.isVisible():
            self._bcc_edit.setFocus()

    def _toggle_char_format(self, kind: str) -> None:
        cursor = self._body.textCursor()
        fmt = QTextCharFormat()
        current = cursor.charFormat()
        if kind == "bold":
            make_bold = current.fontWeight() < QFont.Weight.Bold
            fmt.setFontWeight(QFont.Weight.Bold if make_bold else QFont.Weight.Normal)
        elif kind == "italic":
            fmt.setFontItalic(not current.fontItalic())
        elif kind == "underline":
            fmt.setFontUnderline(not current.fontUnderline())
        if cursor.hasSelection():
            cursor.mergeCharFormat(fmt)
        self._body.mergeCurrentCharFormat(fmt)
        self._body.setFocus()
        self._sync_format_buttons(self._body.currentCharFormat())

    def _sync_format_buttons(self, fmt: QTextCharFormat) -> None:
        for button, checked in (
            (self._bold_btn, fmt.fontWeight() >= QFont.Weight.Bold),
            (self._italic_btn, fmt.fontItalic()),
            (self._underline_btn, fmt.fontUnderline()),
        ):
            button.blockSignals(True)
            button.setChecked(bool(checked))
            button.blockSignals(False)
            name = button.property("iconName")
            button.setIcon(icon(name, C.ACCENT if checked else C.TEXT_SOFT, 16))

    def _insert_list(self, numbered: bool) -> None:
        cursor = self._body.textCursor()
        list_format = QTextListFormat()
        list_format.setStyle(
            QTextListFormat.Style.ListDecimal
            if numbered
            else QTextListFormat.Style.ListDisc
        )
        cursor.createList(list_format)
        self._body.setFocus()

    def _clear_format(self) -> None:
        cursor = self._body.textCursor()
        fmt = QTextCharFormat()
        if cursor.hasSelection():
            cursor.setCharFormat(fmt)
        self._body.setCurrentCharFormat(fmt)
        self._body.setFocus()
        self._sync_format_buttons(fmt)

    # -------------------------------------------------------------------- send
    def _validate(self) -> tuple[bool, str]:
        try:
            to_pairs = parse_address_list(self._to_edit.text())
            cc_pairs = (
                parse_address_list(self._cc_edit.text())
                if self._cc_edit.text().strip()
                else []
            )
            bcc_pairs = (
                parse_address_list(self._bcc_edit.text())
                if self._bcc_edit.text().strip()
                else []
            )
        except AddressError as exc:
            return False, str(exc)
        if not (to_pairs or cc_pairs or bcc_pairs):
            return False, "请填写至少一个收件人。"
        return True, ""

    def _on_send(self) -> None:
        if self._sending:
            return
        ok, error = self._validate()
        if not ok:
            self._show_error(error)
            return
        if not self._subject_edit.text().strip():
            answer = QMessageBox.question(
                self,
                "没有主题",
                "这封邮件没有主题，仍要发送吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._subject_edit.setFocus()
                return
        if not self._body.toPlainText().strip() and not self._attachments:
            answer = QMessageBox.question(
                self,
                "邮件内容为空",
                "正文和附件都是空的，仍要发送吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._body.setFocus()
                return
        self._clear_error()
        request = ComposeRequest(
            to=self._to_edit.text().strip(),
            cc=self._cc_edit.text().strip(),
            bcc=self._bcc_edit.text().strip(),
            subject=self._subject_edit.text().strip(),
            body_text=self._body.toPlainText(),
            body_html=self._body.toHtml(),
            attachments=list(self._attachments),
            in_reply_to=self._in_reply_to,
            references=self._references,
        )
        self._pending_op = uuid4().hex
        self._set_sending(True)
        self.sendRequested.emit(self._pending_op, request)

    def _set_sending(self, sending: bool) -> None:
        self._sending = sending
        self._send_btn.setEnabled(not sending)
        self._send_btn.setText("发送中…" if sending else "发送")
        self._cancel_btn.setEnabled(not sending)
        self._add_attach_btn.setEnabled(not sending)
        self._attach_toolbar_btn.setEnabled(not sending)
        self._to_edit.setEnabled(not sending)
        self._cc_edit.setEnabled(not sending)
        self._bcc_edit.setEnabled(not sending)
        self._subject_edit.setEnabled(not sending)
        self._body.setReadOnly(sending)

    def on_send_result(
        self, op: str, ok: bool, error: str, copy_saved: bool, copy_note: str
    ) -> None:
        if op != self._pending_op:
            return
        self._sending = False
        if ok:
            self._sent = True
            self.sentSuccessfully.emit(copy_saved, copy_note)
            self.accept()
            return
        self._set_sending(False)
        self._show_error(error or "发送失败，请稍后重试。")

    def send_immediate_rejection(self, message: str) -> None:
        if not self._sending:
            self._show_error(message)
            return
        self._sending = False
        self._set_sending(False)
        self._show_error(message)

    # ------------------------------------------------------------------- errors
    def _show_error(self, message: str) -> None:
        self._error_label.setText(message)
        self._error_host.show()

    def _clear_error(self) -> None:
        self._error_label.setText("")
        self._error_host.hide()

    # ------------------------------------------------------------------ lifecycle
    def _install_shortcuts(self) -> None:
        for sequence in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(self._on_send)
            self._shortcuts.append(shortcut)

    def _center_and_focus(self) -> None:
        if not self._centered:
            self._centered = True
            parent = self.parentWidget()
            if parent is not None:
                target = parent.window().frameGeometry().center() - self.rect().center()
                self.move(target)
            screen = self.screen()
            if screen is not None:
                available = screen.availableGeometry()
                x = min(max(available.left() + 12, self.x()), available.right() - self.width() - 12)
                y = min(max(available.top() + 12, self.y()), available.bottom() - self.height() - 12)
                self.move(x, y)
        if self._mode == "reply":
            self._body.setFocus()
        elif not self._to_edit.text().strip():
            self._to_edit.setFocus()
        else:
            self._subject_edit.setFocus()

    def _snapshot(self) -> tuple:
        return (
            self._to_edit.text(),
            self._cc_edit.text(),
            self._bcc_edit.text(),
            self._subject_edit.text(),
            self._body.toPlainText(),
            tuple((a.filename, a.known_size(), id(a.data) if a.data is not None else a.path) for a in self._attachments),
        )

    def _is_dirty(self) -> bool:
        return self._snapshot() != self._baseline

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._sending:
            QMessageBox.information(self, "正在发送", "邮件正在发送，请稍候。")
            event.ignore()
            return
        if not self._sent and self._is_dirty():
            answer = QMessageBox.question(
                self,
                "放弃这封邮件？",
                "邮件尚未发送，确定关闭吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.closed.emit()
        super().closeEvent(event)
