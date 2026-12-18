# Android Gmail 收信修复实施计划

> 使用 Superpowers 的 executing-plans 和 test-driven-development 技能执行。按项记录验收结果。

**目标**　收信中断时显示已取得的邮件，让用户可重试失败页。

**架构**　服务商模块管理本页的 HTTPS 连接与重试。邮箱模块只合并已取得的邮件。已有错误栏提供重试入口。

**工具**　Python 3.12、JavaScript、Android、GitHub Actions。

**规格**　[Android Gmail 断线收信修复](../specs/2026-12-18-android-gmail-sync-design.md)

## 约束

仅改变 Android 原生 Google 账号的收信。每次读取最多重试一次，每页最多重试两次。连续或累计两封邮件读取失败时停止。发送、授权校验、桌面渠道和本机凭据格式保持不变。仅远程构建和运行测试。

## 复核重点

- 连接失效时，新请求使用新连接。每批结束后关闭连接。
- 证书验证、授权失败和跳转不得触发不安全重试。
- 不完整的第一页不得清空缓存、标记或更新成功时间。
- 未完成的历史页在重试时使用原游标，不得跳页。
- 空结果与全部读取失败必须区分。错误不得泄露邮件或令牌。

### Task 1: 恢复收信并验证缓存与分页

- [ ] 在 tests/test_providers.py、tests/test_android.py 和 tests/store.test.cjs 模拟短暂中断、连续错误、证书失败、连接复用、历史页重试、发送失败和缓存恢复。旧版必须在远程 Foldmail checks 中暴露整页失败。
- [ ] 更新 providers.py 的 Android Gmail 读取流程。限定主机与 GET 方法。复用同一页的连接。分类报告列表和详情错误。用 InboxPage 标记不完整的结果。
- [ ] 更新 desktop/mailbox.py 的 Mailbox.merge 和 public/store.js 的 syncOne。部分结果只增量合并。重试保留 more 参数。保留缓存并验证重新启动后的分页。
- [ ] 在 android/app/src/debug/python/device_fixture.py 与 PhoneTest.java 的模拟邮箱中加入短暂断线。保留原有验证。更新 android/app/build.gradle、desktop/version.py、README.md 和 Android 工作流的分支范围。
- [ ] 用 git diff --check、Python 语法和 JavaScript 语法检查变更。推送修复分支。确认远程 Foldmail checks 和 Android APK 对同一提交均通过。独立复核差异。

## 交付

核对 APK 内容、签名、版本和 SHA-256。上传 Android 预发布草稿。核对两个附件后发布。用 beta.4 的更新程序下载并验证摘要。保留正式版 0.3.3。
