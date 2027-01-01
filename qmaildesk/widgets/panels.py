"""Small reusable sidebar and list-state panels used by the main window.

They are kept in their own module so ``main_window`` stays focused on session
and navigation orchestration rather than widget construction.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import providers
from ..icons import icon
from ..models import Account
from ..theme import C
from .common import Avatar, Spinner


class AccountCard(QFrame):
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AccountCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedHeight(64)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 9, 9, 9)
        layout.setSpacing(9)
        self._avatar = Avatar(34)
        layout.addWidget(self._avatar)
        text = QVBoxLayout()
        text.setSpacing(1)
        self._name = QLabel("")
        self._name.setObjectName("AccountName")
        self._name.setStyleSheet(
            "color: #FFFFFF; font-size: 9.5pt; font-weight: 600; background: transparent;"
        )
        self._email = QLabel("")
        self._email.setObjectName("AccountMail")
        self._email.setStyleSheet(
            f"color: {C.SIDEBAR_MUTED}; font-size: 8pt; background: transparent;"
        )
        text.addWidget(self._name)
        text.addWidget(self._email)
        layout.addLayout(text, 1)
        chevron = QLabel()
        chevron.setPixmap(icon("chevron-down", C.SIDEBAR_MUTED, 14).pixmap(14, 14))
        layout.addWidget(chevron)

    def set_account(self, account: Account) -> None:
        self._avatar.set_identity(account.human_name, account.email)
        self._name.setText(account.human_name)
        self._email.setText(account.email)
        provider = providers.describe_account(account)
        self.setToolTip(f"{account.email}\n{provider.name}\n点击切换或管理账户")

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class ListStatePage(QWidget):
    actionTriggered = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 36, 36, 36)
        layout.addStretch(1)
        self._spinner = Spinner(24, C.ACCENT)
        spinner_row = QHBoxLayout()
        spinner_row.addStretch(1)
        spinner_row.addWidget(self._spinner)
        spinner_row.addStretch(1)
        self._spinner.hide()
        layout.addLayout(spinner_row)
        self._glyph = QLabel()
        self._glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._glyph)
        self._title = QLabel("")
        self._title.setObjectName("EmptyTitle")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title.setWordWrap(True)
        layout.addWidget(self._title)
        layout.addSpacing(5)
        self._text = QLabel("")
        self._text.setObjectName("EmptyText")
        self._text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._text.setWordWrap(True)
        layout.addWidget(self._text)
        layout.addSpacing(12)
        self._button = QPushButton("重试")
        self._button.setObjectName("SecondaryButton")
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.clicked.connect(lambda: self.actionTriggered.emit())
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self._button)
        button_row.addStretch(1)
        layout.addLayout(button_row)
        layout.addStretch(1)
        self._button.hide()

    def stop_spinner(self) -> None:
        self._spinner.stop()

    def configure(
        self,
        *,
        title: str,
        text: str = "",
        icon_name: str = "inbox",
        spinner: bool = False,
        button_text: str = "",
        color: str = C.BORDER_STRONG,
    ) -> None:
        self._title.setText(title)
        self._text.setText(text)
        self._text.setVisible(bool(text))
        if icon_name and not spinner:
            self._glyph.setPixmap(icon(icon_name, color, 42).pixmap(42, 42))
        self._glyph.setVisible(bool(icon_name) and not spinner)
        if spinner:
            self._spinner.start()
        else:
            self._spinner.stop()
        self._button.setVisible(bool(button_text))
        if button_text:
            self._button.setText(button_text)
