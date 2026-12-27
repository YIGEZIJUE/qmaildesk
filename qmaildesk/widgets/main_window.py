"""Main application window and mailbox session orchestration."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Callable, Optional
from uuid import uuid4

from PySide6.QtCore import QEvent, QModelIndex, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, APP_NAME_ZH, __version__, providers
from ..config import AppConfig, ConfigError
from ..folders import STARRED_FOLDER_NAME, make_starred_folder
from ..html_render import cleanup_preview_files
from ..icons import app_icon, icon, logo_pixmap
from ..models import (
    Account,
    Folder,
    MessageHeader,
    ParsedMessage,
    normalise_flags,
)
from ..store import MailStore
from ..theme import C
from ..worker import MAX_SEARCH_RESULTS, MailWorker
from .common import Avatar, IconButton, Spinner, ToastManager
from .composer import ComposeWindow
from .folder_list import FolderList
from .login_dialog import LoginDialog
from .message_list import MessageListModel, MessageListView
from .portable_dialogs import PortableSetupDialog, PortableUnlockDialog
from .reader import ReaderPane
from .settings_dialog import SettingsDialog
from .welcome import WelcomePage

LOG = logging.getLogger(__name__)

try:
    from shiboken6 import isValid as _qt_is_valid
except Exception:  # pragma: no cover
    def _qt_is_valid(_obj) -> bool:
        return True


def _now_text() -> str:
    return datetime.now().strftime("%H:%M")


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
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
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


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, store: MailStore, parent=None):
        super().__init__(parent)
        self.config = config
        self.store = store
        self._account: Optional[Account] = None
        self._secret = ""
        self._secrets: dict[str, str] = {}
        self._gen = 0
        self._folders: list[Folder] = []
        self._current_folder: Optional[Folder] = None
        self._folder_session = ""
        self._page_uidvalidity = 0
        self._page_loading = False
        self._more_pending = False
        self._loaded_count = 0
        self._total = 0
        self._has_more = False
        self._selected_uid = 0
        self._selected_header: Optional[MessageHeader] = None
        self._current_content: Optional[ParsedMessage] = None
        self._message_op = ""
        self._message_folder = ""
        self._full_load_op = ""
        self._pending_forward = False
        self._pending_flags: dict[tuple[str, int, str], set[str]] = {}
        self._auto_read_restore: Optional[tuple[int, set[str]]] = None
        self._composers: set[ComposeWindow] = set()
        self._composer_ops: dict[str, ComposeWindow] = {}
        self._login_dialog: Optional[LoginDialog] = None
        self._portable_dialog: Optional[QDialog] = None
        self._portable_locked = bool(self.config.portable)
        self._closing = False
        self._empty_action: Optional[Callable[[], None]] = None
        self._prefs = self.config.preferences
        self._search_op = ""
        self._search_query = ""
        self._last_activity = time.monotonic()
        self._auto_refresh_timer = QTimer(self)
        self._auto_refresh_timer.timeout.connect(self._auto_refresh_tick)
        self._auto_lock_timer = QTimer(self)
        self._auto_lock_timer.setInterval(30_000)
        self._auto_lock_timer.timeout.connect(self._auto_lock_tick)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        self.setWindowTitle(f"{APP_NAME_ZH} · {APP_NAME}")
        self.setWindowIcon(app_icon())
        self.resize(1360, 880)
        self.setMinimumSize(960, 620)
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(
                min(1360, max(960, available.width() - 48)),
                min(880, max(620, available.height() - 48)),
            )

        self._toast = ToastManager(self)
        self._pages = QStackedWidget(self)
        self._welcome = WelcomePage()
        self._workspace = self._build_workspace()
        self._pages.addWidget(self._welcome)
        self._pages.addWidget(self._workspace)
        self.setCentralWidget(self._pages)

        self._welcome.loginRequested.connect(lambda: self._open_login_dialog(None))
        self._welcome.unlockRequested.connect(self._on_unlock_requested)
        self._welcome.retryRequested.connect(self._retry_connection)
        self._welcome.reloginRequested.connect(self._relogin)
        self._build_shortcuts()
        self._page_timeout = QTimer(self)
        self._page_timeout.setSingleShot(True)
        self._page_timeout.setInterval(35000)
        self._page_timeout.timeout.connect(self._on_page_timeout)

        self.worker = MailWorker(store, self)
        self.worker.event.connect(self._on_worker_event)
        self.worker.start()
        self._apply_window_style()
        self._apply_auto_timers()
        QTimer.singleShot(0, self._boot)
    # --------------------------------------------------------------------- build
    def _build_workspace(self) -> QWidget:
        workspace = QWidget()
        workspace.setObjectName("Workspace")
        outer = QHBoxLayout(workspace)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        sidebar = self._build_sidebar()
        outer.addWidget(sidebar)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._build_top_bar())

        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(1)
        self._list_pane = self._build_list_pane()
        self.reader = ReaderPane()
        # Older versions wrote browser previews to the system temp directory.
        # Purge those legacy files; portable mode removes every preview file.
        cleanup_preview_files(
            max_age_seconds=0 if self.config.portable else 24 * 60 * 60
        )
        self._splitter.addWidget(self._list_pane)
        self._splitter.addWidget(self.reader)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([410, 900])
        content_layout.addWidget(self._splitter, 1)
        content_layout.addWidget(self._build_status_bar())
        outer.addWidget(content, 1)

        self.reader.replyRequested.connect(self._reply)
        self.reader.forwardRequested.connect(self._forward)
        self.reader.starToggled.connect(self._toggle_star)
        self.reader.deleteRequested.connect(self._delete_current)
        self.reader.readStateRequested.connect(self._set_read_state)
        self.reader.mailtoRequested.connect(self._compose_to)
        self.reader.retryRequested.connect(self._retry_message)
        self.reader.fullLoadRequested.connect(self._load_full_current)
        self.reader.notified.connect(self._notify)
        return workspace

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(252)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 20, 16, 14)
        layout.setSpacing(0)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(34))
        brand_row.addWidget(logo)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        name = QLabel(f"{APP_NAME_ZH} · {APP_NAME}")
        name.setStyleSheet(
            "color: #FFFFFF; font-size: 13pt; font-weight: 700; background: transparent;"
        )
        brand_text.addWidget(name)
        tag = QLabel("MULTI-PROVIDER MAIL DESKTOP")
        tag.setStyleSheet(
            f"color: {C.SIDEBAR_MUTED}; font-size: 7pt; background: transparent;"
            "letter-spacing: 1px;"
        )
        brand_text.addWidget(tag)
        brand_row.addLayout(brand_text)
        brand_row.addStretch(1)
        layout.addLayout(brand_row)
        layout.addSpacing(20)

        self._account_card = AccountCard()
        self._account_card.clicked.connect(self._open_account_menu)
        layout.addWidget(self._account_card)
        layout.addSpacing(22)

        section_row = QHBoxLayout()
        section = QLabel("邮箱文件夹")
        section.setStyleSheet(
            f"color: {C.SIDEBAR_MUTED}; font-size: 8pt; font-weight: 600;"
            "background: transparent;"
        )
        section_row.addWidget(section)
        section_row.addStretch(1)
        refresh = IconButton(
            "refresh",
            "刷新文件夹与未读数",
            color=C.SIDEBAR_MUTED,
            size=14,
            button_size=26,
            object_name="SidebarButton",
        )
        refresh.clicked.connect(self._refresh_counts)
        section_row.addWidget(refresh)
        layout.addLayout(section_row)
        layout.addSpacing(5)

        self._folder_list = FolderList()
        self._folder_list.folderSelected.connect(self._on_folder_selected)
        layout.addWidget(self._folder_list, 1)
        layout.addSpacing(8)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {C.SIDEBAR_LINE};")
        layout.addWidget(line)
        layout.addSpacing(10)

        status_row = QHBoxLayout()
        status_row.setSpacing(7)
        self._sidebar_dot = QLabel()
        self._sidebar_dot.setFixedSize(7, 7)
        self._sidebar_dot.setStyleSheet("background: #48D39B; border-radius: 3.5px;")
        status_row.addWidget(self._sidebar_dot)
        self._sidebar_status = QLabel("已连接")
        self._sidebar_status.setStyleSheet(
            f"color: {C.SIDEBAR_MUTED}; font-size: 8pt; background: transparent;"
        )
        status_row.addWidget(self._sidebar_status)
        status_row.addStretch(1)
        layout.addLayout(status_row)
        layout.addSpacing(7)

        settings = QPushButton("设置与账户")
        settings.setObjectName("SidebarAction")
        settings.setIcon(icon("settings", "#9DB3C7", 16))
        settings.setIconSize(QSize(16, 16))
        settings.setCursor(Qt.CursorShape.PointingHandCursor)
        settings.clicked.connect(self._open_settings)
        footer_row = QHBoxLayout()
        footer_row.setSpacing(4)
        footer_row.addWidget(settings, 1)
        self._lock_btn = IconButton(
            "lock",
            "锁定客户端 (Ctrl+L)",
            color="#9DB3C7",
            size=16,
            button_size=34,
            object_name="SidebarButton",
        )
        self._lock_btn.clicked.connect(self._lock_client)
        self._lock_btn.hide()
        footer_row.addWidget(self._lock_btn)
        layout.addLayout(footer_row)

        version = QLabel(
            f"v{__version__} · {'便携模式' if self.config.portable else '非官方客户端'}"
        )
        version.setStyleSheet(
            f"color: #5F7A90; font-size: 7.5pt; background: transparent;"
        )
        layout.addSpacing(4)
        layout.addWidget(version)
        return sidebar

    def _build_top_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(76)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(24, 0, 22, 0)
        layout.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        self._page_title = QLabel("收件箱")
        self._page_title.setObjectName("PageTitle")
        title_box.addWidget(self._page_title)
        self._page_count = QLabel("")
        self._page_count.setObjectName("PageCount")
        title_box.addWidget(self._page_count)
        layout.addLayout(title_box)
        layout.addStretch(1)

        self._search = QLineEdit()
        self._search.setObjectName("SearchInput")
        self._search.setPlaceholderText("筛选已加载邮件")
        self._search.setClearButtonEnabled(True)
        self._search.addAction(
            icon("search", C.SUBTLE, 15), QLineEdit.ActionPosition.LeadingPosition
        )
        self._search.setFixedWidth(248)
        self._search.setEnabled(False)
        self._search.textChanged.connect(self._on_search_changed)
        layout.addWidget(self._search)
        self._refresh_btn = IconButton(
            "refresh", "刷新当前文件夹 (F5)", color=C.TEXT_SOFT, size=18, button_size=34
        )
        self._refresh_btn.clicked.connect(self._refresh_current_folder)
        self._refresh_btn.setEnabled(False)
        layout.addWidget(self._refresh_btn)
        layout.addSpacing(4)
        self._compose_btn = QPushButton("写邮件")
        self._compose_btn.setObjectName("PrimaryButton")
        self._compose_btn.setIcon(icon("compose", "#FFFFFF", 16))
        self._compose_btn.setIconSize(QSize(16, 16))
        self._compose_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._compose_btn.setEnabled(False)
        self._compose_btn.clicked.connect(lambda: self._compose_new())
        layout.addWidget(self._compose_btn)
        return bar

    def _build_list_pane(self) -> QWidget:
        pane = QFrame()
        pane.setObjectName("ListPane")
        pane.setMinimumWidth(340)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._list_stack = QStackedWidget()
        self._message_model = MessageListModel(self)
        self._message_view = MessageListView()
        self._message_view.set_model(self._message_model)
        self._message_view.messageActivated.connect(self._open_message)
        self._message_view.loadMoreRequested.connect(self._load_more)
        self._message_view.starRequested.connect(self._toggle_star_for)
        self._message_view.readToggleRequested.connect(self._toggle_read_for)
        self._message_view.deleteRequested.connect(self._delete_header)

        list_page = QWidget()
        list_layout = QVBoxLayout(list_page)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(0)
        list_layout.addWidget(self._message_view, 0)
        self._message_view.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._list_footer = QFrame()
        self._list_footer.setObjectName("ListFooter")
        footer_layout = QHBoxLayout(self._list_footer)
        footer_layout.setContentsMargins(16, 5, 12, 5)
        footer_layout.setSpacing(8)
        self._list_footer_label = QLabel("")
        self._list_footer_label.setObjectName("StatusText")
        footer_layout.addWidget(self._list_footer_label)
        footer_layout.addStretch(1)
        self._load_more_btn = QPushButton("加载更多")
        self._load_more_btn.setObjectName("LinkButton")
        self._load_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._load_more_btn.clicked.connect(self._load_more)
        footer_layout.addWidget(self._load_more_btn)
        self._list_footer.hide()
        list_layout.addWidget(self._list_footer)
        self._list_stack.addWidget(list_page)

        self._list_loading = ListStatePage()
        self._list_loading.configure(
            title="正在同步邮件…",
            text="通过安全连接读取邮件摘要",
            spinner=True,
        )
        self._list_empty = ListStatePage()
        self._list_empty.configure(
            title="收件箱是空的",
            text="这里还没有邮件。",
            icon_name="inbox",
        )
        self._list_empty.actionTriggered.connect(self._on_empty_action)
        self._list_error = ListStatePage()
        self._list_error.configure(
            title="邮件同步失败",
            text="请检查网络后重试。",
            icon_name="warning",
            button_text="重试",
            color=C.WARNING,
        )
        self._list_error.actionTriggered.connect(self._retry_page)
        self._list_stack.addWidget(self._list_loading)
        self._list_stack.addWidget(self._list_empty)
        self._list_stack.addWidget(self._list_error)
        self._list_stack.setCurrentWidget(self._list_loading)
        layout.addWidget(self._list_stack, 1)
        return pane

    def _build_status_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("StatusBar")
        bar.setFixedHeight(32)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(18, 0, 16, 0)
        layout.setSpacing(7)
        self._status_dot = QLabel()
        self._status_dot.setFixedSize(7, 7)
        self._status_dot.setStyleSheet("background: #B9C7D4; border-radius: 3.5px;")
        layout.addWidget(self._status_dot)
        self._connection_status = QLabel("未连接")
        self._connection_status.setObjectName("StatusText")
        layout.addWidget(self._connection_status)
        self._sync_spinner = Spinner(12, C.ACCENT)
        self._sync_spinner.hide()
        layout.addSpacing(4)
        layout.addWidget(self._sync_spinner)
        self._sync_text = QLabel("")
        self._sync_text.setObjectName("StatusText")
        layout.addWidget(self._sync_text)
        layout.addStretch(1)
        self._status_count = QLabel("")
        self._status_count.setObjectName("StatusText")
        layout.addWidget(self._status_count)
        separator = QFrame()
        separator.setFixedSize(1, 13)
        separator.setStyleSheet(f"background: {C.BORDER};")
        layout.addWidget(separator)
        self._last_sync = QLabel("")
        self._last_sync.setObjectName("StatusText")
        layout.addWidget(self._last_sync)
        return bar

    def _apply_window_style(self) -> None:
        self.setStyleSheet(
            f"""
            QFrame#AccountCard {{
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 12px;
            }}
            QFrame#AccountCard:hover {{
                background: rgba(255, 255, 255, 0.10);
                border-color: rgba(255, 255, 255, 0.15);
            }}
            QFrame#ListFooter {{
                background: {C.SURFACE_ALT};
                border-top: 1px solid {C.BORDER};
            }}
            QLabel#SidebarVersion {{
                color: #5F7A90;
            }}
            """
        )

    def _build_shortcuts(self) -> None:
        self._shortcuts: list[QShortcut] = []
        bindings = [
            ("Ctrl+N", self._compose_new, Qt.ShortcutContext.WindowShortcut),
            ("F5", self._refresh_current_folder, Qt.ShortcutContext.WindowShortcut),
            ("Ctrl+R", lambda: self._reply(False), Qt.ShortcutContext.WindowShortcut),
            ("Ctrl+Shift+R", lambda: self._reply(True), Qt.ShortcutContext.WindowShortcut),
            ("Ctrl+Shift+F", self._forward, Qt.ShortcutContext.WindowShortcut),
            ("Ctrl+F", self._focus_search, Qt.ShortcutContext.WindowShortcut),
            ("Delete", self._delete_selected_shortcut, Qt.ShortcutContext.WindowShortcut),
            ("Ctrl+,", self._open_settings, Qt.ShortcutContext.WindowShortcut),
            ("Ctrl+L", self._lock_client, Qt.ShortcutContext.WindowShortcut),
        ]
        for sequence, handler, context in bindings:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(context)
            shortcut.activated.connect(handler)
            self._shortcuts.append(shortcut)

    # --------------------------------------------------------------------- boot
    def _boot(self) -> None:
        if self.config.portable:
            self._boot_portable()
            return
        account = self.config.active_account
        if account is None:
            self._welcome.show_idle()
            QTimer.singleShot(260, lambda: self._open_login_dialog(None))
            return
        secret = self.config.get_secret(account.email)
        if not secret:
            has_token = self.config.has_secret(account.email)
            self._welcome.show_idle(
                account.email,
                title="需要重新登录",
                text=(
                    "本机保存的凭据无法解密，请重新输入。"
                    if has_token
                    else "为了账户安全，本次启动需要重新输入登录凭据。"
                ),
            )
            QTimer.singleShot(
                260, lambda account=account: self._open_login_dialog(account)
            )
            return
        self._begin_connect(account, secret)

    def _boot_portable(self) -> None:
        self._portable_locked = True
        self._update_lock_button()
        if self.config.has_portable_vault():
            self._show_locked_state()
            QTimer.singleShot(180, self._prompt_unlock_portable)
        else:
            self._show_setup_state()
            QTimer.singleShot(180, self._prompt_portable_setup)

    def _show_locked_state(self) -> None:
        self._portable_locked = True
        self._welcome.show_locked(
            account_hint=self.config.active_email,
            title="轻邮已锁定",
            text="输入便携密码，解锁 U 盘保险库中的邮箱凭据。",
            button_text="解锁客户端",
        )
        self._pages.setCurrentWidget(self._welcome)
        self.setWindowTitle(f"{APP_NAME_ZH} · 已锁定")
        self._update_lock_button()

    def _show_setup_state(self) -> None:
        self._portable_locked = True
        self._welcome.show_locked(
            title="设置便携密码",
            text="设置一个便携密码，用于加密 U 盘中的邮箱凭据。之后换电脑只需解锁。",
            button_text="设置便携密码",
        )
        self._pages.setCurrentWidget(self._welcome)
        self.setWindowTitle(f"{APP_NAME_ZH} · 便携模式")
        self._update_lock_button()

    def _on_unlock_requested(self) -> None:
        if not self.config.portable:
            return
        if self.config.has_portable_vault():
            self._prompt_unlock_portable()
        else:
            self._prompt_portable_setup()

    def _prompt_unlock_portable(self) -> None:
        if self._portable_dialog is not None:
            self._portable_dialog.raise_()
            return
        if not self.config.has_portable_vault():
            self._show_setup_state()
            self._prompt_portable_setup()
            return
        dialog = PortableUnlockDialog(self.config, self)
        self._portable_dialog = dialog
        try:
            accepted = dialog.exec()
        finally:
            self._portable_dialog = None
        reset_done = bool(getattr(dialog, "reset_done", False))
        dialog.deleteLater()
        if not accepted:
            return
        if reset_done:
            self._show_setup_state()
            QTimer.singleShot(100, self._prompt_portable_setup)
            return
        self._portable_locked = False
        self._on_portable_unlocked()

    def _prompt_portable_setup(self) -> None:
        if self._portable_dialog is not None:
            self._portable_dialog.raise_()
            return
        if self.config.has_portable_vault():
            self._prompt_unlock_portable()
            return
        dialog = PortableSetupDialog(self.config, self)
        self._portable_dialog = dialog
        try:
            accepted = dialog.exec()
        finally:
            self._portable_dialog = None
        dialog.deleteLater()
        if not accepted:
            self._show_setup_state()
            return
        self._portable_locked = False
        self._on_portable_unlocked()

    def _on_portable_unlocked(self) -> None:
        self._portable_locked = False
        self._last_activity = time.monotonic()
        self._apply_auto_timers()
        self._update_lock_button()
        try:
            self.store.clear_cache()
        except Exception:
            LOG.debug("could not clear in-memory cache after unlock", exc_info=True)
        account = self.config.active_account
        if account is not None:
            secret = self.config.get_secret(account.email)
            if secret:
                self._begin_connect(account, secret)
                return
            self._welcome.show_idle(
                account.email,
                title="需要登录",
                text="保险库已解锁，但还没有保存这个账户的授权码。",
            )
            QTimer.singleShot(
                160, lambda account=account: self._open_login_dialog(account)
            )
            return
        self._welcome.show_idle()
        QTimer.singleShot(160, lambda: self._open_login_dialog(None))

    # ------------------------------------------------------------- login / connect
    def _open_login_dialog(self, account: Optional[Account]) -> None:
        if self.config.portable and self._portable_locked:
            self._on_unlock_requested()
            return
        if self._login_dialog is not None:
            self._login_dialog.raise_()
            self._login_dialog.activateWindow()
            return
        dialog = LoginDialog(self.config, self, account=account)
        self._login_dialog = dialog
        try:
            accepted = dialog.exec()
        finally:
            self._login_dialog = None
        if not accepted or dialog.account is None:
            if self._account is None and not self._portable_locked:
                self._welcome.show_idle()
            return
        new_account = dialog.account
        secret = dialog.secret
        remember = dialog.remember
        try:
            stored = self.config.upsert_account(
                new_account, secret=secret, remember=remember
            )
        except ConfigError as exc:
            QMessageBox.warning(self, "保存配置失败", str(exc))
            stored = False
        if remember and not stored:
            message = (
                "授权码未能写入便携保险库，本次会话仍可正常使用。"
                if self.config.portable
                else "授权码未能安全保存，本次会话仍可正常使用。"
            )
            self._toast.show(message, "warning", 4200)
        self._secrets[new_account.email.casefold()] = secret
        self._begin_connect(new_account, secret)

    def _begin_connect(self, account: Account, secret: str) -> None:
        if not secret:
            self._welcome.show_idle(account.email)
            return
        if self.config.portable and (
            self._portable_locked or not self.config.vault_unlocked
        ):
            self._show_locked_state()
            return
        self._gen += 1
        self._account = account
        self._secret = secret
        self._secrets[account.email.casefold()] = secret
        self._prefs = self.config.preferences
        self._page_loading = False
        self._message_op = ""
        self._current_content = None
        self._account_card.set_account(account)
        self._search.setEnabled(False)
        self._refresh_btn.setEnabled(False)
        self._compose_btn.setEnabled(False)
        if hasattr(self, "_lock_btn"):
            self._lock_btn.hide()
        self._welcome.show_connecting(account.email, "正在建立安全的 IMAP 连接…")
        self._pages.setCurrentWidget(self._welcome)
        self.setWindowTitle(f"{account.email} · {APP_NAME_ZH}")
        self.worker.connect_account(self._gen, account, secret)

    def _retry_connection(self) -> None:
        if self._account is not None and self._secret:
            self._begin_connect(self._account, self._secret)
        elif self.config.active_account is not None:
            self._open_login_dialog(self.config.active_account)
        else:
            self._open_login_dialog(None)

    def _relogin(self) -> None:
        account = self._account or self.config.active_account
        self._open_login_dialog(account)

    def _on_connected(self, event: dict) -> None:
        self._folders = [Folder.from_dict(item) for item in event.get("folders", [])]
        # Replace a provider-side "starred" folder with our cross-folder view;
        # keeping both would show two identical-looking entries.
        self._folders = [
            folder
            for folder in self._folders
            if folder.role != "flagged" and folder.name != STARRED_FOLDER_NAME
        ]
        insert_at = next(
            (
                index + 1
                for index, folder in enumerate(self._folders)
                if folder.role == "inbox"
            ),
            0,
        )
        self._folders.insert(insert_at, make_starred_folder())
        if self._account is None:
            return
        self._last_activity = time.monotonic()
        self._apply_auto_timers()
        self._account_card.set_account(self._account)
        self._pages.setCurrentWidget(self._workspace)
        self._welcome.stop_animation()
        self._portable_locked = False
        self._update_lock_button()
        self._search.setEnabled(True)
        self._refresh_btn.setEnabled(True)
        self._compose_btn.setEnabled(True)
        self._sidebar_status.setText("已连接")
        self._sidebar_dot.setStyleSheet("background: #48D39B; border-radius: 3.5px;")
        self._status_dot.setStyleSheet("background: #48D39B; border-radius: 3.5px;")
        self._connection_status.setText(
            f"已连接 · {self._account.imap.host}"
        )
        self._set_sync("同步文件夹…", True)
        self._folder_list.set_folders(self._folders)
        initial = self._pick_initial_folder()
        if initial is not None:
            self._folder_list.blockSignals(True)
            self._folder_list.select_folder(initial.name)
            self._folder_list.blockSignals(False)
            self._select_folder(initial)
        else:
            self._show_list_error("没有可打开的邮箱文件夹。")
        self._toast.show(
            f"已连接 {providers.describe_account(self._account).name}", "check", 2200
        )
        self._last_sync.setText("")
        self._page_count.setText("")

    def _pick_initial_folder(self) -> Optional[Folder]:
        for role in ("inbox", "other"):
            for folder in self._folders:
                if folder.role == role:
                    return folder
        return self._folders[0] if self._folders else None

    def _on_connect_failed(self, event: dict) -> None:
        message = event.get("message") or "连接失败，请重试。"
        kind = event.get("kind") or "generic"
        account_text = self._account.email if self._account else ""
        self._welcome.show_error(account_text, message, allow_relogin=True)
        self._pages.setCurrentWidget(self._welcome)
        self._search.setEnabled(False)
        self._refresh_btn.setEnabled(False)
        self._compose_btn.setEnabled(False)
        self._sidebar_status.setText("未连接")
        self._sidebar_dot.setStyleSheet("background: #788B9C; border-radius: 3.5px;")
        self._set_sync("", False)

    def _on_reconnected(self, event: dict) -> None:
        folders = [Folder.from_dict(item) for item in event.get("folders", [])]
        if not folders:
            return
        self._folders = folders
        selected = self._current_folder.name if self._current_folder else ""
        self._folder_list.set_folders(folders, selected_name=selected)
        self._folder_list.update_counts({})
        self._sidebar_status.setText("已连接")
        self._sidebar_dot.setStyleSheet("background: #48D39B; border-radius: 3.5px;")
        self._status_dot.setStyleSheet("background: #48D39B; border-radius: 3.5px;")
        self._connection_status.setText(
            f"已连接 · {self._account.imap.host}" if self._account else "已连接"
        )
        self._toast.show("连接已恢复", "check", 2400)
        self.worker.refresh_counts(self._gen)

    def _on_secret_updated(self, event: dict) -> None:
        """Persist an OAuth access token that the worker refreshed."""
        email = str(event.get("email") or "")
        secret = str(event.get("secret") or "")
        if not email or not secret:
            return
        self._secrets[email.casefold()] = secret
        if self._account is not None and self._account.email.casefold() == email.casefold():
            self._secret = secret
        try:
            self.config.update_secret(email, secret)
        except ConfigError as exc:
            LOG.info("could not persist refreshed OAuth token: %s", exc)

    def _disconnect_ui(self) -> None:
        self.reader.shutdown_previews()
        self._auto_refresh_timer.stop()
        self._search_op = ""
        self._search_query = ""
        self._folders = []
        self._current_folder = None
        self._page_loading = False
        self._page_timeout.stop()
        self._message_model.clear()
        self._folder_list.clear()
        self.reader.show_empty()
        self._selected_uid = 0
        self._selected_header = None
        self._current_content = None
        self._full_load_op = ""
        self._pending_forward = False
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._search.setEnabled(False)
        self._refresh_btn.setEnabled(False)
        self._compose_btn.setEnabled(False)
        self._sidebar_status.setText("未连接")
        self._sidebar_dot.setStyleSheet("background: #788B9C; border-radius: 3.5px;")
        self._connection_status.setText("未连接")
        self._status_dot.setStyleSheet("background: #B9C7D4; border-radius: 3.5px;")
        self._status_count.setText("")
        self._last_sync.setText("")
        self._set_sync("", False)
        self._pages.setCurrentWidget(self._welcome)
        self.setWindowTitle(f"{APP_NAME_ZH} · {APP_NAME}")
        self._update_lock_button()
        self._welcome.show_idle()
    # --------------------------------------------------------------- worker events
    def _on_worker_event(self, event: dict) -> None:
        try:
            kind = event.get("type")
            gen = event.get("gen")
            if kind in {
                "connected",
                "connect_failed",
                "page",
                "page_failed",
                "search_page",
                "search_failed",
                "starred_page",
                "starred_failed",
                "message",
                "message_failed",
                "flags",
                "action_ok",
                "action_failed",
                "folder_counts",
                "not_connected",
                "disconnected",
                "reconnected",
            } and gen != self._gen:
                return
            if kind == "connected":
                self._on_connected(event)
            elif kind == "connect_failed":
                self._on_connect_failed(event)
            elif kind == "folder_counts":
                self._folder_list.update_counts(event.get("counts") or {})
            elif kind == "page":
                self._on_page(event)
            elif kind == "page_failed":
                self._on_page_failed(event)
            elif kind == "search_page":
                self._on_search_page(event)
            elif kind == "search_failed":
                self._on_search_failed(event)
            elif kind == "starred_page":
                self._on_starred_page(event)
            elif kind == "starred_failed":
                self._on_starred_failed(event)
            elif kind == "message":
                self._on_message(event)
            elif kind == "message_failed":
                self._on_message_failed(event)
            elif kind == "flags":
                self._on_flags(event)
            elif kind == "action_ok":
                self._on_action_ok(event)
            elif kind == "action_failed":
                self._on_action_failed(event)
            elif kind == "send_finished":
                self._on_send_finished(event)
            elif kind == "not_connected":
                message = event.get("message", "连接已断开")
                self._toast.show(message, "warning", 4200)
                self._sidebar_status.setText("连接已断开")
                self._sidebar_dot.setStyleSheet(
                    "background: #788B9C; border-radius: 3.5px;"
                )
                self._connection_status.setText("连接已断开")
                self._status_dot.setStyleSheet(
                    "background: #A9B7C4; border-radius: 3.5px;"
                )
                self._set_sync("", False)
                if self._page_loading:
                    self._page_loading = False
                    self._page_timeout.stop()
                    self._list_loading.stop_spinner()
                    self._show_list_error(message)
            elif kind == "reconnected":
                self._on_reconnected(event)
            elif kind == "secret_updated":
                self._on_secret_updated(event)
            elif kind == "disconnected":
                LOG.debug("worker disconnected")
        except Exception:
            LOG.exception("could not handle worker event %s", event.get("type"))

    def _set_sync(self, text: str, active: bool) -> None:
        self._sync_text.setText(text)
        if active:
            self._sync_spinner.start()
        else:
            self._sync_spinner.stop()

    # -------------------------------------------------------------------- folders
    def _on_folder_selected(self, folder: Folder) -> None:
        if self._account is None:
            return
        if self._current_folder is not None and self._current_folder.name == folder.name:
            self._refresh_current_folder()
            return
        self._select_folder(folder)

    def _select_folder(self, folder: Folder, keep_selection: bool = False) -> None:
        if self._account is None:
            return
        if folder.name == STARRED_FOLDER_NAME:
            self._select_starred(folder)
            return
        # A manual refresh should keep the open message, the scroll position and
        # the active filter; switching folders starts from a clean slate.
        same_folder = (
            keep_selection
            and self._current_folder is not None
            and self._current_folder.name == folder.name
        )
        previous_uid = self._selected_uid if same_folder else 0
        previous_header = self._selected_header if same_folder else None
        previous_search = self._search.text() if same_folder else ""
        if not same_folder:
            self._search_op = ""
            self._search_query = ""
        self._current_folder = folder
        self._folder_session = uuid4().hex
        self._page_uidvalidity = 0
        self._page_loading = True
        self._more_pending = False
        self._loaded_count = 0
        self._total = 0
        self._has_more = False
        self._selected_uid = previous_uid
        self._selected_header = previous_header
        self._current_content = None
        self._message_op = ""
        self._full_load_op = ""
        self._pending_forward = False
        self._auto_read_restore = None
        self._page_count.setText("正在同步…")
        self._page_title.setText(folder.display_name)
        self._list_footer.hide()
        self._message_model.set_messages([])
        self._message_model.set_filter("")
        self._message_model.set_show_folder(False)
        self._message_view.setCurrentIndex(QModelIndex())
        self.reader.show_empty()
        self._search.blockSignals(True)
        self._search.clear()
        if previous_search:
            self._search.setText(previous_search)
        self._search.blockSignals(False)
        self._search_timer_stop()
        self._set_sync("正在同步邮件…", True)
        self._empty_action = None

        cached, total, uidvalidity = [], 0, 0
        try:
            cached, total, uidvalidity = self.store.get_cached_page(
                self._account.email, folder.name, self._page_size(), 0
            )
        except Exception:
            LOG.debug("could not read cached page", exc_info=True)
        if cached:
            for header in cached:
                header.folder = folder.name
            self._message_model.set_messages(cached)
            self._message_model.set_show_folder(False)
            self._page_uidvalidity = uidvalidity
            self._total = total
            self._page_count.setText("显示缓存 · 正在同步")
            self._list_loading.stop_spinner()
            self._list_stack.setCurrentIndex(0)
        else:
            self._list_loading.configure(
                title="正在同步邮件…",
                text=f"正在通过 IMAP 读取「{folder.display_name}」",
                spinner=True,
            )
            self._list_stack.setCurrentIndex(1)

        self._page_timeout.start()
        self.worker.open_folder(
            self._gen,
            self._folder_session,
            folder.name,
            self._page_size(),
        )

    def _select_starred(self, folder: Folder) -> None:
        self._search_op = ""
        self._search_query = ""
        self._current_folder = folder
        self._folder_session = uuid4().hex
        self._page_uidvalidity = 0
        self._page_loading = True
        self._more_pending = False
        self._loaded_count = 0
        self._total = 0
        self._has_more = False
        self._selected_uid = 0
        self._selected_header = None
        self._current_content = None
        self._message_op = ""
        self._message_folder = ""
        self._full_load_op = ""
        self._pending_forward = False
        self._auto_read_restore = None
        self._empty_action = None
        self._page_count.setText("正在整理星标邮件…")
        self._page_title.setText(folder.display_name)
        self._list_footer.hide()
        self._message_model.set_messages([])
        self._message_model.set_filter("")
        self._message_model.set_show_folder(True)
        self._message_view.setCurrentIndex(QModelIndex())
        self.reader.show_empty()
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._search_timer_stop()
        self._list_loading.configure(
            title="正在整理星标邮件…",
            text="正在检查各个文件夹中的星标邮件，文件夹较多时可能需要几秒。",
            icon_name="",
            spinner=True,
        )
        self._list_stack.setCurrentIndex(1)
        self._set_sync("正在整理星标邮件…", True)
        self._page_timeout.start(90000)
        self.worker.open_starred(self._gen, self._folder_session, MAX_SEARCH_RESULTS)

    def _on_starred_page(self, event: dict) -> None:
        if event.get("op") != self._folder_session:
            return
        if self._current_folder is None or self._current_folder.name != STARRED_FOLDER_NAME:
            return
        self._page_loading = False
        self._page_timeout.stop()
        self._set_sync("", False)
        self._list_loading.stop_spinner()
        self._page_uidvalidity = 0
        headers = [MessageHeader.from_dict(item) for item in event.get("messages", [])]
        self._total = int(event.get("total", len(headers)) or 0)
        self._loaded_count = len(headers)
        self._has_more = False
        self._message_model.set_messages(headers)
        self._message_model.set_show_folder(True)
        self._message_model.set_filter("")
        self._folder_list.update_counts(
            {STARRED_FOLDER_NAME: sum(1 for header in headers if header.is_unread)}
        )
        self._update_folder_heading()
        self._update_footer()
        if headers:
            self._list_stack.setCurrentIndex(0)
        else:
            self._show_list_empty(
                title="还没有星标邮件",
                text="在任意邮件上点击星标，它就会出现在这里。",
            )

    def _on_starred_failed(self, event: dict) -> None:
        if event.get("op") != self._folder_session:
            return
        self._page_loading = False
        self._page_timeout.stop()
        self._set_sync("", False)
        self._list_loading.stop_spinner()
        self._empty_action = (
            (lambda: self._select_folder(self._current_folder))
            if self._current_folder is not None
            else None
        )
        self._show_list_error(event.get("message") or "读取星标邮件失败。")

    def _on_page(self, event: dict) -> None:
        if event.get("op") != self._folder_session:
            return
        if self._current_folder is None or event.get("folder") != self._current_folder.name:
            return
        previous_uid = self._selected_uid
        self._page_loading = False
        self._page_timeout.stop()
        self._list_loading.stop_spinner()
        self._page_uidvalidity = int(event.get("uidvalidity") or 0)
        self._total = int(event.get("total") or 0)
        headers = [MessageHeader.from_dict(item) for item in event.get("messages", [])]
        offset = int(event.get("offset") or 0)
        if offset > 0:
            self._more_pending = False
            self._message_model.append_messages(headers)
            self._loaded_count += len(headers)
            self._total = int(event.get("total") or self._total)
            self._has_more = bool(event.get("has_more"))
            self._update_footer()
            self._set_sync("", False)
            self._status_count.setText(
                f"共 {self._total} 封 · 已加载 {self._loaded_count} 封"
                if self._total
                else ""
            )
            if self._search.text().strip():
                self._apply_filter()
            return
        self._message_model.set_messages(headers)
        self._loaded_count = len(headers)
        self._has_more = bool(event.get("has_more"))
        restored = False
        if previous_uid:
            header = self._message_model.header_for_uid(previous_uid)
            if header is not None:
                self._selected_uid = previous_uid
                self._selected_header = header
                row = self._message_model.row_for_uid(previous_uid)
                selection = self._message_view.selectionModel()
                if row >= 0 and selection is not None:
                    selection.blockSignals(True)
                    self._message_view.setCurrentIndex(self._message_model.index(row, 0))
                    selection.blockSignals(False)
                    self._message_view.scrollTo(self._message_model.index(row, 0))
                    restored = True
        if not restored:
            self._selected_uid = 0
            self._selected_header = None
            self._current_content = None
            self.reader.show_empty()
        self._update_folder_heading()
        self._update_footer()
        self._set_sync("", False)
        self._last_sync.setText(f"上次同步 {_now_text()}")
        self._status_count.setText(
            f"共 {self._total} 封 · 已加载 {self._loaded_count} 封"
            if self._total
            else ""
        )
        if not restored:
            self._message_view.reset_scroll()
        self._apply_filter()
        if not headers:
            self._show_list_empty(
                title=f"「{self._current_folder.display_name}」是空的",
                text="这里还没有邮件。" if self._current_folder.role != "inbox" else "收件箱里暂时没有邮件。",
            )
        else:
            # ``_apply_filter`` already selected the list, empty or "no match"
            # page; do not override it here.
            self._search.setEnabled(True)
        if restored and self._selected_uid:
            header = self._message_model.header_for_uid(self._selected_uid)
            if header is not None and self._message_model.row_for_uid(self._selected_uid) >= 0:
                # Re-open the message that was being read before the refresh.
                self._open_message(header)
            else:
                self._selected_uid = 0
                self._selected_header = None
                self.reader.show_empty()

    def _on_page_failed(self, event: dict) -> None:
        if event.get("op") != self._folder_session:
            return
        was_initial_load = self._page_loading
        self._page_loading = False
        self._more_pending = False
        self._page_timeout.stop()
        self._list_loading.stop_spinner()
        self._set_sync("", False)
        message = event.get("message") or "同步失败。"
        self._toast.show(message, "warning", 4800)
        if was_initial_load:
            if self._message_model.total_count:
                self._list_stack.setCurrentIndex(0)
                self._page_count.setText("缓存内容 · 同步失败")
                self._list_footer.hide()
            else:
                self._show_list_error(message)
        else:
            self._update_footer()
            self._list_stack.setCurrentIndex(0)

    def _on_page_timeout(self) -> None:
        if not self._page_loading:
            return
        self._page_loading = False
        self._list_loading.stop_spinner()
        self._set_sync("", False)
        if self._message_model.total_count:
            self._toast.show("同步超时，仍显示本地缓存。", "warning", 4000)
        else:
            self._show_list_error("同步超时。请检查网络连接后重试。")

    def _refresh_current_folder(self) -> None:
        if self._current_folder is None or self._account is None:
            return
        if self._search_query:
            if not self._search_op:
                self._start_server_search(self._search_query)
            return
        if self._page_loading:
            self._toast.show("正在同步，请稍候…", "clock", 1800)
            return
        self._select_folder(self._current_folder, keep_selection=True)

    def _update_folder_heading(self) -> None:
        if self._current_folder is None:
            return
        self._page_title.setText(self._current_folder.display_name)
        if self._current_folder.name == STARRED_FOLDER_NAME:
            if self._search.text().strip():
                self._page_count.setText(
                    f"筛选到 {self._message_model.visible_count} 封"
                )
            else:
                self._page_count.setText(
                    f"共 {self._total} 封星标" if self._total else "暂无星标邮件"
                )
        elif self._search_query:
            self._page_count.setText(f"搜索到 {self._total} 封")
        elif self._search.text().strip():
            self._page_count.setText(
                f"筛选到 {self._message_model.visible_count} 封"
            )
        elif self._total:
            self._page_count.setText(f"共 {self._total} 封")
        else:
            self._page_count.setText("暂无邮件")

    def _update_footer(self) -> None:
        if self._current_folder is None:
            self._list_footer.hide()
            return
        if self._more_pending:
            self._load_more_btn.setText("正在加载…")
            self._load_more_btn.setEnabled(False)
        else:
            self._load_more_btn.setText("加载更多")
            self._load_more_btn.setEnabled(True)
        if self._search_query or self._search.text().strip():
            self._list_footer.hide()
            return
        if self._current_folder.name == STARRED_FOLDER_NAME:
            self._list_footer.hide()
            return
        if self._has_more:
            self._list_footer_label.setText(
                f"已加载 {self._loaded_count} / {self._total} 封"
            )
            self._list_footer.show()
        else:
            self._list_footer.hide()

    def _load_more(self) -> None:
        if (
            self._account is None
            or self._current_folder is None
            or not self._has_more
            or self._more_pending
            or self._page_loading
            or self._search_query
            or self._search.text().strip()
        ):
            return
        self._more_pending = True
        self._update_footer()
        self._set_sync("正在加载更多邮件…", True)
        self.worker.load_more(
            self._gen,
            self._folder_session,
            self._current_folder.name,
            self._loaded_count,
            self._page_size(),
            self._page_uidvalidity,
        )

    def _page_size(self) -> int:
        try:
            return int(self._prefs.get("page_size", 30))
        except (TypeError, ValueError):
            return 30

    # --------------------------------------------------------- refresh & locking
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() in {
            QEvent.Type.MouseButtonPress,
            QEvent.Type.KeyPress,
            QEvent.Type.Wheel,
        }:
            self._last_activity = time.monotonic()
        return super().eventFilter(obj, event)

    def _apply_auto_timers(self) -> None:
        try:
            minutes = int(self._prefs.get("auto_refresh_minutes", 2) or 0)
        except (TypeError, ValueError):
            minutes = 0
        if minutes > 0:
            self._auto_refresh_timer.setInterval(minutes * 60 * 1000)
            self._auto_refresh_timer.start()
        else:
            self._auto_refresh_timer.stop()
        if not self._auto_lock_timer.isActive():
            self._auto_lock_timer.start()

    def _auto_refresh_tick(self) -> None:
        if (
            self._account is None
            or self._current_folder is None
            or self._portable_locked
            or self._login_dialog is not None
            or self._portable_dialog is not None
        ):
            return
        if self._page_loading or self._message_op:
            return
        try:
            self.worker.refresh_counts(self._gen)
        except Exception:
            LOG.debug("could not request automatic counts", exc_info=True)
        if self._search_query:
            if not self._search_op:
                self._start_server_search(self._search_query)
        elif not self._page_loading:
            self._select_folder(self._current_folder, keep_selection=True)

    def _auto_lock_tick(self) -> None:
        if (
            not self.config.portable
            or self._portable_locked
            or self._account is None
            or not self.config.vault_unlocked
        ):
            return
        if (
            self._login_dialog is not None
            or self._portable_dialog is not None
            or self._composers
        ):
            # Do not interrupt a dialog or an unsent composer; retry later.
            self._last_activity = time.monotonic()
            return
        try:
            minutes = int(self._prefs.get("auto_lock_minutes", 10) or 0)
        except (TypeError, ValueError):
            minutes = 0
        if minutes > 0 and time.monotonic() - self._last_activity >= minutes * 60:
            self._lock_client()

    # --------------------------------------------------------------------- search
    def _on_search_changed(self, _text: str) -> None:
        if not hasattr(self, "_search_timer"):
            self._search_timer = QTimer(self)
            self._search_timer.setSingleShot(True)
            self._search_timer.setInterval(350)
            self._search_timer.timeout.connect(self._run_search_from_box)
        self._search_timer.start()

    def _search_timer_stop(self) -> None:
        if hasattr(self, "_search_timer"):
            self._search_timer.stop()

    def _run_search_from_box(self) -> None:
        needle = self._search.text().strip()
        if not needle:
            if self._search_query:
                self._cancel_server_search()
            else:
                self._apply_local_filter("")
            return
        if self._account is None or self._current_folder is None:
            # Offline/no connection: keep the old instant filter over cached rows.
            self._apply_local_filter(needle)
            return
        if self._current_folder.name == STARRED_FOLDER_NAME:
            # Starred is a client-side aggregate; filter what has been loaded.
            self._apply_local_filter(needle)
            return
        self._start_server_search(needle)

    def _start_server_search(self, needle: str) -> None:
        folder = self._current_folder
        if folder is None or self._account is None:
            return
        if folder.name == STARRED_FOLDER_NAME:
            self._apply_local_filter(needle)
            return
        # Supersede an in-flight folder page so it cannot overwrite the results.
        self._folder_session = uuid4().hex
        self._page_loading = False
        self._page_timeout.stop()
        self._search_op = uuid4().hex
        self._search_query = needle
        self._message_model.set_filter("")
        self._list_loading.configure(
            title="正在搜索…",
            text=f"在「{folder.display_name}」的全部邮件中查找“{needle}”",
            icon_name="",
            spinner=True,
        )
        self._list_stack.setCurrentIndex(1)
        self._set_sync("正在服务器中搜索…", True)
        self.worker.search_folder(
            self._gen,
            self._search_op,
            folder.name,
            needle,
            MAX_SEARCH_RESULTS,
        )

    def _on_search_page(self, event: dict) -> None:
        if event.get("op") != self._search_op:
            return
        folder = self._current_folder
        if (
            folder is None
            or event.get("folder") != folder.name
            or event.get("query") != self._search_query
        ):
            return
        self._search_op = ""
        self._page_loading = False
        self._page_timeout.stop()
        self._set_sync("", False)
        self._list_loading.stop_spinner()
        headers = [MessageHeader.from_dict(item) for item in event.get("messages", [])]
        self._page_uidvalidity = int(event.get("uidvalidity", 0) or 0)
        self._total = int(event.get("total", len(headers)) or 0)
        self._loaded_count = len(headers)
        self._has_more = False
        self._selected_uid = 0
        self._selected_header = None
        self._current_content = None
        self._message_model.set_messages(headers)
        self._message_model.set_filter("")
        self._message_model.set_show_folder(False)
        self._message_view.setCurrentIndex(QModelIndex())
        self.reader.show_empty()
        self._update_folder_heading()
        self._update_footer()
        if headers:
            self._list_stack.setCurrentIndex(0)
        else:
            self._show_list_empty(
                title="没有找到匹配的邮件",
                text=f"已在「{folder.display_name}」的全部邮件中搜索“{self._search_query}”。",
                action_text="清除搜索",
                action=self._clear_search,
            )
        self._search.setEnabled(True)

    def _on_search_failed(self, event: dict) -> None:
        if event.get("op") != self._search_op:
            return
        self._search_op = ""
        self._page_loading = False
        self._set_sync("", False)
        self._list_loading.stop_spinner()
        message = event.get("message") or "搜索失败，请稍后重试。"
        self._show_list_empty(
            title="搜索失败",
            text=message,
            action_text="重试",
            action=self._retry_search,
        )
        self._search.setEnabled(True)

    def _retry_search(self) -> None:
        needle = self._search.text().strip()
        if needle and self._account is not None and self._current_folder is not None:
            self._start_server_search(needle)
        else:
            self._apply_local_filter(needle)

    def _cancel_server_search(self) -> None:
        self._search_op = ""
        self._search_query = ""
        self._message_model.set_filter("")
        if self._account is not None and self._current_folder is not None:
            self._refresh_current_folder()
        else:
            self._apply_local_filter("")

    def _apply_filter(self) -> None:
        if self._search_query:
            self._update_folder_heading()
            self._update_footer()
            return
        self._apply_local_filter(self._search.text().strip())

    def _apply_local_filter(self, needle: str) -> None:
        self._message_model.set_filter(needle)
        self._update_folder_heading()
        self._update_footer()
        if not needle:
            if self._message_model.total_count:
                self._list_loading.stop_spinner()
                self._list_stack.setCurrentIndex(0)
            elif self._page_loading:
                self._list_stack.setCurrentIndex(1)
            else:
                self._show_list_empty(
                    title="这里还没有邮件",
                    text="尝试刷新，或在网页邮箱中检查文件夹。",
                )
            return
        if self._message_model.visible_count:
            self._list_loading.stop_spinner()
            self._list_stack.setCurrentIndex(0)
        else:
            self._show_list_empty(
                title="没有匹配的邮件",
                text=(
                    "星标邮件中没有匹配项。"
                    if self._current_folder is not None
                    and self._current_folder.name == STARRED_FOLDER_NAME
                    else "当前没有可搜索的服务器连接，只在已加载的邮件中筛选。"
                ),
                action_text="清除筛选",
                action=self._clear_search,
            )

    def _clear_search(self) -> None:
        self._search.clear()

    def _show_list_empty(
        self,
        title: str,
        text: str,
        action_text: str = "",
        action: Optional[Callable[[], None]] = None,
    ) -> None:
        self._list_loading.stop_spinner()
        self._list_empty.configure(
            title=title,
            text=text,
            icon_name=(
                "search"
                if self._search.text().strip()
                else (
                    "star"
                    if self._current_folder is not None
                    and self._current_folder.name == STARRED_FOLDER_NAME
                    else "inbox"
                )
            ),
            button_text=action_text,
        )
        self._empty_action = action
        # Index 2 is the empty-state page; 1 is the loading spinner.
        self._list_stack.setCurrentIndex(2)

    def _show_list_error(self, message: str) -> None:
        self._list_loading.stop_spinner()
        self._list_empty.stop_spinner()
        self._list_error.configure(
            title="邮件同步失败",
            text=message,
            icon_name="warning",
            button_text="重试",
            color=C.WARNING,
        )
        self._list_stack.setCurrentIndex(3)

    def _on_empty_action(self) -> None:
        if self._empty_action is not None:
            self._empty_action()
            return
        self._refresh_current_folder()

    def _retry_page(self) -> None:
        self._refresh_current_folder()

    def _focus_search(self) -> None:
        self._search.setEnabled(True)
        self._search.setFocus()
        self._search.selectAll()

    # -------------------------------------------------------------------- messages
    def _open_message(self, header: MessageHeader) -> None:
        if self._account is None or self._current_folder is None:
            return
        if header.uid == self._selected_uid and self._message_op:
            return
        self._selected_uid = header.uid
        self._selected_header = header
        folder = header.folder or self._current_folder.name
        self._message_folder = folder
        self._message_op = uuid4().hex
        self._full_load_op = ""
        self._pending_forward = False
        self._current_content = None
        mark_read = bool(self._prefs.get("mark_read_on_open", True)) and header.is_unread
        if mark_read:
            self._auto_read_restore = (header.uid, set(header.flags))
            flags = set(header.flags)
            flags.add("\\SEEN")
            header.flags = normalise_flags(flags)
            self._message_model.update_flags(header.uid, header.flags, folder)
            if folder != STARRED_FOLDER_NAME:
                self._folder_list.adjust_unread(folder, -1)
            if self._current_folder.name == STARRED_FOLDER_NAME:
                self._folder_list.adjust_unread(STARRED_FOLDER_NAME, -1)
        else:
            self._auto_read_restore = None
        self.reader.show_loading(header.subject, header.sender_name)
        self._set_sync("正在读取邮件正文…", True)
        self.worker.load_message(
            self._gen,
            self._message_op,
            folder,
            header.uid,
            header.flags,
            self._page_uidvalidity,
            mark_read,
            bool(self._prefs.get("cache_bodies", True)),
            size=header.size,
        )

    def _on_message(self, event: dict) -> None:
        if event.get("op") != self._message_op:
            return
        if self._current_folder is None or event.get("folder") != (
            self._message_folder or self._current_folder.name
        ):
            return
        uid = int(event.get("uid") or 0)
        if uid != self._selected_uid:
            return
        folder = event.get("folder", "")
        self._message_op = ""
        self._full_load_op = ""
        self._set_sync("", False)
        self._auto_read_restore = None
        content: ParsedMessage = event.get("content")
        flags = normalise_flags(event.get("flags") or ())
        was_partial = bool(self._current_content and self._current_content.partial)
        self._current_content = content
        self._message_model.update_flags(uid, flags, folder)
        self._message_model.update_preview(
            uid, content.snippet, content.has_attachments, folder
        )
        header = self._message_model.header_for_uid(uid, folder)
        if header is not None:
            header.snippet = content.snippet
            header.has_attachments = content.has_attachments
            self._selected_header = header
        self._status_count.setText(
            f"共 {self._total} 封 · 已加载 {self._loaded_count} 封"
            if self._total
            else ""
        )
        self.reader.show_message(
            content,
            flags,
            block_remote_images=bool(
                self._prefs.get("block_remote_images", True)
            ),
        )
        warning = event.get("warning") or ""
        if warning:
            self._toast.show(warning, "warning", 5200)
        self._last_sync.setText(f"上次同步 {_now_text()}")
        if event.get("full") and self._pending_forward:
            self._pending_forward = False
            self._show_forward(content)
        elif event.get("full") and was_partial:
            self._toast.show("完整邮件已加载", "check", 2200)

    def _on_message_failed(self, event: dict) -> None:
        if event.get("op") != self._message_op:
            return
        uid = int(event.get("uid") or 0)
        folder = str(event.get("folder") or self._message_folder or "")
        restore = self._auto_read_restore
        self._auto_read_restore = None
        self._message_op = ""
        self._full_load_op = ""
        self._pending_forward = False
        self._set_sync("", False)
        if restore is not None and restore[0] == uid:
            header = self._message_model.header_for_uid(uid, folder)
            if header is not None:
                header.flags = normalise_flags(restore[1])
                self._message_model.update_flags(uid, header.flags, folder)
                if folder != STARRED_FOLDER_NAME:
                    self._folder_list.adjust_unread(folder, 1)
        message = event.get("message") or "无法打开邮件。"
        if self._current_content is None:
            self.reader.show_error(message)
        self._toast.show(message, "warning", 4200)

    def _retry_message(self) -> None:
        if self._selected_header is not None:
            header = self._selected_header
            self._message_op = ""
            self._open_message(header)

    def _toggle_star(self) -> None:
        header = self._header_for_uid(self._selected_uid)
        if header is not None:
            self._toggle_star_for(header)

    def _toggle_star_for(self, header: MessageHeader) -> None:
        if self._account is None or self._current_folder is None:
            return
        folder = header.folder or self._current_folder.name
        enabled = not header.is_flagged
        previous = set(header.flags)
        flags = set(header.flags)
        if enabled:
            flags.add("\\FLAGGED")
        else:
            flags.discard("\\FLAGGED")
        header.flags = normalise_flags(flags)
        self._message_model.update_flags(header.uid, header.flags, folder)
        if header.uid == self._selected_uid:
            self.reader.update_flags(header.flags)
        self._pending_flags[(folder, header.uid, "\\FLAGGED")] = previous
        self.worker.set_flag(
            self._gen,
            folder,
            header.uid,
            "\\Flagged",
            enabled,
            self._page_uidvalidity,
        )

    def _set_read_state(self, read: bool) -> None:
        header = self._header_for_uid(self._selected_uid)
        if header is None:
            return
        # ``is_unread`` is the negation of the current read state, so equal
        # values mean the requested state differs from the current one.
        if header.is_unread != read:
            return
        self._apply_read_state(header, read)

    def _toggle_read_for(self, header: MessageHeader) -> None:
        self._apply_read_state(header, header.is_unread)

    def _apply_read_state(self, header: MessageHeader, read: bool) -> None:
        if self._account is None or self._current_folder is None:
            return
        folder = header.folder or self._current_folder.name
        was_unread = header.is_unread
        previous = set(header.flags)
        flags = set(header.flags)
        if read:
            flags.add("\\SEEN")
        else:
            flags.discard("\\SEEN")
        header.flags = normalise_flags(flags)
        self._message_model.update_flags(header.uid, header.flags, folder)
        if header.uid == self._selected_uid:
            self.reader.update_flags(header.flags)
        # Adjust the folder badge only when the effective state changed.
        if folder != STARRED_FOLDER_NAME:
            if was_unread and read:
                self._folder_list.adjust_unread(folder, -1)
            elif not was_unread and not read:
                self._folder_list.adjust_unread(folder, 1)
        if self._current_folder.name == STARRED_FOLDER_NAME:
            if was_unread and read:
                self._folder_list.adjust_unread(STARRED_FOLDER_NAME, -1)
            elif not was_unread and not read:
                self._folder_list.adjust_unread(STARRED_FOLDER_NAME, 1)
        self._pending_flags[(folder, header.uid, "\\SEEN")] = previous
        self.worker.set_flag(
            self._gen,
            folder,
            header.uid,
            "\\Seen",
            read,
            self._page_uidvalidity,
        )

    def _header_for_uid(self, uid: int) -> Optional[MessageHeader]:
        if not uid:
            return None
        if self._selected_header is not None and self._selected_header.uid == uid:
            return self._selected_header
        return self._message_model.header_for_uid(uid)

    def _on_flags(self, event: dict) -> None:
        if self._account is None or self._current_folder is None:
            return
        folder = str(event.get("folder") or "")
        uid = int(event.get("uid") or 0)
        header = self._message_model.header_for_uid(uid, folder)
        if header is None and uid == self._selected_uid:
            header = self._selected_header
        if header is None:
            return
        flags = set(header.flags)
        flag = str(event.get("flag") or "")
        normalized = normalise_flags([flag])
        wanted = next(iter(normalized), "")
        if wanted:
            if event.get("enabled"):
                flags.add(wanted)
            else:
                flags.discard(wanted)
        # If the worker returns a complete set, merge the requested mutation but
        # do not drop labels we already know about.
        for item in event.get("flags") or []:
            flags.add(str(item))
        header.flags = normalise_flags(flags)
        self._message_model.update_flags(uid, header.flags, folder)
        if uid == self._selected_uid:
            self.reader.update_flags(header.flags)
        self._pending_flags.pop((folder, uid, wanted), None)
        if (
            self._current_folder.name == STARRED_FOLDER_NAME
            and wanted == "\\FLAGGED"
            and not event.get("enabled")
        ):
            self._message_model.remove_uid(uid, folder)
            self._total = max(0, self._total - 1)
            self._loaded_count = max(0, self._loaded_count - 1)
            self._update_folder_heading()
            self._update_footer()
            if uid == self._selected_uid:
                self._selected_uid = 0
                self._selected_header = None
                self._current_content = None
                self._message_op = ""
                self._message_view.setCurrentIndex(QModelIndex())
                self.reader.show_empty()

    def _on_action_failed(self, event: dict) -> None:
        action = event.get("action")
        message = event.get("message") or "操作失败。"
        self._set_sync("", False)
        if action == "flag":
            key = (
                event.get("folder", ""),
                int(event.get("uid") or 0),
                normalise_flags([event.get("flag") or ""]),
            )
            wanted = next(iter(key[2]), "")
            pending_key = (key[0], key[1], wanted)
            previous = self._pending_flags.pop(pending_key, None)
            if previous is not None:
                header = self._message_model.header_for_uid(key[1], key[0])
                if header is not None:
                    old_flags = set(header.flags)
                    header.flags = normalise_flags(previous)
                    self._message_model.update_flags(header.uid, header.flags, key[0])
                    if header.uid == self._selected_uid:
                        self.reader.update_flags(header.flags)
                    if wanted == "\\SEEN" and key[0] != STARRED_FOLDER_NAME:
                        if "\\SEEN" in old_flags and "\\SEEN" not in header.flags:
                            self._folder_list.adjust_unread(key[0], 1)
                        elif "\\SEEN" not in old_flags and "\\SEEN" in header.flags:
                            self._folder_list.adjust_unread(key[0], -1)
        self._toast.show(message, "warning", 5200)

    # ----------------------------------------------------------------------- delete
    def _delete_selected_shortcut(self) -> None:
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit,)):
            return
        self._delete_current()

    def _delete_current(self) -> None:
        header = self._header_for_uid(self._selected_uid)
        if header is not None:
            self._delete_header(header)

    def _delete_header(self, header: MessageHeader) -> None:
        if self._account is None or self._current_folder is None:
            return
        folder = header.folder or self._current_folder.name
        real_folder = next(
            (item for item in self._folders if item.name == folder), None
        )
        permanent = bool(real_folder and real_folder.role == "trash")
        if bool(self._prefs.get("confirm_delete", True)):
            if permanent:
                title = "永久删除邮件"
                text = "这封邮件将被永久删除，无法恢复。确定继续吗？"
            else:
                title = "删除邮件"
                text = "这封邮件将被移动到“已删除”文件夹。"
            answer = QMessageBox.question(
                self,
                title,
                text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._set_sync("正在删除邮件…", True)
        self.worker.delete_message(
            self._gen,
            folder,
            header.uid,
            self._page_uidvalidity,
        )

    def _on_action_ok(self, event: dict) -> None:
        action = event.get("action")
        if action not in {"moved_to_trash", "deleted_permanently"}:
            return
        if self._current_folder is None:
            return
        folder = str(event.get("folder") or "")
        uid = int(event.get("uid") or 0)
        header = self._message_model.header_for_uid(uid, folder)
        was_unread = header.is_unread if header else False
        row = self._message_model.row_for_uid(uid, folder)
        self._message_model.remove_uid(uid, folder)
        self._total = max(0, self._total - 1)
        self._loaded_count = max(0, self._loaded_count - 1)
        self._has_more = self._loaded_count < self._total
        if was_unread and folder != STARRED_FOLDER_NAME:
            self._folder_list.adjust_unread(folder, -1)
        if was_unread and self._current_folder.name == STARRED_FOLDER_NAME:
            self._folder_list.adjust_unread(STARRED_FOLDER_NAME, -1)
        if uid == self._selected_uid:
            self._selected_uid = 0
            self._selected_header = None
            self._current_content = None
            self._message_op = ""
            self._message_view.setCurrentIndex(QModelIndex())
            self.reader.show_empty()
        self._update_folder_heading()
        self._update_footer()
        self._status_count.setText(
            f"共 {self._total} 封 · 已加载 {self._loaded_count} 封"
            if self._total
            else ""
        )
        self._set_sync("", False)
        self._toast.show("邮件已删除", "trash", 2400)
        if self._message_model.visible_count == 0:
            self._apply_filter()
        else:
            self._list_stack.setCurrentIndex(0)

    # --------------------------------------------------------------------- compose
    def _compose_new(self, to: str = "") -> None:
        if self._account is None:
            self._open_login_dialog(self.config.active_account)
            return
        composer = ComposeWindow(self._account, self, mode="new")
        if to:
            composer._to_edit.setText(to)
        self._register_composer(composer)

    def _compose_to(self, address: str) -> None:
        self._compose_new(address)

    def _reply(self, reply_all: bool = False) -> None:
        content = self._current_content
        if content is None or self._account is None:
            return
        composer = ComposeWindow(
            self._account,
            self,
            original=content,
            mode="reply",
            reply_all=reply_all,
        )
        self._register_composer(composer)

    def _forward(self) -> None:
        content = self._current_content
        if content is None or self._account is None:
            return
        if content.partial:
            # Attachments were not downloaded with the body preview; fetch the
            # complete message first so the forwarded mail carries them.
            self._pending_forward = True
            if self._load_full_current():
                self._toast.show(
                    "正在下载完整邮件，完成后会自动打开转发窗口…",
                    "clock",
                    3600,
                )
            else:
                self._pending_forward = False
                self._toast.show("暂时无法下载完整邮件，请稍后重试。", "warning", 3600)
            return
        self._show_forward(content)

    def _show_forward(self, content: ParsedMessage) -> None:
        if self._account is None:
            return
        composer = ComposeWindow(
            self._account, self, original=content, mode="forward"
        )
        self._register_composer(composer)

    def _load_full_current(self) -> bool:
        content = self._current_content
        if content is None or not content.partial:
            return False
        if self._full_load_op:
            return False
        if (
            self._account is None
            or self._current_folder is None
            or self._selected_header is None
        ):
            return False
        op = uuid4().hex
        self._full_load_op = op
        self._message_op = op
        folder = self._selected_header.folder or self._current_folder.name
        self._message_folder = folder
        self._set_sync("正在下载完整邮件…", True)
        self.worker.load_full_message(
            self._gen,
            op,
            folder,
            content.uid,
            self._selected_header.flags,
            self._page_uidvalidity,
            use_cache=bool(self._prefs.get("cache_bodies", True)),
        )
        return True

    def _register_composer(self, composer: ComposeWindow) -> None:
        self._composers.add(composer)
        composer.closed.connect(lambda c=composer: self._on_composer_closed(c))
        composer.sendRequested.connect(
            lambda op, request, c=composer: self._send_from_composer(c, op, request)
        )
        composer.sentSuccessfully.connect(
            lambda saved, note, c=composer: self._on_composer_sent(c, saved, note)
        )
        composer.show()
        composer.raise_()
        composer.activateWindow()

    def _on_composer_closed(self, composer: ComposeWindow) -> None:
        self._composers.discard(composer)
        for op, tracked in list(self._composer_ops.items()):
            if tracked is composer:
                self._composer_ops.pop(op, None)
        composer.deleteLater()

    def _send_from_composer(
        self, composer: ComposeWindow, op: str, request
    ) -> None:
        if not _qt_is_valid(composer):
            return
        account = composer.account
        secret = (
            self._secret
            if self._account is not None
            and self._account.email.casefold() == account.email.casefold()
            else self._secrets.get(account.email.casefold())
            or self.config.get_secret(account.email)
        )
        if not secret:
            composer.send_immediate_rejection(
                "当前账户的授权码不可用，请重新登录该账户后再发送。"
            )
            return
        self._composer_ops[op] = composer
        self.worker.send_mail(op, account, secret, request, save_copy=True)

    def _on_send_finished(self, event: dict) -> None:
        op = event.get("op", "")
        composer = self._composer_ops.pop(op, None)
        if composer is None or not _qt_is_valid(composer):
            return
        composer.on_send_result(
            op,
            bool(event.get("ok")),
            event.get("error", ""),
            bool(event.get("copy_saved")),
            event.get("copy_note", ""),
        )

    def _on_composer_sent(
        self, composer: ComposeWindow, copy_saved: bool, copy_note: str
    ) -> None:
        if copy_saved:
            self._toast.show("邮件已发送，并保存到“已发送”", "send", 3200)
        elif copy_note:
            self._toast.show(
                f"邮件已发送，但未保存到“已发送”：{copy_note}", "warning", 5200
            )
        else:
            self._toast.show("邮件已发送", "send", 3000)

    # -------------------------------------------------------------------- settings
    def _open_settings(self) -> None:
        if self._account is None:
            return
        dialog = SettingsDialog(
            self.config, self._account, self.store, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.remove_requested:
            self._remove_account(self._account)
            return
        updated = dialog.result_account
        if updated is None:
            return
        old = self._account
        old_servers = (old.username, old.imap, old.smtp)
        connection_changed = dialog.connection_changed
        try:
            self.config.upsert_account(updated)
            self.config.set_preferences(dialog.result_preferences)
        except ConfigError as exc:
            QMessageBox.warning(self, "保存设置失败", str(exc))
            return
        self._account = updated
        self._prefs = self.config.preferences
        self._last_activity = time.monotonic()
        self._apply_auto_timers()
        self._account_card.set_account(updated)
        if not connection_changed:
            self._toast.show("设置已保存", "check", 2200)
            self.setWindowTitle(f"{updated.email} · {APP_NAME_ZH}")
            return
        secret = self._secrets.get(updated.email.casefold()) or self.config.get_secret(
            updated.email
        )
        if not secret:
            self._open_login_dialog(updated)
            return
        self._secrets[updated.email.casefold()] = secret
        self._begin_connect(updated, secret)

    def _remove_account(self, account: Account) -> None:
        email = account.email
        try:
            self.config.remove_account(email)
        except ConfigError as exc:
            QMessageBox.warning(self, "移除账户失败", str(exc))
            return
        self._secrets.pop(email.casefold(), None)
        self._account = None
        self._secret = ""
        self.worker.disconnect_account(self._gen)
        self._gen += 1
        self._disconnect_ui()
        self._toast.show("账户已移除", "check", 2400)
        next_account = self.config.active_account
        if next_account is not None:
            secret = self.config.get_secret(next_account.email)
            if secret:
                self._begin_connect(next_account, secret)
            else:
                self._welcome.show_idle(
                    next_account.email,
                    title="需要重新登录",
                    text="请重新输入该账户的授权码。",
                )
                self._open_login_dialog(next_account)
        else:
            self._welcome.show_idle()

    # ------------------------------------------------------------------ accounts
    def _open_account_menu(self) -> None:
        menu = QMenu(self)
        accounts = self.config.accounts
        active_email = self._account.email if self._account else ""
        for account in accounts:
            action = QAction(account.email, menu)
            action.setCheckable(True)
            action.setChecked(account.email.casefold() == active_email.casefold())
            action.setIcon(icon("account", C.TEXT_SOFT, 16))
            action.setToolTip(providers.describe_account(account).name)
            action.triggered.connect(
                lambda _checked=False, a=account: self._switch_account(a)
            )
            menu.addAction(action)
        if accounts:
            menu.addSeparator()
        add = QAction("添加账户…", menu)
        add.setIcon(icon("plus", C.ACCENT_HOVER, 16))
        add.triggered.connect(lambda: self._open_login_dialog(None))
        menu.addAction(add)
        if self.config.portable and not self._portable_locked:
            lock_action = QAction("锁定客户端", menu)
            lock_action.setIcon(icon("lock", C.TEXT_SOFT, 16))
            lock_action.triggered.connect(self._lock_client)
            menu.addAction(lock_action)
        settings = QAction("账户与设置…", menu)
        settings.setIcon(icon("settings", C.TEXT_SOFT, 16))
        settings.triggered.connect(self._open_settings)
        menu.addAction(settings)
        menu.exec(self._account_card.mapToGlobal(QPoint(0, self._account_card.height() + 4)))

    # -------------------------------------------------------------------- lock
    def _update_lock_button(self) -> None:
        if not hasattr(self, "_lock_btn"):
            return
        can_lock = bool(
            self.config.portable
            and not self._portable_locked
            and self.config.vault_unlocked
            and self._account is not None
        )
        self._lock_btn.setVisible(can_lock)
        self._lock_btn.setEnabled(can_lock)

    def _lock_client(self) -> None:
        if not self.config.portable:
            return
        if self._portable_locked:
            return
        if self._account is None or not self.config.vault_unlocked:
            return
        if self._login_dialog is not None or self._portable_dialog is not None:
            return
        if self._composers:
            self._toast.show("请先关闭写信窗口，再锁定客户端。", "warning", 3200)
            return
        old_gen = self._gen
        self.worker.disconnect_account(old_gen)
        self._gen += 1
        self._account = None
        self._secret = ""
        self._secrets.clear()
        self.config.lock_portable_vault()
        try:
            self.store.clear_cache()
        except Exception:
            LOG.debug("could not clear cache while locking", exc_info=True)
        self._portable_locked = True
        self._disconnect_ui()
        self._show_locked_state()
        self.setWindowTitle(f"{APP_NAME_ZH} · 已锁定")
        QTimer.singleShot(160, self._prompt_unlock_portable)

    def _switch_account(self, account: Account) -> None:
        if self._account is not None and account.email.casefold() == self._account.email.casefold():
            return
        secret = self._secrets.get(account.email.casefold()) or self.config.get_secret(
            account.email
        )
        if not secret:
            self._open_login_dialog(account)
            return
        try:
            self.config.set_active(account.email)
        except ConfigError:
            pass
        self._begin_connect(account, secret)

    # ---------------------------------------------------------------------- helpers
    def _notify(self, message: str, icon_name: str) -> None:
        self._toast.show(message, icon_name or "check", 3000)

    def _refresh_counts(self) -> None:
        if self._account is None:
            return
        self.worker.refresh_counts(self._gen)
        self._toast.show("正在刷新文件夹未读数…", "refresh", 1800)

    # ------------------------------------------------------------------- shutdown
    def closeEvent(self, event) -> None:  # noqa: N802
        if self._closing:
            event.accept()
            return
        if self._portable_dialog is not None and self._portable_dialog.isVisible():
            self._portable_dialog.reject()
            if self._portable_dialog is not None and self._portable_dialog.isVisible():
                event.ignore()
                return
        if self._login_dialog is not None and self._login_dialog.isVisible():
            self._login_dialog.reject()
            if self._login_dialog is not None and self._login_dialog.isVisible():
                event.ignore()
                return
        for composer in list(self._composers):
            if _qt_is_valid(composer):
                composer.close()
        if any(_qt_is_valid(c) and c.isVisible() for c in self._composers):
            event.ignore()
            return
        self._closing = True
        self._page_timeout.stop()
        self._auto_refresh_timer.stop()
        self._auto_lock_timer.stop()
        self.reader.shutdown_previews()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if hasattr(self, "_search_timer"):
            self._search_timer.stop()
        try:
            self.worker.shutdown(8000)
        finally:
            self.config.lock_portable_vault()
            if self.config.portable:
                try:
                    self.store.clear_cache()
                except Exception:
                    pass
            try:
                self.store.close()
            except Exception:
                pass
        event.accept()
        super().closeEvent(event)
