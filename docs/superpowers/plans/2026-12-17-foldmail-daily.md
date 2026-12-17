# Foldmail 日常使用版实施计划

> 使用 Superpowers 的 subagent-driven-development 分配独立任务。主线程负责接口、集成和验收。

**目标** 交付可记住账号、启动即能阅读和自动收信的桌面应用。

**架构** 沿用 AppKit 和 WebKit。桌面服务负责账号生命周期和本机记录。服务商适配器只处理邮件协议。加密文件只由桌面服务读写。

**技术栈** Python 3.12、macOS Security、cryptography AESGCM、原生 JavaScript 和预编译组件。

[产品规格](../specs/2026-12-17-foldmail-daily-design.md)

## 1. 本机加密存储

- [x] 先在 tests/test_vault.py 使用临时目录和替代密钥验证读写、拒绝篡改、密钥丢失、错误恢复和删除。禁止接触个人钥匙串。
- [x] 在 desktop/vault.py 实现 Vault(directory, key_source=None)。key_source(create: bool) 返回 32 字节。默认调用 macOS Security。load_all() 返回 (records, failed_count)，records 为字典列表。save(record) 和 remove(account_id) 写入或移除单个账号。不可恢复的错误使用 VaultError。每条记录顶层包含随机字符串 id。
- [x] 验证无明文、随机 nonce、文件名绑定、原子替换、权限和空目录不访问钥匙串。主线程固定预编译依赖及摘要。

## 2. 界面与接入

- [x] 在 tests/browser.cjs 增加桌面桥模拟场景。确认无账号时显示五家服务商和示例入口，保存选项可取消，关闭管理窗口后能继续阅读。
- [x] 在 public/index.html、style.css、accounts.css、accounts.js、ui.js 实现首屏、恢复状态、同步时间、错误提示和账号管理。沿用原三栏、窄屏、键盘行为和二次发送确认。
- [x] 由主线程在 public/store.js 提供接口。snapshot() 增加 starting、welcome、storageWarning。settings() 增加 autoReceive。真实账号增加 remembered 布尔值和 lastSync 字符串。connect(provider,email,password,remember,reconnectId) 和 authorize(provider,remember,reconnectId) 接入保存选择。showDemo(true) 进入示例，showDemo(false) 返回真实收件箱或欢迎页。setAutoReceive(enabled) 调整收信开关。

## 3. 收件效率

- [x] 在 tests/test_providers.py 增加同一账号的缓存命中、远端标志变化、UIDVALIDITY 变化和不完整响应的模拟用例。
- [x] 在 providers.py 增加可选参数 fetch_inbox(account,limit=30,cached=None)。cached 是单个账号上次成功读取的未应用本机标记的原始公开邮件列表。IMAP 和 Gmail 避免重新传输未变化的正文。Graph 保持一次批量读取。不得减弱 TLS 和只读约束。

## 4. 桌面集成

- [x] 主线程先补 tests/test_mailbox.py 和 tests/store.test.cjs 的重启、离线、重连、同步竞争、轮换与发送用例。
- [x] 在 desktop/mailbox.py 管理每个账号的快照、已发送、归档、标记和保存。desktop/service.py 接入 session、cached、inbox、patch、connect、oauth、disconnect 和 send。保存时串行检查账号身份。真实连接成功后才持久化。网络调用不阻塞界面。
- [x] 在 public/store.js 实现启动恢复、消息更新、单账号错误、临时连接和清理。desktop/main.py 使用加密存储并在 Dock 标记真实收件箱的未读数。保留关闭窗口可恢复的行为。

## 5. 交付

- [x] 更新 desktop/package_macos.py、desktop/runtime.json、tests/macos_smoke.py、.github/workflows/check.yml 和 README.md。已配置远程 CI 运行 python3 -m unittest discover -s tests、node --test tests/store.test.cjs、node tests/browser.cjs 和 macOS 启动检查。
- [x] 主线程逐项对照规格复查。使用 ast.parse、node --check、xmllint、plutil 和 codesign 校验语法、引用和签名。将已校验的预编译组件封装到 dist/Foldmail.app。校验版本、资源和安装副本。此工作区无 Git 远端，不创建或推送仓库。


## 本机验收

用户已授权本机串行模拟测试和重开应用。67 个 Python 测试、6 个 JavaScript 测试和 Chromium 交互检查通过。macOS 临时应用通过两轮启动验证。第一轮确认欢迎页和示例收件箱，使用替代密钥写入模拟邮件和星标。第二轮确认离线重启后能读取正文和星标。未读取个人钥匙串，未登录或投递真实邮件。当前工作区无远程仓库，未触发远程 CI。

旧版只显示示例收件箱，未打开写信窗口。已保存 0.2.0 回退包，安装并打开 0.3.0，核对欢迎页的五个服务商入口。应用副本与源文件一致，签名和依赖摘要均通过核对。

## 0.3.1 官方登录配置修复

- [x] 复现修改配置后仍使用原值的问题。确认配置生效后，原界面不再显示“重新读取配置”。
- [x] 保留 Gmail 和 Outlook 登录面板的配置入口。重新读取时，更新或清除由文件设置的值，保留启动前已有的非空环境变量。读取失败时保留原配置。授权期间禁止切换配置。
- [x] 串行运行 70 个 Python 测试、6 个 JavaScript 测试和 Chromium 交互检查。全部通过。使用临时配置启动 macOS 测试副本。确认在 Outlook 面板重新读取空配置后，界面恢复配置指引。检查示例收件箱，重启后离线读取模拟邮件和星标。
- [x] 确认 0.3.0 停留在欢迎页，退出并保留副本。安装 0.3.1，核对签名和安装内容。重开应用，确认独立窗口中的五个服务商入口和示例入口可见。未访问个人钥匙串，未连接真实邮箱，未发送邮件。

## GitHub 内测发布流程

1. 从已验收的 dist/Foldmail.app 复制应用。使用 ditto 生成 ZIP，使用 hdiutil 生成只读 DMG。为两个安装包生成 SHA256SUMS.txt。
2. 解压 ZIP，只读挂载 DMG。分别核对应用标识、版本、文件内容和签名。检查文件清单，排除真实设置、邮件缓存和密钥。
3. 将源码、空配置模板、说明和测试推送到私有仓库 rayyu999/Foldmail 的 main 分支。检查 GitHub Actions 的执行结果。将 v0.3.1 指向本次发布的提交。
4. 在 GitHub Release 上传安装包和校验文件。核对发布状态、标签目标及附件摘要。
