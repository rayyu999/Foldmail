/* Foldmail 界面：侧栏、邮件列表、阅读区与写信面板。
   数据只来自 window.Foldmail；外部字段一律作为文本节点写入，不拼接 HTML。 */
(function () {
  'use strict';

  const F = window.Foldmail;
  const body = window.FoldmailBody;
  const categoryApi = window.FoldmailCategories;
  const $ = (id) => document.getElementById(id);
  const app = $('app');
  const dlg = $('compose');
  const trashDlg = $('trashConfirm');
  // Windows 没有原生菜单栏，Ctrl+N/F/R/逗号由页面处理；样式也挂在这个类上。
  const android = window.foldmailPlatform === 'android';
  if (android) document.documentElement.classList.add('is-android');
  const windows = window.foldmailPlatform === 'windows';
  if (windows) document.documentElement.classList.add('is-windows');

  const VIEWS = [
    { id: 'inbox', label: '收件箱', icon: 'inbox' },
    { id: 'unread', label: '未读', icon: 'mail' },
    { id: 'starred', label: '星标', icon: 'star' },
    { id: 'sent', label: '已发送', icon: 'send' },
    { id: 'archive', label: '归档', icon: 'archive' }
  ];
  const SPAM_VIEW = { id: 'spam', label: '垃圾邮件', icon: 'shield-alert' };
  const ACCOUNT_FOLDERS = [
    { id: 'inbox', label: '收件箱', icon: 'inbox' },
    { id: 'sent', label: '已发送', icon: 'send' },
    SPAM_VIEW
  ];
  const PROVIDERS = { gmail: 'Gmail', outlook: 'Outlook', qq: 'QQ 邮箱', 163: '网易 163 邮箱', icloud: 'iCloud 邮箱' };
  const TINTS = ['#5b8def', '#e2725b', '#3faa78', '#a977d9', '#dd9a2f', '#2fa3b5', '#d9609a'];
  const EMAIL = /^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/;

  function categoryView(id) {
    return categoryApi ? categoryApi.get(id) : null;
  }

  function viewInfo(id) {
    if (id === 'spam') return SPAM_VIEW;
    return VIEWS.find((v) => v.id === id) || categoryView(id);
  }

  function categoryOf(m) {
    return categoryApi ? categoryApi.classify(m) : null;
  }

  const state = {
    demo: null,        // 最近一次快照的模式，用来发现示例与真实之间的切换
    view: 'inbox',     // 侧栏当前视图
    categoriesOpen: false, // 侧栏“自动分类”是否展开，默认收起
    expandedAccounts: new Set(), // 侧栏已展开显示文件夹的账号 ID
    accountId: null,   // 账号筛选
    q: '',             // 搜索词（小写）
    selected: null,    // 选中邮件的键
    waitForSelection: false, // 点击通知后保留空阅读区，直到用户选信
    opened: null,      // 用户主动打开的邮件键；只有它会读取原邮件正文
    keep: null,        // 在“未读”视图中额外保留的已读邮件（刚打开的那封）
    page: 'list',      // 窄屏当前页：list 或 read
    sideOpen: false,
    mobile: false,
    localError: '',
    confirming: false, // 真实发送前的确认步骤
    sending: false,
    moving: false
  };

  let byKey = new Map();
  let accountById = new Map();
  let shown = [];
  let readerKey = null;
  let iconsDirty = false;
  let undoTarget = null;
  let undoTimer = 0;
  let pendingTrash = null;
  let viewMode = '';      // boot、welcome 或 app

  // ───────── 工具 ─────────

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const name in attrs) {
      const value = attrs[name];
      if (value == null || value === false) continue;
      if (name === 'class') el.className = value;
      else el.setAttribute(name, value === true ? '' : value);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
    return el;
  }

  function icon(name, cls) {
    iconsDirty = true;
    return h('i', { 'data-lucide': name, class: cls || null, 'aria-hidden': 'true' });
  }

  function setIcon(btn, name) {
    const old = btn.querySelector('svg, i');
    if (old) old.replaceWith(icon(name));
  }

  function paintIcons() {
    if (!iconsDirty) return;
    iconsDirty = false;
    if (window.lucide && typeof window.lucide.createIcons === 'function') window.lucide.createIcons();
  }

  function findToken(token) {
    for (const el of document.querySelectorAll('[data-f]')) {
      if (el.getAttribute('data-f') === token) return el;
    }
    return null;
  }

  function keyOf(m) { return m.accountId + '\n' + m.id; }

  function localPath(p) {
    return typeof p === 'string' && /^[a-zA-Z0-9._/-]+$/.test(p) && !p.includes('..') && p[0] !== '/' ? p : '';
  }

  const pad = (n) => String(n).padStart(2, '0');

  function fmtList(iso) {
    const d = iso ? new Date(iso) : null;
    if (!d || Number.isNaN(d.getTime())) return '';
    const now = new Date();
    if (d.toDateString() === now.toDateString()) return pad(d.getHours()) + ':' + pad(d.getMinutes());
    if (d.getFullYear() === now.getFullYear()) return (d.getMonth() + 1) + '月' + d.getDate() + '日';
    return d.getFullYear() + '/' + pad(d.getMonth() + 1) + '/' + pad(d.getDate());
  }

  function fmtFull(iso) {
    const d = iso ? new Date(iso) : null;
    if (!d || Number.isNaN(d.getTime())) return '';
    return d.getFullYear() + '年' + (d.getMonth() + 1) + '月' + d.getDate() + '日 ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }

  function fmtBytes(size) {
    const n = Number(size);
    if (!Number.isFinite(n) || n <= 0) return '';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10 * 1024 ? 1 : 0) + ' KB';
    if (n < 1024 * 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
    return (n / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
  }

  function attachmentExt(name) {
    const base = String(name || '').trim();
    const dot = base.lastIndexOf('.');
    if (dot <= 0 || dot >= base.length - 1) return '';
    const ext = base.slice(dot + 1).toLowerCase();
    return /^[a-z0-9]{1,8}$/.test(ext) ? ext : '';
  }

  function attachmentIcon(att) {
    const type = String(att && att.type || '').toLowerCase();
    const ext = attachmentExt(att && att.name);
    if (type.startsWith('image/') || ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'heic'].includes(ext)) return 'image';
    if (type.includes('spreadsheet') || type.includes('excel') || type === 'text/csv' || ['xls', 'xlsx', 'csv', 'ods', 'numbers'].includes(ext)) {
      return 'file-spreadsheet';
    }
    if (type.includes('zip') || type.includes('tar') || type.includes('gzip') || type.includes('rar') || type.includes('7z') ||
        ['zip', 'tar', 'gz', 'tgz', 'rar', '7z'].includes(ext)) {
      return 'file-archive';
    }
    if (type === 'application/pdf' || type.startsWith('text/') || type.includes('word') || type.includes('document') ||
        ['pdf', 'doc', 'docx', 'txt', 'md', 'rtf', 'pages'].includes(ext)) {
      return 'file-text';
    }
    return 'file';
  }

  function attachmentMeta(att) {
    const ext = attachmentExt(att && att.name).toUpperCase();
    const size = fmtBytes(att && att.size);
    if (ext && size) return ext + ' · ' + size;
    if (size) return size;
    if (ext) return ext;
    return '附件';
  }

  function tint(text) {
    let n = 0;
    for (const ch of String(text)) n = (n * 31 + ch.codePointAt(0)) >>> 0;
    return TINTS[n % TINTS.length];
  }

  function avatar(m, cls) {
    const src = localPath(m.avatar);
    if (src) return h('img', { class: 'avatar' + (cls ? ' ' + cls : ''), src: src, alt: '' });
    const name = String(m.fromName || m.fromEmail || '?').trim();
    return h('span', { class: 'avatar' + (cls ? ' ' + cls : ''), style: 'background:' + tint(m.fromEmail || name), 'aria-hidden': 'true' },
      (Array.from(name)[0] || '?').toUpperCase());
  }

  function providerIcon(a) {
    return h('img', { class: 'provider', src: 'assets/' + encodeURIComponent(a.provider) + '.svg', alt: '' });
  }

  function toast(text) {
    if (typeof F.toast === 'function') F.toast(text);
  }

  function fail(err) {
    state.localError = err && err.message ? err.message : '操作未完成，请稍后重试。';
    render();
  }

  function run(promise) {
    if (promise && typeof promise.catch === 'function') promise.catch(fail);
  }

  function patch(m, changes) {
    try { F.patch(m.accountId, m.id, changes); } catch (err) { fail(err); }
  }

  function current() {
    return state.selected ? byKey.get(state.selected) || null : null;
  }

  // ───────── 筛选 ─────────

  function visible(m) {
    if (state.accountId && m.accountId !== state.accountId) return false;
    const category = categoryView(state.view);
    if (category) {
      const actual = categoryOf(m);
      return m.folder === 'inbox' && !!actual && actual.id === category.id;
    }
    if (state.view === 'unread') return m.folder === 'inbox' && (m.unread || keyOf(m) === state.keep);
    if (state.view === 'starred') return !!m.starred;
    if (state.view === 'sent') return m.folder === 'sent';
    if (state.view === 'spam') return m.folder === 'spam';
    if (state.view === 'archive') return m.folder === 'archive';
    return m.folder === 'inbox';
  }

  function activeRemoteFolder() {
    return state.view === 'sent' || state.view === 'spam' ? state.view : 'inbox';
  }

  function folderCount(snap, accountId, folder) {
    return snap.messages.reduce((n, m) => n + (m.accountId === accountId && m.folder === folder ? 1 : 0), 0);
  }

  function folderBusy(snap, folder) {
    const active = snap.loadingFolders || [];
    if (!active.length) return false;
    if (state.accountId) return active.includes(state.accountId + '\n' + folder);
    return active.some((k) => k.endsWith('\n' + folder));
  }

  function matches(m, q) {
    return [m.fromName, m.fromEmail, m.to, m.subject, m.body].some((s) => String(s == null ? '' : s).toLowerCase().includes(q));
  }

  function unreadCount(snap, accountId, categoryId) {
    return snap.messages.reduce((n, m) => n +
      (m.unread && m.folder === 'inbox' && (!accountId || m.accountId === accountId) &&
      (!categoryId || categoryOf(m)?.id === categoryId) ? 1 : 0), 0);
  }

  function applyView() {
    app.classList.toggle('view-read', state.page === 'read');
    if (state.mobile && state.page === 'list' && state.opened && window.FoldmailRich) {
      state.opened = null;
      readerKey = null;
      window.FoldmailRich.close();
    }
  }

  function setSide(open) {
    state.sideOpen = open;
    app.classList.toggle('side-open', open);
    $('scrim').hidden = !open;
    $('list').inert = open;
    $('reader').inert = open;
    if (open) $('composeBtn').focus();
  }

  // ───────── 渲染 ─────────

  function render() {
    const active = document.activeElement;
    const token = active && active.getAttribute ? active.getAttribute('data-f') : null;
    const snap = F.snapshot();
    const mode = snap.starting ? 'boot' : snap.welcome ? 'welcome' : 'app';
    if (mode !== viewMode) {
      // 启动、欢迎页和收件箱三选一：未恢复账号前不显示任何邮件。
      viewMode = mode;
      if (mode !== 'app') {
        state.opened = null;
        readerKey = null;
        window.FoldmailRich?.close();
      }
      app.hidden = mode !== 'app';
      $('welcome').hidden = mode !== 'welcome';
      $('boot').hidden = mode !== 'boot';
      if (dlg.open) dlg.close();
      if (trashDlg && trashDlg.open) trashDlg.close();
      if (mode === 'welcome') $('welcomeTitle').focus({ preventScroll: true });
    }
    if (mode === 'welcome') {
      $('welcomeWarn').hidden = !snap.storageWarning;
      $('welcomeWarn').textContent = snap.storageWarning || '';
      return;
    }
    if (mode === 'boot') return;

    if (state.demo !== snap.demo) {
      // 示例与真实模式互斥，切换后旧选择、旧筛选和旧搜索都不再适用。
      if (dlg.open) dlg.close();
      if (trashDlg && trashDlg.open) trashDlg.close();
      if (state.demo !== null) state.waitForSelection = false;
      state.demo = snap.demo;
      state.view = 'inbox';
      state.accountId = null;
      state.expandedAccounts.clear();
      state.q = '';
      state.selected = null;
      state.opened = null;
      state.keep = null;
      state.page = 'list';
      state.localError = '';
      $('search').value = '';
      $('undo').hidden = true;
      if (state.sideOpen) setSide(false);
      applyView();
    }

    byKey = new Map();
    for (const m of snap.messages) byKey.set(keyOf(m), m);
    accountById = new Map();
    for (const a of snap.accounts) accountById.set(a.id, a);
    if (state.accountId && !accountById.has(state.accountId)) {
      state.accountId = null;
      if (state.view === 'spam') state.view = 'inbox';
    }
    for (const id of [...state.expandedAccounts]) {
      if (!accountById.has(id)) state.expandedAccounts.delete(id);
    }

    shown = snap.messages.filter((m) => visible(m) && (!state.q || matches(m, state.q)));
    if (!shown.some((m) => keyOf(m) === state.selected)) {
      // 自动选中只改变显示，不把邮件标为已读。
      if (state.mobile && state.page === 'read') {
        state.page = 'list';
        applyView();
      }
      state.opened = null;
      state.selected = !state.waitForSelection && shown.length ? keyOf(shown[0]) : null;
    }

    renderSide(snap);
    renderList(snap);
    renderReader(snap);
    paintIcons();

    if (token) {
      const el = findToken(token);
      if (el) el.focus({ preventScroll: true });
    }
  }

  function renderSide(snap) {
    const inboxUnread = unreadCount(snap, state.accountId);
    const starred = snap.messages.filter((m) => m.starred && (!state.accountId || m.accountId === state.accountId)).length;
    $('folders').replaceChildren(...VIEWS.map((v) => {
      const count = (v.id === 'inbox' || v.id === 'unread') ? inboxUnread : v.id === 'starred' ? starred : 0;
      return h('li', null, h('button', {
        class: 'nav-row', type: 'button', 'data-view': v.id, 'data-f': 'folder:' + v.id,
        'aria-current': state.view === v.id ? 'true' : null
      }, icon(v.icon), h('span', { class: 'nav-label' }, v.label),
      count ? h('span', { class: 'nav-count' + (v.id === 'inbox' ? ' unread' : '') }, String(count)) : null));
    }));

    if (categoryApi) {
      const toggle = $('categoriesToggle');
      const list = $('categories');
      const meta = $('categoriesMeta');
      const activeCat = categoryView(state.view);
      const open = !!state.categoriesOpen;
      if (toggle) {
        toggle.setAttribute('aria-expanded', String(open));
        toggle.classList.toggle('is-active', !open && !!activeCat);
      }
      if (meta) {
        meta.hidden = open || !activeCat;
        meta.textContent = !open && activeCat ? activeCat.label : '';
      }
      list.hidden = !open;
      list.replaceChildren(...categoryApi.list.map((c) => {
        const count = unreadCount(snap, state.accountId, c.id);
        return h('li', null, h('button', {
          class: 'nav-row', type: 'button', 'data-view': c.id, 'data-f': 'cat:' + c.id,
          'aria-current': state.view === c.id ? 'true' : null
        }, icon(c.icon), h('span', { class: 'nav-label' }, c.label),
        count ? h('span', { class: 'nav-count unread' }, String(count)) : null));
      }));
    }

    $('accounts').replaceChildren(...snap.accounts.map((a) => {
      const count = unreadCount(snap, a.id);
      const error = snap.errors && snap.errors[a.id];
      const expanded = state.expandedAccounts.has(a.id);
      const activeAccount = state.accountId === a.id;
      const folderNodes = ACCOUNT_FOLDERS.map((f) => {
        const subCount = f.id === 'inbox' ? count : f.id === 'spam' ? folderCount(snap, a.id, 'spam') : 0;
        const selected = activeAccount && state.view === f.id;
        return h('button', {
          class: 'nav-row acc-folder', type: 'button',
          'data-folder-account': a.id, 'data-account-folder': f.id,
          'data-f': 'acc-folder:' + a.id + ':' + f.id,
          'aria-current': selected ? 'true' : null
        }, icon(f.icon), h('span', { class: 'nav-label' }, f.label),
        subCount ? h('span', { class: 'nav-count' + (f.id === 'inbox' ? ' unread' : '') }, String(subCount)) : null);
      });
      return h('li', { class: 'acc-item' + (expanded ? ' is-expanded' : '') },
        h('div', { class: 'acc-row' },
          h('button', {
            class: 'acc-toggle', type: 'button', 'data-acc-toggle': a.id, 'data-f': 'acc-toggle:' + a.id,
            'aria-expanded': String(expanded), 'aria-controls': 'acc-folders-' + a.id,
            'aria-label': (expanded ? '收起 ' : '展开 ') + a.email + ' 的文件夹'
          }, icon('chevron-right')),
          h('button', {
            class: 'nav-row acc-main', type: 'button', 'data-account': a.id, 'data-f': 'acc:' + a.id,
            'aria-pressed': String(activeAccount), title: a.email
          }, providerIcon(a), h('span', { class: 'nav-label' }, a.email),
          count ? h('span', { class: 'nav-count unread' }, String(count)) : null)),
        h('div', {
          class: 'acc-folders', id: 'acc-folders-' + a.id, role: 'group',
          'aria-label': a.email + ' 文件夹', hidden: !expanded
        }, ...folderNodes),
        error ? h('div', { class: 'acc-error' }, icon('circle-alert'), h('span', null, String(error)),
          h('button', { class: 'link-btn', type: 'button', 'data-retry': a.id, 'data-f': 'retry:' + a.id }, '重试')) : null);
    }));

    $('mode').hidden = !snap.demo;
    $('search').placeholder = snap.demo ? '搜索邮件' : '搜索已加载的邮件';
    $('sideNote').textContent = snap.demo
      ? '示例邮件不会外发。点击刷新，体验新邮件到达。'
      : '阅读标记、归档和已发送列表只保存在本机。';
    const settings = F.settings();
    $('exitDemo').hidden = !(snap.demo && settings.desktop && !settings.real.length);
  }

  function rowEl(m, tabStop) {
    const key = keyOf(m);
    const selected = key === state.selected;
    const category = categoryOf(m);
    const hasAttach = Array.isArray(m.attachments) && m.attachments.length > 0;
    const primaryAddr = m.folder === 'sent' && m.to
      ? '收件人：' + m.to
      : (m.fromName || m.fromEmail || '（未知发件人）');
    const main = h('button', {
      class: 'row-main', type: 'button', 'data-f': 'row:' + key, tabindex: tabStop ? 0 : -1,
      'aria-current': selected ? 'true' : null
    },
    avatar(m),
    h('span', { class: 'row-text' },
      h('span', { class: 'from' },
        h('span', { class: 'from-name' }, primaryAddr),
        category ? h('span', { class: 'cat-badge cat-' + category.id }, category.label) : null,
        hasAttach ? h('span', { class: 'row-attach', 'aria-label': '含附件', title: '含 ' + m.attachments.length + ' 个附件' }, icon('paperclip')) : null),
      h('span', { class: 'subject' }, m.subject || '（无主题）'),
      h('span', { class: 'snippet' }, body.text(m, true).slice(0, 240).replace(/\s+/g, ' ').trim())),
    h('span', { class: 'date' }, fmtList(m.date)));
    const star = h('button', {
      class: 'row-star' + (m.starred ? ' is-starred' : ''), type: 'button', tabindex: -1, 'data-f': 'star:' + key,
      'aria-pressed': String(!!m.starred), 'aria-label': m.starred ? '取消星标' : '加星标'
    }, icon('star'));
    return h('li', {
      class: 'row' + (selected ? ' is-selected' : '') + (m.unread ? ' is-unread' : ''), 'data-k': key
    }, main, star);
  }

  function emptyState(snap) {
    let ico = 'inbox';
    let title;
    let sub;
    let spin = false;
    let action = null;
    if (!snap.accounts.length) {
      ico = 'mail';
      title = '还没有连接邮箱';
      sub = '添加一个邮箱后，邮件会出现在这里。';
      action = ['添加邮箱', () => openAccounts('add')];
    } else if ((state.view === 'sent' || state.view === 'spam') && folderBusy(snap, state.view)) {
      const view = viewInfo(state.view);
      ico = view.icon;
      title = '正在同步' + view.label + '…';
      sub = '正在从邮箱服务读取最新邮件。';
      spin = true;
    } else if (snap.busy && !snap.messages.length) {
      title = '正在同步邮件…';
      sub = '首次同步可能需要几秒钟。';
      spin = true;
    } else if (state.q) {
      ico = 'search';
      title = '没有找到匹配的邮件';
      sub = '换个关键词，或清除搜索条件。';
      action = ['清除搜索', clearSearch];
    } else if (state.view === 'inbox') {
      title = '收件箱是空的';
      sub = '新邮件会出现在这里。';
    } else if (categoryView(state.view)) {
      const category = categoryView(state.view);
      ico = category.icon;
      title = '「' + category.label + '」里还没有邮件';
      sub = 'Foldmail 会根据发件人和内容自动归类邮件。';
    } else {
      const view = viewInfo(state.view);
      title = '这里没有邮件';
      sub = '「' + (view ? view.label : '') + '」中还没有邮件。';
    }
    const button = action ? h('button', { class: 'btn', type: 'button' }, action[0]) : null;
    if (button) button.addEventListener('click', action[1]);
    return h('li', { class: 'empty' }, icon(ico, spin ? 'spin' : null), h('strong', null, title), h('span', null, sub), button);
  }

  let lastScroll = 0;
  const rowCache = new WeakMap();

  function cachedRow(m) {
    const selected = keyOf(m) === state.selected;
    const tabStop = selected || (!state.selected && shown[0] === m);
    const cached = rowCache.get(m);
    if (cached && cached.selected === selected && cached.tabStop === tabStop) return cached.row;
    const row = rowEl(m, tabStop);
    rowCache.set(m, { row, selected, tabStop });
    return row;
  }

  function renderList(snap) {
    const view = viewInfo(state.view);
    const account = state.accountId ? accountById.get(state.accountId) : null;
    $('viewTitle').textContent = view ? view.label : '';
    $('viewCount').textContent = shown.length ? shown.length + ' 封' : '';

    const chip = $('chip');
    chip.hidden = !account;
    if (account) {
      chip.replaceChildren(h('span', null, '账号：' + account.email), icon('x'));
      chip.setAttribute('aria-label', '清除账号筛选 ' + account.email);
    }

    const folder = activeRemoteFolder();
    let failed = '';
    let failedError = '';
    let failedFolder = 'inbox';
    if (folder !== 'inbox' && snap.folderErrors) {
      const match = Object.keys(snap.folderErrors).find(k => {
        const [accId, name] = k.split('\n');
        return name === folder && (!state.accountId || accId === state.accountId);
      });
      if (match) {
        failed = match.split('\n')[0];
        failedError = snap.folderErrors[match];
        failedFolder = folder;
      }
    }
    if (!failed) {
      const errors = snap.errors || {};
      failed = Object.keys(errors).find(id => !state.accountId || id === state.accountId) || '';
      if (failed) failedError = errors[failed];
    }
    const cached = failed && snap.messages.some((m) => m.accountId === failed && (failedFolder === 'inbox' || m.folder === failedFolder));
    const globalError = state.localError || (failed && (accountById.get(failed)?.email || '同步') + ' · ' + failedError +
      (cached ? '（仍可阅读上次同步的邮件）' : ''));
    $('banner').hidden = !globalError;
    $('bannerText').textContent = globalError || '';
    $('bannerRetry').dataset.accountId = failed || '';
    $('bannerRetry').dataset.folder = failedFolder;
    $('storage').hidden = !snap.storageWarning;
    $('storageText').textContent = snap.storageWarning || '';

    const rows = $('rows');
    const top = rows.scrollTop;
    const content = document.createDocumentFragment();
    for (const m of shown) content.append(cachedRow(m));
    if (!shown.length) content.append(emptyState(snap));
    const moreIds = (snap.moreFolders && snap.moreFolders[folder]) || (folder === 'inbox' ? snap.moreAccounts : []);
    if ((['inbox', 'unread', 'starred', 'sent', 'spam'].includes(state.view) || categoryView(state.view)) &&
        moreIds.some(id => !state.accountId || state.accountId === id)) {
      const button = h('button', {
        type: 'button', class: 'link-btn', id: 'loadMore', 'data-f': 'load-more', disabled: snap.busy
      }, snap.loadingMore ? '正在加载…' : '加载更早的邮件');
      button.addEventListener('click', () => run(F.loadMore(state.accountId, folder)));
      content.append(h('li', { class: 'more-row' }, button));
    }
    rows.replaceChildren(content);
    rows.scrollTop = top;
    lastScroll = rows.scrollTop;

    const refresh = $('refreshBtn');
    refresh.classList.toggle('is-busy', !!snap.busy);
    refresh.setAttribute('aria-disabled', String(!!snap.busy));
  }

  function bodyEl(m) {
    const el = h('div', { class: 'mail-body' });
    // 用户打开的邮件先显示文本正文，原邮件正文到达后替换它。
    const rich = window.FoldmailRich;
    const host = rich && !state.demo && state.opened === keyOf(m) ? rich.open(m) : null;
    if (host && !host.hidden) {
      el.append(host);
      return el;
    }
    body.render(el, m);
    const src = state.demo && localPath(m.art);
    if (src) {
      const img = h('img', { src, alt: '海岸风景插画', width: 1128, height: 480 });
      const art = h('figure', { class: 'mail-art' }, img);
      img.addEventListener('error', () => art.remove());
      el.insertBefore(art, el.children[1] || null);
    }
    if (!el.childElementCount) el.append(h('p', { class: 'addr' }, '没有可显示的文本正文。请在原邮箱中查看完整内容。'));
    if (host) el.append(host);
    return el;
  }

  function attachmentsEl(m) {
    const list = Array.isArray(m.attachments) ? m.attachments : [];
    if (!list.length) return null;
    return h('section', { class: 'mail-attachments', 'aria-label': '附件' },
      h('div', { class: 'att-head' },
        icon('paperclip'),
        h('span', null, '附件（' + list.length + '）')),
      h('ul', { class: 'att-list' }, ...list.map((att) => {
        const name = String(att && att.name || '未命名附件');
        const meta = attachmentMeta(att);
        return h('li', { class: 'att-item', title: name },
          icon(attachmentIcon(att), 'att-icon'),
          h('span', { class: 'att-info' },
            h('span', { class: 'att-name' }, name),
            meta ? h('span', { class: 'att-meta' }, meta) : null));
      })));
  }

  function renderReader(snap) {
    const m = current();
    const sig = m ? [state.selected, state.opened, state.moving, m.unread, m.starred, m.folder, snap.demo, m.date, m.subject, m.fromName, m.fromEmail, m.to, m.body, JSON.stringify(m.bodyBlocks), JSON.stringify(m.attachments)].join('\u0001') : '';
    if (sig === readerKey) return;
    const switched = !readerKey || !m || !readerKey.startsWith(state.selected + '\u0001');
    readerKey = sig;
    if (switched || !state.opened) window.FoldmailRich?.close();

    $('readerEmpty').hidden = !!m;
    $('toolbar').hidden = !m;
    $('mail').hidden = !m;
    $('mailFoot').hidden = !m;
    if (!m) {
      $('mail').replaceChildren();
      return;
    }

    const star = $('tStar');
    star.classList.toggle('is-starred', !!m.starred);
    star.setAttribute('aria-pressed', String(!!m.starred));
    star.title = m.starred ? '取消星标' : '加星标';

    const unread = $('tUnread');
    unread.setAttribute('aria-label', m.unread ? '标为已读' : '标为未读');
    unread.title = unread.getAttribute('aria-label');
    setIcon(unread, m.unread ? 'mail' : 'mail-open');

    // 已发送与垃圾邮件不能移入本地归档，隐藏这个按钮而不是留一个没有行为的控件。
    const archive = $('tArchive');
    archive.hidden = m.folder === 'sent' || m.folder === 'spam';
    archive.setAttribute('aria-label', m.folder === 'archive' ? '移回收件箱' : '归档');
    archive.title = archive.getAttribute('aria-label');
    setIcon(archive, m.folder === 'archive' ? 'inbox' : 'archive');

    const notSpam = $('tNotSpam');
    notSpam.hidden = m.folder !== 'spam';
    notSpam.disabled = !!state.moving;

    const spam = $('tSpam');
    spam.hidden = m.folder !== 'inbox';
    spam.disabled = !!state.moving;

    const trash = $('tTrash');
    trash.hidden = m.folder !== 'inbox' && m.folder !== 'spam';
    trash.disabled = !!state.moving;

    const account = accountById.get(m.accountId);
    const category = categoryOf(m);
    const sent = m.folder === 'sent';
    const recipient = (m.to || '').trim();
    const recipients = sent || !account ? recipient : recipient.split(/,\s*(?=[^,]*@)/).filter(part => {
      const address = part.match(/^[^<>;]*<([^<>;]+)>$/)?.[1] || part;
      return address.trim().toLowerCase() !== account.email.toLowerCase();
    }).join(', ');
    const showFrom = m.fromName && m.fromEmail && m.fromName.toLowerCase() !== m.fromEmail.toLowerCase();
    const to = h('div', { class: 'meta-to' },
      h('span', { class: 'k' }, sent ? '发件账号' : '收信账号'),
      account ? providerIcon(account) : null,
      h('span', { class: 'addr' }, account ? account.email : '未知账号'),
      recipients ? h('span', { class: 'k' }, '收件人') : null,
      recipients ? h('span', { class: 'addr' }, recipients) : null);

    $('mail').replaceChildren(
      h('h2', { class: 'mail-subject' }, m.subject || '（无主题）'),
      h('header', { class: 'mail-meta' },
        avatar(m, 'lg'),
        h('div', { class: 'meta-main' },
          h('div', { class: 'meta-from' },
            h('strong', null, m.fromName || m.fromEmail || '（未知发件人）'),
            category ? h('span', { class: 'cat-badge cat-' + category.id }, category.label) : null,
            showFrom ? h('span', { class: 'addr' }, '<' + m.fromEmail + '>') : null),
          to),
        h('time', { class: 'meta-date', datetime: m.date || '' }, fmtFull(m.date))),
      m.folder === 'spam'
        ? h('div', { class: 'spam-banner', role: 'note' },
            h('div', { class: 'spam-banner-body' },
              icon('shield-alert'),
              h('span', null, '此邮件位于服务商的垃圾邮件中。为保护隐私，外部图片不会自动加载，打开链接前请核对地址。')),
            h('div', { class: 'spam-actions' },
              h('button', {
                class: 'btn spam-btn', type: 'button', 'data-mail-action': 'not_spam',
                disabled: !!state.moving
              }, '不是垃圾邮件'),
              h('button', {
                class: 'btn spam-btn danger', type: 'button', 'data-mail-action': 'trash',
                disabled: !!state.moving
              }, '移至废纸篓')))
        : null,
      bodyEl(m),
      attachmentsEl(m));

    if (switched) $('reader').scrollTop = 0;
  }

  // ───────── 列表与阅读操作 ─────────

  function open(key) {
    const m = byKey.get(key);
    if (!m) return;
    state.waitForSelection = false;
    state.selected = key;
    state.opened = key;
    // 打开未读邮件会把它标为已读；在“未读”视图中保留它，避免从眼前消失。
    state.keep = m.unread || state.keep === key ? key : null;
    if (m.unread) patch(m, { unread: false });
    if (state.mobile) {
      state.page = 'read';
      applyView();
    }
    render();
    if (state.mobile) $('reader').focus({ preventScroll: true });
    window.FoldmailRich?.scan();
  }

  function reselect() {
    // 视图或筛选改变后回到列表顶部，并回到列表页。
    state.keep = null;
    state.opened = null;
    state.page = 'list';
    applyView();
    render();
    $('rows').scrollTop = 0;
  }

  function clearSearch() {
    state.q = '';
    $('search').value = '';
    render();
  }

  function retry(accountId, folder) {
    state.localError = '';
    const targetFolder = folder || activeRemoteFolder();
    try {
      if (accountId) run(F.retry(accountId, targetFolder));
      else if (targetFolder === 'sent' || targetFolder === 'spam') run(F.refresh(state.accountId, targetFolder));
      else run(F.refresh());
    } catch (err) { fail(err); }
    render();
  }

  function toggleArchive() {
    const m = current();
    if (!m || m.folder === 'sent' || m.folder === 'spam') return;
    const toInbox = m.folder === 'archive';
    if (!toInbox && (state.view === 'inbox' || state.view === 'sent' || categoryView(state.view))) {
      // 邮件会离开当前视图，预先把选择移到相邻的邮件。
      const i = shown.findIndex((x) => keyOf(x) === state.selected);
      const next = shown[i + 1] || shown[i - 1];
      state.selected = next ? keyOf(next) : null;
      state.opened = null;
    }
    patch(m, { folder: toInbox ? 'inbox' : 'archive' });
    if (state.mobile) {
      state.page = 'list';
      applyView();
    }
    if (toInbox) return;
    undoTarget = { accountId: m.accountId, id: m.id };
    $('undo').hidden = false;
    clearTimeout(undoTimer);
    undoTimer = setTimeout(() => { $('undo').hidden = true; undoTarget = null; }, 6000);
  }

  function askTrash(m) {
    if (!m || state.moving || !trashDlg) return;
    pendingTrash = { accountId: m.accountId, id: m.id };
    $('trashDesc').textContent = state.demo
      ? '将这封示例邮件从当前列表中移除？'
      : '将这封邮件移至邮箱服务商的废纸篓？此操作会同步到你的邮箱账号。';
    if (!trashDlg.open) trashDlg.showModal();
    $('trashCancel').focus();
  }

  async function moveMail(action, explicit) {
    const m = explicit || current();
    if (!m || state.moving || typeof F.moveMessage !== 'function') return;
    if (action === 'trash' && !explicit) {
      askTrash(m);
      return;
    }
    const key = keyOf(m);
    const i = shown.findIndex((x) => keyOf(x) === key);
    const next = i >= 0 ? (shown[i + 1] || shown[i - 1]) : null;
    state.moving = true;
    state.localError = '';
    render();
    try {
      const result = await F.moveMessage(m.accountId, m.id, action);
      if (state.selected === key) {
        state.selected = next ? keyOf(next) : null;
        state.opened = null;
        if (state.mobile) {
          state.page = 'list';
          applyView();
        }
      }
      const msg = action === 'not_spam' ? '已移回收件箱'
        : action === 'mark_spam' ? '已移至垃圾邮件'
        : '已移至废纸篓';
      toast(result && result.warning ? result.warning : msg);
    } catch (err) {
      fail(err);
    } finally {
      state.moving = false;
      render();
    }
  }

  function openAccounts(which) {
    if (state.sideOpen) setSide(false);
    if (typeof F[which] !== 'function') {
      toast('账号管理组件未加载，请刷新页面重试。');
      return;
    }
    try { run(F[which]()); } catch (err) { fail(err); }
  }

  function openSettings() {
    if (state.sideOpen) setSide(false);
    if (typeof F.openSettings === 'function') F.openSettings();
  }

  // ───────── 写信与回复 ─────────

  function showError(text, field) {
    const el = $('composeError');
    el.textContent = text;
    el.hidden = false;
    if (field) field.focus();
  }

  function clearError() {
    $('composeError').hidden = true;
    $('composeError').textContent = '';
  }

  function showForm() {
    state.confirming = false;
    $('composeFields').hidden = false;
    $('composeConfirm').hidden = true;
    $('cCancel').textContent = '取消';
    $('cSend').textContent = '发送';
    clearError();
  }

  function problem(p) {
    if (!p.accountId) return ['请先添加邮箱，再发送邮件。', $('cFrom')];
    if (!EMAIL.test(p.to)) return ['请填写一个有效的收件地址。', $('cTo')];
    if (!p.subject) return ['请填写主题。', $('cSubject')];
    if (!p.body.trim()) return ['请填写正文。', $('cBody')];
    return null;
  }

  function showConfirm(p) {
    const a = accountById.get(p.accountId);
    if (!a) {
      showError('发件账号已断开，请关闭写信窗口并重新选择账号。');
      return;
    }
    state.confirming = true;
    $('composeFields').hidden = true;
    $('composeConfirm').hidden = false;
    $('confirmList').replaceChildren(
      h('dt', null, '发件人'), h('dd', null, (PROVIDERS[a.provider] || a.provider) + ' · ' + a.email),
      h('dt', null, '收件人'), h('dd', null, p.to),
      h('dt', null, '主题'), h('dd', null, p.subject));
    $('cCancel').textContent = '返回';
    $('cSend').textContent = '确认发送';
    clearError();
  }

  function openCompose(o) {
    const snap = F.snapshot();
    const ids = snap.accounts.map((a) => a.id);
    $('cFrom').replaceChildren(...snap.accounts.map((a) =>
      h('option', { value: a.id }, (PROVIDERS[a.provider] || a.provider) + ' · ' + a.email)));
    $('cFrom').value = ids.includes(o.accountId) ? o.accountId : (ids[0] || '');
    $('composeTitle').textContent = o.title;
    $('cTo').value = o.to;
    $('cSubject').value = o.subject;
    $('cBody').value = o.body;
    state.edited = false;
    $('composeNote').textContent = snap.demo
      ? '示例发送：邮件只会进入示例发件箱，不会外发。'
      : '邮件将通过所选账号真实发送。';
    state.sending = false;
    $('cSend').disabled = false;
    $('cCancel').disabled = false;
    showForm();
    if (!dlg.open) dlg.showModal();
    (o.to ? $('cBody') : $('cTo')).focus();
    if (o.to) $('cBody').setSelectionRange(0, 0);
  }

  function compose() {
    if (state.sideOpen) setSide(false);
    if (!accountById.size) return openAccounts('add');
    const m = current();
    openCompose({ title: '新邮件', accountId: (m && m.accountId) || state.accountId || '', to: '', subject: '', body: '' });
  }

  function reply() {
    const m = current();
    if (!m) return;
    const quote = body.text(m).split('\n').map((line) => '> ' + line).join('\n');
    openCompose({
      title: '回复',
      accountId: m.accountId, // 回复默认使用收信账号
      to: m.folder === 'sent' ? m.to || '' : m.fromEmail || '',
      subject: /^回复[:：]/.test(m.subject || '') ? m.subject : '回复：' + (m.subject || ''),
      body: '\n\n—— 原始邮件 ——\n' + (m.fromName || m.fromEmail || '') + ' · ' + fmtFull(m.date) + '\n' + quote
    });
  }

  function forward() {
    const m = current();
    if (!m) return;
    const sender = m.fromEmail && m.fromName && m.fromName.toLowerCase() !== m.fromEmail.toLowerCase()
      ? m.fromName + ' <' + m.fromEmail + '>' : m.fromEmail || m.fromName || '（未知发件人）';
    const header = [
      '—— 转发邮件 ——',
      '发件人：' + sender,
      '日期：' + (fmtFull(m.date) || '未知时间'),
      '收件人：' + (m.to || '未显示'),
      '主题：' + (m.subject || '（无主题）')
    ].join('\n');
    openCompose({
      title: '转发',
      accountId: m.accountId,
      to: '',
      subject: /^转发[:：]/.test(m.subject || '') ? m.subject : '转发：' + (m.subject || ''),
      body: '\n\n' + header + '\n\n' + body.text(m)
    });
  }

  // ───────── 事件 ─────────

  if (!F || typeof F.snapshot !== 'function') {
    $('rows').append(h('li', { class: 'empty' }, h('strong', null, '数据服务未加载'), h('span', null, '请确认 store.js 已正确引入后刷新页面。')));
    return;
  }

  function selectView(view) {
    state.view = view;
    if (state.sideOpen) setSide(false);
    reselect();
    if ((view === 'sent' || view === 'spam') && typeof F.ensureFolder === 'function') {
      run(F.ensureFolder(state.accountId, view));
    }
  }

  $('folders').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-view]');
    if (!btn) return;
    selectView(btn.getAttribute('data-view'));
  });

  const categoriesToggle = $('categoriesToggle');
  if (categoriesToggle) {
    categoriesToggle.addEventListener('click', () => {
      state.categoriesOpen = !state.categoriesOpen;
      render();
    });
  }

  $('categories').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-view]');
    if (!btn) return;
    selectView(btn.getAttribute('data-view'));
  });

  $('accounts').addEventListener('click', (e) => {
    const retryBtn = e.target.closest('[data-retry]');
    if (retryBtn) {
      retry(retryBtn.dataset.retry, 'inbox');
      return;
    }
    const toggleBtn = e.target.closest('[data-acc-toggle]');
    if (toggleBtn) {
      const id = toggleBtn.getAttribute('data-acc-toggle');
      if (state.expandedAccounts.has(id)) state.expandedAccounts.delete(id);
      else state.expandedAccounts.add(id);
      render();
      return;
    }
    const folderBtn = e.target.closest('[data-account-folder]');
    if (folderBtn) {
      const id = folderBtn.getAttribute('data-folder-account');
      const folder = folderBtn.getAttribute('data-account-folder');
      state.accountId = id;
      state.expandedAccounts.add(id);
      selectView(folder);
      return;
    }
    const btn = e.target.closest('[data-account]');
    if (!btn) return;
    const id = btn.getAttribute('data-account');
    if (state.accountId === id) {
      state.accountId = null;
      if (state.view === 'spam') state.view = 'inbox';
    } else {
      state.accountId = id;
      state.expandedAccounts.add(id);
    }
    if (state.sideOpen) setSide(false);
    reselect();
    if ((state.view === 'sent' || state.view === 'spam') && typeof F.ensureFolder === 'function') {
      run(F.ensureFolder(state.accountId, state.view));
    }
  });

  $('rows').addEventListener('scroll', (event) => {
    const rows = event.currentTarget;
    const down = rows.scrollTop > lastScroll;
    lastScroll = rows.scrollTop;
    const folder = activeRemoteFolder();
    if (!down || state.q || (!['inbox', 'sent', 'spam'].includes(state.view) && !categoryView(state.view)) || !$('banner').hidden) return;
    if (rows.scrollHeight - rows.scrollTop - rows.clientHeight < 150) {
      const button = $('loadMore');
      if (button && !button.disabled) run(F.loadMore(state.accountId, folder));
    }
  }, { passive: true });

  $('rows').addEventListener('click', (e) => {
    const row = e.target.closest('.row');
    const m = row ? byKey.get(row.getAttribute('data-k')) : null;
    if (!m) return;
    const key = row.getAttribute('data-k');
    if (e.target.closest('.row-star')) {
      patch(m, { starred: !m.starred });
    } else {
      open(key);
      // Safari 点击按钮不聚焦，这里显式聚焦，让方向键接着可用。
      const el = state.mobile ? null : findToken('row:' + key);
      if (el) el.focus({ preventScroll: true });
    }
  });

  $('rows').addEventListener('keydown', (e) => {
    const step = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0;
    if (!step || !shown.length) return;
    e.preventDefault();
    const i = shown.findIndex((m) => keyOf(m) === state.selected);
    const next = shown[Math.min(shown.length - 1, Math.max(0, i + step))];
    const key = keyOf(next);
    open(key);
    const el = findToken('row:' + key);
    if (el) el.focus();
  });

  $('search').addEventListener('input', (e) => {
    state.q = e.target.value.trim().toLowerCase();
    reselect();
  });

  $('search').addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && e.target.value) {
      e.preventDefault();
      clearSearch();
    }
  });

  $('refreshBtn').addEventListener('click', () => {
    if (F.snapshot().busy) return;
    retry();
  });

  $('bannerRetry').addEventListener('click', e => retry(e.currentTarget.dataset.accountId, e.currentTarget.dataset.folder));
  $('chip').addEventListener('click', () => {
    state.accountId = null;
    if (state.view === 'spam') state.view = 'inbox';
    reselect();
  });
  $('composeBtn').addEventListener('click', compose);
  $('composeBtn2').addEventListener('click', compose);
  $('addBtn').addEventListener('click', () => openAccounts('add'));
  $('manageBtn').addEventListener('click', () => openAccounts('manage'));
  $('settingsBtn').addEventListener('click', openSettings);
  $('welcomeSettings').addEventListener('click', openSettings);
  $('exitDemo').addEventListener('click', () => {
    try { run(F.showDemo(false)); } catch (err) { fail(err); }
  });

  $('menuBtn').addEventListener('click', () => setSide(true));
  $('sideClose').addEventListener('click', () => { setSide(false); $('menuBtn').focus(); });
  $('scrim').addEventListener('click', () => setSide(false));

  $('backBtn').addEventListener('click', () => {
    state.page = 'list';
    applyView();
    const el = (state.selected && findToken('row:' + state.selected)) || $('menuBtn');
    el.focus();
  });

  $('tStar').addEventListener('click', () => { const m = current(); if (m) patch(m, { starred: !m.starred }); });
  $('tUnread').addEventListener('click', () => { const m = current(); if (m) patch(m, { unread: !m.unread }); });
  $('tArchive').addEventListener('click', toggleArchive);
  $('tNotSpam').addEventListener('click', () => { void moveMail('not_spam'); });
  $('tSpam').addEventListener('click', () => { void moveMail('mark_spam'); });
  $('tTrash').addEventListener('click', () => { void moveMail('trash'); });
  $('mail').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-mail-action]');
    if (!btn || btn.disabled) return;
    void moveMail(btn.getAttribute('data-mail-action'));
  });
  if (trashDlg) {
    $('trashCancel').addEventListener('click', () => {
      pendingTrash = null;
      if (trashDlg.open) trashDlg.close();
    });
    trashDlg.addEventListener('close', () => { pendingTrash = null; });
    $('trashOk').addEventListener('click', () => {
      const target = pendingTrash ? byKey.get(keyOf(pendingTrash)) : null;
      pendingTrash = null;
      if (trashDlg.open) trashDlg.close();
      if (target) void moveMail('trash', target);
    });
  }
  $('tReply').addEventListener('click', reply);
  $('replyBtn').addEventListener('click', reply);
  $('tForward').addEventListener('click', forward);
  $('forwardBtn').addEventListener('click', forward);

  $('undoBtn').addEventListener('click', () => {
    const target = undoTarget;
    $('undo').hidden = true;
    undoTarget = null;
    if (!target) return;
    state.selected = keyOf(target);
    state.opened = null;
    try { F.patch(target.accountId, target.id, { folder: 'inbox' }); } catch (err) { fail(err); }
    render();
  });

  function closeCompose() {
    if (state.sending) return;
    if (state.confirming) return showForm();
    if (!android || !state.edited) return dlg.close();
    const keep = h('button', { class: 'btn primary', type: 'button', autofocus: true }, '继续编辑');
    const discard = h('button', { class: 'btn', type: 'button' }, '放弃编辑');
    const prompt = h('dialog', { class: 'discard-draft', 'aria-labelledby': 'discardTitle' },
      h('h2', { id: 'discardTitle' }, '放弃这封邮件？'),
      h('p', null, '已编辑的内容不会保存。'),
      h('div', null, discard, keep));
    document.body.append(prompt);
    prompt.addEventListener('close', () => prompt.remove());
    keep.onclick = () => prompt.close();
    discard.onclick = () => { prompt.close(); dlg.close(); };
    prompt.showModal();
  }

  $('composeForm').addEventListener('input', () => { state.edited = true; });
  $('cCancel').addEventListener('click', closeCompose);
  dlg.addEventListener('cancel', e => {
    if (android || state.sending) e.preventDefault();
    if (android) closeCompose();
  });

  if (android) {
    window.foldmailBack = () => {
      const popup = document.querySelector('dialog[open]:not(#compose)');
      if (popup) {
        if (popup.dispatchEvent(new Event('cancel', { cancelable: true }))) popup.close();
      } else if (dlg.open) closeCompose();
      else if (state.sideOpen) setSide(false);
      else if (state.mobile && state.page === 'read') $('backBtn').click();
      else if (state.q) clearSearch();
      else if (F.snapshot().demo && !F.settings().real.length) F.showDemo(false);
      else return false;
      return true;
    };
  }

  $('composeForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (state.sending) return;
    const snap = F.snapshot();
    const payload = {
      accountId: $('cFrom').value,
      to: $('cTo').value.trim(),
      subject: $('cSubject').value.trim(),
      body: $('cBody').value
    };
    if (!state.confirming) {
      const bad = problem(payload);
      if (bad) {
        showError(bad[0], bad[1]);
        return;
      }
      if (!snap.demo) {
        showConfirm(payload);
        return;
      }
    }
    state.sending = true;
    $('cSend').disabled = true;
    $('cCancel').disabled = true;
    $('cSend').textContent = '发送中…';
    try {
      const warning = await F.send(payload);
      dlg.close();
      toast(warning || (snap.demo ? '已放入示例发件箱，不会外发' : '邮件已发送'));
    } catch (err) {
      showError(err && err.message ? err.message : '发送失败，请稍后重试。');
    } finally {
      state.sending = false;
      $('cSend').disabled = false;
      $('cCancel').disabled = false;
      $('cSend').textContent = state.confirming ? '确认发送' : '发送';
    }
  });

  document.addEventListener('keydown', (e) => {
    if (document.querySelector('dialog[open]')) return;
    if (e.key === 'Escape' && state.sideOpen) {
      setSide(false);
      $('menuBtn').focus();
      return;
    }
    if (windows && e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && !e.repeat &&
        !e.isComposing && e.keyCode !== 229) {
      // 输入法组合期间 keyCode 为 229，isComposing 不一定为真，所以两者都检查。
      const action = { n: 'compose', f: 'search', r: 'refresh', ',': 'manage' }[e.key.toLowerCase()];
      if (action) {
        e.preventDefault(); // Ctrl+R 不能让 WebView2 重新加载页面
        window.foldmailMenu(action);
        return;
      }
    }
    const tag = e.target && e.target.tagName;
    if (e.key === '/' && viewMode === 'app' && !e.metaKey && !e.ctrlKey && !e.altKey && tag !== 'INPUT' && tag !== 'TEXTAREA' && tag !== 'SELECT') {
      e.preventDefault();
      $('search').focus();
    }
  });

  const narrow = window.matchMedia('(max-width: 860px)');
  const onNarrow = () => {
    state.mobile = narrow.matches;
    if (state.mobile) {
      state.page = 'list';
      applyView();
    } else if (state.sideOpen) {
      setSide(false);
    }
  };
  narrow.addEventListener('change', onNarrow);
  window.matchMedia('(max-width: 1023px)').addEventListener('change', () => {
    if (state.sideOpen) setSide(false);
  });

  state.mobile = narrow.matches;
  setSide(false);
  if (window.foldmailRequest) {
    window.foldmailMenu = (action) => {
      if (document.querySelector('dialog[open]')) return;
      if (action === 'inbox' && viewMode === 'boot') state.waitForSelection = true;
      if (viewMode !== 'app' && action !== 'add' && action !== 'manage' && action !== 'settings') return;
      if (state.sideOpen) setSide(false);
      if (action === 'compose') compose();
      else if (action === 'inbox') {
        if (state.demo && F.settings().real.length) F.showDemo(false);
        state.waitForSelection = true;
        state.accountId = null;
        state.selected = null;
        state.q = '';
        $('search').value = '';
        selectView('inbox');
      }
      else if (action === 'refresh') $('refreshBtn').click();
      else if (action === 'manage' || action === 'add') openAccounts(action);
      else if (action === 'settings') openSettings();
      else if (action === 'search') {
        state.page = 'list';
        applyView();
        $('search').focus();
        $('search').select();
      }
    };
  }
  F.subscribe(render);
  if (F.settings().hosted) {
    // 托管模式先恢复账号再出首帧，避免示例收件箱一闪而过。
    try { run(F.init()); } catch (err) { fail(err); }
  } else {
    try { render(); } catch (err) { fail(err); }
    try { run(F.init()); } catch (err) { fail(err); }
  }
})();
