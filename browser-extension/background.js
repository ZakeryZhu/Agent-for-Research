'use strict';
importScripts('adapter.js');
const HOST = 'org.zoteroresearchagent.browser';
const BUILD = '20261206.fulltext1';
const ACCESS = { origins: ['https://*/*'] },
  RECONNECT = 'browser-reconnect';
let port = null,
  connected = false,
  error = '',
  enabled = false,
  epoch = 0,
  retryTimer = null,
  retryDelay = 1000,
  stateTimer = null;
let busy = new Set(),
  cancelled = new Set(),
  readingTabs = new Map(),
  lastTab = new Map(),
  openingTabs = new Map();
const researchWindows = new Map(),
  reveals = new Map(),
  releasedLeases = new Set(),
  needsUser = new Set();
const pdfFiles = new Map();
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
  const saved = await chrome.storage.local.get('browserEnabled');
  enabled = saved.browserEnabled === true;
  // Old per-page permission is never silently expanded during an update.
  await chrome.storage.session.remove('approved');
  await chrome.storage.local.remove('pendingUpdate');
  if (enabled && (await chrome.permissions.contains(ACCESS))) {
    await armReconnect();
    await connect();
  } else if (enabled) await disable();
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
    companions = new Set(readingTabs.values());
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
async function disable() {
  enabled = false;
  epoch++;
  connected = false;
  error = '';
  clearTimeout(retryTimer);
  retryTimer = null;
  researchWindows.clear();
  needsUser.clear();
  await chrome.storage.local.set({ browserEnabled: false });
  await chrome.alarms.clear(RECONNECT);
  const old = port;
  port = null;
  old?.disconnect();
  chrome.action.setBadgeText({ text: '' });
}
async function connect() {
  if (port || !enabled) return;
  if (!(await chrome.permissions.contains(ACCESS))) {
    await disable();
    error = '浏览器授权已撤销，请重新授权连接浏览器';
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
    researchWindows.clear();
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
          () => reject(Error('网页响应超时，未继续提交过期操作，请稍后重试')),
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
async function revealResearchTab(tabId, url, c, force = false) {
  const operation = revealResearchWindow(tabId, url, c, force);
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
async function revealResearchWindow(tabId, url, c, _force = false) {
  // Wake the task's chosen site in either browser. Publisher search and reader
  // pages can suspend rendering too; this is not limited to CNKI and WoS.
  checkCommand(c);
  const original = await chrome.tabs.get(tabId);
  checkCommand(c);
  if (c.lease_id) {
    if (!researchWindows.has(c.lease_id))
      researchWindows.set(c.lease_id, new Set());
    researchWindows.get(c.lease_id).add(original.windowId);
  }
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
  if (!c.lease_id) return { minimized: 0 };
  releasedLeases.add(c.lease_id);
  for (const [ticket, file] of pdfFiles)
    if (file.lease === c.lease_id) pdfFiles.delete(ticket);
  // Late cancellation cannot re-focus a window after it has been minimized.
  await Promise.allSettled([...(reveals.get(c.lease_id) || [])]);
  const windows = researchWindows.get(c.lease_id) || [];
  researchWindows.delete(c.lease_id);
  const waiting = needsUser.delete(c.lease_id);
  let minimized = 0;
  for (const id of windows) {
    if (waiting || [...researchWindows.values()].some((ids) => ids.has(id)))
      continue;
    try {
      await chrome.windows.update(id, { state: 'minimized' });
      minimized++;
    } catch (_) {
      /* The user may already have closed this window. */
    }
  }
  // Commands live at most 80 seconds; retain recent tombstones for late work.
  setTimeout(() => releasedLeases.delete(c.lease_id), 120000);
  return { minimized };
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
      const contentReady =
        ['results', 'article'].includes(result.kind) &&
        result.candidates?.length > 0;
      const queryMatches =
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
        (!changed || sig !== before) &&
        stable >= 2
      )
        return result;
    } catch (e) {
      if (n > 95) throw e;
    }
  }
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
      read = (await chrome.tabs.create({ url: start, active: false })).id;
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
          readingTabs.set(c.tab_id, read);
          // The old companion was created by this task; keep the user's result tab.
          await chrome.tabs.remove(oldRead).catch(() => {});
          break;
        }
        if ((await chrome.tabs.get(read)).url !== start) break;
        await pause(100);
      }
    }
    await revealResearchTab(read, target, c);
    lastTab.set(c.tab_id, read);
    result = await collectResults(
      c,
      await settle({ ...c, navigation_from: navigationFrom }, '', false, read),
      read
    );
  }

  return result;
}
async function run(c) {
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
    let terminal;
    try {
      const url = validURL(c.url).href;
      if (!(await permitted(url))) throw Error('浏览器尚未授权连接');
      if (!active(c)) return;
      const t = await chrome.tabs.create({ url, active: false });
      openingTabs.set(t.id, url);
      terminal = { tab: { id: t.id, url, title: t.title || '' } };
    } catch (e) {
      terminal = { error: e.message };
    } finally {
      const wasCancelled = !active(c);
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
      lastTab.set(c.tab_id, c.tab_id);
      await revealResearchTab(c.tab_id, t.url, c);
      let opening = null;
      if (openingTabs.has(c.tab_id)) {
        opening = await settle({
          ...c,
          action: 'entry',
          url: openingTabs.get(c.tab_id)
        });
        if (opening.status !== 'needs_user') openingTabs.delete(c.tab_id);
      }
      const before =
        (opening?.status === 'needs_user' ? opening : null) ||
        (c.action === 'search' ? await prepareSearch(c) : null) ||
        (await page(c.tab_id, 'snapshot', {}, c));
      if (before.status === 'needs_user')
        result = { ...before, retry_action: true };
      else {
        const acted = await page(c.tab_id, c.action, { query: c.query }, c);
        result =
          acted.reuse_results || acted.await_results
            ? await collectResults(c, await settle(c))
            : acted.acted
              ? await collectResults(
                  c,
                  await settle(c, signature(before), true)
                )
              : acted;
      }
    } else if (c.action === 'snapshot') {
      const target = lastTab.get(c.tab_id) || c.tab_id;
      await revealResearchTab(target, (await chrome.tabs.get(target)).url, c);
      result = await page(target, 'snapshot', {}, c);
      if (result.kind === 'results')
        result = await collectResults(c, result, target);
    } else throw Error('不支持的浏览器操作');
    terminal = result;
  } catch (e) {
    terminal = { error: e.message };
  } finally {
    const wasCancelled = !active(c);
    if (c.lease_id && !wasCancelled) {
      if (terminal?.status === 'needs_user') {
        needsUser.add(c.lease_id);
        const tabId = lastTab.get(c.tab_id) || c.tab_id;
        try {
          await revealResearchTab(
            tabId,
            (await chrome.tabs.get(tabId)).url,
            c,
            true
          );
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
        throw Error('请先一次性授予浏览器的网站访问权限');
      enabled = true;
      await chrome.storage.local.set({ browserEnabled: true });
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
  readingTabs.delete(id);
  lastTab.delete(id);
  openingTabs.delete(id);
  for (const [base, read] of readingTabs)
    if (read === id) {
      readingTabs.delete(base);
      lastTab.delete(base);
    }
  changed();
});
chrome.tabs.onCreated.addListener(changed);
chrome.tabs.onActivated?.addListener(changed);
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
chrome.permissions.onRemoved.addListener(() =>
  ready
    .then(async () => {
      if (enabled && !(await chrome.permissions.contains(ACCESS)))
        await disable();
    })
    .catch(() => {})
);
