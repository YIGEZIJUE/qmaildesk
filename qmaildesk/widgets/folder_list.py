"""Dark sidebar folder navigation."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from ..icons import icon
from ..models import Folder
from ..theme import C

_FOLDER_ICONS = {
    "inbox": "inbox",
    "sent": "sent",
    "drafts": "drafts",
    "trash": "trash",
    "junk": "spam",
    "archive": "archive",
    "flagged": "star",
    "all": "folder",
    "other": "folder",
}

_USER_FOLDER = Qt.ItemDataRole.UserRole
_USER_UNREAD = Qt.ItemDataRole.UserRole + 1


class FolderDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):  # noqa: N802
        return QSize(180, 42)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        folder: Optional[Folder] = index.data(_USER_FOLDER)
        if folder is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        card = option.rect.adjusted(6, 2, -6, -2)
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 22))
            painter.drawRoundedRect(card, 9, 9)
            painter.setBrush(QColor(C.SKY))
            painter.drawRoundedRect(QRect(card.left() + 1, card.top() + 11, 3, 16), 1.5, 1.5)
        elif hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 12))
            painter.drawRoundedRect(card, 9, 9)

        icon_name = _FOLDER_ICONS.get(folder.role, "folder")
        color = "#FFFFFF" if selected else "#9DB3C7"
        glyph = icon(icon_name, color, 18)
        glyph_rect = QRect(card.left() + 12, card.center().y() - 9, 18, 18)
        glyph.paint(painter, glyph_rect)

        unread = int(index.data(_USER_UNREAD) or 0)
        badge_text = "99+" if unread > 99 else (str(unread) if unread > 0 else "")
        font = QFont(option.font)
        font.setPixelSize(13)
        font.setWeight(
            QFont.Weight.DemiBold if selected or unread else QFont.Weight.Normal
        )
        painter.setFont(font)
        text_left = glyph_rect.right() + 11
        text_right = card.right() - 12
        if badge_text:
            badge_font = QFont(font)
            badge_font.setPixelSize(10)
            badge_font.setWeight(QFont.Weight.DemiBold)
            badge_metrics = QFontMetrics(badge_font)
            badge_width = max(20, badge_metrics.horizontalAdvance(badge_text) + 12)
            badge_rect = QRect(
                card.right() - 10 - badge_width,
                card.center().y() - 9,
                badge_width,
                18,
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 235) if selected else QColor(C.ACCENT))
            painter.drawRoundedRect(badge_rect, 9, 9)
            painter.setFont(badge_font)
            painter.setPen(QColor(C.ACCENT_HOVER) if selected else QColor("#FFFFFF"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
            text_right = badge_rect.left() - 8

        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF") if selected else QColor("#C7D6E5"))
        metrics = QFontMetrics(font)
        available = max(20, text_right - text_left)
        label = metrics.elidedText(folder.display_name, Qt.TextElideMode.ElideRight, available)
        painter.drawText(
            QRect(text_left, card.top(), available, card.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )
        painter.restore()


class FolderList(QListWidget):
    folderSelected = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("FolderList")
        self.setItemDelegate(FolderDelegate(self))
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSpacing(0)
        self.setFrameShape(QListWidget.Shape.NoFrame)
        self.setStyleSheet("QListWidget#FolderList { background: transparent; border: none; }")
        self.currentItemChanged.connect(self._on_current_changed)

    def set_folders(self, folders: list[Folder], selected_name: str = "") -> None:
        self.blockSignals(True)
        self.clear()
        for folder in folders:
            if not folder.selectable:
                continue
            item = QListWidgetItem()
            item.setData(_USER_FOLDER, folder)
            item.setData(_USER_UNREAD, 0)
            item.setToolTip(folder.name)
            item.setSizeHint(QSize(180, 42))
            self.addItem(item)
            if folder.name == selected_name:
                self.setCurrentItem(item)
        self.blockSignals(False)

    def set_unread(self, folder_name: str, count: int) -> None:
        for row in range(self.count()):
            item = self.item(row)
            folder: Folder = item.data(_USER_FOLDER)
            if folder and folder.name == folder_name:
                item.setData(_USER_UNREAD, max(0, int(count)))
                self.viewport().update()
                return

    def update_counts(self, counts: dict[str, int]) -> None:
        for row in range(self.count()):
            item = self.item(row)
            folder: Folder = item.data(_USER_FOLDER)
            if folder and folder.name in counts:
                item.setData(_USER_UNREAD, max(0, int(counts[folder.name])))
        self.viewport().update()

    def adjust_unread(self, folder_name: str, delta: int) -> None:
        for row in range(self.count()):
            item = self.item(row)
            folder: Folder = item.data(_USER_FOLDER)
            if folder and folder.name == folder_name:
                current = int(item.data(_USER_UNREAD) or 0)
                item.setData(_USER_UNREAD, max(0, current + delta))
                self.viewport().update()
                return

    def select_folder(self, folder_name: str) -> None:
        for row in range(self.count()):
            item = self.item(row)
            folder: Folder = item.data(_USER_FOLDER)
            if folder and folder.name == folder_name:
                self.setCurrentItem(item)
                return

    def current_folder(self) -> Optional[Folder]:
        item = self.currentItem()
        return item.data(_USER_FOLDER) if item else None

    def _on_current_changed(self, current: QListWidgetItem, previous) -> None:
        if current is None:
            return
        folder: Optional[Folder] = current.data(_USER_FOLDER)
        if folder is not None:
            self.folderSelected.emit(folder)
