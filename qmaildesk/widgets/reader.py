"""Reading pane: safe HTML rendering, attachments and remote-image handling."""

from __future__ import annotations

import ipaddress
import logging
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QFont,
    QFontMetrics,
    QImage,
    QPixmap,
    QTextDocument,
)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..html_render import build_preview_html, prepare_email_html
from ..icons import icon
from ..mail_utils import (
    format_date_full,
    format_size,
    normalise_cid,
    sanitize_filename,
    unique_path,
)
from ..models import Attachment, ParsedMessage, normalise_flags
from ..preview_server import PreviewServer
from ..sanitizer import sanitize_email_html
from ..theme import C
from .common import Avatar, ElidedLabel, FlowLayout, IconButton, Spinner

LOG = logging.getLogger(__name__)

_SAFE_PORTS = {0, 80, 443}
_MAX_REMOTE_IMAGES = 16
_MAX_REMOTE_BYTES = 10 * 1024 * 1024


def _safe_remote_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(
        ".local"
    ):
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and port not in {80, 443}:
        return False
    # Reject IP literals pointing at the local machine or private networks.
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return bool(
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_reserved
        and not address.is_multicast
        and not address.is_unspecified
    )


class MessageBodyView(QTextBrowser):
    linkActivated = Signal(QUrl)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MessageBody")
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QTextBrowser.LineWrapMode.WidgetWidth)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.document().setDocumentMargin(26)
        self._cid_bytes: dict[str, bytes] = {}
        self._remote_images: dict[str, QImage] = {}
        self._html = ""
        self._blocked_placeholder = QPixmap(1, 1)
        self._blocked_placeholder.fill(Qt.GlobalColor.transparent)
        self.anchorClicked.connect(self._on_anchor)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)

    def set_email_html(
        self,
        html: str,
        inline_images: dict[str, bytes] | None = None,
        remote_images: dict[str, QImage] | None = None,
    ) -> None:
        self._html = html
        self._cid_bytes = {
            normalise_cid(cid).casefold(): data
            for cid, data in (inline_images or {}).items()
            if data
        }
        self._remote_images = {
            key: image for key, image in (remote_images or {}).items() if image is not None
        }
        self.setHtml(prepare_email_html(html))
        self.verticalScrollBar().setValue(0)

    def clear_content(self) -> None:
        self._html = ""
        self._cid_bytes = {}
        self._remote_images = {}
        self.clear()

    def loadResource(self, resource_type, name):  # noqa: N802
        if resource_type == QTextDocument.ResourceType.ImageResource:
            raw = name.toString() if isinstance(name, QUrl) else str(name)
            lowered = raw.casefold()
            try:
                if lowered.startswith(("http://", "https://")):
                    image = self._remote_images.get(raw) or self._remote_images.get(
                        lowered
                    )
                    if image is not None:
                        return self._scale_image(image)
                    return None
                if lowered.startswith("blocked-image"):
                    return self._blocked_placeholder
                if lowered.startswith("cid:"):
                    cid = normalise_cid(unquote(raw[4:])).casefold()
                    data = self._cid_bytes.get(cid)
                    if data:
                        image = QImage.fromData(data)
                        if not image.isNull():
                            return self._scale_image(image)
                    return None
            except Exception:
                return None
        return super().loadResource(resource_type, name)

    def _scale_image(self, image: QImage) -> QImage:
        available = max(120, self.viewport().width() - 64)
        if image.width() <= available:
            return image
        return image.scaledToWidth(available, Qt.TransformationMode.SmoothTransformation)

    def _on_anchor(self, url: QUrl) -> None:
        scheme = url.scheme().lower()
        if scheme in {"http", "https", "mailto"}:
            self.linkActivated.emit(url)

    def _context_menu(self, point) -> None:
        menu = QMenu(self)
        menu.addAction("复制", self.copy)
        menu.addAction("全选", self.selectAll)
        anchor = self.anchorAt(point)
        if anchor:
            menu.addSeparator()
            copy_link = menu.addAction("复制链接地址")
            copy_link.triggered.connect(lambda: QApplicationClipboard.copy_text(anchor))
            open_link = menu.addAction("在默认应用中打开")
            open_link.triggered.connect(
                lambda: self._open_external(QUrl(anchor))
            )
        menu.exec(self.viewport().mapToGlobal(point))

    def _open_external(self, url: QUrl) -> None:
        if url.scheme().lower() in {"http", "https", "mailto"}:
            QDesktopServices.openUrl(url)


