# Foldmail 检查更新实施计划

> 按 Superpowers 子代理开发流程实施。主线程负责接口、集成与验收。

**目标** 在三端设置中提供分渠道检查、直接下载和 GitHub 发布页入口。

**架构** 共享 Python 服务识别版本和资产。系统适配器保存偏好与文件。共享页面只传渠道和版本。应用不接收任意下载地址。

**技术栈** Python 标准库、AppKit、Windows Shell、Android MediaStore、JavaScript、Playwright、GitHub Actions。

**规格** [检查更新规格](../specs/2026-12-18-foldmail-updates-design.md)

### 任务 1　检查可见性与分发位置

- [x] 核对发布文件、远程引用、提交身份和 Actions 日志。确认历史记录的公开范围。禁止把令牌写入仓库。
- [x] 在 `desktop/version.py` 统一定义 VERSION 和 REPOSITORY。核对各端打包字段与完整版本。

### 任务 2　查询与下载

- [x] 先在 `tests/test_updates.py` 覆盖正式版、预发布版、版本比较、平台匹配、校验和失败清理。
- [x] 在 `desktop/updates.py` 和 `desktop/release_page.py` 实现固定仓库查询、严格解析、下载与安全回退。限制响应大小、时间和跳转目标。
- [x] 在 `desktop/service.py` 中隔离更新请求。实现独立的渠道偏好和受限下载。用模拟接口测试未登录状态、非法参数和过期请求。

### 任务 3　设置与平台

- [x] 在 `tests/browser.cjs` 增加三端桥接场景。用 `public/index.html`、`public/ui.js` 和配套脚本样式实现设置、加载状态、下载状态、重试和返回。
- [x] 在 `desktop/main.py` 和 `desktop/windows_main.py` 接入菜单、偏好和系统下载目录。更新两份打包脚本。
- [x] 在 `android/app/src/main` 中接入设备偏好、后台下载和文件发布。修改 Gradle、包清单检查和设备测试。

### 任务 4　回归与交付

- [x] 更新 README。检查 Git 差异、语法和引用。本机不编译、不运行测试。
- [x] 推送独立功能分支。在远程 CI 运行 Python、Node、Playwright、macOS 启动、Windows 安装和 Android 设备检查。核对实际提交和结果。
- [x] 复查下载保护和发布可见性。说明当前版本、测试边界和仍需用户决定的事项。
