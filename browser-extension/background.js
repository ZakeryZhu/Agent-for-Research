'use strict';
importScripts('adapter.js');
const HOST = 'org.zoteroresearchagent.browser';
const BUILD = '20261211.auto-connect6';
const ACCESS = { origins: ['https://*/*'] },
  RECONNECT = 'browser-reconnect';
let port = null,
  connected = false,
  error = '',
  enabled = false,
  userPaused = false,
  epoch = 0,
  retryTimer = null,
  retryDelay = 1000,
  stateTimer = null;
let busy = new Set(),
  cancelled = new Set(),
  readingTabs = new Map(),
  searchTabs = new Map(),
  lastTab = new Map(),
  openingTabs = new Map();
const ownedTabs = new Map(),
  taskTabs = new Map(),
  taskRuns = new Map(),
  reveals = new Map(),
  releasedLeases = new Set(),
  needsUser = new Set();
const pdfFiles = new Map();
const cnkiDownloads = new Map();
function observedCnkiPDF(url, parent) {
  const order = (value) => {
    const target = validURL(value);
    return (
      target.origin === 'https://bar.cnki.net' &&
      target.pathname === '/bar/download/order' &&
      !target.hash &&
      target.searchParams.get('id') &&
      [...target.searchParams.keys()].every((k) => k === 'id')
    );
  };
  try {
    const origin = new URL(parent.url);
    if (
      origin.protocol !== 'https:' ||
      origin.hostname !== 'kns.cnki.net' ||
      parent.kind !== 'article' ||
      !order(url)
    )
      return '';
    const links = (parent.links || []).filter(
      (link) =>
        /^PDF\s*(?:下载|download)?$/i.test(String(link.text || '').trim()) &&
        order(link.url)
    );
    // Reloading the record renews its signed download link. Use the one unique
    // PDF control currently on that record, never a CAJ/reader link or a guess.
    return links.length === 1 ? links[0].url : '';
  } catch (_) {
    return '';
  }
}
let downloadListenerReady = false;
function watchCnkiDownloads() {
  if (downloadListenerReady) return;
  chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
    const matches = [...cnkiDownloads.values()].filter((job) => {
      try {
        checkCommand(job.c);
        return (
          job.downloadId == null &&
          item.url === job.url &&
          !item.incognito &&
          new URL(item.referrer).origin === 'https://kns.cnki.net' &&
          Date.parse(item.startTime) >= job.started - 1000
        );
      } catch (_) {
        return false;
      }
    });
    if (matches.length !== 1) {
      suggest();
      return;
    }
    const job = matches[0];
    job.downloadId = item.id;
    suggest({
      filename: 'Agent-for-Research/' + job.nonce + '.pdf',
      conflictAction: 'uniquify'
    });
  });
  downloadListenerReady = true;
}
async function downloadCnkiPDF(url, read, c) {
  // Click the current page's real PDF control. This preserves the browser's
  // normal referrer/session without copying cookies or fabricating headers.
  if (!(await chrome.permissions.contains({ permissions: ['downloads'] })))
    throw Error('浏览器尚未授予下载权限，请在扩展管理页面确认更新权限。');
  const nonce = c.native_download_id;
  if (!/^[a-f0-9]{32}$/.test(nonce || ''))
    throw Error('请先更新本机 PDF 读取组件后重试。');
  watchCnkiDownloads();
  const job = { url, nonce, c, started: Date.now(), downloadId: null };
  cnkiDownloads.set(nonce, job);
  let completed = false;
  try {
    checkCommand(c);
    const clicked = await page(read, 'follow_link', { url }, c);
    if (!clicked.acted) throw Error(clicked.error || 'PDF 下载按钮尚未打开');
    const deadline = Math.min(c.deadline - 1500, Date.now() + 60000);
    let nextPageCheck = 0;
    while (Date.now() < deadline) {
      checkCommand(c);
      if (job.downloadId == null && Date.now() >= nextPageCheck) {
        nextPageCheck = Date.now() + 1000;
        const landing = await page(read, 'snapshot', {}, c);
        if (landing.status === 'needs_user')
          return { ...landing, retry_action: true };
        if (landing.status === 'access_denied') return landing;
      }
      if (job.downloadId != null) {
        // Query only this task's exact download ID, never download history.
        const [item] = await chrome.downloads.search({ id: job.downloadId });
        if (!item || item.url !== url) throw Error('本次 PDF 下载记录已失效');
        if (item.state === 'interrupted')
          throw Error(
            '浏览器 PDF 下载未完成：' + (item.error || 'interrupted')
          );
        if (
          ![
            'safe',
            'accepted',
            'allowlistedByPolicy',
            'deepScannedSafe'
          ].includes(item.danger)
        )
          throw Error(
            '浏览器正在检查或已阻止此下载，请在浏览器中查看下载状态。'
          );
        if (
          item.totalBytes > 32 * 1024 * 1024 ||
          item.fileSize > 32 * 1024 * 1024
        )
          throw Error('PDF 超过本次读取大小限制');
        if (item.state === 'complete') {
          const final = validURL(item.finalUrl);
          if (!['bar.cnki.net', 'docdown.cnki.net'].includes(final.hostname))
            throw Error('PDF 下载转到了未核实的网站，未读取文件');
          const expected = '/Agent-for-Research/' + nonce + '.pdf';
          if (
            !String(item.filename).replace(/\\/g, '/').endsWith(expected) ||
            !item.exists
          )
            throw Error('本次 PDF 下载路径已更改，未读取其他文件');
          completed = true;
          return {
            status: 'native_pdf_ready',
            path: item.filename,
            size: item.fileSize
          };
        }
      }
      await pause(250);
    }
    throw Error(
      'PDF 下载尚未完成；请检查浏览器是否等待保存或验证。不能据此判断订阅权限。'
    );
  } finally {
    cnkiDownloads.delete(nonce);
    if (!completed && job.downloadId != null) {
      const [item] = await chrome.downloads
        .search({ id: job.downloadId })
        .catch(() => []);
      if (item?.state === 'in_progress')
        await chrome.downloads.cancel(job.downloadId).catch(() => {});
    }
  }
}
function cachePdf(bytes, c) {
  checkCommand(c);
  if (
    !bytes.length ||
    bytes.length > 32 * 1024 * 1024 ||
    String.fromCharCode(...bytes.subarray(0, 5)) !== '%PDF-'
  )
    throw Error('返回内容不是有效 PDF 文件');
  const ticket = crypto.randomUUID();
  pdfFiles.set(ticket, { bytes, lease: c.lease_id });
  setTimeout(() => pdfFiles.delete(ticket), 300000);
  return { status: 'pdf_ready', ticket, size: bytes.length };
}
async function pdfCommand(c) {
  if (c.action === 'pdf_release') {
    const f = pdfFiles.get(c.ticket);
    if (f?.lease === c.lease_id) pdfFiles.delete(c.ticket);
    return { released: true };
  }
  if (c.action === 'pdf_chunk') {
    const f = pdfFiles.get(c.ticket);
    if (
      !f ||
      f.lease !== c.lease_id ||
      !Number.isInteger(c.offset) ||
      c.offset < 0 ||
      c.offset >= f.bytes.length
    )
      throw Error('PDF 传输已失效');
    const bytes = f.bytes.subarray(c.offset, c.offset + 384 * 1024);
    let binary = '';
    for (let i = 0; i < bytes.length; i += 8192)
      binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
    return { data: btoa(binary) };
  }
  const url = validURL(c.url).href;
  if (!(await permitted(url))) throw Error('此 PDF 网站未授权');
  if (c.from_url && c.from_url !== url) {
    const parent = await openReading({
      ...c,
      action: 'open',
      url: c.from_url,
      from_url: undefined,
      expected_body: false
    });
    if (parent.status === 'needs_user')
      return { ...parent, retry_action: true };
    if (parent.status === 'access_denied') return parent;
    const cnkiPDF = observedCnkiPDF(url, parent);
    if (cnkiPDF) return downloadCnkiPDF(cnkiPDF, readingTabs.get(c.tab_id), c);
    const read = readingTabs.get(c.tab_id);
    if (
      read &&
      new URL(parent.url || c.from_url).origin === new URL(url).origin
    ) {
      const inline = await page(read, 'fetch_pdf', { url }, c);
      if (inline.status === 'needs_user')
        return { ...inline, retry_action: true };
      if (inline.pdf_base64) {
        if (inline.pdf_base64.length > 45 * 1024 * 1024)
          throw Error('PDF 超过本次读取大小限制');
        const data = atob(inline.pdf_base64),
          bytes = Uint8Array.from(data, (ch) => ch.charCodeAt(0));
        if (bytes.length !== inline.size) throw Error('PDF 传输不完整');
        return cachePdf(bytes, c);
      }
    }
  }
  const controller = new AbortController();
  const timer = setInterval(() => {
    if (!active(c) || Date.now() >= c.deadline) controller.abort();
  }, 200);
  try {
    // Browser-managed credentials remain in this browser profile. Redirects
    // cannot silently turn this download into a request to an internal service.
    const response = await fetch(url, {
      credentials: 'include',
      redirect: 'error',
      signal: controller.signal
    });
    if (!response.ok) {
      if ([401, 403, 429, 503].includes(response.status)) {
        const landing = await openReading({
          ...c,
          action: 'open',
          from_url: undefined,
          expected_body: false
        });
        if (landing.status === 'needs_user')
          return { ...landing, retry_action: true };
        if (landing.status === 'access_denied') return landing;
      }
      throw Error('PDF 入口返回 HTTP ' + response.status + '；未取得正文');
    }
    validURL(response.url);
    const max = 32 * 1024 * 1024;
    if (Number(response.headers.get('content-length')) > max)
      throw Error('PDF 超过本次读取大小限制');
    const reader = response.body.getReader(),
      chunks = [];
    let size = 0;
    while (true) {
      checkCommand(c);
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > max) {
        await reader.cancel();
        throw Error('PDF 超过本次读取大小限制');
      }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.length;
    }
    if (String.fromCharCode(...bytes.subarray(0, 5)) !== '%PDF-') {
      const landing = await openReading({
        ...c,
        action: 'open',
        from_url: undefined,
        expected_body: false
      });
      if (landing.status === 'needs_user')
        return { ...landing, retry_action: true };
      if (landing.status === 'access_denied') return landing;
      throw Error('全文入口返回了网页而不是 PDF，未将其记为已读正文。');
    }
    return cachePdf(bytes, c);
  } finally {
    clearInterval(timer);
  }
}
const ready = (async () => {
  const saved = await chrome.storage.local.get([
    'browserEnabled',
    'browserPaused'
  ]);
  // New installations connect after the browser's installation consent.
  // Preserve an explicit disconnect, including the older stored preference.
  userPaused =
    saved.browserPaused === true ||
    (saved.browserPaused == null && saved.browserEnabled === false);
  enabled = !userPaused;
  await chrome.storage.session.remove('approved');
  await chrome.storage.local.remove('pendingUpdate');
  if (enabled) {
    await chrome.storage.local.set({
      browserEnabled: true,
      browserPaused: false
    });
    await armReconnect();
    await connect();
  }
})();
function validURL(value) {
  const u = new URL(value),
    h = u.hostname;
  if (
    u.protocol !== 'https:' ||
    u.username ||
    u.password ||
    (u.port && u.port !== '443') ||
    value.length > 8192 ||
    !h.includes('.') ||
    h.endsWith('.localhost') ||
    h.endsWith('.local') ||
    h.includes(':') ||
    /^(?:0|10|127)\.|^169\.254\.|^192\.168\.|^172\.(?:1[6-9]|2\d|3[01])\.|^100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(
      h
    )
  )
    throw Error('只允许公开 HTTPS 文献网址');
  return u;
}
async function permitted(url) {
  const u = validURL(url);
  return chrome.permissions.contains({ origins: [u.origin + '/*'] });
}
async function tabs() {
  if (!enabled) return [];
  const output = [],
    companions = new Set([...readingTabs.values(), ...searchTabs.values()]);
  let size = 0;
  for (const t of await chrome.tabs.query({}))
    try {
      if (t.incognito || companions.has(t.id)) continue;
      const url = validURL(t.url).href,
        title = (t.title || '').slice(0, 200);
      size += url.length * 3 + title.length * 3 + 100;
      if (size > 700000 || output.length >= 500) break;
      output.push({
        id: t.id,
        title,
        url,
        active: t.active === true,
        suspended: t.discarded === true || t.frozen === true,
        last_accessed: Number.isFinite(t.lastAccessed) ? t.lastAccessed : 0
      });
    } catch (_) {
      /* Skip tabs whose URL is inaccessible or unsupported. */
    }
  return output;
}
async function state() {
  const target = port,
    list = await tabs();
  if (target && target === port && enabled)
    target.postMessage({ type: 'state', tabs: list });
}
function changed() {
  clearTimeout(stateTimer);
  stateTimer = setTimeout(() => state().catch(() => {}), 150);
}
async function armReconnect() {
  await chrome.alarms.create(RECONNECT, { periodInMinutes: 1 });
}
function retry() {
  if (!enabled || retryTimer) return;
  retryTimer = setTimeout(() => {
    retryTimer = null;
    connect().catch(() => retry());
  }, retryDelay);
  retryDelay = Math.min(retryDelay * 2, 30000);
}
async function disable(pauseByUser = true) {
  if (pauseByUser) userPaused = true;
  enabled = false;
  epoch++;
  connected = false;
  error = '';
  clearTimeout(retryTimer);
  retryTimer = null;
  detachResearchTabs();
  needsUser.clear();
  await chrome.storage.local.set({
    browserEnabled: false,
    browserPaused: userPaused
  });
  await chrome.alarms.clear(RECONNECT);
  const old = port;
  port = null;
  old?.disconnect();
  chrome.action.setBadgeText({ text: '' });
}
async function connect() {
  if (port || !enabled) return;
  if (!(await chrome.permissions.contains(ACCESS))) {
    await disable(false);
    error = '浏览器的网站访问权限未开启，请在扩展管理页面允许访问所有网站。';
    return;
  }
  if (port || !enabled) return;
  let target;
  try {
    target = chrome.runtime.connectNative(HOST);
  } catch (e) {
    error = e.message;
    retry();
    return;
  }
  port = target;
  error = '';
  const generation = ++epoch;
  target.onDisconnect.addListener(() => {
    if (port !== target) return;
    error =
      chrome.runtime.lastError?.message || '本机组件连接中断，正在自动重连';
    connected = false;
    port = null;
    epoch++;
    detachResearchTabs();
    needsUser.clear();
    chrome.action.setBadgeText({ text: '!' });
    retry();
  });
  target.onMessage.addListener((m) => {
    if (port !== target || !enabled) return;
    if (['en-US', 'zh-CN'].includes(m.ui_locale))
      chrome.storage.local.set({ uiLocale: m.ui_locale });
    if (m.connected) {
      connected = true;
      error = '';
      retryDelay = 1000;
      clearTimeout(retryTimer);
      retryTimer = null;
      chrome.action.setBadgeText({ text: '' });
    }
    if (m.error) {
      error = m.error;
      connected = false;
    }
    if (m.command) run({ ...m.command, generation });
  });
  const list = await tabs();
  if (target === port && enabled)
    target.postMessage({
      type: 'hello',
      browser: /Edg\//.test(navigator.userAgent) ? 'Edge' : 'Chrome',
      tabs: list
    });
}
function active(c) {
  return (
    enabled &&
    c.generation === epoch &&
    !cancelled.has(c.id) &&
    !releasedLeases.has(c.lease_id)
  );
}
function checkCommand(c) {
  if (c && !active(c)) throw Error('浏览器操作已取消');
  if (c?.deadline && Date.now() >= c.deadline)
    throw Error('网页操作等待超时，请稍后重试');
}
async function page(tab, action, payload, c) {
  checkCommand(c);
  // Do not wait for document_idle: a loading background tab may never reach it.
  // A late injected action also checks this deadline before touching the page.
  const expiresAt = Math.min(Date.now() + 12000, c?.deadline || Infinity);
  let timer;
  try {
    const inject = async () => {
      for (let attempt = 0; attempt < 3; attempt++) {
        checkCommand(c);
        const results = await chrome.scripting.executeScript({
          target: { tabId: tab },
          injectImmediately: true,
          func: researchPage,
          args: [action, { ...payload, __expiresAt: expiresAt }]
        });
        if (
          results[0]?.result ||
          !['snapshot', 'search_entry'].includes(action) ||
          attempt === 2
        )
          return results;
        // A document swap can finish injection without returning a value. Only
        // retry reads; a search/next click is never submitted twice here.
        await pause(250);
      }
    };
    const results = await Promise.race([
      inject(),
      new Promise((_, reject) => {
        timer = setTimeout(
          () =>
            reject(
              Object.assign(
                Error('网页响应超时，未继续提交过期操作，请稍后重试'),
                { code: 'page_response_timeout' }
              )
            ),
          Math.max(1, expiresAt - Date.now())
        );
      })
    ]);
    checkCommand(c);
    if (!results[0]?.result)
      throw Error('无法读取此页面，请确认当前网站访问权限');
    return results[0].result;
  } finally {
    clearTimeout(timer);
  }
}
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
function detachResearchTabs() {
  ownedTabs.clear();
  taskTabs.clear();
  readingTabs.clear();
  searchTabs.clear();
  lastTab.clear();
  openingTabs.clear();
}
function ownTab(tab, c) {
  ownedTabs.set(tab.id, {
    lease: c.lease_id || null,
    keep: tab.active === true
  });
}
async function closeOwnedTab(id, owner) {
  // Never close a user's original tab, a tab they selected, or a manual gate.
  if (ownedTabs.get(id) !== owner || owner.keep) return false;
  try {
    const tab = await chrome.tabs.get(id);
    if (tab.active || ownedTabs.get(id) !== owner || owner.keep) return false;
    await chrome.tabs.remove(id);
    return true;
  } catch (_) {
    return false; // Already closed or no longer accessible.
  } finally {
    if (ownedTabs.get(id) === owner) ownedTabs.delete(id);
  }
}
async function revealResearchTab(tabId, c) {
  const operation = revealResearchWindow(tabId, c);
  if (!reveals.has(c.lease_id)) reveals.set(c.lease_id, new Set());
  const pending = reveals.get(c.lease_id);
  pending.add(operation);
  try {
    return await operation;
  } finally {
    pending.delete(operation);
    if (!pending.size) reveals.delete(c.lease_id);
  }
}
async function revealResearchWindow(tabId, c) {
  // Only an actual login/CAPTCHA/manual step may bring the browser forward.
  checkCommand(c);
  const owner = ownedTabs.get(tabId);
  if (owner) owner.keep = true;
  const tab = await chrome.tabs.update(tabId, { active: true });
  checkCommand(c);
  const window = await chrome.windows.get(tab.windowId);
  checkCommand(c);
  await chrome.windows.update(tab.windowId, {
    focused: true,
    ...(window.state === 'minimized' ? { state: 'normal' } : {})
  });
}
async function finishResearch(c) {
  if (!c.lease_id) return { minimized: 0, closed: 0 };
  releasedLeases.add(c.lease_id);
  // Wait for cancelled operations, including delayed tab creation, before cleanup.
  await Promise.allSettled([...(taskRuns.get(c.lease_id) || [])]);
  for (const [ticket, file] of pdfFiles)
    if (file.lease === c.lease_id) pdfFiles.delete(ticket);
  await Promise.allSettled([...(reveals.get(c.lease_id) || [])]);
  const waiting = needsUser.delete(c.lease_id);
  for (const base of taskTabs.get(c.lease_id) || []) {
    readingTabs.delete(base);
    searchTabs.delete(base);
    lastTab.delete(base);
    openingTabs.delete(base);
  }
  taskTabs.delete(c.lease_id);
  let closed = 0;
  for (const [id, owner] of ownedTabs) {
    if (owner.lease !== c.lease_id) continue;
    if (!waiting && (await closeOwnedTab(id, owner))) closed++;
    if (ownedTabs.get(id) === owner) ownedTabs.delete(id);
  }
  // Commands live at most 80 seconds; retain recent tombstones for late work.
  setTimeout(() => releasedLeases.delete(c.lease_id), 120000);
  // Retain the protocol field for older backends; never minimize a user window.
  return { minimized: 0, closed };
}
function pageIdentity(p) {
  return [p.url, p.query, p.page].join('|');
}
function documentReady(p) {
  return !!(
    p.candidates?.length ||
    p.links?.some(
      (l) =>
        !/^(?:privacy(?: policy)?|terms(?: of (?:service|use))?|recaptcha|隐私政策|使用条款)$/i.test(
          String(l.text || '').trim()
        )
    ) ||
    p.search_ready ||
    p.no_results ||
    p.status === 'access_denied'
  );
}
function signature(p) {
  return (
    pageIdentity(p) +
    '|' +
    p.kind +
    '|' +
    !!p.no_results +
    '|' +
    (p.error || '') +
    '|' +
    p.candidates
      ?.map(
        (x) =>
          x.url +
          '|' +
          x.title +
          '|' +
          (x.sections || []).reduce((n, s) => n + s.text.length, 0)
      )
      .join('\n')
  );
}
const hasReadingLink = (p) =>
  p.links?.some((l) =>
    /^(?:PDF(?:\s*[•·]\s*\d[\d.,]*\s*[KMGT]?B)?|download\s*(?:the\s*)?PDF|view\s*PDF|full[ -]?(?:text|article)|HTML\s*阅读|全文阅读|电子馆藏：|DOI$)/i.test(
      String(l.text || '').trim()
    )
  );
