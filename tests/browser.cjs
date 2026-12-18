// Isolated smoke check. All mail traffic is simulated.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

// Runs inside the page before its scripts: the message bridge of the desktop app with no service behind it.
// preset.session overrides the session; preset.platform selects the macOS (webkit) or Windows (WebView2) transport.
function bridge(preset) {
  const platform = preset.platform || 'macos';
  const state = window.__bridge = {
    calls: [],
    serial: 0,
    session: Object.assign({ accounts: [], oauth: { outlook: true, gmail: false }, storageWarning: '', autoReceive: true }, preset.session),
  };
  const mail = (account) => ({ id: 'm-' + account.id, accountId: account.id, fromName: '模拟桌面桥', fromEmail: 'sender@example.org',
    to: account.email, date: new Date().toISOString(), subject: '桥接邮件', body: '这封邮件由模拟桌面桥生成。',
    folder: 'inbox', unread: true, starred: false });
  const find = (accountId) => {
    const account = state.session.accounts.find(a => a.id === accountId);
    if (!account) throw new Error('该账号已断开或已重新连接。');
    return account;
  };
  const connect = (data, email) => {
    const old = state.session.accounts.find(a => a.id === data.reconnectId);
    if (data.reconnectId && (!old || old.email !== email || old.provider !== data.provider)) {
      throw new Error('请使用原来的邮箱地址重新授权。');
    }
    if (!old && state.session.accounts.some(a => a.email === email)) throw new Error('这个邮箱已连接。');
    const account = { id: old ? old.id : 'a' + (++state.serial), provider: data.provider, email,
      remembered: old ? old.remembered : data.remember, lastSync: old ? old.lastSync : '' };
    state.session.accounts = state.session.accounts.filter(a => a.id !== account.id).concat(account);
    return { account };
  };
  const methods = {
    session: () => {
      if (preset.session?.failStartup) throw new Error('模拟会话失败');
      return state.session;
    },
    reloadConfiguration: () => {
      state.session.oauth.gmail = !state.session.oauth.gmail;
      return { oauth: { ...state.session.oauth } };
    },
    autoReceive: ({ enabled }) => { state.session.autoReceive = enabled; return {}; },
    connect: data => connect(data, data.email),
    oauth: data => connect(data, 'me@' + data.provider + '.example'),
    cached: ({ accountId }) => { const account = find(accountId); return { messages: [mail(account)], lastSync: account.lastSync }; },
    openMailLink: () => ({}),
    inbox: ({ accountId, more }) => {
      const account = find(accountId);
      if (state.session.pages) {
        if (more && state.session.failOnce) {
          state.session.failOnce = false;
          throw new Error('模拟翻页断网');
        }
        return state.session.pages[more ? 1 : 0];
      }
      account.lastSync = new Date().toISOString();
      return { messages: [mail(account)], lastSync: account.lastSync };
    },
    disconnect: ({ accountId }) => { find(accountId); state.session.accounts = state.session.accounts.filter(a => a.id !== accountId); return {}; },
    patch: () => ({}),
    badge: () => ({}),
    send: () => ({ message: {} }),
  };
  const listeners = [];
  const receive = (id, result, error) => {
    if (platform === 'android') return channel.onmessage({ data: JSON.stringify([id, result, error || null]) });
    if (platform !== 'windows') return window.foldmailReceive(id, result, error);
    const event = { data: JSON.stringify([id, result, error || null]) };
    for (const handler of listeners) handler(event);
  };
  const channel = { postMessage(packet) {
    const { id, method, data } = JSON.parse(packet);
    state.calls.push({ method, data });
    Promise.resolve().then(() => {
      if (!methods[method]) throw new Error('未模拟的桥接方法：' + method);
      return methods[method](data);
    }).then(result => receive(id, result), error => receive(id, null, error.message));
  } };
  if (platform === 'android') {
    window.foldmailAndroid = channel;
  } else if (platform === 'windows') {
    window.chrome = { webview: { postMessage: channel.postMessage, addEventListener(type, handler) {
      if (type === 'message') listeners.push(handler);
    } } };
  } else {
    window.webkit = { messageHandlers: { foldmail: channel } };
  }
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.FOLDMAIL_TEST_BROWSER || undefined,
    args: ['--use-mock-keychain', '--disable-background-networking'],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 860 } });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(pathToFileURL(path.resolve('public/index.html')).href);
    const rows = page.locator('#rows .row-main');
    assert.ok(await rows.count() >= 8);
    assert.equal(await page.locator('#accounts li').count(), 3);
    assert.ok(await page.locator('#mail').isVisible());
    const art = await page.locator('.mail-art img').boundingBox();
    assert.ok(Math.abs(art.width / art.height - 2.35) < 0.04);
    await page.locator('#search').fill('产品评审');
    assert.equal(await rows.count(), 1);
    await rows.first().click();
    await page.locator('#tReply').click();
    assert.equal(await page.locator('#cFrom').inputValue(), 'd2');
    assert.equal(await page.locator('#cTo').inputValue(), 'yining@studio.example');
    await page.locator('#cBody').fill('收到。周二见！');
    await page.locator('#cSend').click();
    await page.locator('#compose').waitFor({ state: 'hidden' });
    await page.locator('#search').fill('');
    await page.locator('[data-view="sent"]').click();
    assert.match(await page.locator('#mail').innerText(), /收到。周二见！/);
    await page.locator('[data-view="inbox"]').click();
    const count = await rows.count();
    await page.locator('#tArchive').click();
    assert.equal(await rows.count(), count - 1);
    await page.locator('#undoBtn').click();
    assert.equal(await rows.count(), count);
    await page.locator('#addBtn').click();
    await page.locator('.fm-choice').filter({ hasText: 'iCloud' }).click();
    await page.getByRole('button', { name: '用示例账号体验' }).click();
    assert.equal(await page.locator('#accounts li').count(), 4);
    await page.setViewportSize({ width: 375, height: 740 });
    await rows.first().click();
    await page.locator('#backBtn').click();
    assert.ok(await rows.first().isVisible());
    assert.deepEqual(errors, []);
    await page.close();

    // A phone uses an origin-restricted WebMessage channel, including the system Back action.
    {
      const phone = await browser.newPage({ viewport: { width: 360, height: 740 }, isMobile: true, hasTouch: true });
      phone.setDefaultTimeout(8000);
      const errors = [], outside = [];
      phone.on('pageerror', e => errors.push(e.message));
      await phone.route('**/*', route => {
        const url = new URL(route.request().url());
        if (url.origin !== 'https://appassets.androidplatform.net') {
          outside.push(url.href);
          return route.abort();
        }
        return route.fulfill({ path: path.join('public', url.pathname) });
      });
      await phone.addInitScript(bridge, { platform: 'android', session: {} });
      await phone.goto('https://appassets.androidplatform.net/index.html');
      const back = () => phone.evaluate(() => window.foldmailBack());
      const dialog = phone.locator('.fm-dialog');
      await phone.locator('#welcome').waitFor();
      assert.doesNotMatch(await phone.locator('#welcome').innerText(), /Mac|Windows|电脑/);
      await phone.locator('#tryDemo').click();
      await phone.locator('.row-main').first().waitFor();
      assert.equal(await back(), true);
      await phone.locator('#welcome').waitFor();
      assert.equal(await back(), false);
      await phone.locator('#welcome [data-provider="gmail"]').click();
      assert.match(await dialog.innerText(), /应用专用密码/);
      assert.doesNotMatch(await dialog.innerText(), /Google Cloud|localhost|配置文件|Mac|Windows/);
      assert.equal(await dialog.locator('input[type=password]').count(), 1);
      assert.equal(await back(), true);
      await phone.locator('#welcome [data-provider="outlook"]').click();
      assert.match(await dialog.innerText(), /Android Keystore/);
      await dialog.getByRole('button', { name: '使用 Microsoft 继续' }).click();
      await phone.locator('.row-main').first().click();
      assert.ok(await phone.locator('.mail-body').isVisible());
      assert.ok(await phone.locator('#mode').isHidden());
      assert.equal(await back(), true);
      assert.ok(await phone.locator('#rows').isVisible());
      await phone.locator('#menuBtn').click();
      assert.equal(await back(), true);
      await phone.locator('#composeBtn2').click();
      await phone.locator('#cTo').fill('test@example.org');
      await phone.locator('#cSubject').fill('未发送');
      await phone.locator('#cBody').fill('尚未发送的邮件');
      await phone.locator('#cSend').click();
      assert.ok(await phone.locator('#composeConfirm').isVisible());
      assert.equal(await back(), true);
      assert.equal(await back(), true);
      await phone.getByRole('button', {name: '继续编辑'}).click();
      assert.equal(await phone.locator('#cBody').inputValue(), '尚未发送的邮件');
      assert.equal(await back(), true);
      await phone.getByRole('button', {name: '放弃编辑'}).click();
      assert.equal(await back(), false);
      assert.ok(!await phone.evaluate(() => window.__bridge.calls.some(c => c.method === 'send')));
      assert.deepEqual(outside, []);
      assert.deepEqual(errors, []);
      await phone.close();
    }

    // Simulated desktop bridge: a fresh install shows the welcome page instead of a sample inbox.
    const openDesktop = async (preset) => {
      const app = await browser.newPage({ viewport: { width: 1366, height: 860 } });
      app.setDefaultTimeout(8000);
      const pageErrors = [];
      app.on('pageerror', error => pageErrors.push(error.message));
      await app.addInitScript(bridge, { session: preset });
      await app.goto(pathToFileURL(path.resolve('public/index.html')).href);
      const dialog = app.locator('.fm-dialog');
      return { page: app, dialog, pageErrors, calls: () => app.evaluate(() => window.__bridge.calls) };
    };
    {
      const { page: app, dialog, pageErrors, calls } = await openDesktop();
      await app.locator('#welcome').waitFor({ state: 'visible' });
      assert.equal(await app.locator('#welcome [data-provider]').count(), 5);
      assert.equal(await app.locator('#welcome [data-provider] img').count(), 5);
      assert.ok(await app.locator('#tryDemo').isVisible());
      assert.ok(!(await app.locator('#app').isVisible()));

      // A temporary connection: the save option is on by default and can be turned off.
      await app.locator('#welcome [data-provider="qq"]').click();
      const remember = app.locator('#fm-remember');
      assert.ok(await remember.isChecked());
      assert.match(await dialog.innerText(), /钥匙串/);
      await remember.uncheck();
      assert.match(await dialog.innerText(), /临时模式/);
      assert.equal(await dialog.getByRole('button', { name: '用示例账号体验' }).count(), 0);
      await dialog.locator('input[type="email"]').fill('first@example.org');
      await dialog.locator('input[type="password"]').fill('code-one');
      await dialog.getByRole('button', { name: '连接邮箱', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      await app.locator('#app').waitFor({ state: 'visible' });
      await app.locator('#rows .row-main').first().waitFor({ state: 'visible' });
      let sent = (await calls()).filter(c => c.method === 'connect').pop().data;
      assert.equal(sent.provider, 'qq');
      assert.equal(sent.email, 'first@example.org');
      assert.equal(sent.password, 'code-one');
      assert.equal(sent.remember, false);
      assert.ok(!sent.reconnectId);

      // Manage: sync time, auto-receive switch, reconnect of the same mailbox.
      const id = await app.evaluate(() => window.__bridge.session.accounts[0].id);
      await app.locator('#manageBtn').click();
      assert.match(await dialog.innerText(), /first@example\.org/);
      assert.match(await dialog.innerText(), /最近同步/);
      await app.locator('#fm-auto').uncheck();
      assert.equal(await app.evaluate(() => window.Foldmail.settings().autoReceive), false);
      await app.locator('#fm-auto').check();
      assert.equal(await app.evaluate(() => window.Foldmail.settings().autoReceive), true);
      await dialog.getByRole('button', { name: '重新授权', exact: true }).click();
      assert.equal(await dialog.locator('input[type="email"]').inputValue(), 'first@example.org');
      await dialog.locator('input[type="password"]').fill('code-two');
      await dialog.getByRole('button', { name: '重新授权', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      sent = (await calls()).filter(c => c.method === 'connect').pop().data;
      assert.equal(sent.reconnectId, id);
      assert.equal(sent.remember, false);
      assert.equal(sent.email, 'first@example.org');
      assert.equal(await app.locator('#accounts li').count(), 1);

      // Disconnect explains the local effect, and closing the window keeps the inbox readable.
      await app.locator('#manageBtn').click();
      await dialog.getByRole('button', { name: '断开', exact: true }).click();
      assert.match(await dialog.innerText(), /没有保存在本机上/);
      await dialog.getByRole('button', { name: '取消', exact: true }).click();
      await dialog.getByRole('button', { name: '关闭' }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.ok(await app.locator('#rows .row-main').first().isVisible());

      // A remembered connection keeps the default, and its removal clears the encrypted local copy.
      await app.locator('#addBtn').click();
      await dialog.locator('.fm-choice').filter({ hasText: 'iCloud' }).click();
      assert.ok(await app.locator('#fm-remember').isChecked());
      await dialog.locator('input[type="email"]').fill('second@icloud.com');
      await dialog.locator('input[type="password"]').fill('app-password');
      await dialog.getByRole('button', { name: '连接邮箱', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      sent = (await calls()).filter(c => c.method === 'connect').pop().data;
      assert.equal(sent.provider, 'icloud');
      assert.equal(sent.remember, true);
      await app.locator('#accounts li').nth(1).waitFor({ state: 'visible' });
      await app.locator('#manageBtn').click();
      await dialog.getByRole('button', { name: '断开', exact: true }).nth(1).click();
      assert.match(await dialog.innerText(), /加密保存的邮件/);
      await dialog.getByRole('button', { name: '断开连接', exact: true }).click();
      await app.waitForFunction(() => document.querySelectorAll('#accounts li').length === 1);
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Outlook needs no configuration on first use or reconnect.
    {
      const { page: app, dialog, pageErrors, calls } = await openDesktop();
      await app.locator('#welcome [data-provider="outlook"]').click();
      const developerOptions = /MICROSOFT_CLIENT|Entra|配置文件|重新读取配置|控制台/;
      assert.doesNotMatch(await dialog.innerText(), developerOptions);
      await app.locator('#fm-remember').uncheck();
      await dialog.getByRole('button', { name: '使用 Microsoft 继续' }).click();
      await dialog.waitFor({ state: 'hidden' });
      await app.locator('#rows .row-main').first().waitFor({ state: 'visible' });
      assert.deepEqual((await calls()).filter(c => c.method === 'oauth').map(c => c.data),
        [{ provider: 'outlook', remember: false }]);
      await app.locator('#manageBtn').click();
      await dialog.getByRole('button', { name: '重新授权', exact: true }).click();
      assert.doesNotMatch(await dialog.innerText(), developerOptions);
      assert.match(await dialog.innerText(), /临时连接/);
      await dialog.getByRole('button', { name: '使用 Microsoft 继续' }).click();
      await dialog.waitFor({ state: 'hidden' });
      const reconnect = (await calls()).filter(c => c.method === 'oauth').at(-1).data;
      assert.equal(reconnect.reconnectId, await app.evaluate(() => window.__bridge.session.accounts[0].id));
      assert.equal(reconnect.remember, false);
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Google still supports reloading a custom configuration without losing the save choice.
    {
      const { page: app, dialog, pageErrors, calls } = await openDesktop();
      await app.locator('#welcome [data-provider="gmail"]').click();
      assert.match(await dialog.innerText(), /GOOGLE_CLIENT_ID/);
      await dialog.getByRole('button', { name: '重新读取配置' }).click();
      await app.locator('#fm-remember').uncheck();
      await dialog.getByRole('button', { name: '重新读取配置' }).click();
      assert.equal(await app.locator('#fm-remember').count(), 0);
      await dialog.getByRole('button', { name: '重新读取配置' }).click();
      assert.equal(await app.locator('#fm-remember').isChecked(), false);
      await dialog.getByRole('button', { name: '使用 Google 继续' }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.equal((await calls()).find(c => c.method === 'oauth').data.remember, false);
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // A storage warning is shown, and the sample inbox is entered and left only on request.
    {
      const { page: app, dialog, pageErrors } = await openDesktop({ storageWarning: '无法读取保存的邮箱。请解锁钥匙串后重新打开 Foldmail。' });
      await app.locator('#welcome').waitFor({ state: 'visible' });
      assert.match(await app.locator('#welcome').innerText(), /无法读取保存的邮箱/);
      await app.locator('#tryDemo').click();
      await app.locator('#app').waitFor({ state: 'visible' });
      assert.ok(await app.locator('#rows .row-main').count() >= 8);
      assert.equal(await app.locator('#mode').innerText(), '示例模式');
      await app.locator('#exitDemo').click();
      await app.locator('#welcome').waitFor({ state: 'visible' });
      await app.locator('#tryDemo').click();
      await app.locator('#app').waitFor({ state: 'visible' });
      await app.locator('#manageBtn').click();
      await dialog.getByRole('button', { name: '返回欢迎页' }).click();
      await app.locator('#welcome').waitFor({ state: 'visible' });
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Simulated WebView2 bridge at the app's own origin: no server, provider or real mailbox is contacted.
    const openWindows = async (preset) => {
      const app = await browser.newPage({ viewport: { width: 1280, height: 800 } });
      app.setDefaultTimeout(8000);
      const pageErrors = [];
      const outside = [];
      app.on('pageerror', error => pageErrors.push(error.message));
      await app.route('**/*', route => {
        const url = new URL(route.request().url());
        if (url.origin !== 'https://foldmail.invalid') {
          outside.push(url.href);
          return route.abort();
        }
        return route.fulfill({ path: path.join('public', url.pathname === '/' ? 'index.html' : url.pathname) });
      });
      await app.addInitScript(bridge, { platform: 'windows', session: preset });
      await app.goto('https://foldmail.invalid/index.html');
      return { page: app, dialog: app.locator('.fm-dialog'), pageErrors, outside, calls: () => app.evaluate(() => window.__bridge.calls) };
    };
    const noMacCopy = async (locator) => {
      assert.doesNotMatch(await locator.innerText(), /Mac|钥匙串|Foldmail\.app/);
    };

    // Welcome page, Windows wording, connection, keyboard shortcuts and account settings.
    {
      const { page: app, dialog, pageErrors, outside, calls } = await openWindows();
      await app.locator('#welcome').waitFor({ state: 'visible' });
      assert.equal(await app.locator('#welcome [data-provider]').count(), 5);
      assert.equal(await app.locator('#welcome [data-provider] img').count(), 5);
      assert.ok(await app.locator('#tryDemo').isVisible());
      assert.ok(!(await app.locator('#app').isVisible()));
      assert.match(await app.locator('#welcome').innerText(), /这台电脑/);
      await noMacCopy(app.locator('#welcome'));
      assert.ok(await app.evaluate(() => document.documentElement.classList.contains('is-windows')));
      assert.match(await app.evaluate(() => getComputedStyle(document.body).fontFamily), /Microsoft YaHei UI/);

      // A temporary connection: the save option is on by default and names the current Windows user.
      await app.locator('#welcome [data-provider="qq"]').click();
      const remember = app.locator('#fm-remember');
      assert.ok(await remember.isChecked());
      assert.match(await dialog.innerText(), /Windows DPAPI/);
      assert.match(await dialog.innerText(), /当前 Windows 用户/);
      await noMacCopy(dialog);
      await remember.uncheck();
      assert.match(await dialog.innerText(), /临时模式/);
      assert.equal(await dialog.getByRole('button', { name: '用示例账号体验' }).count(), 0);
      await dialog.locator('input[type="email"]').fill('first@example.org');
      await dialog.locator('input[type="password"]').fill('code-one');
      await dialog.getByRole('button', { name: '连接邮箱', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      await app.locator('#app').waitFor({ state: 'visible' });
      await app.locator('#rows .row-main').first().waitFor({ state: 'visible' });
      await app.locator('#refreshBtn:not(.is-busy)').waitFor();
      let sent = (await calls()).filter(c => c.method === 'connect').pop().data;
      assert.equal(sent.provider, 'qq');
      assert.equal(sent.email, 'first@example.org');
      assert.equal(sent.password, 'code-one');
      assert.equal(sent.remember, false);
      assert.ok(!sent.reconnectId);

      // Ctrl+F, Ctrl+R, Ctrl+N and Ctrl+comma stand in for the native menu; Ctrl+R must not reload the page.
      const inboxCalls = () => app.evaluate(() => window.__bridge.calls.filter(c => c.method === 'inbox').length);
      await app.keyboard.press('Control+f');
      assert.equal(await app.evaluate(() => document.activeElement.id), 'search');
      await app.locator('#search').fill('桥接邮件');
      const before = await inboxCalls();
      await app.keyboard.press('Control+r');
      await app.waitForFunction(n => window.__bridge.calls.filter(c => c.method === 'inbox').length === n + 1, before);
      assert.equal(await app.locator('#search').inputValue(), '桥接邮件');
      await app.locator('#refreshBtn:not(.is-busy)').waitFor();

      await app.keyboard.press('Control+n');
      await app.locator('#compose').waitFor({ state: 'visible' });
      await app.locator('#cBody').fill('未发送的草稿');
      const during = await inboxCalls();
      await app.keyboard.press('Control+r');
      await app.keyboard.press('Control+f');
      await app.keyboard.press('Control+Comma');
      assert.equal(await inboxCalls(), during);
      assert.equal(await app.evaluate(() => document.activeElement.id), 'cBody');
      assert.equal(await app.locator('.fm-dialog[open]').count(), 0);
      await app.locator('#cCancel').click();
      await app.locator('#compose').waitFor({ state: 'hidden' });

      // A composing input method swallows the shortcuts even outside a dialog.
      for (const init of [{ key: 'r', ctrlKey: true, isComposing: true }, { key: 'r', ctrlKey: true, keyCode: 229 }]) {
        await app.evaluate(o => document.getElementById('search').dispatchEvent(
          new KeyboardEvent('keydown', Object.assign({ bubbles: true, cancelable: true }, o))), init);
      }
      assert.equal(await inboxCalls(), during);

      // Manage: sync time, auto-receive switch, and no shortcut leaks into the dialog.
      await app.keyboard.press('Control+Comma');
      await dialog.waitFor({ state: 'visible' });
      assert.match(await dialog.innerText(), /first@example\.org/);
      assert.match(await dialog.innerText(), /最近同步/);
      await noMacCopy(dialog);
      await app.locator('#fm-auto').uncheck();
      assert.equal(await app.evaluate(() => window.Foldmail.settings().autoReceive), false);
      await app.locator('#fm-auto').check();
      assert.equal(await app.evaluate(() => window.Foldmail.settings().autoReceive), true);
      await app.keyboard.press('Control+n');
      assert.ok(!(await app.locator('#compose').isVisible()));

      await dialog.getByRole('button', { name: '断开', exact: true }).click();
      assert.match(await dialog.innerText(), /没有保存在本机上/);
      await noMacCopy(dialog);
      await dialog.getByRole('button', { name: '取消', exact: true }).click();
      await dialog.getByRole('button', { name: '关闭' }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.ok(await app.locator('#rows .row-main').first().isVisible());

      // A remembered connection keeps the default, and its removal clears the encrypted local copy.
      await app.locator('#addBtn').click();
      await dialog.locator('.fm-choice').filter({ hasText: 'iCloud' }).click();
      assert.ok(await app.locator('#fm-remember').isChecked());
      assert.match(await dialog.innerText(), /Windows DPAPI/);
      await dialog.locator('input[type="email"]').fill('second@icloud.com');
      await dialog.locator('input[type="password"]').fill('app-password');
      await dialog.getByRole('button', { name: '连接邮箱', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      sent = (await calls()).filter(c => c.method === 'connect').pop().data;
      assert.equal(sent.remember, true);
      await app.locator('#accounts li').nth(1).waitFor({ state: 'visible' });
      await app.locator('#manageBtn').click();
      await dialog.getByRole('button', { name: '断开', exact: true }).nth(1).click();
      assert.match(await dialog.innerText(), /这台电脑上的授权信息、加密保存的邮件/);
      await noMacCopy(dialog);
      await dialog.getByRole('button', { name: '断开连接', exact: true }).click();
      await app.waitForFunction(() => document.querySelectorAll('#accounts li').length === 1);
      assert.deepEqual(outside, []);
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Sample mode at 150% scaling on a 1366×768 laptop: welcome page, side panel and dialogs stay usable.
    {
      const { page: app, dialog, pageErrors, outside } = await openWindows();
      await app.locator('#welcome').waitFor({ state: 'visible' });
      await app.setViewportSize({ width: 910, height: 512 });
      await app.locator('#welcome [data-provider]').last().scrollIntoViewIfNeeded();
      assert.ok(await app.locator('#welcome [data-provider]').last().isVisible());
      await app.locator('#tryDemo').click();
      await app.locator('#app').waitFor({ state: 'visible' });
      assert.ok(await app.locator('#rows .row-main').count() >= 8);
      assert.ok(await app.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
      await app.locator('#menuBtn').click();
      assert.equal(await app.locator('#mode').innerText(), '示例模式');
      await app.locator('#manageBtn').click();
      await dialog.waitFor({ state: 'visible' });
      assert.match(await dialog.innerText(), /示例邮件仅用于体验/);
      await dialog.getByRole('button', { name: '返回欢迎页' }).click();
      await app.locator('#welcome').waitFor({ state: 'visible' });
      await noMacCopy(app.locator('#welcome'));
      assert.deepEqual(outside, []);
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // A failed session explains itself without pointing at another platform.
    {
      const { page: app, dialog, pageErrors, outside } = await openWindows({ failStartup: true });
      await app.locator('#welcome').waitFor({ state: 'visible' });
      assert.equal(await app.locator('#welcomeWarn').innerText(), '模拟会话失败');
      await app.locator('#welcome [data-provider="qq"]').click();
      assert.match(await dialog.innerText(), /重新打开/);
      await noMacCopy(dialog);
      assert.doesNotMatch(await dialog.innerText(), /localhost/);
      await dialog.getByRole('button', { name: '关闭' }).click();
      assert.deepEqual(outside, []);
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Mixed rich and legacy mail. Do not contact a sender until the user confirms a link.
    {
      const account = { id: 'real', email: 'reader@example.org', provider: 'outlook' };
      const href = 'https://shop.example/view?t=' + 'a'.repeat(600);
      const mail = { id: 'rich', date: '2026-12-10T00:00:00Z', folder: 'inbox', fromName: '商店',
        fromEmail: 'shop@example.org', to: 'Reader <READER@example.org>', subject: '促销邮件', body: '好消息\n打开商店',
        bodyBlocks: [{ kind: 'heading', runs: [{ text: '好消息' }] },
          { kind: 'p', runs: [{ text: '打开商店', href }, { text: '不安全', href: 'javascript:alert(1)' }] }] };
      const legacy = { ...mail, id: 'legacy', date: '2026-12-09T00:00:00Z', subject: '旧缓存',
        bodyBlocks: null, to: 'reader@example.org, Other <other@example.org>', body: '[查看详情]<' + href + '>\n[查看详情]<' + href + '>\n\n' + href + '。验证码 9821' };
      const pages = [{ messages: [mail, legacy, ...Array.from({ length: 28 }, (_, i) =>
        ({ ...legacy, id: 'old-' + i, subject: '旧邮件 ' + i, body: 'hi' }))], hasMore: true },
        { messages: [{ ...legacy, id: 'earlier', subject: '更早邮件', date: '2024-01-01T00:00:00Z' }], hasMore: false }];
      const { page: app, calls, outside, pageErrors } = await openWindows({ accounts: [account], pages, failOnce: true });
      await app.locator('.mail-body h3').waitFor();
      assert.ok(await app.locator('#mode').isHidden());
      assert.doesNotMatch(await app.locator('#sideNote').innerText(), /30/);
      assert.equal(await app.locator('.meta-to .addr').count(), 1);
      assert.equal(await app.locator('.mail-body button').count(), 1);
      await app.locator('.mail-body button').click();
      assert.match(await app.locator('#linkDialog').innerText(), /shop\.example/);
      await app.locator('#linkDialog').getByText('取消').click();
      assert.ok(!(await calls()).some(c => c.method === 'openMailLink'));
      await app.locator('.mail-body button').click();
      await app.locator('#linkDialog').getByText('在浏览器中打开').click();
      assert.equal((await calls()).find(c => c.method === 'openMailLink').data.url, href);
      await app.locator('.row-main').filter({ hasText: '旧缓存' }).click();
      assert.equal(await app.locator('.mail-body button').count(), 2);
      assert.equal((await app.locator('.meta-to').innerText()).match(/reader@example.org/g).length, 1);
      assert.match(await app.locator('.meta-to').innerText(), /other@example.org/);
      assert.doesNotMatch(await app.locator('#mail').innerText(), /aaaaa/);
      assert.match(await app.locator('#mail').innerText(), /验证码 9821/);
      assert.doesNotMatch(await app.locator('#rows').innerText(), /aaaaa/);
      await app.locator('#tReply').click();
      assert.match(await app.locator('#cBody').inputValue(), /验证码 9821/);
      assert.doesNotMatch(await app.locator('#cBody').inputValue(), /aaaaa/);
      await app.locator('#cCancel').click();
      await app.locator('#rows').evaluate(el => { el.scrollTop = el.scrollHeight; });
      await app.locator('#bannerRetry').click();
      await app.locator('.row-main').filter({ hasText: '更早邮件' }).waitFor();
      assert.equal(await app.locator('.row-main').count(), 31);
      assert.equal((await calls()).filter(c => c.data.more).length, 2);
      assert.equal(await app.locator('#loadMore').count(), 0);
      assert.equal(await app.locator('.mail-subject').innerText(), '旧缓存');
      assert.deepEqual(pageErrors, []);
      assert.deepEqual(outside, []);
      await app.close();
    }

    // Intercept a real-mode session: no server, provider or real mailbox is contacted.
    const requests = [];
    const account = { id: 'demo-test', provider: 'qq', email: 'only@example.org', remembered: true, lastSync: '' };
    const payload = { id: '1', accountId: account.id, fromName: '演示账号', fromEmail: 'test@example.org',
      to: account.email, date: new Date().toISOString(), subject: '收件箱',
      body: '<img src=x onerror=alert(1)>', folder: 'inbox', unread: true, starred: false };
    const hosted = await browser.newPage({ viewport: { width: 1366, height: 860 } });
    hosted.setDefaultTimeout(8000);
    const hostedErrors = [];
    hosted.on('pageerror', error => hostedErrors.push(error.message));
    await hosted.route('http://localhost:8765/**', async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.pathname.startsWith('/api/')) {
        const replies = {
          '/api/session': { accounts: [account], oauth: {}, storageWarning: '', autoReceive: true },
          '/api/inbox': { messages: [payload] },
          '/api/send': {},
        };
        if (url.pathname === '/api/send') requests.push(request.postDataJSON());
        return route.fulfill({ json: replies[url.pathname] });
      }
      return route.fulfill({ path: path.join('public', url.pathname === '/' ? 'index.html' : url.pathname) });
    });
    await hosted.goto('http://localhost:8765/');
    const hostedRows = hosted.locator('#rows .row-main');
    await hostedRows.filter({ hasText: '演示账号' }).first().click();
    assert.equal(await hosted.locator('.mail-body img').count(), 0);
    assert.match(await hosted.locator('.mail-body').innerText(), /onerror/);
    await hosted.locator('#tReply').click();
    await hosted.locator('#cBody').fill('仅模拟发送');
    await hosted.locator('#cSend').click();
    assert.ok(await hosted.locator('#composeConfirm').isVisible());
    assert.equal(requests.length, 0);
    await hosted.locator('#cSend').click();
    await hosted.locator('#compose').waitFor({ state: 'hidden' });
    assert.equal(requests.length, 1);
    assert.equal(requests[0].to, payload.fromEmail);
    assert.deepEqual(hostedErrors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
