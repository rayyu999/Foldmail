// Installed WebView2 and WKWebView use the same checks on an isolated test profile.
window.checkDesktopLetter = async function (offline) {
  async function wait(check, label) {
    for (let i = 0; i < 150; i++) {
      if (check()) return;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw Error(label);
  }
  const content = () => document.querySelector('.mail-rich')?.shadowRoot;
  const image = alt => content()?.querySelector('img[alt="' + alt + '"]');
  if (content() || JSON.stringify(Foldmail.snapshot()).includes('githubusercontent')) throw Error('automatic preview');
  document.querySelector('.row-main').click();
  await wait(() => image('内嵌')?.naturalWidth === 24, 'cached inline image');
  const headings = content().querySelectorAll('th');
  if (headings.length !== 3) throw Error('missing notification columns');
  for (const cell of headings) {
    const range = document.createRange();
    range.selectNodeContents(cell);
    if (range.getClientRects().length !== 1) throw Error('wrapped notification heading ' + cell.textContent);
  }
  if (getComputedStyle(content().querySelector('td:last-child')).whiteSpace !== 'nowrap')
    throw Error('lost nowrap attribute');
  if (getComputedStyle(content().querySelector('.headline')).color !== 'rgb(20, 83, 45)' ||
      content().querySelectorAll('img').length !== 2) throw Error('sender layout');
  const original = Foldmail.snapshot().messages[0];
  document.querySelector('#tForward').click();
  await wait(() => document.querySelector('#compose')?.open && document.querySelector('#composeTitle').textContent === '转发',
    'forward compose');
  const forwardFields = ['#cFrom', '#cTo', '#cSubject', '#cBody'].map(selector => document.querySelector(selector).value);
  if (forwardFields[0] !== original.accountId || forwardFields[1] !== '' ||
      forwardFields[2] !== '转发：' + original.subject ||
      !forwardFields[3].includes('发件人：' + original.fromName + ' <' + original.fromEmail + '>') ||
      !forwardFields[3].includes(original.body)) throw Error('forward prefill');
  document.querySelector('#cCancel').click();
  await wait(() => !document.querySelector('#compose').open, 'forward close');
  if (offline) {
    await wait(() => !content().querySelector('.fm-bar').hidden, 'blocked by saved setting');
    if (image('公开样图').hasAttribute('src') || content().querySelector('.fm-bar button').hidden)
      throw Error('external picture loaded without consent');
  } else {
    image('公开样图').scrollIntoView({ block: 'center' });
    await wait(() => image('公开样图').complete && image('公开样图').naturalWidth === 108 &&
      image('公开样图').naturalHeight === 108 && image('公开样图').src.startsWith('data:image/jpeg;base64,'),
    'public HTTPS JPEG');
    document.querySelector('#settingsBtn').click();
    const toggle = () => document.querySelector('#fm-auto-images');
    await wait(() => toggle()?.checked && !toggle().disabled, 'image settings');
    toggle().click();
    await wait(() => !toggle().checked && !toggle().disabled, 'save image setting');
    await window.checkDesktopTransfer(wait);
  }
};

window.checkDesktopTransfer = async function (wait) {
  const get = selector => document.querySelector(selector);
  const peer = (method, payload) => window.foldmailRequest('smokeReceiver', {method, payload});
  get('#transferBtn').click();
  await wait(() => get('#transferSend') && !get('#transferSend').disabled, 'transfer send');
  get('#transferSend').click();
  await wait(() => get('#transferGenerate') && !get('#transferGenerate').disabled, 'transfer interface');
  get('#transferGenerate').click();
  await wait(() => get('#transferQR')?.width > 300, 'bundled QR generation');
  const png = await new Promise(resolve => get('#transferQR').toBlob(resolve, 'image/png'));
  const invitation = await Foldmail.transferQR.read(png);
  if (!invitation.startsWith('FOLDMAIL1:127.0.0.1:')) throw Error('QR round trip');
  const {session} = await peer('transferStart', {direction: 'receive', invitation});
  const state = async phase => {
    for (let i = 0; i < 100; i++) {
      const current = await peer('transferStatus', {session});
      if (current.phase === phase) return current;
      if (current.phase === 'error') throw Error('TLS session ' + phase);
      await new Promise(resolve => setTimeout(resolve, 80));
    }
    throw Error('receiver ' + phase);
  };
  const verify = await state('verify');
  await wait(() => get('#transferCode')?.textContent === verify.code, 'matching pairing code');
  await peer('transferConfirm', {session});
  get('#transferConfirm').click();
  await wait(() => get('#transferOffer'), 'offer');
  const pick = get('#transferDialog [data-select]');
  const permission = get('#transferDialog [data-credential]');
  if (!pick || !permission || pick.checked || permission.checked) throw Error('transfer defaults');
  pick.click();
  get('#transferDialog [data-credential]').click();
  get('#transferOffer').click();
  const preview = await state('preview');
  if (preview.items.length !== 1 || preview.items[0].email !== 'test@qq.com' ||
      !preview.items[0].credential || JSON.stringify(preview).includes('fake-code')) throw Error('credential preview');
  await peer('transferAccept', {session, items: [{id: preview.items[0].id, credential: true}], remember: false});
  const result = await state('results');
  const account = result.items[0].account;
  if (result.items[0].status !== 'connected' || account.email !== 'test@qq.com' || account.remembered ||
      JSON.stringify(result).includes('fake-code')) throw Error('temporary import');
  await wait(() => get('#transferDialog[data-phase="sent"]'), 'transfer receipt');
  await peer('transferCancel', {session});
  get('#transferDone').click();
  await wait(() => !get('#transferDialog'), 'transfer close');
};
