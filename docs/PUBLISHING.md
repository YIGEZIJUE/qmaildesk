# 发布到 GitHub

这份清单给维护者使用。仓库地址已配置为 `YIGEZIJUE/qmaildesk`；如果要换账号或
仓库名，请先替换下面列出的 slug。

## 1. 仓库地址

以下位置写了仓库 slug，换地址时需要同步修改：

- `README.md`：顶部徽章、Releases 链接
- `pyproject.toml`：`[project.urls]` 四项
- `qmaildesk/__init__.py`：`GITHUB_URL`
- `packaging/README-PORTABLE.txt`：项目主页
- `.github/ISSUE_TEMPLATE/config.yml`、`SECURITY.md`、`CONTRIBUTING.md` 中的链接

快速检查：

```powershell
Select-String -Path .\README.md,.\pyproject.toml,.\qmaildesk\__init__.py,.\packaging\README-PORTABLE.txt -Pattern "YIGEZIJUE/qmaildesk"
```

## 2. 本地验收

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
python -m unittest discover -s tests -v
python app.py            # 手动检查登录窗口与三栏界面
python tools\preview.py  # 必要时刷新 docs/ 截图
```

确认：

- 测试全部通过（当前 160 个）。
- `docs/*.png` 与当前 UI 一致。
- 仓库里没有 `config.json`、`secrets.vault`、`QMailDeskData/`、`*.log`、`.venv/`。
- `git status` 中没有个人邮箱、令牌或截图源文件。

## 3. 创建仓库

1. 在 GitHub 新建公开仓库（不要勾选自动生成 README）。
2. 推送 `main`：

   ```powershell
   git init
   git add .
   git commit -m "QMailDesk 2.0: multi-provider mail desktop client"
   git branch -M main
   git remote add origin https://github.com/<owner>/<repo>.git
   git push -u origin main
   ```

3. 仓库设置：
   - Description：`Local-first multi-provider IMAP/SMTP desktop mail client`
   - Topics：`email-client`、`imap`、`smtp`、`pyside6`、`qt`、`oauth2`、`qq-mail`、`gmail`
   - 开启 **Private vulnerability reporting**（Security 页）
   - 保护 `main` 分支，要求 CI 通过后再合并
   - 确认 Actions 有写权限（release workflow 需要 `contents: write`）

## 4. 发布 2.0.2

1. 确认三处版本号一致：
   - `qmaildesk/__init__.py` 的 `__version__`
   - `pyproject.toml` 的 `project.version`
   - `packaging/version_info.txt` 的 `filevers` / `ProductVersion`
2. 更新 `CHANGELOG.md`，把 `[Unreleased]` 合并到 `[2.0.2]`。
3. 打标签并推送，触发 `.github/workflows/release.yml`：

   ```powershell
   git tag -a v2.0.2 -m "QMailDesk 2.0.2"
   git push origin v2.0.2
   ```

4. 在 Actions 页面确认 Windows 构建成功，Release 附件包含：
   - `QMailDesk.exe`
   - `QMailDesk-2.0.2-portable.zip`
   - `SHA256SUMS.txt`
5. 用 `SHA256SUMS.txt` 校验下载文件，并在干净 Windows 机器上试运行一次。

## 5. 发布后

- 在 README 的 Releases 徽章旁确认链接可用。
- 如果更换了截图，确认 README 中的图片路径没有失效。
- 记录已知问题（例如某服务商调整了认证策略）到 issue 模板或 FAQ。
- 代码签名（可选）：未签名的 EXE 会触发 SmartScreen。购买代码签名证书后，在
  `release.yml` 中增加签名步骤即可，不要提交证书或密码。

## 6. OAuth 说明

仓库不内置任何 OAuth 客户端密钥。用户需要按 README 的“OAuth2 配置”创建自己的
桌面客户端。不要在 issue、日志或截图里粘贴客户端密钥、刷新令牌或授权码。
