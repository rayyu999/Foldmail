# Foldmail 桌面应用实施计划

> **For agentic workers:** 按 superpowers:executing-plans 执行。主线程处理相互依赖的界面、授权与封装工作。

**目标** 在 Apple 芯片的 Mac 上交付双击可用的 Foldmail.app。

**架构** AppKit 管理窗口和菜单。WebKit 加载随应用提供的收件箱。Python 在进程内调用现有的邮箱接口。

**技术栈** macOS、AppKit、WebKit、PyObjC、CPython 3.12 和 py2app 的预编译启动器。

**规格** [桌面应用规格](../specs/2026-12-17-foldmail-macos-design.md)

## 全局约束

只封装已发布的 arm64 或通用二进制。校验下载摘要。排除用户配置和缓存。保留浏览器入口。用户授权在本机打开应用并查看首屏。自动化测试交给远程 CI。

## 重点检查

- 主程序和动态库不得依赖开发目录、Homebrew 或系统 Python。
- 应用只能响应受信任的主页面。网络线程不得更新原生界面。
- OAuth 回调必须拒绝无效、过期或重复的请求。端口冲突不得影响阅读。
- 真实发送仍需确认。关闭窗口后可从 Dock 恢复。
- 程序包的文件清单不得包含用户凭据。

### Task 1 窗口和收件箱

- [x] 在 tests/test_desktop.py 写入回调和来源检查用例。使用模拟授权响应。
- [x] 在 desktop/ 创建应用入口、菜单和会话控制器。在 app.py 提取共用的收发逻辑。
- [x] 在 public/ 接入 WebKit 消息和菜单事件。保留现有浏览器请求。只在登录期间监听 OAuth 回调。

### Task 2 应用交付

- [x] 在 desktop/ 保存已校验的依赖清单和封装脚本。添加图标、应用属性和许可说明。
- [x] 使用预编译组件和应用源文件组装 Foldmail.app。对嵌入库和应用进行本机签名。将成品复制到 ~/Applications。
- [x] 更新 README.md 和 .github/workflows/check.yml。增加 macOS 启动、示例收件箱和退出清理用例。
- [x] 本机用 ast.parse、node --check、plutil、otool 和 codesign 检查语法、资源、动态库和签名。
- [x] 根据用户授权打开已安装的应用。确认独立窗口显示 3 个示例账号、10 封收件箱邮件、5 封未读邮件、正文和插图。

当前目录没有连接远程仓库。远程测试尚未执行。本机未登录真实邮箱，未发送邮件。
