const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const source = fs.readFileSync(
  path.join(__dirname, '../browser-extension/background.js'),
  'utf8'
);
const build = source.match(/const\s+BUILD\s*=\s*['"]([^'"]+)['"]/)[1];
function event() {
  return {
    handlers: [],
    addListener(f) {
      this.handlers.push(f);
    }
  };
}
const messages = [],
  scripts = [],
  navigations = [],
  created = [],
  approvedSites = new Set(['https://*/*']),
  map = new Map([
    [
      21,
      {
        id: 21,
        url: 'https://kns.cnki.net/search',
        title: 'CNKI',
        status: 'complete'
      }
    ]
  ]);
const port = {
  onDisconnect: event(),
  onMessage: event(),
  postMessage(m) {
    messages.push(m);
  },
  disconnect() {}
};
let searchDone = false,
  wosSearch = false,
  wosLoaded = 3,
  articleShells = 0,
  entrySnapshots = 0;
const chrome = {
  storage: {
    local: {
      get: async () => ({}),
      set: async () => {},
      remove: async () => {}
    },
    session: {
      get: async () => ({}),
      set: async () => {},
      remove: async () => {}
    }
  },
  runtime: {
    id: 'test-extension',
    onMessage: event(),
    onStartup: event(),
    connectNative: () => port
  },
  action: { setBadgeText: () => {} },
  alarms: { create: async () => {}, clear: async () => {}, onAlarm: event() },
  permissions: {
    onRemoved: event(),
    contains: async ({ origins }) =>
      origins.every(
        (x) => approvedSites.has(x) || approvedSites.has('https://*/*')
      )
  },
  tabs: {
    query: async () => Array.from(map.values()),
    get: async (id) => {
      if (!map.has(id)) throw Error('closed');
      return map.get(id);
    },
    update: async (id, args) => {
      navigations.push({ id, ...args });
      Object.assign(map.get(id), args);
      return map.get(id);
    },
    create: async (args) => {
      const t = {
        id: 99,
        windowId: 7,
        status: 'complete',
        title: 'Paper',
        ...args
      };
      map.set(99, t);
      created.push(t);
      return t;
    },
    remove: async (id) => {
      map.delete(id);
      chrome.tabs.onRemoved.handlers.forEach((f) => f(id));
    },
    onCreated: event(),
    onRemoved: event(),
    onUpdated: event()
  },
  windows: { get: async () => ({ state: 'normal' }), update: async () => ({}) },
  scripting: {
    executeScript: async ({ target, args }) => {
      scripts.push({ tab: target.tabId, action: args[0] });
      if (args[0] === 'follow_link') {
        assert.equal(map.get(target.tabId).url, 'https://kns.cnki.net/record');
        map.set(100, {
          id: 100,
          openerTabId: target.tabId,
          windowId: 7,
          url: args[1].url,
          status: 'complete'
        });
        return [{ result: { acted: true } }];
      }
      if (target.tabId === 100)
        return [
          {
            result: {
              kind: 'article',
              url: map.get(100).url,
              candidates: [
                {
                  title: 'New',
                  url: map.get(100).url,
                  sections: [
                    { title: 'Conclusion', text: 'Verified complete body' }
                  ]
                }
              ]
            }
          }
        ];
      if (target.tabId === 99 && map.get(99).url.includes('/full-record/')) {
        articleShells++;
        return [
          {
            result: {
              kind: articleShells <= 5 ? 'navigation' : 'article',
              loading: false,
              url: map.get(99).url,
              candidates:
                articleShells <= 5
                  ? []
                  : [
                      {
                        title: 'Rhetoric 1',
                        url: map.get(99).url,
                        abstract: 'Actual abstract'
                      }
                    ]
            }
          }
        ];
      }
      if (target.tabId === 33) {
        if (args[0] === 'search_entry')
          return [
            {
              result: map.get(33).url.includes('/record/')
                ? {
                    navigate:
                      'https://www.webofscience.com/wos/woscc/smart-search'
                  }
                : { ready: true }
            }
          ];
        if (args[0] === 'search') {
          if (wosSearch) return [{ result: { reuse_results: true } }];
          wosSearch = true;
          return [{ result: { acted: true } }];
        }
        if (args[0] === 'materialize_results') {
          const offset = args[1].offset;
          if (offset >= 10) return [{ result: { done: true } }];
          wosLoaded = Math.max(wosLoaded, offset + 1);
          return [{ result: { ready: true, count: 10 } }];
        }
        if (!wosSearch) {
          entrySnapshots++;
          return [
            {
              result: {
                kind: entrySnapshots <= 5 ? 'results' : 'navigation',
                search_ready: entrySnapshots > 5,
                loading: false,
                url: map.get(33).url,
                candidates:
                  entrySnapshots <= 5
                    ? [
                        {
                          title: 'Old result',
                          url: 'https://www.webofscience.com/record/old'
                        }
                      ]
                    : []
              }
            }
          ];
        }
        return [
          {
            result: {
              kind: 'results',
              loading: true,
              url: map.get(33).url,
              candidates: Array.from(
                { length: wosSearch ? wosLoaded : 0 },
                (_, n) => ({
                  title: 'Rhetoric ' + n,
                  url: 'https://www.webofscience.com/record/' + n
                })
              )
            }
          }
        ];
      }
      if (args[0] === 'search' || args[0] === 'next') {
        searchDone = true;
        return [{ result: { acted: true } }];
      }
      return [
        {
          result: {
            kind: target.tabId === 99 ? 'article' : 'results',
            url: map.get(target.tabId).url,
            candidates: searchDone
              ? [{ title: 'New', url: 'https://kns.cnki.net/record' }]
              : []
          }
        }
      ];
    }
  }
};
const context = {
  chrome,
  URL,
  Map,
  Set,
  Promise,
  navigator: {
    userAgent: process.argv[2] === 'Edge' ? 'Edg/143' : 'Chrome/143'
  },
  clearTimeout,
  setTimeout: (fn, ms) => setTimeout(fn, ms >= 350 ? 2 : ms),
  importScripts() {},
  researchPage() {}
};
vm.createContext(context);
vm.runInContext(source, context);
const request = (m) =>
  new Promise((resolve) =>
    chrome.runtime.onMessage.handlers[0](m, { id: 'test-extension' }, resolve)
  );
