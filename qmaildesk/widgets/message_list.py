"""Message list model and its painted row delegate."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from ..icons import icon
from ..mail_utils import format_date_short, subject_or_placeholder
from ..models import MessageHeader, normalise_flags
from ..theme import C

MESSAGE_ROLE = Qt.ItemDataRole.UserRole + 1
UID_ROLE = Qt.ItemDataRole.UserRole + 2


class MessageListModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._all: list[MessageHeader] = []
        self._visible: list[MessageHeader] = []
        self._filter = ""
        self.show_folder = False

    def set_show_folder(self, show: bool) -> None:
        self.show_folder = bool(show)

    @staticmethod
    def _same(message: MessageHeader, uid: int, folder: str = "") -> bool:
        return message.uid == uid and (not folder or message.folder == folder)

    # ------------------------------------------------------------- Qt interface
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(self._visible)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._visible)):
            return None
        header = self._visible[index.row()]
        if role == MESSAGE_ROLE:
            return header
        if role == UID_ROLE:
            return header.uid
        if role == Qt.ItemDataRole.DisplayRole:
            return header.subject
        if role == Qt.ItemDataRole.ToolTipRole:
            return header.subject or "（无主题）"
        return None

    # ---------------------------------------------------------------- mutations
    def set_messages(self, messages: list[MessageHeader]) -> None:
        self.beginResetModel()
        seen: set[tuple[str, int]] = set()
        self._all = []
        for message in messages:
            key = (message.folder, message.uid)
            if key not in seen:
                seen.add(key)
                self._all.append(message)
        self._visible = self._apply_filter()
        self.endResetModel()

    def append_messages(self, messages: list[MessageHeader]) -> None:
        seen = {(message.folder, message.uid) for message in self._all}
        new_items = [
            message
            for message in messages
            if (message.folder, message.uid) not in seen
        ]
        if not new_items:
            return
        # Preserve the current filter and scroll position when possible.
        if self._filter:
            old_visible = len(self._visible)
            self._all.extend(new_items)
            new_visible = self._apply_filter()
            added = len(new_visible) - old_visible
            if added > 0:
                self.beginInsertRows(QModelIndex(), old_visible, len(new_visible) - 1)
                self._visible = new_visible
                self.endInsertRows()
            else:
                self._visible = new_visible
            return
        start = len(self._visible)
        self.beginInsertRows(QModelIndex(), start, start + len(new_items) - 1)
        self._all.extend(new_items)
        self._visible.extend(new_items)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._all = []
        self._visible = []
        self.endResetModel()

    def remove_uid(self, uid: int, folder: str = "") -> Optional[int]:
        visible_row = next(
            (
                index
                for index, message in enumerate(self._visible)
                if self._same(message, uid, folder)
            ),
            -1,
        )
        self._all = [
            message for message in self._all if not self._same(message, uid, folder)
        ]
        if visible_row < 0:
            self._visible = self._apply_filter()
            return None
        self.beginRemoveRows(QModelIndex(), visible_row, visible_row)
        self._visible.pop(visible_row)
        self.endRemoveRows()
        return visible_row

    def update_flags(self, uid: int, flags, folder: str = "") -> None:
        normalized = normalise_flags(flags)
        for message in self._all:
            if self._same(message, uid, folder):
                message.flags = set(normalized)
                break
        for row, message in enumerate(self._visible):
            if self._same(message, uid, folder):
                index = self.index(row, 0)
                self.dataChanged.emit(index, index, [MESSAGE_ROLE])
                break

    def update_preview(
        self, uid: int, snippet: str, has_attachments: bool, folder: str = ""
    ) -> None:
        for message in self._all:
            if self._same(message, uid, folder):
                message.snippet = snippet or ""
                message.has_attachments = bool(has_attachments)
                break
        for row, message in enumerate(self._visible):
            if self._same(message, uid, folder):
                index = self.index(row, 0)
                self.dataChanged.emit(index, index, [MESSAGE_ROLE])
                break

    def update_header(self, header: MessageHeader) -> None:
        for index, message in enumerate(self._all):
            if self._same(message, header.uid, header.folder):
                self._all[index] = header
                break
        else:
            return
        for row, message in enumerate(self._visible):
            if self._same(message, header.uid, header.folder):
                self._visible[row] = header
                idx = self.index(row, 0)
                self.dataChanged.emit(idx, idx, [MESSAGE_ROLE])
                break

    # -------------------------------------------------------------------- filter
    def set_filter(self, text: str) -> None:
        text = (text or "").strip()
        if text == self._filter:
            return
        self.beginResetModel()
        self._filter = text
        self._visible = self._apply_filter()
        self.endResetModel()

    def _apply_filter(self) -> list[MessageHeader]:
        needle = self._filter.casefold()
        if not needle:
            return list(self._all)
        results = []
        for message in self._all:
            haystack = " ".join(
                (
                    message.subject,
                    message.from_name,
                    message.from_addr,
                    message.to_display,
                    message.snippet,
                )
            ).casefold()
            if needle in haystack:
                results.append(message)
        return results

    # ------------------------------------------------------------------ helpers
    def header_at(self, row: int) -> Optional[MessageHeader]:
        if 0 <= row < len(self._visible):
            return self._visible[row]
        return None

    def header_for_uid(self, uid: int, folder: str = "") -> Optional[MessageHeader]:
        for message in self._visible:
            if self._same(message, uid, folder):
                return message
        return None

    def row_for_uid(self, uid: int, folder: str = "") -> int:
        for row, message in enumerate(self._visible):
            if self._same(message, uid, folder):
                return row
        return -1

    @property
    def total_count(self) -> int:
        return len(self._all)

    @property
    def visible_count(self) -> int:
        return len(self._visible)

    @property
    def filtering(self) -> bool:
        return bool(self._filter)


class MessageDelegate(QStyledItemDelegate):
    ROW_HEIGHT = 90

    def sizeHint(self, option, index):  # noqa: N802
        return QSize(280, self.ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        header: Optional[MessageHeader] = index.data(MESSAGE_ROLE)
        if header is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        card = option.rect.adjusted(6, 4, -6, -4)
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#E8F3FE"))
            painter.drawRoundedRect(card, 10, 10)
            painter.setBrush(QColor(C.ACCENT))
            painter.drawRoundedRect(
                QRect(option.rect.left() + 1, card.top() + 19, 3, card.height() - 38),
                1.5,
                1.5,
            )
        elif hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.SURFACE_ALT))
            painter.drawRoundedRect(card, 10, 10)

        unread = header.is_unread
        left = card.left() + 14
        right = card.right() - 14
        top = card.top() + 11

        # Small unread dot reserves the same horizontal space when read, which
        # keeps every row aligned.
        if unread:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.ACCENT))
            painter.drawEllipse(QRect(left + 1, top + 6, 7, 7))

        sender_font = QFont(option.font)
        sender_font.setPixelSize(13)
        sender_font.setWeight(QFont.Weight.DemiBold if unread else QFont.Weight.Medium)
        date_font = QFont(option.font)
        date_font.setPixelSize(10)
        date_metrics = QFontMetrics(date_font)
        date_text = format_date_short(header.date_ts)
        date_width = date_metrics.horizontalAdvance(date_text)
        date_rect = QRect(right - date_width, top, date_width, 18)
        painter.setFont(date_font)
        painter.setPen(QColor(C.ACCENT_HOVER) if unread else QColor(C.SUBTLE))
        painter.drawText(date_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, date_text)

        indicator_right = date_rect.left() - 7
        if header.is_flagged:
            star = icon("star-filled", "#E3A329", 13)
            star.paint(painter, QRect(indicator_right - 13, top + 2, 13, 13))
            indicator_right -= 17
        if header.has_attachments:
            clip = icon("paperclip", C.SUBTLE, 13)
            clip.paint(painter, QRect(indicator_right - 13, top + 2, 13, 13))
            indicator_right -= 17

        sender_left = left + 17
        sender_right = max(sender_left, indicator_right)
        painter.setFont(sender_font)
        painter.setPen(QColor(C.TEXT) if unread else QColor(C.TEXT_SOFT))
        sender_text = QFontMetrics(sender_font).elidedText(
            header.sender_name, Qt.TextElideMode.ElideRight, sender_right - sender_left
        )
        painter.drawText(
            QRect(sender_left, top, max(10, sender_right - sender_left), 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            sender_text,
        )

        subject_font = QFont(option.font)
        subject_font.setPixelSize(12)
        subject_font.setWeight(QFont.Weight.DemiBold if unread else QFont.Weight.Medium)
        painter.setFont(subject_font)
        painter.setPen(QColor(C.TEXT) if unread else QColor(C.TEXT_SOFT))
        subject_metrics = QFontMetrics(subject_font)
        subject = subject_or_placeholder(header.subject)
        subject = subject_metrics.elidedText(
            subject, Qt.TextElideMode.ElideRight, right - sender_left
        )
        painter.drawText(
            QRect(sender_left, top + 23, right - sender_left, 19),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            subject,
        )

        preview_font = QFont(option.font)
        preview_font.setPixelSize(10)
        preview_font.setWeight(QFont.Weight.Normal)
        painter.setFont(preview_font)
        painter.setPen(QColor(C.MUTED))
        preview_metrics = QFontMetrics(preview_font)
        preview_right = right
        show_folder = bool(getattr(index.model(), "show_folder", False))
        folder_text = ""
        if show_folder and header.folder:
            folder_text = header.folder.rsplit("/", 1)[-1]
            folder_metrics = QFontMetrics(preview_font)
            folder_width = min(120, folder_metrics.horizontalAdvance(folder_text) + 4)
            folder_rect = QRect(right - folder_width, top + 45, folder_width, 17)
            painter.setPen(QColor(C.ACCENT))
            painter.drawText(
                folder_rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                folder_text,
            )
            painter.setPen(QColor(C.MUTED))
            preview_right = folder_rect.left() - 8
        preview = preview_metrics.elidedText(
            header.preview,
            Qt.TextElideMode.ElideRight,
            max(20, preview_right - sender_left),
        )
        painter.drawText(
            QRect(sender_left, top + 45, max(20, preview_right - sender_left), 17),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            preview,
        )

        if index.row() < index.model().rowCount() - 1:
            painter.setPen(QColor("#EFF3F8"))
            y = option.rect.bottom() - 1
            painter.drawLine(left + 3, y, right, y)
        painter.restore()


class MessageListView(QListView):
    messageActivated = Signal(object)
    loadMoreRequested = Signal()
    contextMenuRequested = Signal(object, object)  # header, global QPoint
    starRequested = Signal(object)
    readToggleRequested = Signal(object)
    deleteRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MessageList")
        self.setItemDelegate(MessageDelegate(self))
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSpacing(0)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self._model: Optional[MessageListModel] = None
        self._last_load_emit = 0
        self._load_cooldown = QTimer(self)
        self._load_cooldown.setSingleShot(True)
        self._load_cooldown.setInterval(500)

    def set_model(self, model: MessageListModel) -> None:
        self._model = model
        super().setModel(model)
        self.selectionModel().currentChanged.connect(self._on_current_changed)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)

    def select_uid(self, uid: int) -> None:
        if self._model is None:
            return
        row = self._model.row_for_uid(uid)
        if row >= 0:
            index = self._model.index(row, 0)
            self.setCurrentIndex(index)
            self.scrollTo(index)

    def current_header(self) -> Optional[MessageHeader]:
        index = self.currentIndex()
        if not index.isValid() or self._model is None:
            return None
        return self._model.header_at(index.row())

    def _on_current_changed(self, current: QModelIndex, previous: QModelIndex) -> None:
        if not current.isValid() or self._model is None:
            return
        header = self._model.header_at(current.row())
        if header is not None:
            self.messageActivated.emit(header)

    def _on_scroll(self, value: int) -> None:
        if self._model is None:
            return
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            return
        if value >= bar.maximum() - 90:
            if not self._load_cooldown.isActive():
                self._load_cooldown.start()
                self.loadMoreRequested.emit()

    def _show_context_menu(self, point) -> None:
        if self._model is None:
            return
        index = self.indexAt(point)
        if not index.isValid():
            return
        header = self._model.header_at(index.row())
        if header is None:
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        act_open = menu.addAction("打开邮件")
        act_star = menu.addAction("取消星标" if header.is_flagged else "添加星标")
        act_read = menu.addAction("标记为未读" if not header.is_unread else "标记为已读")
        menu.addSeparator()
        act_delete = menu.addAction("删除")
        chosen = menu.exec(self.viewport().mapToGlobal(point))
        if chosen is None:
            return
        if chosen is act_open:
            self.messageActivated.emit(header)
        elif chosen is act_star:
            self.starRequested.emit(header)
        elif chosen is act_read:
            self.readToggleRequested.emit(header)
        elif chosen is act_delete:
            self.deleteRequested.emit(header)

    def reset_scroll(self) -> None:
        self.scrollToTop()
