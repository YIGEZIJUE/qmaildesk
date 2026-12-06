"""Visual language for QMailDesk: palette, typography and Qt stylesheet."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication


class C:
    BG = "#F3F6FA"
    SURFACE = "#FFFFFF"
    SURFACE_ALT = "#F8FAFD"
    SIDEBAR_TOP = "#071B2E"
    SIDEBAR_BOTTOM = "#0C2943"
    SIDEBAR_CARD = "rgba(255,255,255,0.065)"
    SIDEBAR_LINE = "rgba(255,255,255,0.09)"
    SIDEBAR_TEXT = "#D7E5F2"
    SIDEBAR_MUTED = "#849BB0"
    TEXT = "#1C2A38"
    TEXT_SOFT = "#3E5063"
    MUTED = "#6D7E90"
    SUBTLE = "#94A3B3"
    BORDER = "#E4EAF1"
    BORDER_STRONG = "#D7E0EA"
    ACCENT = "#2F8FEA"
    ACCENT_HOVER = "#217FDC"
    ACCENT_PRESSED = "#196FC6"
    ACCENT_SOFT = "#EAF3FD"
    ACCENT_SOFT_2 = "#F3F8FE"
    SKY = "#55B8FF"
    SUCCESS = "#2E9E73"
    DANGER = "#D35454"
    DANGER_SOFT = "#FCEEEE"
    WARNING = "#B7791F"
    WARNING_SOFT = "#FFF7E8"
    NAVY = "#0B2238"
    WHITE = "#FFFFFF"


def _font_family() -> str:
    families = set(QFontDatabase.families())
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC"):
        if name in families:
            return name
    return "Segoe UI"


def apply_theme(app: QApplication) -> None:
    family = _font_family()
    font = QFont(family, 10)
    font.setHintingPreference(QFont.HintingPreference.PreferDefaultHinting)
    app.setFont(font)
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(C.BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(C.TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(C.SURFACE))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(C.SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.Text, QColor(C.TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(C.SURFACE))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(C.TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(C.ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(C.WHITE))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(C.NAVY))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(C.WHITE))
    app.setPalette(palette)
    app.setStyleSheet(build_stylesheet(family))


def build_stylesheet(family: str) -> str:
    return f"""
    * {{
        font-family: "{family}";
        outline: none;
    }}
    QMainWindow, QDialog {{
        background: {C.BG};
    }}
    QWidget {{
        color: {C.TEXT};
        font-size: 10pt;
    }}
    QToolTip {{
        color: #FFFFFF;
        background: {C.NAVY};
        border: 1px solid #24435F;
        border-radius: 6px;
        padding: 5px 8px;
        font-size: 9pt;
    }}
    QFrame#Sidebar {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {C.SIDEBAR_TOP}, stop:1 {C.SIDEBAR_BOTTOM});
        border: none;
    }}
    QWidget#Workspace {{
        background: {C.BG};
    }}
    QFrame#TopBar {{
        background: {C.SURFACE};
        border-bottom: 1px solid {C.BORDER};
    }}
    QFrame#ReaderPane {{
        background: {C.SURFACE};
        border-left: 1px solid {C.BORDER};
    }}
    QFrame#ListPane {{
        background: {C.SURFACE};
        border: none;
    }}
    QFrame#StatusBar {{
        background: {C.SURFACE};
        border-top: 1px solid {C.BORDER};
    }}
    QSplitter::handle {{
        background: {C.BORDER};
        width: 1px;
    }}
    QSplitter::handle:hover {{
        background: {C.ACCENT};
    }}
    QLabel {{
        background: transparent;
    }}
    QLabel#BrandName {{
        color: #FFFFFF;
        font-size: 17pt;
        font-weight: 700;
    }}
    QLabel#BrandTag {{
        color: {C.SIDEBAR_MUTED};
        font-size: 8pt;
        letter-spacing: 1px;
    }}
    QLabel#AccountName {{
        color: #FFFFFF;
        font-size: 9.5pt;
        font-weight: 600;
    }}
    QLabel#AccountMail {{
        color: {C.SIDEBAR_MUTED};
        font-size: 8.5pt;
    }}
    QLabel#FolderSection {{
        color: {C.SIDEBAR_MUTED};
        font-size: 8pt;
        font-weight: 600;
        letter-spacing: 1px;
    }}
    QLabel#PageTitle {{
        color: {C.TEXT};
        font-size: 17pt;
        font-weight: 700;
    }}
    QLabel#PageCount {{
        color: {C.MUTED};
        font-size: 9pt;
    }}
    QLabel#StatusText {{
        color: {C.MUTED};
        font-size: 8.5pt;
    }}
    QLabel#StatusStrong {{
        color: {C.TEXT_SOFT};
        font-size: 8.5pt;
        font-weight: 600;
    }}
    QLabel#ReaderSubject {{
        color: {C.TEXT};
        font-size: 16.5pt;
        font-weight: 700;
    }}
    QLabel#ReaderSender {{
        color: {C.TEXT};
        font-size: 10.5pt;
        font-weight: 600;
    }}
    QLabel#ReaderAddress {{
        color: {C.MUTED};
        font-size: 8.5pt;
    }}
    QLabel#ReaderMeta {{
        color: {C.MUTED};
        font-size: 8.5pt;
    }}
    QLabel#ReaderRecipients {{
        color: {C.MUTED};
        font-size: 8.5pt;
    }}
    QLabel#EmptyTitle {{
        color: {C.TEXT_SOFT};
        font-size: 13pt;
        font-weight: 600;
    }}
    QLabel#EmptyText {{
        color: {C.MUTED};
        font-size: 9.5pt;
    }}
    QLabel#ErrorText {{
        color: {C.DANGER};
        font-size: 9pt;
    }}
    QLabel#HintText {{
        color: {C.MUTED};
        font-size: 8.5pt;
    }}
    QLabel#AttachmentName {{
        color: {C.TEXT_SOFT};
        font-size: 9pt;
        font-weight: 600;
    }}
    QLabel#AttachmentMeta {{
        color: {C.SUBTLE};
        font-size: 8pt;
    }}
    QLabel#SectionLabel {{
        color: {C.TEXT_SOFT};
        font-size: 9pt;
        font-weight: 600;
    }}
    QPushButton {{
        border: none;
        background: transparent;
        color: {C.TEXT};
        padding: 0px 12px;
        min-height: 32px;
        border-radius: 8px;
    }}
    QPushButton:hover {{
        background: {C.SURFACE_ALT};
    }}
    QPushButton#PrimaryButton {{
        background: {C.ACCENT};
        color: #FFFFFF;
        font-weight: 600;
        padding: 0px 18px;
        min-height: 38px;
        border-radius: 9px;
    }}
    QPushButton#PrimaryButton:hover {{
        background: {C.ACCENT_HOVER};
    }}
    QPushButton#PrimaryButton:pressed {{
        background: {C.ACCENT_PRESSED};
    }}
    QPushButton#PrimaryButton:disabled {{
        background: #A9CFF3;
        color: #F4FAFF;
    }}
    QPushButton#SecondaryButton {{
        background: {C.ACCENT_SOFT};
        color: {C.ACCENT_HOVER};
        font-weight: 600;
        padding: 0px 16px;
        min-height: 36px;
        border-radius: 9px;
    }}
    QPushButton#SecondaryButton:hover {{
        background: #DFECFB;
    }}
    QPushButton#GhostButton {{
        background: transparent;
        color: {C.TEXT_SOFT};
        border: 1px solid {C.BORDER_STRONG};
        min-height: 36px;
        border-radius: 9px;
    }}
    QPushButton#GhostButton:hover {{
        background: {C.SURFACE_ALT};
        border-color: #C6D2DF;
    }}
    QPushButton#DangerButton {{
        background: {C.DANGER_SOFT};
        color: {C.DANGER};
        font-weight: 600;
        min-height: 36px;
        border-radius: 9px;
    }}
    QPushButton#DangerButton:hover {{
        background: #F8DDDD;
    }}
    QPushButton#LinkButton {{
        color: {C.ACCENT_HOVER};
        padding: 0px;
        min-height: 20px;
        font-size: 9pt;
        text-align: left;
    }}
    QPushButton#LinkButton:hover {{
        color: {C.ACCENT_PRESSED};
        text-decoration: underline;
        background: transparent;
    }}
    QPushButton#SidebarAction {{
        color: {C.SIDEBAR_TEXT};
        background: transparent;
        border: none;
        text-align: left;
        padding: 0px 10px;
        min-height: 36px;
        border-radius: 9px;
    }}
    QPushButton#SidebarAction:hover {{
        background: {C.SIDEBAR_CARD};
    }}
    QToolButton {{
        border: none;
        background: transparent;
        border-radius: 8px;
        padding: 4px;
    }}
    QToolButton:hover {{
        background: #EEF4FA;
    }}
    QToolButton:pressed {{
        background: #E3EDF7;
    }}
    QToolButton#ReaderAction {{
        border-radius: 8px;
        padding: 6px;
    }}
    QToolButton#ReaderAction:hover {{
        background: {C.ACCENT_SOFT};
    }}
    QToolButton#SidebarButton {{
        padding: 8px;
        border-radius: 9px;
    }}
    QToolButton#SidebarButton:hover {{
        background: {C.SIDEBAR_CARD};
    }}
    QLineEdit {{
        background: {C.SURFACE};
        border: 1px solid {C.BORDER};
        border-radius: 9px;
        padding: 0px 12px;
        min-height: 38px;
        selection-background-color: {C.ACCENT};
        selection-color: #FFFFFF;
    }}
    QLineEdit:hover {{
        border-color: #CBD7E3;
    }}
    QLineEdit:focus {{
        border: 1px solid {C.ACCENT};
        background: #FFFFFF;
    }}
    QLineEdit#SearchInput {{
        background: #F3F6FA;
        border: 1px solid transparent;
        border-radius: 10px;
        min-height: 36px;
        padding-left: 10px;
    }}
    QLineEdit#SearchInput:focus {{
        background: #FFFFFF;
        border: 1px solid {C.ACCENT};
    }}
    QLineEdit#ComposeField {{
        background: transparent;
        border: none;
        border-bottom: 1px solid {C.BORDER};
        border-radius: 0px;
        padding: 0px 4px;
        min-height: 38px;
        font-size: 10pt;
    }}
    QLineEdit#ComposeField:focus {{
        border-bottom: 1px solid {C.ACCENT};
    }}
    QTextEdit, QPlainTextEdit {{
        background: {C.SURFACE};
        border: 1px solid {C.BORDER};
        border-radius: 9px;
        padding: 8px;
        selection-background-color: {C.ACCENT};
        selection-color: #FFFFFF;
    }}
    QTextEdit#ComposeBody {{
        border: none;
        border-radius: 0px;
        padding: 4px;
        background: {C.SURFACE};
        font-size: 10.5pt;
    }}
    QTextBrowser {{
        background: {C.SURFACE};
        border: none;
    }}
    QTextBrowser#MessageBody {{
        background: {C.SURFACE};
        border: none;
        padding: 0px;
    }}
    QComboBox {{
        background: {C.SURFACE};
        border: 1px solid {C.BORDER};
        border-radius: 8px;
        padding: 0px 10px;
        min-height: 34px;
    }}
    QComboBox:hover {{
        border-color: #CBD7E3;
    }}
    QComboBox:focus {{
        border-color: {C.ACCENT};
    }}
    QComboBox QAbstractItemView {{
        background: {C.SURFACE};
        border: 1px solid {C.BORDER};
        border-radius: 6px;
        padding: 4px;
        selection-background-color: {C.ACCENT_SOFT};
        selection-color: {C.TEXT};
        outline: none;
    }}
    QSpinBox {{
        background: {C.SURFACE};
        border: 1px solid {C.BORDER};
        border-radius: 8px;
        padding: 0px 8px;
        min-height: 34px;
    }}
    QSpinBox:focus {{
        border-color: {C.ACCENT};
    }}
    QCheckBox {{
        spacing: 9px;
        color: {C.TEXT_SOFT};
        font-size: 9.5pt;
    }}
    QCheckBox::indicator {{
        width: 17px;
        height: 17px;
    }}
    QMenu {{
        background: {C.SURFACE};
        border: 1px solid {C.BORDER};
        border-radius: 10px;
        padding: 6px;
    }}
    QMenu::item {{
        padding: 7px 28px 7px 12px;
        border-radius: 6px;
        color: {C.TEXT_SOFT};
        font-size: 9pt;
    }}
    QMenu::item:selected {{
        background: {C.ACCENT_SOFT};
        color: {C.TEXT};
    }}
    QMenu::item:disabled {{
        color: {C.SUBTLE};
    }}
    QMenu::separator {{
        height: 1px;
        background: {C.BORDER};
        margin: 5px 8px;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 3px 2px;
    }}
    QScrollBar::handle:vertical {{
        background: #CBD7E3;
        min-height: 34px;
        border-radius: 4px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #AEBFCE;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 10px;
        margin: 2px 3px;
    }}
    QScrollBar::handle:horizontal {{
        background: #CBD7E3;
        min-width: 34px;
        border-radius: 4px;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0px;
    }}
    QListView#MessageList {{
        background: {C.SURFACE};
        border: none;
        outline: none;
        padding: 0px;
    }}
    QListWidget#FolderList {{
        background: transparent;
        border: none;
        outline: none;
        padding: 0px;
    }}
    QProgressBar {{
        border: none;
        background: #E8EEF5;
        border-radius: 3px;
        height: 6px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background: {C.ACCENT};
        border-radius: 3px;
    }}
    QTabWidget::pane {{
        border: none;
        background: transparent;
    }}
    QTabBar::tab {{
        background: transparent;
        color: {C.MUTED};
        padding: 8px 16px;
        margin-right: 4px;
        border-radius: 7px;
        font-size: 9.5pt;
    }}
    QTabBar::tab:selected {{
        color: {C.ACCENT_HOVER};
        background: {C.ACCENT_SOFT};
        font-weight: 600;
    }}
    QTabBar::tab:hover {{
        color: {C.TEXT};
        background: {C.SURFACE_ALT};
    }}
    QFrame#Card {{
        background: {C.SURFACE};
        border: 1px solid {C.BORDER};
        border-radius: 14px;
    }}
    QFrame#AttachmentChip {{
        background: {C.SURFACE_ALT};
        border: 1px solid {C.BORDER};
        border-radius: 10px;
    }}
    QFrame#AttachmentChip:hover {{
        border-color: #C7D6E4;
        background: #F4F8FC;
    }}
    QFrame#Banner {{
        background: {C.WARNING_SOFT};
        border: 1px solid #F0DFC0;
        border-radius: 10px;
    }}
    QFrame#ErrorBanner {{
        background: {C.DANGER_SOFT};
        border: 1px solid #F0D2D2;
        border-radius: 9px;
    }}
    QFrame#Toast {{
        background: {C.NAVY};
        border: 1px solid #24435F;
        border-radius: 10px;
    }}
    QLabel#ToastText {{
        color: #FFFFFF;
        font-size: 9pt;
    }}
    """
