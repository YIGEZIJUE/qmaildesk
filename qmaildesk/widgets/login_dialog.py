"""Provider-aware login dialog, server discovery and connection self-test."""

from __future__ import annotations

import logging
import re
import threading
from typing import Optional

from PySide6.QtCore import QRectF, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, APP_NAME_ZH, APP_TAGLINE
from .. import autoconfig, credentials, oauth, providers
from ..config import AppConfig
from ..icons import icon, logo_pixmap
from ..imap_session import MailSession, describe_imap_error
from ..models import AUTH_OAUTH2, AUTH_PASSWORD, Account, ServerSettings
from ..smtp_session import SmtpSession, describe_smtp_error
from ..theme import C
from .common import Spinner

LOG = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


class ConnectionTester(QThread):
    stageChanged = Signal(str)
    finishedTest = Signal(bool, str)

    def __init__(self, account: Account, secret: str, parent=None):
        super().__init__(parent)
        self.account = account
        self._secret = secret
        #: Refreshed OAuth bundle, when the login rotated the access token.
        self.current_secret = secret

    def run(self) -> None:
        imap: Optional[MailSession] = None
        smtp: Optional[SmtpSession] = None
        try:
            self.stageChanged.emit("正在验证 IMAP 登录与文件夹访问…")
            imap = MailSession(self.account, self._secret, timeout=20)
            imap.connect()
            folders = imap.list_folders()
            if not folders:
                raise RuntimeError("IMAP 登录成功，但服务器没有返回邮箱文件夹。")
            self.current_secret = imap.current_secret or self.current_secret
            imap.close()
            imap = None

            self.stageChanged.emit("正在验证 SMTP 登录…")
            smtp = SmtpSession(self.account, self.current_secret, timeout=20)
            smtp.connect()
            self.current_secret = smtp.current_secret or self.current_secret
            smtp.close()
            smtp = None
            self.finishedTest.emit(True, "连接成功")
        except Exception as exc:
            if isinstance(exc, Exception) and exc.__class__.__module__.startswith(
                "qmaildesk"
            ):
                try:
                    friendly = (
                        describe_smtp_error(exc, self.account)
                        if smtp is not None
                        else describe_imap_error(exc, self.account)
                    )
                except Exception:
                    friendly = exc
                message = str(friendly)
            else:
                message = str(exc) or "连接失败，请检查配置。"
            self.finishedTest.emit(False, message)
        finally:
            if imap is not None:
                try:
                    imap.close()
                except Exception:
                    pass
            if smtp is not None:
                try:
                    smtp.close()
                except Exception:
                    pass


class DiscoveryWorker(QThread):
    """Best-effort Thunderbird-style autoconfig lookup."""

    discovered = Signal(object)

    def __init__(self, email: str, timeout: float = 7.0, parent=None):
        super().__init__(parent)
        self.email = email
        self.timeout = timeout

    def run(self) -> None:
        try:
            found = autoconfig.discover(self.email, timeout=self.timeout)
        except Exception:  # noqa: BLE001 - discovery must never crash the UI
            LOG.debug("autoconfig failed", exc_info=True)
            found = None
        self.discovered.emit(found)


class OAuthWorker(QThread):
    """Runs the browser authorization flow without blocking the dialog."""

    urlReady = Signal(str)
    finishedFlow = Signal(bool, str, str)

    def __init__(
        self,
        provider: oauth.OAuthProvider,
        client_id: str,
        client_secret: str,
        login_hint: str,
        parent=None,
    ):
        super().__init__(parent)
        self.provider = provider
        self.client_id = client_id
        self.client_secret = client_secret
        self.login_hint = login_hint
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            bundle = oauth.run_authorization(
                self.provider,
                self.client_id,
                self.client_secret,
                login_hint=self.login_hint,
                timeout=oauth.DEFAULT_AUTH_TIMEOUT,
                on_url=lambda url: self.urlReady.emit(url),
                cancel=self._cancel,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the dialog
            message = str(exc) or "浏览器授权失败。"
            self.finishedFlow.emit(False, message, "")
            return
        self.finishedFlow.emit(True, "", bundle)


class LoginBrand(QFrame):
    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(85, 184, 255, 18))
        painter.drawEllipse(QRectF(self.width() - 165, 84, 280, 280))
        painter.setBrush(QColor(85, 184, 255, 10))
        painter.drawEllipse(QRectF(-110, self.height() - 200, 300, 300))
        painter.end()


