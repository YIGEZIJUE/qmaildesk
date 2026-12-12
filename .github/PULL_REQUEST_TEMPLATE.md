## 变更内容

<!-- 简要说明这个 PR 做了什么、为什么需要它。 -->

## 关联 issue

<!-- 例如：Closes #123；没有关联 issue 时可写“无”。 -->

Closes #

## 测试方式

<!-- 列出实际执行过的命令和手动验证步骤。 -->

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
python -m unittest discover -s tests -v
```

## 检查清单

- [ ] 单元测试通过（`python -m unittest discover -s tests -v`）
- [ ] 未在代码、日志、测试或截图中记录密码、授权码、OAuth token 或邮件正文
- [ ] 相关文档已更新（`README.md`、`docs/`、`CHANGELOG.md` 等）
- [ ] 界面或交互有变更时，已附上使用虚构数据的截图

## 新增邮件服务商

如果本 PR 新增服务商，请确认：

- [ ] 在 `qmaildesk/providers.py` 中新增了 `Provider` 条目，包含 `domains`、`imap`、`smtp`、`password_label`、`note`、`help_url`、`max_attachment_mb` 和 `saves_sent_copy`
- [ ] 在 `tests/test_providers.py` 中添加了对应的检测测试
