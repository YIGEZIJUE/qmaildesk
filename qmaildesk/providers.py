"""Mailbox provider registry and server auto-detection.

QMailDesk started life as a QQ Mail client, so every server value used to be
hard-coded.  This module keeps one declarative table for the providers we know
how to talk to, and resolves an e-mail address to the right IMAP/SMTP endpoints.

Three levels of knowledge are used, in order:

1. An exact domain (or wildcard suffix) match in :data:`PROVIDERS`.
2. A ``provider`` id explicitly stored on the account (lets users force
   Google/Microsoft for a custom domain, or ``custom`` for anything else).
3. A best-effort guess (``imap.<domain>`` / ``smtp.<domain>``), which the UI
   presents as a starting point that can be edited.

Nothing here performs network I/O; :mod:`qmaildesk.autoconfig` does the
optional Thunderbird-style autodiscovery when the guess is not good enough.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable, Optional

from .models import ServerSettings

# --------------------------------------------------------------------------- #
# Authentication hints
# --------------------------------------------------------------------------- #
PASSWORD = "password"
OAUTH2 = "oauth2"

#: Human readable names for the login methods, used by the UI.
AUTH_LABELS = {
    PASSWORD: "密码 / 授权码",
    OAUTH2: "浏览器授权（OAuth2）",
}


@dataclass(frozen=True)
class Provider:
    """One e-mail service we know how to configure."""

    id: str
    name: str
    imap: ServerSettings
    smtp: ServerSettings
    domains: tuple[str, ...] = ()
    auth: tuple[str, ...] = (PASSWORD,)
    #: Short description of what to type into the password box.
    password_label: str = "密码"
    #: One-line guidance shown under the password box.
    note: str = ""
    help_url: str = ""
    webmail_url: str = ""
    #: Key into :data:`qmaildesk.oauth.OAUTH_PROVIDERS`.
    oauth: str = ""
    #: Server-side limit for one message, used for a friendly pre-flight check.
    max_attachment_mb: int = 25
    #: True when the provider files SMTP submissions into "Sent" by itself.
    saves_sent_copy: bool = False
    #: Providers that only exist for custom domains (no detection by domain).
    custom_domain_only: bool = False

    # ------------------------------------------------------------------ helpers
    @property
    def supports_oauth(self) -> bool:
        return OAUTH2 in self.auth and bool(self.oauth)

    @property
    def supports_password(self) -> bool:
        return PASSWORD in self.auth

    @property
    def default_auth_method(self) -> str:
        return PASSWORD if self.supports_password else OAUTH2

    @property
    def max_attachment_bytes(self) -> int:
        return max(1, int(self.max_attachment_mb)) * 1024 * 1024

    def to_account_servers(self) -> tuple[ServerSettings, ServerSettings]:
        return self.imap.normalised(), self.smtp.normalised()

    def matches(self, domain: str) -> bool:
        domain = (domain or "").strip().lower().strip(".")
        if not domain:
            return False
        for candidate in self.domains:
            candidate = candidate.lower()
            if candidate.startswith("*."):
                suffix = candidate[1:]  # ".yahoo.com"
                if domain == candidate[2:] or domain.endswith(suffix):
                    return True
            elif domain == candidate:
                return True
        return False


def _server(host: str, port: int, security: str) -> ServerSettings:
    return ServerSettings(host, port, security)


# Microsoft and Yahoo use dozens of country domains that all share the same
# servers.  Enumerating them keeps detection precise without a fuzzy match
# that could swallow unrelated hosts.
_OUTLOOK_COUNTRIES = (
    "de", "fr", "es", "it", "jp", "cn", "hk", "tw", "kr", "sg", "in", "id",
    "my", "ph", "th", "vn", "au", "nz", "ca", "br", "mx", "ar", "cl", "co",
    "pe", "uk", "ie", "pt", "nl", "be", "ch", "at", "se", "no", "dk", "fi",
    "pl", "cz", "sk", "hu", "ro", "gr", "tr", "ru", "za", "ae", "sa",
)
_OUTLOOK_DOMAINS = (
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
) + tuple(f"outlook.{cc}" for cc in _OUTLOOK_COUNTRIES) + tuple(
    f"hotmail.{cc}" for cc in _OUTLOOK_COUNTRIES
) + (
    "hotmail.co.uk",
    "hotmail.ca",
    "hotmail.com.au",
    "live.cn",
    "live.co.uk",
    "live.com.au",
    "live.ca",
    "live.fr",
    "live.de",
    "live.it",
    "live.nl",
    "live.se",
    "live.no",
    "live.dk",
    "live.fi",
)

_YAHOO_DOMAINS = ("yahoo.com", "ymail.com", "rocketmail.com") + tuple(
    f"yahoo.{cc}" for cc in _OUTLOOK_COUNTRIES
) + tuple(
    f"yahoo.co.{cc}" for cc in ("uk", "in", "id", "nz", "za", "kr")
) + tuple(f"yahoo.com.{cc}" for cc in ("au", "br", "mx", "ar", "tw", "hk", "sg", "ph", "tr", "co", "pe", "ve", "uy", "ec"))


# --------------------------------------------------------------------------- #
# The registry
# --------------------------------------------------------------------------- #
PROVIDERS: tuple[Provider, ...] = (
    # ---------------------------------------------------------------- China ---
    Provider(
        id="qq",
        name="QQ 邮箱",
        domains=("qq.com", "foxmail.com", "vip.qq.com", "vip.foxmail.com"),
        imap=_server("imap.qq.com", 993, "ssl"),
        smtp=_server("smtp.qq.com", 465, "ssl"),
        password_label="授权码",
        note="在 QQ 邮箱网页版「设置 → 账号」开启 IMAP/SMTP 服务并生成授权码；QQ 密码不能用于第三方客户端。",
        help_url="https://service.mail.qq.com/",
        webmail_url="https://mail.qq.com",
        max_attachment_mb=50,
    ),
    Provider(
        id="exmail",
        name="腾讯企业邮",
        imap=_server("imap.exmail.qq.com", 993, "ssl"),
        smtp=_server("smtp.exmail.qq.com", 465, "ssl"),
        domains=("exmail.qq.com",),
        password_label="客户端专用密码",
        note="腾讯企业邮需要在管理后台为账户开启 IMAP/SMTP，并使用客户端专用密码。",
        help_url="https://service.exmail.qq.com/",
        webmail_url="https://exmail.qq.com/",
        max_attachment_mb=50,
        custom_domain_only=True,
    ),
    Provider(
        id="163",
        name="网易 163 邮箱",
        domains=("163.com", "vip.163.com"),
        imap=_server("imap.163.com", 993, "ssl"),
        smtp=_server("smtp.163.com", 465, "ssl"),
        password_label="授权密码",
        note="在网易邮箱网页版「设置 → POP3/SMTP/IMAP」开启服务并设置授权密码；网易要求客户端发送 IMAP ID，本客户端已自动处理。",
        help_url="https://help.mail.163.com/",
        webmail_url="https://mail.163.com/",
        max_attachment_mb=50,
    ),
    Provider(
        id="126",
        name="网易 126 邮箱",
        domains=("126.com", "vip.126.com"),
        imap=_server("imap.126.com", 993, "ssl"),
        smtp=_server("smtp.126.com", 465, "ssl"),
        password_label="授权密码",
        note="在网易邮箱网页版「设置 → POP3/SMTP/IMAP」开启服务并设置授权密码。",
        help_url="https://help.mail.163.com/",
        webmail_url="https://mail.126.com/",
        max_attachment_mb=50,
    ),
    Provider(
        id="188",
        name="网易 188 邮箱",
        domains=("188.com", "vip.188.com"),
        imap=_server("imap.188.com", 993, "ssl"),
        smtp=_server("smtp.188.com", 465, "ssl"),
        password_label="授权密码",
        note="网易 VIP 邮箱同样使用网页版生成的授权密码。",
        help_url="https://help.mail.163.com/",
        webmail_url="https://mail.188.com/",
        max_attachment_mb=50,
    ),
    Provider(
        id="yeah",
        name="网易 yeah 邮箱",
        domains=("yeah.net",),
        imap=_server("imap.yeah.net", 993, "ssl"),
        smtp=_server("smtp.yeah.net", 465, "ssl"),
        password_label="授权密码",
        note="在网易邮箱网页版开启 IMAP/SMTP 服务并使用授权密码。",
        help_url="https://help.mail.163.com/",
        webmail_url="https://mail.yeah.net/",
        max_attachment_mb=50,
    ),
    Provider(
        id="sina",
        name="新浪邮箱",
        domains=("sina.com", "sina.cn", "vip.sina.com"),
        imap=_server("imap.sina.com", 993, "ssl"),
        smtp=_server("smtp.sina.com", 465, "ssl"),
        password_label="客户端授权码",
        note="新浪邮箱需要在网页版开启 IMAP/SMTP 服务并生成客户端授权码。",
        help_url="https://mail.sina.com.cn/",
        webmail_url="https://mail.sina.com.cn/",
        max_attachment_mb=50,
    ),
    Provider(
        id="sohu",
        name="搜狐邮箱",
        domains=("sohu.com",),
        imap=_server("imap.sohu.com", 993, "ssl"),
        smtp=_server("smtp.sohu.com", 465, "ssl"),
        password_label="独立密码",
        note="搜狐邮箱需要在网页版设置独立密码，并开启 IMAP/SMTP 服务。",
        help_url="https://mail.sohu.com/",
        webmail_url="https://mail.sohu.com/",
        max_attachment_mb=50,
    ),
    Provider(
        id="139",
        name="中国移动 139 邮箱",
        domains=("139.com",),
        imap=_server("imap.139.com", 993, "ssl"),
        smtp=_server("smtp.139.com", 465, "ssl"),
        password_label="密码",
        note="139 邮箱需在网页版开通 IMAP/SMTP 服务，部分账户需要使用独立密码。",
        help_url="https://mail.10086.cn/",
        webmail_url="https://mail.10086.cn/",
        max_attachment_mb=50,
    ),
    Provider(
        id="189",
        name="中国电信 189 邮箱",
        domains=("189.cn",),
        imap=_server("imap.189.cn", 993, "ssl"),
        smtp=_server("smtp.189.cn", 465, "ssl"),
        password_label="密码",
        note="189 邮箱需在网页版开通 IMAP/SMTP 服务。",
        help_url="https://webmail189.cn/",
        webmail_url="https://webmail189.cn/",
        max_attachment_mb=50,
    ),
    Provider(
        id="aliyun",
        name="阿里邮箱（个人）",
        domains=("aliyun.com",),
        imap=_server("imap.aliyun.com", 993, "ssl"),
        smtp=_server("smtp.aliyun.com", 465, "ssl"),
        password_label="密码",
        note="阿里邮箱需要在网页版开启 IMAP/SMTP 服务。",
        help_url="https://help.aliyun.com/",
        webmail_url="https://mail.aliyun.com/",
        max_attachment_mb=50,
    ),
    Provider(
        id="aliyun_enterprise",
        name="阿里企业邮箱",
        imap=_server("imap.qiye.aliyun.com", 993, "ssl"),
        smtp=_server("smtp.qiye.aliyun.com", 465, "ssl"),
        password_label="密码",
        note="阿里企业邮使用 qiye.aliyun.com 服务器；若管理员开启了安全设置，请使用客户端专用密码。",
        help_url="https://help.aliyun.com/",
        webmail_url="https://qiye.aliyun.com/",
        max_attachment_mb=50,
        custom_domain_only=True,
    ),
    # --------------------------------------------------------------- Global ---
    Provider(
        id="gmail",
        name="Gmail",
        domains=("gmail.com", "googlemail.com"),
        imap=_server("imap.gmail.com", 993, "ssl"),
        smtp=_server("smtp.gmail.com", 465, "ssl"),
        auth=(PASSWORD, OAUTH2),
        oauth="google",
        password_label="应用专用密码",
        note="Gmail 需要先开启两步验证，再生成 16 位「应用专用密码」；也可以用浏览器 OAuth 登录。",
        help_url="https://support.google.com/accounts/answer/185833",
        webmail_url="https://mail.google.com/",
        max_attachment_mb=25,
        saves_sent_copy=True,
    ),
    Provider(
        id="google_workspace",
        name="Google Workspace",
        imap=_server("imap.gmail.com", 993, "ssl"),
        smtp=_server("smtp.gmail.com", 465, "ssl"),
        auth=(PASSWORD, OAUTH2),
        oauth="google",
        password_label="应用专用密码",
        note="企业域名托管在 Google Workspace 时选择此项；管理员需允许 IMAP 与两步验证应用专用密码。",
        help_url="https://support.google.com/a/answer/9003945",
        webmail_url="https://mail.google.com/",
        max_attachment_mb=25,
        saves_sent_copy=True,
        custom_domain_only=True,
    ),
    Provider(
        id="outlook",
        name="Outlook.com / Hotmail",
        domains=_OUTLOOK_DOMAINS,
        imap=_server("outlook.office365.com", 993, "ssl"),
        smtp=_server("smtp.office365.com", 587, "starttls"),
        auth=(OAUTH2,),
        oauth="microsoft",
        password_label="密码",
        note="微软自 2024 年 9 月起不再允许 Outlook 个人邮箱使用密码登录，必须使用浏览器 OAuth 授权。",
        help_url="https://support.microsoft.com/office/c5d65390-9676-4763-b41f-d7986499a90d",
        webmail_url="https://outlook.live.com/",
        max_attachment_mb=25,
        saves_sent_copy=True,
    ),
    Provider(
        id="microsoft365",
        name="Microsoft 365（企业域名）",
        imap=_server("outlook.office365.com", 993, "ssl"),
        smtp=_server("smtp.office365.com", 587, "starttls"),
        auth=(OAUTH2,),
        oauth="microsoft",
        password_label="密码",
        note="Microsoft 365 企业邮箱需要 OAuth2；管理员还需在 Exchange 中启用 IMAP/SMTP 与 OAuth。",
        help_url="https://learn.microsoft.com/exchange/clients-and-mobile-in-exchange-online/",
        webmail_url="https://outlook.office.com/mail/",
        max_attachment_mb=25,
        saves_sent_copy=True,
        custom_domain_only=True,
    ),
    Provider(
        id="icloud",
        name="iCloud 邮件",
        domains=("icloud.com", "me.com", "mac.com"),
        imap=_server("imap.mail.me.com", 993, "ssl"),
        smtp=_server("smtp.mail.me.com", 587, "starttls"),
        password_label="App 专用密码",
        note="iCloud 需要在 appleid.apple.com 生成「App 专用密码」，不能使用 Apple ID 密码。",
        help_url="https://support.apple.com/zh-cn/102525",
        webmail_url="https://www.icloud.com/mail/",
        max_attachment_mb=20,
        saves_sent_copy=True,
    ),
    Provider(
        id="yahoo",
        name="Yahoo Mail",
        domains=_YAHOO_DOMAINS,
        imap=_server("imap.mail.yahoo.com", 993, "ssl"),
        smtp=_server("smtp.mail.yahoo.com", 465, "ssl"),
        password_label="应用密码",
        note="Yahoo 需要在账户安全设置中生成「应用密码」。",
        help_url="https://help.yahoo.com/kb/SLN15241.html",
        webmail_url="https://mail.yahoo.com/",
        max_attachment_mb=25,
        saves_sent_copy=True,
    ),
    Provider(
        id="aol",
        name="AOL Mail",
        domains=("aol.com", "aol.cn"),
        imap=_server("imap.aol.com", 993, "ssl"),
        smtp=_server("smtp.aol.com", 465, "ssl"),
        password_label="应用密码",
        note="AOL 需要生成应用密码后使用。",
        help_url="https://help.aol.com/",
        webmail_url="https://mail.aol.com/",
        max_attachment_mb=25,
        saves_sent_copy=True,
    ),
    Provider(
        id="zoho",
        name="Zoho Mail",
        domains=("zoho.com", "zohomail.com"),
        imap=_server("imap.zoho.com", 993, "ssl"),
        smtp=_server("smtp.zoho.com", 465, "ssl"),
        password_label="应用专用密码",
        note="Zoho 需要在账户安全设置中生成应用专用密码（开启两步验证后）。",
        help_url="https://www.zoho.com/mail/help/imap-access.html",
        webmail_url="https://mail.zoho.com/",
        max_attachment_mb=25,
    ),
    Provider(
        id="zoho_eu",
        name="Zoho Mail（欧洲）",
        domains=("zoho.eu", "zohomail.eu"),
        imap=_server("imap.zoho.eu", 993, "ssl"),
        smtp=_server("smtp.zoho.eu", 465, "ssl"),
        password_label="应用专用密码",
        note="欧洲数据中心的 Zoho 邮箱使用 zoho.eu 服务器。",
        help_url="https://www.zoho.com/mail/help/imap-access.html",
        webmail_url="https://mail.zoho.eu/",
        max_attachment_mb=25,
    ),
    Provider(
        id="zoho_cn",
        name="Zoho Mail（中国）",
        domains=("zoho.com.cn", "zohomail.cn"),
        imap=_server("imap.zoho.com.cn", 993, "ssl"),
        smtp=_server("smtp.zoho.com.cn", 465, "ssl"),
        password_label="应用专用密码",
        note="中国数据中心的 Zoho 邮箱使用 zoho.com.cn 服务器。",
        help_url="https://www.zoho.com.cn/mail/help/imap-access.html",
        webmail_url="https://mail.zoho.com.cn/",
        max_attachment_mb=25,
    ),
    Provider(
        id="yandex",
        name="Yandex Mail",
        domains=("yandex.com", "yandex.ru", "ya.ru", "yandex.by", "yandex.kz"),
        imap=_server("imap.yandex.com", 993, "ssl"),
        smtp=_server("smtp.yandex.com", 465, "ssl"),
        password_label="应用密码",
        note="Yandex 需要在「安全 → 应用密码」中创建专用密码，并允许 IMAP。",
        help_url="https://yandex.com/support/mail/mail-clients.html",
        webmail_url="https://mail.yandex.com/",
        max_attachment_mb=25,
    ),
    Provider(
        id="mailru",
        name="Mail.ru",
        domains=("mail.ru", "bk.ru", "inbox.ru", "list.ru", "internet.ru"),
        imap=_server("imap.mail.ru", 993, "ssl"),
        smtp=_server("smtp.mail.ru", 465, "ssl"),
        password_label="应用密码",
        note="Mail.ru 需要使用「外部应用密码」，可在账户安全设置中创建。",
        help_url="https://help.mail.ru/mail-help/mailer/popsmtp",
        webmail_url="https://e.mail.ru/",
        max_attachment_mb=25,
    ),
    Provider(
        id="gmx",
        name="GMX",
        domains=("gmx.net", "gmx.de", "gmx.at", "gmx.ch"),
        imap=_server("imap.gmx.net", 993, "ssl"),
        smtp=_server("smtp.gmx.net", 587, "starttls"),
        password_label="密码",
        note="GMX 需要在网页版设置中启用 IMAP/SMTP（POP3/IMAP 选项卡）。",
        help_url="https://support.gmx.com/pop-imap/imap/index.html",
        webmail_url="https://www.gmx.net/",
        max_attachment_mb=25,
    ),
    Provider(
        id="gmx_com",
        name="GMX（美国）",
        domains=("gmx.com",),
        imap=_server("imap.gmx.com", 993, "ssl"),
        smtp=_server("smtp.gmx.com", 587, "starttls"),
        password_label="密码",
        note="美国版 GMX 使用 gmx.com 服务器，需要在网页版设置中启用 IMAP/SMTP。",
        help_url="https://support.gmx.com/pop-imap/imap/index.html",
        webmail_url="https://www.gmx.com/",
        max_attachment_mb=25,
    ),
    Provider(
        id="webde",
        name="WEB.DE",
        domains=("web.de",),
        imap=_server("imap.web.de", 993, "ssl"),
        smtp=_server("smtp.web.de", 587, "starttls"),
        password_label="密码",
        note="WEB.DE 需要在网页版设置中启用 IMAP/SMTP。",
        help_url="https://hilfe.web.de/pop-imap/imap/index.html",
        webmail_url="https://web.de/",
        max_attachment_mb=25,
    ),
    Provider(
        id="fastmail",
        name="Fastmail",
        domains=("fastmail.com", "fastmail.fm", "messagingengine.com"),
        imap=_server("imap.fastmail.com", 993, "ssl"),
        smtp=_server("smtp.fastmail.com", 465, "ssl"),
        password_label="应用密码",
        note="Fastmail 需要创建应用密码，并确保账户允许 IMAP。",
        help_url="https://www.fastmail.help/hc/en-us/articles/1500000278342",
        webmail_url="https://app.fastmail.com/",
        max_attachment_mb=25,
    ),
    Provider(
        id="posteo",
        name="Posteo",
        domains=("posteo.de", "posteo.net"),
        imap=_server("imap.posteo.de", 993, "ssl"),
        smtp=_server("smtp.posteo.de", 465, "ssl"),
        password_label="密码",
        note="Posteo 默认启用 IMAP/SMTP，若开启了两步验证请使用应用密码。",
        help_url="https://posteo.de/en/help",
        webmail_url="https://posteo.de/",
        max_attachment_mb=25,
    ),
    Provider(
        id="mailboxorg",
        name="mailbox.org",
        domains=("mailbox.org",),
        imap=_server("imap.mailbox.org", 993, "ssl"),
        smtp=_server("smtp.mailbox.org", 465, "ssl"),
        password_label="密码",
        note="mailbox.org 默认启用 IMAP/SMTP；如启用了两步验证请使用应用密码。",
        help_url="https://kb.mailbox.org/en/",
        webmail_url="https://mailbox.org/",
        max_attachment_mb=25,
    ),
    Provider(
        id="disroot",
        name="Disroot",
        domains=("disroot.org",),
        imap=_server("imap.disroot.org", 993, "ssl"),
        smtp=_server("smtp.disroot.org", 465, "ssl"),
        password_label="密码",
        note="Disroot 使用标准 IMAP/SMTP，可以直接用账户密码登录。",
        help_url="https://disroot.org/en/services/email",
        webmail_url="https://mail.disroot.org/",
        max_attachment_mb=25,
    ),
    Provider(
        id="riseup",
        name="Riseup",
        domains=("riseup.net",),
        imap=_server("imap.riseup.net", 993, "ssl"),
        smtp=_server("smtp.riseup.net", 465, "ssl"),
        password_label="密码",
        note="Riseup 需要先在网页版启用 IMAP/SMTP。",
        help_url="https://support.riseup.net/",
        webmail_url="https://mail.riseup.net/",
        max_attachment_mb=25,
    ),
    # ------------------------------------------------------------- Europe ---
    Provider(
        id="orange",
        name="Orange Mail",
        domains=("orange.fr", "wanadoo.fr", "orange.com"),
        imap=_server("imap.orange.fr", 993, "ssl"),
        smtp=_server("smtp.orange.fr", 465, "ssl"),
        password_label="密码",
        note="Orange 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://assistance.orange.fr/",
        webmail_url="https://mail.orange.fr/",
        max_attachment_mb=25,
    ),
    Provider(
        id="laposte",
        name="La Poste",
        domains=("laposte.net",),
        imap=_server("imap.laposte.net", 993, "ssl"),
        smtp=_server("smtp.laposte.net", 465, "ssl"),
        password_label="密码",
        note="La Poste 需要在网页版启用 IMAP/SMTP。",
        help_url="https://www.laposte.net/accueil",
        webmail_url="https://www.laposte.net/",
        max_attachment_mb=25,
    ),
    Provider(
        id="free",
        name="Free (free.fr)",
        domains=("free.fr",),
        imap=_server("imap.free.fr", 993, "ssl"),
        smtp=_server("smtp.free.fr", 465, "ssl"),
        password_label="密码",
        note="Free 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://assistance.free.fr/",
        webmail_url="https://webmail.free.fr/",
        max_attachment_mb=25,
    ),
    Provider(
        id="seznam",
        name="Seznam Email",
        domains=("seznam.cz", "email.cz", "post.cz", "spoluzaci.cz"),
        imap=_server("imap.seznam.cz", 993, "ssl"),
        smtp=_server("smtp.seznam.cz", 465, "ssl"),
        password_label="密码",
        note="Seznam 需要在网页版设置中启用 IMAP/SMTP（部分账户需应用密码）。",
        help_url="https://napoveda.seznam.cz/",
        webmail_url="https://email.seznam.cz/",
        max_attachment_mb=25,
    ),
    Provider(
        id="wp",
        name="WP.pl",
        domains=("wp.pl",),
        imap=_server("imap.wp.pl", 993, "ssl"),
        smtp=_server("smtp.wp.pl", 465, "ssl"),
        password_label="密码",
        note="WP.pl 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://pomoc.wp.pl/",
        webmail_url="https://poczta.wp.pl/",
        max_attachment_mb=25,
    ),
    Provider(
        id="o2",
        name="O2.pl",
        domains=("o2.pl",),
        imap=_server("imap.o2.pl", 993, "ssl"),
        smtp=_server("smtp.o2.pl", 465, "ssl"),
        password_label="密码",
        note="O2.pl 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://pomoc.o2.pl/",
        webmail_url="https://poczta.o2.pl/",
        max_attachment_mb=25,
    ),
    Provider(
        id="interia",
        name="Interia",
        domains=("interia.pl", "interia.eu"),
        imap=_server("imap.interia.pl", 993, "ssl"),
        smtp=_server("smtp.interia.pl", 465, "ssl"),
        password_label="密码",
        note="Interia 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://pomoc.interia.pl/",
        webmail_url="https://poczta.interia.pl/",
        max_attachment_mb=25,
    ),
    Provider(
        id="onet",
        name="Onet",
        domains=("onet.pl", "onet.eu", "op.pl"),
        imap=_server("imap.poczta.onet.pl", 993, "ssl"),
        smtp=_server("smtp.poczta.onet.pl", 465, "ssl"),
        password_label="密码",
        note="Onet 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://pomoc.onet.pl/",
        webmail_url="https://poczta.onet.pl/",
        max_attachment_mb=25,
    ),
    Provider(
        id="rambler",
        name="Rambler",
        domains=("rambler.ru", "lenta.ru", "ro.ru"),
        imap=_server("imap.rambler.ru", 993, "ssl"),
        smtp=_server("smtp.rambler.ru", 465, "ssl"),
        password_label="密码",
        note="Rambler 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://help.rambler.ru/",
        webmail_url="https://mail.rambler.ru/",
        max_attachment_mb=25,
    ),
    Provider(
        id="ukrnet",
        name="Ukr.net",
        domains=("ukr.net",),
        imap=_server("imap.ukr.net", 993, "ssl"),
        smtp=_server("smtp.ukr.net", 465, "ssl"),
        password_label="密码",
        note="Ukr.net 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://mail.ukr.net/",
        webmail_url="https://mail.ukr.net/",
        max_attachment_mb=25,
    ),
    Provider(
        id="iua",
        name="I.ua",
        domains=("i.ua",),
        imap=_server("imap.i.ua", 993, "ssl"),
        smtp=_server("smtp.i.ua", 465, "ssl"),
        password_label="密码",
        note="I.ua 需要在网页版邮箱设置中启用 IMAP/SMTP。",
        help_url="https://i.ua/",
        webmail_url="https://i.ua/",
        max_attachment_mb=25,
    ),
    # ----------------------------------------------------------------- Asia ---
    Provider(
        id="naver",
        name="Naver Mail",
        domains=("naver.com",),
        imap=_server("imap.naver.com", 993, "ssl"),
        smtp=_server("smtp.naver.com", 587, "starttls"),
        password_label="密码",
        note="Naver 需要在网页版「环境设置 → POP3/IMAP 设置」中启用 IMAP/SMTP。",
        help_url="https://help.naver.com/",
        webmail_url="https://mail.naver.com/",
        max_attachment_mb=25,
    ),
    Provider(
        id="daum",
        name="Daum Mail",
        domains=("daum.net", "hanmail.net"),
        imap=_server("imap.daum.net", 993, "ssl"),
        smtp=_server("smtp.daum.net", 465, "ssl"),
        password_label="密码",
        note="Daum 需要在网页版设置中启用 IMAP/SMTP。",
        help_url="https://cs.daum.net/",
        webmail_url="https://mail.daum.net/",
        max_attachment_mb=25,
    ),
    # ------------------------------------------------------------------ ISP ---
    Provider(
        id="comcast",
        name="Xfinity / Comcast",
        domains=("comcast.net",),
        imap=_server("imap.comcast.net", 993, "ssl"),
        smtp=_server("smtp.comcast.net", 587, "starttls"),
        password_label="密码",
        note="Comcast 需要在账户设置中启用第三方客户端访问。",
        help_url="https://www.xfinity.com/support/articles/email-client-programs-with-xfinity-email",
        webmail_url="https://connect.xfinity.com/",
        max_attachment_mb=25,
    ),
    Provider(
        id="att",
        name="AT&T Mail",
        domains=("att.net", "sbcglobal.net", "bellsouth.net", "pacbell.net", "ameritech.net"),
        imap=_server("imap.mail.att.net", 993, "ssl"),
        smtp=_server("smtp.mail.att.net", 465, "ssl"),
        password_label="安全邮件密钥",
        note="AT&T 需要使用「安全邮件密钥」（Secure Mail Key），而不是账户密码。",
        help_url="https://www.att.com/support/article/email-support/KM1240308/",
        webmail_url="https://currently.att.yahoo.com/",
        max_attachment_mb=25,
    ),
    Provider(
        id="mailcom",
        name="mail.com",
        domains=("mail.com", "email.com", "usa.com", "post.com"),
        imap=_server("imap.mail.com", 993, "ssl"),
        smtp=_server("smtp.mail.com", 587, "starttls"),
        password_label="密码",
        note="mail.com 需要在网页版设置中启用 IMAP/SMTP。",
        help_url="https://support.mail.com/",
        webmail_url="https://www.mail.com/",
        max_attachment_mb=25,
    ),
    # --------------------------------------------------------------- Custom ---
    Provider(
        id="custom",
        name="自定义 IMAP / SMTP",
        imap=_server("", 993, "ssl"),
        smtp=_server("", 465, "ssl"),
        password_label="密码",
        note="请输入邮件服务商提供的 IMAP / SMTP 服务器、端口与加密方式。",
        max_attachment_mb=25,
        custom_domain_only=True,
    ),
)

PROVIDERS_BY_ID: dict[str, Provider] = {provider.id: provider for provider in PROVIDERS}


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #
def email_domain(address: str) -> str:
    text = (address or "").strip()
    if "@" not in text:
        return ""
    return text.rsplit("@", 1)[-1].strip().lower().strip(".")


def _match_domain(domain: str) -> Optional[Provider]:
    if not domain:
        return None
    # An exact match always wins, so "exmail.qq.com" is not treated as QQ Mail.
    for provider in PROVIDERS:
        if domain in {candidate.lower() for candidate in provider.domains}:
            return provider
    for provider in PROVIDERS:
        if provider.matches(domain):
            return provider
    return None


def provider_by_id(provider_id: str) -> Optional[Provider]:
    return PROVIDERS_BY_ID.get((provider_id or "").strip().lower())


def provider_for(email: str, provider_id: str = "") -> Provider:
    """Resolve the best :class:`Provider` for an address.

    An explicitly stored provider id wins (users can force Google/Microsoft for
    a custom domain); otherwise the domain table is consulted; finally a
    best-effort ``imap.<domain>`` guess is returned instead of raising.
    """
    forced = provider_by_id(provider_id)
    if forced is not None and forced.id != "custom":
        return forced
    domain = email_domain(email)
    found = _match_domain(domain)
    if found is not None:
        return found
    return guess_provider(domain, provider_id=provider_id)


def guess_provider(domain: str, provider_id: str = "") -> Provider:
    """A pessimistic, editable guess for unknown domains."""
    domain = (domain or "").strip().lower()
    host = domain or "example.com"
    guessed = Provider(
        id=provider_id or "custom",
        name="自动识别（未匹配服务商）",
        imap=_server(f"imap.{host}", 993, "ssl"),
        smtp=_server(f"smtp.{host}", 465, "ssl"),
        password_label="密码",
        note=(
            "未在内置服务商列表中找到这个域名，已按 imap./smtp. 规则猜测服务器。"
            "如无法连接，请在高级设置中填写服务商提供的地址。"
        ),
        max_attachment_mb=25,
        custom_domain_only=True,
    )
    return guessed


def with_servers(provider: Provider, imap: ServerSettings, smtp: ServerSettings) -> Provider:
    """Return a copy of ``provider`` with different endpoints (custom setups)."""
    return replace(provider, imap=imap, smtp=smtp)


def known_providers() -> list[Provider]:
    """Providers offered in the "service" picker, sorted by display name."""
    return sorted(
        (provider for provider in PROVIDERS if provider.id != "custom"),
        key=lambda item: item.name.casefold(),
    )


def provider_choices() -> list[tuple[str, str]]:
    """``(id, name)`` pairs for combo boxes, including the custom entry last."""
    choices = [(provider.id, provider.name) for provider in known_providers()]
    choices.append(("custom", PROVIDERS_BY_ID["custom"].name))
    return choices


def describe_account(account) -> Provider:
    """The provider that best describes an :class:`~qmaildesk.models.Account`."""
    return provider_for(getattr(account, "email", ""), getattr(account, "provider", ""))


def send_copy_default(provider: Provider) -> bool:
    """Whether the client should APPEND a copy after sending."""
    return not provider.saves_sent_copy


def merge_detected(provider: Provider, email: str) -> Provider:
    """Fill a placeholder host from the address domain when possible."""
    domain = email_domain(email)
    if not domain:
        return provider
    imap = provider.imap
    smtp = provider.smtp
    changed = False
    if not imap.host:
        imap = replace(imap, host=f"imap.{domain}")
        changed = True
    if not smtp.host:
        smtp = replace(smtp, host=f"smtp.{domain}")
        changed = True
    return replace(provider, imap=imap, smtp=smtp) if changed else provider


def iter_domains(providers: Iterable[Provider] = PROVIDERS) -> Iterable[tuple[str, str]]:
    for provider in providers:
        for domain in provider.domains:
            yield domain, provider.id


__all__ = [
    "AUTH_LABELS",
    "OAUTH2",
    "PASSWORD",
    "PROVIDERS",
    "PROVIDERS_BY_ID",
    "Provider",
    "describe_account",
    "email_domain",
    "guess_provider",
    "iter_domains",
    "known_providers",
    "merge_detected",
    "provider_by_id",
    "provider_choices",
    "provider_for",
    "send_copy_default",
    "with_servers",
]
