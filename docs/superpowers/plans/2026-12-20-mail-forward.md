# 邮件转发

> 仅手动转发纯文本内容，不改变现有单收件人纯文本发送、确认和草稿流程。

## 功能

- 阅读邮件的顶部工具栏和邮件底部都提供「转发」按钮。窄屏下工具栏的回复和转发改为图标按钮，保持按钮的 `aria-label` 和 `title`。
- 点击「转发」后打开写邮件窗口，默认使用原邮件所在账号，收件人留空并聚焦。主题加「转发：」前缀，已有前缀时不重复添加。
- 正文以纯文本填入原邮件的发件人、日期、收件人和主题，再附上原邮件文字正文。图片、附件和图文排版不会带入。
- 转发仍使用原有发送确认和草稿放弃检查，不新增其他发送入口。

## 实现与验证

- 共享界面修改位于 `public/index.html`、`public/ui.js` 和 `public/style.css`；转发逻辑与回复共用 `openCompose` 和 `body.text`。
- 远程 CI 覆盖 Chromium、macOS WKWebView 和 Windows WebView2 的转发预填内容，并在 375px 宽度检查工具栏不横向溢出。
- 功能分支验证：[Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50580443109)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50580445630) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50580448585) 通过。
- 随 [v0.3.6-beta.5 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.5) 发布（目标提交 `c2cbfa3`）。版本提交 `c2cbfa3` 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50581430371)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50581430458) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50581430400) 通过；Android 前两次在覆盖安装后启动欢迎页时遇到模拟器无响应对话框，第三次重跑通过，未修改产品代码。
- 发布包摘要见 [Windows 更新下载记录](2026-12-18-windows-update-download.md)。

## 实测范围与限制

- 未连接真实邮箱，未实测向真实收件人发送转发邮件。
- 只支持手动转发；原邮件的图片、附件和图文排版不会带入，正文仅包含纯文本内容。
