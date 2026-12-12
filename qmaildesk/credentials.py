"""Windows DPAPI helpers for storing mailbox credentials.

Most providers want an app-specific password or authorization code instead of
the account password; both are just as sensitive as a password, so they are
wrapped with the current Windows user's DPAPI key before they touch disk.
OAuth refresh bundles use the same slot.  On non-Windows systems this module
reports that secure storage is unavailable and the UI asks for the credential
again at startup.
"""

from __future__ import annotations

import base64
import ctypes
import logging
import sys
from ctypes import wintypes
from typing import Optional

LOG = logging.getLogger(__name__)

_PREFIX = "dpapi:"
_ENTROPY = b"QMailDesk|credential|v1"
_DESCRIPTION = "QMailDesk mailbox credential"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1

_DATA_BLOB: Optional[type] = None
_CRYPT32 = None
_KERNEL32 = None


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _load_windows_api() -> bool:
    global _DATA_BLOB, _CRYPT32, _KERNEL32
    if sys.platform != "win32":
        return False
    if _CRYPT32 is not None and _KERNEL32 is not None:
        return True
    try:
        _DATA_BLOB = _DataBlob
        _CRYPT32 = ctypes.WinDLL("crypt32", use_last_error=True)
        _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)

        blob_ptr = ctypes.POINTER(_DataBlob)
        _CRYPT32.CryptProtectData.argtypes = [
            blob_ptr,
            wintypes.LPCWSTR,
            blob_ptr,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            blob_ptr,
        ]
        _CRYPT32.CryptProtectData.restype = wintypes.BOOL
        _CRYPT32.CryptUnprotectData.argtypes = [
            blob_ptr,
            ctypes.POINTER(wintypes.LPWSTR),
            blob_ptr,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            blob_ptr,
        ]
        _CRYPT32.CryptUnprotectData.restype = wintypes.BOOL
        _KERNEL32.LocalFree.argtypes = [wintypes.HLOCAL]
        _KERNEL32.LocalFree.restype = wintypes.HLOCAL
        return True
    except Exception:  # pragma: no cover - only hit on odd Windows setups
        LOG.exception("Windows DPAPI is unavailable")
        _CRYPT32 = _KERNEL32 = None
        return False


def _blob_from_bytes(data: bytes):
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def _blob_to_bytes(blob: _DataBlob) -> bytes:
    if not blob.pbData or not blob.cbData:
        return b""
    return ctypes.string_at(blob.pbData, blob.cbData)


def available() -> bool:
    """True if secrets can be stored in a user-bound, encrypted form."""
    return _load_windows_api()


def security_note() -> str:
    if available():
        return "使用 Windows DPAPI 加密保存，仅当前 Windows 用户可解密"
    return "当前系统未提供安全凭据存储，将不会把授权码写入磁盘"


def protect(secret: str) -> Optional[str]:
    """Return an opaque token, or None when secure storage is unavailable."""
    if not secret:
        return ""
    if not _load_windows_api():
        return None
    try:
        data_in, keep_in = _blob_from_bytes(secret.encode("utf-8"))
        entropy, keep_entropy = _blob_from_bytes(_ENTROPY)
        data_out = _DataBlob()
        ok = _CRYPT32.CryptProtectData(
            ctypes.byref(data_in),
            _DESCRIPTION,
            ctypes.byref(entropy),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(data_out),
        )
        if not ok:
            LOG.warning("CryptProtectData failed: %s", ctypes.get_last_error())
            return None
        try:
            raw = _blob_to_bytes(data_out)
        finally:
            _KERNEL32.LocalFree(data_out.pbData)
        # Keep the input buffers alive until after the call.  Referencing them
        # here documents that intent for readers (and for linters).
        del keep_in, keep_entropy
        return _PREFIX + base64.b64encode(raw).decode("ascii")
    except Exception:
        LOG.exception("could not protect the authorization code")
        return None


def unprotect(token: Optional[str]) -> Optional[str]:
    """Decrypt a token produced by :func:`protect`; None on failure."""
    if not token:
        return None
    if not token.startswith(_PREFIX):
        return None
    if not _load_windows_api():
        return None
    try:
        raw = base64.b64decode(token[len(_PREFIX) :], validate=True)
    except Exception:
        LOG.warning("credential token is not valid base64")
        return None
    try:
        data_in, keep_in = _blob_from_bytes(raw)
        entropy, keep_entropy = _blob_from_bytes(_ENTROPY)
        data_out = _DataBlob()
        description = wintypes.LPWSTR()
        ok = _CRYPT32.CryptUnprotectData(
            ctypes.byref(data_in),
            ctypes.byref(description),
            ctypes.byref(entropy),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(data_out),
        )
        if not ok:
            LOG.info("CryptUnprotectData failed: %s", ctypes.get_last_error())
            return None
        try:
            secret = _blob_to_bytes(data_out).decode("utf-8")
        finally:
            _KERNEL32.LocalFree(data_out.pbData)
        if description:
            _KERNEL32.LocalFree(description)
        del keep_in, keep_entropy
        return secret
    except Exception:
        LOG.exception("could not unprotect the authorization code")
        return None