class LoginDialog(QDialog):
    """One dialog for every provider.

    The fields are intentionally few: address, login method (only when the
    provider offers more than one), password and a single primary button.
    Server settings, sender name and the provider override live in the
    collapsible advanced section.
    """

    def __init__(self, config: AppConfig, parent=None, account: Optional[Account] = None):
        super().__init__(parent)
        self.config = config
        self.portable = bool(config.portable)
        self.existing = account
        self.account: Optional[Account] = None
        self.secret = ""
        self.remember = True
        self._provider: providers.Provider = providers.provider_for(
            account.email if account is not None else ""
        )
        self._provider_override = ""
        self._servers_touched = False
        self._advanced_auto_expanded = False
        self._applying = False
        self._test_thread: Optional[ConnectionTester] = None
        self._discovery_thread: Optional[DiscoveryWorker] = None
        self._oauth_thread: Optional[OAuthWorker] = None
        self._oauth_bundle = ""
        self._testing = False
        self._cancel_requested = False
        self._result_delivered = False

        self.setObjectName("LoginDialog")
        self.setWindowTitle(
            "登录 · QMailDesk" if account is None else "重新登录 · QMailDesk"
        )
        self.setModal(True)
        self.setMinimumSize(880, 600)
        self.resize(960, 660)
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(
                min(960, max(880, available.width() - 40)),
                min(660, max(600, available.height() - 40)),
            )
        self.setStyleSheet(self._stylesheet())

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._build_brand(root)
        self._build_form(root)
        self._prefill()
        self._update_remember_availability()

    # ------------------------------------------------------------------ styling
    def _stylesheet(self) -> str:
        return f"""
        QDialog#LoginDialog {{ background: {C.SURFACE}; }}
        QFrame#LoginBrand {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                        stop:0 #071B2E, stop:0.55 #0C2A45, stop:1 #113A5A);
            border: none;
        }}
        QLabel#LoginBrandName {{
            color: #FFFFFF;
            font-size: 18pt;
            font-weight: 700;
        }}
        QLabel#LoginBrandTag {{
            color: #8FA9BE;
            font-size: 8.5pt;
        }}
        QLabel#LoginHeading {{
            color: #FFFFFF;
            font-size: 24pt;
            font-weight: 700;
        }}
        QLabel#LoginBrandText {{
            color: #ABC2D5;
            font-size: 9.5pt;
        }}
        QLabel#LoginBrandFoot {{
            color: #6C879E;
            font-size: 8pt;
        }}
        QLabel#LoginTitle {{
            color: {C.TEXT};
            font-size: 20pt;
            font-weight: 700;
        }}
        QLabel#LoginSubtitle {{
            color: {C.MUTED};
            font-size: 9.5pt;
        }}
        QLabel#LoginFieldLabel {{
            color: {C.TEXT_SOFT};
            font-size: 9pt;
            font-weight: 600;
        }}
        QLabel#ProviderBadge {{
            color: {C.ACCENT_PRESSED};
            background: {C.ACCENT_SOFT};
            border-radius: 9px;
            padding: 3px 9px;
            font-size: 8.5pt;
            font-weight: 600;
        }}
        QLabel#ProviderServer {{
            color: {C.SUBTLE};
            font-size: 8.5pt;
        }}
        QLabel#LoginHint {{
            color: #64798C;
            font-size: 8.5pt;
        }}
        QFrame#LoginFooter {{
            background: {C.SURFACE_ALT};
            border-top: 1px solid {C.BORDER};
        }}
        QFrame#OAuthBox {{
            background: {C.SURFACE_ALT};
            border: 1px solid {C.BORDER};
            border-radius: 10px;
        }}
        QScrollArea#LoginScroll {{
            background: transparent;
            border: none;
        }}
        QScrollArea#LoginScroll > QWidget > QWidget {{
            background: transparent;
        }}
        """

    # -------------------------------------------------------------------- build
    def _build_brand(self, root: QHBoxLayout) -> None:
        brand = LoginBrand()
        brand.setObjectName("LoginBrand")
        brand.setFixedWidth(340)
        layout = QVBoxLayout(brand)
        layout.setContentsMargins(36, 30, 32, 26)
        layout.setSpacing(0)

        logo_row = QHBoxLayout()
        logo_row.setSpacing(11)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(42))
        logo_row.addWidget(logo)
        name_box = QVBoxLayout()
        name_box.setSpacing(0)
        name = QLabel(f"{APP_NAME_ZH} · {APP_NAME}")
        name.setObjectName("LoginBrandName")
        name_box.addWidget(name)
        tag = QLabel(APP_TAGLINE)
        tag.setObjectName("LoginBrandTag")
        name_box.addWidget(tag)
        logo_row.addLayout(name_box)
        logo_row.addStretch(1)
        layout.addLayout(logo_row)
        layout.addSpacing(58)

        heading = QLabel("连接你的\n邮箱")
        heading.setObjectName("LoginHeading")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        layout.addSpacing(14)
        intro = QLabel(
            "直接连接邮箱服务商的 IMAP / SMTP 服务器，\n"
            "邮件不经过任何第三方中转。"
        )
        intro.setObjectName("LoginBrandText")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        layout.addSpacing(22)
        supported = QLabel(
            "QQ 邮箱 · Gmail · Outlook · 163 / 126\n"
            "iCloud · Yahoo · 阿里邮箱 · 自建域名"
        )
        supported.setObjectName("LoginBrandTag")
        supported.setWordWrap(True)
        layout.addWidget(supported)
        layout.addStretch(1)
        foot = QLabel("开源桌面客户端 · 不收集邮件内容")
        foot.setObjectName("LoginBrandFoot")
        foot.setWordWrap(True)
        layout.addWidget(foot)
        root.addWidget(brand)

    def _build_form(self, root: QHBoxLayout) -> None:
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(44, 28, 44, 10)
        header_layout.setSpacing(5)
        title = QLabel("登录邮箱")
        title.setObjectName("LoginTitle")
        header_layout.addWidget(title)
        subtitle = QLabel(
            "凭据会加密保存到便携保险库"
            if self.portable
            else (
                "填写邮箱地址，服务器会自动匹配"
                if self.existing is None
                else "请重新输入该账户的登录凭据以恢复连接"
            )
        )
        subtitle.setObjectName("LoginSubtitle")
        subtitle.setWordWrap(True)
        header_layout.addWidget(subtitle)
        right_layout.addWidget(header)

        scroll = QScrollArea()
        scroll.setObjectName("LoginScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form_host = QWidget()
        form = QVBoxLayout(form_host)
        form.setContentsMargins(44, 10, 44, 16)
        form.setSpacing(0)

        self._email_label = self._field_label("邮箱地址")
        form.addWidget(self._email_label)
        self._email_edit = QLineEdit()
        self._email_edit.setPlaceholderText("name@example.com")
        self._email_edit.setMinimumHeight(42)
        self._email_edit.textEdited.connect(self._on_email_edited)
        self._email_edit.textChanged.connect(self._on_email_changed)
        self._email_edit.returnPressed.connect(self._on_login)
        form.addWidget(self._email_edit)
        form.addSpacing(7)

        provider_row = QHBoxLayout()
        provider_row.setSpacing(8)
        self._provider_badge = QLabel("")
        self._provider_badge.setObjectName("ProviderBadge")
        self._provider_badge.hide()
        provider_row.addWidget(self._provider_badge)
        self._provider_server = QLabel("")
        self._provider_server.setObjectName("ProviderServer")
        self._provider_server.setWordWrap(True)
        provider_row.addWidget(self._provider_server, 1)
        self._discover_btn = QPushButton("自动探测服务器")
        self._discover_btn.setObjectName("LinkButton")
        self._discover_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._discover_btn.clicked.connect(self._start_discovery)
        self._discover_btn.hide()
        provider_row.addWidget(self._discover_btn)
        form.addLayout(provider_row)
        form.addSpacing(14)

        self._auth_label = self._field_label("登录方式")
        form.addWidget(self._auth_label)
        self._auth_combo = QComboBox()
        self._auth_combo.setMinimumHeight(36)
        self._auth_combo.currentIndexChanged.connect(self._on_auth_method_changed)
        form.addWidget(self._auth_combo)
        self._auth_label.hide()
        self._auth_combo.hide()
        form.addSpacing(13)

        self._password_box = QWidget()
        password_layout = QVBoxLayout(self._password_box)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.setSpacing(0)
        self._secret_label = self._field_label("密码")
        password_layout.addWidget(self._secret_label)
        secret_row = QHBoxLayout()
        secret_row.setSpacing(7)
        self._secret_edit = QLineEdit()
        self._secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._secret_edit.setMinimumHeight(42)
        self._secret_edit.returnPressed.connect(self._on_login)
        secret_row.addWidget(self._secret_edit, 1)
        self._show_secret = QCheckBox("显示")
        self._show_secret.toggled.connect(
            lambda checked: self._secret_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        secret_row.addWidget(self._show_secret)
        password_layout.addLayout(secret_row)
        form.addWidget(self._password_box)
        form.addSpacing(6)

        # The provider hint and help link stay visible for every login method,
        # including OAuth-only providers such as Outlook.
        self._provider_note = QLabel("")
        self._provider_note.setObjectName("LoginHint")
        self._provider_note.setWordWrap(True)
        form.addWidget(self._provider_note)
        self._help_btn = QPushButton("打开服务商帮助")
        self._help_btn.setObjectName("LinkButton")
        self._help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._help_btn.clicked.connect(self._open_help)
        self._help_btn.hide()
        form.addWidget(self._help_btn)
        form.addSpacing(10)

        self._remember_check = QCheckBox("在本机记住凭据")
        self._remember_check.setChecked(True)
        form.addWidget(self._remember_check)
        self._remember_note = QLabel("")
        self._remember_note.setObjectName("HintText")
        self._remember_note.setWordWrap(True)
        form.addWidget(self._remember_note)
        form.addSpacing(8)

        self._oauth_box = QFrame()
        self._oauth_box.setObjectName("OAuthBox")
        oauth_layout = QVBoxLayout(self._oauth_box)
        oauth_layout.setContentsMargins(13, 12, 13, 12)
        oauth_layout.setSpacing(6)
        oauth_hint = QLabel(
            "浏览器授权由服务商完成，客户端不会接触你的密码。"
            "需要先在服务商控制台创建一个「桌面应用」类型的 OAuth 客户端。"
        )
        oauth_hint.setObjectName("LoginHint")
        oauth_hint.setWordWrap(True)
        oauth_layout.addWidget(oauth_hint)
        oauth_layout.addSpacing(2)
        self._client_id_label = self._field_label("OAuth 客户端 ID")
        oauth_layout.addWidget(self._client_id_label)
        self._client_id_edit = QLineEdit()
        self._client_id_edit.setPlaceholderText("例如 1234567890-abc.apps.googleusercontent.com")
        self._client_id_edit.setMinimumHeight(36)
        oauth_layout.addWidget(self._client_id_edit)
        self._client_secret_label = self._field_label("OAuth 客户端密钥（Google 必填）")
        oauth_layout.addWidget(self._client_secret_label)
        self._client_secret_edit = QLineEdit()
        self._client_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._client_secret_edit.setMinimumHeight(36)
        oauth_layout.addWidget(self._client_secret_edit)
        self._oauth_help_btn = QPushButton("如何创建 OAuth 客户端")
        self._oauth_help_btn.setObjectName("LinkButton")
        self._oauth_help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._oauth_help_btn.clicked.connect(self._open_oauth_console)
        oauth_layout.addWidget(self._oauth_help_btn)
        self._oauth_box.hide()
        form.addWidget(self._oauth_box)
        form.addSpacing(8)

        self._advanced_toggle = QPushButton("高级设置")
        self._advanced_toggle.setObjectName("LinkButton")
        self._advanced_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._advanced_toggle.setIcon(icon("settings", C.ACCENT_HOVER, 14))
        self._advanced_toggle.clicked.connect(self._toggle_advanced)
        form.addWidget(self._advanced_toggle)

        self._advanced_widget = QWidget()
        adv_layout = QVBoxLayout(self._advanced_widget)
        adv_layout.setContentsMargins(0, 6, 0, 2)
        adv_layout.setSpacing(6)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("显示给收件人的名字（选填）")
        self._name_edit.setMinimumHeight(34)
        self._name_edit.returnPressed.connect(self._on_login)
        self._service_combo = QComboBox()
        self._service_combo.setMinimumHeight(34)
        self._service_combo.addItem("自动识别", "")
        for provider_id, provider_name in providers.provider_choices():
            self._service_combo.addItem(provider_name, provider_id)
        self._service_combo.currentIndexChanged.connect(self._on_service_changed)
        self._username_edit = QLineEdit()
        self._username_edit.setPlaceholderText("留空则使用邮箱地址")
        self._username_edit.setMinimumHeight(34)
        grid.addWidget(QLabel("发件人名称"), 0, 0)
        grid.addWidget(self._name_edit, 0, 1)
        grid.addWidget(QLabel("服务商"), 1, 0)
        grid.addWidget(self._service_combo, 1, 1)
        grid.addWidget(QLabel("登录用户名"), 2, 0)
        grid.addWidget(self._username_edit, 2, 1)
        adv_layout.addLayout(grid)
        adv_layout.addSpacing(2)

        self._imap_host = QLineEdit()
        self._imap_host.setMinimumHeight(34)
        self._imap_port = QSpinBox()
        self._imap_port.setRange(1, 65535)
        self._imap_port.setFixedWidth(78)
        self._imap_security = self._security_combo("ssl")
        self._smtp_host = QLineEdit()
        self._smtp_host.setMinimumHeight(34)
        self._smtp_port = QSpinBox()
        self._smtp_port.setRange(1, 65535)
        self._smtp_port.setFixedWidth(78)
        self._smtp_security = self._security_combo("ssl")
        for edit in (self._imap_host, self._smtp_host):
            edit.textEdited.connect(self._mark_servers_touched)
        for spin in (self._imap_port, self._smtp_port):
            spin.valueChanged.connect(self._mark_servers_touched)
        self._imap_security.currentIndexChanged.connect(self._mark_servers_touched)
        self._smtp_security.currentIndexChanged.connect(self._mark_servers_touched)

        imap_row = QHBoxLayout()
        imap_row.addWidget(self._imap_host, 1)
        imap_row.addWidget(self._imap_port)
        imap_row.addWidget(self._imap_security)
        smtp_row = QHBoxLayout()
        smtp_row.addWidget(self._smtp_host, 1)
        smtp_row.addWidget(self._smtp_port)
        smtp_row.addWidget(self._smtp_security)
        adv_grid = QGridLayout()
        adv_grid.setHorizontalSpacing(8)
        adv_grid.setVerticalSpacing(5)
        adv_grid.setColumnStretch(1, 1)
        adv_grid.addWidget(QLabel("IMAP"), 0, 0)
        adv_grid.addLayout(imap_row, 0, 1)
        adv_grid.addWidget(QLabel("SMTP"), 1, 0)
        adv_grid.addLayout(smtp_row, 1, 1)
        adv_layout.addLayout(adv_grid)
        adv_note = QLabel(
            "服务商未列出时，取消“自动识别”后手动选择“自定义 IMAP / SMTP”并填写服务器。"
        )
        adv_note.setObjectName("HintText")
        adv_note.setWordWrap(True)
        adv_layout.addWidget(adv_note)
        self._advanced_widget.hide()
        form.addWidget(self._advanced_widget)
        form.addStretch(1)

        scroll.setWidget(form_host)
        right_layout.addWidget(scroll, 1)

        self._error_frame = QFrame()
        self._error_frame.setObjectName("ErrorBanner")
        error_layout = QHBoxLayout(self._error_frame)
        error_layout.setContentsMargins(11, 8, 11, 8)
        error_layout.setSpacing(8)
        err_glyph = QLabel()
        err_glyph.setPixmap(icon("warning", C.DANGER, 15).pixmap(15, 15))
        error_layout.addWidget(err_glyph)
        self._error_label = QLabel("")
        self._error_label.setWordWrap(True)
        self._error_label.setStyleSheet(
            f"color: {C.DANGER}; font-size: 8.5pt; background: transparent;"
        )
        error_layout.addWidget(self._error_label, 1)
        error_host = QWidget()
        error_host_layout = QHBoxLayout(error_host)
        error_host_layout.setContentsMargins(44, 4, 44, 0)
        error_host_layout.addWidget(self._error_frame)
        self._error_host = error_host
        self._error_host.hide()
        right_layout.addWidget(self._error_host)

        status_row = QWidget()
        status_layout = QHBoxLayout(status_row)
        status_layout.setContentsMargins(44, 5, 44, 0)
        status_layout.setSpacing(8)
        self._spinner = Spinner(16, C.ACCENT)
        self._spinner.hide()
        status_layout.addWidget(self._spinner)
        self._status_label = QLabel("")
        self._status_label.setObjectName("HintText")
        self._status_label.setWordWrap(True)
        status_layout.addWidget(self._status_label, 1)
        right_layout.addWidget(status_row)

        footer = QFrame()
        footer.setObjectName("LoginFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(44, 12, 44, 14)
        footer_layout.setSpacing(9)
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setObjectName("GhostButton")
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.reject)
        footer_layout.addStretch(1)
        footer_layout.addWidget(self._cancel_btn)
        self._login_btn = QPushButton("验证并登录")
        self._login_btn.setObjectName("PrimaryButton")
        self._login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._login_btn.setDefault(True)
        self._login_btn.clicked.connect(self._on_login)
        footer_layout.addWidget(self._login_btn)
        right_layout.addWidget(footer)

        root.addWidget(right, 1)

    def _field_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("LoginFieldLabel")
        return label

    def _security_combo(self, value: str) -> QComboBox:
        combo = QComboBox()
        combo.addItem("SSL", "ssl")
        combo.addItem("STARTTLS", "starttls")
        combo.addItem("无加密", "none")
        index = combo.findData(value)
        combo.setCurrentIndex(max(0, index))
        combo.setFixedWidth(112)
        return combo

    # ------------------------------------------------------------------- values
    def _prefill(self) -> None:
        if self.existing is not None:
            self._email_edit.setText(self.existing.email)
            self._email_edit.setReadOnly(True)
            self._email_edit.setStyleSheet(
                f"QLineEdit {{ background: {C.SURFACE_ALT}; color: {C.MUTED}; }}"
            )
            self._name_edit.setText(self.existing.display_name)
            self._username_edit.setText(
                "" if self.existing.username == self.existing.email else self.existing.username
            )
            self._provider = providers.provider_for(
                self.existing.email, self.existing.provider
            )
            self._provider_override = self.existing.provider
            self._apply_provider(self._provider, force_servers=False)
            self._imap_host.setText(self.existing.imap.host)
            self._imap_port.setValue(self.existing.imap.port)
            self._set_security(self._imap_security, self.existing.imap.security)
            self._smtp_host.setText(self.existing.smtp.host)
            self._smtp_port.setValue(self.existing.smtp.port)
            self._set_security(self._smtp_security, self.existing.smtp.security)
            self._remember_check.setChecked(self.existing.remember_secret)
            self._set_auth_method(self.existing.auth_method)
            index = self._service_combo.findData(self.existing.provider or "")
            if index >= 0:
                self._service_combo.blockSignals(True)
                self._service_combo.setCurrentIndex(index)
                self._service_combo.blockSignals(False)
            self._servers_touched = True
            if self.existing.uses_oauth:
                self._client_id_edit.setText(self.existing.oauth_client_id)
                saved_secret = self._saved_oauth_secret(self.existing.email)
                if saved_secret:
                    self._client_secret_edit.setPlaceholderText(
                        "已保存的密钥，留空则沿用"
                    )
        else:
            self._apply_provider(self._provider, force_servers=False)
        self._email_edit.setFocus()

    def _saved_oauth_secret(self, email: str) -> str:
        try:
            secret = self.config.get_secret(email) or ""
            if not oauth.is_oauth_bundle(secret):
                return ""
            return str(oauth.decode_bundle(secret).get("client_secret") or "")
        except Exception:
            return ""

    def _set_security(self, combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _update_remember_availability(self) -> None:
        if self.portable:
            self._remember_check.setChecked(True)
            self._remember_check.hide()
            self._remember_note.setText(
                "凭据会写入 U 盘上的便携保险库，由便携密码加密。"
            )
            return
        self._remember_check.show()
        available = credentials.available()
        if not available:
            self._remember_check.setChecked(False)
            self._remember_check.setEnabled(False)
            self._remember_note.setText(credentials.security_note())
        else:
            self._remember_check.setEnabled(True)
            self._remember_note.setText(credentials.security_note())

    def _toggle_advanced(self) -> None:
        visible = not self._advanced_widget.isVisible()
        self._advanced_auto_expanded = False
        self._advanced_widget.setVisible(visible)
        self._advanced_toggle.setText("收起高级设置" if visible else "高级设置")

    def _open_help(self) -> None:
        url = self._provider.help_url or self._provider.webmail_url
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _open_oauth_console(self) -> None:
        target = oauth.oauth_provider(self._provider.oauth)
        if target is not None and target.console_url:
            QDesktopServices.openUrl(QUrl(target.console_url))

    def _mark_servers_touched(self, *_args) -> None:
        if not self._applying:
            self._servers_touched = True

    # --------------------------------------------------------------- detection
    def _on_email_edited(self) -> None:
        self._provider_override = ""
        index = self._service_combo.findData("")
        if index >= 0:
            self._service_combo.blockSignals(True)
            self._service_combo.setCurrentIndex(index)
            self._service_combo.blockSignals(False)
        self._detect_provider(force_servers=not self._servers_touched)

    def _on_email_changed(self, _text: str) -> None:
        if not self._email_edit.isReadOnly():
            self._provider_override = ""

    def _collapse_auto_advanced(self) -> None:
        if self._advanced_auto_expanded and self._advanced_widget.isVisible():
            self._advanced_widget.hide()
            self._advanced_toggle.setText("高级设置")
        self._advanced_auto_expanded = False

    def _detect_provider(self, force_servers: bool) -> None:
        email = self._email_edit.text().strip()
        if not _EMAIL_RE.fullmatch(email):
            self._provider_badge.hide()
            self._provider_server.setText("")
            self._discover_btn.hide()
            self._collapse_auto_advanced()
            return
        provider = providers.provider_for(email, self._provider_override)
        self._apply_provider(provider, force_servers=force_servers)
        unknown = provider.id == "custom"
        self._discover_btn.setVisible(unknown)
        if unknown:
            # Show the server fields only while the provider is unknown.  When
            # the address resolves to a known provider (for example after the
            # user finishes typing "@qq.com"), collapse them again unless the
            # user opened them deliberately.
            if not self._advanced_widget.isVisible():
                self._advanced_widget.show()
                self._advanced_toggle.setText("收起高级设置")
                self._advanced_auto_expanded = True
        elif self._advanced_auto_expanded and self._advanced_widget.isVisible():
            self._advanced_widget.hide()
            self._advanced_toggle.setText("高级设置")
            self._advanced_auto_expanded = False

    def _apply_provider(self, provider: providers.Provider, force_servers: bool) -> None:
        self._provider = provider
        self._applying = True
        try:
            if force_servers:
                imap, smtp = provider.to_account_servers()
                if imap.host:
                    self._imap_host.setText(imap.host)
                    self._imap_port.setValue(imap.port)
                    self._set_security(self._imap_security, imap.security)
                if smtp.host:
                    self._smtp_host.setText(smtp.host)
                    self._smtp_port.setValue(smtp.port)
                    self._set_security(self._smtp_security, smtp.security)
                self._servers_touched = False
        finally:
            self._applying = False

        known = provider.id not in {"custom"} and not provider.name.startswith("自动识别")
        self._provider_badge.setText(provider.name if known else "未识别服务商")
        self._provider_badge.setVisible(bool(self._email_edit.text().strip()))
        if known:
            self._provider_server.setText(
                f"IMAP {provider.imap.host}:{provider.imap.port} · "
                f"SMTP {provider.smtp.host}:{provider.smtp.port}"
            )
        elif provider.imap.host:
            self._provider_server.setText(
                f"已按域名推测：{provider.imap.host} / {provider.smtp.host}"
            )
        else:
            self._provider_server.setText("请展开高级设置填写服务器地址")

        self._provider_note.setText(provider.note)
        self._secret_label.setText(provider.password_label or "密码")
        placeholders = {
            "授权码": "网页版邮箱生成的授权码",
            "授权密码": "网页版邮箱设置的授权密码",
            "应用专用密码": "16 位应用专用密码",
            "App 专用密码": "Apple ID 的 App 专用密码",
            "应用密码": "服务商生成的应用密码",
            "客户端专用密码": "客户端专用密码",
            "客户端授权码": "客户端授权码",
            "独立密码": "邮箱独立密码",
            "安全邮件密钥": "安全邮件密钥",
        }
        self._secret_edit.setPlaceholderText(
            placeholders.get(provider.password_label, "邮箱密码或客户端授权码")
        )
        self._help_btn.setVisible(bool(provider.help_url))
        self._help_btn.setText(f"打开 {provider.name} 帮助")

        oauth_config = (
            oauth.oauth_provider(provider.oauth) if provider.supports_oauth else None
        )
        secret_required = bool(
            oauth_config is not None and oauth_config.client_secret_required
        )
        self._client_secret_label.setVisible(secret_required)
        self._client_secret_edit.setVisible(secret_required)
        if not secret_required:
            self._client_secret_edit.clear()

        self._rebuild_auth_choices()
        self._refresh_primary_text()

    def _rebuild_auth_choices(self) -> None:
        provider = self._provider
        modes: list[str] = []
        if provider.supports_password:
            modes.append(AUTH_PASSWORD)
        if provider.supports_oauth:
            modes.append(AUTH_OAUTH2)
        if not modes:
            modes = [AUTH_PASSWORD]
        current = self._current_auth_method()
        self._auth_combo.blockSignals(True)
        self._auth_combo.clear()
        for mode in modes:
            self._auth_combo.addItem(providers.AUTH_LABELS[mode], mode)
        index = self._auth_combo.findData(current)
        if index < 0:
            index = 0
        self._auth_combo.setCurrentIndex(index)
        self._auth_combo.blockSignals(False)
        multiple = len(modes) > 1
        self._auth_label.setVisible(multiple)
        self._auth_combo.setVisible(multiple)
        self._on_auth_method_changed()

    def _current_auth_method(self) -> str:
        data = self._auth_combo.currentData()
        if data in {AUTH_PASSWORD, AUTH_OAUTH2}:
            return str(data)
        return self._provider.default_auth_method

    def _set_auth_method(self, method: str) -> None:
        index = self._auth_combo.findData(method)
        if index >= 0:
            self._auth_combo.setCurrentIndex(index)

    def _on_auth_method_changed(self, *_args) -> None:
        oauth_mode = self._current_auth_method() == AUTH_OAUTH2
        self._password_box.setVisible(not oauth_mode)
        self._oauth_box.setVisible(oauth_mode)
        self._refresh_primary_text()

    def _refresh_primary_text(self) -> None:
        if self._testing:
            self._login_btn.setText("正在验证…")
            return
        self._login_btn.setText(
            "浏览器登录并连接"
            if self._current_auth_method() == AUTH_OAUTH2
            else "验证并登录"
        )

    # --------------------------------------------------------------------- test
    def _show_error(self, message: str) -> None:
        self._error_label.setText(message)
        self._error_host.show()

    def _clear_error(self) -> None:
        self._error_label.setText("")
        self._error_host.hide()

    def _validate(self) -> Optional[Account]:
        email = self._email_edit.text().strip()
        if not _EMAIL_RE.fullmatch(email):
            self._show_error("请输入完整的邮箱地址，例如 name@example.com。")
            self._email_edit.setFocus()
            return None
        if any(ord(ch) > 127 for ch in email):
            self._show_error("邮箱地址应只包含 ASCII 字符。")
            self._email_edit.setFocus()
            return None
        oauth_mode = self._current_auth_method() == AUTH_OAUTH2
        if not oauth_mode:
            secret = self._secret_edit.text().strip()
            if not secret:
                self._show_error(
                    f"请输入{self._provider.password_label}。"
                    "部分服务商要求使用授权码或应用专用密码，而不是网页登录密码。"
                )
                self._secret_edit.setFocus()
                return None
        if not self._imap_host.text().strip() or not self._smtp_host.text().strip():
            self._show_error("服务器地址不能为空。")
            return None
        imap = ServerSettings(
            self._imap_host.text().strip(),
            self._imap_port.value(),
            str(self._imap_security.currentData()),
        ).normalised()
        smtp = ServerSettings(
            self._smtp_host.text().strip(),
            self._smtp_port.value(),
            str(self._smtp_security.currentData()),
        ).normalised()
        username = self._username_edit.text().strip() or email
        provider_id = self._provider.id
        if provider_id == "custom" and self._provider.name.startswith("自动识别"):
            provider_id = "custom"
        signature = self.existing.signature if self.existing is not None else ""
        send_copy = (
            self.existing.send_copy
            if self.existing is not None
            else providers.send_copy_default(self._provider)
        )
        account = Account(
            email=email,
            display_name=self._name_edit.text().strip(),
            username=username,
            imap=imap,
            smtp=smtp,
            signature=signature,
            remember_secret=self._remember_check.isChecked(),
            provider=provider_id,
            auth_method=AUTH_OAUTH2 if oauth_mode else AUTH_PASSWORD,
            send_copy=send_copy,
        )
        return account

    def _on_login(self) -> None:
        if self._testing:
            return
        self._cancel_requested = False
        account = self._validate()
        if account is None:
            return
        self._clear_error()
        if account.uses_oauth:
            self._start_oauth(account)
        else:
            self._start_test(account, self._secret_edit.text().strip())

    def _start_test(self, account: Account, secret: str) -> None:
        self._testing = True
        self._result_delivered = False
        self._set_enabled(False)
        self._status_label.setText("正在验证 IMAP 登录与文件夹访问…")
        self._spinner.start()
        thread = ConnectionTester(account, secret, self)
        self._test_thread = thread
        thread.stageChanged.connect(self._status_label.setText)
        thread.finishedTest.connect(
            lambda ok, message: self._on_test_done(account, ok, message)
        )
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_test_done(self, account: Account, ok: bool, message: str) -> None:
        if self._result_delivered:
            return
        self._result_delivered = True
        self._testing = False
        thread = self._test_thread
        self._spinner.stop()
        self._status_label.setText("")
        self._set_enabled(True)
        # The worker emits its result just before QThread.run() returns.  Let it
        # unwind before the dialog (and its child QThread) can be destroyed.
        if thread is not None:
            try:
                thread.wait(3000)
                refreshed = thread.current_secret
                thread.deleteLater()
            except RuntimeError:
                refreshed = ""
            self._test_thread = None
            if ok and refreshed:
                self._oauth_bundle = refreshed if account.uses_oauth else ""
        if self._cancel_requested:
            super().reject()
            return
        if not ok:
            self._show_error(message)
            if account.uses_oauth:
                self._client_id_edit.setFocus()
                self._client_id_edit.selectAll()
            else:
                self._secret_edit.setFocus()
                self._secret_edit.selectAll()
            return
        self.account = account
        if account.uses_oauth:
            self.secret = self._oauth_bundle or self._client_secret_edit.text().strip()
        else:
            self.secret = self._secret_edit.text().strip()
        self.remember = self._remember_check.isChecked()
        super().accept()

    # -------------------------------------------------------------------- oauth
    def _start_oauth(self, account: Account) -> None:
        provider = oauth.oauth_provider(self._provider.oauth)
        if provider is None:
            self._show_error("当前服务商没有配置 OAuth 授权端点。")
            return
        client_id = self._client_id_edit.text().strip() or (
            account.oauth_client_id if hasattr(account, "oauth_client_id") else ""
        )
        client_secret = self._client_secret_edit.text().strip()
        if not client_secret and self.existing is not None:
            client_secret = self._saved_oauth_secret(self.existing.email)
        if not client_id:
            self._show_error("请先填写 OAuth 客户端 ID。")
            self._client_id_edit.setFocus()
            return
        if provider.client_secret_required and not client_secret:
            self._show_error("该服务商的桌面客户端授权还需要 OAuth 客户端密钥。")
            self._client_secret_edit.setFocus()
            return
        self._testing = True
        self._pending_oauth_account = account
        self._client_id_for_bundle = client_id
        self._set_enabled(False)
        self._status_label.setText("正在启动浏览器授权…")
        self._spinner.start()
        thread = OAuthWorker(
            provider, client_id, client_secret, account.email, self
        )
        self._oauth_thread = thread
        thread.urlReady.connect(self._on_oauth_url)
        thread.finishedFlow.connect(self._on_oauth_done)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_oauth_url(self, url: str) -> None:
        self._status_label.setText("已打开浏览器，请在浏览器中完成授权…")
        QDesktopServices.openUrl(QUrl(url))

    def _on_oauth_done(self, ok: bool, message: str, bundle: str) -> None:
        thread = self._oauth_thread
        if thread is not None:
            try:
                thread.wait(2000)
                thread.deleteLater()
            except RuntimeError:
                pass
            self._oauth_thread = None
        self._spinner.stop()
        self._status_label.setText("")
        self._testing = False
        self._set_enabled(True)
        if not ok:
            if self._cancel_requested:
                super().reject()
                return
            self._show_error(message or "浏览器授权失败。")
            return
        self._oauth_bundle = bundle
        account = getattr(self, "_pending_oauth_account", None)
        if account is None:
            self._show_error("内部状态丢失，请重试。")
            return
        account.oauth_client_id = getattr(self, "_client_id_for_bundle", "")
        self._status_label.setText("授权成功，正在验证邮箱连接…")
        self._start_test(account, bundle)

    # ----------------------------------------------------------------- discovery
    def _start_discovery(self) -> None:
        email = self._email_edit.text().strip()
        if not _EMAIL_RE.fullmatch(email):
            self._show_error("请先填写完整的邮箱地址，再进行自动探测。")
            return
        if self._discovery_thread is not None:
            return
        self._discover_btn.setEnabled(False)
        self._discover_btn.setText("正在探测…")
        self._status_label.setText("正在向服务商查询自动配置…")
        self._spinner.start()
        thread = DiscoveryWorker(email, parent=self)
        self._discovery_thread = thread
        thread.discovered.connect(self._on_discovered)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_discovered(self, found) -> None:
        thread = self._discovery_thread
        if thread is not None:
            try:
                thread.wait(2000)
                thread.deleteLater()
            except RuntimeError:
                pass
            self._discovery_thread = None
        self._spinner.stop()
        self._status_label.setText("")
        self._discover_btn.setEnabled(True)
        self._discover_btn.setText("自动探测服务器")
        if found is None:
            self._advanced_widget.show()
            self._advanced_toggle.setText("收起高级设置")
            self._advanced_auto_expanded = False
            self._provider_server.setText("未能自动发现，请手动填写服务器地址")
            self._show_error(
                "无法自动发现服务器配置。请向邮箱服务商查询 IMAP/SMTP 地址后手动填写。"
            )
            return
        self._applying = True
        try:
            self._imap_host.setText(found.imap.host)
            self._imap_port.setValue(found.imap.port)
            self._set_security(self._imap_security, found.imap.security)
            self._smtp_host.setText(found.smtp.host)
            self._smtp_port.setValue(found.smtp.port)
            self._set_security(self._smtp_security, found.smtp.security)
            if found.username and found.username != self._email_edit.text().strip():
                self._username_edit.setText(found.username)
        finally:
            self._applying = False
        self._servers_touched = True
        name = found.provider_name or "自动发现"
        self._provider_badge.setText(name)
        self._provider_badge.show()
        self._provider_server.setText(
            f"IMAP {found.imap.host}:{found.imap.port} · "
            f"SMTP {found.smtp.host}:{found.smtp.port}"
        )
        self._clear_error()
        self._status_label.setText("已自动填入服务器，请填写凭据后登录。")

    def _on_service_changed(self, _index: int) -> None:
        provider_id = str(self._service_combo.currentData() or "")
        if not provider_id:
            self._provider_override = ""
            self._detect_provider(force_servers=True)
            return
        provider = providers.provider_by_id(provider_id)
        if provider is None:
            return
        self._provider_override = provider_id
        self._apply_provider(provider, force_servers=True)
        if provider_id == "custom":
            self._advanced_widget.show()
            self._advanced_toggle.setText("收起高级设置")
            self._advanced_auto_expanded = False

    # -------------------------------------------------------------------- state
    def _set_enabled(self, enabled: bool) -> None:
        for widget in (
            self._email_edit,
            self._name_edit,
            self._secret_edit,
            self._remember_check,
            self._advanced_toggle,
            self._cancel_btn,
            self._login_btn,
            self._imap_host,
            self._imap_port,
            self._imap_security,
            self._smtp_host,
            self._smtp_port,
            self._smtp_security,
            self._show_secret,
            self._auth_combo,
            self._service_combo,
            self._username_edit,
            self._client_id_edit,
            self._client_secret_edit,
            self._discover_btn,
            self._help_btn,
        ):
            widget.setEnabled(enabled)
        self._refresh_primary_text()
        if enabled:
            self._update_remember_availability()

    def reject(self) -> None:  # noqa: D401
        if self._testing:
            self._cancel_requested = True
            thread = self._oauth_thread
            if thread is not None:
                thread.cancel()
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._testing:
            event.ignore()
            return
        if self._discovery_thread is not None:
            self._discovery_thread.wait(8000)
            self._discovery_thread = None
        super().closeEvent(event)
