const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");

const a = { id: "alpha", provider: "gmail", email: "me@example.com" };
const b = { id: "beta", provider: "qq", email: "me@qq.com" };
const mail = { id: "shared", fromEmail: "test@example.com", fromName: "Test", date: "2026-02-01T08:00:00Z",
  body: "hi", subject: "test", unread: true, starred: false, folder: "inbox" };

function client(accounts, api) {
  const calls = [];
  const ctx = { location: { origin: "http://localhost:8765", search: "" }, URLSearchParams, Date, console, setTimeout, clearTimeout };
  ctx.window = ctx;
  ctx.fetch = async (path, opts) => {
    const data = JSON.parse(opts.body || "{}");
    calls.push({ path, data });
    const result = path === "/api/session" ? { accounts, oauth: {} } : await api(path, data);
    return { ok: true, json: async () => result };
  };
  vm.createContext(ctx);
  for (const file of ["sample", "store"]) {
    vm.runInContext(readFileSync("public/" + file + ".js", "utf8"), ctx);
  }
  return { box: ctx.Foldmail, calls };
}

test("demo send stays in sample data", async () => {
  const { box, calls } = client([], () => assert.fail("unexpected API call"));
  await box.init();
  const accountId = box.snapshot().accounts[1].id;
  await box.send({ accountId, to: "friend@example.com", subject: "test", body: "hello" });
  assert.equal(calls.length, 1);
  assert.ok(box.snapshot().messages.some(m => m.folder === "sent" && m.accountId === accountId && m.body === "hello"));
});

test("flags are scoped per account, a partial failure preserves the last inbox", async () => {
  let failing = false;
  const { box } = client([a, b], (_, { accountId }) => {
    if (failing && accountId === a.id) throw Error("unavailable");
    return { messages: [{ ...mail, accountId }] };
  });
  await box.init();
  box.patch(b.id, mail.id, { folder: "archive", unread: false });
  failing = true;
  await box.refresh();
  const state = box.snapshot();
  assert.ok(state.errors[a.id]);
  assert.equal(state.messages.length, 2);
  assert.equal(state.messages.find(m => m.accountId === a.id).unread, true);
  assert.equal(state.messages.find(m => m.accountId === b.id).folder, "archive");
});

test("disconnect invalidates pending mail and blocks stale send", async () => {
  let release;
  const { box } = client([a], path => {
    if (path === "/api/inbox") return new Promise(resolve => { release = resolve; });
    assert.equal(path, "/api/disconnect");
    return {};
  });
  const ready = box.init();
  await new Promise(resolve => setImmediate(resolve));
  await box.disconnect(a.id);
  release({ messages: [{ ...mail, accountId: a.id }] });
  await ready;
  assert.ok(box.snapshot().demo);
  assert.ok(!box.snapshot().messages.some(m => m.accountId === a.id));
  await assert.rejects(box.send({ accountId: a.id, to: "b@example.org", subject: "Hi", body: "body" }));
});

function desktopClient(request, events = {}) {
  const ctx = { location: { origin: "file://", search: "" }, URLSearchParams, Date, console, setTimeout, clearTimeout };
  ctx.window = ctx;
  ctx.addEventListener = (event, callback) => { events[event] = callback; };
  ctx.foldmailRequest = (method, payload) => request(method, payload);
  vm.createContext(ctx);
  for (const file of ["sample", "store"]) vm.runInContext(readFileSync("public/" + file + ".js", "utf8"), ctx);
  return ctx.Foldmail;
}

test("fresh desktop shows onboarding, demo is explicit and reversible", async () => {
  const box = desktopClient(async method => {
    assert.equal(method, "session");
    return { accounts: [], oauth: {}, autoReceive: false };
  });
  assert.equal(box.snapshot().demo, false);
  await box.init();
  assert.ok(box.snapshot().welcome);
  assert.equal(box.settings().autoReceive, false);
  box.showDemo(true);
  assert.equal(box.snapshot().accounts.length, 3);
  box.showDemo(false);
  assert.ok(box.snapshot().welcome);
});

test("cached desktop inbox appears before refresh and survives an outage", async () => {
  const seen = [];
  const box = desktopClient(async (method, data) => {
    seen.push(method);
    if (method === "session") return { accounts: [a], oauth: {} };
    if (method === "cached") return { messages: [mail] };
    if (method === "inbox") {
      assert.equal(box.snapshot().messages.length, 1);
      throw Error("offline");
    }
    if (method === "patch") {
      assert.equal(data.id, mail.id);
      assert.equal(data.fields.starred, true);
      return {};
    }
    assert.fail(method);
  });
  await box.init();
  assert.equal(box.snapshot().errors[a.id], "offline");
  assert.equal(box.snapshot().messages[0].subject, "test");
  box.patch(a.id, mail.id, { starred: true });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(seen, ["session", "cached", "inbox", "patch"]);
});

