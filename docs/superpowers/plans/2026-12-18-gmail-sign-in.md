# Foldmail 三端 Gmail 登录实施计划

> 执行者使用 Superpowers 的 subagent-driven-development 技能逐项实施。主线程负责集成和验收。

**目标**　让 Windows、macOS 和 Android 用户直接使用 Google 授权。

**架构**　桌面复用系统浏览器与回环监听器。Android 通过原生授权桥取得短时令牌。共用账号管理、Gmail API 和加密存储。

**工具**　Python、Google Play services Auth、Java、JavaScript、GitHub Actions。

## 1. 确立验证基线

- [ ] 在 tests/test_desktop.py 断言无配置时 oauth.gmail 为真。向随机回环回调提交错误的 Host、路径和 state，预期返回 400。正确请求只调用一次 exchange。
- [ ] 在 tests/test_android.py 使用模拟设备检查 Gmail 登录、重启、续期、取消及账号错配。由远程 CI 运行 python3 -m unittest discover -s tests，确认旧实现无法通过新增用例。

## 2. 实现授权协议及界面

- [ ] 先扩展 tests/test_providers.py，再修改 providers.py。auth_url 和 exchange 接受 google_desktop=True。验证换码、刷新均不发送 Web 密钥。google_android_profile(token, expected_email) 应拒绝错误邮箱。
- [ ] 在 android/app/src/androidTest/java/com/foldmail/android/PhoneTest.java 增加模拟检查。在 android/app/build.gradle 引用 Play 服务。在同包的 Device、MainActivity 与授权辅助类实现 googleToken(email, staleToken, interactive)，返回仅供 Python 使用的 JSON。验证取消、超时和静默续期。
- [ ] 扩展 tests/browser.cjs，再修改 public/accounts.js。默认显示 Google 登录，保留应用专用密码。桌面自配入口折叠。验证两种方式切换时保留记住账号的选择。

## 3. 集成与验收

- [ ] 在 desktop/service.py 区分桌面回环和 Android 授权。在 desktop/mailbox.py 保存 google_auth 来源。只在内存中注入静默续期回调。在 android/app/src/main/python/android_backend.py 将 SDK 失败转换为固定提示。
- [ ] 更新 tests/macos_smoke.py、README.md、.env.example 和三端版本。核实 Python 语法、脚本引用、差异与 Git 提交身份。
- [ ] 在功能分支执行远程 Foldmail checks、Windows installer 和 Android APK。检查 Python、Node、Playwright、安装测试及 Android 设备结果。复核授权隔离和凭据边界，修复可复现的问题，确认最终提交的 CI 结果。
