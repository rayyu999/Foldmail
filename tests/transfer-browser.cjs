// Two isolated desktop pages exchange only a generated QR image. All native replies
// and mailboxes are synthetic. No peer or provider is contacted.
const assert = require('node:assert/strict');

function simulate(invitation) {
  const native = window.__bridge;
  const entries = [
    { id: 'e1', email: 'one@qq.com', provider: 'qq', method: 'password', credential: true },
    { id: 'e2', email: 'two@gmail.com', provider: 'gmail', method: 'oauth', credential: false },
    { id: 'e3', email: 'three@163.com', provider: '163', method: 'password', credential: true },
    { id: 'e4', email: 'four@icloud.com', provider: 'icloud', method: 'password', credential: false },
    { id: 'e5', email: 'five@outlook.com', provider: 'outlook', method: 'oauth', credential: false },
  ];
  let current, serial = 0, remember, attempt = 0;
  const set = (phase, fields) => current = { session: current.session, direction: current.direction, phase, ...fields };
  const connected = item => {
    const account = { id: 'new-' + item.id, provider: item.provider, email: item.email, remembered: remember };
    native.session.accounts.push(account);
    return { ...item, status: 'connected', account };
  };
  const actions = {
    transferInfo: () => ({ interfaces: window.foldmailPlatform === 'android' ? [] : ['192.168.2.1', '192.168.2.8'],
      canSend: native.session.accounts.length > 0 }),
    transferScan: ({ source }) => {
      if (source === 'camera') throw new Error('未授予相机权限，请选择图片。');
      return { invitation };
    },
    transferStart: data => {
      if (data.invitation && data.invitation !== invitation) throw new Error('邀请无效。');
      current = { session: 'pair-' + (++serial), direction: data.direction };
      const reply = !data.invitation ? set('inviting', { remaining: 120, invitation }) : set('connecting');
      if (native.delay) return new Promise(resolve => { native.release = () => resolve(reply); });
      return reply;
    },
    transferStatus: () => {
      if (native.expired) return set('error', { message: '邀请已过期。' });
      if (current.phase === 'connecting' || (current.phase === 'inviting' && native.paired)) {
        return set('verify', { code: '001238', remaining: 300 });
      }
      if (current.phase === 'waiting') {
        if (native.sent) return set('sent');
        if (current.direction === 'send') return set('choose', { items: entries, remaining: 280 });
        const items = entries.map(item => item.id === 'e4' ? { ...item, status: 'skipped' } : item);
        if (native.longList) {
          for (let i = 6; i <= 12; ++i) {
            items.push({ ...entries[1], id: 'e' + i, email: 'mailbox-with-a-long-address-' + i + '@gmail.com' });
          }
        }
        return set('preview', { capacity: 3, items, remaining: 275 });
      }
      if (current.phase === 'importing') {
        const items = [connected(entries[0]), { ...entries[1], status: 'login' },
          { ...entries[2], status: 'failed', message: '验证失败，请重新输入。' }, { ...entries[3], status: 'skipped' }];
        return set('results', { items, attempt: String(++attempt) });
      }
      return current;
    },
    transferConfirm: () => set('waiting'),
    transferOffer: () => { native.sent = true; return set('waiting'); },
    transferAccept: data => { remember = data.remember; return set('importing'); },
    transferCancelLogin: data => {
      if (native.login && data.session === current.session && data.attempt === current.attempt) {
        native.login.resolve(set('results', { items: current.items, message: '已取消授权。', attempt: String(++attempt) }));
        native.login = null;
      }
      return {};
    },
    transferLogin: ({ id, attempt: token }) => {
      if (token !== current.attempt) throw new Error('旧请求');
      if (native.hold) return new Promise((resolve, reject) => { native.login = { resolve, reject }; });
      return set('results', { attempt: String(++attempt), items: current.items.map(item => item.id === id ? connected(item) : item) });
    },
    transferCancel: () => ({}),
  };
  native.transfer = actions;
}

