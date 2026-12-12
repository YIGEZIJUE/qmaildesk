"""Persistent configuration and secure credential wiring."""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Iterable, Optional

from . import APP_NAME
from . import credentials
from .models import Account
from .portable_vault import (
    PortableVault,
    VaultAuthError,
    VaultError,
    reset_vault_file,
    validate_password,
)

LOG = logging.getLogger(__name__)

CONFIG_VERSION = 1
VAULT_FILENAME = "secrets.vault"

DEFAULT_PREFERENCES = {
    "mark_read_on_open": True,
    "block_remote_images": True,
    "confirm_delete": True,
    "cache_bodies": True,
    "page_size": 30,
    # 0 disables the feature.  Refresh is polling based, not IMAP IDLE.
    "auto_refresh_minutes": 2,
    # Only used in portable mode, where locking can be undone with the vault
    # password.
    "auto_lock_minutes": 10,
}


class ConfigError(RuntimeError):
    pass


def application_dir() -> Path:
    """Directory containing the executable (or the source checkout)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _is_removable_drive(path: Path) -> bool:
    if sys.platform != "win32":
        return False
    drive = os.path.splitdrive(str(path))[0]
    if not drive:
        return False
    try:
        import ctypes

        drive_type = int(ctypes.windll.kernel32.GetDriveTypeW(drive + "\\"))
        return drive_type == 2  # DRIVE_REMOVABLE
    except Exception:
        return False


def is_portable_mode() -> bool:
    """Detect a USB/portable deployment.

    - ``QMAILDESK_PORTABLE=1`` forces portable mode (handy for testing).
    - A ``portable.flag``/``portable.mode`` file beside the exe opts in on
      drives that Windows reports as fixed.
    - Otherwise, running from a removable Windows drive enables it.
    """
    if _env_flag("QMAILDESK_PORTABLE"):
        return True
    folder = application_dir()
    try:
        if any((folder / name).is_file() for name in ("portable.flag", "portable.mode")):
            return True
        if (folder / "QMailDeskData").is_dir():
            return True
    except OSError:
        pass
    return _is_removable_drive(folder)


def portable_data_dir() -> Path:
    return application_dir() / "QMailDeskData"


def app_base_dir() -> Path:
    override = os.environ.get("QMAILDESK_HOME")
    if override:
        return Path(override).expanduser()
    if is_portable_mode():
        return portable_data_dir()
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return root / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / APP_NAME.lower()


def config_path() -> Path:
    return app_base_dir() / "config.json"


def cache_dir() -> Path:
    return app_base_dir() / "cache"


def log_dir() -> Path:
    return app_base_dir() / "logs"


def _ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _valid_page_size(value) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return int(DEFAULT_PREFERENCES["page_size"])
    return max(10, min(100, number))


def _valid_minutes(value, default: int, maximum: int = 120) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return int(default)
    return max(0, min(maximum, number))


def _normalise_preferences(raw: dict | None) -> dict:
    prefs = dict(DEFAULT_PREFERENCES)
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key not in prefs:
                continue
            default = prefs[key]
            if isinstance(default, bool):
                prefs[key] = bool(value)
            elif key == "page_size":
                prefs[key] = _valid_page_size(value)
            elif key in {"auto_refresh_minutes", "auto_lock_minutes"}:
                prefs[key] = _valid_minutes(value, int(default))
    prefs["page_size"] = _valid_page_size(prefs.get("page_size"))
    prefs["auto_refresh_minutes"] = _valid_minutes(
        prefs.get("auto_refresh_minutes"), 2
    )
    prefs["auto_lock_minutes"] = _valid_minutes(prefs.get("auto_lock_minutes"), 10)
    return prefs


class AppConfig:
    """The JSON profile plus encrypted credentials.

    Desktop mode protects authorization codes with Windows DPAPI.  Portable
    mode stores them in a password-encrypted vault beside the executable so
    that moving a USB stick to another PC requires only the portable password.

    The class deliberately keeps authorization codes out of ``Account`` and
    out of every signal passed around the UI.
    """

    def __init__(self, path: Path, data: dict, portable: bool = False):
        self.path = Path(path)
        self._data = data
        self.portable = bool(portable)
        self._vault: Optional[PortableVault] = None

    # ------------------------------------------------------------------ load
    @classmethod
    def load(
        cls, path: Optional[Path | str] = None, portable: Optional[bool] = None
    ) -> "AppConfig":
        target = Path(path) if path else config_path()
        portable_mode = is_portable_mode() if portable is None else bool(portable)
        data: dict = {
            "version": CONFIG_VERSION,
            "accounts": [],
            "active_account": "",
            "preferences": dict(DEFAULT_PREFERENCES),
        }
        if target.exists():
            try:
                raw = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    accounts = []
                    for entry in raw.get("accounts") or []:
                        try:
                            account = Account.from_dict(entry)
                        except ValueError:
                            LOG.warning("ignoring an invalid account entry")
                            continue
                        if isinstance(entry, dict) and entry.get("secret_blob"):
                            account_dict = account.to_dict()
                            if not portable_mode:
                                account_dict["secret_blob"] = str(entry["secret_blob"])
                            accounts.append(account_dict)
                        else:
                            accounts.append(account.to_dict())
                    data["accounts"] = accounts
                    data["active_account"] = str(raw.get("active_account") or "")
                    data["preferences"] = _normalise_preferences(
                        raw.get("preferences") or {}
                    )
                    data["version"] = int(raw.get("version") or CONFIG_VERSION)
            except (OSError, ValueError, TypeError) as exc:
                LOG.warning("could not read config (%s); backing it up", exc)
                try:
                    broken = target.with_name(target.name + ".broken")
                    target.replace(broken)
                except OSError:
                    pass
        config = cls(target, data, portable=portable_mode)
        config._normalise_active()
        return config

    # --------------------------------------------------------------- helpers
    @property
    def accounts(self) -> list[Account]:
        return [
            Account.from_dict(entry)
            for entry in self._data.get("accounts", [])
            if isinstance(entry, dict)
        ]

    def account_for(self, email: str) -> Optional[Account]:
        wanted = (email or "").casefold()
        for account in self.accounts:
            if account.email.casefold() == wanted:
                return account
        return None

    @property
    def active_account(self) -> Optional[Account]:
        return self.account_for(self._data.get("active_account") or "")

    @property
    def active_email(self) -> str:
        account = self.active_account
        return account.email if account else ""

    @property
    def preferences(self) -> dict:
        return deepcopy(self._data.setdefault("preferences", DEFAULT_PREFERENCES))

    def preference(self, name: str, fallback=None):
        return self._data.get("preferences", {}).get(
            name, DEFAULT_PREFERENCES.get(name, fallback)
        )

    # ---------------------------------------------------------- portable vault
    @property
    def vault_path(self) -> Path:
        return self.path.parent / VAULT_FILENAME

    def has_portable_vault(self) -> bool:
        return self.portable and self.vault_path.is_file()

    @property
    def vault_unlocked(self) -> bool:
        return bool(self._vault is not None and self._vault.unlocked)

    def create_portable_vault(self, password: str) -> None:
        if not self.portable:
            raise ConfigError("当前不是便携模式。")
        if self.has_portable_vault():
            raise ConfigError("便携保险库已经存在。")
        try:
            validate_password(password)
            self._vault = PortableVault.create(self.vault_path, password, {})
        except (ValueError, VaultError, OSError) as exc:
            raise ConfigError(str(exc)) from exc

    def unlock_portable_vault(self, password: str) -> bool:
        if not self.portable:
            raise ConfigError("当前不是便携模式。")
        try:
            self._vault = PortableVault.open(self.vault_path, password)
        except VaultAuthError:
            return False
        except (VaultError, OSError) as exc:
            raise ConfigError(str(exc)) from exc
        return True

    def lock_portable_vault(self) -> None:
        if self._vault is not None:
            self._vault.lock()
            self._vault = None

    def change_portable_password(self, current_password: str, new_password: str) -> bool:
        if not self.portable:
            raise ConfigError("当前不是便携模式。")
        try:
            validate_password(new_password)
            vault = PortableVault.open(self.vault_path, current_password)
        except VaultAuthError:
            return False
        except (ValueError, VaultError, OSError) as exc:
            raise ConfigError(str(exc)) from exc
        try:
            vault.change_password(new_password)
        except (VaultError, OSError) as exc:
            raise ConfigError(str(exc)) from exc
        self._vault = vault
        return True

    def reset_portable_vault(self) -> None:
        if not self.portable:
            raise ConfigError("当前不是便携模式。")
        self.lock_portable_vault()
        try:
            reset_vault_file(self.vault_path)
        except VaultError as exc:
            raise ConfigError(str(exc)) from exc

    # ----------------------------------------------------------------- secret
    def get_secret(self, email: str) -> Optional[str]:
        account = self.account_for(email)
        if account is not None and not account.remember_secret:
            return None
        if self.portable:
            if not self.vault_unlocked:
                return None
            assert self._vault is not None
            return self._vault.get_secret(email)
        entry = self._entry_for(email)
        if not entry:
            return None
        token = entry.get("secret_blob")
        if not token:
            return None
        return credentials.unprotect(str(token))

    def has_secret(self, email: str) -> bool:
        account = self.account_for(email)
        if account is not None and not account.remember_secret:
            return False
        if self.portable:
            if not self.vault_unlocked:
                return False
            assert self._vault is not None
            return self._vault.has_secret(email)
        entry = self._entry_for(email)
        return bool(entry and entry.get("secret_blob"))

    def secret_note(self) -> str:
        if self.portable:
            return "授权码由便携密码加密，保存在 U 盘上的保险库中"
        return credentials.security_note()

    # ---------------------------------------------------------------- accounts
    def upsert_account(
        self,
        account: Account,
        secret: Optional[str] = None,
        remember: Optional[bool] = None,
    ) -> bool:
        """Add or update an account and optionally its secret.

        Returns True when a secret token is stored.  If ``secret`` is None the
        existing token is preserved; ``remember=False`` always clears it.
        """
        if remember is not None:
            account.remember_secret = bool(remember)
        entries = self._data.setdefault("accounts", [])
        entry = None
        for candidate in entries:
            if str(candidate.get("email", "")).casefold() == account.email.casefold():
                entry = candidate
                break
        previous_blob = entry.get("secret_blob") if entry else None
        new_entry = account.to_dict()
        stored = False

        if self.portable:
            new_entry.pop("secret_blob", None)
            if not account.remember_secret:
                if self.vault_unlocked:
                    try:
                        assert self._vault is not None
                        self._vault.remove_secret(account.email)
                    except (VaultError, OSError) as exc:
                        raise ConfigError(str(exc)) from exc
                stored = False
            elif secret:
                if not self.vault_unlocked:
                    raise ConfigError("便携保险库尚未解锁，无法保存授权码。")
                try:
                    assert self._vault is not None
                    self._vault.set_secret(account.email, secret)
                except (VaultError, OSError, ValueError) as exc:
                    raise ConfigError(str(exc)) from exc
                stored = True
            elif self.vault_unlocked:
                assert self._vault is not None
                stored = self._vault.has_secret(account.email)
        elif not account.remember_secret:
            new_entry.pop("secret_blob", None)
        elif secret:
            token = credentials.protect(secret)
            if token:
                new_entry["secret_blob"] = token
                stored = True
            else:
                new_entry.pop("secret_blob", None)
        elif previous_blob:
            new_entry["secret_blob"] = previous_blob
            stored = True

        if entry is None:
            entries.append(new_entry)
        else:
            entries[entries.index(entry)] = new_entry
        self._data["active_account"] = account.email
        self.save()
        return stored

    def set_secret(self, email: str, secret: str, remember: bool) -> bool:
        entry = self._entry_for(email)
        if not entry:
            raise ConfigError("账户不存在")
        account = Account.from_dict(entry)
        return self.upsert_account(account, secret=secret, remember=remember)

    def update_secret(self, email: str, secret: str) -> bool:
        """Replace only the stored credential, without touching the active account.

        Used when the worker refreshed an OAuth access token in the background.
        """
        entry = self._entry_for(email)
        if not entry or not secret:
            return False
        account = Account.from_dict(entry)
        if not account.remember_secret:
            return False
        if self.portable:
            if not self.vault_unlocked:
                return False
            try:
                assert self._vault is not None
                self._vault.set_secret(email, secret)
            except (VaultError, OSError, ValueError) as exc:
                raise ConfigError(str(exc)) from exc
            self.save()
            return True
        token = credentials.protect(secret)
        if not token:
            return False
        entry["secret_blob"] = token
        self.save()
        return True

    def remove_account(self, email: str) -> None:
        wanted = (email or "").casefold()
        if self.portable and self.vault_unlocked:
            try:
                assert self._vault is not None
                self._vault.remove_secret(email)
            except (VaultError, OSError) as exc:
                raise ConfigError(str(exc)) from exc
        entries = self._data.setdefault("accounts", [])
        self._data["accounts"] = [
            entry
            for entry in entries
            if str(entry.get("email", "")).casefold() != wanted
        ]
        if self._data.get("active_account", "").casefold() == wanted:
            self._data["active_account"] = (
                self._data["accounts"][0]["email"] if self._data["accounts"] else ""
            )
        self.save()

    def set_active(self, email: str) -> None:
        if not self._entry_for(email):
            raise ConfigError("账户不存在")
        self._data["active_account"] = email
        self.save()

    def _entry_for(self, email: str) -> Optional[dict]:
        wanted = (email or "").casefold()
        for entry in self._data.get("accounts", []):
            if str(entry.get("email", "")).casefold() == wanted:
                return entry
        return None

    def _normalise_active(self) -> None:
        emails = [
            str(entry.get("email", ""))
            for entry in self._data.get("accounts", [])
            if entry.get("email")
        ]
        active = str(self._data.get("active_account") or "")
        if active not in emails:
            self._data["active_account"] = emails[0] if emails else ""

    # ------------------------------------------------------------- preferences
    def set_preferences(self, values: dict) -> None:
        prefs = _normalise_preferences({**self.preference_map(), **values})
        self._data["preferences"] = prefs
        self.save()

    def preference_map(self) -> dict:
        return self.preferences

    # -------------------------------------------------------------------- save
    def save(self) -> None:
        _ensure_dir(self.path.parent)
        accounts = []
        for entry in self._data.get("accounts", []):
            clean = dict(entry) if isinstance(entry, dict) else {}
            if self.portable:
                clean.pop("secret_blob", None)
            accounts.append(clean)
        payload = {
            "version": CONFIG_VERSION,
            "accounts": accounts,
            "active_account": self._data.get("active_account", ""),
            "preferences": _normalise_preferences(
                self._data.get("preferences") or {}
            ),
        }
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix="config-", suffix=".tmp", dir=str(self.path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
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
            raise ConfigError(f"无法保存配置：{exc}") from exc

    def account_entries(self) -> Iterable[dict]:
        return tuple(self._data.get("accounts", []))
