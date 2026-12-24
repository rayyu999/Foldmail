# 后台收信和系统通知实施计划

按 Superpowers 分工实施，主线程负责收信逻辑和集成。参见[功能规格](../specs/2026-12-24-background-mail-design.md)。

**目标**　在三端按本机开关和频率后台收信，只为新增未读邮件发出数量通知。

**架构**　共享 Python 服务负责配置、同步和去重。桌面使用运行中的服务线程，Android 使用系统任务。网页仅管理设置、更新缓存和处理收件箱导航。

**技术栈**　Python、JavaScript、Windows Forms、PyObjC、Android Java、GitHub Actions。

## 接口和约束

- 桥接方法 `receiveSettings` 读取，`setReceiveSettings` 保存完整对象 `{background, interval, notifications}`。布尔值严格校验。频率为整数分钟，桌面允许 5、15、30、60，Android 允许 15、30、60。默认均关闭，间隔 15 分钟。使用 `preferences.stringForKey_("Receiving")` 和 `setObject_forKey_(jsonText, "Receiving")` 持久化。
- `service.receiving.bind(notify=fn, changed=fn, permission=fn, settings_changed=fn)` 各回调可选。notify(count) 只接收整数。changed() 表示后台缓存已更新。permission() 在用户开启提醒时返回布尔值。settings_changed(settings) 在保存设置时更新系统调度。桌面调用 `service.receiving.start_desktop()`。手机调用 `service.receiving.poll()`，自行确保任务仍有效。状态由 `service.receiving.settings()` 读取。
- 后台更新发出 `window.dispatchEvent(new Event("foldmailInboxChanged"))`。点击系统提醒触发 `window.foldmailMenu("inbox")`。不得从网页接收通知正文。原有自动收信保留前台 5 分钟逻辑。

## 任务与复核重点

- [x] 在 `tests/test_receiving.py` 先覆盖初始值、持久化、无效间隔、无授权、首次同步、翻页、跨邮箱去重、延迟回包。实现 `desktop/receiving.py`、`desktop/mailbox.py`、`desktop/service.py`。复用邮箱锁，停用后不得发出迟到提醒。
- [x] 在 `tests/browser.cjs` 和 `tests/store.test.cjs` 先覆盖设置开关、拒绝权限、频率选项、恢复缓存和通知导航。修改 `public/updates.js`、`public/updates.css`、`public/store.js`、`public/ui.js`。保护弹窗和草稿。
- [x] 在 `tests/test_windows_bridge.py` 和桌面安装包测试中验证两个原生适配器。修改 `desktop/main.py`、`desktop/windows_main.py`、`windows/Foldmail.cs` 和两端打包文件。检查最小化、点击通知和正常退出。
- [x] 在 `android/` 的设备测试和 `tests/test_android.py` 中先验证调度、权限和存储。接入 Android 原生任务、通知与 Python 桥。确保无 Activity 时可加载已保存账号，前后台不出现两个写入同一邮箱的服务。
- [x] 本机只做语法、引用和差异检查。用独立功能分支的 Foldmail checks、Windows installer 和 Android APK 检查收信与回归。更新 README，记录实际验证范围。

## 验证记录

三条工作流均验证了 `feat/background-mail` 分支的提交 `b9f4a9d`。

- [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/51559846933) 首次运行时，GitHub 因 macOS arm64 测试机容量不足取消了 `desktop` 任务。12 月 24 日 10:08 UTC 单独重跑该任务。10:19 UTC，[第 2 次运行](https://github.com/rayyu999/Foldmail/actions/runs/51559846933/attempts/2) 完成。`check`、`browser` 和 `desktop` 均通过。macOS 检查涵盖打包、签名校验和应用启动。工作流按分支条件跳过了 `public-download`。
- Linux 发现 305 项 Python 用例，其中 275 项通过，30 项因平台等条件跳过。13 项数据层用例通过。浏览器用例验证三端设置、320 像素屏幕、键盘焦点、权限拒绝、通知点击和草稿保护。
- 在 [Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/51559858385) 中验证账号存储、设置重启恢复、安装、最小化后收信、恢复窗口后读取缓存和卸载。
- 回归用例覆盖收信期间关闭提醒、关闭后台收信、断开账号和修改间隔。Gmail 使用服务端接收时间识别新邮件。发件人的日期仍用于显示。部分收信成功后，重试只提醒刚补到的邮件。
- 在 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/51559851251) 中通过 Android 15 模拟器检查。四项新用例验证无界面读取加密邮箱、拒绝通知权限后保留调度、恢复窗口与点击通知，以及六个网络线程均忙时在退出前停用任务。另行检查安装确认和发布包启动。
- 按照约定，本机只核对语法、引用、差异和远程截图。测试使用模拟账号。未使用私人邮箱。未在实体设备上等待完整收信周期，未人工确认系统横幅或 Windows 气泡点击。macOS 测试使用模拟通知中心。系统省电和勿扰策略仍可能影响提醒时间和展示。
