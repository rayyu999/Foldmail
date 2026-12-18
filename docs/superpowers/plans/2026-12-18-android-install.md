# Android 下载后安装实施计划

> 使用 Superpowers 的 subagent-driven-development 和 test-driven-development 技能按项执行。主线程集成并验收。

**目标**　用户无需查找 APK 即可确认更新。

**架构**　Python 校验发布包。原生代码保存可信安装引用并向 Android 交接。页面只发起无参数的安装请求。

**工具**　Python、Java、AndroidX FileProvider、Playwright、GitHub Actions。

## 1. 原生安装

- [ ] 在 android/app/src/androidTest/java/com/foldmail/android/ 下加入真 APK 和模拟安装器检查。验证签名、包名、版本、篡改、渠道、只读 URI 与后台行为。
- [ ] 更新 android/app/src/main/AndroidManifest.xml 和 res/xml 文件。只暴露私有缓存中的安装子目录。
- [ ] 在同一 Android 应用的 Device.java 及安装辅助类实现 stageUpdate(path, name, sha256, size)、pendingUpdate()、installUpdate()。使用 ACTION_VIEW 直接交给系统安装器。禁止静默安装。

## 2. 设置页

- [ ] 先扩展 tests/browser.cjs。模拟 Android 下载、自动交接、后台、重开、取消重试和安装失败。保留桌面断言。
- [ ] 在 public/updates.js 及必要样式中实现“下载并安装”和“立即安装”。下载完成且设置窗口仍在前台时调用 installUpdate，参数为空对象。只在失败时提示手动入口。

## 3. 服务、版本和发布

- [ ] 在 tests/test_android.py 验证无参数安装、无网络重试、无邮件依赖和异常脱敏。由远程 CI 运行 python3 -m unittest discover -s tests 验证旧版缺少该能力。
- [ ] 更新 android/app/src/main/python/android_backend.py 与 MailSession.java。复用下载锁和网络线程。updateSettings 返回已就绪的安装包信息。校验失败时保留获取更新的入口。
- [ ] 更新 Android 构建版本和 README.md。在功能分支验证 Android APK、Foldmail checks 和安装签名。发布前检查 APK 与校验值，上传 Android 预发布版并验证匿名下载。
