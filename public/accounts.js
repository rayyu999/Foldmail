(() => {
  "use strict";
  const box = window.Foldmail;
  const android = window.foldmailPlatform === "android";
  const win = window.foldmailPlatform === "windows";
  const device = android ? "这台设备" : win ? "这台电脑" : "这台 Mac";
  const vault = android
    ? "账号凭据和邮件会加密保存在这台设备上，密钥由 Android Keystore 保管。"
    : win
    ? "账号凭据和邮件会用 Windows DPAPI 加密保存在这台电脑上，只有当前 Windows 用户可以解密。"
    : "账号凭据和邮件会用 AES-256-GCM 加密保存在这台 Mac 上，密钥由系统钥匙串保管。";
  const providers = new Map([
    ["gmail", { title: "Gmail", type: "Google", url: "https://console.cloud.google.com/apis/credentials",
      guide: "在 Google Cloud 中启用 Gmail API，设置测试用户，然后创建 Web 应用 OAuth 客户端。" }],
    ["outlook", { title: "Outlook", type: "Microsoft" }],
    ["qq", { title: "QQ 邮箱", placeholder: "name@qq.com", url: "https://mail.qq.com/",
      guide: "在 QQ 邮箱网页版打开「设置 → 账号与安全」。开启 IMAP/SMTP 服务，完成安全验证后生成授权码。" }],
    ["163", { title: "网易 163 邮箱", placeholder: "name@163.com", url: "https://mail.163.com/",
      guide: "在网易邮箱网页版打开「设置 → POP3/SMTP/IMAP」。开启 IMAP/SMTP 服务，按提示生成客户端授权码。" }],
    ["icloud", { title: "iCloud 邮箱", placeholder: "name@icloud.com", url: "https://account.apple.com/",
      guide: "在 Apple 账户的「登录和安全」中打开「App 专用密码」，为 Foldmail 生成一个新密码。此功能需要开启双重认证。" }],
  ]);
  const callback = "http://localhost:8765/oauth/callback";
  let modal;
  let waiting = false;

  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = "fm-" + cls;
    if (text) el.textContent = text;
    return el;
  }

  function button(label, action, cls = "link") {
    const el = node("button", cls, label);
    el.type = "button";
    el.addEventListener("click", action);
    return el;
  }

  function logo(id) {
    const img = node("img", "icon");
    img.src = "assets/" + id + ".svg";
    img.alt = "";
    return img;
  }

  function link(label, url) {
    const a = node("a", "link", label + " ↗");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }

  function screen(title, back) {
    if (!modal) {
      modal = node("dialog", "dialog");
      modal.setAttribute("aria-labelledby", "fm-title");
      modal.addEventListener("cancel", event => { if (waiting) event.preventDefault(); });
      modal.addEventListener("close", () => modal.replaceChildren());
      modal.addEventListener("click", event => {
        if (event.target !== modal || waiting) return;
        const rect = modal.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right ||
            event.clientY < rect.top || event.clientY > rect.bottom) modal.close();
      });
      document.body.append(modal);
    }
    const head = node("header", "head");
    const h = node("h2", "title", title);
    h.id = "fm-title";
    const close = button("×", () => modal.close(), "round");
    close.setAttribute("aria-label", "关闭");
    if (back) {
      const prev = button("‹", back, "round");
      prev.setAttribute("aria-label", "返回");
      head.append(prev);
    }
    head.append(h, close);
    const body = node("div", "panel");
    modal.replaceChildren(head, body);
    if (!modal.open) modal.showModal();
    modal.scrollTop = 0;
    h.tabIndex = -1;
    h.focus({ preventScroll: true });
    return body;
  }

  function note(message) {
    return node("p", "note", message);
  }

  function row(id, title, subtitle) {
    const group = node("div", "identity");
    const text = node("div", "labels");
    text.append(node("strong", "name", title), node("span", "caption", subtitle));
    group.append(logo(id), text);
    return group;
  }

  function subtitle(id, provider) {
    if (id === "gmail") return android ? "使用系统 Google 账号登录" : "Google 登录或应用专用密码";
    if (provider.type) return "使用 " + provider.type + " 登录";
    return id === "icloud" ? "使用 App 专用密码" : "使用邮箱授权码";
  }

  function add() {
    const body = screen("添加邮箱");
    const settings = box.settings();
    body.append(note("选择邮箱服务商，多个账号可以一起收信。"));
    const list = node("div", "choices");
    for (const [id, provider] of providers) {
      const choice = button("", () => setup(id), "choice");
      choice.append(row(id, provider.title, subtitle(id, provider)), node("span", "chevron", "›"));
      list.append(choice);
    }
    body.append(list, note(settings.desktop
      ? "不保存的账号只在本次运行期间保留，退出 Foldmail 后需要重新连接。"
      : "连接信息仅保留在本机内存中。停止本机服务后，需要重新连接。"));
  }

  // 欢迎页直接列出五家服务商；示例收件箱只在用户选择后进入。
  function welcome() {
    const host = document.getElementById("welcomeProviders");
    host.replaceChildren(...[...providers].map(([id, provider]) => {
      const choice = button("", () => setup(id), "provider");
      choice.dataset.provider = id;
      const text = node("span", "labels");
      text.append(node("strong", "name", provider.title), node("span", "caption", subtitle(id, provider)));
      choice.append(logo(id), text, node("span", "chevron", "›"));
      return choice;
    }));
    document.getElementById("tryDemo").addEventListener("click", () => box.showDemo(true));
    if (android) document.getElementById("welcomeLead").textContent =
      "选择邮箱服务商。多个账号的邮件会显示在同一个收件箱，邮件只保存在这台设备上。";
    else if (win) document.getElementById("welcomeLead").textContent =
      "选择一个邮箱服务商。Foldmail 会把所有账号的邮件汇总到一个收件箱，邮件只保存在这台电脑上。";
  }

  function rememberBox(locked, checked) {
    const wrap = node("div", "remember");
    if (locked) {
      wrap.append(note(checked
        ? "这个账号已保存在" + device + "上，重新授权会沿用原来的保存设置。"
        : "这个账号是临时连接，重新授权后仍只在本次运行期间保留。"));
      return wrap;
    }
    const check = node("input", "check");
    check.type = "checkbox";
    check.id = "fm-remember";
    check.checked = checked;
    const label = node("label", "auto");
    label.htmlFor = "fm-remember";
    label.append(check, "在" + device + "上记住账号和邮件");
    const hint = node("p", "note");
    const describe = on => {
      hint.textContent = on
        ? vault
        : "临时模式：这个账号不会保存在本机上，退出 Foldmail 后需要重新连接。";
    };
    check.addEventListener("change", () => describe(check.checked));
    describe(checked);
    wrap.append(label, hint);
    return wrap;
  }

  // Guide for a self-provided Web client; the built-in client needs none of it.
  function clientHelp(provider, settings) {
    const help = node("ol", "steps");
    help.append(node("li", "", provider.guide), node("li", "", "将以下地址登记为重定向地址。"),
      node("code", "code", callback),
      node("li", "", settings.desktop
        ? "打开配置文件，填写下列项目。保存后点击“重新读取配置”。"
        : "将 .env.example 复制为 .env。填写下列配置，然后重启 Foldmail。"),
      node("code", "code", "GOOGLE_CLIENT_ID\nGOOGLE_CLIENT_SECRET"));
    return [help, link("打开 " + provider.type + " 控制台", provider.url)];
  }

  function setup(id, appPassword = false, reconnect = null, rememberChoice = true) {
    const provider = appPassword ? {
      title: "Gmail", placeholder: "name@gmail.com", url: "https://myaccount.google.com/apppasswords",
      guide: android ? "开启 Google 账号的两步验证，为 Foldmail 创建一个 16 位应用专用密码。部分组织账号无法使用此功能。"
        : "开启 Google 账号的两步验证。打开应用专用密码页面，为 Foldmail 创建一个 16 位密码。若账号策略不允许此操作，请改用 Google 登录。",
    } : providers.get(id);
    const settings = box.settings();
    const googleLogin = id === "gmail" && !appPassword;
    // Android authorizes through the system account; a desktop without the built-in client falls back to the setup guide.
    const configured = id !== "gmail" || android || settings.oauth.gmail;
    // 浏览器入口始终是临时连接；重新授权沿用原来的保存选项。
    const saved = () => settings.desktop ? rememberBox(!!reconnect,
      reconnect ? !!reconnect.remembered : rememberChoice) : null;
    const body = screen((reconnect ? "重新授权 " : "添加 ") + provider.title,
      reconnect ? manage : appPassword ? () => setup(id, false, null, shouldSave()) : add);
    const shouldSave = () => settings.desktop && (reconnect ? !!reconnect.remembered
      : (body.querySelector("#fm-remember")?.checked ?? rememberChoice));
    const error = node("p", "error");
    error.setAttribute("role", "alert");
    const demo = button("用示例账号体验", () => {
      box.addSample(id);
      modal.close();
      box.toast("已添加示例账号，没有连接真实邮箱。");
    }, "secondary");
    if (!settings.available) {
      body.append(row(id, provider.title, "当前为示例模式"), note(win || android
        ? "现在无法连接真实邮箱。请关闭 Foldmail 后重新打开再试。"
        : "要连接真实邮箱，请在“应用程序”中打开 Foldmail.app。也可以使用已启动的本机服务。"));
      if (!win && !android) body.append(link("打开已启动的本机服务", "http://localhost:8765/"));
    } else if (googleLogin && !configured) {
      body.append(row(id, "配置官方 OAuth 登录", "仅需设置一次"), ...clientHelp(provider, settings));
    } else if (provider.type) {
      const action = button("使用 " + provider.type + " 继续", () => {
        submit(action, error, async () => {
          if (settings.desktop) {
            cancel.hidden = false;
            cancel.disabled = false;
          }
          try {
            await box.authorize(id, shouldSave(), reconnect?.id);
            if (settings.desktop) {
              modal.close();
              box.toast(reconnect ? "已重新授权，正在同步。" : "已连接邮箱，正在收信。");
            }
          } finally {
            cancel.hidden = true;
          }
        }, android && googleLogin ? "等待 Google 授权…" : settings.desktop ? "等待浏览器授权…" : "正在跳转…");
      }, "primary");
      const cancel = button("取消登录", () => {
        cancel.disabled = true;
        window.foldmailRequest("cancelLogin").catch(e => { error.textContent = e.message; });
      }, "secondary");
      cancel.hidden = true;
      body.append(row(id, provider.title, "官方授权登录"),
        note("Foldmail 需要读取、整理和发送邮件的权限。授权后会先显示最新邮件，向下滚动可加载更早的邮件。"),
        note(android && googleLogin ? (reconnect ? "将在系统中确认这个 Google 账号的授权。"
          : "请在系统中选择 Google 账号。授权后会自动回到收件箱。")
          : android ? "将在系统浏览器中登录。授权成功后，请切回 Foldmail 查看收件箱。"
          : settings.desktop ? "将在默认浏览器中登录。完成后，应用会自动回到收件箱。"
          : "登录跳转会重新加载页面。请先保存需要保留的本地内容。"));
      if (reconnect) body.append(note((android && googleLogin ? "本次只会更新原账号的授权（" : "请在浏览器中登录同一个邮箱（") +
        reconnect.email + "）。已保存的邮件和本机标记会保留。"));
      const choice = saved();
      if (choice) body.append(choice);
      body.append(action, cancel);
    } else {
      const form = node("form", "form");
      const secret = appPassword ? "Google 应用专用密码" : id === "icloud" ? "App 专用密码" : "授权码";
      const email = field(form, "邮箱地址", "email", provider.placeholder);
      const password = field(form, secret, "password", "请勿填写邮箱登录密码");
      if (reconnect) {
        email.value = reconnect.email;
        email.readOnly = true;
      }
      const details = node("details", "guide");
      details.append(node("summary", "", "如何获取" + secret + "？"), note(provider.guide),
        link("前往" + provider.title, provider.url));
      const action = node("button", "primary", reconnect ? "重新授权" : "连接邮箱");
      action.type = "submit";
      form.append(details, note("仅用于连接所选服务商。向下滚动收件箱可加载更早的邮件。"));
      if (reconnect) form.append(note("请填写同一个邮箱的" + secret + "。已保存的邮件和本机标记会保留。"));
      const choice = saved();
      if (choice) form.append(choice);
      form.append(action);
      form.addEventListener("submit", event => {
        event.preventDefault();
        if (waiting) return;
        const value = password.value;
        password.value = "";
        submit(action, error, async () => {
          await box.connect(id, email.value.trim(), value, shouldSave(), reconnect?.id);
          modal.close();
          box.toast(reconnect ? "已重新授权，正在同步。" : "已连接邮箱，正在收信。");
        }, "正在验证…");
      });
      body.append(form);
      if (!reconnect) email.focus();
    }
    if (googleLogin && settings.available) {
      if (android) body.append(note("这台设备没有 Google Play 服务时，可以改用应用专用密码。"));
      const alternate = button("使用 Google 应用专用密码", () => setup(id, true, reconnect, shouldSave()),
        configured ? "secondary" : "primary");
      if (configured) body.append(alternate);
      else body.prepend(alternate, note("已开启两步验证且支持应用专用密码的账号可直接连接。也可以配置下方的 Google 登录。"));
    }
    if (googleLogin && settings.available && settings.desktop && !android) {
      const controls = node("div", "config-actions");
      const reload = button("重新读取配置", () => {
        submit(reload, error, async () => {
          const remember = shouldSave();
          const oauth = await box.reloadConfiguration();
          if (!oauth[id] && !settings.oauth[id]) {
            error.textContent = "尚未找到所需配置。请检查文件是否已保存。";
            return;
          }
          setup(id, false, reconnect, remember);
          box.toast(oauth[id] ? "已读取登录配置。" : "已清除该服务商的登录配置。");
        }, "正在读取…");
      });
      controls.append(button("打开配置文件", () => {
        window.foldmailRequest("editConfiguration").catch(e => { error.textContent = e.message; });
      }), reload);
      if (!configured) {
        body.append(controls);
      } else {
        // 普通用户无需看到开发者配置；自配 Web 客户端的入口折叠在这里。
        const advanced = node("details", "advanced");
        advanced.append(node("summary", "", "高级"),
          note("Foldmail 默认使用内置客户端登录。如需改用自己的 Google Web 客户端，可在此配置。"),
          ...clientHelp(provider, settings), controls);
        body.append(advanced);
      }
    }
    body.append(error);
    if (!settings.hosted) body.append(demo);
  }

  function field(form, label, type, hint) {
    const field = node("label", "field", label);
    const input = node("input", "input");
    input.type = type;
    input.placeholder = hint;
    input.autocomplete = type === "password" ? "new-password" : "email";
    input.spellcheck = false;
    input.required = true;
    input.maxLength = type === "password" ? 512 : 254;
    field.append(input);
    form.append(field);
    return input;
  }

  async function submit(action, error, run, pending) {
    if (waiting) return;
    waiting = true;
    const label = action.textContent;
    action.textContent = pending;
    error.textContent = "";
    const controls = modal.querySelectorAll("button,input");
    controls.forEach(el => { el.disabled = true; });
    try {
      await run();
    } catch (e) {
      error.textContent = e.message;
    } finally {
      waiting = false;
      action.textContent = label;
      controls.forEach(el => { el.disabled = false; });
    }
  }

  function when(iso) {
    const d = iso ? new Date(iso) : null;
    if (!d || Number.isNaN(d.getTime())) return "尚未同步";
    const pad = n => String(n).padStart(2, "0");
    return "最近同步 " + (d.getMonth() + 1) + "月" + d.getDate() + "日 " + pad(d.getHours()) + ":" + pad(d.getMinutes());
  }

  function manage() {
    const body = screen("管理邮箱");
    const settings = box.settings();
    const { demo, accounts, errors, messages, storageWarning } = box.snapshot();
    const error = node("p", "error");
    error.setAttribute("role", "alert");
    if (demo) {
      body.append(note("示例邮件仅用于体验。发送和整理操作都在本页完成。"));
    } else {
      body.append(note("向下滚动收件箱可加载更早的邮件。已读、星标、归档和已发送列表只保存在本机，不回写服务商。"));
      const check = node("input", "check");
      check.type = "checkbox";
      check.id = "fm-auto";
      check.checked = settings.autoReceive !== false;
      check.addEventListener("change", () => {
        try { box.setAutoReceive(check.checked); } catch (e) { error.textContent = e.message; }
      });
      const label = node("label", "auto");
      label.htmlFor = "fm-auto";
      label.append(check, android ? "使用应用时，每 5 分钟自动收信" : "窗口可见时，每 5 分钟自动收信");
      body.append(label);
    }
    if (storageWarning) body.append(node("p", "warn", storageWarning));
    if (settings.real.length) {
      body.append(button(demo ? "切换到真实邮箱" : "切换到示例邮箱", () => {
        box.showDemo(!demo);
        modal.close();
      }, "secondary"));
    } else if (demo && settings.desktop) {
      body.append(button("返回欢迎页", () => {
        box.showDemo(false);
        modal.close();
      }, "secondary"));
    }
    body.append(node("h3", "group", demo ? "示例邮箱" : "已连接的邮箱"));
    for (const account of accounts) {
      const name = providers.get(account.provider).title;
      const wrap = node("div", "account");
      const entry = node("div", "entry");
      const mode = account.remembered ? "已加密保存" : "临时连接";
      entry.append(row(account.provider, account.email, demo ? name : mode + " · " + when(account.lastSync)));
      if (!demo && settings.desktop) entry.append(button("重新授权", () => setup(account.provider, false, account), "link"));
      entry.append(button(demo ? "移除" : "断开", () => confirmRemoval(account, demo), "dangerlink"));
      wrap.append(entry);
      if (!demo && errors[account.id]) {
        const line = node("p", "error");
        line.setAttribute("role", "alert");
        const retry = button("重试", () => { submit(retry, error, async () => {
          await box.retry(account.id);
          manage();
        }, "正在同步…"); }, "link");
        line.append("同步失败：" + errors[account.id] +
          (messages.some(m => m.accountId === account.id) ? " 仍可阅读上次同步的邮件。" : " 还没有可阅读的缓存。"), retry);
        wrap.append(line);
      }
      body.append(wrap);
    }
    if (!accounts.length) body.append(note("还没有邮箱。添加一个账号开始收信。"));
    body.append(button("添加邮箱", add, "primary"), error);
  }

  function confirmRemoval(account, demo) {
    const body = screen(demo ? "移除示例邮箱？" : "断开邮箱？", manage);
    const error = node("p", "error");
    error.setAttribute("role", "alert");
    const action = button(demo ? "移除示例邮箱" : "断开连接", () => {
      submit(action, error, async () => {
        await box.disconnect(account.id);
        manage();
      }, "正在处理…");
    }, "danger");
    let effect;
    if (demo) {
      effect = "此操作会清除此账号在本页的示例邮件。刷新页面可以恢复默认示例。";
    } else if (account.remembered) {
      effect = "Foldmail 会清除这个账号在" + device + "上的授权信息、加密保存的邮件和本机标记。服务商中的邮件不受影响。如需撤销授权，请前往服务商的安全设置。";
    } else {
      effect = "这个账号没有保存在本机上。Foldmail 会清除本次运行中的授权信息和本页邮件。服务商中的邮件不受影响。如需撤销授权，请前往服务商的安全设置。";
    }
    body.append(row(account.provider, account.email, providers.get(account.provider).title), note(effect),
      error, action, button("取消", manage, "secondary"));
  }

  Object.assign(box, { add, manage, ui: { node, button } });
  welcome();
})();
