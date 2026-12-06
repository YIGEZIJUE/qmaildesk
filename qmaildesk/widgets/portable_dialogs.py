"""Portable vault password dialogs: setup, unlock and password change."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..config import AppConfig, ConfigError
from ..icons import logo_pixmap
from ..portable_vault import MIN_PASSWORD_LENGTH
from ..theme import C

LOG = logging.getLogger(__name__)


class _PasswordDialogBase(QDialog):
    def __init__(self, config: AppConfig, parent=None):
        super().__init__(parent)
        self.config = config
        self.setObjectName("PortablePasswordDialog")
        self.setModal(True)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setWindowTitle("轻邮 · 便携保险库")
        self.setFixedWidth(474)
        self.setSizeGripEnabled(False)
        self.setStyleSheet(self._stylesheet())

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)
        self._fields: list[QLineEdit] = []

        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(32, 26, 32, 0)
        header_layout.setSpacing(0)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(42))
        header_layout.addWidget(logo)
        header_layout.addSpacing(16)
        self._title = QLabel()
        self._title.setObjectName("PasswordTitle")
        header_layout.addWidget(self._title)
        header_layout.addSpacing(6)
        self._description = QLabel()
        self._description.setObjectName("PasswordText")
        self._description.setWordWrap(True)
        header_layout.addWidget(self._description)
        self._root.addWidget(header)

        form = QWidget()
        form_layout = QVBoxLayout(form)
        form_layout.setContentsMargins(32, 20, 32, 0)
        form_layout.setSpacing(0)
        self._form = form_layout
        self._root.addWidget(form)

        self._error = QLabel("")
        self._error.setObjectName("PasswordError")
        self._error.setWordWrap(True)
        self._error.hide()
        error_host = QWidget()
        error_layout = QVBoxLayout(error_host)
        error_layout.setContentsMargins(32, 10, 32, 0)
        error_layout.addWidget(self._error)
        self._error_host = error_host
        self._root.addWidget(error_host)

        self._show_password = QCheckBox("显示密码")
        self._show_password.toggled.connect(self._toggle_echo)
        show_host = QWidget()
        show_layout = QVBoxLayout(show_host)
        show_layout.setContentsMargins(32, 8, 32, 0)
        show_layout.addWidget(self._show_password)
        self._root.addWidget(show_host)

        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(32, 18, 32, 24)
        footer_layout.setSpacing(8)
        self._footer = footer_layout
        self._cancel = QPushButton("取消")
        self._cancel.setObjectName("GhostButton")
        self._cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel.clicked.connect(self.reject)
        self._primary = QPushButton()
        self._primary.setObjectName("PrimaryButton")
        self._primary.setCursor(Qt.CursorShape.PointingHandCursor)
        self._primary.clicked.connect(self._submit)
        self._primary.setDefault(True)
        footer_layout.addStretch(1)
        footer_layout.addWidget(self._cancel)
        footer_layout.addWidget(self._primary)
        self._root.addWidget(footer)

        QTimer.singleShot(0, self._center_on_parent)

    # ------------------------------------------------------------------ styling
    def _stylesheet(self) -> str:
        return f"""
        QDialog#PortablePasswordDialog {{ background: {C.SURFACE}; }}
        QLabel#PasswordTitle {{
            color: {C.TEXT};
            font-size: 18pt;
            font-weight: 700;
            background: transparent;
        }}
        QLabel#PasswordText {{
            color: {C.MUTED};
            font-size: 9.5pt;
            background: transparent;
        }}
        QLabel#PasswordField {{
            color: {C.TEXT_SOFT};
            font-size: 9pt;
            font-weight: 600;
            background: transparent;
        }}
        QLabel#PasswordError {{
            color: {C.DANGER};
            font-size: 8.5pt;
            background: transparent;
        }}
        QPushButton#PasswordDangerLink {{
            color: {C.DANGER};
            background: transparent;
            border: none;
            font-size: 8.5pt;
            padding: 0px;
            text-align: left;
            min-height: 24px;
        }}
        QPushButton#PasswordDangerLink:hover {{
            color: #B53E3E;
            text-decoration: underline;
        }}
        """

    # ------------------------------------------------------------------- layout
    def _password_field(self, label_text: str, placeholder: str = "") -> QLineEdit:
        label = QLabel(label_text)
        label.setObjectName("PasswordField")
        self._form.addWidget(label)
        self._form.addSpacing(6)
        field = QLineEdit()
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setPlaceholderText(placeholder)
        field.setMinimumHeight(42)
        field.returnPressed.connect(self._submit)
        self._form.addWidget(field)
        self._form.addSpacing(13)
        self._fields.append(field)
        return field

    def _toggle_echo(self, checked: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        for field in self._fields:
            field.setEchoMode(mode)

    def _show_error(self, message: str) -> None:
        self._error.setText(message)
        self._error_host.show()
        self.adjustSize()

    def _clear_error(self) -> None:
        self._error.clear()
        self._error_host.hide()

    def _center_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            frame = parent.window().frameGeometry()
            self.adjustSize()
            self.move(
                frame.center().x() - self.width() // 2,
                frame.center().y() - self.height() // 2,
            )
        else:
            screen = self.screen()
            if screen is not None:
                geometry = screen.availableGeometry()
                self.move(
                    geometry.center().x() - self.width() // 2,
                    geometry.center().y() - self.height() // 2,
                )

    def _clear_fields(self) -> None:
        for field in self._fields:
            field.clear()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._fields:
            QTimer.singleShot(0, self._fields[0].setFocus)

    def done(self, result: int) -> None:
        self._clear_fields()
        super().done(result)

    # ------------------------------------------------------------------ actions
    def _submit(self) -> None:
        raise NotImplementedError


class PortableSetupDialog(_PasswordDialogBase):
    def __init__(self, config: AppConfig, parent=None):
        super().__init__(config, parent)
        self.setWindowTitle("设置便携密码 · QMailDesk")
        self._title.setText("设置便携密码")
        self._description.setText(
            "授权码将加密保存在 U 盘上的便携保险库中。以后换电脑只需输入这个密码，"
            "不再需要重新输入邮箱凭据。"
        )
        self._password = self._password_field(
            "便携密码", f"至少 {MIN_PASSWORD_LENGTH} 个字符"
        )
        self._confirm = self._password_field("确认密码", "再次输入便携密码")
        self._primary.setText("创建保险库")
        self.adjustSize()

    def _submit(self) -> None:
        password = self._password.text()
        if len(password) < MIN_PASSWORD_LENGTH:
            self._show_error(f"便携密码至少需要 {MIN_PASSWORD_LENGTH} 个字符。")
            self._password.setFocus()
            return
        if password != self._confirm.text():
            self._show_error("两次输入的密码不一致。")
            self._confirm.setFocus()
            self._confirm.selectAll()
            return
        try:
            self.config.create_portable_vault(password)
        except (ConfigError, ValueError) as exc:
            self._show_error(str(exc))
            return
        self.accept()


class PortableUnlockDialog(_PasswordDialogBase):
    def __init__(self, config: AppConfig, parent=None):
        super().__init__(config, parent)
        self.reset_done = False
        self.setWindowTitle("解锁轻邮 · QMailDesk")
        self._title.setText("解锁轻邮")
        self._description.setText(
            "输入便携密码，解密 U 盘保险库中的邮箱凭据。密码不会保存在磁盘上。"
        )
        self._password = self._password_field("便携密码", "输入便携密码")
        self._reset = QPushButton("忘记密码？重置保险库")
        self._reset.setObjectName("PasswordDangerLink")
        self._reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset.clicked.connect(self._reset_vault)
        self._footer.insertWidget(0, self._reset)
        self._primary.setText("解锁")
        self.adjustSize()

    def _submit(self) -> None:
        password = self._password.text()
        if not password:
            self._show_error("请输入便携密码。")
            return
        try:
            ok = self.config.unlock_portable_vault(password)
        except ConfigError as exc:
            self._show_error(str(exc))
            return
        if not ok:
            self._show_error("便携密码不正确。")
            self._password.setFocus()
            self._password.selectAll()
            return
        self.accept()

    def _reset_vault(self) -> None:
        answer = QMessageBox.warning(
            self,
            "重置便携保险库",
            "这会删除保险库中保存的全部邮箱凭据，且无法恢复。\n"
            "账户邮箱和偏好设置会保留，但之后需要重新输入邮箱凭据。\n\n"
            "确定要重置吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.config.reset_portable_vault()
        except ConfigError as exc:
            self._show_error(str(exc))
            return
        self.reset_done = True
        self.accept()


class PortableChangePasswordDialog(_PasswordDialogBase):
    def __init__(self, config: AppConfig, parent=None):
        super().__init__(config, parent)
        self.setWindowTitle("修改便携密码 · QMailDesk")
        self._title.setText("修改便携密码")
        self._description.setText(
            "修改后，下次解锁请使用新密码；已保存的邮箱凭据不会丢失，也不需要重新输入。"
        )
        self._current = self._password_field("当前密码", "输入当前便携密码")
        self._new = self._password_field(
            "新密码", f"至少 {MIN_PASSWORD_LENGTH} 个字符"
        )
        self._confirm = self._password_field("确认新密码", "再次输入新密码")
        self._primary.setText("更新密码")
        self.adjustSize()

    def _submit(self) -> None:
        current = self._current.text()
        new = self._new.text()
        if not current:
            self._show_error("请输入当前密码。")
            return
        if len(new) < MIN_PASSWORD_LENGTH:
            self._show_error(f"新密码至少需要 {MIN_PASSWORD_LENGTH} 个字符。")
            self._new.setFocus()
            return
        if new != self._confirm.text():
            self._show_error("两次输入的新密码不一致。")
            self._confirm.setFocus()
            self._confirm.selectAll()
            return
        try:
            ok = self.config.change_portable_password(current, new)
        except (ConfigError, ValueError) as exc:
            self._show_error(str(exc))
            return
        if not ok:
            self._show_error("当前密码不正确。")
            self._current.setFocus()
            self._current.selectAll()
            return
        self.accept()