module.exports = async function verifyTransfer({ openDesktop, openWindows, openPhone }) {
  const invitation = 'FOLDMAIL1:192.168.2.8:12345:send:' + 'a'.repeat(64) + ':' + 'b'.repeat(64);
  const current = (page, phase) => page.locator('#transferDialog[data-phase="' + phase + '"]').waitFor();
  const calls = (page, method) => page.evaluate(key =>
    window.__bridge.calls.filter(c => c.method === key).map(c => c.data), method);
  const begin = async (page, fromWelcome) => {
    await page.locator(fromWelcome ? '#welcomeSettings' : '#settingsBtn').click();
    await page.getByRole('button', { name: '迁移邮箱', exact: true }).click();
    await current(page, 'direction');
  };
  const enter = async (page, direction) => {
    await page.locator('#transfer' + direction).click();
    await current(page, 'setup');
  };
  const item = (page, email) => page.locator('#transferDialog .fm-transfer-item').filter({ hasText: email });
  const checkPreviewLayout = async page => {
    const layout = await page.locator('#transferDialog').evaluate(dialog => {
      const panel = dialog.querySelector('.fm-transfer-body');
      const footer = dialog.querySelector('.fm-transfer-foot');
      const last = dialog.querySelector('.fm-transfer-item:last-child');
      const remember = dialog.querySelector('#transferRemember');
      const center = el => {
        const rect = el.getBoundingClientRect();
        return document.elementsFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      };
      const clear = () => [...footer.querySelectorAll('button')].every(button =>
        center(button).includes(button) && !center(button).some(el => panel.contains(el)));
      panel.scrollTop = 0;
      const clearAtStart = clear();
      panel.scrollTop = panel.scrollHeight;
      const boundary = panel.getBoundingClientRect().bottom;
      return {
        scrolled: panel.scrollTop > 0 && panel.scrollTop + panel.clientHeight >= panel.scrollHeight - 1,
        visibleEnd: last.getBoundingClientRect().bottom <= boundary + 1 &&
          remember.closest('.fm-remember').getBoundingClientRect().bottom <= boundary + 1 &&
          center(remember)[0] === remember,
        clear: clearAtStart && clear() && boundary <= footer.getBoundingClientRect().top + 1,
        fits: footer.getBoundingClientRect().bottom <= innerHeight && dialog.scrollWidth <= dialog.clientWidth &&
          panel.scrollWidth <= panel.clientWidth,
      };
    });
    assert.deepEqual(layout, { scrolled: true, visibleEnd: true, clear: true, fits: true });
  };
  const imageFile = buffer => ({ name: 'invitation.png', mimeType: 'image/png', buffer });
  const sender = await openDesktop({ accounts: [{ id: 'existing', email: 'one@qq.com', provider: 'qq', remembered: true }] });
  const mac = sender.page;
  await mac.evaluate(simulate, invitation);
  await begin(mac, false);
  await enter(mac, 'Send');
  await mac.locator('#transferAddress').selectOption('192.168.2.8');
  await mac.locator('#transferGenerate').click();
  await current(mac, 'inviting');
  assert.deepEqual(await calls(mac, 'transferStart'), [{ direction: 'send', address: '192.168.2.8' }]);
  const qr = await mac.locator('#transferQR').screenshot();
  assert.doesNotMatch(await mac.locator('#transferDialog').innerText(), /one@qq|FOLDMAIL1/);
  if (process.env.CI) await mac.locator('#transferDialog').screenshot({ path: 'transfer-invitation-update.png' });

  const receiver = await openWindows();
  const win = receiver.page;
  await win.evaluate(simulate, invitation);
  await begin(win, true);
  assert.ok(await win.locator('#transferSend').isDisabled());
  await enter(win, 'Receive');
  const file = win.locator('#transferFile');
  await file.setInputFiles(imageFile(Buffer.from('not an image')));
  await win.locator('#transferDialog [role=alert]').filter({ hasText: /图片/ }).waitFor();
  const oversized = Buffer.from(qr);
  oversized.writeUInt32BE(65535, 16);
  await file.setInputFiles(imageFile(oversized));
  await win.locator('#transferDialog [role=alert]').filter({ hasText: /尺寸过大/ }).waitFor();
  const draw = text => win.evaluate(async value => {
    const canvas = document.createElement('canvas');
    await window.Foldmail.transferQR.draw(canvas, value);
    return canvas.toDataURL().split(',')[1];
  }, text);
  await file.setInputFiles(imageFile(Buffer.from(await draw('https://example.invalid/'), 'base64')));
  await win.locator('#transferDialog [role=alert]').filter({ hasText: /迁移邀请/ }).waitFor();
  await file.setInputFiles(imageFile(Buffer.from(await draw(invitation.replace(':send:', ':receive:')), 'base64')));
  await win.locator('#transferDialog [role=alert]').filter({ hasText: /方向相同/ }).waitFor();
  assert.deepEqual(await calls(win, 'transferStart'), []);
  await file.setInputFiles(imageFile(qr));
  await current(win, 'verify');
  assert.deepEqual(await calls(win, 'transferStart'), [{ direction: 'receive', invitation, localAddress: '192.168.2.1' }]);
  await mac.evaluate(() => { window.__bridge.paired = true; });
  await current(mac, 'verify');
  for (const page of [mac, win]) {
    assert.equal(await page.locator('#transferCode').textContent(), '001238');
    assert.doesNotMatch(await page.locator('#transferDialog').innerText(), /@qq|@gmail/);
    assert.deepEqual(await calls(page, 'transferConfirm'), []);
    await page.locator('#transferConfirm').click();
    assert.deepEqual(await calls(page, 'transferConfirm'), [{ session: 'pair-1' }]);
  }
  await current(mac, 'choose');
  assert.ok(await mac.locator('#transferOffer').isDisabled());
  assert.equal(await mac.locator('[data-credential]:checked').count(), 0);
  assert.equal(await item(mac, 'two@gmail.com').locator('[data-credential]').count(), 0);
  assert.equal(await item(mac, 'four@icloud.com').locator('[data-credential]').count(), 0);
  const first = item(mac, 'one@qq.com');
  await first.locator('[data-select]').check();
  await first.locator('[data-credential]').check();
  await first.locator('[data-select]').uncheck();
  assert.ok(!await first.locator('[data-credential]').isChecked());
  await first.locator('[data-select]').check();
  await first.locator('[data-credential]').check();
  await item(mac, 'three@163.com').locator('[data-select]').check();
  const polls = (await calls(mac, 'transferStatus')).length;
  await mac.waitForFunction(count => window.__bridge.calls.filter(c => c.method === 'transferStatus').length > count, polls);
  assert.ok(await first.locator('[data-credential]').isChecked());
  await mac.locator('#transferOffer').click();
  await current(mac, 'sent');
  assert.deepEqual(await calls(mac, 'transferOffer'), [{ session: 'pair-1',
    items: [{ id: 'e1', credential: true }, { id: 'e3', credential: false }] }]);
  assert.doesNotMatch(await mac.locator('#transferDialog').innerText(), /导入成功|已连接/);
  await mac.locator('#transferDone').click();
  await mac.locator('#transferDialog').waitFor({ state: 'detached' });
  assert.deepEqual(sender.pageErrors, []);
  await mac.close();

  await current(win, 'preview');
  assert.ok(await win.locator('#transferAccept').isDisabled());
  assert.equal(await win.locator('[data-credential]:checked').count(), 0);
  assert.equal(await item(win, 'four@icloud.com').locator('input:enabled').count(), 0);
  for (const email of ['one@qq.com', 'two@gmail.com', 'three@163.com', 'five@outlook.com']) {
    await item(win, email).locator('[data-select]').check();
  }
  assert.ok(await win.locator('#transferAccept').isDisabled());
  await item(win, 'five@outlook.com').locator('[data-select]').uncheck();
  await item(win, 'one@qq.com').locator('[data-credential]').check();
  assert.ok(!await win.locator('#transferRemember').isChecked());
  await win.locator('#transferRemember').check();
  await win.locator('#transferRemember').uncheck();
  await checkPreviewLayout(win);
  if (process.env.CI) await win.locator('#transferDialog').screenshot({ path: 'transfer-preview-update.png' });
  await win.locator('#transferAccept').click();
  await current(win, 'results');
  assert.deepEqual(await calls(win, 'transferAccept'), [{ session: 'pair-1', remember: false,
    items: [{ id: 'e1', credential: true }, { id: 'e2', credential: false }, { id: 'e3', credential: false }] }]);
  assert.equal(await win.locator('#accounts li').count(), 1);
  const results = await win.locator('#transferDialog').innerText();
  for (const label of ['已连接', '需要登录', '已跳过', '导入失败']) assert.ok(results.includes(label));
  await win.keyboard.press('Escape');
  await win.getByRole('button', { name: '继续处理' }).click();
  await item(win, 'three@163.com').getByRole('button', { name: '重试' }).click();
  await win.locator('#transferPassword').fill('synthetic-retry');
  await win.locator('#transferPassword').press('Enter');
  await win.locator('#accounts li').nth(1).waitFor();
  assert.equal(await win.locator('#transferPassword').count(), 0);
  await win.evaluate(() => { window.__bridge.hold = true; });
  const oauth = item(win, 'two@gmail.com').getByRole('button', { name: '使用 Google 继续' });
  await oauth.click();
  await win.locator('#transferCancelLogin').click();
  await win.locator('#transferDialog [role=alert]').filter({ hasText: '取消授权' }).waitFor();
  await win.evaluate(() => { window.__bridge.hold = false; });
  await oauth.click();
  await win.locator('#accounts li').nth(2).waitFor();
  assert.deepEqual(await calls(win, 'transferLogin'), [
    { session: 'pair-1', id: 'e3', password: 'synthetic-retry', attempt: '1' },
    { session: 'pair-1', id: 'e2', attempt: '2' }, { session: 'pair-1', id: 'e2', attempt: '3' },
  ]);
  assert.deepEqual(await calls(win, 'transferCancelLogin'), [{ session: 'pair-1', attempt: '2' }]);
  assert.deepEqual(await calls(win, 'cancelLogin'), []);
  assert.deepEqual((await calls(win, 'inbox')).map(d => d.accountId), ['new-e1', 'new-e3', 'new-e2']);
  await win.locator('#transferDone').click();
  await win.locator('#transferDialog').waitFor({ state: 'detached' });
  assert.equal(await win.locator('#rows .row-main').count(), 3);

  // Cancel even if transferStart hasn't returned its session yet. A late reply
  // must release its own session and leave the next wizard alone.
  await win.evaluate(() => { window.__bridge.delay = true; });
  await begin(win, false);
  await enter(win, 'Receive');
  await win.locator('#transferGenerate').click();
  await win.waitForFunction(() => !!window.__bridge.release);
  await win.keyboard.press('Escape');
  await win.locator('#transferDialog').waitFor({ state: 'detached' });
  await begin(win, false);
  await win.evaluate(() => { window.__bridge.delay = false; window.__bridge.release(); });
  await win.waitForFunction(() => window.__bridge.calls.some(c => c.method === 'transferCancel' && c.data.session === 'pair-2'));
  await current(win, 'direction');
  await enter(win, 'Receive');
  await win.locator('#transferGenerate').click();
  await current(win, 'inviting');
  await win.evaluate(() => { window.__bridge.expired = true; });
  await current(win, 'error');
  assert.equal(await win.locator('#transferQR').count(), 0);
  await win.locator('#transferRetry').click();
  await current(win, 'direction');
  await win.keyboard.press('Escape');
  assert.deepEqual(receiver.pageErrors, []);
  assert.deepEqual(receiver.outside, []);
  await win.close();

  const { phone, outside, errors } = await openPhone();
  await phone.emulateMedia({ colorScheme: 'dark' });
  await phone.setViewportSize({ width: 320, height: 568 });
  await phone.evaluate(simulate, invitation);
  await begin(phone, true);
  await enter(phone, 'Receive');
  assert.equal(await phone.locator('#transferGenerate').count(), 0);
  await phone.locator('#transferScan').click();
  await phone.locator('#transferDialog [role=alert]').filter({ hasText: '相机权限' }).waitFor();
  assert.deepEqual(await calls(phone, 'transferStart'), []);
  await phone.locator('#transferImage').click();
  await current(phone, 'verify');
  assert.deepEqual(await calls(phone, 'transferScan'), [{ source: 'camera' }, { source: 'image' }]);
  assert.ok(await phone.locator('#transferDialog').evaluate(el => el.scrollWidth <= el.clientWidth));
  if (process.env.CI) await phone.screenshot({ path: 'transfer-android-update.png' });
  assert.ok(await phone.evaluate(() => window.foldmailBack()));
  await phone.locator('#transferDialog').waitFor({ state: 'detached' });
  assert.deepEqual(await calls(phone, 'transferCancel'), [{ session: 'pair-1' }]);
  await phone.evaluate(() => { window.__bridge.longList = true; });
  await begin(phone, true);
  await enter(phone, 'Receive');
  await phone.locator('#transferImage').click();
  await current(phone, 'verify');
  await phone.locator('#transferConfirm').click();
  await current(phone, 'preview');
  assert.equal(await phone.locator('.fm-transfer-item').count(), 12);
  await phone.locator('.fm-transfer-item').last().locator('[data-select]').check();
  await checkPreviewLayout(phone);
  await phone.locator('#transferRemember').check();
  if (process.env.CI) await phone.screenshot({ path: 'transfer-android-preview-update.png' });
  await phone.locator('#transferCancel').click();
  await phone.locator('#transferDialog').waitFor({ state: 'detached' });
  await phone.locator('#tryDemo').click();
  await phone.locator('#menuBtn').click();
  await phone.locator('#settingsBtn').click();
  assert.equal(await phone.locator('#transferBtn').count(), 0);
  assert.deepEqual(errors, []);
  assert.deepEqual(outside, []);
  await phone.close();
};
