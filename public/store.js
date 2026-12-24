(() => {
  "use strict";
  const examples = window.FoldmailSample;
  const sample = { accounts: examples.accounts, messages: examples.messages, errors: {} };
  const live = { accounts: [], messages: [], errors: {} };
  const listeners = new Set();
  const loading = new Map();
  const cacheReads = new WeakMap();
  const continuations = new Set();
  const failedPages = new Set();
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

  function snapshot() {
    return {
      demo: current === sample, accounts: [...current.accounts], errors: { ...current.errors },
      starting, storageWarning,
      moreAccounts: current === live ? [...continuations] : [],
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
            merge(account, await api("cached", { accountId: account.id }));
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

  function merge(account, { messages, hasMore, partial, removed = [] }, more = false) {
    if (!live.accounts.includes(account)) return;
    const id = account.id;
    if (hasMore) continuations.add(id);
    else continuations.delete(id);
    const byId = new Map();
    const other = [];
    const flags = changes.get(id);
    for (const m of live.messages) {
      if (m.accountId !== id) other.push(m);
      else if (partial || more || m.folder === "sent" || (!desktop && m.folder === "archive")) byId.set(m.id, m);
    }
    for (const m of messages) byId.set(m.id, { ...m, accountId: id, ...flags?.get(m.id) });
    for (const key of removed) byId.delete(key);
    const sent = [];
    for (const m of byId.values()) {
      if (m.folder === "sent") sent.push(m);
      else other.push(m);
    }
    sent.sort((a, b) => Date.parse(b.date) - Date.parse(a.date));
    live.messages = other.concat(sent.slice(0, 100));
    if (flags && desktop && !pendingWrites.has(id)) {
      for (const key of flags.keys()) if (!byId.has(key)) flags.delete(key);
    }
  }

  async function reloadCache(account) {
    const id = account.id;
    const pending = loading.get(id);
    if (pending) {
      pending.reload = true;
      return;
    }
    const request = {};
    cacheReads.set(account, request);
    try {
      const result = await api("cached", { accountId: id });
      if (cacheReads.get(account) !== request || !live.accounts.includes(account)) return;
      merge(account, result);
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

  async function syncOne(account, more = false) {
    const id = account.id;
    cacheReads.delete(account);
    const request = { more };
    loading.set(id, request);
    delete live.errors[id];
    failedPages.delete(id);
    notify();
    try {
      const data = { accountId: id };
      if (viewId) data.viewId = viewId;
      if (more) data.more = true;
      const result = await api("inbox", data);
      if (loading.get(id) !== request) return;
      merge(account, result, more);
      if (result.lastSync) account.lastSync = result.lastSync;
      if (result.warning) live.errors[id] = result.warning;
      if (more && result.incomplete) failedPages.add(id);
    } catch (error) {
      if (loading.get(id) === request) {
        live.errors[id] = error.message;
        if (more) failedPages.add(id);
      }
    } finally {
      if (loading.get(id) === request) {
        loading.delete(id);
        if (request.reload) await reloadCache(account);
        notify();
      }
    }
  }

  async function loadMore(accountId) {
    if (current !== live || starting) return;
    const ready = live.accounts.filter(a => (!accountId || accountId === a.id) &&
      continuations.has(a.id) && !loading.has(a.id));
    await Promise.all(ready.map(a => syncOne(a, true)));
  }

  function retry(accountId) {
    return failedPages.has(accountId) ? loadMore(accountId) : refresh(accountId);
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

  async function refresh(accountId) {
    if (current === sample) {
      const next = examples.next(sample.accounts);
      if (next) {
        sample.messages.unshift(next);
        notify();
      }
      toast(next ? "收到 1 封示例邮件" : "示例邮箱已是最新");
    } else {
      await Promise.all(live.accounts.filter(a => (!accountId || a.id === accountId) && !loading.has(a.id)).map(a => syncOne(a)));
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
    if (old.folder !== "sent" && ["inbox", "archive"].includes(fields.folder) && fields.folder !== old.folder) {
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
      loading.delete(id);
      continuations.delete(id);
      failedPages.delete(id);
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
    snapshot, init, subscribe, refresh, loadMore, retry, patch, send, toast, disconnect, connect, authorize, showDemo, addSample,
    setAutoReceive, reloadConfiguration, addTransferred,
    settings: () => ({ hosted, desktop, available, oauth, autoReceive, real: [...live.accounts], sample: [...sample.accounts] }),
  };
})();
