# Windows 更新下载停滞修复实施计划

按 Superpowers 执行计划流程逐项检查。参见[故障规格](../specs/2026-12-18-windows-update-download-design.md)。

**目标**　让用户能判断 Windows 更新的进度，并能从停滞中恢复。

**架构**　原生端为每次下载分配编号。工作线程只写入本次临时文件。设置页按编号读取进度或取消。原生端使用单调时钟检查期限。

**技术栈**　Python 标准库、WebView2、JavaScript、Playwright、GitHub Actions。

## 任务 1　复现

- [x] 在 `tests/test_updates.py` 模拟短读。数据到达后先检查取消和期限，再写入并报告字节数。
- [x] 在 `tests/test_update_service.py` 阻塞下载。用 `downloadUpdate` 启动，用 `downloadStatus` 和 `cancelDownload` 传入原生编号。断言进度、发布页、互斥、超时、取消、重试和临时文件清理。
- [x] 在 `tests/browser.cjs` 按截图设置 Windows 更新。断言实际进度、重开、取消及重试。推送隔离分支并检查远程失败原因。

## 任务 2　实现

- [x] 在 `desktop/updates.py` 使用 `response.read1(CHUNK_SIZE)` 读取可用数据。写入成功后回报累计长度。保留下载校验。
- [x] 在 `desktop/update_service.py` 为 Windows 实现独立的下载状态。隔离网络等待和状态查询。用 `time.monotonic()` 判断停滞及总时限。限制残留线程。
- [x] 在 `public/updates.js` 和 `public/updates.css` 显示进度。仅在当前编号有效时接受结果。下载期间允许取消和打开发布页。停止后支持重试。

## 任务 3　验收

- [x] 在 `tests/windows_smoke.py` 验证安装后的原生交互。使用打包的运行时下载并核对公开版本。禁止启动下载的文件。
- [x] 本机只检查语法、引用和 `git diff --check`。推送分支。通过 `gh workflow run windows.yml --ref fix/windows-update-download` 检查安装和卸载。核对 Foldmail checks 的 Python、Node、Chromium 和 macOS 结果。
- [x] 记录远程验证结果和限制。保留原工作区与正式版。

## 验证记录

- [下载测试复现](https://github.com/rayyu999/Foldmail/actions/runs/50323729270)确认旧接口只返回最终结果，无法报告分段进度。[界面复现](https://github.com/rayyu999/Foldmail/actions/runs/50324169694)确认旧界面在有数据时也无法显示 25%。
- 提交 `2a40f51` 通过 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50324695715) 和 [Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50324697241)。WebView2 在模拟传输到 50% 时取消，随后重试。测试目录只保留一份内容正确、带下载来源标记的文件。
- 打包的 Windows 运行时匿名下载了公开的 0.3.5 安装包。大小为 12,571,559 字节。SHA-256 为 `92488bbdb0f0a5bef768982234fa4e137a92f4091f50a6057097a88b729d5563`。测试没有启动此文件。
- 本次 Windows 测试包保留版本号 0.3.5。大小为 12,572,713 字节。SHA-256 为 `c495e4b1648b93228e02a3be628ec0479d6a2d8adbb95bff314ef361266d2ae2`。未替换公开安装包。
- 本次未复现用户的具体网络。取消或超时时，已经发出的系统调用可能稍后才返回。程序阻止失效任务提交文件。系统已经开始最终重命名时无法撤销该操作。保存超时后需先检查下载目录。
- [v0.3.6-beta.1 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.1)（提交 `b07ffd6`）包含本次修复和表格排版修复。[Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50328605221)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50328605351) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50328605332) 通过。Foldmail checks 的 desktop 作业首次因 GitHub 托管 macOS 运行器容量不足取消，重跑后通过。Android 从公开 0.3.5 APK 重签后验证 30409→30410 覆盖安装。Windows 安装器版本为 0.3.6.0，大小 12,572,471 字节。
- 发布包摘要：Android `eba84441f92d446b29fd716e75db1c35d214736dbcec8a3541c7d4ef00b243f2`（38,840,040 字节），Windows `356eecc17d71a2778bff79b767096ff96abb531538f8ca8cefc5b478e37d90bc`，Mac DMG `3f06c75d691b8b459b4340658ac2925a6849915d6f154befd8c4e4dcb12482b1`（20,220,748 字节），Mac ZIP `d6b5e64cd85d385de331c21e28f204cd4575ce21588ddef11cb6b5801813c7da`（17,436,289 字节）。Android 签名证书与 0.3.4、0.3.5 及 beta.3、beta.5、beta.6、beta.7 一致，v2/v3 和 16 KiB 对齐校验通过。Mac DMG 与 ZIP 内容一致，临时签名校验通过。
- 公开下载与旧客户端：0.3.5 的三端客户端在预发布渠道均看到 v0.3.6-beta.1 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.1/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。0.3.5 标签和附件未变。

