(() => {
  'use strict';

  function target(href) {
    if (typeof href !== 'string' || href.length > 8192 || !/^https?:\/\/[^/?#]/i.test(href) ||
        /[\s\x00-\x1f\x7f\\<>"\u202a-\u202e\u2066-\u2069]/.test(href) || /[@%]/.test(href.split('/')[2].split(/[?#]/)[0])) return;
    try {
      const url = new URL(href);
      if (url.hostname && !url.username && !url.password && url.port !== '0') return url;
    } catch { /* An invalid link remains plain text. */ }
  }

  function confirmLink(message, href, url) {
    const dialog = document.getElementById('linkDialog');
    dialog.querySelector('strong').textContent = url.host;
    dialog.querySelector('p').textContent = href;
    dialog.querySelector('.primary').onclick = () => {
      dialog.close();
      if (window.foldmailRequest) {
        const { id, accountId } = message;
        window.foldmailRequest('openMailLink', { id, accountId, url: href })
          .catch(error => window.Foldmail.toast(error.message));
      } else {
        window.open(url.href, '_blank', 'noopener,noreferrer');
      }
    };
    dialog.onclose = () => {
      dialog.querySelector('.primary').onclick = null;
      dialog.querySelector('p').textContent = '';
    };
    dialog.showModal();
  }

  // Outlook's old text conversion wrote [label]<destination> or [image URL] <destination>.
  function lineRuns(line) {
    const links = /(?:\[([^\[\]\r\n]{1,8192})\][ \t]*)?<(https?:\/\/[^\s<>"]+)>|https?:\/\/[^\s<>"，。！？、；：]+/gi;
    const runs = [];
    let pos = 0;
    for (const match of line.matchAll(links)) {
      const href = match[2] || match[0].replace(/[，。！？、；.,;!]+$/u, '');
      const url = target(href);
      if (!url) continue;
      let label = match[1]?.trim();
      let before = line.slice(pos, match.index);
      if (match[2] && !label && !pos && before.length <= 80 && !before.endsWith(' ')) {
        label = before;
        before = '';
      }
      if (before) runs.push({ text: before });
      if (!label || /^https?:\/\//i.test(label)) {
        label = (label || href.length > 80) ? url.hostname : href;
      }
      runs.push({ text: label, href });
      pos = match.index + (match[2] ? match[0].length : href.length);
    }
    if (pos < line.length) runs.push({ text: line.slice(pos) });
    return runs;
  }

  function plainBlocks(body) {
    const blocks = [];
    let paragraph, previous;
    for (const line of body.replace(/\r\n?/g, '\n').split('\n')) {
      if (!line.trim()) { paragraph = null; continue; }
      const runs = lineRuns(line.trimEnd());
      const solo = runs.length === 1 && runs[0].href ? runs[0] : null;
      if (solo && previous?.href === solo.href && previous.text === solo.text) continue;
      previous = solo;
      if (!paragraph) {
        paragraph = { kind: 'p', runs: [] };
        blocks.push(paragraph);
      } else {
        paragraph.runs.push({ text: '\n' });
      }
      paragraph.runs.push(...runs);
    }
    return blocks;
  }

  const tags = new Map([['heading', 'h3'], ['p', 'p'], ['quote', 'blockquote'], ['pre', 'pre'], ['item', 'li']]);
  function hasLayout(blocks) {
    return Array.isArray(blocks) && blocks.length && blocks.every(b => tags.has(b?.kind) &&
      Array.isArray(b.runs) && b.runs.length && b.runs.every(r => typeof r?.text === 'string'));
  }

  function text(message, preview = false) {
    const raw = String(message.body || '');
    const body = preview ? raw.slice(0, 2048) : raw;
    if (!/https?:\/\//i.test(body)) return body;
    return plainBlocks(body).map(b => b.runs.map(r => r.text).join('')).join('\n\n');
  }

  function render(el, message) {
    const blocks = hasLayout(message.bodyBlocks) ? message.bodyBlocks : plainBlocks(String(message.body || ''));
    let list;
    for (const { kind, runs } of blocks) {
      const block = document.createElement(tags.get(kind));
      if (kind === 'item') {
        if (!list) {
          list = document.createElement('ul');
          el.append(list);
        }
        list.append(block);
      } else {
        list = null;
        el.append(block);
      }
      for (const run of runs) {
        let node = document.createTextNode(run.text);
        const url = target(run.href);
        if (url) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'mail-link';
          button.title = url.host;
          button.append(node);
          button.addEventListener('click', () => confirmLink(message, run.href, url));
          node = button;
        }
        for (const tag of ['strong', 'em']) {
          if (run[tag] !== true) continue;
          const parent = document.createElement(tag);
          parent.append(node);
          node = parent;
        }
        block.append(node);
      }
    }
  }

  window.FoldmailBody = { render, text, target, confirmLink };
})();
