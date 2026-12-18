# 三端图文阅读和 0.3.4 正式版实施计划

> 使用 Superpowers 的 executing-plans 和 test-driven-development。按顺序完成各项检查，在发布前执行 verification-before-completion。

**目标**　把 Android beta.7 已验证的邮件阅读功能用于两种桌面系统。发布三端正式版。

**架构**　共用 Python 解析器、图片校验、阅读会话和 Shadow DOM。应用通过原生桥按编号读取图片。平台代码只处理设置、可见性、网络接口和打包。

**环境**　Python、WKWebView、WebView2、Android 15、Chromium 和 GitHub Actions。

**规格**　[三端图文阅读](../specs/2026-12-18-desktop-rich-mail-design.md)

## 任务 1　复现桌面缺失的阅读功能

- [x] 在 tests/test_desktop.py 和 tests/test_windows_bridge.py 增加接口、缓存、链接和设置用例。确认自动收信和账号切换不会触发外部下载。
- [x] 在 tests/browser.cjs、tests/macos_smoke.py 和 tests/windows_smoke.py 中加入合成来信。在远程运行实际安装包。复现桌面版缺少图文和图片开关的问题。

## 任务 2　共用阅读模块

- [x] 将 mail_reader.py、rich_parser.py 和 mail_images.py 移至仓库根目录。更新 android/app/build.gradle、desktop/package_macos.py 和 desktop/package_windows.py。三端只打包一份实现。
- [x] 在 desktop/service.py 统一处理 mailContent、mailImage、closeMailContent、imageSettings、setImageSettings 和 openMailLink。使用平台偏好存储。保留 Android 设备状态、离线回退和账号隔离。
- [x] 在 desktop/image_network.py 核对系统隧道。用模拟路由验证接口绑定、断开、伪造和混合地址。核对真实公网图片的下载和解码。
- [x] 在 public/rich-mail.js、public/ui.js 和 public/updates.js 中接入两种桌面系统。验证主动打开、自动预览、单封授权、切换和重试。检查桌面阅读截图。

## 任务 3　验证和发布

- [x] 将 desktop/version.py 的两个版本改为 0.3.4。递增 macOS 构建号和 Android 版本代码。更新 android/device_check.sh，使用已发布 beta.7 的摘要，验证 30407 到 30408 的覆盖安装。
- [x] 在 release/v0.3.4 分支运行 Foldmail checks、Windows installer 和 Android APK。核对同一源码提交、系统安装、重启、离线阅读和三端产物摘要。使用原 Android 测试证书签名。
- [x] 创建 v0.3.4 发布草稿。验证五个附件和提交后发布为最新正式版。使用旧客户端匿名检查和下载。更新 README.md 和验收记录。保留原有发布文件。

## 验收记录

- [桌面服务和 Mac 复现](https://github.com/rayyu999/Foldmail/actions/runs/50270460534)确认旧版缺少图文缓存和阅读接口。WKWebView 没有显示内嵌图片。[Windows 复现](https://github.com/rayyu999/Foldmail/actions/runs/50270460433)确认旧版没有保存图片设置。
- [虚拟地址复现](https://github.com/rayyu999/Foldmail/actions/runs/50271084138)确认，仅共用 Android 阅读模块时，桌面端仍会拦截 VPN 分配的虚拟地址。[Windows 套接字检查](https://github.com/rayyu999/Foldmail/actions/runs/50271396954)发现，系统接收网络字节序的接口编号，读回时返回主机字节序的整数。两端在连接前都要核对接口编号和路由。
- 以下三项验收均来自发布分支的提交 `d9f86f2`。测试使用合成邮件和仓库中固定版本的公开 JPEG。VPN 的地址分配和隧道路由使用模拟数据。Mac 和 Windows 使用真实回环路由和套接字检查接口绑定。未连接真实邮箱，未在用户设备或特定 Clash 配置上实测。
- [服务、界面和 Mac](https://github.com/rayyu999/Foldmail/actions/runs/50271646534)通过。检查了桌面自动预览、主动打开、图片重试和单封授权。WKWebView 显示了原信配色、24 像素内嵌图和 108×108 外部 JPEG。关闭自动加载并重启后，仍然显示已保存的内嵌图。DMG 和 ZIP 中的应用内容一致，版本为 0.3.4，构建号为 9。两份应用都通过临时签名校验。未经 Apple 公证。
- [Windows](https://github.com/rayyu999/Foldmail/actions/runs/50271646566)通过。安装器和主程序的版本均为 0.3.4。安装后在 WebView2 中检查图文显示、追踪像素过滤、图片设置和离线重开。卸载成功。安装包未使用发布者证书签名。
- [Android 15](https://github.com/rayyu999/Foldmail/actions/runs/50271646603)通过。模拟器显示了公开 JPEG。系统安装确认和取消用例单独运行并通过。CI 核对 beta.7 的公开摘要，用同一把临时密钥重签两版 APK，完成从 30407 到 30408 的覆盖安装并启动。正式 APK 使用原测试密钥离线签名。证书与 beta.3、beta.5、beta.6 和 beta.7 一致。v2、v3 签名和 16 KiB 对齐校验通过。
- [0.3.4 正式版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.4)已于 2026 年 12 月 18 日在 GitHub 发布，并标记为最新正式版。标签指向 `d9f86f2`。发布前后核对了 APK、DMG、ZIP、Windows 安装程序和 [SHA-256 校验文件](https://github.com/rayyu999/Foldmail/releases/download/v0.3.4/SHA256SUMS.txt)的文件名、长度和摘要。beta.7 的标签和附件摘要未变。
- 从桌面 beta.3 和 Android beta.7 标签提取更新程序。正式版和预发布版渠道都将 0.3.4 识别为可升级的正式版。三端更新程序匿名下载了 DMG、Windows 安装程序和 APK。另用公开链接下载 ZIP 和校验文件。五个文件均与发布前的文件逐字节一致。四个二进制文件均通过 SHA-256 校验。
