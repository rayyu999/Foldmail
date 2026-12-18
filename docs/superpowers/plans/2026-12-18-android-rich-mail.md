# Android 原邮件阅读实施计划

> 通过 Superpowers 的 subagent-driven-development 及 test-driven-development 技能执行。各任务先写回归用例。主线程负责集成和发布。

**目标**　在 Android 打开真实来信时显示可读的图文原版，保留简洁正文作为回退。

**架构**　原生服务在账号内缓存正文。后端输出有限的节点树。页面在独立的 Shadow DOM 中创建受控元素。应用按图片编号加载位图。WebView 保持禁止联网。

**工具**　Python 3.12、Android WebView、JavaScript、Playwright、GitHub Actions。

**规格**　[Android 原邮件阅读](../specs/2026-12-18-android-rich-mail-design.md)

## 全局约束

仅改 Android 行为。每封最多 64 个图片引用、单图最多 3 MiB、单图最多 1600 万像素。禁止加载 SVG。禁止在列表、后台或设置关闭后自动请求外部图片。仅远程 CI 编译和测试。本机只检查格式、语法、引用和交付文件。

页面调用 mailContent({accountId,id})。纯文本返回 {rich:false}。图文返回 {rich:true,view,autoImages,nodes,css}。view 为只属于本次阅读的随机字符串。nodes 是数组，成员是文本字符串或 {tag,attrs,children}。attrs 是字典。允许安全的 href、class、id、内联 style、尺寸、对齐、颜色和表格属性。img 的 attrs 包含 ref（从 0 开始的整数）、remote（布尔值）、alt 和可选的尺寸，不含原始 src。css 为字符串，来自邮件的样式表，由前端过滤并限定作用范围。禁止把发件人的 HTML 或 CSS 直接插入页面。

页面调用 mailImage({accountId,id,view,ref,manual})，manual 为布尔值。仅用户主动点击显示外部图片时为 true。成功返回 {dataUrl}，失败返回 {dataUrl:""}。调用 imageSettings({}) 读取设置，调用 setImageSettings({autoImages}) 保存，均返回 {autoImages}。页面离开正文时调用 closeMailContent({view})。服务拒绝旧阅读请求。链接仍使用 openMailLink({accountId,id,url})。

## 复核重点

- 双版本邮件不能丢掉 HTML。纯文本和旧缓存仍可读。
- 仅在阅读时按需加载图片。过滤隐藏内容和小像素。
- 禁止通过脚本、样式、重定向或私网地址泄露数据。
- 换信、断开账号及重新授权后，旧响应不能进入当前正文。
- 关闭自动加载后，应用重启也要保持选择。离线和图片失败时保留文字。

### Task 1: 结构化正文

- [x] 在 tests/test_rich_parser.py 编写 HTML 安全与真实邮件排版用例。
- [x] 在 android/app/src/main/python/rich_parser.py 实现 parse_mail(html: str) -> (nodes, css, sources)。sources 是按 ref 索引的原始图片地址字符串列表，仅供服务端使用。限制树的深度、节点数和字符串长度。过滤明显的追踪像素、危险标签和协议。保留 CSS 类、表格、按钮和链接。
- [x] 核对结构、恶意输入、邮件样式与图片引用测试。

### Task 2: 阅读界面

- [x] 扩展 tests/browser.cjs 的模拟 Android 桥和手机阅读用例，验证图片、排版、开关、链接确认、切换邮件和禁止外部请求。
- [x] 在 public/rich-mail.js、mail-body.js、ui.js、updates.js、style.css、updates.css 和 index.html 接入正文。用固定元素和受限 CSS 恢复原版邮件。优先显示正文，按可见性读取图片。禁止滚动溢出。设置中说明隐私代价。保持纯文本、非 Android 和示例流程。
- [x] 远程 Chromium 检查，并留存合成邮件的手机截图。

### Task 3: 图片传输

- [x] 在 tests/test_mail_images.py 先覆盖私网、DNS、重定向、大小、像素、类型和隐私检查。
- [x] 在 android/app/src/main/python/mail_images.py 实现 fetch_remote(url: str) -> bytes 和 image_data(raw: bytes) -> str。失败返回空字节或空字符串。只取公开 HTTPS 位图。对每次连接校验 DNS 结果并固定地址。只输出通过格式和尺寸校验的位图 data URL。
- [x] 验证模拟服务器异常和禁止携带邮箱凭据。

### Task 4: 邮箱与原生集成

- [x] 扩展 tests/test_android.py 和 Android 设备用例，先在远程复现缺少原版正文的行为。
- [x] 更新 providers.py、desktop/mailbox.py 和 Android 服务。接入三类邮箱、旧缓存按需补取、授权隔离、图片来源映射、设置持久化和后台线程。缓存不进入邮件列表。同步纯文本不触发外部图片请求。
- [x] 更新 Android 打包校验、版本和说明。在远程 CI 检查服务、界面和 Android 15 模拟器。复核差异。核验签名后公开预发布 APK 和校验文件。用旧客户端验证匿名下载。

## 验收记录

- [首次复现](https://github.com/rayyu999/Foldmail/actions/runs/50252803154)确认，旧版缺少图文阅读和图片设置接口。[集成检查](https://github.com/rayyu999/Foldmail/actions/runs/50254993440)验证了 Gmail、Outlook 和 IMAP 正文、旧信补取和离线回退。
- [浏览器和服务检查](https://github.com/rayyu999/Foldmail/actions/runs/50255952536)对应提交 `1f0a0fb`。在 360 像素宽的阅读页中，横幅、嵌图、彩色按钮和表格均可见。列表没有触发图片请求。关闭自动加载后，单封授权在离开正文时失效。切换邮箱授权后，服务拒绝旧阅读请求。
- 验证使用合成邮件和模拟图片服务。未连接真实邮箱，未向发件人的图片服务器发送请求。外部图片可能让发件人得知 IP 地址和阅读时间。隐藏图片和明显的小像素会被过滤。此功能无法识别所有追踪请求。
- [Android 15 设备检查](https://github.com/rayyu999/Foldmail/actions/runs/50255952679)使用同一把临时密钥签署两版 APK。模拟器完成从 30405 到 30406 的覆盖安装。更新后启动成功。Gmail 双版本来信、Outlook 图文缓存和离线内嵌图片均通过检查。安装器确认用例独立运行并通过。
- [Android 0.3.4-beta.6](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.4-beta.6)指向提交 `1f0a0fb`。发布包通过 v2 和 v3 签名校验。证书与 beta.3 和 beta.5 一致。APK 大小为 38,823,656 字节。[SHA-256 校验文件](https://github.com/rayyu999/Foldmail/releases/download/v0.3.4-beta.6/SHA256SUMS.txt)与安装包一同发布。
- 发布后，beta.5 的更新程序匿名查询两个渠道。预发布渠道返回 beta.6，正式渠道仍返回 0.3.3。旧程序和公开直链各下载一次 APK。两个文件均与本地签名包逐字节一致。beta.5 的发布附件未更改。
