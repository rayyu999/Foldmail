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

- transferInfo({}) 返回 {interfaces: ["192.168.1.5"], canSend: true}。Android 的 interfaces 为空。系统授权后若页面被重新创建，可通过 resume 字段恢复本次导入结果。
- transferStart({direction, address}) 在桌面显示邀请。transferStart({direction, invitation, localAddress?}) 在另一端连接。电脑有多个网卡时，localAddress 指定本机网卡地址。两种调用均立即返回当前状态。邀请是短字符串。Android 的 transferScan({source: "camera" 或 "image"}) 返回 {invitation}，随后由页面调用 transferStart。桌面使用本地二维码图片。
- transferStatus({session})、transferConfirm({session})、transferOffer({session, items})、transferAccept({session, items, remember}) 均返回当前状态。items 是用户选中的 [{id, credential: boolean}]。禁止空选。transferCancel({session}) 返回 {}。transferLogin({session, attempt, id, password?}) 在结果页发起一次登录。密码方式由用户重新输入，OAuth 方式无 password 字段。每次尝试完成后返回新的 attempt。transferCancelLogin({session, attempt}) 只取消本次登录，不影响后续尝试。
- 状态为 {session, direction, phase, invitation?, code?, items?, remaining?, capacity?, message?, attempt?}。remaining 是剩余秒数，capacity 是接收端可选名额。phase 依次为 inviting 或 connecting、verify、waiting、choose（发送端）、waiting、preview（接收端）、importing（接收端）、results（接收端）或 sent（发送端）。失败为 error。code 是六位字符串。等待和传输中每 500 毫秒轮询，交互阶段也检查超时，避免重建当前表单。items 每项含 id、email、provider、method（oauth 或 password）、credential（是否可选）、可选 status（connected、login、skipped、failed）、message 和已成功时的 account（本机公开账号对象）。预览里已存在的账号标为 skipped。页面只向本机请求，不能接触迁移凭据。导入后把新增账号接入现有收件箱。
- desktop/transfer_transport.py 提供 interfaces(device=None) 返回私有 IPv4 字符串列表。Transport(device=None) 构造后，host(address, direction) 同步返回邀请字符串。accept() 或 join(invitation, direction, local_address=None) 阻塞，成功后返回六位字符串，完成 TLS、指纹、方向和邀请校验后仅保留这条连接。send(dict, guard) 在写入前复核账号。recv() 返回字典。两者都限制帧长度。finish_receive() 在收到完整数据后发送回执并关闭连接。check() 在连接期间检查网络、超时和断开，在导入期间继续检查原网络和超时。close() 可从其他线程中断等待。Android 的 device.transferNetworks() 返回 JSON 字符串，内容为直连 Wi-Fi 或以太网 ["192.168.1.2/24"]。device.bindTransferSocket(int fd, String localIp) 在连接前绑定到该网络并返回布尔值。Android 不生成证书，不监听。握手后两端先各发确认帧，再交换清单、选择、凭据和接收回执。

## 任务 1　传输与桌面打包

- [x] 在 tests/test_transfer_transport.py 先覆盖错误地址、过期、指纹、重放、断开、帧长度和真实本机 TLS 握手。CI 使用隔离网络替身，应用中禁止回环。
- [x] 实现 desktop/transfer_transport.py。用标准 TLS、临时证书和固定指纹，限制网段、接口和消息。更新 desktop/package_windows.py、desktop/package_macos.py，包含 desktop/transfer.py 和 desktop/transfer_transport.py。核对版本、依赖与校验值。
- [x] 在 Mac 和 Windows 远程 Python 运行时检查网络和证书。确认关闭后端口不可用。

## 任务 2　账号与会话

- [x] 在 tests/test_transfer.py 复现缺少操作入口。用两台合成设备覆盖两端确认、未选凭据、重复账号、授权变化、账号上限和 OAuth 地址不匹配。
- [x] 在 desktop/transfer.py 建立会话和受限消息。由 desktop/service.py 接入既有登录和 Mailboxes.connect。对登录结果再核对身份。隐藏、锁定、退出时中止传输。
- [x] 用远程测试验证阶段、取消、有限等待、结果和安全存储。

## 任务 3　Android 扫码与网络

