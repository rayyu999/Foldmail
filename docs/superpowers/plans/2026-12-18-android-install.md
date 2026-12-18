# Android 下载后安装实施计划

> 使用 Superpowers 的 subagent-driven-development 和 test-driven-development 技能按项执行。主线程集成并验收。

**目标**　用户无需查找 APK 即可确认更新。

**架构**　Python 校验发布包。原生代码保存可信安装引用并向 Android 交接。页面只发起无参数的安装请求。

**工具**　Python、Java、AndroidX FileProvider、Playwright、GitHub Actions。

## 1. 原生安装

- [x] 在 android/app/src/androidTest/java/com/foldmail/android/ 下加入真 APK 和模拟安装器检查。验证签名、包名、版本、篡改、渠道、只读 URI 与后台行为。
- [x] 更新 android/app/src/main/AndroidManifest.xml 和 res/xml 文件。只暴露私有缓存中的安装子目录。
- [x] 在同一 Android 应用的 Device.java 及安装辅助类实现 stageUpdate(path, name, sha256, size)、pendingUpdate()、installUpdate()。使用 ACTION_VIEW 直接交给系统安装器。禁止静默安装。

## 2. 设置页

- [x] 先扩展 tests/browser.cjs。模拟 Android 下载、自动交接、后台、重开、取消重试和安装失败。保留桌面断言。
- [x] 在 public/updates.js 及必要样式中实现“下载并安装”和“立即安装”。下载完成且设置窗口仍在前台时调用 installUpdate，参数为空对象。只在失败时提示手动入口。

## 3. 服务、版本和发布

- [x] 在 tests/test_android.py 验证无参数安装、无网络重试、无邮件依赖和异常脱敏。由远程 CI 运行 python3 -m unittest discover -s tests 验证旧版缺少该能力。
- [x] 更新 android/app/src/main/python/android_backend.py 与 MailSession.java。复用下载锁和网络线程。updateSettings 返回已就绪的安装包信息。校验失败时保留获取更新的入口。
- [x] 更新 Android 构建版本和 README.md。在功能分支验证 Android APK、Foldmail checks 和安装签名。发布前检查 APK 与校验值，上传 Android 预发布版并验证匿名下载。

## 4. 验收记录

- [旧版验证](https://github.com/rayyu999/Foldmail/actions/runs/50239551088)在新增的 Android 更新用例中出现 4 项失败和 1 项错误。[发布提交的回归检查](https://github.com/rayyu999/Foldmail/actions/runs/50243405750)通过。浏览器用例覆盖后台下载、页面重建、取消重试和安装器不可用。
- [Android 15 模拟器验证](https://github.com/rayyu999/Foldmail/actions/runs/50243406024/attempts/2)通过。常规设备测试通过 11 项。安装来源授权后，单独运行的第 12 项通过。测试使用临时签名的模拟更新包。系统显示「更新」后，测试取消安装，并确认设置页显示「立即安装」。测试未执行覆盖安装，未使用真实邮箱。
- [Android 0.3.4-beta.4](https://github.com/rayyu999/Foldmail/releases/tag/v0.3.4-beta.4) 对应提交 `bbd7ce7`，版本代码为 `30404`。APK 沿用 beta.3 的签名证书。安装包大小为 38,782,631 字节。[SHA-256 校验文件](https://github.com/rayyu999/Foldmail/releases/download/v0.3.4-beta.4/SHA256SUMS.txt)与 APK 一同发布。
- 发布后，使用 beta.3 的更新程序匿名查询两个渠道。预发布渠道返回 beta.4，正式渠道返回 0.3.3。更新程序和公开直链下载的 APK 均与本地签名包逐字节一致。
- 从 beta.3 或更早版本升级时，用户仍需手动打开 APK 一次。首次使用应用内安装时，系统可能要求授权。不同厂商的授权流程可能不同。桌面预发布版保留 beta.3。旧版桌面客户端检查预发布渠道时，可能提示 beta.4 没有适用的安装包。
