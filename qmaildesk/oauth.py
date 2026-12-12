"""OAuth2 (XOAUTH2) support for IMAP and SMTP.

Most providers still accept a password or an app-specific password, but
Microsoft retired password login for Outlook.com in September 2024 and Google
recommends OAuth for third-party clients.  A desktop app cannot keep a client
secret confidential, so this module implements the standard public-client flow:

* authorization code grant
* PKCE (S256)
* loopback redirect (``http://127.0.0.1:<random port>/``)
* refresh tokens

The user supplies an OAuth client id (and, for Google, the client secret that
Google requires even for installed apps) in the login dialog or through the
environment.  Tokens are stored in the same encrypted slot as a password, as a
small JSON document, so the vault / DPAPI code does not need to change.

Nothing here opens a browser by itself: :func:`run_authorization` reports the
URL through a callback, which keeps the blocking network work testable.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import os
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable, Optional

LOG = logging.getLogger(__name__)

#: How long a browser authorization may take before we give up, in seconds.
DEFAULT_AUTH_TIMEOUT = 300

#: Tokens are refreshed when they expire within this window.
EXPIRY_MARGIN_SECONDS = 120


class OAuthError(RuntimeError):
    """Raised with a message that can be shown to the user directly."""


@dataclass(frozen=True)
class OAuthProvider:
    key: str
    name: str
    authorize_url: str
    token_url: str
    scope: str
    #: Extra query parameters for the authorization request.
    authorize_params: dict = field(default_factory=dict)
    #: "localhost" is required by Microsoft; Google accepts 127.0.0.1.
    loopback_host: str = "127.0.0.1"
    #: Path part of the loopback redirect.  Microsoft matches the bare
    #: ``http://localhost:<port>`` form, Google is happy with a trailing slash.
    redirect_path: str = "/"
    client_secret_required: bool = False
    console_url: str = ""

    @property
    def redirect_host(self) -> str:
        return self.loopback_host


OAUTH_PROVIDERS: dict[str, OAuthProvider] = {
    "google": OAuthProvider(
        key="google",
        name="Google",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scope="https://mail.google.com/",
        authorize_params={"access_type": "offline", "prompt": "consent"},
        # Google's desktop client type requires the (public) client secret.
        client_secret_required=True,
        console_url="https://console.cloud.google.com/apis/credentials",
    ),
    "microsoft": OAuthProvider(
        key="microsoft",
        name="Microsoft",
        authorize_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        scope=(
            "https://outlook.office.com/IMAP.AccessAsUser.All "
            "https://outlook.office.com/SMTP.Send "
            "offline_access openid profile email"
        ),
        authorize_params={"prompt": "select_account"},
        # Azure "Mobile and desktop applications" redirect URIs use localhost
        # and allow any port for the loopback flow.
        loopback_host="localhost",
        redirect_path="",
        console_url="https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
    ),
}

_ENV_NAMES = {
    "google": ("QMAILDESK_GOOGLE_CLIENT_ID", "QMAILDESK_GOOGLE_CLIENT_SECRET"),
    "microsoft": ("QMAILDESK_MICROSOFT_CLIENT_ID", "QMAILDESK_MICROSOFT_CLIENT_SECRET"),
}


def oauth_provider(key: str) -> Optional[OAuthProvider]:
    return OAUTH_PROVIDERS.get((key or "").strip().lower())


def default_client(key: str) -> tuple[str, str]:
    """Client id/secret baked into the environment, if the user set them."""
    names = _ENV_NAMES.get((key or "").lower())
    if not names:
        return "", ""
    return os.environ.get(names[0], "").strip(), os.environ.get(names[1], "").strip()


# --------------------------------------------------------------------------- #
# PKCE helpers
# --------------------------------------------------------------------------- #
def pkce_verifier() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(48)).decode("ascii").rstrip("=")


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256((verifier or "").encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def new_state() -> str:
    return secrets.token_urlsafe(24)


def build_authorize_url(
    provider: OAuthProvider,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    login_hint: str = "",
) -> str:
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": provider.scope,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    params.update(provider.authorize_params)
    if login_hint:
        params["login_hint"] = login_hint
    return provider.authorize_url + "?" + urllib.parse.urlencode(params)


# --------------------------------------------------------------------------- #
# Token bundle
# --------------------------------------------------------------------------- #
BUNDLE_VERSION = 1


def encode_bundle(
    provider_key: str,
    tokens: dict,
    client_id: str,
    client_secret: str = "",
) -> str:
    """Serialise everything needed for later refreshes into one string."""
    expires_in = tokens.get("expires_in")
    try:
        seconds = int(expires_in)
    except (TypeError, ValueError):
        seconds = 3600
    payload = {
        "kind": "oauth2",
        "v": BUNDLE_VERSION,
        "provider": provider_key,
        "client_id": client_id,
        "client_secret": client_secret,
        "access_token": tokens.get("access_token", ""),
        "refresh_token": tokens.get("refresh_token", ""),
        "expires_at": time.time() + max(60, seconds),
        "scope": tokens.get("scope", ""),
        "token_type": tokens.get("token_type", "Bearer"),
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def decode_bundle(secret: str) -> dict:
    """Parse a stored OAuth bundle.

    A plain string that is not JSON is treated as a legacy password and turned
    into a password-style bundle by the caller, so this raises on bad input.
    """
    text = (secret or "").strip()
    if not text:
        raise OAuthError("尚未完成浏览器授权，请重新登录。")
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise OAuthError("保存的授权信息已损坏，请重新登录。") from exc
    if not isinstance(payload, dict) or payload.get("kind") != "oauth2":
        raise OAuthError("保存的授权信息格式不正确，请重新登录。")
    return payload


def is_oauth_bundle(secret: str) -> bool:
    text = (secret or "").strip()
    if not text.startswith("{"):
        return False
    try:
        payload = json.loads(text)
    except ValueError:
        return False
    return isinstance(payload, dict) and payload.get("kind") == "oauth2"


def bundle_needs_refresh(bundle: dict, margin: int = EXPIRY_MARGIN_SECONDS) -> bool:
    try:
        expires_at = float(bundle.get("expires_at") or 0)
    except (TypeError, ValueError):
        return True
    return expires_at - margin <= time.time()


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def _post_form(url: str, data: dict, timeout: float = 25.0) -> dict:
    body = urllib.parse.urlencode(data).encode("ascii")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "QMailDesk",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(200_000)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw = exc.read(20_000)
            payload = json.loads(raw.decode("utf-8", "replace"))
            detail = str(
                payload.get("error_description")
                or payload.get("error")
                or payload
            )
        except Exception:  # noqa: BLE001 - best effort error text
            detail = ""
        raise OAuthError(_friendly_token_error(detail, exc.code)) from exc
    except urllib.error.URLError as exc:
        raise OAuthError(
            "无法连接授权服务器，请检查网络或代理设置后重试。"
        ) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise OAuthError("连接授权服务器超时，请稍后重试。") from exc
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise OAuthError("授权服务器返回了无法识别的响应。") from exc
    if not isinstance(payload, dict):
        raise OAuthError("授权服务器返回了无法识别的响应。")
    if payload.get("error"):
        raise OAuthError(
            _friendly_token_error(
                str(payload.get("error_description") or payload.get("error")), 0
            )
        )
    return payload


def _friendly_token_error(detail: str, status: int) -> str:
    text = (detail or "").strip()
    lowered = text.lower()
    if "invalid_grant" in lowered:
        return "授权已失效（可能已被撤销或过期），请重新使用浏览器登录。"
    if "invalid_client" in lowered:
        return (
            "OAuth 客户端 ID 或密钥无效。请确认使用「桌面应用 / 移动和桌面应用程序」"
            "类型的客户端，并允许回环地址重定向。"
        )
    if "redirect_uri" in lowered:
        return "OAuth 重定向地址不匹配，请检查客户端注册中的重定向配置。"
    if "unauthorized_client" in lowered:
        return "该 OAuth 客户端没有使用此授权方式的权限。"
    if "consent" in lowered or "access_denied" in lowered:
        return "授权被拒绝，或管理员未允许此应用访问邮箱。"
    if status:
        return f"授权服务器返回错误（HTTP {status}）：{text or '未知原因'}"
    return f"授权服务器返回错误：{text or '未知原因'}"


def exchange_code(
    provider: OAuthProvider,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    verifier: str,
) -> dict:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    if client_secret:
        data["client_secret"] = client_secret
    return _post_form(provider.token_url, data)


def refresh_access_token(
    provider_key: str,
    bundle: dict,
    timeout: float = 25.0,
) -> dict:
    provider = oauth_provider(provider_key) or oauth_provider(bundle.get("provider", ""))
    if provider is None:
        raise OAuthError("未知的 OAuth 服务商。")
    refresh_token = str(bundle.get("refresh_token") or "")
    if not refresh_token:
        raise OAuthError("授权已过期且没有刷新令牌，请重新使用浏览器登录。")
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": str(bundle.get("client_id") or ""),
    }
    client_secret = str(bundle.get("client_secret") or "")
    if client_secret:
        data["client_secret"] = client_secret
    payload = _post_form(provider.token_url, data, timeout=timeout)
    if not payload.get("refresh_token"):
        # Providers may or may not rotate refresh tokens.
        payload["refresh_token"] = refresh_token
    return payload


def access_token_from_secret(
    secret: str,
    timeout: float = 25.0,
) -> str:
    """Return a valid access token, refreshing it when needed."""
    token, _updated = token_and_bundle(secret, timeout=timeout)
    return token


def token_and_bundle(secret: str, timeout: float = 25.0) -> tuple[str, str]:
    """Return ``(access_token, bundle)``, refreshing the bundle if required.

    The second value is a new encrypted-slot payload that rotates the refresh
    token when the provider does; callers should persist it when it differs.
    """
    bundle = decode_bundle(secret)
    token = str(bundle.get("access_token") or "")
    if token and not bundle_needs_refresh(bundle):
        return token, secret
    payload = refresh_access_token(
        str(bundle.get("provider") or ""), bundle, timeout=timeout
    )
    token = str(payload.get("access_token") or "")
    if not token:
        raise OAuthError("授权服务器没有返回访问令牌，请重新登录。")
    return token, update_bundle_after_refresh(secret, payload)


def update_bundle_after_refresh(secret: str, payload: dict) -> str:
    bundle = decode_bundle(secret)
    bundle["access_token"] = str(payload.get("access_token") or bundle.get("access_token") or "")
    if payload.get("refresh_token"):
        bundle["refresh_token"] = str(payload["refresh_token"])
    expires_in = payload.get("expires_in")
    try:
        seconds = int(expires_in)
    except (TypeError, ValueError):
        seconds = 3600
    bundle["expires_at"] = time.time() + max(60, seconds)
    if payload.get("scope"):
        bundle["scope"] = str(payload["scope"])
    return json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))


# --------------------------------------------------------------------------- #
# XOAUTH2 SASL strings
# --------------------------------------------------------------------------- #
def xoauth2_string(username: str, access_token: str) -> str:
    return f"user={username}\x01auth=Bearer {access_token}\x01\x01"


class XOAuth2Authenticator:
    """Callable used by imaplib.authenticate / smtplib.auth.

    The first call returns the initial response; a second call (a server
    challenge, which usually carries the error JSON) answers with an empty
    string so the client aborts cleanly instead of looping.
    """

    def __init__(self, username: str, access_token: str):
        self._payload = xoauth2_string(username, access_token).encode("utf-8")
        self._sent = False

    def __call__(self, challenge: Optional[bytes] = None):
        if self._sent:
            return b"" if isinstance(challenge, (bytes, type(None))) else ""
        self._sent = True
        return self._payload


class SmtpXOAuth2:
    """Same idea for smtplib, which expects text and a challenge argument."""

    def __init__(self, username: str, access_token: str):
        self._payload = xoauth2_string(username, access_token)
        self._sent = False

    def __call__(self, challenge: Optional[bytes] = None) -> str:
        if self._sent:
            return ""
        self._sent = True
        return self._payload


# --------------------------------------------------------------------------- #
# Loopback callback server
# --------------------------------------------------------------------------- #
class CallbackServer:
    """A one-shot loopback HTTP server that captures the authorization code."""

    def __init__(self, host: str = "127.0.0.1", path: str = "/"):
        self.host = host
        self.path = path or "/"
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._result: Optional[tuple[str, str, str, str]] = None
        self._event = threading.Event()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ server
    def start(self) -> str:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                parsed = urllib.parse.urlsplit(self.path)
                params = urllib.parse.parse_qs(parsed.query)
                if parsed.path not in {owner.path, owner.path.rstrip("/") or "/"}:
                    self.send_error(404, "Not found")
                    return
                error = (params.get("error") or [""])[0]
                description = (params.get("error_description") or [""])[0]
                code = (params.get("code") or [""])[0]
                state = (params.get("state") or [""])[0]
                owner._deliver(code, error, description, state)
                body = _result_page(error, description, code)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, format, *args) -> None:  # noqa: A002
                LOG.debug("oauth callback: " + format, *args)

        server = HTTPServer((self.host, 0), Handler)
        server.timeout = 0.5
        self._server = server
        self._thread = threading.Thread(
            target=self._serve, name="qmaildesk-oauth", daemon=True
        )
        self._thread.start()
        port = server.server_address[1]
        return f"http://{self.host}:{port}{self.path}"

    def _serve(self) -> None:
        server = self._server
        while server is not None and not self._event.is_set():
            try:
                server.handle_request()
            except OSError:
                break
            except Exception:  # noqa: BLE001 - never kill the thread silently
                LOG.debug("oauth callback server error", exc_info=True)
                break

    def _deliver(self, code: str, error: str, description: str, state: str) -> None:
        with self._lock:
            if self._result is not None:
                return
            self._result = (code, error, description, state)
        self._event.set()

    # ------------------------------------------------------------------- result
    def wait(
        self,
        timeout: float = DEFAULT_AUTH_TIMEOUT,
        cancel: Optional[threading.Event] = None,
    ) -> tuple[str, str]:
        deadline = time.time() + max(1.0, timeout)
        while not self._event.is_set() and time.time() < deadline:
            if cancel is not None and cancel.is_set():
                raise OAuthError("授权已取消。")
            self._event.wait(0.2)
        if cancel is not None and cancel.is_set() and not self._event.is_set():
            raise OAuthError("授权已取消。")
        with self._lock:
            result = self._result
        if result is None:
            raise OAuthError("浏览器授权超时（{} 秒），请重试。".format(int(timeout)))
        code, error, description, state = result
        if error:
            if error == "access_denied":
                raise OAuthError("授权被取消或拒绝，请重新登录并在浏览器中允许访问。")
            raise OAuthError(
                f"浏览器授权失败：{error}"
                + (f"（{description}）" if description else "")
            )
        if not code:
            raise OAuthError("浏览器没有返回授权码，请重试。")
        return code, state

    def stop(self) -> None:
        self._event.set()
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.server_close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(2.5)
        self._thread = None


def _result_page(error: str, description: str, code: str) -> bytes:
    if error:
        title = "授权未完成"
        detail = html.escape(description or error)
        accent = "#D9534F"
    else:
        title = "授权成功"
        detail = "可以关闭此页面并返回 QMailDesk。" if code else "正在返回客户端…"
        accent = "#2E9E6B"
    page = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(title)} · QMailDesk</title>
<style>
body {{ margin:0; min-height:100vh; display:flex; align-items:center;
       justify-content:center; background:#0B1B2B; color:#E8F1F8;
       font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei UI",sans-serif; }}
.card {{ max-width:420px; padding:40px 44px; text-align:center; }}
.dot {{ width:54px;height:54px;border-radius:50%;margin:0 auto 22px;
        background:{accent}; display:flex;align-items:center;justify-content:center;
        font-size:28px;color:#fff; }}
h1 {{ font-size:20px; margin:0 0 10px; }}
p {{ color:#9FB6C9; font-size:14px; line-height:1.7; margin:0; }}
</style></head><body><div class="card">
<div class="dot">{"!" if error else "✓"}</div>
<h1>{html.escape(title)}</h1><p>{detail}</p>
</div></body></html>"""
    return page.encode("utf-8")


