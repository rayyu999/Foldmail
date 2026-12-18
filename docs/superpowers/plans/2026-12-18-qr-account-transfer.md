# Foldmail 跨设备扫码迁移实施计划

> 使用 Superpowers 的 subagent-driven-development 和 test-driven-development。按下列接口拆分任务，远程执行测试。

**目标**　单次配对后，用户可以选择迁移哪些邮箱。两端均确认后才可发送清单，凭据另需逐项许可。

**架构**　使用现有三端共用的 DesktopService。传输模块处理局域网和 TLS。迁移模块管理会话、账号选择及验证。设置页提供向导，Android 使用本机相机或图片。

**技术栈**　Python 3.12 及以上、TLS、WKWebView、WebView2、Android 8 及以上、GitHub Actions。

**规格**　[扫码迁移邮箱](../specs/2026-12-18-qr-account-transfer-design.md)

## 全局限制和审查重点

每次只允许一个连接。二维码有效期 120 秒，配对后有 300 秒完成传输。每帧最多 65536 字节，最多 12 个账号。禁止发送令牌、邮箱缓存和未授权凭据。禁止公开发布或改变已发布版本。当前功能分支用于提交和远程 CI。本机仅检查语法、格式和引用。

重点检查旧页面操作影响新会话、用户切换网络、配对期间重新授权、发送确认丢失和登录返回错误账号。结束时释放监听、凭据和未完成的操作。发送方只报告对端收到数据。

## 共用接口

页面通过 foldmailRequest(method, data) 操作。所有返回值均为 JSON 对象。发送方向为 send，接收方向为 receive。

- transferInfo({}) 返回 {interfaces: ["192.168.1.5"], canSend: true}。Android 的 interfaces 为空。
- transferStart({direction, address}) 在桌面显示邀请。transferStart({direction, invitation}) 在另一端连接。两种调用均立即返回当前状态。邀请是短字符串。Android 的 transferScan({source: "camera" 或 "image"}) 返回 {invitation}，随后由页面调用 transferStart。桌面使用本地二维码图片。
- transferStatus({session})、transferConfirm({session})、transferOffer({session, items})、transferAccept({session, items, remember}) 均返回当前状态。items 是用户选中的 [{id, credential: boolean}]。禁止空选。transferCancel({session}) 返回 {}。transferLogin({session, id, password?}) 在结果页发起一次登录。密码方式由用户重新输入，OAuth 方式无 password 字段。返回状态。OAuth 支持原 cancelLogin。
- 状态为 {session, direction, phase, invitation?, code?, items?, remaining?, capacity?, message?}。remaining 是剩余秒数，capacity 是接收端可选名额。phase 依次为 inviting 或 connecting、verify、waiting、choose（发送端）、waiting、preview（接收端）、importing（接收端）、results（接收端）或 sent（发送端）。失败为 error。code 是六位字符串。等待和传输中每 500 毫秒轮询，交互阶段也检查超时，避免重建当前表单。items 每项含 id、email、provider、method（oauth 或 password）、credential（是否可选）、可选 status（connected、login、skipped、failed）、message 和已成功时的 account（本机公开账号对象）。预览里已存在的账号标为 skipped。页面只向本机请求，不能接触迁移凭据。导入后把新增账号接入现有收件箱。
- desktop/transfer_transport.py 提供 interfaces(device=None) 返回私有 IPv4 字符串列表。Transport(device=None) 构造后，host(address, direction) 同步返回邀请字符串。accept() 或 join(invitation, direction) 阻塞，成功后返回六位字符串，完成 TLS、指纹、方向和邀请校验后仅保留这条连接。send(dict)、recv() -> dict 严格处理限长帧。check() 检查网络、超时和断开，失败抛异常。close() 可从其他线程中断等待。Android 的 device.transferNetworks() 返回 JSON 字符串，内容为直连 Wi-Fi 或以太网 ["192.168.1.2/24"]。device.bindTransferSocket(int fd, String localIp) 在连接前绑定到该网络并返回布尔值。Android 不生成证书，不监听。握手后两端先各发确认帧，再交换清单、选择、凭据和接收回执。

## 任务 1　传输与桌面打包

- [ ] 在 tests/test_transfer_transport.py 先覆盖错误地址、过期、指纹、重放、断开、帧长度和真实本机 TLS 握手。CI 使用隔离网络替身，应用中禁止回环。
- [ ] 实现 desktop/transfer_transport.py。用标准 TLS、临时证书和固定指纹，限制网段、接口和消息。更新 desktop/package_windows.py、desktop/package_macos.py，包含 desktop/transfer.py 和 desktop/transfer_transport.py。核对版本、依赖与校验值。
- [ ] 在 Mac 和 Windows 远程 Python 运行时检查网络和证书。确认关闭后端口不可用。

## 任务 2　账号与会话

- [ ] 在 tests/test_transfer.py 复现缺少操作入口。用两台合成设备覆盖两端确认、未选凭据、重复账号、授权变化、账号上限和 OAuth 地址不匹配。
- [ ] 在 desktop/transfer.py 建立会话和受限消息。由 desktop/service.py 接入既有登录和 Mailboxes.connect。对登录结果再核对身份。隐藏、锁定、退出时中止传输。
- [ ] 用远程测试验证阶段、取消、有限等待、结果和安全存储。

## 任务 3　Android 扫码与网络

- [ ] 在 android/app/src/androidTest 下先写二维码、网络和权限用例。更新 Android 依赖及许可、Manifest、构建文件和打包检查。
- [ ] 在原生端实现相机和本地图片识别，退出时释放。实现上文的网络接口，更新 android_backend.py 的方法白名单、transferScan 和生命周期。
- [ ] 在 Android 15 模拟器检查本机解码、拒绝权限、设置入口、应用恢复和安装包内容。

## 任务 4　设置页和账号接入

- [ ] 在 tests/browser.cjs 或其专用用例中覆盖欢迎页、收件箱、发送、预览、结果、重试和取消。验证开关默认关闭。
- [ ] 在 public 中实现迁移向导、本地二维码生成和桌面图片解码。新依赖固定版本，记录许可证。更新页面脚本、样式、设置和账号状态。保留手机返回、键盘和小屏操作。
- [ ] 在 Chromium、WKWebView 和 WebView2 验证操作链路和二维码，检查界面截图。

## 任务 5　集成与交付

- [ ] 更新 .github/workflows 下的分支触发条件及平台检查。用合成账号验证从配对到重新收信。检查界面、包内容、日志和失败恢复。
- [ ] 检查所有改动。更新 README.md 和本记录，明确实测范围。提交并推送功能分支。保留主分支和正式版。
