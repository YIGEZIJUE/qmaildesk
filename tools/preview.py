"""Generate the screenshots in docs/ without touching a real mailbox.

Run from the project root:

    $env:QT_QPA_PLATFORM = "offscreen"
    $env:QT_QPA_FONTDIR = "C:\\Windows\\Fonts"
    python tools/preview.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QModelIndex, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication

from qmaildesk.config import AppConfig
from qmaildesk.folders import STARRED_FOLDER_NAME, make_starred_folder
from qmaildesk.icons import app_icon
from qmaildesk.models import (
    Account,
    Attachment,
    Folder,
    MessageHeader,
    ParsedMessage,
    ServerSettings,
)
from qmaildesk.store import MailStore
from qmaildesk.theme import apply_theme
from qmaildesk.widgets.composer import ComposeWindow
from qmaildesk.widgets.login_dialog import LoginDialog
from qmaildesk.widgets.main_window import MainWindow
from qmaildesk.widgets.portable_dialogs import PortableUnlockDialog


class DemoMainWindow(MainWindow):
    def _boot(self) -> None:  # no network in screenshot generation
        pass


def _gradient_png() -> bytes:
    image = QImage(900, 280, QImage.Format.Format_ARGB32)
    image.fill(QColor("#0C2236"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    gradient = QLinearGradient(0, 0, 900, 280)
    gradient.setColorAt(0.0, QColor("#0C2236"))
    gradient.setColorAt(0.55, QColor("#154C72"))
    gradient.setColorAt(1.0, QColor("#1B6F9D"))
    painter.fillRect(image.rect(), gradient)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(120, 205, 255, 32))
    painter.drawEllipse(QRectF(630, -90, 320, 320))
    painter.setBrush(QColor(255, 255, 255, 20))
    for x, y, r in ((80, 52, 2), (150, 92, 1), (236, 46, 2), (300, 140, 1), (415, 66, 2), (510, 116, 1), (650, 60, 2)):
        painter.drawEllipse(QRectF(x, y, r * 2, r * 2))
    painter.setPen(QColor("#D8EEFF"))
    title_font = QFont("Microsoft YaHei UI")
    title_font.setPixelSize(30)
    title_font.setWeight(QFont.Weight.Bold)
    painter.setFont(title_font)
    painter.drawText(QRectF(52, 78, 620, 44), Qt.AlignmentFlag.AlignLeft, "山野观星计划")
    painter.setPen(QColor("#9ED4F2"))
    small_font = QFont("Microsoft YaHei UI")
    small_font.setPixelSize(14)
    painter.setFont(small_font)
    painter.drawText(
        QRectF(52, 130, 680, 26),
        Qt.AlignmentFlag.AlignLeft,
        "12 月 13 日 · 城郊山谷 · 一起去看双子座流星雨",
    )
    painter.setPen(QPen(QColor("#75C7EE"), 1.2))
    painter.drawLine(52, 188, 360, 188)
    painter.setFont(small_font)
    painter.setPen(QColor("#B9DFF2"))
    painter.drawText(QRectF(52, 202, 680, 26), Qt.AlignmentFlag.AlignLeft, "带上厚外套，和一点点耐心。")
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def _sample_content() -> ParsedMessage:
    html = """
    <p>你好，</p>
    <p>十二月的第一场流星雨会在本周末达到峰值。我们打算去城郊那片开阔的山谷，
    带上热茶和折叠椅，等夜空慢慢暗下来。</p>
    <p style="margin:14px 0;"><img src="cid:starry-banner@demo" alt="山野观星计划"></p>
    <p>如果你也想来，下面是一些安排：</p>
    <table cellpadding="7" cellspacing="0" style="border-collapse:collapse;">
      <tr><td style="color:#7A8A9B;">集合</td><td>12 月 13 日 17:30 · 北门地铁站 A 口</td></tr>
      <tr><td style="color:#7A8A9B;">返程</td><td>次日 00:40 左右，市区解散</td></tr>
      <tr><td style="color:#7A8A9B;">准备</td><td>厚外套、手电筒、保温杯；望远镜由我们带</td></tr>
    </table>
    <p>名额不多，回复这封邮件就可以报名。期待和你一起抬头看星星。</p>
    <p style="margin-top:22px;">——<br><b>山野计划</b><br>
    <span style="color:#8A99A8;">在山里，也在生活里。</span></p>
    <p><a href="https://example.com/starry-night">查看完整活动介绍 →</a></p>
    <img src="https://tracker.example.com/pixel.gif" width="1" height="1" alt="">
    """
    return ParsedMessage(
        uid=101,
        subject="12 月的山野观星计划，邀请你一起出发",
        from_name="山野计划",
        from_addr="hello@shanye.example",
        reply_to="hello@shanye.example",
        reply_to_name="山野计划",
        to_display="轻舟 <hello@qmaildesk.example>",
        to_recipients=[("轻舟", "hello@qmaildesk.example")],
        cc_display="",
        date_ts=time.time() - 3600 * 5,
        html=html,
        text=(
            "你好，\n十二月的第一场流星雨会在本周末达到峰值。我们打算去城郊那片开阔的山谷，"
            "带上热茶和折叠椅，等夜空慢慢暗下来。\n如果你也想来，回复这封邮件就可以报名。"
        ),
        attachments=[
            Attachment(
                filename="观星活动行程.pdf",
                content_type="application/pdf",
                data=b"%PDF-1.4 demo",
            ),
            Attachment(
                filename="冬季装备清单.ics",
                content_type="text/calendar",
                data=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
            ),
        ],
        inline_images={"starry-banner@demo": _gradient_png()},
        message_id="<starry-101@shanye.example>",
        references="",
        size=284000,
        flags={"\\SEEN"},
    )


def _headers() -> list[MessageHeader]:
    now = time.time()
    entries = [
        ("山野计划", "hello@shanye.example", "12 月的山野观星计划，邀请你一起出发", "十二月的第一场流星雨会在本周末达到峰值。我们打算去城郊那片开阔的山谷……", now - 3600 * 5, set(), True),
        ("每周阅读", "digest@read.example", "你的每周阅读摘要 · 第 48 周", "这一周你读完了 3 篇文章，最长的一次停留发生在周五晚上。", now - 3600 * 9, set(), False),
        ("周雨", "yu.zhou@example.com", "Re: 关于期末项目分工的确认", "没问题，我今晚把数据清洗的部分整理完，明早发到群里。", now - 3600 * 26, {"\\FLAGGED"}, False),
        ("GitHub", "noreply@github.example", "构建成功：qmaildesk / main", "你的工作流「build-windows」已在 main 分支成功完成，用时 2 分 14 秒。", now - 3600 * 31, set(), False),
        ("城市漫步", "walk@city.example", "周末路线：从旧码头到梧桐街", "这条路线大约 6 公里，沿途会经过三座老桥和一家开了二十年的面包店。", now - 3600 * 50, set(), True),
        ("账单中心", "billing@cloud.example", "11 月账单与电子发票已生成", "你的 11 月账单为 ¥42.00，电子发票已附在邮件中，可随时下载。", now - 3600 * 76, set(), True),
        ("林一", "linyi@example.org", "照片收到了，谢谢！", "底片我已经开始扫描了，下周挑一个晚上一起吃饭吧。", now - 3600 * 100, set(), False),
        ("设计周刊", "weekly@design.example", "第 212 期：留白不是空白", "本周我们聊聊留白、节奏，以及那些看起来什么都没做却很重要的设计决定。", now - 3600 * 120, set(), False),
    ]
    headers = []
    for index, (name, address, subject, snippet, ts, flags, attach) in enumerate(entries):
        flags = set(flags)
        if index in {0, 1, 3, 6, 7}:
            flags.add("\\SEEN")
        headers.append(
            MessageHeader(
                uid=101 + index,
                subject=subject,
                from_name=name,
                from_addr=address,
                to_display="轻舟 <hello@qmaildesk.example>",
                date_ts=ts,
                size=284000 + index * 16000,
                flags=flags,
                snippet=snippet,
                has_attachments=attach,
            )
        )
    return headers


def main() -> int:
    app = QApplication([])
    app.setStyle("Fusion")
    apply_theme(app)
    app.setWindowIcon(app_icon())
    out_dir = ROOT / "docs"
    out_dir.mkdir(parents=True, exist_ok=True)
    temp = tempfile.TemporaryDirectory(prefix="qmaildesk-preview-")
    config = AppConfig.load(Path(temp.name) / "config.json")
    store = MailStore(Path(temp.name) / "mail.db")
    account = Account(
        email="hello@qmaildesk.example",
        display_name="轻舟",
        imap=ServerSettings("imap.qq.com", 993, "ssl"),
        smtp=ServerSettings("smtp.qq.com", 465, "ssl"),
        signature="轻舟\n愿每一次打开信箱，都是值得读的信。",
        provider="qq",
    )
    content = _sample_content()
    headers = _headers()
    folders = [
        Folder("INBOX", "/", {"\\HasNoChildren"}, "inbox"),
        make_starred_folder(),
        Folder("Sent Messages", "/", {"\\Sent"}, "sent"),
        Folder("Drafts", "/", {"\\Drafts"}, "drafts"),
        Folder("Deleted Messages", "/", {"\\Trash"}, "trash"),
        Folder("Junk", "/", {"\\Junk"}, "junk"),
        Folder("订阅邮件", "/", {"\\HasNoChildren"}, "other"),
    ]

    composer = None
    login = None
    window = DemoMainWindow(config, store)
    window._account = account
    window._secret = "preview-only"
    window._gen = 1
    window._folders = folders
    window._current_folder = folders[0]
    window._folder_session = "preview"
    window._page_uidvalidity = 42
    window._total = 48
    window._loaded_count = len(headers)
    window._has_more = True
    window._selected_uid = 101
    window._selected_header = headers[0]
    window._current_content = content
    window._account_card.set_account(account)
    window._folder_list.set_folders(folders, selected_name="INBOX")
    window._folder_list.update_counts(
        {"INBOX": 3, "Drafts": 1, "Junk": 2, STARRED_FOLDER_NAME: 1}
    )
    window._message_model.set_messages(headers)
    window._list_stack.setCurrentIndex(0)
    window._page_title.setText("收件箱")
    window._page_count.setText("共 48 封")
    window._search.setEnabled(True)
    window._refresh_btn.setEnabled(True)
    window._compose_btn.setEnabled(True)
    window._sidebar_status.setText("已连接")
    window._sidebar_dot.setStyleSheet("background: #48D39B; border-radius: 3.5px;")
    window._status_dot.setStyleSheet("background: #48D39B; border-radius: 3.5px;")
    window._connection_status.setText("已连接 · imap.qq.com")
    window._status_count.setText("共 48 封 · 已加载 8 封")
    window._last_sync.setText("上次同步 08:42")
    window._update_footer()
    window._pages.setCurrentWidget(window._workspace)
    window._splitter.setSizes([420, 900])
    window.reader.show_message(content, {"\\SEEN"}, block_remote_images=True)
    selection = window._message_view.selectionModel()
    selection.blockSignals(True)
    window._message_view.setCurrentIndex(window._message_model.index(0, 0))
    selection.blockSignals(False)
    window.setWindowTitle(f"轻舟 · {account.email} · 轻邮")
    window.resize(1360, 880)
    window.show()
    app.processEvents()
    window.grab().save(str(out_dir / "main.png"))

    window._welcome.show_idle()
    window._pages.setCurrentWidget(window._welcome)
    app.processEvents()
    window.grab().save(str(out_dir / "welcome.png"))
    window._pages.setCurrentWidget(window._workspace)

    composer = ComposeWindow(account, window, original=content, mode="reply", reply_all=True)
    composer._subject_edit.setText("Re: 12 月的山野观星计划，邀请你一起出发")
    composer._to_edit.setText("山野计划 <hello@shanye.example>")
    composer._cc_edit.setText("林一 <linyi@example.org>")
    composer._cc_widget.show()
    composer._body.moveCursor(composer._body.textCursor().MoveOperation.Start)
    composer.resize(920, 760)
    composer.show()
    app.processEvents()
    composer.grab().save(str(out_dir / "compose.png"))

    login = LoginDialog(config, window)
    login._email_edit.setText("123456@qq.com")
    login._detect_provider(force_servers=True)
    login._name_edit.setText("轻舟")
    login.resize(960, 660)
    login.show()
    app.processEvents()
    login.grab().save(str(out_dir / "login.png"))

    login.close()
    composer._sent = True
    composer.close()

    portable_config = AppConfig.load(
        Path(temp.name) / "portable" / "config.json", portable=True
    )
    portable_config.create_portable_vault("preview-only-password")
    portable_dialog = PortableUnlockDialog(portable_config, window)
    portable_dialog._password.setText("preview-only-password")
    portable_dialog.show()
    app.processEvents()
    portable_dialog.grab().save(str(out_dir / "portable_lock.png"))
    portable_dialog.close()

    window.close()
    app.processEvents()
    print("screenshots written to", out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
