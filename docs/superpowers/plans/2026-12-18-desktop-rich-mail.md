# 三端图文阅读和 0.3.4 正式版实施计划

> 使用 Superpowers 的 executing-plans 和 test-driven-development。按顺序完成各项检查，在发布前执行 verification-before-completion。

**目标**　把 Android beta.7 已验证的邮件阅读功能用于两种桌面系统。发布三端正式版。

**架构**　共用 Python 解析器、图片校验、阅读会话和 Shadow DOM。应用通过原生桥按编号读取图片。平台代码只处理设置、可见性、网络接口和打包。

**环境**　Python、WKWebView、WebView2、Android 15、Chromium 和 GitHub Actions。

**规格**　[三端图文阅读](../specs/2026-12-18-desktop-rich-mail-design.md)

## 任务 1　复现桌面缺失的阅读功能

- [ ] 在 tests/test_desktop.py 和 tests/test_windows_bridge.py 增加接口、缓存、链接和设置用例。确认自动收信和账号切换不会触发外部下载。
- [ ] 在 tests/browser.cjs、tests/macos_smoke.py 和 tests/windows_smoke.py 中加入合成来信。在远程运行实际安装包。复现桌面版缺少图文和图片开关的问题。

## 任务 2　共用阅读模块

- [ ] 将 mail_reader.py、rich_parser.py 和 mail_images.py 移至仓库根目录。更新 android/app/build.gradle、desktop/package_macos.py 和 desktop/package_windows.py。三端只打包一份实现。
- [ ] 在 desktop/service.py 统一处理 mailContent、mailImage、closeMailContent、imageSettings、setImageSettings 和 openMailLink。使用平台偏好存储。保留 Android 设备状态、离线回退和账号隔离。
- [ ] 在 desktop/image_network.py 核对系统隧道。用模拟路由验证接口绑定、断开、伪造和混合地址。核对真实公网图片的下载和解码。
- [ ] 在 public/rich-mail.js、public/ui.js 和 public/updates.js 中接入两种桌面系统。验证主动打开、自动预览、单封授权、切换和重试。检查桌面阅读截图。

## 任务 3　验证和发布

- [ ] 将 desktop/version.py 的两个版本改为 0.3.4。递增 macOS 构建号和 Android 版本代码。更新 android/device_check.sh，使用已发布 beta.7 的摘要，验证 30407 到 30408 的覆盖安装。
- [ ] 在 release/v0.3.4 分支运行 Foldmail checks、Windows installer 和 Android APK。核对同一源码提交、系统安装、重启、离线阅读和三端产物摘要。使用原 Android 测试证书签名。
- [ ] 创建 v0.3.4 发布草稿。验证五个附件和提交后发布为最新正式版。使用旧客户端匿名检查和下载。更新 README.md 和验收记录。保留原有发布文件。
