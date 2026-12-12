"""Portable, password-encrypted credential vault.

The desktop build keeps authorization codes in Windows DPAPI.  A USB-stick
build must be able to decrypt them on another machine, so credentials are
instead stored in a small vault next to the executable, encrypted with a key
derived from a user-chosen portable password.

Format (JSON container): scrypt -> AES-256-GCM.  The password is never stored.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

LOG = logging.getLogger(__name__)

VAULT_FORMAT = "qmaildesk-portable-vault"
PAYLOAD_FORMAT = "qmaildesk-portable-secrets"
VAULT_VERSION = 1
AAD = b"QMailDesk portable vault v1"
KEY_BYTES = 32
SALT_BYTES = 16
NONCE_BYTES = 12
KDF_N = 2**15
KDF_R = 8
KDF_P = 1
KDF_MAXMEM = 128 * 1024 * 1024
MIN_PASSWORD_LENGTH = 8
MAX_VAULT_BYTES = 2 * 1024 * 1024


class VaultError(RuntimeError):
    pass


class VaultAuthError(VaultError):
    """Wrong password, or a vault whose authentication tag was damaged."""


class VaultCorruptError(VaultError):
    pass


class VaultLockedError(VaultError):
    pass


def validate_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"便携密码至少需要 {MIN_PASSWORD_LENGTH} 个字符。")
    if not password.strip():
        raise ValueError("便携密码不能全部是空白字符。")


def _b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64d(value) -> bytes:
    if not isinstance(value, str):
        raise VaultCorruptError("保险库数据不完整。")
    try:
        return base64.b64decode(value, validate=True)
    except Exception as exc:
        raise VaultCorruptError("保险库数据已损坏。") from exc


def _derive_key(
    password: str,
    salt: bytes,
    n: int = KDF_N,
    r: int = KDF_R,
    p: int = KDF_P,
) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=int(n),
        r=int(r),
        p=int(p),
        dklen=KEY_BYTES,
        maxmem=KDF_MAXMEM,
    )


class PortableVault:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._key: Optional[bytes] = None
        self._salt: Optional[bytes] = None
        self._kdf_n = KDF_N
        self._kdf_r = KDF_R
        self._kdf_p = KDF_P
        self._secrets: dict[str, str] = {}

    # ------------------------------------------------------------------ status
    @property
    def unlocked(self) -> bool:
        return self._key is not None

    @classmethod
    def exists(cls, path: Path | str) -> bool:
        return Path(path).is_file()

    # ---------------------------------------------------------------- lifecycle
    @classmethod
    def create(
        cls,
        path: Path | str,
        password: str,
        secrets: Optional[dict[str, str]] = None,
    ) -> "PortableVault":
        validate_password(password)
        target = Path(path)
        if target.exists():
            raise VaultError("便携保险库已经存在。")
        vault = cls(target)
        vault._salt = os.urandom(SALT_BYTES)
        vault._kdf_n, vault._kdf_r, vault._kdf_p = KDF_N, KDF_R, KDF_P
        vault._key = _derive_key(
            password, vault._salt, vault._kdf_n, vault._kdf_r, vault._kdf_p
        )
        vault._secrets = {
            str(key).casefold(): str(value)
            for key, value in (secrets or {}).items()
            if value
        }
        vault.save()
        return vault

    @classmethod
    def open(cls, path: Path | str, password: str) -> "PortableVault":
        target = Path(path)
        if not target.exists():
            raise VaultError("便携保险库不存在。")
        try:
            if target.stat().st_size > MAX_VAULT_BYTES:
                raise VaultCorruptError("便携保险库文件异常过大。")
            raw = json.loads(target.read_text(encoding="utf-8"))
        except VaultError:
            raise
        except (OSError, UnicodeError, ValueError) as exc:
            raise VaultCorruptError("无法读取便携保险库。") from exc
        if not isinstance(raw, dict) or raw.get("format") != VAULT_FORMAT:
            raise VaultCorruptError("这不是 QMailDesk 的便携保险库。")
        try:
            version = int(raw.get("version") or 0)
        except (TypeError, ValueError):
            version = 0
        if version != VAULT_VERSION:
            raise VaultCorruptError("便携保险库版本不受支持。")
        kdf = raw.get("kdf") or {}
        if not isinstance(kdf, dict) or kdf.get("name") != "scrypt":
            raise VaultCorruptError("便携保险库的密钥派生参数无效。")
        try:
            n = int(kdf.get("n"))
            r = int(kdf.get("r"))
            p = int(kdf.get("p"))
            salt = _b64d(kdf.get("salt"))
            nonce = _b64d(raw.get("nonce"))
            ciphertext = _b64d(raw.get("ciphertext"))
        except (TypeError, ValueError) as exc:
            raise VaultCorruptError("便携保险库的加密参数无效。") from exc
        # Do not let a tampered file make the unlock path impossibly expensive.
        if not (
            2**12 <= n <= 2**18
            and 1 <= r <= 16
            and 1 <= p <= 8
            and len(salt) >= 8
            and len(nonce) == NONCE_BYTES
            and len(ciphertext) > 16
        ):
            raise VaultCorruptError("便携保险库的加密参数超出安全范围。")
        try:
            key = _derive_key(password, salt, n, r, p)
        except (ValueError, MemoryError) as exc:
            raise VaultError("计算便携密码的加密密钥失败。") from exc
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, AAD)
        except InvalidTag as exc:
            raise VaultAuthError("密码不正确，或保险库文件已损坏。") from exc
        except Exception as exc:
            raise VaultCorruptError("无法解密便携保险库。") from exc
        try:
            payload = json.loads(plaintext.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise VaultCorruptError("保险库内容格式无效。") from exc
        if (
            not isinstance(payload, dict)
            or payload.get("format") != PAYLOAD_FORMAT
            or not isinstance(payload.get("secrets"), dict)
        ):
            raise VaultCorruptError("保险库内容格式无效。")
        secrets: dict[str, str] = {}
        for email, secret in payload["secrets"].items():
            if isinstance(email, str) and isinstance(secret, str) and secret:
                secrets[email.casefold()] = secret
        vault = cls(target)
        vault._key = key
        vault._salt = salt
        vault._kdf_n, vault._kdf_r, vault._kdf_p = n, r, p
        vault._secrets = secrets
        return vault

    def lock(self) -> None:
        self._key = None
        self._salt = None
        self._secrets.clear()

    # ---------------------------------------------------------------- secrets
    def _require_unlocked(self) -> None:
        if not self.unlocked or self._key is None or self._salt is None:
            raise VaultLockedError("便携保险库尚未解锁。")

    def get_secret(self, email: str) -> Optional[str]:
        self._require_unlocked()
        return self._secrets.get((email or "").casefold())

    def has_secret(self, email: str) -> bool:
        self._require_unlocked()
        return bool(self._secrets.get((email or "").casefold()))

    def set_secret(self, email: str, secret: str) -> None:
        self._require_unlocked()
        key = (email or "").strip().casefold()
        if not key or not secret:
            raise ValueError("账户或授权码为空。")
        self._secrets[key] = str(secret)
        self.save()

    def remove_secret(self, email: str) -> None:
        self._require_unlocked()
        key = (email or "").strip().casefold()
        if key in self._secrets:
            del self._secrets[key]
            self.save()

    def count(self) -> int:
        self._require_unlocked()
        return len(self._secrets)

    def clear_secrets(self) -> None:
        self._require_unlocked()
        if self._secrets:
            self._secrets.clear()
            self.save()

    # ------------------------------------------------------------------- save
    def save(self) -> None:
        self._require_unlocked()
        payload = {
            "format": PAYLOAD_FORMAT,
            "version": VAULT_VERSION,
            "secrets": dict(self._secrets),
        }
        plaintext = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(self._key).encrypt(nonce, plaintext, AAD)
        metadata = {
            "format": VAULT_FORMAT,
            "version": VAULT_VERSION,
            "kdf": {
                "name": "scrypt",
                "n": self._kdf_n,
                "r": self._kdf_r,
                "p": self._kdf_p,
                "salt": _b64e(self._salt),
            },
            "cipher": "AES-256-GCM",
            "nonce": _b64e(nonce),
            "ciphertext": _b64e(ciphertext),
            "updated_at": int(time.time()),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = ""
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix="vault-", suffix=".tmp", dir=str(self.path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(metadata, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
            if os.name != "nt":
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
        except OSError as exc:
            if temp_name:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
            raise VaultError(f"无法写入便携保险库：{exc}") from exc

    def change_password(self, new_password: str) -> None:
        self._require_unlocked()
        validate_password(new_password)
        new_salt = os.urandom(SALT_BYTES)
        new_key = _derive_key(new_password, new_salt, KDF_N, KDF_R, KDF_P)
        old_key, old_salt = self._key, self._salt
        old_n, old_r, old_p = self._kdf_n, self._kdf_r, self._kdf_p
        self._key = new_key
        self._salt = new_salt
        self._kdf_n, self._kdf_r, self._kdf_p = KDF_N, KDF_R, KDF_P
        try:
            self.save()
        except Exception:
            self._key = old_key
            self._salt = old_salt
            self._kdf_n, self._kdf_r, self._kdf_p = old_n, old_r, old_p
            raise


def reset_vault_file(path: Path | str) -> None:
    """Remove a vault after the user explicitly chooses to reset it."""
    target = Path(path)
    try:
        if target.exists():
            target.unlink()
    except OSError as exc:
        raise VaultError(f"无法删除便携保险库：{exc}") from exc