test("desktop sends use the persisted record and reconnect replaces the old identity", async () => {
  const calls = [];
  const sent = { ...mail, id: "s1", accountId: a.id, folder: "sent" };
  const box = desktopClient(async (method, data) => {
    calls.push(method);
    if (method === "session") return { accounts: [a], oauth: {} };
    if (method === "oauth") {
      assert.equal(data.reconnectId, a.id);
      assert.equal(data.remember, true);
      return { account: { ...a, remembered: true } };
    }
    if (method === "send") return { message: sent };
    return { messages: [] };
  });
  await box.init();
  await box.authorize("gmail", true, a.id);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(box.snapshot().accounts.length, 1);
  await box.send({ accountId: a.id, to: "you@example.org", subject: "Hi", body: "Hello" });
  assert.equal(box.snapshot().messages[0].id, "s1");
  assert.equal(calls.filter(x => x === "send").length, 1);
});

test("history is account-scoped, guarded while loading and merged by id", async () => {
  let release;
  const { box, calls } = client([a, b], (_, { more }) => {
    if (more) return new Promise(resolve => { release = resolve; });
    return { messages: [mail], hasMore: true };
  });
  await box.init();
  box.patch(a.id, mail.id, { starred: true });
  const pending = box.loadMore(a.id);
  await box.loadMore(a.id);
  assert.equal(calls.filter(c => c.data.more).length, 1);
  assert.equal(calls.at(-1).data.accountId, a.id);
  release({ messages: [mail, { ...mail, id: "older" }], hasMore: false });
  await pending;
  await box.loadMore(a.id);
  const { messages } = box.snapshot();
  assert.equal(calls.filter(c => c.data.more).length, 1);
  assert.equal(messages.length, 3);
  assert.equal(messages.find(m => m.accountId === a.id && m.id === mail.id).starred, true);
  box.showDemo(true);
  await box.loadMore();
  assert.equal(calls.filter(c => c.data.more).length, 1);
});

test("retry of interrupted Gmail history continues the same page without losing cached mail", async () => {
  const pages = [];
  const box = desktopClient(async (method, data) => {
    if (method === "session") return { accounts: [a], oauth: {}, autoReceive: false };
    if (method === "cached") return { messages: [mail], hasMore: true };
    assert.equal(method, "inbox");
    pages.push(!!data.more);
    if (pages.length === 1) return { messages: [{ ...mail, id: "older" }], partial: true,
      incomplete: true, hasMore: true, warning: "Gmail 邮件详情读取中断，请重试。" };
    return { messages: [{ ...mail, id: "older" }, { ...mail, id: "last" }], partial: true, hasMore: false };
  });
  await box.init();
  await box.loadMore(a.id);
  assert.equal(box.snapshot().messages.length, 2);
  assert.match(box.snapshot().errors[a.id], /重试/);
  await box.retry(a.id);
  assert.deepEqual(pages, [true, true]);
  assert.equal(box.snapshot().messages.length, 3);
  assert.equal(box.snapshot().errors[a.id], undefined);
});

function categoryClient() {
  const ctx = { console };
  ctx.window = ctx;
  vm.createContext(ctx);
  for (const file of ["sample", "categories"]) {
    vm.runInContext(readFileSync("public/" + file + ".js", "utf8"), ctx);
  }
  return ctx;
}

test("automatic categories classify sample mail and leave personal mail unlabelled", () => {
  const ctx = categoryClient();
  const categories = ctx.FoldmailCategories;
  assert.deepEqual(Array.from(categories.list, c => c.id), ["notice", "news", "bill", "social", "promo"]);
  const kind = m => categories.classify(m)?.id || null;
  const find = text => ctx.FoldmailSample.messages.find(m => m.subject.includes(text));
  assert.equal(kind(find("沿着海岸线")), "news");
  assert.equal(kind(find("旧车站")), "news");
  assert.equal(kind(find("Weekly activity")), "news");
  assert.equal(kind(find("本周更新摘要")), "news");
  assert.equal(kind(find("提到了你")), "social");
  for (const subject of ["产品评审", "周六骑行", "独立书店", "元旦聚餐", "照片已经洗好", "访谈纪要", "书展门票"]) {
    assert.equal(kind(find(subject)), null, subject);
  }
  assert.equal(kind(ctx.FoldmailSample.messages.find(m => m.folder === "sent")), null);
});