- [x] 在 android/app/src/androidTest 下先写二维码、网络和权限用例。更新 Android 依赖及许可、Manifest、构建文件和打包检查。
- [x] 在原生端实现相机和本地图片识别，退出时释放。实现上文的网络接口，更新 android_backend.py 的方法白名单、transferScan 和生命周期。
- [x] 在 Android 15 模拟器检查本机解码、拒绝权限、设置入口、应用恢复和安装包内容。

## 任务 4　设置页和账号接入

- [x] 在 tests/browser.cjs 或其专用用例中覆盖欢迎页、收件箱、发送、预览、结果、重试和取消。验证开关默认关闭。
- [x] 在 public 中实现迁移向导、本地二维码生成和桌面图片解码。新依赖固定版本，记录许可证。更新页面脚本、样式、设置和账号状态。保留手机返回、键盘和小屏操作。
- [x] 在 Chromium、WKWebView 和 WebView2 验证操作链路和二维码，检查界面截图。

## 任务 5　集成与交付

- [x] 更新 .github/workflows 下的分支触发条件及平台检查。用合成账号验证从配对到重新收信。检查界面、包内容、日志和失败恢复。
- [x] 检查所有改动。更新 README.md 和本记录，明确实测范围。提交并推送功能分支。保留主分支和正式版。

## 验收记录

功能分支为 `feat/qr-account-transfer`。开发起点是 `de43dd5`。本次不合入主分支，也不发布安装包。正式版 0.3.5 的宽版邮件修复由另一个提交交付。两组改动的合并预览无冲突。

### 关键回归