const command = (c) => port.onMessage.handlers[0]({ command: c });
async function wait(fn) {
  for (let i = 0; i < 300; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 2));
  }
  throw Error('timeout');
}
(async () => {
  await request({ type: 'connect', tab: 21 });
  await wait(() => messages.some((m) => m.type === 'hello'));
  assert.equal(
    messages.find((m) => m.type === 'hello').browser,
    process.argv[2] || 'Chrome'
  );
  command({ id: 's', tab_id: 21, action: 'search', query: '阎连科' });
  await wait(() => messages.some((m) => m.id === 's'));
  assert.equal(messages.find((m) => m.id === 's').result.kind, 'results');
  command({
    id: 'open',
    tab_id: 21,
    action: 'open',
    url: 'https://kns.cnki.net/record'
  });
  await wait(() => messages.some((m) => m.id === 'open'));
  assert.equal(created.length, 1);
  assert.equal(map.get(21).url, 'https://kns.cnki.net/search');
  assert.equal(messages.find((m) => m.id === 'open').result.kind, 'article');
  command({
    id: 'follow',
    tab_id: 21,
    action: 'open',
    url: 'https://kns.cnki.net/reader/xml?paper=1',
    from_url: 'https://kns.cnki.net/record',
    expected_body: true
  });
  await wait(() => messages.some((m) => m.id === 'follow'));
  assert.equal(
    messages.find((m) => m.id === 'follow').result.candidates[0].sections[0]
      .text,
    'Verified complete body'
  );
  assert.ok(scripts.some((m) => m.action === 'follow_link'));
  assert.equal(map.get(21).url, 'https://kns.cnki.net/search');
  assert.ok(
    !navigations.some(
      (n) => n.url === 'https://kns.cnki.net/reader/xml?paper=1'
    )
  );
  command({ id: 'page2', tab_id: 21, action: 'next' });
  await wait(() => messages.some((m) => m.id === 'page2'));
  assert.ok(scripts.some((m) => m.tab === 21 && m.action === 'next'));
  assert.equal(created.length, 1);
  command({
    id: 'unapproved',
    tab_id: 21,
    action: 'open',
    url: 'https://127.0.0.1/paper'
  });
  await wait(() => messages.some((m) => m.id === 'unapproved'));
  assert.ok(
    messages.find((m) => m.id === 'unapproved').result.error.includes('HTTPS')
  );
  assert.equal(created.length, 1);
  command({
    id: 'cancelled',
    tab_id: 21,
    action: 'open',
    url: 'https://kns.cnki.net/other'
  });
  command({ action: 'cancel', target: 'cancelled', tab_id: 21 });
  await new Promise((r) => setTimeout(r, 60));
  assert.ok(
    messages.some(
      (m) => m.id === 'cancelled' && m.result.status === 'cancelled'
    )
  );
  assert.ok(!messages.some((m) => m.id === 'cancelled' && m.result.kind));
  command({ id: 'wrong-tab', tab_id: 22, action: 'snapshot' });
  await wait(() => messages.some((m) => m.id === 'wrong-tab'));
  assert.ok(messages.find((m) => m.id === 'wrong-tab').result.error);
  assert.ok(!scripts.some((m) => m.tab === 22));
  map.set(33, {
    id: 33,
    windowId: 7,
    url: 'https://www.webofscience.com/record/123',
    title: 'WoS',
    status: 'complete'
  });
  // A newly opened WoS page works under the original browser authorization.
  command({ id: 'wos', tab_id: 33, action: 'search', query: 'rhetoric' });
  await wait(() => messages.some((m) => m.id === 'wos'));
  assert.equal(
    messages.find((m) => m.id === 'wos').result.candidates.length,
    10
  );
  assert.equal(
    map.get(33).url,
    'https://www.webofscience.com/wos/woscc/smart-search'
  );
  assert.ok(entrySnapshots > 5);
  assert.equal((await request({ type: 'status' })).build, build);
  command({
    id: 'wos-open',
    tab_id: 33,
    action: 'open',
    url: 'https://www.webofscience.com/wos/woscc/full-record/WOS:123'
  });
  await wait(() => messages.some((m) => m.id === 'wos-open'));
  assert.ok(articleShells > 5);
  assert.equal(
    messages.find((m) => m.id === 'wos-open').result.kind,
    'article'
  );
  assert.equal(
    messages.find((m) => m.id === 'wos-open').result.candidates[0].abstract,
    'Actual abstract'
  );
  command({ id: 'wos-retry', tab_id: 33, action: 'search', query: 'rhetoric' });
  await wait(() => messages.some((m) => m.id === 'wos-retry'));
  assert.equal(
    messages.find((m) => m.id === 'wos-retry').result.candidates.length,
    10
  );
  assert.ok(
    scripts.some((m) => m.tab === 33 && m.action === 'materialize_results')
  );
  // A newly created tab can report an empty URL before navigation commits,
  // especially in Edge. Opening a paper must wait for that initial commit.
  let nextCreated = 201,
    pendingReads = 0;
  chrome.tabs.create = async (args) => {
    const t = { id: nextCreated++, windowId: 7, ...args };
    if (t.id === 201) {
      t.pendingUrl = t.url;
      t.url = '';
    }
    map.set(t.id, t);
    return t;
  };
  const getTab = chrome.tabs.get;
  chrome.tabs.get = async (id) => {
    const t = await getTab(id);
    if (id === 201 && ++pendingReads >= 3) t.url = t.pendingUrl;
    return t;
  };
  command({
    id: 'new-publisher',
    action: 'create_tab',
    url: 'https://publisher.example/article'
  });
  await wait(() => messages.some((m) => m.id === 'new-publisher'));
  command({
    id: 'new-publisher-read',
    tab_id: 201,
    action: 'open',
    url: 'https://publisher.example/article'
  });
  await wait(() => messages.some((m) => m.id === 'new-publisher-read'));
  assert.ok(
    !messages.find((m) => m.id === 'new-publisher-read').result.error,
    JSON.stringify(messages.find((m) => m.id === 'new-publisher-read').result)
  );
  assert.ok(pendingReads >= 3);
  // Generic publisher redirects can show a stable empty document before HTML
  // arrives. It must not be returned as a successfully opened, unreadable page.
  const injectBeforeShell = chrome.scripting.executeScript;
  let genericShells = 0;
  chrome.scripting.executeScript = async (input) => {
    if (input.target.tabId === 202 && input.args[0] === 'snapshot') {
      genericShells++;
      return [
        {
          result: {
            url: map.get(202).url,
            kind: genericShells <= 5 ? 'navigation' : 'article',
            candidates:
              genericShells <= 5
                ? []
                : [
                    {
                      title: 'Actual publisher paper',
                      sections: [{ title: 'Results', text: 'Actual body' }]
                    }
                  ],
            links:
              genericShells <= 5
                ? [
                    {
                      text: 'Privacy Policy',
                      url: 'https://example.org/privacy'
                    },
                    { text: 'reCAPTCHA', url: 'https://example.org/captcha' }
                  ]
                : []
          }
        }
      ];
    }
    return injectBeforeShell(input);
  };
  command({
    id: 'publisher-shell',
    tab_id: 201,
    action: 'open',
    url: 'https://publisher.example/delayed'
  });
  await wait(() => messages.some((m) => m.id === 'publisher-shell'));
  assert.ok(genericShells > 5);
  assert.equal(
    messages.find((m) => m.id === 'publisher-shell').result.kind,
    'article'
  );
  chrome.scripting.executeScript = async (input) =>
    input.target.tabId === 202 && input.args[0] === 'snapshot'
      ? [
          {
            result: {
              url: map.get(202).url,
              kind: 'navigation',
              candidates: [],
              links: []
            }
          }
        ]
      : injectBeforeShell(input);
  command({
    id: 'publisher-empty',
    tab_id: 201,
    action: 'open',
    url: 'https://publisher.example/empty'
  });
  await wait(() => messages.some((m) => m.id === 'publisher-empty'));
  assert.ok(
    messages
      .find((m) => m.id === 'publisher-empty')
      .result.error.includes('尚未取得正文')
  );
  let viewerSnapshots = 0,
    viewerMenu = false,
    viewerExpansions = 0;
  chrome.scripting.executeScript = async (input) => {
    if (input.target.tabId === 202) {
      if (input.args[0] === 'reveal_reading_links') {
        viewerMenu = true;
        viewerExpansions++;
        return [{ result: { acted: true } }];
      }
      if (input.args[0] === 'snapshot') {
        viewerSnapshots++;
        return [
          {
            result: {
              url: map.get(202).url,
              kind: 'navigation',
              candidates: [],
              reader_menu: viewerSnapshots > 5,
              links: viewerMenu
                ? [
                    {
                      text: 'PDF • 305.1 KB',
                      url: 'https://publisher.example/document.pdf'
                    }
                  ]
                : [
                    {
                      text: 'Skip to content',
                      url: 'https://publisher.example/reader#'
                    },
                    { text: 'Home Page', url: 'https://publisher.example/' }
                  ]
            }
          }
        ];
      }
    }
    return injectBeforeShell(input);
  };
  command({
    id: 'publisher-reader',
    tab_id: 201,
    action: 'open',
    url: 'https://publisher.example/reader',
    expected_reading: true
  });
  await wait(() => messages.some((m) => m.id === 'publisher-reader'));
  assert.ok(
    viewerSnapshots > 5,
    'viewer shell links must not finish reading before its controls appear'
  );
  assert.equal(viewerExpansions, 1);
  assert.equal(
    messages.find((m) => m.id === 'publisher-reader').result.links[0].text,
    'PDF • 305.1 KB'
  );
  chrome.scripting.executeScript = injectBeforeShell;
  // Exercise lazy PDF pages without waiting through real rendering delays.
  const beforePDFTimer = context.setTimeout;
  context.setTimeout = (fn, ms) => setTimeout(fn, ms >= 150 ? 2 : ms);
  let pdfPage = 1,
    lateFirstPage = false;
  const pageMoves = [];
  chrome.scripting.executeScript = async (input) => {
    const url = map.get(input.target.tabId)?.url || '';
    if (input.target.tabId === 202 && url.includes('/reader/flowpdf')) {
      if (input.args[0] === 'materialize_pdf_page') {
        pdfPage = input.args[1].page;
        pageMoves.push(pdfPage);
        return [{ result: { acted: true, url } }];
      }
      return [
        {
          result: {
            url,
            kind: 'article',
            paged_reader: {
              id: 'same-paper',
              pages: [1, 2, 3],
              loaded: lateFirstPage && pdfPage === 1 ? [] : [pdfPage]
            },
            candidates: [
              {
                title: 'Observed paper',
                url,
                body_truncated: true,
                sections:
                  lateFirstPage && pdfPage === 1
                    ? []
                    : [
                        ...(lateFirstPage && pdfPage === 2
                          ? [
                              {
                                title: 'PDF file page 1',
                                text: 'Original page 1'
                              }
                            ]
                          : []),
                        {
                          title: 'PDF file page ' + pdfPage,
                          text: 'Original page ' + pdfPage
                        }
                      ]
              }
            ]
          }
        }
      ];
    }
    return injectBeforeShell(input);
  };
  const priorFocus = navigations.filter((n) => n.active).length;
  command({
    id: 'cnki-pages',
    tab_id: 201,
    action: 'open',
    url: 'https://kns.cnki.net/reader/flowpdf?filename=TEST'
  });
  for (let n = 0; n < 6 && !messages.some((m) => m.id === 'cnki-pages'); n++)
    await new Promise((resolve) => setTimeout(resolve, 150));
  const paged = messages.find((m) => m.id === 'cnki-pages').result;
  assert.deepEqual(pageMoves, [2, 3]);
  assert.equal(
    paged.candidates[0].sections.length,
    3,
    'retain pages when viewer virtualizes preceding text'
  );
  assert.equal(paged.candidates[0].body_truncated, false);
  lateFirstPage = true;
  pdfPage = 1;
  pageMoves.length = 0;
  command({
    id: 'cnki-delayed-page',
    tab_id: 201,
    action: 'open',
    url: 'https://kns.cnki.net/reader/flowpdf?filename=TEST'
  });
  for (
    let n = 0;
    n < 40 && !messages.some((m) => m.id === 'cnki-delayed-page');
    n++
  )
    await new Promise((resolve) => setTimeout(resolve, 150));
  const delayed = messages.find((m) => m.id === 'cnki-delayed-page').result;
  assert.deepEqual(pageMoves, [1, 2, 3]);
  assert.equal(delayed.candidates[0].sections.length, 3);
  assert.equal(
    delayed.candidates[0].body_truncated,
    false,
    'a page arriving during a later load must clear the incomplete state'
  );
  assert.equal(delayed.message, undefined);
  assert.equal(
    navigations.filter((n) => n.active).length,
    priorFocus,
    'reader pagination stays in background'
  );
  chrome.scripting.executeScript = injectBeforeShell;
  context.setTimeout = beforePDFTimer;
  // HUST/Scopus can expose usable-looking navigation links before their record.
  let libraryShells = 0,
    indexShells = 0;
  chrome.scripting.executeScript = async (input) => {
    const url = map.get(input.target.tabId)?.url || '';
    if (
      input.target.tabId === 202 &&
      input.args[0] === 'snapshot' &&
      /lib.hust.edu.cn|scopus.com/.test(url)
    ) {
      const count = url.includes('scopus.com')
        ? ++indexShells
        : ++libraryShells;
      return [
        {
          result: {
            url,
            kind: count <= 5 ? 'navigation' : 'article',
            links: [
              {
                text: '消息',
                url: 'https://lib.hust.edu.cn/user/publicmessage'
              }
            ],
            search_ready: true,
            candidates:
              count <= 5 ? [] : [{ title: 'Verified library record', url }]
          }
        }
      ];
    }
    return injectBeforeShell(input);
  };
  command({
    id: 'library-record',
    tab_id: 201,
    action: 'open',
    url: 'https://lib.hust.edu.cn/asset/detail/0/123'
  });
  await wait(() => messages.some((m) => m.id === 'library-record'));
  assert.equal(
    messages.find((m) => m.id === 'library-record').result.kind,
    'article'
  );
  assert.ok(libraryShells > 5);
  command({
    id: 'index-record',
    tab_id: 201,
    action: 'open',
    url: 'https://www.scopus.com/pages/publications/123'
  });
  await wait(() => messages.some((m) => m.id === 'index-record'));
  assert.equal(
    messages.find((m) => m.id === 'index-record').result.kind,
    'article'
  );
  assert.ok(indexShells > 5);
  // A delayed DOI redirect must not reuse the preceding article, and a real
  // PDF viewer must hand its committed URL to the PDF byte reader, not DOM code.
  const pdfURL = 'https://publisher.example/original.pdf';
  const previousUpdate = chrome.tabs.update,
    previousGet = chrome.tabs.get;
  let redirectReads = 0,
    pdfInjections = 0;
  chrome.tabs.update = async (id, args) => {
    if (args.url === 'https://doi.org/10.1234/actual') {
      map.get(id).pendingUrl = args.url;
      map.get(id).status = 'loading';
      return map.get(id);
    }
    return previousUpdate(id, args);
  };
  chrome.tabs.get = async (id) => {
    const tab = await previousGet(id);
    if (
      id === 202 &&
      tab.pendingUrl === 'https://doi.org/10.1234/actual' &&
      ++redirectReads >= 5
    ) {
      tab.url = pdfURL;
      tab.status = 'complete';
      delete tab.pendingUrl;
    }
    return tab;
  };
  const beforePDF = chrome.scripting.executeScript;
  chrome.scripting.executeScript = async (input) => {
    if (map.get(input.target.tabId)?.url === pdfURL) {
      pdfInjections++;
      throw Error('Cannot inject PDF viewer');
    }
    return beforePDF(input);
  };
  command({
    id: 'doi-pdf',
    tab_id: 201,
    action: 'open',
    url: 'https://doi.org/10.1234/actual',
    expected_reading: true
  });
  await wait(() => messages.some((m) => m.id === 'doi-pdf'));
  assert.equal(
    messages.find((m) => m.id === 'doi-pdf').result.links[0].url,
    pdfURL
  );
  assert.ok(redirectReads >= 5);
  assert.equal(pdfInjections, 0);
  Object.assign(context, {
    setInterval,
    clearInterval,
    AbortController,
    crypto: { randomUUID: () => 'pdf-ticket' },
    fetch: async (url, options) => {
      assert.equal(url, pdfURL);
      assert.equal(
        options.redirect,
        'error',
        'generic redirects remain blocked'
      );
      let delivered = false;
      return {
        ok: true,
        url,
        headers: { get: () => null },
        body: {
          getReader: () => ({
            read: async () =>
              delivered
                ? { done: true }
                : ((delivered = true),
                  {
                    done: false,
                    value: Uint8Array.from(Buffer.from('%PDF-test'))
                  })
          })
        }
      };
    }
  });
  command({
    id: 'pdf-direct',
    tab_id: 201,
    action: 'read_pdf',
    url: pdfURL,
    from_url: pdfURL
  });
  await wait(() => messages.some((m) => m.id === 'pdf-direct'));
  assert.equal(
    messages.find((m) => m.id === 'pdf-direct').result.status,
    'pdf_ready',
    JSON.stringify(messages.find((m) => m.id === 'pdf-direct'))
  );
  assert.equal(pdfInjections, 0);
  chrome.tabs.update = previousUpdate;
  chrome.tabs.get = previousGet;
  chrome.scripting.executeScript = injectBeforeShell;
  // arXiv identifier searches redirect straight to an abstract record, with no
  // results-list document. The record must match the requested identifier.
  map.set(401, {
    id: 401,
    url: 'https://arxiv.org/search/',
    status: 'complete'
  });
  let directId = '',
    redirectId = '1706.03762';
  const beforeIdentifier = chrome.scripting.executeScript;
  chrome.scripting.executeScript = async (input) => {
    if (input.target.tabId !== 401) return beforeIdentifier(input);
    const action = input.args[0];
    if (action === 'search_entry') return [{ result: { ready: true } }];
    if (action === 'search') {
      directId = redirectId;
      map.get(401).url = 'https://arxiv.org/abs/' + directId;
      return [{ result: { acted: true } }];
    }
    return [
      {
        result: directId
          ? {
              url: map.get(401).url,
              kind: 'article',
              candidates: [
                { title: 'Attention Is All You Need', url: map.get(401).url }
              ],
              links: []
            }
          : {
              url: map.get(401).url,
              kind: 'navigation',
              candidates: [],
              search_ready: true,
              links: []
            }
      }
    ];
  };
  for (const id of ['arxiv-identifier', 'arxiv-identifier-repeat']) {
    command({ id, tab_id: 401, action: 'search', query: '1706.03762' });
    await wait(() => messages.some((m) => m.id === id));
    assert.equal(
      messages.find((m) => m.id === id).result.kind,
      'article',
      'exact identifier redirect must be accepted, including repeat searches'
    );
  }
  command({
    id: 'arxiv-identifier-title',
    tab_id: 401,
    action: 'search',
    query: '1706.03762 Attention Is All You Need'
  });
  await wait(() => messages.some((m) => m.id === 'arxiv-identifier-title'));
  assert.equal(
    messages.find((m) => m.id === 'arxiv-identifier-title').result.kind,
    'article',
    'arXiv also redirects an identifier followed by the matching article title'
  );
  command({
    id: 'arxiv-identifier-wrong-title',
    tab_id: 401,
    action: 'search',
    query: '1706.03762 A Different Paper'
  });
  await wait(() =>
    messages.some((m) => m.id === 'arxiv-identifier-wrong-title')
  );
  assert.ok(
    messages.find((m) => m.id === 'arxiv-identifier-wrong-title').result.error,
    'conflicting title must not be silently discarded'
  );
  directId = '';
  redirectId = '2612.13157';
  map.get(401).url = 'https://arxiv.org/search/';
  command({
    id: 'arxiv-wrong-identifier',
    tab_id: 401,
    action: 'search',
    query: '1706.03762'
  });
  await wait(() => messages.some((m) => m.id === 'arxiv-wrong-identifier'));
  assert.ok(
    messages.find((m) => m.id === 'arxiv-wrong-identifier').result.error,
    'a different article must not be treated as the requested result'
  );
  chrome.scripting.executeScript = beforeIdentifier;
  // CNKI can explicitly return an unavailable-data notice instead of results.
  // Preserve that error promptly, without confusing it with a zero-hit search.
  map.set(402, {
    id: 402,
    url: 'https://kns.cnki.net/kns8s/search',
    status: 'complete'
  });
  let cnkiSubmitted = false,
    cnkiSnapshots = 0;
  const beforeUnavailable = chrome.scripting.executeScript;
  chrome.scripting.executeScript = async (input) => {
    if (input.target.tabId !== 402) return beforeUnavailable(input);
    if (input.args[0] === 'search_entry') return [{ result: { ready: true } }];
    if (input.args[0] === 'search') {
      cnkiSubmitted = true;
      return [{ result: { acted: true } }];
    }
    cnkiSnapshots++;
    return [
      {
        result: cnkiSubmitted
          ? {
              url: map.get(402).url,
              kind: 'navigation',
              candidates: [],
              error: '知网提示：暂无数据，请稍后重试。'
            }
          : {
              url: map.get(402).url,
              kind: 'results',
              candidates: [
                { title: 'Earlier results', url: 'https://kns.cnki.net/record' }
              ]
            }
      }
    ];
  };
  command({
    id: 'cnki-unavailable',
    tab_id: 402,
    action: 'search',
    query: 'paper title author'
  });
  await wait(() => messages.some((m) => m.id === 'cnki-unavailable'));
  assert.match(
    messages.find((m) => m.id === 'cnki-unavailable').result.error,
    /暂无数据/
  );
  assert.ok(
    cnkiSnapshots < 10,
    'an explicit completed site failure must not exhaust the loading timeout'
  );
  chrome.scripting.executeScript = beforeUnavailable;
  await request({ type: 'disconnect', tab: 33 });
  await request({ type: 'disconnect', tab: 21 });
  assert.equal((await request({ type: 'status' })).tabs.length, 0);
  console.log(
    'PASS: native handshake, browser-authorized search, separate reading tab, pagination preserved, private URL rejected, cancel/late result, closed tab, WoS lazy rows, disconnect'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
