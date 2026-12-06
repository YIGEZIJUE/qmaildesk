# 贡献指南 · Contributing

感谢你愿意改进 QMailDesk（轻邮）。本项目是一个本地优先的桌面邮件客户端：
IMAP/SMTP 连接由客户端直接建立，不经过项目维护的中转服务器。提交代码前，请先阅读
[README.md](README.md) 和本指南。

## 开发环境

### 依赖

- Python 3.10 及以上；日常开发和 CI 使用 Python 3.11 与 3.13。
- Windows 10/11 是主要开发和打包平台；Linux 与 macOS 也可运行测试。
- 运行时依赖见 `requirements.txt`（PySide6 6.6+、cryptography 42+），
  开发工具见 `requirements-dev.txt`（PyInstaller、ruff）。

### 准备虚拟环境

Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
```

Linux / macOS：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
```

### 运行客户端

```powershell
python app.py
```

也可以双击 `run.bat`。项目不会在启动时访问真实邮箱，只有添加账户并连接后才会
发起 IMAP/SMTP 请求。

### 运行测试

测试使用标准库 `unittest`，不需要真实邮箱账号。伪 IMAP/SMTP 服务器位于
`tests/fake_servers.py`。

Windows PowerShell：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
python -m unittest discover -s tests -v
```

Linux / macOS：

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

2.0.2 版本的测试套件共 160 项，在 Windows 11 + Python 3.11.3 + PySide6 6.12.1
上全部通过。新增功能或修复缺陷时，请同时补充或更新测试。

### 打包检查

发布工作流使用 PyInstaller 生成单文件 EXE。本地可运行 `build_exe.bat`，或参考
该脚本中的命令。打包产物不应提交到仓库。

## 代码风格

- 使用 4 个空格缩进，不使用制表符。
- 行宽尽量控制在 100 列以内；现有代码可能略长，新代码请保持一致。
- 使用 `ruff check .` 检查静态问题，配置见 `ruff.toml`。
- 源码注释主要为英文；界面文案、用户可见错误和文档使用简体中文。
- 优先使用标准库和已有工具函数，避免为小功能引入新的运行时依赖。
- 不要顺手格式化无关文件，保持 PR 的 diff 聚焦。

## 提交信息

提交信息使用简短的祈使句，中文或英文均可，例如：

```text
修复 OAuth2 回调端口被占用时的提示
Add Zoho provider preset
```

一次提交只做一件事；重构、格式化与行为变更尽量分开。提交前请确认没有把
`config.json`、`secrets.vault`、日志或本地截图数据加入暂存区。

## 新增邮件服务商预设

服务商注册表位于 `qmaildesk/providers.py`，当前内置 40+ 个预设。新增预设时：

1. 在 `PROVIDERS` 中新增一个 `Provider` 条目，至少包含：
   - `domains`：邮箱域名元组；支持精确域名和 `*.example.com` 通配后缀。
   - `imap` / `smtp`：`ServerSettings(host, port, security)`，明确 SSL 或 STARTTLS。
   - `password_label`：密码框旁显示的文字，例如“授权码”或“应用专用密码”。
   - `note`：登录时展示的一行提示，说明需要开启的服务或凭据类型。
   - `help_url`：服务商官方帮助页地址；没有合适页面时留空。
   - `max_attachment_mb`：服务商单封邮件大小限制。
   - `saves_sent_copy`：服务商是否会在 SMTP 发送后自动保存已发送副本。
   - 按需设置 `auth`、`oauth`、`webmail_url` 等字段。
2. 在 `tests/test_providers.py` 中添加检测用例，覆盖域名到 `provider.id`、IMAP/SMTP
   主机和关键策略（大小限制、已发送副本）的映射。
3. 如果该服务商需要特殊登录流程或文件夹命名，请同时补充对应测试，并在 PR 中说明
   验证方式。不要提交真实账号、授权码或邮件内容。

## 安全规则

- 永远不要提交密码、授权码、OAuth token、`secrets.vault`、`config.json` 或日志文件。
- 永远不要在日志中记录邮件正文、附件内容或完整凭据；调试信息也应避免完整邮箱地址。
- 测试和截图必须使用虚构账号与虚构邮件。协议测试请使用 `tests/fake_servers.py`。
- 修改凭据存储、HTML 清洗、OAuth2 流程或远程图片策略时，请在 PR 中说明威胁模型和
  回归测试。
- 发现安全漏洞时不要开公开 issue，请按 [SECURITY.md](SECURITY.md) 私下报告。

## Pull Request

- 从 `main` 创建分支，保持改动小而可审查。
- 说明变更内容、关联 issue 和实际执行的测试命令。
- 行为变更、界面调整和新增服务商都应包含测试；视觉改动请附虚构数据的截图。
- 更新受影响的文档与 `CHANGELOG.md` 的 `[Unreleased]` 部分。
- 确认 `.github/workflows/ci.yml` 中的测试与 lint 步骤能够在本地通过。
- 维护者可能会请求修改；合并前请处理 review 意见并保持提交历史清晰。

参与本项目即表示你同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。
