# Foldmail 的 Outlook 登录实施计划

> 使用 superpowers:executing-plans 在当前会话中逐项执行。

**目标** 用户首次添加 Outlook 时可以直接登录微软账号。

**架构** 服务商模块统一选择客户端 ID。界面保留现有授权和回调流程。只有 Gmail 显示配置操作。

**技术栈** Python 3.12、JavaScript、AppKit、WebKit、Playwright 和 GitHub Actions。

**规格** [Outlook 登录规格](../specs/2026-12-17-outlook-sign-in-design.md)

## 全局约束

保留 PKCE S256 和本机回调。内置公共客户端不使用密钥。编译和测试交给远程 CI。本机只检查格式、语法、引用和封装内容，使用预编译组件组装 macOS 应用。

## 重点检查

- 空配置和空白 ID 都应启用 Outlook。
- 旧密钥不能随内置 ID 发送。自定义客户端仍能换取和刷新令牌。
- 清空自定义 ID 后，应用应恢复内置 ID。
- 首次添加和重新授权时都应隐藏开发者选项，并保留临时连接选择。
- Gmail 的重新读取配置操作应继续生效。示例模式不发起登录。

### Task 1: 默认客户端和登录入口

- [ ] 在 `tests/test_providers.py` 和 `tests/test_desktop.py` 检查授权地址、换取和刷新令牌的表单、默认状态及配置覆盖。预期内置 ID 与规格一致。表单不含 `client_secret`。
- [ ] 在 `tests/browser.cjs` 检查 Outlook 登录、重新授权和 Gmail 配置。更新 `tests/macos_smoke.py`，检查无配置时的实际桌面入口。
- [ ] 在 `providers.py` 的 `_oauth_client(provider)` 返回客户端 ID 和密钥。内置客户端始终返回空密钥。删除 `public/accounts.js` 和 `desktop/service.py` 中的 Entra 配置入口。
- [ ] 更新 `.env.example` 和 `README.md`，说明直接登录和可选覆盖。核对语法和引用后提交。
- [ ] 由远程 CI 执行 `python3 -m unittest discover -s tests`、`node --test tests/store.test.cjs`、`node tests/browser.cjs` 和 macOS 启动检查。确认全部通过。

### Task 2: macOS 交付

- [ ] 使用 `desktop/package_macos.py` 组装含新登录入口的应用。用 `codesign --verify --deep --strict` 检查签名。核对客户端 ID、界面文件和资源清单。
- [ ] 用 `ditto` 生成本地 ZIP。保留原应用和用户数据，记录真实登录的验证范围。
