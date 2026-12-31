# Foldmail

Foldmail 支持 Android、Windows 和 macOS。你可以在一个收件箱中收取、搜索、自动分类和回复多个账号的邮件。

**[0.3.5 正式版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.5)** · [Android APK](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/Foldmail-0.3.5-Android.apk) · [Mac DMG](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/Foldmail-0.3.5-macOS-arm64.dmg) · [Windows 安装包](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/Foldmail-0.3.5-Windows-x64-Setup.exe) · [SHA-256 校验值](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/SHA256SUMS.txt)

**[0.3.6-beta.9 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.9)** · [Android APK](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.9/Foldmail-0.3.6-beta.9-Android.apk) · [Mac DMG](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.9/Foldmail-0.3.6-beta.9-macOS-arm64.dmg) · [Windows 安装包](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.9/Foldmail-0.3.6-beta.9-Windows-x64-Setup.exe) · [SHA-256 校验值](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.9/SHA256SUMS.txt)

0.3.6-beta.9 预发布版新增垃圾邮件与收件箱的服务端同步操作（「不是垃圾邮件」「移至垃圾邮件」「移至废纸篓」二次确认，同步回 Gmail、Outlook 与 IMAP 邮箱）以及邮件列表与阅读区的附件信息展示。此前的预发布版还包含按账号独立展开已发送与垃圾邮件、可折叠侧栏自动分类、三端后台收信与新邮件通知、Windows「立即安装」直接启动与失败保留窗口、邮件转发、Windows 安装时可关闭正在运行的 Foldmail、首次启动自动恢复窗口进程、中文安装向导、一次性迁移邮箱、邮件表格排版和 Windows 更新下载修复，不替换 0.3.5 正式版。

## Android 安装

Android 版适用于 Android 8.0 及以上的 64 位 ARM 手机和 x86_64 模拟器。请使用最新版 Android System WebView 或 Chrome。手机可以直接收发邮件，无需连接电脑。

1. 在手机上下载 APK。核对来源和校验值后，点浏览器的下载完成通知，按系统提示安装。从旧版升级时，请先保存草稿，再点「更新」。0.3.5 沿用 0.3.4 的测试签名。请勿卸载旧版，以免删除本机账号和邮件。
2. 打开 Foldmail。选择 Outlook，点击“使用 Microsoft 继续”。完成浏览器授权后切回应用。在 0.3.4-beta.3 及以上版本中，选择 Gmail，点击“使用 Google 继续”，选择设备上的 Google 账号。没有 Google Play 服务时，可改用应用专用密码。QQ、网易 163 和 iCloud 的接入方式见下表。
3. 点击左上角菜单切换账号。向下滚动加载更早的邮件。系统返回手势可退出阅读、关闭侧栏或返回编辑。发送前请核对收件人。
4. 记住账号后，应用使用 Android Keystore 中的密钥加密凭据、邮件和本地标记。关闭临时会话或由系统结束进程后，临时账号需要重新连接。卸载会删除应用中的本机数据，不会删除服务商中的邮件。

## Windows 安装

Windows 版支持 Windows 10 22H2 和 Windows 11 的 x64 电脑。应用使用 .NET Framework 4.8 和 Microsoft Edge WebView2。无需安装 Python。

