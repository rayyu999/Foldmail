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
    // The native session offers Google sign-in without configuration; preset.session overrides it.
    session: Object.assign({ accounts: [], oauth: { outlook: true, gmail: true }, storageWarning: '', autoReceive: true }, preset.session),
    receiving: { background: false, interval: 15, notifications: false },
    denyNotifications: false,
    // Simulated update service; `gate` holds every reply until the test releases it. As in the app, only one update request runs at a time.
    updates: Object.assign({
      version: '0.3.4-beta.2', channel: 'stable', prerelease: true,
      check: { status: 'available', version: '0.3.5', prerelease: false, filename: 'Foldmail-0.3.5.dmg', size: 48234496 },
      download: { status: 'saved', filename: 'Foldmail-0.3.5.dmg', location: '下载目录' },
      // `pending` is the verified package the native side still holds; `install` is what installUpdate answers.
      pending: '', install: { status: 'opened' }, installError: '',
      gate: null,
      busy: false,
    }, preset.updates),
    // Simulated Android rich mail: the page only learns image numbers, and the setting lives on the native side.
    rich: Object.assign({ autoImages: true, view: 'v1', mails: {}, images: {}, error: '', saveError: '' }, preset.rich),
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
    reloadConfiguration: () => ({ oauth: { ...state.session.oauth } }),
    autoReceive: ({ enabled }) => { state.session.autoReceive = enabled; return {}; },
    receiveSettings: () => ({ ...state.receiving }),
    setReceiveSettings: ({ background, interval, notifications }) => {
      if (notifications && !state.receiving.notifications && state.denyNotifications) {
        throw new Error('未获系统通知权限，请在系统设置中允许通知。');
      }
      state.receiving = { background, interval, notifications };
      return methods.receiveSettings();
    },
    connect: data => connect(data, data.email),
    // oauthError fails the authorization; holdLogin keeps it pending, as the native side does while the browser or the account chooser is open.
    oauth: data => {
      if (state.session.oauthError) throw new Error(state.session.oauthError);
      if (state.session.holdLogin) return new Promise((resolve, reject) => { state.login = { resolve, reject }; });
      return connect(data, 'me@' + data.provider + '.example');
    },
    cancelLogin: () => { state.login?.reject(new Error('已取消授权。')); state.login = null; return {}; },
    editConfiguration: () => ({}),
    cached: ({ accountId }) => { const account = find(accountId); return { messages: [mail(account)], lastSync: account.lastSync }; },
    openMailLink: () => ({}),
    mailContent: ({ accountId, id }) => {
      find(accountId);
      if (state.rich.error) throw new Error(state.rich.error);
      const mail = state.rich.mails[id];
      return mail ? { rich: true, view: state.rich.view, autoImages: state.rich.autoImages, nodes: mail.nodes, css: mail.css } : { rich: false };
    },
    mailImage: ({ accountId, id, view, ref }) => {
      find(accountId);
      if (view !== state.rich.view) throw new Error('这次阅读已经失效');
      const image = state.rich.images[id + ':' + ref];
      return typeof image === 'object' ? image : { dataUrl: image || '' };
    },
    closeMailContent: () => ({}),
    imageSettings: () => ({ autoImages: state.rich.autoImages }),
    setImageSettings: ({ autoImages }) => {
      if (state.rich.saveError) throw new Error(state.rich.saveError);
      state.rich.autoImages = autoImages === true;
      return { autoImages: state.rich.autoImages };
    },
    inbox: ({ accountId, more, folder }) => {
      const account = find(accountId);
      if (folder === 'sent' || folder === 'spam') {
        if (state.session.folders?.[folder]) return state.session.folders[folder];
        return {
          folder,
          messages: [{
            id: 'remote-' + folder + '-' + account.id,
            accountId: account.id,
            fromName: folder === 'sent' ? '我' : '垃圾发件人',
            fromEmail: folder === 'sent' ? account.email : 'spam@example.org',
            to: folder === 'sent' ? 'friend@example.org' : account.email,
            date: new Date().toISOString(),
            subject: folder === 'sent' ? '服务端已发送邮件' : '服务端垃圾邮件',
            body: folder === 'sent' ? '已发送正文' : '垃圾邮件正文',
            folder,
            unread: folder === 'spam',
            starred: false,
          }],
          hasMore: false,
          partial: false,
        };
      }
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
    moveMessage: ({ accountId, id, action }) => {
      find(accountId);
      const targetFolder = action === 'not_spam' ? 'inbox' : action === 'mark_spam' ? 'spam' : null;
      return {
        removed: id,
        action,
        targetFolder,
        message: targetFolder ? {
          id: (targetFolder === 'spam' ? 'remote-spam:' : 'moved-') + (++state.serial),
          accountId,
          fromName: '桥接移动',
          fromEmail: 'moved@example.org',
          to: 'me@example.org',
          date: new Date().toISOString(),
          subject: '已移动邮件',
          body: '移动后的邮件正文',
          folder: targetFolder,
          unread: false,
          starred: false,
        } : null,
        refreshTarget: false,
      };
    },
    patch: () => ({}),
    badge: () => ({}),
    send: () => ({ message: {} }),
    updateSettings: () => ({ version: state.updates.version, channel: state.updates.channel, prerelease: state.updates.prerelease,
      pendingInstall: state.updates.pending }),
    setUpdateChannel: ({ channel }) => {
      if (state.updates.channelError) throw new Error(state.updates.channelError);
      state.updates.channel = channel;
      return methods.updateSettings();
    },
    checkUpdates: () => {
      if (state.updates.checkError) throw new Error(state.updates.checkError);
      return { ...state.updates.check };
    },
    downloadUpdate: ({ version }) => {
      if (state.updates.downloadError) throw new Error(state.updates.downloadError);
      if (version !== state.updates.check.version) throw new Error('下载的版本与上次检查不一致，请重新检查。');
      if (platform === 'windows') return { status: 'downloading', id: ++state.serial, received: 0 };
      return { ...state.updates.download };
    },
    downloadStatus: ({ id }) => {
      if (state.updates.stalled) throw new Error('下载超时，请重试。');
      return state.updates.finish ? state.updates.download : { status: 'downloading', id, received: 3145728 };
    },
    cancelDownload: () => ({ status: 'cancelled' }),
    revealUpdate: () => ({ status: 'revealed' }),
    installUpdate: () => {
      if (state.updates.installError) throw new Error(state.updates.installError);
      return { ...state.updates.install };
    },
    openReleases: () => {
      if (state.updates.releasesError) throw new Error(state.updates.releasesError);
      return {};
    },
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
    const exclusive = /^(setUpdateChannel|checkUpdates|downloadUpdate|installUpdate|openReleases)$/.test(method);
    const locked = exclusive && state.updates.busy;
    if (exclusive && !locked) state.updates.busy = true;
    const settle = (result, error) => { if (exclusive && !locked) state.updates.busy = false; receive(id, result, error); };
    Promise.resolve().then(() => {
      if (locked) throw new Error('正在检查或下载更新，请稍候。');
      if (state.transfer?.[method]) return state.transfer[method](data);
      if (!methods[method]) throw new Error('未模拟的桥接方法：' + method);
      return methods[method](data);
    }).then(result => state.updates.gate ? state.updates.gate.then(() => result) : result)
      .then(result => settle(result), error => settle(null, error.message));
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
    // A plain browser page has no native bridge, so it offers no update entry at all.
    assert.ok(await page.locator('#settingsBtn').isHidden());
    assert.ok(await page.locator('#welcomeSettings').isHidden());
    assert.equal(await page.evaluate(() => typeof window.Foldmail.openSettings), 'undefined');
    assert.equal(await page.evaluate(() => typeof window.Foldmail.openTransfer), 'undefined');
    assert.equal(await page.evaluate(() => typeof window.foldmailMenu), 'undefined');
    const art = await page.locator('.mail-art img').boundingBox();
    assert.ok(Math.abs(art.width / art.height - 2.35) < 0.04);
    await page.locator('#search').fill('产品评审');
    assert.equal(await rows.count(), 1);
    assert.equal(await page.locator('#rows .row-attach').count(), 1);
    await rows.first().click();
    assert.equal(await page.locator('#mail .mail-attachments .att-item').count(), 2);
    assert.match(await page.locator('#mail .mail-attachments').innerText(), /产品评审清单\.pdf/);
    assert.match(await page.locator('#mail .mail-attachments').innerText(), /搜索排序方案\.xlsx/);
    assert.ok(await page.locator('#tSpam').isVisible());
    assert.ok(await page.locator('#tTrash').isVisible());
    assert.ok(await page.locator('#tNotSpam').isHidden());
    await page.locator('#tForward').click();
    assert.equal(await page.locator('#composeTitle').innerText(), '转发');
    assert.equal(await page.locator('#cFrom').inputValue(), 'd2');
    assert.equal(await page.locator('#cTo').inputValue(), '');
    assert.equal(await page.locator('#cSubject').inputValue(), '转发：下周的产品评审，时间确认一下');
    assert.match(await page.locator('#cBody').inputValue(),
      /—— 转发邮件 ——\n发件人：陈一宁 <yining@studio\.example>\n日期：.+\n收件人：yu\.lin@outlook\.com\n主题：下周的产品评审，时间确认一下\n\n林屿，下午好/);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'cTo');
    await page.locator('#cCancel').click();
    await page.locator('#forwardBtn').click();
    assert.equal(await page.locator('#composeTitle').innerText(), '转发');
    await page.locator('#cTo').fill('friend@example.com');
    await page.locator('#cSend').click();
    await page.locator('#compose').waitFor({ state: 'hidden' });
    await page.locator('#tReply').click();
    assert.equal(await page.locator('#cFrom').inputValue(), 'd2');
    assert.equal(await page.locator('#cTo').inputValue(), 'yining@studio.example');
    await page.locator('#cBody').fill('收到。周二见！');
    await page.locator('#cSend').click();
    await page.locator('#compose').waitFor({ state: 'hidden' });
    await page.locator('#search').fill('');
    assert.equal(await page.locator('#categoriesToggle').getAttribute('aria-expanded'), 'false');
    assert.ok(await page.locator('#categories').isHidden());
    assert.ok(await page.locator('#categoriesMeta').isHidden());
    await page.locator('#categoriesToggle').click();
    assert.equal(await page.locator('#categoriesToggle').getAttribute('aria-expanded'), 'true');
    assert.ok(await page.locator('#categories').isVisible());
    assert.deepEqual(await page.locator('#categories .nav-label').allInnerTexts(), ['通知', '资讯', '账单', '社交', '推广']);
    assert.equal(await page.locator('#categories [data-view="social"] .nav-count').innerText(), '1');
    await page.locator('#categories [data-view="news"]').click();
    assert.equal(await page.locator('#viewTitle').innerText(), '资讯');
    assert.equal(await rows.count(), 4);
    assert.match(await page.locator('#rows').innerText(), /Weekly activity/);
    await page.locator('#categories [data-view="social"]').click();
    assert.equal(await rows.count(), 1);
    assert.match(await page.locator('#rows').innerText(), /提到了你/);
    assert.equal(await page.locator('#rows .cat-badge.cat-social').innerText(), '社交');
    assert.equal(await page.locator('.meta-from .cat-badge').innerText(), '社交');
    await page.locator('#categoriesToggle').click();
    assert.equal(await page.locator('#categoriesToggle').getAttribute('aria-expanded'), 'false');
    assert.ok(await page.locator('#categories').isHidden());
    assert.equal(await page.locator('#categoriesMeta').innerText(), '社交');
    await page.locator('#categoriesToggle').click();
    assert.ok(await page.locator('#categories').isVisible());
    assert.ok(await page.locator('#categoriesMeta').isHidden());
    await page.locator('#categories [data-view="promo"]').click();
    assert.equal(await rows.count(), 0);
    assert.match(await page.locator('#rows').innerText(), /「推广」里还没有邮件/);
    await page.locator('[data-view="inbox"]').click();
    await page.locator('[data-view="sent"]').click();
    assert.match(await page.locator('#rows').innerText(), /转发：下周的产品评审，时间确认一下/);
    assert.match(await page.locator('#mail').innerText(), /收到。周二见！/);
    await page.locator('[data-view="inbox"]').click();
    // Per-account expandable folders: Sent and Spam per account.
    assert.equal(await page.locator('[data-acc-toggle="d1"]').getAttribute('aria-expanded'), 'false');
    assert.ok(await page.locator('#acc-folders-d1').isHidden());
    await page.locator('[data-acc-toggle="d1"]').click();
    assert.equal(await page.locator('[data-acc-toggle="d1"]').getAttribute('aria-expanded'), 'true');
    assert.ok(await page.locator('#acc-folders-d1').isVisible());
    assert.equal(await page.locator('#accounts li').count(), 3);
    await page.locator('#acc-folders-d1 [data-account-folder="spam"]').click();
    assert.equal(await page.locator('#viewTitle').innerText(), '垃圾邮件');
    assert.equal(await rows.count(), 1);
    assert.match(await page.locator('#rows').innerText(), /幸运抽奖中心/);
    assert.ok(await page.locator('#mail .spam-banner').isVisible());
    assert.equal(await page.locator('#mail .mail-attachments .att-item').count(), 1);
    assert.match(await page.locator('#mail .mail-attachments').innerText(), /活动细则\.pdf/);
    assert.ok(await page.locator('#tArchive').isHidden());
    assert.ok(await page.locator('#tNotSpam').isVisible());
    assert.ok(await page.locator('#tTrash').isVisible());
    assert.ok(await page.locator('#tSpam').isHidden());
    assert.equal(await page.locator('#rows .cat-badge').count(), 0);
    // Cancel trash confirmation keeps the spam mail.
    await page.locator('#tTrash').click();
    await page.locator('#trashConfirm').waitFor({ state: 'visible' });
    await page.locator('#trashCancel').click();
    await page.locator('#trashConfirm').waitFor({ state: 'hidden' });
    assert.equal(await rows.count(), 1);
    // Mark as not spam moves it back to inbox; mark as spam moves it back; trash removes it after confirmation.
    await page.locator('#mail [data-mail-action="not_spam"]').click();
    assert.equal(await rows.count(), 0);
    await page.locator('#acc-folders-d1 [data-account-folder="inbox"]').click();
    assert.match(await page.locator('#rows').innerText(), /幸运抽奖中心/);
    await rows.filter({ hasText: '幸运抽奖中心' }).click();
    await page.locator('#tSpam').click();
    assert.doesNotMatch(await page.locator('#rows').innerText(), /幸运抽奖中心/);
    await page.locator('#acc-folders-d1 [data-account-folder="spam"]').click();
    assert.equal(await rows.count(), 1);
    await page.locator('#mail [data-mail-action="trash"]').click();
    await page.locator('#trashConfirm').waitFor({ state: 'visible' });
    await page.locator('#trashOk').click();
    await page.locator('#trashConfirm').waitFor({ state: 'hidden' });
    assert.equal(await rows.count(), 0);
    await page.locator('#acc-folders-d1 [data-account-folder="sent"]').click();
    assert.equal(await page.locator('#viewTitle').innerText(), '已发送');
    assert.match(await page.locator('#rows').innerText(), /收件人：kexin@post\.example/);
    await page.locator('#acc-folders-d1 [data-account-folder="spam"]').click();
    await page.locator('#chip').click();
    assert.equal(await page.locator('#viewTitle').innerText(), '收件箱');
    await page.locator('[data-acc-toggle="d1"]').click();
    assert.ok(await page.locator('#acc-folders-d1').isHidden());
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
    const forwardBox = await page.locator('#tForward').boundingBox();
    assert.ok(forwardBox && forwardBox.x >= 0 && forwardBox.x + forwardBox.width <= 375);
    await page.locator('#backBtn').click();
    assert.ok(await rows.first().isVisible());
    assert.deepEqual(errors, []);
    await page.close();

    // Gmail on a native platform with its Google screen open: Google is the default entry, the app password stays
    // available both ways, and a failure or a cancellation is reported in place. The save choice is left turned off.
    const gmailEntry = async (page, dialog) => {
      const google = dialog.getByRole('button', { name: '使用 Google 继续' });
      const password = dialog.getByRole('button', { name: '使用 Google 应用专用密码' });
      const remember = page.locator('#fm-remember');
      const errorShown = async (pattern) => {
        await page.waitForFunction(() => document.querySelector('.fm-dialog .fm-error')?.textContent);
        assert.match(await page.locator('.fm-dialog .fm-error').innerText(), pattern);
      };
      assert.ok(await google.isVisible());
      assert.equal(await dialog.locator('input[type="password"]').count(), 0);
      assert.ok(!(await dialog.getByRole('button', { name: '打开配置文件' }).isVisible()));

      await remember.uncheck();
      await password.click();
      assert.equal(await dialog.locator('input[type="password"]').count(), 1);
      assert.ok(!(await remember.isChecked()));
      await dialog.getByRole('button', { name: '返回' }).click();
      assert.ok(await google.isVisible());
      assert.ok(!(await remember.isChecked()));

      await page.evaluate(() => { window.__bridge.session.oauthError = '模拟授权失败'; });
      await google.click();
      await errorShown(/模拟授权失败/);
      assert.ok(await google.isEnabled());
      await page.evaluate(() => { window.__bridge.session.oauthError = ''; window.__bridge.session.holdLogin = true; });
      await google.click();
      const cancel = dialog.getByRole('button', { name: '取消登录' });
      assert.ok(await cancel.isVisible());
      if (await page.evaluate(() => window.foldmailPlatform === 'android')) {
        assert.match(await dialog.innerText(), /等待 Google 授权/);
        assert.doesNotMatch(await dialog.innerText(), /等待浏览器/);
      }
      await cancel.click();
      await errorShown(/已取消.*授权/);
      assert.ok(!(await cancel.isVisible()));
      assert.ok(await google.isEnabled());
      await page.evaluate(() => { window.__bridge.session.holdLogin = false; });
    };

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
      assert.match(await dialog.innerText(), /系统.*Google 账号/);
      assert.match(await dialog.innerText(), /Google Play/);
      assert.doesNotMatch(await dialog.innerText(), /Google Cloud|localhost|配置文件|重新读取配置|Mac|Windows/);
      assert.equal(await dialog.locator('details').count(), 0);
      await gmailEntry(phone, dialog);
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
      // Gmail from the manage page: the Google entry first, then the app password as the fallback.
      const openGmail = async () => {
        await phone.locator('#menuBtn').click();
        await phone.locator('#manageBtn').click();
        await dialog.getByRole('button', { name: '添加邮箱' }).click();
        await dialog.locator('.fm-choice').filter({ hasText: 'Gmail' }).click();
      };
      await openGmail();
      await dialog.getByRole('button', { name: '使用 Google 继续' }).click();
      await dialog.waitFor({ state: 'hidden' });
      await openGmail();
      await dialog.getByRole('button', { name: '使用 Google 应用专用密码' }).click();
      await dialog.locator('input[type="email"]').fill('other@gmail.com');
      await dialog.locator('input[type="password"]').fill('app-password');
      await dialog.getByRole('button', { name: '连接邮箱', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.deepEqual(await phone.evaluate(() => window.__bridge.calls.filter(c => c.method === 'oauth').at(-1).data),
        { provider: 'gmail', remember: true });
      assert.deepEqual(await phone.evaluate(() => window.__bridge.calls.filter(c => c.method === 'connect').map(c => c.data)),
        [{ provider: 'gmail', email: 'other@gmail.com', password: 'app-password', remember: true }]);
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

    // Gmail: the built-in client is the default entry, the custom Web client stays in a collapsed section, and
    // reauthorizing keeps the mailbox.
    {
      const { page: app, dialog, pageErrors, calls } = await openDesktop();
      const developerOptions = /GOOGLE_CLIENT_ID|Google Cloud|localhost:8765|打开配置文件|重新读取配置/;
      const advanced = dialog.locator('details.fm-advanced');
      await app.locator('#welcome [data-provider="gmail"]').click();
      assert.match(await dialog.innerText(), /默认浏览器/);
      assert.doesNotMatch(await dialog.innerText(), developerOptions);
      await gmailEntry(app, dialog);

      // Opening the section keeps the custom Web client for developers; reloading the file keeps the save choice.
      assert.equal(await advanced.evaluate(el => el.open), false);
      await advanced.locator('summary').click();
      assert.match(await dialog.innerText(), /GOOGLE_CLIENT_ID/);
      await dialog.getByRole('button', { name: '打开配置文件' }).click();
      assert.ok((await calls()).some(c => c.method === 'editConfiguration'));
      await dialog.getByRole('button', { name: '重新读取配置' }).click();
      await app.waitForFunction(() => !document.querySelector('.fm-dialog details.fm-advanced').open);
      assert.ok(!(await app.locator('#fm-remember').isChecked()));
      assert.doesNotMatch(await dialog.innerText(), developerOptions);

      await dialog.getByRole('button', { name: '使用 Google 继续' }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.deepEqual((await calls()).filter(c => c.method === 'oauth').at(-1).data, { provider: 'gmail', remember: false });

      // Reauthorizing keeps the address and the local ID, with Google or with an app password.
      const id = await app.evaluate(() => window.__bridge.session.accounts[0].id);
      await app.locator('#manageBtn').click();
      await dialog.getByRole('button', { name: '重新授权', exact: true }).click();
      assert.match(await dialog.innerText(), /me@gmail\.example/);
      await dialog.getByRole('button', { name: '使用 Google 继续' }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.deepEqual((await calls()).filter(c => c.method === 'oauth').at(-1).data,
        { provider: 'gmail', remember: false, reconnectId: id });
      await app.locator('#manageBtn').click();
      await dialog.getByRole('button', { name: '重新授权', exact: true }).click();
      await dialog.getByRole('button', { name: '使用 Google 应用专用密码' }).click();
      assert.equal(await dialog.locator('input[type="email"]').inputValue(), 'me@gmail.example');
      await dialog.locator('input[type="password"]').fill('app-password');
      await dialog.getByRole('button', { name: '重新授权', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.deepEqual((await calls()).filter(c => c.method === 'connect').at(-1).data,
        { provider: 'gmail', email: 'me@gmail.example', password: 'app-password', remember: false, reconnectId: id });
      assert.deepEqual(await app.evaluate(() => window.__bridge.session.accounts.map(a => [a.id, a.email])), [[id, 'me@gmail.example']]);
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

    // Clicking a notification must respect a draft, then return to all inboxes without opening a letter.
    {
      const accounts = ['first', 'second'].map(id => ({
        id, email: id + '@example.org', provider: 'outlook', remembered: true, lastSync: '',
      }));
      const { page: app, pageErrors, calls } = await openDesktop({ accounts, autoReceive: false });
      const inbox = () => app.evaluate(() => window.foldmailMenu('inbox'));
      await app.locator('#accounts [data-account="first"]').click();
      await app.locator('#categoriesToggle').click();
      await app.locator('#categories [data-view="social"]').click();
      await app.locator('#search').fill('无匹配结果');
      await app.locator('#composeBtn').click();
      await app.locator('#cBody').fill('还在编辑的正文');
      await inbox();
      assert.ok(await app.locator('#compose').isVisible());
      assert.equal(await app.locator('#cBody').inputValue(), '还在编辑的正文');
      assert.equal(await app.evaluate(() => document.activeElement.id), 'cBody');
      assert.equal(await app.locator('#viewTitle').innerText(), '社交');
      await app.locator('#cCancel').click();
      await inbox();
      assert.equal(await app.locator('#viewTitle').innerText(), '收件箱');
      assert.equal(await app.locator('#search').inputValue(), '');
      assert.ok(await app.locator('#chip').isHidden());
      assert.equal(await app.locator('#rows .row.is-unread').count(), 2);
      assert.deepEqual((await calls()).filter(c => ['mailContent', 'patch'].includes(c.method)), []);
      assert.ok(await app.locator('#mail').isHidden());
      assert.ok(await app.locator('#readerEmpty').isVisible());
      assert.equal(await app.locator('#rows .row-main[tabindex="0"]').count(), 1);
      await app.evaluate(() => window.dispatchEvent(new Event('foldmailInboxChanged')));
      assert.equal(await app.locator('#mail .mail-body').count(), 0);
      await app.locator('#rows .row-main').first().click();
      // Per-account on-demand Sent and Spam sync via native bridge (`first` stayed expanded after selection).
      assert.ok(await app.locator('#acc-folders-first').isVisible());
      assert.ok(await app.locator('#acc-folders-second').isHidden());
      await app.locator('#acc-folders-first [data-account-folder="spam"]').click();
      await app.locator('#rows').getByText('服务端垃圾邮件').waitFor({ state: 'visible' });
      await app.locator('#mail .spam-banner').waitFor({ state: 'visible' });
      assert.ok((await calls()).some(c => c.method === 'inbox' && c.data?.accountId === 'first' && c.data?.folder === 'spam'));
      await app.locator('#acc-folders-first [data-account-folder="sent"]').click();
      await app.locator('#rows').getByText('服务端已发送邮件').waitFor({ state: 'visible' });
      assert.ok((await calls()).some(c => c.method === 'inbox' && c.data?.accountId === 'first' && c.data?.folder === 'sent'));
      const beforeRefresh = (await calls()).filter(c => c.method === 'inbox' && c.data?.folder === 'sent').length;
      await app.locator('#refreshBtn').click();
      await app.waitForFunction((n) => window.__bridge.calls.filter(c => c.method === 'inbox' && c.data?.folder === 'sent').length > n, beforeRefresh);
      assert.ok(await app.locator('#mail').isVisible());
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Update settings: the page sends no address, and a running check is tracked across close and reopen.
    const updateCalls = (page) => page.evaluate(() => window.__bridge.calls.filter(c =>
      /^(updateSettings|setUpdateChannel|checkUpdates|downloadUpdate|installUpdate|openReleases)$/.test(c.method)));
    const shown = (page, pattern) => page.waitForFunction(source =>
      new RegExp(source).test((document.querySelector('#updateSettings') || {}).innerText || ''), pattern.source);
    const pressed = (page, channel) => page.waitForFunction(value =>
      document.querySelector('#updateSettings [data-channel="' + value + '"]').getAttribute('aria-pressed') === 'true', channel);
    const holdReplies = (page) => page.evaluate(() => {
      window.__bridge.updates.gate = new Promise(resolve => { window.__release = resolve; });
    });
    const releaseReplies = (page) => page.evaluate(() => {
      const open = window.__release;
      window.__bridge.updates.gate = null;
      window.__release = null;
      open();
    });
    const installCalls = (page) => page.evaluate(() => window.__bridge.calls.filter(c => c.method === 'installUpdate'));
    const tapTwice = (page) => page.evaluate(() => {
      const b = document.querySelector('#updateSettings .fm-update-actions button');
      b.click();
      b.click();
    });
    {
      const { page: app, pageErrors } = await openDesktop();
      const settings = app.locator('#updateSettings');
      const github = settings.getByRole('button', { name: '前往 GitHub 发布页' });
      await app.locator('#welcome').waitFor({ state: 'visible' });
      await app.locator('#welcomeSettings').click();
      await settings.waitFor({ state: 'visible' });
      assert.match(await settings.innerText(), /版本 0\.3\.4-beta\.2 · 预发布版/);
      assert.equal(await settings.getByRole('button', { name: '正式版' }).getAttribute('aria-pressed'), 'true');
      assert.equal(await settings.getByRole('button', { name: '预发布版' }).getAttribute('aria-pressed'), 'false');
      assert.deepEqual(await updateCalls(app), [{ method: 'updateSettings', data: {} }]);

      // The running check is not repeated by a second click and survives the window being closed.
      await holdReplies(app);
      await settings.getByRole('button', { name: '检查更新', exact: true }).click();
      assert.match(await settings.innerText(), /正在检查更新/);
      assert.ok(await settings.getByRole('button', { name: '正在检查…' }).isDisabled());
      await app.evaluate(() => { const b = document.querySelector('#updateSettings .fm-update-actions button'); b.click(); b.click(); });
      await settings.getByRole('button', { name: '关闭' }).click();
      await settings.waitFor({ state: 'hidden' });
      await app.evaluate(() => window.foldmailMenu('settings'));
      await settings.waitFor({ state: 'visible' });
      assert.match(await settings.innerText(), /正在检查更新/);
      await releaseReplies(app);
      await shown(app, /发现新版本 0\.3\.5/);
      assert.match(await settings.innerText(), /正式版 · Foldmail-0\.3\.5\.dmg · 46\.0 MB/);
      // Desktop keeps the plain download: no installer hand-over and no system prompt wording.
      assert.doesNotMatch(await settings.innerText(), /系统会请求确认/);
      assert.equal(await github.count(), 0);
      assert.equal((await updateCalls(app)).filter(c => c.method === 'checkUpdates').length, 1);

      if (process.env.CI) await settings.screenshot({ path: 'desktop-update.png' });
      // A verified download needs no manual page.
      await settings.getByRole('button', { name: '下载更新' }).click();
      await shown(app, /下载完成/);
      assert.match(await settings.innerText(), /Foldmail-0\.3\.5\.dmg · 已保存到 下载目录/);
      assert.equal(await github.count(), 0);
      assert.deepEqual((await updateCalls(app)).find(c => c.method === 'downloadUpdate').data, { version: '0.3.5' });
      assert.equal((await updateCalls(app)).filter(c => c.method === 'installUpdate').length, 0);
      assert.ok((await updateCalls(app)).every(c => !/https?:/i.test(JSON.stringify(c.data))));
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Sidebar entry: switching channel drops the old result, and the release page appears only when a download cannot be guaranteed.
    {
      const account = { id: 'real', email: 'reader@example.org', provider: 'outlook', remembered: true, lastSync: '' };
      const { page: app, pageErrors } = await openDesktop({ accounts: [account] });
      const settings = app.locator('#updateSettings');
      const github = settings.getByRole('button', { name: '前往 GitHub 发布页' });
      const check = settings.getByRole('button', { name: '检查更新', exact: true });
      const setCheck = (value) => app.evaluate(v => { window.__bridge.updates.check = v; }, value);
      const nothing = { version: '', prerelease: false, filename: '', size: 0 };
      await app.locator('#rows .row-main').first().waitFor({ state: 'visible' });
      await app.locator('#settingsBtn').click();
      await settings.waitFor({ state: 'visible' });

      // While a request is running every other update request is locked, as the app accepts only one at a time.
      await holdReplies(app);
      await check.click();
      assert.ok(await settings.getByRole('button', { name: '正式版' }).isDisabled());
      assert.ok(await settings.getByRole('button', { name: '预发布版' }).isDisabled());
      await releaseReplies(app);
      await shown(app, /发现新版本 0\.3\.5/);
      assert.ok(await settings.getByRole('button', { name: '预发布版' }).isEnabled());

      // Switching channel drops the result of the previous channel.
      await settings.getByRole('button', { name: '预发布版' }).click();
      await app.waitForFunction(() => document.querySelector('#updateSettings [data-channel="preview"]').getAttribute('aria-pressed') === 'true');
      assert.doesNotMatch(await settings.innerText(), /0\.3\.5/);
      assert.equal(await settings.getByRole('button', { name: '下载更新' }).count(), 0);
      assert.deepEqual((await updateCalls(app)).find(c => c.method === 'setUpdateChannel').data, { channel: 'preview' });

      // Current and empty channels offer neither a download nor a manual page.
      await setCheck({ status: 'current', ...nothing });
      await check.click();
      await shown(app, /当前已是最新版本/);
      assert.equal(await settings.getByRole('button', { name: '下载更新' }).count(), 0);
      assert.equal(await github.count(), 0);
      await setCheck({ status: 'empty', ...nothing });
      await check.click();
      await shown(app, /还没有发布版本/);
      assert.equal(await github.count(), 0);

      // A missing package leaves the release page as the only way.
      await setCheck({ ...nothing, status: 'unavailable', version: '0.4.0', prerelease: true });
      await check.click();
      await shown(app, /发现新版本 0\.4\.0，但没有适用于这台设备的安装包/);
      assert.equal(await settings.getByRole('button', { name: '下载更新' }).count(), 0);
      assert.equal(await github.count(), 1);
      await github.click();
      await app.waitForFunction(() => window.__bridge.calls.some(c => c.method === 'openReleases'));
      assert.deepEqual((await updateCalls(app)).find(c => c.method === 'openReleases').data, {});

      // A failed check can be retried.
      await app.evaluate(() => { window.__bridge.updates.checkError = '网络连接失败'; });
      await check.click();
      await shown(app, /检查更新失败：网络连接失败/);
      assert.equal(await settings.getByRole('button', { name: '重试' }).count(), 1);
      assert.equal(await github.count(), 1);
      await app.evaluate(() => { window.__bridge.updates.checkError = ''; });
      await setCheck({ status: 'current', ...nothing });
      await settings.getByRole('button', { name: '重试' }).click();
      await shown(app, /当前已是最新版本/);

      // A failed download can be retried; a download handed to the browser keeps the manual page.
      await setCheck({ status: 'available', version: '0.3.6', prerelease: false, filename: 'Foldmail-0.3.6.dmg', size: 1048576 });
      await app.evaluate(() => {
        window.__bridge.updates.download = { status: 'browser', filename: 'Foldmail-0.3.6.apk', location: '' };
        window.__bridge.updates.downloadError = '下载中断';
      });
      await check.click();
      await shown(app, /发现新版本 0\.3\.6/);
      assert.equal(await github.count(), 0);
      await settings.getByRole('button', { name: '下载更新' }).click();
      await shown(app, /下载失败：下载中断/);
      assert.equal(await settings.getByRole('button', { name: '下载更新' }).count(), 0);
      assert.equal(await settings.getByRole('button', { name: '重试' }).count(), 1);
      assert.equal(await github.count(), 1);
      await app.evaluate(() => { window.__bridge.updates.downloadError = ''; });
      await settings.getByRole('button', { name: '重试' }).click();
      await shown(app, /已交给浏览器下载/);
      assert.match(await settings.innerText(), /Foldmail-0\.3\.6\.apk/);
      assert.equal(await github.count(), 1);

      // Failures of the page itself are reported without offering a page that cannot help.
      await app.evaluate(() => { window.__bridge.updates.releasesError = '没有可用的浏览器'; });
      await github.click();
      await shown(app, /无法打开发布页：没有可用的浏览器/);
      await app.evaluate(() => { window.__bridge.updates.channelError = '无法保存更新渠道'; });
      await settings.getByRole('button', { name: '正式版' }).click();
      await shown(app, /切换渠道失败：无法保存更新渠道/);
      assert.equal(await github.count(), 0);
      assert.equal(await settings.getByRole('button', { name: '预发布版' }).getAttribute('aria-pressed'), 'true');
      assert.ok((await updateCalls(app)).every(c => !/https?:/i.test(JSON.stringify(c.data))));
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // A phone: the same window opens from both pages, closes with Back and keeps touch targets large.
    const openPhone = async (updates) => {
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
      await phone.addInitScript(bridge, { platform: 'android', session: {}, updates });
      await phone.goto('https://appassets.androidplatform.net/index.html');
      await phone.locator('#welcome').waitFor();
      return { phone, settings: phone.locator('#updateSettings'), errors, outside };
    };
    // An Android release and what a verified download of it answers.
    const androidUpdate = (version) => ({
      check: { status: 'available', version, prerelease: false, filename: `Foldmail-${version}.apk`, size: 12582912 },
      download: { status: 'saved', installable: true, filename: `Foldmail-${version}.apk`, location: '应用缓存' },
    });
    {
      const { phone, settings, errors, outside } = await openPhone({ download: { status: 'browser', filename: 'Foldmail-0.3.5.apk', location: '' } });
      const back = () => phone.evaluate(() => window.foldmailBack());
      const check = settings.getByRole('button', { name: '检查更新', exact: true });
      await phone.locator('#welcomeSettings').click();
      await settings.waitFor({ state: 'visible' });
      for (const button of [check, settings.getByRole('button', { name: '预发布版' }), settings.getByRole('button', { name: '关闭' })]) {
        assert.ok((await button.boundingBox()).height >= 44);
      }
      assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
      if (process.env.CI) await phone.screenshot({ path: 'phone-update.png' });
      assert.equal(await back(), true);
      await settings.waitFor({ state: 'hidden' });
      await phone.locator('#tryDemo').click();
      await phone.locator('.row-main').first().waitFor();
      await phone.locator('#menuBtn').click();
      await phone.locator('#settingsBtn').click();
      await settings.waitFor({ state: 'visible' });
      await check.click();
      await settings.getByRole('button', { name: '下载并安装' }).click();
      await shown(phone, /已交给浏览器下载/);
      assert.equal(await settings.getByRole('button', { name: '前往 GitHub 发布页' }).count(), 1);
      assert.deepEqual(await installCalls(phone), []);
      assert.equal(await back(), true);
      await settings.waitFor({ state: 'hidden' });
      assert.deepEqual(outside, []);
      assert.deepEqual(errors, []);
      await phone.close();
    }

    // Android install: a verified download goes straight to the system installer, and the entry stays for another try.
    {
      const { phone, settings, errors, outside } = await openPhone(androidUpdate('0.3.5'));
      const installNow = settings.getByRole('button', { name: '立即安装' });
      const download = settings.getByRole('button', { name: '下载并安装' });
      const check = settings.getByRole('button', { name: '检查更新', exact: true });
      const github = settings.getByRole('button', { name: '前往 GitHub 发布页' });
      const setInstall = (value) => phone.evaluate(v => { window.__bridge.updates.install = v; }, value);
      await phone.locator('#welcomeSettings').click();
      await settings.waitFor({ state: 'visible' });
      await check.click();
      await shown(phone, /发现新版本 0\.3\.5/);
      // The prompt says what the system will ask before anything starts.
      assert.match(await settings.innerText(), /系统会请求确认[\s\S]*允许此来源/);
      assert.equal(await settings.getByRole('button', { name: '下载更新' }).count(), 0);
      assert.equal(await download.count(), 1);
      assert.deepEqual(await installCalls(phone), []);

      // Extra taps neither download nor hand over twice, and the hand-over carries nothing but the method.
      await holdReplies(phone);
      await download.click();
      assert.match(await settings.innerText(), /正在下载 0\.3\.5/);
      await tapTwice(phone);
      await releaseReplies(phone);
      await shown(phone, /已打开系统安装器/);
      assert.match(await settings.innerText(), /请按系统提示确认/);
      assert.doesNotMatch(await settings.innerText(), /已安装|安装完成/);
      assert.equal((await updateCalls(phone)).filter(c => c.method === 'downloadUpdate').length, 1);
      assert.deepEqual(await installCalls(phone), [{ method: 'installUpdate', data: {} }]);
      assert.ok((await updateCalls(phone)).every(c => !/https?:/i.test(JSON.stringify(c.data))));
      assert.equal(await github.count(), 0);
      // After a cancellation the same package can be installed again, once per tap.
      assert.equal(await installNow.count(), 1);
      assert.ok((await installNow.boundingBox()).height >= 44);
      await holdReplies(phone);
      await installNow.click();
      assert.ok(await settings.getByRole('button', { name: '正在安装…' }).isDisabled());
      await tapTwice(phone);
      await releaseReplies(phone);
      await phone.waitForFunction(() => window.__bridge.calls.filter(c => c.method === 'installUpdate').length === 2);
      await phone.waitForFunction(() => !document.querySelector('#updateSettings .fm-update-actions button').disabled);
      assert.deepEqual(await installCalls(phone), [{ method: 'installUpdate', data: {} }, { method: 'installUpdate', data: {} }]);

      // Checking again for the same update keeps the entry and opens nothing.
      await check.click();
      await shown(phone, /发现新版本 0\.3\.5/);
      assert.equal(await installNow.count(), 1);
      assert.equal(await download.count(), 0);
      assert.equal((await installCalls(phone)).length, 2);
      // A newer release is offered next to the package that is already verified.
      await phone.evaluate(v => { window.__bridge.updates.check = v.check; }, androidUpdate('0.3.6'));
      await check.click();
      await shown(phone, /发现新版本 0\.3\.6/);
      assert.equal(await download.count(), 1);
      assert.equal(await installNow.count(), 1);
      assert.match(await installNow.innerText(), /0\.3\.5/);

      // A package the system could not open yet is not reported as an open installer.
      await setInstall({ status: 'ready' });
      await installNow.click();
      await shown(phone, /安装包已就绪/);
      assert.doesNotMatch(await settings.innerText(), /已打开系统安装器/);
      assert.equal(await installNow.count(), 1);

      // The installer cannot be opened: retry, with the browser download as the fallback.
      await setInstall({ status: 'unavailable' });
      await installNow.click();
      await shown(phone, /无法打开系统安装器/);
      assert.match(await settings.innerText(), /浏览器/);
      assert.equal(await settings.getByRole('button', { name: '重试' }).count(), 1);
      assert.equal(await github.count(), 1);
      await settings.getByRole('button', { name: '关闭' }).click();
      await settings.waitFor({ state: 'hidden' });
      await phone.locator('#welcomeSettings').click();
      await shown(phone, /无法打开系统安装器/);
      assert.equal(await github.count(), 1);
      await setInstall({ status: 'opened' });
      await settings.getByRole('button', { name: '重试' }).click();
      await shown(phone, /已打开系统安装器/);

      // A failing bridge is reported the same way.
      await phone.evaluate(() => { window.__bridge.updates.installError = '模拟桥异常'; });
      await installNow.click();
      await shown(phone, /模拟桥异常/);
      assert.match(await settings.innerText(), /无法开始安装/);
      assert.equal(await settings.getByRole('button', { name: '重试' }).count(), 1);
      assert.equal(await github.count(), 1);
      await phone.evaluate(() => { window.__bridge.updates.installError = ''; });

      // An invalid package is gone: check again and download a new one.
      await setInstall({ status: 'invalid' });
      await settings.getByRole('button', { name: '重试' }).click();
      await shown(phone, /安装包已失效/);
      assert.equal(await installNow.count(), 0);
      assert.equal(await github.count(), 1);
      await check.click();
      await shown(phone, /发现新版本 0\.3\.6/);
      assert.equal(await download.count(), 1);
      await phone.evaluate(v => { window.__bridge.updates.download = v.download; }, androidUpdate('0.3.6'));
      await setInstall({ status: 'opened' });
      await download.click();
      await shown(phone, /已打开系统安装器/);
      assert.equal((await installCalls(phone)).length, 8);
      assert.deepEqual(outside, []);
      assert.deepEqual(errors, []);
      await phone.close();
    }

    // Nothing opens by itself once the window was closed or the app was in the background.
    {
      const { phone, settings, errors, outside } = await openPhone(androidUpdate('0.3.5'));
      const installNow = settings.getByRole('button', { name: '立即安装' });
      const download = settings.getByRole('button', { name: '下载并安装' });
      const check = settings.getByRole('button', { name: '检查更新', exact: true });
      const visibility = (value) => phone.evaluate(v => Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => v }), value);
      await phone.locator('#welcomeSettings').click();
      await settings.waitFor({ state: 'visible' });
      await check.click();
      await shown(phone, /发现新版本 0\.3\.5/);

      // Closed and reopened while the download runs.
      await holdReplies(phone);
      await download.click();
      await settings.getByRole('button', { name: '关闭' }).click();
      await settings.waitFor({ state: 'hidden' });
      await phone.locator('#welcomeSettings').click();
      await settings.waitFor({ state: 'visible' });
      assert.match(await settings.innerText(), /正在下载 0\.3\.5/);
      await releaseReplies(phone);
      await shown(phone, /下载完成/);
      assert.deepEqual(await installCalls(phone), []);
      assert.equal(await installNow.count(), 1);

      // In the background when the download finishes; coming back to the front opens nothing either.
      await phone.evaluate(v => { window.__bridge.updates.check = v.check; }, androidUpdate('0.3.6'));
      await check.click();
      await shown(phone, /发现新版本 0\.3\.6/);
      await phone.evaluate(v => { window.__bridge.updates.download = v.download; }, androidUpdate('0.3.6'));
      await holdReplies(phone);
      await download.click();
      await visibility('hidden');
      await releaseReplies(phone);
      await shown(phone, /下载完成/);
      assert.deepEqual(await installCalls(phone), []);
      await visibility('visible');
      assert.equal(await installNow.count(), 1);
      assert.deepEqual(await installCalls(phone), []);
      assert.deepEqual(outside, []);
      assert.deepEqual(errors, []);
      await phone.close();
    }

    // After a restart the native side names the verified package: the entry is back, nothing opens, and channels do not mix.
    {
      const { phone, settings, errors, outside } = await openPhone({ pending: 'cache/Foldmail-0.3.5.apk' });
      const installNow = settings.getByRole('button', { name: '立即安装' });
      await phone.locator('#welcomeSettings').click();
      await settings.waitFor({ state: 'visible' });
      await shown(phone, /版本 0\.3\.4-beta\.2/);
      // Only a bare .apk file name counts as an entry.
      assert.equal(await installNow.count(), 0);
      await phone.evaluate(() => { window.__bridge.updates.pending = { name: 'Foldmail-0.3.6.apk' }; });
      await settings.getByRole('button', { name: '预发布版' }).click();
      await pressed(phone, 'preview');
      assert.equal(await installNow.count(), 0);
      await phone.evaluate(() => { window.__bridge.updates.pending = 'Foldmail-0.3.7.apk'; });
      await settings.getByRole('button', { name: '正式版' }).click();
      await pressed(phone, 'stable');
      assert.equal(await installNow.count(), 1);
      assert.match(await settings.innerText(), /Foldmail-0\.3\.7\.apk/);
      assert.deepEqual(await installCalls(phone), []);
      // A failed switch changes no channel and keeps the entry.
      await phone.evaluate(() => { window.__bridge.updates.channelError = '无法保存更新渠道'; });
      await settings.getByRole('button', { name: '预发布版' }).click();
      await shown(phone, /切换渠道失败/);
      assert.equal(await installNow.count(), 1);
      // A successful switch shows only what the new channel reports.
      await phone.evaluate(() => { window.__bridge.updates.channelError = ''; window.__bridge.updates.pending = ''; });
      await settings.getByRole('button', { name: '预发布版' }).click();
      await pressed(phone, 'preview');
      assert.equal(await installNow.count(), 0);
      assert.deepEqual(await installCalls(phone), []);
      // The previous Activity finished a download after this page had already opened.
      await phone.evaluate(() => {
        window.__bridge.updates.pending = 'Foldmail-0.3.8-Android.apk';
        window.dispatchEvent(new Event('foldmailUpdateReady'));
      });
      await shown(phone, /Foldmail-0\.3\.8-Android\.apk/);
      assert.equal(await installNow.count(), 1);
      assert.deepEqual(await installCalls(phone), []);
      assert.deepEqual(outside, []);
      assert.deepEqual(errors, []);
      await phone.close();
    }

    // Android rich mail: a synthetic HTML letter is rebuilt from its node tree inside its own shadow root.
    {
      const account = { id: 'real', email: 'reader@example.org', provider: 'outlook', remembered: true, lastSync: '' };
      const letter = { accountId: account.id, fromName: '海岸商店', fromEmail: 'shop@example.org', to: account.email,
        folder: 'inbox', unread: false, starred: false };
      const rich = { ...letter, id: 'rich', date: '2026-12-18T01:00:00Z', subject: '春季上新',
        body: '春季上新\n本周有二十款新品上架。\n查看新品' };
      const second = { ...letter, id: 'second', date: '2026-12-17T01:00:00Z', subject: '第二封', body: '第二封的纯文本' };
      const plain = { ...letter, id: 'plain', date: '2026-12-16T01:00:00Z', subject: '纯文本', body: '只有文字' };
      const row = (cells, tag = 'td', attrs = {}) => ({ tag: 'tr', attrs: {}, children: cells.map(text => ({ tag, attrs, children: [text] })) });
      const mail = {
        nodes: [
          { tag: 'img', attrs: { ref: 3, remote: true, class: 'tracker', alt: '隐藏' } },
          { tag: 'div', attrs: { class: 'transparent' }, children: [
            { tag: 'img', attrs: { ref: 4, remote: true, alt: '不可见' } }] },
          { tag: 'div', attrs: { class: 'wrap', style: 'background-color:#f4f7fb' }, children: [
            { tag: 'img', attrs: { ref: 0, remote: true, alt: '春季上新横幅', width: '600', height: '200' } },
            { tag: 'h1', attrs: {}, children: ['春季上新'] },
            { tag: 'p', attrs: {}, children: ['本周有 ', { tag: 'strong', attrs: {}, children: ['二十款'] }, ' 新品上架。'] },
            { tag: 'p', attrs: {}, children: [{ tag: 'a', attrs: { href: 'https://shop.example/new', class: 'btn' }, children: ['查看新品'] }] },
            { tag: 'table', attrs: { class: 'grid', cellpadding: '8', cellspacing: '0' }, children: [
              row(['款式', '价格'], 'th', { bgcolor: '#1f3a5f', style: 'color:#fff' }),
              row(['亚麻衬衫', '¥ 299']),
              row(['针织开衫', '¥ 399'])] },
            { tag: 'img', attrs: { ref: 1, remote: false, alt: '内嵌商品图', width: '600', style: 'display:block;width:100%;height:auto' } },
            ...Array.from({ length: 14 }, (_, i) => ({ tag: 'p', attrs: {}, children: ['正文段落 ' + (i + 1) + '。'.repeat(30)] })),
            { tag: 'img', attrs: { ref: 2, remote: true, alt: '页脚图', width: '600', height: '80' } },
            { tag: 'p', attrs: { class: 'fixed', style: 'position:fixed;top:0;left:0;z-index:9;background-image:url(https://tracker.example/p.gif)' }, children: ['遮挡测试'] },
            { tag: 'script', attrs: {}, children: ['alert(1)'] },
            { tag: 'a', attrs: { href: 'javascript:alert(1)' }, children: ['不安全链接'] }] }],
        css: `body { margin: 0 0 12px }
          .tracker { width: 1px; height: 1px }
          .transparent { opacity: 0 }
          .wrap { padding: 16px }
          h1 { color: #1f3a5f; font-size: 24px; margin: 16px 0 8px }
          .btn { display: inline-block; padding: 12px 24px; background-color: #e2725b; color: #fff; border-radius: 8px; text-decoration: none; font-weight: bold }
          .grid { width: 100% }
          .grid td, .grid th { border-bottom: 1px solid #d8dee9; text-align: left }
          .mail-subject { color: #ff0000 }
          @import url(https://tracker.example/x.css);
          .leak { background-image: url(https://tracker.example/p.gif) }
          @font-face { font-family: Spy; src: url(https://tracker.example/font.woff2) }
          @media (prefers-color-scheme: dark) { .wrap { background-color: #000 } }
          @media only screen and (max-width: 480px) { .wrap { padding: 8px } }`,
      };
      const other = { nodes: [{ tag: 'h1', attrs: {}, children: ['第二封标题'] },
        { tag: 'img', attrs: { ref: 0, remote: true, alt: '第二封图片' } }], css: '' };
      const open = async (viewport, platform = 'android') => {
        const page = await browser.newPage(viewport);
        page.setDefaultTimeout(8000);
        const errors = [], outside = [];
        page.on('pageerror', e => errors.push(e.message));
        const origin = platform === 'windows' ? 'https://foldmail.invalid' : 'https://appassets.androidplatform.net';
        const home = platform === 'macos' ? pathToFileURL(path.resolve('public/index.html')).href : origin + '/index.html';
        await page.route('**/*', route => {
          const url = new URL(route.request().url());
          if (platform === 'macos' && url.protocol === 'file:') return route.continue();
          if (platform === 'macos' || url.origin !== origin) {
            outside.push(url.href);
            return route.abort();
          }
          return route.fulfill({ path: path.join('public', url.pathname) });
        });
        await page.addInitScript(bridge, { platform,
          session: { accounts: [account], pages: [{ messages: [rich, second, plain], hasMore: false }] },
          rich: { mails: { rich: mail, second: other } } });
        await page.goto(home);
        await page.locator('#rows .row-main').first().waitFor();
        return { page, errors, outside };
      };

      const { page: phone, errors, outside } = await open({ viewport: { width: 360, height: 740 }, isMobile: true, hasTouch: true });
      const calls = (method) => phone.evaluate(name => window.__bridge.calls.filter(c => c.method === name).map(c => c.data), method);
      const images = () => calls('mailImage');
      const rowOf = text => phone.locator('.row-main .subject').filter({ hasText: new RegExp('^' + text + '$') });
      const ready = () => phone.waitForFunction(() => {
        const host = document.querySelector('.mail-rich');
        return !!host && !host.hidden && !!host.shadowRoot;
      });
      await phone.evaluate(() => {
        const picture = (w, h, from, to, label) => {
          const canvas = document.createElement('canvas');
          canvas.width = w;
          canvas.height = h;
          const g = canvas.getContext('2d');
          const gradient = g.createLinearGradient(0, 0, w, h);
          gradient.addColorStop(0, from);
          gradient.addColorStop(1, to);
          g.fillStyle = gradient;
          g.fillRect(0, 0, w, h);
          g.fillStyle = 'rgba(255,255,255,.92)';
          g.font = '600 ' + Math.round(h / 3) + 'px sans-serif';
          g.textBaseline = 'middle';
          g.fillText(label, w / 12, h / 2);
          return canvas.toDataURL('image/png');
        };
        Object.assign(window.__bridge.rich.images, {
          'rich:0': picture(600, 200, '#1f3a5f', '#e2725b', 'SPRING'),
          'rich:1': picture(600, 120, '#3faa78', '#a977d9', 'NEW IN'),
          'rich:2': picture(600, 80, '#5b8def', '#2fa3b5', 'FOOTER'),
          // An SVG is not a bitmap: the page must not load it.
          'second:0': 'data:image/svg+xml;base64,PHN2Zy8+',
        });
      });

      // Auto-selection reads nothing. Opening shows the text body first, and the rich body replaces it when it arrives.
      assert.deepEqual(await calls('mailContent'), []);
      await holdReplies(phone);
      await rowOf('春季上新').click();
      assert.match(await phone.locator('.mail-body').innerText(), /本周有二十款新品上架/);
      assert.ok(await phone.locator('.mail-rich').isHidden());
      await releaseReplies(phone);
      await ready();
      assert.equal(await phone.locator('.mail-body > *').count(), 1);

      // The sender's layout is restored: classes, colours, sizes, the button, the table and the phone media query.
      const look = await phone.evaluate(() => {
        const root = document.querySelector('.mail-rich').shadowRoot;
        const style = (selector, property) => getComputedStyle(root.querySelector(selector)).getPropertyValue(property);
        return {
          title: root.querySelector('h1').textContent,
          titleColor: style('h1', 'color'), titleSize: style('h1', 'font-size'), margin: style('.fm-rich', 'margin-bottom'),
          wrapPadding: style('.wrap', 'padding-top'), wrapColor: style('.wrap', 'background-color'),
          buttonColor: style('.btn', 'background-color'), buttonPadding: style('.btn', 'padding-top'), buttonDisplay: style('.btn', 'display'),
          headColor: style('.grid th', 'background-color'), headText: style('.grid th', 'color'),
          cellPadding: style('.grid td', 'padding-top'), cellBorder: style('.grid td', 'border-bottom-color'),
          fixed: style('.fixed', 'position'), fixedZ: style('.fixed', 'z-index'), fixedImage: style('.fixed', 'background-image'),
          links: root.querySelectorAll('[role="link"]').length,
          foreign: root.querySelectorAll('script, iframe, object, embed, form, style, link').length,
          text: root.textContent,
          width: root.querySelector('.wrap img').getBoundingClientRect().width,
          subject: getComputedStyle(document.querySelector('.mail-subject')).color,
          markup: document.documentElement.outerHTML,
        };
      });
      assert.equal(look.title, '春季上新');
      assert.equal(look.titleColor, 'rgb(31, 58, 95)');
      assert.equal(look.titleSize, '24px');
      assert.equal(look.margin, '12px');
      assert.equal(look.wrapPadding, '8px');
      assert.equal(look.wrapColor, 'rgb(244, 247, 251)');
      assert.equal(look.buttonColor, 'rgb(226, 114, 91)');
      assert.equal(look.buttonPadding, '12px');
      assert.equal(look.buttonDisplay, 'inline-block');
      assert.equal(look.headColor, 'rgb(31, 58, 95)');
      assert.equal(look.headText, 'rgb(255, 255, 255)');
      assert.equal(look.cellPadding, '8px');
      assert.equal(look.cellBorder, 'rgb(216, 222, 233)');
      // Nothing may cover the app, load an address, run a script or reach the page outside the shadow root.
      assert.equal(look.fixed, 'static');
      assert.equal(look.fixedZ, 'auto');
      assert.equal(look.fixedImage, 'none');
      assert.equal(look.links, 1);
      assert.equal(look.foreign, 0);
      assert.doesNotMatch(look.text, /alert\(1\)/);
      assert.doesNotMatch(look.markup, /tracker\.example|alert\(1\)/);
      assert.notEqual(look.subject, 'rgb(255, 0, 0)');
      assert.ok(look.width <= 324);
      assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth &&
        document.getElementById('reader').scrollWidth <= document.getElementById('reader').clientWidth));

      // Only the images in view are read, by number, and nothing is read on the list page.
      await phone.waitForFunction(() => [...document.querySelector('.mail-rich').shadowRoot.querySelectorAll('.wrap img')].slice(0, 2)
        .every(img => img.complete && img.naturalWidth === 600));
      assert.deepEqual(await images(), [
        { accountId: 'real', id: 'rich', view: 'v1', ref: 0, manual: false },
        { accountId: 'real', id: 'rich', view: 'v1', ref: 1, manual: false },
      ]);
      assert.deepEqual(await phone.evaluate(() => [...document.querySelector('.mail-rich').shadowRoot.querySelectorAll('.wrap img')]
        .map(img => [img.alt, img.getAttribute('src')?.slice(0, 22) || null])),
      [['春季上新横幅', 'data:image/png;base64,'], ['内嵌商品图', 'data:image/png;base64,'], ['页脚图', null]]);
      if (process.env.CI) await phone.screenshot({ path: 'android-rich-mail-update.png' });

      // A link is confirmed first; cancelling leaves nothing behind and the link can be tried again.
      await phone.locator('.mail-rich .btn').click();
      assert.match(await phone.locator('#linkDialog').innerText(), /shop\.example/);
      await phone.locator('#linkDialog').getByText('取消').click();
      assert.deepEqual(await calls('openMailLink'), []);
      await phone.locator('.mail-rich .btn').click();
      await phone.locator('#linkDialog').getByText('在浏览器中打开').click();
      assert.deepEqual(await calls('openMailLink'), [{ id: 'rich', accountId: 'real', url: 'https://shop.example/new' }]);

      // No request for the hidden pixel or for images below the fold before scrolling.
      assert.equal((await images()).length, 2);
      await phone.locator('#reader').evaluate(el => { el.scrollTop = el.scrollHeight; });
      await phone.waitForFunction(() => window.__bridge.calls.filter(c => c.method === 'mailImage').length === 3);
      assert.deepEqual((await images())[2], { accountId: 'real', id: 'rich', view: 'v1', ref: 2, manual: false });

      // Returning to the list invalidates queued requests, including after a visibility change.
      await phone.locator('#backBtn').click();
      assert.deepEqual(await calls('closeMailContent'), [{ view: 'v1' }]);
      await phone.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
      assert.equal((await images()).length, 3);
      // A plain letter keeps its text body.
      await rowOf('纯文本').click();
      await phone.locator('.mail-rich').waitFor({ state: 'detached' });
      assert.deepEqual((await calls('mailContent')).at(-1), { accountId: 'real', id: 'plain' });
      assert.match(await phone.locator('.mail-body').innerText(), /只有文字/);

      // An answer for a letter the user has left never enters the current body.
      await phone.locator('#backBtn').click();
      await holdReplies(phone);
      await rowOf('春季上新').click();
      await phone.locator('#backBtn').click();
      await rowOf('第二封').click();
      await releaseReplies(phone);
      await phone.waitForFunction(() => document.querySelector('.mail-rich')?.shadowRoot?.textContent.includes('第二封标题'));
      assert.doesNotMatch(await phone.evaluate(() => document.querySelector('.mail-rich').shadowRoot.textContent), /春季上新|二十款/);
      await phone.waitForFunction(() => window.__bridge.calls.some(c => c.method === 'mailImage' && c.data.id === 'second'));
      assert.equal(await phone.evaluate(() => document.querySelector('.mail-rich').shadowRoot.querySelector('img').getAttribute('src')), null);
      assert.equal(await phone.evaluate(() => document.querySelector('.mail-rich').shadowRoot.querySelector('img').alt), '第二封图片');

      // A blank response or a decode error must not leave a permanent empty placeholder.
      const retry = phone.locator('.mail-rich').getByRole('button', { name: '重试图片' });
      await retry.waitFor({ state: 'visible' });
      await phone.evaluate(() => { window.__bridge.rich.images['second:0'] = 'data:image/png;base64,AAAA'; });
      await retry.click();
      await phone.waitForFunction(() => document.querySelector('.mail-rich')?.shadowRoot
        ?.querySelector('.fm-bar')?.innerText.includes('解码'));
      await phone.evaluate(() => { window.__bridge.rich.images['second:0'] = window.__bridge.rich.images['rich:1']; });
      await retry.click();
      await phone.waitForFunction(() => document.querySelector('.mail-rich')?.shadowRoot?.querySelector('img')?.naturalWidth === 600);
      await retry.waitFor({ state: 'hidden' });
      assert.equal((await images()).filter(i => i.id === 'second').length, 3);

      // A temporarily collapsed layout can become visible without a user scroll.
      await phone.locator('#backBtn').click();
      await phone.evaluate(() => {
        const data = window.__bridge.rich;
        data.mails.second.nodes.push({ tag: 'div', attrs: { class: 'collapsed', style: 'display:none' },
          children: [{ tag: 'img', attrs: { ref: 1, remote: true, width: '90', height: '40' } }] });
        data.images['second:1'] = { dataUrl: '', reason: 'address' };
      });
      await rowOf('第二封').click();
      await phone.waitForFunction(() => document.querySelector('.mail-rich')?.shadowRoot?.querySelector('img')?.naturalWidth === 600);
      assert.equal((await images()).filter(i => i.id === 'second' && i.ref === 1).length, 0);
      await phone.locator('.mail-rich .collapsed').evaluate(el => { el.style.display = 'block'; });
      await retry.waitFor({ state: 'visible' });
      assert.match(await phone.locator('.mail-rich .fm-bar').innerText(), /代理/);
      if (process.env.CI) await phone.screenshot({ path: 'android-image-retry-update.png' });
      await phone.evaluate(() => { window.__bridge.rich.images['second:1'] = window.__bridge.rich.images['rich:1']; });
      await retry.click();
      await phone.waitForFunction(() => document.querySelector('.mail-rich')?.shadowRoot?.querySelector('.collapsed img')?.naturalWidth === 600);
      assert.deepEqual((await images()).filter(i => i.id === 'second').map(i => i.ref), [0, 0, 0, 0, 1, 1]);

      // A failed read keeps the text body.
      const seen = (await images()).length;
      await phone.locator('#backBtn').click();
      await phone.evaluate(() => { window.__bridge.rich.error = '模拟读取失败'; });
      await rowOf('春季上新').click();
      await phone.locator('.mail-rich').waitFor({ state: 'detached' });
      assert.match(await phone.locator('.mail-body').innerText(), /本周有二十款新品上架/);
      assert.equal((await images()).length, seen);
      await phone.evaluate(() => { window.__bridge.rich.error = ''; });

      // Settings: on by default, stored by the app, and explained where the cost is.
      const settings = phone.locator('#updateSettings');
      const toggle = settings.locator('#fm-auto-images');
      const openSettings = async () => {
        await phone.locator('#menuBtn').click();
        await phone.locator('#settingsBtn').click();
        await settings.waitFor({ state: 'visible' });
      };
      await phone.locator('#backBtn').click();
      await openSettings();
      assert.ok(await toggle.isChecked());
      assert.match(await settings.innerText(), /IP 地址[\s\S]*阅读时间/);
      assert.deepEqual(await calls('imageSettings'), [{}]);
      const settled = (checked) => phone.waitForFunction(value => {
        const box = document.querySelector('#fm-auto-images');
        return !!box && box.checked === value && !box.disabled;
      }, checked);
      await toggle.click();
      await settled(false);
      assert.deepEqual(await calls('setImageSettings'), [{ autoImages: false }]);
      assert.equal(await phone.evaluate(() => window.__bridge.rich.autoImages), false);
      await settings.getByRole('button', { name: '关闭' }).click();
      await openSettings();
      assert.ok(!(await toggle.isChecked()));

      // A setting that could not be saved changes nothing.
      await phone.evaluate(() => { window.__bridge.rich.saveError = '模拟保存失败'; });
      await toggle.click();
      await phone.waitForFunction(() => /模拟保存失败/.test(document.querySelector('#updateSettings .fm-update-images .fm-error')?.textContent || ''));
      assert.ok(!(await toggle.isChecked()));
      await phone.evaluate(() => { window.__bridge.rich.saveError = ''; });
      await settings.getByRole('button', { name: '关闭' }).click();

      // With automatic loading off, the embedded image is still read and the external ones wait for this letter only.
      const before = (await images()).length;
      await rowOf('春季上新').click();
      await phone.waitForFunction(n => window.__bridge.calls.filter(c => c.method === 'mailImage').length === n + 1, before);
      const bar = phone.locator('.mail-rich .fm-bar');
      await bar.waitFor({ state: 'visible' });
      assert.match(await bar.innerText(), /2 张外部图片未显示/);
      assert.deepEqual((await images()).at(-1), { accountId: 'real', id: 'rich', view: 'v1', ref: 1, manual: false });
      await phone.evaluate(() => { window.__bridge.rich.images['rich:0'] = { dataUrl: '', reason: 'network' }; });
      await bar.getByRole('button', { name: '显示图片' }).click();
      await phone.waitForFunction(n => window.__bridge.calls.filter(c => c.method === 'mailImage').length === n + 2, before);
      assert.deepEqual((await images()).at(-1), { accountId: 'real', id: 'rich', view: 'v1', ref: 0, manual: true });
      await retry.waitFor({ state: 'visible' });
      await phone.evaluate(() => { window.__bridge.rich.images['rich:0'] = window.__bridge.rich.images['rich:1']; });
      await retry.click();
      await retry.waitFor({ state: 'hidden' });
      assert.deepEqual((await images()).at(-1), { accountId: 'real', id: 'rich', view: 'v1', ref: 0, manual: true });
      assert.ok(await bar.isHidden());

      // Manual consent ends with this reading. Reopening still blocks external images.
      await phone.locator('#backBtn').click();
      await rowOf('春季上新').click();
      await bar.waitFor({ state: 'visible' });
      assert.equal((await images()).filter(i => i.manual).length, 2);
      // Switching the setting back on takes effect for the next letter.
      await phone.locator('#backBtn').click();
      await openSettings();
      await toggle.click();
      await settled(true);
      assert.equal(await phone.evaluate(() => window.__bridge.rich.autoImages), true);
      await settings.getByRole('button', { name: '关闭' }).click();
      await rowOf('第二封').click();
      await phone.waitForFunction(() => window.__bridge.calls.some(c => c.method === 'mailImage' &&
        c.data.id === 'second' && c.data.manual === false));
      assert.deepEqual(outside, []);
      assert.deepEqual(errors, []);
      await phone.close();

      // A wide window shows the auto-selected letter in the reader, but the user has not opened it.
      const { page: wide, errors: wideErrors, outside: wideOutside } = await open({ viewport: { width: 1280, height: 800 } });
      assert.ok(await wide.locator('#mail').isVisible());
      assert.deepEqual(await wide.evaluate(() => window.__bridge.calls.filter(c => c.method === 'mailContent')), []);
      await wide.locator('.row-main').filter({ hasText: '春季上新' }).click();
      await wide.waitForFunction(() => document.querySelector('.mail-rich')?.shadowRoot);
      const wideCalls = await wide.evaluate(() => window.__bridge.calls.filter(c => c.method === 'mailImage').map(c => c.data));
      assert.ok(wideCalls.length >= 1);
      assert.ok(wideCalls.every(c => c.id === 'rich' && c.manual === false));
      assert.deepEqual(wideErrors, []);
      assert.deepEqual(wideOutside, []);
      await wide.close();

      // A full-width middle column must leave both labels readable, even with tiny data cells.
      for (const [platform, width] of [['windows', 1280], ['macos', 1366], ['android', 320]]) {
        const { page, errors, outside } = await open({ viewport: { width, height: 800 } }, platform);
        await page.evaluate(() => {
          const cell = (tag, text, attrs = {}) => ({ tag, attrs, children: [text] });
          const table = tag => ({ tag: 'table', attrs: { width: '100%', cellpadding: '4' }, children: [
            { tag: 'tr', children: [cell(tag, 'Status'), cell(tag, 'Job', { width: '100%' }), cell(tag, 'Annotations')] },
            { tag: 'tr', children: [cell('td', '!'), cell('td', 'Package / mobile'), cell('td', '3')] },
          ] });
          window.__bridge.rich.mails.rich = { css: 'td,th {font-size:14px;text-align:left}', nodes: [
            table('th'), table('td'),
            { tag: 'table', children: [{ tag: 'tr', children: [
              cell('td', '3 notes', { nowrap: '' }), cell('td', 'X'.repeat(240))] }] },
          ] };
        });
        await page.locator('#rows .row-main').first().click();
        const body = page.locator('.mail-rich .fm-content');
        await body.waitFor();
        const layout = await body.evaluate(box => {
          const lines = cell => {
            const range = document.createRange();
            range.selectNodeContents(cell);
            return range.getClientRects().length;
          };
          const tables = [...box.querySelectorAll('table')];
          return {
            lines: tables.slice(0, 2).map(table => [...table.rows[0].cells].map(lines)),
            nowrap: getComputedStyle(tables[2].rows[0].cells[0]).whiteSpace,
            tokenLines: lines(tables[2].rows[0].cells[1]),
            zoom: getComputedStyle(box.querySelector('.fm-rich')).zoom,
            overflow: box.scrollWidth - box.clientWidth,
          };
        });
        if (process.env.CI) await body.screenshot({ path: platform + '-columns-update.png' });
        assert.deepEqual(layout.lines, [[1, 1, 1], [1, 1, 1]], platform + ' ' + JSON.stringify(layout));
        assert.equal(layout.nowrap, 'nowrap');
        assert.equal(layout.zoom, '1');
        assert.ok(layout.tokenLines > 1 && layout.overflow <= 1);
        assert.deepEqual([errors, outside], [[], []]);
        await page.close();
      }

      for (const platform of ['macos', 'windows']) {
        const { page: desktop, errors, outside } = await open({ viewport: { width: 1366, height: 860 } }, platform);
        const requests = () => desktop.evaluate(() => window.__bridge.calls.filter(c => c.method === 'mailImage').map(c => c.data));
        assert.equal(await desktop.evaluate(() => window.foldmailPlatform), platform);
        assert.deepEqual(await requests(), []);
        assert.equal(await desktop.locator('.mail-rich').count(), 0);
        await desktop.evaluate(() => {
          const bitmap = document.createElement('canvas');
          bitmap.width = 600;
          bitmap.height = 180;
          const g = bitmap.getContext('2d');
          g.fillStyle = '#1f3a5f';
          g.fillRect(0, 0, 600, 180);
          g.fillStyle = '#f8ead6';
          g.font = 'bold 52px sans-serif';
          g.fillText('SPRING', 40, 110);
          window.__bridge.rich.images['rich:0'] = bitmap.toDataURL();
          g.fillStyle = '#387268';
          g.fillRect(0, 0, 600, 180);
          g.fillStyle = '#fff';
          g.fillText('NEW IN', 40, 110);
          window.__bridge.rich.images['rich:1'] = bitmap.toDataURL();
          window.__bridge.rich.mails.rich.nodes.push({ tag: 'table',
            attrs: { width: '720', cellpadding: '0', cellspacing: '0' }, children: [
              { tag: 'tr', attrs: {}, children: [{ tag: 'td', attrs: { width: '720' }, children: [
                { tag: 'div', attrs: { style: 'width:720px' }, children: ['固定宽度账单'] }] }] }] });
        });
        await desktop.locator('#rows .row-main').first().click();
        await desktop.waitForFunction(() => document.querySelector('.mail-rich')?.shadowRoot?.querySelector('.wrap img')?.naturalWidth === 600);
        assert.equal(await desktop.locator('.mail-rich h1').evaluate(el => getComputedStyle(el).color), 'rgb(31, 58, 95)');
        // A fixed-width letter shrinks to the reading column instead of being clipped on the right.
        const fit = await desktop.evaluate(() => {
          const root = document.querySelector('.mail-rich').shadowRoot;
          const box = root.querySelector('.fm-content');
          return { client: box.clientWidth, scroll: box.scrollWidth,
            width: root.querySelector('table[width="720"]').getBoundingClientRect().width };
        });
        assert.ok(fit.width <= fit.client && fit.scroll <= fit.client);
        assert.ok((await requests()).every(row => row.ref < 2 && !row.manual));
        if (process.env.CI) await desktop.screenshot({ path: platform + '-rich-mail-update.png' });
        await desktop.locator('#settingsBtn').click();
        const toggle = desktop.locator('#fm-auto-images');
        assert.ok(await toggle.isChecked());
        await toggle.click();
        await desktop.waitForFunction(() => !window.__bridge.rich.autoImages);
        await desktop.locator('#updateSettings').getByRole('button', { name: '关闭' }).click();
        await desktop.locator('#rows .row-main').first().press('ArrowDown');
        const show = desktop.locator('.mail-rich').getByRole('button', { name: '显示图片' });
        await show.waitFor({ state: 'visible' });
        assert.equal((await requests()).filter(row => row.id === 'second').length, 0);
        await show.click();
        await desktop.locator('.mail-rich').getByRole('button', { name: '重试图片' }).waitFor();
        assert.equal((await requests()).at(-1).manual, true);
        await desktop.locator('#search').fill('春季');
        await desktop.locator('.mail-rich').waitFor({ state: 'detached' });
        assert.deepEqual(errors, []);
        assert.deepEqual(outside, []);
        await desktop.close();
      }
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
    // Each native platform stores a single set of receiving preferences, separate from foreground polling.
    for (const [platform, open] of [['macos', openDesktop], ['windows', openWindows], ['android', openPhone]]) {
      const client = await open();
      const app = client.page || client.phone;
      const mobile = platform === 'android';
      if (mobile) await app.setViewportSize({ width: 320, height: 568 });
      const settings = app.locator('#updateSettings');
      const background = settings.getByRole('checkbox', { name: '后台收信', exact: true });
      const frequency = settings.getByRole('combobox', { name: '后台收信频率' });
      const notifications = settings.getByRole('checkbox', { name: '新邮件通知', exact: true });
      const ready = () => settings.getByRole('checkbox', { name: '后台收信', disabled: false }).waitFor();
      const calls = method => app.evaluate(name => window.__bridge.calls.filter(c => c.method === name).map(c => c.data), method);
      const reopen = async () => {
        await settings.getByRole('button', { name: '关闭' }).click();
        await settings.waitFor({ state: 'detached' });
        await app.locator('#welcomeSettings').click();
      };
      await app.locator('#welcomeSettings').click();
      await ready();
      assert.deepEqual(await calls('receiveSettings'), [{}]);
      assert.ok(!await background.isChecked() && !await notifications.isChecked());
      assert.ok(await notifications.isEnabled() && await frequency.isDisabled());
      assert.equal(await frequency.inputValue(), '15');
      assert.deepEqual(await frequency.evaluate(el => Array.from(el.options, o => Number(o.value))),
        mobile ? [15, 30, 60] : [5, 15, 30, 60]);
      if (mobile) {
        assert.ok(await settings.locator('.fm-panel').evaluate(el => el.scrollWidth <= el.clientWidth));
        for (const box of [background, notifications]) {
          assert.ok(await box.evaluate(el => el.labels[0].getBoundingClientRect().height >= 44));
        }
        assert.ok((await frequency.boundingBox()).height >= 44);
      }

      // Explanatory text is safe to tap. A slow save locks only the receiving controls.
      await settings.getByText('保存在本机的邮箱').click();
      assert.deepEqual(await calls('setReceiveSettings'), []);
      await holdReplies(app);
      await background.press('Space');
      for (const control of [background, frequency, notifications]) assert.ok(await control.isDisabled());
      await notifications.evaluate(el => el.click());
      await releaseReplies(app);
      await ready();
      assert.ok(await background.evaluate(el => document.activeElement === el));
      assert.deepEqual(await calls('setReceiveSettings'), [{ background: true, interval: 15, notifications: false }]);
      const interval = mobile ? 30 : 5;
      await frequency.selectOption(String(interval));
      await ready();
      assert.deepEqual((await calls('setReceiveSettings')).at(-1), { background: true, interval, notifications: false });

      // Permission denial rolls back the notification switch alone.
      await app.evaluate(() => { window.__bridge.denyNotifications = true; });
      await notifications.click();
      const denied = settings.getByRole('alert').filter({ hasText: '未获系统通知权限，请在系统设置中允许通知。' });
      await denied.waitFor();
      assert.ok(!await notifications.isChecked() && await background.isChecked());
      assert.equal(await frequency.inputValue(), String(interval));
      if (process.env.CI) await settings.screenshot({ path: platform + '-receiving-update.png' });

      // Notifications also work without background polling. Reopening cannot bypass a pending write.
      await background.uncheck();
      await ready();
      assert.ok(await frequency.isDisabled());
      await app.evaluate(() => { window.__bridge.denyNotifications = false; });
      await holdReplies(app);
      await notifications.click();
      await reopen();
      assert.ok(await background.isDisabled() && await notifications.isDisabled());
      await releaseReplies(app);
      await ready();
      assert.deepEqual((await calls('setReceiveSettings')).at(-1), { background: false, interval, notifications: true });
      await reopen();
      await ready();
      assert.ok(await notifications.isChecked() && !await background.isChecked());
      assert.ok(await denied.isHidden());
      assert.equal(await frequency.inputValue(), String(interval));
      await background.check();
      await ready();
      assert.equal(await frequency.inputValue(), String(interval));
      assert.deepEqual((await calls('setReceiveSettings')).at(-1), { background: true, interval, notifications: true });
      await notifications.uncheck();
      await ready();
      assert.deepEqual((await calls('setReceiveSettings')).at(-1), { background: true, interval, notifications: false });
      assert.deepEqual(await calls('autoReceive'), []);
      assert.deepEqual(client.pageErrors || client.errors, []);
      assert.deepEqual(client.outside || [], []);
      await app.close();
    }

    await require('./transfer-browser.cjs')({ openDesktop, openWindows, openPhone });

    {
      const { page: app, pageErrors, outside, calls } = await openWindows();
      await app.evaluate(() => {
        const filename = 'Foldmail-0.3.5-Windows-x64-Setup.exe';
        Object.assign(window.__bridge.updates.check, { filename, size: 12582912 });
        Object.assign(window.__bridge.updates, { version: '0.3.4', channel: 'preview', prerelease: false,
          download: { status: 'saved', filename, location: '下载目录' } });
      });
      const settings = app.locator('#updateSettings');
      const action = name => settings.getByRole('button', { name, exact: true });
      await app.locator('#welcomeSettings').click();
      await action('检查更新').click();
      await action('下载更新').click();
      await shown(app, /25%/);
      assert.match(await settings.innerText(), /3\.0 MB.*12\.0 MB/);
      assert.ok(await action('正式版').isDisabled());
      assert.equal(await action('下载更新').count(), 0);
      if (process.env.CI) await settings.screenshot({ path: 'windows-downloading-update.png' });
      await action('关闭').click();
      await settings.waitFor({ state: 'detached' });
      await app.locator('#welcomeSettings').click();
      await shown(app, /25%/);
      await action('前往 GitHub 发布页').click();
      await action('取消下载').click();
      await shown(app, /已取消下载/);
      assert.deepEqual((await calls()).filter(c => c.method === 'cancelDownload').map(c => c.data), [{ id: 1 }]);
      assert.deepEqual((await calls()).filter(c => c.method === 'openReleases').map(c => c.data), [{}]);
      await app.evaluate(() => { window.__bridge.updates.stalled = true; });
      await action('重试').click();
      await shown(app, /下载超时/);
      await app.evaluate(() => { Object.assign(window.__bridge.updates, { stalled: false, finish: true }); });
      await action('重试').click();
      await shown(app, /下载完成/);
      assert.match(await settings.innerText(), /Windows-x64-Setup\.exe/);
      assert.match(await settings.innerText(), /点击「立即安装」启动安装程序。启动成功后，Foldmail 会自动退出/);
      assert.equal((await calls()).filter(c => c.method === 'downloadUpdate').length, 3);
      // Downloading alone never closes the app; the user chooses when to start the installer.
      assert.equal((await calls()).filter(c => c.method === 'installUpdate').length, 0);
      const result = value => app.evaluate(reply => { window.__bridge.updates.install = reply; }, value);
      await result({ status: 'unavailable', code: 5 });
      await action('立即安装').click();
      await shown(app, /Windows 错误码 5/);
      assert.doesNotMatch(await settings.innerText(), /正在打开系统安装器|Foldmail 将退出/);
      await action('定位安装包').click();
      await shown(app, /已在资源管理器中选中安装包/);
      assert.deepEqual((await calls()).filter(c => c.method === 'revealUpdate').map(c => c.data), [{}]);
      await result({ status: 'cancelled' });
      await action('立即安装').click();
      await shown(app, /已取消安装/);
      assert.doesNotMatch(await settings.innerText(), /错误码|安装失败/);
      await result({ status: 'unavailable', code: 32 });
      await action('立即安装').click();
      await shown(app, /Windows 错误码 32/);
      await result({ status: 'draftUnknown' });
      await action('重试').click();
      await shown(app, /无法确认邮件编辑状态/);
      assert.equal(await action('定位安装包').count(), 1);
      await result({ status: 'invalid' });
      await action('重试').click();
      await shown(app, /安装包已失效/);
      assert.equal(await action('定位安装包').count(), 0);
      assert.equal(await action('立即安装').count(), 0);
      assert.deepEqual((await calls()).filter(c => c.method === 'installUpdate').map(c => c.data), [{}, {}, {}, {}, {}]);
      assert.equal((await calls()).filter(c => c.method === 'downloadUpdate').length, 3);
      assert.deepEqual([pageErrors, outside], [[], []]);
      await app.close();
    }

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

      await app.locator('#welcomeSettings').click();
      await app.locator('#updateSettings').getByRole('button', { name: '检查更新' }).click();
      await shown(app, /发现新版本/);
      await app.keyboard.press('Escape');
      await app.locator('#updateSettings').waitFor({ state: 'detached' });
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

      // The settings window is shared with macOS and Android; checking for updates stays inside the app.
      const settings = app.locator('#updateSettings');
      await dialog.getByRole('button', { name: '关闭' }).click();
      await dialog.waitFor({ state: 'hidden' });
      await app.evaluate(() => window.foldmailMenu('settings'));
      await settings.waitFor({ state: 'visible' });
      assert.match(await settings.innerText(), /版本 0\.3\.4-beta\.2 · 预发布版/);
      await settings.getByRole('button', { name: '检查更新', exact: true }).click();
      await settings.getByRole('button', { name: '下载更新' }).waitFor();
      await settings.getByRole('button', { name: '关闭' }).click();
      await settings.waitFor({ state: 'hidden' });
      assert.deepEqual(outside, []);
      assert.deepEqual(pageErrors, []);
      await app.close();
    }

    // Windows Gmail: the same default entry and fallback, in Windows wording only.
    {
      const { page: app, dialog, pageErrors, outside, calls } = await openWindows();
      await app.locator('#welcome').waitFor({ state: 'visible' });
      await app.locator('#welcome [data-provider="gmail"]').click();
      assert.match(await dialog.innerText(), /默认浏览器/);
      await noMacCopy(dialog);
      await gmailEntry(app, dialog);
      await noMacCopy(dialog);
      await dialog.getByRole('button', { name: '使用 Google 继续' }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.deepEqual((await calls()).filter(c => c.method === 'oauth').at(-1).data, { provider: 'gmail', remember: false });

      await app.locator('#addBtn').click();
      await dialog.locator('.fm-choice').filter({ hasText: 'Gmail' }).click();
      await dialog.getByRole('button', { name: '使用 Google 应用专用密码' }).click();
      await dialog.locator('input[type="email"]').fill('other@gmail.com');
      await dialog.locator('input[type="password"]').fill('app-password');
      await dialog.getByRole('button', { name: '连接邮箱', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.deepEqual((await calls()).filter(c => c.method === 'connect').map(c => c.data),
        [{ provider: 'gmail', email: 'other@gmail.com', password: 'app-password', remember: true }]);
      assert.deepEqual(pageErrors, []);
      assert.deepEqual(outside, []);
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
      // Desktop bridge moveMessage from spam -> inbox.
      await app.locator('[data-acc-toggle="real"]').click();
      await app.locator('#acc-folders-real [data-account-folder="spam"]').click();
      await app.locator('#mail [data-mail-action="not_spam"]').click();
      const moveCall = (await calls()).find(c => c.method === 'moveMessage');
      assert.deepEqual(moveCall.data, { accountId: 'real', id: 'remote-spam-real', action: 'not_spam' });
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
          '/api/connect': { account: { id: 'gmail-test', provider: 'gmail', email: 'me@gmail.com', remembered: false, lastSync: '' } },
        };
        if (url.pathname === '/api/send' || url.pathname === '/api/connect') requests.push(request.postDataJSON());
        return route.fulfill({ json: replies[url.pathname] });
      }
      return route.fulfill({ path: path.join('public', url.pathname === '/' ? 'index.html' : url.pathname) });
    });
    await hosted.goto('http://localhost:8765/');
    assert.ok(await hosted.locator('#settingsBtn').isHidden());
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
    // A development browser has no built-in client: the app password and the custom Web client setup stay as they were.
    const setup = hosted.locator('.fm-dialog');
    await hosted.locator('#addBtn').click();
    await setup.locator('.fm-choice').filter({ hasText: 'Gmail' }).click();
    assert.match(await setup.innerText(), /GOOGLE_CLIENT_ID/);
    assert.equal(await setup.locator('input[type="password"]').count(), 0);
    await setup.getByRole('button', { name: '使用 Google 应用专用密码' }).click();
    assert.equal(await setup.locator('input[type="password"]').count(), 1);
    await setup.locator('input[type="email"]').fill('me@gmail.com');
    await setup.locator('input[type="password"]').fill('app-password');
    await setup.getByRole('button', { name: '连接邮箱', exact: true }).click();
    await setup.waitFor({ state: 'hidden' });
    assert.deepEqual(requests.at(-1), { provider: 'gmail', email: 'me@gmail.com', password: 'app-password', remember: false });
    assert.deepEqual(hostedErrors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
