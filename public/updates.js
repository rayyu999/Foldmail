(() => {
  "use strict";
  const box = window.Foldmail;
  const request = window.foldmailRequest;
  // 浏览器预览没有原生桥接，无法检查或下载更新。
  if (typeof request !== "function") return;
  const { node, button } = box.ui;
  const PREFIX = {
    settings: "读取更新设置失败：", channel: "切换渠道失败：", check: "检查更新失败：",
    download: "下载失败：", releases: "无法打开发布页：",
  };
  const STATUS = ["empty", "current", "available", "unavailable"];

  // 状态留在模块里：关闭窗口不会取消进行中的操作，重新打开时接着显示。
  // 同一时间只有一个请求在途（应用端同样如此），所以切换渠道时不会有旧渠道的检查结果可显示。
  const state = { info: null, busy: "", result: null, done: null, error: null, pending: "stable" };
  let dialog = null;
  let title, version, status, actions;
  const channels = [];

  function set(patch) {
    Object.assign(state, patch);
    render();
  }

  function problem(scope, error) {
    return { scope, message: (error && error.message) || "操作未完成，请稍后重试。" };
  }

  function settings(result) {
    result = result || {};
    return { version: String(result.version || ""), channel: result.channel === "preview" ? "preview" : "stable", prerelease: !!result.prerelease };
  }

  async function load() {
    if (state.busy) return;
    set({ busy: "settings", error: null });
    try {
      set({ busy: "", info: settings(await request("updateSettings")) });
    } catch (error) {
      set({ busy: "", error: problem("settings", error) });
    }
  }

  async function choose(channel) {
    if (!state.info || state.busy || state.info.channel === channel) return;
    state.pending = channel;
    set({ busy: "channel", error: null, result: null, done: null });
    try {
      set({ busy: "", info: settings(await request("setUpdateChannel", { channel })) });
    } catch (error) {
      set({ busy: "", error: problem("channel", error) });
    }
  }

  async function check() {
    if (state.busy) return;
    set({ busy: "check", error: null, result: null, done: null });
    try {
      const result = await request("checkUpdates");
      if (!result || !STATUS.includes(result.status)) throw new Error("检查结果无法识别，请重试。");
      set({ busy: "", result });
    } catch (error) {
      set({ busy: "", error: problem("check", error) });
    }
  }

  async function download() {
    const result = state.result;
    if (state.busy || !result || result.status !== "available") return;
    set({ busy: "download", error: null });
    try {
      const done = await request("downloadUpdate", { version: result.version });
      if (!done || !["saved", "browser"].includes(done.status)) throw new Error("下载结果无法识别，请重试。");
      set({ busy: "", done });
    } catch (error) {
      set({ busy: "", error: problem("download", error) });
    }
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

  function retry() {
    const scope = state.error ? state.error.scope : "check";
    if (scope === "settings") load();
    else if (scope === "channel") choose(state.pending);
    else if (scope === "download") download();
    else if (scope === "releases") releases();
    else check();
  }

  // 只有无法保证下载成功时才给出手动发布页。
  function manual() {
    const scope = state.error ? state.error.scope : "";
    return scope === "check" || scope === "download" || scope === "releases" ||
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
      const prefix = PREFIX[error.scope];
      return [node("p", "error", error.message.startsWith(prefix.slice(0, -1)) ? error.message : prefix + error.message)];
    }
    if (busy === "settings") return [spinner("正在读取更新设置…")];
    if (busy === "check") return [spinner("正在检查更新…")];
    if (busy === "download") return [spinner("正在下载 " + result.version + "…")];
    if (done) {
      const saved = done.status === "saved";
      return [node("strong", "", saved ? "下载完成" : "已交给浏览器下载"),
        node("span", "detail", [done.filename, saved ? "已保存到 " + done.location + "。请手动安装。" : "请在浏览器中完成下载。"].filter(Boolean).join(" · "))];
    }
    if (result) {
      const kind = result.prerelease ? "预发布版" : "正式版";
      if (result.status === "available") {
        return [node("strong", "", "发现新版本 " + result.version),
          node("span", "detail", [kind, result.filename, sizeText(result.size)].filter(Boolean).join(" · "))];
      }
      if (result.status === "unavailable") return [node("p", "note", "发现新版本 " + result.version + "，但没有适用于这台设备的安装包。")];
      return [node("p", "note", result.status === "current" ? "当前已是最新版本。" : "这个渠道还没有发布版本。")];
    }
    return [node("p", "note", "手动检查更新，下载后由你选择何时安装。")];
  }

  function actionNodes() {
    const { busy, result, done, error } = state;
    const out = [];
    const add = (label, action, cls) => {
      const el = button(label, action, cls);
      el.disabled = !!busy;
      out.push(el);
    };
    if (busy === "settings") add("正在读取…", null, "primary");
    else if (busy === "check") add("正在检查…", null, "primary");
    else if (busy === "download") add("正在下载…", null, "primary");
    else if (error) {
      add("重试", retry, "primary");
      if (["releases", "download", "channel"].includes(error.scope)) add("检查更新", check, "secondary");
    }
    else if (done) add("检查更新", check, "primary");
    else if (result && result.status === "available") {
      add("下载更新", download, "primary");
      add("检查更新", check, "secondary");
    } else add("检查更新", check, "primary");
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
    status.replaceChildren(...statusNodes());
    actions.replaceChildren(...actionNodes());
    if (inside && !dialog.contains(document.activeElement)) {
      (actions.querySelector("button:not(:disabled)") || status).focus();
    }
  }

  function open() {
    if (dialog) {
      // A native menu command may arrive before the previous close event.
      if (!dialog.open) {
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
    panel.append(identity, group, status, actions);
    dialog.append(head, panel);
    // 关闭即移除，保证页面上同时只有一个 .fm-dialog。
    dialog.addEventListener("close", () => {
      if (!dialog || dialog.open) return;
      dialog.remove();
      dialog = null;
      channels.length = 0;
    });
    if (!state.info && !state.busy) load();
    render();
    document.body.append(dialog);
    dialog.showModal();
    title.focus({ preventScroll: true });
  }

  document.getElementById("settingsBtn").hidden = false;
  document.getElementById("welcomeSettings").hidden = false;
  box.openSettings = open;
})();
