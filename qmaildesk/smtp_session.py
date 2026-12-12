"""SMTP transport for any provider (SSL, STARTTLS, password or XOAUTH2)."""

from __future__ import annotations

import logging
import smtplib
import socket
import ssl
from typing import Optional

from . import providers
from .imap_session import MailError
from .models import Account
from .oauth import OAuthError, SmtpXOAuth2, token_and_bundle

LOG = logging.getLogger(__name__)


def describe_smtp_error(
    exc: BaseException, account: Optional[Account] = None
) -> MailError:
    """Translate SMTP/network errors into actionable Chinese text."""
    if isinstance(exc, MailError):
        return exc
    provider = providers.describe_account(account) if account is not None else None
    server = provider.name if provider is not None else "SMTP 服务器"
    if isinstance(exc, OAuthError):
        return MailError(str(exc), "auth")
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        hint = provider.note if provider is not None and provider.note else (
            "请确认使用的是密码或客户端授权码，并已在服务商网页版开启 SMTP 服务。"
        )
        return MailError(f"SMTP 登录失败：{server} 拒绝了登录凭据。{hint}", "auth")
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        details = []
        for recipient, (code, message) in (exc.recipients or {}).items():
            text = message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message)
            details.append(f"{recipient}（{code} {text}）")
        return MailError(
            "收件人被邮件服务器拒绝：" + "；".join(details[:4]),
            "recipient",
        )
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return MailError(
            "发件地址被拒绝。请确认发件地址与登录账号一致，且服务商允许该地址发信。",
            "sender",
        )
    if isinstance(exc, smtplib.SMTPDataError):
        message = exc.smtp_error
        text = message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message)
        return MailError(
            f"邮件内容被服务器拒绝（{exc.smtp_code}）：{text}。"
            "请检查附件大小、收件人数量或是否触发发送频率限制。",
            "content",
        )
    if isinstance(exc, smtplib.SMTPConnectError):
        return MailError(
            "无法连接 SMTP 服务器，请检查网络、端口和防火墙设置。", "network"
        )
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return MailError("SMTP 服务器意外断开连接，请稍后重试。", "network")
    if isinstance(exc, smtplib.SMTPResponseException):
        message = exc.smtp_error
        text = message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message)
        return MailError(f"SMTP 服务器返回错误（{exc.smtp_code}）：{text}", "server")
    if isinstance(exc, ssl.SSLCertVerificationError):
        return MailError("无法验证 SMTP 服务器的 TLS 证书，请检查系统时间或代理设置。", "tls")
    if isinstance(exc, ssl.SSLError):
        return MailError("与 SMTP 服务器建立加密连接失败，请检查端口与加密方式。", "tls")
    if isinstance(exc, socket.gaierror):
        return MailError("无法解析 SMTP 服务器地址，请检查网络或代理。", "network")
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return MailError("连接 SMTP 服务器超时，请检查网络后重试。", "network")
    if isinstance(exc, OSError):
        return MailError(f"SMTP 网络错误：{exc}", "network")
    return MailError(f"发送邮件失败：{exc}", "server")


def _ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


class SmtpSession:
    def __init__(self, account, secret: str, timeout: int = 30):
        self.account = account
        self._secret = secret
        #: Secret rewritten in place when an OAuth access token was refreshed.
        self.current_secret = secret
        self.timeout = timeout
        self._smtp: Optional[smtplib.SMTP] = None

    def connect(self) -> None:
        self.close()
        settings = self.account.smtp
        context = _ssl_context()
        try:
            if settings.security == "ssl":
                self._smtp = smtplib.SMTP_SSL(
                    settings.host,
                    settings.port,
                    timeout=self.timeout,
                    context=context,
                )
            else:
                self._smtp = smtplib.SMTP(
                    settings.host, settings.port, timeout=self.timeout
                )
                self._smtp.ehlo()
                if settings.security == "starttls":
                    self._smtp.starttls(context=context)
                    self._smtp.ehlo()
            if self.account.uses_oauth:
                token, bundle = token_and_bundle(self._secret or "")
                self.current_secret = bundle
                self._login_oauth(token)
            else:
                self._smtp.login(
                    self.account.username or self.account.email, self._secret or ""
                )
        except Exception as exc:
            self._force_close()
            raise describe_smtp_error(exc, self.account) from exc

    def _login_oauth(self, access_token: str) -> None:
        assert self._smtp is not None
        authenticator = SmtpXOAuth2(
            self.account.username or self.account.email, access_token
        )
        self._smtp.auth("XOAUTH2", authenticator, initial_response_ok=True)

    def send(self, raw: bytes, from_addr: str, recipients: list[str]) -> None:
        if self._smtp is None:
            raise MailError("尚未连接 SMTP 服务器。", "not_connected")
        if not recipients:
            raise MailError("没有有效的收件人地址。", "recipient")
        try:
            self._smtp.sendmail(from_addr, recipients, raw)
        except Exception as exc:
            raise describe_smtp_error(exc, self.account) from exc

    def close(self) -> None:
        if self._smtp is not None:
            try:
                self._smtp.quit()
            except Exception:
                self._force_close()
        self._smtp = None

    def _force_close(self) -> None:
        if self._smtp is not None:
            try:
                self._smtp.close()
            except Exception:
                pass
        self._smtp = None