# --------------------------------------------------------------------------- #
# High level flow
# --------------------------------------------------------------------------- #
def run_authorization(
    provider: OAuthProvider,
    client_id: str,
    client_secret: str,
    login_hint: str = "",
    timeout: float = DEFAULT_AUTH_TIMEOUT,
    on_url: Optional[Callable[[str], None]] = None,
    cancel: Optional[threading.Event] = None,
) -> str:
    """Run the full browser flow and return an encrypted-slot bundle string."""
    if not (client_id or "").strip():
        raise OAuthError(
            f"{provider.name} 的浏览器登录需要一个 OAuth 客户端 ID，"
            "请先在登录窗口中填写。"
        )
    if provider.client_secret_required and not (client_secret or "").strip():
        raise OAuthError(
            f"{provider.name} 的桌面客户端授权还需要 OAuth 客户端密钥，"
            "请在登录窗口中一并填写。"
        )
    server = CallbackServer(host=provider.redirect_host, path=provider.redirect_path)
    redirect_uri = server.start()
    verifier = pkce_verifier()
    state = new_state()
    try:
        url = build_authorize_url(
            provider,
            client_id.strip(),
            redirect_uri,
            state,
            pkce_challenge(verifier),
            login_hint=login_hint,
        )
        if on_url is not None:
            on_url(url)
        code, returned_state = server.wait(timeout, cancel=cancel)
        if returned_state and returned_state != state:
            raise OAuthError("授权回调的 state 不匹配，请重试。")
        tokens = exchange_code(
            provider,
            client_id.strip(),
            (client_secret or "").strip(),
            code,
            redirect_uri,
            verifier,
        )
    finally:
        server.stop()
    if cancel is not None and cancel.is_set():
        raise OAuthError("授权已取消。")
    return encode_bundle(
        provider.key, tokens, client_id.strip(), (client_secret or "").strip()
    )


__all__ = [
    "CallbackServer",
    "DEFAULT_AUTH_TIMEOUT",
    "OAUTH_PROVIDERS",
    "OAuthError",
    "OAuthProvider",
    "SmtpXOAuth2",
    "XOAuth2Authenticator",
    "access_token_from_secret",
    "build_authorize_url",
    "bundle_needs_refresh",
    "decode_bundle",
    "default_client",
    "encode_bundle",
    "exchange_code",
    "is_oauth_bundle",
    "new_state",
    "oauth_provider",
    "pkce_challenge",
    "pkce_verifier",
    "refresh_access_token",
    "run_authorization",
    "token_and_bundle",
    "update_bundle_after_refresh",
    "xoauth2_string",
]