class QApplicationClipboard:
    @staticmethod
    def copy_text(text: str) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(text)


class AttachmentChip(QFrame):
    clicked = Signal(object)

    def __init__(self, attachment: Attachment, parent=None):
        super().__init__(parent)
        self.setObjectName("AttachmentChip")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._attachment = attachment
        icon_name = (
            "image"
            if attachment.content_type.startswith("image/")
            else "drafts"
            if attachment.content_type.startswith("text/")
            else "paperclip"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 11, 8)
        layout.setSpacing(8)
        glyph = QLabel()
        glyph.setPixmap(icon(icon_name, C.ACCENT, 18).pixmap(18, 18))
        glyph.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(glyph)
        name_font = QFont(self.font())
        name_font.setPixelSize(11)
        name_font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(name_font)
        safe_name = sanitize_filename(attachment.filename, "attachment")
        shown = metrics.elidedText(safe_name, Qt.TextElideMode.ElideMiddle, 170)
        name = QLabel(shown)
        name.setFont(name_font)
        name.setStyleSheet(f"color: {C.TEXT_SOFT}; background: transparent;")
        name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(name)
        size_label = QLabel(format_size(attachment.size))
        size_label.setStyleSheet(f"color: {C.SUBTLE}; font-size: 8pt; background: transparent;")
        size_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(size_label)
        download = QLabel()
        download.setPixmap(icon("download", C.SUBTLE, 14).pixmap(14, 14))
        download.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(download)
        self.setToolTip(f"{safe_name}\n点击保存附件")
        self.setFixedHeight(46)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._attachment)
        super().mouseReleaseEvent(event)


class RemoteImageFetcher(QWidget):
    """Fetches user-approved images with strict limits and no local-host SSRF."""

    imagesReady = Signal(int, dict, int, int)  # request token, images, loaded, failed

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hide()
        self._manager = QNetworkAccessManager(self)
        self._replies: list[QNetworkReply] = []
        self._results: dict[str, QImage] = {}
        self._pending = 0
        self._failed = 0
        self._generation = 0
        self._requested = 0
        self._token = 0

    def start(self, urls: list[str], token: int = 0) -> None:
        self.abort()
        self._generation += 1
        generation = self._generation
        self._token = token
        self._results = {}
        self._failed = 0
        unique: list[str] = []
        for url in urls:
            if url not in unique and _safe_remote_url(url):
                unique.append(url)
        unique = unique[:_MAX_REMOTE_IMAGES]
        self._requested = len(unique)
        skipped = len(urls) - len(unique)
        self._failed = max(0, skipped)
        if not unique:
            QTimer.singleShot(
                0,
                lambda: self.imagesReady.emit(
                    token, {}, 0, max(skipped, len(urls))
                ),
            )
            return
        self._pending = len(unique)
        for url in unique:
            request = QNetworkRequest(QUrl(url))
            request.setHeader(
                QNetworkRequest.KnownHeaders.UserAgentHeader,
                "QMailDesk/1.0 (remote images requested by user)",
            )
            request.setRawHeader(b"Accept", b"image/*")
            request.setAttribute(
                QNetworkRequest.Attribute.CacheLoadControlAttribute,
                QNetworkRequest.CacheLoadControl.PreferCache,
            )
            try:
                request.setTransferTimeout(15000)
            except AttributeError:
                pass
            try:
                request.setAttribute(
                    QNetworkRequest.Attribute.RedirectPolicyAttribute,
                    QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
                )
            except Exception:
                pass
            reply = self._manager.get(request)
            reply.setProperty("qmaildesk_url", url)
            reply.setProperty("qmaildesk_generation", generation)
            reply.finished.connect(lambda r=reply: self._on_finished(r))
            self._replies.append(reply)

    def abort(self) -> None:
        self._generation += 1
        for reply in self._replies:
            try:
                reply.abort()
                reply.deleteLater()
            except RuntimeError:
                pass
        self._replies.clear()
        self._pending = 0

    def _on_finished(self, reply: QNetworkReply) -> None:
        if int(reply.property("qmaildesk_generation") or 0) != self._generation:
            reply.deleteLater()
            return
        url = str(reply.property("qmaildesk_url") or "")
        try:
            status = reply.attribute(
                QNetworkRequest.Attribute.HttpStatusCodeAttribute
            )
            if (
                reply.error() != QNetworkReply.NetworkError.NoError
                or (status is not None and int(status) >= 400)
            ):
                self._failed += 1
            else:
                data = bytes(reply.readAll())
                if data and len(data) <= _MAX_REMOTE_BYTES:
                    image = QImage.fromData(data)
                    if not image.isNull() and image.width() > 0 and image.height() > 0:
                        if image.width() * image.height() <= 40_000_000:
                            self._results[url] = image
                        else:
                            self._failed += 1
                    else:
                        self._failed += 1
                else:
                    self._failed += 1
        except Exception:
            LOG.debug("remote image load failed", exc_info=True)
            self._failed += 1
        finally:
            self._pending -= 1
            if reply in self._replies:
                self._replies.remove(reply)
            reply.deleteLater()
        if self._pending <= 0:
            loaded = len(self._results)
            failed = max(self._failed, self._requested - loaded)
            self.imagesReady.emit(self._token, dict(self._results), loaded, failed)


