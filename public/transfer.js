(() => {
  "use strict";
  const box = window.Foldmail;
  const request = window.foldmailRequest;
  if (typeof request !== "function") return;
  const { node, button } = box.ui;
  const android = window.foldmailPlatform === "android";
  const directions = { send: "从这台设备发送", receive: "接收到这台设备" };
  const outcomes = { connected: "已连接", login: "需要登录", skipped: "已跳过", failed: "导入失败" };
  const networkHelp = "请让两台设备连接同一局域网。若无法连接，请检查访客网络隔离、防火墙和 VPN 设置。";

  function action(id, text, run, cls = "primary") {
    const el = button(text, run, cls);
    el.id = "transfer" + id;
    return el;
  }

  function icon(name) {
    const svg = window.lucide.createElement(window.lucide[name]);
    svg.setAttribute("aria-hidden", "true");
    return svg;
  }

  function note(text) {
    return node("p", "note", text);
  }

  function method(item) {
    if (item.method === "oauth") return item.provider === "gmail" ? "Google" : "Microsoft";
    if (item.provider === "icloud") return "App 专用密码";
    return item.provider === "gmail" ? "Google 应用专用密码" : "授权码";
  }

  function identity(item, caption) {
    const group = node("span", "identity");
    const logo = node("img", "icon");
    logo.alt = "";
    logo.src = "assets/" + item.provider + ".svg";
    const labels = node("span", "labels");
    const address = node("strong", "name", item.email);
    address.dir = "ltr";
    labels.append(address, node("span", "caption", caption));
    group.append(logo, labels);
    return group;
  }

  function checkbox(label) {
    const input = node("input", "check");
    input.type = "checkbox";
    input.setAttribute("aria-label", label);
    return input;
  }

  function open() {
    if (box.snapshot().demo || !box.settings().available || document.querySelector("dialog[open]")) return;
    const dialog = node("dialog", "dialog");
    dialog.id = "transferDialog";
    dialog.setAttribute("aria-labelledby", "transferTitle");
    const head = node("header", "head");
    const title = node("h2", "title");
    title.id = "transferTitle";
    title.tabIndex = -1;
    const back = action("Back", "‹", goBack, "round");
    back.setAttribute("aria-label", "返回");
    const close = action("Close", "×", dismiss, "round");
    close.setAttribute("aria-label", "关闭");
    head.append(back, title, close);
    const meta = node("div", "transfer-meta");
    const role = node("span", "transfer-role");
    const clock = node("span", "transfer-clock");
    clock.id = "transferRemaining";
    meta.append(role, clock);
    // fieldset 的匿名内容框在部分 WebView 中不会随 flex 高度缩小。让普通容器负责滚动。
    const panel = node("div", "transfer-body");
    const body = node("fieldset", "transfer-fields");
    panel.append(body);
    const error = node("p", "error");
    error.setAttribute("role", "alert");
    const progress = node("p", "transfer-progress");
    progress.setAttribute("role", "status");
    const actions = node("div", "transfer-actions");
    const foot = node("footer", "transfer-foot");
    foot.append(progress, error, actions);
    dialog.append(head, meta, panel, foot);

    let session, direction, phase, info, results, timer, capacityChanged;
    let revision = 0;
    let busy = "";
    let accepted = false;
    let offered = false;
    let primary;
    const active = key => dialog.open && key === revision;

    function page(next, heading) {
      phase = dialog.dataset.phase = next;
      dialog.dataset.direction = direction || "";
      title.textContent = heading;
      back.hidden = !["direction", "setup", "password"].includes(next);
      meta.hidden = !direction;
      role.textContent = directions[direction] || "";
      clock.textContent = "";
      body.replaceChildren();
      actions.replaceChildren();
      error.textContent = "";
      progress.textContent = "";
      capacityChanged = primary = null;
      dialog.scrollTop = panel.scrollTop = 0;
      title.focus({ preventScroll: true });
    }

    function controls(main, cancel = "取消迁移") {
      primary = main;
      if (main) actions.append(main);
      if (cancel) actions.append(action("Cancel", cancel, dismiss, "link"));
    }

    function lock(operation, message = "") {
      busy = operation;
      body.disabled = back.disabled = !!busy;
      if (primary) primary.disabled = !!busy;
      progress.textContent = message;
      error.textContent = "";
      if (busy === "oauth") {
        const cancel = action("CancelLogin", "取消登录", cancelLogin, "secondary");
        actions.append(cancel);
        cancel.focus();
      } else {
        dialog.querySelector("#transferCancelLogin")?.remove();
      }
    }

    function cancelLogin() {
      const cancel = dialog.querySelector("#transferCancelLogin");
      if (!cancel || cancel.disabled) return;
      cancel.disabled = true;
      request("transferCancelLogin", { session, attempt: results.attempt }).catch(e => {
        if (cancel.isConnected) {
          cancel.disabled = false;
          error.textContent = e.message;
        }
      });
    }

    // 每个窗口独立持有会话。关闭或提交操作会使较早的轮询失效。
    function release() {
      revision++;
      clearTimeout(timer);
      if (busy === "oauth") cancelLogin();
      const old = session;
      session = null;
      if (!old) return;
      const reconcile = (accepted && !results) || busy === "transferAccept" || busy === "transferLogin" || busy === "oauth";
      request("transferCancel", { session: old }).catch(() => {}).then(async () => {
        // 在两次轮询之间取消时，原生端可能已保存部分账号。
        if (reconcile) box.addTransferred((await request("session")).accounts);
      }).catch(() => box.toast("请重新打开 Foldmail，检查已导入的邮箱。"));
    }

    function onPageHide() {
      // Android can recreate the WebView while the system handles sign-in.
      if (!android || !results) finish();
    }

    function finish() {
      release();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", onPageHide);
      dialog.close();
      dialog.remove();
    }

    function dismiss() {
      if (busy === "oauth") return cancelLogin();
      if (phase === "password" && !busy) return showResults(results);
      if (phase === "exit") return showResults(results);
      const count = results?.items.filter(item => ["login", "failed"].includes(item.status)).length;
      if (count && !busy) {
        page("exit", "结束迁移？");
        body.append(note("还有 " + count + " 个邮箱尚未连接。退出后需要手动添加这些邮箱。已连接的邮箱会保留。"));
        controls(action("Continue", "继续处理", () => showResults(results)), null);
        actions.append(action("Exit", "结束迁移", finish, "dangerlink"));
      } else finish();
    }

    function goBack() {
      if (phase === "setup") return chooseDirection();
      if (phase === "password") return showResults(results);
      finish();
      box.openSettings();
      document.getElementById("transferBtn")?.focus();
    }

    function onVisibility() {
      if (document.hidden && !results && (session || busy === "start")) {
        fail("迁移已中断。请保持迁移窗口可见，重新扫码。");
      }
    }

    function fail(message) {
      release();
      lock("");
      page("error", "迁移未完成");
      error.textContent = message || "请重新扫码。";
      body.append(note(networkHelp));
      controls(action("Retry", "重新开始", load), "关闭迁移");
    }

    async function load() {
      direction = results = null;
      accepted = offered = false;
      page("loading", "迁移邮箱");
      lock("info", "正在检查本机网络…");
      const key = ++revision;
      try {
        const data = await request("transferInfo");
        if (!active(key)) return;
        info = data;
        lock("");
        if (data.resume?.phase === "results") {
          session = data.resume.session;
          direction = data.resume.direction;
          return present(data.resume);
        }
        chooseDirection();
      } catch (e) {
        if (active(key)) fail(e.message);
      }
    }

    function chooseDirection() {
      direction = null;
      page("direction", "迁移邮箱");
      body.append(note("在同一局域网内，将选中的邮箱添加到另一台设备。原设备上的邮箱会保留。"));
      for (const [value, caption] of [
        ["send", info.canSend ? "选择这台设备上已连接的邮箱" : "这台设备还没有已连接的邮箱"],
        ["receive", "预览另一台设备发来的邮箱，选择后导入"],
      ]) {
        const choice = action(value === "send" ? "Send" : "Receive", "", () => setup(value), "choice");
        choice.disabled = value === "send" && !info.canSend;
        choice.setAttribute("aria-label", directions[value]);
        const labels = node("span", "labels");
        labels.append(node("strong", "name", directions[value]), node("span", "caption", caption));
        choice.append(icon(value === "send" ? "ArrowUpFromLine" : "ArrowDownToLine"), labels, icon("ChevronRight"));
        body.append(choice);
      }
      body.append(note("仅迁移邮箱和双方同意传输的授权码。邮件、草稿、标记和设置留在原设备。两台设备以后各自管理邮箱。"));
    }

    function setup(value) {
      direction = value;
      page("setup", "连接另一台设备");
      const other = directions[value === "send" ? "receive" : "send"];
      if (android) {
        body.append(note("请在同一局域网的电脑上打开 Foldmail，进入「设置 → 迁移邮箱」，选择「" + other + "」并生成二维码。"),
          action("Scan", "扫描二维码", () => start("camera")),
          action("Image", "选择二维码图片", () => start("image"), "secondary"),
          note("仅在扫码时使用相机。也可以选择保存在本机的二维码图片。"));
        return;
      }
      body.append(note("在另一台设备的 Foldmail 中选择「" + other + "」。两台设备只需生成一个二维码。"));
      if (info.interfaces.length) {
        const field = node("label", "field", "本机局域网地址");
        const select = node("select", "input");
        select.id = "transferAddress";
        for (const address of info.interfaces) select.append(new Option(address, address));
        field.append(select);
        body.append(field, action("Generate", "生成二维码", () => start("host", select.value)));
      } else {
        body.append(node("p", "warn", "没有找到可用的局域网地址。" + networkHelp),
          action("Refresh", "重新检查网络", load, "secondary"));
      }
      const input = node("input");
      input.id = "transferFile";
      input.type = "file";
      input.accept = "image/png,image/jpeg";
      input.setAttribute("aria-label", "二维码图片");
      input.hidden = true;
      input.addEventListener("change", () => {
        const file = input.files[0];
        input.value = "";
        if (file) start("file", file);
      });
      body.append(node("p", "transfer-separator", "另一台电脑已有二维码"),
        action("Image", "打开二维码图片", () => input.click(), "secondary"), input,
        note("选择 PNG 或 JPEG 图片。Foldmail 只在本机识别二维码。"));
    }

    async function start(source, value) {
      if (busy || phase !== "setup") return;
      const key = ++revision;
      lock(source === "host" ? "start" : "scan", source === "host" ? "正在生成邀请…" : "等待识别二维码…");
      try {
        const data = { direction };
        if (source === "host") data.address = value;
        else {
          const invitation = source === "file" ? await box.transferQR.read(value)
            : (await request("transferScan", { source })).invitation;
          if (!active(key)) return;
          // 先提示方向错误。地址、网段和证书仍由原生服务逐一校验。
          if (typeof invitation !== "string" || invitation.length > 180 || !invitation.startsWith("FOLDMAIL1:")) {
            throw new Error("这不是 Foldmail 迁移邀请，请重新扫码或选择二维码图片。");
          }
          if (invitation.split(":")[3] === direction) {
            throw new Error("两台设备选择的方向相同。请让一台设备发送，另一台设备接收。");
          }
          data.invitation = invitation;
          if (source === "file" && info.interfaces.length > 1) {
            data.localAddress = dialog.querySelector("#transferAddress").value;
          }
          lock("start", "正在连接另一台设备…");
        }
        const state = await request("transferStart", data);
        if (!active(key)) {
          if (state.session) request("transferCancel", { session: state.session }).catch(() => {});
          return;
        }
        session = state.session;
        lock("");
        present(state);
      } catch (e) {
        if (!active(key)) return;
        lock("");
        if (session) fail(e.message);
        else error.textContent = e.message;
      }
    }

    // 只在提交时锁定控件。轮询不会清除勾选、焦点或滚动位置。
    async function update(method, data = {}, message = "") {
      if (busy || !session) return;
      const polling = method === "transferStatus";
      const key = ++revision;
      clearTimeout(timer);
      if (!polling) lock(method === "transferLogin" && !("password" in data) ? "oauth" : method, message);
      try {
        if (method === "transferLogin") data.attempt = results.attempt;
        const state = await request(method, { session, ...data });
        if (!active(key)) return;
        if (!polling) lock("");
        if (method === "transferOffer") offered = true;
        if (method === "transferAccept") accepted = true;
        present(state, polling);
      } catch (e) {
        if (!active(key)) return;
        if (polling) return fail(e.message);
        if (method === "transferLogin") {
          try {
            const state = await request("transferStatus", { session });
            if (!active(key)) return;
            if (state.phase === "error") return fail(state.message);
          } catch (_) {
            if (active(key)) fail(e.message);
            return;
          }
        }
        lock("");
        error.textContent = e.message;
        poll();
      }
    }

    function poll() {
      if (session && !["results", "password", "exit", "sent", "error"].includes(phase)) {
        timer = setTimeout(() => update("transferStatus"), 500);
      }
    }

    function present(state, polling = false) {
      if (!session || session !== state.session || direction !== state.direction) return fail("迁移会话已变更，请重新扫码。");
      if (state.phase === "error") return fail(state.message);
      if (state.phase === "importing" || state.phase === "results") {
        box.addTransferred((state.items || []).filter(item => item.status === "connected" && item.account).map(item => item.account));
      }
      if (!polling || phase !== state.phase) {
        switch (state.phase) {
          case "inviting": {
            page("inviting", "等待另一台设备");
            const qr = node("canvas", "transfer-qr");
            qr.id = "transferQR";
            qr.setAttribute("role", "img");
            qr.setAttribute("aria-label", "一次性迁移二维码");
            const slot = node("div", "transfer-frame", "正在生成二维码…");
            body.append(slot, note("用 Android 版 Foldmail 扫码。若使用另一台电脑，请截取二维码，在那台电脑上打开二维码图片。请勿向他人分享。"));
            box.transferQR.draw(qr, state.invitation).then(() => {
              if (slot.isConnected) slot.replaceChildren(qr);
            }).catch(() => {
              if (slot.isConnected) fail("无法生成二维码，请重新开始。");
            });
            controls(null);
            break;
          }
          case "verify": {
            if (!/^[0-9]{6}$/.test(state.code)) return fail("无法核对设备，请重新扫码。");
            page("verify", "核对两台设备上的数字");
            const code = node("strong", "transfer-code", state.code);
            code.id = "transferCode";
            code.setAttribute("aria-label", "核对码 " + state.code.split("").join(" "));
            body.append(code, note("请在两台设备上分别确认。数字不一致时，请立即取消迁移。双方确认前不会交换邮箱信息。"));
            controls(action("Confirm", "核对码一致", () => update("transferConfirm", {}, "正在确认…")));
            break;
          }
          case "connecting":
          case "waiting":
          case "importing": {
            const importing = state.phase === "importing";
            const connecting = state.phase === "connecting";
            const heading = importing ? "正在导入邮箱" : connecting ? "正在连接设备"
              : offered ? "等待对方选择邮箱" : accepted ? "正在接收邮箱" : "等待另一台设备确认";
            page(state.phase, heading);
            const wait = node("div", "transfer-wait");
            wait.append(icon("LoaderCircle"), note(importing ? "已断开设备连接。正在这台设备上验证邮箱。"
              : "请保持两台设备的迁移页面打开。"));
            body.append(wait);
            controls(null);
            break;
          }
          case "choose":
          case "preview":
            chooseItems(state);
            break;
          case "results":
            showResults(state);
            break;
          case "sent":
            page("sent", "对方已收到邮箱信息");
            body.append(note("请在接收设备上查看导入结果。原设备上的邮箱和邮件均已保留。"));
            controls(action("Done", "完成", finish), null);
            break;
          default: return fail("无法识别迁移状态，请重新扫码。");
        }
      }
      if (capacityChanged) capacityChanged(state.capacity);
      if (Number.isFinite(state.remaining)) {
        const seconds = Math.max(0, Math.ceil(state.remaining));
        clock.textContent = (phase === "inviting" ? "二维码有效期 " : "剩余 ") + Math.floor(seconds / 60) + ":" +
          String(seconds % 60).padStart(2, "0");
      }
      poll();
    }

    function chooseItems(state) {
      const receive = state.phase === "preview";
      page(state.phase, receive ? "选择要导入的邮箱" : "选择要发送的邮箱");
      const list = node("div", "transfer-list");
      const choices = [];
      const count = node("p", "transfer-count");
      count.setAttribute("role", "status");
      const remember = checkbox("在这台设备上记住账号和邮件");
      remember.id = "transferRemember";
      const selected = () => choices.filter(c => c.input.checked).map(c => ({ id: c.id, credential: !!c.secret?.checked }));
      const submit = action(receive ? "Accept" : "Offer", receive ? "导入" : "发送邮箱清单", () => {
        const items = selected();
        if (!items.length || items.length > limit) return;
        if (receive) update("transferAccept", { items, remember: remember.checked }, "正在请求所选邮箱…");
        else update("transferOffer", { items }, "正在发送清单…");
      });
      let limit = 12;
      function refresh() {
        const total = selected().length;
        submit.disabled = !total || total > limit;
        count.classList.toggle("over-limit", total > limit);
        count.textContent = "已选 " + total + " 个邮箱" + (receive ? " · 本机还可添加 " + limit + " 个" : "") +
          (total > limit ? "，请减少选择。" : "");
      }
      if (receive) capacityChanged = value => {
        if (Number.isInteger(value) && limit !== value) { limit = value; refresh(); }
      };
      for (const item of state.items) {
        const row = node("div", "transfer-item");
        const skipped = item.status === "skipped";
        const main = node("label", "transfer-main");
        const input = checkbox("选择 " + item.email);
        input.dataset.select = "";
        input.disabled = skipped;
        const credential = item.method === "password" && item.credential && !skipped;
        const caption = skipped ? "本机已连接，将跳过" : item.method === "oauth" ? "使用 " + method(item) + " 重新登录"
          : method(item) + (credential ? " · 可选迁移" : " · 需在接收设备上填写");
        main.append(input, identity(item, caption));
        row.append(main);
        let secret;
        if (credential) {
          const label = receive ? "接收授权码并验证" : "同时迁移授权码";
          secret = checkbox(label + " · " + item.email);
          secret.dataset.credential = "";
          secret.disabled = true;
          const option = node("label", "transfer-secret");
          option.append(secret, label);
          row.append(option);
        }
        input.addEventListener("change", () => {
          row.classList.toggle("selected", input.checked);
          if (secret) {
            secret.disabled = !input.checked;
            if (!input.checked) secret.checked = false;
          }
          refresh();
        });
        list.append(row);
        if (!skipped) choices.push({ id: item.id, input, secret });
      }
      body.append(note(receive ? "只导入勾选的邮箱。未接收授权码的邮箱需要在本机登录。"
        : "先发送所选邮箱的地址和登录方式。仅在双方都勾选时传输对应的授权码。"));
      if (choices.some(c => c.secret)) body.append(node("p", "warn", "获得授权码的设备可以收发该邮箱的邮件。请只授权给你信任的设备。"));
      body.append(list);
      if (receive) {
        const label = node("label", "auto");
        label.append(remember, "在这台设备上记住账号和邮件");
        const hint = note("");
        const describe = () => {
          hint.textContent = remember.checked ? "账号凭据和邮件将加密保存在本机。" : "退出 Foldmail 后，未记住的账号需要重新连接。";
        };
        remember.addEventListener("change", describe);
        describe();
        const wrap = node("div", "remember");
        wrap.append(label, hint);
        body.append(wrap);
      }
      if (!choices.length) body.append(note("这些邮箱已全部连接，无需导入。"));
      controls(submit);
      actions.prepend(count);
      refresh();
    }

    function showResults(state) {
      results = state;
      page("results", "导入结果");
      error.textContent = state.message || "";
      const list = node("div", "transfer-list");
      let pending = 0;
      for (const item of state.items) {
        const row = node("div", "transfer-item");
        row.dataset.status = item.status;
        const main = node("div", "transfer-main");
        main.append(identity(item, method(item)), node("span", "transfer-outcome", outcomes[item.status]));
        row.append(main);
        if (item.message) row.append(note(item.message));
        if (item.status === "login" || item.status === "failed") {
          pending++;
          const oauth = item.method === "oauth";
          const label = oauth ? "使用 " + method(item) + " 继续" : item.status === "failed" ? "重试" : "填写" + method(item);
          const login = button(label, () => {
            if (oauth) update("transferLogin", { id: item.id }, "请在授权窗口中选择 " + item.email);
            else password(item);
          }, "secondary");
          login.setAttribute("aria-label", label + " · " + item.email);
          row.append(login);
        }
        list.append(row);
      }
      body.append(note(pending ? "还有 " + pending + " 个邮箱需要处理。请使用清单中的邮箱登录。" : "已连接的邮箱会自动收信。"), list);
      controls(action("Done", "完成", dismiss), null);
    }

    function password(item) {
      page("password", "连接邮箱");
      const form = node("form", "form");
      const label = node("label", "field", method(item));
      const input = node("input", "input");
      input.type = "password";
      input.id = "transferPassword";
      input.maxLength = 512;
      input.required = true;
      input.autocomplete = "new-password";
      input.placeholder = "请勿填写邮箱登录密码";
      label.append(input);
      const submit = node("button", "primary", "连接邮箱");
      submit.type = "submit";
      submit.id = "transferLogin";
      form.addEventListener("submit", e => {
        e.preventDefault();
        if (busy || !input.value) return;
        const password = input.value;
        input.value = "";
        update("transferLogin", { id: item.id, password }, "正在验证邮箱…");
      });
      form.append(identity(item, "只连接此邮箱"), label, submit);
      body.append(form);
      input.focus();
    }

    dialog.addEventListener("cancel", event => {
      event.preventDefault();
      if (phase === "setup" && !busy) goBack();
      else dismiss();
    });
    dialog.addEventListener("close", () => { if (dialog.isConnected) finish(); });
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", onPageHide);
    document.body.append(dialog);
    dialog.showModal();
    load();
  }

  box.openTransfer = open;
})();
