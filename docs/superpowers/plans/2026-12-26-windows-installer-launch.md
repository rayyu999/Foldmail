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

### 任务 1　修复 Windows 安装交接

**文件和接口**　更新服务返回已验证的文件和摘要。Windows 桥以请求编号关联原生操作。设置页调用 installUpdate 和 revealUpdate，均传空对象。启动失败时返回状态和可用的错误码。

- [x] 在 tests/windows_smoke.py 中让 WebView2 点击「立即安装」。用不能启动的合成文件验证窗口仍可用。用 CI 构建的本地文件验证安装进程启动和应用退出。保留下载来源检查。
- [x] 在 tests/test_windows_bridge.py、tests/test_update_service.py 和 tests/browser.cjs 中覆盖请求编号、重试校验、取消、错误码和定位。先在功能分支运行 Windows installer 和 Foldmail checks，确认旧实现失败。
- [x] 修改 desktop/update_service.py、desktop/windows_main.py、desktop/service.py 和 windows/Foldmail.cs。校验后只把安装指令发给宿主。复用草稿检查。移除先退出再启动的助手。让宿主返回真实结果。
- [x] 修改 public/updates.js 和 windows/Foldmail.iss。失败后显示错误码并恢复操作。应用内启动时等待互斥量释放。保留手动覆盖安装的关闭确认。
- [x] 在功能分支再次运行 Windows installer 和 Foldmail checks。验证通过后更新 README.md 和验证记录，核对远端提交。

## 验证记录

### 2026 年 12 月 26 日　复现和复核

- 在[旧版 Windows 窗口测试](https://github.com/rayyu999/Foldmail/actions/runs/51891598370)中，点击「立即安装」后，合成文件无法启动。Foldmail 仍以退出码 0 关闭。[桥接测试](https://github.com/rayyu999/Foldmail/actions/runs/51891686485)确认，旧版在宿主报告启动结果前就返回了 `opened`。
- [Windows 文件占用测试](https://github.com/rayyu999/Foldmail/actions/runs/51893697095)复现了临时读取失败后丢失下载记录的问题。修复后，应用保留记录。下次请求会重新校验文件。文件缺失、类型异常、长度或摘要不符时，应用仍会要求重新下载。
- [原生对话框日志](https://github.com/rayyu999/Foldmail/actions/runs/51893618972)显示，测试等待的单个「确定」按钮编号为 2。测试现已兼容编号 1 和 2，并检查对话框所属的进程。[后续测试](https://github.com/rayyu999/Foldmail/actions/runs/51893957931)复现了编辑框缺失时仍尝试启动安装包的问题。修复后，只有明确无草稿或用户同意放弃草稿时才能启动安装包。

### 同一代码提交的远程验证

验证分支为 `fix/windows-installer-launch`。代码提交为 `357564c`。

- [Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/51894214510) 通过。测试用独占句柄锁定安装包时，应用保留下载记录。测试释放句柄后，重试通过校验。测试还覆盖了请求编号、临时读取错误、文件被删除、替换或修改的情况。
- 在安装副本的 WebView2 中，测试点击「立即安装」。合成文件连续两次启动失败。设置页显示 Windows 错误码。测试随后点击「定位安装包」，收到系统定位成功的结果。路径包含中文、空格和重名编号。
- 发送中、拒绝丢弃草稿、同意退出后启动失败、找不到编辑框或发送按钮时，窗口保持打开。测试逐项检查了草稿窗口和主题。测试改用本次 CI 构建的安装包后，Foldmail 正常退出。测试检测到可见的 Inno Setup 向导。另一个用例验证了静默覆盖安装会正常关闭运行中的副本。卸载后，测试用户数据仍在。
- [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/51894214063) 的 Linux、浏览器和 macOS 任务通过。Linux 发现 308 项 Python 用例，跳过 31 项。13 项数据层用例通过。浏览器测试覆盖取消、错误码、重试、定位和安装包失效。macOS 通过打包、签名校验、启动、阅读和离线恢复检查。该分支按条件跳过 `public-download` 任务。
- [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/51894219050) 通过。Android 15 模拟器完成 24 项设备测试。工作流另行验证了系统更新确认与取消，以及发布构建启动后显示账号选项。

### 验证范围

本机只检查语法、引用和差异。安装启动测试使用 CI 生成的本地文件，直接登记测试文件路径。下载和来源标记由独立用例验证。Windows 工作流另行下载公开的 0.3.5 安装包，核对长度、SHA-256 和 `ZoneId=3`，未运行该文件。

未在实体电脑上操作 SmartScreen 或取消系统启动提示。浏览器用例模拟取消结果。旧助手未保留 Windows 错误码，无法确认用户电脑上启动失败的具体原因。在向导内取消安装不会恢复已退出的窗口。功能分支合入后已随 [v0.3.6-beta.6 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.6)（版本提交 `1c5eb38`）发布，发布包摘要与三端验证见 [Windows 更新下载记录](2026-12-18-windows-update-download.md)。
