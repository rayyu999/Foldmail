/* Foldmail 原邮件阅读。
   后端只给出节点树和样式表文本，这里把它们建成固定元素，放进独立的 Shadow DOM：
   不插入发件人的 HTML 或 CSS 文本，不接触原始图片地址，只按编号向应用要位图。 */
(() => {
  'use strict';
  const request = window.foldmailRequest;
  if (!['android', 'macos', 'windows'].includes(window.foldmailPlatform) || typeof request !== 'function') return;
  const { target, confirmLink } = window.FoldmailBody;

  const TAGS = new Set(('a abbr address article aside b big blockquote br caption center cite code col colgroup dd del div dl dt em figcaption figure font footer h1 h2 h3 h4 h5 h6 header hr i img ins kbd main mark nav q samp section strike time var wbr ' +
    'li ol p pre s small span strong sub sup table tbody td tfoot th thead tr u ul').split(' '));
  const SIZED = new Set(['img', 'table', 'td', 'th', 'col', 'hr']);
  // 只放行决定外观的长属性；定位、层级、变换和任何地址都不在其中。
  const PROPS = new Set(('color background-color font-family font-size font-style font-weight line-height letter-spacing ' +
    'word-spacing text-align text-decoration-line text-decoration-color text-decoration-style text-indent text-transform ' +
    'white-space word-break overflow-wrap vertical-align margin-top margin-right margin-bottom margin-left padding-top ' +
    'padding-right padding-bottom padding-left border-top-color border-right-color border-bottom-color border-left-color ' +
    'border-top-style border-right-style border-bottom-style border-left-style border-top-width border-right-width ' +
    'border-bottom-width border-left-width border-top-left-radius border-top-right-radius border-bottom-right-radius ' +
    'border-bottom-left-radius border-collapse border-spacing width min-width max-width height min-height max-height ' +
    'display visibility opacity float clear list-style-type list-style-position table-layout caption-side empty-cells').split(' '));
  const DISPLAY = /^(?:block|inline|inline-block|flex|inline-flex|grid|inline-grid|list-item|none|table(?:-[a-z]+)?)$/;
  const COLOR = /^(?:#[0-9a-f]{3,8}|[a-z]{3,20}|rgba?\([\d\s.,%]+\))$/i;
  const MEDIA = /^(?:(?:only\s+)?(?:screen|all)\s+and\s+)?\((?:min|max)-width:\s*\d{1,5}(?:\.\d+)?px\)$/i;
  const UNSAFE = /[\\<>{};@]|url\(|expression|javascript/i;
  const BITMAP = /^data:image\/(?:png|jpeg|gif|webp|bmp);base64,[A-Za-z0-9+/]+=*$/i;

  const BASE = `
    :host { display: block; }
    .fm-content { contain: paint; overflow-x: auto; }
    .fm-rich { margin: 0; color: #24262a; font-size: 16px; line-height: 1.5; white-space: normal; overflow-wrap: anywhere;
      -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }
    .fm-rich img { display: inline-block; max-width: 100%; }
    :where(.fm-rich img) { aspect-ratio: auto 4 / 1; }
    :where(.fm-rich img[width][height]), .fm-rich img[src] { height: auto; }
    :where(.fm-rich img:not([src]):not([width])) { width: 16px; }
    :where(.fm-rich img:not([src]):not([height])) { height: 16px; }
    .fm-rich :is(table, img, div, section, center) { box-sizing: border-box; max-width: 100% !important; }
    .fm-rich a { color: #1a56c4; cursor: pointer; }
    .fm-rich table { max-width: 100%; border-collapse: collapse; }
    .fm-rich :is(td, th) { padding: var(--fm-pad, 0); border: var(--fm-border, 0) solid; }
    /* anywhere 会把自动布局表格的最小列宽压到一个字母。仅长串需要参与任意断行。 */
    :where(.fm-rich td, .fm-rich th) { overflow-wrap: break-word; }
    :where(.fm-rich [data-long-token]) { overflow-wrap: anywhere; }
    .fm-rich pre { white-space: pre-wrap; }
    .fm-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; margin: 0 0 14px; padding: 8px 8px 8px 12px;
      border-radius: 10px; background: #f1f4f9; color: #3c4a5e; font-size: 13.5px; line-height: 1.5; }
    .fm-bar[hidden], .fm-bar button[hidden] { display: none; }
    .fm-bar span { flex: 1 1 150px; }
    .fm-bar button { min-height: 44px; padding: 0 14px; border: 0; border-radius: 8px; background: #356ae6; color: #fff;
      font: inherit; font-weight: 600; }
  `;

  let active = null;
  let budget = 0;

  function safe(name, value) {
    return typeof value === 'string' && value.length <= 512 && !UNSAFE.test(value) && (name !== 'display' || DISPLAY.test(value));
  }

  // 选择器一律挂到 .fm-rich 之下；:host 之类能越过 Shadow DOM 的写法直接放弃。
  function scope(selector) {
    const text = selector.trim();
    if (!text || text.length > 256 || /:has\(|:visited|:link|:active|:hover/i.test(text) || /[\\{};@<>]|\/\*|:host|::part|::slotted/i.test(text)) return '';
    const rest = text.replace(/^(?:(?:html|body|:root)(?![\w-])\s*)+/i, '');
    return '.fm-rich' + (rest && !/^[>+~]/.test(rest) ? ' ' : '') + rest;
  }

  function declarations(style) {
    let out = '';
    for (let i = 0; i < style.length; i++) {
      const name = style[i];
      const value = style.getPropertyValue(name);
      if (PROPS.has(name) && safe(name, value)) out += name + ':' + value + (style.getPropertyPriority(name) ? '!important' : '') + ';';
    }
    return out;
  }

  // 发件人的样式表交给浏览器解析，再按白名单重建规则，经 CSSOM 写入，不落成文本节点。
  function rules(sheet, css) {
    if (typeof css !== 'string' || !css || css.length > 200000) return;
    const parsed = new CSSStyleSheet();
    parsed.replaceSync(css);
    let left = 400;
    const add = (rule, media) => {
      const body = declarations(rule.style);
      if (!body) return;
      for (const selector of rule.selectorText.split(',')) {
        const scoped = scope(selector);
        if (!scoped || left-- <= 0) continue;
        const text = scoped + '{' + body + '}';
        try { sheet.insertRule(media ? '@media ' + media + '{' + text + '}' : text, sheet.cssRules.length); } catch { /* 浏览器不认的选择器 */ }
      }
    };
    for (const rule of parsed.cssRules) {
      if (rule instanceof CSSMediaRule) {
        if (!MEDIA.test(rule.conditionText)) continue;
        for (const inner of rule.cssRules) if (inner instanceof CSSStyleRule) add(inner, rule.conditionText);
      } else if (rule instanceof CSSStyleRule) add(rule, '');
    }
  }

  function inline(el, text) {
    if (text.length > 4096) return;
    const probe = document.createElement('span');
    probe.style.cssText = text;
    for (let i = 0; i < probe.style.length; i++) {
      const name = probe.style[i];
      const value = probe.style.getPropertyValue(name);
      if (PROPS.has(name) && safe(name, value)) el.style.setProperty(name, value, probe.style.getPropertyPriority(name));
    }
  }

  // 链接没有 href：只有确认后才会经应用打开，页面自身无法跳转。
  function link(el, href, context) {
    const url = target(href);
    if (!url) return;
    el.setAttribute('role', 'link');
    el.tabIndex = 0;
    el.title = url.host;
    const ask = () => confirmLink(context.message, href, url);
    el.addEventListener('click', ask);
    el.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      ask();
    });
  }

  function attributes(el, tag, name, value, context) {
    if (typeof value !== 'string') return;
    if (name === 'dir' && /^(ltr|rtl|auto)$/.test(value)) el.dir = value;
    else if (name === 'size' && tag === 'font' && /^[+-]?[1-7]$/.test(value)) el.setAttribute('size', value);
    else if (name === 'class') el.className = value.split(/\s+/).filter(word => /^[\w-]{1,64}$/.test(word)).join(' ');
    else if (name === 'id' && /^[A-Za-z][\w-]{0,63}$/.test(value)) el.id = value;
    else if (name === 'href' && tag === 'a') link(el, value, context);
    else if (name === 'nowrap' && (tag === 'td' || tag === 'th')) el.setAttribute('nowrap', '');
    else if ((name === 'width' || name === 'height') && SIZED.has(tag) && /^\d{1,5}%?$/.test(value)) el.setAttribute(name, value);
    else if (name === 'align' && /^(left|right|center|justify)$/i.test(value)) {
      const side = value.toLowerCase();
      if (tag === 'img') el.style.setProperty('float', side === 'center' ? 'none' : side);
      else if (tag !== 'table') el.style.setProperty('text-align', side);
      else if (side === 'center') for (const edge of ['left', 'right']) el.style.setProperty('margin-' + edge, 'auto');
    } else if (name === 'valign' && /^(top|middle|bottom|baseline)$/i.test(value)) el.style.setProperty('vertical-align', value.toLowerCase());
    else if ((name === 'bgcolor' || name === 'color') && COLOR.test(value)) el.style.setProperty(name === 'color' ? 'color' : 'background-color', value);
    else if (name === 'face' && /^[\w\s,"'-]{1,200}$/.test(value)) el.style.setProperty('font-family', value);
    else if ((name === 'colspan' || name === 'rowspan') && /^[1-9]\d{0,2}$/.test(value)) el.setAttribute(name, value);
    else if (tag === 'table' && /^\d{1,3}$/.test(value)) {
      if (name === 'cellpadding') el.style.setProperty('--fm-pad', value + 'px');
      else if (name === 'cellspacing') {
        el.style.setProperty('border-collapse', 'separate');
        el.style.setProperty('border-spacing', value + 'px');
      } else if (name === 'border') el.style.setProperty('--fm-border', value + 'px');
    }
  }

  function element(node, context, depth) {
    if (typeof node === 'string') return document.createTextNode(node);
    if (!node || typeof node !== 'object' || !TAGS.has(node.tag) || depth > 64 || --budget < 0) return null;
    const attrs = node.attrs && typeof node.attrs === 'object' ? node.attrs : {};
    const el = document.createElement(node.tag);
    if (node.tag === 'img') {
      if (!Number.isInteger(attrs.ref) || attrs.ref < 0 || attrs.ref > 63 || context.images.length >= 64) return null;
      el.alt = typeof attrs.alt === 'string' ? attrs.alt.slice(0, 1024) : '';
      el.decoding = 'async';
      // 图片未到时按标注的尺寸留出位置；加载后以图片自身比例为准。
      if (/^\d{1,5}$/.test(attrs.width) && /^\d{1,5}$/.test(attrs.height)) {
        el.style.setProperty('aspect-ratio', 'auto ' + attrs.width + ' / ' + attrs.height);
      }
      context.images.push({ el, ref: attrs.ref, remote: attrs.remote === true, state: 'idle' });
    }
    for (const name of Object.keys(attrs)) if (name !== 'style') attributes(el, node.tag, name, attrs[name], context);
    if (typeof attrs.style === 'string') inline(el, attrs.style);
    if (Array.isArray(node.children)) {
      for (const child of node.children) {
        // 连续 24 个字符在窄屏上可能占满一行。允许长链接和标识符折行，避免缩小整封信。
        if (typeof child === 'string' && /\S{24}/u.test(child)) el.setAttribute('data-long-token', '');
        const kid = element(child, context, depth + 1);
        if (kid) el.append(kid);
      }
    }
    return el;
  }

  const FAILURES = new Map([
    ['address', '无法确认图片地址安全，请检查网络或代理设置。'],
    ['certificate', '图片网站的证书验证失败。'],
    ['network', '图片下载失败，请检查网络或代理连接。'],
    ['server', '图片服务器未返回图片。'],
    ['bitmap', '图片格式、大小或尺寸不受支持。'],
    ['decode', '图片解码失败。'],
  ]);

  function updateBar(session) {
    const blocked = session.autoImages || session.manual ? 0 :
      session.images.filter(image => image.remote && image.state === 'idle' && !image.collapsed).length;
    const failed = session.images.filter(image => image.state === 'failed');
    const notes = [];
    if (blocked) notes.push('此邮件有 ' + blocked + ' 张外部图片未显示');
    if (failed.length) notes.push(FAILURES.get(failed[0].reason) || '部分图片未能加载。');
    session.bar.hidden = !notes.length;
    session.show.hidden = !blocked;
    session.retry.hidden = !failed.length;
    const text = notes.join('。');
    if (session.note.textContent !== text) session.note.textContent = text;
  }

  // 发件人固定宽度的表格超出阅读区时整体等比缩小，避免右侧被裁掉。
  function fit(session) {
    if (!session || !session.scopeEl || !session.container) return;
    const width = session.container.clientWidth;
    session.scopeEl.style.zoom = '';
    const content = session.scopeEl.scrollWidth;
    if (width > 0 && content > width) session.scopeEl.style.zoom = width / content;
  }

  function load(session, image) {
    image.state = 'loading';
    const allowed = () => !image.remote || session.autoImages || session.manual;
    const finish = reason => {
      image.el.onload = image.el.onerror = null;
      if (active !== session) return;
      image.reason = reason;
      image.state = !allowed() ? 'idle' : reason ? 'failed' : 'done';
      if (image.state !== 'done') image.el.removeAttribute('src');
      fit(session);
      requestAnimationFrame(scan);
    };
    request('mailImage', { accountId: session.message.accountId, id: session.message.id, view: session.view,
      ref: image.ref, manual: image.remote && session.manual }).then(result => {
      if (active !== session) return;
      if (!allowed()) return finish('blocked');
      const dataUrl = result && result.dataUrl;
      if (typeof dataUrl !== 'string' || dataUrl.length > 4 * 1024 * 1024 + 32 || !BITMAP.test(dataUrl)) {
        return finish(result?.reason || 'unknown');
      }
      // 收到数据后仍要等待 WebView 解码。失败时恢复替代文字，允许重试。
      image.el.onload = () => finish(image.el.naturalWidth && image.el.naturalHeight ? '' : 'decode');
      image.el.onerror = () => finish('decode');
      image.el.src = dataUrl;
    }, () => finish('network'));
  }

  function hiddenImage(el, box) {
    if (box.width <= 2 || box.height <= 2 || getComputedStyle(el).visibility !== 'visible') return true;
    for (let parent = el; parent; parent = parent.parentElement) {
      if (Number(getComputedStyle(parent).opacity) === 0) return true;
    }
    return false;
  }

  // 页面在前台且图片进入阅读区时才申请读取。
  function scan() {
    const session = active;
    if (!session || !session.ready || document.visibilityState !== 'visible') return;
    const host = session.host;
    if (!host.isConnected || !host.getClientRects().length) return;
    const height = window.innerHeight;
    let pending = session.images.filter(image => image.state === 'loading').length;
    for (const image of session.images) {
      if (image.state !== 'idle') continue;
      const box = image.el.getBoundingClientRect();
      // 容器暂时折叠时先不请求。布局恢复后由 ResizeObserver 重新检查。
      image.collapsed = !box.width || !box.height;
      if (image.collapsed) continue;
      if (hiddenImage(image.el, box)) {
        image.el.style.setProperty('display', 'none', 'important');
        image.state = 'blocked';
        continue;
      }
      if (pending >= 3 || (image.remote && !session.autoImages && !session.manual)) continue;
      if (box.bottom > 0 && box.top < height && box.left < window.innerWidth && box.right > 0) {
        pending++;
        load(session, image);
      }
    }
    updateBar(session);
  }

  function build(session, content) {
    if (typeof content.view !== 'string' || !content.view) throw new Error('正文缺少本次阅读的标识');
    const root = session.host.attachShadow({ mode: 'open' });
    if (typeof CSSStyleSheet.prototype.replaceSync === 'function' && 'adoptedStyleSheets' in root) {
      const sheet = new CSSStyleSheet();
      sheet.replaceSync(BASE);
      rules(sheet, content.css);
      root.adoptedStyleSheets = [sheet];
    } else {
      // Older WKWebView versions still support inline formatting and Shadow DOM.
      const base = document.createElement('style');
      base.textContent = BASE;
      root.append(base);
    }
    const scopeEl = document.createElement('div');
    scopeEl.className = 'fm-rich';
    const context = { message: session.message, images: session.images };
    budget = 20000;
    for (const node of content.nodes) {
      const el = element(node, context, 0);
      if (el) scopeEl.append(el);
    }
    if (!scopeEl.textContent.trim() && !session.images.length) throw new Error('正文没有可显示的内容');
    // 提示条放在 .fm-rich 之外，发件人的样式碰不到它。
    session.bar = document.createElement('div');
    session.bar.className = 'fm-bar';
    session.bar.hidden = true;
    session.note = document.createElement('span');
    session.note.setAttribute('role', 'status');
    const show = session.show = document.createElement('button');
    show.type = 'button';
    show.textContent = '显示图片';
    show.addEventListener('click', () => {
      if (active !== session) return;
      session.manual = true;
      scan();
    });
    const retry = session.retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = '重试图片';
    retry.addEventListener('click', () => {
      if (active !== session) return;
      for (const image of session.images) {
        if (image.state === 'failed') image.state = 'idle';
      }
      scan();
    });
    session.bar.append(session.note, show, retry);
    const container = document.createElement('div');
    container.className = 'fm-content';
    container.append(scopeEl);
    root.append(session.bar, container);
    session.scopeEl = scopeEl;
    session.container = container;
    container.addEventListener('scroll', scan, { passive: true });
    session.view = content.view;
    session.autoImages = content.autoImages !== false;
    session.ready = true;
    session.host.hidden = false;
    const parent = session.host.parentNode;
    if (parent) for (const node of [...parent.childNodes]) if (node !== session.host) node.remove();
    session.observer = new ResizeObserver(() => requestAnimationFrame(scan));
    for (const image of session.images) session.observer.observe(image.el);
    fit(session);
    scan();
  }

  function close() {
    if (!active) return;
    if (active.view) request('closeMailContent', { view: active.view }).catch(() => {});
    active.observer?.disconnect();
    active.host.remove();
    active = null;
  }

  // 返回正文容器；内容到达后由它替换同一父节点里的文本正文。
  function open(message) {
    const key = message.accountId + '\n' + message.id;
    if (active && active.key === key && active.body === message.body) return active.host;
    close();
    const host = document.createElement('div');
    host.className = 'mail-rich';
    host.hidden = true;
    const session = { key, body: message.body, message, host, images: [], view: '', autoImages: true, manual: false,
      ready: false, bar: null, note: null };
    active = session;
    // 没有图文正文或读取失败时容器被移除，留下已经显示的文本正文。
    request('mailContent', { accountId: message.accountId, id: message.id }).then(content => {
      if (active !== session) return;
      if (!content || content.rich !== true || !Array.isArray(content.nodes)) return close();
      try { build(session, content); } catch { close(); }
    }, () => { if (active === session) close(); });
    return host;
  }

  function setAutoImages(value) {
    if (!active) return;
    active.autoImages = !!value;
    active.manual = false;
    for (const image of active.images) {
      if (image.remote && image.state === 'failed') image.state = 'idle';
    }
    scan();
  }

  document.getElementById('reader').addEventListener('scroll', scan, { passive: true });
  window.addEventListener('resize', () => { fit(active); scan(); });
  document.addEventListener('visibilitychange', scan);
  window.FoldmailRich = { open, close, scan, setAutoImages };
})();
