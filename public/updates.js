(() => {
  "use strict";
  const box = window.Foldmail;
  const request = window.foldmailRequest;
  // 浏览器预览没有原生桥接，不显示设备设置。
  if (typeof request !== "function") return;
  const { node, button } = box.ui;
  const android = window.foldmailPlatform === "android";
  const windows = window.foldmailPlatform === "windows";
  const PREFIX = {
    settings: "读取更新设置失败：", channel: "切换渠道失败：", check: "检查更新失败：",
    download: "下载失败：", releases: "无法打开发布页：", images: "无法保存图片设置：",
  };
  const STATUS = ["empty", "current", "available", "unavailable"];
  // Windows 启动安装进程后退出。只有取消、失败或定位文件时才返回设置页。
  const INSTALL = {
    opened: ["已打开系统安装器", "请按系统提示确认。取消后可再次安装。"],
    cancelled: ["已取消安装", "安装包仍保存在下载目录。"],
    draftUnknown: ["无法确认邮件编辑状态", "未启动安装。请检查正在编辑或发送的邮件，然后重试。"],
    revealed: ["已在资源管理器中选中安装包", "双击安装包即可打开向导。"],
    revealFailed: ["无法定位安装包", "请在下载目录中查看已下载的安装包。"],
    ready: ["安装包已就绪", "系统安装器尚未打开，回到前台后可再次安装。"],
    invalid: ["安装包已失效", "请重新检查更新并下载。"],
    unavailable: ["无法打开系统安装器", windows ? "请重试，或定位安装包后双击打开。" : "请重试，或在浏览器中下载后手动安装。"],
    failed: ["无法开始安装", windows ? "请重试，或定位安装包后双击打开。" : "请重试，或在浏览器中下载后手动安装。"],
  };

  // 状态留在模块里：关闭窗口不会取消进行中的操作，重新打开时接着显示。
  // 下载期间禁止切换渠道。Windows 可以同时查看进度、取消或打开对应版本的发布页。
  // ready 是已验证、可安装的包；install 是最近一次安装请求的回答。
  // images 是外部图片的自动加载开关，由原生端保存；读到之前按默认开启显示。
  const state = { info: null, busy: "", result: null, done: null, error: null, pending: "stable", ready: "", install: null,
    transfer: null, images: null, imageBusy: false, imageError: "",
    receiving: null, receiveBusy: false, receiveError: "" };
  let dialog = null;
  let title, version, status, actions, imageBox, imageError;
  let backgroundBox, intervalSelect, notificationBox, receiveError;
  const channels = [];
  let refreshPending = false;

  function set(patch) {
    Object.assign(state, patch);
    render();
    if (refreshPending && !state.busy) refreshInstall();
  }

  // A previous Android Activity may finish downloading after this page loaded.
  // Refresh only the local state. Never open an installer from a notification.
  async function refreshInstall() {
    if (!android || !dialog?.open) { refreshPending = false; return; }
    if (state.busy) { refreshPending = true; return; }
    refreshPending = false;
    const info = state.info;
    const previous = state.ready;
    try {
      const result = await request("updateSettings");
      if (state.busy || state.info !== info || state.ready !== previous || result.channel !== info?.channel) return;
      const ready = staged(result);
      if (ready && ready.name !== previous?.name) set({ ready, install: null, done: null });
    } catch (_) { /* The existing settings and manual check remain usable. */ }
  }
  if (android) window.addEventListener("foldmailUpdateReady", refreshInstall);

  function problem(scope, error) {
    return { scope, message: (error && error.message) || "操作未完成，请稍后重试。" };
  }

  function settings(result) {
    result = result || {};
    return { version: String(result.version || ""), channel: result.channel === "preview" ? "preview" : "stable", prerelease: !!result.prerelease };
  }

  // 已验证的安装包由原生端报告；页面只认纯 .apk 文件名，且从不自动打开它。
  function staged(result) {
    const name = result && result.pendingInstall;
    return android && typeof name === "string" && /^[^/\\]+\.apk$/i.test(name) ? { name, version: "" } : "";
  }

  async function load() {
    if (state.busy) return;
    set({ busy: "settings", error: null });
    try {
      const result = await request("updateSettings");
      set({ busy: "", info: settings(result), ready: staged(result) });
    } catch (error) {
      set({ busy: "", error: problem("settings", error) });
    }
  }

  async function choose(channel) {
    if (!state.info || state.busy || state.info.channel === channel) return;
    const ready = state.ready;
    state.pending = channel;
    set({ busy: "channel", error: null, result: null, done: null, ready: "", install: null });
    try {
      const result = await request("setUpdateChannel", { channel });
      set({ busy: "", info: settings(result), ready: staged(result) });
    } catch (error) {
      // 渠道没有切换，已验证的安装包仍然有效。
      set({ busy: "", error: problem("channel", error), ready });
    }
  }

  async function check() {
    if (state.busy) return;
    set({ busy: "check", error: null, result: null, done: null, install: null });
    try {
      const result = await request("checkUpdates");
      if (!result || !STATUS.includes(result.status)) throw new Error("检查结果无法识别，请重试。");
      // 仍有更新时保留已验证的安装包；没有更新时它已无用。
      set({ busy: "", result, ready: result.status === "available" ? state.ready : "" });
    } catch (error) {
      set({ busy: "", error: problem("check", error) });
    }
  }

  async function download() {
    const result = state.result;
    if (state.busy || !result || result.status !== "available") return;
    const origin = dialog;
    set({ busy: "download", error: null, done: null });
    try {
      let done = await request("downloadUpdate", { version: result.version });
      if (windows && done?.status === "downloading") done = await followDownload(done);
      if (done?.status === "cancelled") {
        set({ busy: "", transfer: null, error: { scope: "download", message: "已取消下载。", cancelled: true } });
        return;
      }
      if (!done || !["saved", "browser"].includes(done.status)) throw new Error("下载结果无法识别，请重试。");
      const ready = done.status === "saved" && (android ? done.installable === true : windows)
        ? { name: done.filename, version: result.version } : "";
      set({ busy: "", transfer: null, done, ready, install: null });
      // Windows 等待用户点击，启动安装进程后再退出。
      if (android && ready && dialog && dialog === origin && dialog.open && document.visibilityState === "visible") install();
    } catch (error) {
      set({ busy: "", transfer: null, error: problem("download", error) });
    }
  }

  async function followDownload(first) {
    const { id } = first;
    if (!Number.isSafeInteger(id) || id <= 0) throw new Error("下载任务无效，请重试。");
    const transfer = { id, received: 0, cancel: false, linkError: "", opening: false };
    set({ transfer });
    // 串行查询。取消替代下一次查询，避免两个答复交错或重复发起下载。
    while (true) {
      await new Promise(resolve => setTimeout(resolve, 400));
      const step = await request(transfer.cancel ? "cancelDownload" : "downloadStatus", { id });
      if (step?.status !== "downloading") return step;
      if (step.id !== id || !Number.isSafeInteger(step.received) || step.received < transfer.received ||
          step.received > state.result.size) throw new Error("下载进度无效，请重试。");
      if (transfer.received !== step.received) {
        transfer.received = step.received;
        // 不重建按钮，保留鼠标和键盘焦点。
        if (dialog) status.replaceChildren(...statusNodes());
      }
    }
  }

  async function releaseDuringDownload() {
    const transfer = state.transfer;
    if (!transfer || transfer.opening) return;
    transfer.opening = true;
    transfer.linkError = "";
    try {
      await request("openReleases");
    } catch (error) {
      transfer.linkError = PREFIX.releases + problem("releases", error).message;
    } finally {
      transfer.opening = false;
      if (state.transfer === transfer && dialog) status.replaceChildren(...statusNodes());
    }
  }

  // 页面不提交路径、网址或版本，由原生端决定安装哪个包。
  function install() { return packageAction(false); }

  async function packageAction(reveal) {
    if (state.busy || !state.ready) return;
    set({ busy: reveal ? "reveal" : "install", error: null, install: null });
    let outcome;
    try {
      const result = await request(reveal ? "revealUpdate" : "installUpdate", {});
      const allowed = ["invalid", "unavailable"];
      if (!windows) allowed.push("opened", "ready");
      else if (reveal) allowed.push("revealed");
      else allowed.push("cancelled", "draftUnknown");
      if (!allowed.includes(result?.status)) throw new Error("安装结果无法识别，请重试。");
      outcome = { status: reveal && result.status === "unavailable" ? "revealFailed" : result.status };
      if (windows && result.status === "unavailable" && Number.isSafeInteger(result.code) && result.code > 0)
        outcome.message = "Windows 错误码 " + result.code + "。";
    } catch (error) {
      outcome = { status: reveal ? "revealFailed" : "failed", message: (error && error.message) || "" };
    }
    set({ busy: "", install: outcome, ...(outcome.status === "invalid" ? { ready: "", done: null, result: null } : {}) });
  }

  async function releases() {
    if (state.busy) return;
    set({ busy: "releases", error: null });
    try {
      await request("openReleases");
      set({ busy: "" });
    } catch (error) {
      set({ busy: "", error: problem("releases", error) });
    }
  }

  // 页面只提交开关；当前打开的邮件随即按新设置读取图片。
  async function chooseImages(enabled) {
    if (state.imageBusy) return;
    set({ imageBusy: true, imageError: "" });
    try {
      const result = await request("setImageSettings", { autoImages: enabled });
      const value = !!(result && result.autoImages);
      set({ imageBusy: false, images: value });
      if (window.FoldmailRich) window.FoldmailRich.setAutoImages(value);
    } catch (error) {
      set({ imageBusy: false, imageError: PREFIX.images + ((error && error.message) || "操作未完成，请稍后重试。") });
    }
  }

  async function loadImages() {
    if (state.imageBusy) return;
    set({ imageBusy: true, imageError: "" });
    try {
      const result = await request("imageSettings", {});
      set({ imageBusy: false, images: !!(result && result.autoImages) });
    } catch (error) {
      set({ imageBusy: false, imageError: "读取图片设置失败：" + ((error && error.message) || "操作未完成，请稍后重试。") });
    }
  }

  // 三项设置由原生端一起保存。读写期间锁定整组，关闭再打开也要等上次请求结束。
  async function syncReceiving(change) {
    if (state.receiveBusy || (change && !state.receiving)) return renderReceiving();
    const previous = state.receiving;
    const active = document.activeElement;
    state.receiveBusy = true;
    state.receiveError = "";
    if (change) state.receiving = { ...previous, ...change };
    renderReceiving();
    try {
      state.receiving = change
        ? await request("setReceiveSettings", state.receiving)
        : await request("receiveSettings", {});
    } catch (error) {
      state.receiving = change ? previous : null;
      state.receiveError = error?.message || (change ? "无法保存收信设置，请重试。" : "无法读取收信设置，请重新打开设置。");
    }
    state.receiveBusy = false;
    renderReceiving();
    // 禁用控件会使它失去焦点。只在原窗口内恢复，用户已移到别处时不打断。
    if (change && dialog?.open && dialog.contains(active) &&
        (document.activeElement === document.body || document.activeElement === dialog)) {
      active.focus({ preventScroll: true });
      if (state.receiveError) receiveError.scrollIntoView({ block: "nearest" });
    }
  }

  function renderReceiving() {
    if (!dialog) return;
    const value = state.receiving;
    const locked = state.receiveBusy || !value;
    backgroundBox.checked = !!value?.background;
    backgroundBox.disabled = locked;
    intervalSelect.value = String(value?.interval ?? 15);
    intervalSelect.disabled = locked || !value.background;
    notificationBox.checked = !!value?.notifications;
    notificationBox.disabled = locked;
    receiveError.textContent = state.receiveError;
  }

  function retry() {
    const scope = state.error ? state.error.scope : "check";
    if (scope === "settings") load();
    else if (scope === "channel") choose(state.pending);
    else if (scope === "download") download();
    else if (scope === "releases") releases();
    else check();
  }

  // 失败后仍可手动打开官方发布页。
  function manual() {
    const scope = state.error ? state.error.scope : "";
    const status = state.install ? state.install.status : "";
    return scope === "check" || scope === "download" || scope === "releases" ||
      ["invalid", "unavailable", "failed"].includes(status) ||
      (state.result && state.result.status === "unavailable") || (state.done && state.done.status === "browser");
  }

  function sizeText(size) {
    if (!Number.isFinite(size) || size <= 0) return "";
    return size >= 1048576 ? (size / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(size / 1024)) + " KB";
  }

  function spinner(text) {
    const row = node("p", "row");
    const dot = node("span", "spin");
    dot.setAttribute("aria-hidden", "true");
    row.append(dot, text);
    return row;
  }

  function statusNodes() {
    const { busy, result, done, error } = state;
    if (error) {
      if (error.cancelled) return [node("p", "note", error.message)];
      const prefix = PREFIX[error.scope];
      return [node("p", "error", error.message.startsWith(prefix.slice(0, -1)) ? error.message : prefix + error.message)];
    }
    if (busy === "settings") return [spinner("正在读取更新设置…")];
    if (busy === "check") return [spinner("正在检查更新…")];
    if (state.transfer) {
      const { received, cancel, linkError } = state.transfer;
      const total = result.size;
      const line = cancel ? "正在取消下载…" : !received ? "正在连接下载服务器…" :
        received === total ? "正在校验并保存安装包…" : "正在下载 " + result.version + " · " + Math.floor(received * 100 / total) + "%";
      const meter = node("progress", "download-progress");
      meter.setAttribute("aria-label", "安装包下载进度");
      meter.max = total;
      meter.value = received;
      const rows = [node("strong", "", line), meter,
        node("span", "detail", (received ? sizeText(received) : "0 KB") + " / " + sizeText(total))];
      if (linkError) rows.push(node("p", "error", linkError));
      return rows;
    }
    if (busy === "download") return [spinner("正在下载 " + result.version + "…")];
    if (busy === "reveal") return [spinner("正在定位安装包…")];
    if (busy === "install" && windows) return [spinner("正在请求 Windows 打开安装向导…")];
    if (state.install) {
      const [head, tip] = INSTALL[state.install.status];
      return [node("strong", "", head), node("span", "detail", state.install.message ? state.install.message + " " + tip : tip)];
    }
    if (done) {
      const saved = done.status === "saved";
      return [node("strong", "", saved ? "下载完成" : "已交给浏览器下载"),
        node("span", "detail", [done.filename, saved ? "已保存到 " + done.location +
          (state.ready ? (windows ? "。点击「立即安装」启动安装程序。启动成功后，Foldmail 会自动退出。" : "。可立即安装。") : "。请手动安装。")
          : "请在浏览器中完成下载。"].filter(Boolean).join(" · "))];
    }
    if (result) {
      const kind = result.prerelease ? "预发布版" : "正式版";
      if (result.status === "available") {
        const out = [node("strong", "", "发现新版本 " + result.version),
          node("span", "detail", [kind, result.filename, sizeText(result.size)].filter(Boolean).join(" · "))];
        if (android) out.push(node("p", "note", "安装时系统会请求确认，首次可能需要允许此来源。"));
        return out;
      }
      if (result.status === "unavailable") return [node("p", "note", "发现新版本 " + result.version + "，但没有适用于这台设备的安装包。")];
      return [node("p", "note", result.status === "current" ? "当前已是最新版本。" : "这个渠道还没有发布版本。")];
    }
    if (state.ready) return [node("strong", "", "安装包已就绪"), node("span", "detail", state.ready.name + " 可立即安装。")];
    return [node("p", "note", "手动检查更新，下载后由你选择何时安装。")];
  }

  function actionNodes() {
    const { busy, result, done, error, ready, install: outcome } = state;
    const out = [];
    const add = (label, action, cls) => {
      const el = button(label, action, cls);
      el.disabled = !!busy;
      out.push(el);
    };
    if (busy === "settings") add("正在读取…", null, "primary");
    else if (busy === "check") add("正在检查…", null, "primary");
    else if (state.transfer) {
      const transfer = state.transfer;
      const cancel = button(transfer.cancel ? "正在取消…" : "取消下载", () => {
        transfer.cancel = true;
        render();
      }, "secondary");
      cancel.disabled = transfer.cancel;
      out.push(cancel, button("前往 GitHub 发布页", releaseDuringDownload, "link"));
    }
    else if (busy === "download") add("正在下载…", null, "primary");
    else if (busy === "install") add("正在安装…", null, "primary");
    else if (busy === "reveal") add("正在定位…", null, "primary");
    else if (error) {
      add("重试", retry, "primary");
      if (["releases", "download", "channel"].includes(error.scope)) add("检查更新", check, "secondary");
      if (ready) add("立即安装", install, "secondary");
    }
    else if (outcome) {
      if (outcome.status === "invalid") add("检查更新", check, "primary");
      else {
        add(["unavailable", "failed", "draftUnknown"].includes(outcome.status) ? "重试" : "立即安装", install, "primary");
        if (windows && ready) add("定位安装包", () => packageAction(true), "secondary");
        add("检查更新", check, "secondary");
      }
    }
    else if (done) {
      if (ready) add("立即安装", install, "primary");
      add("检查更新", check, ready ? "secondary" : "primary");
    }
    else if (result && result.status === "available") {
      // 已验证的安装包就是这次检查到的版本时，不再重复下载。
      const same = ready && (ready.version === result.version || ready.name === result.filename);
      if (!same) add(android ? "下载并安装" : "下载更新", download, "primary");
      if (ready) add(same ? "立即安装" : "立即安装已下载的 " + (ready.version || ready.name), install,
                     same ? "primary" : "secondary");
      add("检查更新", check, "secondary");
    } else {
      if (ready) add("立即安装", install, "primary");
      add("检查更新", check, ready ? "secondary" : "primary");
    }
    if (manual() && error?.scope !== "releases") add("前往 GitHub 发布页", releases, "link");
    return out;
  }

  function render() {
    if (!dialog) return;
    const active = document.activeElement;
    const inside = dialog.contains(active) && active !== dialog;
    version.textContent = state.info
      ? "版本 " + state.info.version + " · " + (state.info.prerelease ? "预发布版" : "正式版")
      : state.busy === "settings" ? "正在读取版本…" : "版本未知";
    for (const el of channels) {
      el.setAttribute("aria-pressed", String(!!state.info && state.info.channel === el.dataset.channel));
      el.disabled = !state.info || !!state.busy;
    }
    if (imageBox) {
      imageBox.checked = state.images !== false;
      imageBox.disabled = state.imageBusy;
      imageError.textContent = state.imageError;
    }
    status.replaceChildren(...statusNodes());
    actions.replaceChildren(...actionNodes());
    if (inside && !dialog.contains(document.activeElement)) {
      (actions.querySelector("button:not(:disabled)") || status).focus();
    }
  }

  function receivingGroup() {
    const group = node("div", "receiving");
    const toggle = (field, text, description) => {
      const input = node("input", "check");
      input.type = "checkbox";
      input.id = "fm-receive-" + field;
      input.addEventListener("change", () => syncReceiving({ [field]: input.checked }));
      const label = node("label", "auto");
      label.append(input, text);
      const note = node("p", "note", description);
      note.id = input.id + "-note";
      input.setAttribute("aria-describedby", note.id);
      group.append(label, note);
      return input;
    };
    group.append(node("h3", "group", "收信与通知"));
    backgroundBox = toggle("background", "后台收信", android
      ? "只为保存在本机的邮箱收信。网络或省电限制可能延迟收信。"
      : "窗口隐藏或最小化时，只为保存在本机的邮箱收信。退出应用后停止。");

    const row = node("div", "receive-interval");
    const label = node("label", "", "后台收信频率");
    intervalSelect = node("select", "input");
    intervalSelect.id = "fm-receive-interval";
    label.htmlFor = intervalSelect.id;
    for (const minutes of android ? [15, 30, 60] : [5, 15, 30, 60]) {
      intervalSelect.append(new Option(minutes + " 分钟", String(minutes)));
    }
    intervalSelect.addEventListener("change", () => syncReceiving({ interval: Number(intervalSelect.value) }));
    row.append(label, intervalSelect);
    group.append(row);

    notificationBox = toggle("notifications", "新邮件通知", "系统通知只显示新邮件数量。");
    receiveError = node("p", "error");
    receiveError.setAttribute("role", "alert");
    group.append(receiveError);
    return group;
  }

  // 外部图片的隐私代价写在这里：发件人能知道 IP 地址和阅读时间。
  function imagesGroup() {
    const group = node("div", "update-images");
    const label = node("label", "auto");
    imageBox = node("input", "check");
    imageBox.type = "checkbox";
    imageBox.id = "fm-auto-images";
    label.htmlFor = "fm-auto-images";
    label.append(imageBox, "打开邮件时自动加载外部图片");
    imageBox.addEventListener("change", () => chooseImages(imageBox.checked));
    imageError = node("p", "error");
    imageError.setAttribute("role", "alert");
    group.append(node("h3", "group", "邮件图片"), label,
      node("p", "note", "发件人可借此知道你的 IP 地址和阅读时间。关闭后仍可在单封邮件中点“显示图片”。"), imageError);
    return group;
  }

  function open() {
    if (dialog) {
      // A native menu command may arrive before the previous close event.
      if (!dialog.open) {
        syncReceiving();
        dialog.showModal();
        title.focus({ preventScroll: true });
      }
      return;
    }
    dialog = node("dialog", "dialog");
    dialog.id = "updateSettings";
    dialog.setAttribute("aria-labelledby", "fm-update-title");
    const head = node("header", "head");
    title = node("h2", "title", "设置");
    title.id = "fm-update-title";
    title.tabIndex = -1;
    const close = button("×", () => dialog.close(), "round");
    close.setAttribute("aria-label", "关闭");
    head.append(title, close);

    const identity = node("div", "identity");
    const mark = node("img", "icon");
    mark.src = "logo.svg";
    mark.alt = "";
    const labels = node("div", "labels");
    version = node("span", "caption");
    labels.append(node("strong", "name", "Foldmail"), version);
    identity.append(mark, labels);

    const group = node("div", "update-channel");
    const choices = node("div", "channels");
    choices.setAttribute("role", "group");
    choices.setAttribute("aria-label", "更新渠道");
    for (const [value, label] of [["stable", "正式版"], ["preview", "预发布版"]]) {
      const el = button(label, () => choose(value), "channel");
      el.dataset.channel = value;
      channels.push(el);
      choices.append(el);
    }
    group.append(node("h3", "group", "更新渠道"), choices,
      node("p", "note", "选择预发布版可提前试用新功能，也会收到正式版更新。"));

    status = node("div", "update-status");
    status.setAttribute("role", "status");
    status.tabIndex = -1;
    actions = node("div", "update-actions");
    const panel = node("div", "panel");
    panel.append(identity);
    if (box.openTransfer && box.settings().available && !box.snapshot().demo) {
      const transfer = button("迁移邮箱", () => {
        dialog.close();
        box.openTransfer();
      }, "transfer-entry");
      transfer.id = "transferBtn";
      transfer.prepend(window.lucide.createElement(window.lucide.QrCode));
      transfer.append(window.lucide.createElement(window.lucide.ChevronRight));
      panel.append(transfer);
    }
    panel.append(receivingGroup(), imagesGroup(), group, status, actions);
    dialog.append(head, panel);
    // 关闭即移除，保证页面上同时只有一个 .fm-dialog。
    dialog.addEventListener("close", () => {
      if (!dialog || dialog.open) return;
      dialog.remove();
      dialog = null;
      channels.length = 0;
      // 重开时不再声称安装器已打开，只保留可安装入口。
      if (["opened", "ready"].includes(state.install?.status)) state.install = null;
    });
    const refresh = android && state.info && !state.busy && !state.ready;
    if (!state.info && !state.busy) load();
    if (state.images === null && !state.imageBusy) loadImages();
    syncReceiving();
    render();
    document.body.append(dialog);
    dialog.showModal();
    title.focus({ preventScroll: true });
    if (refresh) refreshInstall();
  }

  document.getElementById("settingsBtn").hidden = false;
  document.getElementById("welcomeSettings").hidden = false;
  box.openSettings = open;
})();