test("automatic categories cover notifications, bills, promotions and English mail", () => {
  const categories = categoryClient().FoldmailCategories;
  const kind = fields => categories.classify({ id: "x", folder: "inbox", fromName: "", fromEmail: "",
    subject: "", body: "", ...fields })?.id || null;
  assert.equal(kind({ subject: "【示例】验证码 482913", body: "10 分钟内有效" }), "notice");
  assert.equal(kind({ subject: "New sign-in from Mac", fromEmail: "security@example.org" }), "notice");
  assert.equal(kind({ subject: "会议邀请：周二产品评审", fromName: "日历" }), "notice");
  assert.equal(kind({ subject: "您的订单已发货", fromName: "商店" }), "bill");
  assert.equal(kind({ subject: "Your invoice INV-2031 is ready", fromEmail: "billing@example.org" }), "bill");
  assert.equal(kind({ subject: "限时优惠：全场满 200 减 30", fromName: "商店" }), "promo");
  assert.equal(kind({ subject: "Flash sale: 50% off this weekend", fromEmail: "deals@example.org" }), "promo");
  assert.equal(kind({ subject: "林语评论了你的照片", fromEmail: "updates@example.org" }), "social");
  assert.equal(kind({ subject: "Alex mentioned you in a comment", fromEmail: "notify@example.org" }), "social");
  assert.equal(kind({ subject: "Product Weekly Digest", body: "Top stories this week" }), "news");
  assert.equal(kind({ subject: "普通问候", body: "最近怎么样？" }), null);
  assert.equal(kind({ subject: "您的订单已发货", folder: "sent" }), null);
  assert.equal(kind({ subject: "限时优惠：全场满 200 减 30", folder: "spam" }), null);
});

test("native background completion merges local cache without another network request or losing local flags", async () => {
  const events = {};
  let reads = 0;
  const box = desktopClient(async (method, data) => {
    if (method === "session") return { accounts: [{...a}], autoReceive: false };
    if (method === "cached") {
      assert.equal(data.accountId, a.id);
      reads++;
      return { messages: reads === 1 ? [mail] : [mail, {...mail, id: "new"}], lastSync: "2026-12-24T09:30:00Z" };
    }
    if (method === "patch") return {};
    assert.fail(method);
  }, events);
  await box.init();
  box.patch(a.id, mail.id, { starred: true });
  await events.foldmailInboxChanged();
  assert.equal(reads, 2);
  assert.equal(box.snapshot().messages.length, 2);
  assert.equal(box.snapshot().messages.find(m => m.id === mail.id).starred, true);
  assert.equal(box.snapshot().accounts[0].lastSync, "2026-12-24T09:30:00Z");
});

test("a delayed cache refresh cannot replace a newer foreground sync", async () => {
  const events = {};
  let release, first = true;
  const box = desktopClient(async method => {
    if (method === "session") return { accounts: [{...a}], autoReceive: false };
    if (method === "cached" && first) { first = false; return { messages: [mail] }; }
    if (method === "cached") return new Promise(resolve => { release = resolve; });
    if (method === "inbox") return { messages: [{...mail, id: "newer"}] };
    assert.fail(method);
  }, events);
  await box.init();
  const stale = events.foldmailInboxChanged();
  await new Promise(resolve => setImmediate(resolve));
  await box.refresh();
  release({ messages: [mail] });
  await stale;
  assert.equal(box.snapshot().messages[0].id, "newer");
});

test("a cache invalidation during a foreground request is consumed after the response", async () => {
  const events = {};
  let release, reads = 0;
  const box = desktopClient(async method => {
    if (method === "session") return { accounts: [{...a}], autoReceive: false };
    if (method === "cached") return { messages: [{...mail, id: ++reads === 1 ? "old" : "latest"}] };
    if (method === "inbox") return new Promise(resolve => { release = resolve; });
    assert.fail(method);
  }, events);
  await box.init();
  const foreground = box.refresh();
  await events.foldmailInboxChanged();
  await events.foldmailInboxChanged();
  release({ messages: [mail] });
  await foreground;
  assert.equal(reads, 2);
  assert.equal(box.snapshot().messages[0].id, "latest");
});

