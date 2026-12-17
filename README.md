# Foldmail

Foldmail 0.3.1 是一款在本机运行的 macOS 邮件应用。你可以在一个窗口中收取、搜索和回复多个账号的邮件。

**[下载 Mac 安装包](https://github.com/rayyu999/Foldmail/releases/download/v0.3.1/Foldmail-0.3.1-macOS-arm64.dmg)** · [备用 ZIP 和校验文件](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.1)

适用于 Apple 芯片和 macOS 13 或更高版本。本次为内测版，使用本机临时签名，未经 Apple 公证。macOS 可能阻止首次打开。请先确认下载来源。

打开 DMG，将 Foldmail 拖到“应用程序”，然后推出磁盘映像。使用 ZIP 时，先解压，再移动应用。如果已有旧版，请先保存正在编辑的邮件，退出应用，在原位置替换旧版。

## 打开桌面应用

在聚焦搜索中输入 **Foldmail**，或在访达的“应用程序”中打开 Foldmail。应用已包含运行环境，无需打开终端或安装 Python。桌面窗口用 AppKit 管理，收件箱由系统 WebKit 显示。

首次打开时，直接选择邮箱服务商。勾选“在这台 Mac 上记住账号和邮件”后，应用会加密保存授权信息和邮件。下次打开时，你可以先看缓存，随后接收新邮件。取消勾选即可临时连接。

## 试用示例收件箱

点击“体验示例收件箱”。你可以离线查看 3 个示例账号和 10 封示例邮件。示例邮件不会发到真实邮箱。

1. 点击刷新按钮。前三次刷新各有一封新来信。
2. 点击侧栏的邮箱地址，只查看这个账号。再次点击可取消筛选。
3. 按 `/` 搜索发件人、收件地址、主题或正文。点击邮件后，可用上下方向键切换。
4. 点击“回复”。检查发件账号，然后点击“发送”。示例邮件只进入应用的“已发送”列表。
5. 在侧栏退出示例模式。已连接真实账号时，可在“管理”中切换收件箱。

窗口缩窄时，点击左上角菜单可查看账号和文件夹。关闭窗口后，点击 Dock 图标可恢复窗口。按 ⌘Q 退出后，临时账号需要重新连接。

| 快捷键 | 操作 |
| --- | --- |
| ⌘N | 写信 |
| ⌘F | 搜索邮件 |
| ⌘R | 收取邮件 |
| ⌘, | 管理邮箱 |
| ⌘1 | 显示收件箱窗口 |
| ⌘Q | 退出 Foldmail |

## 连接真实邮箱

1. 在欢迎页选择服务商，或点击侧栏“添加邮箱”。按下表连接。不要在 Foldmail 中输入邮箱的日常登录密码。
2. 连接成功后，应用会切换到真实收件箱。再次点击“添加邮箱”即可连接其他账号。每次运行最多连接 12 个账号。
3. 真实收件箱可见且未打开弹窗时，应用每 5 分钟自动收信。各账号独立同步。你也可以按 ⌘R 手动收信。
4. 在“管理”中查看保存状态和最近同步时间。你可以关闭自动收信、切换示例和真实邮箱，或断开选定账号。授权失效时，点击“重新授权”，登录原邮箱即可保留缓存。
5. 收信和发信独立验证。授权码连接先验证 IMAP。发信时再连接 SMTP。收信失败时，其他账号仍能刷新。你可以继续搜索和阅读上次同步的邮件。Dock 角标显示已加载的真实收件箱未读数。

| 服务商 | 可用的连接方式 | 首次使用 |
| --- | --- | --- |
| Gmail | Google 登录或应用专用密码 | 已开启两步验证且账号策略允许时，可在 [Google 账号](https://myaccount.google.com/apppasswords) 创建 16 位应用专用密码。使用此方式无需注册应用。 |
| Outlook、Hotmail、Microsoft 365 | Microsoft 登录 | 按下节配置应用。组织账号可能需要管理员同意。 |
| QQ 邮箱 | 邮箱授权码 | 打开 [QQ 邮箱](https://mail.qq.com/) 的账号与安全设置。开启 IMAP/SMTP 服务，完成验证并生成授权码。 |
| 网易 163 邮箱 | 客户端授权码 | 打开 [163 邮箱](https://mail.163.com/) 的 POP3/SMTP/IMAP 设置。开启 IMAP/SMTP 服务并生成授权码。 |
| iCloud 邮箱 | App 专用密码 | 打开 [Apple 账户](https://account.apple.com/) 的“登录和安全”。开启双重认证，为 Foldmail 生成 App 专用密码。 |

## 配置 Google 或 Microsoft 官方登录

只有使用 OAuth 登录时才需要这一步。应用不会预装开发者密钥。你只需配置使用的服务商。

1. 在菜单栏选择“Foldmail → 打开官方登录配置…”。应用会用文本编辑打开 `~/Library/Application Support/Foldmail/settings.env`。
2. 将下面的地址登记为重定向地址。地址结尾不要加斜杠。

   ```text
   http://localhost:8765/oauth/callback
   ```

3. 按服务商的要求填写 `settings.env`。此文件会保留在本机。请勿上传或分享此文件。
   - **Google** 在 [Google Cloud](https://console.cloud.google.com/apis/credentials) 启用 Gmail API。配置 OAuth 同意屏幕。若应用处于测试状态，请把登录账号加入测试用户。创建“Web 应用”客户端。将客户端 ID 和客户端密钥分别填入 `GOOGLE_CLIENT_ID` 和 `GOOGLE_CLIENT_SECRET`。
   - **Microsoft** 在 [Microsoft Entra](https://entra.microsoft.com/) 注册支持组织和个人 Microsoft 账号的应用。选择“移动和桌面应用程序”平台，登记上面的地址。添加 Microsoft Graph 委托权限 `Mail.Read` 和 `Mail.Send`。仅填写 `MICROSOFT_CLIENT_ID`，保留 `MICROSOFT_CLIENT_SECRET` 为空。沿用原型中已注册的 Web 应用时，请继续保留原有客户端密码。
4. 保存文件，在 Gmail 或 Outlook 登录面板点击“重新读取配置”。新增、修改和清空的文件配置会立即生效。读取失败时保留上次的配置。启动前已有的非空环境变量优先于文件配置。
5. 选择官方登录，在默认浏览器中确认权限。授权完成后，应用会回到收件箱。登录请求使用 PKCE 和一次性授权状态，10 分钟后过期。

## 使用范围与隐私

- 桌面应用只在等待官方登录回调时监听本机回环地址。请勿将端口转发到公网。
- 选择记住账号后，应用用 AES-256-GCM 加密账号信息、授权码或刷新令牌、邮件和本机标记。每个账号在 `~/Library/Application Support/Foldmail/Mailboxes/` 中有独立的加密文件。随机密钥由 macOS 钥匙串保管。短期访问令牌只保存在内存中。开发者 OAuth 配置保存在独立的本机纯文本文件中。
- 系统询问是否允许 Foldmail 访问钥匙串时，请核对应用身份。无法解锁时，应用会保留原记录。不要删除钥匙串中的密钥，删除后将无法解密已有的本机记录。
- 断开账号会移除应用中的连接和该账号的本机记录。临时账号在退出时清除。要撤销服务商授予的权限，请在该服务商的安全设置中撤销授权或删除应用专用密码。
- 每个账号每次读取收件箱中最近的 30 封邮件。搜索限于已加载的数据。已读和星标跟随本机缓存。每个账号的本机归档和已发送记录分别最多保留 100 封。已发送列表只含由 Foldmail 发出的邮件。整理操作不会更改服务商中的邮件状态。
- **真实发送会投递邮件。** 发送前请核对发件人、收件人和主题。服务商可能保留已发送邮件。若发送时网络中断，请先到原邮箱确认结果，再决定是否重试。
- 每次可向一个收件人发送纯文本邮件。暂不支持附件、推送或完整历史记录。HTML 来信会转换成文字。应用不载入邮件中的远程图片。超大邮件可能只显示部分正文。IMAP 每封最多读取前 256 KiB，Gmail API 跳过大于 2 MiB 的单封响应，Microsoft Graph 单次响应上限为 8 MiB。
- 示例收件箱使用虚构邮件。头像使用保存在本地的 Unsplash 示例照片（[1](https://images.unsplash.com/photo-1534528741775-53994a69daeb)、[2](https://images.unsplash.com/photo-1500648767791-00dcc994a43e)、[3](https://images.unsplash.com/photo-1531123897727-8f129e1688ce)、[4](https://images.unsplash.com/photo-1506794778202-cad84cf45f1d)）。界面图标来自 [Lucide](public/assets/lucide-LICENSE.txt)。

## 开发与验证

- **桌面封装** 在 Apple 芯片的 Mac 上用 Python 3.12 运行 `python3 desktop/package_macos.py`。脚本会核对[预编译组件的摘要](desktop/runtime.json)，组装并签名 `dist/Foldmail.app`。它不会更改已安装的副本。
- **浏览器调试** 直接打开 [public/index.html](public/index.html) 可体验示例。连接真实邮箱时，使用 Python 3.11 或更高版本运行 `python3 app.py --open`。也可以双击 [Foldmail.command](Foldmail.command)。浏览器版使用项目根目录中的 `.env`，格式见 [.env.example](.env.example)。浏览器会话闲置 8 小时后失效。按 `Ctrl+C` 停止服务，释放桌面官方登录所需的 8765 端口。
- **远程验证** [GitHub Actions 工作流](.github/workflows/check.yml) 在 Linux 上检查 Python、JavaScript 和 Chromium，在 macOS 上检查应用签名、启动、示例收件箱和退出清理。用例只使用示例数据和模拟响应。工作流需在启用 GitHub Actions 的仓库中触发。

[日常使用版规格](docs/superpowers/specs/2026-12-17-foldmail-daily-design.md) · [日常使用版实施计划](docs/superpowers/plans/2026-12-17-foldmail-daily.md)

[桌面应用规格](docs/superpowers/specs/2026-12-17-foldmail-macos-design.md) · [桌面实施计划](docs/superpowers/plans/2026-12-17-foldmail-macos.md) · [收发邮件规格](docs/superpowers/specs/2026-12-17-foldmail-design.md) · [收发邮件实施计划](docs/superpowers/plans/2026-12-17-foldmail.md)
