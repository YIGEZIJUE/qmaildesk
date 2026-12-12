"""Minimal welcome / connection status page."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QRadialGradient
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME_ZH, APP_TAGLINE
from ..icons import logo_pixmap
from ..theme import C
from .common import Spinner


class WelcomePage(QWidget):
    loginRequested = Signal()
    unlockRequested = Signal()
    retryRequested = Signal()
    reloginRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WelcomePage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._locked_mode = False
        self._build()
        self.show_idle()

    # -------------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0.0, QColor("#061624"))
        gradient.setColorAt(0.55, QColor("#081D2F"))
        gradient.setColorAt(1.0, QColor("#0C283E"))
        painter.fillRect(self.rect(), gradient)

        glow = QRadialGradient(
            QPointF(self.width() / 2, self.height() * 0.38),
            min(440.0, self.width() * 0.48),
        )
        glow.setColorAt(0.0, QColor(64, 157, 235, 36))
        glow.setColorAt(1.0, QColor(64, 157, 235, 0))
        painter.fillRect(self.rect(), glow)
        painter.end()

    # -------------------------------------------------------------------- build
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(40, 40, 40, 40)
        root.setSpacing(0)
        root.addStretch(1)

        center = QVBoxLayout()
        center.setSpacing(0)
        center.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        logo = QLabel()
        logo.setPixmap(logo_pixmap(50))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.addWidget(logo, 0, Qt.AlignmentFlag.AlignHCenter)
        center.addSpacing(14)

        brand = QLabel(APP_NAME_ZH)
        brand.setObjectName("WelcomeBrand")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.addWidget(brand, 0, Qt.AlignmentFlag.AlignHCenter)
        center.addSpacing(3)

        tagline = QLabel(APP_TAGLINE)
        tagline.setObjectName("WelcomeTagline")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.addWidget(tagline, 0, Qt.AlignmentFlag.AlignHCenter)
        center.addSpacing(34)

        self._account_hint = QLabel("")
        self._account_hint.setObjectName("WelcomeAccount")
        self._account_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._account_hint.setWordWrap(True)
        self._account_hint.setMaximumWidth(430)
        self._account_hint.hide()
        center.addWidget(self._account_hint, 0, Qt.AlignmentFlag.AlignHCenter)
        center.addSpacing(10)

        self._stack = QStackedWidget()
        self._stack.setFixedWidth(430)
        self._stack.addWidget(self._build_idle())
        self._stack.addWidget(self._build_connecting())
        self._stack.addWidget(self._build_error())
        center.addWidget(self._stack, 0, Qt.AlignmentFlag.AlignHCenter)

        root.addLayout(center)
        root.addStretch(1)

        self.setStyleSheet(
            f"""
            QWidget#WelcomePage {{ background: transparent; }}
            QStackedWidget {{ background: transparent; }}
            QLabel#WelcomeBrand {{
                color: #FFFFFF;
                font-size: 24pt;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#WelcomeTagline {{
                color: #6F889C;
                font-size: 8.5pt;
                background: transparent;
            }}
            QLabel#WelcomeAccount {{
                color: #7891A5;
                font-size: 8.5pt;
                background: transparent;
            }}
            QLabel#WelcomeState {{
                color: #FFFFFF;
                font-size: 17pt;
                font-weight: 600;
                background: transparent;
            }}
            QLabel#WelcomeText {{
                color: #91A9BC;
                font-size: 9.5pt;
                background: transparent;
            }}
            QLabel#WelcomeError {{
                color: #EFB9B9;
                font-size: 9pt;
                background: transparent;
            }}
            QPushButton#WelcomePrimary {{
                background: {C.ACCENT};
                color: #FFFFFF;
                font-weight: 600;
                min-height: 44px;
                border-radius: 9px;
            }}
            QPushButton#WelcomePrimary:hover {{ background: {C.ACCENT_HOVER}; }}
            QPushButton#WelcomePrimary:pressed {{ background: {C.ACCENT_PRESSED}; }}
            QPushButton#WelcomeLink {{
                color: #A6BFD2;
                background: transparent;
                font-size: 9pt;
                min-height: 30px;
            }}
            QPushButton#WelcomeLink:hover {{ color: #FFFFFF; }}
            """
        )

    def _state_page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        return page, layout

    def _state_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("WelcomeState")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        return label

    def _state_text(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("WelcomeText")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        return label

    def _primary_button(self, text: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("WelcomePrimary")
        button.setFixedWidth(238)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _build_idle(self) -> QWidget:
        page, layout = self._state_page()
        self._idle_title = self._state_title("连接你的邮箱")
        layout.addWidget(self._idle_title)
        layout.addSpacing(8)
        self._idle_text = self._state_text(
            "直连邮箱服务商的 IMAP / SMTP 服务器，不经过第三方。"
        )
        layout.addWidget(self._idle_text)
        layout.addSpacing(24)
        self._idle_button = self._primary_button("登录邮箱")
        self._idle_button.clicked.connect(self._on_primary_clicked)
        layout.addWidget(self._idle_button, 0, Qt.AlignmentFlag.AlignHCenter)
        return page

    def _build_connecting(self) -> QWidget:
        page, layout = self._state_page()
        self._connect_spinner = Spinner(24, "#68C2FF")
        layout.addWidget(self._connect_spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(16)
        layout.addWidget(self._state_title("正在连接"))
        layout.addSpacing(7)
        self._connect_stage = self._state_text("正在建立安全的 IMAP 连接…")
        layout.addWidget(self._connect_stage)
        return page

    def _build_error(self) -> QWidget:
        page, layout = self._state_page()
        layout.addWidget(self._state_title("连接未完成"))
        layout.addSpacing(9)
        self._error_text = QLabel("")
        self._error_text.setObjectName("WelcomeError")
        self._error_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error_text.setWordWrap(True)
        layout.addWidget(self._error_text)
        layout.addSpacing(20)
        retry = self._primary_button("重试连接")
        retry.clicked.connect(lambda: self.retryRequested.emit())
        layout.addWidget(retry, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(8)
        self._relogin_button = QPushButton("重新输入授权码")
        self._relogin_button.setObjectName("WelcomeLink")
        self._relogin_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._relogin_button.clicked.connect(lambda: self.reloginRequested.emit())
        layout.addWidget(
            self._relogin_button, 0, Qt.AlignmentFlag.AlignHCenter
        )
        return page

    # -------------------------------------------------------------------- states
    def _set_account(self, account_hint: str) -> None:
        self._account_hint.setText(account_hint or "")
        self._account_hint.setVisible(bool(account_hint))

    def _on_primary_clicked(self) -> None:
        if self._locked_mode:
            self.unlockRequested.emit()
        else:
            self.loginRequested.emit()

    def show_idle(
        self, account_hint: str = "", title: str = "", text: str = ""
    ) -> None:
        self._connect_spinner.stop()
        self._locked_mode = False
        self._idle_button.setText("登录邮箱")
        self._set_account(account_hint)
        self._idle_title.setText(title or "连接你的邮箱")
        self._idle_text.setText(
            text or "直连邮箱服务商的 IMAP / SMTP 服务器，不经过第三方。"
        )
        self._stack.setCurrentIndex(0)

    def show_locked(
        self,
        account_hint: str = "",
        title: str = "客户端已锁定",
        text: str = "输入便携密码，解锁已保存的邮箱。",
        button_text: str = "解锁客户端",
    ) -> None:
        self._connect_spinner.stop()
        self._locked_mode = True
        self._set_account(account_hint)
        self._idle_title.setText(title)
        self._idle_text.setText(text)
        self._idle_button.setText(button_text)
        self._stack.setCurrentIndex(0)

    def show_connecting(self, account_hint: str = "", stage: str = "") -> None:
        self._set_account(account_hint)
        self._connect_stage.setText(stage or "正在建立安全的 IMAP 连接…")
        self._connect_spinner.start()
        self._stack.setCurrentIndex(1)

    def show_error(
        self, account_hint: str, message: str, allow_relogin: bool = True
    ) -> None:
        self._connect_spinner.stop()
        self._set_account(account_hint)
        self._error_text.setText(message)
        self._relogin_button.setVisible(allow_relogin)
        self._stack.setCurrentIndex(2)

    def stop_animation(self) -> None:
        self._connect_spinner.stop()