test("per-account sent and spam folders load on demand, paginate, isolate errors, and survive inbox refresh", async () => {
  const calls = [];
  let failSpamOnce = true;
  const box = desktopClient(async (method, data) => {
    calls.push({ method, data });
    if (method === "session") return { accounts: [{ ...a }], autoReceive: false };
    if (method === "cached") return { messages: [mail], lastSync: "2026-12-28T08:00:00Z", folderHasMore: { inbox: false, sent: false, spam: false } };
    if (method === "inbox" && data.folder === "spam") {
      if (failSpamOnce) {
        failSpamOnce = false;
        throw new Error("垃圾邮件拉取失败");
      }
      if (data.more) {
        return { folder: "spam", messages: [{ ...mail, id: "remote-spam:2", folder: "spam", subject: "旧垃圾" }], hasMore: false, partial: true };
      }
      return { folder: "spam", messages: [{ ...mail, id: "remote-spam:1", folder: "spam", subject: "新垃圾" }], hasMore: true, partial: false };
    }
    if (method === "inbox" && data.folder === "sent") {
      return { folder: "sent", messages: [{ ...mail, id: "remote-sent:1", folder: "sent", subject: "服务端已发" }], hasMore: false, partial: false };
    }
    if (method === "inbox") {
      return { messages: [{ ...mail, id: "m2", subject: "新收件" }], hasMore: false, partial: false };
    }
    if (method === "patch") return {};
    assert.fail(method);
  });
  await box.init();
  await box.ensureFolder(a.id, "spam");
  assert.equal(box.snapshot().errors[a.id], undefined);
  assert.match(box.snapshot().folderErrors[a.id + "\nspam"], /垃圾邮件拉取失败/);
  await box.retry(a.id, "spam");
  assert.equal(box.snapshot().folderErrors[a.id + "\nspam"], undefined);
  assert.deepEqual(Array.from(box.snapshot().moreFolders.spam), [a.id]);
  // Already synced this session -> ensureFolder does not re-fetch.
  const countBefore = calls.length;
  await box.ensureFolder(a.id, "spam");
  assert.equal(calls.length, countBefore);
  // Load second page of spam and first page of sent.
  await box.loadMore(a.id, "spam");
  await box.ensureFolder(a.id, "sent");
  assert.deepEqual(Array.from(box.snapshot().moreFolders.spam), []);
  // Full inbox refresh must not wipe loaded spam or remote sent messages.
  await box.refresh(a.id);
  const ids = Array.from(box.snapshot().messages, m => m.id).sort();
  assert.deepEqual(ids, ["m2", "remote-sent:1", "remote-spam:1", "remote-spam:2"]);
  // Local archive patch is ignored for spam.
  box.patch(a.id, "remote-spam:1", { folder: "archive" });
  assert.equal(box.snapshot().messages.find(m => m.id === "remote-spam:1").folder, "spam");
});

test("moveMessage updates live cache, refreshes target on IMAP move, and rejects invalid transitions", async () => {
  const calls = [];
  let inboxSyncs = 0;
  const spam1 = { ...mail, id: "remote-spam:s1", folder: "spam", subject: "误判邮件" };
  const spam2 = { ...mail, id: "remote-spam:s2", folder: "spam", subject: "IMAP 误判" };
  const box = desktopClient(async (method, data) => {
    calls.push({ method, data });
    if (method === "session") return { accounts: [{ ...a }], autoReceive: false };
    if (method === "cached") return { messages: [mail, spam1, spam2], folderHasMore: { inbox: false, sent: false, spam: false } };
    if (method === "moveMessage" && data.id === "remote-spam:s1") {
      return {
        removed: "remote-spam:s1",
        action: "not_spam",
        sourceFolder: "spam",
        targetFolder: "inbox",
        message: { ...spam1, id: "m-moved", folder: "inbox" },
        refreshTarget: false,
      };
    }
    if (method === "moveMessage" && data.id === "remote-spam:s2") {
      return {
        removed: "remote-spam:s2",
        action: "not_spam",
        sourceFolder: "spam",
        targetFolder: "inbox",
        message: null,
        refreshTarget: true,
      };
    }
    if (method === "moveMessage" && data.action === "trash") {
      return { removed: data.id, action: "trash", sourceFolder: "inbox", targetFolder: null, message: null, refreshTarget: false };
    }
    if (method === "inbox") {
      inboxSyncs += 1;
      return { messages: [mail, { ...spam1, id: "m-moved", folder: "inbox" }, { ...spam2, id: "imap-in-2", folder: "inbox" }], hasMore: false, partial: false };
    }
    assert.fail(method);
  });
  await box.init();
  await assert.rejects(() => box.moveMessage(a.id, mail.id, "not_spam"), /垃圾邮件/);
  await box.moveMessage(a.id, "remote-spam:s1", "not_spam");
  assert.equal(box.snapshot().messages.find(m => m.id === "remote-spam:s1"), undefined);
  assert.equal(box.snapshot().messages.find(m => m.id === "m-moved").folder, "inbox");
  await box.moveMessage(a.id, "remote-spam:s2", "not_spam");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(inboxSyncs, 1);
  assert.equal(box.snapshot().messages.find(m => m.id === "imap-in-2").folder, "inbox");
  await box.moveMessage(a.id, mail.id, "trash");
  assert.equal(box.snapshot().messages.find(m => m.id === mail.id), undefined);
});
