# 图文邮件表格列宽修复实施计划

按 Superpowers 执行计划流程处理[表格列宽规格](../specs/2026-12-18-rich-table-columns-design.md)。

**目标**　修复通知表头逐字断行。保留窄屏阅读能力。

**架构**　沿用现有解析器。仅在正文的 Shadow DOM 内调整单元格断行规则。用文本范围测量实际行数。

**技术栈**　CSS、JavaScript、Playwright、WebView2、WKWebView。

- [x] 在 `tests/browser.cjs` 构造中列宽度为 100% 的通知表格。在 Windows、Mac 和手机宽度下断言两侧标题各占一行。检查长标识符和已有的 720 像素账单。
- [x] 在 `tests/desktop_letter.py` 与 `tests/desktop_letter.js` 添加相同结构的合成邮件。对打包的阅读器使用 `Range.getClientRects()` 验证实际断行。推送分支，在远程 CI 复现。
- [x] 在 `public/rich-mail.js` 修正表格最小列宽计算，恢复 `td` 和 `th` 的 `nowrap`。保留长串换行。不得调整页面的全局样式。
- [x] 本机执行 `node --check` 和 `git diff --check`。远程运行 Foldmail checks、Windows installer 和 Android APK。检查截图及原生测试结果。

## 验证记录

- [修复前的测试](https://github.com/rayyu999/Foldmail/actions/runs/50323322200)使用合成通知。Chromium 模拟 Windows 阅读页时，两个边列标题分别占 6 行和 10 行。Mac 安装包的 WKWebView 也报告表头换行。
- 提交 `2a40f51` 通过 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50324695715)。Chromium 分别模拟 Windows、Mac 和 320 像素宽的手机。用表头单元格和普通单元格构造的三列标题各占一行。240 个连续字符可折行。缩放系数保持为 1。720 像素宽的账单仍可适应阅读区。
- Mac 的 WKWebView 和 [Windows 安装包的 WebView2](https://github.com/rayyu999/Foldmail/actions/runs/50324697241) 均验证了原生解析后的表头行数和单元格不换行属性。
- [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50324706092) 首次运行在系统更新确认用例报告通过后以错误码 1 退出。日志未指明退出原因。同一提交重新运行后通过 Android 15 设备测试、系统更新确认和发布包启动检查。手机表格的行数通过 Chromium 窄屏用例验证。
- 没有输入用户的原始邮件。本次保留测试分支和现有 0.3.5 正式版。
- 表格修复与 Windows 更新下载修复随 [v0.3.6-beta.1 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.1) 发布，对应提交 `b07ffd6`。预发布版不替换 0.3.5 正式版。Mac（构建号 11）、Windows（0.3.6.0）和 Android（版本代码 30410）包内均包含表格修复。
- 表格修复继续包含在 [v0.3.6-beta.2 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.2) 中（合并迁移邮箱功能，版本提交 `4b3b85e`）。[Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50434562141) 的 Chromium 和原生 WebView 表头行数检查通过，Mac（构建号 12）、Windows（0.3.6.0）和 Android（版本代码 30411）包内均包含表格修复。
- 表格修复继续包含在 [v0.3.6-beta.3 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.3) 中（提交 `8e790d7`）。Chromium 与原生 WebView 表头行数检查通过，Mac（构建号 13）、Windows（0.3.6.0）和 Android（版本代码 30412）包内均包含表格修复。
- 表格修复继续包含在 [v0.3.6-beta.4 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.4) 中（提交 `ea88d46`）。[Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50446446887) 的 Chromium 和原生 WebView 表头行数检查通过，Mac（构建号 14）、Windows（0.3.6.0）和 Android（版本代码 30413）包内均包含表格修复。
- 表格修复继续包含在 [v0.3.6-beta.5 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.5) 中（提交 `c2cbfa3`）。[Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50581430371) 的 Chromium 和原生 WebView 表头行数检查通过，Mac（构建号 15）、Windows（0.3.6.0）和 Android（版本代码 30414）包内均包含表格修复。
