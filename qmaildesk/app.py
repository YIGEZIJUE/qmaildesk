"""Application entry point for QMailDesk / 轻邮."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, APP_NAME_ZH, APP_TAGLINE, __version__
from .config import AppConfig, ConfigError, app_base_dir, cache_dir, log_dir
from .icons import app_icon
from .store import MailStore
from .theme import apply_theme
from .widgets.main_window import MainWindow

LOG = logging.getLogger(__name__)


def setup_logging() -> None:
    target_dir = log_dir()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            target_dir / "app.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
    except OSError:
        pass
    console = logging.StreamHandler()
    console.setLevel(logging.WARNING)
    console.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(console)


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "QMailDesk.Desktop.1"
        )
    except Exception:
        pass


def _install_excepthook(app: QApplication) -> None:
    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        LOG.critical("uncaught exception", exc_info=(exc_type, exc, tb))
        try:
            QMessageBox.critical(
                None,
                "QMailDesk 出现错误",
                "程序遇到未处理的错误，已写入日志。\n\n"
                f"{exc_type.__name__}: {exc}",
            )
        except Exception:
            pass

    sys.excepthook = hook


def _portable_selftest() -> int:
    """Exercise the bundled crypto stack without touching user data."""
    import tempfile
    from pathlib import Path

    from .portable_vault import PortableVault, VaultAuthError

    with tempfile.TemporaryDirectory(prefix="qmaildesk-selftest-") as folder:
        path = Path(folder) / "secrets.vault"
        password = "selftest-password"
        vault = PortableVault.create(path, password, {"test@qq.com": "AUTH"})
        vault.lock()
        with_auth = PortableVault.open(path, password)
        if with_auth.get_secret("test@qq.com") != "AUTH":
            print("portable vault selftest FAILED")
            return 1
        try:
            PortableVault.open(path, "wrong-password")
        except VaultAuthError:
            pass
        else:
            print("portable vault selftest FAILED (wrong password accepted)")
            return 1
    print("portable vault selftest OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if "--version" in argv[1:]:
        print(f"{APP_NAME} {__version__}")
        return 0
    if "--selftest-portable" in argv[1:]:
        return _portable_selftest()
    setup_logging()
    LOG.info("%s %s starting", APP_NAME, __version__)
    _set_windows_app_id()

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeMenuBar, True)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(f"{APP_NAME_ZH} · {APP_TAGLINE}")
    app.setOrganizationName(APP_NAME)
    app.setOrganizationDomain("qmaildesk.local")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("QMailDesk")
    app.setQuitOnLastWindowClosed(True)
    try:
        app.setStyle("Fusion")
    except Exception:
        pass
    apply_theme(app)
    app.setWindowIcon(app_icon())
    _install_excepthook(app)

    try:
        base = app_base_dir()
        base.mkdir(parents=True, exist_ok=True)
        config = AppConfig.load()
        LOG.info(
            "data directory: %s (portable=%s)", base, getattr(config, "portable", False)
        )
    except (OSError, ConfigError) as exc:
        QMessageBox.critical(
            None,
            "无法启动 QMailDesk",
            f"无法读取或创建配置目录：\n{exc}",
        )
        return 1
    try:
        if config.portable:
            # Portable mode deliberately keeps mail headers and bodies in
            # memory so that no message content is left unencrypted on the USB
            # stick. Credentials live in the encrypted vault file.
            store = MailStore(":memory:")
        else:
            store = MailStore(cache_dir() / "mail.db")
    except Exception as exc:
        QMessageBox.critical(
            None,
            "无法启动 QMailDesk",
            f"无法打开本地邮件缓存：\n{exc}",
        )
        return 1
    try:
        window = MainWindow(config, store)
        window.show()
    except Exception as exc:
        LOG.exception("could not create main window")
        QMessageBox.critical(
            None,
            "无法启动 QMailDesk",
            f"初始化界面失败：\n{exc}\n\n详细日志：{log_dir() / 'app.log'}",
        )
        try:
            store.close()
        except Exception:
            pass
        return 1
    exit_code = app.exec()
    LOG.info("%s exiting with %s", APP_NAME, exit_code)
    return int(exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
