"""Reusable widgets and small visual helpers."""

from __future__ import annotations

import hashlib
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QSizePolicy,
    QToolButton,
    QWidget,
    QWidgetItem,
)

from ..icons import icon
from ..theme import C

_AVATAR_COLORS = [
    "#2F8FEA",
    "#13A5A5",
    "#7C6AE8",
    "#E18452",
    "#3E9D6A",
    "#C75B8B",
    "#4B78C7",
    "#B7832E",
]


def avatar_color(identity: str) -> str:
    digest = hashlib.md5((identity or "?").encode("utf-8", "ignore")).digest()
    return _AVATAR_COLORS[digest[0] % len(_AVATAR_COLORS)]


def initials(name: str, address: str = "") -> str:
    text = (name or "").strip()
    if not text and address:
        text = address
    if not text:
        return "?"
    first = text[0]
    if first.isascii() and first.isalpha():
        return first.upper()
    return first


class Avatar(QWidget):
    def __init__(self, size: int = 38, parent=None):
        super().__init__(parent)
        self._size = size
        self._initial = "?"
        self._color = QColor(C.ACCENT)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_identity(self, name: str, address: str = "") -> None:
        self._initial = initials(name, address)
        self._color = QColor(avatar_color(address or name))
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(rect)
        font = QFont(self.font())
        font.setPixelSize(max(12, int(self._size * 0.42)))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._initial)
        painter.end()


class IconButton(QToolButton):
    def __init__(
        self,
        icon_name: str,
        tooltip: str = "",
        *,
        color: str = C.TEXT_SOFT,
        size: int = 18,
        button_size: int = 32,
        object_name: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._icon_name = icon_name
        self._icon_color = color
        self._icon_size = size
        self.setIcon(icon(icon_name, color, size))
        self.setIconSize(QSize(size, size))
        self.setFixedSize(button_size, button_size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setAutoRaise(True)
        if object_name:
            self.setObjectName(object_name)

    def set_icon(self, name: str, color: str | None = None) -> None:
        self._icon_name = name
        if color:
            self._icon_color = color
        self.setIcon(icon(self._icon_name, self._icon_color, self._icon_size))

    def set_icon_color(self, color: str) -> None:
        self._icon_color = color
        self.setIcon(icon(self._icon_name, color, self._icon_size))


class Spinner(QWidget):
    def __init__(self, size: int = 22, color: str = C.ACCENT, parent=None):
        super().__init__(parent)
        self._size = size
        self._color = QColor(color)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(size, size)

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        self.show()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._angle = (self._angle + 28) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(self._color, 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        margin = 3
        rect = QRectF(margin, margin, self.width() - 2 * margin, self.height() - 2 * margin)
        painter.drawArc(rect, int(-self._angle * 16), int(250 * 16))
        painter.end()


class FlowLayout(QLayout):
    """A compact wrapping layout (adapted from Qt's Flow Layout example)."""

    def __init__(self, parent=None, margin: int = 0, h_spacing: int = 8, v_spacing: int = 8):
        super().__init__(parent)
        self._items: list[QWidgetItem] = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def __del__(self):
        while self.count():
            self.takeAt(0)

    def addItem(self, item):  # noqa: N802
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_spacing
            if next_x - self._h_spacing > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + self._v_spacing
                next_x = x + hint.width() + self._h_spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


class Toast(QFrame):
    def __init__(self, parent: QWidget, message: str, icon_name: str = "check"):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 9, 16, 9)
        layout.setSpacing(9)
        glyph = QLabel()
        glyph.setPixmap(icon(icon_name, "#FFFFFF", 16).pixmap(16, 16))
        glyph.setStyleSheet("background: transparent;")
        label = QLabel(message)
        label.setObjectName("ToastText")
        label.setWordWrap(False)
        layout.addWidget(glyph)
        layout.addWidget(label)
        self.adjustSize()
        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._effect.setOpacity(0.0)
        self._anim_in = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim_in.setDuration(170)
        self._anim_in.setStartValue(0.0)
        self._anim_in.setEndValue(1.0)
        self._anim_in.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_out = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim_out.setDuration(220)
        self._anim_out.setStartValue(1.0)
        self._anim_out.setEndValue(0.0)
        self._anim_out.finished.connect(self.deleteLater)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._dismiss)

    def show_toast(self, duration: int = 3000) -> None:
        parent = self.parentWidget()
        if parent:
            self.adjustSize()
            x = max(16, (parent.width() - self.width()) // 2)
            y = max(16, parent.height() - self.height() - 56)
            self.move(x, y)
        self.show()
        self.raise_()
        self._anim_in.start()
        self._hide_timer.start(duration)

    def _dismiss(self) -> None:
        self._anim_out.start()


class ToastManager:
    def __init__(self, parent: QWidget):
        self.parent = parent
        self._current: Optional[Toast] = None

    def show(self, message: str, icon_name: str = "check", duration: int = 3000) -> None:
        if self._current is not None:
            try:
                self._current.deleteLater()
            except RuntimeError:
                pass
        toast = Toast(self.parent, message, icon_name)
        self._current = toast
        toast.show_toast(duration)
        # The old toast's ``destroyed`` signal fires after the new one is
        # installed; only clear the field when *this* toast is the current one.
        toast.destroyed.connect(lambda *_: self._clear(toast))

    def _clear(self, toast) -> None:
        if self._current is toast:
            self._current = None


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = text
        self.setText(text)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_full_text(self, text: str) -> None:
        self._full_text = text or ""
        self.setToolTip(self._full_text if len(self._full_text) > 50 else "")
        self._refresh()

    def full_text(self) -> str:
        return self._full_text

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh()

    def _refresh(self) -> None:
        metrics = QFontMetrics(self.font())
        elided = metrics.elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(20, self.width()))
        super().setText(elided)


def hline(parent=None, color: str = C.BORDER) -> QFrame:
    line = QFrame(parent)
    line.setFrameShape(QFrame.Shape.HLine)
    line.setStyleSheet(f"background: {color}; border: none; max-height: 1px;")
    line.setFixedHeight(1)
    return line


def shadow(widget: QWidget, blur: int = 30, offset: int = 8, alpha: int = 28) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, offset)
    effect.setColor(QColor(8, 28, 48, alpha))
    widget.setGraphicsEffect(effect)
