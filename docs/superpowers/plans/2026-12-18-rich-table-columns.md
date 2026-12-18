# 图文邮件表格列宽修复实施计划

按 Superpowers 执行计划流程处理[表格列宽规格](../specs/2026-12-18-rich-table-columns-design.md)。

**目标**　修复通知表头逐字断行。保留窄屏阅读能力。

**架构**　沿用现有解析器。仅在正文的 Shadow DOM 内调整单元格断行规则。用文本范围测量实际行数。

**技术栈**　CSS、JavaScript、Playwright、WebView2、WKWebView。

- [ ] 在 `tests/browser.cjs` 构造中列宽度为 100% 的通知表格。在 Windows、Mac 和手机宽度下断言两侧标题各占一行。检查长标识符和已有的 720 像素账单。
- [ ] 在 `tests/desktop_letter.py` 与 `tests/desktop_letter.js` 添加相同结构的合成邮件。对打包的阅读器使用 `Range.getClientRects()` 验证实际断行。推送分支，在远程 CI 复现。
- [ ] 在 `public/rich-mail.js` 修正表格最小列宽计算，恢复 `td` 和 `th` 的 `nowrap`。保留长串换行。不得调整页面的全局样式。
- [ ] 本机执行 `node --check` 和 `git diff --check`。远程运行 Foldmail checks、Windows installer 和 Android APK。检查截图及原生测试结果。
