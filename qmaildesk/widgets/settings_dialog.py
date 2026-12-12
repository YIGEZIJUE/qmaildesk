"""Account, protocol and local-cache settings."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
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
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, APP_NAME_ZH, APP_TAGLINE, GITHUB_URL, __version__, providers
from ..config import AppConfig
from ..icons import logo_pixmap
from ..mail_utils import format_size
from ..models import Account, ServerSettings
from ..store import MailStore
from ..theme import C
from .portable_dialogs import PortableChangePasswordDialog


class SettingsDialog(QDialog):
    def __init__(
        self,
        config: AppConfig,
        account: Account,
        store: Optional[MailStore] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.config = config
        self.account = account
        self.store = store
        self.provider = providers.describe_account(account)
        self.result_account: Optional[Account] = None
        self.result_preferences: dict = {}
        self.remove_requested = False
        self.connection_changed = False

        self.setObjectName("SettingsDialog")
        self.setWindowTitle("设置 · QMailDesk")
        self.setModal(True)
        self.setMinimumSize(720, 580)
        self.resize(800, 660)
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(
                min(800, max(720, available.width() - 60)),
                min(660, max(580, available.height() - 60)),
            )
        self.setStyleSheet(f"QDialog#SettingsDialog {{ background: {C.SURFACE}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._build_header(root)
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.setContentsMargins(20, 8, 20, 0)
        self._build_account_tab()
        self._build_preferences_tab()
        self._build_server_tab()
        self._build_storage_tab()
        root.addWidget(self._tabs, 1)
        self._build_footer(root)

    # ------------------------------------------------------------------- layout
    def _build_header(self, root: QVBoxLayout) -> None:
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(28, 20, 28, 14)
        header_layout.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(38))
        header_layout.addWidget(logo)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title = QLabel("设置")
        title.setStyleSheet(
            f"color: {C.TEXT}; font-size: 18pt; font-weight: 700; background: transparent;"
        )
        title_box.addWidget(title)
        subtitle = QLabel(f"{self.account.email} · 账户与安全参数")
        subtitle.setStyleSheet(
            f"color: {C.MUTED}; font-size: 8.5pt; background: transparent;"
        )
        title_box.addWidget(subtitle)
        header_layout.addLayout(title_box)
        header_layout.addStretch(1)
        root.addWidget(header)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {C.BORDER};")
        root.addWidget(line)

    def _new_page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 18, 10, 10)
        layout.setSpacing(14)
        return page, layout

    def _section(self, title: str, description: str = "") -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(4)
        label = QLabel(title)
        label.setStyleSheet(
            f"color: {C.TEXT}; font-size: 11pt; font-weight: 600; background: transparent;"
        )
        box.addWidget(label)
        if description:
            hint = QLabel(description)
            hint.setWordWrap(True)
            hint.setObjectName("HintText")
            box.addWidget(hint)
        return box

    @staticmethod
    def _select_minutes(combo: QComboBox, minutes: int) -> None:
        index = combo.findData(minutes)
        if index < 0:
            index = 0
        combo.setCurrentIndex(index)

    def _form_row(
        self,
        grid: QGridLayout,
        row: int,
        label_text: str,
        widget: QWidget,
        hint_text: str = "",
    ) -> None:
        label = QLabel(label_text)
        label.setStyleSheet(
            f"color: {C.TEXT_SOFT}; font-size: 9pt; background: transparent;"
        )
        grid.addWidget(label, row, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(widget, row, 1)
        if hint_text:
            hint = QLabel(hint_text)
            hint.setWordWrap(True)
            hint.setObjectName("HintText")
            grid.addWidget(hint, row + 1, 1)
            grid.setRowMinimumHeight(row + 1, 0)

    def _build_account_tab(self) -> None:
        page, layout = self._new_page()
        layout.addLayout(
            self._section(
                "身份信息",
                "发件人名称会出现在收件人的邮件列表中；签名会插入到新邮件和回复中。",
            )
        )
        form = QWidget()
        grid = QGridLayout(form)
        grid.setContentsMargins(0, 6, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)

        email = QLineEdit(self.account.email)
        email.setReadOnly(True)
        email.setStyleSheet(f"QLineEdit {{ background: {C.SURFACE_ALT}; color: {C.MUTED}; }}")
        self._display_name = QLineEdit(self.account.display_name)
        self._display_name.setPlaceholderText("例如：张三")
        self._signature = QPlainTextEdit(self.account.signature)
        self._signature.setPlaceholderText("（可选）添加一段纯文本签名")
        self._signature.setMinimumHeight(130)
        self._signature.setMaximumHeight(170)

        grid.addWidget(QLabel("邮箱地址"), 0, 0)
        grid.addWidget(email, 0, 1)
        grid.addWidget(QLabel("发件人名称"), 1, 0)
        grid.addWidget(self._display_name, 1, 1)
        grid.addWidget(QLabel("邮件签名"), 2, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self._signature, 2, 1)
        layout.addWidget(form)

        if self.config.portable:
            unlocked = self.config.vault_unlocked
            credential_text = (
                "凭据：已存入便携保险库，由便携密码加密"
                if unlocked
                else "凭据：便携保险库未解锁"
            )
        else:
            credential_text = "凭据：" + (
                "已使用 Windows DPAPI 加密保存"
                if self.config.has_secret(self.account.email)
                else "未保存在本机，下次启动需要重新输入"
            )
        credential_note = QLabel(credential_text)
        credential_note.setStyleSheet(
            f"color: {C.SUCCESS if self.config.has_secret(self.account.email) else C.MUTED};"
            "font-size: 8.5pt; background: transparent;"
        )
        layout.addWidget(credential_note)
        method = (
            "浏览器授权（OAuth2）"
            if self.account.uses_oauth
            else providers.AUTH_LABELS.get(self.account.auth_method, "密码 / 授权码")
        )
        auth_note = QLabel(
            f"登录方式：{method} · 服务商：{self.provider.name}。"
            "如需更换密码或切换登录方式，请在账户菜单中重新登录。"
        )
        auth_note.setWordWrap(True)
        auth_note.setObjectName("HintText")
        layout.addWidget(auth_note)
        if self.provider.note:
            safety = QLabel(self.provider.note)
            safety.setWordWrap(True)
            safety.setObjectName("HintText")
            layout.addWidget(safety)
        self._send_copy = QCheckBox("发送邮件后，在“已发送”中保存一份副本")
        self._send_copy.setChecked(bool(self.account.send_copy))
        self._send_copy.setToolTip(
            "Gmail、Outlook 等服务商会自动保存已发送邮件，此时应取消勾选以免重复。"
        )
        layout.addWidget(self._send_copy)
        if self.config.portable:
            portable_row = QHBoxLayout()
            portable_note = QLabel("便携模式：保险库文件位于程序目录的 QMailDeskData 中，可随 U 盘移动。")
            portable_note.setWordWrap(True)
            portable_note.setObjectName("HintText")
            portable_row.addWidget(portable_note, 1)
            change_password = QPushButton("修改便携密码")
            change_password.setObjectName("GhostButton")
            change_password.setFixedWidth(120)
            change_password.setCursor(Qt.CursorShape.PointingHandCursor)
            change_password.clicked.connect(self._change_portable_password)
            portable_row.addWidget(change_password)
            layout.addLayout(portable_row)
        layout.addStretch(1)

        remove_row = QHBoxLayout()
        remove_row.addStretch(1)
        self._remove_btn = QPushButton("移除当前账户")
        self._remove_btn.setObjectName("DangerButton")
        self._remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._remove_btn.clicked.connect(self._confirm_remove)
        remove_row.addWidget(self._remove_btn)
        layout.addLayout(remove_row)
        self._tabs.addTab(page, "账户")

    def _build_preferences_tab(self) -> None:
        page, layout = self._new_page()
        layout.addLayout(
            self._section("阅读与安全", "这些选项只影响本机客户端，不会改变服务商网页端的设置。")
        )
        prefs = self.config.preferences
        self._mark_read = QCheckBox("打开邮件时自动标记为已读")
        self._mark_read.setChecked(bool(prefs.get("mark_read_on_open", True)))
        self._block_images = QCheckBox("默认阻止远程图片（推荐，可防止发件人跟踪）")
        self._block_images.setChecked(bool(prefs.get("block_remote_images", True)))
        self._confirm_delete = QCheckBox("删除邮件前再次确认")
        self._confirm_delete.setChecked(bool(prefs.get("confirm_delete", True)))
        self._cache_bodies = QCheckBox(
            "在本次运行中缓存邮件正文（仅内存，锁定/退出后清空）"
            if self.config.portable
            else "在本机缓存已读邮件的正文（减少流量）"
        )
        self._cache_bodies.setChecked(bool(prefs.get("cache_bodies", True)))
        for check in (
            self._mark_read,
            self._block_images,
            self._confirm_delete,
            self._cache_bodies,
        ):
            layout.addWidget(check)
        layout.addSpacing(10)
        layout.addLayout(self._section("列表", "每次从服务器读取的邮件摘要数量。数量越少，单次请求越轻。"))
        page_size_row = QHBoxLayout()
        page_size_label = QLabel("每页读取")
        page_size_label.setStyleSheet(f"color: {C.TEXT_SOFT}; font-size: 9pt;")
        page_size_row.addWidget(page_size_label)
        self._page_size = QComboBox()
        for size in (20, 30, 50, 80):
            self._page_size.addItem(f"{size} 封", size)
        try:
            current_index = [20, 30, 50, 80].index(int(prefs.get("page_size", 30)))
        except ValueError:
            current_index = 1
        self._page_size.setCurrentIndex(current_index)
        self._page_size.setFixedWidth(130)
        page_size_row.addWidget(self._page_size)
        page_size_row.addStretch(1)
        layout.addLayout(page_size_row)
        layout.addSpacing(10)
        layout.addLayout(
            self._section(
                "自动刷新与锁定",
                "通过定时轮询检查新邮件（不使用 IMAP IDLE 推送）；关闭后仍可按 F5 手动刷新。",
            )
        )
        refresh_row = QHBoxLayout()
        refresh_label = QLabel("自动刷新")
        refresh_label.setStyleSheet(f"color: {C.TEXT_SOFT}; font-size: 9pt;")
        refresh_row.addWidget(refresh_label)
        self._auto_refresh = QComboBox()
        for label, minutes in (
            ("关闭", 0),
            ("每 1 分钟", 1),
            ("每 2 分钟", 2),
            ("每 5 分钟", 5),
            ("每 10 分钟", 10),
        ):
            self._auto_refresh.addItem(label, minutes)
        self._select_minutes(self._auto_refresh, int(prefs.get("auto_refresh_minutes", 2)))
        self._auto_refresh.setFixedWidth(130)
        refresh_row.addWidget(self._auto_refresh)
        refresh_row.addStretch(1)
        layout.addLayout(refresh_row)

        lock_row = QHBoxLayout()
        lock_label = QLabel("闲置自动锁定")
        lock_label.setStyleSheet(f"color: {C.TEXT_SOFT}; font-size: 9pt;")
        lock_row.addWidget(lock_label)
        self._auto_lock = QComboBox()
        for label, minutes in (
            ("关闭", 0),
            ("5 分钟", 5),
            ("10 分钟", 10),
            ("20 分钟", 20),
            ("30 分钟", 30),
        ):
            self._auto_lock.addItem(label, minutes)
        self._select_minutes(self._auto_lock, int(prefs.get("auto_lock_minutes", 10)))
        self._auto_lock.setFixedWidth(130)
        lock_row.addWidget(self._auto_lock)
        if not self.config.portable:
            self._auto_lock.setEnabled(False)
            lock_hint = QLabel("仅便携模式可用")
            lock_hint.setObjectName("HintText")
            lock_row.addWidget(lock_hint)
        lock_row.addStretch(1)
        layout.addLayout(lock_row)
        layout.addStretch(1)
        note = QLabel(
            "便携模式下邮件头与正文只缓存在内存里，不会写入 U 盘；退出或锁定时会清空。"
            if self.config.portable
            else "关闭正文缓存后，每次打开同一封邮件都会重新从服务器下载正文；"
            "摘要缓存仍会保留，以提升列表速度。"
        )
        note.setWordWrap(True)
        note.setObjectName("HintText")
        layout.addWidget(note)
        self._tabs.addTab(page, "偏好")

    def _build_server_tab(self) -> None:
        page, layout = self._new_page()
        known = self.provider.id != "custom"
        if known:
            title = f"{self.provider.name} 推荐配置"
            description = (
                f"IMAP：{self.provider.imap.host}:{self.provider.imap.port}"
                f"（{self.provider.imap.security.upper()}） · "
                f"SMTP：{self.provider.smtp.host}:{self.provider.smtp.port}"
                f"（{self.provider.smtp.security.upper()}）。"
                "用户名通常是完整邮箱地址。"
            )
        else:
            title = "服务器设置"
            description = (
                "没有内置这个邮箱域名的配置，以下是账户当前保存的服务器。"
                "可以手动修改，或在重新登录时使用自动探测。"
            )
        layout.addLayout(self._section(title, description))
        reset = QPushButton(
            f"恢复 {self.provider.name} 推荐设置" if known else "恢复默认端口"
        )
        reset.setObjectName("GhostButton")
        reset.setFixedWidth(200)
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self._reset_provider_servers)
        reset.setVisible(known)
        layout.addWidget(reset)

        form = QWidget()
        grid = QGridLayout(form)
        grid.setContentsMargins(0, 10, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)

        self._username = QLineEdit(self.account.username)
        self._username.setPlaceholderText("完整邮箱地址")
        self._imap_host = QLineEdit(self.account.imap.host)
        self._imap_port = QSpinBox()
        self._imap_port.setRange(1, 65535)
        self._imap_port.setValue(self.account.imap.port)
        self._imap_security = self._security_combo(self.account.imap.security)
        self._smtp_host = QLineEdit(self.account.smtp.host)
        self._smtp_port = QSpinBox()
        self._smtp_port.setRange(1, 65535)
        self._smtp_port.setValue(self.account.smtp.port)
        self._smtp_security = self._security_combo(self.account.smtp.security)
        self._username.setReadOnly(False)

        grid.addWidget(QLabel("登录用户名"), 0, 0)
        grid.addWidget(self._username, 0, 1)
        grid.addWidget(QLabel("IMAP 服务器"), 1, 0)
        grid.addWidget(self._imap_host, 1, 1)
        grid.addWidget(QLabel("IMAP 端口"), 2, 0)
        grid.addWidget(self._imap_port, 2, 1)
        grid.addWidget(QLabel("IMAP 加密"), 3, 0)
        grid.addWidget(self._imap_security, 3, 1)
        grid.addWidget(QLabel("SMTP 服务器"), 4, 0)
        grid.addWidget(self._smtp_host, 4, 1)
        grid.addWidget(QLabel("SMTP 端口"), 5, 0)
        grid.addWidget(self._smtp_port, 5, 1)
        grid.addWidget(QLabel("SMTP 加密"), 6, 0)
        grid.addWidget(self._smtp_security, 6, 1)
        layout.addWidget(form)
        warn = QLabel(
            "这些参数来自内置服务商表。若服务商更换了地址，可以在此手动修改；"
            "保存后会重新连接邮箱。自建域名建议使用登录窗口的“自动探测服务器”。"
        )
        warn.setWordWrap(True)
        warn.setObjectName("HintText")
        layout.addWidget(warn)
        layout.addStretch(1)
        self._tabs.addTab(page, "服务器")

    def _security_combo(self, value: str) -> QComboBox:
        combo = QComboBox()
        combo.addItem("SSL/TLS", "ssl")
        combo.addItem("STARTTLS", "starttls")
        combo.addItem("无加密（不推荐）", "none")
        index = combo.findData(value)
        combo.setCurrentIndex(max(0, index))
        return combo

    def _build_storage_tab(self) -> None:
        page, layout = self._new_page()
        layout.addLayout(
            self._section(
                "运行缓存",
                "便携模式下邮件头与正文只保存在内存中，不写入 U 盘；桌面模式下正文以压缩形式存储在本机 SQLite 数据库中。",
            )
        )
        self._cache_label = QLabel()
        self._cache_label.setWordWrap(True)
        self._cache_label.setStyleSheet(
            f"color: {C.TEXT_SOFT}; font-size: 9pt; background: transparent;"
        )
        layout.addWidget(self._cache_label)
        self._refresh_cache_label()
        clear = QPushButton("清理当前账户缓存")
        clear.setObjectName("GhostButton")
        clear.setFixedWidth(170)
        clear.setCursor(Qt.CursorShape.PointingHandCursor)
        clear.clicked.connect(self._clear_cache)
        layout.addWidget(clear)
        layout.addSpacing(20)
        layout.addLayout(self._section("关于", ""))
        about = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(logo_pixmap(54))
        about.addWidget(logo)
        text_box = QVBoxLayout()
        app_label = QLabel(f"{APP_NAME_ZH} · {APP_NAME}")
        app_label.setStyleSheet(
            f"color: {C.TEXT}; font-size: 13pt; font-weight: 700; background: transparent;"
        )
        text_box.addWidget(app_label)
        version = QLabel(f"版本 {__version__} · {APP_TAGLINE} · PySide6")
        version.setStyleSheet(
            f"color: {C.MUTED}; font-size: 8.5pt; background: transparent;"
        )
        text_box.addWidget(version)
        text_box.addSpacing(4)
        desc = QLabel(
            "开源桌面邮件客户端，直连服务商的 IMAP / SMTP 服务器，"
            "不会收集或上传你的邮件内容。"
        )
        desc.setWordWrap(True)
        desc.setObjectName("HintText")
        text_box.addWidget(desc)
        about.addLayout(text_box, 1)
        layout.addLayout(about)
        links = QHBoxLayout()
        open_webmail = QPushButton("打开网页邮箱")
        open_webmail.setObjectName("LinkButton")
        open_webmail.setCursor(Qt.CursorShape.PointingHandCursor)
        open_webmail.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.provider.webmail_url))
            if self.provider.webmail_url
            else None
        )
        help_link = QPushButton("服务商帮助")
        help_link.setObjectName("LinkButton")
        help_link.setCursor(Qt.CursorShape.PointingHandCursor)
        help_link.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.provider.help_url))
            if self.provider.help_url
            else None
        )
        project_link = QPushButton("GitHub 项目主页")
        project_link.setObjectName("LinkButton")
        project_link.setCursor(Qt.CursorShape.PointingHandCursor)
        project_link.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_URL))
        )
        links.addWidget(open_webmail)
        links.addSpacing(12)
        links.addWidget(help_link)
        links.addSpacing(12)
        links.addWidget(project_link)
        links.addStretch(1)
        layout.addLayout(links)
        layout.addStretch(1)
        self._tabs.addTab(page, "存储与关于")

    def _build_footer(self, root: QVBoxLayout) -> None:
        footer = QFrame()
        footer.setStyleSheet(f"QFrame {{ background: {C.SURFACE_ALT}; border-top: 1px solid {C.BORDER}; }}")
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(24, 12, 24, 14)
        layout.setSpacing(8)
        self._error_label = QLabel("")
        self._error_label.setStyleSheet(f"color: {C.DANGER}; font-size: 8.5pt;")
        layout.addWidget(self._error_label, 1)
        cancel = QPushButton("取消")
        cancel.setObjectName("GhostButton")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)
        save = QPushButton("保存设置")
        save.setObjectName("PrimaryButton")
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        save.clicked.connect(self._save)
        layout.addWidget(save)
        root.addWidget(footer)

    # ------------------------------------------------------------------- actions
    def _refresh_cache_label(self) -> None:
        if self.store is None:
            self._cache_label.setText("缓存信息不可用。")
            return
        try:
            stats = self.store.cache_stats(self.account.email)
        except Exception as exc:
            self._cache_label.setText(f"无法读取缓存信息：{exc}")
            return
        self._cache_label.setText(
            (
                f"便携模式：本次运行已在内存缓存 {stats['body_count']} 封邮件正文"
                f"（约 {format_size(stats['raw_bytes'])}），不会写入 U 盘。"
                if self.store.is_memory
                else f"已缓存 {stats['body_count']} 封邮件正文，原始大小约 "
                f"{format_size(stats['raw_bytes'])}；数据库文件约 "
                f"{format_size(stats['db_bytes'])}。"
            )
        )

    def _clear_cache(self) -> None:
        if self.store is None:
            return
        answer = QMessageBox.question(
            self,
            "清理缓存",
            (
                "将清除本次运行中缓存的邮件正文和摘要。服务器上的邮件不会受影响。继续吗？"
                if self.store.is_memory
                else "将删除当前账户在本机缓存的邮件正文和摘要。服务器上的邮件不会被删除。继续吗？"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.clear_cache(self.account.email)
            self._refresh_cache_label()
        except Exception as exc:
            QMessageBox.warning(self, "清理失败", str(exc))

    def _change_portable_password(self) -> None:
        if not self.config.portable:
            return
        dialog = PortableChangePasswordDialog(self.config, self)
        try:
            accepted = dialog.exec()
        finally:
            dialog.deleteLater()
        if accepted:
            QMessageBox.information(
                self,
                "便携密码已更新",
                "下次启动或解锁客户端时，请使用新的便携密码。已保存的邮箱凭据不受影响。",
            )

    def _confirm_remove(self) -> None:
        answer = QMessageBox.question(
            self,
            "移除账户",
            "将从本机配置中移除这个账户，并清除保存的授权码。服务器上的邮件不会受影响。确定吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.remove_requested = True
        self.accept()

    def _reset_provider_servers(self) -> None:
        imap, smtp = self.provider.to_account_servers()
        self._imap_host.setText(imap.host)
        self._imap_port.setValue(imap.port)
        self._imap_security.setCurrentIndex(
            max(0, self._imap_security.findData(imap.security))
        )
        self._smtp_host.setText(smtp.host)
        self._smtp_port.setValue(smtp.port)
        self._smtp_security.setCurrentIndex(
            max(0, self._smtp_security.findData(smtp.security))
        )
        if not self._username.text().strip():
            self._username.setText(self.account.email)

    def _save(self) -> None:
        self._error_label.setText("")
        username = self._username.text().strip()
        if not username:
            self._error_label.setText("登录用户名不能为空。")
            return
        imap_host = self._imap_host.text().strip()
        smtp_host = self._smtp_host.text().strip()
        if not imap_host or not smtp_host:
            self._error_label.setText("服务器地址不能为空。")
            return
        imap = ServerSettings(
            imap_host,
            self._imap_port.value(),
            str(self._imap_security.currentData()),
        ).normalised()
        smtp = ServerSettings(
            smtp_host,
            self._smtp_port.value(),
            str(self._smtp_security.currentData()),
        ).normalised()
        updated = Account(
            email=self.account.email,
            display_name=self._display_name.text().strip(),
            username=username,
            imap=imap,
            smtp=smtp,
            signature=self._signature.toPlainText().strip(),
            remember_secret=self.account.remember_secret,
            provider=self.account.provider,
            auth_method=self.account.auth_method,
            oauth_client_id=self.account.oauth_client_id,
            send_copy=self._send_copy.isChecked(),
        )
        self.connection_changed = (
            updated.username != self.account.username
            or updated.imap != self.account.imap
            or updated.smtp != self.account.smtp
            or updated.auth_method != self.account.auth_method
        )
        self.result_account = updated
        self.result_preferences = {
            "mark_read_on_open": self._mark_read.isChecked(),
            "block_remote_images": self._block_images.isChecked(),
            "confirm_delete": self._confirm_delete.isChecked(),
            "cache_bodies": self._cache_bodies.isChecked(),
            "page_size": int(self._page_size.currentData() or 30),
            "auto_refresh_minutes": int(self._auto_refresh.currentData() or 0),
            "auto_lock_minutes": int(self._auto_lock.currentData() or 0),
        }
        self.accept()
