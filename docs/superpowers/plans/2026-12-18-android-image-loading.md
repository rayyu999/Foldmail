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

- [x] 在 Android 的 device_fixture.py 和 PhoneTest.java 中加入仓库 JPEG。确认原生下载到 WebView 解码的实际结果。
- [x] 在 tests/test_mail_images.py、tests/test_android.py 和 tests/browser.cjs 中复现图片失败。保存远程检查结果，区分网络环境与应用缺陷。
- [x] 用模拟 VPN 验证合成地址、网络中断、私网跳转和证书错误。检查真实 Android 网络绑定接口。

### 任务 2　修复

- [x] 根据证据调整 Device.java、mail_images.py 和 mail_reader.py。增加读取系统网络状态的普通权限。保持公开 HTTPS 和图片上限。仅向页面返回固定类别的错误。
- [x] 在 public/rich-mail.js 处理加载、解码和重试。验证回到列表、换信和关闭自动加载后的行为。

### 任务 3　交付

- [x] 在远程 CI 验证修复、Android 15 阅读和从 beta.6 覆盖安装。检查签名和文件摘要。
- [x] 记录验收结果和已知限制。按用户选择交付 Android 修复包。

## 验收记录

- [浏览器复现](https://github.com/rayyu999/Foldmail/actions/runs/50258870119)确认，beta.6 加载失败后没有重试入口。[服务复现](https://github.com/rayyu999/Foldmail/actions/runs/50259526650)确认，模拟 VPN 返回虚拟地址时，beta.6 拒绝加载且没有给出原因。
- [首轮设备检查](https://github.com/rayyu999/Foldmail/actions/runs/50260338359)验证了公开 JPEG 下载、WebView 解码和网络绑定接口。测试通过 Android 的普通网络请求仓库中固定版本的文件。VPN 状态和虚拟地址使用模拟数据。未访问真实邮箱，未在用户手机或特定 Clash 配置上验证。
- [离开阅读页的回归用例](https://github.com/rayyu999/Foldmail/actions/runs/50260865809)复现了切换到后台后仍跟随图片重定向的行为。应用现在会在解析域名、连接和发送请求前检查当前阅读授权。
- [服务和界面检查](https://github.com/rayyu999/Foldmail/actions/runs/50261112347)对应提交 `8d66b45`。验证了 VPN 虚拟地址、网络中断、私网跳转、证书错误、解码失败、重试、折叠版面和单封邮件的图片授权。检查了 360 像素宽的正常阅读页和重试提示。已成功显示的图片不会因重试而重新下载。
- [Android 15 设备检查](https://github.com/rayyu999/Foldmail/actions/runs/50261112366)对应同一提交。模拟器显示了仓库中的 108×108 JPEG。测试使用同一把临时密钥重签两版 APK，完成从 30406 到 30407 的覆盖安装。更新后启动成功。系统安装确认和取消用例单独运行并通过。
- [Android 0.3.4-beta.7](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.4-beta.7)指向提交 `8d66b45`。最终包通过 v2、v3 签名和 16 KiB 对齐校验。签名证书与 beta.3、beta.5、beta.6 一致。APK 大小为 38,840,040 字节。[校验文件](https://github.com/rayyu999/Foldmail/releases/download/v0.3.4-beta.7/SHA256SUMS.txt)与 APK 同时发布。
- 公开直链和 beta.6 更新程序均可匿名下载 APK。两份文件均与本地签名包逐字节一致。预发布渠道返回 beta.7。正式渠道仍返回 0.3.3。beta.6 标签和附件摘要未变。
