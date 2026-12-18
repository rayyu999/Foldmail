# Windows 更新下载停滞修复实施计划

按 Superpowers 执行计划流程逐项检查。参见[故障规格](../specs/2026-12-18-windows-update-download-design.md)。

**目标**　让用户能判断 Windows 更新的进度，并能从停滞中恢复。

**架构**　原生端为每次下载分配编号。工作线程只写入本次临时文件。设置页按编号读取进度或取消。原生端使用单调时钟检查期限。

**技术栈**　Python 标准库、WebView2、JavaScript、Playwright、GitHub Actions。

## 任务 1　复现

- [ ] 在 `tests/test_updates.py` 模拟短读。数据到达后先检查取消和期限，再写入并报告字节数。
- [ ] 在 `tests/test_update_service.py` 阻塞下载。用 `downloadUpdate` 启动，用 `downloadStatus` 和 `cancelDownload` 传入原生编号。断言进度、发布页、互斥、超时、取消、重试和临时文件清理。
- [ ] 在 `tests/browser.cjs` 按截图设置 Windows 更新。断言实际进度、重开、取消及重试。推送隔离分支并检查远程失败原因。

## 任务 2　实现

- [ ] 在 `desktop/updates.py` 使用 `response.read1(CHUNK_SIZE)` 读取可用数据。写入成功后回报累计长度。保留下载校验。
- [ ] 在 `desktop/update_service.py` 为 Windows 实现独立的下载状态。隔离网络等待和状态查询。用 `time.monotonic()` 判断停滞及总时限。限制残留线程。
- [ ] 在 `public/updates.js` 和 `public/updates.css` 显示进度。仅在当前编号有效时接受结果。下载期间允许取消和打开发布页。停止后支持重试。

## 任务 3　验收

- [ ] 在 `tests/windows_smoke.py` 验证安装后的原生交互。使用打包的运行时下载并核对公开版本。禁止启动下载的文件。
- [ ] 本机只检查语法、引用和 `git diff --check`。推送分支。通过 `gh workflow run windows.yml --ref fix/windows-update-download` 检查安装和卸载。核对 Foldmail checks 的 Python、Node、Chromium 和 macOS 结果。
- [ ] 记录远程验证结果和限制。保留原工作区与正式版。
