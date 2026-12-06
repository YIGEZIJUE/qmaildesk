"""Optional server autodiscovery (Thunderbird / ISPDB style).

When an address does not match the built-in provider table we can still find
the right servers for many domains, because a lot of hosts publish either a
Thunderbird autoconfig document or an entry in the Mozilla ISPDB.

The lookup is opportunistic and bounded: HTTPS only, a few seconds, a size cap,
and any failure simply means "not discovered".  It runs from a worker thread so
the login dialog never blocks on DNS or a slow server.
"""

from __future__ import annotations

import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Optional

from .models import ServerSettings

LOG = logging.getLogger(__name__)

#: Keep the response small; real autoconfig documents are a few kilobytes.
MAX_BYTES = 512 * 1024
#: Total budget for the whole discovery, across candidate URLs.
DEFAULT_TIMEOUT = 7.0
_USER_AGENT = "QMailDesk autoconfig"


@dataclass(frozen=True)
class Discovery:
    imap: ServerSettings
    smtp: ServerSettings
    username: str
    source: str
    provider_name: str = ""


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _text(node: Optional[ET.Element]) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _child(node: ET.Element, name: str) -> Optional[ET.Element]:
    wanted = name.lower()
    for child in list(node):
        if _local_name(child.tag) == wanted:
            return child
    return None


def _children(node: ET.Element, name: str) -> list[ET.Element]:
    wanted = name.lower()
    return [child for child in list(node) if _local_name(child.tag) == wanted]


def _substitute(value: str, email: str) -> str:
    local, _, domain = email.partition("@")
    text = value or ""
    text = text.replace("%EMAILADDRESS%", email)
    text = text.replace("%EMAILLOCALPART%", local)
    text = text.replace("%EMAILDOMAIN%", domain)
    return text.strip()


def _security(value: str) -> str:
    text = (value or "").strip().lower()
    if text in {"ssl", "tls", "ssl/tls", "imaps", "smtps"}:
        return "ssl"
    if text in {"starttls", "start tls"}:
        return "starttls"
    if text in {"plain", "none", "clear"}:
        return "none"
    return "ssl"


def _parse_document(raw: bytes, email: str, source: str) -> Optional[Discovery]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        LOG.debug("autoconfig XML from %s is invalid: %s", source, exc)
        return None
    if _local_name(root.tag) != "clientconfig":
        LOG.debug("autoconfig document from %s has an unexpected root", source)
        return None
    provider_name = ""
    provider = _child(root, "emailProvider")
    if provider is not None:
        provider_name = _text(_child(provider, "displayName")) or _text(
            _child(provider, "domain")
        )
        servers = _children(provider, "incomingServer") + _children(
            provider, "outgoingServer"
        )
    else:
        servers = _children(root, "incomingServer") + _children(root, "outgoingServer")

    imap_node = smtp_node = None
    for server in servers:
        kind = (server.get("type") or "").strip().lower()
        if kind == "imap" and imap_node is None:
            imap_node = server
        elif kind == "smtp" and smtp_node is None:
            smtp_node = server
    if imap_node is None or smtp_node is None:
        return None

    def settings(node: ET.Element) -> Optional[tuple[ServerSettings, str]]:
        host = _text(_child(node, "hostname"))
        if not host:
            return None
        port_text = _text(_child(node, "port"))
        security = _security(_text(_child(node, "socketType")))
        try:
            port = int(port_text) if port_text else (993 if security == "ssl" else 587)
        except ValueError:
            port = 993 if security == "ssl" else 587
        username = _substitute(
            _text(_child(node, "username")) or "%EMAILADDRESS%", email
        )
        return ServerSettings(host, port, security), username

    imap_result = settings(imap_node)
    smtp_result = settings(smtp_node)
    if imap_result is None or smtp_result is None:
        return None
    imap, imap_user = imap_result
    smtp, smtp_user = smtp_result
    username = imap_user or smtp_user
    return Discovery(
        imap=imap,
        smtp=smtp,
        username=username,
        source=source,
        provider_name=provider_name,
    )


def candidate_urls(email: str) -> list[str]:
    local, _, domain = email.partition("@")
    domain = domain.strip().lower()
    if not domain:
        return []
    query = urllib.parse.quote(email)
    return [
        f"https://autoconfig.{domain}/mail/config-v1.1.xml?emailaddress={query}",
        f"https://{domain}/.well-known/autoconfig/mail/config-v1.1.xml?emailaddress={query}",
        f"https://autoconfig.thunderbird.net/v1.1/{urllib.parse.quote(domain)}",
    ]


def _fetch(url: str, deadline: float) -> Optional[bytes]:
    import time

    remaining = max(0.5, deadline - time.monotonic())
    request = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "application/xml,text/xml,*/*"},
    )
    try:
        with urllib.request.urlopen(request, timeout=remaining) as response:
            if response.status != 200:
                return None
            return response.read(MAX_BYTES + 1)[:MAX_BYTES]
    except (urllib.error.URLError, urllib.error.HTTPError, socket.timeout, TimeoutError):
        return None
    except (ValueError, OSError):
        return None


def discover(email: str, timeout: float = DEFAULT_TIMEOUT) -> Optional[Discovery]:
    """Try to find IMAP/SMTP settings for ``email``; never raises."""
    import time

    text = (email or "").strip()
    if "@" not in text:
        return None
    deadline = time.monotonic() + max(1.0, timeout)
    for url in candidate_urls(text):
        if time.monotonic() >= deadline:
            break
        raw = _fetch(url, deadline)
        if not raw:
            continue
        found = _parse_document(raw, text, url)
        if found is not None:
            LOG.info("autoconfig discovered %s via %s", text, url)
            return found
    return None


__all__ = ["Discovery", "candidate_urls", "discover"]
