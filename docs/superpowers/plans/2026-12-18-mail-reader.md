# Foldmail 邮件阅读修正计划

> 使用 superpowers:executing-plans 在当前会话内执行。

**目标** 去掉“真实邮箱”标签，恢复可读的邮件正文，按需加载历史收件箱。

**架构** Python 提取安全段落和链接。前端用固定元素渲染。旧缓存和纯文本在显示时识别链接，不改写原始邮件。双端复用同一代码。

**技术栈** Python HTMLParser、JavaScript、WebKit、WebView2、Playwright 和 GitHub Actions。

**规格** [邮件阅读修正规格](../specs/2026-12-18-mail-reader-design.md)

## 全局约束

本机只做格式、语法、引用和交付文件检查。远程 CI 负责编译、单测和交互检查。使用模拟数据。不读取个人邮箱或令牌。

## 重点检查

- 读取旧缓存时，不需要重新授权。正文仍能搜索、预览和回复。
- 隐藏内容、跟踪像素和危险协议不触发外部请求。
- 长地址、图片占位和重复链接不淹没正文。确认时仍能查看完整目标。
- 只隐藏重复的地址。不同收件人和示例标记仍然可见。
- 旧版纯文本数据能继续读取，损坏的格式字段回退到纯文本。

### Task 1: 正文和界面

- [ ] 在 `tests/test_providers.py`、`tests/test_mailbox.py` 和 `tests/browser.cjs` 加入回归用例。用旧版代码在远程复现。
- [ ] 修改 `providers.py`，对 Graph 请求 HTML。提取有限的正文段落、强调和链接。在 `app.py` 和缓存路径保留可选的 `bodyBlocks`。
- [ ] 在 `public/index.html`、`public/ui.js`、`public/style.css` 和 `public/mail-body.js` 实现安全阅读、地址去重及示例提示。修改 `desktop/service.py` 校验用户确认打开的邮件链接。

### Task 2: 分页读取

- [ ] 在服务商、桌面、本机服务、数据层和浏览器用例中覆盖翻页、去重、失败重试、多账号、离线恢复及无下一页时停止。先检查远程失败结果。
- [ ] 在 `providers.py` 分别处理 Graph、Gmail 和 IMAP 的下一页。限制 Graph 地址来源。检查 IMAP 的 UIDVALIDITY。
- [ ] 在 `app.py` 和 `desktop/mailbox.py` 按账号管理进度和合并结果。避免每次翻页都向界面发送全部历史。保留原有缓存。
- [ ] 在 `public/store.js`、`public/ui.js`、`public/style.css` 和 `public/accounts.js` 补充滚动加载和手动加载，更新范围说明。

### Task 3: 双端验证

- [ ] 更新说明与安装包版本。通过远程 CI 检查 Python、Chromium、macOS 和 Windows。核对两端安装包内容和校验值。
- [ ] 对照规格复核阅读流程。交付 0.3.4 测试包，保留旧版本。记录未用真实邮箱测试的限制。

### Task 4: 修复复核发现的边界情况

- [ ] 在远程重现页面重载、邮箱代次变化、删信、超大响应、分页错误重试和长链接后的验证码问题。
- [ ] 修正进度隔离、按时间续读和缩页策略。更新界面重试与多收件人显示。使用同一套远程检查重新生成并核验双端测试包。
