(() => {
  "use strict";
  const windows = location.href === "https://foldmail.invalid/index.html" && window.chrome?.webview;
  const channel = windows || (location.protocol === "file:" && window.webkit?.messageHandlers?.foldmail);
  if (!channel || window !== window.top) return;
  window.foldmailPlatform = windows ? "windows" : "macos";
  let counter = 0;
  const pending = new Map();

  window.foldmailReceive = (key, result, error) => {
    const pair = pending.get(key);
    if (!pair) return;
    pending.delete(key);
    if (error) pair.reject(new Error(error));
    else pair.resolve(result);
  };

  if (windows) {
    channel.addEventListener("message", event => {
      if (typeof event.data !== "string") return;
      let reply;
      try { reply = JSON.parse(event.data); } catch { return; }
      if (Array.isArray(reply) && reply.length === 3) window.foldmailReceive(...reply);
    });
  }

  window.foldmailRequest = (method, data = {}) => new Promise((resolve, reject) => {
    const id = ++counter;
    const packet = JSON.stringify({ id, method, data });
    if (packet.length > 512 * 1024) return reject(new Error("请求内容过大，请缩短邮件。"));
    pending.set(id, { resolve, reject });
    try {
      channel.postMessage(packet);
    } catch (error) {
      pending.delete(id);
      reject(error);
    }
  });

  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link) return;
    event.preventDefault();
    window.foldmailRequest("external", { url: link.href }).catch(e => window.Foldmail.toast(e.message));
  }, true);
})();