- [v0.3.6-beta.2 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.2)（版本提交 `4b3b85e`）在本次修复和表格排版修复之外，合并了一次性迁移邮箱功能。[Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50434562141)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50434562146) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50434562250) 通过。Android 工作流前两次因 Maven Central 返回 429 无法下载新增依赖而失败，第三次重跑通过，未修改依赖配置。Android 验证 30410→30411 覆盖安装；Windows 安装器版本 0.3.6.0，大小 15,453,620 字节。
- 0.3.6-beta.2 发布包摘要：Android `aef72a2719fe0acf31e4ea4a132ffe30467a2d776a2c2d08eec80cfb2b62792a`（40,579,794 字节），Windows `56418d088eb2818c89dfb5fc8e50c39ae7ec016204129e51933ba6a359073981`，Mac DMG `be67cf4a53607d783dc3c70d4f0a2bc520498d79ad4484547ab764d402309672`（20,379,719 字节），Mac ZIP `73a78d667760efc498590cf549c39ba9520d2bdd7cffe77e159aee6ec205251c`（17,576,647 字节）。Mac 构建号 12，临时签名校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.2 公开下载与旧客户端：0.3.5 和 0.3.6-beta.1 的三端客户端在预发布渠道均看到 v0.3.6-beta.2 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.2/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。0.3.5 和 0.3.6-beta.1 的发布内容未改。
- [v0.3.6-beta.3 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.3)（版本提交 `a789544`，最终提交 `8e790d7`）增加 Windows 下载后直接点击「立即安装」、首次启动的 WebView2 自动恢复和中文品牌安装向导，并继续包含一次性迁移邮箱与表格排版修复。安装助手为主进程退出后启动已验证安装包；取消关闭会终止助手。首次启动在页面加载完成前窗口进程退出或页面打开失败时自动重建 WebView2，最多 4 次尝试。
- 0.3.6-beta.3 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50441906450)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50441906470) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50441906535) 通过。Android 首次运行在模拟器 `TransferTest.scanImage` 插入媒体库时遇到 `SQLITE_CONSTRAINT_UNIQUE` 失败，同一提交重跑后通过，未修改 Android 代码。Android 验证 30411→30412 覆盖安装；Windows 安装器版本 0.3.6.0，中文安装向导与品牌图片随包编译，静默安装、WebView2 启动和卸载通过。
- 0.3.6-beta.3 发布包摘要：Android `9ab93e9c87642ddcf9a831d1c605d489eab00c25aaa3e9847d96899331a26d70`（40,579,794 字节），Windows `c5cf318a658e10ac009e783e51cbd0454fc0c4a9391c014de0455b60057b2326`（15,464,202 字节），Mac DMG `f9fa9986aee789c6a4df7e038f44160cbc30603f8aead6fdb1d8ee91dc5e67a8`（20,376,260 字节），Mac ZIP `920417fa32d6fc667c4fc427fde700fee37d6b778e0e4e846896ba73bf148728`（17,577,145 字节）。Mac 构建号 13，临时签名校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.3 公开下载与旧客户端：0.3.5、0.3.6-beta.1 和 0.3.6-beta.2 的三端客户端在预发布渠道均看到 v0.3.6-beta.3 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.3/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。0.3.5、0.3.6-beta.1 和 0.3.6-beta.2 的发布内容未改。
- 0.3.6-beta.3 未在实体 Windows 电脑上人工逐页检查安装向导，也未在 CI 中真实点击「立即安装」让安装助手运行安装程序；对应界面提示、安装接口校验和助手控制行由自动化测试覆盖，自动恢复分支由代码与编译检查覆盖。未连接真实邮箱或真实图片网络。
- [v0.3.6-beta.4 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.4)（版本提交 `635c2b8`，最终提交 `ea88d46`）在 Windows 安装包检测到 Foldmail 正在运行时提供“是/否”选项：选择“是”后先通过系统关闭请求触发 Foldmail 自身的草稿和发送检查，再继续安装；约 15 秒未退出时提示重试或取消，不强制结束进程。静默安装同样先正常关闭 Foldmail。
- 0.3.6-beta.4 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50446446887)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50446446897) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50446446889) 通过。Windows 首次运行在新增的“静默升级关闭运行中的 Foldmail”检查通过后，因测试临时目录中的 WebView2 文件被占用而清理失败；修正测试清理后，同一提交再次运行在既有二维码识别检查中失败，重跑后通过，未修改产品二维码代码。Android 验证 30412→30413 覆盖安装；Windows 安装器版本 0.3.6.0。
- 0.3.6-beta.4 发布包摘要：Android `b3930c46a27196de6d5143afb35942123ea84d9ef82920f1e743b14d2d1d8d7d`（40,579,794 字节），Windows `fb24485a9d12bc9ee3d1ca61b312b958bdd749b37033866efd44e1f7ad2fdd8b`（15,464,472 字节），Mac DMG `75a2ced18fe7e5537ea933ef0bc971abc22ee9c7243b02052a78ee6a86a3efb9`（20,376,220 字节），Mac ZIP `15bda571ec17fb8edf79513d4872aebe2edbe05bcbcac4e02002f5657df307e0`（17,577,145 字节）。Mac 构建号 14，临时签名校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.4 公开下载与旧客户端：0.3.5、0.3.6-beta.1、0.3.6-beta.2 和 0.3.6-beta.3 的三端客户端在预发布渠道均看到 v0.3.6-beta.4 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.4/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。0.3.5、0.3.6-beta.1、0.3.6-beta.2 和 0.3.6-beta.3 的发布内容未改。
- 0.3.6-beta.4 未在实体 Windows 电脑上人工操作非静默安装的询问对话框，也未在 CI 中自动点击该对话框；该分支通过 Inno Setup 编译检查，关闭 Foldmail、等待退出和静默升级覆盖安装已在 Windows CI 中验证。未连接真实邮箱或真实图片网络。
- [v0.3.6-beta.5 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.5)（版本提交 `c2cbfa3`）新增邮件转发和窄屏工具栏图标按钮，继续包含 Windows 安装时可关闭正在运行的 Foldmail、下载后直接安装、首次启动自动恢复、中文安装向导和一次性迁移邮箱。
- 0.3.6-beta.5 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/50581430371)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/50581430458) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/50581430400) 通过。Android 工作流前两次在覆盖安装后启动欢迎页时遇到模拟器无响应对话框（先后为 Pixel Launcher 和 Foldmail），第三次重跑通过，未修改产品代码。Windows CI 验证静默升级会正常关闭运行中的 Foldmail 后完成覆盖安装、用户数据隔离和卸载；Android 验证 30413→30414 覆盖安装；Windows 安装器版本 0.3.6.0。
- 0.3.6-beta.5 发布包摘要：Android `78c8057378e3a19a17771b41bf87899bd305d68de8e46a6a969e91b03358bd49`（40,579,794 字节），Windows `df2ddfb6624437712578e1b81dfd4677486a42ccdaf8e73377ff4341ce94bcf2`（15,464,798 字节），Mac DMG `b7418880c5489a2061d65660a87815dbf3e177d7d7aa0a2a06271051ab61cfe9`（20,376,543 字节），Mac ZIP `6dcc4ef2db1d634acfaec936efd6ebd9e74bd520e74f456deab12ce6451b1ab5`（17,577,375 字节）。Mac 构建号 15，临时签名校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.5 公开下载与旧客户端：0.3.5、0.3.6-beta.1、0.3.6-beta.2、0.3.6-beta.3 和 0.3.6-beta.4 的三端客户端在预发布渠道均看到 v0.3.6-beta.5 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.5/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。0.3.5、0.3.6-beta.1、0.3.6-beta.2、0.3.6-beta.3 和 0.3.6-beta.4 的发布内容未改。
- 0.3.6-beta.5 未在实体 Windows 电脑上人工操作非静默安装的询问对话框，也未在 CI 中自动点击该对话框；未连接真实邮箱或真实图片网络。转发仅带入纯文本内容，迁移仍只支持同一局域网直连。
- [v0.3.6-beta.6 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.6)（版本提交 `1c5eb38`）新增收件箱自动分类、三端后台收信与新邮件通知，并改进 Windows 应用内安装更新（当前窗口直接启动、取消或失败保留窗口和草稿、显示 Windows 错误码、支持重试与定位安装包），继续包含邮件转发、Windows 安装时关闭运行中的 Foldmail、首次启动自动恢复、中文安装向导和一次性迁移邮箱。
- 0.3.6-beta.6 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/52221726911)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/52221726861) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/52221726810) 全部一次通过。Windows CI 验证启动失败重试、真实向导启动退出、定位安装包、发送中阻止退出、拒绝丢弃草稿、无法读取草稿状态保留窗口、静默升级关闭运行中的 Foldmail 与卸载；Android 验证 30414→30415 覆盖安装与后台收信设置；Windows 安装器版本 0.3.6.0。
- 0.3.6-beta.6 发布包摘要：Android `eb9be3daf5ca8c086200d306f9d59f71d4004b9a5e71ba45c0d6146bc0d8da72`（40,616,724 字节），Windows `0ba2875c809c74a8204a9f7710041ee36ba3f4f728c6c3c31c1348568e27987d`（15,474,041 字节），Mac DMG `8a8836c4d0028489ae0a0ac21c8cdd217cfbeaeb62f678dcad81eaca0bd36929`（20,381,603 字节），Mac ZIP `0dc2d444d2d38e13a66e29e436883549d5d1ce6b47dfac8653b481cbbf1515c3`（17,602,223 字节）。Mac 构建号 16，临时签名与 DMG 校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.6 公开下载与旧客户端：0.3.5 和 0.3.6-beta.1 至 0.3.6-beta.5 的三端客户端在预发布渠道均看到 v0.3.6-beta.6 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.6/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。先前版本的发布内容未改。
- 0.3.6-beta.6 未在实体 Windows 电脑上人工操作 SmartScreen、系统启动取消对话框或非静默安装询问框，也未连接真实邮箱或真实图片网络。转发仅带入纯文本内容，迁移仍只支持同一局域网直连。
- [v0.3.6-beta.7 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.7)（版本提交 `4fdb169`）将侧栏「自动分类」改为默认收起、支持点击展开与收起，并在收起状态下保留当前分类徽章，继续包含收件箱自动分类、三端后台收信与新邮件通知、Windows「立即安装」直接启动与失败保留窗口、邮件转发及一次性迁移邮箱。
- 0.3.6-beta.7 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/52242783376)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/52242783531) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/52242783586) 均通过。Windows 与 Android 一次通过（Android 验证 30415→30416 覆盖安装，Windows 安装器版本 0.3.6.0）；Foldmail checks 中 `check` 和 `browser` 一次通过，`desktop` 先后因 macOS runner 排队超时、既有二维码解码偶发波动及 `hdiutil Resource busy` 重跑后通过，未修改产品代码。
- 0.3.6-beta.7 发布包摘要：Android `73c4926cdf0579d1e8cb1dcb8730fb3a34f85bc16f8f858fcaef5ae95c4905f1`（40,616,724 字节），Windows `55823dfa60940a99afcb936de8c44673530b7e2da50a034782303678ecdd55fe`（15,470,381 字节），Mac DMG `b895b39611b629eadef7e6c9b673f49719d1c847520311ec1dce53285facbacc`（20,381,965 字节），Mac ZIP `2e8d96602deb38c560a238ac86479b17bb5c6e5d2340f63f690c2326754a08f9`（17,602,704 字节）。Mac 构建号 17，临时签名与 DMG 校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.7 公开下载与旧客户端：0.3.5 和 0.3.6-beta.1 至 0.3.6-beta.6 的三端客户端在预发布渠道均看到 v0.3.6-beta.7 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.7/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。先前版本的发布内容未改。
- 0.3.6-beta.7 未在实体 Windows 电脑上人工操作 SmartScreen、系统启动取消对话框或非静默安装询问框，也未连接真实邮箱或真实图片网络。转发仅带入纯文本内容，迁移仍只支持同一局域网直连。
- [v0.3.6-beta.8 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.8)（版本提交 `5eb20c8`）支持按账号独立展开查看各邮箱的「收件箱」「已发送」和「垃圾邮件」，支持从 Gmail、Outlook 与 IMAP 服务商按需拉取已发送和垃圾邮件并独立翻页、本地已发送去重，垃圾邮件默认强制禁止自动加载外部图片，继续包含可折叠自动分类、三端后台收信与通知、Windows「立即安装」改进、邮件转发及一次性迁移邮箱。
- 0.3.6-beta.8 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/52882201061)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/52882201142) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/52882201082) 均通过。Windows 与 Android 一次通过（Android 验证 30416→30417 覆盖安装，Windows 安装器版本 0.3.6.0）；Foldmail checks 中 `check` 和 `browser` 一次通过，`desktop` 首次因 macOS runner 排队满 15 分钟自动取消，重跑一次通过，未修改产品代码。
- 0.3.6-beta.8 发布包摘要：Android `aa560635a2453d08d2459153b9d3de99e7aa6e2118bfc53e813bba11a7abdf17`（40,637,204 字节），Windows `1e213e821f9d571c7a29bb8414c15da7a59fe06c425265371238184b5efe00c6`（15,479,006 字节），Mac DMG `639d4b8e075b64b1e9b5296e5c016744538938fa2e78897e4a764841a090ac47`（20,393,376 字节），Mac ZIP `8a94f2be9b69d0a280cc4844764c21d8affbf51732e284cfd14444458e78e93e`（17,608,686 字节）。Mac 构建号 18，临时签名与 DMG 校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.8 公开下载与旧客户端：0.3.5 和 0.3.6-beta.1 至 0.3.6-beta.7 的三端客户端在预发布渠道均看到 v0.3.6-beta.8 并可匿名下载全部附件，下载文件与发布包逐字节一致且通过 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.8/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。先前版本的发布内容未改。
- 0.3.6-beta.8 未连接真实邮箱或真实图片网络，尚未在真实线上邮箱中实测各服务商的垃圾邮件/已发送目录；未在实体 Windows 电脑上人工操作 SmartScreen、系统启动取消对话框或非静默安装询问框。转发仅带入纯文本内容，迁移仍只支持同一局域网直连。
- [v0.3.6-beta.9 预发布版](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.6-beta.9)（版本提交 `b27d0d7`）新增垃圾邮件与收件箱服务端整理操作（「不是垃圾邮件」「移至垃圾邮件」「移至废纸篓」带二次确认，同步回 Gmail / Outlook / IMAP）与邮件列表及阅读区附件展示（三协议元数据提取与缓存），并修复 Android 360px 窄屏工具栏溢出，继续包含按账号独立展开已发送与垃圾邮件、可折叠自动分类、三端后台收信与通知、Windows「立即安装」改进、邮件转发及一次性迁移邮箱。
- 0.3.6-beta.9 的 [Foldmail checks](https://github.com/rayyu999/Foldmail/actions/runs/52927121658)、[Windows installer](https://github.com/rayyu999/Foldmail/actions/runs/52927121673) 和 [Android APK](https://github.com/rayyu999/Foldmail/actions/runs/52927121626) 全部一次通过（Android 验证 30417→30418 覆盖安装，Windows 安装器版本 0.3.6.0，macOS 打包冒烟与 Chromium 浏览器测试均一次通过）。
- 0.3.6-beta.9 发布包摘要：Android `f6abd52f41b80d365c8c2d8808b86df8c8c402ed3d997b25dee53507dd3aefa3`（40,637,204 字节），Windows `c9a9ff61381a0c39894bf42af3aa7b3eed7f099c11e81f080b177bf3038168d2`（15,484,540 字节），Mac DMG `05abdcef642169df8571452f5448ce435b74327e03c9115630a1df983304672f`（20,403,929 字节），Mac ZIP `1db9ba7362a8471f48ff73ab81460d942c0fa236e059baa6e6c29fe2c693a3e3`（17,614,818 字节）。Mac 构建号 19，临时签名与 DMG 校验通过；Android 签名证书与之前一致，v2/v3 和 16 KiB 对齐通过。
- 0.3.6-beta.9 公开下载与旧客户端：0.3.5 和 0.3.6-beta.1 至 0.3.6-beta.8 的三端客户端在预发布渠道均看到 v0.3.6-beta.9 并可匿名读取 [SHA-256 校验](https://github.com/rayyu999/Foldmail/releases/download/v0.3.6-beta.9/SHA256SUMS.txt)；正式渠道仍返回 v0.3.5 且无更新。先前版本的发布内容未改。
- 0.3.6-beta.9 未连接真实邮箱或真实图片网络，尚未在真实线上邮箱中实测 Gmail `gmail.modify` / Outlook `Mail.ReadWrite` 授权升级及各 IMAP 服务商的 `UID MOVE` / 废纸篓目录；未在实体 Windows 电脑上人工操作 SmartScreen、系统启动取消对话框或非静默安装询问框。附件仅展示元信息，暂不支持下载或发送附件。
