(() => {
  "use strict";
  const REMOTE_FOLDERS = ["inbox", "sent", "spam"];
  const examples = window.FoldmailSample;
  const sample = { accounts: examples.accounts, messages: examples.messages, errors: {}, folderErrors: {} };
  const live = { accounts: [], messages: [], errors: {}, folderErrors: {} };
  const listeners = new Set();
  const loading = new Map();
  const cacheReads = new WeakMap();
  const continuations = new Set();
  const failedPages = new Set();
  const syncedFolders = new Set();
  let viewId;
  const changes = new Map();
  const pendingWrites = new Map();
  const desktop = typeof window.foldmailRequest === "function";
  const hosted = desktop || location.origin === "http://localhost:8765";
  let current = desktop ? live : sample;
  let oauth = {};
  let available = false;
  let starting = desktop;
  let storageWarning = "";
  let autoReceive = true;
  let lastBadge = 0;
  let lastToast;
  let sequence = 0;

  function folderKey(accountId, folder = "inbox") {
    return accountId + "\n" + folder;
  }

  function normalizeFolder(folder) {
    return REMOTE_FOLDERS.includes(folder) ? folder : "inbox";
  }

  function moreFor(folder) {
    if (current !== live) return [];
    const suffix = "\n" + folder;
    const ids = [];
    for (const key of continuations) {
      if (key.endsWith(suffix)) ids.push(key.slice(0, -suffix.length));
    }
    return ids;
  }

  function snapshot() {
    const moreFolders = { inbox: moreFor("inbox"), sent: moreFor("sent"), spam: moreFor("spam") };
    return {
      demo: current === sample, accounts: [...current.accounts], errors: { ...current.errors },
      folderErrors: { ...current.folderErrors },
      starting, storageWarning,
      moreAccounts: moreFolders.inbox,
      moreFolders,
      loadingFolders: current === live ? [...loading.keys()] : [],
      loadingMore: current === live && [...loading.values()].some(req => req.more),
      welcome: desktop && !starting && current === live && !live.accounts.length,
      busy: starting || (current === live && loading.size > 0),
      messages: [...current.messages].sort((a, b) => Date.parse(b.date) - Date.parse(a.date)),
    };
  }

  function subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  function notify() {
    if (desktop && typeof document !== "undefined") {
      const count = live.messages.filter(m => m.folder === "inbox" && m.unread).length;
      if (count !== lastBadge) {
        lastBadge = count;
        void api("badge", { count }).catch(() => { lastBadge = -1; });
      }
    }
    for (const fn of listeners) fn();
  }

  function toast(message) {
    const host = document.querySelector("dialog[open]") || document.body;
    document.getElementById("fm-notice")?.remove();
    const alert = document.createElement("div");
    alert.id = "fm-notice";
    alert.setAttribute("role", "status");
    alert.textContent = message;
    host.append(alert);
    clearTimeout(lastToast);
    lastToast = setTimeout(() => alert.remove(), 3800);
  }

  async function api(path, data) {
    if (desktop) return window.foldmailRequest(path, data);
    if (!hosted) throw new Error("请从本机服务打开 Foldmail。");
    const options = { headers: { "X-Foldmail": "1" }, cache: "no-store" };
    if (data) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
    let response, result;
    try {
      response = await fetch("/api/" + path, options);
      result = await response.json();
    } catch {
      throw new Error("无法连接本机服务，请检查 Foldmail 是否仍在运行。");
    }
    if (!response.ok) throw new Error(result.error || "操作未完成，请稍后重试。");
    return result;
  }

  async function init() {
    if (!hosted) {
      notify();
      return;
    }
    starting = true;
    notify();
    try {
      const session = await api("session");
      available = true;
      oauth = session.oauth;
      viewId = session.viewId;
      live.accounts = session.accounts;
      storageWarning = session.storageWarning || "";
      autoReceive = session.autoReceive !== false;
      if (live.accounts.length) current = live;
      if (desktop) {
        await Promise.all(live.accounts.map(async account => {
          try {
            merge(account, await api("cached", { accountId: account.id }), false, "all");
          } catch (error) {
            live.errors[account.id] = error.message;
          }
        }));
      }
      const result = new URLSearchParams(location.search).get("auth");
      if (result) {
        history.replaceState(null, "", location.pathname);
        const messages = new Map([
          ["connected", "邮箱已连接，正在收取邮件。"],
          ["invalid", "授权链接已过期或已使用。请重新添加邮箱。"],
          ["cancelled", "已取消授权。"],
          ["duplicate", "此邮箱已在账号列表中。"],
          ["failed", "授权未完成。请检查应用配置、权限和网络，再重试。"],
        ]);
        toast(messages.get(result) || "请检查邮箱连接状态。");
      }
    } catch (error) {
      if (desktop) storageWarning = error.message;
      else toast(error.message);
    } finally {
      starting = false;
      notify();
    }
    if (current === live && autoReceive) await refresh();
  }

  function setMore(accountId, folder, hasMore) {
    const key = folderKey(accountId, folder);
    if (hasMore) continuations.add(key);
    else continuations.delete(key);
  }

  function merge(account, { messages, hasMore, folderHasMore, partial, removed = [] }, more = false, folder = "inbox") {
    if (!live.accounts.includes(account)) return;
    const id = account.id;
    if (folder === "all") {
      if (folderHasMore && typeof folderHasMore === "object") {
        for (const name of REMOTE_FOLDERS) setMore(id, name, !!folderHasMore[name]);
      } else {
        setMore(id, "inbox", !!hasMore);
      }
    } else {
      setMore(id, folder, !!hasMore);
    }
    const byId = new Map();
    const other = [];
    const flags = changes.get(id);
    for (const m of live.messages) {
      if (m.accountId !== id) {
        other.push(m);
        continue;
      }
      if (folder === "all") {
        if (partial || more) byId.set(m.id, m);
      } else if (folder === "inbox") {
        if (m.folder === "spam" || (m.folder === "sent" && String(m.id).startsWith("remote-sent:"))) other.push(m);
        else if (partial || more || m.folder === "sent" || (!desktop && m.folder === "archive")) byId.set(m.id, m);
      } else if (folder === "sent") {
        if (m.folder !== "sent") other.push(m);
        else if (partial || more || !String(m.id).startsWith("remote-sent:")) byId.set(m.id, m);
      } else if (folder === "spam") {
        if (m.folder !== "spam") other.push(m);
        else if (partial || more) byId.set(m.id, m);
      }
    }
    for (const m of messages) byId.set(m.id, { ...m, accountId: id, ...flags?.get(m.id) });
    for (const key of removed) byId.delete(key);
    const localSent = [];
    for (const m of byId.values()) {
      if (m.folder === "sent" && !String(m.id).startsWith("remote-sent:")) localSent.push(m);
      else other.push(m);
    }
    localSent.sort((a, b) => Date.parse(b.date) - Date.parse(a.date));
    live.messages = other.concat(localSent.slice(0, 100));
    if (flags && desktop && !pendingWrites.has(id)) {
      const present = new Set(live.messages.filter(m => m.accountId === id).map(m => m.id));
      for (const key of flags.keys()) if (!present.has(key)) flags.delete(key);
    }
  }

  function activeRequest(accountId) {
    for (const name of REMOTE_FOLDERS) {
      const pending = loading.get(folderKey(accountId, name));
      if (pending) return pending;
    }
    return null;
  }

  async function reloadCache(account) {
    const id = account.id;
    const pending = activeRequest(id);
    if (pending) {
      pending.reload = true;
      return;
    }
    const request = {};
    cacheReads.set(account, request);
    try {
      const result = await api("cached", { accountId: id });
      if (cacheReads.get(account) !== request || !live.accounts.includes(account)) return;
      merge(account, result, false, "all");
      if (result.lastSync) account.lastSync = result.lastSync;
    } catch {
      // A disconnected mailbox or a closing native host must not clear the list.
    }
  }

  if (desktop && window.addEventListener) {
    window.addEventListener("foldmailInboxChanged", async () => {
      await Promise.all(live.accounts.filter(a => a.remembered !== false).map(reloadCache));
      notify();
    });
  }

  async function syncOne(account, more = false, folder = "inbox") {
    folder = normalizeFolder(folder);
    const id = account.id;
    const key = folderKey(id, folder);
    cacheReads.delete(account);
    const request = { accountId: id, folder, more };
    loading.set(key, request);
    if (folder === "inbox") delete live.errors[id];
    else delete live.folderErrors[key];
    failedPages.delete(key);
    notify();
    try {
      const data = { accountId: id };
      if (folder !== "inbox") data.folder = folder;
      if (viewId) data.viewId = viewId;
      if (more) data.more = true;
      const result = await api("inbox", data);
      if (loading.get(key) !== request) return;
      merge(account, result, more, folder);
      if (folder === "inbox" && result.lastSync) account.lastSync = result.lastSync;
      if (!more && !result.incomplete) syncedFolders.add(key);
      if (result.warning) {
        if (folder === "inbox") live.errors[id] = result.warning;
        else live.folderErrors[key] = result.warning;
      }
      if (more && result.incomplete) failedPages.add(key);
    } catch (error) {
      if (loading.get(key) === request) {
        if (folder === "inbox") live.errors[id] = error.message;
        else live.folderErrors[key] = error.message;
        if (more) failedPages.add(key);
      }
    } finally {
      if (loading.get(key) === request) {
        loading.delete(key);
        if (request.reload) await reloadCache(account);
        notify();
      }
    }
  }

  async function loadMore(accountId, folder = "inbox") {
    folder = normalizeFolder(folder);
    if (current !== live || starting) return;
    const ready = live.accounts.filter(a => (!accountId || accountId === a.id) &&
      continuations.has(folderKey(a.id, folder)) && !loading.has(folderKey(a.id, folder)));
    await Promise.all(ready.map(a => syncOne(a, true, folder)));
  }

  async function ensureFolder(accountId, folder) {
    folder = normalizeFolder(folder);
    if (folder === "inbox" || current !== live || starting) return;
    const targets = live.accounts.filter(a => (!accountId || accountId === a.id) &&
      !syncedFolders.has(folderKey(a.id, folder)) && !loading.has(folderKey(a.id, folder)));
    await Promise.all(targets.map(a => syncOne(a, false, folder)));
  }

  function retry(accountId, folder = "inbox") {
    folder = normalizeFolder(folder);
    return failedPages.has(folderKey(accountId, folder)) ? loadMore(accountId, folder) : refresh(accountId, folder);
  }

  function setAutoReceive(enabled) {
    autoReceive = !!enabled;
    if (desktop) void api("autoReceive", { enabled: autoReceive }).catch(error => toast(error.message));
    notify();
  }

  async function reloadConfiguration() {
    const result = await api("reloadConfiguration", {});
    oauth = result.oauth;
    return oauth;
  }

  if (typeof document !== "undefined" && hosted) {
    window.setInterval(() => {
      if (autoReceive && current === live && !starting && !document.hidden && !document.querySelector("dialog[open]")) {
        void refresh();
      }
    }, 5 * 60 * 1000);
  }

  async function refresh(accountId, folder = "inbox") {
    folder = normalizeFolder(folder);
    if (current === sample) {
      if (folder !== "inbox") {
        toast("示例邮箱已是最新");
        return;
      }
      const next = examples.next(sample.accounts);
      if (next) {
        sample.messages.unshift(next);
        notify();
      }
      toast(next ? "收到 1 封示例邮件" : "示例邮箱已是最新");
    } else {
      await Promise.all(live.accounts
        .filter(a => (!accountId || a.id === accountId) && !loading.has(folderKey(a.id, folder)))
        .map(a => syncOne(a, false, folder)));
    }
  }

  function patch(accountId, id, fields) {
    const index = current.messages.findIndex(m => m.accountId === accountId && m.id === id);
    if (index < 0) return;
    const old = current.messages[index];
    const delta = {};
    for (const key of ["unread", "starred"]) {
      if (typeof fields[key] === "boolean" && old[key] !== fields[key]) delta[key] = fields[key];
    }
    if (!["sent", "spam"].includes(old.folder) && ["inbox", "archive"].includes(fields.folder) && fields.folder !== old.folder) {
      delta.folder = fields.folder;
    }
    if (!Object.keys(delta).length) return;
    current.messages[index] = { ...old, ...delta };
    if (current === live && (desktop || old.folder !== "sent")) {
      if (!changes.has(accountId)) changes.set(accountId, new Map());
      const flags = changes.get(accountId);
      flags.set(id, { ...flags.get(id), ...delta });
      if (desktop) {
        // Android accepts every edit immediately into its ordered local queue so
        // that destroying the WebView can't strand edits behind a pending reply.
        const prev = pendingWrites.get(accountId) || Promise.resolve();
        const write = () => api("patch", { accountId, id, fields: delta });
        const next = (window.foldmailPlatform === "android" ? write() : prev.then(write))
          .catch(error => {
            if (!live.accounts.some(a => a.id === accountId)) return;
            live.errors[accountId] = error.message;
            notify();
          }).finally(() => {
            if (pendingWrites.get(accountId) === next) pendingWrites.delete(accountId);
          });
        pendingWrites.set(accountId, next);
      }
    }
    notify();
  }

  const MOVE_ACTIONS = ["not_spam", "mark_spam", "trash"];

  async function moveMessage(accountId, id, action) {
    if (!MOVE_ACTIONS.includes(action)) throw new Error("不支持的邮件操作。");
    const dest = current;
    const account = dest.accounts.find(a => a.id === accountId);
    if (!account) throw new Error("账号已断开，请刷新后再试。");
    const index = dest.messages.findIndex(m => m.accountId === accountId && m.id === id);
    if (index < 0) throw new Error("这封邮件已不在当前列表中。");
    const old = dest.messages[index];
    const targetFolder = action === "not_spam" ? "inbox" : action === "mark_spam" ? "spam" : null;
    if (action === "not_spam" && old.folder !== "spam") throw new Error("仅垃圾邮件可以标记为不是垃圾邮件。");
    if (action === "mark_spam" && old.folder !== "inbox") throw new Error("仅收件箱邮件可以移至垃圾邮件。");
    if (action === "trash" && !["inbox", "spam"].includes(old.folder)) throw new Error("当前邮件不支持移至废纸篓。");

    if (dest === sample) {
      if (targetFolder) {
        dest.messages[index] = { ...old, folder: targetFolder };
      } else {
        dest.messages.splice(index, 1);
      }
      notify();
      return { removed: id, action, targetFolder };
    }

    const result = await api("moveMessage", { accountId, id, action });
    if (!live.accounts.includes(account)) return result;
    const removedId = result.removed || id;
    const before = live.messages.find(m => m.accountId === accountId && m.id === removedId) || old;
    live.messages = live.messages.filter(m => !(m.accountId === accountId && m.id === removedId));
    changes.get(accountId)?.delete(removedId);
    const moved = result.message || (targetFolder && result.newId
      ? { ...before, id: result.newId, folder: targetFolder }
      : null);
    if (moved) {
      live.messages = live.messages.filter(m => !(m.accountId === accountId && m.id === moved.id));
      live.messages.unshift({ ...moved, accountId });
    }
    if (result.refreshTarget && result.targetFolder) {
      syncedFolders.delete(folderKey(accountId, result.targetFolder));
      if (result.targetFolder === "inbox" && !loading.has(folderKey(accountId, "inbox"))) {
        void syncOne(account, false, "inbox");
      }
    }
    if (result.warning) live.errors[accountId] = result.warning;
    notify();
    return result;
  }

  async function send({ accountId, to, subject, body }) {
    const dest = current;
    const account = dest.accounts.find(a => a.id === accountId);
    if (!account) throw new Error("发件账号已变更，请重新选择。");
    to = to.trim();
    subject = subject.trim();
    if (!/^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(to)) throw new Error("请输入一个有效的收件地址。");
    if (!subject || !body.trim()) throw new Error("请填写主题和正文。");
    if (/[\r\n]/.test(subject) || subject.length > 512 || body.length > 100000) {
      throw new Error("请将主题限制在 512 个字符内，正文限制在 10 万个字符内。");
    }
    const result = dest === live ? await api("send", { accountId, to, subject, body }) : {};
    if (!dest.accounts.includes(account)) return;
    const sent = result.message || {
      id: "sent-" + Date.now() + "-" + (++sequence), accountId, fromName: "我", fromEmail: account.email,
      to, subject, body, folder: "sent", date: new Date().toISOString(), unread: false, starred: false,
    };
    if (!dest.messages.some(m => m.id === sent.id && m.accountId === accountId)) dest.messages.unshift(sent);
    if (result.warning) live.errors[accountId] = result.warning;
    notify();
    return result.warning;
  }

  async function disconnect(id) {
    const dest = live.accounts.some(a => a.id === id) ? live : sample;
    if (dest === live) {
      await api("disconnect", { accountId: id });
      for (const name of REMOTE_FOLDERS) {
        const key = folderKey(id, name);
        loading.delete(key);
        continuations.delete(key);
        failedPages.delete(key);
        syncedFolders.delete(key);
        delete live.folderErrors[key];
      }
      changes.delete(id);
      pendingWrites.delete(id);
    }
    dest.accounts = dest.accounts.filter(a => a.id !== id);
    dest.messages = dest.messages.filter(m => m.accountId !== id);
    delete dest.errors[id];
    if (current === live && !live.accounts.length && !desktop) current = sample;
    notify();
  }

  function showDemo(demo) {
    current = demo || (!desktop && !live.accounts.length) ? sample : live;
    notify();
  }

  function connected(account) {
    const index = live.accounts.findIndex(a => a.id === account.id);
    if (index === -1) live.accounts.push(account);
    else live.accounts[index] = account;
    current = live;
    void syncOne(account);
  }

  // 导入和重试会重复返回之前已成功的账号。只为新增账号收一次信，保留本机缓存和标记。
  function addTransferred(accounts) {
    if (!desktop || current !== live) return;
    for (const account of accounts) {
      if (!live.accounts.some(a => a.id === account.id || a.email.toLowerCase() === account.email.toLowerCase())) {
        connected(account);
      }
    }
  }

  async function connect(provider, email, password, remember = false, reconnectId) {
    const { account } = await api("connect", { provider, email, password, remember, reconnectId });
    connected(account);
  }

  function addSample(provider) {
    const account = examples.extra(provider, ++sequence);
    sample.accounts.push(account);
    sample.messages.unshift(examples.welcome(account));
    showDemo(true);
  }

  async function authorize(provider, remember = false, reconnectId) {
    const result = await api("oauth", { provider, remember, reconnectId });
    if (desktop) {
      connected(result.account);
    } else {
      location.assign(result.url);
    }
  }

  window.Foldmail = {
    snapshot, init, subscribe, refresh, loadMore, ensureFolder, retry, patch, moveMessage, send, toast, disconnect, connect, authorize, showDemo, addSample,
    setAutoReceive, reloadConfiguration, addTransferred,
    settings: () => ({ hosted, desktop, available, oauth, autoReceive, real: [...live.accounts], sample: [...sample.accounts] }),
  };
})();
