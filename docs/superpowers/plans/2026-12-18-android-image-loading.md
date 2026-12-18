# Android 邮件图片加载修复实施计划

> 按 Superpowers 的 executing-plans 和 test-driven-development 步骤执行。先记录失败证据，再修复对应路径。

**目标**　打开含有图片的邮件时显示有效图片。失败时提供可操作的提示。

**架构**　保留原生受限加载和 WebView 隔离。按图片编号读取。区分传输、图片校验和页面解码结果。

**工具**　Python 3.12、Android 15、Chromium、GitHub Actions。

**规格**　[图片加载修复规格](../specs/2026-12-18-android-image-loading-design.md)

## 全局约束

本机检查语法、引用、格式和交付文件。在远程 CI 构建和测试。禁用真实邮箱。仅向本项目固定的公开测试资源发起外部图片验收请求。

## 复核重点

核对图片有占位但未发起请求、网络中断、证书或地址不安全、位图被拒绝和页面解码失败五种情况。检查重试不会越过用户设置或重复请求已加载的图片。

### 任务 1　复现和定位

- [ ] 在 Android 的 device_fixture.py 和 PhoneTest.java 中加入仓库 JPEG。确认原生下载到 WebView 解码的实际结果。
- [ ] 在 tests/test_mail_images.py、tests/test_android.py 和 tests/browser.cjs 中复现图片失败。保存远程检查结果，区分网络环境与应用缺陷。

- [ ] 用模拟 VPN 验证合成地址、网络中断、私网跳转和证书错误。检查真实 Android 网络绑定接口。

### 任务 2　修复

- [ ] 根据证据调整 Device.java、mail_images.py 和 mail_reader.py。增加读取系统网络状态的普通权限。保持公开 HTTPS 和图片上限。仅向页面返回固定类别的错误。
- [ ] 在 public/rich-mail.js 处理加载、解码和重试。验证回到列表、换信和关闭自动加载后的行为。

### 任务 3　交付

- [ ] 在远程 CI 验证修复、Android 15 阅读和从 beta.6 覆盖安装。检查签名和文件摘要。
- [ ] 记录验收结果和已知限制。按用户选择交付 Android 修复包。
