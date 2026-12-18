# 修复宽版图文邮件被裁切和 0.3.5 发布

**目标**　桌面阅读区显示固定宽度的图文邮件（例如银行电子账单）时，正文在右侧被裁切；横向滚动条位于整封信底部，Windows 上不易发现。三端共用阅读渲染器，修复后发布 0.3.5。

## 修改

- 在 `public/rich-mail.js` 增加 `fit(session)`：正文超出阅读区宽度时，用 CSS `zoom` 将正文等比缩小到阅读区宽度。渲染、图片加载完成和窗口缩放后重新计算；未超出时保持原样。
- 在 `tests/browser.cjs` 的桌面富文本用例中加入 720px 固定宽度表格，断言表格和正文横向滚动宽度都不超过正文栏。
- 版本更新为 0.3.5：`desktop/version.py`、macOS 构建号 10、Windows 程序集和安装器版本、Android 版本代码 30409；更新 Android 检查脚本的覆盖安装基准（0.3.4，30408）和工作流中的未签名 APK 文件名。

## 验证

- 本机使用无头 Chrome 和 WKWebView 加载真实 `rich-mail.js`，验证合成的 750px、720px 固定宽度邮件在 656px 正文栏下缩放至栏宽、无横向溢出，600px 邮件不缩放；窗口变窄后重新适配。未连接真实邮箱，未使用截图中的个人邮件。
- [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50298889387) 通过（单元测试、Chromium 界面测试、Mac 打包与 WKWebView 冒烟检查）。
- [Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50298889361) 通过（安装器版本 0.3.5、WebView2 冒烟、安装与卸载）。
- [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50298889345) 通过（模拟器检查、从公开 0.3.4 APK 重签后 30408→30409 覆盖安装启动）。
- 发布提交 `98725fc`。Mac 产物为 0.3.5（构建号 10），ZIP 与 DMG 内容一致，临时签名校验通过，`rich-mail.js` 包含缩放逻辑。Windows 安装器 12,571,559 字节。Android 未签名 APK 使用原测试证书离线签名（SHA-1 `12:2F:C3:A8:4E:DA:AE:2C:13:53:E8:CB:6A:74:CA:58:D3:CF:38:23`），v2/v3 签名和 16 KiB 对齐校验通过，版本代码 30409，大小 38,840,040 字节，包内容校验通过。
- [v0.3.5 正式版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.5)已发布并标记为最新正式版。五个附件的公开下载与本地文件逐字节一致并通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/SHA256SUMS.txt)。模拟 0.3.4 客户端查询正式渠道，三端均返回 0.3.5 及对应安装包。
- 功能分支 `feat/qr-account-transfer` 的扫码迁移改动未纳入本次发布。