1. 如已安装旧版，建议先保存草稿。运行 [Foldmail-0.3.5-Windows-x64-Setup.exe](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/Foldmail-0.3.5-Windows-x64-Setup.exe)；0.3.6-beta.4 及之后的安装包在检测到 Foldmail 正在运行时，会询问是否关闭 Foldmail 并继续安装。安装程序仅为当前用户安装。安装包未使用发布者证书签名。Windows 可能显示“未知发布者”提示，请先核对安装包来源。
2. 从开始菜单打开 **Foldmail**。如果电脑缺少 WebView2，请安装 Microsoft 提供的 [Evergreen WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/#download)，再打开应用。
3. 选择邮箱服务商，或点击“体验示例收件箱”。按 Ctrl+N 写信、Ctrl+F 搜索、Ctrl+R 收信、Ctrl+逗号管理账号。窗口标题中的数字表示未读邮件数。
4. 勾选记住账号后，应用通过当前用户的 Windows 数据保护 API（DPAPI）加密每个邮箱的授权信息、缓存和标记。数据保存在 `%LOCALAPPDATA%\Foldmail\Mailboxes`。临时账号在退出时清除。
5. 如需移除本机邮箱记录，先在“管理”中断开对应账号。通过“设置 → 应用”卸载 Foldmail 会保留邮箱数据、偏好和登录配置。请勿把这些文件分享给他人。

## Mac 安装

[下载 Mac DMG](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/Foldmail-0.3.5-macOS-arm64.dmg) · [备用 ZIP](https://github.com/rayyu999/Foldmail/releases/download/v0.3.5/Foldmail-0.3.5-macOS-arm64.zip)

适用于 Apple 芯片和 macOS 13 或更高版本。应用使用临时签名，未经 Apple 公证。macOS 可能阻止首次打开。请先确认下载来源。

打开 DMG，将 Foldmail 拖到“应用程序”，然后推出磁盘映像。使用 ZIP 时，先解压，再移动应用。如果已有旧版，请先保存正在编辑的邮件，退出应用，在原位置替换旧版。

### 在 Mac 上打开桌面应用

在聚焦搜索中输入 **Foldmail**，或在访达的“应用程序”中打开 Foldmail。应用已包含运行环境，无需打开终端或安装 Python。桌面窗口用 AppKit 管理，收件箱由系统 WebKit 显示。

首次打开时，直接选择邮箱服务商。勾选“在这台 Mac 上记住账号和邮件”后，应用会加密保存授权信息和邮件。下次打开时，你可以先看缓存，随后接收新邮件。取消勾选即可临时连接。

## 在 Android、Mac 和 Windows 上阅读图文邮件

打开 Gmail、Outlook 或 IMAP 来信时，阅读页会显示常用的配色、字号、按钮、表格和图片。邮件列表、搜索和回复仍使用文字。旧信没有图文缓存时，应用会在打开该信时补取正文。离线时可以阅读已保存的内容。纯文本邮件维持原样。

点击邮件或用方向键打开邮件后，应用默认加载阅读区内的外部图片。收信、浏览列表和桌面自动预览不会请求这些图片。应用会过滤隐藏图片和明显的追踪像素。普通图片仍可能让发件人得知 IP 地址和阅读时间。要关闭自动加载，请进入「设置 → 邮件图片」，取消勾选「打开邮件时自动加载外部图片」。需要时，可在单封邮件中点「显示图片」。

图片下载或解码失败时，阅读页会显示原因。检查网络或代理设置后，点击「重试图片」。应用只会重试失败的图片。

部分 VPN 会给图片域名分配虚拟地址。Android 会检查当前 VPN。Mac 和 Windows 会核对系统路由，并将图片连接绑定到已确认的隧道接口。核对虚拟地址时，应用会查询固定的 GitHub 域名。支持常见的 `198.18.0.0/15` 地址池。自定义地址池或仅设置 HTTP 代理时，部分图片仍可能无法显示。

仅加载公开 HTTPS 地址的外部位图。每封最多处理 64 张图片。每张最多 3 MiB 和 1600 万像素。应用阻止邮件脚本、表单和嵌入网页。应用不加载远程字体、SVG 或 CSS 背景图。复杂版面可能与原邮件有差异。固定宽度的邮件超出阅读区时会整体等比缩小到阅读区宽度，不会在右侧被裁切。打开链接前，请核对域名和完整地址。

### 附件与垃圾邮件整理

- **附件列表**：含附件的邮件在列表中显示回形针标记，阅读区正文下方会展示附件文件名、类型与大小（暂不下载或执行附件）。
- **服务端同步整理**：在垃圾邮件中可点击「不是垃圾邮件」将邮件移回收件箱，或点击「移至废纸篓」删除（需二次确认）；在收件箱中也可将邮件移至垃圾邮件或废纸篓。上述操作会直接同步到 Gmail、Outlook 和 IMAP 邮箱服务商。此前已授权的 Gmail / Outlook 账号如首次执行移动或删除操作提示权限不足，请在「账号 → 管理」中重新授权一次即可。

## 转发邮件

从 0.3.6-beta.5 预发布版开始提供。打开邮件后点击「转发」，检查发件账号并填写收件人即可。转发会以纯文本填入原邮件的发件人、日期、收件人和主题，以及原邮件的文字正文；原邮件的图片、附件和图文排版不会带入。发送前仍需确认发件人和收件人。

## 自动分类

从 0.3.6-beta.6 预发布版开始提供。侧栏的「自动分类」默认收起，点击可展开或收起；展开后可查看归入通知、资讯、账单、社交和推广的收件箱邮件，列表和阅读区也会显示分类标记。分类只根据已加载邮件的发件人、主题和正文线索在本机判断，不联网、不改动原邮件，也不会上传邮件内容。拿不准的邮件保留在收件箱中，不强行归类。分类视图只统计收件箱中的邮件，不包含已发送和已归档的邮件；尚未加载的历史邮件会在加载后归类。

## 后台收信和新邮件通知

从 0.3.6-beta.6 预发布版开始，在「设置 → 收信与通知」中提供两个独立开关。两项默认关闭。设置只保存在当前设备上。0.3.6-beta.5 及更早版本没有这两项设置。

1. 打开「后台收信」。应用只检查保存在本机的邮箱。临时账号和示例邮箱不参与后台收信。
2. 选择「后台收信频率」。默认每 15 分钟检查一次。关闭后台收信后，应用会保留所选频率。
3. 需要提醒时，打开「新邮件通知」。如果系统请求权限，请允许通知。拒绝权限或关闭通知后，后台收信仍可继续。

| 设备 | 可选间隔 | 运行条件 |
| --- | --- | --- |
| Mac、Windows | 5、15、30、60 分钟 | Foldmail 仍在运行，窗口隐藏或最小化。退出应用后停止。 |
| Android | 15、30、60 分钟 | 系统有网络时安排检查。省电策略可能延迟执行。强行停止后需重新打开应用。 |

前台自动收信仍由「管理」中的开关控制。只开启通知时，手动收信和前台自动收信也能触发提醒。系统通知只显示新到的未读邮件数量。首次同步、加载历史邮件、重复收取和重新标为未读都不会触发提醒。点击通知可返回收件箱。正在编辑的草稿会保留。应用通过定期检查发现新邮件，提醒可能晚于邮件到达时间。

## 一次性迁移邮箱

从 0.3.6-beta.2 预发布版开始提供。0.3.4 和 0.3.5 正式版不含迁移入口。两台设备都需要使用 0.3.6-beta.2 及之后的预发布版或支持迁移的 Foldmail 应用。

1. 将两台设备连到同一可信局域网。在欢迎页或收件箱打开「设置 → 迁移邮箱」。一台选择「从这台设备发送」，另一台选择「接收到这台设备」。
2. 在 Mac 或 Windows 上选择本机局域网地址，点击「生成二维码」。电脑可以发送，也可以接收。二维码两分钟内有效。请勿向他人分享。连接失败后请重新生成。
3. 在 Android 版 Foldmail 中扫码。拒绝相机权限后仍可选择本机图片。两台电脑之间迁移时，在另一台电脑上打开二维码截图。用完后请删除截图。暂不支持两部手机直连。
4. 核对两端的六位数字。数字一致时，在两端分别确认。数字不同请立即取消。配对后请在五分钟内完成传输。传输期间保持迁移窗口可见。
5. 在发送端勾选邮箱。在接收端核对清单，选择要导入的邮箱，决定是否记住账号，然后点击「导入」。本机已有的邮箱会跳过。每台设备最多连接 12 个邮箱。
6. 在接收端查看结果。需要登录的邮箱可逐个授权，导入失败的邮箱可单独重试。若发送端未收到回执，先在接收端检查结果。已连接的邮箱会重新收信。

**授权码默认不迁移。** 对发送端已记住的 QQ、网易 163、iCloud 和使用应用专用密码的 Gmail，只有两端都明确勾选了对应选项，授权码或专用密码才会通过加密连接传输。收到授权码的设备可能收发该邮箱的邮件。临时账号只传地址和登录方式。使用 Google 或 Microsoft 登录的邮箱需要在新设备上使用同一账号重新授权。

两端直接连接，二维码不含邮箱地址或密码。Foldmail 不使用云端中转。原设备保留全部账号。邮件缓存、草稿、星标、归档和设置留在原设备。迁移后，两台设备各自管理邮箱，后续更改不会同步。

**无法连接时**，请检查两端是否在同一私有 IPv4 子网，是否启用了访客网络隔离，以及系统是否允许 Foldmail 访问局域网。若电脑有多个网络接口，生成和打开二维码时都要选对本机地址。Android 需要使用直连 Wi-Fi 或以太网。若 Foldmail 的默认网络是 VPN，请检查代理的分应用设置。应用不会自动绕过 VPN。锁屏、切换网络或取消会中止迁移，已导入的账号会保留。

## 检查更新

从 0.3.4-beta.2 起，在欢迎页或收件箱侧栏选择「设置」。Mac 也可以按 ⌘+,。桌面版 0.3.3 和其他不支持检查更新的版本请先从 [GitHub Releases](https://github.com/rayyu999/Foldmail/releases) 手动下载安装支持此功能的版本。

1. 查看已安装版本。默认渠道为「正式版」。选择「预发布版」可同时接收正式版和预发布版。应用在本机保存选择。切回正式版不会降级。
2. 点击「检查更新」。应用向 GitHub 查询最近 100 条公开发布记录。若 GitHub 限制匿名查询，应用会改查公开发布页的首屏版本列表。检查无需登录 GitHub，也不会向 GitHub 发送邮箱信息。应用不在后台自动检查更新。
3. 有新版本时，核对版本和文件名，保存草稿。桌面版点击「下载更新」。应用验证文件长度与 SHA-256 后保存到系统下载目录。Windows 0.3.6-beta.3 起，下载完成后可点击「立即安装」。Mac 和更早版本请按上面的安装说明更新。Windows 0.3.6-beta.4 起，手动运行安装包时也可以选择关闭正在运行的 Foldmail 后继续安装。
4. Android 从 0.3.4-beta.4 起可点击「下载并安装」。请保持设置页在前台。应用校验文件长度、SHA-256、包名、签名和版本后，直接打开 Android 安装器。首次可能需要按系统提示允许 Foldmail 安装应用。返回后点击系统的「更新」。如果关闭了设置页、切到后台或取消安装，可在设置中点击「立即安装」。系统清除缓存后需重新下载。
5. 从 Android 0.3.4-beta.3 或更早版本升级到此版时，仍需手动打开下载好的 APK 一次。无需卸载。安装后再更新即可使用新流程。
6. 如果检查、下载或打开安装器失败，可以重试，也可以点击「前往 GitHub 发布页」。

### Windows 安装更新

**0.3.6-beta.3 至 0.3.6-beta.5** 会先退出，再尝试打开安装向导。如果出现「无法打开系统安装器」，请按以下步骤操作。

1. 打开系统的「下载」目录。找到对应版本的 `Foldmail-…-Windows-x64-Setup.exe`。
2. 核对文件来源和[官方发布页](https://github.com/rayyu999/Foldmail/releases)中同一版本的 SHA-256 校验值。
3. 双击安装包，按向导覆盖安装。无需卸载。覆盖安装会保留已记住的账号、缓存邮件和设置。

**从 0.3.6-beta.6 预发布版开始**，点击「立即安装」后，应用会从当前窗口请求 Windows 启动安装向导。Windows 确认安装进程已启动后，Foldmail 才退出。请按系统安全提示操作。

- 发送邮件时，Foldmail 会阻止安装。若正在写信，选择不放弃草稿即可继续编辑。无法确认编辑状态时，Foldmail 会暂停安装。
- 如果你在启动前取消，或 Windows 未能启动安装包，原窗口和草稿都会保留。启动失败时，设置页会显示可用的 Windows 错误码。你可以重试，或点击「定位安装包」，在资源管理器中双击选中的文件。
- 每次安装、重试或定位前，Foldmail 都会重新核对文件长度和 SHA-256。安装包暂时被占用时，请稍后重试。若提示安装包已失效，请重新检查更新并下载。
- 如果你在向导中取消安装，请手动重新打开 Foldmail。

Windows 0.3.4 和 0.3.5 下载时只显示「正在下载」。如果长时间没有结果，请保存草稿并退出 Foldmail。使用浏览器从 [GitHub 发布页](https://github.com/rayyu999/Foldmail/releases)下载对应版本的 Windows x64 安装包。核对同一版本的 SHA-256 后，运行安装包覆盖安装。无需卸载。

[0.3.6-beta.9 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.9)的 Windows 安装包在 Foldmail 正在运行时提供关闭选项：选择“是”会先正常关闭 Foldmail 再继续安装；若正在写信，Foldmail 仍会先询问是否放弃草稿。安装包的下载列表会显示下载量、总量和百分比。关闭设置后下载继续。重新打开设置可查看进度、取消下载或打开发布页。连续 30 秒没有进展或总用时达到 10 分钟时，应用提示超时。若提示保存超时，请先检查系统下载目录。下载完成并校验后可直接点击「立即安装」，覆盖升级会保留账号、邮件和设置。首次启动若窗口进程意外退出，应用会自动重试恢复，无需再次手动打开。安装向导使用中文界面并显示安装概要。预发布版同时提供 Android、Mac 和 Windows 安装包，不替换 0.3.5 正式版。

## 试用示例收件箱

点击“体验示例收件箱”。你可以离线查看 3 个示例账号和 10 封示例邮件。示例邮件不会发到真实邮箱。

1. 点击刷新按钮。前三次刷新各有一封新来信。
2. 点击侧栏的邮箱地址，只查看这个账号。再次点击可取消筛选。
3. 按 `/` 搜索发件人、收件地址、主题或正文。点击邮件后，可用上下方向键切换。
4. 点击“回复”。检查发件账号，然后点击“发送”。示例邮件只进入应用的“已发送”列表。
5. 在侧栏退出示例模式。已连接真实账号时，可在“管理”中切换收件箱。

窗口缩窄时，点击左上角菜单可查看账号和文件夹。Windows 关闭窗口时退出应用。在 Mac 上，点击 Dock 图标可恢复窗口。退出应用后，临时账号需要重新连接。

| 操作 | Windows | Mac |
| --- | --- | --- |
| 写信 | Ctrl+N | ⌘N |
| 搜索邮件 | Ctrl+F | ⌘F |
| 收取邮件 | Ctrl+R | ⌘R |
| 管理邮箱 | Ctrl+, | ⌘, |
| 退出 Foldmail | Alt+F4 | ⌘Q |

## 连接真实邮箱

1. 在欢迎页选择服务商，或点击侧栏“添加邮箱”。按下表连接。不要在 Foldmail 中输入邮箱的日常登录密码。
2. 连接成功后，应用会切换到真实收件箱。再次点击“添加邮箱”即可连接其他账号。每次运行最多连接 12 个账号。
3. 真实收件箱可见且未打开弹窗时，应用每 5 分钟自动收信。各账号独立同步。你也可以按 Ctrl+R（Windows）或 ⌘R（Mac）手动收信。
4. 在“管理”中查看保存状态和最近同步时间。你可以关闭前台自动收信、切换示例和真实邮箱，或断开选定账号。授权失效时，点击“重新授权”，登录原邮箱即可保留缓存。
5. 收信和发信独立验证。授权码连接先验证 IMAP。发信时再连接 SMTP。收信失败时，其他账号仍能刷新。你可以继续搜索和阅读上次同步的邮件。Windows 窗口标题和 Mac 的 Dock 角标显示真实收件箱的未读数。

| 服务商 | 可用的连接方式 | 首次使用 |
| --- | --- | --- |
| Gmail | Google 登录或应用专用密码 | 在 0.3.4-beta.3 及以上版本中，点击“使用 Google 继续”。如需备用方式，已开启两步验证且账号策略允许时，可在 [Google 账号](https://myaccount.google.com/apppasswords) 创建 16 位应用专用密码。使用此方式无需注册应用。 |
| Outlook、Hotmail、Microsoft 365 | Microsoft 登录 | 选择 Outlook，点击“使用 Microsoft 继续”。在默认浏览器中登录并确认权限。组织账号可能需要管理员同意。 |
| QQ 邮箱 | 邮箱授权码 | 打开 [QQ 邮箱](https://mail.qq.com/) 的账号与安全设置。开启 IMAP/SMTP 服务，完成验证并生成授权码。 |
| 网易 163 邮箱 | 客户端授权码 | 打开 [163 邮箱](https://mail.163.com/) 的 POP3/SMTP/IMAP 设置。开启 IMAP/SMTP 服务并生成授权码。 |
| iCloud 邮箱 | App 专用密码 | 打开 [Apple 账户](https://account.apple.com/) 的“登录和安全”。开启双重认证，为 Foldmail 生成 App 专用密码。 |

从 0.3.3 开始，Windows 和 Mac 均已内置 Microsoft 登录。连接 Outlook 时，无需注册应用或修改本机配置。授权成功后，Foldmail 会自动返回收件箱。登录请求使用 PKCE 和一次性授权状态，10 分钟后过期。

## Gmail 登录

从 0.3.4-beta.3 起，三端应用均内置 Google 登录。选择 Gmail，点击“使用 Google 继续”。允许读取和发送邮件。Foldmail 通过 Gmail API 核对邮箱地址。重新授权时请使用原账号。应用不会要求你输入 Google 账号的日常密码。

- Windows 和 Mac 在默认浏览器中登录。应用使用 PKCE 和随机的本机回调端口。登录取消、完成或超时后，应用会关闭监听。
- Android 使用 Google Play 服务。选择设备上的 Google 账号后，按系统提示授权。记住账号时，Foldmail 加密保存邮箱地址、授权方式和邮件。访问令牌只留在应用内存中。系统无法静默续期时，在“管理邮箱”中点击“重新授权”。
- 若 Google 提示应用仅向测试用户开放，请使用已加入测试名单的账号。也可以点击“使用 Google 应用专用密码”。部分组织账号会限制这两种方式。

Android 0.3.4-beta.5 起，使用 Google 登录的 Gmail 账号在收信中断后会自动重试。若只收到部分邮件，Foldmail 会显示已取得的邮件，并保留本机缓存。点击错误提示旁的「重试」可补收本页。加载历史邮件时也可重试当前页。若持续失败，请查看提示中的「邮件列表」或「邮件详情」及具体原因。使用分应用代理时，请核对 Foldmail 的网络设置。

### 维护者检查清单

1. 在 [Google Cloud](https://console.cloud.google.com/apis/library/gmail.googleapis.com) 的同一项目中启用 Gmail API。在 [Google Auth Platform](https://console.cloud.google.com/auth/overview) 确认 `gmail.modify` 和 `gmail.send`，并设置受众。外部应用处于测试状态时，请添加测试用户。此时桌面端的刷新令牌通常在 7 天后失效。公开分发前，请按 Google 的要求完成涉及受限权限的审核。
2. 桌面端使用“桌面应用”客户端。公开 ID 在 `providers.py` 中。授权回调使用 `http://127.0.0.1:<随机端口>`。内置登录不读 Web 客户端密钥。
3. Android 由 Google Play 服务按包名和签名证书选择客户端。确认包名为 `com.foldmail.android`。当前测试发行证书的 SHA-1 为 `12:2F:C3:A8:4E:DA:AE:2C:13:53:E8:CB:6A:74:CA:58:D3:CF:38:23`。更换证书、使用 Play 应用签名或改用调试包时，请为相应的包名和证书登记客户端。不要把 Android 客户端 ID 当成 Web 服务端 ID。

### 可选的桌面自定义 Google 登录

已配置自有 Google Web 客户端的桌面用户可以继续使用。普通用户无需修改配置。浏览器调试版如需 Google 登录，仍要在项目的 `.env` 中配置 Web 客户端。

1. 在 Gmail 登录面板中展开高级选项，点击“打开配置文件”。Windows 会用记事本打开 `%LOCALAPPDATA%\Foldmail\settings.env`。Mac 会用文本编辑打开 `~/Library/Application Support/Foldmail/settings.env`。
2. 将下面的地址登记为重定向地址。地址结尾不要加斜杠。

   ```text
   http://localhost:8765/oauth/callback
   ```

3. 在 [Google Cloud](https://console.cloud.google.com/apis/credentials) 启用 Gmail API。配置 OAuth 同意屏幕。若应用处于测试状态，请把登录账号加入测试用户。创建“Web 应用”客户端。将客户端 ID 和客户端密钥分别填入 `GOOGLE_CLIENT_ID` 和 `GOOGLE_CLIENT_SECRET`。请勿上传或分享此文件。
4. 保存文件，在 Gmail 登录面板点击“重新读取配置”。文件读取失败时保留上次的配置。启动前已有的非空环境变量优先于文件配置。两项均有效时，后续登录使用自定义客户端。清空后，桌面端恢复内置登录。已保存的账号沿用原授权方式。切换客户端时，请对原邮箱重新授权。
5. 点击“使用 Google 继续”，在默认浏览器中确认权限。

## 使用范围与隐私

- 官方登录回调只监听本机回环地址。迁移邮箱时，只有点击「生成二维码」后，桌面应用才会在所选局域网地址临时监听随机端口。收到首次连接、取消或邀请过期时停止监听。请勿将端口转发到公网。
- 选择记住账号后，Windows 通过 DPAPI 加密记录。Mac 使用 AES-256-GCM 加密记录，每个账号在 `~/Library/Application Support/Foldmail/Mailboxes/` 中有独立的加密文件，密钥由 macOS 钥匙串保管。两种系统都只在内存中保留短期访问令牌。开发者 OAuth 配置保存在独立的本机纯文本文件中。
- 系统询问是否允许 Foldmail 访问钥匙串时，请核对应用身份。无法解锁时，应用会保留原记录。不要删除钥匙串中的密钥，删除后将无法解密已有的本机记录。
- 断开账号会移除应用中的连接和该账号的本机记录。临时账号在退出时清除。要撤销服务商授予的权限，请在该服务商的安全设置中撤销授权或删除应用专用密码。
- 每个账号先读取最新一页，每页最多 30 封。向下滚动收件箱或点击“加载更早的邮件”可继续翻页。刷新时更新最新一页。展开侧栏中某个账号可单独查看该账号的「收件箱」「已发送」和「垃圾邮件」：其中「已发送」和「垃圾邮件」会在点击进入时按需从邮箱服务商拉取，并支持继续翻页和刷新；垃圾邮件默认禁止自动加载外部图片，也不会触发新邮件通知或自动分类。搜索、未读、星标和自动分类只检查已加载的数据。已读、星标和本地归档保存在本机缓存；「不是垃圾邮件」「移至垃圾邮件」和「移至废纸篓」会直接同步到邮箱服务商。每个账号的本机归档和待同步的本地已发送记录分别最多保留 100 封。
- **真实发送会投递邮件。** 发送前请核对发件人、收件人和主题。服务商可能保留已发送邮件。若发送时网络中断，请先到原邮箱确认结果，再决定是否重试。
- 每次可向一个收件人发送纯文本邮件。阅读邮件时支持展示附件列表（文件名、类型和大小），暂不支持下载/发送附件和推送。浏览器调试版保留标题、段落、列表、引用和网页链接，不加载远程图片或发件人提供的样式。三端应用的图片设置见上文。打开链接前，请核对域名和完整地址。超大邮件可能只显示部分正文。IMAP 收信时每封最多读取前 256 KiB。Android、Mac 和 Windows 打开截断的邮件时可按编号补取前 5 MiB。Gmail API 跳过大于 2 MiB 的单封响应，Microsoft Graph 单次响应上限为 8 MiB。超出时会自动减少每页封数。如果单封仍超出上限，只读取摘要。
- 示例收件箱使用虚构邮件。头像使用保存在本地的 Unsplash 示例照片（[1](https://images.unsplash.com/photo-1534528741775-53994a69daeb)、[2](https://images.unsplash.com/photo-1500648767791-00dcc994a43e)、[3](https://images.unsplash.com/photo-1531123897727-8f129e1688ce)、[4](https://images.unsplash.com/photo-1506794778202-cad84cf45f1d)）。界面图标来自 [Lucide](public/assets/lucide-LICENSE.txt)。
- 桌面二维码使用 [ZXing JavaScript 0.23.0](public/assets/zxing-license.txt)。Android 扫码使用 [CameraX 1.4.2 和 ZXing Core 3.5.3](android/app/src/main/assets/transfer-licenses.txt)。两端均在本机识别图片。

## 开发与验证

- **Android 构建** [Android 工作流](.github/workflows/android.yml) 使用 JDK 17、Gradle 8.13、Android SDK 36 和 Python 3.12。在 `android/` 目录运行 `gradle :app:assembleRelease` 可生成未签名的 APK。工作流在 Android 15 模拟器上验证登录回调、收信、离线恢复和启动。分发前需用 Android SDK 的 `apksigner` 签名。妥善保管签名密钥，后续升级需要使用同一密钥。调试包使用独立应用 ID，测试数据不会进入正式构建。

- **自定义 Microsoft 登录** 默认使用 Foldmail 的公共客户端。若要使用自己的注册应用，请在“移动和桌面应用程序”平台登记 `http://localhost:8765/oauth/callback`，添加 Microsoft Graph 委托权限 `Mail.ReadWrite` 和 `Mail.Send`。将自有应用 ID 填入 `MICROSOFT_CLIENT_ID` 并重启应用。仅旧版 Web 客户端需要 `MICROSOFT_CLIENT_SECRET`。清空自定义 ID 后将恢复内置客户端。内置客户端始终忽略客户端密钥。
- **Windows 封装** [Windows 工作流](.github/workflows/windows.yml) 使用 Windows x64、Python 3.14、.NET Framework 4.8 和 Inno Setup 6。运行 `python desktop/package_windows.py` 会从官方站点下载并校验嵌入式 Python 和 WebView2 SDK，再生成安装包。请使用干净的输出目录。CI 会安装程序，在隔离副本中用模拟邮件验证窗口和离线恢复，再卸载程序。
- **桌面封装** 在 Apple 芯片的 Mac 上用 Python 3.12 运行 `python3 desktop/package_macos.py`。脚本会核对[预编译组件的摘要](desktop/runtime.json)，组装并签名 `dist/Foldmail.app`。它不会更改已安装的副本。
- **浏览器调试** 直接打开 [public/index.html](public/index.html) 可体验示例。连接真实邮箱时，使用 Python 3.11 或更高版本运行 `python3 app.py --open`。也可以双击 [Foldmail.command](Foldmail.command)。浏览器版使用项目根目录中的 `.env`，格式见 [.env.example](.env.example)。浏览器会话闲置 8 小时后失效。按 `Ctrl+C` 停止服务，释放 Outlook 和自定义 Web 客户端回调所需的 8765 端口。
- **远程验证** [GitHub Actions 工作流](.github/workflows/check.yml) 在 Linux 上检查 Python、JavaScript 和 Chromium，在 macOS 上检查应用签名、启动、示例收件箱和退出清理。三端使用合成邮件检查排版和隐私设置，并从仓库下载固定版本的公开 JPEG，验证图片下载和解码。VPN 地址分配使用模拟数据。用例不连接真实邮箱。工作流需在启用 GitHub Actions 的仓库中触发。

[日常使用版规格](docs/superpowers/specs/2026-12-17-foldmail-daily-design.md) · [日常使用版实施计划](docs/superpowers/plans/2026-12-17-foldmail-daily.md)

[桌面应用规格](docs/superpowers/specs/2026-12-17-foldmail-macos-design.md) · [桌面实施计划](docs/superpowers/plans/2026-12-17-foldmail-macos.md) · [收发邮件规格](docs/superpowers/specs/2026-12-17-foldmail-design.md) · [收发邮件实施计划](docs/superpowers/plans/2026-12-17-foldmail.md)