- [首次接口检查](https://github.com/rayyu999/Foldmail/actions/runs/50297456426) 复现新设备无法进入迁移流程。[首次页面检查](https://github.com/rayyu999/Foldmail/actions/runs/50298063607) 复现缺少迁移入口。
- [账号变更检查](https://github.com/rayyu999/Foldmail/actions/runs/50299902302) 复现断开邮箱后仍能发送旧授权码。发送端现已在每次写入前核对账号。每次登录都有独立标识，取消后可以重试。
- [锁屏和切网检查](https://github.com/rayyu999/Foldmail/actions/runs/50301519394) 复现回执阶段切换网络后继续导入。取消会先撤销当前操作，再等待邮箱锁。接收端关闭 TLS 后继续检查原网络，直至已接收的授权码验证完毕。
- [Android 设备报告](https://github.com/rayyu999/Foldmail/actions/runs/50301519408) 显示桌面截图可解码。模拟器的 Pixel Launcher 和 [Messages](https://github.com/rayyu999/Foldmail/actions/runs/50301845145) 无响应对话框会遮挡相机权限提示。测试只在模拟器上处理这两个已知对话框。用例仍要求拒绝相机权限、选择图片、核对数字并验证暂停断开。

### 远程验证

代码提交为 [00fc794](https://github.com/rayyu999/Foldmail/commit/00fc794)。最后两次提交仅更新 Android 模拟器用例。安装包沿用开发起点的版本标识，只用于验证。

| 平台 | 检查范围 |
| --- | --- |
| [服务、Chromium 和 macOS](https://github.com/rayyu999/Foldmail/actions/runs/50303078144) | Linux 收集 272 项 Python 用例，通过 246 项，跳过 26 项。Chromium 检查登录重试和 320 像素宽的 12 项清单。Mac 通过 42 项迁移检查并验证签名、原生窗口和磁盘映像。 |
| [Windows](https://github.com/rayyu999/Foldmail/actions/runs/50303078197) | 通过 42 项迁移检查。另验证本机存储、安装、WebView2 配对、导入、离线重开和卸载。 |
| [Android](https://github.com/rayyu999/Foldmail/actions/runs/50303078132) | 通过两个架构的安装包内容、可选相机、调试模块隔离和启动检查。Android 15 模拟器上的 6 项迁移用例均通过，涵盖摄像头权限、图片选择、桌面截图识别和生命周期。 |

[Android 上一轮验证](https://github.com/rayyu999/Foldmail/actions/runs/50302422649) 已完成相机拒绝、选图和切后台测试。最终设备报告共 19 项，18 项通过，另 1 项安装器确认用例在配置安装权限后单独执行并通过。测试使用独立应用标识。

复核了桌面邀请、六位核对码和两种窗口宽度的清单截图。滚到最后一项时，固定的操作栏不会遮挡邮箱或记住账号的选项。Mac 的 DMG 和 ZIP、Windows 的安装程序均与各自工作流的 SHA-256 清单一致。Mac 安装包中的迁移模块、界面脚本、样式、二维码库和许可证与代码提交逐字节一致。

### 范围

桌面安装包使用各自的原生 WebView 和隔离的测试副本。TLS 测试使用临时证书和回环连接。仅测试代码替换网卡、地址限制及服务商。应用保留局域网接口和私有 IPv4 限制。Android 接口与桌面服务的双向测试使用模拟手机存储。Android 模拟器使用合成相机帧、桌面二维码截图和模拟对端。

未用实际邮箱登录。未在实体手机和两台不同系统的电脑之间实测局域网互通、摄像头取景、网络漫游或特定 VPN。桌面端通过系统网络通知和接口信息识别网络变化。若系统未报告变化且网卡、地址和掩码完全相同，应用可能无法识别网络切换。

### 0.3.6-beta.2 发布记录

- 功能分支已合入发布分支 `release/v0.3.6-beta.2`（合并提交 `19b4513`，版本提交 `4b3b85e`），与 0.3.5 宽版邮件修复、表格排版修复和 Windows 更新下载修复一起发布为 [v0.3.6-beta.2 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.2)。0.3.5 正式版保持不变。
- [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50434562141)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50434562146) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50434562250) 通过。Android 工作流前两次因 Maven Central 返回 429 无法下载新增的 CameraX 和 ZXing 依赖而失败，第三次重跑通过，未修改依赖配置。Android 在 Android 15 模拟器上验证了迁移用例及从公开 0.3.6-beta.1 APK 重签后的 30410→30411 覆盖安装。
- 发布包大小和 SHA-256：Android `aef72a2719fe0acf31e4ea4a132ffe30467a2d776a2c2d08eec80cfb2b62792a`（40,579,794 字节），Windows `56418d088eb2818c89dfb5fc8e50c39ae7ec016204129e51933ba6a359073981`（15,453,620 字节），Mac DMG `be67cf4a53607d783dc3c70d4f0a2bc520498d79ad4484547ab764d402309672`（20,379,719 字节），Mac ZIP `73a78d667760efc498590cf549c39ba9520d2bdd7cffe77e159aee6ec205251c`（17,576,647 字节）。Android 签名证书与之前版本一致，v2/v3 和 16 KiB 对齐通过；Mac 构建号 12，DMG 与 ZIP 内容一致，临时签名校验通过；Windows 安装器版本 0.3.6.0。
- 公开下载与旧客户端：0.3.5 和 0.3.6-beta.1 的三端客户端在预发布渠道均看到 v0.3.6-beta.2 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.2/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。
- 实测范围不变：未连接真实邮箱，未在实体手机与另一台电脑之间实测局域网互通、摄像头取景、网络漫游或特定 VPN。
- 一次性迁移邮箱继续包含在 [v0.3.6-beta.3 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.3) 中（版本提交 `a789544`，最终提交 `8e790d7`），迁移代码未改。Android 签名版本代码 30412，Mac 构建号 13，Windows 安装器 0.3.6.0；[Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50441906535) 首次运行因模拟器媒体库重复插入失败，同一提交重跑通过。
- 一次性迁移邮箱继续包含在 [v0.3.6-beta.4 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.4) 中（提交 `ea88d46`），迁移传输、界面和局域网限制未改。Android 签名版本代码 30413，Mac 构建号 14，Windows 安装器 0.3.6.0；[Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50446446889) 验证 30412→30413 覆盖安装。迁移仍只支持同一局域网直连，不使用云端中转。
- 一次性迁移邮箱继续包含在 [v0.3.6-beta.5 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.5) 中（提交 `c2cbfa3`），迁移传输、界面和局域网限制未改。Android 签名版本代码 30414，Mac 构建号 15，Windows 安装器 0.3.6.0；[Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50581430400) 验证 30413→30414 覆盖安装。迁移仍只支持同一局域网直连，不使用云端中转。
