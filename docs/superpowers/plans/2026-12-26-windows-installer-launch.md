# Windows 更新安装交接实施计划

按 Superpowers 执行计划逐项验证。参见[修复规格](../specs/2026-12-26-windows-installer-launch-design.md)。

**目标**　Windows 确认启动安装进程后，Foldmail 才退出。

**架构**　Python 验证下载文件。WinForms 检查草稿，调用 Windows 外壳，按请求编号回复 WebView2。Inno Setup 在应用内升级时等待旧进程退出。

**技术栈**　Python、WinForms、WebView2、JavaScript、Inno Setup、GitHub Actions。

## 共同约束

保留系统安全提示和下载来源标记。网页只提交空对象。只允许启动校验通过的安装包。本机只检查语法、引用和差异。远程编译和测试。不得执行从网络下载的安装包。保留普通退出、手动安装和其他平台的行为。

## 复核重点

- 发送中或用户取消放弃草稿时禁止启动。
- 系统启动失败或取消时，保留窗口和操作入口。
- 只信任本机校验结果。重试前拒绝被替换的文件。
- 中文目录、空格和带编号的重名文件可正常定位和启动。
- 应用退出期间，安装向导避免重复提示用户关闭应用。

### Task 1: 修复 Windows 安装交接

**文件和接口**　更新服务返回已验证的文件和摘要。Windows 桥以请求编号关联原生操作。设置页调用 installUpdate 和 revealUpdate，均传空对象。启动失败时返回状态和可用的错误码。

- [ ] 在 tests/windows_smoke.py 中让 WebView2 点击「立即安装」。用不能启动的合成文件验证窗口仍可用。用 CI 构建的本地文件验证安装进程启动和应用退出。保留下载来源检查。
- [ ] 在 tests/test_windows_bridge.py、tests/test_update_service.py 和 tests/browser.cjs 中覆盖请求编号、重试校验、取消、错误码和定位。先在功能分支运行 Windows installer 和 Foldmail checks，确认旧实现失败。
- [ ] 修改 desktop/update_service.py、desktop/windows_main.py、desktop/service.py 和 windows/Foldmail.cs。校验后只把安装指令发给宿主。复用草稿检查。移除先退出再启动的助手。让宿主返回真实结果。
- [ ] 修改 public/updates.js 和 windows/Foldmail.iss。失败后显示错误码并恢复操作。应用内启动时等待互斥量释放。保留手动覆盖安装的关闭确认。
- [ ] 在功能分支再次运行 Windows installer 和 Foldmail checks。验证通过后更新 README.md 和验证记录，核对远端提交。

## 验证记录

以工作流结果为准。区分本地生成的测试包、公开下载检查和实体设备验证。
