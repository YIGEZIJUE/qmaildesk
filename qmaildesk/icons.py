"""Crisp line icons rendered from inline SVG (no external image dependency)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_ICONS = {
    "compose": '<path d="M4 20h4L19.2 8.8a2.2 2.2 0 0 0-3.1-3.1L5 16.8 4 20z"/><path d="M13.8 7.5l2.7 2.7"/>',
    "search": '<circle cx="10.8" cy="10.8" r="6.6"/><path d="M15.7 15.7L20 20"/>',
    "refresh": '<path d="M20 11a8 8 0 1 1-2.4-5.7"/><path d="M20 4.5V10h-5.5"/>',
    "reply": '<path d="M10 8L4 13.2l6 5.2"/><path d="M4 13.2h8.6c4.4 0 7.4 2.4 7.4 6.8"/>',
    "reply-all": '<path d="M8.5 8L3 13l5.5 5"/><path d="M15 8l-5.5 5 5.5 5"/><path d="M3 13h9.4c4.2 0 7.6 2.2 8.1 6"/>',
    "forward": '<path d="M14 8l6 5.2-6 5.2"/><path d="M20 13.2h-8.6C7 13.2 4 15.6 4 20"/>',
    "star": '<path d="M12 3.6l2.55 5.18 5.72.84-4.14 4.03.98 5.7L12 16.68l-5.11 2.67.98-5.7L3.73 9.62l5.72-.84L12 3.6z"/>',
    "star-filled": '<path d="M12 3.6l2.55 5.18 5.72.84-4.14 4.03.98 5.7L12 16.68l-5.11 2.67.98-5.7L3.73 9.62l5.72-.84L12 3.6z" fill="{color}" stroke="{color}"/>',
    "trash": '<path d="M4.5 7h15"/><path d="M9 7V4.8h6V7"/><path d="M6.3 7l.9 12.2h9.6L17.7 7"/><path d="M10 10.5v5.5M14 10.5v5.5"/>',
    "more": '<circle cx="5.5" cy="12" r="1.3" fill="{color}" stroke="none"/><circle cx="12" cy="12" r="1.3" fill="{color}" stroke="none"/><circle cx="18.5" cy="12" r="1.3" fill="{color}" stroke="none"/>',
    "paperclip": '<path d="M20 11.5l-7.8 7.8a4.3 4.3 0 0 1-6.1-6.1l8-8a2.9 2.9 0 0 1 4.1 4.1l-7.9 8a1.5 1.5 0 0 1-2.1-2.1l7.2-7.2"/>',
    "download": '<path d="M12 4v11"/><path d="M7.5 10.8L12 15.3l4.5-4.5"/><path d="M4.5 19.5h15"/>',
    "settings": '<path d="M4 7h10M18 7h2"/><circle cx="16" cy="7" r="2"/><path d="M4 17h2M10 17h10"/><circle cx="8" cy="17" r="2"/>',
    "chevron-down": '<path d="M6 9l6 6 6-6"/>',
    "chevron-left": '<path d="M15 5l-6 7 6 7"/>',
    "inbox": '<path d="M4 5.5h16v13H4z"/><path d="M4 13h4.2l1.6 2.4h4.4l1.6-2.4H20"/>',
    "sent": '<path d="M21 3.7L3.8 10.4l6.1 2.1 2.2 6.1L21 3.7z"/><path d="M9.9 12.5l5.5-5.4"/>',
    "drafts": '<path d="M6 3.8h8l4 4v12.4H6z"/><path d="M14 3.8v4h4"/><path d="M9 12h6M9 15.5h6"/>',
    "spam": '<path d="M12 3.5l8 3v5.2c0 4.2-3.2 7.5-8 8.8-4.8-1.3-8-4.6-8-8.8V6.5l8-3z"/><path d="M12 8v4.5M12 15.6v.2"/>',
    "archive": '<path d="M4 4.5h16v4H4z"/><path d="M5.5 8.5v11h13v-11"/><path d="M9.5 12.5h5"/>',
    "mail": '<rect x="3.2" y="5.2" width="17.6" height="13.6" rx="2.2"/><path d="M4.2 7l7.8 5.8L19.8 7"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "check": '<path d="M5 12.6l4.4 4.4L19 7.5"/>',
    "external": '<path d="M13 4h7v7"/><path d="M20 4l-9 9"/><path d="M18 14v5.5H4.5V6H10"/>',
    "lock": '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8.2 10V7.8a3.8 3.8 0 0 1 7.6 0V10"/><path d="M12 14v2.5"/>',
    "key": '<circle cx="8" cy="12" r="4"/><path d="M12 12h8M17 12v3M20 12v2"/>',
    "shield": '<path d="M12 3.5l8 3v5.2c0 4.2-3.2 7.5-8 8.8-4.8-1.3-8-4.6-8-8.8V6.5l8-3z"/><path d="M8.8 12.2l2.1 2.1 4.4-4.5"/>',
    "account": '<circle cx="12" cy="8" r="3.6"/><path d="M4.8 20c.7-4 3.5-6.2 7.2-6.2S18.5 16 19.2 20"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "image": '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><circle cx="9" cy="10" r="1.7"/><path d="M4.5 17l5-5 3.4 3.4 2.4-2.4 4.2 4.2"/>',
    "warning": '<path d="M12 3.5L21 20H3L12 3.5z"/><path d="M12 9v4.5M12 17v.2"/>',
    "log-out": '<path d="M14 4.5H5v15h9"/><path d="M10.5 12h10M17.5 8.5L21 12l-3.5 3.5"/>',
    "folder": '<path d="M3.5 6.5h6l2 2h9v11h-17z"/>',
    "bold": '<path d="M7 4.5h6a4 4 0 0 1 0 8H7zM7 12.5h6.8a4 4 0 0 1 0 8H7z"/>',
    "italic": '<path d="M10 4.5h8M6 19.5h8M14 4.5l-4 15"/>',
    "underline": '<path d="M7 4.5v7a5 5 0 0 0 10 0v-7M5 20h14"/>',
    "list-bullet": '<path d="M9 6h11M9 12h11M9 18h11"/><circle cx="4.6" cy="6" r="1" fill="{color}" stroke="none"/><circle cx="4.6" cy="12" r="1" fill="{color}" stroke="none"/><circle cx="4.6" cy="18" r="1" fill="{color}" stroke="none"/>',
    "list-number": '<path d="M10 6h10M10 12h10M10 18h10M4 5h1v3M3.5 8h2M3.7 12.3c0-1.2 2.1-1.2 2.1 0 0 .8-2.1 1.6-2.1 3.2h2.2M3.5 17.2c.4-.6 2.6-.7 2.6.7 0 1-1.5 1-1.6 1 .1 0 1.8 0 1.8 1.1 0 1.4-2.5 1.3-2.8.5"/>',
    "eraser": '<path d="M4 16.5L13.5 7a2 2 0 0 1 2.8 0l2.2 2.2a2 2 0 0 1 0 2.8L10 20H6.5L4 17.5z"/><path d="M11 9.5l5.5 5.5M10 20h10"/>',
    "send": '<path d="M21 3.7L3.8 10.4l6.1 2.1 2.2 6.1L21 3.7z"/><path d="M9.9 12.5l5.5-5.4"/>',
    "wifi-off": '<path d="M2.5 8.5C5 6.3 8.3 5 12 5c1.3 0 2.6.2 3.8.5M2.5 12.5c1.5-1.2 3.2-2 5.1-2.4M14.4 10.1c2.6.3 5 1.2 7.1 2.4M8.5 16.2c2.2-1.5 4.8-1.6 7 0M12 19.5v.2M3 3l18 18"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5.4l3.4 2"/>',
}


def _svg(name: str, color: str, background: str | None = None) -> bytes:
    template = _ICONS.get(name, _ICONS["mail"])
    body = template.replace("{color}", color)
    bg = ""
    if background:
        bg = (
            f'<rect x="1" y="1" width="22" height="22" rx="6" '
            f'fill="{background}" stroke="none"/>'
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f"{bg}{body}</svg>"
    ).encode("utf-8")


def render_pixmap(
    name: str, color: str, size: int = 20, background: str | None = None
) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(_svg(name, color, background)))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


@lru_cache(maxsize=512)
def icon(name: str, color: str = "#3E5063", size: int = 20) -> QIcon:
    result = QIcon()
    for scale in (1, 2):
        pixmap = render_pixmap(name, color, size * scale)
        pixmap.setDevicePixelRatio(scale)
        result.addPixmap(pixmap)
    return result


def colored_icon(name: str, color: str, size: int = 20) -> QIcon:
    return icon(name, color, size)


_LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
<defs>
  <linearGradient id="g" x1="10" y1="8" x2="118" y2="122" gradientUnits="userSpaceOnUse">
    <stop stop-color="#2F9BFA"/>
    <stop offset="0.55" stop-color="#1576D8"/>
    <stop offset="1" stop-color="#0B4FA8"/>
  </linearGradient>
  <linearGradient id="shine" x1="30" y1="20" x2="95" y2="105" gradientUnits="userSpaceOnUse">
    <stop stop-color="#FFFFFF" stop-opacity="0.30"/>
    <stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/>
  </linearGradient>
</defs>
<rect x="4" y="4" width="120" height="120" rx="31" fill="url(#g)"/>
<rect x="4" y="4" width="120" height="120" rx="31" fill="url(#shine)"/>
<path d="M31 47h66a7 7 0 0 1 7 7v28a7 7 0 0 1-7 7H31a7 7 0 0 1-7-7V54a7 7 0 0 1 7-7z"
      fill="none" stroke="#FFFFFF" stroke-width="5.5" stroke-linejoin="round"/>
<path d="M27 51l37 27 37-27" fill="none" stroke="#FFFFFF" stroke-width="5.5"
      stroke-linecap="round" stroke-linejoin="round"/>
<circle cx="95" cy="94" r="16" fill="#63C8FF"/>
<circle cx="95" cy="94" r="16" fill="none" stroke="#FFFFFF" stroke-width="4"/>
<path d="M95 87v10M92 91l3-4 3 4" fill="none" stroke="#FFFFFF" stroke-width="3"
      stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""


def logo_bytes() -> bytes:
    return _LOGO_SVG.encode("utf-8")


@lru_cache(maxsize=16)
def logo_pixmap(size: int = 40) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(logo_bytes()))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        result.addPixmap(logo_pixmap(size))
    return result


def write_asset_logo(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_LOGO_SVG, encoding="utf-8")