class ReaderPane(QFrame):
    replyRequested = Signal(bool)  # True = reply-all
    forwardRequested = Signal()
    starToggled = Signal()
    deleteRequested = Signal()
    readStateRequested = Signal(bool)  # desired \Seen
    mailtoRequested = Signal(str)
    retryRequested = Signal()
    fullLoadRequested = Signal()
    notified = Signal(str, str)  # message, icon

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ReaderPane")
        self.setMinimumWidth(340)
        self._content: Optional[ParsedMessage] = None
        self._flags: set[str] = set()
        self._blocked_images = 0
        self._remote_urls: list[str] = []
        self._block_remote = True
        self._remote_images: dict[str, QImage] = {}
        self._html_raw = ""
        self._image_token = 0
        self._pending_save: Optional[tuple[str, int, str]] = None
        self._pending_save_all: str = ""
        self._preview_server: Optional[PreviewServer] = None

        self._fetcher = RemoteImageFetcher(self)
        self._fetcher.imagesReady.connect(self._on_remote_images)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._stack = QStackedWidget(self)
        root.addWidget(self._stack)

        self._empty_page = self._make_empty_page()
        self._loading_page = self._make_loading_page()
        self._error_page, self._error_label = self._make_error_page()
        self._content_page = self._make_content_page()
        self._stack.addWidget(self._empty_page)
        self._stack.addWidget(self._loading_page)
        self._stack.addWidget(self._error_page)
        self._stack.addWidget(self._content_page)
        self._stack.setCurrentWidget(self._empty_page)

    # --------------------------------------------------------------- public API
    def show_empty(self) -> None:
        self.shutdown_previews()
        self._image_token += 1
        self._fetcher.abort()
        self._loading_spinner.stop()
        self._content = None
        self._remote_urls = []
        self._html_raw = ""
        self._pending_save = None
        self._pending_save_all = ""
        self._partial_banner.hide()
        self._stack.setCurrentWidget(self._empty_page)

    def show_loading(self, subject: str = "", sender: str = "") -> None:
        self.shutdown_previews()
        self._image_token += 1
        self._fetcher.abort()
        self._loading_title.setText(subject or "正在打开邮件…")
        detail = f"来自 {sender}" if sender else "正在从邮件服务器读取正文"
        self._loading_detail.setText(detail)
        self._loading_spinner.start()
        self._stack.setCurrentWidget(self._loading_page)

    def show_error(self, message: str) -> None:
        self._image_token += 1
        self._fetcher.abort()
        self._loading_spinner.stop()
        self._error_label.setText(message)
        self._stack.setCurrentWidget(self._error_page)

    def show_message(
        self,
        content: ParsedMessage,
        flags,
        block_remote_images: bool = True,
    ) -> None:
        self._content = content
        self._flags = normalise_flags(flags)
        self._block_remote = bool(block_remote_images)
        self._remote_images = {}
        self._html_raw = content.html or ""
        self._image_token += 1
        self._fetcher.abort()
        self._loading_spinner.stop()
        self._apply_header(content)
        initial = sanitize_email_html(self._html_raw, allow_remote=False)
        self._blocked_images = initial.blocked_images
        self._remote_urls = list(initial.remote_images)
        self._body.set_email_html(initial.html, content.inline_images)
        self._update_actions()
        self._stack.setCurrentWidget(self._content_page)
        self._body.verticalScrollBar().setValue(0)
        if self._blocked_images:
            self._block_banner.show()
            self._block_text.setText(
                f"为保护隐私，已阻止 {self._blocked_images} 张远程图片。"
            )
            self._image_button.setText("显示图片")
            self._image_button.setVisible(True)
            self._image_button.setEnabled(True)
            if not self._block_remote:
                QTimer.singleShot(120, self._start_remote_images)
        else:
            self._block_banner.hide()
        self._update_partial_banner(content)
        self._resume_pending_saves(content)

    def _update_partial_banner(self, content: ParsedMessage) -> None:
        if not content.partial:
            self._partial_banner.hide()
            return
        lazy = [
            attachment
            for attachment in content.attachments
            if attachment.lazy and not attachment.data
        ]
        if lazy:
            text = (
                f"这是一封较大的邮件，已优先加载正文；"
                f"{len(lazy)} 个附件尚未下载。"
            )
        elif content.body_truncated:
            text = "正文较长，当前只显示了开头部分。"
        else:
            text = "这是一封较大的邮件，已优先加载正文。"
        self._partial_text.setText(text)
        self._partial_banner.show()

    def _resume_pending_saves(self, content: ParsedMessage) -> None:
        if content.partial:
            return
        pending = self._pending_save
        if pending is not None:
            filename, size, target = pending
            for attachment in content.attachments:
                if attachment.filename != filename:
                    continue
                if size and attachment.size != size:
                    continue
                self._write_attachment(attachment, target)
                self._pending_save = None
                return
        if self._pending_save_all:
            directory = self._pending_save_all
            self._pending_save_all = ""
            saved = 0
            for attachment in content.attachments:
                if not attachment.data:
                    continue
                safe_name = sanitize_filename(attachment.filename, "attachment")
                target = unique_path(directory, safe_name)
                if self._write_attachment(attachment, target, quiet=True):
                    saved += 1
            if saved:
                self.notified.emit(f"已保存 {saved} 个附件", "check")

    def _write_attachment(
        self, attachment: Attachment, target: str, quiet: bool = False
    ) -> bool:
        try:
            Path(target).write_bytes(attachment.data)
        except OSError as exc:
            self.notified.emit(f"保存附件失败：{exc}", "warning")
            return False
        if not quiet:
            self.notified.emit("附件已保存", "check")
        return True

    def update_flags(self, flags) -> None:
        self._flags = normalise_flags(flags)
        self._update_actions()

    def current_content(self) -> Optional[ParsedMessage]:
        return self._content

    def clear(self) -> None:
        self._fetcher.abort()
        self._content = None
        self._body.clear_content()
        self._pending_save = None
        self._pending_save_all = ""
        self._partial_banner.hide()
        self._stack.setCurrentWidget(self._empty_page)

    # ------------------------------------------------------------------- layout
    def _make_empty_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(40, 40, 40, 40)
        layout.addStretch(1)
        glyph = QLabel()
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph.setPixmap(icon("mail", C.BORDER_STRONG, 54).pixmap(54, 54))
        layout.addWidget(glyph)
        layout.addSpacing(12)
        title = QLabel("选择一封邮件开始阅读")
        title.setObjectName("EmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        hint = QLabel("邮件正文会显示在这里，远程图片默认会被拦截。")
        hint.setObjectName("EmptyText")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        layout.addSpacing(5)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _make_loading_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(40, 40, 40, 40)
        layout.addStretch(1)
        self._loading_spinner = Spinner(28, C.ACCENT)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self._loading_spinner)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addSpacing(14)
        self._loading_title = QLabel("正在打开邮件…")
        self._loading_title.setObjectName("EmptyTitle")
        self._loading_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._loading_title.setWordWrap(True)
        layout.addWidget(self._loading_title)
        self._loading_detail = QLabel("正在从邮件服务器读取正文")
        self._loading_detail.setObjectName("EmptyText")
        self._loading_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(4)
        layout.addWidget(self._loading_detail)
        layout.addStretch(1)
        return page

    def _make_error_page(self) -> tuple[QWidget, QLabel]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(40, 40, 40, 40)
        layout.addStretch(1)
        glyph = QLabel()
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph.setPixmap(icon("warning", C.WARNING, 42).pixmap(42, 42))
        layout.addWidget(glyph)
        layout.addSpacing(12)
        title = QLabel("无法打开这封邮件")
        title.setObjectName("EmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        label = QLabel("")
        label.setObjectName("EmptyText")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        layout.addSpacing(6)
        layout.addWidget(label)
        retry = QPushButton("重试")
        retry.setObjectName("SecondaryButton")
        retry.setCursor(Qt.CursorShape.PointingHandCursor)
        retry.clicked.connect(lambda _checked=False: self.retryRequested.emit())
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(retry)
        row.addStretch(1)
        layout.addSpacing(14)
        layout.addLayout(row)
        layout.addStretch(1)
        return page, label

    def _make_content_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(28, 22, 22, 14)
        header_layout.setSpacing(0)

        action_row = QHBoxLayout()
        action_row.setSpacing(2)
        action_row.addStretch(1)

        self._reply_btn = self._reader_button("reply", "回复 (Ctrl+R)", self._reply, 34)
        self._reply_all_btn = self._reader_button(
            "reply-all", "回复全部 (Ctrl+Shift+R)", lambda: self.replyRequested.emit(True), 34
        )
        self._forward_btn = self._reader_button(
            "forward", "转发 (Ctrl+Shift+F)", self.forwardRequested.emit, 34
        )
        self._separator = QFrame()
        self._separator.setFixedSize(1, 20)
        self._separator.setStyleSheet(f"background: {C.BORDER};")
        self._star_btn = self._reader_button("star", "添加星标", self.starToggled.emit, 34)
        self._read_btn = self._reader_button("mail", "标记为未读", self._toggle_read, 34)
        self._delete_btn = self._reader_button(
            "trash", "删除 (Delete)", self.deleteRequested.emit, 34
        )
        self._browser_btn = self._reader_button(
            "external", "在浏览器中查看（完整网页排版）", self.open_in_browser, 34
        )
        self._more_btn = self._reader_button("more", "更多", self._show_more_menu, 34)
        for button in (
            self._reply_btn,
            self._reply_all_btn,
            self._forward_btn,
            self._separator,
            self._star_btn,
            self._read_btn,
            self._delete_btn,
            self._browser_btn,
            self._more_btn,
        ):
            action_row.addWidget(button)
        header_layout.addLayout(action_row)
        header_layout.addSpacing(8)

        self._subject_label = QLabel()
        self._subject_label.setObjectName("ReaderSubject")
        self._subject_label.setWordWrap(True)
        self._subject_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._subject_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        header_layout.addWidget(self._subject_label)
        header_layout.addSpacing(16)

        sender_row = QHBoxLayout()
        sender_row.setSpacing(11)
        self._avatar = Avatar(40)
        sender_row.addWidget(self._avatar)
        sender_text = QVBoxLayout()
        sender_text.setSpacing(2)
        self._sender_label = QLabel()
        self._sender_label.setObjectName("ReaderSender")
        self._sender_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._address_label = QLabel()
        self._address_label.setObjectName("ReaderAddress")
        self._address_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        sender_text.addWidget(self._sender_label)
        sender_text.addWidget(self._address_label)
        sender_row.addLayout(sender_text, 1)
        self._date_label = QLabel()
        self._date_label.setObjectName("ReaderMeta")
        self._date_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop
        )
        sender_row.addWidget(self._date_label)
        header_layout.addLayout(sender_row)
        header_layout.addSpacing(9)

        self._to_label = ElidedLabel()
        self._to_label.setObjectName("ReaderRecipients")
        self._cc_label = ElidedLabel()
        self._cc_label.setObjectName("ReaderRecipients")
        recipient_box = QVBoxLayout()
        recipient_box.setSpacing(2)
        recipient_box.setContentsMargins(51, 0, 0, 0)
        recipient_box.addWidget(self._to_label)
        recipient_box.addWidget(self._cc_label)
        header_layout.addLayout(recipient_box)
        header_layout.addSpacing(10)

        self._attachment_header = QWidget()
        attach_layout = QVBoxLayout(self._attachment_header)
        attach_layout.setContentsMargins(51, 0, 0, 0)
        attach_layout.setSpacing(7)
        attach_title_row = QHBoxLayout()
        attach_title_row.setSpacing(5)
        clip = QLabel()
        clip.setPixmap(icon("paperclip", C.MUTED, 14).pixmap(14, 14))
        attach_title_row.addWidget(clip)
        self._attachment_title = QLabel("附件")
        self._attachment_title.setObjectName("SectionLabel")
        attach_title_row.addWidget(self._attachment_title)
        attach_title_row.addStretch(1)
        attach_layout.addLayout(attach_title_row)
        attachment_host = QWidget()
        self._attachment_layout = FlowLayout(attachment_host, margin=0, h_spacing=7, v_spacing=7)
        attach_layout.addWidget(attachment_host)
        header_layout.addWidget(self._attachment_header)
        self._attachment_header.hide()

        self._partial_banner = QFrame()
        self._partial_banner.setObjectName("Banner")
        partial_layout = QHBoxLayout(self._partial_banner)
        partial_layout.setContentsMargins(12, 8, 10, 8)
        partial_layout.setSpacing(8)
        partial_glyph = QLabel()
        partial_glyph.setPixmap(icon("download", C.ACCENT_HOVER, 16).pixmap(16, 16))
        partial_layout.addWidget(partial_glyph)
        self._partial_text = QLabel("")
        self._partial_text.setStyleSheet(
            f"color: {C.TEXT_SOFT}; font-size: 8.5pt;"
        )
        self._partial_text.setWordWrap(True)
        partial_layout.addWidget(self._partial_text, 1)
        self._partial_button = QPushButton("加载完整邮件")
        self._partial_button.setObjectName("LinkButton")
        self._partial_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._partial_button.clicked.connect(
            lambda _checked=False: self.fullLoadRequested.emit()
        )
        partial_layout.addWidget(self._partial_button)
        self._partial_banner.hide()
        partial_row = QHBoxLayout()
        partial_row.setContentsMargins(51, 2, 24, 4)
        partial_row.addWidget(self._partial_banner)
        header_layout.addLayout(partial_row)

        self._block_banner = QFrame()
        self._block_banner.setObjectName("Banner")
        banner_layout = QHBoxLayout(self._block_banner)
        banner_layout.setContentsMargins(12, 8, 10, 8)
        banner_layout.setSpacing(8)
        warn_glyph = QLabel()
        warn_glyph.setPixmap(icon("image", C.WARNING, 16).pixmap(16, 16))
        banner_layout.addWidget(warn_glyph)
        self._block_text = QLabel()
        self._block_text.setStyleSheet(f"color: {C.WARNING}; font-size: 8.5pt;")
        self._block_text.setWordWrap(True)
        banner_layout.addWidget(self._block_text, 1)
        self._image_button = QPushButton("显示图片")
        self._image_button.setObjectName("LinkButton")
        self._image_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._image_button.clicked.connect(lambda _checked=False: self._start_remote_images())
        banner_layout.addWidget(self._image_button)
        self._block_banner.hide()
        banner_row = QHBoxLayout()
        banner_row.setContentsMargins(51, 2, 24, 4)
        banner_row.addWidget(self._block_banner)
        header_layout.addLayout(banner_row)

        layout.addWidget(header)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background: {C.BORDER};")
        layout.addWidget(divider)

        self._body = MessageBodyView()
        self._body.linkActivated.connect(self._on_link)
        layout.addWidget(self._body, 1)

        return page

    def _reader_button(self, icon_name: str, tooltip: str, callback, size: int) -> IconButton:
        button = IconButton(
            icon_name,
            tooltip,
            color=C.MUTED,
            size=18,
            button_size=size,
            object_name="ReaderAction",
        )
        if callback is not None:
            button.clicked.connect(lambda _checked=False, cb=callback: cb())
        return button

    # ---------------------------------------------------------------- rendering
    def _apply_header(self, content: ParsedMessage) -> None:
        subject = content.subject.strip() or "（无主题）"
        self._subject_label.setText(subject)
        self._avatar.set_identity(content.sender_name, content.from_addr)
        self._sender_label.setText(content.sender_name)
        self._address_label.setText(content.from_addr)
        self._date_label.setText(format_date_full(content.date_ts))
        self._to_label.set_full_text(
            f"收件人：{content.to_display}" if content.to_display else ""
        )
        self._to_label.setVisible(bool(content.to_display))
        self._cc_label.set_full_text(
            f"抄送：{content.cc_display}" if content.cc_display else ""
        )
        self._cc_label.setVisible(bool(content.cc_display))
        self._fill_attachments(content.attachments)

    def _fill_attachments(self, attachments: list[Attachment]) -> None:
        while self._attachment_layout.count():
            item = self._attachment_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        # Inline images belong in the body, not in the attachment bar.
        visible = [attachment for attachment in attachments if not attachment.inline]
        if not visible:
            self._attachment_header.hide()
            return
        self._attachment_title.setText(f"附件（{len(visible)}）")
        for attachment in visible:
            chip = AttachmentChip(attachment)
            if attachment.lazy and not attachment.data:
                chip.setToolTip(
                    f"{sanitize_filename(attachment.filename, 'attachment')}\n"
                    "点击下载完整邮件后保存"
                )
            chip.clicked.connect(self._save_attachment)
            self._attachment_layout.addWidget(chip)
        self._attachment_header.show()

    def _update_actions(self) -> None:
        starred = "\\FLAGGED" in self._flags
        self._star_btn.set_icon(
            "star-filled" if starred else "star",
            "#E3A329" if starred else C.MUTED,
        )
        self._star_btn.setToolTip("取消星标" if starred else "添加星标")
        read = "\\SEEN" in self._flags
        self._read_btn.setToolTip("标记为未读" if read else "标记为已读")
        self._reply_btn.setEnabled(bool(self._content))
        self._reply_all_btn.setEnabled(bool(self._content))
        self._forward_btn.setEnabled(bool(self._content))

    # ------------------------------------------------------------------- images
    def _start_remote_images(self) -> None:
        if (
            self._content is None
            or self._stack.currentWidget() is not self._content_page
        ):
            return
        if not self._remote_urls:
            self._block_text.setText("没有可加载的远程图片。")
            self._image_button.hide()
            return
        self._image_token += 1
        self._image_button.setEnabled(False)
        self._image_button.setText("加载中…")
        self._block_text.setText("正在通过安全连接加载远程图片…")
        self._fetcher.start(self._remote_urls, self._image_token)

    def _on_remote_images(
        self, token: int, images: dict[str, QImage], loaded: int, failed: int
    ) -> None:
        if token != self._image_token:
            return
        self._remote_images = images
        if loaded:
            allowed = sanitize_email_html(self._html_raw, allow_remote=True)
            self._body.set_email_html(
                allowed.html, self._content.inline_images if self._content else {},
                self._remote_images,
            )
        if failed:
            self._block_banner.show()
            self._block_text.setText(
                f"已加载 {loaded} 张图片，{failed} 张加载失败或不被允许。"
            )
            self._image_button.setText("重试")
            self._image_button.setVisible(True)
            self._image_button.setEnabled(True)
        else:
            self._block_banner.hide()

    # ------------------------------------------------------------------- actions
    def _reply(self) -> None:
        self.replyRequested.emit(False)

    def _toggle_read(self) -> None:
        read = "\\SEEN" in self._flags
        self.readStateRequested.emit(not read)

    def shutdown_previews(self) -> None:
        server, self._preview_server = self._preview_server, None
        if server is not None:
            server.stop()

    def open_in_browser(self) -> None:
        """Render the message in the default browser for full web parity.

        The document is sanitised and inline images are inlined; remote images
        only load if the user already asked to show them.  It is served from
        memory through an ephemeral loopback-only URL, so portable mode gets the
        same browser rendering without putting mail content in a temp file.
        """
        if self._content is None or not self._html_raw.strip():
            return
        allow_remote = bool(self._remote_images)
        result = sanitize_email_html(self._html_raw, allow_remote=allow_remote)
        document = build_preview_html(result.html, self._content.inline_images)
        try:
            server = PreviewServer(document, ttl_seconds=600).start()
        except Exception as exc:  # loopback bind or unexpected HTML failure
            QMessageBox.warning(
                self,
                "无法启动浏览器预览",
                f"无法启动本机临时预览服务：\n{exc}",
            )
            return
        old_server, self._preview_server = self._preview_server, server
        if old_server is not None:
            old_server.stop()
        if not QDesktopServices.openUrl(QUrl(server.url)):
            server.stop()
            self._preview_server = None
            QMessageBox.warning(
                self,
                "无法打开浏览器",
                "系统没有可用的默认浏览器来打开这封邮件。",
            )

    def _show_more_menu(self) -> None:
        if self._content is None:
            return
        menu = QMenu(self)
        read = "\\SEEN" in self._flags
        action_read = menu.addAction("标记为未读" if read else "标记为已读")
        menu.addSeparator()
        action_browser = menu.addAction("在浏览器中查看")
        action_save_all = menu.addAction("保存全部附件")
        action_save_all.setEnabled(bool(self._content.attachments))
        menu.addSeparator()
        action_copy_sender = menu.addAction("复制发件人地址")
        action_copy_subject = menu.addAction("复制邮件主题")
        chosen = menu.exec(self._more_btn.mapToGlobal(QPoint(0, self._more_btn.height() + 4)))
        if chosen is None:
            return
        if chosen is action_read:
            self.readStateRequested.emit(not read)
        elif chosen is action_browser:
            self.open_in_browser()
        elif chosen is action_save_all:
            self._save_all_attachments()
        elif chosen is action_copy_sender:
            from PySide6.QtWidgets import QApplication

            QApplication.clipboard().setText(self._content.from_addr)
            self.notified.emit("发件人地址已复制", "check")
        elif chosen is action_copy_subject:
            from PySide6.QtWidgets import QApplication

            QApplication.clipboard().setText(self._content.subject)
            self.notified.emit("邮件主题已复制", "check")

    def _save_attachment(self, attachment: Attachment) -> None:
        safe_name = sanitize_filename(attachment.filename, "attachment")
        target, _ = QFileDialog.getSaveFileName(
            self, "保存附件", str(Path.home() / safe_name)
        )
        if not target:
            return
        if attachment.lazy and not attachment.data:
            self._pending_save = (attachment.filename, attachment.size, target)
            self.notified.emit("正在下载完整邮件，完成后会自动保存附件…", "clock")
            self.fullLoadRequested.emit()
            return
        self._write_attachment(attachment, target)

    def _save_all_attachments(self) -> None:
        content = self._content
        if content is None or not content.attachments:
            return
        if any(
            attachment.lazy and not attachment.data
            for attachment in content.attachments
        ):
            directory = QFileDialog.getExistingDirectory(self, "选择保存附件的文件夹")
            if not directory:
                return
            self._pending_save_all = directory
            self.notified.emit(
                "正在下载完整邮件，完成后会自动保存全部附件…", "clock"
            )
            self.fullLoadRequested.emit()
            return
        directory = QFileDialog.getExistingDirectory(self, "选择保存附件的文件夹")
        if not directory:
            return
        saved = 0
        for attachment in content.attachments:
            safe_name = sanitize_filename(attachment.filename, "attachment")
            target = unique_path(directory, safe_name)
            if self._write_attachment(attachment, target, quiet=True):
                saved += 1
        if saved:
            self.notified.emit(f"已保存 {saved} 个附件", "check")

    def _on_link(self, url: QUrl) -> None:
        scheme = url.scheme().lower()
        if scheme == "mailto":
            address = url.path() or url.toString()[7:]
            address = unquote(address).split("?", 1)[0]
            if address:
                self.mailtoRequested.emit(address)
            return
        if scheme in {"http", "https"}:
            QDesktopServices.openUrl(url)
