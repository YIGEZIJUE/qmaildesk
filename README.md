# 轻邮 · QMailDesk

[![CI](https://github.com/YIGEZIJUE/qmaildesk/actions/workflows/ci.yml/badge.svg)](https://github.com/YIGEZIJUE/qmaildesk/actions/workflows/ci.yml)
[![Release](https://github.com/YIGEZIJUE/qmaildesk/actions/workflows/release.yml/badge.svg)](https://github.com/YIGEZIJUE/qmaildesk/actions/workflows/release.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

**轻邮（QMailDesk）** 是一个本地优先、多服务商的桌面邮件客户端，使用 Python + PySide6
编写。它直接连接邮箱服务商的 IMAP / SMTP 服务器，不经过任何中转服务，也不收集邮件内容。

[下载最新版](https://github.com/YIGEZIJUE/qmaildesk/releases/latest) · [更新日志](CHANGELOG.md) ·
[问题反馈](https://github.com/YIGEZIJUE/qmaildesk/issues) · [English](#english)

> 非官方产品。QMailDesk 只使用公开的邮件协议，与任何邮箱服务商都没有关联。

![主界面](docs/main.png)

## 下载

当前版本 **2.4.0**（2027-01-01）。前往 [Releases](https://github.com/YIGEZIJUE/qmaildesk/releases)
下载对应文件：

| 文件 | 用途 |
| --- | --- |
| `QMailDesk.exe` | Windows 10/11 单文件版，免安装 |
| `QMailDesk-2.4.0-portable.zip` | U 盘便携版；首启设置便携密码后使用 |
| `SHA256SUMS.txt` | 下载文件的 SHA-256 校验值 |

程序未签名，Windows SmartScreen 可能提示；请核对 SHA-256 后选择“仍要运行”。
便携版的解锁、锁屏与数据位置见下方[便携模式](#便携模式u-盘)。

## 最近更新

- **2.4.0** — 重构工作队列与缓存：连续切页/搜索/读信会自动跳过被取代的旧请求；正文缓存
  增加容量上限与自动清理；抽出界面面板和自动刷新/锁定策略，整体更易维护、响应更快。
- **2.3.1** — 浏览器预览不再写系统临时目录：改由仅本机的内存 HTTP 服务提供，便携模式
  同样可用；启动时清理旧版本遗留的预览文件。
- **2.3.0** — 新增与收件箱同级的 **星标邮件** 页签，聚合各文件夹中的星标邮件，并显示
  来源文件夹。
- **2.2.0** — 内嵌阅读器增加 CSS 兼容处理；新增“在浏览器中查看”，用真实浏览器引擎
  渲染复杂邮件。

完整记录见 [CHANGELOG.md](CHANGELOG.md) 与 [Releases](https://github.com/YIGEZIJUE/qmaildesk/releases)。

## 功能亮点

- **一个客户端，多个邮箱**：内置 40+ 服务商配置，覆盖 QQ 邮箱、Gmail、Outlook、163/126、
  iCloud、Yahoo、阿里邮箱、Zoho、Yandex、GMX 等；自建域名可用 Thunderbird 风格的
  autoconfig / ISPDB 自动探测，或手动填写服务器。
- **多种登录方式**：网页版授权码、应用专用密码、普通密码，以及 Google / Microsoft
  的浏览器 OAuth2 授权（XOAUTH2 + PKCE + 回环重定向）。
- **大邮件快速打开**：超过 2 MB 的邮件先通过 `BODYSTRUCTURE` 只下载正文和必要的内嵌
  图片；附件保留在服务器上，点击“加载完整邮件”或保存附件时再下载。
- **更接近网页的阅读体验**：内嵌阅读器会降级 Qt 不支持的 flexbox/grid 等 CSS、限制
  超宽表格；需要完整排版时点阅读窗格右上角的“在浏览器中查看”。浏览器预览通过仅
  监听 `127.0.0.1` 的临时内存服务提供，**不写系统临时目录**，便携模式也可用。
- **快速找信**：当前文件夹的服务器端搜索（主题、发件人、正文，最多最近 200 条）；
  与收件箱同级的 **星标邮件** 页签，跨文件夹聚合星标邮件并标明来源文件夹。
- **自动保持更新**：默认每 2 分钟轮询当前文件夹，可在设置中调整为 1/2/5/10 分钟或
  关闭；便携模式可在闲置 5–30 分钟后自动锁定保险库。
- **隐私优先**：HTML 经白名单清洗，脚本与追踪图片默认拦截；凭据使用 Windows DPAPI
  或便携保险库加密；不内置遥测。
- **U 盘便携模式**：邮件头与正文只保存在内存中，不写入 U 盘或系统临时目录；只把
  配置、日志与加密凭据保险库放在 EXE 旁边。`Ctrl+L` 可随时锁定。
- **稳定可靠**：文件夹角色识别覆盖 Gmail 标签、Outlook `Sent Items` 与中英日韩本地化
  名称；附件大小按服务商上限预检；连接断开后自动尝试恢复一次并给出中文错误原因。

## 支持的服务商

内置配置覆盖以下邮箱（完整列表见 [`qmaildesk/providers.py`](qmaildesk/providers.py)）。
不在列表中的域名会在登录时给出 `imap.` / `smtp.` 建议，并支持自动探测。

| 服务商 | 域名示例 | 登录凭据 |
| --- | --- | --- |
| QQ 邮箱 / Foxmail | `qq.com`、`foxmail.com`、`vip.qq.com` | 网页版生成的授权码 |
| 腾讯企业邮 | `your-company.com`（手动选择） | 客户端专用密码 |
| 网易 163 / 126 / 188 / yeah | `163.com`、`126.com`、`188.com`、`yeah.net` | 授权密码 |
| 新浪 / 搜狐 / 139 / 189 | `sina.com`、`sohu.com`、`139.com`、`189.cn` | 授权码或独立密码 |
| 阿里邮箱 / 阿里企业邮 | `aliyun.com`、`your-company.com` | 密码 |
| Gmail / Google Workspace | `gmail.com`、`your-company.com` | 应用专用密码或 OAuth2 |
| Outlook.com / Hotmail / Live | `outlook.com`、`hotmail.com`、`live.com` | OAuth2（密码登录已停用） |
| Microsoft 365 | `your-company.com`（手动选择） | OAuth2 |
| iCloud / Me / Mac | `icloud.com`、`me.com`、`mac.com` | App 专用密码 |
| Yahoo / AOL | `yahoo.com`、`aol.com` | 应用密码 |
| Zoho / Fastmail / Posteo / mailbox.org | 各自主域名 | 应用密码或密码 |
| Yandex / Mail.ru / GMX / WEB.DE | 各自主域名 | 应用密码或密码 |
| 运营商与欧洲邮箱 | Orange、La Poste、Free、Seznam、WP、Onet 等 | 密码 |
| 任意自建域名 | 你的域名 | 密码 + 手动/自动探测服务器 |

## 界面预览

| 欢迎 | 登录（自动识别服务商） | 写信 |
| --- | --- | --- |
| ![欢迎界面](docs/welcome.png) | ![登录](docs/login.png) | ![写信](docs/compose.png) |

便携模式启动时先解锁保险库，再自动连接已保存的邮箱：

![便携模式解锁](docs/portable_lock.png)

## 登录不同邮箱

登录窗口会随邮箱地址自动匹配服务商，只需填写邮箱地址和凭据。常见邮箱的准备步骤：

### QQ 邮箱

1. 登录 [QQ 邮箱网页版](https://mail.qq.com)。
2. 打开“设置 → 账号与安全 / 账号”，找到 **POP3/IMAP/SMTP 服务**。
3. 开启 **IMAP/SMTP 服务**，按提示验证手机并**生成授权码**。
4. 在客户端填写完整邮箱地址和授权码（QQ 密码不能用于第三方客户端）。

> 修改 QQ 密码后旧授权码可能立即失效，需要重新生成。
> 官方帮助中心：<https://service.mail.qq.com/>

### 网易 163 / 126

1. 登录网易邮箱网页版，进入“设置 → POP3/SMTP/IMAP”。
2. 开启 IMAP/SMTP 服务并设置**授权密码**。
3. 网易要求客户端在登录后发送 `ID` 命令，本客户端已自动处理。

### Gmail

1. 在 Google 账户中开启两步验证。
2. 打开“安全性 → 应用专用密码”，生成一个 16 位密码。
3. 用该密码登录。也可以改用 OAuth2（见下文）。

### Outlook.com / Hotmail / Microsoft 365

微软自 **2024 年 9 月 16 日** 起停止 Outlook 个人邮箱的密码登录，必须使用 OAuth2。
客户端已实现浏览器授权流程，但需要你提供自己的 OAuth 客户端 ID（见下一节）。

### iCloud

1. 在 [appleid.apple.com](https://appleid.apple.com) 的“登录与安全”中生成 **App 专用密码**。
2. 用完整 iCloud 地址和该密码登录。

### 其他或自建域名

1. 在登录窗口展开“高级设置”，客户端会先给出 `imap.域名` / `smtp.域名` 的建议值。
2. 点击“自动探测服务器”，会尝试服务商的 autoconfig 文档与 Mozilla ISPDB。
3. 仍失败时，向邮箱服务商查询 IMAP/SMTP 地址、端口和加密方式后手动填写。

## OAuth2 配置（Gmail / Outlook）

OAuth2 是公开客户端流程，仓库不能内置某个人的客户端密钥，因此需要在服务商控制台
创建你自己的“桌面应用”客户端。凭据只保存在本机加密存储中。

### Google / Gmail

1. 打开 [Google Cloud Console](https://console.cloud.google.com/apis/credentials) 新建项目。
2. 在“API 和服务 → 库”中启用 **Gmail API**。
3. 配置 OAuth 同意屏幕；个人测试时选择“外部”，并把你的账号加入测试用户。
4. 创建凭据 → OAuth 客户端 ID → 应用类型选 **桌面应用**。
5. 在客户端登录窗口选择“浏览器授权（OAuth2）”，填写客户端 ID 与客户端密钥。

### Microsoft / Outlook

1. 打开 [Microsoft Entra 管理中心](https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)
   注册一个应用，账户类型选择“任何组织目录中的账户和个人 Microsoft 账户”。
2. “身份验证 → 添加平台 → 移动和桌面应用程序”，重定向 URI 填 `http://localhost`。
3. 在“身份验证 → 高级设置”中允许公共客户端流。
4. “API 权限”中添加 **Office 365 Exchange Online** 的委托权限：
   `IMAP.AccessAsUser.All`、`SMTP.Send`，以及 `offline_access`、`openid`、`profile`、`email`。
5. 在客户端填写 **应用程序（客户端）ID**，密钥留空。

授权完成后，访问令牌会随刷新令牌一起保存在加密的凭据槽中，过期时自动续期。

## 从源码运行

要求：Windows 10/11、macOS 或 Linux，Python 3.10+，PySide6 6.6+，cryptography 42+。
开发验证环境为 Python 3.11.3 + PySide6 6.12.1。

```powershell
cd QMailDesk
python -m pip install -r requirements.txt
python app.py
```

Windows 也可以双击 `run.bat`，缺少依赖时会自动安装。

## 隐私与安全设计

- **不中转、不遥测**：客户端直连服务商的 IMAP/SMTP 服务器，没有自建后端，也不收集邮箱内容。
- **桌面凭据**：使用当前 Windows 用户的 DPAPI 包裹后才写入
  `%APPDATA%\QMailDesk\config.json`；非 Windows 系统不会落盘，启动时要求重新输入。
- **便携凭据**：scrypt（N=32768, r=8, p=1）派生 256 位密钥，AES-256-GCM 加密整个保险库；
  密码本身不保存，保险库可复制到另一台电脑解密。
- **正文清洗**：`qmaildesk/sanitizer.py` 的白名单会移除脚本、iframe、事件处理器和危险
  URL；CSS 中的 `url()`、`@import`、`expression()` 也会被移除。远程图片默认阻断，只有
  主动点击“显示图片”才会发起受限请求。
- **临时锁定**：断开连接、清空界面与内存缓存、丢弃已解密凭据并关闭保险库。
- **浏览器预览**：网页通过仅监听 `127.0.0.1` 的随机令牌地址、从内存提供，禁止缓存，
  10 分钟后或关闭/锁定/切换邮件时停止；不生成系统临时 HTML 文件。
- **本地缓存**：桌面模式的正文缓存是 SQLite 数据，**未加密**；可在设置中关闭或清理。
  便携模式只使用内存缓存。
- 发现安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 便携模式（U 盘）

1. 把 `QMailDesk.exe` 放到 U 盘上的一个文件夹中（建议单独建一个文件夹），或直接使用
   发布页的 `QMailDesk-2.4.0-portable.zip`。
2. Windows 把该盘识别为**可移动磁盘**时会自动启用便携模式，数据保存在 EXE 旁边的
   `QMailDeskData\`。如果 U 盘被识别为固定磁盘，可在 EXE 同目录新建空文件
   `portable.flag` 强制启用。
3. 首次启动先设置**便携密码**（至少 8 位），然后正常登录。凭据会加密写入
   `QMailDeskData\secrets.vault`，不再依赖 Windows DPAPI。
4. 在其他电脑上打开客户端，只需输入便携密码；解锁后自动连接已保存的账户。
5. 暂时离开时按 `Ctrl+L`，或点击左侧栏的锁按钮 / 账户菜单中的“锁定客户端”。

注意事项：

- 写信窗口打开时不能锁定，请先发送或关闭草稿窗口。
- 便携模式不会把邮件头或正文写入 U 盘或系统临时目录；邮件缓存只在内存中。浏览器
  预览通过本机内存服务提供，便携模式同样可用；启动时会清理旧版本遗留的预览文件。
- `config.json` 和日志仍是普通文件，可能包含邮箱地址、签名和操作信息，建议同时为
  U 盘开启 BitLocker To Go 等整盘加密。
- 便携密码无法找回。忘记密码时可在解锁窗口点击“忘记密码？重置保险库”，这会删除
  已保存的凭据（账户配置保留），之后需要重新输入。
- 不要在客户端写入数据时直接拔出 U 盘；请先正常退出。

## 快捷键

| 快捷键 | 动作 |
| --- | --- |
| `Ctrl+N` | 写邮件 |
| `Ctrl+R` | 回复 |
| `Ctrl+Shift+R` | 回复全部 |
| `Ctrl+Shift+F` | 转发 |
| `F5` | 刷新当前文件夹 |
| `Delete` | 删除当前邮件（在搜索框内输入时不会触发） |
| `Ctrl+F` | 聚焦筛选框 |
| `Ctrl+,` | 打开设置 |
| `Ctrl+L` | 锁定客户端（便携模式） |
| `Ctrl+Enter` | 在写信窗口中发送 |

## 项目结构

```text
QMailDesk/
├─ app.py                       # 开发环境启动入口
├─ run.bat                      # Windows 双击启动
├─ build_exe.bat                # 一键打包 EXE + 便携包 + 校验文件
├─ packaging/                   # EXE 版本信息与便携包说明
├─ qmaildesk/
│  ├─ providers.py              # 服务商注册表与域名自动匹配
│  ├─ autoconfig.py             # Thunderbird 风格服务器自动探测
│  ├─ oauth.py                  # OAuth2 / XOAUTH2 / PKCE / 回环回调
│  ├─ imap_session.py           # IMAP 登录、文件夹、UID、正文、STORE、MOVE、APPEND
│  ├─ smtp_session.py           # SMTP SSL/STARTTLS、XOAUTH2 与错误翻译
│  ├─ worker.py                 # 单线程串行 IMAP/SMTP 队列与自动重连
│  ├─ outgoing.py               # MIME 邮件构建、地址校验、服务商大小限制
│  ├─ mime_parser.py            # 邮件头/正文/内嵌图/附件解析
│  ├─ bodystructure.py          # 大邮件分节加载（BODYSTRUCTURE）
│  ├─ html_render.py            # Qt CSS 兼容处理与浏览器预览文档
│  ├─ preview_server.py         # 仅本机的内存预览服务（不写临时文件）
│  ├─ sanitizer.py              # HTML 白名单清洗与追踪图片拦截
│  ├─ folders.py                # LIST 解析与本地化系统文件夹识别
│  ├─ imap_utf7.py              # IMAP modified UTF-7
│  ├─ store.py                  # SQLite 摘要/正文缓存（便携模式用内存库）
│  ├─ portable_vault.py         # 便携密码保险库（scrypt + AES-256-GCM）
│  ├─ config.py / credentials.py# 配置、DPAPI 与便携保险库接线
│  └─ widgets/                  # 主窗口、登录、锁定、阅读、写信、设置
├─ tests/                       # 单元测试 + 伪 IMAP/SMTP 协议集成测试
├─ tools/preview.py             # 生成 docs/ 截图（不连真实邮箱）
├─ docs/                        # 截图与发布说明
└─ assets/                      # 应用图标
```

## 开发与测试

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt

# Windows 无显示器环境
$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
python -m unittest discover -s tests -v
```

测试包含进程内伪 IMAP/SMTP 服务器，真实走一遍 `imaplib` / `smtplib` 的登录、LIST、
SELECT、UID SEARCH/FETCH、STORE、APPEND、SMTP AUTH 与 DATA，不需要真实邮箱。目前
共 180 个测试，覆盖服务商匹配、OAuth2、文件夹角色、HTML 清洗、MIME 解析、邮件构建、
DPAPI 配置、便携保险库、SQLite/内存缓存、IMAP/SMTP 协议、工作线程与完整 UI 收发流程。

生成截图（本地虚构数据，不连邮箱）：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
python tools/preview.py
```

贡献指南见 [CONTRIBUTING.md](CONTRIBUTING.md)，变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 打包

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
.\build_exe.bat
```

产物位于 `dist/`：

- `QMailDesk.exe`：单文件、无控制台窗口，版本信息和图标已写入。
- `QMailDesk-Portable/`：带 `portable.flag` 的便携包目录。
- `QMailDesk-<版本>-portable.zip`：便携包压缩文件。
- `SHA256SUMS.txt`：两个产物的校验值。

GitHub Actions 也提供 [release.yml](.github/workflows/release.yml)：推送 `v*` 标签即可
自动构建、附带产物并创建 Release。仓库设置和发布检查清单见 [docs/PUBLISHING.md](docs/PUBLISHING.md)。

> 如果项目位于带有 **Low 完整性标签** 的受限目录（例如某些受管理的桌面或沙箱工作区），
> PyInstaller 单文件程序可能在普通权限下报 `Could not create temporary directory!`。
> `build_exe.bat` 已自动执行 `icacls ... /setintegritylevel Medium` 解决；普通用户目录
> 不需要这一步。

## 已知限制

- 搜索由服务器在**当前文件夹**内执行，支持主题、发件人、正文，最多返回最近 200 条；
  不支持跨文件夹搜索。星标页签内使用本地筛选。
- 不支持文件夹管理、日历/联系人、超大附件；列表可通过自动刷新保持更新。
- 内嵌阅读器使用 Qt 富文本引擎，复杂 CSS 的排版可能与网页版不完全一致；可在桌面
  或便携模式下使用“在浏览器中查看”，远程图片仍遵循“显示图片”开关。
- 一次只保持一个活跃账户连接；可以保存多个账户并切换。
- SMTP 发送与“保存到已发送”是顺序执行的，超大附件发送后会多等一会儿。
- 未实现“离线阅读/离线发件箱”；启动后需要联网重新加载列表和正文。
- 闲置自动锁定仅便携模式可用（默认 10 分钟，可在设置中调整）；桌面模式没有锁定后
  重新解锁的入口。
- OAuth2 需要用户自备客户端 ID；仓库不内置公共客户端密钥。
- 微软、Google 可能按租户策略关闭 IMAP/SMTP，这需要在服务商侧开启。
- 非 Windows 系统没有 DPAPI 等价物（便携模式除外），因此默认不会持久化凭据，每次
  启动需要重新输入；OAuth 刷新令牌同理。
- Proton Mail 不提供公开 IMAP/SMTP，只能通过 Proton Bridge 使用；Bridge 使用自签名
  证书，本客户端暂不直接支持。
- 不使用 IMAP IDLE 推送；新邮件依靠每 2 分钟一次的轮询（可在设置中调整或关闭），
  也可以随时按 F5 手动刷新。

## English

QMailDesk (轻邮) is a local-first desktop mail client for Windows, macOS and Linux,
built with Python and PySide6. It speaks IMAP/SMTP directly to your provider — there
is no relay, no account service and no telemetry.

It began as a QQ Mail client and now ships 40+ provider presets (QQ Mail, Gmail,
Outlook.com, 163/126, iCloud, Yahoo, Aliyun, Zoho, Yandex, GMX, Fastmail, custom
domains and more), automatic server discovery (Thunderbird autoconfig / ISPDB),
password and app-password logins, and browser-based OAuth2 (XOAUTH2 with PKCE) for
Google and Microsoft accounts.

Highlights include fast opening of large messages, server-side current-folder search,
a top-level Starred view, auto-refresh, and full-web browser preview served from a
loopback-only in-memory server (no temporary HTML files). Credentials are encrypted
at rest: Windows DPAPI for desktop profiles, or a scrypt + AES-256-GCM vault for the
USB portable mode. HTML is sanitised and remote images are blocked by default.

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and
[CHANGELOG.md](CHANGELOG.md) for release notes. Licensed under MIT.

## License

MIT，详见 [LICENSE](LICENSE)。