const normalizeQuery = (q) =>
  String(q || '')
    .normalize('NFC')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
function exactIdentifierResult(command, result) {
  if (
    command.action !== 'search' ||
    result.kind !== 'article' ||
    result.candidates?.length !== 1
  )
    return false;
  const requested = normalizeQuery(command.query).replace(/^arxiv:\s*/, '');
  const identifier = requested.match(/^(\d{4}\.\d{4,5}(?:v\d+)?)(?:\s+(.+))?$/);
  if (!identifier) return false;
  const query = identifier[1];
  // The site's observed form also redirects "identifier + article title".
  // Accept only when the extra text is this record's exact normalized title;
  // an identifier must not silently override conflicting search terms.
  const titleText = (value) =>
    normalizeQuery(value)
      .replace(/[^\p{L}\p{N}]+/gu, ' ')
      .trim();
  if (
    identifier[2] &&
    titleText(identifier[2]) !== titleText(result.candidates[0].title)
  )
    return false;
  const matches = (url) => {
    try {
      const target = validURL(url);
      const id = /^\/abs\/(\d{4}\.\d{4,5}(?:v\d+)?)\/?$/.exec(
        target.pathname
      )?.[1];
      return (
        target.hostname === 'arxiv.org' &&
        id &&
        (/v\d+$/.test(query) ? id === query : id.replace(/v\d+$/, '') === query)
      );
    } catch (_) {
      return false;
    }
  };
  return (
    !!result.candidates[0].title &&
    matches(result.url) &&
    matches(result.candidates[0].url)
  );
}
async function settle(c, before = '', changed = false, target = c.tab_id) {
  let last = null,
    stable = 0;
  const expandedMenus = new Set();
  const requested = new URL(c.url || (await chrome.tabs.get(target)).url);
  const expectedArticle =
    c.action === 'open' &&
    (/\/wos\/[^/]+\/full-record\/|\/kcms2?\//i.test(requested.pathname) ||
      (requested.hostname === 'lib.hust.edu.cn' &&
        /^\/asset\/detail\//.test(requested.pathname)) ||
      (/(^|\.)scopus\.com$/.test(requested.hostname) &&
        /^\/pages\/publications\//.test(requested.pathname)));
  const searchHome =
    /\/wos\/[^/]+\/(?:smart|basic)-search\/?$|\/kns8s\/search\/?$/i;
  const expectedSearchHome =
    ['entry', 'open'].includes(c.action) &&
    searchHome.test(new URL(c.url).pathname);
  const expectedResults =
    c.action === 'search' ||
    c.action === 'next' ||
    (c.action === 'open' &&
      /\/wos\/[^/]+\/summary\//i.test(new URL(c.url).pathname));
  for (let n = 0; n < 100; n++) {
    checkCommand(c);
    await pause(350);
    // A background request/ancillary resource may keep the browser's tab busy
    // after the site's result records are ready. Inspect the actual document.
    try {
      const tab = await chrome.tabs.get(target);
      if (c.navigation_from && tab.url === c.navigation_from) continue;
      // A DOI or institutional resolver may land directly in Chromium's PDF
      // viewer, whose document cannot be read with ordinary DOM extraction.
      // Return the browser's committed public destination for the PDF transport.
      if (
        tab.url &&
        /\.pdf$/i.test(validURL(tab.url).pathname) &&
        tab.status !== 'loading'
      )
        return {
          url: tab.url,
          kind: 'navigation',
          candidates: [],
          links: [{ url: tab.url, text: 'PDF' }]
        };
      const result = await page(
        target,
        'snapshot',
        c.action === 'search' ? { query: c.query } : {},
        c
      );
      if (result.status === 'needs_user') return result;
      if (
        c.action === 'open' &&
        result.kind === 'navigation' &&
        result.reader_menu &&
        !hasReadingLink(result) &&
        !expandedMenus.has(result.url)
      ) {
        expandedMenus.add(result.url);
        const expanded = await page(target, 'reveal_reading_links', {}, c);
        if (expanded.status === 'needs_user') return expanded;
        if (expanded.acted) continue;
      }
      const sig = signature(result);
      stable = last && signature(last) === sig ? stable + 1 : 0;
      last = result;
      if (result.error && stable >= 2 && (!changed || sig !== before))
        return result;
      const contentReady =
        ['results', 'article'].includes(result.kind) &&
        result.candidates?.length > 0;
      const directArticle = exactIdentifierResult(c, result);
      const queryMatches =
        directArticle ||
        !result.query ||
        c.action !== 'search' ||
        result.query_matches === true ||
        normalizeQuery(result.query) === normalizeQuery(c.query);
      const homeReady =
        !expectedSearchHome ||
        (result.search_ready &&
          result.url &&
          new URL(result.url).origin === new URL(c.url).origin &&
          searchHome.test(new URL(result.url).pathname));
      const resultsReady =
        !expectedResults ||
        directArticle ||
        (result.kind === 'results' &&
          (contentReady || result.no_results === true));
      // A reused companion tab may still expose the preceding document while
      // navigating. Only accept the requested route, with real loaded content.
      const checkTarget =
        c.action === 'open' &&
        (expectedResults || expectedArticle) &&
        /(^|\.)webofscience\.com$/.test(new URL(c.url).hostname);
      const targetReady =
        (!c.navigation_from || result.url !== c.navigation_from) &&
        (!checkTarget ||
          (result.url &&
            new URL(result.url).origin === new URL(c.url).origin &&
            new URL(result.url).pathname.replace(/\/$/, '') ===
              new URL(c.url).pathname.replace(/\/$/, '')));
      const bodyReady =
        !c.expected_body ||
        result.candidates?.some((x) => x.sections?.length) ||
        ['access_denied', 'preview_only'].includes(result.status);
      const readingReady =
        !c.expected_reading ||
        contentReady ||
        hasReadingLink(result) ||
        result.status === 'access_denied';
      if (
        documentReady(result) &&
        (!result.loading || contentReady) &&
        bodyReady &&
        readingReady &&
        queryMatches &&
        homeReady &&
        resultsReady &&
        targetReady &&
        (!expectedArticle || result.kind === 'article') &&
        (!changed || sig !== before || directArticle) &&
        stable >= 2
      )
        return result;
    } catch (e) {
      if (n > 95) throw e;
    }
  }
  if (last?.error) return last;
  if (c.navigation_from && (!last || last.url === c.navigation_from))
    throw Error('全文入口尚未完成跳转，未把原来的题录页当作正文页面');
  if (expectedResults || changed)
    throw Error(
      '检索结果尚未载入完成或仍显示旧检索；未将页面外壳当作空结果，请稍后重试'
    );
  if (expectedArticle)
    throw Error('文献详情尚未载入完成，请稍后重试；未把页面外壳计为已读文献');
  if (expectedSearchHome) throw Error('检索首页尚未载入完成，请稍后重试');
  if (!last || !documentReady(last))
    throw Error(
      '网页仍未载入可识别内容，请稍后重试；尚未取得正文，不能据此判断网站没有全文。'
    );
  return last || { error: '网页载入超时' };
}
async function collectResults(c, result, target = c.tab_id) {
  if (
    result.kind !== 'results' ||
    !/(^|\.)webofscience\.com$/.test(new URL(result.url).hostname)
  )
    return result;
  if (result.no_results) return result;
  const identity = pageIdentity(result);
  const found = new Map((result.candidates || []).map((r) => [r.url, r]));
  const deadline = Date.now() + 35000;
  for (let offset = 0; offset < 100; offset++) {
    checkCommand(c);
    let step = await page(target, 'materialize_results', { offset }, c);
    if (step.status === 'needs_user') return step;
    if (step.done) return { ...result, candidates: Array.from(found.values()) };
    for (
      let retry = 0;
      !step.ready && retry < 50 && Date.now() < deadline;
      retry++
    ) {
      await pause(150);
      checkCommand(c);
      step = await page(target, 'materialize_results', { offset }, c);
      if (step.status === 'needs_user') return step;
    }
    const current = await page(target, 'snapshot', {}, c);
    if (current.status === 'needs_user') return current;
    if (pageIdentity(current) !== identity)
      throw Error('检索页在读取期间发生变化，请重新检索；未混入其他结果');
    for (const row of current.candidates || []) found.set(row.url, row);
    result = current;
    if (!step.ready || Date.now() >= deadline)
      return {
        ...result,
        candidates: Array.from(found.values()),
        message:
          '当前页部分记录尚未载入；以下仅为实际取得的题录，不能视为本页全部结果。'
      };
  }
  return { ...result, candidates: Array.from(found.values()) };
}
async function searchPage(c) {
  const base = c.tab_id;
  for (let attempt = 0; attempt < 2; attempt++) {
    const target = searchTabs.get(base) || base;
    const search = { ...c, tab_id: target };
    lastTab.set(base, target);
    let before;
    try {
      let opening = null;
      if (openingTabs.has(target)) {
        opening = await settle({
          ...search,
          action: 'entry',
          url: openingTabs.get(target)
        });
        if (opening.status !== 'needs_user') openingTabs.delete(target);
      }
      before =
        (opening?.status === 'needs_user' ? opening : null) ||
        (c.action === 'search' ? await prepareSearch(search) : null) ||
        (await page(target, 'snapshot', {}, search));
    } catch (e) {
      // A frozen old document may never run even an immediate read injection.
      // Recover once, before submitting the query; never replay a search click,
      // pagination, download, login or any action that could already have run.
      if (
        e.code !== 'page_response_timeout' ||
        c.action !== 'search' ||
        searchTabs.has(base) ||
        attempt
      )
        throw e;
      checkCommand(c);
      const old = await chrome.tabs.get(target);
      const url = validURL(old.url).href;
      if (old.incognito || !(await permitted(url))) throw e;
      const fresh = await chrome.tabs.create({ url, active: false });
      ownTab(fresh, c);
      searchTabs.set(base, fresh.id);
      openingTabs.set(fresh.id, url);
      checkCommand(c);
      continue;
    }
    if (before.status === 'needs_user')
      return { ...before, retry_action: true };
    const acted = await page(target, c.action, { query: c.query }, search);
    return acted.reuse_results || acted.await_results
      ? collectResults(search, await settle(search))
      : acted.acted
        ? collectResults(search, await settle(search, signature(before), true))
        : acted;
  }
  throw Error('检索页仍无响应，请稍后重试。');
}
async function prepareSearch(c) {
  let navigations = 0;
  for (let n = 0; n < 60; n++) {
    checkCommand(c);
    const entry = await page(c.tab_id, 'search_entry', {}, c);
    if (entry.status === 'needs_user') return { ...entry, retry_action: true };
    if (entry.error) throw Error(entry.error);
    if (entry.wait) {
      await pause(350);
      continue;
    }
    if (!entry.navigate) return null;
    if (++navigations > 3) break;
    const old = validURL((await chrome.tabs.get(c.tab_id)).url),
      dest = validURL(entry.navigate);
    const family = (u) =>
      ['cnki.net', 'webofscience.com'].find(
        (h) => u.hostname === h || u.hostname.endsWith('.' + h)
      );
    if (
      !(
        old.origin === dest.origin ||
        (family(old) && family(old) === family(dest))
      ) ||
      !(await permitted(dest.href))
    )
      throw Error('检索入口不可用，请检查浏览器连接授权');
    checkCommand(c);
    await chrome.tabs.update(c.tab_id, { url: dest.href });
    const result = await settle({ ...c, action: 'entry', url: dest.href });
    if (result.status === 'needs_user')
      return { ...result, retry_action: true };
  }
  throw Error('尚未到达可用的检索页，请先在网站中打开检索页面');
}
async function collectReadingPages(c, result, target) {
  if (!result.paged_reader || result.kind !== 'article') return result;
  const identity = result.paged_reader.id;
  const pages = result.paged_reader.pages;
  const sections = new Map(
    (result.candidates[0]?.sections || []).map((s) => [s.title, s])
  );
  const deadline = Math.min(
    Date.now() + 60000,
    (c.deadline || Infinity) - 1500
  );
  for (const number of pages.slice(0, 200)) {
    if (sections.has('PDF file page ' + number)) continue;
    checkCommand(c);
    if (Date.now() >= deadline) break;
    const moved = await page(
      target,
      'materialize_pdf_page',
      { page: number },
      c
    );
    if (moved.status === 'needs_user' || moved.status === 'access_denied')
      return moved;
    if (moved.error) break;
    // A cold reader may need several seconds to fetch/render its text layer in
    // a background tab. Keep the command deadline; do not bring it forward.
    for (let retry = 0; retry < 60 && Date.now() < deadline; retry++) {
      await pause(150);
      checkCommand(c);
      const snapshot = await page(target, 'snapshot', {}, c);
      if (
        snapshot.status === 'needs_user' ||
        snapshot.status === 'access_denied'
      )
        return snapshot;
      if (snapshot.paged_reader?.id !== identity)
        throw Error('阅读期间文献发生变化，未混入其他论文的正文。');
      for (const section of snapshot.candidates[0]?.sections || [])
        sections.set(section.title, section);
      result = snapshot;
      if (sections.has('PDF file page ' + number)) break;
    }
  }
  const loaded = pages.filter((p) => sections.has('PDF file page ' + p));
  let remaining = 500000;
  const body = loaded
    .map((p) => {
      const section = sections.get('PDF file page ' + p);
      const text = section.text.slice(0, Math.max(0, remaining));
      remaining -= section.text.length;
      return { ...section, text };
    })
    .filter((s) => s.text);
  // Earlier pages can arrive while later pages load. Judge the final merged
  // text, rather than retaining an earlier transient "page missing" state.
  const complete =
    loaded.length === pages.length &&
    remaining >= 0 &&
    !result.paged_reader.text_truncated;
  return {
    ...result,
    candidates: [
      {
        ...result.candidates[0],
        sections: body,
        body_truncated: !complete
      }
    ],
    paged_reader: { ...result.paged_reader, loaded },
    ...(!complete
      ? {
          message:
            '阅读器部分页面尚未取得文字；仅返回实际读取的页，不能据此判断账号无全文权限。'
        }
      : {})
  };
}
async function openReading(c) {
  let result, navigationFrom;
  const target = validURL(c.url).href;
  if (!(await permitted(target))) {
    result = { error: '浏览器的网站访问授权已被撤销，请重新授权连接浏览器。' };
  } else {
    // Keep the result list, query and pagination intact in the chosen tab.
    // Reading uses one reusable companion tab in the same browser profile.
    let read = readingTabs.get(c.tab_id);
    if (read)
      try {
        await chrome.tabs.get(read);
      } catch (_) {
        read = null;
      }
    checkCommand(c);
    const start = c.from_url ? validURL(c.from_url).href : target;
    if (!(await permitted(start))) throw Error('全文入口所在网页未授权');
    if (!read) {
      const tab = await chrome.tabs.create({ url: start, active: false });
      ownTab(tab, c);
      read = tab.id;
      readingTabs.set(c.tab_id, read);
    } else if ((await chrome.tabs.get(read)).url !== start) {
      navigationFrom = (await chrome.tabs.get(read)).url;
      checkCommand(c);
      await chrome.tabs.update(read, { url: start });
    }
    lastTab.set(c.tab_id, read);
    if (c.from_url) {
      const parent = await settle(
        {
          ...c,
          url: start,
          expected_body: false,
          navigation_from: navigationFrom
        },
        '',
        false,
        read
      );
      navigationFrom = parent.url;
      if (parent.status === 'needs_user')
        return { ...parent, retry_action: true };
      if (parent.status === 'access_denied') return parent;
      const prior = new Set((await chrome.tabs.query({})).map((t) => t.id));
      const followed = await page(read, 'follow_link', { url: target }, c);
      if (followed.status === 'needs_user')
        return { ...followed, retry_action: true };
      if (followed.navigate === target) {
        checkCommand(c);
        await chrome.tabs.update(read, { url: target });
      } else if (!followed.acted)
        throw Error(followed.error || '全文入口尚未打开');
      for (let n = 0; n < 30; n++) {
        checkCommand(c);
        const child = (await chrome.tabs.query({})).find(
          (t) => !prior.has(t.id) && t.openerTabId === read && !t.incognito
        );
        if (child) {
          const oldRead = read;
          read = child.id;
          ownTab(child, c);
          readingTabs.set(c.tab_id, read);
          const owner = ownedTabs.get(oldRead);
          if (owner) await closeOwnedTab(oldRead, owner);
          break;
        }
        if ((await chrome.tabs.get(read)).url !== start) break;
        await pause(100);
      }
    }
    lastTab.set(c.tab_id, read);
    result = await collectResults(
      c,
      await settle({ ...c, navigation_from: navigationFrom }, '', false, read),
      read
    );
    result = await collectReadingPages(c, result, read);
  }

  return result;
}
async function run(c) {
  if (!c.lease_id || ['cancel', 'finish_research'].includes(c.action))
    return execute(c);
  if (!active(c)) return;
  if (!taskTabs.has(c.lease_id)) taskTabs.set(c.lease_id, new Set());
  taskTabs.get(c.lease_id).add(c.tab_id);
  const owner = ownedTabs.get(c.tab_id);
  if (owner && !owner.lease) owner.lease = c.lease_id;
  if (!taskRuns.has(c.lease_id)) taskRuns.set(c.lease_id, new Set());
  const pending = taskRuns.get(c.lease_id);
  const operation = execute(c);
  pending.add(operation);
  try {
    return await operation;
  } finally {
    pending.delete(operation);
    if (!pending.size) taskRuns.delete(c.lease_id);
  }
}
async function execute(c) {
  if (c.action === 'cancel') {
    cancelled.add(c.target);
    return;
  }
  if (!active(c)) return;
  if (c.action === 'finish_research') {
    const targetPort = port;
    const result = await finishResearch(c).catch(() => ({ minimized: 0 }));
    if (enabled && targetPort === port && c.generation === epoch)
      targetPort?.postMessage({ type: 'result', id: c.id, result });
    return;
  }
  c.deadline = Date.now() + 80000;
  const targetPort = port;
  if (c.action === 'create_tab') {
    let terminal, created;
    try {
      const url = validURL(c.url).href;
      if (!(await permitted(url))) throw Error('浏览器尚未授权连接');
      if (!active(c)) return;
      const t = await chrome.tabs.create({ url, active: false });
      ownTab(t, c);
      created = t.id;
      openingTabs.set(t.id, url);
      terminal = { tab: { id: t.id, url, title: t.title || '' } };
    } catch (e) {
      terminal = { error: e.message };
    } finally {
      const wasCancelled = !active(c);
      if (wasCancelled && created != null) {
        const owner = ownedTabs.get(created);
        if (owner) await closeOwnedTab(created, owner);
      }
      cancelled.delete(c.id);
      if (enabled && targetPort === port && c.generation === epoch)
        targetPort?.postMessage({
          type: 'result',
          id: c.id,
          result: wasCancelled ? { status: 'cancelled' } : terminal
        });
      state().catch(() => {});
    }
    return;
  }
  if (busy.has(c.tab_id)) {
    port?.postMessage({
      type: 'result',
      id: c.id,
      result: { error: '此网页仍在完成上一次操作，请稍后重试' }
    });
    return;
  }
  busy.add(c.tab_id);
  let terminal;
  try {
    let t = await chrome.tabs.get(c.tab_id),
      result;
    // Browser-created tabs briefly have no committed URL. Validate the actual
    // destination after it commits, rather than treating that interval as an
    // invalid URL or silently substituting the requested address.
    if (openingTabs.has(c.tab_id)) {
      for (let n = 0; (!t.url || t.url === 'about:blank') && n < 100; n++) {
        checkCommand(c);
        await pause(100);
        t = await chrome.tabs.get(c.tab_id);
      }
      if (!t.url || t.url === 'about:blank')
        throw Error('新网页尚未载入，请稍后重试；尚未读取论文内容。');
    }
    if (t.incognito || !(await permitted(t.url)))
      throw Error('此网页不在已授权浏览器中');
    if (['read_pdf', 'pdf_chunk', 'pdf_release'].includes(c.action)) {
      result = await pdfCommand(c);
    } else if (c.action === 'open') {
      result = await openReading(c);
    } else if (c.action === 'search' || c.action === 'next') {
      result = await searchPage(c);
    } else if (c.action === 'snapshot') {
      const target = lastTab.get(c.tab_id) || c.tab_id;
      result = await page(target, 'snapshot', {}, c);
      if (result.kind === 'results')
        result = await collectResults(c, result, target);
      result = await collectReadingPages(c, result, target);
    } else throw Error('不支持的浏览器操作');
    terminal = result;
  } catch (e) {
    terminal = { error: e.message };
  } finally {
    const wasCancelled = !active(c);
    if (c.lease_id && !wasCancelled) {
      if (terminal?.status === 'needs_user') {
        const alreadyWaiting = needsUser.has(c.lease_id);
        needsUser.add(c.lease_id);
        const tabId = lastTab.get(c.tab_id) || c.tab_id;
        try {
          if (!alreadyWaiting) await revealResearchTab(tabId, c);
        } catch (_) {
          /* A closed tab cannot be revealed; still send the terminal reply. */
        }
      } else needsUser.delete(c.lease_id);
    }
    busy.delete(c.tab_id);
    cancelled.delete(c.id);
    // Terminal replies release the backend queue. Publish only after the old
    // runner is finished, including cancellation; never send results to a new host.
    if (enabled && targetPort === port && c.generation === epoch)
      targetPort?.postMessage({
        type: 'result',
        id: c.id,
        result: wasCancelled ? { status: 'cancelled' } : terminal
      });
    state().catch(() => {});
  }
}
chrome.runtime.onMessage.addListener((m, s, reply) => {
  if (s.id !== chrome.runtime.id) return;
  (async () => {
    await ready;
    if (m.type === 'status')
      return { build: BUILD, enabled, connected, error, tabs: await tabs() };
    if (m.type === 'connect') {
      if (!(await chrome.permissions.contains(ACCESS)))
        throw Error(
          '浏览器的网站访问权限未开启，请在扩展管理页面允许访问所有网站。'
        );
      userPaused = false;
      enabled = true;
      await chrome.storage.local.set({
        browserEnabled: true,
        browserPaused: false
      });
      await armReconnect();
      clearTimeout(retryTimer);
      retryTimer = null;
      retryDelay = 1000;
      if (port) await state();
      else await connect();
      return { ok: true };
    }
    if (m.type === 'disconnect') {
      await disable();
      return { ok: true };
    }
    return { error: '未知请求' };
  })().then(reply, (e) => reply({ error: e.message }));
  return true;
});
chrome.tabs.onRemoved.addListener((id) => {
  ownedTabs.delete(id);
  readingTabs.delete(id);
  searchTabs.delete(id);
  lastTab.delete(id);
  openingTabs.delete(id);
  for (const [base, search] of searchTabs)
    if (search === id) {
      searchTabs.delete(base);
      if (lastTab.get(base) === id) lastTab.delete(base);
    }
  for (const [base, read] of readingTabs)
    if (read === id) {
      readingTabs.delete(base);
      lastTab.delete(base);
    }
  changed();
});
chrome.tabs.onCreated.addListener(changed);
chrome.tabs.onActivated?.addListener(({ tabId }) => {
  const owner = ownedTabs.get(tabId);
  if (owner) owner.keep = true;
  changed();
});
chrome.tabs.onUpdated.addListener((id, info) => {
  if (
    info.url ||
    info.status === 'complete' ||
    info.title ||
    'discarded' in info ||
    'frozen' in info
  )
    changed();
});
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === RECONNECT) ready.then(() => connect()).catch(() => {});
});
chrome.runtime.onStartup.addListener(() =>
  ready.then(() => connect()).catch(() => {})
);
chrome.runtime.onInstalled?.addListener(() =>
  ready.then(() => connect()).catch(() => {})
);
chrome.permissions.onAdded?.addListener(() =>
  ready
    .then(async () => {
      if (userPaused || !(await chrome.permissions.contains(ACCESS))) return;
      enabled = true;
      await chrome.storage.local.set({
        browserEnabled: true,
        browserPaused: false
      });
      await armReconnect();
      await connect();
    })
    .catch(() => {})
);
chrome.permissions.onRemoved.addListener(() =>
  ready
    .then(async () => {
      if (enabled && !(await chrome.permissions.contains(ACCESS)))
        await disable(false);
    })
    .catch(() => {})
);
