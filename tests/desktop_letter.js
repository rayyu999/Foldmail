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
    document.querySelector('#updateSettings').close();
  }
};
