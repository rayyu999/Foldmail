# Foldmail Windows 版实施计划

> 使用 Superpowers 的 subagent-driven-development 分配独立任务。主线程负责集成和验收。

**目标** 提供 Windows x64 当前用户安装程序，保留已验收的邮箱功能。

**架构** WinForms 使用 WebView2 显示内置页面。邮件子进程复用 DesktopService 和 Mailboxes。两个进程通过标准输入输出传递 UTF-8 JSON。授权在默认浏览器完成。

**技术栈** .NET Framework 4.8、WebView2、Python 3.14 嵌入式运行环境、DPAPI、Inno Setup 和 GitHub Actions。

[Windows 版规格](../specs/2026-12-17-foldmail-windows-design.md)

## 1. 账号存储

- [x] 在 tests/test_windows_vault.py 先写读写、空目录、篡改、记录置换、删除和写入失败测试。在 desktop/windows_vault.py 实现 WindowsVault(directory) 和 VaultError。使用当前用户 DPAPI 和随机账号编号。禁止已损坏记录被覆盖。
- [x] 主线程让 desktop/mailbox.py 在 Windows 使用独立错误类型，保留 macOS 存储路径和行为。检查两种平台的错误提示。

## 2. 桌面界面

- [x] 先为 tests/browser.cjs 补充模拟 Windows 消息桥和键盘交互。再调整 public/index.html、public/accounts.js、public/ui.js 和样式。根据 window.foldmailPlatform 区分系统。沿用现有收件箱布局。
- [x] 主线程在 public/desktop.js 为 https://foldmail.invalid/index.html 接入 WebView2。发送字符串化的 {id,method,data}，接收字符串化的 [id,result,error]。macOS 保留原协议。

## 3. 原生窗口与邮件进程

- [x] 在 tests/test_windows_bridge.py 验证输入限制、错误脱敏、偏好、配置和并发。desktop/windows_main.py 实现消息循环，使用标准库和独立数据目录。
- [x] 在 tests/windows_smoke.py 编写仅注入测试副本的页面检查。windows/Foldmail.cs 创建单实例原生窗口，限制导航和通信来源，保护写信草稿，关闭时释放资源。图标从现有桌面素材生成。
- [x] 在 desktop/package_windows.py 校验预编译组件摘要并组装目录。windows/Foldmail.iss 创建当前用户安装程序。无需用户手动安装 Python。

## 4. 验收和交付

- [x] 在 .github/workflows/windows.yml 的 Windows 任务中执行 Windows 专用 unittest、编译和安装检查。在隔离目录验证启动、示例、保存、重启、离线恢复及卸载。上传已验证的安装程序和校验信息。保留原有平台回归。
- [x] 主线程使用语法和引用检查核对改动。将分支推送到现有私有仓库。检查远程 CI，取回安装程序并核对 SHA-256。更新 README.md。交付单个 EXE。
